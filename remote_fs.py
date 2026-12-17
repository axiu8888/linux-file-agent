# -*- coding: utf-8 -*-
"""
remote_fs.py —— 基于 SFTP 的 Linux 远程文件操作

只负责"连接 / 列目录 / 新建 / 删除"这些后台动作，不依赖任何界面代码，
方便单独测试、复用，也方便以后加上传下载功能。

依赖：paramiko
"""

from __future__ import annotations

import posixpath
import re
import shlex
import stat as stat_mod
import time
from dataclasses import dataclass
from typing import List, Optional

import paramiko


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #
@dataclass
class RemoteEntry:
    """远程目录里的一个条目（文件 / 文件夹 / 链接）。"""

    name: str
    is_dir: bool
    is_link: bool = False
    size: Optional[int] = None
    mtime: Optional[float] = None
    mode: Optional[int] = None
    btime: Optional[float] = None       # 创建时间（秒），服务器提供时才有
    btime_text: Optional[str] = None   # 创建时间原始文本，如 stat 的 %w 输出
    uid: Optional[int] = None
    gid: Optional[int] = None

    # ---- 展示用的格式化 ---- #
    def type_text(self) -> str:
        if self.is_dir:
            return "文件夹"
        if self.is_link:
            return "符号链接"
        return "文件"

    def size_text(self) -> str:
        if self.is_dir:
            return "-"
        return human_size(self.size)

    def created_text(self) -> str:
        if self.btime_text:
            return self.btime_text
        return _format_time(self.btime)

    def modified_text(self) -> str:
        return _format_time(self.mtime)

    def latest_time_text(self) -> str:
        """创建时间 / 修改时间取较新（较大）的那个显示。

        两边都会先转成可比较的时间戳：btime/btime_text 是创建时间，
        mtime 是修改时间；哪个更新就用哪个。都拿不到时显示 '-'。
        """
        candidates: list[tuple[float, str]] = []
        if self.mtime:
            candidates.append((float(self.mtime), _format_time(self.mtime)))
        if self.btime:
            candidates.append((float(self.btime), _format_time(self.btime)))
        if self.btime_text:
            ts = _text_to_epoch(self.btime_text)
            if ts is not None:
                candidates.append((ts, self.btime_text))
        if not candidates:
            return "-"
        return max(candidates, key=lambda item: item[0])[1]

    def perm_text(self) -> str:
        if self.mode is None:
            return "-"
        return format_permissions(self.mode)


def _text_to_epoch(text: Optional[str]) -> Optional[float]:
    """把 'YYYY-MM-DD HH:MM:SS' 文本转成本地时间戳，失败返回 None。"""
    if not text:
        return None
    try:
        return time.mktime(time.strptime(text[:19], "%Y-%m-%d %H:%M:%S"))
    except (ValueError, OverflowError, OSError):
        return None


def _format_time(value: Optional[float]) -> str:
    if not value:
        return "-"
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value))
    except (OverflowError, OSError, ValueError):
        return "-"


# SFTP 协议标准属性里没有创建时间；这几类是常见服务器会放在扩展属性里的键名
_CREATION_KEYS = (
    b"creation_time", b"birthtime", b"btime", b"crtime",
    b"creation-time", b"openssh.com/creation-time",
)
_CREATION_NAMES = {k.lower() for k in _CREATION_KEYS} | {k.replace(b"_", b"-") for k in _CREATION_KEYS}


def _ext_creation_value(attr) -> Optional[bytes]:
    """从扩展属性里找创建时间。

    注意：paramiko 解析扩展属性时把 key/value 读反了（其 _unpack 的求值顺序问题），
    所以键和值两边都认一下，免得真实服务器返回了时间却取不到。
    """
    raw_map = getattr(attr, "attr", {}) or {}
    for key, value in raw_map.items():
        for side, other in ((key, value), (value, key)):
            name = side.lower() if isinstance(side, bytes) else str(side).lower().encode()
            name = name.replace(b"_", b"-")
            if name in _CREATION_NAMES:
                return other
    return None


def _parse_ext_time(raw) -> tuple[Optional[float], Optional[str]]:
    """把扩展属性里的创建时间转成 (秒, 展示文本)。识别不了就返回原文。"""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    raw = (raw or "").strip()
    if not raw or raw in ("-", "?"):
        return None, None
    if re.fullmatch(r"\d{9,20}", raw):
        number = int(raw)
        if number > 10 ** 14:          # Windows FILETIME（1601 年起，100ns 为单位）
            number = (number - 116444736000000000) / 10 ** 7
        try:
            return float(number), None
        except (OverflowError, ValueError):
            return None, raw[:19]
    if len(raw) >= 19 and raw[4] == "-" and raw[7] == "-":
        return None, raw[:19]
    return None, raw[:19]



def human_size(size: Optional[int]) -> str:
    if size is None:
        return "-"
    if size < 1024:
        return "%d B" % size
    units = ["KB", "MB", "GB", "TB", "PB"]
    value = float(size)
    for unit in units:
        value /= 1024.0
        if value < 1024.0 or unit == units[-1]:
            return ("%.1f %s" % (value, unit)) if value < 100 else ("%.0f %s" % (value, unit))
    return "%d B" % size


def format_permissions(mode: int) -> str:
    """把 st_mode 转成 drwxr-xr-x / -rw-r--r-- 形式（首字符是类型位）。"""
    chars = ["d" if stat_mod.S_ISDIR(mode) else
             "l" if stat_mod.S_ISLNK(mode) else
             "c" if stat_mod.S_ISCHR(mode) else
             "b" if stat_mod.S_ISBLK(mode) else
             "p" if stat_mod.S_ISFIFO(mode) else "-"]
    for shift in (6, 3, 0):
        bits = (mode >> shift) & 0o7
        chars.append("r" if bits & 0o4 else "-")
        chars.append("w" if bits & 0o2 else "-")
        chars.append("x" if bits & 0o1 else "-")
    return "".join(chars)


def normalize_dir(path: str) -> str:
    """统一成绝对 POSIX 路径。"""
    path = (path or "/").strip()
    if not path:
        return "/"
    if not path.startswith("/"):
        path = "/" + path
    path = posixpath.normpath(path)
    return "/" if path == "." else path


def join_path(base: str, name: str) -> str:
    base = normalize_dir(base)
    if base == "/":
        return "/" + name
    return posixpath.join(base, name)


def parent_path(path: str) -> str:
    path = normalize_dir(path)
    if path == "/":
        return "/"
    parent = posixpath.dirname(path)
    return parent or "/"


# --------------------------------------------------------------------------- #
# 连接与操作
# --------------------------------------------------------------------------- #
class RemoteFS:
    """一次 SFTP 会话的封装。所有方法失败会抛出原始异常，由上层翻译成提示。"""

    def __init__(self, host: str, port: int = 22, username: str = "",
                 password: str = "", timeout: int = 15):
        self.host = host
        self.port = int(port or 22)
        self.username = username
        self.password = password
        self.timeout = timeout
        self._client: Optional[paramiko.SSHClient] = None
        self._sftp: Optional[paramiko.SFTPClient] = None
        # 服务器能不能用 exec 补创建时间，第一次失败后就不再尝试，避免每次列目录都卡
        self._birthtime_probe_done = False

    # ---------------- 连接管理 ---------------- #
    @property
    def connected(self) -> bool:
        return self._sftp is not None and self._client is not None

    def connect(self) -> "RemoteFS":
        self.close()
        client = paramiko.SSHClient()
        # 首次连接自动记录主机指纹（内网工具，避免每次都问）
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(
                hostname=self.host,
                port=self.port,
                username=self.username,
                password=self.password,
                timeout=self.timeout,
                banner_timeout=self.timeout + 5,
                auth_timeout=self.timeout + 5,
                allow_agent=False,
                look_for_keys=False,
            )
            sftp = client.open_sftp()
            try:
                sftp.get_channel().settimeout(max(self.timeout, 20))
            except Exception:
                pass
        except Exception:
            try:
                client.close()
            except Exception:
                pass
            raise
        self._client = client
        self._sftp = sftp
        self._birthtime_probe_done = False
        return self

    def close(self) -> None:
        sftp, client = self._sftp, self._client
        self._sftp = None
        self._client = None
        for obj in (sftp, client):
            if obj is None:
                continue
            try:
                obj.close()
            except Exception:
                pass

    def _require(self) -> paramiko.SFTPClient:
        if self._sftp is None:
            raise paramiko.SSHException("尚未连接到服务器")
        return self._sftp

    # ---------------- 读取 ---------------- #
    def home_dir(self) -> str:
        sftp = self._require()
        try:
            return normalize_dir(sftp.normalize("."))
        except Exception:
            return "/"

    def listdir(self, path: str) -> List[RemoteEntry]:
        """列出目录内容。只取属性，不读取任何文件内容。"""
        sftp = self._require()
        path = normalize_dir(path)
        attrs = sftp.listdir_attr(path)
        entries: List[RemoteEntry] = []
        for attr in attrs:
            name = attr.filename
            if name in (".", ".."):
                continue
            mode = attr.st_mode or 0
            is_link = stat_mod.S_ISLNK(mode)
            is_dir = stat_mod.S_ISDIR(mode)
            size = attr.st_size
            mtime = attr.st_mtime
            btime, btime_text = None, None
            # 先看看服务器有没有在扩展属性里直接给创建时间
            raw_time = _ext_creation_value(attr)
            if raw_time is not None:
                btime, btime_text = _parse_ext_time(raw_time)
            if is_link:
                # 链接多指向目录时，跟上目标类型，体验更接近资源管理器
                try:
                    target = sftp.stat(join_path(path, name))
                    is_dir = stat_mod.S_ISDIR(target.st_mode or 0)
                    size = target.st_size if target.st_size is not None else size
                    mtime = target.st_mtime or mtime
                except Exception:
                    is_dir = False
            entries.append(RemoteEntry(
                name=name, is_dir=is_dir, is_link=is_link, size=size,
                mtime=mtime, mode=mode, btime=btime, btime_text=btime_text,
                uid=getattr(attr, "st_uid", None), gid=getattr(attr, "st_gid", None),
            ))
        entries.sort(key=lambda e: (not e.is_dir, e.name.lower()))
        self._fill_birthtimes(entries)
        return entries

    def _fill_birthtimes(self, entries: List[RemoteEntry]) -> None:
        """
        创建时间兜底：SFTP 标准属性没有这个字段，试着用一条 stat 命令批量补上。
        服务器不支持 exec / 命令格式不同 / 文件系统不给创建时间时，保持 "-"，绝不报错。
        """
        if self._birthtime_probe_done or self._client is None:
            return
        # 名字里带制表符或换行无法用 stat 的分隔符解析，跳过这几个即可
        todo = [e for e in entries
                if e.btime is None and e.btime_text is None
                and not any(c in e.name for c in ("\t", "\n", "\r"))]
        if not todo:
            return
        try:
            transport = self._client.get_transport()
            if transport is None or not transport.is_active():
                return
            for start in range(0, min(len(todo), 600), 100):
                chunk = todo[start:start + 100]
                names = " ".join(shlex.quote(e.name) for e in chunk)
                # \t / \n 是 GNU stat 自己识别的转义，输出用 tab 分隔名字和创建时间
                command = "stat -c '%n\t%w\n' -- " + names
                channel = transport.open_session()
                channel.settimeout(3)
                try:
                    channel.exec_command(command)
                    data_chunks = []
                    while True:
                        data = channel.recv(65536)
                        if not data:
                            break
                        data_chunks.append(data)
                        if sum(map(len, data_chunks)) > 2_000_000:
                            break
                finally:
                    channel.close()
                output = b"".join(data_chunks).decode("utf-8", "replace")
                found = {}
                for line in output.splitlines():
                    if "\t" not in line:
                        continue
                    filename, raw = line.split("\t", 1)
                    found[filename] = raw.strip()
                if not found:
                    self._birthtime_probe_done = True
                    return
                for entry in chunk:
                    raw = found.get(entry.name, "")
                    if raw and raw not in ("-", "?"):
                        entry.btime_text = raw[:19] if len(raw) >= 19 and raw[4] == "-" else raw
        except Exception:
            # 一次不支持就记下来，后面的目录不再尝试
            self._birthtime_probe_done = True

    def exists(self, path: str) -> bool:
        sftp = self._require()
        try:
            sftp.lstat(path)
            return True
        except OSError:
            return False

    def count_tree(self, path: str, limit: int = 5000) -> tuple:
        """粗略统计目录下文件与子目录数量，用于删除前的提醒。"""
        sftp = self._require()
        files = dirs = 0
        stack = [normalize_dir(path)]
        while stack and files + dirs < limit:
            current = stack.pop()
            try:
                items = sftp.listdir_attr(current)
            except Exception:
                continue
            for item in items:
                mode = item.st_mode or 0
                if stat_mod.S_ISDIR(mode) and not stat_mod.S_ISLNK(mode):
                    dirs += 1
                    stack.append(join_path(current, item.filename))
                else:
                    files += 1
        return files, dirs

    # ---------------- 新建 ---------------- #
    def mkdir(self, path: str) -> None:
        self._require().mkdir(path)

    def create_empty_file(self, path: str) -> None:
        sftp = self._require()
        handle = sftp.open(path, "wb")
        handle.close()

    # ---------------- 上传 ---------------- #
    def is_dir(self, path: str) -> bool:
        sftp = self._require()
        try:
            return stat_mod.S_ISDIR(sftp.stat(path).st_mode or 0)
        except OSError:
            return False

    def ensure_remote_dir(self, path: str, created: Optional[List[str]] = None) -> None:
        """递归创建远程目录（类似 mkdir -p），已存在的层会跳过。

        created 若传入，会把本次实际新建的目录追加进去，方便回滚。
        """
        sftp = self._require()
        path = normalize_dir(path)
        if path == "/":
            return
        parts = [p for p in path.split("/") if p]
        current = ""
        for part in parts:
            current = ("/" + part) if not current else (current + "/" + part)
            try:
                mode = sftp.stat(current).st_mode or 0
                if not stat_mod.S_ISDIR(mode):
                    raise NotADirectoryError("路径上有同名文件：%s" % current)
            except IOError:
                sftp.mkdir(current)
                if created is not None:
                    created.append(current)

    def upload_file(self, local_path: str, remote_path: str,
                    callback=None) -> None:
        """上传单个文件。callback(sent, total) 会被 paramiko 周期性调用。"""
        sftp = self._require()
        sftp.put(local_path, remote_path, callback=callback)

    def upload_tree(self, plans: List[dict], progress=None,
                    progress_bytes=None) -> dict:
        """按计划批量上传。

        plans: 每项 {"local": 本地路径, "remote": 远程完整路径,
                    "is_dir": bool}
          - is_dir=True 的项表示要创建的远程目录（本地对应文件夹本身）
          - is_dir=False 的项是待上传文件
        progress(remote, done, total): 每个文件上传完成后回调。
        progress_bytes(remote, sent, total_bytes): 文件传输中的字节进度，
            已在这里按 1%% 粒度节流（同一百分比只回调一次）。

        返回 {"files": 成功数, "dirs": 新建目录数, "errors": [(路径, 原因)...]}
        """
        sftp = self._require()
        created_dirs: List[str] = []
        files_done = 0
        errors: List[tuple] = []
        file_plans = [p for p in plans if not p["is_dir"]]
        total = len(file_plans)

        # 先把所有目录层级建好（含每个文件所在的父目录）
        dir_targets = [p["remote"] for p in plans if p["is_dir"]]
        dir_targets += [parent_path(p["remote"]) for p in file_plans]
        for d in dir_targets:
            try:
                self.ensure_remote_dir(d, created_dirs)
            except Exception as exc:
                errors.append((d, str(exc)))

        for index, plan in enumerate(file_plans, 1):
            local, remote = plan["local"], plan["remote"]
            # 按 1% 粒度节流字节回调，避免频繁跨线程堆消息
            last_pct = [-1]

            def byte_cb(sent, total_bytes, _remote=remote, _last=last_pct):
                if progress_bytes is None or not total_bytes:
                    return
                pct = int(sent * 100 / total_bytes)
                if pct > _last[0]:
                    _last[0] = pct
                    progress_bytes(_remote, sent, total_bytes)

            try:
                self.upload_file(local, remote,
                                 callback=byte_cb if progress_bytes else None)
                files_done += 1
            except Exception as exc:
                errors.append((local, str(exc)))
            if progress is not None:
                progress(remote, index, total)
        return {"files": files_done, "dirs": len(created_dirs), "errors": errors}

    # ---------------- 删除 ---------------- #
    def delete(self, path: str) -> None:
        """文件直接删；文件夹（含内容）递归删除。"""
        sftp = self._require()
        st = sftp.lstat(path)
        mode = st.st_mode or 0
        if stat_mod.S_ISDIR(mode) and not stat_mod.S_ISLNK(mode):
            self._rmtree(sftp, path)
        else:
            sftp.remove(path)

    def _rmtree(self, sftp: paramiko.SFTPClient, path: str) -> None:
        for item in sftp.listdir_attr(path):
            child = join_path(path, item.filename)
            mode = item.st_mode or 0
            if stat_mod.S_ISDIR(mode) and not stat_mod.S_ISLNK(mode):
                self._rmtree(sftp, child)
            else:
                sftp.remove(child)
        sftp.rmdir(path)