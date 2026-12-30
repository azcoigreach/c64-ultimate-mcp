"""24-bit REU tools. A raw image and the cooperative C64 reader share one API."""
import asyncio
import os
import re
import zlib
from pathlib import Path
from urllib.parse import quote

from mcp.types import Tool

CATEGORY = "C64 and Cartridge Settings"
BANK = 65536
MAX_SIZE = 256 * BANK
PAGE = 256
MAX_READ = 4096
SIZES = {**{f"{n} KB": n * 1024 for n in (128, 256, 512)},
         **{f"{n} MB": n * 1024**2 for n in (1, 2, 4, 8, 16)}}
LOCK = asyncio.Lock()


def detect(response):
    """Accept both whole-category and per-item Ultimate configuration shapes."""
    if not isinstance(response, dict):
        raise ValueError("Invalid configuration response")
    if response.get("errors"):
        raise ValueError(f"REU configuration unavailable: {response['errors']}")
    settings = response.get(CATEGORY, {})

    def current(key):
        value = settings.get(key)
        return value.get("current") if isinstance(value, dict) else value

    mode, size = current("RAM Expansion Unit"), current("REU Size")
    if mode not in ("Enabled", "Disabled", "GeoRAM Mode"):
        raise ValueError("Missing or unknown REU mode")
    enabled = mode == "Enabled"
    if enabled and size not in SIZES:
        raise ValueError(f"Unknown REU size: {size}")
    capacity = SIZES[size] if enabled else 0
    return dict(source="hardware", mode=mode, enabled=enabled,
                capacity_bytes=capacity, banks=capacity // BANK, capacity_tested=False)


def span(address, length, capacity=MAX_SIZE):
    if not isinstance(address, str) or not re.fullmatch(r"[0-9A-Fa-f]{1,6}", address):
        raise ValueError("Use 1–6 hex digits for the REU address")
    offset = int(address, 16)
    if type(length) is not int or not 1 <= length <= MAX_READ:
        raise ValueError(f"Length must be 1–{MAX_READ} bytes")
    if offset + length > capacity:
        raise ValueError("Range exceeds REU capacity")
    return offset


def image_bytes(filename, address, length):
    path = Path(filename)
    if path.suffix.lower() != ".reu" or not path.is_file():
        raise ValueError("Expected a local raw .reu image")
    with path.open("rb") as handle:
        before = os.fstat(handle.fileno())
        if before.st_size not in SIZES.values():
            raise ValueError("Expected a full 128 KiB–16 MiB power-of-two REU image")
        handle.seek(span(address, length, before.st_size))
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


# Standalone reader in examples/reu_reader.s. The host only writes to its mailbox.
BOX = 0xC000
BUFFER = 0xC100
MAGIC = b"REU1"


async def fetch_pages(get, put, offset, length, capacity):
    """Request up to 16 pages. A changing heartbeat rejects leftover RAM after reset."""
    async def read(addr, count):
        result = await get("/v1/machine:readmem", address=f"{addr:04X}", length=count)
        if result.get("errors") or len(result.get("data", "")) != 2 * count:
            raise RuntimeError(f"Cannot read {count} bytes at ${addr:04X}: {result.get('errors')}")
        if not re.fullmatch(r"[a-fA-F0-9]+", result["data"]):
            raise RuntimeError("Invalid DMA response")
        return bytes.fromhex(result["data"])

    async def send(addr, data):
        result = await put("/v1/machine:writemem", address=f"{addr:04X}", data=data.hex())
        if result.get("errors") != []:
            raise RuntimeError(f"Mailbox write failed: {result}")

    # Header: signature, heartbeat, state, request ID, completion ID, 24-bit address.
    def check(header):
        if header[:4] != MAGIC:
            raise RuntimeError("Start the dedicated REU reader on the C64U first")

    if not 0 <= offset < offset + length <= capacity or capacity not in SIZES.values():
        raise ValueError("Invalid reader range or capacity")
    async with LOCK:
        data = bytearray()
        while len(data) < length:
            start = offset + len(data)
            size = min(PAGE, length - len(data))
            # The helper always fetches a full page. Back up at the physical end.
            page = min(start, capacity - PAGE)
            header = await read(BOX, 11)
            check(header)
            if header[5] or header[6] != header[7]:
                raise RuntimeError("Reader busy or incomplete request")
            for _ in range(4):
                await asyncio.sleep(0.03)
                fresh = await read(BOX, 11)
                check(fresh)
                if fresh[5:] != header[5:]:
                    raise RuntimeError("Reader changed ownership")
                if fresh[4] != header[4]:
                    break
            else:
                raise RuntimeError("REU reader heartbeat stopped")
            token = (fresh[7] + 1) & 255
            target = page.to_bytes(3, "little")
            await send(BOX + 8, target)
            await send(BOX + 6, bytes([token]))
            await send(BOX + 5, b"\x01")
            for _ in range(20):
                ready = await read(BOX, 11)
                check(ready)
                if ready[6] != token or ready[8:] != target:
                    raise RuntimeError("Unexpected request or stale result")
                if ready[5] == 0 and ready[7] == token:
                    break
                if ready[5] != 1:
                    raise RuntimeError("REU DMA failed or reader state invalid")
                await asyncio.sleep(0.02)
            else:
                raise TimeoutError("REU reader timed out")
            data.extend(await read(BUFFER + start - page, size))
            stable = await read(BOX, 11)
            if stable[:4] != MAGIC or stable[5:] != ready[5:]:
                raise RuntimeError("Reader changed during data transfer")
        return bytes(data)


def definitions():
    address = {"type": "string", "pattern": "^[a-fA-F0-9]{1,6}$",
               "description": "24-bit REU address in hex, e.g. 00FFF0"}
    length = {"type": "integer", "minimum": 1, "maximum": MAX_READ}
    image = {"type": "string", "minLength": 1, "description": "Local full raw .reu image"}
    expected = {"type": "string", "pattern": "^([0-9a-fA-F]{2}){1,4096}$",
                "description": "Expected bytes in hex"}
    tools = []
    for name, description in (
        ("reu_detect", "Report the hardware REU configuration without probing its contents."),
        ("reu_read", "Read up to 4096 REU bytes, returning hex and CRC32."),
        ("reu_checksum", "Calculate CRC32 for an REU range."),
        ("reu_verify", "Compare REU bytes and return the first 16 mismatches and total count."),
    ):
        props, required = {}, []
        if name != "reu_detect":
            field = "expected" if name == "reu_verify" else "length"
            props = {"source": {"enum": ["image", "reader"], "type": "string"},
                     "image": image, "address": address,
                     field: expected if field == "expected" else length}
            required = ["source", "address", field]
            description += " Use image with a .reu file, or reader with the opt-in C64 mailbox."
        tools.append(Tool(name=name, description=description, inputSchema={
            "type": "object", "properties": props, "required": required,
            "additionalProperties": False}))
    return tools


async def execute(name, args, get, put):
    async def hardware():
        return detect(await get("/v1/configs/" + quote(CATEGORY)))

    if name == "reu_detect":
        return await hardware()
    if name not in ("reu_read", "reu_checksum", "reu_verify"):
        raise ValueError("Unknown REU tool")
    expected = None
    if name == "reu_verify":
        raw = args["expected"]
        if not re.fullmatch(r"(?:[a-fA-F0-9]{2}){1,4096}", raw):
            raise ValueError("Expected 1–4096 hex byte pairs")
        expected = bytes.fromhex(raw)
    length = len(expected) if expected is not None else args["length"]
    address, source = args["address"], args["source"]
    offset = span(address, length)
    if source == "image":
        if not args.get("image"):
            raise ValueError("Specify an image path")
        actual = image_bytes(args["image"], address, length)
    elif source == "reader" and "image" not in args:
        if os.getenv("C64_REU_READER") != "1":
            raise ValueError("Dedicated reader disabled. See the REU guide before opting in.")
        config = await hardware()
        if not config["enabled"]:
            raise ValueError("REU is disabled or in GeoRAM mode")
        span(address, length, config["capacity_bytes"])
        try:
            actual = await asyncio.wait_for(
                fetch_pages(get, put, offset, length, config["capacity_bytes"]), timeout=30
            )
        except asyncio.TimeoutError as exc:
            raise RuntimeError("REU reader timed out. Check the helper before retrying.") from exc
    else:
        raise ValueError("Choose image with a file or reader without one")
    result = report(offset, actual, expected)
    result["source"] = source
    if source == "image":
        result["image"] = args["image"]
    if name == "reu_read":
        result["data"] = actual.hex()
    return result
