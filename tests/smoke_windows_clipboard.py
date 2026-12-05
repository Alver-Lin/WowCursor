"""Exercise the installed build on the disposable Windows release runner."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
from backend.clipboard import Clip
from backend.platforms.windows_clipboard import (WindowsClipboard, opened, checked, empty_board,
                                                 store_bytes, read_bytes, DIB, HDROP, UNICODE)


def check_native_format(board, clip, fmt):
    assert board.write(clip, board.version()) is not None
    # Republish the native format alone, as an external Windows app would do.
    with opened(write=True):
        raw = read_bytes(fmt)
        checked(empty_board())
        store_bytes(fmt, raw)
    return board.read()


if __name__ == "__main__":
    board = WindowsClipboard()
    text = Clip("text", "第一行\n第二行🙂".encode())
    assert check_native_format(board, text, UNICODE) == text
    image = BytesIO()
    Image.new("RGB", (2, 3), (12, 34, 56)).save(image, "PNG")
    result = check_native_format(board, Clip("png", image.getvalue()), DIB)
    with Image.open(BytesIO(result.data)) as decoded:
        assert decoded.size == (2, 3) and decoded.getpixel((0, 0))[:3] == (12, 34, 56)
    with TemporaryDirectory() as directory:
        files = [Path(directory, name) for name in ("hello.txt", "文件.bin")]
        for path in files:
            path.touch()
        clip = Clip("files", files)
        assert check_native_format(board, clip, HDROP) == clip
