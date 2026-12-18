# 第三方组件与许可声明

本项目（B-TTS V5）自身代码以 Apache License 2.0 发布，见 `LICENSE`。
项目在运行时依赖以下第三方组件，它们各自遵循不同的许可协议。打包分发安装包时，
请随安装包附带本文件和各组件的许可文本。

## 运行时组件

| 组件 | 用途 | 许可 | 来源 |
|---|---|---|---|
| CPython 3.13 | 内置 Python 运行时 | Python Software Foundation License | https://www.python.org/ |
| PyTorch / torchaudio | 模型推理后端 | BSD-3-Clause | https://pytorch.org/ |
| qwen-tts | Qwen3-TTS 推理封装 | Apache-2.0 | https://pypi.org/project/qwen-tts/ |
| Qwen3-TTS 模型权重 | 语音克隆/预设音色/音色设计 | Apache-2.0 | https://modelscope.cn/collections/Qwen/Qwen3-TTS |
| ModelScope（modelscope） | 模型下载 | Apache-2.0 | https://modelscope.cn/ |
| pyJianYingDraft | 生成剪映草稿 | Apache-2.0 | https://pypi.org/project/pyJianYingDraft/ |
| soundfile | 音频读写 | BSD-3-Clause | https://pypi.org/project/soundfile/ |
| transformers | 模型加载 | Apache-2.0 | https://huggingface.co/docs/transformers |
| accelerate | 模型加载 | Apache-2.0 | https://pypi.org/project/accelerate/ |
| gradio | qwen-tts 依赖 | Apache-2.0 | https://www.gradio.app/ |
| librosa | 音频处理 | ISC | https://librosa.org/ |
| onnxruntime | qwen-tts 依赖 | MIT | https://onnxruntime.ai/ |
| einops | qwen-tts 依赖 | MIT | https://pypi.org/project/einops/ |
| sox（Python 包） | qwen-tts 依赖 | 随包 | https://pypi.org/project/sox/ |

## 说明

- 模型权重**不随仓库分发**，由用户在首次使用时从 ModelScope 下载，下载与使用需遵守
  Qwen3-TTS 仓库的许可协议。
- 桌面快捷方式图标（`assets/app.ico`）为项目自带资源；如引用了第三方品牌标识，
  请遵守对应品牌的商标使用规范。
- 如果二进制的组件许可要求随分发附带完整许可文本，请在打包时一并复制到安装目录。

## 商标声明

- Qwen、Qwen3-TTS 为阿里巴巴（Alibaba Cloud）相关商标。
- 剪映（JianyingPro）为字节跳动相关产品。

本项目为非官方第三方工具，与上述公司无隶属或合作关系；本项目只读取剪映的
草稿目录配置、写入剪映格式的草稿文件，不修改剪映程序本身。
