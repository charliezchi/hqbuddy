#include "CM3DS_i2c.h"
#include "CM3DS_rcc.h"
#include "CM3DS_gpio.h"
#include "CM3DS_MPS2.h"

/**
  *
  * @brief: Initialize the I2C to its default configuration.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * 
  * @retVal: void
  */
void I2C_DeInit(I2C_TypeDef *I2Cx)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	if(I2Cx == CM3DS_MPS2_I2C)
	{     
		RCC_APBPeriphReset_Ctr( RCC_APBPeriph_I2C, ENABLE );     
		RCC_APBPeriphReset_Ctr( RCC_APBPeriph_I2C, DISABLE);
	}
}


/**
  *
  * @brief: Configure the I2C software reset.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: NewState, whether to enable reset; ENABLE - enable reset; DISABLE - release reset.
  * 
  * @retVal: void
  * others: After enabling the I2C software reset, release it promptly;
  */
void I2C_SoftwareResetCmd(I2C_TypeDef* I2Cx,FunctionalState NewState)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	
	if (NewState != DISABLE)
	{
		I2Cx->CONTROL |= (1ul<<CM3DS_MPS2_I2C_SWRST_Pos);
	}
	else
	{
		I2Cx->CONTROL &= ~(1ul<<CM3DS_MPS2_I2C_SWRST_Pos);
	}
	
}

/**
  *
  * @brief: Configure the I2C clock.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: ClkSpeed, I2C clock frequency in Hz; must not exceed 400 kHz.
  * @param: SdaDlySel, SDA total delay count selection; valid values: SDA_DEL_CNT_X_4 -  	SDA total delay count is SDA delay count * 4
  * 													   SDA_DEL_CNT_X_2 -	SDA total delay count is SDA delay count * 2
  * 													   SDA_DEL_CNT_X_1 -	SDA total delay count is SDA delay count * 1
  * 													   DLY_CNT_0 -			SDA total delay count is 0
  * @param: SdaDlyCnt, SDA delay count, range 0-15.
  * @retVal: void
  */
void I2C_ClkFreq_Config(I2C_TypeDef *I2Cx,uint32_t ClkSpeed,I2C_SDA_DLY_CNT_SEL_TYPE SdaDlySel,uint8_t SdaDlyCnt)
{
	uint32_t tmpval;
	uint32_t pclk,clk_div;
	
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	assert_param(IS_I2C_ClkSpeed(ClkSpeed));
	assert_param(IS_I2C_SdaDlyCnt_Sel(SdaDlySel));
	assert_param(IS_I2C_SdaDlyCnt(SdaDlyCnt));
	
	pclk = RCC_Get_ClockFreq(APB_FREQ);
	clk_div = ((pclk/4)/ClkSpeed -1);
	
	
	tmpval= I2Cx->FREQDIV;
	// Reset clk_div_ratio, sda_del_sel and sda_del_cnt bits 
	tmpval&= ~I2C_FREQ_AND_SDA_DLY_MASK;
	tmpval |= ((clk_div<<I2C_CLK_DIV_RATIO_Pos)|(SdaDlySel<<I2C_SDA_DLY_CNT_SEL_Pos)|(SdaDlyCnt)<<I2C_SDA_DLY_CNT_Pos);
	
	I2Cx->FREQDIV = tmpval;
}

/**
  *
  * @brief: Configure the I2C initialization settings.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  *	@param: Speed, I2C clock rate; the value must be less than 400000 Hz.
  *	@param: Ack, whether to enable ACK: I2C_Ack_Enable - enable ACK;	I2C_Ack_Disable - disable ACK.
  * @param: Mode, I2C master/slave mode; I2C_Mode_Master - I2C master mode; I2C_Mode_Slave - I2C slave mode.
  *	@param: OwnAddress, own (host) address.
  *
  * @retVal: void
  */
void I2C_Init(I2C_TypeDef *I2Cx,uint32_t Speed, uint16_t Ack, uint16_t Mode,uint32_t OwnAddress)
{
	uint32_t tmpval;
	uint8_t sda_dly_cnt;
	I2C_SDA_DLY_CNT_SEL_TYPE sda_dly_sel;
	
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	assert_param(IS_I2C_ACK_STATE(Ack));
	assert_param(IS_I2C_Mode_STATE(Mode));
	
	I2C_DeInit(I2Cx);
	
	I2C_SoftwareResetCmd(I2Cx,ENABLE);
	I2C_SoftwareResetCmd(I2Cx,DISABLE);
	
	tmpval = I2Cx->CONTROL;
	tmpval &= ~(I2C_Ack_Set_Mask|I2C_Mode_Mask);
	
	tmpval |= (Ack|Mode);
	
	I2Cx->CONTROL = tmpval;
	
	if(Speed<=110000)
	{
		sda_dly_sel = DLY_CNT_0;
		sda_dly_cnt = 2;
	}
	else if((Speed>110000)&&(Speed<=210000))
	{
		sda_dly_sel = SDA_DEL_CNT_X_1;
		sda_dly_cnt = 4;
	}
	else if((Speed>210000)&&(Speed<=310000))
	{
		sda_dly_sel = SDA_DEL_CNT_X_1;
		sda_dly_cnt = 2;
	}
	else
	{
		sda_dly_sel = SDA_DEL_CNT_X_2;
		sda_dly_cnt = 2;
	}
	I2C_ClkFreq_Config(I2Cx,Speed,sda_dly_sel,sda_dly_cnt);
	
	I2Cx->OWNADDR = OwnAddress;
	
}


/**
  *
  * @brief: Set the I2C slave address.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: SlvAddr, slave address to set. Read or write is determined by bit 15 of SlvAddr: 0 means write, 1 means read.
  * 
  * @retVal: void
  */
void I2C_SlaveAddr_Config( I2C_TypeDef *I2Cx, uint32_t SlvAddr)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
		
	I2Cx->SLVADDR = SlvAddr;
}

/**
  *
  * @brief: Generate an I2C START condition.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: NewState, whether to generate the I2C START condition; ENABLE - enable; DISABLE - disable.
  * 
  * @retVal: void
  */
void I2C_GenerateSTART(I2C_TypeDef *I2Cx, FunctionalState NewState)
{		
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	assert_param(IS_FUNCTIONAL_STATE(NewState));

	if(NewState != DISABLE)
	{
		I2Cx->CONTROL  |= CM3DS_MPS2_I2C_START_SET_Msk;
		while ((I2Cx->STATUS1 & 1) != 1);
	}
	else
	{
		I2Cx->CONTROL &= (~CM3DS_MPS2_I2C_START_SET_Msk);
	}	 	
}

/**
  *
  * @brief: Enable I2C transmission.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: NewState, whether to enable I2C transmission; ENABLE - enable; DISABLE - disable.
  * 
  * @retVal: void
  */
void I2C_TxEnable( I2C_TypeDef *I2Cx, FunctionalState NewState)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	assert_param(IS_FUNCTIONAL_STATE(NewState));

	if (NewState != DISABLE)
	{
		I2Cx->CONTROL |= CM3DS_MPS2_I2C_TX_ENA_Msk ;
	}
	else
	{
		I2Cx->CONTROL &= (~CM3DS_MPS2_I2C_TX_ENA_Msk);
	}	
}

/**
  *
  * @brief: Enable I2C reception.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: NewState, whether to enable I2C reception; ENABLE - enable; DISABLE - disable.
  * 
  * @retVal: void
  */
void I2C_RxEnable(I2C_TypeDef *I2Cx,FunctionalState NewState)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	assert_param(IS_FUNCTIONAL_STATE(NewState));
	
	if(NewState != DISABLE)
	{
		I2Cx->CONTROL |= CM3DS_MPS2_I2C_RX_ENA_Msk;
	}
	else
	{
		I2Cx->CONTROL &= (~CM3DS_MPS2_I2C_RX_ENA_Msk);
	}
}

/**
  *
  * @brief: Generate an I2C STOP condition.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: NewState, whether to generate the I2C STOP condition; ENABLE - enable; DISABLE - disable.
  * 
  * @retVal: void
  */
void I2C_GenerateSTOP(I2C_TypeDef *I2Cx, FunctionalState NewState)
{	
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	assert_param(IS_FUNCTIONAL_STATE(NewState));
	
    if (NewState != DISABLE)
    {
        I2Cx->CONTROL |= CM3DS_MPS2_I2C_STOP_SET_Msk ;
		while ((I2Cx-> STATUS1 & (1ul << 15)) == 0);  //stop bit detect
    }
    else
    {
        I2Cx->CONTROL &= (~CM3DS_MPS2_I2C_STOP_SET_Msk);
    }
}


/**
  *
  * @brief: Set the number of data bytes to transmit or receive over I2C.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: Num, number of data bytes to transmit or receive.
  * 
  * @retVal: void
  */
void I2C_WriteByteNum_Config(I2C_TypeDef *I2Cx,uint16_t Num)
{		
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	
	I2Cx->CONTROL &= ~(0x0f <<CM3DS_MPS2_I2C_TX_NUM_Pos);
	I2Cx->CONTROL |= ((Num&0x0f) << CM3DS_MPS2_I2C_TX_NUM_Pos );
}

/**
  *
  * @brief: Transmit data over I2C.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: Byte, data to transmit.
  * 
  * @retVal: void
  */
void I2C_WriteByte(I2C_TypeDef*I2Cx,uint8_t Byte)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	
	I2Cx->TXDATA = Byte;
}

/**
  *
  * @brief: Wait for I2C transmission to complete.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * 
  * @retVal: void
  */
void I2C_WaitWriteDataFinish(I2C_TypeDef *I2Cx)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	
	while((I2Cx->STATUS1 & (1ul << 4))==0);	//wait until tx fifo is empty
	while ((I2Cx->STATUS1 & (1ul << 16))==0);		   //transmit complete flag
}

/**
  *
  * @brief: Wait for I2C data reception until the RX FIFO is not empty.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * 
  * @retVal: void
  */
void I2C_WaitReceiveReady(I2C_TypeDef *I2Cx)
{		
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	
	while ((I2Cx->STATUS1&0x00000400));
}

/**
  *
  * @brief: Receive data over I2C.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * 
  * @retVal: Data received over I2C.
  */
uint8_t I2C_ReceiveByte(I2C_TypeDef *I2Cx)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	
	return  (uint8_t)I2Cx->RXDATA;
}

/**
  *
  * @brief: Get the value of I2C status register 1.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * 
  * @retVal: Values, status register value read.
  */
uint32_t I2C_GetStatus1Values(I2C_TypeDef *I2Cx)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
		
	return I2Cx-> STATUS1;
}

/**
  *
  * @brief: Get the value of I2C status register 2.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * 
  * @retVal: Status register value read.
  */
uint16_t I2C_GetStatus2Values(I2C_TypeDef *I2Cx)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
		
	return (uint16_t)I2Cx->STATUS2;
}


/**
  *
  * @brief: Check whether the specified I2C status occurred.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: Status, status type to check;
  *					Valid values:
  *						start_bit_det - START bit detected; 
  *						addr_7bit_match - 7-bit address transmit/receive match;	addr_10bit_math - 10-bit address transmit/receive match;
  *						tx_fifo_full - TX FIFO full;	tx_fifo_empty - TX FIFO empty;
  *						rx_fifo_full - RX FIFO full;	rx_fifo_empty - RX FIFO empty;
  *						stop_bit_det - STOP bit detected; tc_flag - transmission complete;
  *						data_received - data received.
  *						
  * 
  * @retVal: bitStatus, status; SET - the specified status occurred; RESET - the specified status did not occur.
  */
ITStatus I2C_CheckStatus(I2C_TypeDef*I2Cx,uint32_t Status)
{
	ITStatus bitStatus = RESET;
    
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	assert_param(IS_I2C_STATUS1(Status));
	
	if ((I2Cx->STATUS1 & Status) != RESET)
	{
		bitStatus = SET;
	}
	else
	{
		bitStatus = RESET;
	}
	return bitStatus;
}

/**
  *
  * @brief: Wait for the I2C bus to enter the IDLE state.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * 
  * @retVal: void
  */
void I2C_WaitBusIdle(I2C_TypeDef* I2Cx)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	
	while((I2Cx-> STATUS2 & (1ul<<4)));
}

/**
  *
  * @brief: Wait until the I2C TX FIFO is not full.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * 
  * @retVal: void
  */
void I2C_WaitTxFIFOIsNotFull (I2C_TypeDef* I2Cx)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	
	while((I2Cx->STATUS1 & (1ul<<3)));
}

/**
  *
  * @brief: Check whether ACK failed.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  *						
  * @retVal: isFail, ACK failure status; SET - ACK failed; RESET - ACK normal.
  */
FlagStatus I2C_CheckACKIsFail(I2C_TypeDef* I2Cx)
{
	FlagStatus isFail;
	
	if(I2Cx->STATUS2 &(1ul<<3))
	{
		isFail= SET;
	}
	else
	{
		isFail= RESET;
	}
	
	return isFail;
}


/**
  *
  * @brief: Configure I2C interrupts.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: I2C_Interrupt, I2C interrupt trigger type;
  *					Valid values:
  *						I2C_TxInterrupt(0x02) - I2C transmit interrupt;
  *						I2C_BusErrInterrupt(0x80) - I2C bus error interrupt;
  *						I2C_RxInterrupt(0x0200) - I2C receive interrupt.  
  *						I2C_TCInterrupt(0x2000) - I2C transmission complete interrupt;
  *						I2C_StopInterrupt(0x4000) - I2C STOP interrupt;
  * @param: NewState, whether to enable the interrupt; ENABLE - enable; DISABLE - disable.
  * 
  * @retVal: void
  */
void I2C_Interrupt_Config(I2C_TypeDef* I2Cx,uint16_t I2C_Interrupt,FunctionalState NewState)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	assert_param(IS_FUNCTIONAL_STATE(NewState));
	assert_param(IS_I2C_INT(I2C_Interrupt));

	if (NewState != DISABLE)
	{
		I2Cx->CONTROL |= I2C_Interrupt;	
	}
	else
	{
		I2Cx->CONTROL &= ~I2C_Interrupt;
	}
}

/**
  *
  * @brief: Get the specified I2C interrupt status.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: I2C_Interrupt, I2C interrupt trigger type;
  *					Valid values:
  *						I2C_TxInterrupt(0x02) - I2C transmit interrupt;
  *						I2C_BusErrInterrupt(0x80) - I2C bus error interrupt;
  *						I2C_RxInterrupt(0x0200) - I2C receive interrupt.  
  *						I2C_TCInterrupt(0x2000) - I2C transmission complete interrupt;
  *						I2C_StopInterrupt(0x4000) - I2C STOP interrupt;
  *						
  * 
  * @retVal: bitStatus, status; SET - the specified status occurred; RESET - the specified status did not occur.
  */
ITStatus I2C_Get_InterruptStatus(I2C_TypeDef *I2Cx,uint32_t I2C_Interrupt)
{
	ITStatus bitStatus = RESET;
	uint16_t itStatusOffset =0;
	uint32_t enablestatus = 0;
	
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	assert_param(IS_I2C_INT(I2C_Interrupt));
	
	enablestatus = (uint32_t)(I2Cx->CONTROL & I2C_Interrupt); //Get the corresponding interrupt enable status
	switch(I2C_Interrupt)
	{
		case I2C_BusErrInterrupt:
			itStatusOffset = 5;
			break;
		case I2C_TCInterrupt:
			itStatusOffset = 8;
			break;
		case I2C_StopInterrupt:
			itStatusOffset = 9;
			break;
		case I2C_TxInterrupt:
			itStatusOffset = 6;
			break;
		case I2C_RxInterrupt:
			itStatusOffset = 7;
			break;
		default:
			
			break;
	}	
	if ((itStatusOffset !=0)&&((I2Cx->STATUS2 & (1<<itStatusOffset)) != RESET)&& enablestatus)
	{
		bitStatus = SET;
	}
	else
	{
		bitStatus = RESET;
	}
	
	return bitStatus;
}

/**
  *
  * @brief: Configure the I2C transmit interrupt TX buffer threshold.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: TxbufferWlevel, transmit buffer interrupt trigger threshold ctrl_tx_buff_wlevel; an I2C transmit interrupt is triggered when TX FIFO usage exceeds this value;
  *						Valid values are 0/1/2/3.
  * 
  * @retVal: void
  */
void I2C_TxInterrupt_TxbufferLevel_Config(I2C_TypeDef* I2Cx, uint8_t TxbufferWlevel)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
    
	if(TxbufferWlevel <4)
	{
		I2Cx->CONTROL &= ~(0x03<<CM3DS_MPS2_I2C_TX_BUFFER_LEVEL_Pos);
		I2Cx->CONTROL  |= (TxbufferWlevel<<CM3DS_MPS2_I2C_TX_BUFFER_LEVEL_Pos);
	}
}

/**
  *
  * @brief: Configure the I2C receive interrupt RX buffer threshold.
  *
  * @param: I2Cx, set to CM3DS_MPS2_I2C.
  * @param: RxbufferWlevel, receive buffer interrupt trigger threshold ctrl_rx_buff_wlevel; an I2C receive interrupt is triggered when RX FIFO usage exceeds this value;
  *						Valid values are 0/1/2/3.
  * 
  * @retVal: void
  */
void I2C_RxInterrupt_RxbufferLevel_Config(I2C_TypeDef* I2Cx, uint8_t RxbufferWlevel)
{
	assert_param(IS_I2C_ALL_PERIPH(I2Cx));
	
	if(RxbufferWlevel<4)
	{
		I2Cx->CONTROL &= ~(0x03<<CM3DS_MPS2_I2C_RX_BUFFER_LEVEL_Pos);
		I2Cx->CONTROL |= ( RxbufferWlevel << CM3DS_MPS2_I2C_RX_BUFFER_LEVEL_Pos);
	}
}
