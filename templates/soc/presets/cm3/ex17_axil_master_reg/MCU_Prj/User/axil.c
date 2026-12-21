#include "CM3DS_MPS2.h"
#include <stdio.h>
#include <string.h>


#define BASE_ADDR	CM3DS_MPS2_TARGEXP0_BASE // Base address = channel base address


// Software delay
int delay_ms_soft(int ms)
{
	int i,j;
	for(i=0;i<ms;i++)
	{
		for(j=0;j<3000;j++);
	}
	
	return 0;
}

// Read the AXIL Slave register on the FPGA side
uint32_t read_axil_reg(uint32_t addr)
{
	unsigned int *data;
	data = (unsigned int *)(BASE_ADDR + addr);
	return *data;
}

// Write the AXIL Slave register on the FPGA side
void write_axil_reg(uint32_t addr, uint32_t data)
{
	*(uint32_t *)(BASE_ADDR + addr) = data;
}


// AXIL read/write test
void AXIL_readWrite_test()
{
	uint32_t data;
	uint32_t i;
	//write
	printf("AXIL write:\r\n");
	for(i = 0;i <4;i++)
	{
		write_axil_reg(i*4,0xa0b0c0d0+i+1);
		printf("reg_addr %x: data = %x\r\n",i*4,0xa0b0c0d0+i+1);
	}
	//read
	printf("AXIL read:\r\n");
	for(i = 0;i <4;i++)
	{
		data = read_axil_reg(i*4);
		printf("reg_addr %x: data = %x\r\n",i*4,data);
	}
}
	
	
	
	