# B-TTS V5 便携版打包说明

打包目标：用户机器上**不需要预装 Python**。压缩包/安装包里只带「业务代码 + Python 运行时 + 启动器」，
PyTorch、qwen-tts、模型权重在首次运行时自动从国内镜像 / 魔搭社区下载。

## 一条命令生成便携目录

需要一台装有 Python 3.13（带 tkinter）的 Windows 电脑作为构建机。

```bat
python build_portable.py --out dist\B-TTS_V5
```

生成结构：

```
dist\B-TTS_V5\
  app\                 业务代码
  runtime\             CPython 3.13（含 tkinter）+ pip
  models\              模型权重（首次运行时下载到这里）
  launcher.py          启动器
  启动 B-TTS V5.bat     双击入口
  启动（控制台）.bat     排错用，能看到日志
```

体积：不含依赖约 **60 MB**；装完依赖 + 模型约 **10 GB**。

## 首次运行流程

1. `launcher.py` 找到 `runtime\python.exe`；
2. 试 `import qwen_tts, torch, soundfile, pyJianYingDraft`；
3. 缺依赖 → 弹窗询问 → 打开命令行执行 `install_deps.bat`：
   - **全部走国内镜像**：pip 用清华源（阿里云兜底），PyTorch 用阿里云 `pytorch-wheels`；
   - PyTorch 是**按 wheel 完整 URL 直接安装**（镜像目录页 pip 的 `--find-links` 解析不了），
     先探测 `torch-<版本>+cu128-cp313-win_amd64.whl` 是否存在，存在才写进脚本；
   - 探测 `nvidia-smi` 驱动版本，从 cu128 开始试，失败依次退 cu124 → cu121 → cu118 → CPU 版；
   - 按 `requirements-lock.txt` 装其余依赖；
4. 缺模型 → 询问 → `modelscope download` 到 `models\`；下载完会校验文件大小，半截包会被判为不可用；
5. 用 `runtime\pythonw.exe app\main.py` 启动界面。

另外会检查：

- **VC++ 运行库**：缺了会提示；把 `vc_redist.x64.exe` 放在项目根目录再打包，会一起带进便携包，启动器可以直接调它安装。
- **磁盘空间**：依赖建议 ≥12 GB、模型 ≥6 GB，不够会先问一句。

依赖装进 `runtime\`，下次启动还在；模型放在 `models\`，不随程序升级重下。

## 两种打包形态

| 形态 | 命令 | 说明 |
|---|---|---|
| 在线版（默认） | `build_portable.py --out dist\B-TTS_V5` | 60 MB，首次运行联网装依赖 |
| 离线版 | `build_portable.py --out dist\B-TTS_V5 --install-deps` | 构建时就把依赖装进 runtime，约 6–8 GB |
| 带启动器 exe | 追加 `--exe` | 用 PyInstaller 把 launcher 打成 `B-TTS-V5.exe`（需要联网装 PyInstaller） |

离线版建议把 `models\` 也预先放好（用魔搭下好对应型号），这样用户解压即用。

## 做成安装包

```bat
python build_portable.py --out dist\B-TTS_V5
python build_installer.py --source dist\B-TTS_V5 --out dist ^
    --version 5.1.0 --publisher FlyBird ^
    --icon assets\app.ico
```

产物：`dist\B-TTS_V5_5.1.0_Setup.exe`（约 17 MB，在线版）。

- 安装到 `%LOCALAPPDATA%\B-TTS_V5`，不需要管理员权限；
- 桌面/开始菜单快捷方式指向 `runtime\pythonw.exe launcher.py`；
- 卸载时**分别询问**是否删除模型（约 4 GB）和运行环境（约 6–8 GB），默认都保留；
- 静默卸载（`/VERYSILENT`）不弹窗、不删任何用户数据；
- `runtime` 在脚本里标了 `uninsneveruninstall`，否则 Inno 会先把它删掉再问你。

需要 Inno Setup 7（ISCC 默认在 `%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe`，或用 `--iscc` 指定路径）。

## 运行时用到的环境变量

启动器会自动设置，手动调试时也可以自己设：

| 变量 | 作用 |
|---|---|
| `B_TTS_HOME` | 便携包根目录 |
| `B_TTS_MODELS_DIR` | 模型目录（默认 `<home>\models`） |
| `B_TTS_SETTINGS_PATH` | settings.json 路径（默认 `<home>\settings.json`） |
| `B_TTS_PYTHON` | 安装依赖用的解释器（必须是 runtime 里的 python.exe） |
| `B_TTS_PIP_MIRROR` | 换 pip 主镜像（默认清华源，失败自动用阿里云） |
| `B_TTS_TORCH_MIRROR` | 换 PyTorch 镜像（默认 `https://mirrors.aliyun.com/pytorch-wheels`） |
| `B_TTS_GATE_DONE` | 启动器置 1，避免 app 里重复弹环境检测 |

## 注意

- **不要用 PyInstaller 直接打包整个程序**。torch / transformers 的冻结问题很多，业务代码用「runtime 里的真实 Python」跑最稳。
- 模型和依赖都不进 exe，所以首次运行必须联网；完全断网的场景请出 `--install-deps` 的离线版。
- `python build_portable.py` 只复制 `APP_FILES` / `APP_DIRS` 里列的文件；新增模块记得同步加到 `build_portable.py`。
- 升级程序时只替换 `app\` 即可，`runtime\` 和 `models\` 不用动。
