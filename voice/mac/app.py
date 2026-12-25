"""Ganyu menu bar app and local silent benchmark for Apple Silicon."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import platform
import sys
import time


@contextmanager
def exclusive(folder):
    import fcntl
    with (folder / "instance.lock").open("a+b") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("甘雨已在运行。请先在菜单栏选择「退出甘雨」。") from None
        yield


def measure(engine, text, *, decoder=None):
    """Exercise the exact playback buffer without preparing or opening an output."""
    import io
    import math
    import wave
    import numpy as np
    from audio_out import encode_sentence
    start = time.perf_counter()
    results = []
    engine.synth(text, results.append, lambda: False)
    if len(results) != 1:
        raise ValueError("未收到完整的单句语音")
    raw, data = encode_sentence(results[0])
    elapsed = time.perf_counter() - start
    with wave.open(io.BytesIO(data), "rb") as reader:
        duration = reader.getnframes() / reader.getframerate()
        pcm = np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2")
    peak = float(np.max(np.abs(pcm.astype(np.int32)))) / 32768
    if peak < .00001 or peak > .38 or pcm[0] or pcm[-1]:
        raise ValueError("音频电平或边界异常")
    if decoder is not None:
        player = decoder(data)
        if abs(player.duration() - duration) > .01 or player.isPlaying():
            raise ValueError("系统解码自检未通过")
    return (f"整句就绪 {elapsed*1000:.0f} ms   音频 {duration:.2f} s   "
            f"实时率 {elapsed/duration:.2f}   输出峰值 {20*math.log10(peak):.1f} dBFS   "
            f"原始最大相邻跳变 {np.max(np.abs(np.diff(raw))):.3f}")


def measure_continuity(engine, *, clock=time.perf_counter):
    """Compute queue starvation only. Does not access an audio device."""
    from audio_out import encode_sentence
    from voice_common import render_reply, sentences
    parts = sentences("今天的工作都安排好了。等我把报告送到月海亭，我们一起去城里走走吧。")
    start = clock()
    ready = []

    def receive(text, pcm):
        raw, _ = encode_sentence(pcm)
        ready.append((text, clock() - start, len(raw) / 40000))

    render_reply(engine, parts, receive, lambda: False)
    if [text for text, _, _ in ready] != parts or len(ready) < 2:
        raise ValueError("连续短句不完整或顺序异常")
    end = 0.
    waits = []
    for _, arrival, duration in ready:
        if end:
            waits.append(max(0., arrival - end))
        end = max(arrival, end) + duration
    delays = " / ".join(f"{gap*1000:.0f}" for gap in waits)
    return (f"连续 {len(parts)} 句   首句就绪 {ready[0][1]*1000:.0f} ms   "
            f"预计句间等待 {delays} ms   合计 {sum(waits)*1000:.0f} ms")


def bench(device):
    from controller import backend_for
    from audio_out import native_player
    print("正在静音自检，仅使用内置测试句，不读取会话。", flush=True)
    start = time.perf_counter()
    engine = backend_for(device)
    print(f"{engine.name}  加载 {time.perf_counter()-start:.2f} s", flush=True)
    for label, line in [("首次", "嗯，我在。"), ("预热后", "早上好，今天也请多关照。")]:
        print(label, measure(engine, line, decoder=native_player), flush=True)
    print(measure_continuity(engine), flush=True)
    print("句间等待只估算等下一句生成的时间，不含自然停顿或设备延迟。")
    print("静音自检通过。已检查整句合成、变声、输出波形和系统文件解码。未播放声音，无法检验实际听感或扬声器。")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", default="mlx", choices=("mlx", "torch"))
    parser.add_argument("--benchmark", action="store_true")
    parser.add_argument("--session", type=Path)
    args = parser.parse_args()
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise SystemExit("请在 Apple 芯片的 Mac 上运行。")
    os.umask(0o077)
    os.environ.update(PYTORCH_ENABLE_MPS_FALLBACK="1", HF_HUB_OFFLINE="1",
                      TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      TOKENIZERS_PARALLELISM="false", OMP_NUM_THREADS="4",
                      OPENBLAS_NUM_THREADS="1", VECLIB_MAXIMUM_THREADS="4",
                      DO_NOT_TRACK="1")
    from sources import private_home
    device = "mlx" if args.backend == "mlx" else "auto"
    with exclusive(private_home()):
        if args.benchmark:
            return bench(device)
        from controller import Controller
        from mac_ui import run_ui
        controller = Controller(device)
        try:
            if args.session and not controller.bind(args.session):
                raise SystemExit("指定会话无效，请选择 rollout-…jsonl 文件。")
            print("已启动。请保留此终端窗口，在右上角菜单栏「甘雨」操作。", flush=True)
            run_ui(controller)
        finally:
            controller.close()


if __name__ == "__main__":
    main()
