"""表示言語（日本語・英語）。海外拠点の利用者向け（機能一覧の「多言語」）。

仕組み：共通部品の文字（components.txt。ボタン・見出しもこれを通る）が、英語のとき下の辞書で完全一致の文言を置き換える。
区分値はコード表（codes.py）の英語名。画面の中で組み立てる文（f 文字列）と業務エラーの文言は日本語のまま（DESIGN_NOTES 65）。
言語は利用者の表示言語（M_USER.HYOUJI_GENGO_CD）で決まり、設定画面で切り替えられる。
"""
from __future__ import annotations

from genpin.schema import codes

_LANG = "ja"

EN: dict[str, str] = {
    # シェル・ナビ
    "ホーム": "Home", "実行": "Execution", "在庫・系譜": "Stock & Genealogy",
    "マスタ": "Master", "設計": "Design", "設定": "Settings", "メニュー": "Menu", "現品票発行": "Issue Lot Tag",
    "工程実績入力": "Process Records", "分割・統合": "Split / Merge", "品質・訂正": "Quality & Corrections",
    "在庫照会": "Inventory", "倉庫": "Warehouse", "移動・出荷・受入": "Move / Ship / Receive", "トレース照会": "Traceability",
    "マスタ参照": "Master Data", "マスタ保守": "Master Maintenance", "設計情報": "Design Docs", "管理": "Administration",
    "利用者・作業区の切替": "Switch user / work area", "利用者": "User", "切り替える": "Switch",
    "データベースを開いています": "Opening database", "初期データを準備しています": "Preparing sample data",
    "読み込んでいます": "Loading", "登録しています": "Saving", "画面がありません。": "No such screen.",
    "表示できません": "Cannot display",
    # 共通の操作
    "やめる": "Cancel", "閉じる": "Close", "戻る": "Back", "保存": "Save", "登録": "Register", "削除": "Delete",
    "削除する": "Delete", "解除": "Clear", "解除する": "Release", "選ぶ": "Select", "候補": "List",
    "候補（デモ用）": "Candidates (demo)", "実行する": "Run", "確定する": "Confirm", "取り消す": "Cancel it", "承認": "Approve",
    "承認する": "Approve", "新規": "New", "複製": "Duplicate", "新しい版": "New version", "絞り込み": "Filter",
    "絞り込む項目": "Filter by", "条件をクリア": "Clear filters", "クリア": "Clear", "詳細": "Details", "一覧": "List",
    "一覧へ戻る": "Back to list", "取込": "Import", "一括取込": "Bulk import", "取り込む": "Import", "テンプレート": "Template",
    "エクスポート": "Export", "インポート": "Import", "初期化": "Reset", "初期化する": "Reset", "置き換える": "Replace",
    "加える": "Add", "外す": "Remove", "すべて外す": "Remove all", "行を消す": "Delete row", "検索（コード・名称など）":
    "Search (code, name)", "拡大": "Zoom in", "縮小": "Zoom out", "等倍": "100%", "全体表示": "Fit",
    "選べるものがありません": "Nothing to select", "選んでください": "Please select", "ありません": "None", "なし": "None",
    "すべて": "All", "行がありません": "No rows", "（なし）": "(none)",
    # 項目
    "現品票": "Lot tag", "現品票番号": "Lot tag no.", "品目": "Item", "品名": "Item name", "品目名": "Item name",
    "品目コード": "Item code", "数量": "Qty", "状態": "Status", "工程": "Process", "区分": "Type", "所在": "Location",
    "所在拠点": "Site", "拠点": "Site", "法人": "Company", "所有法人": "Owner company", "作業区": "Work area",
    "作業者": "Operator", "装置": "Equipment", "装置型式": "Equipment type", "ステップ": "Step", "工程グループ": "Process group",
    "製品BOP": "Product BOP", "製品BOP（版）": "Product BOP (version)", "版": "Version", "ロット": "Lot", "ロット数": "Lots",
    "ロット詳細": "Lot details", "ロット明細": "Lot list", "伝票番号": "Document no.", "種別": "Kind", "置き場所": "Storage",
    "便番号": "Shipment no.", "外部指示番号": "External order no.", "実施拠点": "Site", "使用箇所": "Usage", "単位": "Unit",
    "日時": "Date/time", "合計": "Total", "合計数量": "Total qty", "差異": "Difference", "帳簿": "Book", "実棚": "Counted",
    "実棚数量": "Counted qty", "項目": "Item", "判定": "Result", "規格": "Spec", "測定値": "Measured",
    "測定値・判定": "Measured / result", "総合判定": "Overall result", "抜取数": "Sample size", "検査項目": "Check item",
    "検査結果": "Inspection result", "検査の履歴": "Inspection history", "取引先": "Partner", "仕入先": "Supplier",
    "出荷先": "Ship to", "顧客": "Customer", "外注先": "Subcontractor", "相手法人": "Partner company",
    "相手伝票番号": "Partner doc no.", "発生元": "Source", "増減": "Change", "受払": "Transactions", "系譜": "Genealogy",
    "起点": "Start lot", "前方": "Forward", "後方": "Backward", "行き先": "Next", "経過": "Elapsed", "経過期間": "Age",
    "経過／標準": "Elapsed / std", "標準LT": "Std LT", "現在ステップ": "Current step", "工程状態": "Process status",
    "物理状態": "Physical status", "品質状態": "Quality status", "品質": "Quality", "産出": "Output", "投入": "Input",
    "良品": "Good", "不良": "Defect", "残り": "Remaining", "入力済": "Entered", "部材": "Materials",
    "実績 / 必要": "Actual / required", "不良の理由": "Defect reasons", "中断の理由": "Pause reason",
    "保留の理由": "Hold reason", "理由（画面に出す説明）": "Reason (shown)", "機能": "Function", "権限": "Permissions",
    "表示名": "Name", "表示名（英語）": "Name (English)", "コード": "Code", "説明": "Description", "値": "Value",
    "順": "Order", "型式": "Model", "稼働状態": "Operating status", "タイムゾーン": "Time zone",
    # 状態
    "保留中": "On hold", "作業中": "In progress", "中断中": "Paused", "着手中": "Started", "着手できる": "Ready",
    "開始待ち": "Waiting", "待ち": "Waiting", "完了": "Done", "仕掛中": "WIP", "在庫": "In stock", "輸送中": "In transit",
    "合格": "Passed", "不合格": "Failed", "条件付き": "Conditional", "未判定": "Not judged", "作成中": "Draft",
    "出発前": "Before departure", "到着・受入済": "Arrived / received", "未スキャン": "Not scanned", "差異なし": "No difference",
    "標準超過": "Over std", "外注先預け": "At subcontractor",
    # 工程実績入力
    "作業リスト": "Work list", "作業リストへ": "To work list", "作業リストに戻る": "Back to work list", "開始": "Start",
    "中断": "Pause", "再開": "Resume", "保留": "Hold", "作業標準": "Work standard", "その他": "Other", "完了入力": "Enter completion",
    "完了を登録": "Register completion", "作業者を追加": "Add operator", "作業に加わる": "Join work", "班長を呼ぶ": "Call leader",
    "班長を呼びました": "Leader called", "現品票をスキャン": "Scan lot tag", "部材の現品票をスキャン": "Scan material tag",
    "装置をスキャン": "Scan equipment", "現品票・作業者カードをスキャン": "Scan lot tag / operator card",
    "着手を取り消す": "Cancel start", "ラベル再印刷": "Reprint label", "一緒に加工": "Processed together",
    "一緒に加工する": "Process together", "投入数を超えています": "Exceeds input qty",
    "作業者の追加は開始の後にできます": "Add operators after start", "装置は開始の前にスキャンします": "Scan equipment before start",
    "この工程の作業標準は登録されていません": "No work standard for this process", "作業者カード": "Operator card",
    "着手できるロットはありません": "No lots ready", "作業中のロットはありません": "No lots in progress",
    # 品質・訂正
    "保留・不合格": "Hold / Failed", "検査記録": "Inspection", "完了の取消": "Cancel completion", "リワーク": "Rework",
    "特別採用": "Concession", "廃棄": "Scrap", "保留を解除": "Release hold", "保留の解除": "Release hold",
    "不適合を起票して保留": "Raise NC and hold", "検査結果を登録": "Register result", "完了を取り消す": "Cancel completion",
    "処置が必要なロットはありません": "No lots need disposition", "取り消せる完了はありません": "No completions to cancel",
    "検査するロットの現品票をスキャン": "Scan tag to inspect", "訂正するロットの現品票をスキャン": "Scan tag to correct",
    "対象ロット": "Target lot", "産出した現品票": "Output tags", "状態・理由": "Status / reason",
    # 倉庫
    "出荷準備": "Shipment prep", "仕入先受入": "Supplier receipt", "棚卸": "Stocktake", "新しい出荷": "New shipment",
    "新しい出荷（ロットを配分）": "New shipment (allocate lots)", "品目を足す": "Add item", "配分する": "Allocate",
    "配分": "Allocated", "ピッキング": "Picking", "出荷を確定": "Confirm shipment", "出荷の確定": "Confirm shipment",
    "配分を取り消す": "Cancel allocation", "配分の取消": "Cancel allocation", "出荷先を選ぶ": "Select ship-to",
    "出荷先・参照": "Ship to / ref", "参照番号（受注番号など。任意）": "Reference no. (optional)",
    "準備中の出荷はありません": "No shipments in preparation", "仕入先を選ぶ": "Select supplier", "品目を選ぶ": "Select item",
    "受入を登録": "Register receipt", "仕入先ロット番号（任意）": "Supplier lot no. (optional)",
    "納品書番号（任意）": "Delivery note no. (optional)", "最近の受入": "Recent receipts", "受入はまだありません": "No receipts yet",
    "部材棚": "Material shelf", "受入場": "Receiving area", "棚卸を始める": "Start stocktake", "棚卸を確定": "Confirm stocktake",
    "棚卸の確定": "Confirm stocktake", "実棚を登録": "Register count", "数えるロットの現品票をスキャン": "Scan tag to count",
    "棚卸の記録はありません": "No stocktakes", "基準日時": "Base time", "顧客出荷": "Customer shipment", "法人間出荷": "Intercompany shipment",
    "法人内移動": "Internal move", "有償支給": "Paid supply", "外注先へ支給（無償）": "Free supply to subcontractor",
    "グループ法人": "Group company", "外注先（有償）": "Subcontractor (paid)",
    # マスタ保守
    "影響を確認（逆展開）": "Check impact (where-used)", "影響の確認（逆展開）": "Impact (where-used)",
    "行を選ぶか「新規」を押してください": "Select a row or press New", "組織": "Organization",
    "グループ共通品目": "Group common item", "品目割当": "Item assignment", "構成数量": "Quantity per", "産出比率": "Output ratio",
    "標準歩留": "Std yield", "換算係数": "Conversion factor",
    # 入力欄の案内
    "実棚数量": "Counted qty",
    "配分したロットの現品票をスキャン（出荷場へ）": "Scan allocated lot tags (to shipping area)",
    "表（例 T_LOT）": "Table (e.g. T_LOT)", "利用者（例 nakamura）": "User (e.g. nakamura)",
    # 管理
    "監査ログ": "Audit log", "連携": "Integration", "カレンダー": "Calendar", "アラート": "Alerts", "再表示": "Refresh",
    "送るデータを作る": "Create outbound data", "送信": "Send", "失敗を再送": "Resend failed", "送信待ち": "Pending",
    "送信済": "Sent", "失敗": "Failed", "メッセージ": "Message", "宛先": "Destination", "再送": "Retries", "内容": "Content",
    "操作": "Operation", "表": "Table", "変更内容": "Changes", "未登録の日を登録": "Register missing days",
    "日を押すと稼働・休みを切り替えます": "Click a day to toggle working / holiday", "表示言語": "Language",
    # 設定
    "データベース": "Database", "デモ": "Demo", "版情報": "Versions", "DBの保存先": "DB location",
    "すべての画面を出します": "Showing all screens", "権限で画面を出し分けます": "Screens limited by permission",
    "候補ボタンを表示します": "Candidate buttons shown", "候補ボタンを隠します": "Candidate buttons hidden",
    # 画面の固定の文言（整備のレビューで補った）
    "工程実績": "Process records", "到着を登録": "Register arrival", "新しい現品票": "New lot tag",
    "ファイルを読めませんでした": "Could not read the file", "ロットを選んでください": "Please select a lot",
    "任意（参照のみ）": "Optional (reference only)", "元": "From", "先": "To", "出発を登録": "Register departure", "分割": "Split",
    "分割理由": "Split reason", "受信": "Received", "品目・工程": "Item / process", "工程コード": "Process code",
    "影響ロットを一括保留": "Hold all affected lots", "扱い": "Handling", "支給形態": "Supply type", "最初のステップ": "First step",
    "移動を登録": "Register move", "移動伝票": "Move slip", "統合": "Merge", "統合後": "After merge", "統合理由": "Merge reason",
    "行き先を変える": "Change destination", "製品BOPを選んでください": "Please select a product BOP", "→ 在庫": "→ Stock", "いま": "Current",
    "このロットを作った変換": "Conversion that made this lot", "このロットを起点にする": "Trace from this lot",
    "この場面で読める候補はありません": "No candidates to scan here", "この工程グループを使う製品BOP": "Product BOPs using this group",
    "すべての区分": "All types", "すべての拠点": "All sites", "すべての機能（システム管理者）": "All functions (administrator)",
    "すべての法人": "All companies", "どこから来たか": "Where from", "どこへ行ったか": "Where to",
    "ほかに選べる行き先はありません": "No other destination to choose", "インポートしています": "Importing", "エクスポートしています": "Exporting",
    "エラー": "Error", "グループ内遷移": "Transitions in group", "グループ内遷移はありません": "No transitions in group",
    "サンプルデータの状態に戻しました": "Reset to the sample data", "ステップ数": "Steps", "トレース照会で見る": "Open in traceability",
    "ロットを積んでください": "Please load lots", "ロットを選ぶか、現品票をスキャンしてください": "Select a lot or scan a lot tag", "ロット管理": "Lot control",
    "一部だけ処理（分割）": "Process part only (split)", "今の工程": "Current process",
    "仕入先・品目・数量を入れてください。": "Enter supplier, item and quantity.", "仕掛・在庫のロットはありません": "No WIP or stock lots", "休み": "Holiday",
    "伝票を選ぶと詳細を表示します": "Select a slip to see details", "伝票番号・区分": "Slip no. / type", "作業リストを読み込んでいます": "Loading work list",
    "作業区名": "Work area name", "使っている工程グループ・製品BOP": "Process groups / BOPs using it",
    "使っている製品BOP（品目割当）": "BOPs using it (item assignment)", "使用箇所に入ってから": "Since entering usage", "使用箇所の並び": "Usage order",
    "保存したファイルで今のデータベースを置き換えます": "Replace the current database with a saved file", "停止中": "Stopped", "元の数量": "Original qty",
    "元ロット": "Source lot", "元ロットの現品票をスキャン": "Scan source lot tag", "元ロットの現品票を読んでください": "Please scan the source lot tag",
    "元ロットをもう一度分割": "Split the source lot again", "先のステップ": "Later steps", "再開しました": "Resumed", "処理済": "Processed",
    "出発": "Departure", "出発元": "From", "出発／到着": "Departure / arrival", "出荷": "Shipment",
    "出荷を選ぶか、新しい出荷を配分してください": "Select a shipment or allocate a new one", "出荷側の現品票": "Shipping lot tag",
    "分割して現品票を発行": "Split and issue lot tags", "分割しました。新しい現品票を発行しました。": "Split. New lot tags issued.",
    "分割・統合の画面はまだありません": "No split / merge screen", "分割後の数量": "Qty after split",
    "分割理由を選んでください": "Please select a split reason", "切り出し（新しい現品票）": "Cut out (new lot tag)", "切り出す数量": "Qty to cut out",
    "到着を登録しました。": "Arrival registered.", "加工・選別": "Process / sort", "受け入れる品目": "Item to receive",
    "受信はありません": "Nothing received", "受信元": "Source", "受信日時": "Received at", "受入": "Receipt",
    "受入を登録しました。新しい現品票を発行しました。": "Receipt registered. New lot tag issued.", "受入側の新しい現品票": "New lot tag (receiving)",
    "受入後": "After receipt", "受入番号": "Receipt no.", "受払はありません": "No transactions",
    "品目の対応（グループ共通品目）": "Item mapping (group common item)", "品目・数量・行き先": "Item / qty / destination",
    "品目割当はありません": "No item assignments", "品目（原材料）": "Item (raw material)", "品目（配分できる在庫）": "Item (allocatable stock)",
    "国": "Country", "在庫として受け入れる": "Receive as stock", "基準タイムゾーン": "Base time zone", "外注先の拠点": "Subcontractor site",
    "宛先を止める": "Stop destination", "対応なし": "No mapping", "工程と使える装置型式": "Processes and equipment types",
    "工程と工程グループ": "Processes and groups", "工程の一覧": "Processes", "工程グループを選んでください": "Please select a process group",
    "工程別仕掛": "WIP by process", "工程名": "Process name", "工程実績はありません": "No process records", "工程実績入力へ": "To process records",
    "承認しました": "Approved", "拠点名": "Site name", "数": "Qty", "数量を入れてください": "Please enter a quantity", "数量一致": "Qty matches",
    "数量（1ロットあたり）": "Qty (per lot)", "整数": "Integer", "新規（出発を登録）": "New departure", "新規（切り出し）": "New (cut out)",
    "新規（統合）": "New (merge)", "日本語": "Japanese", "明細に無いロット（拠点のロットなら足します）": "Lot not in list (added if it is at this site)",
    "未登録": "Not registered", "枚": "tags", "標準超過のロット": "Lots over standard", "機能通貨": "Functional currency",
    "次の現品票をスキャン": "Scan next lot tag", "残り（元の現品票）": "Remaining (source tag)", "法人名": "Company name", "法人間": "Intercompany",
    "混載できます": "Can be mixed", "滞留しているロットはありません": "No stagnant lots", "現品票を発行": "Issue lot tag", "発行から": "Since issue",
    "発行しました。ラベルを印刷しました。": "Issued. Label printed.", "発行拠点": "Issuing site", "登録しました。": "Registered.",
    "相手伝票番号（参照）": "Partner slip no. (reference)", "移動": "Move", "移動の画面がありません": "No move screen",
    "移動伝票・出荷": "Move slips / shipments", "稼働": "Working", "積む現品票をスキャン": "Scan lot tags to load",
    "系譜に元ロットが見つかりません": "Source lot not found in genealogy", "系譜を確かめられませんでした": "Could not check genealogy",
    "組立": "Assembly", "経過期間別・滞留": "By age / stagnation", "経過期間別（現品票の発行から）": "By age (since tag issue)",
    "統合して現品票を発行": "Merge and issue lot tag", "統合しました。新しい現品票を発行しました。": "Merged. New lot tag issued.",
    "統合する現品票を2枚以上読んでください": "Scan two or more lot tags to merge", "統合する現品票をスキャン": "Scan lot tags to merge",
    "統合前": "Before merge", "続けて分割": "Split another", "続けて発行": "Issue another", "続けて登録": "Register another",
    "続けて統合": "Merge another", "総合判定　未判定": "Overall: not judged", "行き先の候補がありません": "No destination candidates",
    "行を選ぶとロット明細が出ます": "Select a row to see lots", "装置名": "Equipment name", "製品BOPで使われていません": "Not used in any product BOP",
    "記録はありません": "No records", "該当する伝票はありません": "No matching slips", "起点の現品票をスキャン": "Scan the starting lot tag",
    "起点の現品票をスキャンしてください": "Please scan the starting lot tag", "遷移ルールはありません": "No transition rules",
    "遷移ルール（使用箇所間）": "Transition rules (between usages)", "配分できる在庫がありません": "No allocatable stock", "預け先": "Consigned to", "出荷済": "Shipped", "受入済": "Received", "到着": "Arrived",
    "検査規格": "Inspection specs", "手順の内容": "Step", "管理のポイント": "Check point", "標準作業時間（分）": "Standard time (min)",
    "注意事項": "Cautions", "作業標準書": "Work standard document", "共通品目": "Common item", "名称": "Name", "下限": "Lower limit", "上限": "Upper limit",
    "判定方式": "Judgment method", "グループ共通品目と各法人の品目": "Group common items and company items",
    "（処置前）": "(before disposition)", "（区分列ではない）": "(not a code column)", "（承認で変わる）": "(changes on approval)",
    "（部材）": "(material)", "（預け）": "(consigned)",
    # 利用者目線の見直しで足した文言（使い方の案内の本文は日本語のまま。DESIGN_NOTES 72）
    "案内": "Tips", "画面の中に案内を出す": "Show tips on screen", "画面の中の案内を隠す": "Hide tips on screen",
    "使い方": "Help","この画面の使い方": "How to use this screen", "使う人": "Who", "手順": "Steps", "ことば": "Terms",
    "関連する画面": "Related screens", "この画面の案内はありません": "No guide for this screen", "業務の流れ": "Workflow",
    "滞留": "Stagnant", "滞留のロット（標準LT超過）": "Stagnant lots (over std LT)", "作業時間": "Work time",
    "良品＋不良": "Good + defect", "理由ごとに入れる": "Enter by reason", "現品票と次の工程": "Lot tag and next process",
    "次の工程": "Next process", "次の工程を選んでください": "Select the next process", "続けて着手": "Start next",
    "新": "New", "別の現品票をスキャン": "Scan another lot tag", "一覧から選ぶ（スキャンの代わり）": "Pick from list (instead of scanning)",
    "この場面で読めるものはありません": "Nothing to scan here", "全拠点": "All sites", "処置待ち": "Awaiting disposition",
    "処置を選んでください": "Select a disposition", "前の工程でやり直す": "Redo at earlier process",
    "このまま先へ進める": "Accept and continue", "全数を捨てる": "Scrap all", "問題なしで再開": "Release, no issue",
    "ここで受ける": "Receive here", "伝票を押すと詳細が出ます": "Select a slip to see details", "さかのぼる": "Trace back",
    "先をたどる": "Trace forward", "何から作ったか（後方）": "Made from (backward)", "どこへ行ったか（前方）": "Went to (forward)",
    "受入": "Receipt", "着手・完了": "Start / complete", "検査・処置": "Inspect / disposition", "移動・外注": "Move / subcontract",
    "任意（控えとして残す）": "Optional (kept for reference)", "既存の指示番号（任意）": "External order no. (optional)",
    "作る製品を選んでください": "Select a product", "数量を入れると発行できます": "Enter a quantity to issue",
    "一覧ボタンを表示します": "List buttons shown", "一覧ボタンを隠します": "List buttons hidden",
    "使う装置をスキャンしてください": "Scan the equipment to use", "「開始」を押して着手します": "Press Start to begin",
    "作業が終わったら「完了入力」を押します": "When done, press Enter completion",
    "「再開」を押すと作業に戻ります": "Press Resume to continue", "出荷先・出荷番号": "Ship to / shipment no.",
    "工程グループの順": "Process group order", "工程グループの間の進み方（遷移ルール）": "Transitions between groups", "直す行を選ぶか、「新規」を押してください": "Select a row or press New",
    # 見た目のテーマ（設定画面）
    "見た目": "Appearance", "標準": "Standard", "SmartHR風": "SmartHR style", "SAP Fiori風": "SAP Fiori style",
    "状況": "Status", "すべて表示": "Show all", "件": "", "標準LT超過": "Over standard LT",
    "色・枠・ボタンの形（このブラウザに保存）": "Colors, borders and button shapes (saved in this browser)",
    # SmartCraft風（画面の組み方の文言）
    "SmartCraft風": "SmartCraft style",
    "開始する": "Start",
    "終了する": "Finish",
    "再開する": "Resume",
    "中断する": "Pause",
    "保留する": "Hold",
    "不良を記録": "Record defect",
    "作業": "Work",
    "未開始": "Not started",
    "中断中": "Paused",
    "着手できません": "Cannot start",
    "メニュー": "Menu",
    "その他": "Other",
    "指示": "Plan",
    "実績": "Record",
    "進捗": "Progress",
    "分析": "Analyze",
    "現品票をスキャンしてください。": "Scan the lot label.",
    "作業中・滞留のロット": "Lots in progress / stalled",
    "出来高を入力": "Enter output",
    "装置をスキャン": "Scan equipment",
    "開始待ち": "Waiting to start",
    "中断は作業中だけ": "Pause only while working",
    "保留中のロット": "Lot on hold",
    "なし": "None",
    "要確認": "Check",
    "デモ": "Demo",
    "作業中・滞留のロットはありません": "No lots in progress or stalled",
    "ロットを起こし、作り方を決める": "Issue lots and define how to make them",
    "現場で作業・品質・移動を記録する": "Record work, quality and moves",
    "どこに何がどれだけあるかを見る": "See what is where",
    "ロットの来歴と行き先を辿る": "Trace lot history",
}


def lang() -> str:
    return _LANG


def set_lang(l: str | None) -> None:
    """表示言語を変える（'ja' か 'en'。ほかは日本語）。区分値の表示名（codes.label）も合わせる。"""
    global _LANG
    _LANG = "en" if (l or "").lower().startswith("en") else "ja"
    codes.set_lang(_LANG)


def tr(s):
    """英語のとき、辞書にある文言を置き換える（完全一致。前後の空白は保つ）。"""
    if _LANG == "ja" or not isinstance(s, str) or not s:
        return s
    t = EN.get(s.strip())
    if t is None:
        return s
    return s.replace(s.strip(), t)
