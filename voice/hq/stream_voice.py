"""Continuous 12.5 Hz Qwen codec -> overlapping Ganyu RVC -> 40 kHz mono.

One utterance, one prompt and sampling sequence. The language model never
sees punctuation invented solely for the purposes of audio packetization.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import time
import numpy as np
import torch
from hifi import _prepare, _rms, _CONTEXT, _synthesize, _finish

# Counts are in 10 ms frames. Only the 40 kHz output uses a 400-sample hop.
FADE = 6
CONTEXT = 100
WEIGHT = .5 - .5 * np.cos(np.linspace(0, np.pi, FADE * 400, dtype=np.float32))


class Pipeline:
    def __init__(self, engine):
        self.cv = engine.convert
        self.model = engine.model.model
        self.anchor = engine.anchor
        self.worker = ThreadPoolExecutor(1, thread_name_prefix='voice')
        self.pitch = ThreadPoolExecutor(1, thread_name_prefix='pitch')
        device = torch.device(getattr(engine, 'rvc_device', 'cuda:0'))
        self.stream = None
        if device.type == 'cuda':
            self.stream = torch.cuda.Stream(device=device)
            self.stream.wait_stream(torch.cuda.current_stream(device))
        self.rng = torch.Generator(device=device)
        net = self.cv.net._model
        net.enc_p.noise_generator = net.dec.noise_generator = self.rng


class Utterance:
    def __init__(self, pipeline, style, emit, start, seed):
        self.pipe, self.style, self.emit, self.start = pipeline, style, emit, start
        self.seed = seed
        self.jobs, self.codes = [], []
        self.next, self.stride = (12, 7) if pipeline.anchor is not None else (15, 10)
        self.register = None
        if pipeline.anchor is not None and pipeline.anchor.pitch_lock:
            from voice_pitch import Register
            self.register = Register(style)
        self.cut = self.packets = self.samples = 0
        self.first = self.peak = 0.
        self.tail = self.pitch = None
        self.partial_error = False

    def collect(self, module, args, output):
        if self.partial_error:
            return
        try:
            ids = output.hidden_states[-1]
            if ids is None:
                return
            self.codes.append(ids.detach().clone())
            if len(self.codes) < self.next:
                return
            self.next += self.stride
            self.stride = min(30, round(self.stride * 1.37))
            codes = torch.cat(self.codes, 0)
            if (codes[:, 0] == self.pipe.model.config.talker_config.codec_eos_token_id).any().item():
                return
            # The codec decoder is causal. Keep the same left context as
            # the default decoder. The final waveform still comes from Qwen.
            # The official Base decoder includes the reference as context.
            # Never send any of those samples to the playback pipe.
            if self.pipe.anchor is not None and self.pipe.anchor.codes is not None:
                codes = torch.cat((self.pipe.anchor.codes,codes),dim=0)
            waves, sr = self.pipe.model.speech_tokenizer.decode([dict(audio_codes=codes)])
            if sr != 24000 or len(waves[0]) != len(codes)*1920:
                raise ValueError('unexpected codec rate')
            self.jobs.append(self.pipe.worker.submit(self.convert, waves[0][-len(self.codes)*1920:], False))
        except Exception:
            # If an interim decode isn't available, complete using the full
            # waveform. Never replace the RVC voice with the guide speaker.
            self.partial_error = True

    def finish(self, raw, sr):
        if sr != 24000:
            raise ValueError('unexpected source rate')
        self.drain()
        return self.pipe.worker.submit(self.convert, raw, True).result()

    def drain(self):
        for job in self.jobs:
            job.result()

    def choose_cut(self, levels, f0, frames):
        # Keep at least 180 ms of lookahead after the overlap, preferring
        # low energy / unvoiced intervals. Bound the shift so playback stays fed.
        lo, hi = frames - 38, frames - 23
        if self.pipe.anchor is not None and self.cut == 0:
            lo, hi = frames - 28, frames - 18
        level = np.convolve(levels, np.ones(FADE)/FADE, mode='valid')
        cost = level[lo:hi] + .035*(f0[lo+3:hi+3] > 0)
        return lo + int(np.argmin(cost))

    @torch.inference_mode()
    def convert(self, data, final):
        with (torch.cuda.stream(self.pipe.stream) if self.pipe.stream is not None else nullcontext()):
            return self._convert(data, final)

    def _convert(self, data, final):
        cv = self.pipe.cv
        base = max(0, self.cut - CONTEXT) // 2 * 2
        raw = np.ascontiguousarray(data[base*240:], dtype=np.float32)
        if len(raw) < 2400 or not np.isfinite(raw).all():
            if not final:
                return
            raise ValueError('short or invalid guide')
        if self.cut == 0:
            self.pipe.rng.manual_seed(self.seed + 101)
            active = np.flatnonzero(np.abs(raw) > max(.00045, .002*np.max(abs(raw))))
            if not len(active) or np.max(abs(raw)) < .001:
                if not final:
                    return
                raise ValueError('no usable speech')
            skip = max(0, int(active[0])//240 - 8)
            if self.pipe.anchor is not None:
                rms = _rms(raw,240)
                onset = np.flatnonzero(rms > max(.0015, .009*rms.max()))
                if onset.size:
                    skip = max(skip, int(onset[0]) - 7)
        else:
            skip = 0
        raw = raw * min(4., .84/max(.05, np.max(abs(raw))))
        x = _prepare(raw, 24000)
        if x is None:
            raise ValueError('silent guide')
        pitch = self.pipe.pitch.submit(cv.encoder.pitch, x)
        features = cv.encoder.features(x, cv.net.version)
        hz = pitch.result()[:len(features)*2].copy()
        levels = _rms(x, 160)
        size = round(len(raw) * 5 / 3)
        grid = (size + 399)//400
        here = self.cut - base
        start = _CONTEXT
        f0 = hz[start:start + grid]
        rms = levels[start:]
        end = grid if final else self.choose_cut(rms, f0, grid)
        if not final and end - here - skip < (44 if self.pipe.anchor is not None else 55):
            return
        if self.register is not None:
            self.register.apply(hz,start,grid,base)
            self.register.committed = base + end + FADE
        if self.pitch is not None:
            # Reuse pitch through the join and preserve the accumulated phase
            # even when the left edge of the conversion window advances.
            n = len(self.pitch) - base
            if n > len(hz) or n <= 0:
                raise ValueError('invalid pitch history')
            hz[:n] = self.pitch[base:]
            if base:
                hz[0] = 100 + (self.pitch[:base+1].sum(dtype=np.float64) % 100)
        if not final:
            used = start + end + FADE
            if base:
                self.pitch = np.concatenate((self.pitch, hz[n:used]))
            else:
                self.pitch = hz[:used].copy()
        mixed = cv.index.mix(features, hz)
        y = _synthesize(cv.net, mixed, hz, levels)[start*400:start*400+size]
        y = _finish(y, rms, self.style, raw, 24000, f0)
        audio = y[(here + skip)*400:]
        if self.tail is not None:
            if len(audio) < len(WEIGHT):
                raise ValueError('missing overlap')
            left, right = self.tail, audio[:len(WEIGHT)]
            # Hold the local level through the crossfade, then release it
            # progressively. The two paths have exactly the same timestamps.
            gain = np.sqrt((np.mean(left*left)+1e-5)/(np.mean(right*right)+1e-5))
            ramp = min(len(audio), 11200)
            audio[:ramp] *= np.linspace(np.clip(gain,.84,1.19),1.,ramp,dtype=np.float32)
            right[:] = left + WEIGHT*(right-left)
        elif skip:
            audio[:200] *= np.linspace(0,1,200,dtype=np.float32)
        if not final:
            keep = (end - here - skip)*400
            self.tail = audio[keep:keep+len(WEIGHT)].copy()
            audio = audio[:keep]
        else:
            nz = np.flatnonzero(abs(audio) > .00065)
            if len(nz):
                audio = audio[:max(len(WEIGHT), int(nz[-1])+7800)]
            audio[-200:] *= np.linspace(1,0,min(200,len(audio)),dtype=np.float32)
        if not len(audio) or not np.isfinite(audio).all():
            raise ValueError('invalid output')
        audio = np.clip(audio,-.94,.94)
        if not self.packets and np.max(abs(audio)) < .002:
            if final:
                raise ValueError('voice unavailable')
            self.tail = self.pitch = None
            return
        self.cut = base + end
        self.peak = max(self.peak, float(np.max(abs(audio))))
        self.packets += 1
        self.samples += len(audio)
        if self.packets == 1:
            self.first = time.perf_counter() - self.start
        if final:
            return audio
        self.emit(audio)
