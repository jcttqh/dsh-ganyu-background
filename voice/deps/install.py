"""Install or inspect the project's isolated Windows CPython 3.13 environments."""

import argparse
from hashlib import sha256
from importlib.metadata import distributions
from pathlib import Path
import re
import subprocess
import sys
import sysconfig
import tempfile


HERE = Path(__file__).resolve().parent
TARGETS = ("rvc/packages", "hq/packages", "hq/engine", "hq/gpu")
TOKENIZER = Path("qwen_tts/core/tokenizer_25hz/vq/speech_vq.py")
ORIGINAL = "7c68fcba8c508d8a18e2241b563302d1bf46f8ecb1515c59222263d8524bb298"
PATCHED = "f9cbc3904345f573751c40fd1d244004263115c96b18214afb9073aaa2a98974"


def patched_source(data):
    """Only the optional 25 Hz tokenizer uses the external SoX executable."""
    digest = sha256(data).hexdigest()
    if digest == PATCHED:
        return data
    if digest != ORIGINAL:
        raise ValueError(f"Unexpected qwen-tts 0.1.1 tokenizer SHA-256: {digest}")
    data = data.replace(
        b"\nimport sox\n",
        b"\n# Ganyu-Chat: defer the optional CLI probe to the 25 Hz tokenizer that uses it.\n",
        1,
    ).replace(
        b"        self.tfm = sox.Transformer()",
        b"        import sox\n        self.tfm = sox.Transformer()",
        1,
    ) + b"\n"
    if sha256(data).hexdigest() != PATCHED:
        raise ValueError("The generated tokenizer did not match the approved patch.")
    return data


def canonical(name):
    return re.sub("[-_.]+", "-", name).lower()


def lockfile(target):
    return HERE / (target.replace("/", "-") + ".txt")


def expected(target):
    versions = {}
    for line in lockfile(target).read_text(encoding="utf-8-sig").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.fullmatch(r"([a-zA-Z0-9_.-]+)==([a-zA-Z0-9_.+-]+)", line)
        if not match or canonical(match[1]) in versions:
            raise ValueError(f"{target}: invalid or duplicate pin {line!r}")
        versions[canonical(match[1])] = match[2]
    return versions


def verify(directory, target, install=False):
    """Avoid importing torch, reading models or touching the user's Python packages."""
    pinned = expected(target)
    found = {}
    for package in distributions(path=[str(directory)]):
        name = canonical(package.name)
        if name in found:
            raise ValueError(f"{target}: duplicate installation of {name}")
        found[name] = package.version
    wrong = [f"{name}=={version} (found {found.get(name, 'nothing')})"
             for name, version in pinned.items() if found.get(name) != version]
    wrong.extend(f"unexpected {name}" for name in found.keys() - pinned.keys())
    if wrong:
        raise ValueError(f"{target}: " + ", ".join(wrong))
    if target in ("rvc/packages", "hq/gpu"):
        # The Windows CPU wheel omits +cpu from its distribution metadata.
        version = "2.11.0+cpu" if target == "rvc/packages" else "2.11.0+cu128"
        contents = (directory / "torch/version.py").read_text(encoding="utf-8")
        if not re.search(r"""^__version__\s*=\s*['"]""" + re.escape(version) + r"""['"]""",
                         contents, re.MULTILINE):
            raise ValueError(f"{target}: expected torch build {version}")
    if target == "hq/engine":
        path = directory / TOKENIZER
        before = path.read_bytes()
        after = patched_source(before)
        if before != after:
            if not install:
                raise ValueError(f"{target}: tokenizer is unmodified. Use --install to patch it.")
            path.write_bytes(after)
            if sha256(path.read_bytes()).hexdigest() != PATCHED:
                raise ValueError("Tokenizer verification failed after writing.")
        print(f"{target}: verified lazy SoX import, SHA-256 {PATCHED}")
    print(f"{target}: {len(pinned)} package versions verified")


def install_target(root, target):
    directory = root / target
    if directory.exists() and any(directory.iterdir()):
        # Reuse a matching deployment. Never merge an older package tree.
        verify(directory, target, install=True)
        return
    if target == "hq/gpu":
        # This script pins official CUDA 12.8 wheels and verifies their hashes.
        subprocess.run([sys.executable, "-I", "-B", str(root / "hq/fetch_gpu.py")], check=True)
        verify(directory, target)
        return
    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".voice-pip-", dir=directory.parent) as temp:
        staged = Path(temp) / "site"
        subprocess.run([
            sys.executable, "-I", "-B", "-m", "pip", "--isolated", "install",
            "--no-input", "--disable-pip-version-check", "--no-cache-dir",
            "--no-deps", "--no-compile", "--prefer-binary",
            "--target", str(staged), "--requirement", str(lockfile(target)),
        ], check=True)
        verify(staged, target, install=True)
        if directory.exists():
            directory.rmdir()  # Only an empty directory can be replaced.
        staged.rename(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--install", action="store_true", help="Install missing local dependencies.")
    mode.add_argument("--check-only", action="store_true", help="Check existing local files offline.")
    parser.add_argument("--root", type=Path, default=HERE.parent,
                        help="Path containing hq and rvc. Defaults to the parent of deps.")
    parser.add_argument("--standard-only", action="store_true", help="Only process rvc/packages.")
    args = parser.parse_args()
    if (sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 13)
            or sysconfig.get_platform() != "win-amd64" or sysconfig.get_config_var("Py_GIL_DISABLED")):
        parser.error("Use a standard Windows x64 CPython 3.13 interpreter.")
    root = args.root.resolve()
    if not (root / "rvc/main.py").is_file() or (
            not args.standard_only and not (root / "hq/fetch_gpu.py").is_file()):
        parser.error("Choose the voice project directory with --root.")
    errors = []
    for target in TARGETS[:1] if args.standard_only else TARGETS:
        try:
            if args.check_only:
                verify(root / target, target)
            else:
                install_target(root, target)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            errors.append(str(exc))
            if args.install:
                break
    if errors:
        raise SystemExit("\n".join(errors))


if __name__ == "__main__":
    main()
