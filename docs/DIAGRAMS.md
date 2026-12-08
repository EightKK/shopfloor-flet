# 図の設計書（概念データモデル図・ER図）

設計閲覧の「概念データモデル」「ER図・テーブル定義」に出す図の正本。`tools/gen_docs_diagrams.py` がこの文書を読み、
SVG（assets/docs/dm/）と画面用データ（src/genpin/docs_data/diagrams.py）を作る。SVG と diagrams.py は手で直さない。

- 箱の置き場所は格子（行×列）で書く。座標は書かない。列の幅・行の高さは中身から決まり、線は箱を避けて自動で引く。
- ER 図の箱の列と、表どうしの線（外部キー）は schema.sql から自動で作る。表や列を足したら、どの図のどこに置くかだけを書く。
- データモデル設計書（docs/DATA_MODEL.md）のすべての表は、どれかの ER 図に本ドメインの箱（参照でない箱）として載せる
  （載っていない表があると生成が止まる）。

## 書き方

図は `### 図ID 題名（ドメイン）` で始め、すぐ下の段落を図の説明（キャプション）にする。ドメインは ER 図だけに書く
（master／exec／stock／common）。その下に格子と、箇条書きの指定を書く。

- 格子 … ```` ```grid ```` のコードブロック。1行が格子の1行で、空白で区切った語が1つの升。`.` は空き。
  同じ名前を横に続けると、その箱は升をまたぐ（概念図のロットなど）。
- ER 図の升は表の物理名。末尾に `*` を付けると参照の箱（破線。主キーと一意キーの列だけ）。同じ表を2か所に置いてよい
  （線はそれぞれ近いほうにつなぐ）。`V_` で始まる名前はビュー（点線）。
- ER 図の線：両方の表が図にある外部キーは自動で引く。多重度は、子の側が N（外部キーの列だけで一意なら 0..1）、
  親の側が 1（外部キーが NULL を許すなら 0..1）。
  - 法人の列（HOUJIN_ID・SHOYUU_HOUJIN_ID）の線は引かない（ほぼ全表が持つため。設計規約「法人による分離」）。
  - `- 線を引かない 表.列` … その外部キーの線を省く。`- 線を引く 表.列` … 既定で引かない法人の列の線を引く。
  - `- 参照の列 表: 列, 列` … 参照の箱に出す列を指定する。
  - `- 線 表 .. 表` … 外部キー以外の線を足す（`..` は点線。ビューの導出元など）。
- 概念図の箱：`- 箱 ID 種類 題 | 2行目 | 3行目`。種類は master／exec／stock（ドメインの色の枠）、neutral（灰の枠）、
  ref（破線の枠。別の概念の参照）、lot（緑の枠）、henkan（紫の地）、ng（赤の枠）、record（灰の枠）、note（枠なしの注記）。
- 概念図の線：`- 線 ID [多重度] 線の種類 [多重度] ID [ラベル | 2行目]`。線の種類は `--`（実線）、`->`（矢印）、
  `..`（点線）、`..>`（点線の矢印）。多重度は省いてよい。
- `- 帯 種類 行-行 列-列 見出し | 小見出し` … 複数の箱を囲む色の帯（概念図のドメインの区切り）。種類は master／exec／
  stock／neutral。帯の見出しは帯の上端に出る。
- `- 前書き 文` … 図の上に出す1行の説明。
- `- 間隔 列 数 行 数` … 箱どうしの横・縦の間隔（px）を変える。

## 概念データモデル図

### dm_concept_all 全体図

概念データモデル全体図。概念は所管ドメイン（マスタ・実行・在庫・系譜）ごとに色分けし、何と何が結びつくかだけを示す。線端の 1・N・0..N は多重度。

```grid
.       GC      WARI     KG       KOUTEI
KYOTEN  HOUJIN  HINMOKU  BOP      KIKAKU
LOT     LOT     LOT      JISSEKI  .
KENSA   .       .        HENKAN   .
IDOU    JUCHU   SHUKKA   UKEHARAI TANA
.       .       TAIOU    SHIME    .
```

- 帯 master 1-2 1-5 マスタ | 何をどう作るか
- 帯 exec 3-4 1-5 実行 | 何が起きたか
- 帯 stock 5-6 1-5 在庫・系譜 | 何がどこにどれだけ
- 箱 GC master グループ共通品目
- 箱 WARI master 品目割当 | 投入・産出の品目
- 箱 KG master 工程グループ
- 箱 KOUTEI master 工程
- 箱 KYOTEN master 拠点 | 所在の単位
- 箱 HOUJIN master 法人 | 所有の単位
- 箱 HINMOKU master 品目 | 法人ごと
- 箱 BOP master 製品BOP | 版あり
- 箱 KIKAKU master 検査規格
- 箱 LOT exec ロット（現品票） | 物理状態・品質状態・保留の3軸　外部指示番号は参照の文字列
- 箱 JISSEKI exec 工程実績 | 人・装置・時間
- 箱 KENSA exec 検査結果
- 箱 HENKAN exec ロット変換 | 系譜を作る
- 箱 IDOU stock 移動伝票
- 箱 SHUKKA stock 出荷・受入
- 箱 UKEHARAI stock 受払 | 数量の増減
- 箱 TANA stock 棚卸
- 箱 TAIOU stock 法人間ロット対応
- 箱 JUCHU stock 受注 | 引当・出荷準備
- 箱 SHIME stock 月次締め | 数量・金額の確定
- 線 KYOTEN N -- 1 HOUJIN 管理
- 線 HOUJIN 1 -- N HINMOKU 定義
- 線 GC 1 -- N HINMOKU 対応づける
- 線 WARI N -- 1 HINMOKU 投入・産出
- 線 WARI N -- 1 BOP 持つ
- 線 KG N -- N KOUTEI 含む
- 線 KG N -- N BOP 使用する
- 線 KOUTEI 1 -- N KIKAKU 定める
- 線 KYOTEN 1 -- N LOT 所在
- 線 HOUJIN 1 -- N LOT 所有
- 線 HINMOKU 1 -- N LOT 種類
- 線 BOP 1 -- N JISSEKI ステップを記録
- 線 LOT 1 -- N JISSEKI 対象
- 線 LOT 1 -- N KENSA 判定
- 線 LOT N -- N HENKAN 投入・産出
- 線 JISSEKI 1 -- 0..N HENKAN 伴う
- 線 LOT 1 -- N IDOU 運ぶ
- 線 LOT 1 -- N SHUKKA 載せる
- 線 LOT 1 -- N TAIOU 出荷側・受入側
- 線 HENKAN 1 -- N UKEHARAI 発生させる
- 線 SHUKKA 1 -- N UKEHARAI 発生
- 線 UKEHARAI N -- 1 TANA 調整
- 線 SHUKKA 1 -- N TAIOU 両側を結ぶ
- 線 JUCHU N -- N LOT 引当
- 線 JUCHU 1 -- N SHUKKA
- 線 UKEHARAI N -- 1 SHIME 締める

### dm_concept_bop BOPの2層構造

上段が複数製品で共有する共通定義、下段が製品BOPごとの製品別定義。破線の箱は品目（別の概念）を参照していることを示す。

```grid
.     KG    STEP  KOUTEI
BOP   USE   WARI  NOTE
OVR   SENI  HIN   .
```

- 帯 master 1-1 1-4 共通定義 | 複数製品で共有
- 帯 exec 2-3 1-4 製品別定義 | 製品BOP（版あり・法人ごと）
- 箱 KG master 工程グループ | 複数製品で共有
- 箱 STEP master グループ内ステップ | 順序・種別・支給形態
- 箱 KOUTEI master 工程 | 作業の種類
- 箱 BOP exec 製品BOP | 最終品目×版
- 箱 USE exec グループ使用 | 使用箇所・既定拠点・LT
- 箱 WARI exec 品目割当 | 使用箇所×ステップ×IN/OUT
- 箱 OVR exec ステップ拠点上書き | 既定と違う拠点だけ
- 箱 SENI exec 遷移ルール | 通常・リワーク・特別工程
- 箱 HIN ref 品目 | 投入品目・産出品目
- 箱 NOTE note 品目割当で、工程グループの途中で品目コードが変わることや 1→N・N→1 を表す。 | 多段の部品構成（BOM）はここからビューで導出する。
- 線 KG 1 -- N STEP 含む
- 線 STEP N -- 1 KOUTEI 指す
- 線 KG 1 -- N USE 使う
- 線 STEP 1 -- N WARI ステップを指す
- 線 BOP 1 -- N USE 持つ
- 線 USE 1 -- N WARI 属する
- 線 USE 1 -- N OVR
- 線 USE 1 -- N SENI 使用箇所間をつなぐ
- 線 WARI N -- 1 HIN 投入・産出

### dm_concept_lot ロット変換と系譜

分割・加工・統合の例。矢印は系譜の辺（入力ロット→出力ロット）。番号・品目・数量は説明用のサンプル。

```grid
.      .      .      .       L1655  .      .
L1736  SPLIT  L1737  KAKOU   L1790  MERGE  L1802
.      .      NOTE   JISSEKI L1791  .      .
```

- 間隔 列 36 行 44
- 前書き 矢印＝系譜の辺（入力ロット → 出力ロット）。紫の箱がロット変換、緑の箱がロット（現品票）。
- 箱 L1736 lot JP1-0004821736 | SEMI-2040 | 1,000個 → 残600個
- 箱 SPLIT henkan 分割 | 400を切り出す | 工程実績なし
- 箱 L1737 lot JP1-0004821737 | SEMI-2040 | 400個 → 消費済
- 箱 KAKOU henkan 加工 | 品目が変わる | 良品392・不良8
- 箱 L1655 lot JP1-0004821655 | SEMI-2045 | 108個 → 消費済
- 箱 L1790 lot JP1-0004821790 | SEMI-2045 | 392個 → 消費済
- 箱 L1791 ng JP1-0004821791 | SEMI-2045 | 8個 不良 → 不適合
- 箱 MERGE henkan 統合 | 2→1・品目同じ | 392＋108＝500
- 箱 L1802 lot JP1-0004821802 | SEMI-2045 | 500個 在庫
- 箱 JISSEKI record 工程実績 | WR-000193 | 人・装置・時間
- 箱 NOTE note 工程実績1件にロット変換0..N件。 | 分割・統合は工程実績なしでもよい。
- 線 L1736 -> SPLIT
- 線 SPLIT -> L1737
- 線 L1737 -> KAKOU
- 線 KAKOU -> L1790
- 線 KAKOU -> L1791
- 線 L1790 -> MERGE
- 線 L1655 -> MERGE
- 線 MERGE -> L1802
- 線 JISSEKI 1 .. 0..N KAKOU

### dm_concept_ic 法人間のつながり

法人Aの出荷と法人Bの受入で物が法人境界を越え、受入で新しいロットができる。法人間ロット対応が両側のロットを結ぶ。

```grid
HA  GC     HB
LA  TAIOU  LB
SA  .      UB
```

- 間隔 列 84 行 56
- 帯 master 1-3 1-1 法人A（日本・マザー工場）
- 帯 neutral 1-3 2-2 法人の境界をまたぐ要素
- 帯 stock 1-3 3-3 法人B（海外グループ会社）
- 箱 HA master 法人Aの品目 | SEMI-2045
- 箱 GC neutral グループ共通品目 | G-2045（ハブ）
- 箱 HB stock 法人Bの品目 | BX-8812
- 箱 LA master 出荷ロット（法人A所有） | JP1-0004821802 | SEMI-2045 500個 出荷済
- 箱 TAIOU neutral 法人間ロット対応 | JP1-0004821802 → OV2-0000310044 | 出荷明細と受入の両方を指す
- 箱 LB stock 受入ロット（法人B所有） | OV2-0000310044 | BX-8812 500個 在庫
- 箱 SA master 出荷（法人A） | SH-A-0031552 | 出荷先区分＝グループ法人 | 相手伝票番号は参照のみ
- 箱 UB stock 受入（法人B） | RC-B-0007710 | 受入元区分＝グループ法人 | 相手伝票番号は参照のみ
- 線 HA -- GC 品目対応 | 換算係数
- 線 GC -- HB 品目対応 | 換算係数
- 線 HA -- LA 品目
- 線 HB -- LB 品目
- 線 LA -- TAIOU 出荷側
- 線 TAIOU -- LB 受入側
- 線 LA -- SA 載せる
- 線 UB -> LB 新しいロットを作る
- 線 SA -> UB 物が法人の境界を越える | 受発注の伝票は本システムに無い

### dm_concept_hikiate 受注の引当の移り変わり

受注明細×ロットの引当（受注引当）の状態の移り変わり。矢印が操作による状態の変化。引当は受払を作らず、解除・自動解除の行は消さずに残す（外した数量は引当待ちに戻る）。

```grid
MACHI  HIK    JUNBI  SHUKKA
.      KAIJO  JIDOU  NOTE
```

- 間隔 列 96 行 70
- 前書き 箱＝引当の状態、矢印＝操作。引当待ち＝受注数−出荷済−出荷準備中−引当中（行の数量から数え、列には持たない）。
- 箱 MACHI record 引当待ち | 引き当てていない数量 | 受注の登録・数量を増やすと増える
- 箱 HIK stock 引当中 | ロットの一部の数量でもよい | 出荷拠点の良品在庫だけ
- 箱 JUNBI stock 出荷準備中 | 倉庫の準備中の出荷を指す | ピッキングで切り出すと付け替え
- 箱 SHUKKA stock 出荷済 | 出荷済数に数える | 残数0で行が完了
- 箱 KAIJO neutral 解除 | 引当を外す・数量を減らす | 打ち切り・取消
- 箱 JIDOU ng 自動解除 | 保留・不合格・廃棄・数量の減少 | 足りない分を納期の遅い順に
- 箱 NOTE note 引当中のロットを投入・統合・移動・受注なしの出荷に使って空きを超えるときは赤で止める（自動解除はしない）。 | 再引当は画面の操作で、受入や解除で空いても自動では動かない。
- 線 MACHI -> HIK 引当・再引当
- 線 HIK -> JUNBI 出荷準備
- 線 JUNBI -> SHUKKA 出荷確定
- 線 HIK -> KAIJO 外す
- 線 HIK -> JIDOU 使えなくなった
- 線 JUNBI ..> JIDOU 準備の取消の後

### dm_concept_genka 受払・原価・締めのデータの流れ

受払表と原価（総平均）の元になるデータと、月次締めまでの流れ。受払表の工程の行は工程遷移履歴から、移動は移動伝票から再現する（受払を作らない動き）。金額は法人の機能通貨。

```grid
SHIIRE   UKEIRE   UKEHARAI  HYOU    SHIME
.        RIREKI   IDOU      .       .
JISSEKI  KAKOUHI  .         HEIKIN  NOTE
CHIN     .        .         .       .
```

- 間隔 列 70 行 56
- 前書き 矢印＝データの流れ。受払表は数量だけなら日の期間で、金額は月で出す（未締めの月は試算）。
- 箱 SHIIRE master 仕入単価 | 取引先×品目×単位×有効開始日
- 箱 UKEIRE stock 受入 | 受入単価（初期値はマスタ） | 締める前なら訂正できる
- 箱 UKEHARAI stock 受払 | 受入・産出・投入・出荷 | 廃棄・棚卸調整
- 箱 RIREKI exec 工程遷移履歴 | 前工程から・次工程へ
- 箱 IDOU stock 移動伝票 | 移動出・移動入・輸送中
- 箱 HYOU neutral 受払表 | 拠点×工程×品目×単位 | 期首残＋受−払±調整＝期末残
- 箱 JISSEKI exec 工程実績作業者 | 工数（分）
- 箱 CHIN master 賃率 | 拠点×作業区・1時間あたり
- 箱 KAKOUHI neutral 加工費 | 工数÷60×賃率
- 箱 HEIKIN neutral 総平均 | 行×月の平均単価 | 欠けは0円で試算・橙の警告
- 箱 SHIME stock 月次締め | 区分×数量×金額の行 | 締めた月は変えない・翌月の期首
- 箱 NOTE note 締めは法人ごとに古い月から順。締め後に登録された取引は次の締めていない月に入る。 | 販売単価（受注）は原価に入れない。
- 線 SHIIRE -> UKEIRE 初期値
- 線 UKEIRE -> UKEHARAI 受入
- 線 UKEHARAI -> HYOU 区分→列
- 線 RIREKI -> HYOU
- 線 IDOU -> HYOU
- 線 HYOU -> HEIKIN 数量
- 線 JISSEKI -> KAKOUHI 工数
- 線 CHIN -> KAKOUHI 賃率
- 線 KAKOUHI -> HEIKIN 受の金額
- 線 HEIKIN -> SHIME 締める

## 概念データモデルの読み解きの要点

| 要点 | 説明 |
|---|---|
| 系譜を作るのはロット変換だけ。 | 加工・組立・選別・分割・統合のどれも「入力ロット→出力ロット」の形で記録する。工程実績は人・装置・時間の記録で、系譜には関わらない。 |
| 仕掛は現品票の発行で始まる。 | 品目と製品BOP（版）を指定して現品票を発行すると、ロットが仕掛中になる。工程実績はそのロットと製品BOPのステップを直接指す。 |
| 所有(法人)と所在(拠点)を分けて持つ。 | ロットは所有法人と所在拠点を別々に持つ。無償支給では所有は自法人のまま、移動伝票で所在だけが外注先に移る。 |
| 法人の境界は、出荷・受入とロット対応で越える。 | 法人Aの出荷と法人Bの受入で物が移り、受入側では新しいロットを作る。法人間ロット対応が両側のロットを結び、品目はグループ共通品目で対応する。受発注の伝票は持たない。 |
| ロットの状態は3つの独立軸。 | 物理状態（予約・仕掛中・在庫・輸送中・消費済・出荷済・廃棄）、品質状態（未判定・合格・不合格・条件付き）、保留フラグは、互いに独立に変わる。物理状態は数量・工程の位置との組み合わせと動ける向きが決まっている（データモデル設計書の T_LOT「状態の組み合わせ」）。 |
| 移動は受払を作らない。 | 同一法人内の拠点間移動は移動伝票で所在を変えるだけで、数量の増減（受払）は起きない。 |
| BOPは共通定義と製品別定義の2層。 | 工程グループは複数製品で共有し、製品ごとの違い（品目・拠点・遷移）は製品BOPの側に持つ。 |
| 引当は受払を作らない。 | 受注の引当は受注明細×ロット×数量の記録で、ロットの数量も受払表も変えない。引当中のロットは空き（数量−引当）の範囲でだけほかに使え、使えなくなったら引当を自動で外して記録を残す。 |
| 受払表の工程の行は履歴から再現する。 | ロットが次の工程へ進んでも受払は立たない。工程遷移履歴から各時点のロットの工程を再現して「前工程から・次工程へ」を、移動伝票から「移動入・移動出・輸送中」を作る。 |
| 原価と販売単価を混ぜない。 | 受払表の金額は受入単価と加工費（工数×賃率）から求めた月の総平均で、締めた月は変えない。受注の販売単価は受注・出荷の金額にだけ使う。 |

## 概念の用語

| 概念 | 説明 | ドメイン |
|---|---|---|
| 法人 | 会計と取引の単位となる会社。データの所有と管理の境界になる。 | マスタ |
| 拠点 | 物が置かれ作業される場所の単位。自社工場・グループ工場・外注先・倉庫を含む。 | マスタ |
| 品目 | 法人ごとに定義する物の種類。工程を経ると別の品目になる。区分は原材料・中間品・製品。 | マスタ |
| グループ共通品目 | 法人間で異なる品目コードを1つに対応づけるハブ。 | マスタ |
| 工程 | 作業の種類（加工・組立・選別・検査など）の定義。 | マスタ |
| 工程グループ | 複数製品で共有する工程の並び。1つの工程は複数のグループに属してよい。各ステップは種別（自社・外注・法人間移動）を持つ。 | マスタ |
| 製品BOP | 製品ごと・版ごとの製造手順。どの工程グループをどの順で使うかを定める。 | マスタ |
| 品目割当 | 製品BOPのステップごとに投入品目と産出品目を定めたもの。部品構成(BOM)もこれで持つ。 | マスタ |
| 検査規格 | 品目と工程ごとの検査項目と合否基準。版を持つ。 | マスタ |
| 作業標準 | 品目と工程ごとの作業の手順と管理のポイント。版を持ち、承認済の版を工程実績入力で見る。 | マスタ |
| ロット（現品票） | 現品票1枚が指す物の塊。番号は全社一意で、1か所・1ステップに全量がある。品目と製品BOP（版）を指定した発行で仕掛が始まる。 | 実行 |
| ロット変換 | 入力ロット群から出力ロット群を作る取引。系譜を作る唯一の手段。 | 実行 |
| 工程実績 | 誰が・どの装置で・いつ作業したかの記録。ロットと製品BOPのステップを直接指し、ロット変換とは別に持つ。 | 実行 |
| 工程実績不良 | 工程実績の不良数を理由ごとに分けた内訳。理由は工程ごとの不良理由から選ぶ。 | 実行 |
| 工程実績区間 | 工程実績の作業を、着手・中断・再開・完了で区切った時間の区間。中断の理由を持ち、工数と稼働時間の元になる。 | 実行 |
| 検査結果 | ロットに対する検査の測定値と判定。検査規格の版に従い、不合格は不適合・保留につながる。 | 実行 |
| 受払 | ロットごとの数量の増減の記録。受入・産出・投入・出荷・廃棄・棚卸調整がある。 | 在庫・系譜 |
| 移動伝票 | 同一法人内で拠点間・場所間にロットを運ぶ記録。所有は変わらない。無償支給の外注先への持ち出しもこれで表す。 | 在庫・系譜 |
| 出荷・受入 | 法人の外へ物を出す記録と、外から物を受け入れる記録。相手は顧客・グループ法人・外注先（有償支給）・仕入先。 | 在庫・系譜 |
| 法人間ロット対応 | 出荷側ロットと受入側ロットを結び、法人や有償支給の外注先をまたいで系譜をつなぐ記録。 | 在庫・系譜 |
| 棚卸 | 拠点ごとに実数を数え、帳簿との差を受払（棚卸調整）として残す。 | 在庫・系譜 |
| 受注 | 顧客・グループ法人からの注文。明細（品目・数量・納期・販売単価）ごとに、引当・出荷準備・出荷を分けて進める（分納）。 | 在庫・系譜 |
| 受注引当 | 受注明細に出荷拠点の良品在庫のロットと数量を割り当てたもの。状態は引当中・出荷準備中・出荷済・解除・自動解除。受払は作らない。 | 在庫・系譜 |
| 販売単価 | 取引先×品目×単位ごとに有効開始日で持つ販売の単価。受注明細の単価の初期値で、原価には入れない。 | マスタ |
| 仕入単価・賃率 | 受入単価の初期値にする仕入の単価と、加工費（工数×賃率）を出す拠点×作業区の1時間あたりの金額。 | マスタ |
| 受払表 | 拠点×工程×品目×単位の行で、期首残・受・払・棚卸調整・期末残を期間で集計した表。金額は月の総平均で出す。 | 在庫・系譜 |
| 月次締め | 法人ごとに月の平均単価と期末の数量・金額を保存して確定すること。古い月から順で、締めた月は変えない。 | 在庫・系譜 |
| 外部指示番号 | 既存の仕組みが出した指示の番号。ロットに参照用の文字列として写すだけで、検証や集計には使わない。 | 外部（参照のみ） |

## ER図

### 凡例

実線の箱は本ドメインの表、破線の箱は他ドメインの表（参照）、点線の箱はビュー。本ドメインの箱には実装済みの全列（共通7列を除く）を載せる。列の印は PK＝主キー、FK＝外部キー、UK＝一意キー。線の両端の数字は多重度。

### dm_er_m1 組織・装置（master）

マスタ（組織・装置）。外注先も拠点として持ち、取引先と結ぶ。

```grid
M_TORIHIKISAKI  M_HOUJIN    .
M_HOKAN_BASHO   M_KYOTEN    M_SOUCHI_KATASHIKI
M_SAGYOUSHA     M_SAGYOUKU  M_SOUCHI
```

- 線を引く M_KYOTEN.HOUJIN_ID

### dm_er_m2 品目・検査規格・作業標準・変更（master）

マスタ（品目・検査規格・作業標準・変更）。検査規格と作業標準は品目×工程ごとに版で持つ。変更依頼は対象区分＋対象IDで品目・製品BOP・工程グループ・検査規格を指す（線は省略）。

```grid
M_HINMOKU_TANI_KANSAN   M_HINMOKU       M_HINMOKU_TAIOU   M_KYOUTSUU_HINMOKU
M_KENSA_KIKAKU_KOUMOKU  M_KENSA_KIKAKU  M_SAGYOU_HYOUJUN  M_SAGYOU_HYOUJUN_TEJUN
T_HENKOU_IRAI           M_KOUTEI*       .                 .
```

### dm_er_m3 工程・工程グループ（master）

マスタ（工程・工程グループ）。支給形態は外注ステップだけが持つ。グループ内遷移から遷移元・遷移先ステップへの線は省略。

```grid
M_SOUCHI_KATASHIKI*  M_KOUTEI_SOUCHI_KATASHIKI  M_KOUTEI
M_KOUTEI_GROUP_SENI  M_KOUTEI_GROUP             M_KOUTEI_GROUP_STEP
```

- 線を引かない M_KOUTEI_GROUP_SENI.SENI_MOTO_KOUTEI_GROUP_STEP_ID
- 線を引かない M_KOUTEI_GROUP_SENI.SENI_SAKI_KOUTEI_GROUP_STEP_ID

### dm_er_m4 製品BOP（master）

マスタ（製品BOP）。品目は最終産出品（左上）と投入・産出品目（右下）の2か所で参照する。

```grid
M_HINMOKU*             M_SEIHIN_BOP           M_KOUTEI_GROUP*
M_BOP_STEP_KYOTEN      M_BOP_SHIYOU_KASHO     M_BOP_SENI
M_KOUTEI_GROUP_STEP*   M_BOP_HINMOKU_WARIATE  M_HINMOKU*
```

### dm_er_m7 かんばん設定（master）

マスタ（かんばん）。拠点×対象品目ごとに、枚数・収容数・発行数量を持つ。製品BOPの版は持たず、発行の時点で対象品目の承認済の版を選ぶ。仕掛・在庫の枚数はロットから毎回数え、表に持たない。

```grid
M_KYOTEN*  M_KANBAN  M_HINMOKU*
```

### dm_er_m5 原価のマスタ（master）

マスタ（原価）。仕入単価は取引先×品目×単位、賃率は拠点×作業区ごとに有効開始日で持つ。どちらも法人の機能通貨。

```grid
M_TORIHIKISAKI*  M_SHIIRE_TANKA  M_HINMOKU*
M_KYOTEN*        M_CHINRITSU     M_SAGYOUKU*
```

### dm_er_m6 販売のマスタ（master）

マスタ（販売）。販売単価は取引先（顧客・グループ会社）×品目×単位ごとに有効開始日で持ち、受注明細の単価の初期値にする。法人の機能通貨で、原価のマスタとは混ぜない。

```grid
M_TORIHIKISAKI*  M_HANBAI_TANKA  M_HINMOKU*
```

### dm_er_e1 ロット・ロット変換・工程実績（exec）

実行（ロット・ロット変換・工程実績）。系譜はロット変換の入力と出力だけが作る。工程実績はロットと製品BOPの使用箇所・ステップを直接指し、ロット変換とは 1：0..N でつながる。出力ロット（左下）は上のロットと同じ表。

```grid
T_LOT_HENKAN_NYUURYOKU    T_LOT                       T_KOUTEI_JISSEKI_LOT
T_LOT_HENKAN              T_KOUTEI_JISSEKI            M_BOP_SHIYOU_KASHO*
T_LOT_HENKAN_SHUTSURYOKU  T_KOUTEI_JISSEKI_SAGYOUSHA  T_KOUTEI_JISSEKI_SOUCHI
T_LOT*                    .                           .
```

- 線を引かない T_LOT_HENKAN.TORIKESHI_TAISHOU_LOT_HENKAN_ID
- 線を引かない T_LOT.GENZAI_BOP_SHIYOU_KASHO_ID
- 参照の列 M_BOP_SHIYOU_KASHO: BOP_SHIYOU_KASHO_ID, SEIHIN_BOP_ID

### dm_er_e3 工程実績の不良・区間（exec）

実行（工程実績の不良・区間）。工程実績不良は不良の理由別の数を、工程実績区間は着手・中断・再開・完了で区切った作業の区間を持つ。理由はどちらもコードマスタの値で、外部キーの線は省略。

```grid
T_KOUTEI_JISSEKI_FURYOU  T_KOUTEI_JISSEKI*  T_KOUTEI_JISSEKI_KUKAN
```

### dm_er_e2 工程進行・品質・現品票（exec）

実行（工程進行・品質・現品票）。仕掛は現品票の発行（発行区分＝仕掛開始）で始まる。戻り先・復帰先ステップはロットの列で持つ。製造日・使用期限もロットの列で持ち、使用期限を後から変えたときは理由とともに使用期限変更履歴に残す。

```grid
M_SAIBAN_HANI*        T_GENPINHYO_HAKKOU_RIREKI  M_KENSA_KIKAKU*
T_LOT_KOUTEI_RIREKI   T_LOT*                     T_KENSA_KEKKA
T_LOT_HORYUU          T_FUTEKIGOU                T_KENSA_KEKKA_MEISAI
T_LOT_KIGEN_RIREKI    .                          M_KENSA_KIKAKU_KOUMOKU*
```

### dm_er_e4 製造指示（exec）

実行（製造指示）。何を（製品BOPの版と発行する品目）・どこで（製造拠点）・いつまでに・いくつ作るか。現品票の発行でロットが指示を指し、工程の産出・分割・統合（同じ指示どうし）で受け継ぐ。引継ぎでは前の指示から外れ、引継ぎ先の指示を選べば付け替える。指示に充てた数量（着手分）は製造指示充当に残し、仕掛・在庫の内訳はロットから毎回数える。受注明細は任意（受注から作ったとき）。

```grid
M_SEIHIN_BOP*  T_SEIZOU_SHIJI         T_JUCHU_MEISAI*
M_HINMOKU*     T_SEIZOU_SHIJI_JUUTOU  M_KYOTEN*
.              T_LOT*                 .
```

- 線を引かない T_LOT.MAE_SEIZOU_SHIJI_ID

- 線を引かない T_LOT.HINMOKU_ID
- 線を引かない T_LOT.SEIHIN_BOP_ID
- 線を引かない T_LOT.SHOZAI_KYOTEN_ID

### dm_er_e5 装置の状態の履歴（exec）

実行（装置の状態の履歴）。装置の稼働・停止・保全中・廃止を追記で残し、終了日時が空の行が今の状態（装置の稼働状態と同じ）。工程実績の中断（装置異常）で止めたとき・その再開で戻したときは工程実績を持つ。停止の時間・回数・理由別の集計はこの表から、実作業の時間は工程実績装置と工程実績区間から数える。

```grid
M_SOUCHI*  T_SOUCHI_JOUTAI_RIREKI  T_KOUTEI_JISSEKI*
```

### dm_er_s1 出荷・受入・ロット対応（stock）

在庫・系譜（出荷・受入・ロット対応）。法人間ロット対応はロットを2回参照する（出荷側・受入側）。受発注の伝票は持たず、相手の伝票番号は GAIBU_DENPYOU_NO に文字列で残す。点線はビューの導出元。

```grid
T_SHUKKA  T_SHUKKA_MEISAI  V_LOT_KEIFU
T_UKEIRE  T_LOT_TAIOU      T_LOT*
```

- 線 V_LOT_KEIFU .. T_LOT_TAIOU

### dm_er_s4 受注・引当（stock）

在庫・系譜（受注・引当）。受注明細×ロット×引当数を受注引当に持ち、出荷準備で出荷明細を指す（出荷明細と受注明細の対応）。引当は受払を作らない。出荷明細は受注なしの出荷（倉庫の配分）にもある。受注先の取引先・相手法人・出荷拠点への線は省略。

```grid
T_JUCHU    T_JUCHU_MEISAI    M_HINMOKU*
.          T_JUCHU_HIKIATE   T_LOT*
T_SHUKKA*  T_SHUKKA_MEISAI*  .
```

- 線 T_SHUKKA_MEISAI N -- 1 T_SHUKKA
- 参照の列 T_SHUKKA_MEISAI: SHUKKA_MEISAI_ID, SHUKKA_ID, LOT_ID
- 線を引かない T_JUCHU.TORIHIKISAKI_ID
- 線を引かない T_JUCHU.AITE_HOUJIN_ID
- 線を引かない T_JUCHU.KYOTEN_ID

### dm_er_s2 受払・移動・棚卸（stock）

在庫・系譜（受払・移動・棚卸）。移動伝票は移動元・移動先の2回拠点を参照する。移動は受払を作らない。点線はビューの導出元。

```grid
T_IDOU_DENPYOU  T_LOT*               T_LOT_UKEHARAI
M_KYOTEN*       T_TANAOROSHI_MEISAI  V_ZAIKO_ZANDAKA
.               T_TANAOROSHI         .
```

- 線 V_ZAIKO_ZANDAKA .. T_LOT

### dm_er_s3 月次締め（stock）

在庫・系譜（月次締め）。締めは法人×月の見出しと、拠点・品目・単位・工程・区分ごとの数量・金額の行、月末のロットの状態（所在・工程・数量・輸送中）の行で持つ。工程はコードで持つので工程の表への線は無い（月次締めロットの拠点・移動元拠点への線は省略）。

```grid
M_HOUJIN*  T_GETSUJI_SHIME         .
M_KYOTEN*  T_GETSUJI_SHIME_MEISAI  M_HINMOKU*
T_LOT*     T_GETSUJI_SHIME_LOT     T_IDOU_DENPYOU*
```

- 線を引く T_GETSUJI_SHIME.HOUJIN_ID
- 線を引かない T_GETSUJI_SHIME_LOT.IDOU_MOTO_KYOTEN_ID
- 線を引かない T_GETSUJI_SHIME_LOT.KYOTEN_ID

### dm_er_c 共通（common）

共通。コードマスタ・連携送信・連携受信・監査ログ・アラートルールは他の表と外部キーを持たず、業務キーやIDの値でつながるため図に線は無い。

```grid
M_USER         M_USER_ROLE        M_ROLE
T_KANSA_LOG    M_KYOTEN*          M_ROLE_KENGEN
M_SAIBAN_HANI  M_KYOTEN_CALENDAR  M_ALERT_RULE
M_CODE         T_RENKEI_SOUSHIN   T_RENKEI_JUSHIN
```
