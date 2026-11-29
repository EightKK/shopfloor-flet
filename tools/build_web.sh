#!/usr/bin/env bash
# Build the static site into dist/ (wrapper around tools/build_web.py).
#   tools/build_web.sh                      # src/main.py -> dist/
#   tools/build_web.sh --base-url /genpin/  # for an S3 prefix
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec python3 "$ROOT/tools/build_web.py" "$@"
