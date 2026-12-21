
#ifndef __STAR_SPI_H
#define __STAR_SPI_H

#ifdef __cplusplus
 extern "C" {
#endif

#include "STAR.h"

typedef struct
{
	uint16_t	SPI_ClkPreDiv;			//SPI clock prescaler; must be an even number from 2 to 254
	uint16_t	SPI_SCR;				//Serial clock rate; factor that determines the SPI clock rate, valid values 0 to 255
	uint16_t	SPI_ClkPolarityPhase;	//SPI clock polarity and phase; refer to the SPI_CLK_PL_PH_Type definition for allowed values
	uint16_t	SPI_DataSize;  			//Data Size Select; refer to the SPI_Data_Size_Type definition for allowed values
	uint16_t  	SPI_TxRxTransmitMode; 	//TXRXSIMULT transmit/receive mode; refer to the SPI_TxRxTransmit_Mode definition for allowed values
	uint16_t	SPI_DataWidth;			//Data width; refer to the SPI_DataWidth_Type definition for allowed values 
	uint16_t	SPI_Mode;				//Master or slave mode; refer to the SPI_Mode_Type definition for allowed values
	uint16_t	SPI_LoopBackMode;		//Loopback mode or normal serial operation; refer to the SPI_LoopBackMode_Type definition for allowed values
		
}SPI_InitTypeDef; 

#define IS_SSP_ALL_PERIPH(PERIPH) (((PERIPH) == STAR_SPI0)||((PERIPH) == STAR_SPI1);	

/////////////////////////SSPCR0//////////////////////////////////
#define SPI_CR0_INIT_MASK		((uint16_t)0x0000)
#define SPI_CR1_INIT_MASK		((uint16_t)0x0000)
 
/** @defgroup SPI_Data_Size_Type 
  * @{
  */
#define SPI_Data_Size_4bit			((uint16_t)0x0003)
#define SPI_Data_Size_5bit			((uint16_t)0x0004)
#define SPI_Data_Size_6bit			((uint16_t)0x0005)
#define SPI_Data_Size_7bit			((uint16_t)0x0006)
#define SPI_Data_Size_8bit			((uint16_t)0x0007)
#define SPI_Data_Size_9bit 			((uint16_t)0x0008)
#define SPI_Data_Size_10bit			((uint16_t)0x0009)
#define SPI_Data_Size_11bit			((uint16_t)0x000a)
#define SPI_Data_Size_12bit			((uint16_t)0x000b)
#define SPI_Data_Size_13bit			((uint16_t)0x000c)
#define SPI_Data_Size_14bit			((uint16_t)0x000d)
#define SPI_Data_Size_15bit			((uint16_t)0x000e)
#define SPI_Data_Size_16bit			((uint16_t)0x000f)
#define IS_SPI_Data_Size(Size) 			( ((Size) ==  SPI_Data_Size_4bit )|| \
																			((Size) ==  SPI_Data_Size_5bit) || \
																			((Size) ==  SPI_Data_Size_6bit) || \
																			((Size) ==  SPI_Data_Size_7bit) || \
																			((Size) ==  SPI_Data_Size_8bit) || \
                                      ((Size) ==  SPI_Data_Size_9bit) || \
																			((Size) ==  SPI_Data_Size_10bit) || \
																			((Size) ==  SPI_Data_Size_11bit) || \
																			((Size) ==  SPI_Data_Size_12bit) || \
																			((Size) ==  SPI_Data_Size_13bit) || \
																			((Size) ==  SPI_Data_Size_14bit) || \
																			((Size) ==  SPI_Data_Size_15bit) || \
																			((Size) ==  SPI_Data_Size_16bit))

/**
  * @}
  */
  
  
/** @defgroup SPI_CLK_PL_PH_Type 
  * @{
  */	
//SSPCLKOUT phase and polarity	
#define SPI_CLK_PL_Low_PH_1Edge				((uint16_t)0x0000)	
#define SPI_CLK_PL_Hight_PH_1Edge			((uint16_t)0x0040)	
#define SPI_CLK_PL_Low_PH_2Edge				((uint16_t)0x0080)	
#define SPI_CLK_PL_Hight_PH_2Edge			((uint16_t)0x00C0)	

#define IS_SPI_CLK_PL_PH_Mode(Mode) 					(((Mode) ==  SPI_CLK_PL_Low_PH_1Edge) || \
																						((Mode) ==  SPI_CLK_PL_Hight_PH_1Edge) || \
																						((Mode) ==  SPI_CLK_PL_Low_PH_2Edge) || \
																						((Mode) ==  SPI_CLK_PL_Hight_PH_2Edge))
/**
  * @}
  */
  
#define IS_SPI_SCR(SCR) ((SCR>=0)&&(SCR<=255))
#define SPI_SCR_Pos		8

/////////////////////////SSPCR1//////////////////////////////////
#define SPI_ENABLE		(uint16_t)0x0002

/** @defgroup SPI_TxRxTransmit_Mode 
  * @{
  */
#define SPI_TxRxTransmit_TimeSharing			(0x0ul<<6)				//Time-shared transmit/receive				
#define SPI_TxRxTransmit_Simultaneous			(0x1ul<<6)				//Simultaneous transmit/receive	
#define IS_SPI_TxRxTransmit_Mode(Mode)		(((Mode) ==  SPI_TxRxTransmit_TimeSharing) || \
																						 ((Mode) ==  SPI_TxRxTransmit_Simultaneous))

/**
  * @}
  */

/** @defgroup SPI_DataWidth_Type
  * @{
  */ 
#define SPI_DataWidth_Standard				(0x0ul<<4)			//Standard SPI						
#define SPI_DataWidth_Dual					(0x1ul<<4)			//Dual SPI
#define SPI_DataWidth_Quad					(0x2ul<<4)			//Quad SPI
#define IS_SPI_DataWidth(Width)				(((Width) ==  SPI_DataWidth_Standard) || \
																						((Width) ==  SPI_DataWidth_Dual) || \
																							((Width) ==  SPI_DataWidth_Quad))	
/**
  * @}
  */

/** @defgroup SPI_Mode_Type
  * @{
  */ 
#define SPI_Mode_Master						(0x0ul<<2)
#define SPI_Mode_Slave						(0x1ul<<2)
#define IS_SPI_Mode(Mode)					(((Mode) ==  SPI_Mode_Master)||((Mode) ==  SPI_Mode_Slave))

/**
  * @}
  */

/** @defgroup SPI_LoopBackMode_Type
  * @{
  */ 							
#define SPI_LoopBackMode_Disable			(0x0ul<<0)								
#define SPI_LoopBackMode_Enable				(0x1ul<<0)	
#define IS_SPI_LoopBackMode(Mode)							( ((Mode) ==  SPI_LoopBackMode_Disable) || \
																						((Mode) ==  SPI_LoopBackMode_Enable))							
										
/**
  * @}
  */
  

#define SPI_CLK_250Prescale									((uint16_t)0x00fa)	 
#define SPI_CLK_200Prescale									((uint16_t)0x00c8)	 
#define SPI_CLK_100Prescale									((uint16_t)0x0064)	 
#define SPI_CLK_50Prescale									((uint16_t)0x0032)   
#define SPI_CLK_20Prescale									((uint16_t)0x0014)   
#define SPI_CLK_12Prescale									((uint16_t)0x000c)   
#define SPI_CLK_10Prescale								  	((uint16_t)0x000a)
#define SPI_CLK_8Prescale								  	((uint16_t)0x0008)
#define SPI_CLK_6Prescale								  	((uint16_t)0x0006)   
#define SPI_CLK_4Prescale									((uint16_t)0x0004)	 
#define SPI_CLK_2Prescale								    ((uint16_t)0x0002)

#define SPI_SCR_0              										((uint16_t)0x0000)		
#define SPI_SCR_2              										((uint16_t)0x0200)		
#define SPI_SCR_4              										((uint16_t)0x0400)	
#define SPI_SCR_8              										((uint16_t)0x0500)	
#define SPI_SCR_10              									((uint16_t)0x0a00)	
#define SPI_SCR_16              									((uint16_t)0x1000)	
#define SPI_SCR_32              									((uint16_t)0x2000)	


/////////////////////////SSPCPSR//////////////////////////////////

#define IS_SPI_CLK_PRE_DIV(DIV)	((DIV%2)==0)


/////////////////////////SSPSR//////////////////////////////////

#define SPI_STATUS_TX_BSY				0x20
#define SPI_STATUS_SPI_BSY				0x10
#define SPI_STATUS_RXFIFO_FULL			0x08
#define SPI_STATUS_RXFIFO_NOT_EMPTY		0x04
#define SPI_STATUS_TXFIFO_NOT_FULL		0x02
#define SPI_STATUS_TXFIFO_EMPTY			0x01


/////////////////////////SSPIMSC //////////////////////////////////
#define SPI_INT_RX_AMFULLL				((uint16_t)0x0010)
#define SPI_INT_TX						((uint16_t)0x0008)
#define SPI_INT_RX						((uint16_t)0x0004)
#define SPI_INT_RX_TIMEOUT				((uint16_t)0x0002)
#define SPI_INT_RX_OVR					((uint16_t)0x0001)
#define IS_SPI_INT_TYPE(SPI_IT) 			( ((SPI_IT) == SPI_INT_RX_AMFULLL) || \
	                                			((SPI_IT) == SPI_INT_TX)  || \
	                                			((SPI_IT) == SPI_INT_RX)  || \
	                                			((SPI_IT) == SPI_INT_RX_TIMEOUT)  || \
	                                			((SPI_IT) == SPI_INT_RX_OVR))

/////////////////////////SSPDMACR //////////////////////////////////
#define SPI_DMA_TX_ENABLE		((uint16_t)0x0002)
#define SPI_DMA_RX_ENABLE		((uint16_t)0x0001)
#define IS_SPI_DMA_TXRX_TYPE(DMA_TXRX) 			( ((DMA_TXRX) == SPI_DMA_TX_ENABLE) || \
														((DMA_TXRX) == SPI_DMA_RX_ENABLE))
														

/** @defgroup SSP_Exported_Functions
  * @{
  */
void SPI_DeInit(SPI_TypeDef* SPIx);
void SPI_Init(SPI_TypeDef* SPIx, SPI_InitTypeDef *SPI_InitStruct);
void SPI_Cmd(SPI_TypeDef* SPIx, FunctionalState NewState);
void SPI_SendData(SPI_TypeDef* SPIx, uint16_t Data);
uint16_t SPI_ReceiveData(SPI_TypeDef* SPIx);
FlagStatus SPI_StatusFlag_Get(SPI_TypeDef* SPIx,uint8_t flag);
void SPI_ReceiveDataNum_Config(SPI_TypeDef* SPIx, uint32_t RxNum);
void SPI_Interrupt_Config(SPI_TypeDef* SPIx, uint16_t SPI_INT, FunctionalState NewState);
ITStatus SPI_Interrupt_StatusFlag_Get(SPI_TypeDef* SPIx,uint16_t SPI_INT);
void SPI_Interrupt_Clear(SPI_TypeDef* SPIx, uint16_t SPI_INT);
void SPI_DMA_Cmd(SPI_TypeDef* SPIx,uint16_t SPI_DMA_TxRx,FunctionalState NewState);

#ifdef __cplusplus
}
#endif

#endif /* __STAR_SPI_H */
															

