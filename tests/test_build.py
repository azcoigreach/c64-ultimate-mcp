"""Keep the package, inspector, server handshake and build history in sync."""
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import unittest

import c64_ultimate_mcp as server
from scripts.stamp_build import FIELDS, ROOT, stamp


class BuildVersion(unittest.TestCase):
    def test_checkout(self):
        series, number = server.__version__.rsplit(".", 1)
        version = stamp(ROOT, series, int(number), check=True)
        self.assertEqual(server.app.create_initialization_options().server_version, version)
        history = (ROOT / "BUILDS.md").read_text(encoding="utf-8")
        self.assertIn(f"| {version} | [#{number}](", history)

    def test_next_pr(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in FIELDS:
                (root / name).parent.mkdir(exist_ok=True)
                shutil.copyfile(ROOT / name, root / name)
            stamp(root, "0.2", 19)
            with self.assertRaises(ValueError):
                stamp(root, "0.2", 20, check=True)
            self.assertEqual(stamp(root, "0.2", 19, check=True), "0.2.19")
            self.assertEqual(stamp(root, "0.2", 20), "0.2.20")
            self.assertEqual(stamp(root, "0.3", 25), "0.3.25")
            self.assertEqual(stamp(root, "0.3", 25, check=True), "0.3.25")

    def test_reject_invalid_numbers(self):
        for series, number in [("v0.2", 19), ("0.2.19", 19), ("0.2", 0), ("0.2", -1)]:
            with self.subTest(series=series, number=number), self.assertRaises(ValueError):
                stamp(ROOT, series, number, check=True)
