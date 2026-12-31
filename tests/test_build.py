"""Milestone numbering and consistency across a development build."""
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import c64_ultimate_mcp as server
from scripts.stamp_build import FIELDS, RECORD, ROOT, closed_milestones, stamp


class BuildVersion(unittest.TestCase):
    def test_checkout(self):
        number = int(server.__version__.rsplit(".", 1)[1])
        version = stamp(ROOT, number, set(), check=True)
        self.assertEqual(server.app.create_initialization_options().server_version, version)
        history = (ROOT / "BUILDS.md").read_text(encoding="utf-8")
        self.assertIn(f"| {version} | [#{number}](", history)

    def test_minor_only_moves_when_milestones_close(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "BUILDS.md").write_text(RECORD + "none\n", encoding="utf-8")
            for name in FIELDS:
                (root / name).parent.mkdir(exist_ok=True)
                shutil.copyfile(ROOT / name, root / name)
            self.assertEqual(stamp(root, 19, set()), "0.1.19")
            self.assertEqual(stamp(root, 20, set()), "0.1.20")
            with self.assertRaises(ValueError):
                stamp(root, 20, {1}, check=True)
            self.assertEqual(stamp(root, 20, set(), check=True), "0.1.20")
            self.assertEqual(stamp(root, 21, {1}), "0.2.21")
            self.assertEqual(stamp(root, 22, {1}), "0.2.22")
            self.assertEqual(stamp(root, 23, set()), "0.2.23")
            self.assertEqual(stamp(root, 24, {1, 2}), "0.3.24")
            self.assertEqual(stamp(root, 24, set(), check=True), "0.3.24")

    @patch("scripts.stamp_build.subprocess.run")
    def test_fetch_closed_milestones(self, run):
        run.return_value.stdout = "2\n1\n2\n"
        self.assertEqual(closed_milestones(), {1, 2})
        command = run.call_args.args[0]
        self.assertIn("--paginate", command)
        self.assertIn("state=closed", " ".join(command))
        run.side_effect = subprocess.CalledProcessError(1, "gh")
        with self.assertRaises(subprocess.CalledProcessError):
            closed_milestones()

    def test_reject_invalid_numbers(self):
        for number, closed in [(0, set()), (-1, set()), (19, {0})]:
            with self.subTest(number=number, closed=closed), self.assertRaises(ValueError):
                stamp(ROOT, number, closed, check=True)
