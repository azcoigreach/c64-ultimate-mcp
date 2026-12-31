# Assembly checkpoints and symbols

## Offline lookup

Build the example from the repository root.

```sh
mkdir -p build
ca65 -g examples/checkpoint_demo.s -o build/demo.o
ld65 -t none -S 0x07ff build/demo.o -o build/demo.prg --dbgfile build/demo.dbg -Ln build/demo.lbl
```

Call `asm_symbols` with a local ld65 file and explicit address space.

```json
{"path":"build/demo.dbg","space":"c64","name":"before_load"}
```

Use `address` instead of `name` to find exact labels and all source spans covering an instruction, including macro definitions and call sites. Repeated labels retain separate scopes. Files from `-Ln` include names and addresses only. Source text is never opened, so a missing source file does not prevent line lookup. Use one address space per file. For 24-bit PAK labels, choose `reu`. Hex addresses have no prefix. The file limit is 8 MiB and the result limit is 1,024 matches.

Keep the returned SHA-256 with the build. Supply it as `sha256` to reject a changed symbol file. This pins a file, not a running program. Keep unique four-byte build tags in your instrumented binaries and use the same tag in your debug session. A tag reused in two builds cannot distinguish them.

Save the resulting LDS1 object as JSON. In the [inspector](../inspector/index.html), choose **DMA trace → Open symbols JSON**. Load a C64 map and an REU map independently. Trace replay matches the C64 buffer and optional checkpoint, and the REU cursor, transfer start and mismatch. Clear maps before switching builds. Addresses alone do not establish which code produced a transfer.

## Cooperative debugging

Stock hardware cannot halt at an arbitrary instruction through this protocol. Only code compiled with [checkpoints.inc](../examples/checkpoints.inc) stops. The macro preserves A, X, Y and flags. Call `bp_init` once, provide four unique bytes at `bp_build`, and place `checkpoint` between complete transactions with KERNAL interrupts running. Do not place it inside DMA, an IRQ, or a critical section. The program waits but other devices and IRQs keep running.

1. Save your work and back up $C400–$C40F. Reserve that RAM exclusively until all requests finish. Use one client. Set `C64_DEBUG=1` on the MCP. Loading a PRG replaces the BASIC program and may reset Turbo. Record the speed first.
2. Start the example. Call `debug_checkpoint` with `{"action":"status","build":"CA650001"}`. Resolve the returned C64 address with the matching debug file.
3. Resume the observed stop using `{"action":"resume","build":"CA650001","sequence":1,"confirm":true}`. Check status again. At the second stop use `{"action":"detach","build":"CA650001","sequence":2,"confirm":true}`. Use the actual sequence every time.
4. Detach skips remaining stops. After eight low-byte jiffy wraps (roughly half a minute with normal IRQs), an unattended pause also detaches. A program with a stopped jiffy clock cannot time out. Sequence exhaustion detaches instead of reusing tokens. If a reply is lost, inspect status before any retry. The mailbox remains reserved after return. Wait for BASIC, restore scratch RAM and the previous speed, verify both and disable the opt-in.

An unconfirmed resume or detach blocks further device mutations in this MCP process. Use `debug_checkpoint` with `action: "status"` and the same build to inspect the stop. A pending action remains blocked while the same stop is paused. A matching detach (including a timeout), running state after resume, or advancement after resume lets the host clear the block. `reu_detect` also checks outstanding actions without replaying them. Verify the actual returned state before continuing. Keep the mailbox reserved until recovery.

If the action byte never reached the helper, keep KERNAL IRQs running. Wait for automatic detach after eight low-byte jiffy wraps, then check status with the same build. This also covers a cancellation just before delivery. A transport error alone cannot establish non-delivery. Never clear the interlock based on elapsed host time alone.

If status reports `pending: "staging"`, the sequence write was interrupted before the action byte. Wait for automatic detach and confirm the same build and stop using status. The MCP retains the interlock from the very first staging write.
