"""トレーサビリティ照会：起点の現品票から後方（どこから来たか）／前方（どこへ行ったか）の系譜を図で見る。

図＝services.trace.keifu_zu の結果から SVG を作って ft.Image（bytes）で表示し、InteractiveViewer で拡大・パンする。
ノードの上に透明の押せる枠を重ねて選べるようにし、右にロットの一覧と詳細（trace.node_shousai）を置く。
前方のときは「影響ロットを一括保留」（trace.eikyou_ikkatsu_horyuu。確認ダイアログつき）。
"""
from __future__ import annotations

import html
import math

import flet as ft

from genpin.schema import codes
from genpin.services import master, trace

from .. import components as C
from .. import theme as T

ROUTE = "/trace"
TITLE = "トレース照会"
GROUP = "在庫・系譜"
ORDER = 40
ICON = ft.Icons.ACCOUNT_TREE_OUTLINED
KENGEN = [("TRACE", "READ")]   # 権限で出し分けるときに必要な権限（どれか1つ。services/kengen.py）
CARD = False          # 自分で白い面を持つ（シェルのカードに載せない）

FONT = "NotoSansJP"
# 図の色（SVG は CSS 変数が使えないので具体色）
INK, INK2, LINE, ACCENT = "#1f2328", "#5b6470", "#c9d0d8", "#0b6b73"   # ACCENT は標準テーマの主操作色（描くときは _accent）
BAND = ["#f4f6f7", "#eaf3f4", "#f6f3ee"]
NODE_W, NODE_H = 208, 84
COL_GAP, ROW_GAP = 132, 22
BAND_PAD, LABEL_W, TOP = 14, 0, 12

# 辺の線種（加工・組立・選別＝実線、分割・統合＝点線、法人間・有償支給＝主操作色の破線）
EDGE_STYLE = {
    "PROC": (INK, 1.6, None), "ASSY": (INK, 2.4, None), "SORT": (INK, 1.6, None),
    "SPLIT": (INK2, 1.6, "3 4"), "MERGE": (INK2, 1.6, "3 4"),
    "INTERCO": (ACCENT, 2.6, "10 6"), "PAID_SUPPLY": (ACCENT, 2.2, "10 4 2 4"),
}



def _accent() -> str:
    """強調の色（今のテーマの主操作色。テーマを切り替えたら系譜図も合わせる）。"""
    return T.PRIMARY


def _edge_style(shubetsu: str) -> tuple:
    color, width, dash = EDGE_STYLE.get(shubetsu, (INK, 1.6, None))
    return (_accent() if color == ACCENT else color), width, dash

def esc(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def tw(s: str, size: float) -> float:
    """NotoSansJP の文字幅の概算。"""
    w = 0.0
    for ch in str(s):
        o = ord(ch)
        if o > 0x2E80:
            w += size
        elif ch in "il.,:;|!'()[] ":
            w += size * 0.32
        elif ch.isupper() or ch.isdigit() or ch in "_-=":
            w += size * 0.62
        else:
            w += size * 0.55
    return w


def clip(s: str, size: float, width: float) -> str:
    s = "" if s is None else str(s)
    if tw(s, size) <= width:
        return s
    while s and tw(s + "…", size) > width:
        s = s[:-1]
    return s + "…"


def arrow_head(p0, p1, size=11.0, width=8.0):
    (x0, y0), (x1, y1) = p0, p1
    ang = math.atan2(y1 - y0, x1 - x0)
    bx, by = x1 - size * math.cos(ang), y1 - size * math.sin(ang)
    nx, ny = -math.sin(ang) * width / 2, math.cos(ang) * width / 2
    return [(x1, y1), (bx + nx, by + ny), (bx - nx, by - ny)]


def state_text(n: dict) -> tuple[str, str]:
    """ノードの状態の短い文言と色。"""
    if n.get("sakujo_flg"):   # 取引の取消で無効にした現品票（起点に読んだとき。DESIGN_NOTES 226）
        return "無効", T.RED
    if n.get("horyuu_flg"):
        return "保留中", T.ORANGE
    if n.get("hinshitsu_joutai_kbn") == "FAIL":
        return "不合格", T.RED
    return codes.label("BUTSURI_JOUTAI_KBN", n.get("butsuri_joutai_kbn")) or "", INK2


# ---------------------------------------------------------------------------
# 図の配置と SVG
# ---------------------------------------------------------------------------
def layout(z: dict) -> dict:
    """段（sedai）を列、法人を横の帯にして並べる。戻り値: {'pos': {lot_id: (x, y)}, 'bands': [...], 'w', 'h'}"""
    nodes = z["nodes"]
    maxs = max((n["sedai"] for n in nodes), default=0)
    houjins = [h["houjin_cd"] for h in z["houjin"]] or sorted({n["houjin_cd"] for n in nodes})
    # 後方は 起点を右端（材料→製品の向きを左→右にそろえる）、前方は起点を左端
    col = {n["lot_id"]: (maxs - n["sedai"]) if z["houkou"] == "KOUKOU" else n["sedai"] for n in nodes}
    cells: dict[tuple[str, int], list[dict]] = {}
    for n in nodes:
        cells.setdefault((n["houjin_cd"], col[n["lot_id"]]), []).append(n)
    # 段の中の並び：親（または子）の並びの平均に近い順（交差を減らす簡易の重心法）
    order: dict[int, float] = {}
    nb: dict[int, list[int]] = {}
    for e in z["edges"]:
        nb.setdefault(e["ko_lot_id"], []).append(e["oya_lot_id"])
        nb.setdefault(e["oya_lot_id"], []).append(e["ko_lot_id"])
    for c in sorted({v for v in col.values()}, key=lambda c: (c if z["houkou"] == "ZENPOU" else -c)):
        for hcd in houjins:
            lst = cells.get((hcd, c), [])
            def key(n):
                ps = [order[x] for x in nb.get(n["lot_id"], []) if x in order]
                return (sum(ps) / len(ps) if ps else 0, n["genpinhyo_no"])
            lst.sort(key=key)
            for i, n in enumerate(lst):
                order[n["lot_id"]] = i
    bands, pos = [], {}
    y = TOP
    ncols = maxs + 1
    for bi, hcd in enumerate(houjins):
        rows = max([len(cells.get((hcd, c), [])) for c in range(ncols)] or [1]) or 1
        bh = 34 + rows * (NODE_H + ROW_GAP) - ROW_GAP + BAND_PAD * 2
        for c in range(ncols):
            for i, n in enumerate(cells.get((hcd, c), [])):
                pos[n["lot_id"]] = (24 + c * (NODE_W + COL_GAP), y + 34 + BAND_PAD + i * (NODE_H + ROW_GAP))
        name = next((h["houjin_mei"] for h in z["houjin"] if h["houjin_cd"] == hcd), "") or ""
        bands.append({"houjin_cd": hcd, "houjin_mei": name, "y": y, "h": bh, "color": BAND[bi % len(BAND)]})
        y += bh + 10
    w = 24 * 2 + ncols * NODE_W + (ncols - 1) * COL_GAP
    return {"pos": pos, "bands": bands, "w": max(w, 480), "h": y + 2}


def build_svg(z: dict, lay: dict, selected: int | None) -> str:
    W, Hh = lay["w"], lay["h"]
    pos = lay["pos"]
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{Hh}" viewBox="0 0 {W} {Hh}">',
         f'<rect x="0" y="0" width="{W}" height="{Hh}" fill="#ffffff"/>']
    for b in lay["bands"]:
        o.append(f'<rect x="4" y="{b["y"]}" width="{W - 8}" height="{b["h"]}" rx="4" fill="{b["color"]}" '
                 f'stroke="{LINE}" stroke-width="1"/>')
        o.append(f'<text x="16" y="{b["y"] + 24}" font-family="{FONT}" font-size="15" font-weight="bold" fill="{INK}">'
                 f'法人{esc(b["houjin_cd"])}　{esc(b["houjin_mei"])}</text>')
    # 辺（線 → 矢印の先端 → ラベル）
    labels = {}
    for e in z["edges"]:
        if e["oya_lot_id"] not in pos or e["ko_lot_id"] not in pos:
            continue
        x0, y0 = pos[e["oya_lot_id"]]
        x1, y1 = pos[e["ko_lot_id"]]
        color, width, dash = _edge_style(e["shubetsu"])
        if x1 > x0:
            p0 = (x0 + NODE_W, y0 + NODE_H / 2)
            p1 = (x1 - 2, y1 + NODE_H / 2)
            dx = (p1[0] - p0[0]) * 0.5
            d = f"M{p0[0]:.1f} {p0[1]:.1f} C{p0[0] + dx:.1f} {p0[1]:.1f} {p1[0] - dx:.1f} {p1[1]:.1f} {p1[0] - 10:.1f} {p1[1]:.1f}"
            head = arrow_head((p1[0] - 20, p1[1]), p1)
        else:  # 同じ列や逆向き（まれ）：上下に回す
            p0 = (x0 + NODE_W / 2, y0 + NODE_H)
            p1 = (x1 + NODE_W / 2, y1 - 2)
            d = f"M{p0[0]:.1f} {p0[1]:.1f} C{p0[0]:.1f} {p0[1] + 40:.1f} {p1[0]:.1f} {p1[1] - 40:.1f} {p1[0]:.1f} {p1[1] - 10:.1f}"
            head = arrow_head((p1[0], p1[1] - 20), p1)
        da = f' stroke-dasharray="{dash}"' if dash else ""
        o.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"{da}/>')
        o.append('<polygon points="' + " ".join(f"{x:.1f},{y:.1f}" for x, y in head) + f'" fill="{color}"/>')
        k = (e["ko_lot_id"], e["shubetsu"], e.get("hasseimoto_id"))
        if k not in labels:
            labels[k] = (e, p1, color)
    for e, p1, color in labels.values():
        lab = e["shubetsu_mei"] + (f"・{e['koutei_mei']}" if e.get("koutei_mei") else "")
        lab = clip(lab, 12, COL_GAP - 28)
        lw = tw(lab, 12) + 10
        lx, ly = p1[0] - 16 - lw, p1[1] - 26
        o.append(f'<rect x="{lx:.1f}" y="{ly:.1f}" width="{lw:.1f}" height="18" rx="3" fill="#ffffff" stroke="{color}" '
                 f'stroke-width="0.8"/>')
        o.append(f'<text x="{lx + 5:.1f}" y="{ly + 13.5:.1f}" font-family="{FONT}" font-size="12" fill="{color}">'
                 f'{esc(lab)}</text>')
    # ノード
    for n in z["nodes"]:
        if n["lot_id"] not in pos:
            continue
        x, y = pos[n["lot_id"]]
        kiten = n["genpinhyo_no"] == z["kiten"]
        sel = n["lot_id"] == selected
        stroke, sw = (_accent(), 3.2) if sel else ((_accent(), 2) if kiten else ("#9aa5ad", 1))
        dim = n["butsuri_joutai_kbn"] in ("CONSUMED", "SHIPPED", "SCRAPPED")
        o.append(f'<rect x="{x}" y="{y}" width="{NODE_W}" height="{NODE_H}" rx="5" fill="#ffffff" stroke="{stroke}" '
                 f'stroke-width="{sw}"/>')
        no = n["genpinhyo_no"]
        o.append(f'<text x="{x + 10}" y="{y + 26}" font-family="{FONT}" fill="{INK}" font-size="16" '
                 f'font-weight="bold">{esc(no)}</text>')
        if kiten:
            o.append(f'<text x="{x + NODE_W - 10}" y="{y + 20}" text-anchor="end" font-family="{FONT}" font-size="12" '
                     f'fill="{_accent()}">起点</text>')
        item = f"{n['itm_cd']} {n['sub1'] or ''}".strip()
        o.append(f'<text x="{x + 10}" y="{y + 48}" font-family="{FONT}" font-size="13" fill="{INK}">'
                 f'{esc(clip(item + "　" + (n["hinmoku_mei"] or ""), 13, NODE_W - 20))}</text>')
        st, stc = state_text(n)
        qty = f"{C.fmt_qty(n['genzai_suuryou'])} {n['tani']}"
        o.append(f'<text x="{x + 10}" y="{y + 70}" font-family="{FONT}" font-size="13" fill="{INK2 if dim else INK}">'
                 f'{esc(qty)}　法人{esc(n["houjin_cd"])}・{esc(n["shozai_kyoten_cd"])}</text>')
        o.append(f'<text x="{x + NODE_W - 10}" y="{y + 70}" text-anchor="end" font-family="{FONT}" font-size="13" '
                 f'fill="{stc}">{esc(st)}</text>')
    o.append("</svg>")
    return "".join(o)


def legend_svg() -> tuple[bytes, int]:
    items = [("加工・選別", "PROC"), ("組立", "ASSY"), ("分割・統合", "SPLIT"), ("法人間", "INTERCO"), ("有償支給", "PAID_SUPPLY")]
    x = 4
    o = []
    for lab, k in items:
        color, width, dash = _edge_style(k)
        da = f' stroke-dasharray="{dash}"' if dash else ""
        o.append(f'<path d="M{x} 12 L{x + 34} 12" stroke="{color}" stroke-width="{width}"{da}/>')
        o.append(f'<polygon points="{x + 42},12 {x + 32},7 {x + 32},17" fill="{color}"/>')
        o.append(f'<text x="{x + 48}" y="17" font-family="{FONT}" font-size="13" fill="{INK}">{lab}</text>')
        x += 48 + tw(lab, 13) + 22
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{x:.0f}" height="24" viewBox="0 0 {x:.0f} 24">'
           + "".join(o) + "</svg>")
    return svg.encode("utf-8"), round(x)


# ---------------------------------------------------------------------------
# 画面
# ---------------------------------------------------------------------------
class TraceShoukai:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.page = ctx.page
        self.kiten: str | None = params.get("genpinhyo_no") or params.get("no")
        self.lot_id_param = params.get("lot_id")
        self.houkou = "ZENPOU" if params.get("houkou") in ("ZENPOU", "zenpou", "forward") else "KOUKOU"
        self.z: dict | None = None
        self.lay: dict | None = None
        self.sel: int | None = None
        self.detail: dict | None = None
        self.side_tab = 0
        self.error = None
        self.scan = C.ScanField(ctx, "起点の現品票をスキャン", self.on_scan, candidates=self.kouho, key="trace_scan")
        self.head = ft.Container()
        self.graph = ft.Container(expand=True)
        self.side = ft.Container(width=360, bgcolor=T.SURFACE, border=T.border_left(),
                                 padding=ft.Padding.only(left=14, right=10, top=4, bottom=8))
        self.vw = self.vh = None
        self.base = 1.0
        self.width = None
        if C.is_fiori():
            # SAP Fiori風：上＝起点ロットの見出し（白い帯）、下＝Flexible Column Layout（左＝系譜の図＋一括保留の
            # フッター、右＝ロットの一覧／選んだロットの Object page）。列の並びは draw で組む（図が無いときは1列）
            self.side = ft.Container(expand=True)
            self.graph_col = ft.Column([self.graph], spacing=0, expand=True)
            self.cols = ft.Container(expand=True)
            self.root = ft.Container(C.fiori_page(self.cols, tabs=self.head, own_surface=True), expand=True,
                                     on_size_change=self.on_root_size)
            return
        self.root = ft.Container(ft.Column([
            ft.Container(self.head, padding=ft.Padding.only(left=16, right=16, top=12, bottom=10), bgcolor=T.SURFACE,
                         border=T.border_bottom()),
            ft.Row([self.graph, self.side], spacing=0, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH),
        ], spacing=0, expand=True), expand=True, bgcolor=T.SURFACE, border=T.border_all(), border_radius=T.RADIUS_CARD,
            shadow=T.SHADOW_CARD, clip_behavior=ft.ClipBehavior.HARD_EDGE, on_size_change=self.on_root_size)

    @property
    def narrow(self) -> bool:
        """本文の幅が狭い（左ナビを開いた 1024 幅など）とき：右の一覧を細く、図の操作を記号だけにする。"""
        return bool(self.width and self.width < 900)

    def on_root_size(self, e):
        if not e.width:
            return
        was = self.narrow
        self.width = e.width
        if was != self.narrow:
            try:
                self.draw()
            except Exception as ex:  # noqa: BLE001  (大きさの通知の中の例外でアプリ全体を止めない)
                self.ctx.log("trace-resize-error", repr(ex))

    # ---- データ ----
    async def kouho(self):
        rows = await trace.kiten_kouho(self.ctx.db)
        return [{"value": r["genpinhyo_no"], "label": r["genpinhyo_no"],
                 "sub": f"法人{r['houjin_cd']}　{r['itm_cd']} {r['sub1'] or ''}　{r['hinmoku_mei']}",
                 "trailing": codes.label("BUTSURI_JOUTAI_KBN", r["butsuri_joutai_kbn"])} for r in rows]

    async def load(self):
        if not self.kiten and self.lot_id_param:
            self.kiten = await C.run_guarded(self.ctx, lambda: trace.genpinhyo_no_of(self.ctx.db, self.lot_id_param))
        if self.kiten:
            await self.query(draw=False)

    async def query(self, draw=True):
        self.error = None
        self.z = None
        self.detail = None

        async def on_err(ge):
            self.error = ge

        z = await C.run_guarded(self.ctx, lambda: trace.keifu_zu(self.ctx.db, self.kiten, self.houkou), on_error=on_err)
        if z:
            self.z = z
            self.lay = layout(z)
            start = next((n for n in z["nodes"] if n["genpinhyo_no"] == z["kiten"]), None)
            self.sel = start["lot_id"] if start else None
            self.ctx.log("trace", {"kiten": z["kiten"], "houkou": self.houkou, "nodes": len(z["nodes"]),
                                   "edges": len(z["edges"]), "houjin": [h["houjin_cd"] for h in z["houjin"]],
                                   "sedai": max((n["sedai"] for n in z["nodes"]), default=0)})
            await self.load_detail(draw=False)
        if draw:
            self.draw()

    async def load_detail(self, draw=True):
        n = self.node(self.sel)
        self.detail = None
        if n:
            self.detail = await C.run_guarded(self.ctx, lambda: trace.node_shousai(self.ctx.db, n["genpinhyo_no"]))
        if draw:
            self.draw_side()
            self.draw_graph_image()

    def node(self, lot_id):
        if not self.z:
            return None
        return next((n for n in self.z["nodes"] if n["lot_id"] == lot_id), None)

    # ---- 操作 ----
    async def on_scan(self, v: str):
        self.kiten = v.strip().upper()
        await self.query()

    async def set_houkou(self, h):
        if h == self.houkou:
            return
        self.houkou = h
        if self.kiten:
            await self.query()
        else:
            self.draw()

    async def pick(self, lot_id):
        self.sel = lot_id
        self.side_tab = 1
        n = self.node(lot_id)
        self.ctx.log("trace-node", n["genpinhyo_no"] if n else lot_id)
        await self.load_detail()

    async def retrace(self):
        n = self.node(self.sel)
        if n:
            self.kiten = n["genpinhyo_no"]
            await self.query()

    def ikkatsu_horyuu(self):
        z = self.z
        targets = [n for n in z["nodes"] if n["horyuu_taishou"]]
        if not targets:
            return
        riyuu_items = codes.CODES["HORYUU_RIYUU_KBN"]
        state = {"riyuu": "QUALITY"}
        bikou = C.text_input(f"影響調査（起点 {z['kiten']}）", hint="理由（画面に出す説明）", width=580, key="horyuu_bikou")
        riyuu_row = ft.Row(spacing=T.GAP)

        def draw_riyuu():
            riyuu_row.controls = [C.button(lbl, (lambda c=c: set_riyuu(c)), selected=state["riyuu"] == c, height=52,
                                           width=132, key=f"riyuu_{c}") for c, lbl, _ in riyuu_items]

        def set_riyuu(c):
            state["riyuu"] = c
            draw_riyuu()
            dlg.update()

        draw_riyuu()
        lots = ft.Column([C.txt(f"{n['genpinhyo_no']}　{n['itm_cd']} {n['sub1'] or ''}　"
                                f"{C.fmt_qty(n['genzai_suuryou'])} {n['tani']}　法人{n['houjin_cd']}・{n['shozai_kyoten_cd']}",
                                T.FS_SUB) for n in targets], spacing=4, scroll=ft.ScrollMode.AUTO, height=min(180, 24 * len(targets)))

        async def ok():
            C.close_dialog(self.ctx)
            r = await C.run_guarded(self.ctx, lambda: trace.eikyou_ikkatsu_horyuu(
                self.ctx.db, self.ctx.user["user_cd"], z["kiten"], houkou="ZENPOU", horyuu_riyuu_kbn=state["riyuu"],
                bikou=(bikou.value or "").strip() or None))
            if r is not None:
                self.ctx.log("ikkatsu-horyuu", {"horyuu": r["horyuu"], "sumi": r["sumi"]})
                msg = f"{len(r['horyuu'])}ロットを保留にしました"
                if r["sumi"]:
                    msg += f"（すでに保留中 {len(r['sumi'])}）"
                if r.get("shukka"):
                    msg += "。出荷済の行き先：" + "、".join(sorted({s["torihikisaki_mei"] or s["aite_houjin_cd"] or ""
                                                               for s in r["shukka"]}))
                self.ctx.notify(msg + C.jidou_kaijo_bun(r.get("jidou_kaijo")), "warn" if r.get("jidou_kaijo") else "info")
                await self.query()

        content = ft.Column([
            C.txt(f"前方トレースの {len(targets)} ロット（未出荷・未消費）を保留にします。", T.FS_BODY),
            ft.Container(lots, border=T.border_all(), border_radius=T.RADIUS, padding=10),
            C.txt("保留の理由", T.FS_SUB, color=T.SUB, bold=True), riyuu_row,
            C.txt("説明", T.FS_SUB, color=T.SUB, bold=True), bikou,
        ], spacing=10, tight=True)
        dlg = ft.AlertDialog(
            modal=True, title=C.txt("影響ロットを一括保留", T.FS_H2, bold=True), content=ft.Container(content, width=600),
            actions=[C.outline_button("やめる", lambda: C.close_dialog(self.ctx), width=140, key="dlg_cancel"),
                     C.button(f"{len(targets)}ロットを保留", ok, kind="danger", width=220, key="dlg_ok")],
            actions_alignment=ft.MainAxisAlignment.END, shape=ft.RoundedRectangleBorder(radius=T.RADIUS),
            bgcolor=T.SURFACE)
        self.page.show_dialog(dlg)

    # ---- 描画 ----
    def update(self, *ctrls):
        for c in ctrls or (self.root,):
            try:
                c.update()
            except Exception:  # noqa: BLE001  (まだページに載っていない)
                pass

    def draw(self):
        self.draw_head()
        self.draw_graph()
        self.draw_side()
        if C.is_fiori():
            foot = self.ikkatsu_footer()
            self.graph_col.controls = [self.graph] + ([foot] if foot else [])
            self.cols.content = C.fcl(self.graph_col, self.side if self.z else None, ratio=(65, 35))
        self.update()
        C.after_body_update(self.head)   # 送った後、作り直した部品・使い続ける部品を整える（C.update_body。DESIGN_NOTES 275・278）

    def ikkatsu_button(self) -> ft.Control | None:
        """前方トレースのときの「影響ロットを一括保留」（後方・図なしは None）。"""
        z = self.z
        if self.houkou != "ZENPOU" or not z:
            return None
        n = z["horyuu_taishou_suu"]
        return C.button("影響ロットを一括保留", self.ikkatsu_horyuu, kind="danger", disabled=n == 0,
                        sub=f"未出荷・未消費 {n}ロット", key="btn_ikkatsu", height=56, width=220)

    def ikkatsu_footer(self) -> ft.Control | None:
        """SAP Fiori風：一括保留は系譜の列のフッター（終える操作）。"""
        b = self.ikkatsu_button()
        return C.footer_bar([b]) if b is not None else None

    def draw_head(self):
        z = self.z
        dirs = ft.Row([
            C.button("さかのぼる", lambda: self.set_houkou("KOUKOU"), selected=self.houkou == "KOUKOU",
                     sub="後方" if self.narrow else "何から作ったか（後方）",
                     key="btn_koukou", height=56, width=124 if self.narrow else 176),
            C.button("先をたどる", lambda: self.set_houkou("ZENPOU"), selected=self.houkou == "ZENPOU",
                     sub="前方" if self.narrow else "どこへ行ったか（前方）",
                     key="btn_zenpou", height=56, width=124 if self.narrow else 176),
        ], spacing=T.GAP)
        top = [ft.Container(self.scan.control, expand=True), dirs]
        if C.is_fiori():
            self.draw_head_fiori(top)
            return
        ikkatsu = self.ikkatsu_button()
        if ikkatsu is not None and not self.narrow:
            top.append(ikkatsu)
        lines: list[ft.Control] = [ft.Row(top, spacing=T.GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER)]
        if z:
            lines.append(ft.Row([
                C.txt("起点", T.FS_SUB, color=T.SUB),
                C.genpin_no(z["kiten"], T.FS_H2),
                C.txt(self.summary_text(), T.FS_BODY, key="trace_summary", expand=True, max_lines=2),
                *([ikkatsu] if ikkatsu is not None and self.narrow else []),
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        if self.error is not None:
            lines.append(C.error_to_panel(self.error))
        # key つきで載せる（使い続けるスキャン欄を送り直さない。C.set_body。DESIGN_NOTES 275）
        C.set_body(self.head, ft.Column(lines, spacing=10, tight=True), "trace_head", expand=False)

    def summary_text(self) -> str:
        """「後方トレース：12ロット　法人A 10、法人B 2　4段」"""
        z = self.z
        cnt: dict = {}
        for n in z["nodes"]:
            cnt[n["houjin_cd"]] = cnt.get(n["houjin_cd"], 0) + 1
        hj = "、".join(f"法人{k} {v}" for k, v in sorted(cnt.items()))
        return (f"{'後方' if self.houkou == 'KOUKOU' else '前方'}トレース：{len(z['nodes'])}ロット　{hj}　"
                f"{max((n['sedai'] for n in z['nodes']), default=0) + 1}段")

    def draw_head_fiori(self, top: list):
        """SAP Fiori風の見出し：起点のスキャンと方向の選択の帯、その下に起点ロットの Object page の見出し。"""
        z = self.z
        lines: list[ft.Control] = [ft.Container(ft.Row(top, spacing=T.GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                                                padding=ft.Padding.only(left=8, right=4, top=10, bottom=10))]
        if z:
            k = next((n for n in z["nodes"] if n["genpinhyo_no"] == z["kiten"]), None) or {}
            st, _ = state_text(k) if k else ("", INK2)
            tags = [C.badge("後方トレース" if self.houkou == "KOUKOU" else "前方トレース", "primary")]
            if st:
                tags.append(C.badge(st, "error" if k.get("hinshitsu_joutai_kbn") == "FAIL"
                                    else "warn" if k.get("horyuu_flg") else "neutral"))
            attrs = [("品目", ft.Column([C.txt(f"{k.get('itm_cd') or ''} {k.get('sub1') or ''}".strip(), T.FS_BODY, bold=True),
                                         C.txt(k.get("hinmoku_mei") or "", T.FS_SMALL, color=T.SUB)], spacing=0, tight=True)),
                     ("数量", f"{C.fmt_qty(k.get('genzai_suuryou'))} {k.get('tani') or ''}".strip()),
                     ("所在", f"法人{k.get('houjin_cd') or ''}・{k.get('shozai_kyoten_cd') or ''}")] if k else None
            title = ft.Column([C.genpin_no(z["kiten"], T.FS_H1),
                               C.txt(self.summary_text(), T.FS_SUB, color=T.SUB, key="trace_summary", max_lines=2)],
                              spacing=0, tight=True)
            lines.append(C.object_header(title, tags=tags, attrs=attrs))
        if self.error is not None:
            lines.append(ft.Container(C.error_to_panel(self.error), padding=ft.Padding.only(left=8, right=8, bottom=10)))
        C.set_body(self.head, ft.Column(lines, spacing=0, tight=True), "trace_head_f", expand=False)

    def draw_graph(self):
        z = self.z
        if not z:
            self.graph.content = ft.Container(
                C.next_step("調べたいロットの現品票をスキャンしてください（そこから材料・出荷先をたどります）")
                if not self.error else C.empty_state(""),
                padding=24, alignment=ft.Alignment.TOP_LEFT)
            return
        self.vw = self.vh = None   # 新しい図：表示域の大きさが届いたら倍率を合わせ直す
        self.img = ft.Image(src=build_svg(z, self.lay, self.sel).encode("utf-8"), fit=ft.BoxFit.FILL)
        self.hits = ft.Stack()
        self.canvas = ft.Stack([self.img, self.hits])
        # InteractiveViewer はホイールでの縮小を「中身＋boundary_margin が表示域より小さくならない」所で止める。
        # 図（img）だけだと表示域より小さい向きがあり、その下限が今の倍率より上になってホイールで元に戻せない。
        # そこで図を表示域以上の大きさの枠（frame、左上寄せ）に入れる（大きさは apply_base／set_base で合わせる）。
        self.frame = ft.Container(self.canvas, alignment=ft.Alignment.TOP_LEFT)
        self.viewer = ft.InteractiveViewer(content=self.frame, constrained=False, min_scale=0.2, max_scale=6,
                                           scale_factor=800, boundary_margin=ft.Margin.all(60))
        self.apply_base(self.base)
        def tb(label, fn, icon, key):
            if self.narrow:   # 狭いときは記号だけ（ツールチップに名前）
                return ft.Container(ft.Icon(icon, size=24, color=T.TEXT), width=52, height=52, alignment=ft.Alignment.CENTER,
                                    border=T.border_all(T.LINE_STRONG), border_radius=T.RADIUS, bgcolor=T.SURFACE,
                                    on_click=lambda e: C.spawn(fn), ink=True, tooltip=label, key=key)
            return C.button(label, fn, icon=icon, height=52, key=key)

        tools = ft.Row([
            tb("拡大", lambda: self.zoom(1.25), ft.Icons.ZOOM_IN, "g_zoomin"),
            tb("縮小", lambda: self.zoom(0.8), ft.Icons.ZOOM_OUT, "g_zoomout"),
            tb("全体表示", self.fit, ft.Icons.FIT_SCREEN, "g_fit"),
            tb("等倍", lambda: self.set_base(1.0), ft.Icons.CROP_FREE, "g_one"),
        ], spacing=T.GAP)
        lg, lw = legend_svg()
        k = 0.72 if self.narrow else 1.0
        legend = ft.Container(ft.Image(src=lg, width=round(lw * k), height=round(24 * k)), left=8, bottom=6, bgcolor="#ffffff",
                              padding=ft.Padding.symmetric(horizontal=6, vertical=4), border=T.border_all(),
                              border_radius=T.RADIUS)
        area = ft.Container(ft.Stack([self.viewer, legend], expand=True), expand=True, bgcolor="#ffffff",
                            clip_behavior=ft.ClipBehavior.HARD_EDGE, on_size_change=self.on_size)
        self.graph.content = ft.Column([ft.Container(tools, padding=ft.Padding.only(left=12, top=10, bottom=8)), area],
                                       spacing=0, expand=True)

    def draw_graph_image(self):
        if not self.z or not hasattr(self, "img"):
            return
        self.img.src = build_svg(self.z, self.lay, self.sel).encode("utf-8")
        self.update(self.img)

    def apply_base(self, b):
        self.base = b
        lay = self.lay
        self.img.width = round(lay["w"] * b)
        self.img.height = round(lay["h"] * b)
        self.canvas.width, self.canvas.height = self.img.width, self.img.height
        self.hits.width, self.hits.height = self.img.width, self.img.height
        self.frame.width = max(self.img.width, round(self.vw or 0))
        self.frame.height = max(self.img.height, round(self.vh or 0))
        self.hits.controls = [
            ft.Container(left=x * b, top=y * b, width=NODE_W * b, height=NODE_H * b, bgcolor="#00000000",
                         border_radius=T.RADIUS, on_click=(lambda e, i=lid: C.spawn(self.pick, i)),
                         key=f"node_{lid}")
            for lid, (x, y) in lay["pos"].items()]

    def fit_scale(self):
        """全体が入る倍率（等倍まで）。"""
        if not self.vw or not self.lay:
            return 1.0
        return max(0.2, min(1.0, (self.vw - 24) / self.lay["w"], (self.vh - 40) / self.lay["h"]))

    def read_scale(self):
        """最初の倍率：全体が入る倍率（段の多い系譜でも全体の形が見える。細部は拡大か右の一覧で）。"""
        return self.fit_scale()

    async def show_kiten(self):
        """後方トレースは起点が右端にあるので、はみ出すときは右端が見えるようにずらす。"""
        if not self.z or self.houkou != "KOUKOU" or not self.vw:
            return
        over = self.lay["w"] * self.base - (self.vw - 24)
        if over > 0:
            try:
                await self.viewer.pan(-over)
            except Exception as ex:  # noqa: BLE001
                self.ctx.log("pan-error", str(ex))

    async def set_base(self, b):
        self.apply_base(b)
        self.update(self.frame)
        try:
            await self.viewer.reset()
        except Exception:  # noqa: BLE001
            pass

    async def fit(self):
        await self.set_base(self.fit_scale())

    async def zoom(self, f):
        try:
            await self.viewer.zoom(f)
        except Exception as ex:  # noqa: BLE001
            self.ctx.log("zoom-error", str(ex))

    async def on_size(self, e):
        """図の表示域の大きさが届いたとき（新しい図の最初の1回）に倍率を合わせる。例外は記録だけ（アプリを止めない）。"""
        try:
            if not e.width or not e.height:
                return
            first = self.vw is None
            self.vw, self.vh = e.width, e.height
            if not first:   # 表示域の大きさが変わった：枠を表示域以上に保つ（倍率はそのまま）
                self.apply_base(self.base)
                self.update(self.frame)
            if first:
                vw, vh = e.width, e.height
                await self.set_base(self.read_scale())
                await self.show_kiten()
                self.ctx.log("trace-graph", {"view": [round(vw), round(vh)], "base": round(self.base, 3),
                                             "svg": [self.lay["w"], self.lay["h"]] if self.lay else None})
        except Exception as ex:  # noqa: BLE001
            self.ctx.log("trace-size-error", repr(ex))

    def draw_side(self):
        z = self.z
        if not z:
            self.side.content = None
            self.side.visible = False
            self.update(self.side)
            return
        self.side.visible = True
        tabs = C.tabs([("ロット", len(z["nodes"])), ("詳細", None)], self.side_tab, self.set_side_tab)
        body = self.side_list() if self.side_tab == 0 else self.side_detail()
        if C.is_fiori():   # 右の列：タブ（ロットの一覧／選んだロットの Object page）。幅は fcl の比
            if self.side_tab == 0:
                body = ft.Container(body, padding=ft.Padding.symmetric(horizontal=12))
            self.side.content = ft.Column([ft.Container(tabs, padding=ft.Padding.only(left=8, right=8, top=4)),
                                           ft.Container(body, expand=True)], spacing=6, expand=True)
            self.update(self.side)
            return
        self.side.width = 300 if self.narrow else 360
        self.side.content = ft.Column([tabs, ft.Container(body, expand=True)], spacing=6, expand=True)
        self.update(self.side)

    def set_side_tab(self, i):
        self.side_tab = i
        self.draw_side()

    def side_list(self) -> ft.Control:
        z = self.z
        rows = []
        for n in sorted(z["nodes"], key=lambda n: (n["sedai"], n["houjin_cd"], n["genpinhyo_no"])):
            st, stc = state_text(n)
            rows.append(C.list_row(
                C.genpin_no(n["genpinhyo_no"], T.FS_BODY + 1),
                subtitle=f"{self.sedai_text(n['sedai'])}　法人{n['houjin_cd']}　{n['itm_cd']} {n['sub1'] or ''}　"
                         f"{C.fmt_qty(n['genzai_suuryou'])} {n['tani']}"
                         + (f"　仕入先ロット {n['shiiresaki_lot_no']}" if n.get("shiiresaki_lot_no") else ""),
                trailing=C.txt(st, T.FS_SMALL, color=stc), selected=n["lot_id"] == self.sel,
                on_click=(lambda i=n["lot_id"]: self.pick(i)), key=f"lot_{n['genpinhyo_no']}"))
        return ft.Column(rows, spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)

    def sedai_text(self, n: int) -> str:
        if n == 0:
            return "起点"
        return f"{n}段{'前' if self.houkou == 'KOUKOU' else '先'}"

    def side_detail(self) -> ft.Control:
        d = self.detail
        if not d:
            return C.empty_state("ロットを選んでください")
        lot = d["lot"]
        n = self.node(self.sel) or {}
        st = [codes.label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"]),
              "品質 " + (codes.label("HINSHITSU_JOUTAI_KBN", lot["hinshitsu_joutai_kbn"]) or "")]
        if lot.get("koutei_joutai_kbn"):
            st.append("工程 " + codes.label("KOUTEI_JOUTAI_KBN", lot["koutei_joutai_kbn"]))
        if lot.get("sakujo_flg"):   # 取引の取消で無効にした現品票（DESIGN_NOTES 201・224・226）
            st.insert(0, "無効")
        shozai = f"{lot['shozai_kyoten_cd']} {lot['shozai_kyoten_mei']}"
        if lot.get("shozai_hokan_basho_mei"):
            shozai += f"　{lot['shozai_hokan_basho_mei']}"
        horyuu_line = None
        if lot.get("horyuu_flg"):
            hr = [h for h in d["horyuu"] if not h.get("kaijo_nichiji")]
            why = "、".join(f"{codes.label('HORYUU_RIYUU_KBN', h['horyuu_riyuu_kbn'])}：{h['bikou'] or ''}" for h in hr)
            horyuu_line = C.status_line("保留中", "warn", sub=why or None)
        ukeire = self.ukeire_text(d.get("ukeire"))
        retrace = C.button("このロットを起点にする", self.retrace, height=52, key="btn_retrace")
        jisseki, kensa, henkan = self.detail_items(d)
        if C.is_fiori():
            # Object page：見出し（番号・品目・状態の札・要点。右に「このロットを起点にする」）、セクション
            hs = lot["hinshitsu_joutai_kbn"]
            tags = [C.badge(codes.label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"]) or "", "neutral"),
                    C.badge("品質 " + (codes.label("HINSHITSU_JOUTAI_KBN", hs) or ""),
                            "ok" if hs == "PASS" else "error" if hs == "FAIL" else "neutral")]
            if lot.get("koutei_joutai_kbn"):
                tags.append(C.badge("工程 " + codes.label("KOUTEI_JOUTAI_KBN", lot["koutei_joutai_kbn"]), "primary"))
            if lot.get("horyuu_flg"):
                tags.append(C.badge("保留中", "warn"))
            if lot.get("sakujo_flg"):
                tags.insert(0, C.badge("無効", "warn"))
            header = C.object_header(
                C.genpin_no(lot["genpinhyo_no"], T.FS_H1, key="detail_no"),
                sub=f"{lot['itm_cd']} {lot['sub1'] or ''}　{lot['hinmoku_mei']}", tags=tags,
                attrs=[("数量", f"{C.fmt_qty(lot['genzai_suuryou'])} {lot['tani']}"),
                       ("所有", f"法人{lot['houjin_cd']}" + (f" {n.get('houjin_mei')}" if n.get("houjin_mei") else "")),
                       ("所在", shozai)] + ([("受入", ukeire)] if ukeire else [])
                + ([("製造指示", lot["seizou_shiji_no"])] if lot.get("seizou_shiji_no") else []),
                actions=[retrace])
            secs: list[ft.Control] = [C.obj_section("工程実績", jisseki, count=len(d["koutei_jisseki"])),
                                      C.obj_section("検査結果", kensa, count=len(d["kensa_kekka"]))]
            if henkan:
                secs.append(C.obj_section("このロットを作った変換", henkan))
            return C.object_page(header, secs, top=[horyuu_line] if horyuu_line else None)
        out: list[ft.Control] = [
            C.genpin_no(lot["genpinhyo_no"], T.FS_NO - 2, key="detail_no"),
            C.txt(f"{lot['itm_cd']} {lot['sub1'] or ''}　{lot['hinmoku_mei']}", T.FS_BODY),
            C.txt(f"{C.fmt_qty(lot['genzai_suuryou'])} {lot['tani']}　所有 法人{lot['houjin_cd']}"
                  + (f" {n.get('houjin_mei')}" if n.get("houjin_mei") else ""), T.FS_BODY),
            C.label_value("所在", shozai),
            C.label_value("状態", "　".join(st)),
        ]
        if ukeire:
            out.append(C.label_value("受入", ukeire))
        if lot.get("seizou_shiji_no"):
            out.append(C.label_value("製造指示", lot["seizou_shiji_no"]))
        if horyuu_line:
            out.append(horyuu_line)
        out.append(retrace)
        out.append(ft.Container(height=4))
        out.append(C.section_title("工程実績", size=T.FS_BODY + 1))
        out.extend(jisseki)
        out.append(C.section_title("検査結果", size=T.FS_BODY + 1))
        out.extend(kensa)
        if henkan:
            out.append(C.section_title("このロットを作った変換", size=T.FS_BODY + 1))
            out.extend(henkan)
        return ft.Column(out, spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    @staticmethod
    def ukeire_text(u: dict | None) -> str | None:
        """受け入れたロットの受入元（仕入先・仕入先ロット番号・受入番号）。受入でないロットは None。"""
        if not u:
            return None
        moto = (f"{u['torihikisaki_cd']} {u['torihikisaki_mei'] or ''}".strip() if u.get("torihikisaki_cd")
                else f"法人{u['aite_houjin_cd']}" if u.get("aite_houjin_cd") else codes.label("UKEIREMOTO_KBN", u["ukeiremoto_kbn"]))
        parts = [moto]
        if u.get("shiiresaki_lot_no"):
            parts.append(f"仕入先ロット {u['shiiresaki_lot_no']}")
        parts.append(f"{u['ukeire_no']}（{C.fmt_dt(u['ukeire_nichiji'])}）")
        if u.get("joutai_kbn") == "CANCELLED":   # 取り消した受入（DESIGN_NOTES 224）
            parts.append(f"取消（理由：{u.get('torikeshi_riyuu') or '—'}）")
        return "　".join(parts)

    @staticmethod
    def detail_items(d: dict) -> tuple[list, list, list]:
        """ロットの詳細の中身（工程実績・検査結果・作った変換の行）。標準と SAP Fiori風で同じものを使う。"""
        jisseki: list[ft.Control] = []
        if not d["koutei_jisseki"]:
            jisseki.append(C.txt("ありません", T.FS_SUB, color=T.SUB))
        for j in d["koutei_jisseki"]:
            jt = codes.label("T_KOUTEI_JISSEKI.JOUTAI_KBN", j["joutai_kbn"])
            lines = [C.txt(f"{j['step_no']} {j['koutei_mei']}　{j['kyoten_cd']}　{jt}", T.FS_BODY, bold=True),
                     C.txt(f"開始 {C.fmt_dt(j['chakushu_nichiji'])}　完了 {C.fmt_dt(j['kanryou_nichiji']) or '—'}", T.FS_SUB),
                     C.txt(f"作業者 {'、'.join(j['sagyousha']) or '—'}　装置 {'、'.join(j['souchi']) or '—'}", T.FS_SUB)]
            if j.get("ryouhin_suu") is not None:
                f = f"良品 {C.fmt_qty(j['ryouhin_suu'])}　不良 {C.fmt_qty(j['furyou_suu'] or 0)}"
                if j["furyou"]:
                    f += "（" + "、".join(f"{codes.label('FURYOU_RIYUU_CD', k) or k} {C.fmt_qty(v)}"
                                         for k, v in j["furyou"].items()) + "）"
                lines.append(C.txt(f, T.FS_SUB, color=T.SUB))
            jisseki.append(ft.Container(ft.Column(lines, spacing=2), border=T.border_bottom(),
                                        padding=ft.Padding.only(bottom=8)))
        kensa: list[ft.Control] = []
        if not d["kensa_kekka"]:
            kensa.append(C.txt("ありません", T.FS_SUB, color=T.SUB))
        for k in d["kensa_kekka"]:
            hk = k["hantei_kbn"]
            ng = sum(1 for m in k["meisai"] if m["hantei_kbn"] == "NG")
            kensa.append(ft.Column([
                C.status_line(f"{codes.label('T_KENSA_KEKKA.HANTEI_KBN', hk)}　{k['kensa_kekka_no']}",
                              "ok" if hk == "PASS" else ("error" if hk == "FAIL" else "warn"), size=T.FS_BODY),
                C.txt(f"{C.fmt_dt(k['touroku_nichiji'])}　検査者 {k['kensasha']}　項目 {len(k['meisai'])}（NG {ng}）",
                      T.FS_SUB),
            ], spacing=2))
        henkan: list[ft.Control] = []
        for h in d["seisei_henkan"] or []:
            line = C.txt(f"{codes.label('HENKAN_SHUBETSU_KBN', h['henkan_shubetsu_kbn'])}　{h['lot_henkan_no']}　"
                         f"{C.fmt_dt(h['hassei_nichiji'])}", T.FS_SUB)
            if h.get("joutai_kbn") == "CANCELLED":   # 取り消した変換（DESIGN_NOTES 226）。理由は分割・統合の取消のとき
                why = f"理由：{h['torikeshi_riyuu']}" if h.get("torikeshi_riyuu") else ""
                line = ft.Row([line, C.badge("取消", "warn"), C.txt(why, T.FS_SMALL, color=T.SUB)], spacing=8, wrap=True,
                              vertical_alignment=ft.CrossAxisAlignment.CENTER)
            henkan.append(line)
        return jisseki, kensa, henkan


async def build(ctx, params: dict) -> ft.Control:
    s = TraceShoukai(ctx, params or {})
    await s.load()
    s.draw()
    return s.root
