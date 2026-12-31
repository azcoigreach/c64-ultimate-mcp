import asyncio
import os
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import c64_turbo as turbo
import reu
from test_reu import config


@patch.dict(os.environ, C64_TURBO="1")
class TurboTests(IsolatedAsyncioTestCase):
    def setUp(self):
        session = patch.object(reu, "MACHINE", reu.MachineSession())
        session.start()
        self.addCleanup(session.stop)
        self.ram = bytearray(65536)
        self.ram[0xc500:0xc504] = b"TB01"
        self.ram[0xd031] = 0x8f
        self.mode = "C64U Turbo Registers"
        self.lost = self.changed = self.fail = False
        self.writes = []

    async def get(self, path, **params):
        if path.endswith("Specific%20Settings"):
            return {turbo.CATEGORY: {"Turbo Control": self.mode, "CPU Speed": "64",
                     "Badline Timing": "Disabled", "System Mode": "PAL"}}
        if path.startswith("/v1/configs"):
            return config()
        pos = int(params["address"],16)
        self.ram[0xc504] = (self.ram[0xc504]+1) % 256
        return dict(data=self.ram[pos:pos+params["length"]].hex())

    async def put(self, path, address, data):
        pos = int(address,16)
        self.writes.append(pos)
        self.ram[pos:pos+len(data)//2] = bytes.fromhex(data)
        if pos == turbo.REG and self.fail:
            self.fail = False
            raise ConnectionError()
        if pos == turbo.BOX+5:
            b = memoryview(self.ram)[0xc500:0xc520]
            b[5] = 0
            b[12] = b[6]
            b[14] = b[7]
            b[15] = b[16] = self.ram[turbo.REG]
            b[17:25] = bytes.fromhex("0015000100013001")
            b[30] = 30
            if self.changed:
                self.ram[0xc600] ^= 1
                b[25] = self.ram[0xc600]
            if self.lost:
                raise asyncio.CancelledError()
        return dict(errors=[])

    async def call(self, name, **args):
        return await turbo.execute(name,args,self.get,self.put)

    async def test_settings_and_restoration(self):
        self.assertEqual((await self.call("turbo_get"))["selected_mhz"],64)
        with patch.dict(os.environ,C64_TURBO="0"), self.assertRaises(ValueError):
            await self.call("turbo_set",mhz=1,confirm=True)
        for args in [dict(mhz=1),dict(mhz=5,confirm=True)]:
            with self.assertRaises(ValueError):
                await self.call("turbo_set",**args)
        self.mode = "Manual"
        with self.assertRaises(ValueError):
            await self.call("turbo_set",mhz=1,confirm=True)
        self.assertFalse(self.writes)
        self.mode = "C64U Turbo Registers"
        await self.call("turbo_set",mhz=1,confirm=True)
        self.assertEqual(self.ram[turbo.REG],0x80)
        await self.call("turbo_set",mhz=8,confirm=True)
        await self.call("turbo_set",restore=True,confirm=True)
        self.assertEqual(self.ram[turbo.REG],0x8f)
        self.fail = True
        with self.assertRaises(ConnectionError):
            await self.call("turbo_set",mhz=2,confirm=True)
        self.assertEqual(self.ram[turbo.REG],0x8f)

    async def test_benchmark(self):
        args = dict(address="FFFF",length=32,turbo_mhz=[8,64],repetitions=2,confirm=True)
        result = await self.call("benchmark",**args)
        self.assertEqual([g["requested_mhz"] for g in result["modes"]],[1,8,64])
        self.assertEqual(result["errors"],0)
        self.assertTrue(result["restored"])
        sample = result["modes"][0]["samples"][0]
        self.assertIn("host_ms",sample)
        self.assertEqual(sample["device_ticks"]["fetch"],256)
        self.changed = True
        self.assertEqual((await self.call("benchmark",**args))["errors"],3)

    async def test_lost_ack_interlock(self):
        self.lost = True
        with self.assertRaises(asyncio.CancelledError):
            await self.call("benchmark",address="0",length=256,turbo_mhz=[64],repetitions=1,confirm=True)
        with self.assertRaises(RuntimeError):
            reu.MACHINE.require_ready()
        self.assertTrue(await reu.MACHINE.reconcile(self.get))
        reu.MACHINE.require_ready()
        self.assertEqual(self.writes.count(turbo.BOX+5),1)

    async def test_shutdown_reconciles_before_restoring(self):
        await self.call("turbo_set", mhz=8, confirm=True)
        self.lost = True
        with self.assertRaises(asyncio.CancelledError):
            await self.call("benchmark", address="0", length=32, turbo_mhz=[64],
                            repetitions=1, confirm=True)
        self.ram[turbo.BOX+5] = 1
        writes = self.writes.copy()
        with self.assertRaisesRegex(RuntimeError, r"restoration to \$8F pending"):
            await turbo.shutdown(self.get, self.put)
        self.assertEqual(self.writes, writes)
        self.assertEqual(reu.MACHINE.turbo_original, 0x8f)
        self.ram[turbo.BOX+5] = 0
        await turbo.shutdown(self.get, self.put)
        reu.MACHINE.require_ready()
        self.assertEqual(self.writes, writes+[turbo.REG])
        self.assertEqual(self.ram[turbo.REG], 0x8f)
        self.assertIsNone(reu.MACHINE.turbo_original)

    async def test_shutdown_after_standalone_benchmark(self):
        self.lost = True
        with self.assertRaises(asyncio.CancelledError):
            await self.call("benchmark", address="0", length=64, turbo_mhz=[64],
                            repetitions=1, confirm=True)
        self.assertIsNone(reu.MACHINE.turbo_original)
        self.assertIsNotNone(reu.MACHINE.benchmark_pending)
        writes = self.writes.copy()
        self.ram[turbo.BOX+5] = 1
        with self.assertRaisesRegex(RuntimeError, "Unconfirmed TB01"):
            await turbo.shutdown(self.get, self.put)
        self.assertIsNotNone(reu.MACHINE.benchmark_pending)
        self.ram[turbo.BOX+5] = 0
        await turbo.shutdown(self.get, self.put)
        reu.MACHINE.require_ready()
        self.assertEqual(self.writes, writes)

    async def test_staging_failure_requires_explicit_verified_rollback(self):
        async def lost(path, **params):
            await self.put(path, **params)
            raise asyncio.CancelledError

        opts = dict(address="0", length=32, turbo_mhz=[8], repetitions=1, confirm=True)
        with self.assertRaises(asyncio.CancelledError):
            await turbo.execute("benchmark", opts, self.get, lost)
        with self.assertRaisesRegex(RuntimeError, "Unconfirmed"):
            reu.MACHINE.require_ready()
        with self.assertRaisesRegex(RuntimeError, "Unissued"):
            await reu.execute("reu_detect", {}, self.get, self.put)
        rollback = dict(rollback_staged_token=True)
        with patch.dict(os.environ, C64_TURBO="0"), self.assertRaises(ValueError):
            await reu.execute("reu_detect", rollback, self.get, self.put)
        for pos in (0xc500, 0xc505, 0xc506, 0xc508, 0xc50c, 0xd031):
            self.ram[pos] ^= 1
            with self.assertRaises(RuntimeError):
                await reu.execute("reu_detect", rollback, self.get, self.put)
            self.ram[pos] ^= 1
        self.assertEqual(self.writes, [turbo.BOX+6])
        with self.assertRaises(asyncio.CancelledError):
            await reu.execute("reu_detect", rollback, self.get, lost)
        with self.assertRaises(RuntimeError):
            reu.MACHINE.require_ready()
        result = await reu.execute("reu_detect", {}, self.get, self.put)
        self.assertTrue(result["staging_cleared"])
        reu.MACHINE.require_ready()
        self.assertEqual(self.writes, [turbo.BOX+6]*2)
        self.assertEqual(self.ram[0xc506], self.ram[0xc50c])
        self.assertEqual((await self.call("benchmark", **opts))["errors"], 0)

    async def test_failed_set_and_rollback_allow_only_verified_restore(self):
        import c64_ultimate_mcp as server

        async def double_failure(path, **params):
            if not self.writes:
                await self.put(path, **params)
            raise ConnectionError

        with self.assertRaises(ConnectionError):
            await turbo.execute("turbo_set", dict(confirm=True, mhz=1), self.get, double_failure)
        self.assertEqual(self.ram[turbo.REG], 0x80)
        with self.assertRaisesRegex(RuntimeError, "blocked"):
            reu.MACHINE.require_ready()
        with patch.object(server, "api_get", self.get), patch.object(server, "api_put", self.put):
            for name, args in [("reset_machine", {}), ("turbo_set", dict(mhz=8, confirm=True)),
                               ("turbo_set", dict(restore=True, confirm=False))]:
                self.assertIn("blocked", (await server.call_tool(name, args))[0].text)
            self.assertEqual(self.writes, [turbo.REG])
            await server.call_tool("turbo_set", dict(restore=True, confirm=True))
        self.assertEqual(self.ram[turbo.REG], 0x8f)
        reu.MACHINE.require_ready()
        self.assertIsNone(reu.MACHINE.turbo_original)

    async def test_shutdown_retries_failed_restore(self):
        await self.call("turbo_set", mhz=1, confirm=True)
        self.fail = True
        with self.assertRaises(ConnectionError):
            await self.call("turbo_set", restore=True, confirm=True)
        with self.assertRaises(RuntimeError):
            reu.MACHINE.require_ready()
        await turbo.shutdown(self.get, self.put)
        self.assertEqual(self.ram[turbo.REG], 0x8f)
        reu.MACHINE.require_ready()

    async def test_shutdown_checks_reu_and_bp01_even_without_turbo(self):
        import asm_debug
        from test_reu import FakeReader

        fake = FakeReader()
        reu.MACHINE.pending = reu.PendingCommand(reu.FETCH, 1, bytes([0, 0, 0, 1]))
        with self.assertRaisesRegex(RuntimeError, "Unconfirmed REU2"):
            await turbo.shutdown(fake.get, fake.put)
        self.assertIsNotNone(reu.MACHINE.pending)
        fake.box[6:12] = bytes([1, 1, 0, 0, 0, 1])
        await turbo.shutdown(fake.get, fake.put)
        reu.MACHINE.require_ready()
        self.assertFalse(fake.writes)

        self.ram[0xc400:0xc410] = bytes.fromhex("42503031ca6500010101003412000000")
        reu.MACHINE.checkpoint_pending = asm_debug.PendingCheckpoint(
            "CA650001", "detach", 1, "1234")
        with self.assertRaisesRegex(RuntimeError, "Unconfirmed BP01"):
            await turbo.shutdown(self.get, self.put)
        self.assertIsNotNone(reu.MACHINE.checkpoint_pending)
        self.ram[0xc408] = 2
        await turbo.shutdown(self.get, self.put)
        reu.MACHINE.require_ready()
        self.assertFalse(self.writes)
