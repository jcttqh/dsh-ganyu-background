# RVC 通用分析模型

这两个 ONNX 文件分别提取语音内容和基频，不含甘雨或其他角色的音色。说话人的音色由上层另行提供的 RVC 模型决定。程序只从本目录加载经 SHA-256 校验的本地文件，不联网，不播放或保存音频。

## 内容特征

[OpenVoiceOS-Model-Exports/rvc](https://huggingface.co/OpenVoiceOS-Model-Exports/rvc/tree/7b37aff13712bad07640a3ea22e8d07c1f6ffa9d) 发布的 [contentvec_768l12.onnx](https://huggingface.co/OpenVoiceOS-Model-Exports/rvc/resolve/7b37aff13712bad07640a3ea22e8d07c1f6ffa9d/contentvec_768l12.onnx) 为原始 FP32 导出文件，共 377,755,911 字节。其 [来源记录](ContentVec-PROVENANCE.md) 说明了 ContentVec 的上游检查点及 RVC 项目许可。本地仅取用该仓库的内容编码模型。ContentVec 的 MIT 许可见 [LICENSE-ContentVec.txt](LICENSE-ContentVec.txt)。

- SHA-256 为 `cbddd8fa9352b3128df6359e2e3da6be0f9072e768e51e3efc3004e5030ea97f`。
- 输出为第 12 层的 768 维特征，每 320 个采样点一帧。未做索引检索或倍频。
- 仅适用 RVC v2。v1 需要第 9 层的特征及其训练好的 256 维投影，不能截取 v2 的前 256 维代替。

## 基频

[Scicom-intl/rmvpe-onnx](https://huggingface.co/Scicom-intl/rmvpe-onnx/tree/df25b8a1296f183d0bd8ddabeb616f0dcbf26d54) 的 [rmvpe.onnx](https://huggingface.co/Scicom-intl/rmvpe-onnx/resolve/df25b8a1296f183d0bd8ddabeb616f0dcbf26d54/rmvpe.onnx) 共 185,845,903 字节，含音频预处理和 RMVPE 网络。该导出源自 [RVC](https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI) 使用的 [lj1995/VoiceConversionWebUI](https://huggingface.co/lj1995/VoiceConversionWebUI) 基频模型。RVC 的 MIT 许可见 [LICENSE-RVC.txt](LICENSE-RVC.txt)，[原始 RMVPE 项目](https://github.com/Dream-High/RMVPE) 的 Apache 2.0 许可见 [LICENSE-RMVPE-original.txt](LICENSE-RMVPE-original.txt)。模型文件未修改。

- SHA-256 为 `648e1a7bf3795f39498841d35c2a100ab4997c045e7d5ed555b02aef0f3dfa32`。
- 输出为每 160 个采样点一个基频值，单位为 Hz。使用 RVC 的 0.03 置信度阈值，清音或静音为 0。舍弃图在信号末端多给的最后一帧。

## 运行约定

使用 Python 3.13、NumPy 和 ONNX Runtime CPU。每个工作进程复用一个 `Acoustic()` 实例。输入为已在两端补好上下文的 16 kHz 单声道浮点波形。超过 12 秒的输入分块处理，每个分界处保留两侧各一秒上下文。调用端应在索引检索后将内容特征沿时间轴重复两次，再与基频序列取共同长度。
