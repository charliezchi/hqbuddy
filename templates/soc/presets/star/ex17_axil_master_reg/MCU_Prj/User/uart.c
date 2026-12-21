#include "STAR.h"
#include "STAR_gpio.h"
#include "STAR_uart.h"
#include "STAR_rcc.h"

/*UART receive interrupt initial configuration*/
static void uart_interrupt_init(UART_TypeDef *UARTx)
{
	/*Enable receive interrupt*/
	UART_Interrupt_Config(UARTx, UART_RxInterrupt, ENABLE);
	
	if(UARTx ==STAR_UART0)
	{
		NVIC_ClearPendingIRQ(UART0_IRQn);
		NVIC_EnableIRQ(UART0_IRQn);
	}
	else if(UARTx ==STAR_UART1)
	{
		NVIC_ClearPendingIRQ(UART1_IRQn);
		NVIC_EnableIRQ(UART1_IRQn);
	}
	else
	{
		NVIC_ClearPendingIRQ(UART2_IRQn);
		NVIC_EnableIRQ(UART2_IRQn);
	}
	
}

/*UART initialization configuration*/
static void uartx_init(UART_TypeDef *UARTx,uint32_t BundRate)
{
	UART_InitTypeDef  UART_InitStructure;
	
	UART_DeInit(UARTx);
	
	/*Configure the corresponding GPIO pins as UART TX/RX pins*/
	if(UARTx ==STAR_UART0)
	{
		GPIO_AF_Config(STAR_GPIO0, GPIO_AF_USART0_RXD, ENABLE); //GPIO[2]
		GPIO_AF_Config(STAR_GPIO0, GPIO_AF_USART0_TXD, ENABLE); //GPIO[3]
	}
	else if(UARTx ==STAR_UART1)
	{
		GPIO_AF_Config(STAR_GPIO0, GPIO_AF_USART1_RXD, ENABLE); //GPIO[4]
		GPIO_AF_Config(STAR_GPIO0, GPIO_AF_USART1_TXD, ENABLE); //GPIO[5]
	}
	else
	{
		GPIO_AF_Config(STAR_GPIO0, GPIO_AF_USART2_RXD, ENABLE); //GPIO[22]
		GPIO_AF_Config(STAR_GPIO0, GPIO_AF_USART2_TXD, ENABLE); //GPIO[23]
	}
	
	UART_InitStructure.UART_BundRate = BundRate; 
	/*Enable TX/RX*/
	UART_InitStructure.UART_CTRL =  UART_CTRL_TxEnable | UART_CTRL_RxEnable;	
	UART_Init( UARTx, &UART_InitStructure);	
	
	/*Receive interrupt configuration*/
	//uart_interrupt_init(UARTx);
}

void uart_init(uint32_t BundRate)
{
	UART_TypeDef *UARTx;
	
	UARTx = STAR_UART0;
	uartx_init(UARTx,BundRate);
}

/*UART0 interrupt handler*/
void UART0_Handler(void)
{
	uint8_t ch;
	
	if(UART_Get_Interrupt_Status(STAR_UART0,UART_RxInterrupt)==SET)	//Receive interrupt
	{
		/*Read the received data*/
		ch=UART_ReceiveData(STAR_UART0);
		/*Send the received data back*/
		//UART_SendData(STAR_UART0,ch);
		/*Clear interrupt*/
		UART_Interrupt_Clear(STAR_UART0, UART_RxInterrupt);
	}
}

/*UART1 interrupt handler*/
void UART1_Handler(void)
{
	uint8_t ch;
	
	if(UART_Get_Interrupt_Status(STAR_UART1,UART_RxInterrupt)==SET)	//Receive interrupt
	{
		/*Read the received data*/
		ch=UART_ReceiveData(STAR_UART1);
		/*Send the received data back*/
		//UART_SendData(STAR_UART1,ch);
		/*Clear interrupt*/
		UART_Interrupt_Clear(STAR_UART1, UART_RxInterrupt);
	}	
}

/*UART2 interrupt handler*/
void UART2_Handler(void)
{
	uint8_t ch;
	
	if(UART_Get_Interrupt_Status(STAR_UART2,UART_RxInterrupt)==SET)	//Receive interrupt
	{
		/*Read the received data*/
		ch=UART_ReceiveData(STAR_UART2);
		/*Send the received data back*/
		//UART_SendData(STAR_UART2,ch);
		/*Clear interrupt*/
		UART_Interrupt_Clear(STAR_UART2, UART_RxInterrupt);
	}
	
}

