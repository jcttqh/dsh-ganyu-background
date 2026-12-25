"""Offline, single-speaker RVC F0 synthesizer. No downloads or training paths."""
from math import prod

import numpy as np
import torch

from .network import Network

__all__ = ["Synth"]


def _config(data):
    if not isinstance(data, dict) or not isinstance(data.get("weight"), dict):
        raise ValueError("Expected an exported RVC checkpoint")
    raw = data.get("config")
    if not isinstance(raw, (list, tuple)) or len(raw) != 18:
        raise ValueError("Invalid RVC configuration")
    c = list(raw)
    c[-1] = {"32k": 32000, "40k": 40000, "48k": 48000}.get(c[-1], c[-1])
    if data.get("f0", 1) not in (1, "1") or "enc_p.emb_pitch.weight" not in data["weight"]:
        raise ValueError("Only RVC F0 exports are supported")

    def vector(values, limit, maximum):
        return (isinstance(values, (tuple, list)) and 1 <= len(values) <= limit
                and all(type(x) is int and 1 <= x <= maximum for x in values))

    if not (vector([c[2], c[3], c[4], c[13], c[16]], 5, 4096)
            and vector(c[5:8], 3, 32) and c[2] % 2 == 0 and c[3] % c[5] == 0
            and str(c[9]) in ("1", "2") and vector(c[10], 6, 31)
            and all(k % 2 for k in c[10]) and len(c[10]) == len(c[11])
            and all(vector(d, 5, 64) for d in c[11])
            and vector(c[12], 6, 32) and vector(c[14], 6, 64)
            and len(c[12]) == len(c[14]) and c[13] >= 2**len(c[12])
            and all(k >= r and (k-r) % 2 == 0 for k, r in zip(c[14], c[12]))
            and c[-1] in (32000, 40000, 48000) and 100 * prod(c[12]) == c[-1]):
        raise ValueError("Unsupported RVC network geometry")
    return c


def _tensor(w, name, shape):
    value = w.get(name)
    if (not isinstance(value, torch.Tensor) or value.device.type != "cpu" or
            value.layout != torch.strided or value.shape != shape or
            value.dtype not in (torch.float32, torch.float16, torch.bfloat16)):
        raise ValueError("Missing or invalid RVC parameter: " + name)
    return value.detach().to(torch.float32).contiguous()


def _weight(w, name, shape):
    if name in w:
        return _tensor(w, name, shape)
    if not name.endswith(".weight") or len(shape) != 3:
        raise ValueError("Missing RVC parameter: " + name)
    # Fold either PyTorch weight-normalization layout once, on CPU.
    if name + "_v" in w:
        gkey, vkey = name + "_g", name + "_v"
    else:
        base = name[:-6] + "parametrizations.weight.original"
        gkey, vkey = base + "0", base + "1"
    v = _tensor(w, vkey, shape)
    g = _tensor(w, gkey, (shape[0], 1, 1))
    norm = torch.linalg.vector_norm(v, dim=(1, 2), keepdim=True)
    return v * (g / norm.clamp_min(1e-12))


class Synth:
    """Accept 100 Hz feature, pitch-bin and Hz arrays. Return mono float32."""

    def __init__(self, pth_path):
        data = torch.load(pth_path, weights_only=True, map_location="cpu")
        config = _config(data)
        weights = data["weight"]
        self.sr = int(config[-1])
        self.width = weights["enc_p.emb_phone.weight"].shape[1]
        self.version = {256: "v1", 768: "v2"}.get(self.width)
        if not self.version or data.get("version", self.version) != self.version:
            raise ValueError("Unsupported or inconsistent RVC version")
        speakers = weights["emb_g.weight"].shape[0]
        if not 1 <= speakers <= 65536:
            raise ValueError("Invalid RVC speaker table")
        # Build a shape-only network. Require every inference tensor explicitly,
        # including projections and pitch weights. Ignore unused training data.
        with torch.device("meta"):
            model = Network(self.width, speakers, config)
        state = model.state_dict()
        if sum(v.numel() for v in state.values()) > 120_000_000:
            raise ValueError("RVC model exceeds supported size")
        state = {name: _weight(weights, name, value.shape) for name, value in state.items()}
        model.load_state_dict(state, strict=True, assign=True)
        self._model = model.eval().requires_grad_(False)
        self.device = torch.device("cpu")

    def to(self, device):
        self.device = torch.device(device)
        self._model.to(self.device)
        return self

    @torch.inference_mode()
    def infer(self, features, pitch, pitchf):
        x = np.ascontiguousarray(features, dtype=np.float32)
        bins = np.ascontiguousarray(pitch, dtype=np.int64)
        hz = np.ascontiguousarray(pitchf, dtype=np.float32)
        if (x.ndim != 2 or x.shape[1] != self.width or not len(x)
                or bins.shape != (len(x),) or hz.shape != bins.shape):
            raise ValueError("Expected equally long RVC feature and pitch frames")
        if (bins.min() < 1 or bins.max() > 255 or not np.isfinite(x).all()
                or not np.isfinite(hz).all() or hz.min() < 0):
            raise ValueError("Invalid RVC input values")
        y = self._model(*(torch.from_numpy(a).to(self.device) for a in (x, bins, hz)))
        samples = y.contiguous().cpu().numpy()
        if samples.shape != (len(x)*(self.sr//100),) or not np.isfinite(samples).all():
            raise ValueError("Invalid RVC output waveform")
        return samples
