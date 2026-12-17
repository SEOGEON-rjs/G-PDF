; G-PDF 설치 스크립트 (Inno Setup 6.3 이상)
; build\build.py 가 /DAppVersion=... /DSourceUrl=... 를 넘겨 줌
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef SourceUrl
  #define SourceUrl "https://github.com/SEOGEON-rjs/"
#endif
#define AppName "G-PDF"
#define AppExe "G-PDF.exe"

[Setup]
AppId={{8F6A3C1E-5B7D-4E2A-9C41-7D2E9B0A6F13}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=서건 (SEOGEON)
AppPublisherURL={#SourceUrl}
AppSupportURL={#SourceUrl}
DefaultDirName={autopf}\G-PDF
DefaultGroupName=G-PDF
DisableProgramGroupPage=yes
; 묻지 않고 권장 설정으로 설치: 관리자 권한 없이 내 계정에 설치 (회사 PC 고려)
; 설치 방식·폴더·추가 작업·준비 화면은 건너뜀 (개인정보 안내 → 설치 → 완료)
PrivilegesRequired=lowest
DisableDirPage=yes
DisableReadyPage=yes
OutputDir=..\dist
OutputBaseFilename=G-PDF_Setup_{#AppVersion}
SetupIconFile=..\assets\G-PDF.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName} {#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=yes
CloseApplications=yes
VersionInfoVersion={#AppVersion}

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"; LicenseFile: "privacy_ko.txt"

[Messages]
korean.WizardLicense=개인정보 처리 안내
korean.LicenseLabel=설치하기 전에 다음 내용을 읽어 주세요.
korean.LicenseLabel3=G-PDF 가 보내는 정보와 이용 목적입니다. 설치한 뒤 [파일] 메뉴에서 보내기를 끌 수 있습니다.

[Files]
Source: "..\dist\main.dist\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\G-PDF"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\G-PDF"; Filename: "{app}\{#AppExe}"

[Registry]
; 바탕화면 아이콘과 아래 '연결 프로그램' 등록은 항상 함
; '연결 프로그램'·'기본 앱' 목록에 나타나도록 등록 (기본 프로그램을 강제로 바꾸지는 않음)
Root: HKA; Subkey: "Software\Classes\G-PDF.Document"; ValueType: string; ValueName: ""; ValueData: "PDF 문서 (G-PDF)"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\G-PDF.Document\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExe},0"
Root: HKA; Subkey: "Software\Classes\G-PDF.Document\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "G-PDF.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".pdf"; ValueData: ""; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\G-PDF\Capabilities"; ValueType: string; ValueName: "ApplicationName"; ValueData: "G-PDF"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\G-PDF\Capabilities"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "PDF 뷰어·편집기"
Root: HKA; Subkey: "Software\G-PDF\Capabilities\FileAssociations"; ValueType: string; ValueName: ".pdf"; ValueData: "G-PDF.Document"
Root: HKA; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "G-PDF"; ValueData: "Software\G-PDF\Capabilities"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,G-PDF}"; Flags: nowait postinstall skipifsilent
