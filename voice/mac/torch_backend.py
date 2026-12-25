"""Offline Qwen3-TTS + RVC for Apple Silicon, with a CPU-only path.

The caller owns text segmentation, preheating and playback. Each synth call
publishes only converted mono 40 kHz float32 blocks, in playback order.
"""
from __future__ import annotations

from concurrent.futures import wait
import hashlib
import os
import sys
import threading
import time

import numpy as np
from voice_common import ROOT, mood, spoken


SEED = 446
REFERENCE_SHA = "5615121009dd646282673e906ad8307e38dc4a9f2ca06d32be06e247680686bc"


class _Cancelled(Exception):
    pass


def _select_device(torch, requested):
    if requested not in ("auto", "cpu", "mps"):
        raise ValueError("device must be auto, cpu or mps")
    if requested == "cpu":
        return "cpu"
    if torch.backends.mps.is_available():
        return "mps"
    if requested == "mps":
        raise RuntimeError("MPS is unavailable. Use --device cpu or --device auto.")
    return "cpu"


def _install_code_loop(talker):
    """Avoid constructing a new HF generation pipeline for each 80 ms frame.

    fast_codes._decode is the portable tensor loop inside the Windows CUDA
    capture. It uses the same token samplers and a fresh per-frame KV cache.
    Do not call its CUDA-only install() on this platform.
    """
    from fast_codes import _decode, _KEYS
    from transformers.generation.utils import GenerateDecoderOnlyOutput

    predictor = talker.code_predictor
    cfg = predictor.config
    if (predictor.training or cfg.num_code_groups != 16
            or cfg._attn_implementation != "sdpa"
            or predictor.model.has_sliding_layers
            or predictor.generation_config.eos_token_id is not None):
        return
    original = predictor.generate

    def generate(*args, **kw):
        if (args or kw.keys() != _KEYS or kw["max_new_tokens"] != 15
                or not kw["output_hidden_states"] or not kw["return_dict_in_generate"]
                or kw["inputs_embeds"].shape[:2] != (1, 2)):
            return original(*args, **kw)
        sampling = (kw["do_sample"], kw["top_k"], kw["top_p"], kw["temperature"])
        ids, hidden, cache = _decode(predictor, kw["inputs_embeds"], sampling)
        return GenerateDecoderOnlyOutput(sequences=ids, hidden_states=hidden, past_key_values=cache)

    predictor.generate = generate
    return original


class TorchBackend:
    rvc_device = "cpu"  # RVC integrates fundamental phase in float64.

    def __init__(self, device="auto"):
        # The bundled models are local snapshots. Do not consult a registry or
        # load any platform-specific packages from the Windows installation.
        os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                          HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false")
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        import torch

        self.device = _select_device(torch, device)
        self.name = "torch-" + self.device
        self._torch = torch
        self._lock = threading.Lock()
        base = ROOT / "hq" / "base_model"
        reference = ROOT / "hq" / "voice_lock.safetensors"
        for asset in (base / "model.safetensors", base / "speech_tokenizer/model.safetensors",
                      reference):
            if not asset.is_file():
                raise FileNotFoundError(f"Missing {asset}. Run voice/restore_models.py.")
        with reference.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != REFERENCE_SHA:
                raise ValueError("Speaker reference differs from the original fixed voice")

        # The existing RVC source uses 'from main import Neighbours'. Keep
        # rvc ahead of hq and limit this search path to our own source trees.
        for path in (ROOT / "hq", ROOT / "rvc"):
            if str(path) in sys.path:
                sys.path.remove(str(path))
            sys.path.insert(0, str(path))
        from qwen_tts import Qwen3TTSModel
        from locked_voice import Speaker
        from hifi import Converter
        from stream_voice import Pipeline

        threads = min(4 if self.device == "mps" else 5, os.cpu_count() or 4)
        torch.set_num_threads(threads)
        self.model = Qwen3TTSModel.from_pretrained(
            str(base), device_map=self.device,
            dtype=torch.float16 if self.device == "mps" else torch.float32,
            attn_implementation="sdpa", local_files_only=True, use_safetensors=True,
        )
        self.anchor = Speaker(self.model)
        self._original = _install_code_loop(self.model.model.talker)
        self.convert = Converter()
        torch.set_num_threads(threads)
        self.pipeline = Pipeline(self)

    def synth(self, text, emit, cancelled):
        """Emit one utterance synchronously. Cancellation leaves no pending callbacks."""
        from stream_voice import Utterance

        if cancelled():
            return

        class LiveUtterance(Utterance):
            def convert(self, data, final):
                if not cancelled():
                    return super().convert(data, final)

        def publish(audio):
            if not cancelled():
                emit(np.ascontiguousarray(audio, dtype=np.float32))

        with self._lock, self._torch.inference_mode():
            if cancelled():
                return
            statement = spoken(text)
            self._torch.manual_seed(SEED)
            phrase = LiveUtterance(self.pipeline, mood(statement), publish,
                                   time.perf_counter(), SEED)

            def check_cancel(module, args):
                if cancelled():
                    raise _Cancelled

            def collect(module, args, output):
                # Check every codec frame, including prefill, independently of
                # the intermittent decode schedule and its error fallback.
                check_cancel(module, args)
                if phrase.jobs:
                    job = phrase.jobs[-1]
                    if job.done():
                        job.result()
                    elif len(phrase.codes) + 1 >= phrase.next:
                        # Preserve every codec ID, but defer decoding the next
                        # prefix until the single RVC worker catches up.
                        phrase.next = len(phrase.codes) + 2
                phrase.collect(module, args, output)

            talker = self.model.model.talker
            hook = talker.register_forward_hook(collect)
            interrupt = talker.code_predictor.register_forward_pre_hook(check_cancel)
            try:
                waves, sr = self.anchor.generate(statement)
                if not cancelled():
                    last = phrase.finish(waves[0], sr)
                    if last is not None:
                        publish(last)
            except _Cancelled:
                pass
            finally:
                hook.remove()
                interrupt.remove()
                # No worker from a retired utterance may publish into a new
                # one or consume that utterance's private RVC random stream.
                for job in phrase.jobs:
                    job.cancel()
                wait(phrase.jobs)

    def close(self):
        with self._lock:
            if self._original is not None:
                self.model.model.talker.code_predictor.generate = self._original
                self._original = None
            self.pipeline.worker.shutdown(wait=True, cancel_futures=True)
            self.pipeline.pitch.shutdown(wait=True, cancel_futures=True)
