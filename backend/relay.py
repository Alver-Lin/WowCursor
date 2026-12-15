import asyncio
from collections import deque
from datetime import datetime, timedelta, timezone
import hashlib
from hmac import compare_digest
import json
import logging
from pathlib import Path
import secrets
import socket
import ssl
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import uvicorn
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from .clipboard import ClipboardSession, FRAME_LIMIT
from .device_name import normalize_device_name
from .input import Receiver, Router, Screen
from .keymap import DEFAULT_KEYMAP, ChordMapper, enabled_mappings, normalize_keymap
from .platforms.keys import WIN


PORT = 24810
EDGES = {"left", "right", "up", "down"}
OS_NAMES = {"macOS", "Windows", "演示"}
API_VERSION = 1


def local_addresses():
    addresses = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            addresses.add(probe.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addresses.add(info[4][0])
    except OSError:
        pass
    return sorted(address for address in addresses if not address.startswith("127."))


def listener_socket(host, port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, port))
        sock.listen()
        return sock
    except OSError:
        sock.close()
        raise


def make_identity(directory):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "WowCursor")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    cert_path = Path(directory) / "certificate.pem"
    key_path = Path(directory) / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.touch(mode=0o600)
    key_path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ))
    return cert_path, key_path, cert.fingerprint(hashes.SHA256()).hex()


def parse_address(address):
    try:
        parsed = urlsplit("//" + address.strip())
        if parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment or not parsed.hostname:
            raise ValueError
        host = parsed.hostname
        if any(char.isspace() for char in host):
            raise ValueError
        port = parsed.port if parsed.port is not None else PORT
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise ValueError("请输入主控的局域网地址，例如 192.168.1.20:24810。") from None
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def decode_pairing(code):
    pieces = code.strip().split(".")
    if len(pieces) == 3 and pieces[0] == "wow1":
        token, fingerprint = pieces[1:]
        if (len(token) == 48 and len(fingerprint) == 64
                and all(char in "0123456789abcdef" for char in token + fingerprint)):
            return token, fingerprint
    raise ValueError("配对码格式有误，请在主控客户端重新复制。")


def peer_info(message):
    if not isinstance(message, dict):
        raise ValueError("主控与被控的协议版本不一致。")
    width, height = message.get("width"), message.get("height")
    name, os_name = message.get("name"), message.get("os")
    if (message.get("version") != API_VERSION or not isinstance(name, str) or not 1 <= len(name) <= 80
            or os_name not in OS_NAMES or any(type(size) is not int or not 1 <= size <= 32768 for size in (width, height))):
        raise ValueError("设备信息无效或客户端版本不一致。")
    return {"name": name, "os": os_name, "width": width, "height": height}


def peer_screen(peer):
    return Screen(0, 0, peer["width"], peer["height"])


def screen_layout(host, client, edge, offset=None):
    if not isinstance(edge, str) or edge not in EDGES:
        raise ValueError("屏幕方向无效。")
    if edge in ("left", "right"):
        host_length, client_length = host.height, client.height
    else:
        host_length, client_length = host.width, client.width
    if offset is None:
        offset = (host_length - client_length) // 2
    if type(offset) is not int or not -client_length < offset < host_length:
        raise ValueError("请让两块屏幕共用一段边缘。")
    return {"edge": edge, "offset": offset}


def wire_input(message):
    if not isinstance(message, dict):
        raise ValueError("输入消息格式无效。")
    kind = message.get("type")
    if kind in ("enter", "move", "scroll"):
        if all(type(message.get(axis)) is int and abs(message[axis]) <= 32768 for axis in ("x", "y")):
            return message
    elif kind == "leave":
        return message
    elif kind == "key":
        if isinstance(message.get("key"), str) and message["key"] in WIN and type(message.get("down")) is bool:
            return message
    elif kind == "button":
        if type(message.get("button")) is int and 0 <= message["button"] <= 4 and type(message.get("down")) is bool:
            return message
    raise ValueError("输入消息格式无效。")


class Outbox:
    def __init__(self):
        self.pending = deque()
        self.ready = asyncio.Event()
        self.closed = False

    def put(self, message):
        if self.closed:
            return
        if message["type"] == "move" and self.pending and self.pending[-1]["type"] == "move":
            self.pending[-1] = message
        elif len(self.pending) >= 512:
            self.close()
        else:
            self.pending.append(message)
        self.ready.set()

    def close(self):
        self.closed = True
        self.ready.set()

    async def get(self):
        while not self.closed:
            if self.pending:
                return self.pending.popleft()
            self.ready.clear()
            await self.ready.wait()
        return None


class Relay:
    def __init__(self, device_factory, hostname=None, keymap=None):
        self.device_factory = device_factory
        self.hostname = (hostname or socket.gethostname().split(".")[0])[:80] or "WowCursor"
        self.os_name = None
        self.mode = "idle"
        self.peer = None
        self.error = None
        self.device = None
        self.router = None
        self.receiver = None
        self.loop = None
        self.outbox = None
        self.port = PORT
        self.edge = "right"
        self.layout = None
        self.layout_session = None
        self.layout_updates = False
        self.name_updates = False
        self.layout_reply = None
        self.server = None
        self.server_task = None
        self.identity = None
        self.token = None
        self.fingerprint = None
        self.connection = None
        self.connection_task = None
        self.operation = asyncio.Lock()
        self.keymap = normalize_keymap(keymap if keymap is not None else DEFAULT_KEYMAP)
        self.enabled_keymap = enabled_mappings(self.keymap)
        self.key_mapper = ChordMapper()
        self.clipboard_notice = None
        self.clipboard_error = None
        self.clipboard_files = None

    def status(self):
        active = bool((self.router and self.router.active) or (self.receiver and self.receiver.active))
        display = self.router or self.receiver
        screen = display.screen if display else None
        return {
            "mode": self.mode, "peer": self.peer, "error": self.error, "active": active,
            "port": self.port, "edge": self.edge, "name": self.hostname, "os": self.os_name,
            "screen": {"width": screen.width, "height": screen.height} if screen else None,
            "layout": self.layout, "layout_session": self.layout_session,
            "clipboard_notice": self.clipboard_notice, "clipboard_error": self.clipboard_error,
            "layout_editable": bool(self.layout_session and (self.mode == "host" or self.layout_updates)),
            "pairing": f"wow1.{self.token}.{self.fingerprint}" if self.token else None,
            "keymap": {
                "mappings": [dict(item) for item in self.keymap.get("mappings", [])],
            },
        }

    def update_keymap(self, keymap):
        self.keymap = normalize_keymap(keymap)
        self.enabled_keymap = enabled_mappings(self.keymap)
        return {
            "mappings": [dict(item) for item in self.keymap.get("mappings", [])],
        }

    def _info(self, device, screen):
        supports_clipboard = hasattr(device, "clipboard")
        return {"version": API_VERSION, "name": self.hostname, "os": device.name,
                "width": screen.width, "height": screen.height,
                "clipboard_v1": supports_clipboard, "clipboard_large_files": supports_clipboard}

    def _retain_clipboard_files(self, directory):
        previous, self.clipboard_files = self.clipboard_files, directory
        if previous:
            try:
                previous.cleanup()
            except OSError:
                # Explorer can still be finishing a paste from the previous batch.
                logging.getLogger(__name__).warning("Previous clipboard files are still in use.")

    def _clipboard_notice(self, message, *, is_error=False):
        self.clipboard_notice = None if is_error else message
        self.clipboard_error = message if is_error else None

    def _clipboard_session(self, device, handshake, host, send):
        if handshake.get("clipboard_v1") is True and hasattr(device, "clipboard"):
            return ClipboardSession(device.clipboard(), host, send,
                                    self._retain_clipboard_files, self._clipboard_notice,
                                    peer_supports_large_files=handshake.get("clipboard_large_files") is True)
        self._clipboard_notice("两端都更新 WowCursor 后即可同步剪贴板。")
        return None

    async def update_name(self, name):
        async with self.operation:
            self.hostname = name
            if not self.name_updates:
                return
            message = {"type": "name", "name": name}
            if self.mode == "host" and self.outbox:
                self.outbox.put(message)
            elif self.mode == "client" and self.connection:
                try:
                    await self.connection.send(json.dumps(message))
                except ConnectionClosed:
                    pass

    def _update_peer_name(self, message):
        name = normalize_device_name(message.get("name"))
        if name is not None and self.peer is not None:
            self.peer = {**self.peer, "name": name}

    async def start_host(self, port, edge):
        async with self.operation:
            if self.mode != "idle":
                raise ValueError("请先断开当前连接。")
            if edge not in EDGES or not 1 <= port <= 65535:
                raise ValueError("屏幕方向或端口无效。")
            self.error = None
            self.loop = asyncio.get_running_loop()
            device = self.device_factory()
            device.require_permission(capture=True)
            sock = listener_socket("0.0.0.0", port)
            try:
                self.identity = TemporaryDirectory(prefix="wowcursor-tls-")
                cert, key, self.fingerprint = make_identity(self.identity.name)
                self.token = secrets.token_hex(24)
                self.device = device
                self.router = Router(device.screen(), device.capture, self._send)
                device.start(self.router, self._capture_failed)
                lan = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
                lan.add_api_websocket_route("/share/v1", self._accept)
                config = uvicorn.Config(
                    lan, ssl_certfile=str(cert), ssl_keyfile=str(key),
                    # Uvicorn's default TLSv1 cipher group omits the AES-GCM suites
                    # that modern OpenSSL clients offer when negotiating TLS 1.2.
                    ssl_ciphers="ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-ECDSA-AES128-GCM-SHA256",
                    ws="websockets-sansio",
                    ws_max_size=FRAME_LIMIT, ws_ping_interval=3, ws_ping_timeout=3,
                    log_level="warning", access_log=False, timeout_graceful_shutdown=1,
                )
                self.server = uvicorn.Server(config)
                self.port, self.edge, self.os_name = port, edge, device.name
                self.mode = "host"
                self.server_task = asyncio.create_task(self.server.serve(sockets=[sock]))
                for _ in range(150):
                    if self.server.started:
                        return
                    if self.server_task.done():
                        break
                    await asyncio.sleep(0.02)
                raise RuntimeError("启动安全连接服务失败。")
            except (Exception, asyncio.CancelledError):
                await self._stop()
                sock.close()
                raise

    def _apply_host_layout(self, edge, offset, request=None):
        router = self.router
        if self.mode != "host" or not self.layout_session or not self.outbox or self.outbox.closed:
            raise ValueError("请先连接另一台电脑。")
        with router.lock:
            if router.active:
                raise ValueError("请先将光标移回主控端，再调整屏幕布局。")
            if router.target is None:
                raise ValueError("请先连接另一台电脑。")
            layout = screen_layout(router.screen, router.target, edge, offset)
            router.attach(router.target, layout["edge"], layout["offset"])
        self.edge, self.layout = edge, layout
        if self.layout_updates:
            self.outbox.put({"type": "layout", **layout, "request": request})

    async def update_layout(self, edge, offset, session):
        if not self.layout_session or session != self.layout_session:
            raise ValueError("连接已变化，请重新打开屏幕布局。")
        if self.mode == "host":
            self._apply_host_layout(edge, offset)
            return
        if self.mode != "client" or not self.layout_updates:
            raise ValueError("当前连接无法从受控端调整布局。")
        if self.layout_reply:
            raise ValueError("正在应用布局，请稍候。")

        layout = screen_layout(peer_screen(self.peer), self.receiver.screen, edge, offset)
        request = secrets.token_hex(8)
        reply = asyncio.get_running_loop().create_future()
        self.layout_reply = request, reply
        try:
            await self.connection.send(json.dumps({"type": "layout", **layout, "request": request}))
            error = await asyncio.wait_for(reply, 4)
            if error:
                raise ValueError(error)
        except (ConnectionClosed, asyncio.TimeoutError):
            raise ValueError("未收到主控确认，请检查连接后重试。") from None
        finally:
            if self.layout_reply == (request, reply):
                self.layout_reply = None
            if not reply.done():
                reply.cancel()

    def _clear_layout(self):
        self._clipboard_notice(None)
        self.layout = self.layout_session = None
        self.layout_updates = False
        self.name_updates = False
        if self.layout_reply:
            _, reply = self.layout_reply
            self.layout_reply = None
            if not reply.done():
                reply.set_result("连接已断开，请重新连接后调整布局。")

    def _send(self, message):
        outbox = self.outbox
        if not outbox:
            return
        peer = self.peer or {}
        messages = self.key_mapper.translate(
            message,
            self.os_name,
            peer.get("os"),
            self.enabled_keymap,
        )
        for mapped in messages:
            self.loop.call_soon_threadsafe(outbox.put, mapped)

    def _capture_failed(self):
        self.loop.call_soon_threadsafe(self._end_capture)

    def _end_capture(self):
        self.error = "系统输入监听中断，已将控制权交回本机。请重新启动主控。"
        if self.router:
            self.router.detach()
        if self.outbox:
            self.outbox.close()

    async def _accept(self, ws: WebSocket):
        await ws.accept()
        outbox = None
        try:
            hello = json.loads(await asyncio.wait_for(ws.receive_text(), 4))
            if not isinstance(hello, dict) or self.token is None:
                await ws.close(code=4401)
                return
            token = hello.get("token")
            if not isinstance(token, str) or not token.isascii() or not compare_digest(token, self.token):
                await ws.close(code=4401)
                return
            if self.mode != "host" or self.error or self.outbox is not None:
                await ws.close(code=4409)
                return
            peer = peer_info(hello)
            target = peer_screen(peer)
            layout = screen_layout(self.router.screen, target, self.edge)
            outbox = self.outbox = Outbox()
            self.name_updates = hello.get("name_updates") is True
            reply = {**self._info(self.device, self.router.screen),
                     "layout_updates": True, "name_updates": True, "layout": layout}
            if peer["os"] == "macOS" and hasattr(self.device, "wheel_scroll_lines"):
                reply["wheel_scroll_lines"] = self.device.wheel_scroll_lines()
            await ws.send_json(reply)
            if self.mode != "host" or outbox.closed:
                return
            self.router.attach(target, layout["edge"], layout["offset"])
            self.peer = peer
            self.layout = layout
            self.layout_session = secrets.token_hex(8)
            self.layout_updates = hello.get("layout_updates") is True

            clipboard = self._clipboard_session(self.device, hello, True, ws.send_json)

            async def writer():
                while True:
                    message = await outbox.get()
                    if message is None:
                        return
                    await ws.send_json(message)

            async def reader():
                if not (self.layout_updates or self.name_updates or clipboard):
                    await ws.receive()
                    return
                while True:
                    message = json.loads(await ws.receive_text())
                    if not isinstance(message, dict):
                        return
                    kind = message.get("type")
                    if clipboard and kind == "clipboard":
                        await clipboard.receive(message)
                        continue
                    if self.name_updates and kind == "name":
                        self._update_peer_name(message)
                        continue
                    if not self.layout_updates or kind != "layout":
                        return
                    request = message.get("request")
                    if not isinstance(request, str) or len(request) != 16:
                        return
                    try:
                        if type(message.get("offset")) is not int:
                            raise ValueError("屏幕偏移无效。")
                        self._apply_host_layout(message.get("edge"), message["offset"], request)
                    except ValueError as error:
                        outbox.put({"type": "layout", "request": request, "error": str(error)})

            tasks = [asyncio.create_task(writer()), asyncio.create_task(reader())]
            if clipboard:
                tasks.append(asyncio.create_task(clipboard.watch()))
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                if clipboard:
                    clipboard.discard()
            try:
                await ws.close()
            except (RuntimeError, OSError, WebSocketDisconnect):
                pass
        except (ValueError, TypeError, asyncio.TimeoutError):
            await ws.close(code=4400)
        except (RuntimeError, OSError, WebSocketDisconnect):
            pass
        finally:
            if outbox is not None and self.outbox is outbox:
                self.router.detach()
                self.outbox = None
                self.peer = None
                self._clear_layout()

    async def start_client(self, address, code):
        async with self.operation:
            if self.mode != "idle":
                raise ValueError("请先断开当前连接。")
            target = parse_address(address)
            token, fingerprint = decode_pairing(code)
            self.error = None
            device = self.device_factory()
            device.require_permission()
            receiver = Receiver(device)
            self.mode = "joining"
            session = None
            try:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
                session = await connect(
                    f"wss://{target}/share/v1", ssl=context, proxy=None, open_timeout=5,
                    max_size=FRAME_LIMIT, ping_interval=3, ping_timeout=3, close_timeout=1,
                )
                cert = session.transport.get_extra_info("ssl_object").getpeercert(binary_form=True)
                if not compare_digest(hashlib.sha256(cert).hexdigest(), fingerprint):
                    raise ValueError("证书指纹不匹配，请核对主控地址并重新复制配对码。")
                await session.send(json.dumps({**self._info(device, receiver.screen),
                                               "token": token, "layout_updates": True, "name_updates": True}))
                try:
                    reply = json.loads(await asyncio.wait_for(session.recv(), 5))
                except asyncio.TimeoutError:
                    raise ValueError("已连到主控，但主控未及时回应配对请求。请重启主控并重新复制配对码。") from None
                peer = peer_info(reply)
                if peer["os"] == "Windows" and hasattr(device, "set_host_scroll_lines"):
                    device.set_host_scroll_lines(reply.get("wheel_scroll_lines"))
                updates = reply.get("layout_updates") is True
                layout = reply.get("layout") if updates else {"edge": "right"}
                if not isinstance(layout, dict):
                    raise ValueError("主控发送的屏幕布局无效。")
                self.layout = screen_layout(peer_screen(peer), receiver.screen, layout.get("edge"), layout.get("offset"))
                self.layout_updates = updates
                self.name_updates = reply.get("name_updates") is True
                self.layout_session = secrets.token_hex(8)
                self.peer = peer
                self.device, self.receiver, self.connection = device, receiver, session
                self.os_name = device.name
                self.mode = "client"

                async def send_message(message):
                    await session.send(json.dumps(message, ensure_ascii=False))

                clipboard = self._clipboard_session(device, reply, False, send_message)
                self.connection_task = asyncio.create_task(self._receive(session, receiver, clipboard))
            except (Exception, asyncio.CancelledError):
                self.mode = "idle"
                if session is not None:
                    await session.close()
                raise

    async def _receive(self, session, receiver, clipboard):
        watcher = asyncio.create_task(clipboard.watch()) if clipboard else None
        try:
            async for payload in session:
                message = json.loads(payload)
                kind = message.get("type") if isinstance(message, dict) else None
                if clipboard and kind == "clipboard":
                    await clipboard.receive(message)
                elif self.name_updates and kind == "name":
                    self._update_peer_name(message)
                elif self.layout_updates and kind == "layout":
                    error = message.get("error")
                    if not isinstance(error, str):
                        if type(message.get("offset")) is not int:
                            raise ValueError("主控发送的屏幕布局无效。")
                        self.layout = screen_layout(peer_screen(self.peer), receiver.screen,
                                                    message.get("edge"), message["offset"])
                    if self.layout_reply:
                        request, reply = self.layout_reply
                        if message.get("request") == request and not reply.done():
                            reply.set_result(error if isinstance(error, str) else None)
                else:
                    receiver.apply(wire_input(message))
        except ConnectionClosed:
            self.error = "与主控的连接已中断。"
        except (ValueError, RuntimeError, OSError) as error:
            self.error = str(error)
        finally:
            if watcher:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
                clipboard.discard()
            try:
                receiver.release()
            except (RuntimeError, OSError) as error:
                self.error = str(error)
            await session.close()
            if self.connection is session:
                self.connection = self.receiver = self.device = None
                self.peer = None
                self._clear_layout()
                self.mode = "idle"

    async def stop(self):
        async with self.operation:
            self.error = None
            await self._stop()

    async def _stop(self):
        self.mode = "stopping"
        if self.router:
            self.router.detach()
        if self.outbox:
            self.outbox.close()
        if self.connection_task:
            self.connection_task.cancel()
            await asyncio.gather(self.connection_task, return_exceptions=True)
        if self.connection:
            await self.connection.close()
        if self.server:
            self.server.should_exit = True
        if self.server_task:
            await asyncio.gather(self.server_task, return_exceptions=True)
        if self.device and self.router:
            self.device.stop()
        if self.identity:
            self.identity.cleanup()
        self.server = self.server_task = self.identity = None
        self.connection = self.connection_task = self.receiver = None
        self.device = self.router = self.outbox = self.peer = None
        self.key_mapper.reset()
        self._clear_layout()
        self.token = self.fingerprint = None
        self.mode = "idle"
