import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import platform
import secrets
import shutil
import subprocess
import sys
from threading import Thread
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
import uvicorn
from websockets.exceptions import ConnectionClosed, WebSocketException

from .platforms import create_device
from .relay import PORT, Relay, listener_socket, local_addresses


def _ui_dir() -> Path:
    candidates = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        exe_dir = Path(sys.executable).resolve().parent
        if meipass:
            candidates.append(Path(meipass) / "ui")
        candidates.append(exe_dir / "_internal" / "ui")
        candidates.append(exe_dir / "ui")
    candidates.append(Path(__file__).resolve().parent / "ui")
    for path in candidates:
        if (path / "index.html").is_file():
            return path
    return candidates[0]


UI = _ui_dir()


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


def create_app(relay, local_token):
    @asynccontextmanager
    async def lifetime(_app):
        yield
        await relay.stop()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifetime)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
    addresses = local_addresses()
    platform_name = {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, platform.system())
    try:
        screen = relay.device_factory().screen()
        local_screen = {"width": screen.width, "height": screen.height}
    except (RuntimeError, OSError):
        local_screen = None
    app.mount("/assets", StaticFiles(directory=UI), name="assets")

    def state():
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
        return (UI / "index.html").read_text(encoding="utf-8").replace("__LOCAL_TOKEN__", local_token)

    @app.get("/api/status")
    async def status():
        return state()

    @app.post("/api/host")
    async def start_host(options: HostRequest):
        try:
            await relay.start_host(options.port, options.edge)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from None
        except OSError:
            raise HTTPException(409, "无法启动主控。请检查端口是否被占用，或系统输入权限是否已开启。") from None
        return state()

    @app.post("/api/join")
    async def join(options: JoinRequest):
        try:
            await relay.start_client(options.address, options.pairing)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from None
        except ConnectionClosed as error:
            code = error.rcvd.code if error.rcvd else None
            messages = {4401: "配对码不正确，请重新复制。", 4409: "主控已有连接，或输入监听需要重新启动。"}
            raise HTTPException(409, messages.get(code, "主控提前关闭了连接。")) from None
        except (OSError, asyncio.TimeoutError, WebSocketException):
            raise HTTPException(502, "无法连接主控，请检查地址、端口和两台电脑的局域网连接。") from None
        return state()

    @app.post("/api/layout")
    async def layout(options: LayoutRequest):
        try:
            await relay.update_layout(options.edge, options.offset, options.session)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return state()

    @app.post("/api/stop")
    async def stop():
        await relay.stop()
        return state()

    return app


def main():
    import argparse

    parser = argparse.ArgumentParser(description="WowCursor 桌面键鼠共享客户端")
    parser.add_argument("--preview", action="store_true", help="仅启动本机网页预览，用于开发和验收")
    parser.add_argument("--port", type=int, default=0, help="本机界面端口")
    args = parser.parse_args()

    if not (UI / "index.html").is_file():
        raise FileNotFoundError(f"找不到界面资源: {UI}")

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
        _open_desktop_ui(url)
    finally:
        server.should_exit = True
        thread.join(timeout=6)
        sock.close()


def _first_existing(*paths):
    for path in paths:
        if path and Path(path).is_file():
            return str(path)
    return None


def _windows_browser():
    local = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    program_files_x86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    return _first_existing(
        shutil.which("msedge"),
        f"{program_files_x86}\\Microsoft\\Edge\\Application\\msedge.exe",
        f"{program_files}\\Microsoft\\Edge\\Application\\msedge.exe",
        f"{local}\\Microsoft\\Edge\\Application\\msedge.exe",
        shutil.which("chrome"),
        f"{program_files}\\Google\\Chrome\\Application\\chrome.exe",
        f"{program_files_x86}\\Google\\Chrome\\Application\\chrome.exe",
        f"{local}\\Google\\Chrome\\Application\\chrome.exe",
    )


def _open_desktop_ui(url):
    # Frozen Windows builds skip pythonnet/pywebview: ZIP downloads get Mark of
    # the Web, which blocks Python.Runtime.dll and crashes clr import.
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        browser = _windows_browser()
        if not browser:
            raise RuntimeError("未找到 Microsoft Edge 或 Chrome，请安装后重试。")
        process = subprocess.Popen(
            [browser, f"--app={url}", "--window-size=1190,650", "--disable-features=TranslateUI"],
            close_fds=True,
        )
        process.wait()
        return

    import webview

    webview.create_window(
        "WowCursor",
        url,
        width=1190,
        height=650,
        min_size=(820, 650),
        background_color="#f8f0e1",
        text_select=True,
    )
    webview.start()