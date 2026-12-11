# Symbols for modern debuggers

Symbols for every `MSVBVM60.DLL` in [bin](../bin/README.md), converted to a format that current versions of dbghelp and WinDbg read correctly. Each folder has the same name as the folder of its DLL in `bin` and holds two files:

- `MSVBVM60.pdb` is a PDB 7.0 file with the symbols.
- `MSVBVM60.dbg` is a small file that leads the debugger from the DLL to the PDB. Keep the two together.

[How to use them](../README.md#using-the-symbols) is described in the main README.

## Which file each PDB was generated from

Paths are relative to [bin](../bin/README.md).

| PDB | Generated from | Method |
|---|---|---|
| 6.0.8176-RTM | `6.0.8268-SP1/MSVBVM60.dbg` | **ported** from build 6.0.8268-SP1 |
| 6.0.8268-SP1 | `6.0.8268-SP1/MSVBVM60.dbg` | converted |
| 6.0.8495-SP3 | `6.0.8877-SP4/MSVBVM60.dbg` | **ported** from build 6.0.8877-SP4 |
| 6.0.8877-SP4 | `6.0.8877-SP4/MSVBVM60.dbg` | converted |
| 6.0.8964-SP5 | `6.0.8964-SP5/MSVBVM60.dbg` | converted |
| 6.0.9690-Win2000-FR | `6.0.9690-Win2000-FR/MSVBVM60.dbg` | converted |
| 6.0.9782-SP6 | `6.0.9782-SP6/msvbvm60.dbg`, plus 64 names from `6.0.9782-SP6/MSVBVM60.pdb` | converted |
| 6.0.9802-WinXP-SP3 | `6.0.9802-WinXP-SP3/MSVBVM60.pdb` (there is no `.dbg`) | converted |
| 6.0.9815-Win8.1 | the same two files as 6.0.9782-SP6 | **ported** from build 6.0.9782-SP6 |
| 6.0.9848-Win10 | the same two files as 6.0.9782-SP6 | **ported** from build 6.0.9782-SP6 |

With all ten PDBs, dbghelp 10.0.26100 finds a symbol at the exact address of each of the 635 functions that the DLL exports.

**The PDBs contain more than the official symbols in one respect.** Microsoft's files do not describe the functions with a standard stack frame, about 2,450 in each build. Without that, dbghelp guesses where such a function was called from, and the rest of the call stack is often wrong or missing. The scripts add the missing records.

This was tested on all ten builds with a VB6 program that takes 28 call stacks from events, modal forms, class modules and run-time errors. Without the added records, none of the 28 is complete. With them, 26 are. The other two come from errors that start as CPU exceptions, where the failing procedure is lost before VB raises its own error.

None of the PDBs contains types, parameters or local variables, because the official files do not have them either. The source file names in them are the paths on Microsoft's build machines.

## Converted PDBs

These contain the official symbols of exactly that build, written in the new format by [dbg2pdb.py](../src/dbg2pdb.py).

| PDB | Names | Line numbers | Source files |
|---|---:|---:|---:|
| 6.0.8268-SP1 | 18,962 | 88,036 | 478 |
| 6.0.8877-SP4 | 19,014 | 88,711 | 479 |
| 6.0.8964-SP5 | 19,015 | 88,721 | 479 |
| 6.0.9690-Win2000-FR | 19,035 | 88,938 | 480 |
| 6.0.9782-SP6 | 19,132 | 89,077 | 481 |
| 6.0.9802-WinXP-SP3 | 16,332 | none | none |

## Ported PDBs

Microsoft has published no matching symbols for these builds. [port_symbols.py](../src/port_symbols.py) compared the code of each one with a build that has symbols, and moved the names and line numbers to the new addresses. Where the two builds differ, **a name or a line number may be missing or wrong**.

| PDB | Symbols from | Code matched instruction by instruction | Functions matched |
|---|---|---:|---:|
| 6.0.8176-RTM | 6.0.8268-SP1 | 99.5% | 11,942 of 11,954 |
| 6.0.8495-SP3 | 6.0.8877-SP4 | 97.8% | 11,922 of 11,986 |
| 6.0.9815-Win8.1 | 6.0.9782-SP6 | 99.2% | 11,960 of 12,007 |
| 6.0.9848-Win10 | 6.0.9782-SP6 | 99.0% | 11,952 of 12,007 |

As a test of the method, the symbols were also ported between builds that do have official symbols:

- **6.0.9782-SP6 to 6.0.9802-WinXP-SP3:** all 15,333 names that could be compared were right.
- **6.0.8877-SP4 to 6.0.8964-SP5:** all 17,687 names that could be compared were right.
- **6.0.8268-SP1 to 6.0.8877-SP4, and back:** 99.6% of the names in the code section were right.

## Generating the files again

Run in PowerShell from the root of the repository. The scripts are described in the [main README](../README.md#using-the-scripts).

```powershell
# Converted
foreach ($b in '6.0.8268-SP1', '6.0.8877-SP4', '6.0.8964-SP5', '6.0.9690-Win2000-FR') {
    py src\dbg2pdb.py bin\$b\MSVBVM60.dbg --dll bin\$b\MSVBVM60.DLL -o pdb\$b\MSVBVM60.pdb --dbg pdb\$b\MSVBVM60.dbg --force
}
py src\dbg2pdb.py bin\6.0.9782-SP6\msvbvm60.dbg --dll bin\6.0.9782-SP6\MSVBVM60.DLL --pdb bin\6.0.9782-SP6\MSVBVM60.pdb -o pdb\6.0.9782-SP6\MSVBVM60.pdb --dbg pdb\6.0.9782-SP6\MSVBVM60.dbg --force
py src\dbg2pdb.py bin\6.0.9802-WinXP-SP3\MSVBVM60.pdb --dll bin\6.0.9802-WinXP-SP3\MSVBVM60.DLL -o pdb\6.0.9802-WinXP-SP3\MSVBVM60.pdb --dbg pdb\6.0.9802-WinXP-SP3\MSVBVM60.dbg --force

# Ported
py src\port_symbols.py bin\6.0.8268-SP1\MSVBVM60.DLL bin\6.0.8268-SP1\MSVBVM60.dbg bin\6.0.8176-RTM\MSVBVM60.DLL -o pdb\6.0.8176-RTM --force
py src\port_symbols.py bin\6.0.8877-SP4\MSVBVM60.DLL bin\6.0.8877-SP4\MSVBVM60.dbg bin\6.0.8495-SP3\MSVBVM60.DLL -o pdb\6.0.8495-SP3 --force
foreach ($b in '6.0.9815-Win8.1', '6.0.9848-Win10') {
    py src\port_symbols.py bin\6.0.9782-SP6\MSVBVM60.DLL bin\6.0.9782-SP6\msvbvm60.dbg bin\$b\MSVBVM60.DLL --pdb bin\6.0.9782-SP6\MSVBVM60.pdb -o pdb\$b --force
}
```
