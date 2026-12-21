#include "CM3DS_rcc.h"
#include "CM3DS_gpio.h"
#include "CM3DS_uart.h"	
#include "CM3DS_MPS2.h"	
#include "CM3DS_dma.h"	
#include "CM3DS_rcc.h"	
#include "dma_test.h"	
#include "uart.h"		
#include "CM3DS_function.h"
#include "CM3DS_spi.h"
#include <stdio.h>	
#include <string.h>

uint8_t testDataBuf[32];
uint8_t testDataBuf2[32];

static void SPI_WaitSendFinish(SPI_TypeDef* spix)
{
	while(SPI_StatusFlag_Get(spix,SPI_STATUS_TX_BSY)); 
}


void DMA_interrupt_init(void)
{
	/* Enable DMA terminal count interrupt for transfer-complete notification */
	NVIC_ClearPendingIRQ(DMACINTTC);
	NVIC_EnableIRQ(DMACINTTC);
	
	/* Enable DMA interrupts (terminal count and error interrupts) */
	//NVIC_ClearPendingIRQ(DMACINTR);
	//NVIC_EnableIRQ(DMACINTR);
}

static void Delay_ms(unsigned int ms)
{
	unsigned int m, n;
	for (m = 0; m <= ms; m++)
	{
		for(n= 0; n <= 3000; n++);
	}
}

/* SPI pin configuration */
static void SPI_PinInit(void)
{
	GPIO_AF_Config( CM3DS_MPS2_GPIO0, GPIO_AF_SPI0_CLK, ENABLE); //GPIO[7]  CLK_OUT   
	GPIO_AF_Config( CM3DS_MPS2_GPIO0, GPIO_AF_SPI0_SEL, ENABLE); //GPIO[8]	CS_n      
	GPIO_AF_Config( CM3DS_MPS2_GPIO0, GPIO_AF_SPI0_DATA0,   ENABLE); //GPIO[9]	MOSI	    
	GPIO_AF_Config( CM3DS_MPS2_GPIO0, GPIO_AF_SPI0_DATA1,   ENABLE); //GPIO[10]	MISO      
	GPIO_AF_Config( CM3DS_MPS2_GPIO0, GPIO_AF_SPI0_DATA2,   ENABLE); //GPIO[17] WPn       
	GPIO_AF_Config( CM3DS_MPS2_GPIO0, GPIO_AF_SPI0_DATA3,   ENABLE); //GPIO[18]	HOLDn     
}

/* DMA memory-to-memory test */
void DMA_Test_MtoM(void)
{
	int i; 
	uint8_t w_data=0x22; 
	uint8_t sendNum =10;
	DMA_InitTypedef DMA_InitStr;
	
	memset((char*)&testDataBuf,0x0,sizeof(testDataBuf));		//Source Buffer
	memset((char*)&testDataBuf2,0x0,sizeof(testDataBuf2));		//Destination  Buffer
	
	printf("---------------DMA Memory-To-Memory Test---------------\r\n");
	printf("Source_Data:");
	for(i=0;i<sendNum;i++)   
	{
		testDataBuf[i]= w_data+i;
		printf("0x%x ",testDataBuf[i]);
	}
	printf("\r\n");
	printf("Start DMA transfer...\r\n");
	
	DMA_InitStr.DMA_Source_Addr = (uint32_t)&testDataBuf;
	DMA_InitStr.DMA_Destination_Addr = (uint32_t)&testDataBuf2;
	DMA_InitStr.DMA_SourceAddr_Inc = DMA_Addr_Inc_Enable;
	DMA_InitStr.DMA_DestinationAddr_Inc = DMA_Addr_Inc_Enable;
	DMA_InitStr.DMA_SourceDataWidth = DMA_DataWidth_Byte;
	DMA_InitStr.DMA_DestinationDataWidth = DMA_DataWidth_Byte;
	DMA_InitStr.DMA_SourceBurstSize = DMA_BurstSize_1;
	DMA_InitStr.DMA_DestinationBurstSize = DMA_BurstSize_1;
	DMA_InitStr.DMA_Transfertype = MtoM_DMA;						// DMA transfer type: memory to memory
	DMA_InitStr.DMA_DestinationPeripheral = DMA_Peripheral_Unused;
	DMA_InitStr.DMA_SourcePeripheral = DMA_Peripheral_Unused;
	DMA_InitStr.DMA_TCInterruptEnable = DMA_TC_INT_Enable;			// Enable DMA transfer-complete interrupt
	

	DMA_Init(CM3DS_MPS2_DMA,DMA_Channel_0,&DMA_InitStr);
	
	DMA_TransferSize_Config(CM3DS_MPS2_DMA,DMA_Channel_0,sendNum);
	
	DMA_Interrupt_Config(CM3DS_MPS2_DMA,DMA_Channel_0,DMA_INT_TC,ENABLE);
	
	DMA_Channel_Enable(CM3DS_MPS2_DMA,DMA_Channel_0,ENABLE);
	
	printf("Destination_Data: ");
	
	/* Read the received data */
	for(i=0;i<sendNum;i++)
	{
		printf ("0x%x ", testDataBuf2[i]);
		
	}
	printf("\r\n");
	
	DMA_Channel_Enable(CM3DS_MPS2_DMA,DMA_Channel_0,DISABLE);
}

/* Initialize SPI and send test data */
void SPI_Init_And_Send(void)
{		
	uint8_t i,sendNum=8;
	uint8_t dat=0xa1;
	
	SPI_InitTypeDef  SPI_Initstructure; 
	
	/* SPI pin configuration */
	SPI_PinInit();
	SPI_DeInit(CM3DS_MPS2_SPI0);

	SPI_Initstructure.SPI_ClkPreDiv = SPI_CLK_12Prescale;
	SPI_Initstructure.SPI_SCR	= 0;	// Clock rate factor
	SPI_Initstructure.SPI_DataSize = SPI_Data_Size_8bit;
	SPI_Initstructure.SPI_ClkPolarityPhase = SPI_CLK_PL_Low_PH_1Edge;
	SPI_Initstructure.SPI_Mode = SPI_Mode_Master;
	SPI_Initstructure.SPI_LoopBackMode = SPI_LoopBackMode_Enable;    			// Enable TX/RX loopback mode
	SPI_Initstructure.SPI_DataWidth = SPI_DataWidth_Standard;   																													 
	SPI_Initstructure.SPI_TxRxTransmitMode = SPI_TxRxTransmit_Simultaneous; 	// Simultaneous TX/RX	
	
	SPI_Init(CM3DS_MPS2_SPI0,&SPI_Initstructure);
	
	/* Enable SPI receive DMA */
	SPI_DMA_Cmd(CM3DS_MPS2_SPI0,SPI_DMA_RX_ENABLE,ENABLE);
	
	/* Send data via SPI */
	printf("SPI send data:");
	
	SPI_SendData(CM3DS_MPS2_SPI0, dat);	// Write the first data word to the SPI TX FIFO, then enable SPI to start transmission
	SPI_Cmd(CM3DS_MPS2_SPI0, ENABLE);
	printf("0x%x ",dat);
	
	for(i=1;i<sendNum;i++)
	{
		printf("0x%x ",dat+i);
		SPI_SendData(CM3DS_MPS2_SPI0, dat+i);
	}
	printf("\r\n");
	
	SPI_WaitSendFinish(CM3DS_MPS2_SPI0);	// Wait for SPI transmission to complete
}

/*
DMA peripheral-to-memory test
SPI0 receives data via DMA and stores it in memory
SPI0 works in loopback mode, so transmitted data is received on the RX side
*/
void DMA_SPI_Test_PtoM(void)
{
	int i; 
	uint8_t sendNum =8; 
	DMA_InitTypedef DMA_InitStr;
	
	memset((char*)&testDataBuf,0x0,sizeof(testDataBuf));

	printf("---------------DMA Peripheral-To-Memory Test---------------\r\n");
	
	DMA_InitStr.DMA_Source_Addr = 0x4000B008; 	//SPI0 Data Reg Addr
	DMA_InitStr.DMA_Destination_Addr = (uint32_t)&testDataBuf;
	DMA_InitStr.DMA_SourceAddr_Inc = DMA_Addr_Inc_Disable;
	DMA_InitStr.DMA_DestinationAddr_Inc = DMA_Addr_Inc_Enable;
	DMA_InitStr.DMA_SourceDataWidth = DMA_DataWidth_Byte;
	DMA_InitStr.DMA_DestinationDataWidth = DMA_DataWidth_Byte;
	DMA_InitStr.DMA_SourceBurstSize = DMA_BurstSize_1;
	DMA_InitStr.DMA_DestinationBurstSize = DMA_BurstSize_1;
	DMA_InitStr.DMA_Transfertype = PtoM_DMA;					// DMA transfer type: peripheral to memory
	DMA_InitStr.DMA_DestinationPeripheral = DMA_Peripheral_Unused; 
	DMA_InitStr.DMA_SourcePeripheral = DMA_Peripheral_SPI0RX;
	DMA_InitStr.DMA_TCInterruptEnable = DMA_TC_INT_Enable;		// Enable DMA transfer-complete interrupt
	
	DMA_Init(CM3DS_MPS2_DMA,DMA_Channel_0,&DMA_InitStr);
	DMA_TransferSize_Config(CM3DS_MPS2_DMA,DMA_Channel_0,sendNum);
	DMA_Interrupt_Config(CM3DS_MPS2_DMA,DMA_Channel_0,DMA_INT_TC,ENABLE);
	DMA_Channel_Enable(CM3DS_MPS2_DMA,DMA_Channel_0,ENABLE);
	
	
	printf("Start DMA transfer...\r\n");
	/* Initialize SPI and send data */
	SPI_Init_And_Send();
	
	
	printf("Destination_Data: ");
	/* Read the data sent by SPI */
	for(i=0;i<sendNum;i++)
	{
		printf ("0x%x ", testDataBuf[i]);
	}
	printf("\r\n");
	
	DMA_Channel_Enable(CM3DS_MPS2_DMA,DMA_Channel_0,DISABLE);
}

/* DMA memory-to-peripheral setup */
void DMA_MemoryToPeripheral(void)
{
	int i,sendNum=6; 
	uint8_t  w_data = 0xB1;
	
	DMA_InitTypedef DMA_InitStr;
	
	memset((char*)&testDataBuf,0x0,sizeof(testDataBuf));		//Source Buffer
	
	printf("Source_Data: ");
	for(i=0;i<sendNum;i++)
	{
		testDataBuf[i] = w_data+i;
		printf("0x%x ",testDataBuf[i]);
	}	
	printf("\r\n");
	
	DMA_InitStr.DMA_Source_Addr = (uint32_t)&testDataBuf;
	DMA_InitStr.DMA_Destination_Addr = 0x4000B008;					//SPI0 Data Reg Addr
	DMA_InitStr.DMA_SourceAddr_Inc = DMA_Addr_Inc_Enable;
	DMA_InitStr.DMA_DestinationAddr_Inc = DMA_Addr_Inc_Disable;
	DMA_InitStr.DMA_SourceDataWidth = DMA_DataWidth_Byte;
	DMA_InitStr.DMA_DestinationDataWidth = DMA_DataWidth_Byte;
	DMA_InitStr.DMA_SourceBurstSize = DMA_BurstSize_1;
	DMA_InitStr.DMA_DestinationBurstSize = DMA_BurstSize_1;
	DMA_InitStr.DMA_Transfertype = MtoP_DMA;						// DMA transfer type: memory to peripheral
	DMA_InitStr.DMA_DestinationPeripheral = DMA_Peripheral_SPI0TX;
	DMA_InitStr.DMA_SourcePeripheral = DMA_Peripheral_Unused;
	DMA_InitStr.DMA_TCInterruptEnable = DMA_TC_INT_Enable;			// Enable DMA transfer-complete interrupt
	
	DMA_Init(CM3DS_MPS2_DMA,DMA_Channel_0,&DMA_InitStr);
	
	DMA_TransferSize_Config(CM3DS_MPS2_DMA,DMA_Channel_0,sendNum);
	
	DMA_Interrupt_Config(CM3DS_MPS2_DMA,DMA_Channel_0,DMA_INT_TC,ENABLE);
	
	DMA_Channel_Enable(CM3DS_MPS2_DMA,DMA_Channel_0,ENABLE);
}

/*
DMA memory-to-peripheral test
SPI transmits data via DMA; the data to send is in memory
SPI works in loopback mode, so transmitted data is received on the RX side
*/
void DMA_SPI_Test_MtoP(void)
{
	uint8_t rx_data_spi[10];
	int i,sendNum=6;
	SPI_InitTypeDef  SPI_Initstructure; 
	
	printf("---------------DMA Memory-To-Peripheral Test---------------\r\n");
	
	printf("Start DMA transfer...\r\n");
	
	/* SPI pin configuration */
	SPI_PinInit();	
	
	SPI_DeInit(CM3DS_MPS2_SPI0);
	
	SPI_Initstructure.SPI_ClkPreDiv = SPI_CLK_12Prescale;
	SPI_Initstructure.SPI_SCR	= 0;						// Clock rate factor
	SPI_Initstructure.SPI_DataSize = SPI_Data_Size_8bit;
	SPI_Initstructure.SPI_ClkPolarityPhase = SPI_CLK_PL_Low_PH_1Edge;
	SPI_Initstructure.SPI_Mode = SPI_Mode_Master;
	SPI_Initstructure.SPI_LoopBackMode = SPI_LoopBackMode_Enable;     		// TX/RX loopback mode
	SPI_Initstructure.SPI_DataWidth = SPI_DataWidth_Standard;   																														 
	SPI_Initstructure.SPI_TxRxTransmitMode = SPI_TxRxTransmit_Simultaneous;	// Simultaneous TX/RX
	
	SPI_Init(CM3DS_MPS2_SPI0,&SPI_Initstructure);
	
	/* Enable SPI transmit DMA */
	SPI_DMA_Cmd(CM3DS_MPS2_SPI0,SPI_DMA_TX_ENABLE,ENABLE);
	SPI_Cmd( CM3DS_MPS2_SPI0, ENABLE);
	
	//Delay_ms(10);
	
	//printf("Start DMA transfer...\n");
	/* DMA configuration */
	DMA_MemoryToPeripheral();
	
	//SPI_WaitSendFinish(CM3DS_MPS2_SPI0);
	
	//DMA_Channel_Enable(CM3DS_MPS2_DMA,DMA_Channel_0,DISABLE);
	
	printf("SPI Recv Data:");
	for(i=0;i<sendNum;i++)
	{
		rx_data_spi[i] = SPI_ReceiveData(CM3DS_MPS2_SPI0);
		printf ("0x%x ", rx_data_spi[i]);
	}
	printf("\r\n");
	
	DMA_Channel_Enable(CM3DS_MPS2_DMA,DMA_Channel_0,DISABLE);
	
}

void DMA_test(void)
{
	DMA_interrupt_init(); // DMA interrupt configuration
	DMA_Test_MtoM();
	DMA_SPI_Test_PtoM();
	//DMA_SPI_Test_MtoP();
}

/* DMA terminal count interrupt service routine */
void DMACINTTC_Handler(void)
{
	ITStatus state;
	
	state=DMA_Get_TCInterruptStatus(CM3DS_MPS2_DMA,DMA_Channel_0);
	if(state==SET) //channel0
	{
		DMA_Interrupt_Clear(CM3DS_MPS2_DMA,DMA_Channel_0,DMA_INT_TC);
	}
	
	state=DMA_Get_TCInterruptStatus(CM3DS_MPS2_DMA,DMA_Channel_1);
	if(state==SET) //channel1
	{
		DMA_Interrupt_Clear(CM3DS_MPS2_DMA,DMA_Channel_1,DMA_INT_TC);
	}
	
	printf("DMA transfer complete!\r\n");
}

/* DMA interrupt service routine (error and terminal count interrupts) */
void DMACINTR_Handler(void)
{
	ITStatus state;
	
	printf("DMACINTR \n");
	
	//channel0
	state=DMA_Get_InterruptStatus(CM3DS_MPS2_DMA,DMA_Channel_0);
	if(state==SET) 
	{
		printf("channel-0 DMACINTR.\r\n");
		/* Check whether this is the DMA terminal count interrupt (transfer complete) */
		if(DMA_Get_TCInterruptStatus(CM3DS_MPS2_DMA,DMA_Channel_0)==SET) 
		{
			printf("channel-0 DMACINTTC,DMA transfer complete!\r\n");
			DMA_Interrupt_Clear(CM3DS_MPS2_DMA,DMA_Channel_0,DMA_INT_TC);
		}
		/* Check whether this is the DMA error interrupt */
		if(DMA_Get_ErrInterruptStatus(CM3DS_MPS2_DMA,DMA_Channel_0)==SET)
		{
			printf("channel-0 DMACINTERR,DMA error interrupt!\r\n");
			DMA_Interrupt_Clear(CM3DS_MPS2_DMA,DMA_Channel_0,DMA_INT_INTERR);
		}
	}
	
	//channel1
	state=DMA_Get_InterruptStatus(CM3DS_MPS2_DMA,DMA_Channel_1);
	if(state==SET) 
	{
		printf("channel-1 DMACINTR.\r\n");
		/* Check whether this is the DMA terminal count interrupt (transfer complete) */
		if(DMA_Get_TCInterruptStatus(CM3DS_MPS2_DMA,DMA_Channel_1)==SET) 
		{
			printf("channel-1 DMACINTTC,DMA transfer complete!\r\n");
			DMA_Interrupt_Clear(CM3DS_MPS2_DMA,DMA_Channel_1,DMA_INT_TC);
		}
		/* Check whether this is the DMA error interrupt */
		if(DMA_Get_ErrInterruptStatus(CM3DS_MPS2_DMA,DMA_Channel_1)==SET)
		{
			printf("channel-1 DMACINTERR,DMA error interrupt!\r\n");
			DMA_Interrupt_Clear(CM3DS_MPS2_DMA,DMA_Channel_1,DMA_INT_INTERR);
		}
	}
}
