Attribute VB_Name = "mdCallStack"
'=========================================================================
'
' Call stack of the current thread, with the symbols read by dbghelp.dll
'
' Requirements:
'   - Compile to native code with "Create Symbolic Debug Info" (Project ->
'     Properties -> Compile) and keep the .pdb file next to the .exe/.dll
'   - For the frames inside the VB6 runtime copy the pdb folder of this
'     repository next to the .exe/.dll, or pass its location in SymbolsPath.
'     Only the symbols of the exact build of the runtime are used
'
' Usage:
'       Debug.Print GetPdbCallstack()
'
'   The Err object is preserved.
'
'   An error handler gets the stack of the handler, the procedures below it
'   are gone by then. To get the stack where a run-time error is raised, call
'   this from a vectored exception handler on exception &HC000008F and pass
'   the ContextRecord member of EXCEPTION_POINTERS in ContextPtr. Division by
'   zero (&HC0000094) and use of an object which is Nothing (&HC0000005) are
'   raised as these exceptions first, and only they have the failing procedure.
'
' One line per frame, followed by the list of the modules:
'   Project1.exe+&H3AA6!Module1::RaiseTest + &H36 Line 28  lSize=&H5, sText="abc"
'   MSVBVM60.DLL+&H37BBA!CallProcWithArgs + &H1E Line 112 (f:\sources\vb98\ruby\evt.c)
'   Modules:
'   Project1.exe 1.0.0.0 (&H6B1BDCE8, &HA000)
'   MSVBVM60.DLL 6.0.98.48 (&H5EA8E7BC, &H15D000)
'
' The numbers in brackets are time stamp and image size.
'
'=========================================================================
Option Explicit
DefObj A-Z

'=========================================================================
' API
'=========================================================================

Private Const MACHINE_I386               As Long = &H14C
Private Const ADDRMODE_FLAT              As Long = 3
Private Const CONTEXT_FULL               As Long = &H10007   '--- CONTROL|INTEGER|SEGMENTS
Private Const SYMOPT_LOAD_LINES          As Long = &H10
Private Const SYMOPT_DEFERRED            As Long = &H4
Private Const SYMOPT_UNDNAME             As Long = &H2
Private Const MAX_NAME                   As Long = 511
Private Const MAX_PATH                   As Long = 260
Private Const MAX_STR_DUMP               As Long = 1024
Private Const SYMFLAG_VALUEPRESENT       As Long = &H1
Private Const SYMFLAG_REGREL             As Long = &H10
Private Const SYMFLAG_FRAMEREL           As Long = &H20
Private Const SYMFLAG_PARAMETER          As Long = &H40
Private Const DBGHELP51_REG_EBP          As Long = 8
Private Const CV_REG_EBP                 As Long = 22
Private Const CV_ALLREG_VFRAME           As Long = 30006
Private Const INVALID_HANDLE_VALUE       As Long = -1
Private Const INVALID_FILE_ATTRIBUTES    As Long = -1
Private Const FILE_ATTRIBUTE_DIRECTORY   As Long = &H10
Private Const SIZEOF_WIN32_FIND_DATAW    As Long = 592
Private Const OFFSET_FIND_FILENAME       As Long = 44

Private Type ADDRESS32
    Offset                  As Long
    Segment                 As Integer
    Pad                     As Integer
    Mode                    As Long
End Type

Private Type STACKFRAME
    AddrPC                  As ADDRESS32
    AddrReturn              As ADDRESS32
    AddrFrame               As ADDRESS32
    AddrStack               As ADDRESS32
    FuncTblEntry            As Long
    Params(0 To 3)          As Long
    fFar                    As Long
    fVirtual                As Long
    Reserved(0 To 2)        As Long
    KdHelp(0 To 23)         As Long
End Type

Private Type FLOATING_SAVE_AREA
    ControlWord             As Long
    StatusWord              As Long
    TagWord                 As Long
    ErrorOffset             As Long
    ErrorSelector           As Long
    DataOffset              As Long
    DataSelector            As Long
    RegisterArea(0 To 79)   As Byte
    Cr0NpxState             As Long
End Type

Private Type CAPTURE_CONTEXT
    ContextFlags            As Long
    Dr0                     As Long
    Dr1                     As Long
    Dr2                     As Long
    Dr3                     As Long
    Dr6                     As Long
    Dr7                     As Long
    FloatSave               As FLOATING_SAVE_AREA
    SegGs                   As Long
    SegFs                   As Long
    SegEs                   As Long
    SegDs                   As Long
    Edi                     As Long
    Esi                     As Long
    Ebx                     As Long
    Edx                     As Long
    Ecx                     As Long
    Eax                     As Long
    Ebp                     As Long
    Eip                     As Long
    SegCs                   As Long
    EFlags                  As Long
    Esp                     As Long
    SegSs                   As Long
    ExtendedRegisters(0 To 511) As Byte
End Type

Private Type IMAGEHLP_LINEW64
    SizeOfStruct            As Long      '---  0
    Key                     As Long      '---  4  PVOID
    LineNumber              As Long      '---  8
    FileName                As Long      '--- 12  PWSTR
    AddressLo               As Long      '--- 16  ULONG64 Address
    AddressHi               As Long      '--- 20
End Type

Private Type SYMBOL_INFOW
    SizeOfStruct            As Long      '---  0
    TypeIndex               As Long      '---  4
    Reserved(0 To 3)        As Long      '---  8  ULONG64 Reserved[2] (16 bytes)
    Index                   As Long      '--- 24
    SymSize                 As Long      '--- 28
    ModBaseLo               As Long      '--- 32  ULONG64 ModBase
    ModBaseHi               As Long      '--- 36
    Flags                   As Long      '--- 40
    Pad44                   As Long      '--- 44  alignment pad before ULONG64 Value
    ValueLo                 As Long      '--- 48  ULONG64 Value
    ValueHi                 As Long      '--- 52
    AddressLo               As Long      '--- 56  ULONG64 Address (frame/reg-relative offset)
    AddressHi               As Long      '--- 60
    Register                As Long      '--- 64
    Scope                   As Long      '--- 68
    Tag                     As Long      '--- 72
    NameLen                 As Long      '--- 76
    MaxNameLen              As Long      '--- 80
    NameBuf(0 To MAX_NAME)  As Integer   '--- 84  WCHAR Name[1] (variable length follows)
End Type

Private Type IMAGEHLP_STACK_FRAME
    InstructionOffsetLo     As Long      '---   0
    InstructionOffsetHi     As Long      '---   4
    ReturnOffsetLo          As Long      '---   8
    ReturnOffsetHi          As Long      '---  12
    FrameOffsetLo           As Long      '---  16
    FrameOffsetHi           As Long      '---  20
    StackOffsetLo           As Long      '---  24
    StackOffsetHi           As Long      '---  28
    BackingStoreOffsetLo    As Long      '---  32
    BackingStoreOffsetHi    As Long      '---  36
    FuncTableEntryLo        As Long      '---  40
    FuncTableEntryHi        As Long      '---  44
    Params(0 To 7)          As Long      '---  48  ULONG64 Params[4]
    Reserved(0 To 9)        As Long      '---  80  ULONG64 Reserved[5]
    Virtual                 As Long      '--- 120  BOOL
    Reserved2               As Long      '--- 124  ULONG
End Type


Private Declare Sub CopyMemory Lib "kernel32" Alias "RtlMoveMemory" (Destination As Any, Source As Any, ByVal Length As Long)
Private Declare Sub RtlCaptureContext Lib "kernel32" (ctx As CAPTURE_CONTEXT)
Private Declare Function GetCurrentProcess Lib "kernel32" () As Long
Private Declare Function GetCurrentThread Lib "kernel32" () As Long
Private Declare Function GetModuleHandle Lib "kernel32" Alias "GetModuleHandleW" (ByVal lpModuleName As Long) As Long
Private Declare Function GetModuleFileName Lib "kernel32" Alias "GetModuleFileNameW" (ByVal hModule As Long, ByVal lpFileName As Long, ByVal nSize As Long) As Long
Private Declare Function GetProcAddress Lib "kernel32" (ByVal hMod As Long, ByVal lpProc As String) As Long
Private Declare Function IsBadReadPtr Lib "kernel32" (ByVal lp As Long, ByVal cb As Long) As Long
Private Declare Function SysReAllocString Lib "oleaut32" (ByVal pBSTR As Long, ByVal lpsz As Long) As Long
Private Declare Function lstrlenA Lib "kernel32" (ByVal lpStr As Long) As Long
Private Declare Function GetFileAttributes Lib "kernel32" Alias "GetFileAttributesW" (ByVal lpFileName As Long) As Long
Private Declare Function FindFirstFile Lib "kernel32" Alias "FindFirstFileW" (ByVal lpFileName As Long, lpFindFileData As Any) As Long
Private Declare Function FindNextFile Lib "kernel32" Alias "FindNextFileW" (ByVal hFindFile As Long, lpFindFileData As Any) As Long
Private Declare Function FindClose Lib "kernel32" (ByVal hFindFile As Long) As Long
'--- dbghelp
Private Declare Function SymInitialize Lib "dbghelp" Alias "SymInitializeW" (ByVal hProc As Long, ByVal lpUserSearchPath As Long, ByVal fInvade As Long) As Long
Private Declare Function SymGetSearchPath Lib "dbghelp" Alias "SymGetSearchPathW" (ByVal hProc As Long, ByVal lpSearchPath As Long, ByVal lSearchPathLength As Long) As Long
Private Declare Function SymSetSearchPath Lib "dbghelp" Alias "SymSetSearchPathW" (ByVal hProc As Long, ByVal lpSearchPath As Long) As Long
Private Declare Function SymCleanup Lib "dbghelp" (ByVal hProc As Long) As Long
Private Declare Function SymSetOptions Lib "dbghelp" (ByVal opts As Long) As Long
Private Declare Function SymGetModuleBase Lib "dbghelp" (ByVal hProc As Long, ByVal dwAddr As Long) As Long
Private Declare Function StackWalk Lib "dbghelp" (ByVal MachineType As Long, ByVal hProc As Long, ByVal hThread As Long, sf As STACKFRAME, ctx As CAPTURE_CONTEXT, ByVal pfnRead As Long, ByVal pfnFTA As Long, ByVal pfnGMB As Long, ByVal pfnTranslate As Long) As Long
Private Declare Function SymFromAddr Lib "dbghelp" Alias "SymFromAddrW" (ByVal hProc As Long, ByVal AddressLo As Long, ByVal AddressHi As Long, Displacement As Currency, Symbol As Any) As Long
Private Declare Function SymGetLineFromAddr64 Lib "dbghelp" Alias "SymGetLineFromAddrW64" (ByVal hProc As Long, ByVal AddressLo As Long, ByVal AddressHi As Long, Displacement As Long, Line As IMAGEHLP_LINEW64) As Long
Private Declare Function SymSetContext Lib "dbghelp" (ByVal hProc As Long, pStackFrame As Any, ByVal ctx As Long) As Long
Private Declare Function SymEnumSymbols Lib "dbghelp" Alias "SymEnumSymbolsW" (ByVal hProc As Long, ByVal BaseOfDll As Currency, ByVal Mask As Long, ByVal pfnCallback As Long, ByVal UserContext As Long) As Long
'--- dbghelp 5.1 (XP) ansi only
Private Declare Function SymInitializeA Lib "dbghelp" Alias "SymInitialize" (ByVal hProc As Long, ByVal sSearchPath As String, ByVal fInvade As Long) As Long
Private Declare Function SymFromAddrA Lib "dbghelp" Alias "SymFromAddr" (ByVal hProc As Long, ByVal AddressLo As Long, ByVal AddressHi As Long, Displacement As Currency, Symbol As Any) As Long
Private Declare Function SymGetLineFromAddr64A Lib "dbghelp" Alias "SymGetLineFromAddr64" (ByVal hProc As Long, ByVal AddressLo As Long, ByVal AddressHi As Long, Displacement As Long, Line As IMAGEHLP_LINEW64) As Long
Private Declare Function SymEnumSymbolsA Lib "dbghelp" Alias "SymEnumSymbols" (ByVal hProc As Long, ByVal BaseOfDll As Currency, ByVal Mask As Long, ByVal pfnCallback As Long, ByVal UserContext As Long) As Long
Private Declare Function EnumProcessModules Lib "psapi" (ByVal hProcess As Long, lphModule As Long, ByVal cb As Long, lpcbNeeded As Long) As Long
'--- version info
Private Declare Function GetFileVersionInfoSize Lib "version" Alias "GetFileVersionInfoSizeW" (ByVal lptstrFilename As Long, lpdwHandle As Long) As Long
Private Declare Function GetFileVersionInfo Lib "version" Alias "GetFileVersionInfoW" (ByVal lptstrFilename As Long, ByVal dwHandle As Long, ByVal dwLen As Long, lpData As Any) As Long
Private Declare Function VerQueryValue Lib "version" Alias "VerQueryValueW" (pBlock As Any, ByVal lpSubBlock As Long, lplpBuffer As Long, puLen As Long) As Long

Private Type EnumContext
    FrameEbp                As Long
    Params                  As String
    IsAnsi                  As Boolean
End Type

'=========================================================================
' Functions
'=========================================================================

Public Function GetPdbCallstack(Optional ByVal ContextPtr As Long, Optional ByVal SymbolsPath As String) As String
    Dim lErrNumber      As Long
    Dim sErrSource      As String
    Dim sErrDescription As String
    Dim hProc           As Long
    Dim hThread         As Long
    Dim bAnsi           As Boolean
    Dim bInit           As Boolean
    Dim lResult         As Long
    Dim sPath           As String
    Dim pfnFTA          As Long
    Dim pfnGMB          As Long
    Dim uCtx            As CAPTURE_CONTEXT
    Dim uFrame          As STACKFRAME
    Dim lAddr           As Long
    Dim lFrames         As Long
    Dim sModule         As String
    Dim lModuleBase     As Long
    Dim uSym            As SYMBOL_INFOW
    Dim cTemp           As Currency
    Dim sName           As String
    Dim lDisp           As Long
    Dim uLine           As IMAGEHLP_LINEW64
    Dim lLineDisp       As Long
    Dim sFile           As String
    Dim uScopeFrame     As IMAGEHLP_STACK_FRAME
    Dim uEnumCtx        As EnumContext
    Dim sFrame          As String
    Dim sModules        As String
    Dim sOut            As String

    lErrNumber = Err.Number
    sErrSource = Err.Source
    sErrDescription = Err.Description
    On Error GoTo EH
    hProc = GetCurrentProcess()
    hThread = GetCurrentThread()
    Call SymSetOptions(SYMOPT_LOAD_LINES Or SYMOPT_DEFERRED Or SYMOPT_UNDNAME)
    bAnsi = (GetProcAddress(GetModuleHandle(StrPtr("dbghelp")), "SymInitializeW") = 0)
    If LenB(SymbolsPath) = 0 Then
        SymbolsPath = pvPathCombine(App.Path, "pdb")
    End If
    SymbolsPath = pvFindRuntimeSymbols(SymbolsPath)
    If bAnsi Then
        sPath = pvGetModulesSearchPath(hProc)
        If LenB(SymbolsPath) <> 0 Then
            sPath = sPath & ";" & SymbolsPath
        End If
        lResult = SymInitializeA(hProc, sPath, 1)
    Else
        lResult = SymInitialize(hProc, 0, 1)
    End If
    If lResult = 0 Then
        sOut = "SymInitialize failed (&H" & Hex$(Err.LastDllError) & ")"
        GoTo QH
    End If
    bInit = True
    If Not bAnsi And LenB(SymbolsPath) <> 0 Then
        '--- goes before the default path which may include a (slow) symbol server
        sPath = String$(2000, 0)
        If SymGetSearchPath(hProc, StrPtr(sPath), Len(sPath) - 1) <> 0 Then
            sPath = SymbolsPath & ";" & Left$(sPath, InStr(sPath, vbNullChar) - 1)
            Call SymSetSearchPath(hProc, StrPtr(sPath))
        End If
    End If
    pfnFTA = GetProcAddress(GetModuleHandle(StrPtr("dbghelp")), "SymFunctionTableAccess")
    pfnGMB = GetProcAddress(GetModuleHandle(StrPtr("dbghelp")), "SymGetModuleBase")
    If ContextPtr <> 0 Then
        '--- walk from exception context, skip extended registers as these might not be present
        Call CopyMemory(uCtx, ByVal ContextPtr, VarPtr(uCtx.ExtendedRegisters(0)) - VarPtr(uCtx))
    Else
        uCtx.ContextFlags = CONTEXT_FULL
        Call RtlCaptureContext(uCtx)
    End If
    uFrame.AddrPC.Offset = uCtx.Eip
    uFrame.AddrPC.Mode = ADDRMODE_FLAT
    uFrame.AddrFrame.Offset = uCtx.Ebp
    uFrame.AddrFrame.Mode = ADDRMODE_FLAT
    uFrame.AddrStack.Offset = uCtx.Esp
    uFrame.AddrStack.Mode = ADDRMODE_FLAT
    Do While StackWalk(MACHINE_I386, hProc, hThread, uFrame, uCtx, 0, pfnFTA, pfnGMB, 0) <> 0
        If uFrame.AddrPC.Offset = 0 Then
            Exit Do
        End If
        '--- a return address may be in another block or function already so look up the call instruction before it
        lAddr = uFrame.AddrPC.Offset
        If lFrames > 0 Or ContextPtr = 0 Then
            lAddr = lAddr - 1
        End If
        lFrames = lFrames + 1
        sModule = pvModuleName(hProc, uFrame.AddrPC.Offset, ModuleBase:=lModuleBase)
        uSym.SizeOfStruct = LenB(uSym) - 2 * (MAX_NAME - 1)
        uSym.MaxNameLen = MAX_NAME
        If bAnsi Then
            lResult = SymFromAddrA(hProc, lAddr, 0, cTemp, uSym)
        Else
            lResult = SymFromAddr(hProc, lAddr, 0, cTemp, uSym)
        End If
        If lResult = 0 Then
            sName = vbNullString
        Else
            If bAnsi Then
                sName = pvToStringA(VarPtr(uSym.NameBuf(0)))
            Else
                sName = pvToString(VarPtr(uSym.NameBuf(0)))
            End If
            Call CopyMemory(lDisp, cTemp, 4)
            lDisp = lDisp + uFrame.AddrPC.Offset - lAddr
        End If
        uLine.SizeOfStruct = LenB(uLine)
        If bAnsi Then
            lResult = SymGetLineFromAddr64A(hProc, lAddr, 0, lLineDisp, uLine)
        Else
            lResult = SymGetLineFromAddr64(hProc, lAddr, 0, lLineDisp, uLine)
        End If
        If lResult = 0 Then
            sFile = vbNullString
        ElseIf bAnsi Then
            sFile = pvToStringA(uLine.FileName)
        Else
            sFile = pvToString(uLine.FileName)
        End If
        uScopeFrame.InstructionOffsetLo = lAddr
        uScopeFrame.FrameOffsetLo = uFrame.AddrFrame.Offset
        uScopeFrame.StackOffsetLo = uFrame.AddrStack.Offset
        Call SymSetContext(hProc, uScopeFrame, 0)
        uEnumCtx.FrameEbp = uFrame.AddrFrame.Offset
        uEnumCtx.Params = vbNullString
        uEnumCtx.IsAnsi = bAnsi
        If bAnsi Then
            Call SymEnumSymbolsA(hProc, 0, 0, AddressOf pvEnumSymCallback, VarPtr(uEnumCtx))
        Else
            Call SymEnumSymbols(hProc, 0, 0, AddressOf pvEnumSymCallback, VarPtr(uEnumCtx))
        End If
        If LenB(uEnumCtx.Params) <> 0 Then
            sFile = vbNullString
        End If
        '--- module relative address for offline symbol lookup
        If LenB(sModule) = 0 Then
            sFrame = "&H" & Hex$(uFrame.AddrPC.Offset)
        Else
            sFrame = sModule & "+&H" & Hex$(uFrame.AddrPC.Offset - lModuleBase)
            If InStr(1, sModules & vbCrLf, vbCrLf & sModule & " ", vbTextCompare) = 0 Then
                sModules = sModules & vbCrLf & sModule & " " & pvBuildModuleInfo(lModuleBase)
            End If
        End If
        If LenB(sName) <> 0 Then
            sFrame = sFrame & "!" & sName & " + &H" & Hex$(lDisp)
        End If
        If lResult <> 0 Then
            sFrame = sFrame & " Line " & uLine.LineNumber
        End If
        If LenB(sFile) <> 0 Then
            sFrame = sFrame & " (" & sFile & ")"
        End If
        If LenB(uEnumCtx.Params) <> 0 Then
            sFrame = sFrame & "  " & uEnumCtx.Params
        End If
        sOut = IIf(LenB(sOut) <> 0, sOut & vbCrLf, vbNullString) & sFrame
    Loop
    If LenB(sModules) <> 0 Then
        sOut = sOut & vbCrLf & "Modules:" & sModules
    End If
QH:
    If bInit Then
        Call SymCleanup(hProc)
    End If
    GetPdbCallstack = sOut
    On Error GoTo 0
    Err.Number = lErrNumber
    Err.Source = sErrSource
    Err.Description = sErrDescription
    Exit Function
EH:
    sOut = sOut & vbCrLf & "Critical error: " & Err.Description
    Resume QH
End Function

Private Function pvFindRuntimeSymbols(sPath As String) As String
    Dim lBase           As Long
    Dim lTimeStamp      As Long
    Dim lImageSize      As Long
    Dim hFind           As Long
    Dim baData(0 To SIZEOF_WIN32_FIND_DATAW - 1) As Byte
    Dim lAttribs        As Long
    Dim sFolder         As String
    Dim nFile           As Integer
    Dim lDbgStamp       As Long
    Dim lDbgSize        As Long

    '--- dbghelp uses the symbols of another build too so find these of the runtime in the process
    On Error GoTo QH
    lBase = GetModuleHandle(StrPtr("msvbvm60"))
    If lBase = 0 Then
        Exit Function
    End If
    Call pvGetModuleStamp(lBase, lTimeStamp, lImageSize)
    '--- no Dir$ here as it breaks the loop of a caller which uses it
    hFind = FindFirstFile(StrPtr(pvPathCombine(sPath, "*")), baData(0))
    If hFind = INVALID_HANDLE_VALUE Then
        Exit Function
    End If
    Do
        Call CopyMemory(lAttribs, baData(0), 4)
        sFolder = pvToString(VarPtr(baData(OFFSET_FIND_FILENAME)))
        If (lAttribs And FILE_ATTRIBUTE_DIRECTORY) <> 0 And sFolder <> ".." Then
            sFolder = IIf(sFolder = ".", sPath, pvPathCombine(sPath, sFolder))
            If GetFileAttributes(StrPtr(pvPathCombine(sFolder, "MSVBVM60.dbg"))) <> INVALID_FILE_ATTRIBUTES Then
                nFile = FreeFile
                Open pvPathCombine(sFolder, "MSVBVM60.dbg") For Binary Access Read Shared As nFile
                Get nFile, 9, lDbgStamp
                Get nFile, 21, lDbgSize
                Close nFile
                nFile = 0
                If lDbgStamp = lTimeStamp And lDbgSize = lImageSize Then
                    pvFindRuntimeSymbols = sFolder
                    Exit Do
                End If
            End If
        End If
    Loop While FindNextFile(hFind, baData(0)) <> 0
QH:
    If nFile <> 0 Then
        Close nFile
    End If
    If hFind <> 0 And hFind <> INVALID_HANDLE_VALUE Then
        Call FindClose(hFind)
    End If
End Function

Private Sub pvGetModuleStamp(ByVal lBase As Long, lTimeStamp As Long, lImageSize As Long)
    Dim lHeader         As Long

    If IsBadReadPtr(lBase, &H40) = 0 Then
        Call CopyMemory(lHeader, ByVal lBase + &H3C, 4)
        If IsBadReadPtr(lBase + lHeader, &H54) = 0 Then
            Call CopyMemory(lTimeStamp, ByVal lBase + lHeader + 8, 4)
            Call CopyMemory(lImageSize, ByVal lBase + lHeader + &H50, 4)
        End If
    End If
End Sub

Private Function pvPathCombine(sPath As String, sFile As String) As String
    pvPathCombine = sPath & IIf(LenB(sPath) <> 0 And Right$(sPath, 1) <> "\" And LenB(sFile) <> 0, "\", vbNullString) & sFile
End Function

Private Function pvEnumSymCallback(uSym As SYMBOL_INFOW, ByVal lSymbolSize As Long, uEnumCtx As EnumContext) As Long
    Dim lReg            As Long
    Dim lOffset         As Long
    Dim lValAddr        As Long
    Dim lValue          As Long
    Dim sName           As String
    Dim sVal            As String

    On Error GoTo QH
    pvEnumSymCallback = 1
    If (uSym.Flags And SYMFLAG_PARAMETER) = 0 Then
        If (uSym.Flags And (SYMFLAG_REGREL Or SYMFLAG_FRAMEREL)) = 0 Then
            Exit Function
        End If
        If uSym.AddressLo <= 0 Then
            Exit Function
        End If
    End If
    If uEnumCtx.IsAnsi Then
        sName = pvToStringA(VarPtr(uSym.NameBuf(0)))
    Else
        sName = pvToString(VarPtr(uSym.NameBuf(0)))
    End If
    If LenB(sName) = 0 Then
        Exit Function
    End If
    If (uSym.Flags And SYMFLAG_VALUEPRESENT) <> 0 Then
        sVal = "&H" & Hex$(uSym.ValueLo)
    ElseIf (uSym.Flags And (SYMFLAG_REGREL Or SYMFLAG_FRAMEREL)) <> 0 Then
        lReg = uSym.Register
        lOffset = uSym.AddressLo
        If lReg = CV_REG_EBP Or lReg = CV_ALLREG_VFRAME Or (lReg = DBGHELP51_REG_EBP And uEnumCtx.IsAnsi) Or (uSym.Flags And SYMFLAG_FRAMEREL) <> 0 Then
            lValAddr = uEnumCtx.FrameEbp + lOffset
            If IsBadReadPtr(lValAddr, 4) = 0 Then
                Call CopyMemory(lValue, ByVal lValAddr, 4)
                If Left$(sName, 1) = "s" And Mid$(sName, 2, 1) = UCase$(Mid$(sName, 2, 1)) Then
                    sVal = pvDumpString(lValue)
                Else
                    sVal = "&H" & Hex$(lValue)
                    If lValue <> 0 Then
                        If IsBadReadPtr(lValue, 4) = 0 Then
                            Call CopyMemory(lValue, ByVal lValue, 4)
                            sVal = sVal & "->&H" & Hex$(lValue)
                        End If
                    End If
                End If
            Else
                sVal = "<unreadable>"
            End If
        ElseIf lOffset < 0 Then
            sVal = "<" & pvRegName(lReg) & "-&H" & Hex$(-lOffset) & ">"
        Else
            sVal = "<" & pvRegName(lReg) & "+&H" & Hex$(lOffset) & ">"
        End If
    Else
        sVal = "<?>"
    End If
    uEnumCtx.Params = IIf(LenB(uEnumCtx.Params) <> 0, uEnumCtx.Params & ", ", vbNullString) & sName & "=" & sVal
QH:
End Function

Private Function pvModuleName(ByVal hProc As Long, ByVal lAddr As Long, Optional ModuleBase As Long) As String
    Dim lBase           As Long
    Dim lLen            As Long
    Dim lPos            As Long
    Dim sPath           As String

    lBase = SymGetModuleBase(hProc, lAddr)
    ModuleBase = lBase
    If lBase = 0 Then
        Exit Function
    End If
    sPath = String$(MAX_PATH, 0)
    lLen = GetModuleFileName(lBase, StrPtr(sPath), MAX_PATH)
    If lLen = 0 Then
        Exit Function
    End If
    sPath = Left$(sPath, lLen)
    lPos = InStrRev(sPath, "\")
    If lPos > 0 Then
        sPath = Mid$(sPath, lPos + 1)
    End If
    pvModuleName = sPath
End Function

Private Function pvGetModulesSearchPath(ByVal hProc As Long) As String
    Dim sResult         As String
    Dim aModules()      As Long
    Dim lNeeded         As Long
    Dim lCount          As Long
    Dim lIdx            As Long
    Dim sPath           As String
    Dim lLen            As Long
    Dim lPos            As Long

    sResult = "."
    ReDim aModules(0 To 1023) As Long
    If EnumProcessModules(hProc, aModules(0), 4 * (UBound(aModules) + 1), lNeeded) <> 0 Then
        lCount = lNeeded \ 4
        If lCount > UBound(aModules) + 1 Then
            lCount = UBound(aModules) + 1
        End If
        For lIdx = 0 To lCount - 1
            sPath = String$(MAX_PATH, 0)
            lLen = GetModuleFileName(aModules(lIdx), StrPtr(sPath), MAX_PATH)
            lPos = InStrRev(Left$(sPath, lLen), "\")
            If lPos > 1 Then
                sPath = Left$(sPath, lPos - 1)
                If InStr(1, ";" & sResult & ";", ";" & sPath & ";", vbTextCompare) = 0 Then
                    sResult = sResult & ";" & sPath
                End If
            End If
        Next
    End If
    pvGetModulesSearchPath = sResult
End Function

Private Function pvBuildModuleInfo(ByVal lBase As Long) As String
    Dim lTimeStamp      As Long
    Dim lImageSize      As Long
    Dim sPath           As String
    Dim lLen            As Long
    Dim lSize           As Long
    Dim baBuffer()      As Byte
    Dim lPtr            As Long
    Dim lVerMS          As Long
    Dim lVerLS          As Long
    Dim sVersion        As String

    '--- timestamp and image size from PE header are the symbol server keys
    Call pvGetModuleStamp(lBase, lTimeStamp, lImageSize)
    sPath = String$(MAX_PATH, 0)
    lLen = GetModuleFileName(lBase, StrPtr(sPath), MAX_PATH)
    sPath = Left$(sPath, lLen)
    lSize = GetFileVersionInfoSize(StrPtr(sPath), 0)
    If lSize > 0 Then
        ReDim baBuffer(0 To lSize - 1) As Byte
        If GetFileVersionInfo(StrPtr(sPath), 0, lSize, baBuffer(0)) <> 0 Then
            If VerQueryValue(baBuffer(0), StrPtr("\"), lPtr, lLen) <> 0 Then
                Call CopyMemory(lVerMS, ByVal lPtr + 8, 4)
                Call CopyMemory(lVerLS, ByVal lPtr + 12, 4)
                sVersion = (lVerMS \ &H10000 And &HFFFF&) & "." & (lVerMS And &HFFFF&) & "." & _
                    (lVerLS \ &H10000 And &HFFFF&) & "." & (lVerLS And &HFFFF&) & " "
            End If
        End If
    End If
    pvBuildModuleInfo = sVersion & "(&H" & Hex$(lTimeStamp) & ", &H" & Hex$(lImageSize) & ")"
End Function

Private Function pvDumpString(ByVal lPtr As Long) As String
    Dim lValue          As Long
    Dim sResult         As String

    If lPtr <> 0 Then
        If IsBadReadPtr(lPtr, 4) = 0 Then
            Call CopyMemory(lValue, ByVal lPtr, 4)
        End If
    End If
    '--- ByRef pointer to valid BSTR is stronger evidence than stack data resembling one
    If lValue <> 0 Then
        If pvTryDumpString(lValue, sResult) Then
            pvDumpString = "&H" & Hex$(lPtr) & "->""" & Replace(sResult, """", """""") & """"
            Exit Function
        End If
    End If
    If pvTryDumpString(lPtr, sResult) Then
        pvDumpString = """" & Replace(sResult, """", """""") & """"
        Exit Function
    End If
    pvDumpString = "&H" & Hex$(lPtr)
    If lPtr <> 0 And lValue = 0 Then
        If IsBadReadPtr(lPtr, 4) = 0 Then
            pvDumpString = pvDumpString & "->"""""
        End If
    End If
End Function

Private Function pvTryDumpString(ByVal lPtr As Long, sResult As String) As Boolean
    Dim lLen            As Long
    Dim nChar           As Integer

    If lPtr = 0 Then
        sResult = vbNullString
        pvTryDumpString = True
        Exit Function
    End If
    If IsBadReadPtr(lPtr - 4, 4) <> 0 Then
        Exit Function
    End If
    Call CopyMemory(lLen, ByVal lPtr - 4, 4)
    If lLen < 0 Or lLen > 2 * MAX_STR_DUMP Or (lLen And 1) <> 0 Then
        Exit Function
    End If
    If IsBadReadPtr(lPtr, lLen + 2) <> 0 Then
        Exit Function
    End If
    Call CopyMemory(nChar, ByVal lPtr + lLen, 2)
    If nChar <> 0 Then
        Exit Function
    End If
    sResult = pvToString(lPtr)
    '--- success
    pvTryDumpString = True
End Function

Private Function pvToString(ByVal lPtr As Long) As String
    Call SysReAllocString(VarPtr(pvToString), lPtr)
End Function

Private Function pvToStringA(ByVal lPtr As Long) As String
    If lPtr <> 0 Then
        pvToStringA = String$(lstrlenA(lPtr), 0)
        Call CopyMemory(ByVal pvToStringA, ByVal lPtr, Len(pvToStringA))
    End If
End Function

Private Function pvRegName(ByVal lReg As Long) As String
    Static vNames       As Variant

    If lReg = CV_ALLREG_VFRAME Then
        pvRegName = "VFRAME"
    ElseIf lReg >= 1 And lReg <= 30 Then
        If Not IsArray(vNames) Then
            vNames = Split("AL CL DL BL AH CH DH BH AX CX DX BX SP BP SI DI EAX ECX EDX EBX ESP EBP ESI EDI ES CS SS DS FS GS")
        End If
        pvRegName = vNames(lReg - 1)
    Else
        pvRegName = "reg" & lReg
    End If
End Function
