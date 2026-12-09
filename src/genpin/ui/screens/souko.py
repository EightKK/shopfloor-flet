"""倉庫（Web 画面）：出荷準備（ロットの配分とピッキング）、仕入先からの受入、棚卸。

タブ1「出荷準備」：左＝準備中の出荷の一覧と「新しい出荷」、右＝新規の配分の入力（出荷先・参照番号・品目と数量）か、
  選んだ出荷のピッキング（配分したロットをスキャンして出荷場へ。一部だけのロットはその場で分割）と確定・取消。
タブ2「仕入先受入」：仕入先・品目・数量・単価（初期値は仕入単価マスタ）・仕入先ロット番号・納品書番号を入れて受入
  （新しい現品票）。右は最近の受入（原価の権限があれば、行を押して締めていない受入の単価を直せる。DESIGN_NOTES 99・119）。
タブ3「棚卸」：拠点の棚卸を始め、ロットをスキャンして実棚数量を入れ、確定で差異を棚卸調整にする。
確定した出荷・仕入先受入の取消は、移動・出荷・受入の画面の「取消」で行う（出荷準備・最近の受入の「取消」から、種類を絞って
開く。取消の入口を1か所にする。DESIGN_NOTES 222〜224）。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

import flet as ft

from genpin.schema.codes import label
from genpin.services import genka, idou, master, souko

from .. import components as C
from .. import theme as T
from ..torikeshi import KENGEN_IDOU_TORIKESHI, torikeshi_kengen
from .zaiko_ukeharai import KENGEN_SHIME, genka_kengen, ukeire_tanka_dialog

ROUTE = "/souko"
TITLE = "倉庫"
GROUP = "在庫・系譜"
ORDER = 25
ICON = ft.Icons.WAREHOUSE_OUTLINED
FIORI_SURFACE = True   # SAP Fiori風では自分で面を持つ（C.fiori_page＋C.fcl）
KENGEN = [("IDOU", "WRITE")]   # 権限で出し分けるときに必要な権限（どれか1つ。services/kengen.py）

TABS = ["出荷準備", "仕入先受入", "棚卸"]
SAKI = [("CUSTOMER", "顧客"), ("GROUP", "グループ法人"), ("SUBCON", "外注先（有償）")]


def _d(v) -> Decimal | None:
    try:
        return Decimal(str(v).replace(",", "").strip()) if str(v or "").strip() else None
    except InvalidOperation:
        return None


def _hin(r: dict) -> str:
    return f"{r.get('itm_cd') or ''} {r.get('sub1') or ''}".strip()


class Souko:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.u = ctx.user
        self.root = ft.Container(expand=True)
        self.tab = int(params["tab"]) if str(params.get("tab", "")).isdigit() and int(params["tab"]) < 3 else 0
        # 出荷準備
        self.junbi: list[dict] = []
        self.sel: str | None = params.get("no") if self.tab == 0 else None   # 受注の出荷準備から開く（DESIGN_NOTES 135）
        self.detail: dict | None = None
        self.new: dict | None = None
        self.err = None
        self.last: dict | None = None
        # 仕入先受入
        self.uk = {"tori": None, "hin": None, "qty": "", "tanka": "", "tanka_tani": "", "lotno": "", "denpyou": "",
                   "seizou": "", "kigen": "", "basho": {"value": "SHELF", "label": "部材棚"}}
        self.uk_rows: list[dict] = []
        self.uk_err = None
        self.uk_last = None
        # 棚卸
        self.tana: dict | None = None
        self.tana_list: list[dict] = []
        self.count: dict | None = None
        self.count_qty = ""
        self.tana_err = None
        self.tana_last = None

    @property
    def kyoten(self) -> str:
        return self.u.get("kyoten_cd")

    async def guarded(self, fn, on_error=None):
        return await C.run_guarded(self.ctx, fn, on_error=on_error)

    async def load(self):
        if self.tab == 0:
            self.junbi = await souko.shukka_junbi_ichiran(self.db, self.kyoten)
            if self.sel:
                self.detail = await self.guarded(lambda: souko.shukka_junbi_shousai(self.db, self.sel))
            self.ctx.log("souko-junbi", {"kyoten": self.kyoten, "rows": len(self.junbi)})
        elif self.tab == 1:
            self.uk_rows = await souko.shiire_ukeire_ichiran(self.db, self.kyoten)
            self.ctx.log("souko-ukeire", {"rows": len(self.uk_rows)})
        else:
            self.tana_list = await souko.tanaoroshi_ichiran(self.db, self.kyoten)
            run = next((t for t in self.tana_list if t["joutai_kbn"] == "RUNNING"), None)
            self.tana = await souko.tanaoroshi_shousai(self.db, run["tanaoroshi_no"]) if run else None
            self.ctx.log("souko-tana", {"running": run["tanaoroshi_no"] if run else None})

    async def set_tab(self, i: int):
        self.tab = i
        await self.guarded(self.load)
        self.draw()

    def draw(self):
        body = [self.tab_junbi, self.tab_ukeire, self.tab_tana][self.tab]()
        # タブごとの key で載せる（使い続けるスキャン欄を送り直さない。C.set_body・C.scan_field。DESIGN_NOTES 275）
        if C.is_fiori():   # タブは白い帯、中身はどのタブも列（C.fcl）。列がそれぞれ白い面
            tabs = C.tabs([(TABS[0], len(self.junbi) or None), (TABS[1], None), (TABS[2], None)], self.tab, self.set_tab)
            C.set_body(self.root, C.fiori_page(body, tabs=tabs, own_surface=True), f"souko_{self.tab}")
        else:
            C.set_body(self.root, ft.Column([C.tabs([(TABS[0], len(self.junbi) or None), (TABS[1], None), (TABS[2], None)],
                                                    self.tab, self.set_tab),
                                             ft.Container(body, expand=True, padding=ft.Padding.only(top=10))],
                                            spacing=0, expand=True), f"souko_{self.tab}")
        C.update_body(self.root)   # 送った後、作り直した部品・使い続ける部品を整える（DESIGN_NOTES 275・278）

    # ================================================================ 出荷準備
    async def pick_junbi(self, no):
        self.sel, self.new, self.err, self.last = no, None, None, None
        self.detail = await self.guarded(lambda: souko.shukka_junbi_shousai(self.db, no))
        self.ctx.log("souko-shousai", no)
        self.draw()

    def start_new(self):
        self.sel, self.detail, self.err, self.last = None, None, None, None
        self.new = {"kbn": "CUSTOMER", "saki": None, "saki_mei": "", "ref": "", "gyou": []}
        self.draw()

    async def choose_saki(self):
        n = self.new
        if n["kbn"] == "GROUP":
            items = [{"value": h["houjin_cd"], "label": f"法人{h['houjin_cd']} {h['houjin_mei']}"}
                     for h in await master.houjin_list(self.db) if h["houjin_cd"] != self.u.get("houjin_cd")]
        else:
            items = [{"value": t["torihikisaki_cd"], "label": f"{t['torihikisaki_cd']}　{t['torihikisaki_mei']}"}
                     for t in await master.torihikisaki_list(self.db, self.u.get("houjin_cd"))
                     if t["torihikisaki_kbn"] == n["kbn"]]

        def chosen(v):
            n["saki"] = v
            n["saki_mei"] = next((i["label"] for i in items if i["value"] == v), v)
            self.draw()

        C.choice_dialog(self.ctx, "出荷先", items, chosen)

    def set_kbn(self, k: str):
        self.new.update({"kbn": k, "saki": None, "saki_mei": ""})
        self.draw()

    async def add_gyou(self):
        # 顧客向けは出荷前検査が済んでいないロットを数えない（その数量は別に出す。DESIGN_NOTES 175）
        zaiko = await souko.haibun_kanou_zaiko(self.db, self.kyoten, self.new["kbn"])
        used = {g["hinmoku_id"] for g in self.new["gyou"]}
        items = [{"value": r["hinmoku_id"], "label": f"{_hin(r)}　{r['hinmoku_mei']}",
                  "sub": f"配分できる {C.fmt_qty(r['suuryou'])} {r['tani']}（{r['lot_suu']}ロット）"
                         + (f"　出荷前検査が未了 {C.fmt_qty(r['kensa_mi_suuryou'])}" if r["kensa_mi_suuryou"] else "")}
                 for r in zaiko if r["hinmoku_id"] not in used]

        def chosen(v):
            r = next(x for x in zaiko if x["hinmoku_id"] == v)
            self.new["gyou"].append({"hinmoku_id": v, "label": _hin(r), "mei": r["hinmoku_mei"], "tani": r["tani"],
                                     "kanou": r["suuryou"], "kensa_mi": r["kensa_mi_suuryou"], "qty": ""})
            self.draw()

        C.choice_dialog(self.ctx, "品目（配分できる在庫）", items, chosen, empty_text="配分できる在庫がありません")

    async def do_haibun(self):
        n = self.new
        gyou = [{"hinmoku_id": g["hinmoku_id"], "suuryou": str(_d(g["qty"]) or 0)} for g in n["gyou"]]
        kw = {"torihikisaki_cd": n["saki"]} if n["kbn"] != "GROUP" else {"aite_houjin_cd": n["saki"]}

        async def on_err(ge):
            self.err = ge
            self.draw()

        r = await self.guarded(lambda: souko.haibun(self.db, self.u["user_cd"], kyoten_cd=self.kyoten, shukkasaki_kbn=n["kbn"],
                                                    gyou=gyou, gaibu_denpyou_no=n["ref"].strip() or None, **kw),
                               on_error=on_err)
        if r:
            self.ctx.log("haibun", {"shukka_no": r["shukka_no"], "lots": [m["genpinhyo_no"] for m in r["meisai"]]})
            self.ctx.notify(f"出荷 {r['shukka_no']} に {r['lot_suu']} ロットを配分しました")
            self.new, self.err = None, None
            self.sel, self.detail = r["shukka_no"], r
            self.junbi = await souko.shukka_junbi_ichiran(self.db, self.kyoten)
            self.draw()

    async def on_pick_scan(self, v: str):
        no = v.strip().upper()

        async def on_err(ge):
            self.err = ge
            self.last = None

        r = await self.guarded(lambda: souko.picking(self.db, self.u["user_cd"], self.sel, no), on_error=on_err)
        if r:
            self.err = None
            self.detail = r["shousai"]
            if r["bunkatsu_moto"]:
                self.last = {"kind": "warn", "text": f"{r['bunkatsu_moto']} から {C.fmt_qty(r['suuryou'])} を切り出しました",
                             "sub": f"新しい現品票 {r['genpinhyo_no']} を貼ってください"}
            elif r["sumi"]:
                self.last = {"kind": "info", "text": f"{r['genpinhyo_no']} はピッキング済みです"}
            else:
                self.last = {"kind": "ok", "text": f"{r['genpinhyo_no']} を出荷場へ", "sub": C.fmt_qty(r["suuryou"])}
            self.junbi = await souko.shukka_junbi_ichiran(self.db, self.kyoten)
            self.ctx.log("picking", {"no": r["genpinhyo_no"], "moto": r["bunkatsu_moto"],
                                     "zumi": r["shousai"]["picking_zumi"], "lot_suu": r["shousai"]["lot_suu"]})
        self.draw()

    async def pick_kouho(self):
        return [{"value": m["genpinhyo_no"], "label": m["genpinhyo_no"],
                 "sub": f"{_hin(m)}　{C.fmt_qty(m['suuryou'])} {m['tani']}　{m['hokan_basho_mei'] or ''}"
                        + ("　分割" if m["bunkatsu"] else "")}
                for m in (self.detail or {}).get("meisai", []) if not m["picking_zumi"]]

    def do_kakutei(self):
        no = self.sel

        async def run():
            async def on_err(ge):
                self.err = ge
                self.draw()

            r = await self.guarded(lambda: souko.shukka_kakutei(self.db, self.u["user_cd"], no), on_error=on_err)
            if r:
                self.ctx.log("shukka-kakutei", {"shukka_no": no, "lots": len(r["meisai"])})
                self.ctx.notify(f"出荷 {no} を確定しました（{len(r['meisai'])} ロット）")
                self.sel, self.detail, self.last = None, None, None
                self.junbi = await souko.shukka_junbi_ichiran(self.db, self.kyoten)
                self.draw()

        C.confirm_dialog(self.ctx, "出荷の確定", f"出荷 {no} を確定し、在庫から出します。", run, ok_text="確定する")

    def do_torikeshi(self):
        no = self.sel

        async def run():
            r = await self.guarded(lambda: souko.haibun_torikeshi(self.db, self.u["user_cd"], no))
            if r:
                self.ctx.log("haibun-torikeshi", no)
                self.ctx.notify(f"出荷 {no} の配分を取り消しました" + C.jidou_kaijo_bun(r.get("jidou_kaijo")), "warn")
                self.sel, self.detail, self.last = None, None, None
                self.junbi = await souko.shukka_junbi_ichiran(self.db, self.kyoten)
                self.draw()

        C.confirm_dialog(self.ctx, "配分の取消", f"出荷 {no} の配分を取り消します。出荷場のロットは棚に戻してください。",
                         run, ok_text="取り消す", danger=True)

    def torikeshi_btn(self, shubetsu: str) -> list[ft.Control]:
        """確定した出荷・受入の取消へ（移動・出荷・受入の画面の取消を種類で絞って開く。承認の権限のときだけ）。"""
        if not torikeshi_kengen(self.ctx, KENGEN_IDOU_TORIKESHI):
            return []
        return [C.outline_button("取消", lambda: self.ctx.navigate("/idou", torikeshi=shubetsu), height=T.BTN_H, width=110,
                                 icon=ft.Icons.UNDO, key=f"btn_torikeshi_{shubetsu.lower()}")]

    def tab_junbi(self) -> ft.Control:
        # 出荷番号と出荷先は1つの列に重ねる（左の区画は狭く、列を分けると出荷先が切れて読めない）
        t = C.SelTable([("出荷先・出荷番号", 5), ("品目", 3), ("ピッキング", 84, "right")], self.pick_junbi, key="sj")
        t.set_rows([[ft.Column([C.txt(r["saki_mei"] or "", T.FS_BODY, bold=True, max_lines=1),
                                C.txt(f"{r['shukka_no']}" + (f"　受注 {'、'.join(r['juchu_nos'])}" if r.get("juchu_nos") else
                                                     (f"　参照 {r['gaibu_denpyou_no']}" if r["gaibu_denpyou_no"] else "")),
                                      T.FS_SMALL, color=T.SUB, max_lines=2)], spacing=0, tight=True),
                     C.txt(r["hinmoku"] or "", T.FS_SUB, max_lines=2),
                     C.txt(f"{r['picking_zumi']} / {r['lot_suu']}", T.FS_BODY, bold=True,
                           color=T.GREEN if r["lot_suu"] and r["picking_zumi"] == r["lot_suu"] else T.TEXT)]
                    for r in self.junbi], [r["shukka_no"] for r in self.junbi], self.sel,
                   empty_text="準備中の出荷はありません")
        if C.is_fiori():
            # Worklist＋FCL：左＝表のツールバー（題と件数・新しい出荷）＋表、右＝新規の配分か選んだ出荷の Object page
            begin = ft.Container(ft.Column([
                C.list_toolbar("準備中の出荷", len(self.junbi),
                               actions=self.torikeshi_btn("SHUKKA") + [C.outline_button("新しい出荷", self.start_new, height=T.BTN_H, icon=ft.Icons.ADD,
                                                         key="btn_new")]),
                ft.Container(t.control, expand=True)], spacing=10, expand=True), padding=16)
            if self.new:
                mid = self.new_form()
            elif self.detail:
                mid = self.picking_view()
            else:
                mid = C.empty_page("出荷が選ばれていません", hint="左から出荷を選ぶか、「新しい出荷」を押してください")
            return C.fcl(begin, mid, ratio=(4, 6))
        left = ft.Column([ft.Row([C.txt(f"準備中の出荷（{self.kyoten}）", T.FS_SUB, color=T.SUB, bold=True, expand=True),
                                  *self.torikeshi_btn("SHUKKA"),
                                  C.primary_button("新しい出荷", self.start_new, height=T.BTN_H, width=170,
                                                   icon=ft.Icons.ADD, key="btn_new")],
                                 vertical_alignment=ft.CrossAxisAlignment.CENTER),
                          ft.Container(t.control, expand=True)], spacing=10, expand=45)
        right = self.new_form() if self.new else (self.picking_view() if self.detail else ft.Column([
            C.next_step("左から出荷を選ぶか、「新しい出荷」を押してください"),
            C.txt("出荷先・品目・数量を入れると、古いロットから順に配分します", T.FS_SUB, color=T.SUB)], spacing=8, tight=True))
        return ft.Row([left, ft.Container(width=1, bgcolor=T.LINE), ft.Container(right, expand=55)], spacing=16,
                      vertical_alignment=ft.CrossAxisAlignment.STRETCH, expand=True)

    def new_form(self) -> ft.Control:
        n = self.new
        kbn = ft.Row([C.button(lbl, (lambda kk=k: self.set_kbn(kk)), selected=n["kbn"] == k, expand=1, key=f"kbn_{k}")
                      for k, lbl in SAKI], spacing=T.GAP)
        saki = C.button(n["saki_mei"] or "出荷先を選ぶ", self.choose_saki, selected=bool(n["saki"]), key="btn_saki",
                        sub="出荷先")
        ref = C.text_input(n["ref"], hint="参照番号（受注番号など。任意）", key="ref",
                           on_change=lambda v: n.__setitem__("ref", v))
        rows: list[ft.Control] = []
        for i, g in enumerate(n["gyou"]):
            def setq(v, gg=g):
                gg["qty"] = v
                self.refresh_haibun_btn()

            def rm(ii=i):
                n["gyou"].pop(ii)
                self.draw()

            rows.append(C.list_row(ft.Column([C.txt(f"{g['label']}　{g['mei']}", T.FS_BODY),
                                              ft.Row([C.txt(f"配分できる {C.fmt_qty(g['kanou'])} {g['tani']}", T.FS_SMALL,
                                                            color=T.SUB)]
                                                     + ([C.badge(f"出荷前検査が未了 {C.fmt_qty(g['kensa_mi'])}", "warn")]
                                                        if g.get("kensa_mi") else []), spacing=6, wrap=True)],
                                             spacing=0, tight=True),
                                   trailing=ft.Row([C.text_input(g["qty"], hint="数量", width=140,
                                                                 keyboard=ft.KeyboardType.NUMBER, key=f"qty_{i}",
                                                                 on_change=setq),
                                                    C.txt(g["tani"], T.FS_SUB, color=T.SUB),
                                                    C.icon_button(ft.Icons.CLOSE, rm, tooltip="行を消す", key=f"rm_{i}")],
                                                   spacing=8, tight=True)))
        self.haibun_slot = ft.Container(self.haibun_btn())
        if C.is_fiori():   # Object page（新規）：出荷先・品目と数量のセクション、配分する／やめるはフッター
            body: list[ft.Control] = [
                C.obj_section("出荷先", [kbn, saki, ref]),
                C.obj_section("品目と数量", [ft.Column(rows, spacing=0)],
                              actions=[C.outline_button("品目を足す", self.add_gyou, icon=ft.Icons.ADD, key="btn_gyou")])]
            if self.err:
                body.append(C.error_to_panel(self.err))
            return C.column_page(
                ft.Column(body, spacing=24, tight=True),
                header=C.object_header("新しい出荷", sub="ロットを配分"),
                footer=C.footer_bar([C.button("やめる", lambda: (setattr(self, "new", None), self.draw()), kind="text",
                                              width=120), self.haibun_slot]))
        ctrls: list[ft.Control] = [C.section_title("新しい出荷（ロットを配分）", size=T.FS_H2 - 2), kbn, saki, ref,
                                   ft.Column(rows, spacing=0),
                                   C.outline_button("品目を足す", self.add_gyou, icon=ft.Icons.ADD, key="btn_gyou")]
        if self.err:
            ctrls.append(C.error_to_panel(self.err))
        ctrls.append(ft.Row([C.button("やめる", lambda: (setattr(self, "new", None), self.draw()), kind="text",
                                      width=120), ft.Container(expand=True), self.haibun_slot]))
        return ft.Column(ctrls, spacing=12, scroll=ft.ScrollMode.AUTO)

    def haibun_btn(self) -> ft.Control:
        n = self.new or {}
        ok = bool(n.get("saki")) and bool(n.get("gyou")) and all((_d(g["qty"]) or 0) > 0 for g in n["gyou"])
        return C.primary_button("配分する", self.do_haibun, width=220, disabled=not ok, key="btn_haibun")

    def refresh_haibun_btn(self):
        slot = getattr(self, "haibun_slot", None)
        if slot is not None:
            slot.content = self.haibun_btn()
            try:
                slot.update()
            except Exception:  # noqa: BLE001
                pass

    def picking_view(self) -> ft.Control:
        d = self.detail
        prep = d["joutai_kbn"] == "PREP"
        head = ft.Row([C.txt(d["shukka_no"], T.FS_H2, bold=True),
                       C.badge(f"ピッキング {d['picking_zumi']} / {d['lot_suu']}",
                               "ok" if d["picking_zumi"] == d["lot_suu"] else "warn")],
                      spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        juchu_nos = d.get("juchu_nos") or []
        info = C.txt(f"{dict(SAKI)[d['shukkasaki_kbn']]}　"
                     f"{d['saki_mei'] or ''}" + (f"　受注 {'、'.join(juchu_nos)}" if juchu_nos else
                                                 (f"　参照 {d['gaibu_denpyou_no']}" if d["gaibu_denpyou_no"] else "")),
                     T.FS_SUB, color=T.SUB)
        goukei = C.txt("　".join(f"{_hin(g)} {C.fmt_qty(g['suuryou'])} {g['tani']}" for g in d["goukei"]), T.FS_BODY)
        fiori = C.is_fiori()
        ctrls: list[ft.Control] = [] if fiori else [head, info, goukei] + (
            [ft.Row(self.juchu_links(juchu_nos), spacing=8, wrap=True)] if self.juchu_links(juchu_nos) else [])
        if prep:
            nokori = d["lot_suu"] - d["picking_zumi"]
            ctrls.append(C.next_step(f"下のロットを置き場所から取り、現品票をスキャンしてください（あと {nokori}）" if nokori
                                     else "そろいました。「出荷を確定」を押すと在庫から出します", key="sk_tsugi"))
            ctrls.append(C.scan_field(self, "pick_scan", "配分したロットの現品票をスキャン（出荷場へ）", self.on_pick_scan,
                                      candidates=self.pick_kouho).control)
        if self.err:
            ctrls.append(C.error_to_panel(self.err))
        elif self.last and self.last["kind"] == "warn":
            ctrls.append(C.message_panel(f"{self.last['text']}。{self.last.get('sub') or ''}", "WARN"))
        elif self.last:
            ctrls.append(C.status_line(self.last["text"], self.last["kind"], sub=self.last.get("sub")))
        t = C.Table([("", 34), ("現品票", 168), ("品目", 3), ("配分", 96, "right"), ("", 12), ("置き場所", 3)], scroll=False)
        t.set_rows([[C.state_icon("ok" if m["picking_zumi"] else "mi", 22),
                     C.txt(m["genpinhyo_no"], T.FS_SUB, bold=True),
                     C.txt(_hin(m), T.FS_SUB),
                     C.txt(f"{C.fmt_qty(m['suuryou'])} {m['tani']}", T.FS_SUB),
                     "",
                     ft.Row([C.txt(m["hokan_basho_mei"] or "—", T.FS_SUB)]
                            + ([C.badge(f"分割（ロット {C.fmt_qty(m['lot_suuryou'])}）", "warn")] if m["bunkatsu"] else [])
                            + ([C.badge("期限切れ", "error")] if m.get("kigen_gire") else [])
                            + ([C.badge("出荷前検査が未了", "warn")] if m.get("shukka_kensa_mi") else []),
                            spacing=6, wrap=True)] for m in d["meisai"]])
        if fiori:
            # Object page：見出し（出荷番号・ピッキングの札・出荷先と品目の要点）、セクション「配分したロット」、
            # 取消と確定はフッター
            header = C.object_header(
                d["shukka_no"],
                tags=[C.badge(f"ピッキング {d['picking_zumi']} / {d['lot_suu']}",
                              "ok" if d["picking_zumi"] == d["lot_suu"] else "warn")],
                attrs=[("出荷先", f"{dict(SAKI)[d['shukkasaki_kbn']]}　{d['saki_mei'] or ''}"),
                       ("受注", "、".join(juchu_nos)) if juchu_nos else ("参照", d["gaibu_denpyou_no"] or "—"),
                       ("品目と数量", goukei)],
                actions=self.juchu_links(juchu_nos))
            body = ctrls + [C.obj_section("配分したロット", t.control, count=d["lot_suu"])]
            footer = C.footer_bar([
                C.button("配分を取り消す", self.do_torikeshi, kind="danger", width=190, key="btn_torikeshi"),
                C.primary_button("出荷を確定", self.do_kakutei, width=220, key="btn_kakutei",
                                 disabled=d["picking_zumi"] != d["lot_suu"])]) if prep else None
            return C.column_page(ft.Column(body, spacing=14, tight=True), header=header, footer=footer)
        ctrls.append(t.control)
        if prep:
            ctrls.append(ft.Row([C.button("配分を取り消す", self.do_torikeshi, kind="danger", width=190, key="btn_torikeshi"),
                                 ft.Container(expand=True),
                                 C.primary_button("出荷を確定", self.do_kakutei, width=220, key="btn_kakutei",
                                                  disabled=d["picking_zumi"] != d["lot_suu"])]))
        return ft.Column(ctrls, spacing=10, scroll=ft.ScrollMode.AUTO)

    def juchu_links(self, juchu_nos: list) -> list[ft.Control]:
        """受注から作った出荷：受注の画面へ戻るボタン（受注を開ける利用者だけ）。"""
        m = next((x for x in getattr(self.ctx, "screens", None) or [] if getattr(x, "ROUTE", None) == "/juchu"), None)
        if not juchu_nos or m is None or not self.ctx.can_open(m):
            return []
        return [C.button(f"受注 {no}", (lambda n=no: self.ctx.navigate("/juchu", no=n)), kind="text",
                         icon=ft.Icons.RECEIPT_LONG_OUTLINED, height=44, size=T.FS_SUB, width=250,
                         key=f"btn_juchu_{i}")
                for i, no in enumerate(juchu_nos)]

    # ================================================================ 仕入先受入
    async def uk_choose(self, what: str):
        if what == "tori":
            items = [{"value": t["torihikisaki_cd"], "label": f"{t['torihikisaki_cd']}　{t['torihikisaki_mei']}"}
                     for t in await master.torihikisaki_list(self.db, self.u.get("houjin_cd"))
                     if t["torihikisaki_kbn"] == "SUPPLIER"]
            title = "仕入先"
        elif what == "hin":
            items = [{"value": h["hinmoku_id"], "label": f"{_hin(h)}　{h['hinmoku_mei']}",
                      "sub": f"{label('HINMOKU_KBN', h['hinmoku_kbn'])}　{h['kijun_tani']}"}
                     for h in await master.hinmoku_list(self.db, houjin_cd=self.u.get("houjin_cd"))
                     if h["hinmoku_kbn"] == "RAW"]
            title = "品目（原材料）"
        else:
            items = [{"value": c, "label": n} for c, n in (("SHELF", "部材棚"), ("RECV", "受入場"))]
            title = "置き場所"

        async def chosen(v):
            self.uk[what] = next(i for i in items if i["value"] == v)
            if what in ("tori", "hin"):
                await self.uk_tanka_shokichi()
            self.draw()

        C.choice_dialog(self.ctx, title, items, chosen)

    async def uk_tanka_shokichi(self):
        """仕入先と品目がそろったら、単価に仕入単価マスタの値を入れる（無ければ空）。"""
        u = self.uk
        if not (u["tori"] and u["hin"]):
            return
        r = await C.run_guarded(self.ctx, lambda: genka.ukeire_tanka_shokichi(
            self.db, kyoten_cd=self.kyoten, hinmoku_id=u["hin"]["value"], torihikisaki_cd=u["tori"]["value"]))
        if r:
            u["tanka"] = C.fmt_qty(r["tanka"], blank="").replace(",", "") if r["tanka"] is not None else ""
            u["tanka_tani"] = f"{r['tsuuka_cd'] or ''}/{r['tani']}"

    async def uk_touroku(self):
        u = self.uk
        q = _d(u["qty"])
        if not (u["tori"] and u["hin"]) or q is None or q <= 0:
            self.uk_err = {"message": "仕入先・品目・数量を入れてください。", "level": "WARN"}
            self.draw()
            return

        async def on_err(ge):
            self.uk_err = ge
            self.draw()

        r = await self.guarded(lambda: idou.ukeire(
            self.db, self.u["user_cd"], kyoten_cd=self.kyoten, ukeiremoto_kbn="SUPPLIER",
            hinmoku_id=u["hin"]["value"], suuryou=str(q), torihikisaki_cd=u["tori"]["value"], tanka=u["tanka"],
            shiiresaki_lot_no=u["lotno"].strip() or None, gaibu_denpyou_no=u["denpyou"].strip() or None,
            hokan_basho_cd=u["basho"]["value"], seizou_bi=u["seizou"].strip() or None,
            shiyou_kigen_bi=u["kigen"].strip() or None), on_error=on_err)
        if r:
            self.uk_err = None
            self.uk_last = r
            self.ctx.log("shiire-ukeire", {"ukeire_no": r["ukeire_no"], "no": r["lot"]["genpinhyo_no"]})
            self.ctx.notify(f"受入 {r['ukeire_no']}：現品票 {r['lot']['genpinhyo_no']} を発行しました")
            u.update({"qty": "", "lotno": "", "denpyou": "", "seizou": "", "kigen": ""})
            await self.uk_tanka_shokichi()
            self.uk_rows = await souko.shiire_ukeire_ichiran(self.db, self.kyoten)
            self.draw()

    def tab_ukeire(self) -> ft.Control:
        u = self.uk
        basho = u["basho"]
        unit = ""
        if u["hin"]:
            unit = u["hin"]["sub"].split("　")[-1]
        fiori = C.is_fiori()
        form: list[ft.Control] = [
            ft.Container() if fiori else C.section_title(f"仕入先から受入（{self.kyoten}）", size=T.FS_H2 - 2),
            ft.Row([C.button(u["tori"]["label"] if u["tori"] else "仕入先を選ぶ", lambda: self.uk_choose("tori"),
                             selected=bool(u["tori"]), expand=1, sub="仕入先", key="uk_tori"),
                    C.button(u["hin"]["label"] if u["hin"] else "品目を選ぶ", lambda: self.uk_choose("hin"),
                             selected=bool(u["hin"]), expand=1, sub="品目", key="uk_hin")], spacing=T.GAP),
            ft.Row([C.text_input(u["qty"], hint="数量", width=150, keyboard=ft.KeyboardType.NUMBER, key="uk_qty",
                                 on_change=lambda v: u.__setitem__("qty", v)),
                    C.txt(unit, T.FS_BODY, color=T.SUB),
                    C.button(basho["label"], lambda: self.uk_choose("basho"), width=140, sub="置き場所", key="uk_basho")],
                   spacing=T.GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Row([C.text_input(u["tanka"], hint="単価", width=150, keyboard=ft.KeyboardType.NUMBER, key="uk_tanka",
                                 on_change=lambda v: u.__setitem__("tanka", v)),
                    C.txt(u["tanka_tani"], T.FS_BODY, color=T.SUB)],
                   spacing=T.GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            C.text_input(u["lotno"], hint="仕入先ロット番号（任意）", key="uk_lotno", on_change=lambda v: u.__setitem__("lotno", v)),
            # 製造日・使用期限（任意。省くと製造日＝受入日、期限＝製造日＋品目の有効日数。DESIGN_NOTES 170）
            ft.Row([C.text_input(u["seizou"], hint="製造日（任意）", expand=1, key="uk_seizou",
                                 on_change=lambda v: u.__setitem__("seizou", v)),
                    C.text_input(u["kigen"], hint="使用期限（任意）", expand=1, key="uk_kigen",
                                 on_change=lambda v: u.__setitem__("kigen", v))], spacing=T.GAP),
            C.text_input(u["denpyou"], hint="納品書番号（任意）", key="uk_denpyou",
                         on_change=lambda v: u.__setitem__("denpyou", v)),
        ]
        if self.uk_err:
            form.append(C.error_to_panel(self.uk_err))
        elif self.uk_last:
            r = self.uk_last
            form.append(ft.Row([C.state_icon("ok", 24),
                                C.txt(f"受入 {r['ukeire_no']}　現品票 {r['lot']['genpinhyo_no']}　{_hin(r['lot'])} "
                                      f"{C.fmt_qty(r['lot']['suuryou'])} {r['lot']['tani']}　製造 {r['lot']['seizou_bi']}"
                                      + (f"　期限 {r['lot']['shiyou_kigen_bi']}" if r["lot"].get("shiyou_kigen_bi") else ""),
                                      T.FS_BODY, expand=True)],
                               spacing=8))
        if not (u["tori"] and u["hin"]):
            form.append(C.next_step("仕入先と品目を選び、数量を入れてください", key="uk_tsugi"))
        touroku = C.primary_button("受入を登録", self.uk_touroku, width=240, key="uk_touroku",
                                   disabled=not (u["tori"] and u["hin"]))
        if not fiori:
            form.append(ft.Row([ft.Container(expand=True), touroku]))
        shuusei = genka_kengen(self.ctx, KENGEN_SHIME)   # 原価の権限があれば行を押して単価を直せる
        t = C.Table([("受入", 4), ("現品票", 128), ("品目", 2), ("数量・単価", 92, "right")], scroll=True,
                    on_row_click=self.tanka_dialog if shuusei else None)
        t.set_rows([[ft.Column([C.txt(r["ukeire_no"], T.FS_SMALL, bold=True, no_wrap=True),
                                C.txt(f"{C.fmt_dt(r['ukeire_nichiji'], fmt='%m/%d %H:%M')}　{r['torihikisaki_mei'] or ''}",
                                      T.FS_SMALL, color=T.SUB, max_lines=1)], spacing=0, tight=True),
                     C.txt(r["genpinhyo_no"], T.FS_SMALL, no_wrap=True), C.txt(_hin(r), T.FS_SMALL, max_lines=1),
                     ft.Column([C.txt(f"{C.fmt_qty(r['suuryou'])} {r['tani']}", T.FS_SMALL, no_wrap=True),
                                C.txt(f"@{C.fmt_qty(r['ukeire_tanka'])}" if r.get("ukeire_tanka") is not None else "単価なし",
                                      T.FS_SMALL - 1, no_wrap=True,
                                      color=T.SUB if r.get("ukeire_tanka") is not None else T.ORANGE)],
                               spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.END)]
                    for r in self.uk_rows], keys=[r["ukeire_no"] for r in self.uk_rows],
                   empty_text="受入はまだありません")
        if fiori:
            # 左の列＝入力のページ（受入の内容のセクション、受入を登録はフッター）、右の列＝最近の受入の一覧
            begin = C.column_page(
                ft.Column([C.obj_section("受入の内容", form[1:7]), *form[7:]], spacing=16, tight=True),
                header=C.object_header("仕入先から受入", sub=self.kyoten), footer=C.footer_bar([touroku]))
            mid = ft.Container(ft.Column([C.list_toolbar("最近の受入", len(self.uk_rows),
                                                          actions=self.torikeshi_btn("UKEIRE")),
                                          ft.Container(t.control, expand=True)], spacing=10, expand=True), padding=16)
            return C.fcl(begin, mid, ratio=(5, 5))
        return ft.Row([ft.Column(form, spacing=12, expand=42, scroll=ft.ScrollMode.AUTO),
                       ft.Container(width=1, bgcolor=T.LINE),
                       ft.Column([ft.Row([C.txt("最近の受入", T.FS_SUB, color=T.SUB, bold=True, expand=True),
                                          *self.torikeshi_btn("UKEIRE")], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                                  t.control], spacing=6, expand=58)],
                      spacing=16, vertical_alignment=ft.CrossAxisAlignment.STRETCH, expand=True)

    def tanka_dialog(self, ukeire_no: str):
        """受入単価の訂正（原価の権限があるとき。締めた月の受入は TANKA_SHIME_ZUMI を赤で出す）。部品は
        zaiko_ukeharai.ukeire_tanka_dialog（受払表の警告・移動・出荷・受入の画面と共通）。"""
        r = next((x for x in self.uk_rows if x["ukeire_no"] == ukeire_no), None)

        async def done(_res):
            self.uk_rows = await souko.shiire_ukeire_ichiran(self.db, self.kyoten)
            self.draw()

        return ukeire_tanka_dialog(self.ctx, r, done) if r else None

    # ================================================================ 棚卸
    async def tana_kaishi(self):
        async def on_err(ge):
            self.tana_err = ge
            self.draw()

        r = await self.guarded(lambda: souko.tanaoroshi_kaishi(self.db, self.u["user_cd"], self.kyoten), on_error=on_err)
        if r:
            self.tana, self.tana_err = r, None
            self.tana_list = await souko.tanaoroshi_ichiran(self.db, self.kyoten)
            self.ctx.log("tana-kaishi", {"no": r["tanaoroshi_no"], "lots": r["lot_suu"]})
            self.draw()

    async def tana_scan(self, v: str):
        no = v.strip().upper()
        # 帳簿は数えた時点の数量なので、読むたびに明細を読み直す（DESIGN_NOTES 217）
        self.tana = await souko.tanaoroshi_shousai(self.db, self.tana["tanaoroshi_no"])
        row = next((m for m in self.tana["meisai"] if m["genpinhyo_no"] == no), None)
        self.tana_err = None
        self.count = row or {"genpinhyo_no": no, "choubo_suuryou": None, "itm_cd": "", "sub1": "", "hinmoku_mei": "",
                             "tani": "", "jitsudana_suuryou": None}
        q = row["jitsudana_suuryou"] if row and row["jitsudana_suuryou"] is not None else (row or {}).get("choubo_suuryou")
        self.count_qty = C.fmt_qty(q, blank="").replace(",", "") if q is not None else ""
        self.ctx.log("tana-scan", no)
        self.draw()
        await self.focus_qty()

    async def focus_qty(self):
        """読んだ後は実棚数量の欄へ（スキャン欄の再フォーカスより後に。リーダーの次の入力を数量として受ける）。"""
        import asyncio

        await asyncio.sleep(0.15)
        try:
            await self.qty_field.focus()
        except Exception:  # noqa: BLE001
            pass

    async def tana_kouho(self):
        return [{"value": m["genpinhyo_no"], "label": m["genpinhyo_no"],
                 "sub": f"{_hin(m)}　帳簿 {C.fmt_qty(m['choubo_suuryou'])} {m['tani']}　{m['hokan_basho_mei'] or ''}"}
                for m in (self.tana or {}).get("meisai", []) if m["jitsudana_suuryou"] is None]

    async def tana_submit(self, v: str):
        self.count_qty = v
        await self.tana_nyuuryoku()

    async def tana_nyuuryoku(self):
        c = self.count
        q = _d(self.count_qty)
        if c is None or q is None:
            return

        async def on_err(ge):
            self.tana_err = ge
            self.draw()

        r = await self.guarded(lambda: souko.jitsudana_nyuuryoku(self.db, self.u["user_cd"], self.tana["tanaoroshi_no"],
                                                                 c["genpinhyo_no"], str(q)), on_error=on_err)
        if r:
            self.tana_last = r
            self.count = None
            self.tana = await souko.tanaoroshi_shousai(self.db, self.tana["tanaoroshi_no"])
            self.ctx.log("tana-nyuuryoku", {"no": r["genpinhyo_no"], "sai": str(r["sai_suuryou"])})
            self.draw()
            # 数量の欄（フォーカスを持っていた）が消えたので、次のロットの読取のためにスキャン欄へ戻す（描き直しても同じ
            # 欄を使い続けるので、作り直した欄の autofocus では戻らない。DESIGN_NOTES 279）
            C.refocus_scan()

    def tana_kakutei(self):
        t = self.tana
        mi = t["lot_suu"] - t["nyuuryoku_zumi"]

        async def run():
            async def on_err(ge):
                self.tana_err = ge
                self.draw()

            r = await self.guarded(lambda: souko.tanaoroshi_kakutei(self.db, self.u["user_cd"], t["tanaoroshi_no"]),
                                   on_error=on_err)
            if r:
                self.ctx.log("tana-kakutei", {"no": t["tanaoroshi_no"], "chousei": len(r["chousei"]),
                                              "tobashi": len(r["tobashi"])})
                tb = r["tobashi"]
                tobashi_bun = ("。調整しなかったロット：" + "、".join(f"{x['genpinhyo_no']}（{x['riyuu']}）" for x in tb[:3])
                               + (f" ほか {len(tb) - 3} 件" if len(tb) > 3 else "")) if tb else ""
                self.ctx.notify(f"棚卸 {t['tanaoroshi_no']} を確定しました（調整 {len(r['chousei'])} 件）" + tobashi_bun
                                + C.jidou_kaijo_bun(r.get("jidou_kaijo")),
                                "warn" if r.get("jidou_kaijo") or tb else "info")
                self.tana, self.count, self.tana_last = None, None, None
                self.tana_list = await souko.tanaoroshi_ichiran(self.db, self.kyoten)
                self.draw()

        C.confirm_dialog(self.ctx, "棚卸の確定", f"差異を棚卸調整として在庫に反映します。"
                         + (f"数えていない {mi} ロットは帳簿どおりにします。" if mi else ""), run, ok_text="確定する")

    def tab_tana(self) -> ft.Control:
        if not self.tana:
            t = C.Table([("棚卸", 3), ("基準日時", 3), ("状態", 2), ("ロット", 90, "right"), ("差異", 90, "right")])
            t.set_rows([[C.txt(r["tanaoroshi_no"], T.FS_SUB, bold=True), C.fmt_dt(r["kijun_nichiji"]),
                         label("T_TANAOROSHI.JOUTAI_KBN", r["joutai_kbn"]), str(r["lot_suu"]), str(r["sai_suu"])]
                        for r in self.tana_list], empty_text="棚卸の記録はありません")
            if C.is_fiori():   # 1列のページ：棚卸の一覧（表のツールバー）、棚卸を始めるはフッター
                body: list[ft.Control] = [C.list_toolbar("棚卸の記録", len(self.tana_list))]
                if self.tana_err:
                    body.append(C.error_to_panel(self.tana_err))
                body += [C.next_step("「棚卸を始める」を押すと、拠点のロットを並べて数え始めます", key="tana_tsugi"),
                         ft.Container(t.control, expand=True)]
                return C.fcl(C.column_page(ft.Column(body, spacing=10, expand=True), scroll=False,
                                           footer=C.footer_bar([C.primary_button("棚卸を始める", self.tana_kaishi, width=220,
                                                                                 key="btn_tana_kaishi")])))
            ctrls: list[ft.Control] = [ft.Row([C.txt(f"棚卸（{self.kyoten}）", T.FS_H2 - 2, bold=True, expand=True),
                                               C.primary_button("棚卸を始める", self.tana_kaishi, width=220,
                                                                key="btn_tana_kaishi")])]
            if self.tana_err:
                ctrls.append(C.error_to_panel(self.tana_err))
            ctrls.append(C.next_step("「棚卸を始める」を押すと、拠点のロットを並べて数え始めます", key="tana_tsugi"))
            ctrls.append(ft.Container(t.control, expand=True))
            return ft.Column(ctrls, spacing=12, expand=True)
        t = self.tana
        fiori = C.is_fiori()
        head = ft.Container() if fiori else ft.Row([C.txt(t["tanaoroshi_no"], T.FS_H2, bold=True),
                       C.badge(f"数えた {t['nyuuryoku_zumi']} / {t['lot_suu']}", "primary"),
                       C.badge(f"差異 {t['sai_suu']}", "warn" if t["sai_suu"] else "neutral"),
                       ft.Container(expand=True),
                       C.primary_button("棚卸を確定", self.tana_kakutei, width=200, height=T.BTN_H, key="btn_tana_kakutei")],
                      spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        # 使い続ける欄（数量の欄へのフォーカスは tana_scan の後に qty_field.focus() で移す）。数量の入力中は数量の欄が
        # autofocus を持つので、スキャン欄は autofocus にしない（タブを切り替えて戻ったとき、数量の欄がフォーカスを取る）
        ctrls = [head, C.scan_field(self, "tana_scan", "数えるロットの現品票をスキャン", self.tana_scan,
                                    candidates=self.tana_kouho, autofocus=not self.count).control]
        if self.tana_err:
            ctrls.append(C.error_to_panel(self.tana_err))
        if not self.count and not self.tana_last:
            ctrls.append(C.next_step("ロットの現品票をスキャンし、数えた数量を入れます。終わったら「棚卸を確定」", key="tana_tsugi"))
        if self.count:
            c = self.count
            self.qty_field = C.text_input(self.count_qty, hint="実棚数量", width=180, keyboard=ft.KeyboardType.NUMBER,
                                          autofocus=True, key="tana_qty",
                                          on_change=lambda v: setattr(self, "count_qty", v), on_submit=self.tana_submit)
            ctrls.append(ft.Container(ft.Row([
                ft.Column([C.txt(c["genpinhyo_no"], T.FS_BODY + 2, bold=True),
                           C.txt(f"{_hin(c)}　帳簿 {C.fmt_qty(c.get('genzai_suuryou', c['choubo_suuryou']))} {c['tani']}"
                                 if c.get("choubo_suuryou") is not None else "明細に無いロット（拠点のロットなら足します）",
                                 T.FS_SUB, color=T.SUB)], spacing=2, expand=True, tight=True),
                self.qty_field,
                C.primary_button("実棚を登録", self.tana_nyuuryoku, height=T.BTN_H, width=170, key="btn_jitsudana")],
                spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                bgcolor=T.SELECTED_BG, border_radius=T.RADIUS, padding=12))
        elif self.tana_last:
            r = self.tana_last
            sai = r["sai_suuryou"]
            ctrls.append(C.status_line(f"{r['genpinhyo_no']}　実棚 {C.fmt_qty(r['jitsudana_suuryou'])}",
                                       "ok" if sai == 0 else "warn",
                                       sub="差異なし" if sai == 0 else f"差異 {'+' if sai > 0 else ''}{C.fmt_qty(sai)}"))
        tb = C.Table([("現品票", 3), ("品目", 3), ("置き場所", 2), ("帳簿", 100, "right"), ("実棚", 100, "right"),
                      ("差異", 90, "right")])
        rows = []
        for m in t["meisai"]:
            sai = m["sai_suuryou"]
            rows.append([C.txt(m["genpinhyo_no"], T.FS_SUB, bold=True), C.txt(f"{_hin(m)}", T.FS_SUB),
                         C.txt(m["hokan_basho_mei"] or "—", T.FS_SUB), f"{C.fmt_qty(m['choubo_suuryou'])} {m['tani']}",
                         C.fmt_qty(m["jitsudana_suuryou"]),
                         C.txt("—" if sai is None else (f"{'+' if sai > 0 else ''}{C.fmt_qty(sai)}" if sai != 0 else "0"),
                               T.FS_BODY, bold=bool(sai), color=T.ORANGE if sai not in (None, 0) else T.TEXT)])
        tb.set_rows(rows)
        if fiori:
            # Object page：見出し（棚卸番号・数えた数と差異の札）、スキャンと実棚の入力、明細の表、確定はフッター
            header = C.object_header(t["tanaoroshi_no"], sub=self.kyoten,
                                     tags=[C.badge(f"数えた {t['nyuuryoku_zumi']} / {t['lot_suu']}", "primary"),
                                           C.badge(f"差異 {t['sai_suu']}", "warn" if t["sai_suu"] else "neutral")])
            body = ctrls[1:] + [C.list_toolbar("明細", len(t["meisai"])), ft.Container(tb.control, expand=True)]
            return C.fcl(C.column_page(ft.Column(body, spacing=10, expand=True), header=header, scroll=False,
                                       footer=C.footer_bar([C.primary_button("棚卸を確定", self.tana_kakutei, width=200,
                                                                             key="btn_tana_kakutei")])))
        ctrls.append(ft.Container(tb.control, expand=True))
        return ft.Column(ctrls, spacing=10, expand=True)


async def build(ctx, params: dict) -> ft.Control:
    s = Souko(ctx, params)
    await C.run_guarded(ctx, s.load)
    s.draw()
    return s.root
