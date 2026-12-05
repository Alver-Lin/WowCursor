"""Session-scoped clipboard sharing over an authenticated relay connection."""
import asyncio
import base64
from dataclasses import dataclass
import io
from pathlib import Path, PureWindowsPath
import stat
from tempfile import TemporaryDirectory
from typing import Union
import unicodedata


CHUNK = 48 * 1024
FRAME_LIMIT = 2 * CHUNK
MAX_BYTES = 128 * 1024 * 1024
MAX_FILE_BYTES = 1024 * 1024 * 1024
MAX_FILES = 64
POLL_INTERVAL = 0.10


@dataclass
class Clip:
    kind: str  # text (UTF-8 bytes), png (bytes), or files (local paths)
    data: Union[bytes, list[Path]]


def validate_items(kind, items):
    if kind not in ("text", "png", "files") or not isinstance(items, list) or not 1 <= len(items) <= MAX_FILES:
        raise ValueError("剪贴板内容格式无效，单次最多可复制 64 个文件。")
    if kind != "files" and len(items) != 1:
        raise ValueError("剪贴板内容格式无效。")
    total = 0
    names = set()
    for item in items:
        if not isinstance(item, dict) or type(item.get("size")) is not int or item["size"] < 0:
            raise ValueError("剪贴板内容大小无效。")
        total += item["size"]
        if kind == "files":
            name = item.get("name")
            if (not isinstance(name, str) or not name or len(name.encode("utf-8")) > 255
                    or name.endswith((" ", ".")) or PureWindowsPath(name).is_reserved()
                    or any(c in '<>:"/\\|?*' or ord(c) < 32 for c in name)):
                raise ValueError("文件名无法在两台电脑上使用。")
            key = unicodedata.normalize("NFC", name).casefold()
            if key in names:
                raise ValueError("请选择名称不同的文件。")
            names.add(key)
    if kind == "files":
        if total > MAX_FILE_BYTES:
            raise ValueError("文件传输失败。所选文件总大小超过 1 GiB，请减小文件或分批复制。")
    elif total > MAX_BYTES:
        raise ValueError("单次剪贴板同步上限为 128 MiB。")


def describe(clip):
    items = []
    if clip.kind == "files":
        for path in clip.data:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError("请选择普通文件。如需复制文件夹，请先压缩。")
            items.append({"name": path.name, "size": info.st_size})
    else:
        items.append({"size": len(clip.data)})
    validate_items(clip.kind, items)
    return items


class Incoming:
    def __init__(self, kind, items):
        validate_items(kind, items)
        self.kind = kind
        self.sizes = [item["size"] for item in items]
        self.directory = TemporaryDirectory(prefix="WowCursor-") if kind == "files" else None
        self.paths = [Path(self.directory.name) / item["name"] for item in items] if self.directory else []
        self.buffer = io.BytesIO()
        self.index = 0
        self.received = 0
        self.file = None

    def append(self, index, data):
        if type(index) is not int or not self.index <= index < len(self.sizes):
            raise ValueError("剪贴板数据顺序无效。")
        while self.index < index:
            self.finish_item()
        if len(data) > CHUNK or self.received + len(data) > self.sizes[index]:
            raise ValueError("剪贴板数据超过声明大小。")
        if self.directory and self.file is None:
            self.file = self.paths[index].open("xb")
        (self.file or self.buffer).write(data)
        self.received += len(data)

    def finish_item(self):
        if self.received != self.sizes[self.index]:
            raise ValueError("剪贴板数据传输不完整。")
        if self.file:
            self.file.close()
            self.file = None
        elif self.directory:
            self.paths[self.index].touch(exist_ok=False)
        self.index += 1
        self.received = 0

    def finish(self):
        while self.index < len(self.sizes):
            self.finish_item()
        return Clip(self.kind, self.paths if self.directory else self.buffer.getvalue())

    def close(self):
        if self.file:
            self.file.close()
        if self.directory:
            self.directory.cleanup()
        self.buffer.close()


class ClipboardSession:
    def __init__(self, board, host, send, retain_files, notice, *, peer_supports_large_files=True):
        self.board = board
        self.host = host
        self.send = send
        self.retain_files = retain_files
        self.notice = notice
        self.peer_supports_large_files = peer_supports_large_files
        self.seen = board.version()
        self.latest = (0, False)
        self.incoming = None
        self.lock = asyncio.Lock()

    def discard(self):
        if self.incoming:
            self.incoming.close()
            self.incoming = None

    async def watch(self):
        while True:
            try:
                async with self.lock:
                    revision = self.board.version()
                    clip = None
                    if revision != self.seen:
                        try:
                            clip = await asyncio.to_thread(self.board.read)
                        except ValueError:
                            self.seen = revision
                            self.discard()
                            raise
                        if self.board.version() != revision:
                            continue
                        self.seen = revision
                        self.latest = (self.latest[0] + 1, self.host)
                        self.discard()
                if clip:
                    await self.publish(clip, self.latest, revision)
            except OSError:
                # A clipboard owner can briefly hold the native clipboard open.
                self.notice("剪贴板暂时无法访问，请检查文件或系统剪贴板。", is_error=True)
            except ValueError as error:
                self.notice(str(error), is_error=True)
            await asyncio.sleep(POLL_INTERVAL)

    async def publish(self, clip, stamp, revision):
        items = await asyncio.to_thread(describe, clip)
        if stamp != self.latest:
            return
        if clip.kind == "files" and not self.peer_supports_large_files:
            if sum(item["size"] for item in items) > MAX_BYTES:
                raise ValueError("文件传输失败。对端单次最多接收 128 MiB，请更新对端 WowCursor 或减小本次传输的文件总大小。")

        async def packet(action, **fields):
            await self.send({"type": "clipboard", "action": action, "seq": stamp[0], **fields})

        await packet("start", kind=clip.kind, items=items)
        self.notice("正在发送剪贴板内容…")
        try:
            for i, item in enumerate(items):
                source = clip.data[i].open("rb") if clip.kind == "files" else io.BytesIO(clip.data)
                with source as stream:
                    remaining = item["size"]
                    while remaining:
                        if stamp != self.latest or revision != self.board.version():
                            await packet("cancel")
                            if stamp == self.latest:
                                self.notice(None)
                            return
                        data = await asyncio.to_thread(stream.read, min(CHUNK, remaining))
                        if not data:
                            raise ValueError("传输期间文件大小发生变化，请重新复制。")
                        await packet("data", index=i, data=base64.b64encode(data).decode("ascii"))
                        remaining -= len(data)
        except (OSError, ValueError):
            await packet("cancel")
            raise
        await packet("end")
        if stamp == self.latest:
            self.notice(None)

    async def receive(self, message):
        seq = message.get("seq")
        if type(seq) is not int or not 0 < seq < 2**63:
            raise ValueError("剪贴板消息序号无效。")
        stamp = (seq, not self.host)
        action = message.get("action")
        try:
            if action == "start" and stamp > self.latest:
                async with self.lock:
                    if stamp <= self.latest:
                        return
                    # A new local copy awaiting the poll takes precedence.
                    if self.board.version() != self.seen:
                        self.latest = stamp
                        self.discard()
                        return
                    self.discard()
                    self.latest = stamp
                    self.incoming = Incoming(message.get("kind"), message.get("items"))
                    self.notice("正在接收剪贴板内容，完成后即可粘贴…")
            elif stamp == self.latest and self.incoming:
                if action == "data":
                    encoded = message.get("data")
                    if not isinstance(encoded, str) or len(encoded) > 4 * CHUNK // 3:
                        raise ValueError("剪贴板数据块无效。")
                    self.incoming.append(message.get("index"), base64.b64decode(encoded, validate=True))
                elif action == "end":
                    # Once a native write starts, finish transferring ownership of its
                    # files even if the network disconnects on this exact frame.
                    commit = asyncio.create_task(self.commit(stamp))
                    try:
                        await asyncio.shield(commit)
                    except asyncio.CancelledError:
                        await commit
                        raise
                elif action == "cancel":
                    self.discard()
                    self.notice(None)
        except (ValueError, OSError) as error:
            self.discard()
            self.notice(str(error) if isinstance(error, ValueError) else "剪贴板写入失败，请重新复制。",
                        is_error=True)

    async def commit(self, stamp):
        async with self.lock:
            transfer = self.incoming
            if not transfer or self.latest != stamp:
                return
            try:
                if self.board.version() != self.seen:
                    return
                clip = transfer.finish()
                for attempt in range(5):
                    try:
                        revision = await asyncio.to_thread(self.board.write, clip, self.seen)
                        break
                    except OSError:
                        if attempt == 4:
                            raise
                        await asyncio.sleep(0.04)
                if revision is not None:
                    self.seen = revision
                    if transfer.directory:
                        self.retain_files(transfer.directory)
                        transfer.directory = None
                self.notice(None)
            finally:
                self.discard()
