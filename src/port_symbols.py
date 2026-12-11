#!/usr/bin/env python3
"""
port_symbols.py - ports the symbols of one build of a DLL to another build of it.

The source build comes with a .DBG file (COFF symbols, FPO, OMAP), the target
build has no symbols at all. Both images are disassembled and compared on a
normalized form which does not depend on where the linker and the basic block
reordering tool have put the code:

  1. import address table slots are paired by the name of the imported function
  2. lockstep walk - both builds are decoded instruction by instruction from
     the exports, following jumps, calls, jump tables and pointers in data;
     address fields are ignored, short and near jumps are the same, inverted
     conditions and inserted jumps are evened out; two instructions which use
     different imported functions never match
  3. tables of pointers (vtables, initializer lists) are followed row by row;
     a row is taken only if the code it leads to looks alike in both builds
  4. functions nothing leads to are found by the pattern of their first block
  5. inside paired functions the basic blocks are hashed and the walk is
     resumed from the blocks which are the same in both builds
  6. what is left of a paired function is attributed to it as a whole

A place matched loosely (a constant differs) gives way to an exact match.
The match is combined with the OMAP tables of the source build and written as
a new pair of OMAP tables: the target gets a .DBG + .PDB pair of its own.

usage: port_symbols.py source.dll source.dbg target.dll [-o output_dir] [--pdb old.pdb] [--force]
                       [--check] [--verbose N] [--loose-imports]

  --check    starts from every second export only, verifies the match on the
             other exports and writes nothing
  --verbose  lists the first N places where the builds differ, conflict or
             call something matched otherwise
"""
import argparse
import bisect
import collections
import os
import re
import struct
import sys

import dbg2pdb

IMAGE_SCN_MEM_EXECUTE = 0x20000000
KIND_DATA = 1
KIND_CODE = 2
MAX_SOFT_RUN = 8

# --------------------------------------------------------------------------
# x86-32 instruction length decoder
# --------------------------------------------------------------------------
F_MODRM, F_IMM8, F_IMMZ, F_IMM16, F_REL8, F_RELZ, F_MOFFS, F_FAR, F_PREFIX = 1, 2, 4, 8, 16, 32, 64, 128, 256
OTHER, JCC, JMP, CALL, RET, JMPIND, LOOP, BAD = range(8)
BAD_INSN = (1, BAD, 0, None, -1, -1, 1)


def _build_tables():
    t1 = [0] * 256
    for base in range(0x00, 0x40, 8):
        for i in range(4):
            t1[base + i] = F_MODRM
        t1[base + 4] = F_IMM8
        t1[base + 5] = F_IMMZ
    for op in (0x26, 0x2E, 0x36, 0x3E, 0x64, 0x65, 0x66, 0x67, 0xF0, 0xF2, 0xF3):
        t1[op] = F_PREFIX
    t1[0x62] = t1[0x63] = F_MODRM
    t1[0x68] = F_IMMZ
    t1[0x69] = F_MODRM | F_IMMZ
    t1[0x6A] = F_IMM8
    t1[0x6B] = F_MODRM | F_IMM8
    for op in range(0x70, 0x80):
        t1[op] = F_REL8
    t1[0x80] = t1[0x82] = t1[0x83] = F_MODRM | F_IMM8
    t1[0x81] = F_MODRM | F_IMMZ
    for op in range(0x84, 0x90):
        t1[op] = F_MODRM
    t1[0x9A] = t1[0xEA] = F_FAR
    for op in range(0xA0, 0xA4):
        t1[op] = F_MOFFS
    t1[0xA8] = F_IMM8
    t1[0xA9] = F_IMMZ
    for op in range(0xB0, 0xB8):
        t1[op] = F_IMM8
    for op in range(0xB8, 0xC0):
        t1[op] = F_IMMZ
    t1[0xC0] = t1[0xC1] = t1[0xC6] = F_MODRM | F_IMM8
    t1[0xC2] = t1[0xCA] = F_IMM16
    t1[0xC4] = t1[0xC5] = F_MODRM
    t1[0xC7] = F_MODRM | F_IMMZ
    t1[0xC8] = F_IMM16 | F_IMM8
    t1[0xCD] = t1[0xD4] = t1[0xD5] = F_IMM8
    for op in list(range(0xD0, 0xD4)) + list(range(0xD8, 0xE0)) + [0xF6, 0xF7, 0xFE, 0xFF]:
        t1[op] = F_MODRM
    for op in list(range(0xE0, 0xE4)) + [0xEB]:
        t1[op] = F_REL8
    for op in range(0xE4, 0xE8):
        t1[op] = F_IMM8
    t1[0xE8] = t1[0xE9] = F_RELZ
    t2 = [F_MODRM] * 256
    for op in [0x05, 0x06, 0x07, 0x08, 0x09, 0x0B, 0x30, 0x31, 0x32, 0x33, 0x34, 0x35, 0x77, 0xA0, 0xA1, 0xA2, 0xA8, 0xA9, 0xAA] + list(range(0xC8, 0xD0)):
        t2[op] = 0
    for op in range(0x80, 0x90):
        t2[op] = F_RELZ
    for op in (0x70, 0x71, 0x72, 0x73, 0xA4, 0xAC, 0xBA, 0xC2, 0xC4, 0xC5, 0xC6):
        t2[op] = F_MODRM | F_IMM8
    return t1, t2


T1, T2 = _build_tables()


def decode(m, p):
    """returns (length, kind, condition code, branch target, offset of disp32, offset of imm32, offset of the first operand byte)"""
    start = p
    opsize = adsize = 4
    try:
        while True:
            b = m[p]
            f = T1[b]
            if f != F_PREFIX:
                break
            if b == 0x66:
                opsize = 2
            elif b == 0x67:
                adsize = 2
            p += 1
            if p - start > 6:
                return BAD_INSN
        p += 1
        kind = OTHER
        cc = 0
        two = b == 0x0F
        if two:
            b = m[p]
            p += 1
            f = T2[b]
            if 0x80 <= b <= 0x8F:
                kind, cc = JCC, b & 15
        elif 0x70 <= b <= 0x7F:
            kind, cc = JCC, b & 15
        elif b == 0xEB or b == 0xE9:
            kind = JMP
        elif b == 0xE8:
            kind = CALL
        elif b in (0xC2, 0xC3, 0xCA, 0xCB, 0xCF):
            kind = RET
        elif 0xE0 <= b <= 0xE3:
            kind, cc = LOOP, b
        disp = imm = -1
        head = p - start
        if f & F_MODRM:
            modrm = m[p]
            p += 1
            head = p - start
            mod, reg, rm = modrm >> 6, (modrm >> 3) & 7, modrm & 7
            if mod != 3:
                if adsize == 4:
                    if rm == 4:
                        sib = m[p]
                        p += 1
                        head = p - start
                        if mod == 0 and sib & 7 == 5:
                            disp = p - start
                            p += 4
                    if mod == 0 and rm == 5 or mod == 2:
                        disp = p - start
                        p += 4
                    elif mod == 1:
                        p += 1
                elif mod == 0 and rm == 6 or mod == 2:
                    p += 2
                elif mod == 1:
                    p += 1
            if not two:
                if b == 0xF6 and reg < 2:
                    f |= F_IMM8
                elif b == 0xF7 and reg < 2:
                    f |= F_IMMZ
                elif b == 0xFF and reg in (4, 5):
                    kind = JMPIND
        if f & F_IMM16:
            p += 2
        if f & F_IMM8:
            p += 1
        if f & F_IMMZ:
            if opsize == 4:
                imm = p - start
            p += opsize
        if f & F_MOFFS:
            if adsize == 4:
                disp = p - start
            p += adsize
        if f & F_FAR:
            p += 2 + opsize
        target = None
        if f & F_REL8:
            target = p + 1 + struct.unpack_from("<b", m, p)[0]
            p += 1
        if f & F_RELZ:
            if opsize != 4:
                return BAD_INSN
            target = p + 4 + struct.unpack_from("<i", m, p)[0]
            p += 4
        if target is not None and not 0 <= target < len(m):
            return BAD_INSN
        return p - start, kind, cc, target, disp, imm, head
    except (IndexError, struct.error):
        return BAD_INSN


# --------------------------------------------------------------------------
# PE image
# --------------------------------------------------------------------------
def u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


class Image:
    """PE image laid out by RVA, with the relocated (absolute address) fields located"""

    def __init__(self, path):
        with open(path, "rb") as f:
            data = f.read()
        pe = u32(data, 0x3C)
        opt = pe + 24
        self.path = path
        self.stamp = u32(data, pe + 8)
        self.machine = u16(data, pe + 4)
        self.chars = u16(data, pe + 22)
        self.entry = u32(data, opt + 16)
        self.base = self.image_base = u32(data, opt + 28)
        self.sec_align = u32(data, opt + 32)
        self.size = self.size_of_image = u32(data, opt + 56)
        self.checksum = u32(data, opt + 64)
        sectab = opt + u16(data, pe + 20)
        self.sections = [dbg2pdb.Section(data[sectab + i * 40:sectab + i * 40 + 40]) for i in range(u16(data, pe + 6))]
        mem = bytearray(self.size + 16)
        mem[:sectab] = data[:sectab]
        self.kind = bytearray(self.size + 16)
        self.dirs = [struct.unpack_from("<2I", data, opt + 96 + i * 8) for i in range(16)]
        for s in self.sections:
            n = min(s.rawsize, s.vsize)
            mem[s.va:s.va + n] = data[s.rawptr:s.rawptr + n]
            if s.va not in (self.dirs[2][0], self.dirs[5][0]):
                self.kind[s.va:s.va + s.vsize] = bytes([KIND_CODE if s.chars & IMAGE_SCN_MEM_EXECUTE else KIND_DATA]) * s.vsize
        self.mem = bytes(mem)
        self.exports, self.ordinals = self._read_exports()
        self.imports = self._read_imports()
        # the export and debug directories are tables of the image itself: neither code nor data of the program
        for index in (0, 6):
            self._exclude(*self.dirs[index])
        self.field = bytearray(self.size + 16)
        self.abs32 = set()
        self.refs = {}
        self._find_abs32()

    def ranges(self, kind):
        return [(s.va, s.va + s.vsize) for s in self.sections if self.kind[s.va] == kind]

    def _read_exports(self):
        m = self.mem
        exp = self.dirs[0][0]
        if not exp:
            return {}, {}
        base, nfunc, nname, funcs, names, ords = struct.unpack_from("<6I", m, exp + 16)
        ordinals = {base + i: u32(m, funcs + i * 4) for i in range(nfunc) if u32(m, funcs + i * 4)}
        exports = {}
        for i in range(nname):
            o = u32(m, names + i * 4)
            exports[m[o:m.index(b"\0", o)]] = u32(m, funcs + u16(m, ords + i * 2) * 4)
        return exports, ordinals

    def _exclude(self, rva, size):
        if rva and rva + size <= self.size:
            self.kind[rva:rva + size] = bytes(size)

    def _read_imports(self):
        """address of every import address table slot -> (library, function name or ordinal)"""
        m = self.mem
        imports = {}
        imp = self.dirs[1][0]
        self._exclude(*self.dirs[1])
        while imp and u32(m, imp + 12) and u32(m, imp + 16):
            lookup, name, slots = u32(m, imp), u32(m, imp + 12), u32(m, imp + 16)
            end = m.index(b"\0", name)
            library = m[name:end].lower()
            self._exclude(name, end + 1 - name + (end + 1 - name) % 2)
            i = 0
            while True:
                thunk = u32(m, (lookup or slots) + i * 4)
                if not thunk:
                    break
                if thunk & 0x80000000:
                    imports[slots + i * 4] = (library, thunk & 0xFFFF)
                elif thunk + 2 < self.size:
                    end = m.index(b"\0", thunk + 2)
                    imports[slots + i * 4] = (library, m[thunk + 2:end])
                    self._exclude(thunk, end + 1 - thunk + (end + 1 - thunk) % 2)
                i += 1
            if lookup:
                self._exclude(lookup, i * 4 + 4)
            imp += 20
        return imports

    def _find_abs32(self):
        m = self.mem
        o, size = self.dirs[5]
        end = o + size
        while o + 8 <= end:
            page, block = struct.unpack_from("<2I", m, o)
            if block < 8:
                break
            for e in struct.unpack_from("<%dH" % ((block - 8) // 2), m, o + 8):
                if e >> 12 == 3:
                    rva = page + (e & 0xFFF)
                    self.field[rva:rva + 4] = b"\x01\x01\x01\x01"
                    self.abs32.add(rva)
                    target = u32(m, rva) - self.base
                    if 0 <= target < self.size:
                        self.refs[rva] = target
            o += block


# --------------------------------------------------------------------------
# intermediate representation of a function: layout independent basic blocks
# --------------------------------------------------------------------------
def function_ir(img, entry, stops, max_insns=50000):
    """
    Returns (blocks, instructions, call targets) of the function at entry, or None.

    blocks maps the address of a block to its normalized content. A block starts
    at the entry, at both ends of a conditional jump and at jump table targets.
    Unconditional jumps and nops are transparent, address fields are blanked and
    conditional jumps are reduced to their condition pair, so the same function
    gives the same blocks however its code has been arranged.
    Jumps to addresses in stops are tail calls and are not followed.
    """
    mem, kind, field, refs = img.mem, img.kind, img.field, img.refs

    def canon(p):
        for _ in range(64):
            if kind[p] != KIND_CODE:
                break
            b = mem[p]
            if b == 0x90:
                p += 1
            elif b == 0xEB or b == 0xE9:
                t = decode(mem, p)[3]
                if t is None or (t in stops and t != entry):
                    break
                p = t
            else:
                break
        return p

    start = canon(entry)
    leaders = {start}
    work = [start]
    seen = set()
    insns = []
    calls = set()
    while work:
        p = work.pop()
        while kind[p] == KIND_CODE and p not in seen:
            length, k, cc, t, d, i, h = decode(mem, p)
            if k == BAD:
                break
            seen.add(p)
            insns.append((p, length))
            if len(insns) > max_insns:
                return None
            if k == JMP:
                if t in stops and t != entry:
                    break
                p = t
                continue
            if k == JCC or k == LOOP:
                for q in (canon(t), canon(p + length)):
                    if q not in leaders:
                        leaders.add(q)
                        work.append(q)
                break
            if k == CALL:
                calls.add(t)
            elif k == JMPIND:
                table = refs.get(p + d) if d >= 0 else None
                n = 0
                while table is not None and n < 1024 and table in refs and kind[refs[table]] == KIND_CODE:
                    q = canon(refs[table])
                    # a table of other functions is a dispatcher (the p-code engine), not a switch of this one
                    if q not in leaders and (q not in stops or q == entry):
                        leaders.add(q)
                        work.append(q)
                    table += 4
                    n += 1
                break
            elif k == RET:
                break
            p += length
    blocks = {}
    for leader in leaders:
        tokens = []
        p = leader
        for _ in range(4096):
            if p != leader and p in leaders:
                tokens.append(b">")
                break
            if kind[p] != KIND_CODE:
                tokens.append(b"?")
                break
            length, k, cc, t, d, i, h = decode(mem, p)
            if k == BAD:
                tokens.append(b"?")
                break
            if length == 1 and mem[p] == 0x90:
                p += 1
                continue
            if k == JMP:
                if t in stops and t != entry:
                    tokens.append(b"T")
                    break
                p = t
                continue
            if k == JCC:
                tokens.append(bytes((0x70 | (cc & 14),)))
                break
            if k == LOOP:
                tokens.append(bytes((cc,)))
                break
            if k == CALL:
                tokens.append(b"\xE8")
            else:
                raw = mem[p:p + length]
                if any(field[p:p + length]):
                    raw = bytes(0 if field[p + j] else raw[j] for j in range(length))
                tokens.append(raw)
                if k == RET or k == JMPIND:
                    break
            p += length
        blocks[leader] = b"\x00\xff".join(tokens)
    return blocks, insns, calls


# --------------------------------------------------------------------------
# matching of two builds
# --------------------------------------------------------------------------
class Walker:
    """builds .map: for every RVA of the target image the matching RVA of the source image (or -1)"""

    def __init__(self, src, dst, symbol_starts, function_starts):
        self.src, self.dst = src, dst
        self.symbols = sorted(symbol_starts)
        self.functions = function_starts
        self.map = [-1] * (dst.size + 16)
        self.exact = bytearray(dst.size + 16)
        self.code = bytearray(dst.size + 16)
        self.entries = {}
        self.entry_at = {}
        self.code_queue = []
        self.data_queue = []
        self.stats = collections.Counter()
        self.diverged = []
        self.conflicts = []
        # import address table slots are the same thing in both builds when they import the same function
        by_name = {key: s for s, key in src.imports.items()}
        self.import_checks = [0, 0]
        self.strict_imports = True
        self.import_of = {}
        for w, key in dst.imports.items():
            s = by_name.get(key)
            if s is not None:
                self.import_of[w] = s
                for i in range(4):
                    self.map[w + i] = s + i

    def add_code(self, w, s, entry=False):
        if self.dst.kind[w] == KIND_CODE and self.src.kind[s] == KIND_CODE:
            if entry and s not in self.entries:
                self.entries[s] = w
                self.entry_at.setdefault(w, s)
            self.code_queue.append((w, s))

    def add_pointer(self, w, s, jump_table=False, strong=True, aligned=True):
        """
        A pair of addresses found in matching operands (strong) or in matching tables of pointers.
        aligned tells whether the table has as many rows in both builds.
        """
        if not self.dst.kind[w] or self.dst.kind[w] != self.src.kind[s]:
            return
        if jump_table:
            self.data_queue.append((w, s, True))
        elif self.src.kind[s] == KIND_CODE and s in self.functions:
            # tables may have rows added or removed, so a pair coming from one has to look alike first
            if not strong:
                count, soft, clean = self.probe(w, s, 8)
                if not clean or count == 0 or (not aligned and (soft or count < 3)):
                    self.stats["table pairs rejected"] += 1
                    return
            self.add_code(w, s, entry=True)
        else:
            self.data_queue.append((w, s, False))

    @staticmethod
    def _pointer_run(img, p):
        """number of consecutive relocated pointers at p"""
        n = 0
        while p in img.abs32 and n < 16384:
            p += 4
            n += 1
        return n

    def run(self):
        while self.code_queue or self.data_queue:
            while self.code_queue:
                self._walk_code(*self.code_queue.pop())
            if self.data_queue:
                self._walk_data(*self.data_queue.pop())

    def _mark(self, w, s, lw, ls, quality=1):
        """quality: 1 - the instructions are the same, 2 - they differ in a constant, 0 - a jump only the target has"""
        m = self.map
        code = self.code
        for i in range(lw):
            if not code[w + i]:
                m[w + i] = s + min(i, ls - 1)
                code[w + i] = 1
        self.exact[w] = quality

    def _step(self, w, s):
        """
        Compares the instructions at w (target) and s (source).
        Returns (verdict, next w, next s, extra pair of branch targets, decoded w, decoded s);
        verdict is 'skip' for a jump or nop only one build has, 'same', 'soft' when only constants differ, 'end' or None.
        """
        wm, sm = self.dst.mem, self.src.mem
        dw = decode(wm, w)
        ds = decode(sm, s)
        lw, kw, cw, tw = dw[:4]
        ls, ks, cs, ts = ds[:4]
        if kw == JMP and ks != JMP:
            return "skipw", tw, s, None, dw, ds
        if ks == JMP and kw != JMP:
            return "skips", w, ts, None, dw, ds
        if wm[w] == 0x90 and sm[s] != 0x90:
            return "skipw", w + 1, s, None, dw, ds
        if sm[s] == 0x90 and wm[w] != 0x90:
            return "skips", w, s + 1, None, dw, ds
        if kw != ks or kw == BAD:
            return None, w, s, None, dw, ds
        if kw == JMP:
            return "jump", tw, ts, None, dw, ds
        if kw == JCC:
            if cw == cs:
                return "same", w + lw, s + ls, (tw, ts), dw, ds
            if cw == cs ^ 1:
                return "same", w + lw, ts, (tw, s + ls), dw, ds
            return None, w, s, None, dw, ds
        if kw == CALL:
            return "same", w + lw, s + ls, (tw, ts), dw, ds
        if kw == LOOP:
            if cw != cs:
                return None, w, s, None, dw, ds
            return "same", w + lw, s + ls, (tw, ts), dw, ds
        wf, sf = self.dst.field, self.src.field
        if lw != ls or wf[w:w + lw] != sf[s:s + ls]:
            return None, w, s, None, dw, ds
        for ofs in (dw[4], dw[5]):
            if ofs >= 0:
                rw, rs = self.dst.refs.get(w + ofs), self.src.refs.get(s + ofs)
                if rw in self.dst.imports or rs in self.src.imports:
                    # the same instruction cannot use two different imported functions
                    self.import_checks[self.import_of.get(rw) == rs] += 1
                    if self.strict_imports and self.import_of.get(rw) != rs:
                        return None, w, s, None, dw, ds
        verdict = "end" if kw in (RET, JMPIND) else "same"
        if wm[w:w + lw] != sm[s:s + ls]:
            for i in range(lw):
                if wm[w + i] != sm[s + i] and not wf[w + i]:
                    # only the displacement or the immediate differs: a changed constant or structure layout
                    if i < dw[6] or dw[6] != ds[6]:
                        return None, w, s, None, dw, ds
                    verdict = "soft" if verdict == "same" else "softend"
                    break
        return verdict, w + lw, s + ls, None, dw, ds

    def _walk_code(self, w, s):
        wk, sk = self.dst.kind, self.src.kind
        m = self.map
        soft_run = 0
        w0, s0 = w, s
        started = False
        while True:
            if wk[w] != KIND_CODE or sk[s] != KIND_CODE:
                return
            verdict, nw, ns, pair, dw, ds = self._step(w, s)
            if verdict == "skips":
                s = ns
                continue
            if verdict == "skipw":
                # a jump or nop only the target has belongs to whatever comes after it
                if not self.code[w]:
                    self._mark(w, s, dw[0] if nw != w + 1 else 1, 1, 0)
                w = nw
                continue
            if self.code[w]:
                if m[w] == s:
                    if self.exact[w]:
                        return
                elif self.exact[w] == 2 and verdict in ("same", "end"):
                    # the earlier match of this instruction was a loose one and this one is exact: it takes over
                    old = m[w]
                    for i in range(dw[0]):
                        self.code[w + i] = 0
                    old_entry = self.entry_at.get(w)
                    if old_entry is not None and old_entry != s0 and self.entries.get(old_entry) == w:
                        del self.entries[old_entry]
                        self.stats["function entries withdrawn"] += 1
                    if self.entries.get(s0) == w:
                        self.entry_at[w] = s0
                    self.stats["loose matches replaced"] += 1
                else:
                    self.stats["conflicts"] += 1
                    self.conflicts.append((w, s, m[w]))
                    if not started and self.entries.get(s0) == w0:
                        # the place is known to be something else: the pair which led here is not to be trusted
                        del self.entries[s0]
                        self.stats["function entries withdrawn"] += 1
                    return
            started = True
            if verdict in ("soft", "softend"):
                soft_run += 1
                self.stats["constants differ"] += 1
                if soft_run > MAX_SOFT_RUN:
                    verdict = None
            elif verdict is not None:
                soft_run = 0
            if verdict is None:
                self.stats["diverged"] += 1
                self.diverged.append((w, s))
                return
            self._mark(w, s, dw[0], ds[0], 2 if verdict in ("soft", "softend") else 1)
            self.stats["instructions"] += 1
            kw = dw[1]
            if pair:
                self.add_code(pair[0], pair[1], entry=kw == CALL)
            if kw in (OTHER, RET, JMPIND):
                for ofs in (dw[4], dw[5]):
                    if ofs >= 0 and w + ofs in self.dst.refs and s + ofs in self.src.refs:
                        self.add_pointer(self.dst.refs[w + ofs], self.src.refs[s + ofs], kw == JMPIND and ofs == dw[4])
            if verdict in ("end", "softend"):
                return
            w, s = nw, ns

    def _walk_data(self, w, s, jump_table):
        m = self.map
        wr, sr = self.dst.refs, self.src.refs
        if jump_table:
            while w in wr and s in sr and m[w] < 0 and self.dst.kind[wr[w]] == KIND_CODE and self.src.kind[sr[s]] == KIND_CODE:
                for i in range(4):
                    m[w + i] = s + i
                self.add_code(wr[w], sr[s])
                self.stats["jump table entries"] += 1
                w, s = w + 4, s + 4
                i = bisect.bisect_left(self.symbols, s)
                if i < len(self.symbols) and self.symbols[i] == s:
                    break
            return
        i = bisect.bisect_right(self.symbols, s)
        end = min(self.symbols[i] if i < len(self.symbols) else s + 4, s + 0x10000)
        wm, sm = self.dst.mem, self.src.mem
        in_data = self.src.kind[s] == KIND_DATA
        kind = self.dst.kind[w]
        run_left = 0
        aligned = True
        while self.dst.kind[w] == kind and self.src.kind[s] == kind:
            is_pointer = w in self.dst.abs32 and s in self.src.abs32
            if is_pointer and not run_left:
                rw, rs = self._pointer_run(self.dst, w), self._pointer_run(self.src, s)
                run_left = min(rw, rs)
                aligned = rw == rs
                if aligned and rs > 1:
                    # a table of pointers of the same length in both builds is followed over the symbols inside it
                    end = max(end, s + 4 * rs)
                self.stats["pointer tables" if aligned else "pointer tables of different length"] += 1
            if s >= end:
                break
            if m[w] >= 0:
                if m[w] != s:
                    return
                w, s = w + 1, s + 1
                run_left = 0
                continue
            if is_pointer:
                if m[w + 1] >= 0 or m[w + 2] >= 0 or m[w + 3] >= 0:
                    return
                for i in range(4):
                    m[w + i] = s + i
                run_left -= 1
                if w in wr and s in sr:
                    self.add_pointer(wr[w], sr[s], strong=False, aligned=aligned)
                    self.stats["pointers in data"] += 1
                w, s = w + 4, s + 4
                continue
            if self.dst.field[w] or self.src.field[s]:
                return
            if wm[w] != sm[s] and not in_data:
                return
            m[w] = s
            w, s = w + 1, s + 1

    def probe(self, w, s, limit=64):
        """dry run of the walk along the fall-through path; returns (identical instructions, instructions differing in constants, ended cleanly)"""
        count = soft = 0
        for _ in range(256):
            if count + soft >= limit:
                break
            if self.dst.kind[w] != KIND_CODE or self.src.kind[s] != KIND_CODE:
                return count, soft, False
            verdict, nw, ns, pair, dw, ds = self._step(w, s)
            if verdict in ("skipw", "skips", "jump"):
                w, s = nw, ns
                continue
            if self.code[w]:
                return (count + 3, soft, True) if self.map[w] == s else (count, soft, False)
            w, s = nw, ns
            if verdict == "end":
                return count + 1, soft, True
            if verdict == "softend":
                return count, soft + 1, True
            if verdict == "same":
                count += 1
            elif verdict == "soft":
                soft += 1
            else:
                return count, soft, False
        return count, soft, True

    @staticmethod
    def _follow(img, p):
        """skips the jumps and nops in front of the code at p"""
        for _ in range(16):
            if img.kind[p] != KIND_CODE:
                break
            if img.mem[p] == 0x90:
                p += 1
                continue
            d = decode(img.mem, p)
            if d[1] != JMP:
                break
            p = d[3]
        return p

    def check_calls(self):
        """self check: a direct call in matched code has to lead to what the call of the source build leads to"""
        agree = unknown = 0
        differ = []
        for w in range(self.dst.size):
            if not self.exact[w] or self.dst.mem[w] != 0xE8:
                continue
            s = self.map[w]
            dw, ds = decode(self.dst.mem, w), decode(self.src.mem, s)
            if dw[1] != CALL or ds[1] != CALL:
                continue
            tw, ts = self._follow(self.dst, dw[3]), self._follow(self.src, ds[3])
            if self.map[tw] < 0:
                unknown += 1
            elif self.map[tw] == ts:
                agree += 1
            else:
                differ.append((w, s, tw, ts))
        return agree, unknown, differ

    def signature(self, s, max_len=40):
        """regex for the straight-line start of a source function: literal bytes, address fields as wildcards"""
        sm, sf = self.src.mem, self.src.field
        parts = []
        literal = 0
        p = s
        while p - s < max_len:
            length, kind = decode(sm, p)[:2]
            if kind in (JCC, JMP, LOOP, BAD):
                break
            for i in range(length):
                if sf[p + i] or (kind == CALL and i):
                    parts.append(b".")
                else:
                    parts.append(b"\\x%02x" % sm[p + i])
                    literal += 1
            p += length
            if kind in (RET, JMPIND):
                break
        return b"".join(parts), literal

    def matched_sources(self):
        return set(self.map[w] for w in range(self.dst.size) if self.exact[w])

    def find_by_signature(self, min_literal=8, min_probe=5):
        """pairs functions nothing has led to yet: unique start pattern on both sides, confirmed by a dry run"""
        taken = self.matched_sources() | set(self.entries)
        groups = collections.defaultdict(list)
        for s in self.functions:
            if s in taken or self.src.kind[s] != KIND_CODE:
                continue
            pattern, literal = self.signature(s)
            if literal >= min_literal:
                groups[pattern].append(s)
        found = 0
        ranges = self.dst.ranges(KIND_CODE)
        for pattern, sources in groups.items():
            if len(sources) != 1:
                continue
            hits = []
            rx = re.compile(b"(?s)(?=" + pattern + b")")
            for lo, hi in ranges:
                hits += [h.start() for h in rx.finditer(self.dst.mem, lo, hi) if not self.code[h.start()]]
            if len(hits) == 1:
                count, _, clean = self.probe(hits[0], sources[0])
                if clean and count >= min_probe:
                    self.add_code(hits[0], sources[0], entry=True)
                    found += 1
        self.run()
        return found

    def resync_blocks(self, done):
        """resumes the walk inside paired functions from basic blocks which are the same in both builds"""
        target_entries = set(self.entries.values())
        resumed = 0
        for s_entry, w_entry in list(self.entries.items()):
            if s_entry in done:
                continue
            done.add(s_entry)
            ir_w = function_ir(self.dst, w_entry, target_entries)
            if not ir_w or all(self.map[a] >= 0 for a, n in ir_w[1]):
                continue
            ir_s = function_ir(self.src, s_entry, self.functions)
            if not ir_s:
                continue
            by_content = collections.defaultdict(list)
            for leader, content in ir_s[0].items():
                by_content[content].append(leader)
            seen = collections.Counter(ir_w[0].values())
            for leader, content in ir_w[0].items():
                if len(content) >= 4 and seen[content] == 1 and len(by_content.get(content, ())) == 1 and self.map[leader] < 0:
                    self.add_code(leader, by_content[content][0])
                    resumed += 1
        self.run()
        return resumed

    def attribute_rest(self):
        """instructions of paired functions which found no counterpart still belong to those functions"""
        stops = set(self.entries.values())
        irs = {}
        for s_entry, w_entry in self.entries.items():
            ir = function_ir(self.dst, w_entry, stops)
            if ir:
                irs[s_entry] = ir
                stops |= ir[2]
        weak = {}
        for s_entry, w_entry in self.entries.items():
            if s_entry not in irs:
                continue
            ir = function_ir(self.dst, w_entry, stops)
            for a, n in ir[1] if ir else ():
                for j in range(n):
                    if self.map[a + j] < 0:
                        weak.setdefault(a + j, s_entry)
        return weak


def compress(pairs_iter):
    """turns (rva, target or 0) per byte into OMAP entries"""
    keys, values = [], []
    prev_rva = prev_target = None
    for rva, target in pairs_iter:
        if target == 0:
            if values and values[-1] != 0 and prev_rva is not None:
                keys.append(rva)
                values.append(0)
            prev_rva = None
            continue
        if prev_rva is None or target - prev_target != rva - prev_rva:
            keys.append(rva)
            values.append(target)
        prev_rva, prev_target = rva, target
    return keys, values


def count_mapped(walker, ranges):
    return sum(1 for lo, hi in ranges for w in range(lo, hi) if walker.map[w] >= 0)


def main():
    parser = argparse.ArgumentParser(description="Port the symbols of a DLL build to another build of the same DLL")
    parser.add_argument("source_dll")
    parser.add_argument("source_dbg")
    parser.add_argument("target_dll")
    parser.add_argument("-o", "--output", help="output directory (default: directory of the target DLL)")
    parser.add_argument("--pdb", help="companion PDB 2.0 of the source build whose public symbols are merged in")
    parser.add_argument("--force", action="store_true", help="overwrite existing output files")
    parser.add_argument("--check", action="store_true", help="start from every second export only and verify the match on the others; writes nothing")
    parser.add_argument("--verbose", type=int, default=0, metavar="N", help="list the first N places where the two builds differ")
    parser.add_argument("--loose-imports", action="store_true", help="only count the instructions which use different imported functions instead of rejecting them")
    args = parser.parse_args()

    dbg = dbg2pdb.read_symbols(args.source_dbg, args.source_dll)
    src = Image(args.source_dll)
    dst = Image(args.target_dll)
    if (dbg.stamp, dbg.size_of_image) != (src.stamp, src.size):
        sys.exit("%s does not belong to %s" % (args.source_dbg, args.source_dll))
    print("source: stamp=%08X size=%X | target: stamp=%08X size=%X" % (src.stamp, src.size, dst.stamp, dst.size))
    from_keys, from_vals = dbg2pdb.omap_tables(dbg.omap_from)
    to_keys, to_vals = dbg2pdb.omap_tables(dbg.omap_to)
    publics, orig, signature, age = dbg2pdb.collect_publics(dbg, args.pdb)
    has_omap = bool(from_keys)

    def to_final(rva):
        return dbg2pdb.omap_lookup(from_keys, from_vals, rva) if has_omap else rva

    def to_orig(rva):
        return dbg2pdb.omap_lookup(to_keys, to_vals, rva) if has_omap else rva

    names = {}
    functions = set()
    orig_names = {}
    for name, seg, off, flags in publics:
        orig_names.setdefault(orig[seg - 1].va + off, name.decode("latin-1"))
        rva = to_final(orig[seg - 1].va + off)
        if rva:
            names.setdefault(rva, name.decode("latin-1"))
            if flags & 2:
                functions.add(rva)
    orig_starts = sorted(orig_names)
    common = sorted(o for o in dst.ordinals if o in src.ordinals)
    exported = set(src.ordinals[o] for o in common)
    print("source symbols: %d, flagged as functions: %d, exports with a function symbol: %d of %d"
          % (len(names), len(functions), len(exported & functions), len(exported)))
    functions |= set(s for s in exported if src.kind[s] == KIND_CODE)

    def owner(s):
        """symbol of the source build an address of it belongs to, and the offset inside it"""
        o = to_orig(s)
        i = bisect.bisect_right(orig_starts, o) - 1
        return (orig_names[orig_starts[i]], o - orig_starts[i]) if o and i >= 0 else ("?", 0)

    def describe(s):
        return "%s+%X" % owner(s)

    walker = Walker(src, dst, names, functions)
    walker.strict_imports = not args.loose_imports
    print("imports: %d in the source, %d in the target, %d common" % (len(src.imports), len(dst.imports), len(walker.import_of)))
    for o in common[0::2] if args.check else common:
        walker.add_pointer(dst.ordinals[o], src.ordinals[o])
    if dst.entry and src.entry:
        walker.add_code(dst.entry, src.entry, entry=True)
    walker.run()
    m = walker.map
    code_d, data_d = dst.ranges(KIND_CODE), dst.ranges(KIND_DATA)
    code_size = sum(1 for lo, hi in code_d for w in range(lo, hi) if dst.kind[w] == KIND_CODE)
    print("walk from exports: %d of %d code bytes matched, %d function entries paired" % (count_mapped(walker, code_d), code_size, len(walker.entries)))
    done = set()
    for i in range(12):
        found = walker.find_by_signature()
        resumed = walker.resync_blocks(done)
        print("round %d: %d functions found by start pattern, %d blocks resumed, %d code bytes matched, %d function entries paired"
              % (i + 1, found, resumed, count_mapped(walker, code_d), len(walker.entries)))
        if not found and not resumed:
            break
    weak = {} if args.check else walker.attribute_rest()
    matched = count_mapped(walker, code_d)
    weak_code = sum(1 for w in weak if dst.kind[w] == KIND_CODE)
    padding = sum(1 for lo, hi in code_d for w in range(lo, hi) if m[w] < 0 and w not in weak and dst.kind[w] == KIND_CODE and dst.mem[w] in (0, 0x90, 0xCC))
    foreign = sum(1 for w, s, old in walker.conflicts if owner(s)[0] != owner(old)[0])
    print("walk: %s" % ", ".join("%s=%d" % kv for kv in sorted(walker.stats.items())))
    print("conflicts (a place reached as two different places of the source): %d inside one function, %d between two functions" % (len(walker.conflicts) - foreign, foreign))
    print("instructions using an imported function, compared (dry runs included): %d use the same one in both builds, %d %s"
          % (walker.import_checks[1], walker.import_checks[0], "rejected for using another one" if walker.strict_imports else "use another one"))
    agree, unknown_calls, differ = walker.check_calls()
    print("direct calls in matched code: %d lead to the matching function, %d to an unmatched place, %d to something matched otherwise"
          % (agree, unknown_calls, len(differ)))
    unknown = code_size - matched - weak_code - padding
    print("code: %d bytes, matched instruction by instruction %d (%.1f%%), attributed to a function as a whole %d (%.1f%%), padding bytes %d, unknown %d (%.1f%%)"
          % (code_size, matched, 100.0 * matched / code_size, weak_code, 100.0 * weak_code / code_size, padding, unknown, 100.0 * unknown / code_size))
    print("data: %d of %d bytes matched" % (count_mapped(walker, data_d), sum(hi - lo for lo, hi in data_d)))
    covered = walker.matched_sources() | set(walker.entries)
    missing = sorted(s for s in functions if s not in covered and src.kind[s] == KIND_CODE)
    print("source functions: %d, with a counterpart in the target: %d, without: %d" % (len(functions), len(functions) - len(missing), len(missing)))
    if args.verbose:
        def dump(img, rva):
            return " ".join(("%02X" % b if not img.field[rva + i] else "..") for i, b in enumerate(img.mem[rva:rva + 16]))

        for w, s in walker.diverged[:args.verbose]:
            print("differs at target %X / source %X %s\n     T: %s\n     S: %s" % (w, s, describe(s), dump(dst, w), dump(src, s)))
        for w, s, old in [c for c in walker.conflicts if owner(c[1])[0] != owner(c[2])[0]][:args.verbose]:
            print("conflict at target %X: source %X %s, already matched to %X %s\n     T: %s\n     S: %s\n     S: %s"
                  % (w, s, describe(s), old, describe(old), dump(dst, w), dump(src, s), dump(src, old)))
        for w, s, tw, ts in differ[:args.verbose]:
            print("call at target %X / source %X %s: target calls %X matched to %s, source calls %s\n     T: %s\n     S: %s"
                  % (w, s, describe(s), tw, describe(m[tw]), describe(ts), dump(dst, tw), dump(src, ts)))
        print("without counterpart, e.g.: %s" % ", ".join(names.get(s, "?") for s in missing[::max(1, len(missing) // 40)]))
    if args.check:
        ok = bad = unreached = 0
        for o in common[1::2]:
            if m[dst.ordinals[o]] == src.ordinals[o]:
                ok += 1
            elif m[dst.ordinals[o]] < 0:
                unreached += 1
            else:
                bad += 1
                print("wrong: ordinal %d target %X is %s, matched to %s" % (o, dst.ordinals[o], describe(src.ordinals[o]), describe(m[dst.ordinals[o]])))
        print("check on the %d exports not used as starting points: %d correct, %d wrong, %d not reached" % (len(common[1::2]), ok, bad, unreached))
        return

    # target RVA -> source "original" RVA and back
    all_d = sorted(code_d + data_d)

    def extent(o):
        i = bisect.bisect_right(orig_starts, o)
        return max(1, (orig_starts[i] if i < len(orig_starts) else o + 1) - o)

    def target_to_orig():
        run = prev = None
        k = 0
        for lo, hi in all_d:
            for w in range(lo, hi):
                if m[w] >= 0:
                    yield w, to_orig(m[w])
                elif w in weak:
                    k = k + 1 if weak[w] == run and w - 1 == prev else 0
                    run, prev = weak[w], w
                    o = to_orig(run)
                    yield w, o + k % extent(o) if o else 0
                else:
                    yield w, 0

    new_to = compress(target_to_orig())
    back = dict(walker.entries)
    for exact in (True, False):
        for lo, hi in all_d:
            for w in range(lo, hi):
                if m[w] >= 0 and (walker.exact[w] == 1) == exact:
                    back.setdefault(m[w], w)
    orig_ranges = [(s.va, s.va + s.vsize) for s in orig if s.name.rstrip(b"\0") not in (b".rsrc", b".reloc")]
    new_from = compress((o, back.get(to_final(o), 0)) for lo, hi in orig_ranges for o in range(lo, hi))
    print("new OMAP: to source %d entries, from source %d entries" % (len(new_to[0]), len(new_from[0])))

    out_dir = args.output or os.path.dirname(os.path.abspath(args.target_dll))
    stem = os.path.splitext(os.path.basename(args.target_dll))[0].upper()
    dbg_path = os.path.join(out_dir, stem + ".dbg")
    pdb_path = os.path.join(out_dir, stem + ".pdb")
    for p in (dbg_path, pdb_path):
        if os.path.exists(p) and not args.force:
            sys.exit("%s already exists (use --force to overwrite)" % p)
    new_sig, new_age = dst.stamp, 1
    # line numbers are tied to the addresses of the source build, so they follow the new OMAP like the symbols do
    lines = dbg2pdb.collect_lines(dbg, orig)
    omap_to = b"".join(struct.pack("<2I", k, v) for k, v in zip(*new_to))
    omap_from = b"".join(struct.pack("<2I", k, v) for k, v in zip(*new_from))
    fpo = dbg2pdb.add_standard_frames(dbg.fpo, publics, orig, omap_from, dst.mem)
    size, guid = dbg2pdb.write_pdb(pdb_path, publics, orig, dst.sections, fpo, omap_to, omap_from,
                                   new_sig, new_age, dst.machine, dst.stamp, dst.size, lines)
    print("PDB 7.0: %s size=%d publics=%d line numbers=%d in %d source files signature=%08X age=%d"
          % (pdb_path, size, len(publics), sum(len(p[4]) for p in lines), len(set(p[0] for p in lines)), new_sig, new_age))
    dbg2pdb.write_dbg(dbg_path, dst, new_sig, new_age, os.path.basename(pdb_path), os.path.basename(args.target_dll),
                      b"".join(n + b"\0" for n in sorted(dst.exports)))


if __name__ == "__main__":
    main()
