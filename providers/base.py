"""TTS 引擎的通用接口。

以后接 CosyVoice / GPT-SoVITS 之类，只需要在 providers/ 下新增一个
实现 TTSProvider 的模块，并在 providers/__init__.py 里注册。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelEntry:
    """一个模型（可能是本机已有的目录，也可能是可下载的目录）。

    path 为空表示“还没下载”。
    """

    provider_id: str
    path: str
    label: str
    params: str = ""
    mode: str = ""
    precision: str = ""
    size: str = ""
    vram: str = ""
    clone_capable: bool = True
    catalog_id: str = ""


class ProviderNotInstalled(RuntimeError):
    """依赖没装好时抛出，界面据此引导用户安装。"""


class TTSProvider:
    id = ""
    label = ""
    recommended_size = ""

    def required_packages(self):
        """import 名列表，用于检测依赖是否齐全。"""
        return ()

    def validate(self, path):
        """校验一个目录是不是该引擎的模型，返回 (ok, 原因)。"""
        return False, "未实现"

    def catalog(self):
        """该引擎支持的模型清单（含未下载的）。"""
        return []

    def discover(self):
        """扫描本机，返回 [ModelEntry, ...]。"""
        return []

    def suggested_dir(self, model_id=None):
        """自动安装时模型下载到哪个目录。"""
        return ""

    def create_engine(self, model_path):
        raise NotImplementedError

    def pip_lines(self, python_exe, requirements_path=None):
        """安装 Python 依赖的命令行（bat 里那种）。"""
        return []

    def download_lines(self, python_exe, target_dir, model_id=None):
        """下载模型权重的命令行。"""
        return []

    def install_script_lines(self, python_exe, target_dir, model_id=None):
        """依赖 + 模型一起装（兼容旧调用）。"""
        return self.pip_lines(python_exe) + self.download_lines(python_exe, target_dir, model_id)
