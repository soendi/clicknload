#define MyAppName "ClickNLoad Bridge"
#define MyAppVersion "2.2.3.10"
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
; Autostart ueber die Registry (HKCU\...\Run) statt Aufgabenplanung:
; kein Task in der Aufgabenplanungsbibliothek, keine Adminrechte noetig.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "ClickNLoadBridge"; ValueData: """{app}\ClickNLoadBridge.exe"" /start"; Tasks: autostart; Flags: uninsdeletevalue
; App-Einstellungen in HKCU (wird bei Deinstallation entfernt, bei Update beibehalten)
Root: HKCU; Subkey: "Software\ClickNLoadBridge"; Flags: uninsdeletekey
; .dlc-Dateizuordnung pro Benutzer (HKCU\Software\Classes), ohne Adminrechte.
; Doppelklick: "ClickNLoadBridge.exe" /dlc "<Datei>" - uebergibt den Container
; an MyJDownloader (gleicher Weg wie der Downloads-Watcher).
; Check: DlcAssociationWanted - bleibt aus, wenn der Benutzer die Zuordnung
; in den Einstellungen abgeschaltet hat (dlc_assoc=0).
Root: HKCU; Subkey: "Software\Classes\.dlc"; ValueType: string; ValueName: ""; ValueData: "ClickNLoadBridge.dlc"; Flags: uninsdeletevalue; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\.dlc\OpenWithProgids"; ValueType: none; ValueName: "ClickNLoadBridge.dlc"; Flags: uninsdeletevalue; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\ClickNLoadBridge.dlc"; ValueType: string; ValueName: ""; ValueData: "DLC-Container"; Flags: uninsdeletekey; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\ClickNLoadBridge.dlc"; ValueType: string; ValueName: "FriendlyTypeName"; ValueData: "DLC-Container"; Flags: uninsdeletekey; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\ClickNLoadBridge.dlc\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\ClickNLoadBridge.exe"",0"; Flags: uninsdeletekey; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\ClickNLoadBridge.dlc\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\ClickNLoadBridge.exe"" /dlc ""%1"""; Flags: uninsdeletekey; Check: DlcAssociationWanted

; CCF und RSDF: gleiche Zuordnung, JDownloader erkennt den Typ an der Endung.
Root: HKCU; Subkey: "Software\Classes\.ccf"; ValueType: string; ValueName: ""; ValueData: "ClickNLoadBridge.ccf"; Flags: uninsdeletevalue; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\.ccf\OpenWithProgids"; ValueType: none; ValueName: "ClickNLoadBridge.ccf"; Flags: uninsdeletevalue; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\ClickNLoadBridge.ccf"; ValueType: string; ValueName: ""; ValueData: "CCF-Container"; Flags: uninsdeletekey; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\ClickNLoadBridge.ccf"; ValueType: string; ValueName: "FriendlyTypeName"; ValueData: "CCF-Container"; Flags: uninsdeletekey; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\ClickNLoadBridge.ccf\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\ClickNLoadBridge.exe"",0"; Flags: uninsdeletekey; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\ClickNLoadBridge.ccf\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\ClickNLoadBridge.exe"" /dlc ""%1"""; Flags: uninsdeletekey; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\.rsdf"; ValueType: string; ValueName: ""; ValueData: "ClickNLoadBridge.rsdf"; Flags: uninsdeletevalue; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\.rsdf\OpenWithProgids"; ValueType: none; ValueName: "ClickNLoadBridge.rsdf"; Flags: uninsdeletevalue; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\ClickNLoadBridge.rsdf"; ValueType: string; ValueName: ""; ValueData: "RSDF-Container"; Flags: uninsdeletekey; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\ClickNLoadBridge.rsdf"; ValueType: string; ValueName: "FriendlyTypeName"; ValueData: "RSDF-Container"; Flags: uninsdeletekey; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\ClickNLoadBridge.rsdf\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\ClickNLoadBridge.exe"",0"; Flags: uninsdeletekey; Check: DlcAssociationWanted
Root: HKCU; Subkey: "Software\Classes\ClickNLoadBridge.rsdf\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\ClickNLoadBridge.exe"" /dlc ""%1"""; Flags: uninsdeletekey; Check: DlcAssociationWanted

[UninstallRun]
Filename: "{app}\{#MyAppExeName}"; Parameters: "/uninstall"; Flags: runhidden

[Code]
const
  APP_NAME = 'ClickNLoad Bridge';

function DlcAssociationWanted: Boolean;
var
  Value: String;
begin
  { Erstinstallation und Updates legen die Zuordnung an. Hat der Benutzer sie
    in den Einstellungen abgeschaltet (dlc_assoc=0), bleibt sie auch nach
    einem Update aus. }
  Result := not RegQueryStringValue(HKCU, 'Software\ClickNLoadBridge', 'dlc_assoc', Value)
            or (Value <> '0');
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
begin
  if CurStep = ssPostInstall then
  begin
    { Autostart liegt jetzt in HKCU\...\Run ([Registry], Task "autostart").
      Den Task aus frueheren Versionen entfernen, sonst startet die App doppelt. }
    RemoveAutostartTask;
    if IsTaskSelected('systray') then
      SetSystrayRegistry;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemoveAutostartTask;
end;
