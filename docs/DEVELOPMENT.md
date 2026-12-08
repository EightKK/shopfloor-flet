# 開発ガイド

環境の用意、ビルド、テスト、画面の確認、生成物の作り直し。配置は [DEPLOY.md](DEPLOY.md)、Flet 静的出力の制約は [ARCHITECTURE.md](ARCHITECTURE.md) §9。

## 1. 必要なもの

| もの | 版 | 用途 |
|---|---|---|
| Python | 3.13（ブラウザ内は Pyodide の 3.14） | ビルド、テスト、生成ツール |
| flet・flet-cli・flet-web | 1.1.4（`pip install "flet[all]==1.1.4"`） | 静的Web出力 |
| Node.js | 22 | テスト用 DB（Node 上の PGlite） |
| @electric-sql/pglite | 0.6.0（package.json） | DB |
| pytest・pytest-asyncio | requirements-dev.txt | テスト |
| playwright＋Google Chrome | 任意 | 画面の通し確認 |

Windows では文字コードの問題を避けるため `PYTHONUTF8=1` を付ける。`start.bat` は初回に `.venv`（Python 3.13＋flet）を作り、`npm ci` を流し、ビルドしてローカル配信まで行う（終了は `stop.bat`）。

## 2. ビルド

```bash
tools/fetch_vendor.sh                        # 一度だけ。ビルドの入力をそろえる（ネットワークが要る）
python tools/build_web.py                    # src/ → dist/
python tools/build_web.py --base-url /genpin/  # サブパスに置くとき
python -m http.server -d dist 8000           # → http://127.0.0.1:8000/ （file:// では動かない）
```

- `fetch_vendor.sh` は pip で `flet[all]==1.1.4`、npm で PGlite を入れ、`vendor/` に flet・repath・six の wheel、Pyodide 用 msgpack の wheel、Noto Sans JP、python-build の manifest を置く。取得元は版で固定し SHA-256 で照合する。`vendor/` だけ欲しいときは `SKIP_INSTALL=1`。`vendor/` と `node_modules/` があれば以後のビルドはネットワーク不要。
- `.wasm` は `application/wasm`、`.mjs`・`.js` は `text/javascript` で配る必要がある（`python -m http.server` は対応済み）。
- 初回起動は IndexedDB（`/pglite/genpin`）にスキーマとサンプルデータを入れる（「初期データを準備しています」）。ヘッドレス Chrome での目安は初回 12〜13 秒、2回目以降 5〜7 秒。
- データを最初の状態に戻すのは設定画面の「初期化」。ファイルへの保存・読み込みは「エクスポート」「インポート」。

### build_web.py がすること

flet 1.1.4 の `flet publish --no-cdn` の出力に、不具合の回避と同梱のための後処理を掛ける（理由は ARCHITECTURE.md §9）。**この後処理とイベントハンドラ例外の受け皿は Flet の内部に依存するので、Flet を上げるときは build_web.py を見直し `check_web.py safety` で確かめ直す。**

| 段階 | 内容 |
|---|---|
| 1 | `build/stage/` に `src/main.py` と `src/genpin/` を複写（テスト用の `node_bridge.py` と `*.mjs` は除く） |
| 2 | `flet publish --no-cdn` で `dist/` に静的出力 |
| 3 | `app.tar.gz` を作り直す（requirements.txt を入れず `__pypackages__/` に展開。実行時に PyPI を見に行かない） |
| 4 | index.html の pyodideUrl を絶対 URL に直す |
| 5 | 使わない実行時ファイルを削る（skwasm 系、デバッグ記号など） |
| 6 | `dist/genpin_db/` に PGlite と `pglite_bridge.mjs` を置く |
| 7 | Noto Sans JP を `assets/fonts/` に置き FontManifest.json に `NotoSansJP` として登録 |
| 8 | `assets/` の中身を `dist/` 直下へ複写 |
| 9 | `dist/licenses/` に同梱物のライセンス本文と THIRD_PARTY_NOTICES の写しを置く |
| 10 | `dist/build-info.json` に版とサイズを書く |

配信物は約 75 MB（gzip 換算 約 29 MB）。大きい物は pyodide、PGlite、canvaskit、main.dart.js、Noto Sans JP。

## 3. テスト

```bash
npm ci
pip install -r requirements-dev.txt          # flet 1.1.4 も入れておくと UI 部品のテストも流れる（無ければ skip）
python -m pytest                             # 約1分
python -m pytest tests/test_a_flow.py::test_full_flow_1802   # 1件だけ
```

- services・DB 契約・設計閲覧データ・生成物の整合を確かめる。DB は Node 上の PGlite を子プロセスで使う。
- `tests/conftest.py` がセッションで1つの DB に schema.sql＋seed.sql を流して snapshot "base" を取り、テストごとに戻す。
- 時刻は `genpin.db.base.set_clock` で固定する。`assert_balances` で受払の累計＝現在数量を確かめられる。
- 生成物（schema.sql、tables.py、diagrams.py、SVG）が正本から作り直したものと一致することもテストする。正本を直して生成し忘れると落ちる。

## 4. 画面の確認（ヘッドレス Chrome）

```bash
pip install playwright
python tools/check_web.py e2e                # 通し：初回起動→工程実績入力→在庫→移動・出荷・受入→トレース→分割→設計閲覧→エクスポート・初期化・インポート（約6分）
python tools/check_web.py shots --out docs/screenshots   # 主要画面のスクリーンショット（1280×800、約5分）
python tools/check_web.py safety             # わざと例外を起こしてアプリが止まらないこと（#/_shindan）
python tools/check_web.py narrow --width 960 --height 768
python tools/check_web.py timing             # 起動（初回／2回目）と画面を開く時間
python tools/check_web.py ticker             # 作業中の経過が1分ごとに進むこと
python tools/check_web.py ukeharai           # 在庫照会の受払（数量・明細・金額・締めの帯・SAP Fiori風。--width 960 --height 768 でも）
python tools/check_web.py juchu              # 受注（一覧→詳細→引当→出荷準備→倉庫・登録・取込・アラート・在庫照会・3テーマ。--width 960 --height 768 でも）
python tools/check_web.py torikeshi          # 取引の取消（出荷→伝票の詳細の取消・理由必須・取り消せない候補・分割の取消タブ・トレースの取消／無効・倉庫の入口・2テーマ。--width 960 --height 768 でも）
python tools/check_web.py custom --script x.py   # x.py の run(ui) を動かす
```

- アプリは初回起動・初期化でサンプルの日付を今日に合わせて整数の週だけずらす（DESIGN_NOTES 208）。シナリオでは伝票番号・日付・
  月を seed.sql の値（2026年11月）で書き、`check_scenarios.Z(...)`（`genpin.schema.seed_zurashi.zurasu` に今日の週数を渡したもの）で
  ずらした後の値にして使う。e2e は起動ログ `seed-zurashi` の週数がシナリオの見込みと同じことを確かめる。ずらしを切る抜け道は無い。
- Flutter のキャンバス描画なので DOM セレクタは使えない。セマンティクス（読み上げ用 DOM）を有効にし、表示されている文字で部品を探す（座標を決め打ちしない）。シナリオは `tools/check_scenarios.py`。
- 画面は `[GENPIN] ...` の行をコンソールに出し（`genpin.ui.context.log`）、シナリオはその行を待って進む。
- 出力は `build/check/<シナリオ>/`（連番の PNG、console.log、summary.json）。summary.json に外部へのリクエスト（空であること）、HTTP エラー、未処理の例外、確かめた値が出る。
- 実行時間に制限がある環境では、同じ `--profile` で `custom --script` から `S.shots_a(ui)`／`S.shots_b(ui)` や e2e の各段階を分けて呼べる。

## 5. 生成物の作り直し

生成物は手で直さない。正本を直して生成ツールを流す。

| 変えたもの（正本） | 流すもの | 作り直されるもの |
|---|---|---|
| 表・列：`docs/DATA_MODEL.md` | `gen_ddl.py` → `gen_seed_sql.py` → `gen_docs_data.py` → `gen_docs_diagrams.py` | schema.sql、seed.sql、docs_data/tables.py、図 |
| 図：`docs/DIAGRAMS.md` | `gen_docs_diagrams.py` | `assets/docs/dm/*.svg`、docs_data/diagrams.py |
| サンプルデータ `schema/seed.py`、または services | `gen_seed_sql.py` | seed.sql（サービス関数を過去時刻に固定して流した結果のダンプ。マスタも固定の時刻で入れるので決定的：同じ元から作り直しても差分が出ない。`tests/test_zi_seed_zurashi.py` が今の seed.py から作った中身と seed.sql が同じことを確かめる） |
| services の docstring | `gen_service_api.py` | docs/SERVICE_API.md |
| BPMN（`tools/gen_docs_bpmn.py` の中身） | `gen_docs_bpmn.py` | BPMN の SVG・ファイル、docs_data/bpmn_data.py |

ツールはすべて `tools/` にあり `python tools/<名前>` で流す。

- 表を足したら、DIAGRAMS.md のどれかの ER 図の格子に置く（置き忘れると生成が止まる）。
- 既存ブラウザの DB 向けに `src/genpin/db/migrate.py` の `UPGRADES` にも足す。
- 区分値は `src/genpin/schema/codes.py` だけで定義する。
- 業務ロジックの判断を変える・足すときは [DESIGN_NOTES.md](DESIGN_NOTES.md) に番号を振って追記する。

## 6. 画面を足す・手順を変えるとき

- `ui/screens/<名前>.py` を作り、`screens/__init__.py` の `SCREEN_MODULES` に足す。
- `ui/guide.py`（「使い方」とホームの入口）を直す。
- `docs_data/functions.py` の実装状況（`SCREENS`）を直す。
- 見た目と案内は [UI_GUIDELINES.md](UI_GUIDELINES.md) に従う。
