"""首次使用环境检测 + 自动安装引导。

检测两类东西：
1. Python 依赖（qwen_tts / torch / soundfile / pyJianYingDraft）；
2. 模型权重目录（settings.json → 默认路径 → HF 缓存快照 → 本地 models 目录）。

安装不走本进程，而是打开一个真正的命令行窗口跑 .bat：
pip（国内镜像）+ CUDA 版 torch + modelscope 从魔搭下载权重。
"""

import importlib.util
import os
import subprocess
import sys
import tempfile

import config
import providers


class EnvReport:
    def __init__(self, ok, provider, missing, model_path, message):
        self.ok = ok
        self.provider = provider
        self.missing = missing
        self.model_path = model_path
        self.message = message

    def __bool__(self):
        return self.ok


def package_available(name):
    """检测 import 名是否可用。不真正 import，避免拖慢启动。"""
    if name in sys.modules:
        return True
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def probe_environment(provider=None):
    provider = provider or providers.default_provider()

    missing = [p for p in provider.required_packages() if not package_available(p)]

    model_path = ""
    model_ok = False
    model_msg = ""
    try:
        candidate = config.resolve_model_path()
        model_ok, model_msg = provider.validate(candidate)
        if model_ok:
            model_path = candidate
    except FileNotFoundError as exc:
        model_msg = str(exc)

    parts = []
    if missing:
        parts.append("缺少 Python 依赖：" + "、".join(missing))
    if not model_ok:
        parts.append(model_msg or "没有找到可用的模型目录")

    return EnvReport(
        ok=not missing and model_ok,
        provider=provider,
        missing=missing,
        model_path=model_path,
        message="\n".join(parts),
    )


# ---------------------------------------------------------------- 安装

def _local_app_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "B-TTS_V5")


def _installer_path():
    try:
        folder = _local_app_dir()
        os.makedirs(folder, exist_ok=True)
        return os.path.join(folder, "install_env.bat")
    except OSError:
        return os.path.join(tempfile.gettempdir(), "btts_install_env.bat")


def _console_python():
    """安装依赖要用的解释器。

    便携包由 launcher 通过 B_TTS_PYTHON 指定 runtime 里的 python.exe；
    普通源码运行时退回当前解释器（pythonw 则换成同目录的 python.exe）。
    """
    override = os.environ.get("B_TTS_PYTHON")
    if override and os.path.exists(override):
        return override

    exe = sys.executable
    if getattr(sys, "frozen", False):
        # 冻结成 exe 后 sys.executable 不是解释器，装不了包
        return exe
    if exe.lower().endswith("pythonw.exe"):
        candidate = exe[:-len("pythonw.exe")] + "python.exe"
        if os.path.exists(candidate):
            return candidate
    return exe


def requirements_path():
    return os.path.join(config.APP_DIR, "requirements-lock.txt")


def build_install_script(provider=None, target_dir=None, model_id=None, include=("deps", "model")):
    provider = provider or providers.default_provider()
    target_dir = target_dir or provider.suggested_dir(model_id)

    entry = None
    if hasattr(provider, "catalog_entry"):
        entry = provider.catalog_entry(model_id) if model_id else None
    model_label = entry.label if entry else provider.label

    lines = [
        "@echo off",
        "chcp 65001 >nul",
        f"title B-TTS V5 Setup - {model_label}",
        "echo ============================================",
        f"echo  B-TTS V5 - {model_label} setup",
        "echo ============================================",
        "echo.",
    ]
    py = _console_python()

    # pip 的缓存和临时目录默认在 C 盘用户目录，装 torch 时可能临时占几个 GB。
    # 改成跟着运行时目录走，这样装到 D 盘时不会把 C 盘撑爆。
    py_home = os.path.dirname(os.path.abspath(py))
    if os.path.basename(py_home).lower() == "scripts":
        py_home = os.path.dirname(py_home)
    lines += [
        f'set "BTS_HOME={py_home}"',
        'if not exist "%BTS_HOME%\\tmp" mkdir "%BTS_HOME%\\tmp"',
        'if not exist "%BTS_HOME%\\pip_cache" mkdir "%BTS_HOME%\\pip_cache"',
        'set "TMP=%BTS_HOME%\\tmp"',
        'set "TEMP=%BTS_HOME%\\tmp"',
        'set "PIP_CACHE_DIR=%BTS_HOME%\\pip_cache"',
        "echo.",
    ]

    if "deps" in include:
        lines.extend(provider.pip_lines(py, requirements_path()))
    if "model" in include:
        lines.extend(provider.download_lines(py, target_dir, model_id))
    lines.extend([
        "echo.",
        "echo All steps finished.",
        "echo Go back to B-TTS V5, click Refresh in the model bar, then restart.",
        "echo.",
        "pause",
    ])
    return target_dir, "\r\n".join(lines)


def open_installer(provider=None, target_dir=None, model_id=None, include=("deps", "model")):
    """写好 .bat 并打开一个命令行窗口执行。返回 (脚本路径, 模型目录)。"""
    target_dir, script = build_install_script(provider, target_dir, model_id, include)
    bat_path = _installer_path()
    with open(bat_path, "w", encoding="utf-8", newline="") as f:
        f.write(script)
    subprocess.Popen(f'cmd /c start "" cmd /k "{bat_path}"', shell=True)
    return bat_path, target_dir


# ---------------------------------------------------------------- 启动门

def describe(report):
    text = (
        f"检测到这台电脑还缺少运行 {report.provider.label} 的环境：\n\n"
        f"{report.message}\n\n"
        "是否现在自动安装？\n"
        "会打开一个命令行窗口，从国内镜像安装依赖、\n"
        "并从魔搭社区（ModelScope）下载模型权重。\n"
        "安装期间可以继续编辑台词，但不能生成音频。"
    )
    return text


def ensure_environment(root):
    """启动时调用。返回 'ok' / 'installing' / 'later' / 'exit'。"""
    report = probe_environment()
    if report.ok:
        return "ok"

    from tkinter import messagebox

    if not messagebox.askyesno("首次使用", describe(report), parent=root):
        if messagebox.askyesno(
            "继续",
            "暂不安装，先进入界面编辑台词吗？\n（生成音频会被禁用，装好后重启即可）",
            parent=root,
        ):
            return "later"
        return "exit"

    try:
        _, target_dir = open_installer(report.provider)
    except OSError as exc:
        messagebox.showerror("无法启动安装", f"{exc}", parent=root)
        return "later"

    messagebox.showinfo(
        "安装已开始",
        f"命令行窗口已打开，正在安装。\n\n模型会下载到：\n{target_dir}\n\n"
        "装完后请点【刷新】并重启本程序。",
        parent=root,
    )
    return "installing"
