#!/usr/bin/env bash
# dist/（ビルド済みの静的サイト）を S3 に置く。拡張子ごとに Content-Type を明示し、Cache-Control は no-cache にする。
#
#   tools/deploy_s3.sh <バケット名> [プレフィクス] [--dist DIR] [--dry-run] [--delete] [--profile NAME] [--region REGION]
#
#   例）tools/deploy_s3.sh my-genpin-bucket                 # バケットの直下に置く
#       tools/deploy_s3.sh my-genpin-bucket genpin --dry-run # s3://my-genpin-bucket/genpin/ に置く（試し。何も送らない）
#       tools/deploy_s3.sh my-genpin-bucket genpin --delete  # 置いたあと、dist に無いファイルを消す
#
# - プレフィクス（サブパス）に置くときは、同じパスでビルドすること：python3 tools/build_web.py --base-url /genpin/
# - app.tar.gz は Content-Type: application/gzip とし、Content-Encoding は付けない（付けるとブラウザが展開してしまい、
#   Pyodide 側の展開が失敗する）。どのファイルにも Content-Encoding は付けない。
# - index.html は最後に送る（新しい index.html が古いファイルを読みに行く時間を短くする）。
# - 必要なもの：AWS CLI v2（aws）。認証は通常の AWS CLI の設定（--profile、環境変数など）。
# - 注意：このスクリプトは実際の S3 では動かしていない（偽の aws コマンドで引数だけを確認）。
#   初回は必ず --dry-run で、送る先とファイルを確かめてから実行すること。
set -euo pipefail

usage() { sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

BUCKET=""; PREFIX=""; DIST=""; DRY=""; DELETE=0; AWS_OPTS=()
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage 0 ;;
    --dry-run) DRY="--dryrun"; shift ;;
    --delete) DELETE=1; shift ;;
    --dist) DIST="$2"; shift 2 ;;
    --profile) AWS_OPTS+=(--profile "$2"); shift 2 ;;
    --region) AWS_OPTS+=(--region "$2"); shift 2 ;;
    -*) echo "unknown option: $1" >&2; usage 2 ;;
    *) if [ -z "$BUCKET" ]; then BUCKET="$1"; elif [ -z "$PREFIX" ]; then PREFIX="$1"; else usage 2; fi; shift ;;
  esac
done
[ -n "$BUCKET" ] || usage 2
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIST="${DIST:-$ROOT/dist}"
[ -f "$DIST/index.html" ] || { echo "index.html が見つかりません: $DIST（先に python3 tools/build_web.py）" >&2; exit 2; }
command -v aws >/dev/null 2>&1 || { echo "aws（AWS CLI v2）が見つかりません。インストールしてから実行してください。" >&2; exit 2; }

PREFIX="${PREFIX#/}"; PREFIX="${PREFIX%/}"
DEST="s3://$BUCKET${PREFIX:+/$PREFIX}"
CACHE="no-cache"
echo "送り元: $DIST"
echo "送り先: $DEST/  ${DRY:+（dry-run：何も送らない）}"

# 拡張子 → Content-Type（ここに無い拡張子があれば止める）
TYPES=(
  "*.wasm|application/wasm"
  "*.mjs|text/javascript"
  "*.js|text/javascript"
  "*.json|application/json"
  "*.svg|image/svg+xml"
  "*.png|image/png"
  "*.woff2|font/woff2"
  "*.ttf|font/ttf"
  "*.otf|font/otf"
  "*.data|application/octet-stream"
  "*.bin|application/octet-stream"
  "*.frag|application/octet-stream"
  "*.whl|application/octet-stream"
  "*.zip|application/zip"
  "*.tar.gz|application/gzip"
  "*.bpmn|application/xml"
  "*.txt|text/plain; charset=utf-8"
)
known_ext() {
  case "$1" in
    *.wasm|*.mjs|*.js|*.json|*.svg|*.png|*.woff2|*.ttf|*.otf|*.data|*.bin|*.frag|*.whl|*.zip|*.tar.gz|*.bpmn|*.txt|*.html) return 0 ;;
    *) return 1 ;;
  esac
}
# 拡張子の無いファイル（Flutter の assets/NOTICES など）は個別に text/plain で送る
NOEXT=()
UNKNOWN=()
while IFS= read -r -d '' f; do
  rel="${f#"$DIST"/}"
  base="$(basename "$rel")"
  if [[ "$base" != *.* ]]; then NOEXT+=("$rel"); elif ! known_ext "$base"; then UNKNOWN+=("$rel"); fi
done < <(find "$DIST" -type f -print0)
if [ ${#UNKNOWN[@]} -gt 0 ]; then
  echo "Content-Type を決めていない拡張子のファイルがあります。TYPES に足してください：" >&2
  printf '  %s\n' "${UNKNOWN[@]}" >&2
  exit 3
fi

# 1) index.html 以外を拡張子ごとに送る（cp --recursive は毎回送る。Content-Type を確実に付け直すため sync は使わない）
for t in "${TYPES[@]}"; do
  pat="${t%%|*}"; ct="${t#*|}"
  # *.js の指定で *.mjs が二重にならないよう、*.js のときは *.mjs を外す（*.json は別の拡張子なので当たらない）
  extra=()
  [ "$pat" = "*.js" ] && extra=(--exclude "*.mjs")
  # *.gz は app.tar.gz だけ。*.tar.gz の指定に当たる
  aws "${AWS_OPTS[@]}" s3 cp "$DIST" "$DEST" --recursive $DRY --only-show-errors \
    --exclude "*" --include "$pat" "${extra[@]}" --exclude "index.html" \
    --content-type "$ct" --cache-control "$CACHE" --metadata-directive REPLACE
done
for rel in "${NOEXT[@]}"; do
  aws "${AWS_OPTS[@]}" s3 cp "$DIST/$rel" "$DEST/$rel" $DRY --only-show-errors \
    --content-type "text/plain; charset=utf-8" --cache-control "$CACHE" --metadata-directive REPLACE
done
# 2) 最後に index.html
aws "${AWS_OPTS[@]}" s3 cp "$DIST/index.html" "$DEST/index.html" $DRY --only-show-errors \
  --content-type "text/html; charset=utf-8" --cache-control "$CACHE" --metadata-directive REPLACE

# 3) 任意：dist に無いファイルを消す（直前に全部送っているので、--size-only の sync は削除だけを行う）
if [ "$DELETE" = 1 ]; then
  aws "${AWS_OPTS[@]}" s3 sync "$DIST" "$DEST" --delete --size-only $DRY
fi

# 4) 確かめ方の例
cat <<EOF
送りました${DRY:+（dry-run）}。確かめ方の例：
  aws s3api head-object --bucket $BUCKET --key ${PREFIX:+$PREFIX/}app.tar.gz      # ContentType=application/gzip、ContentEncoding が無いこと
  aws s3api head-object --bucket $BUCKET --key ${PREFIX:+$PREFIX/}pyodide/pyodide.asm.wasm   # application/wasm
  aws s3api head-object --bucket $BUCKET --key ${PREFIX:+$PREFIX/}genpin_db/pglite_bridge.mjs  # text/javascript
EOF
