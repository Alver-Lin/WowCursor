import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager
import io
from pathlib import Path
import struct

from PIL import Image

from ..clipboard import Clip, MAX_BYTES, MAX_FILES


def api(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, args
    return fn


user = C.WinDLL("user32", use_last_error=True)
kernel = C.WinDLL("kernel32", use_last_error=True)
shell = C.WinDLL("shell32", use_last_error=True)
sequence = api(user, "GetClipboardSequenceNumber", W.DWORD)
available = api(user, "IsClipboardFormatAvailable", W.BOOL, W.UINT)
get_data = api(user, "GetClipboardData", W.HANDLE, W.UINT)
set_data = api(user, "SetClipboardData", W.HANDLE, W.UINT, W.HANDLE)
open_board = api(user, "OpenClipboard", W.BOOL, W.HWND)
close_board = api(user, "CloseClipboard", W.BOOL)
empty_board = api(user, "EmptyClipboard", W.BOOL)
register = api(user, "RegisterClipboardFormatW", W.UINT, W.LPCWSTR)
create_window = api(user, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
                    C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID)
destroy_window = api(user, "DestroyWindow", W.BOOL, W.HWND)
alloc = api(kernel, "GlobalAlloc", W.HANDLE, W.UINT, C.c_size_t)
free = api(kernel, "GlobalFree", W.HANDLE, W.HANDLE)
lock = api(kernel, "GlobalLock", C.c_void_p, W.HANDLE)
unlock = api(kernel, "GlobalUnlock", W.BOOL, W.HANDLE)
size_of = api(kernel, "GlobalSize", C.c_size_t, W.HANDLE)
query_file = api(shell, "DragQueryFileW", W.UINT, W.HANDLE, W.UINT, W.LPWSTR, W.UINT)

DIB, UNICODE, HDROP, DIBV5 = 8, 13, 15, 17
PNG = register("PNG")
SYNCED = register("WowCursor.SyncedClipboard")


def checked(value):
    if not value:
        raise C.WinError(C.get_last_error())
    return value


@contextmanager
def opened(write=False):
    # EmptyClipboard requires an actual owner window, on the calling thread.
    window = checked(create_window(0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None)) if write else None
    try:
        checked(open_board(window))
        try:
            yield
        finally:
            close_board()
    finally:
        if window:
            destroy_window(window)


def read_bytes(fmt):
    handle = checked(get_data(fmt))
    size = size_of(handle)
    if size > MAX_BYTES:
        raise ValueError("剪贴板内容超过 128 MiB。")
    ptr = checked(lock(handle))
    try:
        return C.string_at(ptr, size)
    finally:
        unlock(handle)


def store_bytes(fmt, data):
    handle = checked(alloc(0x42, len(data)))  # GMEM_MOVEABLE | GMEM_ZEROINIT
    try:
        dest = checked(lock(handle))
        try:
            C.memmove(dest, data, len(data))
        finally:
            unlock(handle)
        checked(set_data(fmt, handle))
    except BaseException:
        free(handle)
        raise
    # SetClipboardData transfers ownership to Windows.


def convert_image(data, source, target):
    try:
        with Image.open(io.BytesIO(data), formats=[source]) as image:
            if image.width * image.height > 32 * 1024 * 1024:
                raise ValueError("图片尺寸超过剪贴板同步上限。")
            output = io.BytesIO()
            image.convert("RGB" if target == "BMP" else "RGBA").save(output, target)
            return output.getvalue()
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("无法读取剪贴板图片。") from error


class WindowsClipboard:
    def version(self):
        return sequence()

    def read(self):
        with opened():
            if available(SYNCED):
                return None
            if available(HDROP):
                handle = checked(get_data(HDROP))
                count = query_file(handle, 0xffffffff, None, 0)
                if not 1 <= count <= MAX_FILES:
                    raise ValueError("请选择最多 64 个本地文件。")
                paths = []
                for i in range(count):
                    buf = C.create_unicode_buffer(query_file(handle, i, None, 0) + 1)
                    checked(query_file(handle, i, buf, len(buf)))
                    paths.append(Path(buf.value))
                return Clip("files", paths)
            if available(PNG):
                return Clip("png", read_bytes(PNG))
            if available(DIB) or available(DIBV5):
                dib = read_bytes(DIB if available(DIB) else DIBV5)
            elif available(UNICODE):
                raw = read_bytes(UNICODE)
                value = raw[:len(raw) // 2 * 2].decode("utf-16-le", errors="surrogatepass").split("\0", 1)[0]
                return Clip("text", value.replace("\r\n", "\n").encode("utf-8"))
            else:
                return None
        return Clip("png", convert_image(dib, "DIB", "PNG"))

    def write(self, clip, expected):
        if clip.kind == "files":
            names = "\0".join(str(path) for path in clip.data) + "\0\0"
            dropfiles = struct.pack("<IiiII", 20, 0, 0, 0, 1)
            formats = [(HDROP, dropfiles + names.encode("utf-16-le"))]
        elif clip.kind == "png":
            bmp = convert_image(clip.data, "PNG", "BMP")
            formats = [(DIB, bmp[14:]), (PNG, clip.data)]
        else:
            text = clip.data.decode("utf-8").replace("\r\n", "\n").replace("\n", "\r\n")
            formats = [(UNICODE, (text + "\0").encode("utf-16-le"))]
        with opened(write=True):
            if sequence() != expected:
                return None
            checked(empty_board())
            for fmt, data in formats:
                store_bytes(fmt, data)
            store_bytes(SYNCED, b"1")
            revision = sequence()
        return revision
