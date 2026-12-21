#ifndef __STAR_TIMER_H
#define __STAR_TIMER_H

#ifdef __cplusplus
 extern "C" {
#endif

#include "STAR.h"


/** 
  * @brief  TIM Time Base Init structure definition
  * @note   This structure is used with all TIMx except for TIM6 and TIM7.    
  */

typedef struct
{
    uint8_t		TIM_InterruptEnable;		//Interrupt enable, refer to TIM_InterruptEnable_Type for allowed values
	uint8_t		TIM_SelExtInputAsClk;		//Select external input as clock, refer to TIM_SelExtInputAsClk_Type for allowed values
	uint8_t		TIM_SelExtInputAsEn;		//Select external input as enable, refer to TIM_SelExtInputAsEn_Type for allowed values
    uint32_t 	TIM_Value;					//Initial load value
    uint32_t 	TIM_Reload;   				//Reload value after the counter reaches 0   
} TIM_InitTypeDef;  

/** @defgroup TIM_Exported_constants 
  * @{
  */

#define IS_TIM_ALL_PERIPH(PERIPH)  (((PERIPH) == STAR_TIMER0 ) ||((PERIPH) == STAR_TIMER1))

#define TIM_ENABLE_SET			((uint8_t)0x01)

#define TIM_CTR_INIT_MASK		((uint8_t)0xF0)


/** @defgroup TIM_InterruptEnable_Type
  * @{
  */ 

#define TIM_Interrupt_Enable	((uint8_t)0x08)
#define TIM_Interrupt_Disable	((uint8_t)0x00)

#define IS_TIM_INT_ENABLE(ENABLE) ((ENABLE ==TIM_Interrupt_Enable )||(ENABLE ==TIM_Interrupt_Disable )) 

/**
  * @}
  */

  
/** @defgroup TIM_SelExtInputAsClk_Type
  * @{
  */ 

#define TIM_Sel_ExtInputAsClk		((uint8_t)0x04)
#define TIM_Sel_PclkAsClk			((uint8_t)0x00)

#define IS_TIM_SEL_EXTINPUT_AS_CLK(SEL) (((SEL) ==TIM_Sel_ExtInputAsClk )||((SEL) ==TIM_Sel_PclkAsClk )) 

/**
  * @}
  */



/** @defgroup TIM_SelExtInputAsEn_Type
  * @{
  */ 

#define TIM_Sel_ExtInputAsEn		((uint8_t)0x02)
#define TIM_Sel_SoftSetAsEn			((uint8_t)0x00)

#define IS_TIM_SEL_EXTINPUT_AS_En(En) (((En) ==TIM_Sel_ExtInputAsEn )||((En) ==TIM_Sel_SoftSetAsEn )) 

/**
  * @}
  */
  

/** @defgroup TIM_Exported_Functions
  * @{
  */
void TIM_DeInit(TIMER_TypeDef* TIMERx);
void TIM_Init(TIMER_TypeDef* TIMERx, TIM_InitTypeDef* TIM_InitStruct);
void TIM_Enable(TIMER_TypeDef* TIMERx,FunctionalState NewState);
ITStatus TIM_InterruptStatus_Get(TIMER_TypeDef* TIMERx);
void TIM_InterruptFlag_Clear(TIMER_TypeDef* TIMERx);

/**
  * @}
  */

#ifdef __cplusplus
}
#endif

#endif /* __STAR_TIMER_H */

