# MSVBVM60 symbols

Debug symbols for `MSVBVM60.DLL`, the Visual Basic 6.0 runtime, that work in current debuggers. With them, a call stack that passes through the runtime shows function names instead of bare addresses, and for most builds line numbers too.

Microsoft's own symbols for this DLL are in formats from the 1990s that current versions of dbghelp misread: with most of these files, every function name comes out wrong. For the builds in Windows 8.1, 10 and 11 we found no official symbols at all. This repository has:

| Folder | Contents |
|---|---|
| [bin](bin/README.md) | Ten original builds of the DLL, from the first release to Windows 11, with the official symbols where they exist, and `VBA5.DLL` of Visual Basic 5.0 with its symbols |
| [pdb](pdb/README.md) | Symbols for all ten builds that work in current debuggers, and limited symbols for `VBA6.DLL` of the VB6 IDE |
| [src](src) | The Python scripts that generated `pdb`, and a VB6 module that uses the symbols |

The symbols do not include types, parameters or local variables, and there is no source code.

For `VBA6.DLL`, the engine of the Visual Basic 6.0 IDE, Microsoft published no function names at all. [pdb\VBA6-6.0.9782-SP6](pdb/README.md#vba6dll) has symbols for the SP6 build: the exported names, about 5,200 internal names taken over from `VBA5.DLL` of Visual Basic 5.0, for which Microsoft did publish symbols, and placeholder names for the other functions, with the same added stack unwinding records as the MSVBVM60 symbols.

## Using the symbols

### 1. Find which build you have

`MSVBVM60.DLL` is a 32-bit DLL, so 64-bit Windows keeps it in `SysWOW64`. In PowerShell:

```powershell
(Get-Item C:\Windows\SysWOW64\msvbvm60.dll).VersionInfo.FileVersion
```

`6.00.9848` means the folder `pdb\6.0.9848-Win10`. On 32-bit Windows, look in `System32`. If your program loads its own copy of the DLL, check that copy.

**Use only the folder of your exact build.** dbghelp also loads the symbols of a different build, gives nothing more than a warning that the timestamp is wrong, and then shows wrong names. Sometimes different files have the same version number. To be sure, compare the SHA-256 with the [list in bin](bin/README.md#sha-256-of-the-dlls):

```powershell
Get-FileHash C:\Windows\SysWOW64\msvbvm60.dll
```

### 2. Give the folder to the debugger

The examples assume that the repository is in `C:\msvbvm60-symbols`.

**WinDbg.** Put the folder before the symbol server, then reload:

```
.sympath C:\msvbvm60-symbols\pdb\6.0.9848-Win10;srv*
.reload /f msvbvm60.dll
```

To check that it worked:

```
0:000> ln msvbvm60!rtcMsgBox
    MSVBVM60!rtcMsgBox (_rtcMsgBox@20)
```

**Your own VB6 program.** Add [mdCallStack.bas](src/mdCallStack.bas) to the project, compile to native code with "Create Symbolic Debug Info", and copy the `pdb` folder of this repository next to the executable. `GetPdbCallstack` then returns the current call stack as text, with the symbols for the build of the runtime that is loaded.

**Another program that calls dbghelp.** Pass the folder as the `UserSearchPath` parameter of `SymInitialize`.

## Using the scripts

You need the scripts only to generate the files again or to add another build.

They require Python 3, with no additional packages; Python 3.10 was used for testing. If `py --version` does not work, install Python from [python.org](https://www.python.org/downloads/windows/). Run the commands below in PowerShell from the root of the repository.

| Script | When to use it |
|---|---|
| `dbg2pdb.py` | You have the official `.dbg` file for the build |
| `port_symbols.py` | You have only the DLL, and a similar build that has a `.dbg` file |
| `vba6_pdb.py` | You need symbols for `VBA6.DLL` of the VB6 IDE |
| `match_functions.py` | You want to see which functions of two DLLs made by different compilers are the same function |

The output folder must already exist. The examples below write to a folder named `out`, so create it first:

```powershell
mkdir out
```

Neither script overwrites existing files unless you add `--force`. The examples use the same output file names, so add it from the second one on.

### dbg2pdb.py: convert official symbols

```powershell
py src\dbg2pdb.py bin\6.0.8964-SP5\MSVBVM60.dbg --dll bin\6.0.8964-SP5\MSVBVM60.DLL -o out\MSVBVM60.pdb --dbg out\MSVBVM60.dbg
```

| Option | Meaning |
|---|---|
| `-o FILE` | The PDB to write |
| `--dbg FILE` | Also write the small `.dbg` file that leads the debugger from the DLL to the new PDB |
| `--pdb FILE` | Add the names from the official PDB that goes with the `.dbg` file |
| `--dll FILE` | The DLL. Without it call stacks come out wrong. Required when the input is an official PDB instead of a `.dbg` file |

The official PDB of 6.0.9802 is the one case here of a build without a `.dbg` file:

```powershell
py src\dbg2pdb.py bin\6.0.9802-WinXP-SP3\MSVBVM60.pdb --dll bin\6.0.9802-WinXP-SP3\MSVBVM60.DLL -o out\MSVBVM60.pdb --dbg out\MSVBVM60.dbg
```

### port_symbols.py: move symbols to another build

Give it the DLL and `.dbg` file of a build that has symbols, then the DLL of the build that has none. For example, for a DLL that is not in this repository:

```powershell
py src\port_symbols.py bin\6.0.9782-SP6\MSVBVM60.DLL bin\6.0.9782-SP6\msvbvm60.dbg C:\Windows\SysWOW64\msvbvm60.dll -o out
```

This takes about 20 seconds and writes `MSVBVM60.dbg` and `MSVBVM60.pdb` in the folder `out`. Choose the source build with the closest version number: the closer the two builds are, the more of the code matches.

| Option | Meaning |
|---|---|
| `-o FOLDER` | Where to write the files; without it they go next to the target DLL |
| `--pdb FILE` | Add the names from the official PDB of the source build |
| `--check` | Write nothing; hide half of the exported functions and report how many of them the script finds correctly |
| `--verbose N` | List the first N differences between the two builds |

The last line of `--check` is the one to look at. This is the result for 6.0.9848, where the script placed no function wrongly:

```
check on the 317 exports not used as starting points: 247 correct, 0 wrong, 70 not reached
```

"Not reached" is normal: the script had too little to go on without the hidden functions.

### vba6_pdb.py: symbols for VBA6.DLL

The official `VBA6.dbg` has no names, so `dbg2pdb.py` has nothing to convert. This script takes names from `VBA5.DLL` of Visual Basic 5.0 SP3, using `match_functions.py`, and then uses `dbg2pdb.py` for the rest. Give it the official `VBA6.dbg` and the DLL of the same build, which are not in this repository, and the `VBA5.DLL` and `VBA5.dbg` in `bin`. This takes about 30 seconds:

```powershell
py src\vba6_pdb.py VBA6.dbg --dll "C:\Program Files (x86)\Microsoft Visual Studio\VB98\VBA6.DLL" -o out --names-from bin\VBA5-5.0.7911-SP3\VBA5.DLL bin\VBA5-5.0.7911-SP3\VBA5.dbg
```

It writes `VBA6.pdb` and `VBA6.dbg` in the folder `out`.

| Option | Meaning |
|---|---|
| `--dll FILE` | The DLL. Required |
| `-o FOLDER` | Where to write the files. Required |
| `--names-from DLL DBG` | Name the functions that `match_functions.py` pairs with this DLL and its `.dbg` file. Without it, only the exported functions get real names |
| `--force` | Overwrite the files if they exist |

### match_functions.py: pair functions across compilers

`port_symbols.py` compares two builds instruction by instruction. That works only when the same compiler made both. `VBA5.DLL` was built with Visual C++ 5.0 and `VBA6.DLL` with Visual C++ 6.0, so almost no instruction is the same even where the source code is. This script compares what the compiler does not change instead:

- the offsets of structure fields and vtable slots the code uses, but not the registers or the stack offsets
- the constants, the strings and the imported functions
- `ret N`, the number of basic blocks, instructions and calls
- which functions it calls and is called from

It starts from the exported functions and spreads over the call graph, taking a pair only when both functions are each other's best candidate by a margin.

```powershell
py src\match_functions.py bin\VBA5-5.0.7911-SP3\VBA5.DLL bin\VBA5-5.0.7911-SP3\VBA5.dbg "C:\Program Files (x86)\Microsoft Visual Studio\VB98\VBA6.DLL" --check
```

| Option | Meaning |
|---|---|
| `--check` | Hide half of the exported functions and report how many of them the script finds correctly |
| `-o FILE` | Write the pairs to a text file, one per line: target address, source address, score, how the pair was found, source name |

This is the result of `--check` for `VBA5.DLL` 5.0 SP3 and `VBA6.DLL` 6.0.9782:

```
check on the 231 exports not used as starting points: 179 correct, 2 folded with another export, 4 wrong, 46 not reached
```

"Folded" means that Visual C++ 6.0 has merged two identical functions into one, so both names are right for that address.
