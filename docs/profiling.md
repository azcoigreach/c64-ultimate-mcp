# Profiling CPU and REU operations

This workflow targets **C64U Turbo Registers** mode. The speed table and bit 7 come from the [Ultimate register guide](https://1541u-documentation.readthedocs.io/en/latest/config/turbo_mode.html). The C64U uses the 64 MHz table. The original U64 has different speed indices and is rejected. Use a dedicated session with normal I/O mapping and one client. Stop other REU users.

- `turbo_get` returns PAL or NTSC, configured menu speed, menu badline timing, selected register speed, badline bit and the raw $D031 value. These settings do not measure execution speed.
- Set `C64_TURBO=1` only for an authorized session. Call `turbo_set` with `{"mhz":8,"confirm":true}`. This changes the register, preserving the badline setting. It does not persist menu changes. Call it again with `{"restore":true,"confirm":true}` to return to the first saved value. Each write is read back. A failed set attempts rollback. Normal shutdown checks for outstanding commands up to three times before restoring speed. If the device remains unconfirmed, the server reports the register value for manual recovery and avoids a conflicting write. Always record the initial value independently. A crash or disconnect can prevent restoration.
- `benchmark` requires the same opt-in, explicit confirmation and the TB01 program below. It cannot run alongside REU2. No tool here launches a PRG automatically.

## Dedicated measurement

1. Save work. Loading a program replaces BASIC and can reset Turbo. Record the register **before** launch. Save $C500–$C6FF. Reserve that memory until cleanup. The helper uses REU controller registers and disables REU interrupts. It only FETCHes and COMPAREs REU contents.
2. Assemble the program, load it and wait for **TB01 READY** and a stable machine. Leave KERNAL timer A running in normal continuous mode. Allow the startup speed override to clear. Check the current register after launch.

```sh
mkdir -p build
ca65 examples/turbo_probe.s -o build/probe.o
ld65 -t none -S 0x07ff build/probe.o -o build/probe.prg
```

3. Run `benchmark` on a stable range. The 1 MHz baseline is automatic. Select one to fifteen distinct supported Turbo settings, 1–256 bytes and 1–10 repetitions. A short run is best over a slow connection.

```json
{"address":"00FFF0","length":256,"turbo_mhz":[8,64],"repetitions":2,"confirm":true}
```

4. Check errors and register readback. A lost command reply blocks device operations until `reu_detect` confirms completion and speed restoration. Do not replay a command with uncertain status. Quit with Q after the probe is idle. Restore the original scratch bytes and pre-launch speed. Verify both and disable the opt-in.

## Reading results

Each sample selects a speed, times the same loop, fetches the same REU range, checks it with hardware COMPARE, then consumes it with a bytewise XOR. The helper restores $D031 **before** acknowledging. The host checks the XOR, compares actual bytes across samples and reports CRC32. Changed inputs and helper failures are excluded from speed medians.

`device_ticks` are elapsed CIA1 timer A counts including measurement overhead for each section. The probe waits for timer headroom and rejects invalid readings. It reads the running timer, without reprogramming it. The CPU estimate uses 5,377 nominal cycles of a page-contained NOP loop divided by elapsed ticks after subtracting a paired empty measurement. PAL and NTSC use nominal PHI2 rates. This is effective throughput under display contention and timer quantization, not an oscillator measurement. Small blocks can be dominated by instrumentation. `host_ms` includes mailbox staging, heartbeat wait, execution and network round trips. Never derive CPU speed from host latency.

## Physical check

On a PAL C64U with badline timing enabled and 64 MHz configured, launching the PRG changed $D031 from $0F to $00. The operator restored $0F before testing. The explicit 1 MHz set and restore both read back correctly. Using the example above, all six samples returned identical data, with zero errors.

| Selected MHz | Median effective MHz | FETCH ticks | COMPARE ticks |
| --- | --- | --- | --- |
| 1 | 0.946 | 306, 306 | 349, 306 |
| 8 | 6.989 | 78, 78 | 78, 79 |
| 64 | 62.326 | 63, 65 | 63, 64 |

The test bridge took 3.93–4.07 seconds per sample including host overhead. These two observations per mode are a functional check only. After Q, the operator verified BASIC READY, $0F and all saved scratch bytes. REU data was read only.

## Interrupted setup

If a temporary change and its rollback both fail, the MCP blocks mutations until a confirmed `turbo_set` with `{"restore":true,"confirm":true}` reads back the original register. The server also attempts this on orderly shutdown. Keep register mode enabled and record the initial value separately.

A lost TB01 staging reply blocks subsequent commands. Check with `reu_detect`. For an **unissued** TB01 token only, stop other clients, leave the helper running, and use `reu_detect` with `{"rollback_staged_token":true}` and `C64_TURBO=1`. It checks the staged request, previous acknowledgement, heartbeat and speed before restoring $C506 alone. It verifies the idle header and speed again before releasing the block. After a lost rollback reply, first retry the read-only check. Never replay uncertain DMA. If the exact staged request is absent, preserve the state for manual inspection.
