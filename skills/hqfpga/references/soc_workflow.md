<!-- 来源：XIST_CM3_Demo_2026_0805 / XIST_STAR_Demo_2026_0805 官方例程套件盘点 +
     hqbuddy SoC 工作流指令（-new_soc/-list_soc/-build/-mcu_build/-merge_bin） -->

# SoC（FPGA + ARM 软核）全 CLI 工作流

SA5Z 系列 SoC 器件在 FPGA 逻辑中内嵌 ARM 内核：**SA5Z-30 = Cortex-M3（core: cm3，板型 SA30K）**，**SA5Z-50 = Cortex-M33（core: star，板型 SA50K）**。开发=两件事：FPGA 侧逻辑（内核 IP 例化 + 用户 RTL）+ MCU 侧固件（CMSIS 标准库 + main.c），烧写时两边的 bin 合并为一个镜像。

## 全 CLI 链路（无 GUI，agent 可直接执行）

```bat
hqbuddy -list_soc                                # 看有哪些预设
hqbuddy -new_soc my_app -core cm3 -preset ex4_uart   # 生成完整工程树
cd my_app\FPGA_Prj\hq_prj
hqbuddy -build                                   # SoC 自动合并从 hq_tcl/my_app.bin 取位流
hqbuddy -mcu_build                               # Keil 无人值守编译（工程根目录跑）
                                                 #   编译后自动 merge 出 my_app_merged.bin
hqbuddy -dl -f my_app\FPGA_Prj\hq_prj\my_app_merged.bin          # 下载到板
```

手动合并（不编译 MCU 时）：`hqbuddy -merge_bin <fpga.bin> <mcu.bin> [-o out.bin] [-model SA30K|SA50K] [-remap 000] [-dl]`。
注意：mcu_build 后自动执行的 merge 是**合并但不下板**；`mergeBinFileAndProgram.bat -dl` 或上面 `-dl` 才真正下载。
SoC 自动合并依赖 `hq_tcl/` 中的位流，保留 `-build`。普通 FPGA 实现优先 Native。若使用 Native 生成 SoC 位流，手动 `-merge_bin` 时明确指定 hq_run 中实际生成的文件。
-merge_bin 实际支持 `[-remap <3位>]`（README 有载）；mcu_build 自动合并时底层合并工具会回显一个错误的 output 文件名，以 hqbuddy 打印的 `Merged image:` 为准（R28 实测）。
预设名以 `-list_soc` 实时输出为准（R28 已统一两族命名：ex9_watchdog、ex15_ext_int）。

## MCU 固件用 GCC 编译（免 Keil）

config.json 加 `"mcu_toolchain": "gcc"` 后，`-mcu_build [MCU_Prj_dir...]` 改走 GCC：
在 `MCU_Prj/` 跑 `make`（make 自动探测 PATH 或 `C:\msys64\usr\bin\make.exe`），产物约定为
`MCU_Prj/build/*.bin`，成功后自动与同级最新 FPGA bin 合并（cable merge，**只合并不下板**；
型号从 .hqprj 的 `DIE=` 推断 SA30K/SA50K）。工具链自动探测顺序：config 的 `"arm_gcc"` bin
目录 → PATH → `~/tools/arm-gnu-toolchain-*/bin`。

GCC 工程要件（sa5z50_eth_soc 的 MCU_Prj 是参考实现）：
- `Makefile`：`-mcpu=cortex-m33 -mthumb -mfloat-abi=soft`，定义必须含 Keil uvprojx
  `<Device>` 同名宏（如 `-DARMCM33_DSP_FP_TZ`，Keil 会自动定义它，GCC 要手动补）
- 链接脚本：内存布局抄 uvprojx Cpu 标签（IRAM/IROM）；nosys 的 `_sbrk` 需要脚本里定义
  `end`/`_end` 符号（堆起点）；`.ARM.exidx` 要显式收进 ROM，否则与 .data 的 LMA 重叠
- GCC 启动文件：注意 CMSIS 包 `Source/GCC/startup_ARMCM33.s` 可能**名不副实仍是 armasm
  语法**（STAR 包就是这样），要用 GNU as 语法自写（向量表顺序严格对齐 STAR.h 的 IRQn）
- printf retarget：Keil 用 `fputc(FILE*)`，GCC/newlib 加 `_write()` 桩即可
- 模板 CMSIS Core 只带 `cmsis_armclang.h`；GCC 需要 `cmsis_gcc.h`（CMSIS_5 上游下载，5.4.2 可用）

## 生成工程的结构（-new_soc）

```
my_app/
├── FPGA_Prj/hq_prj/
│   ├── my_app.hqprj              # 工程文件（PROJ_NAME 已改为 my_app，时间戳已校准）
│   ├── constrain/30k_uart.sdc    # 时序约束（25MHz 时钟）
│   ├── constrain/30k_uart.upc    # 物理约束=管脚分配（含板级备选管脚注释库）
│   ├── rtl/top/demo_top.v        # 顶层：例化内核 IP + 接时钟/复位/LED
│   ├── rtl/include/inc_demo.v    # 参数宏
│   └── ipcore_dir/cortexM3/      # 内核 IP：xsIP_cortexM3.hqip(配置)+.v(wrapper)
│       └── STAR 套件为 ipcore_dir/STAR_Processor/
└── MCU_Prj/
    ├── Lib/CMSIS/                # 标准外设库（类 STM32 StdPeriph，已由 hqbuddy 去重还原）
    ├── MDK/CM3.uvprojx           # Keil 工程（相对路径，可移植；AfterBuild 自动 merge）
    │   └── mergeBinFileAndProgram.bat   # hqbuddy 版合并脚本（无硬编码路径）
    └── User/main.c + uart.c/h    # 用户代码（随 preset 不同）
```

## 预设（presets）

来自官方 Demo 套件的轻量例程（巨型例程 lwip/mqtt/FreeRTOS/bootloader/DDR/CAN 未内置，需要时手动拷贝 Demo 目录）。常用预设：

| 预设 | 内容 | MCU 侧要点 |
|---|---|---|
| ex1_led_systick | 点灯 + SysTick | gpio/systick 初始化模板 |
| ex2_key / ex3_gpio_int | 按键 / GPIO 中断 | EXTI 中断写法 |
| ex4_uart | 串口收发（printf 重定向） | uart.c + CM3_retarget |
| ex5_i2c / ex6_adc / ex7_timer / ex8_dual_timer / ex9_watchdog | I2C/ADC/定时器/看门狗 | 对应外设驱动用法 |
| ex10_spi / ex12_dma | SPI / DMA | |
| ex14_uart_pll | 串口 + PLL 改频 | rcc 时钟树配置 |
| ex11/13/16/17/18/19 | AHB/APB/AXI-Lite 总线扩展 | **自定义外设挂总线模板**（rtl/common 有 slave 样例） |

每个预设自带匹配的 IP 配置（内核哪些外设使能）、约束和用户代码——**选对预设比改配置省事**。

## 常用修改操作

- **改用户逻辑**：编辑 `rtl/top/demo_top.v` 后在 hq_prj 目录 `hqbuddy -add rtl/xxx.v` 登记新源文件（或 `-refresh_time` 校准时间戳），再 `-build`
- **改 MCU 代码**：编辑 `MCU_Prj/User/main.c`，在工程根目录 `hqbuddy -mcu_build`
- **改管脚**：编辑 `constrain/*.upc`（格式：`phycst.pin.set {NET} PIN -attr "IO_TYPE=LVCMOS33 PULLMODE=NONE"`，备选管脚在注释里）；改完需 `-refresh_time`
- **改内核外设使能**：编辑 `ipcore_dir/cortexM3/xsIP_cortexM3.hqip`（INI 风格）后 `-update_ip` 再生成网表，再 `-build`。
  **注意：`-update_ip` 只对 wrapper 在 FILE_SRC 中且同名的 IP 有效；SoC 预设的 CM33/STAR 内核（`ipcore_dir/STAR_Processor/`）走不通，必须按下节用 CM33_Creator 再生成**
- **换器件**：`hqbuddy -set_device`（30K↔50K 属不同 core 预设，建议直接换 preset 重新 -new_soc）

## CM33/STAR 内核 IP 再生成（开 AHB Master 等，实测 SA5Z-50）

`hqbuddy -ipgen` 和 `CM33_Creator.exe --gen/--ini_file` 静默模式均无法正确再生成 STAR_Processor
（`--ini_file` 不预载配置；`--gen` 无输出无文件）。唯一可靠路径是 GUI + 自动化：

1. 改 `ipcore_dir/STAR_Processor/xsIP_STAR_Processor.hqip`（INI 风格，如 `AHB_Master0_Enable:TRUE`、`AHB_M0_L:TRUE`）
2. 启动 GUI（**必须 `--modify` 指向 hqip 才能预载配置**）：
   ```
   CM33_Creator.exe --meta_xml <HQ>/build/ipcreator/sup_files/ipdepot/CM33/CM33/CM33.xml \
       --modify <工程>/ipcore_dir/STAR_Processor/xsIP_STAR_Processor.hqip \
       --hq_exe <HQ>/build/win_x64/bin/hqfpga.exe --lang chs \
       --output_dir <工程>/ipcore_dir/STAR_Processor
   ```
3. 在 GUI 点「确定」生成。注意弹窗「IP文件生成成功」是**假成功**：log 实际报
   `copy vlog file failed`，成品在 staging 目录 `%TEMP%\<随机名>\STAR_Processor.v`，
   需手工拷回覆盖 `ipcore_dir/STAR_Processor/xsIP_STAR_Processor.v`（核对新端口如 `CH0_M00_` 已出现）
4. GUI 自动化用 pywinauto（窗口 class_name=`mainWindow`，`--lang chs` 下按钮为「确定」）
5. 再 `hqbuddy -build`。若提示 hqip 器件与 DIE 不一致属非阻塞警告

## 器件与授权

- cm3 预设器件 `SA5Z-30-D1-8U213-C`（U213 封装）；star 预设 `SA5Z-50-D0-F484-*`（F484）
- `hqbuddy -cmd -e "license.query" -q` 可查授权覆盖的器件清单
- 合并镜像的 `-model` 参数是下载器板型：SA30K（cm3）/SA50K（star），不是器件名
