#include  "STAR_dualtimer.h"
#include  "STAR_rcc.h"

/**
  *
  * @brief: Initialize the DualTimer configuration to defaults.
  *
  * @param: DUALTIMERx, set to STAR_DUALTIMER0 or STAR_DUALTIMER1.
  * 
  * @retVal: void
  */
void DTIM_DeInit(DUALTIMER_TypeDef* DUALTIMERx)
{	
	assert_param(IS_DUALTIMER_ALL_PERIPH(DUALTIMERx));
	
	if (DUALTIMERx == STAR_DUALTIMER0)
	{
		RCC_APBPeriphReset_Ctr(RCC_APBPeriph_DTIMER0, ENABLE);
		RCC_APBPeriphReset_Ctr(RCC_APBPeriph_DTIMER0, DISABLE);
	}
	else 
	{
		RCC_APBPeriphReset_Ctr(RCC_APBPeriph_DTIMER1, ENABLE);
		RCC_APBPeriphReset_Ctr(RCC_APBPeriph_DTIMER1, DISABLE);
	}
}

/**
  *
  * @brief: Configure the DualTimer initialization settings.
  *
  * @param: DUALTIMERx, set to STAR_DUALTIMER0 or STAR_DUALTIMER1.
  * @param: DTIMtimerx_n, timer within the dual timer, DTIM_TIMER1 or DTIM_TIMER2.
  * @param: DTIM_InitStruct, dual timer configuration structure used to initialize the dual timer
  *
  * @retVal: void
  */
void DTIM_Init(DUALTIMER_TypeDef* DUALTIMERx, uint8_t DTIMtimerx_n, DTIM_InitTypeDef* DTIM_InitStruct)
{	
	uint32_t tmpval;
	
	assert_param(IS_DUALTIMER_ALL_PERIPH(DUALTIMERx));
	assert_param(IS_DTIM_TIMER_TYPE(DTIMtimerx_n));
	assert_param(IS_DTIM_MODE(DTIM_InitStruct->DTIM_Mode));
	assert_param(IS_DTIM_INT_ENABLE(DTIM_InitStruct->DTIM_InterruptEnable));
	assert_param(IS_DTIM_CLK_DIV(DTIM_InitStruct->DTIM_ClkDiv));
	assert_param(IS_DTIM_CounterSize(DTIM_InitStruct->DTIM_CounterSize));
		
	if(DTIMtimerx_n == DTIM_TIMER1)
	{
		tmpval = DUALTIMERx->Timer1Control;
		tmpval &=DTIM_CTRREG_INIT_MASK;
		tmpval |= (DTIM_InitStruct->DTIM_Mode | DTIM_InitStruct->DTIM_InterruptEnable 	
							|DTIM_InitStruct->DTIM_ClkDiv |DTIM_InitStruct->DTIM_CounterSize);
		DUALTIMERx->Timer1Control = tmpval;
		
		DUALTIMERx->Timer1Load = DTIM_InitStruct->DTIM_LoadVal;
	}
	else 
	{
		tmpval = DUALTIMERx->Timer2Control;
		tmpval &=DTIM_CTRREG_INIT_MASK;
		tmpval |= (DTIM_InitStruct->DTIM_Mode | DTIM_InitStruct->DTIM_InterruptEnable 	
							|DTIM_InitStruct->DTIM_ClkDiv |DTIM_InitStruct->DTIM_CounterSize);
		DUALTIMERx->Timer2Control = tmpval;
		
		DUALTIMERx->Timer2Load = DTIM_InitStruct->DTIM_LoadVal;
	}
}


/**
  *
  * @brief: Enable or disable the DualTimer.
  *
  * @param: DUALTIMERx, set to STAR_DUALTIMER0 or STAR_DUALTIMER1.
  * @param: DTIMtimerx_n, timer within the dual timer, DTIM_TIMER1 or DTIM_TIMER2.
  * @param: NewState, whether to enable the DualTimer; ENABLE: enable, DISABLE: disable.
  *
  * @retVal: void
  */
void DTIM_Enable(DUALTIMER_TypeDef* DUALTIMERx, uint8_t DTIMtimerx_n, FunctionalState NewState)
{	
	assert_param(IS_DUALTIMER_ALL_PERIPH(DUALTIMERx));
	assert_param(IS_DTIM_TIMER_TYPE(DTIMtimerx_n));
    assert_param(IS_FUNCTIONAL_STATE(NewState));
	
	if(DTIMtimerx_n ==DTIM_TIMER1)
	{
		if(NewState !=DISABLE)
		{
			DUALTIMERx->Timer1Control |= DTIM_Enable_SET;
		}
		else
		{
			DUALTIMERx->Timer1Control &= (~DTIM_Enable_SET);
		}
	}
	else
	{
		if(NewState !=DISABLE)
		{
			DUALTIMERx->Timer2Control |= DTIM_Enable_SET;
		}
		else
		{
			DUALTIMERx->Timer2Control &= (~DTIM_Enable_SET);
		}
	}
}

/**
  *
  * @brief: Set the DualTimer reload value.
  *
  * @param: DUALTIMERx, set to STAR_DUALTIMER0 or STAR_DUALTIMER1.
  * @param: DTIMtimerx_n, timer within the dual timer, DTIM_TIMER1 or DTIM_TIMER2.
  * @param: BGLoadVal, reload value.
  *
  * @retVal: void
  */
void DTIM_SetBGLoad(DUALTIMER_TypeDef* DUALTIMERx, uint8_t DTIMtimerx_n, uint32_t BGLoadVal)
{
	assert_param(IS_DUALTIMER_ALL_PERIPH(DUALTIMERx));
	assert_param(IS_DTIM_TIMER_TYPE(DTIMtimerx_n));
	
	if(DTIMtimerx_n ==DTIM_TIMER1)
	{
		DUALTIMERx->Timer1BGLoad  = BGLoadVal;
	}
	else
	{
		DUALTIMERx->Timer2BGLoad  = BGLoadVal;
	}
}


/**
  *
  * @brief: Clear the DualTimer interrupt.
  *
  * @param: DUALTIMERx, set to STAR_DUALTIMER0 or STAR_DUALTIMER1.
  * @param: DTIMtimerx_n, timer within the dual timer, DTIM_TIMER1 or DTIM_TIMER2.
  *
  * @retVal: void
  */
void DTIM_InterruptFlag_Clear(DUALTIMER_TypeDef* DUALTIMERx, uint8_t DTIMtimerx_n)
{			
	
	assert_param(IS_DUALTIMER_ALL_PERIPH(DUALTIMERx));
	assert_param(IS_DTIM_TIMER_TYPE(DTIMtimerx_n));	
	
	if(DTIMtimerx_n ==DTIM_TIMER1)
	{
		DUALTIMERx->Timer1IntClr  = DTIM_Interrupt_Clear;
	}
	else
	{
		DUALTIMERx->Timer2IntClr  = DTIM_Interrupt_Clear;
	}
}

/**
  *
  * @brief: Read the current DualTimer counter value.
  *
  * @param: DUALTIMERx, set to STAR_DUALTIMER0 or STAR_DUALTIMER1.
  * @param: DTIMtimerx_n, timer within the dual timer, DTIM_TIMER1 or DTIM_TIMER2.
  *
  * @retVal: value, current counter value read.
  */
uint32_t DTIM_CounterCurrentValue_Get(DUALTIMER_TypeDef* DUALTIMERx, uint8_t DTIMtimerx_n)
{	
	assert_param(IS_DUALTIMER_ALL_PERIPH(DUALTIMERx));
	assert_param(IS_DTIM_TIMER_TYPE(DTIMtimerx_n));
	
	if(DTIMtimerx_n ==DTIM_TIMER1)
	{
		return DUALTIMERx->Timer1Value;
	}
	else
	{
		return DUALTIMERx->Timer2Value;
	}
}

/**
  *
  * @brief: Get the DualTimer interrupt status.
  *
  * @param: DUALTIMERx, set to STAR_DUALTIMER0 or STAR_DUALTIMER1.
  * @param: DTIMtimerx_n, timer within the dual timer, DTIM_TIMER1 or DTIM_TIMER2.
  *
  * @retVal: Status; SET - interrupt occurred; RESET - no interrupt occurred.
  */
ITStatus DTIM_InterruptStatus_Get(DUALTIMER_TypeDef* DUALTIMERx, uint8_t DTIMtimerx_n)
{		
	ITStatus bitStatus = RESET;
	assert_param(IS_DUALTIMER_ALL_PERIPH(DUALTIMERx));
	assert_param(IS_DTIM_TIMER_TYPE(DTIMtimerx_n));
	
	if(DTIMtimerx_n ==DTIM_TIMER1)
	{
		if(DUALTIMERx->Timer1MIS)
		{
			bitStatus = SET;
		}
		else
		{
			bitStatus = RESET;
		}
	}
	else
	{
		if(DUALTIMERx->Timer2MIS)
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

