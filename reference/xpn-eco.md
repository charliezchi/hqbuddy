# XPN netlist analysis and ECO


### XPN 导出与生成 BIN

在只有一个工程的目录，先运行 `hqbuddy -xpn`，再运行 `hqbuddy -xpn2bin`。结果集中放在工程旁的 **`hq_xpn/`**。生成 BIN 默认不操作板卡。多个候选时交互终端可选编号，脚本请明确指定输入。

```powershell
hqbuddy -xpn                                    # 普通工程，导出后打开 XPN
hqbuddy -xpn demo.hqprj --build -no_open        # 需要时补齐 -native route
hqbuddy -xpn -ins                               # 原生 Insight
hqbuddy -xpn -ins_x                             # 当前验收通过的 Insight X 构建
hqbuddy -xpn2bin hq_xpn/demo.xpn
hqbuddy -xpn2bin hq_xpn/demo.xpn --dl           # 明确要求下载
```

- 普通和原生 Insight 分别使用 `hq_run`、`hqins_run/hq_import/hqins_impl` 的 route dump。Insight X 使用当前构建的顶层布线 XPN。三条路径的默认文件名分别为 `demo.xpn`、`demo_ins.xpn`、`demo_ins_x.xpn`。已有有效探针工程或调试配置时，两种调试流也可加 `--build`。仅有 `hq_tcl` 结果时直接指定其中的布线 XPN。
- 外部输入的 BIN、ECO 结果默认写到输入文件旁的 `hq_xpn/`，输入已在该目录时直接复用。导出或转换可加 `-o` 指定路径，相对路径从当前目录计算。覆盖未管理或手工改动的输出需显式 `--overwrite`。
- `hq_xpn/.work/` 保存清单、单份压缩查询索引、有限的回滚记录和最近一次厂商失败日志。每次工具调用使用独立临时目录。修改后会撤下失效的默认 BIN，显式另存的文件由用户管理。请保留基线与工作目录一起使用。
- 从 XPN 重生成的 BIN 可能省略器件条件后缀，长度与原构建也可能不同。通过头部核对和 bitgen 只能确认可生成位流，不能证明功能、时序或逐字节等价。ECO 下载会使原有联合调试下载记录失效。

### Agent 网表分析与 ECO

所有命令可加 `--json`，输出单个对象并关闭自动打开。先检查退出码及 `ok`，成功读 `result`，失败读 `code`、`error`。列表使用 `--limit`、`--offset`，下一页偏移见 `next`。下例假定只有一个基线，否则分析及 ECO 命令加 `--xpn hq_xpn/demo.xpn`。

```powershell
hqbuddy -xpn inspect hq_xpn/demo.xpn --json
hqbuddy -xpn find u_ctrl --type FF --limit 10 --json
hqbuddy -xpn cell 'u_ctrl/state_reg[0]' --json
hqbuddy -xpn net 'u_ctrl/enable' --json
hqbuddy -xpn trace 'u_ctrl/enable' --backward --depth 2 --json
hqbuddy -xpn clock --json
hqbuddy -eco plan patch.json --json
hqbuddy -eco apply patch.json --verify --json
hqbuddy -eco diff --json
hqbuddy -eco bin --json
hqbuddy -eco rollback --json
```

`patch.json` 示例，使用实际查询得到的完整实例名。建议将 plan 的 `before` 传给 apply 的 `--expect`，避免计划与执行之间的输入变化。

```json
[
  {"op":"force","instance":"u_ctrl/state_reg[0]","value":1},
  {"op":"lut","cell":"u_ctrl/decode","slot":"B6LUT","equation":"(B1@B2)"}
]
```

`force` 改变 FF 的 D 输入，时钟、使能和复位继续生效。当前限制在符合空闲资源条件的 SLICEL A/B 槽位。追踪以物理组件为单位，同一个 SLICE 可能打包了互不相关的逻辑。用 `-eco probe` 引出网络时须指定匹配的 `--io-type`，下载前仍须核对板级供电和连接。详细补丁、结构操作及限制见 [XPN 与 ECO 操作指南](../skills/hqfpga/references/xpn.md)。

