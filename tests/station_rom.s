; Minimal C64 test host. A raster IRQ acts as a remote checkpoint client.
.org $e000
reset:
    sei
    cld
    ldx #$ff
    txs
    lda #$37
    sta $01
    lda #$2f
    sta $00
    lda #$7f
    sta $dc0d
    sta $dd0d
    lda $dc0d
    lda $dd0d
    ldx #0
:
    .repeat 32, page
        lda $a000+page*$100,x
        sta $0801+page*$100,x
    .endrepeat
    .repeat 20, page
        lda tail+page*$100,x
        sta $2801+page*$100,x
    .endrepeat
    inx
    beq :+
    jmp :-
:
    lda #0
    sta $c408
    sta $d012
    lda #$1b
    sta $d011
    lda #1
    sta $d019
    sta $d01a
    cli
    jsr $080d
    sei
    lda $c410
    cmp #3
    bne fail
    lda $c409
    cmp #3
    bne fail
    lda #0
    sta $d7ff
fail:
    lda #$ff
    sta $d7ff
    jmp fail
irq:
    pha
    lda #1
    sta $d019
    lda $c408
    cmp #1
    bne finish
    lda $c40a
    sta $c40e
    lda $c409
    sta $c40d
    lda #1
    sta $c40f
finish:
    pla
    rti
; First 8192 bytes of the PRG (without load address) are in BASIC ROM.
tail:
    .incbin "run.prg", 8194
    .assert * - tail <= 5120, error, "loader too large"
    .res $fffa-*, $ea
    .word fail, reset, irq
