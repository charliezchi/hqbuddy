<!-- 来源：hqbuddy/simlib.py 实现 + XiST 仿真约定 -->

## 门级网表仿真要点（R34c 实测）

- XiST 原语库用 `hqbuddy -simlib` 严格编译（3.74.0 起在干净临时目录/本地 modelsim.ini 中编译，全部成功后原子替换并写 `XiST_simlib.json` 记录；任一文件失败都非零退出且保留旧库；按家族映射 `XiST_SEAL/XiST_SEALION/XiST_SHARK = $MODEL_TECH/../XiST_*`）。
- 第三方网表（如 HqFpga `nl.write` 产出的 XIST 原语 Verilog）直接
  `vlib work; vlog a.v` 即可编译（原语解析自 XiST 库）。
- **`vsim -c` 默认优化会把 VCD dump 清空（只留 header）**——必须加
  `-voptargs=+acc` 保留内部信号可见性。
- 解析 VCD 的两个坑：①ModelSim 对等值网**复用同一 id**，按单 id 取值会读成
  错位序列；②整型变量按二进制串转储（`b10`=十进制 2）。
- 门级 TB 需强制例化 `xsGSR(.GSR(1'b1))` 与 `xsPWR(.PUR(1'b1))`（见上方模板），
  否则寄存器不初始化。


# ModelSim/QuestaSim 仿真指南

用 ModelSim（或 QuestaSim）仿真包含 XiST 器件原语的设计（如 IP 网表、布线后网表）的标准流程。

## 1. 环境检查

1. **vsim 可用性**：`vsim` 必须在 PATH 中。检查方法：
   ```bat
   vsim -version
   ```
   找不到时，在常见安装位置找 `vsim.exe`（如 `C:\questasim*\win64\`、`C:\intelFPGA*\questa*\win64\`），把其所在目录加入 PATH 或用全路径调用。
2. **XiST 仿真库**：必须先编译一次（每个 ModelSim 安装只需一次）：
   ```bat
   hqbuddy -simlib
   ```
   它会把 `<HqFpga根目录>/build/common/sim/verilog/XIST` 下的原语库（.v/.vp）按家族编译为 ModelSim 安装目录下的 `XiST_SEAL` / `XiST_SEALION` / `XiST_SHARK` 三个库，写入 `modelsim.ini` 映射 `XiST_<家族> = $MODEL_TECH/../XiST_<家族>`（移除旧单库 `XiST` 映射），并在每个库内写入 `XiST_simlib.json`（ModelSim 版本、官方模型 SHA-256、编译时间、警告/日志）。
   验证：三个库目录存在 `XiST_simlib.json`、`modelsim.ini` 映射正确；`hqbuddy -soc doctor --project <DIR> --for smoke` 会核对模型/库新鲜度，过期时返回 `SIMLIB_MISSING` 提示重跑。

## 2. 测试平台（TB）的强制要求

**凡是用到 XiST 原语的仿真，TB 中必须实例化全局置位/复位与上电原语**，否则原语不工作、仿真结果错误：

```verilog
xsGSR xsGSR_INST (.GSR(1'b1));
xsPWR xsPWR_INST (.PUR(1'b1));
```

- `xsGSR`：全局置位/复位（Global Set/Reset），`.GSR(1'b1)` 表示释放（高电平=正常工作）
- `xsPWR`：上电序列（Power-Up Reset），`.PUR(1'b1)` 表示上电完成
- 这两个实例放在 TB 顶层即可，无需连接其他信号
- 原语定义在 XiST 家族仿真库中，编译时通过 `-L XiST_<家族>` 链接（3.45.0 起分库 XiST_SEAL/XiST_SEALION/XiST_SHARK，按器件家族取用，SL2S-25E→SEALION；见 hqbuddy.md 的 -simlib 说明）

## 2.1 原语行为模型源码（排障时直接读）

仿真库的源就是**可读的行为模型**，对原语行为有疑问（复位极性、延时、握手时序）不要猜，直接读：

```
<HqFpga根目录>/build/common/sim/verilog/XIST/
├── seal/      # SEAL 器件原语（xsPLL.v、xsDFF*.v 等）
├── sealion/   # SEALION 器件原语（xsSL25PLL.v 等）
└── shark/     # SHARK 器件原语
```

**PLL 的锁定/起振时序**（实测+源码确认）：ipgen 生成的 PLL wrapper（`xsIP_*.v` 中 wrapper 逻辑是明文可读的）内含约 **11µs 上电复位计数器**（`RST_CNT_WIDTH = $clog2(11*CLKI_FREQ)+1`），复位释放后原语模型再经时钟测量、200ns 锁定延时和 2 级同步才输出 LOCK。因此：

- CLKOP/CLKOS 在 ~11µs 后才起振，LOCK 略晚于输出时钟起振
- 用 PLL 输出时钟驱动的逻辑，TB 必须等 LOCK 拉高**且**输出时钟已稳定运行后再激励；最稳妥是 `run -all` + TB 内 `$finish`
- 仿真早期（<11µs）看到 PLL 输出不动是正常现象，不是模型坏了

## 3. 标准仿真流程（.do 脚本）

推荐写成 `.do` 文件用命令行跑，可重复、可自动化：

```tcl
# sim.do —— 标准仿真脚本（放在仿真工作目录，路径以该目录为基准写相对/绝对路径）
vlib work
vmap work work

# 编译设计：RTL、IP 网表、TB（按依赖顺序；路径为示例占位，按实际工程修改）
vlog ../rtl/top.v
vlog ../ipcore_dir/PLL_FREQ/xsIP_PLL_FREQ.v
vlog tb_top.sv

# 加载仿真：-L XiST_<家族> 链接对应家族原语库（如 SA5Z/Tiny SL2S→XiST_SEALION）
vsim -L XiST_SEAL -t 1ps work.tb_top

# 波形（可选）
add wave -r /*
# 运行
run -all
# 命令行模式下退出（交互模式删掉这行）
quit -f
```

命令行执行：

```bat
vsim -c -do sim.do
```

- `-c`：命令行（无 GUI）模式；调试波形时去掉 `-c` 并删除 `quit -f`
- `-t 1ps`：仿真时间精度，门级/原语仿真建议 1ps
- 库链接：用了 XiST 原语就必须按器件族 `-L XiST_<家族>`（SA5Z→XiST_SEAL、SL2S→XiST_SEALION、SK7Z→XiST_SHARK）；纯 RTL 行为仿真（不含原语）可省略。STAR 加密模型仿真使用 `hqbuddy -soc sim` 自动绑定 `XiST_SHARK`，禁止把模型放到工程 work 库。
- 加密的 IP 网表（`` `pragma protect ``）可直接 `vlog` 编译，仿真器内部解密
- **TB 文件后缀**：用 SystemVerilog 语法（`fork/join_any`、`logic`、`always_ff` 等）的 TB 必须命名为 `.sv`；命名为 `.v` 的 TB 只能用 Verilog-2001 语法，否则编译报 `Undefined variable` 之类错误

## 4. 常见问题

| 问题 | 原因与解决 |
|---|---|
| 找不到 xsGSR/xsPLL 等模块 | 没编译仿真库 → 跑 `hqbuddy -simlib`；或没加 `-L XiST_<家族>`（SL2S→XiST_SEALION） |
| 输出恒为 X / 原语不动作 | TB 缺少 xsGSR/xsPWR 实例 |
| `vmap` 报错 / 找不到库 | `modelsim.ini` 缺 `XiST_<家族> = ...` 映射或库记录过期/来源不符 → 重跑 `hqbuddy -simlib` |
| `hqbuddy -soc sim` 报 `LICENSE_UNAVAILABLE` / `SIMLIB_MISSING` | 检查 ModelSim 授权；或重跑 `-simlib` 并核对官方加密模型摘要 |
| 加密 STAR 模型 smoke 的 `+notimingchecks` | 仅用于功能仿真并明确 `timing_checked=false`；普通门级时序仿真不要加 |
| vsim 不是内部命令 | vsim 不在 PATH → 定位 vsim.exe 并加 PATH 或用全路径 |
| 时序仿真需要 SDF | 流程网表配套的 `.sdf` 用 `-sdf` 选项加载（本参考未覆盖细节） |

## 门级时序仿真：SDF 导出（FT110126 实测配方）

布线后导出带位置的门级网表 + SDF（同一会话内完成，NL/TA 数据可用）：

```tcl
design.route
nl.write aft_route.v -loc -sdf   ;# 同时产出 aft_route.v + aft_route.sdf（与 -phy/-lib 互斥）
```
- hqbuddy 侧探针实证（2026-11-06，cdc_top 迷你设计）：两文件均正常产出（"SDF written successfully"）。
- 后续 vsim 注解（vlog 门级网表 + XiST 仿真库 + vsim -sdfmin/max）为 M-L 级实现，hqbuddy 尚未封装成命令；需要时以本节配方 + modelsim.md 其余章节（GSR/PWR 例化、-voptargs=+acc）组合手工执行。
