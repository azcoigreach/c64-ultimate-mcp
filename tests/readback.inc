; VICE test host for the unmodified interactive PRG. Cross $00FFFF with
; a two-byte write, then provoke a mismatch to distinguish FETCH from an
; echo of the staging buffer. Restore the synthetic image before exit.
readback:
    lda $c005
    bne rejected
    lda $c006
    cmp $c007
    bne rejected
    tax
    beq begin_write
    ; GETIN must see interrupts enabled after the helper handles each request.
    php
    pla
    and #4
    bne rejected
    lda $c102
    cmp #$5a
    bne rejected
    cpx #2
    beq check_mismatch
    lda $c00c
    bne rejected
    cpx #1
    beq provoke
    cpx #3
    beq fetch_restored
    cpx #4
    beq check_restored
rejected:
    jmp fail

begin_write:
    lda #$5a
    sta $c102
    lda #$ff
    sta $c008
    sta $c009
    lda #0
    sta $c00a
    lda #2
    sta $c00b
    lda #$12
    sta $c100
    lda #$34
    sta $c101
    lda #2                  ; STASH, COMPARE, FETCH
    jmp publish_request

provoke:
    lda #0
    sta $c100
    sta $c101
    lda #3                  ; COMPARE against deliberately incorrect bytes
    jmp publish_request

check_mismatch:
    lda $c00c
    cmp #1
    bne rejected
    lda $c100
    cmp #$12
    bne rejected
    lda $c101
    cmp #$34
    bne rejected
    lda #$cd                ; Original bytes seeded by test_vice.py
    sta $c100
    lda #$ef
    sta $c101
    lda #2                  ; Restore with a verified STASH
    jmp publish_request

fetch_restored:
    lda #0                  ; Poison the buffer before the independent FETCH
    sta $c100
    sta $c101
    lda #1
publish_request:
    inc $c006
    sta $c005
    lda #0
    rts

check_restored:
    jmp verify_restored
restore_rejected:
    jmp fail
verify_restored:
.ifdef TRACE
    ; The first and third REU2 requests each issue STASH, COMPARE, FETCH.
    ; Sequence 9 overwrites slot 0. Verify every retained command.
    ldx #7
    ldy #112
trace_commands:
    lda $c312,y
    cmp expected_commands,x
    bne restore_rejected
    tya
    sec
    sbc #16
    tay
    dex
    bpl trace_commands
    lda $c304
    ora $c306
    bne restore_rejected
    lda $c305
    cmp #9
    bne restore_rejected
    cmp $c310
    bne restore_rejected
    lda $c312
    cmp #$91
    bne restore_rejected
    lda $c313
    cmp #$c1
    bne restore_rejected
    lda $c314
    and $c315
    cmp #$ff
    bne restore_rejected
    lda $c317
    cmp #2
    bne restore_rejected
    lda $c342
    cmp #$93
    bne restore_rejected
    lda $c348
    cmp #1
    bne restore_rejected
.endif
    lda $c100
    cmp #$cd
    bne restore_rejected
    lda $c101
    cmp #$ef
    bne restore_rejected
    lda #$51
    rts
.ifdef TRACE
; Physical slot order after wrap is 9, 2, 3, 4, 5, 6, 7, 8.
expected_commands: .byte $91,$93,$91,$93,$91,$90,$93,$91
.endif
