# Build, offline distribution and HqFpga selection


## 构建

从源码仓库一行命令完成编译并注册到 PATH：会先清理构建产物，再用 PyInstaller 打包，成功后自动将 `hqbuddy.exe` 复制到 `%APPDATA%\hqbuddy\` 并添加到用户 PATH：

```bat
python build.py
```

Before cleanup, the builder checks the installed executable in the user PATH
registration directory with `-v`. An equal, newer or unreadable installed version
stops the build with exit code 1. Use `python build.py --force` to reinstall or
downgrade explicitly.

On Windows, a busy executable is staged as `hqbuddy.pending.exe` beside the target.
The build reports `[PENDING]` and a detached worker retries every two seconds for
up to 24 hours. The project and user copies update independently. The newest
staged build wins. Check `hqbuddy-update.log` in the affected directory and use
`hqbuddy -v` to verify the active version. Rebuild after a timeout or reboot.
The installed CLI announces each version once on stderr. Help, JSON and version
queries skip the notice without consuming it.

构建过程会自动安装 `hqfpga` 与 `ipcreator` 两个 AI skill，默认目标为 Kimi Code (`~/.kimi-code/skills/`)、Claude Code (`~/.claude/skills/`)、OpenCode (`~/.config/opencode/skills/`)、ZCode (`~/.zcode/skills/`) 和 Codex (`~/.agents/skills/`)。也可单独运行 `python install_skill.py --opencode` 等参数只安装到指定目标。

> 构建/安装完成后首次运行 `hqbuddy -root`：有界发现会检查 PATH、固定磁盘根与常见父目录；也可用 `hqbuddy -cfg scan` / `hqbuddy -cfg add <dir>` 配置，无需先手改 JSON。

## 导出离线分发源码包

给无法访问 GitHub 的用户分发版本时，用一键导出脚本打源码包：

```bat
python export.py                 # 打包到仓库根目录
python export.py -o <dir>        # 指定输出目录
```

产出 `hqbuddy_v<版本>_src.zip`，解压为 `hqbuddy_v<版本>/` 目录，内含 `build.py`、`hqbuddy/` 源码包、`templates/` 工程模板、`reference/` 公开参考、`skills/`、`install_skill.py`、`README.md` 与 `LICENSE`。**包内不含 exe**——收件人在解压目录运行 `python build.py` 自行构建（需 Python 3.10+，PyInstaller 自动安装，构建后自动注册 PATH 并可选安装 AI skill），之后的首次使用配置与在线用户一致。

## 首次使用与配置发现

配置保存在 `%APPDATA%\hqbuddy\config.json`，但首次使用**不要求先手改 JSON**。运行只读检查：

```bat
hqbuddy -cfg scan
hqbuddy -root
```

- `-root` 成功时 stdout 只有一行实际安装根路径；失败返回非零，stderr 给出英文原因与 `Next:` 修复命令。
- 有界自动发现顺序：固定选择（`selected_path` 精确路径，其次旧 `selected_build`）→ 显式 `scan_path` 列表（每个根只扫描一层 `hqv*_xist_*_win64`）→ 系统线索（PATH 中的安装根或其 build/win_x64/bin 目录、全部本机固定磁盘根、少量常见一级父目录）。同一优先级内选最新有效版本。扫描列表按来源优先级列出并去重。不递归全盘、不访问默认网络盘、不执行候选工具；当前目录中的同名程序不会被当作可信安装。
- 固定项失效（路径不存在或缺 `hqfpga.exe`，或同名 build 多路径）不会静默换版本，返回非零并提示用 `-cfg` 命令修复。

常用配置命令（`show/scan/add/remove/use/auto` 支持 `--json`，输出单个 JSON 对象）：

```bat
hqbuddy -cfg                        :: 等同 show：显示配置路径、选择规则、候选和下一步（不打开编辑器）
hqbuddy -cfg scan                   :: 只读列出候选与各组件可用性
hqbuddy -cfg add "D:\FPGA Tools"   :: 登记父目录；传具体合法安装目录时自动登记其父目录
hqbuddy -cfg remove "D:\FPGA Tools":: 仅移除登记，不删除磁盘文件，不改变固定选择
hqbuddy -cfg use "D:\FPGA Tools\hqv3_xist_3.1.1_FT122026_win64"  :: 固定精确路径
hqbuddy -cfg use FT122026           :: 按唯一 build-id 固定到具体路径；多路径时返回歧义
hqbuddy -cfg auto                   :: 解除固定选择，保留 scan_path 与其他配置键
hqbuddy -cfg edit                   :: 显式打开编辑器（唯一启动编辑器的入口；缺失时创建默认文件）
```

退出码：`0` 成功；`2` 参数错误或歧义；`3` 缺安装或固定版本失效；`4` 配置读取/校验/写入失败。配置写操作在锁内重读最新文件、只修改目标字段，使用同目录临时文件原子替换，保留未知键（SoC 工具路径、`modelsim` 等）和 Unicode 路径。旧字段 `scan_roots` 只读兼容，首次显式写入时迁移为 `scan_path`；`selected_build` 继续作为旧固定方式读取，`auto` 同时清除 `selected_path` 与 `selected_build`。损坏配置不会被默认值覆盖，用 `hqbuddy -cfg edit` 修复。

### 编译 XiST 仿真库

自动将 XiST 原语仿真库编译到 ModelSim/QuestaSim 中。默认自动检测所选版本的 HqFPGA 根目录，也可以手动指定。

```bat
hqbuddy -simlib                            # 自动检测 HqFPGA 根目录
hqbuddy -simlib C:/hqv3_xist_3.1.1_FT122026_win64
```

**过程与严格性（3.74.0 起）：**

1. 在干净的临时工作目录和复制的本地 `modelsim.ini` 中编译，不向 HqFpga 安装目录写入脚本或中间文件
2. 分别编译 `XiST_SEAL`、`XiST_SEALION`、`XiST_SHARK`；每个 `.v/.vp` 单文件失败先尝试 `-sv` 重试，仍失败即计为失败，**任一模型编译失败都会使 `-simlib` 非零退出**（不再静默跳过吞错）
3. 全部通过后才原子替换旧库目录（失败保留原有可用库），向每个库写入 `XiST_simlib.json` 编库记录（ModelSim 版本、官方模型路径/SHA-256、编译时间、警告与日志），并更新 ModelSim 根目录 `modelsim.ini` 的 `XiST_<家族> = $MODEL_TECH/../XiST_<家族>` 映射、移除旧版单库 `XiST` 映射

**依赖**：需要 ModelSim/QuestaSim（`vlib/vmap/vlog/vopt/vsim`）在 PATH 中，或在 `config.json` 设置 `"modelsim"`。`-soc doctor` 与 `-soc sim` 会校验编库记录、映射目标和当前安装模型摘要，库过期/缺失会返回 `SIMLIB_MISSING` 并提示重跑 `hqbuddy -simlib`。门级/网表仿真按器件家族通过 `-L XiST_<家族>` 链接对应库。

### 选择 HqFPGA 版本

通过交互式菜单选择当前使用的 HqFPGA 版本。按上下键导航，回车确认；支持输入关键字模糊查找，`[latest]` 行可自动选择最新版本。

```bat
hqbuddy -build_sel
```

### 查看 HqFPGA 根目录

打印当前所选 HqFPGA 版本的根目录路径。

```bat
hqbuddy -root
```

