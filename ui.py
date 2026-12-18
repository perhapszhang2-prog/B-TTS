"""B-TTS V5 界面层。

线程模型（重要）：
- 所有 Tk 控件只在主线程操作；
- 生成线程只把事件塞进 self.ui_queue，由主线程 after() 轮询消费；
- record.json 通过 core.write_json 原子写入；
- 台词输入框的改动会实时回写 record，关闭窗口不会丢。
"""

import os
import re
import json
import queue
import threading
import datetime
import winsound
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, simpledialog, ttk

import core
import config
import envcheck
import providers
import settings

# ---------------------------------------------------------------- 状态常量
STATUS_DONE = "✅ 已完成"
STATUS_QUEUED = "✅ 排队中"
STATUS_RUNNING = "⏳ 生成中..."
STATUS_FAILED = "❌ 失败"
STATUS_STALE = "⚠️ 待重生成"
STATUS_EMPTY = "❌ 文本为空"
STATUS_NO_ROLE = "⚠️ 未分配"
STATUS_NO_REF = "❌ 缺角色音频"
STATUS_REF_MISSING = "❌ 参考音频不存在"
STATUS_WAITING = "⏳ 等待中"
STATUS_LOADING = "⏳ 加载模型..."

STATUS_COLORS = {
    STATUS_DONE: "green",
    STATUS_QUEUED: "blue",
    STATUS_RUNNING: "orange",
    STATUS_STALE: "orange",
    STATUS_FAILED: "red",
    STATUS_EMPTY: "red",
    STATUS_NO_ROLE: "orange",
    STATUS_NO_REF: "red",
    STATUS_REF_MISSING: "red",
    STATUS_WAITING: "gray",
    STATUS_LOADING: "orange",
}

# 任务进行中，重生成按钮要禁用
BUSY_STATUSES = (STATUS_QUEUED, STATUS_RUNNING, STATUS_LOADING)

BAD_NAME_CHARS = r'[\\/:*?"<>|]'


def providers_note():
    """模型精度说明（官方目前只有 BF16）。"""
    return "官方仅提供 BF16，社区 GGUF 量化需第三方后端，本程序不支持"


DRAFT_HINT = (
    "剪映草稿根目录在哪？\n\n"
    "1. 剪映里打开：右上角【设置】→【草稿设置】，“草稿位置”就是当前目录；\n"
    "2. 默认一般在：\n"
    "   C:\\Users\\<用户名>\\AppData\\Local\\JianyingPro\\User Data\\Projects\\com.lveditor.draft\n"
    "3. 要选“根目录”：里面是一堆以日期命名的文件夹（如 10月23日），\n"
    "   每个文件夹里有 draft_content.json；\n"
    "   不要选到某一个草稿里面。\n"
    "4. 建议放本地磁盘，别选网络盘或正在同步的 OneDrive。\n\n"
    "点【确定】后选择目录。"
)


def prompt_for_draft_dir(parent):
    """弹出提示 + 选目录，校验通过后写入设置。返回路径，取消返回空串。"""
    messagebox.showinfo("选择剪映草稿目录", DRAFT_HINT, parent=parent)
    path = filedialog.askdirectory(
        parent=parent,
        title="选择剪映草稿根目录（里面是日期命名的文件夹）",
        mustexist=True,
    )
    if not path:
        return ""

    if os.path.exists(os.path.join(path, "draft_content.json")):
        upper = os.path.dirname(os.path.normpath(path))
        if messagebox.askyesno(
            "选到了草稿内部",
            f"你选到的是某一个草稿里面的目录。\n\n改用上一级吗？\n{upper}",
            parent=parent,
        ):
            path = upper

    ok, why = config.validate_draft_dir(path)
    if not ok:
        messagebox.showwarning("目录不可用", why, parent=parent)
        return ""

    path = os.path.abspath(path)
    try:
        settings.set_value("jianying_draft_path", path)
    except OSError:
        pass
    return path


# ================= 项目管理面板 =================
class ProjectManagerWindow:
    def __init__(self, root, project_dir, role_audio_paths, on_closed=None, on_roles_changed=None):
        self.root = root
        self.project_dir = os.path.abspath(project_dir)
        self.on_closed = on_closed
        self.on_roles_changed = on_roles_changed
        self.role_audio_paths = dict(role_audio_paths or {})

        # ---- 并发状态 ----
        self.is_stopped = False
        self._closing = False
        self.task_queue = queue.Queue()
        self.ui_queue = queue.Queue()
        self.worker_running = False
        self._worker_lock = threading.Lock()
        self._save_lock = threading.Lock()
        self._save_after_id = None
        self._poll_id = None
        self._error_shown = False

        self.row_widgets = {}
        self.role_buttons = {}
        self.record_data = {}
        self.color_palette = ["#d0e8ff", "#d4edda", "#fff3cd", "#f8d7da", "#e2d9f3", "#cff4fc"]

        self.window = tk.Toplevel(root)
        self.window.title(f"剧本微调 - {os.path.basename(self.project_dir)}")
        self.window.geometry("980x620")
        self.window.minsize(760, 420)
        self.window.protocol("WM_DELETE_WINDOW", self.on_close)
        self.window.bind("<Destroy>", self._on_destroy, add="+")

        self.roles_config_path = os.path.join(self.project_dir, "roles_config.json")
        self._load_roles_config()

        self._build_ui()
        self.load_and_render()

        self._start_poller()
        self.start_queue_worker()          # 处理遗留/入队任务

    # ------------------------------------------------------------ 初始化
    def _load_roles_config(self):
        try:
            with open(self.roles_config_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict) and loaded:
                self.role_audio_paths = loaded
        except (OSError, json.JSONDecodeError):
            pass

    def _build_ui(self):
        top_frame = tk.Frame(self.window)
        top_frame.pack(fill="x", padx=10, pady=5)
        tk.Label(
            top_frame,
            text="💡 未分配角色的行不会生成；在左侧选好角色会自动开始生成。改台词请点【重生成】。",
            fg="gray",
        ).pack(anchor="w")

        role_frame = tk.Frame(top_frame)
        role_frame.pack(anchor="w", pady=5)
        tk.Label(role_frame, text="角色音色：", font=("Microsoft YaHei", 9, "bold")).pack(side="left")
        for idx, role in enumerate(self.role_audio_paths.keys()):
            color = self.color_palette[idx % len(self.color_palette)]
            btn = tk.Button(
                role_frame,
                text=f"[{role} ✅]",
                bg=color,
                command=lambda r=role: self.rebind_role_audio(r),
            )
            btn.pack(side="left", padx=2)
            self.role_buttons[role] = btn

        list_frame = tk.Frame(self.window)
        list_frame.pack(fill="both", expand=True, padx=10, pady=5)

        self.canvas = tk.Canvas(list_frame, highlightthickness=0)
        scrollbar = tk.Scrollbar(list_frame, orient="vertical", command=self.canvas.yview)
        self.scroll_frame = tk.Frame(self.canvas)

        self.scroll_frame.bind(
            "<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        )
        self.canvas_window = self.canvas.create_window((0, 0), window=self.scroll_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=scrollbar.set)

        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.canvas.bind(
            "<Configure>", lambda e: self.canvas.itemconfig(self.canvas_window, width=e.width)
        )
        self.window.bind("<MouseWheel>", self._on_mousewheel, add="+")

        bottom_frame = tk.Frame(self.window)
        bottom_frame.pack(fill="x", padx=10, pady=10)
        self.btn_jianying = tk.Button(
            bottom_frame,
            text="🎬 生成剪映草稿 (需全部完成)",
            command=self.update_jianying,
            state="disabled",
            bg="lightgray",
            font=("Microsoft YaHei", 11, "bold"),
        )
        self.btn_jianying.pack(side="left")
        tk.Button(bottom_frame, text="关闭并终止", command=self.on_close).pack(side="right")

    def _on_mousewheel(self, event):
        # 鼠标停在输入框/下拉框上时不要滚动画布
        try:
            widget_class = str(event.widget.winfo_class())
        except tk.TclError:
            return
        if widget_class in ("Entry", "TEntry", "TCombobox", "Text", "TSpinbox"):
            return
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _on_destroy(self, event):
        # 父窗口整体销毁时，让 worker 尽快退出
        if event.widget is self.window:
            self._closing = True
            self.is_stopped = True

    # ------------------------------------------------------------ 渲染
    def load_and_render(self):
        record_path = os.path.join(self.project_dir, "record.json")
        self.record_data = {}
        if os.path.exists(record_path):
            try:
                with open(record_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self.record_data = {
                        str(k): (v if isinstance(v, dict) else {}) for k, v in data.items()
                    }
            except (OSError, json.JSONDecodeError) as exc:
                messagebox.showerror("读取失败", f"record.json 解析失败：{exc}")
        self.render_rows()

    def render_rows(self):
        for w in self.scroll_frame.winfo_children():
            w.destroy()
        self.row_widgets.clear()

        roles_list = list(self.role_audio_paths.keys())
        for idx in core.sort_keys(self.record_data):
            self._build_row(idx, roles_list)

        self.precheck_tasks()

    def _build_row(self, idx, roles_list):
        item = self.record_data[idx]
        row = tk.Frame(self.scroll_frame, pady=4)
        row.pack(fill="x")

        tk.Label(row, text=f"{idx}.", width=4).pack(side="left")

        role_var = tk.StringVar(value=item.get("role") or "")
        combo = ttk.Combobox(row, textvariable=role_var, values=roles_list, width=8, state="readonly")
        combo.pack(side="left", padx=2)

        btn_play = tk.Button(row, text="▶️", width=3, command=lambda i=idx: self.play_audio(i))
        btn_play.pack(side="left")

        entry_text = tk.Entry(row, font=("Microsoft YaHei", 10))
        entry_text.insert(0, item.get("text", ""))
        entry_text.pack(side="left", fill="x", expand=True, padx=5)

        status_lbl = tk.Label(
            row, text=item.get("status", STATUS_WAITING), width=15, anchor="w", fg="gray"
        )
        status_lbl.pack(side="left", padx=5)

        btn_regen = tk.Button(
            row, text="🔄 重生成", bg="lightyellow", command=lambda i=idx: self.regenerate(i)
        )
        btn_regen.pack(side="right", padx=(5, 0))

        entry_text.bind("<KeyRelease>", lambda e, i=idx: self._on_text_edit(i), add="+")
        entry_text.bind(
            "<FocusOut>", lambda e, i=idx: self._on_text_edit(i, force_save=True), add="+"
        )
        combo.bind("<<ComboboxSelected>>", lambda e, i=idx: self._on_role_change(i), add="+")

        self.row_widgets[idx] = {
            "status": status_lbl,
            "regen": btn_regen,
            "entry": entry_text,
            "combo": combo,
            "role_var": role_var,     # 必须持有引用，否则 StringVar 被回收，下拉框会变空
            "play": btn_play,
        }
        self._paint_status(idx, item.get("status", STATUS_WAITING))

    def _paint_status(self, idx, text):
        w = self.row_widgets.get(idx)
        if not w:
            return
        w["status"].config(text=text, fg=STATUS_COLORS.get(text, "gray"))
        w["regen"].config(state="disabled" if text in BUSY_STATUSES else "normal")

    def play_audio(self, idx):
        item = self.record_data.get(idx) or {}
        filename = item.get("filename") or ""
        path = os.path.join(self.project_dir, filename)
        if filename and os.path.exists(path):
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        else:
            winsound.MessageBeep()

    # ------------------------------------------------------------ 编辑回写
    def _on_text_edit(self, idx, force_save=False):
        w = self.row_widgets.get(idx)
        item = self.record_data.get(idx)
        if not w or item is None:
            return
        new_text = w["entry"].get()
        if item.get("text") == new_text:
            if force_save:
                self._flush_save()
            return

        item["text"] = new_text
        # 已生成过的句子，文本一改音频就过期
        if item.get("status") == STATUS_DONE:
            item["status"] = STATUS_STALE
            self._paint_status(idx, STATUS_STALE)
            self.check_all_done()
        elif item.get("status") in (STATUS_EMPTY, STATUS_WAITING) and new_text.strip():
            item["status"] = STATUS_STALE
            self._paint_status(idx, STATUS_STALE)

        if force_save:
            self._flush_save()
        else:
            self._schedule_save()

    def _on_role_change(self, idx):
        """在面板里换角色：没生成过的直接开始生成，已生成的标为待重生成。"""
        w = self.row_widgets.get(idx)
        item = self.record_data.get(idx)
        if not w or item is None:
            return
        new_role = w["combo"].get()
        if item.get("role") == new_role:
            return

        item["role"] = new_role
        text = (item.get("text") or "").strip()

        if not new_role:
            item["status"] = STATUS_NO_ROLE
            self._paint_status(idx, STATUS_NO_ROLE)
            self.save_record()
            self.check_all_done()
            return

        filename = core.get_safe_filename(idx, new_role, text)
        item["filename"] = filename
        audio_path = os.path.join(self.project_dir, filename)
        ref_audio = self.role_audio_paths.get(new_role)

        if not text:
            item["status"] = STATUS_EMPTY
            self._paint_status(idx, STATUS_EMPTY)
        elif not ref_audio or not os.path.exists(ref_audio):
            item["status"] = STATUS_REF_MISSING
            self._paint_status(idx, STATUS_REF_MISSING)
        elif os.path.exists(audio_path):
            item["status"] = STATUS_DONE
            self._paint_status(idx, STATUS_DONE)
        else:
            # 这一行原本没有音频，选好角色就直接排队，不用再点重生成
            item["status"] = STATUS_QUEUED
            self._paint_status(idx, STATUS_QUEUED)
            self.save_record()
            self.task_queue.put({
                "idx": idx,
                "text": text,
                "role": new_role,
                "filename": filename,
                "old_filename": None,
            })
            self.start_queue_worker()
            self.check_all_done()
            return

        self.save_record()
        self.check_all_done()

    # ------------------------------------------------------------ 预检
    def precheck_tasks(self):
        """打开项目/生成后立即全量扫描，识别缺角色、缺音频、上次没跑完的任务。"""
        needs_queue = False

        for idx in core.sort_keys(self.record_data):
            item = self.record_data[idx]
            w = self.row_widgets.get(idx)
            if not w:
                continue

            text = (item.get("text") or "").strip()
            role = item.get("role") or ""

            if not item.get("filename"):
                item["filename"] = core.get_safe_filename(idx, role, text)
            filename = item["filename"]

            if not text:
                item["status"] = STATUS_EMPTY
                self._paint_status(idx, STATUS_EMPTY)
                continue

            if not role:
                item["status"] = STATUS_NO_ROLE
                self._paint_status(idx, STATUS_NO_ROLE)
                continue

            if role not in self.role_audio_paths:
                item["status"] = STATUS_NO_REF
                self._paint_status(idx, STATUS_NO_REF)
                continue

            ref_audio = self.role_audio_paths[role]
            if not os.path.exists(ref_audio):
                item["status"] = STATUS_REF_MISSING
                self._paint_status(idx, STATUS_REF_MISSING)
                continue

            # 失败/待重生成的行保持原状，等用户手动点【重生成】，不自动重试
            if item.get("status") == STATUS_FAILED:
                self._paint_status(idx, STATUS_FAILED)
                continue
            if item.get("status") == STATUS_STALE:
                self._paint_status(idx, STATUS_STALE)
                continue

            audio_exists = os.path.exists(os.path.join(self.project_dir, filename))
            interrupted = item.get("status") in BUSY_STATUSES

            if interrupted or not audio_exists:
                item["status"] = STATUS_QUEUED
                self._paint_status(idx, STATUS_QUEUED)
                self.task_queue.put({
                    "idx": idx,
                    "text": text,
                    "role": role,
                    "filename": filename,
                    "old_filename": None,
                })
                needs_queue = True
            else:
                item["status"] = STATUS_DONE
                self._paint_status(idx, STATUS_DONE)

        if needs_queue:
            self.save_record()
            self.start_queue_worker()

        self.check_all_done()

    # ------------------------------------------------------------ 队列与 worker
    def start_queue_worker(self):
        with self._worker_lock:
            if self.worker_running or self.is_stopped:
                return
            self.worker_running = True
        threading.Thread(target=self._worker_loop, name="tts-worker", daemon=True).start()

    def _worker_loop(self):
        try:
            while not self.is_stopped:
                try:
                    task = self.task_queue.get(timeout=0.5)
                except queue.Empty:
                    continue            # 保持线程存活，避免“put 之后 worker 正好退出”的丢任务
                if task is None:
                    break
                try:
                    self._handle_task(task)
                except Exception as exc:
                    # 单句出问题不能拖垮整个队列
                    self._append_error_log(task.get("idx"), f"任务异常：{type(exc).__name__}: {exc}")
        except Exception as exc:        # 兜底：worker 不允许静默死亡
            self._append_error_log("-", f"worker 异常：{type(exc).__name__}: {exc}")
        finally:
            with self._worker_lock:
                self.worker_running = False
            self.ui_queue.put(("check",))

    def _handle_task(self, task):
        idx = task.get("idx")
        role = task.get("role")
        text = task.get("text", "")
        filename = os.path.basename(str(task.get("filename") or core.get_safe_filename(idx, role, text)))
        out_path = os.path.join(self.project_dir, filename)

        self.ui_queue.put(("status", idx, STATUS_RUNNING))

        try:
            if not core.is_model_loaded():
                self.ui_queue.put(("status", idx, STATUS_LOADING))
            ref_audio = self.role_audio_paths.get(role)
            duration = core.generate_single_audio(ref_audio, text, out_path)
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            self._append_error_log(idx, err)
            item = self.record_data.get(idx)
            if isinstance(item, dict):
                item.update({"status": STATUS_FAILED, "error": err})
                self.save_record()
            self.ui_queue.put(("failed", idx, err))
            return

        item = self.record_data.get(idx)
        if isinstance(item, dict):
            # 注意：不覆盖 text / role —— 生成期间用户可能又改过，真实值以输入框为准
            item.update({
                "status": STATUS_DONE,
                "duration": round(duration, 2),
                "filename": filename,
            })
            item.pop("error", None)

        # 只有新音频真的生成成功，才删旧文件
        old_filename = task.get("old_filename")
        if old_filename and old_filename != filename:
            self._safe_remove(os.path.join(self.project_dir, os.path.basename(old_filename)))

        self.save_record()
        self.ui_queue.put(("success", idx, text, role))

    def _safe_remove(self, path):
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    def _append_error_log(self, idx, err):
        try:
            path = os.path.join(self.project_dir, "error.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] 第 {idx} 句：{err}\n")
        except OSError:
            pass

    # ------------------------------------------------------------ 主线程事件循环
    def _start_poller(self):
        def tick():
            self._poll_id = None
            if self._closing:
                return
            self._drain_ui_events()
            self._poll_id = self.window.after(80, tick)

        self._poll_id = self.window.after(80, tick)

    def _drain_ui_events(self):
        while True:
            try:
                event = self.ui_queue.get_nowait()
            except queue.Empty:
                return
            try:
                kind = event[0]
                if kind == "status":
                    self._paint_status(event[1], event[2])
                elif kind == "success":
                    self._on_success(event[1], event[2], event[3])
                elif kind == "failed":
                    self._on_failed(event[1], event[2])
                elif kind == "check":
                    self.check_all_done()
                elif kind == "draft":
                    self._on_draft_done(event[1], event[2])
            except tk.TclError:
                return

    def _on_success(self, idx, generated_text, generated_role):
        item = self.record_data.get(idx) or {}
        text_changed = (item.get("text") or "").strip() != (generated_text or "").strip()
        role_changed = (item.get("role") or "") != (generated_role or "")
        if text_changed or role_changed:
            # 生成期间用户又改了台词/角色，这段音频作废
            item["status"] = STATUS_STALE
            self.save_record()
            self._paint_status(idx, STATUS_STALE)
        else:
            self._paint_status(idx, STATUS_DONE)
        self.check_all_done()

    def _on_failed(self, idx, err):
        self._paint_status(idx, STATUS_FAILED)
        self.check_all_done()
        if not self._error_shown:
            self._error_shown = True
            messagebox.showerror(
                "生成失败",
                f"第 {idx} 句生成失败：\n{err}\n\n完整错误已写入项目目录下的 error.log",
            )

    # ------------------------------------------------------------ 重生成
    def regenerate(self, idx):
        w = self.row_widgets.get(idx)
        item = self.record_data.get(idx)
        if not w or item is None:
            return
        if w["status"].cget("text") in BUSY_STATUSES:
            return

        new_text = w["entry"].get().strip()
        new_role = w["combo"].get()

        if not new_text:
            messagebox.showwarning("提示", f"第 {idx} 句的文本是空的。")
            return
        if new_role not in self.role_audio_paths:
            messagebox.showwarning("提示", f"第 {idx} 句还没分配角色。")
            return

        ref_audio = self.role_audio_paths[new_role]
        if not os.path.exists(ref_audio):
            messagebox.showerror("错误", f"参考音频不存在：\n{ref_audio}\n\n请先点顶部角色按钮重新选择。")
            return

        old_filename = item.get("filename", "")
        new_filename = core.get_safe_filename(idx, new_role, new_text)

        delete_old = False
        if old_filename and old_filename != new_filename:
            delete_old = messagebox.askyesno(
                "覆盖确认",
                f"第 {idx} 句的台词或角色已改变，将生成新音频文件。\n\n"
                "是否删除原有的旧音频？\n"
                "【是】新音频生成成功后删除旧文件\n"
                "【否】保留旧文件（两者都在文件夹里）",
            )

        item.update({
            "text": new_text,
            "role": new_role,
            "status": STATUS_QUEUED,
            "filename": new_filename,
        })
        item.pop("error", None)
        self._error_shown = False
        self._paint_status(idx, STATUS_QUEUED)
        self.save_record()

        self.task_queue.put({
            "idx": idx,
            "text": new_text,
            "role": new_role,
            "filename": new_filename,
            "old_filename": old_filename if delete_old else None,
        })
        self.start_queue_worker()
        self.check_all_done()

    # ------------------------------------------------------------ 状态与保存
    def _all_done(self):
        if not self.row_widgets:
            return False
        return all(
            w["status"].cget("text") == STATUS_DONE for w in self.row_widgets.values()
        )

    def check_all_done(self):
        if self._all_done():
            self.btn_jianying.config(state="normal", bg="lightgreen")
        else:
            self.btn_jianying.config(state="disabled", bg="lightgray")

    def _schedule_save(self):
        if self._save_after_id:
            try:
                self.window.after_cancel(self._save_after_id)
            except tk.TclError:
                pass
        self._save_after_id = self.window.after(500, self._flush_save)

    def _flush_save(self):
        if self._save_after_id:
            try:
                self.window.after_cancel(self._save_after_id)
            except tk.TclError:
                pass
            self._save_after_id = None
        self.save_record()

    def save_record(self):
        with self._save_lock:
            try:
                core.write_json(os.path.join(self.project_dir, "record.json"), self.record_data)
            except OSError:
                pass

    # ------------------------------------------------------------ 参考音频
    def _ask_audio(self, title):
        path = filedialog.askopenfilename(
            title=title,
            filetypes=[("音频文件", "*.wav *.flac *.mp3 *.m4a *.ogg"), ("所有文件", "*.*")],
        )
        if not path:
            return None
        ok, why = core.check_ref_audio(path)
        if not ok and not messagebox.askyesno("音频可能不可用", f"{why}\n\n仍要使用这个文件吗？"):
            return None
        return path

    def rebind_role_audio(self, role_name):
        path = self._ask_audio(f"为 {role_name} 重新选择参考音频")
        if path:
            self.role_audio_paths[role_name] = path
            try:
                core.write_json(self.roles_config_path, self.role_audio_paths)
            except OSError as exc:
                messagebox.showerror("保存失败", str(exc))
            if self.on_roles_changed:
                try:
                    self.on_roles_changed(dict(self.role_audio_paths))
                except Exception:
                    pass
            messagebox.showinfo(
                "成功", f"{role_name} 的音频已替换！\n请对需要更新的台词点【重生成】。"
            )

    # ------------------------------------------------------------ 剪映草稿
    def update_jianying(self):
        draft_dir = config.detect_jianying_draft_dir()
        if not draft_dir:
            draft_dir = prompt_for_draft_dir(self.window)
            if not draft_dir:
                return  # 用户取消了，按钮保持可用
        self._draft_dir = draft_dir
        self.btn_jianying.config(state="disabled", text="🎬 生成中...")
        threading.Thread(target=self._draft_thread, daemon=True).start()

    def _draft_thread(self):
        def done(ok, msg):
            self.ui_queue.put(("draft", bool(ok), str(msg)))

        try:
            core.make_jianying_draft(self.project_dir, done, getattr(self, "_draft_dir", None))
        except Exception as exc:
            done(False, f"{type(exc).__name__}: {exc}")

    def _on_draft_done(self, ok, msg):
        self.check_all_done()
        self.btn_jianying.config(text="🎬 生成剪映草稿 (需全部完成)")
        if ok:
            messagebox.showinfo("成功", f"剪映草稿已生成：\n{msg}")
        else:
            messagebox.showerror("错误", msg)

    # ------------------------------------------------------------ 关闭
    def on_close(self):
        if self.worker_running and not self._closing:
            if not messagebox.askyesno(
                "确认关闭",
                "还有音频在生成。\n关闭后未完成的任务会在下次打开项目时自动继续。\n\n确定关闭吗？",
            ):
                return

        self.is_stopped = True
        self._closing = True
        self._flush_save()

        self.task_queue.put(None)          # 唤醒 worker 退出
        if self._poll_id:
            try:
                self.window.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None

        if self.on_closed:
            try:
                self.on_closed(self)
            except Exception:
                pass

        try:
            self.window.destroy()
        except tk.TclError:
            pass


# ================= 主界面 =================
class B_TTS_V5_UI:
    def __init__(self, root):
        self.root = root
        self.root.title("B-TTS V5.0")
        self.root.geometry("980x720")
        self.root.minsize(760, 520)

        self.roles_colors = {}
        self.role_audio_paths = {}
        self.role_buttons = {}
        self.managers = {}
        self.color_palette = ["#d0e8ff", "#d4edda", "#fff3cd", "#f8d7da", "#e2d9f3", "#cff4fc"]
        self.active_paint_role = None

        # 顶部角色区
        top_frame = tk.Frame(root)
        top_frame.pack(fill="x", padx=10, pady=5)
        tk.Button(top_frame, text="+ 添加角色", command=self.add_role, bg="lightblue").pack(side="left")
        self.role_btn_frame = tk.Frame(top_frame)
        self.role_btn_frame.pack(side="left", padx=10)
        self.status_label = tk.Label(top_frame, text="状态：等待操作", fg="blue")
        self.status_label.pack(side="right")

        # TTS 模型选择区（两行：第一行选择，第二行参数/量化/大小/显存）
        model_frame = tk.Frame(root)
        model_frame.pack(fill="x", padx=10, pady=(6, 0))
        model_row = tk.Frame(model_frame)
        model_row.pack(fill="x")
        tk.Label(model_row, text="TTS 模型：", font=("Microsoft YaHei", 9, "bold")).pack(side="left")
        self.model_var = tk.StringVar()
        self._model_entries = []
        self.model_combo = ttk.Combobox(
            model_row, textvariable=self.model_var, state="readonly", width=56
        )
        self.model_combo.pack(side="left", padx=6)
        self.model_combo.bind("<<ComboboxSelected>>", self._on_model_selected)
        self.model_status = tk.Label(model_row, text="检测中…", fg="gray")
        self.model_status.pack(side="left", padx=6)
        tk.Button(model_row, text="🔄 刷新", command=self.refresh_models).pack(side="left")

        self.model_detail = tk.Label(
            model_frame,
            text="",
            fg="#666666",
            font=("Microsoft YaHei", 9),
            anchor="w",
            justify="left",
        )
        self.model_detail.pack(fill="x", padx=(66, 0), pady=(1, 0))

        # 剪映草稿目录（自动检测，可手动改）
        draft_row = tk.Frame(root)
        draft_row.pack(fill="x", padx=10, pady=(2, 0))
        tk.Label(
            draft_row, text="剪映草稿目录：", font=("Microsoft YaHei", 9, "bold")
        ).pack(side="left")
        self.draft_label = tk.Label(
            draft_row, text="检测中…", fg="#666666", font=("Microsoft YaHei", 9), anchor="w"
        )
        self.draft_label.pack(side="left", padx=6)
        tk.Button(draft_row, text="🔄 检测", command=self.refresh_draft_dir).pack(side="left")
        tk.Button(draft_row, text="更改", command=self.choose_draft_dir).pack(side="left", padx=4)

        # 格式选择区
        fmt_frame = tk.Frame(root)
        fmt_frame.pack(fill="x", padx=10, pady=5)
        tk.Label(fmt_frame, text="您的台词格式：").pack(anchor="w")
        self.fmt_var = tk.IntVar(value=1)
        tk.Radiobutton(
            fmt_frame,
            text="1. xxxx (纯文本模式，支持画笔分配) [默认]",
            variable=self.fmt_var,
            value=1,
            command=self.on_format_change,
        ).pack(anchor="w")
        tk.Radiobutton(
            fmt_frame,
            text="2. A:xxxx 或 [A]xxxx (规范前缀模式，禁用画笔)",
            variable=self.fmt_var,
            value=2,
            command=self.on_format_change,
        ).pack(anchor="w")

        # 文本框（左侧行号槽 + 横竖滚动条）
        editor_frame = tk.Frame(root)
        editor_frame.pack(fill="both", expand=True, padx=10, pady=5)

        self._ln_job = None
        self.line_number_font = tkfont.Font(family="Consolas", size=10)

        self.gutter = tk.Canvas(
            editor_frame,
            width=44,
            bg="#f7f7f7",
            highlightthickness=1,
            highlightbackground="#d9d9d9",
            bd=0,
            takefocus=0,
        )
        self.text_editor = tk.Text(
            editor_frame,
            wrap="none",
            font=("Microsoft YaHei", 12),
            undo=True,
            padx=6,
            pady=4,
            bd=0,
            highlightthickness=1,
            highlightbackground="#d9d9d9",
        )
        self.y_scroll = tk.Scrollbar(editor_frame, orient="vertical", command=self.text_editor.yview)
        x_scroll = tk.Scrollbar(editor_frame, orient="horizontal", command=self.text_editor.xview)
        self.text_editor.configure(
            yscrollcommand=self._on_text_yscroll, xscrollcommand=x_scroll.set
        )
        self.gutter.grid(row=0, column=0, sticky="ns")
        self.text_editor.grid(row=0, column=1, sticky="nsew")
        self.y_scroll.grid(row=0, column=2, sticky="ns")
        x_scroll.grid(row=1, column=1, sticky="ew")
        editor_frame.rowconfigure(0, weight=1)
        editor_frame.columnconfigure(1, weight=1)

        # 行号随内容/滚动同步刷新
        self.text_editor.bind("<<Modified>>", self._on_text_modified, add="+")
        self.text_editor.bind("<Configure>", lambda e: self._schedule_line_numbers(), add="+")
        self.root.after(60, self._schedule_line_numbers)

        # 画笔事件拦截
        self.text_editor.bind("<Button-1>", self.on_mouse_click)
        self.text_editor.bind("<B1-Motion>", self.on_mouse_drag)
        self.text_editor.bind("<Button-3>", self.show_context_menu)

        # 底部操作
        bottom_frame = tk.Frame(root)
        bottom_frame.pack(fill="x", padx=10, pady=10)
        tk.Label(bottom_frame, text="项目总目录:").pack(side="left")
        self.save_dir_var = tk.StringVar()
        tk.Entry(bottom_frame, textvariable=self.save_dir_var, state="readonly", width=40).pack(
            side="left", padx=5
        )
        tk.Button(bottom_frame, text="选择", command=self.choose_dir).pack(side="left")
        tk.Button(
            bottom_frame, text="📁 查看项目", command=self.open_project_manager, bg="lightyellow"
        ).pack(side="left", padx=10)
        self.btn_start = tk.Button(
            bottom_frame,
            text="开始生成音频",
            command=self.start_generation,
            bg="lightgreen",
            font=("Microsoft YaHei", 11, "bold"),
        )
        self.btn_start.pack(side="right")

        self.refresh_models()
        self.refresh_draft_dir()

    # ------------------------------------------------------------ 剪映草稿目录
    def refresh_draft_dir(self):
        path = config.detect_jianying_draft_dir()
        if not path:
            self.draft_label.config(
                text="⚠️ 未检测到剪映（装好后点【检测】，或点【更改】手动选）", fg="#b26a00"
            )
            return
        ok, why = config.validate_draft_dir(path)
        if ok:
            self.draft_label.config(text=path, fg="green")
        else:
            self.draft_label.config(text=f"⚠️ {why}", fg="#b26a00")

    def choose_draft_dir(self):
        path = prompt_for_draft_dir(self.root)
        if path:
            self.refresh_draft_dir()

    # ------------------------------------------------------------ TTS 模型
    def refresh_models(self):
        entries = []
        active_path = settings.get("model_path", "")
        active_real = os.path.normcase(os.path.abspath(active_path)) if active_path else ""

        for provider in providers.all_providers():
            found = provider.discover()
            found_ids = {m.catalog_id for m in found if m.catalog_id}

            for model in found:
                short = model.label.replace("Qwen3-TTS ", "")
                entries.append({
                    "kind": "local",
                    "provider": provider.id,
                    "path": model.path,
                    "entry": model,
                    "text": f"✅ {short} · {model.precision} · {model.size} · 显存{model.vram}",
                })

            for model in provider.catalog():
                if model.catalog_id in found_ids:
                    continue  # 本机已经有了
                short = model.label.replace("Qwen3-TTS ", "")
                suffix = "" if model.clone_capable else " · 仅下载"
                entries.append({
                    "kind": "download",
                    "provider": provider.id,
                    "path": provider.suggested_dir(model.catalog_id),
                    "entry": model,
                    "catalog_id": model.catalog_id,
                    "text": f"⬇️ {short} · {model.precision} · {model.size} · 显存{model.vram}{suffix}",
                })

        entries.append({"kind": "browse", "text": "📂 从文件夹选择…"})
        entries.append({"kind": "rescan", "text": "🔄 重新扫描本机模型"})

        self._model_entries = entries
        self.model_combo.configure(values=[e["text"] for e in entries])

        selected = None
        if active_real:
            for i, entry in enumerate(entries):
                if entry["kind"] == "local" and os.path.normcase(
                    os.path.abspath(entry["path"])
                ) == active_real:
                    selected = i
                    break

        # 没设置过、但本机扫到了模型：自动选用第一个
        if selected is None:
            for i, entry in enumerate(entries):
                if entry["kind"] == "local":
                    selected = i
                    try:
                        settings.set_value("provider", entry["provider"])
                        settings.set_value("model_path", os.path.abspath(entry["path"]))
                    except OSError:
                        pass
                    break

        if selected is not None:
            self.model_combo.current(selected)
        else:
            self.model_combo.set("")

        self._apply_model_status()

    def _apply_model_status(self):
        report = envcheck.probe_environment()
        if report.ok:
            self.model_status.config(text="✅ 已就绪", fg="green")
        elif report.missing:
            self.model_status.config(text="⚠️ 缺少依赖，点下拉第一项安装", fg="red")
        else:
            self.model_status.config(text="⚠️ 未配置模型，点下拉下载/选择", fg="orange")
        self._apply_model_detail()
        return report

    def _apply_model_detail(self):
        """第二行：显示当前模型的具体参数 / 精度 / 大小 / 显存。"""
        path = (settings.get("model_path") or "").strip()
        provider = providers.default_provider()
        if not path:
            self.model_detail.config(text=f"未选择模型 ｜ {providers_note()}", fg="#b26a00")
            return

        entry = provider.catalog_entry_for_path(path)
        if entry:
            text = (
                f"{entry.label} ｜ 参数 {entry.params} ｜ 模式 {entry.mode} ｜ "
                f"精度 {entry.precision} ｜ 权重 {entry.size} ｜ 建议显存 {entry.vram}"
            )
            if not entry.clone_capable:
                text += " ｜ ⚠️ 该型号用于预设音色/文字设计，不能用于参考音频克隆"
            self.model_detail.config(text=text, fg="#666666")
        else:
            self.model_detail.config(
                text=f"自定义模型目录 ｜ {path} ｜ {providers_note()}", fg="#666666"
            )

    def _restore_selection(self):
        active_path = settings.get("model_path", "")
        if not active_path:
            self.model_combo.set("")
            self._apply_model_status()
            return
        target = os.path.normcase(os.path.abspath(active_path))
        for i, entry in enumerate(self._model_entries):
            if entry["kind"] == "local" and os.path.normcase(
                os.path.abspath(entry["path"])
            ) == target:
                self.model_combo.current(i)
                self._apply_model_status()
                return
        self.model_combo.set("")
        self._apply_model_status()

    def _on_model_selected(self, event=None):
        index = self.model_combo.current()
        if index < 0 or index >= len(self._model_entries):
            return
        entry = self._model_entries[index]
        kind = entry["kind"]

        if kind == "local":
            self._use_model_path(entry["provider"], entry["path"])
        elif kind == "download":
            self._start_install(entry["provider"], entry.get("catalog_id"))
            self._restore_selection()
        elif kind == "browse":
            path = filedialog.askdirectory(title="选择包含 Qwen3-TTS 模型的文件夹")
            if path:
                self._use_model_path(providers.default_provider().id, path)
            self._restore_selection()
        elif kind == "rescan":
            self.refresh_models()

    def _use_model_path(self, provider_id, path):
        provider = providers.get_provider(provider_id) or providers.default_provider()
        ok, why = provider.validate(path)
        if not ok:
            messagebox.showwarning("模型不可用", f"{why}\n\n目录：\n{path}")
            self._restore_selection()
            return False

        entry = provider.catalog_entry_for_path(path)
        if entry is not None and not entry.clone_capable:
            messagebox.showwarning(
                "该型号不能用于配音",
                f"{entry.label} 是「{entry.mode}」模型，\n"
                "本工作流要用参考音频做声音克隆，请选择 Base 型号。",
            )
            self._restore_selection()
            return False

        try:
            settings.set_value("provider", provider.id)
            settings.set_value("model_path", os.path.abspath(path))
        except OSError as exc:
            messagebox.showwarning("设置保存失败", f"模型可以用，但设置没能保存：\n{exc}")
        core.reset_engines()
        config.global_tts_model = None
        self.status_label.config(
            text=f"状态：模型已切换为 {os.path.basename(os.path.normpath(path))}"
        )
        self._restore_selection()
        return True

    def _start_install(self, provider_id, model_id=None):
        provider = providers.get_provider(provider_id) or providers.default_provider()
        model = None
        if model_id and hasattr(provider, "catalog_entry"):
            model = provider.catalog_entry(model_id)
        name = model.label if model else provider.label
        size = model.size if model else provider.recommended_size
        target_dir = provider.suggested_dir(model_id) if model_id else provider.suggested_dir()

        extra = ""
        if model and not model.clone_capable:
            extra = "\n注意：该型号用于预设音色/文字设计，当前工作流用不到，仅作下载保留。\n"

        if not messagebox.askyesno(
            "自动安装",
            f"将从国内镜像安装依赖，并从魔搭社区下载：\n\n{name}\n"
            f"精度 {model.precision if model else 'BF16'} ｜ 权重 {size}"
            f" ｜ 建议显存 {model.vram if model else '≥6 GB'}\n{extra}\n"
            "会打开一个命令行窗口；安装期间可以继续编辑台词，但暂时不能生成音频。\n\n"
            "继续吗？",
        ):
            return
        try:
            _, target = envcheck.open_installer(provider, target_dir, model_id)
        except OSError as exc:
            messagebox.showerror("无法启动安装", str(exc))
            return
        messagebox.showinfo(
            "安装已开始",
            f"命令行窗口已打开。\n\n模型目录：\n{target}\n\n装完后点【刷新】，并重启本程序。",
        )

    # ------------------------------------------------------------ 行号槽
    def _on_text_modified(self, event=None):
        self.text_editor.edit_modified(False)
        self._schedule_line_numbers()

    def _on_text_yscroll(self, first, last):
        self.y_scroll.set(first, last)
        self._schedule_line_numbers()

    def _schedule_line_numbers(self):
        """合并刷新请求，避免滚动时每个像素都重画。"""
        if self._ln_job is not None:
            return
        try:
            self._ln_job = self.root.after_idle(self._redraw_line_numbers)
        except tk.TclError:
            self._ln_job = None

    def _line_count(self):
        try:
            return int(self.text_editor.index("end-1c").split(".")[0])
        except (tk.TclError, ValueError):
            return 1

    def _visible_line_numbers(self):
        """返回当前可见的 [(行号, 基线y), ...]。

        dlineinfo 给出 (x, y, w, h, baseline)，其中 baseline 是相对行框顶部
        的偏移，所以这一行的绝对基线 = y + baseline。
        """
        result = []
        text = self.text_editor
        try:
            index = text.index("@0,0")
            last = text.index("end-1c")
        except tk.TclError:
            return result
        while True:
            info = text.dlineinfo(index)
            if info is None:
                break
            baseline = info[4] if len(info) > 4 else info[3]
            result.append((int(str(index).split(".")[0]), info[1] + baseline))
            if text.compare(index, ">=", last):
                break
            next_index = text.index(f"{index} +1 display lines")
            if text.compare(next_index, "<=", index):
                break
            index = next_index
        return result

    def _redraw_line_numbers(self):
        self._ln_job = None
        gutter = getattr(self, "gutter", None)
        if gutter is None:
            return
        try:
            gutter.update_idletasks()
            height = gutter.winfo_height()
            if height <= 1:
                height = self.text_editor.winfo_height()
            digits = self.line_number_font.measure(str(self._line_count()))
            descent = self.line_number_font.metrics("descent")
        except tk.TclError:
            return

        gutter.delete("all")
        if height <= 1:
            return

        width = max(44, digits + 22)
        try:
            if int(float(gutter.cget("width"))) != width:
                gutter.configure(width=width)
        except (tk.TclError, ValueError):
            pass

        gutter.create_line(width - 1, 0, width - 1, height, fill="#e4e4e4")
        for line_no, baseline in self._visible_line_numbers():
            y = baseline + descent          # 让数字的基线和正文基线重合
            if y > height:
                break
            gutter.create_text(
                width - 9,
                y,
                anchor="se",
                text=str(line_no),
                fill="#9aa0a6",
                font=self.line_number_font,
            )

    # ------------------------------------------------------------ 角色
    def _next_role_name(self):
        n = 1
        while True:
            candidate = f"角色{chr(64 + n)}" if n <= 26 else f"角色{n}"
            if candidate not in self.roles_colors:
                return candidate
            n += 1

    def _role_button_text(self, role_name):
        return f"[{role_name} ✅]" if role_name in self.role_audio_paths else f"[{role_name}]"

    def add_role(self):
        role_name = self._next_role_name()
        color = self.color_palette[len(self.roles_colors) % len(self.color_palette)]
        self.roles_colors[role_name] = color
        self.text_editor.tag_configure(role_name, background=color, foreground="black")

        btn = tk.Button(self.role_btn_frame, text=f"[{role_name}]", bg=color)
        btn.bind("<Button-1>", lambda e, r=role_name: self.toggle_paint_mode(r))
        btn.bind("<Button-3>", lambda e, r=role_name: self.show_role_menu(e, r))
        btn.pack(side="left", padx=2)
        self.role_buttons[role_name] = btn

    def show_role_menu(self, event, role_name):
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="🎵 更改参考音频", command=lambda: self.choose_role_audio(role_name))
        menu.add_command(label="✏️ 重命名角色", command=lambda: self.rename_role(role_name))
        menu.post(event.x_root, event.y_root)

    def toggle_paint_mode(self, role_name):
        if self.fmt_var.get() == 2:
            return
        if self.active_paint_role == role_name:
            self.active_paint_role = None
            self.role_buttons[role_name].config(relief="raised", text=self._role_button_text(role_name))
        else:
            if self.active_paint_role:
                self.role_buttons[self.active_paint_role].config(
                    relief="raised", text=self._role_button_text(self.active_paint_role)
                )
            self.active_paint_role = role_name
            self.role_buttons[role_name].config(relief="sunken", text=f"🖌️ {role_name}")

    # ------------------------------------------------------------ 行角色标签
    def _line_role(self, line):
        """某一行当前的角色。优先取行首，其次行尾，都没有返回 None。"""
        try:
            line = int(line)
            start = self.text_editor.index(f"{line}.0")
            end = self.text_editor.index(f"{line}.0 lineend")
        except (tk.TclError, ValueError):
            return None

        start_names = set(self.text_editor.tag_names(start))
        for role in self.roles_colors:
            if role in start_names:
                return role
        if end != start:
            end_names = set(self.text_editor.tag_names(end))
            for role in self.roles_colors:
                if role in end_names:
                    return role
        return None

    def _clear_line_roles(self, start_index, end_index):
        """清掉 [start, end] 覆盖的整行上的所有角色标签（连同行尾换行符）。"""
        start = self.text_editor.index(f"{start_index} linestart")
        clear_end = self.text_editor.index(f"{end_index} lineend + 1c")
        if self.text_editor.compare(clear_end, "<=", start):
            return
        for role in self.roles_colors:
            self.text_editor.tag_remove(role, start, clear_end)
        self.text_editor.tag_remove("sel", "1.0", "end")

    def _set_role_on_lines(self, role, start_index, end_index):
        """把整行统一设成 role（None = 清除）。

        清除范围必须包含行尾的换行符：只清到 lineend 会把旧角色留在换行符上，
        表现出来就是“一行里两种颜色”。
        """
        start = self.text_editor.index(f"{start_index} linestart")
        end = self.text_editor.index(f"{end_index} lineend")
        self._clear_line_roles(start_index, end_index)
        if role and self.text_editor.compare(start, "<", end):
            self.text_editor.tag_configure(
                role, background=self.roles_colors[role], foreground="black"
            )
            self.text_editor.tag_add(role, start, end)
            self.text_editor.tag_raise(role)

    def _normalize_role_tags(self):
        """修复历史遗留的“半行染色 / 一行多色”：一行最多保留一种颜色。"""
        try:
            last_line = int(self.text_editor.index("end-1c").split(".")[0])
        except (tk.TclError, ValueError):
            return
        for line in range(1, last_line + 1):
            start = self.text_editor.index(f"{line}.0")
            end = self.text_editor.index(f"{line}.0 lineend")
            has_text = self.text_editor.compare(start, "<", end)
            role = self._line_role(line) if has_text else None
            clear_end = self.text_editor.index(f"{line}.0 lineend + 1c")
            for r in self.roles_colors:
                self.text_editor.tag_remove(r, start, clear_end)
            if role and has_text:
                self.text_editor.tag_add(role, start, end)
                self.text_editor.tag_raise(role)

    # ------------------------------------------------------------ 画笔
    def on_mouse_click(self, event):
        if self.fmt_var.get() == 1 and self.active_paint_role:
            self.paint_line(event)
            return "break"

    def on_mouse_drag(self, event):
        if self.fmt_var.get() == 1 and self.active_paint_role:
            self.paint_line(event)
            return "break"

    def paint_line(self, event):
        idx = self.text_editor.index(f"@{event.x},{event.y}")
        line = int(idx.split(".")[0])
        if self._line_role(line) == self.active_paint_role:
            self._set_role_on_lines(None, idx, idx)
        else:
            self._set_role_on_lines(self.active_paint_role, idx, idx)

    # ------------------------------------------------------------ 右键分配
    def show_context_menu(self, event):
        """右键：把选中的整行（多行）分配给某个角色。"""
        if self.fmt_var.get() == 2:
            return

        try:
            sel_first = self.text_editor.index("sel.first")
            sel_last = self.text_editor.index("sel.last")
            self.sel_start_row = self.text_editor.index(f"{sel_first} linestart")
            self.sel_end_row = self.text_editor.index(f"{sel_last} lineend")
            if self.text_editor.compare(self.sel_end_row, "<", self.sel_start_row):
                self.sel_end_row = self.sel_start_row

            menu = tk.Menu(self.root, tearoff=0)
            for role in self.roles_colors:
                menu.add_command(label=f"分配给 -> {role}", command=lambda r=role: self.assign_role_menu(r))
            menu.post(event.x_root, event.y_root)
        except tk.TclError:
            pass

    def assign_role_menu(self, role):
        if not hasattr(self, "sel_start_row"):
            return
        self._set_role_on_lines(role, self.sel_start_row, self.sel_end_row)
        self.text_editor.focus_set()

    def on_format_change(self):
        if self.fmt_var.get() == 2:
            self.active_paint_role = None
            for name, btn in self.role_buttons.items():
                btn.config(state="disabled", relief="raised", text=self._role_button_text(name))
            self.text_editor.config(cursor="arrow")
        else:
            for name, btn in self.role_buttons.items():
                btn.config(state="normal", text=self._role_button_text(name))
            self.text_editor.config(cursor="xterm")

    def rename_role(self, old_role):
        new_role = simpledialog.askstring("重命名", f"输入 {old_role} 的新名字:", initialvalue=old_role)
        new_role = (new_role or "").strip()
        if not new_role or new_role == old_role:
            return
        if new_role in self.roles_colors:
            messagebox.showwarning("重命名", f"角色「{new_role}」已存在。")
            return
        if re.search(BAD_NAME_CHARS, new_role):
            messagebox.showwarning("重命名", '角色名不能包含 \\ / : * ? " < > | 等字符。')
            return

        color = self.roles_colors.pop(old_role)
        self.roles_colors[new_role] = color
        if old_role in self.role_audio_paths:
            self.role_audio_paths[new_role] = self.role_audio_paths.pop(old_role)

        btn = self.role_buttons.pop(old_role)
        self.role_buttons[new_role] = btn
        btn.config(text=self._role_button_text(new_role))
        btn.bind("<Button-1>", lambda e, r=new_role: self.toggle_paint_mode(r))
        btn.bind("<Button-3>", lambda e, r=new_role: self.show_role_menu(e, r))

        ranges = self.text_editor.tag_ranges(old_role)
        self.text_editor.tag_remove(old_role, "1.0", "end")
        self.text_editor.tag_delete(old_role)
        if ranges:
            self.text_editor.tag_configure(new_role, background=color, foreground="black")
            for i in range(0, len(ranges), 2):
                self.text_editor.tag_add(new_role, ranges[i], ranges[i + 1])
        self._normalize_role_tags()

        if self.active_paint_role == old_role:
            self.active_paint_role = None

    def choose_role_audio(self, role_name):
        path = self._ask_audio(f"选择 {role_name} 音频")
        if path:
            self.role_audio_paths[role_name] = path
            self.role_buttons[role_name].config(text=self._role_button_text(role_name))

    def _ask_audio(self, title):
        path = filedialog.askopenfilename(
            title=title,
            filetypes=[("音频文件", "*.wav *.flac *.mp3 *.m4a *.ogg"), ("所有文件", "*.*")],
        )
        if not path:
            return None
        ok, why = core.check_ref_audio(path)
        if not ok and not messagebox.askyesno("音频可能不可用", f"{why}\n\n仍要使用这个文件吗？"):
            return None
        return path

    def choose_dir(self):
        path = filedialog.askdirectory()
        if path:
            self.save_dir_var.set(path)

    # ------------------------------------------------------------ 生成
    def _parse_prefixed_line(self, line):
        """解析 A:xxxx / [A]xxxx。前缀不是已知角色时，整行按正文处理。"""
        match = re.match(r'^\s*(?:\[([^\]]+)\]|([^:：\s][^:：]*?)\s*[:：])\s*(.+)$', line)
        if not match:
            return line.strip(), None
        role = (match.group(1) or match.group(2) or "").strip()
        text = (match.group(3) or "").strip()
        if role not in self.roles_colors:
            return line.strip(), None
        return text, role

    def _unique_project_dir(self, base_dir):
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        path = os.path.join(base_dir, f"B-TTS_项目_{stamp}")
        n = 2
        while os.path.exists(path):
            path = os.path.join(base_dir, f"B-TTS_项目_{stamp}_{n}")
            n += 1
        os.makedirs(path)
        return path

    def start_generation(self):
        report = envcheck.probe_environment()
        if not report.ok:
            messagebox.showerror(
                "还不能生成",
                "当前环境还不完整：\n\n" + report.message +
                "\n\n请先在【TTS 模型】一栏下载或选择模型。",
            )
            return

        base_dir = self.save_dir_var.get().strip()
        if not base_dir:
            return messagebox.showwarning("提示", "请先选择项目总目录！")
        if not os.path.isdir(base_dir):
            return messagebox.showwarning("提示", "项目总目录不存在，请重新选择！")
        if not self.roles_colors:
            return messagebox.showwarning("提示", "请先添加至少一个角色！")

        missing_audio = [r for r in self.roles_colors if r not in self.role_audio_paths]
        if missing_audio:
            return messagebox.showwarning(
                "提示",
                "以下角色还没有参考音频：\n" + "、".join(missing_audio) +
                "\n\n请右键角色按钮 →【更改参考音频】。",
            )

        problems = []
        for role in self.roles_colors:
            ok, why = core.check_ref_audio(self.role_audio_paths[role])
            if not ok:
                problems.append(f"{role}：{why}")
        if problems:
            return messagebox.showwarning("参考音频异常", "\n".join(problems))

        # 先把历史上“一行多色/半行染色”的标签修正掉，保证一行一色
        if self.fmt_var.get() == 1:
            self._normalize_role_tags()

        lines = self.text_editor.get("1.0", "end-1c").splitlines()
        tasks = {}

        for i, line in enumerate(lines, start=1):
            if not line.strip():
                continue

            if self.fmt_var.get() == 2:
                text, role = self._parse_prefixed_line(line)
            else:
                text, role = line.strip(), self._line_role(i)

            tasks[str(i)] = {
                "text": text,
                "role": role,
                "filename": core.get_safe_filename(i, role, text),
                "status": STATUS_WAITING,
            }

        if not tasks:
            return messagebox.showwarning("提示", "正文是空的，没有可生成的台词。")

        project_dir = self._unique_project_dir(base_dir)
        core.write_json(os.path.join(project_dir, "roles_config.json"), self.role_audio_paths)
        core.write_json(os.path.join(project_dir, "record.json"), tasks)

        unassigned = sum(1 for t in tasks.values() if not t.get("role"))
        if unassigned:
            self.status_label.config(text=f"状态：已创建，{unassigned} 行未分配角色")
        else:
            self.status_label.config(text="状态：项目已创建，正在生成...")
        self._open_manager(project_dir)

    # ------------------------------------------------------------ 项目窗口管理
    def _open_manager(self, project_dir):
        key = os.path.normcase(os.path.abspath(project_dir))
        existing = self.managers.get(key)
        if existing is not None and existing.window.winfo_exists():
            existing.window.deiconify()
            existing.window.lift()
            existing.window.focus_force()
            return existing

        manager = ProjectManagerWindow(
            self.root,
            project_dir,
            self.role_audio_paths,
            on_closed=lambda m, k=key: self.managers.pop(k, None),
            on_roles_changed=lambda paths: self.role_audio_paths.update(paths),
        )
        self.managers[key] = manager
        return manager

    def open_project_manager(self):
        folder = filedialog.askdirectory(title="选择包含 record.json 的项目文件夹")
        if not folder:
            return
        if not os.path.exists(os.path.join(folder, "record.json")):
            return messagebox.showwarning("提示", "这个文件夹里没有 record.json。")
        self._open_manager(folder)
