"""Repeatable REU captures and bounded comparison reports."""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
import zlib

from mcp.types import Tool

MAGIC = b"REUSNAP1\n"
HEADER_LIMIT = 4096
RANGE_LIMIT = 128
BANK = 65536


def definitions(max_size, max_read):
    address = {"type": "string", "pattern": "^[0-9a-fA-F]{1,6}$"}
    path = {"type": "string", "minLength": 1}
    length = {"type": "integer", "minimum": 1, "maximum": max_size}
    scope = {"address": address, "length": length}
    pair = {"dependentRequired": {"address": ["length"], "length": ["address"]}}
    schema = {"type": "object", "additionalProperties": False}
    tools = []
    for name, suffix in [("reu_dump", "raw .reu (whole) or .bin (range)"),
                         ("reu_snapshot", "self-contained .reusnap")]:
        pattern = r"\.[rR][eE][uU][sS][nN][aA][pP]$" if name == "reu_snapshot" else r"\.([rR][eE][uU]|[bB][iI][nN])$"
        tools.append(Tool(name=name, description=(
            f"Capture twice and save a new {suffix} file. Omit address and length "
            f"for a full image. Reader requires a range up to {max_read} bytes."),
            inputSchema={**schema, **pair, "properties": {
                "source": {"type": "string", "enum": ["image", "reader"]},
                "image": path, "output": {**path, "pattern": pattern}, **scope},
                "required": ["source", "output"],
                "if": {"properties": {"source": {"const": "reader"}}},
                "then": {"required": ["address", "length"], "properties": {
                    "image": False, "length": {"maximum": max_read}}},
                "else": {"required": ["image"]}}))
    tools.append(Tool(name="reu_diff", description=(
        "Compare two full .reu images or .reusnap files. Supply an explicit range "
        "when extents differ. Reports up to 128 contiguous runs split by bank."),
        inputSchema={**schema, **pair, "properties": {"baseline": path, "current": path, **scope},
                     "required": ["baseline", "current"]}))
    return tools


def now():
    return datetime.now(timezone.utc).isoformat()


def crc(data):
    return f"{zlib.crc32(data):08X}"


def scope(args, default, capacity, limit):
    if "address" not in args and "length" not in args and default is not None:
        return default
    address, size = args.get("address"), args.get("length")
    if (not isinstance(address, str) or not 1 <= len(address) <= 6 or
            any(c not in "0123456789abcdefABCDEF" for c in address) or
            type(size) is not int or not 1 <= size <= limit or int(address, 16)+size > capacity):
        raise ValueError("Supply both address and length within the capture limits")
    return int(address, 16), size


def stamp(stat):
    return stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_dev, stat.st_ino


def image_capture(path, args, capacities):
    if path.suffix.lower() != ".reu" or not path.is_file():
        raise ValueError("Expected a full raw .reu image")
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        capacity = before.st_size
        if capacity not in capacities:
            raise ValueError("Incomplete or unsupported REU image")
        start, size = scope(args, (0, capacity), capacity, capacity)
        stream.seek(start)
        data = stream.read(size)
        stream.seek(start)
        if (len(data) != size or data != stream.read(size)
                or stamp(before) != stamp(os.fstat(stream.fileno()))
                or stamp(before) != stamp(path.stat())):
            raise ValueError("Torn or incomplete image capture")
    return start, data, capacity, datetime.fromtimestamp(before.st_mtime, timezone.utc).isoformat()


def publish(path, data, meta, snapshot):
    # Link a completely written file within the same directory. A competing
    # writer creating the destination first wins, even if it is a symlink.
    temporary = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temporary as out:
            if snapshot:
                header = MAGIC + json.dumps(meta, sort_keys=True).encode() + b"\n"
                digest = hashlib.sha256(header)
                digest.update(data)
                out.write(header)
                out.write(digest.digest())
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.link(temporary.name, path)
    finally:
        Path(temporary.name).unlink()


def destination(args, snapshot):
    path = Path(args["output"])
    suffix = path.suffix.lower()
    if suffix not in ((".reusnap",) if snapshot else (".reu", ".bin")):
        raise ValueError("Use .reusnap for a snapshot or .reu/.bin for a dump")
    if path.is_symlink() or path.exists():
        raise FileExistsError(f"Refusing to replace {path}")
    if not path.parent.is_dir():
        raise ValueError("Choose an existing output directory")
    if args["source"] == "reader" and suffix == ".reu":
        raise ValueError("Use .bin for a reader range")
    return path


def capture(args, snapshot, capacities, live=None):
    path = destination(args, snapshot)
    if live is None:
        start, data, capacity, modified = image_capture(Path(args["image"]), args, capacities)
        timestamp = now()
    else:
        start, data, capacity, timestamp = live
        modified = None
    if path.suffix.lower() == ".reu" and (start or len(data) != capacity):
        raise ValueError("Use .bin for a selected range")
    meta = dict(source=args["source"], timestamp=timestamp, address=f"{start:06X}",
                length=len(data), crc32=crc(data), capacity_bytes=capacity,
                complete=True, consistency="two matching reads")
    if modified:
        meta["image_modified"] = modified
    publish(path, data, meta, snapshot)
    return dict(meta, output=str(path))


def load(path, capacities):
    if path.suffix.lower() == ".reu":
        start, data, capacity, modified = image_capture(path, {}, capacities)
        return start, data, dict(source="image", timestamp=modified, time_basis="file mtime",
                                 capacity_bytes=capacity)
    if path.suffix.lower() != ".reusnap" or not path.is_file():
        raise ValueError("Expected a .reusnap or full .reu file")
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        if stream.readline(len(MAGIC)) != MAGIC:
            raise ValueError("Unknown snapshot format")
        line = stream.readline(HEADER_LIMIT)
        if not line.endswith(b"\n"):
            raise ValueError("Incomplete snapshot header")
        meta = json.loads(line)
        if (not isinstance(meta, dict) or meta.get("complete") is not True or
                type(meta.get("capacity_bytes")) is not int or meta["capacity_bytes"] not in capacities
                or meta.get("source") not in ("reader", "image")
                or not isinstance(meta.get("timestamp"), str)
                or datetime.fromisoformat(meta["timestamp"]).tzinfo is None):
            raise ValueError("Invalid snapshot metadata")
        start, size = scope(meta, None, meta["capacity_bytes"], max(capacities))
        expected = stream.read(32)
        data = stream.read(size)
        digest = hashlib.sha256(MAGIC+line)
        digest.update(data)
        if (len(data) != size or stream.read(1) or digest.digest() != expected
                or crc(data) != meta.get("crc32") or stamp(before) != stamp(path.stat())
                or stamp(before) != stamp(os.fstat(stream.fileno()))):
            raise ValueError("Torn, corrupt or incomplete snapshot")
    return start, data, dict(source=meta["source"], timestamp=meta["timestamp"],
                             time_basis="capture", capacity_bytes=meta["capacity_bytes"])


def diff(args, capacities):
    left = load(Path(args["baseline"]), capacities)
    right = load(Path(args["current"]), capacities)
    whole = (left[0], len(left[1])) if (left[0], len(left[1])) == (right[0], len(right[1])) else None
    start, size = scope(args, whole, max(capacities), max(capacities))

    def select(record):
        base, data, metadata = record
        offset = start-base
        if offset < 0 or offset+size > len(data):
            raise ValueError("Selected range is outside a capture")
        selected = data[offset:offset+size]
        return selected, dict(metadata, crc32=crc(selected), address=f"{start:06X}", length=size)

    a, baseline = select(left)
    b, current = select(right)
    banks, ranges = [], []
    count = runs = i = 0
    while i < size:
        bank = (start+i)//BANK
        end = min(size, (bank+1)*BANK-start)
        if a[i:end] == b[i:end]:
            i = end
            continue
        changed = 0
        while i < end:
            if a[i] == b[i]:
                i += 1
                continue
            first = i
            while i < end and a[i] != b[i]:
                i += 1
            runs += 1
            changed += i-first
            if runs <= RANGE_LIMIT:
                ranges.append(dict(address=f"{start+first:06X}", length=i-first,
                                   bank=f"{bank:02X}", before=f"{a[first]:02X}", after=f"{b[first]:02X}"))
        count += changed
        banks.append(dict(bank=f"{bank:02X}", changed=changed))
    return dict(timestamp=now(), address=f"{start:06X}", length=size,
                baseline=baseline, current=current, equal=count == 0, changed=count,
                banks=banks, ranges=ranges, range_count=runs, truncated=runs > RANGE_LIMIT)
