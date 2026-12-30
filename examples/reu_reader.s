; Dedicated C64U REU inspector. BASIC SYS 2061. No STASH or SWAP command.
; Assemble as documented in docs/reu.md. Requires default I/O mapping.
; This PRG owns the machine until Q or reset. Do not run alongside other DMA.
.setcpu "6502"
box   = $c000
pulse = box+4
state = box+5
req   = box+6
done  = box+7
addr  = box+8
buf   = $c100

header:
.word $0801
.word endline
.word 10
.byte $9e, "2061", 0
endline: .word 0
.assert * - header = 14, error, "Bad SYS header"
start:
    lda #0
    ldx #10
clear:
    sta box,x
    dex
    bpl clear
    ldx #0
print:
    lda message,x
    beq publish
    jsr $ffd2
    inx
    bne print
publish:
    ldx #3
copy:
    lda magic,x
    sta box,x
    dex
    bpl copy
loop:
    lda $a2             ; low KERNAL jiffy byte, updated by normal IRQ
    sta pulse
    lda state
    cmp #1
    beq fetch
    jsr $ffe4           ; GETIN
    cmp #$51            ; Q
    bne loop
    lda #0
    sta box
    rts
fetch:
    sei
    lda #0
    sta $df09           ; disable REU interrupts
    sta $df0a           ; increment both addresses
    sta $df02
    sta $df07
    lda #>buf
    sta $df03
    lda #1              ; $0100 bytes
    sta $df08
    ldx #2
setaddr:
    lda addr,x
    sta $df04,x
    dex
    bpl setaddr
    lda $df00           ; discard previous status
    lda #$91            ; execute FETCH immediately
    sta $df01
    lda $df00
    and #$60            ; end of block, no verify error
    cmp #$40
    bne failed
    lda req
    sta done
    lda #0
    beq complete
failed:
    lda #2
complete:
    sta state           ; publish completion last
    cli
    jmp loop
magic: .byte "REU1"
message: .byte 13, "REU READER   Q TO QUIT", 13, 0
