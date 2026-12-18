"""用户设置：TTS 引擎与模型路径等。

存放位置：程序目录下的 settings.json（可用环境变量 B_TTS_SETTINGS_PATH 覆盖）。
不缓存，读文件很快，换来的是“改完立刻生效”。
"""

import json
import os

_DEFAULTS = {
    "provider": "qwen3-tts",
    "model_path": "",
    "jianying_draft_path": "",
    "prompted_install": False,
}


def settings_path():
    override = os.environ.get("B_TTS_SETTINGS_PATH")
    if override:
        return os.path.abspath(override)
    home = os.environ.get("B_TTS_HOME")
    if home:
        return os.path.join(os.path.abspath(home), "settings.json")
    app_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(app_dir, "settings.json")


def load():
    data = dict(_DEFAULTS)
    try:
        with open(settings_path(), "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for key in _DEFAULTS:
                if key in raw:
                    data[key] = raw[key]
    except (OSError, json.JSONDecodeError):
        pass
    return data


def get(key, default=None):
    return load().get(key, default)


def set_value(key, value):
    data = load()
    if data.get(key) == value:
        return
    data[key] = value
    _write(data)


def _write(data):
    path = settings_path()
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
