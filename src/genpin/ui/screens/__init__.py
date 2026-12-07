"""画面モジュールの名前リスト。シェル（genpin.ui.app）がこれを importlib で読み込み、左ナビとルーティングを作る。

新しい画面は、モジュール名をこのリストに1行足す。
画面の一部を別のモジュールに分けたもの（zaiko_ukeharai＝在庫照会のタブ「受払」）は画面ではないのでリストに入れない。
読み込めないモジュール（未作成・例外）は飛ばしてブラウザのコンソールに記録する（1画面の不具合で全体を止めない）。

各モジュールが持つもの：ROUTE、TITLE、GROUP（実行／在庫・系譜／販売／マスタ／設計／設定。None ならナビに出さない）、ORDER、ICON、
`async def build(ctx, params) -> ft.Control`。任意で TERMINAL = True（現場端末の画面。本文を余白なしで全面に使う。左ナビの開閉はほかの画面と同じ）。
"""

SCREEN_MODULES = [
    "home",
    "seizou_shiji",
    "kanban",
    "genpinhyo_hakkou",
    "koutei_jisseki",
    "bunkatsu_tougou",
    "hinshitsu",
    "souchi",
    "zaiko_shoukai",
    "idou_shukka_ukeire",
    "souko",
    "juchu",
    "trace_shoukai",
    "master_sanshou",
    "kousei",
    "master_hoshu",
    "settei",
    "kanri",
    "docs_viewer",
    "shindan",          # 診断（開発用。ナビ・ホームには出さない。#/_shindan）
]

# 左ナビの見出しの並び
GROUPS = ["実行", "在庫・系譜", "販売", "マスタ", "設計", "設定"]

# SmartCraft風（theme.LAYOUT == "smartcraft"）の引き出しメニューとホームの段階。業務を「指示 → 実績 → 進捗 → 分析」の順に並べる
# （docs/ui-patterns/styles/S6_smartcraft.md）。(段階の名前, ひとこと, ルートの並び)。どの段階にも無い画面は「その他」に出す。
STAGES = [
    ("指示", "受注を受け、ロットを起こし、作り方を決める", ["/juchu", "/seizou-shiji", "/kanban", "/genpinhyo-hakkou", "/kousei", "/master", "/master-hoshu"]),
    ("実績", "現場で作業・品質・移動を記録する", ["/koutei-jisseki", "/bunkatsu-tougou", "/hinshitsu", "/souchi", "/idou", "/souko"]),
    ("進捗", "どこに何がどれだけあるかを見る", ["/zaiko"]),
    ("分析", "ロットの来歴と行き先を辿る", ["/trace"]),
]
