"""End-to-end synthetic PAK checks. Never connect to a C64U."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"scripts"))
import station64_fixture as fixture


class Station(unittest.TestCase):
    def test_reject_overlap_before_output(self):
        layout = fixture.layouts()
        layout["regions"][1]["address"] = "0001FF"
        with self.assertRaisesRegex(ValueError, "overlap"):
            fixture.reu_regions.memory_map(layout, fixture.CAPACITIES)

    @unittest.skipUnless(shutil.which("ca65") and shutil.which("ld65"), "requires cc65")
    def test_episode(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"episode"
            report = fixture.build(out)
            with self.assertRaises(FileExistsError):
                fixture.build(out)
            self.assertEqual(report["change"]["address"], "01082A")
            self.assertEqual(report["pak_offset"], 0x102A)
            self.assertEqual(report["region"], "Episode_1")
            self.assertEqual(report["transfer"], 2)
            label = report["checkpoint"]
            self.assertEqual(label["name"], "chunk1")
            line = (out/label["file"]).read_text().splitlines()[label["line"]-1]
            self.assertEqual(line, "chunk1:")
            log = json.loads((out/"trace.json").read_text())
            events = log["events"]
            self.assertEqual([e["verification"] for e in events], ["passed", "failed", "passed"])
            self.assertEqual(events[1]["checkpoint"], label["address"])
            self.assertEqual(events[1]["mismatch"], "01082A")
            before = (out/"before.reu").read_bytes()
            expected = (out/"expected.reu").read_bytes()
            self.assertEqual(expected, before[:0xf800]+(out/"episode.pak").read_bytes()+before[0x12800:])
            changed = bytearray(expected)
            changed[0x1082a] ^= 1
            self.assertTrue((out/"actual.reu").read_bytes() == changed)

    @unittest.skipUnless(all(shutil.which(c) for c in ("ca65", "ld65", "x64sc")), "requires cc65 and VICE")
    def test_real_transfers(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"episode"
            fixture.build(out)
            (out/"vice").mkdir()
            for prg, result in [("episode.prg", "expected.reu"), ("fault.prg", "actual.reu")]:
                with self.subTest(prg=prg):
                    self.emulate(out, prg, result)

    def emulate(self, out, prg, result):
        shutil.copyfile(out/prg, out/"run.prg")
        shutil.copyfile(out/"before.reu", out/"image.reu")
        (out/"basic.bin").write_bytes((out/prg).read_bytes()[2:8194])
        (out/"chargen.bin").write_bytes(bytes(4096))
        subprocess.run(["ca65", str(ROOT/"tests/station_rom.s"), "--bin-include-dir", str(out),
                        "-o", "rom.o"], cwd=out, check=True)
        subprocess.run(["ld65", "-t", "none", "-S", "0xe000", "rom.o", "-o", "kernal.bin"],
                       cwd=out, check=True)
        proc = subprocess.run([
            "x64sc", "-console", "-warp", "+sound", "-debugcart",
            "-kernal", str(out/"kernal.bin"), "-basic", str(out/"basic.bin"),
            "-chargen", str(out/"chargen.bin"), "-reusize", "256", "-reuimagerw",
            "-reuimage", str(out/"image.reu"), "-reu", "-limitcycles", "3000000",
        ], cwd=out, capture_output=True, text=True, timeout=15,
            env={**os.environ, "XDG_STATE_HOME": str(out), "XDG_CONFIG_HOME": str(out), "HOME": str(out)})
        log = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, log[-1200:])
        self.assertIn("DBGCART: EXIT(0)", log.upper(), log[-1200:])
        self.assertTrue((out/"image.reu").read_bytes() == (out/result).read_bytes(),
                        "Unexpected REU contents after STASH")
