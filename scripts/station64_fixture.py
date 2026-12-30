"""Build an offline Station 64 rehearsal. No device access."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"src"))
import asm_debug
import reu
import reu_regions
import reu_snapshots

SIZE = 256 * 1024
START = 0x00F800
CHUNK = 4096
COUNT = 3
CAPACITIES = tuple(reu.SIZES.values())


def layouts():
    chunks = [dict(name=f"Episode_{i}", state="allocated", length=CHUNK,
                   address=f"{START+i*CHUNK:06X}") for i in range(COUNT)]
    regions = [dict(name="Save", address="000100", length=256, state="reserved"),
               *chunks, dict(name="Other", address="030000", length=65536, state="reserved")]
    return dict(capacity_bytes=SIZE, regions=regions)


def build(out):
    layout = layouts()
    regions = reu_regions.memory_map(layout, CAPACITIES)["regions"]
    chunks = [r for r in regions if r["state"] == "allocated"]
    out.mkdir(parents=True, exist_ok=False)

    def save(name, data):
        (out/name).write_text(json.dumps(data, indent=2)+"\n", encoding="utf-8")

    save("regions.json", layout)
    before = bytes((i*29 ^ (i >> 8) ^ 0xA5) & 255 for i in range(SIZE))
    pak = bytearray((i*73 + (i >> 8)*11 + 17) & 255 for i in range(COUNT*CHUNK))
    pak[:9] = b"STATION64"
    (out/"episode.pak").write_bytes(pak)
    (out/"before.reu").write_bytes(before)
    for name in ("station_loader.s", "checkpoints.inc"):
        shutil.copyfile(ROOT/"examples"/name, out/name)
    subprocess.run(["ca65", "-g", "-D", "DEBUG", "station_loader.s", "-o", "loader.o"],
                   cwd=out, check=True)
    subprocess.run(["ld65", "-t", "none", "-S", "0x07ff", "loader.o", "-o", "episode.prg",
                    "--dbgfile", "episode.dbg", "-Ln", "episode.lbl"], cwd=out, check=True)
    symbols = asm_debug.symbols(dict(path=out/"episode.dbg", space="c64"))
    save("c64.json", symbols)
    labels = {s["name"]: s for s in symbols["matches"]}
    payload = int(labels["payload"]["address"], 16)
    (out/"reu.lbl").write_text("".join(f"al {r['address']} .{r['name']}\n" for r in chunks),
                               encoding="ascii")
    save("reu.json", asm_debug.symbols(dict(path=out/"reu.lbl", space="reu")))
    expected = bytearray(before)
    expected[START:START+len(pak)] = pak
    (out/"expected.reu").write_bytes(expected)
    binary = bytearray((out/"episode.prg").read_bytes())
    offset = payload - int.from_bytes(binary[:2], "little") + 2
    if offset < 2 or binary[offset:] != pak:
        raise ValueError("PRG payload does not match the PAK")
    binary[offset+CHUNK+42] ^= 1
    (out/"fault.prg").write_bytes(binary)
    actual = bytearray(before)
    events = []
    for i, region in enumerate(chunks):
        start = int(region["address"], 16)
        pos = offset+i*CHUNK
        actual[start:start+CHUNK] = binary[pos:pos+CHUNK]
        ref = pak[i*CHUNK:(i+1)*CHUNK]
        events.append(dict(sequence=i+1, address=region["address"], length=CHUNK,
                           c64=f"{payload+i*CHUNK:04X}", direction="C64 → REU", source="fixture",
                           checkpoint=labels[f"chunk{i}"]["address"],
                           expected_crc32=reu_snapshots.crc(ref),
                           verification="passed" if actual[start:start+CHUNK] == ref else "failed"))
    (out/"actual.reu").write_bytes(actual)
    delta = reu_snapshots.diff(dict(baseline=out/"expected.reu", current=out/"actual.reu"), CAPACITIES)
    if delta["changed"] != 1:
        raise ValueError("Expected exactly one mismatch")
    change, = delta["ranges"]
    addr = change["address"]
    region = reu_regions.memory_map(dict(layout, address=addr), CAPACITIES)["selected"]
    event, = (e for e in events if e["verification"] == "failed" and e["address"] == region["address"])
    event["mismatch"] = addr
    save("trace.json", dict(format="DMT1", source="fixture", dropped=0, saturated=False, events=events))
    source = labels[f"chunk{event['sequence']-1}"]
    result = dict(change=change, pak_offset=int(addr, 16)-START, region=region["name"],
                  transfer=event["sequence"], checkpoint=source, build="53363401")
    save("diagnosis.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="new output directory")
    print(json.dumps(build(parser.parse_args().directory), indent=2))
