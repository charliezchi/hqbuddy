#include "STAR.h"
#include "STAR_gpio.h"
#include "STAR_rcc.h"


/*GPIO2 interrupt initialization*/
void gpio2_interrupt_init(void)
{	
	/*Configure GPIO2 for low-level triggering*/
	GPIO_Interrupt_Config(STAR_GPIO0,GPIO_Pin_2,Bit_LOWLEVEL,Interrupt_ENABLE);
	NVIC_ClearPendingIRQ(PORT0_2_IRQn);
	NVIC_EnableIRQ(PORT0_2_IRQn);
}

/*GPIO2 interrupt handler*/
void PORT0_2_Handler(void)
{
	/*LED2 ON*/
	GPIO_SetBit(STAR_GPIO0, GPIO_Pin_0);
	//Clear interrupt
	GPIO_Interrupt_Clear(STAR_GPIO0,GPIO_Pin_2);	
	NVIC_ClearPendingIRQ(PORT0_2_IRQn);	
}





