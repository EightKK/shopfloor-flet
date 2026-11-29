# アーキテクチャ

実装の方針、層の分け方、DB 契約と値の型の約束。画面の取り決めは [UI_GUIDELINES.md](UI_GUIDELINES.md)、ビルド・テスト・生成の手順は [DEVELOPMENT.md](DEVELOPMENT.md)。

## 1. 前提

- **試作・要件確認用**。本番運用は想定しない。データは各利用者のブラウザ内（IndexedDB）にあり、端末間で共有しない。
- **静的配信だけ**。サーバー処理・仮想マシン・コンテナを使わない（S3、GitHub Pages など）。
- **自己完結**。実行時に外部（CDN 等）へ取りに行かない。工場のネットワークは外部に出られないことが多いため、Pyodide・PGlite・フォントはビルド成果物に同梱する。
- **Python は標準ライブラリだけ**（Pyodide で動くこと。ネイティブ拡張に依存しない）。
- **設計の正本**：元の設計書（概要設計〈シンプル版の基本設計〉、命名規約・列名対応、工程実績入力画面 第3版。いずれもこのリポジトリには含まない）。表・列の定義はそこから起こした [DATA_MODEL.md](DATA_MODEL.md) を以後の正本とし、設計書に無く補った判断は [DESIGN_NOTES.md](DESIGN_NOTES.md) に番号付きで記録する。

## 2. 全体の構成

```text
ブラウザ（静的ファイルだけ）
  Flutter Web クライアント（CanvasKit で描画）
      ⇅ Flet のプロトコル
  Web Worker 内の Pyodide（Python 3.14）
      ui/  →  services/  →  Database 契約（db/browser.py）
                                  ⇅ JSON 文字列
                              PGlite（PostgreSQL の WASM 版。db/pglite_bridge.mjs から動的 import）
                                  ⇅
                              IndexedDB（/pglite/genpin）

テスト（CPython）
  pytest  →  services/  →  Database 契約（db/node_bridge.py）
                                  ⇅ JSON 行（標準入出力）
                              Node 上の PGlite（tools/pglite_bridge.mjs。メモリ上、snapshot/restore 付き）
```

ブラウザとテストで同じ DB エンジン（PGlite）を使い、同じ値の型で返す。依存は **UI → services → Database 契約** の一方向。

## 3. ディレクトリ

| 場所 | 中身 |
|---|---|
| `src/main.py` | Flet の入口（`ft.run(main)` だけ。本体は `genpin.ui.app`） |
| `src/genpin/db/` | DB 契約（`base.py`）、ブラウザ用（`browser.py`＋`pglite_bridge.mjs`）、テスト用（`node_bridge.py`）、スキーマ適用・アップグレード（`migrate.py`）、自己診断（`selfcheck.py`） |
| `src/genpin/schema/` | `schema.sql`（生成物）、`codes.py`（区分値の正本）、`seed.py`（サンプルデータの正本）、`seed.sql`（生成物） |
| `src/genpin/services/` | 業務ロジック（UI 非依存、async）。公開関数の一覧は [SERVICE_API.md](SERVICE_API.md) |
| `src/genpin/ui/` | シェル（`app.py`）、`context.py`、`theme.py`、`components.py`、`guide.py`、画面（`screens/`） |
| `src/genpin/docs_data/` | 設計閲覧画面の内容（概要・機能一覧・用語集・表定義・図・BPMN） |
| `assets/` | 静的資産（図の SVG、BPMN ファイル）。ビルドで `dist/` 直下に入る |
| `tools/` | ビルド（`build_web.py`）、生成（`gen_*.py`）、画面の確認（`check_web.py`・`check_scenarios.py`）、S3 配置（`deploy_s3.sh`） |
| `tests/` | pytest |
| `vendor/` | ビルドの入力（wheel・フォント・manifest。`tools/fetch_vendor.sh` が取得。git 管理外） |

## 4. DB 契約（`genpin.db.base`）

UI・services は `Database` だけに依存する。

```python
class Database(Protocol):
    async def query(self, sql: str, params: list | None = None) -> list[dict]: ...   # 行の dict（キーは小文字の列名）
    async def execute(self, sql: str, params: list | None = None) -> int: ...       # 影響行数
    async def exec_script(self, sql: str) -> None: ...                              # 複数文（DDL・初期データ）
    def transaction(self) -> AsyncContextManager: ...                               # BEGIN/COMMIT/ROLLBACK
```

- SQL のパラメータは PostgreSQL の `$1, $2, …`。配列は `services/_common.int_array` で `'{1,2,3}'` にし、SQL 側で `$1::bigint[]` と書く。
- 識別子は引用符なしで定義しているので、結果のキーは小文字の列名（`GENPINHYO_NO` → `genpinhyo_no`）。
- `query` は `INSERT … RETURNING` にも使う。`execute` は影響行数を返す（PGlite の `exec()` の affectedRows は累積なので、影響行数は単文から取る）。
- DB のエラーは `DatabaseError`（`message`、`sqlstate`）。`sqlstate` は PostgreSQL の SQLSTATE（23505＝一意制約違反、23514＝CHECK 違反、23P01＝排他制約違反、P0001＝トリガーの RAISE）。
- PGlite は単一接続なので、トランザクションは `asyncio.Lock` で直列化する。`transaction()` の中で同じタスクから呼ぶ操作はロックを待たない（contextvars で判定）。入れ子の `transaction()` は SAVEPOINT になる。

### 実装を足すとき

`BaseDatabase` を継承し、次の3つだけを書く（直列化・入れ子・型変換は基底クラス）。

- `async _raw_query(sql, params) -> list[dict]`
- `async _raw_execute(sql, params) -> int`
- `async _raw_exec_script(sql) -> None`
- 任意：`async _raw_flush() -> None`（永続化を待つ。基底クラスが COMMIT の後とトランザクション外の書き込みの後に呼ぶ）

PGlite は BIGINT・NUMERIC・日付・日時を JS の値にしないよう parsers で文字列のまま受け、Python 側で `convert_rows(fields, rows)` が変換する。パラメータは `encode_params(params)` で JSON にしてから渡す。ブラウザ用は `relaxedDurability: true`（文ごとの IndexedDB 同期を待たず、`_raw_flush` で待つ。DESIGN_NOTES 43）。接続ごとに `SET TIME ZONE 'UTC'`。

### 値の型（返すとき）

| PostgreSQL の型 | Python の型 | 例 |
|---|---|---|
| BIGINT・INTEGER・SMALLINT | `int` | `1802` |
| NUMERIC | `decimal.Decimal`（DB の桁のまま） | `Decimal('2.4800')` |
| TIMESTAMPTZ・TIMESTAMP | ISO 8601 の文字列（UTC、マイクロ秒6桁、`+00:00` 付き） | `'2026-11-27T01:40:00.000000+00:00'` |
| DATE | `'YYYY-MM-DD'` | `'2026-11-27'` |
| BOOLEAN | `bool` | `True` |
| TEXT ほか | `str` | |
| NULL | `None` | |
| 配列 | `list` | |

数量の計算はすべて `Decimal` で行い、float を使わない。

### 値の型（パラメータとして渡すとき。`encode_param`）

| Python | 渡す値 |
|---|---|
| `None`・`bool`・`str` | そのまま |
| `int` | 2^53−1 以下なら数値、超えたら文字列 |
| `Decimal` | 文字列（`format(v, 'f')`） |
| `datetime` | ISO 8601 の UTC 文字列（naive は UTC とみなす） |
| `date` | `'YYYY-MM-DD'` |

### 時刻

- 日時は UTC で保存する。現在時刻は `utcnow()`。テストとサンプルデータ作成では `fixed_clock(dt)`／`set_clock(dt)` で固定する。
- `to_local(dt, 'Asia/Tokyo')` で拠点の時刻に直す（拠点のタイムゾーンは固定オフセットで持つので tzdata 不要）。

## 5. スキーマ

- `schema.sql` は [DATA_MODEL.md](DATA_MODEL.md) から `tools/gen_ddl.py` が作る生成物（70テーブル＋ビュー2）。手で直さない。
- 全テーブルに共通7列（TOUROKUSHA、TOUROKU_NICHIJI、TOUROKU_SHORI、KOUSHINSHA、KOUSHIN_NICHIJI、KOUSHIN_SHORI、SAKUJO_FLG）。
- 主キーは BIGINT の IDENTITY。一意制約は `SAKUJO_FLG = 0` の部分一意インデックス（論理削除した行は対象外）。主キーの連番に意味を持たせない（起動ごとに採番が飛ぶ。§8）。
- 区分値の唯一の定義は `schema/codes.py`。CHECK 制約と M_CODE はここから作る。
- 命名はローマ字の命名規約（例 T_LOT、M_HINMOKU、GENPINHYO_NO）。
- 適用は `genpin.db.migrate`：

| 関数 | 内容 |
|---|---|
| `ensure_schema(db)` | 未適用なら schema.sql と seed.sql を流す。適用済みなら `upgrade` |
| `upgrade(db)` | `UPGRADES` の順に、既存ブラウザの DB へ後から足した表・列を足す |
| `reset_all(db)` | `DROP SCHEMA public CASCADE` で全消去し流し直す（画面の「初期化」） |
| `apply_schema(db, with_seed=True, use_seed_sql=True)` | 空の DB に流す。`use_seed_sql=False` なら seed.py でサービス関数を流して履歴を作る |

## 6. services の約束

- UI 非依存・async・標準ライブラリだけ。第1引数は `db`、登録・更新する関数は第2引数に `user`（利用者コード＝M_USER.LOGIN_ID）。
- TOUROKU_SHORI／KOUSHIN_SHORI にはサービス関数の識別子（例 `KOUTEI_JISSEKI.KAISHI`）を **サービス側が** 入れる。画面は利用者コードを渡すだけ。
- 複数表を更新する関数は内部で1トランザクション。失敗したら何も残らない。
- 業務例外は `errors.GyoumuError`（`code`・`message`・`msg_no`・`level`＝`ERROR`/`WARN`・`detail`）。文言は `errors.MESSAGES` に集約し、工程実績入力画面 第3版 06章の文言と No に合わせる。
- `_common.py` と先頭が `_` の関数は services 内部用。公開関数の docstring から [SERVICE_API.md](SERVICE_API.md) を生成する。

## 7. UI の骨組み

- `ui/app.py`：DB を開く → `migrate.ensure_schema` → シェル（上部バー＋左ナビ＋本文）とハッシュルーティング（`#/…`）。
- 画面は `ui/screens/<名前>.py` に1画面1モジュール。`ROUTE`・`TITLE`・`GROUP`・`ORDER`・`ICON`・`async def build(ctx, params)` を持ち、`screens/__init__.py` の `SCREEN_MODULES` に名前を足すと読み込まれる（読み込めない画面は飛ばしてコンソールに記録し、全体を止めない）。
- `AppContext`（`ui/context.py`）が `db`・`user`・`navigate`・`notify`・`demo_mode` を持つ。
- イベントハンドラの例外はアプリ全体の受け皿（`BaseControl._trigger_event` を包む）で拾い、画面を止めない。

詳細は [UI_GUIDELINES.md](UI_GUIDELINES.md)。

## 8. 既知の制約

- **データはブラウザごと**：IndexedDB はオリジン（スキーム＋ホスト＋ポート）ごと。配信 URL を変えると前のデータは見えなくなる（消えてはいないが別の箱）。シークレットウィンドウでは閉じると消え、容量が逼迫するとブラウザが消すことがある（`navigator.storage.persist()` は未検証）。残したいデータは設定画面でエクスポートする。
- **ID（主キー）が飛ぶ**：ページを閉じても PGlite は正常停止しないため、次の起動でクラッシュリカバリが走り、IDENTITY の採番が起動ごとに 33 程度飛ぶ。データは残る。現品票番号・伝票番号は別の採番なので飛ばない。
- **確認したブラウザ**：Chrome（ヘッドレス、SwiftShader）だけ。Edge・Safari・Firefox、タブレット実機、タッチ操作は未確認。
- **起動時間・サイズ**：配信物は約 75 MB（gzip 換算 約 29 MB）。初回起動 約13秒、2回目以降 約7秒（ヘッドレス Chrome の値。工場の実端末では未計測）。
- **日本語フォント**：Noto Sans JP の Regular だけを同梱し、太字は合成表示。NotoSansJP に無い文字があると Flutter が代替フォント（`assets/fonts/notosans…`）を取りに行き 404 になる（表示には影響なし）。
- **作業リストの「待ち」** は自動では進まない（作業画面の「経過」は作業中のとき1分ごとに進む）。
- **時刻の表示**：JST 固定の箇所がある（タイ拠点の画面でも JST になる箇所がある）。
- **範囲外**：認証（利用者と作業区は上部バーで切り替える）、端末間・利用者間のデータ共有、ラベルの実際の印刷（「印刷しました」と表示するだけ）、外部システムとの実際の連携（模擬）。

## 9. Flet 静的Web出力の制約と回避

実装前の技術検証（2026-11-27、ヘッドレス Chrome・外部ホストを遮断した状態）で分かったことのうち、今も効いているもの。

### 静的出力とビルドの後処理

`flet build web` は Flutter SDK の取得が要るので使わず、pip だけで済む `flet publish --no-cdn` を使う。flet 1.1.4 ではそのままでは動かず、`tools/build_web.py` が次のように直す。

| 問題（flet 1.1.4） | 起きること | 回避 |
|---|---|---|
| `--no-cdn` の index.html が `flet.pyodideUrl="pyodide/pyodide.mjs"` | ワーカーの `import()` が `Failed to resolve module specifier` で失敗（`./` が無い） | `new URL("pyodide/pyodide.mjs", document.baseURI).href` に置き換える |
| app.tar.gz の requirements.txt に必ず `flet==1.1.4` が入る | 実行時に micropip が PyPI へ取りに行き、オフラインで失敗 | requirements.txt を入れずに作り直し、flet・repath・six を `__pypackages__/` に展開。msgpack は Pyodide 用 wheel を `pyodide/` に置く |
| `--no-cdn` では日本語のフォールバックフォント（Google Fonts）が無い | 日本語が豆腐（□）になる | Noto Sans JP を FontManifest.json に `NotoSansJP` として同梱し、テーマを `ft.Theme(font_family="NotoSansJP")` にする |
| `-a` に絶対パスを渡すと無視される | 資産が入らない | 資産はビルドスクリプトが自分で複写する |

使われない実行時ファイル（skwasm 系のレンダラー、`*.symbols`、Node 用の Pyodide、PGlite の .map・.d.ts など）は削る（約 114 MB → 約 75 MB）。Flet を上げるときはこの後処理を見直す。

### Python から PGlite を呼ぶ

- Flet の Python は module Web Worker（python-worker.js）内の Pyodide で動く。`BrowserDatabase.open()` が `pyodide.code.run_js("import(url)")` で `genpin_db/pglite_bridge.mjs` を動的 import し、PGlite も同じワーカーで動く（メインスレッドでの中継は無い）。URL はワーカーの `location` 基準で組むので、サブパス配置でも動く。
- 受け渡しは JSON 文字列だけ。JsProxy や BigInt を Python 側に持ち込まない。
- PGlite の既定の変換では BIGINT が JS の BigInt（`JSON.stringify` が失敗）、timestamptz・date が JS の Date（ミリ秒に丸まる）になる。そのため BIGINT・NUMERIC・DATE・TIMESTAMP・TIMESTAMPTZ は parsers で文字列のまま受け、Python で変換する（§4）。bytea は JSON で崩れるので使わない。
- 当初は文ごとに IndexedDB の同期を待っていたが、SELECT でも1文 30〜50ms かかったため `relaxedDurability` にした（DESIGN_NOTES 43）。

### 画面・ファイル

- Pyodide 内の `print()` はブラウザのコンソールに出ない（Flet が Dart 側へ送る）。ログは `genpin.ui.context.log`。
- SVG の `<text>` は Flutter に登録済みのフォント名でないと豆腐になる。`font-family="NotoSansJP"` を必ず付ける（`sans-serif` や指定なしは不可）。`page.fonts` で後から登録したフォントは SVG には効かない。
- SVG の `<marker>`（矢印の先端）は描画されない。矢印は `<path>`／`<polygon>` で描く。
- 図の拡大・パンは `ft.InteractiveViewer` で動き、SVG は拡大しても鮮明。
- エクスポートは PGlite の `dumpDataDir('gzip')` を `FilePicker.save_file(src_bytes=…)` でダウンロードさせる。インポートは `ft.PickFiles(picker, with_data=True)` で bytes を受け、PGlite を閉じて IndexedDB を消し `loadDataDir` で作り直す。
- Playwright の `context.route()` で通信を横取りすると main.dart.js の読み込みが止まる。外部への通信を遮断して確かめるときは Chrome の `--host-resolver-rules` を使う。

### 配信

- COOP・COEP・CORS のヘッダーは不要（SharedArrayBuffer を使わず、同一オリジンで完結する）。非セキュアな http オリジンでも全機能が動く。
- ルーティングはハッシュ（`#/…`）なので、書き換え規則やエラードキュメントの設定は要らない。
- `--base-url /sub/` でビルドしてサブパスに置いても全機能が動く。
- Content-Type・キャッシュ・圧縮の注意は [DEPLOY.md](DEPLOY.md)。
