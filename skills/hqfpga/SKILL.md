---
name: hqfpga
description: Use when working with XiST HqFpga FPGA development - .hqprj project files, hqfpga.exe TCL console commands (design.*, dv.*, rtl.*, ta.*, phycst.*, nl.*), synthesis/place/route/bitgen flows, timing analysis, SDC/UPC constraints, UDM netlist manipulation, the hqbuddy wrapper tool, ModelSim/QuestaSim simulation (vsim, testbench, XiST sim library), HqInsight on-chip logic analyzer debugging (signal selection, trigger, VCD capture via hqbuddy -insight), or unified SoC development (ARM SA5Z-30/50 & SK7Z-80 and Tiny_SoC RISC-V via hqbuddy -soc)
---

# HqFpga 操作指南

智多晶（XiST）HqFpga FPGA 开发工具的操作参考。核心：HqFpga 通过 **TCL 命令（U 命令体系）** 驱动，工程描述文件是 `.hqprj`，约束为 `.sdc`（时序）和 `.upc`（物理）。

## 执行途径（按优先级选择）

1. **hqbuddy 封装**（首选，已处理版本解析与路径；完整用法见 references/hqbuddy.md）：
   - **普通 FPGA 工程优先 Native**。综合用 `hqbuddy -native syn demo.hqprj`，布局布线用 `-native route`，完整实现用 `-native bit`（默认阶段）。确认 OUT_DIR=hq_run、已关闭同工程 GUI，等待命令返回后再打开。已有断点用 `-native status` 校验。遇到锁、输入变化或旧产物冲突时先核对原因，勿自动切到 -build 或直接 -rebuild。确认需要重建后用 -rebuild 归档旧结果。
   - 先用 `hqbuddy -h` 确认本机版本支持所需命令。3.73.0+ 可用 `hqbuddy -status 工程.hqprj --json`，时序、布线、最新日志各自核对来源和 freshness。valid_for_current_design 为 null 时无法证明同一次构建。constraint_scope 只描述报告范围。失败时用 `-report errors --json` 从最新日志定位源码，空列表不能判定成功。
   - 3.72.0+ 用 `-rtl deps --json` 查本次分析读取的 files，additional 为显式输入之外的文件，unlisted 不能作为删文件依据。用 `-report routing [工程.hqprj 或目录] --json` 读取最近一次布线日志的最后一次布线，列出每轮未布线网络和超用引脚数量。仅在最后一轮两项均为零且出现 Done routing 时标记 converged。先检查 log 和 freshness，unconfirmed 不代表失败。
   - 4.4.12+ Check ambiguous_logs and newer_logs before interpreting routing. Tied routing is unconfirmed. Error records from tied latest logs include their own log paths. older_error is historical context only. history_limited means older logs were skipped. An empty error list never proves success. New optimization candidates use only the unique newest local timing report. Ties are timing_unknown. Fmax is reference only.
   - 4.4.10+ Check ambiguous_sources (tied roots), ambiguous_files (tied files per category), incomplete_paths (excluded records) and artifacts.*.equal_mtime_inputs before trusting timing. Compare numeric frequency_mhz and period_ps, not legacy display strings.
   - 3.71.0+ 报告诊断：`hqbuddy -report 工程.hqprj -paths 5 --json` 可读路径延迟分解，先查 source / freshness，再看 status.setup 和 status.hold，UNKNOWN 不能视为通过。用 `-report clocks --json` 取多时钟 FMAX。已有层次报告用 `-rtl resources --from-report analysis/hier.rpt --json`，需要重新综合时用 `-rtl resources --sort LUT --json`。resources 含子层，self_resources 仅本层。用 `-report io --json` 查布局 IOREG（null 为未标注），`-rtl view --resources` 临时综合并显示资源，或用 --from-report 复用报告。FSM 硬件位串按 .tostates 顺序，先用 `-fsm list --json` 再用 `-fsm decode 实例 位串 --json`，核对波形和映射来源一致。
   - RTL 查询（3.69.1+）：`hqbuddy -rtl tree [工程.hqprj] --json` 取模块引用表，`-rtl params 实例路径 --base hex --json` 查实际值（可选 ascii），`-rtl macros|inactive|clocks|domains --json` 分项取证，批量用 `-rtl all --json`，顶层实例树、分层框图、I/O 和参数用 `-rtl view -o rtl.html`。无工程传 `-f rtl.f -top 顶层 -family SEAL`，按需追加 -I / -D。IP / NETLIST 默认只保留接口层次，all 的 logic 为本层 RTL 逻辑块，检查 warnings 和 unmapped，时钟域仅按局部网表连接汇总，不能据空列表排除时钟或 CDC。
   - 需要可编辑脚本时用 `-flow`，仅生成 hq_tcl/run_hqprj.tcl。需要执行带 hook、.synopt.json 覆盖、-bin_only 的脚本或使用 SoC 自动合并时用 `-build`。Native 不注入这些覆盖。保留用户明确指定的脚本流程。
   - 优化扫描（3.66.0）：`-seed_sweep` 与 `-build -looptdo` 统一使用工程级 `hq_opt/`（`summary.json/csv`、`best/`、`.work/runs/<run_id>/`），只验收当前批次产物并原子发布；`-opt status|list|select|clean [--json]` 查看/选择/清理；`-xpn/-xpn2bin/-eco --opt` 使用选定候选 XPN；`-ins`/`-ins_x` 扫描当前仅导出候选
   - Git 工程定义：已有 `hqbuddy.toml` 且没有本地工程时用 `hqbuddy -prj apply` 重建，再用 `-prj check` 官方读回。已有本地工程先 `-prj diff` 核对方向，保留 GUI 修改时才 `-prj export`。不提交运行状态。
   - `hqbuddy -new_prj` / `-add` / `-set_top` / `-get_device` / `-set_device` — 工程创建、源文件/约束管理、顶层与器件设置（**凡是加载或修改 `.hqprj` 的需求都走这里**）
   - `hqbuddy -cmd -e "<tcl>" [-q]` — 执行单条 TCL 命令；`-q` 过滤 banner 和 `Info:` 行
   - `hqbuddy -cmd <file.tcl>` / `hqbuddy -cmd` — 执行脚本 / 交互式 CLI
2. **hqfpga.exe 直接调用**：`hqfpga.exe -cmd <script.tcl>`（启动参数见 references/setup.md）
3. **脚本定制**：需要修改实现脚本时优先用 `hqbuddy -flow`。仅在无法使用封装时直接调用 `hqprj2tcl <prj.hqprj> [out.tcl]`。

## 关键命令速查（最低优先级）

> **优先级最低，先 hqbuddy 后 TCL**：凡 hqbuddy 能完成的需求（工程创建/改文件/生成并执行流程），一律走 hqbuddy，不要手拼 TCL。下表仅供 hqbuddy 覆盖不到、需要直接进 hqfpga CLI 时查阅；其中实现类命令已由 `hqbuddy -flow` 产出的 `run_hqprj.tcl` 按正确顺序与参数包含，通常无需手写。

| 阶段 | 命令 |
|---|---|
| 器件设置 | `dv.setup <family> <device>`，`dv.query` / `dv.info` 查询 |
| 工程/文件 | **不存在"加载 .hqprj"的 TCL 命令**：`design.load` 只回读 `design.save` 保存的 UDB 设计数据（.udb），传入 .hqprj 会报 `ERROR(LOAD-2)`。需要 GUI 接续用 `hqbuddy -native`，需要脚本用 `hqbuddy -flow` 生成 `run_hqprj.tcl` 后 `hqbuddy -cmd run_hqprj.tcl` 执行（CLI 内等价入口：`hqprj2tcl <prj.hqprj> [out.tcl]`） |
| 综合 | `rtl.analyze` / `rtl.elaborate` / `design.rtlsyn` / `design.flatten`（流程脚本实际用法：`design.analyze $RTL_FILES` + `design.rtlsyn -top $TOP_MODULE`） |
| 实现 | `design.map` → `design.pack` → `design.place` → `design.route` |
| 位流 | `design.bitgen` |
| 时序 | `sdc.read`、`ta.run` / `ta.report` / `ta.fmax.report`、`design.looptdo`（自动调参优化） |
| 物理约束 | `upc.read`、`phycst.*` |
| 网表 | `nl.*`、`xpn.read` / `xpn.write` |

## 深入参考（按需加载，勿一次全读）

- `references/families.md` — 产品族命名对照(Sealion 2000=SL2*/SEALION、Seal 5000=SA5*/SEAL、Shark 7000=SK7*/SHARK;查器件归属/家族用法时读)
- `references/boards.md` — 开发板板卡资料查阅（`references/boards/` 下各开发板的 FPGA 引脚分配；做引脚约束、对接开发板外设时先读这个）
- `references/hqbuddy.md` — hqbuddy 封装工具完整用法（操作 HqFpga 前先读这个，优先用 hqbuddy 而非原生命令）
- `references/pinmap.md` — 管脚位置图 `hqbuddy -pinmap`（管脚画到芯片 IO 行 + 封装球的 HTML；看 IO 位置、IO 与 DDRCTRL 等硬核的相对位置、核对引脚约束时读这个）
- `references/ipdepot.md` — IP 库（ipdepot）结构与 .hqip 配置修改方法（要配置/修改 IP 时读这个）。生成网表、排查后端或封装自有 RTL 时使用 `ipcreator` skill
- Check `help <command>` on the installed build before using manual options. The command references flag FT122026 observations separately from the older FT082926 help snapshot. Verify the actual output and query state, especially after a successful exit.
- `references/commands.md` — U 命令分类地图（先查这里定位命令，再读对应详情文件）
- `references/tcl_commands_curated.md` — 精选实用命令（约束体检、CDC/扇出/层次/功耗报告、交互式 SDC、综合选项、ECO、管脚查询等，手册未覆盖的都在这）
- `references/tcl_commands_help.md` — 全量 1055 个 TCL 命令的实测 help dump（含手册未载的隐藏命令；查命令语法先试 `help <命令名>`）
- `references/cmd-design.md` / `cmd-dv-impl.md` / `cmd-ioh-lo.md` / `cmd-nl.md` / `cmd-phy.md` / `cmd-rtl-ta.md` — 99 个命令的语法、参数、缺省值、示例
- `references/flow.md` — 设计流程原理与综合流程细节
- `references/setup.md` — 安装、目录结构、hqfpga.exe 启动参数
- `references/udm.md` — UDM 数据模型与网表对象操控（高级）
- `references/verilog-sdc.md` — Verilog 可综合子集与 SDC 约束语法
- `references/xpn.md` — 物理网表导出、XPN 转 BIN、组件与网络查询、ECO 补丁预览、验证与回滚。下载须显式 --dl。
- `references/install_tree.md` — 安装目录资源地图（未封装 GUI 工具 eco_editor/xsberteye、eco.*/lpp.* 命令族、MS-MPI 多进程布线、cmd.xml GUI↔TCL 官方对照表、三语错误码目录、原语模板库、综合阶段钩子、下载器/驱动排障素材——找工具/文档/排错素材先看这个）
- `references/ip_doc_index.md` — IP 用户手册索引（84 IP → UG 编号；配合 `hqbuddy -ipdoc <ip>` 直接打开 PDF）
- `references/synthesis_directives.md` — RTL 综合指令（syn_ramstyle/keep/HQ_MAX_FANOUT/HQ_DATA_SKEW 等，写 RTL 前后按需读）
- `references/soc_workflow.md` — 统一 SoC（FPGA+ARM 软核）全 CLI 工作流：`-soc list/doctor/new/status/build/merge/sim/setup`、四目标能力表、工程结构与清单、GCC 构建、产物一致性、STAR 加密模型仿真与预载限制（SA5Z-30/50、SK7Z-80 开发必读）
- `references/tiny_soc.md` — Tiny_SoC（RISC-V 软核，SEALION/Seal5000）嵌入式开发全指南：`-soc new --target tinysoc/build/bin/fw/sim/ocd/boardtest`、官方工具链离线包、四路 BIN 格式、UART 寄存器实测表、裸机固件三坑、网表仿真（XiST_SEALION）/OpenOCD，做 Tiny_SoC 或 RISC-V 软核开发时必读）
- For VCD debugging, use `hqbuddy -vcd trace.vcd` first. See `references/vcd_debug.md` for event windows and handshake sampling.
- `references/modelsim.md` — ModelSim/QuestaSim 仿真（XiST 仿真库、xsGSR/xsPWR 强制实例、.do 脚本模板，做仿真任务前必读）
- `references/download.md` — cable.exe 下载调试（检测开发板、下载 bin，要下载/连接开发板时读）
- `references/insight.md` — HqInsight 在线逻辑分析仪全 CLI 流程（选信号、触发条件、抓波形为 VCD，做在线调试时读）
- `references/insight_x.md` — 用 `hqbuddy -insight_x` 跨层选信号、读写和抓波。需要 GUI 接续时走原生 `-insight`。
- `references/thirdparty_synthesis.md` — 第三方综合（Synplify/Vivado → EDIF → HqFpga P&R → bin）全 CLI 链路与 EDF→Verilog 转换、第三方网表+VLA 调试边界（用户要求用第三方综合工具时必读）
- `references/hqinsight_gui_map.md` — HqInsight/VLA GUI 逆向笔记（.hqins 键值、vla.cfg 交接格式、SVF 生成链，做 insight 底层排障时按需读）

## 注意事项

- TCL 中路径一律用**正斜杠** `/`，避免反斜杠转义问题
- 命令拼写以 references 为准——手册由 PDF 转换而来，个别地方正文与标题不一致（疑点已在各文件中标注）
- 手册缺失章节（§7-9）为 GUI 相关内容，无 CLI 接口，不在本 Skill 范围
- 完整手册原文在 hqbuddy 仓库 `HqFpga 用户手册（本地资料）`（references 已覆盖其全部 CLI 相关内容）
