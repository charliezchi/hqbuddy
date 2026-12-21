#include "CM3DS_dualtimer.h"
#include "CM3DS_rcc.h"
#include "Dualtimer.h"
#include "CM3DS_MPS2.h"
#include "CM3DS_gpio.h"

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


void DualTimer_Init(void)
{
	DTIM_InitTypeDef DTIM_InitStr;
	
	DTIM_DeInit();
	/* DualTimer Timer1 configuration */
	DTIM_InitStr.DTIM_Mode = DTIM_Mode_Periodic;				// Periodic mode
	DTIM_InitStr.DTIM_InterruptEnable = DTIM_Interrupt_Enable;	// Interrupt enable
	DTIM_InitStr.DTIM_ClkDiv = DTIM_ClkDiv_1;					// Clock divide by 1
	DTIM_InitStr.DTIM_CounterSize = DTIM_CounterSize_32bit;		// 32-bit counter mode
	DTIM_InitStr.DTIM_LoadVal = 25000000;						// Set Timer1 period to 1 second; PCLK=25M, load value 25000000 gives a 1 second period
	DTIM_Init(DTIM_TIMER1,&DTIM_InitStr);
	
	/* DualTimer Timer2 configuration */
	DTIM_InitStr.DTIM_LoadVal = 50000000;						// Set Timer2 period to 2 seconds; PCLK=25M, load value 50000000 gives a 2 second period
	DTIM_Init(DTIM_TIMER2,&DTIM_InitStr);
	
	//DTIM_SetBGLoad(DTIM_TIMER1,25000000);
	
	/* Interrupt configuration */
	NVIC_ClearPendingIRQ(DUALTIMER_IRQn);
	NVIC_EnableIRQ(DUALTIMER_IRQn);
	
	DTIM_InterruptFlag_Clear(DTIM_TIMER1);
	DTIM_InterruptFlag_Clear(DTIM_TIMER2);
	
	/* Enable DualTimer to start operation */
	DTIM_Enable(DTIM_TIMER1,ENABLE);
	DTIM_Enable(DTIM_TIMER2,ENABLE);
}

/* DualTimer interrupt handler */
void DUALTIMER_HANDLER (void)
{
	
	if(DTIM_InterruptStatus_Get(DTIM_TIMER1))
	{
		GPIO_TogglePin(LED2_PORT,LED2_PIN);
		DTIM_InterruptFlag_Clear(DTIM_TIMER1);
	}
	
	if(DTIM_InterruptStatus_Get(DTIM_TIMER2))
	{
		GPIO_TogglePin(LED3_PORT,LED3_PIN);
		DTIM_InterruptFlag_Clear(DTIM_TIMER2);
	}
}


void DualTimer_Test(void)
{
	/* LED indicator pin initialization */
	GPIO_DeInit(CM3DS_MPS2_GPIO0);
	GPIO_Mode_Set(LED2_PORT,LED2_PIN,GPIO_Mode_Output);
	GPIO_Mode_Set(LED3_PORT,LED3_PIN,GPIO_Mode_Output);
	
	LED2_OFF;
	LED3_OFF;
	
	/* Dual timer initialization */
	DualTimer_Init();
	
	while(1);
}
