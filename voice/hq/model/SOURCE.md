# Qwen3-TTS-12Hz-1.7B-VoiceDesign

本目录保存 Qwen 官方发布的 VoiceDesign 1.7B 推理数据。模型配置标明 `tts_model_type=voice_design`，语音分词器的输出采样率为 24,000 Hz。

- [Qwen 在 Hugging Face 发布的模型及许可](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/tree/5ecdb67327fd37bb2e042aab12ff7391903235d3)对应版本 `5ecdb67327fd37bb2e042aab12ff7391903235d3`。本目录按该版本的文件结构保存两个 Safetensors 权重和九个配置、词表及分词文件。
- [Qwen 在 ModelScope 发布的同名模型](https://modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/files)的权重版本为 `98393ab8928e60376379ecb99a992b80b5926433`。权重分片来自以上两个官方仓库，文件内容未作改动。
- 许可为 [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0.txt)，全文见 [LICENSE-Apache-2.0.txt](LICENSE-Apache-2.0.txt)。

11 个推理文件共 4,520,159,099 字节。[SHA256SUMS](SHA256SUMS) 记录推理数据与许可文件的校验值。两个权重均需同时匹配 Hugging Face LFS 与 ModelScope 公布的 SHA-256。其余九个推理文件还核对了 Hugging Face 的 Git 对象标识。仅保留数据、许可与校验记录。
