# 画面の取り決め

画面（`src/genpin/ui/`）を作る・直すときの決めごと。骨組みは [ARCHITECTURE.md](ARCHITECTURE.md) §7、Flet 1.1.4 の静的Web出力での制約は [ARCHITECTURE.md](ARCHITECTURE.md) §9、画面から呼んでよい関数は [SERVICE_API.md](SERVICE_API.md)。

Flet の API は記憶に頼らず、インストール済みの flet 1.1.4 のソース（`python -c "import flet,os;print(os.path.dirname(flet.__file__))"`）で確かめる。

## 1. 構成

| ファイル | 役割 |
|---|---|
| `src/main.py` | `ft.run(main)` だけ。本体は `genpin.ui.app.main(page)` |
| `ui/app.py` | 起動（DB を開く → `migrate.ensure_schema` → 利用者の既定設定）、シェル（上部バー＋左ナビ＋本文）、ハッシュルーティング |
| `ui/context.py` | `AppContext`：`page`、`db`、`user`（user_cd・user_mei・houjin_id・houjin_mei・kyoten_id・kyoten_cd・kyoten_mei・sagyouku_id・sagyouku_mei）、`navigate(route, **params)`、`notify(message, level="info")`（info/warn/error のスナックバー）、`set_user(...)`、`demo_mode`。ログは `context.log`（ブラウザのコンソールに `[GENPIN] ...`） |
| `ui/theme.py` | 色・文字サイズ・余白の定数とテーマ（見た目の正本） |
| `ui/components.py` | 共通部品（`C.card`、`C.badge`、`C.next_step`、`C.annai`、`C.step_strip`、`SelTable` など）と例外の受け皿 |
| `ui/guide.py` | 上部バーの「使い方」とホームの「業務の流れ」の中身 |
| `ui/screens/<名前>.py` | 1画面1モジュール（下記） |

```python
ROUTE = "/koutei-jisseki"          # ハッシュルート
TITLE = "工程実績入力"
GROUP = "実行"                      # 左ナビの見出し：実行／在庫・系譜／販売／マスタ／設計／設定（None ならナビに出さない）
ORDER = 20                          # 見出し内の並び順
ICON = ft.Icons.XXX
TERMINAL = True                     # 任意：現場端末の画面（本文領域いっぱいに表示）
CARD = False                        # 任意：自分で面を持つ画面（シェルが白いカードに載せない）
async def build(ctx: AppContext, params: dict) -> ft.Control: ...
```

画面を足したら `screens/__init__.py` の `SCREEN_MODULES` に名前を1行足し、`guide.py` の `GUIDE` にも案内を足す（`tests/test_ui_support.py` が左ナビの全画面に案内があることを確かめる）。

## 2. 見た目（製造業向け SaaS 風。色・寸法は `theme.py` の定数を使う）

- 淡い灰の地（BG）に白いカード（`C.card` / `T.card_style()`：1px の罫線・角丸 12・弱い影）。主操作色は1色（#0b6b73 系）。
- 赤＝止める異常、橙＝続けられる注意、緑＝照合済み・登録完了。色付きの面はメッセージ面・状態の小札（`C.badge`）・アイコンの淡い下地だけ。影はカードと主ボタンの弱いものだけ。角丸はボタン・入力 8、カード・ダイアログ 12。
- 文字：本文 16、補助 14、見出し 20〜24、現品票番号 26〜30（等幅）、数量の入力値 28〜40。
- 寸法：主ボタン高さ 60 前後、その他のボタン 52 以上、表の行高 52 以上、押せる要素の間隔 10 以上。表の見出し行は淡い面（HEAD_BG）。右寄せの数値と左寄せの文字が隣り合う列の間には空きの列を置く。
- 画面幅は 1024×768 以上を想定し、横 960 でも崩れないこと。列の多い表（在庫照会の受払表、受注の明細）は、列を減らさずに左の見出しの列を固定して数の列だけを横に送るか（受払表。`C.FrozenTable`、右端に続きの影）、一覧・詳細を全幅のページに分けて（受注）収める。
- **画面内に説明文・設計意図を書かない**（短いラベルと状態の文言だけ）。案内は §3 の方法に限る。
- シェル：上部バー（左にメニュー・アプリのマーク＋名前・パンくず「見出し › 画面名」、右に「案内」「使い方」、作業区と利用者。押すと切替ダイアログ）。左ナビは濃い地（NAV_*）で折りたためる。現場端末の画面（TERMINAL：現品票発行、工程実績入力、分割・統合）は本文領域いっぱいに表示し、左右の区画は淡い地（PANEL_BG）。
- 起動：index.html のローダー（`tools/build_web.py` の LOADER_HTML）と `app.main` のスプラッシュは同じ配置にする。片方を変えたらもう片方も合わせる。
- Flutter の制約：片側だけの枠（`Border.only`）と `border_radius` を同じ Container に付けない（描画エラー）。透明度付きの色は `"#rrggbb,0.3"` の形で書く。
- SVG の文字は `font-family="NotoSansJP"` 必須、`<marker>` は描画されない（矢印は `<path>`／`<polygon>`）。

### 見た目のテーマ（標準／SmartHR風／SAP Fiori風／SmartCraft風）

- 上の色・形は「標準」。設定画面の「見た目」で切り替えられる。選んだものは SharedPreferences（ブラウザの localStorage）に残り、index.html のローダーも同じ色で出る。
  - **SmartHR風**：SmartHR デザインシステムの公式トークンに倣った配色（主操作 `#0077c7`、上部バーの上端に `#00c4cc` の帯、白い左ナビ、影の無い平らなボタン、白地に枠の状態の小札）。色と形だけで、画面の組み方は標準と同じ。
  - **SAP Fiori風**：SAP Fiori（Horizon テーマ）の公開トークンに倣った配色（主操作 `#0070f2`、枠ボタンは青い文字、白の見出し行に濃い下罫線）に加え、**画面の組み方も変える**（`T.LAYOUT == "fiori"`）：シェルバー（作業区の札・記号のボタン・利用者の丸）、記号だけの列に畳める左ナビ（設定は下の固定欄）、端末とホーム以外の画面の上にページ見出し（パンくず＋大きな表題）、ランチパッド型のホーム（タイル）、ラベル付きのフィルターバー（`C.filter_bar`）。
  - **SmartCraft風**：製造現場向けクラウド MES の公開画像に倣った配色（主操作 `#0d72d2`、淡い青灰の地 `#eef2f7` に白いカードと柔らかい影、丸型のボタンと小札）に加え、**画面の組み方も大きく変える**（`T.LAYOUT == "smartcraft"`）：画面名を中央に置く青い帯、常設の左ナビの代わりに業務を「1 指示／2 実績／3 進捗／4 分析」の段階順に並べた引き出しメニュー（段階は `screens/__init__.py` の `STAGES`）、状態カード（色付きの見出し帯：作業中＝緑・中断＝黄・滞留＝オレンジ赤）と段階の入口を並べたホーム、浮くラベルの絞り込み（`C.filter_bar`）、丸い切替のタブ（`C.tabs`）、青い太字の見出し（`C.section_title`）。工程実績入力は**現場端末の画面でも組み方を変える**（このテーマだけの例外）：作業リストは指示のカード、作業画面は上に要点の帯、右の列に大きな状態と作業時間を出す「作業」カードと、そのすぐ下の斜めの大ボタン（未開始「開始する」→ 作業中「終了する」→ 中断中「再開する」）と「中断する」「不良を記録」の1行、左のカードの下に作業標準・その他と離した「保留する」（960×768 でも全部の状態で全部の操作が見える）。完了入力・登録結果も要点の帯を残した同じ組み方（「終了して登録」。DESIGN_NOTES 236）。大ボタンは上部バーの右上の記号（使い方など）と取り違えないよう、帯の右端には置かない。操作の部品の key は標準と同じにする（ブラウザの確認を共通に使うため）。参考は `docs/ui-patterns/styles/S6_smartcraft.md`。
- 定数は `theme.py`：標準は上の定数、SmartHR風は `T.SMARTHR`、SAP Fiori風は `T.FIORI`、SmartCraft風は `T.SMARTCRAFT`。`T.apply(name)` で書き換え、`app.switch_theme` がシェルごと作り直す。文字の大きさ・ボタンや行の高さ・色の意味（赤／橙／緑）はテーマで変えない。現場端末の画面（TERMINAL）の組み方もテーマで変えない（SmartCraft風の工程実績入力だけは例外）。
- **部品は呼び出しのたびに `T.XXX` を読む**。既定引数（`color=T.TEXT`）やモジュールの読み込み時に色を取り込まない（切り替えても古い色が残る）。色を省けるようにするときは `None` を既定にして中で `color or T.TEXT`。
- 組み方の違いは、まずシェル（`app.Shell`）と意味で名付けた部品（`C.filter_bar` など）に置く。画面ごとの組み替え（Fiori の型：一覧と詳細の2列、Object page の見出し・セクション・フッター）は、画面で `if C.is_fiori():` と分け、Fiori 側は Fiori の部品（`C.fiori_page`・`C.fcl`・`C.list_column`・`C.select_list`・`C.object_page`・`C.object_header`・`C.obj_section`・`C.footer_bar`・`C.empty_page`・`C.filter_field` など。一覧は `ui/components.py` の「SAP Fiori の型」）だけで組み、画面の中に同じ形の部品を作らない（2画面目で要るようになったら components に移す）。標準・SmartHR風の経路には手を入れない。データの取得・判定・登録は両方で共有し、組み立ての最後だけを分ける。自分で面を持つ（列ごとに白い面にする）画面はモジュールに `FIORI_SURFACE = True` を置く（シェルが白いカードに載せない）。
- Fiori の Object page（`C.object_page` に `C.object_header` を渡したもの）は Dynamic page の形：表題と表題の右の操作は列の上に残し、札・要点の項目はセクションと一緒に縦に送る。フッター（`C.footer_bar(layout="wrap")`）のボタンは文字の幅に詰めて1行に収める。フッターの並びは `C.footer_bar` が決める：強調ボタン（`kind="primary"`）は右端、取消・削除など壊す操作（`kind="danger"`、見た目が別でも壊す操作なら `destructive=True`）は左へ離し、そのほかは渡した順に間へ置く。1280×800・960×768 で、選んだ直後に最初のセクションの中身が見えること。製品構成（/kousei）は木を見ながら直す画面なので、横 960 でも列を減らさない（製品の構成は木＋詳細の2列、工程グループは一覧＋木＋詳細の3列）。詳細を全幅で出すとき（2列にできない幅）は一覧の絞り込みを出さない。
- 新しい色・形の定数を足すときは標準・`SMARTHR`・`FIORI`・`SMARTCRAFT` の値を決める。SmartCraft風の画面ごとの組み替えは `if C.is_smartcraft():` で分け、`ui/components.py` の「SmartCraft の型」（`C.sc_band`・`C.slant_button`・`C.state_card`・`C.shiji_card`・`C.kv_row`・`C.guide_band`・`C.float_field`）だけで組む。画面の型・部品・文言・レビューの基準は `docs/ui-patterns/`（`enterprise-ui-patterns` スキルの正本）、各スタイルの参考は `docs/ui-patterns/styles/`（SmartHR風は S3、SAP Fiori風は S2、SmartCraft風は S6）。このリポジトリの決まりと食い違うときは、このファイルと CLAUDE.md を優先する。

## 3. 案内の出し方

- **使い方**（上部バー）：今の画面の「何をする画面か・使う人・手順・ことば・関連する画面」。中身は `guide.py` の `GUIDE[ルート]`。設計の用語（製品BOP・使用箇所・後方トレースなど）は「ことば」で現場の言葉に言い換える。
- **いつも出すもの**（「案内」が切でも出す。`C.annai` で包まない）：今の状態（状態の小札 `C.badge`）、押せないボタンの理由（ボタンの下の1行＝`sub`。例「装置をスキャン」「部材 あと2点」）、操作を受け付けた一言（例「開始しました」。`C.status_line`）、現物に対する必須の指示（例「新」のラベルを現物に付ける）。
- **案内の入／切**（上部バー）：手順の補足は既定で出さない（切）。対象は `C.annai(部品)` で登録した部品だけで、切り替えは表示だけを変え画面を作り直さない（入力の途中でも消えない）。補足の部品を足すときは `C.annai` で包む。
- **次にすること**（`C.next_step`）：作業の画面で、今の状態から次の操作を1つだけ1行で出す手順の補足。「案内」が入のときだけ見える。空の画面には最初の操作を出す。2つ以上並べない。押せない理由や必須の指示はここに入れない（上の「いつも出すもの」）。
- **工程の順路**（`C.step_strip`）：ロットを開いた画面の上の帯に、済・今・これからの工程を左から右へ出す。
- ホームは「業務の流れ」（`guide.FLOW`：物が流れる順の入口と待ちの件数）と「機能」（画面名＋GUIDE の1行）。
- 番号つきの見出し（① ② ③）は、入力の順番がある画面（現品票発行、移動の新規）だけで使う。
- 狭い区画の一覧は、1つのセルに2行（太字の名前＋補助の番号）で重ね、名前が「…」で切れないようにする。

## 4. スキャン

- スキャン欄は見える TextField（autofocus、Enter で確定）。バーコードリーダーはキーボード入力として届く前提。ダイアログを閉じた後・上部バーの操作の後・ボタンで画面を描き直した後は `C.refocus_scan()` でスキャン欄にフォーカスを戻す（`C._dialog` の閉じたときは自動。画面で作ったダイアログは `on_dismiss` で呼ぶ）。フォーカスが押したボタンに残ると、読取の値が捨てられ末尾の Enter でそのボタンがもう一度押される。描き直す画面では同じキーのスキャン欄を使い回す（工程実績入力の `scan_field`。作り直すと読取の途中の文字が消える）。欄は Enter・欄の外の押下でフォーカスを外さず、処理中に届いた読取は列に積んで順に処理する（DESIGN_NOTES 259）。
- `ctx.demo_mode` が True のとき（既定）、スキャン欄の右に「一覧」ボタンを出し、その場面で読める現品票・装置・部材をリストから選べる（リーダーが無くても要件確認を通せるように）。設定画面で切替。

## 5. 共通ルール

- 画面に SQL を書かない。services の関数だけを呼ぶ。足りない照会は services に足し、SERVICE_API.md を再生成し、tests に最低1件足す。
- `GyoumuError` は message をそのまま表示。level が ERROR なら赤のメッセージ面、WARN なら橙。
- 本文はシェルが `ft.SelectionArea` で包むので、表示文字はドラッグでコピーできる（画面側で `selectable=True` は不要）。
- 重い処理中は主ボタンを無効にして進行表示。二重押下で二重登録しない。
- 登録処理名（TOUROKU_SHORI／KOUSHIN_SHORI）はサービス側が入れる。画面は利用者コードを渡す。
- Pyodide 内の `print` は見えない。ログは `genpin.ui.context.log`。

## 6. 画面の確認

Flutter のキャンバス描画なので DOM セレクタは使えない。`tools/check_web.py` はセマンティクスを有効にし、表示されている文字で部品を探して操作する。手順は [DEVELOPMENT.md](DEVELOPMENT.md) §4。
