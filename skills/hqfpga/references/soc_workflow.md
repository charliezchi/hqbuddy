<!-- 来源：XIST_CM3_Demo / XIST_STAR_Demo / SK7Z-80 STAR Demo 官方例程盘点 +
     hqbuddy 3.74.0 统一 SoC -soc 工作流 -->

# SoC（FPGA + ARM 软核）统一 CLI 工作流

hqbuddy 3.74.0 起所有 SoC 功能统一走 `hqbuddy -soc <subcommand>`；普通 FPGA 工程继续使用 `-native` / `-build` / `-flow` 等独立命令。固件工具链仅使用 GCC（ARM：`arm-none-eabi-gcc`，Tiny_SoC：RISC-V GCC + GNU Make），不包含任何 Keil 探测、注册表访问或旧 IDE 构建分支。

| 目标 ID | 器件 / 内核 | 系列 | 3.74.0 已验证边界 |
|---|---|---|---|
| `sa5z30` | SA5Z-30 / Cortex-M3 / cm3 | SEAL | 内置预设 19 个（`ex4_uart` 已适配 GCC）；`build fpga\|mcu\|all`；`merge`（板型 `SA30K`） |
| `sa5z50` | SA5Z-50 / Cortex-M33 STAR / star | SEAL | 内置预设 20 个（`ex4_uart` 已适配 GCC）；`build fpga\|mcu\|all`；`merge`（板型 `SA50K`） |
| `sk7z80` | SK7Z-80 / Cortex-M33 STAR | SHARK | 从所选 HqFpga 安装的 `SK7Z-80_XIST_STAR_demo_*.zip` 导入（或 `--demo`）；`ex4_uart` 已适配 GCC；`build mcu`；加密 `xsSTAR.vp` 模型 `sim --mode smoke`；通用 IROM/UART 固件预载仍受 `PRELOAD_UNAVAILABLE` 门控，仅精确匹配已核验 SHA-256 的模型在能力报告中提供片内 16 KiB SRAM0 的 `public_sram_bist` 探针能力（不开放 CLI 任意 BIN）。FPGA 实现/合并/下载未开放返回 `UNSUPPORTED`；不继承 SA50K 参数 |
| `tinysoc` | 智多晶 RISC-V 软核（Seal 5000 全系 + SL2S-22E/25E/SL2S-25E/SL2D-25E） | SEALION/SEAL | `new`、`build mcu\|all`、`bin`、`fw`、`sim`、`ocd`、`boardtest`；不使用 ARM cable 合并 |

> 注意：SA5Z-50 与 SK7Z-80 都是 Cortex-M33 STAR，但属于不同器件系列/封装/位流与板型，**不得互相推断或复用**；两者通过同一目标能力表按完整 DIE 前缀（`SA5Z-50` / `SK7Z-80`）绑定不同目标，Tiny_SoC 按清单与 IP 类型判别。

## 1. 全 CLI 链路

```bat
:: 查看目标/预设来源与能力（available / needs-import / missing-source）
hqbuddy -soc list [--target ID] [--json]

:: 工具链检测/安装（纯 Python，托管到 %APPDATA%\hqbuddy\toolchains，无需改 PATH）
hqbuddy -soc setup all
hqbuddy -soc setup all --install
hqbuddy -soc setup all --install --offline D:\SocPackages

:: 可选预检；build/sim 自动执行同一检查，无需提前 doctor
hqbuddy -soc doctor --target sa5z50 --for mcu --json
hqbuddy -soc doctor --project demo80 --for smoke --json

:: 创建工程（拒绝覆盖同名目录；写 soc.json 相对路径清单；校验 IP/约束/启动/CMSIS）
hqbuddy -soc new demo30 --target sa5z30 --preset ex4_uart
hqbuddy -soc new demo50 --target sa5z50 --preset ex4_uart
hqbuddy -soc new demo80 --target sk7z80 --preset ex4_uart [--demo <SK7Z-80 zip>]

:: 固件 / 全链（build all 顺序 FPGA → MCU → 单次 merge；单阶段只生成自身产物）
hqbuddy -soc build mcu --project demo50 --json
hqbuddy -soc build fpga --project demo50 --json
hqbuddy -soc build all --project demo50 --json
hqbuddy -soc status --project demo50 --json

:: 合并：自动只消费新鲜且摘要匹配的阶段产物；手工输入必须成对并明确目标，标记 external，无隐式下载
hqbuddy -soc merge --project demo30 --json
hqbuddy -soc merge --project demo30 --fpga a.bin --fw b.bin -o out.bin --remap 000 --json

:: SK7Z-80 官方加密模型冒烟（默认 201us；Tiny_SoC 网表仿真兼容 --mode firmware --expect）
hqbuddy -soc sim --project demo80 --mode smoke --time 201us --timeout 300 --json
hqbuddy -soc sim --project demo80 --mode firmware --fw "%fw%" --expect "UART demo ready" --time 20ms --timeout 1800 --json

:: Tiny_SoC
hqbuddy -soc new demo --target tinysoc --device SL2S-25E --ram-size 65536 --uart0 [--gpio --plic ...] [--prj existing.hqprj]
hqbuddy -soc build all --project demo --json
hqbuddy -soc bin fw.bin -o rom --ram-size 65536
hqbuddy -soc fw --project demo --ram-size 65536
hqbuddy -soc sim --project demo --mode firmware --tb tb.v --expect "Hello TinySoC!" --time 2ms --json
hqbuddy -soc ocd
hqbuddy -soc boardtest --detect
hqbuddy -soc boardtest --loopback --device SA5T-100-D0A2 [--download]
```

## 1.1 旧入口迁移（3.74.0 起删除，无别名）

| 旧命令 | 新命令 |
|---|---|
| `-list_soc` | `hqbuddy -soc list` |
| `-new_soc NAME [-core cm3\|star] [-preset P]` | `hqbuddy -soc new NAME --target sa5z30\|sa5z50\|sk7z80 --preset P` |
| `-mcu_build [-p UVPROJX]` | `hqbuddy -soc build mcu --project <工程目录>`（仅 GCC） |
| `-merge_bin A B [-o OUT] [-model SA30K\|SA50K] [-remap R]` | `hqbuddy -soc merge --project <工程目录>` 或 `hqbuddy -soc merge --fpga A --fw B --target sa5z30\|sa5z50 [-o OUT] [--remap R]` |
| `-tinysoc new ...` | `hqbuddy -soc new ... --target tinysoc` |
| `-tinysoc bin\|fw\|sim\|list\|ocd\|boardtest ...` | `hqbuddy -soc bin\|fw\|sim\|ocd\|boardtest ... --project <工程目录>`；`list` → `-soc list --target tinysoc` |

旧命令现在按未知命令非零退出。旧工程只读发现，不运行旧脚本；在副本中补齐 GCC 脚手架后再迁移。

## 2. 通用契约（R02/R03/R04）

- 退出码：`0` 成功、`2` 参数/项目错误、`3` 缺环境或能力不可用、`4` 工具/产物失败、`5` 仿真断言/期望不符、`6` 超时。人读输出为英文并保留 `Error:`/`Warning:`/`[FAIL]`/`[ ok ]`/`[skip]` 等锚点；`--json` 模式 stdout 只输出单个 UTF-8 对象，包含 `schema=1`、`command`、`target`、`mode`、`ok`、`exit_code`、`code`、`stage`、`message`、`tools`、`artifacts`、`warnings`、`log`、`next`（失败同样遵守）。
- 工程根目录 `soc.json`：`{"schema":1,"target":"...","preset":"...","fpga":"相对路径","mcu":"MCU_Prj",...}`；可从根或任意子目录调用，移动整个工程仍可用。显式 `--project` 可指向根目录或清单；否则从 cwd 向上取最近项目。
- 旧版 SoC 布局（无 `soc.json`）只读发现：`FPGA_Prj/hq_prj/*.hqprj` 与 `FPGA_Prj/*.hqprj`（SA5Z 嵌套布局 / SK7Z 根布局），核对 `MCU_Prj`、DIE、IP 与清单；多候选、越界、未知 schema、DIE 冲突一律列出原因并返回 2，不按时间猜测、不自动改旧工程。无 Makefile 的旧工程 `build mcu` 返回 `PROJECT_NOT_ADAPTED`（不会运行旧脚本）；在副本中补齐 GCC 脚手架后可构建。
- 工具解析优先级：`config.json` 显式路径（`arm_gcc`/`riscv_gcc`/`make_path`/`modelsim`/`openocd`，用 `hqbuddy -cfg show` 查看配置状态或 `-cfg edit` 修改，失效报错并指出键名，不静默回退）→ 已验证托管版本 `%APPDATA%\hqbuddy\toolchains\<组件>\<版本>` → 外部 PATH（排除当前工程/CWD 同名程序陷阱）。仅在子进程局部环境设置 PATH/CC/OBJCOPY，不修改全局环境。
- 阶段产物一致性：记录源码/头文件/链接脚本/约束/IP/配置/工具版本摘要、命令、退出码、时间、日志与输出摘要到工程 `.hqbuddy/`；不按 mtime 猜最新 BIN，工具返回 0 但未产生预期新产物判失败；任一输入变化使对应阶段及下游合并失效并拒绝旧位流；失败保留上次成功产物并在 `status` 区分最近失败；同项目写锁、不同项目并行、超时返回 6 并可恢复重跑；合并隔离工作目录与输入副本，报告输出越界拒绝、不移动外部文件，成功后原子发布到 `<工程名>_merged.bin`。
- 不默认下载/烧写：`-soc merge` 无下载选项；Tiny_SoC `boardtest --loopback` 仅在显式 `--download` 时调用 cable 下载。

## 3. 预设与工程结构

- `sa5z30`/`sa5z50` 预设来自仓库内置 `templates/soc/presets/{cm3,star}/<preset>`，CMSIS 库去重还原自 `templates/soc/lib/<core>/Lib`；`new` 过滤旧 IDE/MDK/批处理/生成物，改好 `PROJ_NAME`、校准时间戳、保持 `$WORK_DIR$` 相对引用，并写入能力标签 `gcc_supported`。
- 当前仅 `ex4_uart` 标记为 GCC supported（三 ARM 目标各 1 个）；其余内置预设（cm3 18 个、star 19 个）保留可创建但 `gcc_supported=false`，`build mcu` 精确返回 `PROJECT_NOT_ADAPTED`，不宣称全量适配。
- `sk7z80` 导入仅提取官方 ZIP 中 `ex4_uart` 白名单文件（FPGA_Prj + MCU_Prj/User|Lib），拒绝绝对路径/`..`/链接/大小写碰撞/异常膨胀/旧 hook，过滤 MDK/脚本/生成物；manifest 记录来源版本名、SHA-256、导入器版本与选中文件数。
- 典型 SA5Z 工程：

```
demo50/
├── soc.json                       # schema=1 相对路径清单（fpga/mcu/device/gcc_supported/source）
├── FPGA_Prj/hq_prj/
│   ├── demo50.hqprj               # PROJ_NAME 已改名、时间戳校准
│   ├── constrain/50k_uart.sdc/.upc
│   ├── rtl/top/demo_top.v + rtl/include/inc_demo.v
│   └── ipcore_dir/STAR_Processor/ # 内核 IP（cortexM3 套件为 ipcore_dir/cortexM3/）
└── MCU_Prj/
    ├── Makefile / linker.ld / startup_gcc.s / syscalls_gcc.c
    ├── build/                     # fw.elf / fw.bin / fw.map（构建产物，不提交）
    ├── Lib/CMSIS/                 # CMSIS 标准库
    └── User/main.c + uart.c/h
```

SK7Z 工程布局为 `FPGA_Prj/<name>.hqprj`（`rtl/`、`constraint/`、`ipcore_dir/STAR_Processor/xsIP_STAR_Processor.v` 同级）+ `MCU_Prj/`；导入后自动注入 `templates/soc/gcc/sk7z80/` 脚手架并补充 `cmsis_gcc.h`。

## 4. GCC 构建要点（三 ARM 目标）

- CPU：sa5z30 `-mcpu=cortex-m3 -mthumb -mfloat-abi=soft`；sa5z50/sk7z80 `-mcpu=cortex-m33 -mthumb -mfloat-abi=soft`（soft ABI，无硬浮点参数标签）。
- 内存布局（链接脚本与固件校验共用）：sa5z30 IROM `0x00000000/0x40000`、IRAM `0x20000000/0x20000`；sa5z50/sk7z80 IROM `0x00000000/0x200000`、IRAM `0x20000000/0x20000`；初始 MSP 为栈顶 `0x20020000`（允许等于 RAM 上界，8 字节对齐），保留 8 KiB 主栈，堆上限 `__heap_limit` 低于栈底。
- GNU 汇编向量表 `.isr_vector` 置于 FLASH 起始，顺序对齐器件 IRQn：cm3/star 的 `UART0_IRQn=0`（`UART0_Handler`）；SK7Z 的 `EXT2_IRQn=53`（`EXT2_Handler`）；`__VECTOR_TABLE`/`__Vectors` 同时定义（CMSIS GCC 宏映射到 `__Vectors`）。`Reset_Handler` 搬移 `.data`、清零 `.bss`、调用 `SystemInit` 与 `main`。
- `.data` LMA 在 FLASH、VMA 在 RAM；`.ARM.exidx` 显式收进 FLASH；`_write()` 用 UartPutc 重定向 newlib 输出（cm3/star），SK7Z 模板使用自带 printf/stdlib 并以 `-nostdlib -lgcc` 链接。
- 器件宏：cm3 无需额外宏；star `-DBLOCK_SIM -D__DSP_PRESENT -DARMCM33_DSP_FP_TZ`；sk7z80 `-DARMCM33_DSP_FP_TZ`。CMSIS Core 的 GCC 兼容头 `cmsis_gcc.h` 取自 CMSIS_5 5.6.0（Apache-2.0）并随 `templates/soc/lib/star` 与 sk7z80 脚手架分发。
- Makefile 使用 `CC ?=`/`OBJCOPY ?=`，hqbuddy 调用 `make -B CC=<完整路径> OBJCOPY=<完整路径> all`，产物固定 `build/fw.elf`、`build/fw.bin`、`build/fw.map`；`-B` 强制真实重建，避免依赖退出码或旧产物。

## 5. STAR 加密模型仿真与预载限制

- 仅允许所选 HqFpga 官方安装树 `build/common/sim/verilog/XIST/shark/xsSTAR.vp`（加密 P1735 模型）与 `hqbuddy -simlib` 严格编译的 `XiST_SHARK` 库（或从同版本官方包复制到独立工作目录的完整预编译库）；禁止查找/读取/回退明文核心、`--core-rtl` 为未知参数、工程内同名模型/工作库单元被拒绝。
- 仿真在独立临时目录复制包装器并仅对单实例做精确适配：`STAR u_star (` → `xsSTAR u_star (`，按模型公开端口补齐 `DONE_GWE=1`、`SRAMTEST=0`、`power_enable/power_enable1..3=1`；保持原有连接、参数、注释与其他实例不变；重复实例/端口冲突/未知签名/已适配幂等均有校验；原包装器摘要保持不变。
- 内置 TB：40 ns（25 MHz）时钟，复位 200 ns 后释放，例化 `xsGSR/xsPWR`，`uart_trace.txt` 记录带时间戳的 TX 四态变化，`SIM_DONE` 记录结束；默认 `201us`、`--time` 带单位正值、`--timeout` 正整数秒；`+notimingchecks` 仅用于本功能 smoke 并明确 `timing_checked=false`。逐步检查 `vlib/vlog/vopt/vsim` 退出码与 transcript Error/Fatal（即使退出码 0 也失败），保留并分类警告。smoke 仅报告 `smoke_pass=true, firmware_verified=false`，要求复位已释放、时钟边沿>0、达到指定时间、本次结束标记有效且终点 TX 为 0/1。自定义 `--tb` 必须遵循 `tb_star` 顶层与 `uart_trace.txt`/`SIM_DONE` 监测协议。
- `--mode firmware` 首先校验原始 BIN（拒绝文本 HEX、空/越界、MSP 对齐与 IRAM 范围、Thumb 复位向量与代码范围），UART 解码器按真实波特率（默认读包装器 `UART0_BR`，115200）从波形边沿在起始/数据/停止位中心采样 8N1，拒绝 X/Z、坏停止位、不完整帧，期望文本必须连续匹配解码字节而非日志文本。官方加密模型通用的 IROM `0x0/2MiB` 与 `IRAM 0x20000000/128KiB` 预载/映射仍无公开接口可证明，因此有效固件命令返回 `code=PRELOAD_UNAVAILABLE`（exit 3，`next` 指向 smoke），**不会降级为 smoke 成功**；正向固件执行仍标记为 BLOCKED，待厂商提供公开受支持的内存初始化接口与 IROM `0x0/2MiB`、IRAM `0x20000000/128KiB` 映射/读回说明。
- 模型能力报告：`preload_capability` 的 `public_sram_bist` 仅当 `xsSTAR.vp` SHA-256 精确匹配已核验值 `dd419666b2a3918d9122739f9af1465e51c1d3a0db9fc74aa19010c499924364` 时为 `available=true`，限定公开 BIST 引脚（`DATARAM_BIST`、`BIST_CLK_CIB`、`RAM_CEBM`、`RAM_WEBM`、`RAM_AM`、`RAM_DM`、`RAM_BWEBM`、`RAM_Q`）对片内 16 KiB SRAM0 的专用测试环境探针；未知/缺失/不可读/内容变化必须为 `false`。已验证的 CPU SRAM 探针还需将 Q-channel/retention 输入置为非激活高电平并配置公开 SRAM 启动向量；这只是专用环境实验，不开放 CLI 任意 BIN，也不适用于其他模型版本。
- 仿真宏/检查边界：`hqbuddy -soc sim --mode smoke` 的 `+notimingchecks` 仅限既有功能 smoke，真实固件/功能验收不要加 `+notimingchecks` 或关闭外部模型时序/协议检查。精确核验模型的功能仿真可按模型头文件在 `+define+SIM` 外使用 `+define+TSMC_CM_UNIT_DELAY`，避免零延迟 RTL 与内部 SRAM 模型 1 ps hold 检查的伪失败；该功能宏仅限该精确模型功能验证，不泛化到其他版本，不能替代 SDF/时序签核。
- 同名原语冲突与私有库隔离：手工把 `shark` 目录全部文件（含受保护的 `xsMIPI_CTRL.v`）用 `-sv`/通配混编到同一私有库可能触发 `vlib-2070` 覆盖独立 `xsDFFSA_K1R1`，导致 GSR 释放后 FF 为 X；核对 `vlog` 覆盖告警、`vdir` 实际单元与 `Loading` 行。复制预编译库到独立目录时使用只映射 `work` 与所需库的私有 `modelsim.ini`（无全局 `others`），不改安装树/全局映射。真实 SRAM 固件用 `volatile`、关闭缓存绕过、结果写后 `DSB/ISB`，并独立核对 BIST 零差异、校准、AXI 事务、签名与外部模型零错误。

## 6. 修改与常见操作

- 改用户 RTL：编辑 `demo_top.v`（或 `-add` 登记/`-refresh_time` 校准时间戳）后 `hqbuddy -soc build fpga --project <DIR>`；改约束后需重建 FPGA 才能 `merge`，旧位流会被拒绝。
- 改 MCU 代码：编辑 `MCU_Prj/User/*.c` 后 `hqbuddy -soc build mcu --project <DIR>`，再 `hqbuddy -soc status` / `hqbuddy -soc merge`；修改头文件/链接脚本/工具版本会按摘要传播失效。
- 改管脚：编辑 `constrain/*.upc`（`phycst.pin.set {NET} PIN -attr "IO_TYPE=..."`）；`-soc doctor --for fpga/merge` 检查实现/cable 工具，普通 `-doctor` 仍可检查引脚预检/授权等。
- 换内核 IP 配置：ARM STAR/cortexM3 内核 IP 的静默再生成仍不受厂商 `CM33_Creator` 支持，需按其 `--modify <hqip>` GUI 流程生成并核对新端口；Tiny_SoC `.hqip` 修改外设开关或固件后可用 `-soc fw`/`build all` 重生成网表。
- 旧工程先在副本中补齐 GCC Makefile、启动文件和链接脚本，再执行 `hqbuddy -soc build mcu` 验证迁移。
