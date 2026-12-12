# Symbols for modern debuggers

Symbols for every `MSVBVM60.DLL` in [bin](../bin/README.md), converted to a format that current versions of dbghelp and WinDbg read correctly. Each folder has the same name as the folder of its DLL in `bin` and holds two files:

- `MSVBVM60.pdb` is a PDB 7.0 file with the symbols.
- `MSVBVM60.dbg` is a small file that leads the debugger from the DLL to the PDB. Keep the two together.

[How to use them](../README.md#using-the-symbols) is described in the main README.

The folder `VBA6-6.0.9782-SP6` is different: it is for the IDE, not the runtime, and has `VBA6.pdb` and `VBA6.dbg`. See [VBA6.DLL](#vba6dll).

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

## VBA6.DLL

The folder `VBA6-6.0.9782-SP6` is for the IDE, not the runtime: it has symbols for `VBA6.DLL` 6.0.9782, the engine of the Visual Basic 6.0 IDE after Visual Studio 6.0 SP6 (timestamp `403AD081`, image size `1A3000`). The IDE loads it from its own folder, usually `C:\Program Files (x86)\Microsoft Visual Studio\VB98`. Use it the same way as the MSVBVM60 folders, and only for this build:

```
.sympath C:\msvbvm60-symbols\pdb\VBA6-6.0.9782-SP6;srv*
.reload /f vba6.dll
```

```
0:000> x vba6!rtcFixVar
0fbcedc5          VBA6!rtcFixVar (rtcFixVar)
0:000> ln 0fc0ccd5
(0fc0ccbe)   VBA6!NTUnwind+0x17   |  (0fc0ccdc)   VBA6!ExitBasicProcUnwind
```

**Microsoft published no names for this DLL.** The official `VBA6.dbg` of this build has no COFF symbols, and the `vba6.pdb` it points to is not on Microsoft's symbol server. The `vba6.dbg` of the first release, available on the internet, has no names either. What the official file does have are the stack unwinding records and the OMAP tables.

Most of the names come from `VBA5.DLL` 5.0.7911 of Visual Basic 5.0 SP3, whose official `VBA5.dbg` has full COFF symbols. Both files are in [bin](../bin/README.md#vba5-507911-sp3). [match_functions.py](../src/match_functions.py) pairs the functions of `VBA6.DLL` with those of `VBA5.DLL`, and [vba6_pdb.py](../src/vba6_pdb.py) builds the PDB from the pairs, the official `VBA6.dbg` and the DLL:

| Names | Count | From |
|---|---:|---|
| Real names | 499 | the exported functions |
| Names from VBA5 | 5,208 | the functions paired with a function of `VBA5.DLL` |
| `sub_XXXXXXXX` | 1,825 | the other functions with an official stack unwinding record |
| `sub_XXXXXXXX` | 509 | the other code blocks that start with a standard stack frame |

`XXXXXXXX` is the address of the function in memory at the preferred image base `0FA90000`. dbghelp 10.0.29708 finds a symbol at the exact address of each of the 499 exported functions.

**The names from VBA5 are not certain.** They are the name of the VB5 function that looks most like the VB6 one, and the code of VB6 has changed in places. In a test that hid half of the exported functions, 181 of the 185 that the script found were right. These were all exported functions; there is no way to check the internal ones. The same function may have another name in VB6, and a function that VB6 added keeps a `sub_` name or, rarely, gets the name of a VB5 function that looks like it.

The PDB also gets the 2,868 stack unwinding records that the official file lacks for the functions with a standard stack frame, as the MSVBVM60 PDBs do.

The official section table from before the code was rearranged is not known, so the PDB has one made-up code section for all the original addresses. Two consequences:

- **The offset after a name counts in the original order of the code.** `sub_0FAFFFF2+0x19` is the right function, but not necessarily the address `0FAFFFF2` plus `0x19`.
- **Addresses outside the functions may get odd names**, like `IID_IVbaHost+0xffffffff`.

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

# VBA6.DLL: the official VBA6.dbg and VBA6.DLL are not in this repository
py src\vba6_pdb.py VBA6.dbg --dll "C:\Program Files (x86)\Microsoft Visual Studio\VB98\VBA6.DLL" -o pdb\VBA6-6.0.9782-SP6 --names-from bin\VBA5-5.0.7911-SP3\VBA5.DLL bin\VBA5-5.0.7911-SP3\VBA5.dbg --force
```
