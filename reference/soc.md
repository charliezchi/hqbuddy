# SoC workflow (FPGA + MCU / Tiny_SoC)


### SoC 工程（FPGA + MCU 软核）— `hqbuddy -soc`

统一入口 `hqbuddy -soc <subcommand>` 覆盖四类目标，全部使用 GCC 工具链，不包含任何 Keil 探测、注册表或构建分支：

| 目标 ID | 器件/内核 | 预设来源 | 3.74.0 已验证能力边界 |
|---|---|---|---|
| `sa5z30` | SA5Z-30 / Cortex-M3 / `SEAL` | 内置官方 Demo（CM3 manifest 19 个） | `ex4_uart` 已适配 GCC；`build fpga/mcu/all`、`merge`（下载型号 `SA30K`） |
| `sa5z50` | SA5Z-50 / Cortex-M33 STAR / `SEAL` | 内置官方 Demo（STAR manifest 20 个） | `ex4_uart` 已适配 GCC；`build fpga/mcu/all`、`merge`（下载型号 `SA50K`） |
| `sk7z80` | SK7Z-80 / STAR Cortex-M33 / `SHARK` | 从所选 HqFpga 安装的 `SK7Z-80_XIST_STAR_demo_*.zip` 导入，或用 `--demo` 指定 | `ex4_uart` 已适配 GCC；`build mcu`、官方加密 `xsSTAR.vp` 模型 `sim --mode smoke`；FPGA 实现/合并/下载未开放（`UNSUPPORTED`）；通用 IROM/UART 固件预载无公开接口时返回 `PRELOAD_UNAVAILABLE`；仅精确匹配已核验 SHA-256 的模型版本在能力报告中提供 `public_sram_bist`（片内 16 KiB SRAM0 探针实验），未开放 CLI 任意 BIN 执行 |
| `tinysoc` | 智多晶 RISC-V 软核（Seal 5000 全系 + SL2S-22E/25E/SL2S-25E/SL2D-25E） | 内置 UART 样例与 `.hqip`/约束模板 | `new`、`build mcu/all`（固件→四路切分→写入 IP 再生成网表→FPGA 实现，不走 ARM cable 合并）、`bin`、`fw`、`sim` 网表仿真、`ocd`、`boardtest` |

**工具链（自动发现与一次安装）**：`hqbuddy -soc setup arm|tinysoc|all [--install] [--offline DIR] [--vendor] [--expect-sha256 HEX | --trust-file JSON] [--root DIR]` 只使用纯 Python 实现，自动安装到 `build.py` 部署的 `hqbuddy.exe` 同级的 `%APPDATA%\hqbuddy\toolchains\`（ARM GCC、RISC-V GCC、共享 GNU Make 按组件/版本隔离），不修改全局 PATH。任意能够调用 `hqbuddy` 的工程都会自动找到已安装工具，无需配置 PATH。查找优先级为：`config.json` 显式路径（`arm_gcc`、`riscv_gcc`、`make_path`、`modelsim`、`openocd`，显式路径失效会报错并指出配置键）→ 已验证托管版本 → 外部 PATH（排除当前工程/目录内同名程序陷阱）。xPack 在线包使用固定版本并比对发布 SHA-256，校验通过前不解压、不执行包内程序。

Tiny_SoC 官方 `toolchain.zip`/`build_tools.zip` 用 `--vendor --offline <目录>` 安装（不自动 HTTP 下载执行）。**执行解压出的程序之前必须先通过可信校验**。默认使用内置摘要，3.74.3 起忽略安装包旁的同名清单。厂商更新版本后，可用 `--expect-sha256 <hex>` 指定 toolchain.zip 的可信摘要，或用 `--trust-file <文件>` 显式指定独立核验过的 JSON 清单（如 `{"toolchain.zip": "<hex>", "build_tools.zip": "<hex>"}`）。缺少可信摘要或比对失败时返回 `UNTRUSTED_PACKAGE`/`CHECKSUM_FAILED` 且不会生成半安装版本。`openocd.zip` 解压到托管 `openocd-xist/` 供 `-soc ocd` 使用，`bin_regen.zip` 仅作格式对照。仅检测运行 `hqbuddy -soc setup all`；离线安装示例：`hqbuddy -soc setup tinysoc --install --vendor --offline D:\TinySoCPackages`。

**工程创建与开发流程**：

```bat
:: 1) 可选预检（任何构建/仿真也会自动执行同样的依赖检查）
hqbuddy -soc list
hqbuddy -soc setup all --install
hqbuddy -soc doctor --target sa5z50 --for mcu --json

:: 2) 创建工程（新工程拒绝覆盖同名目录；写版本化 soc.json 相对路径清单）
hqbuddy -soc new demo30 --target sa5z30 --preset ex4_uart
hqbuddy -soc new demo50 --target sa5z50 --preset ex4_uart
hqbuddy -soc new demo80 --target sk7z80 --preset ex4_uart
::    80K 默认从所选 HqFpga 根下 .../STAR_Processor_SK7Z-80/example/ 查找；显式指定版本用 --demo <zip>

:: 3) 构建固件 / 全链（build all 顺序 FPGA→MCU→单次 merge；单阶段只生成自身产物）
hqbuddy -soc build mcu --project demo30 --json
hqbuddy -soc build all --project demo30 --json
hqbuddy -soc build all --project demo50 --json
hqbuddy -soc status --project demo30 --json

:: 4) 独立合并：默认仅消费已验证的新鲜产物并原子发布到 <工程名>_merged.bin；手工输入必须成对且明确 --target，标记 external 警告；无隐式下载
hqbuddy -soc merge --project demo30 --json
hqbuddy -soc merge --project demo30 --fpga old.bin --fw mcu.bin -o out.bin --remap 000 --json

:: 5) 80K 加密模型仿真（默认 201us；只报告 smoke_pass，timing_checked=false）
hqbuddy -soc sim --project demo80 --mode smoke --time 201us --timeout 300 --json

:: 6) Tiny_SoC 工程（独立 RISC-V UART 样例；--gpio/--plic 等外设开关写入 .hqip）
hqbuddy -soc new demo --target tinysoc --device SL2S-25E --ram-size 65536 --uart0
hqbuddy -soc new demo30tiny --target tinysoc --device SA5Z-30-D1-8U213C --ram-size 65536 --uart0
hqbuddy -soc new attached --target tinysoc --device SL2S-25E --gpio --plic --prj existing.hqprj
:: 完整构建前请按实际板卡补齐 constrain/tinysoc.upc 引脚约束
hqbuddy -soc build all --project demo --json
hqbuddy -soc bin fw.bin -o rom --ram-size 65536
:: 仅做仿真也可跳过 build all，依次执行 build mcu 和 fw
:: --work 仅指定工作根目录；每次仿真在其下建独立 sim_<时间戳>_<随机> 运行目录，
:: 不删除/覆盖用户已有的 work 库、modelsim.ini、脚本与日志
hqbuddy -soc sim --project demo --mode firmware --expect "Hello TinySoC!" --time 2ms --work D:\simwork --json
hqbuddy -soc ocd
hqbuddy -soc boardtest --detect
hqbuddy -soc boardtest --loopback --device SA5T-100-D0A2 --download  :: 下载须显式 --download
```

**通用约定**：

- 退出码：`0` 成功、`2` 参数/项目错误、`3` 缺环境或能力不可用、`4` 工具/产物失败、`5` 仿真断言/期望不符、`6` 超时。人读输出为英文并沿用 `Error:` / `Warning:` / `[FAIL]` / `[ ok ]` / `[skip]` 等锚点；`--json` 模式 stdout 只输出单个 UTF-8 JSON 对象（帮助以外失败也遵守）。
- 工程由 `soc.json`（`schema=1`、`target`、`preset`、`fpga`、`mcu` 相对路径）标识；可在任意子目录调用或整盘移动。旧版 SoC 布局只读发现（`FPGA_Prj/hq_prj/*.hqprj` 与 `FPGA_Prj/*.hqprj`），不自动改旧工程、不运行旧脚本；多候选/越界/未知 schema/DIE 冲突一律列出原因并返回 2。旧工程迁移需在工程副本中补齐 GCC Makefile/启动文件/链接脚本（迁移表见本章末尾）。
- 阶段状态记录在工程 `.hqbuddy/`：输入（源码/头文件/链接脚本/约束/IP/配置/工具版本）摘要、命令、退出码、日志、产物摘要；**不按修改时间猜最新 BIN**，工具返回 0 但未更新预期产物会失败；任一输入变化使对应阶段及下游 merge 失效并拒绝旧位流；失败保留上次成功产物并在 status 中区分最近失败。合并使用独立临时目录与输入副本，输出仅在校验后原子发布。
- 仿真仅在临时目录适配包装器、生成 TB 和干净 work/modelsim.ini，不修改工程/安装树；`xsSTAR.vp` 仅从所选 HqFpga 官方安装树绑定到 `XiST_SHARK`，拒绝工程内同名模型或明文核心/`--core-rtl`。`--mode firmware` 需要原始 BIN 与 `--expect`，当前模型无公开可验证的通用 IROM/UART 预载接口时返回 `code=PRELOAD_UNAVAILABLE` (exit 3)，绝不降级为 smoke 成功；`preload_capability` 会附带的 `public_sram_bist` 仅在模型 SHA-256 精确匹配已核验版本时报告片内 16 KiB SRAM0 公开 BIST 探针能力（不开放 CLI 任意 BIN 执行）。Tiny_SoC 预检与仿真按器件选择 XiST_SEAL 或 XiST_SEALION。
- Tiny_SoC 在 `build all` 后可直接运行固件仿真。首次升级至 3.74.3 请重新嵌入固件。仿真前后核验源码、实际 BIN（含外部固件）、四路初始化文件、IP 配置和网表。输入变化后需重建相应产物。使用内置 TB 且 UART 匹配时才返回 `firmware_verified=true`，自定义 TB 的匹配结果见 `expect_matched`。仿真日志保留在工程的 `.hqbuddy/logs/`。
- 仅 `ex4_uart` 在三个 ARM 目标上标记为 GCC supported；其余内置预设保留创建与能力标签（`gcc_supported=false`），明确标注未适配而非宣称支持。巨型例程（lwip/mqtt/FreeRTOS/bootloader/DDR/CAN）不内置；预设与流程参考 `skills/hqfpga/references/soc_workflow.md` 与 `tiny_soc.md`。

**STAR 加密模型能力与已验证仿真边界**：

- `preload_capability` 保留既有字段并附加 `public_sram_bist`：`available`、`model_sha256`、`verified_model_sha256`、`scope`。只有官方安装树 `xsSTAR.vp` 的 SHA-256 精确等于已核验值 `dd419666b2a3918d9122739f9af1465e51c1d3a0db9fc74aa19010c499924364` 时才令 `public_sram_bist.available=true`；未知、缺失、不可读或内容变化均返回 `false`（缺失/不可读的 `model_sha256` 为空），不抛出误报。顶层 `available` 始终为 `false`、`code=PRELOAD_UNAVAILABLE`，通用 `--mode firmware` 保持 exit 3 且绝不降级为 smoke。
- 该精确版本的能力范围仅限专用测试环境通过公开 BIST 引脚 `DATARAM_BIST`、`BIST_CLK_CIB`、`RAM_CEBM`、`RAM_WEBM`、`RAM_AM`、`RAM_DM`、`RAM_BWEBM`、`RAM_Q` 对片内 16 KiB SRAM0 做写读/回读并执行 SRAM 固件探针；经验证的 CPU 接管还需要将公开 Q-channel/retention 输入置为非激活高电平，并用公开参数配置 SRAM 启动向量。它不等于通用 IROM `0x0` 预载、UART 固件仿真或 CLI 任意 BIN 加载能力，也不适用于其他模型哈希。
- 仿真注意：标准 `hqbuddy -soc sim --mode smoke` 继续使用 `+notimingchecks` 并明确标记 `timing_checked=false`，这只是既有功能冒烟路径；真实固件/功能验收不要加 `+notimingchecks` 或关闭外部存储器/模型检查。对于上述精确核验模型的功能验证，官方 `+define+SIM` 外可按模型头文件使用 `+define+TSMC_CM_UNIT_DELAY` 功能仿真宏，避免零延迟 RTL 与内部 TSMC SRAM 模型 1 ps hold 检查产生伪失败；该宏仅限此精确模型的功能仿真，不泛化到其他版本，不关闭外部校验，也不能替代 SDF/时序签核。
- 同名原语与库隔离：手工将 `shark` 目录全部文件（尤其受保护的 `xsMIPI_CTRL.v`）以 `-sv`/通配方式混编到同一私有库时，可能触发 `vlib-2070` 覆盖原版 `xsDFFSA_K1R1`，导致 GSR 释放后寄存器输出 X 或门级行为异常。请检查 `vlog` 覆盖告警与 `vdir` 实际单元来源；需要私有副本时复制完整预编译库到独立工作目录，并在无全局继承的私有 `modelsim.ini` 中只映射 `work` 和所需库（不写 `others`），不要改写安装树或全局共享库。
- 真实 CPU SRAM 固件的注意事项：使用 `volatile` 访问与检查模式，禁用会绕过实际访存的缓存优化，结束前用 `DSB/ISB` 刷新写缓冲后再复位/读回签名；BIST 镜像写入/回读须显式核对零差异，校准完成、AXI 事务、签名和外部模型零错误均应独立断言，不能以 `vsim` 正常退出代替。

**3.74.0 迁移表（旧入口已删除，均按未知命令非零退出，无别名）**：

| 旧命令 | 新命令 |
|---|---|
| `-list_soc` | `hqbuddy -soc list` |
| `-new_soc NAME [-core cm3\|star] [-preset P]` | `hqbuddy -soc new NAME --target sa5z30\|sa5z50\|sk7z80 --preset P` |
| `-mcu_build [-p UVPROJX]` | `hqbuddy -soc build mcu --project <工程目录>`（仅 GCC；Keil 配置被忽略） |
| `-merge_bin A B [-o OUT] [-model SA30K\|SA50K] [-remap R]` | `hqbuddy -soc merge --project <工程目录>` 或 `hqbuddy -soc merge --fpga A --fw B --target sa5z30\|sa5z50 [-o OUT] [--remap R]`（无隐式下载） |
| `-tinysoc new ...` | `hqbuddy -soc new ... --target tinysoc` |
| `-tinysoc bin\|fw\|sim\|list\|ocd\|boardtest ...` | `hqbuddy -soc bin\|fw\|sim\|ocd\|boardtest ... --project <工程目录>`（`list` 用 `-soc list --target tinysoc`） |

旧工程不会被自动改写：先在副本中补齐 GCC Makefile/启动文件/链接脚本，再以 `soc.json` 或旧布局只读发现。在副本中运行 `hqbuddy -soc doctor --for mcu` 检查依赖，再执行 `hqbuddy -soc build mcu` 验证迁移结果。

