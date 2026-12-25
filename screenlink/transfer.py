from dataclasses import dataclass
import os
from pathlib import Path
import queue
import re
import shutil
import socket
import stat
import tempfile
import threading
import time

from .network import ProtocolError, encode, read_message


CHUNK = 256 * 1024
MAX_FILES = 128
MAX_BYTES = 8 * 1024 ** 3
MAX_TEXT = 128 * 1024


@dataclass(frozen=True)
class Received:
    kind: str
    value: str | tuple[Path, ...]
    directory: Path | None = None
    transfer_id: int = 0

    def discard(self):
        if self.directory is not None:
            shutil.rmtree(self.directory, ignore_errors=True)


@dataclass(frozen=True)
class FileProgress:
    direction: str
    transfer_id: int
    completed: int
    total: int

    @property
    def percent(self):
        return min(99, self.completed * 100 // self.total) if self.total else 0


class ProgressReporter:
    def __init__(self, total, notify):
        self.total = total
        self.completed = 0
        self.notify = notify
        self.last_update = time.monotonic()
        notify(0, total)

    def advance(self, size):
        self.completed += size
        now = time.monotonic()
        if self.completed == self.total or now - self.last_update >= 0.20:
            self.notify(self.completed, self.total)
            self.last_update = now


def portable_name(name):
    if not isinstance(name, str) or not name or len(name) > 255 or any(c in name for c in "/\\\0"):
        raise ProtocolError("收到无效的文件名")
    safe = re.sub(r'[<>:"|?*\x00-\x1f]', '_', name).rstrip(' .')
    if not safe or safe in (".", ".."):
        raise ProtocolError("收到无效的文件名")
    stem = safe.split(".", 1)[0].rstrip().upper()
    if stem in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} or re.fullmatch(r"(?:COM|LPT)[1-9¹²³]", stem):
        safe = "_" + safe
    while len(safe.encode("utf-8")) > 240:
        safe = safe[:-1]
    return safe


def prepare_files(paths):
    if not 0 < len(paths) <= MAX_FILES:
        raise ValueError(f"一次最多共享 {MAX_FILES} 个文件")
    files = []
    for path in paths:
        path = Path(path)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("请复制普通文件，文件夹和链接暂不支持")
        portable_name(path.name)
        files.append((path, info))
    if sum(info.st_size for _, info in files) > MAX_BYTES:
        raise ValueError("一次最多共享 8 GiB 文件")
    return files


def send_files(sock, files, notify):
    progress = ProgressReporter(sum(info.st_size for _, info in files), notify)
    sock.sendall(encode({"type": "files", "files": [
        {"name": path.name, "size": info.st_size} for path, info in files]}))
    for path, info in files:
        with path.open("rb") as stream:
            current = os.fstat(stream.fileno())
            if (not os.path.samestat(info, current) or current.st_size != info.st_size
                    or current.st_mtime_ns != info.st_mtime_ns):
                raise OSError(f"文件已变化：{path.name}")
            remaining = info.st_size
            while remaining:
                data = stream.read(min(remaining, CHUNK))
                if not data:
                    raise OSError(f"文件传输中被截短：{path.name}")
                sock.sendall(data)
                remaining -= len(data)
                progress.advance(len(data))
            if os.fstat(stream.fileno()).st_mtime_ns != info.st_mtime_ns:
                raise OSError(f"文件传输中发生变化：{path.name}")
    sock.sendall(encode({"type": "complete"}))


def receive_files(sock, message, cache, notify, transfer_id):
    manifest = message.get("files")
    if not isinstance(manifest, list) or not 0 < len(manifest) <= MAX_FILES:
        raise ProtocolError("文件数量无效")
    entries = []
    for item in manifest:
        if not isinstance(item, dict):
            raise ProtocolError("文件信息无效")
        name = portable_name(item.get("name"))
        size = item.get("size")
        if type(size) is not int or not 0 <= size <= MAX_BYTES:
            raise ProtocolError("文件大小无效")
        entries.append((name, size))
    total = sum(size for _, size in entries)
    if total > MAX_BYTES:
        raise ProtocolError("文件总大小超过 8 GiB")
    progress = ProgressReporter(total, notify)
    cache.mkdir(parents=True, exist_ok=True)
    if total > shutil.disk_usage(cache).free:
        raise OSError("接收文件的磁盘空间不足")
    directory = Path(tempfile.mkdtemp(prefix="copy-", dir=cache))
    paths = []
    try:
        for index, (name, size) in enumerate(entries):
            folder = directory / str(index)
            folder.mkdir()
            path = folder / name
            with path.open("xb") as output:
                remaining = size
                while remaining:
                    data = sock.recv(min(remaining, CHUNK))
                    if not data:
                        raise EOFError("文件传输中断")
                    output.write(data)
                    remaining -= len(data)
                    progress.advance(len(data))
            paths.append(path)
        if read_message(sock).get("type") != "complete":
            raise ProtocolError("文件传输未完成")
        return Received("files", tuple(paths), directory, transfer_id)
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise


class ClipboardTransfer:
    def __init__(self, connection, cache):
        self.connection = connection
        self.cache = cache
        self.outbox = queue.Queue(maxsize=1)
        self.failed = threading.Event()
        self.sending, self.receiving = connection.clipboard_sockets()

    def start(self):
        for sock, worker in ((self.sending, self._send), (self.receiving, self._receive)):
            threading.Thread(target=self._run, args=(sock, worker), daemon=True).start()

    def offer(self, item):
        if self.failed.is_set():
            self._post("clipboard-status", "剪贴板通道已中断，重新配对后可继续共享")
            return
        try:
            self.outbox.get_nowait()
        except queue.Empty:
            pass
        self.outbox.put_nowait(item)

    def _post(self, event, data):
        self.connection.post(self.connection, event, data)

    def _reporter(self, direction, transfer_id):
        return lambda completed, total: self._post("file-progress", FileProgress(direction, transfer_id, completed, total))

    def _run(self, sock, worker):
        try:
            worker(sock)
        except (OSError, ValueError, EOFError) as error:
            if not self.connection.stopped.is_set() and not self.failed.is_set():
                self.failed.set()
                self._post("file-transfer-aborted", None)
                self._post("clipboard-status", f"剪贴板通道中断，请重新配对。{error}")
                for channel in (self.sending, self.receiving):
                    try:
                        channel.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

    def _send(self, sock):
        transfer_id = 0
        while not self.connection.stopped.is_set() and not self.failed.is_set():
            try:
                kind, value = self.outbox.get(timeout=3)
            except queue.Empty:
                sock.sendall(encode({"type": "ping"}))
                continue
            try:
                if kind == "text":
                    if len(value.encode()) > MAX_TEXT:
                        raise ValueError("文本超过 128 KiB")
                    message = encode({"type": "text", "text": value})
                else:
                    files = prepare_files(value)
            except (OSError, ValueError) as error:
                self._post("clipboard-status", str(error))
                continue
            if kind == "text":
                sock.sendall(message)
            else:
                transfer_id += 1
                send_files(sock, files, self._reporter("send", transfer_id))
                self._post("file-sent", transfer_id)
                self._post("clipboard-status", f"已发送 {len(files)} 个文件")

    def _receive(self, sock):
        transfer_id = 0
        while not self.connection.stopped.is_set() and not self.failed.is_set():
            message = read_message(sock)
            kind = message["type"]
            if kind == "ping":
                continue
            if kind == "text":
                value = message.get("text")
                if not isinstance(value, str) or len(value.encode()) > MAX_TEXT or "\0" in value:
                    raise ProtocolError("剪贴板文本无效")
                self._post("clipboard-item", Received("text", value))
            elif kind == "files":
                transfer_id += 1
                self._post("clipboard-start", None)
                result = receive_files(sock, message, self.cache, self._reporter("receive", transfer_id), transfer_id)
                if self.connection.stopped.is_set():
                    result.discard()
                    return
                self._post("clipboard-item", result)
            else:
                raise ProtocolError("未知的剪贴板消息")
