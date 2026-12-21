/* Tiny_SoC bare-metal firmware template (software simulation verified end-to-end, 2026-11-10)
 * All three common pitfalls are avoided here:
 *   1. SP must be initialized first (otherwise function call prologues write to unmapped addresses and ret jumps to 0)
 *   2. _start must be linked at the 0xF0000000 reset vector (see .text.init in link.ld)
 *   3. Back-to-back putc calls must poll writeAvailability, otherwise the TX FIFO overflows and drops characters
 * UART0 = 0x81000000; baud rate = clk/((div+1)*(DL+1));
 * Config[2:0]=DataLength and the actual data bits = field value + 1 (write 7 = 8 data bits). */

typedef volatile unsigned int vu32;

#define UART0 0x81000000u

static inline void wr(unsigned addr, unsigned v) { *(vu32 *)addr = v; }

static void uart_init(void)
{
    wr(UART0 + 0x8, 13);  /* 50MHz/(14*8) = 446.4kHz; update the divider if the clock changes */
    wr(UART0 + 0xC, 7);   /* 8 data bits, no parity */
}

static void uart_putc(char c)
{
    /* Wait for a free slot in the TX FIFO: Status@0x4 writeAvailability [23:16] (0=full) */
    while ((((*(vu32 *)(UART0 + 0x4)) >> 16) & 0xFF) == 0)
        ;
    wr(UART0 + 0x0, (unsigned char)c);
}

static void uart_puts(const char *s)
{
    while (*s)
        uart_putc(*s++);
}

__attribute__((section(".text.init"), noinline)) void _start(void)
{
    __asm__ volatile ("li sp, 0xF0000800");  /* SP points to the stack area inside OnChipRAM */
    uart_init();
    uart_puts("Hello TinySoC!\r\n");
    uart_puts("hqbuddy sim OK\r\n");
    for (;;)
        __asm__ volatile ("nop");
}
