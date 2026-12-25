"""Offline Ganyu chat. Fixed Qwen speaker with streaming Ganyu RVC."""
import os, sys, re, time, base64, io, json, wave, contextlib
from pathlib import Path

HERE=Path(__file__).resolve().parent
RVC=HERE.parent/'rvc'
os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
    HF_HUB_DISABLE_PROGRESS_BARS="1", TOKENIZERS_PARALLELISM="false", DO_NOT_TRACK="1",
    OPENBLAS_NUM_THREADS="2", MKL_NUM_THREADS="5", OMP_NUM_THREADS="5",
    HF_HOME=str(HERE/'cache'),NUMBA_CACHE_DIR=str(HERE/'cache/numba'))
# The new GPU installation and the original CPU fallback never share an interpreter.
for name in ['PYTHONPATH','HF_TOKEN','HUGGING_FACE_HUB_TOKEN','TORCH_LOGS','CUDA_LAUNCH_BLOCKING']:
    os.environ.pop(name,None)
local=[str(HERE/d) for d in ['gpu','packages','engine']]+[str(RVC),str(RVC/'packages'),str(HERE)]
sys.path[:0]=local
import numpy as np
import torch

PROMPTS=[
    "年轻成年女性，普通话，声线清亮偏柔，音高稍高，圆润通透，带一点轻盈的气声。像温婉内敛的少女在身边轻声聊天，字音清晰，亲切自然，句中有轻微的呼吸和停顿，尾音轻轻收住。",
    "一位年轻的女性，标准普通话，清甜、纤细而空灵的嗓音，中高音区，柔和细腻，轻微气声。温柔腼腆，很有礼貌，语速舒缓但不拖沓，像在安静地陪伴一位老朋友。日常对话的口吻，咬字清楚。",
    "用年轻女性的声音说标准普通话。声音清澈，空灵，带一点鼻腔共鸣，轻柔的气息，自然稍慢的语速。像一位认真而体贴的秘书对身边熟悉的人说话，语气温婉而真挚，发音轻巧，句尾柔和。",
    "二十多岁年轻女性，标准普通话，清澈温润的中高音，声音轻盈透亮，带一点温柔的气声，音量均匀。像在身旁低声与好友交谈，语调柔软亲切，吐字清晰，语速稍慢，尾音舒展。短句间自然连贯，换气很轻。",
    "清甜空灵、温柔文静的年轻成年女生，普通话标准，发声松弛，音高适中偏高。自然细腻的游戏角色对白，认真体贴，带淡淡笑意。中等偏慢的语速，咬字饱满柔和，呼吸轻缓。"
]
STYLE={
    'neutral':'语气平静，像在耐心讲解。',
    'focused':'略微认真，关切而沉稳，重点字说得清楚一些。',
    'warm':'语气有一点欣喜，带着温柔的浅笑。'
}
# Keep the voice identity and sampling settings repeatable across short sentences.
PROFILE=4
SEED=446
def mood(text):
    if re.search('出错|失败|抱歉|没有成功|不能|无法|异常|注意|很遗憾|风险|损坏|离线|警告|错误|有问题',text):
        return 'focused'
    if re.search('你好|谢谢|喜欢|晚安|早安|陪你|好呀|做好|通过|开心|完成|修好|好消息|没问题|成功',text):
        return 'warm'
    return 'neutral'

def spoken(text):
    text=re.sub(r'<\|[^<>]*\|>', '',text)
    text=re.sub(r'\s+',' ', text).strip()
    # Read bare percentages and common units without inventing commentary.
    text=re.sub(r'(\d+(?:\.\d+)?)\s*[%％]',r'百分之\1',text)
    text=re.sub(r'(?i)(\d+)\s*khz\b',r'\1千赫兹',text)
    text=re.sub(r'(?i)(\d+)\s*hz\b',r'\1赫兹',text)
    if not text or len(text)>160:raise ValueError('Invalid statement')
    if text[-1] not in '。…！？!?，,.；;”’」':text+='。'
    return text

def trim(x,sr):
    x=np.ascontiguousarray(x,dtype=np.float32).reshape(-1)
    if len(x)<sr//8 or len(x)>sr*44 or not np.isfinite(x).all() or np.max(abs(x))<.001:
        raise ValueError('No usable audio')
    peak=np.max(abs(x))
    ii=np.flatnonzero(abs(x)>max(.00045,peak*.002))
    x=x[max(0,ii[0]-int(.078*sr)):ii[-1]+int(.195*sr)]
    return x*min(4.,.84/max(.05,peak))

def stats(phase,**values):
    # Metrics only. Never persist the generated speech or chat text in normal use.
    try:
        p=HERE/'metrics.tmp'
        p.write_text(json.dumps(dict(state=phase,**values),ensure_ascii=True),encoding='ascii')
        os.replace(p,HERE/'metrics.json')
    except OSError:pass

def make_wav(audio):
    buf=io.BytesIO()
    with wave.open(buf,'wb') as f:
        f.setparams((1,2,40000,len(audio),'NONE','PCM'))
        f.writeframes(np.round(np.clip(audio,-1,1)*32767).astype('<i2').tobytes())
    return buf.getvalue()

class Engine:
    def __init__(self,base_path=None,design=False,make_anchor=False):
        t=time.perf_counter()
        if not torch.cuda.is_available():raise RuntimeError('GPU unavailable')
        torch.set_num_threads(5)
        torch.set_num_interop_threads(1)
        torch.backends.cuda.matmul.allow_tf32=True
        from qwen_tts import Qwen3TTSModel
        base=Path(base_path) if base_path else HERE/'base_model'
        locked=not design and (make_anchor or (HERE/'voice_lock.safetensors').is_file())
        self.model=Qwen3TTSModel.from_pretrained(str(base if locked else HERE/'model'),device_map="cuda:0",
            dtype=torch.bfloat16,attn_implementation="sdpa",local_files_only=True,use_safetensors=True)
        self.anchor=None
        if locked:
            from locked_voice import Speaker
            self.anchor=Speaker(self.model,make_anchor)
        from fast_codes import install
        self.accel=install(self.model)
        from fast_talker import install as install_talker
        self.talker_accel=install_talker(self.model)
        self.pipeline=None
        from hifi import Converter
        sys.path[:]=local+[p for p in sys.path if p not in local]
        self.convert=Converter()
        self.convert.net.to("cuda:0")
        self.startup=round(time.perf_counter()-t,2)
        self.count=0

    def guide(self,statement,style,profile):
        if self.anchor is not None:
            return self.anchor.generate(statement)
        return self.model.generate_voice_design(text=statement,language='Chinese',
            instruct=PROMPTS[profile]+STYLE[style],non_streaming_mode=True,
            do_sample=True,top_k=45,top_p=.96,temperature=.78,repetition_penalty=1.06,
            subtalker_dosample=True,subtalker_top_k=48,subtalker_top_p=.98,
            subtalker_temperature=.86,max_new_tokens=min(495,max(65,6*len(statement)+42)))

    @torch.inference_mode()
    def synth(self,text,profile=PROFILE,seed=SEED,emit=None,interrupted=lambda:False):
        if interrupted():raise Superseded()
        if emit is None and self.anchor is not None:
            # File previews and streaming playback use the same pitch curve.
            blocks=[]
            last,info=self.synth(text,profile,seed,emit=blocks.append)
            blocks.append(last)
            samples=np.frombuffer(b''.join(b[44:] for b in blocks),dtype='<i2')
            return make_wav(samples.astype(np.float32)/32767.),info
        start=time.perf_counter()
        statement=spoken(text)
        style=mood(statement)
        torch.manual_seed(seed)
        if emit is not None:
            from stream_voice import Pipeline, Utterance
            if self.pipeline is None:
                self.pipeline=Pipeline(self)
            def publish(audio):
                if not interrupted():emit(make_wav(audio))
            utterance=Utterance(self.pipeline,style,publish,start,seed)
            def collect(module,args,output):
                if interrupted():raise Superseded()
                utterance.collect(module,args,output)
            hook=self.model.model.talker.register_forward_hook(collect)
            try:
                waves,sr=self.guide(statement,style,profile)
                middle=time.perf_counter()
            finally:
                hook.remove()
                if interrupted():
                    for job in utterance.jobs:job.cancel()
                    utterance.jobs[:]=[job for job in utterance.jobs if not job.cancelled()]
                utterance.drain()
            if interrupted():raise Superseded()
            last=utterance.finish(waves[0],sr)
            self.count+=1
            return make_wav(last),dict(profile=profile,generated=self.count,
                speaker="fixed" if self.anchor is not None else "design",
                seconds=round(utterance.samples/40000,3),packets=utterance.packets,
                first_audio_ms=round(utterance.first*1000),
                cuda_graph_steps=self.accel.hits,graph_fallbacks=self.accel.fallbacks,
                backbone_steps=self.talker_accel.hits,backbone_fallbacks=self.talker_accel.fallbacks,
                guide_seconds=round(middle-start,3),total_seconds=round(time.perf_counter()-start,3),
                peak=round(utterance.peak,4),load_seconds=self.startup,partial_error=utterance.partial_error)
        waves,sr=self.guide(statement,style,profile)
        raw=trim(waves[0],sr)
        middle=time.perf_counter()
        audio=self.convert.convert(raw,sr=sr,style=style)
        if not np.isfinite(audio).all() or np.max(abs(audio))<.002:raise RuntimeError('RVC unavailable')
        duration=len(audio)/40000
        elapsed=time.perf_counter()-start
        self.count+=1
        info=dict(profile=profile,generated=self.count,seconds=round(duration,2),
            cuda_graph_steps=self.accel.hits,graph_fallbacks=self.accel.fallbacks,
            guide_seconds=round(middle-start,2),total_seconds=round(elapsed,2),
            peak=round(float(np.max(abs(audio))),4),load_seconds=self.startup)
        return make_wav(audio),info

class Superseded(Exception):
    pass


@contextlib.contextmanager
def interrupt_signal():
    """Receive a per-worker Windows event without a second stdin reader."""
    name=os.environ.pop("GANYU_CANCEL_EVENT", "")
    if os.name!="nt" or not re.fullmatch(r"Local\\Ganyu-Skip-[0-9a-f]{32}",name):
        yield lambda:False
        return
    import ctypes
    from ctypes import wintypes as wt
    api=ctypes.WinDLL("kernel32",use_last_error=True)
    api.OpenEventW.argtypes=[wt.DWORD,wt.BOOL,wt.LPCWSTR]
    api.OpenEventW.restype=wt.HANDLE
    api.WaitForSingleObject.argtypes=[wt.HANDLE,wt.DWORD]
    api.WaitForSingleObject.restype=wt.DWORD
    api.CloseHandle.argtypes=[wt.HANDLE]
    handle=api.OpenEventW(0x00100000,False,name)  # SYNCHRONIZE
    try:
        yield lambda:bool(handle) and api.WaitForSingleObject(handle,0)==0
    finally:
        if handle:api.CloseHandle(handle)


def serve(stream):
    with interrupt_signal() as interrupted:
        return run_worker(stream,interrupted)


def run_worker(stream,interrupted):
    stats('starting')
    try:
        engine=Engine()
        # Compile and capture the exact inference path before the first reply.
        # This warm-up is never played, cached, or treated as a user message.
        stats('warming')
        engine.synth('嗯，我在。')
        engine.synth('你好，我在听。',emit=lambda data:None)
        engine.count=0
    except Exception as e:
        stats('model_error',reason=type(e).__name__)
        raise
    stats('ready',load_seconds=engine.startup,speaker="fixed" if engine.anchor is not None else "design")
    print('GANYU_READY',file=sys.stderr,flush=True)
    for line in sys.stdin.buffer:
        key=b'0'
        try:
            ident,body=line.removeprefix(b'\xef\xbb\xbf').strip().split(b' ',1)
            if len(ident)>20 or not ident.isdigit() or len(body)>8192:raise ValueError()
            key=ident
            text=base64.b64decode(body,validate=True).decode('utf-8')
            stats('synthesizing',generated=engine.count)
            def packet(data):
                stream.write(key+b' +'+base64.b64encode(data)+b'\n')
                stream.flush()
            data,info=engine.synth(text,emit=packet,interrupted=interrupted)
            reply=base64.b64encode(data)
            stats('ready',**info)
        except Superseded:
            # Exactly one terminal record for the retiring request. The UI
            # knows it is draining and won't treat this as a failed model.
            stats('ready',generated=engine.count,interrupted=True)
            reply=b'ERROR'
        except Exception as e:
            stats('error',reason=type(e).__name__)
            reply=b'ERROR'
        stream.write(key+b' '+reply+b'\n')
        stream.flush()

def audition():
    samples=HERE.parent/'试听'
    samples.mkdir(exist_ok=True)
    engine=Engine()
    print(f'Loaded in {engine.startup}s',flush=True)
    engine.synth('嗯，我在。')
    for name,line in [('01-问候','你好呀，我是甘雨。今天也让我陪你一起工作吧。'),
                      ('02-轻声','如果你觉得累了，我们就停下来，听一会儿风吹过花海的声音吧。'),
                      ('03-认真','刚才遇到了一点小问题，不过不用担心，我会再检查一遍。')]:
        audio,info=engine.synth(line)
        (samples/(name+'.wav')).write_bytes(audio)
        print(info,flush=True)

if __name__=='__main__':
    if '--preview' in sys.argv:audition()
    elif '--check' in sys.argv:
        from qwen_tts import Qwen3TTSModel
        from hifi import Converter
        print('imports OK',torch.__version__,torch.cuda.is_available(),torch.cuda.get_device_name(0) if torch.cuda.is_available() else '-')
    else:
        stream=sys.stdout.buffer
        with contextlib.redirect_stdout(sys.stderr):serve(stream)
