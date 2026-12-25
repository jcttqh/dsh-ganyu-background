"""One output-only PortAudio stream for 40 kHz mono Ganyu speech."""

from collections import deque
import math
import threading
import time

import numpy as np
import soxr


_RATE = 40_000


class _Turn:
    def __init__(self, generation, started, rate):
        self.generation = generation
        self.started = started
        self.rate = rate
        self.converter = None if rate == _RATE else soxr.ResampleStream(
            _RATE, rate, 1, dtype="float32", quality="HQ")
        self.source = deque()
        self.source_size = 0
        self.pcm = deque()
        self.offset = 0
        self.rendered = 0
        self.finished = False
        self.draining = False
        self.gap = False
        self.underruns = 0
        self.first_ms = -1
        self.spans = deque()
        self.tail = 0.0
        self.last_pose = None
        self.mouth = self.form = 0.0

    def convert(self, samples, last=False):
        # Keep filter history across all chunks, including sentence boundaries.
        output = samples if self.converter is None else self.converter.resample_chunk(
            samples, last=last)
        if output.size:
            self.pcm.append(output)

    def render(self, out, frames, timing, status, now, latency):
        # Single consumer. No control locks, resampling, logging, or PortAudio
        # calls on the device thread. Queue entries contain ready-to-copy PCM.
        filled = 0
        while filled < frames and self.pcm:
            block = self.pcm[0]
            n = min(frames - filled, len(block) - self.offset)
            out[filled:filled + n] = block[self.offset:self.offset + n, None]
            filled += n
            self.offset += n
            if self.offset == len(block):
                self.pcm.popleft()
                self.offset = 0

        if filled:
            # PortAudio timestamps share a time base, which may differ from
            # Python's monotonic clock. Align the first frame to its DAC time.
            delay = timing.outputBufferDacTime - timing.currentTime
            if not (0 < delay < 5):
                delay = latency
            start = now + delay
            if self.rendered == 0:
                self.first_ms = max(0, round(1000 * (start - self.started)))
            elif self.gap or status.output_underflow:
                self.underruns += 1
            elif abs(start - self.tail) < 0.004:
                # Avoid tiny artificial pauses from callback scheduling jitter.
                start = self.tail
            start = max(start, self.tail)
            self.tail = start + filled / self.rate
            self.spans.append((start, self.tail, self.rendered))
            self.rendered += filled
            self.gap = False
        if filled < frames and self.rendered:
            self.gap = True

    def measure(self, index, now):
        # Use the original 40 kHz samples, not the possibly delayed converter
        # output. Match Speech.cs's 5 ms look-back and 40 ms analysis window.
        left = max(0, index - _RATE // 200)
        right = left + _RATE // 25
        while self.source and self.source[0][0] + len(self.source[0][1]) <= left:
            self.source.popleft()
        parts = []
        question = False
        i = 0
        while i < len(self.source):
            start, samples, ask = self.source[i]
            if start >= right:
                break
            if start <= index < start + len(samples):
                question = ask
            parts.append(samples[max(0, left - start):right - start])
            i += 1
        if not parts:
            return False
        x = parts[0] if len(parts) == 1 else np.concatenate(parts)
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
        return question


class AudioOut:
    """One producer per reply. Use begin()'s generation on late worker calls.

    begin, stop, close, push and finish are serialized. pose can be polled
    independently. No audio input stream is created. The backend and clock
    parameters allow tests to drive the real callback without any hardware.
    """

    def __init__(self, *, _backend=None, _clock=time.monotonic):
        self._backend = _backend
        self._clock = _clock
        self._control = threading.Lock()
        self._reader = threading.Lock()
        self._stream = self._turn = None
        self._generation = 0
        self._closed = False
        self._latency = 0.0

    def _open(self):
        if self._backend is None:
            import sounddevice
            self._backend = sounddevice
        sd = self._backend
        info = sd.query_devices(kind="output")
        channels = min(2, int(info["max_output_channels"]))
        if channels < 1:
            raise RuntimeError("No output channels available")
        native = round(info["default_samplerate"])
        last_error = None
        for rate in dict.fromkeys([native, 48000, 44100, _RATE]):
            if rate <= 0:
                continue
            for count in dict.fromkeys([channels, 1]):
                try:
                    return sd.OutputStream(samplerate=rate, channels=count, dtype="float32",
                                           latency="low", blocksize=0, callback=self._callback)
                except (sd.PortAudioError, ValueError) as exc:
                    last_error = exc
        raise RuntimeError("No supported output sample rate") from last_error

    def _callback(self, outdata, frames, timing, status):
        outdata.fill(0)
        t = self._turn
        if t is None:
            raise self._backend.CallbackAbort
        t.render(outdata, frames, timing, status, self._clock(), self._latency)
        if t.finished and not t.pcm:
            # CallbackStop drains the submitted output, unlike cancellation.
            t.draining = True
            raise self._backend.CallbackStop

    def _cancel(self):
        self._turn = None
        if self._stream is not None and not self._stream.stopped:
            self._stream.abort()

    def begin(self):
        """Reset playback and return an opaque turn number for asynchronous producers."""
        with self._control:
            if self._closed:
                raise RuntimeError("AudioOut is closed")
            self._cancel()
            started = self._clock()
            self._generation += 1
            try:
                if self._stream is None:
                    self._stream = self._open()
                self._latency = float(self._stream.latency)
                self._turn = _Turn(self._generation, started, round(self._stream.samplerate))
                self._stream.start()
            except Exception as exc:
                self._turn = None
                if self._stream is not None:
                    self._stream.close()
                    self._stream = None
                raise RuntimeError("Cannot start audio playback. Check the default output device.") from exc
            return self._generation

    def push(self, samples, question=False, *, generation=None):
        """Queue a 40 kHz mono chunk. Return False if its turn is no longer open."""
        with self._control:
            t = self._turn
            if t is None or t.finished or generation not in (None, t.generation):
                return False
            x = np.array(samples, dtype=np.float32, order="C", copy=True)
            if x.ndim != 1 or not np.isfinite(x).all():
                raise ValueError("Expected finite mono float32 samples")
            if x.size:
                t.source.append((t.source_size, x, bool(question)))
                t.source_size += len(x)
                t.convert(x)
            return True

    def finish(self, *, generation=None):
        """Flush any filter tail and let the device drain without waiting for it."""
        with self._control:
            t = self._turn
            if t is None or t.finished or generation not in (None, t.generation):
                return False
            if t.converter is not None and t.source_size:
                t.convert(np.empty(0, dtype=np.float32), last=True)
            t.finished = True
            return True

    def stop(self, *, generation=None):
        with self._control:
            if generation is None or (self._turn and generation == self._turn.generation):
                self._cancel()

    def close(self):
        with self._control:
            if self._closed:
                return
            self._closed = True
            self._cancel()
            if self._stream is not None:
                self._stream.close()
                self._stream = None

    def pose(self):
        with self._reader:
            now = self._clock()
            t = self._turn
            state = dict(mouth=0.0, form=0.0, question=False, playing=False, done=True,
                         firstMs=-1, underruns=0)
            if t is None:
                return state
            while t.spans and t.spans[0][1] <= now:
                t.spans.popleft()
            state.update(firstMs=t.first_ms, underruns=t.underruns,
                         done=(t.draining or (t.finished and not t.source_size)) and now >= t.tail)
            if t.spans and t.spans[0][0] <= now:
                start, _, rendered = t.spans[0]
                source_index = int((rendered / t.rate + (now - start)) * _RATE)
                ask = t.measure(min(source_index, t.source_size - 1), now)
                state.update(mouth=t.mouth, form=t.form, question=ask, playing=True, done=False)
            else:
                t.last_pose = None
                t.mouth = t.form = 0.0
                if state["done"]:
                    t.source.clear()
            return state
