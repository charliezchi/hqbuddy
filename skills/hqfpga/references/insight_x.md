# Insight X 跨层联合调试

先用 `hqbuddy -v` 确认版本至少为 3.63.0。若 PATH 仍指向旧版，使用新版可执行文件的完整路径。

Prefer the native `-insight` (VLA) flow for observation: it keeps the HqInsight project so work continues in the GUI. Choose `-insight_x` (VIO) only when the task needs to take over submodule inputs online, or to watch a few flags and control signals. A VIO core accepts at most 256 input bits, so wide data buses belong to VLA.从可展开的 RTL 工程开始，避免工程中已有调试核占用 JTAGF。工作目录为工程旁的 `hqins_x/`，不修改源 RTL。

## 先查信号再构建

Since 4.4.13 the default joint flow combines setup and hold reports from the same route into `final_ta.rpt`. For a cached build with missing hold results, use `hqbuddy -insight_x build --rebuild` and check both timing fields before programming.

在唯一工程所在目录运行，或在命令末尾附加工程路径。以下路径和周期仅作示例，按 ls 的完整实例路径及实际时钟约束替换。只选同一采样域、具名连接的信号。接管仅限已确认可控制的完整子模块输入，避免复位、时钟和外部总线。

```powershell
hqbuddy -insight_x ls --json
hqbuddy -insight_x plan --clock top/clk --period-ns 10 --watch 'state=top/u_a/state[3:0]' --drive en=top/u_b/en --json
hqbuddy -insight_x build --json
hqbuddy -insight_x status --json
hqbuddy -insight_x program --json
hqbuddy -insight_x read --json
```

也可用 `plan --config debug.json`。检查计划中的路径、位宽和 `budget.remaining`，再执行构建。VIO 输入位宽预算为 `watch + 2 × drive + enable 数 + 16 ≤ 256`（没有 drive 时另加 1 位 padding），每个 drive 信号本身占两次宽度再加 1 位使能，超限时在 plan 阶段报错。信号变动后重新规划、构建和下载。核对时序，切换板卡或外部下载后重新 program。检查每步退出码和 JSON 的 ok，失败查看 code、error 和 log。不要并发操作同一工程。

## 临时接管与恢复

```powershell
hqbuddy -insight_x capture --force --json
hqbuddy -insight_x capture --set en=0 --when 'en EQ 0' --timeout 5 --json
hqbuddy -insight_x read --json
```

Since 4.4.17 every read result carries `result.samples` (one entry per repeat, each with values, active, vector, elapsed_ms, read_ms, retries); with `--repeat 1` the top-level `values`, `active` and `vector` fields remain. A read shifts the VIO chain over JTAG, so changing signals are not one coherent cycle snapshot. Treat read as a quasi-static view; use `capture` or the `-insight` VLA flow for changing or wide buses. 从 result.values 读实际状态，从 result.active 查持续接管。临时赋值在布防前生效，成功或触发超时后恢复原向量。超时返回 trigger_timeout。看 VCD、unknown_samples 和 marker，溢出尾窗的合成标记不能证明真实触发时刻。

持续接管用 `write en=0`，部分写保留其他输出。用 `release en` 释放一路或 `release` 全部释放。进程中止或断线可能阻止恢复，重连后先 read，必要时 release 或重新下载。释放只恢复连接，无法撤销已经发生的状态变化。

## Run identity and sampling (4.4)

- Insight X always builds in an isolated output directory. Since 4.4.11, the source project OUT_DIR is excluded from its fingerprint. Older builds may need one rebuild. Plain Insight still tracks OUT_DIR.
- Read status before scheduling a board operation. The build field follows programmed.json when available. current_build tracks the latest accepted implementation. fresh describes source reproducibility only. A matching download record is local evidence, not proof of the current device. Every read checks the 16-bit ID. Preserve the original run directory.
- Use program --id run_NAME to select a verified run without moving current.json. Add --allow-stale only after reviewing source drift. The original BIN and joint IP must still verify. Old runs need a retained current or programmed index. New builds also store accepted.json.
- For a known IO-only derivative use program --id run_NAME --bin file.bin --confirm-layout. This downloads the file and resets overrides. The operator must establish unchanged instrumentation. Matching headers and a 16-bit tag cannot establish full equivalence. Never use this to adopt an unknown board image.
- Use read --repeat 50 --interval-ms 200 --json for a bounded poll. The session holds the JTAG lock and replays one generated read SVF. Each sample launches cable separately. The delay follows completion. Inspect result.samples, elapsed_ms and result.retries. Read playback retries twice on nonzero exit and at most once on timeout. Inspect prepare_ms separately from per-sample read_ms, elapsed_ms and retries. The requested interval is a delay after each read.
- Trigger conditions in `--when` and `trig` join terms with `and` or `or`; since 4.4.17 `&&` and `||` are accepted as the same joiners, and mixing them is still an error.
- Use plan budget.remaining before synthesis. A drive consumes its width twice plus an enable. Only drive full child input ports. Wrap internal overrides in a helper module. For counter deltas check saturation and wrap bounds and compare endpoint VIO snapshots.

## Write recovery (4.4.1)

A write reuses a per-run read SVF and a validated joint write template. The first write can take longer because the tool generates calibration vectors without playing them. Unknown formats fall back to vendor generation. A changed run, contract, die, width or tool identity invalidates the cache.

On a failed write playback the tool checks the tag, drive vector and forced inputs. If the target is already active, recovered is true and there is no replay. Only a nonzero exit with the original vector intact permits up to two retries. A timeout never replays a write. Inspect retries (including reads) and write_retries. If readback fails, stop and inspect state before taking further action. This does not change program, release or capture restoration.

## Concurrent commands (4.4.2)

An active owner causes an immediate error. Read holder pid, command, started (local ISO time with offset) and held (seconds) from the error string or log. Legacy records may identify only the operation. An incomplete record is retried for up to three seconds. Never remove an active lock. A batch holds the project and JTAG locks through preparation, every sample, retries and all delays. Wait until the batch ends. External cable.exe and vendor GUIs bypass these locks. Do not mix them with a live session on the same board.

## Recovery diagnostics (4.4.7)

After a trigger timeout with successful restoration, expect `trigger_timeout`. Use `capture --force` only when an immediate snapshot is appropriate. A restoration failure takes precedence over a timeout.

A failed VIO restore after capture returns `operation_failed` with the original failure or the raw VCD path. Treat the drive state as unconfirmed even if a waveform exists. Inspect the log and drive state before retrying. A failed write confirmed by readback without replay reports `recovered=true` and `write_retries=0` in that case. A later recovery does not reset prior replay counts. Total `retries` also includes read retries.

## Staged publication recovery (4.4.5)

Check the reported failure directory for `failure.txt`. Repeated IDs get separate directories. A remaining `.publish_pending` can mean an active publisher or interrupted recovery. Stop retries and check the owner first. Preserve the destination, `.build_prev` and `.publish_pending/previous` while verifying manifests and bitstream hashes. Never overwrite an occupied destination. After verified recovery, move the guard aside before retrying. The output must be on the work volume and cannot contain the work directory.

## Capture time and sample count (4.4.4)

Use `summary.samples` for hardware depth and `offset` as a zero-based index. The alias export omits a bare end timestamp beyond that depth. The vendor raw file and generic VCD readers retain it. Limit older exports to the recorded sample count.

The default joint core requests a full buffer. Even a condition that is already true can report overflow. The pointer is not a trigger index or elapsed cycle count. For a non-overflow capture, the dump reads the pointer count (at least one word), but the vendor writer can pad the trace to the configured depth with unknown values. Check `unknown_samples`, `at_offset` and the actual probe values before interpreting a trigger. A null `last` can be padding.

Ticks in `-vcd` and `iter_vcd_samples` are file-local integers. Multiply by `raw_tick_fs` for raw or `vcd_tick_fs` for signals.vcd to compare in femtoseconds. Missing scales are null. New `signals.vcd` exports keep the raw integer sample-index ticks, use a standard `$timescale`, and record the real sample period in the `hqbuddy raw_tick_fs=...` comment and `summary.json`; `vcd_tick_fs` equals `raw_tick_fs`. `-wave` normalizes older exports with a `1 fs` timescale and scaled timestamps back to consecutive sample indices, recovering the period from `raw_tick_fs` or the header. With older summaries read each file's timescale. For a fractional scale such as 5.9999988ns, use `raw_tick_fs` rather than nominal `period_ns`; using the nominal period or rounding the period first causes drift.

Vendor gtkwave_0.tcl marker and zoom settings can be offset. Check `trigger_event`, `offset` and `marker` together. A forced or overflow marker does not establish a hardware trigger.

## Derivative headers and write templates (4.4.3)

Standalone XPN bitgen can omit the trailing letters after the package pin count. A base device ending in 7H676CI accepts 7H676 or the exact full name. A different explicit suffix, speed grade or package remains a mismatch. Confirm the probe layout independently before downloading.

The first write after upgrading revalidates older write templates, including cached empty templates. In a joint frame the patcher mirrors TDI into a matching TDO only under an all-zero mask. It still compares generated reference frames byte for byte. When measuring latency, distinguish cold validation from warm reuse and CLI startup. Check for a nonempty write template and verify that warm writes skip vendor generation.
