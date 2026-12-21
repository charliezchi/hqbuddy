#include "systick.h"

uint32_t TimingDelay = 0;

/**
* @brief Start the system tick timer SysTick
* @param None
* @retval None
*/
void SysTick_Init(void)
{
	/* SystemFrequency / 1000: interrupt every 1ms
	* SystemFrequency / 100000: interrupt every 10us
	* SystemFrequency / 1000000: interrupt every 1us
	*/
	if (SysTick_Config(SystemCoreClock / 1000)) {
	/* Capture error */
	while (1);
	}
}

/**
* @brief Microsecond delay routine, with 10us as one unit
* @param
* @arg nTime: Delay_us( 1 ) produces a delay of 1 * 10us = 10us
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