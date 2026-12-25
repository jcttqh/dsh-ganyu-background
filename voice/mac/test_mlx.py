"""Offline ICL decoding, whole-phrase conversion and cancellation tests."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch
import unittest

import numpy as np

from app import measure, measure_continuity
from mlx_backend import MLXBackend, SEED, _LockedICL, _Cancelled, load_icl_model, reference
from voice_common import render_reply, sentences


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

    def test_overlap_order_and_early_delivery(self):
        engine = MLXBackend.__new__(MLXBackend)
        engine.guide = Obj()
        caller = threading.get_ident()
        second_started, first_ready = threading.Event(), threading.Event()
        seen = []
        texts = ["第一句。", "第二句？", "第三句。"]

        def generate(text, cancelled):
            self.assertEqual(threading.get_ident(), caller)
            if text == texts[1]:
                second_started.set()
                # The first sentence must be delivered before this one is ready.
                self.assertTrue(first_ready.wait(2))
            return np.array([texts.index(text)])

        def convert(samples, final):
            self.assertNotEqual(threading.get_ident(), caller)
            self.assertTrue(final)
            if samples[0] == 0:
                self.assertTrue(second_started.wait(2))
            return samples

        def emit(text, pcm):
            self.assertEqual(pcm.dtype, np.float32)
            seen.append((text, pcm.item()))
            first_ready.set()

        engine.guide.generate = generate
        jobs = Mock(side_effect=lambda *_: Obj(convert=convert))
        with ThreadPoolExecutor(1) as worker, patch.dict(sys.modules, stream_voice=Obj(Utterance=jobs)):
            engine.pipeline = Obj(worker=worker)
            render_reply(engine, texts, emit, lambda: False)
        self.assertEqual(seen, list(zip(texts, range(3))))
        self.assertEqual(jobs.call_count, 3)

    def test_parallel_cancel_during_conversion_and_recovery(self):
        engine = MLXBackend.__new__(MLXBackend)
        cancelled = threading.Event()
        engine.guide = Obj(generate=lambda text, stop: np.ones(4))
        emit = Mock()

        def convert(x, final):
            cancelled.set()
            return x

        with ThreadPoolExecutor(1) as worker, patch.dict(sys.modules, stream_voice=Obj(
                Utterance=lambda *_: Obj(convert=convert))):
            engine.pipeline = Obj(worker=worker)
            render_reply(engine, ["旧一", "旧二"], emit, cancelled.is_set)
            emit.assert_not_called()
            render_reply(engine, ["新一", "新二"], emit, lambda: False)
            self.assertEqual([call.args[0] for call in emit.call_args_list], ["新一", "新二"])

    def test_earlier_conversion_failure_disables_following_phrase(self):
        engine = MLXBackend.__new__(MLXBackend)
        engine.guide = Obj(generate=lambda text, stop: np.ones(4))
        emit = Mock(side_effect=ValueError("unsafe output"))
        job = Obj(convert=lambda pcm, final: pcm)
        with ThreadPoolExecutor(1) as worker, patch.dict(sys.modules, stream_voice=Obj(
                Utterance=lambda *_: job)):
            engine.pipeline = Obj(worker=worker)
            with self.assertRaisesRegex(ValueError, "unsafe output"):
                render_reply(engine, ["一", "二", "三"], emit, lambda: False)
        emit.assert_called_once()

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

    def test_pacing(self):
        text = "今天的工作都安排好了。等我把报告送到月海亭，我们一起去城里走走吧。"
        self.assertEqual([len(x) for x in sentences(text)], [11, 11, 11])
        for phrase in ("我知道了。今天早上很冷。", "这是数字 12,345.67，后面还有一句话，然后就可以休息了。",
                       "甘雨" * 12 + "AVFoundation" + "回答" * 7 + "。", "甘雨" * 15 + "。"):
            self.assertEqual("".join(sentences(phrase)), phrase)
        self.assertTrue(any("AVFoundation" in part for part in sentences(
            "甘雨" * 12 + "AVFoundation" + "回答" * 7 + "。")))
        self.assertEqual(len(sentences("甘雨" * 15 + "。")), 1)

    def test_continuity_accounts_for_backlog_without_playback(self):
        # Each clip lasts 1 s. Clip two arrives early, and clip three is
        # 250 ms late relative to the end of both previously buffered clips.
        engine = Obj(synth=lambda _, emit, stop: emit(.4*np.sin(np.arange(40000)*.04)))
        result = measure_continuity(engine, clock=iter([0., .5, .6, 2.75]).__next__)
        self.assertIn("预计句间等待 0 / 250 ms", result)
        self.assertIn("合计 250 ms", result)


if __name__ == "__main__":
    unittest.main()
