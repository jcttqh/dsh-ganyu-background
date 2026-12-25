"""Whole-phrase, output-only AVFoundation playback for Mac."""

from collections import deque
import io
import math
import threading
import time
import wave

import numpy as np
import soxr


_RATE = 40_000
_GAIN = 0.32
_PEAK = 0.38
_FADE = 0.006


def _mono(samples):
    with np.errstate(over="ignore", invalid="ignore"):
        x = np.array(samples, dtype=np.float32, order="C", copy=True)
    if x.ndim != 1 or (x.size and not np.max(np.abs(x)) <= 1.0):
        raise ValueError("Expected finite normalized mono samples in [-1, 1]")
    return x


def _level(samples):
    # A single linear scale avoids clipping or compressing individual peaks.
    # Check the device-rate samples too: resampling can overshoot full scale.
    if not samples.size:
        return samples
    peak = float(np.max(np.abs(samples)))
    if not math.isfinite(peak):
        raise ValueError("Non-finite resampler output")
    gain = min(_GAIN, _PEAK / peak) if peak else _GAIN
    return np.ascontiguousarray(samples * np.float32(gain), dtype=np.float32)


def _ramp(n):
    return (0.5 - 0.5 * np.cos(np.linspace(0, np.pi, n))).astype(np.float32)


def prepare_sentence(samples, rate=48000):
    """40 kHz mono -> protected mono float32 PCM at the requested device rate.

    Each sentence is self-contained. Never carry filter delay over a pause or
    feed this already attenuated signal through the player a second time.
    """
    if not 8000 <= rate <= 192000:
        raise ValueError("Unsupported device rate")
    x = _mono(samples)
    if not x.size:
        return x
    y = _level(x if rate == _RATE else soxr.resample(x, _RATE, rate, quality="HQ"))
    n = min(round(rate * _FADE), len(y) // 2)
    if n < 2:
        y.fill(0)
    else:
        ramp = _ramp(n)
        y[:n] *= ramp
        y[-n:] *= ramp[::-1]
    return y


def encode_sentence(samples):
    """Validate before any device access. Share the exact WAV path with the silent check."""
    x = _mono(samples)
    if len(x) < _RATE // 50 or np.max(np.abs(x)) < .0001:
        raise ValueError("没有有效语音")
    # Backstops for corrupt buffers, abrupt full-scale steps and sustained overload.
    delta = np.diff(x)
    if (abs(float(x.mean())) > .08 or np.max(np.abs(delta)) > .90
            or np.max(np.abs(np.diff(delta))) > 1.20):
        raise ValueError("异常直流偏移或瞬时跳变")
    windows = np.lib.stride_tricks.sliding_window_view(x, 800)[::400]
    if np.max(np.mean(windows * windows, axis=1)) > .80**2:
        raise ValueError("局部电平异常")
    y = prepare_sentence(x, 48000)
    if not np.isfinite(y).all() or np.max(np.abs(y)) > _PEAK + 1e-6:
        raise ValueError("输出电平异常")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as writer:
        writer.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        writer.writeframes(np.rint(y * 32767).astype("<i2").tobytes())
    return x, buf.getvalue()


def native_player(data):
    """Construct only. A silent diagnostic must never call prepareToPlay or play."""
    from Foundation import NSData
    from AVFoundation import AVAudioPlayer
    blob = NSData.dataWithBytes_length_(data, len(data))
    player, error = AVAudioPlayer.alloc().initWithData_error_(blob, None)
    if player is None or error is not None:
        raise RuntimeError("Mac 无法读取语音数据")
    return player


def resting():
    return dict(mouth=0., form=0., question=False, playing=False,
                firstMs=-1, done=True)


class AudioOut:
    """The UI owns the native player. Workers only enqueue complete PCM WAVs.

    Playback runs entirely in AVFoundation, independent of the Python GIL,
    inference time and UI timer. Never join live audio to a zero-padded block.
    """
    def __init__(self, *, _player=native_player, _clock=time.monotonic):
        self._player, self._clock = _player, _clock
        self._lock = threading.Lock()
        self._pending = deque()
        self._current = self._next = None
        self._generation = 0
        self._closed = self._open = self._finished = False
        self._first = -1

    def begin(self):
        if self._closed:
            raise RuntimeError("AudioOut is closed")
        self.stop()
        with self._lock:
            self._started = self._clock()
            self._first = -1
            self._generation += 1
            self._open, self._finished = True, False
            return self._generation

    def _accept(self, generation):
        return self._open and not self._finished and generation == self._generation

    def push(self, samples, question=False, *, generation):
        with self._lock:
            if not self._accept(generation):
                return False
        x, data = encode_sentence(samples)
        with self._lock:
            if not self._accept(generation):
                return False
            self._pending.append((x, data, bool(question)))
            return True

    def finish(self, *, generation):
        with self._lock:
            if not self._accept(generation):
                return False
            self._finished = True
            return True

    def stop(self):
        with self._lock:
            self._open = False
            self._pending.clear()
        if self._next is not None:
            staged = self._next[0]
            self._next = None
            staged.stop()
        if self._current is not None:
            player = self._current[0]
            self._current = None
            try:
                if player.isPlaying():
                    player.setVolume_fadeDuration_(0., .012)
                    time.sleep(.018)
            finally:
                player.stop()

    def close(self):
        self._closed = True
        self.stop()

    def _measure(self, samples, index, now):
        # The original unattenuated 40 kHz track keeps mouth movement independent
        # of playback level. Match the 5 ms look-back and 40 ms analysis window.
        left = max(0, index - _RATE // 200)
        x = samples[left:left + _RATE // 25]
        power = float(x @ x)
        diff = np.diff(x)
        rms = math.sqrt(power / max(1, len(x))) * 32768
        opening = min(1.0, math.sqrt(max(0, rms - 105) / 4800))
        brightness = math.sqrt(float(diff @ diff) / max(1 / 32768**2, power)) * _RATE / 16000
        shape = max(-1.0, min(1.0, (brightness - 0.39) * 2.2)) * min(1.0, opening * 2)
        dt = 1 if self.last_pose is None else max(0, (now - self.last_pose) / 0.025)
        self.last_pose = now
        self.mouth += (opening - self.mouth) * (1 - (0.28 if opening > self.mouth else 0.52)**dt)
        self.form += (shape - self.form) * (1 - 0.62**dt)

    def pose(self):
        state = resting()
        if not self._open:
            return state
        if self._current is not None and not self._current[0].isPlaying():
            self._current = None
        # Stage at most one native player while the previous one is audible.
        # prepareToPlay allocates buffers but must never start a second voice.
        if self._next is None:
            with self._lock:
                item = self._pending.popleft() if self._pending else None
                finished = self._finished
            if item is not None:
                x, data, question = item
                player = self._player(data)
                self._next = (player, x, question)
                if not player.prepareToPlay():
                    raise RuntimeError("Mac 无法准备语音")
            elif self._current is None:
                state.update(firstMs=self._first, done=finished)
                return state
        if self._current is None:
            self._current, self._next = self._next, None
            if not self._current[0].play():
                raise RuntimeError("Mac 无法开始播放")
            if self._first < 0:
                self._first = max(0, round((self._clock() - self._started)*1000))
            self.last_pose = None
            self.mouth = self.form = 0.
        player, x, question = self._current
        index = min(len(x) - 1, max(0, int(player.currentTime() * _RATE)))
        self._measure(x, index, self._clock())
        state.update(firstMs=self._first, done=False, playing=True,
                     mouth=self.mouth, form=self.form, question=question)
        return state
