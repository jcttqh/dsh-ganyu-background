#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
if [[ "$(/usr/bin/uname -s)" != Darwin ]]; then
    echo "请在 Apple 芯片的 Mac 上启动。" >&2
    exit 1
fi
if [[ "$(/usr/bin/uname -m)" != arm64 ]]; then
    if [[ "$(/usr/sbin/sysctl -in sysctl.proc_translated 2>/dev/null || true)" == 1 ]]; then
        exec /usr/bin/arch -arm64 /bin/bash ./launch.sh "$@"
    fi
    echo "需要 Apple 芯片，不支持 Intel Mac。" >&2
    exit 1
fi
if (( $(/usr/bin/sw_vers -productVersion | /usr/bin/cut -d. -f1) < 15 )); then
    echo "这版依赖需要 macOS 15 或更新版本。" >&2
    exit 1
fi
unset PYTHONHOME PYTHONPATH VIRTUAL_ENV
export PYTHONNOUSERSITE=1 PYTHONUTF8=1 UV_NO_CONFIG=1 UV_LINK_MODE=copy
backend=${GANYU_BACKEND:-mlx}
case "$backend" in
    mlx|torch) ;;
    *) echo "GANYU_BACKEND 只能是 mlx 或 torch" >&2; exit 1 ;;
esac
runtime="$PWD/.runtime"
envdir="$runtime/$backend"
python="$envdir/bin/python"
requirements="requirements-$backend.txt"
marker="$envdir/.ganyu-lock"
signature="$(/usr/bin/shasum -a 256 "$requirements" prepare_models.py launch.sh)"
mkdir -p "$runtime"
export UV_PYTHON_INSTALL_DIR="$runtime/python" UV_CACHE_DIR="$runtime/cache"
uv="$runtime/uv"
if [[ ! -x "$python" || ! -f "$marker" || "$(cat "$marker")" != "$signature" ]]; then
    echo "正在安装本地语音环境（$backend）。首次需要下载依赖和约 5.1 GB 公共模型。"
    wheel="$runtime/uv-0.14.0.whl"
    expected=facb765f1064d5831935155ff350e181a691aeb57671edac3df03e4fc19c43ee
    if [[ ! -f "$wheel" || "$(/usr/bin/shasum -a 256 "$wheel" | /usr/bin/cut -d' ' -f1)" != "$expected" ]]; then
        /usr/bin/curl --proto '=https' --proto-redir '=https' --retry 3 -fL \
          'https://files.pythonhosted.org/packages/4f/b6/53273f03693939d28b735d44d37dadd578187efefab8f91e1b3fdfb5dbfe/uv-0.14.0-py3-none-macosx_11_0_arm64.whl' -o "$wheel.part"
        if [[ "$(/usr/bin/shasum -a 256 "$wheel.part" | /usr/bin/cut -d' ' -f1)" != "$expected" ]]; then
            echo "uv 安装包校验失败，已停止。" >&2
            exit 1
        fi
        /bin/mv -f "$wheel.part" "$wheel"
    fi
    /usr/bin/unzip -p "$wheel" "uv-0.14.0.data/scripts/uv" > "$uv.part"
    /bin/chmod 700 "$uv.part"
    /bin/mv -f "$uv.part" "$uv"
    if [[ ! -x "$python" ]]; then
        "$uv" venv --managed-python --python 3.12 "$envdir"
    fi
    "$uv" pip sync --python "$python" --no-build "$requirements"
    "$python" -sB -u prepare_models.py --backend "$backend" --fetch --patch
    printf '%s\n' "$signature" > "$marker"
elif [[ "${1:-}" == --benchmark ]]; then
    "$python" -sB -u prepare_models.py --backend "$backend" --fetch --patch
else
    "$python" -sB -u prepare_models.py --backend "$backend" --fetch --quick
fi
exec "$python" -sB -u app.py --backend "$backend" "$@"
