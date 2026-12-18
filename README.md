# B-TTS V5

本地运行的 Windows 桌面工具：用 **Qwen3-TTS** 根据参考音频克隆音色，逐句生成语音，并整理成**剪映草稿**（音频轨 + 中文字幕轨）。

![主界面](docs/images/main.png)

> 当前版本：**V5.1.0** ｜ 发布者：FlyBird ｜ 许可：Apache-2.0

## 功能

- **角色音色**：每个角色选一段参考音频（3 秒以上即可），按角色逐句克隆
- **两种台词输入方式**
  - 纯文本模式：画笔涂色给每行分配角色；右键可批量分配
  - 前缀模式：`角色A:台词` 或 `[角色A]台词`
- **模型可选**：主界面下拉切换 Qwen3-TTS 型号，标注参数 / 精度 / 大小 / 建议显存
- **国内镜像自动安装**：PyPI 走清华源（阿里云兜底），PyTorch 走阿里云 `pytorch-wheels`，模型走魔搭（ModelScope）
- **自动环境检测**：缺依赖、缺模型、缺 VC++、磁盘不足都会提示并引导安装
- **剪映草稿目录自动检测**：读取剪映自己的配置；检测不到时可用带提示的选择器手动指定
- **数据安全**：音频原子写入，生成失败不破坏旧文件；`record.json` 原子写入；台词修改自动保存
- **便携部署**：安装包内置 Python 运行时，目标机器不需要装 Python

## 支持的模型

| 模型 | 参数 | 模式 | 精度 | 权重 | 建议显存 | 可用于配音 |
|---|---|---|---|---|---|---|
| Qwen3-TTS 1.7B Base | 1.7B | 声音克隆 | BF16 | ≈3.9 GB | ≥6 GB | ✅ |
| Qwen3-TTS 0.6B Base | 0.6B | 声音克隆（轻量） | BF16 | ≈1.9 GB | ≥4 GB | ✅ |
| Qwen3-TTS 1.7B CustomVoice | 1.7B | 预设音色（9 种）+ 情绪 | BF16 | ≈3.9 GB | ≥6 GB | 仅下载 |
| Qwen3-TTS 1.7B VoiceDesign | 1.7B | 文字描述设计音色 | BF16 | ≈3.9 GB | ≥6 GB | 仅下载 |
| Qwen3-TTS 0.6B CustomVoice | 0.6B | 预设音色（9 种） | BF16 | ≈1.9 GB | ≥4 GB | 仅下载 |

- 官方目前只发布 BF16 原版，没有官方量化版；社区 GGUF 量化需要第三方后端，本程序不支持。
- 显存为社区实测参考值，不是官方硬性指标。
- 本工作流是「参考音频克隆」，所以只有 Base 型号能选；CustomVoice / VoiceDesign 允许下载但不可用于配音。
- 模型下载源：魔搭社区 `Qwen/Qwen3-TTS-*`。

## 系统要求

- Windows 10 / 11（x64）
- 首次安装需要联网：依赖约 6–8 GB、模型 1.9 / 3.9 GB，**磁盘至少预留 12 GB**
- 有 NVIDIA 显卡体验更好（1.7B ≥6 GB、0.6B ≥4 GB 显存）；没有 N 卡会退回 CPU 版 PyTorch，能跑但很慢
- 剪映（可选，只影响「生成剪映草稿」）

## 安装

从 [Releases](https://github.com/perhapszhang2-prog/B-TTS/releases/latest) 下载 `B-TTS_V5_5.1.0_Setup.exe`，双击安装：

1. 选择安装位置：默认 `%LOCALAPPDATA%\B-TTS_V5`，**建议选空间充足的盘**（例如 `D:\B-TTS_V5`）——运行环境、模型、pip 缓存都会放在该目录下；不需要管理员权限
2. 安装完成后生成桌面 / 开始菜单快捷方式，启动程序
3. 首次启动：
   - 缺少运行环境 → 弹窗确认 → 命令行窗口自动安装（全部走国内镜像）
   - 缺少模型 → 弹窗确认 → 从魔搭社区下载（会校验下载完整性）
4. 安装完成后**日常使用完全离线**（启动、推理、生成草稿都在本地）

### 卸载

设置 → 应用 → B-TTS V5，或运行安装目录下的 `unins000.exe`。卸载时会分别询问：

- 是否删除模型文件（约 4 GB）？
- 是否删除运行环境（约 6–8 GB，含已安装依赖）？

默认都选「否」会保留，方便以后重装免重新下载。静默卸载（`/VERYSILENT`）不弹窗、不删除任何用户数据。

## 使用

1. 点击「+ 添加角色」，右键角色按钮选择参考音频、重命名
2. 在文本框输入台词：
   - 模式 1：选画笔角色按钮，点到哪行就给哪行分配角色
   - 模式 2：按 `角色A:台词` 或 `[角色A]台词` 写
3. 选择项目总目录，点「开始生成音频」→ 弹出项目面板
4. 面板里可逐句修改台词/角色，点「重生成」；未分配的行不会生成
5. 全部完成后点「生成剪映草稿」，草稿写入剪映的草稿根目录，打开剪映即可看到

### 剪映草稿目录

程序会自动查找，优先级：手动设置 → 剪映 `globalSetting` 的 `currentCustomDraftPath` → 最近草稿映射 → 默认草稿目录。主界面显示当前检测结果，可以点「更改」手动指定；选择时会提示怎么找到剪映的草稿根目录，并且会检查选到的是不是某个草稿的内部目录。

## 常见问题

| 问题 | 处理 |
|---|---|
| Windows 提示未知发布者 | 程序未做代码签名，选择「更多信息 → 仍要运行」 |
| 首次安装很久 / 卡在某一步 | 看命令行窗口；网络慢时正常需要 10–30 分钟；不要关闭窗口 |
| 公司网络装不上 | 设置环境变量 `B_TTS_PIP_MIRROR` / `B_TTS_TORCH_MIRROR` 指向内网镜像 |
| 模型下载失败 | 重新启动程序，在「TTS 模型」里重新点下载；半截模型会被判定为不可用并提示重新下载 |
| 剪映里看不到草稿 | 先关闭剪映再重新打开；确认草稿目录与剪映设置里的「草稿位置」一致 |
| 需要 VC++ 运行库 | 启动器会提示；把 `vc_redist.x64.exe` 放到便携目录可让启动器直接调用 |

## 从源码运行（开发）

需要 Python 3.13（含 tkinter）：

```bat
pip install -r requirements-lock.txt
python main.py
```

PyTorch 需要单独按显卡安装（`requirements-lock.txt` 不包含它）：

```bat
:: NVIDIA 显卡（按驱动选 cu128 / cu124 / cu121 / cu118）
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu128
:: 或者 CPU 版
pip install torch torchaudio
```

也可以直接运行已装好的环境。首次启动会提示安装依赖和模型。

## 打包

见 [docs/BUILD.md](docs/BUILD.md)：`build_portable.py` 生成便携目录，`build_installer.py` 用 Inno Setup 7 生成单文件安装包。

## 项目结构

```
.
├─ main.py                 启动入口（DPI、异常捕获到 app.log、首次环境检测）
├─ ui.py                   主界面 + 项目管理面板（画行号、角色分配、队列、剪映草稿）
├─ core.py                 音频生成、模型/引擎缓存、剪映草稿构建
├─ config.py               路径与剪映草稿目录自动检测、模型目录解析
├─ settings.py             settings.json 读写（模型路径、剪映目录等）
├─ envcheck.py             依赖/模型检测、安装脚本生成、启动门
├─ launcher.py             便携版启动器：检测依赖/模型 → 安装/下载 → 启动 app
├─ providers/              模型提供方抽象
│  ├─ base.py              统一接口 ModelEntry / TTSProvider
│  ├─ qwen3_tts.py         Qwen3-TTS 清单、CUDA 版本探测、国内镜像、引擎
│  └─ __init__.py          注册表
├─ build_portable.py       打包成便携目录（含 Python 运行时）
├─ build_installer.py      生成 Inno Setup 安装包 exe
├─ requirements-lock.txt   依赖版本锁（torch 单独安装）
├─ assets/app.ico          程序图标
├─ docs/BUILD.md           打包说明
├─ docs/images/            文档截图
├─ LICENSE                 Apache-2.0
└─ THIRD_PARTY_NOTICES.md  第三方组件与许可声明
```

## 隐私

- 首次安装 / 下载模型 / 切换模型时联网（清华 PyPI、阿里云 pytorch-wheels、魔搭社区）；
- 日常启动、生成音频、写草稿均为本地操作，代码里强制 `HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1`；
- 没有遥测、没有自动更新检查；`settings.json` 只保存本机路径。

## 许可

本项目代码以 [Apache License 2.0](LICENSE) 发布。第三方组件许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 致谢

- [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) / 阿里云魔搭社区
- [pyJianYingDraft](https://pypi.org/project/pyJianYingDraft/)
- 剪映草稿格式相关开源社区

## 免责声明

本项目为非官方第三方工具，与字节跳动（剪映）、阿里巴巴（Qwen）无隶属或合作关系。
生成的音频与草稿由用户自行负责使用合规性。
