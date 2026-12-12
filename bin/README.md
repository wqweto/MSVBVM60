# Microsoft files

Original builds of `MSVBVM60.DLL`, the Visual Basic 6.0 runtime, with their official debug info where Microsoft published it, and [VBA5.DLL](#vba5-507911-sp3) of Visual Basic 5.0, the source of most names for `VBA6.DLL`. Nothing here has been modified.

**Do not debug with the `.dbg` and `.pdb` files in this folder.** Current versions of dbghelp show wrong function names with them. Use the converted files in [pdb](../pdb/README.md).

| Folder | Built | Shipped with | Official debug info |
|---|---|---|---|
| [6.0.8176-RTM](#608176-rtm) | June 1998 | Visual Basic 6.0 | none found |
| [6.0.8268-SP1](#608268-sp1) | September 1998 | Visual Studio 6.0 SP1 and SP2 | `.dbg` |
| [6.0.8495-SP3](#608495-sp3) | May 1999 | Visual Studio 6.0 SP3 | none that matches |
| [6.0.8877-SP4](#608877-sp4) | May 2000 | Visual Studio 6.0 SP4 | `.dbg` |
| [6.0.8964-SP5](#608964-sp5) | August 2000 | Visual Studio 6.0 SP5 | `.dbg` |
| [6.0.9690-Win2000-FR](#609690-win2000-fr) | June 2003 | Windows 2000 SP4, French | `.dbg` |
| [6.0.9782-SP6](#609782-sp6) | February 2004 | Visual Studio 6.0 SP6 | `.dbg` and `.pdb` |
| [6.0.9802-WinXP-SP3](#609802-winxp-sp3) | April 2008 | Windows XP SP3 | `.pdb` |
| [6.0.9815-Win8.1](#609815-win81) | March 2009 | Windows 8.1 and 10 | none found |
| [6.0.9848-Win10](#609848-win10) | April 2020 | Windows 10 and 11 | none found |
| [VBA5-5.0.7911-SP3](#vba5-507911-sp3) | October 1997 | Visual Basic 5.0 SP3 | `.dbg` |

The `.dbg` files contain function and variable names, line numbers and stack unwinding data. None of the files contains types, parameters or local variables.

## 6.0.8176-RTM

The first official release of the VB6 runtime.

- **Source of the DLL:** the Visual Studio 6.0 Enterprise disc, file `OS\SYSTEM\MSVBVM60.DLL`.
- **Official distribution:** Visual Basic 6.0 and Visual Studio 6.0; `VBRun60.exe`, the standalone installer for the runtime files ([KB 192461](https://jeffpar.github.io/kbarchive/kb/192/Q192461/)); Windows Resource Kit Tools.
- **Debug info:** none found. The service pack discs include a `.dbg` file, but only for later builds.

## 6.0.8268-SP1

- **Source of the DLL:** the [Visual Studio 6.0 SP2 disc](https://archive.org/details/msvs-6.0), inside `enu/Msvbvm60.cab`. SP2 did not change the version from SP1.
- **Official distribution:** Visual Studio 6.0 SP1 and SP2, and the `Vbrun60.exe` of that time ([KB 187282](https://jeffpar.github.io/kbarchive/kb/187/Q187282/)).
- **Debug info:** `MSVBVM60.dbg` from the same disc, file `enu/msvbvm60.dbg`.

## 6.0.8495-SP3

- **Source of the DLL:** the SQL Server 2000 disc, file `X86\SYSTEM\MSVBVM60.DLL`. The [Visual Studio 6.0 SP3 disc](https://archive.org/details/msvs6sp3) has an identical copy.
- **Official distribution:** Visual Studio 6.0 SP3; `VBRun60sp3.exe` ([KB 235420](https://helparchive.huntertur.net/document/103810)); SQL Server 2000.
- **Debug info:** none that matches. The SP3 disc includes a `.dbg` file, but it belongs to an earlier build of April 27, 1999, and most of its addresses are wrong for this DLL.

## 6.0.8877-SP4

- **Source of the DLL:** the [Visual Studio 6.0 SP4 disc](https://archive.org/details/msdn-disc0028-January-2001-X06-11554), inside `FRENCH/VS60SP4/SUPPORT/MSVBVM60.CAB`.
- **Official distribution:** Visual Studio 6.0 SP4; `VBRun60sp4.exe` ([KB 235420](https://jeffpar.github.io/kbarchive/kb/235/Q235420/)).
- **Debug info:** `MSVBVM60.dbg` from the same disc, file `FRENCH/VS60SP4/SUPPORT/MSVBVM60.DBG`.

## 6.0.8964-SP5

- **Source of the DLL:** the Microsoft merge module `msvbvm60.msm`. The [Visual Studio 6.0 SP5 disc](https://archive.org/details/Visual_Studio_6.0_Service_Pack_5_French_Disc_0774_April_2001) has an identical copy.
- **Official distribution:** Visual Studio 6.0 SP5; `VBRun60sp5.exe` ([KB 290887](https://www.infania.net/misc/kbarchive/kb/290/Q290887/index.html)); the merge module `msvbvm60.msm`, for inclusion in MSI installers.
- **Debug info:** `MSVBVM60.dbg` from the SP5 disc, file `FRENCH/VS60SP5/SUPPORT/MSVBVM60.DBG`.

## 6.0.9690-Win2000-FR

- **Source of the DLL:** the GitHub project [Semi-VB-Decompiler](https://github.com/VBGAMER45/Semi-VB-Decompiler). That is not an official source, but the time stamp, checksum and base address of the DLL match the official `.dbg` file.
- **Official distribution:** part of the French edition of Windows 2000 SP4, with no separate installer.
- **Debug info:** `MSVBVM60.dbg` from the French symbol package for Windows 2000 SP4, `w2ksp4sym_fr.exe` ([Internet Archive](https://archive.org/details/Win2KSymbolsMU)). Other languages (English and German were checked) have a separate build of the DLL with its own `.dbg` file.

## 6.0.9782-SP6

The last build released for Visual Studio 6.0.

- **Source of the DLL:** Visual Studio 6.0 SP6.
- **Official distribution:** Visual Studio 6.0 SP6; `VBRun60sp6.exe` ([KB 290887](https://ftp.zx.net.nz/pub/Patches/ftp.microsoft.com/MISC/KB/en-us/290/887.HTM)); `Msvbvm60.cab`, for installation through Internet Explorer; the merge module `msvbvm60.msm`.
- **Debug info:** `msvbvm60.dbg` from Visual Studio 6.0 SP6, and [`MSVBVM60.pdb`](https://msdl.microsoft.com/download/symbols/msvbvm60.pdb/403A9682/msvbvm60.pdb) from the Microsoft symbol server.

**The official PDB is useless.** It does not say that the code was rearranged after linking, so with it dbghelp shows the wrong name for all 635 exported functions. It also has no line numbers, and no function that the `.dbg` file does not have.

## 6.0.9802-WinXP-SP3

- **Source of the DLL:** the [Microsoft symbol server](https://msdl.microsoft.com/download/symbols/msvbvm60.dll/4802A186153000/msvbvm60.dll).
- **Official distribution:** part of Windows XP SP3, with no separate installer. Windows Vista has a different build with the same version number.
- **Debug info:** [`MSVBVM60.pdb`](https://msdl.microsoft.com/download/symbols/msvbvm60.pdb/47193E361/msvbvm60.pdb) from the Microsoft symbol server. It has public names only, with no line numbers.

## 6.0.9815-Win8.1

- **Source of the DLL:** the [Microsoft symbol server](https://msdl.microsoft.com/download/symbols/msvbvm60.dll/49B01FC3153000/msvbvm60.dll).
- **Official distribution:** part of Windows, with no separate installer:
  - Windows 8.1 and Windows Server 2012 R2 (according to [pconlife](https://www.pconlife.com/fileinfo/msvbvm60.dll-info/), an unofficial list).
  - Windows 10, from 1507 to 20H2 (according to [Winbindex](https://winbindex.m417z.com/?file=msvbvm60.dll)). Since 2020, updates for 1809 and later replace it with 6.0.9848.
  - Other Windows versions may have the same version number but a different file.
- **Debug info:** none found.

## 6.0.9848-Win10

The current build.

- **Source of the DLL:** Windows. The [Microsoft symbol server](https://msdl.microsoft.com/download/symbols/msvbvm60.dll/5EA8E7BC15d000/msvbvm60.dll) has an identical copy.
- **Official distribution:** part of Windows, with no separate installer ([Winbindex](https://winbindex.m417z.com/?file=msvbvm60.dll)):
  - Windows Update for Windows 10 from 1809 to 20H2, starting with KB4571748 of August 20, 2020.
  - Built into Windows 10 from 21H1 onwards and all versions of Windows 11.
- **Debug info:** none found.

## VBA5-5.0.7911-SP3

`VBA5.DLL` 5.0.7911 is the engine of the Visual Basic 5.0 IDE, the predecessor of `VBA6.DLL`. It is here only as the source of the names in the [VBA6.DLL symbols](../pdb/README.md#vba6dll).

- **Source of the DLL:** [Vb5_binaries_w_symbols_sp3.zip](https://sandsprite.com/vb-reversing/files/Vb5_binaries_w_symbols_sp3.zip) of Sandsprite. That is not an official source, but the time stamp (`34319B79`), checksum and base address of the DLL match the official `.dbg` file.
- **Official distribution:** Visual Basic 5.0 SP3.
- **Debug info:** `VBA5.dbg` from [Vb5sp3ds.exe](http://download.microsoft.com/download/vb50ent/Sample30/1/W9XNT4/EN-US/Vb5sp3ds.exe), Microsoft's self-extracting ZIP file of the debug symbols of VB5 SP3 ([KB Q188588](https://jeffpar.github.io/kbarchive/kb/188/Q188588/)), file `Symbols/dll/VBA5.dbg`. Sandsprite's copy is identical.

## SHA-256 of the DLLs

| Folder | SHA-256 |
|---|---|
| 6.0.8176-RTM | `ac49f6b619bd7292045e557cbdf99ea8c649a8b70f660a5b000af9c71c8c6af2` |
| 6.0.8268-SP1 | `e043c59c66ba2dc549bf5ac104c70279ec05931d531de2971458eab91871f7b6` |
| 6.0.8495-SP3 | `bee842266905a084b363adfa532d846073f3e51c1402f2c68601d967a7fa752f` |
| 6.0.8877-SP4 | `5d5a5c66ee708ae768937ded1f577499095d8ba286e834155dcec39c41c8fe2d` |
| 6.0.8964-SP5 | `20cbf8835f6fd3878acacbb7868f7b95a7aae6c2c9d5d0a926337ed31378fa7a` |
| 6.0.9690-Win2000-FR | `9fd1c48f8ab43d0d8e159e83384efeacf6747b899f6c88cca05b7e6371af929c` |
| 6.0.9782-SP6 | `3ef32e0152cc3fa07c417e6aadf9ead83a17b5fdee73799044e1bd7564725d6e` |
| 6.0.9802-WinXP-SP3 | `b18870f6f2471b0c3a2dafe28f74d3c4bb3fc4edf333e9f2a0909096c8453aed` |
| 6.0.9815-Win8.1 | `3b2f5858bc5181506e84f6fa09eb755fb5b5e87f48c838bb125eb01fa13cf17e` |
| 6.0.9848-Win10 | `898288bd3b21d0e7d5f406df2e0b69a5bbfa4f241baf29a2cdf8a3cf4d4619f2` |
| VBA5-5.0.7911-SP3 | `27fa25e993965576eacb601ba3347c9178d6ab8d8b9d90c21c15abaa92147f56` |
