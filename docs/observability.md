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

## Range watches

The **Watch** panel is available in [hardware mode](reu.md#live-viewer) after selecting **Read C64U**. Open it at the target address. Set a byte count (1–256), minimum interval (500–60,000 ms) and sample limit (1–1,000). Choose **Start watch**. Defaults are 16 bytes, 2 seconds and 60 samples. The first sample establishes the baseline. The panel keeps the last 12 observations, showing the first 16 changes in each. Times are UTC. The hex dump remains an independent, explicitly captured page. Closing the watch panel, changing sources or hiding the viewer stops sampling.

Start a separate MCP subscription with `reu_watch`.

```json
{"action":"start","address":"00FFF0","length":32,"interval_ms":2000,"max_samples":60}
```

Pass its returned ID to the same tool with `{"action":"next","id":"…"}` for each sample. Other actions taking the same ID are `status`, `pause`, `resume` and `stop`. MCP and browser IDs are scoped separately. There are four slots per process. Unused subscriptions expire after 90 seconds. A stopped watch releases its baseline immediately. Use a new subscription after the limit, a disconnect or an error.

**Backpressure and gaps.** Only one pull can be pending per subscription. No pull means no read. The interval starts when the last sample finishes. The viewer waits for each result before asking for another one. A paused watch retains the baseline. After resuming, the next result flags a gap. `missed` counts whole extra intervals elapsed after the next sample was due. Each reply includes the selected bytes, CRC32, absolute addresses of all changes relative to the preceding sample, a sequence number and timestamp. Changes that revert between samples are invisible. Use [instrumentation](#dma-trace) to study individual transfers.

All reads use the same device lock and REU2 interlock as `reu_read`. Pausing or stopping prevents future reads. Work already issued to the C64 can finish. If a disconnect interrupts an issued command, use `reu_detect` to confirm completion before restarting. Keep the helper running. Keep other DMA users stopped. The process lock cannot coordinate independent clients.

If a watch ends during staging, the host cancels the unissued token and verifies the idle header. A lost rollback reply blocks device operations. `reu_detect` checks the original idle tokens, target, prior status and heartbeat without writing or replaying a command. If the helper remains staged, follow the [reader recovery procedure](reu.md) before reusing scratch memory.

## Physical check on a 16 MiB C64U

The Phase 3 check used the traced REU2 helper, $D031 set to $0F and the Python operations forwarded through the existing device connection. A pair of two-pass snapshots bookended a two-sample watch of 32 bytes at $00FFF0. Both snapshots and both samples returned CRC32 `1FD72DE5`. The diff reported zero changed bytes. The two logs agreed on all six FETCH operations, including sequence, addresses, direction and length. The assembly ring dropped none.

At the requested 500 ms interval the second sample reported 16 missed intervals over that connection. This is a gap report, not a hardware throughput benchmark. No REU write was issued. After quitting to BASIC, all 1,024 bytes of saved scratch RAM and the original speed register were checked. The browser tests use simulated device data.

A second physical run exercised the stop and cancellation paths. After the C64U accepted each FETCH, the test harness held the host reply. Stopping the first watch let the command finish without delivering a late sample. Cancelling the second client left device access blocked until `reu_detect` confirmed the exact outstanding command. Both subscriptions were removed. The 6502 log showed exactly two FETCH operations and no retry. The test simulated a client disconnect in software and kept the network connected for cleanup.

## Session ownership and shutdown

A session with any of `C64_REU_READER`, `C64_DMA_TRACE`, `C64_DEBUG` or `C64_TURBO` enabled reserves the same loopback port. Use one server for concurrent features. On orderly shutdown, the server checks outstanding REU2, BP01 or TB01 operations even if the speed was never changed. If it cannot confirm completion it reports a recovery error instead of assuming a clean exit. Interlocks are process-local. Resolve any shutdown warning before starting another session.
