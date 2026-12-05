import asyncio
import base64
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.clipboard import CHUNK, MAX_BYTES, MAX_FILE_BYTES, Clip, ClipboardSession, Incoming, validate_items
from backend.relay import Relay, listener_socket
from test_relay import Device, until


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z9DwHwAGAAJ/IQJzOwAAAABJRU5ErkJggg==")


class MemoryBoard:
    def __init__(self):
        self.count = 0
        self.value = None
        self.busy = 0

    def version(self):
        return self.count

    def copy(self, value):
        self.count += 1
        self.value = value
        return self.count

    def read(self):
        return self.value

    def write(self, value, expected):
        if self.busy:
            self.busy -= 1
            raise OSError("busy")
        if expected == self.count:
            return self.copy(value)
        return None


class ClipboardRelayTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.boards = [MemoryBoard(), MemoryBoard()]
        self.relays = []
        for board, os_name in zip(self.boards, ("Windows", "macOS")):
            device = Device(100, 100)
            device.name = os_name
            device.clipboard = lambda board=board: board
            self.relays.append(Relay(lambda device=device: device, os_name))
        self.host, self.client = self.relays
        self.addAsyncCleanup(self.host.stop)
        self.addAsyncCleanup(self.client.stop)
        with listener_socket("127.0.0.1", 0) as sock:
            self.port = sock.getsockname()[1]
        await self.host.start_host(self.port, "right")
        self.boards[0].copy(Clip("text", b"before pairing"))
        await self.connect()

    async def connect(self):
        await self.client.start_client(f"127.0.0.1:{self.port}", self.host.status()["pairing"])

    async def test_text_images_and_files_in_both_directions(self):
        self.assertIsNone(self.boards[1].value)
        with TemporaryDirectory() as tmp:
            paths = [Path(tmp, "空文件.txt"), Path(tmp, "复制 多块.bin")]
            paths[0].touch()
            paths[1].write_bytes(bytes(range(256)) * 600)
            text = Clip("text", ("中文🙂\n" * 10000).encode())
            for src, dst in (self.boards, self.boards[::-1]):
                for value in (text, Clip("png", PNG), Clip("files", paths)):
                    dst.busy = 1
                    previous = dst.count
                    src.copy(value)
                    await until(lambda: dst.count != previous)
                    if value.kind == "files":
                        self.assertEqual(dst.value.kind, "files")
                        self.assertEqual([p.name for p in dst.value.data], [p.name for p in paths])
                        self.assertNotEqual(dst.value.data, paths)
                        self.assertEqual([p.read_bytes() for p in dst.value.data], [p.read_bytes() for p in paths])
                    else:
                        self.assertEqual(dst.value, value)
            counts = [b.count for b in self.boards]
            await asyncio.sleep(0.30)
            self.assertEqual(counts, [b.count for b in self.boards])
            await self.client.stop()
            await until(lambda: self.host.peer is None)
            self.assertEqual(self.boards[0].value.data[1].read_bytes(), paths[1].read_bytes())
            self.boards[1].copy(Clip("text", b"while disconnected"))
            await self.connect()
            await asyncio.sleep(0.22)
            self.assertEqual(self.boards[0].value.kind, "files")
        for relay in self.relays:
            relay.clipboard_files.cleanup()

    async def test_windows_shortcuts_copy_and_paste_on_mac(self):
        windows, mac = self.boards
        windows_text = Clip("text", "从 Windows 复制".encode())
        mac_text = Clip("text", "从 Mac 复制".encode())
        pasted = []
        receiver = self.client.receiver

        def native_key(key, down, repeat):
            if down and "MetaLeft" in receiver.keys:
                if key == "KeyV":
                    pasted.append(mac.value)
                elif key == "KeyC":
                    mac.copy(mac_text)

        receiver.device.key = native_key
        windows.copy(windows_text)
        await until(lambda: mac.value == windows_text)
        router = self.host.router
        self.assertFalse(router.motion(50, 50, 1, 0))
        self.assertTrue(router.motion(99, 50, 49, 0))
        router.change("key", "ControlLeft", True)
        for letter in ("KeyA", "KeyV", "KeyC"):
            router.change("key", letter, True)
            router.change("key", letter, False)
        router.change("key", "ControlLeft", False)
        await until(lambda: windows.value == mac_text)
        self.assertEqual(pasted, [windows_text])
        self.assertFalse(receiver.keys)

    async def test_concurrent_copies_converge(self):
        for i, board in enumerate(self.boards):
            board.copy(Clip("text", str(i).encode()))
        await until(lambda: self.boards[0].value == self.boards[1].value)

    async def test_oversized_files_report_error_and_allow_retry(self):
        sender, receiver = self.boards
        with TemporaryDirectory() as tmp:
            path = Path(tmp, "video.mp4")
            path.write_bytes(b"too large")
            with patch("backend.clipboard.MAX_FILE_BYTES", 8):
                sender.copy(Clip("files", [path]))
                await until(lambda: self.host.status()["clipboard_error"] is not None)
            self.assertIn("文件传输失败", self.host.status()["clipboard_error"])
            self.assertIn("1 GiB", self.host.status()["clipboard_error"])
            self.assertIsNone(receiver.value)
            self.assertIsNotNone(self.host.peer)

        retry = Clip("text", b"retry")
        sender.copy(retry)
        await until(lambda: receiver.value == retry and self.host.status()["clipboard_error"] is None)


class ClipboardTransferTest(unittest.IsolatedAsyncioTestCase):
    def test_manifest_validation(self):
        for name in ("../x", "..", "/x", "C:boot", "a\\b", "a\x00b", "NUL.txt", "trail."):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_items("files", [{"name": name, "size": 0}])
        with self.assertRaises(ValueError):
            validate_items("files", [{"name": name, "size": 0} for name in ("É", "e\u0301")])

    def test_file_batch_has_a_separate_byte_limit(self):
        items = [{"name": "video.mp4", "size": MAX_FILE_BYTES - 1}, {"name": "notes.txt", "size": 1}]
        validate_items("files", items)
        items[1]["size"] += 1
        with self.assertRaisesRegex(ValueError, "1 GiB"):
            Incoming("files", items)
        for kind in ("text", "png"):
            with self.subTest(kind=kind):
                validate_items(kind, [{"size": MAX_BYTES}])
                with self.assertRaisesRegex(ValueError, "128 MiB"):
                    Incoming(kind, [{"size": MAX_BYTES + 1}])

    def test_incomplete_files_removed(self):
        transfer = Incoming("files", [{"name": "data", "size": CHUNK}])
        directory = Path(transfer.directory.name)
        try:
            transfer.append(0, b"partial")
            with self.assertRaises(ValueError):
                transfer.finish()
        finally:
            transfer.close()
        self.assertFalse(directory.exists())

    async def test_local_copy_during_transfer_wins(self):
        board = MemoryBoard()
        sync = ClipboardSession(board, True, None, None, lambda message: None)
        packet = {"type": "clipboard", "seq": 1}
        await sync.receive({**packet, "action": "start", "kind": "text", "items": [{"size": 3}]})
        await sync.receive({**packet, "action": "data", "index": 0, "data": "YWJj"})
        board.copy(Clip("text", b"newer"))
        await sync.receive({**packet, "action": "end"})
        self.assertEqual(board.value, Clip("text", b"newer"))


@unittest.skipUnless(platform.system() == "Darwin", "requires AppKit")
class MacPasteboardTest(unittest.TestCase):
    def test_native_round_trips(self):
        from AppKit import NSBitmapImageRep, NSPasteboard, NSPasteboardTypeTIFF
        from Foundation import NSData
        from backend.platforms.mac_clipboard import MacClipboard
        native = NSPasteboard.pasteboardWithUniqueName()
        self.addCleanup(native.releaseGlobally)
        board = MacClipboard(native)
        with TemporaryDirectory() as tmp:
            paths = [Path(tmp, name) for name in ("例子.png", "空.txt")]
            for p in paths:
                p.touch()
            for clip in (Clip("text", "A\n文字🙂".encode()), Clip("png", PNG), Clip("files", paths)):
                version = board.version()
                self.assertEqual(board.write(clip, version), board.version())
                self.assertEqual(board.read(), clip)
                self.assertIsNone(board.write(Clip("text", b"stale"), version))
        image = NSBitmapImageRep.imageRepWithData_(NSData.dataWithBytes_length_(PNG, len(PNG)))
        native.clearContents()
        self.assertTrue(native.setData_forType_(image.TIFFRepresentation(), NSPasteboardTypeTIFF))
        result = board.read()
        self.assertEqual(result.kind, "png")
        self.assertTrue(result.data.startswith(b"\x89PNG"))
