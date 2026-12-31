from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator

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
    def test_search_tool_schema(self):
        schema = next(t.inputSchema for t in reu.definitions() if t.name == "reu_search")
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        live = dict(source="reader", format="hex", query="ABCD")
        image = dict(source="image", image="episode.reu", format="text", query="TEST")
        for args, limit in [(live, reu.MAX_READ), (image, reu.MAX_SIZE)]:
            for selection in [dict(address="0", length=limit),
                              dict(region=dict(CROSS, address="0", length=limit))]:
                validator.validate({**args, **selection})
            for invalid in [{}, dict(address="0"), dict(length=3),
                            dict(region=CROSS, length=1), dict(region=CROSS, address="0"),
                            dict(region=CROSS, address="0", length=1),
                            dict(address="0", length=limit+1),
                            dict(region=dict(CROSS, address="0", length=limit+1))]:
                self.assertFalse(validator.is_valid({**args, **invalid}), invalid)
        for invalid in [dict(live, image="episode.reu"), dict(live, query="ABC"),
                        dict(image, image=""), dict(image, query="A"*257),
                        dict(live, source="image")]:
            self.assertFalse(validator.is_valid(dict(invalid, region=CROSS)), invalid)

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


class SourceSchemaTests(unittest.TestCase):
    def test_image_paths_required_only_for_image_sources(self):
        schemas = {t.name: t.inputSchema for t in reu.definitions()}
        for name in ("reu_read", "reu_checksum", "reu_verify"):
            with self.subTest(tool=name):
                validator = Draft202012Validator(schemas[name])
                fields = dict(expected="00") if name == "reu_verify" else dict(length=1)
                for source in ("reader", "image"):
                    args = dict(source=source, address="0", **fields)
                    self.assertEqual(validator.is_valid(args), source == "reader")
                    self.assertEqual(validator.is_valid(dict(args, image="test.reu")), source == "image")
                    self.assertFalse(validator.is_valid(dict(args, image="")))
