#include "STAR_uart.h"
#include "STAR_rcc.h"


/**
  *
  * @brief: Initialize the UART to its default configuration.
  *
  * @param: UARTx, UART instance to use; STAR has three UART instances: STAR_UART0, STAR_UART1, STAR_UART2.
  * 
  * @retVal: void
  */
void UART_DeInit(UART_TypeDef *UARTx)
{
	assert_param(IS_UART_ALL_PERIPH(UARTx));

	if(UARTx ==STAR_UART0)
	{
		RCC_APBPeriphReset_Ctr( RCC_APBPeriph_UART0, ENABLE );
		RCC_APBPeriphReset_Ctr( RCC_APBPeriph_UART0, DISABLE);
	}
	else if(UARTx == STAR_UART1)
	{
		RCC_APBPeriphReset_Ctr( RCC_APBPeriph_UART1, ENABLE );
		RCC_APBPeriphReset_Ctr( RCC_APBPeriph_UART1, DISABLE);
	}
	else if(UARTx == STAR_UART2)
	{
		RCC_APBPeriphReset_Ctr( RCC_APBPeriph_UART2, ENABLE );
		RCC_APBPeriphReset_Ctr( RCC_APBPeriph_UART2, DISABLE);
	}
}
	
/**
  *
  * @brief: Configure the UART initialization settings.
  *
  * @param: UARTx, UART instance to use; STAR has three UART instances: STAR_UART0, STAR_UART1, STAR_UART2.
  * @param: UART_InitStruct, UART configuration structure; its members include the serial baud rate and serial operating mode.
  *
  * @retVal: void
  */
void UART_Init(UART_TypeDef *UARTx, UART_InitTypeDef *UART_InitStruct )
{
	uint32_t pclk,bauddiv;
	
    assert_param(IS_UART_ALL_PERIPH(UARTx));
    assert_param(IS_USART_CTRL(UART_InitStruct->UART_CTRL));
	
	UART_DeInit(UARTx);

	pclk = RCC_Get_ClockFreq(APB_FREQ);
	
	bauddiv = pclk / UART_InitStruct->UART_BundRate;
	//Baud rate divider. The minimum number is 16.
	if(bauddiv <16)
	{
		bauddiv =16;
	}
	UARTx->BAUDDIV = bauddiv;
    UARTx->CTRL = UART_InitStruct->UART_CTRL;
}

/**
  *
  * @brief: Configure UART interrupts.
  *
  * @param: UARTx, UART instance to use; STAR has three UART instances: STAR_UART0, STAR_UART1, STAR_UART2.
  * @param: UART_Interrupt, UART interrupt type; valid values:
  *							UART_TxInterrupt(0x04) - UART transmit interrupt;
  *							UART_RxInterrupt(0x08) - UART receive interrupt;
  *							UART_TxInterruptOverrun(0x10) - UART transmit buffer overrun interrupt;
  *							UART_RxInterruptOverrun(0x20) - UART receive buffer overrun interrupt.
  * @param: NewState, whether to enable the UART interrupt: ENABLE - enable interrupt; DISABLE - disable interrupt.
  * @retVal: void
  */
void UART_Interrupt_Config(UART_TypeDef *UARTx, uint16_t UART_Interrupt, FunctionalState NewState)
{
    
    assert_param(IS_UART_ALL_PERIPH(UARTx));
    assert_param(IS_UART_INT(UART_Interrupt));
    assert_param(IS_FUNCTIONAL_STATE(NewState));

    if (NewState != DISABLE)
    {
		UARTx->CTRL |= UART_Interrupt;
    }
    else
    {
		UARTx->CTRL &= ~UART_Interrupt;
    }
}

/**
  *
  * @brief: Clear the UART interrupt.
  *
  * @param: UARTx, UART instance to use; STAR has three UART instances: STAR_UART0, STAR_UART1, STAR_UART2.
  * @param: UART_Interrupt, UART interrupt type; valid values:
  *							UART_TxInterrupt(0x04) - UART transmit interrupt;
  *							UART_RxInterrupt(0x08) - UART receive interrupt;
  *							UART_TxInterruptOverrun(0x10) - UART transmit buffer overrun interrupt;
  *							UART_RxInterruptOverrun(0x20) - UART receive buffer overrun interrupt.
  *
  * @retVal: void
  */
void UART_Interrupt_Clear(UART_TypeDef *UARTx, uint16_t UART_Interrupt)
{
    assert_param(IS_UART_ALL_PERIPH(UARTx));
	assert_param(IS_UART_INT(UART_Interrupt));
	
	UARTx->INTCLEAR = (UART_Interrupt>>2);		
}

/**
  *
  * @brief: Get the UART interrupt status.
  *
  * @param: UARTx, UART instance to use; STAR has three UART instances: STAR_UART0, STAR_UART1, STAR_UART2.
  * @param: UART_Interrupt, interrupt type whose status to get; valid values:
  *							UART_TxInterrupt(0x04) - UART transmit interrupt;
  *							UART_RxInterrupt(0x08) - UART receive interrupt;
  *							UART_TxInterruptOverrun(0x10) - UART transmit buffer overrun interrupt;
  *							UART_RxInterruptOverrun(0x20) - UART receive buffer overrun interrupt.
  *
  * @retVal: bitstatus, interrupt status read;
  *						SET - the interrupt type specified by UART_IT occurred; RESET - the interrupt type specified by UART_IT did not occur.
  */
FlagStatus UART_Get_Interrupt_Status(UART_TypeDef* UARTx, uint16_t UART_Interrupt)
{
    FlagStatus bitstatus = RESET;
    
    assert_param(IS_UART_ALL_PERIPH(UARTx));
    assert_param(IS_UART_INT(UART_Interrupt));
    
	if((UARTx->INTSTATUS & (UART_Interrupt>>2) ) != RESET )
    {
      bitstatus = SET;
    }
    else
    {
      bitstatus = RESET;
    }
    return bitstatus;
}

/**
  *
  * @brief: Get the UART receive buffer and transmit buffer status.
  *
  * @param: UARTx, UART instance to use; STAR has three UART instances: STAR_UART0, STAR_UART1, STAR_UART2.
  * @param: UART_Flag, buffer status type to get; valid values:
  *							UART_TxBufferFull_FLAG(0x01) - UART transmit buffer full status;
  *							UART_RxBufferFull_FLAG(0x02) - UART receive buffer full status;
  *							UART_TxBufferOverrun_FLAG(0x04) - UART transmit buffer overrun status;
  *							UART_RxBufferOverrun_FLAG(0x08) - UART receive buffer overrun status.
  *
  * @retVal: bitstatus, whether the buffer status matches the queried status; for example, if UART_FLAG is UART_TxBufferFull_FLAG and the return value is SET,
  *						the UART transmit buffer is full; if the return value is RESET, the UART transmit buffer is not full.
  */
FlagStatus UART_Get_StatusFlag(UART_TypeDef *UARTx, uint16_t UART_Flag)
{
    FlagStatus bitstatus = RESET;
    
    assert_param(IS_UART_ALL_PERIPH(UARTx));
    assert_param(IS_UART_FLAG(UART_Flag));

    if ((UARTx->STATE & UART_Flag) != RESET)
	{
		bitstatus = SET;
	}
	else
	{
		bitstatus = RESET;
	}
    return bitstatus;
}


/**
  *
  * @brief: Transmit data over UART.
  *
  * @param: UARTx, UART instance to use; STAR has three UART instances: STAR_UART0, STAR_UART1, STAR_UART2.
  * @param: Data, data to transmit.
  *
  * @retVal: void
  */
void UART_SendData(UART_TypeDef *UARTx, uint8_t Data)
{
	assert_param(IS_UART_ALL_PERIPH(UARTx));

	/*Transmit data*/
	// Wait if Transmit Holding register is full
	while ( (UARTx->STATE & UART_STATE_TXBF_Msk));
	UARTx->DATA = (Data & (uint8_t)0xff);
}

/**
  *
  * @brief: Receive data over UART.
  *
  * @param: UARTx, UART instance to use; STAR has three UART instances: STAR_UART0, STAR_UART1, STAR_UART2.
  *
  * @retVal: read_value, data received over UART.
  */
uint8_t UART_ReceiveData(UART_TypeDef *UARTx)
{
	uint8_t read_value = 0x00;

	assert_param(IS_UART_ALL_PERIPH(UARTx));
	
	/* Receive Data */
	while((UARTx->STATE & UART_STATE_RXBF_Msk) == 0);
	read_value = (uint8_t) (UARTx->DATA & (uint8_t) 0xff);

	return  read_value;
}


