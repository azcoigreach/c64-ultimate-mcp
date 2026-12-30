"""Run the assembled reader on an emulated C64 with an original test ROM."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(all(shutil.which(cmd) for cmd in ("ca65", "ld65", "x64sc")),
                     "requires cc65 and VICE x64sc")
class EmulatedDMA(unittest.TestCase):
    def test_fetch(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            for source, start, output in [
                ("examples/reu_reader.s", "0x07ff", "reader.prg"),
                ("tests/reader_rom.s", "0xe000", "kernal.bin"),
            ]:
                subprocess.run(["ca65", str(ROOT/source), "--bin-include-dir", temp,
                                "-o", "test.o"], cwd=work, check=True)
                subprocess.run(["ld65", "-t", "none", "-S", start, "test.o", "-o", output],
                               cwd=work, check=True)
            (work/"basic.bin").write_bytes(bytes(8192))
            (work/"chargen.bin").write_bytes(bytes(4096))
            with (work/"image.reu").open("wb") as image:
                image.truncate(1 << 24)
                for offset, value in [(0xff80, 0xab), (0xffff, 0xcd), (0x10000, 0xef),
                                      (0x1007f, 0x12), (0xffff00, 0x39), (0xffffff, 0xae)]:
                    image.seek(offset)
                    image.write(bytes([value]))
            # Keep VICE state isolated. VICE 3.9 can crash when switching log files on startup.
            (work/"vice").mkdir()
            result = subprocess.run([
                "x64sc", "-console", "-warp", "+sound", "-debugcart",
                "-kernal", str(work/"kernal.bin"), "-basic", str(work/"basic.bin"),
                "-chargen", str(work/"chargen.bin"), "-reusize", "16384",
                "-reuimage", str(work/"image.reu"), "-reu", "-limitcycles", "500000",
            ], cwd=work, capture_output=True, text=True, timeout=15,
                env={**os.environ, "XDG_STATE_HOME": temp, "XDG_CONFIG_HOME": temp, "HOME": temp})
            log = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, log[-1800:])
            self.assertIn("DBGCART: EXIT(0)", log.upper(), log[-1500:])
