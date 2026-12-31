import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import reu
from test_reu import FakeReader


class Snapshots(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.image = self.root/"source.reu"
        self.image.write_bytes(bytes(131072))
        self.saved = self.root/"base.reusnap"
        self.source = dict(source="image", image=str(self.image))
        self.args = dict(baseline=str(self.saved), current=str(self.image))

    async def save(self, **scope):
        args = dict(self.source, output=str(self.saved), **scope)
        return await reu.execute("reu_snapshot", args, None, None)

    async def compare(self, **args):
        return await reu.execute("reu_diff", {**self.args, **args}, None, None)

    async def test_whole_and_bank_runs(self):
        meta = await self.save()
        result = await self.compare()
        self.assertTrue(result["equal"])
        self.assertEqual(result["baseline"]["crc32"], meta["crc32"])
        self.assertEqual(result["baseline"]["timestamp"], meta["timestamp"])
        before = self.saved.read_bytes()
        with self.image.open("r+b") as f:
            for pos in (0, 65535, 65536, 65537, 131071):
                f.seek(pos)
                f.write(b"X")
        diff = await self.compare()
        self.assertEqual(diff["changed"], 5)
        self.assertEqual([x["changed"] for x in diff["banks"]], [2, 3])
        self.assertEqual([(x["address"], x["length"]) for x in diff["ranges"]],
                         [("000000", 1), ("00FFFF", 1), ("010000", 2), ("01FFFF", 1)])
        self.assertEqual((await self.compare(address="FFFF", length=2))["changed"], 2)
        with self.assertRaises(FileExistsError):
            await self.save()
        self.assertEqual(self.saved.read_bytes(), before)

    async def test_short_corrupt_and_mismatched_extents(self):
        await self.save(address="FFFF", length=4)
        with self.assertRaises(ValueError):
            await self.compare()
        self.assertTrue((await self.compare(address="FFFF", length=4))["equal"])
        with self.assertRaises(ValueError):
            await self.compare(address="FFFE", length=1)
        raw = self.saved.read_bytes()
        for corrupt in (raw[:-1], raw+b"X", raw[:-1]+b"X", raw.replace(b"FFFF", b"FFFE")):
            self.saved.write_bytes(corrupt)
            with self.assertRaises(ValueError):
                await self.compare(address="FFFF", length=1)
        self.saved.unlink()
        self.image.write_bytes(bytes(100))
        with self.assertRaises(ValueError):
            await self.save()
        self.assertFalse(self.saved.exists())

    async def test_bounded_output_and_raw_dump(self):
        await self.save()
        self.image.write_bytes(b"\0x"*65536)
        result = await self.compare()
        self.assertEqual((result["range_count"], len(result["ranges"])), (65536, 128))
        self.assertTrue(result["truncated"])
        for path, scope in [("copy.reu", {}), ("slice.bin", dict(address="FFFF", length=2))]:
            output = self.root/path
            args = dict(self.source, output=str(output), **scope)
            meta = await reu.execute("reu_dump", args, None, None)
            self.assertEqual(output.read_bytes(), b"x\0" if scope else self.image.read_bytes())
            self.assertTrue(meta["complete"])
            with self.assertRaises(FileExistsError):
                await reu.execute("reu_dump", args, None, None)

    async def test_concurrent_publication(self):
        results = await asyncio.gather(self.save(), self.save(), return_exceptions=True)
        self.assertEqual(sum(isinstance(r, FileExistsError) for r in results), 1)
        self.assertTrue((await self.compare())["equal"])
        self.assertEqual(set(self.root.iterdir()), {self.image, self.saved})

    @patch.dict(os.environ, C64_REU_READER="1")
    async def test_live_and_torn_capture(self):
        fake = FakeReader()
        args = dict(source="reader", address="FFFE", length=300, output=str(self.saved))
        async def changing(*a, **kwargs):
            self.assertTrue(reu.MACHINE.lock.locked())
            result = await fake.put(*a, **kwargs)
            if len(fake.writes) == 6:
                fake.memory[65536] ^= 1
            return result

        with self.assertRaisesRegex(RuntimeError, "Torn"):
            await reu.execute("reu_snapshot", args, fake.get, changing)
        self.assertFalse(self.saved.exists())
        meta = await reu.execute("reu_snapshot", args, fake.get, fake.put)
        self.assertEqual(meta["source"], "reader")
        self.image.write_bytes(fake.memory)
        self.assertTrue((await self.compare(address="FFFE", length=300))["equal"])

    async def test_full_capacity_and_final_byte(self):
        with self.image.open("wb") as f:
            f.truncate(reu.MAX_SIZE)
        await self.save()
        with self.image.open("r+b") as f:
            f.seek(-1, 2)
            f.write(b"Z")
        diff = await self.compare()
        self.assertEqual(diff["ranges"], [dict(bank="FF", address="FFFFFF", length=1,
                                               before="00", after="5A")])

    @patch.dict(os.environ, C64_REU_READER="1")
    async def test_reader_output_checks_precede_dma(self):
        args = dict(source="reader", address="0", length=1, output=str(self.image))
        for name in ("reu_dump", "reu_snapshot"):
            with self.assertRaises((ValueError, FileExistsError)):
                await reu.execute(name, args, None, None)
