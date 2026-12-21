# Implementation flows, optimization, OOC and netlists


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

默认值按目标器件解析，包括 meta XML 中引用 `ip_device` 的条件。生成的 `.hqip` 输出到 `ipcore_dir/<IP_NAME>/xsIP_<IP_NAME>.hqip`，可用 `hqbuddy -ipgen` 生成网表。界面开发和验收流程见[新版 IP Creator 指引](../skills/ipcreator/references/ui-development.md)。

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

