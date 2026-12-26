# 聊天动态背景（@local/animated-background）

在聊天正文区后面渲染一份**你自己做的 HTML/CSS/JS 动画**。
当前内置的是「甘雨 · 五官联动版 2.8」试穿页（来自用户提供的 ZIP）：打开后自动进入该页的纯净模式、透明背景，并循环播放它自带的「一键演示」（挑眉、皱眉、转头、微笑、发饰摆动）。

## 甘雨朗读

[Windows 本地语音](./voice/README.md)　·　[Mac 安装和自检](./voice/mac/README.md)　·　[离线试听页](./voice/试听/05-甘雨联动试听.html)

**Windows 自动跟随**　[开启 Codex 对话跟随](./voice/README.md#自动跟随-codex-对话)后，切换本地对话会停止上一条 Codex 朗读，只读新对话随后完成的回复。Harness 仍独立跟随自己的主会话。

**Windows 游戏模式**　[游戏时暂停语音并释放显存](./voice/README.md#游戏时暂停语音并释放显存)默认开启。检测到 FC 27 或大多数 Steam 游戏时，甘雨会关闭语音进程。退出游戏后自动恢复高音质，跳过游戏期间的回复。高音质不可用时保持静默。

**Apple 芯片 Mac**　解压整个仓库，打开根目录的「启动甘雨-Mac.command」。首次自动准备环境和模型，之后在菜单栏选择「甘雨」。Codex 需要选择一个本地会话文件。Harness 需要加载本仓库版本的背景插件，通过当前用户的 Unix 套接字与菜单栏程序共享语音。下文的托盘和命名管道说明适用于 Windows。

通过环境变量 `GANYU_CHAT_HOME` 可指定助手目录。原电脑默认使用 `E:\CodeX Project\Ganyu-Chat\Ganyu.exe`。Codex 使用悬浮角色，Harness 使用本插件的背景。Codex 和 Harness 都能在后台朗读新完成的回复。后到的可朗读回复会立即打断当前内容，被打断的句子不再续读。切窗口或最小化不影响播放。在同一端提交新问题会停止该端的朗读，另一端只在回复完成后才接管。切换 Harness 主会话会停止原会话的朗读。鼠标仍可控制视线。语音播放时，表情、口型、点头和问句歪头跟随播放进度。托盘中的静音、音质和开销面板开关对两边生效。

只要托盘程序已启用，激活 Harness 主会话可以启动共享助手。语音助手不可用时保留原来的背景动画。在另一台电脑上需单独按上述步骤恢复语音程序。关闭插件可断开 Harness 朗读，托盘「退出并停用」可停用整个语音助手。

`events.js` 只订阅当前主会话新事件，跳过历史、工具、子会话和推理。`stream.js` 用应用自带的连接把主会话绑定状态和最终文本交给 `index.js`，再经当前用户的 Windows 命名管道传到语音程序。不会向会话添加消息或另调模型。返回到沙盒的只有动作参数和性能数据。修改客户端源码后运行 `node build.mjs`。重新编译角色时先在相邻的 `ganyu-vtuber` 目录执行 `node build-ganyu-background.mjs`，保留同目录的 `gesture.mjs` 与 `ganyu-speech.js`。

## 工作原理

- 通过 `conversation.hero.frame`（hoc slot）在对话正文里挂一个全尺寸、`z-index: -1` 的图层；
- 该层里放一个 `iframe`（`sandbox="allow-scripts"`、`srcdoc`），把你创作的单文件 HTML 动画隔离加载，不会污染站点的样式或脚本；
- 图层 `pointer-events: none`，不挡点击、输入、选择文字；
- 图层上叠一层用主题背景色（`--dsw-alias-bg-base`）做的遮罩：浅色主题 55%、深色主题 62% 不透明度（插件内用 `--dsh-animated-background-scrim` 变量设定），让正文在动画上仍然清晰；
- 在「插件」里关闭 **聊天动态背景**，整个层连同样式一起消失，恢复原样。

## 当前背景：甘雨

- 源文件：`ganyu-vtuber\甘雨-五官联动版\试穿.html`（来自用户 ZIP）。
- `ganyu-vtuber\build-ganyu-background.mjs` 生成 `background.html`：保留原页的 VRM/渲染脚本，去掉未使用的摄像头面捕（MediaPipe）大块数据以减小体积，并注入启动脚本——等模型加载完后点「透明」背景、进「纯净模式」、点「一键演示」。
- **鼠标跟随**：宿主监听窗口的 `pointermove`（按动画帧节流），把坐标 `postMessage` 给 iframe；iframe 收到后先停掉「一键演示」，再把坐标作为 `pointermove` 事件派发给页面画布，触发原页自己的转头 / 视线跟随。鼠标静止 15 秒后会重新开始演示循环，再动鼠标又立刻停下跟随。
- 只在主对话正文区渲染（不渲染到子代理侧栏等内嵌会话），避免重复创建 WebGL 场景。
- 原极光演示保留在 `background-aurora.html`。

## 换成你自己的动画

1. 编辑 `background.html`（可以是完整的 HTML 页面，也可以只写 `<style>` + 元素 + `<script>`）。
2. 重新生成嵌入后的客户端脚本：

   ```powershell
   node build.mjs
   ```

   （如果 PATH 里没有 node，可用当前的 DSH Electron：`$env:ELECTRON_RUN_AS_NODE=1; & '<DeepSeek Harness.exe>' build.mjs`。）
3. 到「插件」页把「聊天动态背景」关闭再打开（或让插件重新加载），改动即可生效。

## 说明与限制

- 覆盖范围是**聊天正文区**（空白首页 + 对话内容），不含顶部标题栏和左侧栏。
- 背景层固定在聊天正文区域，消息滚动时背景不跟着滚。
- iframe 没有 `allow-same-origin`，你的动画脚本无法读写宿主页面；这是有意的隔离。
- `background.html` 运行在 `srcdoc` 页面里，没有可用的相对地址：本地图片请用 `data:` URL 内联（`file://` 会被拦截），远程 https 资源受页面安全策略约束。
- 该图层会给对话正文区建立独立的层叠上下文（为了把背景压在正文之下）。极少数未 portal 到页面顶层的浮层可能因此被 AppFrame 的悬浮层盖住；目前内置的菜单/弹层都已 portal，实测正常。
- 背景使用 `sandbox="allow-scripts"` 的 iframe 且 `tabIndex=-1`，不会进入 Tab 焦点顺序。
- `prefers-reduced-motion: reduce` 时不转发指针、不自动点「一键演示」，角色只保留页面自身的待机（眨眼/呼吸也会按原页逻辑关闭）。换成你自己的动画时也建议尊重该设置。
- 当前内置的是「甘雨 · 五官联动版 2.8」试穿页动画；原极光演示在 `background-aurora.html`。

## 在另一台电脑安装（GitHub 仓库）

1. 在那台电脑用 GitHub Desktop 克隆本仓库（或用 GitHub 网页上的 Download ZIP 下载解压）。
2. 打开 DSH → 左侧「插件」→「添加插件」→ 选择本地目录 → 选中仓库根目录（有 `package.json` 这一层）。
3. 启用「聊天动态背景」即可。

或者用 DSH 命令行：

```powershell
dsh plugin --profile desktop add github:jcttqh/dsh-ganyu-background
```
