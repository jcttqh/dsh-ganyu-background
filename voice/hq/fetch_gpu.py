"""Install pinned official NVIDIA wheels locally with SHA-256 verification."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib, subprocess, sys, time, os
BASE=Path(__file__).resolve().parent
TEMP=BASE/'tmp'
TEMP.mkdir(exist_ok=True)
start=time.monotonic()
for name,size,sha in [('torch',2753196039,'6f367e62fd81b75cdf23ca4b75ced834d2db2cf98d1588ac935bde345de9de23'), ('torchaudio',0,'d7a8f9c8d97e00658b3a867dd639847a1a06191fefe6cd96030cc955cf054cd0')]:
    wheel=TEMP/(name+'-2.11.0+cu128-cp313-cp313-win_amd64.whl')
    url='https://download-r2.pytorch.org/whl/cu128/'+wheel.name.replace('+','%2B')
    def fetch(i):
        lo=i*step;hi=min(lo+step,size)-1
        p=TEMP/(name+'.part.'+str(i))
        if p.exists() and p.stat().st_size==hi+1-lo:return p
        for j in range(5):
            r=subprocess.run(['curl.exe','--silent','--show-error','--fail','--location','--connect-timeout','12','--max-time','130','--range',f'{lo}-{hi}','-o',str(p),url])
            if r.returncode==0 and p.stat().st_size==hi+1-lo:return p
            time.sleep(1+j)
        raise RuntimeError('cannot get part '+str(i))
    if size and not wheel.exists():
        step=16*1024**2
        with ThreadPoolExecutor(max_workers=10) as pool, wheel.with_suffix('.tmp').open('wb') as f:
            for i,p in enumerate(pool.map(fetch,range((size+step-1)//step))):
                f.write(p.read_bytes())
                if i%16==0:print(i,round(f.tell()/1e6,1),'MB',round(f.tell()/1e6/(time.monotonic()-start),1),'MB/s',flush=True)
        wheel.with_suffix('.tmp').replace(wheel)
    if not size and not wheel.exists():
        subprocess.run(['curl.exe','-fsSL','--retry','3','-o',str(wheel),url],check=True)
    with wheel.open('rb') as f: assert hashlib.file_digest(f,'sha256').hexdigest()==sha
    print(name,'verified',flush=True)
    subprocess.run([sys.executable,'-I','-m','pip','install','--no-deps','--no-index','--no-cache-dir','--no-compile','--disable-pip-version-check','--target',str(BASE/'gpu'),str(wheel)],check=True)
    for part in TEMP.glob(name+'.part.*'):
        if part.name.split('.')[-1].isdigit():part.unlink()
