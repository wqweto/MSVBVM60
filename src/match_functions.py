#!/usr/bin/env python3
"""
match_functions.py - pairs the functions of two DLLs built from related sources by different compilers.

port_symbols.py compares two builds instruction by instruction, which works when the same compiler
made both. VBA5.DLL (Visual C++ 5.0) and VBA6.DLL (Visual C++ 6.0) share most of their source, but
the compilers allocate registers, pick instructions and lay out stack frames differently, so almost
no instruction is the same. This script compares what does not depend on the compiler instead.

Every function is lifted to a bag of tokens that do not depend on registers, on stack layout, or on
where the code was placed:

  F:disp     memory operand [reg+disp] with a base other than esp/ebp, a field of a structure
  V:disp     indirect call or jump through [reg+disp], a slot of a vtable
  I:value    immediate constant, except -2..2
  S:text     ANSI or UTF-16 string that a relocated pointer leads to
  M:name     imported function the code uses, directly or through a jmp [IAT] thunk
  C:id       call to a function that is already paired, R:id call from one

The functions also carry their shape: ret N, the number of basic blocks, instructions and calls.

Pairing starts from the exports with the same ordinal, the entry point and the import thunks. It then
spreads to the callees, callers and code pointers of every paired function, and to the functions
that share a rare token anywhere in the image. A candidate pair is scored by the IDF weighted share
of their tokens. A pair is taken only when it is the best for both functions by a margin. Different
ret N rule a pair out, and small functions need more evidence. The threshold is lowered step by step.

Visual C++ 6.0 folds identical functions into one, so one address of the target may be several
functions of the source. Such a place is paired with one of them only.

usage: match_functions.py source.dll source.dbg target.dll [--check] [-o pairs.txt]

  --check    starts from every second export only and verifies the pairs on the other exports
  -o         writes the pairs as "target-rva source-rva score how source-name" lines
"""
import argparse
import collections
import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dbg2pdb
import port_symbols as ps
from port_symbols import decode, KIND_CODE, KIND_DATA, CALL, RET, JMPIND

PREFIXES = (0x26, 0x2E, 0x36, 0x3E, 0x64, 0x65, 0x66, 0x67, 0xF0, 0xF2, 0xF3)
# opcodes with an 8-bit immediate as the last byte, for the opcodes the decoder does not report an imm32 for
IMM8_LAST = {0x04, 0x0C, 0x14, 0x1C, 0x24, 0x2C, 0x34, 0x3C, 0x6A, 0x6B, 0x80, 0x83, 0xA8, 0xC0, 0xC1, 0xC6}
STEPS = ((0.75, 0.15), (0.6, 0.12), (0.5, 0.1), (0.42, 0.08), (0.35, 0.06))


def read_string(img, p):
    """ANSI or UTF-16 string at p, or None; Visual C++ 6.0 may have merged the constants into the code section"""
    m = img.mem
    if p + 4 >= len(m) or not img.kind[p]:
        return None
    e = p
    while e < len(m) and e - p < 200 and 0x20 <= m[e] < 0x7F:
        e += 1
    if e - p >= 4 and m[e] == 0:
        return m[p:e].decode("latin-1")
    e = p
    while e + 1 < len(m) and e - p < 400 and 0x20 <= m[e] < 0x7F and m[e + 1] == 0:
        e += 2
    if e - p >= 8 and m[e] == 0 and m[e + 1] == 0:
        return m[p:e:2].decode("latin-1")
    return None


def instruction_tokens(img, p, length, kind, imm_ofs, head):
    """F, V and I tokens of one instruction"""
    m = img.mem
    q = p
    while m[q] in PREFIXES:
        q += 1
    op = m[q]
    two = op == 0x0F
    opq = q + (2 if two else 1)
    tokens = []
    field = None
    if head > opq - p:
        modrm = m[opq]
        mod, rm = modrm >> 6, modrm & 7
        if mod != 3:
            base = rm
            dpos = opq + 1
            if rm == 4:
                base = m[opq + 1] & 7
                dpos += 1
            disp = None
            if mod == 1:
                disp = struct.unpack_from("<b", m, dpos)[0]
            elif mod == 2:
                if not img.field[dpos]:
                    disp = struct.unpack_from("<i", m, dpos)[0]
            elif not (rm == 5 or base == 5):
                disp = 0
            if mod == 0 and (rm == 5 or base == 5):
                base = None
            # esp and ebp based operands are locals and arguments: their offsets are the compiler's choice
            if base is not None and base not in (4, 5) and disp is not None:
                field = disp
    if kind == CALL:
        return tokens
    if field is not None:
        if not two and op == 0xFF and (m[opq] >> 3) & 7 in (2, 4):
            tokens.append(("V", field))
        else:
            tokens.append(("F", field))
    imm = None
    if imm_ofs >= 0 and not img.field[p + imm_ofs]:
        imm = struct.unpack_from("<i", m, p + imm_ofs)[0]
    elif not two and (op in IMM8_LAST or 0xB0 <= op < 0xB8):
        imm = struct.unpack_from("<b", m, p + length - 1)[0]
    if imm is not None and not -2 <= imm <= 2:
        tokens.append(("I", imm))
    return tokens


class Function:
    __slots__ = ("addr", "tokens", "callees", "callers", "pointers", "ret", "blocks", "insns")

    def __init__(self, addr):
        self.addr = addr
        self.tokens = collections.Counter()
        self.callees = []
        self.callers = set()
        self.pointers = []
        self.ret = None
        self.blocks = 0
        self.insns = 0


class Program:
    """the functions of an image, lifted to tokens"""

    def __init__(self, img, starts):
        self.img = img
        self.starts = set(s for s in starts if img.kind[s] == KIND_CODE)
        self.funcs = {}
        self.thunks = {}
        self._find_starts()
        self._lift()

    def _find_starts(self):
        img = self.img
        for lo, hi in img.ranges(KIND_CODE):
            p = lo
            while p < hi:
                length, kind, cc, target = decode(img.mem, p)[:4]
                if kind == CALL and target is not None and img.kind[target] == KIND_CODE:
                    self.starts.add(target)
                p += max(length, 1)
        for rva, target in img.refs.items():
            if img.kind[target] == KIND_CODE and img.kind[rva] == KIND_DATA:
                self.starts.add(target)

    def _lift(self):
        img = self.img
        for s in sorted(self.starts):
            ir = ps.function_ir(img, s, self.starts, max_insns=20000)
            if not ir:
                continue
            f = Function(s)
            blocks, insns, calls = ir
            f.blocks, f.insns = len(blocks), len(insns)
            for p, _ in sorted(insns):
                length, kind, cc, target, disp_ofs, imm_ofs, head = decode(img.mem, p)
                if kind == RET:
                    n = struct.unpack_from("<H", img.mem, p + 1)[0] if img.mem[p] == 0xC2 else 0
                    f.ret = n if f.ret is None else max(f.ret, n)
                elif kind == CALL and target is not None:
                    f.callees.append(ps.Walker._follow(img, target))
                for token in instruction_tokens(img, p, length, kind, imm_ofs, head):
                    f.tokens[token] += 1
                for ofs in (disp_ofs, imm_ofs):
                    if ofs >= 0 and p + ofs in img.refs:
                        r = img.refs[p + ofs]
                        if r in img.imports:
                            f.tokens[("M", img.imports[r][1])] += 1
                        elif img.kind[r]:
                            text = read_string(img, r) if r not in self.starts else None
                            if text is not None:
                                f.tokens[("S", text)] += 1
                            if text is None or img.kind[r] == KIND_DATA:
                                f.pointers.append(r)
            self.funcs[s] = f
            disp_ofs = decode(img.mem, s)[4]
            if decode(img.mem, s)[1] == JMPIND and disp_ofs >= 0 and img.refs.get(s + disp_ofs) in img.imports:
                self.thunks[s] = img.imports[img.refs[s + disp_ofs]][1]
        for s, f in self.funcs.items():
            for c in f.callees:
                if c in self.thunks:
                    f.tokens[("M", self.thunks[c])] += 1
                elif c in self.funcs:
                    self.funcs[c].callers.add(s)


class Matcher:
    def __init__(self, src, dst):
        self.src, self.dst = src, dst
        self.s2d, self.d2s = {}, {}
        self.scores = {}
        self.how = {}
        df = collections.Counter()
        for prog in (src, dst):
            for f in prog.funcs.values():
                df.update(f.tokens.keys())
        self.total = len(src.funcs) + len(dst.funcs)
        self.idf = {t: math.log(self.total / c) for t, c in df.items()}
        self.stats = collections.Counter()

    def pair(self, s, d, how, score=1.0):
        if s in self.s2d or d in self.d2s:
            return False
        self.s2d[s], self.d2s[d] = d, s
        self.scores[s], self.how[s] = score, how
        self.stats[how] += 1
        return True

    def _tokens(self, f, paired):
        t = collections.Counter(f.tokens)
        to_src = (lambda a: a) if paired is self.s2d else self.d2s.get
        for c in f.callees:
            if c in paired:
                t[("C", to_src(c))] += 1
        for c in f.callers:
            if c in paired:
                t[("R", to_src(c))] += 1
        return t

    def score(self, fs, fd):
        if fs.ret is not None and fd.ret is not None and fs.ret != fd.ret:
            return 0.0
        a, b = self._tokens(fs, self.s2d), self._tokens(fd, self.d2s)
        num = den = 0.0
        for t in set(a) | set(b):
            w = 4.0 if t[0] in ("C", "R") else self.idf[t]
            x, y = a.get(t, 0), b.get(t, 0)
            num += w * min(x, y)
            den += w * max(x, y)
        for x, y in ((fs.blocks, fd.blocks), (fs.insns, fd.insns), (len(fs.callees), len(fd.callees))):
            num += min(x, y) ** 0.5
            den += max(x, y) ** 0.5
        return num / den if den else 0.0

    def best(self, cands_s, cands_d, threshold, margin):
        """pairs of candidates which are the best for each other by a margin"""
        cs = [s for s in cands_s if s not in self.s2d and s in self.src.funcs]
        cd = [d for d in cands_d if d not in self.d2s and d in self.dst.funcs]
        if not cs or not cd or len(cs) * len(cd) > 4000:
            return []
        sc = {(s, d): self.score(self.src.funcs[s], self.dst.funcs[d]) for s in cs for d in cd}
        out = []
        for s in cs:
            row = sorted(((sc[s, d], d) for d in cd), reverse=True)
            v, d = row[0]
            second = row[1][0] if len(row) > 1 else 0.0
            # small functions look alike: they need more evidence
            size = min(self.src.funcs[s].insns, self.dst.funcs[d].insns)
            extra = 0.25 if size < 6 else 0.12 if size < 12 else 0.0
            if v < min(threshold + extra, 0.95) or v - second < margin + extra / 2:
                continue
            col = sorted((sc[s2, d] for s2 in cs), reverse=True)
            if col[0] > v or (len(col) > 1 and col[0] - col[1] < margin + extra / 2):
                continue
            out.append((s, d, v))
        return out

    def spread(self, threshold, margin):
        """from the paired functions to their callees, callers and code pointers"""
        added = 0
        for s, d in list(self.s2d.items()):
            fs, fd = self.src.funcs.get(s), self.dst.funcs.get(d)
            if not fs or not fd:
                continue
            for cs, cd, how in ((fs.callees, fd.callees, "callee"), (fs.callers, fd.callers, "caller"),
                                (fs.pointers, fd.pointers, "pointer")):
                for a, b, v in self.best(set(cs), set(cd), threshold, margin):
                    added += self.pair(a, b, how, v)
        return added

    def rare(self, threshold, margin, max_df=6):
        """candidates which share a token few functions have"""
        limit = math.log(self.total / max_df)
        index = collections.defaultdict(lambda: ([], []))
        for side, prog, paired in ((0, self.src, self.s2d), (1, self.dst, self.d2s)):
            for a, f in prog.funcs.items():
                if a not in paired:
                    for t in f.tokens:
                        if self.idf[t] > limit:
                            index[t][side].append(a)
        added = 0
        for t, (ls, ld) in index.items():
            if ls and ld and len(ls) * len(ld) <= 16:
                for a, b, v in self.best(set(ls), set(ld), threshold, margin):
                    added += self.pair(a, b, "rare " + t[0], v)
        return added

    def run(self, log=print):
        for threshold, margin in STEPS:
            for _ in range(20):
                if not self.spread(threshold, margin) + self.rare(threshold + 0.1, margin):
                    break
            log("threshold %.2f: %d pairs" % (threshold, len(self.s2d)))


def load(source_dll, source_dbg, target_dll):
    """images of both DLLs, {source rva: name} and the function symbols of the source"""
    dbg = dbg2pdb.read_symbols(source_dbg, source_dll)
    src, dst = ps.Image(source_dll), ps.Image(target_dll)
    if (dbg.stamp, dbg.size_of_image) != (src.stamp, src.size):
        sys.exit("%s does not belong to %s" % (source_dbg, source_dll))
    from_keys, from_vals = dbg2pdb.omap_tables(dbg.omap_from)
    publics, orig, _, _ = dbg2pdb.collect_publics(dbg, None)
    names = {}
    functions = set()
    for name, seg, off, flags in publics:
        rva = orig[seg - 1].va + off
        if from_keys:
            rva = dbg2pdb.omap_lookup(from_keys, from_vals, rva)
        if rva:
            names.setdefault(rva, name.decode("latin-1"))
            if flags & 2:
                functions.add(rva)
    return src, dst, names, functions


def match(source_dll, source_dbg, target_dll, anchors=None, log=print):
    """returns the Matcher with the pairs, {source rva: name}, the images"""
    src_img, dst_img, names, functions = load(source_dll, source_dbg, target_dll)
    common = sorted(o for o in dst_img.ordinals if o in src_img.ordinals)
    src = Program(src_img, functions | set(src_img.ordinals.values()))
    dst = Program(dst_img, set(dst_img.ordinals.values()))
    log("functions: source %d (%d with a symbol), target %d" % (len(src.funcs), len(functions), len(dst.funcs)))
    mt = Matcher(src, dst)
    for o in common if anchors is None else anchors(common):
        mt.pair(src_img.ordinals[o], dst_img.ordinals[o], "export")
    if src_img.entry and dst_img.entry:
        mt.pair(src_img.entry, dst_img.entry, "entry")
    by_import = {v: k for k, v in dst.thunks.items()}
    for s, imp in src.thunks.items():
        if imp in by_import:
            mt.pair(s, by_import[imp], "thunk")
    mt.run(log)
    log("pairs by how they were found: %s" % ", ".join("%s=%d" % kv for kv in sorted(mt.stats.items())))
    return mt, names, src_img, dst_img, common


def main():
    parser = argparse.ArgumentParser(description="Pair the functions of two DLLs built by different compilers")
    parser.add_argument("source_dll")
    parser.add_argument("source_dbg")
    parser.add_argument("target_dll")
    parser.add_argument("--check", action="store_true", help="start from every second export only and verify the others")
    parser.add_argument("-o", "--output", help="text file for the pairs")
    args = parser.parse_args()
    mt, names, src_img, dst_img, common = match(args.source_dll, args.source_dbg, args.target_dll,
                                                (lambda c: c[0::2]) if args.check else None)
    named = sum(1 for s in mt.s2d if s in names)
    print("paired functions which have a name in the source: %d" % named)
    if args.check:
        src_aliases = collections.defaultdict(set)
        dst_aliases = collections.defaultdict(set)
        for name, rva in src_img.exports.items():
            src_aliases[rva].add(name)
        for name, rva in dst_img.exports.items():
            dst_aliases[rva].add(name)
        ok = folded = bad = unreached = 0
        for o in common[1::2]:
            s, d = src_img.ordinals[o], dst_img.ordinals[o]
            got = mt.d2s.get(d)
            if got == s:
                ok += 1
            elif got is None:
                unreached += 1
            elif src_aliases[got] & dst_aliases[d]:
                # the target has folded both functions into one
                folded += 1
            else:
                bad += 1
                print("wrong: %s paired with %s" % (names.get(s, "%X" % s), names.get(got, "%X" % got)))
        print("check on the %d exports not used as starting points: %d correct, %d folded with another export,"
              " %d wrong, %d not reached" % (len(common[1::2]), ok, folded, bad, unreached))
    if args.output:
        with open(args.output, "w") as f:
            for s, d in sorted(mt.s2d.items(), key=lambda kv: kv[1]):
                f.write("%08X %08X %.2f %s %s\n" % (d, s, mt.scores[s], mt.how[s], names.get(s, "-")))


if __name__ == "__main__":
    main()
