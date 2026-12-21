#include "CM3DS_timer.h"
#include "CM3DS_rcc.h"

/**
  *
  * @brief: Initialize the timer configuration to defaults.
  *
  * @param: TIMERx, timer to use; CM3DS_MPS2_TIMER0 or CM3DS_MPS2_TIMER1.
  * 
  * @retVal: void
  */
void TIM_DeInit(TIMER_TypeDef* TIMERx)
{
    assert_param(IS_TIM_ALL_PERIPH(TIMERx));
	
    if (TIMERx == CM3DS_MPS2_TIMER0)
    {
		RCC_APBPeriphReset_Ctr(RCC_APBPeriph_TIM0, ENABLE);
		RCC_APBPeriphReset_Ctr(RCC_APBPeriph_TIM0, DISABLE);    
    } 
	else
	{
		RCC_APBPeriphReset_Ctr(RCC_APBPeriph_TIM1, ENABLE);
		RCC_APBPeriphReset_Ctr(RCC_APBPeriph_TIM1, DISABLE);
    }
}

/**
  *
  * @brief: Configure the timer initialization settings.
  *
  * @param: TIMERx, timer to use; CM3DS_MPS2_TIMER0 or CM3DS_MPS2_TIMER1.
  * @param: TIM_InitStruct, timer configuration structure; its members include the initial load value and reload value.
  * @retVal: void
  */
void TIM_Init(TIMER_TypeDef* TIMERx, TIM_InitTypeDef* TIM_InitStruct)
{
	uint8_t tmpval;
    assert_param(IS_TIM_ALL_PERIPH(TIMERx));
	assert_param(IS_TIM_INT_ENABLE(TIM_InitStruct->TIM_InterruptEnable));
	assert_param(IS_TIM_SEL_EXTINPUT_AS_CLK(TIM_InitStruct->TIM_SelExtInputAsClk));
	assert_param(IS_TIM_SEL_EXTINPUT_AS_En(TIM_InitStruct->TIM_SelExtInputAsEn));

	tmpval = TIMERx->CTRL;
	tmpval &= TIM_CTR_INIT_MASK;
	tmpval |= (TIM_InitStruct->TIM_InterruptEnable | TIM_InitStruct->TIM_SelExtInputAsClk  
													| TIM_InitStruct->TIM_SelExtInputAsEn);
	TIMERx->CTRL = tmpval;
	
	TIMERx->VALUE  = TIM_InitStruct->TIM_Value;
	TIMERx->RELOAD = TIM_InitStruct->TIM_Reload;
}

/**
  *
  * @brief: Enable or disable the timer.
  *
  * @param: TIMERx, timer to use; CM3DS_MPS2_TIMER0 or CM3DS_MPS2_TIMER1.
  * @param: NewState, whether to enable the timer; ENABLE: enable, DISABLE: disable.
  *
  * @retVal: void
  */
void TIM_Enable(TIMER_TypeDef* TIMERx ,FunctionalState NewState)
{
	assert_param(IS_TIM_ALL_PERIPH(TIMERx));
	
	if(NewState !=DISABLE)
	{
		TIMERx->CTRL |= TIM_ENABLE_SET;
	}
	else
	{
		TIMERx->CTRL &= (~TIM_ENABLE_SET);
	}
}


/**
  *
  * @brief: Get the timer interrupt status.
  *
  * @param: TIMERx, timer to use; CM3DS_MPS2_TIMER0 or CM3DS_MPS2_TIMER1.
  * 
  * @retVal: bitstatus, timer interrupt status; SET - timer generated an interrupt; RESET - timer did not generate an interrupt.
  */
ITStatus TIM_InterruptStatus_Get(TIMER_TypeDef* TIMERx)
{
    ITStatus bitstatus = RESET;
    
    assert_param(IS_TIM_ALL_PERIPH(TIMERx));
	
    if(TIMERx->INTSTATUS)
    { 
		bitstatus = SET; 
	}
    else
    { 
		bitstatus = RESET;
	}
    return bitstatus;
}

/**
  *
  * @brief: Clear the timer interrupt flag.
  *
  * @param: TIMERx, timer to use; CM3DS_MPS2_TIMER0 or CM3DS_MPS2_TIMER1.
  * 
  * @retVal: void
  */
void TIM_InterruptFlag_Clear(TIMER_TypeDef* TIMERx)
{
    assert_param(IS_TIM_ALL_PERIPH(TIMERx));

    TIMERx->INTCLEAR |= TIM_ENABLE_SET;
}



