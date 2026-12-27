#!/usr/bin/env bash
# Opt in to GPT-6.2 Sol for the synthetic shops benchmarks.
set -euo pipefail
if [[ $# == 0 || -z ${OPENAI_API_KEY:-} ]]; then
    echo "Set OPENAI_API_KEY and pass a synthetic benchmark command." >&2
    exit 2
fi
export PAGEREFLEX_MODEL_PROVIDER=openai
exec "$@"
