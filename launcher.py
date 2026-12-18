"""B-TTS V5 便携版启动器。

双击后依次做：
1. 找到 runtime\\python.exe（没有就提示便携包不完整）；
2. 检查 qwen-tts / torch / soundfile / pyJianYingDraft，缺就弹窗问、开命令行装；
3. 检查模型，缺就引导从魔搭下载；
4. 用 runtime\\pythonw.exe 启动 app\\main.py。

启动器本身只用标准库 + ctypes 弹窗，避免依赖 tkinter 或业务代码。
"""

import ctypes
import os
import shutil
import subprocess
import sys

APP_TITLE = "B-TTS V5"

MB_OK = 0x0
MB_YESNO = 0x4
MB_ICONERROR = 0x10
MB_ICONQUESTION = 0x20
MB_ICONINFO = 0x40

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010

REQUIRED_PACKAGES = ("qwen_tts", "torch", "soundfile", "pyJianYingDraft")


def home_dir():
    """便携包根目录：打包后是 exe 所在目录，源码运行时是脚本所在目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def app_dir(home):
    return os.path.join(home, "app")


def log(home, text):
    try:
        with open(os.path.join(home, "launcher.log"), "a", encoding="utf-8") as f:
            f.write(str(text) + "\n")
    except OSError:
        pass


def msgbox(text, title=APP_TITLE, flags=MB_OK | MB_ICONINFO):
    try:
        return ctypes.windll.user32.MessageBoxW(None, text, title, flags)
    except Exception:
        print(text)
        return 0


def ask(text, title=APP_TITLE):
    return msgbox(text, title, MB_YESNO | MB_ICONQUESTION) == 6


def _runtime_exe(home, name):
    path = os.path.join(home, "runtime", name)
    return path if os.path.exists(path) else None


def free_gb(path):
    try:
        return shutil.disk_usage(path).free / (1024 ** 3)
    except OSError:
        return None


def has_vcruntime():
    """检测 VC++ 2015-2022 x64 运行库（PyTorch 依赖它）。"""
    try:
        import winreg
    except ImportError:
        winreg = None

    if winreg is not None:
        keys = (
            r"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64",
            r"SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\x64",
        )
        for key in keys:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as handle:
                    installed, _ = winreg.QueryValueEx(handle, "Installed")
                    if int(installed) == 1:
                        return True
            except (OSError, ValueError):
                continue

    system32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    return os.path.exists(os.path.join(system32, "vcruntime140_1.dll"))


def ensure_vcruntime(home):
    if has_vcruntime():
        return True

    installer = os.path.join(home, "vc_redist.x64.exe")
    if os.path.exists(installer):
        if ask(
            "检测到缺少 VC++ 运行库（PyTorch 需要）。\n\n"
            "便携包里带了 vc_redist.x64.exe，现在安装吗？（会弹 UAC）"
        ):
            try:
                subprocess.run([installer, "/install", "/quiet", "/norestart"], check=False)
            except OSError as exc:
                log(home, f"VC++ 安装失败：{exc}")
            return has_vcruntime()

    msgbox(
        "检测到可能缺少 VC++ 2015-2022 运行库。\n"
        "PyTorch 需要它；如果稍后启动时报 DLL 加载失败，\n"
        "请安装 vc_redist.x64.exe（微软官网可下）。",
        APP_TITLE, MB_OK | MB_ICONINFO,
    )
    return False


def python_exe(home, windowed=False):
    if windowed:
        return _runtime_exe(home, "pythonw.exe") or _runtime_exe(home, "python.exe")
    return _runtime_exe(home, "python.exe")


def prepare_env(home):
    """把便携目录信息传给 app 里的代码（settings/models/安装脚本都认这些变量）。"""
    env = os.environ.copy()
    env["B_TTS_HOME"] = home
    env["B_TTS_MODELS_DIR"] = os.path.join(home, "models")
    env["B_TTS_SETTINGS_PATH"] = os.path.join(home, "settings.json")
    env["B_TTS_GATE_DONE"] = "1"          # 启动器已经查过了，app 里不要再问一遍
    env["PYTHONUTF8"] = "1"

    py = python_exe(home)
    if py:
        env["B_TTS_PYTHON"] = py

    os.environ.update({
        "B_TTS_HOME": home,
        "B_TTS_MODELS_DIR": env["B_TTS_MODELS_DIR"],
        "B_TTS_SETTINGS_PATH": env["B_TTS_SETTINGS_PATH"],
        "B_TTS_GATE_DONE": "1",
        "PYTHONUTF8": "1",
    })
    if py:
        os.environ["B_TTS_PYTHON"] = py
    return env


def check_packages(py, app, names=REQUIRED_PACKAGES):
    """在 runtime 里试 import，返回 (ok, 错误信息)。"""
    code = "import " + ", ".join(names)
    try:
        result = subprocess.run(
            [py, "-c", code],
            cwd=app,
            capture_output=True,
            text=True,
            timeout=600,
            creationflags=CREATE_NO_WINDOW,
        )
        if result.returncode == 0:
            return True, ""
        return False, (result.stderr or "").strip()[-800:]
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _import_app(app):
    if app not in sys.path:
        sys.path.insert(0, app)


def _run_bat(path):
    """开一个可见的命令行窗口执行 bat，等它结束。"""
    proc = subprocess.Popen(["cmd", "/c", path], creationflags=CREATE_NEW_CONSOLE)
    return proc.wait()


def _write_bat(path, content):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    return path


def install_deps(home, app):
    ensure_vcruntime(home)

    free = free_gb(home)
    if free is not None and free < 12:
        if not ask(
            f"磁盘剩余约 {free:.1f} GB，安装依赖建议至少 12 GB。\n\n"
            "空间不够可能装到一半失败。仍要继续吗？"
        ):
            return False

    _import_app(app)
    import envcheck
    import providers

    provider = providers.default_provider()
    _, script = envcheck.build_install_script(provider, include=("deps",))
    bat = _write_bat(os.path.join(home, "install_deps.bat"), script)
    log(home, f"安装依赖：{bat}")
    return _run_bat(bat)


def ensure_model(home, app):
    """依赖齐全后，检查模型；缺了就问一句再下。"""
    _import_app(app)
    import envcheck

    report = envcheck.probe_environment()
    if report.ok:
        return True
    if report.missing:
        return False
    if not ask(
        "还没有下载模型（首次约 3.9 GB）。\n\n"
        "是否现在从魔搭社区（ModelScope）下载？\n"
        "下载期间命令行窗口会显示进度。"
    ):
        return False

    free = free_gb(home)
    if free is not None and free < 6:
        if not ask(f"磁盘剩余约 {free:.1f} GB，下载模型建议至少 6 GB。\n\n仍要继续吗？"):
            return False

    provider = report.provider
    _, script = envcheck.build_install_script(provider, include=("model",))
    bat = _write_bat(os.path.join(home, "download_model.bat"), script)
    log(home, f"下载模型：{bat}")
    _run_bat(bat)

    report = envcheck.probe_environment()
    if not report.ok:
        msgbox(
            "模型下载后仍然不可用：\n\n" + report.message +
            "\n\n可以稍后在程序里的【TTS 模型】一栏重新下载。",
            APP_TITLE, MB_OK | MB_ICONERROR,
        )
        return False
    return True


def launch(home, env):
    py = python_exe(home, windowed=True)
    app = app_dir(home)
    main_py = os.path.join(app, "main.py")
    log(home, f"启动：{py} {main_py}")
    subprocess.Popen([py, main_py], cwd=app, env=env)


def main():
    home = home_dir()
    app = app_dir(home)
    env = prepare_env(home)

    if not os.path.isdir(app):
        msgbox(f"便携包不完整：缺少 app 目录。\n\n{app}", APP_TITLE, MB_OK | MB_ICONERROR)
        return 2

    py = python_exe(home)
    if not py:
        msgbox(
            "便携包不完整：找不到 runtime\\python.exe。\n\n"
            "请重新解压完整压缩包，或重新运行安装程序。",
            APP_TITLE, MB_OK | MB_ICONERROR,
        )
        return 2

    for _ in range(3):
        ok, detail = check_packages(py, app)
        if ok:
            break
        log(home, f"缺依赖：{detail}")
        if not ask(
            "当前缺少运行环境（首次使用需要安装）。\n\n"
            "将打开命令行，从国内镜像安装 PyTorch、qwen-tts 等依赖，\n"
            "大约需要 6–8 GB，视网速可能要 10–30 分钟。\n\n"
            "现在开始安装吗？"
        ):
            msgbox("已取消。程序可以打开，但暂时无法生成音频。", APP_TITLE)
            break
        install_deps(home, app)
    else:
        ok, detail = check_packages(py, app)
        if not ok:
            msgbox(
                "依赖仍然没有装好。\n\n最后一次错误：\n" + detail +
                "\n\n可以手动运行：" + os.path.join(home, "install_deps.bat"),
                APP_TITLE, MB_OK | MB_ICONERROR,
            )
            return 3

    ensure_model(home, app)
    launch(home, env)
    return 0


if __name__ == "__main__":
    sys.exit(main())
