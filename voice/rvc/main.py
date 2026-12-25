"""Local RVC pipe for this user's Ganyu v2 voice. No shell or web services."""
from pathlib import Path
from base64 import b64encode, b64decode
from hashlib import file_digest
from io import BytesIO
import os
import struct
import subprocess
import sys
import time
import wave

BASE = Path(__file__).resolve().parent
sys.path[:0] = [str(BASE / 'packages'), str(BASE)]
os.environ['OPENBLAS_NUM_THREADS'] = '2'
os.environ['OMP_NUM_THREADS'] = '6'
os.environ['MKL_NUM_THREADS'] = '6'
import numpy as np

MODEL = BASE / 'model' / 'ys_ganyu.pth'
INDEX = MODEL.with_suffix('.index')
WEIGHTS_HASH = '17c0c054b60a604f932bb3fa8524c0c5d162b2f54179adb6fec012e686090e44'
INDEX_HASH = '845f85f3995a4a910eaa292a2635f5d057f85fb9ad7a2ac900a110bca9c3411b'

def verify(path, expected):
    with path.open('rb') as f:
        if file_digest(f, 'sha256').hexdigest() != expected:
            raise ValueError('Voice asset changed')

class Neighbours:
    """Read this one IVF-Flat index as bounded little-endian floats, no object deserialization."""
    def __init__(self):
        verify(INDEX, INDEX_HASH)
        src = INDEX.read_bytes()
        if src[:4] != b'IwFl' or struct.unpack_from('<IQ',src,4) != (768,27979):
            raise ValueError('Bad IVF header')
        self.centers = np.frombuffer(src,'<f4',717*768,98).reshape(717,768)
        self.norm = np.sum(self.centers**2,axis=1)
        sizes = struct.unpack_from('<717Q',src,2202751+12)
        pos = 2202751+12+717*8
        self.bins = []
        for n in sizes:
            x = np.frombuffer(src,'<f4',n*768,pos).reshape(n,768)
            self.bins.append((x,np.sum(x*x,axis=1)))
            pos += n*(768*4+8)
        if pos!=len(src) or sum(sizes)!=27979: raise ValueError('Bad vector sizes')

    def match(self,x):
        near = np.argmin(self.norm[None,:]-2*(x @ self.centers.T),axis=1)
        out = np.empty_like(x)
        for k in np.unique(near):
            loc = np.flatnonzero(near==k)
            z = x[loc]
            v, norm = self.bins[k]
            d = norm[None,:]+(z*z).sum(1,keepdims=True)-2*(z @ v.T)
            idx = np.argpartition(d,min(7,len(v)-1),axis=1)[:,:8]
            w = np.maximum(1e-5,np.take_along_axis(d,idx,axis=1))**(-2)
            w /= w.sum(axis=1,keepdims=True)
            out[loc] = (v[idx]*w[:,:,None]).sum(axis=1)
        return out

class Source:
    def __init__(self):
        self.proc=None
    def say(self,phrase):
        if self.proc is None or self.proc.poll() is not None:
            ps=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
            self.proc=subprocess.Popen([str(ps),'-NoProfile','-NonInteractive','-File',str(BASE.parent/'source.ps1')],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        self.proc.stdin.write(b'1 '+b64encode(phrase.encode('utf-8'))+b'\n')
        self.proc.stdin.flush()
        result=self.proc.stdout.readline().strip().split(b' ',1)
        if len(result)!=2 or result[0]!=b'1' or result[1]==b'ERROR': raise RuntimeError('Source unavailable')
        with wave.open(BytesIO(b64decode(result[1],validate=True)),'rb') as wav:
            if (wav.getnchannels(),wav.getsampwidth(),wav.getframerate()) != (1,2,16000):
                raise ValueError('Expected PCM16 16k mono')
            x=np.frombuffer(wav.readframes(wav.getnframes()),'<i2').astype(np.float32)/32768
        voiced=np.flatnonzero(abs(x)>.002)
        if not voiced.size: raise ValueError('Empty input')
        return x[max(0,voiced[0]-900):voiced[-1]+2700]
    def close(self):
        if self.proc is not None:
            self.proc.stdin.close()
            try: self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired: self.proc.kill()

def wav_bytes(y,sr):
    data=BytesIO()
    with wave.open(data,'wb') as f:
        f.setparams((1,2,sr,len(y),'NONE','PCM'))
        f.writeframes(np.round(np.clip(y,-1,1)*32767).astype('<i2').tobytes())
    return data.getvalue()

class Voice:
    def __init__(self):
        verify(MODEL,WEIGHTS_HASH)
        import torch
        torch.set_num_threads(6)
        torch.set_num_interop_threads(1)
        from synth import Synth
        from acoustic import Acoustic
        self.net=Synth(str(MODEL))
        self.encoder=Acoustic()
        self.index=Neighbours()
        self.source=Source()
        if self.net.version!='v2' or self.net.sr!=40000: raise ValueError('Wrong model')

    def say(self,text):
        raw=self.source.say(text)
        if len(raw)>16000*40: raise ValueError('Too long')
        raw=raw.astype(np.float32)
        raw-=raw.mean()
        raw*=min(3.,.86/np.max(abs(raw)))
        pad=6400
        x=np.pad(raw,(pad,pad+(-len(raw))%320+320),'reflect')
        x[:640]*=np.linspace(0,1,640)
        x[-640:]*=np.linspace(1,0,640)
        feats=self.encoder.features(x,'v2')
        hz=self.encoder.pitch(x)
        n=min(len(hz),2*len(feats))
        hz=hz[:n].astype(np.float32,copy=True)
        # Blend the source articulation with the supplied Ganyu feature bank.
        matched=self.index.match(feats)
        feats2=(.44*matched+.56*feats).repeat(2,axis=0)[:n]
        unvoiced=hz<=0
        feats2[unvoiced]=.32*feats2[unvoiced]+.68*feats.repeat(2,axis=0)[:n][unvoiced]
        mel=1127*np.log1p(hz/700.)
        lo,hi=1127*np.log1p(np.array([50,1100])/700.)
        coarse=np.rint(np.clip(1+(mel-lo)*254/(hi-lo),1,255)).astype(np.int64)
        audio=self.net.infer(feats2,coarse,hz)
        sr=self.net.sr
        trim=pad*sr//16000
        y=audio[trim:trim+round(len(raw)*sr/16000)].astype(np.float32,copy=True)
        if len(y)<sr//15 or not np.isfinite(y).all() or max(abs(y.min()),abs(y.max()))<.0005:
            raise ValueError('Invalid RVC audio')
        y-=y.mean()
        # Restore silence in the gaps, keeping initial and final consonants.
        levels=np.sqrt(np.mean(x.reshape(-1,160)**2,axis=1))
        env=np.convolve(np.minimum(1,levels*840),[.1,.2,.4,.2,.1],'same')
        grid=np.arange(len(y))*(100/sr)+pad//160-.5
        y*=np.interp(grid,np.arange(len(env)),env)
        y*=min(6., .92/float(max(.001,np.max(abs(y)))), .108/float(max(.001,np.sqrt(np.mean(y*y)))))
        y[:320]*=np.linspace(0,1,320)
        y[-800:]*=np.linspace(1,0,800)
        return wav_bytes(y,sr)

def main():
    t=time.monotonic()
    voice=Voice()
    try:
        if '--preview' in sys.argv:
            print('load',round(time.monotonic()-t,2))
            for i,text in enumerate(['你好呀，我是甘雨。今天的工作，也让我来帮忙吧。','这条回复已经完成了。']):
                t=time.monotonic()
                wav=voice.say(text)
                print('synth',round(time.monotonic()-t,2),'duration',round((len(wav)-44)/80000,2))
                if i==0:(BASE.parent/'甘雨试听.wav').write_bytes(wav)
            return
        for line in sys.stdin.buffer:
            key=b'0'
            try:
                ident,body=line.removeprefix(b'\xef\xbb\xbf').strip().split(b' ',1)
                if len(ident)>20 or not ident.isdigit() or len(body)>8192: raise ValueError()
                key=ident
                text=b64decode(body,validate=True).decode('utf-8')
                if not text.strip() or len(text)>128:raise ValueError()
                reply=b64encode(voice.say(text))
            except Exception:
                reply=b'ERROR'
            sys.stdout.buffer.write(key+b' '+reply+b'\n')
            sys.stdout.buffer.flush()
    finally:
        voice.source.close()

if __name__=='__main__':
    main()
