; Standalone, explicit SELFTEST build only. Requires an enabled 16 MiB REU.
; Test the same dispatch code as the mailbox without any network dependency.
; Status table: saved speed, restored speed, pass offset, errors, guard bytes.
saved = $c010
after = $c011
pass  = $c012
fault = $c013
guard = $c014
table = $c020
.ifdef SIM
speed = $c01f             ; VICE does not implement the C64U clock register
.else
speed = $d031
.endif

diagnostic:
    php
    sei
    lda speed
    sta saved
    ldx #7
    lda #$ff
init:
    sta table,x
    dex
    bpl init
    lda #0
    sta pass
    lda saved
    cmp #$ff
    beq restore_clock
    and #$80
run:
    sta speed
    lda speed
    ldx pass
    sta table,x
    and #$0f
    cpx #0
    bne turbo
    cmp #0
    bne restore_clock
    beq boundaries
turbo:
    cmp #15
    bne restore_clock
boundaries:
    lda #0
    sta addr+2
    lda #$ff
    sta addr+1
    lda #$f0
    sta addr
    jsr boundary
    ldx pass
    sta table+1,x
    cmp #0
    bne restore_clock
    lda #$ff
    sta addr+2
    lda #$e0
    sta addr
    jsr boundary
    ldx pass
    sta table+2,x
    cmp #0
    bne restore_clock
    jsr aliases
    ldx pass
    sta table+3,x
    cmp #0
    bne restore_clock
    cpx #0
    bne restore_clock
    lda #4
    sta pass
    lda saved
    and #$80
    ora #15
    jmp run
restore_clock:
    lda saved
    sta speed
    lda speed
    sta after
    lda #$a5
    sta $c01e
    plp
    rts

; Save the bytes immediately before and after the test interval. At the upper
; limit only the preceding byte exists. Also check a C64 buffer sentinel.
boundary:
    lda #1
    sta count
    dec addr
    jsr fetch
    beq :+
    rts
:
    lda buf
    sta guard
    inc addr
    lda addr+2
    bne pattern
    lda #$10
    sta addr
    inc addr+2
    lda #0
    sta addr+1
    jsr fetch
    beq :+
    rts
:
    lda buf
    sta guard+1
    dec addr+2
    dec addr+1
    lda #$f0
    sta addr
pattern:
    lda #$5a
    sta buf+32
    ldx #31
fill:
    txa
    eor #$a5
    sta buf,x
    dex
    bpl fill
    lda #32
    sta count
    lda #4
    sta state
    jsr dispatch          ; back up, STASH, COMPARE, FETCH, restore, COMPARE
    bne leave
    ldx #31
verify:
    txa
    eor #$a5
    cmp buf,x
    bne bad_guard
    dex
    bpl verify
    jsr fetch
    bne leave
    ldx #31
original:
    lda backup,x
    cmp buf,x
    bne bad_guard
    dex
    bpl original
    inc buf+7             ; deliberately fail COMPARE, REU stays untouched
    jsr compare
    cmp #1
    bne bad_guard
    lda buf+32
    cmp #$5a
    bne bad_guard
    lda #1
    sta count
    dec addr
    jsr fetch
    bne leave
    lda buf
    cmp guard
    bne bad_guard
    lda addr+2
    bne good_guard
    lda #$10
    sta addr
    inc addr+2
    lda #0
    sta addr+1
    jsr fetch
    bne leave
    lda buf
    cmp guard+1
    bne bad_guard
good_guard:
    lda #0
leave:
    rts
bad_guard:
    lda #4
    rts

; Save all 256 originals before the first write. Check distinct markers
; simultaneously, then restore all banks even when one transfer fails.
aliases:
    lda #1
    sta count
    lda #$ff
    sta addr
    lda #$7f
    sta addr+1
    lda #0
    sta addr+2
    sta fault
save_bank:
    jsr fetch
    bne leave
    ldx addr+2
    lda buf
    sta backup,x
    inc addr+2
    bne save_bank
mark_bank:
    lda addr+2
    eor #$a5
    sta buf
    jsr stash_byte
    beq :+
    sta fault
:
    inc addr+2
    bne mark_bank
check_bank:
    jsr fetch
    bne alias_error
    lda addr+2
    eor #$a5
    cmp buf
    beq :+
alias_error:
    lda #5
    sta fault
:
    inc addr+2
    bne check_bank
restore_bank:
    ldx addr+2
    lda backup,x
    sta buf
    jsr stash_byte
    beq :+
    lda #3
    sta fault
:
    inc addr+2
    bne restore_bank
check_restore:
    jsr fetch
    bne lost
    ldx addr+2
    lda backup,x
    cmp buf
    beq :+
lost:
    lda #3
    sta fault
:
    inc addr+2
    bne check_restore
    lda fault
    rts
stash_byte:
    ldy #>buf
    lda #$90
    jmp dma
