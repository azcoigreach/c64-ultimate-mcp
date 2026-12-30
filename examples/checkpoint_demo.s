; ca65 -g examples/checkpoint_demo.s -o demo.o
; ld65 -t none -S 0x07ff demo.o -o demo.prg --dbgfile demo.dbg -Ln demo.lbl
.word $0801
.word endline
.word 10
.byte $9e, "2061", 0
endline: .word 0
    jmp main
bp_build: .byte $ca,$65,$00,$01
.include "checkpoints.inc"
main:
    jsr bp_init
before_load:
    checkpoint
after_load:
    checkpoint
    rts
