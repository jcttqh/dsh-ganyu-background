"""Test streaming offline. Pass --real --device cpu|mps for a local model check.

No files are played, saved or uploaded. Default tests need NumPy only.
"""
import argparse
from contextlib import nullcontext
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from torch_backend import SEED, TorchBackend, _select_device


class FakeTalker:
    def __init__(self):
        self.code_predictor = self
        self.hooks = {}

    def register_forward_hook(self, fn):
        self.hooks["forward"] = fn
        return SimpleNamespace(remove=lambda: self.hooks.pop("forward"))

    def register_forward_pre_hook(self, fn):
        self.hooks["interrupt"] = fn
        return SimpleNamespace(remove=lambda: self.hooks.pop("interrupt"))

    def generate(self, text):
        self.text = text
        for n in range(2):
            self.hooks["interrupt"](self, ())
            self.hooks["forward"](self, (), n)
        return [np.ones(2)], 24000


class FakeUtterance:
    def __init__(self, pipe, style, emit, start, seed):
        self.pipe, self.emit, self.jobs = pipe, emit, []
        pipe.style, pipe.seed = style, seed

    def collect(self, module, args, output):
        self.emit(np.arange(6, dtype=np.float64)[::2] + output)

    def finish(self, wav, sr):
        return wav


class TestBackend(unittest.TestCase):
    def setUp(self):
        self.talker = talker = FakeTalker()
        self.backend = b = TorchBackend.__new__(TorchBackend)
        b._lock = threading.Lock()
        b.model = SimpleNamespace(model=SimpleNamespace(talker=talker))
        b.anchor = talker
        b._torch = SimpleNamespace(inference_mode=nullcontext, manual_seed=lambda n: None)
        b.pipeline = SimpleNamespace()
        stub = SimpleNamespace(Utterance=FakeUtterance)
        self.enterContext(patch.dict(sys.modules, stream_voice=stub))

    def test_select(self):
        for available in (True, False):
            mps = SimpleNamespace(is_available=lambda: available)
            torch = SimpleNamespace(backends=SimpleNamespace(mps=mps))
            self.assertEqual(_select_device(torch, "auto"), "mps" if available else "cpu")
            self.assertEqual(_select_device(torch, "cpu"), "cpu")
        with self.assertRaises(RuntimeError):
            _select_device(torch, "mps")
        with self.assertRaises(ValueError):
            _select_device(torch, "unsupported")

    def test_cancel_reuse_and_order(self):
        chunks = []
        b = self.backend
        b.synth("你好", chunks.append, lambda: True)
        self.assertFalse(chunks)
        b.synth("你好", chunks.append, lambda: bool(chunks))
        self.assertEqual(len(chunks), 1)
        self.assertFalse(self.talker.hooks)
        chunks.clear()
        b.synth("你好", chunks.append, lambda: False)
        self.assertEqual(self.talker.text, "你好。")
        self.assertEqual(b.pipeline.style, "warm")
        self.assertEqual(b.pipeline.seed, SEED)
        self.assertEqual([x.tolist() for x in chunks], [[0, 2, 4], [1, 3, 5], [1, 1]])
        self.assertTrue(all(x.dtype == np.float32 and x.flags.c_contiguous for x in chunks))
        self.assertFalse(self.talker.hooks)

    def test_callback_error(self):
        def fail(_):
            raise RuntimeError("output closed")

        with self.assertRaisesRegex(RuntimeError, "output closed"):
            self.backend.synth("测试", fail, lambda: False)
        self.assertFalse(self.talker.hooks)


def smoke(device):
    """Exercise cancellation and the resume path using the local fixed voice."""
    backend = TorchBackend(device)

    def run(text, abort):
        chunks = []
        start = time.perf_counter()

        def emit(chunk):
            assert chunk.ndim == 1 and chunk.dtype == np.float32
            assert chunk.size and np.isfinite(chunk).all() and np.max(abs(chunk)) <= 1
            chunks.append(chunk)
            print(f"{backend.name} {chunk.size} samples at {time.perf_counter() - start:.3f}s")

        backend.synth(text, emit, lambda: abort and bool(chunks))
        assert len(chunks) == 1 if abort else len(chunks) >= 2
        assert np.max(np.abs(np.concatenate(chunks))) > .002
        return chunks

    try:
        run("你好呀，今天也辛苦了。", True)
        run("嗯，我在。", False)
    finally:
        backend.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--real", action="store_true")
    parser.add_argument("--device", choices=["auto", "mps", "cpu"], default="auto")
    args = parser.parse_args()
    tests = unittest.main(argv=[sys.argv[0]], exit=False)
    if not tests.result.wasSuccessful():
        raise SystemExit(1)
    if args.real:
        smoke(args.device)
