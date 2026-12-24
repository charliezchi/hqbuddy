# Tools, IP, encryption, GUI and utilities


### 生成 IP 默认配置文件

从 IP meta XML 生成默认配置的 `.hqip` 文件。不带参数时，按当前工程的器件（或 `-device` 指定的器件）列出当前版本支持的所有 IP，交互式选择（支持模糊搜索 IP 名 / 变体 / 描述）：

```bat
hqbuddy -gen_hqip                          :: 交互选择 IP，按当前工程器件筛选
hqbuddy -gen_hqip -device SL2-12E-8F256    :: 交互选择 IP，显式指定器件
hqbuddy -gen_hqip <meta.xml>               :: 直接指定 xml 生成
```

默认值按目标器件解析，包括 meta XML 中引用 `ip_device` 的条件。生成的 `.hqip` 输出到 `ipcore_dir/<IP_NAME>/xsIP_<IP_NAME>.hqip`，可用 `hqbuddy -ipgen` 生成网表。界面开发和验收流程见[新版 IP Creator 指引](../skills/ipcreator/references/ui-development.md)。

### 生成 IP 网表

根据 `.hqip` 文件（INI 格式）中的 `meta_file` 定位对应的 ipgen 工具并生成 IP 网表。省略路径时自动使用当前目录下找到的第一个 `.hqip`。生成前会先用当前工具链的 `ipcr_chkmeta.exe` 校验 `.hqip` 与 meta XML 是否匹配（同 GUI 加载时的 `check_ini` 检查，失败对应 `Load-IP-E05` 等报错）；校验不通过会直接报错退出、不启动后端生成。`-update_ip` 同样执行该预检。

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

### 启动 GUI

`-hqui` 启动 HqFPGA GUI（hqui），参数透传。通过 hqbuddy 启动时，HQUI 的标准输出和错误日志不再写入终端，hqbuddy 仍会提示启动失败。将 `.hqprj` 文件路径作为首个参数传入可直接打开对应工程（注册文件关联后，双击 `.hqprj` 文件也会触发）。无参数运行显示帮助，不再隐式启动 GUI。

```bat
hqbuddy -hqui         # 启动 GUI
hqbuddy -hqui example/ddrc_native_demo.hqprj  # 启动 GUI 并打开工程
hqbuddy example/ddrc_native_demo.hqprj        # 等效上一条（工程路径直开）
```

### 命令行执行

通过 hqfpga CLI 执行指定的 TCL 脚本。不带参数时直接进入 hqfpga 交互式 CLI；也可以用 `-e` 直接执行一条 TCL 命令字符串。`-e` 模式支持 `-q` 安静模式：过滤 banner 和所有 `Info:` 行，只保留结果与警告/错误。

```bat
hqbuddy -cmd my_script.tcl              :: 执行 TCL 脚本（flow 脚本比工程旧时警告）
hqbuddy -cmd                            :: 进入 hqfpga 交互式 CLI
hqbuddy -cmd -e "dv.setup SEALION SL2-12E-8F256; dv.query"  :: 执行单条 TCL 命令
hqbuddy -cmd -e "dv.query" -q           :: 安静模式，只保留结果
```

### 启动下载器

无参数运行时打开自带 GUI 下载器（detached 子进程方式启动，不阻塞终端）：递归扫描**当前目录及子目录**下所有 `.bin` 文件，通过位流头（`FF 00` + `XIST ASCII Bitstream` 魔数）识别 FPGA bitstream，MCU 固件、HqInsight module_data 等非 FPGA bin 自动过滤、不进入列表；**按目录分组显示**——每个含 bitstream 的目录是一个可折叠的文件夹节点（标签带数量），bin 挂在对应节点下，列表展示位流头的**设计名**与**器件**；双击 bin 行即通过 cable.exe 直接下载（自动探测板上型号，固定带 `--Burst`），双击文件夹节点折叠/展开。双击「备注」列可为 bin 添加备注，备注保存在当前目录的 `.hqbuddy_dl_notes.json` 中，重开不丢失。带参数时保持旧行为，透传启动 hqdnload 下载器。

```bat
hqbuddy -dl                               # 打开 GUI 下载器（递归扫描 FPGA bitstream，点击下载）
hqbuddy -dl -f my_bitstream.bin           # 透传 hqdnload，指定下载文件
```

### 线缆工具

启动 cable.exe，所有参数透传给电缆工具。

```bat
hqbuddy -cable                            # 启动 cable.exe
hqbuddy -cable -scan                      # 透传 -scan 参数
```

### 配置与帮助

配置与发现统一通过 `hqbuddy -cfg` 管理（`show/scan/add/remove/use/auto/edit`，详见 [setup.md](setup.md)）：`-cfg` 默认只读显示配置与选择结果，不再自动打开编辑器；只有 `-cfg edit` 启动 `$EDITOR`/`$VISUAL` 或系统默认编辑器。所有 CLI 输出与帮助为英文；帮助入口：

```bat
hqbuddy -h                  :: 主帮助（24–40 行）
hqbuddy -h all              :: 全部公开命令索引
hqbuddy -h <group>          :: setup/project/implement/analysis/simulation/debug/soc/utility
hqbuddy -h <command>        :: 单命令详细帮助（等同 <command> -h）
```

### 其他命令

```bat
hqbuddy -h           # 显示分层帮助（-h all/<group>/<command>）
hqbuddy -v           # 显示版本
hqbuddy -root        # 显示 HqFPGA 根目录路径
```

