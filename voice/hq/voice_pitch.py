"""Causal pitch-register correction. All values measured at RVC's 100 Hz."""
import numpy as np

# Local reference's voiced-frame median, measured with the same RMVPE frontend.
REFERENCE_HZ = 271.4

class Register:
    def __init__(self, style):
        self.center = REFERENCE_HZ * 2**({'warm': .22, 'focused': -.23}.get(style, 0.) / 12.)
        self.previous = None
        self.committed = 0
        self.raw = np.empty(0, dtype=np.float32)

    def apply(self, hz, context, frames, base):
        # Ignore reflected padding, silence and implausible octave estimates.
        # Use the whole prefix, not an independent normalization per buffer.
        original = hz[context:context+frames].copy()
        self.raw = np.concatenate((self.raw[:base], original))
        voiced = self.raw[(self.raw > 135.) & (self.raw < 445.)]
        prior = self.previous
        if len(voiced) >= 10:
            center = float(np.median(voiced))
            distance = 12*np.log2(self.center / center)
            # The first syllable can be unusually high or low. Increase
            # confidence as a longer span of voiced speech becomes available.
            confidence = min(1., .70 + len(voiced)/430.)
            goal = float(np.clip(.89 * confidence * distance, -3.0, 3.0))
        else:
            goal = prior if prior is not None else 0.
        # Offset every note equally. Hold the previous correction across the
        # published overlap, then ease towards the new register over 240 ms.
        if prior is None:
            hz *= 2**(goal / 12.)
        else:
            first = self.committed - base + context
            u = np.clip((np.arange(len(hz))-first) / 24., 0., 1.)
            adj = prior + (goal-prior) * u*u*(3.-2.*u)
            hz *= np.exp2(adj/12.).astype(np.float32)
        self.previous = goal
