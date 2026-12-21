# Tiny_SoC bare-metal firmware build (hqbuddy -soc build mcu / -soc fw consume fw.bin).
# hqbuddy overrides CC/OBJCOPY with the resolved RISC-V GCC tools and a local PATH.
CC ?= riscv-none-elf-gcc
OBJCOPY ?= riscv-none-elf-objcopy

CFLAGS := -march=rv32i -mabi=ilp32 -nostdlib -nostartfiles -O2 -Wall -fno-builtin
LDFLAGS := -T link.ld

.PHONY: all clean
all: build/fw.elf build/fw.bin

build/fw.elf: main.c link.ld Makefile
	"$(CC)" $(CFLAGS) $(LDFLAGS) -o $@ main.c

build/fw.bin: build/fw.elf
	"$(OBJCOPY)" -O binary $< $@

clean:
	$(RM) build/fw.elf build/fw.bin
