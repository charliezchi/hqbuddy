# 管脚位置图（hqbuddy -pinmap）

把 `.upc` 的管脚分配画到**芯片 IO 行**和**封装球图**上，一张自包含 HTML。用于：用户要看某组管脚（如 DDR 总线）“在芯片哪个位置 / 离 DDRCTRL 等硬核多远 / 哪个 bank”，或要核对一份新画的引脚约束时。只需器件和约束，**不需要实现过的设计**。

与 `-floorplan` 的区别：`-floorplan` 是从布局后的 XPN 打开 ChipEditor GUI 看已布局的设计；`-pinmap` 只看约束 + 器件，输出 HTML，agent 可以生成后交给用户或自己截图核对。

## 命令

```bat
hqbuddy -pinmap                                  :: 当前目录唯一 .hqprj 的 UPC，全部 pin.set
hqbuddy -pinmap my.hqprj -match em_ddr_          :: 只画信号名以 em_ddr_ 开头的管脚
hqbuddy -pinmap my.hqprj -match em_ddr_ -bank 8,9,10
hqbuddy -pinmap board.upc -device SA5T-200-D0-7H676CI   :: 裸 .upc：器件由 -device 或当前目录 .hqprj 给出
hqbuddy -pinmap my.hqprj -no_open -o out/pinmap.html    :: agent 用：不开浏览器、指定输出
```

| 选项 | 含义 |
| --- | --- |
| `-match <前缀\|通配符>` | 按信号名筛选（全名或层次路径末段；等于 / 前缀 / glob 任一命中） |
| `-bank <b[,b..]>` | 只画这些 bank（与 `-match` 是“与”） |
| `-device <part>` | 覆盖 / 提供器件 |
| `-o <out.html>` | 输出路径；缺省 `<工程名>_pinmap.html`，直接覆盖 |
| `-no_open` | 不自动开浏览器 |

agent 默认加 `-no_open`。本地 HTML 用浏览器查看需起本地静态服务（内置浏览器不能直接开 `file:`）。终端摘要会列出每个 bank 的 IO tile 数、紧邻的硬核 tile、各组管脚数和补出的 N 端数。

## 读图

- **IO 行全貌**：一条 IO 行按真实列间距等比画出；所画 bank 的 tile 着色，含所选管脚的 tile 用分组颜色描边；**夹在 IO tile 之间的硬核 tile（DDRCTRL 等）是红色块**，块上标名字（为放下名字画得比实际宽）。
- **Bank 明细**：每个 bank 一张。一列 = 一个 IO tile，四行 = site A–D；格内是信号短名（`DQ58`、`DQS7`、`ADDR3`、`CLK`），格下是 site 字母 + 球号。bank 两侧红色粗线是 bank 边界；列间“…”是省略的无引脚 tile。面板会向两侧多看最多 16 列把紧邻的硬核 tile 画进来，但不越过别的 bank——所以两个 bank 之间的 DDRCTRL 会同时出现在两侧的面板里。
- **封装球图**：BGA 顶视，A1 在左上角，同一套配色。
- **N 端**：白色虚线框、名字带 `N` 后缀，表示 UPC 只约束了 P 球、N 球是按 P 球所在 tile 的配对 site（A↔B、C↔D）补出来的。

## 配色规则

按信号基名（去掉 `[n]`）分组，组名去掉公共前缀作短名（`em_ddr_dq` / `em_ddr_dqs` → `DQ` / `DQS`）。名字含关键词的分组用固定色，按 `dqs` → `dq` → `addr` → `ba` → `dm` → `clk` 的顺序匹配：

| 关键词 | 颜色 |
| --- | --- |
| `dqs` | 品红 `#b03a9e` |
| `dq` | 蓝 `#4472c4` |
| `addr` | 绿 `#4e9a5e` |
| `ba` | 浅绿 `#a9d18e` |
| `dm` | 紫 `#8064a8` |
| `clk` | 琥珀 `#e8a33d` |

其余分组按管脚数从调色板取未用色；DDRCTRL 等硬核固定红色 `#c62828`。

**用户明确要求的视觉约定（2026-12-04，DDR 工程）**：只画相关 bank（如 8/9/10），每个 bank 的边界要画出来；每个管脚的位置要**直接写在图上**（纵向排在对应 IO tile 下），不能只靠悬停；硬核用红色才醒目；DQS 的颜色必须和 DQ 明显区分；球图也要带上；VREF 不用画；DQS/CLK 的 N 端要画出来。

## 实现要点（排障时看）

- 数据源三份，都来自 `hqbuddy -udev` 的同一套底层调用：UPC 按 TCL 求值（`pincsv.parse_upc`，板卡变体 `set/if` 取实际值）；`'udev.pkg.report` 给 球 → tile/site/bank/功能标签；`'udev.report` 的 **site 名网格**给每个 tile 的 (行, 列)。
- **IO tile 按名字在 site 网格里查坐标**（`PT97`、`PB196`），不含任何“列号 = tile 号 ± N”的器件公式。`-udev --fmt csv` 的 tile 表会把 tile 编号截掉（`PT110` → `PT`），不能用来按名关联；要全名就用 `_arch.txt` 或 `udev._parse_grids` 的第二张网格。
- IO 行 = 网格里含 IO tile 的行；行内其它非空 tile 都算“硬核 tile”画成红色。实测 SA5T-200-D0-7H676CI：用户 IO 只在第 0 行（`PT*`）和第 91 行（`PB*`），下边依次是 Bank 10（PB195–232）/ `BDDRCTRL0`（PB243）/ Bank 9（PB246–283）/ `BDDRCTRL1`（PB291）/ Bank 8（PB297–336）；上边只有 `TDDRCTRL0`。
- 差分 N 端：P 端的 N 球是同一 IO tile 的配对 site（A↔B、C↔D），该器件 192 个 DIFFM 球全部成立；封装功能标签 `BDQSn_k` ↔ `BDQSNn_k` 作兜底。差分 IO_TYPE 的命名有三种形态：`…D_R`（`SSTL15D_R`）、`…D`（`HSTL12D`、`LVCMOS12D`）、LVDS/TMDS/PPDS/RSDS 系列（`hqbuddy -udev <part> --iotype` 可查全表）。
- 分组陷阱：`em_ddr_dqs` 也以 `em_ddr_dq` 开头。任何“按前缀判断信号类别”的代码都必须**先判 DQS 再判 DQ**，否则 DQS 全被染成 DQ 的颜色（本次就是因此被用户连续指出“DQS 颜色不对”）。本命令按完整基名分组，不存在该问题。
- UPC 求值把 `phycst.*`、`ioh.*`、`bank.*` 三族命令替换成记录器（3.54.0 起 `bank.*` 也纳入；此前含 `bank.dci_cascade` 的 UPC 求值直接失败）。
- 单测：`python -m unittest discover -s tests`（`tests/test_pinmap.py` 用一个两 bank + 一个硬核 tile 的玩具器件覆盖分组、配对、面板范围、BGA 行序和页面内容，不需要 hqfpga）。

## 未核实 / 要如实告诉用户

- 图的坐标是 HqFpga 器件架构坐标，**与封装的实际朝向没有对应过**；“上边/下边”是网格行号的说法。
- site A–D 按字母自上而下排列，不是实际物理排布。
- 硬核 tile 只有名字和位置（架构报告的 `Count DDRCTRL : 3` 之类），各自的功能、哪个真正服务某组 IO，报告里没有说明。
