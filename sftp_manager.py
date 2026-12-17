# -*- coding: utf-8 -*-
"""
Linux 文件助手 —— 通过 SFTP 查看 / 新建 / 删除 Linux 服务器上的文件与文件夹

直接运行：  python sftp_manager.py
配置文件：  与 exe（或本脚本）同目录的 config.ini

说明：本工具只列目录内容，不会打开或下载文件内容。
"""

from __future__ import annotations

import configparser
import errno
import os
import queue
import socket
import sys
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

try:
    import paramiko
except ImportError:  # pragma: no cover - 打包后不会发生
    paramiko = None

# 拖拽上传：tkinterdnd2 提供 TkDnD 主窗口。没装库时自动降级为普通窗口，
# 程序仍可用（只是不能拖拽），不会因此启动失败。
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    _HAS_DND = True
except ImportError:  # pragma: no cover
    TkinterDnD = None
    DND_FILES = None
    _HAS_DND = False

from remote_fs import (
    RemoteFS,
    join_path,
    normalize_dir,
    parent_path,
)

APP_NAME = "Linux 文件助手"
APP_VERSION = "1.0.0"
CONFIG_NAME = "config.ini"
FONT_FAMILY = "Microsoft YaHei UI"


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def app_dir() -> str:
    """exe 所在目录；开发时是脚本目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def config_path() -> str:
    return os.path.join(app_dir(), CONFIG_NAME)


def friendly_error(exc: BaseException) -> str:
    """把底层异常翻译成看得懂的中文提示。"""
    if paramiko is not None:
        if isinstance(exc, paramiko.AuthenticationException):
            return ("认证失败：用户名或密码不正确。\n"
                    "（如果服务器关闭了密码登录，需要用密钥，或先确认账号密码。）")
        if isinstance(exc, paramiko.BadHostKeyException):
            return "服务器主机密钥与本地记录不一致，可能更换过系统，请确认服务器身份。"
        if isinstance(exc, paramiko.ChannelException):
            return "服务器拒绝了连接请求（通道被拒绝），请确认服务器允许 SFTP。"
    if isinstance(exc, socket.gaierror):
        return "无法解析服务器地址，请检查地址是否写对、网络是否连通。"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "连接超时，请检查服务器地址、端口、防火墙或网络。"
    if isinstance(exc, ConnectionRefusedError):
        return "目标端口拒绝连接，请确认 SSH/SFTP 服务已启动，端口号是否正确。"
    if isinstance(exc, ConnectionResetError):
        return "连接被服务器中断，可能是网络不稳定或服务器限制了访问。"
    if isinstance(exc, FileNotFoundError):
        return "目标不存在或已经被别人删除了，刷新看一下吧。"
    if isinstance(exc, PermissionError):
        return "权限不足，当前账号不能对这个位置做这个操作。"
    if isinstance(exc, OSError) and getattr(exc, "errno", None) in (errno.ENOENT, errno.ENOTDIR):
        return "目标不存在，请刷新后再试。"
    if isinstance(exc, OSError) and getattr(exc, "errno", None) in (errno.EACCES, errno.EPERM):
        return "权限不足，当前账号不能对这个位置做这个操作。"
    if isinstance(exc, UnicodeDecodeError):
        return "服务器返回的文件名编码无法识别（可能不是 UTF-8），暂时无法显示。"
    text = str(exc).strip()
    return text or exc.__class__.__name__


def _make_row_icons(root: tk.Tk) -> dict:
    """纯 tkinter 画 16x16 小图标，无需外部图片文件，打包也不会丢。"""

    def rect(img, x0, y0, x1, y1, color):
        for y in range(y0, y1):
            for x in range(x0, x1):
                img.put(color, (x, y))

    folder = tk.PhotoImage(width=16, height=16, master=root)
    rect(folder, 2, 3, 8, 5, "#D99A20")
    rect(folder, 1, 5, 15, 13, "#C58A17")
    rect(folder, 2, 6, 14, 12, "#F3C650")
    rect(folder, 2, 6, 14, 7, "#FFE19A")

    file = tk.PhotoImage(width=16, height=16, master=root)
    rect(file, 3, 2, 13, 14, "#94A3B8")
    rect(file, 4, 3, 12, 13, "#FFFFFF")
    rect(file, 10, 3, 12, 5, "#CBD5E1")
    rect(file, 5, 7, 11, 8, "#CBD5E1")
    rect(file, 5, 9, 11, 10, "#E2E8F0")
    rect(file, 5, 11, 9, 12, "#E2E8F0")

    link = tk.PhotoImage(width=16, height=16, master=root)
    rect(link, 3, 2, 13, 14, "#60A5FA")
    rect(link, 4, 3, 12, 13, "#EFF6FF")
    rect(link, 10, 3, 12, 5, "#BFDBFE")
    rect(link, 5, 7, 11, 8, "#93C5FD")
    rect(link, 5, 9, 10, 10, "#BFDBFE")
    rect(link, 5, 11, 8, 12, "#DBEAFE")

    return {"dir": folder, "file": file, "link": link}


# 列表第一项固定的“返回上级”行，用固定 iid 识别，避免被当成真实文件删除
PARENT_IID = "__parent__"


class _ParentEntry:
    """“..”这一行的占位对象，只用于返回上级，不是真实文件。"""

    name = ".."
    is_dir = True
    is_link = False

    def type_text(self) -> str:
        return "返回上级"

    def size_text(self) -> str:
        return "-"

    def latest_time_text(self) -> str:
        return "-"

    def perm_text(self) -> str:
        return "-"


class UploadProgressDialog(tk.Toplevel):
    """上传时显示的模态进度弹窗：文件进度 + 当前文件 + 字节百分比。

    只在主线程创建和更新；上传结束由MainWindow调用 close() 关闭。
    """

    def __init__(self, master, total: int):
        super().__init__(master)
        self.title("正在上传")
        self.resizable(False, False)
        self.transient(master)          # 跟随主窗口
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", lambda: None)  # 上传中不允许手动关闭

        self._total = max(int(total), 1)
        pad = ttk.Frame(self, padding=18)
        pad.pack(fill="both", expand=True)

        ttk.Label(pad, text="正在上传文件到服务器…",
                  font=(FONT_FAMILY, 11, "bold")).pack(anchor="w")

        self.var_count = tk.StringVar(value="0 / %d 个文件" % self._total)
        ttk.Label(pad, textvariable=self.var_count).pack(anchor="w", pady=(14, 4))

        self.pbar = ttk.Progressbar(pad, mode="determinate",
                                    maximum=self._total, value=0, length=380)
        self.pbar.pack(fill="x")

        self.var_pct = tk.StringVar(value="")
        ttk.Label(pad, textvariable=self.var_pct, foreground="#6b7280").pack(anchor="w", pady=(4, 12))

        ttk.Separator(pad, orient="horizontal").pack(fill="x")
        self.var_file = tk.StringVar(value="准备中…")
        ttk.Label(pad, textvariable=self.var_file, foreground="#374151",
                  wraplength=380, justify="left").pack(anchor="w", pady=(12, 0))
        self.var_byte = tk.StringVar(value="")
        ttk.Label(pad, textvariable=self.var_byte, foreground="#9ca3af").pack(anchor="w", pady=(4, 0))

        ttk.Label(pad, text="上传时请稍候，窗口会自动关闭…",
                  foreground="#9ca3af").pack(anchor="w", pady=(16, 0))

        self.update_idletasks()
        # 居中于主窗口
        try:
            px, py = master.winfo_x(), master.winfo_y()
            pw, ph = master.winfo_width(), master.winfo_height()
            w, h = self.winfo_width(), self.winfo_height()
            self.geometry("+%d+%d" % (px + (pw - w) // 2, py + (ph - h) // 2))
        except tk.TclError:
            pass
        self.grab_set()                 # 模态：挡住主窗口交互
        self.focus_force()

    def set_file_progress(self, done: int, total: int, filename: str) -> None:
        """某个文件上传完成：done/total 是文件数。"""
        self.var_count.set("%d / %d 个文件" % (done, max(int(total), 1)))
        try:
            self.pbar.configure(value=done, maximum=max(int(total), 1))
        except tk.TclError:
            pass
        self.var_file.set(filename)
        self.var_pct.set("%d%%" % int(done * 100 / max(int(total), 1)))
        self.var_byte.set("")

    def set_byte_progress(self, filename: str, pct: int) -> None:
        """当前文件传输中的字节百分比。"""
        self.var_file.set(filename)
        self.var_byte.set("当前文件已传输 %d%%" % int(pct))

    def close(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


def _parse_drop_paths(data: str) -> list:
    """解析 tkinterdnd2 <<Drop>> 的 event.data。

    Windows 上多个路径空格分隔，含空格的路径会用 {...} 包起来。
    """
    paths = []
    i, n = 0, len(data)
    while i < n:
        if data[i] == "{":
            j = data.find("}", i + 1)
            if j < 0:
                break
            paths.append(data[i + 1:j])
            i = j + 1
        else:
            j = i
            while j < n and data[j] != " ":
                j += 1
            if data[i:j]:
                paths.append(data[i:j])
            i = j + 1
    return [p for p in paths if p]


def _build_upload_plans(paths, remote_dir: str) -> tuple:
    """把本地路径列表展开成上传计划。

    返回 (plans, errors)。plans 每项：
      {"local":..., "remote":..., "is_dir": bool, "rel": 展示用相对路径}
    文件放到 remote_dir 下；文件夹在 remote_dir 下建同名目录，内部内容按结构递归。
    """
    import posixpath
    plans, errors = [], []
    remote_dir = normalize_dir(remote_dir)

    def add_file(local_file: str, remote_path: str, rel: str) -> None:
        try:
            size = os.path.getsize(local_file)
        except OSError as exc:
            errors.append((local_file, str(exc)))
            return
        plans.append({"local": local_file, "remote": remote_path,
                      "is_dir": False, "rel": rel, "size": size})

    for raw in paths:
        p = os.path.abspath(raw)
        if os.path.isfile(p):
            name = os.path.basename(p)
            add_file(p, join_path(remote_dir, name), name)
        elif os.path.isdir(p):
            top = os.path.basename(os.path.normpath(p))
            base_remote = join_path(remote_dir, top)
            plans.append({"local": p, "remote": base_remote,
                          "is_dir": True, "rel": top, "size": 0})
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames.sort()
                filenames.sort()
                rel_dir = os.path.relpath(dirpath, p)
                remote_folder = base_remote if rel_dir == "." else posixpath.join(base_remote, rel_dir.replace(os.sep, "/"))
                if rel_dir != ".":
                    plans.append({"local": dirpath, "remote": remote_folder,
                                  "is_dir": True, "rel": posixpath.join(top, rel_dir.replace(os.sep, "/")),
                                  "size": 0})
                for fn in filenames:
                    local_file = os.path.join(dirpath, fn)
                    remote_path = posixpath.join(remote_folder, fn)
                    rel = (fn if rel_dir == "."
                           else posixpath.join(rel_dir.replace(os.sep, "/"), fn))
                    add_file(local_file, remote_path, posixpath.join(top, rel))
        else:
            errors.append((raw, "路径不存在或不是文件/文件夹"))
    return plans, errors


# --------------------------------------------------------------------------- #
# 主窗口
# --------------------------------------------------------------------------- #
# 装了 tkinterdnd2 就用它的 Tk 子类（带拖放能力），否则退回普通 tk.Tk
_WindowBase = TkinterDnD.Tk if _HAS_DND else tk.Tk


class MainWindow(_WindowBase):
    def __init__(self) -> None:
        super().__init__()
        self.title("%s v%s" % (APP_NAME, APP_VERSION))
        self.geometry("1280x700")
        self.minsize(1160, 600)
        self.option_add("*Font", (FONT_FAMILY, 10))

        self.fs: RemoteFS | None = None
        self.cwd = "/"
        self._start_path = "/"          # 配置文件里的默认打开目录
        self.busy = False
        self._results: "queue.Queue" = queue.Queue()
        self._rows: dict[str, object] = {}
        self._upload_dialog: UploadProgressDialog | None = None

        self._init_vars()
        self._build_ui()
        self._load_config_into_form()
        self._set_connected(False)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(80, self._poll_results)

        self._center_window()

    # ------------------------------------------------------------------ #
    # 变量
    # ------------------------------------------------------------------ #
    def _init_vars(self) -> None:
        self.var_host = tk.StringVar(value="")
        self.var_port = tk.StringVar(value="22")
        self.var_user = tk.StringVar(value="root")
        self.var_pass = tk.StringVar(value="")
        self.var_path = tk.StringVar(value="/")
        self.var_remember = tk.BooleanVar(value=True)
        self.var_show_pass = tk.BooleanVar(value=False)
        self.var_status = tk.StringVar(value="未连接")
        self.var_hint = tk.StringVar(value="")
        # 拖拽上传遇到同名文件时的默认做法：overwrite / skip / ask
        self.var_dnd_conflict = tk.StringVar(value="ask")

    def _center_window(self) -> None:
        self.update_idletasks()
        width, height = 1280, 700
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        x = max((screen_w - width) // 2, 0)
        y = max((screen_h - height) // 3, 0)
        self.geometry("%dx%d+%d+%d" % (width, height, x, y))

    # ------------------------------------------------------------------ #
    # 界面
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        style = ttk.Style(self)
        for theme in ("vista", "clam"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        style.configure("Treeview", rowheight=26)
        style.configure("Treeview.Heading", font=(FONT_FAMILY, 10, "bold"))
        style.configure("Status.TLabel", foreground="#4b5563")

        self._build_conn_panel()
        self._build_toolbar()
        self._build_path_bar()
        self._build_table()
        self._build_footer()

    # ---- 连接参数区 ---- #
    def _build_conn_panel(self) -> None:
        panel = ttk.LabelFrame(self, text=" 服务器连接 ", padding=(12, 10, 12, 10))
        panel.pack(fill="x", padx=12, pady=(12, 6))

        for col in range(8):
            panel.columnconfigure(col, weight=0)
        panel.columnconfigure(1, weight=3)
        panel.columnconfigure(3, weight=1)
        panel.columnconfigure(5, weight=2)
        panel.columnconfigure(7, weight=2)

        ttk.Label(panel, text="服务器地址").grid(row=0, column=0, sticky="w")
        self.entry_host = ttk.Entry(panel, textvariable=self.var_host)
        self.entry_host.grid(row=0, column=1, sticky="we", padx=(6, 16))

        ttk.Label(panel, text="端口").grid(row=0, column=2, sticky="w")
        self.entry_port = ttk.Entry(panel, textvariable=self.var_port, width=7)
        self.entry_port.grid(row=0, column=3, sticky="w", padx=(6, 16))

        ttk.Label(panel, text="用户名").grid(row=0, column=4, sticky="w")
        self.entry_user = ttk.Entry(panel, textvariable=self.var_user)
        self.entry_user.grid(row=0, column=5, sticky="we", padx=(6, 16))

        ttk.Label(panel, text="密码").grid(row=0, column=6, sticky="w")
        self.entry_pass = ttk.Entry(panel, textvariable=self.var_pass, show="\u25cf")
        self.entry_pass.grid(row=0, column=7, sticky="we", padx=(6, 0))

        for widget in (self.entry_host, self.entry_port, self.entry_user, self.entry_pass):
            widget.bind("<Return>", lambda _e: self.do_connect())

    # ---- 操作按钮区 ---- #
    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=12, pady=(0, 6))

        self.btn_connect = ttk.Button(bar, text="连  接", width=10, command=self.do_connect)
        self.btn_connect.pack(side="left")

        self.btn_disconnect = ttk.Button(bar, text="断开", width=7, command=self.do_disconnect)
        self.btn_disconnect.pack(side="left", padx=(8, 0))

        ttk.Button(bar, text="保存配置", width=10, command=self.save_config).pack(side="left", padx=(8, 0))

        ttk.Checkbutton(bar, text="保存密码到配置文件", variable=self.var_remember).pack(side="left", padx=(14, 0))
        ttk.Checkbutton(bar, text="显示密码", variable=self.var_show_pass,
                        command=self._toggle_password).pack(side="left", padx=(10, 0))

        ttk.Label(bar, text="配置文件：" + CONFIG_NAME, style="Status.TLabel").pack(side="right")

    # ---- 路径栏 ---- #
    def _build_path_bar(self) -> None:
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=12, pady=(2, 6))

        ttk.Label(bar, text="当前路径").pack(side="left")
        self.entry_path = ttk.Entry(bar, textvariable=self.var_path)
        self.entry_path.pack(side="left", fill="x", expand=True, padx=(8, 8))
        self.entry_path.bind("<Return>", lambda _e: self.goto_path(self.var_path.get()))
        self.entry_path.state(["disabled"])

        self.btn_up = ttk.Button(bar, text="上一级", width=8, command=self.go_up, state="disabled")
        self.btn_up.pack(side="left")
        self.btn_go = ttk.Button(bar, text="转到", width=6, command=lambda: self.goto_path(self.var_path.get()),
                                 state="disabled")
        self.btn_go.pack(side="left", padx=(6, 0))
        self.btn_refresh = ttk.Button(bar, text="刷新", width=6, command=self.refresh, state="disabled")
        self.btn_refresh.pack(side="left", padx=(6, 0))

    # ---- 文件列表 ---- #
    def _build_table(self) -> None:
        wrapper = ttk.Frame(self)
        wrapper.pack(fill="both", expand=True, padx=12, pady=(0, 6))

        self._icons = _make_row_icons(self)
        columns = ("name", "type", "size", "mtime", "perm")
        self.tree = ttk.Treeview(wrapper, columns=columns, show="tree headings",
                                 selectmode="browse")
        # 第 0 列专门放 文件/文件夹 图标，一眼就能分辨
        self.tree.heading("#0", text="")
        self.tree.column("#0", width=40, minwidth=40, stretch=False, anchor="center")
        headings = {
            "name": ("名称", 310, "w"),
            "type": ("类型", 86, "center"),
            "size": ("大小", 104, "e"),
            "mtime": ("更新时间", 220, "center"),
            "perm": ("属性", 132, "center"),
        }
        for key, (text, width, anchor) in headings.items():
            self.tree.heading(key, text=text, anchor=anchor)
            self.tree.column(key, width=width, anchor=anchor, stretch=(key == "name"))
        # 未连接时的提示行样式
        self.tree.tag_configure("hint", foreground="#9ca3af")
        self.tree.tag_configure("dir", font=(FONT_FAMILY, 10, "bold"))
        self.tree.tag_configure("link", foreground="#2563eb")

        vsb = ttk.Scrollbar(wrapper, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Return>", self._on_double_click)
        self.tree.bind("<Button-3>", self._on_right_click)
        self.tree.bind("<Delete>", lambda _e: self.delete_selected())
        self.tree.bind("<F5>", lambda _e: self.refresh())

        # 注册为拖放目标：把Windows资源管理器里的文件/文件夹拖进来即可上传
        if _HAS_DND:
            self.tree.drop_target_register(DND_FILES)
            self.tree.dnd_bind("<<DropEnter>>", self._on_dnd_enter)
            self.tree.dnd_bind("<<DropLeave>>", self._on_dnd_leave)
            self.tree.dnd_bind("<<Drop>>", self._on_drop)

        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="新建文件夹", command=self.new_folder)
        self.menu.add_command(label="新建空文件", command=self.new_file)
        self.menu.add_separator()
        self.menu.add_command(label="上传文件 / 文件夹…", command=self.pick_and_upload)
        self.menu.add_command(label="删除选中项", command=self.delete_selected)
        self.menu.add_separator()
        self.menu.add_command(label="刷新", command=self.refresh)

    # ---- 底部操作条 ---- #
    def _build_footer(self) -> None:
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=12, pady=(0, 10))

        self.btn_newdir = ttk.Button(bar, text="新建文件夹", width=12, command=self.new_folder, state="disabled")
        self.btn_newdir.pack(side="left")
        self.btn_newfile = ttk.Button(bar, text="新建空文件", width=12, command=self.new_file, state="disabled")
        self.btn_newfile.pack(side="left", padx=(8, 0))
        self.btn_upload = ttk.Button(bar, text="上传文件", width=12, command=self.pick_upload_files, state="disabled")
        self.btn_upload.pack(side="left", padx=(8, 0))
        self.btn_upload_dir = ttk.Button(bar, text="上传文件夹", width=12, command=self.pick_upload_folder, state="disabled")
        self.btn_upload_dir.pack(side="left", padx=(8, 0))
        self.btn_delete = ttk.Button(bar, text="删除选中项", width=12, command=self.delete_selected, state="disabled")
        self.btn_delete.pack(side="left", padx=(8, 0))

        ttk.Label(bar, textvariable=self.var_hint, style="Status.TLabel").pack(side="left", padx=(14, 0))
        ttk.Label(bar, textvariable=self.var_status, style="Status.TLabel").pack(side="right")

    # ------------------------------------------------------------------ #
    # 配置读写
    # ------------------------------------------------------------------ #
    def _load_config_into_form(self) -> None:
        path = config_path()
        if not os.path.isfile(path):
            return
        # interpolation=None：密码里出现 % 也不会被当成占位符
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(path, encoding="utf-8-sig")
        except Exception:
            try:
                parser.read(path, encoding="gbk")
            except Exception:
                return
        if not parser.has_section("server"):
            return
        sec = parser["server"]
        self.var_host.set(sec.get("host", "").strip())
        self.var_port.set(sec.get("port", "22").strip() or "22")
        self.var_user.set(sec.get("username", "").strip() or "root")
        self.var_pass.set(sec.get("password", ""))
        self.var_remember.set(sec.get("save_password", "yes").strip().lower() in ("1", "yes", "true", "on"))
        start_dir = sec.get("start_path", "/").strip() or "/"
        self.var_path.set(start_dir)
        self._start_path = start_dir

    def save_config(self, silent: bool = False) -> bool:
        host = self.var_host.get().strip()
        port = self.var_port.get().strip() or "22"
        username = self.var_user.get().strip()
        if not host or not username:
            if not silent:
                messagebox.showwarning("还差一点", "服务器地址和用户名先填一下哦～", parent=self)
            return False
        if not port.isdigit():
            if not silent:
                messagebox.showwarning("端口不对", "端口只能是数字，一般 SSH 是 22。", parent=self)
            return False

        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str  # 保持键名大小写
        parser["server"] = {
            "host": host,
            "port": port,
            "username": username,
            "password": self.var_pass.get() if self.var_remember.get() else "",
            "save_password": "yes" if self.var_remember.get() else "no",
            "start_path": normalize_dir(self.cwd if self.fs else (self._start_path or "/")),
        }
        path = config_path()
        try:
            with open(path, "w", encoding="utf-8") as fp:
                parser.write(fp)
            # 加一行注释，方便手工编辑
            try:
                with open(path, "r", encoding="utf-8") as fp:
                    content = fp.read()
                header = (
                    "; %s 配置文件\n"
                    "; host     = 服务器 IP 或域名\n"
                    "; port     = SSH 端口，一般 22\n"
                    "; username = 登录用户名\n"
                    "; password = 登录密码（不保存密码时留空）\n"
                    "; start_path = 连上后默认打开的目录\n\n" % APP_NAME
                )
                if not content.startswith(";"):
                    with open(path, "w", encoding="utf-8") as fp:
                        fp.write(header + content)
            except Exception:
                pass
        except Exception as exc:
            if not silent:
                messagebox.showerror("保存失败", "配置文件写不进去：\n%s" % exc, parent=self)
            return False
        if not silent:
            self.var_status.set("配置已保存到 %s" % CONFIG_NAME)
            self.var_hint.set("配置已保存")
        return True

    def _toggle_password(self) -> None:
        self.entry_pass.configure(show="" if self.var_show_pass.get() else "\u25cf")

    # ------------------------------------------------------------------ #
    # 任务调度：所有网络动作都跑在后台线程
    # ------------------------------------------------------------------ #
    def _submit(self, func, on_ok=None, busy_text: str = "处理中…") -> None:
        if self.busy:
            return
        self._set_busy(True, busy_text)

        def worker() -> None:
            try:
                result = func()
            except BaseException as exc:  # noqa: BLE001 - 统一转成界面提示
                self._results.put(("error", None, exc))
            else:
                self._results.put(("ok", on_ok, result))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_results(self) -> None:
        try:
            while True:
                kind, callback, payload = self._results.get_nowait()
                if kind == "progress":
                    # 上传进度：更新模态进度弹窗，不结束忙碌状态
                    self._on_upload_progress(payload)
                    continue
                self._set_busy(False)
                if kind == "ok":
                    if callback is not None:
                        callback(payload)
                else:
                    self._handle_error(payload)
        except queue.Empty:
            pass
        self.after(80, self._poll_results)

    def _on_upload_progress(self, info) -> None:
        """主线程里把上传进度画到模态弹窗上。"""
        dlg = self._upload_dialog
        if dlg is None:
            return
        try:
            if info.get("type") == "byte":
                dlg.set_byte_progress(info["file"], info["pct"])
            else:
                dlg.set_file_progress(info["done"], info["total"], info["file"])
        except tk.TclError:
            pass

    def _open_upload_dialog(self, total: int) -> None:
        self._close_upload_dialog()
        try:
            self._upload_dialog = UploadProgressDialog(self, total)
        except tk.TclError:
            self._upload_dialog = None

    def _close_upload_dialog(self) -> None:
        dlg = self._upload_dialog
        self._upload_dialog = None
        if dlg is not None:
            try:
                if dlg.winfo_exists():
                    dlg.close()
            except tk.TclError:
                pass

    def _handle_error(self, exc: BaseException) -> None:
        self._close_upload_dialog()
        text = friendly_error(exc)
        self.var_status.set("操作失败")
        self.var_hint.set("")
        auth_failed = paramiko is not None and isinstance(exc, paramiko.AuthenticationException)
        conn_lost = isinstance(exc, (socket.timeout, TimeoutError, ConnectionResetError,
                                     ConnectionAbortedError, EOFError))
        if paramiko is not None and isinstance(exc, paramiko.SSHException):
            conn_lost = True
        if auth_failed or conn_lost or not self._alive():
            # 连接类问题：断开状态，避免界面显示"已连接"但实际不可用
            self._teardown(keep_message=True)
        messagebox.showerror("出错了", text, parent=self)

    def _alive(self) -> bool:
        return bool(self.fs and self.fs.connected)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.busy = busy
        state = ["disabled"] if busy else ["!disabled"]
        for btn in (self.btn_connect, self.btn_disconnect, self.btn_up, self.btn_go,
                    self.btn_refresh, self.btn_newdir, self.btn_newfile, self.btn_delete,
                    self.btn_upload, self.btn_upload_dir):
            try:
                btn.state(state if busy else ["!disabled"])
            except tk.TclError:
                pass
        for entry in (self.entry_host, self.entry_port, self.entry_user, self.entry_pass):
            try:
                entry.state(state if busy else ["!disabled"])
            except tk.TclError:
                pass
        if busy:
            self.var_status.set(text)
            self.configure(cursor="watch")
        else:
            self.configure(cursor="")
        if not busy:
            self._update_action_states()

    def _update_action_states(self) -> None:
        if self.busy:
            return
        connected = self._alive()
        for btn in (self.btn_up, self.btn_go, self.btn_refresh, self.btn_newdir,
                    self.btn_newfile, self.btn_delete, self.btn_upload, self.btn_upload_dir):
            btn.state(["!disabled"] if connected else ["disabled"])
        try:
            self.entry_path.state(["!disabled"] if connected else ["disabled"])
            for entry in (self.entry_host, self.entry_port, self.entry_user, self.entry_pass):
                entry.state(["!disabled"])
            self.btn_disconnect.state(["!disabled"] if connected else ["disabled"])
            self.btn_connect.state(["disabled"] if connected else ["!disabled"])
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ #
    # 连接 / 断开
    # ------------------------------------------------------------------ #
    def do_connect(self) -> None:
        if self.busy:
            return
        if self._alive():
            messagebox.showinfo("已经连上啦", "当前已连接，需要重新填写请先点“断开”。", parent=self)
            return

        host = self.var_host.get().strip()
        port_text = self.var_port.get().strip() or "22"
        username = self.var_user.get().strip()
        password = self.var_pass.get()

        if not host:
            messagebox.showwarning("还差一点", "先填服务器地址哦～", parent=self)
            self.entry_host.focus_set()
            return
        if not username:
            messagebox.showwarning("还差一点", "再填一下用户名哦～", parent=self)
            self.entry_user.focus_set()
            return
        if not port_text.isdigit() or not (0 < int(port_text) < 65536):
            messagebox.showwarning("端口不对", "端口只能是 1~65535 的数字，一般 SSH 是 22。", parent=self)
            self.entry_port.focus_set()
            return

        fs = RemoteFS(host, int(port_text), username, password)

        # 用可变容器把线程里算出的目标路径带回界面线程
        holder = {"path": "/"}

        def task():
            fs.connect()
            start = normalize_dir(getattr(self, "_start_path", "/") or "/")
            try:
                home = fs.home_dir()
            except Exception:
                home = "/"
            target = start if start != "/" else home
            try:
                entries = fs.listdir(target)
            except Exception:
                target = home
                entries = fs.listdir(target)
            holder["path"] = target
            return entries

        def done(entries) -> None:
            self.fs = fs
            self._set_connected(True)
            self._fill_table(holder["path"], entries)
            if self.var_remember.get():
                self.save_config(silent=True)
            self.var_status.set("已连接 %s@%s:%s" % (username, host, port_text))

        self._submit(task, done, "正在连接 %s …" % host)

    def do_disconnect(self) -> None:
        if not self._alive():
            self._teardown()
            return
        self._teardown()
        self.var_status.set("已断开连接")

    def _teardown(self, keep_message: bool = False) -> None:
        fs, self.fs = self.fs, None
        if fs is not None:
            fs.close()
        self._set_connected(False)
        if not keep_message:
            self.var_status.set("未连接")

    def _set_connected(self, connected: bool) -> None:
        self.tree.delete(*self.tree.get_children())
        self._rows.clear()
        if not connected:
            self.cwd = "/"
            self.var_hint.set("")
            # 断开后路径框回到配置里的默认打开目录（不是硬写成 /）
            self.var_path.set(normalize_dir(self._start_path or "/"))
            self.tree.insert(
                "", "end", tags=("hint",),
                values=("未连接：填写上方服务器地址、用户名、密码后，点击“连  接”",
                        "", "", "", ""),
            )
        self._update_action_states()

    # ------------------------------------------------------------------ #
    # 目录浏览
    # ------------------------------------------------------------------ #
    def refresh(self, path: str | None = None) -> None:
        if not self._alive():
            return
        target = normalize_dir(path if path is not None else self.cwd)
        fs = self.fs

        def task():
            return fs.listdir(target)

        self._submit(task, lambda entries: self._fill_table(target, entries), "正在读取目录…")

    def goto_path(self, path: str) -> None:
        if not self._alive():
            return
        self.refresh(normalize_dir(path))

    def go_up(self) -> None:
        if not self._alive():
            return
        self.refresh(parent_path(self.cwd))

    def _fill_table(self, path: str, entries) -> None:
        self.cwd = normalize_dir(path)
        self._start_path = self.cwd      # 记住最后浏览的目录，下次连接直接进来
        self.var_path.set(self.cwd)
        self.tree.delete(*self.tree.get_children())
        self._rows.clear()
        # 非根目录时，第一行固定为“..”返回上级
        if self.cwd != "/":
            iid = self.tree.insert(
                "", "end", iid=PARENT_IID, image=self._icons["dir"],
                tags=("dir",),
                values=("..", "返回上级", "-", "-", "-"),
            )
            self._rows[iid] = _ParentEntry()
        for entry in entries:
            icon = (self._icons["dir"] if entry.is_dir else
                    self._icons["link"] if entry.is_link else self._icons["file"])
            tags = ("dir",) if entry.is_dir else (("link",) if entry.is_link else ())
            iid = self.tree.insert(
                "", "end", image=icon, tags=tags,
                values=(entry.name, entry.type_text(), entry.size_text(),
                        entry.latest_time_text(), entry.perm_text()),
            )
            self._rows[iid] = entry
        self.var_hint.set("共 %d 项，双击文件夹可进入" % len(entries))
        self.var_status.set("已连接 · %s" % self.cwd)

    def _entry_of_iid(self, iid: str):
        return self._rows.get(iid)

    def _selected_entry(self):
        selection = self.tree.selection()
        if not selection:
            return None, None
        iid = selection[0]
        return iid, self._rows.get(iid)

    def _on_double_click(self, event) -> None:
        if not self._alive():
            return
        iid = self.tree.identify_row(event.y) if hasattr(event, "y") else ""
        if iid:
            self.tree.selection_set(iid)
        else:
            iid = (self.tree.selection() or [""])[0]
        if iid == PARENT_IID:
            self.go_up()
            return
        entry = self._entry_of_iid(iid)
        if entry is not None and entry.is_dir:
            self.refresh(join_path(self.cwd, entry.name))
        elif entry is not None:
            self.var_hint.set("这是文件，本工具只查看目录结构，不打开文件内容～")

    def _on_right_click(self, event) -> None:
        iid = self.tree.identify_row(event.y)
        if iid:
            self.tree.selection_set(iid)
        else:
            self.tree.selection_remove(self.tree.selection())
        if not self._alive():
            return
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    # ------------------------------------------------------------------ #
    # 新建
    # ------------------------------------------------------------------ #
    def _ask_name(self, title: str, prompt: str) -> str | None:
        name = simpledialog.askstring(title, prompt, parent=self)
        if name is None:
            return None
        name = name.strip()
        if not name:
            return None
        if "/" in name or name in (".", ".."):
            messagebox.showwarning("名字不合法", "名称里不能有斜杠，也不能是 . 或 .. 哦～", parent=self)
            return None
        return name

    def new_folder(self) -> None:
        if not self._alive():
            return
        name = self._ask_name("新建文件夹", "文件夹名称（建在 %s 下）：" % self.cwd)
        if not name:
            return
        fs, target = self.fs, join_path(self.cwd, name)

        def task():
            if fs.exists(target):
                raise FileExistsError("已经有同名的文件或文件夹了")
            fs.mkdir(target)
            return fs.listdir(self.cwd)

        self._submit(task, lambda entries: self._after_change(entries, "已新建文件夹 %s" % name),
                     "正在创建文件夹…")

    def new_file(self) -> None:
        if not self._alive():
            return
        name = self._ask_name("新建空文件", "文件名称（建在 %s 下）：" % self.cwd)
        if not name:
            return
        fs, target = self.fs, join_path(self.cwd, name)

        def task():
            if fs.exists(target):
                raise FileExistsError("已经有同名的文件或文件夹了")
            fs.create_empty_file(target)
            return fs.listdir(self.cwd)

        self._submit(task, lambda entries: self._after_change(entries, "已新建空文件 %s" % name),
                     "正在创建文件…")

    def _after_change(self, entries, message: str) -> None:
        self._fill_table(self.cwd, entries)
        self.var_hint.set(message)

    # ------------------------------------------------------------------ #
    # 上传（拖拽 + 按钮选择）
    # ------------------------------------------------------------------ #
    def _on_dnd_enter(self, event) -> None:
        if not self._alive():
            self.var_hint.set("先连接服务器，才能拖拽上传哦～")
            return
        self.var_hint.set("松开鼠标即可上传到当前目录：%s" % self.cwd)

    def _on_dnd_leave(self, event) -> None:
        if not self.busy:
            self._fill_hint_default()

    def _on_drop(self, event) -> None:
        """tkinterdnd2 的 <<Drop>> 事件：event.data 是路径串。"""
        if self.busy:
            return
        if not self._alive():
            messagebox.showinfo("还没连接", "请先连接服务器，再把文件拖进来～", parent=self)
            return
        raw = getattr(event, "data", "") or ""
        paths = _parse_drop_paths(raw)
        if not paths:
            self.var_hint.set("没识别到有效的本地文件/文件夹")
            return
        self.upload_paths(paths)

    def pick_upload_files(self) -> None:
        """按钮方式：选择多个文件上传（拖拽的补充）。"""
        if not self._alive():
            return
        from tkinter import filedialog
        paths = filedialog.askopenfilenames(title="选择要上传的文件", parent=self)
        if paths:
            self.upload_paths(list(paths))

    def pick_upload_folder(self) -> None:
        """按钮方式：选择整个文件夹上传。"""
        if not self._alive():
            return
        from tkinter import filedialog
        path = filedialog.askdirectory(title="选择要上传的文件夹", parent=self)
        if path:
            self.upload_paths([path])

    def pick_and_upload(self) -> None:
        """右键菜单入口：简单起见走多文件选择。"""
        self.pick_upload_files()

    def _fill_hint_default(self) -> None:
        if self._alive():
            count = len(self.tree.get_children())
            if self.cwd != "/":
                count -= 1      # 不算“..”那一行
            self.var_hint.set("共 %d 项 · 可拖拽文件/文件夹到此处上传" % count)

    def upload_paths(self, paths) -> None:
        """把一批本地路径上传到当前目录。

        文件直接放到当前目录；文件夹会在当前目录下建同名目录并递归上传内容。
        同名冲突按 var_dnd_conflict 处理（覆盖 / 跳过 / 每次询问）。
        """
        if not self._alive() or self.busy:
            return
        # 1) 先把本地路径展开成上传计划（纯本地遍历，不碰网络）
        plans, local_errors = _build_upload_plans(paths, self.cwd)
        if not plans:
            messagebox.showwarning("没有可上传的内容",
                                   "这些路径里没有找到可上传的文件。", parent=self)
            return

        # 2) 检测远程同名文件
        fs, cwd = self.fs, self.cwd
        remote_files = [p["remote"] for p in plans if not p["is_dir"]]

        def scan():
            return {r: fs.exists(r) for r in remote_files}

        def after_scan(conflicts_map) -> None:
            clashes = [r for r, exists in conflicts_map.items() if exists]
            mode = self.var_dnd_conflict.get()
            if clashes and mode == "ask":
                sample = clashes[0].rstrip("/").split("/")[-1]
                more = ("\n（还有 %d 个同名文件，同样按此处理）" % (len(clashes) - 1)) if len(clashes) > 1 else ""
                answer = messagebox.askyesnocancel(
                    "同名文件",
                    "有 %d 个文件在服务器上已存在，例如“%s”。%s\n\n"
                    "【是】覆盖全部\n【否】跳过同名文件\n【取消】不上传"
                    % (len(clashes), sample, more),
                    parent=self,
                )
                if answer is None:
                    self._fill_hint_default()
                    return
                mode = "overwrite" if answer else "skip"
            self._run_upload(plans, remote_files, conflicts_map, mode, cwd, local_errors)

        self._submit(scan, after_scan, "正在检查同名文件…")

    def _run_upload(self, plans, remote_files, conflicts_map, mode, cwd, local_errors) -> None:
        fs = self.fs
        # 跳过同名时，把这些文件从计划里剔除
        if mode == "skip":
            plans = [p for p in plans if p["is_dir"] or not conflicts_map.get(p["remote"])]

        state = {"done": 0, "total": sum(1 for p in plans if not p["is_dir"])}
        if state["total"] == 0:
            self.var_hint.set("同名文件已全部跳过，没有上传内容")
            return

        # 上传真正开始前，先弹出模态进度窗（主线程创建）
        self._open_upload_dialog(state["total"])

        def progress(remote, done_n, total_n) -> None:
            # 后台线程只往队列放结构化消息，界面更新交给主线程轮询
            self._results.put(("progress", None, {
                "type": "file", "done": done_n, "total": total_n,
                "file": remote.rstrip("/").split("/")[-1],
            }))

        def progress_bytes(remote, sent, total_bytes) -> None:
            pct = int(sent * 100 / total_bytes) if total_bytes else 0
            self._results.put(("progress", None, {
                "type": "byte", "pct": pct,
                "file": remote.rstrip("/").split("/")[-1],
            }))

        def task():
            result = fs.upload_tree(plans, progress=progress,
                                    progress_bytes=progress_bytes)
            result["entries"] = fs.listdir(cwd)
            return result

        def done(result) -> None:
            self._close_upload_dialog()
            files = result["files"]
            errors = list(result["errors"]) + list(local_errors)
            skipped = state["total"] - files
            msg = "上传完成：%d 个文件" % files
            if result["dirs"]:
                msg += "，新建 %d 个目录" % result["dirs"]
            if skipped > 0:
                msg += "，跳过 %d 个同名" % skipped
            if errors:
                msg += "；%d 项失败" % len(errors)
            self._fill_table(cwd, result["entries"])
            self.var_hint.set(msg)
            if errors:
                detail = "\n".join("• %s：%s" % (p, e) for p, e in errors[:8])
                if len(errors) > 8:
                    detail += "\n… 还有 %d 项" % (len(errors) - 8)
                messagebox.showwarning("部分上传失败", detail, parent=self)

        self._submit(task, done, "正在上传…")

    # ------------------------------------------------------------------ #
    # 删除 ---------------------------------------------------------------- #
    def delete_selected(self) -> None:
        if not self._alive():
            return
        iid, entry = self._selected_entry()
        if iid == PARENT_IID:
            self.var_hint.set("“..”是返回上级用的，不能删除哦～")
            return
        if entry is None:
            messagebox.showinfo("先选一个", "请先在列表里选中要删除的文件或文件夹哦～", parent=self)
            return
        target = join_path(self.cwd, entry.name)

        if entry.is_dir:
            # 先统计内部数量，给用户一个明确的心理准备
            fs = self.fs

            def count():
                return fs.count_tree(target)

            def ask_counts(counts) -> None:
                files, dirs = counts
                if files or dirs:
                    detail = "里面有 %d 个文件、%d 个子文件夹" % (files, dirs)
                    text = ("确定要删除文件夹“%s”吗？\n%s，会连同内容一起永久删除。"
                            "\n\n路径：%s" % (entry.name, detail, target))
                else:
                    text = "确定要删除空文件夹“%s”吗？\n\n路径：%s" % (entry.name, target)
                if messagebox.askyesno("确认删除", text, icon="warning", parent=self):
                    self._do_delete(target, entry)

            self._submit(count, ask_counts, "正在检查文件夹内容…")
        else:
            if messagebox.askyesno("确认删除",
                                   "确定要删除文件“%s”吗？删除后不能恢复。\n\n路径：%s" % (entry.name, target),
                                   icon="warning", parent=self):
                self._do_delete(target, entry)

    def _do_delete(self, target: str, entry) -> None:
        fs = self.fs

        def task():
            fs.delete(target)
            return fs.listdir(self.cwd)

        self._submit(task, lambda entries: self._after_change(entries, "已删除 %s" % entry.name),
                     "正在删除…")

    # ------------------------------------------------------------------ #
    # 关闭
    # ------------------------------------------------------------------ #
    def _on_close(self) -> None:
        self._close_upload_dialog()
        if self.fs is not None:
            try:
                self.fs.close()
            except Exception:
                pass
        self.destroy()


def main() -> None:
    if paramiko is None:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("缺少依赖", "没有找到 paramiko 库，无法连接 SFTP。\n请先安装：pip install paramiko")
        root.destroy()
        return
    window = MainWindow()
    window.mainloop()


if __name__ == "__main__":
    main()