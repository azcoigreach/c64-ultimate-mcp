"""Demand-driven subscriptions. No timer initiates DMA and no sample queue grows."""
import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import secrets
import time
import zlib

from mcp.types import Tool

MAX_WATCHES = 4
IDLE_SECONDS = 90
MIN_INTERVAL = 500
MAX_INTERVAL = 60000
MAX_SAMPLES = 1000
MAX_LENGTH = 256


def definition():
    return Tool(name="reu_watch", description=(
        "Start a scoped REU2 reader watch. Pull one sample at a time with next. "
        "Up to 256 bytes, 500–60000 ms between samples, default 2 s and 60 samples. "
        "Pause, resume, stop or check status with the returned id. Idle expiry 90 s."),
        inputSchema={"type": "object", "properties": {
            "action": {"enum": ["start", "status", "next", "pause", "resume", "stop"]},
            "id": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
            "address": {"type": "string", "pattern": "^[a-fA-F0-9]{1,6}$"},
            "length": {"type": "integer", "minimum": 1, "maximum": MAX_LENGTH},
            "interval_ms": {"type": "integer", "minimum": MIN_INTERVAL, "maximum": MAX_INTERVAL},
            "max_samples": {"type": "integer", "minimum": 1, "maximum": MAX_SAMPLES}},
            "required": ["action"], "additionalProperties": False,
            "if": {"properties": {"action": {"const": "start"}}},
            "then": {"required": ["address", "length"], "properties": {"id": False}},
            "else": {"required": ["id"], "properties": {
                "address": False, "length": False, "interval_ms": False, "max_samples": False}}})


@dataclass
class Watch:
    key: str
    owner: str
    start: int
    length: int
    interval_ms: int
    max_samples: int
    state: str = "active"
    sequence: int = 0
    previous: bytes | None = None
    capacity: int | None = None
    due: float | None = None
    interrupted: bool = False
    busy: bool = False
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    expiry: asyncio.TimerHandle | None = None

    def status(self):
        return dict(id=self.key, source="reader", state=self.state, sequence=self.sequence,
                    address=f"{self.start:06X}", length=self.length, interval_ms=self.interval_ms,
                    max_samples=self.max_samples)

    def sample(self, result):
        current = bytes.fromhex(result["data"])
        capacity = result["capacity_bytes"]
        checksum = f"{zlib.crc32(current):08X}"
        if (len(current) != self.length or checksum != result["crc32"]
                or result["address"] != f"{self.start:06X}"
                or (self.capacity is not None and self.capacity != capacity)):
            raise RuntimeError("Invalid watch sample or changed REU capacity")
        complete = time.monotonic()
        interval = self.interval_ms/1000
        missed = 0 if self.due is None else max(0, int((complete-self.due)/interval))
        self.due = complete + interval
        changes = [] if self.previous is None else [
            dict(address=f"{self.start+i:06X}", before=f"{old:02X}", after=f"{new:02X}")
            for i, (old, new) in enumerate(zip(self.previous, current)) if old != new]
        self.sequence += 1
        payload = dict(timestamp=datetime.now(timezone.utc).isoformat(), capacity_bytes=capacity,
                       baseline=self.previous is None, changes=changes, crc32=checksum,
                       data=current.hex(), missed=missed, gap=self.interrupted or missed > 0)
        self.previous, self.capacity, self.interrupted = current, capacity, False
        return payload


class Watches:
    def __init__(self):
        self.active = {}

    def stop(self, watch):
        if watch.expiry:
            watch.expiry.cancel()
        self.active.pop(watch.key, None)
        watch.state = "stopped"
        watch.previous = None
        watch.wake.set()

    def renew(self, watch):
        if watch.expiry:
            watch.expiry.cancel()
        watch.expiry = asyncio.get_running_loop().call_later(IDLE_SECONDS, self.stop, watch)

    def close(self):
        for watch in list(self.active.values()):
            self.stop(watch)

    def start(self, args, owner, offset):
        ms, count = args.get("interval_ms", 2000), args.get("max_samples", 60)
        if type(ms) is not int or not MIN_INTERVAL <= ms <= MAX_INTERVAL:
            raise ValueError("Watch interval must be 500–60000 ms")
        if type(count) is not int or not 1 <= count <= MAX_SAMPLES:
            raise ValueError("Watch limit must be 1–1000 samples")
        if len(self.active) >= MAX_WATCHES:
            raise RuntimeError("Watch limit reached")
        watch = Watch(secrets.token_hex(16), owner, offset, args["length"], ms, count)
        self.active[watch.key] = watch
        self.renew(watch)
        return watch.status()

    async def control(self, args, owner, read):
        watch = self.active.get(args["id"])
        if watch is None or watch.owner != owner:
            raise ValueError("Unknown or expired watch")
        action = args["action"]
        if action == "stop":
            self.stop(watch)
            return watch.status()
        if action == "pause":
            watch.state = "paused"
            watch.interrupted = True
            watch.wake.set()
        elif action == "resume":
            if watch.busy:
                raise ValueError("Wait for the previous request to finish")
            watch.state = "active"
            watch.wake.clear()
        elif action == "next":
            if watch.busy or watch.state != "active":
                raise ValueError("Watch is paused or already has a pending sample")
            return await self.next(watch, read)
        elif action != "status":
            raise ValueError("Unknown watch action")
        self.renew(watch)
        return watch.status()

    async def next(self, watch, read):
        watch.busy = True
        self.renew(watch)
        try:
            if watch.due is not None:
                delay = watch.due - time.monotonic()
                if delay > 0:
                    try:
                        await asyncio.wait_for(watch.wake.wait(), delay)
                    except asyncio.TimeoutError:
                        pass
            if watch.state != "active":
                return watch.status()
            result = await read(watch)
            if watch.state != "active":
                return watch.status()
            payload = watch.sample(result)
            if watch.sequence == watch.max_samples:
                self.stop(watch)
            else:
                self.renew(watch)
            return {**watch.status(), **payload}
        except BaseException:
            self.stop(watch)
            raise
        finally:
            watch.busy = False
