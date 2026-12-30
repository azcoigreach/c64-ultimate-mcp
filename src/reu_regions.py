"""Shared Phase 2 map format and bounded REU pattern searches."""
import asyncio
import re

from mcp.types import Tool

STATES = ("allocated", "reserved", "free", "unknown")
MAX_REGIONS = 256
MAX_MATCHES = 128


def definitions(capacities, max_read):
    address = {"type": "string", "pattern": "^[0-9a-fA-F]{1,6}$"}
    length = {"type": "integer", "minimum": 1, "maximum": max(capacities)}
    region = {"type": "object", "properties": {
        "name": {"type": "string", "maxLength": 64, "minLength": 1},
        "address": address, "length": length, "state": {"enum": list(STATES)}},
        "required": ["name", "address", "length", "state"], "additionalProperties": False}
    live_length = {"maximum": max_read}
    return [
        Tool(name="reu_memory_map", description="Validate named REU regions and summarize allocation. "
             "Optional hex address looks up its region. Gaps are unknown.",
             inputSchema={"type": "object", "properties": {
                 "capacity_bytes": {"type": "integer", "enum": sorted(capacities)},
                 "regions": {"type": "array", "items": region, "maxItems": MAX_REGIONS},
                 "address": address}, "required": ["capacity_bytes", "regions"],
                 "additionalProperties": False}),
        Tool(name="reu_search", description="Find overlapping hex or ASCII text matches in an image "
             f"or up to {max_read} live bytes. Supply a named region or address and length. "
             "Returns the first 128 absolute offsets and a total.",
             inputSchema={"type": "object", "properties": {
                 "source": {"type": "string", "enum": ["image", "reader"]},
                 "image": {"type": "string", "minLength": 1},
                 "address": address, "length": length, "region": region,
                 "format": {"enum": ["hex", "text"]},
                 "query": {"type": "string", "minLength": 1, "maxLength": 512}},
                 "required": ["source", "format", "query"], "additionalProperties": False,
                 "allOf": [
                     {"if": {"properties": {"source": {"const": "reader"}}},
                      "then": {"properties": {
                          "image": False, "length": live_length,
                          "region": {"properties": {"length": live_length}}}},
                      "else": {"required": ["image"]}},
                     {"if": {"required": ["region"]},
                      "then": {"properties": {"address": False, "length": False}},
                      "else": {"required": ["address", "length"]}},
                     {"if": {"properties": {"format": {"const": "hex"}}},
                      "then": {"properties": {"query": {"pattern": "^([0-9a-fA-F]{2}){1,256}$"}}},
                      "else": {"properties": {"query": {"pattern": "^[ -~]{1,256}$"}}}},
                 ]})
    ]


def offset(address, capacity):
    if not isinstance(address, str) or not re.fullmatch(r"[a-fA-F0-9]{1,6}", address):
        raise ValueError("Use 1–6 hex digits")
    value = int(address, 16)
    if value >= capacity:
        raise ValueError("Address outside capacity")
    return value


def memory_map(args, capacities):
    capacity = args["capacity_bytes"]
    entries = args["regions"]
    if type(capacity) is not int or capacity not in capacities:
        raise ValueError("Invalid REU capacity")
    if not isinstance(entries, list) or len(entries) > MAX_REGIONS:
        raise ValueError("Expected at most 256 regions")
    names, regions = set(), []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"name", "address", "length", "state"}:
            raise ValueError("Expected name, address, length and state")
        name, state, length = entry["name"], entry["state"], entry["length"]
        if (not isinstance(name, str) or not re.fullmatch(r"[ -~]{1,64}", name)
                or not name.strip() or name != name.strip() or name.lower() in names):
            raise ValueError("Use unique, trimmed printable ASCII region names")
        names.add(name.lower())
        start = offset(entry["address"], capacity)
        if type(length) is not int or not 1 <= length <= capacity-start or state not in STATES:
            raise ValueError("Invalid region length or state")
        regions.append(dict(entry, address=f"{start:06X}"))
    regions.sort(key=lambda r: r["address"])
    totals = dict.fromkeys(STATES, 0)
    totals["unknown"] = capacity
    cursor = 0
    result = dict(capacity_bytes=capacity, regions=regions, totals=totals)
    lookup = offset(args["address"], capacity) if "address" in args else None
    if lookup is not None:
        result["selected"] = {"name": None, "state": "unknown"}
    for entry in regions:
        start = int(entry["address"], 16)
        if start < cursor:
            raise ValueError("Regions overlap")
        cursor = start + entry["length"]
        totals["unknown"] -= entry["length"]
        totals[entry["state"]] += entry["length"]
        if lookup is not None and start <= lookup < cursor:
            result["selected"] = entry
    return result


def pattern(fmt, query):
    if isinstance(query, str):
        if fmt == "hex" and re.fullmatch(r"(?:[0-9a-fA-F]{2}){1,256}", query):
            return bytes.fromhex(query)
        if fmt == "text" and re.fullmatch(r"[ -~]{1,256}", query):
            return query.encode("ascii")
    raise ValueError("Use 1–256 bytes of contiguous hex pairs or printable ASCII text")


async def matches(data, needle, start):
    # Count overlaps, even on dense zero-filled images. Limit the result payload.
    prefix = [0] * len(needle)
    j = 0
    for i in range(1, len(needle)):
        while j and needle[i] != needle[j]:
            j = prefix[j-1]
        if needle[i] == needle[j]:
            j += 1
        prefix[i] = j
    found, count, j = [], 0, 0
    for i, byte in enumerate(data):
        if i and i % 65536 == 0:
            await asyncio.sleep(0)  # Yield between banks without losing a partial match.
        while j and byte != needle[j]:
            j = prefix[j-1]
        if byte == needle[j]:
            j += 1
        if j == len(needle):
            if count < MAX_MATCHES:
                found.append(f"{start+i-j+1:06X}")
            count += 1
            j = prefix[j-1]
    return dict(matches=found, match_count=count, truncated=count > len(found))
