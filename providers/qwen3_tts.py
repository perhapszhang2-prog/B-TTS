"""Qwen3-TTS 引擎实现（含模型清单）。

模型清单来自官方 README（2026-01）与魔搭上的 Qwen 组织仓库：
目前 5 个型号，全部是 BF16 原版，官方没有发布量化版。
社区有 GGUF 量化（给 qwen3-tts.cpp 用的），qwen-tts 这个包加载不了，
所以不放进下载清单，只在界面上做提示。

显存是社区实测的参考值（官方没给硬性指标），按“能跑起来”的下限取整。
"""

import glob
import json
import os
import subprocess
import sys
import urllib.request

import config
from providers.base import ModelEntry, ProviderNotInstalled, TTSProvider

REQUIRED_PACKAGES = ("qwen_tts", "torch", "soundfile", "pyJianYingDraft")

PRECISION_NOTE = "官方仅 BF16；社区 GGUF 量化需 qwen3-tts.cpp 后端，本程序不支持"

# 官方模型清单。dir 用来匹配本机目录名，也是魔搭下载后的目录名。
CATALOG = [
    {
        "id": "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
        "dir": "Qwen3-TTS-12Hz-1.7B-Base",
        "name": "Qwen3-TTS 1.7B Base",
        "params": "1.7B",
        "mode": "声音克隆（参考音频）",
        "precision": "BF16",
        "size": "≈3.9 GB",
        "vram": "≥6 GB",
        "clone": True,
    },
    {
        "id": "Qwen/Qwen3-TTS-12Hz-0.6B-Base",
        "dir": "Qwen3-TTS-12Hz-0.6B-Base",
        "name": "Qwen3-TTS 0.6B Base",
        "params": "0.6B",
        "mode": "声音克隆（轻量）",
        "precision": "BF16",
        "size": "≈1.9 GB",
        "vram": "≥4 GB",
        "clone": True,
    },
    {
        "id": "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
        "dir": "Qwen3-TTS-12Hz-1.7B-CustomVoice",
        "name": "Qwen3-TTS 1.7B CustomVoice",
        "params": "1.7B",
        "mode": "预设音色（9 种）+ 情绪",
        "precision": "BF16",
        "size": "≈3.9 GB",
        "vram": "≥6 GB",
        "clone": False,
    },
    {
        "id": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        "dir": "Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        "name": "Qwen3-TTS 1.7B VoiceDesign",
        "params": "1.7B",
        "mode": "文字描述设计音色",
        "precision": "BF16",
        "size": "≈3.9 GB",
        "vram": "≥6 GB",
        "clone": False,
    },
    {
        "id": "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice",
        "dir": "Qwen3-TTS-12Hz-0.6B-CustomVoice",
        "name": "Qwen3-TTS 0.6B CustomVoice",
        "params": "0.6B",
        "mode": "预设音色（9 种）",
        "precision": "BF16",
        "size": "≈1.9 GB",
        "vram": "≥4 GB",
        "clone": False,
    },
]

DEFAULT_MODEL_ID = CATALOG[0]["id"]

# 全部走国内镜像：PyPI 用清华（阿里云兜底），PyTorch 用阿里云 pytorch-wheels
PIP_MIRRORS = (
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple",
)
TORCH_MIRROR = "https://mirrors.aliyun.com/pytorch-wheels"


def pip_mirrors():
    """主镜像 + 兜底镜像；B_TTS_PIP_MIRROR 可覆盖主镜像。"""
    override = os.environ.get("B_TTS_PIP_MIRROR")
    mirrors = list(PIP_MIRRORS)
    if override:
        mirrors.insert(0, override)
    return mirrors


def pip_mirror():
    return pip_mirrors()[0]


def torch_mirror():
    return os.environ.get("B_TTS_TORCH_MIRROR") or TORCH_MIRROR


def _pip_lines(py, args, mirrors, done_label):
    """按镜像依次尝试；成功就 goto 跳过后面的镜像。args 形如 'install -U pip'。"""
    lines = []
    for index, mirror in enumerate(mirrors):
        lines.append(f'"{py}" -m pip {args} -i {mirror}')
        if index < len(mirrors) - 1:
            lines.append(f"if not errorlevel 1 goto {done_label}")
    lines.append(f":{done_label}")
    return lines


# 阿里云镜像按 tag 放的是扁平 wheel，pip 的 --find-links 解析不了目录页，
# 所以直接给出 wheel 的完整 URL（已验证 200）。
TORCH_WHEEL_VERSIONS = ("2.11.0", "2.10.0", "2.9.1", "2.8.0")


def _cp_tag():
    return f"cp{sys.version_info.major}{sys.version_info.minor}"


def _wheel_pair(tag, version):
    local = f"{version}%2B{tag}"
    cp = _cp_tag()
    base = f"{torch_mirror()}/{tag}"
    return (
        f"{base}/torch-{local}-{cp}-{cp}-win_amd64.whl",
        f"{base}/torchaudio-{local}-{cp}-{cp}-win_amd64.whl",
    )


def _url_ok(url, timeout=3):
    try:
        request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "B-TTS"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return 200 <= getattr(response, "status", 200) < 400
    except Exception:
        return False


def find_torch_wheels(tag):
    """在镜像上找一个可用的 (torch, torchaudio) 轮子组合，找不到返回 None。"""
    for version in TORCH_WHEEL_VERSIONS:
        torch_url, audio_url = _wheel_pair(tag, version)
        if _url_ok(torch_url) and _url_ok(audio_url):
            return torch_url, audio_url, version
    return None


def modelscope_exe(python_exe):
    """modelscope 没有 __main__，只能用 Scripts 下的命令行入口。"""
    folder = os.path.dirname(os.path.abspath(python_exe))
    if os.path.basename(folder).lower() != "scripts":
        folder = os.path.join(folder, "Scripts")
    return os.path.join(folder, "modelscope.exe")


def detect_cuda_tag():
    """按 NVIDIA 驱动版本挑 CUDA 轮子；没有 N 卡返回 None（装 CPU 版）。

    驱动兼容是向后兼容的，所以取一个不超过驱动能力的版本即可。
    """
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=0x08000000,   # CREATE_NO_WINDOW
        )
        lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
        if not lines:
            return None
        major = int(lines[0].split(".")[0])
    except Exception:
        return None

    if major >= 570:
        return "cu128"
    if major >= 550:
        return "cu124"
    if major >= 525:
        return "cu121"
    return "cu118"


PARTIAL_SUFFIXES = (".part", ".incomplete", ".download", ".tmp", ".msc", ".lock")


def _min_weight_mb(spec=None):
    """权重文件至少多大才算下载完整（MB）。

    测试可用 B_TTS_MODEL_MIN_MB=0 关掉这个检查。
    """
    override = os.environ.get("B_TTS_MODEL_MIN_MB")
    if override not in (None, ""):
        try:
            return max(0, int(override))
        except ValueError:
            pass
    params = (spec or {}).get("params", "")
    if params.startswith("1.7"):
        return 3000
    if params.startswith("0.6"):
        return 1500
    return 200


def _check_model_dir(path, spec=None):
    """校验模型目录：config.json 能解析、有权重、权重大小对得上、没有半截文件。"""
    if not path:
        return False, "没有指定模型目录"
    if not os.path.isdir(path):
        return False, f"目录不存在：{path}"

    config_file = os.path.join(path, "config.json")
    if not os.path.isfile(config_file):
        return False, "这个目录里没有 config.json，不像模型目录"
    try:
        with open(config_file, "r", encoding="utf-8") as f:
            json.load(f)
    except (OSError, json.JSONDecodeError):
        return False, "config.json 损坏或不是合法 JSON，模型可能没下完整"

    try:
        partials = [n for n in os.listdir(path) if n.lower().endswith(PARTIAL_SUFFIXES)]
    except OSError as exc:
        return False, f"目录读不了：{exc}"
    if partials:
        return False, f"模型没下完（发现临时文件 {partials[0]}），请重新下载"

    weights = glob.glob(os.path.join(path, "*.safetensors")) + glob.glob(
        os.path.join(path, "*.bin")
    ) + glob.glob(os.path.join(path, "*.gguf"))
    if not weights:
        return False, "这个目录里没有权重文件（*.safetensors / *.bin）"

    try:
        total_mb = sum(os.path.getsize(w) for w in weights) / (1024 ** 2)
    except OSError as exc:
        return False, f"权重文件读不了：{exc}"

    need_mb = _min_weight_mb(spec)
    if total_mb < need_mb:
        return False, (
            f"权重只有 {total_mb:.0f} MB，看起来没下载完整"
            f"（至少应有 {need_mb} MB），请重新下载"
        )
    return True, ""


def _entry_from_catalog(spec, path=""):
    return ModelEntry(
        provider_id="qwen3-tts",
        path=path,
        label=spec["name"],
        params=spec["params"],
        mode=spec["mode"],
        precision=spec["precision"],
        size=spec["size"],
        vram=spec["vram"],
        clone_capable=spec["clone"],
        catalog_id=spec["id"],
    )


def _spec_for_dir(name):
    lowered = name.lower()
    for spec in CATALOG:
        if spec["dir"].lower() == lowered or spec["id"].lower() == lowered:
            return spec
    return None


def _model_name_from_path(path):
    """从目录路径推出型号名；HF 缓存是 .../models--Qwen--XXX/snapshots/<hash>。"""
    norm = os.path.normpath(path)
    name = os.path.basename(norm)
    parent = os.path.dirname(norm)
    if os.path.basename(parent).lower() == "snapshots":
        hub = os.path.basename(os.path.dirname(parent))
        if hub.startswith("models--"):
            return hub[len("models--"):].replace("--", "/")
    return name


class Qwen3TTSEngine:
    def __init__(self, model_path):
        self.model_path = model_path
        self._model = None

    def is_loaded(self):
        return self._model is not None

    def raw_model(self):
        return self._model

    def load(self, status_callback=None):
        if self._model is not None:
            return self._model

        # 允许外部预置（测试、手动注入）
        if config.global_tts_model is not None:
            self._model = config.global_tts_model
            return self._model

        try:
            from qwen_tts import Qwen3TTSModel
        except ImportError as exc:
            raise ProviderNotInstalled(
                "还没有安装 Qwen3-TTS 运行环境（qwen-tts）。\n"
                "可以在主界面的【TTS 模型】一栏选择“下载”自动安装。"
            ) from exc

        if status_callback:
            status_callback("首次加载模型（可能需要几分钟）...")

        from pathlib import Path

        self._model = Qwen3TTSModel.from_pretrained(
            Path(self.model_path).as_posix(), device_map="auto", local_files_only=True
        )
        config.global_tts_model = self._model
        return self._model

    def synthesize(self, ref_audio, text, out_path):
        """把一句话合成为 wav，写到 out_path。"""
        if not ref_audio or not os.path.exists(ref_audio):
            raise FileNotFoundError(f"参考音频不存在：{ref_audio}")

        model = self.load()
        prompt = model.create_voice_clone_prompt(ref_audio=ref_audio, x_vector_only_mode=True)
        wavs, sr = model.generate_voice_clone(
            text=text, language="Auto", voice_clone_prompt=prompt
        )
        if not wavs or len(wavs[0]) == 0:
            raise RuntimeError("模型没有返回音频数据")

        import soundfile as sf

        sf.write(out_path, wavs[0], sr)


class Qwen3TTSProvider(TTSProvider):
    id = "qwen3-tts"
    label = "Qwen3-TTS"
    recommended_size = "≈3.9 GB"

    def required_packages(self):
        return REQUIRED_PACKAGES

    def validate(self, path):
        spec = _spec_for_dir(_model_name_from_path(path)) if path else None
        return _check_model_dir(path, spec)

    def catalog(self):
        return [_entry_from_catalog(spec) for spec in CATALOG]

    def catalog_entry(self, model_id):
        for spec in CATALOG:
            if spec["id"] == model_id:
                return _entry_from_catalog(spec)
        return None

    def catalog_entry_for_path(self, path):
        """按目录名判断本机目录属于清单里的哪个型号（兼容 HF 缓存布局）。"""
        if not path:
            return None
        spec = _spec_for_dir(_model_name_from_path(path))
        return _entry_from_catalog(spec, path) if spec else None

    def models_root(self):
        return config.models_root()

    def suggested_dir(self, model_id=None):
        spec = None
        for item in CATALOG:
            if item["id"] == (model_id or DEFAULT_MODEL_ID):
                spec = item
                break
        dir_name = spec["dir"] if spec else CATALOG[0]["dir"]
        return os.path.join(self.models_root(), dir_name)

    def _candidate_dirs(self):
        import settings

        candidates = []
        chosen = (settings.get("model_path") or "").strip()
        if chosen:
            candidates.append(chosen)
        candidates.append(config.MODEL_RAW_PATH)
        candidates.extend(config.hf_snapshot_dirs())
        candidates.extend(glob.glob(os.path.join(self.models_root(), "*")))
        candidates.extend(glob.glob(os.path.join(config.APP_DIR, "models", "*")))
        return candidates

    def _label_for(self, path):
        """给下拉框一个好看的显示名；HF 快照显示成 Qwen/xxx（HF 缓存）。"""
        name = os.path.basename(os.path.normpath(path))
        parent = os.path.basename(os.path.dirname(os.path.normpath(path)))
        if parent == "snapshots":
            hub = os.path.basename(os.path.dirname(os.path.dirname(os.path.normpath(path))))
            if hub.startswith("models--"):
                return hub[len("models--"):].replace("--", "/") + "（HF 缓存）"
        return name

    def discover(self):
        seen = set()
        result = []
        for path in self._candidate_dirs():
            if not path or not os.path.isdir(path):
                continue
            real = os.path.normcase(os.path.realpath(path))
            if real in seen:
                continue
            seen.add(real)

            spec = _spec_for_dir(_model_name_from_path(path))
            ok, _ = _check_model_dir(path, spec)
            if not ok:
                continue

            if spec:
                result.append(_entry_from_catalog(spec, os.path.abspath(path)))
            else:
                result.append(ModelEntry(
                    provider_id=self.id,
                    path=os.path.abspath(path),
                    label=self._label_for(path),
                    params="未知",
                    mode="未知（按克隆模型处理）",
                    precision="未知",
                    size="未知",
                    vram="未知",
                    clone_capable=True,
                    catalog_id="",
                ))
        return result

    def create_engine(self, model_path):
        return Qwen3TTSEngine(model_path)

    def pip_lines(self, python_exe, requirements_path=None):
        py = python_exe
        mirrors = pip_mirrors()
        mirror = mirrors[0]
        req = requirements_path or os.path.join(config.APP_DIR, "requirements-lock.txt")

        lines = ["echo == Installing pip =="]
        lines += _pip_lines(py, "install -U pip", mirrors, "pip_done")

        tag = detect_cuda_tag()
        if tag:
            order = ["cu128", "cu124", "cu121", "cu118"]
            tags = order[order.index(tag):] if tag in order else [tag]
        else:
            tags = []

        for candidate in tags:
            pair = find_torch_wheels(candidate)
            if not pair:
                lines.append(f"echo == No {candidate} wheel for {_cp_tag()}, skip ==")
                continue
            torch_url, audio_url, version = pair
            lines += [
                f"echo == Installing PyTorch {version} ({candidate}, Aliyun mirror) ==",
                f'"{py}" -m pip install "{torch_url}" "{audio_url}" -i {mirror}',
                f'"{py}" -c "import torch,sys; sys.exit(0 if torch.version.cuda else 1)" >nul 2>&1',
                "if not errorlevel 1 echo PyTorch (CUDA) ready",
                "if not errorlevel 1 goto torch_done",
            ]

        if tags:
            lines.append("echo == CUDA builds failed, installing CPU build ==")
        else:
            lines.append("echo == No NVIDIA GPU found, installing CPU build ==")
        lines += _pip_lines(py, "install torch torchaudio", mirrors, "torch_cpu_done")
        lines += [
            f'"{py}" -c "import torch" >nul 2>&1',
            'if errorlevel 1 echo [WARN] PyTorch install failed, check network and rerun this script',
            ":torch_done",
        ]

        if os.path.exists(req):
            lines.append(f"echo == Installing dependencies ({os.path.basename(req)}) ==")
            lines += _pip_lines(py, f'install -r "{req}"', mirrors, "req_done")
        else:
            lines.append("echo == Installing qwen-tts and friends ==")
            lines += _pip_lines(py, "install qwen-tts soundfile pyJianYingDraft", mirrors, "req_done")
        return lines

    def download_lines(self, python_exe, target_dir, model_id=None):
        py = python_exe
        model_id = model_id or DEFAULT_MODEL_ID
        ms_exe = modelscope_exe(py)

        lines = [f"echo == Downloading model from ModelScope: {model_id} =="]
        lines += _pip_lines(py, "install -U modelscope", pip_mirrors(), "modelscope_done")
        # modelscope 没有 __main__，用 Scripts\modelscope.exe；没有就退回 Python API
        lines += [
            f'if exist "{ms_exe}" goto ms_cli',
            f'"{py}" -c "from modelscope import snapshot_download; snapshot_download(\'{model_id}\', local_dir=r\'{target_dir}\')"',
            "goto ms_done",
            ":ms_cli",
            f'"{ms_exe}" download --model {model_id} --local-dir "{target_dir}"',
            ":ms_done",
        ]
        return lines

    def install_script_lines(self, python_exe, target_dir, model_id=None):
        return self.pip_lines(python_exe) + self.download_lines(python_exe, target_dir, model_id)
