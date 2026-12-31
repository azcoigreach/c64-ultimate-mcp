import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import reu
import c64_ultimate_mcp as server


def config(mode="Enabled", size="16 MB"):
    return {reu.CATEGORY: {"RAM Expansion Unit": mode, "REU Size": size}, "errors": []}


class Ranges(unittest.TestCase):
    def test_detection(self):
        for label, n in reu.SIZES.items():
            r = reu.detect(config(size={"current": label}))
            self.assertEqual(r["banks"], n // 65536)
            self.assertFalse(r["capacity_tested"])
        for mode in ("Disabled", "GeoRAM Mode"):
            self.assertFalse(reu.detect(config(mode))["enabled"])
        for error in ({}, {reu.CATEGORY: None}, {"errors": ["offline"]},
                      config(size="1 GB"), config(size=[])):
            with self.assertRaises(ValueError):
                reu.detect(error)

    def test_limits(self):
        self.assertEqual(reu.span("ffffff", 1), 0xffffff)
        for addr, n in [("1000000", 1), ("-1", 1), ("$00", 1), ("0X10", 1),
                        ("ffffff", 2), ("0", 0), ("0", 4097), ("00", True)]:
            with self.subTest(addr=addr, n=n), self.assertRaises(ValueError):
                reu.span(addr, n)

    def test_bounded_mismatches(self):
        result = reu.report(0xffff, bytes(40), bytes([255])*40)
        self.assertEqual(result["mismatch_count"], 40)
        self.assertEqual(len(result["mismatches"]), 16)
        self.assertEqual(result["mismatches"][1]["address"], "010000")

    @unittest.skipUnless(shutil.which("ca65") and shutil.which("ld65"), "cc65 required")
    def test_helper_build(self):
        with tempfile.TemporaryDirectory() as d:
            obj, prg = Path(d)/"reader.o", Path(d)/"reader.prg"
            subprocess.run(["ca65", "examples/reu_reader.s", "-o", obj], check=True)
            subprocess.run(["ld65", "-t", "none", "-S", "0x07ff", obj, "-o", prg], check=True)
            raw = prg.read_bytes()
            self.assertEqual(raw[:14], bytes.fromhex("01080b080a009e32303631000000"))
            self.assertIn(b"REU2", raw)
            self.assertIn(bytes.fromhex("a991"), raw)


class FakeReader:
    """A protocol double with 128 KiB of address-dependent data."""
    def __init__(self):
        self.box = bytearray(b"REU2" + bytes(9))
        self.writes = []
        self.page = bytearray(256)
        self.memory = bytearray(i // 65536 ^ (i & 255) for i in range(131072))
        self.mode = "ok"

    async def get(self, path, **params):
        if path.startswith("/v1/configs/"):
            return config(size="128 KB")
        count, address = params["length"], int(params["address"], 16)
        if address == reu.BOX:
            if self.mode != "stale":
                self.box[4] = (self.box[4] + 1) % 256
            raw = self.box
        else:
            start = address - reu.BUFFER
            assert 0 <= start < start + count <= 256
            raw = self.page[start:start+count]
            if self.mode == "short":
                raw = raw[:-1]
            if self.mode == "race":
                self.box[6] ^= 1
        return {"data": raw.hex()}

    async def put(self, path, address, data):
        if int(address, 16) >= reu.BUFFER:
            start = int(address, 16) - reu.BUFFER
            block = bytes.fromhex(data)
            assert len(block) <= 128
            self.page[start:start+len(block)] = block
            if self.mode == "bad_stage":
                self.page[start] ^= 1
            return {"errors": []}
        index = int(address, 16) - reu.BOX
        self.writes.append(index)
        if self.mode == "error":
            return {"errors": ["disconnected"]}
        raw = bytes.fromhex(data)
        self.box[index:index+len(raw)] = raw
        if index == 5 and self.mode != "timeout":
            offset = int.from_bytes(self.box[8:11], "little")
            length = self.box[11] or 256
            region = slice(offset, offset+length)
            saved = self.memory[region]
            command = self.box[5]
            if command in (reu.STASH, reu.TEST):
                self.memory[region] = self.page[:length]
                if self.mode == "mismatch":
                    self.memory[offset] ^= 1
            mismatch = command != reu.FETCH and self.page[:length] != self.memory[region]
            self.page[:length] = self.memory[region]
            if command == reu.TEST:
                if self.mode != "restore_error":
                    self.memory[region] = saved
                if self.mode == "guard":
                    self.memory[offset-1] ^= 1
            self.box[7] = self.box[6]
            self.box[12] = 2 if self.mode == "dma" else int(mismatch)
            if self.mode == "restore_error" and command == reu.TEST:
                self.box[12] = 3
            self.box[5] = 0
            if self.mode == "lost_ack" and command == reu.TEST:
                raise ConnectionError("lost reply")
        return {"errors": []}


@patch.dict(os.environ, {"C64_REU_READER": "1"})
class Operations(unittest.IsolatedAsyncioTestCase):
    async def test_tools(self):
        tools = await server.list_tools()
        self.assertEqual(len({t.name for t in tools}), len(tools))
        self.assertTrue({"reu_read", "reu_checksum", "reu_verify", "reu_detect",
                         "reu_compare", "reu_test", "reu_write", "read_memory"}
                        <= {t.name for t in tools})
        with patch.object(server, "api_get", AsyncMock(return_value=config())):
            r = await server.call_tool("reu_detect", {})
            self.assertEqual(json.loads(r[0].text)["banks"], 256)

    async def test_image(self):
        get, put = AsyncMock(), AsyncMock()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"episode.reu"
            args = dict(source="image", address="00FFFC", image=str(path))
            with path.open("wb") as f:
                f.truncate(131072)
                f.seek(65532)
                f.write(b"123456789")
            for tool in ("reu_read", "reu_checksum"):
                r = await reu.execute(tool, dict(args, length=9), get, put)
                self.assertEqual(r["crc32"], "CBF43926")
                self.assertEqual("data" in r, tool == "reu_read")
            for data in (b"123456789", b"123406789"):
                r = await reu.execute("reu_verify", dict(args, expected=data.hex()), get, put)
                self.assertEqual(r["verified"], data == b"123456789")
            self.assertEqual(r["mismatches"], [dict(address="010000", expected="30", actual="35")])
            with self.assertRaises(ValueError):
                reu.image_bytes(path, "01FFFF", 2)
            path.write_bytes(b"bad")
            with self.assertRaises(ValueError):
                reu.image_bytes(path, "0", 1)
        get.assert_not_awaited()
        put.assert_not_awaited()

    async def test_last_byte_full_image(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"full.reu"
            with path.open("wb") as f:
                f.seek(0xffffff)
                f.write(bytes([255]))
            args = dict(source="image", image=str(path), address="ffffff", expected="00")
            r = await reu.execute("reu_verify", args, None, None)
            self.assertEqual(r["mismatches"], [dict(address="FFFFFF", expected="00", actual="FF")])

    async def test_live_reader(self):
        fake = FakeReader()
        fake.box[6:8] = b"\xff\xff"
        for addr, n in [(0xffff, 300), (131071, 1), (0, 4096)]:
            args = dict(source="reader", address=f"{addr:X}", length=n)
            r = await reu.execute("reu_read", args, fake.get, fake.put)
            self.assertEqual(r["data"], fake.memory[addr:addr+n].hex())
        self.assertEqual(fake.writes, [8, 6, 5]*19)

    async def test_refuse_before_write(self):
        for mode in ("missing", "stale", "busy", "disabled", "outside", "optout"):
            fake = FakeReader()
            fake.mode = mode
            if mode == "missing":
                fake.box[0] = 0
            if mode == "busy":
                fake.box[5] = 1
            get = AsyncMock(return_value=config("Disabled")) if mode == "disabled" else fake.get
            opts = dict(source="reader", address="020000" if mode == "outside" else "0", length=1)
            with self.subTest(mode=mode), patch.dict(os.environ, {"C64_REU_READER": "0" if mode == "optout" else "1"}):
                with self.assertRaises((RuntimeError, ValueError)):
                    await reu.execute("reu_read", opts, get, fake.put)
                self.assertFalse(fake.writes)

    async def test_bad_replies(self):
        for mode in ("dma", "error", "timeout", "short", "race"):
            fake = FakeReader()
            fake.mode = mode
            with self.subTest(mode=mode), self.assertRaises((RuntimeError, TimeoutError)):
                await reu.Mailbox(fake.get, fake.put, 131072).fetch(0, 256)


@patch.dict(os.environ, {"C64_REU_READER": "1", "C64_REU_WRITE_RANGE": "00FF80-01FFFF"})
class VerifiedDMA(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        session = patch.object(reu, "MACHINE", reu.MachineSession())
        session.start()
        self.addCleanup(session.stop)
        self.fake = FakeReader()

    async def call(self, name, address="00FFF0", **options):
        return await reu.execute(name, dict(source="reader", address=address, **options),
                                 self.fake.get, self.fake.put)

    async def test_write_and_compare_across_boundary(self):
        expected = bytes(range(256))
        original = self.fake.memory[:]
        result = await self.call("reu_write", data=expected.hex(), confirm_write=True)
        self.assertTrue(result["verified"])
        original[0xfff0:0x100f0] = expected
        self.assertEqual(self.fake.memory, original)
        self.assertTrue((await self.call("reu_compare", expected=expected.hex()))["verified"])
        expected = bytearray(expected)
        expected[16] ^= 1
        mismatch = await self.call("reu_compare", expected=expected.hex())
        self.assertFalse(mismatch["verified"])
        self.assertFalse(mismatch["compare_passed"])
        self.assertEqual(mismatch["mismatches"][0]["address"], "010000")
        self.assertEqual(self.fake.memory, original)

    async def test_readback_rejects_false_compare_success(self):
        # Simulate a bad FETCH response after successful staging and COMPARE.
        async def get(path, **params):
            response = await self.fake.get(path, **params)
            if params.get("address") == "C100" and self.fake.box[7] == 1:
                response["data"] = "aa00"
            return response

        args = dict(source="reader", address="00FFFF", data="aabb", confirm_write=True)
        result = await reu.execute("reu_write", args, get, self.fake.put)
        self.assertTrue(result["compare_passed"])
        self.assertFalse(result["verified"])
        self.assertEqual(result["mismatches"], [
            dict(address="010000", expected="BB", actual="00")
        ])

    async def test_bad_write(self):
        self.fake.mode = "mismatch"
        r = await self.call("reu_write", data="A0", confirm_write=True)
        self.assertFalse(r["verified"])
        self.assertEqual(r["mismatch_count"], 1)

    async def test_denied(self):
        for address, payload, confirm in (("00FF7F", "10", True), ("01FFFF", "ABCD", True),
                                          ("00FFF0", "00", False), ("00FFF0", "CC"*257, True),
                                          ("00FFF0", "ABC", True), ("00FFF0", "00", 1)):
            with self.assertRaises(ValueError):
                await self.call("reu_write", address, data=payload, confirm_write=confirm)
        with patch.dict(os.environ, {"C64_REU_WRITE_RANGE": ""}), self.assertRaises(ValueError):
            await self.call("reu_test", length=1, confirm_write=True)
        self.assertEqual(self.fake.writes, [])

    async def test_diagnostic_restores_guards(self):
        for address, length, guards in (("00FFF0", 32, 2), ("01FFFF", 1, 1), ("010000", 256, 2)):
            original = self.fake.memory[:]
            r = await self.call("reu_test", address, length=length, confirm_write=True)
            self.assertTrue(r["verified"] and r["restored"] and r["guards_intact"])
            self.assertEqual(r["guards_checked"], guards)
            self.assertEqual(original, self.fake.memory)

    async def test_guard_and_compare_faults(self):
        for mode in ("guard", "mismatch"):
            self.fake.mode = mode
            r = await self.call("reu_test", length=16, confirm_write=True)
            self.assertFalse(r["verified"])
            self.assertTrue(r["restored"])
            self.assertEqual(r["guards_intact"], mode != "guard")

    async def test_never_issue_after_staging_error(self):
        self.fake.mode = "bad_stage"
        with self.assertRaisesRegex(RuntimeError, "Staging"):
            await self.call("reu_write", data="AA", confirm_write=True)
        self.assertEqual(self.fake.writes, [])

    async def test_lost_reply(self):
        self.fake.mode = "lost_ack"
        original = self.fake.memory[:]
        with self.assertRaises(ConnectionError):
            await self.call("reu_test", length=8, confirm_write=True)
        self.assertEqual(original, self.fake.memory)

    async def test_restore_error_blocks_further_transfers(self):
        self.fake.mode = "restore_error"
        with self.assertRaisesRegex(RuntimeError, "RESTORE FAILED"):
            await self.call("reu_test", length=8, confirm_write=True)
        issued = list(self.fake.writes)
        with self.assertRaisesRegex(RuntimeError, "RESTORE FAILED"):
            await self.call("reu_compare", expected="AA")
        self.assertEqual(self.fake.writes, issued)

    async def test_concurrent_read_waits_for_restoration(self):
        original = self.fake.memory[0xfff0:0x10010].hex()
        test, read = await asyncio.gather(
            self.call("reu_test", length=32, confirm_write=True),
            self.call("reu_read", length=32),
        )
        self.assertTrue(test["verified"])
        self.assertEqual(read["data"], original)
        self.assertEqual(self.fake.writes, [8, 6, 5]*4)


@patch.dict(os.environ, {"C64_REU_READER": "1", "C64_REU_WRITE_RANGE": "00FFF0-01000F"})
class MachineSession(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Contended asyncio locks belong to the test's isolated event loop.
        session = patch.object(reu, "MACHINE", reu.MachineSession())
        session.start()
        self.addCleanup(session.stop)
        self.fake = FakeReader()

    async def test_machine_calls_wait_for_scratch_verification(self):
        staged, resume = asyncio.Event(), asyncio.Event()
        operations = []

        async def put(path, **params):
            if path == "/v1/machine:writemem" and params != {"address": "C100", "data": "aa"}:
                if params == {"address": "C005", "data": "04"}:
                    staged.set()
                    await resume.wait()
                return await self.fake.put(path, **params)
            operations.append((path, self.fake.box[7]))
            return {"errors": []}

        args = dict(source="reader", address="00FFF0", length=32, confirm_write=True)
        with patch.object(server, "api_get", self.fake.get), patch.object(server, "api_put", put):
            scratch = asyncio.create_task(server.call_tool("reu_test", args))
            await asyncio.wait_for(staged.wait(), 2)
            write = asyncio.create_task(server.call_tool("write_memory", {"address": "C100", "data": "aa"}))
            reset = asyncio.create_task(server.call_tool("reset_machine", {}))
            await asyncio.sleep(0)  # Let both contenders reach the dispatcher.
            resume.set()
            result, _, _ = await asyncio.wait_for(asyncio.gather(scratch, write, reset), 2)

        self.assertTrue(json.loads(result[0].text)["verified"])
        # Token 3 is the final FETCH of the original bytes and both guards.
        self.assertEqual(operations, [("/v1/machine:writemem", 3), ("/v1/machine:reset", 3)])

    async def test_reu_waits_for_entire_program_launch(self):
        loading, resume = asyncio.Event(), asyncio.Event()
        events = []

        async def post(path, **params):
            loading.set()
            await resume.wait()
            return {"errors": []}

        async def put(path, **params):
            if params["address"] in ("00C6", "0277"):
                events.append(params["address"])
                return {"errors": []}
            return await self.fake.put(path, **params)

        async def get(path, **params):
            if path.startswith("/v1/configs/"):
                events.append("REU")
            return await self.fake.get(path, **params)

        assembly = SimpleNamespace(success=True, prg_hex="010860")
        with (patch.object(server, "assemble_source", return_value=assembly),
              patch.object(server, "api_post", post), patch.object(server, "api_put", put),
              patch.object(server, "api_get", get)):
            launch = asyncio.create_task(server.call_tool("assemble_and_run_asm", {"source": "rts"}))
            await asyncio.wait_for(loading.wait(), 2)
            args = dict(source="reader", address="00FFF0", length=1)
            read = asyncio.create_task(server.call_tool("reu_read", args))
            await asyncio.sleep(0)
            resume.set()
            _, result = await asyncio.wait_for(asyncio.gather(launch, read), 2)

        self.assertIn("data", json.loads(result[0].text))
        self.assertEqual(events, ["00C6", "0277", "00C6", "REU"])

    async def test_offline_image_does_not_wait_for_machine(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "offline.reu"
            image.write_bytes(bytes(128 * 1024))
            args = dict(source="image", image=str(image), address="00FFF0", length=1)
            async with reu.MACHINE.lock:
                result = await asyncio.wait_for(server.call_tool("reu_read", args), 1)
            self.assertEqual(json.loads(result[0].text)["data"], "00")

    async def test_cancelled_reset_never_reaches_machine(self):
        with patch.object(server, "api_put", AsyncMock()) as put:
            async with reu.MACHINE.lock:
                reset = asyncio.create_task(server.call_tool("reset_machine", {}))
                await asyncio.sleep(0)
                reset.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await reset
            put.assert_not_awaited()

    async def interrupted_test(self, failure):
        """The helper accepted TEST, but has not yet published completion."""
        accepted, resume = asyncio.Event(), asyncio.Event()
        mutations = []

        async def put(path, **params):
            if params == {"address": "C005", "data": "04"}:
                self.fake.box[5] = reu.TEST
                accepted.set()
                await resume.wait()
                if failure == "lost":
                    return {"errors": ["lost REST reply"]}
                if failure == "timeout":
                    return {"errors": []}  # Leave state busy until the poll limit.
                self.fail("Cancelled request resumed")
            if path == "/v1/machine:writemem" and params.get("address") != "C200":
                return await self.fake.put(path, **params)
            mutations.append(path)
            return {"errors": []}

        args = dict(source="reader", address="00FFF0", length=32, confirm_write=True)
        with patch.object(server, "api_get", self.fake.get), patch.object(server, "api_put", put):
            scratch = asyncio.create_task(server.call_tool("reu_test", args))
            await asyncio.wait_for(accepted.wait(), 2)
            reset = asyncio.create_task(server.call_tool("reset_machine", {}))
            write = asyncio.create_task(server.call_tool("write_memory", {"address": "C200", "data": "aa"}))
            await asyncio.sleep(0)
            if failure == "cancel":
                scratch.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await scratch
            else:
                with self.assertLogs(server.logger, level="ERROR"):
                    if failure != "deadline":
                        resume.set()
                    result = await asyncio.wait_for(scratch, 2)
                self.assertIn("errors", json.loads(result[0].text))
            replies = await asyncio.wait_for(asyncio.gather(reset, write), 2)
            self.assertEqual(mutations, [])
            for reply in replies:
                self.assertIn("blocked", json.loads(reply[0].text)["errors"][0])
            with self.assertRaisesRegex(RuntimeError, "blocked"):
                await reu.execute("reu_read", dict(source="reader", address="0", length=1),
                                  self.fake.get, put)

    async def test_cancel_after_publication_blocks_queued_mutations(self):
        await self.interrupted_test("cancel")

    async def test_timeout_after_publication_blocks_queued_mutations(self):
        await self.interrupted_test("timeout")

    async def test_lost_response_blocks_queued_mutations(self):
        await self.interrupted_test("lost")

    async def test_transaction_deadline_during_publish(self):
        with patch.object(reu, "TRANSACTION_TIMEOUT", 0.4):
            await self.interrupted_test("deadline")

    async def test_resume_only_after_matching_live_completion(self):
        await self.interrupted_test("lost")
        box = self.fake.box
        sent = list(self.fake.writes)

        async def detect():
            return await reu.execute("reu_detect", {}, self.fake.get, self.fake.put)

        with self.assertRaisesRegex(RuntimeError, "blocked"):
            await detect()
        # Simulate late completion. A stale token, wrong target, wrong size,
        # failed DMA, or stopped helper must never clear the block.
        box[5] = 0
        box[7] = box[6]
        complete = box[:]
        for index in (0, 6, 8, 11, 12):
            box[:] = complete
            box[index] ^= 2
            if index == 6:
                box[7] = box[6]
            with self.subTest(index=index), self.assertRaises(RuntimeError):
                await detect()
            with self.assertRaisesRegex(RuntimeError, "blocked"):
                reu.MACHINE.require_ready()
        box[:] = complete
        self.fake.mode = "stale"
        with self.assertRaisesRegex(RuntimeError, "blocked"):
            await detect()
        self.fake.mode = "ok"
        with self.assertRaises(ValueError):
            await reu.execute("reu_detect", {}, AsyncMock(return_value={"errors": ["offline"]}), None)
        with self.assertRaisesRegex(RuntimeError, "blocked"):
            reu.MACHINE.require_ready()
        self.assertTrue((await detect())["completion_confirmed"])
        self.assertEqual(self.fake.writes, sent)
        with patch.object(server, "api_put", AsyncMock(return_value={"errors": []})) as put:
            await server.call_tool("reset_machine", {})
            put.assert_awaited_once_with("/v1/machine:reset")

    async def test_late_restore_failure_protects_backup(self):
        await self.interrupted_test("cancel")
        box = self.fake.box
        box[5], box[7], box[12] = 0, box[6], 3
        with self.assertRaisesRegex(RuntimeError, "RESTORE FAILED"):
            await reu.execute("reu_detect", {}, self.fake.get, self.fake.put)
        box[12] = 0
        with self.assertRaisesRegex(RuntimeError, "RESTORE FAILED"):
            await reu.execute("reu_detect", {}, self.fake.get, self.fake.put)
        with (patch.object(server, "api_get", AsyncMock(return_value={"data": "aa"})) as get,
              patch.object(server, "api_put", AsyncMock()) as put):
            result = await server.call_tool("read_memory", {"address": "C200", "length": 1})
            self.assertEqual(json.loads(result[0].text)["data"], "aa")
            for name, args in [("read_memory", {"address": "C2FF", "length": 2}),
                               ("read_memory", {"address": "DF00", "length": 1}),
                               ("reset_machine", {}), ("write_memory", {"address": "C200", "data": "00"})]:
                result = await server.call_tool(name, args)
                self.assertIn("blocked", json.loads(result[0].text)["errors"][0])
            get.assert_awaited_once()
            put.assert_not_awaited()


@patch.dict(os.environ, {"C64_REU_READER": "1", "C64_REU_WRITE_RANGE": "000000-00FFFF"})
class InterruptedMailbox(unittest.IsolatedAsyncioTestCase):
    async def test_lost_staged_token_and_readback(self):
        for tool, fields in [("reu_read", dict(length=1)),
                             ("reu_write", dict(data="aa", confirm_write=True))]:
            for failure in ("token", "readback", "header"):
                with self.subTest(tool=tool, failure=failure), patch.object(
                        reu, "MACHINE", reu.MachineSession()):
                    fake = FakeReader()
                    readback = False

                    async def put(path, **kwargs):
                        response = await fake.put(path, **kwargs)
                        if failure == "token" and kwargs["address"] == "C006":
                            raise asyncio.CancelledError
                        return response

                    async def get(path, **kwargs):
                        nonlocal readback
                        if 5 in fake.writes:
                            if kwargs["address"] == "C100":
                                readback = True
                                if failure == "readback":
                                    raise ConnectionError
                            elif readback and failure == "header":
                                raise ConnectionError
                        return await fake.get(path, **kwargs)

                    args = dict(source="reader", address="FF", **fields)
                    with self.assertRaises(asyncio.CancelledError if failure == "token" else ConnectionError):
                        await reu.execute(tool, args, get, put)
                    with self.assertRaisesRegex(RuntimeError, "blocked"):
                        reu.MACHINE.require_ready()
                    sent = fake.writes.copy()
                    if failure == "token":
                        self.assertNotIn(5, sent)
                        with self.assertRaisesRegex(RuntimeError, "blocked"):
                            await reu.MACHINE.reconcile(fake.get)
                        rollback = {"rollback_staged_token": True}
                        for field in (5, 6, 7, 8, 11, 12):
                            fake.box[field] ^= 2
                            with self.assertRaises(RuntimeError):
                                await reu.execute("reu_detect", rollback, fake.get, fake.put)
                            fake.box[field] ^= 2
                        if tool == "reu_write":
                            fake.page[0] ^= 1
                            with self.assertRaisesRegex(RuntimeError, "payload changed"):
                                await reu.execute("reu_detect", rollback, fake.get, fake.put)
                            fake.page[0] ^= 1
                        fake.mode = "stale"
                        with self.assertRaises(RuntimeError):
                            await reu.execute("reu_detect", rollback, fake.get, fake.put)
                        fake.mode = "ok"
                        self.assertEqual(fake.writes, sent)
                        recovered = await reu.execute("reu_detect", rollback, fake.get, fake.put)
                        self.assertTrue(recovered["staging_cleared"])
                        self.assertEqual(fake.writes, sent + [6])
                        self.assertEqual(fake.box[6], fake.box[7])
                        reu.MACHINE.require_ready()
                        continue
                    else:
                        self.assertIn(5, sent)
                        with self.assertRaises(ConnectionError):
                            await reu.MACHINE.reconcile(get)
                    self.assertTrue(await reu.MACHINE.reconcile(fake.get))
                    self.assertEqual(sent, fake.writes)
                    reu.MACHINE.require_ready()

    async def test_lost_target_and_partial_payload_staging(self):
        for address in ("C100", "C180", "C008"):
            with self.subTest(address=address), patch.object(reu, "MACHINE", reu.MachineSession()):
                fake = FakeReader()
                transmissions = []

                async def put(path, **kwargs):
                    transmissions.append(kwargs["address"])
                    response = await fake.put(path, **kwargs)
                    if kwargs["address"] == address:
                        raise ConnectionError
                    return response

                args = dict(source="reader", address="FF", data="ab"*256, confirm_write=True)
                with self.assertRaises(ConnectionError):
                    await reu.execute("reu_write", args, fake.get, put)
                with self.assertRaisesRegex(RuntimeError, "blocked"):
                    reu.MACHINE.require_ready()
                self.assertNotIn("C005", transmissions)
                if address == "C008":
                    fake.page[255] ^= 1
                    with self.assertRaisesRegex(RuntimeError, "blocked"):
                        await reu.MACHINE.reconcile(fake.get)
                    fake.page[255] ^= 1
                    data, index = fake.box, 8
                else:
                    data, index = fake.page, int(address, 16) - reu.BUFFER
                data[index] ^= 1
                with self.assertRaisesRegex(RuntimeError, "blocked"):
                    await reu.MACHINE.reconcile(fake.get)
                data[index] ^= 1
                self.assertTrue(await reu.MACHINE.reconcile(fake.get))
                reu.MACHINE.require_ready()
