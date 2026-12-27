; Inno Setup script to build an installable Windows Setup EXE for OpenScholar Studio
#define MyAppName "OpenScholar Studio"
#ifndef MyAppVersion
  #define MyAppVersion "0.1.1"
#endif
#define MyAppPublisher "OpenScholar Contributors"
#define MyAppURL "https://github.com/miraclewt/openscholar"
#define MyAppExeName "OpenScholarStudio.exe"
#define MyAppId "{7A9B4C2D-6E1F-4F2A-8B3D-9E5C1A2B3C4D}"

[Setup]
AppId={{7A9B4C2D-6E1F-4F2A-8B3D-9E5C1A2B3C4D}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
LicenseFile=..\LICENSE
SetupIconFile=..\packaging\app_icon.ico
OutputDir=..\dist
OutputBaseFilename=OpenScholarStudio-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
CloseApplications=no
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
function GetUninstallExe(): String;
var
  RegPath: String;
  UninstStr: String;
begin
  RegPath := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#MyAppId}_is1';
  UninstStr := '';
  if not RegQueryStringValue(HKCU, RegPath, 'UninstallString', UninstStr) then
    RegQueryStringValue(HKLM, RegPath, 'UninstallString', UninstStr);
  Result := RemoveQuotes(Trim(UninstStr));
end;

function InitializeSetup(): Boolean;
var
  UninstExe: String;
  ResultCode: Integer;
begin
  Result := True;
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#MyAppExeName} /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  UninstExe := GetUninstallExe();
  if (UninstExe <> '') and FileExists(UninstExe) then
  begin
    Exec(UninstExe, '/VERYSILENT /NORESTART /SUPPRESSMSGBOXES', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#MyAppExeName} /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  end;
end;
