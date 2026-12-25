"""Reusable reference for the locally synthesized VoiceDesign line, before RVC."""
from pathlib import Path

import numpy as np
import torch
from safetensors import safe_open
from safetensors.torch import save_file
from qwen_tts.inference.qwen3_tts_model import VoiceClonePromptItem

HERE = Path(__file__).resolve().parent
CACHE = HERE / 'voice_lock.safetensors'


class Speaker:
    @torch.inference_mode()
    def __init__(self, model, make_anchor=False):
        self.model = model
        if make_anchor:
            root = HERE / 'voice'
            ref = np.load(root / 'guide.npy', allow_pickle=False)
            text = (root / 'line.txt').read_text(encoding='utf-8').strip()
            assert ref.ndim == 1 and ref.dtype == np.float32 and np.isfinite(ref).all()
            p = model.create_voice_clone_prompt(ref_audio=(ref, 24000), ref_text=text,
                                                x_vector_only_mode=False)[0]
            # Let the cached reference absorb the inter-sentence pause. This
            # prefix is trimmed off during decoding, never played to the user.
            padded = np.pad(ref,(0,12*1920))
            p.ref_code = model.model.speech_tokenizer.encode([padded],sr=24000).audio_codes[0]
            save_file({'voice':p.ref_spk_embedding.contiguous().cpu(),
                       'codes':p.ref_code.contiguous().cpu()}, str(CACHE),
                      metadata={'transcript':text,'source':'local-voicedesign-4-446','silence_frames':'12'})
        with safe_open(str(CACHE), framework='pt', device='cpu') as f:
            embedding = f.get_tensor('voice')
            codes = f.get_tensor('codes')
            transcript = f.metadata()['transcript']
        if (embedding.shape != (2048,) or not torch.isfinite(embedding).all() or
                codes.ndim != 2 or codes.shape[1]!=16 or not 20 <= len(codes) <= 160 or
                codes.min()<0 or codes.max()>=2048 or not 1 <= len(transcript) <= 160):
            raise ValueError('Invalid local voice reference')
        self.codes = codes.to(model.model.device)
        self.prompt = [VoiceClonePromptItem(self.codes,embedding.to(dtype=model.model.dtype).to(model.model.device),
                                            False,True,transcript)]
        self.pitch_lock = True

    def generate(self, text):
        return self.model.generate_voice_clone(
            text=text, language='Chinese', voice_clone_prompt=self.prompt,
            non_streaming_mode=True, do_sample=True, top_k=45, top_p=.96, temperature=.78,
            repetition_penalty=1.06, subtalker_dosample=True, subtalker_top_k=48,
            subtalker_top_p=.98, subtalker_temperature=.86,
            max_new_tokens=min(495,max(65,6*len(text)+42)))
