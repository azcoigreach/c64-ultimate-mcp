# Trace a Station 64 PAK load

Use an original, synthetic episode to rehearse diagnosis without a device or private game data. This flat 12 KiB PAK demonstrates transfer boundaries. It does not implement an episode parser or disk I/O. The builder embeds the payload in a debugging PRG. No files are sent to hardware.

## Generate and inspect

Install the package dependencies and cc65 (ca65 and ld65). From the repository root, pick a new output directory.

```sh
python3 scripts/station64_fixture.py build/station
python3 -m unittest discover -s tests -p test_station.py -v
```

The generator rejects region overlap before allocating output. It preserves a patterned 256 KiB image in `before.reu`, overlays `episode.pak` in `expected.reu`, and flips bit 0 at payload offset $102A in a second executable, `fault.prg`. The modeled result of that executable is `actual.reu`. With x64sc installed, the VICE test runs both programs, resumes all three checkpoints and compares every byte of both resulting images, including unrelated banks. It uses a small test ROM and a disposable REU file.

1. Open `inspector/index.html`. Choose **Open .reu** → `actual.reu`, then **Compare image** → `expected.reu`. Expect one difference.
2. In **Regions**, choose **Open map JSON** → `regions.json`. The first block crosses the 64 KiB boundary. Save data at $000100 and bank $03 are reserved.
3. In **DMA trace**, use **Open symbols JSON** twice, once for `c64.json` and once for `reu.json`. Import `trace.json` with **Open trace JSON**. Fixture events describe modeled transfers. They contain no hardware timing.
4. Select **Next problem**. The cursor lands on $01082A, in Episode_1. Expected $BB became $BA. Subtract the second destination $010800 to get $2A. Add this to the second payload offset $1000 to locate the changed PAK byte.
5. Transfer 2 links to checkpoint `chunk1` in the generated `station_loader.s`. Check the corresponding source line in `diagnosis.json`. Here the source byte was already wrong before STASH. Successful DMA completion alone cannot prove correct content.

| Transfer | Payload offset | REU destination, inclusive | Checkpoint |
| --- | --- | --- | --- |
| 1 | $0000 | $00F800–$0107FF | chunk0 |
| 2 | $1000 | $010800–$0117FF | chunk1 |
| 3 | $2000 | $011800–$0127FF | chunk2 |

Each event records an expected CRC32 for 4,096 bytes. Rebuild and reimport all files together when changing the source. Assign a fresh BP01 build identifier and update the report for different code. The two generated PRGs share code and symbols, differing only in one data byte.

## Optional C64U procedure

**Both programs overwrite REU $00F800–$0127FF**, BASIC and scratch $C400–$C410. Timeout and detach both continue execution and allow all remaining writes. Never use the checkpoint as a write guard.

1. Use a disposable test session at BASIC READY, normal I/O mapping, working KERNAL IRQs and at least 256 KiB of REU. Stop other clients. Save work and a verified full REU backup with the Ultimate menu. Record speed and save scratch RAM independently. Establish a restore procedure before starting.
2. With explicit permission to write, load only `episode.prg`. Follow [checkpoint instructions](debugging.md) using build `53363401`. Compare the reported PC with the matching label in `c64.json`. Resume each stop using its current sequence. The loader uses controller registers and disables REU interrupts.
3. Verify BASIC READY and progress at $C410 ($03 means all three STASH operations completed, $FF means a DMA error). Save a separate post-run image. Compare the target range with `episode.pak` and check every other byte against your own backup. The generated images assume a synthetic baseline and capacity.
4. Restore the full backup, scratch area and original speed. Verify them independently. Disable debug access. After a disconnect, confirm that the loader has exited before restoring anything.
