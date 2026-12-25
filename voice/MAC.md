# MacBook Pro · M2 Pro 可行性

**结论**　可以保留甘雨音色与模型资源。现有实时语音程序需要移植，不能直接在 M2 Pro 上启动。当前做了源码与官方支持范围核对，尚未在 Mac 实机测量首音延迟、持续合成速度和内存峰值。

## 现有条件

- [Apple 的 M2 Pro 机型规格](https://support.apple.com/en-us/111838)列出 16 GB 或 32 GB 统一内存。固定声线依赖的权重、配置、RVC 与 ONNX 文件共约 5.25 GB。磁盘文件大小不代表运行峰值。16 GB 建议先单句、单模型测试，32 GB 更有并发余量。
- [Apple 的 PyTorch 说明](https://developer.apple.com/metal/pytorch/)和 [PyTorch MPS 文档](https://docs.pytorch.org/docs/stable/notes/mps.html)提供 Apple GPU 加速途径。另有社区转换的 [同款 Qwen3-TTS 1.7B Base MLX 权重](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16)。两条路线都需要核对参考声线格式和算子兼容性。

| 当前环节 | 迁移时要做的事 |
|---|---|
| [语音合成](./hq/main.py) 与 [流式处理](./hq/stream_voice.py) | 去掉 CUDA 强制检查和设备常量，单独实现不使用 CUDA Stream、Graph、GPU 随机数生成器的路径。固定声线当前连文件预览也会走流式分支。先用 PyTorch MPS 测单句，再评估 MLX。 |
| [原始声线](./hq/locked_voice.py) | 优先验证原始说话人向量、参考音频码和分词器的一致性。MLX 加载接口未必接受现有缓存，不能直接保证音色和音调完全一致。 |
| [变声模型](./rvc/synth/network.py) 与 [声学分析](./rvc/acoustic.py) | 第一版让 RVC 和 ONNX Runtime 用原生 arm64 CPU。声码器存在双精度累加，直接把所有张量切到 MPS 有兼容风险。保留现有权重、索引和校验。 |
| [桌面端](./Program.cs) 和 [声音播放](./Speech.cs) | 替换 WinForms、Win32 前台窗口检测、WinMM 播放和 Windows 系统语音回退。可选用 AppKit 与 AVAudioEngine，继续按实际播放时钟计算嘴型。 |
| [Harness 桥接](../index.js) | 当前使用 Windows 命名管道且判断 win32。可改用仅当前用户可访问的 Unix 域套接字，保留前台仲裁、事件过滤和口型数据格式。Mac 上还需确认对应 Harness 版本可以加载同一插件。 |

## 两种用法

**优先保持音质**　让已有 Windows 主机负责生成和变声，Mac 负责播放与角色动画。需新增受保护的跨设备传输和取消机制，Windows 主机要保持在线。仓库当前没有启用网络语音服务。

**优先独立使用**　在 Mac 创建原生 arm64 环境，按上表移植。先核验固定声线和 RVC，再测连续回复、切换前台与打断。建议分别记录冷启动、热启动首段延迟、整句合成用时与音频时长之比、内存压力和听感。在这些指标实测前无法保证达到原 Windows 电脑的实时效果。

**只想先试听**　从仓库取出 [05-甘雨联动试听.html](./试听/05-甘雨联动试听.html) 用支持 WebGL 的浏览器打开，或直接播放 [固定声线 WAV](./试听/04-固定声线.wav)。这是已有录音的回放。
