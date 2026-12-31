"""C64U register settings and device-timed TB01 measurements."""
import asyncio
from dataclasses import dataclass
from functools import reduce
from operator import xor
import os
from statistics import median
from time import monotonic_ns
import zlib

from mcp.types import Tool

import reu

CATEGORY = "U64 Specific Settings"
SPEEDS = (1, 2, 3, 4, 6, 8, 10, 12, 14, 16, 20, 24, 32, 40, 48, 64)
PHI2 = {"PAL": 985248, "NTSC": 1022727}
REG = 0xD031
BOX = 0xC500
BUFFER = 0xC600
CPU_CYCLES = 5377


def definitions():
    confirm = {"type": "boolean", "const": True}
    speed = {"type": "integer", "enum": list(SPEEDS)}
    standard = {"type": "object", "additionalProperties": False}
    return [
        Tool(name="turbo_get", description="Read C64U menu configuration and current D031 setting.",
             inputSchema={**standard, "properties": {}}),
        Tool(name="turbo_set", description="Opt-in temporary C64U register setting. Supply MHz or restore=true.",
             inputSchema={**standard, "properties": {"mhz": speed, "restore": confirm, "confirm": confirm},
                          "required": ["confirm"], "oneOf": [{"required": ["mhz"]}, {"required": ["restore"]}]}),
        Tool(name="benchmark", description="Compare 1 MHz and C64U Turbo using the TB01 helper. "
             "Times CPU, FETCH, COMPARE and consumption of the same REU bytes. Restores speed per sample.",
             inputSchema={**standard, "properties": {
                 "address": {"type": "string", "pattern": "^[a-fA-F0-9]{1,6}$"},
                 "length": {"type": "integer", "minimum": 1, "maximum": 256},
                 "turbo_mhz": {"type": "array", "items": {"type": "integer", "enum": list(SPEEDS[1:])},
                               "minItems": 1, "maxItems": 15, "uniqueItems": True},
                 "repetitions": {"type": "integer", "minimum": 1, "maximum": 10},
                 "confirm": confirm},
                 "required": ["address", "length", "turbo_mhz", "repetitions", "confirm"]})
    ]


def settings(response):
    def field(key):
        value = response[CATEGORY][key]
        return value["current"] if isinstance(value, dict) else value
    if response.get("errors") or field("Turbo Control") != "C64U Turbo Registers":
        raise ValueError("Requires C64U Turbo Registers mode")
    video = field("System Mode")
    if video not in PHI2:
        raise ValueError("Unsupported video mode")
    return dict(video=video, configured_mhz=int(str(field("CPU Speed")).split()[0]),
                configured_badlines=field("Badline Timing"))


async def register(box):
    value = (await box.read(REG, 1))[0]
    if value & 0x70:
        raise ValueError("D031 unavailable or unsupported")
    return value


async def set_verified(box, value):
    await box.send(REG, bytes([value]))
    if await register(box) != value:
        raise RuntimeError("Turbo register readback mismatch")


@dataclass
class Pending:
    target: bytes
    original: int
    previous: int
    staged: bool = True
    rolling_back: bool = False

    async def check_stage(self, box, token):
        expected = bytes([0, token]) + self.target[1:] + bytes([self.previous])
        first = await box.read(BOX, 13)
        if first[:4] != b"TB01" or first[5:] != expected or await register(box) != self.original:
            raise RuntimeError("TB01 staging or speed changed")
        for _ in range(4):
            await asyncio.sleep(.03)
            fresh = await box.read(BOX, 13)
            if fresh[:4] != b"TB01" or fresh[5:] != expected:
                raise RuntimeError("TB01 changed ownership")
            if fresh[4] != first[4]:
                return
        raise RuntimeError("TB01 heartbeat stopped")

    async def rollback_token(self, box):
        if not self.staged:
            raise RuntimeError("Cannot roll back a published TB01 command")
        if self.rolling_back and (await box.read(BOX+6, 1))[0] == self.previous:
            return  # confirm() verifies the full restored header below
        await self.check_stage(box, self.target[0])
        self.rolling_back = True
        await box.send(BOX+6, bytes([self.previous]))

    async def confirm(self, box):
        if self.staged:
            if not self.rolling_back:
                raise RuntimeError("Unissued TB01 token. Use reu_detect with rollback_staged_token=true.")
            await self.check_stage(box, self.previous)
            return
        raw = await box.read(BOX, 32)
        if (raw[:4] != b"TB01" or raw[5] or raw[6:12] != self.target
                or raw[12] != self.target[0] or raw[15:17] != bytes([self.original])*2
                or await register(box) != self.original):
            raise RuntimeError("Unconfirmed TB01 command or speed restoration")
        return raw


async def sample(box, original, speed, offset, length, video):
    begin = monotonic_ns()
    first = await box.read(BOX, 13)
    if first[:4] != b"TB01" or first[5] or first[6] != first[12]:
        raise RuntimeError("Start the idle TB01 helper first")
    for _ in range(4):
        await asyncio.sleep(.03)
        fresh = await box.read(BOX, 13)
        if fresh[:4] != b"TB01" or fresh[5:] != first[5:]:
            raise RuntimeError("TB01 changed ownership")
        if first[4] != fresh[4]:
            break
    else:
        raise RuntimeError("TB01 heartbeat stopped")
    index = SPEEDS.index(speed) | (original & 0x80)
    target = bytes([(first[12]+1) % 256, index]) + offset.to_bytes(3, "little") + bytes([length % 256])
    pending = Pending(target, original, first[12])
    reu.MACHINE.benchmark_pending = pending
    await box.send(BOX+6, target)
    staged = await box.read(BOX, 13)
    if (staged[:4] != b"TB01" or staged[5:] != b"\0"+target+first[12:13]
            or await register(box) != original):
        raise RuntimeError("TB01 staging or speed changed")
    pending.staged = False
    await box.send(BOX+5, b"\x01")
    for _ in range(40):
        ready = await box.read(BOX, 13)
        if not ready[5] and ready[12] == target[0]:
            break
        await asyncio.sleep(.025)
    raw = await pending.confirm(box)
    reu.MACHINE.benchmark_pending = None
    if raw[13] or raw[14] != index:
        return dict(error=f"TB01 status {raw[13]} or speed mismatch",
                    host_ms=(monotonic_ns()-begin)/1e6), None
    data = await box.read(BUFFER, length)
    if (await box.read(BOX, 32))[5:] != raw[5:] or reduce(xor, data) != raw[25]:
        raise RuntimeError("TB01 data or ownership changed")
    overhead = int.from_bytes(raw[30:32], "little")
    ticks = {name: int.from_bytes(raw[i:i+2], "little") for name, i in
             (("cpu", 17), ("fetch", 19), ("compare", 21), ("consume", 23))}
    if ticks["cpu"] <= overhead or not all(ticks.values()):
        raise RuntimeError("Invalid device timing")
    return dict(host_ms=round((monotonic_ns()-begin)/1e6, 3), device_ticks=ticks,
                overhead_ticks=overhead, crc32=f"{zlib.crc32(data):08X}",
                effective_cpu_mhz=round(CPU_CYCLES*PHI2[video]/(ticks["cpu"]-overhead)/1e6, 3)), data


async def benchmark(args, box, get, info, original):
    modes, reps, length = args["turbo_mhz"], args["repetitions"], args["length"]
    if (type(reps) is not int or not 1 <= reps <= 10 or not isinstance(modes, list) or not modes
            or any(type(m) is not int or m not in SPEEDS[1:] for m in modes) or len(set(modes)) != len(modes)):
        raise ValueError("Choose distinct supported Turbo speeds and 1–10 repetitions")
    cfg = reu.detect(await get("/v1/configs/C64%20and%20Cartridge%20Settings"))
    offset = reu.span(args["address"], length, cfg["capacity_bytes"], limit=256)
    baseline = None
    groups = []
    for mode in [1, *modes]:
        samples = []
        for _ in range(reps):
            row, data = await sample(box, original, mode, offset, length, info["video"])
            if data is not None:
                if baseline is None:
                    baseline = data
                elif data != baseline:
                    row["error"] = "REU contents changed"
            samples.append(row)
        valid = [r for r in samples if "error" not in r]
        groups.append(dict(requested_mhz=mode, samples=samples, errors=reps-len(valid),
                           median_effective_mhz=median(r["effective_cpu_mhz"] for r in valid) if valid else None))
    return dict(**info, address=f"{offset:06X}", block_size=length, repetitions=reps,
                timer_hz=PHI2[info["video"]], modes=groups, errors=sum(g["errors"] for g in groups),
                restored=True)


async def restore(box):
    original = reu.MACHINE.turbo_original
    if original is None:
        raise ValueError("No temporary speed to restore")
    reu.MACHINE.turbo_restore_pending = True
    await set_verified(box, original)
    reu.MACHINE.turbo_restore_pending = False
    reu.MACHINE.turbo_original = None
    return original


async def execute(name, args, get, put):
    # Called under the MCP machine lock.
    box = reu.Mailbox(get, put, reu.MAX_SIZE)
    if name != "turbo_get" and (os.getenv("C64_TURBO") != "1" or args.get("confirm") is not True):
        raise ValueError("Requires C64_TURBO=1 and confirm=true")
    restoring = (name == "turbo_set" and args.get("restore") is True and "mhz" not in args)
    reu.MACHINE.require_ready(restoring_speed=restoring)
    info = settings(await get("/v1/configs/U64%20Specific%20Settings"))
    original = await register(box)
    info.update(register=f"{original:02X}", selected_mhz=SPEEDS[original & 15],
                badlines_enabled=not bool(original & 128))
    if name == "turbo_get":
        return info
    if name == "benchmark":
        return await benchmark(args, box, get, info, original)
    if args.get("restore") is True and "mhz" not in args:
        value = await restore(box)
        return dict(restored=True, register=f"{value:02X}", selected_mhz=SPEEDS[value & 15])
    if type(args.get("mhz")) is not int or args["mhz"] not in SPEEDS or "restore" in args:
        raise ValueError("Choose one supported speed or restore=true")
    value = (original & 128) | SPEEDS.index(args["mhz"])
    if reu.MACHINE.turbo_original is None:
        reu.MACHINE.turbo_original = original
    reu.MACHINE.turbo_restore_pending = True
    try:
        await set_verified(box, value)
        reu.MACHINE.turbo_restore_pending = False
    except BaseException:
        await restore(box)
        raise
    return dict(previous=info, register=f"{value:02X}", selected_mhz=args["mhz"],
                restore_register=f"{reu.MACHINE.turbo_original:02X}")


async def shutdown(get, put):
    """Reconcile lost replies under the machine lock before restoring speed."""
    original = reu.MACHINE.turbo_original
    for attempt in range(3):
        try:
            await reu.MACHINE.reconcile(get)
            reu.MACHINE.require_ready(restoring_speed=original is not None)
            break
        except (RuntimeError, OSError) as exc:
            if attempt == 2:
                if original is None:
                    if reu.MACHINE.checkpoint_pending is not None:
                        raise RuntimeError("Unconfirmed BP01 action at shutdown. Confirm detach or "
                                           "resume before reusing $C400 or restarting.") from exc
                    if reu.MACHINE.pending is not None:
                        raise RuntimeError("Unconfirmed REU2 operation at shutdown. Keep the helper "
                                           "running and preserve $C200 until manual recovery.") from exc
                    raise RuntimeError("Unconfirmed TB01 command. Verify helper completion and "
                                       "$D031 before restarting the session.") from exc
                raise RuntimeError(f"Could not confirm idle device. $D031 restoration to ${original:02X} "
                                   "pending. Confirm helper completion before manual recovery.") from exc
            await asyncio.sleep(.1)
    if original is None:
        return
    try:
        await restore(reu.Mailbox(get, put, reu.MAX_SIZE))
    except Exception as exc:
        raise RuntimeError(f"Verify and recover $D031 manually. Expected ${original:02X}.") from exc
