"""生成 B-TTS V5 便携包目录。

产物结构：
    <out>/
      app/                业务代码（源文件）
      runtime/            完整 CPython（含 tkinter）+ pip
      models/             模型权重（可选，首次运行再下）
      launcher.py         启动器
      启动 B-TTS V5.bat    双击入口（也可以用 --exe 生成 exe）

用法：
    python build_portable.py --out dist/B-TTS_V5
    python build_portable.py --out dist/B-TTS_V5 --install-deps   # 顺便把依赖装进 runtime（很慢）
    python build_portable.py --out dist/B-TTS_V5 --exe            # 用 PyInstaller 生成启动器 exe
"""

import argparse
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))

APP_FILES = (
    "main.py",
    "ui.py",
    "core.py",
    "config.py",
    "settings.py",
    "envcheck.py",
    "requirements-lock.txt",
)
APP_DIRS = ("providers",)

VC_REDIST_NAME = "vc_redist.x64.exe"

SKIP_NAMES = {"__pycache__", "site-packages", "Doc", "include", "test", "idlelib", "turtledemo"}


def base_python_dir():
    """带 tkinter 的完整 CPython 安装目录（可用 B_TTS_BASE_PYTHON 指定）。"""
    candidates = [os.environ.get("B_TTS_BASE_PYTHON", ""), sys.base_prefix]
    for path in candidates:
        if path and os.path.isfile(os.path.join(path, "python.exe")):
            return path
    raise SystemExit("找不到完整的 Python 安装目录（需要在带 tkinter 的 CPython 上运行本脚本）")


def _ignore_runtime(_dir, names):
    return {name for name in names if name in SKIP_NAMES or name.endswith(".pyc")}


def _run(args, **kwargs):
    print("  $", " ".join(str(a) for a in args))
    return subprocess.run(args, check=True, **kwargs)


def copy_app(out_dir):
    app = os.path.join(out_dir, "app")
    os.makedirs(app, exist_ok=True)
    for name in APP_FILES:
        shutil.copy2(os.path.join(ROOT, name), os.path.join(app, name))
    for name in APP_DIRS:
        target = os.path.join(app, name)
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(
            os.path.join(ROOT, name), target,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    print(f"  代码 -> {app}")

    # 启动器放在便携包根目录（bat/exe 直接调它）
    shutil.copy2(os.path.join(ROOT, "launcher.py"), os.path.join(out_dir, "launcher.py"))
    print(f"  启动器 -> {os.path.join(out_dir, 'launcher.py')}")


def copy_extras(out_dir):
    """可选：把项目根目录的 vc_redist.x64.exe 一起打进去。"""
    src = os.path.join(ROOT, VC_REDIST_NAME)
    if os.path.exists(src):
        shutil.copy2(src, os.path.join(out_dir, VC_REDIST_NAME))
        print(f"  VC++ 运行库 -> {VC_REDIST_NAME}")
    else:
        print(f"  提示：把 {VC_REDIST_NAME} 放在项目根目录，会一起打进去（可选）")


def copy_runtime(out_dir, base):
    runtime = os.path.join(out_dir, "runtime")
    shutil.rmtree(runtime, ignore_errors=True)
    shutil.copytree(base, runtime, ignore=_ignore_runtime)
    os.makedirs(os.path.join(runtime, "Lib", "site-packages"), exist_ok=True)
    print(f"  解释器 -> {runtime}")

    py = os.path.join(runtime, "python.exe")
    _run([py, "-m", "ensurepip", "--upgrade"], stdout=subprocess.DEVNULL)
    _run([py, "-c", "import tkinter, pip; print('runtime ok', pip.__version__)"])
    return py


def write_launchers(out_dir, launcher_exe=None):
    bat = os.path.join(out_dir, "启动 B-TTS V5.bat")
    with open(bat, "w", encoding="gbk", newline="\r\n") as f:
        f.write("@echo off\r\ncd /d \"%~dp0\"\r\n")
        if launcher_exe:
            f.write(f"start \"\" \"{launcher_exe}\"\r\n")
        else:
            f.write("start \"\" \"runtime\\pythonw.exe\" launcher.py\r\n")

    debug = os.path.join(out_dir, "启动（控制台）.bat")
    with open(debug, "w", encoding="gbk", newline="\r\n") as f:
        f.write("@echo off\r\ncd /d \"%~dp0\"\r\n")
        f.write("runtime\\python.exe launcher.py\r\npause\r\n")
    print(f"  启动脚本 -> {bat}")


def build_exe(out_dir, runtime_py):
    """用 runtime 里的 PyInstaller 打一个很小的启动器 exe。"""
    _run([runtime_py, "-m", "pip", "install", "-U", "pyinstaller",
          "-i", "https://pypi.tuna.tsinghua.edu.cn/simple"])
    work = os.path.join(out_dir, "_build")
    _run([
        runtime_py, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--onefile", "--noconsole", "--name", "B-TTS-V5",
        "--distpath", out_dir, "--workpath", work, "--specpath", work,
        os.path.join(ROOT, "launcher.py"),
    ])
    shutil.rmtree(work, ignore_errors=True)
    exe = os.path.join(out_dir, "B-TTS-V5.exe")
    print(f"  启动器 -> {exe}")
    return "B-TTS-V5.exe"


def install_deps(out_dir, runtime_py):
    """把依赖装进 runtime（大约 6–8 GB，按需执行）。"""
    sys.path.insert(0, ROOT)
    os.environ["B_TTS_PYTHON"] = runtime_py
    os.environ["B_TTS_MODELS_DIR"] = os.path.join(out_dir, "models")
    os.environ["B_TTS_SETTINGS_PATH"] = os.path.join(out_dir, "settings.json")

    import envcheck
    import providers

    provider = providers.default_provider()
    _, script = envcheck.build_install_script(provider, include=("deps",))
    bat = os.path.join(out_dir, "install_deps.bat")
    with open(bat, "w", encoding="utf-8", newline="") as f:
        f.write(script)
    print(f"  依赖安装脚本 -> {bat}")
    subprocess.run(["cmd", "/c", bat], check=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=os.path.join(ROOT, "dist", "B-TTS_V5"))
    parser.add_argument("--exe", action="store_true", help="用 PyInstaller 生成启动器 exe")
    parser.add_argument("--install-deps", action="store_true", help="立刻把依赖装进 runtime")
    args = parser.parse_args()

    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.join(out_dir, "models"), exist_ok=True)

    print("[1/3] 复制业务代码")
    copy_app(out_dir)
    copy_extras(out_dir)

    print("[2/3] 复制 Python 运行时")
    runtime_py = copy_runtime(out_dir, base_python_dir())

    print("[3/3] 启动脚本")
    entry = "启动 B-TTS V5.bat"
    if args.exe:
        entry = build_exe(out_dir, runtime_py)
    write_launchers(out_dir, entry if args.exe else None)

    if args.install_deps:
        print("[附加] 安装依赖（耗时较长）")
        install_deps(out_dir, runtime_py)

    print()
    print("完成：", out_dir)
    print("双击入口：", os.path.join(out_dir, entry))
    print("提示：未勾选 --install-deps 时，首次运行会提示自动安装依赖。")


if __name__ == "__main__":
    main()
