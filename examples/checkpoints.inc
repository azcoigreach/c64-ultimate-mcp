; Cooperative BP01 stops. Reserve $C400-$C40F through session cleanup.
; Define bp_build as four unique bytes in display order. KERNAL IRQs must run.
bp = $c400
.macro checkpoint
    .local site
site:
    php
    pha
    txa
    pha
    tya
    pha
    lda #<site
    ldx #>site
    jsr bp_wait
    pla
    tay
    pla
    tax
    pla
    plp
.endmacro

bp_init:
    lda #0
    ldx #15
:
    sta bp,x
    dex
    bpl :-
    ldx #3
:
    lda bp_build,x
    sta bp+4,x
    lda bp_magic,x
    sta bp,x
    dex
    bpl :-
    rts
bp_magic: .byte "BP01"
bp_wait:
    ldy bp+8
    bne bp_exit
    sta bp+11
    stx bp+12
    inc bp+9
    bne :+
    inc bp+10
    beq bp_detach
:
    lda #0
    sta bp+15
    lda #1
    sta bp+8
    ldx #8                  ; about 34 seconds at 60 jiffies per second
    ldy $a2
bp_poll:
    lda bp+15
    beq bp_tick
    lda bp+13
    cmp bp+9
    bne bp_tick
    lda bp+14
    cmp bp+10
    bne bp_tick
    lda bp+15
    cmp #2
    beq bp_detach
    cmp #1
    bne bp_tick
    lda #0
    sta bp+8
bp_exit:
    rts
bp_tick:
    cpy $a2
    beq bp_poll
    ldy $a2
    cpy #0
    bne bp_poll
    dex
    bne bp_poll
bp_detach:
    lda #2
    sta bp+8
    rts
