# アーキテクチャ

実装の方針、層の分け方、DB 契約と値の型の約束。画面の取り決めは [UI_GUIDELINES.md](UI_GUIDELINES.md)、ビルド・テスト・生成の手順は [DEVELOPMENT.md](DEVELOPMENT.md)。

## 1. 前提

- **試作・要件確認用**。本番運用は想定しない。データは各利用者のブラウザ内（IndexedDB）にあり、端末間で共有しない。本番化するときの前提は [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md)。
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

- `schema.sql` は [DATA_MODEL.md](DATA_MODEL.md) から `tools/gen_ddl.py` が作る生成物（76テーブル＋ビュー2。マスタ31・実行19・在庫・系譜14（とビュー2）・共通11。受払表・原価で仕入単価・賃率・月次締め・月次締め明細・月次締めロット、受注で販売単価・受注・受注明細・受注引当、製造指示で製造指示・製造指示充当、使用期限で使用期限変更履歴、設備で装置状態履歴、かんばんでかんばん設定を足した）。手で直さない。
- 全テーブルに共通7列（TOUROKUSHA、TOUROKU_NICHIJI、TOUROKU_SHORI、KOUSHINSHA、KOUSHIN_NICHIJI、KOUSHIN_SHORI、SAKUJO_FLG）。
- 主キーは BIGINT の IDENTITY。一意制約は `SAKUJO_FLG = 0` の部分一意インデックス（論理削除した行は対象外）。主キーの連番に意味を持たせない（起動ごとに採番が飛ぶ。§8）。
- 区分値の唯一の定義は `schema/codes.py`。CHECK 制約と M_CODE はここから作る。
- 命名はローマ字の命名規約（例 T_LOT、M_HINMOKU、GENPINHYO_NO）。
- 適用は `genpin.db.migrate`：

| 関数 | 内容 |
|---|---|
| `ensure_schema(db, kyou=None)` | 未適用なら schema.sql と seed.sql を流す。適用済みなら `upgrade` |
| `upgrade(db)` | `UPGRADES` の順に、既存ブラウザの DB へ後から足した表・列を足す |
| `reset_all(db, kyou=None)` | `DROP SCHEMA public CASCADE` で全消去し流し直す（画面の「初期化」）。ずらした週数を返す |
| `apply_schema(db, with_seed=True, use_seed_sql=True, kyou=None)` | 空の DB に流す。`use_seed_sql=False` なら seed.py でサービス関数を流して履歴を作る |
| `zurashi_shuusuu(db)` | サンプルを何週ずらして入れたか（マスタの登録日時から読む。分からなければ None） |

### サンプルデータの日付（DESIGN_NOTES 208〜213）

- seed.sql は seed.py を 2026年11月の時刻に固定して流した結果（履歴 11/16〜11/27、基準日 `seed.KIJUN_BI`＝2026-11-27、マスタの
  登録日時 `seed.MASTER_NICHIJI`）。生成は決定的で、同じ元からは同じ seed.sql になる。
- 上の3つの関数に `kyou`（今日）を渡すと、seed.sql の**文字列**を流す直前に `schema/seed_zurashi.zurashi_sql` で一様に書き換え、
  日付を「今日 − 基準日」の**整数の週**だけ後ろへずらす（曜日を保つ）。ISO の日付・日時、伝票番号の YYMMDD、会計の連携番号
  `ACC-<拠点>-<YYYYMMDD>`、月次締めの年月（締めた月＝ずらした後の最初の受払の月の前月）が対象。伝票番号・連携の本文・監査ログの
  中の日付も同じだけずれるので食い違わない。7日未満ならずらさない。変換は正規表現1本（約43万文字で数十ミリ秒）。
- アプリの起動（初回）と設定の初期化・空のファイルのインポートは今日（日本の暦日 `seed_zurashi.kyou_jst()`）を渡し、ずらした
  週数を起動ログ `[GENPIN] seed-zurashi {"kyou":…, "shuu":…}` に出す。DB には表を増やさず、ずれたマスタの登録日時で控える
  （`zurashi_shuusuu`）。テスト・seed.sql の生成は `kyou` を渡さない（2026年11月のまま。スナップショット "base" も同じ）。
- 割り切り：入れた後は実際の時間で古くなる（滞留・納期遅れが日ごとに増える）。設定の「初期化」で入れ直せば今日に合う。

## 6. services の約束

- UI 非依存・async・標準ライブラリだけ。第1引数は `db`、登録・更新する関数は第2引数に `user`（利用者コード＝M_USER.LOGIN_ID）。
- TOUROKU_SHORI／KOUSHIN_SHORI にはサービス関数の識別子（例 `KOUTEI_JISSEKI.KAISHI`）を **サービス側が** 入れる。画面は利用者コードを渡すだけ。
- 複数表を更新する関数は内部で1トランザクション。失敗したら何も残らない。
- T_LOT を書くのは `_lot_joutai.lot_touroku`（`_common.create_lot` から）と `lot_koushin(db, user, shori, lot_id, vals)` だけ。書く前に、許される状態の組み合わせと物理状態の遷移（[DATA_MODEL.md](DATA_MODEL.md) の T_LOT「状態の組み合わせ」）を確かめ、外れれば `LOT_JOUTAI_FUSEI` で取引ごと止める。行の条件は CHECK 制約でも守る（DESIGN_NOTES 227）。
- 業務例外は `errors.GyoumuError`（`code`・`message`・`msg_no`・`level`＝`ERROR`/`WARN`・`detail`）。文言は `errors.MESSAGES` に集約し、工程実績入力画面 第3版 06章の文言と No に合わせる。
- `_common.py`・`_hikiate.py` と先頭が `_` の関数は services 内部用。公開関数の docstring から [SERVICE_API.md](SERVICE_API.md) を生成する。

| モジュール | 受け持ち |
|---|---|
| `seizou_shiji` | 製造指示の登録・変更・打切り・取消、一覧・詳細（進み具合と警告をロットから数える）、発行の候補・受注からの作成。`joutai_minaoshi`（完了の付け外し）・`hakkou_kenshou`／`hikitsugi_kenshou`（発行・引継ぎの検証と上限）・`juutou`（製造指示充当の記録）はロットを変えるほかのサービスから呼ぶ |
| `kanban` | かんばんの設定の登録・変更・廃止、一覧・詳細（仕掛・在庫・補充待ちの枚数をロットから数える）。`hakkou_kenshou`（かんばんでの発行の検証）は現品票発行から、`kire_bop_ids`（在庫切れ）は作業リストから呼ぶ |
| `genpinhyo` | 現品票の採番・発行（仕掛開始。製造指示への紐づけ・かんばん）・再発行 |
| `koutei_jisseki` | 作業リスト、着手時の検証、着手・部材照合・中断・再開・不良・完了・取消、保留、リワーク、次の製品への引継ぎ |
| `souchi` | 装置の状態の変更と履歴（`kirikae` が M_SOUCHI の稼働状態を書く唯一の場所）、一覧・履歴・期間の集計。工程実績の中断（装置異常）・再開とマスタ保守の登録から呼ぶ |
| `lot_henkan` | 作業と無関係の分割・統合 |
| `hinshitsu` | 不適合の起票と処置、保留の解除、検査記録（在庫のロットの出荷前検査も）、使用期限の変更と履歴 |
| `idou` | 移動伝票、出荷・受入（受入単価）、法人間ロット対応 |
| `souko` | 出荷のロット配分（受注なし。期限の早い順）・ピッキング・確定・取消、棚卸 |
| `juchu`（＋`_hikiate`） | 受注の登録・変更・打ち切り・取消、ロット引当・再引当・解除、出荷準備、一覧・詳細・警告、販売単価。`_hikiate` は引当の空き・保護・自動解除・付け替えで、ほかのサービスからも呼ぶ |
| `zaiko` | 在庫残高・工程別仕掛・外注先預け・輸送中・経過期間（製造日から）・滞留、引当済・引当可能、使用期限の切れた・近いロット |
| `ukeharai` | 数量の受払表（受払区分→列の対応表 `RETSU`、工程の行と移動の再現）、明細、CSV |
| `genka`・`genka_keisan` | 仕入単価・賃率の引き当て、受入単価の訂正、締めの判定、締めた期間に効く単価・賃率の変更の禁止／総平均の金額（試算・締めた月の保存値）と月次締め（締めの起点のロットの状態も保存） |
| `trace` | 前方・後方の系譜、影響ロットの一括保留 |
| `master`・`hoshu`・`kousei`・`torikomi` | マスタ参照・保守（版・複製・取込）、製品構成、表計算ファイルの読み書きと受注の取込 |
| `kanri`・`kengen` | 監査ログ・カレンダー・連携（模擬）・アラート判定／権限 |

## 7. UI の骨組み

- `ui/app.py`：DB を開く → `migrate.ensure_schema` → シェル（上部バー＋左ナビ＋本文）とハッシュルーティング（`#/…`）。
- 画面は `ui/screens/<名前>.py` に1画面1モジュール。`ROUTE`・`TITLE`・`GROUP`・`ORDER`・`ICON`・`async def build(ctx, params)` を持ち、`screens/__init__.py` の `SCREEN_MODULES` に名前を足すと読み込まれる（読み込めない画面は飛ばしてコンソールに記録し、全体を止めない）。
- `AppContext`（`ui/context.py`）が `db`・`user`・`navigate`・`notify`・`demo_mode` を持つ。
- イベントハンドラの例外はアプリ全体の受け皿（`BaseControl._trigger_event` を包む）で拾い、画面を止めない。
- 画面を移るとき（`Shell.render`）は、前の画面で `page.show_dialog` で開いたダイアログを閉じる（`C.close_all_dialogs`。スナックバーは残す）。Flet の内部の `Page._dialogs` を読むので、Flet を上げたら確かめる。
- スキャン欄のある画面（工程実績入力・移動・品質・倉庫・分割・トレース照会）は本文を `C.set_body` で場面ごとの key つきで載せ、`C.update_body` で送る（使い続けるスキャン欄を送り直さない）。送った後に、Flet が key で突き合わせた部品に付ける `_frozen` の印を外して前の状態の控え（`__prev_*`）を Flet の符号化の関数で作らせ、使い続けている部品を部品表に戻す（`C.after_body_update`。DESIGN_NOTES 275・278）。Flet の内部に頼るので、Flet を上げたら `tests/test_zt_scan_field.py` の `test_set_body_*`・`test_flet_no_naibu_ni_tayoru_tokoro` で確かめる。
- スキャン欄へフォーカスを戻すのは共通部品の仕事（`C.focus_scan_now`・`C.after_body_update`・`C.refocus_scan`）。`C.text_input` の on_focus・on_blur で「今フォーカスを持っている入力欄」を覚え、手放した・ページから消えた後だけ戻す（DESIGN_NOTES 277・280）。画面ごとに `refocus_scan` を足さない。

詳細は [UI_GUIDELINES.md](UI_GUIDELINES.md)。

## 8. 既知の制約

- **データはブラウザごと**：IndexedDB はオリジン（スキーム＋ホスト＋ポート）ごと。配信 URL を変えると前のデータは見えなくなる（消えてはいないが別の箱）。シークレットウィンドウでは閉じると消え、容量が逼迫するとブラウザが消すことがある（`navigator.storage.persist()` は未検証）。残したいデータは設定画面でエクスポートする。
- **ID（主キー）が飛ぶ**：ページを閉じても PGlite は正常停止しないため、次の起動でクラッシュリカバリが走り、IDENTITY の採番が起動ごとに 33 程度飛ぶ。データは残る。現品票番号・伝票番号は別の採番なので飛ばない。
- **確認したブラウザ**：Chrome（ヘッドレス、SwiftShader）だけ。Edge・Safari・Firefox、タブレット実機、タッチ操作は未確認。
- **起動時間・サイズ**：配信物は約 75 MB（gzip 換算 約 29 MB）。初回起動 約13秒、2回目以降 約7秒（ヘッドレス Chrome の値。工場の実端末では未計測）。
- **日本語フォント**：Noto Sans JP の Regular だけを同梱し、太字は合成表示。NotoSansJP に無い文字があると Flutter が代替フォント（`assets/fonts/notosans…`）を取りに行き 404 になる（表示には影響なし）。
- **作業リストの「待ち」** は自動では進まない（作業画面の「経過」は作業中のとき1分ごとに進む）。
- **受払表・原価は締めを起点に計算する**：月次締めのときに、締めた月の終わりのロットの状態（所在・工程・数量・輸送中）を月次締めロットに保存し、受払表（`ukeharai`）と金額（`genka_keisan`）は、最後の締めより後の期間を、その状態と締めの明細（期末の数量・金額・平均単価）を起点にして、起点より後の受払・工程遷移履歴・移動伝票だけを読んで計算する（DESIGN_NOTES 143〜147。結果は全期間から計算したものと同じで、テストで比べている）。残ること：締めより前の期間を含む受払表（開始日が最初の締めの月以前など）と締めた月の明細は、その前の締めの起点か全期間から作るので、古い期間ほど重い。締めの後に起点より前の日時の取引が登録されたロット（と分割・統合でつながるロット）は、次の締めまで毎回そのロットの全期間を読む。締めていない月が続くと、最後の締めから月ごとに総平均を反復で解く（上限 200 回）。ロット（T_LOT）・工程のマスタ・締めの明細は全部読む。締めのたびにロット数ぶんの行（と監査ログ）が増える。実際の量では未計測。
- **締めた後のマスタ変更**：仕入単価・賃率は、有効開始日がその法人の最後に締めた月の末日以前になる登録・変更・削除をマスタ保守（保存・削除・一括取込）で止める（DESIGN_NOTES 148）ので、締めた月の明細（保存した単価と今の賃率で作り直す）は保存値と一致する。単価・賃率を変えるときは次の月の1日以後の有効開始日の行を足す。残ること：SQL で直接マスタを直すと止まらない。工程・工程グループのコードを変えると、締めた月の行のキー（コードで持つ）と合わなくなる。仕入単価マスタを直しても入力済みの受入単価は変わらない。締め戻しは無い。
- **引当の制約**：引当はロットまでで、出荷拠点の良品在庫だけが対象（仕掛・輸送中・他拠点は引き当てられない。完成見込みや入荷予定への引当は無い）。再引当は画面の操作でだけ動き、受入・解除で空いても自動では引き当てない。引当中のロットは着手・統合・移動に使えない（先に引当を外す）。受注は品目の基準単位だけで、消費税・為替・返品は扱わない。
- **受払表の横送り**：受払表は左の2列を固定して数の列だけを横に送る（DESIGN_NOTES 150）。縦の送りを両側で1つにして行がずれないようにした代わりに、見出し行も縦に送られて見えなくなり、横のスクロールバーは表の下端に出る（マウスでは Shift＋ホイール、横ホイール、右端の「›」で送る）。
- **製造指示の制約**：数量は発行する品目の基準単位で、完成品の数への換算・歩留まりは見ない。製造拠点は発行拠点と同じ1つ。進み具合・完了・警告は一覧・詳細を開くたびにロットから数え直す（表に持つのは完了の印だけ）ので、指示とロットが多いと重くなる。遅れ見込みは標準LTの合計で、分岐・負荷・段取りは見ない（DESIGN_NOTES 161〜166）。
- **使用期限・出荷前検査の制約**：期限は日付だけで、所在拠点の暦日で判定する（期限の当日は使える）。製品の期限は製品の有効日数から決め、部材の期限は受け継がない。すでにある引当・配分は期限が切れても自動では外さない（ピッキング・確定で止まる）。出荷前検査は品目のフラグと品質状態（合格・条件付き）だけを見て、どの検査規格で合格したかは問わない（DESIGN_NOTES 169〜176）。
- **装置の状態の制約**：集計は暦時間で、直・シフト・稼働日・計画停止を持たないので稼働率・OEE は出さない（「止まっていなかった割合（暦時間）」だけ）。状態は手で切り替えた時刻で、装置からの自動の取得は無い。過去の行は直せない（理由を直すときは稼働に戻して止め直す）。集計は開くたびに履歴から数える（DESIGN_NOTES 178〜185）。
- **かんばんの制約**：生産指示かんばんだけ（引取り・仕入先・信号かんばん、枚数の算定は範囲外）。枚数は表に持たず、表示・発行のたびに拠点のロットから数える。どのロットがかんばんで発行されたかは持たない（対象品目の製品BOP と所在で数える。DESIGN_NOTES 190〜193）。
- **時刻の表示**：JST 固定の箇所がある（タイ拠点の画面でも JST になる箇所がある）。
- 本番で使うときに作り直すこと（サーバの DB、認証とサービス層での権限の強制、同時更新の守りと採番、ラベル・スキャナ、非機能）は [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md)。
- **範囲外**：認証（利用者と作業区は上部バーで切り替える）、端末間・利用者間のデータ共有、ラベルの実際の印刷（「印刷しました」と表示するだけ）、外部システムとの実際の連携（模擬）、会計の仕訳・請求、基準生産計画（MPS）・所要量計算（MRP）・負荷や能力の計算・日程の自動計画（製造指示は人が登録する）。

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

## 10. システム境界と連携一覧

決定は DESIGN_NOTES 228（2026-12-08）。この章の「いまの状態」は実装（主に `services/kanri.py` の `renkei_sakusei`・`renkei_soushin`・`renkei_ichiran`）に合わせて書く。

### 位置づけ

このアプリは **ERP の下の MES** とする。上位（ERP）から製造指示を受け、現場で作り、実績と在庫の動きを返す。生産計画・購買（発注）・会計は持たない。ロット・仕掛・系譜・品質・設備の状態はこのアプリが正本で、ERP には合計を返す。

| 持つ | 持たない |
|---|---|
| 現品票（ロット）、工程実績、分割・統合、品質（不適合・保留・検査）、トレース、設備の状態、倉庫（ピッキング・棚卸）、かんばん（現場内の補充） | 販売計画・基準生産計画（MPS）・所要量計算（MRP）・発注・入荷予定 |
| 製品BOP・検査規格・作業標準（正本）、品目・取引先の写しと現場用の属性 | 品目・取引先・単価の正本 |
| 製造指示の受け取りと進み具合、出荷・受入の実績 | 原価計算・仕訳・請求・月次の会計の締め（ERP・会計の仕事） |
| 「上位なし」の工場向けの簡易機能：受注と引当、製造指示の手登録、受払の金額と月次締め | |

### 分担

| 領域 | 正本 | このアプリの役割 | このアプリの表・画面 |
|---|---|---|---|
| 品目・取引先・単価 | ERP | 写しを受ける。現場用の属性だけを持つ | M_HINMOKU・M_HINMOKU_TANI_KANSAN・M_TORIHIKISAKI・M_SHIIRE_TANKA・M_HANBAI_TANKA（マスタ保守） |
| 製品BOP・検査規格・作業標準 | このアプリ | 正本として版で保守する。ERP の BOM・工順とは品目コード（ITM_CD・SUB1〜3）と版（HAN）で対応づける | M_SEIHIN_BOP ほか・M_KENSA_KIKAKU・M_SAGYOU_HYOUJUN（マスタ保守・製品構成） |
| 販売計画・基準生産計画・所要量計算・発注 | ERP | 持たない | — |
| 製造指示 | ERP | 受けて工程に展開し、差立てと実績収集を行う | T_SEIZOU_SHIJI（製造指示）。ERP の指図番号は GAIBU_SHIJI_NO |
| 受注・出荷指示 | ERP | 出荷指示を受け、出荷実績を返す | T_SHUKKA・T_SHUKKA_MEISAI（倉庫・移動・出荷・受入）。T_JUCHU 以下は上位なし用 |
| 仕入先からの受入 | 発注は ERP | 受入の実績とロット付けを行い、返す | T_UKEIRE（倉庫） |
| ロット・仕掛・系譜・品質・設備の状態 | このアプリ | 正本 | T_LOT・T_LOT_HENKAN・T_KOUTEI_JISSEKI・T_FUTEKIGOU・T_LOT_HORYUU・T_SOUCHI_JOUTAI_RIREKI ほか |
| 在庫 | ロット別はこのアプリ | ERP には品目×場所の合計を受払として返す | T_LOT_UKEHARAI（受払）・T_LOT（現在数量） |
| 原価・締め | ERP・会計 | 工数・投入・産出・受払を返す | T_KOUTEI_JISSEKI_SAGYOUSHA（工数）・T_LOT_UKEHARAI。T_GETSUJI_SHIME 以下は上位なし用 |

### 連携一覧

いまの状態：**実装済**＝外部とやり取りする／**模擬**＝送るデータを作って送信キュー（T_RENKEI_SOUSHIN）に積み、送信は状態を「送信済」にするだけ（`renkei_soushin`。宛先を止めると失敗）／**未実装**＝無い。実装済のものはまだ無い。送るデータの作成は管理画面の「送るデータを作る」（`renkei_sakusei`）を人が押したときだけで、取引の登録と同時には作らない。受信の表（T_RENKEI_JUSHIN）は一覧（`renkei_ichiran`）だけで、受けたデータを処理する仕組みは無い（サンプルの4件は seed.py が直接入れた例）。

| 連携 | 向き | 内容 | 契機 | キー | 粒度 | いまの状態 |
|---|---|---|---|---|---|---|
| 品目・取引先・単価の写しの受信 | ERP→ | 品目（コード・名称・区分・基準単位・単位換算）、取引先、仕入単価・販売単価 | ERP での登録・変更 | 品目コード（ITM_CD・SUB1〜3）、取引先は GAIBU_CD、単価は取引先×品目×単位×有効開始日 | 1件ずつの差分 | 未実装。いまはマスタ保守の画面と一括取込（`hoshu.hoshu_hozon`・`hoshu.torikomi`）で手で入れる |
| 製造指示の受信 | ERP→ | 品目・製品BOP の版・数量・納期・製造拠点、変更・取消 | ERP での指図の確定・変更 | ERP の指図番号 → T_SEIZOU_SHIJI.GAIBU_SHIJI_NO | 指示1件 | 未実装。いまは製造指示の画面で手で登録する（`seizou_shiji.touroku`。GAIBU_SHIJI_NO は任意・一意でない・参照のみ） |
| 出荷指示の受信 | ERP→ | 出荷先・品目・数量・出荷予定日 | ERP での出荷指示 | ERP の出荷指示番号 → T_SHUKKA.GAIBU_DENPYOU_NO | 出荷指示1件（明細つき） | 未実装。いまは受注の CSV 取込（`torikomi.juchu_torikomi`）か倉庫の配分（`souko.haibun`）を手で行う |
| 入荷予定の受信 | ERP→ | 仕入先・品目・数量・入荷予定日 | ERP での発注 | ERP の発注番号 → T_UKEIRE.GAIBU_DENPYOU_NO | 発注明細 | 未実装（受信一覧にサンプルの例 `PUR-ASN-…` があるだけ） |
| 製造実績の送信 | →ERP | 工数・投入・産出（品目・数量） | 工程の完了 | 指図番号（GAIBU_SHIJI_NO）・工程 | 指示×工程×日 | 指示別は未実装。拠点・日の合計だけ模擬：会計 `ACC-<拠点>-<YYYYMMDD>` の `kousuu_fun`（完了した工程実績の工数の合計）と受払の INPUT・OUTPUT（品目は SUB まで。分割・統合は入れない） |
| 受入実績の送信 | →ERP | 受入番号・仕入先・品目（`hinmoku`＝ITM_CD と `sub1`〜`sub3`）・数量・ロット・仕入先ロット・納品書番号 | 仕入先からの受入 | `PUR-<受入番号>`。参照に相手伝票番号 | 受入1件 | 模擬（購買宛て。取り消した受入は作らない） |
| 出荷実績の送信 | →ERP | 出荷番号・顧客・明細（品目＝`itm_cd`・`sub1`〜`sub3`、表示用の `hinmoku`、ロット・数量）。受注からの出荷は受注番号・行番号・販売単価・金額 | 顧客への出荷の確定 | `SAL-<出荷番号>`。参照に相手伝票番号 | 出荷1件（明細つき） | 模擬（販売管理宛て。顧客向けだけで、グループ法人・外注先への出荷は送らない） |
| 在庫の受払の送信 | →ERP | 受払区分ごとの数量の合計（増減。払は負）。区分は受払区分（RECEIPT・OUTPUT・INPUT・SHIP・SCRAP・ADJUST）と拠点間の移動の IDOU_DE（移動出）・IDOU_IRI（移動入） | 拠点の1日が終わった後 | `ACC-<拠点>-<YYYYMMDD>` | 拠点×品目（ITM_CD・SUB1〜3）×受払区分×日 | 模擬（会計宛て）。数量は受払表の同じ拠点・日と一致する（`ukeharai.kyoten_hi_ukeharai`） |
| 取消（打ち消し）の送信 | →ERP | 取り消した出荷・受入（`torikeshi`・`moto_message_id`・取消日時・理由）。受払・工数は日の全量の訂正版（移動の取消で日の受払が無くなったときは空の全量） | 送った後の取消（移動の出発・到着の取消を含む）、遡った登録 | `SAL-…-C`・`PUR-…-C`（DESIGN_NOTES 222）、`ACC-…-R2`…（DESIGN_NOTES 155） | 元のメッセージ1件 | 模擬 |

在庫の送信は、ロット別の受払を品目（ITM_CD・SUB1〜3）×場所で合計したものとする。場所は拠点（ERP のプラント・保管場所に対応づける単位。拠点の中の保管場所 M_HOKAN_BASHO の間の動きは送らない。場所を拠点とすることは利用者が確認済み）。使える／使えない（保留・不合格）は分けない（品質の状態はこのアプリが正本で、ERP は合計だけを持つ）。数え方は受払表（`services/ukeharai.py`）と同じイベントから作る（DESIGN_NOTES 229）：法人の中の拠点間の移動（移動伝票。外注先への無償支給・戻りを含む）は、出発した拠点の出発の日に IDOU_DE（出発のときのロットの数量を負で）、到着した拠点の到着の日に IDOU_IRI を入れる。輸送中の数量はどちらの拠点の合計にも入らない（受払表の期末残と同じ）。取り消した移動伝票は入れない。工程間の振替と分割・統合は拠点の中で相殺するので入れない。

### マスタの編集範囲（ERP を正本にしたとき）

**未実装**。いまはマスタ保守（`hoshu`）で全列を直せる。ERP とつなぐ工場では、写しの列を画面・取込で直せなくし、受信だけが書く。

| 表 | ERP の写し（直せなくする） | 現場用の属性（このアプリで直す） |
|---|---|---|
| M_HINMOKU 品目 | HOUJIN_ID、ITM_CD、SUB1〜SUB3、HINMOKU_MEI、HINMOKU_KBN、KIJUN_TANI、ZUMEN_SANSHOU | LOT_KANRI_KBN、YUUKOU_NISSUU、SHUKKA_KENSA_FLG |
| M_HINMOKU_TANI_KANSAN 品目単位換算 | 全列 | — |
| M_TORIHIKISAKI 取引先 | HOUJIN_ID、TORIHIKISAKI_CD、TORIHIKISAKI_KBN、TORIHIKISAKI_MEI、GAIBU_CD | AITE_HOUJIN_ID（グループ会社とこのアプリの法人の対応） |
| M_SHIIRE_TANKA 仕入単価・M_HANBAI_TANKA 販売単価 | 全列 | — |

- 取引先は外注先・グループ会社も含めて ERP の写しにする（DATA_MODEL の「外注先とグループ会社は本システムが正本」は上位なしのときの扱い）。
- このアプリが正本のまま：組織（M_HOUJIN・M_KYOTEN・M_SAGYOUKU・M_HOKAN_BASHO。ERP の会社・プラント・保管場所とはコードで対応づける）、装置、工程、製品BOP、検査規格、作業標準、グループ共通品目と品目対応（法人間の系譜用）、かんばん、拠点カレンダー、利用者・権限、アラート。
- 賃率（M_CHINRITSU）は上位なしの受払の金額だけが使う。

### 上位なしの簡易機能

| 機能 | 上位なし（いま） | ERP とつなぐ工場 |
|---|---|---|
| 受注と引当（受注、CSV 取込、引当、出荷準備） | 入力して使う | 入力を出荷指示の受信に置き換え、画面は照会用 |
| 製造指示の手登録 | 製造指示の画面で登録する | 入力を製造指示の受信に置き換え、画面は照会と現品票の発行の入口 |
| 受払の金額と月次締め（仕入単価・賃率・総平均） | 入力して使う | 金額は ERP・会計が出す。数量の受払表は照会用に残す |

どちらで動かすかは工場ごとの設定で切り替える想定（法人ごとに「上位あり／なし」を持ち、上位ありなら上の入力とマスタの写しの列を止める）。**未実装**。

### 境界から見た未対応（次に作るもの）

順番の案：

1. **マスタの写しの受信と編集制限**：品目・取引先・単価の差分を受け、上の表の写しの列を直せなくする。ほかの連携のキーがそろう。
2. **製造指示の受信**：指図番号（GAIBU_SHIJI_NO を一意にする）で登録・変更・取消。製品BOP の版は品目コードと版で選ぶ。
3. **実績送信の実装**：指示×工程の実績（工数・投入・産出）を送る。送信を実際の接続（ファイル・API など）にし、取引の登録と同じトランザクションでキューに積む（品目×拠点の受払の中身は、品目を SUB まで分け、拠点間の移動を入れるよう直した。DESIGN_NOTES 229）。
4. **出荷指示・入荷予定の受信**：出荷指示から倉庫の出荷（準備）を作り、入荷予定を受入の候補にする。
5. **直カレンダー**：拠点カレンダー（稼働日）に直・シフトを足す。差立てと設備の稼働率の前提。
6. **作業指示と差立て**：製造指示を製品BOP の工程に展開した作業指示を作り、作業区・装置・直に並べる。

### 食い違ったとき

| 対象 | 正 | 扱い |
|---|---|---|
| ロット・在庫の数量、仕掛、系譜、品質の状態 | このアプリ | ERP の在庫はこのアプリの受払の合計に合わせる（棚卸もこのアプリで行う） |
| 品目・取引先・単価 | ERP | 次の受信で上書きする。このアプリで直さない |
| 製造指示の数量・納期・取消 | ERP | 変更は ERP から受ける。着手分を下回る数量への減らしと、ロットを充てた指示の取消は受けずにエラーで返す（いまの `seizou_shiji.henkou`・`torikeshi` の検証と同じ） |
| 製造指示の進み具合・完了 | このアプリ | ロットから数えたものを実績として返す |
| 出荷・受入の実績 | このアプリ | 取り消したら取消版を送る（ERP 側で直さない） |
| 日の受払・工数の合計 | このアプリ | 遡った登録で変われば訂正版（全量）を送り、ERP は同じ日の最新の版で置き換える |
