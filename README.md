# HqBuddy

智多晶海麒（HqFpga）的全流程命令行工具箱：覆盖工程管理、可编辑脚本流程与原生后台实现、OOC 综合、IP 与网表处理、XPN/ECO、报告与设计分析、仿真与在线调试（HqInsight、Insight X）、以及统一的 ARM / Tiny_SoC 工作流（`-soc`）。CLI 输出、帮助、错误与日志自 3.76.0 起统一为英文；README 保留中文。

<!-- hqbuddy-version -->
## 当前版本

4.4.17

`hqbuddy -wave` 现可正常打开 Insight X 导出的 `signals.vcd`：导出保留整数采样 tick 索引与标准 `$timescale`，并把真实采样周期写入 `summary.json` 及 VCD 注释；打开旧版 `1 fs` 放大时间戳文件时自动归一化为连续采样索引并恢复状态栏步长，修复 HQWave 报错与波形平线。请求的 VCD 全部加载失败时 `-wave` 以非零退出码报错，不再假报成功。

## Agent 波形调试

直接用 `hqbuddy -vcd sim.vcd` 获取数字波形摘要，默认输出单个 JSON 对象，无需安装厂商软件。用 `--match fifo` 只查信号名，用 `--offset 20 --limit 20` 翻页。

```powershell
hqbuddy -vcd sim.vcd --clock clk --when "valid=1,ready=0" --signals data,state
hqbuddy -vcd capture.vcd --when "rose(trigger_event)" --signals data --before 8 --after 4
hqbuddy -vcd sim.vcd --at 120 --signals data,state
```

默认返回首个匹配采样点及前后各 4 个采样点。时间为原始 tick，单位见 timescale。指定时钟时在已知的 0 到 1 跳变处采样，默认取该时间戳结束值，加 `--pre` 取沿前值，行内 tick 仍标记上升沿时刻。无时钟时按时间戳采样。未匹配返回 `matched=false`，参数或文件错误返回退出码 2。详见 `hqbuddy -h vcd`。

Insight X 抓波的 `summary.json` 中，`offset` 是从 0 开始的样本索引，`period_ns` 是配置周期。跨文件对时请分别用原始文件的 tick 乘 `raw_tick_fs`、`signals.vcd` 的 tick 乘 `vcd_tick_fs`，统一到飞秒；刻度缺失时字段为 null。新版导出与原始文件一样保留整数采样 tick 索引，`signals.vcd` 使用标准 `$timescale` 并用注释记录真实采样周期（`vcd_tick_fs` 等于 `raw_tick_fs`），例：原始刻度 `5.9999988ns` 下两侧 tick 128 都对应 767999846 fs。旧版导出可能使用 `1 fs` 刻度并把时间戳放大为飞秒值，`-wave` 打开时会自动归一化为连续采样索引并按 `raw_tick_fs` 或表头恢复显示步长；通用解析仍按各文件 tick 乘对应字段换算。导出会忽略采样深度之后的末尾空时间戳，原始文件和通用解析器仍保留它。厂商 `gtkwave_0.tcl` 的标记和缩放可能偏移，请结合 `marker`、`offset` 和 `trigger_event` 判断。

## 快速开始

### 获取与运行环境

- Windows x64；源码运行需要 **Python 3.10+**（Python 3.10 运行 `-prj` 的 TOML 命令需额外安装 `tomli`，新版本或打包 EXE 已内置）。
- 源码直接运行：`python -m hqbuddy ...`（仓库根目录或设置 `PYTHONPATH`）；构建独立可执行文件见[进阶参考与构建分发](#进阶参考与构建分发)。
- 打包版 `hqbuddy.exe` 与源码版命令一致。AI Agent 可先用 `python install_skill.py` 安装随仓库的 `hqfpga`、`ipcreator` skills。

### 首次使用（无需手改 JSON）

先确认版本与帮助：

```bat
hqbuddy -h
hqbuddy -v
```

查找 HqFpga 安装（有界自动发现，只读、不写配置、不执行任何安装包）：

```bat
hqbuddy -cfg scan
hqbuddy -root
```

`-root` 成功时标准输出只有一行实际安装根路径。若未找到安装，用一条命令登记安装父目录（也可直接传合法安装目录）：

```bat
hqbuddy -cfg add "D:\FPGA Tools"
hqbuddy -cfg scan
hqbuddy -cfg use "D:\FPGA Tools\hqv3_xist_3.1.1_FT122026_win64"
hqbuddy -root
```

- `-cfg`（等同 `-cfg show`）只显示配置路径、选中规则、实际版本与路径、候选和下一步，**不再默认打开编辑器**。
- `-cfg scan` 只读列出候选安装及各组件可用性；`-cfg add/remove` 只增删用户登记的扫描根（不删除磁盘文件）；`-cfg use <路径或唯一 build-id>` 固定到明确目录；`-cfg auto` 解除固定并恢复自动选择；`-cfg edit` 是唯一会打开编辑器（`$EDITOR`/`$VISUAL` 或系统默认编辑器）的入口。
- 写出配置时使用同目录临时文件原子替换并加文件锁，保留未知配置键和 Unicode 路径；损坏的配置不会被默认值覆盖。

### 自动发现规则

1. 固定选择优先：`selected_path`（精确路径）优于旧 `selected_build`；固定项失效时**不会静默切换版本**，命令返回非零并提示 `hqbuddy -cfg scan` / `-cfg use` / `-cfg auto`。固定路径有效时，常规命令只校验该路径，不再扫描其他根；`-cfg show` / `-cfg scan` 仍显示全部候选和来源。
2. 自动模式优先采用用户登记的扫描根中的有效安装。只在同一优先级内选最新版本。即使系统盘有更新的版本，也不会覆盖显式目录中的选择。
3. 用户目录没有可用版本时，才从系统候选中选择。系统候选包括 PATH 中的安装根或其 build/win_x64/bin 目录、所有本机固定盘根和少量常见父目录。-cfg scan 仍列出所有来源，重复安装路径只列一次。不做全盘递归扫描，不访问默认网络盘，不执行候选工具。
4. 使用 `hqbuddy demo.hqprj --help` 只显示工程打开方式，不会启动 GUI。
5. 任何一步都不使用当前目录里的同名程序冒充可信安装。旧配置中的 `scan_roots`、`selected_build`、SoC 工具路径与仿真器配置继续兼容。

## 常用工作流

### 工程与实现

```bat
hqbuddy -new_prj demo -device SA5Z-30-D1-8U213C
hqbuddy -filelist demo.hqprj -o filelist.f
hqbuddy -prj export demo.hqprj          :: 导出 hqbuddy.toml；新检出用 -prj apply，校验用 -prj check
hqbuddy -native bit demo.hqprj          :: 原生分阶段实现（syn/route/bit/status，输出 hq_run/，需 OUT_DIR=hq_run）
hqbuddy -flow demo.hqprj                :: 只生成 hq_tcl/run_hqprj.tcl；-build 生成并执行
hqbuddy -ooc demo.hqprj                 :: OOC 综合为单一扁平网表（不插 IO buffer）
hqbuddy -analyze demo.hqprj             :: 综合一次输出六类实现前分析报告
hqbuddy -doctor demo.hqprj              :: 工程体检（文件/模块/时间戳/器件/授权/管脚）
hqbuddy -report demo.hqprj              :: 报告摘要；-report errors 定位错误
```

工程文件编辑：`-add/-remove/-disable/-enable/-set_top/-refresh_time/-copy_prj/-sync_prj/-synopt`；器件与管脚：`-get_device/-set_device/-get_pin_bank/-udev/-io/-ddrcheck/-pinmap/-pinplan/-pin2csv/-csv2upc/-ucf2upc`；RTL 查询：`-rtl tree|params|deps|resources|macros|inactive|clocks|domains|view|all`、`-fsm list|show|decode`。完整参数与限制见
[reference/project.md](reference/project.md)、[reference/implementation.md](reference/implementation.md)、[reference/rtl-and-reports.md](reference/rtl-and-reports.md)。

`-sync_prj` 可读取 UTF-8（含 BOM）和 GBK 脚本。带空格的路径请用花括号或双引号包裹，多文件建议逐条 `lappend`。重复标量键或 `OUT_DIR` 不是 `hq_run` 时拒绝写入。`-autosdc -period 8` 会请求打印约束，默认生成模式遇到工具失败、仅有警告或缺少有效时钟周期时保留原有 SDC。

`-report` 按修改时间选择最新报告目录，再按类别取该目录内最新文件。目录并列时，`ambiguous_sources` 列出候选目录，时序返回 UNKNOWN，不拼接指标。同目录同类别最新文件并列时，`ambiguous_files` 按类别列出路径，仅暂停该类别的指标，其他类别照常显示。输入与报告同一时间戳时，检查 `artifacts` 下的 `equal_mtime_inputs`，无法判断先后。缺少端点等必要字段的路径计入 `incomplete_paths`，不参与 WNS；有缺失时请核查原报告。多时钟比较用数值 `frequency_mhz` 和 `period_ps`，缺值为 null。旧字段 `fmax_mhz`、`min_period_ps` 保留带单位的字符串。

新生成的优化候选只取任务目录内各类最新报告。时序报告并列或最新文件不可解析时，时序记为 `timing_unknown`，不参与最佳候选排名。频率仅供参考，按 MHz 归一化。既有批次的历史结论不会自动重算。

`-report routing`、`-report errors` 和 `-status` 用 `ambiguous_logs` 标明并列日志。并列时，布线返回 `unconfirmed`，错误汇总覆盖并列的最新日志，每条错误的 `log` 标明来源，顶层路径只代表其中一份。若 `newer_logs` 非空，布线结论仅适用于之前的尝试。最新日志没有可识别错误时，最多回查 3 份旧日志，跳过超过 4 MiB 的文件，`older_error` 单列找到的第一条历史错误，不计入当前错误数。`history_limited` 表示因数量、大小或读取问题跳过了历史日志。错误列表为空不能证明构建成功。

### IO Explorer 电气属性查询

```powershell
hqbuddy -io -gui
hqbuddy -io -gui -device SK7Z-80-D1-8U100CI
hqbuddy -io HSUL12 VREF -dir INOUT -device SK7Z-80-D1-8U100CI -json
hqbuddy -io demo.hqprj -attr VREF -gui
hqbuddy -io demo.hqprj -pin C1 -vccio 1.2
hqbuddy -io demo.hqprj HSUL12D -pins -vccio 1.2 -gui
hqbuddy -io demo.hqprj -port 'dq[0]' -json
hqbuddy -io demo.hqprj -check -gui -o io.html
```

指定完整器件型号或工程，省略时读取当前目录唯一的工程。未指定器件且没有唯一工程时，`hqbuddy -io -gui` 优先打开上次选择的型号，首次启动直接显示搜索框。首次查询在临时目录启动本机 HqFpga 并展开最小 RTL，按工具路径、修改时间和器件缓存到 `%LOCALAPPDATA%/hqbuddy/io`，更新器件库后用 `-refresh` 重建。无需连接硬件。

- `-list` 列标准，`-attrs` 列属性，指定标准查全部候选值，`-attr VREF` 横向比较。默认按三个方向分别输出。指定管脚但省略电压时取已查询电压的并集。空列表表示工具未枚举出选项，`unknown` 表示数据不足。部分系列无法按管脚或电压筛选。
- `-gui` 在浏览器中点击左上角型号，输入系列、型号或封装片段（如 `sk7 u100`），按方向键和回车选择。按系列分组，Cached 表示已有缓存。切换型号时尽量保留方向、标准和属性，清空管脚和电压。默认方向 INOUT，可用 `-dir` 指定。选定型号后自动加载，有缓存时直接读取，否则调用 HqFpga 查询。Attributes 页按 Pin、IO standard、Attribute 顺序支持输入搜索。选定电平标准后默认展示全部属性，选定属性后只显示该项，清空 Attribute 恢复全部。Compare 页按方向、电压和管脚比较所有匹配标准的同一属性，点击标准名可返回对应属性明细。Package 页可按 Bank 筛选，保留封装坐标，其他 Bank 变淡，Pin 搜索和匹配计数仅覆盖选中范围。点击球位或通过 Pin 搜索定位，可在球位旁查看描述、电压与匹配结果。可用标准列表默认展开，点击标准名查看属性，点击列表标题可折叠。按 Esc 或点击外部收起浮框。工程检查页仅在原工程型号下显示。
- 交互页面通过随机端口连接本机 `127.0.0.1`，使用时保持终端打开。加载期间点击 Cancel 可停止本次查询，保留之前的页面。关闭页面后服务自动停止（正在执行的查询可能需要先完成），也可在终端按 Ctrl+C 退出。`-gui -o file.html` 仅保存单器件离线快照，不覆盖已有文件。`-gui -json` 也保留单器件快照行为。快照包含器件数据，工程检查快照还包含端口与约束信息。
- `-check` 或 `-port` 展开工程 RTL，在隔离的 Tcl 解释器中记录启用的 UPC 显式管脚属性和 Bank 电压，与未加载 UPC 的候选值比较。`matched` 只表示所查值匹配，`mismatch` 表示不匹配，`unknown` 需人工复核。未覆盖完整 IP 流程、外部脚本、全局默认值、差分配对、共享 VREF 及实现规则。查询成功返回 0（可能含未知项），查询失败或 `-check` 发现不匹配返回 1，参数错误返回 2。

### DDR 数据分组检查

```powershell
hqbuddy -ddrcheck -template
hqbuddy -ddrcheck board.csv -device SA5T-200-D0-7H676CI -o report -export_upc
```

`-template` 在当前目录生成 UTF-8 模板 `ddr_template.csv`。每行一个引脚，必填 `Signal,Pin`（原理图网络名、封装球号），可选 `Bank,Port`（原理图 Bank、RTL 端口名）。也支持 `Signal_or_Pin_Function,FPGA_Pin,IO_Bank`。每份表对应一个接口，按连续八位从 0 分组，例如 `DDR_D0` 至 `DDR_D7`、`DDR_DM0`、`DDR_DQS0P`、`DDR_DQS0N`。也支持 `em_ddr_dq[0]` 等总线写法。两端均需列出，未标极性的 DQS 视作正端。

仅支持上述器件，依赖本机 HQFPGA。按官方 Pinlist 的 Memory Byte Group（Byte Lane）编号检查组内 Bank、物理分组、差分配对、极性及冲突。地址、控制等其他信号仅检查球号和 Bank。请对照颗粒端确认网络名和分组。本检查不覆盖电气、时序或 IP 的全部限制。

默认在输入文件旁的 `<文件名>_ddrcheck` 目录生成 `ddr_check.html/.pdf/.json/.csv`，可用 `-o` 指定目录。通过或失败都会尝试使用本机 Edge、Chrome 或 Chromium 无头打印 PDF。打印失败时会警告，保留原有 PDF，请查看本次 HTML。缺失、冲突或无法识别的信号会阻止导出。通过且端口有效时可在 HTML 复制或下载位置约束，`-export_upc` 另写 `ddr_pins.upc`，不覆盖已有 UPC。端口默认取 Signal，含斜杠等别名需填写 Port。跳过 DQS 和时钟负端、VREF、ODT_REF。返回码 0 表示成功，1 表示检查或导出失败，2 表示参数错误。

### XPN、ECO 与查看器

```bat
hqbuddy -xpn demo.hqprj --build -no_open
hqbuddy -xpn inspect hq_xpn/demo.xpn --json
hqbuddy -xpn2bin hq_xpn/demo.xpn        :: 默认只生成 BIN；下载需显式 --dl
hqbuddy -eco plan patch.json --json     :: 预览后 apply/verify/rollback
hqbuddy -heatmap -no_open demo.xpn      :: 另有 -floorplan / -routing / -ffloc
```

详见 [reference/xpn-eco.md](reference/xpn-eco.md) 与 [reference/implementation.md](reference/implementation.md)。

### 仿真与调试

- 仿真库与门级仿真：`hqbuddy -simlib` 按 SEAL/SEALION/SHARK 严格编译 XiST 库；`hqbuddy -gatesim <routed.xpn> --tb <tb.v>`；波形用 `hqbuddy -wave`（已兼容部分 HQWave 安装包冷启动时 `new_rtl_data` 与 `insight_sample_data` 循环导入报 `OneLaFinalData` 缺失的问题）。
- 加密 STAR 模型能力：`preload_capability` 仅在模型 SHA-256 精确匹配已核验版本时报告片内 16 KiB SRAM0 的公开 BIST 探针能力（`public_sram_bist`，专用测试环境使用）；未知、缺失、不可读或内容变化的模型一律为不可用，通用 `--mode firmware` 仍返回 `PRELOAD_UNAVAILABLE`/exit 3，不开放任意 BIN 加载，也不自动降级 smoke。
- 仿真注意事项：`hqbuddy -soc sim --mode smoke` 默认使用 `+notimingchecks` 且明确报告 `timing_checked=false`；真实固件/功能验收不要加 `+notimingchecks` 或关闭外部模型校验（已核验模型的功能宏适用范围见 `reference/soc.md`、`skills/hqfpga/references/modelsim.md`）。
- 在线调试：`hqbuddy -insight ...`（初始化、选信号、触发、抓波、插桩实现）与 `hqbuddy -insight_x <status|ls|plan|build|program|read|write|release|trig|capture>`。
  - 选流程：只观测信号时优先用 `hqbuddy -insight`（VLA），保留原生 HqInsight 工程，GUI 可接续操作。只有在需要在线接管子模块输入，或观测少量标志位、控制信号时才用 `-insight_x`（VIO）。VIO 单核输入总位宽上限 256 bit，按 `watch + 2 × drive + enable 数 + 16` 计算（无 drive 时再加 1 位 padding），宽总线放不下。
  - `-insight_x read` 是 JTAG 移位读出，正在跳变的信号不保证同一拍一致，宽总线和高频信号请用 `capture` 或 `-insight`。自 4.4.17 起，无论 `--repeat` 为几，`--json` 结果都带 `result.samples` 列表；`--repeat 1` 时原有的顶层 `values`/`active`/`vector` 字段保留不变。
  - `-insight_x` 的 `--when` 与 `trig` 用 `and`/`or` 连接条件，自 4.4.17 起也接受 `&&`/`||`（`-insight -trig` 同样）。
- Insight X 触发超时且恢复成功时返回 `trigger_timeout`，需要立即抓波时可用 `capture --force`。抓波后若 VIO 恢复失败，命令返回失败，同时报告抓波异常或原始 VCD 路径。此时驱动状态未确认，请先检查状态再决定是否重试。写入后通过回读确认目标已生效时，`recovered=true`，若没有重放则 `write_retries=0`。`retries` 还包含读重试。
- Insight 分阶段构建的输出目录须与工作目录同卷，不能是工作目录本身或其上级。发布失败时查看 `failed_build_<id>*/failure.txt`，同名失败记录会分别保留。如果出现 `.publish_pending`，先确认没有构建仍在发布。回滚失败时保留现场，核对输出目录、`.build_prev` 和 `.publish_pending/previous` 中的位流与清单。确认恢复完成后再移走保护目录并重试，勿覆盖其他进程的产物。
  - `-insight -run` 按工程编码读取 GBK、UTF-8 和带 BOM 的 UTF-8 文件，核对厂商展开清单及源文件中能定位的双引号 include。仅已有 SDC/UPC 内容变化且插桩产物完整时，复用插桩并重新实现。增删约束或缺少插桩产物时重新插桩。清单未覆盖的宏展开或外部 IP 依赖变化时请先执行 `-insight -refresh`。
  - 普通 Insight 跟踪工程 `OUT_DIR`。Insight X 固定使用隔离输出目录，忽略原工程的 `OUT_DIR`。升级后旧指纹可能需要重新构建一次。
  - Insight X 默认构建在同一次布线后分别生成 `final_setup.rpt` 和 `final_hold.rpt`，合并为 `final_ta.rpt`。若旧构建仅有 setup、`hold_met` 为空，使用 `-insight_x build --rebuild` 重新生成并核对两项时序。旧记录不会自动更新。
  - `-insight_x status --json` 的 `build` 优先指向上次下载的版本，`current_build` 是最新构建。源码或全局配置过期不再阻断已下载版本的读写与抓波。下载记录不能证明板上内容，操作前仍核对记录和硬件 ID。
  - `-insight_x read --repeat 50 --interval-ms 200 --json` 整批持有工程锁和 JTAG 锁，包括采样间隔、重试和回退等待。总耗时约为准备时间、49 次间隔（9.8 秒）与各次读取耗时之和。读取播放非零退出最多重试两次，超时最多补读一次。
  - 遇到存活的持锁进程立即报错，查看 `holder pid`、`command`、`started` 和 `held`，等该命令结束后重试。锁记录暂时不可读时最多等 3 秒。请勿删除活动锁。外部 `cable.exe` 和厂商 GUI 不遵守这些锁，同一板卡上不要与活动调试会话混用。
  - `write` 首次使用厂商生成的多组向量离线核对模板，匹配后缓存，格式不支持则回退到逐次生成。播放失败后先读回核对，目标已生效时不重放。只有非零退出且仍为原向量才最多重试两次。超时不重写。成功结果中 `retries` 包含读回重试，`write_retries` 只计重写，`recovered` 表示通过读回确认了异常退出的写入。
  - `program --id run_xxx` 下载有验收索引的历史版本，不改变最新构建。仅在确认源码漂移可接受时加 `--allow-stale`。对同一构建仅修改 IO 的衍生文件，可再加 `--bin file.bin --confirm-layout`。此操作会重新下载，须自行确认调试逻辑和探针布局未变。文件头和硬件 ID 无法证明完整布局一致。
  - `plan` 的 `budget` 给出 256 位余量。输出位数为各驱动位宽加每路一位使能，至少一位。输入总数为观察位、驱动回读位、输出位及 16 位硬件 ID 之和。驱动仅支持子模块完整输入端口，内部信号可通过专用子模块输入引出。
  - `-xpn2bin` 根据本机已有的匹配器件 IO 缓存提示未收录的属性值，缺少缓存时提示手动核对。该提示不能证明最终编码生效。
  - SA5T-200 现场对照中，ODT 的 RTT20、RTT30、RTT40、RTT60、RTT75 与 OFF 载荷相同，RTT25、RTT50 则可区分。VREF 的 I45、I475、I485、I50、I55 也曾共用一种载荷。工具会独立提示这些等价风险，实际编码需按器件和工具版本核实。
- 底层执行：`hqbuddy -cmd <script.tcl>`、`hqbuddy -cmd -e "<tcl>" [-q]`、`hqbuddy -serv [-f file.tcl]`；线缆工具 `-cable`。
- 下载器 `hqbuddy -dl` 递归扫描当前目录的 XiST 位流，默认显示 BIN，可切换到 BIT。点 **Rescan** 刷新文件，点 **Detect & Filter** 通过 cable 读取并筛选型号，点型号按钮取消筛选。搜索框可按路径、设计名或器件进一步筛选。相同型号可能对应不同板卡和引脚布局，请核对板卡版本。双击文件或点 **Download Selected** 会重新检测型号并开始下载，双击备注列可编辑备注。
  - 型号筛选和下载前校验会区分器件修订版：`SA5T-100-D0A2` 对应 `SA100K_A2`，`SA5T-100-D0` 对应 `SA100K`。
  - Windows 下启动下载器时，原终端可继续使用，不额外打开空白终端。
  - 目录路径横跨整行显示。路径超过窗口宽度时，选中目录即可在表格下方查看自动换行的完整路径。
  - 选中文件后点 **PASS** 或 **FAIL**（列表快捷键 P / F），按 Delete 清除标记。用 **All tests** 下拉框查看未测、通过或失败项。手动标记与下载状态相互独立，按相对路径保存在扫描目录的 .hqbuddy_dl_marks.json，同名文件重新生成后请复核标记。

详见 [reference/insight.md](reference/insight.md)。

### SoC 工作流（`-soc`）

统一入口 `hqbuddy -soc <sub> [--json] [--project DIR]`，仅使用 GCC 工具链（托管目录 `%APPDATA%\hqbuddy\toolchains`，不修改全局 PATH）：

| 目标 | 器件/内核 | 预设来源 | 能力边界 |
|---|---|---|---|
| `sa5z30` | SA5Z-30 / Cortex-M3 / `SEAL` | 内置官方 Demo | `ex4_uart` 已适配 GCC；`build fpga/mcu/all`、`merge` |
| `sa5z50` | SA5Z-50 / Cortex-M33 STAR / `SEAL` | 内置官方 Demo | `ex4_uart` 已适配 GCC；`build fpga/mcu/all`、`merge` |
| `sk7z80` | SK7Z-80 / STAR Cortex-M33 / `SHARK` | `SK7Z-80_XIST_STAR_demo_*.zip` 或 `--demo` | `build mcu`、官方加密模型 `xsSTAR.vp` `sim --mode smoke`；通用 IROM/UART 固件预载无公开接口时返回 `PRELOAD_UNAVAILABLE`；仅精确匹配已核验 SHA-256 的模型版本在能力报告中提供 `public_sram_bist`（公开 BIST 片内 16 KiB SRAM0 探针实验），未开放 CLI 任意 BIN 执行 |
| `tinysoc` | 智多晶 RISC-V 软核 | 内置 UART 样例与模板 | `new/build/bin/fw/sim/ocd/boardtest`；`sim` 每次在 `--work` 根下建独立运行目录并清理 |

```bat
hqbuddy -soc list
hqbuddy -soc setup all --install
hqbuddy -soc new demo30 --target sa5z30 --preset ex4_uart
hqbuddy -soc build all --project demo30 --json
hqbuddy -soc sim --project demo --mode firmware --expect "Hello TinySoC!" --json
```

退出码契约：`0` 成功、`2` 参数/项目错误、`3` 缺环境或能力不可用、`4` 工具/产物失败、`5` 仿真断言不符、`6` 超时。`--json` 只向 stdout 输出单个 UTF-8 JSON 对象。厂商离线包安装前执行可信 SHA-256 校验（内置清单 / `--expect-sha256` / `--trust-file`），失败不产生半安装版本。详见 [reference/soc.md](reference/soc.md)、[skills/hqfpga/references/soc_workflow.md](skills/hqfpga/references/soc_workflow.md)、[skills/hqfpga/references/tiny_soc.md](skills/hqfpga/references/tiny_soc.md)。

### 工具与辅助

`-ipgen` / `-gen_hqip` / `-update_ip`（IP 网表）、`-encrypt`（HDL 加密）、`-bitinfo`（位流头解析）、`-ipdoc`（手册定位）、`-clean`（按清单清理，`-force` 跳过确认）、`-pmic`（评估板电源管理）、`-doclist` / `-docget`（官网文档）、`-regression`、`-opt` / `-seed_sweep`（`hq_opt/` 优化工作区）。详见 [reference/tools.md](reference/tools.md) 与 [reference/commands.md](reference/commands.md)。

## 帮助与命令查询

主帮助（无参数、`-h`、`--help`）保持 24–40 行（硬上限 45 行）；所有帮助均为英文且无副作用：不读取业务配置、不启动 GUI、不定位工具、不联网、不清理文件。

```bat
hqbuddy -h                  :: 主帮助（常用流程、分组与详细帮助入口）
hqbuddy -h all              :: 全部公开命令与别名索引
hqbuddy -h <group>          :: 分组命令与示例：setup/project/implement/analysis/simulation/debug/soc/utility
hqbuddy -h <command>        :: 单命令详细帮助（如 -h -cfg、-h -soc）
hqbuddy <command> -h        :: 同上；嵌套子命令用 -soc build --help、-xpn inspect --help 等
```

- 帮助请求早于配置写入、工具定位与业务副作用；`--` 之后的透传参数及 `-cmd -e "<tcl>"` 内的 `-h` 不会被误判为帮助；未知主题返回非零并给出帮助入口，不会进入默认构建或 GUI。
- 机器可解析输出：`--json` 模式 stdout 仅一个 JSON 对象；普通输出保留英文锚点 `Error:`、`Warning:`、`[FAIL]`、`[WARN]`、`[ ok ]`、`[OK]`、`[skip]`、`[FPGA]`。
- 业务层不直接渲染退出码，入口统一处理；新命令退出码约定：`0` 成功、`2` 参数错误/歧义、`3` 缺依赖或固定版本失效、`4` 配置读取/写入失败；既有命令保持原约定（`-root` 失败改为非零，见升级说明）。

## 3.x 升级注意事项

- **界面语言**：代码、注释、帮助、CLI 提示、错误、日志与 JSON `message` 已全部英文化；依赖旧中文输出文本匹配的脚本请改用退出码、JSON `code` 或英文文本。用户数据、Unicode 路径、外部厂商中文日志仍原样兼容。
- **管脚预检与查询（4.1.3）**：`-doctor` 的 UPC 引脚预检改为按 TCL 求值（兼容 `set/if` 分支），新增撞球号（FAIL）、同一信号多球号约束（FAIL）、时钟互补脚被其他非时钟信号占用（FAIL，`PHY-CHK-029`）检查，并对顶层 IO 端口未写显式 `pin.set` 的情况给出 `WARN` 提醒 `BIT-11`（WARN 不改退出码；参数化位宽端口不猜测）。`-get_pin_bank` 支持多球位单会话批量查询与 `--json`；`-udev` 新增 `--json`（报告文件照常写入 `-o` 目录，stdout 只输出单个汇总 JSON）。
- **`-cfg` 行为变化**：不再默认打开编辑器（旧行为等价于显式执行 `-cfg edit`）；新增 `show/scan/add/remove/use/auto` 与 `--json`，并采用上述 `0/2/3/4` 退出码。
- **`-root` 失败退出码**：从旧版返回 0 改为非零（缺安装/固定失效为 3，配置损坏为 4），stdout 为空，错误与 `Next:` 写入 stderr。
- **固定版本不回退**：旧 `selected_build` 在失效或同名多路径不再静默切换到最新版；使用 `hqbuddy -cfg show`、`hqbuddy -cfg use "<path>"` 或 `hqbuddy -cfg auto` 修复。
- **配置兼容与迁移**：`%APPDATA%\hqbuddy\config.json` 的 `scan_path`、旧 `scan_roots`、`selected_build`、SoC 工具路径与未知键继续读取；只读操作不改写文件，首次显式写入时把 `scan_roots` 迁移为 `scan_path`，`auto` 清除 `selected_path`/`selected_build` 但保留其他键。新增精确路径字段 `selected_path` 高于 `selected_build`。
- **已删除的旧 SoC 入口**（3.74.0 起，与旧版相同）：`-list_soc` → `-soc list`；`-new_soc` → `-soc new --target ...`；`-mcu_build` → `-soc build mcu`；`-merge_bin` → `-soc merge`；`-tinysoc new|bin|fw|sim|list|ocd|boardtest` → `-soc new|bin|fw|sim|list|ocd|boardtest --target tinysoc`。
- **开发与钩子**：`AGENTS.md` 改为简短英文规则；`hooks/pre-commit` 从暂存区校验 README 顶部版本标记注释下的版本行与 `__version__`，并运行暂存区英文扫描（`git config core.hooksPath hooks` 启用）。版本仍以 `hqbuddy/__init__.py` 为唯一来源。Python 最低 3.10，Ruff 配置见 `pyproject.toml`。
- **回退方案**：本版本仅本地提交、尚未正式发布；如需回退，切换回上一版本（如 3.74.3/3.75.0）的可执行文件即可。配置损坏时先备份 `%APPDATA%\hqbuddy\config.json`，`hqbuddy -cfg edit` 修复；不需要旧字段时用 `hqbuddy -cfg auto` 清除固定项。回退 3.x 旧版后若曾使用 `selected_path` 固定版本，旧版不识别该字段，可把目标路径写回旧版 `scan_path` 或删除该键。

## 故障排查

| 现象 | 原因与处理 |
|---|---|
| `Error: No HqFpga installation found.` | 有界发现未命中：运行 `hqbuddy -cfg scan` 查看候选，用 `hqbuddy -cfg add "<父目录或安装目录>"` 登记，再 `hqbuddy -root`。 |
| `Fixed HqFpga path is invalid` / 固定 build 缺失或歧义 | 固定项失效或多路径同名：`hqbuddy -cfg show` 查看原因，`hqbuddy -cfg use "<完整路径>"` 重新固定或 `hqbuddy -cfg auto`。 |
| `CONFIG_INVALID` / 配置写入失败 | 错误包含配置路径与行列或原因，原文件不会被覆盖；用 `hqbuddy -cfg edit` 修复，检查文件/目录权限与磁盘空间。 |
| 工具缺失、模型/仿真库缺失 | `hqbuddy -soc doctor --target <id> --for <stage>` 或 `hqbuddy -simlib`；检查 `config.json` 的显式工具路径（失效会明确指出键名）。 |
| 构建/仿真结果异常 | 先运行 `hqbuddy -status <project> --json`、`hqbuddy -report errors <project> --json` 或 `hqbuddy -doctor <project>`，核对输入新鲜度与退出码。 |

## 进阶参考与构建分发

- 公开参考资料目录 `reference/`：`setup.md`（构建、离线分发、版本选择与迁移）、`project.md`（工程管理与 Git 定义）、`implementation.md`（流程、优化、OOC 与去重实现细节）、`rtl-and-reports.md`（RTL/FSM/报告/状态）、`xpn-eco.md`（XPN 分析与 ECO）、`insight.md`（HqInsight/Insight X/HQWave）、`soc.md`（SoC 全流程与 Tiny_SoC）、`tools.md`（IP/加密/GUI/下载器/工具）、`commands.md`（逐命令参数速查与历史说明）。
- AI Agent 技能资料位于 `skills/hqfpga/` 与 `skills/ipcreator/`，随源码分发包提供最新说明。
- 构建独立 EXE 并注册到用户 PATH、安装 skills：

```bat
python build.py
python install_skill.py --opencode
```

构建前会检查 `%APPDATA%\hqbuddy\hqbuddy.exe -v`。已安装版本与源码相同、更新或无法识别时，停止并返回退出码 1，不清理文件、不安装技能。确需重装或降级时运行 `python build.py --force`。

Windows 下，若仓库或 `%APPDATA%\hqbuddy` 中的旧 EXE 正在使用，构建会显示 `[PENDING]`，后台每 2 秒尝试替换一次，最长等待 24 小时。关闭旧程序后自动生效，连续构建以最新暂存版本为准。可查看目标目录的 `hqbuddy-update.log`，用 `hqbuddy -v` 确认生效版本。超时或重启中断后可重新构建。

安装目录中的每个版本首次执行普通命令时向标准错误流提示一次版本号。查看帮助、使用 `--json`、`-v` 或内部 GUI 启动命令时不显示也不消耗提示。

- 导出离线源码分发包（含 `reference/`，不含 EXE）：

```bat
python export.py -o dist_pkg
```

- 开发检查（先执行 `py -3 -m pip install -r requirements-dev.txt` 安装 Ruff 与 pytest，运行时不依赖）：`py -3 -m ruff check .`、`py -3 -m ruff format --check .`、`py -3 tools/check_language.py`、`py -3 -m pytest -q tests`。仓库规则见 [AGENTS.md](AGENTS.md)。
