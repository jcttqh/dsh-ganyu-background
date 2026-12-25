# MacBook M2 Pro 本地语音

请从[安装、绑定会话和本机自检](./mac/README.md)开始。项目根目录提供「启动甘雨-Mac.command」和「甘雨语音自检-Mac.command」。解压后保留整个仓库。

| 功能 | Mac 实现 |
| --- | --- |
| 固定声线与合成 | [MLX BF16 主引擎](./mac/mlx_backend.py) 与 [PyTorch 备用引擎](./mac/torch_backend.py) 共用原始参考码与说话人向量。 |
| 变声和音高校正 | [RVC v2](./rvc/hifi.py)、[音高修正](./hq/voice_pitch.py)和[流式衔接](./hq/stream_voice.py)沿用 Windows 版本。 |
| 桌面交互 | [菜单栏和透明悬浮层](./mac/mac_ui.py)通过[本机输出时钟](./mac/audio_out.py)驱动口型。 |
| 会话和前台分流 | [事件输入](./mac/sources.py)与[播放控制](./mac/controller.py)共用一份已预热的模型。 |

Mac 音频和显示路径仍需真机验证。可对照[已有的固定声线录音](./试听/04-固定声线.wav)，查看预热后的首包、整句实时率和实际断流次数。
