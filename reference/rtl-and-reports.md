# RTL queries and reports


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

