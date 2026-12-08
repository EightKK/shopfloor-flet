# データモデル設計書

表・列の定義の正本。`tools/gen_ddl.py`（schema.sql）と `tools/gen_docs_data.py`（設計閲覧の表定義）がこの文書を読む。
表や列を変えるときはここを直してから、[DEVELOPMENT.md](DEVELOPMENT.md) §5 の順に生成し直す（schema.sql・tables.py を手で直さない）。

この文書で決めるのは、表の並び（ドメイン）・論理名・説明・列の並び・主キー／外部キー／一意キー。型・NOT NULL・既定値・
追加の CHECK は `tools/gen_ddl.py` の規則（列名の接尾辞と TYPE_OVERRIDES など）で決まり、区分値は `src/genpin/schema/codes.py`
だけで定義する（列名が `〜_KBN` なら codes.py のコード種別に対応させる）。業務の判断として補ったことは docs/DESIGN_NOTES.md に書く。

## 書き方

- `## 〇〇の表（master）` … ドメインの章。括弧の中は master／exec／stock／common のどれか。
- `### 物理名 論理名` … 表（ビューは論理名の後ろに「（ビュー）」）。すぐ下の段落が表の説明（1段落）。
- `- 印 列名 論理名` … 列を並び順に書く。印は PK（主キー）・FK（外部キー。参照先は列名の末尾が主キー名に合う表）・
  UK（その列だけで一意）・FK/UK・PK/FK のどれか、または無し。論理名に「任意」を含む列は一意キー・法人の列でも NULL を許す。
- `- UK (列, 列)` … 複数列の一意キー（論理削除していない行の中で一意）。
- `- 補 列名 論理名` … 元の設計の後で、画面・業務ロジックのために補った列（表の最後に付く。設計閲覧で「実装で補った列」と出る）。
- ビューの列は名前と論理名だけ。ビューの中身は `tools/gen_ddl.py` の VIEWS に書く。
- 共通7列は各表に書かない（全表に付く）。

## 全テーブル共通の7列

| 物理名 | 論理名 | 内容 |
|---|---|---|
| TOUROKUSHA | 登録者 | レコードを登録した利用者の利用者コード（M_USER.LOGIN_ID）。バッチ・連携はそのシステム利用者 |
| TOUROKU_NICHIJI | 登録日時 | 登録した日時（UTC） |
| TOUROKU_SHORI | 登録処理 | 登録したプログラム名（画面ID・API名・バッチ名） |
| KOUSHINSHA | 更新者 | 最後に書き換えた利用者の利用者コード。登録時は登録者と同じ |
| KOUSHIN_NICHIJI | 更新日時 | 最後に書き換えた日時（UTC）。登録時は登録日時と同じ |
| KOUSHIN_SHORI | 更新処理 | 最後に書き換えたプログラム名。登録時は登録処理と同じ |
| SAKUJO_FLG | 論理削除フラグ | 0＝有効、1＝削除。既定 0 |

## 共通列の扱い

| 項目 | 決めごと |
|---|---|
| 記載の省略 | 共通7列はビューを除く全テーブルに付ける。各エンティティの定義表とER図では省略し、この表でだけ示す。 |
| 参照の対象 | 参照・集計・ビューは SAKUJO_FLG＝0 の行だけを対象にする。 |
| 一意制約 | 一意制約は SAKUJO_FLG＝0 の行に対して掛ける（部分一意インデックス）。定義表の UK はすべてこの意味である。 |
| 論理削除の使い道 | 誤って作ったマスタや未使用の下書きを無効にするために使う。使わなくなったマスタは状態（廃止・停止など）で表す。 |
| 実績系の訂正 | 工程実績・ロット変換・受払などの訂正は従来どおり取消取引で行い、論理削除フラグを訂正の手段にしない。受払・ロット変換・系譜に関わる行は、取消取引を経ずに論理削除してはならない。 |

## 命名規約

| 項目 | 規約 | 例 |
|---|---|---|
| 接頭辞 | テーブル名は接頭辞＋ローマ字の大文字スネークケース。マスタは M_、トランザクション（実績・伝票・履歴・連携・ログ）は T_、ビューは V_。 | M_HINMOKU、T_KOUTEI_JISSEKI、V_LOT_KEIFU |
| 主キー | テーブル名から接頭辞を除いたもの＋_ID。代理キーとし、業務上の意味を持たせない。 | KOUTEI_JISSEKI_ID、SHUKKA_MEISAI_ID、KOUTEI_ID |
| 外部キー | 参照先の主キー名をそのまま使う。同じ表を役割を変えて参照するときは、役割を前に付ける。 | KOUTEI_ID、SHOYUU_HOUJIN_ID、IDOU_MOTO_KYOTEN_ID、IDOU_SAKI_KYOTEN_ID |
| ローマ字の方式 | ヘボン式のワープロ表記。長音は OU／UU と書く。し＝SHI、ち＝CHI、つ＝TSU、じ＝JI、ふ＝FU、しゃ＝SHA、促音は子音を重ね、「ん」は N。 | 工程＝KOUTEI、数量＝SUURYOU、出荷＝SHUKKA、実績＝JISSEKI |
| 外来語・略語 | 英語の綴りで書く。 | LOT、GROUP、STEP、USER、ROLE、CODE、CALENDAR、ALERT、RULE、LOG、ORDER、CHAIN、BOP、BOM、MPS、MRP、LT |
| 接尾辞 | 識別子 _ID、コード _CD、番号 _NO、名称 _MEI、区分 _KBN、フラグ _FLG、数量 _SUU または SUURYOU、日時 _NICHIJI、日付 _BI。版は HAN、順序は JUN、備考は BIKOU。 | KOUTEI_CD、GENPINHYO_NO、JOUTAI_KBN、HORYUU_FLG、RYOUHIN_SUU、TEKIYOU_KAISHI_BI |
| 既存資産の列名 | 品目の業務キーは既存の列名を変えない。 | ITM_CD、SUB1、SUB2、SUB3 |
| 論理名 | 日本語の業務用語で付ける。物理名との対応は各表の見出しに並べて示す。 | ロット変換／T_LOT_HENKAN |

## 設計規約

| 項目 | 決めごと | 例 |
|---|---|---|
| 業務キー | 一意制約（UK）で守る。複数列の組合せも使う。 | GENPINHYO_NO、(HOUJIN_ID, ITM_CD, SUB1, SUB2, SUB3) |
| 外部の番号 | 本システムが持たない伝票・指示の番号は参照用の文字列で持つ。外部キーにせず、検証や集計にも使わない。 | GAIBU_SHIJI_NO、GAIBU_DENPYOU_NO |
| 法人による分離 | 全表に法人の列（HOUJIN_ID。所有を表す表では SHOYUU_HOUJIN_ID）を持ち、行レベルセキュリティで法人ごとに分ける。明細表も親と同じ値を持つ（表では記載を省略）。グループ共通マスタは除く。2法人にまたがる表は両側の列で判定する。 | 共通マスタ：M_HOUJIN、M_KYOUTSUU_HINMOKU、M_ROLE、M_ROLE_KENGEN、M_CODE／両側判定：T_LOT_TAIOU |
| 時刻 | 日時はUTCで保存し、表示は拠点のタイムゾーンに直す。カレンダーなど日付だけの項目は拠点の現地日付。 | HASSEI_NICHIJI、HIZUKE |
| 実績系 | 追記のみ。訂正は取消取引を追記して行い、元の取引は状態だけを取消に変える。 | T_LOT_HENKAN、T_LOT_UKEHARAI、T_KOUTEI_JISSEKI |
| 版管理 | HAN（版）と JOUTAI_KBN（版の状態：作成中・承認済・廃止）を持つ。変更できるのは作成中の版（と子の表）だけで、変更は新しい版（作成中）で行う。承認で作成中→承認済にし、同じ対象の承認済の版を廃止にする。有効な版＝承認済の版（承認したその場で切り替わる。日付で切り替える予約は持たない）。TEKIYOU_KAISHI_BI（適用開始日）はいつから有効になったかの記録で、今日より先の日付の版は承認できない。登録済みの製造指示は登録したときの版で作り切る（廃止の版でも、その版の未完了の指示を指定した発行はできる）。 | M_SEIHIN_BOP、M_KOUTEI_GROUP、M_KENSA_KIKAKU、M_SAGYOU_HYOUJUN |
| 区分値 | CHECK制約で値を限定し、表示名は M_CODE に持つ。 | BUTSURI_JOUTAI_KBN、SHUKKASAKI_KBN |
| 数量 | 品目の基準単位で持つ。他の単位は品目単位換算で変換する。 | GENZAI_SUURYOU、ZOUGEN_SUURYOU |
| 削除 | 物理削除しない。論理削除（SAKUJO_FLG）の扱いは上の「共通列の扱い」による。 |  |

## 整合性の制約

| 制約 | 内容 | 守り方 |
|---|---|---|
| 現品票番号とロットは1対1 | T_LOT.GENPINHYO_NO に一意制約。再発行は現品票発行履歴に行を足すだけで、ロットは変えない。 | 一意制約 |
| 仕掛開始のロットはBOPの版を持つ | 発行区分が仕掛開始の現品票では、ロットの品目と製品BOP（版）が必須。版は承認済であること。 | CHECK＋発行時の検査 |
| 工程実績はロットのBOPに沿う | 工程実績の使用箇所はロットの製品BOP（版）に属し、ステップはロットの次ステップと一致すること。実施拠点・装置型式・保留と品質状態も着手時に検証する。 | 着手時の検査 |
| 支給形態は外注ステップだけ | ステップ種別＝外注のとき、そしてそのときだけ SHIKYUU_KEITAI_KBN を持つ。 | CHECK |
| 受払・ロット変換・ロット数量は同時に更新 | ロット変換の確定、出荷、受入、棚卸の確定では、受払の追記と T_LOT.GENZAI_SUURYOU の更新を同一トランザクションで行う。 | 1トランザクション＋夜間照合 |
| 分割・統合では数量が変わらない | 種別が分割・統合のとき、入力数量の合計＝出力数量の合計、品目も同じであること。 | 確定時の検査 |
| 取消は下流から順に | 出力ロットが下流の確定済み変換で使われている変換は取り消せない。下流の変換から順に取り消す。 | 取消時の検査 |
| ロット対応は出荷と受入の両側が揃う | T_LOT_TAIOU は出荷明細と受入の両方を持つ。出荷側ロットは出荷済、受入側ロットはその受入で作ったロットであること。 | NOT NULL＋登録時の検査 |
| ロットは常に1か所・1ステップに全量 | 所在拠点・現在ステップはロットに1つだけ持つ。一部だけ動かす・処理するときは先に分割する。 | 列の構造＋業務ルール |
| ロットの状態の組み合わせ | 消費済・出荷済・廃棄は数量0、仕掛中は工程の中、使用箇所とステップ・戻り先と復帰先はそろって持つ、着手中は仕掛中か在庫、など（T_LOT の「状態の組み合わせ」）。物理状態は決まった向きにだけ動き、消費済・出荷済から戻すのは取消だけ。 | CHECK＋書き込みの入口の検査 |
| 保留フラグと保留の一致 | 解除されていない保留が1件以上あるとき、そしてそのときだけ HORYUU_FLG＝真。 | 1トランザクション |
| 不良の理由別の数と不良数の一致 | 工程実績不良の FURYOU_SUU の合計は、工程実績の FURYOU_SUU と一致すること。 | 完了登録時の検査 |
| 採番範囲が重ならない | 拠点に割り当てる現品票番号の範囲は全社で重複しない。 | 排他制約（範囲型） |
| 二重計上の防止 | 連携受信は MESSAGE_ID、オフライン入力は TANMATSU_TORIHIKI_ID の一意制約で、同じ取引を2回取り込まない。 | 一意制約 |
| 論理削除は取消取引を経てから | 受払・ロット変換・系譜に関わる行（T_LOT_UKEHARAI、T_LOT_HENKAN、T_LOT_HENKAN_NYUURYOKU、T_LOT_HENKAN_SHUTSURYOKU、T_LOT_TAIOU）は、取消取引を経ずに SAKUJO_FLG＝1 にしない。実績系の訂正に論理削除を使わない。 | 更新時の検査（トリガー）＋権限 |

## マスタの表（master）

組織・取引先・装置・作業者、品目と単位、工程・工程グループ・製品BOP、検査規格・作業標準、かんばん設定、変更依頼と、金額のマスタ（原価の仕入単価・賃率、販売の販売単価）。金額のマスタは取引先×品目×単位（賃率は拠点×作業区）ごとに有効開始日で持ち、法人の機能通貨で、原価と販売を混ぜない。

### M_HOUJIN 法人

グループ共通マスタ。行レベル分離のキーそのもの。

- PK HOUJIN_ID 法人ID
- UK HOUJIN_CD 法人コード
- HOUJIN_MEI 法人名
- KUNI_CD 国
- KINOU_TSUUKA_CD 機能通貨
- KIJUN_TIMEZONE 基準タイムゾーン

### M_KYOTEN 拠点

拠点コードはグループで一意。外注先も拠点として持ち、預け在庫の所在を表す。

- PK KYOTEN_ID 拠点ID
- UK KYOTEN_CD 拠点コード
- FK HOUJIN_ID 管理元法人
- KYOTEN_KBN 拠点区分
- FK TORIHIKISAKI_ID 取引先
- TIMEZONE タイムゾーン
- 補 KYOTEN_MEI 拠点名

### M_SAGYOUKU 作業区

装置・作業者・場所の所属単位。

- PK SAGYOUKU_ID 作業区ID
- FK HOUJIN_ID 法人
- FK KYOTEN_ID 拠点
- SAGYOUKU_CD 作業区コード
- UK (KYOTEN_ID, SAGYOUKU_CD)
- SAGYOUKU_MEI 作業区名

### M_HOKAN_BASHO 場所

ロットの所在を拠点より細かく示す。

- PK HOKAN_BASHO_ID 場所ID
- FK HOUJIN_ID 法人
- FK KYOTEN_ID 拠点
- FK SAGYOUKU_ID 作業区（任意）
- HOKAN_BASHO_CD 場所コード
- UK (KYOTEN_ID, HOKAN_BASHO_CD)
- HOKAN_BASHO_KBN 場所区分
- 補 HOKAN_BASHO_MEI 場所名

### M_TORIHIKISAKI 取引先

ERP とつなぐときは、顧客・仕入先・外注先・グループ会社とも ERP が正本で、本システムは写しを持つ（現場用の属性 AITE_HOUJIN_ID だけを本システムで直す。ARCHITECTURE §10・DESIGN_NOTES 228）。上位なしで使うときは、外注先とグループ会社は本システムが正本。顧客・仕入先は外部システムからの写し。

- PK TORIHIKISAKI_ID 取引先ID
- FK HOUJIN_ID 法人
- TORIHIKISAKI_CD 取引先コード
- UK (HOUJIN_ID, TORIHIKISAKI_CD)
- TORIHIKISAKI_KBN 取引先区分
- FK AITE_HOUJIN_ID 相手法人（グループ会社のとき）
- GAIBU_CD 販売管理・購買側のコード
- 補 TORIHIKISAKI_MEI 取引先名

### M_SOUCHI_KATASHIKI 装置型式

工程で使える装置は型式で定義する。

- PK SOUCHI_KATASHIKI_ID 装置型式ID
- FK HOUJIN_ID 法人
- SOUCHI_KATASHIKI_CD 装置型式コード
- UK (HOUJIN_ID, SOUCHI_KATASHIKI_CD)
- SOUCHI_KATASHIKI_MEI 型式名
- KATABAN 型番

### M_SOUCHI 装置

個体ごとの品目認定は持たない。着手時は型式と稼働状態で検証する。稼働状態は今の状態で、装置状態履歴の終了日時が空の行と必ず一致させる（変えるのは設備の画面と工程実績の中断・再開だけ。マスタ保守では登録時の最初の状態だけを決める）。

- PK SOUCHI_ID 装置ID
- FK HOUJIN_ID 法人
- FK SOUCHI_KATASHIKI_ID 装置型式
- FK KYOTEN_ID 拠点
- FK SAGYOUKU_ID 作業区
- SOUCHI_CD 装置コード
- UK (KYOTEN_ID, SOUCHI_CD)
- KADOU_JOUTAI_KBN 稼働状態
- 補 SOUCHI_MEI 装置名

### M_SAGYOUSHA 作業者

作業者カードのスキャンで特定する。利用者アカウントを持たない作業者も登録できる。

- PK SAGYOUSHA_ID 作業者ID
- FK HOUJIN_ID 法人
- FK SAGYOUKU_ID 所属作業区
- SAGYOUSHA_CD 作業者コード
- UK (HOUJIN_ID, SAGYOUSHA_CD)
- FK USER_ID 利用者（任意）
- YUUKOU_FLG 有効
- 補 SAGYOUSHA_MEI 作業者名

### M_HINMOKU 品目

品目は法人ごと。SUB未使用は空文字とし NULL を入れない（一意制約を効かせるため）。YUUKOU_NISSUU（有効日数）があれば、ロットの使用期限＝製造日＋有効日数（無ければ期限を管理しない）。SHUKKA_KENSA_FLG が 1 の品目は、品質状態が合格か条件付き合格のロットだけを顧客へ出荷できる（出荷前検査）。

- PK HINMOKU_ID 品目ID
- FK HOUJIN_ID 法人
- ITM_CD 品目コード
- SUB1 補助コード1
- SUB2 補助コード2
- SUB3 補助コード3
- UK (HOUJIN_ID, ITM_CD, SUB1, SUB2, SUB3)
- HINMOKU_MEI 品目名
- HINMOKU_KBN 品目区分
- KIJUN_TANI 基準単位
- LOT_KANRI_KBN ロット管理
- ZUMEN_SANSHOU 図面の参照先
- YUUKOU_NISSUU 有効日数（任意）
- SHUKKA_KENSA_FLG 出荷前検査

### M_HINMOKU_TANI_KANSAN 品目単位換算

例：1リール＝5,000個。数量は基準単位で保持する。

- PK HINMOKU_TANI_KANSAN_ID 単位換算ID
- FK HOUJIN_ID 法人
- FK HINMOKU_ID 品目
- TANI 単位
- UK (HINMOKU_ID, TANI)
- KANSAN_KEISUU 基準単位への換算係数

### M_KYOUTSUU_HINMOKU グループ共通品目

グループ共通マスタ（HOUJIN_ID なし）。法人間で品目をつなぐハブ。

- PK KYOUTSUU_HINMOKU_ID グループ共通品目ID
- UK KYOUTSUU_HINMOKU_CD 共通品目コード
- KYOUTSUU_HINMOKU_MEI 共通品目名
- KIJUN_TANI 基準単位

### M_HINMOKU_TAIOU 品目対応

法人品目1つは共通品目1つに対応（HINMOKU_ID 一意）。換算係数は法人品目1単位あたりの共通品目数量。

- PK HINMOKU_TAIOU_ID 品目対応ID
- FK HOUJIN_ID 法人
- FK/UK HINMOKU_ID 法人品目
- FK KYOUTSUU_HINMOKU_ID グループ共通品目
- KANSAN_KEISUU 換算係数

### M_KOUTEI 工程

作業の種類の定義。順序は持たない。

- PK KOUTEI_ID 工程ID
- FK HOUJIN_ID 法人
- KOUTEI_CD 工程コード
- UK (HOUJIN_ID, KOUTEI_CD)
- KOUTEI_MEI 工程名
- KOUTEI_KBN 工程区分

### M_KOUTEI_SOUCHI_KATASHIKI 工程装置型式

工程で使える装置型式。着手時の装置検証に使う。

- PK KOUTEI_SOUCHI_KATASHIKI_ID 工程装置型式ID
- FK HOUJIN_ID 法人
- FK KOUTEI_ID 工程
- FK SOUCHI_KATASHIKI_ID 装置型式
- UK (KOUTEI_ID, SOUCHI_KATASHIKI_ID)

### M_KOUTEI_GROUP 工程グループ

複数製品で共有する。承認済の版は変更せず、変更は新しい版で行う。

- PK KOUTEI_GROUP_ID 工程グループID
- FK HOUJIN_ID 法人
- KOUTEI_GROUP_CD 工程グループコード
- HAN 版
- UK (HOUJIN_ID, KOUTEI_GROUP_CD, HAN)
- TEKIYOU_KAISHI_BI 有効開始日
- JOUTAI_KBN 状態
- 補 KOUTEI_GROUP_MEI 工程グループ名

### M_KOUTEI_GROUP_STEP グループ内ステップ

1つの工程は複数のグループに属してよい。ステップ種別は着手時の検証と、移動が要るかの判定に使う。支給形態は外注ステップだけが持つ。

- PK KOUTEI_GROUP_STEP_ID ステップID
- FK KOUTEI_GROUP_ID 工程グループ
- STEP_NO ステップ番号
- UK (KOUTEI_GROUP_ID, STEP_NO)
- FK KOUTEI_ID 工程
- STEP_SHUBETSU_KBN ステップ種別
- SHIKYUU_KEITAI_KBN 支給形態（外注ステップのみ）

### M_KOUTEI_GROUP_SENI グループ内遷移

グループ内の標準の流れ。製品ごとの例外は遷移ルールで表す。

- PK KOUTEI_GROUP_SENI_ID 遷移ID
- FK KOUTEI_GROUP_ID 工程グループ
- FK SENI_MOTO_KOUTEI_GROUP_STEP_ID 遷移元ステップ
- FK SENI_SAKI_KOUTEI_GROUP_STEP_ID 遷移先ステップ
- UK (SENI_MOTO_KOUTEI_GROUP_STEP_ID, SENI_SAKI_KOUTEI_GROUP_STEP_ID)
- SENI_SHUBETSU_KBN 遷移区分

### M_SEIHIN_BOP 製品BOP

承認済の版は変更しない。ロットは仕掛開始時に指定した版を保持する。

- PK SEIHIN_BOP_ID 製品BOP ID
- FK HOUJIN_ID 法人
- FK HINMOKU_ID 対象品目（最終産出品）
- HAN 版
- UK (HINMOKU_ID, HAN)
- TEKIYOU_KAISHI_BI 有効開始日
- JOUTAI_KBN 状態
- FK HENKOU_IRAI_ID 変更依頼

### M_BOP_SHIYOU_KASHO グループ使用

同じ工程グループを1つのBOPで複数回使ってよい（使用箇所で区別）。標準LTは滞留の判定に使う。

- PK BOP_SHIYOU_KASHO_ID 使用箇所ID
- FK SEIHIN_BOP_ID 製品BOP
- SHIYOU_JUN 使用順
- UK (SEIHIN_BOP_ID, SHIYOU_JUN)
- FK KOUTEI_GROUP_ID 工程グループ
- FK KITEI_JISSHI_KYOTEN_ID 既定の実施拠点
- HYOUJUN_LT 標準LT（日）

### M_BOP_STEP_KYOTEN ステップ拠点上書き

既定拠点と違うステップだけ登録する。

- PK BOP_STEP_KYOTEN_ID 上書きID
- FK BOP_SHIYOU_KASHO_ID 使用箇所
- FK KOUTEI_GROUP_STEP_ID ステップ
- UK (BOP_SHIYOU_KASHO_ID, KOUTEI_GROUP_STEP_ID)
- FK JISSHI_KYOTEN_ID 実施拠点

### M_BOP_HINMOKU_WARIATE 品目割当

ステップ途中の品目変化、1→N・N→1、選別のランク別品目もここで表す。多段の部品構成はビューで導出する。

- PK BOP_HINMOKU_WARIATE_ID 品目割当ID
- FK BOP_SHIYOU_KASHO_ID 使用箇所
- FK KOUTEI_GROUP_STEP_ID ステップ
- TOUNYUU_SANSHUTSU_KBN 入出力
- FK HINMOKU_ID 品目
- UK (BOP_SHIYOU_KASHO_ID, KOUTEI_GROUP_STEP_ID, TOUNYUU_SANSHUTSU_KBN, HINMOKU_ID)
- KOUSEI_SUURYOU 構成数量（IN）
- SANSHUTSU_HIRITSU 産出比率（OUT）
- HYOUJUN_BUDOMARI 標準歩留

### M_BOP_SENI 遷移ルール

1つの使用箇所から複数の遷移先を持てる。リワークは戻り先ステップを指定する。

- PK BOP_SENI_ID 遷移ルールID
- FK SEIHIN_BOP_ID 製品BOP
- FK SENI_MOTO_BOP_SHIYOU_KASHO_ID 遷移元の使用箇所
- FK SENI_SAKI_BOP_SHIYOU_KASHO_ID 遷移先の使用箇所
- FK SENI_SAKI_KOUTEI_GROUP_STEP_ID 遷移先ステップ（任意）
- SENI_SHUBETSU_KBN 遷移種別
- UK (SENI_MOTO_BOP_SHIYOU_KASHO_ID, SENI_SAKI_BOP_SHIYOU_KASHO_ID, SENI_SHUBETSU_KBN)

### M_KENSA_KIKAKU 検査規格

品目×工程ごとに版で管理する。検査に使うのは承認済の版。

- PK KENSA_KIKAKU_ID 検査規格ID
- FK HOUJIN_ID 法人
- FK HINMOKU_ID 品目
- FK KOUTEI_ID 工程
- HAN 版
- UK (HINMOKU_ID, KOUTEI_ID, HAN)
- JOUTAI_KBN 状態
- NUKITORI_HOUSHIKI_KBN 抜取方式

### M_KENSA_KIKAKU_KOUMOKU 検査規格項目

- PK KENSA_KIKAKU_KOUMOKU_ID 検査項目ID
- FK KENSA_KIKAKU_ID 検査規格
- KOUMOKU_NO 項目番号
- UK (KENSA_KIKAKU_ID, KOUMOKU_NO)
- KENSA_KOUMOKU_MEI 項目名
- KAGEN 下限
- JOUGEN 上限
- HANTEI_HOUSHIKI_KBN 判定方式

### M_SAGYOU_HYOUJUN 作業標準

品目×工程ごとに版で管理する。工程実績入力の「作業標準」は、ロットの品目と今の工程の承認済の版を出す。

- PK SAGYOU_HYOUJUN_ID 作業標準ID
- FK HOUJIN_ID 法人
- FK HINMOKU_ID 品目
- FK KOUTEI_ID 工程
- HAN 版
- UK (HINMOKU_ID, KOUTEI_ID, HAN)
- JOUTAI_KBN 状態
- HYOUJUN_JIKAN_FUN 標準作業時間（分）
- CHUUI_JIKOU 注意事項
- BUNSHO_SANSHOU 作業標準書の参照

### M_SAGYOU_HYOUJUN_TEJUN 作業標準手順

作業標準の手順を番号順に持つ。

- PK SAGYOU_HYOUJUN_TEJUN_ID 作業標準手順ID
- FK SAGYOU_HYOUJUN_ID 作業標準
- TEJUN_NO 手順番号
- UK (SAGYOU_HYOUJUN_ID, TEJUN_NO)
- TEJUN_NAIYOU 手順の内容
- KANRI_POINT 管理のポイント

### M_SHIIRE_TANKA 仕入単価

受入の単価の初期値。取引先×品目×単位ごとに有効開始日で持ち、受入の日（拠点の暦日）に有効な行のうち有効開始日が最も新しいものを使う。単価は法人の機能通貨で、その単位1あたり。グループ法人・外注先（有償支給の戻り）も取引先として持つ。

- PK SHIIRE_TANKA_ID 仕入単価ID
- FK HOUJIN_ID 法人
- FK TORIHIKISAKI_ID 取引先
- FK HINMOKU_ID 品目
- TANI 単位
- TEKIYOU_KAISHI_BI 有効開始日
- UK (TORIHIKISAKI_ID, HINMOKU_ID, TANI, TEKIYOU_KAISHI_BI)
- TANKA 単価（単位あたり・機能通貨）

### M_CHINRITSU 賃率

加工費＝工数×賃率の賃率。拠点×作業区ごとに有効開始日で持つ。賃率は1時間あたりの金額（法人の機能通貨）。工数は工程実績作業者の分なので、加工費＝工数（分）÷60×賃率。

- PK CHINRITSU_ID 賃率ID
- FK HOUJIN_ID 法人
- FK KYOTEN_ID 拠点
- FK SAGYOUKU_ID 作業区
- TEKIYOU_KAISHI_BI 有効開始日
- UK (KYOTEN_ID, SAGYOUKU_ID, TEKIYOU_KAISHI_BI)
- CHINRITSU 賃率（1時間あたり・機能通貨）

### M_HANBAI_TANKA 販売単価

受注明細の単価の初期値。取引先（顧客・グループ法人）×品目×単位ごとに有効開始日で持ち、受注日（出荷拠点の暦日）に有効な行のうち有効開始日が最も新しいものを使う。単価は法人の機能通貨で、その単位1あたり。原価（仕入単価・賃率・受払表）とは混ぜない。

- PK HANBAI_TANKA_ID 販売単価ID
- FK HOUJIN_ID 法人
- FK TORIHIKISAKI_ID 取引先
- FK HINMOKU_ID 品目
- TANI 単位
- TEKIYOU_KAISHI_BI 有効開始日
- UK (TORIHIKISAKI_ID, HINMOKU_ID, TANI, TEKIYOU_KAISHI_BI)
- TANKA 単価（単位あたり・機能通貨）

### M_KANBAN かんばん設定

後補充（生産指示かんばん）の設定。拠点（作って置く拠点）×対象品目（作って置く品目。製品BOPの対象品目）ごとに、回すかんばんの枚数、在庫1枚あたりの数量（収容数。対象品目の基準単位）、1枚で現品票を発行する数量（発行数量。発行する品目の基準単位）を持つ。現品票1枚をかんばん1枚とみなし、仕掛・在庫の枚数はロットから毎回数えて表に持たない。製品BOPの版は持たず、発行の時点で対象品目の承認済の版を使う。廃止は論理削除。

- PK KANBAN_ID かんばんID
- FK HOUJIN_ID 法人
- FK KYOTEN_ID 拠点
- FK HINMOKU_ID 対象品目
- UK (KYOTEN_ID, HINMOKU_ID)
- MAISUU 枚数
- SHUUYOU_SUU 収容数（在庫1枚あたり・対象品目の基準単位）
- HAKKOU_SUURYOU 発行数量（1枚あたり・発行する品目の基準単位）
- FK HAKKOU_HINMOKU_ID 発行する品目（任意。最初のステップの品目が複数のとき）
- BIKOU 備考

### T_HENKOU_IRAI 変更依頼

版を持つマスタの変更は必ず変更依頼を通す。影響確認は、対象品目を使う仕掛・在庫のロットを逆展開して行う。

- PK HENKOU_IRAI_ID 変更依頼ID
- FK HOUJIN_ID 法人
- UK HENKOU_IRAI_NO 変更依頼番号
- TAISHOU_KBN 対象
- TAISHOU_ID 対象ID
- JOUTAI_KBN 状態
- SHOUNINSHA 承認者

## 実行の表（exec）

ロット（現品票）とロット変換（系譜）、工程実績（人・装置・時間・区間・不良）、装置の状態の履歴、工程遷移履歴、検査・不適合・保留・使用期限の変更、現品票の発行履歴、製造指示と製造指示充当。実績は追記のみで、訂正は取消取引。

### T_LOT ロット（現品票）

現品票番号は全社一意で再発行しても変えない。内部の結合は LOT_ID。ロットは常に1か所・1ステップに全量がある。仕掛開始の現品票は品目と製品BOP（版）を必ず持つ。SEIZOU_SHIJI_ID は製造指示（任意）で、発行で付け、工程の完了の産出・不良・分割・統合（すべて同じ指示のとき）で受け継ぐ。次の製品への引継ぎでは前の指示から外れ、引継ぎ先の指示を選べばそれに付け替える。そのときの前の指示を MAE_SEIZOU_SHIJI_ID に残し、引継ぎの取消で戻す。製造指示の仕掛・在庫の内訳はこの列から数え、着手分は製造指示充当から数える。GAIBU_SHIJI_NO は既存の仕組みの指示番号を写すだけで、検証や進捗集計には使わない（製造指示を使わない運用の照合用）。SEIZOU_BI（製造日）は拠点の暦日で、発行・品目が変わる産出・仕入先からの受入で決まり、分割・不良の切り出し・法人間の受入・品目が変わらない工程では元のロットを引き継ぐ（統合は最も古い日）。SHIYOU_KIGEN_BI（使用期限）は製造日＋品目の有効日数（NULL＝期限なし。統合は最も早い期限）。先入れ先出しは期限・製造日の順で、拠点の今日が期限を過ぎたロットは投入・着手・出荷できない。期限の変更は使用期限変更履歴に理由とともに残す。

- PK LOT_ID ロットID
- UK GENPINHYO_NO 現品票番号
- FK SHOYUU_HOUJIN_ID 所有法人
- LOT_NO ロットNo
- UK (SHOYUU_HOUJIN_ID, LOT_NO)
- FK HINMOKU_ID 品目
- GENZAI_SUURYOU 現在数量
- TANI 単位
- BUTSURI_JOUTAI_KBN 物理状態
- HINSHITSU_JOUTAI_KBN 品質状態
- HORYUU_FLG 保留フラグ
- FK SEIHIN_BOP_ID BOP版
- FK GENZAI_BOP_SHIYOU_KASHO_ID 現在の使用箇所
- FK GENZAI_KOUTEI_GROUP_STEP_ID 現在のステップ
- KOUTEI_JOUTAI_KBN 工程状態
- FK MODORISAKI_KOUTEI_GROUP_STEP_ID 戻り先ステップ
- FK FUKKISAKI_KOUTEI_GROUP_STEP_ID 復帰先ステップ
- FK SHOZAI_KYOTEN_ID 所在拠点
- FK SHOZAI_HOKAN_BASHO_ID 所在場所
- SHIIRESAKI_LOT_NO 仕入先ロットNo
- GAIBU_SHIJI_NO 外部指示番号（参照のみ）
- YOUTO_KBN 用途
- FK SEIZOU_SHIJI_ID 製造指示（任意）
- SEIZOU_BI 製造日
- SHIYOU_KIGEN_BI 使用期限（任意）
- FK MAE_SEIZOU_SHIJI_ID 引継ぎ前の製造指示（任意。引継ぎの取消で戻す）

状態の組み合わせ（DESIGN_NOTES 227）：ロットの状態は物理状態・工程状態・品質状態・保留・今の数量・現在の使用箇所とステップ・戻り先と復帰先の組み合わせで表す。下の「行として成り立つ条件」は T_LOT の CHECK 制約にし（`tools/gen_ddl.py` が `services/_lot_joutai.JOUKEN` から作る）、「物理状態の遷移」は services の書き込みの入口（`_lot_joutai.lot_touroku`・`lot_koushin`）で確かめる。保留・品質状態・用途は組み合わせを縛らない。数量0でも物理状態は変えない（棚卸で0になった在庫は在庫のまま。DESIGN_NOTES 56）。在庫のまま着手できる（物理状態＝在庫・工程状態＝着手中。DESIGN_NOTES 205）。出荷済・消費済でも工程の位置（使用箇所・ステップ・工程状態）は残す。

| 条件 | 行として成り立つ条件 | CHECK |
|---|---|---|
| OWARI_SUURYOU | 消費済・出荷済・廃棄のロットは数量0 | `BUTSURI_JOUTAI_KBN NOT IN ('CONSUMED', 'SHIPPED', 'SCRAPPED') OR GENZAI_SUURYOU = 0` |
| SHIKAKE_STEP | 仕掛中のロットは現在のステップを持つ | `BUTSURI_JOUTAI_KBN <> 'WIP' OR GENZAI_KOUTEI_GROUP_STEP_ID IS NOT NULL` |
| SHIYOU_KASHO_STEP | 現在の使用箇所とステップは両方あるか両方無い | `(GENZAI_BOP_SHIYOU_KASHO_ID IS NULL) = (GENZAI_KOUTEI_GROUP_STEP_ID IS NULL)` |
| KOUTEI_JOUTAI_STEP | 工程状態は現在のステップがあるときだけ持つ | `(GENZAI_KOUTEI_GROUP_STEP_ID IS NULL) = (KOUTEI_JOUTAI_KBN IS NULL)` |
| SHIYOU_KASHO_BOP | 現在の使用箇所があれば製品BOP（版）を持つ | `GENZAI_BOP_SHIYOU_KASHO_ID IS NULL OR SEIHIN_BOP_ID IS NOT NULL` |
| CHAKUSHU_BUTSURI | 着手中のロットは仕掛中か在庫 | `KOUTEI_JOUTAI_KBN IS DISTINCT FROM 'RUN' OR BUTSURI_JOUTAI_KBN IN ('WIP', 'STOCK')` |
| REWORK_RYOUHOU | 戻り先と復帰先は両方あるか両方無い | `(MODORISAKI_KOUTEI_GROUP_STEP_ID IS NULL) = (FUKKISAKI_KOUTEI_GROUP_STEP_ID IS NULL)` |
| REWORK_STEP | リワーク中（戻り先あり）のロットは現在のステップを持つ | `MODORISAKI_KOUTEI_GROUP_STEP_ID IS NULL OR GENZAI_KOUTEI_GROUP_STEP_ID IS NOT NULL` |

| 物理状態（前） | 動ける先（同じ状態のままはいつでもよい） | 備考 |
|---|---|---|
| （新しいロット） | 仕掛中・在庫 |  |
| 仕掛中（WIP） | 在庫・輸送中・消費済・出荷済・廃棄 |  |
| 在庫（STOCK） | 仕掛中・輸送中・消費済・出荷済・廃棄 |  |
| 輸送中（TRANSIT） | 仕掛中・在庫 |  |
| 消費済（CONSUMED） | 仕掛中・在庫 | 取消の処理だけ |
| 出荷済（SHIPPED） | 仕掛中・在庫 | 取消の処理だけ |
| 廃棄（SCRAPPED） | （動かない） |  |
| 予約（RESERVED） | （動かない） | 使っていない区分値（作れない） |

論理削除したロット（SAKUJO_FLG＝1）は有効に戻さない。

### T_LOT_HENKAN ロット変換

加工・組立・選別は工程実績が必須、分割・統合は任意。訂正は取消取引を追記して行う。

- PK LOT_HENKAN_ID ロット変換ID
- FK HOUJIN_ID 法人
- UK LOT_HENKAN_NO 変換番号
- HENKAN_SHUBETSU_KBN 種別
- JOUTAI_KBN 状態
- FK KOUTEI_JISSEKI_ID 工程実績（任意）
- FK TORIKESHI_TAISHOU_LOT_HENKAN_ID 取消対象の変換
- HASSEI_NICHIJI 発生日時
- 補 HENKAN_RIYUU_KBN 変換理由区分（分割・統合のときだけ）
- 補 TORIKESHI_RIYUU 取消理由（任意。分割・統合の取消の変換に入れる）

### T_LOT_HENKAN_NYUURYOKU ロット変換入力

投入数量だけ入力ロットの数量が減る。残りは元のロットに残る。

- PK LOT_HENKAN_NYUURYOKU_ID 入力ID
- FK LOT_HENKAN_ID ロット変換
- FK LOT_ID 入力ロット
- UK (LOT_HENKAN_ID, LOT_ID)
- FK HINMOKU_ID 品目
- TOUNYUU_SUURYOU 投入数量

### T_LOT_HENKAN_SHUTSURYOKU ロット変換出力

出力ロットは原則この変換で新しく作る。不良は品質状態＝不合格のロットとして出す。

- PK LOT_HENKAN_SHUTSURYOKU_ID 出力ID
- FK LOT_HENKAN_ID ロット変換
- FK LOT_ID 出力ロット
- UK (LOT_HENKAN_ID, LOT_ID)
- FK HINMOKU_ID 品目
- SANSHUTSU_SUURYOU 産出数量
- SHUTSURYOKU_KBN 区分
- RANK_CD ランク

### T_KOUTEI_JISSEKI 工程実績

人・装置・時間の事実。ロットと製品BOPの使用箇所・ステップを直接指す。着手時に、次ステップとして正しいか・実施拠点・装置型式と稼働状態・保留や不合格でないかを検証する。工程実績1件にロット変換0..N件。端末側取引IDでオフライン再送の重複を防ぐ。

- PK KOUTEI_JISSEKI_ID 工程実績ID
- FK HOUJIN_ID 法人
- UK KOUTEI_JISSEKI_NO 工程実績番号
- FK LOT_ID 対象ロット
- FK BOP_SHIYOU_KASHO_ID 使用箇所
- FK KOUTEI_GROUP_STEP_ID ステップ
- FK JISSHI_KYOTEN_ID 実施拠点
- FK SAGYOUKU_ID 作業区
- CHAKUSHU_NICHIJI 着手日時
- KANRYOU_NICHIJI 完了日時
- RYOUHIN_SUU 良品数
- FURYOU_SUU 不良数
- JOUTAI_KBN 状態
- NYUURYOKU_HOUSHIKI_KBN 入力方式
- UK TANMATSU_TORIHIKI_ID 端末側取引ID
- FK MAE_MODORISAKI_KOUTEI_GROUP_STEP_ID 終える前の戻り先ステップ（この完了で対象ロットのリワークを終えたときだけ。完了の取消で戻す）
- FK MAE_FUKKISAKI_KOUTEI_GROUP_STEP_ID 終える前の復帰先ステップ（この完了で対象ロットのリワークを終えたときだけ。完了の取消で戻す）

### T_KOUTEI_JISSEKI_SAGYOUSHA 工程実績作業者

原価のための工数の事実。

- PK KOUTEI_JISSEKI_SAGYOUSHA_ID ID
- FK KOUTEI_JISSEKI_ID 工程実績
- FK SAGYOUSHA_ID 作業者
- UK (KOUTEI_JISSEKI_ID, SAGYOUSHA_ID)
- KOUSUU_FUN 工数（分）
- 補 TSUIKA_NICHIJI 追加日時

### T_KOUTEI_JISSEKI_SOUCHI 工程実績装置

- PK KOUTEI_JISSEKI_SOUCHI_ID ID
- FK KOUTEI_JISSEKI_ID 工程実績
- FK SOUCHI_ID 装置
- UK (KOUTEI_JISSEKI_ID, SOUCHI_ID)
- KADOU_JIKAN_FUN 稼働時間（分）

### T_KOUTEI_JISSEKI_LOT 工程実績ロット

組立の投入部材など、対象ロット以外に扱ったロットを残す。投入部材は品目割当と照合する。

- PK KOUTEI_JISSEKI_LOT_ID ID
- FK KOUTEI_JISSEKI_ID 工程実績
- FK LOT_ID ロット
- YAKUWARI_KBN 区分
- UK (KOUTEI_JISSEKI_ID, LOT_ID, YAKUWARI_KBN)
- SUURYOU 数量
- MAE_BUTSURI_JOUTAI_KBN 完了前の物理状態（任意。対象と投入部材の行。完了で入れ、完了の取消で戻す。部材は消費済から戻すときだけ使う）

### T_KOUTEI_JISSEKI_FURYOU 工程実績不良

不良の理由別の数。理由は工程ごとの不良理由コード（コードマスタ）から選ぶ。理由別の数の合計は工程実績の不良数と一致する。この表は数量の受払を動かさず、不良品の切り出しはロット変換（分割）で行う。

- PK KOUTEI_JISSEKI_FURYOU_ID 工程実績不良ID
- FK KOUTEI_JISSEKI_ID 工程実績
- FURYOU_RIYUU_CD 不良理由コード
- UK (KOUTEI_JISSEKI_ID, FURYOU_RIYUU_CD)
- FURYOU_SUU 不良数

### T_KOUTEI_JISSEKI_KUKAN 工程実績区間

着手（または再開）から中断（または完了）までの作業の区間を1行ずつ持つ。中断で終わった区間だけが中断理由を持ち、作業中の区間は終了日時が空。工数・稼働時間は区間の合計から求める。

- PK KOUTEI_JISSEKI_KUKAN_ID 工程実績区間ID
- FK KOUTEI_JISSEKI_ID 工程実績
- KAISHI_NICHIJI 開始日時
- SHUURYOU_NICHIJI 終了日時
- CHUUDAN_RIYUU_CD 中断理由コード

### T_SOUCHI_JOUTAI_RIREKI 装置状態履歴

装置の稼働状態（稼働・停止・保全中・廃止）の移り変わり。追記型で、状態を変えると今の行（終了日時が空）を閉じて新しい行を足す。終了日時が空の行は装置ごとに1つで、その状態が装置の今の稼働状態と一致する。停止・保全中にしたときは停止理由が必須（最初の行・移行で作った行を除く）。工程実績の中断（理由＝装置異常）で止めたとき・その工程実績の再開で稼働に戻したときは、その工程実績を持つ。停止の時間・回数・理由別の集計はこの表から数える。

- PK SOUCHI_JOUTAI_RIREKI_ID 装置状態履歴ID
- FK HOUJIN_ID 法人
- FK SOUCHI_ID 装置
- KADOU_JOUTAI_KBN 稼働状態
- KAISHI_NICHIJI 開始日時
- SHUURYOU_NICHIJI 終了日時（任意）
- TEISHI_RIYUU_KBN 停止理由（任意）
- FK KOUTEI_JISSEKI_ID 工程実績（任意）
- BIKOU 備考

### T_LOT_KOUTEI_RIREKI 工程遷移履歴

追記のみ。ロットの現在ステップはこの履歴の最新と一致する。

- PK LOT_KOUTEI_RIREKI_ID 履歴ID
- FK HOUJIN_ID 法人
- FK LOT_ID ロット
- FK BOP_SHIYOU_KASHO_ID 使用箇所
- FK KOUTEI_GROUP_STEP_ID ステップ
- JISHOU_KBN 事象
- FK KOUTEI_JISSEKI_ID 工程実績（任意）
- FK KYOTEN_ID 拠点
- HASSEI_NICHIJI 発生日時

### T_KENSA_KEKKA 検査結果

判定でロットの品質状態を更新する。

- PK KENSA_KEKKA_ID 検査結果ID
- FK HOUJIN_ID 法人
- UK KENSA_KEKKA_NO 検査番号
- FK LOT_ID ロット
- FK KENSA_KIKAKU_ID 検査規格（版）
- FK KOUTEI_GROUP_STEP_ID ステップ
- HANTEI_KBN 判定
- NUKITORI_SUU 抜取数
- KENSASHA 検査者

### T_KENSA_KEKKA_MEISAI 検査結果明細

- PK KENSA_KEKKA_MEISAI_ID 明細ID
- FK KENSA_KEKKA_ID 検査結果
- FK KENSA_KIKAKU_KOUMOKU_ID 検査項目
- UK (KENSA_KEKKA_ID, KENSA_KIKAKU_KOUMOKU_ID)
- SOKUTEICHI 測定値
- HANTEI_KBN 判定

### T_FUTEKIGOU 不適合

処置には承認が要る。リワークはロットに戻り先・復帰先ステップを設定する。

- PK FUTEKIGOU_ID 不適合ID
- FK HOUJIN_ID 法人
- UK FUTEKIGOU_NO 不適合番号
- FK LOT_ID ロット
- FK KENSA_KEKKA_ID 検査結果（任意）
- FUTEKIGOU_SUURYOU 不適合数量
- SHOCHI_KBN 処置
- SHOUNINSHA 承認者
- JOUTAI_KBN 状態

### T_LOT_HORYUU 保留

解除されていない保留が1件以上あれば T_LOT.HORYUU_FLG＝真。

- PK LOT_HORYUU_ID 保留ID
- FK HOUJIN_ID 法人
- FK LOT_ID ロット
- HORYUU_RIYUU_KBN 保留理由
- FK FUTEKIGOU_ID 不適合（任意）
- HORYUU_NICHIJI 保留日時
- KAIJO_NICHIJI 解除日時
- KAIJOSHA 解除者
- 補 BIKOU 備考

### T_LOT_KIGEN_RIREKI 使用期限変更履歴

ロットの使用期限を後から変えた記録（延長・短縮・期限なしへの変更）。理由は必須。発行・産出・受入で決まる最初の期限はここに残さない。変更は品質管理の権限で行う。

- PK LOT_KIGEN_RIREKI_ID 使用期限変更履歴ID
- FK HOUJIN_ID 法人
- FK LOT_ID ロット
- MAE_KIGEN_BI 変更前の使用期限（任意）
- ATO_KIGEN_BI 変更後の使用期限（任意）
- HENKOU_RIYUU 変更理由
- HENKOU_NICHIJI 変更日時

### T_GENPINHYO_HAKKOU_RIREKI 現品票発行履歴

仕掛は現品票の発行（仕掛開始）で始まる。再発行でも番号は変えない（同じ番号の行が複数できる）。

- PK GENPINHYO_HAKKOU_RIREKI_ID 発行履歴ID
- FK HOUJIN_ID 法人
- FK LOT_ID ロット
- GENPINHYO_NO 現品票番号
- HAKKOU_KBN 発行区分
- FK SAIBAN_HANI_ID 採番範囲
- FK KYOTEN_ID 発行拠点
- HAKKOU_NICHIJI 発行日時

### T_SEIZOU_SHIJI 製造指示

何を（製品BOPの版と発行する品目）・どこで（製造拠点）・いつまでに（納期）・いくつ（指示数量）作るか。現品票の発行で指示を選ぶとロットに紐づき、発行の合計は指示数量を超えられない。数量は発行する品目の基準単位で、完成品の数への換算はしない。着手分（発行と引継ぎで充てた数量）は製造指示充当から、仕掛・在庫の内訳はロットから毎回数え、表には持たない。完了は「指示数量まで着手し、工程の残る仕掛が無い」ときに自動で付き、外れれば未完了に戻る。打切り・取消は手で行う。生産計画・所要量計算・負荷計算・日程の自動計画は持たない。

- PK SEIZOU_SHIJI_ID 製造指示ID
- UK SEIZOU_SHIJI_NO 製造指示番号
- FK HOUJIN_ID 法人
- FK KYOTEN_ID 製造拠点
- FK SEIHIN_BOP_ID 製品BOP（版）
- FK HINMOKU_ID 品目（発行する品目）
- SHIJI_SUURYOU 指示数量
- TANI 単位（品目の基準単位）
- NOUKI_BI 納期
- YUUSENDO_KBN 優先度
- JOUTAI_KBN 状態
- FK JUCHU_MEISAI_ID 受注明細（任意。受注から作ったとき）
- GAIBU_SHIJI_NO 外部指示番号（任意。参照のみ）
- KANRYOU_RIYUU 打切り・取消の理由（任意）
- BIKOU 備考

### T_SEIZOU_SHIJI_JUUTOU 製造指示充当

製造指示にロットを充てた記録（着手分）。現品票の発行で指示を選んだとき（区分＝発行）と、次の製品への引継ぎで引継ぎ先の指示を選んだとき（区分＝引継ぎ）に1行足す。数量は充てた時点のロットの数量で、後の分割・不良・統合・引継ぎでロットの指示が変わっても変えない（着手分は減らない）。引継ぎの取消・選び直しでは、その引継ぎの行を論理削除する。

- PK SEIZOU_SHIJI_JUUTOU_ID 製造指示充当ID
- FK HOUJIN_ID 法人
- FK SEIZOU_SHIJI_ID 製造指示
- FK LOT_ID ロット
- JUUTOU_KBN 区分
- SUURYOU 数量
- TANI 単位
- JUUTOU_NICHIJI 充当日時

## 在庫・系譜の表（stock）

ロットの数量の増減（受払）と、移動・出荷・受入・法人間ロット対応・棚卸、受注（見出し・明細・引当）、月次締め、系譜と在庫残高のビュー。受払表は受払・工程遷移履歴・移動伝票から計算し、表には持たない（締めた月だけを月次締めに保存する）。受注の引当は受払を作らない。

### T_LOT_UKEHARAI ロット受払

追記のみ。移動は受払を作らない。ロットの現在数量は受払の累計と一致する。受払表・原価はこの表と工程遷移履歴・移動伝票から計算する。

- PK LOT_UKEHARAI_ID 受払ID
- FK SHOYUU_HOUJIN_ID 所有法人
- FK LOT_ID ロット
- FK HINMOKU_ID 品目
- FK KYOTEN_ID 拠点
- UKEHARAI_KBN 受払区分
- ZOUGEN_SUURYOU 数量（±）
- HASSEIMOTO_SHUBETSU_KBN 発生元種別
- HASSEIMOTO_ID 発生元ID
- UK (HASSEIMOTO_SHUBETSU_KBN, HASSEIMOTO_ID, LOT_ID)
- HASSEI_NICHIJI 発生日時

### T_IDOU_DENPYOU 移動伝票

同一法人内だけ。無償支給の外注も外注先拠点への移動伝票で表し、所有は自法人のまま。出発で物理状態＝輸送中・所在＝移動先拠点とし、到着で在庫に戻す。ロットは全量で動く（一部なら先に分割）。出発の取消は伝票を取消にしてロットを出発前の拠点・場所・状態に戻し、到着の取消は伝票を輸送中に戻す。

- PK IDOU_DENPYOU_ID 移動伝票ID
- FK HOUJIN_ID 法人
- UK IDOU_DENPYOU_NO 移動伝票番号
- FK LOT_ID ロット
- FK IDOU_MOTO_KYOTEN_ID 移動元拠点
- FK IDOU_SAKI_KYOTEN_ID 移動先拠点
- FK IDOU_SAKI_HOKAN_BASHO_ID 移動先場所
- BIN_NO 便番号
- SHUPPATSU_NICHIJI 出発日時
- TOUCHAKU_NICHIJI 到着日時
- JOUTAI_KBN 状態
- MAE_BUTSURI_JOUTAI_KBN 出発前の物理状態（任意。出発で入れ、出発の取消で戻す）
- FK MAE_HOKAN_BASHO_ID 出発前の場所（任意。出発で入れ、出発の取消で戻す）
- TORIKESHI_RIYUU 取消理由（任意。出発・到着の取消の理由。最後の取消のもの）

### T_JUCHU 受注

受注の見出し。受注先は顧客かグループ法人（外注先への有償支給は受注なしで出荷する）。登録と在庫の引当は別の操作。出荷拠点の良品在庫からロットを引き当て、出荷準備で倉庫の出荷（準備）を作る。金額は法人の機能通貨で、消費税は扱わない。

- PK JUCHU_ID 受注ID
- FK HOUJIN_ID 法人
- UK JUCHU_NO 受注番号
- JUCHUSAKI_KBN 受注先区分
- FK TORIHIKISAKI_ID 受注先の取引先
- FK AITE_HOUJIN_ID 相手法人（任意。グループ法人のとき）
- FK KYOTEN_ID 出荷拠点
- JUCHU_BI 受注日
- KOKYAKU_CHUUMON_NO 顧客注文番号（任意。参照のみ）
- BIKOU 備考
- JOUTAI_KBN 状態

### T_JUCHU_MEISAI 受注明細

受注の行。数量は品目の基準単位だけ。引当数・出荷準備中の数・出荷済数は受注引当から数え、受注数−出荷済数＝残数が0で完了。数量は（出荷済＋出荷準備中）を下回れない。

- PK JUCHU_MEISAI_ID 受注明細ID
- FK JUCHU_ID 受注
- GYOU_NO 行番号
- UK (JUCHU_ID, GYOU_NO)
- FK HINMOKU_ID 品目
- JUCHU_SUURYOU 受注数
- TANI 単位（品目の基準単位）
- NOUKI_BI 納期
- HANBAI_TANKA 販売単価（任意。単位あたり・機能通貨）
- JOUTAI_KBN 状態
- KANRYOU_RIYUU 完了理由（任意。打ち切り・取消のとき）

### T_JUCHU_HIKIATE 受注引当

受注明細×ロット×引当数。ロットの一部だけを引き当てられ、残りは別の受注に引き当てられる。出荷準備で出荷明細を指し（出荷明細と受注明細の対応）、出荷確定で出荷済になる。解除・自動解除の行は記録として残す。受払は作らない。

- PK JUCHU_HIKIATE_ID 受注引当ID
- FK JUCHU_MEISAI_ID 受注明細
- FK LOT_ID ロット
- HIKIATE_SUURYOU 引当数
- JOUTAI_KBN 状態
- FK SHUKKA_MEISAI_ID 出荷明細（任意。出荷準備・出荷済のとき）
- KAIJO_NICHIJI 解除日時（任意）
- KAIJO_RIYUU 解除理由（任意）

### T_SHUKKA 出荷

顧客は外部コードで参照する。外注先への出荷は有償支給だけ。相手側の伝票番号は文字列で持ち、照合はしない（受注から作った出荷は受注番号を入れる）。出荷済の取消は出荷を取消にし、打ち消しの受払（発生元＝出荷の取消）を追記する。倉庫で確定した出荷は、同じ明細の準備中の出荷を作り直す。

- PK SHUKKA_ID 出荷ID
- FK HOUJIN_ID 法人
- UK SHUKKA_NO 出荷番号
- SHUKKASAKI_KBN 出荷先区分
- FK KYOTEN_ID 出荷拠点
- FK TORIHIKISAKI_ID 出荷先の取引先
- FK AITE_HOUJIN_ID 相手法人（グループ法人のとき）
- GAIBU_DENPYOU_NO 相手伝票番号（参照のみ）
- SHUKKA_NICHIJI 出荷日時
- JOUTAI_KBN 状態
- TORIKESHI_RIYUU 取消理由（任意。出荷済を取り消したとき）
- FK MOTO_SHUKKA_ID 確定を取り消した元の出荷（任意。倉庫の出荷確定を取り消して準備に戻した出荷）

### T_SHUKKA_MEISAI 出荷明細

出荷確定でロット受払（出荷）を同時に追記する。受注から作った明細は受注引当から指される（受注明細との対応は受注引当で持つ）。

- PK SHUKKA_MEISAI_ID 出荷明細ID
- FK SHUKKA_ID 出荷
- FK LOT_ID ロット
- UK (SHUKKA_ID, LOT_ID)
- SUURYOU 数量
- MAE_BUTSURI_JOUTAI_KBN 出荷前の物理状態（任意。出荷で入れ、出荷の取消で戻す）
- MAE_KOUTEI_JOUTAI_KBN 出荷前の工程状態（任意。出荷で入れ、出荷の取消で戻す）

### T_UKEIRE 受入

受入で新しいロットを作る。受入予定は持たず、受入の事実を購買へ渡す。無償支給の外注の戻りは受入でなく移動伝票で表す。取消は状態を取消にし、打ち消しの受払（発生元＝受入の取消）を追記して受入のロットを数量0・論理削除にする。

- PK UKEIRE_ID 受入ID
- FK HOUJIN_ID 受入法人
- UK UKEIRE_NO 受入番号
- UKEIREMOTO_KBN 受入元区分
- FK TORIHIKISAKI_ID 受入元の取引先
- FK AITE_HOUJIN_ID 相手法人（グループ法人のとき）
- GAIBU_DENPYOU_NO 相手伝票番号（参照のみ）
- FK LOT_ID 受入ロット
- FK KYOTEN_ID 受入拠点
- SUURYOU 数量
- SHIIRESAKI_LOT_NO 仕入先ロットNo
- JOUTAI_KBN 状態
- TORIKESHI_RIYUU 取消理由（任意。受入を取り消したとき）
- 補 UKEIRE_NICHIJI 受入日時
- 補 UKEIRE_TANKA 受入単価（任意。受入の単位あたり・機能通貨）

### T_LOT_TAIOU 法人間ロット対応

出荷明細と受入の両側を指す。2法人にまたがるため単一の HOUJIN_ID を持たず、行レベル分離は両ロットの所有法人の列で判定する。論理削除は受入を取り消したときだけ（出荷側は未受入に戻る）。

- PK LOT_TAIOU_ID ロット対応ID
- FK SHUKKA_LOT_ID 出荷側ロット
- FK UKEIRE_LOT_ID 受入側ロット
- UK (SHUKKA_LOT_ID, UKEIRE_LOT_ID)
- SUURYOU 数量
- TAIOU_SHUBETSU_KBN 対応区分
- FK SHUKKA_MEISAI_ID 出荷明細
- FK UKEIRE_ID 受入

### T_TANAOROSHI 棚卸

- PK TANAOROSHI_ID 棚卸ID
- FK HOUJIN_ID 法人
- UK TANAOROSHI_NO 棚卸番号
- FK KYOTEN_ID 拠点
- KIJUN_NICHIJI 基準日時
- JOUTAI_KBN 状態

### T_TANAOROSHI_MEISAI 棚卸明細

差異は確定時にロット受払（棚卸調整）として追記し、ロットの今の数量に加える（実棚の値で上書きしない）。帳簿数量は開始時のロットの数量を写し、実棚を入れるたびにその時点の数量に取り直す（差異＝実棚−帳簿。DESIGN_NOTES 217）。

- PK TANAOROSHI_MEISAI_ID 棚卸明細ID
- FK TANAOROSHI_ID 棚卸
- FK LOT_ID ロット
- UK (TANAOROSHI_ID, LOT_ID)
- CHOUBO_SUURYOU 帳簿数量
- JITSUDANA_SUURYOU 実数
- SAI_SUURYOU 差異

### T_GETSUJI_SHIME 月次締め

法人×月の締めの見出し。月は拠点のタイムゾーンでの暦月。古い月から順に締め、締めた月は変えない（締め戻しは無い）。締め日時より後に登録された受払・履歴は、属する日時が締めた月でも次の締めていない月に入れる。

- PK GETSUJI_SHIME_ID 月次締めID
- FK HOUJIN_ID 法人
- SHIME_NENGETSU 締めの年月（YYYY-MM）
- UK (HOUJIN_ID, SHIME_NENGETSU)
- TSUUKA_CD 通貨（締めたときの機能通貨）
- SHIME_NICHIJI 締め日時
- SHIMESHA 締めた利用者

### T_GETSUJI_SHIME_MEISAI 月次締め明細

締めた月の残高と受払を「区分×数量×金額」の行で持つ。行のキーは拠点・品目・単位・工程（工程グループコード＋工程コード。工程なしは空文字）と区分（受払表の列のコード。期首・期末も行で持つ）。区分は列を固定しないので、区分を足しても表は変えない。平均単価はキーごとの月の総平均で、同じキーの行に同じ値を持つ。

- PK GETSUJI_SHIME_MEISAI_ID 月次締め明細ID
- FK GETSUJI_SHIME_ID 月次締め
- FK KYOTEN_ID 拠点
- FK HINMOKU_ID 品目
- TANI 単位
- KOUTEI_GROUP_CD 工程グループコード（工程なしは空文字）
- KOUTEI_CD 工程コード（工程なしは空文字）
- RETSU_CD 区分（受払表の列のコード）
- UK (GETSUJI_SHIME_ID, KYOTEN_ID, HINMOKU_ID, TANI, KOUTEI_GROUP_CD, KOUTEI_CD, RETSU_CD)
- SUURYOU 数量（±）
- KINGAKU 金額（±・機能通貨）
- HEIKIN_TANKA 平均単価（キーの月の総平均。決まらないときは空）

### T_GETSUJI_SHIME_LOT 月次締めロット

締めた月の終わり（起点の日時＝翌月1日 0:00 を UTC+14 で見た時刻。どの拠点の暦でも翌月が始まる前）のロットごとの状態。受払表・原価は、最後の締めより後の期間をこの状態と締めの明細を起点にし、それより後の受払・工程遷移履歴・移動だけを読んで計算する。行のキー（拠点・品目・単位・工程）はロットがその時点で数量を持つ受払表の行で、輸送中のロットは移動先の拠点と輸送中の数量・移動伝票・移動元の行を持つ。数量0で輸送中でないロットは持たない。締めの後に、起点より前の日時の取引が登録されたロットは、この状態を使わず全期間から再現する。

- PK GETSUJI_SHIME_LOT_ID 月次締めロットID
- FK GETSUJI_SHIME_ID 月次締め
- FK HOUJIN_ID 法人（ロットの所有法人）
- FK LOT_ID ロット
- UK (GETSUJI_SHIME_ID, LOT_ID)
- FK KYOTEN_ID 拠点（任意。起点の所在拠点。輸送中は移動先）
- FK HINMOKU_ID 品目
- TANI 単位
- KOUTEI_GROUP_CD 工程グループコード（受払表の行。工程なしは空文字）
- KOUTEI_CD 工程コード（受払表の行。工程なしは空文字）
- FK KOUTEI_GROUP_STEP_ID ステップ（任意。最後にいたステップ）
- KOUTEI_SHUURYOU_FLG 工程を離れた（そのステップを終えて在庫になった）
- UKEHARAI_ARI_FLG 受払あり（受払が1件でもある）
- SUURYOU 数量（受払の累計）
- YUSOU_SUURYOU 輸送中の数量（任意。輸送中でなければ空）
- FK IDOU_DENPYOU_ID 移動伝票（任意。輸送中の伝票）
- FK IDOU_MOTO_KYOTEN_ID 移動元拠点（任意）
- IDOU_MOTO_KOUTEI_GROUP_CD 移動元の工程グループコード（任意。輸送中の金額を評価する行）
- IDOU_MOTO_KOUTEI_CD 移動元の工程コード（任意）
- YUSOU_NENGETSU 移動出の取引の月（任意。輸送中の金額はこの月の移動元の行の平均単価）
- ZENKIKAN_FLG 全期間から再現（1＝状態からは始められないので全期間の受払から再現する）

### V_LOT_KEIFU ロット系譜の辺（ビュー）

確定済のロット変換の入力→出力と、T_LOT_TAIOU の和集合。取消済の変換は含めない。

- OYA_LOT_ID 親ロット
- KO_LOT_ID 子ロット
- HEN_KBN 辺の区分
- SUURYOU 数量
- HASSEIMOTO_ID 発生元ID
- HASSEI_NICHIJI 発生日時

### V_ZAIKO_ZANDAKA 在庫残高（ビュー）

所有法人×所在拠点×品目×状態でロット現在数量を集計する。

- SHOYUU_HOUJIN_ID 所有法人
- SHOZAI_KYOTEN_ID 所在拠点
- HINMOKU_ID 品目
- BUTSURI_JOUTAI_KBN 物理状態
- HINSHITSU_JOUTAI_KBN 品質状態
- HORYUU_FLG 保留フラグ
- SUURYOU 数量
- LOT_SUU ロット数

## 共通の表（common）

利用者・ロール・権限、採番範囲、拠点カレンダー、コードマスタ、連携の送受信、監査ログ、アラートルール。

### M_USER 利用者

所属法人を HOUJIN_ID として扱う。

- PK USER_ID 利用者ID
- UK LOGIN_ID ログインID
- HYOUJI_MEI 表示名
- FK HOUJIN_ID 所属法人
- HYOUJI_GENGO_CD 表示言語
- JOUTAI_KBN 状態

### M_USER_ROLE 利用者ロール

一覧に追加したエンティティ。ロールを法人・拠点の範囲で与える。

- PK USER_ROLE_ID ID
- FK USER_ID 利用者
- FK ROLE_ID ロール
- FK HOUJIN_ID 適用法人
- FK KYOTEN_ID 適用拠点（任意）
- UK (USER_ID, ROLE_ID, HOUJIN_ID, KYOTEN_ID)

### M_ROLE ロール

グループ共通マスタ。

- PK ROLE_ID ロールID
- UK ROLE_CD ロールコード
- ROLE_MEI ロール名

### M_ROLE_KENGEN ロール権限

グループ共通マスタ。

- PK ROLE_KENGEN_ID ID
- FK ROLE_ID ロール
- KINOU_CD 機能コード
- UK (ROLE_ID, KINOU_CD)
- KENGEN_KBN 権限

### M_SAIBAN_HANI 採番範囲

拠点ごとに現品票番号の範囲を前もって割り当て、その範囲から発行する。範囲は全社で重ならない（排他制約）。

- PK SAIBAN_HANI_ID 採番範囲ID
- FK HOUJIN_ID 法人
- FK KYOTEN_ID 拠点
- SETTOUBU 接頭部
- KAISHI_NO 範囲開始
- SHUURYOU_NO 範囲終了
- TSUGI_NO 次番号
- JOUTAI_KBN 状態

### M_KYOTEN_CALENDAR 拠点カレンダー

滞留の判定で稼働日を数えるのに使う。

- PK KYOTEN_CALENDAR_ID ID
- FK HOUJIN_ID 法人
- FK KYOTEN_ID 拠点
- HIZUKE 日付
- UK (KYOTEN_ID, HIZUKE)
- KADOUBI_FLG 稼働日

### M_CODE コードマスタ

グループ共通マスタ。区分値の表示名を持つ。

- PK CODE_ID ID
- CODE_SHUBETSU コード種別
- CODE コード
- UK (CODE_SHUBETSU, CODE)
- HYOUJI_MEI_JA 表示名（日本語）
- HYOUJI_MEI_EN 表示名（英語）
- 補 HYOUJI_JUN 表示順

### T_RENKEI_SOUSHIN 連携送信

業務の更新と同じトランザクションで書き、別の処理が送る（設計の意図）。いまの実装は、管理画面で人が「送るデータを作る」を押したときに取引から作って積み、送信は状態を変えるだけの模擬（ARCHITECTURE §10）。

- PK RENKEI_SOUSHIN_ID 送信ID
- FK HOUJIN_ID 法人
- UK MESSAGE_ID メッセージID
- ATESAKI_SHUBETSU 宛先・種別
- NAIYOU 内容
- JOUTAI_KBN 状態
- SAISOU_KAISUU 再送回数

### T_RENKEI_JUSHIN 連携受信

同じ MESSAGE_ID は2回処理しない（二重計上防止）。

- PK RENKEI_JUSHIN_ID 受信ID
- FK HOUJIN_ID 法人
- UK MESSAGE_ID メッセージID
- SOUSHINMOTO_KBN 送信元
- NAIYOU 内容
- JOUTAI_KBN 状態

### T_KANSA_LOG 監査ログ

追記のみ。更新系の操作をすべて残す。

- PK KANSA_LOG_ID 監査ログID
- FK HOUJIN_ID 法人
- HASSEI_NICHIJI 発生日時
- FK USER_ID 利用者
- SOUSA 操作
- TAISHOU_TABLE 対象表
- TAISHOU_ID 対象ID
- HENKOU_NAIYOU 変更内容

### M_ALERT_RULE アラートルール

- PK ALERT_RULE_ID ID
- FK HOUJIN_ID 法人
- UK ALERT_RULE_CD ルールコード
- TAISHOU_KBN 対象
- JOUKEN 条件
- TSUUCHISAKI 通知先
- YUUKOU_FLG 有効
