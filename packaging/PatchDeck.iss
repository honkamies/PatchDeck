#ifndef AppVersion
  #define AppVersion "0.2.0"
#endif

[Setup]
AppId={{8E92D6F4-4B7A-4C12-9F2E-52B1F44E7C1A}
AppName=PatchDeck
AppVersion={#AppVersion}
AppPublisher=honkamies
AppPublisherURL=https://github.com/honkamies/PatchDeck
AppSupportURL=https://github.com/honkamies/PatchDeck/issues
DefaultDirName={autopf}\PatchDeck
DefaultGroupName=PatchDeck
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\release
OutputBaseFilename=PatchDeck-Windows-Setup
SetupIconFile=..\patchybrowser\assets\patchdeck.ico
UninstallDisplayIcon={app}\PatchDeck.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\PatchDeck\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\PatchDeck"; Filename: "{app}\PatchDeck.exe"
Name: "{autodesktop}\PatchDeck"; Filename: "{app}\PatchDeck.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PatchDeck.exe"; Description: "{cm:LaunchProgram,PatchDeck}"; Flags: nowait postinstall skipifsilent
