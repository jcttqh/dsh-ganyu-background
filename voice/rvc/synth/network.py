"""Single-utterance CPU inference for standard RVC v1/v2 F0 models.

Adapted from RVC-Project/Retrieval-based-Voice-Conversion-WebUI, tag
2.2.231006 (9f2f0559e6932c10c48642d404e7d2e771d9db43), infer/lib/infer_pack/
models.py, modules.py and attentions.py. See LICENSE for MIT attribution.
Training modules, masking, batching and model-specific loaders are omitted.
"""
import math

import torch
from torch import nn
from torch.nn import functional as F


def _noise(layer, x):
    # An optional private generator keeps concurrent conversion independent
    # of the sampled speech codes. Standard/offline conversion is unchanged.
    generator = getattr(layer, "noise_generator", None)
    if generator is None:
        return torch.randn_like(x)
    return torch.randn(x.shape, dtype=x.dtype, device=x.device, generator=generator)


class _Norm(nn.Module):
    def __init__(self, channels):
        super().__init__()
        self.gamma = nn.Parameter(torch.ones(channels))
        self.beta = nn.Parameter(torch.zeros(channels))

    def forward(self, x):
        return F.layer_norm(x.transpose(1, 2), self.gamma.shape, self.gamma, self.beta).transpose(1, 2)


class _Attention(nn.Module):
    def __init__(self, channels, heads):
        super().__init__()
        self.heads = heads
        dim = channels // heads
        for name in ("conv_q", "conv_k", "conv_v", "conv_o"):
            setattr(self, name, nn.Conv1d(channels, channels, 1))
        self.emb_rel_k = nn.Parameter(torch.randn(1, 21, dim) / math.sqrt(dim))
        self.emb_rel_v = nn.Parameter(torch.randn(1, 21, dim) / math.sqrt(dim))

    def forward(self, x):
        _, channels, t = x.shape

        def project(layer):
            return layer(x).reshape(self.heads, channels // self.heads, t).transpose(1, 2)

        q = project(self.conv_q) / math.sqrt(channels // self.heads)
        k, v = project(self.conv_k), project(self.conv_v)
        scores = q @ k.transpose(1, 2)
        # Relative embeddings are shared between heads and zero outside +/-10.
        # Scatter just that band, avoiding an expanded [T,T,head_dim] tensor.
        pos = torch.arange(t,device=q.device)[:, None] + torch.arange(-10, 11,device=q.device)
        valid = (pos >= 0) & (pos < t)
        idx = pos.clamp(0, t - 1).expand(self.heads, -1, -1)
        scores.scatter_add_(2, idx, (q @ self.emb_rel_k.transpose(1, 2)) * valid)
        att = scores.softmax(dim=2)
        value = att @ v + (att.gather(2, idx) * valid) @ self.emb_rel_v
        return self.conv_o(value.transpose(1, 2).reshape(1, channels, t))


class _Encoder(nn.Module):
    def __init__(self, width, latent, hidden, filters, heads, layers, kernel):
        super().__init__()
        self.emb_phone = nn.Linear(width, hidden)
        self.emb_pitch = nn.Embedding(256, hidden)
        enc = self.encoder = nn.Module()
        enc.attn_layers = nn.ModuleList(_Attention(hidden, heads) for _ in range(layers))
        enc.norm_layers_1 = nn.ModuleList(_Norm(hidden) for _ in range(layers))
        enc.norm_layers_2 = nn.ModuleList(_Norm(hidden) for _ in range(layers))
        enc.ffn_layers = nn.ModuleList()
        for _ in range(layers):
            ff = nn.Module()
            ff.conv_1 = nn.Conv1d(hidden, filters, kernel, padding="same")
            ff.conv_2 = nn.Conv1d(filters, hidden, kernel, padding="same")
            enc.ffn_layers.append(ff)
        self.proj = nn.Conv1d(hidden, 2 * latent, 1)

    def forward(self, features, pitch):
        x = self.emb_phone(features) + self.emb_pitch(pitch)
        x = F.leaky_relu(x * math.sqrt(x.size(-1)), .1).transpose(1, 2)
        enc = self.encoder
        for att, n1, ff, n2 in zip(enc.attn_layers, enc.norm_layers_1, enc.ffn_layers, enc.norm_layers_2):
            x = n1(x + att(x))
            x = n2(x + ff.conv_2(F.relu(ff.conv_1(x))))
        mean, logs = self.proj(x).chunk(2, 1)
        return mean + logs.exp() * _noise(self, mean) * .66666


class _Coupling(nn.Module):
    def __init__(self, latent, hidden, gin):
        super().__init__()
        self.pre = nn.Conv1d(latent // 2, hidden, 1)
        enc = self.enc = nn.Module()
        enc.cond_layer = nn.Conv1d(gin, 6 * hidden, 1)
        enc.in_layers = nn.ModuleList(nn.Conv1d(hidden, 2 * hidden, 5, padding=2) for _ in range(3))
        enc.res_skip_layers = nn.ModuleList(nn.Conv1d(hidden, k * hidden, 1) for k in (2, 2, 1))
        self.post = nn.Conv1d(hidden, latent // 2, 1)

    def forward(self, z, speaker):
        first, second = z.flip(1).chunk(2, 1)
        x, skip = self.pre(first), 0
        g = self.enc.cond_layer(speaker).chunk(3, 1)
        for i, (layer, out) in enumerate(zip(self.enc.in_layers, self.enc.res_skip_layers)):
            a, b = (layer(x) + g[i]).chunk(2, 1)
            y = out(a.tanh() * b.sigmoid())
            if i < 2:
                residual, y = y.chunk(2, 1)
                x = x + residual
            skip = skip + y
        return torch.cat((first, second - self.post(skip)), 1)


class _Residual(nn.Module):
    def __init__(self, channels, k, dilations, double):
        super().__init__()
        convs = nn.ModuleList(nn.Conv1d(channels, channels, k, dilation=d, padding=(k-1)*d//2)
                              for d in dilations)
        if double:
            self.convs1 = convs
            self.convs2 = nn.ModuleList(nn.Conv1d(channels, channels, k, padding=k//2) for _ in dilations)
        else:
            self.convs = convs

    def forward(self, x):
        if hasattr(self, "convs"):
            for conv in self.convs:
                x = x + conv(F.leaky_relu(x, .1))
        else:
            for a, b in zip(self.convs1, self.convs2):
                x = x + b(F.leaky_relu(a(F.leaky_relu(x, .1)), .1))
        return x


class _Decoder(nn.Module):
    def __init__(self, latent, kind, kernels, dilations, rates, channels, sizes, gin, sr):
        super().__init__()
        self.sr, self.hop, self.count = sr, math.prod(rates), len(kernels)
        self.m_source = nn.Module()
        self.m_source.l_linear = nn.Linear(1, 1)
        self.conv_pre = nn.Conv1d(latent, channels, 7, padding=3)
        self.cond = nn.Conv1d(gin, channels, 1)
        self.ups, self.noise_convs, self.resblocks = nn.ModuleList(), nn.ModuleList(), nn.ModuleList()
        for i, (rate, size) in enumerate(zip(rates, sizes)):
            self.ups.append(nn.ConvTranspose1d(channels, channels//2, size, rate, (size-rate)//2))
            channels //= 2
            stride = math.prod(rates[i+1:])
            self.noise_convs.append(nn.Conv1d(1, channels, 2*stride if stride > 1 else 1,
                                              stride=stride, padding=stride//2))
            for k, ds in zip(kernels, dilations):
                self.resblocks.append(_Residual(channels, k, ds, str(kind) == "1"))
        self.conv_post = nn.Conv1d(channels, 1, 7, padding=3, bias=False)

    def excitation(self, f0):
        # One fundamental, no harmonics. Integrate in float64 to avoid phase
        # drift on sustained notes, with independent noise in unvoiced frames.
        hz = f0.repeat_interleave(self.hop)
        phase = hz.cumsum(0, dtype=torch.float64).div_(self.sr).remainder_(1).float()
        voiced = hz > 0
        wave = (phase * (2 * math.pi)).sin() * .1 * voiced
        wave += _noise(self, wave) * torch.where(voiced, .003, .1 / 3)
        return self.m_source.l_linear(wave[:, None]).tanh().T.unsqueeze(0)

    def forward(self, z, hz, speaker):
        source = self.excitation(hz)
        x = self.conv_pre(z) + self.cond(speaker)
        for i, (up, noise) in enumerate(zip(self.ups, self.noise_convs)):
            x = up(F.leaky_relu(x, .1)) + noise(source)
            x = sum(self.resblocks[i*self.count+j](x) for j in range(self.count)) / self.count
        return self.conv_post(F.leaky_relu(x)).tanh()[0, 0]


class Network(nn.Module):
    def __init__(self, width, speakers, config):
        super().__init__()
        _, _, latent, hidden, filters, heads, layers, kernel, _, kind, kernels, ds, rates, ch, sizes, _, gin, sr = config
        self.emb_g = nn.Embedding(speakers, gin)
        self.enc_p = _Encoder(width, latent, hidden, filters, heads, layers, kernel)
        self.flow = nn.Module()
        # Odd-numbered modules are channel reversals, folded into _Coupling.
        self.flow.flows = nn.ModuleList()
        for _ in range(4):
            self.flow.flows.extend([_Coupling(latent, hidden, gin), nn.Identity()])
        self.dec = _Decoder(latent, kind, kernels, ds, rates, ch, sizes, gin, sr)

    def forward(self, features, pitch, hz):
        speaker = self.emb_g.weight[:1, :, None]
        z = self.enc_p(features[None], pitch[None])
        for i in (6, 4, 2, 0):
            z = self.flow.flows[i](z, speaker)
        return self.dec(z, hz, speaker)
