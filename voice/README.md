# 甘雨本地语音

同一台 Windows 电脑上的 Codex 和 DeepSeek Harness 共用一个托盘助手和一个语音工作进程。Codex 使用悬浮角色，Harness 使用仓库根目录的背景插件。Codex 和 Harness 都能在后台朗读新完成的回复。后到的可朗读回复会立即打断当前内容，被打断的句子不再续读。切窗口或最小化不影响播放。在同一端提交新问题会停止该端的朗读，另一端只在回复完成后才接管。切换 Harness 主会话会停止原会话的朗读。语音与动作在本机处理，不为表情增加模型请求。

**在 Mac 上使用**　请看 [Mac 本地版安装与自检](./mac/README.md)。以下恢复步骤适用于 Windows。

**先试听**　克隆仓库后可直接听 [04-固定声线.wav](./试听/04-固定声线.wav)。联动试听页体积较大，不再随仓库保存；需要时在仓库根目录运行 `node voice/harness/listen.mjs` 重新生成 `voice/试听/05-甘雨联动试听.html`。

## 这份备份包含什么

| 内容 | 路径与恢复方式 |
|---|---|
| 甘雨 RVC v2 音色及检索索引 | `rvc/model/ys_ganyu.pth` 和 `ys_ganyu.index` 已随仓库保存 |
| 固定原始声线 | `hq/voice_lock.safetensors` 保存了本地合成示例的说话人嵌入、参考语音码和对应短句 |
| 高音质合成 | `hq/` 中的 Qwen3-TTS 1.7B Base、CUDA 加速与流式处理代码。通用模型由恢复工具按固定版本获取 |
| 变声、播放与动作 | `rvc/` 及根目录 C# 源码、渲染器、测试。通用 ONNX 由恢复工具获取，VRM 从插件自带的背景中提取 |
| Harness 插件 | 上一级目录的 `index.js`、`events.js`、`stream.js`、`client.template.js`、`background.html` 和 `client.js` |

仓库不包含用户会话文件、登录信息、实时状态、Windows 程序二进制或安装后的依赖。主模型与通用声学模型另需约 5.1 GB 下载空间，安装依赖时还需留出 PyTorch 及其解压空间。

## 更新已安装的甘雨模型

本次更新修正了转头时肩膀和肩扣跟着发丝晃动的问题。拉取更新后，重新加载 Harness 的「聊天动态背景」插件。Mac 悬浮层重启后会读取新版背景。

Windows 托盘助手单独加载本地模型。退出助手，将 `voice/甘雨-五官联动版/甘雨.vrm` 移到其他目录备份，再从仓库根目录运行 `node voice/prepare-avatar.mjs`。看到校验通过后重新启动助手。脚本会保留已有的不同版本或自定义模型，不会直接覆盖。

## 在另一台 Windows 电脑恢复

需要 Windows x64、.NET Framework 4.8、CPython 3.13 x64、Node.js 20 或更高版本、Chrome 或 Edge，以及兼容 CUDA 12.8 的 NVIDIA 驱动。以下 PowerShell 命令从仓库根目录执行。若使用指定解释器，请将 `py -3.13` 替换为该解释器，并在启动时给 `start.ps1` 传入 `-Python`。

```powershell
py -3.13 -I -B .\voice\restore_models.py --fetch
py -3.13 -I -B .\voice\deps\install.py --install
py -3.13 -I -B .\voice\hq\main.py --check
npm.cmd ci --prefix voice/ganyu-src/viewer --ignore-scripts
npm.cmd ci --prefix voice/ganyu-src/tracking --ignore-scripts
node voice/prepare-avatar.mjs
.\voice\build.ps1
.\voice\start.ps1
```

- 若已有原电脑的运行目录，可以把第一步的 `--fetch` 换成 `--from-dir '原来的 Ganyu-Chat 目录'`。两种方式只补齐缺失文件，不覆盖校验失败的已有文件。无参数运行只做本地校验。旧 VoiceDesign 模型仅在显式增加 `--design` 时恢复，固定声线日常运行用不到它。
- [依赖清单和检查办法](./deps/README.md) 分开锁定 CPU 与 CUDA 依赖。检查完再启动。首次启动会预热模型，托盘进入就绪后再试音。
- **Harness** 选择仓库根目录安装或启用「聊天动态背景」。先启动一次托盘助手，再切入主对话。若希望插件代为启动已启用的助手，给 Harness 进程设置 `GANYU_CHAT_HOME` 为包含 Ganyu.exe 的绝对路径，`GANYU_PYTHON` 为解释器绝对路径。非默认 Node 安装可给托盘进程指定 `GANYU_NODE`。未设置助手路径时保留原电脑的安装位置。
- **Codex** 默认不监听对话。可按下节开启自动跟随，或在 `voice/codex-session.local.txt` 中填入单个 `rollout-…-UUID.jsonl` 的绝对路径来固定对话。固定模式也支持 `start.ps1 -Session '该文件的完整路径'` 和环境变量 `GANYU_CODEX_SESSION`。可选的 `hook.cjs` 与文件监听按轮次去重，项目目录可通过 `GANYU_CODEX_PROJECT` 指定。无需安装全局钩子。

## 自动跟随 Codex 对话

适用于 Windows 上的 Codex 桌面端本地对话。首次使用先按上方说明准备依赖和模型。若助手正在运行，请先从托盘退出，再在仓库根目录执行以下 PowerShell 命令。

```powershell
.\voice\build.ps1
New-Item -ItemType File -Path .\voice\codex-follow.local.flag -Force | Out-Null
.\voice\start.ps1
```

这个开关只在本机生效，重启后仍然保留。开启期间会忽略固定会话路径。要恢复固定模式，退出助手后将 `voice/codex-follow.local.flag` 改名为 `codex-follow.local.off`，再启动助手即可。

新建本地对话时，如果 Codex 仍显示临时编号，助手会通过当前登录账号的绑定记录查找正式对话。绑定尚未建立时，助手会等待，不会根据最近活动猜测要朗读的对话。绑定完成后只朗读后续回复。

- 选择另一条 Codex 对话会停止上条对话的朗读并清空待播内容。只接收切换后完成的最终回复，跳过历史记录和子任务。切换到其他应用不会主动解除绑定。切换 Codex 对话不会打断 Harness 的朗读。
- 助手通过系统自带的 SQLite 组件只读查询当前账户在 `%USERPROFILE%\.codex` 中的桌面导航记录和所选对话的本地路径。桌面端存储格式变化、远程会话或没有本地记录时，自动跟随可能不可用。助手会暂停 Codex 朗读，保留 Harness 连接。
- 在 `voice/status.json` 中，`codexMode` 为 `follow` 表示启用跟随。`codexChanges` 统计本次启动以来的选择变化，`session` 为 `ready` 表示已接入对话，`waiting` 表示等待本地对话，`route-unavailable` 表示暂时无法读取桌面导航记录。

## Dot 普通聊天

在 Windows 上开启自动跟随后，托盘的「朗读 Dot 普通聊天」默认勾选。可以单独关闭，助手会记住选择。只处理 ChatGPT 桌面应用中当前选中的 Dot 普通聊天。进入已有会话不会补读历史。

助手通过当前账户的桌面导航记录和 Windows 辅助功能接口识别新消息。等输入提示消失、回复操作栏出现且文字稳定后，按顺序朗读同一轮的多个气泡。后到的气泡排在当前语音之后，前一段已播完时也能继续。整轮过滤后最多朗读 640 个字符。切换 Dot 或 Codex 对话、停止朗读、进入游戏暂停模式或由 Harness 新回复接管时，会放弃本轮剩余内容。

建议让最新消息保持可见。滚动到旧消息、同时打开多个桌面窗口、客户端升级改变界面结构时，助手可能跳过无法确认的内容。图片、附件、代码和表格不作为朗读正文。助手不向应用发送输入，不写入聊天正文日志，也不为续读额外调用对话模型。

在 `status.json` 中，`dotState` 的 `tracking` 表示已识别，`generating` 表示等待回复稳定，`waiting` 表示等待进入聊天，`unavailable` 表示暂时无法识别，`off` 表示开关关闭。计数 `dotEvents` 表示首批回复数，`dotContinuations` 表示后续提交的批次数。几个气泡可能合成一批，实际播放还受静音、过滤和游戏模式影响。

从手机发起的消息需要同步到这台电脑上当前选中的 Dot 聊天。助手能处理整组气泡一起到达、上一条气泡刷新换编号、提问先出现而生成提示稍后才出现等情况。若桌面端一次性重建了已有记录，无法确认哪些是新消息时会跳过，避免误读历史。手机端无需安装语音引擎，声音仍从 Windows 输出。

`status.json` 的 `dotCheck.lastView` 会在切回 Codex 后保留最近一次 Dot 页面上的统计，不含正文和会话编号。可从语音目录运行 `.\tests\DotHealth.ps1` 查看，或加 `-Seconds 20` 观察 20 秒内的增量。诊断只读取状态和默认输出上本进程的音量计，不录音，不改变音量。观察期间其他聊天也会影响进程峰值。

- `turns` 和 `batches` 分别统计确认的新提问和提交的回复批次。`unconfirmed` 表示缺少确认新消息的依据。
- `queued`、`started`、`finished` 分别统计排队、开始播放和正常播完的语音段数。播完要求 Windows 归还最后一段缓冲区，中断清空不计入。
- `voiced` 统计已播完且含有效音频信号的段数，`lips` 统计送往渲染器的张嘴帧。`complete` 仅表示已入队的片段完成且含信号，无法证明桌面端收到了手机发来的每个气泡或扬声器实际出声。

本地静音回归可在语音目录运行 `.\tests\Test-Dot.ps1`。它会编译并测试模拟手机同步、延迟续读、历史隔离、抢占、静音音频、口型、游戏和会话切换，不访问真实聊天或播放设备。

## 游戏时暂停语音并释放显存

Windows 托盘助手只使用高音质语音。若高音质启动或合成失败，甘雨会停止朗读。可以在托盘「音质」中选择「重试高音质」。已安装旧版的用户可以先退出托盘助手，拉取更新后在仓库根目录运行 `.\voice\build.ps1` 和 `.\voice\start.ps1`。此次更新无需重新下载模型。

「音质」中的「游戏时暂停语音并释放显存」默认开启，同时作用于 Codex 和 Harness。

- 助手在首次预热前和运行期间检查本机进程名与 Steam 运行标记。检测到游戏会立即中止朗读、清空队列并关闭语音进程。切回桌面仍保持暂停。
- 连续约 8 秒没有检测到游戏时开始预热高音质模型。游戏期间收到的回复不会补读。手动静音或隐藏时，等到重新启用语音才预热。
- 默认识别 FC 27、EA 反作弊启动器和大多数 Steam 游戏。已排除 OBS、Wallpaper Engine、SteamVR 及部分公共组件。其他 Steam 工具也可能被识别为游戏。
- 其他游戏可将 [示例名单](./game-processes.example.txt) 复制为同目录的 `game-processes.txt`，每行填写一个游戏进程名，保存后自动生效。不要填写常驻的游戏平台进程。个人名单由 Git 忽略。

本机 `voice/status.json` 中的 `gameAuto` 表示自动开关，`gameMode` 表示暂停中，`gameCoolingDown` 表示正在等待退出确认。暂停期间 `voiceState` 为 `paused`，`voiceActual` 为 `none`，`voicePanel.worker` 为 0。

## 日常使用与诊断

**启动问候**　每次启动 Windows 托盘助手，高音质语音首次就绪后，甘雨会说一次“你好呀，我是甘雨。我已经准备好了。”静音、隐藏或游戏暂停时会等待。如果正常回复或手动试音先开始，助手会跳过这次问候。切换对话或重新预热不会重复问候。

右击甘雨托盘图标可以试说、静音或关闭开销面板。双击停止当前朗读。托盘「退出并停用」可关闭自动启动。测试某一端时先选择「试说一句」，十秒内切到目标窗口。

本机 `status.json` 的 `voiceOwner` 指示正在合成或播放的回复来源，空闲时为 none。harnessBound 表示主会话已绑定，即使 harnessFocused 为 false 也能朗读，`harnessConnected` 反映插件连接，`harnessFrames` 统计动作帧，`voicePanel.worker` 是语音工作进程编号。两个客户端切换时编号应保持不变。`visible` 只表示 Codex 悬浮层。`hq/metrics.json` 中的 `speaker` 为 `fixed` 表明已加载固定参考。长回复经过本地过滤，最多朗读 640 字符，私密场合请先静音。

## 回归测试

以下脚本在完成 Node 依赖安装、VRM 提取和 C# 编译后运行。测试使用隔离的会话和模拟语音或仓库试听文件，无需调用聊天服务。

自动跟随测试使用 Node.js 22.13 或以上版本的 `node:sqlite` 构造临时数据。正常运行助手不需要该模块。

```powershell
node voice/harness/events-test.cjs
node voice/harness/host-test.mjs
node voice/harness/test-ganyu-speech.mjs
.\voice\GameModeTest.exe
.\voice\DotTest.exe
.\voice\Integration.exe
node voice/tests/follow-test.cjs
node voice/harness/route-test.mjs
node voice/harness/route-test.mjs --sample
node voice/harness/listen.mjs
```

最后两步会从固定录音重新采样动作并生成离线试听页，时间戳可能随机器调度改变。修改插件源码后在仓库根运行 `node build.mjs`。只有需要从原始试穿页面重新生成背景时才用 `node voice/harness/build-ganyu-background.mjs "试穿.html 的完整路径"`。
