#include "CM3DS_gpio.h"
#include "CM3DS_MPS2.h"
#include "CM3DS_watchdog.h"
#include "watchdog.h"

/* Watchdog initialization */
void watchdog_init(void)
{
	WatchDog_DeInit();
	
	WatchDog_Unlock();	// Unlock the watchdog
	WatchDog_Set_Counter(50000000);	// Set watchdog load value to 50000000 (must feed within 2s, PCLK=25M)
	WatchDog_Config(WDG_RST_Output_Enable,WDG_CNT_INT_Enable);	// Enable the watchdog
	WatchDog_Lock();	// Lock the watchdog
}	

/* Watchdog interrupt service routine */
void NMI_Handler(void)
{
	// Toggle LED2
	GPIO_TogglePin(CM3DS_MPS2_GPIO0, GPIO_Pin_0);
	
	/* Note: when the watchdog counter reaches 0 it generates an interrupt and reloads; a reset occurs only after the counter reaches 0 again.
	  If the interrupt is cleared after it occurs, no reset will happen. */
	//WatchDog_Interrupt_Clear();	// Clear interrupt 
}

/* Watchdog feed function */
void wdog_feed(uint32_t reload)
{
	WatchDog_Unlock();
	WatchDog_Set_Counter(reload); // Reload the counter to feed the watchdog
	WatchDog_Lock();
}

void watchdog_test(void)
{
	uint32_t loadnum;
	
	watchdog_init();
	
	while(1)
	{
		loadnum=WatchDog_Get_CurrentCounter(); // Get the current watchdog counter value; feed the watchdog before it reaches 0, otherwise a reset occurs
		if( loadnum<500)
		{
			//wdog_feed(50000000);	// Feed the watchdog; a reset occurs if not fed
		}
	}	
}



