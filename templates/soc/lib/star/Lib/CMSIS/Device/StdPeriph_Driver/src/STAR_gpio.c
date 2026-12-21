#include "STAR_gpio.h"
#include "STAR.h"

/**
  *
  * @brief: Initialize the GPIO-related registers to their default values.
  *
  * @param: GPIOx, GPIO port to use; STAR provides only one GPIO port, so this parameter must be set to STAR_GPIO0.
  * 
  * @retVal: void
  */
void GPIO_DeInit(GPIO_TypeDef *GPIOx)
{
	uint16_t i;
	assert_param(IS_GPIO_ALL_PERIPH(GPIOx));
	
	if(GPIOx == STAR_GPIO0)
	{
		GPIOx->DATA = 0x0;
		GPIOx->DATAOUT = 0x0;
		GPIOx->OUTENCLR = 0xffffffff;
		GPIOx->ALTFUNCCLR = 0xffffffff;
		GPIOx->INTENCLR = 0xffffffff;
		GPIOx->INTTYPECLR =0xffffffff;
		GPIOx->INTPOLCLR = 0xffffffff;
		GPIOx->INTCLEAR = 0xffffffff;
		
		for(i=0;i<256;i++)
		{
			GPIOx->MASKBYTE0[i]=0x0;
		}
		for(i=0;i<256;i++)
		{
			GPIOx->MASKBYTE1[i]=0x0;
		}
		for(i=0;i<256;i++)
		{
			GPIOx->MASKBYTE2[i]=0x0;
		}
		for(i=0;i<256;i++)
		{
			GPIOx->MASKBYTE3[i]=0x0;
		}
	}
}

/**
  *
  * @brief: Set the GPIO mode.
  *
  * @param: GPIOx, GPIO port to use; STAR provides only one GPIO port, so this parameter must be set to STAR_GPIO0.
  * @param: GPIO_Pin_x, GPIO pin to use; range: GPIO_Pin_0 to GPIO_Pin_31.
  * @param: GPIO_Mode, GPIO mode type;
  *					Valid values: GPIO_Mode_Output - output mode; GPIO_Mode_Input - input mode;
  *							  GPIO_Mode_AF - alternate function mode.
  * 
  * @retVal: void
  */
void GPIO_Mode_Set(GPIO_TypeDef *GPIOx, uint16_t GPIO_Pin_x, GPIO_Mode_TypeDef GPIO_Mode)
{
	assert_param(IS_GPIO_ALL_PERIPH(CM3DS_MPS2_GPIOx));
	assert_param(IS_GET_GPIO_PIN(GPIO_Pin_x));
	assert_param(IS_GPIO_MODE_TYPE(GPIO_Mode));
	
	if(GPIO_Mode ==GPIO_Mode_Input)
	{
		GPIOx->OUTENCLR = (1 << GPIO_Pin_x);
		GPIOx->ALTFUNCCLR  = ( 1 << GPIO_Pin_x );
		GPIOx->INTENCLR = ( 1 << GPIO_Pin_x );
	}
	else if(GPIO_Mode ==GPIO_Mode_AF)
	{
		GPIOx->OUTENCLR = (1 << GPIO_Pin_x);
		//GPIOx->ALTFUNCCLR  = ( 1 << GPIO_Pin_x );
		GPIOx->INTENCLR = ( 1 << GPIO_Pin_x );
	}
	else
	{
		GPIOx->OUTENSET = ( 1 << GPIO_Pin_x );
		GPIOx->ALTFUNCCLR  = ( 1 << GPIO_Pin_x );
		GPIOx->INTENCLR = ( 1 << GPIO_Pin_x );
	}
}
/**
  *
  * @brief: Read the GPIO input level.
  *
  * @param: GPIOx, GPIO port to use; STAR provides only one GPIO port, so this parameter must be set to STAR_GPIO0.
  * @param: GPIO_Pin_x, GPIO pin to use; range: GPIO_Pin_0 to GPIO_Pin_31.
  * 
  * @retVal: bitStatus, GPIO level read; values: low level - Bit_RESET(0) or high level - Bit_SET(1).
  */
uint8_t GPIO_ReadInputBit(GPIO_TypeDef *GPIOx, uint16_t GPIO_Pin_x)
{
    uint8_t bitStatus  = 0x00;
    
    assert_param(IS_GPIO_ALL_PERIPH(GPIOx));
    assert_param(IS_GET_GPIO_PIN(GPIO_Pin_x));
    
    if((GPIOx->DATA &(Bit_SET << GPIO_Pin_x)) == Bit_RESET)
    {
        bitStatus = (uint8_t) Bit_RESET;
    }
    else
    {
        bitStatus = (uint8_t) Bit_SET;
    }

    return bitStatus;
}

/**
  *
  * @brief: Set the GPIO output high.
  *
  * @param: GPIOx, GPIO port to use; STAR provides only one GPIO port, so this parameter must be set to STAR_GPIO0.
  * @param: GPIO_Pin_x, GPIO pin to use; range: GPIO_Pin_0 to GPIO_Pin_31.
  * 
  * @retVal: void
  */
void GPIO_SetBit(GPIO_TypeDef *GPIOx,  uint16_t GPIO_Pin_x)
{
    uint32_t gpioDatamask = 0x00;
    
    assert_param(IS_GPIO_ALL_PERIPH(GPIOx));
    assert_param(IS_GET_GPIO_PIN(GPIO_Pin_x));

	if(GPIOx  == STAR_GPIO0)
	{
		gpioDatamask = ( 1 << GPIO_Pin_x % 8);

		if (GPIO_Pin_x<= 7) 
		{
			GPIOx->MASKBYTE0[gpioDatamask] |= ( 1 << GPIO_Pin_x );
		} 
		else if ( (8 <= GPIO_Pin_x) &&  (GPIO_Pin_x <= 15) ) 
		{
			GPIOx->MASKBYTE1[gpioDatamask] |= ( 1 << GPIO_Pin_x );
		} 
		else if ( (16 <= GPIO_Pin_x) &&  (GPIO_Pin_x <= 23) ) 
		{
			GPIOx->MASKBYTE2[gpioDatamask] |= ( 1 << GPIO_Pin_x );
		} 
		else if ( (24 <= GPIO_Pin_x) &&  (GPIO_Pin_x <= 31) ) 
		{
			GPIOx->MASKBYTE3[gpioDatamask] |= ( 1 << GPIO_Pin_x );
		}
	}
	
}

/**
  *
  * @brief: Set the GPIO output low.
  *
  * @param: GPIOx, GPIO port to use; STAR provides only one GPIO port, so this parameter must be set to STAR_GPIO0.
  * @param: GPIO_Pin_x, GPIO pin to use; range: GPIO_Pin_0 to GPIO_Pin_31.
  * 
  * @retVal: void
  */
void GPIO_ResetBit( GPIO_TypeDef * GPIOx,  uint16_t GPIO_Pin_x)
{
    uint32_t gpioDatamask = 0x00;

    assert_param(IS_GPIO_ALL_PERIPH(GPIOx));
    assert_param(IS_GET_GPIO_PIN(GPIO_Pin_x));
	
	if(GPIOx  == STAR_GPIO0)
	{
		gpioDatamask = ( 1 << GPIO_Pin_x % 8);

		if (GPIO_Pin_x <= 7) 
		{
			GPIOx->MASKBYTE0[gpioDatamask] &= (~( 1 << GPIO_Pin_x ));
		} 
		else if ( (8 <= GPIO_Pin_x) &&  (GPIO_Pin_x <= 15) ) 
		{
			GPIOx->MASKBYTE1[gpioDatamask] &= (~( 1 << GPIO_Pin_x ));
		} 
		else if ( (16 <= GPIO_Pin_x) &&  (GPIO_Pin_x <= 23) ) 
		{
			GPIOx->MASKBYTE2[gpioDatamask] &= (~( 1 << GPIO_Pin_x ));
		} 
		else if ( (24 <= GPIO_Pin_x) &&  (GPIO_Pin_x <= 31) ) 
		{
			GPIOx->MASKBYTE3[gpioDatamask] &= (~( 1 << GPIO_Pin_x ));
		}
	}
}

/**
  *
  * @brief: Toggle the GPIO output level.
  *
  * @param: GPIOx, GPIO port to use; STAR provides only one GPIO port, so this parameter must be set to STAR_GPIO0.
  * @param: GPIO_Pin_x, GPIO pin to use; range: GPIO_Pin_0 to GPIO_Pin_31.
  * 
  * @retVal: void
  */
void GPIO_TogglePin(GPIO_TypeDef *GPIOx,  uint16_t GPIO_Pin_x)
{
    uint32_t gpioDatamask = 0x00;

    assert_param(IS_GPIO_ALL_PERIPH(GPIOx));
    assert_param(IS_GET_GPIO_PIN(GPIO_Pin_x));

    if(GPIOx  == STAR_GPIO0)
	{
		gpioDatamask = ( 1 << GPIO_Pin_x % 8);

		if (GPIO_Pin_x <= 7) 
		{
			GPIOx->MASKBYTE0[gpioDatamask] ^= ( 1 << GPIO_Pin_x );
		} 
		else if ( (8 <= GPIO_Pin_x) &&  (GPIO_Pin_x <= 15) ) 
		{
			GPIOx->MASKBYTE1[gpioDatamask] ^= ( 1 << GPIO_Pin_x );
		} 
		else if ( (16 <= GPIO_Pin_x) &&  (GPIO_Pin_x <= 23) ) 
		{
			GPIOx->MASKBYTE2[gpioDatamask] ^= ( 1 << GPIO_Pin_x );
		} 
		else if ( (24 <= GPIO_Pin_x) &&  (GPIO_Pin_x <= 31) ) 
		{
			GPIOx->MASKBYTE3[gpioDatamask] ^= ( 1 << GPIO_Pin_x );
		}
	}
	
}

/**
  *
  * @brief: Set the GPIO output high or low.
  *
  * @param: GPIOx, GPIO port to use; STAR provides only one GPIO port, so this parameter must be set to STAR_GPIO0.
  * @param: GPIO_Pin_x, GPIO pin to use; range: GPIO_Pin_0 to GPIO_Pin_31.
  * @param: BitVal, high level (Bit_SET) or low level (Bit_RESET).
  * 
  * @retVal: void
  */
void GPIO_WriteBit(GPIO_TypeDef * GPIOx, uint16_t GPIO_Pin_x, BitAction BitVal)
{
    
    assert_param(IS_GPIO_ALL_PERIPH(GPIOx));
    assert_param(IS_GET_GPIO_PIN(GPIO_Pin_x));
    assert_param(IS_GPIO_BIT_ACTION(BitVal));

    if(BitVal != Bit_RESET)
    {
        GPIOx->DATAOUT |= (Bit_SET << GPIO_Pin_x );
    }
    else
    {
        GPIOx->DATAOUT &= (~(Bit_SET << GPIO_Pin_x ));
    }
}


/**
  *
  * @brief: Configure the GPIO alternate function, such as UART, ADC, Timer, I2C, SPI, etc.
  *
  * @param: GPIOx, GPIO port to use; STAR provides only one GPIO port, so this parameter must be set to STAR_GPIO0.
  * @param: GPIO_AF, selected GPIO alternate function; refer to GPIO_AF_define for allowed values.
  * @param: NewState, whether to enable the alternate function; ENABLE: enable alternate function, DISABLE: disable alternate function.
  * 
  * @retVal: void
  * @notes: Once an IO is multiplexed to a function, that alternate function cannot be canceled.
  */
void GPIO_AF_Config(GPIO_TypeDef *GPIOx,  uint32_t  GPIO_AF, FunctionalState NewState)
{
    assert_param(IS_GPIO_ALL_PERIPH(GPIOx));
    assert_param(IS_GPIO_REMAP(GPIO_AF));
    assert_param(IS_FUNCTIONAL_STATE(NewState));
    
    if(NewState != DISABLE)
    {
		GPIOx->ALTFUNCSET  = GPIO_AF;
    }
    else
    {
        GPIOx->ALTFUNCCLR  = GPIO_AF; 
    }
}


/**
  *
  * @brief: Set the GPIO interrupt trigger mode.
  *
  * @param: GPIOx, GPIO port to use; STAR provides only one GPIO port, so this parameter must be set to STAR_GPIO0.
  * @param: GPIO_Pin_x, GPIO pin to use; range: GPIO_Pin_0 to GPIO_Pin_31.
  * @param: TriggerType, interrupt trigger mode;
  *					Valid values: Bit_LOWLEVEL - low-level trigger; Bit_HIGHLEVEL - high-level trigger;
  *							  Bit_FALLINGEDGE - falling-edge trigger; Bit_RISINGEDGE - rising-edge trigger.
  * @param: NewState, whether to enable the interrupt; Interrupt_ENABLE: enable, Interrupt_DISABLE: disable.
  * @retVal: void
  */
void GPIO_Interrupt_Config(GPIO_TypeDef *GPIOx,  uint16_t GPIO_Pin_x,
                                         GPIO_IntTrigger_TypeDef TriggerType, InterruptState NewState)
{
    
    assert_param(IS_GPIO_ALL_PERIPH(GPIOx));
    assert_param(IS_GET_GPIO_PIN(GPIO_Pin_x));
    assert_param(IS_GPIO_INT_TRIGGER_TYPE(TriggerType));
    assert_param(IS_INTERRUPT_STATE(NewState));

    
    if (NewState != Interrupt_DISABLE)
    {
         GPIOx->INTENSET  = (Interrupt_ENABLE << GPIO_Pin_x);
         switch (TriggerType)
         {
            case  Bit_LOWLEVEL:
                GPIOx->INTTYPECLR = (Interrupt_ENABLE<< GPIO_Pin_x);
                GPIOx->INTPOLCLR  = (Interrupt_ENABLE << GPIO_Pin_x);
            break;
            case  Bit_HIGHLEVEL:
                GPIOx->INTTYPECLR = (Interrupt_ENABLE << GPIO_Pin_x);
                GPIOx->INTPOLSET  = (Interrupt_ENABLE << GPIO_Pin_x);
            break;
            case  Bit_FALLINGEDGE:
                GPIOx->INTTYPESET = (Interrupt_ENABLE << GPIO_Pin_x);
                GPIOx->INTPOLCLR  = (Interrupt_ENABLE << GPIO_Pin_x);
            break;
            case  Bit_RISINGEDGE:
                GPIOx->INTTYPESET = (Interrupt_ENABLE << GPIO_Pin_x);
                GPIOx->INTPOLSET  = (Interrupt_ENABLE << GPIO_Pin_x);
            break;
        }
    }
    else
    {
        GPIOx->INTENCLR = (Interrupt_ENABLE << GPIO_Pin_x);
    }
}

/**
  *
  * @brief: Clear the GPIO interrupt flag.
  *
  * @param: GPIOx, GPIO port to use; STAR provides only one GPIO port, so this parameter must be set to STAR_GPIO0.
  * @param: GPIO_Pin_x, GPIO pin to use; range: GPIO_Pin_0 to GPIO_Pin_31.
  * 
  * @retVal: void
  */
void GPIO_Interrupt_Clear(GPIO_TypeDef *GPIOx,uint16_t GPIO_Pin_x)
{
	
	assert_param(IS_GET_GPIO_PIN(GPIO_Pin_x));
	
	GPIOx->INTCLEAR = ( 1 << GPIO_Pin_x );
}




