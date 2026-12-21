<!-- 来源：Tiny_SoC(RISC-V 软核)全流程参考；3.74.0 起入口统一为 hqbuddy -soc，
     实测定音基线 hqbuddy 3.45.0 + FT110826 及 3.74.0 + FT122026 复核。 -->

# Tiny_SoC IP（RISC-V 软核）嵌入式开发指南

Tiny_SoC = 32bit RISC-V（RV32-[I]，5 级流水，~1K LUT，~120MHz@Seal5000）+ JTAG 调试 + 可选外设，OnChipRAM 4KB~512KB 档位。**支持 Seal 5000 全系（SA5Z/SA5T，家族 token 命中，SA5Z-30/SA5T-100 已实测 ipgen 通过）+ Sealion 2000 的 SL2S-22E / SL2-25E / SL2S-25E / SL2D-25E**（不支持 SL2-12E/SL2-22E）。产品族命名对照见 `families.md`；手册 UG00034（ipdepot 内，`hqbuddy -ipdoc Tiny_SoC` 打开）。

**hqbuddy 入口：`hqbuddy -soc <subcommand> --project <工程目录>`**（`new --target tinysoc`、`build mcu|all`、`bin`、`fw`、`sim`、`ocd`、`boardtest`）；统一退出码/JSON 契约与工程清单见 `references/soc_workflow.md`。Tiny_SoC 与 ARM 目标共用 `-soc`，但按清单 `target=tinysoc` 与 IP 类型判别，不使用 ARM cable 合并。

## 1. 全流程（硬件侧→软件侧）

1. **创建工程**：`hqbuddy -soc new demo --target tinysoc --device SL2S-25E --ram-size 65536 --uart0 --gpio --plic`。
   - `--device` 支持短名（`SL2S-25E` 自动补全为 `SL2S-25E-8U213C`）或完整 `DIE-SPEEDPACKAGE-CONDITION` 型号；`--ram-size` 为合法档位 `4096 8192 16384 32768 65536 73728 81920 98304 131072 262144 524288`。
   - **器件→FPGA 家族自动解析（3.74.2 起）**：SA5Z/SA5T（Seal 5000）→ `FAMILY=SEAL`、仿真库 `XiST_SEAL`；SL2 系列（Sealion 2000）→ `FAMILY=SEALION`、仿真库 `XiST_SEALION`。解析优先查所选 HqFpga 的 `dv_list.xml` 器件库，未知/不支持（如 SHARK SL3/SK7Z）直接报错，不猜家族；`.hqprj`/`dv.setup`/`doctor`/网表导出/`-L` 全链一致。例如 `--device SA5Z-30-D1-8U213C` 生成 `FAMILY=SEAL`。
   - 外设开关：`--uart0/--uart1/--spi0/--spi1/--i2c0/--i2c1/--timer0/--timer1/--gpio/--plic/--clint/--usr-axi0/--usr-axi1/--apb0..4/--ddr-axi`（默认 uart0=TRUE，其余 FALSE；writing 到工程 `.hqip` 的 `USER_PORT_SEL.*`）。
   - 工程目录内含 `soc.json`、`MCU_Prj/{main.c,link.ld,Makefile}`、`FPGA_Prj/hq_prj/ipcore_dir/Tiny_SoC/xsIP_Tiny_SoC.hqip`、`FPGA_Prj/hq_prj/constrain/tinysoc.{sdc,upc}` 模板与 `hqprj`（TOP=xsIP_Tiny_SoC，FAMILY 按器件解析）。仅查看/创建无需 MCU 编译器。
   - **挂接既有工程**：加 `--prj <existing.hqprj>` 时，先在新工程暂存目录运行官方 `ipgen` 生成 `xsIP_Tiny_SoC.v`，发布后把网表与 `.hqip` 复制到既有工程 `ipcore_dir/Tiny_SoC/`、约束模板复制到 `constrain/`（不覆盖已有），并调用 `-add` 将网表以相对路径登记到既有 `.hqprj`。
2. **固件编译**：`hqbuddy -soc build mcu --project demo --json`。使用托管 RISC-V GCC（xPack `riscv-none-elf-gcc` 或官方 `toolchain.zip` 的 `riscv-none-embed-gcc`，实际前缀由探测决定）与共享 GNU Make；模板 `-march=rv32i -mabi=ilp32 -nostdlib -nostartfiles -O2`，链接到 OnChipRAM 基址 `0xF0000000`，产物 `MCU_Prj/build/fw.elf`、`fw.bin`（`-B` 强制重建）。工具链缺失时 `doctor --target tinysoc --for mcu` 与 `build mcu` 返回相同缺项/修复建议；不需要 ARM GCC、OpenOCD 或仿真器。
3. **固化固件并重生成 IP**：`hqbuddy -soc fw --project demo [fw.bin|fw.elf] [--ram-size N]`，或直接 `hqbuddy -soc build all --project demo`。`build all` 顺序固定为：固件（mcu）→ 四路切分写入 `.hqip` → `ipgen` 重生成网表（embed）→ FPGA 实现（fpga，脚本 `-build`）；禁止调用 ARM merge。`fw` 对固件超容量/空文件拒绝，失败回滚 `.hqip`/旧网表并保留上次成功状态（**ipgen 失败绝不会留下半写网表**）；`.hqip` 中 `BIN0..3_PATH` 一律写成纯正斜杠绝对路径。embed 成功记录同时保存固件摘要与 MCU 树输入摘要；MCU 源码变化后旧网表标记 `stale`，`sim --mode firmware` 拒绝验证并提示先重新固化。
4. **四路 BIN 独立切分**：`hqbuddy -soc bin fw.bin -o rom --ram-size 65536`（bin_regen 等价，不需要 HqFpga），格式见 §3。
5. **网表仿真**：`hqbuddy -soc sim --project demo --mode firmware --expect "Hello TinySoC!" --time 2ms --timeout 300 --json`（或 `--fw` 指定固件，会先固化）。流程：在临时目录用 HqFpga 重综合导出明文网表 `sim_plain.v`（可选 `--sdf`）→ ModelSim `vlib/vlog/vsim`（`-L` 按器件家族自动选择 `XiST_SEAL`/`XiST_SEALION`；使用独立运行目录与复制的本地 `modelsim.ini`，不修改工程/安装树）→ TB 内置 UART 帧解码 → 以 `UART RX decoded` 字节连续匹配 `--expect`，错期望返回退出码 5 `UART_MISMATCH`。`smoke` 模式禁止 `--fw/--expect`。默认固件模板输出 `Hello TinySoC!\r\nhqbuddy sim OK\r\n`。
   - **`--work` 只是指定工作根目录**（3.74.2 起）：每次仿真在其下创建独立 `sim_<时间戳>_<随机>` 运行目录，成功/失败/超时后清理该运行目录；**绝不删除或覆盖用户已有的 `work` 库、`modelsim.ini`、do 脚本或日志**，支持同根并发与重复运行。
   - **firmware_verified 的证据链**：仿真前后验证 MCU 树、固件 BIN、四路文件、IP 配置和网表摘要+ 本次仿真日志中仅 `UART RX decoded: 0xNN` 协议行进入解码、与 `--expect` 连续匹配 + 结果附 `firmware_evidence{fw_sha256, netlist_sha256}`。仅内置 TB 可确认固件验证。自定义 TB 仅报告匹配，日志保留在工程 .hqbuddy/logs/。升级到 3.74.3 后重新执行 fw 或 build all。
6. **在线调试**：`hqbuddy -soc ocd` 探测官方或配置 OpenOCD 并打印软 JTAG 指引（见 §6；官方 `openocd.zip` 解压到 `%APPDATA%\hqbuddy\toolchains\openocd-xist\<版本>\`）。
7. **板测封装**：`hqbuddy -soc boardtest --detect` 调用 `cable --detect_model` 并核对型号/封装；`--loopback --device <part> [--tx --rx --clk --model --port --baud --download]` 创建 `txd=rxd` 环回小工程、构建位流、**仅显式 `--download` 才调用 cable 下载**并做串口回显自检（缺 pyserial 仅警告）。验收仅用命令替身，不连接真实硬件。

## 2. .hqip 配置键（实测）

```ini
[General]
INPUT_PARAMS.RAM_SIZE=65536       # 4KB~512KB 共 11 档
INPUT_PARAMS.BIN0_PATH=           # 固件 lane0; BIN1..3 同理, 空串=无固件
USER_PORT_SEL.uart0=TRUE          # 外设开关, bool; 其余同名 cfg 全 FALSE 缺省
[File]
output_module=xsIP_Tiny_SoC
[IP]
device=SL2S-25E-8U213C
meta_file=hqfpga/build/ipcreator/sup_files/ipdepot/Tiny_SoC/Tiny_SoC/Tiny_SOC.xml
```

- meta 里可见 bool 的隐藏派生（`def_uart0_en` 等）由 `active_cond` 自动联动，**不要手改**；`_DESC.TXT`（生成后出现在 ipcore_dir）是权威例化模板与 `` `define `` 清单（`USR_AXI0_DIS/RAM_SIZE/BIN0_PATH...`）。
- `meta_file` 使用含 `/build/` 后缀的占位相对路径（如 `hqfpga/build/...`）即可，`ipgen` 仅解析 `/build/` 之后相对所选 HqFpga 根的位置；工程清单不写本机绝对路径。

## 3. 固件 BIN 4-bank 格式（bin_regen 等价，`-soc bin` 已实现）

- BIN0~3 是 **`$readmemb` 文本**：每行 8 个 0/1（一个字节，MSB 在前），**行数 = RAM_SIZE/4**（每 bank 字节宽）。
- **BIN_k = 固件每个 32 位小端字的第 k 字节**：BIN0→bits[7:0]、BIN1→[15:8]、BIN2→[23:16]、BIN3→[31:24]（常数填充定 bank 映射，递增地址定行序；非整字长度末尾补 0x00）。
- 固件超 RAM_SIZE 拒绝（官方 `bin_regen.py` 本身不拒绝超限，`-soc bin` 额外拒绝超限与空固件）；格式含非 0/1 字符会在综合期报 SFE-E-126（`$readmemb` 语法错）。
- **BIN 路径必须纯正斜杠**：混合分隔符（如 `C:/x\y/lane0.bin`）综合期 `$readmemb` 失败且无明确报错（ipgen 只报 `error rtl dump`）；`-soc fw`/`build all` 写入的路径已规范化。
- 物理地址有 XOR 扰码（综合器↔仿真模型两侧一致），对固件制作无影响。四路格式与官方 `bin_regen.py` 已对照一致（含独立重组验证与超限拒绝）。

## 4. 裸机固件三坑（全部实测踩过，模板已规避）

1. **SP 必须先初始化**（`li sp, 0xF0000800`）：未初始化 SP 时函数 prologue 写未映射地址（`0xfffffff0` 区），ra 保存失败，`ret` 跳到 0。
2. **`_start` 必须链接在 `0xF0000000`（复位向量）**：`ENTRY(_start)` 只定入口符号**不定位置**——`gcc -O2` 会把别的函数排前面，导致复位后跑错函数。用 `link.ld` 的 `KEEP(*(.text.init))` + `_start` 加 `__attribute__((section(".text.init")))`。
3. **连续 putc 必须轮询 Status 的 writeAvailability [23:16]**（0=满），否则 TX FIFO 溢出丢字（实测 "Hello TinySoC!" 丢 2 字符）。

链接脚本：`. = 0xF0000000; .text : { KEEP(*(.text.init)) *(.text*) *(.rodata*) }`。编译：`riscv-none-embed-gcc -march=rv32i -mabi=ilp32 -nostdlib -nostartfiles -Tlink.ld -O2`（或 xPack `riscv-none-elf-gcc`）+ `objcopy -O binary`。模板位于 `templates/tinysoc_fw/`；`-soc build mcu` 会传入解析到的完整 `CC/OBJCOPY` 路径。

## 5. UART0 寄存器（实测定音，UG 表 12 有误植）

基址 **`0x8100_0000`**（APB 外设区首）；寄存器：Data@0x0、Status@0x4、Clock Divider@0x8、Config@0xC、Error/Break@0x10。

| 寄存器 | 字段 | 语义（实测） |
|---|---|---|
| Data 0x0 | [7:0] data | 写即触发 TX |
| Status 0x4 | [23:16] writeAvailability | TX FIFO 空位数，0=满（putc 前轮询） |
| | [31:24] readOccupancy | RX FIFO 占用 |
| Divider 0x8 | [19:0] | **波特率 = clk / ((div+1) × (DL+1))** |
| Config 0xC | **[2:0] DataLength** | **实际数据位 = 字段值+1**（写 7 = 8 位！） |
| | [9:8] Parity | 0 无 / 1 偶 / 2 奇 |
| | [16] Stop | 停止位 |

注意：UG 表 12 的 [7:3]/[2:0] 列错位——**DataLength 在 [2:0]**；把 8 写成 `0x40`（按 [7:3] 理解）实际 = DataLength 0 = 1 数据位，波形上是"start + 1 位高电平"的短帧（易误读为 0xFF）。

## 6. 软件仿真（网表级，ModelSim）

**为什么不能直接仿加密网表**：ipgen 产出的 `xsIP_Tiny_SoC.v` 是 P1735 加密网表，`vlog` 能解但 **`vopt` 不能**（3300 个 "in protected region"，-novopt 也被 2020.4 判错）。正解 = HqFpga 重综合导出明文网表（`-soc sim` 自动在临时目录做）：

```
dv.setup SEALION SL2S-25E-8U213C     # 注意 SL2 系列家族名是 SEALION（SEAL 会报 DVST005）；SA5Z/SA5T 用 SEAL
design.analyze {xsIP_Tiny_SoC.v}     # hqfpga 原生解密
design.rtlsyn -top xsIP_Tiny_SoC
design.tdomap -no_ioins
nl.write {sim_plain.v}               # 明文 + 可选 nl.write {...} -sdf
```

仿真要点（模板 `templates/tinysoc_tb.v` 全含）：
- 必须例化 **`xsGSR xsGSR_INST(.GSR(1'b1))` + `xsPWR xsPWR_INST(.PUR(1'b1))`**，否则 vopt 报 "Failed to find xsGSR_INST"（寄存器不初始化）。
- 库：**按器件家族 `-L XiST_SEAL`（SA5Z/SA5T）或 `-L XiST_SEALION`（SL2 系列）**（`hqbuddy -soc sim` 自动解析；SL2S/Seal 2000 家族原语如 `xsMUX2PFU`/`xsRAM16X4D` 在 XiST_SEALION；由 `hqbuddy -simlib` 严格编译并写 `XiST_simlib.json` 记录）。
- TB 内置 UART 帧解码，位宽参数 `TB_BITP`（vsim `-gTB_BITP=<ns>` 覆盖；缺省 2240ns = 50MHz/div13/8bit）；L210 TB 顶层 `tb_tinysoc`。
- 明文网表是扁平的，内部信号可层次引用调试，如 `dut.\Tiny_Soc_v1_inst/axi_core_cpu/IBusSimplePlugin_fetchPc_pcReg `（VexRiscv PC）——PC 轨迹是判断"固件是否在跑"的第一手段。
- 性能参考：uncached AXI 取指，~6 拍/指令（0.5 DMIPS/MHz 量级），ms 级仿真只能跑千级指令——长程序请缩小 delay 循环。

## 7. 约束与硬件注意事项（UG00034 §5.2）

- `io_sys_clk` 按实际频率约束（模板 `create_clock -name sys_clk -period 40.0 [get_ports io_sys_clk]`）；**`io_jtag_tck ≤ 10MHz`**（模板 period 1000ns），若无法落在时钟专用脚，编译报错时在 Global Setting→Other Set 加 `phyrule.set -chk_clkio off`（`hqbuddy -flow <prj> --hook "BeforePlace=phyrule.set -chk_clkio off"` 注入），同时确认工程内其它时钟仍正确分配。
- 复位高有效，释放后 **16 拍**才开始工作。
- `io_usrInterrupts[7:0]` 对应 PLIC 中断号 16-9，**未用 bit 必须接 0**，勿悬空。
- 地址映射：OnChipRAM `0xF000_0000`（≤512KB）/ APB 外设 `0x8100_0000`（每 APB 接口 1MB）/ 用户 AXI0 `0x9200_0000`、AXI1 `0xB300_0000` / DDR_AXI `0x0000_1000`。
- 资源（4KB RAM 基准）：默认配置（1×UART）1580 LUT/4 RAMB18K；每开一个 AXI+165、APB+99、SPI/I2C/TIMER 若干；PLIC/CLINT 另计（UG 表 1）。

## 8. 板卡实测（SA5T-100-D0A2，历史基线记录）

- 历史全链：固件进 IP → 构建位流 → 显式下载 → CPU 从 EBR 初值启动 → UART 115200 实收 `Hello TinySoC!`。EBR init 随 bit 上电加载已实板证实。
- 脚本化下载走 `-cable --sealion <bin> --model <型号> --Burst`（型号先 `-cable --detect_model` 实测）；`-soc boardtest --loopback` 也须显式 `--download` 才会下载，默认仅构建。
- 引脚坑：实际板载器件可能是 `D0A2` 变体（`boards.md` 记的是 8F676C）——先 `--detect_model` 定器件；UART tx 脚以官方 DG05303 demo UPC 为准（tx=L23，`boards.md` 的 K25 对 D0A2 板不适用；约束模板为待填 TODO，量产以板卡官方 UPC 为准）。

## 9. 外设组合覆盖（历史批量仿真）

7/8 配置启动仿真通过（固件 Hello 全文解出）：gpio/spi0/i2c0/timer0/plic+clint/apb0/ram128k；`usr_axi0` 仿真挂起是 TB 伪象（使能后 IP 多出 29 个 `io_axi0_*` 端口，TB 悬空→X 态灌入 AXI 交叉开关→CPU 总线挂；真机引脚有拉载不受影响）。新工程 `.hqip` 按 `-soc new` 的 `--gpio/--plic` 等开关生成，`-soc build all` 会重生成网表。

## 10. OpenOCD 联调状态

- 最小 CPU yaml（`workspace/software/cpu0.yaml`，内容 `debug:` + `  - hardwareBreakpointCount: 4` 两行）被厂商 OpenOCD 接受；demo 工程缺失时不再阻塞配置解析（正式参数仍以官方附件为准）。
- 厂商 OpenOCD **无 XiST 线缆驱动**（binary 内无 xist adapter，原版含 cmsis-dap/jlink/ftdi）——需 CMSIS-DAP/J-Link/FTDI 探针物理接软 TAP（历史约束：J14=TDO J15=TDI K15=TMS J16=TCK，FMC LA02-LA03）。报 `unable to find a matching CMSIS-DAP device` 即卡在此。
- `hqbuddy -soc ocd` 从 `config.json` 的 `openocd`、托管 `toolchains/openocd*` 或 PATH 查找厂商版并打印 `cfg/cmsis-dap.cfg`/`debug_softTap.cfg` 完整路径、TAP `irlen=4 expected-id 0x10001fff`、`target vexriscv dbgbase 0xF00F0000` 与 GDB 命令；找不到返回 exit 3 并给出离线包安装说明。

## 11. 工具链与已知边界（3.74.0 更新）

- **工具链**：`hqbuddy -soc setup tinysoc --install` 默认安装 xPack `riscv-none-elf-gcc` 15.2.0-1 与共享 GNU Make 到 `%APPDATA%\hqbuddy\toolchains\`；也可 `--vendor --offline <目录>` 从官方 `toolchain.zip`/`build_tools.zip` 安装（默认使用内置摘要，或显式使用 `--expect-sha256 <hex>` 指定 toolchain.zip 摘要、`--trust-file <JSON>` 指定可信清单，不自动加载同目录清单；否则 `UNTRUSTED_PACKAGE`/`CHECKSUM_FAILED` 拒绝且不留半安装版本）。探测实际前缀（`riscv-none-elf-`/`riscv-none-embed-`）并用于模板 Makefile；`doctor --target tinysoc --for mcu` 仅检查 RISC-V 构建依赖，不要求 ARM/OpenOCD/仿真器。
- IP 生成内部 rtlsyn 约 40s/次；改固件 = `hqbuddy -soc fw --project <DIR>` 一条命令重生成。
- ipgen 收尾清理临时目录偶发 `WinError 32`（杀软/索引服务瞬时锁文件）→ 退出码 1 但产物已生成；重跑即可。另有僵留 hqfpga 进程持锁导致批量 ipgen 连环失败——先结束残留 hqfpga 进程。
- 官方附件核对（2025-01-06 目录文件，3.74.0 实测 SHA-256）：`bin_regen.zip` 1,499B / `build_tools.zip` 2,283,340B / `openocd.zip` 8,136,512B / `toolchain.zip` 384,206,533B；HTTP 源不自动下载执行，安装器只接受本地已核验离线包。
- `sim` 使用按器件家族解析的 `-L XiST_SEAL`（SA5Z/SA5T）或 `-L XiST_SEALION`（SL2 系列）ModelSim 网表仿真，不涉及 STAR 加密模型；`boardtest` 下载必须显式 `--download`，验收仅用替身。
