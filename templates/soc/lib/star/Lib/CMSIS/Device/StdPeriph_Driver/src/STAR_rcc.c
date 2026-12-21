#include "STAR_rcc.h"
#include "STAR.h"


extern uint32_t SystemCoreClock;

#define PCLK_DIV	0 //PCLK divider; this value must match the PCLK_DIV parameter when instantiating CM33 in the FPGA project

/**
  *
  * @brief: Reset the specified APB bus peripheral.
  *
  * @param: Periph, APB bus peripheral whose clock to reset;
  * 			Valid values: RCC_APB1Periph_TIM0; RCC_APB1Periph_TIM1;
  *				RCC_APB1Periph_DTIMER0; RCC_APB1Periph_UART0 - UART0; RCC_APB1Periph_UART1;
  *				RCC_APB1Periph_I2C; RCC_APB1Periph_ADC; RCC_APB1Periph_Wdog;
  *				RCC_APB1Periph_SPI0; RCC_APB1Periph_SPI1.
  *					
  * @param: NewState, whether to perform the reset; ENABLE - reset; DISABLE - release reset.
  * 
  * @retVal: void
  */
void RCC_APBPeriphReset_Ctr(uint16_t Periph, FunctionalState NewState)
{
    assert_param(IS_RCC_APB_PERIPH(Periph) );
    assert_param(IS_FUNCTIONAL_STATE(NewState));
    if (NewState != DISABLE)
    {
         APB_PERI_RSTCTL->RESETPERI &= ~Periph;
    }
    else
    {
         APB_PERI_RSTCTL->RESETPERI |= Periph;
    }
}

/**
  *
  * @brief: Get the system clock and APB/AHB bus clock frequencies.
  *
  * @param: freqType, type of clock frequency to get;
  * 			Valid values: SYS_FREQ - system clock frequency; 
  *								AHB_FREQ - AHB bus clock frequency;
  *								APB_FREQ - APB bus clock frequency;
  * 
  * @retVal: freq, clock frequency read.
  */
uint32_t RCC_Get_ClockFreq(Clock_Freq_Type freqType)
{
	uint32_t freq=0;
	
	switch(freqType)
	{
		case SYS_FREQ:
			freq = SystemCoreClock;
			break;
		case AHB_FREQ:
			freq = SystemCoreClock;
			break;
		case APB_FREQ:
			freq= (SystemCoreClock / (PCLK_DIV+1));	
			break;
		default:
			break;
			
	}
	
	return freq;
}