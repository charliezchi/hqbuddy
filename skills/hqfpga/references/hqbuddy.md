<!-- 来源：hqbuddy 仓库 README 与公开参考蒸馏（hqbuddy 用法参考）。对齐版本：hqbuddy 4.0.3 -->

# hqbuddy 用法参考

hqbuddy 是 HqFpga 的辅助工具集（Python 编写，发布为独立 `hqbuddy.exe`），封装了版本管理、流程执行、工程文件操作、IP 生成、下载调试等常用操作。**操作 HqFpga 时优先使用 hqbuddy，而不是直接拼 hqfpga.exe 命令。**

## IO Explorer (4.2.0+)

- Prefer `hqbuddy -io HSUL12 VREF -device SK7Z-80-D1-8U100CI -dir INOUT -json` for clean candidates. Replace the device option with a leading project path for project device selection.
- Use `hqbuddy -io demo.hqprj -attr VREF -json` to compare standards and `hqbuddy -io demo.hqprj HSUL12D -pins -vccio 1.2 -json` for reverse lookup. Check the actual ball with `-pin C1 -vccio 1.2`. Without voltage, pin queries use a union. Preserve raw vendor tokens and treat unknown results as unverified.
- Use `hqbuddy -io demo.hqprj -port 'dq[0]' -json` or `-check -json` for explicit UPC assignments. Inspect statuses even on exit 0. Exit 1 can include mismatch details. Shared VREF, pairing, global defaults and implementation rules require separate verification. Loaded UPC values can contaminate native candidate lists.
- `hqbuddy -io -gui` starts a loopback browser session with device search and automatic loading on selection. Keep the terminal open while browsing. On Attributes, search Pin, IO standard and Attribute. Clear Attribute to restore all details. Compare shows one attribute across all matching standards. Click a standard to open its attribute details. Filter Package by Bank to narrow pin search and counts. Select a ball to see its expanded list of available standards. Click a standard to view its attributes. Cancel stops an active load. Closing the tab stops the local server after a grace period. Use `-gui -device PART -o file.html` for an offline snapshot. Use `-refresh` after a device database change.

## 退出码与输出语义（agent 判成败用退出码/JSON，不要匹配自然语言）

- 命令行为全部为英文：帮助、提示、错误、警告、日志与 JSON `message`；README 与技能说明保留中文。
- 常规命令：`0` = 成功；失败为非零（多数为 `1`）。`-doctor` 任一 FAIL → 1。`-root` 失败返回 3（配置损坏返回 4）。
- `-cfg` 新命令（`show/scan/add/remove/use/auto` 支持 `--json`）：`0` 成功、`2` 参数错误/歧义、`3` 缺安装或固定版本失效、`4` 配置读取/写入失败。
- `-soc` 退出码：`0/2/3/4/5/6`（成功/参数或项目/缺环境能力/工具产物/仿真断言/超时）；`--json` 时 stdout 仅一个 UTF-8 JSON 对象。
- `-flow` 成功只表示已生成脚本。普通实现用 `-native` 校验阶段和产物，脚本实现用 `-build` 校验新生成的位流。
- hqfpga 子进程崩溃码（如 4294967295）已被归一化为 1。
- 帮助：`hqbuddy -h` 为紧凑主帮助（≤45 行）；`-h all` 列全部命令，`-h <group>` 列分组，`-h <command>`/`<command> -h` 显示命令详情；未知主题非零退出。帮助无副作用。

## 版本与配置

- 多版本 HqFpga 并存时，hqbuddy 使用统一选择规则：
  - 固定项优先：`selected_path`（精确安装目录）高于旧 `selected_build`；固定项失效或同名 build 多路径时**不会静默切换版本**，返回非零并提示修复。
  - 其次查显式 `scan_path` 列表（每个根一层 `hqv*_xist_*_win64`），无可用项时做有界系统线索发现（PATH 中的安装根或其 build/win_x64/bin 目录、全部本机固定磁盘根、少量常见一级父目录）。同一优先级内选最新有效版本。扫描列表按来源优先级列出并去重。不递归全盘、不访问默认网络盘、不执行候选工具。
- 配置文件仍为 `%APPDATA%\hqbuddy\config.json`；`scan_path`、旧 `scan_roots`、`selected_build`、SoC 工具路径（`arm_gcc`/`riscv_gcc`/`make_path`/`modelsim`/`openocd`）与未知键继续兼容。新增 `selected_path` 字段；只读操作不改写文件，显式写入时迁移 `scan_roots` → `scan_path`，`auto` 只清除 `selected_path`/`selected_build`。
- **agent 无需手改 JSON**：用 `hqbuddy -cfg` 命令管理：
  ```bat
  hqbuddy -cfg scan                      :: 只读查看候选与组件可用性
  hqbuddy -cfg add "D:\FPGA Tools"      :: 登记父目录（或直接传合法安装目录）
  hqbuddy -cfg use "D:\FPGA Tools\hqv3_xist_3.1.1_FT122026_win64"
  hqbuddy -cfg auto                      :: 解除固定，恢复自动选择
  hqbuddy -cfg show --json               :: 配置路径、选择规则、候选与下一步（不泄露未知键）
  hqbuddy -cfg edit                      :: 唯一显式打开编辑器的入口
  hqbuddy -root                          :: 验证：stdout 一行实际根路径；失败非零并给出 Next
  ```
- 配置写入在文件锁内重读最新内容、保留未知键与 Unicode 路径，并用同目录临时文件原子替换；损坏配置不会被默认值覆盖。

## 工程文件（.hqprj）操作

- `.hqprj` 是 INI 风格工程描述：器件（`FAMILY`/`DIE`/`PACKAGES`/`SPEEDS`/`CONDITION`）、`TOP_MODULE`、`FILE_SRC`（.v/.vh，各配一行 `FILE_TIME`）、`FILE_TC`（.sdc）、`FILE_PC`（.upc，各配 `FILE_TIME_CST`）。器件型号以所选安装的 `dv_list.xml` 为准，速度或条件字段可为空（如 `SL2E-2V-32SY` 的 `SPEEDS`/`CONDITION`）
- 3.56.0 起，Git 提交 hqbuddy.toml 和工程输入。首次迁移用 `-prj export [<.hqprj>]`，`-prj gitignore` 追加忽略规则（不动已跟踪文件）。新检出用 `-prj apply [<.toml>]` 重建，`-prj check` 官方读回。`-prj diff` 只读比较，保留 GUI 修改用 export，保留 Git 定义用 apply。定义一致时保留本机运行状态。
- `hqbuddy -new_prj <name> [-device <part>]` — 从模板创建工程（无器件时交互选择）
- `hqbuddy -add <files...> [<.hqprj>]` — 添加文件：`.v/.vh/.sv/.svh`→FILE_SRC，`.sdc`→FILE_TC，`.upc`→FILE_PC；支持 `.f` filelist；目标工程可显式指定，缺省探测 cwd
  - 【实测】`-add` 同名文件返回 "Nothing to add"(不覆盖)——修改源文件内容后需 `hqbuddy -refresh_time <prj>` 刷新时间戳，否则流程仍用旧产物
- `hqbuddy -set_top <name> [<.hqprj>]` — 修改 TOP_MODULE
- `hqbuddy -get_device [<file>]` / `-set_device [<part>] [<file>]` — 查看/修改器件（交互选择+模糊搜索，自动同步 .hqip 的 device= 并校验 dv_list）
- `hqbuddy -get_pin_bank <pin> [<pin> ...] [-device <part>] [--json]` — 查询一个或多个球位所属 IO bank（底层 `dv.get_pin_bank`，多球位合并到单个会话；`--json` 输出单个 JSON `{"device": ..., "banks": {...}}`，失败时为 `{"device": ..., "error": ...}` 或非零退出码；无工程时用 `-device` 绕过）
- `hqbuddy -refresh_time [<.hqprj>]` — 重建 `FILE_TIME`/`FILE_TIME_CST` 条目（数目不一致时 GUI 打不开工程，用这个修）
- `hqbuddy -copy_prj <src.hqprj> <dst_dir>` — 复制工程到新目录：源文件/约束按原结构拷贝，FILE 路径改写为 `$WORK_DIR$` 相对引用，时间戳重建（解决"拷目录后工程仍引用旧绝对路径"）
- `hqbuddy -sync_prj [<tcl>] [<.hqprj>]` reads generated flow scripts in GBK or UTF-8 with optional BOM. Use `set SDC_FILE {con/timing constraints.sdc}` or `set RTL_FILES [list {rtl/a one.v} {rtl/b two.v}]`. Use one `lappend` per file if ambiguous. Paths are relative to the project. Resolve duplicate scalar fields manually. Only `OUT_DIR=hq_run` supports safe writes. Unknown Tcl commands are skipped. Check warnings before relying on imported settings.
- `hqbuddy -filelist [<file>] [-o <out>]` — 提取 FILE_SRC 列表
- `hqbuddy -clean [-force]` — 按内置清单清理工程目录（保留 .hqprj）
- `hqbuddy -doctor [<.hqprj>] [--json]` — **接管陌生工程先跑这个**：源文件存在性/重复模块/时间戳一致性/器件合法性+授权（license.query）/UPC 引脚预检/HqInsight 状态，一次全查；任一 FAIL 退出码 1；`--json` 机器可读。UPC 引脚预检按 TCL 求值分支（同 `-pin2csv`）：FAIL 包括非法球号、两信号撞同一球号、同一信号约束到多个球号、时钟不在 P 侧、时钟差分/配对互补 N 侧被其他非时钟信号占用（build 报 `PHY-CHK-029`）；WARN（不改退出码）包括顶层 IO 端口未写显式 `phycst.pin.set`（bitgen 报 `BIT-11`，参数化位宽端口不猜测只跳过；UPC TCL 求值失败会回退字面行解析并告警）
- `hqbuddy -udev [<part>|<.hqprj>] [--arch|--iotype|--pkg] [-o <dir>] [--fmt text|csv|html] [--json]` — 原生 `'udev.*` 器件报告（**只需器件、无需设计**）。实现坑：同会话 `'udev.*` 互相干扰要分会话跑；`'udev.pkg.report` 直写控制台必须用 `-file`；`'udev.report` 的网格只在控制台输出里（3.23.0）。`--json` 时报告文件照常写 `-o` 目录，stdout 只输出一个汇总 JSON（`device/family/sections/files/arch_counts/pkg_pins`）；agent 查询建议显式带 `-o <临时目录>`，避免报告文件落到仓库根目录

## 流程执行

- **普通 FPGA 实现首选 `hqbuddy -native [syn|route|bit|status] [<.hqprj>]`**。默认 bit，按需接续到指定阶段，保存 hq_run 及 GUI 状态。要求 OUT_DIR=hq_run，先关闭同工程 GUI。用 status 核对已有断点，核实旧输出后才用 -rebuild 归档重建。
- 脚本执行用 `hqbuddy -build [<.hqprj>]`。需要 hook、.synopt.json、-bin_only、SoC 自动合并或 Native 不支持的输出目录时选用。普通脚本产物在 hq_tcl，不提供 Native 断点。不要用它绕过 Native 的锁或断点校验。
- `hqbuddy -flow [<file>] [-o <out.tcl>]` — **只生成 TCL 不执行**（退出码 0 仅代表生成成功）。要自定义流程时：先生成再改，用 `hqbuddy -cmd run_hqprj.tcl` 执行。
  - `-looptdo`：仅生成独立脚本 `hq_tcl/run_looptdo.tcl`（不综合/不搜索，兼容 `-o`），打印可执行命令；SDC/UPC 复制到 `looptdo_constraints/` ASCII 安全名以支持空格/中文/方括号路径。执行搜索用 `hqbuddy -build -looptdo ...`
  - `-bin_only [<name>]`：精简为只产 .bin
- `hqbuddy -synopt [<src.hqprj>] [-set k=<value> ...] [-show] [-clear]` — 工程级综合选项覆盖（sidecar `<proj>.synopt.json`，-flow/-build 全模式（及 `-ooc` 的 `.hqprj` 输入）自动注入 hqprj2tcl 默认值之后）。键：infer_ram/infer_rom/infer_srl/fsm_opt/expr_opt/mux_opt/dsp_map/share_opt/macro_rebuild（rtl.set，on|off）、sweep/clk_conv/data_opt/merge/cut_merge（lo.slo.set，on|off）、`fsm_encoding`=auto|onehot|binary|gray|johnson（fsm.set -encoding，综合前）、`postsyn_areaopt`=tiny|low|std|high|extra|extreme|none|auto（postsyn.areaopt，注入 design.rtlsyn 之后；effort=high 在中大设计上要 15-20 分钟）；`cdc_sync`=on|off|<N>（综合后 lo.cdc_sync_reg.insert；⚠️ FT110126 实测不可用：无跨域目标静默无效果、含真实跨域使构建崩溃，RTL 手写同步链）
- `hqbuddy -ooc [-top <module>] [-device <part>] [-I <dir>] [-o <file.v|dir>] (<.hqprj> | <src.v>...)` — **OOC 综合（不插 IO buffer）**：只截取 hqprj2tcl 流程的综合段执行（`design.analyze → design.rtlsyn -top → design.tdomap -no_ioins → nl.write`），输出恒为**单一扁平**网表（只有一个 `module <top>`，子层次内联）。输入二选一：一个 `.hqprj`（文件表/器件/综合选项取自工程，`-top` 缺省 TOP_MODULE、可换成工程内其它模块）或一个/多个 `.v`（必须 `-top`；器件取 `-device` 或当前目录唯一 `.hqprj`；只按给定顺序分析给出的文件——别处 `` `include `` 进来的宏只对之后的文件可见，顺序不对报 SFE-E-34；裸名 `` `include `` 用 `-I`）。输出缺省 `<工程目录|cwd>/ooc_synth/<top>_rtl.v`（`-o` 给目录或 .v 文件），同目录留 `<top>_rtl.rpt`/`<top>_rtl_pre.rpt`/`<top>_rtl.tcl`。**"未插入 IO buffer"是自证的**：RTL 显式例化的 IO 原语（如 DDR IP 的 xsIOBB/xsIOBO）原样保留，不能拿"IO 单元数为 0"当判据；命令比对 rtlsyn 后 / tdomap 后 / 网表文件内三处 IO 单元计数，相等才 `[OK]`，`-no_ioins` 未生效或报告缺失均 `Error:` + 退出码 1。裸 `.v` 输入的综合选项为新建工程默认值（要走工程设置就把 `.hqprj` 作为输入）。综合确定性：同输入重跑逐字节一致（仅时间戳头）。FT112926 实测。
- `hqbuddy -seed_sweep [<src.hqprj>] [-n N] [-j J] [-ins|-ins_x] [-no_dl] [-dl] [--json]` — 统一 `hq_opt/` 工作区的多种子 P&R 扫描：综合一次存共享 UDB，再以最多 `-j`（默认 2）并行跑 `-n`（默认 3，尝试数量）个 seed，每 seed 在 `hq_opt/.work/runs/<run_id>/seed/seed<N>/` 独立运行；只接受当前批次产物并通过 BIN/XPN/时序验收，合格集按 setup 降序、hold 降序、候选编号升序选 best，原子发布 `hq_opt/summary.{json,csv}` 与 `hq_opt/best/`；失败/部分失败非零退出，无合格候选 `best=null` 并保留上一轮 best。`-ins` 复用已验收的新鲜 HqInsight 插桩输入（不 refresh/不覆盖正式调试会话），`-ins_x` 复用当前验收的 Insight X 构建；两者结果分开存放（`best_insight*`）且当前仅允许导出，不支持直接 program/capture/release。默认静默不打开下载器，`-no_dl` 兼容，显式 `-dl` 才打开，不隐式操作 JTAG；`--json` 输出单对象（`ok/code/result/log`，错误含 `error`）
- `hqbuddy -build -looptdo [<src.hqprj>] [-n N] [-j J] [-timeout S] [-max_time S] [-max_attempts N] [-slack ps] [-hold_slack ps] [-ins|-ins_x] [-dl] [--json]` — 在 `hq_opt/.work/runs/<run_id>/looptdo/` 隔离运行厂商 `design.looptdo`（`-rundir .`，受控 cwd）；`-n` 是期望收集的合格结果数（默认 1）、`-j` 默认 2、`-timeout` 单任务秒数（默认 1800）、`-max_time` 全局上限（默认 3600）、`-max_attempts` 可选尝试上限；解析 `_qor.csv`/`_ok.list`/各任务报告并按任务 ID 关联（`t0` 任务 ID 不是 seed，实际 seed 记 null），兼容空文件/表头差异/超时/结果不全/零退出未完成；与 seed_sweep 共用验收、排名、发布。已在本机 HqFPGA 3.1.1 FT121726 验证相关参数，其他版本以本机 `help design.looptdo` 为准
- `hqbuddy -opt status|list|select <candidate>|clean [--dry-run] [--keep N] [--run ID] [--json] [<.hqprj>]` — 查看 `hq_opt` 摘要与 best；列出某批次候选（含来源流/策略/任务 ID/seed/setup/hold ps/Fmax MHz/耗时/状态/原因/相对路径与哈希）；`select` 重验哈希、工程、器件和输入指纹后原子发布 best；`clean` 默认保留最近 5 批并保护选中结果、活动任务和备注；`--json` 单对象输出，工具日志在 `hq_opt/.work/logs/` 或批次 `logs/`
- `hqbuddy -xpn ... --opt [--run ID --candidate ID]` / `-xpn2bin ... --opt` / `-eco ... --opt` — 显式使用 `hq_opt` 选定候选的布线 XPN，工作区固定为工程级 `hq_xpn/`（不会在 `best/` 或候选目录嵌套 `hq_xpn/`），导出 manifest 记录来源 `run_id`、任务 ID 和哈希
- **insight 流程约束路径坑**：`.hqprj` 的 FILE_TC/FILE_PC 被 insight 流程使用时必须是 `$WORK_DIR$` 前缀（其 cwd 是 hqins_impl/），相对路径会"成功"却无 bin
- **bitgen 需要引脚约束**：工程无 `.upc` 时 bitgen 必停 `ERROR(BIT-11): pads have no location constraint`——route 成功后停这是预期，补 .upc 即可

## 报告与分析

- `hqbuddy -report [<dir>|<.hqprj>] [-paths N] [--json] [--diff <dirB>]` — **主流程报告摘要（agent 必用）**：Fmax（各时钟）/WNS（MET/VIOLATED）/资源利用率（IO/SLICE/LUT/FF/BRAM/DSP）/bit 文件；`-paths N` 提取最差 N 条违例路径；`--diff` 两轮对比；`--json` 机器可读
- `hqbuddy -analyze [<.hqprj>] [-n N] [-detail] [-toggle_rate X] [-o <dir>]` — **实现前设计体检**：综合一次（不 P&R），六类报告落 `<工程根>/analysis/`（clocks/fanout/clkdom/hier/power/loop.rpt，重跑只覆盖本工具 .rpt）+ stdout 摘要。FT110126 实测格式：`nl.clock.detect`/`ta.clock.list` 是返回值式（已 puts 捕获）、扇出排行需先 `nl.flatten -nmnc`、功耗需布线后设计（优雅降级）、`nl.hier.report` 该版本无输出；每段 catch 防护
- `hqbuddy -autosdc <src.hqprj> [-period ns] [-o out.sdc]` requests `tc.autogen -print` even with a period. A failed tool exit or missing clock leaves the existing SDC intact. FT110126 batch mode can return no output. Use `--detect` for a skeleton and review the clocks. Verify IO delays separately.
- XPN 可视化三件套（均从布线后 XPN，`-no_open` 静默、`-lang chs|eng`）：`-heatmap`（rtheatmap 热力图 JSON，只布局的 XPN 出全零图）、`-floorplan`（ChipEditor 布局图，只需布局）、`-routing`（rtviewer 布线图）；`-ffloc <clk_net> [<.xpn>]` — 导出某时钟域全部 SLICE FF 物理位置（官方 extr_slice_ff_loc 移植）
- `hqbuddy -xpn [工程] [-ins|-ins_x] [--build] --json` — 导出到 hq_xpn/。网表分析与修改见 [XPN 与 ECO](xpn.md)。
- `hqbuddy -xpn2bin [文件.xpn] [-o 文件.bin]` — 只生成。确认需要下载后加 `--dl`。
- `hqbuddy -bitinfo <file.bin> [...] [--json]` — 纯 Python 解析 XiST 位流头（设计名/器件/架构/日期/大小；与 -dl 同一解析器；只读无会话），下载前核对 bin 身份

## 管脚工作流

- `hqbuddy -pinplan <src.hqprj> -board <板卡名> [-o <upc>]` — 引脚规划骨架：ioh.get_ports 取端口，按 boards/<板>.md 的 net→pin 表生成 phycst.pin.set 骨架（未匹配标 TODO）
- `hqbuddy -ddrcheck board.csv -device SA5T-200-D0-7H676CI [-o dir] [-export_upc]` checks one DDR interface against PS05402 Memory Byte Groups (Byte Lanes). Use `hqbuddy -ddrcheck -template` for Signal,Pin,Bank,Port (last two optional). Include eight DQ, DM and both DQS pins per zero-based group. Confirm DRAM-side naming. Inspect HTML, PDF, JSON and CSV. If local browser printing fails, use the current HTML and disregard any older PDF. Only export positions after PASS with unique RTL ports. Port defaults to Signal. Negative differential pins and references are omitted. No hardware or project required.
- `hqbuddy -pinmap [<.hqprj>|<.upc>] [-match <pattern>] [-bank <b[,b..]>] [-device <part>] [-o <out.html>] [-no_open]` — 管脚位置图（自包含 HTML）：UPC 管脚画到芯片 IO 行（IO 行全貌 + 按 bank 明细，DDRCTRL 等硬核红色）和封装球图上；差分 N 端按配对 site 补出；无需实现过设计。**用户要看管脚/IO 在芯片上的位置、IO 与硬核的相对位置、或核对一份引脚约束时用这个**，agent 加 `-no_open`；读图方法、配色约定与实现坑见 [pinmap.md](pinmap.md)
- `hqbuddy -ucf2upc <in.ucf> [-o <out.upc>]` — Xilinx UCF 管脚约束转 UPC（厂商 ucf2upc 封装，FT110126 实测**可用**；无需设计；总线位输出为 名称<位> 形式需人工核对）
- `hqbuddy -pin2csv [<.hqprj>] [-o <out.csv>]` / `-csv2upc <in.csv> [-o <out.upc>] [-device <part>|<.hqprj>]` — UPC↔CSV 管脚表互转（Excel 工作流，两者配对）。**本地实现，勿用厂商 TCL 原生命令**（FT110126 实测 pin2csv 对已分配信号不填 Pad Location、csv2upc 静默产空 UPC）。pin2csv 先按 TCL 求值 UPC（板卡变体 set/if 条件分支取实际值）再与 'udev.pkg.report 封装表 join；csv2upc 消费其表头格式，器件可解析时先校验球名；vccio/ioh 约束不进 CSV 往返

## hqfpga CLI 驱动

- `hqbuddy -cmd` — 进入 hqfpga 交互式 CLI
- `hqbuddy -cmd <file.tcl>` — 执行 TCL 脚本（原样输出）
- `hqbuddy -cmd -e "<tcl>" [-q]` — 执行单条 TCL 命令；`-q` 过滤 banner 与 `Info:` 行，只留结果与警告/错误。例：
  ```bat
  hqbuddy -cmd -e "dv.setup SEALION SL2-12E-8F256; dv.query" -q
  ```
- 内部侧会话（doctor/udev/pin 查询等）的 hqfpga 日志统一落 `%TEMP%\hqbuddy\hq_logs\hqfpga.log`（最后一轮覆盖），用户 cwd 不被污染

## IP 与仿真库

- `hqbuddy -gen_hqip [<meta.xml>] [-device <part>] [--ip <name>] [--set k=v ...]` — 生成 IP 默认配置 `.hqip`（无参时交互式 IP 选择器；`--ip Tiny_SoC` 按名字非交互选择，`--set` 直接覆盖 [General] 键值，如 `--set INPUT_PARAMS.RAM_SIZE=65536`）
- `hqbuddy -ipgen [<.hqip>] [-lang <lang>]` — 生成 IP 网表（经 ipdepot `_ipgen_.desc` 定位 ipgen 程序）
- `hqbuddy -update_ip [<.hqprj>]` — 工程内所有 .hqip 全部重新 ipgen
- `hqbuddy -simlib [<dir>]` — 严格编译 XiST 仿真库到 ModelSim/QuestaSim（按器件家族分库：**XiST_SEAL / XiST_SEALION / XiST_SHARK**，同名原语各家族内容不同；各家族库仅编译本家族目录，库编译统一增加 `SIM` 宏；个别 SV 语法模型自动以 -sv 重试，**任一失败即非零退出且不替换旧库**；3.74.0 起在干净临时目录/本地 modelsim.ini 编译，成功后原子发布并写 `XiST_simlib.json` 记录、更新映射。门级仿真 `-L XiST_<家族>`：SL2S-25E→XiST_SEALION、SA5Z→XiST_SEAL、SK7Z→XiST_SHARK；`-soc doctor`/`-soc sim` 会校验记录与当前官方模型摘要）

## 第三方综合

- `hqbuddy -edf2v <a.edif> [-o <a.v>] [-device <part>]` — 第三方 EDIF 网表转 XIST 原语 Verilog（门级仿真用）
- `hqbuddy -netlist_build <a.edif> --upc <u.upc> --sdc <s.sdc> [-o <bin>] [-device <part>]` — 第三方网表一键 P&R+位流（缺 .upc 报 BIT-11）

## 下载与调试

- `hqbuddy -dl` — GUI 下载器（detached 不阻塞；递归扫描 .bin 按位流头过滤 FPGA bitstream，点击即下载）；带参数透传 hqdnload
- `hqbuddy -cable [args...]` — 启动 cable.exe，参数透传（`--sealion` 下载前自动校验 `--model` 与板上实测型号一致）
- `hqbuddy -wave [工程或目录 / 文件.vcd ...]` — 独立 HQWave，默认打开最新原生、Insight X 或目录 VCD。用 `--pick` 手选，Ctrl+L 打开最新，F5 重载。

## HqInsight 在线逻辑分析仪

- `hqbuddy -insight` — 状态；`-init` 初始化；`-ls [kw]` 列信号；`-add/-del <sig>`（`-type sample|trigger|both`）；`-run` 跑插桩实现流程；`-trig [<expr>]` 布防；`-capture [-force] [-timeout N] [-o prefix]` 抓 VCD
- `hqbuddy -insight -refresh` — 原地重建插桩产物（保留信号选择与触发条件，等价 GUI 保存）。改 IP/RTL（逻辑**或属性**，含 IP 内部 include 的文件）后必须先 refresh 再 -run；也是 HQINS001 的恢复入口
- `hqbuddy -insight -depth N [-windows W] [-level L] [-position P]` — 采样参数（深度/窗口改后必须 -run+重下载才生效）
- `hqbuddy -insight -selftest` — 确定性回归自测（下载→布防→抓取→校验计数序列）
- 详见 references/insight.md（探针陷阱/触发语义/板况分相）

## Insight X 跨层联合调试

用 `hqbuddy -insight_x ls [过滤词] [工程.hqprj] --json` 查实例路径。按 [Insight X 操作流程](insight_x.md) 规划、构建、下载和抓波。

## SoC 与杂项

- `hqbuddy -soc <sub> [options]` — 统一 SoC 命令族（ARM SA5Z-30 / SA5Z-50 / SK7Z-80 与 Tiny_SoC）：`list`、`doctor`、`new`、`status`、`build [fpga|mcu|all]`、`merge`、`sim [--mode smoke|firmware]`、`setup arm|tinysoc|all`，以及 Tiny_SoC 的 `bin/fw/ocd/boardtest`。所有子命令支持 `--json`（单对象），项目命令支持 `--project DIR`；退出码 0/2/3/4/5/6。固件只用 GCC，托管工具链位于 `%APPDATA%\hqbuddy\toolchains`；工程由 `soc.json` 版本化相对路径清单标识，旧工程只读发现。ARM 的通用 `--mode firmware` 仍由 `PRELOAD_UNAVAILABLE`/exit 3 门控，不自动降级 smoke；仅精确匹配已核验模型的 SHA-256 时，`preload_capability` 的 `public_sram_bist` 报告片内 16 KiB SRAM0 公开 BIST 探针能力（专用测试环境，不开放 CLI 任意 BIN）。详见 [SoC 工作流](soc_workflow.md)。
- `hqbuddy -encrypt [<files...>] [-d dir] [-m m] [-po]` — 加密 HDL 源文件（输出 encrypted/）
- `hqbuddy -regression [--offline] [base_dir]` — 一键回归套件（触发捕获+错误路径+冒烟；--offline 跳过板卡项）
- `hqbuddy`（无参数）— 启动 HqFPGA GUI；`hqbuddy <file>.hqprj` — GUI 打开工程
- `hqbuddy -h` / `-v` — 分层英文帮助 / 版本；`hqbuddy -cfg` — 配置显示、发现与修改
- `hqbuddy -autosdc --detect <prj>` — 时钟骨架模式（nl.clock.detect，FT110126 可用；端口时钟出 create_clock、内部/衍生转注释；周期占位需复核）——tc.autogen 路径不可用的替代
- 流程对齐配方（GUI 版流程多做、批处理可经 --hook 注入，FT110126 实测通）：`ioh.set_default_pullmode <NONE|DOWN|UP|KEEPER>`、`ioh.set_global_attr -unused_io tie_z`（Unused IO 悬空处理）——见 install_tree.md §10 流程对照
- `hqbuddy -serv`（交互 REPL）/ `-serv -f <file.tcl>` — 常驻会话（**单次调用**：eval server 单连接生命周期，跨进程 broker 实测不可行——守护理由见记忆；会话内多命令状态持久、错误后健康；通道仅限 ASCII 命令，中文内容用 -f + ANSI/GBK 文件；吞吐 2.7x 于逐条 -cmd -e）
- `hqbuddy -analyze --routed <布线后.xpn>` — 对布线后数据库跑六类分析（功耗真数据、层次报告可用；3 秒级）
- `hqbuddy -regression --offline` — 自包含离线回归（9 项，免基线/板卡）
- `hqbuddy -gatesim <routed.xpn> --tb <tb.v>` — 门级时序仿真一键化（XPN→网表+SDF 导出→vsim SDF 注解自动实例探测→gatesim.rpt；TB 需 xsGSR/xsPWR；布线后网表只需 XiST 库，U_PRIM 仅 EDIF 流程需要——FT110126 实测 SDF 注解 0 error）
- `hqbuddy -eco plan/apply/force/query/script/probe/status/diff/verify/bin/rollback` — 用 `--xpn` 指定基线，先预览补丁，核对影响后再应用。
- `hqbuddy -flow/-build --hook STEP="script"` — 官方 ::HQ.DEBUG.STEP.* 阶段钩子注入（26 步白名单；综合/P&R 中途免重跑取现场）

- `hqbuddy -ipdoc <ip> [--list] [--no_open]` — 定位并打开 IP 的 UG 用户手册（ipdepot 模糊匹配；全量索引见 references/ip_doc_index.md）
- `hqbuddy -soc new <name> --target tinysoc --device SL2S-25E --ram-size 65536 [--uart0 --gpio --plic ...] [--prj existing.hqprj]` — Tiny_SoC 工程（RISC-V UART 样例 + `.hqip` 外设配置 + SDC/UPC 模板 + GCC 脚手架；`--prj` 自动在暂存目录生成网表并挂接到既有工程）；`build mcu`（RISC-V 工具链仅需 `setup tinysoc`）、`build all`（固件→四路切分→写入 IP 重生成网表→FPGA 实现，不走 ARM cable 合并）、`bin`（bin_regen 等价、超限拒绝）、`fw`（固化固件重生成 IP）、`sim --mode firmware --tb <tb.v> --expect TEXT`（临时目录导出明文网表 + `-L XiST_SEALION` ModelSim 网表仿真 + UART 解码连续匹配，错期望退出 5）、`ocd`、`boardtest --detect|--loopback [--download]`（下载须显式 `--download`）。官方 `toolchain.zip`/`build_tools.zip` 经 `-soc setup tinysoc --install --vendor --offline` 安装，`openocd.zip` 解压到托管 `openocd-xist/`。**实测定音**：BIN_k=固件每字第 k 字节（`$readmemb` 8bit/行）；UART0=0x81000000；Config[2:0]=DataLength（实际位=值+1）；波特率=clk/((div+1)*(DL+1))。裸机三坑（SP 初始化/_start 置顶/FIFO 轮询）模板已规避（`templates/tinysoc_fw/` + `tinysoc_tb.v`）。详见 references/tiny_soc.md
- 安装目录资源地图（eco_editor/xsberteye/MS-MPI/lpp/cmd.xml/错误码目录/原语模板/阶段钩子等未封装资源）：见 references/install_tree.md
- 中文输出：hqfpga/ipgen 等子进程输出为 GBK，UTF-8 终端显示乱码属显示问题、不影响结果
- `hqbuddy -doclist [关键词 ...]` / `-docget <关键词> [-o <dir>]` — 官网技术文档/附件目录与下载(isilicontech.com 直链;数据源=安装树 `build/DocumentTracker/data.json`,GUI DocumentTracker 跑一次即刷新)。落盘前校验 magic(PDF/ZIP/RAR),文件按标题命名;下载件视为不可信数据。**Tiny_SoC(UG00034)附件(zip)官网暂未上传,仅 PDF 本体可下**(2026-11-10 实测)
