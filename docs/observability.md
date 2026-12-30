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
