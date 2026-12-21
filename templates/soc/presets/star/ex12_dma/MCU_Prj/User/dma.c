#include "STAR_rcc.h"
#include "STAR_gpio.h"
#include "STAR.h"	
#include "STAR_dma.h"	
#include "dma.h"	
#include "STAR_spi.h"
#include <stdio.h>	

uint8_t testDataBuf[32];
uint8_t testDataBuf2[32];

SPI_TypeDef* SPIx = STAR_SPI0;

static void Delay_ms(unsigned int ms)
{
	unsigned int m, n;
	for (m = 0; m <= ms; m++)
	{
		for(n= 0; n <= 3000; n++);
	}
}

/*Wait for SPI transmission to complete*/
static void SPI_WaitSendFinish(SPI_TypeDef* spix)
{
	while(SPI_StatusFlag_Get(spix,SPI_STATUS_TX_BSY)); 
}

void DMA_interrupt_init(void)
{
	/*Enable DMA terminal count interrupt as the DMA transmit-complete interrupt*/
	NVIC_ClearPendingIRQ(DMACINTTC_IRQn);
	NVIC_EnableIRQ(DMACINTTC_IRQn);
	
	/*Enable DMA interrupts (including DMA count interrupt and DMA error interrupt)*/
	//NVIC_ClearPendingIRQ(DMACINTR_IRQn);
	//NVIC_EnableIRQ(DMACINTR_IRQn);
}

/*SPI pin initialization*/
void SPI_PinInit(SPI_TypeDef* spix)
{
	if(spix ==STAR_SPI0)
	{
		GPIO_AF_Config( STAR_GPIO0, GPIO_AF_SPI0_CLK_OUT, ENABLE); //GPIO[7]  CLK_OUT   P9
		GPIO_AF_Config( STAR_GPIO0, GPIO_AF_SPI0_SEL, 	  ENABLE); //GPIO[8]	CS_n      P10
		GPIO_AF_Config( STAR_GPIO0, GPIO_AF_SPI0_DATA0,   ENABLE); //GPIO[9]	MOSI	    R11
		GPIO_AF_Config( STAR_GPIO0, GPIO_AF_SPI0_DATA1,   ENABLE); //GPIO[10]	MISO      M12
		GPIO_AF_Config( STAR_GPIO0, GPIO_AF_SPI0_DATA2,   ENABLE); //GPIO[17] WPn       K11
		GPIO_AF_Config( STAR_GPIO0, GPIO_AF_SPI0_DATA3,   ENABLE); //GPIO[18]	HOLDn     R12
	}
	else	//SPI1
	{
		GPIO_AF_Config( STAR_GPIO0, GPIO_AF_SPI1_CLK_OUT, ENABLE); //GPIO[11]  CLK_OUT   P9
		GPIO_AF_Config( STAR_GPIO0, GPIO_AF_SPI1_SEL, 	  ENABLE); //GPIO[12]	CS_n      P10
		GPIO_AF_Config( STAR_GPIO0, GPIO_AF_SPI1_DATA0,   ENABLE); //GPIO[13]	MOSI	    R11
		GPIO_AF_Config( STAR_GPIO0, GPIO_AF_SPI1_DATA1,   ENABLE); //GPIO[14]	MISO      M12
		GPIO_AF_Config( STAR_GPIO0, GPIO_AF_SPI1_DATA2,   ENABLE); //GPIO[19] WPn       K11
		GPIO_AF_Config( STAR_GPIO0, GPIO_AF_SPI1_DATA3,   ENABLE); //GPIO[20]	HOLDn     R12
	}
}

/*DMA memory-to-memory test*/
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
	DMA_InitStr.DMA_Transfertype = MtoM_DMA;						//DMA transfer type: memory to memory
	DMA_InitStr.DMA_DestinationPeripheral = DMA_Peripheral_Unused;
	DMA_InitStr.DMA_SourcePeripheral = DMA_Peripheral_Unused;
	DMA_InitStr.DMA_TCInterruptEnable = DMA_TC_INT_Enable;			//Enable DMA transfer-complete interrupt
	

	DMA_Init(STAR_DMA,DMA_Channel_0,&DMA_InitStr);
	
	DMA_TransferSize_Config(STAR_DMA,DMA_Channel_0,sendNum);
	
	DMA_Interrupt_Config(STAR_DMA,DMA_Channel_0,DMA_INT_TC,ENABLE);
	
	DMA_Channel_Enable(STAR_DMA,DMA_Channel_0,ENABLE);
	
	printf("Destination_Data: ");
	
	/*Read the received data*/
	for(i=0;i<sendNum;i++)
	{
		printf ("0x%x ", testDataBuf2[i]);
		
	}
	printf("\r\n");
	
	DMA_Channel_Enable(STAR_DMA,DMA_Channel_0,DISABLE);
}

/*SPI initialization and test data transmission*/
static void SPI_Init_And_Send(void)
{		
	uint8_t i;
	uint8_t dat=0xa1;
	uint8_t sendNum = 23;
	
	SPI_InitTypeDef  SPI_InitStructure; 
	uint8_t data1,data2,data3,data4;
	
	SPI_PinInit(SPIx);
	
	SPI_DeInit(SPIx);
	
	/*SPI initialization configuration*/
	SPI_InitStructure.SPI_ClkPreDiv = SPI_CLK_12Prescale;				//Clock prescaler
	SPI_InitStructure.SPI_SCR = 0;										//Clock rate factor
	SPI_InitStructure.SPI_Mode = SPI_Mode_Master;						//Master/slave mode
	SPI_InitStructure.SPI_DataSize = SPI_Data_Size_8bit;				//Data bit count
	SPI_InitStructure.SPI_LoopBackMode = SPI_LoopBackMode_Enable;		//Loopback mode
	SPI_InitStructure.SPI_ClkPolarityPhase = SPI_CLK_PL_Low_PH_1Edge;	//Operating mode
	SPI_InitStructure.SPI_TxRxTransmitMode = SPI_TxRxTransmit_Simultaneous;	//TX/RX mode
	SPI_InitStructure.SPI_DataWidth = SPI_DataWidth_Standard;			//Data width
	SPI_Init(SPIx,&SPI_InitStructure);
	
	/*Enable SPI receive DMA*/
	SPI_DMA_Cmd(SPIx,SPI_DMA_RX_ENABLE,ENABLE);
	
	/*SPI data transmission*/
	printf("SPI send data:");
	
	SPI_SendData(SPIx, dat);	//Write the first data word to the SPI TX FIFO, then start SPI transmission
	SPI_Cmd(SPIx, ENABLE);
	printf("0x%x ",dat);
	
	for(i=1;i<sendNum;i++)
	{
		SPI_SendData(SPIx, dat+i);
		printf("0x%x ",dat+i);
	}
	printf("\r\n");
	SPI_WaitSendFinish(SPIx);
	
	//SPI_DMA_Cmd(SPIx,SPI_DMA_RX_ENABLE,Disable);
}


/*
DMA peripheral-to-memory test
The SPI0 receiver receives data via DMA and stores it in memory
SPI0 operates in loopback mode; transmitted data is received at the receiver
*/
void DMA_SPI_Test_PtoM(void)
{
	int i; 
	uint8_t sendNum =23; 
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
	DMA_InitStr.DMA_Transfertype = PtoM_DMA;					//DMA transfer type: peripheral to memory
	DMA_InitStr.DMA_DestinationPeripheral = DMA_Peripheral_Unused; 
	DMA_InitStr.DMA_SourcePeripheral = DMA_Peripheral_SPI0RX;
	DMA_InitStr.DMA_TCInterruptEnable = DMA_TC_INT_Enable;		//Enable DMA transfer-complete interrupt
	
	DMA_Init(STAR_DMA,DMA_Channel_0,&DMA_InitStr);
	DMA_TransferSize_Config(STAR_DMA,DMA_Channel_0,sendNum);
	DMA_Interrupt_Config(STAR_DMA,DMA_Channel_0,DMA_INT_TC,ENABLE);
	DMA_Channel_Enable(STAR_DMA,DMA_Channel_0,ENABLE);
	
	printf("Start DMA transfer...\r\n");
	
	/*SPI initialization and data transmission*/
	SPI_Init_And_Send();
	
	printf("Destination_Data: ");
	/*Read the data sent by SPI*/
	for(i=0;i<sendNum;i++)
	{
		printf ("0x%x ", testDataBuf[i]);
	}
	printf("\r\n");
	
	DMA_Channel_Enable(STAR_DMA,DMA_Channel_0,DISABLE);
}



/*DMA memory-to-peripheral configuration*/
static void DMA_MemoryToPeripheral(uint8_t num)
{
	int i; 
	uint8_t  w_data = 0xB1;
	
	DMA_InitTypedef DMA_InitStr;
	
	memset((char*)&testDataBuf,0x0,sizeof(testDataBuf));		//Source Buffer
	
	printf("Source_Data: ");
	for(i=0;i<num;i++)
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
	DMA_InitStr.DMA_Transfertype = MtoP_DMA;						//DMA transfer type: memory to peripheral
	DMA_InitStr.DMA_DestinationPeripheral = DMA_Peripheral_SPI0TX;
	DMA_InitStr.DMA_SourcePeripheral = DMA_Peripheral_Unused;
	DMA_InitStr.DMA_TCInterruptEnable = DMA_TC_INT_Enable;			//Enable DMA transfer-complete interrupt
	
	DMA_Init(STAR_DMA,DMA_Channel_0,&DMA_InitStr);
	
	DMA_TransferSize_Config(STAR_DMA,DMA_Channel_0,num);
	
	DMA_Interrupt_Config(STAR_DMA,DMA_Channel_0,DMA_INT_TC,ENABLE);
	
	DMA_Channel_Enable(STAR_DMA,DMA_Channel_0,ENABLE);

}

/*
DMA memory-to-peripheral test
The SPI transmitter sends data via DMA; the data to send is in the memory area
SPI operates in loopback mode; transmitted data is received at the receiver
*/
void DMA_SPI_Test_MtoP(void)
{
	uint8_t rx_data_spi[10];
	int i,sendNum=8,recvNum=0;
	SPI_InitTypeDef  SPI_Initstructure; 
	
	printf("---------------DMA Memory-To-Peripheral Test---------------\r\n");
	
	printf("Start DMA transfer...\r\n");
	
	/*SPI pin configuration*/
	SPI_PinInit(SPIx);	
	
	SPI_DeInit(SPIx);
	
	SPI_Initstructure.SPI_ClkPreDiv = SPI_CLK_2Prescale;
	SPI_Initstructure.SPI_SCR	= 0;						//Clock rate factor
	SPI_Initstructure.SPI_DataSize = SPI_Data_Size_8bit;
	SPI_Initstructure.SPI_ClkPolarityPhase = SPI_CLK_PL_Low_PH_1Edge;
	SPI_Initstructure.SPI_Mode = SPI_Mode_Master;
	SPI_Initstructure.SPI_LoopBackMode = SPI_LoopBackMode_Enable;     		//TX/RX loopback mode
	SPI_Initstructure.SPI_DataWidth = SPI_DataWidth_Standard;   																														 
	SPI_Initstructure.SPI_TxRxTransmitMode = SPI_TxRxTransmit_Simultaneous;	//Synchronous TX/RX
	
	SPI_Init(SPIx,&SPI_Initstructure);
	
	/*Enable SPI transmit DMA*/
	SPI_DMA_Cmd(SPIx,SPI_DMA_TX_ENABLE,ENABLE);
	SPI_Cmd( SPIx, ENABLE);
	
	/*DMA configuration*/
	DMA_MemoryToPeripheral(sendNum);
	
	printf("SPI Recv Data:");
	for(i=0;i<sendNum;i++)
	{
		rx_data_spi[i] = SPI_ReceiveData(SPIx);
		printf ("0x%x ", rx_data_spi[i]);
	}
	printf("\r\n");
	
	DMA_Channel_Enable(STAR_DMA,DMA_Channel_0,DISABLE);
	
}


void DMA_test(void)
{
	DMA_interrupt_init(); //DMA interrupt configuration
	DMA_Test_MtoM();
	DMA_SPI_Test_PtoM();
	DMA_SPI_Test_MtoP();
}

/*DMA count interrupt service routine*/
void DMACINTTC_Handler(void)
{
	ITStatus state;
	
	state=DMA_Get_TCInterruptStatus(STAR_DMA,DMA_Channel_0);
	if(state==SET) //channel0
	{
		DMA_Interrupt_Clear(STAR_DMA,DMA_Channel_0,DMA_INT_TC);
	}
	
	state=DMA_Get_TCInterruptStatus(STAR_DMA,DMA_Channel_1);
	if(state==SET)  //channel1
	{
		DMA_Interrupt_Clear(STAR_DMA,DMA_Channel_1,DMA_INT_TC);
	}
	
	printf("DMA transfer complete!\r\n");
}

/*DMA interrupt service routine (including DMA error interrupt and DMA count interrupt)*/
void DMACINTR_Handler(void)
{
	ITStatus state;
	
	printf("DMACINTR\n");
	state=DMA_Get_InterruptStatus(STAR_DMA,DMA_Channel_0);
	if(state==SET) //channel0
	{
		printf("channel-0 DMACINTR.\n");
		/*Check whether this is the DMA count interrupt---DMA transmit-complete interrupt*/
		if(DMA_Get_TCInterruptStatus(STAR_DMA,DMA_Channel_0)==SET) //channel0
		{
			printf("channel-0 DMACINTTC,DMA transfer complete!\n");
			DMA_Interrupt_Clear(STAR_DMA,DMA_Channel_0,DMA_INT_TC);
		}
		/*Check whether this is a DMA error interrupt*/
		if(DMA_Get_ErrInterruptStatus(STAR_DMA,DMA_Channel_0)==SET)
		{
			printf("channel-0 DMACINTERR,DMA error interrupt!\n");
			DMA_Interrupt_Clear(STAR_DMA,DMA_Channel_0,DMA_INT_INTERR);
		}
	}
	
	//channel1
	state=DMA_Get_InterruptStatus(STAR_DMA,DMA_Channel_1);
	if(state==SET) 
	{
		printf("channel-1 DMACINTR.\n");
		/*Check whether this is the DMA count interrupt---DMA transmit-complete interrupt*/
		if(DMA_Get_TCInterruptStatus(STAR_DMA,DMA_Channel_1)==SET) 
		{
			printf("channel-1 DMACINTTC,DMA transfer complete!\n");
			DMA_Interrupt_Clear(STAR_DMA,DMA_Channel_1,DMA_INT_TC);
		}
		/*Check whether this is a DMA error interrupt*/
		if(DMA_Get_ErrInterruptStatus(STAR_DMA,DMA_Channel_1)==SET)
		{
			printf("channel-1 DMACINTERR,DMA error interrupt!\n");
			DMA_Interrupt_Clear(STAR_DMA,DMA_Channel_1,DMA_INT_INTERR);
		}
	}
	
}