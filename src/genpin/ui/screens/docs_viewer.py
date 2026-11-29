"""設計情報の閲覧（システム概要・機能一覧・用語集・業務フロー（BPMN）・概念データモデル・ER図とテーブル定義）。

docs/UI_GUIDELINES.md の取り決めだけに依存する：ROUTE/TITLE/GROUP/ORDER/ICON と async build(ctx, params)。
ctx は page・navigate・notify だけを使う。theme.py が無くても動くよう、色・文字サイズはここにフォールバックを持つ。

params（ctx.navigate("/sekkei", tab=..., ...) で渡せる）
  tab   = home / overview / functions / glossary / bpmn / concept / er
  flow  = flow1 / flow2 / flow3（bpmn）
  table = テーブル物理名（er のテーブル定義を開く）
  term  = 用語（glossary）
内容：genpin.docs_data（概要・機能一覧・用語集は手書き、テーブル定義・図は tools/gen_docs_*.py が生成）。
"""
from __future__ import annotations

import importlib
import sys

import flet as ft

from genpin.docs_data import bpmn_data, diagrams, functions, glossary, overview, tables

try:  # 共通の見た目。無ければ下のフォールバック。
    from genpin.ui import theme as _T  # type: ignore
except Exception:  # noqa: BLE001
    _T = None


def _t(name, default):
    return getattr(_T, name, default) if _T is not None else default


PRIMARY = _t("PRIMARY", "#0b6b73")
TEXT = _t("TEXT", "#1d262b")
SUB = _t("SUB", "#5d6a72")
FAINT = _t("FAINT", "#8a959c")
LINE = _t("LINE", "#d6dcdf")
LINE_STRONG = _t("LINE_STRONG", "#aeb8bd")
SURFACE = _t("SURFACE", "#ffffff")
SELECTED_BG = _t("SELECTED_BG", "#e7eced")
GREEN = _t("GREEN", "#2e7d32")
ORANGE = _t("ORANGE", "#a35a00")
FS_BODY = _t("FS_BODY", 16)
FS_SUB = _t("FS_SUB", 14)
FS_SMALL = _t("FS_SMALL", 13)
FS_H2 = _t("FS_H2", 20)
FS_H1 = _t("FS_H1", 24)
RADIUS = _t("RADIUS", 6)
BTN_H = _t("BTN_H", 52)
ROW_H = _t("ROW_H", 52)
GAP = _t("GAP", 10)
_THEMED = ("PRIMARY", "TEXT", "SUB", "FAINT", "LINE", "LINE_STRONG", "SURFACE", "SELECTED_BG", "GREEN", "ORANGE", "RADIUS")


def _sync_theme() -> None:
    """上の色を今のテーマ（genpin.ui.theme.apply）に合わせ直す。画面を作るたびに呼ぶ。"""
    if _T is not None:
        g = globals()
        for k in _THEMED:
            g[k] = getattr(_T, k, g[k])

ROUTE = "/sekkei"
TITLE = "設計情報"
GROUP = "設計"
ORDER = 10
ICON = ft.Icons.MENU_BOOK_OUTLINED
CARD = False          # 自分で白い面を持つ（シェルのカードに載せない）

TABS = [
    ("home", "入口"),
    ("overview", "システム概要"),
    ("functions", "機能一覧"),
    ("glossary", "用語集"),
    ("bpmn", "業務フロー"),
    ("concept", "概念データモデル"),
    ("er", "ER図・テーブル定義"),
]
DOMAIN_LABEL = dict(tables.DOMAINS)
TBL = {t["phys"]: t for t in tables.TABLES}


def log(*parts):
    msg = "[DOCS] " + " ".join(str(p) for p in parts)
    if sys.platform == "emscripten":
        try:
            import js  # type: ignore

            js.console.log(msg)
            return
        except Exception:  # noqa: BLE001
            pass
    print(msg)


# ---------------------------------------------------------------- 小さな部品
def txt(value, size=FS_BODY, color=None, bold=False, selectable=False, expand=None, **kw):
    return ft.Text(str(value), size=size, color=color or TEXT, weight=ft.FontWeight.W_600 if bold else None,
                   selectable=selectable, expand=expand, **kw)


def hline():
    return ft.Container(height=1, bgcolor=LINE)


def tab_item(label, selected, on_click, size=FS_BODY, pad=14):
    return ft.Container(
        content=txt(label, size, TEXT if selected else SUB, bold=selected),
        padding=ft.Padding.symmetric(horizontal=pad, vertical=12),
        border=ft.Border.only(bottom=ft.BorderSide(3, PRIMARY if selected else "#00000000")),
        on_click=on_click, ink=True)


def button(label, on_click, icon=None, disabled=False, tooltip=None):
    parts = []
    if icon:
        parts.append(ft.Icon(icon, size=20, color=FAINT if disabled else PRIMARY))
    parts.append(txt(label, FS_SUB + 1, FAINT if disabled else PRIMARY, bold=True))
    return ft.Container(
        content=ft.Row(parts, spacing=6, tight=True, alignment=ft.MainAxisAlignment.CENTER),
        padding=ft.Padding.symmetric(horizontal=14, vertical=12),
        border=ft.Border.all(1, LINE_STRONG), border_radius=RADIUS, bgcolor=SURFACE,
        on_click=None if disabled else on_click, ink=not disabled, tooltip=tooltip)


def link(label, on_click, size=FS_BODY):
    return ft.Container(content=txt(label, size, PRIMARY), on_click=on_click, ink=True,
                        padding=ft.Padding.symmetric(vertical=4, horizontal=2))


def table(headers, rows, flex, min_width=None, header_size=FS_SUB):
    """罫線だけの表。rows の各セルは str か Control。flex は列の幅の比率。"""
    def cell(c, f, head=False):
        ctl = c if isinstance(c, ft.Control) else txt(c, header_size if head else FS_SUB + 1,
                                                       SUB if head else TEXT, bold=head, selectable=not head)
        return ft.Container(ctl, expand=f, padding=ft.Padding.only(left=10, right=10, top=15, bottom=15))

    lines = [ft.Container(ft.Row([cell(h, f, True) for h, f in zip(headers, flex)], spacing=0,
                                 vertical_alignment=ft.CrossAxisAlignment.START),
                          border=ft.Border.only(bottom=ft.BorderSide(1, LINE_STRONG)))]
    for r in rows:
        lines.append(ft.Container(
            ft.Row([cell(c, f) for c, f in zip(r, flex)], spacing=0, vertical_alignment=ft.CrossAxisAlignment.START),
            border=ft.Border.only(bottom=ft.BorderSide(1, LINE))))
    col = ft.Column(lines, spacing=0)
    if min_width:
        return ft.Row([ft.Container(col, width=min_width)], scroll=ft.ScrollMode.AUTO)
    return col


def heading(text, size=FS_H2):
    return ft.Container(txt(text, size, bold=True), padding=ft.Padding.only(top=18, bottom=6))


def screen_route(module: str, default: str):
    """画面モジュールが読めればその ROUTE、読めなければ None（リンクを出さない）。"""
    try:
        m = importlib.import_module(f"genpin.ui.screens.{module}")
        return getattr(m, "ROUTE", default)
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- 図の表示（拡大・縮小・パン）
class DiagramView:
    """SVG を白地に表示する。初期は「片方の辺に合わせて最大 100%」、全体表示・拡大・縮小・等倍のボタン付き。"""

    def __init__(self, page, src, w, h):
        self.page, self.src, self.w, self.h = page, src, w, h
        self.vw = self.vh = None
        self.base = None
        self.auto = True
        self.img = ft.Image(src=src, width=w, height=h, fit=ft.BoxFit.FILL)
        # InteractiveViewer はホイールでの縮小を「中身＋boundary_margin が表示域より小さくならない」所で止める。
        # 図（img）だけだと表示域より小さい向きがあり、その下限が今の倍率より上になってホイールで元に戻せない。
        # そこで図を表示域以上の大きさの枠（frame、左上寄せ）に入れる（大きさは apply_base／set_base で合わせる）。
        self.frame = ft.Container(self.img, alignment=ft.Alignment.TOP_LEFT, width=w, height=h)
        self.viewer = ft.InteractiveViewer(content=self.frame, constrained=False, min_scale=0.1, max_scale=10, scale_factor=800,
                                           boundary_margin=ft.Margin.all(40))
        self.area = ft.Container(self.viewer, expand=True, bgcolor="#ffffff", border=ft.Border.all(1, LINE),
                                 border_radius=RADIUS, clip_behavior=ft.ClipBehavior.HARD_EDGE,
                                 on_size_change=self._on_size)

    def fit_scale(self):
        if not self.vw:
            return 1.0
        return min((self.vw - 16) / self.w, (self.vh - 16) / self.h)

    def read_scale(self):
        if not self.vw:
            return 1.0
        return min(1.0, max((self.vw - 16) / self.w, (self.vh - 16) / self.h))

    async def set_base(self, b):
        self.base = b
        self.img.width = round(self.w * b)
        self.img.height = round(self.h * b)
        self.size_frame()
        self.page.update()
        try:
            await self.viewer.reset()
        except Exception as ex:  # noqa: BLE001
            log("reset-error", ex)

    async def _on_size(self, e):
        try:
            if not e.width or not e.height:
                return
            first = self.vw is None
            self.vw, self.vh = e.width, e.height
            # 最初の大きさと、利用者がまだ倍率を選んでいないあいだの大きさの変化に合わせる
            if first or (self.auto and abs(self.read_scale() - self.base) > 0.02):
                await self.set_base(self.read_scale())
                log("diagram", self.src, {"view": [round(self.vw), round(self.vh)], "base": round(self.base, 3)})
            else:   # 表示域の大きさが変わった：枠を合わせ直す（倍率はそのまま）
                self.size_frame()
                self.frame.update()
        except Exception as ex:  # noqa: BLE001  (大きさの通知の中の例外でアプリ全体を止めない)
            log("diagram-resize-error", repr(ex))

    def size_frame(self):
        """枠の大きさ：表示域÷（全体が入る倍率／今の基準倍率）以上。ホイールで全体が入るところまで縮小できる。"""
        k = min(1.0, self.fit_scale() / self.base) if self.vw and self.base else 1.0
        self.frame.width = max(self.img.width, round((self.vw or 0) / k))
        self.frame.height = max(self.img.height, round((self.vh or 0) / k))

    async def pick(self, b):
        self.auto = False
        await self.set_base(b)

    async def zoom(self, f):
        try:
            await self.viewer.zoom(f)
        except Exception as ex:  # noqa: BLE001
            log("zoom-error", ex)

    def toolbar(self, extra=None):
        items = [
            button("拡大", lambda e: self.zoom(1.25), ft.Icons.ZOOM_IN),
            button("縮小", lambda e: self.zoom(0.8), ft.Icons.ZOOM_OUT),
            button("全体表示", lambda e: self.pick(self.fit_scale()), ft.Icons.FIT_SCREEN),
            button("等倍", lambda e: self.pick(1.0), ft.Icons.CROP_FREE),
        ]
        return ft.Row(items + (extra or []), spacing=GAP, wrap=True,
                      vertical_alignment=ft.CrossAxisAlignment.CENTER)


# ---------------------------------------------------------------- 画面本体
class DocsViewer:
    def __init__(self, ctx, params):
        self.ctx = ctx
        self.page = ctx.page
        p = params or {}
        self.tab = p.get("tab") if p.get("tab") in dict(TABS) else "home"
        self.flow = p.get("flow") or bpmn_data.FLOWS[0]["id"]
        self.sel_table = p.get("table") if p.get("table") in TBL else None
        self.term = p.get("term")
        self.er_mode = "tables" if self.sel_table else "er"
        if self.sel_table:
            self.tab = "er"
            self.tbl_domain = TBL[self.sel_table]["domain"]
        self.er_fig = diagrams.ER_FIGURES[0]["id"]
        self.concept_fig = diagrams.CONCEPT_FIGURES[0]["id"]
        self.fn_domain = "all"
        self.tbl_domain = getattr(self, "tbl_domain", "all")
        self.tbl_query = ""
        self.gl_query = ""
        self.show_legend = False
        self.tabbar = ft.Row(spacing=0, wrap=True)
        self.body = ft.Container(expand=True)
        self.root = ft.Container(
            ft.Column([self.tabbar, hline(), ft.Container(height=12), self.body], spacing=0, expand=True),
            expand=True, padding=ft.Padding.only(left=20, right=20, top=6, bottom=16), bgcolor=SURFACE,
            border=ft.Border.all(1, LINE), border_radius=_t("RADIUS_CARD", RADIUS), shadow=_t("SHADOW_CARD", None))
        self.render(update=False)

    # ---- 切替 ----
    def go(self, tab, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        self.tab = tab
        self.render()

    def render(self, update=True):
        self.tabbar.controls = [tab_item(lbl, key == self.tab, (lambda k: lambda e: self.go(k))(key)) for key, lbl in TABS]
        builder = getattr(self, "view_" + self.tab)
        try:
            self.body.content = builder()
        except Exception as ex:  # noqa: BLE001
            import traceback
            log("render-error", traceback.format_exc())
            self.body.content = txt(f"表示できません：{type(ex).__name__}: {ex}", FS_BODY, "#b3261e")
        if update:
            self.page.update()

    # ---- 入口 ----
    def view_home(self):
        nfn = len(functions.FUNCTIONS)
        items = [
            ("overview", "システム概要", "、".join(s["title"] for s in overview.SECTIONS)),
            ("functions", "機能一覧", f"{nfn} 機能と、それを使う画面"),
            ("glossary", "用語集", f"{len(glossary.TERMS)} 語。関連するテーブルつき"),
            ("bpmn", "業務フロー（BPMN 2.0）", "、".join(f["title"] for f in bpmn_data.FLOWS)),
            ("concept", "概念データモデル", f"全体図と拡大図 {len(diagrams.CONCEPT_FIGURES)} 枚、読み解きの要点"),
            ("er", "ER図・テーブル定義", f"{tables.TABLE_COUNT} テーブル＋ビュー {tables.VIEW_COUNT}。ER図 {len(diagrams.ER_FIGURES)} 枚、共通7列と命名規約"),
        ]
        rows = []
        for key, title, sub in items:
            rows.append(ft.Container(
                ft.Row([ft.Column([txt(title, FS_H2, bold=True), txt(sub, FS_SUB, SUB)], spacing=4, expand=True),
                        ft.Icon(ft.Icons.CHEVRON_RIGHT, color=SUB)], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding.symmetric(horizontal=8, vertical=16),
                border=ft.Border.only(bottom=ft.BorderSide(1, LINE)), ink=True,
                on_click=(lambda k: lambda e: self.go(k))(key)))
        return ft.Column([txt("設計情報", FS_H1, bold=True), ft.Container(height=8)] + rows,
                         spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)

    # ---- システム概要 ----
    def view_overview(self):
        out = []
        for sec in overview.SECTIONS:
            out.append(heading(sec["title"]))
            out.append(txt(sec["lead"], FS_BODY, selectable=True))
            for b in sec["blocks"]:
                out.append(ft.Container(height=10))
                if b[0] == "p":
                    out.append(txt(b[1], FS_BODY, selectable=True))
                elif b[0] == "items":
                    for i, (h, t) in enumerate(b[1], 1):
                        out.append(ft.Container(ft.Row([
                            ft.Container(txt(str(i), FS_BODY, SUB), width=28),
                            ft.Column([txt(h, FS_BODY, bold=True), txt(t, FS_SUB + 1, selectable=True)], spacing=2, expand=True),
                        ], vertical_alignment=ft.CrossAxisAlignment.START),
                            padding=ft.Padding.symmetric(vertical=8), border=ft.Border.only(bottom=ft.BorderSide(1, LINE))))
                elif b[0] == "table":
                    n = len(b[1])
                    flex = [2, 5] if n == 2 else [2, 4, 4]
                    out.append(table(b[1], b[2], flex))
            out.append(ft.Container(height=8))
        return ft.Column([ft.Container(ft.Column(out, spacing=0), width=1000)], scroll=ft.ScrollMode.AUTO, expand=True)

    # ---- 機能一覧 ----
    def view_functions(self):
        def set_dom(k):
            return lambda e: self.go("functions", fn_domain=k)

        doms = [("all", "すべて")] + list(tables.DOMAINS)
        filt = ft.Row([txt("ドメイン", FS_SUB, SUB)] + [tab_item(l, k == self.fn_domain, set_dom(k), FS_SUB + 1) for k, l in doms],
                      wrap=True, spacing=2, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        out = [filt]
        for dk, dl in tables.DOMAINS:
            if self.fn_domain not in ("all", dk):
                continue
            rows = []
            for f in functions.FUNCTIONS:
                if f["domain"] != dk:
                    continue
                parts = []
                sname, sroute = functions.SCREENS[f["screen"]]
                route = screen_route(f["screen"], sroute)
                if route:
                    parts.append(link(f"{sname}を開く", (lambda r: lambda e: self.ctx.navigate(r))(route), FS_SUB + 1))
                else:
                    parts.append(txt(sname, FS_SUB + 1))
                if f["note"]:
                    parts.append(txt(f["note"], FS_SMALL, SUB))
                rows.append([txt(f["name"], FS_SUB + 1, bold=True), f["content"], f["users"], ft.Column(parts, spacing=2)])
            if not rows:
                continue
            out.append(heading(f"{dl}　{functions.DOMAIN_TITLES[dk]}"))
            out.append(table(["機能名", "内容", "主な利用者", "画面"], rows, [3, 6, 3, 4]))
        return ft.Column(out, spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)

    # ---- 用語集 ----
    def view_glossary(self):
        lst = ft.ListView(spacing=0, expand=True)
        count = txt("", FS_SMALL, SUB)
        detail = ft.Container(expand=True, padding=ft.Padding.only(left=20))

        def hit(t, q):
            if not q:
                return True
            hay = " ".join([t["term"], t["yomi"], t["definition"], t["domain"]] + t["tables"]
                           + [TBL[p]["jp"] for p in t["tables"] if p in TBL] + [c for _p, c in t["columns"]]).lower()
            return q in hay

        def pick(name):
            def h(e):
                self.term = name
                fill()
                self.page.update()
            return h

        def fill():
            q = self.gl_query.strip().lower()
            terms = [t for t in glossary.TERMS if hit(t, q)]
            if self.term not in [t["term"] for t in terms]:
                self.term = terms[0]["term"] if terms else None
            lst.controls = []
            for t in terms:
                sel = t["term"] == self.term
                lst.controls.append(ft.Container(
                    ft.Column([txt(t["term"], FS_BODY, bold=sel), txt(t["yomi"] + "　" + t["domain"], FS_SMALL, SUB)], spacing=0),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8), bgcolor=SELECTED_BG if sel else None,
                    border=ft.Border.only(bottom=ft.BorderSide(1, LINE)), on_click=pick(t["term"]), ink=True))
            count.value = f"{len(terms)} 語"
            detail.content = self.glossary_detail(next((t for t in terms if t["term"] == self.term), None))

        def on_q(e):
            self.gl_query = e.control.value or ""
            fill()
            self.page.update()

        field = ft.TextField(value=self.gl_query, hint_text="用語・読み・テーブル名で検索", on_change=on_q,
                             prefix_icon=ft.Icons.SEARCH, text_size=FS_BODY, dense=True,
                             border_color=LINE_STRONG, focused_border_color=PRIMARY, border_radius=RADIUS)
        fill()
        left = ft.Container(ft.Column([field, count, lst], spacing=8, expand=True), width=300)
        return ft.Row([left, ft.Container(width=1, bgcolor=LINE), detail],
                      expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    def glossary_detail(self, t):
        if not t:
            return txt("該当する用語がありません", FS_BODY, SUB)
        out = [txt(t["term"], FS_H1, bold=True, selectable=True), txt(f"{t['yomi']}　／　{t['domain']}", FS_SUB, SUB),
               ft.Container(height=10), txt(t["definition"], FS_BODY + 1, selectable=True)]
        if t["tables"]:
            out.append(heading("関連するテーブル", FS_BODY + 2))
            rows = []
            for p in t["tables"]:
                tb = TBL.get(p)
                rows.append([link(tb["jp"] if tb else p, (lambda x: lambda e: self.open_table(x))(p), FS_SUB + 1), p,
                             DOMAIN_LABEL.get(tb["domain"], "") if tb else ""])
            out.append(table(["論理名", "物理名", "ドメイン"], rows, [3, 4, 2]))
        if t["columns"]:
            out.append(heading("関連する列", FS_BODY + 2))
            rows = []
            for p, c in t["columns"]:
                col = next((x for x in TBL[p]["columns"] if x["phys"] == c), None)
                rows.append([f"{TBL[p]['jp']}．{col['jp'] if col else c}", f"{p}.{c}",
                             "、".join(ja for _cd, ja in col["codes"]) if col and col["codes"] else ""])
            out.append(table(["論理名", "物理名", "区分値"], rows, [3, 4, 3]))
        return ft.Column(out, spacing=2, scroll=ft.ScrollMode.AUTO, expand=True)

    def open_table(self, phys):
        self.go("er", er_mode="tables", sel_table=phys, tbl_query="", tbl_domain=TBL[phys]["domain"])

    # ---- 業務フロー（BPMN） ----
    def view_bpmn(self):
        flow = next((f for f in bpmn_data.FLOWS if f["id"] == self.flow), bpmn_data.FLOWS[0])
        sel = ft.Row([tab_item(f["title"], f["id"] == flow["id"], (lambda k: lambda e: self.go("bpmn", flow=k))(f["id"]), FS_SUB + 1)
                      for f in bpmn_data.FLOWS], spacing=2, wrap=True)
        dv = DiagramView(self.page, flow["svg"], flow["width"], flow["height"])

        async def save(e):
            await self.save_bpmn(flow)

        def toggle(e):
            self.show_legend = not self.show_legend
            self.render()

        bar = dv.toolbar([ft.Container(width=12),
                          button("BPMNファイルを保存", save, ft.Icons.DOWNLOAD),
                          button("記法" if not self.show_legend else "記法を閉じる", toggle, ft.Icons.LIST_ALT)])
        main = [sel, ft.Container(height=6), txt(flow["summary"], FS_SUB, SUB), ft.Container(height=8), bar,
                ft.Container(height=8)]
        view_row = [dv.area]
        if self.show_legend:
            leg = [txt("BPMN 2.0 の記法", FS_BODY, bold=True)]
            for k, v in bpmn_data.NOTATION:
                leg.append(ft.Container(ft.Column([txt(k, FS_SUB, bold=True), txt(v, FS_SUB, SUB)], spacing=2),
                                        padding=ft.Padding.symmetric(vertical=6), border=ft.Border.only(bottom=ft.BorderSide(1, LINE))))
            leg.append(ft.Container(height=8))
            leg.append(txt(f"ファイル：{flow['file_name']}", FS_SMALL, SUB, selectable=True))
            view_row.append(ft.Container(ft.Column(leg, spacing=2, scroll=ft.ScrollMode.AUTO), width=300,
                                         padding=ft.Padding.only(left=14)))
        main.append(ft.Row(view_row, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH))
        return ft.Column(main, spacing=0, expand=True)

    async def save_bpmn(self, flow):
        page = self.page
        try:
            picker = next((s for s in page.services if isinstance(s, ft.FilePicker)), None)
            if picker is None:
                picker = ft.FilePicker()
                page.services.append(picker)
                page.update()
            await picker.save_file(file_name=flow["file_name"], src_bytes=flow["xml"].encode("utf-8"),
                                   allowed_extensions=["bpmn"])
            log("bpmn-saved", flow["file_name"], len(flow["xml"].encode("utf-8")))
            self.ctx.notify(f"{flow['file_name']} を保存しました")
        except Exception as ex:  # noqa: BLE001
            log("bpmn-save-error", repr(ex))
            self.ctx.notify(f"保存できませんでした：{ex}", "error")

    # ---- 概念データモデル ----
    def view_concept(self):
        figs = diagrams.CONCEPT_FIGURES
        opts = [(f["id"], f["title"]) for f in figs] + [("points", "読み解きの要点"), ("terms", "用語表")]
        sel = ft.Row([tab_item(l, k == self.concept_fig, (lambda k: lambda e: self.go("concept", concept_fig=k))(k), FS_SUB + 1)
                      for k, l in opts], spacing=2, wrap=True)
        if self.concept_fig == "points":
            items = []
            for i, (h, b) in enumerate(diagrams.CONCEPT_POINTS, 1):
                items.append(ft.Container(ft.Row([
                    ft.Container(txt(str(i), FS_BODY, SUB), width=28),
                    ft.Column([txt(h, FS_BODY + 1, bold=True), txt(b, FS_BODY, selectable=True)], spacing=2, expand=True)],
                    vertical_alignment=ft.CrossAxisAlignment.START),
                    padding=ft.Padding.symmetric(vertical=10), border=ft.Border.only(bottom=ft.BorderSide(1, LINE))))
            body = ft.Column([ft.Container(ft.Column(items, spacing=0), width=1000)], scroll=ft.ScrollMode.AUTO, expand=True)
            return ft.Column([sel, ft.Container(height=10), body], spacing=0, expand=True)
        if self.concept_fig == "terms":
            rows = [[txt(a, FS_SUB + 1, bold=True), b, c] for a, b, c in diagrams.CONCEPT_GLOSSARY]
            body = ft.Column([table(["概念名", "定義", "所管ドメイン"], rows, [2, 6, 2]),
                              ft.Container(height=8),
                              link("用語集で詳しく見る", lambda e: self.go("glossary"))], scroll=ft.ScrollMode.AUTO, expand=True)
            return ft.Column([sel, ft.Container(height=10), body], spacing=0, expand=True)
        fig = next(f for f in figs if f["id"] == self.concept_fig)
        dv = DiagramView(self.page, fig["svg"], fig["width"], fig["height"])
        return ft.Column([sel, ft.Container(height=8), dv.toolbar(), ft.Container(height=8), dv.area,
                          ft.Container(height=6), txt(fig["caption"], FS_SUB, SUB)], spacing=0, expand=True)

    # ---- ER図・テーブル定義 ----
    def view_er(self):
        modes = [("er", "ER図"), ("tables", "テーブル定義"), ("rules", "共通7列・命名規約")]
        sel = ft.Row([tab_item(l, k == self.er_mode, (lambda k: lambda e: self.go("er", er_mode=k))(k)) for k, l in modes],
                     spacing=2, wrap=True)
        body = {"er": self.er_diagrams, "tables": self.er_tables, "rules": self.er_rules}[self.er_mode]()
        return ft.Column([sel, ft.Container(height=8), body], spacing=0, expand=True)

    def er_diagrams(self):
        figs = diagrams.ER_FIGURES
        cur = next((f for f in figs if f["id"] == self.er_fig), figs[0])
        row = []
        for dk, dl in tables.DOMAINS:
            row.append(txt(dl, FS_SUB, SUB))
            for f in figs:
                if f["domain"] == dk:
                    row.append(tab_item(f["title"], f["id"] == cur["id"],
                                        (lambda k: lambda e: self.go("er", er_fig=k))(f["id"]), FS_SUB))
            row.append(ft.Container(width=12))
        dv = DiagramView(self.page, cur["svg"], cur["width"], cur["height"])
        tlinks = ft.Row([txt("テーブル定義：", FS_SUB, SUB)] +
                        [link(TBL[p]["jp"], (lambda x: lambda e: self.open_table(x))(p), FS_SUB) for p in cur["tables"] if p in TBL],
                        wrap=True, spacing=8)
        return ft.Column([ft.Row(row, wrap=True, spacing=2, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                          ft.Container(height=6), dv.toolbar(), ft.Container(height=8), dv.area, ft.Container(height=6),
                          txt(cur["caption"], FS_SMALL, SUB), tlinks], spacing=0, expand=True)

    def er_tables(self):
        lst = ft.ListView(spacing=0, expand=True)
        count = txt("", FS_SMALL, SUB)
        detail = ft.Container(expand=True, padding=ft.Padding.only(left=20))

        def hit(t, q):
            if self.tbl_domain != "all" and t["domain"] != self.tbl_domain:
                return False
            if not q:
                return True
            hay = " ".join([t["phys"], t["jp"], t["note"]] + [c["phys"] + " " + c["jp"] for c in t["columns"]]).lower()
            return q in hay

        def pick(name):
            def h(e):
                self.sel_table = name
                fill()
                self.page.update()
            return h

        def fill():
            q = self.tbl_query.strip().lower()
            found = [t for t in tables.TABLES if hit(t, q)]
            if self.sel_table not in [t["phys"] for t in found]:
                self.sel_table = found[0]["phys"] if found else None
            lst.controls = []
            for t in found:
                s_ = t["phys"] == self.sel_table
                lst.controls.append(ft.Container(
                    ft.Column([txt(t["jp"] + ("（ビュー）" if t["kind"] == "view" else ""), FS_BODY, bold=s_),
                               txt(t["phys"], FS_SMALL, SUB)], spacing=0),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=7), bgcolor=SELECTED_BG if s_ else None,
                    border=ft.Border.only(bottom=ft.BorderSide(1, LINE)), ink=True, on_click=pick(t["phys"])))
            count.value = f"{len(found)} 件"
            detail.content = (self.table_detail(TBL[self.sel_table]) if self.sel_table
                              else txt("該当する表がありません", FS_BODY, SUB))

        def on_q(e):
            self.tbl_query = e.control.value or ""
            fill()
            self.page.update()

        field = ft.TextField(value=self.tbl_query, hint_text="表名・列名で検索", on_change=on_q,
                             prefix_icon=ft.Icons.SEARCH, text_size=FS_BODY, dense=True,
                             border_color=LINE_STRONG, focused_border_color=PRIMARY, border_radius=RADIUS)
        doms = ft.Row([tab_item(l, k == self.tbl_domain, (lambda k: lambda e: self.go("er", tbl_domain=k))(k), FS_SMALL + 1, pad=8)
                       for k, l in [("all", "すべて")] + list(tables.DOMAINS)], spacing=0, wrap=True)
        fill()
        left = ft.Container(ft.Column([field, doms, count, lst], spacing=6, expand=True), width=330)
        return ft.Row([left, ft.Container(width=1, bgcolor=LINE), detail],
                      expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    def table_detail(self, t):
        kind = "ビュー" if t["kind"] == "view" else "テーブル"
        out = [ft.Row([txt(t["jp"], FS_H1, bold=True, selectable=True), txt(t["phys"], FS_H2, SUB, selectable=True)],
                      wrap=True, spacing=14, vertical_alignment=ft.CrossAxisAlignment.END),
               txt(f"{DOMAIN_LABEL[t['domain']]}　／　{kind}　／　列 {len(t['columns'])}"
                   + ("（ほかに共通7列）" if t["kind"] == "table" else ""), FS_SUB, SUB)]
        if t["note"]:
            out += [ft.Container(height=6), txt(t["note"], FS_BODY, selectable=True)]
        out.append(ft.Container(height=10))
        rows = []
        for c in t["columns"]:
            codes = "\n".join(f"{cd}　{ja}" for cd, ja in c["codes"])
            ref = None
            if c["ref"]:
                rt = c["ref"].split(".")[0]
                ref = ft.Column([txt(c["desc"], FS_SUB, selectable=True),
                                 link(f"{TBL[rt]['jp']}の定義へ", (lambda x: lambda e: self.open_table(x))(rt), FS_SUB)], spacing=0) \
                    if rt in TBL and rt != t["phys"] else None
            rows.append([txt(c["jp"], FS_SUB + 1, bold=bool(c["key"] and "PK" in c["key"]), selectable=True),
                         ft.Column([txt(c["phys"], FS_SUB + 1, selectable=True), txt(c["type"], FS_SMALL, SUB)], spacing=0),
                         ft.Column([txt(c["key"], FS_SUB + 1)] + ([txt("必須", FS_SMALL, SUB)] if c["not_null"] else []), spacing=0),
                         codes, ref or c["desc"]])
        out.append(table(["論理名", "物理名・型", "キー", "区分値", "説明"], rows, [5, 8, 3, 6, 8]))
        if t["uniques"]:
            out.append(heading("一意キー（SAKUJO_FLG＝0 の行だけ）", FS_BODY + 1))
            for u in t["uniques"]:
                out.append(txt("（" + "、".join(u) + "）", FS_SUB + 1, selectable=True))
        if t["checks"]:
            out.append(heading("その他の制約", FS_BODY + 1))
            for ck in t["checks"]:
                out.append(txt(ck, FS_SUB + 1, selectable=True))
        if t["sql"]:
            out.append(heading("ビューの定義", FS_BODY + 1))
            out.append(ft.Container(txt(t["sql"], FS_SUB, selectable=True), bgcolor="#f6f7f8", padding=12,
                                    border_radius=RADIUS))
        if t["kind"] == "table":
            out.append(ft.Container(height=10))
            out.append(ft.Row([txt("共通7列（TOUROKUSHA ほか）は全テーブルに付く。", FS_SUB, SUB),
                               link("共通7列・命名規約", lambda e: self.go("er", er_mode="rules"), FS_SUB)], wrap=True))
        figs = [f for f in diagrams.ER_FIGURES if t["phys"] in f["tables"]]
        if figs:
            out.append(ft.Row([txt("ER図：", FS_SUB, SUB)] +
                              [link(f["title"], (lambda k: lambda e: self.go("er", er_mode="er", er_fig=k))(f["id"]), FS_SUB) for f in figs],
                              wrap=True))
        return ft.Column(out, spacing=2, scroll=ft.ScrollMode.AUTO, expand=True)

    def er_rules(self):
        out = [heading("全テーブル共通の7列"),
               table(["論理名", "物理名", "型", "既定値", "内容"],
                     [[c["jp"], c["phys"], c["type"], c["default"] or "", c["desc"]] for c in tables.COMMON_COLUMNS],
                     [2, 3, 2, 2, 6]),
               heading("共通列の扱い"),
               table(["項目", "決めごと"], [[r["item"], r["rule"]] for r in tables.COMMON_RULES], [2, 8]),
               heading("命名規約"),
               table(["項目", "規約", "例"], [[r["item"], r["rule"], r["example"]] for r in tables.NAMING], [2, 6, 4]),
               heading("設計規約"),
               table(["項目", "決めごと", "例"], [[r["item"], r["rule"], r["example"]] for r in tables.CONVENTIONS], [2, 6, 4]),
               heading("整合性の制約"),
               table(["制約", "内容", "守り方"], [[r["item"], r["rule"], r["how"]] for r in tables.CONSTRAINTS], [3, 6, 2])]
        return ft.Column(out, spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)


async def build(ctx, params: dict) -> ft.Control:
    _sync_theme()
    v = DocsViewer(ctx, params)
    return v.root
