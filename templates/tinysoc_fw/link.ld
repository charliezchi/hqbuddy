ENTRY(_start)
SECTIONS
{
    . = 0xF0000000;   /* OnChipRAM base = reset vector; _start must be placed first */
    .text   : { KEEP(*(.text.init)) *(.text*) *(.rodata*) }
    .data   : { *(.data*) }
    .bss    : { *(.bss*) *(COMMON) }
}
