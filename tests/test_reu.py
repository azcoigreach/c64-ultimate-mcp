import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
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
        for error in ({}, {"errors": ["offline"]}, config(size="1 GB")):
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
            self.assertIn(b"REU1", raw)
            self.assertIn(bytes.fromhex("a9918d01df"), raw)


class FakeReader:
    """A protocol double with 128 KiB of address-dependent data."""
    def __init__(self):
        self.box = bytearray(b"REU1" + bytes(7))
        self.writes = []
        self.memory = bytes(i // 65536 ^ (i & 255) for i in range(131072))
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
        index = int(address, 16) - reu.BOX
        self.writes.append(index)
        if self.mode == "error":
            return {"errors": ["disconnected"]}
        raw = bytes.fromhex(data)
        self.box[index:index+len(raw)] = raw
        if index == 5 and self.mode != "timeout":
            offset = int.from_bytes(self.box[8:], "little")
            self.page = self.memory[offset:offset+256]
            self.box[7] = self.box[6]
            self.box[5] = 2 if self.mode == "dma" else 0
        return {"errors": []}


@patch.dict(os.environ, {"C64_REU_READER": "1"})
class Operations(unittest.IsolatedAsyncioTestCase):
    async def test_tools(self):
        tools = await server.list_tools()
        self.assertEqual(len({t.name for t in tools}), len(tools))
        self.assertTrue({"reu_read", "reu_checksum", "reu_verify", "reu_detect", "read_memory"}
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
                await reu.fetch_pages(fake.get, fake.put, 0, 256, 131072)
