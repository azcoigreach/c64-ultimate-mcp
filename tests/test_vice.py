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
    def test_turbo_probe(self):
        self.run_image(["-D", "SIM"], program="examples/turbo_probe.s", rom="tests/turbo_rom.s")

    def test_fetch(self):
        self.run_image([])

    def test_interactive_write_compare_and_restore(self):
        self.run_image(["-D", "READBACK"])

    def test_trace_ring_wrap_and_mismatch(self):
        self.run_image(["-D", "READBACK", "-D", "TRACE"])

    def test_scratch_diagnostic(self):
        self.run_image(["-D", "SELFTEST", "-D", "SIM"])

    def test_alias_detection(self):
        self.run_image(["-D", "SELFTEST", "-D", "SIM", "-D", "ALIAS"], 8192)

    def test_checkpoint_resume_and_detach(self):
        for flags in ([], ["-D", "EXPIRE"]):
            self.run_image(flags, program="examples/checkpoint_demo.s", rom="tests/checkpoint_rom.s")

    def run_image(self, flags, size=16384, program="examples/reu_reader.s", rom="tests/reader_rom.s"):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            for source, start, output in [
                (program, "0x07ff", "reader.prg"),
                (rom, "0xe000", "kernal.bin"),
            ]:
                subprocess.run(["ca65", *flags, str(ROOT/source), "--bin-include-dir", temp,
                                "-o", "test.o"], cwd=work, check=True)
                subprocess.run(["ld65", "-t", "none", "-S", start, "test.o", "-o", output],
                               cwd=work, check=True)
            (work/"basic.bin").write_bytes(bytes(8192))
            (work/"chargen.bin").write_bytes(bytes(4096))
            with (work/"image.reu").open("wb") as image:
                image.truncate(size*1024)
                for bank in range(size // 64):
                    image.seek(bank * 65536 + 0x7fff)
                    image.write(bytes([(bank * 17 + 31) & 255]))
                for offset, value in [(0xff80, 0xab), (0xffff, 0xcd), (0x10000, 0xef),
                                      (0x1007f, 0x12), (0xffff00, 0x39), (0xffffff, 0xae)]:
                    image.seek(offset % (size*1024))
                    image.write(bytes([value]))
            before = (work/"image.reu").read_bytes()
            self.assertLessEqual((work/"reader.prg").stat().st_size, 1026)
            # Keep VICE state isolated. VICE 3.9 can crash when switching log files on startup.
            (work/"vice").mkdir()
            result = subprocess.run([
                "x64sc", "-console", "-warp", "+sound", "-debugcart",
                "-kernal", str(work/"kernal.bin"), "-basic", str(work/"basic.bin"),
                "-chargen", str(work/"chargen.bin"), "-reusize", str(size), "-reuimagerw",
                "-reuimage", str(work/"image.reu"), "-reu", "-limitcycles", "3000000",
            ], cwd=work, capture_output=True, text=True, timeout=15,
                env={**os.environ, "XDG_STATE_HOME": temp, "XDG_CONFIG_HOME": temp, "HOME": temp})
            log = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, log[-1800:])
            self.assertIn("DBGCART: EXIT(0)", log.upper(), log[-1500:])
            self.assertTrue(before == (work/"image.reu").read_bytes(), "REU data changed")
