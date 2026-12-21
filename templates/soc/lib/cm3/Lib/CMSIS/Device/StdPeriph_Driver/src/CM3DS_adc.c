#include "CM3DS_adc.h"
#include "CM3DS_rcc.h"


/**
  *
  * @brief: Initialize the ADC to its default configuration.
  *
  * 
  * @retVal: void
  */
void ADC_DeInit(void)
{
	RCC_APBPeriphReset_Ctr( RCC_APBPeriph_ADC, ENABLE );
	RCC_APBPeriphReset_Ctr( RCC_APBPeriph_ADC, DISABLE );
}


/**
  *
  * @brief: Configure the ADC initialization settings.
  *
  * @param: ADC_InitStruct, ADC configuration structure; it contains the clock prescaler, conversion mode (continuous or single),
  *							data buffer enable, external trigger, trigger type, data alignment, and scan mode.
  * 
  * @retVal: void
  */
void ADC_Init(ADC_InitTypeDef* ADC_InitStruct)
{
	uint8_t u8tmpval;
	uint32_t u32tmpval;
	
	assert_param(IS_ADC_ClkPreDiv(ADC_InitStruct->ADC_ClkPreDiv));
	assert_param(IS_ADC_ConversionMode(ADC_InitStruct->ADC_ConversionMode));
	assert_param(IS_ADC_DataBufEnable_Enable(ADC_InitStruct->ADC_DataBufEnable));
	assert_param(IS_ADC_ExternalTrigConvEnable(ADC_InitStruct->ADC_ExternalTrigConvEnable)); 
	assert_param(IS_ADC_ExternalEventSel(ADC_InitStruct->ADC_ExternalEventSel)); 
	assert_param(IS_ADC_DATA_ALIGN(ADC_InitStruct->ADC_DataAlign));
	assert_param(IS_ADC_ScanModeEanbel(ADC_InitStruct->ADC_ScanModeEanbel));

	u8tmpval = CM3DS_MPS2_ADC->ADC_CR_1;
	
	u8tmpval &=ADC_CR1_INIT_MASK;
	
	u8tmpval |= (ADC_InitStruct->ADC_ClkPreDiv | ADC_InitStruct->ADC_ConversionMode |ADC_ENABLE);
	
	CM3DS_MPS2_ADC->ADC_CR_1 = u8tmpval;
	
	u32tmpval = CM3DS_MPS2_ADC->ADC_CR_2_3;
	
	u32tmpval &= ADC_CR2_INIT_MASK;
	
	u32tmpval |= (ADC_InitStruct->ADC_DataBufEnable | ADC_InitStruct->ADC_ExternalTrigConvEnable 
		|ADC_InitStruct->ADC_ExternalEventSel
					| ADC_InitStruct->ADC_DataAlign | ADC_InitStruct->ADC_ScanModeEanbel);
	
	CM3DS_MPS2_ADC->ADC_CR_2_3 = u32tmpval;
}

/**
  *
  * @brief: Enable or disable the ADC.
  *
  * @param: NewState, whether to enable the ADC; A/D conversion starts once enabled; ENABLE - enable; DISABLE - disable.
  * 
  * @retVal: void
  */
void ADC_Cmd(FunctionalState NewState)
{
	assert_param(IS_FUNCTIONAL_STATE(NewState));
	if (NewState != DISABLE)
	{
		CM3DS_MPS2_ADC->ADC_CR_1 |= ADC_ENABLE;	
	}
	else
	{
		CM3DS_MPS2_ADC->ADC_CR_1 &= (~ADC_ENABLE);
	}
}


/**
  *
  * @brief: Select the ADC conversion channel.
  *
  * @param: Channel, conversion channel to select; valid values are ADC_Channel_0 to ADC_Channel_7.
  * 
  * @retVal: void
  */
 void ADC_Channel_Select(uint8_t Channel)
{		
	uint8_t tmpval;
	assert_param(IS_ADC_CHANNEL(Channel));
		
	tmpval =CM3DS_MPS2_ADC->ADC_CSR_1;
	tmpval &= ADC_CSR1_INIT_MASK;
	tmpval |= Channel;
	
	CM3DS_MPS2_ADC->ADC_CSR_1 = tmpval;
}


/**
  *
  * @brief: Configure the ADC end-of-conversion interrupt.
  *
  * @param: NewState, whether to enable the ADC end-of-conversion interrupt; ENABLE - enable interrupt; DISABLE - disable interrupt.
  * 
  * @retVal: void
  */
void ADC_EOCInterrupt_Config(FunctionalState NewState)
{
  	assert_param(IS_FUNCTIONAL_STATE(NewState));

	if(NewState != DISABLE)
	{ 
		CM3DS_MPS2_ADC->ADC_CSR_0 |= ADC_EOC_IT_ENABLE;
	}
	else
	{ 	
		CM3DS_MPS2_ADC->ADC_CSR_0 &= (~ADC_EOC_IT_ENABLE);
	}
}


/**
  *
  * @brief: Clear the ADC end-of-conversion flag.
  *
  * 
  * @retVal: void
  */
void ADC_EOCFlag_Clear(void)
{
	CM3DS_MPS2_ADC->ADC_CSR_0 &= (~ADC_EOC_FLAG_MASK);
}


/**
  *
  * @brief: Get the ADC end-of-conversion status.
  *
  * @param: void
  * 
  * @retVal: Status; SET - ADC conversion complete; RESET - ADC conversion not complete.
  */
FlagStatus ADC_EOCFlag_Get(void)
{
	if(CM3DS_MPS2_ADC->ADC_CSR_0 & ADC_EOC_FLAG_MASK)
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
  * @brief: Get the ADC data buffer overrun status (data buffer overrun).
  *
  * 
  * @retVal: Status; SET - ADC data buffer register overflow; RESET - ADC data buffer register not overflowed.
  */
FlagStatus ADC_DataBufOVRFlag_Get(void)
{
	if(CM3DS_MPS2_ADC->ADC_CR_2_3 & ADC_DATA_BUF_OVR)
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
  * @brief: Clear the ADC data buffer register overflow status.
  *
  * 
  * @retVal: void
  */
void ADC_DataBufOVRFlag_Clear(void)
{
	CM3DS_MPS2_ADC->ADC_CR_2_3 &= (~ADC_DATA_BUF_OVR);
}


/**
  *
  * @brief: Get the ADC data buffer enable status.
  *
  * 
  * @retVal: Status; SET - ADC data buffer enabled; RESET - ADC data buffer disabled.
  */
FlagStatus ADC_DataBufEnable_Get(void)
{
	if(CM3DS_MPS2_ADC->ADC_CR_2_3 & ADC_DataBufEnable_Enable)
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
  * @brief: Read ADC sample data (single conversion or non-buffered continuous mode).
  *
  * 
  * @retVal: ADC sample data read.
  */
uint16_t ADC_GetValueFromDR(void)
{	
	uint16_t tmpval;
	uint16_t adcval;
	
	tmpval = (uint16_t)CM3DS_MPS2_ADC->ADC_DR;
	if(CM3DS_MPS2_ADC->ADC_CR_2_3&ADC_DataAlign_Left)
	{
		adcval = (tmpval>>4);
	}
	else
	{
		adcval = tmpval;
	}
	
	
	return adcval;
}

/**
  *
  * @brief: Read ADC sample data (data buffer mode or scan mode).
  *
  * @param: ADC_buf, buffer for storing ADC sample data; length must be at least 4.
  * 
  * @retVal: void
  */
void ADC_GetValueFromDBR(uint32_t* ADC_buf)
{		
	
	if(CM3DS_MPS2_ADC->ADC_CR_2_3&ADC_DataAlign_Left)
	{
		ADC_buf[0] = (CM3DS_MPS2_ADC->ADC_DBR_1_0>>4);
		ADC_buf[1] = (CM3DS_MPS2_ADC->ADC_DBR_3_2>>4);
		ADC_buf[2] = (CM3DS_MPS2_ADC->ADC_DBR_5_4>>4);
		ADC_buf[3] = (CM3DS_MPS2_ADC->ADC_DBR_7_6>>4);
	}
	else
	{
		ADC_buf[0] = CM3DS_MPS2_ADC->ADC_DBR_1_0;
		ADC_buf[1] = CM3DS_MPS2_ADC->ADC_DBR_3_2;
		ADC_buf[2] = CM3DS_MPS2_ADC->ADC_DBR_5_4;
		ADC_buf[3] = CM3DS_MPS2_ADC->ADC_DBR_7_6;
	}

}

