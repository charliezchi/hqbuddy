<!-- 蒸馏自《HqFpga 软件综合指令使用说明》（UG1103 V2.04，2025.05.10，XiST 官方 PDF） -->

# 综合指令（Synthesis Directive）参考

在 RTL 中引导/约束 HqFPGA 综合行为。两种等价写法（以 syn_ramstyle 为例）：

- **元注释（pragma）**：`reg [7:0] mem [127:0]; /* synthesis syn_ramstyle = "block_ram" */` 或行注释 `// synthesis ...`
- **属性（attribute）**：`(* syn_ramstyle = "block_ram" *) reg [7:0] mem [127:0];`

注意：

- 元注释中关键字拼错不会报错，只是静默失效；生效时日志有确认信息（`Info: <file>(<line>), Found '<指令>' directive.`）。
- 一个对象施加多条指令：用**空格**分隔（不能用分号/逗号）写在同一注释内，或分成多个注释：`/* synthesis A="TRUE" syn_ramstyle="block_ram" */`。
- 未被 HQ 识别的指令视为给第三方工具的约束，会被**透传到网表**（受 `rtl.set -3rd_party_directive on|off` 控制）。

## 指令总表

| 指令 | 作用对象 | 取值 | 作用 |
|---|---|---|---|
| `syn_ramstyle` / `ram_style` | RAM declaration | `block` / `block_ram`, `distributed` / `distributed_ram`, `registers` | FT122026 ignored `syn_ramstyle = "no_rw_check"` (SFE-W-119). Do not rely on it for collision behavior. |
| `hq_romstyle` / `syn_romstyle` | **ROM 所在 module** | `block`、`distributed`、`logic` | 指定 ROM 用 Block ROM / 分布式 ROM / LUT+FF 逻辑 ROM |
| `syn_dspstyle` | module 或 net | `block`、`logic` | 乘法器/加减法用 DSP 硬核或分散逻辑 |
| `syn_srlstyle` / `srl_style` | 信号或 module | `registers`、`srl`（仅 Seal 器件）、`ram` | 移位寄存器用寄存器链 / SRL16/SRL32 原语 / RAM-based |
| `HQ_SRL_INFER` | reg/信号 | `"OFF"` | 关闭移位寄存器推断（保持寄存器链） |
| `HQ_KEEP` | wire/net、reg | `"true"`、`1`、`"1"` | 保留 net、防单元合并、防时序元件吸入宏单元 |
| `HQ_LOC` | wire/net、reg | 物理站点名（如 `"EBR_R16C9"`） | 物理位置约束，等效 UPC 中 `phycst.loc` |
| `HQ_IOREG` | 边界寄存器 reg | `"TRUE"` / `"FALSE"` | 允许/禁止用 IO 块寄存器（IOREG）实现 |
| `HQ_MAX_FANOUT` | reg/信号 | 整数 [2, INT_MAX] | 逻辑复制/插 buffer 降扇出 |
| `HQ_DATA_SKEW` | net | 单精度浮点 | 限制连线最大延迟（单扇出）或延迟差 skew（多扇出） |
| `HQ_IGNORE_PDPRAM_RWCONFLICT` | PDP-RAM 信号 | `"TRUE"` | 伪双口 RAM write-mode 强制 NORMAL（默认 READBEFOREWRITE 避冲突） |

## 各指令要点

### syn_ramstyle

- FT122026 on SL2-12E mapped a synchronous 256x8 RAM to one xsBRAM8KS with `-ramb_min_size 1024` at each `-ramb_min_addr` setting (7, 8, 9, 12). Both direct RTL and design wrapper flows retained the settings. With size 4096 and address threshold 8, both used 32 xsRAM16X4S and no BRAM. Check actual resources for each design.
- **坑**：`block_ram` 但 RAM 规模 <128 位时仍用 DRAM 实现，需配合 `rtl.set -ramb_min_size 512`（或更小值）强制 BRAM。

### syn_romstyle / hq_romstyle

- **必须设置在 ROM 所在的 module 上**（不是信号上）；一个 module 内多个 ROM 全部受影响，要对单个 ROM 生效需单独包 module。
- `logic` 值日志确认：`NOT infer ROM`。

### syn_dspstyle

- module 级：影响该 module 内所有乘法器、加减法；net 级：仅影响以该 net 为输出的乘法器/加减法。前提是器件结构支持。

### syn_srlstyle 与 HQ_SRL_INFER

- 三级优先级：**信号级 > 模块级 > 全局**（全局命令：`rtl.set -srl_style <registers|srl|ram|auto>`）。
- HQ 缺省把 ≥3 级（文档他处亦提 >2 级）级联寄存器推断为 SRL16/SRL32（全局下限见 `rtl.set -infer_srl_length_lb <n>`）。
- `HQ_SRL_INFER="OFF"` 加在寄存器链 DFF 的 Q-net 信号声明上；对 generate/for-loop/拼接式描述，加在数组/移位信号上即可。

### HQ_KEEP

- 只用 `HQ_KEEP`（不要写 `keep`/`syn_keep`）；取值 `"true"`、`1`、`"1"` 均生效。
- 只保留"会被优化移除"的 net；完全悬空的照常删除。
- **不要滥用**：仅当某 net 确实被优化掉且导致问题时才加。HqInsight 调试场景同样不要预防性加 keep——已入选的探针信号由插桩流程自行保护；真遇到被选信号被综合吸收（tap 到常量）再按需添加。
- **与 HQ_MAX_FANOUT 同用时后者失效**。

### HQ_LOC

- 语法 `(* HQ_LOC = "<物理站点名>" *)`，等效 UPC 中 `phycst.loc`，可代替 upc 文件做位置约束。站点名因资源而异：BRAM 如 `EBR_R16C9`（行×列）、时钟同步单元如 `BECLKSYNC1_1`（官方 DDR IP 在用）。
- 多扇出 skew 最小化需配合位置约束（见 HQ_DATA_SKEW），可用 HQ_LOC 实现。

### HQ_IOREG

- 缺省把连到顶层端口的边界寄存器放入 IO 块（IREG/OREG）；生效日志形如 `Info: Push <reg> to IREG/OREG.`，被 `FALSE` 禁止的不打印。

### HQ_MAX_FANOUT

- 取整数 ≥2；实现为逻辑复制或插 buffer。
- 与 HQ_KEEP 同时存在时无效（HQ_KEEP 优先）。

### HQ_DATA_SKEW

- 单扇出 net 限制源→目标**最大延迟**；多扇出 net 限制**最大-最小延迟差（skew）**。值越苛刻越难满足。
- 只对内部数据连线有效；对以下无效：IO/IOREG 边界连线、专用布线（进位链、DSP 级联）、时钟线、全局控制线、常量线。
- **布线总是最高优先级走最短路径**：设定值只影响报告结论，不改变布线；可用来固化布线、减少扰动（TDC 固定延时场景）。布线末段打印每条指令连线的 delay（单扇出）/ skew+各目标 delay（多扇出）。
- 多扇出 skew 最小化需**配合位置约束**（各目标等距且靠近源点，可用 HQ_LOC）；建议**与 HQ_KEEP 联用**防连线被优化/改名。

### HQ_IGNORE_PDPRAM_RWCONFLICT

- 作用于读写同钟的伪双口 RAM；默认 write-mode=READBEFOREWRITE 避冲突，设 `"TRUE"` 强制 NORMAL（全局等价 `rtl.set -ignore_pdpram_rwconflict`，该选项为无值开关）。

## Synplify 兼容指令（非 UG1103 指令，第三方生态兼容名）

> FT122026 (SL2-12E-8F256) ignored `syn_keep` by default with SFE-W-126. Set `rtl.set -enable_third_party_keep on` before synthesis, then inspect the synthesized netlist for the intended net. Absence of the warning alone does not prove preservation.

Compatibility depends on the directive and synthesis flow. The observations below apply to FT122026 on SL2-12E-8F256.

| 指令 | 作用对象 | 作用 | 实证 |
|---|---|---|---|
| `syn_keep` | wire/net | 同 HQ_KEEP 的 net 保留 | 官方 GDDR7 IP：`/* synthesis syn_keep = 1 */` |
| `syn_preserve` | reg | Intended to prevent merging | With the synthesis comment before the declaration and third-party keep enabled, the unused duplicate register was removed just as in the baseline (one DFF). Both observable register pairs already retained two DFFs without the directive, so merge prevention remains unverified. |
| `syn_noprune` | module or instance | Intended to retain unused logic | A comment before the child module declaration did not retain a child with an unconnected output. The child was absent after synthesis and mapping with third-party keep on or off and in the baseline. Verify instance annotations separately. See [external synthesis](thirdparty_synthesis.md). |
| `syn_black_box` | module 声明 | 黑盒模块（只声明端口、无实现） | 原语/IP 包装壳写法见 [primitives.md](primitives.md) |

## 语言级 pragma（用户手册 11.24，非本表指令）

与 HQ 指令写法不同，支持 `// synopsys <名>`、`/* synopsys <名> */`、属性式 `(* synthesis, <名> *)`（注意属性式带逗号）：

- `translate_on` / `translate_off`：恢复/暂停综合语义解释（用于综合忽略仿真专用代码）
- `parallel_case`：case 生成多路选择器而非优先级编码器
- `full_case`：防止 case 无 default 分支时产生非预期锁存器

## 配套 rtl.set 全局开关速查

| 命令 | 对应指令/作用 |
|---|---|
| `rtl.set -ramb_min_size <n>` | 小 RAM 强制 BRAM（配合 syn_ramstyle=block_ram） |
| `rtl.set -srl_style <registers\|srl\|ram\|auto>` | 全局 SRL 风格（优先级最低） |
| `rtl.set -infer_srl_length_lb <n>` | 全局 SRL 推断级联长度下限 |
| `rtl.set -enable_third_party_keep off` | 只认 HQ_KEEP（关闭 syn_keep 等兼容名） |
| `rtl.set -3rd_party_directive on\|off` | 未识别指令是否按第三方约束透传网表 |
| `rtl.set -ignore_pdpram_rwconflict` | 全局 PDP-RAM NORMAL write-mode（无值开关） |
