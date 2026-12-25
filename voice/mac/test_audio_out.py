"""Hardware-free tests for audio_out.py. No sounddevice import or audio I/O."""

from pathlib import Path
from types import SimpleNamespace
import sys
import threading
import unittest

import numpy as np
import soxr

sys.path.insert(0, str(Path(__file__).resolve().parent))
from audio_out import AudioOut


class SimDevice:
    class PortAudioError(Exception):
        pass

    class CallbackStop(Exception):
        pass

    class CallbackAbort(Exception):
        pass

    def __init__(self, rate=40000, channels=2, advertised=None):
        self.rate = rate
        self.channels = channels
        self.advertised = advertised or rate
        self.now = 12.0
        self.stream = None
        self.opens = 0

    def query_devices(self, *, kind):
        assert kind == "output"
        return {"max_output_channels": self.channels, "default_samplerate": self.advertised}

    def OutputStream(self, *, samplerate, channels, dtype, latency, blocksize, callback):
        assert dtype == "float32" and latency == "low" and blocksize == 0
        if samplerate != self.rate or channels != self.channels:
            raise self.PortAudioError()
        self.opens += 1
        self.stream = SimStream(self, callback)
        return self.stream

    def pump(self, frames=400, underflow=False):
        stream = self.stream
        assert not stream.stopped
        out = np.full((frames, self.channels), np.nan, dtype=np.float32)
        clock = self.now + 1000.0  # PortAudio and Python have different origins.
        timing = SimpleNamespace(outputBufferDacTime=clock + stream.latency, currentTime=clock)
        try:
            stream.callback(out, frames, timing, SimpleNamespace(output_underflow=underflow))
        except self.CallbackStop:
            stream.stopped = True
        self.now += frames / self.rate
        assert np.isfinite(out).all()
        if self.channels == 2:
            np.testing.assert_array_equal(out[:, 0], out[:, 1])
        return out[:, 0]


class SimStream:
    latency = 0.02

    def __init__(self, device, callback):
        self.samplerate = device.rate
        self.callback = callback
        self.stopped = True
        self.closed = False
        self.aborts = 0

    def start(self):
        assert self.stopped and not self.closed
        self.stopped = False

    def abort(self):
        self.aborts += 1
        self.stopped = True

    def close(self):
        self.closed = True


def tone(hz, count):
    return (0.19 * np.sin(np.arange(count) * (2 * np.pi * hz / 40000))).astype(np.float32)


class PlaybackTests(unittest.TestCase):
    def make(self, **options):
        device = SimDevice(**options)
        out = AudioOut(_backend=device, _clock=lambda: device.now)
        self.addCleanup(out.close)
        return out, device

    def test_empty_and_invalid(self):
        p, d = self.make()
        self.assertTrue(p.pose()["done"])
        p.begin()
        self.assertFalse(p.pose()["done"])
        self.assertEqual(p.pose()["firstMs"], -1)
        with self.assertRaises(ValueError):
            p.push(np.empty((5, 2)))
        with self.assertRaises(ValueError):
            p.push([np.nan])
        p.push([])
        p.finish()
        self.assertTrue(p.pose()["done"])
        self.assertFalse(p.push([0.3]))
        np.testing.assert_array_equal(d.pump(), 0)

    def test_device_clock_mouth_question_and_tail(self):
        p, d = self.make()
        p.begin()
        for _ in range(3):
            d.pump()
        p.push(tone(200, 4000))
        p.push(tone(4100, 4000), question=True)
        p.finish()
        d.pump()
        self.assertFalse(p.pose()["playing"])
        self.assertEqual(p.pose()["firstMs"], 50)
        for _ in range(5):
            d.pump()
        frame = p.pose()
        self.assertTrue(frame["playing"])
        self.assertFalse(frame["question"])
        self.assertGreater(frame["mouth"], 0.3)
        self.assertLess(frame["form"], -0.1)
        for _ in range(10):
            d.pump()
        frame = p.pose()
        self.assertTrue(frame["question"])
        self.assertGreater(frame["form"], 0.1)
        for _ in range(4):
            d.pump()
        self.assertTrue(d.stream.stopped)
        self.assertTrue(p.pose()["playing"])
        self.assertFalse(p.pose()["done"])
        d.now += 0.021
        self.assertTrue(p.pose()["done"])
        self.assertEqual(p.pose()["mouth"], 0.0)
        self.assertEqual(p.pose()["underruns"], 0)

    def test_rates_channels_and_contiguous_output(self):
        for rate, channels in ((40000, 2), (48000, 2), (44100, 1)):
            with self.subTest(rate=rate):
                p, d = self.make(rate=rate, channels=channels, advertised=96000)
                x = tone(577, 17853)
                p.begin()
                pieces = np.split(x.copy(), [23, 71, 1120, 7214, 8521, 14217])
                for piece in pieces:
                    p.push(piece)
                    piece.fill(0)
                p.finish()
                samples = []
                for _ in range(100):
                    if d.stream.stopped:
                        break
                    samples.append(d.pump(373))
                self.assertTrue(d.stream.stopped)
                expected = x if rate == 40000 else soxr.resample(x, 40000, rate, quality="HQ")
                actual = np.concatenate(samples)
                np.testing.assert_allclose(actual[:len(expected)], expected, atol=2e-6)
                np.testing.assert_array_equal(actual[len(expected):], 0)
                self.assertEqual(p.pose()["underruns"], 0)
                self.assertEqual(d.opens, 1)

    def test_resampling_does_not_shift_question(self):
        p, d = self.make(rate=44100)
        p.begin()
        p.push(tone(300, 4000))
        p.push(tone(300, 4000), question=True)
        p.finish()
        for _ in range(11):
            d.pump(441)
        self.assertFalse(p.pose()["question"])
        for _ in range(2):
            d.pump(441)
        self.assertTrue(p.pose()["question"])

    def test_late_producer_and_underflow(self):
        p, d = self.make()
        p.begin()
        p.push(tone(220, 400))
        d.pump()
        for _ in range(6):
            np.testing.assert_array_equal(d.pump(), 0)
        self.assertFalse(p.pose()["playing"])
        self.assertFalse(p.pose()["done"])
        p.push(tone(220, 800))
        d.pump(underflow=True)
        self.assertEqual(p.pose()["underruns"], 1)
        p.finish()
        d.pump()
        d.now += 1
        self.assertTrue(p.pose()["done"])
        self.assertEqual(p.pose()["underruns"], 1)

    def test_cancel_and_stale_generation(self):
        p, d = self.make()
        old = p.begin()
        p.push(tone(250, 7000), question=True, generation=old)
        d.pump()
        ready = threading.Event()
        outcomes = []

        def delayed():
            ready.wait(2)
            outcomes.append(p.push(tone(100, 4096), generation=old))
            outcomes.append(p.finish(generation=old))
            p.stop(generation=old)

        worker = threading.Thread(target=delayed)
        worker.start()
        new = p.begin()
        ready.set()
        worker.join(3)
        self.assertEqual(outcomes, [False, False])
        self.assertEqual(d.stream.aborts, 1)
        self.assertEqual(d.opens, 1)
        self.assertTrue(p.push(np.zeros(3200, dtype=np.float32), generation=new))
        np.testing.assert_array_equal(d.pump(), 0)
        p.stop()
        self.assertTrue(p.pose()["done"])
        self.assertFalse(p.pose()["playing"])
        self.assertFalse(p.push([0]))
        p.close()
        self.assertTrue(d.stream.closed)
        with self.assertRaises(RuntimeError):
            p.begin()

    def test_no_device(self):
        p, d = self.make(channels=0)
        with self.assertRaisesRegex(RuntimeError, "output device"):
            p.begin()
        self.assertTrue(p.pose()["done"])
        self.assertEqual(d.opens, 0)


if __name__ == "__main__":
    unittest.main()
