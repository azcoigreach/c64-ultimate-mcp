"""24-bit REU tools. A raw image and the cooperative C64 reader share one API."""
import asyncio
import os
import re
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from mcp.types import Tool

import reu_regions
import dma_trace
import reu_watch
import reu_snapshots

CATEGORY = "C64 and Cartridge Settings"
BANK = 65536
MAX_SIZE = 256 * BANK
PAGE = 256
MAX_READ = 4096
TRANSACTION_TIMEOUT = 30
SIZES = {**{f"{n} KB": n * 1024 for n in (128, 256, 512)},
         **{f"{n} MB": n * 1024**2 for n in (1, 2, 4, 8, 16)}}


def detect(response):
    """Accept both whole-category and per-item Ultimate configuration shapes."""
    if not isinstance(response, dict):
        raise ValueError("Invalid configuration response")
    if response.get("errors"):
        raise ValueError(f"REU configuration unavailable: {response['errors']}")
    settings = response.get(CATEGORY)
    if not isinstance(settings, dict):
        raise ValueError("Missing or malformed REU configuration")

    def current(key):
        value = settings.get(key)
        return value.get("current") if isinstance(value, dict) else value

    mode, size = current("RAM Expansion Unit"), current("REU Size")
    if mode not in ("Enabled", "Disabled", "GeoRAM Mode"):
        raise ValueError("Missing or unknown REU mode")
    enabled = mode == "Enabled"
    if enabled and (not isinstance(size, str) or size not in SIZES):
        raise ValueError(f"Unknown REU size: {size}")
    capacity = SIZES[size] if enabled else 0
    return dict(source="hardware", mode=mode, enabled=enabled,
                capacity_bytes=capacity, banks=capacity // BANK, capacity_tested=False)


def span(address, length, capacity=MAX_SIZE, *, limit=MAX_READ):
    if not isinstance(address, str) or not re.fullmatch(r"[0-9A-Fa-f]{1,6}", address):
        raise ValueError("Use 1–6 hex digits for the REU address")
    offset = int(address, 16)
    if type(length) is not int or not 1 <= length <= limit:
        raise ValueError(f"Length must be 1–{limit} bytes")
    if offset + length > capacity:
        raise ValueError("Range exceeds REU capacity")
    return offset


def image_bytes(filename, address, length, *, limit=MAX_READ):
    path = Path(filename)
    if path.suffix.lower() != ".reu" or not path.is_file():
        raise ValueError("Expected a local raw .reu image")
    with path.open("rb") as handle:
        before = os.fstat(handle.fileno())
        if before.st_size not in SIZES.values():
            raise ValueError("Expected a full 128 KiB–16 MiB power-of-two REU image")
        handle.seek(span(address, length, before.st_size, limit=limit))
        data = handle.read(length)
        after = os.fstat(handle.fileno())
        if len(data) != length or (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise ValueError("Image changed or truncated during read")
        return data


def report(offset, actual, expected=None):
    result = dict(address=f"{offset:06X}", length=len(actual),
                  crc32=f"{zlib.crc32(actual):08X}")
    if expected is not None:
        if len(actual) != len(expected):
            raise ValueError("Short read during verification")
        diff = [dict(address=f"{offset+i:06X}", expected=f"{want:02X}", actual=f"{got:02X}")
                for i, (want, got) in enumerate(zip(expected, actual)) if want != got]
        result.update(verified=not diff, mismatch_count=len(diff), mismatches=diff[:16])
    return result


# Dedicated reader in examples/reu_reader.s. Version 2 supports exact lengths.
BOX = 0xC000
BUFFER = 0xC100
MAGIC = b"REU2"
HEADER = 13
FETCH, STASH, COMPARE, TEST = range(1, 5)


@dataclass
class PendingCommand:
    operation: int
    token: int
    target: bytes
    restore_failed: bool = False

    def check_completion(self, header):
        if header[5:12] != bytes([0, self.token, self.token]) + self.target:
            raise RuntimeError("REU completion does not match the outstanding command")
        status = header[12]
        if status == 3:
            self.restore_failed = True
            raise dma_trace.TerminalFailure("RESTORE FAILED. Stop and preserve the backup at $C200.")
        if status > 1 or (status and self.operation == FETCH):
            raise dma_trace.TerminalFailure("DMA failed. Check the scratch area before retrying.")
        return status


@dataclass
class PendingStage:
    """Staging may be outstanding. No DMA command has been sent."""
    idle_fields: bytes
    payload: bytes = field(default=b"", repr=False)
    token: int | None = None
    restore_failed: bool = False

    def check_completion(self, header):
        if header[12] == 3:
            self.restore_failed = True
            raise dma_trace.TerminalFailure("RESTORE FAILED. Preserve the backup at $C200.")
        if header[5:] != self.idle_fields:
            raise RuntimeError("Unconfirmed REU staging")

    async def rollback_token(self, box):
        # This record exists only before the command byte has been attempted.
        if self.token is None:
            raise RuntimeError("No unissued request token to roll back")
        raw = await box.header()
        if raw[5:] == self.idle_fields:
            return  # A previous rollback may already have succeeded.
        expected = self.idle_fields[:1] + bytes([self.token]) + self.idle_fields[2:]
        if raw[5:] != expected or raw[5] != 0 or raw[6] == raw[7]:
            raise RuntimeError("Staged request changed. Refusing rollback.")
        if self.payload and await box.readback(raw, len(self.payload)) != self.payload:
            raise RuntimeError("Staged payload changed. Refusing rollback.")
        await box.heartbeat(raw)
        # Restore only req to its previous acknowledged value. The caller
        # rechecks the full idle header and heartbeat before clearing pending.
        await box.send(BOX + 6, self.idle_fields[1:2])


@dataclass
class MachineSession:
    """The hardware can outlive its caller. Access pending only under lock."""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending: PendingCommand | PendingStage | None = None
    checkpoint_pending: object | None = None
    benchmark_pending: object | None = None
    turbo_original: int | None = None
    turbo_restore_pending: bool = False
    watches: reu_watch.Watches = field(default_factory=reu_watch.Watches)
    history: dma_trace.History = field(default_factory=dma_trace.History)

    def require_ready(self, *, restoring_speed=False):
        if self.turbo_restore_pending and not restoring_speed:
            raise RuntimeError("Device blocked. Retry turbo_set with restore=true and confirm=true.")
        if self.checkpoint_pending is not None:
            raise RuntimeError("Device blocked by unconfirmed BP01 action. Check debug_checkpoint status.")
        if self.benchmark_pending is not None:
            raise RuntimeError("Unconfirmed TB01 command. Check with reu_detect before retrying.")
        if self.pending is not None:
            if self.pending.restore_failed:
                raise RuntimeError("RESTORE FAILED. Device blocked. Preserve the backup at $C200.")
            raise RuntimeError("Device blocked by an unconfirmed REU command. "
                               "Use reu_detect to check completion before retrying.")

    async def reconcile(self, get, *, rollback_put=None):
        if rollback_put is not None and self.benchmark_pending is not None:
            await self.benchmark_pending.rollback_token(Mailbox(get, rollback_put, MAX_SIZE))
        elif rollback_put is not None:
            if not isinstance(self.pending, PendingStage) or self.pending.token is None:
                raise RuntimeError("No unissued request token to roll back")
            if self.pending.restore_failed:
                self.require_ready()
            await self.pending.rollback_token(Mailbox(get, rollback_put, MAX_SIZE))
        if self.checkpoint_pending is not None:
            await self.checkpoint_pending.confirm(Mailbox(get, None, MAX_SIZE).read)
            self.checkpoint_pending = None
            return True
        if self.benchmark_pending is not None:
            await self.benchmark_pending.confirm(Mailbox(get, None, MAX_SIZE))
            self.benchmark_pending = None
            return True
        if self.pending is None:
            return False
        if self.pending.restore_failed:
            self.require_ready()
        # Confirmation is always read-only. Never resend a DMA command.
        try:
            box = Mailbox(get, None, MAX_SIZE)
            ready = await box.idle(self.pending)
            if isinstance(self.pending, PendingCommand):
                # Confirm the buffer is readable under the same completion.
                # This never declares a lost transfer's original payload verified.
                await box.readback(ready, self.pending.target[3] or PAGE)
            elif self.pending.payload:
                expected = self.pending.payload
                if await box.readback(ready, len(expected)) != expected:
                    raise RuntimeError("Unconfirmed staging buffer")
        except RuntimeError as exc:
            if self.pending.restore_failed:
                self.require_ready()
            raise RuntimeError("Device blocked. Cannot confirm REU completion. "
                               "Keep the helper running and preserve $C200.") from exc
        self.pending = None
        return True


MACHINE = MachineSession()


def scratch_read(args):
    """Permit inspection of the header and backup without touching I/O registers."""
    address, count = args.get("address"), args.get("length", 256)
    if not isinstance(address, str) or not re.fullmatch(r"[0-9A-Fa-f]{4}", address):
        return False
    start = int(address, 16)
    return type(count) is int and BOX <= start < start + count <= BOX + 0x300


class Mailbox:
    """One outstanding request, published only after staging and checking its data."""

    def __init__(self, get, put, capacity, *, subscription=None):
        self.subscription = subscription
        self.get = get
        self.put = put
        self.capacity = capacity
        self.pending = None

    async def read(self, addr, count):
        result = await self.get("/v1/machine:readmem", address=f"{addr:04X}", length=count)
        raw = result.get("data")
        if (result.get("errors") or not isinstance(raw, str) or len(raw) != 2 * count
                or not re.fullmatch(r"[a-fA-F0-9]+", raw)):
            raise RuntimeError(f"Invalid DMA read at ${addr:04X}: {result.get('errors')}")
        return bytes.fromhex(raw)

    async def send(self, addr, data):
        for i in range(0, len(data), 128):
            result = await self.put("/v1/machine:writemem", address=f"{addr+i:04X}",
                                    data=data[i:i+128].hex())
            if result.get("errors") != []:
                raise RuntimeError(f"Mailbox write failed: {result}")

    async def header(self):
        raw = await self.read(BOX, HEADER)
        if raw[:4] != MAGIC:
            raise RuntimeError("Start the dedicated REU2 helper on the C64U first")
        return raw

    async def idle(self, pending=None):
        header = await self.header()
        if header[5] or header[6] != header[7]:
            raise RuntimeError("Helper busy or incomplete request")
        if pending is not None:
            pending.check_completion(header)
        elif header[12] == 3:
            raise RuntimeError("RESTORE FAILED. Stop and preserve the backup at $C200.")
        elif header[12] > 1:
            raise RuntimeError("Previous DMA error. Inspect the backup before restarting.")
        return await self.heartbeat(header)

    async def heartbeat(self, header):
        for _ in range(4):
            await asyncio.sleep(0.03)
            fresh = await self.header()
            if fresh[5:] != header[5:]:
                raise RuntimeError("Helper changed ownership")
            if fresh[4] != header[4]:
                return fresh
        raise RuntimeError("REU helper heartbeat stopped")

    def watch_inactive(self):
        return self.subscription is not None and self.subscription.state != "active"

    async def command(self, operation, start, size, payload=None, *, expected=None):
        if operation not in dma_trace.DIRECTIONS:
            raise ValueError("Invalid REU operation")
        return await MACHINE.history.observe(self._command, operation, start, size, payload, expected)

    async def _command(self, operation, start, size, payload):
        if not 0 <= start < start + size <= self.capacity or size > PAGE:
            raise ValueError("Invalid DMA range")
        if operation not in (FETCH, STASH, COMPARE, TEST):
            raise ValueError("Invalid REU operation")
        if operation != FETCH and (not payload or len(payload) != size):
            raise ValueError("Missing or incomplete payload")
        if self.watch_inactive():
            raise dma_trace.NotIssued
        fresh = await self.idle()
        if self.watch_inactive():
            raise dma_trace.NotIssued
        if operation != FETCH:
            # Record only the prefix sent so far. Cancellation during the
            # first PUT must not require a second, never-sent fragment.
            for i in range(0, size, 128):
                self.pending = PendingStage(fresh[5:], payload[:i+128])
                await self.send(BUFFER+i, payload[i:i+128])
            if await self.read(BUFFER, size) != payload:
                raise RuntimeError("Staging data mismatch. Command not issued.")
            if (await self.header())[5:] != fresh[5:]:
                raise RuntimeError("Lost ownership during staging")
        token = (fresh[7] + 1) & 255
        target = start.to_bytes(3, "little") + bytes([size % PAGE])
        # Hold the interlock across the target PUT as well as token staging.
        self.pending = PendingStage(fresh[5:8] + target + fresh[12:], payload or b"")
        await self.send(BOX + 8, target)
        if self.watch_inactive():
            self.pending.check_completion(await self.header())
            self.pending = None
            raise dma_trace.NotIssued
        self.pending.token = token
        await self.send(BOX + 6, bytes([token]))
        staged = await self.header()
        if staged[5:12] != bytes([0, token, fresh[7]]) + target:
            raise RuntimeError("Request header changed. Command not issued.")
        # The watch can stop, pause or expire at any await. The lock still
        # belongs to us and the staged token has just been verified. Undo the
        # unissued token so the next caller sees an idle mailbox.
        if self.watch_inactive():
            await self.send(BOX + 6, fresh[7:8])
            restored = await self.header()
            self.pending.check_completion(restored)
            self.pending = None
            raise dma_trace.NotIssued
        # No scheduling point between the final check and the command PUT.
        # A cancelled PUT may already have reached the C64. Arm before sending.
        self.pending = PendingCommand(operation, token, target)
        await self.send(BOX + 5, bytes([operation]))
        for _ in range(20):
            ready = await self.header()
            if ready[6] != token or ready[8:12] != target:
                raise RuntimeError("Unexpected request or stale result")
            if ready[5] == 0 and ready[7] == token:
                break
            if ready[5] != operation:
                raise RuntimeError("Unexpected command state")
            await asyncio.sleep(0.02)
        else:
            raise TimeoutError("REU helper timed out")
        status = self.pending.check_completion(ready)
        data = await self.readback(ready, size)
        self.pending = None
        return data, status

    async def readback(self, ready, size):
        data = await self.read(BUFFER, size)
        if (await self.header())[5:] != ready[5:]:
            raise RuntimeError("Helper changed during data transfer")
        return data

    async def fetch(self, start, length, expected=None):
        result = bytearray()
        for i in range(0, length, PAGE):
            want = None if expected is None else expected[i:i+PAGE]
            block, _ = await self.command(FETCH, start+i, min(PAGE, length-i), expected=want)
            result.extend(block)
        return bytes(result)

    async def transaction(self, operation, offset, length, expected):
        if operation == FETCH:
            return report_readback(offset, await self.fetch(offset, length, expected), expected)
        if operation == TEST:
            # Keep the guard bytes outside the interval being tested.
            left = max(0, offset-1)
            extent = min(self.capacity, offset+length+1) - left
            before = await self.fetch(left, extent)
            # Each test byte must differ from its original, even on patterned RAM.
            expected = bytes(b ^ 0xff for b in before[offset-left:offset-left+length])
        # REU2 STASH, COMPARE and TEST all return the independent FETCH
        # performed after COMPARE. Staging a payload alone never verifies it.
        actual, status = await self.command(operation, offset, length, expected, expected=expected)
        result = report(offset, actual, expected)
        result["compare_passed"] = status == 0
        result["verified"] &= status == 0
        if operation == TEST:
            after = await self.fetch(left, extent, before)
            i = offset - left
            result["restored"] = before[i:i+length] == after[i:i+length]
            result["guards_checked"] = extent-length
            result["guards_intact"] = (before[:i] == after[:i] and
                                       before[i+length:] == after[i+length:])
            result["verified"] &= result["restored"] and result["guards_intact"]
            if not result["restored"]:
                result["recovery_hex"] = before[i:i+length].hex()
        return result


def report_readback(offset, actual, expected):
    result = report(offset, actual, expected)
    result["data"] = actual.hex()
    return result


def authorize_write(args, offset, length):
    if args.get("confirm_write") is not True:
        raise ValueError("Explicit confirm_write=true required")
    region = os.getenv("C64_REU_WRITE_RANGE", "")
    if not re.fullmatch(r"[a-fA-F0-9]{1,6}-[a-fA-F0-9]{1,6}", region):
        raise ValueError("Configure C64_REU_WRITE_RANGE as inclusive hex START-END")
    start, end = (int(v, 16) for v in region.split("-"))
    if not start <= offset <= offset+length-1 <= end:
        raise ValueError("Request outside the reserved REU write range")


def definitions():
    address = {"type": "string", "pattern": "^[a-fA-F0-9]{1,6}$",
               "description": "24-bit REU address in hex, e.g. 00FFF0"}
    descriptions = {
        "reu_detect": "Report configured REU size. Recheck an unconfirmed command before unblocking device tools.",
        "reu_read": "Read REU bytes and return hex and CRC32.",
        "reu_checksum": "Calculate CRC32 for an REU range.",
        "reu_verify": "Verify expected bytes and return up to 16 mismatch details.",
        "reu_write": "Overwrite the reserved REU range, hardware COMPARE, then FETCH and verify.",
        "reu_compare": "Stage expected bytes in C64 RAM and hardware COMPARE against REU.",
        "reu_test": "Temporarily overwrite reserved REU bytes, restore and check adjacent guards.",
    }
    tools = []
    for name, description in descriptions.items():
        props = {}
        if name != "reu_detect":
            hardware = name in ("reu_write", "reu_compare", "reu_test")
            limit = PAGE if hardware else MAX_READ
            props["source"] = {"type": "string", "enum": ["reader"] if hardware else ["image", "reader"]}
            props["address"] = address
            if name in ("reu_write", "reu_verify", "reu_compare"):
                field = "data" if name == "reu_write" else "expected"
                props[field] = {"type": "string", "pattern": f"^([0-9a-fA-F]{{2}}){{1,{limit}}}$",
                                "description": f"1 to {limit} bytes in hex"}
            else:
                props["length"] = {"type": "integer", "minimum": 1, "maximum": limit}
            if name in ("reu_write", "reu_test"):
                props["confirm_write"] = {"type": "boolean", "const": True}
            if not hardware:
                props["image"] = {"type": "string", "minLength": 1, "description": "Local full .reu file"}
            description += " Reader mode requires the dedicated REU2 helper."
        schema = {"type": "object", "properties": props,
                  "required": [k for k in props if k != "image"], "additionalProperties": False}
        if name == "reu_detect":
            props["rollback_staged_token"] = {
                "type": "boolean", "const": True,
                "description": "Explicitly restore only an unissued token on a matching idle REU2 or TB01 helper."}
            description += " Read-only unless rollback_staged_token=true. Never replays DMA."
        if "image" in props:
            schema.update({"if": {"properties": {"source": {"const": "reader"}}},
                           "then": {"properties": {"image": False}},
                           "else": {"required": ["image"]}})
        tools.append(Tool(name=name, description=description, inputSchema=schema))
    tools.extend(reu_snapshots.definitions(MAX_SIZE, MAX_READ))
    tools.append(reu_watch.definition())
    tools.append(dma_trace.definition())
    return tools + reu_regions.definitions(SIZES.values(), MAX_READ)


async def search(args, get, put):
    needle = reu_regions.pattern(args["format"], args["query"])
    if "region" in args:
        if "address" in args or "length" in args:
            raise ValueError("Choose a named region or an address and length")
        region = reu_regions.memory_map(dict(capacity_bytes=MAX_SIZE, regions=[args["region"]]),
                                        SIZES.values())["regions"][0]
        address, length = region["address"], region["length"]
    else:
        if "address" not in args or "length" not in args:
            raise ValueError("Supply a region or an address and length")
        address, length = args["address"], args["length"]
    source = args["source"]
    offset = span(address, length, limit=MAX_SIZE if source == "image" else MAX_READ)
    if source == "image" and args.get("image"):
        data = image_bytes(args["image"], address, length, limit=MAX_SIZE)
    elif source == "reader" and "image" not in args:
        block = await execute("reu_read", dict(source=source, address=address, length=length), get, put)
        data = bytes.fromhex(block["data"])
    else:
        raise ValueError("Choose reader or image with a raw image path")
    result = await reu_regions.matches(data, needle, offset)
    if "region" in args:
        result["region"] = region["name"]
    return dict(result, address=f"{offset:06X}", length=length, source=source)


async def capture(name, args, get, put):
    reu_snapshots.destination(args, name == "reu_snapshot")
    live = None
    if args["source"] == "reader" and "image" not in args:
        if os.getenv("C64_REU_READER") != "1":
            raise ValueError("Dedicated reader disabled")
        address, length = args.get("address"), args.get("length")
        offset = span(address, length)
        async with MACHINE.lock:
            MACHINE.require_ready()

            async def capacity():
                return detect(await get("/v1/configs/" + quote(CATEGORY)))["capacity_bytes"]

            size = await capacity()
            span(address, length, size)
            mailbox = Mailbox(get, put, size)
            try:
                first = await asyncio.wait_for(mailbox.fetch(offset, length), TRANSACTION_TIMEOUT)
                check = await asyncio.wait_for(mailbox.fetch(offset, length, first), TRANSACTION_TIMEOUT)
                if len(first) != length or first != check or size != await capacity():
                    raise RuntimeError("Torn or incomplete live capture")
                live = offset, first, size, reu_snapshots.now()
            finally:
                MACHINE.pending = mailbox.pending
    elif args["source"] != "image" or not args.get("image"):
        raise ValueError("Choose reader or image with a raw image path")
    return await asyncio.to_thread(reu_snapshots.capture, args, name == "reu_snapshot",
                                   SIZES.values(), live)


async def watch_control(args, get, put, owner="mcp"):
    if args["action"] == "start":
        if os.getenv("C64_REU_READER") != "1":
            raise ValueError("Dedicated reader disabled")
        offset = span(args["address"], args["length"], limit=reu_watch.MAX_LENGTH)
        return MACHINE.watches.start(args, owner, offset)

    async def read(watch):
        params = dict(source="reader", address=f"{watch.start:06X}", length=watch.length)
        return await execute("reu_read", params, get, put, subscription=watch)

    return await MACHINE.watches.control(args, owner, read)


async def execute(name, args, get, put, *, subscription=None):
    if name == "reu_watch":
        return await watch_control(args, get, put)
    if name in ("reu_snapshot", "reu_dump"):
        return await capture(name, args, get, put)
    if name == "reu_diff":
        return await asyncio.to_thread(reu_snapshots.diff, args, SIZES.values())
    if name == "dma_trace":
        if args["source"] == "mcp":
            return MACHINE.history.export()
        if args["source"] != "assembly" or os.getenv("C64_DMA_TRACE") != "1":
            raise ValueError("Enable C64_DMA_TRACE=1 only for an instrumented program")
        async with MACHINE.lock:
            MACHINE.require_ready()
            box = Mailbox(get, None, MAX_SIZE)
            raw = await box.read(dma_trace.BASE, PAGE)
            if raw != await box.read(dma_trace.BASE, PAGE):
                raise RuntimeError("Trace changed during capture. Quiesce the program and retry.")
            return dma_trace.decode(raw)
    if name == "reu_memory_map":
        return reu_regions.memory_map(args, SIZES.values())
    if name == "reu_search":
        return await search(args, get, put)

    async def hardware():
        return detect(await get("/v1/configs/" + quote(CATEGORY)))

    if name == "reu_detect":
        async with MACHINE.lock:
            result = await hardware()
            rollback = args.get("rollback_staged_token", False)
            if rollback is not False:
                opt_in = "C64_TURBO" if MACHINE.benchmark_pending is not None else "C64_REU_READER"
                if (rollback is not True or os.getenv(opt_in) != "1"
                        or not result["enabled"] or put is None):
                    raise ValueError("Rollback requires explicit opt-in and the dedicated reader")
            staged = (isinstance(MACHINE.pending, PendingStage)
                      or getattr(MACHINE.benchmark_pending, "staged", False))
            if await MACHINE.reconcile(get, rollback_put=put if rollback else None):
                result["staging_cleared" if staged else "completion_confirmed"] = True
            return result
    commands = {"reu_read": FETCH, "reu_checksum": FETCH, "reu_verify": FETCH,
                "reu_compare": COMPARE, "reu_write": STASH, "reu_test": TEST}
    if name not in commands:
        raise ValueError("Unknown REU tool")
    operation = commands[name]
    expected = None
    if name in ("reu_verify", "reu_compare", "reu_write"):
        raw = args["data" if name == "reu_write" else "expected"]
        if not isinstance(raw, str) or not re.fullmatch(r"(?:[a-fA-F0-9]{2}){1,4096}", raw):
            raise ValueError("Expected hex byte pairs")
        expected = bytes.fromhex(raw)
    length = len(expected) if expected is not None else args["length"]
    address, source = args["address"], args["source"]
    offset = span(address, length)
    if operation != FETCH and length > PAGE:
        raise ValueError("One hardware command is limited to 256 bytes")
    if operation in (STASH, TEST):
        authorize_write(args, offset, length)
    if source == "image" and operation == FETCH:
        if not args.get("image"):
            raise ValueError("Specify an image path")
        actual = image_bytes(args["image"], address, length)
        result = report_readback(offset, actual, expected)
        result["image"] = args["image"]
    elif source == "reader" and "image" not in args:
        if os.getenv("C64_REU_READER") != "1":
            raise ValueError("Dedicated reader disabled. See the REU guide before opting in.")
        async with MACHINE.lock:
            MACHINE.require_ready()
            if subscription and subscription.state != "active":
                return None
            config = await hardware()
            if subscription and subscription.state != "active":
                return None
            if not config["enabled"]:
                raise ValueError("REU is disabled or in GeoRAM mode")
            span(address, length, config["capacity_bytes"])
            mailbox = Mailbox(get, put, config["capacity_bytes"], subscription=subscription)
            try:
                result = await asyncio.wait_for(
                    mailbox.transaction(operation, offset, length, expected), timeout=TRANSACTION_TIMEOUT
                )
            except dma_trace.NotIssued:
                return None
            except (asyncio.TimeoutError, TimeoutError) as exc:
                raise RuntimeError("REU timeout. Check the helper and target before retrying.") from exc
            finally:
                # Runs on cancellation, timeouts and transport errors, before lock release.
                MACHINE.pending = mailbox.pending
            result["capacity_bytes"] = config["capacity_bytes"]
    else:
        raise ValueError("Use reader for hardware or image with a file for offline reads")
    result["source"] = source
    if name != "reu_read":
        result.pop("data", None)
    return result
