; Installs for the current user only, so Windows doesn't ask for an administrator.
Unicode true
!include MUI2.nsh
!include FileFunc.nsh
!include LogicLib.nsh
!define NAME "File Converter"
!define EXE "$INSTDIR\${NAME}.exe"
!define UNINSTALL "Software\Microsoft\Windows\CurrentVersion\Uninstall\${NAME}"
Name "${NAME}"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\${NAME}"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 64
VIProductVersion "${VERSION}.0"
VIAddVersionKey ProductName "${NAME}"
VIAddVersionKey FileDescription "${NAME} Setup"
VIAddVersionKey FileVersion "${VERSION}"
VIAddVersionKey LegalCopyright "ShaiiMoonlight"

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_FINISHPAGE_RUN "${EXE}"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE English

; /UPDATE: the app is installing its own new version, and wants to be opened again.
Var Update
Var Waited
Function .onInit
  StrCpy $Waited 0
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/UPDATE" $1
  ${If} ${Errors}
    StrCpy $Update 0
  ${Else}
    StrCpy $Update 1
  ${EndIf}
FunctionEnd
Function .onInstFailed   ; the old version is still there: go back to it
  RMDir /r "$INSTDIR\_new"
  ${If} $Update == 1
    Exec '"${EXE}"'
  ${EndIf}
FunctionEnd
Function .onInstSuccess
  ${If} $Update == 1
    Exec '"${EXE}"'
  ${EndIf}
FunctionEnd

; A running program can't be replaced, and stopping it could lose work.
!macro WaitUntilClosed UN
Function ${UN}WaitUntilClosed
  again:
  IfFileExists "${EXE}" 0 closed
  ClearErrors
  FileOpen $0 "${EXE}" a
  IfErrors 0 free
  ${If} $Update == 1
  ${AndIf} $Waited < 120
    Sleep 500   ; the app started this and is about to close
    IntOp $Waited $Waited + 1
    Goto again
  ${EndIf}
  MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "${NAME} is open. Close it, then choose Retry." /SD IDCANCEL IDRETRY again
  Abort
  free:
  FileClose $0
  closed:
FunctionEnd
!macroend
!insertmacro WaitUntilClosed ""
!insertmacro WaitUntilClosed "un."

!macro Menu KEY
  WriteRegStr HKCU "Software\Classes\${KEY}\shell\FileConverter" "" "Convert with ${NAME}"
  WriteRegStr HKCU "Software\Classes\${KEY}\shell\FileConverter" "Icon" '"${EXE}"'
  WriteRegStr HKCU "Software\Classes\${KEY}\shell\FileConverter" "MultiSelectModel" "Player"
  WriteRegStr HKCU "Software\Classes\${KEY}\shell\FileConverter\command" "" '"${EXE}" "%1"'
!macroend

Section
  Call WaitUntilClosed
  ; Unpack everything first, so that a full disk can't leave half a program.
  RMDir /r "$INSTDIR\_new"
  SetOutPath "$INSTDIR\_new"
  File /r "${SOURCE}/*"
  SetOutPath "$INSTDIR"
  RMDir /r "$INSTDIR\_internal"
  Delete "${EXE}"
  ClearErrors
  Rename "$INSTDIR\_new\_internal" "$INSTDIR\_internal"
  Rename "$INSTDIR\_new\${NAME}.exe" "${EXE}"
  ${If} ${Errors}   ; something still had a file open
    CopyFiles /SILENT "$INSTDIR\_new\*.*" "$INSTDIR"
  ${EndIf}
  RMDir /r "$INSTDIR\_new"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\${NAME}.lnk" "${EXE}"
  ${If} $Update == 0   ; an icon someone removed shouldn't come back with every update
    CreateShortcut "$DESKTOP\${NAME}.lnk" "${EXE}"
  ${EndIf}
  !insertmacro Menu "*"
  !insertmacro Menu "Directory"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayName" "${NAME}"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTALL}" "Publisher" "ShaiiMoonlight"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayIcon" "${EXE}"
  WriteRegStr HKCU "${UNINSTALL}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINSTALL}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL}" "NoRepair" 1
SectionEnd

Section Uninstall
  Call un.WaitUntilClosed
  RMDir /r "$INSTDIR\_internal"
  Delete "${EXE}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  RMDir /r "$LOCALAPPDATA\${NAME}"
  Delete "$SMPROGRAMS\${NAME}.lnk"
  Delete "$DESKTOP\${NAME}.lnk"
  DeleteRegKey HKCU "Software\Classes\*\shell\FileConverter"
  DeleteRegKey HKCU "Software\Classes\Directory\shell\FileConverter"
  DeleteRegKey HKCU "${UNINSTALL}"
SectionEnd
