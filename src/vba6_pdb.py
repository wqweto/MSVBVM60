#!/usr/bin/env python3
"""
vba6_pdb.py - symbols for VBA6.DLL, the engine of the Visual Basic 6.0 IDE.

The official VBA6.dbg has no names: no COFF symbol table, and the vba6.pdb its NB10 record points to
was never published. It still has FPO records and the OMAP tables. This script gives dbg2pdb.py names
to work with:

- the exported functions, with their real names
- with --names-from, the names of the functions match_functions.py pairs with a build that has
  symbols, VBA5.DLL of Visual Basic 5.0 SP3 with its VBA5.dbg
- sub_XXXXXXXX for the start of each function that has an FPO record
- sub_XXXXXXXX for each block of the OMAP table that starts with push ebp; mov ebp, esp

XXXXXXXX is the address of the function in memory at the preferred image base. The original section
table is not known either, so all original addresses are put in one synthesized code section.

The output folder gets VBA6.pdb and the small VBA6.dbg that leads the debugger from the DLL to it.

usage: vba6_pdb.py input.dbg --dll input.dll -o folder [--names-from other.dll other.dbg] [--force]
"""
import argparse
import bisect
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dbg2pdb as d


def read_exports(dll):
    """returns ([(name, rva)] of the exported functions without the forwarders, sections of the image)"""
    pe = d.u32(dll, 0x3C)
    opt = pe + 24
    sectab = opt + d.u16(dll, pe + 20)
    secs = [d.Section(dll[sectab + i * 40:sectab + i * 40 + 40]) for i in range(d.u16(dll, pe + 6))]

    def off(rva):
        for s in secs:
            if s.va <= rva < s.va + max(s.vsize, s.rawsize):
                return rva - s.va + s.rawptr
        raise ValueError("RVA %X is outside the sections" % rva)

    exp_rva, exp_size = struct.unpack_from("<2I", dll, opt + 96)
    o = off(exp_rva)
    funcs, names, ords = struct.unpack_from("<3I", dll, o + 28)
    result = []
    for i in range(d.u32(dll, o + 24)):
        name = d.cstr(dll, off(d.u32(dll, off(names) + i * 4)))
        rva = d.u32(dll, off(funcs) + d.u16(dll, off(ords) + i * 2) * 4)
        if not exp_rva <= rva < exp_rva + exp_size:
            result.append((name, rva))
    return result, secs


def collect_names(dbg, dll, mem, paired=None):
    """{original rva: [(name, is_function)]}; paired is {final rva: name} of functions named by another build"""
    to_keys, to_values = d.omap_tables(dbg.omap_to)
    from_keys, from_values = d.omap_tables(dbg.omap_from)
    exports, secs = read_exports(dll)

    def is_code(rva):
        return any(s.va <= rva < s.va + s.vsize and s.chars & d.IMAGE_SCN_MEM_EXECUTE for s in secs)

    names = {}
    exported = 0
    for name, rva in exports:
        orig = d.omap_lookup(to_keys, to_values, rva)
        if orig:
            names.setdefault(orig, []).append((name, is_code(rva)))
            exported += 1
    with_exports = len(names)
    for rva, name in sorted((paired or {}).items()):
        orig = d.omap_lookup(to_keys, to_values, rva)
        if orig and orig not in names:
            names[orig] = [(name.encode("latin-1"), True)]
    from_other = len(names) - with_exports
    with_exports = len(names)
    covered = sorted(struct.unpack_from("<II", dbg.fpo, i) for i in range(0, len(dbg.fpo), 16))
    for start, _ in covered:
        rva = d.omap_lookup(from_keys, from_values, start)
        if rva and start not in names:
            names[start] = [(b"sub_%08X" % (dbg.image_base + rva), True)]
    from_fpo = len(names) - with_exports
    starts = [c[0] for c in covered]
    for key, value in zip(from_keys, from_values):
        if not value or key in names or mem[value:value + 3] != d.STANDARD_PROLOG:
            continue
        i = bisect.bisect_right(starts, key)
        if i and key < starts[i - 1] + covered[i - 1][1]:
            continue
        names[key] = [(b"sub_%08X" % (dbg.image_base + value), True)]
    print("names: %d exported, %d from the other build, %d from FPO records, %d from standard stack frames"
          % (exported, from_other, from_fpo, len(names) - with_exports - from_fpo))
    return names


def main():
    parser = argparse.ArgumentParser(description="Symbols for VBA6.DLL out of its official .DBG, which has no names")
    parser.add_argument("input", help="the official VBA6.dbg")
    parser.add_argument("--dll", required=True, help="the VBA6.DLL the .DBG belongs to")
    parser.add_argument("-o", "--output", required=True, help="folder for VBA6.pdb and VBA6.dbg; it must exist")
    parser.add_argument("--names-from", nargs=2, metavar=("DLL", "DBG"),
                        help="a related DLL with symbols whose functions are paired with these by match_functions.py")
    parser.add_argument("--force", action="store_true", help="overwrite the output files if they exist")
    args = parser.parse_args()
    out_pdb = os.path.join(args.output, "VBA6.pdb")
    out_dbg = os.path.join(args.output, "VBA6.dbg")
    for path in (out_pdb, out_dbg):
        if os.path.exists(path) and not args.force:
            sys.exit("%s exists, use --force to overwrite it" % path)
    with open(args.input, "rb") as f:
        dbg = d.Dbg(f.read())
    with open(args.dll, "rb") as f:
        dll = f.read()
    pe = d.u32(dll, 0x3C)
    if (d.u32(dll, pe + 8), d.u32(dll, pe + 80)) != (dbg.stamp, dbg.size_of_image):
        sys.exit("%s does not belong to %s" % (args.input, args.dll))
    mem = d.lay_out_image(dll)
    paired = None
    if args.names_from:
        import match_functions
        mt, other_names = match_functions.match(args.names_from[0], args.names_from[1], args.dll)[:2]
        paired = {dst: other_names[src] for src, dst in mt.s2d.items() if src in other_names}
    names = collect_names(dbg, dll, mem, paired)
    dbg.symbols = [(name, 1, rva, is_func) for rva, entries in sorted(names.items()) for name, is_func in entries]
    publics, orig, _, _ = d.collect_publics(dbg)
    signature, age = dbg.stamp, 1
    fpo = d.add_standard_frames(dbg.fpo, publics, orig, dbg.omap_from, mem)
    size, guid = d.write_pdb(out_pdb, publics, orig, dbg.sections, fpo, dbg.omap_to, dbg.omap_from, signature, age,
                             dbg.machine, dbg.stamp, dbg.size_of_image)
    print("PDB 7.0: %s size=%d publics=%d signature=%08X age=%d guid=%s"
          % (out_pdb, size, len(publics), signature, age, guid.hex().upper()))
    d.write_dbg(out_dbg, dbg, signature, age, "VBA6.pdb", "VBA6.DLL", dbg.export_names)


if __name__ == "__main__":
    main()
