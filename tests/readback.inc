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
    lda $c100
    cmp #$cd
    bne rejected
    lda $c101
    cmp #$ef
    bne rejected
    lda #$51
    rts
