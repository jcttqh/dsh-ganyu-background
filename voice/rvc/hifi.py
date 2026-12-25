"""Local 24/16 kHz mono -> Ganyu 40 kHz. No text, TTS, player or audio I/O."""
from main import MODEL, WEIGHTS_HASH, Neighbours, verify

import numpy as np
from scipy import ndimage, signal
import torch

from acoustic import Acoustic
from synth import Synth


# RVC analyses a 16 kHz signal. Keep 24 kHz speech alias-free on the way in.
_DECIMATE = signal.firwin(127, 1 / 3, window=("kaiser", 9.0))
_INPUT_HP = signal.butter(5, 48, btype="highpass", fs=16000, output="sos")
_OUTPUT_HP = signal.butter(2, 38, btype="highpass", fs=40000, output="sos")
_AIR = signal.butter(2, 5300, fs=40000, output="sos")
_CONTEXT = 60  # 10 ms frames, aligned to ContentVec's 20 ms grid
_BLOCK = 1100
_FADE = 4


def _rms(wav, hop):
    frames = np.pad(wav, (0, -len(wav) % hop)).reshape(-1, hop)
    return np.sqrt(np.mean(frames * frames, axis=1))


def _smoothstep(x, low, high):
    z = ((x - low) / (high - low)).clip(0, 1)
    return z * z * (3 - 2 * z)


def _reference(levels):
    # Ignore leading/trailing digital silence, even on long clips.
    use = levels[levels > max(1e-7, levels.max() * .015)]
    return max(1e-6, float(np.percentile(use, 82))) if len(use) else 1e-6


def _prepare(raw, sr):
    x = signal.resample_poly(raw, 2, 3, window=_DECIMATE) if sr == 24000 else raw
    x = signal.sosfiltfilt(_INPUT_HP, x, padlen=min(1600, len(x)-1)).astype(np.float32)
    peak = float(np.max(np.abs(x)))
    if peak < 1e-6:
        return None
    x *= min(.9 / peak, .18 / _reference(_rms(x, 160)), 10.)
    # One extra 20 ms accounts for the 400-sample encoder receptive field.
    pad = _CONTEXT * 160
    x = np.pad(x, (pad, pad + (-len(x)) % 320 + 320), "reflect")
    ramp = np.linspace(0, 1, 800, dtype=np.float32)
    x[:800] *= ramp
    x[-800:] *= ramp[::-1]
    return x


def _pitch_bins(hz):
    lo, hi = np.log1p(np.array([50., 1100.]) / 700.)
    values = 1 + 254 * (np.log1p(hz / 700.) - lo) / (hi - lo)
    return np.rint(values.clip(1, 255)).astype(np.int64)


class _Bank:
    """The same verified IVF-flat vectors, searched across all 717 bins."""

    def __init__(self):
        verified = Neighbours()
        self.vectors = torch.from_numpy(np.concatenate([v for v, _ in verified.bins]))
        self.norms = self.vectors.square().sum(1)

    @torch.inference_mode()
    def mix(self, features, hz):
        # Top-k over the entire bank avoids abrupt timbre changes near IVF
        # boundaries. Bounded batches keep CPU scratch memory independent of T.
        source = torch.from_numpy(features)
        matches = []
        for query in source.split(96):
            dist = torch.addmm(self.norms, query, self.vectors.T, alpha=-2)
            dist += query.square().sum(1, keepdim=True)
            nearest, indices = dist.topk(8, dim=1, largest=False)
            weights = nearest.clamp_min_(1e-5).pow_(-2)
            weights /= weights.sum(1, keepdim=True)
            matches.append((self.vectors[indices] * weights.unsqueeze(-1)).sum(1))
        matched = torch.cat(matches)
        similarity = torch.cosine_similarity(source, matched).numpy()
        # Pull voiced vowels towards the speaker more strongly than consonants.
        # Avoid forcing the closest bank vowel into unfamiliar or breathy sounds.
        score = _smoothstep(similarity, .64, .87)
        strength = ndimage.gaussian_filter1d(.18 + .23 * score, .85)
        voiced = ndimage.gaussian_filter1d((hz > 0).astype(np.float32), .85)
        blend = strength.repeat(2)[:len(hz)] * (.25 + .75 * voiced)
        delta = (matched - source).numpy().repeat(2, axis=0)[:len(hz)]
        return features.repeat(2, axis=0)[:len(hz)] + blend[:, None] * delta


def _cuts(level, hz):
    n = len(hz)
    cost = ndimage.gaussian_filter1d(level[:n], 2) / _reference(level)
    cost += .4 * ndimage.gaussian_filter1d((hz > 0).astype(np.float32), 3)
    start = 0
    while n - start > _BLOCK:
        # Seek a quiet unvoiced join while leaving room for both contexts.
        stop = min(start + _BLOCK, n - 160)
        first = stop - 200
        end = first + int(np.argmin(cost[first:stop]))
        yield start, end
        start = end
    yield start, n


def _synthesize(net, features, hz, level):
    n = len(hz)
    y = np.empty(n * 400, np.float32)
    overlap = 2 * _FADE * 400
    cross = .5 - .5 * np.cos(np.linspace(0, np.pi, overlap, dtype=np.float32))
    # The oscillator advances f0/100 cycles per frame. Restore its cumulative
    # phase before each left context to prevent cancellation on sustained notes.
    phase = np.r_[0., np.cumsum(hz, dtype=np.float64) % 100]
    for start, end in _cuts(level, hz):
        left, right = max(0, start - _FADE), min(n, end + _FADE)
        a, b = max(0, left - _CONTEXT), min(n, right + _CONTEXT)
        block, f0 = features[a:b], hz[a:b]
        if a:
            # This extra initial frame is discarded with the 600 ms context.
            block = np.concatenate((block[:1], block))
            f0 = np.r_[np.float32(100 + phase[a]), f0]
        audio = net.infer(block, _pitch_bins(f0), f0)
        trim = (left - a + int(a > 0)) * 400
        piece = audio[trim:trim + (right-left)*400]
        target = y[left*400:right*400]
        if start:
            target[:overlap] += cross * (piece[:overlap] - target[:overlap])
            target[overlap:] = piece[overlap:]
        else:
            target[:] = piece
    return y


def _envelope(y, source):
    # 10 ms source and output levels on the original time grid. Hold the gate
    # open before consonants and after releases. Only deep pauses reach zero.
    out = _rms(y, 400)
    src = source[:len(out)]
    relative = src / _reference(src)
    hold = ndimage.maximum_filter1d(relative, 7, origin=1)
    db = 20 * np.log10(np.maximum(hold, 1e-7))
    active = ndimage.gaussian_filter1d(_smoothstep(db, -55., -26.), 1.8)
    # Restore a fraction of the original dynamics slowly, with limited gain.
    def energy(values):
        return np.sqrt(ndimage.gaussian_filter1d(values**2, 8) + 1e-6)
    ratio = energy(relative) / energy(out / _reference(out))
    dynamics = np.clip(ratio**.23, .70, 1.24)
    gain = active * dynamics
    grid = np.arange(len(y)) / 400 - .5
    y *= np.interp(grid, np.arange(len(gain)), gain)


def _restore_air(y, raw, sr, hz):
    # ContentVec sees 16 kHz audio, so a 24 kHz source loses the highest
    # fricative band. Preserve part of it only during unvoiced intervals.
    # No voiced samples, vowels or low-frequency source signal are mixed in.
    amount = ndimage.gaussian_filter1d((hz == 0).astype(np.float32), 1.2)
    amount[hz > 0] = 0
    if not amount.any():
        return
    band = signal.butter(3, [5100, sr*.46], btype="bandpass", fs=sr, output="sos")
    air = signal.sosfiltfilt(band, raw, padlen=min(len(raw)-1, 500))
    air = signal.resample_poly(air, 5, sr//8000, window=("kaiser", 8.6))[:len(y)]
    scale = _reference(_rms(y, 400)) / _reference(_rms(raw, sr//100))
    grid = np.arange(len(y)) / 400 - .5
    y += air * min(10., .5 * scale) * np.interp(grid, np.arange(len(amount)), amount)


def _finish(y, source, style, raw, sr, hz):
    y = signal.sosfiltfilt(_OUTPUT_HP, y, padlen=min(1600, len(y)-1))
    _restore_air(y, raw, sr, hz)
    _envelope(y, source)
    # Sub-dB tonal shaping. No pitch shifting, synthetic vibrato or formant EQ.
    presence = {"neutral": .30, "warm": .12, "focused": .50}[style]
    for center, q, db in ((930, .92, -.65), (3350, .85, presence)):
        b, a = signal.iirpeak(center, q, fs=40000)
        y += (10**(db/20) - 1) * signal.filtfilt(b, a, y, padlen=min(64, len(y)-1))
    # Three low-passed early reflections, below -39 dB each, no feedback tail.
    air = signal.sosfilt(_AIR, y)
    for delay, gain in ((467, .010), (753, -.007), (1129, .005)):
        y[delay:] += gain * air[:-delay]
    # Preserve the difference between ordinary speech and emphasis. Limit rare
    # peaks with a smoothed lookahead gain instead of clipping or hard gating.
    levels = _rms(y, 2000)
    typical = _reference(levels)
    y *= min(6., .132 / typical)
    peaks = ndimage.maximum_filter1d(np.abs(y), 801)
    gain = np.minimum(1., .88 / np.maximum(peaks, 1e-6))
    if gain.min() < 1:
        curve = ndimage.gaussian_filter1d(gain[::40], 3)
        y *= np.interp(np.arange(len(y))/40, np.arange(len(curve)), curve)
        y *= min(1., .92 / np.max(np.abs(y)))
    fade = min(200, len(y)//2)
    if fade:
        ramp = np.linspace(0, 1, fade)
        y[:fade] *= ramp
        y[-fade:] *= ramp[::-1]
    if not np.isfinite(y).all():
        raise ValueError("Non-finite RVC output")
    return y.astype(np.float32)


class Converter:
    """Initialize once in the CPU worker. Input and return values are mono arrays."""
    sr = 40000

    def __init__(self):
        verify(MODEL, WEIGHTS_HASH)
        torch.set_num_threads(5)
        self.net = Synth(str(MODEL))
        if self.net.version != "v2" or self.net.sr != self.sr:
            raise ValueError("Expected the 40 kHz Ganyu v2 model")
        self.encoder = Acoustic(5)
        self.index = _Bank()

    def convert(self, raw, sr=24000, style="neutral"):
        if sr not in (16000, 24000) or style not in ("neutral", "warm", "focused"):
            raise ValueError("Unsupported sample rate or style")
        raw = np.asarray(raw, dtype=np.float32)
        if raw.ndim != 1 or not np.isfinite(raw).all():
            raise ValueError("Expected finite mono samples")
        length = round(len(raw) * self.sr / sr)
        if len(raw) < 2 or np.ptp(raw) < 1e-6:
            return np.zeros(length, np.float32)
        x = _prepare(raw, sr)
        if x is None:
            return np.zeros(length, np.float32)
        features = self.encoder.features(x, self.net.version)
        hz = self.encoder.pitch(x)[:len(features)*2]
        levels = _rms(x, 160)
        mixed = self.index.mix(features, hz)
        audio = _synthesize(self.net, mixed, hz, levels)
        start = _CONTEXT * 400
        pitch = hz[_CONTEXT:_CONTEXT + (length + 399)//400]
        return _finish(audio[start:start+length], levels[_CONTEXT:], style, raw, sr, pitch)
