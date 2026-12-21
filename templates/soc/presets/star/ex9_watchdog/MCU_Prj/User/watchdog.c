#include "STAR_gpio.h"
#include "STAR.h"
#include "STAR_watchdog.h"
#include "watchdog.h"


/*Watchdog initialization*/
void watchdog_init(void)
{
	WatchDog_DeInit();
	
	WatchDog_Unlock();	//Unlock watchdog
	WatchDog_Set_Counter(50000000);	//Set watchdog load value to 50000000 (must feed within 2s, PCLK=25M)
	WatchDog_Config(WDG_RST_Output_Enable,WDG_CNT_INT_Enable);	//Enable watchdog reset output and counter interrupt
	WatchDog_Lock();	//Lock watchdog
}

/*Watchdog interrupt service routine*/
void NMI_Handler(void)
{
	/*LED2 on/off control*/
	GPIO_TogglePin(STAR_GPIO0, GPIO_Pin_0);	
	//WatchDog_Interrupt_Clear();	//Clear interrupt---if a system reset is needed, do not clear the interrupt; a system reset occurs after the interrupt is generated
}

/*Watchdog feed function*/
void watchdog_feed(uint32_t reload)
{
	WatchDog_Unlock();
	WatchDog_Set_Counter(reload); //Write the reload value again to feed the watchdog
	WatchDog_Lock();
}

void watchdog_test(void)
{
	uint32_t loadnum;
	watchdog_init();
	
	while(1)
	{
		loadnum=WatchDog_Get_CurrentCounter(); //Get the current watchdog counter value; if it is close to 0, feed the watchdog again before it reaches 0, otherwise a reset occurs
		if(loadnum<500)
		{		
			//watchdog_feed(50000000);	//Feed watchdog; otherwise a reset occurs
		}
	}	
}



