# Ringo VPet 桥接插件

本插件匹配当前 Steam 版 VPet 的 .NET 10 接口。它在 `127.0.0.1:17889` 接收一行一个 JSON 指令，返回 `command`、`ok` 和 `error`。只允许本机连接。手势识别器尚未接入，先用命令行逐项验证。

## 编译与安装

在 Windows 上安装 .NET 10 SDK。

确认已安装 VPet，将下方路径替换为自己的 VPet 安装目录，然后在项目根目录运行：

```powershell
dotnet build .\vpet_plugin\VPet.Ringo.csproj -p:VPetInstallDir='D:\steam\steamapps\common\VPet'
.\vpet_plugin\install.ps1 -VPetDir 'D:\steam\steamapps\common\VPet'
```

重启 VPet，在游戏设置的 MOD 页面找到 `RingoVPet`。代码插件未签名，首次加载需在 VPet 中手动允许该 MOD；不要修改游戏的全局安全设置。启动后检查 `127.0.0.1:17889` 是否可连接。

## 手动验收

使用 `uv run ringo-vpet send PET`，也可在 PowerShell 中先执行 `$env:PYTHONPATH='src'`，再执行 `python -m ring.apps.vpet send PET`。完整移动用 `uv run ringo-vpet move 30 10`，它在同一个连接中依次发送 `MOVE_START`、`MOVE_DELTA`、`MOVE_END`，并播放 VPet 原有提起与落下动画。单条 `MOVE_START` 的连接关闭时插件会主动终止移动状态。

先用 `uv run ringo-vpet send PING` 检查插件端口。可用桌宠命令：`SUMMON`、`FAREWELL`、`STUDY`、`PLAY_DEAD`、`PET`、`FEED`、`PANEL_TOGGLE`、`PANEL_NEXT`、`PANEL_PREV`。`PLAY_DEAD` 当前用原生睡眠动作表示。投喂使用第一种有图片的默认正餐或零食，并由 VPet 决定动画名；如果当前安装没有可用食物，返回 `no_food_available`。菜单指令操作 VPet 原有工具栏，不创建自定义面板。

戒指连接测试：运行 Ringo 工作台并连接戒指，再执行 `uv run ringo-vpet ringo --count 5`；仅查看连接状态可用 `uv run ringo-vpet ringo --status-only`。这些命令只显示数据，不执行桌宠动作。后续识别器可导入 `ring.apps.vpet.bridge.ringo_messages` 与 `VPetSession`，输出同一套指令。

## 手势数据与识别

新版本插件增加 `STATUS`，返回 `visible` 和 `panelOpen`。更新插件并重启 VPet 后再运行实时识别。

每个 `.jsonl` 文件是一段带标签的完整录制：首行记录标签、轮次、戒指地址、佩戴方式；中间保留原始六轴 IMU 与时间戳；末行标记完整性。运行工作台、连接戒指后，例如：

```powershell
.\.venv\Scripts\python.exe -m ring.apps.vpet collect data/vpet/s01_wave_01.jsonl --label wave --session s01 --ring AA:BB:CC:DD:EE:FF --wearing right_index_up --duration 1.2
```

`PYTHONPATH=src` 需在当前 PowerShell 环境中设置，或先安装项目。采集标签：`wave` 挥手、`tap` 食指倒扣敲、`lift` 抓取提起、`dead` 手枪、`pet` 抚摸、`snap` 弹指、`double_tap` 指间双击、`slide_next`/`slide_prev` 两个滑动方向、`release` 放下松开、`negative` 静止和日常动作。每个动作从开始到结束单独录一段；负样本按日常动作连续录制，可用更长 `--duration`。每一轮都覆盖所有标签，至少录三轮；最后一轮只用于测试，前两轮分别用于训练和门槛选择。测试轮的负样本总计至少十分钟。保持固定手指和戒指朝向，录制文件不要手动截取或混入其他动作。

```powershell
python -m ring.apps.vpet train data/vpet data/vpet-model.json data/vpet-report.json
python -m ring.apps.vpet recognize data/vpet-model.json --ring AA:BB:CC:DD:EE:FF --observe-only
python -m ring.apps.vpet recognize data/vpet-model.json --ring AA:BB:CC:DD:EE:FF
```

训练报告按录制轮次隔离，含各类正确、漏检、误触及混淆记录。准确率、召回率和十分钟负样本门槛未通过时，只能观察事件，不会驱动桌宠。`lift` 开始提起，倾斜控制方向，`release` 放下；断流与退出时结束移动。移动速度与静止区可用 `--move-speed`（像素/秒）和 `--tilt-dead-zone` 调整。正式验收仍需记录实时触发延迟和十分钟日常使用的误触次数。

## 有开始提示的补录流程

新版 `collect` 默认准备 3 秒，然后在终端打印「开始！」并在 JSONL 中写入 `cue` 时间标记；默认采集 1.6 秒。录制时先保持手静止，看到「开始！」立即完成一次手势。示例：`python -m ring.apps.vpet collect data/vpet/s04_wave_01.jsonl --label wave --session s04 --ring D8:B9:F0:CE:F9:AF --wearing right_index_up`。可用 `--prepare` 和 `--duration` 调整。新一轮 `s04` 可先只补录易混淆类别用于诊断；部分标签的测试报告不会获准上线。完整上线评估仍需覆盖全部标签和至少十分钟负样本。

## 候选树模型

安装可选依赖后，可运行 `python -m ring.apps.vpet train-tree data/vpet data/vpet-tree-model.joblib data/vpet-tree-report.json`。训练用验证轮选择门槛，报告分别列出验证轮与测试轮的整段精确率、召回率和负样本误判窗口。只加载本机生成的 `.joblib` 模型。当前模型 `approved=false`，只能用 `python -m ring.apps.vpet recognize data/vpet-tree-model.joblib --ring D8:B9:F0:CE:F9:AF --observe-only` 观察输出，不会控制桌宠。
