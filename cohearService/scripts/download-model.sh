#!/usr/bin/env bash
set -euo pipefail
model="${1:-nano}"
case "$model" in
  nano) repo="CohereLabs/cohere-transcribe-2.0-nano"; dir="models/cohere-transcribe-2.0-nano" ;;
  2b) repo="CohereLabs/cohere-transcribe-2.0"; dir="models/cohere-transcribe-2.0" ;;
  *) echo "Usage: $0 nano|2b" >&2; exit 2 ;;
esac
command -v hf >/dev/null || { echo "Install first: python3 -m pip install -U huggingface_hub" >&2; exit 1; }
hf download "$repo" --local-dir "$dir"
