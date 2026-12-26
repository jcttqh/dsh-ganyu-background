# 语音依赖

请在 Windows x64 上使用常规 CPython 3.13，安装时需要 pip。以下 PowerShell 命令从仓库根目录执行。请使用与语音程序相同的解释器，使用嵌入式 Python 时可以把 `py -3.13` 换成 `& '解释器的完整路径'`。

## 首次安装

先退出正在使用这些目录的语音程序。完整安装会联网下载普通 Python 包，以及适用于 CUDA 12.8 的 PyTorch 和 torchaudio。GPU 部分调用 [fetch_gpu.py](../hq/fetch_gpu.py)，需要系统能找到 `curl.exe`，运行时需要兼容的 NVIDIA 驱动。下载、临时分片和解包会占用较多磁盘空间。

```powershell
py -3.13 -I -B .\voice\deps\install.py --install
```

Windows 托盘助手只使用高音质语音，需要完整安装。仅单独测试旧版语音组件时可以加 `--standard-only`，只检查或安装 `rvc/packages`。脚本按自身路径定位项目。若在其他位置维护本机运行副本，可以加 `--root '运行目录'` 指向包含 `rvc` 和 `hq` 的文件夹。

| 依赖目录 | 版本清单 | 用途 |
| --- | --- | --- |
| `rvc/packages` | [rvc-packages.txt](rvc-packages.txt) | 标准语音使用 CPU PyTorch，高音质也会用到这里的 ONNX Runtime 和检索库 |
| `hq/packages` | [hq-packages.txt](hq-packages.txt) | 高音质模式依赖的 Transformers、SciPy 及音频处理库 |
| `hq/engine` | [hq-engine.txt](hq-engine.txt) | Qwen TTS、Accelerate 和 SoX 的 Python 包 |
| `hq/gpu` | [hq-gpu.txt](hq-gpu.txt) | 两个 GPU 包的校验清单，下载地址和校验值见 GPU 安装脚本 |

脚本使用项目内独立目录。普通包通过 pip 指定 `--target` 和 `--no-deps`，按清单逐项安装。各目录的版本可能不同，合并安装会改变语音引擎的导入顺序。已存在且版本匹配的目录可以复用。若版本不符，请先备份提示的依赖目录，将该目录移出项目，确认保留了自己的数据，再重新安装。安装工具不下载或生成角色模型、音色包、固定声线参考和通用分析模型。

## 离线检查

```powershell
py -3.13 -I -B .\voice\deps\install.py --check-only
```

检查会读取本地包元数据、CPU 和 GPU 构建标记以及分词器源码，不会联网、加载模型或启动 GPU。版本校验无法证明所有已安装文件都完整，也不检查显卡驱动、权重和声音输出。高音质模式安装完成后可另行运行 `py -3.13 -I -B .\voice\hq\main.py --check` 测试导入和 CUDA。

## Qwen TTS 本地补丁

当前语音模型使用 12 Hz 分词器。安装时将 `qwen-tts==0.1.1` 的 `qwen_tts/core/tokenizer_25hz/vq/speech_vq.py` 中的 `import sox` 移入 `XVectorExtractor.__init__`，延迟到使用可选的 25 Hz 功能时再探测 SoX。补丁只修改项目内匹配原始校验值的文件，已修改的文件会跳过。源码出现其他变化时停止安装。

| 文件状态 | SHA-256 |
| --- | --- |
| 原始版本 | `7c68fcba8c508d8a18e2241b563302d1bf46f8ecb1515c59222263d8524bb298` |
| 补丁版本 | `f9cbc3904345f573751c40fd1d244004263115c96b18214afb9073aaa2a98974` |
