; DMT1, an optional single-producer recorder for immediate page DMA.
; Call trace_init once. Wrap dma_raw with dma below. Caller masks IRQs,
; clears decimal mode, keeps addr (3 bytes) and count stable and does not
; use this page for transfers. No NMI or concurrent DMA writers.
trace = $c300
slot  = trace+16

trace_init:
    lda #0
    tax
:
    sta trace,x
    inx
    bne :-
    ldx #3
:
    lda trace_magic,x
    sta trace,x
    dex
    bpl :-
    rts
trace_magic: .byte "DMT1"

; A is $90, $91 or $93. Y is the C64 page. dma_raw returns 0/1/2 in A.
; Drop oldest after 8 events. Stop logging after 65535 rather than wrap IDs.
dma:
    pha
    lda trace+5
    and trace+6
    cmp #$ff
    bne :+
    lda #1
    sta trace+7
    pla
    jmp dma_raw
:
    lda #1
    sta trace+4               ; busy until the entire event is committed
    lda trace+5
    and #7
    asl
    asl
    asl
    asl
    tax
    inc trace+5
    bne :+
    inc trace+6
:
    lda trace+5
    sta slot,x
    lda trace+6
    sta slot+1,x
    tya
    sta slot+3,x
    lda addr
    sta slot+4,x
    lda addr+1
    sta slot+5,x
    lda addr+2
    sta slot+6,x
    lda count
    sta slot+7,x
    lda $a0
    sta slot+9,x
    lda $a1
    sta slot+10,x
    lda $a2
    sta slot+11,x
    pla
    sta slot+2,x
    stx trace+8
    jsr dma_raw
    ldx trace+8
    sta slot+8,x
    ldx #0
    stx trace+4
    cmp #0                    ; restore Z for the caller's BNE
    rts
