"""Bounded, metadata-only observations of REU2 commands and instrumented DMA."""
from collections import deque
from datetime import datetime, timezone
from time import monotonic_ns

from mcp.types import Tool

BASE = 0xC300
SLOTS = 8
DIRECTIONS = {1: "REU → C64", 2: "C64 → REU", 3: "Compare", 4: "Test and restore"}
DMA = {0x90: 2, 0x91: 1, 0x93: 3}


def definition():
    return Tool(name="dma_trace", description=(
        "Export recent REU2 command metadata from this process (mcp) or read the "
        "instrumented program's DMT1 ring at C300 (assembly). No passive bus capture."),
        inputSchema={"type": "object", "properties": {
            "source": {"type": "string", "enum": ["mcp", "assembly"]}},
            "required": ["source"], "additionalProperties": False})


def document(source, events, dropped, saturated=False):
    return dict(format="DMT1", source=source, events=events, dropped=dropped,
                saturated=saturated, coverage="Observed operations only. Other DMA is unobserved.")


class NotIssued(Exception):
    """Watch ended before dispatch. There is no DMA attempt to record."""


class TerminalFailure(RuntimeError):
    """The REU2 mailbox confirmed an unsuccessful operation."""


class History:
    def __init__(self, limit=128):
        self.records = deque(maxlen=limit)
        self.sequence = 0

    def export(self):
        return document("mcp", [dict(e) for e in self.records], self.sequence-len(self.records))

    async def observe(self, command, op, start, size, payload, expected):
        # Caller holds the shared machine lock. Capture the attempt even on cancellation.
        event = dict(sequence=self.sequence+1, source="mcp", direction=DIRECTIONS[op],
                     c64="C100", address=f"{start:06X}", length=size,
                     timestamp=datetime.now(timezone.utc).isoformat(), verification="unconfirmed")
        begin = monotonic_ns()
        try:
            actual, status = await command(op, start, size, payload)
            event["verification"] = "unchecked" if expected is None else "passed"
            if status or (expected is not None and actual != expected):
                event["verification"] = "failed"
                if expected is not None:
                    for i, (got, want) in enumerate(zip(actual, expected)):
                        if got != want:
                            event["mismatch"] = f"{start+i:06X}"
                            break
            return actual, status
        except NotIssued:
            event = None
            raise
        except TerminalFailure:
            event["verification"] = "failed"
            raise
        finally:
            if event is not None:
                self.sequence += 1
                event["duration_us"] = (monotonic_ns()-begin)//1000
                self.records.append(event)


def decode(raw):
    """See examples/dma_trace.inc. Never infer a wall clock from a C64 jiffy."""
    if len(raw) != 256 or raw[:4] != b"DMT1" or raw[4]:
        raise ValueError("Missing, busy or incomplete DMT1 trace")
    count = int.from_bytes(raw[5:7], "little")
    if raw[7] > 1 or (raw[7] and count != 65535):
        raise ValueError("Invalid trace overflow flag")
    events = []
    for seq in range(max(1, count-SLOTS+1), count+1):
        pos = 16 + ((seq-1) % SLOTS)*16
        entry = raw[pos:pos+16]
        operation = DMA.get(entry[2])
        address = int.from_bytes(entry[4:7], "little")
        length = entry[7] or 256
        status = entry[8]
        if (int.from_bytes(entry[:2], "little") != seq or operation is None
                or status > 2 or address+length > 1 << 24):
            raise ValueError("Invalid or torn DMA event")
        verification = "failed" if status else ("passed" if operation == 3 else "unchecked")
        events.append(dict(sequence=seq, source="assembly", direction=DIRECTIONS[operation],
                           c64=f"{entry[3]:02X}00", address=f"{address:06X}", length=length,
                           jiffy=int.from_bytes(entry[9:12], "big"), verification=verification))
    # Once saturated the exact number of subsequent losses is unknowable.
    return document("assembly", events, max(0, count-SLOTS)+raw[7], bool(raw[7]))
