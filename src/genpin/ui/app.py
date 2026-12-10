"""起動とシェル（上部バー＋左ナビ＋本文）、ハッシュルーティング。

起動の流れ：DB を開く（genpin.db.open_database）→ migrate.ensure_schema（初回はスキーマとサンプルデータ投入。
サンプルの日付は今日に合わせて整数の週だけずらす〈DESIGN_NOTES 208〉。「初期データを準備しています」を表示）→ 既定の利用者（高橋、作業区 PL1）→ シェルを組み、今のルートの画面を出す。

ルート：`#/koutei-jisseki?no=JP1-0004821802` → 画面モジュールの ROUTE と一致するものの build(ctx, {'no': ...})。
ROUTE と完全一致が無ければ前方一致（ROUTE + "/..."）を探し、残りを params['_path'] に入れる。どれにも当たらなければホーム。
"""
from __future__ import annotations

import asyncio
import importlib
import sys
import time
import traceback
from urllib.parse import parse_qsl, urlencode

import flet as ft

from . import components as C
from . import theme as T
from .context import AppContext, log
from .screens import GROUPS, SCREEN_MODULES, STAGES

DEFAULT_LOGIN = "takahashi"
DEFAULT_SAGYOUKU = "PL1"
DB_DATA_DIR = "idb://genpin"
THEME_PREF_KEY = "genpin_ui_theme"   # 見た目のテーマ（SharedPreferences＝ブラウザの localStorage。index.html のローダーも読む）
NAV_AUTO_W = 1180   # これより狭い画面では左ナビを畳んで始める


def load_screens() -> list:
    mods = []
    for name in SCREEN_MODULES:
        try:
            m = importlib.import_module(f"genpin.ui.screens.{name}")
            if not hasattr(m, "ROUTE") or not hasattr(m, "build"):
                raise AttributeError("ROUTE または build がありません")
            mods.append(m)
        except Exception as ex:  # noqa: BLE001
            log("screen-skip", name, f"{type(ex).__name__}: {ex}")
    return mods


def split_route(route: str) -> tuple[str, dict]:
    route = route or "/"
    if route.startswith("#"):
        route = route[1:]
    path, _, q = route.partition("?")
    if not path.startswith("/"):
        path = "/" + path
    return path, dict(parse_qsl(q))


def versions(db) -> dict:
    v = {"flet": "?", "pyodide": "-", "python": sys.version.split()[0], "pglite": "?", "postgres": "?"}
    try:
        import flet.version as fv

        v["flet"] = fv.flet_version
    except Exception:  # noqa: BLE001
        pass
    if sys.platform == "emscripten":
        try:
            import pyodide  # type: ignore

            v["pyodide"] = pyodide.__version__
        except Exception:  # noqa: BLE001
            pass
    info = (getattr(db, "info", None) or {}).get("version") or ""
    # 例 "PostgreSQL 19.0 (PGlite 0.6.0) on wasm32-unknown-emscripten ..."
    if "PGlite" in info:
        v["pglite"] = info.split("PGlite", 1)[1].split(")", 1)[0].strip()
    if info.startswith("PostgreSQL"):
        v["postgres"] = info.split()[1]
    return v


def brand_mark(size: float = 32) -> ft.Container:
    """アプリのマーク（テーマの BRAND_GRAD の角丸四角に工場の記号）。上部バーと起動画面で使う。"""
    return ft.Container(
        ft.Icon(ft.Icons.FACTORY, size=round(size * 0.56), color="#ffffff"), width=size, height=size,
        border_radius=round(size * 0.25), alignment=ft.Alignment.CENTER,
        gradient=ft.LinearGradient(begin=ft.Alignment.TOP_LEFT, end=ft.Alignment.BOTTOM_RIGHT,
                                   colors=list(T.BRAND_GRAD)))


class Shell:
    def __init__(self, page: ft.Page, ctx: AppContext):
        self.page = page
        self.ctx = ctx
        self.screens = load_screens()
        ctx.screens = self.screens
        # 左ナビ：幅が NAV_AUTO_W 未満（960・1024 幅の端末）では最初から畳む（本文の表が詰まって崩れるため）。
        # 利用者がメニューで開閉したら、それ以後はその選択を優先する。
        self.nav_user_set = False
        self.nav_pref = (page.width or 1280) >= NAV_AUTO_W   # 現場端末以外の画面での開閉
        self.nav_open = self.nav_pref
        self.current = None
        self.render_seq = 0
        self.kiroku_routes: list[str] = []   # URL に残しただけで作り直さないルート（通知が来るまで。続けて記録しても取りこぼさない）
        self.leave_ok_route: str | None = None   # 離れる前の確認を済ませて移るルート（その通知では問い合わせ直さない）
        self.leave_q: dict | None = None   # ブラウザの戻るなどで破棄の確認を出している間 {'r': 最後に来たルート}
        self.url_now = ""                  # 最後に通知が来たルート（URL）
        self.shown_route: str = page.route or ""   # 今の画面が出している URL（ブラウザの戻るを取り消すときに戻す先）
        # 画面の組み方（theme.LAYOUT）。テーマを切り替えるとシェルごと作り直すので、ここで決めてよい
        self.fiori = T.LAYOUT == "fiori"
        self.smartcraft = T.LAYOUT == "smartcraft"
        self.crumb_group = C.txt("", T.FS_SUB, color=T.SUB)
        self.crumb_sep = ft.Icon(ft.Icons.CHEVRON_RIGHT, size=18, color=T.FAINT)
        self.title_text = C.txt("", T.FS_BODY + 1, bold=True)
        self.user_area = ft.Container(on_click=lambda e: C.spawn(self.open_user_dialog), ink=True,
                                      border_radius=T.RADIUS, padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                                      key="user_area")
        self.nav = ft.Container(width=T.NAV_W, bgcolor=T.NAV_BG, padding=ft.Padding.only(top=10, bottom=10),
                                border=T.border_right(T.NAV_BORDER) if T.NAV_BORDER else None)
        self.body = ft.Container(expand=True, bgcolor=T.BG)
        self.annai_holder = ft.Container(self.annai_button())
        if self.fiori or self.smartcraft:
            self._build_fiori() if self.fiori else self._build_smartcraft()
            ctx._navigate = self._navigate
            ctx._on_user_changed = self.on_user_changed
            return
        brand =ft.Container(
            ft.Row([brand_mark(30), C.txt(T.APP_NAME, T.FS_H2 - 2, bold=True)], spacing=10, tight=True),
            on_click=lambda e: self.ctx.navigate("/"), key="app_name", border_radius=T.RADIUS,
            padding=ft.Padding.symmetric(horizontal=6, vertical=4))
        # 画面名は残りの幅に収め、入らなければ末尾を「…」にする（960 幅で長い画面名が右の利用者を押し出さないように）
        self.title_text.max_lines = 1
        self.title_text.overflow = ft.TextOverflow.ELLIPSIS
        self.title_text.expand = True
        self.crumb_group.no_wrap = True
        topbar = ft.Container(
            ft.Row([
                C.icon_button(ft.Icons.MENU, self.toggle_nav, tooltip="メニュー", key="nav_toggle", color=T.SUB),
                brand,
                ft.Container(width=1, height=24, bgcolor=T.LINE, margin=ft.Margin.symmetric(horizontal=6)),
                ft.Container(ft.Row([self.crumb_group, self.crumb_sep, self.title_text], spacing=4,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER), expand=True, key="crumb"),
                self.annai_holder,
                C.button("使い方", self.open_help, kind="text", icon=ft.Icons.HELP_OUTLINE, height=40, size=T.FS_SUB + 1,
                         key="help_btn", tooltip="この画面の使い方"),
                ft.Container(width=1, height=24, bgcolor=T.LINE, margin=ft.Margin.symmetric(horizontal=2)),
                self.user_area,
            ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            height=T.TOPBAR_H, bgcolor=T.TOPBAR_BG, shadow=T.SHADOW_BAR,
            border=ft.Border.only(top=ft.BorderSide(T.TOPBAR_ACCENT_W, T.TOPBAR_ACCENT), bottom=ft.BorderSide(1, T.LINE))
            if T.TOPBAR_ACCENT else T.border_bottom(),
            padding=ft.Padding.only(left=8, right=12))
        self.root = ft.Column([topbar, ft.Row([self.nav, self.body], spacing=0, expand=True,
                                              vertical_alignment=ft.CrossAxisAlignment.STRETCH)],
                              spacing=0, expand=True)
        ctx._navigate = self._navigate
        ctx._on_user_changed = self.on_user_changed

    # ---- SAP Fiori風の組み方（theme.LAYOUT == "fiori"。docs/ui-patterns/styles/S2_fiori.md） ----
    def _build_fiori(self):
        """シェルバー（メニュー・ブランド・端末画面の表題｜作業区の札・案内・使い方・利用者の丸）＋左ナビ＋
        ページ見出し（パンくずと表題。端末とホーム以外）＋本文。左ナビは閉じても消さず、記号だけの細い列に畳む。"""
        self.nav.padding = ft.Padding.only(top=8, bottom=8)
        self.nav.visible = True
        self.shell_title = C.txt("", T.FS_BODY, color=T.SUB, no_wrap=True)
        brand = ft.Container(
            ft.Row([brand_mark(28), C.txt(T.APP_NAME, T.FS_BODY + 1, bold=True, no_wrap=True)], spacing=10, tight=True),
            on_click=lambda e: self.ctx.navigate("/"), key="app_name", border_radius=T.RADIUS,
            padding=ft.Padding.symmetric(horizontal=6, vertical=4))
        self.help_holder = C.icon_button(ft.Icons.HELP_OUTLINE, self.open_help, tooltip="この画面の使い方", size=22,
                                         color=T.TEXT, box=40, key="help_btn")
        topbar = ft.Container(
            ft.Row([
                C.icon_button(ft.Icons.MENU, self.toggle_nav, tooltip="メニュー", key="nav_toggle", color=T.TEXT,
                              size=22, box=40),
                brand,
                self.shell_title,
                ft.Container(expand=True),
                self.user_area,
                self.annai_holder,
                self.help_holder,
            ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            height=T.TOPBAR_H, bgcolor=T.TOPBAR_BG, shadow=T.SHADOW_BAR, border=T.border_bottom(T.NAV_LINE),
            padding=ft.Padding.only(left=8, right=12))
        home_link = ft.Container(C.txt("ホーム", T.FS_SUB, color=T.PRIMARY_DARK), on_click=lambda e: self.ctx.navigate("/"),
                                 key="crumb_home", border_radius=4, padding=ft.Padding.symmetric(horizontal=2))
        self.crumb_sep.size = 16
        self.title_text.size = T.FS_H1
        self.page_head = ft.Container(
            ft.Column([ft.Row([home_link, ft.Icon(ft.Icons.CHEVRON_RIGHT, size=16, color=T.FAINT), self.crumb_group],
                              spacing=4, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                       self.title_text], spacing=2, tight=True),
            bgcolor=T.SURFACE, border=T.border_bottom(T.NAV_LINE), padding=ft.Padding.only(left=24, right=24, top=10, bottom=12))
        main = ft.Column([self.page_head, self.body], spacing=0, expand=True,
                         horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.root = ft.Column([topbar, ft.Row([self.nav, main], spacing=0, expand=True,
                                              vertical_alignment=ft.CrossAxisAlignment.STRETCH)],
                              spacing=0, expand=True)

    def _fiori_user_area(self) -> ft.Control:
        """シェルバーの右：作業区の札（このアプリ全体に効く文脈）と利用者の丸（押すと切替ダイアログ）。"""
        u = self.ctx.user
        name = u.get("user_mei", "") or ""
        tag = ft.Container(
            ft.Row([ft.Icon(ft.Icons.PLACE_OUTLINED, size=16, color=T.PRIMARY_DARK),
                    C.txt(f"{u.get('sagyouku_cd', '')} {u.get('sagyouku_mei', '')}", T.FS_SUB, bold=True,
                          color=T.PRIMARY_DARK, no_wrap=True),
                    C.txt(u.get("kyoten_mei", ""), T.FS_SMALL - 1, color=T.SUB, no_wrap=True)],
                   spacing=6, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            bgcolor=T.PRIMARY_SOFT, border=T.border_all(f"{T.PRIMARY},0.3"), border_radius=4,
            padding=ft.Padding.symmetric(horizontal=8, vertical=3))
        avatar = ft.Container(C.txt(name[:1], T.FS_SUB, bold=True, color=T.PRIMARY_DARK), width=34, height=34,
                              border_radius=17, bgcolor=T.SURFACE, border=T.border_all(T.PRIMARY, 1.5),
                              alignment=ft.Alignment.CENTER, tooltip=name)
        return ft.Row([tag, C.txt(name, T.FS_SUB, no_wrap=True), avatar], spacing=10, tight=True,
                      vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _build_fiori_nav(self, path: str):
        """左ナビ（SAP Fiori の side navigation）。先頭はホーム、見出しごとの項目、設定の見出しは下の固定欄。
        開いているときは記号＋名前、畳んだときは記号だけ（名前は tooltip）。"""
        wide = self.nav_open

        def item(m):
            sel = m.ROUTE == path
            icon = ft.Icon(getattr(m, "ICON", ft.Icons.CIRCLE_OUTLINED), size=20,
                           color=T.NAV_SEL_TEXT if sel else T.NAV_TEXT)
            row = (ft.Row([icon, C.txt(m.TITLE, T.FS_SUB + 1, bold=sel, color=T.NAV_SEL_TEXT if sel else T.NAV_TEXT,
                                       expand=True, max_lines=1)], spacing=12)
                   if wide else ft.Row([icon], alignment=ft.MainAxisAlignment.CENTER))
            return ft.Container(
                row, height=44, padding=ft.Padding.only(left=12, right=8) if wide else None,
                margin=ft.Margin.symmetric(horizontal=8, vertical=1), border_radius=T.RADIUS,
                bgcolor=T.NAV_SEL_BG if sel else None, tooltip=None if wide else m.TITLE,
                on_click=lambda e, r=m.ROUTE: self.ctx.navigate(r), ink=True, ink_color=T.NAV_INK,
                key=f"nav_{m.__name__.rsplit('.', 1)[-1]}")

        def divider():
            return ft.Container(height=1, bgcolor=T.NAV_LINE, margin=ft.Margin.symmetric(horizontal=12, vertical=6))

        main: list[ft.Control] = []
        foot: list[ft.Control] = []
        home = next((m for m in self.screens if m.ROUTE == "/"), None)
        if home:
            main.append(item(home))
        for g in GROUPS + sorted({getattr(m, "GROUP", None) for m in self.screens} - set(GROUPS) - {None}):
            ms = sorted([m for m in self.screens if getattr(m, "GROUP", None) == g and m.ROUTE != "/"
                         and self.ctx.can_open(m)], key=lambda m: getattr(m, "ORDER", 100))
            if not ms:
                continue
            if g == "設定":   # 固定の下の欄（スクロールしても見える）
                foot.extend(item(m) for m in ms)
                continue
            main.append(ft.Container(C.txt(g, T.FS_SMALL - 1, color=T.NAV_SUB, bold=True, no_wrap=True),
                                     padding=ft.Padding.only(left=20, top=14, bottom=4)) if wide else divider())
            main.extend(item(m) for m in ms)
        col: list[ft.Control] = [ft.Column(main, spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)]
        if foot:
            col += [divider(), *foot]
        self.nav.content = ft.Column(col, spacing=0, expand=True)
        self.nav.width = T.NAV_W if wide else T.NAV_RAIL_W
        # 現場端末の画面は本文の幅がいる（横 960 で表が崩れる）ので、畳んだときは記号の列も出さない
        self.nav.visible = wide or not getattr(self.current, "TERMINAL", False)

    # ---- SmartCraft風の組み方（theme.LAYOUT == "smartcraft"。docs/ui-patterns/styles/S6_smartcraft.md） ----
    def _build_smartcraft(self):
        """主操作色の帯（左にメニュー・マーク・デモの札、中央に画面名、右に作業区・利用者・案内・使い方）＋本文。
        常設の左ナビは置かず、メニューで本文の上に引き出す（業務を「指示 → 実績 → 進捗 → 分析」の段階順に並べる）。"""
        self.nav_open = False   # 引き出しは閉じて始める（nav_pref はほかのテーマへ戻すときのために残す）
        self.nav.width = T.NAV_W
        self.nav.padding = ft.Padding.only(top=8, bottom=8)
        self.nav.border = None
        self.nav.shadow = [ft.BoxShadow(blur_radius=24, color="#0f1d2e,0.28", offset=ft.Offset(4, 0))]
        self.nav.left, self.nav.top, self.nav.bottom = 0, 0, 0
        self.title_text.size = T.FS_H2 - 1
        self.title_text.color = T.SHELL_TEXT
        self.title_text.no_wrap = True
        mark = ft.Container(ft.Icon(ft.Icons.FACTORY, size=18, color=T.PRIMARY), width=30, height=30, border_radius=8,
                            bgcolor="#ffffff", alignment=ft.Alignment.CENTER)
        brand = ft.Container(
            ft.Row([mark, C.txt(T.APP_NAME, T.FS_SUB + 1, bold=True, color=T.SHELL_TEXT, no_wrap=True)], spacing=8,
                   tight=True),
            on_click=lambda e: self.ctx.navigate("/"), key="app_name", border_radius=T.RADIUS,
            padding=ft.Padding.symmetric(horizontal=6, vertical=4))
        self.env_holder = ft.Container()
        self.help_holder = C.icon_button(ft.Icons.HELP_OUTLINE, self.open_help, tooltip="この画面の使い方", size=22,
                                         color=T.SHELL_TEXT, box=40, key="help_btn")
        left = ft.Row([C.icon_button(ft.Icons.MENU, self.toggle_nav, tooltip="メニュー", key="nav_toggle",
                                     color=T.SHELL_TEXT, size=24, box=42), brand, self.env_holder],
                      spacing=6, expand=1, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        right = ft.Row([self.user_area, self.annai_holder, self.help_holder], spacing=4, expand=1,
                       alignment=ft.MainAxisAlignment.END, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        topbar = ft.Container(
            ft.Row([left, self.title_text, right], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            height=T.TOPBAR_H, bgcolor=T.TOPBAR_BG, shadow=T.SHADOW_BAR, padding=ft.Padding.only(left=8, right=12))
        self.scrim = ft.Container(bgcolor="#0f1d2e,0.35", left=0, top=0, right=0, bottom=0, visible=False,
                                  on_click=lambda e: self.close_drawer(), key="nav_scrim")
        self.body.left, self.body.top, self.body.right, self.body.bottom = 0, 0, 0, 0
        self.root = ft.Column([topbar, ft.Stack([self.body, self.scrim, self.nav], expand=True)],
                              spacing=0, expand=True)

    def _sc_user_area(self) -> ft.Control:
        """帯の右：作業区と拠点、利用者の丸と名前（押すと切替ダイアログ）。"""
        u = self.ctx.user
        name = u.get("user_mei", "") or ""
        fg = T.SHELL_TEXT
        avatar = ft.Container(C.txt(name[:1], T.FS_SUB, bold=True, color=T.PRIMARY), width=30, height=30,
                              border_radius=15, bgcolor="#ffffff", alignment=ft.Alignment.CENTER)
        return ft.Row([
            ft.Icon(ft.Icons.PLACE_OUTLINED, size=18, color=fg),
            ft.Column([C.txt(f"{u.get('sagyouku_cd', '')} {u.get('sagyouku_mei', '')}", T.FS_SUB, bold=True, color=fg,
                             no_wrap=True),
                       C.txt(u.get("kyoten_mei", ""), T.FS_SMALL - 2, color=f"{fg},0.85", no_wrap=True)],
                      spacing=0, tight=True),
            ft.Container(width=1, height=26, bgcolor=f"{fg},0.35", margin=ft.Margin.symmetric(horizontal=4)),
            avatar, C.txt(name, T.FS_SUB, bold=True, color=fg, no_wrap=True),
            ft.Icon(ft.Icons.EXPAND_MORE, size=20, color=fg),
        ], spacing=8, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _build_sc_nav(self, path: str):
        """引き出しメニュー：見出し「メニュー」と閉じる、ホーム、段階（1 指示／2 実績／3 進捗／4 分析）ごとの画面、
        どの段階にも無い画面（設定・管理・設計情報など）は下の「その他」。"""
        def item(m):
            sel = m.ROUTE == path
            return ft.Container(
                ft.Row([ft.Icon(getattr(m, "ICON", ft.Icons.CIRCLE_OUTLINED), size=20,
                                color=T.NAV_SEL_TEXT if sel else T.SUB),
                        C.txt(m.TITLE, T.FS_SUB + 1, bold=sel, color=T.NAV_SEL_TEXT if sel else T.NAV_TEXT, expand=True,
                              max_lines=1)], spacing=12),
                height=44, padding=ft.Padding.only(left=14, right=10), margin=ft.Margin.symmetric(horizontal=10, vertical=1),
                border_radius=999, bgcolor=T.NAV_SEL_BG if sel else None,
                on_click=lambda e, r=m.ROUTE: self.ctx.navigate(r), ink=True, ink_color=T.NAV_INK,
                key=f"nav_{m.__name__.rsplit('.', 1)[-1]}")

        def head(no: str | None, title: str, sub: str = ""):
            lead = (ft.Container(C.txt(no, T.FS_SMALL, bold=True, color="#ffffff"), width=22, height=22, border_radius=11,
                                 bgcolor=T.PRIMARY, alignment=ft.Alignment.CENTER) if no else
                    ft.Icon(ft.Icons.MORE_HORIZ, size=20, color=T.SUB))
            return ft.Container(ft.Row([lead, C.txt(title, T.FS_SUB, bold=True, color=T.PRIMARY_DARK if no else T.SUB,
                                                    no_wrap=True),
                                        C.annai(C.txt(sub, T.FS_SMALL - 2, color=T.SUB, max_lines=1, expand=True))],
                                       spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                                padding=ft.Padding.only(left=20, right=12, top=14, bottom=4))

        by_route = {m.ROUTE: m for m in self.screens}
        ok = lambda m: m is not None and getattr(m, "GROUP", None) and self.ctx.can_open(m)  # noqa: E731
        items: list[ft.Control] = [ft.Container(ft.Row([
            C.txt("メニュー", T.FS_BODY + 1, bold=True, expand=True),
            C.icon_button(ft.Icons.CLOSE, self.close_drawer, tooltip="閉じる", key="nav_close", color=T.SUB, box=40)],
            vertical_alignment=ft.CrossAxisAlignment.CENTER), padding=ft.Padding.only(left=20, right=10, bottom=4))]
        home = by_route.get("/")
        if home:
            items.append(item(home))
        placed: set[str] = set()
        for i, (stage, sub, routes) in enumerate(STAGES):
            ms = [by_route.get(r) for r in routes if ok(by_route.get(r))]
            placed.update(routes)
            if ms:
                items.append(head(str(i + 1), stage, sub))
                items.extend(item(m) for m in ms)
        rest = [m for m in self.screens if ok(m) and m.ROUTE not in placed]
        rest.sort(key=lambda m: ((GROUPS.index(m.GROUP) if m.GROUP in GROUPS else 99), getattr(m, "ORDER", 100)))
        if rest:
            items.append(ft.Container(height=1, bgcolor=T.NAV_LINE, margin=ft.Margin.only(left=16, right=16, top=10)))
            items.append(head(None, "その他"))
            items.extend(item(m) for m in rest)
        self.nav.content = ft.Column(items, spacing=0, scroll=ft.ScrollMode.AUTO)
        self.nav.visible = self.scrim.visible = self.nav_open

    def close_drawer(self):
        if self.nav_open:
            self.nav_open = False
            self.nav.visible = self.scrim.visible = False
            self.page.update()

    def _sc_env(self) -> ft.Control:
        """帯の左の札（デモの「一覧」を出しているとき）。"""
        if not getattr(self.ctx, "demo_mode", False):
            return ft.Container()
        return ft.Container(C.txt("デモ", T.FS_SMALL, bold=True, color="#1c2326"), bgcolor=T.ENV_BG,
                            border_radius=999, padding=ft.Padding.symmetric(horizontal=10, vertical=2))

    # ---- 部品 ----
    def annai_button(self) -> ft.Control:
        """画面内の案内（「次にすること」の行など）の入／切。既定は切で、要るときだけ出す。"""
        on = C.annai_on()
        if T.LAYOUT == "smartcraft":   # 青い帯の上の白い記号（入のときは白の淡い面）
            return ft.Container(
                C.icon_button(ft.Icons.LIGHTBULB if on else ft.Icons.LIGHTBULB_OUTLINE, self.toggle_annai, size=22,
                              color=T.SHELL_TEXT, box=40, key="annai_btn",
                              tooltip="画面の中の案内を隠す" if on else "画面の中に案内を出す"),
                bgcolor=f"{T.SHELL_TEXT},0.22" if on else None, border_radius=999)
        if T.LAYOUT == "fiori":   # シェルバーでは記号＋短い文字のボタン（記号だけだと入／切が見分けにくい。入は選択中の枠）
            return C.button("案内", self.toggle_annai, kind="outline" if on else "text", selected=on,
                            icon=ft.Icons.LIGHTBULB if on else ft.Icons.LIGHTBULB_OUTLINE, height=40, size=T.FS_SUB,
                            key="annai_btn", tooltip="画面の中の案内を隠す" if on else "画面の中に案内を出す")
        return C.button("案内", self.toggle_annai, kind="outline" if on else "text", selected=on,
                        icon=ft.Icons.LIGHTBULB if on else ft.Icons.LIGHTBULB_OUTLINE, height=40, size=T.FS_SUB + 1,
                        key="annai_btn", tooltip="画面の中の案内を隠す" if on else "画面の中に案内を出す")

    def toggle_annai(self):
        # 登録済みの部品の表示だけを変える（画面を作り直さないので、入力の途中でも消えない）
        C.set_annai(not C.annai_on())
        self.annai_holder.content = self.annai_button()
        log("annai", C.annai_on())
        self.page.update()
        C.refocus_scan()   # 押した「案内」にフォーカスを残さない（次の読取がスキャン欄に入るように）

    def open_help(self):
        from .guide import open_help

        if self.current is not None:
            open_help(self.ctx, self.current)

    def refresh_user_area(self):
        if self.fiori:
            self.user_area.content = self._fiori_user_area()
            return
        if self.smartcraft:
            self.user_area.content = self._sc_user_area()
            self.env_holder.content = self._sc_env()
            return
        u = self.ctx.user
        name = u.get("user_mei", "") or ""
        role = "・".join((u.get("kengen") or {}).get("role_mei") or [])
        self.user_area.content = ft.Row([
            ft.Icon(ft.Icons.PLACE_OUTLINED, size=18, color=T.PRIMARY),
            ft.Column([C.txt(f"{u.get('sagyouku_cd', '')} {u.get('sagyouku_mei', '')}", T.FS_SUB + 1, bold=True),
                       C.txt(u.get("kyoten_mei", ""), T.FS_SMALL - 1, color=T.SUB)], spacing=0, tight=True),
            ft.Container(width=1, height=28, bgcolor=T.LINE, margin=ft.Margin.symmetric(horizontal=6)),
            ft.Container(C.txt(name[:1], T.FS_SUB, bold=True, color="#ffffff"), width=32, height=32,
                         border_radius=16, bgcolor=T.PRIMARY, alignment=ft.Alignment.CENTER),
            ft.Column([C.txt(name, T.FS_SUB + 1, bold=True)]
                      + ([C.txt(role, T.FS_SMALL - 1, color=T.SUB)] if role else []), spacing=0, tight=True),
            ft.Icon(ft.Icons.EXPAND_MORE, size=20, color=T.SUB),
        ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER, tight=True)

    def build_nav(self):
        path = self.current.ROUTE if self.current else "/"
        if self.fiori:
            self._build_fiori_nav(path)
            return
        if self.smartcraft:
            self._build_sc_nav(path)
            return
        items: list[ft.Control] = []

        def item(m):
            sel = m.ROUTE == path
            return ft.Container(
                ft.Row([ft.Icon(getattr(m, "ICON", ft.Icons.CIRCLE_OUTLINED), size=20,
                                color=T.PRIMARY_LIGHT if sel else T.NAV_TEXT),
                        C.txt(m.TITLE, T.FS_SUB + 1, bold=sel, color=T.NAV_SEL_TEXT if sel else T.NAV_TEXT, expand=True)],
                       spacing=12),
                padding=ft.Padding.only(left=12, right=8, top=10, bottom=10),
                margin=ft.Margin.symmetric(horizontal=10, vertical=1), border_radius=T.RADIUS,
                bgcolor=T.NAV_SEL_BG if sel else None,
                on_click=lambda e, r=m.ROUTE: self.ctx.navigate(r), ink=True, ink_color=T.NAV_INK,
                key=f"nav_{m.__name__.rsplit('.', 1)[-1]}")

        home = next((m for m in self.screens if m.ROUTE == "/"), None)
        if home:
            items.append(item(home))
        for g in GROUPS + sorted({getattr(m, "GROUP", None) for m in self.screens} - set(GROUPS) - {None}):
            ms = sorted([m for m in self.screens if getattr(m, "GROUP", None) == g and m.ROUTE != "/"
                         and self.ctx.can_open(m)], key=lambda m: getattr(m, "ORDER", 100))
            if not ms:
                continue
            items.append(ft.Container(C.txt(g, T.FS_SMALL - 1, color=T.NAV_SUB, bold=True),
                                      padding=ft.Padding.only(left=22, top=16, bottom=6)))
            items.extend(item(m) for m in ms)
        self.nav.content = ft.Column(items, spacing=0, scroll=ft.ScrollMode.AUTO)
        self.nav.visible = self.nav_open

    def on_resize(self, e=None):
        """ブラウザの幅が変わったとき：利用者がまだ開閉を選んでいなければ、幅に合わせて左ナビを開閉する。"""
        if self.nav_user_set or self.smartcraft:   # 引き出しメニューは幅で開閉しない
            return
        want = (self.page.width or 1280) >= NAV_AUTO_W
        if want == self.nav_pref:
            return
        self.nav_pref = self.nav_open = want
        if self.fiori:
            self.build_nav()
        else:
            self.nav.visible = want
        self.page.update()

    def toggle_nav(self):
        if self.smartcraft:   # 引き出しメニューの開閉（ほかのテーマの左ナビの開閉の選択には残さない）
            self.nav_open = not self.nav_open
            self.build_nav()
            self.page.update()
            return
        self.nav_open = self.nav_pref = not self.nav_open
        self.nav_user_set = True
        if self.fiori:   # 隠さずに記号だけの列へ畳む
            self.build_nav()
        else:
            self.nav.visible = self.nav_open
        self.page.update()

    # ---- ルーティング ----
    def _navigate(self, route: str, params: dict):
        kiroku = bool(params.pop("_kiroku", False))   # 画面を作り直さず、URL（ブラウザの履歴）だけを今の状態にする
        r = route + ("?" + urlencode(params) if params else "")
        log("navigate", r)
        if kiroku:
            if r != self.shown_route:
                self.kiroku_routes.append(r)
                self.shown_route = r
                C.spawn(self.page.push_route, r)
            return
        self.leave_check(lambda: self._go(r))

    def _go(self, r: str):
        if r == (self.page.route or ""):
            C.spawn(self.render, r)
        else:
            # 確かめ済みの移動：push_route の通知（on_route_change）でもう一度問い合わせない（DESIGN_NOTES 271）
            self.leave_ok_route = r
            C.spawn(self.page.push_route, r)

    def leave_check(self, proceed, on_cancel=None):
        """今の画面が「離れる前に確かめること」（ctx.leave_guard）を登録していれば問い合わせ、よければ proceed を呼ぶ（DESIGN_NOTES 256）。"""
        guard = self.ctx.leave_guard
        if guard is None:
            return proceed()
        return guard(proceed, on_cancel=on_cancel)

    def find(self, path: str):
        for m in self.screens:
            if m.ROUTE == path:
                return m, ""
        for m in sorted(self.screens, key=lambda m: -len(m.ROUTE)):
            if m.ROUTE != "/" and path.startswith(m.ROUTE.rstrip("/") + "/"):
                return m, path[len(m.ROUTE.rstrip("/")) + 1:]
        return next((m for m in self.screens if m.ROUTE == "/"), None), ""

    async def on_route_change(self, e):
        r = e.route or ""
        if r in self.kiroku_routes:
            # 画面の中の切替を URL に残しただけ（作り直さない。戻る・再読込ではこの URL から開く）。通知は記録した順に来るので、
            # これより前に記録したものも済んだことにする
            del self.kiroku_routes[:self.kiroku_routes.index(r) + 1]
            return
        self.kiroku_routes.clear()
        self.url_now = r
        if self.leave_ok_route is not None:
            ok, self.leave_ok_route = self.leave_ok_route == r, None
            if ok:
                await self.render(r)
                return
        q = self.leave_q
        if q is not None:
            dl = C._open_dialogs(self.page)
            if dl is not None and not dl:   # 確認がどちらも押されずに閉じた：もう待たない
                self.leave_q = None
            else:
                # 破棄の確認を出している間にもう一度戻る・進む：確認を重ねず、行き先だけを最後のルートにする
                # （「破棄する」は今の URL の画面を開き、「入力に戻る」は元の URL を積み直す。DESIGN_NOTES 271）
                q["r"] = r
                log("leave-wait", r)
                return
        prev = self.shown_route
        if self.ctx.leave_guard is not None and r != prev:
            # ブラウザの戻る・進む・URL の直書き：入力中なら破棄を確かめる。「入力に戻る」なら元の URL を積み直す（作り直さない）
            q = self.leave_q = {"r": r}

            def back():
                self.leave_q = None
                if prev and self.url_now != prev:
                    self.kiroku_routes.append(prev)
                    C.spawn(self.page.push_route, prev)
                log("leave-cancel", {"route": q["r"], "back": prev})

            def go():
                self.leave_q = None
                C.spawn(self.render, q["r"])

            self.leave_check(go, on_cancel=back)
            return
        await self.render(r)

    async def render(self, route: str | None = None):
        self.render_seq += 1
        seq = self.render_seq
        t_in = time.perf_counter()
        self.shown_route = (route if route is not None else self.page.route) or ""
        self.leave_q = None
        self.ctx.leave_guard = None   # 前の画面の「離れる前に確かめること」を外す（作る画面が build で登録し直す）
        path, params = split_route(route if route is not None else self.page.route)
        # 前の画面で開いていたダイアログを閉じる（戻る・ハッシュの変更で移ったときに画面に残らないように）
        n_dlg = C.close_all_dialogs(self.page)
        if n_dlg:
            log("dialog-closed", {"route": path, "n": n_dlg})
        m, rest = self.find(path)
        if rest:
            params["_path"] = rest
        self.current = m
        terminal = bool(getattr(m, "TERMINAL", False))
        is_home = bool(m and m.ROUTE == "/")
        from .i18n import tr

        self.title_text.value = tr(getattr(m, "TITLE", "")) if m else ""
        group = "" if is_home else tr(getattr(m, "GROUP", None) or "")
        self.crumb_group.value = "" if group == self.title_text.value else group
        self.crumb_group.visible = self.crumb_sep.visible = bool(self.crumb_group.value)
        self.page.title = T.APP_NAME + (f"｜{self.title_text.value}" if self.title_text.value and not is_home else "")
        if self.fiori:
            # ページ見出しは端末とホーム以外。端末の画面は本文を広く使うため、表題をシェルバーに出す
            self.page_head.visible = bool(m) and not terminal and not is_home
            self.crumb_group.value = group or ""
            self.crumb_group.visible = True
            self.shell_title.value = self.title_text.value if terminal else ""
            self.shell_title.visible = terminal
        if self.smartcraft:
            self.nav_open = False   # 画面を移ったら引き出しは閉じる
            self.refresh_user_area()
        self.build_nav()
        self.body.padding = 0 if terminal else ft.Padding.all(16)
        self.body.bgcolor = T.SURFACE if terminal else T.BG
        self.body.content = C.loading_center()
        self.page.update()
        if m is None:
            self.body.content = C.message_panel("画面がありません。", "ERROR")
            self.page.update()
            return
        if not self.ctx.can_open(m):
            from genpin.services.kengen import hitsuyou_mei

            self.body.content = ft.Container(C.message_panel(
                f"この画面を使う権限がありません。必要な権限：{hitsuyou_mei(m.KENGEN)}。利用者を切り替えてください。", "WARN"),
                padding=24)
            self.page.update()
            log("kengen-nashi", {"route": path, "user": self.ctx.user.get("user_cd")})
            log("screen", {"route": path, "params": params, "kengen": False})
            return
        t0 = time.perf_counter()
        st = getattr(self.ctx.db, "stats", None) or {"n": 0, "ms": 0.0}
        n0, ms0 = st["n"], st["ms"]
        try:
            content = await m.build(self.ctx, params)
        except Exception as ex:  # noqa: BLE001
            log("build-error", m.__name__, traceback.format_exc())
            content = ft.Container(C.message_panel(f"画面を表示できません。{type(ex).__name__}: {ex}", "ERROR"),
                                   padding=24)
        if seq != self.render_seq:
            return  # 後から来た遷移を優先
        if not terminal and getattr(m, "CARD", True) and not (self.fiori and getattr(m, "FIORI_SURFACE", False)):
            # 現場端末以外の画面は白いカードに載せる（CARD = False の画面は自分で面を持つ）
            content = ft.Container(content, expand=True, **T.card_style(padding=ft.Padding.all(18)))
        t1 = time.perf_counter()
        # 表示文字（現品票番号・品名など）をドラッグで選んでコピーできるようにする（Flet の文字は既定で選べない）
        self.body.content = ft.SelectionArea(content=content)
        self.page.update()
        t2 = time.perf_counter()
        log("screen", {"route": path, "params": params, "ms": round((t1 - t0) * 1000),
                       "db_n": st["n"] - n0, "db_ms": round(st["ms"] - ms0),
                       "pre_ms": round((t0 - t_in) * 1000), "upd_ms": round((t2 - t1) * 1000)})
        hook = getattr(content, "data", None)
        if isinstance(hook, dict) and callable(hook.get("on_mount")):
            try:
                await C.call(hook["on_mount"])
            except Exception:  # noqa: BLE001
                log("mount-error", traceback.format_exc())

    # ---- 利用者 ----
    async def on_user_changed(self):
        self.refresh_user_area()
        if self.ctx.kengen_mode:   # 利用者が変われば見える画面も変わる
            await self.render()
            return
        self.page.update()

    async def open_user_dialog(self):
        from genpin.services import kengen, master

        db = self.ctx.db
        users = [u for u in await master.user_list(db) if u["joutai_kbn"] == "ACTIVE"]
        role_mei = {r["role_cd"]: r["role_mei"] or r["role_cd"] for r in (await kengen.kengen_hyou(db))["roles"]}
        kyotens = {k["kyoten_cd"]: k for k in await master.kyoten_list(db)}
        areas = await master.sagyouku_list(db)
        state = {"user": self.ctx.user["user_cd"], "area": self.ctx.user["sagyouku_cd"]}
        user_col = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)
        area_col = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)

        def houjin_of_user(login):
            return next((u["houjin_cd"] for u in users if u["login_id"] == login), None)

        def redraw():
            hj = houjin_of_user(state["user"])
            user_col.controls = [C.list_row(u["hyouji_mei"],
                                            subtitle=f"{'・'.join(role_mei.get(r, r) for r in u['roles']) or '—'}"
                                                     f"　{u['login_id']}　法人{u['houjin_cd']}",
                                            selected=u["login_id"] == state["user"],
                                            on_click=lambda l=u["login_id"]: pick_user(l), key=f"u_{u['login_id']}")
                                 for u in users]
            area_col.controls = [C.list_row(f"{a['sagyouku_cd']} {a['sagyouku_mei']}",
                                            subtitle=f"{a['kyoten_cd']} {kyotens.get(a['kyoten_cd'], {}).get('kyoten_mei', '')}",
                                            selected=a["sagyouku_cd"] == state["area"],
                                            on_click=lambda c=a["sagyouku_cd"]: pick_area(c), key=f"a_{a['sagyouku_cd']}")
                                 for a in areas if kyotens.get(a["kyoten_cd"], {}).get("houjin_cd") == hj]

        def pick_user(login):
            state["user"] = login
            hj = houjin_of_user(login)
            if kyotens.get(next((a["kyoten_cd"] for a in areas if a["sagyouku_cd"] == state["area"]), ""),
                           {}).get("houjin_cd") != hj:
                state["area"] = None
            redraw()
            dlg.update()

        def pick_area(cd):
            state["area"] = cd
            redraw()
            dlg.update()

        async def apply():
            C.close_dialog(self.ctx)

            async def do():
                r = await C.run_guarded(self.ctx, lambda: self.ctx.set_user(state["user"], state["area"]))
                if r:
                    self.ctx.notify(f"{r['user_mei']}（{r['sagyouku_cd']} {r['sagyouku_mei']}）に切り替えました")
                    await self.render()

            self.leave_check(lambda: C.spawn(do))   # 画面を作り直すので、入力中なら破棄を確かめる

        redraw()
        content = ft.Row([
            ft.Column([C.txt("利用者", T.FS_SUB, color=T.SUB, bold=True), user_col], expand=True, spacing=4),
            ft.Column([C.txt("作業区", T.FS_SUB, color=T.SUB, bold=True), area_col], expand=True, spacing=4),
        ], spacing=24, height=420, vertical_alignment=ft.CrossAxisAlignment.START)
        dlg = ft.AlertDialog(
            modal=True, title=C.txt("利用者・作業区の切替", T.FS_H2, bold=True),
            content=ft.Container(content, width=640),
            actions=[C.outline_button("やめる", lambda: C.close_dialog(self.ctx), width=140, key="dlg_cancel"),
                     C.primary_button("切り替える", apply, width=180, height=T.BTN_H, key="dlg_ok")],
            shape=ft.RoundedRectangleBorder(radius=T.RADIUS_CARD), bgcolor=T.SURFACE)
        self.page.show_dialog(dlg)


def _apply_page_theme(page: ft.Page) -> None:
    page.theme = T.page_theme()
    page.bgcolor = T.BG


async def load_theme(ctx: AppContext) -> str:
    """保存してある見た目のテーマを読んで適用する（起動時。読めなければ標準）。"""
    name = None
    try:
        prefs = ft.SharedPreferences()
        ctx.page.services.append(prefs)
        ctx.page.update()
        ctx.prefs = prefs
        name = await asyncio.wait_for(prefs.get(THEME_PREF_KEY), 5)
    except Exception as ex:  # noqa: BLE001  (保存先が使えないときは標準のまま)
        log("theme-load-failed", f"{type(ex).__name__}: {ex}")
    return T.apply(name if isinstance(name, str) else None)


async def switch_theme(ctx: AppContext, name: str) -> str:
    """見た目のテーマを切り替える（設定画面）。保存し、シェルを作り直して今の画面を出し直す。"""
    name = T.apply(name)
    prefs = getattr(ctx, "prefs", None)
    if prefs is not None:
        try:
            await prefs.set(THEME_PREF_KEY, name)
        except Exception as ex:  # noqa: BLE001
            log("theme-save-failed", f"{type(ex).__name__}: {ex}")
    page = ctx.page
    _apply_page_theme(page)
    old = ctx.shell
    shell = Shell(page, ctx)
    if old is not None:   # 左ナビの開閉は引き継ぐ（SmartCraft風の引き出しはいつも閉じて始める）
        shell.nav_user_set, shell.nav_pref = old.nav_user_set, old.nav_pref
        shell.nav_open = False if shell.smartcraft else (old.nav_pref if old.smartcraft else old.nav_open)
    ctx.shell = shell
    shell.refresh_user_area()
    page.controls.clear()
    page.add(ft.Container(shell.root, expand=True))
    page.on_route_change = shell.on_route_change
    page.on_resize = shell.on_resize
    log("theme", name)
    await shell.render(page.route)
    return name


async def main(page: ft.Page):
    t0 = time.perf_counter()
    page.title = T.APP_NAME
    ctx = AppContext(page)
    await load_theme(ctx)   # 起動画面から選んだ見た目で出す（index.html のローダーも同じテーマの色）
    page.theme = T.page_theme()
    page.theme_mode = ft.ThemeMode.LIGHT
    page.bgcolor = T.BG
    page.padding = 0
    page.spacing = 0
    C.install_safety_net(ctx)   # イベントハンドラの未処理例外で「Error running app」にしない

    # 起動画面。tools/build_web.py が index.html に入れる HTML のローダーと同じ配置（中央にマーク・名前・進行バー・状態）
    # にして、HTML → Flutter の切り替わりが目立たないようにする。
    status = C.txt("データベースを開いています", T.FS_SUB, color=T.SUB, align=ft.TextAlign.CENTER)
    bar = ft.ProgressBar(width=220, bar_height=4, color=T.PRIMARY, bgcolor=T.LINE, border_radius=2)
    splash = ft.Container(
        ft.Column([brand_mark(64),
                   ft.Container(height=6),
                   C.txt(T.APP_NAME, 26, bold=True, align=ft.TextAlign.CENTER),
                   ft.Container(height=14),
                   bar,
                   ft.Container(status, width=560, alignment=ft.Alignment.CENTER)],
                  spacing=10, horizontal_alignment=ft.CrossAxisAlignment.CENTER, tight=True),
        alignment=ft.Alignment.CENTER, expand=True, bgcolor=T.BG)
    page.add(splash)
    page.update()

    try:
        from genpin.db import open_database
        from genpin.db import migrate

        ctx.db = await open_database(DB_DATA_DIR)
        t_open = time.perf_counter()
        seeded = False
        if not await migrate.is_applied(ctx.db):
            status.value = "初期データを準備しています"
            page.update()
            await asyncio.sleep(0)
            from genpin.schema import seed_zurashi
            kyou = seed_zurashi.kyou_jst()   # サンプルの日付を今日に合わせてずらす（DESIGN_NOTES 208）
            await migrate.ensure_schema(ctx.db, kyou=kyou)
            seeded = True
            log("seed-zurashi", {"kyou": kyou.isoformat(), "shuu": await migrate.zurashi_shuusuu(ctx.db)})
        else:
            up = await migrate.upgrade(ctx.db)   # 前の版で作った DB に後から足した列を足す
            if up:
                log("schema-upgrade", up)
        t_seed = time.perf_counter()
        ctx.versions = versions(ctx.db)
        ctx.db_label = DB_DATA_DIR
        await ctx.set_user(DEFAULT_LOGIN, DEFAULT_SAGYOUKU)
        log("startup", {"open_ms": round((t_open - t0) * 1000), "seed_ms": round((t_seed - t_open) * 1000),
                        "seeded": seeded, "route": page.route, "versions": ctx.versions})
    except Exception as ex:  # noqa: BLE001
        log("startup-error", traceback.format_exc())
        status.value = f"起動できません：{type(ex).__name__}: {ex}"
        status.color = T.RED
        bar.visible = False
        page.update()
        return

    shell = Shell(page, ctx)
    ctx.shell = shell
    shell.refresh_user_area()
    page.controls.clear()
    page.add(ft.Container(shell.root, expand=True))
    page.on_route_change = shell.on_route_change
    page.on_resize = shell.on_resize
    await shell.render(page.route)
    log("ready")
