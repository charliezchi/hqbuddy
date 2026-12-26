# Command quick reference


## 参数速查

| 参数                                  | 说明                                                                   |
| ------------------------------------- | ---------------------------------------------------------------------- |
| （无参数）                            | 显示英文主帮助（不启动 GUI，无副作用；`-h`/`--help` 相同）              |
| `<file>.hqprj`                      | 启动 HqFpga GUI 并打开工程                                             |
| `-h [all\|<group>\|<command>]`      | 分层英文帮助：主帮助 / 全部索引 / 分组 / 单命令详情（`<command> -h` 等价；未知主题非零退出） |
| `-cfg [show\|scan\|add <dir>\|remove <dir>\|use <path\|build>\|auto\|edit] [--json]` | 只读显示/有界发现/登记或移除扫描根/固定或解除版本/显式编辑配置；新命令退出码 `0/2/3/4` |
| `-root`                             | 打印所选 HqFpga 根目录；失败返回非零并在 stderr 给出英文 `Error:`/`Next:` |
| `-build_sel`                        | 交互式选择版本（支持搜索与 latest；与 `-cfg use/auto` 使用同一精确路径选择） |
| `-v`                                | 显示版本                                                               |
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
| `-get_pin_bank <pin> [<pin> ...] [-device <part>] [--json]` | 查询一个或多个球位所属 IO bank（多球位在单个 HqFpga 会话内完成；`--json` 输出 `{"device", "banks": {球位: bank}}` 单个 JSON 对象；任一球位无 bank 时退出码为 1；器件缺省取当前目录 `.hqprj`） |
| `-pin2csv [<.hqprj>] [-o <out.csv>]` | UPC→CSV 管脚表：UPC 按 TCL 求值（条件分支取实际值）+ 器件封装表 join，全量管脚 CSV（utf-8-sig，Excel 直接编辑）；输出缺省 `<工程名>_pins.csv`（已存在则报错，`-o` 覆盖） |
| `-csv2upc <in.csv> [-o <out.upc>] [-device <part>\|<.hqprj>]` | CSV→UPC 管脚表：消费 `-pin2csv` 表头格式（Signal Name + Pin Name 列，其余非常规列回写为 `-attr`）；器件可解析时先校验全部球名；输出缺省与 CSV 同目录同名 `.upc` |
| `-ucf2upc <in.ucf> [-o <out.upc>]` | Xilinx UCF 管脚约束转 UPC（厂商 ucf2upc 封装，FT110126 实测可用；无需设计；总线位输出为 名称<位> 形式需人工核对；输出已存在则报错，`-o` 覆盖；`IOSTANDARD=` 自动规范化为厂商模板要求的 `IO_TYPE=`，否则流程报 PHY-CST-084 并失败） |
| `-ddrcheck <board.csv> -device SA5T-200-D0-7H676CI [-o dir] [-export_upc]` | Check DDR Memory Byte Groups and write HTML, PDF (local Edge, Chrome or Chromium), CSV and JSON. Use `-ddrcheck -template` for a blank template. Position-only UPC requires PASS and valid ports. |
| `-udev [<part>\|<.hqprj>] [--arch\|--iotype\|--pkg] [-o <dir>] [--fmt text\|csv\|html] [--json]` | 原生器件报告：tile 架构图 / IO 类型表 / 封装管脚（+CSV），报告文件照常写入 `-o` 目录（缺省当前目录，给 agent 用建议显式指定临时 `-o` 目录）；`--json` 时标准输出仅打印一个汇总 JSON 对象（`device`、`family`、`sections`、`files`、`arch_counts`、`pkg_pins`），方便脚本直接解析；无需设计，目标缺省先探测 `.hqprj` 再进交互选择 |
| `-pinmap [<.hqprj>\|<.upc>] [-match <pattern>] [-bank <b[,b..]>] [-device <part>] [-o <out.html>] [-no_open]` | 管脚位置图（HTML）：UPC 管脚画到芯片 IO 行（按 bank 明细、DDRCTRL 等硬核红色）和封装球图上；差分 N 端按配对 site 补出；`-match` 按信号前缀/通配符筛选，`-bank` 只画指定 bank；输出缺省 `<工程名>_pinmap.html` |
| `-prj export [<.hqprj>]` / `-prj check [<.hqprj>]` | 导出 Git 工程配置 / 使用官方 Tcl 校验本地工程 |
| `-prj diff [<.toml>]` / `-prj apply [<.toml>]` | 预览差异 / 重建本地工程 |
| `-prj gitignore` | 追加工程本地状态和构建目录的 Git 忽略规则 |
| `-new_prj <name> [-device <part>]`  | 从模板创建`.hqprj` 工程                                              |
| `-soc <sub> [options]` | 统一 SoC 入口：`list/doctor/new/status/build/merge/sim/setup` 及 Tiny_SoC `bin/fw/ocd/boardtest`；支持 `--project`/`--json`，详见『SoC 工程』章节 |
| `-native [syn\|route\|bit\|status] [<file>] [-rebuild]` | 原生分阶段执行、校验和 GUI 接续，默认执行至 bit，输出到 `hq_run/` |
| `-build [<file>]`                   | 生成 run_hqprj.tcl 并执行完整 FPGA 实现流程（`-bin_only [<name>]` 与 `-flow` 同语法；产物校验：无新鲜 bin/bit 则非零退出）；`-looptdo` 改走 `hq_opt/` 统一搜索与验收（`-n/-j/-timeout/-max_time/-max_attempts/-slack/-hold_slack/-ins/-ins_x/-dl/--json`） |
| `-vcd <file> [--match text] [--clock clk] [--when predicates] [--signals names]` | Inspect digital VCD signals or return an event window as JSON. Use --match alone for header search. |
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
| `-doctor [<.hqprj>] [--json]`       | 工程体检：源文件/模块重复/时间戳一致性/器件合法性/授权检查（license.query）/UPC 引脚预检/HqInsight 状态一次全查。UPC 引脚预检按 TCL 求值分支（同 `-pin2csv`）：FAIL 含非法球号、两信号撞同球号、同一信号多球号、时钟非 P 侧、时钟互补 N 侧被其他非时钟信号占用（提前拦截 build 的 `PHY-CHK-029`）；WARN（不改退出码）含顶层 IO 端口未写显式 `pin.set`（提前预警 bitgen `BIT-11`，参数化位宽端口不猜测只跳过） |
| `-seed_sweep [<.hqprj>] [-n N] [-j J] [-ins\|-ins_x] [-no_dl] [-dl] [--json]` | 统一 `hq_opt/` 多种子扫描：综合一次存共享 UDB，再以最多 `-j`（默认 2）并行跑 `-n`（默认 3，尝试数量）个 seed，每 seed 在 `hq_opt/.work/runs/<run_id>/seed/seed<N>/` 独立运行并验收；摘要 `hq_opt/summary.{json,csv}`、`best/`（Insight/Insight X 存 `best_insight*` 仅导出）；默认静默不打开下载器，显式 `-dl` 才打开，`-no_dl` 兼容；`-ins`/`-ins_x` 校验并复用已验收插桩/Insight X 输入而不覆盖正式调试会话；不支持组合提前拒绝 |
| `-opt status\|list\|select <candidate>\|clean [--dry-run] [--keep N] [--run ID] [--json] [<.hqprj>]` | 查看 `hq_opt` 摘要/best、列出候选、重验哈希/工程/器件后选定候选并原子发布、预览/清理历史批次（保护选中结果、活动任务和备注）；`--json` 输出单个对象 |
| `-copy_prj <src.hqprj> <dst_dir>`   | 复制工程（源码+约束+.hqprj）到新目录并改写 FILE 路径为 `$WORK_DIR$` 相对引用 |
| `-set_top <name> [<.hqprj>]`        | 设置顶层模块`TOP_MODULE`（工程可省略，自动探测）                      |
| `-clean [-force]`                   | 按`clean_list.json` 清理工程目录，`-force` 跳过确认                |
| `-ipgen [<file>] [-lang <lang>]`    | 根据`.hqip` 生成 IP 网表（生成前先用 `ipcr_chkmeta` 校验配置），省略时自动检测 |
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
| `-serv`（交互 REPL）/ `-serv -f <file.tcl>` | 常驻 hqfpga 会话（单连接生命周期内多命令、状态持久；命令仅限 ASCII，含中文内容的外部脚本用 -f + ANSI/GBK 文件） |
| `-cmd [<file>]`                     | 通过 hqfpga CLI 执行 TCL 脚本（flow 生成的脚本比工程旧时警告重新 `-flow`）；缺省时进入 hqfpga 交互式 CLI |
| `-regression [--offline] [base_dir]` | 一键回归套件；`--offline` 自包含（%TEMP% 自建迷你工程跑 doctor/filelist/--hook/synopt/bitinfo/-analyze/错误路径 9 项，无需基线目录/板卡）；缺省板卡模式需 r21a 基线（base_dir）

