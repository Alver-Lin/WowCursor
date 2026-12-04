import multiprocessing
import sys
import traceback
from pathlib import Path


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
    try:
        from wowcursor.app import main
        main()
    except SystemExit:
        raise
    except BaseException as exc:
        _report_crash(exc)
        raise SystemExit(1) from exc
