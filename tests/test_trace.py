import json
import os
import unittest
from unittest.mock import AsyncMock, patch

import c64_ultimate_mcp as server
import dma_trace
import reu
from test_reu import FakeReader


@patch.dict(os.environ, C64_REU_READER="1", C64_DMA_TRACE="1")
class Trace(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        session = patch.object(reu, "MACHINE", reu.MachineSession(history=dma_trace.History(2)))
        session.start()
        self.addCleanup(session.stop)

    async def test_order_loss_and_mismatch(self):
        fake = FakeReader()
        args = dict(source="reader", address="FFFE", expected="feff00")
        await reu.execute("reu_verify", args, fake.get, fake.put)
        fake.mode = "stale"
        with self.assertRaises(RuntimeError):
            await reu.execute("reu_read", dict(source="reader", address="123", length=1), fake.get, fake.put)
        reply = await server.call_tool("dma_trace", dict(source="mcp"))
        failed, unknown = json.loads(reply[0].text)["events"]
        self.assertEqual(failed["mismatch"], "010000")
        self.assertEqual(failed["verification"], "failed")
        self.assertEqual(unknown["verification"], "unconfirmed")
        fake.mode = "ok"
        await reu.execute("reu_read", dict(source="reader", address="0", length=1), fake.get, fake.put)
        log = reu.MACHINE.history.export()
        self.assertEqual(log["dropped"], 1)
        self.assertEqual([e["sequence"] for e in log["events"]], [2, 3])

    async def test_assembly_ring(self):
        page = bytearray(256)
        page[:8] = b"DMT1\0\t\0\0"
        for seq in range(2, 10):
            idx = 16+((seq-1) % 8)*16
            page[idx:idx+12] = bytes([seq, 0, 0x93, 0xc1, 255, 255, 0, 2, int(seq == 4), 0, 1, 2])
        get = AsyncMock(return_value={"data": page.hex()})
        args = dict(source="assembly")
        log = await reu.execute("dma_trace", args, get, None)
        self.assertEqual(log["dropped"], 1)
        self.assertEqual(log["events"][2]["verification"], "failed")
        self.assertEqual(log["events"][-1]["jiffy"], 258)
        get.side_effect = [{"data": page.hex()}, {"data": bytes(256).hex()}]
        with self.assertRaises(RuntimeError):
            await reu.execute("dma_trace", args, get, None)
        page[16] = 1
        with self.assertRaises(ValueError):
            dma_trace.decode(page)
        with patch.dict(os.environ, C64_DMA_TRACE="0"), self.assertRaises(ValueError):
            await reu.execute("dma_trace", args, None, None)

    @patch.dict(os.environ, C64_REU_WRITE_RANGE="000000-01FFFF")
    async def test_confirmed_failures_and_write_readback(self):
        for mode, name, arguments in [
                ("dma", "reu_read", dict(length=1)),
                ("dma", "reu_write", dict(data="32", confirm_write=True)),
                ("restore_error", "reu_test", dict(length=1, confirm_write=True))]:
            with self.subTest(mode=mode, name=name), patch.object(reu, "MACHINE", reu.MachineSession()):
                fake = FakeReader()
                fake.mode = mode
                with self.assertRaises(dma_trace.TerminalFailure):
                    await reu.execute(name, dict(source="reader", address="0", **arguments), fake.get, fake.put)
                self.assertEqual(reu.MACHINE.history.export()["events"][-1]["verification"], "failed")

        fake = FakeReader()
        box = reu.Mailbox(fake.get, fake.put, len(fake.memory))
        await box.command(reu.STASH, 0, 1, b"X")
        self.assertEqual(reu.MACHINE.history.export()["events"][-1]["verification"], "unchecked")
        args = dict(source="reader", address="0", data="41", confirm_write=True)
        for mode, expected in [("ok", "passed"), ("mismatch", "failed")]:
            fake.mode = mode
            result = await reu.execute("reu_write", args, fake.get, fake.put)
            self.assertEqual(result["verified"], expected == "passed")
            self.assertEqual(reu.MACHINE.history.export()["events"][-1]["verification"], expected)
