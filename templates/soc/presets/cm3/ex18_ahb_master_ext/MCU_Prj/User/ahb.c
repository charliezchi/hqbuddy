#include "CM3DS_MPS2.h"
#include <stdio.h>
#include <string.h>

#define CH0_M00_BASE_ADDR	CM3DS_MPS2_TARGEXP0_BASE + 0*0x02000000		// Base address: channel base address + increment for the interface index (32MB)
#define CH0_M01_BASE_ADDR	CM3DS_MPS2_TARGEXP0_BASE + 1*0x02000000		// Base address: channel base address + increment for the interface index (32MB)


#define WR_ADDR_OFFSET 	0x04 			// Write address register offset
#define WR_DATA_OFFSET 	0x08		 	// Write data register offset
#define RD_ADDR_OFFSET	0x0C			// Read address register offset
#define RD_DATA_OFFSET	0x10 			// Read data register offset
#define FPGA_AHB_SLAVE_ID_OFFSET 0xFFC // FPGA AHB SLAVE ID offset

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

// Read the AHB Slave ID on the FPGA side
static int ahbslave_id_check(void)
{
	unsigned int *data;
	data = (unsigned int *)(CH0_M00_BASE_ADDR + 0xFFC);
	if (*data != 0xB1)
	{
		printf("data: 0x%x;\r\n", *data);
		return 1;
	} 
	else
	{
		printf("data: 0x%x;\r\n", *data);
		return 0;
	}
}

// Read operation via AHB
uint32_t ahbslave_read(uint32_t address)
{
	uint32_t *data;
	data = (unsigned int *)address;
	return *data;
}

// Write operation via AHB
void ahbslave_write(uint32_t *address, uint32_t data)
{
	*address = data; 
}

void AHB_readWrite_test(void)
{
	int id_ok = 0;
	int i = 0;
	uint32_t rData = 0;
	uint32_t rwNum= 512;
	
	// Read the AHB Slave ID
	printf("read ahb slave0...\r\n");
	id_ok = ahbslave_id_check();
	if (id_ok == 0)
	{
		printf("ahb slave ID ok.\r\n");
	}
	else
	{
		printf("ahb slave ID error.\r\n");		
	}
	delay_ms_soft(1000);
	
	// Write data to FPGA RAM
	for (i = 0; i < rwNum; i++)
	{
		ahbslave_write((uint32_t *)(CH0_M00_BASE_ADDR + WR_ADDR_OFFSET), i);
		ahbslave_write((uint32_t *)(CH0_M00_BASE_ADDR + WR_DATA_OFFSET), i);
		printf("Write:wAddress:%d, wData: %x\r\n", i, i);
	}
	delay_ms_soft(10);
	
	//ch0_m01
	// Write data to FPGA RAM
	for (i = 0; i < rwNum; i++)
	{
		ahbslave_write((uint32_t *)(CH0_M01_BASE_ADDR + WR_ADDR_OFFSET), 0xa000+i);
		ahbslave_write((uint32_t *)(CH0_M01_BASE_ADDR + WR_DATA_OFFSET), 0xa000+i);
		printf("M01_Write:wAddress:%d, wData: %x\r\n", i, 0xa000+i);
	}
	delay_ms_soft(10);
	
	// Read back the written data from FPGA RAM
	for (i = 0; i < rwNum; i++)
	{
		ahbslave_write((uint32_t *)(CH0_M00_BASE_ADDR + RD_ADDR_OFFSET), i);
		rData = ahbslave_read(CH0_M00_BASE_ADDR + RD_DATA_OFFSET);
		printf("Read:rAddress:%d, rData: %x\r\n", i, rData);
	}
	
	//ch0_m01
	// Read back the written data from FPGA RAM
	for (i = 0; i < rwNum; i++)
	{
		ahbslave_write((uint32_t *)(CH0_M01_BASE_ADDR + RD_ADDR_OFFSET), i);
		rData = ahbslave_read(CH0_M01_BASE_ADDR + RD_DATA_OFFSET);
		printf("M01_Read:rAddress:%d, rData: %x\r\n", i, rData);
	}
}
