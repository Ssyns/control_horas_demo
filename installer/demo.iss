; Instalador de la demo de Control de Horas (Inno Setup 6)
; Compilar con: iscc installer\demo.iss  (desde la carpeta de la demo)

#define MyAppName "Control de Horas (Demo)"
#define MyAppVersion "1.0.0"
#define MyAppExeName "ControlDeHoras.exe"

[Setup]
AppId={{B7D2E4F1-9A3C-4E6B-8F1D-2C5A7E9B0F42}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=Control de Horas
DefaultDirName={localappdata}\ControlHorasDemo
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Instalar-ControlHoras-Demo
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#MyAppName}
SetupIconFile=icono.ico

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear acceso directo en el Escritorio"; GroupDescription: "Accesos directos:"; Flags: checkedonce

[Files]
; Todo el contenido de la demo, salvo el propio instalador y el repo git.
Source: "..\*"; DestDir: "{app}"; Excludes: ".git,.git\*,installer,installer\*,dist,dist\*"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\Desinstalar {#MyAppName}"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Abrir la demo ahora"; Flags: nowait postinstall skipifsilent
