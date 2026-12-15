Unicode True
RequestExecutionLevel user
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"

!ifndef VERSION
  !define VERSION "1.0.3"
!endif

Name "WowCursor"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\WowCursor"
SetCompressor /SOLID lzma
!define APPKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\WowCursor"
!define EDGEKEY "Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

!ifdef APPICON
  !define MUI_ICON "${APPICON}"
  !define MUI_UNICON "${APPICON}"
!endif

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\WowCursor.exe"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
    ${IfNot} ${RunningX64}
        MessageBox MB_OK|MB_ICONSTOP "WowCursor 需要 64 位 Windows。" /SD IDOK
        SetErrorLevel 1
        Abort
    ${EndIf}
FunctionEnd

Section
    SetRegView 32
    ReadRegStr $0 HKLM "${EDGEKEY}" "pv"
    ReadRegStr $1 HKCU "${EDGEKEY}" "pv"
    ${If} $0 == ""
    ${OrIf} $0 == "0.0.0.0"
        ${If} $1 == ""
        ${OrIf} $1 == "0.0.0.0"
            InitPluginsDir
            SetOutPath "$PLUGINSDIR"
            File /oname=WebView2Setup.exe "${BOOTSTRAPPER}"
            ClearErrors
            ExecWait '"$PLUGINSDIR\WebView2Setup.exe" /silent /install' $2
            ${If} ${Errors}
            ${OrIf} $2 != 0
                MessageBox MB_OK|MB_ICONSTOP "无法安装 Microsoft Edge WebView2 Runtime。请检查网络后重新运行安装程序。" /SD IDOK
                SetErrorLevel 1
                Abort
            ${EndIf}
        ${EndIf}
    ${EndIf}
    SetRegView 64
    ; Replace any previous install in the default location.
    IfFileExists "$INSTDIR\Uninstall.exe" 0 +3
        ExecWait '"$INSTDIR\Uninstall.exe" /S' $3
        Sleep 500
    RMDir /r "$INSTDIR"
    SetOutPath "$INSTDIR"
    File /r "${PAYLOAD}\*.*"
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    !ifdef APPICON
      File /oname=app.ico "${APPICON}"
      CreateShortCut "$SMPROGRAMS\WowCursor.lnk" "$INSTDIR\WowCursor.exe" "" "$INSTDIR\app.ico"
      WriteRegStr HKCU "${APPKEY}" "DisplayIcon" "$INSTDIR\app.ico"
    !else
      CreateShortCut "$SMPROGRAMS\WowCursor.lnk" "$INSTDIR\WowCursor.exe"
      WriteRegStr HKCU "${APPKEY}" "DisplayIcon" "$INSTDIR\WowCursor.exe"
    !endif
    WriteRegStr HKCU "${APPKEY}" "DisplayName" "WowCursor"
    WriteRegStr HKCU "${APPKEY}" "DisplayVersion" "${VERSION}"
    WriteRegStr HKCU "${APPKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd

Section "Uninstall"
    SetRegView 64
    Delete "$SMPROGRAMS\WowCursor.lnk"
    Delete "$INSTDIR\WowCursor.exe"
    Delete "$INSTDIR\Uninstall.exe"
    Delete "$INSTDIR\app.ico"
    RMDir /r "$INSTDIR\backend"
    RMDir /r "$INSTDIR\frontend"
    RMDir /r "$INSTDIR\runtime"
    RMDir "$INSTDIR"
    DeleteRegKey HKCU "${APPKEY}"
SectionEnd
