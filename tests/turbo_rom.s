; Original VICE host for TB01. SIM replaces only the speed register.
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
    lda #0
    sta $d01a
    sta $dc04
    lda #64
    sta $dc05
    lda #$11
    sta $dc0e
    lda #$8f
    sta $c520
    ldx #0
:
    lda reader,x
    sta $0801,x
    lda reader+$100,x
    sta $0901,x
    inx
    bne :-
    jsr $080d
    lda #0
    sta $d7ff
fail:
    lda #$ff
    sta $d7ff
    jmp fail
getin:
    lda $c50c
    bne completed
    lda #$ff
    sta $c508
    sta $c509
    lda #$80
    sta $c507
    lda #1
    sta $c506
    sta $c505
    lda #0
    rts
completed:
    lda $c50d
    bne fail
    lda $c50e
    cmp #$80
    bne fail
    lda $c510
    cmp #$8f
    bne fail
    cmp $c520
    bne fail
    lda $c512
    cmp #20
    bcc fail
    lda $c600
    cmp #$cd
    bne fail
    lda $c601
    cmp #$ef
    bne fail
    lda #$51
    rts
reader:
    .incbin "reader.prg", 2
    .assert * - reader <= 512, error, "probe too large"
    .res $ffd2-*, $ea
    rts
    .res $ffe4-*, $ea
    jmp getin
    .res $fffa-*, $ea
    .word fail, reset, fail
