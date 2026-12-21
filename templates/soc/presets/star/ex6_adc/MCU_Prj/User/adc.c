#include "STAR_rcc.h"
#include "STAR_gpio.h"
#include "STAR.h"
#include "STAR_adc.h"
#include "adc.h"
#include <stdio.h>
#include "systick.h"

uint32_t ADC_buf[32];
volatile uint16_t lower;
volatile uint16_t upper;
volatile uint8_t flag=0;

ADC_TypeDef* ADCSel;


/*ADC interrupt configuration*/
void ADC_Interrupt_Init(ADC_TypeDef* ADCx)
{
	NVIC_ClearPendingIRQ(ADC_IRQn);
	NVIC_EnableIRQ(ADC_IRQn);
	ADC_EOCInterrupt_Config(ADCx, ENABLE);//Enable ADC interrupt
} 

/*ADC initialization configuration*/
void ADC_adc_Init(ADC_TypeDef* ADCx)
{
	ADC_InitTypeDef  ADC_InitStruct;
	
	ADC_DeInit(ADCx);
	
	ADC_InitStruct.ADC_RefVol_Sel 	= ADC_REF_VOL_INTERIOR;	//Reference voltage selection
	ADC_InitStruct.ADC_PDn 			= ADC_ACTIVE;			//ADC PowerDown Disable
	ADC_InitStruct.ADC_ClkPreDiv 	= ADC_ClkPreDiv_48;		//Clock divider
	ADC_InitStruct.ADC_ConversionMode  = ADC_ConversionMode_Continuous;		//Continuous conversion
	ADC_InitStruct.ADC_DataBufEnable   = ADC_DataBufEnable_Enable;			//Data buffer enable
	ADC_InitStruct.ADC_ExternalTrigConvEnable  = ADC_ExternalTrigConvEnable_Disable;//External trigger disabled
	ADC_InitStruct.ADC_ExternalEventSel        = ADC_ExternalEventSel_Timer0;		//External event
	ADC_InitStruct.ADC_DataAlign  		= ADC_DataAlign_Right;		//Data right-aligned
	ADC_InitStruct.ADC_ScanModeEanbel   = ADC_ScanModeEanbel_Disable;//Scan mode enable		
	
	ADC_Init(ADCx,&ADC_InitStruct);
	
	ADC_Interrupt_Init(ADCx);
	
	ADC_Channel_Select(ADCx,ADC_Channel_0);	//Select ADC channel
	
	ADC_Cmd(ADCx,ENABLE);	//Enable ADC and start conversion
}


/*ADC interrupt handler*/
void ADC_Handler(void)
{	
	flag=1;
	/*Determine the storage location of the ADC conversion value*/
	if(ADC_DataBufEnable_Get(ADCSel) )
	{	
		ADC_GetValueFromDBR(ADCSel,ADC_buf); //Read the sampled value from the ADC_DBR register	
	}
	else
	{	
		ADC_buf[0]=ADC_GetValueFromDR(ADCSel);
	}
	
	ADC_EOCFlag_Clear(ADCSel);
	
	if(ADC_DataBufOVRFlag_Get(ADCSel))
	{
		ADC_DataBufOVRFlag_Clear(ADCSel);
	}
}

/*Print ADC sampled data*/
void ADC_printf(void)
{
	uint8_t i;
	while(flag==0);
	if(ADC_DataBufEnable_Get(ADCSel)==SET )
	{
		for(i=0;i<8;i++) 
		{
			lower = ADC_buf[i];
			upper = ADC_buf[i]>>16;
			printf("ADC_buf[%d]_upper=%x;ADC_buf[%d]_lower=%x.\r\n",i,upper,i,lower);
		}
		printf("\n");
	}
	else
	{
		printf("ADC_Value=%x.\r\n",ADC_buf[0]);
	}
	flag=0;
}


void ADC_test(void)
{
	ADCSel = STAR_ADC0;
	ADC_adc_Init(ADCSel);
	
	while(1)
	{		
		ADC_printf();
		Delay_ms(1000);
	}
}
