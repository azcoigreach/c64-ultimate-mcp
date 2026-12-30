; Synthetic PAK demonstration. Destructive only in REU $00F800-$0127FF.
; The fixture builder embeds the three chunks in a new PRG.
.word $0801
.word endline
.word 10
.byte $9e, "2061", 0
endline: .word 0
    jmp entry
bp_build: .byte $53,$36,$34,$01
.include "checkpoints.inc"
entry:
    cld
.ifdef DEBUG
    jsr bp_init
.endif
    lda #0
    sta $c410
.macro transfer index, destination
.ifdef DEBUG
    checkpoint
.endif
    lda #<(payload + index * 4096)
    sta $df02
    lda #>(payload + index * 4096)
    sta $df03
    lda #<destination
    sta $df04
    lda #>destination
    sta $df05
    lda #^destination
    sta $df06
    lda #0
    sta $df07
    sta $df09
    sta $df0a
    lda #16
    sta $df08
    lda $df00
    lda #$90
    sta $df01
    lda $df00
    and #$60
    cmp #$40
    beq :+
    lda #$ff
    sta $c410
    rts
:
    inc $c410
.endmacro
chunk0:
    transfer 0, $00f800
chunk1:
    transfer 1, $010800
chunk2:
    transfer 2, $011800
    rts
payload:
    .incbin "episode.pak"
    .assert * - payload = 12288, error, "expected three 4 KiB chunks"
