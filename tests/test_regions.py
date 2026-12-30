from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

import reu
import reu_regions
from test_reu import FakeReader

CROSS = dict(name="Dialogue", address="00FFF0", length=32, state="allocated")


class MapTests(unittest.IsolatedAsyncioTestCase):
    def test_map_totals_and_lookup(self):
        regions = [dict(CROSS, name="Scratch", address="1FF00", length=256, state="reserved"), CROSS]
        args = dict(regions=regions, capacity_bytes=131072, address="010000")
        result = reu_regions.memory_map(args, reu.SIZES.values())
        self.assertEqual(result["selected"], CROSS)
        self.assertEqual(result["totals"], dict(allocated=32, reserved=256, free=0, unknown=130784))
        args["address"] = "010010"
        self.assertEqual(reu_regions.memory_map(args, reu.SIZES.values())["selected"]["state"], "unknown")

    def test_invalid_map(self):
        for entry in [dict(CROSS, name="x"), dict(CROSS, name="dialogue", address="0"),
                      dict(CROSS, name="x", length=0), dict(CROSS, name="x", address="1FFFF"),
                      dict(CROSS, name="x", address="0", state="occupied")]:
            with self.assertRaises(ValueError):
                reu_regions.memory_map(dict(capacity_bytes=131072, regions=[CROSS, entry]), reu.SIZES.values())

    async def test_overlaps_and_limit(self):
        result = await reu_regions.matches(bytes(300), bytes(3), 0x800000)
        self.assertEqual(result["match_count"], 298)
        self.assertEqual(result["matches"][-1], "80007F")
        self.assertTrue(result["truncated"])
        self.assertEqual((await reu_regions.matches(b"ababababa", b"ababa", 0))["matches"],
                         ["000000", "000002", "000004"])


class SearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_map_and_image_search(self):
        mapped = await reu.execute("reu_memory_map", dict(capacity_bytes=131072, regions=[CROSS]), None, None)
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp)/"episode.reu"
            data = bytearray(131072)
            data[65534:65538] = b"TEST"
            data[-4:] = b"TEST"
            image.write_bytes(data)
            args = dict(source="image", image=str(image), format="text", query="TEST")
            result = await reu.execute("reu_search", dict(args, region=mapped["regions"][0]), None, None)
            self.assertEqual(result["matches"], ["00FFFE"])
            self.assertEqual(result["region"], "Dialogue")
            result = await reu.execute("reu_search", dict(args, address="0", length=len(data)), None, None)
            self.assertEqual(result["matches"], ["00FFFE", "01FFFC"])
            with self.assertRaises(ValueError):
                await reu.execute("reu_search", dict(args, address="0", length=len(data)+1), None, None)

    @patch.dict(os.environ, {"C64_REU_READER": "1"})
    async def test_live_hex(self):
        fake = FakeReader()
        args = dict(source="reader", address="FFF0", length=32, format="hex", query="FEFF0100")
        result = await reu.execute("reu_search", args, fake.get, fake.put)
        self.assertEqual(result["matches"], ["00FFFE"])
        issued = list(fake.writes)
        for invalid in [dict(query="F"), dict(query=""), dict(length=4097), dict(region=CROSS),
                        dict(address="FFFFFF"), dict(format="text", query="π")]:
            with self.assertRaises(ValueError):
                await reu.execute("reu_search", {**args, **invalid}, fake.get, fake.put)
        self.assertEqual(issued, fake.writes)
