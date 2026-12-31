; Han记牌器 Windows 安装向导脚本（Inno Setup 6）
; 由 scripts/build_release.py 调用 ISCC.exe 传入以下预处理器宏：
;   AppVersion     - 如 0.5.2
;   AppVersionTag  - 如 v0.5.2
;   FlavorLabel    - 如 CPU 或 CPU-GPU
;   SourceDir      - 已过滤的干净构建暂存目录（含 HanCardTracker.exe 与 _internal）
;   OutputDir      - 安装包输出目录
;   OutputBaseName - 不含 .exe 的安装包文件名

#ifndef AppVersion
  #define AppVersion "0.5.2"
#endif
#ifndef AppVersionTag
  #define AppVersionTag "v0.5.2"
#endif
#ifndef FlavorLabel
  #define FlavorLabel "CPU"
#endif
#ifndef SourceDir
  #error "SourceDir must be defined via /DSourceDir=..."
#endif
#ifndef OutputDir
  #error "OutputDir must be defined via /DOutputDir=..."
#endif
#ifndef OutputBaseName
  #define OutputBaseName "HanCardTracker-" + AppVersionTag + "-Windows-" + FlavorLabel + "-Setup"
#endif

#define AppName "Han记牌器"
#define AppExeName "HanCardTracker.exe"
#define AppPublisher "Han记牌器"
#define AppURL "https://github.com/hey-three/han-card-tracker"

[Setup]
; 固定 AppId：确保后续新版本覆盖升级时识别为同一应用并记住上次安装路径
AppId={{8D6E4A21-7C1B-4F3B-9E6A-2A94B6C1D0E3}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersionTag} ({#FlavorLabel})
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}/releases
; 默认安装到当前用户可写目录，避免 Program Files 无写权限导致配置保存、日志与 ONNX 导出失败
DefaultDirName={localappdata}\Programs\HanCardTracker
DefaultGroupName={#AppName}
AllowNoIcons=yes
DisableProgramGroupPage=yes
DisableDirPage=no
DirExistsWarning=auto
LicenseFile=..\..\LICENSE
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBaseName}
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName} ({#FlavorLabel})
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"
Name: "{autoprograms}\{#AppName}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 卸载时清理程序运行自动产生的模型导出缓存与临时目录
Type: filesandordirs; Name: "{app}\Ultralytics"
Type: files; Name: "{app}\_internal\yolo\weights\*\*.onnx"
Type: files; Name: "{app}\_internal\yolo\weights\*\*.engine"
Type: files; Name: "{app}\_internal\yolo\weights\*\*.meta.json"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if DirExists(ExpandConstant('{app}\config')) or DirExists(ExpandConstant('{app}\logs')) or DirExists(ExpandConstant('{app}\diagnostics')) then
    begin
      if not UninstallSilent then
      begin
        if MsgBox(CustomMessage('RemoveUserDataPrompt'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        begin
          DelTree(ExpandConstant('{app}\config'), True, True, True);
          DelTree(ExpandConstant('{app}\logs'), True, True, True);
          DelTree(ExpandConstant('{app}\diagnostics'), True, True, True);
          RemoveDir(ExpandConstant('{app}'));
        end;
      end;
    end;
  end;
end;
