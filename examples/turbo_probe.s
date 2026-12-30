; Dedicated read-only REU benchmark. Reserve $c500-$c6ff. Q to quit.
.setcpu "6502"
box = $c500
buf = $c600
flag = box+13
start_lo = box+26
start_hi = box+27
.ifdef SIM
speed = box+32
.else
speed = $d031
.endif
.word $0801
.word endline
.word 10
.byte $9e, "2061", 0
endline: .word 0
    cld
    lda #0
    ldx #31
:
    sta box,x
    dex
    bpl :-
    ldx #0
:
    lda msg,x
    beq publish
    jsr $ffd2
    inx
    bne :-
publish:
    ldx #3
:
    lda magic,x
    sta box,x
    dex
    bpl :-
idle:
    lda $a2
    sta box+4
    lda box+5
    bne measure
    jsr $ffe4
    cmp #$51
    bne idle
    lda #0
    sta box
    rts
measure:
    sei
    lda speed
    sta box+15
    lda #0
    sta flag
    lda box+7
    and #$70
    bne error
    lda box+7
    sta speed
    lda speed
    sta box+14
    cmp box+7
    bne error
    jsr run
    jmp restore
error:
    lda #1
    sta flag
restore:
    lda box+15
    sta speed
    lda speed
    sta box+16
    lda box+6
    sta box+12
    lda #0
    sta box+5
    cli
    jmp idle

; Read the running KERNAL CIA1 timer A, without writing its latch or
; reading the interrupt register. Wait for headroom before each section.
begin:
    lda $dc0e
    and #$29
    cmp #1
    bne timer_error
    ldx #0
    ldy #0
wait_window:
    lda $dc05
    cmp #40
    bcs started
    dex
    bne wait_window
    dey
    bne wait_window
timer_error:
    lda #2
    sta flag
    sec
    rts
started:
    sta start_hi
    lda $dc04
    sta start_lo
    lda $dc05
    cmp start_hi
    bne wait_window
    clc
    rts

; X is the offset to a little-endian elapsed tick count.
finish:
    lda $dc05
    sta box+28
    lda $dc04
    sta box+29
    lda $dc05
    cmp box+28
    bne finish
    sec
    lda start_lo
    sbc box+29
    sta box,x
    lda start_hi
    sbc box+28
    sta box+1,x
    bcc timer_error
    ora box,x
    beq timer_error
    clc
    rts

run:
    jsr begin
    bcc :+
    rts
:
    ldx #30
    jsr finish
    bcc :+
    rts
:
    jsr begin
    bcs done
    ldx #0
cpu_loop:
    .repeat 8
    nop
    .endrepeat
    dex
    bne cpu_loop
    .assert >cpu_loop = >*, lderror, "CPU loop crosses page"
    ldx #17
    jsr finish
    bcs done
    jsr setup
    jsr begin
    bcs done
    lda #$91
    sta $df01
    ldx #19
    jsr finish
    bcs done
    lda $df00
    and #$60
    cmp #$40
    bne dma_error
    jsr setup
    jsr begin
    bcs done
    lda #$93
    sta $df01
    ldx #21
    jsr finish
    bcs done
    lda $df00
    and #$60
    cmp #$40
    bne compare_error
    jsr begin
    bcs done
    lda #0
    ldx #0
consume:
    eor buf,x
    inx
    cpx box+11
    bne consume
    sta box+25
    ldx #23
    jmp finish
dma_error:
    lda #4
    bne failed
compare_error:
    lda #8
failed:
    sta flag
done:
    rts
setup:
    lda #0
    sta $df09
    sta $df0a
    sta $df02
    lda #>buf
    sta $df03
    ldx #2
:
    lda box+8,x
    sta $df04,x
    dex
    bpl :-
    lda box+11
    sta $df07
    cmp #1
    lda #0
    bcs :+
    lda #1
:
    sta $df08
    lda $df00
    rts
magic: .byte "TB01"
msg: .byte 13, "TB01 READY   Q TO QUIT", 13, 0
