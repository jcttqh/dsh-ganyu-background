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


def measure(engine, text):
    """Wall time to usable 40 kHz audio, not to raw guide or device playback."""
    import numpy as np
    duration = start_audio = queued_until = gaps = peak = 0.
    blocks = 0
    start = time.perf_counter()

    def emit(block):
        nonlocal duration, start_audio, queued_until, gaps, blocks, peak
        samples = np.asarray(block)
        if samples.ndim != 1 or not np.isfinite(samples).all():
            raise ValueError("合成音频无效")
        if not samples.size:
            return
        peak = max(peak, float(np.max(np.abs(samples))))
        now = time.perf_counter() - start
        if not blocks:
            start_audio = now
        else:
            gaps += max(0, now - queued_until)
        blocks += 1
        seconds = len(samples) / 40000
        duration += seconds
        queued_until = max(now, queued_until) + seconds

    engine.synth(text, emit, lambda: False)
    elapsed = time.perf_counter() - start
    if not blocks or peak < .0001:
        raise ValueError("未收到有效的甘雨声音")
    return (f"首包 {start_audio*1000:.0f} ms   合成 {elapsed:.2f} s   音频 {duration:.2f} s   "
            f"实时率 {elapsed/duration:.2f}   分块 {blocks}   预计缺口 {gaps*1000:.0f} ms")


def bench(device):
    from controller import backend_for
    print("正在静音自检，仅使用内置测试句，不读取会话。", flush=True)
    start = time.perf_counter()
    engine = backend_for(device)
    print(f"{engine.name}  加载 {time.perf_counter()-start:.2f} s", flush=True)
    for label, line in [("首次", "嗯，我在。"), ("预热后", "早上好，今天也请多关照。"),
                        ("连续输出", "不用着急，我会把今天的工作安排好，我们一件一件来。")]:
        print(label, measure(engine, line), flush=True)
    print("首包为完成变声的第一块音频。实时率小于 1 表示平均合成速度快于播放，缺口按收到首包即播放估算。")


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
