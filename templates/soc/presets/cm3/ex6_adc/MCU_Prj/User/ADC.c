#include "CM3DS_rcc.h"
#include "CM3DS_gpio.h"
#include "CM3DS_MPS2.h"
#include "CM3DS_adc.h"
#include "ADC.h"
#include "uart.h"
#include "CM3DS_uart.h"	
#include "CM3_retarget.h"
#include <stdio.h>

uint16_t data_dr[6];
uint32_t ADC_buf[8];
uint16_t lower;
uint16_t upper;
uint8_t flag=0;

/* ADC interrupt configuration */
void ADC_Interrupt_Init(void)
{
	NVIC_ClearPendingIRQ(ADC_IRQn);
	NVIC_EnableIRQ(ADC_IRQn);
	ADC_EOCInterrupt_Config(ENABLE);// Enable ADC EOC interrupt
} 


/* ADC initialization configuration */
void adc_init(void)
{
	ADC_InitTypeDef  ADC_InitStruct;
	
	ADC_DeInit();
	
	ADC_InitStruct.ADC_ClkPreDiv	= ADC_ClkPreDiv_48;								// Clock divider
	ADC_InitStruct.ADC_ConversionMode  = ADC_ConversionMode_Continuous;				// Continuous conversion
	ADC_InitStruct.ADC_DataBufEnable    = ADC_DataBufEnable_Enable;				// Data buffer enable 
	ADC_InitStruct.ADC_ExternalTrigConvEnable  = ADC_ExternalTrigConvEnable_Disable;	// External trigger disabled
	ADC_InitStruct.ADC_ExternalEventSel        = ADC_ExternalEventSel_Timer0;	// External event
	ADC_InitStruct.ADC_DataAlign     = ADC_DataAlign_Right;						// Right data alignment
	ADC_InitStruct.ADC_ScanModeEanbel   = ADC_ScanModeEanbel_Enable;			// Enable scan mode
	ADC_Init(&ADC_InitStruct);
	
	ADC_Interrupt_Init();
	
	ADC_Channel_Select(ADC_Channel_1);	// Select ADC channel
	
	
	ADC_Cmd(ENABLE);	// Enable ADC and start conversion
}



// ADC interrupt handler
void ADC_Handler(void)
{	
	uint8_t i;
	
	/* Determine where ADC conversion values are stored */
	if(ADC_DataBufEnable_Get()==SET )
	{	
		ADC_GetValueFromDBR(ADC_buf); 		// Read sample values from the ADC_DBR register
	}
	else
	{	
		for(i=0;i<2;i++)
		{
			data_dr[i] = ADC_GetValueFromDR();// Read sample values from the ADC_DR register
		}
	}
	
	flag=1;	
	
	ADC_EOCFlag_Clear();
	
	if(ADC_DataBufOVRFlag_Get())
	{
		ADC_DataBufOVRFlag_Clear();
	}
}
/* Print ADC sample data */
void ADC_printf(void)
{
	uint8_t i;
	
	while(flag==0);
	if(ADC_DataBufEnable_Get()==SET )
	{
		for(i=0;i<1;i++) // Only print samples from input channel 0 and input channel 1
		{
			lower = ADC_buf[i];
			upper = ADC_buf[i]>>16;
			printf("ADC_IN1_Value=%d;ADC_IN0_Value=%d.\r\n",upper,lower);
		}
	}
	else
	{
		printf("ADC_Value1=%d;ADC_Value2=%d.\r\n",data_dr[0],data_dr[1]);
	}
	printf("\n");	
	flag=0;
}

														  
static void delay_1ms(unsigned int ms)
{
	unsigned int i, j;
	for (i = 0; i <= ms; i++)
	{
		for(j= 0; j <= 3000; j++);
	}
}


void ADC_test(void)
{
	adc_init();
	
	while(1)
	{		
		ADC_printf();
 		delay_1ms(1000);
	}
}
