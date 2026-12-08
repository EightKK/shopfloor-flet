"""区分値・コード値の一覧（正本はこのファイル1か所）。

- DB には短い英大文字コードを保存し、表示名は M_CODE（HYOUJI_MEI_JA / HYOUJI_MEI_EN）に持つ。
- tools/gen_ddl.py がこのファイルから CHECK 制約と M_CODE の投入 SQL を作る。
- 画面は `label(shubetsu, code)` か `CODES[shubetsu]` で表示名を得る（DB を引かずに済む）。

CODES の形: {コード種別: [(コード, 表示名_日本語, 表示名_英語), ...]}（並び順＝表示順）
COLUMN_CODES の形: {(テーブル物理名, 列物理名): コード種別}
コード種別の名前は、値の集合が表ごとに違わない列は列名そのもの、
表ごとに違う列（JOUTAI_KBN など）は「テーブル物理名.列物理名」とする。
"""

CODES: dict[str, list[tuple[str, str, str]]] = {
    # ---- マスタ ----
    "KYOTEN_KBN": [("OWN", "自社工場", "Own plant"), ("GROUP", "グループ工場", "Group plant"),
                   ("SUBCON", "外注先", "Subcontractor"), ("WAREHOUSE", "倉庫", "Warehouse")],
    "HOKAN_BASHO_KBN": [("SHELF", "棚", "Shelf"), ("WIP", "仕掛置場", "WIP area"), ("SHIP", "出荷場", "Shipping area"),
                        ("RECV", "受入場", "Receiving area"), ("HOLD", "保留置場", "Hold area")],
    "TORIHIKISAKI_KBN": [("SUPPLIER", "仕入先", "Supplier"), ("SUBCON", "外注先", "Subcontractor"),
                         ("GROUP", "グループ会社", "Group company"), ("CUSTOMER", "顧客", "Customer")],
    "KADOU_JOUTAI_KBN": [("RUN", "稼働", "Running"), ("STOP", "停止", "Stopped"),
                         ("MAINT", "保全中", "Under maintenance"), ("RETIRED", "廃止", "Retired")],
    # 装置を止めた・保全にした理由（T_SOUCHI_JOUTAI_RIREKI.TEISHI_RIYUU_KBN。DESIGN_NOTES 178〜）。工程実績の中断理由との
    # 対応は TEISHI_TO_CHUUDAN
    "TEISHI_RIYUU_KBN": [("KOSHOU", "故障", "Breakdown"), ("DANDORI", "段取り・調整", "Setup / adjustment"),
                         ("ZAIRYOU_MACHI", "材料待ち", "Waiting for material"), ("HINSHITSU", "品質の確認", "Quality check"),
                         ("TEIKI_HOZEN", "定期保全", "Planned maintenance"), ("SONOTA", "その他", "Other")],
    "HINMOKU_KBN": [("RAW", "原材料", "Raw material"), ("MID", "中間品", "Intermediate"), ("FG", "製品", "Finished good")],
    "LOT_KANRI_KBN": [("REQ", "要", "Required"), ("NONE", "不要", "Not required")],
    "KOUTEI_KBN": [("PROC", "加工", "Processing"), ("ASSY", "組立", "Assembly"), ("SORT", "選別", "Sorting"),
                   ("INSP", "検査", "Inspection"), ("PACK", "梱包", "Packing"), ("MOVE", "移動", "Move")],
    "HAN_JOUTAI_KBN": [("DRAFT", "作成中", "Draft"), ("APPROVED", "承認済", "Approved"), ("OBSOLETE", "廃止", "Obsolete")],
    "STEP_SHUBETSU_KBN": [("INHOUSE", "自社", "In-house"), ("SUBCON", "外注", "Subcontract"),
                          ("INTERCO", "法人間移動", "Intercompany move")],
    "SHIKYUU_KEITAI_KBN": [("FREE", "無償", "Free supply"), ("PAID", "有償", "Paid supply")],
    "M_KOUTEI_GROUP_SENI.SENI_SHUBETSU_KBN": [("NORMAL", "通常", "Normal"), ("BRANCH", "分岐", "Branch")],
    "M_BOP_SENI.SENI_SHUBETSU_KBN": [("NORMAL", "通常", "Normal"), ("REWORK", "リワーク", "Rework"),
                                      ("SPECIAL", "特別工程", "Special process")],
    "TOUNYUU_SANSHUTSU_KBN": [("IN", "IN", "In"), ("OUT", "OUT", "Out")],
    "HANTEI_HOUSHIKI_KBN": [("VAR", "計量", "Variable"), ("ATTR", "計数", "Attribute"), ("VISUAL", "目視", "Visual")],
    "T_HENKOU_IRAI.TAISHOU_KBN": [("ITEM", "品目", "Item"), ("BOP", "製品BOP", "Product BOP"),
                                  ("PGROUP", "工程グループ", "Process group"), ("ISPEC", "検査規格", "Inspection spec")],
    "T_HENKOU_IRAI.JOUTAI_KBN": [("DRAFT", "起票", "Draft"), ("REVIEW", "審査中", "In review"), ("APPROVED", "承認", "Approved"),
                                 ("REJECTED", "却下", "Rejected"), ("APPLIED", "反映済", "Applied")],
    # ---- 実行 ----
    "BUTSURI_JOUTAI_KBN": [("RESERVED", "予約", "Reserved"), ("WIP", "仕掛中", "WIP"), ("STOCK", "在庫", "In stock"),
                           ("TRANSIT", "輸送中", "In transit"), ("CONSUMED", "消費済", "Consumed"),
                           ("SHIPPED", "出荷済", "Shipped"), ("SCRAPPED", "廃棄", "Scrapped")],
    "HINSHITSU_JOUTAI_KBN": [("PENDING", "未判定", "Pending"), ("PASS", "合格", "Passed"), ("FAIL", "不合格", "Failed"),
                             ("COND", "条件付き", "Conditional")],
    "KOUTEI_JOUTAI_KBN": [("WAIT", "待ち", "Waiting"), ("RUN", "着手中", "Running"), ("DONE", "完了", "Done")],
    "YOUTO_KBN": [("NORMAL", "通常", "Normal"), ("SAMPLE", "サンプル", "Sample"), ("EVAL", "評価", "Evaluation")],
    "HENKAN_SHUBETSU_KBN": [("PROC", "加工", "Processing"), ("ASSY", "組立", "Assembly"), ("SORT", "選別", "Sorting"),
                            ("SPLIT", "分割", "Split"), ("MERGE", "統合", "Merge")],
    "T_LOT_HENKAN.JOUTAI_KBN": [("OPEN", "進行中", "Open"), ("CONFIRMED", "確定", "Confirmed"), ("CANCELLED", "取消", "Cancelled")],
    # 分割・統合の理由（補った列 T_LOT_HENKAN.HENKAN_RIYUU_KBN。加工・組立・選別では NULL）
    "HENKAN_RIYUU_KBN": [("REWORK", "一部リワーク", "Partial rework"), ("SAMPLE", "サンプル抜き取り", "Sampling"),
                         ("SHIP_UNIT", "出荷単位調整", "Shipping unit adjustment"), ("OTHER", "その他", "Other")],
    "SHUTSURYOKU_KBN": [("GOOD", "良品", "Good"), ("RANK", "ランク", "Rank"), ("NG", "不良", "Defective")],
    "T_KOUTEI_JISSEKI.JOUTAI_KBN": [("STARTED", "着手", "Started"), ("DONE", "完了", "Done"), ("PAUSED", "中断", "Paused"),
                                    ("CANCELLED", "取消", "Cancelled")],
    "NYUURYOKU_HOUSHIKI_KBN": [("SCAN", "スキャン", "Scan"), ("MANUAL", "手入力", "Manual"),
                               ("OFFLINE", "オフライン同期", "Offline sync")],
    "YAKUWARI_KBN": [("TARGET", "対象", "Target"), ("MATERIAL", "投入部材", "Material")],
    # CANCEL は第3版画面設計の「取消による戻り（追加候補）」を補ったもの（docs/DESIGN_NOTES.md）
    "JISHOU_KBN": [("ARRIVE", "到着", "Arrive"), ("START", "着手", "Start"), ("COMPLETE", "完了", "Complete"),
                   ("REWORK", "リワーク戻し", "Rework back"), ("RETURN", "復帰", "Return"), ("SKIP", "スキップ", "Skip"),
                   ("CANCEL", "取消による戻り", "Back by cancel"), ("HIKITSUGI", "次の製品へ引継ぎ", "Hand over")],
    "T_KENSA_KEKKA.HANTEI_KBN": [("PASS", "合格", "Pass"), ("FAIL", "不合格", "Fail"), ("COND", "条件付き", "Conditional")],
    "T_KENSA_KEKKA_MEISAI.HANTEI_KBN": [("OK", "OK", "OK"), ("NG", "NG", "NG")],
    "SHOCHI_KBN": [("REWORK", "リワーク", "Rework"), ("SCRAP", "廃棄", "Scrap"), ("CONCESSION", "特別採用", "Concession")],
    "T_FUTEKIGOU.JOUTAI_KBN": [("OPEN", "起票", "Open"), ("DECIDED", "処置決定", "Decided"), ("CLOSED", "完了", "Closed")],
    "HORYUU_RIYUU_KBN": [("QUALITY", "品質", "Quality"), ("CUSTOMER", "顧客要求", "Customer request"),
                         ("INVEST", "調査", "Investigation"), ("OTHER", "その他", "Other")],
    # RECEIPT（受入時発行）は補ったもの
    "HAKKOU_KBN": [("START", "仕掛開始", "WIP start"), ("OUTPUT", "産出時発行", "On output"), ("PRE", "事前発行", "Pre-issue"),
                   ("REISSUE", "再発行", "Reissue"), ("RECEIPT", "受入時発行", "On receipt")],
    # ---- 在庫・系譜 ----
    "UKEHARAI_KBN": [("RECEIPT", "受入", "Receipt"), ("OUTPUT", "産出", "Output"), ("INPUT", "投入", "Input"),
                     ("SHIP", "出荷", "Shipment"), ("SCRAP", "廃棄", "Scrap"), ("ADJUST", "棚卸調整", "Stocktake adjustment")],
    # HAKKOU（現品票発行＝仕掛開始）は補ったもの。SHUKKA_TORIKESHI・UKEIRE_TORIKESHI（出荷・受入の取消の打ち消し。
    # 発生元ID＝取り消した出荷・受入。DESIGN_NOTES 222）も補ったもの
    "HASSEIMOTO_SHUBETSU_KBN": [("LOT_HENKAN", "ロット変換", "Lot transaction"), ("UKEIRE", "受入", "Receipt"),
                                ("SHUKKA", "出荷", "Shipment"), ("FUTEKIGOU", "不適合", "Nonconformance"),
                                ("TANAOROSHI", "棚卸", "Stocktake"), ("HAKKOU", "現品票発行", "Tag issue"),
                                ("SHUKKA_TORIKESHI", "出荷の取消", "Shipment cancel"),
                                ("UKEIRE_TORIKESHI", "受入の取消", "Receipt cancel")],
    "T_IDOU_DENPYOU.JOUTAI_KBN": [("PREP", "準備", "Preparing"), ("TRANSIT", "輸送中", "In transit"),
                                  ("ARRIVED", "到着", "Arrived"), ("CANCELLED", "取消", "Cancelled")],
    "SHUKKASAKI_KBN": [("CUSTOMER", "顧客", "Customer"), ("GROUP", "グループ法人", "Group company"),
                       ("SUBCON", "外注先", "Subcontractor")],
    "T_SHUKKA.JOUTAI_KBN": [("PREP", "準備", "Preparing"), ("SHIPPED", "出荷済", "Shipped"), ("CANCELLED", "取消", "Cancelled")],
    "UKEIREMOTO_KBN": [("SUPPLIER", "仕入先", "Supplier"), ("GROUP", "グループ法人", "Group company"),
                       ("SUBCON", "外注先", "Subcontractor")],
    # 受入の状態（補った列。取消は DESIGN_NOTES 224）
    "T_UKEIRE.JOUTAI_KBN": [("DONE", "受入済", "Received"), ("CANCELLED", "取消", "Cancelled")],
    "TAIOU_SHUBETSU_KBN": [("INTERCO", "法人間", "Intercompany"), ("PAID_SUPPLY", "有償支給", "Paid supply")],
    "T_TANAOROSHI.JOUTAI_KBN": [("PREP", "準備", "Preparing"), ("RUNNING", "実施中", "Running"), ("CONFIRMED", "確定", "Confirmed")],
    # ---- 受注（DESIGN_NOTES 120〜） ----
    "JUCHUSAKI_KBN": [("CUSTOMER", "顧客", "Customer"), ("GROUP", "グループ法人", "Group company")],
    "T_JUCHU.JOUTAI_KBN": [("OPEN", "未完了", "Open"), ("DONE", "完了", "Done"), ("CANCELLED", "取消", "Cancelled")],
    "T_JUCHU_MEISAI.JOUTAI_KBN": [("OPEN", "未完了", "Open"), ("DONE", "完了", "Done"), ("CLOSED", "打ち切り", "Closed"),
                                  ("CANCELLED", "取消", "Cancelled")],
    "T_JUCHU_HIKIATE.JOUTAI_KBN": [("HIKIATE", "引当中", "Allocated"), ("JUNBI", "出荷準備中", "Preparing"),
                                   ("SHUKKA", "出荷済", "Shipped"), ("KAIJO", "解除", "Released"),
                                   ("JIDOU_KAIJO", "自動解除", "Auto-released")],
    # ---- 製造指示（DESIGN_NOTES 161〜） ----
    "T_SEIZOU_SHIJI.JOUTAI_KBN": [("OPEN", "未完了", "Open"), ("DONE", "完了", "Done"), ("CLOSED", "打切り", "Closed"),
                                  ("CANCELLED", "取消", "Cancelled")],
    "YUUSENDO_KBN": [("HIGH", "急ぎ", "Urgent"), ("NORMAL", "通常", "Normal"), ("LOW", "低", "Low")],
    # 製造指示充当の区分（発行・引継ぎ。DESIGN_NOTES 187）
    "T_SEIZOU_SHIJI_JUUTOU.JUUTOU_KBN": [("HAKKOU", "発行", "Issue"), ("HIKITSUGI", "引継ぎ", "Hand over")],
    "HEN_KBN": [("HENKAN", "変換", "Transaction"), ("INTERCO", "法人間", "Intercompany"), ("PAID_SUPPLY", "有償支給", "Paid supply")],
    # ---- 共通 ----
    "M_USER.JOUTAI_KBN": [("ACTIVE", "有効", "Active"), ("SUSPENDED", "停止", "Suspended")],
    "KENGEN_KBN": [("READ", "閲覧", "Read"), ("WRITE", "登録", "Write"), ("APPROVE", "承認", "Approve")],
    "M_SAIBAN_HANI.JOUTAI_KBN": [("ACTIVE", "有効", "Active"), ("EXHAUSTED", "使い切り", "Exhausted")],
    "T_RENKEI_SOUSHIN.JOUTAI_KBN": [("PENDING", "未送信", "Pending"), ("SENT", "送信済", "Sent"), ("FAILED", "失敗", "Failed")],
    "SOUSHINMOTO_KBN": [("SALES", "販売管理", "Sales"), ("PURCHASING", "購買", "Purchasing"),
                        ("OVERSEAS", "海外拠点", "Overseas site"), ("TERMINAL", "現場端末", "Shop-floor terminal")],
    "T_RENKEI_JUSHIN.JOUTAI_KBN": [("RECEIVED", "受信", "Received"), ("PROCESSED", "処理済", "Processed"), ("ERROR", "エラー", "Error")],
    "M_ALERT_RULE.TAISHOU_KBN": [("STAGNATION", "滞留", "Stagnation"), ("LONG_HOLD", "保留長期化", "Long hold"),
                                 ("STOCK_DIFF", "在庫差異", "Stock difference"), ("INTEG_ERROR", "連携エラー", "Integration error"),
                                 ("NOUKI_OKURE", "納期遅れ", "Overdue order"), ("HIKIATE_FUSOKU", "引当不足", "Short allocation"),
                                 ("HIKIATE_KAIJO", "引当の自動解除", "Allocation auto-released"),
                                 ("SEIZOU_OKURE", "製造指示の遅れ", "Late manufacturing order"),
                                 ("KIGEN_GIRE", "使用期限切れ", "Expired lot"),
                                 ("KIGEN_MAJIKA", "使用期限間近", "Lot expiring soon"),
                                 ("SOUCHI_TEISHI", "装置の長い停止", "Long equipment stop"),
                                 ("KANBAN_KIRE", "かんばんの在庫切れ", "Kanban stock-out")],
    # ---- 区分列ではないがコードマスタで持つもの（CHECK 制約は掛けない） ----
    # 受注・受注明細の進み具合（services/juchu.py が数量から決める表示用の状態。DESIGN_NOTES 122）
    "JUCHU_SHINCHOKU": [("MI_HIKIATE", "未引当", "Not allocated"), ("ICHIBU", "一部引当", "Partly allocated"),
                        ("HIKIATE_ZUMI", "引当済", "Allocated"), ("JUNBI", "出荷準備中", "Preparing shipment"),
                        ("BUNNOU", "分納中", "Partly shipped"), ("KANRYOU", "完了", "Done"),
                        ("UCHIKIRI", "打ち切り", "Closed"), ("TORIKESHI", "取消", "Cancelled")],
    # 製造指示の進み具合（services/seizou_shiji.py がロットから決める表示用の状態。DESIGN_NOTES 163）
    # 発行・引継ぎを合わせた「着手」で数える（コードは変えず表示名を改めた。DESIGN_NOTES 189）
    # RYOUHIN_NASHI＝流し終えたのに良品が1つも出来ていない（未完了のまま。人が打切りで閉じる。DESIGN_NOTES 218）
    "SEIZOU_SHINCHOKU": [("MI_HAKKOU", "未着手", "Not started"), ("ICHIBU", "一部着手", "Partly started"),
                         ("SHIKAKARI", "仕掛中", "In process"), ("RYOUHIN_NASHI", "良品なし", "No good output"),
                         ("KANRYOU", "完了", "Done"),
                         ("UCHIKIRI", "打切り", "Closed"), ("TORIKESHI", "取消", "Cancelled")],
    # 不良理由：共通の一覧。工程ごとの一覧は "FURYOU_RIYUU_CD:<工程コード>" に持ち、あればそちらを優先する。
    "FURYOU_RIYUU_CD": [("DAKON", "打痕", "Dent"), ("IBUTSU", "異物付着", "Foreign matter"), ("HENKEI", "変形", "Deformation"),
                        ("SUNPOU", "寸法不良", "Dimension NG"), ("MAKUATSU", "膜厚不足", "Thin plating"),
                        ("MURA", "めっきムラ", "Plating unevenness"), ("KIZU", "キズ", "Scratch"),
                        ("SONOTA", "その他", "Other")],
    "FURYOU_RIYUU_CD:MAESHORI": [("DAKON", "打痕", "Dent"), ("IBUTSU", "異物付着", "Foreign matter"),
                                 ("HENKEI", "変形", "Deformation"), ("SUNPOU", "寸法不良", "Dimension NG"),
                                 ("SONOTA", "その他", "Other")],
    "FURYOU_RIYUU_CD:MEKKI": [("MAKUATSU", "膜厚不足", "Thin plating"), ("MURA", "めっきムラ", "Plating unevenness"),
                              ("DAKON", "打痕", "Dent"), ("IBUTSU", "異物付着", "Foreign matter"),
                              ("SONOTA", "その他", "Other")],
    "CHUUDAN_RIYUU_CD": [("KYUUKEI", "休憩", "Break"), ("BUZAI_MACHI", "部材待ち", "Waiting for material"),
                         ("SOUCHI_IJOU", "装置異常", "Equipment trouble"), ("DANDORI", "段取り", "Setup"),
                         ("HINSHITSU_KAKUNIN", "品質確認", "Quality check"), ("SONOTA", "その他", "Other")],
}

# 区分列 → コード種別。tools/gen_ddl.py はここに載った列に CHECK 制約を掛ける。
COLUMN_CODES: dict[tuple[str, str], str] = {
    ("M_KYOTEN", "KYOTEN_KBN"): "KYOTEN_KBN",
    ("M_HOKAN_BASHO", "HOKAN_BASHO_KBN"): "HOKAN_BASHO_KBN",
    ("M_TORIHIKISAKI", "TORIHIKISAKI_KBN"): "TORIHIKISAKI_KBN",
    ("M_SOUCHI", "KADOU_JOUTAI_KBN"): "KADOU_JOUTAI_KBN",
    ("M_HINMOKU", "HINMOKU_KBN"): "HINMOKU_KBN",
    ("M_HINMOKU", "LOT_KANRI_KBN"): "LOT_KANRI_KBN",
    ("M_KOUTEI", "KOUTEI_KBN"): "KOUTEI_KBN",
    ("M_KOUTEI_GROUP", "JOUTAI_KBN"): "HAN_JOUTAI_KBN",
    ("M_SEIHIN_BOP", "JOUTAI_KBN"): "HAN_JOUTAI_KBN",
    ("M_KENSA_KIKAKU", "JOUTAI_KBN"): "HAN_JOUTAI_KBN",
    ("M_SAGYOU_HYOUJUN", "JOUTAI_KBN"): "HAN_JOUTAI_KBN",
    ("M_KOUTEI_GROUP_STEP", "STEP_SHUBETSU_KBN"): "STEP_SHUBETSU_KBN",
    ("M_KOUTEI_GROUP_STEP", "SHIKYUU_KEITAI_KBN"): "SHIKYUU_KEITAI_KBN",
    ("M_KOUTEI_GROUP_SENI", "SENI_SHUBETSU_KBN"): "M_KOUTEI_GROUP_SENI.SENI_SHUBETSU_KBN",
    ("M_BOP_SENI", "SENI_SHUBETSU_KBN"): "M_BOP_SENI.SENI_SHUBETSU_KBN",
    ("M_BOP_HINMOKU_WARIATE", "TOUNYUU_SANSHUTSU_KBN"): "TOUNYUU_SANSHUTSU_KBN",
    ("M_KENSA_KIKAKU_KOUMOKU", "HANTEI_HOUSHIKI_KBN"): "HANTEI_HOUSHIKI_KBN",
    ("T_HENKOU_IRAI", "TAISHOU_KBN"): "T_HENKOU_IRAI.TAISHOU_KBN",
    ("T_HENKOU_IRAI", "JOUTAI_KBN"): "T_HENKOU_IRAI.JOUTAI_KBN",
    ("T_LOT", "BUTSURI_JOUTAI_KBN"): "BUTSURI_JOUTAI_KBN",
    ("T_LOT", "HINSHITSU_JOUTAI_KBN"): "HINSHITSU_JOUTAI_KBN",
    ("T_LOT", "KOUTEI_JOUTAI_KBN"): "KOUTEI_JOUTAI_KBN",
    ("T_LOT", "YOUTO_KBN"): "YOUTO_KBN",
    ("T_LOT_HENKAN", "HENKAN_SHUBETSU_KBN"): "HENKAN_SHUBETSU_KBN",
    ("T_LOT_HENKAN", "JOUTAI_KBN"): "T_LOT_HENKAN.JOUTAI_KBN",
    ("T_LOT_HENKAN", "HENKAN_RIYUU_KBN"): "HENKAN_RIYUU_KBN",
    ("T_LOT_HENKAN_SHUTSURYOKU", "SHUTSURYOKU_KBN"): "SHUTSURYOKU_KBN",
    ("T_KOUTEI_JISSEKI", "JOUTAI_KBN"): "T_KOUTEI_JISSEKI.JOUTAI_KBN",
    ("T_KOUTEI_JISSEKI", "NYUURYOKU_HOUSHIKI_KBN"): "NYUURYOKU_HOUSHIKI_KBN",
    ("T_KOUTEI_JISSEKI_LOT", "YAKUWARI_KBN"): "YAKUWARI_KBN",
    ("T_KOUTEI_JISSEKI_LOT", "MAE_BUTSURI_JOUTAI_KBN"): "BUTSURI_JOUTAI_KBN",
    ("T_LOT_KOUTEI_RIREKI", "JISHOU_KBN"): "JISHOU_KBN",
    ("T_KENSA_KEKKA", "HANTEI_KBN"): "T_KENSA_KEKKA.HANTEI_KBN",
    ("T_KENSA_KEKKA_MEISAI", "HANTEI_KBN"): "T_KENSA_KEKKA_MEISAI.HANTEI_KBN",
    ("T_FUTEKIGOU", "SHOCHI_KBN"): "SHOCHI_KBN",
    ("T_FUTEKIGOU", "JOUTAI_KBN"): "T_FUTEKIGOU.JOUTAI_KBN",
    ("T_LOT_HORYUU", "HORYUU_RIYUU_KBN"): "HORYUU_RIYUU_KBN",
    ("T_GENPINHYO_HAKKOU_RIREKI", "HAKKOU_KBN"): "HAKKOU_KBN",
    ("T_LOT_UKEHARAI", "UKEHARAI_KBN"): "UKEHARAI_KBN",
    ("T_LOT_UKEHARAI", "HASSEIMOTO_SHUBETSU_KBN"): "HASSEIMOTO_SHUBETSU_KBN",
    ("T_IDOU_DENPYOU", "JOUTAI_KBN"): "T_IDOU_DENPYOU.JOUTAI_KBN",
    ("T_SHUKKA", "SHUKKASAKI_KBN"): "SHUKKASAKI_KBN",
    ("T_SHUKKA", "JOUTAI_KBN"): "T_SHUKKA.JOUTAI_KBN",
    ("T_UKEIRE", "UKEIREMOTO_KBN"): "UKEIREMOTO_KBN",
    ("T_UKEIRE", "JOUTAI_KBN"): "T_UKEIRE.JOUTAI_KBN",
    ("T_SHUKKA_MEISAI", "MAE_BUTSURI_JOUTAI_KBN"): "BUTSURI_JOUTAI_KBN",
    ("T_SHUKKA_MEISAI", "MAE_KOUTEI_JOUTAI_KBN"): "KOUTEI_JOUTAI_KBN",
    ("T_IDOU_DENPYOU", "MAE_BUTSURI_JOUTAI_KBN"): "BUTSURI_JOUTAI_KBN",
    ("T_LOT_TAIOU", "TAIOU_SHUBETSU_KBN"): "TAIOU_SHUBETSU_KBN",
    ("T_TANAOROSHI", "JOUTAI_KBN"): "T_TANAOROSHI.JOUTAI_KBN",
    ("T_JUCHU", "JUCHUSAKI_KBN"): "JUCHUSAKI_KBN",
    ("T_JUCHU", "JOUTAI_KBN"): "T_JUCHU.JOUTAI_KBN",
    ("T_JUCHU_MEISAI", "JOUTAI_KBN"): "T_JUCHU_MEISAI.JOUTAI_KBN",
    ("T_JUCHU_HIKIATE", "JOUTAI_KBN"): "T_JUCHU_HIKIATE.JOUTAI_KBN",
    ("V_LOT_KEIFU", "HEN_KBN"): "HEN_KBN",
    ("M_USER", "JOUTAI_KBN"): "M_USER.JOUTAI_KBN",
    ("M_ROLE_KENGEN", "KENGEN_KBN"): "KENGEN_KBN",
    ("M_SAIBAN_HANI", "JOUTAI_KBN"): "M_SAIBAN_HANI.JOUTAI_KBN",
    ("T_RENKEI_SOUSHIN", "JOUTAI_KBN"): "T_RENKEI_SOUSHIN.JOUTAI_KBN",
    ("T_RENKEI_JUSHIN", "SOUSHINMOTO_KBN"): "SOUSHINMOTO_KBN",
    ("T_RENKEI_JUSHIN", "JOUTAI_KBN"): "T_RENKEI_JUSHIN.JOUTAI_KBN",
    ("M_ALERT_RULE", "TAISHOU_KBN"): "M_ALERT_RULE.TAISHOU_KBN",
    ("T_SEIZOU_SHIJI", "JOUTAI_KBN"): "T_SEIZOU_SHIJI.JOUTAI_KBN",
    ("T_SEIZOU_SHIJI", "YUUSENDO_KBN"): "YUUSENDO_KBN",
    ("T_SEIZOU_SHIJI_JUUTOU", "JUUTOU_KBN"): "T_SEIZOU_SHIJI_JUUTOU.JUUTOU_KBN",
    ("T_SOUCHI_JOUTAI_RIREKI", "KADOU_JOUTAI_KBN"): "KADOU_JOUTAI_KBN",
    ("T_SOUCHI_JOUTAI_RIREKI", "TEISHI_RIYUU_KBN"): "TEISHI_RIYUU_KBN",
}

# 装置の停止理由 ↔ 工程実績の中断理由（DESIGN_NOTES 179）。中断理由「装置異常」で中断すると装置を「故障」で止める。
# 装置を止めて作業中の工程実績を中断にするときは、停止理由をこの表で中断理由にする（休憩は装置の停止理由に無い）。
TEISHI_TO_CHUUDAN: dict[str, str] = {"KOSHOU": "SOUCHI_IJOU", "DANDORI": "DANDORI", "ZAIRYOU_MACHI": "BUZAI_MACHI",
                                     "HINSHITSU": "HINSHITSU_KAKUNIN", "TEIKI_HOZEN": "SONOTA", "SONOTA": "SONOTA"}
CHUUDAN_SOUCHI_IJOU = "SOUCHI_IJOU"

# 変換種別ごとに選べる理由（HENKAN_RIYUU_KBN）。ここに無い種別（加工・組立・選別）は理由を持たない（NULL）。
HENKAN_RIYUU_BY_SHUBETSU: dict[str, list[str]] = {
    "SPLIT": ["REWORK", "SAMPLE", "SHIP_UNIT", "OTHER"],
    "MERGE": ["SHIP_UNIT", "OTHER"],
}

# 元の設計書に無く、本実装で補った値（コード種別 → コード）
SUPPLEMENTED = {
    "JISHOU_KBN": ["CANCEL", "HIKITSUGI"],
    "HAKKOU_KBN": ["RECEIPT"],
    "HASSEIMOTO_SHUBETSU_KBN": ["HAKKOU", "SHUKKA_TORIKESHI", "UKEIRE_TORIKESHI"],
    "T_UKEIRE.JOUTAI_KBN": ["DONE", "CANCELLED"],   # 列ごと補ったもの
    "HENKAN_RIYUU_KBN": ["REWORK", "SAMPLE", "SHIP_UNIT", "OTHER"],   # 列ごと補ったもの
}

_LABEL = {s: {c: (ja, en) for c, ja, en in v} for s, v in CODES.items()}


_LANG = "ja"


def set_lang(lang: str) -> None:
    """label の既定の言語（画面の表示言語。ui/i18n.set_lang が呼ぶ）。"""
    global _LANG
    _LANG = "en" if lang == "en" else "ja"


def label(shubetsu: str, code: str | None, lang: str | None = None) -> str:
    """コードの表示名を返す。未知のコードはコード自体を返す。None は空文字。lang 省略時は画面の表示言語。"""
    lang = lang or _LANG
    if code is None:
        return ""
    pair = _LABEL.get(shubetsu, {}).get(code)
    if pair is None:
        return code
    return pair[0] if lang == "ja" else pair[1]


def code_of(shubetsu: str, ja_label: str) -> str:
    """日本語の表示名からコードを引く（設計書の区分値との突合用）。"""
    for c, ja, _en in CODES[shubetsu]:
        if ja == ja_label:
            return c
    raise KeyError(f"{shubetsu}: {ja_label}")


def column_shubetsu(table: str, column: str) -> str | None:
    """テーブル・列からコード種別を返す（区分列でなければ None）。"""
    return COLUMN_CODES.get((table.upper(), column.upper()))
