#include "CM3DS_MPS2.h"
#include "core_cm3.h"
#include "sysTick.h"

#define TICKS_PER_SEC 1000 // Number of ticks per second
uint32_t TimingDelay = 0;

/* SysTick initialization */
void SysTick_Init(void) 
{	
	/* SystemFrequency / 1000: interrupt every 1ms
	* SystemFrequency / 100000: interrupt every 10us
	* SystemFrequency / 1000000: interrupt every 1us
	*/
	SysTick_Config(SystemCoreClock/TICKS_PER_SEC);
}

/**
* @brief us delay routine, 1ms per unit
* @param
* @arg nTime: Delay_ms( 1 ) produces a delay of 1 * 1ms = 1ms
* @retval None
*/
void Delay_ms(uint32_t nTime)
{
	TimingDelay = nTime;
	while (TimingDelay != 0);
}

void SysTick_Handler(void)
{
	if (TimingDelay != 0x00) 
	{
		TimingDelay--;
	}
}


