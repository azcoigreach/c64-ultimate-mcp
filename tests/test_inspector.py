"""Run the exact ASGI app in-process. No sockets or physical C64 required."""
import asyncio
from datetime import datetime
import os
import unittest
from unittest.mock import patch

import httpx

import inspector_server
import reu
from test_reu import FakeReader

ORIGIN = "http://127.0.0.1:6464"
HEADERS = {"Origin": ORIGIN, "X-REU-Inspector": "1"}


@patch.dict(os.environ, {"C64_REU_READER": "1"})
class Inspector(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        session = patch.object(reu, "MACHINE", reu.MachineSession())
        session.start()
        self.addCleanup(session.stop)
        self.fake = FakeReader()
        self.app = inspector_server.application(6464, self.fake.get, self.fake.put)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url=ORIGIN)
        self.addAsyncCleanup(self.client.aclose)

    async def test_api_matches_mcp(self):
        html = await self.client.get("/")
        self.assertIn("connect-src 'self'", html.text)
        self.assertIn("no-store", html.headers["cache-control"])
        for address in ["00FF00", "010000", "01FF00"]:
            response = await self.client.post("/api/page/"+address, headers=HEADERS)
            self.assertEqual(response.status_code, 200)
            reply = response.json()
            expected = await reu.execute("reu_read", dict(source="reader", address=address, length=256),
                                         self.fake.get, self.fake.put)
            self.assertEqual({k: reply[k] for k in expected}, expected)
            self.assertEqual(reply["capacity_bytes"], 131072)
            self.assertTrue(reply["connected"])
            self.assertIsNotNone(datetime.fromisoformat(reply["captured_at"]).tzinfo)

    async def test_trace_endpoint(self):
        await self.client.post("/api/page/010000", headers=HEADERS)
        log = (await self.client.post("/api/trace", headers=HEADERS)).json()
        self.assertEqual(log["events"][0]["address"], "010000")
        self.assertEqual((await self.client.post("/api/trace")).status_code, 403)
        self.assertEqual((await self.client.get("/api/trace")).status_code, 405)

    async def test_no_foreign_requests_or_writes(self):
        path = "/api/page/000000"
        for headers in ({}, {"Origin": ORIGIN}, {**HEADERS, "Origin": "https://example.org"},
                        {**HEADERS, "Host": "example.org"}):
            self.assertEqual((await self.client.post(path, headers=headers)).status_code, 403)
        for address in ["000001", "1000000", "00", "zz0000", "020000"]:
            reply = await self.client.post("/api/page/"+address, headers=HEADERS)
            self.assertGreaterEqual(reply.status_code, 400)
            self.assertNotIn("data", reply.json())
        self.assertEqual((await self.client.put(path, headers=HEADERS)).status_code, 405)
        self.assertEqual((await self.client.get("/.env")).status_code, 404)
        self.assertEqual(self.fake.writes, [])

    async def test_short_reply(self):
        self.fake.mode = "short"
        reply = await self.client.post("/api/page/000000", headers=HEADERS)
        self.assertEqual(reply.status_code, 503)
        self.assertFalse(reply.json()["connected"])
        self.assertNotIn("data", reply.json())

    async def test_disconnect_cancels_waiting_read(self):
        async with reu.MACHINE.lock:
            async def receive():
                return {"type": "http.disconnect"}

            async def send(event):
                if event["type"] == "http.response.start":
                    self.assertEqual(event["status"], 499)

            scope = dict(type="http", method="POST", path="/api/page/000000",
                         headers=[(b"host", b"127.0.0.1:6464"), (b"origin", ORIGIN.encode()),
                                  (b"x-reu-inspector", b"1")])
            await asyncio.wait_for(self.app(scope, receive, send), 2)
        await asyncio.sleep(0)
        self.assertEqual(self.fake.writes, [])

    def test_single_owner_across_accounts_and_ports(self):
        # Exercise the binding contract even where real sockets are disabled.
        bound = set()

        class ExclusiveSocket:
            def __enter__(self):
                self.address = None
                return self

            def setsockopt(self, level, option, value):
                import socket
                if option != getattr(socket, "SO_EXCLUSIVEADDRUSE", None):
                    raise AssertionError("The ownership port must never enable reuse")

            def bind(self, address):
                if address in bound:
                    raise OSError("in use")
                bound.add(address)
                self.address = address

            def __exit__(self, *args):
                if self.address:
                    bound.remove(self.address)

        with patch.object(inspector_server.socket, "socket", side_effect=lambda *_: ExclusiveSocket()):
            with patch.dict(os.environ, HOME="/alice", C64_INSPECTOR_PORT="6464"), inspector_server.reader_owner():
                self.assertEqual(bound, {("127.0.0.1", 46464)})
                with patch.dict(os.environ, {"C64_DMA_TRACE": "1"}, clear=True):
                    with self.assertRaises(RuntimeError), inspector_server.reader_owner():
                        self.fail("Trace-only owner bypassed shared reservation")
                with patch.dict(os.environ, HOME="/bob", C64_INSPECTOR_PORT="7777"):
                    with self.assertRaises(RuntimeError), inspector_server.reader_owner():
                        self.fail("Second reader acquired the device")
            with inspector_server.reader_owner():
                self.assertEqual(len(bound), 1)
            self.assertFalse(bound)

    async def test_listener_is_disabled_by_default(self):
        with patch.dict(os.environ, {"C64_INSPECTOR_PORT": ""}):
            async with inspector_server.serve(None, None):
                pass
        for value in ("80", "0", "0.0.0.0:6464", "65536", "46464"):
            with patch.dict(os.environ, {"C64_INSPECTOR_PORT": value}):
                with self.assertRaises(ValueError):
                    async with inspector_server.serve(None, None):
                        self.fail("Invalid port accepted")

    async def test_unconfirmed_command_blocks_page(self):
        reu.MACHINE.pending = reu.PendingCommand(reu.TEST, 2, bytes(4))
        reply = await self.client.post("/api/page/000000", headers=HEADERS)
        self.assertEqual(reply.status_code, 503)
        self.assertEqual(self.fake.writes, [])
        self.assertIsNotNone(reu.MACHINE.pending)

    async def test_real_loopback_and_second_reader(self):
        import socket
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
        except PermissionError:
            self.skipTest("Local sockets are disabled in this execution environment")
        origin = f"http://127.0.0.1:{port}"
        with patch.dict(os.environ, C64_INSPECTOR_PORT=str(port)), inspector_server.reader_owner():
            with self.assertRaises(RuntimeError), inspector_server.reader_owner():
                self.fail("Second owner acquired the same port")
            async with inspector_server.serve(self.fake.get, self.fake.put):
                async with httpx.AsyncClient(base_url=origin, trust_env=False) as client:
                    response = await client.post("/api/page/010000", headers={**HEADERS, "Origin": origin})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json()["data"], self.fake.memory[65536:65792].hex())
                    headers = {**HEADERS, "Origin": origin}
                    start = await client.post("/api/watch/start/00FFFF-2-500-1", headers=headers)
                    watch = start.json()["id"]
                    sample = (await client.post("/api/watch/next/"+watch, headers=headers)).json()
                    self.assertEqual((sample["state"], sample["data"]), ("stopped", "ff01"))
                    trace = (await client.post("/api/trace", headers=headers)).json()
                    self.assertEqual(trace["events"][-1]["address"], "00FFFF")
                    self.assertFalse(reu.MACHINE.watches.active)
