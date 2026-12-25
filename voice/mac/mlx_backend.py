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

    def generate(self, text, cancelled):
        """Return one decoded 24 kHz phrase with the reference already removed."""
        if cancelled():
            raise _Cancelled()
        self.cancelled = cancelled
        limit = min(495, max(65, 6 * len(text) + 42))
        audio = gen = None
        try:
            self.mx.random.seed(SEED)
            gen = type(self.base)._generate_icl(
                self, text=text, ref_audio=self.key_audio, ref_text=self.text,
                language="chinese", temperature=.78, top_k=45, top_p=.96, repetition_penalty=1.06,
                max_tokens=limit, stream=False, verbose=False)
            for result in gen:
                if cancelled():
                    raise _Cancelled()
                if audio is not None:
                    raise ValueError("Unexpected extra Qwen audio")
                if result.sample_rate != 24000:
                    raise ValueError("Invalid guide rate")
                if not 2 <= result.token_count <= limit:
                    raise ValueError("Invalid guide token count")
                # mlx-audio 0.6.13 trims the ICL prefix proportionally. Its
                # integer truncation can leave one extra sample at the front.
                expected = result.token_count * 1920
                if (result.samples not in (expected, expected + 1)
                        or result.audio.shape != (result.samples,)):
                    raise ValueError("Invalid guide length after reference trim")
                audio = np.array(result.audio[-expected:].astype(self.mx.float32),
                                 dtype=np.float32, copy=True)
                if not np.isfinite(audio).all():
                    raise ValueError("Non-finite guide audio")
            if audio is None:
                raise ValueError("Qwen produced no audio")
            return audio
        finally:
            self.cancelled = lambda: False
            if gen is not None:
                gen.close()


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


def load_icl_model(loader, model_class, path):
    # mlx-audio 0.6.13 compiles the decoder's __call__ after attaching the
    # speech tokenizer. Full ICL decoding calls the module's chunked_decode.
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
            or len(raw) != 1 or not callable(getattr(raw[0], "chunked_decode", None))):
        raise RuntimeError("MLX requires the complete Base model and audio decoder")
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
        model = load_icl_model(load_model, Model, MODEL)
        self.guide = _LockedICL(model, mx, mx.array(codes), mx.array(voice), text)
        # The shared converter does not call a torch talker for MLX PCM input.
        self.model = SimpleNamespace(model=None)
        self.anchor = SimpleNamespace(pitch_lock=True)
        self.convert = Converter()
        torch.set_num_threads(min(4, os.cpu_count() or 4))
        self.pipeline = Pipeline(self)

    def _prepare(self, text, cancelled):
        if cancelled():
            return None
        from stream_voice import Utterance
        start = time.perf_counter()
        phrase = spoken(text)
        try:
            guide = self.guide.generate(phrase, cancelled)
        except _Cancelled:
            return None
        if cancelled():
            return None
        job = Utterance(self.pipeline, mood(phrase), lambda _: None, start, SEED)
        return job, guide

    def synth(self, text, emit, cancelled):
        prepared = self._prepare(text, cancelled)
        if prepared is not None:
            job, guide = prepared
            audio = job.finish(guide, 24000)
            if not cancelled():
                emit(np.ascontiguousarray(audio, dtype=np.float32))

    def synth_many(self, parts, emit, cancelled):
        """Run MLX on its original thread while one whole phrase converts on CPU."""
        pending = None

        def drain():
            nonlocal pending
            if pending is not None:
                future, pending = pending, None
                future.result()

        def should_stop():
            # Propagate a converter / output fault at the next token boundary.
            if pending is not None and pending.done():
                drain()
            return cancelled()

        def deliver(text, job, guide):
            if cancelled():
                return
            # Already on pipeline.worker. Calling finish() here would submit
            # back to this same single-worker pool and deadlock. Each fresh
            # job has no prefixes, and _LockedICL validated the 24 kHz rate.
            audio = job.convert(guide, True)
            if not cancelled():
                emit(text, np.ascontiguousarray(audio, dtype=np.float32))

        try:
            for text in parts:
                prepared = self._prepare(text, should_stop)
                if prepared is None:
                    break
                drain()
                if cancelled():
                    break
                pending = self.pipeline.worker.submit(deliver, text, *prepared)
        finally:
            # Deliver from the worker, not from this wait. The first phrase
            # is audible even if the second one is still being generated.
            drain()
