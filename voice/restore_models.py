#!/usr/bin/env python3
"""核对或补齐甘雨本地语音文件。Python 3.11+，仅使用标准库。

python restore_models.py
python restore_models.py --from-dir "/path/to/Ganyu-Chat"
python restore_models.py --fetch
python restore_models.py --fetch --design

默认检查脚本所在的 voice 目录。只补缺失的文件，已有文件即使损坏也不覆盖。
只有 --fetch 允许下载公共文件。三个专用文件只能从本地目录复制。
"""
import argparse
import hashlib
import http.client
import os
from pathlib import Path
import sys
import tempfile
import time
import urllib.error
import urllib.request


# Exact byte lengths and SHA-256 from the two hq/*/SHA256SUMS manifests.
# No file names or URLs come from an untrusted restore directory.
BASE = {
    "config.json": (4494, "b4f01752d15a488abde3e1ab44723ae4f4b9e68a4037257b098b3737893cc1f9"),
    "generation_config.json": (245, "f1b90b4513f3b34c62851049e2492d7b4c5940daf1276f89c82b8ef04127f3aa"),
    "merges.txt": (1671839, "599bab54075088774b1733fde865d5bd747cbcc7a547c5bc12610e874e26f5e3"),
    "model.safetensors": (3857413744, "38fc7fc51c5e776e840414b6fd443962e9411b9654888fd7913e4da643cb857c"),
    "preprocessor_config.json": (127, "efdde1022ea9d76928bf7a9cd53139138f5ba2e466e837f08f6105ab1af1c119"),
    "speech_tokenizer/config.json": (2336, "ee65bb901c876664ab8707c487157aa1a6ee57c65969b28fb5ec9dc211e68167"),
    "speech_tokenizer/configuration.json": (76, "6bc26d64eb5024b4d1dab5a52371958b429256d6c9d59787f1f5294a54e0cebd"),
    "speech_tokenizer/model.safetensors": (682293092, "836b7b357f5ea43e889936a3709af68dfe3751881acefe4ecf0dbd30ba571258"),
    "speech_tokenizer/preprocessor_config.json": (234, "fcb3805e597e786d4067706e602f6688524640f8d3396790e2e09b5942fcbdfb"),
    "tokenizer_config.json": (7344, "dc3c31c3bdaedd5016382bb3cbe07323026775ad51f5a4fb564505992ae4a670"),
    "vocab.json": (2776833, "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910"),
    "LICENSE-Apache-2.0.txt": (11358, "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"),
}
DESIGN = {
    **BASE,
    "config.json": (4421, "aecd2cc4c1fe9edef1cb7ca7c401685a43879ad43f3f9e883f1c6760b61731e0"),
    "model.safetensors": (3833402552, "391e8db219f292c515297cdceeb43e4eae67cdde35fa57e79a6a8a532fca0522"),
}
QWEN = {
    "hq/base_model": (BASE, "Base", "fd4b254389122332181a7c3db7f27e918eec64e3"),
    "hq/model": (DESIGN, "VoiceDesign", "5ecdb67327fd37bb2e042aab12ff7391903235d3"),
}

# See rvc/core/README.md for provenance and licenses.
ONNX = {
    "rvc/core/contentvec_768l12.onnx": (
        377755911, "cbddd8fa9352b3128df6359e2e3da6be0f9072e768e51e3efc3004e5030ea97f",
        "https://huggingface.co/OpenVoiceOS-Model-Exports/rvc/resolve/7b37aff13712bad07640a3ea22e8d07c1f6ffa9d/contentvec_768l12.onnx",
    ),
    "rvc/core/rmvpe.onnx": (
        185845903, "648e1a7bf3795f39498841d35c2a100ab4997c045e7d5ed555b02aef0f3dfa32",
        "https://huggingface.co/Scicom-intl/rmvpe-onnx/resolve/df25b8a1296f183d0bd8ddabeb616f0dcbf26d54/rmvpe.onnx",
    ),
}
PRIVATE = {
    "hq/voice_lock.safetensors": (16184, "5615121009dd646282673e906ad8307e38dc4a9f2ca06d32be06e247680686bc"),
    "rvc/model/ys_ganyu.pth": (55224572, "17c0c054b60a604f932bb3fa8524c0c5d162b2f54179adb6fec012e686090e44"),
    "rvc/model/ys_ganyu.index": (88383819, "845f85f3995a4a910eaa292a2635f5d057f85fb9ad7a2ac900a110bca9c3411b"),
}


def local(root, name):
    path = root / name
    if path.resolve() != path or path.is_symlink():
        raise ValueError(f"拒绝重定向的路径 {name}")
    return path


def assets(root, design):
    public = dict(ONNX)
    for folder, (records, variant, revision) in QWEN.items():
        if variant == "VoiceDesign" and not design:
            continue
        manifest = local(root, folder + "/SHA256SUMS")
        if manifest.exists():
            expected = {f"{sha}  {name}" for name, (_, sha) in records.items()}
            if set(manifest.read_text(encoding="utf-8-sig").splitlines()) != expected:
                raise ValueError(f"{folder}/SHA256SUMS 与脚本不匹配，请核对仓库版本")
        url = f"https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-{variant}/resolve/{revision}"
        for name, (size, sha) in records.items():
            source = ("https://www.apache.org/licenses/LICENSE-2.0.txt"
                      if name == "LICENSE-Apache-2.0.txt" else f"{url}/{name}")
            public[f"{folder}/{name}"] = (size, sha, source)
    return {**public, **{name: (*spec, None) for name, spec in PRIVATE.items()}}


def verify(path, size, sha):
    if not path.is_file() or path.stat().st_size != size:
        raise ValueError(f"文件类型或长度不符，预期 {size:,} 字节")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
            raise ValueError("SHA-256 不匹配")


def transfer(src, dst, size):
    while chunk := src.read(1024 * 1024):
        if dst.tell() + len(chunk) > size:
            raise ValueError("来源文件超过预期大小")
        dst.write(chunk)
        if dst.tell() % (256 * 1024 * 1024) == 0:
            print(f"  {dst.tell() / size:.0%}", flush=True)


def download(url, dst, size):
    # Retry interrupted public downloads in this run. Some mirrors ignore
    # Range, in which case restart rather than append duplicate bytes.
    for attempt in range(3):
        offset = dst.tell()
        headers = {"User-Agent": "Ganyu-Voice-Restore/1.0"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=90) as src:
                if src.status == 206:
                    if not src.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                        raise ValueError("服务器返回了错误的下载范围")
                elif src.status == 200:
                    dst.seek(0)
                    dst.truncate()
                else:
                    raise ValueError(f"HTTP {src.status}")
                transfer(src, dst, size)
            if dst.tell() == size:
                return
        except urllib.error.HTTPError as exc:
            if exc.code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
            if attempt == 2:
                raise
        if attempt < 2:
            time.sleep(2 ** attempt)
    raise ValueError("下载不完整")


def restore(path, size, sha, source, url):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False)
    part = Path(tmp.name)
    try:
        with tmp:
            if source is not None:
                if not source.is_file() or source.stat().st_size != size:
                    raise ValueError("本地来源文件类型或长度不符")
                with source.open("rb") as src:
                    transfer(src, tmp, size)
            elif url is not None:
                download(url, tmp, size)
            else:
                raise ValueError("缺少本地来源")
        verify(part, size, sha)
        # Both operations publish only if the destination is still absent.
        if os.name == "nt":
            os.rename(part, path)
        else:
            os.link(part, path)
    finally:
        part.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent,
                        help="待检查或还原的 voice 根目录")
    parser.add_argument("--from-dir", type=Path, help="从已有 Ganyu-Chat 根目录复制缺失文件")
    parser.add_argument("--fetch", action="store_true", help="本地缺失时下载公共文件")
    parser.add_argument("--design", action="store_true", help="额外检查或补齐 VoiceDesign 模型")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    source = args.from_dir.resolve() if args.from_dir else None
    if source is not None and not source.is_dir():
        parser.error("--from-dir 需要现有目录")
    try:
        files = assets(root, args.design)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(f"目录 {root}\n共 {len(files)} 个文件，{sum(x[0] for x in files.values()):,} 字节")
    verified = {}
    failed = 0
    for name, (size, sha, url) in files.items():
        try:
            path = local(root, name)
            if path.exists():
                verify(path, size, sha)
                action = "通过"
            else:
                src = local(source, name) if source else None
                if src is not None and not src.exists():
                    src = None
                if src is None and url and args.fetch:
                    src = verified.get(sha)  # Shared tokenizer and vocabulary.
                if src is None and not (args.fetch and url):
                    raise ValueError("缺少专用文件，仅可用 --from-dir 补齐" if url is None
                                     else "缺少公共文件，可用 --from-dir 或 --fetch 补齐")
                print(f"[{'复制' if src else '下载'}] {name}", flush=True)
                restore(path, size, sha, src, url if args.fetch else None)
                action = "已还原并核验"
            verified[sha] = path
            print(f"[{action}] {name}", flush=True)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            failed += 1
            print(f"[失败] {name}  {exc}", file=sys.stderr)
    print(f"通过 {len(files) - failed}/{len(files)}，未通过 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
