#include "STAR.h"
#include "STAR_rcc.h"
#include "STAR_watchdog.h"

/**
  *
  * @brief: Initialize the Watchdog to its default configuration.
  * 
  * @retVal: void
  */
void WatchDog_DeInit(void)
{
	RCC_APBPeriphReset_Ctr(RCC_APBPeriph_Wdog, ENABLE);
	RCC_APBPeriphReset_Ctr(RCC_APBPeriph_Wdog, DISABLE);
}

/**
  *
  * @brief: Set the WatchDog counter value.
  *
  * @param: counter, counter value to set.
  * 
  * @retVal: void
  */
void WatchDog_Set_Counter(uint32_t counter)
{
	STAR_WATCHDOG->WDOGLOAD = counter;
}

/**
  *
  * @brief: Read the current WatchDog counter value.
  * 
  * @retVal: wdogvalue, current WatchDog counter value read.
  */
uint32_t WatchDog_Get_CurrentCounter(void)
{
	return STAR_WATCHDOG->WDOGVALUE; 
	
}

/**
  *
  * @brief: Configure the WatchDog.
  *
  * @param: rsten, whether to enable WatchDog reset output; when enabled, failure to service the watchdog causes a system reset;
  *					Valid values: WDG_RST_Output_Enable - enable; WDG_RST_Output_Disable - disable.
  * @param: conuter_int_en, whether to enable the WatchDog counter and interrupt; the WatchDog counter must be enabled for WatchDog to operate.
  *					Valid values: WDG_CNT_INT_Enable - enable; WDG_CNT_INT_Disable - disable.
  * 
  * @retVal: void
  */
void WatchDog_Config(uint8_t rsten, uint8_t conuter_int_en)
{
	uint32_t tmpval;
	
	assert_param(IS_WDG_RST_Output(rsten)); 
	assert_param(IS_WDG_CNT_INT(conuter_int_en));
	
	tmpval = STAR_WATCHDOG->WDOGCONTROL;
	tmpval &= 0xfffffffc;
	tmpval |= (rsten|conuter_int_en);
	
	STAR_WATCHDOG->WDOGCONTROL = tmpval;
}

/**
  *
  * @brief: Clear the WatchDog interrupt.
  * 
  * @retVal: void
  */
void WatchDog_Interrupt_Clear(void)
{
	WatchDog_Unlock();
	STAR_WATCHDOG->WDOGINTCLR = Watchdog_INTCLR_Msk;
	WatchDog_Lock();
}

/**
  *
  * @brief: Lock the WatchDog, disallowing write access to WatchDog registers.
  * 
  * @retVal: void
  */
void WatchDog_Lock(void)
{
	STAR_WATCHDOG->WDOGLOCK = 0;
}

/**
  *
  * @brief: Unlock the WatchDog, allowing write access to WatchDog registers.
  * 
  * @retVal: void
  */
void WatchDog_Unlock(void)
{
	STAR_WATCHDOG->WDOGLOCK = 0x1ACCE551;
}

/**
  *
  * @brief: Read the WatchDog interrupt status.
  * 
  * @retVal: Status; SET - WatchDog interrupt occurred; RESET - WatchDog interrupt did not occur.
  */      
ITStatus WatchDog_InterruptStatus_Get(void)
{
	if(STAR_WATCHDOG->WDOGMIS&0x01)
	{
		return SET;
	}
	else
	{
		return RESET;
	}
}
