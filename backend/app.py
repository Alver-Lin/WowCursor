import asyncio
from contextlib import asynccontextmanager
import errno
import os
from pathlib import Path
import platform
import secrets
import ssl
import subprocess
import sys
from threading import Thread
import time
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
import uvicorn
from websockets.exceptions import ConnectionClosed, WebSocketException

from .device_name import device_name_path, load_device_name, normalize_device_name, save_device_name
from .keymap import keymap_path, load_keymap, normalize_keymap, save_keymap
from .platforms import InputMonitoringRequired, create_device
from .relay import PORT, Relay, listener_socket, local_addresses


def _frontend_dir() -> Path:
    candidates = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        exe_dir = Path(sys.executable).resolve().parent
        if meipass:
            candidates.append(Path(meipass) / "frontend")
        candidates.append(exe_dir / "_internal" / "frontend")
        candidates.append(exe_dir / "frontend")
    # Dev layout: <repo>/frontend next to <repo>/backend
    candidates.append(Path(__file__).resolve().parent.parent / "frontend")
    for path in candidates:
        if (path / "index.html").is_file():
            return path
    return candidates[0]


FRONTEND = _frontend_dir()
APP_ICON = Path(__file__).resolve().parent.parent / "packaging" / "icons" / "app.png"
APP_TITLE = "WowCursor"

MAC_PERMISSION_PANES = {
    "accessibility": "com.apple.preference.security?Privacy_Accessibility",
    "input-monitoring": "com.apple.preference.security?Privacy_ListenEvent",
    "clipboard": "com.apple.settings.PrivacySecurity.extension?Privacy_Pasteboard",
    "files": "com.apple.preference.security?Privacy_FilesAndFolders",
    "firewall": "com.apple.Network-Settings.extension?Firewall",
}


class HostRequest(BaseModel):
    port: int = Field(default=PORT, ge=1, le=65535)
    edge: str = "right"


class JoinRequest(BaseModel):
    address: str = Field(max_length=255)
    pairing: str = Field(max_length=160)


class LayoutRequest(BaseModel):
    edge: str
    offset: int = Field(strict=True, ge=-32767, le=32767)
    session: str = Field(min_length=16, max_length=16)


class NameRequest(BaseModel):
    name: str = Field(max_length=256)


class KeymapChord(BaseModel):
    mods: list[str] = Field(default_factory=list, max_length=4)
    key: str = Field(max_length=16)


class KeymapMapping(BaseModel):
    id: str = Field(default="", max_length=32)
    label: str = Field(max_length=40)
    win: KeymapChord
    mac: KeymapChord
    enabled: bool = True


class KeymapRequest(BaseModel):
    mappings: list[KeymapMapping] = Field(default_factory=list, max_length=40)


def create_app(relay, local_token, name_path=None, keymap_file=None):
    if name_path is None:
        name_path = device_name_path()
    if keymap_file is None:
        keymap_file = keymap_path()
    saved_name = load_device_name(name_path)
    if saved_name is not None:
        relay.hostname = saved_name
    relay.update_keymap(load_keymap(keymap_file))

    @asynccontextmanager
    async def lifetime(_app):
        yield
        await relay.stop()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifetime)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
    addresses = []
    addresses_expire_at = -float("inf")
    address_lock = None
    platform_name = {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, platform.system())
    try:
        screen = relay.device_factory().screen()
        local_screen = {"width": screen.width, "height": screen.height}
    except (RuntimeError, OSError):
        local_screen = None
    app.mount("/assets", StaticFiles(directory=FRONTEND), name="assets")

    async def state(*, refresh_addresses=False):
        nonlocal addresses, addresses_expire_at, address_lock
        if address_lock is None:
            address_lock = asyncio.Lock()
        async with address_lock:
            if refresh_addresses or time.monotonic() >= addresses_expire_at:
                addresses = await asyncio.to_thread(local_addresses)
                addresses_expire_at = time.monotonic() + 3
        status = relay.status()
        return {**status, "os": status["os"] or platform_name, "addresses": addresses,
                "screen": status["screen"] or local_screen}

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if request.url.path.startswith("/api/") and request.headers.get("X-WowCursor-Local") != local_token:
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "仅限本机客户端访问。"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'self'; object-src 'none'; frame-ancestors 'none'"
        return response

    @app.get("/", response_class=HTMLResponse)
    async def index():
        return (FRONTEND / "index.html").read_text(encoding="utf-8").replace("__LOCAL_TOKEN__", local_token)

    @app.get("/api/status")
    async def status():
        return await state()

    @app.post("/api/device-name")
    async def rename_device(options: NameRequest):
        name = normalize_device_name(options.name)
        if name is None:
            raise HTTPException(400, "设备名称须为 1 至 80 个字符，且不能包含控制字符。")
        try:
            save_device_name(name_path, name)
        except OSError:
            raise HTTPException(500, "保存设备名称失败，请稍后重试。") from None
        await relay.update_name(name)
        return await state()

    @app.post("/api/keymap")
    async def update_keymap(options: KeymapRequest):
        keymap = normalize_keymap({
            "mappings": [
                {
                    "id": item.id,
                    "label": item.label,
                    "win": {"mods": item.win.mods, "key": item.win.key},
                    "mac": {"mods": item.mac.mods, "key": item.mac.key},
                    "enabled": item.enabled,
                }
                for item in options.mappings
            ],
        })
        if len(keymap["mappings"]) != len(options.mappings):
            raise HTTPException(400, "键盘映射无效：请检查名称与左右快捷键，且快捷键不能重复。")
        try:
            save_keymap(keymap_file, keymap)
        except OSError:
            raise HTTPException(500, "保存键盘映射失败，请稍后重试。") from None
        relay.update_keymap(keymap)
        return await state()

    @app.post("/api/host")
    async def start_host(options: HostRequest):
        try:
            await relay.start_host(options.port, options.edge)
        except InputMonitoringRequired as error:
            raise HTTPException(403, {"code": "input_monitoring_required", "message": str(error)}) from None
        except (ValueError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from None
        except OSError as error:
            in_use = (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", errno.EADDRINUSE))
            if error.errno in in_use or getattr(error, "winerror", None) in in_use:
                raise HTTPException(409, f"端口 {options.port} 已被占用。如果同时打开了多个 WowCursor，请先停止另一个窗口的主控。") from None
            raise HTTPException(409, "无法启动主控。请检查端口是否被占用，或系统输入权限是否已开启。") from None
        return await state(refresh_addresses=True)

    @app.post("/api/permissions/{permission}")
    def open_permission_settings(permission: str):
        if sys.platform == "darwin" and permission in MAC_PERMISSION_PANES:
            pane = MAC_PERMISSION_PANES[permission]
            major_version = int(platform.mac_ver()[0].split(".")[0] or 0)
            if permission == "firewall" and major_version < 13:
                pane = "com.apple.preference.security?Firewall"
            elif permission == "clipboard" and major_version < 15:
                pane = "com.apple.preference.security?Privacy"
            command = ["/usr/bin/open", f"x-apple.systempreferences:{pane}"]
        elif sys.platform == "win32" and permission == "firewall":
            control_panel = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "control.exe"
            command = [str(control_panel), "/name", "Microsoft.WindowsFirewall", "/page", "pageConfigureApps"]
        else:
            raise HTTPException(404, "此系统没有对应的设置入口。")
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            raise HTTPException(503, "无法打开系统设置，请手动前往对应的权限页面。") from None
        return {"opened": True}

    @app.post("/api/join")
    async def join(options: JoinRequest):
        try:
            await relay.start_client(options.address, options.pairing)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from None
        except ConnectionClosed as error:
            code = error.rcvd.code if error.rcvd else None
            messages = {
                4400: "主控无法识别配对请求，请确认两端使用兼容的 WowCursor 版本。",
                4401: "配对码不正确，请重新复制。",
                4409: "主控已有连接，或输入监听需要重新启动。",
            }
            raise HTTPException(409, messages.get(code, "主控提前关闭了连接。")) from None
        except ConnectionRefusedError:
            raise HTTPException(502, "主控端口拒绝连接。请确认主控已启动，并核对其显示的地址和端口。") from None
        except (TimeoutError, asyncio.TimeoutError):
            raise HTTPException(504, "连接主控超时。请检查主控端口是否可达，以及 VPN 或代理的 TUN 模式是否接管了局域网流量。") from None
        except (ssl.SSLError, WebSocketException):
            raise HTTPException(502, "与主控建立安全连接失败。请核对地址和端口，并确认两端使用兼容的 WowCursor 版本。") from None
        except OSError as error:
            code = getattr(error, "winerror", None) or error.errno
            message = "无法连到主控。请检查地址、端口和两台电脑的局域网连接。"
            if code is not None:
                message += f" 系统网络错误码 {code}。"
            raise HTTPException(502, message) from None
        return await state()

    @app.post("/api/layout")
    async def layout(options: LayoutRequest):
        try:
            await relay.update_layout(options.edge, options.offset, options.session)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return await state()

    @app.post("/api/stop")
    async def stop():
        await relay.stop()
        return await state()

    return app


def main():
    import argparse

    parser = argparse.ArgumentParser(description="WowCursor 桌面键鼠共享客户端")
    parser.add_argument("--preview", action="store_true", help="仅启动本机网页预览，用于开发和验收")
    parser.add_argument("--port", type=int, default=0, help="本机界面端口")
    args = parser.parse_args()

    if not (FRONTEND / "index.html").is_file():
        raise FileNotFoundError(f"找不到界面资源: {FRONTEND}")

    relay = Relay(create_device)
    app = create_app(relay, secrets.token_hex(32))
    sock = listener_socket("127.0.0.1", args.port)
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    # Avoid uvicorn ColourizedFormatter, which crashes when stdout is None
    # in windowed PyInstaller builds on Windows.
    log_config = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "default": {"format": "%(levelname)s: %(message)s"},
            "access": {"format": "%(levelname)s: %(message)s"},
        },
        "handlers": {
            "default": {"class": "logging.NullHandler"},
            "access": {"class": "logging.NullHandler"},
        },
        "loggers": {
            "uvicorn": {"handlers": ["default"], "level": "WARNING"},
            "uvicorn.error": {"handlers": ["default"], "level": "WARNING", "propagate": False},
            "uvicorn.access": {"handlers": ["access"], "level": "WARNING", "propagate": False},
        },
    }
    config = uvicorn.Config(
        app,
        log_level="warning",
        access_log=False,
        log_config=log_config,
        timeout_graceful_shutdown=2,
    )
    server = uvicorn.Server(config)
    if args.preview:
        print(url, flush=True)
        server.run(sockets=[sock])
        return

    thread = Thread(target=server.run, kwargs={"sockets": [sock]}, name="wowcursor-api", daemon=True)
    thread.start()
    try:
        for _ in range(150):
            if server.started:
                break
            if not thread.is_alive():
                break
            time.sleep(0.02)
        if not server.started:
            raise RuntimeError("无法启动 WowCursor 本机服务。")
        if sys.platform == "darwin" and getattr(sys, "frozen", False):
            from .platforms.mac import ensure_accessibility

            ensure_accessibility()
        _open_desktop_ui(url)
    finally:
        server.should_exit = True
        thread.join(timeout=6)
        sock.close()


def _windows_icon_file() -> Optional[Path]:
    exe = Path(sys.executable).resolve()
    for candidate in (exe.parent / "app.ico", exe.parent.parent / "app.ico"):
        if candidate.is_file():
            return candidate
    bundled = Path(__file__).resolve().parent.parent / "packaging" / "icons" / "app.ico"
    return bundled if bundled.is_file() else None


def _apply_windows_window_icon(window):
    """Title-bar and taskbar icons. webviewpy has no icon API on Windows."""
    icon_path = _windows_icon_file()
    if icon_path is None:
        return []
    import ctypes
    from ctypes import wintypes

    from webviewpy import webview_native_handle_kind_t

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = wintypes.LPARAM
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.DestroyIcon.argtypes = [wintypes.HICON]
    user32.DestroyIcon.restype = wintypes.BOOL

    hwnd = window.get_native_handle(webview_native_handle_kind_t.WEBVIEW_NATIVE_HANDLE_KIND_UI_WINDOW)
    if not hwnd:
        return []
    image_icon = 1
    load_from_file = 0x10
    wm_seticon = 0x80
    big = user32.LoadImageW(None, str(icon_path), image_icon, 32, 32, load_from_file)
    small = user32.LoadImageW(None, str(icon_path), image_icon, 16, 16, load_from_file)
    handles = [handle for handle in (big, small) if handle]
    targets = [hwnd]
    root = user32.GetAncestor(hwnd, 2)
    if root and root not in targets:
        targets.append(root)
    for target in targets:
        if big:
            user32.SendMessageW(target, wm_seticon, 1, big)
        if small:
            user32.SendMessageW(target, wm_seticon, 0, small)
    return handles


def _destroy_windows_icons(handles):
    if not handles:
        return
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.DestroyIcon.argtypes = [wintypes.HICON]
    user32.DestroyIcon.restype = wintypes.BOOL
    for handle in handles:
        user32.DestroyIcon(handle)


def _open_desktop_ui(url):
    if sys.platform == "win32":
        from webviewpy import Webview, webview_exception, webview_hint_t

        profile = Path(os.environ["LOCALAPPDATA"]) / "WowCursor" / "WebView2"
        os.environ["WEBVIEW2_USER_DATA_FOLDER"] = str(profile)
        try:
            window = Webview()
        except webview_exception as exc:
            raise RuntimeError("无法创建桌面窗口，请检查 Microsoft Edge WebView2 Runtime 的安装。") from exc
        icons = []
        try:
            window.set_title(APP_TITLE)
            window.set_size(820, 650, webview_hint_t.WEBVIEW_HINT_MIN)
            window.set_size(1190, 650)
            icons = _apply_windows_window_icon(window)
            window.navigate(url)
            window.run()
        finally:
            window.destroy()
            _destroy_windows_icons(icons)
        return

    import webview

    webview.create_window(
        APP_TITLE,
        url,
        width=1190,
        height=650,
        min_size=(820, 650),
        background_color="#f8f0e1",
        text_select=True,
    )
    start_kwargs = {}
    if APP_ICON.is_file():
        start_kwargs["icon"] = str(APP_ICON)
    webview.start(**start_kwargs)
