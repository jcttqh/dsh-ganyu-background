"""No device or player frameworks are used by these tests."""
import io
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

from app import measure
from audio_out import AudioOut, encode_sentence, prepare_sentence, native_player


def tone(hz=250, count=8000, gain=.4):
    return (gain*np.sin(np.arange(count)*2*np.pi*hz/40000)).astype(np.float32)


def wav_pcm(data):
    with wave.open(io.BytesIO(data)) as fp:
        assert fp.getnchannels() == 1 and fp.getsampwidth() == 2 and fp.getframerate() == 48000
        return np.frombuffer(fp.readframes(fp.getnframes()), dtype="<i2").astype(float) / 32768


class WaveTests(unittest.TestCase):
    def test_malformed_refused(self):
        for x in ([], [1], np.zeros(8000), np.full(8000, .2), np.ones((200, 2)),
                  tone(gain=1.5), np.r_[tone(), -1, 1, tone()], np.r_[tone(), .8, tone()],
                  np.tile(np.repeat([.94, -.94], 400), 3)):
            with self.assertRaises(ValueError):
                encode_sentence(x)
        for bad in (np.nan, np.inf, -np.inf, 6., -1.1):
            x = tone()
            x[505] = bad
            with self.assertRaises(ValueError):
                encode_sentence(x)

    def test_peak_cap_ramps_and_resampling(self):
        for rate in (40000, 44100, 48000):
            y = prepare_sentence(tone(gain=1.), rate)
            self.assertEqual(len(y), rate // 5)
            self.assertTrue(np.isfinite(y).all())
            self.assertAlmostEqual(float(np.max(np.abs(y))), .32, delta=.002)
            self.assertEqual((y[0], y[-1]), (0., 0.))
        with patch("audio_out.soxr.resample", return_value=tone(gain=2.)):
            self.assertAlmostEqual(float(np.abs(prepare_sentence(tone())).max()), .38, delta=1e-6)

    def test_no_step_on_starvation_or_resumption(self):
        # Abrupt edges at opposite peaks with arbitrary waits between buffers.
        a = tone(200)
        a = np.roll(a, 50)
        for wait in (0, 1, 5000):
            first = wav_pcm(encode_sentence(a)[1])
            second = wav_pcm(encode_sentence(-a)[1])
            joined = np.r_[first, np.zeros(wait), second]
            self.assertEqual(len(first), 9600)
            self.assertEqual((first[-1], second[0]), (0., 0.))
            self.assertLess(np.max(np.abs(np.diff(joined))), .004)
            np.testing.assert_array_equal(second, -first)

    def test_benchmark_never_plays(self):
        player = Mock()
        player.duration.return_value = .2
        player.isPlaying.return_value = False
        decoder = Mock(return_value=player)
        engine = SimpleNamespace(synth=lambda _, emit, cancel: emit(tone()))
        self.assertIn('dBFS', measure(engine, "测试。", decoder=decoder))
        decoder.assert_called_once()
        player.prepareToPlay.assert_not_called()
        player.play.assert_not_called()
        engine.synth = lambda _, emit, cancel: [emit(tone()) for _ in range(2)]
        with self.assertRaises(ValueError):
            measure(engine, "测试。", decoder=decoder)

    def test_bridge(self):
        foundation, av = Mock(), Mock()
        init = av.AVAudioPlayer.alloc().initWithData_error_
        player = Mock()
        init.return_value = (player, None)
        with patch.dict("sys.modules", {"Foundation": foundation, "AVFoundation": av}):
            self.assertIs(native_player(b"abcd"), player)
            foundation.NSData.dataWithBytes_length_.assert_called_with(b"abcd", 4)
            init.return_value = (None, object())
            with self.assertRaises(RuntimeError):
                native_player(b"bad")


class OutputTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.
        self.players = []

        def decode(data):
            player = Mock()
            player.currentTime.return_value = .01
            player.isPlaying.return_value = True
            player.data = data
            self.players.append(player)
            return player

        self.p = AudioOut(_clock=lambda: self.now, _player=decode)
        self.addCleanup(self.p.close)
        self.turn = self.p.begin()

    def test_waiting_does_not_open_device(self):
        self.assertFalse(self.p.pose()["done"])
        self.assertEqual(self.players, [])
        with self.assertRaises(ValueError):
            self.p.push(np.full(1200, np.nan), generation=self.turn)
        self.p.finish(generation=self.turn)
        self.assertTrue(self.p.pose()["done"])
        self.assertEqual(self.players, [])

    def test_queue_and_playback_clock(self):
        p, gen = self.p, self.turn
        first = tone()
        first[4200:] = 0
        p.push(first, generation=gen)
        first.fill(0)
        self.now += .35
        frame = p.pose()
        self.assertEqual(frame["firstMs"], 350)
        self.assertGreater(frame["mouth"], .6)
        self.assertLess(frame["form"], -.1)
        self.assertFalse(frame["question"])
        self.assertGreater(np.abs(wav_pcm(self.players[0].data)).max(), .1)
        self.now += 5  # Delayed UI timers do not advance the playback position.
        self.assertGreater(p.pose()["mouth"], .6)
        self.players[0].currentTime.return_value = .15
        self.now += .15
        self.assertLess(p.pose()["mouth"], .04)
        self.players[0].isPlaying.return_value = False
        self.assertFalse(p.pose()["playing"])
        self.assertFalse(p.pose()["done"])
        self.assertEqual(p.pose()["mouth"], 0)
        p.push(tone(4000), question=True, generation=gen)
        p.finish(generation=gen)
        self.assertFalse(p.push(tone(), generation=gen))
        self.assertTrue(p.pose()["question"])
        self.assertGreater(p.pose()["form"], .1)
        self.assertEqual(len(self.players), 2)
        for player in self.players:
            player.play.assert_called_once()
        self.players[1].isPlaying.return_value = False
        self.assertTrue(p.pose()["done"])
        self.assertEqual(p.pose()["firstMs"], 350)

    def test_prepares_next_but_never_speaks_over_current(self):
        p = self.p
        for _ in range(3):
            p.push(tone(), generation=self.turn)
        p.finish(generation=self.turn)
        for _ in range(4):
            self.assertTrue(p.pose()["playing"])
        self.assertEqual(len(self.players), 2)
        first, second = self.players
        first.play.assert_called_once()
        second.prepareToPlay.assert_called_once()
        second.play.assert_not_called()
        first.isPlaying.return_value = False
        self.assertTrue(p.pose()["playing"])
        second.play.assert_called_once()
        second.prepareToPlay.assert_called_once()

    @patch("audio_out.time.sleep")
    def test_preemption_discards_unplayed_buffers(self, sleep):
        p = self.p
        for _ in range(2):
            p.push(tone(), generation=self.turn)
        p.pose()
        p.pose()
        second = p.begin()
        self.players[1].play.assert_not_called()
        self.players[1].stop.assert_called_once()
        self.players[0].setVolume_fadeDuration_.assert_called_once_with(0., .012)
        sleep.assert_called_once()
        self.players[0].stop.assert_called_once()
        self.assertFalse(p.push(tone(), generation=self.turn))
        self.assertFalse(p.finish(generation=self.turn))
        self.assertFalse(p.pose()["playing"])
        self.assertEqual(len(self.players), 2)
        self.assertTrue(p.push(tone(), generation=second))
        p.close()
        self.assertTrue(p.pose()["done"])
        self.assertEqual(len(self.players), 2)
        with self.assertRaises(RuntimeError):
            p.begin()

    def test_cancel_during_encoding(self):
        with patch("audio_out.encode_sentence", side_effect=lambda x: (self.p.stop(), b"")):
            self.assertFalse(self.p.push(tone(), generation=self.turn))
        self.assertTrue(self.p.pose()["done"])
        self.assertFalse(self.players)

    def test_no_fallback_on_native_failure(self):
        player = Mock()
        player.prepareToPlay.return_value = False
        player.isPlaying.return_value = False
        p = AudioOut(_player=lambda _: player)
        p.push(tone(), generation=p.begin())
        with self.assertRaises(RuntimeError):
            p.pose()
        p.stop()
        player.play.assert_not_called()
        self.assertTrue(p.pose()["done"])


if __name__ == "__main__":
    unittest.main()
