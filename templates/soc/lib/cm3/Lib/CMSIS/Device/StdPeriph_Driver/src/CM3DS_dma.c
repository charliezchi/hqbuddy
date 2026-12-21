#include "CM3DS_rcc.h"
#include "CM3DS_gpio.h"
#include "CM3DS_uart.h"	
#include "CM3DS_MPS2.h"	
#include "CM3DS_dma.h"	

/**
  *
  * @brief: Configure the DMA initialization settings.
  * @param: DMAx, CM3 has only one DMA instance and must be set to CM3DS_MPS2_DMA.
  * @param: DMAChannel, channel to use; valid values: DMA_Channel_0(0x00) - channel 0; DMA_Channel_1(0x01) - channel 1.
  * @param: DMA_InitStr, configuration parameter structure.
  *	
  * @retVal: void
  */
void DMA_Init(DMA_TypeDef *DMAx,DMA_Channel_TypeDef DMAChannel,DMA_InitTypedef *DMA_InitStr)
{
	uint32_t tmpval;
	
	assert_param(IS_DMA_ADDR_INC_TYPE(DMA_InitStr->DMA_SourceAddr_Inc));
	assert_param(IS_DMA_ADDR_INC_TYPE(DMA_InitStr->DMA_DestinationAddr_Inc));
	assert_param(IS_DMA_DATA_WIDTH_TYPE(DMA_InitStr->DMA_SourceDataWidth));
	assert_param(IS_DMA_DATA_WIDTH_TYPE(DMA_InitStr->DMA_DestinationDataWidth));
	assert_param(IS_DMA_BURST_SIZE_TYPE(DMA_InitStr->DMA_SourceBurstSize));
	assert_param(IS_DMA_BURST_SIZE_TYPE(DMA_InitStr->DMA_DestinationBurstSize));
	assert_param(IS_DMA_TRANSFER_TYPE(DMA_InitStr->DMA_Transfertype));
	assert_param(IS_DMA_PERIPHERAL_TYPE(DMA_InitStr->DMA_DestinationPeripheral));
	assert_param(IS_DMA_PERIPHERAL_TYPE(DMA_InitStr->DMA_SourcePeripheral));
	assert_param(IS_DMA_TC_INT_Enable_TypeDef(DMA_InitStr->DMA_TCInterruptEnable));
	
	DMAx->DMACConfiguration = 0x00000000;
	//DMAC Cofigure
	tmpval=DMAx->DMACConfiguration;
	tmpval &= 0xfffffffc;
	//DMAC AHB Master endianness configuration:little-endian mode,DMAC Enable.
	tmpval |= (DMA_AHBMaster_Endianness_Little<<DMA_AHBMaster_Endianness_Pos)
				|(DMA_DMAC_Enable<<DMA_DMAC_Enable_Pos);
	DMAx->DMACConfiguration =tmpval;
	
	if(DMAChannel==DMA_Channel_0)
	{
		
		DMAx->DMACC0SrcAddr = DMA_InitStr->DMA_Source_Addr;
		DMAx->DMACC0DestAddr = DMA_InitStr->DMA_Destination_Addr;
		
		tmpval = DMAx->DMACC0Control;
		tmpval &= 0x70000fff;
		tmpval |= (DMA_InitStr->DMA_SourceAddr_Inc <<DMA_SourceAddr_Inc_Pos) 
				|(DMA_InitStr->DMA_DestinationAddr_Inc <<DMA_DestinationAddr_Inc_Pos) 	
				|(DMA_InitStr->DMA_SourceDataWidth <<DMA_SourceDataWidth_Pos) 
				|(DMA_InitStr->DMA_DestinationDataWidth<<DMA_DestinationDataWidth_Pos) 		
				|(DMA_InitStr->DMA_SourceBurstSize <<DMA_SourceBurstSize_Pos) 
				|(DMA_InitStr->DMA_DestinationBurstSize<<DMA_DestinationBurstSize_Pos);
		
		tmpval |= (DMA_InitStr->DMA_TCInterruptEnable <<DMA_TCInterruptEnable_Pos);
		
		DMAx->DMACC0Control = tmpval;
		//tmpval = DMAx->DMACC0Configuration;
		tmpval =0x0;
		//Halt:0,enable DMA requests
		//Lock:1
		tmpval |= (1ul<<DMA_ChannelConfig_Lock_Pos);
		tmpval |= (DMA_InitStr->DMA_Transfertype <<DMA_ChannelConfig_Transfertype_Pos) 
					|(DMA_InitStr->DMA_DestinationPeripheral <<DMA_ChannelConfig_DestPeripheral_Pos)
						|(DMA_InitStr->DMA_SourcePeripheral <<DMA_ChannelConfig_SrcPeripheral_Pos);
		
		DMAx->DMACC0Configuration = tmpval;
	}
	else
	{
		DMAx->DMACC1SrcAddr = DMA_InitStr->DMA_Source_Addr;
		DMAx->DMACC1DestAddr = DMA_InitStr->DMA_Destination_Addr;
		
		tmpval = DMAx->DMACC1Control;
		tmpval &= 0x70000fff;
		tmpval |= (DMA_InitStr->DMA_SourceAddr_Inc <<DMA_SourceAddr_Inc_Pos) 
				|(DMA_InitStr->DMA_DestinationAddr_Inc <<DMA_DestinationAddr_Inc_Pos) 
				|(DMA_InitStr->DMA_SourceDataWidth <<DMA_SourceDataWidth_Pos) 
				|(DMA_InitStr->DMA_DestinationDataWidth<<DMA_DestinationDataWidth_Pos) 	
				|(DMA_InitStr->DMA_SourceBurstSize <<DMA_SourceBurstSize_Pos) 
				|(DMA_InitStr->DMA_DestinationBurstSize<<DMA_DestinationBurstSize_Pos);
		
		tmpval |= (DMA_InitStr->DMA_TCInterruptEnable <<DMA_TCInterruptEnable_Pos);
		
		DMAx->DMACC1Control = tmpval;
		
		//tmpval = DMAx->DMACC1Configuration;
		tmpval =0x0;
		//Halt:0,enable DMA requests
		//Lock:1
		tmpval |= (1ul<<DMA_ChannelConfig_Lock_Pos);
		
		tmpval |= (DMA_InitStr->DMA_Transfertype <<DMA_ChannelConfig_Transfertype_Pos) 
				|(DMA_InitStr->DMA_DestinationPeripheral <<DMA_ChannelConfig_DestPeripheral_Pos)
				|(DMA_InitStr->DMA_SourcePeripheral <<DMA_ChannelConfig_SrcPeripheral_Pos);
		
		DMAx->DMACC1Configuration = tmpval;
	}
}

/**
  *
  * @brief: Enable or disable the DMA channel.
  * @param: DMAx, CM3 has only one DMA instance and must be set to CM3DS_MPS2_DMA.
  * @param: DMAChannel, channel to use; valid values: DMA_Channel_0(0x00) - channel 0; DMA_Channel_1(0x01) - channel 1.
  * @param: NewState, whether to enable the selected channel; ENABLE: enable channel, DISABLE: disable channel.
  *	
  * @retVal: void
  */
void DMA_Channel_Enable(DMA_TypeDef *DMAx,DMA_Channel_TypeDef DMAChannel,FunctionalState NewState)
{
	
	if(DMAChannel==DMA_Channel_0)
	{
		if( NewState != DISABLE)
		{
			DMAx->DMACC0Configuration |= DMA_Enable_Channel;
		}
		else
		{
			DMAx->DMACC0Configuration &= (~DMA_Enable_Channel);
		}
	}
	else//channel_1
	{
		if( NewState != DISABLE)
		{
			DMAx->DMACC1Configuration |= DMA_Enable_Channel;
		}
		else
		{
			DMAx->DMACC1Configuration &= (~DMA_Enable_Channel);
		}
	}
}

/**
  *
  * @brief: Set the number of data items to transfer by DMA.
  * @param: DMAx, CM3 has only one DMA instance and must be set to CM3DS_MPS2_DMA.
  * @param: DMAChannel, channel to use; valid values: DMA_Channel_0(0x00) - channel 0; DMA_Channel_1(0x01) - channel 1.
  * @param: Tx_Size, number of data items in a normal transfer.
  *	
  * @retVal: void
  */
void DMA_TransferSize_Config(DMA_TypeDef *DMAx,DMA_Channel_TypeDef DMAChannel,uint16_t TxSize)
{
	uint16_t size;
	
	assert_param(IS_DMA_Channel(DMAChannel));
	
	size = (TxSize&0x0fff);
	
	if(DMAChannel==DMA_Channel_0)
	{
		DMAx->DMACC0Control &= 0xfffff000;
		DMAx->DMACC0Control |= (size<<0);
	}
	else//channel_1
	{
		DMAx->DMACC1Control &= 0xfffff000;
		DMAx->DMACC1Control |= (size<<0);
	}
}

/**
  *
  * @brief: Configure DMA interrupts.
  * @param: DMAx, CM3 has only one DMA instance and must be set to CM3DS_MPS2_DMA.
  * @param: DMAChannel, channel to use; valid values: DMA_Channel_0(0x00) - channel 0; DMA_Channel_1(0x01) - channel 1.
  * @param: DMA_INT, DMA interrupt type; valid values: DMA_INT_TC - DMA transfer complete interrupt; DMA_INT_INTERR - DMA error interrupt.
  * @param: NewState, whether to enable the corresponding interrupt; ENABLE: enable, DISABLE: disable.
  *	
  * @retVal: void
  */
void DMA_Interrupt_Config(DMA_TypeDef *DMAx,DMA_Channel_TypeDef DMAChannel,uint32_t DMA_INT,FunctionalState NewState)
{
	assert_param(IS_DMA_Channel(DMAChannel));
	assert_param(IS_DMA_INT_TYPE(DMA_INT));
	
	
	if(DMAChannel==DMA_Channel_0)
	{
		if( NewState != DISABLE)
		{
			DMAx->DMACC0Configuration |= DMA_INT;
		}
		else
		{
			DMAx->DMACC0Configuration &= (~DMA_INT);
		}
	}
	else//channel_1
	{
		if( NewState != DISABLE)
		{
			DMAx->DMACC1Configuration |= DMA_INT;
		}
		else
		{
			DMAx->DMACC1Configuration &= (~DMA_INT);
		}
	}
}

/**
  *
  * @brief: Clear the DMA interrupt flag.
  * @param: DMAx, CM3 has only one DMA instance and must be set to CM3DS_MPS2_DMA.
  * @param: DMAChannel, channel to use; valid values: DMA_Channel_0(0x00) - channel 0; DMA_Channel_1(0x01) - channel 1.
  * @param: DMA_INT, DMA interrupt type; valid values: DMA_INT_TC - DMA transfer complete interrupt; DMA_INT_INTERR - DMA error interrupt.
  *	
  * @retVal: void
  */
void DMA_Interrupt_Clear(DMA_TypeDef *DMAx,DMA_Channel_TypeDef DMAChannel,uint32_t DMA_INT)
{
	assert_param(IS_DMA_Channel(DMAChannel));
	assert_param(IS_DMA_INT_TYPE(DMA_INT));
	
	if(DMAChannel==DMA_Channel_0)
	{
		if(DMA_INT ==DMA_INT_TC)
		{
			DMAx->DMACIntTCClear |= DMA_CH0_TC_INT_Clear;
		}
		else if(DMA_INT ==DMA_INT_INTERR)
		{
			DMAx->DMACIntErrClr |= DMA_CH0_INTErr_INT_Clear;
		}
	}
	else//channel_1
	{
		if(DMA_INT ==DMA_INT_TC)
		{
			DMAx->DMACIntTCClear |= DMA_CH1_TC_INT_Clear;
		}
		else if(DMA_INT ==DMA_INT_INTERR)
		{
			DMAx->DMACIntErrClr |= DMA_CH1_INTErr_INT_Clear;
		}
	}
}

/**
  *
  * @brief: Check whether the specified DMA channel generated an interrupt.
  * @param: DMAx, CM3 has only one DMA instance and must be set to CM3DS_MPS2_DMA.
  * @param: DMAChannel, channel to use; valid values: DMA_Channel_0(0x00) - channel 0; DMA_Channel_1(0x01) - channel 1.
  *	
  * @retVal: bitStatus, status; SET - the specified channel generated an interrupt; RESET - the specified channel did not generate an interrupt.
  */
ITStatus DMA_Get_InterruptStatus(DMA_TypeDef *DMAx,DMA_Channel_TypeDef DMAChannel)
{
	ITStatus bitStatus = RESET;
	
	assert_param(IS_DMA_Channel(DMAChannel));
	
	if(DMAChannel==DMA_Channel_0)
	{
		if(DMAx->DMACIntStatus&0x01)
		{
			bitStatus = SET;
		}
		else
		{
			bitStatus = RESET;
		}
	}
	else//channel_1
	{
		if(DMAx->DMACIntStatus&0x02)
		{
			bitStatus = SET;
		}
		else
		{
			bitStatus = RESET;
		}
	}
	return bitStatus;
}

/**
  *
  * @brief: Get the DMA transfer complete interrupt status of the specified channel.
  * @param: DMAx, CM3 has only one DMA instance and must be set to CM3DS_MPS2_DMA.
  * @param: DMAChannel, channel to use; valid values: DMA_Channel_0(0x00) - channel 0; DMA_Channel_1(0x01) - channel 1.
  *	
  * @retVal: bitStatus, status; SET - the specified channel generated a DMA transfer complete interrupt; RESET - the specified channel did not generate a DMA transfer complete interrupt.
  */
ITStatus DMA_Get_TCInterruptStatus(DMA_TypeDef *DMAx,DMA_Channel_TypeDef DMAChannel)
{
	ITStatus bitStatus = RESET;
	
	assert_param(IS_DMA_Channel(DMAChannel));
	
	if(DMAChannel==DMA_Channel_0)
	{
		if(DMAx->DMACIntTCStatus&0x01)
		{
			bitStatus = SET;
		}
		else
		{
			bitStatus = RESET;
		}
	}
	else//channel_1
	{
		if(DMAx->DMACIntTCStatus&0x02)
		{
			bitStatus = SET;
		}
		else
		{
			bitStatus = RESET;
		}
	}
	return bitStatus;
}


/**
  *
  * @brief: Get the error interrupt status of the specified DMA channel.
  * @param: DMAx, CM3 has only one DMA instance and must be set to CM3DS_MPS2_DMA.
  * @param: DMAChannel, channel to use; valid values: DMA_Channel_0(0x00) - channel 0; DMA_Channel_1(0x01) - channel 1.
  *	
  * @retVal: bitStatus, status; SET - the specified channel generated an error interrupt; RESET - the specified channel did not generate an error interrupt.
  */
ITStatus DMA_Get_ErrInterruptStatus(DMA_TypeDef *DMAx,DMA_Channel_TypeDef DMAChannel)
{
	ITStatus bitStatus = RESET;
	
	assert_param(IS_DMA_Channel(DMAChannel));
	
	if(DMAChannel==DMA_Channel_0)
	{
		if(DMAx->DMACIntErrorStatus&0x01)
		{
			bitStatus = SET;
		}
		else
		{
			bitStatus = RESET;
		}
	}
	else//channel_1
	{
		if(DMAx->DMACIntErrorStatus&0x02)
		{
			bitStatus = SET;
		}
		else
		{
			bitStatus = RESET;
		}
	}
	return bitStatus;
}



/**
  *
  * @brief: Read the unmasked DMA transfer complete interrupt status.
  *
  * @param: DMAx, CM3 has only one DMA instance and must be set to CM3DS_MPS2_DMA.
  * 
  * @retVal: RawIntTCStatus, DMA transfer complete interrupt status read.
  */
uint32_t DMA_Raw_Interrupt_Terminal_Count_Status(DMA_TypeDef *DMAx)
{		
	uint32_t RawIntTCStatus;
	assert_param(IS_DMA_ALL_PERIPH(DMAx));
	
	RawIntTCStatus = DMAx->DMACRawIntTCStatus;
	return RawIntTCStatus;
}

/**
  *
  * @brief: Read the unmasked DMA error interrupt status.
  *
  * @param: DMAx, CM3 has only one DMA instance and must be set to CM3DS_MPS2_DMA.
  * 
  * @retVal: RawIntErrorStatus, DMA error interrupt status read.
  */
uint32_t DMA_Raw_Error_Interrupt_Status(DMA_TypeDef *DMAx)
{
	uint32_t RawIntErrorStatus;
	assert_param(IS_DMA_ALL_PERIPH(DMAx));
	
	RawIntErrorStatus = DMAx->DMACRawIntErrorStatus;
	return RawIntErrorStatus;
}


/**
  *
  * @brief: Wait for the DMA transfer channel to become idle.
  * @param: DMAx, CM3 has only one DMA instance and must be set to CM3DS_MPS2_DMA.
  * @param: DMAChannel, channel to use; valid values: DMA_Channel_0(0x00) - channel 0; DMA_Channel_1(0x01) - channel 1.
  *
  * @retVal: void
  */
void DMA_Wait_Channel_Free(DMA_TypeDef *DMAx,DMA_Channel_TypeDef DMAChannel)
{
	uint32_t busy = 1;
	while(busy)
	{
		busy = (DMAx->DMACEnbldChns & (1 << DMAChannel));
	}
}

