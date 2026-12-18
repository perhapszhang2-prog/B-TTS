import os
import glob
import json

import settings

# 离线模式：必须在导入 transformers / huggingface_hub 之前设置
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

APP_DIR = os.path.dirname(os.path.abspath(__file__))

JIANYING_DRAFT_PATH = os.path.join(os.path.expanduser("~"), "JianyingPro Drafts")

# 可选：手动指定 Qwen3-TTS 模型目录。
# 留空时自动扫描 HF 缓存（~/.cache/huggingface/hub/models--*Qwen3-TTS*）和 models 目录。
MODEL_RAW_PATH = os.environ.get("B_TTS_MODEL_PATH", "")


def _hf_hub_dir():
    return os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub")


def _snapshots_dir():
    """由 MODEL_RAW_PATH 反推 .../snapshots 目录；未指定时返回空。"""
    if not MODEL_RAW_PATH:
        return ""
    return os.path.join(os.path.dirname(os.path.dirname(MODEL_RAW_PATH)), "snapshots")


def hf_snapshot_dirs():
    """HF 缓存里 Qwen3-TTS 的所有快照目录（新到旧）。"""
    roots = []
    if MODEL_RAW_PATH:
        roots.append(_snapshots_dir())
    hub = _hf_hub_dir()
    try:
        for model_dir in glob.glob(os.path.join(hub, "models--*Qwen3-TTS*")):
            roots.append(os.path.join(model_dir, "snapshots"))
    except OSError:
        pass

    dirs = []
    for root in roots:
        if not root:
            continue
        try:
            dirs.extend(p for p in glob.glob(os.path.join(root, "*")) if os.path.isdir(p))
        except OSError:
            pass
    dirs.sort(key=os.path.getmtime, reverse=True)
    return dirs


def models_root():
    """便携/安装形态下的模型目录。"""
    override = os.environ.get("B_TTS_MODELS_DIR")
    if override:
        return os.path.abspath(override)
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "B-TTS_V5", "models")


def local_model_dirs():
    """models_root() 下已经下载好的模型目录。"""
    root = models_root()
    try:
        return sorted(
            p for p in glob.glob(os.path.join(root, "*")) if os.path.isdir(p)
        )
    except OSError:
        return []


def is_model_dir(path):
    """一个目录是否像模型目录：有 config.json，并且有权重文件。"""
    if not path or not os.path.isdir(path):
        return False
    if not os.path.isfile(os.path.join(path, "config.json")):
        return False
    return bool(
        glob.glob(os.path.join(path, "*.safetensors"))
        or glob.glob(os.path.join(path, "*.bin"))
    )


def resolve_model_path():
    """返回当前生效的模型目录。

    优先级：settings.json 里用户选的 → 便携目录 models\\ → MODEL_RAW_PATH →
    HF 缓存里最新的快照。都没有时抛出带指引的异常。
    """
    chosen = (settings.get("model_path") or "").strip()
    if chosen and is_model_dir(chosen):
        return chosen

    for path in local_model_dirs():
        if is_model_dir(path):
            return path

    if is_model_dir(MODEL_RAW_PATH):
        return MODEL_RAW_PATH

    for path in hf_snapshot_dirs():
        if is_model_dir(path):
            return path

    raise FileNotFoundError(
        "还没有可用的 Qwen3-TTS 模型。\n"
        f"已尝试：\n  1) 设置里的模型路径：{chosen or '（未设置）'}\n"
        f"  2) {models_root()}\\*\n"
        f"  3) 环境变量 B_TTS_MODEL_PATH：{MODEL_RAW_PATH or '（未设置）'}\n"
        f"  4) HF 缓存：{_hf_hub_dir()}\\models--*Qwen3-TTS*\\snapshots\\*\n\n"
        "请在主界面【TTS 模型】一栏点击下载，或手动指定模型文件夹。"
    )


# ---------------------------------------------------------------- 剪映草稿目录

def _jianying_user_data():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "JianyingPro", "User Data")


def _read_global_draft_path():
    """剪映自己的配置里记着当前草稿目录：Config\\globalSetting。"""
    path = os.path.join(_jianying_user_data(), "Config", "globalSetting")
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if line.startswith("currentCustomDraftPath="):
                    value = line.split("=", 1)[1].strip()
                    bs = chr(92)
                    value = value.replace(bs * 2, bs).replace("/", os.sep)
                    return value
    except OSError:
        pass
    return ""


def _draft_root_from_mappings():
    """读最近草稿的映射文件，取它们的父目录作为草稿根目录。"""
    path = os.path.join(
        _jianying_user_data(), "Config", "LocalDraftFolder", "draft_folder_mappings.json"
    )
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return ""

    counts = {}
    for item in data.get("mappings", []) if isinstance(data, dict) else []:
        raw = str(item.get("draftPath") or "").replace("/", os.sep).strip()
        if not raw:
            continue
        parent = os.path.normpath(os.path.dirname(raw))
        if parent and os.path.isdir(parent):
            counts[parent] = counts.get(parent, 0) + 1
    if not counts:
        return ""
    return max(counts, key=counts.get)


def _default_draft_dirs():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    home = os.path.expanduser("~")
    dirs = [
        os.path.join(base, "JianyingPro", "User Data", "Projects", "com.lveditor.draft"),
        JIANYING_DRAFT_PATH,
        os.path.join(home, "JianyingPro Drafts"),
    ]
    # 常见做法是把草稿放到某个盘的根目录下，顺手扫一下 C~J 盘
    for letter in "CDEFGHIJ":
        candidate = os.path.join(f"{letter}:\\", "JianyingPro Drafts")
        if candidate not in dirs:
            dirs.append(candidate)
    return dirs


def validate_draft_dir(path):
    """校验一个目录能不能当剪映草稿根目录，返回 (ok, 原因)。"""
    if not path:
        return False, "没有选择目录"
    if not os.path.isdir(path):
        return False, f"目录不存在：{path}"
    if os.path.exists(os.path.join(path, "draft_content.json")):
        return False, "你选到的是某一个草稿的里面，请选它们的上一层根目录"
    try:
        probe = os.path.join(path, ".btts_write_test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("x")
        os.remove(probe)
    except OSError:
        return False, "这个目录没有写入权限，换一个本地目录试试"
    return True, ""


def detect_jianying_draft_dir():
    """自动找剪映草稿根目录，找不到返回空字符串。

    优先级：环境变量（便携/测试）→ 用户设置 → 剪映自己的配置 →
    最近草稿映射 → 常见默认目录。
    """
    override = os.environ.get("B_TTS_DRAFT_DIR")
    if override and os.path.isdir(override):
        return os.path.abspath(override)

    chosen = (settings.get("jianying_draft_path") or "").strip()
    if chosen and os.path.isdir(chosen):
        return os.path.abspath(chosen)

    for getter in (_read_global_draft_path, _draft_root_from_mappings):
        try:
            found = getter()
        except Exception:
            found = ""
        if found and os.path.isdir(found):
            return os.path.abspath(found)

    for path in _default_draft_dirs():
        if path and os.path.isdir(path):
            return os.path.abspath(path)
    return ""


# 全局模型缓存（跨窗口/跨线程共用，加载时由 core 内部加锁）
global_tts_model = None
