"""Apple Silicon Qwen3-TTS Base (bf16) -> fixed speaker -> CPU RVC v2.

Pinned mlx-audio's ICL adapter stays instance-local. No reference WAV is ever
played, no raw guide fallback, no retraining, no network in the worker.
"""
import hashlib
import os
import sys
import time
from types import SimpleNamespace

import numpy as np
from voice_common import ROOT, mood, spoken

MODEL = ROOT / "hq" / "mlx_base"
SEED = 446


class _Cancelled(Exception):
    pass


class _LockedICL:
    """Bound facade for mlx-audio 0.6.13's single-speaker ICL generation path.

    Its cache key uses (ref_text,(wave.size,wave.sum())). A private sentinel
    points to *real* saved codes and the paired speaker vector. Changing the
    library without checking this API must fail rather than synthesize silence.
    """
    def __init__(self, model, mx, codes, voice, text):
        self.base = model
        self.mx = mx
        self.text = text
        self.codes = codes
        self.voice = voice
        self.key_audio = mx.zeros((1,), dtype=mx.float32)
        tokens = model.tokenizer.encode(f"<|im_start|>assistant\n{text}<|im_end|>\n")
        self._icl_cache = {(text, (1, 0.0)): (codes, mx.array(tokens)[None, 3:-2])}
        self.cancelled = lambda: False
        self.used_voice = False

    def __getattr__(self, name):
        return getattr(self.base, name)

    def extract_speaker_embedding(self, audio):
        self.used_voice = True
        return self.voice

    def _prepare_icl_generation_inputs(self, **kwargs):
        self.used_voice = False
        out = type(self.base)._prepare_icl_generation_inputs(self, **kwargs)
        if not self.used_voice or out[-1] is not self.codes:
            raise RuntimeError("Reference injection failed, check mlx-audio version")
        return out

    def _sample_token(self, logits, **options):
        if self.cancelled():
            raise _Cancelled()
        if "suppress_tokens" not in options:  # residual codebooks, match the Windows subtalker
            options.update(temperature=.86, top_k=48, top_p=.98)
        else:
            options["repetition_context_size"] = 495
            if len(options.get("generated_tokens") or ()) < 2:
                options["suppress_tokens"] = [*options["suppress_tokens"],
                                               self.config.talker_config.codec_eos_token_id]
        return self.base._sample_token(logits, **options)

    def chunks(self, text, cancelled):
        self.cancelled = cancelled
        self.mx.random.seed(SEED)
        gen = type(self.base)._generate_icl(
            self, text=text, ref_audio=self.key_audio, ref_text=self.text,
            language="chinese", temperature=.78, top_k=45, top_p=.96, repetition_penalty=1.06,
            max_tokens=min(495, max(65, 6 * len(text) + 42)), stream=True,
            streaming_interval=.32, streaming_context_size=25, verbose=False)
        try:
            for result in gen:
                if cancelled():
                    raise _Cancelled()
                if result.sample_rate != 24000:
                    raise ValueError("Invalid guide rate")
                if result.samples:
                    yield np.array(result.audio.astype(self.mx.float32), dtype=np.float32, copy=True).reshape(-1)
        finally:
            gen.close()
            self.speech_tokenizer.decoder.reset_streaming_state()
            self.cancelled = lambda: False


def reference(path):
    from safetensors import safe_open
    if hashlib.sha256(path.read_bytes()).hexdigest() != "5615121009dd646282673e906ad8307e38dc4a9f2ca06d32be06e247680686bc":
        raise ValueError("Speaker reference differs from the original fixed voice")
    with safe_open(str(path), framework="pt", device="cpu") as f:
        codes = f.get_tensor("codes").int().numpy()
        voice = f.get_tensor("voice").float().numpy()
        text = f.metadata()["transcript"]
    if (voice.shape != (2048,) or not np.isfinite(voice).all() or codes.ndim != 2
            or codes.shape[1] != 16 or not 20 <= len(codes) <= 160 or codes.min() < 0
            or codes.max() >= 2048 or not 1 <= len(text) <= 160):
        raise ValueError("Invalid speaker reference")
    return np.ascontiguousarray(codes.T[None, :, :]), voice[None, :], text


def load_streaming_model(loader, model_class, path):
    # mlx-audio 0.6.13 compiles the decoder's __call__ after attaching the
    # speech tokenizer. Streaming needs the original module and its KV state.
    # Only the single startup thread loads a model. Leave mx.compile alone.
    original = model_class.load_speech_tokenizer
    raw = []

    def attach(instance, tokenizer):
        raw.append(tokenizer.decoder)
        return original(instance, tokenizer)

    try:
        model_class.load_speech_tokenizer = attach
        model = loader(path)
    finally:
        model_class.load_speech_tokenizer = original
    if (model.tokenizer is None or model.speech_tokenizer is None or model.speaker_encoder is None
            or len(raw) != 1 or not callable(getattr(raw[0], "streaming_step", None))
            or not callable(getattr(raw[0], "reset_streaming_state", None))):
        raise RuntimeError("MLX requires the complete Base model and streaming decoder")
    model.speech_tokenizer.decoder = raw[0]
    return model


class MLXBackend:
    name = "mlx-bf16"
    rvc_device = "cpu"

    def __init__(self):
        os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                          TOKENIZERS_PARALLELISM="false", DO_NOT_TRACK="1")
        from importlib.metadata import version
        if version("mlx-audio") != "0.6.13":
            raise RuntimeError("Reinstall the pinned MLX environment")
        import mlx.core as mx
        from mlx_audio.tts.utils import load_model
        from mlx_audio.tts.models.qwen3_tts import Model
        import torch
        if (not (MODEL / "model.safetensors").is_file()
                or (MODEL / "speech_tokenizer/model.safetensors").stat().st_size != 682293092):
            raise FileNotFoundError("Run prepare_models.py --fetch before starting")
        sys.path[:0] = [str(ROOT / "rvc"), str(ROOT / "hq")]
        from hifi import Converter
        from stream_voice import Pipeline
        codes, voice, text = reference(ROOT / "hq" / "voice_lock.safetensors")
        model = load_streaming_model(load_model, Model, MODEL)
        self.guide = _LockedICL(model, mx, mx.array(codes), mx.array(voice), text)
        # The shared converter does not call a torch talker for MLX PCM input.
        self.model = SimpleNamespace(model=None)
        self.anchor = SimpleNamespace(pitch_lock=True)
        self.convert = Converter()
        torch.set_num_threads(min(4, os.cpu_count() or 4))
        self.pipeline = Pipeline(self)

    def synth(self, text, emit, cancelled):
        if cancelled():
            return
        from stream_voice import Utterance
        start = time.perf_counter()
        phrase = spoken(text)
        job = Utterance(self.pipeline, mood(phrase),
                        lambda samples: None if cancelled() else emit(samples), start, SEED)
        pieces = []
        frames, next_cut = 0, 12
        chunks = self.guide.chunks(phrase, cancelled)

        def retire_queued():
            # One worker, at most one waiting prefix. The final conversion
            # or a newer prefix covers all samples in an unstarted job.
            if job.jobs and job.jobs[-1].cancel():
                job.jobs.pop()

        try:
            for audio in chunks:
                pieces.append(audio)
                frames += len(audio) / 1920
                if frames < next_cut:
                    continue
                while job.jobs and job.jobs[0].done():
                    job.jobs.pop(0).result()
                if len(job.jobs) >= 2:
                    retire_queued()
                prefix = np.concatenate(pieces)
                job.jobs.append(self.pipeline.worker.submit(job.convert, prefix, False))
                # Submit before the current block finishes to avoid waiting
                # another MLX decoder interval while the CPU worker is idle.
                next_cut = frames + (8 if frames == 12 else 12)
            retire_queued()
            if not cancelled():
                if not pieces:
                    raise ValueError("Qwen produced no audio")
                last = job.finish(np.concatenate(pieces), 24000)
                if not cancelled():
                    emit(last)
        except _Cancelled:
            pass
        finally:
            chunks.close()
            retire_queued()
            job.drain()
