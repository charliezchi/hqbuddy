#include "STAR_rcc.h"
#include "STAR_gpio.h"
#include "STAR.h"
#include "STAR_i2c.h"
#include "BL24C08.h"
#include <stdio.h>

/*STAR I2C OWN_ADDR*/
#define I2C_OWN_ADDR 	0x000B

/*EEPROM I2C device address*/
#define EEPROM_DEV_ADDR 0xA0

/*I2C clock frequency (Hz)*/
#define I2C_CLK_FREQ	160000 //160K 


static uint8_t Tx_Buffer[256];				  
static uint8_t Rx_Buffer[256];

/*I2C-related GPIO pin configuration*/
void I2C_Pin_Init(void)
{
	/*Multiplex the corresponding GPIO pins for I2C*/
	GPIO_Mode_Set(STAR_GPIO0,GPIO_Pin_15,GPIO_Mode_AF);
	GPIO_AF_Config( STAR_GPIO0, GPIO_AF_I2C0SCL, ENABLE); //GPIO[15]
	
	GPIO_Mode_Set(STAR_GPIO0,GPIO_Pin_16,GPIO_Mode_AF);
	GPIO_AF_Config( STAR_GPIO0, GPIO_AF_I2C0SDA, ENABLE); //GPIO[16]
}

/*I2C initialization*/
void EEPROM_I2C_Init(void)
{
	I2C_DeInit(STAR_I2C);
	/*I2C configuration: I2C master mode*/
	I2C_Init(STAR_I2C,I2C_CLK_FREQ,I2C_Ack_Enable, I2C_Mode_Master, I2C_OWN_ADDR);
}

/*
 *
 * Write up to n bytes consecutively to EEPROM
 * slave_addr: Device address of the EEPROM to write data to
 * word_addr: Start memory address for the write
 * Buffer: Buffer of data to write
 * Num: Number of bytes to write
 *
 */
void I2C_ByteWrite_nBytes (uint8_t slave_addr,uint16_t word_addr,uint8_t* Buffer,uint8_t Num)
{	
	uint16_t addr_wtite = 0x0000;	
	EEPROM_I2C_Init();

	// 1. Configure device address
	addr_wtite = 0x0000 | slave_addr;
	I2C_SlaveAddr_Config( STAR_I2C, addr_wtite);
	
	// 2. Enable transmission
	I2C_TxEnable( STAR_I2C, ENABLE);
	
	// 3. Send start signal; the configured device address is sent automatically
	I2C_GenerateSTART( STAR_I2C,ENABLE);
	
	// 4. Wait for the slave to respond
	while(I2C_CheckACKIsFail(STAR_I2C));						
	
	// 5. Write the low 8 bits of the register address
	I2C_WriteByte(STAR_I2C, word_addr>>8);
	while(I2C_CheckACKIsFail(STAR_I2C));
	// 6. Write the high 8 bits of the register address
	I2C_WriteByte(STAR_I2C, word_addr & 0xff);
	while(I2C_CheckACKIsFail(STAR_I2C));						
	
	// 7. Write data
	while(Num)
	{
		I2C_WaitTxFIFOIsNotFull(STAR_I2C);	//Wait for a free slot in the TX FIFO
		I2C_WriteByte(STAR_I2C, *Buffer);		//Write data to the TX FIFO
		while(I2C_CheckACKIsFail(STAR_I2C));	//Wait for the ACK for the written data
		Buffer ++;									
		Num--;
	}
	
	// 8. Data write complete; send stop signal
	while((STAR_I2C->STATUS1 & (1ul << 17))==0);	//Ensure data has been sent after the device address
	while((STAR_I2C->STATUS1 & (1ul << 4))==0);   //wait until tx fifo is empty
	I2C_GenerateSTOP( STAR_I2C,ENABLE );
	
	// 9. Disable transmission
	I2C_WaitBusIdle(STAR_I2C);
	I2C_TxEnable( STAR_I2C, DISABLE);
}

/*
 *
 * Read from EEPROM at an arbitrary address
 * slave_addr: Device address of the EEPROM to read data from
 * word_addr: Start memory address for the read
 * Buffer: Buffer to store the read data
 * rx_data_num: Number of bytes to read
 *
*/
void I2C_EEPROM_RandomRead(uint8_t slave_addr,uint16_t word_addr,uint8_t* Buffer,uint16_t rx_data_num)
{		
	uint16_t addr_read  = 0x8000;	//Read/write operation is selected by bit[15] of SLV_ADDR: 0 = write, 1 = read
	uint16_t addr_wtite = 0x0000;
	EEPROM_I2C_Init();
	
	// 1. Configure device address
	addr_wtite = 0x0000 | slave_addr;
	I2C_SlaveAddr_Config( STAR_I2C, addr_wtite);
	
	// 2. Enable transmission
	I2C_TxEnable( STAR_I2C, ENABLE);
	
	// 3. Send start signal; the configured device address is sent automatically
	I2C_GenerateSTART( STAR_I2C,ENABLE);
	
	// 4. Wait for the slave to respond
	while(I2C_CheckACKIsFail(STAR_I2C));						
	
	// 5. Write the low 8 bits of the register address
	I2C_WriteByte(STAR_I2C, word_addr>>8);
	while(I2C_CheckACKIsFail(STAR_I2C));
	// 6. Write the high 8 bits of the register address
	I2C_WriteByte(STAR_I2C, word_addr & 0xff);
	while(I2C_CheckACKIsFail(STAR_I2C));		
	
	// 7. Disable transmission
	while((STAR_I2C->STATUS1 & (1ul << 17))==0);	//Ensure data has been sent after the device address
	while((STAR_I2C->STATUS1 & (1ul << 4))==0);   //wait until tx fifo is empty
	I2C_GenerateSTOP( STAR_I2C,ENABLE );
	I2C_WaitBusIdle(STAR_I2C);
	I2C_TxEnable( STAR_I2C, DISABLE);
	
	// 8. Enable automatic receive ACK (soft reset performed)	
	I2C_Init(STAR_I2C,I2C_CLK_FREQ,I2C_Ack_Enable, I2C_Mode_Master, I2C_OWN_ADDR);
	
	// 9. Configure the read device address
	addr_read |= slave_addr;
	I2C_SlaveAddr_Config( STAR_I2C, addr_read);
	
	// 10. Enable reception
	I2C_RxEnable( STAR_I2C,ENABLE );
	
	// 11. Send start signal; the configured read device address is sent automatically
	I2C_GenerateSTART( STAR_I2C,ENABLE);
	// 6. Wait for the slave to respond
	while(I2C_CheckACKIsFail(STAR_I2C));
	// 12. Read the received data
	while(rx_data_num)
	{
		if(rx_data_num == 1)
		{
			// Disable automatic ACK when receiving the last byte (do not ACK the last byte)
			STAR_I2C->CONTROL |= I2C_Ack_Set_Mask;
		}
		I2C_WaitReceiveReady(STAR_I2C);		//Wait for the RX FIFO to become non-empty
		*Buffer =  I2C_ReceiveByte(STAR_I2C);	//Read the received data
		Buffer++;
		rx_data_num--; 
	}
	
	// 13. Reception complete; send stop signal
	I2C_GenerateSTOP( STAR_I2C,ENABLE );
	
	// 14. Disable reception
	I2C_WaitBusIdle(STAR_I2C);
	I2C_RxEnable( STAR_I2C,DISABLE );
}

void EEPROM_ReadWrite_test(void)
{
	int j=0;
	int err_flag = 0;
	uint16_t data_num=1;
	uint16_t rw_addr=0;
	
	I2C_Pin_Init();
	
	while(data_num != 65)//PageSize of the EEPROM on the board is 64 bytes
	{
		err_flag = 0;
		/*Write the specified number of bytes starting at EEPROM address 0*/
		printf("I2C write data to EEPROM...\r\n");
		for(j=0;j<data_num;j++)
		{	
			Tx_Buffer[j] = data_num + j;
			printf("0x%x ", Tx_Buffer[j]);	
		}
		printf("\r\n");
		
		I2C_ByteWrite_nBytes(EEPROM_DEV_ADDR,0x00,Tx_Buffer,data_num);
		
		
		delay_ms(100);	
		
		/*Read the specified number of bytes consecutively from EEPROM address 0 to verify the written data*/
		printf("I2C read data from EEPROM...\r\n");
		memset(Rx_Buffer,0x0,sizeof(Rx_Buffer));
		I2C_EEPROM_RandomRead(EEPROM_DEV_ADDR,0x00,Rx_Buffer,data_num);

		for(j=0;j<data_num;j++)
		{		
			printf("0x%x ", Rx_Buffer[j]);	
		}
		printf("\r\n");
	
		for(j=0;j<data_num;j++)
		{	
			if(Tx_Buffer[j] !=  Rx_Buffer[j])
			{
				err_flag = 1;
				printf("j = %d,tx = 0x%x and rx = 0x%x \r\n", j, Tx_Buffer[j],Rx_Buffer[j]);
			}
		}
		
		if(err_flag == 0)
			printf("test %d OK!\r\n",data_num);
		else
			printf("test %d ERROR!\r\n",data_num);
		
		data_num++;
	}
	
}
