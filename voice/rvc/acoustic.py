"""Offline, speaker-independent front end for RVC v2. No audio or text I/O."""

from hashlib import file_digest
import os
from pathlib import Path

import numpy as np
import onnxruntime as ort


_CORE = Path(__file__).resolve().parent / "core"
_VEC = "contentvec_768l12.onnx"
_F0 = "rmvpe.onnx"
_DIGEST = {
    _VEC: "cbddd8fa9352b3128df6359e2e3da6be0f9072e768e51e3efc3004e5030ea97f",
    _F0: "648e1a7bf3795f39498841d35c2a100ab4997c045e7d5ed555b02aef0f3dfa32",
}


def _load(name, threads):
    path = _CORE / name
    with path.open("rb") as f:
        if file_digest(f, "sha256").hexdigest() != _DIGEST[name]:
            raise ValueError(f"Checksum mismatch for {name}")
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.add_session_config_entry("session.inter_op.allow_spinning", "0")
    # Variable sentence lengths. Do not retain the longest utterance's workspace.
    options.enable_cpu_mem_arena = False
    return ort.InferenceSession(
        str(path), sess_options=options, providers=["CPUExecutionProvider"]
    )


def _mono(wav):
    samples = np.ascontiguousarray(wav, dtype=np.float32)
    if samples.ndim != 1 or not np.isfinite(samples).all():
        raise ValueError("Expected finite mono 16 kHz samples")
    return samples


def _frames(session, wav, count, hop, channels):
    """Limit attention memory on long replies. Both grids start at sample 0."""
    output = np.empty((count, channels), dtype=np.float32)
    names = [slot.name for slot in session.get_inputs()]
    context = 16000 // hop
    block = 12 * context
    for begin in range(0, count, block):
        end = min(begin + block, count)
        first = max(0, begin - context)
        stop = (end + context) * hop if end < count else len(wav)
        chunk = wav[None, first * hop:stop]
        inputs = {names[0]: chunk}
        if "attention_mask" in names:
            # Caller-supplied acoustic padding is valid context, not batch padding.
            inputs["attention_mask"] = np.ones(chunk.shape, dtype=np.int64)
        raw = session.run(None, inputs)[0]
        kept = raw[0, begin - first:end - first]
        if kept.shape != (end - begin, channels):
            raise ValueError(f"Unexpected shape from {names[0]}: {raw.shape}")
        output[begin:end] = kept
    return output


class Acoustic:
    """Reuse one instance per worker. Caller pads and resamples to 16 kHz."""

    def __init__(self, threads=None):
        if threads is None:
            threads = min(6, os.cpu_count() or 1)
        if not isinstance(threads, int) or threads < 1:
            raise ValueError("threads must be a positive integer")
        self._encoder = _load(_VEC, threads)
        self._rmvpe = _load(_F0, threads)

    def features(self, wav, version):
        """Float32 [frames, 768], about 50 Hz, before index search or upsampling."""
        if version != "v2":
            raise ValueError("RVC v2 required. v1 needs a layer-9 encoder with a 256-D projection.")
        x = _mono(wav)
        # Seven unpadded convolutions, effective width 400 and stride 320.
        n = max(0, (len(x) - 400) // 320 + 1)
        return _frames(self._encoder, x, n, 320, 768)

    def pitch(self, wav):
        """Float32 fundamental frequency in Hz, one value per 160 samples."""
        x = _mono(wav)
        n = len(x) // 160
        result = np.zeros(n, dtype=np.float32)
        if not n or not x.any():
            return result
        if len(x) <= 512:  # RMVPE reflect padding requires more than 512 samples.
            x = np.pad(x, (0, 513 - len(x)))
        # The graph includes centered log-mels and emits one extra endpoint.
        scores = _frames(self._rmvpe, x, n, 160, 360)
        # Use RVC's 0.03 threshold. Decode the peak and four neighbors per side.
        voiced = scores.max(axis=1) > 0.03
        if not voiced.any():
            return result
        rows = scores[voiced]
        peaks = rows.argmax(axis=1)
        bins = peaks[:, None] + np.arange(-4, 5)
        weights = np.take_along_axis(np.pad(rows, ((0, 0), (4, 4))), bins + 4, axis=1)
        centers = (bins * weights).sum(axis=1) / weights.sum(axis=1)
        cents = 1997.3794084376191 + 20.0 * centers
        result[voiced] = 10.0 * np.exp2(cents / 1200.0)
        return result
