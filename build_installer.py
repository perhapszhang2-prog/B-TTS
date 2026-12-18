r"""把便携目录打成 Inno Setup 安装包（单文件 exe）。

用法：
    python build_installer.py --source dist\B-TTS_V5 --out dist \
        --version 5.1.0 --publisher FlyBird \
        --icon assets\app.ico

产物：<out>\B-TTS_V5_<version>_Setup.exe
"""

import argparse
import os
import shutil
import subprocess
import sys
from string import Template

ROOT = os.path.dirname(os.path.abspath(__file__))

APP_ID = "{{8F3C2B7A-5E1D-4C9A-9E2B-6B7F1A4D2C10}"
DEFAULT_ICON = os.path.join(ROOT, "assets", "app.ico")
ICON_NAME = "B-TTS.ico"

ISS_TEMPLATE = Template("""\
; 由 build_installer.py 生成，请勿手改
[Setup]
AppId=$app_id
AppName=B-TTS V5
AppVersion=$version
AppVerName=B-TTS V$version
AppPublisher=$publisher
DefaultDirName={localappdata}\\B-TTS_V5
DefaultGroupName=B-TTS V5
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=$out_dir
OutputBaseFilename=B-TTS_V5_${version}_Setup
SetupIconFile=$icon
UninstallDisplayIcon={app}\\$icon_name
UninstallDisplayName=B-TTS V5
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
VersionInfoVersion=$version.0
VersionInfoCompany=$publisher
VersionInfoProductName=B-TTS V5
VersionInfoDescription=B-TTS V5 安装程序
ShowLanguageDialog=no

[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Languages\\ChineseSimplified.isl"

[Messages]
SelectDirLabel3=Setup 会把 [name] 安装到下面的文件夹。%n%n建议选择空间充足的盘（例如 D:\\B-TTS_V5）——运行环境、模型和缓存都会放在这个目录下。

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: checkedonce

[Files]
; runtime 标 uninsneveruninstall：卸载时先不删，交给 [Code] 里按用户选择删除
Source: "$source\\runtime\\*"; DestDir: "{app}\\runtime"; Flags: recursesubdirs createallsubdirs ignoreversion uninsneveruninstall
Source: "$source\\*"; DestDir: "{app}"; Excludes: "runtime\\*"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\\B-TTS V5"; Filename: "{app}\\runtime\\pythonw.exe"; Parameters: "launcher.py"; WorkingDir: "{app}"; IconFilename: "{app}\\$icon_name"
Name: "{autodesktop}\\B-TTS V5"; Filename: "{app}\\runtime\\pythonw.exe"; Parameters: "launcher.py"; WorkingDir: "{app}"; IconFilename: "{app}\\$icon_name"; Tasks: desktopicon

[Run]
Filename: "{app}\\runtime\\pythonw.exe"; Parameters: "launcher.py"; WorkingDir: "{app}"; Description: "启动 B-TTS V5"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Answer: Integer;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    { 静默卸载不弹窗，也不删用户数据 }
    if UninstallSilent then
      Exit;

    Answer := MsgBox(
      '是否删除模型文件（约 4 GB）？' + #13#10 + #13#10 +
      '选择“否”会保留模型，以后重装不用重新下载。',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2);
    if Answer = IDYES then
      DelTree(ExpandConstant('{app}\\models'), True, True, True);

    Answer := MsgBox(
      '是否删除运行环境（约 6-8 GB，含已安装依赖）？' + #13#10 + #13#10 +
      '选择“否”会保留运行环境，重装时不用重新下载依赖。',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2);
    if Answer = IDYES then
      DelTree(ExpandConstant('{app}\\runtime'), True, True, True);
  end;
end;
""")


def find_iscc(explicit=""):
    candidates = [
        explicit,
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 7", "ISCC.exe"),
        r"C:\Program Files\Inno Setup 7\ISCC.exe",
        r"C:\Program Files (x86)\Inno Setup 7\ISCC.exe",
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    raise SystemExit("找不到 ISCC.exe，请先安装 Inno Setup，或用 --iscc 指定路径")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="build_portable.py 产出的便携目录")
    parser.add_argument("--out", default=os.path.join(ROOT, "dist"))
    parser.add_argument("--version", default="5.1.0")
    parser.add_argument("--publisher", default="FlyBird")
    parser.add_argument("--icon", default=DEFAULT_ICON)
    parser.add_argument("--iscc", default="")
    args = parser.parse_args()

    source = os.path.abspath(args.source)
    out_dir = os.path.abspath(args.out)
    if not os.path.isdir(source):
        raise SystemExit(f"便携目录不存在：{source}")
    if not os.path.isfile(os.path.join(source, "runtime", "python.exe")):
        raise SystemExit("便携目录里没有 runtime\\python.exe，先运行 build_portable.py")
    if not os.path.isfile(args.icon):
        raise SystemExit(f"图标不存在：{args.icon}")

    os.makedirs(out_dir, exist_ok=True)
    shutil.copy2(args.icon, os.path.join(source, ICON_NAME))

    script = ISS_TEMPLATE.substitute(
        app_id=APP_ID,
        version=args.version,
        publisher=args.publisher,
        out_dir=out_dir,
        source=source,
        icon=os.path.join(source, ICON_NAME),
        icon_name=ICON_NAME,
    )
    iss_path = os.path.join(out_dir, "btts_v5.iss")
    with open(iss_path, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(script)

    iscc = find_iscc(args.iscc)
    print("ISCC:", iscc)
    print("编译:", iss_path)
    result = subprocess.run([iscc, "/Qp", iss_path])
    if result.returncode != 0:
        raise SystemExit(f"ISCC 编译失败，返回码 {result.returncode}")

    setup = os.path.join(out_dir, f"B-TTS_V5_{args.version}_Setup.exe")
    if not os.path.isfile(setup):
        raise SystemExit("没有找到生成的安装包")
    print("完成:", setup, f"{os.path.getsize(setup) / 1024 / 1024:.1f} MB")


if __name__ == "__main__":
    sys.exit(main())
