#ifndef AppVersion
  #error Pass /DAppVersion=x.y.z
#endif
[Setup]
AppId={{F322F05D-22ED-4807-B20A-A62A5D9986FE}
AppName=Skydive Mini
AppVersion={#AppVersion}
AppPublisher=Esk7lled
AppPublisherURL=https://github.com/Esk7lled/skydive-mini
AppUpdatesURL=https://github.com/Esk7lled/skydive-mini/releases
DefaultDirName={localappdata}\Programs\Skydive Mini
DefaultGroupName=Skydive Mini
DisableProgramGroupPage=yes
DisableDirPage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
LicenseFile=LICENSE
InfoBeforeFile=PRIVACY.txt
WizardStyle=modern dark
SetupIconFile=skydive-swift.ico
UninstallDisplayIcon={app}\skydive-mini.exe
OutputDir=dist
OutputBaseFilename=Skydive-Mini-setup
Compression=none
SolidCompression=no
CloseApplications=yes
RestartApplications=no
DisableFinishedPage=yes
VersionInfoVersion={#AppVersion}.0

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked
Name: startmenu; Description: "Create a Start menu shortcut"

[Files]
Source: "dist\skydive-mini.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "PRIVACY.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "THIRD_PARTY_LICENSES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "installed.marker"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userdesktop}\Skydive Mini"; Filename: "{app}\skydive-mini.exe"; Tasks: desktopicon
Name: "{userprograms}\Skydive Mini"; Filename: "{app}\skydive-mini.exe"; Tasks: startmenu

[Run]
Filename: "{app}\skydive-mini.exe"; Parameters: "--setup"; WorkingDir: "{app}"; StatusMsg: "Opening Skydive Mini Setup…"; Flags: nowait skipifsilent
