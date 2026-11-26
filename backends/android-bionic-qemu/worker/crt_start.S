.text
.global _start
.type _start, %function
_start:
    mov x0, sp
    mov x1, #0
    adrp x2, main
    add x2, x2, :lo12:main
    adrp x3, _empty_structors
    add x3, x3, :lo12:_empty_structors
    bl __libc_init
1:
    b 1b

.section .rodata
.align 3
_empty_structors:
    .quad 0
    .quad 0
    .quad 0
    .quad 0
