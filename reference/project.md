# Project management and device data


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

