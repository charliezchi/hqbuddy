# HqBuddy

智多晶海麒（HqFPGA）的全流程命令行工具箱：从建工程到下载比特流，覆盖工程管理、全 CLI 实现流程、SoC 软硬件协同（FPGA + MCU）、在线调试（HqInsight 原生调试 / Insight X 跨层联合调试）、IP 与网表处理、报告分析，并内置 AI Agent Skill，让 AI 助手自主操作整个开发流程。

An all-in-one command-line toolkit for XiST HqFpga, covering the entire FPGA development loop from project creation to bitstream download: project management, full CLI implementation flow, SoC co-development (FPGA + MCU), on-chip debugging (native HqInsight and cross-hierarchy Insight X), IP & netlist tooling, and report analysis — with a built-in AI-agent skill that lets AI assistants operate the whole flow autonomously.

<!-- hqbuddy-version -->
## 当前版本

3.75.0

## 功能特点

- **统一 SoC 命令族 `-soc`（3.74.0）**：统一管理 SA5Z-30（Cortex-M3）、SA5Z-50（Cortex-M33 STAR）、SK7Z-80（STAR Cortex-M33 / SHARK）与 Tiny_SoC（智多晶 RISC-V 软核）；固件构建仅使用 GCC（`arm-none-eabi-gcc` / RISC-V GCC + GNU Make），彻底移除 Keil 探测与构建分支。提供 `-soc list|doctor|new|status|build|merge|sim|setup` 及 Tiny_SoC 的 `bin|fw|ocd|boardtest`，统一 JSON/退出码契约、可替换运行器、项目清单与旧工程只读发现、阶段输入摘要与新鲜度校验、项目写锁、原子产物发布、工具链隔离与共享托管（`%APPDATA%\hqbuddy\toolchains`）。3.74.0 起删除历史 `-list_soc/-new_soc/-mcu_build/-merge_bin/-tinysoc` 入口（迁移表见下文『SoC 工程』章节）。SK7Z-80 仅使用 HqFpga 官方加密模型 `xsSTAR.vp` 及 `XiST_SHARK` 冒烟；固件预载无公开可验证接口时明确返回 `PRELOAD_UNAVAILABLE`。
- **统一优化扫描工作区 hq_opt（3.66.0）**：`-seed_sweep` 与 `-build -looptdo` 共用工程级 `hq_opt/`（按批次 `run_id` 隔离运行目录、统一候选格式、验收规则、排名和原子发布），只接受当前批次任务的 BIN/XPN/时序报告；`summary.json/csv` 与 `best/` 失败不破坏上次结果，历史批次可预览清理但保护选中结果、活动任务和用户备注；`-opt status/list/select/clean` 提供中文摘要/英文锚点及单对象 `--json` 接口。路径含空格/中文/方括号可用（looptdo 约束自动暂存 ASCII 安全副本）。
- **电源管理芯片控制（3.58.0）**：`-pmic list/status/set` 通过串口（115200）控制评估板电源管理芯片；`BOARD?` 自动扫描 COM 口，`LOAD_CONFIG` 读取通道元数据（名称/v_init/可采样），`set` 写电压限幅 v_init±10%（`--force` 越过），写后回读确认
- **提取 filelist**：从 `.hqprj` 工程文件中提取 `FILE_SRC` 源文件列表
- **路径解析**：自动将 `$WORK_DIR$` 替换为 `.hqprj` 文件所在目录的绝对路径
- **Flow TCL 生成**：通过 `hqprj2tcl` 生成实现流程 TCL（只生成不执行，用 `-cmd` 执行），支持 `-looptdo` 与 `-bin_only` 模式
- **OOC 综合（不插 IO buffer，3.53.0）**：只执行官方流程的综合段并禁止插入 IO 单元（`design.tdomap -no_ioins`），把一个或多个 `.v` 源文件（或整个 `.hqprj`）综合成**单一** Verilog 网表（`-ooc`）；映射前后用 `nl.report` 的 IO 单元计数自证未插入 IO buffer（有插入或无法证明均非零退出），RTL 显式例化的 IO 原语原样保留
- **XPN 物理网表**　从普通工程、原生 Insight、Insight X 导出布线结果，按组件、原语、位置或网络查询连接与时钟。
- **Git 工程定义（3.56.0）**：提交 `hqbuddy.toml` 和项目输入，检出后运行 `hqbuddy -prj apply` 重建本地工程。GUI 运行状态与文件时间戳不进入配置。
- **工程文件管理**：增删、启停和顶层设置共用工程锁、批量校验与备份。具备配套引擎时，写入前调用官方 Tcl 的 `readOptV3` 核对生效清单。
- **HqInsight 在线调试**：从零初始化/选信号/插桩/触发/抓波形全 CLI 闭环（`-insight`）；触发支持算术比较、开闭区间范围、边沿（含 BOTH）、NOT 取反与任意 N 条件 AND/OR 链（同信号条件自动折叠）；插桩产物校验；改 RTL/IP 后 `-refresh` 原地重建插桩产物（总是重插桩刷新信号库，RTL 逻辑/属性改动可靠带入；保留信号选择与触发条件，等价 GUI 保存）；`-capture` 支持自定义超时与输出前缀
- **Insight X**　`-insight_x` 按实例路径选取探针，通过单个 JTAGF 同时抓波、读回和接管输入，支持 JSON 输出。
- **插桩实现可靠性（3.48.0）**：`-insight -run` 统一新鲜度入口——构建清单对源文件顺序/内容、include、IP 依赖、器件、工具版本、探针选择与采样参数做内容指纹，任一变化自动重插桩再实现；实现走私有构建目录分阶段验收（synth/pack/place/route/bitgen 逐段 `@STAGE` 标记 + 产物核对），全通过才发布到 `hqins_impl`，失败保留上次可用结果与失败现场；位流头与工程比对防旧/伪产物发布；全程不弹下载器窗口（旧官方流程用 `--legacy` 兜底）。`-program` 显式下载已验收位流（清单 hash 校验 + 时序违例门槛 + 编程记录）；`-capture` 校验 TDO 一致性并对 VCD 自证（样本连续、触发位置与布防偏移一致）；采样时钟周期自动从 SDC 对齐到 DDF/.hqins（VCD 时间轴按真实时钟标注，可用 `-sample-period` 显式指定）；探针端点表 `probe_map.json` 固化实例路径/位序/采样域
- **XPN 转 BIN 与 ECO**　默认仅生成位流。支持预览、批量补丁、厂商查询、差异检查和回滚。
- **布线热力图**：从布线后的 XPN 生成 rtheatmap 查看器的输入 JSON 并自动打开 GUI 热力图（`-heatmap`），等价 GUI 的 Routing Heatmap Viewer（布线资源使用率按 tile/线型展示）；`-no_open` 静默生成（agent 用），`-o` 自定义输出，`-lang chs|eng` 查看器语言
- **布局图/布线图**：从 XPN 生成官方查看器输入并自动打开 GUI——`-floorplan` 走 `dconv.dev2chipedit`/`dconv.xpn2chipedit` + ChipEditor 布局查看器（读布局信息，无需等布线），`-routing` 走 `rt.genRoutingResult` + rtviewer 布线查看器（逐 net 走线路径，需布线后 XPN）；选项与 `-heatmap` 一致；均为 hqfpga 官方用法（xpn_util.tcl）
- **时钟域 FF 位置提取**：`-ffloc <clk_net>` 移植官方 `extr_slice_ff_loc`——导出某时钟域全部 SLICE FF 的物理位置清单（`R行C列.FF槽位  驱动信号名`），用于时钟区域/拥塞分析；只读布局数据，与布线无关
- **器件查看/修改**：查看 `.hqprj` 使用的器件型号，或修改为新器件（自动验证合法性，支持交互式搜索选择）
- **新建工程**：从模板创建 `.hqprj` 工程（`-new_prj`）
- **添加源文件**：向工程添加 `.v` / `.vh` / `.sdc` / `.upc` / `.f` 文件并维护对应时间戳（`-add`；可带 `.hqprj` 显式指定目标工程，缺省自动探测当前目录）
- **设置顶层模块**：修改 `TOP_MODULE`（`-set_top <name> [<.hqprj>]`）
- **工程清理**：按 `clean_list.json` 清理工程目录中的中间产物（`-clean`）
- **IP 网表生成**：根据 `.hqip` 自动定位并调用对应 ipgen 工具生成网表（`-ipgen` / `-update_ip`）
- **HDL 加密**：调用版本自带的 `hq_ipencrypt.exe` 加密源文件，密钥自动定位（`-encrypt`）
- **仿真库编译**：自动将 XiST 原语仿真库编译到 ModelSim/QuestaSim 中
- **版本选择**：通过交互式菜单选择 HqFPGA 版本，支持模糊查找与 latest 自动选择（`-build_sel`）
- **启动 GUI**：`-hqui` 启动 HqFPGA GUI（hqui，可透传参数）；把 `.hqprj` 作为首个参数（或注册文件关联后双击）直接打开对应工程；无参数运行显示帮助（等效 `-h`）
- **命令行执行**：通过 hqfpga CLI 执行 TCL 脚本（`-cmd`）

- **报告摘要**：一键解析实现流程报告——FMAX、setup/hold WNS（分列判定 MET/VIOLATED）、资源利用率、bit 文件清单（`-report`）
- **设计分析（实现前体检）**：综合一次（不 P&R）即输出时钟清单/漏约束检测、高扇出排行、时钟域与跨域（CDC 线索）、层次资源、组合环检测六类报告到 `<工程根>/analysis/` 并打印摘要（`-analyze`）；每段独立防护，厂商命令崩溃不影响其余段落；工程无 SDC 时给出手写建议（`-autosdc` 依赖的 tc.autogen 在 FT110126 批处理会话静默无输出，该命令在该版本不可用）
- **管脚表互转（Excel 工作流）**：`-pin2csv` 把工程 UPC 管脚分配 + 器件封装表（'udev.pkg.report）join 成全量 CSV（Bank/球/Pad/功能/信号/IO 属性，238 管脚一行不落），`-csv2upc` 把编辑后的 CSV 转回 `phycst.pin.set` UPC（球名先经 dv.get_pin_bank 校验）；UPC 先按 TCL 求值再导出（板卡变体 set/if 条件分支取实际值，不重复导出两个分支）。厂商原生 pin2csv/csv2upc 在 FT110126 上不可用（导出无 Pad Location、导入静默空产物），本功能为本地实现；vccio/ioh 等非 pin.set 约束不在 CSV 往返范围
- **管脚位置图（3.54.0）**：`-pinmap` 把 UPC 管脚分配画到芯片的 IO 行和封装球图上，输出一张自包含 HTML——IO 行全貌（bank 跨度 + 夹在 IO tile 之间的硬核 tile 如 DDRCTRL，红色）、每个 IO bank 一张明细（每 tile 一列、site A–D 纵向排列，信号名和球号直接写在格子里，不用悬停）、封装球图；差分管脚的 N 端 UPC 里通常不约束，按 P 端所在 tile 的配对 site 补出（虚线框）。UPC 按 TCL 求值，IO tile 按**名字**在器件架构网格里定位（不含器件相关的列号公式），无需布局结果；`-match` 按信号前缀/通配符筛选、`-bank` 只画指定 bank、`-no_open` 不自动开浏览器
- **下载器**：GUI 递归列出当前目录及子目录的 FPGA bitstream bin（按位流头 `FF 00 + XIST ASCII Bitstream` 识别，MCU 固件、HqInsight module_data 等非 FPGA bin 自动过滤），按目录分组显示（文件夹节点可折叠），列表展示位流头的设计名与器件，点击即用 cable.exe 下载，支持备注（`-dl`，detached 启动不阻塞终端）；带参数时透传 hqdnload
- **线缆工具**：启动 cable.exe，透传所有参数（`-cable`）
- **配置管理**：用系统编辑器打开 config.json 管理扫描路径和版本选择（`-cfg`）
- **自动检测**：`-filelist`、`-flow`、`-get_device` 可省略 `.hqprj` 路径，自动检测当前目录下的第一个 `.hqprj` 文件

## RTL 查询与实例层次（-rtl）

使用 HqFpga CLI 在临时目录分析当前源码，不依赖 GUI 缓存，不执行布局布线。已实测 3.1.1 FT121726。默认选当前目录唯一的 .hqprj，也可显式传入工程。源码运行时以 `python -m hqbuddy` 替换 `hqbuddy`。

```powershell
hqbuddy -rtl deps selftest.hqprj --json
hqbuddy -rtl tree selftest.hqprj --json
hqbuddy -rtl params u_controller.u_cmd_fifo --base hex --json
hqbuddy -rtl macros --json
hqbuddy -rtl inactive --json
hqbuddy -rtl clocks --json
hqbuddy -rtl domains --json
hqbuddy -rtl view -o design.html
hqbuddy -rtl all -f rtl.f -family SEAL -top top -I include -D FAST=1 --json
```

- 无工程时，UTF-8 清单每行一个文件，按清单所在目录解析，忽略空行和以 # 或 // 开头的注释。-I 和 -D 可重复。工程模式读取启用的 FILE_SRC、TOP_MODULE、FAMILY、RTL_9 和 RTL_11，额外编译选项需显式提供。未读取 SDC、仿真脚本或推断 PLL 频率。
- Agent 建议先查 tree，再按需查 params，批量需求用 all 一次取得两阶段结果。--json 成功时标准输出为单个对象，失败返回非零。schema=1 按模块展开名索引 modules，children 映射实例名到展开名，保留 generate 名和参数化后缀。引用目标没有模块记录时视为原语或黑盒。文本树默认显示 6 层，用 --depth 调整。JSON 树仅保留从顶层可达的模块引用表。
- params 默认顶层，路径可带顶层名。包含 localparam。--base raw/dec/hex/bin/oct/ascii 保留 raw，支持十进制整数和 Verilog 带位宽的无符号 b/o/d/h 常量。ASCII 按高字节在前解读，保留声明位宽对应的字节，普通整数用最少字节，不可打印字节显示为 `\xNN`。负数 ASCII、含 X/Z 的常量和无法解析的文本保留原值。HTML 对至少三个可打印字节且含字母的整字节值自动选择 ASCII，可随时切回 RAW。
- macros 列出厂商记录的宏及位置，defines 单列命令行 -D。inactive 返回厂商 ifdefs 范围，可能随 include 重复。位置记录不保证宏在任意编译点都有效。
- clocks、domains 和 all 另起网表会话。仅按支持的 DFF、RAM 和 PLL 引脚、缓冲器、反相器和可匹配的子模块端口识别。不分析复位。domains 按模块内 bit 分组，cells 为本层负载，branches 引用子实例的局部 bit，count 汇总可追踪的负载单元。不同模块的 bit 编号不可直接比较。时钟列表可包含没有已知负载的 PLL 信号。此结果不能用于 CDC 签核。
- 同目录同文件主名的 .hqip、IP Creator 生成标记及 HqFpga Verilog 网表文件头用于识别 IP / NETLIST。识别为边界后保留参数和父层连接，不展开内部实例，也不计入内部时钟负载。厂商仍需读取原文件。无标记的网表可能按普通 RTL 处理。
- view 和 all 额外展示模块外的 RTL 逻辑。浅黄框按源码文件和行号分组，无位置时按内部数据连接、寄存器位组等近似合并。浅绿框表示 IP 或综合网表。logic 中的 @RTL 编号只在本层本次分析中有效，点击可查单元。网表优化可能改变原始 RTL 结构。HTML 按数据流分层布局，优先安排宽总线，反馈线和时钟不决定层级。超过 64 个框或 180 组信号的层次在 HTML 中作为整体，保留参数和端口，CLI 树和 all 仍可查询。
- view 输出独立离线 HTML（默认覆盖当前目录 rtl.html）。只显示 -hier 中从当前 Top 可达的实例树，网表仅补充可核实的直接连接。单击方框查看参数和连接，双击进入子层，每个实例的每个参数可独立切换 RAW、DEC、HEX、BIN、OCT、ASCII，当前页面内保留选择。棕色虚线表示识别出的时钟，可隐藏。点击连线显示信号名和位宽。框图搜索框按当前层可见的实例名、模块名、逻辑类型或信号名定位，忽略大小写。Enter / Shift+Enter 切换下一项 / 上一项，Esc 清空。右侧 I/O 标签列出端口、方向、位宽及已识别时钟。普通外部端口不画独立节点。RTL 单元用切角小框表示。无独立模块记录的实例作为叶节点显示。被打平的模块保留方框，缺线不代表未连接。网表导出失败时保留层次与参数。时钟查询另用网表，可能受优化、层次打平和未识别原语影响，请检查 warnings、coverage 和 unmapped。报告含本地路径和设计信息。


## 构建

从源码仓库一行命令完成编译并注册到 PATH：会先清理构建产物，再用 PyInstaller 打包，成功后自动将 `hqbuddy.exe` 复制到 `%APPDATA%\hqbuddy\` 并添加到用户 PATH：

```bat
python build.py
```

构建过程会自动安装 `hqfpga` 与 `ipcreator` 两个 AI skill，默认目标为 Kimi Code (`~/.kimi-code/skills/`)、Claude Code (`~/.claude/skills/`)、OpenCode (`~/.config/opencode/skills/`)、ZCode (`~/.zcode/skills/`) 和 Codex (`~/.agents/skills/`)。也可单独运行 `python install_skill.py --opencode` 等参数只安装到指定目标。

> **构建/安装完成后，首次使用前请先配置 HqFPGA 路径（见下）**，否则 hqbuddy 会一直提示 `no HqFPGA versions found`。

## 导出离线分发源码包

给无法访问 GitHub 的用户分发版本时，用一键导出脚本打源码包：

```bat
python export.py                 # 打包到仓库根目录
python export.py -o <dir>        # 指定输出目录
```

产出 `hqbuddy_v<版本>_src.zip`（约 2 MB），解压为 `hqbuddy_v<版本>/` 目录，内含 `build.py`、`hqbuddy/` 源码包、`templates/` 工程模板、`skills/`、`install_skill.py`、`README.md` 与 `LICENSE`。**包内不含 exe**——收件人在解压目录运行 `python build.py` 自行构建（需 Python 3.10+，PyInstaller 自动安装，构建后自动注册 PATH 并可选安装 AI skill），之后的首次使用配置与在线用户一致。

## ⚠️ 首次使用：配置 HqFPGA 安装路径（必读）

hqbuddy 必须知道你的 HqFPGA 装在哪，才能调用它。配置保存在 `%APPDATA%\hqbuddy\config.json`。

> **默认只扫描 `C:\` 根目录**。大多数用户把 HqFPGA 装在其它盘（如 `D:\`）或子目录，**若不配置，任何需要版本的命令都会失败**（GUI、`-flow`、`-cable`、`-insight` 等全部不可用）。

快速检查是否已就绪：

```bat
hqbuddy -root
```

能打印出版本根目录路径即已可用；若报 `Error: no HqFPGA versions found.` 则需按下面配置。

### 如何配置

方法一（推荐，用系统编辑器）：

```bat
hqbuddy -cfg
```

这会打开 `config.json`，把 `scan_path` 改成**包含你所有 `hqv*_xist_*_win64` 文件夹的父目录**。例如装在 `D:\tools\hqv3_xist_3.1.1_FT090526_win64`，则写成 `"D:\\tools"`（多个就列成数组）。保存后运行 `hqbuddy -root` 验证。

示例 `config.json`：

```json
{
  "scan_path": ["D:\\tools", "C:\\"],
  "selected_build": null
}
```

- `scan_path`：HqFPGA 安装根目录扫描列表，每个目录下会被查找 `hqv*_xist_*_win64` 文件夹作为可用版本
- `selected_build`：选中的版本 build，留 `null` 自动用最新版；用 `hqbuddy -build_sel` 交互选择

配置完成后：`hqbuddy -build_sel` 选版本 → `hqbuddy -root` 确认 → 即可正常使用。agent 无需人工开编辑器，直接改写 `%APPDATA%\hqbuddy\config.json` 的 `scan_path` 字段即可（详见 hqfpga skill 的 `references/hqbuddy.md`）。

## 使用方式

> 下文示例多以 `example/ddrc_native_demo.hqprj` 为例——该例程随开发板资料分发、**不在本仓库**，照抄时请替换为你自己的 `.hqprj` 路径。

### 查看版本

```bat
hqbuddy -v
```

### 提取 filelist

```bat
hqbuddy -filelist                          # 自动检测当前目录的 .hqprj
hqbuddy -filelist example/ddrc_native_demo.hqprj
hqbuddy -filelist example/ddrc_native_demo.hqprj -o filelist.f
hqbuddy -filelist -o filelist.f            # 自动检测 + 自定义输出
```

### 选择实现流程

**普通 FPGA 实现首选 Native**。只需综合时用 `-native syn`，需要布线结果时用 `-native route`，生成位流用 `-native bit`。脚本流程保留给需要定制、隔离输出或与既有自动化兼容的任务。两套命令保持原有语义。

| 需求 | 命令 | 工程目录下的输出位置 |
|---|---|---|
| 常规综合、布局布线、生成位流、GUI 接续 | `-native` | `hq_run/`，同时更新工程和 `hqprjUI.json` |
| 可编辑脚本、hook、综合覆盖、仅生成 BIN | `-flow` 只生成脚本，`-build` 生成并执行 | `hq_tcl/` |
| 参数搜索 | `-seed_sweep`、`-build -looptdo` | `hq_opt/` |

两条流程可以在同一工程中分别使用。它们不共享断点。切换流程前先等当前任务结束。`-report hq_tcl` 和 `-report hq_run` 可以分别核对产物，直接在工程目录运行 `-report` 时按最新报告选择来源目录。Native 校验失败时先检查原因，避免从另一套流程误取旧产物。

### 原生后台流程（3.55.0）

无需启动 GUI。使用所选安装的 hqfpga.exe 和配套 Tcl，每个阶段使用独立进程，命令会等待执行完成。已验证 Windows HqFPGA 3.1.1 FT121326，其他版本会提示兼容性风险。当前支持 `OUT_DIR=hq_run`，请确保工程使用独立目录，运行前先关闭该工程的 GUI。

```bat
hqbuddy -native syn demo.hqprj       # 完成综合和映射
hqbuddy -native route demo.hqprj     # 接续至布局布线，随后可打开工程在 GUI 中生成位流
hqbuddy -native status demo.hqprj    # 校验已保存的阶段、输入和产物
hqbuddy -native demo.hqprj           # 默认目标 bit，补齐缺少的阶段
hqbuddy -native route -rebuild       # 归档旧结果，从综合重新执行至布局布线
```

- 当前目录只有一个工程时可省略路径。已完成的目标经校验后跳过。每次成功后保存阶段日志、报告、断点和界面状态。原始引擎日志和校验清单位于 `hq_run/.hqbuddy/`。
- 工程锁存在时拒绝执行。请等命令返回后再打开 GUI，运行过程中不支持并发接管。`status` 检查上次已验证的阶段，不能用于实时监听。Ctrl+C 可中断当前引擎。
- 工程、已登记输入、工具或已记录产物变化时停止续跑。GUI 保存后的修改、其他流程创建的 `hq_run`、未完成的残留产物都可能要求 `-rebuild`。此选项将已有输出目录内容移入工程下的 `.hqbuddy-backups/<时间戳>/hq_run/`，并备份当时的工程和界面配置。不会自动清理归档。
- 原生流程依赖官方工程设置，不注入 `-synopt`、hook 或手工修改的流程脚本。复杂 IP、未登记的外部依赖及跨版本断点尚未充分验证，依赖变化时请显式重建。
- **UPC 请使用规范形态**：`phycst.pin.set {信号} 球名 -attr "IO_TYPE=LVCMOS33"`（每脚一行）。球名可先用 `hqbuddy -udev <器件> --pkg` 核对；时钟脚需选时钟专用/差分 P 端脚（pkg 表中带 `CLK`/`DIFFM` 的 desc）；同 bank 的 IO_TYPE 要与 bank 供电兼容，否则 route 阶段报 `PHY-CST-052`。注意 `set_property LOC ... [get_ports ...]` 风格的 UPC 能通过 `-prj check` 和 syn 阶段，但 route 阶段会被引擎拒绝（`get_ports` 属 SDC 命令，不在 sdc 上下文中）。阶段失败时命令会给出完整日志路径和首个 ERROR 摘要。

### 执行 Flow（生成 TCL）

自 3.55.0 起，`-flow` 和 `-build` 在工程旁的 `hq_tcl/` 下转换和执行，脚本、日志、报告、XPN 和位流都默认写入该目录。相对 `-o` 路径及脚本中的相对输出路径以该目录为基准。旧文件不迁移、不删除。

在工程目录运行 `hqbuddy -cmd run_hqprj.tcl` 或省略 `-sync_prj` 的脚本路径时，优先使用 `hq_tcl/run_hqprj.tcl`，不存在时回退到工程根目录。用 `-cmd ./run_hqprj.tcl` 可明确选择根目录旧脚本。

> `-flow` 只生成 `run_hqprj.tcl`；要**生成并执行脚本**用 `-build`（语法与 `-flow` 完全一致，含 `-looptdo` / `-bin_only [<name>]`）。

```bat
hqbuddy -flow                              # 自动检测当前目录的 .hqprj
hqbuddy -flow example/ddrc_native_demo.hqprj
hqbuddy -flow example/ddrc_native_demo.hqprj -o my_output.tcl
hqbuddy -flow -o my_output.tcl             # 自动检测 + 自定义输出（-o 位置无关）
```

**looptdo 模式**：移除 packing / placement / routing / bitgen 阶段，改用 `design.looptdo` 随机搜索优化参数（在生成的 TCL 中找不到 `design.flatten` 综合段时会明确报错，不会静默退回普通流程）。

- `-flow -looptdo` **仅生成脚本**，默认写入独立文件 `hq_tcl/run_looptdo.tcl`（不覆盖普通 `run_hqprj.tcl`，显式 `-o` 仍可用），并打印可执行命令；SDC/UPC 会复制到脚本旁的 `looptdo_constraints/` ASCII 安全文件名，避免厂商 `design.looptdo` 对空格/中文/方括号路径的解析问题（原工程约束不改动）。
- `-build -looptdo` 在 `hq_opt/` 隔离工作区执行搜索并走统一验收/发布流程，不写 `hq_tcl/run_hqprj.tcl` 或普通流程日志。默认 `-n 1`（期望收集的合格结果数）、`-j 2`（并行任务，按内存保守选择）、`-timeout 1800`（单任务秒数），另设 `-max_time`（全局运行秒数上限，默认 3600）与 `-max_attempts`（尝试上限），`-slack`/`-hold_slack` 默认 0；`-ins`/`-ins_x` 当前仅导出候选。已在本机 HqFPGA 3.1.1 FT121726 验证 `-slack/-hold_slack/-timeout/-rundir/-j/-n`；其他版本请以本机 `help design.looptdo` 为准。

```bat
hqbuddy -flow -looptdo                     # 自动检测当前目录的 .hqprj，只生成 run_looptdo.tcl
hqbuddy -flow example/ddrc_native_demo.hqprj -looptdo -o my_looptdo.tcl
hqbuddy -build -looptdo -n 1 -j 1 -timeout 90 --json example/ddrc_native_demo.hqprj
```

### 统一优化扫描工作区（hq_opt 与 -opt）

`-seed_sweep` 与 `-build -looptdo` 共用工程根目录下唯一的 `hq_opt/`，旧 `seed_sweep/`、`seed_sweep_ins/`、`hq_tcl/looptdo_run/` 保持原样、不自动迁移也不按猜测路径删除；下载器备注 `.hqbuddy_dl_notes.json` 不会被清空。

```text
hq_opt/
  summary.csv  summary.json       最近一次完成批次的摘要（CSV 带 BOM，Excel 可直接打开）
  best/                           当前选定且验收通过的普通候选（<工程名>.bin、<顶层>.xpn、manifest.json）
  best_insight/ best_insight_x/   Insight / Insight X 候选分开存放，不互相覆盖
  .work/
    logs/                         命令调用日志
    runs/<run_id>/
      manifest.json               工程绝对路径、来源流、工具版本、输入指纹、命令/随机参数、起止时间
      logs/                       synth/seed 或 looptdo 子进程日志
      seed/seed1/...              多种子厂商原始内部文件
      或 looptdo/t0/...           design.looptdo 任务目录（任务 ID 不当作 seed）
```

- **验收与排名**：仅有当前 `run_id` 对应任务目录内的产物可用；检查进程返回码、厂商错误/完成标记、BIN 头设计与器件、非空、最终布线 XPN（排除 `aft_pack.xpn`/`aft_place.xpn`，不使用工程 `OUT_DIR` 或其他候选补缺）及时序报告来源。状态分为 `qualified` / `timing_violation` / `timing_unknown` / `incomplete` / `tool_failed`；默认 setup 与 hold 均 ≥ 0 ps 且产物验收通过才推荐，合格集按 setup 降序、hold 降序、候选编号升序选 best。setup/hold 单位为 ps（多路径/多时钟取最差），Fmax 单位 MHz 取自 `fmax.rpt` 仅供参考、缺失为 `null`。
- **原子发布与失败保护**：摘要与 best 先在 `.work/staging/` 生成再原子替换；失败或部分失败非零退出并保留每项状态；无合格候选时本轮 `best=null` 并在摘要中给出保留的上一轮 best `run_id`（旧 `best/` 不被冒充）。默认自动保留最近 5 个历史批次（保护选中结果、活动任务和备注），`-opt clean --dry-run` 预览清理。
- **锁与取消**：`hq_opt/.work/opt.lock` 覆盖运行、发布和清理；同工程并发被拒绝，中断/取消会终止本次子进程、清理共享 UDB、释放锁并保留可诊断 manifest/日志。
- **Agent 接口**：`-opt status|list|select <candidate>|clean` 支持工程路径、`--run <run_id>`、`--keep N`、`--dry-run` 和 `--json`；`--json` 时 stdout 只有一个对象（`ok/code/result/log`，错误含 `error`），工具日志单独保存在 `logs/`。`select` 会重验 BIN/XPN/日志哈希、工程/器件和输入指纹。
- **Insight / Insight X 与 XPN/ECO**：`-seed_sweep -ins` 只复用已验收的新鲜插桩输入（校验探针映射、插桩网表、DDF 与输入/刷新指纹，不刷新或覆盖正式调试会话）；`-ins_x` 复用当前验收的 Insight X 构建并校验新鲜度、联合 IP 契约与探针映射；两者当前仅允许导出候选，不支持直接 `-insight program/capture` 或 `-insight_x program/read/capture/release`。`-xpn export --opt`（或 `--run ID --candidate ID`）将选定候选导出到工程级 `hq_xpn/` 并在 manifest 记录来源 `run_id`/任务 ID/哈希；`-xpn inspect`/`-xpn2bin`/`-eco` 也可加 `--opt`，不会在 `best/` 或候选目录下嵌套 `hq_xpn/`。`-seed_sweep -ins -ins_x` 等不支持组合在启动前拒绝。

**bin-only 模式**：只生成 `.bin` 比特流，不产生中间文件，可自定义 bin 名称（默认与 `-flow` 一致）。bin 名与工程路径不会混淆：`-bin_only` 后紧跟 `.hqprj` 时按工程路径处理，工程缺省时自动检测：

```bat
hqbuddy -flow -bin_only                    # 自动检测，默认 bin 名称
hqbuddy -flow -bin_only my_bitstream.bin   # 自动检测工程 + 自定义 bin 名
hqbuddy -flow example/ddrc_native_demo.hqprj -bin_only my_bitstream.bin
```

### OOC 综合（单一网表、不插 IO buffer，-ooc）

> `design.tdomap` 实际是 `design.lo.timing` + `nl.ioinsertion` + `design.map` 三步的组合；加上 `-no_ioins`（官方 hqprj2tcl 流程自带、命令 help 未列）即跳过"为顶层端口自动插入 IO 单元"这一步。`-ooc` 只截取 `run_hqprj.tcl` 的综合段（`design.analyze → design.rtlsyn -top → design.tdomap -no_ioins → nl.write`）执行，输出恒为**一个** `.v`。

```bat
:: 整个工程综合成单一网表（文件表/器件/综合选项取自工程，顶层缺省 TOP_MODULE）
hqbuddy -ooc example/ddrc_native_demo.hqprj

:: 一个或多个 .v 源文件 + 指定顶层（必须 -top；-device 缺省取当前目录 .hqprj 的器件）
hqbuddy -ooc -top ddrc_operator_native a.v b.v c.v
hqbuddy -ooc -top my_mod -device SA5T-100-D0-7FA676CI src\my_mod.v src\sub.v -I src\inc

:: 工程文件表不变、换一个模块作顶层；-o 指定输出文件或输出目录
hqbuddy -ooc -top pattern_gen example/ddrc_native_demo.hqprj
hqbuddy -ooc -o build\my_net.v example/ddrc_native_demo.hqprj
```

- **输入（二选一，不能混用）**
  - 一个 `.hqprj`：省略时自动探测当前目录唯一工程；文件表/器件/综合选项取自工程（含 `-synopt` 工程级覆盖）；`-top` 缺省 `TOP_MODULE`，可换成工程内其它模块作顶层；此时不可用 `-device`。
  - 一个/多个 `.v`：必须 `-top`；目标器件取 `-device`，否则取当前目录唯一 `.hqprj` 的器件；综合选项为新建工程默认值（要走工程设置就把 `.hqprj` 作为输入）。**只按给定顺序分析给出的文件**——某文件 `` `include `` 进来的宏只对它之后的文件可见，依赖别处宏的文件要排在后面（否则报 `SFE-E-34` 标识符未声明，命令会给出此提示）；裸名 `` `include `` 用 `-I <dir>`（可重复）指定搜索目录。
- **输出**：缺省 `<工程目录|当前目录>/ooc_synth/<top>_rtl.v`；`-o <dir>` 换目录（自动创建，文件名仍 `<top>_rtl.v`），`-o <file>.v` 指定文件（不能是输入文件之一）。同目录保留 `<top>_rtl.rpt`（映射后资源/单元报告）、`<top>_rtl_pre.rpt`（映射前单元报告）与 `<top>_rtl.tcl`（实际执行的脚本，自包含绝对路径，可在该目录用 `hqbuddy -cmd` 重跑）；工程目录本身不受影响。
- **网表形态**：`nl.write` 输出的是**扁平**网表——只有一个 `module <top>`，子层次逻辑全部内联、信号名带 `\实例名/` 前缀（与官方流程的 `<top>_rtl.v` 是同一类产物）。子模块作顶层时其输入端口悬空属正常，所驱动的逻辑不会被优化掉。
- **IO buffer 自证**：RTL 若自己例化了 IO 原语（如 DDR IP 的 `xsIOBB`/`xsIOBO`），它们原样保留，所以"没插 IO buffer"不能读成"网表里 IO 单元数为 0"。`-ooc` 在 `design.rtlsyn` 之后与 `design.tdomap` 之后各取一次 `nl.report` 的 IO 单元计数，再数一遍写出的网表文件：三者相等才打印 `[OK] ... 映射前后 N -> N`；映射后多于映射前说明 `-no_ioins` 未生效，报 `Error:` 并以 1 退出（网表保留供排查）；报告缺失、无法证明时同样非零退出。
- 综合是确定性的：同输入重跑，网表逐字节一致（仅文件头时间戳行不同）。

### 反向同步 TCL → 工程（-sync_prj）

> `-sync_prj` 把 `-flow` 生成的 `run_hqprj.tcl`（hqprj2tcl 输出）**反向写回 `.hqprj`**：手改 TCL（effort、综合/时序选项、源文件清单、器件、top、bitgen 选项……）后一键同步回工程，GUI 打开即为 TCL 所描述的状态。

```bat
hqbuddy -sync_prj                                        # TCL 缺省 <prj_dir>/hq_tcl/run_hqprj.tcl；.hqprj 缺省取 TCL 头注释里的源工程路径（其次自动检测 cwd）
hqbuddy -sync_prj script/run_hqprj.tcl prj/selftest.hqprj
hqbuddy -sync_prj prj/selftest.hqprj                     # 只给工程：TCL 取 hq_tcl/run_hqprj.tcl
```

**语义**：只更新 TCL 实际表达的设置，逐键输出 `[SET]` 变更报告，其余键原样保留；结尾重建 FILE_TIME/FILE_TIME_CST。器件名按 `DIE-速度+封装+温度` 拆回 DIE/SPEEDS/PACKAGES/CONDITION，多条 SDC/UPC 按 `{...}` 列表展开。RTL_11、MAP_1..4、PLACE_2..6、ROUTE_2..4、BGEN_13 等 hqprj2tcl 从不导出的键不在同步范围。已验证 round-trip：`hqprj2tcl` → `-sync_prj` → 再 `hqprj2tcl` 与原 TCL 逐行一致。

### XPN 导出与生成 BIN

在只有一个工程的目录，先运行 `hqbuddy -xpn`，再运行 `hqbuddy -xpn2bin`。结果集中放在工程旁的 **`hq_xpn/`**。生成 BIN 默认不操作板卡。多个候选时交互终端可选编号，脚本请明确指定输入。

```powershell
hqbuddy -xpn                                    # 普通工程，导出后打开 XPN
hqbuddy -xpn demo.hqprj --build -no_open        # 需要时补齐 -native route
hqbuddy -xpn -ins                               # 原生 Insight
hqbuddy -xpn -ins_x                             # 当前验收通过的 Insight X 构建
hqbuddy -xpn2bin hq_xpn/demo.xpn
hqbuddy -xpn2bin hq_xpn/demo.xpn --dl           # 明确要求下载
```

- 普通和原生 Insight 分别使用 `hq_run`、`hqins_run/hq_import/hqins_impl` 的 route dump。Insight X 使用当前构建的顶层布线 XPN。三条路径的默认文件名分别为 `demo.xpn`、`demo_ins.xpn`、`demo_ins_x.xpn`。已有有效探针工程或调试配置时，两种调试流也可加 `--build`。仅有 `hq_tcl` 结果时直接指定其中的布线 XPN。
- 外部输入的 BIN、ECO 结果默认写到输入文件旁的 `hq_xpn/`，输入已在该目录时直接复用。导出或转换可加 `-o` 指定路径，相对路径从当前目录计算。覆盖未管理或手工改动的输出需显式 `--overwrite`。
- `hq_xpn/.work/` 保存清单、单份压缩查询索引、有限的回滚记录和最近一次厂商失败日志。每次工具调用使用独立临时目录。修改后会撤下失效的默认 BIN，显式另存的文件由用户管理。请保留基线与工作目录一起使用。
- 从 XPN 重生成的 BIN 可能省略器件条件后缀，长度与原构建也可能不同。通过头部核对和 bitgen 只能确认可生成位流，不能证明功能、时序或逐字节等价。ECO 下载会使原有联合调试下载记录失效。

### Agent 网表分析与 ECO

所有命令可加 `--json`，输出单个对象并关闭自动打开。先检查退出码及 `ok`，成功读 `result`，失败读 `code`、`error`。列表使用 `--limit`、`--offset`，下一页偏移见 `next`。下例假定只有一个基线，否则分析及 ECO 命令加 `--xpn hq_xpn/demo.xpn`。

```powershell
hqbuddy -xpn inspect hq_xpn/demo.xpn --json
hqbuddy -xpn find u_ctrl --type FF --limit 10 --json
hqbuddy -xpn cell 'u_ctrl/state_reg[0]' --json
hqbuddy -xpn net 'u_ctrl/enable' --json
hqbuddy -xpn trace 'u_ctrl/enable' --backward --depth 2 --json
hqbuddy -xpn clock --json
hqbuddy -eco plan patch.json --json
hqbuddy -eco apply patch.json --verify --json
hqbuddy -eco diff --json
hqbuddy -eco bin --json
hqbuddy -eco rollback --json
```

`patch.json` 示例，使用实际查询得到的完整实例名。建议将 plan 的 `before` 传给 apply 的 `--expect`，避免计划与执行之间的输入变化。

```json
[
  {"op":"force","instance":"u_ctrl/state_reg[0]","value":1},
  {"op":"lut","cell":"u_ctrl/decode","slot":"B6LUT","equation":"(B1@B2)"}
]
```

`force` 改变 FF 的 D 输入，时钟、使能和复位继续生效。当前限制在符合空闲资源条件的 SLICEL A/B 槽位。追踪以物理组件为单位，同一个 SLICE 可能打包了互不相关的逻辑。用 `-eco probe` 引出网络时须指定匹配的 `--io-type`，下载前仍须核对板级供电和连接。详细补丁、结构操作及限制见 [XPN 与 ECO 操作指南](skills/hqfpga/references/xpn.md)。

### 布线热力图

从**布线后**的 `.xpn` 物理网表生成 rtheatmap 查看器的输入 JSON（等价 GUI 打开 Routing Heatmap Viewer 时写入 `hq_temp/.rt_heatmap.json` 的过程），并自动拉起 `build/rtheatmap/rtheatmap.exe -w <json> -l <lang>` 打开热力图窗口。输入 XPN 必须含布线信息（每个 signal 带 `route` 段，即 `-xpn` 从布线后设计导出的、或流程 `xpn.write` 在 route 之后写的网表）——只有布局没有布线的 XPN 会生成全零热力图（命令会预先检测并警告）。生成完成后打印器件/线型/使用率摘要；`.cexpn`（流程内部二进制网表）不能作为输入。

```bat
hqbuddy -heatmap t2.xpn                    # 生成 t2_heatmap.json 并打开热力图
hqbuddy -heatmap                           # 当前目录只有一个 .xpn 时自动使用
hqbuddy -heatmap -o my.json t2.xpn         # 自定义输出 JSON 路径
hqbuddy -heatmap -no_open t2.xpn           # 静默生成 JSON，不拉起查看器（agent 用）
hqbuddy -heatmap -lang eng t2.xpn          # 查看器英文界面（缺省 chs）
```

典型工作流　`hqbuddy -native route` → `hqbuddy -xpn -no_open` → `hqbuddy -heatmap hq_xpn/demo.xpn`。布局和布线查看器也可显式传入该文件。

### 布局图 / 布线图查看器

与 `-heatmap` 同族的官方查看器流程（hqfpga 官方脚本 xpn_util.tcl 的 `gui_show_floorplan`/`gui_show_routing`），输入同样从**布线后** `.xpn` 生成，产物持久保留在 XPN 旁（官方脚本用完即删，hqbuddy 保留以便随时重开）：

- `hqbuddy -floorplan`：`xpn.read` → `dconv.dev2chipedit`/`dconv.xpn2chipedit` 生成 `<stem>_floorplan.cdev/.cexpn`（另有转换器自动生成的 `.cexpn.json` 辅助文件），拉起 `build/chipeditor/ChipEditor.exe -d <cdev> -x <cexpn> -lang <lang>` 打开布局图。**只需布局信息**——只有布局没有布线的 XPN 也能看。
- `hqbuddy -routing`：`xpn.read` → `rt.genRoutingResult` 生成 `<stem>_routing.json`（逐 net 的 pips/sink 走线详情，体积大，SA5Z-30 级设计约 30MB），拉起 `build/rtviewer/rtviewer.exe -d <part> -r <json> -l <lang>` 打开布线图。器件全名（如 `SA5Z-30-D2-8U256`）由 TCL 侧 `dv.info name` 自动获取。需要布线信息（命令会预检 route 段并警告）。

```bat
hqbuddy -floorplan t2.xpn                  # 生成 t2_floorplan.cdev/.cexpn 并打开布局图
hqbuddy -floorplan -o out/fp t2.xpn        # 自定义输出前缀（生成 out/fp.cdev/.cexpn）
hqbuddy -routing t2.xpn                    # 生成 t2_routing.json 并打开布线图
hqbuddy -routing -no_open t2.xpn           # 静默生成 JSON，不拉起查看器（agent 用）
hqbuddy -floorplan -lang eng t2.xpn        # 查看器英文界面（缺省 chs）
```

`-floorplan`/`-routing` 的 `-no_open`/`-lang`/`-o`/XPN 自动探测语义与 `-heatmap` 完全一致。生成命令需要 FT101726 及以上版本（更老版本未验证，失败时会透传 hqfpga 报错）。

### 时钟域 FF 位置提取

`hqbuddy -ffloc <clk_net>` 移植官方 `extr_slice_ff_loc` 工具：遍历时钟 net 的负载，取 SLICEL/SLICEM 中全部 FF 原语，输出 `物理位置  驱动信号名` 清单（如 `R22C32.A5FF    u_xx/reg[0]`，按位置排序）——做时钟区域约束、拥塞定位时的原始数据。只需布局信息，无需布线。

```bat
hqbuddy -ffloc wscanclk t2.xpn             # 提取 wscanclk 域 → t2_wscanclk_ffloc.txt
hqbuddy -ffloc wscanclk                    # 当前目录只有一个 .xpn 时自动使用
hqbuddy -ffloc wscanclk t2.xpn -o ff1.txt  # 自定义输出路径
```

完成后打印摘要（FF 数、slice 数、行列跨度）；时钟 net 名不存在或域内无 SLICE FF 时明确告警（net 名可用 `hqbuddy -xpn clock` 核对）。多个时钟域就多条命令各跑一次。

### Insight X 独立跨层调试（3.63.0）

`-insight_x` 在工程旁的 `hqins_x/` 独立展开 RTL，按实例路径引线，自动生成一个共用 JTAGF 的 VLA + VIO 核。源 RTL、原始工程、`hq_run/`、GUI 的 `hqins_run/` 保持原样。需要在原生 GUI 中继续调试时用下节的 `-insight`。两条路线共用物理板卡，切换位流后要重新下载。

**最短流程**　在含唯一工程的目录中执行，也可以在每条命令末尾附加工程路径。以下命令使用 [DDR 示例配置](templates/insight_x/ddrc_axi_demo.json)，先复制到工程目录。示例针对 IST115 的 ddrc_axi_demo，时钟 clk_in 为 25 MHz。

```powershell
hqbuddy -insight_x ls u_dq_err_check --json
hqbuddy -insight_x plan --config ddrc_axi_demo.json --json
hqbuddy -insight_x build --json
hqbuddy -insight_x program --json
hqbuddy -insight_x read --json
hqbuddy -insight_x capture --force --json
hqbuddy -insight_x capture --set enable=0 --set other=1 --when 'enable EQ 0 AND other EQ 1' --timeout 5 --json
```

**选择信号**　按 `ls` 返回的路径选普通标量、总线和降序切片。配置中的 `watch` 和 `drive` 是别名到实例路径的映射。相同模块的实例可单独选择。每个别名可读、可采样、可触发。未配置驱动时也可使用联合读回。可直接给出参数。

```powershell
hqbuddy -insight_x plan --clock ddrc_demo_top/clk_in --period-ns 40 --watch 'state=ddrc_demo_top/u_ddrc_operator/init_status[2:1]' --drive 'enable=ddrc_demo_top/u_ddrc_operator/u_dq_err_check/en'
hqbuddy -insight_x build
hqbuddy -insight_x status --json
```

- `plan` 展开并检查端点，成功后将配置写入 `hqins_x/config.json`。`build` 默认读取这份快照。修改外部 JSON 后重新传 `--config`。深度默认 1024，支持 256 至 65536 的 2 次幂。触发位置默认 128，使用 `--depth` 和 `--position` 调整。
- `build` 检查源文件、实际展开的 include、约束、IP、工具版本和配置，复用时核对位流及 IP 契约。强制重建用 `--rebuild`。每次实现有独立的 `run_*/` 目录，失败保留现场和上次验收结果。下载独立执行，时序违例默认拒绝，实验位流可显式 `program --allow-violation`。
- `read` 的 `values` 是实际探针快照，`active` 是已接管的端口和值。操作使用全局 JTAG 锁，核对下载记录、位流和板上 16 位构建标识。标识用于检测误连或重新配置，存在碰撞可能。
- `write enable=0 other=1` 持续接管，支持十进制、0x 和 0b。部分写保留其他端口的实际控制值。`release enable` 释放一路，`release` 释放全部。释放恢复原连接，无法撤销期间发生的状态变化。
- `capture --set enable=0 --when 'enable EQ 0'` 临时接管，在布防前生效，成功或超时后恢复原控制向量并回读。它不用于捕获接管瞬间的边沿。异常断电、进程被杀、断线可能中断恢复，重新连接后先 `read`，必要时 `release` 或重新下载。
- `trig 'state EQ 1'` 设置下次抓波条件，`capture --when '…'` 设置并抓波，`--force` 无条件采集。触发语法沿用 Insight，使用别名。返回原始 VCD、别名 VCD、变化次数、未知样本和偏移处的值。溢出时 `marker` 标明尾窗中的合成标记，`at_offset` 不能证明真实硬件触发时刻。
- **Agent 接口**　加 `--json` 时标准输出为单个 JSON 对象。先看退出码及 `ok`，成功取 `result`，失败取 `code`、`error` 和 `log`。触发超时返回 `trigger_timeout`，详细工具输出留在日志。不要并发修改同一工程。

**适用范围**　当前支持单时钟、单窗口、可展开的 RTL 和具名连接。驱动仅接受子模块完整输入端口，使用选择器切换原连接与 VIO，拒绝直接驱动内部寄存器、输出或已选采样时钟。控制向量在采样域经过两级寄存器，不提供多位跨时钟域握手。选择可安全接管的调试入口，避免直接控制复位、时钟和外部总线。示例强制校验使能可能置位错误锁存。工程中不能已有其他 JTAGF 或调试核。已在 FT121326、SA200K 上验证。独立探针登记和手工 IP 工程不自动迁移。请在未插入调试核的 RTL 工程上重新 plan、build 和 program。

### HqInsight 在线逻辑分析仪

前提：开发板已连接。选信号可以在 HqFPGA GUI 中完成，也可以全程用 CLI（`-init`/`-ls`/`-add`/`-del`）完成。

**与原生 GUI 接续（3.61.0）**　使用同一份工程和 `hqins_run`。GUI 保存并退出后再运行 CLI，命令结束后可重新打开 GUI。GUI 只选了采样信号时，可以直接用 `-add … -type both` 补充触发信号，CLI 会从信号库恢复缺失的普通采样探针及切片。运行前至少需要一个可触发信号。时钟频率按 GUI 的单个 MHz 数值保存。更改切片、采样寄存器或预存设置后重新执行 `-run` 并下载。首次使用新版构建清单会重建一次。

已选的普通信号可用 `-edit` 修改切片或类型，省略类型时保留原类型。恢复整条总线时显式给出完整范围。多个已选模块中有同名信号时，`-edit` 和 `-del` 需要 `-module`。同名信号只能有一个触发源供按名布防。单比特切片可以使用边沿触发。改变探针后重新实现、下载并设置触发条件。

GUI 保存可能把 DDF 周期恢复到 10 ns、将全部比较器置为忽略，同时保留原触发表达式。CLI 抓波前会按工程频率校正该默认周期。如果状态提示比较器已重置，请重新执行 `-insight -trig`，或用 `-capture -force` 无条件采集。此流程仅使用原生 Insight 调试核，独立联合 IP 流程见后文。

```bat
hqbuddy -insight -init                     # 初始化 HqInsight 工程（elaborate 设计，无需 GUI）
hqbuddy -insight -refresh        # 改了 RTL/IP（逻辑或属性）后原地重建插桩产物，自动重插桩、保留信号选择
hqbuddy -insight -ls [关键字]              # 列出设计信号（* = 已选入，含层次路径）
hqbuddy -insight -add dq_err -clk aclk -type both     # 添加信号（sample/trigger/both）
hqbuddy -insight -edit 'init_status[2:1]' -module 'ddrc_operator_axi[1]' -type both
hqbuddy -insight -edit init_status -type sample   # 只改类型，保留切片
hqbuddy -insight -del rst_n -module ddrc_demo_top # 同名信号按模块删除
hqbuddy -insight -del dq_err               # 移除信号
hqbuddy -insight -add nested_count -module layer_branch[1]   # 参数化模块按实例标签消歧（[1]/[2]…，-ls 可见）
hqbuddy -insight                           # 查看 HqInsight 工程状态（信号/触发条件）
hqbuddy -insight -trig                     # 交互式设置触发条件
hqbuddy -insight -trig "dq_err EQ 0"       # 参数式设置触发（EQ/GT/LT/NE/LE/GE）
hqbuddy -insight -trig "dq_err RANGE 1 10"           # 范围触发（RANGE=开区间；另有 RANGE_C 闭区间、RANGE_LC/RANGE_RC 单边闭）
hqbuddy -insight -trig "usr_clk RISE"                # 边沿触发（RISE/FALL/BOTH/X）
hqbuddy -insight -trig "state EQ 4 AND dq_err EQ 0 AND busy RISE"   # 多条件链（AND/OR，可 NOT/--negate）
hqbuddy -insight -capture                  # 布防并等待触发，抓取波形（默认超时 60s）
hqbuddy -insight -capture -timeout 120     # 自定义超时
hqbuddy -insight -capture -force           # 强制触发，立即抓取
hqbuddy -insight -run                      # 插桩新鲜度检查（清单指纹）→ 输入未变且已发布产物完好时全量跳过；需要时自动重插桩 → 私有目录分阶段实现（synth/pack/place/route/bitgen 逐段验收）→ 通过才发布 .bin；不弹下载器
hqbuddy -insight -run --reuse-only         # 严格复用：输入有任何变化即非零退出，不重建
hqbuddy -insight -run --legacy             # 旧官方流程兜底（run_hqprj2hqins_flow wrapper + 下载器窗口看护）
hqbuddy -insight -program                  # 下载已验收位流（清单 hash 校验；时序违例默认拒绝，--allow-violation 放行实验位流）
hqbuddy -insight -sample-period 25         # 显式指定采样时钟周期（ns），对齐 ddf/hqins 并修正 VCD 时间轴
hqbuddy -insight -selftest                 # 回归自测：布防 sig EQ 128 → 抓取 → 校验样本连续且 +1 递增
hqbuddy -insight -selftest -signal cnt -value 200    # 指定信号与比较值
```

`同信号多条件会自动折叠为单比较单元（硬件每信号仅一个比较单元）：AND 链按交集
折叠（`EQ 5 AND NE 5` 等恒假组合直接报错），OR 链按并集折叠（`RANGE_C 1 3 OR
RANGE_C 4 6` → `RANGE_C 1 6`、`RISE OR FALL` → `BOTH`）；并集不连续或恒真等单
比较单元无法表达的表达式会被拒绝并说明原因，而不是静默丢弃某个条件。

-selftest` 面向确定性计数器类设计（采样的信号每拍 +1），一条命令验证
"下载 → 布防 → 触发 → 抓取 → VCD 样本完整性"整条链路；HqFPGA 升级后先跑它。

`-capture` 输出中的 `pointer` 是触发后 LA 写指针位置、`overflow=True` 表示存储器
写满后继续覆盖采集（此时导出的是环形缓冲整窗 1024 样本）；`-verify` 结论行给出
样本数、触发索引（应等于布防偏移）与时间戳连续性判定。VCD 时间轴按采样时钟周期
标注（自动从 SDC 对齐或 `-sample-period` 指定）；板上构建与当前不一致时会有
明确警告且时间轴/触发索引可能失真，此时退出码仍为 0（波形可用但带警告）。

改了代码或探针后的重建路径：改了 IP/RTL（逻辑**或属性** keep/HQ_LOC 等，**含 IP 仓库内部 include 的文件**——任何文件清单 staleness 检测都看不住）→ `hqbuddy -insight -refresh` 原地重建 `insight_ip.v` + `hq_import_with_bscan.v`（总是先重新插桩刷新信号库——早期跳过 elaborate 的快路径会静默丢属性改动，3.19.0 起移除；信号选择与触发条件保留，等价 GUI 保存）；增删信号 → `-insight -add/-del`（快速重建，**改过 RTL 属性后先 -refresh 再用**，add/del 同链不刷新信号库也会丢属性）。之后都需 `-insight -run` 重新生成插桩 bitstream 并用 cable.exe 下载（`-run` 只实现现有插桩网表、绝不重新探针插入，网表比源文件旧会警告；已自动关闭流程末尾拉起的 hqdnload 窗口）。注意：插桩探针只能 tap 综合后仍存在的 net——若触发信号被综合吸收，任何触发条件都不会命中（详见 `skills/hqfpga/references/insight.md` 的“插桩探针陷阱”）。

抓取成功后生成 VCD 波形（`hqins_run/hq_import/<top>_insight_0_ww.vcd`），并打印触发时刻各信号的值。

### HQWave 波形查看（-wave）

在工程目录运行 `hqbuddy -wave`，直接打开最近一次波形。窗口独立运行，命令行可继续抓波，无需连接板卡。**再抓一次后按 Ctrl+L**，即可看到最新结果。

```powershell
hqbuddy -wave
hqbuddy -wave demo.hqprj
hqbuddy -wave --pick
hqbuddy -wave before.vcd after.vcd
```

- 可传入工程目录或 `.hqprj`。自动选择按修改时间比较目录下的 VCD、原生 `hqins_run/hq_import/*.vcd` 和 Insight X 的 `hqins_x/run_*/capture_*/signals.vcd`。忽略旧的 `*_flat.vcd`。未找到时弹出选择器。
- **打开和对照**　拖入 VCD 或按 Ctrl+O 添加标签页。用「最近波形」选择当前搜索目录的历史文件，F5 重读当前文件，Ctrl+W 关闭当前页。鼠标悬停标签可看路径。
- **读时间**　HQWave 横轴以标记为零点。底栏显示文件起点算起的光标位置、原始时间步长和相对标记的 Δt。例如第 128 拍、周期 40 ns 对应 5.12 μs。溢出尾窗里的标记不能当作硬件触发时刻，Insight X 有对应摘要时会显示「合成标记」。
- **文件与布局**　保留原始层次和时间戳。对于 HQWave 无法解析的 40 ns 等步长，只在临时副本里规范化单位，实际时间以底栏为准。关闭时按源路径保存布局到 `%LOCALAPPDATA%\hqbuddy\wave`，不在工程里写入副本或启动脚本。
- **运行环境**　Windows x64，使用所选 HqFPGA 安装内的 HqInsight `hqwave2` 和 Python 3.6 运行库，通过 Windows PowerShell 加载。已验证 FT121326、FT121726。该组件是厂商内部接口，其他版本可能不兼容。已移除 GTKWave 启动流程。

### 报告摘要（-report）

实现流程跑完后一条命令拿结果摘要（agent 必用；省去 grep 原始 .rpt）：

```bat
hqbuddy -report [<dir>|<.hqprj>]           # Fmax（各时钟）/WNS（PASS/FAIL/UNKNOWN）/资源利用率/bit 文件
hqbuddy -report . -paths 5                 # 另提取余量最小的 5 条时序路径（源自 slack 报告）
hqbuddy -report <dirA> --diff <dirB>       # 两轮实现报告对比（调参前后）
hqbuddy -report . --json                   # 机器可读输出（agent/脚本消费）
```

### 工程状态与错误定位（3.73.0）

以下命令只读，默认检查当前目录，也可指定工程目录或 .hqprj。省略 --json 显示文本。

```bash
hqbuddy -status demo.hqprj --json
hqbuddy -report errors demo.hqprj --json
hqbuddy -report routing demo.hqprj --json
```

- `-status` 汇总顶层、器件、时序、位流文件、布线和最新日志。分别核对 source、routing.log、latest_log.path 和各自的 freshness。各项可能属于不同构建，位流只列文件，不自动选择下载目标。
- `-report errors` 按修改时间选取最新 hqfpga.log 或 .hqbuddy 下的 syn、route、bit 阶段日志，提取 ERROR/FATAL、阶段、错误码、日志行和可识别的源码位置。空列表不能证明构建成功。布线查询跳过无关日志，最新布线中断时不会回退到旧成功记录。
- `-report` 和 `-status` 的 constraint_scope 列出工程启用的时序文件及报告对未约束 I/O、跨时钟路径的分析开关。false 表示该类路径不在分析范围内，null 表示无法确定。不能据此推算未约束端点数或判定 CDC 安全。
- 工程输入更新时 valid_for_current_design 为 false，其余情况为 null。时间戳无法证明构建一致，即使时序 PASS 也要核对时效。GUI 头文件清单按路径和时间戳配对解析。

### 编译依赖与布线收敛（3.72.0）

`-rtl deps` 在临时目录执行 `rtl.analyze` 和 `rtl.srcfiles.list`，支持工程或 `-f` 清单和 `-I`、`-D`。sources 是显式输入，files 是编译器列出的文件（按首次出现去重），additional 是额外读取的文件，如条件包含的头文件。unlisted 是未列出的显式输入，不能据此删文件。范围覆盖整次分析，不能推断 Top 可达性或直接 include 关系。

`-report routing [工程.hqprj 或目录] --json` 读取最近一次布线日志的最后一次布线，列出每轮未布线网络和超用引脚数量。仅在最后一轮两项均为零且出现 Done routing 时标记 converged。先检查 log 和 freshness，unconfirmed 不代表失败。

### 时序状态、报告来源和实例资源（3.71.0）

```powershell
hqbuddy -report clocks demo.hqprj --json
hqbuddy -report demo.hqprj -paths 5 --json
hqbuddy -rtl resources demo.hqprj --sort LUT --json
hqbuddy -rtl resources u_core.u_fifo demo.hqprj --json
hqbuddy -rtl resources --from-report hq_run/synthesis_hier.rpt demo.hqprj --json
hqbuddy -rtl resources --from-report analysis/hier.rpt --json
```

- `-report` 支持 GBK 中文建立 / 保持报告。JSON 中 `status.setup` 和 `status.hold` 分别为 PASS、FAIL 或 UNKNOWN。缺失项的 met 字段为 null，两项均缺失时 wns 为 null。状态只描述报告中的路径，不代表约束完整。FMAX 保留最慢时钟在首项，同时列出报告提供的其他时钟。频率不能代替时序余量。
- 从工程输出目录、hq_tcl、hq_run、工程根目录及 Insight 实现目录选择最近写入时序或资源报告的一个目录，不跨目录拼接。用 `source`、`files`、`other_sources` 和 `artifacts` 核对来源。可直接传报告目录。按工程文件、启用的源文件与约束、可用的 GUI 依赖清单检查时间戳。输入更新为 stale，缺输入或无法核实为 unknown，否则为 no_newer_inputs。同目录仍可能混有多轮构建，时间戳不保证源码一致。Agent 应先查 freshness 再引用结论。
- `-rtl resources` 要求完整器件型号，临时综合并映射，不跑布局布线。读取工程综合选项，支持 -I 和 -D。默认返回全部实例，按报告路径可查一个实例，支持 --sort LUT 等动态列名。resources 含子层资源，请勿跨层直接求和。self_resources 为本层独占值，原报告没有该列时为空。综合优化可能改变实例名和层次。--from-report 只读取已有层次报告，可附工程检查顶层及时效。普通 -rtl all 不附带综合。

### 框图资源、路径延迟与 IOREG

```powershell
hqbuddy -rtl view demo.hqprj --resources -o resources.html
hqbuddy -rtl view demo.hqprj --from-report analysis/hier.rpt -o resources.html
hqbuddy -report demo.hqprj -paths 5 --json
hqbuddy -report io demo.hqprj --json
```

- 普通 view 不额外综合。--resources 增加一次临时综合映射，--from-report 复用现有报告，二者互斥。右侧资源标签按实例完整路径和模块名匹配。顶层不符会报错，无法唯一匹配的实例不填零。资源只对应源码模块，不分摊给图中的逻辑块。
- -paths 按余量从小到大排列。报告有明细时提供起止时钟、数据路径、时钟到 Q、单元与布线延迟、逻辑级数、时钟偏差。wire_pct 为布线延迟除以数据路径延迟的百分比。时间统一为 ps，缺少的明细不推断。
- -report io 按修改时间查找可解析的 _place.xml、_place.rpt 或 res_place.rpt，读取实际管脚、方向、标准、Bank、VCCIO 和输入 / 输出 / 三态寄存器标记。空白用 null 表示未标注，不等同于未使用。核对 file、freshness 和 skipped 后再判断当前实现。

### FSM 状态机编码映射

```powershell
hqbuddy -fsm list --project demo.hqprj --json
hqbuddy -fsm show u_core/state_reg --project demo.hqprj
hqbuddy -fsm decode u_core 11 --project demo.hqprj --json
```

默认从当前目录查询，--project 可指定目录或 .hqprj。选择最近修改的 org_vs_imp.fsmap，按 .tostates 列出的寄存器从左到右拼接硬件位串（保留前导零），按 .fromstates 顺序返回原始编码列表。原始和硬件位宽可不同。同一实例多个状态机时请用 list 返回的完整名称。没有映射文件时不自动启动综合。解码历史波形前请确认文件属于对应位流，不能由此推断 RTL 枚举名称。

### 查看/修改器件

查看 `.hqprj` 当前使用的器件型号（格式：DIE-SPEED-PACKAGE-CONDITION）。

```bat
hqbuddy -get_device                         # 自动检测当前目录的 .hqprj
hqbuddy -get_device example/ddrc_native_demo.hqprj
```

修改 `.hqprj` 的器件型号，修改前会通过所选版本的 `dv_list.xml` 验证器件是否合法。修改 `.hqprj` 的同时，会自动同步修改工程中直接使用的 `.hqip` IP 配置文件中的 `device=` 字段。

**注意**：此功能仅支持直接加入到工程中的文件（即 `.hqprj` 的 `FILE_SRC` 中列出的文件），不支持通过 `include` 等方式间接引用的文件。

```bat
hqbuddy -set_device                                   # 交互式搜索并选择器件
hqbuddy -set_device SA5T-100-D0-7F676CI
hqbuddy -set_device SA5T-100-D0-7F676CI example/ddrc_native_demo.hqprj
hqbuddy -set_device example/ddrc_native_demo.hqprj    # 指定工程 + 交互式选择
```

带尾杠的条件段写法（如 `SA5Z-50-D0-7F484-C`，SoC 例程/数据手册常见）会被自动归一化为 dv_list 的规范形式（`...7F484C`），`-new_prj -device` / `-get_pin_bank -device` 同样接受。

不指定 `part` 时进入交互式器件列表：上下键选择、输入关键字模糊查找，选中项带箭头标记。

查询引脚所属 IO bank（器件缺省取当前目录 `.hqprj`，也可 `-device` 显式指定）：

```bat
hqbuddy -get_pin_bank A4
hqbuddy -get_pin_bank A4 -device SA5Z-30-D1-8U213C
```

### 器件原生报告（'udev.*）

调用所选 HqFPGA 版本的原生 `'udev.*` 命令导出**器件级**信息（只需器件、无需设计网表）。目标可以是 `part` 或 `.hqprj`（取工程器件）；两者都省略时先探测当前目录唯一 `.hqprj`，没有则进入交互式器件选择器（上下键 + 回车，支持模糊搜索）。

```bat
hqbuddy -udev                                   # .hqprj 或交互式选器件，三件套全出
hqbuddy -udev SA5Z-30-D0-8U324C                 # 指定器件
hqbuddy -udev my.hqprj --pkg                    # 工程器件 + 只出封装管脚
hqbuddy -udev SA5Z-30-D0-8U324C --arch --fmt csv
hqbuddy -udev SA5Z-30-D0-8U324C -o out_dir      # 指定输出目录（默认当前目录）
```

输出（`<part>` 前缀命名）：

| 选择 | 文件 | 内容 |
| --- | --- | --- |
| `--arch`（默认含） | `_arch.txt` / `_arch.html` / `_arch_tiles.csv` + `_arch_sites.csv` | tile 架构图：`--fmt html`（默认）出着色网格地图（tile 类型配色 + site 名称图 + 资源 Count 表），`csv` 出 36×N 网格两份，`text` 为原生全量文本 |
| `--iotype`（默认含） | `_iotype.txt` | 各 bank 支持的 IO 电气标准表（表格同时回显到终端） |
| `--pkg`（默认含） | `_pkg.txt` + `_pkg.csv` | 封装管脚：IO/site/tile/bank/desc（CSV 供 Excel 筛选） |
### 管脚位置图（-pinmap）

把 `.upc` 里的管脚分配画成一张自包含的 HTML 位置图，回答“这组管脚在芯片的哪条边、哪个 bank、离硬核多远、每个球在哪个 tile 的哪个 site”。只需器件和约束，**不需要实现过的设计**。

```bat
hqbuddy -pinmap                                  :: 当前目录唯一 .hqprj 的 UPC，全部 pin.set
hqbuddy -pinmap my.hqprj -match em_ddr_          :: 只画信号名以 em_ddr_ 开头的管脚
hqbuddy -pinmap my.hqprj -match em_ddr_ -bank 8,9,10
hqbuddy -pinmap board.upc -device SA5T-200-D0-7H676CI   :: 裸 .upc（器件须由 -device 或当前目录 .hqprj 给出）
hqbuddy -pinmap my.hqprj -no_open -o out/pinmap.html    :: 不开浏览器（agent 用）、指定输出
```

选项（位置无关）：`-match <前缀|通配符>` 按信号名筛选（全名或层次路径的末段；等于/前缀/glob 任一命中）；`-bank <b[,b..]>` 只画这些 bank（与 `-match` 是“与”的关系）；`-device <part>` 覆盖/提供器件；`-o <out.html>` 输出路径，缺省 `<工程名>_pinmap.html`（直接覆盖）；`-no_open` 不自动用浏览器打开。

页面内容：

| 区块 | 内容 |
| --- | --- |
| IO 行全貌 | 该 IO 行按器件架构网格的真实列间距等比画出：所画 bank 的 tile 着色，含所选管脚的 tile 用其分组颜色描边；夹在 IO tile 之间的硬核 tile（DDRCTRL 等）画成红色块并标名字 |
| Bank 明细 | 每个（有所选管脚的）bank 一张：每个 IO tile 一列，site A–D 自上而下四格，格内是信号短名（`DQ58`、`DQS7`、`ADDR3`），格下是 site 字母 + 球号；bank 两侧红色粗线是 bank 边界；向两侧多看最多 16 列，把紧邻的硬核 tile 一并画出，但不会越过别的 bank |
| 封装球图 | BGA 顶视图（A1 在左上角），同一套配色；非 BGA 命名的封装自动省略 |

配色：按信号基名（去掉 `[n]`）分组，各组去掉公共前缀后作为短名（`em_ddr_dq`/`em_ddr_dqs` → `DQ`/`DQS`）。名字含 `dqs`/`dq`/`addr`/`ba`/`dm`/`clk` 关键词的分组用固定颜色（依次品红、蓝、绿、浅绿、紫、琥珀），其余按管脚数从调色板取未用色——存储类总线在不同设计里颜色一致，且 DQS 永远不会落进 DQ 的颜色。

N 端：IO_TYPE 是差分标准（`…D_R`、`…D`、LVDS/TMDS/PPDS/RSDS 系列）的管脚通常只约束 P 球；N 球取同一 IO tile 的配对 site（A↔B、C↔D，SA5T-200-D0-7H676CI 全部 192 个 DIFFM 球成立），封装功能标签（`BDQSn_k`↔`BDQSNn_k`）作为兜底。N 端用白色虚线框并标 `…N`，页面和终端摘要都注明“UPC 未约束”。

注意：坐标是 HqFpga 器件架构坐标（`'udev.report` 网格），**与封装朝向的对应关系未核对**，图上的“上边/下边”是网格行号的说法；site A–D 按字母排列，未对应实际物理排布。球不在封装表、或所在 tile 不在 IO 行上的管脚无法定位，会打 Warning 且不画。UPC 求值会记录 `phycst.*`、`ioh.*`、`bank.*` 三族命令（3.54.0 起 `bank.*` 也被记录；此前含 `bank.dci_cascade` 的 UPC 求值会失败，同样影响 `-pin2csv`）。


### 编译 XiST 仿真库

自动将 XiST 原语仿真库编译到 ModelSim/QuestaSim 中。默认自动检测所选版本的 HqFPGA 根目录，也可以手动指定。

```bat
hqbuddy -simlib                            # 自动检测 HqFPGA 根目录
hqbuddy -simlib C:/hqv3_xist_3.1.1_FT122026_win64
```

**过程与严格性（3.74.0 起）：**

1. 在干净的临时工作目录和复制的本地 `modelsim.ini` 中编译，不向 HqFpga 安装目录写入脚本或中间文件
2. 分别编译 `XiST_SEAL`、`XiST_SEALION`、`XiST_SHARK`；每个 `.v/.vp` 单文件失败先尝试 `-sv` 重试，仍失败即计为失败，**任一模型编译失败都会使 `-simlib` 非零退出**（不再静默跳过吞错）
3. 全部通过后才原子替换旧库目录（失败保留原有可用库），向每个库写入 `XiST_simlib.json` 编库记录（ModelSim 版本、官方模型路径/SHA-256、编译时间、警告与日志），并更新 ModelSim 根目录 `modelsim.ini` 的 `XiST_<家族> = $MODEL_TECH/../XiST_<家族>` 映射、移除旧版单库 `XiST` 映射

**依赖**：需要 ModelSim/QuestaSim（`vlib/vmap/vlog/vopt/vsim`）在 PATH 中，或在 `config.json` 设置 `"modelsim"`。`-soc doctor` 与 `-soc sim` 会校验编库记录、映射目标和当前安装模型摘要，库过期/缺失会返回 `SIMLIB_MISSING` 并提示重跑 `hqbuddy -simlib`。门级/网表仿真按器件家族通过 `-L XiST_<家族>` 链接对应库。

### 选择 HqFPGA 版本

通过交互式菜单选择当前使用的 HqFPGA 版本。按上下键导航，回车确认；支持输入关键字模糊查找，`[latest]` 行可自动选择最新版本。

```bat
hqbuddy -build_sel
```

### 查看 HqFPGA 根目录

打印当前所选 HqFPGA 版本的根目录路径。

```bat
hqbuddy -root
```

### 用 Git 管理工程定义（3.56.0）

推荐每个工程独立一个目录。Git 保存 `hqbuddy.toml`、RTL、头文件、SDC、UPC 和设计依赖，本机生成 `.hqprj`、`hqprjUI.json` 及运行目录。无需提交每次 GUI 保存后变化的时间戳和阶段状态。

**已有工程首次迁移**。在工程目录内保存并关闭 GUI，然后执行以下命令。

```bat
hqbuddy -prj export demo.hqprj
hqbuddy -prj diff
hqbuddy -prj gitignore
```

检查 TOML 后和 `.gitignore`、工程输入一起提交。建议先在干净副本验证重建。`gitignore` 仅向当前目录的 `.gitignore` 追加缺少的规则，不更改 Git 索引。已经被跟踪的工程文件需要单独停止跟踪，例如确认迁移成功后执行 `git rm --cached -- demo.hqprj`，工作区文件仍保留。

**新检出或手写配置**。以下示例可独立创建 `demo.hqprj`，所有路径相对 TOML 所在目录。文件数组保留顺序，禁用项仍需随工程提供。

```toml
schema = 1

[project]
name = "demo"
device = "SA5T-100-D0-7F676CI"
top = "probe"
seed = 42

[files]
rtl = [
  "probe.v",
  { path = "spare.sv", enabled = false },
]
sdc = ["probe.sdc"]
upc = ["probe.upc"]
```

```bat
hqbuddy -prj apply              :: 使用当前目录的 hqbuddy.toml
hqbuddy -prj check              :: 官方 Tcl 读回并校验
hqbuddy -native route           :: 可选，后台跑到布线后交给 GUI
```

**后续同步**。文件管理命令和 GUI 都只修改本地工程。使用 `-prj diff` 查看从本地工程到配置的差异，一致返回 0，有差异返回 1。先确认方向，再执行以下操作。

| 要保留的修改 | 命令 | 写入位置 |
|---|---|---|
| GUI 或 CLI 修改的工程定义 | `hqbuddy -prj export [demo.hqprj]` | 工程旁的 `hqbuddy.toml` |
| Git 中的定义 | `hqbuddy -prj apply [path/to/hqbuddy.toml]` | 配置旁的 `.hqprj` |
| 只查看 | `hqbuddy -prj diff [path/to/hqbuddy.toml]` | 不写入 |

- 定义相同时，apply 保留本机运行状态，export 保留原 TOML 注释及排版。定义变化时 export 重新生成 TOML，旧版留在 `hqbuddy.toml.bak`。apply 更新已有工程时保存一份 `.hqprj.hqibak`，重置阶段状态；已有原生结果请核对后用 `-native -rebuild` 归档重建。
- `project.file` 可指定与工程名不同的本地文件名。`seed` 为可选正整数。非默认工具选项保存在 `[options]`，例如 `RTL_1 = "false"`。未列出的默认项取自随版本分发的工程模板。复现时建议固定 hqbuddy 和 HqFPGA 版本。
- 当前支持 `hqui_project_3.0`、`OUT_DIR=hq_run`。路径可用 `../` 引用共享源码，需要一同检出。配置不打包源码、不生成 IP，不包含 `-synopt` 旁路配置或自定义 Tcl，使用时请一并管理这些文件。更换器件时需另行确认 IP 配置。
- 重建需要可用的 HqFPGA 器件库。源码运行 TOML 命令用 Python 3.11+，Python 3.10 需额外安装 `tomli`。发布的 EXE 已包含解析器。
- 注意 UPC 约束形态：TOML 检出重建只搬运 `.upc` 文件本身，**不校验其写法**。`set_property ... [get_ports ...]` 风格能过 `-prj check`，但 `-native route` 会失败；请用规范形态 `phycst.pin.set {信号} 球名 -attr "IO_TYPE=..."`（详见『原生实现流程』一节）。

### 新建工程

按 `templates/project.hqprj` 和所选安装的器件库新建工程。支持目录路径，文件名作为 `PROJ_NAME`，拒绝覆盖已有工程。可显式指定 `-device`，否则会唤起交互式器件选择。

```bat
hqbuddy -new_prj my_project
hqbuddy -new_prj my_project -device SA5T-100-D0-7F676CI
```

### SoC 工程（FPGA + MCU 软核）— `hqbuddy -soc`

统一入口 `hqbuddy -soc <subcommand>` 覆盖四类目标，全部使用 GCC 工具链，不包含任何 Keil 探测、注册表或构建分支：

| 目标 ID | 器件/内核 | 预设来源 | 3.74.0 已验证能力边界 |
|---|---|---|---|
| `sa5z30` | SA5Z-30 / Cortex-M3 / `SEAL` | 内置官方 Demo（CM3 manifest 19 个） | `ex4_uart` 已适配 GCC；`build fpga/mcu/all`、`merge`（下载型号 `SA30K`） |
| `sa5z50` | SA5Z-50 / Cortex-M33 STAR / `SEAL` | 内置官方 Demo（STAR manifest 20 个） | `ex4_uart` 已适配 GCC；`build fpga/mcu/all`、`merge`（下载型号 `SA50K`） |
| `sk7z80` | SK7Z-80 / STAR Cortex-M33 / `SHARK` | 从所选 HqFpga 安装的 `SK7Z-80_XIST_STAR_demo_*.zip` 导入，或用 `--demo` 指定 | `ex4_uart` 已适配 GCC；`build mcu`、官方加密 `xsSTAR.vp` 模型 `sim --mode smoke`；FPGA 实现/合并/下载未开放（`UNSUPPORTED`）；固件预载无公开接口时返回 `PRELOAD_UNAVAILABLE` |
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

- 退出码：`0` 成功、`2` 参数/项目错误、`3` 缺环境或能力不可用、`4` 工具/产物失败、`5` 仿真断言/期望不符、`6` 超时。人读输出沿用 `Error:` / `Warning:` / `[FAIL]` / `[ ok ]` 等英文锚点加中文正文；`--json` 模式 stdout 只输出单个 UTF-8 JSON 对象（帮助以外失败也遵守）。
- 工程由 `soc.json`（`schema=1`、`target`、`preset`、`fpga`、`mcu` 相对路径）标识；可在任意子目录调用或整盘移动。旧版 SoC 布局只读发现（`FPGA_Prj/hq_prj/*.hqprj` 与 `FPGA_Prj/*.hqprj`），不自动改旧工程、不运行旧脚本；多候选/越界/未知 schema/DIE 冲突一律列出原因并返回 2。旧工程迁移需在工程副本中补齐 GCC Makefile/启动文件/链接脚本（迁移表见本章末尾）。
- 阶段状态记录在工程 `.hqbuddy/`：输入（源码/头文件/链接脚本/约束/IP/配置/工具版本）摘要、命令、退出码、日志、产物摘要；**不按修改时间猜最新 BIN**，工具返回 0 但未更新预期产物会失败；任一输入变化使对应阶段及下游 merge 失效并拒绝旧位流；失败保留上次成功产物并在 status 中区分最近失败。合并使用独立临时目录与输入副本，输出仅在校验后原子发布。
- 仿真仅在临时目录适配包装器、生成 TB 和干净 work/modelsim.ini，不修改工程/安装树；`xsSTAR.vp` 仅从所选 HqFpga 官方安装树绑定到 `XiST_SHARK`，拒绝工程内同名模型或明文核心/`--core-rtl`。`--mode firmware` 需要原始 BIN 与 `--expect`，当前模型无公开可验证预载接口时返回 `code=PRELOAD_UNAVAILABLE` (exit 3)，绝不降级为 smoke 成功。Tiny_SoC 预检与仿真按器件选择 XiST_SEAL 或 XiST_SEALION。
- Tiny_SoC 在 `build all` 后可直接运行固件仿真。首次升级至 3.74.3 请重新嵌入固件。仿真前后核验源码、实际 BIN（含外部固件）、四路初始化文件、IP 配置和网表。输入变化后需重建相应产物。使用内置 TB 且 UART 匹配时才返回 `firmware_verified=true`，自定义 TB 的匹配结果见 `expect_matched`。仿真日志保留在工程的 `.hqbuddy/logs/`。
- 仅 `ex4_uart` 在三个 ARM 目标上标记为 GCC supported；其余内置预设保留创建与能力标签（`gcc_supported=false`），明确标注未适配而非宣称支持。巨型例程（lwip/mqtt/FreeRTOS/bootloader/DDR/CAN）不内置；预设与流程参考 `skills/hqfpga/references/soc_workflow.md` 与 `tiny_soc.md`。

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

### 添加、移除和启停工程文件

向工程添加设计文件与约束文件，并自动维护对应时间戳：

- `.v` / `.vh` / `.sv` / `.svh` 等 RTL、头文件及 EDIF 文件 → 添加到 `FILE_SRC`，每条新增一条 `FILE_TIME`
- `.sdc` → 添加到 `FILE_TC`
- `.upc` → 添加到 `FILE_PC`
- `.f`（filelist）→ 按清单所在目录展开，依后缀分入 RTL、时序或物理约束

支持绝对路径与相对路径（相对路径以 filelist 文件所在目录为基准），找不到的文件或不支持的后缀会报错提示。

```bat
hqbuddy -add test.v test2.v timing.sdc physical.upc files.f
hqbuddy -add test.v D:\prj\demo.hqprj   :: 显式指定目标工程（可跨目录）
```

```bat
hqbuddy -disable spare.sv
hqbuddy -enable spare.sv
hqbuddy -remove spare.sv                  :: 仅移除引用，磁盘文件保留
hqbuddy -prj check
```

请先关闭同一工程的 GUI。未显式指定工程时，当前目录须有唯一的 `.hqprj`。同批文件先统一检查，再提交工程。重复添加启用项会跳过，添加已禁用项会原位启用。所有源文件禁用后清空顶层，重新启用后可用 `-set_top` 恢复。清单变化会使原运行状态失效。

写入时使用 `hq_run/single.lock`，检查工程在读写期间是否变化，保留已有 UTF-8、带 BOM 的 UTF-8 或 GBK 编码，使用 CRLF。新文件及纯 ASCII 工程按厂商默认 GBK 写入。存在配套工具时先用官方 `readOptV3` 对照候选工程的有效文件、顶层和器件字段，失败则不替换原工程。缺少工具时普通文件编辑会告警并只做结构校验，`-prj check` 则要求官方工具可用。检查工程清单不等于验证 HDL 语法或时序。

### 刷新时间戳条目

重建 `.hqprj` 中的 `FILE_TIME` / `FILE_TIME_CST` 条目，使其数量与 `FILE_SRC` / `FILE_TC`+`FILE_PC` 一致（GUI 要求两者数目相等，否则打开工程会失败）。条目不足则补、多余则删，时间戳取各文件真实 mtime（与 GUI 保存行为一致），并保留 `FILE_*_DISABLED` 禁用项及其时间戳、按 GUI 序列化规范重排 FILE 区块：

```bat
hqbuddy -refresh_time [<.hqprj>]
```

### 设置顶层模块

修改 `TOP_MODULE`：

```bat
hqbuddy -set_top my_top
hqbuddy -set_top my_top D:\prj\demo.hqprj
```

### 清理工程目录

按 `templates/clean_list.json` 中的清单清理脚本所在目录下的中间文件与空文件夹（保留 `.hqprj`）。清理前会二次确认，`-force` 跳过确认：

```bat
hqbuddy -clean
hqbuddy -clean -force
```

### 生成 IP 默认配置文件

从 IP meta XML 生成默认配置的 `.hqip` 文件。不带参数时，按当前工程的器件（或 `-device` 指定的器件）列出当前版本支持的所有 IP，交互式选择（支持模糊搜索 IP 名 / 变体 / 描述）：

```bat
hqbuddy -gen_hqip                          :: 交互选择 IP，按当前工程器件筛选
hqbuddy -gen_hqip -device SL2-12E-8F256    :: 交互选择 IP，显式指定器件
hqbuddy -gen_hqip <meta.xml>               :: 直接指定 xml 生成
```

默认值按目标器件解析，包括 meta XML 中引用 `ip_device` 的条件。生成的 `.hqip` 输出到 `ipcore_dir/<IP_NAME>/xsIP_<IP_NAME>.hqip`，可用 `hqbuddy -ipgen` 生成网表。界面开发和验收流程见[新版 IP Creator 指引](skills/ipcreator/references/ui-development.md)。

### 生成 IP 网表

根据 `.hqip` 文件（INI 格式）中的 `meta_file` 定位对应的 ipgen 工具并生成 IP 网表。省略路径时自动使用当前目录下找到的第一个 `.hqip`。

```bat
hqbuddy -ipgen                                      # 自动检测 .hqip
hqbuddy -ipgen my_ip.hqip
hqbuddy -ipgen my_ip.hqip -lang chs
```

### 更新工程 IP 网表

找到工程中的所有 `.hqip` 文件，逐一重新生成网表：

```bat
hqbuddy -update_ip
```

注意：`-update_ip` / `-ipgen` 支持 desc 使用 `INDEPENDENT_EXE=` 的 IP（如 CM33）的工具定位，但 CM33/STAR 内核 IP 的静默再生成不被 `CM33_Creator.exe` 支持——改其 `.hqip` 参数（如开启 AHB Master）需用 `CM33_Creator.exe --modify <hqip>` 打开 GUI 点「确定」生成，且成品输出在 `%TEMP%\<随机名>\` staging 目录，需手工拷回 `ipcore_dir/STAR_Processor/`（弹窗提示"生成成功"不代表拷回成功）。详见 hqfpga skill 的 `references/soc_workflow.md`。

### 加密 HDL 源代码

调用当前所选版本自带的 `hq_ipencrypt.exe` 加密 `.v` / `.vh` 源文件（密钥文件自动定位，无需指定）：

```bat
hqbuddy -encrypt                         :: 缺省处理当前目录所有 .v/.vh/.f（.f 走 -l 分支）
hqbuddy -encrypt top.v core.v            :: 加密多个文件，输出到 encrypted/
hqbuddy -encrypt filelist.f -d out       :: 支持 .f filelist，-d 指定输出目录（自动创建）
hqbuddy -encrypt top.v -m aes128-cbc     :: 指定算法（缺省 aes256-cbc）
hqbuddy -encrypt top.v -po               :: 只加密 protect begin/end 块
```

### 启动 GUI

`-hqui` 启动 HqFPGA GUI（hqui），参数透传。通过 hqbuddy 启动时，HQUI 的标准输出和错误日志不再写入终端，hqbuddy 仍会提示启动失败。将 `.hqprj` 文件路径作为首个参数传入可直接打开对应工程（注册文件关联后，双击 `.hqprj` 文件也会触发）。无参数运行显示帮助，不再隐式启动 GUI。

```bat
hqbuddy -hqui         # 启动 GUI
hqbuddy -hqui example/ddrc_native_demo.hqprj  # 启动 GUI 并打开工程
hqbuddy example/ddrc_native_demo.hqprj        # 等效上一条（工程路径直开）
```

### 命令行执行

通过 hqfpga CLI 执行指定的 TCL 脚本。不带参数时直接进入 hqfpga 交互式 CLI；也可以用 `-e` 直接执行一条 TCL 命令字符串。`-e` 模式支持 `-q` 安静模式：过滤 banner 和所有 `Info:` 行，只保留结果与警告/错误。

```bat
hqbuddy -cmd my_script.tcl              :: 执行 TCL 脚本（flow 脚本比工程旧时警告）
hqbuddy -cmd                            :: 进入 hqfpga 交互式 CLI
hqbuddy -cmd -e "dv.setup SEALION SL2-12E-8F256; dv.query"  :: 执行单条 TCL 命令
hqbuddy -cmd -e "dv.query" -q           :: 安静模式，只保留结果
```

### 启动下载器

无参数运行时打开自带 GUI 下载器（detached 子进程方式启动，不阻塞终端）：递归扫描**当前目录及子目录**下所有 `.bin` 文件，通过位流头（`FF 00` + `XIST ASCII Bitstream` 魔数）识别 FPGA bitstream，MCU 固件、HqInsight module_data 等非 FPGA bin 自动过滤、不进入列表；**按目录分组显示**——每个含 bitstream 的目录是一个可折叠的文件夹节点（标签带数量），bin 挂在对应节点下，列表展示位流头的**设计名**与**器件**；双击 bin 行即通过 cable.exe 直接下载（自动探测板上型号，固定带 `--Burst`），双击文件夹节点折叠/展开。双击「备注」列可为 bin 添加备注，备注保存在当前目录的 `.hqbuddy_dl_notes.json` 中，重开不丢失。带参数时保持旧行为，透传启动 hqdnload 下载器。

```bat
hqbuddy -dl                               # 打开 GUI 下载器（递归扫描 FPGA bitstream，点击下载）
hqbuddy -dl -f my_bitstream.bin           # 透传 hqdnload，指定下载文件
```

### 线缆工具

启动 cable.exe，所有参数透传给电缆工具。

```bat
hqbuddy -cable                            # 启动 cable.exe
hqbuddy -cable -scan                      # 透传 -scan 参数
```

### 配置（config.json）

配置保存在 `%APPDATA%\hqbuddy\config.json`，用 `hqbuddy -cfg` 打开编辑：

- `scan_path`：HqFPGA 安装根目录扫描列表，每个条目是一个目录，hqbuddy 会扫描其中形如 `hqv*_xist_*_win64` 的目录作为可用版本
- `selected_build`：当前选中的版本 build（由 `-build_sel` 维护，留空则自动使用最新版本）

修改保存后下次运行即生效。

### 其他命令

```bat
hqbuddy -h           # 显示帮助
hqbuddy -v           # 显示版本
hqbuddy -root        # 显示 HqFPGA 根目录路径
```

## 参数速查

| 参数                                  | 说明                                                                   |
| ------------------------------------- | ---------------------------------------------------------------------- |
| （无参数）                            | 启动 HqFPGA GUI（hqui）                                                |
| `<file>.hqprj`                      | 启动 HqFPGA GUI 并打开工程                                             |
| `-h`                                | 显示帮助                                                               |
| `-v`                                | 显示版本                                                               |
| `-root`                             | 显示 HqFPGA 根目录路径                                                 |
| `-build_sel`                        | 交互式选择 HqFPGA 版本（支持搜索与 latest）                            |
| `-filelist [<file>]`                | 从`.hqprj` 提取 FILE_SRC filelist，省略时自动检测                    |
| `-filelist [<file>] -o <out>`       | 将 filelist 输出到指定文件                                             |
| `-flow [<file>]`                    | 生成`hqprj2tcl` TCL 脚本，省略时自动检测，默认生成 `hq_tcl/run_hqprj.tcl`（-o/路径位置无关；未知 flag 报错） |
| `-flow [<file>] -o <out>`           | 指定生成的 TCL 文件名                                                  |
| `-flow/-build --hook STEP=\"script\" [--hook-file f]` | 注入官方 `::HQ.DEBUG.STEP.*` 阶段调试钩子（26 步白名单：Before/AfterAnalyzeHDL、SdbOpt.*、Before/After{Tmap,Pack,Place,Route,Bitgen}…），综合/P&R 中途免重跑取现场；STEP 白名单+花括号配平校验 |
| `-flow [<file>] -looptdo`           | 仅生成独立脚本 `hq_tcl/run_looptdo.tcl`（不综合/不搜索），打印可执行命令；兼容 `-o`；约束复制到 `looptdo_constraints/` |
| `-flow [<file>] -bin_only [<name>]` | bin-only 模式：仅生成`.bin`，不产生中间文件                          |
| `-sync_prj [<tcl>] [<.hqprj>]`      | 把 `-flow` 生成的 TCL 反向写回 `.hqprj`（tcl 缺省 `<prj_dir>/hq_tcl/run_hqprj.tcl`；prj 缺省取 TCL 头注释源路径，其次 cwd 自动检测） |
| `-xpn [工程] [-ins 或 -ins_x] [--opt\|--run ID\|--candidate ID] [--build] [-o 文件.xpn]` | 导出布线 XPN，`-no_open` 关闭自动打开；`--opt` 使用 hq_opt 选定候选 |
| `-xpn status/inspect/find/cell/net/clock/trace/diff [--opt\|--run ID\|--candidate ID]` | 查询、追踪及比较物理网表；`--opt` 选取 hq_opt 候选 |
| `-xpn2bin [文件.xpn] [--opt\|--run ID\|--candidate ID] [-o 文件.bin] [--dl]` | 生成 BIN，仅 `--dl` 下载；`--opt` 选取 hq_opt 候选 |
| `-heatmap [<.xpn>] [-o <file>]`     | 从布线后 XPN 生成 rtheatmap 查看器 JSON 并自动打开热力图（当前目录唯一 `.xpn` 时可省略；`-no_open` 静默、`-lang chs\|eng`） |
| `-floorplan [<.xpn>] [-o <prefix>]` | 生成 ChipEditor 输入（cdev/cexpn）并自动打开布局图；只需布局无需布线；选项同 `-heatmap`（`-o` 为输出前缀） |
| `-routing [<.xpn>] [-o <file>]`     | 生成 rtviewer 布线 JSON（逐 net 走线）并自动打开布线图；需布线后 XPN；选项同 `-heatmap` |
| `-ffloc <clk_net> [<.xpn>] [-o <f>]` | 提取某时钟域全部 SLICE FF 物理位置到文本清单（官方 extr_slice_ff_loc 移植；只需布局） |
| `-get_device [<file>]`              | 查看`.hqprj` 使用的器件型号                                          |
| `-set_device [<part>] [<file>]`     | 修改器件型号（支持交互式选择），并同步关联`.hqip`                    |
| `-get_pin_bank <pin> [-device <part>]` | 查询引脚所属 IO bank（器件缺省取当前目录`.hqprj`）                |
| `-pin2csv [<.hqprj>] [-o <out.csv>]` | UPC→CSV 管脚表：UPC 按 TCL 求值（条件分支取实际值）+ 器件封装表 join，全量管脚 CSV（utf-8-sig，Excel 直接编辑）；输出缺省 `<工程名>_pins.csv`（已存在则报错，`-o` 覆盖） |
| `-csv2upc <in.csv> [-o <out.upc>] [-device <part>\|<.hqprj>]` | CSV→UPC 管脚表：消费 `-pin2csv` 表头格式（Signal Name + Pin Name 列，其余非常规列回写为 `-attr`）；器件可解析时先校验全部球名；输出缺省与 CSV 同目录同名 `.upc` |
| `-ucf2upc <in.ucf> [-o <out.upc>]` | Xilinx UCF 管脚约束转 UPC（厂商 ucf2upc 封装，FT110126 实测可用；无需设计；总线位输出为 名称<位> 形式需人工核对；输出已存在则报错，`-o` 覆盖；`IOSTANDARD=` 自动规范化为厂商模板要求的 `IO_TYPE=`，否则流程报 PHY-CST-084 并失败） |
| `-udev [<part>\|<.hqprj>] [--arch\|--iotype\|--pkg]` | 原生器件报告：tile 架构图（`--fmt html\|csv\|text`，默认 html 着色地图）/ IO 类型表 / 封装管脚（+CSV）；无需设计，目标缺省先探测 `.hqprj` 再进交互选择 |
| `-pinmap [<.hqprj>\|<.upc>] [-match <pattern>] [-bank <b[,b..]>] [-device <part>] [-o <out.html>] [-no_open]` | 管脚位置图（HTML）：UPC 管脚画到芯片 IO 行（按 bank 明细、DDRCTRL 等硬核红色）和封装球图上；差分 N 端按配对 site 补出；`-match` 按信号前缀/通配符筛选，`-bank` 只画指定 bank；输出缺省 `<工程名>_pinmap.html` |
| `-prj export [<.hqprj>]` / `-prj check [<.hqprj>]` | 导出 Git 工程配置 / 使用官方 Tcl 校验本地工程 |
| `-prj diff [<.toml>]` / `-prj apply [<.toml>]` | 预览差异 / 重建本地工程 |
| `-prj gitignore` | 追加工程本地状态和构建目录的 Git 忽略规则 |
| `-new_prj <name> [-device <part>]`  | 从模板创建`.hqprj` 工程                                              |
| `-soc <sub> [options]` | 统一 SoC 入口：`list/doctor/new/status/build/merge/sim/setup` 及 Tiny_SoC `bin/fw/ocd/boardtest`；支持 `--project`/`--json`，详见『SoC 工程』章节 |
| `-native [syn\|route\|bit\|status] [<file>] [-rebuild]` | 原生分阶段执行、校验和 GUI 接续，默认执行至 bit，输出到 `hq_run/` |
| `-build [<file>]`                   | 生成 run_hqprj.tcl 并执行完整 FPGA 实现流程（`-bin_only [<name>]` 与 `-flow` 同语法；产物校验：无新鲜 bin/bit 则非零退出）；`-looptdo` 改走 `hq_opt/` 统一搜索与验收（`-n/-j/-timeout/-max_time/-max_attempts/-slack/-hold_slack/-ins/-ins_x/-dl/--json`） |
| `-wave [工程或目录 / 文件.vcd ...] [--pick]` | 用 HQWave 看最近波形、多标签对照或手动选文件 |
| `-insight_x <command> [工程.hqprj] [--json]` | 跨层调试。用 ls、plan、build、status、program 管理构建，用 read、write、release、trig、capture 操作探针 |
| `-edf2v <a.edif> [-o <file>]`       | 第三方 EDIF 网表转 Verilog（`-device` 缺省 SA5Z-50-D0-7F484C，Seal 族；`-o` 目录不存在时自动创建） |
| `-netlist_build <a.edif> --upc <u> --sdc <s>` | 第三方网表 P&R+出 bin（`-o`/`-device`；缺 `.upc` 报 BIT-11；报告/日志统一落 `netlist_run/`，不散落在 .edif 目录） |
| `-add <files...> [<.hqprj>]`        | 添加`.v` / `.vh` / `.sv` / `.svh` / `.sdc` / `.upc` / `.f` 文件到工程（`.hqprj` 可省略，自动探测）；按 GUI 序列化规范重排 FILE 区块并校验 |
| `-remove <files...> [<.hqprj>]`     | 从工程移除文件（连同其 FILE_TIME/FILE_TIME_CST 行） |
| `-disable <files...> [<.hqprj>]` / `-enable <files...>` | 禁用/启用文件（GUI 交替方案：`FILE_*_DISABLED` 行与启用行按位置交错，禁用文件保留 FILE_TIME；全部源文件禁用时按 GUI 行为输出 `FILE_SRC=NONE` 并清空 `TOP_MODULE`） |
| `-refresh_time [<.hqprj>]`          | 重建 `FILE_TIME`/`FILE_TIME_CST` 时间戳条目（修复数目不一致）：值取各文件真实 mtime；保留 `FILE_*_DISABLED` 禁用项及其时间戳；按 GUI 序列化规范重排 FILE 区块 |
| `-synopt [<src.hqprj>] [-set k=<value>] [-show] [-clear]` | 工程级综合选项覆盖（infer_ram/fsm_opt 等开关；`fsm_encoding=auto\|onehot\|binary\|gray\|johnson` → `fsm.set -encoding`；`postsyn_areaopt=tiny..extreme\|none\|auto` → 综合后自动跑 `postsyn.areaopt`；cdc_sync=on\|off\|<N>` → 综合后自动 `lo.cdc_sync_reg.insert`（⚠️ FT110126 实测：无跨域目标时静默无效果，含真实跨域时**使构建崩溃**——不可用，RTL 手写同步链）；路径可省略自动探测、flag 位置无关；-flow/-build 全模式（及 `-ooc` 的 `.hqprj` 输入）自动注入生成的 TCL，postsyn 段注入 design.rtlsyn 之后） |
| `-analyze [<.hqprj>] [--routed <布线后.xpn>] [-n N] [-detail] [-toggle_rate X] [-o <dir>]` | 设计分析（实现前体检）：综合一次（不 P&R），报告落 `<工程根>/analysis/`（clocks/fanout/clkdom/hier/power/loop.rpt，重跑清空重建）并打印摘要；`--routed <布线后.xpn>` 对布线后数据库分析（功耗出真数据、层次报告可用，3 秒级）；`-n` 扇出排行条数（缺省 20），`-detail` 扇出与时钟域附逐 net 明细，`-o` 自定义报告目录（重跑只覆盖本工具的 .rpt，目录内其他文件保留）；综合模式使用工程器件和 design.tdomap 生成层次报告，功耗需布线后数据；源文件缺失/综合失败提前明确报错 |
| `-ooc [-top <module>] [-device <part>] [-I <dir>] [-o <file.v\|dir>] [<.hqprj> \| <src.v>...]` | OOC 综合：只跑流程综合段并禁止插入 IO buffer（`design.tdomap -no_ioins`），输出**单一**扁平 Verilog 网表；输入为一个 `.hqprj`（文件表/器件/综合选项取自工程，`-top` 缺省 TOP_MODULE）或一个/多个 `.v`（必须 `-top`，`-device` 缺省取当前目录 `.hqprj`，`-I` 加 include 目录）；输出缺省 `<工程目录\|cwd>/ooc_synth/<top>_rtl.v`（`-o` 给目录或 .v 文件），同目录留 `.rpt` 报告与实际执行的 `.tcl`；映射前/映射后/网表内三处 IO 单元计数相等才 `[OK]`，有插入或无法证明则非零退出 |
| `-autosdc <src.hqprj> [--detect] [-period ns] [-o out.sdc]` | 时钟约束 SDC：`--detect` 模式（FT110126 可用）综合后 `nl.clock.detect` → 端口时钟出 create_clock 骨架、内部/衍生时钟转注释待人工确认（周期为占位值需复核）；不带 --detect 的 tc.autogen 路径在该版本不可用。
| `-doctor [<.hqprj>] [--json]`       | 工程体检：源文件/模块重复/时间戳一致性/器件合法性/授权检查（license.query：类型/到期/器件授权，dv_list 合法不等于已授权）/UPC 引脚预检（球号合法性+时钟 P 侧，提前于 build 报错）/HqInsight 状态一次全查 |
| `-seed_sweep [<.hqprj>] [-n N] [-j J] [-ins\|-ins_x] [-no_dl] [-dl] [--json]` | 统一 `hq_opt/` 多种子扫描：综合一次存共享 UDB，再以最多 `-j`（默认 2）并行跑 `-n`（默认 3，尝试数量）个 seed，每 seed 在 `hq_opt/.work/runs/<run_id>/seed/seed<N>/` 独立运行并验收；摘要 `hq_opt/summary.{json,csv}`、`best/`（Insight/Insight X 存 `best_insight*` 仅导出）；默认静默不打开下载器，显式 `-dl` 才打开，`-no_dl` 兼容；`-ins`/`-ins_x` 校验并复用已验收插桩/Insight X 输入而不覆盖正式调试会话；不支持组合提前拒绝 |
| `-opt status\|list\|select <candidate>\|clean [--dry-run] [--keep N] [--run ID] [--json] [<.hqprj>]` | 查看 `hq_opt` 摘要/best、列出候选、重验哈希/工程/器件后选定候选并原子发布、预览/清理历史批次（保护选中结果、活动任务和备注）；`--json` 输出单个对象 |
| `-copy_prj <src.hqprj> <dst_dir>`   | 复制工程（源码+约束+.hqprj）到新目录并改写 FILE 路径为 `$WORK_DIR$` 相对引用 |
| `-set_top <name> [<.hqprj>]`        | 设置顶层模块`TOP_MODULE`（工程可省略，自动探测）                      |
| `-clean [-force]`                   | 按`clean_list.json` 清理工程目录，`-force` 跳过确认                |
| `-ipgen [<file>] [-lang <lang>]`    | 根据`.hqip` 生成 IP 网表，省略时自动检测                             |
| `-gen_hqip [<meta.xml>] [-device <part>]` | 生成默认配置 .hqip（省略 xml 时交互选择 IP）                  |
| `-update_ip [<file>]`               | 重新生成工程内所有 IP 网表                                             |
| `-encrypt [<files...>] [-d dir] [-m m] [-po]` | 加密 HDL 源文件（缺省处理当前目录所有 .v/.vh/.f，aes256-cbc，输出 encrypted/） |
| `-simlib [<dir>]`                   | 严格按家族编译 XiST 仿真库（SEAL/SEALION/SHARK）并写 `XiST_simlib.json`，失败保留旧库；省略时自动检测 HqFPGA 根目录 |
| `-bitinfo <file.bin> [...] [--json]` | 解析 XiST FPGA 位流头：设计名/器件/架构/日期/大小（纯 Python，与 -dl 下载器同一解析器；glob 可用，只读无会话）。下载前核对 bin 身份 |
| `-ipdoc <ip> [--list] [--no_open]` | 定位并打开 IP 的 UG 用户手册 PDF（ipdepot 模糊匹配；84 IP/97 手册全量索引在 skill ip_doc_index.md；只读无会话） |
| `-soc bin|fw|sim|ocd|boardtest` | Tiny_SoC 子命令：`bin` 四路 BIN 切分（bin_regen 等价、超容量拒绝）；`fw` 写入 `.hqip` 并重生成网表（ipgen 失败回滚，绝不留半写网表；源码变化后旧网表拒绝 firmware 验证）；`sim` 明文网表导出+ModelSim 网表仿真（`-L` 按器件家族自动选 `XiST_SEAL`/`XiST_SEALION`；`--work` 仅指定工作根目录，每次运行建独立运行目录，不删除/覆盖用户已有 work 库/ini/脚本/日志；UART 解码只认 `UART RX decoded` 协议行，匹配 `--expect` 并附 `firmware_evidence`）；`ocd` OpenOCD 软 JTAG 指引；`boardtest --detect/--loopback` 板测封装（下载须显式 `--download`） |
| `-doclist [关键词 ...]` / `-docget <关键词> [-o <dir>]` | 官网技术文档/附件目录与下载（数据源=安装树 DocumentTracker 缓存，GUI 跑一次即刷新；magic 校验，标题命名；Tiny_SoC 附件官网暂缺） |
| `-pmic <sub> [--port COMn]` | 电源管理芯片控制（串口 115200）：`list` 扫描 COM 口（`BOARD?` 应答识别）、`status` 列出全部通道 v_init/实测电压/电流（`LOAD_CONFIG`）、`set <ch> <volt> [--force]` 设置通道电压（限幅 v_init±10%，写后回读确认，偏差>0.02V 报错退出） |
| `-eco plan/apply/force/query/script/probe/diff/status/verify/bin/rollback [--xpn f\|--opt\|--run ID\|--candidate ID]` | 基于原始 XPN 的 ECO 操作，支持 --json；可显式使用 hq_opt 选定候选的布线 XPN |
| `-gatesim <routed.xpn> --tb <tb.v> [--top n] [--sdf-instance p] [--sdfmax|min|typ] [--time dur] [--work dir] [--no_run]` | 门级时序仿真一键化：布线后 XPN → 导出带位置门级网表+SDF → vlog+vsim SDF 注解（自动探测 TB 内 DUT 实例路径）→ SDF error 统计与 gatesim.rpt；TB 需例化 xsGSR/xsPWR（配方见 skill modelsim.md；实测 SDF 注解 0 error） |
| `-serv`（交互 REPL）/ `-serv -f <file.tcl>` | 常驻 hqfpga 会话（eval server 单连接生命周期内多命令、状态持久、错误后健康；吞吐 2.7x 于逐条 `-cmd -e`；命令仅限 ASCII，中文内容用 -f + ANSI/GBK 文件） |
| `-cmd [<file>]`                     | 通过 hqfpga CLI 执行 TCL 脚本（flow 生成的脚本比工程旧时警告重新 `-flow`）；缺省时进入 hqfpga 交互式 CLI |
| `-regression [--offline] [base_dir]` | 一键回归套件；`--offline` 自包含（%TEMP% 自建迷你工程跑 doctor/filelist/--hook/synopt/bitinfo/-analyze/错误路径 9 项，无需基线目录/板卡）；缺省板卡模式需 r21a 基线（base_dir）
