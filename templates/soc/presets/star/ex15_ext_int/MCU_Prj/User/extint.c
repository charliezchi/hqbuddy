#include "STAR_gpio.h"
#include "STAR_rcc.h"
#include "STAR.h"
#include "STAR_uart.h"
#include "misc.h"
#include <stdio.h>
#include "extint.h"

//LED2 GPIO0_0
#define LED2_PORT	STAR_GPIO0
#define LED2_PIN	GPIO_Pin_0
//LED3 GPIO0_1
#define LED3_PORT	STAR_GPIO0
#define LED3_PIN	GPIO_Pin_1

//LED on
#define LED2_ON		GPIO_SetBit(LED2_PORT,LED2_PIN)
#define LED3_ON		GPIO_SetBit(LED3_PORT,LED3_PIN)

//LED off
#define LED2_OFF	GPIO_ResetBit(LED2_PORT,LED2_PIN)
#define LED3_OFF	GPIO_ResetBit(LED3_PORT,LED3_PIN)


/*External interrupt 0 initialization
 The interrupt source is SW8 from the FPGA. The STAR external interrupt EXTI supports only high-level triggering and no other trigger modes
*/
void extint0_init(void)
{	
	NVIC_InitTypeDef nvic_init_t;
	
	NVIC_ClearPendingIRQ(EXT0_IRQn);	//clear NVIC pending interrupts
	
	/*Interrupt priority configuration*/
	nvic_init_t.NVIC_IRQChannel = EXT0_IRQn;
	nvic_init_t.NVIC_IRQChannelPreemptionPriority = 0;	//Preemption priority
	nvic_init_t.NVIC_IRQChannelSubPriority = 0;	//Response priority
	nvic_init_t.NVIC_IRQChannelCmd = ENABLE;
	NVIC_Init(&nvic_init_t);
	
	NVIC_EnableIRQ(EXT0_IRQn);
}

void extint15_init(void)
{	
	NVIC_InitTypeDef nvic_init_t;
	
	NVIC_ClearPendingIRQ(EXT15_IRQn);	//clear NVIC pending interrupts
	
	/*Interrupt priority configuration*/
	nvic_init_t.NVIC_IRQChannel = EXT15_IRQn;
	nvic_init_t.NVIC_IRQChannelPreemptionPriority = 0;	//Preemption priority
	nvic_init_t.NVIC_IRQChannelSubPriority = 1;	//Response priority
	nvic_init_t.NVIC_IRQChannelCmd = ENABLE;
	NVIC_Init(&nvic_init_t);
	
	NVIC_EnableIRQ(EXT15_IRQn);
}

void EXT0_Handler(void)
{
	/*Turn LED2 on/off*/
	GPIO_TogglePin(LED2_PORT, LED2_PIN);
	printf("EXT0_Handler\r\n");
	/*Clear interrupt flag*/
	NVIC_ClearPendingIRQ(EXT0_IRQn);		
}

void EXT15_Handler(void)
{
	/*Turn LED3 on/off*/
	GPIO_TogglePin(LED3_PORT, LED3_PIN);
	printf("EXT15_Handler\r\n");
	/*Clear interrupt flag*/
	NVIC_ClearPendingIRQ(EXT15_IRQn);		
}

/*UART0 initialization configuration*/
void uart0_init(uint32_t BundRate)
{
	UART_InitTypeDef  UART_InitStructure;
	
	UART_DeInit(STAR_UART0);
	
	/*Configure the corresponding GPIO pins as UART TX/RX pins*/
	GPIO_Mode_Set(STAR_GPIO0,GPIO_Pin_2,GPIO_Mode_AF);
	GPIO_AF_Config(STAR_GPIO0, GPIO_AF_USART0_RXD, ENABLE); //GPIO[2]
	
	GPIO_Mode_Set(STAR_GPIO0,GPIO_Pin_3,GPIO_Mode_AF);
	GPIO_AF_Config(STAR_GPIO0, GPIO_AF_USART0_TXD, ENABLE); //GPIO[3]
	
	UART_InitStructure.UART_BundRate = BundRate; 
	/*Enable TX/RX*/
	UART_InitStructure.UART_CTRL =  UART_CTRL_TxEnable | UART_CTRL_RxEnable;
	
	UART_Init(STAR_UART0,&UART_InitStructure);	
}

void mcu_bsp(void)
{
	GPIO_DeInit(STAR_GPIO0);
	
	/*LED GPIO mode configuration*/
	GPIO_Mode_Set(LED2_PORT,LED2_PIN,GPIO_Mode_Output);
	GPIO_Mode_Set(LED3_PORT,LED3_PIN,GPIO_Mode_Output);
	
	/*LED2 LED3 OFF*/
	LED2_OFF;
	LED3_OFF;
	
	
	NVIC_PriorityGroupConfig(NVIC_PriorityGroup_2);
	uart0_init(115200);
	extint0_init();
}

