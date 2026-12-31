"""Offline ld65 lookups and the opt-in cooperative BP01 checkpoint protocol."""
import asyncio
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
import shlex

from mcp.types import Tool

import reu

MAILBOX = 0xC400
LIMIT = 1024


def definitions():
    return [
        Tool(name="asm_symbols", description=(
            "Read an ld65 .dbg or VICE .lbl file in an explicit C64 or REU address space. "
            "Filter by hex address or exact name. Pin the file with its SHA-256 digest."),
            inputSchema={"type": "object", "properties": {
                "path": {"type": "string", "minLength": 1},
                "space": {"enum": ["c64", "reu"]},
                "address": {"type": "string", "pattern": "^[0-9a-fA-F]{1,6}$"},
                "name": {"type": "string", "minLength": 1},
                "sha256": {"type": "string", "pattern": "^[0-9a-fA-F]{64}$"}},
                "required": ["path", "space"], "additionalProperties": False}),
        Tool(name="debug_checkpoint", description=(
            "Inspect a cooperative BP01 stop. Resume or detach only the specified build "
            "and stop sequence. Requires C64_DEBUG=1 and an instrumented program."),
            inputSchema={"type": "object", "properties": {
                "action": {"enum": ["status", "resume", "detach"]},
                "build": {"type": "string", "pattern": "^[0-9a-fA-F]{8}$"},
                "sequence": {"type": "integer", "minimum": 1, "maximum": 65535},
                "confirm": {"type": "boolean", "const": True}},
                "required": ["action", "build"], "additionalProperties": False,
                "if": {"properties": {"action": {"enum": ["resume", "detach"]}}},
                "then": {"required": ["sequence", "confirm"]}})
    ]


def records(text):
    tables = {tag: {} for tag in ("file", "seg", "span", "line", "scope", "sym")}
    for row in text.splitlines():
        fields = row.split(None, 1)
        if not fields or fields[0] not in tables:
            continue
        lexer = shlex.shlex(fields[1], posix=True)
        lexer.whitespace = ","
        lexer.whitespace_split = True
        lexer.commenters = ""
        values = dict(part.strip().split("=", 1) for part in lexer)
        group = tables[fields[0]]
        if values["id"] in group:
            raise ValueError("Duplicate debug record")
        group[values["id"]] = values
    return tables


def debug_rows(text, target):
    db = records(text)

    def location(line):
        if not line:
            return {}
        filename = db["file"].get(line["file"], {}).get("name")
        return dict(file=filename, line=int(line["line"]))

    def scope_name(key):
        names, seen = [], set()
        while key in db["scope"]:
            if key in seen:
                raise ValueError("Cyclic ld65 scope")
            seen.add(key)
            item = db["scope"][key]
            if item.get("name"):
                names.append(item["name"])
            key = item.get("parent")
        return "::".join(reversed(names))

    for sym in db["sym"].values():
        if "val" not in sym or sym.get("type") != "lab":
            continue
        address = int(sym["val"], 0)
        if target is not None and address != target:
            continue
        definition = sym.get("def", "").split("+")[0]
        yield address, dict(name=sym["name"], scope=scope_name(sym.get("scope")),
                            segment=db["seg"].get(sym.get("seg"), {}).get("name"),
                            **location(db["line"].get(definition)))
    if target is None:
        return
    # One instruction can have both a macro definition and a call site.
    for line in db["line"].values():
        for key in line.get("span", "").split("+"):
            span = db["span"].get(key)
            if not span:
                continue
            segment = db["seg"][span["seg"]]
            start = int(segment["start"], 0) + int(span["start"], 0)
            if start <= target < start+int(span["size"], 0):
                yield target, dict(name=None, segment=segment["name"], **location(line))


def label_rows(text):
    for row in text.splitlines():
        if not row.strip() or row.lstrip().startswith(";"):
            continue
        match = re.fullmatch(r"\s*al\s+(?:[Cc]:)?([0-9a-fA-F]{1,6})\s+\.?([^\s]+)\s*", row)
        if not match:
            raise ValueError("Expected ld65 -Ln labels")
        yield int(match[1], 16), dict(name=match[2])


def symbols(args):
    path, space = Path(args["path"]), args["space"]
    if space not in ("c64", "reu") or path.suffix.lower() not in (".lbl", ".dbg") or not path.is_file():
        raise ValueError("Choose a .dbg or .lbl and c64 or reu address space")
    width = 4 if space == "c64" else 6
    target = None
    if "address" in args:
        if not re.fullmatch("[0-9a-fA-F]{1,6}", args["address"]):
            raise ValueError("Use a hexadecimal address")
        target = int(args["address"], 16)
        if target >= 16**width:
            raise ValueError("Address outside selected space")
    with path.open("rb") as handle:
        raw = handle.read(8*1024*1024+1)
    if len(raw) > 8*1024*1024:
        raise ValueError("Symbol file exceeds 8 MiB")
    fingerprint = sha256(raw).hexdigest()
    if "sha256" in args and args["sha256"].lower() != fingerprint:
        raise ValueError("Stale symbol file")
    text = raw.decode("utf-8-sig")
    rows = debug_rows(text, target) if path.suffix.lower() == ".dbg" else label_rows(text)
    hits = []
    for address, entry in rows:
        if target is not None and address != target or "name" in args and entry["name"] != args["name"]:
            continue
        if not 0 <= address < 16**width:
            raise ValueError("Symbol outside selected space")
        if len(hits) == LIMIT:
            raise ValueError("Too many matches. Filter by address or name.")
        hits.append(dict(address=f"{address:0{width}X}", **entry))
    return dict(format="LDS1", space=space, sha256=fingerprint, matches=hits)


async def checkpoint_status(read, build):
    raw = await read(MAILBOX, 16)
    if raw[:4] != b"BP01" or raw[4:8].hex() != build.lower():
        raise RuntimeError("Missing checkpoint or stale build")
    if raw[8] > 2:
        raise RuntimeError("Invalid checkpoint state")
    return dict(build=raw[4:8].hex().upper(), state=("running", "paused", "detached")[raw[8]],
                sequence=int.from_bytes(raw[9:11], "little"),
                address=f"{int.from_bytes(raw[11:13], 'little'):04X}", space="c64")


@dataclass(frozen=True)
class PendingCheckpoint:
    build: str
    action: str
    sequence: int
    address: str

    def completed(self, status):
        if status["build"] != self.build:
            return False
        if status["sequence"] == self.sequence and status["address"] == self.address:
            return (status["state"] == "detached" or
                    (self.action == "resume" and status["state"] == "running"))
        # BP01 sequences increase monotonically until detach.
        return self.action == "resume" and status["sequence"] > self.sequence

    async def confirm(self, read):
        if not self.completed(await checkpoint_status(read, self.build)):
            raise RuntimeError("BP01 action still pending. Keep the helper running.")


async def checkpoint(args, read, send):
    if os.getenv("C64_DEBUG") != "1":
        raise ValueError("Enable C64_DEBUG=1 for an instrumented build")
    action = args["action"]
    if action not in ("status", "resume", "detach"):
        raise ValueError("Unknown checkpoint action")

    before = await checkpoint_status(read, args["build"])
    pending = reu.MACHINE.checkpoint_pending
    if action == "status":
        if pending is not None:
            if pending.completed(before):
                reu.MACHINE.checkpoint_pending = None
            else:
                before["pending"] = pending.action
        return before
    reu.MACHINE.require_ready()
    if (args.get("confirm") is not True or before["state"] != "paused"
            or not before["sequence"] or before["sequence"] != args.get("sequence")):
        raise ValueError("Confirm the current paused checkpoint sequence")
    # A lost sequence write must also keep the mailbox reserved until
    # BP01 leaves this stop (including its normal timeout detach).
    reu.MACHINE.checkpoint_pending = PendingCheckpoint(
        before["build"], "staging", before["sequence"], before["address"])
    await send(MAILBOX+13, before["sequence"].to_bytes(2, "little"))
    if await checkpoint_status(read, args["build"]) != before:
        raise RuntimeError("Checkpoint changed during staging")
    pending = PendingCheckpoint(before["build"], action, before["sequence"], before["address"])
    # A cancelled PUT may already have applied. Never retry it automatically.
    reu.MACHINE.checkpoint_pending = pending
    await send(MAILBOX+15, bytes([1 if action == "resume" else 2]))
    for _ in range(8):
        result = await checkpoint_status(read, pending.build)
        if pending.completed(result):
            reu.MACHINE.checkpoint_pending = None
            return result
        await asyncio.sleep(.025)
    raise RuntimeError("Checkpoint not acknowledged. Inspect status before retrying.")
