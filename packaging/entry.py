import os
import multiprocessing
import sys
import traceback
from pathlib import Path

# This file is the Windows installer entry point, not a source checkout.
os.environ["WOWCURSOR_RELEASE"] = "1"


def _ensure_stdio():
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _report_crash(exc: BaseException) -> None:
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    if sys.platform == "win32":
        directory = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "WowCursor" / "Logs"
    else:
        directory = Path.home() / "Library" / "Logs" / "WowCursor"
    log_path = directory / "startup.log"
    try:
        directory.mkdir(parents=True, exist_ok=True)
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
        if sys.argv[1:] == ["--check-tls"]:
            import ssl

            ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            raise SystemExit(0)

        from backend.app import main
        main()
    except SystemExit:
        raise
    except BaseException as exc:
        _report_crash(exc)
        raise SystemExit(1) from exc
