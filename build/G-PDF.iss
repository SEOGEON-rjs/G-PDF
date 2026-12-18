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
; 실행 중인 G-PDF 는 아래 [Code] 에서 직접 끈다
; (창 없는 작업 프로세스가 남아 있으면 Windows 의 '자동으로 닫기'가 실패하기 때문)
CloseApplications=no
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
; PDF 파일 아이콘 (프로그램 아이콘과 구분되게 문서 모양)
Source: "..\assets\G-PDF_doc.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\G-PDF"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\G-PDF"; Filename: "{app}\{#AppExe}"

[Registry]
; 바탕화면 아이콘과 아래 '연결 프로그램' 등록은 항상 함
; '연결 프로그램'·'기본 앱' 목록에 나타나도록 등록 (기본 프로그램을 강제로 바꾸지는 않음)
Root: HKA; Subkey: "Software\Classes\G-PDF.Document"; ValueType: string; ValueName: ""; ValueData: "PDF 문서 (G-PDF)"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\G-PDF.Document\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\G-PDF_doc.ico"
Root: HKA; Subkey: "Software\Classes\G-PDF.Document\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "G-PDF.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".pdf"; ValueData: ""; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\G-PDF\Capabilities"; ValueType: string; ValueName: "ApplicationName"; ValueData: "G-PDF"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\G-PDF\Capabilities"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "PDF 뷰어·편집기"
Root: HKA; Subkey: "Software\G-PDF\Capabilities\FileAssociations"; ValueType: string; ValueName: ".pdf"; ValueData: "G-PDF.Document"
Root: HKA; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "G-PDF"; ValueData: "Software\G-PDF\Capabilities"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,G-PDF}"; Flags: nowait postinstall skipifsilent

[Code]
function GPdfRunning(): Boolean;
var
  rc: Integer;
begin
  { tasklist 결과에 G-PDF.exe 가 있으면 find 가 0 을 돌려줌 }
  Result := Exec(ExpandConstant('{cmd}'),
    '/C tasklist /FI "IMAGENAME eq {#AppExe}" /NH | find /I "{#AppExe}" >nul',
    '', SW_HIDE, ewWaitUntilTerminated, rc) and (rc = 0);
end;

{ 실행 중인 G-PDF(작업 프로세스 포함)를 모두 끈다. 다 꺼지면 True }
function KillGPdf(): Boolean;
var
  rc, i: Integer;
begin
  for i := 1 to 3 do
  begin
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM {#AppExe}', '',
      SW_HIDE, ewWaitUntilTerminated, rc);
    Sleep(800);
    if not GPdfRunning() then
    begin
      Result := True;
      exit;
    end;
  end;
  Result := not GPdfRunning();
end;

{ 실행 중이면 물어본 뒤 끈다. 계속하면 True }
function CloseGPdf(Silent: Boolean): Boolean;
begin
  Result := True;
  if not GPdfRunning() then
    exit;
  if not Silent then
    if MsgBox('G-PDF 가 실행 중입니다.' + #13#10 +
              '계속하면 G-PDF 를 끄고 진행합니다. 저장하지 않은 내용은 사라집니다.' + #13#10#13#10 +
              '계속할까요?', mbConfirmation, MB_YESNO) <> IDYES then
    begin
      Result := False;
      exit;
    end;
  if not KillGPdf() then
  begin
    if not Silent then
      MsgBox('G-PDF 를 끄지 못했습니다. 작업 관리자에서 G-PDF 를 끈 뒤 다시 실행해 주세요.',
             mbError, MB_OK);
    Result := False;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not CloseGPdf(WizardSilent()) then
    Result := 'G-PDF 가 실행 중이어서 설치를 멈췄습니다. G-PDF 를 끈 뒤 다시 실행해 주세요.';
end;

function InitializeUninstall(): Boolean;
begin
  Result := CloseGPdf(UninstallSilent());
end;
