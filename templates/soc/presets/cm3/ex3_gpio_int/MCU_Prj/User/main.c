#include "CM3DS_gpio.h"
#include "CM3DS_MPS2.h"


//LED2 GPIO0_0
#define LED2_PORT	CM3DS_MPS2_GPIO0
#define LED2_PIN	GPIO_Pin_0
//LED3 GPIO0_1
#define LED3_PORT	CM3DS_MPS2_GPIO0
#define LED3_PIN	GPIO_Pin_1

// Turn LED on
#define LED2_ON		GPIO_ResetBit(LED2_PORT,LED2_PIN)
#define LED3_ON		GPIO_ResetBit(LED3_PORT,LED3_PIN)

// Turn LED off
#define LED2_OFF	GPIO_SetBit(LED2_PORT,LED2_PIN)
#define LED3_OFF	GPIO_SetBit(LED3_PORT,LED3_PIN)

//SW2
#define KEY_SW2_PORT 	CM3DS_MPS2_GPIO0
#define KEY_SW2_PIN 	GPIO_Pin_2


void delay_ms(uint16_t dly)
{
	uint32_t i,j;
	for(i=0;i<dly;i++)
	{
		for(j=0;j<1000;j++);
	}
}

/* Interrupt initialization */
void gpio_int_init(void)
{	
	/* Set GPIO0_2 interrupt to low-level triggered and enable it */
	GPIO_Interrupt_Config(KEY_SW2_PORT,KEY_SW2_PIN,Bit_LOWLEVEL,Interrupt_ENABLE);
	
	NVIC_ClearPendingIRQ(PORT0_2_IRQn);
	
	NVIC_EnableIRQ(PORT0_2_IRQn);
}	

/* Interrupt handler */
void PORT0_2_Handler(void)
{
	
	LED2_ON;
	LED3_ON;
	/* Clear the current interrupt request */
	GPIO_Interrupt_Clear(KEY_SW2_PORT,KEY_SW2_PIN);		
}


int main(void)
{	
	uint8_t keyval;
	GPIO_DeInit(CM3DS_MPS2_GPIO0);
	
	/* LED GPIO mode configuration */
	GPIO_Mode_Set(LED2_PORT,LED2_PIN,GPIO_Mode_Output);
	GPIO_Mode_Set(LED3_PORT,LED3_PIN,GPIO_Mode_Output);
	
	gpio_int_init();
	while(1)
	{
		LED2_OFF;
		LED3_OFF;
	}
}


