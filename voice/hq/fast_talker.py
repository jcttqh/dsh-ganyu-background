"""CUDA replay for one Qwen3-TTS 1.7B talker step, batch one, SDPA.

Only the fixed-shape operations between attention calls are captured. Each
attention uses the real cache length and the original SDPA implementation.
Prefill, sampling, the 15-code predictor and the talker's hooks are untouched.
"""
import copy
import functools
import threading

import torch
from transformers.cache_utils import DynamicCache, DynamicLayer
from transformers.modeling_outputs import BaseModelOutputWithPast
from transformers.integrations.sdpa_attention import sdpa_attention_forward
from qwen_tts.core.models.modeling_qwen3_tts import apply_multimodal_rotary_pos_emb


class _Replay:
    def __init__(self, model, x, pos):
        self.model = model
        self.stream = torch.cuda.current_stream(x.device)
        self.states = x.expand(len(model.layers) + 1, *x.shape).clone()
        self.positions = pos.clone()
        self.context = torch.zeros_like(x)
        self.stages = []
        side = torch.cuda.Stream(device=x.device)
        side.wait_stream(self.stream)
        with torch.cuda.stream(side):
            for _ in range(2):
                for i in range(len(self.states)):
                    self._stage(i)
            side.synchronize()
            # The high-level graph context runs GC for every stage. Prepare
            # the side stream once and use the explicit capture API instead.
            for i in range(len(self.states)):
                graph = torch.cuda.CUDAGraph()
                graph.capture_begin(capture_error_mode="thread_local")
                try:
                    result = self._stage(i)
                finally:
                    graph.capture_end()
                self.stages.append((graph, result))
        self.stream.wait_stream(side)

    def _stage(self, i):
        if i == 0:
            self.rope = self.model.rotary_emb(self.states[0], self.positions)
        else:
            prev = self.model.layers[i - 1]
            x = self.states[i - 1] + prev.self_attn.o_proj(self.context)
            x = x + prev.mlp(prev.post_attention_layernorm(x))
            if i == len(self.model.layers):
                self.states[i].copy_(self.model.norm(x))
                return None
            self.states[i].copy_(x)
        block = self.model.layers[i]
        attn = block.self_attn
        norm = block.input_layernorm(self.states[i])
        shape = (1, 1, -1, attn.head_dim)
        q = attn.q_norm(attn.q_proj(norm).view(shape)).transpose(1, 2)
        k = attn.k_norm(attn.k_proj(norm).view(shape)).transpose(1, 2)
        v = attn.v_proj(norm).view(shape).transpose(1, 2)
        rope = attn.rope_scaling
        q, k = apply_multimodal_rotary_pos_emb(
            q, k, *self.rope, rope["mrope_section"], rope["interleaved"])
        return q, k, v

    def run(self, x, pos, cache):
        self.states[0].copy_(x)
        self.positions.copy_(pos)
        # Defer all cache writes until success. A fallback must never append
        # the same token twice, even on an interrupted replay.
        pending = []
        for i, (graph, projections) in enumerate(self.stages):
            graph.replay()
            if projections is None:
                break
            q, k, v = projections
            layer = cache.layers[i]
            keys = torch.cat((layer.keys, k), dim=-2)
            values = torch.cat((layer.values, v), dim=-2)
            pending.append((keys, values))
            attn = self.model.layers[i].self_attn
            y, _ = sdpa_attention_forward(attn, q, keys, values, None, scaling=attn.scaling)
            self.context.copy_(y.reshape_as(x))
        states = self.states.clone().unbind(0)
        return BaseModelOutputWithPast(
            last_hidden_state=states[-1], past_key_values=cache, hidden_states=states,
        ), pending


class Accelerator:
    def __init__(self, model):
        self.model = model
        self.original = model.forward
        self.graph = None
        self.error = None
        self.hits = self.captures = self.fallbacks = 0
        self.lock = threading.Lock()

    def _matches(self, kw):
        if kw.keys() != {"input_ids", "attention_mask", "position_ids", "past_key_values",
                         "inputs_embeds", "use_cache", "output_attentions",
                         "output_hidden_states", "cache_position"}:
            return False
        cfg = self.model.config
        x, pos, mask = kw["inputs_embeds"], kw["position_ids"], kw["attention_mask"]
        cache, step = kw["past_key_values"], kw["cache_position"]
        if (kw["input_ids"] is not None or kw["use_cache"] is not True
                or kw["output_attentions"] or cfg.output_attentions
                or kw["output_hidden_states"] is not True or self.model.training
                or not isinstance(x, torch.Tensor) or not x.is_cuda or x.dtype != torch.bfloat16
                or x.shape != (1, 1, 2048) or cfg.num_hidden_layers != 28
                or cfg._attn_implementation != "sdpa" or cfg.sliding_window is not None
                or torch.is_autocast_enabled() or torch.cuda.is_current_stream_capturing()
                or type(cache) is not DynamicCache or cache.offloading
                or len(cache.layers) != len(self.model.layers)
                or not isinstance(pos, torch.Tensor) or pos.shape != (3, 1, 1)
                or pos.dtype != torch.float32 or pos.device != x.device
                or not isinstance(step, torch.Tensor) or step.shape != (1,)
                or not isinstance(mask, torch.Tensor) or mask.device != x.device):
            return False
        n = cache.get_seq_length()
        if mask.shape != (1, n + 1) or n <= 0:
            return False
        if not all(type(layer) is DynamicLayer and layer.keys.shape == (1, 8, n, 128)
                   for layer in cache.layers):
            return False
        return bool((mask == 1).all())

    def _try_step(self, kw):
        x, pos, cache = kw["inputs_embeds"], kw["position_ids"], kw["past_key_values"]
        with self.lock, torch.cuda.device(x.device):
            if self.graph is None:
                self.graph = _Replay(self.model, x, pos)
                self.captures += 1
            if self.graph.stream != torch.cuda.current_stream(x.device):
                return None
            out, pending = self.graph.run(x, pos, cache)
            if self.hits == 0:
                # DynamicLayer appends via cat (no mutation of existing tensor
                # contents). Keep its reference pass isolated from live cache
                # state so even a failed self-test can safely fall back.
                scratch = copy.copy(cache)
                scratch.layers = [copy.copy(layer) for layer in cache.layers]
                expected = self.original(**dict(kw, past_key_values=scratch))
                same_states = torch.equal(torch.stack(expected.hidden_states),
                                          torch.stack(out.hidden_states))
                if not same_states or not all(
                        torch.equal(layer.keys, keys) and torch.equal(layer.values, values)
                        for layer, (keys, values) in zip(scratch.layers, pending)):
                    self.error = "mismatch"
                    self.graph = None
                    return None
            for layer, (keys, values) in zip(cache.layers, pending):
                layer.keys, layer.values = keys, values
            self.hits += 1
            return out

    def forward(self, *args, **kw):
        x = kw.get("inputs_embeds")
        if (args or torch.is_grad_enabled() or not isinstance(x, torch.Tensor)
                or x.ndim != 3 or x.shape[1] != 1):
            return self.original(*args, **kw)
        if self.error is None:
            try:
                if self._matches(kw):
                    result = self._try_step(kw)
                    if result is not None:
                        return result
            except Exception as exc:
                self.error = type(exc).__name__
                self.graph = None
        self.fallbacks += 1
        return self.original(*args, **kw)


def install(model):
    """Install only on this worker's backbone. Safe to call twice."""
    backbone = model.model.talker.model
    if hasattr(backbone.forward, "_ganyu_talker"):
        return backbone.forward._ganyu_talker
    accel = Accelerator(backbone)

    @functools.wraps(accel.original)
    def wrapped(*a, **kw):
        return accel.forward(*a, **kw)

    wrapped._ganyu_talker = accel
    backbone.forward = wrapped
    return accel
