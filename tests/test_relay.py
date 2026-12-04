import asyncio
import unittest

from wowcursor.input import Screen
from wowcursor.relay import Relay, decode_pairing, listener_socket


class Device:
    name = "演示"

    def __init__(self, w, h):
        self.display = Screen(0, 0, w, h)
        self.actions = []

    def screen(self):
        return self.display

    def require_permission(self, capture=False):
        pass

    def start(self, router, fail):
        self.router = router

    def stop(self):
        pass

    def capture(self, *args):
        self.actions.append(("capture", *args))

    def move(self, *args):
        self.actions.append(("move", *args))

    def key(self, *args):
        self.actions.append(("key", *args))

    def button(self, *args):
        self.actions.append(("button", *args))

    def scroll(self, *args):
        self.actions.append(("scroll", *args))


async def until(condition):
    for _ in range(100):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("Condition did not change")


class RelayTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        host_device, client_device = Device(100, 100), Device(200, 50)
        self.host = Relay(lambda: host_device, "controller")
        self.client = Relay(lambda: client_device, "receiver")
        self.host_device, self.client_device = host_device, client_device
        sock = listener_socket("127.0.0.1", 0)
        self.port = sock.getsockname()[1]
        sock.close()
        self.addAsyncCleanup(self.host.stop)
        self.addAsyncCleanup(self.client.stop)
        await self.host.start_host(self.port, "right")

    async def connect(self, code=None):
        await self.client.start_client(f"127.0.0.1:{self.port}", code or self.host.status()["pairing"])

    def enter_remote(self):
        router = self.host.router
        self.assertFalse(router.motion(50, 50, 1, 1))
        self.assertTrue(router.motion(99, 50, 49, 0))
        return router

    async def test_cross_screen_and_disconnect_releases_input(self):
        await self.connect()
        self.assertEqual(self.client.peer["name"], "controller")
        router = self.enter_remote()
        await until(lambda: ("move", 0, 25) in self.client_device.actions)

        router.motion(50, 50, 18, -3)
        router.change("button", 0, True)
        router.change("key", "KeyA", True)
        router.scroll(120, -120)
        await until(lambda: ("scroll", 120, -120) in self.client_device.actions)
        self.assertIn(("move", 18, 22), self.client_device.actions)
        self.assertIn(("button", 0, True), self.client_device.actions)
        self.assertIn(("key", "KeyA", True, False), self.client_device.actions)

        await self.host.stop()
        await until(lambda: self.client.mode == "idle")
        self.assertIn(("button", 0, False), self.client_device.actions)
        self.assertIn(("key", "KeyA", False, False), self.client_device.actions)
        self.assertIn(("capture", False, 91, 47), self.host_device.actions)

    async def test_reverse_edge_returns_to_original_machine(self):
        await self.connect()
        router = self.enter_remote()
        await until(lambda: self.client.status()["active"])
        self.assertTrue(router.motion(50, 50, -5, 0))
        await until(lambda: not self.client.status()["active"])
        self.assertFalse(router.active)
        self.assertIn(("capture", False, 91, 50), self.host_device.actions)
        self.assertFalse(router.motion(99, 50, 8, 0))

    async def test_offset_layout_syncs_and_routes_only_through_the_shared_edge(self):
        await self.connect()
        host_session = self.host.status()["layout_session"]
        client_session = self.client.status()["layout_session"]
        self.assertEqual(self.client.status()["layout"], {"edge": "right", "offset": 25})
        await self.host.update_layout("right", 60, host_session)
        await until(lambda: self.client.status()["layout"]["offset"] == 60)

        router = self.host.router
        self.assertFalse(router.motion(50, 20, 1, 0))
        self.assertFalse(router.motion(99, 20, 49, 0))
        self.assertFalse(router.motion(50, 75, -49, 55))
        self.assertTrue(router.motion(99, 75, 49, 0))
        await until(lambda: ("move", 0, 15) in self.client_device.actions)
        with self.assertRaisesRegex(ValueError, "光标移回主控端"):
            await self.client.update_layout("up", 40, client_session)

        router.motion(50, 50, 5, 30)
        router.motion(50, 50, -8, 0)
        self.assertTrue(router.active)
        router.motion(50, 50, -4, -10)
        self.assertFalse(router.active)
        self.assertIn(("capture", False, 91, 95), self.host_device.actions)

        await self.client.update_layout("up", 40, client_session)
        self.assertEqual(self.host.status()["layout"], {"edge": "up", "offset": 40})
        self.assertEqual(self.client.status()["layout"], self.host.status()["layout"])
        self.assertFalse(router.motion(20, 50, 0, 0))
        self.assertFalse(router.motion(20, 0, 0, -50))
        self.assertFalse(router.motion(70, 50, 50, 50))
        self.assertTrue(router.motion(70, 0, 0, -50))
        await until(lambda: ("move", 30, 49) in self.client_device.actions)

    async def test_layout_updates_require_the_current_connection_and_overlap(self):
        self.assertIsNone(self.host.status()["peer"])
        with self.assertRaisesRegex(ValueError, "连接已变化"):
            await self.host.update_layout("right", 0, "old")
        await self.connect()
        session = self.host.status()["layout_session"]
        with self.assertRaisesRegex(ValueError, "共用一段边缘"):
            await self.host.update_layout("right", 100, session)
        await self.client.stop()
        await until(lambda: self.host.status()["peer"] is None)
        self.assertIsNone(self.host.status()["layout"])
        with self.assertRaisesRegex(ValueError, "连接已变化"):
            await self.host.update_layout("right", 0, session)

    async def test_wrong_certificate_stops_before_pairing(self):
        token, fingerprint = decode_pairing(self.host.status()["pairing"])
        alternate = "0" if fingerprint[0] != "0" else "1"
        with self.assertRaisesRegex(ValueError, "证书指纹不匹配"):
            await self.connect(f"wow1.{token}.{alternate}{fingerprint[1:]}")
        self.assertIsNone(self.host.peer)
        self.assertEqual(self.client.mode, "idle")

    async def test_escape_still_works_and_chord_returns(self):
        await self.connect()
        router = self.enter_remote()
        router.change("key", "Escape", True)
        router.change("key", "Escape", False)
        await until(lambda: ("key", "Escape", False, False) in self.client_device.actions)
        self.assertTrue(router.active)
        router.change("key", "ControlLeft", True)
        router.change("key", "AltLeft", True)
        router.change("key", "Escape", True)
        await until(lambda: not self.client.status()["active"])
        self.assertFalse(router.active)
        self.assertTrue(router.change("key", "ControlLeft", False))
        self.assertTrue(router.change("key", "AltLeft", False))
        self.assertTrue(router.change("key", "Escape", False))


if __name__ == "__main__":
    unittest.main()
