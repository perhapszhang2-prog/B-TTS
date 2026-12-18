"""B-TTS V5 启动入口。

- 开启高 DPI 感知（否则 2K/4K 屏上界面发虚）；
- 安装全局异常钩子，未捕获异常写进 app.log 并弹窗，不再静默失败。
"""

import os
import sys
import datetime
import traceback
import tkinter as tk
from tkinter import messagebox

import config

LOG_PATH = os.path.join(config.APP_DIR, "app.log")


def _log(message):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {message.rstrip()}\n")
    except OSError:
        pass


def _enable_dpi_awareness():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def _install_exception_hook(root):
    state = {"shown": 0}

    def handler(exc_type, exc_value, exc_tb):
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        _log(text)
        state["shown"] += 1
        if state["shown"] <= 3:          # 避免连环报错刷屏
            try:
                messagebox.showerror(
                    "程序出错",
                    f"{exc_type.__name__}: {exc_value}\n\n"
                    f"详细信息已写入：\n{LOG_PATH}",
                )
            except Exception:
                pass

    sys.excepthook = handler
    root.report_callback_exception = handler


def main():
    _enable_dpi_awareness()
    root = tk.Tk()
    _install_exception_hook(root)

    # 首次使用：检测依赖与模型，缺了就先引导安装。
    # 便携版由 launcher 负责这一步，避免同一个问题问两遍。
    if os.environ.get("B_TTS_GATE_DONE") != "1":
        from envcheck import ensure_environment
        status = ensure_environment(root)
        if status == "exit":
            root.destroy()
            return

    from ui import B_TTS_V5_UI
    app = B_TTS_V5_UI(root)          # noqa: F841  (需要持有引用)

    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
