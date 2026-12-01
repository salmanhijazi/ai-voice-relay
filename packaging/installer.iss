; Inno Setup script for the AI Voice Relay installer (https://jrsoftware.org/isinfo.php).
;
; Don't compile this directly: packaging/build.py builds the app first and then
; runs ISCC with these defines:
;   AppVersion  version number, e.g. 0.1.0
;   SourceDir   PyInstaller's output folder (dist\AIVoiceRelay)
;   OutputDir   where to write the setup exe
;   IconFile    AI Voice Relay's .ico
;
; Installs per user (no admin prompt) into %LOCALAPPDATA%\Programs\AI Voice Relay.

#ifndef AppVersion
  #error Run packaging/build.py instead of compiling this script directly.
#endif

#define AppName "AI Voice Relay"
#define AppExe "AIVoiceRelay.exe"

[Setup]
; AppId identifies the app across upgrades. Never change it.
AppId={{A62F5D9B-006B-42E8-B1C1-0943F5CF3240}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=AI Voice Relay contributors
AppPublisherURL=https://github.com/salmanhijazi/ai-voice-relay
AppSupportURL=https://github.com/salmanhijazi/ai-voice-relay/issues
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
OutputDir={#OutputDir}
OutputBaseFilename=AIVoiceRelay-{#AppVersion}-setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExe}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; AI Voice Relay holds this mutex while running, so Setup can ask the user to quit it first.
AppMutex=AIVoiceRelay.SingleInstance
CloseApplications=yes

[Tasks]
Name: "autostart"; Description: "Start {#AppName} when Windows starts"
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; AppUserModelID must match APP_USER_MODEL_ID in icons.py, so Windows treats the
; shortcut and the running app as one app (Start search, taskbar pinning, grouping).
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "AIVoiceRelay.App"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "AIVoiceRelay.App"; Tasks: desktopicon

[Registry]
; The same value AI Voice Relay's own "Start when Windows starts" checkbox uses (see autostart.py).
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; \
  ValueName: "{#AppName}"; ValueData: """{app}\{#AppExe}"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
