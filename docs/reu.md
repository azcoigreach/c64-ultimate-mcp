# REU development and verification

See [DMA tracing and replay](observability.md) for the transfer history.

## Inspect a dump

Open [the inspector](../inspector/index.html) from a checkout in a modern desktop browser. It is a standalone HTML file. No server, package install or hardware connection is needed. On Linux, run `xdg-open inspector/index.html` from the repository root.

1. Start with the synthetic 16 MiB sample. Its first difference is at `$00FFFE`. Press **Next** to cross into bank 01 at `$010000`. **Previous** wraps to the last difference at `$FFFFFF` from the first one.
2. For real data, stop the application at a consistent checkpoint. In the Ultimate file browser select a writable folder and use **F1 → C64 Machine → Save REU Memory** where available. Copy the resulting raw `.reu` file to the PC. Keep the application quiescent while capturing an image.
3. Use **Open .reu** for the current dump, followed by **Compare image** for a known-good reference of the same size. A matching baseline proves equality only for the two captures. Select a bank, click a byte or enter a hex address. Arrow keys move within the focused map or hex view. Page Up and Page Down move 256 bytes in the hex view.
4. The map counts nonzero bytes. Allocation requires an application map. A dot marks a bank with differences. The text preview approximates printable uppercase PETSCII. Unsupported graphics and control codes appear as a middle dot. Use the hex values for exact comparisons.

The selected page shows its CRC32. Compare it with `reu_checksum` using the page start address and length 256. Home and End move to the edges of a page or bank row. Add Ctrl to move to the beginning or end of the image.

Files stay in browser memory. Clearing a comparison or loading a new current image discards the old reference. The standalone file cannot contact the C64U. For hardware use the [optional local viewer](#live-viewer).

## Regions, search and previews

Try the sample first. Search for the ASCII text `STATION`, then use **Regions** to visit **Antenna sprites**. Choose **Preview** to see the first sprite and press the right frame arrow for the second. The sample also marks a reserved area near the top of bank FF.

- **Regions** imports a local JSON map matching the image capacity. The [example map](../examples/episode-map.json) describes the synthetic sample. Addresses have one to six hex digits without a prefix. Lengths are decimal bytes. A region can cross banks. Up to 256 nonoverlapping regions are supported. Each name must be unique ignoring case and contain 1–64 printable ASCII characters without surrounding spaces. States are `allocated`, `reserved`, `free` and `unknown`. Gaps stay unknown even if every byte is zero. This metadata never authorizes a hardware write.
- **Search** scans contiguous hex byte pairs (optional spaces in the UI) or case-sensitive printable ASCII, 1–256 bytes. Restrict the search to a named region or scan the image. Overlaps count. The first 128 matches are navigable and the total includes every match.
- **Bookmarks** stores labels and addresses in local browser storage, grouped by source type, image name and capacity. Same-name images of equal size share bookmarks. Saving an existing label moves it. Use **Remove** to delete it. Browsers that block storage cannot retain bookmarks after leaving the image.
- **Export** saves raw bytes from a hex start address and decimal length. No PRG header is added. Select the current page or start at the cursor. Compare the displayed CRC32 with `reu_checksum` for ranges up to 4096 bytes.
- **Preview** interprets data at the cursor as a monochrome 24 × 21 sprite (63 bytes with a 64-byte frame step) or an 8 × 8 character (8 bytes). Both use the most significant bit first. Pick ink and paper colors. A frame that does not fit is hidden.

The selection shows its allocation and comparison state in text. **Verified against reference** applies only to that byte in the chosen images. In hardware mode, search, preview and export use only the unexpired captured page. A named region search uses the intersection with that page. Use an image for a larger search.

### MCP examples

Supply the [map JSON](../examples/episode-map.json) as arguments to `reu_memory_map`. Optionally include `"address":"010000"` to identify the selected region. The result lists regions in address order and byte totals by state.

Use `reu_search` with an address and length or a single region object from the map. The MCP accepts contiguous hex pairs without spaces or printable ASCII text. It supports a full image or up to 4096 bytes through the dedicated reader.

```json
{"source":"image","image":"/tmp/episode.reu","region":{"name":"Sector header","address":"00FFF0","length":48,"state":"allocated"},"format":"text","query":"STATION"}
```

```json
{"source":"reader","address":"00FFF0","length":64,"format":"hex","query":"53544154494F4E"}
```

## Live viewer

The browser connects to the running MCP. It never loads a PRG, takes a full image or writes REU data. As with any REU2 read, the helper uses C64 scratch RAM and controller registers. Use a dedicated session. Save work first and follow the [helper instructions](#interactive-helper).

1. Set `C64_ULTIMATE_HOST`, `C64_REU_READER=1` and `C64_INSPECTOR_PORT=6464` in the environment of the **same** MCP process. Leave `C64_REU_WRITE_RANGE` unset for read-only use. Restart the MCP and run the interactive REU2 helper on the C64U.
2. Open [the local viewer](http://127.0.0.1:6464/) on that computer. It starts with sample data. Select **Read C64U** and check for **Hardware**, the configured capacity and a capture time. Select a bank or jump to a byte to fetch its 256-byte page. Only that page is known. There is no background polling.
3. Choose **Refresh page** after a change. Compare the page CRC32 and bytes with `reu_read` using source `reader`, the same page address and length 256 while the data is stable. Captures expire after 30 seconds. A partial, stale or failed reply clears the dump. **Cancel** stops the request. **Disconnect** returns to the sample.
4. An interrupted request can leave a command unconfirmed. Follow [interrupted commands](#interrupted-commands) before retrying. When finished, disconnect, exit the helper and unset both viewer options.

The optional listener binds to IPv4 loopback only (ports 1024–65535). A same-origin POST to `/api/page/00FF00` with `X-REU-Inspector: 1` reads one aligned page. The endpoint accepts no file path, target host, arbitrary length or write command. Responses include source, capacity, capture time, connection status, bytes and CRC32. Use a trusted machine. Local processes can send HTTP requests. Never forward this port.

Browser and stdio calls share one event loop, device lock and recovery state. One opted-in MCP process reserves TCP `127.0.0.1:46464` without listening. This fixed port coordinates accounts and device aliases in the same network namespace, even when they choose different viewer ports. A port conflict prevents startup. The OS releases the reservation on process exit. Use a single computer and network namespace for the device. Independent computers, isolated containers, direct REST calls and older clients cannot participate in this lock.

## MCP tools

Use the server from this checkout. The original C64 `read_memory` and `write_memory` tools address C64 memory only. The new tools accept REU byte offsets in hex, without prefixes, and decimal lengths. Reads, checksums and verification accept 1–4096 bytes. Each hardware compare, write or test accepts 1–256 bytes. A bank is 65536 bytes. Bank 01, offset 0020 maps to address `010020`.

| Tool | Example JSON arguments |
| --- | --- |
| `reu_detect` | `{}` |
| `reu_read` | `{"source":"image","image":"/tmp/episode.reu","address":"00FFF0","length":64}` |
| `reu_checksum` | `{"source":"image","image":"/tmp/episode.reu","address":"010000","length":4096}` |
| `reu_verify` | `{"source":"image","image":"/tmp/episode.reu","address":"010000","expected":"53544154494F4E203634"}` |
| `reu_compare` | `{"source":"reader","address":"00FFF0","expected":"5354"}` |
| `reu_test` | `{"source":"reader","address":"00FFF0","length":32,"confirm_write":true}` |
| `reu_write` | `{"source":"reader","address":"00FFF0","data":"5354","confirm_write":true}` |

**The last example permanently overwrites two bytes.** Reserve space and save the originals before using it. The test temporarily changes memory and attempts to restore it.

Detection reads the configured capacity and reports `capacity_tested: false`. If a command is still unconfirmed, it also [checks the mailbox](#interrupted-commands). Image paths are local to the MCP server. Full raw images must be 128, 256 or 512 KiB or 1, 2, 4, 8 or 16 MiB. The server returns an eight-digit CRC32 for the requested range. Verification compares every byte, returns a count and lists up to 16 mismatches with absolute addresses. Read smaller ranges to drill down.

## Dedicated hardware session

Running a PRG replaces the current BASIC program. Save your work and a full REU image first. Reserve C64 RAM at `$C000–$C2FF`. Save those bytes and record the C64U speed register `$D031` before loading a PRG. On the test machine, launching a PRG reset the speed setting. Use a single client, normal I/O mapping, KERNAL IRQs and no other REU or DMA users. The helper takes over the controller registers and disables REU interrupts. It does not restore prior controller state. For a running application, inspect a saved image instead.

Build both programs with cc65 from the repository root. Only the second build runs a test automatically.

```sh
mkdir -p build
ca65 examples/reu_reader.s -o build/reader.o
ld65 -t none -S 0x07ff build/reader.o -o build/reader.prg
ca65 -D SELFTEST examples/reu_reader.s -o build/diagnostic.o
ld65 -t none -S 0x07ff build/diagnostic.o -o build/diagnostic.prg
```

### Interactive helper

1. Use `reu_detect` to check that the configured REU is enabled. Run `reader.prg` and wait for **REU2 READY**. No tool installs the helper automatically.
2. Set `C64_ULTIMATE_HOST` and `C64_REU_READER=1` on the MCP server from this checkout. Restart that server. Leave `C64_REU_WRITE_RANGE` unset for read-only REU access. Even reads use C64 scratch RAM.
3. Call `reu_read` with `{"source":"reader","address":"00FFF0","length":32}`. Save the returned hex. Use it as `expected` in `reu_compare`. Flip byte 16 (zero-based) in the expected data and compare again. Expect one mismatch at `010000`. On a 16 MiB unit check `FFFFFF` with length 1. Length 2 must fail.
4. For a temporary test, choose a disposable REU interval, for example `C64_REU_WRITE_RANGE=00FFF0-01000F` (hex, inclusive). Restart the server with that setting. Run the `reu_test` example within that interval. Expect `verified`, `compare_passed`, `restored` and `guards_intact` to be true. Check `guards_checked` for two neighbors, or one at either end of memory.
5. To exercise `reu_write` without retaining changes, supply the **original** hex read in step 3 as `data` at the same address. Confirm the hardware comparison and readback, then repeat the original read. A normal write persists even if verification fails.
6. After calls finish successfully, press **Q**. Check for BASIC READY, restore saved C64 scratch bytes and the original speed, and verify both by reading them back. Disable the server opt-ins. The helper does not perform this cleanup for you.

Both write operations require `confirm_write: true` and must fit entirely inside the reserved interval and configured capacity. These checks apply to the Python REU tools. Other software with direct access to C64 RAM can bypass the mailbox protocol. Use a trusted, exclusive session.

### Mailbox protocol

| Address | Purpose |
| --- | --- |
| `$C000–$C003` | ASCII REU2, invalidated on exit |
| `$C004` | Jiffy heartbeat |
| `$C005` | Idle 0, FETCH 1, STASH 2, COMPARE 3, temporary test 4 |
| `$C006–$C007` | Request and completion tokens |
| `$C008–$C00A` | 24-bit little-endian REU address |
| `$C00B` | Byte count, zero encodes 256 |
| `$C00C` | Success 0, mismatch 1, DMA error 2, restoration failure 3 |
| `$C100–$C1FF` | Transfer buffer |
| `$C200–$C2FF` | Backup for a temporary test |

Within one MCP process, all device tools share a lock. A live REU call holds it from the configuration check through the final readback, including scratch restoration and guard verification. Memory writes, resets and program launches wait their turn. A multi-step launch also finishes its keyboard writes before an REU call can start. Offline image reads and local conversions do not take the lock. Other server processes and direct device clients remain independent.

The server checks the signature, heartbeat and idle tokens, stages and verifies any payload, checks the address and token, then publishes the command last. The helper disables IRQs during DMA and publishes completion before returning to idle. The server checks ownership again after reading the result. Reads over 256 bytes use multiple transfers and can span banks. They are not atomic snapshots.

STASH runs hardware COMPARE followed by FETCH. The server checks the returned bytes independently. The temporary test inverts each original byte and uses the same write path. The helper backs up the original bytes first, restores them and runs a second COMPARE before acknowledging, even if the network reply is lost. The host then rereads the interval and its available neighbors. The test CRC describes the test pattern read back before restoration.

### Interrupted commands

The C64 can keep working after a timeout, cancellation or lost REST reply. If the server cannot confirm a published command, it rejects queued and new device operations. It never retries the command automatically. Local tools and offline images remain available.

1. Leave the C64 and helper running. Keep the same MCP process open. The block is held in that process and cannot protect against a restart, a second client or power loss.
2. Call `reu_detect` to check for late completion. It reads the mailbox without issuing DMA commands. To unblock, the helper must be idle with a changing heartbeat, an intact signature, matching request and completion tokens, the original address and length, and a valid result. A busy helper, an unreadable or stale reply, or a DMA error keeps the block in place.
3. A response containing `completion_confirmed: true` means the helper finished. It does not establish that the original operation passed host verification. Reread the range and its guards against the saved originals before continuing. Previously rejected requests are discarded.
4. If completion cannot be confirmed, use `read_memory` to inspect the header at `$C000` (13 bytes) and preserve the backup at `$C200` (up to 256 bytes). During the block, only reads wholly within `$C000–$C2FF` are allowed through this tool. An explicit restoration failure keeps the session blocked even if a later status changes. Preserve the backup and original image and resolve recovery before restarting the server or reusing scratch space.

If normal host verification finds different bytes after the helper reports restoration, the test returns the original range in `recovery_hex`.

## Physical C64U diagnostic

**Only run `diagnostic.prg` on a dedicated 16 MiB C64U with C64U Turbo Registers enabled.** It runs immediately and independently of the server write range. It temporarily changes 320 distinct REU bytes per pass and the speed register. This is a sampling test. No destructive fill of the entire REU is included.

1. Follow the dedicated-session backup steps above. Reserve `$00FFF0–$01000F`, `$FFFFE0–$FFFFFF` and offset `$7FFF` in each of the 256 banks. Run the diagnostic with no interactive helper active.
2. Wait for READY. Read 24 bytes from C64 `$C010`. Require `$C01E = A5` and identical entry and exit speed values in `$C010` and `$C011`. Compare these with the pre-load setting separately.
3. Decode the two four-byte rows at `$C020` and `$C024`. The first byte is speed readback (low nibble 0 then F). The remaining three bytes report the bank crossing, final range and alias check, respectively. Require all three to be zero in both rows. Codes 1–3 match the mailbox results, 4 signals a data, guard or negative comparison failure, 5 signals a bank marker or read failure, and FF means the step did not run.
4. Each boundary check writes a known pattern, checks COMPARE and FETCH, restores the originals and checks them again. It also exercises a deliberate mismatch and checks adjacent bytes and a buffer sentinel. The alias check saves all 256 originals before writing distinct markers, checks all banks, restores all banks and rereads them. If a step fails, save the results and backup page before further action.
5. After success, restore the saved C64 scratch RAM and pre-load clock setting and verify them. Keep the REU image until verification is complete.

### Physical results for PR 19

A 16 MiB PAL C64U running JiffyDOS returned completion marker `A5` and the following rows. The speed column records register values. No independent clock measurement was made.

| Setting | Speed | Crossing | Final range | Bank markers |
| --- | --- | --- | --- | --- |
| Normal | 00 | 00 | 00 | 00 |
| Turbo | 0F | 00 | 00 | 00 |

The loader changed `$D031` from `0F` to `00` before entry. The diagnostic restored its entry value of `00`. The pre-load value `0F` was restored and verified separately.

The branch's Python code also ran against the interactive helper through the existing MCP configuration and memory tools. Hardware COMPARE caught a single deliberate difference at `$010000`. A 32-byte temporary test spanning the bank boundary passed with both guards intact. Writing the original bytes back through `reu_write` passed COMPARE and FETCH. A separate read matched the original and a one-byte read succeeded at `$FFFFFF`. The session ended at BASIC READY with the original 768 bytes of C64 scratch RAM verified.

## Automated tests

From the checkout with the project's Python requirements installed, run

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
node --test tests/*.test.cjs
python3 test_basic_workflow.py
```

The assembly test needs ca65 and ld65. Emulation additionally needs x64sc. Check the test output for skips. VICE uses an isolated test ROM from [reader_rom.s](../tests/reader_rom.s) and a synthetic REU image. It checks FETCH, the diagnostic on 16 MiB and a deliberate alias on 8 MiB, then compares each entire image with its original. The simulated speed register is ordinary RAM.

The [interactive VICE test](../tests/readback.inc) drives the same mailbox as Python. It writes across `$00FFFF`, stages deliberately wrong bytes, and requires both a COMPARE mismatch and the actual REU bytes returned by FETCH. It checks the IRQ mask after each command, restores the original pair, clears the transfer buffer and fetches again. The test harness compares the complete image on exit. A separate Python test injects a corrupt readback after a successful hardware comparison and requires `verified: false` with a mismatch at `$010000`.

The helper performs the DMA operations. During a normal write the host checks the fetched bytes against the requested payload. During a temporary test the helper verifies restoration with hardware COMPARE before acknowledging. Python then reads the original interval and guards independently. A late acknowledgment after a disconnect confirms command completion only.

The Python protocol tests inject stale data, failed staging, lost replies, restoration failures and competing requests. Node tests exercise the model and the actual UI handlers in a simulated DOM. The browser suite checks keyboard focus, desktop and phone widths, real file input, page checksums, bookmarks, exported bytes and both sample sprite frames in Chrome. All browser tests use synthetic data. The loopback test uses a simulated REU2 mailbox and opens a real local HTTP socket.

With Chrome and Node.js installed, run the browser checks from the repository root.

```sh
npx --yes --package=@web/test-runner@0.18.3 web-test-runner tests/inspector.browser.js
```

## Interrupted staging

A lost request-token write is tracked even before a command is published. The MCP requires the original idle tokens, target and status before it releases that block. After publication, the block stays active through buffer readback and a final header check. Recovery confirms that the command completed and the buffer is readable under the same header. Verify the actual REU data separately after any interrupted write. A recovery check never replays a write.

The staging interlock starts before the first payload or target write. After a lost payload reply, recovery also requires the sent prefix to match under the original header. After a lost target reply, it requires the intended address and length. A mismatch requires inspection of scratch RAM before recovery.


If the request token is staged but the command was never issued, first stop other clients and use the default read-only `reu_detect`. If the tokens still differ, call `reu_detect` with `{"rollback_staged_token":true}` on the same server with the dedicated reader enabled. This requires the exact outstanding token, an idle command byte, matching target, previous acknowledgment and status, and a moving heartbeat. It restores only $C006 and checks idle state again. It never sends a DMA command. A changed header or lost response keeps the interlock. Check again without the flag before any further recovery. `staging_cleared` indicates that no transfer was issued.
