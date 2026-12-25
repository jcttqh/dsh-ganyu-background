"""Silent local regression. Uses only fixed example lines, no chat or audio device."""
import importlib.util
from pathlib import Path
import io, wave, time, sys

base = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ganyu_hq", base/"main.py")
hq = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hq)
import numpy as np
from scipy.signal import resample_poly
samples = [
    "今天的工作，我们一起慢慢处理吧。",
    "你回来啦，今天也辛苦了。",
    "璃月港的夜景，还是和以前一样美。",
    "等到傍晚，我们再一起去看看山间的风景。",
    "谢谢你，今天我很开心。",
    "很抱歉，刚才遇到了一个小问题。",
    "明天要不要一起去看看海？",
    "首先，我们来看看这段代码。",
    "这次的任务已经完成了。",
    "注意这个地方，可能会有风险。"
]

def check():
    old = '--design' in sys.argv
    model = hq.Engine(design=old)
    if not old:
        assert model.anchor is not None
    model.synth("嗯，我在。")
    model.synth("你好，我在听。", emit=lambda b: None)
    metrics = []
    for i, line in enumerate(samples):
        blocks, arrivals = [], []
        t = time.perf_counter()
        def chunk(b):
            arrivals.append(time.perf_counter() - t)
            with wave.open(io.BytesIO(b)) as w:
                assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (40000, 1, 2)
                blocks.append(np.frombuffer(w.readframes(w.getnframes()),'<i2').astype('float32')/32768.)
        last, info = model.synth(line, emit=chunk)
        chunk(last)
        assert not info["partial_error"] and info['packets'] == len(blocks)
        y = np.concatenate(blocks)
        assert np.isfinite(y).all() and .01 < abs(y).max() < .98
        x = resample_poly(y, 2, 5)
        x = x/max(.01,np.max(abs(x)))*.85
        hz = model.convert.encoder.pitch(np.pad(x,(6400,6400)))[40:-40]
        hz = hz[(hz>70)&(hz<650)]
        p10, p50, p90 = np.percentile(hz, (10,50,90))
        onset = np.flatnonzero(abs(y)>.008)[0] / 40.
        headroom = np.cumsum([len(b) for b in blocks])/40000.
        slack = min(headroom[:-1] - (np.asarray(arrivals[1:]) - arrivals[0]),default=2.)
        first = arrivals[0] * 1000
        metrics.append([p50, p90-p10, first, first+onset, slack])
        print(i,info['speaker'],hq.mood(line),np.round(metrics[-1],2),flush=True)
    arr = np.array(metrics)
    print('Columns: F0 median Hz, 10-90 range Hz, first block ms, onset ms, playback headroom s')
    print('mean',np.round(arr.mean(0),2),'std',np.round(arr.std(0),2))
    print('min',np.round(arr.min(0),2),'max',np.round(arr.max(0),2))

if __name__ == '__main__':
    check()
