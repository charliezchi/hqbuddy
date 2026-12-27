# XPN 和 ECO 操作指南

从 hqbuddy 3.65.0 起使用下列接口。先核对 `hqbuddy -v`。所有操作可加 `--json`，成功只读 `result`，失败看退出码、`code` 和 `error`。避免在运行中的 GUI 工程里同时重建。将含方括号的名称作为一个完整参数，PowerShell 推荐单引号。

## 选择输入

- 普通实现用 `hqbuddy -xpn demo.hqprj --json`。普通 GUI 结果按已有 route dump 导出，已有 native 清单时要通过其输入及产物检查。
- 原生调试加 `-ins`，独立联合调试加 `-ins_x`。需要补齐布线时加 `--build`，原生调试须先选探针，独立调试须先有 config。输入过期请核对相应实现流程，勿混用不同目录的 dump。
- 跟踪返回的 `result.xpn`。无需在项目根目录另存。当前目录和 `hq_xpn/` 只有一个基线时可省略路径。多基线时，分析和 ECO 子命令以 `--xpn` 指向原始 XPN。inspect、status、bin、diff 采用下方位置参数。
- `-xpn2bin` 和 `-xpn bin` 默认只生成。只在用户需要操作板卡时加 `--dl`，核对工程、板卡、电气连接及位流来源。独立调试位流重新生成后不能继承原有 program 记录。

## 查询顺序

```powershell
$x = 'hq_xpn/demo.xpn'
hqbuddy -xpn status $x --json
hqbuddy -xpn inspect $x --json
hqbuddy -xpn find u_ctrl --type FF --limit 20 --xpn $x --json
hqbuddy -xpn cell 'u_ctrl/count_reg[1]' --xpn $x --json
hqbuddy -xpn net 'u_ctrl/ready' --xpn $x --json
hqbuddy -xpn trace 'u_ctrl/ready' --backward --depth 2 --xpn $x --json
hqbuddy -xpn clock clk --ff --xpn $x --json
hqbuddy -xpn diff $x hq_xpn/demo_eco.xpn --json
```

- `find` 按子串搜索，`--type` 可为 FF、LUT、NET、SLICEL、PIO 或具体槽位。按位置精确筛选用 `--site R1C2M`。用 `--offset` 继续读 `next`，每页 1 至 500 项。
- `cell` 接受组件名或唯一原语名。连接为 [引脚, drivers 或 loads, 网络名]。网络按完整名称查，route 列出走线。trace 最多 16 层，5000 条边截断，检查 truncated。它沿整个物理组件追踪，同一 SLICE 的不同逻辑可能无关。clock --ff 列出对应物理组件内的 FF。clock 依靠已知时钟引脚名筛选，不能代替 STA。
- `status.snapshot_matches` 只比较导出快照与来源文件。diff 比较组件和网络块，文本格式差异也可能出现，不能作为逻辑等价证明。
- 优先本地查询。必要时 `hqbuddy -eco query 'cell1' 'cell2' --xpn $x --json` 用一次厂商会话取多项 program_detail（最多 32 项）。eco.init 构建完整路由图，耗时且占用较大内存。

## 配置变更

补丁文件是 JSON 数组。各条操作针对同一个修改前版本，重复写同一字段会失败。以下每行是一个独立示例，使用前请替换为实际目标。

```json
[
  {"op":"force","instance":"u_ctrl/reg[0]","value":1},
  {"op":"lut","cell":"u_ctrl/dec","slot":"B6LUT","equation":"(B1@B2)"},
  {"op":"truth","cell":"u_ctrl/sel","slot":"A6LUT","inputs":["A1","A3"],"value":"0x6"},
  {"op":"io","cell":"led","field":"SLEWRATE","value":"SLOW"}
]
```

- force 仅支持 SLICEL A/B 侧直接取 AX/BX 的 FF，拒绝同组 LUT、旁路或其他 FF 已占用的情况。切换 D 输入后，Q 仍受时钟、CE 和复位影响。快捷预览用 `-eco force 'u_ctrl/reg[0]' 1 --plan`。
- lut 仅改已启用且未共享的 SLICEL LUT，使用原方程已有引脚和 ~、*、+、@。truth 的第一个引脚为地址低位，十六进制最低位对应全零输入。
- io 支持 SLEWRATE、PULLMODE、DRIVE 的有限取值，需单独核对 Bank、电平及外部负载。

```powershell
hqbuddy -eco plan patch.json --xpn $x --json
hqbuddy -eco apply patch.json --expect <plan返回的before> --verify --xpn $x --json
hqbuddy -eco status --xpn $x --json
hqbuddy -eco diff --xpn $x --json
hqbuddy -eco verify --xpn $x --json
hqbuddy -eco bin --xpn $x --json
hqbuddy -eco rollback --xpn $x --json
```

将尖括号占位符替换为实际哈希。也可用带 sha256 和 operations 两个键的对象绑定输入版本。plan 只预览。script 和 probe 加 `--plan` 也可在临时目录执行后预览差异，脚本自身的外部副作用不受回滚保护。apply 加 --verify 会在发布前验证，失败保留原结果。verify 校验连接及临时 bitgen 的设计、器件和封装；bin 才发布位流。默认一步回滚，--all 返回原始基线。保留最近十步，较早版本合并为检查点。

## 结构变更

> FT122026 on routed SL2-12E crashed during `eco.place` after `eco.init`. Avoid that sequence in custom scripts. See [ECO limitations](eco.md#ecoplace).

`hqbuddy -eco script changes.tcl --xpn $x --verify --json` 执行可信 Tcl，外层管理 xpn.read、eco.init、xpn.write、eco.end。文件内自行写修改命令和必要的 eco.place、eco.route。工作目录独立，引用其他文件请用绝对路径。此入口有完整 Tcl 权限，勿执行不可信脚本。无组件或网络变化时不发布。引出信号用 `-eco probe 网络名 目标引脚 --io-type LVCMOS33 [--inv]`，工具会查封装和占用，核对 Bank 现有电压、修正新增 PIO 默认属性并强制 bitgen。支持 LVCMOS18、LVCMOS25、LVCMOS33。网表无法判断板上实际电压和外部接线，必须逐板核对后才能下载。

基线不写回，修改集中在同一目录下的 *_eco.xpn。校验失败或外部改动时先排查，勿直接删清单。运行记录、压缩索引、回滚数据及失败日志位于 hq_xpn/.work。

The BIN result may include IO warnings for ODT, VREF, IO_TYPE and SLEWRATE. Checks use the locally cached IO catalog for the matching tool and device. Missing entries need review. This advisory check does not verify the final payload or individual pin legality.

SA5T-200 field evidence on FT122026 found ODT RTT20, RTT30, RTT40, RTT60 and RTT75 payloads identical to OFF. RTT25 and RTT50 were distinct in that sweep. VREF I45, I475, I485, I50 and I55 shared one payload group. Treat these as observations for that setup. They do not establish electrical behavior or a universal supported enum. Review the warnings even if the local catalog lists the requested value.
