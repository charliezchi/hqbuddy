# HqInsight, Insight X and HQWave


### Insight X 独立跨层调试（3.63.0）

`-insight_x` 在工程旁的 `hqins_x/` 独立展开 RTL，按实例路径引线，自动生成一个共用 JTAGF 的 VLA + VIO 核。源 RTL、原始工程、`hq_run/`、GUI 的 `hqins_run/` 保持原样。需要在原生 GUI 中继续调试时用下节的 `-insight`。两条路线共用物理板卡，切换位流后要重新下载。

**最短流程**　在含唯一工程的目录中执行，也可以在每条命令末尾附加工程路径。以下命令使用 [DDR 示例配置](../templates/insight_x/ddrc_axi_demo.json)，先复制到工程目录。示例针对 IST115 的 ddrc_axi_demo，时钟 clk_in 为 25 MHz。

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


## Insight X runtime selection (4.4)

Runtime commands use the last programmed manifest even after a new build or a source change. Inspect status --json to compare build and current_build. For explicit downloads use program --id run_NAME, optionally with --allow-stale for reviewed source drift. IO-only derivatives require --bin FILE --confirm-layout and --id. Confirm the layout independently before downloading. Read polling uses read --repeat N --interval-ms MS and holds the JTAG lock for all N samples. The delay starts after each read.

The first write validates a local SVF template against generated reference vectors. Later writes reuse it if the run and tool match. For a failed cable exit, inspect recovered and write_retries. The CLI checks the actual drive state before any retry. It never replays a timed-out write. Batch read timing includes prepare_ms for generation and per-sample read_ms for playback, decoding and recovery. Each sample still launches a separate cable process.

On contention, inspect the error for holder pid, command, started and held. Active owners fail fast. Only unreadable metadata gets a three-second grace period. External cable.exe and vendor GUI actions bypass both locks. Keep them off the board throughout a polling batch, including inter-sample delays.
