#include  "CM3DS_rcc.h"
#include "CM3DS_spi.h"
#include "CM3DS_MPS2.h"
#include "CM3DS_gpio.h"



/**
  *
  * @brief: Initialize the SPI to its default configuration.
  *
  * @param: SPIx, SPI instance to use; CM3 has two SPI instances: CM3DS_MPS2_SPI0 and CM3DS_MPS2_SPI1.
  * 
  * @retVal: void
  */
void SPI_DeInit(SPI_TypeDef* SPIx)
{
	assert_param(IS_SPI_ALL_PERIPH(SPIx));
	if (SPIx == CM3DS_MPS2_SPI0)
	{
		RCC_APBPeriphReset_Ctr(RCC_APBPeriph_SPI0, ENABLE);
		RCC_APBPeriphReset_Ctr(RCC_APBPeriph_SPI0, DISABLE);
	}
	else if(SPIx == CM3DS_MPS2_SPI1)
	{
		RCC_APBPeriphReset_Ctr(RCC_APBPeriph_SPI1, ENABLE);
		RCC_APBPeriphReset_Ctr(RCC_APBPeriph_SPI1, DISABLE);
	}
}

/**
  *
  * @brief: Configure the SPI initialization settings.
  *
  * @param: SPIx, SPI instance to use; CM3 has two SPI instances: CM3DS_MPS2_SPI0 and CM3DS_MPS2_SPI1.
  * @param: SPI_InitStruct, SPI configuration structure; its members include transfer data size, SPI operating mode,
  *								clock prescaler, transfer mode (time-shared or simultaneous), data width, and loopback or normal transfer.
  * 
  * @retVal: void
  */
void SPI_Init(SPI_TypeDef* SPIx, SPI_InitTypeDef *SPI_InitStruct)
{	
	uint16_t tmpval;
	
	assert_param(IS_SPI_ALL_PERIPH(SPIx));
	assert_param(IS_SPI_CLK_PRE_DIV(SPI_InitStruct->SPI_ClkPreDiv));
	assert_param(IS_SPI_SCR(SPI_InitStruct->SPI_SCR));
	assert_param(IS_SPI_CLK_PL_PH_Mode(SPI_InitStruct->SPI_ClkPolarityPhase));
	assert_param(IS_SPI_Data_Size(SPI_InitStruct->SPI_DataSize));
	assert_param(IS_SPI_TxRxTransmit_Mode(SPI_InitStruct->SPI_TxRxTransmitMode));
	assert_param(IS_SPI_DataWidth(SPI_InitStruct->SPI_DataWidth));
	assert_param(IS_SPI_Mode(SPI_InitStruct->SPI_Mode));
	assert_param(IS_SPI_LoopBackMode(SPI_InitStruct->SPI_LoopBackMode));	
	
	tmpval = SPIx->CR0;
	tmpval &= SPI_CR0_INIT_MASK;
	tmpval |= (uint16_t)(((uint16_t)SPI_InitStruct->SPI_SCR<<SPI_SCR_Pos)
				|(SPI_InitStruct->SPI_ClkPolarityPhase)
						|(0x000F & (SPI_InitStruct->SPI_DataSize)));
	SPIx->CR0 = tmpval;
	
	tmpval = SPIx->CR1;
	tmpval &= SPI_CR1_INIT_MASK;
	
	tmpval |= (uint16_t)(SPI_InitStruct->SPI_TxRxTransmitMode)
					|(SPI_InitStruct->SPI_DataWidth)
					|(SPI_InitStruct->SPI_Mode)|(SPI_InitStruct->SPI_LoopBackMode);									
	SPIx->CR1 = tmpval;
	
	SPIx->CPSR = SPI_InitStruct->SPI_ClkPreDiv;
}

/**
  *
  * @brief: Enable or disable the SPI.
  *
  * @param: SPIx, SPI instance to use; CM3 has two SPI instances: CM3DS_MPS2_SPI0 and CM3DS_MPS2_SPI1.
  * @param: NewState, whether to enable the SPI; ENABLE - enable; DISABLE - disable.
  * 
  * @retVal: void
  */
void SPI_Cmd(SPI_TypeDef* SPIx, FunctionalState NewState)
{
	assert_param(IS_SPI_ALL_PERIPH(SPIx));
	assert_param(IS_FUNCTIONAL_STATE(NewState));
		
	if (NewState != DISABLE)
	{
		SPIx-> CR1 |= SPI_ENABLE;	
	}
	else
	{
		SPIx-> CR1 &= (~SPI_ENABLE);
	}
}

/**
  *
  * @brief: Transmit data over SPI.
  *
  * @param: SPIx, SPI instance to use; CM3 has two SPI instances: CM3DS_MPS2_SPI0 and CM3DS_MPS2_SPI1.
  * @param: Data, data to transmit.
  * 
  * @retVal: void
  */
void SPI_SendData(SPI_TypeDef* SPIx, uint16_t Data)
{
	assert_param(IS_SPI_ALL_PERIPH(SPIx));
	
	SPIx->DR = Data;
}

/**
  *
  * @brief: Receive data over SPI.
  *
  * @param: SPIx, SPI instance to use; CM3 has two SPI instances: CM3DS_MPS2_SPI0 and CM3DS_MPS2_SPI1.
  * 
  * @retVal: Data received.
  */
uint16_t SPI_ReceiveData(SPI_TypeDef* SPIx)
{
	assert_param(IS_SPI_ALL_PERIPH(SPIx));

	return (uint16_t)SPIx->DR;
	
}

/**
  *
  * @brief: Check whether the specified SPI status occurred.
  *
  * @param: SPIx, SPI instance to use; CM3 has two SPI instances: CM3DS_MPS2_SPI0 and CM3DS_MPS2_SPI1.
  * @param: flag, status type to check; valid values:
  *						SPI_STATUS_TX_BSY - SPI transmit busy; 
  *						SPI_STATUS_SPI_BSY - SPI busy;	
  *						SPI_STATUS_RXFIFO_FULL - SPI receive FIFO full;	SPI_STATUS_RXFIFO_NOT_EMPTY - SPI receive FIFO not empty;
  *						SPI_STATUS_TXFIFO_NOT_FULL - SPI transmit FIFO not full;	SPI_STATUS_TXFIFO_EMPTY - SPI transmit FIFO empty;
  * 
  * @retVal: Status; SET - the specified status occurred; RESET - the specified status did not occur.
  */
FlagStatus SPI_StatusFlag_Get(SPI_TypeDef* SPIx,uint8_t flag)
{
	assert_param(IS_SPI_ALL_PERIPH(SPIx));
	
	if(SPIx->SR & flag)
	{
		return SET;
	}
	else
	{
		return RESET;
	}
}

/**
  *
  * @brief: Set the number of data items to receive over SPI.
  *
  * @param: SPIx, SPI instance to use; CM3 has two SPI instances: CM3DS_MPS2_SPI0 and CM3DS_MPS2_SPI1.
  * @param: RxNum, number of data items to receive.
  * 
  * @retVal: void
  */
void SPI_ReceiveDataNum_Config(SPI_TypeDef* SPIx, uint32_t RxNum)
{
	assert_param(IS_SPI_ALL_PERIPH(SPIx));
	
	SPIx-> rx_cnt_lsb =  (RxNum&0xffff);
	SPIx-> rx_cnt_msb =  (RxNum>>16);
}

/**
  *
  * @brief: Configure SPI interrupts.
  *
  * @param: SPIx, SPI instance to use; CM3 has two SPI instances: CM3DS_MPS2_SPI0 and CM3DS_MPS2_SPI1.
  * @param: SPI_INT, SPI interrupt type; valid values:
  *					SPI_INT_RX_OVR - receive overflow interrupt; SPI_INT_RX_TIMEOUT - receive timeout interrupt;
  *					SPI_INT_RX - receive FIFO interrupt (triggered when receive FIFO is half full or less);	SPI_INT_TX - transmit FIFO interrupt (triggered when transmit FIFO is half empty or less);
  *					SPI_INT_RX_AMFULL - receive FIFO almost full interrupt.
  * @param: NewState, whether to enable the interrupt; ENABLE - enable interrupt; DISABLE - disable interrupt.
  * 
  * @retVal: void
  */
void SPI_Interrupt_Config(SPI_TypeDef* SPIx, uint16_t SPI_INT, FunctionalState NewState)
{
	assert_param(IS_SPI_ALL_PERIPH(SPIx));
	assert_param(IS_SPI_INT_TYPE(SPI_INT));
	
	if (NewState != DISABLE)
	{
		SPIx->IMSC |= SPI_INT;	
	}
	else
	{
		SPIx->IMSC &= ~SPI_INT;
	}
}

/**
  *
  * @brief: Get the specified SPI interrupt status.
  *
  * @param: SPIx, SPI instance to use; CM3 has two SPI instances: CM3DS_MPS2_SPI0 and CM3DS_MPS2_SPI1.
  * @param: SPI_INT, SPI interrupt type; valid values:
  *					SPI_INT_RX_OVR - receive overflow interrupt; SPI_INT_RX_TIMEOUT - receive timeout interrupt;
  *					SPI_INT_RX - receive FIFO interrupt (triggered when receive FIFO is half full or less);	SPI_INT_TX - transmit FIFO interrupt (triggered when transmit FIFO is half empty or less);
  *					SPI_INT_RX_AMFULL - receive FIFO almost full interrupt.
  * 
  * @retVal: Status; SET - the specified interrupt occurred; RESET - the specified interrupt did not occur.
  */
ITStatus SPI_Interrupt_StatusFlag_Get(SPI_TypeDef* SPIx,uint16_t SPI_INT)
{
	assert_param(IS_SPI_ALL_PERIPH(SPIx));
	assert_param(IS_SPI_INT_TYPE(SPI_INT));
	
	if(SPIx->MIS & SPI_INT)
	{
		return SET;
	}
	else
	{
		return RESET;
	}
}

/**
  *
  * @brief: Clear the SPI interrupt.
  *
  * @param: SPIx, SPI instance to use; CM3 has two SPI instances: CM3DS_MPS2_SPI0 and CM3DS_MPS2_SPI1.
  * @param: SPI_INT, interrupt type; valid values:
  *						SPI_INT_RX_OVR - receive overflow interrupt; SPI_INT_RX_TIMEOUT - receive timeout interrupt.
  * 
  * @retVal: void
  */
void SPI_Interrupt_Clear(SPI_TypeDef* SPIx, uint16_t SPI_INT)
{
	assert_param(IS_SPI_ALL_PERIPH(SPIx));
	assert_param(IS_SPI_INT_TYPE(SPI_INT));
	
	SPIx->ICR |= (uint16_t)(SPI_INT&0x0003);
}


/**
  *
  * @brief: Configure SPI DMA enable.
  *
  * @param: SPIx, SPI instance to use; CM3 has two SPI instances: CM3DS_MPS2_SPI0 and CM3DS_MPS2_SPI1.
  * @param: SPI_DMA_TxRx, whether to enable DMA for SPI transmit or receive; valid values: 
  *						SPI_DMA_TX_ENABLE - enable SPI transmit DMA; SPI_DMA_RX_ENABLE - enable SPI receive DMA.
  * @param: NewState, whether to enable DMA; valid values: ENABLE - enable; DISABLE - disable.
  *	
  * @retVal: void
  */
void SPI_DMA_Cmd(SPI_TypeDef* SPIx,uint16_t SPI_DMA_TxRx,FunctionalState NewState)
{
	assert_param(IS_SPI_ALL_PERIPH(SPIx));
	assert_param(IS_SPI_DMA_TXRX_TYPE(SPI_DMA_TxRx));
	
	if(NewState != DISABLE)
	{
		SPIx->DMACR |= SPI_DMA_TxRx;
	}
	else
	{
		SPIx->DMACR &= (uint16_t)(~SPI_DMA_TxRx);
	}
}

