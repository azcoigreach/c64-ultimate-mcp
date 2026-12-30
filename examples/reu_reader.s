; Dedicated C64U mailbox. BASIC SYS 2061, normal I/O mapping, no other REU users.
; Build without SELFTEST for interactive use. See docs/reu.md before running.
.setcpu "6502"
box    = $c000
pulse  = box+4
state  = box+5
req    = box+6
done   = box+7
addr   = box+8
count  = box+11          ; 0 encodes 256, never a zero-length DMA
result = box+12          ; 0 pass, 1 mismatch, 2 error, 3 restore failed
buf    = $c100
backup = $c200

header:
.word $0801
.word endline
.word 10
.byte $9e, "2061", 0
endline: .word 0
.assert * - header = 14, error, "Bad SYS header"
start:
    cld
.ifdef TRACE
    jsr trace_init
.endif
    lda #0
    ldx #12
clear:
    sta box,x
    dex
    bpl clear
.ifdef SELFTEST
    jmp diagnostic
.endif
    ldx #0
print:
    lda message,x
    beq publish
    jsr $ffd2
    inx
    bne print
publish:
    ldx #3
copy:
    lda magic,x
    sta box,x
    dex
    bpl copy
loop:
    lda $a2
    sta pulse
    lda state
    bne handle
    jsr $ffe4
    cmp #$51                ; Q
    bne loop
    lda #0
    sta box
    rts
handle:
    sei
    lda req
    cmp done
    beq invalid
    jsr dispatch
    jmp finish
invalid:
    lda #2
finish:
    sta result
    lda req
    sta done
    lda #0
    sta state              ; completion published last
    cli
    jmp loop

; Caller has disabled IRQs. One transaction, including any restoration, runs
; to completion without waiting for another host command.
dispatch:
    lda state
    cmp #1
    beq fetch
    cmp #2
    beq write
    cmp #3
    beq compare
    cmp #4
    beq selfcheck
    lda #2
    rts
selfcheck:
    ldy #>backup
    lda #$91
    jsr dma
    bne return
    jsr write
    pha
    ldy #>backup
    lda #$90
    jsr dma
    bne restore_error
    ldy #>backup
    lda #$93
    jsr dma
    bne restore_error
    pla
    rts
restore_error:
    pla
    lda #3
    rts
write:
    ldy #>buf
    lda #$90
    jsr dma
    bne return
    jmp compare             ; REU2 STASH always runs COMPARE and FETCH
compare:
    ldy #>buf
    lda #$93
    jsr dma
    pha                    ; retain hardware comparison independently of FETCH
    jsr fetch
    bne read_error
    pla
return:
    rts
read_error:
    pla
    lda #2
    rts
fetch:
    ldy #>buf
    lda #$91
; A = immediate REU command, Y = C64 page. Reset every DMA field each time,
; since a failed COMPARE can leave a partially advanced transfer.
.ifdef TRACE
    jmp dma
.include "dma_trace.inc"
dma_raw:
.else
dma:
.endif
    pha
    lda #0
    sta $df09
    sta $df0a
    sta $df02
    sty $df03
    ldx #2
setaddr:
    lda addr,x
    sta $df04,x
    dex
    bpl setaddr
    lda count
    sta $df07
    cmp #1
    lda #0
    bcs :+
    lda #1
:
    sta $df08
    lda $df00
    pla
    sta $df01
    lda $df00
    and #$60
    cmp #$40
    beq success
    and #$20
    beq error
    lda #1
    rts
error:
    lda #2
    rts
success:
    lda #0
    rts

magic: .byte "REU2"
message: .byte 13, "REU2 READY   Q TO QUIT", 13, 0
.ifdef SELFTEST
.include "reu_diagnostic.inc"
.endif
