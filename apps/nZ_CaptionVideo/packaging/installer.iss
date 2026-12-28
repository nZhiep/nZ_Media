; nZ_CaptionVideo — file cài đặt Windows (Inno Setup 6)
;   iscc /DAppVersion=1.0.0 packaging\installer.iss
; Cần có dist\nZ_CaptionVideo\ (PyInstaller) trước.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppName "nZ_CaptionVideo"
#define AppExe "nZ_CaptionVideo.exe"

[Setup]
AppId={{B6C2E3B4-6E1F-4D0B-9C5E-7A1F2D3C4B5A}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=nZhiep
AppPublisherURL=https://github.com/nZhiep/nZ_CaptionVideo
AppSupportURL=https://github.com/nZhiep/nZ_CaptionVideo/issues
AppUpdatesURL=https://github.com/nZhiep/nZ_CaptionVideo/releases
; cài cho người dùng hiện tại — không cần quyền quản trị
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName} {#AppVersion}
SetupIconFile=..\assets\icon.ico
WizardStyle=modern
WizardImageFile=..\assets\wizard.bmp
WizardSmallImageFile=..\assets\wizard_small.bmp
OutputDir=..\release
OutputBaseFilename={#AppName}-{#AppVersion}-Setup
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
en.DesktopIcon=Tạo lối tắt trên Desktop
en.AssocMp4=Thêm "Mở bằng nZ_CaptionVideo" khi bấm chuột phải vào video
en.LaunchApp=Mở nZ_CaptionVideo

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopIcon}"
Name: "contextmenu"; Description: "{cm:AssocMp4}"; Flags: unchecked

[Files]
Source: "..\dist\nZ_CaptionVideo\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "nZ.CaptionVideo"
Name: "{group}\Gỡ cài đặt {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon; AppUserModelID: "nZ.CaptionVideo"

[Registry]
; menu chuột phải cho các đuôi video phổ biến
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.mp4\shell\nZCaptionVideo"; ValueType: string; ValueName: ""; ValueData: "Mở bằng nZ_CaptionVideo"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.mp4\shell\nZCaptionVideo"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe}"; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.mp4\shell\nZCaptionVideo\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.mkv\shell\nZCaptionVideo"; ValueType: string; ValueName: ""; ValueData: "Mở bằng nZ_CaptionVideo"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.mkv\shell\nZCaptionVideo"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe}"; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.mkv\shell\nZCaptionVideo\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.mov\shell\nZCaptionVideo"; ValueType: string; ValueName: ""; ValueData: "Mở bằng nZ_CaptionVideo"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.mov\shell\nZCaptionVideo"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe}"; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.mov\shell\nZCaptionVideo\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: contextmenu

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchApp}"; Flags: nowait postinstall skipifsilent
