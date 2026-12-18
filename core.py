"""B-TTS V5 核心层：模型加载、单句生成、剪映草稿构建。

设计要点：
- 模型按“目录”缓存引擎，切换模型目录即切换引擎；
- 引擎由 providers/ 提供，core 只依赖统一接口；
- 音频先写临时文件，成功后 os.replace 原子改名，绝不留下半截 wav；
- record.json 一律通过 write_json 原子写入；
- qwen_tts / pyJianYingDraft 延迟导入，保证没有依赖时界面也能启动并给出提示。
"""

import os
import re
import json
import datetime
import threading

import config
import providers

_ENGINE_LOCK = threading.Lock()
_ENGINES = {}

# 文件名里不允许出现的字符（Windows）
_BAD_FILENAME_CHARS = r'[\\/:*?"<>|]'
_BAD_CHARS_ANY = r'[\\/:*?"<>|\s]'

# 草稿时间轴参数（微秒）
_SENTENCE_GAP_US = 50_000   # 两句之间留 0.05s
_TAIL_TRIM_US = 10_000      # 每句结尾收掉 0.01s
_MIN_DUR_US = 20_000        # 单句最短 0.02s


# ---------------------------------------------------------------- 通用工具

def sort_keys(mapping):
    """安全地按“尽量数字序”排序键，非数字键排在后面，绝不抛异常。"""
    def key(k):
        s = str(k).strip()
        if s and s.lstrip("+-").isdigit():
            return (0, int(s), "")
        return (1, 0, s)
    return sorted(mapping.keys(), key=key)


def write_json(path, data):
    """原子写 JSON：先写临时文件再替换，避免中途崩溃留下坏文件。"""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def get_safe_filename(idx, role, text):
    """统一命名规范：序号_真实角色名_正文前8字.wav（角色名同样清洗）"""
    clean_role = re.sub(_BAD_FILENAME_CHARS, "", str(role or "")).strip()[:20]
    if not clean_role:
        clean_role = "未知"
    clean_text = re.sub(_BAD_CHARS_ANY, "", str(text or ""))
    prefix = clean_text[:8] or "空"
    return f"{idx}_{clean_role}_{prefix}.wav"


def check_ref_audio(path):
    """检查参考音频是否可用，返回 (ok, 原因)。"""
    if not path:
        return False, "没有选择参考音频"
    if not os.path.exists(path):
        return False, f"文件不存在：{path}"

    try:
        import soundfile as sf
        info = sf.info(path)
    except Exception as exc:
        return False, f"无法读取音频（{type(exc).__name__}: {exc}）。请先转成 wav 再选择。"

    if info.frames <= 0:
        return False, "音频内容为空"
    if info.duration < 0.5:
        return False, f"音频过短（{info.duration:.2f}s），建议 3 秒以上"
    return True, ""


# ---------------------------------------------------------------- 模型与生成

def get_engine(status_callback=None):
    """按当前模型目录取引擎：同一目录复用，不同目录各自加载。"""
    model_path = config.resolve_model_path()
    provider = providers.default_provider()

    with _ENGINE_LOCK:
        engine = _ENGINES.get(model_path)
        if engine is None:
            ok, why = provider.validate(model_path)
            if not ok:
                raise FileNotFoundError(f"模型目录不可用：{why}\n{model_path}")
            engine = provider.create_engine(model_path)
            _ENGINES[model_path] = engine

    if not engine.is_loaded():
        engine.load(status_callback)
    return engine


def load_model(status_callback=None):
    """兼容旧接口：返回底层模型对象。"""
    return get_engine(status_callback).raw_model()


def is_model_loaded():
    with _ENGINE_LOCK:
        return any(engine.is_loaded() for engine in _ENGINES.values())


def reset_engines():
    """清空引擎缓存（切换模型目录后用）。"""
    with _ENGINE_LOCK:
        _ENGINES.clear()


def generate_single_audio(ref_audio, text, out_path, status_callback=None):
    """生成单句音频。返回真实时长（秒）。

    写盘流程：out.wav.part.wav -> os.replace -> out.wav
    这样即使中途失败，原有音频也不会被破坏。
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("文本为空，无法生成")
    if not ref_audio or not os.path.exists(ref_audio):
        raise FileNotFoundError(f"参考音频不存在：{ref_audio}")

    engine = get_engine(status_callback)
    out_path = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    import soundfile as sf

    tmp_path = out_path + ".part.wav"
    try:
        engine.synthesize(ref_audio, text, tmp_path)
        duration = float(sf.info(tmp_path).duration)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise

    os.replace(tmp_path, out_path)
    return duration


# ---------------------------------------------------------------- 剪映草稿

def _unique_dir(base_dir, name):
    """在 base_dir 下取一个不冲突的目录名。"""
    path = os.path.join(base_dir, name)
    n = 2
    while os.path.exists(path):
        path = os.path.join(base_dir, f"{name}_{n}")
        n += 1
    return path


def _summary(skipped):
    lines = [f"  第 {idx} 句：{why}" for idx, why in skipped[:8]]
    if len(skipped) > 8:
        lines.append(f"  ……还有 {len(skipped) - 8} 句")
    return "\n".join(lines)


def make_jianying_draft(project_dir, done_callback=None, draft_dir=None):
    """根据 record.json 生成剪映草稿。done_callback(成功?, 说明) 会在调用线程里执行。"""
    def finish(ok, msg):
        if done_callback:
            try:
                done_callback(ok, msg)
            except Exception:
                pass

    try:
        project_dir = os.path.abspath(project_dir)
        record_path = os.path.join(project_dir, "record.json")
        if not os.path.exists(record_path):
            return finish(False, "找不到 record.json")

        with open(record_path, "r", encoding="utf-8") as f:
            record = json.load(f)
        if not isinstance(record, dict):
            return finish(False, "record.json 格式不对：顶层应该是一个对象。")

        base_dir = draft_dir or config.detect_jianying_draft_dir()
        if not base_dir:
            return finish(
                False,
                "没有找到剪映草稿目录。\n"
                "请先在主界面点【更改】指定剪映的草稿根目录（装好剪映后再点一次即可自动识别）。",
            )
        ok_dir, why_dir = config.validate_draft_dir(base_dir)
        if not ok_dir:
            return finish(False, f"剪映草稿目录不可用：{why_dir}\n{base_dir}")

        import pyJianYingDraft as draft
        from pyJianYingDraft import ClipSettings, TextStyle, trange

        import soundfile as sf

        script = draft.ScriptFile(1920, 1080, fps=60, maintrack_adsorb=True)
        script.append_tracks([
            draft.TrackSpec(draft.TrackType.audio, "TTS音频"),
            draft.TrackSpec(draft.TrackType.text, "中文字幕"),
        ])

        cursor_us = 0
        added = 0
        skipped = []

        for idx in sort_keys(record):
            item = record.get(idx) or {}
            if not isinstance(item, dict):
                skipped.append((idx, "记录格式错误"))
                continue

            text = (item.get("text") or "").strip()
            if not text:
                skipped.append((idx, "文本为空"))
                continue

            filename = item.get("filename") or get_safe_filename(idx, item.get("role"), text)
            audio_path = os.path.join(project_dir, os.path.basename(str(filename)))
            if not os.path.exists(audio_path):
                skipped.append((idx, "音频文件缺失"))
                continue

            try:
                real_duration = float(sf.info(audio_path).duration)
            except Exception:
                skipped.append((idx, "音频无法读取"))
                continue

            dur_us = max(int(real_duration * 1_000_000) - _TAIL_TRIM_US, _MIN_DUR_US)

            audio_material = draft.AudioMaterial(os.path.abspath(audio_path))
            script.add_segment(
                draft.AudioSegment(audio_material, trange(cursor_us, dur_us)), "TTS音频"
            )
            script.add_segment(
                draft.TextSegment(
                    text,
                    trange(cursor_us, dur_us),
                    style=TextStyle(size=5.0),
                    clip_settings=ClipSettings(
                        transform_x=0.0,
                        transform_y=(-1000 / 1080),
                        scale_x=0.75,
                        scale_y=0.75,
                    ),
                ),
                "中文字幕",
            )
            cursor_us += dur_us + _SENTENCE_GAP_US
            added += 1

        if added == 0:
            return finish(False, "没有可用的音频，草稿未生成。\n\n" + _summary(skipped))

        draft_name = f"B-TTS_V5_{datetime.datetime.now():%Y%m%d_%H%M%S}"
        draft_dir = _unique_dir(base_dir, draft_name)
        os.makedirs(draft_dir, exist_ok=True)
        script.dump(os.path.join(draft_dir, "draft_content.json"))

        msg = f"{os.path.basename(draft_dir)}\n共 {added} 句，总长 {cursor_us / 1_000_000:.1f} 秒"
        if skipped:
            msg += f"\n\n已跳过 {len(skipped)} 句：\n" + _summary(skipped)
        finish(True, msg)

    except Exception as exc:
        finish(False, f"{type(exc).__name__}: {exc}")
