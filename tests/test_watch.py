import asyncio
import os
import unittest
from unittest.mock import patch

import httpx

import inspector_server
import reu
import reu_watch
from test_reu import FakeReader
from test_inspector import HEADERS, ORIGIN


@patch.dict(os.environ, C64_REU_READER="1")
class WatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        session = patch.object(reu, "MACHINE", reu.MachineSession())
        session.start()
        self.addCleanup(session.stop)
        self.pool = reu.MACHINE.watches
        self.addCleanup(self.pool.close)
        self.fake = FakeReader()

    async def call(self, action, **opts):
        return await reu.execute("reu_watch", dict(action=action, **opts), self.fake.get, self.fake.put)

    async def start(self, **opts):
        args = dict(address="00FFFF", length=2, interval_ms=500, max_samples=2)
        return (await self.call("start", **{**args, **opts}))["id"]

    async def test_pull_deltas_gaps_and_finite_lifetime(self):
        token = await self.start()
        self.assertEqual(self.fake.writes, [])
        first = await self.call("next", id=token)
        self.assertTrue(first["baseline"])
        self.assertFalse(first["gap"])
        self.fake.memory[65536] ^= 1
        self.pool.active[token].due -= 2
        second = await self.call("next", id=token)
        self.assertEqual(second["changes"], [dict(address="010000", before="01", after="00")])
        self.assertEqual(second["sequence"], 2)
        self.assertGreaterEqual(second["missed"], 3)
        self.assertTrue(second["gap"])
        self.assertEqual(second["state"], "stopped")
        self.assertFalse(self.pool.active)

    async def test_pause_wakes_waiter_and_resume_reports_gap(self):
        token = await self.start()
        await self.call("next", id=token)
        pull = asyncio.create_task(self.call("next", id=token))
        await asyncio.sleep(0)
        await self.call("pause", id=token)
        self.assertEqual((await asyncio.wait_for(pull, .3))["state"], "paused")
        self.assertEqual(len(self.fake.writes), 3)
        await self.call("resume", id=token)
        self.assertTrue((await self.call("next", id=token))["gap"])

    async def test_slow_reader_backpressure_and_stop_while_queued(self):
        token = await self.start()
        async with reu.MACHINE.lock:
            task = asyncio.create_task(self.call("next", id=token))
            await asyncio.sleep(0)
            with self.assertRaises(ValueError):
                await self.call("next", id=token)
            await self.call("stop", id=token)
        self.assertEqual((await task)["state"], "stopped")
        self.assertEqual(self.fake.writes, [])
        self.assertFalse(self.pool.active)

    async def test_invalid_ranges_and_limits(self):
        for args in [dict(address="FFFFFF"), dict(length=257), dict(interval_ms=499),
                     dict(interval_ms=60001), dict(max_samples=1001), dict(max_samples=0)]:
            with self.assertRaises(ValueError):
                await self.start(**args)
        for _ in range(reu_watch.MAX_WATCHES):
            await self.start()
        with self.assertRaises(RuntimeError):
            await self.start()
        self.pool.close()
        self.assertFalse(self.pool.active)
        self.assertFalse(self.fake.writes)

    async def test_missing_helper_expiry_and_disconnect(self):
        self.fake.box[0] = 0
        token = await self.start()
        with self.assertRaises(RuntimeError):
            await self.call("next", id=token)
        self.assertFalse(self.pool.active)
        with patch.object(reu_watch, "IDLE_SECONDS", .01):
            await self.start()
            await asyncio.sleep(.03)
        self.assertFalse(self.pool.active)
        token = await self.start()
        async with reu.MACHINE.lock:
            poll = asyncio.create_task(self.call("next", id=token))
            await asyncio.sleep(0)
            poll.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await poll
        self.assertFalse(self.pool.active)

    async def test_http_scope_and_ownership(self):
        app = inspector_server.application(6464, self.fake.get, self.fake.put)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            async def post(path):
                return await client.post("/api/watch/"+path, headers=HEADERS)
            self.assertEqual((await client.post("/api/watch/start/0-2-500-1")).status_code, 403)
            self.assertEqual((await post("start/0-257-500-2")).status_code, 400)
            token = (await post("start/00FFFF-2-500-2")).json()["id"]
            with self.assertRaises(ValueError):
                await self.call("next", id=token)
            self.assertEqual((await post("next/"+token)).json()["data"], "ff01")
            self.assertEqual((await post("pause/"+token)).json()["state"], "paused")
            self.assertEqual((await post("resume/"+token)).json()["state"], "active")
            await post("stop/"+token)
            self.assertEqual((await post("next/"+token)).status_code, 400)
            self.assertFalse(self.pool.active)

    async def test_no_reads_after_stop_during_configuration_lookup(self):
        entered = asyncio.Event()
        release = asyncio.Event()

        async def delayed(*args, **kwargs):
            entered.set()
            await release.wait()
            return await self.fake.get(*args, **kwargs)

        token = await self.start()
        task = asyncio.create_task(reu.execute("reu_watch", dict(action="next", id=token),
                                               delayed, self.fake.put))
        await entered.wait()
        await self.call("stop", id=token)
        release.set()
        result = await task
        self.assertEqual(result["state"], "stopped")
        self.assertEqual(self.fake.writes, [])

    async def test_pending_command_blocks_watch(self):
        token = await self.start()
        reu.MACHINE.pending = reu.PendingCommand(reu.TEST, 2, bytes(4))
        with self.assertRaisesRegex(RuntimeError, "Device blocked"):
            await self.call("next", id=token)
        self.assertFalse(self.pool.active)
        self.assertFalse(self.fake.writes)

    async def test_capture_failure_releases_slot_and_preserves_interlock(self):
        token = await self.start()
        published = asyncio.Event()

        async def stall(*args, **kwargs):
            result = await self.fake.put(*args, **kwargs)
            if self.fake.writes[-1] == 5:
                published.set()
                await asyncio.Event().wait()
            return result

        poll = asyncio.create_task(reu.execute("reu_watch", dict(action="next", id=token),
                                               self.fake.get, stall))
        await asyncio.wait_for(published.wait(), 2)
        poll.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await poll
        self.assertFalse(self.pool.active)
        self.assertIsNotNone(reu.MACHINE.pending)
        self.assertTrue(await reu.MACHINE.reconcile(self.fake.get))

    async def test_interruption_during_heartbeat_or_staging_never_publishes(self):
        for action in ("pause", "stop"):
            for boundary in ("heartbeat", "target", "token"):
                with self.subTest(action=action, boundary=boundary):
                    token = await self.start()
                    fake = FakeReader()
                    prior = reu.MACHINE.history.export()

                    async def get(path, **params):
                        reply = await fake.get(path, **params)
                        if boundary == "heartbeat" and fake.box[4] == 1:
                            await self.call(action, id=token)
                        return reply

                    async def put(path, address, data):
                        reply = await fake.put(path, address, data)
                        if len(fake.writes) == 1 and boundary == "target":
                            await self.call(action, id=token)
                        if len(fake.writes) == 2 and boundary == "token":
                            await self.call(action, id=token)
                        return reply

                    result = await reu.execute("reu_watch", dict(action="next", id=token), get, put)
                    self.assertEqual(result["state"], "paused" if action == "pause" else "stopped")
                    self.assertNotIn(5, fake.writes)
                    self.assertIsNone(reu.MACHINE.pending)
                    self.assertEqual(reu.MACHINE.history.export(), prior)
                    self.assertEqual(fake.box[6], fake.box[7])
                    # A subsequent unrelated request must still work.
                    block = await reu.execute("reu_read", dict(source="reader", address="0", length=1),
                                              fake.get, fake.put)
                    self.assertEqual(block["data"], "00")
                    if action == "pause":
                        await self.call("stop", id=token)

    async def test_lost_rollback_requires_matching_idle_header(self):
        for failure in ("before_write", "after_write", "readback", "cancel"):
            with self.subTest(failure=failure):
                token = await self.start()
                fake = FakeReader()
                fake.box[12] = 1  # A previous comparison mismatch is a valid idle state.

                async def put(path, address, data):
                    rollback = len(fake.writes) == 2
                    if rollback and failure == "before_write":
                        raise ConnectionError
                    result = await fake.put(path, address, data)
                    if rollback and failure == "after_write":
                        raise ConnectionError
                    if rollback and failure == "cancel":
                        raise asyncio.CancelledError
                    if len(fake.writes) == 2:
                        await self.call("stop", id=token)
                    return result

                async def get(path, **params):
                    if len(fake.writes) == 3 and failure == "readback":
                        raise ConnectionError
                    return await fake.get(path, **params)

                with self.assertRaises(asyncio.CancelledError if failure == "cancel" else ConnectionError):
                    await reu.execute("reu_watch", dict(action="next", id=token), get, put)
                with self.assertRaisesRegex(RuntimeError, "blocked"):
                    reu.MACHINE.require_ready()
                self.assertNotIn(5, fake.writes)
                sent = fake.writes.copy()
                if failure == "before_write":
                    with self.assertRaisesRegex(RuntimeError, "blocked"):
                        await reu.MACHINE.reconcile(fake.get)
                    async def lose_rollback(path, **params):
                        await fake.put(path, **params)
                        raise ConnectionError

                    with self.assertRaises(ConnectionError):
                        await reu.execute("reu_detect", {"rollback_staged_token": True},
                                          fake.get, lose_rollback)
                    with self.assertRaisesRegex(RuntimeError, "blocked"):
                        reu.MACHINE.require_ready()
                    sent.append(6)
                fake.box[8] ^= 1
                with self.assertRaisesRegex(RuntimeError, "blocked"):
                    await reu.MACHINE.reconcile(fake.get)
                fake.box[8] ^= 1
                self.assertTrue(await reu.MACHINE.reconcile(fake.get))
                reu.MACHINE.require_ready()
                self.assertEqual(fake.writes, sent)
