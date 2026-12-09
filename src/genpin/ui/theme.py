"""色・文字サイズ・余白の定数とテーマ（製造業向け SaaS 風の見た目。取り決めは docs/UI_GUIDELINES.md）。

テーマ：下の定数が「標準」。`apply("smarthr")` で SMARTHR の値に置き換わる（SmartHR デザインシステムに倣った配色。
参考は docs/ui-patterns/styles/S3_smarthr.md）。`apply("fiori")` で FIORI（SAP Fiori の Horizon テーマに
倣った配色）に置き換わり、LAYOUT="fiori" で画面の組み方（シェルバー・畳める左ナビ・ページ見出し・ランチパッド型のホーム・
フィルターバー）も変わる（参考は docs/ui-patterns/styles/S2_fiori.md）。`apply("smartcraft")` で SMARTCRAFT（製造現場向け
クラウド MES の公開画像に倣った配色）に置き換わり、LAYOUT="smartcraft" で画面の組み方（画面名を中央に置く青い帯・段階順の
引き出しメニュー・状態カードのホーム・要点の帯と斜めの大ボタンの作業画面）も変わる（参考は docs/ui-patterns/styles/S6_smartcraft.md）。部品は定数を呼び出しのたびに `T.XXX` で読むので、
apply の後に作った部品から新しい見た目になる（切り替えは app.switch_theme がシェルごと作り直す）。
既定引数・モジュールの読み込み時に定数の値を取り込まないこと（切り替えても古い色のまま残る）。

方針（標準）：淡い灰の地に白いカード、主操作色1色（PRIMARY）。赤＝止める異常、橙＝続けられる注意、緑＝照合済み・登録完了。
色付きの面はメッセージ面と状態バッジ（*_BG）だけ。左ナビは濃い地（NAV_*）。影はカードと主ボタンの弱いものだけ
（SHADOW_CARD／SHADOW_BTN）。角丸はボタン・入力 RADIUS（8）、カード RADIUS_CARD（12）。
"""
from __future__ import annotations

import flet as ft

FONT = "NotoSansJP"  # tools/build_web.py が FontManifest.json に同梱する
APP_NAME = "shopfloor-flet"

# ---- 色 ----
PRIMARY = "#0b6b73"        # 主操作色（主ボタン、選択中の棒、フォーカス）
PRIMARY_DARK = "#08545a"
PRIMARY_SOFT = "#e4f1f2"   # 主操作色の淡い面（アイコンの下地、選択中の項目）
PRIMARY_LIGHT = "#52b8bf"  # 濃い地の上の主操作色（左ナビの選択中）
TEXT = "#15232b"           # 本文
SUB = "#5a6a74"            # 補助（ラベル）
FAINT = "#8f9ca5"          # さらに薄い（無効の文字、空の値）
LINE = "#e1e6ea"           # 1px の罫線
LINE_STRONG = "#c4cdd3"
BG = "#f1f4f6"             # 地
SURFACE = "#ffffff"        # カード・本文領域
PANEL_BG = "#f7f9fa"       # 端末画面の左右の区画
HEAD_BG = "#f6f8f9"        # 表の見出し行
SELECTED_BG = "#e8f3f4"    # 選択中の行・項目
DISABLED_BG = "#e7ebee"    # 無効のボタン
DISABLED_SUB = None        # 押せないボタンの理由（ボタンの下の1行）の文字。None はボタンの文字（FAINT）と同じ
RED = "#b3261e"
RED_BG = "#fbe4e2"
ORANGE = "#a35a00"
ORANGE_BG = "#fcefdc"
GREEN = "#2e7d32"
GREEN_BG = "#e5f3e6"

# 左ナビ（濃い地）
NAV_BG = "#0f2328"
NAV_TEXT = "#bfccd0"
NAV_SUB = "#6f868c"
NAV_SEL_BG = "#1a3b41"
NAV_HOVER_BG = "#163035"
NAV_LINE = "#1f3a40"
NAV_SEL_TEXT = "#ffffff"   # 左ナビの選択中の文字
NAV_INK = "#ffffff,0.12"   # 左ナビの押したときの波紋
NAV_BORDER = None          # 左ナビの右の罫線（None なら引かない）

# 上部バーとアプリのマーク
TOPBAR_BG = "#ffffff"
TOPBAR_ACCENT = None       # 上部バーの上端の帯の色（None なら帯なし）
TOPBAR_ACCENT_W = 0
BRAND_GRAD = ("#12858e", "#08545a")   # アプリのマークのグラデーション（左上 → 右下）

# 部品の形の切り替え
CARD_LINE = LINE           # カードの罫線（None なら罫線なし・影だけ）
SECTION_BAR = True         # 見出しの左の主操作色の棒
BADGE_OUTLINE = False      # 状態の小札：False＝淡い面に色文字、True＝白地に色の枠と文字
BADGE_RADIUS = 6
DANGER_FILLED = False      # 危険なボタン：False＝赤の枠、True＝赤の塗りに白文字
TAB_SEL_TEXT = PRIMARY_DARK  # 選択中のタブの文字
HEAD_RADIUS = 8            # 表の見出し行の角丸
HEAD_LINE = None           # 表の見出し行の下の罫線（None なら引かない。引くときは HEAD_RADIUS=0：片側の枠と角丸は併用不可）
BTN_FG = None              # 枠ボタンの文字（None なら TEXT）
FIELD_LINE = None          # 入力欄の枠（None なら LINE_STRONG）
BADGE_LINE = False         # 状態の小札（淡い面）に色の枠も付ける
DANGER_TINT = False        # 危険なボタン：True＝淡い赤の面に赤文字（DANGER_FILLED より後に見る）
TILE_RADIUS = 12           # タイル（ランチパッド型のホーム）の角丸
BTN_RADIUS = None          # ボタンの角丸（None なら RADIUS。999 で丸型）
FIELD_RADIUS = None        # 入力欄の角丸（None なら RADIUS）

# 状態の帯（LAYOUT="smartcraft" の状態カードの見出し帯と斜めの大ボタン。標準でも意味は同じ色にしておく）
BAND_RUN = GREEN           # 稼働中・作業中
BAND_PAUSE = "#e0a800"     # 短い停止・中断中（地は黄、文字は BAND_PAUSE_TEXT）
BAND_PAUSE_TEXT = "#1c2326"
BAND_STOP = RED            # 長い停止・滞留
STOP_TINT = RED_BG         # 長い停止のカード本体の色づけ
BAND_INFO = PRIMARY        # 情報・未着手
START_BG = PRIMARY         # 斜めの大ボタン「開始する」「再開する」
FINISH_BG = PRIMARY_DARK   # 斜めの大ボタン「終了する」
SHELL_TEXT = "#ffffff"     # 色の付いた帯（LAYOUT="smartcraft" の上部バー・要点の帯）の文字
ENV_BG = "#ffc94d"         # 検証環境・デモの札

# 画面の組み方。"standard"＝上部バーにパンくず・左ナビは開くか隠すか・ホームはカードの一覧。
# "smartcraft"＝上部バーは主操作色の帯で画面名を中央に、常設の左ナビは無く業務を段階順に並べた引き出しメニュー、
# ホームは段階の入口と状態カード、工程実績入力は要点の帯＋斜めの大ボタン＋状態の作業カード、絞り込みは浮くラベルの欄。
# "fiori"＝シェルバー（ブランド・作業区の札・記号のボタン・利用者の丸）、左ナビは記号だけの細い列に畳める、
# 端末以外の画面は本文の上にページ見出し（パンくず＋大きな表題）、ホームはタイルを並べたランチパッド、
# 絞り込みはラベル付きのフィルターバー（C.filter_bar）。
LAYOUT = "standard"
NAV_RAIL_W = 64            # 畳んだ左ナビの幅（LAYOUT="fiori"）

# ---- 文字 ----
FS_BODY = 16
FS_SUB = 14
FS_SMALL = 13
FS_H2 = 20
FS_H1 = 24
FS_NO = 28        # 現品票番号
FS_QTY = 36       # 数量の入力値
FS_KEY = 28       # テンキー
FS_KPI = 34       # ホームの件数

# ---- 大きさ ----
RADIUS = 8        # ボタン・入力・小さな面
RADIUS_CARD = 12  # カード・ダイアログ
BTN_H_MAIN = 60   # 主ボタン
BTN_H = 52        # その他のボタン
ROW_H = 52        # 表・行リストの行
GAP = 10          # 押せる要素の間隔
PAD = 16
TOPBAR_H = 56
NAV_W = 232

# ---- 影 ----
SHADOW_CARD = [
    ft.BoxShadow(blur_radius=14, spread_radius=-2, color="#0f2a30,0.08", offset=ft.Offset(0, 4)),
    ft.BoxShadow(blur_radius=2, color="#0f2a30,0.06", offset=ft.Offset(0, 1)),
]
SHADOW_BTN = [ft.BoxShadow(blur_radius=10, spread_radius=-2, color="#0b6b73,0.28", offset=ft.Offset(0, 4))]
SHADOW_BAR = [ft.BoxShadow(blur_radius=6, color="#0f2a30,0.05", offset=ft.Offset(0, 1))]
SCROLL_SHADE = "#0f2a30,0.16"   # 横に送る表の右端の影（続きがあることの目印。透明からこの色へ）


def page_theme() -> ft.Theme:
    """ページのテーマ（NotoSansJP、主操作色）。"""
    return ft.Theme(
        font_family=FONT,
        color_scheme_seed=PRIMARY,
        color_scheme=ft.ColorScheme(primary=PRIMARY, on_primary=SURFACE, surface=SURFACE, on_surface=TEXT),
        use_material3=True,
    )


def card_style(*, padding: float | ft.Padding | None = 20) -> dict:
    """カード（白地・1pxの罫線・角丸 12・弱い影）の Container 引数。`ft.Container(x, **T.card_style())`。"""
    return dict(bgcolor=SURFACE, border=border_all(CARD_LINE) if CARD_LINE else None, border_radius=RADIUS_CARD,
                shadow=SHADOW_CARD, padding=padding)


# 罫線。color を省くと呼んだ時点のテーマの LINE（既定引数に LINE を入れるとテーマを切り替えても古い色になる）
def border_all(color: str | None = None, width: float = 1) -> ft.Border:
    return ft.Border.all(width, color or LINE)


def border_bottom(color: str | None = None, width: float = 1) -> ft.Border:
    return ft.Border.only(bottom=ft.BorderSide(width, color or LINE))


def border_right(color: str | None = None, width: float = 1) -> ft.Border:
    return ft.Border.only(right=ft.BorderSide(width, color or LINE))


def border_left(color: str | None = None, width: float = 1) -> ft.Border:
    return ft.Border.only(left=ft.BorderSide(width, color or LINE))


def border_top(color: str | None = None, width: float = 1) -> ft.Border:
    return ft.Border.only(top=ft.BorderSide(width, color or LINE))


# ---------------------------------------------------------------------------
# テーマ
# ---------------------------------------------------------------------------
# 標準：上で定義した大文字の定数すべて（apply("standard") で元に戻すための写し）
STANDARD: dict = {k: v for k, v in globals().items() if k.isupper() and not k.startswith("_")}

# SmartHR風：SmartHR デザインシステムの公式トークン（smarthr-ui の createColor / createRadius / defaultShadow）に倣う。
# 「公式」と書いたもの以外は、公式の色から作った淡い面・濃い色（このアプリの面の種類に公式の対応が無いもの）。
# 文字の大きさ・ボタンの高さ・行の高さは現場端末の決まり（docs/UI_GUIDELINES.md）なのでテーマで変えない。
_SHR_MAIN = "#0077c7"       # 公式 MAIN（主ボタン・リンク・フォーカス）
_SHR_BRAND = "#00c4cc"      # 公式 BRAND（SmartHR ブルー。上部バーの帯とアプリのマークだけに使う。白文字の地にはしない）
_SHR_BLACK = "#23221e"      # 公式 TEXT_BLACK（GREY_100）
SMARTHR: dict = dict(
    PRIMARY=_SHR_MAIN,
    PRIMARY_DARK="#00609f",          # MAIN を暗くしたもの（押したとき・選択中の文字）
    PRIMARY_SOFT="#e6f1f9",          # MAIN の淡い面
    PRIMARY_LIGHT=_SHR_MAIN,         # 左ナビ（白地）の選択中の記号
    TEXT=_SHR_BLACK,
    SUB="#706d65",                   # 公式 TEXT_GREY（GREY_65）
    FAINT="#c1bdb7",                 # 公式 TEXT_DISABLED（GREY_30）
    LINE="#d6d3d0",                  # 公式 BORDER（GREY_20）
    LINE_STRONG="#d6d3d0",           # 公式 BORDER（ボタン・入力の枠も同じ色）
    BG="#f8f7f6",                    # 公式 BACKGROUND（GREY_5）
    SURFACE="#ffffff",
    PANEL_BG="#f8f7f6",              # 公式 COLUMN（GREY_5）
    HEAD_BG="#edebe8",               # 公式 HEAD（GREY_9）
    SELECTED_BG="#e6f1f9",
    DISABLED_BG="#edebe8",
    RED="#e01e5a",                   # 公式 DANGER
    RED_BG="#fdecf1",
    ORANGE="#a35a00",                # 注意の文字（公式の WARNING_YELLOW #ffcc17 は白地の文字に使えないため濃い橙）
    ORANGE_BG="#fff6d6",             # WARNING_YELLOW の淡い面
    GREEN="#0f7f85",                 # 公式 GREEN_100
    GREEN_BG="#e4f2f3",
    NAV_BG="#ffffff",
    NAV_TEXT=_SHR_BLACK,
    NAV_SUB="#706d65",
    NAV_SEL_BG="#e6f1f9",
    NAV_HOVER_BG="#f2f1f0",          # 公式 OVER_BACKGROUND（GREY_7）
    NAV_LINE="#d6d3d0",
    NAV_SEL_TEXT="#00609f",
    NAV_INK="#030302,0.06",
    NAV_BORDER="#d6d3d0",
    TOPBAR_BG="#ffffff",
    TOPBAR_ACCENT=_SHR_BRAND,        # smarthr-ui の Header（白地の版）：上端 6px のブランド色の帯＋下の罫線
    TOPBAR_ACCENT_W=6,
    TOPBAR_H=62,
    BRAND_GRAD=(_SHR_BRAND, _SHR_BRAND),
    RADIUS=6,                        # 公式 radius m
    RADIUS_CARD=8,                   # 公式 radius l
    CARD_LINE=None,                  # 公式 Base：罫線なし・影 BASE だけ
    SECTION_BAR=False,
    BADGE_OUTLINE=True,              # 公式 StatusLabel：白地に色の枠と太字
    BADGE_RADIUS=0,
    DANGER_FILLED=True,              # 公式 Button danger：赤の塗りに白文字
    TAB_SEL_TEXT=_SHR_BLACK,         # 公式 TabItem：選択中は黒の太字＋主操作色の下線
    HEAD_RADIUS=0,
    SHADOW_CARD=[ft.BoxShadow(blur_radius=4, color="#030302,0.15")],                       # 公式 BASE
    SHADOW_BTN=None,                                                                       # 公式のボタンは影なし
    SHADOW_BAR=[ft.BoxShadow(blur_radius=2, color="#030302,0.3", offset=ft.Offset(0, 1))],  # 公式 LAYER1
    SCROLL_SHADE="#030302,0.15",
    BAND_RUN="#0f7f85", BAND_STOP="#e01e5a", STOP_TINT="#fdecf1", BAND_INFO=_SHR_MAIN, START_BG=_SHR_MAIN,
    FINISH_BG="#00609f",
    DISABLED_SUB=None,               # 標準と同じ（ボタンの文字の色）
)

# SAP Fiori風：SAP Fiori の Horizon テーマ（Morning Horizon）の公開トークンに倣う
# （@sap-theming/theming-base-content 11.36.5 の content/Base/baseLib/sap_horizon/css_variables.css。右の名前はその変数）。
# 「公式」と書いたもの以外は公式の色から作った値。色だけでなく LAYOUT="fiori" で画面の組み方も変える（app.Shell・home・
# components.filter_bar）。参考は docs/ui-patterns/styles/S2_fiori.md（このリポジトリの決まりが優先）。
# SAP のロゴ・72 フォント・SAP アイコンは使わない（ブランドの記号はこのアプリのもの、文字は NotoSansJP、記号は Material）。
_FIO_BRAND = "#0070f2"      # 公式 sapBrandColor（強調ボタン sapButton_Emphasized_Background も同じ）
_FIO_HIGHLIGHT = "#0064d9"  # 公式 sapHighlightColor（リンク・枠ボタンの文字・選択中の表示）
_FIO_TEXT = "#131e29"       # 公式 sapTextColor
FIORI: dict = dict(
    PRIMARY=_FIO_BRAND,
    PRIMARY_DARK=_FIO_HIGHLIGHT,
    PRIMARY_SOFT="#ebf8ff",          # 公式 sapList_SelectionBackgroundColor
    PRIMARY_LIGHT=_FIO_HIGHLIGHT,
    TEXT=_FIO_TEXT,
    SUB="#556b82",                   # 公式 sapContent_LabelColor
    FAINT="#758ca4",                 # 公式 sapContent_NonInteractiveIconColor
    LINE="#e5e5e5",                  # 公式 sapList_BorderColor
    LINE_STRONG="#bcc3ca",           # 公式 sapButton_BorderColor
    BG="#f5f6f7",                    # 公式 sapBackgroundColor
    SURFACE="#ffffff",
    PANEL_BG="#f5f6f7",
    HEAD_BG="#ffffff",               # 公式 sapList_HeaderBackground
    HEAD_LINE="#a8b2bd",             # 公式 sapList_HeaderBorderColor
    SELECTED_BG="#ebf8ff",           # 公式 sapList_SelectionBackgroundColor
    DISABLED_BG="#eaecee",           # 公式 sapList_Hover_Background／sapField_ReadOnly_Background
    RED="#aa0808",                   # 公式 sapNegativeColor
    RED_BG="#ffeaf4",                # 公式 sapErrorBackground
    ORANGE="#b44f00",                # 公式 sapCriticalTextColor
    ORANGE_BG="#fff8d6",             # 公式 sapWarningBackground
    GREEN="#256f3a",                 # 公式 sapPositiveColor
    GREEN_BG="#f5fae5",              # 公式 sapSuccessBackground
    NAV_BG="#ffffff",                # 公式 sapShell_Navigation_Background
    NAV_TEXT=_FIO_TEXT,              # 公式 sapShell_Navigation_TextColor
    NAV_SUB="#556b82",
    NAV_SEL_BG="#ebf8ff",
    NAV_HOVER_BG="#eaecee",
    NAV_LINE="#d9d9d9",
    NAV_SEL_TEXT=_FIO_HIGHLIGHT,     # 公式 sapShell_Navigation_Selected_TextColor
    NAV_INK="#131e29,0.06",
    NAV_BORDER="#d9d9d9",            # 公式 sapShell_BorderColor
    NAV_W=256,                       # side navigation の幅 16rem
    TOPBAR_BG="#ffffff",             # 公式 sapShellColor
    TOPBAR_H=52,                     # シェルバーの高さ 3.25rem
    BRAND_GRAD=(_FIO_BRAND, _FIO_HIGHLIGHT),
    RADIUS=8,                        # 公式 sapButton_BorderCornerRadius
    RADIUS_CARD=12,                  # 公式 sapElement_BorderCornerRadius
    TILE_RADIUS=16,                  # 公式 sapTile_BorderCornerRadius
    CARD_LINE=None,                  # カード・タイルは罫線なし・影 Shadow0
    SECTION_BAR=False,
    BADGE_OUTLINE=False,
    BADGE_LINE=True,                 # Tag：淡い面＋色の枠＋色の文字
    BADGE_RADIUS=4,
    DANGER_FILLED=False,
    DANGER_TINT=True,                # 公式 sapButton_Reject_*：淡い赤の面・赤の文字
    BTN_FG=_FIO_HIGHLIGHT,           # 公式 sapButton_TextColor（枠ボタンの文字は青）
    FIELD_LINE="#556b81",            # 公式 sapField_BorderColor
    TAB_SEL_TEXT=_FIO_HIGHLIGHT,     # 公式 sapTab_Selected_TextColor
    HEAD_RADIUS=0,
    LAYOUT="fiori",
    SHADOW_CARD=[ft.BoxShadow(blur_radius=2, color="#223548,0.2"),                               # 公式 Shadow0
                 ft.BoxShadow(blur_radius=4, color="#223548,0.2", offset=ft.Offset(0, 2))],
    SHADOW_BTN=None,                                                                             # 公式のボタンは影なし
    SHADOW_BAR=[ft.BoxShadow(blur_radius=2, color="#223548,0.05", offset=ft.Offset(0, 2))],     # 公式 HeaderShadow
    SCROLL_SHADE="#223548,0.16",
    BAND_RUN="#256f3a", BAND_STOP="#aa0808", STOP_TINT="#ffeaf4", BAND_INFO=_FIO_BRAND, START_BG=_FIO_BRAND,
    FINISH_BG=_FIO_HIGHLIGHT,
    DISABLED_SUB=None,               # 標準と同じ（ボタンの文字の色）
)

# SmartCraft風：製造現場向けクラウド MES の考え方と公開画像に倣ったスタイル（docs/ui-patterns/styles/S6_smartcraft.md の
# トークン。参考画像の色は対比が足りないため、色相を保って濃くした値）。製品のロゴ・製品名は出さない。
# 色だけでなく LAYOUT="smartcraft" で画面の組み方も変える（app.Shell・home・koutei_jisseki・components の「SmartCraft の型」）。
_SC_PRIMARY = "#0d72d2"     # --c-primary（主ボタン・ヘッダーの帯・要点の帯）
_SC_HOVER = "#0a5dad"       # --c-primary-hover（地の上の文字リンク・選択中の文字）
_SC_TEXT = "#1f2933"        # --c-text
SMARTCRAFT: dict = dict(
    PRIMARY=_SC_PRIMARY,
    PRIMARY_DARK=_SC_HOVER,
    PRIMARY_SOFT="#e3f0fd",          # --c-selected / --c-info-bg
    PRIMARY_LIGHT=_SC_HOVER,
    TEXT=_SC_TEXT,
    SUB="#5a6675",                   # --c-text-subtle
    FAINT="#8a96a4",
    LINE="#d5dce5",                  # --c-border
    LINE_STRONG="#b9c3cf",
    FIELD_LINE="#7a8899",            # --c-field-border
    BG="#eef2f7",                    # --c-bg（淡い青灰）
    SURFACE="#ffffff",
    PANEL_BG="#f3f6fa",              # --c-surface-subtle
    HEAD_BG="#ffffff",
    HEAD_LINE="#d5dce5",             # 表は縦罫なし・横罫だけ
    SELECTED_BG="#e3f0fd",
    DISABLED_BG="#e4e9ef",
    DISABLED_SUB="#5a6675",          # --c-text-subtle（押せない理由。灰色の地 #e4e9ef の上で 5:1）
    RED="#c23f15",                   # --c-danger
    RED_BG="#fcede6",                # --c-danger-bg（「中断する」「保留する」の丸ボタンの地）
    ORANGE="#8a6300",                # --c-warning
    ORANGE_BG="#fff4d1",
    GREEN="#0b7a20",                 # --c-success
    GREEN_BG="#e6f4e8",
    NAV_BG="#ffffff",                # 引き出しメニュー
    NAV_TEXT=_SC_TEXT,
    NAV_SUB="#5a6675",
    NAV_SEL_BG="#e3f0fd",
    NAV_HOVER_BG="#f3f6fa",
    NAV_LINE="#d5dce5",
    NAV_SEL_TEXT=_SC_HOVER,          # --c-nav-selected-text
    NAV_INK="#1f2933,0.06",
    NAV_W=300,
    TOPBAR_BG=_SC_PRIMARY,           # --c-shell-bg
    TOPBAR_H=56,
    BRAND_GRAD=("#ffffff", "#ffffff"),
    RADIUS=8,
    RADIUS_CARD=12,
    BTN_RADIUS=999,                  # ボタン・バッジは丸型
    FIELD_RADIUS=6,
    CARD_LINE=None,                  # カードは罫線なし・柔らかい二重の影
    SECTION_BAR=False,
    BADGE_RADIUS=999,
    DANGER_TINT=True,                # 淡いオレンジ地にオレンジ赤の文字（「中断する」と同じ形）
    BTN_FG=_SC_HOVER,
    TAB_SEL_TEXT=_SC_HOVER,
    HEAD_RADIUS=0,
    BAND_RUN="#007f14",              # --c-band-run（稼働中）
    BAND_PAUSE="#f2c200",            # --c-band-pause（短い停止。文字は黒）
    BAND_PAUSE_TEXT="#1c2326",
    BAND_STOP="#cd4a1e",             # --c-band-stop（長い停止）
    STOP_TINT="#fbe3da",             # --c-stop-tint
    BAND_INFO=_SC_PRIMARY,
    START_BG="#1499b9",              # --c-start（24px 以上の太字で 3:1）
    FINISH_BG="#0e3d78",             # --c-finish
    SHELL_TEXT="#ffffff",
    ENV_BG="#ffc94d",                # --c-env-bg
    LAYOUT="smartcraft",
    SHADOW_CARD=[ft.BoxShadow(blur_radius=14, color="#192d50,0.08", offset=ft.Offset(0, 4)),
                 ft.BoxShadow(blur_radius=1, color="#192d50,0.10")],
    SHADOW_BTN=[ft.BoxShadow(blur_radius=6, color="#0d72d2,0.25", offset=ft.Offset(0, 2))],
    SHADOW_BAR=[ft.BoxShadow(blur_radius=6, color="#192d50,0.18", offset=ft.Offset(0, 2))],
    SCROLL_SHADE="#192d50,0.14",
)

THEMES: dict[str, dict] = {"standard": {}, "smarthr": SMARTHR, "fiori": FIORI, "smartcraft": SMARTCRAFT}
THEME_NAMES: dict[str, str] = {"standard": "標準", "smarthr": "SmartHR風", "fiori": "SAP Fiori風",
                               "smartcraft": "SmartCraft風"}
DEFAULT_THEME = "standard"
current = DEFAULT_THEME


def apply(name: str | None) -> str:
    """テーマを切り替える（このモジュールの定数を書き換える）。知らない名前は標準。戻り値は適用した名前。

    すでに作った部品の色は変わらない。画面はシェルごと作り直す（genpin.ui.app.switch_theme）。"""
    global current
    name = name if name in THEMES else DEFAULT_THEME
    g = globals()
    g.update(STANDARD)
    g.update(THEMES[name])
    current = name
    return name
