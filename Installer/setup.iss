#define MyAppName "ClickNLoad Bridge"
#define MyAppVersion "2.2.2.3"
#define MyAppPublisher "Lukas Sonderegger"
#define MyAppURL "https://github.com/soendi/clicknload"
#define MyAppExeName "ClickNLoadBridge.exe"

[Setup]
AppId={{C0FFEEC0-C0FF-EEC0-FFEE-C0FFEEC0FFEE}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={autopf}\ClickNLoad Bridge
DefaultGroupName=ClickNLoad Bridge
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=ClickNLoadBridge_Setup
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\ClickNLoadBridge.exe
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=yes
UninstallDisplayName=ClickNLoad Bridge
CloseApplications=force
RestartApplications=yes

[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "Desktopverkn�pfung"; GroupDescription: "Zus�tzliche Symbole:"; Flags: checkedonce
Name: "autostart"; Description: "Mit Windows starten"; GroupDescription: "Autostart:"
Name: "systray"; Description: "Direkt in den Systray starten"; GroupDescription: "Autostart:"; Flags: unchecked

[Files]
Source: "..\dist\ClickNLoadBridge.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\ClickNLoad Bridge"; Filename: "{app}\{#MyAppExeName}"; Parameters: "/start"; WorkingDir: "{app}"
Name: "{group}\{cm:UninstallProgram,ClickNLoad Bridge}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\ClickNLoad Bridge"; Filename: "{app}\{#MyAppExeName}"; Parameters: "/start"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Parameters: "/start"; Description: "ClickNLoad Bridge starten"; Flags: nowait postinstall skipifnotsilent; WorkingDir: "{app}"
Filename: "{app}\{#MyAppExeName}"; Parameters: "/start"; Description: ""; Flags: nowait postinstall skipifsilent; WorkingDir: "{app}"

[Registry]
; Uninstall-Eintrag (wird bei Deinstallation automatisch entfernt)
; Bewusst HKCU: Setup laeuft ohne Adminrechte (PrivilegesRequired=lowest),
; HKLM waere nicht beschreibbar ("Zugriff verweigert", RegCreateKeyEx code 5).
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Uninstall\ClickNLoadBridge"; Flags: uninsdeletekey
; App-Einstellungen in HKCU (wird bei Deinstallation entfernt, bei Update beibehalten)
Root: HKCU; Subkey: "Software\ClickNLoadBridge"; Flags: uninsdeletekey

[UninstallRun]
Filename: "{app}\{#MyAppExeName}"; Parameters: "/uninstall"; Flags: runhidden

[Code]
const
  APP_NAME = 'ClickNLoad Bridge';

procedure CreateAutostartTask(ExePath: String);
var
  ResultCode: Integer;
begin
  Exec('powershell', '-NoProfile -Command "'
    + '$action = New-ScheduledTaskAction -Execute ''' + ExePath + ''' -Argument ''/start'';'
    + '$trigger = New-ScheduledTaskTrigger -AtLogon;'
    + '$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 0);'
    + 'Register-ScheduledTask -TaskName ''' + APP_NAME + ''' -Action $action -Trigger $trigger -Settings $settings -Force"',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure RemoveAutostartTask;
var
  ResultCode: Integer;
begin
  Exec('powershell', '-NoProfile -Command "'
    + 'Unregister-ScheduledTask -TaskName ''' + APP_NAME + ''' -Confirm:$false -ErrorAction SilentlyContinue"',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure SetSystrayRegistry;
var
  ResultCode: Integer;
begin
  Exec('reg', 'add HKCU\Software\ClickNLoadBridge /v start_in_systray /t REG_SZ /d 1 /f',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ExePath: String;
begin
  if CurStep = ssPostInstall then
  begin
    ExePath := ExpandConstant('{app}\{#MyAppExeName}');
    if IsTaskSelected('autostart') then
      CreateAutostartTask(ExePath);
    if IsTaskSelected('systray') then
      SetSystrayRegistry;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemoveAutostartTask;
end;
