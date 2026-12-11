#!/usr/bin/env python3
"""
dbg2pdb.py - converts an old-style .DBG symbol file to a PDB 7.0 file.

Takes the COFF symbol table, COFF line numbers, FPO records and OMAP tables
found in the .DBG and writes them as public symbols, C13 line information of
a single module and FPO/OMAP/section header streams, so that DIA based tools
(dbghelp, WinDbg, Visual Studio) apply OMAP themselves.

Optionally merges the public symbols of the companion PDB 2.0 ("JG") file
the .DBG points to. A PDB 2.0 file can also be the input itself: it has to
contain the OMAP tables, and the DLL it belongs to is needed too.

The PDB keeps the signature/age of the NB10 record inside the .DBG, so the
original chain DLL -> .DBG -> .PDB continues to work with the new file.

With --dbg a small new .DBG is written as well: nothing but the link from the
DLL to the new PDB. The PDB gets a signature of its own then, which keeps it
apart from the original PDB the symbol server may have. (A PDB 2.0 input is
what the DLL itself points to, so there the signature stays.)

With --dll the functions with a standard stack frame get FPO records as well.
Microsoft's files have these for the other functions only, and then dbghelp
does not trust ebp but searches the stack for anything that looks like a
return address, so it lists calls which are long over or loses the rest of
the call stack.

usage: dbg2pdb.py input.dbg [--dll input.dll] [-o output.pdb] [--dbg output.dbg] [--pdb old.pdb] [--force]
       dbg2pdb.py input.pdb --dll input.dll -o output.pdb [--dbg output.dbg] [--force]
"""
import argparse
import bisect
import collections
import hashlib
import os
import struct
import sys

BLOCK = 4096
IPHR_HASH = 4096
S_PUB32 = 0x110E
S_PUB32_ST = 0x1009
S_PUB32_16T = 0x0203
IMAGE_SCN_MEM_EXECUTE = 0x20000000
IMAGE_SCN_MEM_READ = 0x40000000
IMAGE_SCN_MEM_WRITE = 0x80000000
DEBUG_TYPE_COFF = 1
DEBUG_TYPE_CODEVIEW = 2
DEBUG_TYPE_FPO = 3
DEBUG_TYPE_MISC = 4
DEBUG_TYPE_OMAP_TO_SRC = 7
DEBUG_TYPE_OMAP_FROM_SRC = 8
FRAME_NONFPO = 3
FPO_USE_BP = 0x10
STANDARD_PROLOG = b"\x55\x8B\xEC"    # push ebp; mov ebp, esp
JG_MAGIC = b"Microsoft C/C++ program database 2.00"


def u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def cstr(b, o):
    return bytes(b[o:b.index(b"\0", o)])


def align(n, a):
    return (n + a - 1) & ~(a - 1)


def omap_lookup(keys, values, rva):
    i = bisect.bisect_right(keys, rva) - 1
    if i < 0 or values[i] == 0:
        return 0
    return values[i] + rva - keys[i]


def omap_tables(raw):
    """splits a raw OMAP table into addresses and the addresses they map to"""
    flat = struct.unpack_from("<%dI" % (len(raw) // 4), raw)
    return flat[0::2], flat[1::2]


def hash_v1(s):
    """PDB hashStringV1 - used by the GSI/PSGSI hash and by the named stream map."""
    n = len(s) & ~3
    r = 0
    for (v,) in struct.iter_unpack("<I", s[:n]):
        r ^= v
    rem = s[n:]
    if len(rem) >= 2:
        r ^= u16(rem, 0)
        rem = rem[2:]
    if len(rem) == 1:
        r ^= rem[0]
    r |= 0x20202020
    r ^= r >> 11
    return (r ^ (r >> 16)) & 0xFFFFFFFF


# --------------------------------------------------------------------------
# input: .DBG
# --------------------------------------------------------------------------
class Section:
    def __init__(self, raw):
        self.raw = bytes(raw)
        self.name = self.raw[:8]
        self.vsize, self.va, self.rawsize, self.rawptr = struct.unpack_from("<4I", self.raw, 8)
        self.chars = u32(self.raw, 36)

    def pack(self):
        return self.name + struct.pack("<4I", self.vsize, self.va, self.rawsize, self.rawptr) + self.raw[24:36] + struct.pack("<I", self.chars)


class Dbg:
    def __init__(self, data):
        if data[:2] != b"DI":
            raise ValueError("not a .DBG file (missing DI signature)")
        (_, _, self.machine, self.chars, self.stamp, self.checksum, self.image_base, self.size_of_image,
         nsec, exp_size, dir_size, self.sec_align) = struct.unpack_from("<4H8I", data, 0)
        self.sections = [Section(data[48 + i * 40:88 + i * 40]) for i in range(nsec)]
        self.export_names = data[48 + nsec * 40:48 + nsec * 40 + exp_size]
        self.dir = {}
        o = 48 + nsec * 40 + exp_size
        for i in range(dir_size // 28):
            kind, size, _, ptr = struct.unpack_from("<4I", data, o + i * 28 + 12)
            self.dir[kind] = data[ptr:ptr + size]
        self.fpo = self.dir.get(DEBUG_TYPE_FPO, b"")
        self.omap_to = self.dir.get(DEBUG_TYPE_OMAP_TO_SRC, b"")
        self.omap_from = self.dir.get(DEBUG_TYPE_OMAP_FROM_SRC, b"")
        self.pdb_name, self.pdb_sig, self.pdb_age = None, None, None
        cv = self.dir.get(DEBUG_TYPE_CODEVIEW, b"")
        if cv[:4] == b"NB10":
            self.pdb_sig, self.pdb_age = struct.unpack_from("<2I", cv, 8)
            self.pdb_name = cstr(cv, 16).decode("latin-1")
        self.symbols = self._read_coff(self.dir.get(DEBUG_TYPE_COFF, b""))
        self.lines = self._read_coff_lines(self.dir.get(DEBUG_TYPE_COFF, b""))

    @staticmethod
    def _read_coff_lines(coff):
        """
        Returns list of (source file name, section number, rva, size, [(rva, line number)]): one entry for
        every piece of code which comes from one source file and has line numbers.
        A .file record names the source of the section symbols after it; a line number record belongs to
        the piece its address falls in (the line number table itself is not kept in the order of the symbols).
        """
        if len(coff) < 32:
            return []
        count, first, line_count, first_line = struct.unpack_from("<4I", coff, 0)
        pieces = {}
        source = b""
        idx = 0
        while idx < count:
            o = first + idx * 18
            value, sec, kind, sclass, naux = struct.unpack_from("<IhHBB", coff, o + 8)
            if sclass == 103:
                source = bytes(coff[o + 18:o + 18 + 18 * naux]).split(b"\0")[0]
            elif sclass == 3 and naux and kind != 0x20 and sec > 0:
                size = u32(coff, o + 18)
                if u16(coff, o + 24) and size:
                    pieces.setdefault(value, (source, sec, value, size, []))
            idx += 1 + naux
        starts = sorted(pieces)
        for i in range(line_count):
            rva, line = struct.unpack_from("<IH", coff, first_line + i * 6)
            # line 0 marks the start of a function and carries a symbol index instead of an address
            k = bisect.bisect_right(starts, rva) - 1
            if line and k >= 0 and rva < starts[k] + pieces[starts[k]][3]:
                pieces[starts[k]][4].append((rva, line))
        return [(p[0], p[1], p[2], p[3], sorted(p[4])) for p in (pieces[s] for s in starts) if p[4]]

    @staticmethod
    def _read_coff(coff):
        """returns list of (name, section number, rva, is_function)"""
        result = []
        if len(coff) < 32:
            return result
        count = u32(coff, 0)
        first = u32(coff, 4)
        strtab = first + count * 18
        idx = 0
        while idx < count:
            o = first + idx * 18
            if u32(coff, o) == 0:
                name = cstr(coff, strtab + u32(coff, o + 4))
            else:
                name = bytes(coff[o:o + 8]).rstrip(b"\0")
            value, sec, kind, sclass, naux = struct.unpack_from("<IhHBB", coff, o + 8)
            # external (2) and static (3) symbols; a static with aux records is a section symbol unless it is a function
            if sec > 0 and name and (sclass == 2 or (sclass == 3 and (naux == 0 or kind == 0x20))):
                result.append((name, sec, value, kind == 0x20))
            idx += 1 + naux
        return result


# --------------------------------------------------------------------------
# input: PDB 2.0 (optional)
# --------------------------------------------------------------------------
def read_jg_streams(data):
    if not data.startswith(JG_MAGIC):
        raise ValueError("not a PDB 2.0 file")
    page = u32(data, 0x2C)
    root_size = u32(data, 0x34)

    def read_pages(pages, size):
        return b"".join(data[pn * page:(pn + 1) * page] for pn in pages)[:size]

    root = read_pages(struct.unpack_from("<%dH" % ((root_size + page - 1) // page), data, 0x3C), root_size)
    count = u16(root, 0)
    o = 4 + count * 8
    streams = []
    for i in range(count):
        size = u32(root, 4 + i * 8)
        if size == 0xFFFFFFFF:
            size = 0
        n = (size + page - 1) // page
        streams.append(read_pages(struct.unpack_from("<%dH" % n, root, o), size))
        o += n * 2
    return streams


def read_jg_publics(data):
    """returns (signature, age, list of (name, segment, offset)) from a PDB 2.0 file"""
    streams = read_jg_streams(data)
    sig, age = struct.unpack_from("<2I", streams[1], 4)
    dbi = streams[3]
    symrec = streams[u16(dbi, 20) if u32(dbi, 0) == 0xFFFFFFFF else u16(dbi, 4)]
    publics = []
    o = 0
    while o + 4 <= len(symrec):
        size, kind = struct.unpack_from("<2H", symrec, o)
        if size < 2:
            break
        if kind == S_PUB32_ST:
            off, seg, n = struct.unpack_from("<IHB", symrec, o + 8)
            publics.append((bytes(symrec[o + 15:o + 15 + n]), seg, off))
        elif kind == S_PUB32_16T:
            off, seg, _, n = struct.unpack_from("<IHHB", symrec, o + 4)
            publics.append((bytes(symrec[o + 13:o + 13 + n]), seg, off))
        elif kind == S_PUB32:
            off, seg = struct.unpack_from("<IH", symrec, o + 8)
            publics.append((cstr(symrec, o + 14), seg, off))
        o += size + 2
    return sig, age, publics


class Jg:
    """PDB 2.0 with OMAP tables and the DLL it belongs to, presented the way the Dbg class presents a .DBG file"""

    def __init__(self, data, dll):
        streams = read_jg_streams(data)
        dbi = streams[3]
        if u32(dbi, 0) != 0xFFFFFFFF:
            raise ValueError("the PDB 2.0 file is too old")
        sizes = struct.unpack_from("<5iI2i", dbi, 24)
        o = 64 + sum(sizes[:5]) + sizes[7]
        index = struct.unpack_from("<%dH" % (sizes[6] // 2), dbi, o) + (0xFFFF,) * 6

        def debug_stream(slot):
            return streams[index[slot]] if index[slot] < len(streams) else b""

        self.fpo, self.omap_to, self.omap_from = debug_stream(0), debug_stream(3), debug_stream(4)
        if not self.omap_to or not self.omap_from:
            raise ValueError("the PDB 2.0 file has no OMAP tables")
        pe = u32(dll, 0x3C)
        opt = pe + 24
        self.machine, nsec, self.stamp = struct.unpack_from("<2HI", dll, pe + 4)
        opt_size, self.chars = struct.unpack_from("<2H", dll, pe + 20)
        self.image_base, self.sec_align = struct.unpack_from("<2I", dll, opt + 28)
        self.size_of_image, self.checksum = u32(dll, opt + 56), u32(dll, opt + 64)
        self.sections = [Section(dll[opt + opt_size + i * 40:opt + opt_size + i * 40 + 40]) for i in range(nsec)]
        if debug_stream(5) != b"".join(s.pack() for s in self.sections):
            raise ValueError("the PDB 2.0 file does not belong to the DLL")
        self.export_names = b""
        self.pdb_name = None
        self.pdb_sig, self.pdb_age, publics = read_jg_publics(data)
        bases = self._find_bases(publics, self._read_exports(dll))
        self.symbols = [(name, seg, bases[seg] + off, False) for name, seg, off in publics if seg in bases]
        self.lines = []

    def _read_exports(self, dll):
        """returns list of (name, rva)"""
        def at(rva):
            s = next(s for s in self.sections if s.va <= rva < s.va + s.vsize)
            return rva - s.va + s.rawptr

        directory = u32(dll, u32(dll, 0x3C) + 24 + 96)
        if not directory:
            return []
        _, _, count, funcs, names, ords = struct.unpack_from("<6I", dll, at(directory) + 16)
        result = []
        for i in range(count):
            name = cstr(dll, at(u32(dll, at(names) + i * 4)))
            result.append((name, u32(dll, at(funcs) + u16(dll, at(ords) + i * 2) * 4)))
        return result

    def _find_bases(self, publics, exports):
        """where the sections were before the reordering, the file does not tell it: segment -> rva"""
        def plain(name):
            return name.lstrip(b"_").split(b"@")[0]

        to_keys, to_vals = omap_tables(self.omap_to)
        bases = {}
        by_name = collections.defaultdict(set)
        for name, seg, off in publics:
            by_name[plain(name)].add((seg, off))
        votes = collections.defaultdict(collections.Counter)
        for name, rva in exports:
            found = by_name.get(plain(name), ())
            rva = omap_lookup(to_keys, to_vals, rva)
            if len(found) == 1 and rva:
                for seg, off in found:
                    votes[seg][rva - off] += 1
        from_keys = omap_tables(self.omap_from)[0]
        extents = collections.defaultdict(int)
        for name, seg, off in publics:
            extents[seg] = max(extents[seg], off)
        end = 0
        for seg in range(1, len(self.sections) + 1):
            if votes[seg]:
                # exported functions are known on both sides
                bases[seg] = votes[seg].most_common(1)[0][0]
            elif seg in extents:
                # a section starts a new page and a new piece of the OMAP table
                start = align(end, self.sec_align)
                bases[seg] = next((k for k in from_keys if k >= start and k % self.sec_align == 0), start)
            else:
                continue
            end = bases[seg] + extents[seg] + 1
        return bases


def read_symbols(path, dll_path=None):
    """Dbg or Jg object, whatever the file is"""
    with open(path, "rb") as f:
        data = f.read()
    if not data.startswith(JG_MAGIC):
        return Dbg(data)
    if not dll_path:
        raise ValueError("a PDB 2.0 file needs the DLL it belongs to")
    with open(dll_path, "rb") as f:
        return Jg(data, f.read())


# --------------------------------------------------------------------------
# output: MSF 7.0 container
# --------------------------------------------------------------------------
def write_msf(path, streams):
    blocks = []

    def alloc(payload):
        # blocks 1 and 2 of every BLOCK-sized interval belong to the free page maps
        if len(blocks) % BLOCK == 1:
            blocks.append(None)
            blocks.append(None)
        blocks.append(payload.ljust(BLOCK, b"\0"))
        return len(blocks) - 1

    alloc(b"")
    stream_blocks = [[alloc(s[i:i + BLOCK]) for i in range(0, len(s), BLOCK)] for s in streams]
    directory = struct.pack("<I", len(streams)) + b"".join(struct.pack("<I", len(s)) for s in streams)
    directory += b"".join(struct.pack("<%dI" % len(b), *b) for b in stream_blocks)
    dir_blocks = [alloc(directory[i:i + BLOCK]) for i in range(0, len(directory), BLOCK)]
    if len(dir_blocks) * 4 > BLOCK:
        raise ValueError("stream directory too large")
    block_map = alloc(struct.pack("<%dI" % len(dir_blocks), *dir_blocks))
    if len(blocks) % BLOCK in (1, 2):
        blocks.extend([None] * (3 - len(blocks) % BLOCK))
    fpm_count = (len(blocks) + BLOCK - 1) // BLOCK
    bitmap = bytearray(b"\xff" * (fpm_count * BLOCK))
    for i in range(len(blocks)):
        bitmap[i // 8] &= ~(1 << (i % 8)) & 0xFF
    for i in range(fpm_count):
        blocks[i * BLOCK + 1] = bytes(bitmap[i * BLOCK:(i + 1) * BLOCK])
        blocks[i * BLOCK + 2] = b"\xff" * BLOCK
    blocks[0] = (b"Microsoft C/C++ MSF 7.00\r\n\x1aDS\0\0\0" + struct.pack("<6I", BLOCK, 1, len(blocks), len(directory), 0, block_map)).ljust(BLOCK, b"\0")
    with open(path, "wb") as f:
        for b in blocks:
            f.write(b)
    return len(blocks) * BLOCK


# --------------------------------------------------------------------------
# output: PDB streams
# --------------------------------------------------------------------------
def build_string_table(strings=()):
    """PDBStringTable (the /names stream and the EC substream); returns (table, offset of every string)"""
    buf = bytearray(b"\0")
    offsets = {}
    for s in strings:
        if s not in offsets:
            offsets[s] = len(buf)
            buf += s + b"\0"
    capacity = max(1, len(offsets) * 2 + 1)
    slots = [0] * capacity
    for s, offset in offsets.items():
        h = hash_v1(s) % capacity
        while slots[h]:
            h = (h + 1) % capacity
        slots[h] = offset
    table = struct.pack("<3I", 0xEFFEEFFE, 1, len(buf)) + bytes(buf)
    table += struct.pack("<I", capacity) + struct.pack("<%dI" % capacity, *slots) + struct.pack("<I", len(offsets))
    return table, offsets


def build_module_stream(lines, name_offsets):
    """
    C13 line information of the only module: lines is a list of (source file, segment, offset, size, [(offset, line)]).
    Returns (module stream, size of the symbols part, size of the C13 part, list of source files).
    """
    files = []
    checksum_at = {}
    checksums = bytearray()
    for source in sorted(set(piece[0] for piece in lines)):
        checksum_at[source] = len(checksums)
        files.append(source)
        # name, no checksum, padding
        checksums += struct.pack("<I2B2x", name_offsets[source], 0, 0)
    c13 = bytearray()
    for source, seg, off, size, entries in lines:
        body = struct.pack("<IHHI", off, seg, 0, size)
        body += struct.pack("<3I", checksum_at[source], len(entries), 12 + 8 * len(entries))
        body += b"".join(struct.pack("<2I", max(0, o - off), 0x80000000 | (line & 0xFFFFFF)) for o, line in entries)
        c13 += struct.pack("<2I", 0xF2, len(body)) + body
    if files:
        c13 += struct.pack("<2I", 0xF4, len(checksums)) + checksums
    return struct.pack("<I", 4) + bytes(c13) + struct.pack("<I", 0), 4, len(c13), files


def build_info_stream(signature, age, guid, named_streams):
    strbuf = bytearray()
    capacity = 8
    slots = [None] * capacity
    for name, index in named_streams:
        h = (hash_v1(name) & 0xFFFF) % capacity
        while slots[h] is not None:
            h = (h + 1) % capacity
        slots[h] = (len(strbuf), index)
        strbuf += name + b"\0"
    present = sum(1 << i for i, s in enumerate(slots) if s is not None)
    out = struct.pack("<3I", 20000404, signature, age) + guid
    out += struct.pack("<I", len(strbuf)) + bytes(strbuf)
    out += struct.pack("<5I", len(named_streams), capacity, 1, present, 0)
    out += b"".join(struct.pack("<2I", *s) for s in slots if s is not None)
    out += struct.pack("<2I", 0, 20140508)
    return out


def build_tpi_stream(hash_stream):
    return struct.pack("<5I2H2I6i", 20040203, 56, 0x1000, 0x1000, 0, hash_stream, 0xFFFF, 4, 0x3FFFF, 0, 0, 0, 0, 0, 0)


def build_gsi_hash(entries):
    """entries: list of (name bytes, offset in the symbol record stream)"""
    buckets = collections.defaultdict(list)
    for name, offset in entries:
        buckets[hash_v1(name) % IPHR_HASH].append((len(name), name.lower(), offset))
    records = bytearray()
    bitmap = [0] * ((IPHR_HASH + 32) // 32)
    starts = []
    count = 0
    for b in sorted(buckets):
        bitmap[b // 32] |= 1 << (b % 32)
        starts.append(count * 12)
        for _, _, offset in sorted(buckets[b]):
            records += struct.pack("<2I", offset + 1, 1)
            count += 1
    tail = struct.pack("<%dI" % len(bitmap), *bitmap) + struct.pack("<%dI" % len(starts), *starts)
    return struct.pack("<4I", 0xFFFFFFFF, 0xF12F091A, len(records), len(tail)) + bytes(records) + tail


def build_symbols(publics):
    """publics: list of (name, segment, offset, flags) -> (symbol record stream, publics stream)"""
    records = bytearray()
    entries = []
    addr_map = []
    for name, seg, off, flags in publics:
        body = struct.pack("<H2IH", S_PUB32, flags, off, seg) + name + b"\0"
        body += b"\0" * (-(len(body) + 2) % 4)
        entries.append((name, len(records)))
        addr_map.append((seg, off, name, len(records)))
        records += struct.pack("<H", len(body)) + body
    gsi = build_gsi_hash(entries)
    addr_map.sort()
    stream = struct.pack("<4IH2x2I", len(gsi), len(addr_map) * 4, 0, 0, 0, 0, 0) + gsi
    stream += struct.pack("<%dI" % len(addr_map), *(a[3] for a in addr_map))
    return bytes(records), stream


def build_dbi_stream(age, machine, sections, module_name, streams, dbg_header, module=None):
    """module: (stream index, size of its symbols, size of its C13 lines, source files) of the only module"""
    def contrib(index, sec):
        return struct.pack("<H2x2iIH2x2I", index, 0, sec.vsize, sec.chars, 0, 0, 0)

    mod_stream, sym_size, c13_size, files = module or (0xFFFF, 0, 0, [])
    mod_info = struct.pack("<I", 0) + contrib(1, sections[0]) + struct.pack("<2H3IH2x3I", 0, mod_stream, sym_size, 0, c13_size, len(files), 0, 0, 0)
    mod_info += module_name + b"\0" + module_name + b"\0"
    mod_info += b"\0" * (-len(mod_info) % 4)
    sec_contrib = struct.pack("<I", 0xEFFE0000 + 19970605) + b"".join(contrib(i + 1, s) for i, s in enumerate(sections))
    sec_map = struct.pack("<2H", len(sections) + 1, len(sections) + 1)
    for i, s in enumerate(sections):
        flags = 0x108
        if s.chars & IMAGE_SCN_MEM_READ:
            flags |= 1
        if s.chars & IMAGE_SCN_MEM_WRITE:
            flags |= 2
        if s.chars & IMAGE_SCN_MEM_EXECUTE:
            flags |= 4
        sec_map += struct.pack("<6H2I", flags, 0, 0, i + 1, 0xFFFF, 0xFFFF, 0, s.vsize)
    sec_map += struct.pack("<6H2I", 0x208, 0, 0, len(sections) + 1, 0xFFFF, 0xFFFF, 0, 0xFFFFFFFF)
    names = b"".join(f + b"\0" for f in files)
    name_at = []
    position = 0
    for f in files:
        name_at.append(position)
        position += len(f) + 1
    file_info = struct.pack("<4H", 1, len(files), 0, len(files)) + struct.pack("<%dI" % len(files), *name_at) + names
    file_info += b"\0" * (-len(file_info) % 4)
    ec = build_string_table()[0]
    ec += b"\0" * (-len(ec) % 4)
    dbg_hdr = struct.pack("<11H", *dbg_header)
    header = struct.pack("<iIIHHHHHH", -1, 19990903, age, streams["globals"], 0x8E1D, streams["publics"], 0, streams["symrec"], 0)
    header += struct.pack("<5iI2i2HI", len(mod_info), len(sec_contrib), len(sec_map), len(file_info), 0, 0, len(dbg_hdr), len(ec), 0, machine, 0)
    return header + mod_info + sec_contrib + sec_map + file_info + ec + dbg_hdr


# --------------------------------------------------------------------------
# conversion
# --------------------------------------------------------------------------
def build_orig_sections(dbg, symbols, forced_bases):
    """Synthesizes the pre-OMAP section table the symbol addresses refer to."""
    ranges = {}
    for _, sec, rva, _ in symbols:
        lo, hi = ranges.get(sec, (rva, rva))
        ranges[sec] = (min(lo, rva), max(hi, rva))
    count = max([len(dbg.sections)] + list(ranges))
    result = []
    prev_end = 0
    prev_symbol = -1
    for i in range(1, count + 1):
        sec = Section(dbg.sections[min(i, len(dbg.sections)) - 1].raw)
        if i in forced_bases:
            sec.va = forced_bases[i]
        elif i in ranges:
            sec.va = ranges[i][0] & ~(dbg.sec_align - 1)
        elif i > 1:
            sec.va = align(prev_end, dbg.sec_align)
        # the size at hand is that of the section after the reordering, before it the section may have been smaller
        if sec.va <= prev_symbol:
            raise ValueError("cannot synthesize original section table: section %d overlaps the previous one" % i)
        prev_symbol = sec.va
        if i in ranges:
            sec.vsize = max(sec.vsize, ranges[i][1] - sec.va + 1)
            prev_symbol = max(prev_symbol, ranges[i][1])
        prev_end = sec.va + sec.vsize
        result.append(sec)
    for i in range(len(result) - 1):
        result[i].vsize = result[i + 1].va - result[i].va
    return result


def collect_publics(dbg, old_pdb_path=None):
    """returns (publics as (name, segment, offset, flags), section table they refer to, PDB signature, PDB age)"""
    symbols = {}
    for name, sec, rva, is_func in dbg.symbols:
        symbols.setdefault((name, rva), (sec, is_func))
    print("DBG: stamp=%08X image size=%X sections=%d COFF symbols=%d FPO records=%d OMAP to/from=%d/%d"
          % (dbg.stamp, dbg.size_of_image, len(dbg.sections), len(symbols), len(dbg.fpo) // 16, len(dbg.omap_to) // 8, len(dbg.omap_from) // 8))
    signature, age = dbg.pdb_sig, dbg.pdb_age
    forced_bases = {}
    merged = 0
    if old_pdb_path:
        with open(old_pdb_path, "rb") as f:
            old_sig, old_age, old_publics = read_jg_publics(f.read())
        if signature is not None and (old_sig, old_age) != (signature, age):
            print("WARNING: %s has signature %08X age %d but the DBG expects %08X age %d" % (old_pdb_path, old_sig, old_age, signature, age))
        # the section bases of the old PDB are found by matching its publics to the COFF symbols by name
        by_name = collections.defaultdict(list)
        for (name, rva), (sec, _) in symbols.items():
            by_name[name].append(rva)
        votes = collections.defaultdict(collections.Counter)
        for name, seg, off in old_publics:
            if len(by_name.get(name, ())) == 1:
                votes[seg][by_name[name][0] - off] += 1
        forced_bases = {seg: c.most_common(1)[0][0] for seg, c in votes.items()}
        for name, seg, off in old_publics:
            if seg in forced_bases and (name, forced_bases[seg] + off) not in symbols:
                symbols[(name, forced_bases[seg] + off)] = (seg, False)
                merged += 1
        print("PDB 2.0: publics=%d, added %d not present in the COFF table, section bases %s"
              % (len(old_publics), merged, ", ".join("%d=%X" % kv for kv in sorted(forced_bases.items()))))
    if signature is None:
        signature, age = dbg.stamp, 1
    sym_list = [(name, sec, rva, is_func) for (name, rva), (sec, is_func) in symbols.items()]
    has_omap = bool(dbg.omap_from) and bool(dbg.omap_to)
    orig = build_orig_sections(dbg, sym_list, forced_bases) if has_omap else dbg.sections
    publics = []
    for name, sec, rva, is_func in sym_list:
        if not has_omap:
            # without OMAP the symbol may sit in any section of the final image
            sec = next((i + 1 for i, s in enumerate(orig) if s.va <= rva < s.va + max(s.vsize, 1)), 0)
        if not 1 <= sec <= len(orig) or rva < orig[sec - 1].va:
            continue
        flags = 0
        if orig[sec - 1].chars & IMAGE_SCN_MEM_EXECUTE:
            flags |= 1
        if is_func:
            flags |= 2
        publics.append((name, sec, rva - orig[sec - 1].va, flags))
    publics.sort(key=lambda p: (p[1], p[2], p[0]))
    return publics, orig, signature, age


def collect_lines(dbg, orig_sections):
    """line numbers of the DBG as (source file, segment, offset, size, [(offset, line)]) in terms of orig_sections"""
    result = []
    for source, sec, rva, size, entries in dbg.lines:
        if 1 <= sec <= len(orig_sections) and rva >= orig_sections[sec - 1].va:
            base = orig_sections[sec - 1].va
            result.append((source, sec, rva - base, size, [(a - base, line) for a, line in entries]))
    return result


def lay_out_image(dll):
    """contents of a PE file the way they are in memory, without the relocations"""
    pe = u32(dll, 0x3C)
    sectab = pe + 24 + u16(dll, pe + 20)
    mem = bytearray(u32(dll, pe + 80))
    for i in range(u16(dll, pe + 6)):
        s = Section(dll[sectab + i * 40:sectab + i * 40 + 40])
        n = min(s.rawsize, s.vsize)
        mem[s.va:s.va + n] = dll[s.rawptr:s.rawptr + n]
    return bytes(mem)


def add_standard_frames(fpo, publics, orig_sections, omap_from, mem):
    """FPO records plus those of the functions which have none and set up ebp; mem is the final image as it is in memory"""
    records = [struct.unpack_from("<IIIHBB", fpo, i) for i in range(0, len(fpo), 16)]
    starts = [r[0] for r in records]
    keys, values = omap_tables(omap_from)
    added = []
    for number, section in enumerate(orig_sections, 1):
        if not section.chars & IMAGE_SCN_MEM_EXECUTE:
            continue
        places = sorted(set(section.va + offset for _, seg, offset, _ in publics if seg == number))
        for start, end in zip(places, places[1:] + [section.va + section.vsize]):
            i = bisect.bisect_right(starts, start)
            if i and start < starts[i - 1] + records[i - 1][1]:
                continue
            if i < len(starts):
                end = min(end, starts[i])
            rva = omap_lookup(keys, values, start) if keys else start
            if rva and end > start and mem[rva:rva + 3] == STANDARD_PROLOG:
                added.append((start, end - start, 0, 0, len(STANDARD_PROLOG), FRAME_NONFPO << 6 | FPO_USE_BP))
    print("FPO records: %d, added %d for functions with a standard stack frame" % (len(records), len(added)))
    return b"".join(struct.pack("<IIIHBB", *r) for r in sorted(records + added))


def write_pdb(out_path, publics, orig_sections, final_sections, fpo, omap_to, omap_from, signature, age, machine, stamp, size_of_image, lines=()):
    """publics and lines refer to orig_sections; when OMAP tables are given these differ from the sections of the image"""
    has_omap = bool(omap_from) and bool(omap_to)
    symrec, publics_stream = build_symbols(publics)
    guid = hashlib.md5(struct.pack("<3I", stamp, size_of_image, signature) + symrec).digest()
    streams = [b""] * 11
    index = {"pdb": 1, "tpi": 2, "dbi": 3, "ipi": 4, "names": 5, "tpihash": 6, "ipihash": 7, "globals": 8, "publics": 9, "symrec": 10}
    dbg_header = [0xFFFF] * 11

    def add(slot, payload):
        if payload:
            dbg_header[slot] = len(streams)
            streams.append(bytes(payload))

    add(0, fpo)
    if has_omap:
        add(3, omap_to)
        add(4, omap_from)
    add(5, b"".join(s.pack() for s in final_sections))
    if has_omap:
        add(10, b"".join(s.pack() for s in orig_sections))
    module_name = os.path.splitext(os.path.basename(out_path))[0].encode("latin-1", "replace")
    streams[index["pdb"]] = build_info_stream(signature, age, guid, [(b"/names", index["names"])])
    streams[index["tpi"]] = build_tpi_stream(index["tpihash"])
    streams[index["ipi"]] = build_tpi_stream(index["ipihash"])
    streams[index["names"]], name_offsets = build_string_table(sorted(set(piece[0] for piece in lines)))
    streams[index["globals"]] = build_gsi_hash([])
    streams[index["publics"]] = publics_stream
    streams[index["symrec"]] = symrec
    module = None
    if lines:
        module_stream, sym_size, c13_size, files = build_module_stream(lines, name_offsets)
        module = (len(streams), sym_size, c13_size, files)
        streams.append(module_stream)
    streams[index["dbi"]] = build_dbi_stream(age, machine, orig_sections if has_omap else final_sections, module_name, index, dbg_header, module)
    return write_msf(out_path, streams), guid


def write_dbg(out_path, source, signature, age, pdb_name, image_name, export_names=b""):
    """a .DBG with no symbols, only the link from an image to its PDB; source tells about the image, it is a Dbg, a Jg or the like"""
    cv = b"NB10" + struct.pack("<3I", 0, signature, age) + pdb_name.encode("latin-1") + b"\0"
    misc = struct.pack("<2IB3x", 1, 272, 0) + image_name.encode("latin-1").ljust(260, b"\0")
    sections = b"".join(s.pack() for s in source.sections)
    entries = [(DEBUG_TYPE_CODEVIEW, cv), (DEBUG_TYPE_MISC, misc)]
    offset = 48 + len(sections) + len(export_names) + 28 * len(entries)
    directory = b""
    blob = b""
    for kind, payload in entries:
        payload += b"\0" * (-len(payload) % 4)
        directory += struct.pack("<2I2H4I", 0, source.stamp, 0, 0, kind, len(payload), 0, offset + len(blob))
        blob += payload
    header = struct.pack("<4H8I8x", 0x4944, 0, source.machine, source.chars, source.stamp, source.checksum, source.image_base,
                         source.size_of_image, len(source.sections), len(export_names), len(directory), source.sec_align)
    data = header + sections + export_names + directory + blob
    with open(out_path, "wb") as f:
        f.write(data)
    print("DBG: %s size=%d" % (out_path, len(data)))


def convert(input_path, out_path, old_pdb_path, dll_path=None, new_dbg_path=None):
    dbg = read_symbols(input_path, dll_path)
    publics, orig, signature, age = collect_publics(dbg, old_pdb_path)
    if new_dbg_path and isinstance(dbg, Dbg):
        signature, age = dbg.stamp, 1
    lines = collect_lines(dbg, orig)
    fpo = dbg.fpo
    if dll_path:
        with open(dll_path, "rb") as f:
            dll = f.read()
        pe = u32(dll, 0x3C)
        if (u32(dll, pe + 8), u32(dll, pe + 80)) != (dbg.stamp, dbg.size_of_image):
            raise ValueError("%s does not belong to %s" % (input_path, dll_path))
        fpo = add_standard_frames(fpo, publics, orig, dbg.omap_from, lay_out_image(dll))
    else:
        print("WARNING: call stacks may be wrong as the DLL is not given (use --dll)")
    size, guid = write_pdb(out_path, publics, orig, dbg.sections, fpo, dbg.omap_to, dbg.omap_from, signature, age,
                           dbg.machine, dbg.stamp, dbg.size_of_image, lines)
    print("PDB 7.0: %s size=%d publics=%d line numbers=%d in %d source files signature=%08X age=%d guid=%s"
          % (out_path, size, len(publics), sum(len(p[4]) for p in lines), len(set(p[0] for p in lines)), signature, age, guid.hex().upper()))
    if dbg.omap_from and dbg.omap_to:
        print("original section table: " + ", ".join("%d:%s VA=%X size=%X" % (i + 1, s.name.rstrip(b"\0").decode("latin-1"), s.va, s.vsize) for i, s in enumerate(orig)))
    if new_dbg_path:
        pdb_name = os.path.basename(out_path)
        write_dbg(new_dbg_path, dbg, signature, age, pdb_name, os.path.splitext(pdb_name)[0] + ".DLL", dbg.export_names)


def main():
    parser = argparse.ArgumentParser(description="Convert an old-style .DBG symbol file or a PDB 2.0 to PDB 7.0")
    parser.add_argument("input", help="input .DBG file, or a PDB 2.0 file with OMAP tables")
    parser.add_argument("-o", "--output", help="output .PDB file (default: name from the NB10 record, next to the .DBG)")
    parser.add_argument("--dbg", metavar="OUTPUT", help="also write a small .DBG which links the DLL to the new PDB")
    parser.add_argument("--dll", help="the DLL the symbols belong to; needed for correct call stacks, required with a PDB 2.0 input")
    parser.add_argument("--pdb", help="companion PDB 2.0 file whose public symbols are merged in")
    parser.add_argument("--force", action="store_true", help="overwrite the output files if they exist")
    args = parser.parse_args()
    out_path = args.output
    if not out_path:
        with open(args.input, "rb") as f:
            data = f.read()
        if data.startswith(JG_MAGIC):
            sys.exit("-o is required when the input is a PDB 2.0 file")
        name = Dbg(data).pdb_name
        out_path = os.path.join(os.path.dirname(os.path.abspath(args.input)), name or os.path.splitext(os.path.basename(args.input))[0] + ".pdb")
    inputs = [os.path.abspath(p) for p in (args.input, args.pdb, args.dll) if p]
    for p in (out_path, args.dbg):
        if p and os.path.normcase(os.path.abspath(p)) in map(os.path.normcase, inputs):
            sys.exit("%s is both input and output" % p)
        if p and os.path.exists(p) and not args.force:
            sys.exit("%s already exists (use --force to overwrite)" % p)
    convert(args.input, out_path, args.pdb, args.dll, args.dbg)


if __name__ == "__main__":
    main()
