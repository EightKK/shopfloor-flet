# 配置手順（GitHub Pages・Amazon S3）

ビルド済みの静的サイト（`dist/`）を配信する手順です。ビルドは [DEVELOPMENT.md](DEVELOPMENT.md) §2。

## 0. GitHub Pages

main に push すると [.github/workflows/pages.yml](../.github/workflows/pages.yml) が、テスト → `tools/fetch_vendor.sh`（`vendor/` はキャッシュ）→ `tools/build_web.py --base-url /<リポジトリ名>/` → GitHub Pages への配置を行います。pull request ではテストだけを流します。

初回だけ、リポジトリの Settings → Pages → Build and deployment の Source を「GitHub Actions」にしてください。

## S3 に置く場合

> **未検証の注意**：以下のコマンド・`tools/deploy_s3.sh`・`docs/terraform/` は実際の AWS では動かしていません（`deploy_s3.sh` は偽の aws コマンドで引数だけを確かめました）。ローカルの静的サーバー・サブパス配置・非セキュアな http オリジンでの動作はヘッドレス Chrome で確かめています（[ARCHITECTURE.md](ARCHITECTURE.md) §9）。初回は必ず dry-run・plan で確かめてから実行してください。

## 1. 前提

- 仮想マシン・コンテナ・サーバー処理は不要です。置くのは静的ファイルだけです（約 75 MB。gzip 換算 約 29 MB）。
- 実行時に外部（CDN 等）へは取りに行きません。S3（または CloudFront）に届けば社内ネットワークだけで動きます。
- データは利用者のブラウザ（IndexedDB）に入ります。S3 に利用者のデータは置かれません。
- 特別なヘッダー（COOP・COEP・CORS）は不要です（SharedArrayBuffer を使わず、同一オリジンで完結するため）。
- 必要なのは「拡張子に合った Content-Type」で配ることだけです。特に `.wasm` と `.mjs`・`.js` を間違えると起動しません。

## 2. 公開方法の選び方

| 方法 | URL | 向いている場面 | 注意 |
|---|---|---|---|
| S3 静的ウェブサイトホスティング | `http://<bucket>.s3-website-<region>.amazonaws.com/` | 手早く試す。社内の検証 | HTTP のみ（HTTPS にならない）。バケットを公開する必要がある。非セキュアな http オリジンでも全機能が動くことはローカルで確認済み |
| CloudFront＋OAC（推奨） | `https://<id>.cloudfront.net/`（独自ドメインも可） | 通常の公開。HTTPS で配る | バケットは非公開のまま。圧縮を CloudFront で掛けられる。docs/terraform/ に最小例 |
| 社内限定 | 上のどちらか | 社外から見せたくない | S3 ウェブサイトなら VPC エンドポイント（ゲートウェイ型）経由や接続元 IP（`aws:SourceIp`）で絞るバケットポリシー。CloudFront なら WAF の IP セット（docs/terraform の `allowed_cidrs`）。社内の出口 IP・プロキシ構成によって選ぶ |

## 3. ビルド

```bash
python tools/build_web.py                     # バケットの直下（または CloudFront のルート）に置くとき
python tools/build_web.py --base-url /genpin/ # URL のサブパス /genpin/ に置くとき（S3 ウェブサイトで s3://bucket/genpin/ に置くなど）
```

- URL のサブパスと `--base-url` は必ずそろえます。ずれると pyodide・PGlite の読み込みに失敗します。
- CloudFront の origin_path（docs/terraform の `site_prefix`）でバケットのプレフィクスを URL のルートに見せる場合は、URL 上はルートなので `--base-url /` のままです。
- ルーティングはハッシュ（`#/koutei-jisseki`）なので、S3 の書き換え規則やエラードキュメントの設定は要りません。

## 4. バケットを作る

### CloudFront＋OAC（推奨）

docs/terraform/ の最小例（S3 バケット＋CloudFront＋OAC、任意で WAF の IP 制限）を使う場合：

```bash
cd docs/terraform
cp terraform.tfvars.example terraform.tfvars   # bucket_name などを直す
terraform init
terraform plan        # 作られるものを確かめる
terraform apply
terraform output      # site_url、bucket、distribution_id
```

手で作る場合の要点：バケットは「パブリックアクセスをすべてブロック」のまま、CloudFront に OAC を作ってオリジンに付け、バケットポリシーで `cloudfront.amazonaws.com` に `s3:GetObject` を `AWS:SourceArn`＝そのディストリビューションの条件付きで許可します。デフォルトルートオブジェクトは `index.html`、ビューワーは HTTPS へリダイレクト、圧縮は有効にします。

### S3 静的ウェブサイトホスティング（HTTP）

```bash
BUCKET=example-genpin-site-123456
REGION=ap-northeast-1
aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" \
  --create-bucket-configuration LocationConstraint="$REGION"
aws s3 website "s3://$BUCKET/" --index-document index.html
# 公開する（全体公開。社内限定にするなら下の Condition を足す）
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=false,RestrictPublicBuckets=false
aws s3api put-bucket-policy --bucket "$BUCKET" --policy '{
  "Version": "2012-10-17",
  "Statement": [{"Sid": "PublicRead", "Effect": "Allow", "Principal": "*",
                 "Action": "s3:GetObject", "Resource": "arn:aws:s3:::'"$BUCKET"'/*"}]}'
```

社内限定にする場合は、上のポリシーの Statement に条件を足します（例：社内の出口 IP だけ）。

```json
"Condition": {"IpAddress": {"aws:SourceIp": ["203.0.113.0/24"]}}
```

VPC 内の端末から VPC エンドポイント（ゲートウェイ型）経由で読ませる場合は `"Condition": {"StringEquals": {"aws:SourceVpce": "vpce-xxxxxxxx"}}` を使います（この場合、S3 ウェブサイトのエンドポイントではなく REST エンドポイントでの参照になるため、社内 DNS・プロキシの構成と合わせて確認が必要です）。

## 5. ファイルを置く

### 補助スクリプト（推奨）

```bash
tools/deploy_s3.sh <バケット名> [プレフィクス] --dry-run   # まず試す（何も送らない）
tools/deploy_s3.sh <バケット名> [プレフィクス]             # 送る
tools/deploy_s3.sh <バケット名> [プレフィクス] --delete    # 送ったあと、dist に無い古いファイルを消す
```

`--profile`・`--region`・`--dist DIR` も使えます。スクリプトがすること：

- 拡張子ごとに `aws s3 cp --recursive --content-type ... --cache-control no-cache --metadata-directive REPLACE` で送る（下の表）。
- 拡張子の無いファイル（`assets/NOTICES`）は text/plain で送る。表に無い拡張子があれば止まる。
- `index.html` を最後に送る。
- どのファイルにも Content-Encoding を付けない。

### Content-Type の一覧

| 拡張子 | Content-Type | 理由・対象 |
|---|---|---|
| .html | text/html; charset=utf-8 | index.html |
| .js・.mjs | text/javascript | Pyodide・PGlite・ワーカーは ES モジュール。JS 以外の型だと読み込みが拒否される |
| .wasm | application/wasm | Pyodide・PGlite・CanvasKit。ストリーミングコンパイルに必要 |
| .json | application/json | FontManifest.json、pyodide-lock.json など |
| .svg | image/svg+xml | 業務フロー・データモデルの図 |
| .png | image/png | アイコン |
| .otf・.ttf・.woff2 | font/otf・font/ttf・font/woff2 | Noto Sans JP、アイコンのフォント |
| .data | application/octet-stream | PGlite の pglite.data |
| .bin・.frag・.whl | application/octet-stream | Flutter の AssetManifest.bin・シェーダー、msgpack の wheel |
| .zip | application/zip | python_stdlib.zip |
| .tar.gz | application/gzip | app.tar.gz（アプリの Python コード）。**Content-Encoding を付けない** |
| .bpmn | application/xml | 業務フローの BPMN ファイル（保存用） |
| .txt・拡張子なし | text/plain; charset=utf-8 | ライセンス文、assets/NOTICES |

### aws s3 sync／cp を直接使う場合

`aws s3 sync` は Content-Type を拡張子から推測します。推測が合わない（`.tar.gz` が `application/x-tar` になる、`.mjs` の扱いが環境で違う など）ことがあるので、拡張子ごとに明示します。例（直下に置く場合）：

```bash
D=dist; DEST=s3://example-genpin-site-123456
O="--recursive --cache-control no-cache --metadata-directive REPLACE"
aws s3 cp $D $DEST $O --exclude "*" --include "*.wasm" --content-type application/wasm
aws s3 cp $D $DEST $O --exclude "*" --include "*.mjs" --include "*.js" --content-type text/javascript
aws s3 cp $D $DEST $O --exclude "*" --include "*.json" --content-type application/json
aws s3 cp $D $DEST $O --exclude "*" --include "*.svg" --content-type image/svg+xml
aws s3 cp $D $DEST $O --exclude "*" --include "*.png" --content-type image/png
aws s3 cp $D $DEST $O --exclude "*" --include "*.woff2" --content-type font/woff2
aws s3 cp $D $DEST $O --exclude "*" --include "*.ttf" --content-type font/ttf
aws s3 cp $D $DEST $O --exclude "*" --include "*.otf" --content-type font/otf
aws s3 cp $D $DEST $O --exclude "*" --include "*.data" --include "*.bin" --include "*.frag" --include "*.whl" \
  --content-type application/octet-stream
aws s3 cp $D $DEST $O --exclude "*" --include "*.zip" --content-type application/zip
aws s3 cp $D $DEST $O --exclude "*" --include "*.tar.gz" --content-type application/gzip   # Content-Encoding は付けない
aws s3 cp $D $DEST $O --exclude "*" --include "*.bpmn" --content-type application/xml
aws s3 cp $D $DEST $O --exclude "*" --include "*.txt" --content-type "text/plain; charset=utf-8"
aws s3 cp $D/assets/NOTICES $DEST/assets/NOTICES --cache-control no-cache --content-type "text/plain; charset=utf-8"
aws s3 cp $D/index.html $DEST/index.html --cache-control no-cache --content-type "text/html; charset=utf-8"   # 最後に
```

### キャッシュ（Cache-Control）

ファイル名にハッシュが付かない（index.html、app.tar.gz、python-worker.js、main.dart.js などは版が変わっても同じ名前）ため、すべて `Cache-Control: no-cache`（使う前に再検証）を基本にします。ブラウザは ETag で再検証し、変わっていなければ 304 で済みます。
長期キャッシュにしたい場合は、版ごとに別のプレフィクス（例 `v20261128/`）に置き、利用者には新しい URL を案内する方法がありますが、IndexedDB はオリジン単位なのでデータは引き継がれます（パスが変わるだけならオリジンは同じ）。

### 圧縮

- S3 は圧縮しません。S3 だけで配ると、初回に約 63 MB（技術検証での計測）を非圧縮で配ります。
- CloudFront の自動圧縮（gzip・brotli）を有効にすると、対象の型のファイルが圧縮されます。自動圧縮には対象のファイルサイズの上限があり（AWS の資料では約 10 MB と記載されていると認識しているが、要確認）、main.dart.js（12 MB）や pyodide.asm.wasm などの大きいファイルは圧縮されない可能性があります。
- 事前に gzip した物に `Content-Encoding: gzip` を付けて置く方法もありますが、**app.tar.gz には絶対に付けない**でください（ブラウザが展開してしまい、Pyodide 側の展開が失敗して起動しません）。この試作では事前圧縮はしていません。

## 6. サブパスに置く

- S3 ウェブサイト：`python tools/build_web.py --base-url /genpin/` でビルドし、`tools/deploy_s3.sh <bucket> genpin` で `s3://<bucket>/genpin/` に置き、`http://<website-endpoint>/genpin/` を開きます。
- CloudFront：`/genpin/` を URL に出す場合、CloudFront のデフォルトルートオブジェクトはルートにしか効かないため、`https://<domain>/genpin/index.html` を案内するか、CloudFront Functions で `/genpin/` → `/genpin/index.html` に書き換えます。URL のルートで配るなら docs/terraform の `site_prefix`（origin_path）を使い、ビルドは `--base-url /` のままにします。
- サブパスでの全機能の動作は、ローカルの静的サーバーで `/genpin/` 配下に置いて確認済みです。

## 7. 更新するとき

1. `python tools/build_web.py`（前回と同じ `--base-url`）
2. `tools/deploy_s3.sh <bucket> [prefix] --dry-run` → `tools/deploy_s3.sh <bucket> [prefix] --delete`
3. CloudFront を使っていて、キャッシュを確実に捨てたいときは無効化：`aws cloudfront create-invalidation --distribution-id <ID> --paths "/*"`（no-cache で置いていれば通常は不要）
4. 利用者には「再読み込み（Ctrl+F5）」を案内します。

## 8. 利用者のデータ（IndexedDB）への影響

- 利用者のデータはブラウザの IndexedDB（データベース名 `/pglite/genpin`）にあり、S3 のファイルを更新しても消えません。
- **配信する URL のオリジン（スキーム＋ホスト＋ポート）を変えると、利用者から見てデータが無くなります**（別の箱になる）。S3 ウェブサイト（http）から CloudFront（https）へ移す、独自ドメインに変えるなどの前に、利用者に設定画面の「エクスポート」で保存してもらい、新しい URL で「インポート」してもらってください。
- 同じオリジンでパス（サブパス）だけ変えた場合は、同じデータが見えます。
- スキーマが変わる版に更新した場合、起動時に `migrate.upgrade` が後から足した列を足します（今の版では分割・統合の理由の列）。前の版でエクスポートしたファイルのインポートでも同じです。
- データを最初の状態に戻すのは、利用者ごとに設定画面の「初期化」です（S3 側からは消せません）。

## 9. 動作確認の手順

1. ブラウザ（Chrome）で URL を開き、「初期データを準備しています」のあとホームが出ること（初回 10〜20 秒程度）。
2. 開発者ツールのコンソールに `[GENPIN] startup ...` と `[GENPIN] ready` が出ること。ネットワークで 4xx・5xx が無いこと（`assets/fonts/notosans…` の 404 は代替フォントの取得で、害は無い）。
3. 工程実績入力で JP1-0004821802 を読み、作業画面が出ること。
4. 再読み込みしてもデータが残ること。
5. 応答ヘッダーの確認（curl でも可）：

```bash
U=https://<domain>/          # またはウェブサイトのエンドポイント
for f in index.html app.tar.gz python-worker.js pyodide/pyodide.mjs pyodide/pyodide.asm.wasm \
         genpin_db/pglite_bridge.mjs genpin_db/pglite/pglite.wasm assets/FontManifest.json; do
  printf '%-34s ' "$f"; curl -sI "$U$f" | tr -d '\r' | grep -iE '^(content-type|content-encoding|cache-control):' | tr '\n' ' '; echo
done
```

期待：`.wasm` は application/wasm、`.mjs`・`.js` は text/javascript、app.tar.gz は application/gzip で **content-encoding が無い**こと（CloudFront の自動圧縮が application/gzip を対象にしないことも、ここで確かめる）、cache-control は no-cache。

## 10. よくある不具合

| 症状 | 原因 | 直し方 |
|---|---|---|
| 真っ白のまま／コンソールに `Failed to load module script ... MIME type` | .mjs・.js が text/javascript 以外（application/octet-stream など） | Content-Type を付け直して置き直す（deploy_s3.sh） |
| `WebAssembly.instantiateStreaming ... Incorrect response MIME type` | .wasm が application/wasm 以外 | 同上 |
| 起動の途中で止まる（Python のコードの展開に失敗。この症状は実際の S3 では未確認） | app.tar.gz に Content-Encoding: gzip が付き、ブラウザが展開済みの物を渡している | Content-Encoding を外して置き直す（`--metadata-directive REPLACE` で上書き） |
| 更新したのに古い画面のまま | ブラウザ・CloudFront のキャッシュ | Cache-Control: no-cache で置き直す、CloudFront の無効化、利用者に Ctrl+F5 |
| pyodide や genpin_db の 404 | `--base-url` と置いたパスが違う | 置くパスに合わせてビルドし直す |
| 403（CloudFront） | OAC・バケットポリシーの不一致、プレフィクス違い | バケットポリシーの SourceArn、origin_path を確かめる |
| 前のデータが見えない | URL のオリジンが変わった | 前の URL でエクスポート → 新しい URL でインポート |
| 日本語が □ になる | assets/fonts/NotoSansJP-Regular.otf か FontManifest.json が置かれていない・型違い | dist を丸ごと置き直す |
