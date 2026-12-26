#!/usr/bin/env bash
# Linux x86_64, Bash, GNU coreutils, tar, gzip, sed and curl.
# From the repository root, opt in to ~492 MiB of public, pinned downloads:
#   bash benchmarks/shops/with_qwen.sh python3 -m benchmarks.shops.experiment
# The child gets LLAMA_BASE_URL (ending in /v1) and LLAMA_MODEL. No API key.
# Use only synthetic data on an isolated machine. Other local users may access
# the ephemeral loopback port while this command is running.
set -euo pipefail
umask 077

if [[ $# == 0 || $(uname -sm) != "Linux x86_64" ]]; then
    echo "Run on Linux x86_64 with a command and its arguments." >&2
    exit 2
fi

cache=$(realpath -m "${XDG_CACHE_HOME:-$HOME/.cache}/pagereflex/qwen")
root=$(cd "$(dirname "$0")/../.." && pwd -P)
if [[ $cache == "$root" || $cache == "$root/"* ]]; then
    echo "Set XDG_CACHE_HOME to a location outside the checkout." >&2
    exit 2
fi
mkdir -p -- "$cache"
work=$(mktemp -d "$cache/server.XXXXXXXX")
pid=
cleanup() {
    if [[ -n $pid ]]; then
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    fi
    rm -rf -- "$work"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Verify both newly downloaded and cached files before extracting or loading.
# curl -q skips user configuration, including ambient HTTP headers.
fetch() {
    local url=$1 sha=$2 name=${1##*/} file
    file="$cache/$name"
    if [[ ! -f $file ]]; then
        file="$work/$name"
        curl -qfsSL --proto '=https' --proto-redir '=https' --retry 2 \
            --connect-timeout 20 --max-time 300 -o "$file" "$url"
    fi
    if [[ -L $file ]] || ! echo "$sha  $file" | sha256sum -c --status; then
        echo "Checksum mismatch for $name. Inspect or remove the cached file before retrying." >&2
        exit 1
    fi
    if [[ $file == "$work/$name" ]]; then
        mv -fT -- "$file" "$cache/$name"
    fi
}

archive=llama-b13721-bin-ubuntu-x64.tar.gz
model=qwen2.5-0.5b-instruct-q4_k_m.gguf
revision=9217f5db79a29953eb74d5343926648285ec7e67
fetch "https://github.com/ggml-org/llama.cpp/releases/download/b13721/$archive" \
    c88b424a2f51751706c078811b5927c11c2d7d22b720678470d06caf86cad8ac
fetch "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/$revision/$model" \
    74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db
tar -xzf "$cache/$archive" --strip-components=1 -C "$work"

# Start offline, outside the checkout, with no inherited credentials or model settings.
alias_name=qwen2.5-0.5b-instruct
(
    cd "$work"
    exec env -i HOME="$work" PATH=/usr/bin:/bin LD_LIBRARY_PATH="$work" \
        ./llama-server --offline --no-ui --host 127.0.0.1 --port 0 \
        --cors-origins http://127.0.0.1 --model "$cache/$model" --alias "$alias_name" \
        -t 1 -ngl 0 -np 1 -c 4096 --no-cache-prompt --cache-ram 0 --no-context-shift
) </dev/null >"$work/server.log" 2>&1 &
pid=$!

# The pinned server reports its OS-assigned port after binding. Never connect to
# an existing model service simply because it happens to use a default port.
for ((i = 0; i < 300; i++)); do
    kill -0 "$pid" 2>/dev/null || break
    port=$(sed -nE 's|.*listening on http://[^:]+:([0-9]+).*|\1|p' "$work/server.log")
    if [[ $port =~ ^[0-9]+$ ]] && curl -qfs --noproxy '*' --max-time 1 \
        "http://127.0.0.1:$port/health" >/dev/null; then
        # Preserve only tool locations. Neither the benchmark nor its browser
        # subprocesses need ambient CI secrets or repository credentials.
        child_env=(PATH="$PATH" HOME="$HOME" LANG=C.UTF-8 PYTHONUTF8=1 NO_PROXY=127.0.0.1,localhost)
        for var in LC_ALL XDG_CACHE_HOME CARGO_HOME RUSTUP_HOME PLAYWRIGHT_BROWSERS_PATH \
                   AGENT_BROWSER_EXECUTABLE_PATH PAGEREFLEX_CHROMIUM; do
            if [[ -n ${!var:-} ]]; then child_env+=("$var=${!var}"); fi
        done
        env -i "${child_env[@]}" LLAMA_BASE_URL="http://127.0.0.1:$port/v1" \
            LLAMA_MODEL="$alias_name" "$@"
        exit 0
    fi
    sleep 0.2
done
echo "The local llama.cpp server did not become ready." >&2
tail -n 12 "$work/server.log" >&2
exit 1
