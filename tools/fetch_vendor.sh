#!/usr/bin/env bash
# (Re)create build-time inputs under vendor/ (and, unless SKIP_INSTALL=1,
# install flet + node_modules). Needs network to PyPI, npm, GitHub and the
# Pyodide release CDN at *build* time only; the built site never fetches from
# a CDN at run time. Every vendored file is pinned by URL/version and checked
# against SHA-256; files that already match are not downloaded again.
#
#   tools/fetch_vendor.sh                  # local: also pip install flet, npm ci, playwright
#   SKIP_INSTALL=1 tools/fetch_vendor.sh   # CI: vendor/ only
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
FLET=1.1.4
PYODIDE=314.0.7          # the Pyodide that flet-web $FLET bundles (Python 3.14)
NOTO_TAG=Sans2.004       # notofonts/noto-cjk tag of the bundled Noto Sans JP
MANIFEST=20261027        # flet-dev/python-build release used by `flet publish`
PY="${PYTHON:-python}"

sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

# fetch <dest> <url> <sha256>
fetch() {
  local dest="$1" url="$2" want="$3"
  if [ -f "$dest" ] && [ "$(sha256 "$dest")" = "$want" ]; then
    echo "ok      $dest"; return
  fi
  echo "fetch   $dest"
  curl -fsSL --retry 3 -o "$dest.part" "$url"
  local got; got="$(sha256 "$dest.part")"
  if [ "$got" != "$want" ]; then
    rm -f "$dest.part"
    echo "SHA-256 mismatch for $dest: got $got, want $want ($url)" >&2; exit 1
  fi
  mv "$dest.part" "$dest"
}

# verify <file> <sha256>
verify() {
  local got; got="$(sha256 "$1")"
  [ "$got" = "$2" ] || { echo "SHA-256 mismatch for $1: got $got, want $2" >&2; exit 1; }
  echo "ok      $1"
}

if [ "${SKIP_INSTALL:-0}" != 1 ]; then
  "$PY" -m pip install "flet[all]==$FLET"
  npm ci                                        # @electric-sql/pglite (package-lock.json)
fi

mkdir -p vendor/wheels vendor/pyodide vendor/fonts vendor/flet

# pure-Python runtime deps of flet in Pyodide (Emscripten markers drop httpx/oauthlib)
"$PY" -m pip download --quiet --no-deps --only-binary=:all: -d vendor/wheels \
  "flet==$FLET" "repath==0.9.0" "six==1.17.0"
verify vendor/wheels/flet-1.1.4-py3-none-any.whl       5b561830fe4170fca52868865f4f4206a0c57340ccdc1e5424bebcff5e7beca0
verify vendor/wheels/repath-0.9.0-py3-none-any.whl     ee079d6c91faeb843274d22d8f786094ee01316ecfe293a1eb6546312bb6a318
verify vendor/wheels/six-1.17.0-py2.py3-none-any.whl   4721f391ed90541fddacab5acf947aa0d3dc7d27b2e1e8eda2be8970586c3274

# msgpack is a compiled Pyodide package: only in the full Pyodide distribution
whl=msgpack-1.1.2-cp314-cp314-pyemscripten_2026_0_wasm32.whl
fetch "vendor/pyodide/$whl" "https://cdn.jsdelivr.net/pyodide/v$PYODIDE/full/$whl" \
  6f33ca4ae9f5f2bff8759a8b21a7544f7a5a595ad3e848e179eb9f86458dbc22

# Noto Sans JP (SIL OFL 1.1), subset OTF for Japanese
base="https://raw.githubusercontent.com/notofonts/noto-cjk/$NOTO_TAG"
fetch vendor/fonts/NotoSansJP-Regular.otf "$base/Sans/SubsetOTF/JP/NotoSansJP-Regular.otf" \
  dff723ba59d57d136764a04b9b2d03205544f7cd785a711442d6d2d085ac5073
fetch vendor/fonts/NotoSansJP-Bold.otf "$base/Sans/SubsetOTF/JP/NotoSansJP-Bold.otf" \
  1b0edfb500b73a4fa8a4fcaae1bbbd403994e08e73e3e0da37e70d3853f42c5f
fetch vendor/fonts/LICENSE "$base/LICENSE" \
  6a73f9541c2de74158c0e7cf6b0a58ef774f5a780bf191f2d7ec9cc53efe2bf2

# python-build manifest that `flet publish` uses to map Python 3.14 -> Pyodide
fetch "vendor/flet/manifest-$MANIFEST.json" \
  "https://github.com/flet-dev/python-build/releases/download/$MANIFEST/manifest.json" \
  2a11018ef86fa977846e945236d106e9d189d0da965216731a485d5646beaf3b

# optional: headless browser checks
if [ "${SKIP_INSTALL:-0}" != 1 ]; then
  "$PY" -m pip install playwright || true
fi
ls -la vendor/*
