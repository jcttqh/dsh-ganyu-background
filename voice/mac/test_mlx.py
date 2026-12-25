"""Offline adapter, conversion timing, cancellation and input tests (no Metal)."""
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock
import unittest

import numpy as np

from app import measure
from mlx_backend import _LockedICL, _Cancelled, load_streaming_model, reference
from voice_common import sentences


class FakeModel:
    def __init__(self):
        self.tokenizer = Obj(encode=lambda s: list(range(len(s))))
        self.speaker_encoder = object()
        self.config = Obj(talker_config=Obj(codec_eos_token_id=2150))
        self.decoder = Obj(reset_streaming_state=Mock(), streaming_step=Mock())

    def load_speech_tokenizer(self, tokenizer):
        self.speech_tokenizer = tokenizer

    def _sample_token(self, logits, **kw):
        return kw

    def _prepare_icl_generation_inputs(self, ref_text, ref_audio):
        codes, ids = self._icl_cache[(ref_text, (ref_audio.size, float(ref_audio.sum())))]
        return self.extract_speaker_embedding(ref_audio), ids, None, codes

    def _generate_icl(self, **kw):
        self._prepare_icl_generation_inputs(ref_text=kw["ref_text"], ref_audio=kw["ref_audio"])
        self._sample_token(None, suppress_tokens=[999])
        yield Obj(sample_rate=24000, samples=7680, audio=np.ones(7680))


class AppleAdapterTests(unittest.TestCase):
    def setUp(self):
        self.base = FakeModel()
        self.base.load_speech_tokenizer(Obj(decoder=self.base.decoder))
        self.codes = np.zeros((1, 16, 65))
        self.voice = np.arange(2048)[None, :]
        self.mx = Obj(zeros=np.zeros, float32=np.float32, array=np.array, random=Obj(seed=Mock()))
        self.icl = _LockedICL(self.base, self.mx, self.codes, self.voice, "你好。")

    def test_locked_anchor(self):
        voice, ids, _, codes = self.icl._prepare_icl_generation_inputs(
            ref_text="你好。", ref_audio=self.icl.key_audio)
        self.assertIs(voice, self.voice)
        self.assertIs(codes, self.codes)
        self.assertEqual(ids.shape[0], 1)
        self.assertTrue(ids.size)

    def test_saved_speaker(self):
        import importlib.util
        if not all(importlib.util.find_spec(p) for p in ("torch", "safetensors")):
            self.skipTest("install the project requirements for this check")
        codes, voice, text = reference(Path(__file__).resolve().parents[1]/"hq"/"voice_lock.safetensors")
        self.assertEqual(codes.shape[:2], (1, 16))
        self.assertEqual(voice.shape, (1, 2048))
        self.assertTrue(text)

    def test_sampler(self):
        bad = [2048]
        first = self.icl._sample_token(None, suppress_tokens=bad)
        third = self.icl._sample_token(None, suppress_tokens=bad, generated_tokens=[6, 5])
        self.assertEqual(first["suppress_tokens"], [2048, 2150])
        self.assertEqual(third["suppress_tokens"], [2048])
        self.assertEqual(self.icl._sample_token(None)["top_k"], 48)

    def test_stream_cancel(self):
        with self.assertRaises(_Cancelled):
            list(self.icl.chunks("早安。", lambda: True))
        [piece] = list(self.icl.chunks("早安。", lambda: False))
        self.assertEqual(piece.dtype, np.float32)
        self.assertEqual(self.base.decoder.reset_streaming_state.call_count, 2)

    def test_uncompiled_decoder(self):
        original = FakeModel.load_speech_tokenizer
        def load(_):
            m = FakeModel()
            m.load_speech_tokenizer(Obj(decoder=m.decoder))
            m.speech_tokenizer.decoder = lambda x: None
            return m
        model = load_streaming_model(load, FakeModel, None)
        self.assertIs(model.speech_tokenizer.decoder, model.decoder)
        self.assertIs(original, FakeModel.load_speech_tokenizer)
        with self.assertRaises(ValueError):
            load_streaming_model(Mock(side_effect=ValueError), FakeModel, None)
        self.assertIs(original, FakeModel.load_speech_tokenizer)

    def test_benchmark(self):
        engine = Obj(synth=lambda _, emit, stop: [emit(np.ones(8000)) for _ in range(3)])
        self.assertIn("音频 0.60 s", measure(engine, "你好。"))
        engine.synth = lambda _, emit, stop: emit(np.zeros(8000))
        with self.assertRaises(ValueError):
            measure(engine, "你好。")

    def test_clean_text(self):
        text = "今天好呀。\n~~~sh\ncommand\n~~~\n<analysis>private</analysis>\n看[这里](https://example.org)。"
        self.assertEqual("".join(sentences(text)), "今天好呀。看这里。")
        self.assertEqual(sentences("password = do_not_read"), [])
        self.assertLessEqual(len(sentences("甘雨"*140)[0]), 29)


if __name__ == "__main__":
    unittest.main()
