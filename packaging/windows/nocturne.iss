; Nocturne-Setup-x64.exe — графический установщик десктопного Nocturne для Windows x64.
; Собирается GitHub Actions (windows-latest) после PyInstaller onedir-сборки:
;   pyinstaller packaging/nocturne.spec --noconfirm
;   ISCC packaging/windows/nocturne.iss
;
; ВАЖНО: установка выполняется без запроса администратора (PrivilegesRequired=lowest),
; в каталог пользователя {localappdata}\Programs\Nocturne. Пользовательские данные
; (профиль, чаты, музыка, настройки) хранятся отдельно от программы в
; %USERPROFILE%\.local\share\nocturne и обновление/удаление их не затирает.

#define AppVersion "2.15.0"
#define AppPublisher "Nocturne"

[Setup]
AppId={{B7F3A2E1-9C44-4D6B-8E2A-7C4E1A9F2027}
AppName=Nocturne
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL=https://github.com/simbiosassasin-dev/nocturne-app
AppSupportURL=https://github.com/simbiosassasin-dev/nocturne-app/issues
DefaultDirName={localappdata}\Programs\Nocturne
DefaultGroupName=Nocturne
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\installer-output
OutputBaseFilename=Nocturne-Setup-x64
SetupIconFile=..\..\assets\icon.ico
UninstallDisplayIcon={app}\Nocturne.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableWelcomePage=no

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на Рабочем столе"; GroupDescription: "Ярлыки:"; Flags: checkedonce

[Files]
Source: "..\..\dist\Nocturne\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Nocturne"; Filename: "{app}\Nocturne.exe"; IconFilename: "{app}\Nocturne.exe"
Name: "{group}\Удалить Nocturne"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Nocturne"; Filename: "{app}\Nocturne.exe"; IconFilename: "{app}\Nocturne.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Nocturne.exe"; Description: "Запустить Nocturne"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Пользовательские данные в %USERPROFILE%\.local\share\nocturne намеренно сохраняются.
Filename: "{cmd}"; Parameters: "/c echo Nocturne user data kept in %USERPROFILE%\.local\share\nocturne"; Flags: runhidden
