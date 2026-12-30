# REU development and verification

## Inspect a dump

Open [the inspector](../inspector/index.html) from a checkout in a modern desktop browser. It is a standalone HTML file. No server, package install or hardware connection is needed. On Linux, run `xdg-open inspector/index.html` from the repository root.

1. Start with the synthetic 16 MiB sample. Its first difference is at `$00FFFE`. Press **Next** to cross into bank 01 at `$010000`. **Previous** wraps to the last difference at `$FFFFFF` from the first one.
2. For real data, stop the application at a consistent checkpoint. In the Ultimate file browser select a writable folder and use **F1 → C64 Machine → Save REU Memory** where available. Copy the resulting raw `.reu` file to the PC. Keep the application quiescent while capturing an image.
3. Use **Open .reu** for the current dump, followed by **Compare image** for a known-good reference of the same size. A matching baseline proves equality only for the two captures. Select a bank, click a byte or enter a hex address. Arrow keys move within the focused map or hex view. Page Up and Page Down move 256 bytes in the hex view.
4. The map counts nonzero bytes. Allocation requires an application map. A dot marks a bank with differences. The text preview approximates printable uppercase PETSCII. Unsupported graphics and control codes appear as a middle dot. Use the hex values for exact comparisons.

Files stay in browser memory. Clearing a comparison or loading a new current image discards the old reference. There is no live browser connection in this version.

## MCP tools

Use the server from this checkout. The original C64 `read_memory` and `write_memory` tools address C64 memory only. The new tools accept REU byte offsets in hex, without prefixes, and decimal lengths from 1 through 4096 bytes. A bank is 65536 bytes. Bank 01, offset 0020 maps to address `010020`.

| Tool | Example JSON arguments |
| --- | --- |
| `reu_detect` | `{}` |
| `reu_read` | `{"source":"image","image":"/tmp/episode.reu","address":"00FFF0","length":64}` |
| `reu_checksum` | `{"source":"image","image":"/tmp/episode.reu","address":"010000","length":4096}` |
| `reu_verify` | `{"source":"image","image":"/tmp/episode.reu","address":"010000","expected":"53544154494F4E203634"}` |

Detection reads configuration only. It reports `capacity_tested: false`. Image paths are local to the MCP server. Full raw images must be 128, 256 or 512 KiB or 1, 2, 4, 8 or 16 MiB. The server returns an eight-digit CRC32 for the requested range. Verification compares every byte, returns a count and lists up to 16 mismatches with absolute addresses. Read smaller ranges to drill down.

## Experimental hardware reader

**Use only in a dedicated session.** Running the PRG replaces the current BASIC program and uses the REU controller. Save any work first. For an already running application, use a saved image instead. No tool automatically installs the reader. The reader performs FETCH only, with no REU writes. Its host requests do write to C64 RAM.

Build with cc65 from the repository root.

```sh
mkdir -p build
ca65 examples/reu_reader.s -o build/reader.o
ld65 -t none -S 0x07ff build/reader.o -o build/reader.prg
```

1. Check the configured REU size and ensure REU mode, normal KERNAL IRQs and I/O mapping are active. Use a disposable test session with known REU data. Run the PRG and wait for the REU READER message. Do not use a competing DMA client.
2. Set `C64_REU_READER=1` in the environment of this checkout's server and restart it. Set the correct `C64_ULTIMATE_HOST` for the test machine. Only one MCP server should use the helper. The Python lock serializes reader requests within one process.
3. Use `reu_read` with `{"source":"reader","address":"00FFF0","length":64}`. Compare with the saved image at the same offset. On a 16 MiB unit also read `FFFFFF` with length 1. Check data with known nonuniform bytes on either side of the boundary. Reject `FFFFFF` with length 2.
4. Once all calls finish, press **Q**. Verify that the next reader call refuses the inactive helper. Disable the opt-in after testing. If the connection fails mid-command, stop issuing requests and check the machine. Restart the helper before retrying a stuck transaction.

The helper owns `$C000–$C00A` and `$C100–$C1FF`. The header contains the four-byte REU1 signature, a jiffy heartbeat, state, request ID, completion ID and little-endian 24-bit source. The host publishes the address and token before state 1. The reader fetches 256 bytes, checks end-of-block status and publishes the matching token before state 0. State 2 indicates failure. Near the upper limit, the final page is fetched and sliced to avoid wrapping. The host rechecks ownership after reading. Multiple pages are separate transfers, not an atomic snapshot.

The reader assumes exclusive control of REU registers and disables REU interrupts for its transfers. It does not restore earlier controller state. The signature and heartbeat screen out stale RAM after reset but cannot protect against concurrent resets, unrelated memory writes or a second client. The VICE test covers assembly and DMA with a test ROM. It does not validate the physical C64U network path, jiffy timing or a particular firmware release.

## Tests

From the checkout with the project's Python requirements installed, run

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
node tests/inspector.test.cjs
python3 test_basic_workflow.py
```

The assembly test needs ca65 and ld65. The emulator test additionally needs x64sc. Both skip if their dependencies are unavailable. VICE uses a temporary test ROM assembled from [reader_rom.s](../tests/reader_rom.s), a synthetic image and isolated state. The ROM substitutes a host for GETIN and checks the cross-bank data, final byte, buffer guards and clean exit. The Node tests cover the inspector data model and script syntax. Visual checks are separate.

## Remaining work

- [Verified writes and hardware comparison](https://github.com/azcoigreach/c64-ultimate-mcp/issues/8) require an explicit write path, hardware validation and restoration checks.
- [Hardware test coverage](https://github.com/azcoigreach/c64-ultimate-mcp/issues/9) includes alias detection and repeatable checks at different CPU speeds.
- [Live browser inspection](https://github.com/azcoigreach/c64-ultimate-mcp/issues/11) will share the Python reader and expose capture freshness.
