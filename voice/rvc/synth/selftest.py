"""Run python -m synth.selftest [path/to/export.pth] from the rvc directory.

The default test creates synthetic checkpoint data in memory only. The optional
model smoke test uses synthetic inputs, writes no samples and plays no sound.
"""
from io import BytesIO
from math import prod
import sys

import numpy as np
import torch

from . import Synth
from .network import Network, _Attention


def check_attention():
    # Compare the local scatter/gather implementation against an independent
    # dense reference on lengths shorter than and longer than the window.
    att = _Attention(8, 2)
    for t in (1, 7, 32):
        x = torch.randn(1, 8, t)
        q, k, v = (layer(x).view(2, 4, t).transpose(1, 2)
                   for layer in (att.conv_q, att.conv_k, att.conv_v))
        distance = torch.arange(t)[None, :] - torch.arange(t)[:, None]

        def dense(emb):
            return emb[0, distance.clamp(-10, 10)+10] * (distance.abs() <= 10)[:, :, None]

        keys = k[:, None] + dense(att.emb_rel_k)
        values = v[:, None] + dense(att.emb_rel_v)
        weights = ((q[:, :, None] * keys).sum(-1) / 2).softmax(-1)
        output = (weights[..., None] * values).sum(2).transpose(1, 2).reshape(1, 8, t)
        torch.testing.assert_close(att(x), att.conv_o(output))


def synthetic(version, rates, modern):
    sr = prod(rates) * 100
    width = 768 if version == "v2" else 256
    config = [1025, 32, 8, 8, 16, 2, 2, 3, 0, "1", [3], [[1, 3, 5]],
              rates, 32, [2*r for r in rates], 109, 8, sr]
    reference = Network(width, 1, config).eval()
    weights = dict(reference.state_dict())
    # Exercise both forms of weight norm, including transposed convolutions.
    for key in list(weights):
        if not key.endswith(".weight") or weights[key].ndim != 3:
            continue
        tensor = weights.pop(key)
        if modern:
            base = key[:-6] + "parametrizations.weight.original"
            g, v = base + "0", base + "1"
        else:
            g, v = key + "_g", key + "_v"
        weights[g] = torch.linalg.vector_norm(tensor, dim=(1, 2), keepdim=True)
        weights[v] = 2 * tensor

    def load(f0=1):
        buf = BytesIO()
        torch.save({"config": config, "weight": weights, "version": version, "f0": f0}, buf)
        buf.seek(0)
        return Synth(buf)

    model = load()
    assert (model.version, model.sr) == (version, sr)
    n = 14
    x = torch.randn(n, width)
    pitch = torch.randint(1, 256, (n,))
    hz = torch.linspace(0, 280, n)
    torch.manual_seed(12)
    expected = reference(x, pitch, hz).detach().numpy()
    torch.manual_seed(12)
    wave = model.infer(x.numpy(), pitch.numpy(), hz.numpy())
    assert wave.shape == (n * prod(rates),) and wave.dtype == np.float32
    np.testing.assert_allclose(wave, expected, atol=1e-5, rtol=1e-5)
    for invalid in (lambda: load(0), lambda: model.infer(x.numpy(), pitch.numpy(), hz[:-1].numpy()),
                    lambda: model.infer(x.numpy(), np.zeros(n, dtype=np.int64), hz.numpy())):
        try:
            invalid()
        except ValueError:
            continue
        raise AssertionError("invalid input accepted")
    print("OK", version, sr, "synthetic")


def smoke(path):
    model = Synth(path)
    for n in (1, 32):
        x = np.zeros((n, model.width), dtype=np.float32)
        pitch = np.full(n, 70, dtype=np.int64)
        hz = np.full(n, 200, dtype=np.float32)
        wave = model.infer(x, pitch, hz)
        assert wave.dtype == np.float32 and len(wave) == n * (model.sr // 100)
        assert np.isfinite(wave).all() and 0 < np.abs(wave).max() <= 1
    print("OK", model.version, model.sr, "local model")


if __name__ == "__main__":
    torch.set_num_threads(4)
    torch.manual_seed(41)
    check_attention()
    synthetic("v1", [10, 4, 2, 2, 2], False)
    synthetic("v2", [10, 10, 2, 2], False)
    synthetic("v2", [12, 10, 2, 2], True)
    if len(sys.argv) > 1:
        smoke(sys.argv[1])
