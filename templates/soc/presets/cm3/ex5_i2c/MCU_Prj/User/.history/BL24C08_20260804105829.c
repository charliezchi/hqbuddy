#include "CM3DS_rcc.h"
#include "CM3DS_gpio.h"
#include "CM3DS_MPS2.h"
#include "CM3DS_i2c.h"
#include "BL24C08.h"
#include "uart.h"
#include "CM3DS_uart.h"	
#include "CM3_retarget.h"
#include <stdio.h>
#define I2CT_FLAG_TIMEOUT         ((uint32_t)0x100)
static __IO uint32_t  I2CTimeout = I2CT_FLAG_TIMEOUT;   



/*
** Write n consecutive bytes to the EEPROM
** slave_addr: EEPROM device address to write to
** addr: start memory address for the write
** Buffer: data buffer to write
** Num: number of bytes to write
*/
void I2C_ByteWrite_nBytes (uint8_t slave_addr,uint8_t addr,uint8_t* Buffer,uint8_t Num)
{	
	uint16_t addr_wtite = 0x0000;	
	EEPROM_I2C_init();
	
	// 1. Configure the device address
	addr_wtite = 0x0000 | slave_addr;
	I2C_SlaveAddr_Config( CM3DS_MPS2_I2C, addr_wtite);
	
	// 2. Enable transmission
	I2C_TxEnable( CM3DS_MPS2_I2C, ENABLE);
	
	// 3. Send START; the configured device address is sent automatically
	I2C_GenerateSTART( CM3DS_MPS2_I2C,ENABLE);
	
	// 4. Wait for the slave ACK
	while(I2C_CheckACKIsFail(CM3DS_MPS2_I2C));						
	
	// 5. Write the register address
	I2C_WriteByte(CM3DS_MPS2_I2C, addr);
	
	// 6. Wait for the slave ACK
	while(I2C_CheckACKIsFail(CM3DS_MPS2_I2C));						
	
	// 7. Write data
	while(Num)
	{
		I2C_WaitTxFIFOIsNotFull(CM3DS_MPS2_I2C);	// Wait for space in the TX FIFO
		I2C_WriteByte(CM3DS_MPS2_I2C, *Buffer);		// Write data to the TX FIFO
		while(I2C_CheckACKIsFail(CM3DS_MPS2_I2C));	// Wait for the data ACK
		Buffer ++;									
		Num--;
	}
	
	// 8. Data write complete; send STOP
	while((CM3DS_MPS2_I2C->STATUS1 & (1ul << 17))==0);	// Ensure data is sent after the device address
	while((CM3DS_MPS2_I2C->STATUS1 & (1ul << 4))==0);	//wait until tx fifo is empty
	I2C_GenerateSTOP( CM3DS_MPS2_I2C,ENABLE );
	
	// 9. Disable transmission
	I2C_WaitBusIdle(CM3DS_MPS2_I2C);
	I2C_TxEnable( CM3DS_MPS2_I2C, DISABLE);
}

/*
** Read data from an arbitrary EEPROM address
** slave_addr: EEPROM device address to read from
** word_addr: start memory address for the read
** rx_data_num: number of bytes to read
** Buffer: buffer to store the read data
*/
void I2C_EEPROM_RandomRead(uint8_t slave_addr,uint8_t word_addr,uint8_t* Buffer,uint8_t rx_data_num)
{		
	uint16_t addr_read  = 0x8000;	// Read/write is selected by bit[15] of SLV_ADDR: 0 = write, 1 = read
	uint16_t addr_wtite = 0x0000;
	EEPROM_I2C_init();
	
	
	// 1. Configure the device address
	addr_wtite = 0x0000 | slave_addr;
	I2C_SlaveAddr_Config( CM3DS_MPS2_I2C, addr_wtite);
	
	// 2. Enable transmission
	I2C_TxEnable( CM3DS_MPS2_I2C, ENABLE);
	
	// 3. Send START; the configured device address is sent automatically
	I2C_GenerateSTART( CM3DS_MPS2_I2C,ENABLE);
	
	// 4. Wait for the slave ACK
	while(I2C_CheckACKIsFail(CM3DS_MPS2_I2C));						
	
	// 5. Write the register address
	I2C_WriteByte(CM3DS_MPS2_I2C, word_addr);
	
	// 6. Wait for the slave ACK
	while(I2C_CheckACKIsFail(CM3DS_MPS2_I2C));	
	
	// 7. Disable transmission
	while((CM3DS_MPS2_I2C->STATUS1 & (1ul << 17))==0);	// Ensure data is sent after the device address
	while((CM3DS_MPS2_I2C->STATUS1 & (1ul << 4))==0);
	I2C_GenerateSTOP( CM3DS_MPS2_I2C,ENABLE );
	I2C_WaitBusIdle(CM3DS_MPS2_I2C);
	I2C_TxEnable( CM3DS_MPS2_I2C, DISABLE);
	
	// 8. Enable receive auto-ACK (a soft reset is performed)	
	I2C_Init(CM3DS_MPS2_I2C,I2C_CLK_FREQ,I2C_Ack_Enable, I2C_Mode_Master, CM3_I2C_OWN_ADDR);
	
	// 9. Configure the device address for reading
	addr_read |= slave_addr;
	I2C_SlaveAddr_Config( CM3DS_MPS2_I2C, addr_read);
	
	// 10. Enable reception
	I2C_RxEnable( CM3DS_MPS2_I2C,ENABLE );
	
	// 11. Send START; the read device address is sent automatically
	I2C_GenerateSTART( CM3DS_MPS2_I2C,ENABLE);

	// 12. Read the received data
	while(rx_data_num)
	{
		if(rx_data_num == 1)
		{
			// Disable auto-ACK when receiving the last byte (do not ACK the last byte)
			CM3DS_MPS2_I2C->CONTROL |= CM3DS_MPS2_I2C_NACK_ENA_Msk;
		}
		I2C_WaitReceiveReady(CM3DS_MPS2_I2C);		// Wait for the RX FIFO to become non-empty
		*Buffer =  I2C_ReceiveByte(CM3DS_MPS2_I2C);	// Read the received data
		Buffer++;
		rx_data_num--; 
	}
	
	// 13. Reception complete; send STOP
	I2C_GenerateSTOP( CM3DS_MPS2_I2C,ENABLE );
	
	// 14. Disable reception
	I2C_WaitBusIdle(CM3DS_MPS2_I2C);
	I2C_RxEnable( CM3DS_MPS2_I2C,DISABLE );
}
