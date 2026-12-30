# Observing REU activity

## DMA trace

Use `dma_trace` with `{"source":"mcp"}` to export a DMT1 JSON object. The running server records the latest 128 REU2 mailbox attempts, including page reads from the inspector. The log lives in memory until process exit. It contains command metadata, never payloads. A single REU2 command can perform several DMA operations. Each page has its own sequence number, start time (UTC) and elapsed host time in microseconds, including transport and staging. Unconfirmed attempts may not have reached the device. A late acknowledgement does not retroactively verify data.

**DMA trace → Read MCP log** in the [local viewer](reu.md#live-viewer) obtains that same history. Use **Export JSON** and **Open trace JSON** for offline analysis. You can also save the JSON object returned by the tool directly. Step through the list or select **Next problem** to visit a mismatch or the beginning of an unconfirmed or failed range. Replay moves the cursor only. The bytes belong to the currently loaded image or unexpired page, never to a historical recording. Choose a matching image. Capture other hardware pages explicitly.

### Individual 6502 operations

The default helper leaves the trace page alone. To trace actual STASH, COMPARE and FETCH instructions, follow the [dedicated helper precautions](reu.md#interactive-helper) and **also reserve, back up and restore $C300–$C3FF**. Build the interactive helper with instrumentation in a separate PRG.

```sh
mkdir -p build
ca65 -D TRACE examples/reu_reader.s -o build/traced.o
ld65 -t none -S 0x07ff build/traced.o -o build/traced.prg
```

Set `C64_DMA_TRACE=1` on the MCP process, stop generating new transfers and call `dma_trace` with `{"source":"assembly"}` before reusing the page. This reads the page twice under the device lock and rejects changing or busy data. It does not install a program. In another application, include [dma_trace.inc](../examples/dma_trace.inc), provide the same page-oriented `dma_raw`, `addr` and `count` interface as [reu_reader.s](../examples/reu_reader.s), initialize once, then call `dma` with IRQs masked. Restrict transfers to the configured REU size. One producer owns the page.

DMT1 stores a busy byte at +4, a little-endian total at +5 and a saturation flag at +7. Eight 16-byte slots start at +16. Each holds a 16-bit sequence, command, C64 page, 24-bit REU address, byte count (0 means 256), result and the three big-endian KERNAL jiffy bytes from before the command. The oldest entry is overwritten first. After event 65,535 recording stops, further loss sets the saturation flag and the drop count becomes a lower bound. Jiffies wrap and may stall with interrupts masked. Use sequence numbers for ordering within one log. Clocks and sequences are independent across sources.

A successful plain transfer is unchecked. Verification comes from COMPARE or host readback. Test and restore also produces independent readback events for the interval and its guards. No source sees unrelated or uninstrumented DMA. Trace metadata alone cannot prove that an address was unchanged between observations.

## Snapshots and comparisons

Use a stable application checkpoint for each capture. Two matching reads catch changes during collection, including many torn transfers. They cannot prove that a running application never changed memory between reads. The reader holds the MCP device lock across both passes. External DMA users must be stopped.

- **reu_dump** saves raw bytes. Use a new `.reu` file for a full image, or a `.bin` file for an arbitrary range. Save the returned JSON with the dump if you need its capture time. An unlabelled binary slice is not a baseline.
- **reu_snapshot** saves a new `.reusnap` file with UTC capture time, source, capacity, start, length and CRC32. The header and payload are covered by a SHA-256 digest to detect corruption. This is not proof of provenance. Choose a trusted directory on a filesystem with hard-link support. Both tools finish writing before publishing and never replace existing destinations.
- **reu_diff** compares two full raw images or snapshots without modifying either. Raw images use filesystem modification times. Differing extents require an explicit absolute address and length contained in both files. Results include CRC32 for each selected interval, exact mismatch counts by bank, and the first 128 contiguous changed ranges. A bank boundary starts a new run. Before and after values refer to the first byte in each run.

Capture a complete image or specify both address and length. A live reader requires both and supports at most 4096 bytes. For a whole hardware capture, [save the REU image](reu.md#inspect-a-dump) first.

```json
{"source":"image","image":"/tmp/episode.reu","output":"/tmp/run-01.reusnap"}
```

Use the same arguments with a different output filename for the next run. Compare the two snapshots with `reu_diff`.

```json
{"baseline":"/tmp/run-01.reusnap","current":"/tmp/run-02.reusnap","address":"00FFF0","length":64}
```

For a selected live baseline use `reu_snapshot` with the dedicated REU2 helper running.

```json
{"source":"reader","address":"00FFF0","length":64,"output":"/tmp/header-01.reusnap"}
```

To compare whole dumps visually, open the current raw `.reu` in the inspector and use **Compare image** for the earlier raw dump. Use the hex addresses from the diff to jump to changed bytes.
