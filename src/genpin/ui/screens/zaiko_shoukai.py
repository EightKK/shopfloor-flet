"""在庫照会（Web 画面）。画面設計 06章 画面5。

上＝絞り込み（所有法人・所在拠点・品目・状態）と見方の切替タブ（一覧／工程別仕掛／外注先預け／輸送中／経過期間別・滞留／受払）、
中＝集計またはロットの表、下＝選んだ行のロット（現品票）明細。明細の行を選ぶと「トレース照会」「分割・統合」へ移れる。
タブ「受払」（受払表の数量・金額・明細・CSV・月次締め）は zaiko_ukeharai.Ukeharai が組み立てる。
滞留（使用箇所に入ってからの稼働日数が標準LTを超えた仕掛）は橙の記号と「滞留 3.6日／標準2日」の文言で示す。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

import flet as ft

from genpin.schema.codes import label
from genpin.services import master, zaiko

from .. import components as C
from .. import theme as T
from .zaiko_ukeharai import Ukeharai

ROUTE = "/zaiko"
TITLE = "在庫照会"
GROUP = "在庫・系譜"
ORDER = 10
ICON = ft.Icons.INVENTORY_2_OUTLINED
KENGEN = [("ZAIKO", "READ")]   # 権限で出し分けるときに必要な権限（どれか1つ。services/kengen.py）
FIORI_SURFACE = True   # SAP Fiori風では自分で面を持つ（List report＋明細の列。Zaiko.draw_fiori）

VIEWS = ["一覧", "工程別仕掛", "外注先預け", "輸送中", "経過期間別・滞留", "受払"]
V_UKEHARAI = 5
JOUTAI = [("WIP", "仕掛中"), ("STOCK", "在庫"), ("TRANSIT", "輸送中")]


def _d(v) -> Decimal:
    try:
        return Decimal(str(v)) if v not in (None, "") else Decimal(0)
    except InvalidOperation:
        return Decimal(0)


def _hin(row: dict) -> str:
    return f"{row.get('itm_cd') or ''} {row.get('sub1') or ''}".strip()


def _kigen_line(x: dict) -> str:
    """製造日・使用期限の1行（期限なしは製造日だけ。DESIGN_NOTES 169）。"""
    return f"製造 {x['seizou_bi']}" + (f"　期限 {x['shiyou_kigen_bi']}" if x.get("shiyou_kigen_bi") else "")


def _badges(x: dict) -> list[ft.Control]:
    """期限切れ（赤）・期限間近（橙）・出荷前検査が未了（橙）の小札（DESIGN_NOTES 172・174・175）。"""
    out = []
    if x.get("kigen_joutai") == "GIRE":
        out.append(C.badge("期限切れ", "error"))
    elif x.get("kigen_joutai") == "MAJIKA":
        out.append(C.badge("期限間近", "warn"))
    if x.get("shukka_kensa_mi"):
        out.append(C.badge("出荷前検査が未了", "warn"))
    return out


def _no_cell(x: dict) -> ft.Control:
    """ロット明細の現品票番号（下に製造日・使用期限と期限・出荷前検査の小札。製造指示に紐づくロットは指示番号も。
    DESIGN_NOTES 162・169）。"""
    parts: list[ft.Control] = [C.txt(x["genpinhyo_no"], T.FS_BODY, bold=True, no_wrap=True),
                               C.txt(f"製造 {x['seizou_bi']}", T.FS_SMALL, color=T.SUB, no_wrap=True)]
    if x.get("shiyou_kigen_bi"):   # 列が狭いので期限は別の行に（1行だと切れる）
        parts.append(C.txt(f"期限 {x['shiyou_kigen_bi']}", T.FS_SMALL, color=T.SUB, no_wrap=True))
    if x.get("seizou_shiji_no"):
        parts.append(C.txt(x["seizou_shiji_no"], T.FS_SMALL, color=T.SUB, no_wrap=True))
    if b := _badges(x):
        parts.append(ft.Row(b, spacing=4, wrap=True, run_spacing=2))
    return ft.Column(parts, spacing=0, tight=True)


def _hk(v, tani: str = "", *, bold: bool = False) -> ft.Control:
    """引当済・引当可能のセル（0 は「—」。DESIGN_NOTES 137）。"""
    q = _d(v)
    if q == 0:
        return C.txt("—", T.FS_SUB, color=T.FAINT)
    return C.txt(f"{C.fmt_qty(q)} {tani}".strip(), T.FS_SUB, bold=bold)


def _stock_only(lots: list | None) -> bool:
    """ロット明細がすべて在庫か（在庫だけのときは工程の列の代わりに引当の列を出す。DESIGN_NOTES 137）。"""
    return bool(lots) and all(x.get("butsuri_joutai_kbn") == "STOCK" for x in lots)


def _days(v) -> str:
    if v is None:
        return "—"
    d = _d(v)
    return f"{int(d)}日" if d == d.to_integral_value() else f"{d:.1f}日"



SelTable = C.SelTable   # 共通部品（components.SelTable）に移した



def tairyuu_mark(t: dict | None, short: bool = False) -> ft.Control:
    """滞留の記号と文言（橙）。超えていなければ経過日数だけを補助色で。short は「4.3日／2日」（見出しが滞留の表）。"""
    if not t:
        return C.txt("", T.FS_SUB)
    if t.get("chouka"):
        text = (f"{_days(t['keika_nissuu'])}／{_days(t['hyoujun_lt'])}" if short
                else f"滞留 {_days(t['keika_nissuu'])}／標準{_days(t['hyoujun_lt'])}")
        return ft.Row([ft.Icon(ft.Icons.WARNING_AMBER, color=T.ORANGE, size=20),
                       C.txt(text, T.FS_SUB, color=T.ORANGE, bold=True, max_lines=1)], spacing=4, tight=True)
    lt = f"／標準{_days(t['hyoujun_lt'])}" if t.get("hyoujun_lt") is not None else ""
    return C.txt(f"{_days(t['keika_nissuu'])}{lt}", T.FS_SUB, color=T.SUB)


class Zaiko:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.root = ft.Container(expand=True)
        self.view = int(params["view"]) if str(params.get("view", "")).isdigit() and int(params["view"]) < len(VIEWS) else 0
        self.params = params
        self.uh: Ukeharai | None = None   # タブ「受払」（開いたときに作る）
        self.f = {"houjin": params.get("houjin"), "kyoten": params.get("kyoten"), "itm": params.get("itm"),
                  "joutai": params.get("joutai")}
        self.rows: list[dict] = []
        self.rows2: list[dict] = []      # 経過期間別・滞留の滞留ロット
        self.sel = None                  # 上の表で選んだ行の key
        self.meisai: list[dict] | None = None
        self.meisai_title = ""
        self.lot_sel: str | None = None  # 選んだロット（現品票番号）
        self.lot_sel_id = None
        self.houjins: list[dict] = []
        self.kyotens: list[dict] = []
        self.hinmoku: list[dict] = []

    # ---- データ ----
    async def load_master(self):
        self.houjins = await master.houjin_list(self.db)
        self.kyotens = await master.kyoten_list(self.db)
        self.hinmoku = await master.hinmoku_list(self.db)
        self.kyoten_houjin = {k["kyoten_cd"]: k["houjin_cd"] for k in self.kyotens}

    def keep(self, r: dict, *, houjin=True, kyoten=True, itm=True, joutai=True) -> bool:
        f = self.f
        hj = r.get("houjin_cd") or self.kyoten_houjin.get(r.get("kyoten_cd"))
        if houjin and f["houjin"] and hj != f["houjin"]:
            return False
        if kyoten and f["kyoten"] and r.get("kyoten_cd") != f["kyoten"]:
            return False
        if itm and f["itm"] and r.get("itm_cd") != f["itm"]:
            return False
        if joutai and f["joutai"] and r.get("butsuri_joutai_kbn") not in (None, f["joutai"]):
            return False
        return True

    async def load(self):
        f = self.f
        db = self.db
        self.rows2 = []
        if self.view == V_UKEHARAI:
            if self.uh is None:
                self.uh = Ukeharai(self, self.params)
            await self.uh.load()
            self.rows = self.uh.rows
            self.ctx.log("r2a-zaiko", {"view": self.view, "rows": len(self.rows), "rows2": 0, "f": self.f})
            return
        if self.view == 0:
            self.rows = await zaiko.zaiko_shoukai(db, houjin_cd=f["houjin"], kyoten_cd=f["kyoten"], itm_cd=f["itm"],
                                                  butsuri_joutai_kbn=f["joutai"])
        elif self.view == 1:
            rows = await zaiko.koutei_betsu_shikake(db, kyoten_cd=f["kyoten"], houjin_cd=f["houjin"])
            self.rows = [r for r in rows if self.keep(r, joutai=False)] if f["joutai"] in (None, "WIP") else []
        elif self.view == 2:
            self.rows = [r for r in await zaiko.gaichuusaki_azuke(db, houjin_cd=f["houjin"]) if self.keep(r)]
        elif self.view == 3:
            rows = await zaiko.yusouchuu(db, houjin_cd=f["houjin"])
            self.rows = [r for r in rows if self.keep({**r, "kyoten_cd": r["idou_saki_kyoten_cd"]}, kyoten=False)
                         and (not f["kyoten"] or f["kyoten"] in (r["idou_saki_kyoten_cd"], r["idou_moto_kyoten_cd"]))] \
                if f["joutai"] in (None, "TRANSIT") else []
        else:
            self.rows = [r for r in await zaiko.keika_kikan_betsu(db, kyoten_cd=f["kyoten"])
                         if self.keep(r, joutai=False)]
            self.rows2 = [r for r in await zaiko.tairyuu_ichiran(db, kyoten_cd=f["kyoten"]) if self.keep(r, joutai=False)]
        self.ctx.log("r2a-zaiko", {"view": self.view, "rows": len(self.rows), "rows2": len(self.rows2), "f": self.f})

    async def reload(self):
        self.sel = None
        self.meisai = None
        self.lot_sel = None
        await C.run_guarded(self.ctx, self.load)
        self.draw()

    # ---- 操作 ----
    async def set_view(self, i: int):
        self.view = i
        await self.reload()

    def pick_filter(self, name: str):
        if name == "kikan":
            self.uh.pick_kikan()
            return
        if name == "houjin":
            items = [{"value": h["houjin_cd"], "label": f"{h['houjin_cd']} {h['houjin_mei']}"} for h in self.houjins]
            title = "所有法人"
        elif name == "kyoten":
            items = [{"value": k["kyoten_cd"], "label": f"{k['kyoten_cd']} {k['kyoten_mei']}",
                      "sub": f"法人{k['houjin_cd']}　{label('KYOTEN_KBN', k['kyoten_kbn'])}"}
                     for k in self.kyotens if not self.f["houjin"] or k["houjin_cd"] == self.f["houjin"]
                     or k["kyoten_kbn"] == "SUBCON"]
            title = "所在拠点"
        elif name == "itm":
            seen, items = set(), []
            for h in self.hinmoku:
                if self.f["houjin"] and h["houjin_cd"] != self.f["houjin"]:
                    continue
                if h["itm_cd"] in seen:
                    continue
                seen.add(h["itm_cd"])
                items.append({"value": h["itm_cd"], "label": f"{h['itm_cd']}　{h['hinmoku_mei']}",
                              "sub": f"法人{h['houjin_cd']}　{label('HINMOKU_KBN', h['hinmoku_kbn'])}"})
            title = "品目"
        else:
            items = [{"value": c, "label": n} for c, n in JOUTAI]
            title = "状態"
        items = [{"value": "", "label": "すべて"}] + items

        async def chosen(v):
            self.f[name] = v or None
            await self.reload()

        C.choice_dialog(self.ctx, title, items, chosen)

    async def clear_filter(self):
        self.f = {k: None for k in self.f}
        if self.uh is not None:
            self.uh = Ukeharai(self, {"uh": self.uh.mode})   # 期間・月も今月に戻す
        await self.reload()

    async def open_row(self, k):
        """上の表の行を選ぶ：集計の行ならロット明細を出し、ロットの行ならそのロットを選ぶ。"""
        self.sel = k
        if self.view in (2, 3) or (self.view == 4 and isinstance(k, str) and k.startswith("T:")):
            no = k[2:] if isinstance(k, str) and k.startswith("T:") else k
            self.lot_sel = no
            self.lot_sel_id = None
            self.meisai = None
            self.draw()
            return
        r = self.rows[k]
        db = self.db
        self.lot_sel = None

        async def run():
            if self.view == 0:
                lots = await zaiko.zaiko_lot_meisai(db, houjin_cd=r["houjin_cd"], kyoten_cd=r["kyoten_cd"],
                                                    itm_cd=r["itm_cd"], sub1=r["sub1"] or "",
                                                    butsuri_joutai_kbn=r["butsuri_joutai_kbn"],
                                                    hinshitsu_joutai_kbn=r["hinshitsu_joutai_kbn"],
                                                    horyuu_flg=r["horyuu_flg"])
                title = (f"法人{r['houjin_cd']}　{r['kyoten_cd']} {r['kyoten_mei']}　{_hin(r)}　"
                         f"{label('BUTSURI_JOUTAI_KBN', r['butsuri_joutai_kbn'])}")
            elif self.view == 1:
                lots = [x for x in await zaiko.zaiko_lot_meisai(db, houjin_cd=r["houjin_cd"], kyoten_cd=r["kyoten_cd"],
                                                                 itm_cd=r["itm_cd"], sub1=r["sub1"] or "",
                                                                 butsuri_joutai_kbn="WIP")
                        if x["step_no"] == r["step_no"] and x["koutei_group_mei"] == r["koutei_group_mei"]
                        and x["koutei_joutai_kbn"] == r["koutei_joutai_kbn"]]
                title = f"{r['kyoten_cd']}　{r['koutei_group_mei'] or ''} {r['step_no'] or ''} {r['koutei_mei'] or ''}　{_hin(r)}"
            else:
                lots = [x for x in await zaiko.zaiko_lot_meisai(db, kyoten_cd=r["kyoten_cd"], itm_cd=r["itm_cd"],
                                                                 sub1=r["sub1"] or "")
                        if x["kikan"] == r["kikan"] and x["butsuri_joutai_kbn"] in ("WIP", "STOCK", "TRANSIT")]
                title = f"{r['kyoten_cd']}　{_hin(r)}　経過 {r['kikan']}"
            return lots, title

        res = await C.run_guarded(self.ctx, run)
        if res:
            self.meisai, self.meisai_title = res
            self.ctx.log("r2a-meisai", self.meisai_title, len(self.meisai))
        self.draw()

    def pick_lot(self, no):
        self.lot_sel = no
        self.lot_sel_id = next((x["lot_id"] for x in self.meisai or [] if x["genpinhyo_no"] == no), None)
        self.draw()

    def to_trace(self):
        if self.lot_sel:
            self.ctx.navigate("/trace", lot_id=self.lot_sel_id, no=self.lot_sel)

    def to_bunkatsu(self):
        if self.lot_sel:
            self.ctx.navigate("/bunkatsu-tougou", no=self.lot_sel)

    async def close_meisai(self):
        """SAP Fiori風：明細の列を閉じて一覧に戻る。"""
        self.sel = None
        self.meisai = None
        self.lot_sel = None
        self.draw()

    # ---- 描画 ----
    def draw(self):
        if self.view == V_UKEHARAI and self.uh is not None:
            tabs = C.tabs([(v, None) for v in VIEWS], self.view, self.set_view)
            if C.is_fiori():
                self.root.content = self.uh.draw_fiori(ft.Column([self.filter_bar(), tabs], spacing=4))
            else:
                self.root.content = self.uh.body(self.filter_bar(), tabs)
            try:
                self.root.update()
            except Exception:  # noqa: BLE001
                pass
            return
        if C.is_fiori():
            self.root.content = self.draw_fiori()
            try:
                self.root.update()
            except Exception:  # noqa: BLE001
                pass
            return
        self.root.content = ft.Column([self.filter_bar(), C.tabs([(v, None) for v in VIEWS], self.view, self.set_view),
                                       ft.Container(self.main_table(), expand=3, padding=ft.Padding.only(top=8)),
                                       self.detail()], spacing=8, expand=True)
        try:
            self.root.update()
        except Exception:  # noqa: BLE001
            pass

    def filter_bar(self) -> ft.Control:
        names = {"houjin": "所有法人", "kyoten": "所在拠点", "itm": "品目", "joutai": "状態"}
        uh = self.view == V_UKEHARAI and self.uh is not None
        if uh:   # 受払：状態の代わりに期間（金額は月）
            names = {"houjin": "法人", "kyoten": "拠点", "itm": "品目"}
        jl = dict(JOUTAI)
        fields = [{"key": k, "label": n, "value": (jl.get(self.f[k], self.f[k]) if k == "joutai" else self.f[k]),
                   "active": bool(self.f[k]), "on_click": lambda kk=k: self.pick_filter(kk)} for k, n in names.items()]
        if uh:
            fields.append(self.uh.filter_field())
        return C.filter_bar(fields, on_clear=self.clear_filter, clear_disabled=not any(self.f.values()) and not uh)

    def main_table(self) -> ft.Control:
        v = self.view
        if v == 0:
            t = SelTable([("所有法人", 80), ("所在", 3), ("品目", 3), ("状態", 3), ("ロット数", 80, "right"),
                          ("数量", 120, "right"), ("引当済", 96, "right"), ("引当可能", 104, "right")], self.open_row, key="z")
            rows = []
            for r in self.rows:
                st: list[ft.Control] = [C.txt(label("BUTSURI_JOUTAI_KBN", r["butsuri_joutai_kbn"]), T.FS_SUB),
                                        C.txt(label("HINSHITSU_JOUTAI_KBN", r["hinshitsu_joutai_kbn"]), T.FS_SUB,
                                              color=T.RED if r["hinshitsu_joutai_kbn"] == "FAIL" else T.TEXT)]
                if r["horyuu_flg"]:
                    st.append(C.txt("保留中", T.FS_SUB, color=T.RED))
                kb = "（預け）" if r["kyoten_kbn"] == "SUBCON" else ""
                rows.append([r["houjin_cd"], C.txt(f"{r['kyoten_cd']} {r['kyoten_mei']}{kb}", T.FS_BODY, max_lines=1),
                             self.hin_cell(r), ft.Row(st, spacing=10, tight=True),
                             str(r["lot_suu"]), f"{C.fmt_qty(r['suuryou'])} {r['tani']}",
                             _hk(r.get("hikiate_zumi"), r["tani"]), _hk(r.get("hikiate_kanou"), r["tani"], bold=True)])
            foot = ["合計", "", "", "", str(sum(int(r["lot_suu"]) for r in self.rows)), "", "", ""] if self.rows else None
            t.set_rows(rows, list(range(len(rows))), self.sel, foot=foot)
            return t.control
        if v == 1:
            t = SelTable([("所在", 2), ("工程グループ", 3), ("ステップ", 3), ("工程状態", 100), ("品目", 3),
                          ("ロット数", 90, "right"), ("数量", 120, "right")], self.open_row, key="z")
            rows = [[C.txt(f"{r['kyoten_cd']} {r['kyoten_mei']}", T.FS_BODY, max_lines=1), r["koutei_group_mei"] or "—",
                     f"{r['step_no'] or ''} {r['koutei_mei'] or ''}".strip() or "—",
                     label("KOUTEI_JOUTAI_KBN", r["koutei_joutai_kbn"]), self.hin_cell(r), str(r["lot_suu"]),
                     f"{C.fmt_qty(r['suuryou'])} {r['tani']}"] for r in self.rows]
            t.set_rows(rows, list(range(len(rows))), self.sel)
            return t.control
        if v == 2:
            t = SelTable([("現品票番号", 200), ("所有法人", 90), ("預け先", 3), ("品目", 3), ("数量", 120, "right"),
                          ("状態", 2)], self.open_row, key="z")
            rows = [[C.txt(r["genpinhyo_no"], T.FS_BODY, bold=True), r["houjin_cd"], f"{r['kyoten_cd']} {r['kyoten_mei']}",
                     self.hin_cell(r), f"{C.fmt_qty(r['suuryou'])} {r['tani']}",
                     f"{label('BUTSURI_JOUTAI_KBN', r['butsuri_joutai_kbn'])}　"
                     f"{label('KOUTEI_JOUTAI_KBN', r['koutei_joutai_kbn']) if r['koutei_joutai_kbn'] else ''}"]
                    for r in self.rows]
            t.set_rows(rows, [r["genpinhyo_no"] for r in self.rows], self.sel)
            return t.control
        if v == 3:
            t = SelTable([("現品票番号", 200), ("所有法人", 90), ("品目", 3), ("数量", 110, "right"), ("移動", 3),
                          ("移動伝票", 3), ("出発", 150)], self.open_row, key="z")
            rows = [[C.txt(r["genpinhyo_no"], T.FS_BODY, bold=True), r["houjin_cd"], self.hin_cell(r),
                     f"{C.fmt_qty(r['suuryou'])} {r['tani']}",
                     f"{r['idou_moto_kyoten_cd']} → {r['idou_saki_kyoten_cd']} {r['idou_saki_kyoten_mei']}",
                     C.txt(f"{r['idou_denpyou_no']}{'　便 ' + r['bin_no'] if r.get('bin_no') else ''}", T.FS_SUB),
                     C.fmt_dt(r["shuppatsu_nichiji"], fmt="%m/%d %H:%M")] for r in self.rows]
            t.set_rows(rows, [r["genpinhyo_no"] for r in self.rows], self.sel)
            return t.control
        # 経過期間別・滞留
        t = SelTable([("所在", 2), ("品目", 4), ("経過期間", 3), ("ロット数", 2, "right"), ("数量", 3, "right")],
                     self.open_row, key="z")
        t.set_rows([[r["kyoten_cd"], self.hin_cell(r), r["kikan"], str(r["lot_suu"]), f"{C.fmt_qty(r['suuryou'])} {r['tani']}"]
                    for r in self.rows], list(range(len(self.rows))), self.sel)
        t2 = SelTable([("現品票番号", 4), ("所在", 2), ("品目・工程", 4), ("経過／標準", 3)], self.open_row, key="tr")
        t2.set_rows([[C.txt(r["genpinhyo_no"], T.FS_BODY, bold=True, max_lines=1), r["kyoten_cd"],
                      ft.Column([C.txt(_hin(r), T.FS_BODY, max_lines=1),
                                 C.txt(f"{r['step_no']} {r['koutei_mei']}（{r['koutei_group_mei']}）", T.FS_SMALL,
                                       color=T.SUB, max_lines=1)], spacing=0, tight=True),
                      tairyuu_mark({"chouka": True, "keika_nissuu": r["keika_nissuu"], "hyoujun_lt": r["hyoujun_lt"]},
                                   short=True)]
                     for r in self.rows2], [f"T:{r['genpinhyo_no']}" for r in self.rows2], self.sel,
                    empty_text="滞留しているロットはありません")
        return ft.Row([
            ft.Column([C.txt("経過期間別（製造日から）", T.FS_SUB, color=T.SUB, bold=True), t.control], expand=4,
                      spacing=4),
            ft.Container(width=1, bgcolor=T.LINE),
            ft.Column([ft.Row([ft.Icon(ft.Icons.WARNING_AMBER, color=T.ORANGE, size=18),
                               C.txt(f"滞留（標準LT超過）{len(self.rows2)}件", T.FS_SUB, color=T.ORANGE, bold=True)],
                              spacing=6), t2.control], expand=6, spacing=4),
        ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    @staticmethod
    def hin_cell(r: dict) -> ft.Control:
        return ft.Column([C.txt(_hin(r), T.FS_BODY, max_lines=1),
                          C.txt(r.get("hinmoku_mei") or "", T.FS_SMALL, color=T.SUB, max_lines=1)], spacing=0, tight=True)

    def actions(self) -> ft.Control:
        on = bool(self.lot_sel)
        return ft.Row([
            C.txt(self.lot_sel or "ロットを選んでください", T.FS_BODY + 1, bold=on, color=T.TEXT if on else T.SUB,
                  key="lot_sel"),
            ft.Container(expand=True),
            C.outline_button("トレース照会", self.to_trace, disabled=not on, icon=ft.Icons.ACCOUNT_TREE_OUTLINED,
                             key="btn_trace"),
            C.outline_button("分割・統合", self.to_bunkatsu, disabled=not on, icon=ft.Icons.CALL_SPLIT, key="btn_split"),
        ], spacing=T.GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def detail(self) -> ft.Control:
        if self.meisai is None:
            if self.view in (2, 3, 4):
                return ft.Container(self.actions(), border=T.border_top(), padding=ft.Padding.only(top=8))
            return ft.Container(C.next_step("行を押すと、その行のロット（現品票）の明細が出ます"), border=T.border_top(),
                                padding=ft.Padding.only(top=10, bottom=4))
        m = self.meisai
        total = sum((_d(x["suuryou"]) for x in m), Decimal(0))
        tani = m[0]["tani"] if m else ""
        n_tai = sum(1 for x in m if x["tairyuu"] and x["tairyuu"]["chouka"])
        stock = _stock_only(m)
        if stock:   # 在庫だけ：工程・使用箇所の列（在庫では空）の代わりに引当済・引当可能
            t = SelTable([("現品票番号", 200), ("数量", 110, "right"), ("引当済", 100, "right"), ("引当可能", 110, "right"),
                          ("", 8), ("品質", 90), ("保留", 70), ("製造から", 90, "right"), ("", 8), ("移動伝票", 2)],
                         self.pick_lot, key="m")
        else:
            t = SelTable([("現品票番号", 200), ("数量", 110, "right"), ("品質", 90), ("保留", 70), ("工程", 3),
                          ("製造から", 90, "right"), ("使用箇所に入ってから", 3), ("移動伝票", 2)], self.pick_lot, key="m")
        rows = []
        for x in m:
            horyuu = C.txt("保留中" if x["horyuu_flg"] else "なし", T.FS_SUB, color=T.RED if x["horyuu_flg"] else T.TEXT)
            if stock:
                rows.append([_no_cell(x), f"{C.fmt_qty(x['suuryou'])} {x['tani']}",
                             _hk(x.get("hikiate_zumi"), x["tani"]), _hk(x.get("hikiate_kanou"), x["tani"], bold=True), "",
                             label("HINSHITSU_JOUTAI_KBN", x["hinshitsu_joutai_kbn"]), horyuu,
                             f"{x['keika_nissuu_seizou']}日", "", C.txt(x["idou_denpyou_no"] or "", T.FS_SUB)])
                continue
            rows.append([_no_cell(x), f"{C.fmt_qty(x['suuryou'])} {x['tani']}",
                         label("HINSHITSU_JOUTAI_KBN", x["hinshitsu_joutai_kbn"]), horyuu,
                         C.txt(f"{x['step_no']} {x['koutei_mei']}　{label('KOUTEI_JOUTAI_KBN', x['koutei_joutai_kbn'])}"
                               if x["step_no"] else "—", T.FS_SUB, max_lines=2),
                         f"{x['keika_nissuu_seizou']}日", tairyuu_mark(x["tairyuu"]),
                         C.txt(x["idou_denpyou_no"] or "", T.FS_SUB)])
        t.set_rows(rows, [x["genpinhyo_no"] for x in m], self.lot_sel)
        head = ft.Row([C.txt("ロット明細", T.FS_H2 - 2, bold=True), C.txt(self.meisai_title, T.FS_SUB, color=T.SUB, expand=True),
                       C.txt(f"{len(m)}ロット　{C.fmt_qty(total)} {tani}", T.FS_BODY, bold=True)]
                      + ([ft.Icon(ft.Icons.WARNING_AMBER, color=T.ORANGE, size=18),
                          C.txt(f"滞留 {n_tai}", T.FS_SUB, color=T.ORANGE, bold=True)] if n_tai else []),
                      spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Container(ft.Column([head, ft.Container(t.control, expand=True), self.actions()], spacing=6,
                                      expand=True),
                            expand=3, border=T.border_top(), padding=ft.Padding.only(top=8))


    # ---- SAP Fiori風（List report＋Flexible Column Layout。docs/ui-patterns/styles/S2_fiori.md） ----
    def draw_fiori(self) -> ft.Control:
        """上の白い帯＝フィルターバー＋タブ、左の列＝表のツールバー（題と件数）＋表、右の列＝ロット明細の Object page。
        明細を開いた左の列は列を絞った表にする。横 C.FCL_2COL_MIN_W 未満では明細を全幅で出す（「一覧へ戻る」で戻る）。"""
        head = ft.Column([self.filter_bar(), C.tabs([(v, None) for v in VIEWS], self.view, self.set_view)], spacing=4)
        has_mid = self.meisai is not None
        if has_mid and not C.fcl_wide(self.ctx):
            return C.fiori_page(C.fcl(self._meisai_page(full=True)), tabs=head, own_surface=True)
        body: list[ft.Control] = [C.list_toolbar(VIEWS[self.view], len(self.rows)),
                                  ft.Container(self._compact_table() if has_mid else self.main_table(), expand=True)]
        footer = None
        if not has_mid:
            if self.view in (2, 3, 4):   # 行がそのままロット：選んだロットへの操作をフッターに
                footer = C.footer_bar(self._lot_actions(), lead=[self._lot_label()])
            else:
                body.append(C.next_step("行を押すと、その行のロット（現品票）の明細が出ます"))
        begin = C.column_page(ft.Column(body, spacing=8, expand=True), footer=footer, scroll=False)
        return C.fiori_page(C.fcl(begin, self._meisai_page(full=False) if has_mid else None, ratio=(4, 6)),
                            tabs=head, own_surface=True)

    def _lot_label(self) -> ft.Control:
        on = bool(self.lot_sel)
        return C.txt(self.lot_sel or "ロットを選んでください", T.FS_BODY + 1, bold=on, color=T.TEXT if on else T.SUB,
                     key="lot_sel")

    def _lot_actions(self) -> list[ft.Control]:
        on = bool(self.lot_sel)
        return [C.outline_button("トレース照会", self.to_trace, disabled=not on, icon=ft.Icons.ACCOUNT_TREE_OUTLINED,
                                 key="btn_trace"),
                C.outline_button("分割・統合", self.to_bunkatsu, disabled=not on, icon=ft.Icons.CALL_SPLIT, key="btn_split")]

    def _compact_table(self) -> ft.Control:
        """明細を開いているときの左の列の表（列を品目・状態・数量などに絞る。選んだ行の印は self.sel）。"""
        v = self.view
        if v == 0:
            cols = [("品目", 3), ("状態", 2), ("数量", 120, "right")]
            rows = [[self.hin_cell(r),
                     C.txt(f"{label('BUTSURI_JOUTAI_KBN', r['butsuri_joutai_kbn'])}　"
                           f"{label('HINSHITSU_JOUTAI_KBN', r['hinshitsu_joutai_kbn'])}"
                           + ("　保留中" if r["horyuu_flg"] else ""), T.FS_SUB, max_lines=2,
                           color=T.RED if r["hinshitsu_joutai_kbn"] == "FAIL" or r["horyuu_flg"] else T.TEXT),
                     ft.Column([C.txt(f"{C.fmt_qty(r['suuryou'])} {r['tani']}", T.FS_BODY)]
                               + ([C.txt(f"引当可能 {C.fmt_qty(r['hikiate_kanou'])}", T.FS_SMALL, color=T.SUB)]
                                  if _d(r.get("hikiate_kanou")) or _d(r.get("hikiate_zumi")) else []),
                               spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.END)] for r in self.rows]
        elif v == 1:
            cols = [("ステップ", 3), ("品目", 3), ("数量", 120, "right")]
            rows = [[ft.Column([C.txt(f"{r['step_no'] or ''} {r['koutei_mei'] or ''}".strip() or "—", T.FS_BODY, max_lines=1),
                                C.txt(r["koutei_group_mei"] or "", T.FS_SMALL, color=T.SUB, max_lines=1)],
                               spacing=0, tight=True),
                     self.hin_cell(r), f"{C.fmt_qty(r['suuryou'])} {r['tani']}"] for r in self.rows]
        else:
            cols = [("品目", 3), ("経過期間", 2), ("数量", 120, "right")]
            rows = [[self.hin_cell(r), r["kikan"], f"{C.fmt_qty(r['suuryou'])} {r['tani']}"] for r in self.rows]
        t = SelTable(cols, self.open_row, key="z")
        t.set_rows(rows, list(range(len(rows))), self.sel)
        return t.control

    def _meisai_page(self, full: bool) -> ft.Control:
        """ロット明細の Object page：見出し（集計の行・ロット数・数量・滞留）、表、フッター（選んだロットへの操作）。"""
        m = self.meisai or []
        total = sum((_d(x["suuryou"]) for x in m), Decimal(0))
        tani = m[0]["tani"] if m else ""
        n_tai = sum(1 for x in m if x["tairyuu"] and x["tairyuu"]["chouka"])
        stock = _stock_only(m)
        t = SelTable([("現品票番号・工程", 4), ("数量", 110, "right")]
                     + ([("引当済", 96, "right"), ("引当可能", 104, "right"), ("", 8)] if stock else [])
                     + [("品質・保留", 3)] + ([] if stock else [("使用箇所に入ってから", 3)]),
                     self.pick_lot, key="m")
        rows = []
        for x in m:
            if stock:
                rows.append([
                    ft.Column([C.txt(x["genpinhyo_no"], T.FS_BODY, bold=True, no_wrap=True),
                               C.txt(_kigen_line(x), T.FS_SMALL, color=T.SUB, no_wrap=True)], spacing=0, tight=True),
                    f"{C.fmt_qty(x['suuryou'])} {x['tani']}",
                    _hk(x.get("hikiate_zumi"), x["tani"]), _hk(x.get("hikiate_kanou"), x["tani"], bold=True), "",
                    ft.Column([C.txt(label("HINSHITSU_JOUTAI_KBN", x["hinshitsu_joutai_kbn"]), T.FS_SUB)]
                              + ([C.txt("保留中", T.FS_SUB, color=T.RED)] if x["horyuu_flg"] else [])
                              + ([ft.Row(b, spacing=4, wrap=True, run_spacing=2)] if (b := _badges(x)) else []),
                              spacing=0, tight=True)])
                continue
            rows.append([
                ft.Column([C.txt(x["genpinhyo_no"], T.FS_BODY, bold=True, no_wrap=True),
                           C.txt((f"{x['step_no']} {x['koutei_mei']}　{label('KOUTEI_JOUTAI_KBN', x['koutei_joutai_kbn'])}"
                                  if x["step_no"] else "—")
                                 + (f"　{x['seizou_shiji_no']}" if x.get("seizou_shiji_no") else ""),
                                 T.FS_SMALL, color=T.SUB, max_lines=1),
                           C.txt(_kigen_line(x), T.FS_SMALL, color=T.SUB, no_wrap=True)], spacing=0, tight=True),
                f"{C.fmt_qty(x['suuryou'])} {x['tani']}",
                ft.Column([C.txt(label("HINSHITSU_JOUTAI_KBN", x["hinshitsu_joutai_kbn"]), T.FS_SUB)]
                          + ([C.txt("保留中", T.FS_SUB, color=T.RED)] if x["horyuu_flg"] else [])
                          + ([ft.Row(b, spacing=4, wrap=True, run_spacing=2)] if (b := _badges(x)) else []),
                          spacing=0, tight=True),
                tairyuu_mark(x["tairyuu"], short=True)])
        t.set_rows(rows, [x["genpinhyo_no"] for x in m], self.lot_sel)
        attrs: list[tuple] = [("ロット数", str(len(m))), ("数量", f"{C.fmt_qty(total)} {tani}")]
        if n_tai:
            attrs.append(("滞留", C.txt(str(n_tai), T.FS_BODY, bold=True, color=T.ORANGE)))
        header = C.object_header(
            "ロット明細", sub=self.meisai_title, attrs=attrs,
            actions=[C.button("一覧へ戻る" if full else "閉じる", self.close_meisai, kind="text",
                              icon=ft.Icons.ARROW_BACK if full else ft.Icons.CLOSE, key="z_close")])
        return C.column_page(ft.Container(t.control, expand=True), header=header, scroll=False,
                             footer=C.footer_bar(self._lot_actions(), lead=[self._lot_label()]))


async def build(ctx, params: dict) -> ft.Control:
    z = Zaiko(ctx, params)
    await z.load_master()
    await C.run_guarded(ctx, z.load)
    z.draw()
    return z.root
