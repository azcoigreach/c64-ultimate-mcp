import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import asm_debug
import c64_ultimate_mcp as server
import reu


class Symbols(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def test_space_and_stale(self):
        path = self.root/"data.lbl"
        path.write_text("al 010000 .episode\nal 010001 .episode\n")
        args = dict(path=str(path), space="reu", name="episode")
        result = asm_debug.symbols(args)
        self.assertEqual([m["address"] for m in result["matches"]], ["010000", "010001"])
        with self.assertRaises(ValueError):
            asm_debug.symbols(dict(args, space="c64"))
        path.write_text("al 010001 .other\n")
        with self.assertRaisesRegex(ValueError, "Stale"):
            asm_debug.symbols(dict(args, sha256=result["sha256"]))

    @unittest.skipUnless(shutil.which("ca65") and shutil.which("ld65"), "requires cc65")
    def test_actual_ld65_scopes_and_spans_without_sources(self):
        source = self.root/"two scopes.s"
        source.write_text("".join(f".proc {name}\nagain: lda #1\nrts\n.endproc\n" for name in ("first","second")))
        subprocess.run(["ca65", "-g", source, "-o", "test.o"], cwd=self.root, check=True)
        subprocess.run(["ld65", "-t", "none", "-S", "0x2000", "test.o", "--dbgfile", "test.dbg",
                        "-Ln", "test.lbl", "-o", "test.bin"], cwd=self.root, check=True)
        source.unlink()
        args = dict(path=str(self.root/"test.dbg"), space="c64")
        hits = asm_debug.symbols(dict(args, name="again"))["matches"]
        self.assertEqual({m["scope"] for m in hits}, {"first","second"})
        match = asm_debug.symbols(dict(args, address="2001"))["matches"][0]
        self.assertEqual((match["file"],match["line"]), (str(source),2))
        self.assertTrue(asm_debug.symbols(dict(args,path=str(self.root/"test.lbl"),address="2000"))["matches"])


@patch.dict(os.environ, C64_DEBUG="1")
class Checkpoints(unittest.IsolatedAsyncioTestCase):
    async def test_confirm_and_detach(self):
        box = bytearray.fromhex("42503031ca6500010101003412000000")
        writes = []

        async def read(addr, n):
            return bytes(box)

        async def send(addr, data):
            i = addr-asm_debug.MAILBOX
            writes.append(i)
            box[i:i+len(data)] = data
            if i == 15:
                box[8] = 2 if data == b"\x02" else 0

        args = dict(action="detach", build="CA650001", confirm=True, sequence=1)
        for override in [dict(build="00000000"), dict(sequence=2), dict(confirm=False)]:
            with self.assertRaises((ValueError, RuntimeError)):
                await asm_debug.checkpoint({**args, **override}, read, send)
        self.assertEqual(writes, [])
        result = await asm_debug.checkpoint(args, read, send)
        self.assertEqual(result["state"], "detached")
        self.assertEqual(writes,[13,15])

    async def test_lost_checkpoint_action_blocks_mutations_until_confirmed(self):
        for action, failure in [("resume", asyncio.CancelledError), ("detach", ConnectionError)]:
            with self.subTest(action=action), patch.object(reu, "MACHINE", reu.MachineSession()):
                box = bytearray.fromhex("42503031ca6500010101003412000000")
                writes = []

                async def get(path, **kwargs):
                    return {"data": box.hex()}

                async def put(path, address, data):
                    i = int(address, 16) - asm_debug.MAILBOX
                    writes.append(i)
                    box[i:i+len(data)//2] = bytes.fromhex(data)
                    if i == 15:
                        raise failure
                    return {"errors": []}

                mailbox = reu.Mailbox(get, put, reu.MAX_SIZE)
                args = dict(action=action, build="CA650001", sequence=1, confirm=True)
                with self.assertRaises(failure):
                    await asm_debug.checkpoint(args, mailbox.read, mailbox.send)
                with (patch.object(server, "api_get", get), patch.object(server, "api_put", put)):
                    reply = await server.call_tool("reset_machine", {})
                    self.assertIn("blocked", reply[0].text)
                    status = dict(action="status", build="CA650001")
                    reply = await server.call_tool("debug_checkpoint", status)
                    self.assertEqual(json.loads(reply[0].text)["pending"], action)
                    box[4] ^= 1
                    with self.assertRaises(RuntimeError):
                        await reu.MACHINE.reconcile(get)
                    box[4] ^= 1
                    with self.assertRaises(RuntimeError):
                        await reu.MACHINE.reconcile(get)
                    if action == "resume":
                        box[9] = 2
                        reply = await server.call_tool("debug_checkpoint", status)
                        self.assertEqual(json.loads(reply[0].text)["sequence"], 2)
                    else:
                        box[8] = 2
                        self.assertTrue(await reu.MACHINE.reconcile(get))
                    reu.MACHINE.require_ready()
                    self.assertEqual(writes, [13, 15])

    async def test_cancel_before_action_delivery_recovers_on_automatic_detach(self):
        box = bytearray.fromhex("42503031ca6500010101003412000000")

        async def read(addr, length):
            return bytes(box)

        async def send(addr, data):
            if addr == asm_debug.MAILBOX+15:
                raise asyncio.CancelledError
            box[13:15] = data

        with patch.object(reu, "MACHINE", reu.MachineSession()):
            args = dict(action="resume", build="CA650001", confirm=True, sequence=1)
            with self.assertRaises(asyncio.CancelledError):
                await asm_debug.checkpoint(args, read, send)
            self.assertEqual(box[15], 0)
            status = dict(action="status", build=args["build"])
            self.assertEqual((await asm_debug.checkpoint(status, read, send))["pending"], "resume")
            box[8] = 2  # bp_tick falls through to bp_detach after eight wraps.
            self.assertEqual((await asm_debug.checkpoint(status, read, send))["state"], "detached")
            reu.MACHINE.require_ready()

    async def test_lost_sequence_write_waits_for_timeout(self):
        box = bytearray.fromhex("42503031ca6500010101003412000000")

        async def read(addr, length):
            return bytes(box)

        async def send(addr, data):
            self.assertEqual(addr, asm_debug.MAILBOX+13)
            box[13:15] = data
            raise ConnectionError

        with patch.object(reu, "MACHINE", reu.MachineSession()):
            args = dict(action="detach", build="CA650001", confirm=True, sequence=1)
            with self.assertRaises(ConnectionError):
                await asm_debug.checkpoint(args, read, send)
            with self.assertRaisesRegex(RuntimeError, "blocked"):
                reu.MACHINE.require_ready()
            status = dict(action="status", build=args["build"])
            self.assertEqual((await asm_debug.checkpoint(status, read, send))["pending"], "staging")
            box[8] = 2
            self.assertEqual((await asm_debug.checkpoint(status, read, send))["state"], "detached")
            reu.MACHINE.require_ready()
