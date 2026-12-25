"""Offline ICL decoding, whole-phrase conversion and cancellation tests."""
from pathlib import Path
import sys
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch
import unittest

import numpy as np

from app import measure
from mlx_backend import MLXBackend, SEED, _LockedICL, _Cancelled, load_icl_model, reference
from voice_common import sentences


class FakeModel:
    def __init__(self):
        self.tokenizer = Obj(encode=lambda s: list(range(len(s))))
        self.speaker_encoder = object()
        self.config = Obj(talker_config=Obj(codec_eos_token_id=2150))
        self.decoder = Obj(chunked_decode=Mock())
        self.results = [Obj(sample_rate=24000, token_count=4, samples=7680,
                            audio=np.linspace(-.4, .4, 7680))]

    def load_speech_tokenizer(self, tokenizer):
        self.speech_tokenizer = tokenizer

    def _sample_token(self, logits, **kw):
        return kw

    def _prepare_icl_generation_inputs(self, ref_text, ref_audio):
        codes, ids = self._icl_cache[(ref_text, (ref_audio.size, float(ref_audio.sum())))]
        return self.extract_speaker_embedding(ref_audio), ids, None, codes

    def _generate_icl(self, **kw):
        if kw["stream"]:
            raise AssertionError("Expected a complete ICL decode")
        self._prepare_icl_generation_inputs(ref_text=kw["ref_text"], ref_audio=kw["ref_audio"])
        self._sample_token(None, suppress_tokens=[999])
        yield from self.results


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

    def test_cancel_then_generate(self):
        with self.assertRaises(_Cancelled):
            self.icl.generate("早安。", Mock(side_effect=[False, True]))
        audio = self.icl.generate("早安。", lambda: False)
        self.assertEqual(audio.dtype, np.float32)
        np.testing.assert_array_equal(audio, self.base.results[0].audio.astype(np.float32))
        self.mx.random.seed.assert_called_with(SEED)

    def test_icl_trim_rounding(self):
        result = self.base.results[0]
        original = result.audio.copy()
        result.audio = np.r_[.99, original]
        result.samples += 1
        audio = self.icl.generate("早安。", lambda: False)
        np.testing.assert_array_equal(audio, original.astype(np.float32))

    def test_invalid_decode_rejected(self):
        valid = self.base.results[0]
        untrimmed = np.r_[np.ones(self.codes.shape[2] * 1920), valid.audio]
        for label, fields in [
            ("reference retained", dict(samples=len(untrimmed), audio=untrimmed)),
            ("short", dict(samples=7679, audio=valid.audio[:-1])),
            ("wrong rate", dict(sample_rate=48000)),
            ("bad shape", dict(audio=valid.audio[None, :])),
            ("non-finite", dict(audio=valid.audio * np.nan)),
            ("bad count", dict(token_count=0)),
        ]:
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.base.results = [Obj(**(vars(valid) | fields))]
                self.icl.generate("早安。", lambda: False)
        for invalid in ([], [valid, valid]):
            with self.assertRaises(ValueError):
                self.base.results = invalid
                self.icl.generate("早安。", lambda: False)

    def test_single_rvc_pass_and_cancel(self):
        backend = MLXBackend.__new__(MLXBackend)
        backend.guide = self.icl
        backend.pipeline = Obj()
        converted = np.arange(10, dtype=np.float64)[::2] / 10
        job = Obj(finish=Mock(return_value=converted))
        factory = Mock(return_value=job)
        output = []
        with patch.dict(sys.modules, stream_voice=Obj(Utterance=factory)):
            backend.synth("你好", output.append, lambda: False)
            job.finish.assert_called_once()
            guide, rate = job.finish.call_args.args
            self.assertEqual((len(guide), rate), (7680, 24000))
            self.assertEqual(factory.call_args.args[1], "warm")
            self.assertEqual(factory.call_args.args[-1], SEED)
            self.assertEqual(len(output), 1)
            np.testing.assert_array_equal(output[0], converted.astype(np.float32))
            self.assertTrue(output[0].flags.c_contiguous)
            output.clear()
            backend.synth("你好", output.append, lambda: True)
            backend.synth("你好", output.append, lambda: job.finish.call_count > 1)
            self.assertEqual(job.finish.call_count, 2)
            self.assertFalse(output)

    def test_uncompiled_decoder(self):
        original = FakeModel.load_speech_tokenizer
        def load(_):
            m = FakeModel()
            m.load_speech_tokenizer(Obj(decoder=m.decoder))
            m.speech_tokenizer.decoder = lambda x: None
            return m
        model = load_icl_model(load, FakeModel, None)
        self.assertIs(model.speech_tokenizer.decoder, model.decoder)
        self.assertIs(original, FakeModel.load_speech_tokenizer)
        with self.assertRaises(ValueError):
            load_icl_model(Mock(side_effect=ValueError), FakeModel, None)
        self.assertIs(original, FakeModel.load_speech_tokenizer)

    def test_benchmark(self):
        engine = Obj(synth=lambda _, emit, stop: emit(.4 * np.sin(np.arange(24000) * .04)))
        self.assertIn("音频 0.60 s", measure(engine, "你好。"))
        engine.synth = lambda _, emit, stop: emit(np.zeros(8000))
        with self.assertRaises(ValueError):
            measure(engine, "你好。")

    def test_clean_text(self):
        text = "今天好呀。\n~~~sh\ncommand\n~~~\n<analysis>private</analysis>\n看[这里](https://example.org)。"
        self.assertEqual("".join(sentences(text)), "今天好呀。看这里。")
        self.assertEqual(sentences("password = do_not_read"), [])
        self.assertLessEqual(len(sentences("甘雨"*140)[0]), 29)
        text = "我先帮你看一下，剩下的事情我们可以慢慢来。"
        self.assertEqual(sentences(text), ["我先帮你看一下，", "剩下的事情我们可以慢慢来。"])
        self.assertEqual(sentences("这次是 12,345 个字符的例子。"), ["这次是 12,345 个字符的例子。"])


if __name__ == "__main__":
    unittest.main()
