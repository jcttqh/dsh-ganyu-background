"""Capture Qwen3-TTS's 15-code subdecoder on CUDA without changing its weights.

Call install(engine.model) once after loading. The first supported request warms
and captures one graph. Unknown shapes and generation options use HF generate.
"""
import copy
import threading

import torch
from transformers.cache_utils import DynamicCache
from transformers.generation.logits_process import (
    TemperatureLogitsWarper, TopKLogitsWarper, TopPLogitsWarper,
)
from transformers.generation.utils import GenerateDecoderOnlyOutput


_KEYS = frozenset(("inputs_embeds", "max_new_tokens", "do_sample", "temperature",
                   "top_k", "top_p", "output_hidden_states", "return_dict_in_generate"))


def _decode(predictor, x, sampling):
    """Record the exact unpadded two-token prefill followed by 14 KV steps."""
    sample, k, p, temperature = sampling
    processors = []
    if sample:
        if temperature != 1.:
            processors.append(TemperatureLogitsWarper(float(temperature)))
        if k:
            processors.append(TopKLogitsWarper(k))
        if p < 1.:
            processors.append(TopPLogitsWarper(float(p)))
    positions = torch.arange(16, device=x.device)
    cache = DynamicCache(config=predictor.config)
    tokens, hidden = [], []
    for step in range(15):
        pos = positions[step+1:step+2] if step else positions[:2]
        # No padding or sliding layers. SDPA uses causal attention at prefill
        # and every available KV pair for a subsequent single-token query.
        out = predictor(
            inputs_embeds=None if step else x,
            input_ids=tokens[-1] if step else None,
            position_ids=pos.unsqueeze(0), cache_position=pos,
            attention_mask={"full_attention": None}, past_key_values=cache,
            generation_steps=step, use_cache=True, output_hidden_states=True,
            return_dict=True,
        )
        hidden.append(out.hidden_states)
        scores = out.logits[:, -1, :].to(dtype=torch.float32, copy=True)
        if sample:
            for processor in processors:
                scores = processor(None, scores)
            token = torch.multinomial(scores.softmax(dim=-1), 1)
        else:
            token = scores.argmax(dim=-1, keepdim=True)
        tokens.append(token)
    return torch.cat(tokens, dim=1), tuple(hidden), cache


class _Replay:
    def __init__(self, predictor, x, sampling):
        self.stream = torch.cuda.current_stream(x.device)
        self.x = x.detach().clone()
        side = torch.cuda.Stream(device=x.device)
        side.wait_stream(self.stream)
        self.graph = torch.cuda.CUDAGraph()
        # Keep both warmup and capture invisible to the caller's seeded RNG.
        with torch.random.fork_rng(devices=[x.device.index]), torch.cuda.stream(side):
            for _ in range(2):
                _decode(predictor, self.x, sampling)
            side.synchronize()
            with torch.cuda.graph(self.graph, stream=side, capture_error_mode="thread_local"):
                self.ids, self.hidden, self.cache = _decode(predictor, self.x, sampling)
        self.stream.wait_stream(side)

    def run(self, x):
        self.x.copy_(x)
        self.graph.replay()
        # Return independent snapshots. The next replay owns the static buffers.
        cache = copy.copy(self.cache)
        cache.layers = [copy.copy(layer) for layer in self.cache.layers]
        for layer in cache.layers:
            layer.keys = layer.keys.clone()
            layer.values = layer.values.clone()
        return GenerateDecoderOnlyOutput(
            sequences=self.ids.clone(),
            hidden_states=tuple(tuple(h.clone() for h in step) for step in self.hidden),
            past_key_values=cache,
        )


class Accelerator:
    def __init__(self, predictor):
        self.predictor = predictor
        self.original = predictor.generate
        self._graphs = {}
        self._lock = threading.Lock()
        self.hits = self.captures = self.fallbacks = 0
        self.error = None

    def _matches(self, kw):
        if kw.keys() != _KEYS or kw["max_new_tokens"] != 15:
            return False
        if kw["return_dict_in_generate"] is not True or kw["output_hidden_states"] is not True:
            return False
        p = self.predictor
        x = kw["inputs_embeds"]
        emb = p.model.codec_embedding[0].weight
        if (p.training or not isinstance(x, torch.Tensor) or not x.is_cuda
                or x.shape != (1, 2, emb.shape[1]) or x.dtype != emb.dtype or x.device != emb.device
                or p.config.num_code_groups != 16 or p.config._attn_implementation != "sdpa"
                or p.model.has_sliding_layers or torch.is_autocast_enabled()
                or p.generation_config.eos_token_id is not None):
            return False
        return (type(kw["do_sample"]) is bool and type(kw["top_k"]) is int
                and 0 <= kw["top_k"] <= p.config.vocab_size
                and type(kw["top_p"]) is float and 0 < kw["top_p"] <= 1
                and type(kw["temperature"]) is float and kw["temperature"] > 0)

    @torch.inference_mode()
    def _fast(self, kw):
        x = kw["inputs_embeds"]
        key = (kw["do_sample"], kw["top_k"], kw["top_p"], kw["temperature"])
        with torch.cuda.device(x.device), self._lock:
            graph = self._graphs.get(key)
            if graph is None:
                if self.error or len(self._graphs) >= 2 or torch.cuda.is_current_stream_capturing():
                    return None
                graph = _Replay(self.predictor, x, key)
                self._graphs[key] = graph
                self.captures += 1
            if graph.stream != torch.cuda.current_stream(x.device):
                return None
            result = graph.run(x)
            self.hits += 1
            return result

    def generate(self, *args, **kw):
        if not args and not self.error:
            try:
                if self._matches(kw):
                    out = self._fast(kw)
                    if out is not None:
                        return out
            except Exception as exc:
                # No user text or audio in diagnostics. Retire incompatible graphs.
                self.error = type(exc).__name__
                self._graphs.clear()
        self.fallbacks += 1
        return self.original(*args, **kw)


def install(model):
    """Install once on this Qwen3TTSModel instance only. Returns live counters."""
    predictor = model.model.talker.code_predictor
    installed = getattr(predictor.generate, "__self__", None)
    if isinstance(installed, Accelerator):
        return installed
    accel = Accelerator(predictor)
    predictor.generate = accel.generate
    return accel
