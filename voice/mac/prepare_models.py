"""Pin public model revisions separately from the private speaker assets."""
import argparse
import os
from pathlib import Path
import sys
import sysconfig
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import restore_models as files

REV = "a6eb4f68e4b056f1215157bb696209bc82a6db48"
BASE = f"https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16/resolve/{REV}"
MLX_ONLY = {
    "model.safetensors": (3857414009, "81fb76175ff74e69be25fef2cc3e54f016df3034f1514c8e1c89da06a3510cff"),
    "config.json": (5317, "39ffdadc03c1a7c7f8116ee8830d6a577ac87039edcbd88759b4fcc4db272070"),
    "model.safetensors.index.json": (38742, "f5bb337c2f77c5046024c7342ed8d6ade28fdfbab862baf9f13269743b920005"),
}


def entries(backend):
    if backend != "mlx":
        return files.assets(ROOT, False)
    assets = {name: (*spec, None) for name, spec in files.PRIVATE.items()}
    assets.update(files.ONNX)
    for name, spec in {**files.BASE, **MLX_ONLY}.items():
        if name.startswith("LICENSE-"):
            continue  # tracked beside the original Base model
        assets["hq/mlx_base/" + name] = (*spec, BASE + "/" + name)
    return assets


def download(target, size, sha, url):
    # Resume large weights across launches. Only verified complete files go live.
    if not os.environ.get("SSL_CERT_FILE"):
        import certifi
        os.environ["SSL_CERT_FILE"] = certifi.where()
    endpoint = os.environ.get("GANYU_HF_ENDPOINT", "https://huggingface.co").rstrip("/")
    parsed = urlsplit(endpoint)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
        raise ValueError("需要有效的 HTTPS 模型源")
    url = url.replace("https://huggingface.co/", endpoint + "/", 1)
    part = files.local(ROOT, str(target.relative_to(ROOT)) + ".part")
    part.parent.mkdir(parents=True, exist_ok=True)
    with part.open("r+b" if part.exists() else "x+b") as f:
        if f.seek(0, 2) > size:
            f.seek(0)
            f.truncate()
        if f.tell() != size:
            files.download(url, f, size)
    try:
        files.verify(part, size, sha)
    except ValueError:
        part.unlink(missing_ok=True)
        raise
    os.link(part, target)
    part.unlink()


def prepare(backend, fetch, full):
    assets = entries(backend)
    for name, (size, sha, url) in assets.items():
        path = files.local(ROOT, name)
        if not path.exists():
            if url is None:
                raise FileNotFoundError("仓库缺少音色文件 " + name)
            if not fetch:
                raise FileNotFoundError("缺少模型 " + name)
            other = files.local(ROOT, name.replace("/mlx_base/", "/base_model/") if backend == "mlx"
                                else name.replace("/base_model/", "/mlx_base/"))
            if other != path and other.is_file() and other.stat().st_size == size:
                files.verify(other, size, sha)
                path.parent.mkdir(parents=True, exist_ok=True)
                os.link(other, path)
            else:
                print(f"下载并核验 {name}  {size/1e6:.1f} MB", flush=True)
                download(path, size, sha, url)
        elif full or url is None:
            files.verify(path, size, sha)
        elif not path.is_file() or path.stat().st_size != size:
            raise ValueError("模型长度异常 " + name)
    total = sum(info[0] for info in assets.values())
    print(f"{len(assets)} 个模型文件准备就绪，合计 {total/1e9:.2f} GB", flush=True)


def patch_local_tokenizer():
    # CPU/MPS fallback only. Patch only the pinned wheel in our isolated venv.
    if sys.prefix == sys.base_prefix:
        raise ValueError("请使用独立的 torch 环境")
    sys.path.insert(0, str(ROOT / "deps"))
    from install import TOKENIZER, patched_source
    target = Path(sysconfig.get_path("purelib")) / TOKENIZER
    original = target.read_bytes()
    new = patched_source(original)
    if new != original:
        target.write_bytes(new)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--backend", choices=["mlx", "torch"], default="mlx")
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--quick", action="store_true")
    p.add_argument("--patch", action="store_true")
    args = p.parse_args()
    if args.patch and args.backend == "torch":
        patch_local_tokenizer()
    prepare(args.backend, args.fetch, not args.quick)
