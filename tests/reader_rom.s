; Original, minimal VICE test ROM. No Commodore ROMs needed.
; Copy the actual reader PRG into RAM and use a GETIN stub to act as the host.
.org $e000
reset:
    sei
    cld
    ldx #$ff
    txs
    ; Set the latch before the direction register to keep ROM mapped.
    lda #$37
    sta $01
    lda #$2f
    sta $00
    lda #$7f
    sta $dc0d
    sta $dd0d
    lda #0
    sta $d01a
    sta $a2
    lda #$5a
    sta $c0ff
    sta $c200
    ldx #0
load:
    lda reader,x
    sta $0801,x
    lda reader+$100,x
    sta $0901,x
    lda reader+$200,x
    sta $0a01,x
    lda reader+$300,x
    sta $0b01,x
    inx
    bne load
    lda #7
    sta $c01f
    jsr $080d
.ifdef SELFTEST
    lda $c01e
    cmp #$a5
    bne fail
    lda $c011
    cmp #7
    bne fail
    ldx #7
verify:
    lda $c020,x
    cmp expected,x
    bne fail
    dex
    bpl verify
.endif
    lda $c000
    bne fail
    lda #0
    sta $d7ff
fail:
    lda #$ff
    sta $d7ff
    jmp fail
.ifdef ALIAS
expected: .byte 0,0,0,5,$ff,$ff,$ff,$ff
.else
expected: .byte 0,0,0,0,15,0,0,0
.endif
getin:
    inc $a2
    lda $c000
    cmp #'R'
    bne fail
.ifdef READBACK
    jmp readback
.endif
    lda $c005
    ora $c00c
    bne fail
    lda $c0ff
    cmp #$5a
    bne fail
    cmp $c200
    bne fail
    lda $c007
    beq first
    cmp #1
    beq second
    cmp #2
    bne fail
    lda $c100
    cmp #$39
    bne fail
    lda $c1ff
    cmp #$ae
    bne fail
    lda #$51
    rts
first:
    ; Fetch $00FF80 through $01007F
    lda #$80
    sta $c008
    lda #$ff
    sta $c009
    lda #0
    sta $c00a
    jmp send
second:
    lda $c100
    cmp #$ab
    bne fail
    lda $c17f
    cmp #$cd
    bne fail
    lda $c180
    cmp #$ef
    bne fail
    lda $c1ff
    cmp #$12
    bne fail
    ; Fetch $FFFF00 through $FFFFFF
    lda #0
    sta $c008
    lda #$ff
    sta $c009
    sta $c00a
send:
    inc $c006
    lda #1
    sta $c005
    lda #0
    rts
.ifdef READBACK
.include "readback.inc"
.endif
reader:
    .incbin "reader.prg", 2
    .res $ffd2-*, $ea
    rts                    ; CHROUT
    .res $ffe4-*, $ea
    jmp getin
    .res $fffa-*, $ea
    .word fail, reset, fail
