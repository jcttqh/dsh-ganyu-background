"""Local equivalence and timing check. No generated audio or saved prompts."""
import importlib.util
from pathlib import Path
import sys
import time

here = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("test_hq", here / "main.py")
hq = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hq)
import torch
import fast_codes

@torch.inference_mode()
def check(engine, original):
    predictor = engine.model.model.talker.code_predictor
    predictor.generate = original
    torch.manual_seed(1049)
    weights = predictor.model.codec_embedding[0].weight
    inputs = torch.randn((3, 2, weights.shape[1]), device=weights.device, dtype=weights.dtype)
    kw = dict(inputs_embeds=inputs[:1], max_new_tokens=15, do_sample=True,
              top_k=48, top_p=.98, temperature=.86, output_hidden_states=True,
              return_dict_in_generate=True)
    accel = fast_codes.install(engine.model)
    assert fast_codes.install(engine.model) is accel
    print("device", torch.cuda.get_device_name(), weights.dtype, predictor.config._attn_implementation)
    print("matched", accel._matches(kw), "eos", predictor.generation_config.eos_token_id)
    matched = 0
    max_diff = 0.
    for i in range(3):
        kw["inputs_embeds"] = inputs[i:i+1]
        seed = 1217 + i
        torch.manual_seed(seed)
        expected = original(**kw)
        ref_state = torch.cuda.get_rng_state()
        torch.manual_seed(seed)
        torch.cuda.synchronize()
        start = time.perf_counter()
        got = predictor.generate(**kw)
        torch.cuda.synchronize()
        elapsed = time.perf_counter() - start
        if not accel.hits:
            print("fallback", accel.error)
            if accel.error:
                fast_codes._Replay(predictor, inputs[:1], (True, 48, .98, .86))
            raise AssertionError("expected graph replay")
        rng = torch.equal(ref_state, torch.cuda.get_rng_state())
        diff = max(float((a - b).abs().max()) for ra, rb in zip(got.hidden_states, expected.hidden_states)
                   for a, b in zip(ra, rb))
        max_diff = max(diff, max_diff)
        count = int((got.sequences == expected.sequences).sum())
        matched += count
        print("case", i, "matches", count, "hidden_max", diff, "rng", rng, "seconds", round(elapsed, 4))
        assert count == 15 and rng and diff == 0.
        assert len(got.past_key_values.layers) == len(expected.past_key_values.layers)
        for layer, ref in zip(got.past_key_values.layers, expected.past_key_values.layers):
            assert torch.equal(layer.keys, ref.keys)
            assert torch.equal(layer.values, ref.values)
        if i == 0:
            old, snapshot = got, expected
    assert torch.equal(old.sequences, snapshot.sequences)

    def bench(fn, count):
        torch.cuda.synchronize()
        t = time.perf_counter()
        for _ in range(count):
            fn(**kw)
        torch.cuda.synchronize()
        return (time.perf_counter() - t) * 1000 / count

    slow, fast = bench(original, 6), bench(predictor.generate, 50)
    print("matched", matched, "max_error", max_diff, "official_ms", round(slow, 3),
          "graph_ms", round(fast, 3), "speedup", round(slow/fast, 2))
    other = {**kw, "max_new_tokens": 3}
    torch.manual_seed(721)
    expected = original(**other)
    torch.manual_seed(721)
    got = predictor.generate(**other)
    assert torch.equal(got.sequences, expected.sequences)
    assert accel.fallbacks == 1 and accel.captures == 1
    print("PASS", accel.captures, accel.hits, accel.fallbacks)


if __name__ == "__main__":
    engine = hq.Engine()
    print("engine ready", engine.startup)
    predictor = engine.model.model.talker.code_predictor
    original = getattr(predictor.generate.__self__, "original", predictor.generate)
    while True:
        stamp = Path(fast_codes.__file__).stat().st_mtime_ns
        try:
            check(engine, original)
            break
        except Exception:
            if "--watch" not in sys.argv:
                raise
            import traceback
            traceback.print_exc()
        # Optional development mode keeps the single loaded GPU instance alive.
        for _ in range(120):
            time.sleep(1)
            if Path(fast_codes.__file__).stat().st_mtime_ns != stamp:
                break
        else:
            raise SystemExit(1)
        predictor.generate = original
        importlib.reload(fast_codes)
