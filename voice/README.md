# 甘雨本地语音

同一台 Windows 电脑上的 Codex 和 DeepSeek Harness 共用一个托盘助手和一个语音工作进程。Codex 使用悬浮角色，Harness 使用仓库根目录的背景插件。Codex 和 Harness 都能在后台朗读新完成的回复。后到的可朗读回复会立即打断当前内容，被打断的句子不再续读。切窗口或最小化不影响播放。在同一端提交新问题会停止该端的朗读，另一端只在回复完成后才接管。切换 Harness 主会话会停止原会话的朗读。语音与动作在本机处理，不为表情增加模型请求。

**在 Mac 上使用**　请看 [Mac 本地版安装与自检](./mac/README.md)。以下恢复步骤适用于 Windows。

**先试听**　克隆仓库后用浏览器打开 [05-甘雨联动试听.html](./试听/05-甘雨联动试听.html)，点击播放。它使用固定声线录音与已采样的动作数据，不需要安装推理环境。也可单独听 [04-固定声线.wav](./试听/04-固定声线.wav)。以上是离线样例。

## 这份备份包含什么

| 内容 | 路径与恢复方式 |
|---|---|
| 甘雨 RVC v2 音色及检索索引 | `rvc/model/ys_ganyu.pth` 和 `ys_ganyu.index` 已随私有仓库保存 |
| 固定原始声线 | `hq/voice_lock.safetensors` 保存了本地合成示例的说话人嵌入、参考语音码和对应短句 |
| 高音质合成 | `hq/` 中的 Qwen3-TTS 1.7B Base、CUDA 加速与流式处理代码。通用模型由恢复工具按固定版本获取 |
| 变声、播放与动作 | `rvc/` 及根目录 C# 源码、渲染器、测试。通用 ONNX 由恢复工具获取，VRM 从插件自带的背景中提取 |
| Harness 插件 | 上一级目录的 `index.js`、`events.js`、`stream.js`、`client.template.js`、`background.html` 和 `client.js` |

请维持仓库私有。角色、原画和音色包按个人用途保管。仓库不包含用户会话文件、登录信息、实时状态、Windows 程序二进制或安装后的依赖。主模型与通用声学模型另需约 5.1 GB 下载空间，安装依赖时还需留出 PyTorch 及其解压空间。

## 更新已安装的甘雨模型

本次更新修正了转头时肩膀和肩扣跟着发丝晃动的问题。拉取更新后，重新加载 Harness 的「聊天动态背景」插件。Mac 悬浮层重启后会读取新版背景。

Windows 托盘助手单独加载本地模型。退出助手，将 `voice/甘雨-五官联动版/甘雨.vrm` 移到其他目录备份，再从仓库根目录运行 `node voice/prepare-avatar.mjs`。看到校验通过后重新启动助手。脚本会保留已有的不同版本或自定义模型，不会直接覆盖。

## 在另一台 Windows 电脑恢复

需要 Windows x64、.NET Framework 4.8、CPython 3.13 x64、Node.js 20 或更高版本、Chrome 或 Edge，以及兼容 CUDA 12.8 的 NVIDIA 驱动。标准回退使用 Windows 中文语音。以下 PowerShell 命令从仓库根目录执行。若使用指定解释器，请将 `py -3.13` 替换为该解释器，并在启动时给 `start.ps1` 传入 `-Python`。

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
- **Codex** 在此目录新建仅本地的 `codex-session.local.txt`，只写对应对话的 `rollout-…-UUID.jsonl` 绝对路径，或通过 `start.ps1 -Session '该文件的完整路径'` 指定。默认不绑定任何对话，不扫描其他会话。绑定后只接收本次启动后的新事件。可选的 `hook.cjs` 与事件监听按轮次去重，使用钩子时可额外指定 `GANYU_CODEX_PROJECT`。仓库不代为安装全局钩子。

## 日常使用与诊断

右击甘雨托盘图标可以试说、切换音质、静音或关闭开销面板。双击停止当前朗读。托盘「退出并停用」可关闭自动启动。测试某一端时先选择「试说一句」，十秒内切到目标窗口。

本机 `status.json` 的 `voiceOwner` 指示正在合成或播放的回复来源，空闲时为 none。harnessBound 表示主会话已绑定，即使 harnessFocused 为 false 也能朗读，`harnessConnected` 反映插件连接，`harnessFrames` 统计动作帧，`voicePanel.worker` 是语音工作进程编号。两个客户端切换时编号应保持不变。`visible` 只表示 Codex 悬浮层。`hq/metrics.json` 中的 `speaker` 为 `fixed` 表明已加载固定参考。长回复经过本地过滤，最多朗读 640 字符，私密场合请先静音。

## 回归测试

以下脚本在完成 Node 依赖安装、VRM 提取和 C# 编译后运行。测试使用隔离的会话和模拟语音或仓库试听文件，无需调用聊天服务。

```powershell
node voice/harness/events-test.cjs
node voice/harness/host-test.mjs
node voice/harness/test-ganyu-speech.mjs
.\voice\Integration.exe
node voice/harness/route-test.mjs
node voice/harness/route-test.mjs --sample
node voice/harness/listen.mjs
```

最后两步会从固定录音重新采样动作并生成离线试听页，时间戳可能随机器调度改变。修改插件源码后在仓库根运行 `node build.mjs`。只有需要从原始试穿页面重新生成背景时才用 `node voice/harness/build-ganyu-background.mjs "试穿.html 的完整路径"`。
