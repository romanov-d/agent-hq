[Setup]
AppId=solutions.atoms.AgentHQ
AppName=Agent HQ
AppVersion=0.8.0
DefaultDirName={localappdata}\Programs\Agent HQ
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Agent-HQ-Windows-x64
UninstallDisplayIcon={app}\Agent HQ.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
[Files]
Source: "..\dist\Agent HQ\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Icons]
Name: "{userprograms}\Agent HQ"; Filename: "{app}\Agent HQ.exe"
[Run]
Filename: "{app}\Agent HQ.exe"; Description: "Open Agent HQ"; Flags: nowait postinstall skipifsilent
