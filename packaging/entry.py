import multiprocessing
import sys
import traceback
from pathlib import Path


class _NullStream:
    def write(self, *_args, **_kwargs):
        return 0

    def flush(self):
        return None

    def isatty(self):
        return False

    def fileno(self):
        raise OSError("no fileno")

    def readable(self):
        return False

    def writable(self):
        return True

    def seekable(self):
        return False


def _ensure_stdio():
    # Windowed PyInstaller builds leave stdout/stderr as None on Windows.
    # uvicorn colourized logging calls isatty() and crashes without this.
    if sys.stdout is None:
        sys.stdout = _NullStream()
    if sys.stderr is None:
        sys.stderr = _NullStream()


def _report_crash(exc: BaseException) -> None:
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    log_path = Path(sys.executable).resolve().with_name("WowCursor-error.log")
    try:
        log_path.write_text(text, encoding="utf-8")
    except OSError:
        log_path = None
    message = f"{exc}"
    if log_path is not None:
        message = f"{message}\n\n详情已写入:\n{log_path}"
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "WowCursor 启动失败", 0x10)
        except Exception:
            print(text, file=sys.stderr)
    else:
        print(text, file=sys.stderr)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    _ensure_stdio()
    try:
        from wowcursor.app import main
        main()
    except SystemExit:
        raise
    except BaseException as exc:
        _report_crash(exc)
        raise SystemExit(1) from exc
