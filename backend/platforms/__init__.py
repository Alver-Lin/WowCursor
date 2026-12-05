import sys


class InputMonitoringRequired(RuntimeError):
    """macOS denied permission to listen for local keyboard and mouse events."""


def create_device():
    if sys.platform == "darwin":
        from .mac import MacDevice
        return MacDevice()
    if sys.platform == "win32":
        from .windows import WindowsDevice
        return WindowsDevice()
    raise RuntimeError("当前系统只支持界面预览。键鼠共享需要 macOS 或 Windows。")
