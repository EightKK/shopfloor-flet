"""受注（Web 画面）：受注の一覧・登録・詳細（変更・取消・打ち切り・行の追加）、ロットの引当（提案・選び直し・解除）、
再引当、出荷準備（→ 倉庫のピッキング）、CSV 取込（DESIGN_NOTES 120〜132、画面は 133〜）。

タブ「受注」：一覧（絞り込み：出荷拠点・受注先・状態・警告のみ）。行を押すと詳細（標準・SmartHR風・SmartCraft風は全幅の
  ページ、SAP Fiori風は一覧と詳細の2列）。詳細の明細の行を押すと、その行の引当中のロットと解除の履歴、行の操作。
  「引当を選ぶ」で候補（古い順の提案）を数量つきで選び直す。「出荷準備」で行を選んで倉庫の準備中の出荷を作る。
タブ「取込」：CSV（.xlsx も）の受注の取込とテンプレート（torikomi.juchu_torikomi・juchu_template）。
参照は受注の参照か倉庫の人（kengen.JUCHU_SANSHOU）。登録・引当・出荷準備・取込は受注の登録（JUCHU_TOUROKU）のときだけ出す。
"""
from __future__ import annotations

import sys
from decimal import Decimal, InvalidOperation

import flet as ft

from genpin.schema.codes import label
from genpin.services import juchu, kengen, master, torikomi
from genpin.services.kengen import kengen_ari

from .. import components as C
from .. import theme as T

ROUTE = "/juchu"
TITLE = "受注"
GROUP = "販売"
ORDER = 10
ICON = ft.Icons.RECEIPT_LONG_OUTLINED
FIORI_SURFACE = True   # SAP Fiori風では自分で面を持つ（C.fiori_page＋C.fcl）
KENGEN = kengen.JUCHU_SANSHOU   # 受注の参照、または倉庫の人（移動・出荷・受入・倉庫の参照以上）

TABS = ["受注", "取込"]
JOUTAI = [("OPEN", "未完了"), ("DONE", "完了"), ("CANCELLED", "取消")]
KEIKOKU_MEI = {"JUCHU_NOUKI_OKURE": "納期遅れ", "JUCHU_HIKIATE_FUSOKU": "引当不足", "JUCHU_JIDOU_KAIJO": "自動解除"}
SHINCHOKU_KIND = {"KANRYOU": "ok", "MI_HIKIATE": "neutral", "UCHIKIRI": "neutral", "TORIKESHI": "neutral"}


def _d(v) -> Decimal:
    try:
        return Decimal(str(v).replace(",", "").strip()) if str(v if v is not None else "").strip() else Decimal(0)
    except InvalidOperation:
        return Decimal(-1)


def _plain(v) -> str:
    """入力欄に入れる数（桁区切りなし）。"""
    if v is None or v == "":
        return ""
    return format(Decimal(str(v)).normalize(), "f")


def _hin(r: dict) -> str:
    return f"{r.get('itm_cd') or ''} {r.get('sub1') or ''}".strip()


def _okure(keikoku: list) -> bool:
    return any(k["code"] == "JUCHU_NOUKI_OKURE" for k in keikoku or [])


def _keikoku_badges(keikoku: list) -> list[ft.Control]:
    """警告の小札（橙。同じ種類は1つ）。"""
    seen = list(dict.fromkeys(k["code"] for k in keikoku or []))
    return [C.badge(KEIKOKU_MEI.get(c, c), "warn") for c in seen]


def _shinchoku(code: str) -> ft.Control:
    return C.badge(label("JUCHU_SHINCHOKU", code), SHINCHOKU_KIND.get(code, "primary"))


def _kingaku_cell(r: dict) -> ft.Control:
    """一覧の金額。単価の無い行があれば、除いた行の数を明細と同じ橙の「単価なし」で添える（DESIGN_NOTES 199）。"""
    kin = C.txt(f"{C.fmt_qty(r['kingaku'])} {r['tsuuka_cd']}" if r["kingaku"] is not None else "—", T.FS_SUB)
    n = r.get("tanka_nashi_suu") or 0
    if not n:
        return kin
    return ft.Column([kin, C.txt(f"単価なし {n} 行", T.FS_SMALL, color=T.ORANGE)], spacing=0, tight=True,
                     horizontal_alignment=ft.CrossAxisAlignment.END)


def _picker(ctx, on_result=None) -> ft.FilePicker:
    """画面を開くたびに FilePicker を作り直す（master_hoshu・settei と同じ。使い回すと2回目にファイル選択が開かない）。"""
    old = getattr(ctx, "_file_picker", None)
    if old is not None and old in ctx.page.services:
        ctx.page.services.remove(old)
    p = ft.FilePicker(on_result=on_result)
    ctx.page.services.append(p)
    ctx._file_picker = p
    ctx.page.update()
    return p


class Juchu:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.u = ctx.user
        self.root = ft.Container(expand=True)
        self.touroku = not ctx.kengen_mode or kengen_ari(self.u.get("kengen"), kengen.JUCHU_TOUROKU)
        self.tab = 1 if str(params.get("tab")) == "1" and self.touroku else 0
        self.f = {"kyoten": None, "tori": None, "joutai": None, "keikoku": False}
        self.f_label: dict = {}
        self.rows: list[dict] = []
        self.sel: str | None = params.get("no") or None
        self.d: dict | None = None
        self.gyou: int | None = None
        self.hk: dict | None = None          # 引当の選び直し {'gyou','k': hikiate_kouho,'qty': {現品票: 文字}}
        self.new: dict | None = None         # 登録・行の追加の入力
        self.err = None
        self.last: dict | None = None        # 直前の操作の結果 {'kind','text','shukka_no'?}
        self.tk = {"hikiate": False, "res": None, "err": None}
        self.picker = _picker(ctx, self.on_pick) if self.touroku else None
        self.kyotens: list[dict] = []
        self.kouho: list[dict] = []

    @property
    def browser(self) -> bool:
        return sys.platform == "emscripten"

    async def guarded(self, fn, on_error=None):
        return await C.run_guarded(self.ctx, fn, on_error=on_error)

    def can(self, route: str) -> bool:
        m = next((x for x in getattr(self.ctx, "screens", None) or [] if getattr(x, "ROUTE", None) == route), None)
        return m is not None and self.ctx.can_open(m)

    # ================================================================ 読み込み
    async def load(self):
        hj = self.u.get("houjin_cd")
        if not self.kyotens:
            self.kyotens = [k for k in await master.kyoten_list(self.db, hj) if k["kyoten_kbn"] != "SUBCON"]
        f = self.f
        self.rows = await juchu.juchu_ichiran(self.db, houjin_cd=hj, kyoten_cd=f["kyoten"], torihikisaki_cd=f["tori"],
                                              joutai_kbn=f["joutai"], keikoku_nomi=f["keikoku"])
        if self.sel:
            self.d = await self.guarded(lambda: juchu.juchu_shousai(self.db, self.sel))
            if self.d is None:
                self.sel = None
        self.ctx.log("juchu", {"rows": len(self.rows), "sel": self.sel, "f": f,
                               "keikoku": sum(1 for r in self.rows if r["keikoku"])})

    async def reload(self):
        await self.guarded(self.load)
        self.draw()

    async def set_tab(self, i: int):
        self.tab = i
        self.new, self.err = None, None
        await self.reload()

    # ================================================================ 絞り込み
    def pick_filter(self, name: str):
        if name == "kyoten":
            items = [{"value": k["kyoten_cd"], "label": f"{k['kyoten_cd']} {k['kyoten_mei']}"} for k in self.kyotens]
            title = "出荷拠点"
        elif name == "tori":
            seen: dict = {}
            for r in self.rows:
                seen.setdefault(r["torihikisaki_cd"], r["saki_mei"])
            items = [{"value": c, "label": f"{c}　{n}"} for c, n in sorted(seen.items())]
            if self.f["tori"] and self.f["tori"] not in seen:
                items.append({"value": self.f["tori"], "label": self.f_label.get("tori", self.f["tori"])})
            title = "受注先"
        elif name == "joutai":
            items = [{"value": c, "label": n} for c, n in JOUTAI]
            title = "状態"
        else:
            items = [{"value": "1", "label": "警告のあるものだけ"}]
            title = "警告"
        items = [{"value": "", "label": "すべて"}] + items

        async def chosen(v):
            self.f[name] = (v == "1") if name == "keikoku" else (v or None)
            self.f_label[name] = next((i["label"] for i in items if i["value"] == v), v)
            await self.reload()

        C.choice_dialog(self.ctx, title, items, chosen)

    async def clear_filter(self):
        self.f = {"kyoten": None, "tori": None, "joutai": None, "keikoku": False}
        await self.reload()

    def filter_bar(self) -> ft.Control:
        jl = dict(JOUTAI)
        vals = {"kyoten": self.f["kyoten"], "tori": self.f_label.get("tori") if self.f["tori"] else None,
                "joutai": jl.get(self.f["joutai"]) if self.f["joutai"] else None,
                "keikoku": "警告のあるものだけ" if self.f["keikoku"] else None}
        names = {"kyoten": "出荷拠点", "tori": "受注先", "joutai": "状態", "keikoku": "警告"}
        fields = [{"key": k, "label": n, "value": vals[k], "active": bool(self.f[k]),
                   "on_click": lambda kk=k: self.pick_filter(kk)} for k, n in names.items()]
        return C.filter_bar(fields, on_clear=self.clear_filter, clear_disabled=not any(self.f.values()))

    # ================================================================ 一覧の操作
    async def open(self, no: str):
        self.sel, self.gyou, self.hk, self.new, self.err, self.last = no, None, None, None, None, None
        self.d = await self.guarded(lambda: juchu.juchu_shousai(self.db, no))
        if self.d:
            self.ctx.log("juchu-shousai", {"no": no, "shinchoku": self.d["shinchoku"], "gyou": len(self.d["meisai"]),
                                           "keikoku": [k["code"] for k in self.d["keikoku"]]})
        self.draw()

    async def back(self):
        self.sel, self.d, self.gyou, self.hk, self.new, self.err, self.last = None, None, None, None, None, None, None
        await self.reload()

    def do_saihikiate(self):
        kyoten = self.f["kyoten"]
        where = f"出荷拠点 {kyoten}" if kyoten else f"法人 {self.u.get('houjin_cd')} の全拠点"

        async def run():
            r = await self.guarded(lambda: juchu.saihikiate(self.db, self.u["user_cd"], kyoten_cd=kyoten,
                                                            houjin_cd=self.u.get("houjin_cd")))
            if r is None:
                return
            n = len({(x["juchu_no"], x["gyou_no"]) for x in r["hikiate"]})
            self.ctx.log("juchu-saihikiate", {"hikiate": len(r["hikiate"]), "fusoku": len(r["fusoku"])})
            msg = f"再引当：{n} 行に引き当てました" if n else "再引当：引き当てられる在庫はありませんでした"
            if r["fusoku"]:
                msg += f"。まだ足りない行 {len(r['fusoku'])}（納期の早い順に {r['fusoku'][0]['juchu_no']}-{r['fusoku'][0]['gyou_no']} …）"
            self.ctx.notify(msg, "warn" if r["fusoku"] else "info")
            await self.reload()

        C.confirm_dialog(self.ctx, "再引当", f"{where}の引当待ちを、納期の早い受注から古いロットで引き当てます。", run,
                         ok_text="引き当てる")

    # ================================================================ 詳細の操作
    def g(self, gyou_no) -> dict | None:
        return next((m for m in (self.d or {}).get("meisai", []) if m["gyou_no"] == gyou_no), None)

    async def after(self, d: dict | None = None, *, last: dict | None = None):
        self.d = d or await juchu.juchu_shousai(self.db, self.sel)
        self.err, self.last = None, last
        self.rows = await juchu.juchu_ichiran(self.db, houjin_cd=self.u.get("houjin_cd"), kyoten_cd=self.f["kyoten"],
                                              torihikisaki_cd=self.f["tori"], joutai_kbn=self.f["joutai"],
                                              keikoku_nomi=self.f["keikoku"])
        self.draw()

    async def on_err(self, ge):
        self.err = ge
        self.ctx.log("juchu-error", ge.code)
        self.draw()

    def pick_gyou(self, gyou_no):
        self.gyou = gyou_no
        self.hk = None if not self.hk or self.hk["gyou"] != gyou_no else self.hk
        self.err = None
        self.ctx.log("juchu-gyou", {"gyou": gyou_no})
        self.draw()

    async def do_hikiate_all(self):
        no = self.sel
        r = await self.guarded(lambda: juchu.hikiate(self.db, self.u["user_cd"], no), on_error=self.on_err)
        if r:
            self.ctx.log("juchu-hikiate", {"no": no, "hikiate": len(r["hikiate"]), "fusoku": len(r["fusoku"])})
            await self.after(r["shousai"], last=self._hikiate_last(r))

    @staticmethod
    def _hikiate_last(r: dict) -> dict:
        q = sum((x["suuryou"] for x in r["hikiate"]), Decimal(0))
        text = f"{len(r['hikiate'])} ロット {C.fmt_qty(q)} を引き当てました" if r["hikiate"] else "引き当てられる在庫がありません"
        if r["fusoku"]:
            return {"kind": "warn", "text": text + "。" + "、".join(f"行 {x['gyou_no']} はあと {C.fmt_qty(x['fusoku'])} 足りません"
                                                                for x in r["fusoku"])}
        return {"kind": "ok", "text": text}

    async def open_hk(self, gyou_no: int):
        k = await self.guarded(lambda: juchu.hikiate_kouho(self.db, self.sel, gyou_no), on_error=self.on_err)
        if k is None:
            return
        self.gyou = gyou_no
        self.hk = {"gyou": gyou_no, "k": k, "qty": {c["genpinhyo_no"]: _plain(c["teian"]) if _d(c["teian"]) > 0 else ""
                                                    for c in k["kouho"]}}
        self.err = None
        self.ctx.log("juchu-kouho", {"gyou": gyou_no, "kouho": len(k["kouho"]), "hitsuyou": str(k["hitsuyou"])})
        self.draw()

    def hk_teian(self):
        if self.hk:
            self.hk["qty"] = {c["genpinhyo_no"]: _plain(c["teian"]) if _d(c["teian"]) > 0 else ""
                              for c in self.hk["k"]["kouho"]}
            self.draw()

    def hk_cancel(self):
        self.hk, self.err = None, None
        self.draw()

    def hk_goukei(self) -> Decimal:
        return sum((max(_d(v), Decimal(0)) for v in (self.hk or {}).get("qty", {}).values()), Decimal(0))

    async def hk_do(self):
        hk = self.hk
        lots = [{"genpinhyo_no": n, "suuryou": str(_d(v))} for n, v in hk["qty"].items() if _d(v) != 0]
        r = await self.guarded(lambda: juchu.hikiate(self.db, self.u["user_cd"], self.sel, hk["gyou"], lots=lots),
                               on_error=self.on_err)
        if r:
            self.hk = None
            self.ctx.log("juchu-hikiate", {"no": self.sel, "gyou": hk["gyou"], "hikiate": len(r["hikiate"]),
                                           "fusoku": len(r["fusoku"]), "te": True})
            await self.after(r["shousai"], last=self._hikiate_last(r))

    def do_kaijo(self, gyou_no: int, genpinhyo_no: str | None = None):
        g = self.g(gyou_no)
        what = f"{genpinhyo_no} の引当" if genpinhyo_no else f"引当中 {C.fmt_qty(g['hikiate_suu'])} {g['tani']}"

        async def run():
            r = await self.guarded(lambda: juchu.hikiate_kaijo(self.db, self.u["user_cd"], self.sel, gyou_no,
                                                               genpinhyo_no=genpinhyo_no), on_error=self.on_err)
            if r:
                self.ctx.log("juchu-kaijo", {"gyou": gyou_no, "kaijo": len(r["kaijo"])})
                q = sum((x["suuryou"] for x in r["kaijo"]), Decimal(0))
                await self.after(r["shousai"], last={"kind": "ok", "text": f"行 {gyou_no} の引当 {C.fmt_qty(q)} を外しました"})

        C.confirm_dialog(self.ctx, "引当を外す", f"行 {gyou_no} の{what}を外します（ロットはほかの受注に使えるようになります）。",
                         run, ok_text="外す")

    def henkou_dialog(self, gyou_no: int):
        g = self.g(gyou_no)
        v = {"q": _plain(g["juchu_suuryou"]), "n": str(g["nouki_bi"])[:10], "t": _plain(g["hanbai_tanka"])}
        orig = dict(v)
        err = ft.Container()
        fq = C.text_input(v["q"], hint="受注数", width=160, keyboard=ft.KeyboardType.NUMBER, key="hk_suuryou",
                          on_change=lambda s: v.__setitem__("q", s))
        fn = C.text_input(v["n"], hint="納期 YYYY-MM-DD", width=200, key="hk_nouki", on_change=lambda s: v.__setitem__("n", s))
        ft_ = C.text_input(v["t"], hint="単価（空で未入力）", width=180, keyboard=ft.KeyboardType.NUMBER, key="hk_tanka",
                           on_change=lambda s: v.__setitem__("t", s))

        async def ok():
            kw: dict = {}
            if v["q"].strip() != orig["q"]:
                kw["suuryou"] = v["q"].strip()
            if v["n"].strip() != orig["n"]:
                kw["nouki_bi"] = v["n"].strip()
            if v["t"].strip() != orig["t"]:
                kw["tanka"] = v["t"].strip() or None
            if not kw:
                C.close_dialog(self.ctx)
                return

            async def on_err(ge):
                err.content = C.error_to_panel(ge)
                try:
                    err.update()
                except Exception:  # noqa: BLE001
                    pass
                self.ctx.log("juchu-error", ge.code)

            r = await C.run_guarded(self.ctx, lambda: juchu.meisai_henkou(self.db, self.u["user_cd"], self.sel, gyou_no, **kw),
                                    on_error=on_err)
            if r:
                C.close_dialog(self.ctx)
                self.ctx.log("juchu-henkou", {"gyou": gyou_no, "kaijo": len(r["kaijo"]), "kw": list(kw)})
                text = f"行 {gyou_no} を直しました"
                if r["kaijo"]:
                    text += f"（減らした分の引当 {C.fmt_qty(sum((x['suuryou'] for x in r['kaijo']), Decimal(0)))} を外しました）"
                await self.after(r["shousai"], last={"kind": "warn" if r["kaijo"] else "ok", "text": text})

        content = ft.Column([
            C.txt(f"行 {gyou_no}　{_hin(g)}　{g['hinmoku_mei']}", T.FS_BODY, bold=True),
            C.txt(f"出荷済 {C.fmt_qty(g['shukka_suu'])}　出荷準備中 {C.fmt_qty(g['junbi_suu'])}　引当中 {C.fmt_qty(g['hikiate_suu'])}",
                  T.FS_SUB, color=T.SUB),
            ft.Row([C.label_value("受注数", ft.Row([fq, C.txt(g["tani"], T.FS_SUB, color=T.SUB)], spacing=6, tight=True)),
                    C.label_value("納期", fn),
                    C.label_value(f"単価（{self.d['tsuuka_cd']}/{g['tani']}）", ft_)], spacing=16, wrap=True, run_spacing=10),
            err], spacing=12, tight=True)
        dlg = ft.AlertDialog(
            modal=True, title=C.txt("受注の行を直す", T.FS_H2, bold=True), content=ft.Container(content, width=600),
            actions=[C.outline_button("やめる", lambda: C.close_dialog(self.ctx), width=140, key="dlg_cancel"),
                     C.primary_button("直す", ok, width=180, height=T.BTN_H, key="dlg_ok")],
            actions_alignment=ft.MainAxisAlignment.END, shape=ft.RoundedRectangleBorder(radius=T.RADIUS_CARD),
            bgcolor=T.SURFACE)
        self.ctx.page.show_dialog(dlg)
        return dlg

    def do_uchikiri(self, gyou_no: int | None):
        target = f"行 {gyou_no}" if gyou_no else "未完了のすべての行"

        async def run():
            r = await self.guarded(lambda: juchu.uchikiri(self.db, self.u["user_cd"], self.sel, gyou_no), on_error=self.on_err)
            if r:
                self.ctx.log("juchu-uchikiri", {"gyou": gyou_no, "kaijo": len(r["kaijo"])})
                await self.after(r["shousai"], last={"kind": "ok", "text": f"{target}の残りを打ち切りました"})

        C.confirm_dialog(self.ctx, "打ち切り", f"{target}の残りを打ち切って完了にします。引当中のロットは外します。", run,
                         ok_text="打ち切る")

    def do_torikeshi(self, gyou_no: int | None):
        target = f"行 {gyou_no}" if gyou_no else f"受注 {self.sel}"

        async def run():
            r = await self.guarded(lambda: juchu.meisai_torikeshi(self.db, self.u["user_cd"], self.sel, gyou_no),
                                   on_error=self.on_err)
            if r:
                self.ctx.log("juchu-torikeshi", {"gyou": gyou_no, "kaijo": len(r["kaijo"])})
                await self.after(r["shousai"], last={"kind": "ok", "text": f"{target}を取り消しました"})

        C.confirm_dialog(self.ctx, "取消", f"{target}を取り消します。引当中のロットは外します。", run, ok_text="取り消す",
                         danger=True)

    def junbi_dialog(self):
        lines = [m for m in self.d["meisai"] if m["hikiate_suu"] > 0]
        chosen = {m["gyou_no"]: True for m in lines}
        err = ft.Container()

        def toggle(gn, e):
            chosen[gn] = bool(e.control.value)

        boxes = [ft.Row([ft.Checkbox(value=True, on_change=lambda e, gn=m["gyou_no"]: toggle(gn, e), key=f"junbi_{m['gyou_no']}",
                                     active_color=T.PRIMARY),
                         C.txt(f"行 {m['gyou_no']}　{_hin(m)}　引当中 {C.fmt_qty(m['hikiate_suu'])} {m['tani']}"
                               f"（{len(m['hikiate'])} ロット）　納期 {str(m['nouki_bi'])[:10]}", T.FS_BODY, expand=True)],
                        spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER)
                 for m in lines]

        async def ok():
            gyou_nos = [g for g, v in chosen.items() if v]
            if not gyou_nos:
                err.content = C.message_panel("出荷準備する行を選んでください。", "ERROR")
                try:
                    err.update()
                except Exception:  # noqa: BLE001
                    pass
                return

            async def on_err(ge):
                err.content = C.error_to_panel(ge)
                try:
                    err.update()
                except Exception:  # noqa: BLE001
                    pass
                self.ctx.log("juchu-error", ge.code)

            r = await C.run_guarded(self.ctx, lambda: juchu.shukka_junbi(self.db, self.u["user_cd"], self.sel, gyou_nos),
                                    on_error=on_err)
            if r:
                C.close_dialog(self.ctx)
                self.ctx.log("juchu-junbi", {"no": self.sel, "shukka_no": r["shukka_no"], "lots": r["lot_suu"]})
                await self.after(last={"kind": "ok", "shukka_no": r["shukka_no"],
                                       "text": f"出荷 {r['shukka_no']} を準備しました（{r['lot_suu']} ロット）"})

        content = ft.Column([C.txt("出荷準備する行", T.FS_SUB, color=T.SUB, bold=True), *boxes, err], spacing=8, tight=True)
        dlg = ft.AlertDialog(
            modal=True, title=C.txt("出荷準備", T.FS_H2, bold=True), content=ft.Container(content, width=620),
            actions=[C.outline_button("やめる", lambda: C.close_dialog(self.ctx), width=140, key="dlg_cancel"),
                     C.primary_button("出荷準備する", ok, width=200, height=T.BTN_H, key="dlg_ok")],
            actions_alignment=ft.MainAxisAlignment.END, shape=ft.RoundedRectangleBorder(radius=T.RADIUS_CARD),
            bgcolor=T.SURFACE)
        self.ctx.page.show_dialog(dlg)
        return dlg

    def to_souko(self, shukka_no: str):
        self.ctx.navigate("/souko", tab=0, no=shukka_no)

    # ================================================================ 登録・行の追加
    async def start_new(self, tsuika: bool = False):
        self.err, self.last, self.hk = None, None, None
        if tsuika:
            d = self.d
            self.kouho = await juchu.juchusaki_kouho(self.db, d["kyoten_cd"])
            saki = next((k for k in self.kouho if k["torihikisaki_cd"] == d["torihikisaki_cd"]), None)
            self.new = {"tsuika": d["juchu_no"], "kyoten": d["kyoten_cd"], "saki": saki, "bi": str(d["juchu_bi"])[:10],
                        "po": "", "bikou": "", "hikiate": False, "gyou": []}
        else:
            k = self.f["kyoten"] or (self.u.get("kyoten_cd") if any(x["kyoten_cd"] == self.u.get("kyoten_cd")
                                                                     for x in self.kyotens) else
                                     (self.kyotens[0]["kyoten_cd"] if self.kyotens else None))
            self.kouho = await juchu.juchusaki_kouho(self.db, k) if k else []
            self.new = {"tsuika": None, "kyoten": k, "saki": None, "bi": "", "po": "", "bikou": "", "hikiate": False,
                        "gyou": []}
        self.ctx.log("juchu-new", {"tsuika": self.new["tsuika"], "kyoten": self.new["kyoten"]})
        await self.add_gyou_row(draw=False)
        self.draw()

    async def start_tsuika(self):
        await self.start_new(tsuika=True)

    def cancel_new(self):
        self.new, self.err = None, None
        self.draw()

    def choose_kyoten(self):
        items = [{"value": k["kyoten_cd"], "label": f"{k['kyoten_cd']} {k['kyoten_mei']}"} for k in self.kyotens]

        async def chosen(v):
            self.new.update({"kyoten": v, "saki": None})
            self.kouho = await juchu.juchusaki_kouho(self.db, v)
            self.draw()

        C.choice_dialog(self.ctx, "出荷拠点", items, chosen)

    def choose_saki(self):
        items = [{"value": k["torihikisaki_cd"], "label": f"{k['torihikisaki_cd']}　{k['torihikisaki_mei']}",
                  "sub": label("JUCHUSAKI_KBN", k["juchusaki_kbn"]) + (f"（法人{k['aite_houjin_cd']}）" if k["aite_houjin_cd"] else "")}
                 for k in self.kouho]

        async def chosen(v):
            self.new["saki"] = next(k for k in self.kouho if k["torihikisaki_cd"] == v)
            for g in self.new["gyou"]:
                await self.tanka_shokichi(g)
            self.draw()

        C.choice_dialog(self.ctx, "受注先", items, chosen, empty_text="顧客・グループ会社の取引先がありません")

    async def add_gyou_row(self, draw: bool = True):
        self.new["gyou"].append({"hin": None, "qty": "", "nouki": "", "tanka": ""})
        if draw:
            self.draw()

    def rm_gyou(self, i: int):
        self.new["gyou"].pop(i)
        self.draw()

    async def choose_hin(self, i: int):
        hin = await master.hinmoku_list(self.db, houjin_cd=self.u.get("houjin_cd"))
        jun = {"FG": 0, "MID": 1, "RAW": 2}
        hin = sorted([h for h in hin if not h["sub2"] and not h["sub3"]], key=lambda h: (jun.get(h["hinmoku_kbn"], 9), h["itm_cd"]))
        items = [{"value": h["hinmoku_id"], "label": f"{_hin(h)}　{h['hinmoku_mei']}",
                  "sub": f"{label('HINMOKU_KBN', h['hinmoku_kbn'])}　{h['kijun_tani']}"} for h in hin]

        async def chosen(v):
            g = self.new["gyou"][i]
            g["hin"] = next(h for h in hin if h["hinmoku_id"] == v)
            await self.tanka_shokichi(g)
            self.draw()

        C.choice_dialog(self.ctx, "品目", items, chosen, height=420)

    async def tanka_shokichi(self, g: dict):
        """単価の初期値＝販売単価マスタの受注日に有効な値（無ければ空）。"""
        n = self.new
        if not g.get("hin") or not n.get("saki"):
            return
        k = next((x for x in self.kyotens if x["kyoten_cd"] == n["kyoten"]), {})
        m = await juchu.hanbai_tanka(self.db, torihikisaki_id=n["saki"]["torihikisaki_id"], hinmoku_id=g["hin"]["hinmoku_id"],
                                     tani=g["hin"]["kijun_tani"], hizuke=n["bi"].strip() or None, tz=k.get("timezone"))
        g["tanka"] = _plain(m["tanka"]) if m else ""
        g["tanka_master"] = bool(m)

    def new_ok(self) -> bool:
        n = self.new or {}
        gs = n.get("gyou") or []
        return bool(n.get("saki")) and bool(gs) and all(
            g["hin"] and _d(g["qty"]) > 0 and len(g["nouki"].strip()) >= 8 for g in gs)

    def touroku_btn(self) -> ft.Control:
        text = "行を足す" if (self.new or {}).get("tsuika") else "登録する"
        return C.primary_button(text, self.do_touroku, width=220, disabled=not self.new_ok(), key="btn_touroku")

    def refresh_touroku_btn(self):
        slot = getattr(self, "touroku_slot", None)
        if slot is not None:
            slot.content = self.touroku_btn()
            try:
                slot.update()
            except Exception:  # noqa: BLE001
                pass

    async def do_touroku(self):
        n = self.new
        meisai = [{"hinmoku_id": g["hin"]["hinmoku_id"], "suuryou": g["qty"].strip().replace(",", ""),
                   "nouki_bi": g["nouki"].strip(), "tanka": g["tanka"].strip().replace(",", "") or None,
                   "tanka_nashi": not g["tanka"].strip()} for g in n["gyou"]]
        if n["tsuika"]:
            r = await self.guarded(lambda: juchu.meisai_tsuika(self.db, self.u["user_cd"], n["tsuika"], meisai),
                                   on_error=self.on_err)
            if r:
                self.ctx.log("juchu-tsuika", {"no": n["tsuika"], "gyou": len(meisai)})
                self.new = None
                await self.after(r, last={"kind": "ok", "text": f"{len(meisai)} 行を足しました"})
            return
        s = n["saki"]
        kw = {"torihikisaki_cd": s["torihikisaki_cd"]} if s["juchusaki_kbn"] == "CUSTOMER" else \
            {"aite_houjin_cd": s["aite_houjin_cd"], "torihikisaki_cd": s["torihikisaki_cd"]}
        r = await self.guarded(lambda: juchu.juchu_touroku(
            self.db, self.u["user_cd"], kyoten_cd=n["kyoten"], juchusaki_kbn=s["juchusaki_kbn"], meisai=meisai,
            juchu_bi=n["bi"].strip() or None, kokyaku_chuumon_no=n["po"].strip() or None, bikou=n["bikou"].strip() or None,
            hikiate=n["hikiate"], **kw), on_error=self.on_err)
        if r:
            self.ctx.log("juchu-touroku", {"no": r["juchu_no"], "gyou": len(r["meisai"]), "hikiate": n["hikiate"]})
            self.ctx.notify(f"受注 {r['juchu_no']} を登録しました")
            self.new, self.sel, self.gyou = None, r["juchu_no"], None
            last = {"kind": "ok", "text": f"受注 {r['juchu_no']} を登録しました"}
            if r.get("hikiate_kekka"):
                last = self._hikiate_last(r["hikiate_kekka"])
            await self.after(r, last=last)

    # ================================================================ 取込
    async def template(self):
        name, data = torikomi.juchu_template()
        self.ctx.log("juchu-template", {"bytes": len(data)})
        if not self.browser or self.picker is None:
            self.ctx.notify(f"テンプレート {name}（{len(data)} バイト）")
            return
        await self.picker.save_file(file_name=name, src_bytes=data)

    async def on_pick(self, e):
        if not e.files:
            return
        f = e.files[0]
        if not f.bytes:
            self.ctx.notify("ファイルを読めませんでした", "error")
            return
        await self.torikomi_bytes(f.name, f.bytes)

    async def torikomi_bytes(self, name: str, data: bytes, *, confirm: bool = True):
        async def read():
            return torikomi.read_table(name, data)

        res = await self.guarded(read)
        if not res:
            return
        _header, rows = res

        async def go():
            async def on_err(ge):
                self.tk.update({"err": ge, "res": None})
                self.ctx.log("juchu-torikomi-error", {"code": ge.code, "errors": len((ge.detail or {}).get("errors") or [])})
                self.draw()

            r = await self.guarded(lambda: torikomi.juchu_torikomi(self.db, self.u["user_cd"], name, data,
                                                                    hikiate=self.tk["hikiate"]), on_error=on_err)
            if r:
                self.tk.update({"err": None, "res": r})
                self.ctx.log("juchu-torikomi", {"kensuu": r["kensuu"], "mushi": r["mushi"]})
                self.ctx.notify(f"{r['kensuu']} 件の受注を取り込みました"
                                + (f"。無視した見出し：{'、'.join(r['mushi'])}" if r["mushi"] else ""))
                await self.guarded(self.load)
                self.draw()

        if not confirm:
            await go()
            return
        C.confirm_dialog(self.ctx, "受注の取込", f"「{name}」の {len(rows)} 行を受注として取り込みます"
                         + ("（登録と同時に引当）" if self.tk["hikiate"] else "") + "。", go, ok_text="取り込む")

    def set_tk_hikiate(self, e):
        self.tk["hikiate"] = bool(e.control.value)

    # ================================================================ 描画
    def draw(self):
        if C.is_fiori():
            self.root.content = self.draw_fiori()
        else:
            parts: list[ft.Control] = []
            if self.touroku:
                parts.append(C.tabs([(TABS[0], len(self.rows) or None), (TABS[1], None)], self.tab, self.set_tab))
            body = self.torikomi_view() if self.tab == 1 else (
                self.form_view() if self.new else (self.detail_view() if self.d else self.list_view()))
            parts.append(ft.Container(body, expand=True, padding=ft.Padding.only(top=10)))
            self.root.content = ft.Column(parts, spacing=0, expand=True)
        try:
            self.root.update()
        except Exception:  # noqa: BLE001
            pass

    def status(self) -> list[ft.Control]:
        if self.err:
            return [C.error_to_panel(self.err)]
        if self.last:
            ctrls: list[ft.Control] = []
            if self.last["kind"] == "warn":
                ctrls.append(C.message_panel(self.last["text"], "WARN"))
            else:
                ctrls.append(C.status_line(self.last["text"], self.last["kind"]))
            if self.last.get("shukka_no"):
                if self.can("/souko"):
                    ctrls.append(ft.Row([C.primary_button("倉庫でピッキング", lambda: self.to_souko(self.last["shukka_no"]),
                                                          icon=ft.Icons.WAREHOUSE_OUTLINED, width=260, height=T.BTN_H,
                                                          key="btn_to_souko")]))
                ctrls.append(C.next_step("倉庫の出荷準備でロットをピッキングし、出荷を確定します"))
            return ctrls
        return []

    # ---------------------------------------------------------------- 一覧
    def list_actions(self, fiori: bool = False) -> list[ft.Control]:
        if not self.touroku:
            return []
        if fiori:   # 表のツールバーの操作（文字のボタン。題と件数を切らない）
            return [C.button("再引当", self.do_saihikiate, kind="text", icon=ft.Icons.REPLAY, height=T.BTN_H - 8, width=110,
                             key="btn_saihikiate"),
                    C.button("新規", self.start_new, kind="text", icon=ft.Icons.ADD, height=T.BTN_H - 8, width=96,
                             key="btn_new")]
        return [C.outline_button("再引当", self.do_saihikiate, icon=ft.Icons.REPLAY, height=T.BTN_H, width=140,
                                 key="btn_saihikiate"),
                C.primary_button("新しい受注", self.start_new, icon=ft.Icons.ADD, height=T.BTN_H, width=190, key="btn_new")]

    def list_table(self, compact: bool) -> ft.Control:
        if compact:
            cols = [("受注番号・受注先", 1), ("納期", 100)]   # 狭い列：進み具合と警告は1つ目のセルの3行目
        else:
            cols = [("受注番号・受注先", 200), ("品目", 3), ("納期", 100), ("進み具合", 112), ("金額", 130, "right"), ("", 8),
                    ("警告", 3)]
        t = C.SelTable(cols, self.open, key="jl")
        rows = []
        for r in self.rows:
            first: list[ft.Control] = [C.txt(r["juchu_no"], T.FS_BODY, bold=True, no_wrap=True),
                                       C.txt(f"{r['saki_mei']}" + (f"　{r['kokyaku_chuumon_no']}" if r["kokyaku_chuumon_no"] else ""),
                                             T.FS_SMALL, color=T.SUB, max_lines=1)]
            if compact:
                first.append(ft.Row([_shinchoku(r["shinchoku"])] + _keikoku_badges(r["keikoku"]), spacing=4, wrap=True,
                                    run_spacing=4))
            okure = _okure(r["keikoku"])
            nouki = C.txt(str(r["nouki_bi"] or "—")[:10], T.FS_SUB, bold=okure, color=T.RED if okure else T.TEXT)
            row = [ft.Column(first, spacing=2, tight=True)]
            if compact:
                row += [nouki]
            else:
                row += [ft.Column([C.txt(r["hinmoku"] or "", T.FS_SUB, max_lines=1),
                                   C.txt(f"{r['gyou_suu']} 行", T.FS_SMALL, color=T.SUB)], spacing=0, tight=True),
                        nouki, _shinchoku(r["shinchoku"]),
                        _kingaku_cell(r),
                        "", ft.Row(_keikoku_badges(r["keikoku"]), spacing=4, wrap=True, run_spacing=4)]
            rows.append(row)
        t.set_rows(rows, [r["juchu_no"] for r in self.rows], self.sel,
                   empty_text="条件に合う受注はありません" if any(self.f.values()) else "受注はありません")
        return t.control

    def list_view(self) -> ft.Control:
        n_kei = sum(1 for r in self.rows if r["keikoku"])
        head = ft.Row([C.txt(f"受注（{len(self.rows)}件）", T.FS_SUB, color=T.SUB, bold=True),
                       C.badge(f"警告 {n_kei}", "warn") if n_kei else ft.Container(), ft.Container(expand=True),
                       *self.list_actions()], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Column([self.filter_bar(), head, *self.status(), ft.Container(self.list_table(False), expand=True),
                          C.next_step("受注を押すと明細と引当が出ます" if self.rows else "「新しい受注」を押して受注を登録します")],
                         spacing=10, expand=True)

    # ---------------------------------------------------------------- 詳細
    def header_actions(self) -> list[ft.Control]:
        d = self.d
        if not self.touroku or d["joutai_kbn"] == "CANCELLED":
            return []
        acts: list[ft.Control] = []
        op = [m for m in d["meisai"] if m["joutai_kbn"] == "OPEN"]
        if d["joutai_kbn"] == "OPEN":
            acts.append(C.outline_button("引当", self.do_hikiate_all, icon=ft.Icons.LINK, key="btn_hikiate", width=140,
                                         disabled=not any(m["mi_hikiate_suu"] > 0 for m in op)))
        acts.append(C.outline_button("行を足す", self.start_tsuika, icon=ft.Icons.ADD, key="btn_tsuika", width=160))
        if d["joutai_kbn"] == "OPEN":
            acts.append(C.button("受注を取消", lambda: self.do_torikeshi(None), kind="danger", key="btn_torikeshi_all", width=170,
                                 disabled=any(m["shukka_suu"] > 0 or m["junbi_suu"] > 0 for m in d["meisai"])))
            acts.append(C.primary_button("出荷準備", self.junbi_dialog, icon=ft.Icons.OUTBOX_OUTLINED, height=T.BTN_H,
                                         width=180, key="btn_junbi", disabled=not any(m["hikiate_suu"] > 0 for m in op)))
        return acts

    def kingaku(self, v) -> str:
        s = f"{C.fmt_qty(v)} {self.d['tsuuka_cd']}" if v is not None else "—"
        n = self.d.get("tanka_nashi_suu") or 0   # 単価の無い行を除いた合計であることを示す（DESIGN_NOTES 199）
        return f"{s}（単価なし {n} 行を除く）" if n else s

    def attrs(self) -> list[tuple[str, str]]:
        d = self.d
        return [("受注先", f"{label('JUCHUSAKI_KBN', d['juchusaki_kbn'])}　{d['saki_mei']}"
                 + (f"（法人{d['aite_houjin_cd']}）" if d["aite_houjin_cd"] else "")),
                ("出荷拠点", f"{d['kyoten_cd']} {d['kyoten_mei']}"), ("受注日", str(d["juchu_bi"])[:10]),
                ("顧客注文番号", d["kokyaku_chuumon_no"] or "—"), ("受注金額", self.kingaku(d["kingaku"])),
                ("出荷金額", self.kingaku(d["shukka_kingaku"]))] + ([("備考", d["bikou"])] if d["bikou"] else [])

    def keikoku_panel(self) -> list[ft.Control]:
        kei = self.d["keikoku"]
        if not kei:
            return []
        return [C.message_panel("\n".join(f"行 {k['detail'].get('gyou_no')}：{k['message']}" for k in kei), "WARN",
                                title=f"警告 {len(kei)} 件")]

    def meisai_table(self) -> ft.Control:
        """明細の表。SAP Fiori風（詳細の列が狭い）は 受注・残 と 引当・準備中・出荷済 をそれぞれ1つのセルに重ねる。"""
        d = self.d
        compact = C.is_fiori()
        if compact:
            cols = [("行・品目", 4), ("納期", 96), ("受注・残", 96, "right"), ("引当・準備・出荷", 120, "right"),
                    ("金額", 3, "right")]
        else:
            cols = [("行・品目", 5), ("納期", 100), ("受注", 84, "right"), ("引当", 72, "right"), ("準備中", 72, "right"),
                    ("出荷済", 72, "right"), ("残", 72, "right"), ("金額", 3, "right")]
        t = C.SelTable(cols, self.pick_gyou, scroll=False, key="jm")

        def q(v, strong=False):
            return C.txt(C.fmt_qty(v), T.FS_SUB, bold=strong and v > 0, color=T.TEXT if v else T.FAINT)

        rows = []
        for m in d["meisai"]:
            okure = _okure(m["keikoku"])
            rows.append([
                ft.Column([C.txt(f"{m['gyou_no']}　{_hin(m)}", T.FS_BODY, bold=True, max_lines=1),
                           ft.Row([C.txt(m["hinmoku_mei"], T.FS_SMALL, color=T.SUB, max_lines=1), _shinchoku(m["shinchoku"]),
                                   *_keikoku_badges(m["keikoku"])], spacing=6, wrap=True, run_spacing=4)],
                          spacing=2, tight=True),
                C.txt(str(m["nouki_bi"])[:10], T.FS_SUB, bold=okure, color=T.RED if okure else T.TEXT),
                *(self._qty_compact(m) if compact else [
                    C.txt(f"{C.fmt_qty(m['juchu_suuryou'])} {m['tani']}", T.FS_SUB, bold=True),
                    q(m["hikiate_suu"]), q(m["junbi_suu"]), q(m["shukka_suu"]),
                    C.txt(C.fmt_qty(m["zan_suu"]), T.FS_SUB, bold=m["zan_suu"] > 0,
                          color=T.ORANGE if m["mi_hikiate_suu"] > 0 and m["joutai_kbn"] == "OPEN" else T.TEXT)]),
                ft.Column([C.txt(C.fmt_qty(m["kingaku"]) if m["kingaku"] is not None else "—", T.FS_SUB, bold=True),
                           C.txt(f"@{C.fmt_qty(m['hanbai_tanka'])}" if m["hanbai_tanka"] is not None else "単価なし",
                                 T.FS_SMALL, color=T.SUB if m["hanbai_tanka"] is not None else T.ORANGE)],
                          spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.END)])
        t.set_rows(rows, [m["gyou_no"] for m in d["meisai"]], self.gyou)
        return t.control

    @staticmethod
    def _qty_compact(m: dict) -> list[ft.Control]:
        zan_c = T.ORANGE if m["mi_hikiate_suu"] > 0 and m["joutai_kbn"] == "OPEN" else T.SUB
        right = ft.CrossAxisAlignment.END
        a = ft.Column([C.txt(f"{C.fmt_qty(m['juchu_suuryou'])} {m['tani']}", T.FS_SUB, bold=True),
                       C.txt(f"残 {C.fmt_qty(m['zan_suu'])}", T.FS_SMALL, color=zan_c, bold=zan_c == T.ORANGE)],
                      spacing=0, tight=True, horizontal_alignment=right)
        parts = [f"{n} {C.fmt_qty(m[k])}" for k, n in (("hikiate_suu", "引当"), ("junbi_suu", "準備"), ("shukka_suu", "出荷"))
                 if m[k] > 0]
        b = ft.Column([C.txt(p, T.FS_SMALL) for p in parts] or [C.txt("—", T.FS_SMALL, color=T.FAINT)], spacing=0,
                      tight=True, horizontal_alignment=right)
        return [a, b]

    def gyou_actions(self, g: dict) -> list[ft.Control]:
        if not self.touroku or g["joutai_kbn"] not in ("OPEN", "DONE"):
            return []
        n = g["gyou_no"]
        acts: list[ft.Control] = []
        if g["joutai_kbn"] == "OPEN":
            acts += [C.outline_button("引当を選ぶ", lambda: self.open_hk(n), key="btn_hk", width=170, disabled=g["mi_hikiate_suu"] <= 0),
                     C.outline_button("引当を外す", lambda: self.do_kaijo(n), key="btn_kaijo", width=170, disabled=g["hikiate_suu"] <= 0)]
        acts.append(C.outline_button("変更", lambda: self.henkou_dialog(n), key="btn_henkou", width=120))
        if g["joutai_kbn"] == "OPEN":
            acts += [C.outline_button("打ち切り", lambda: self.do_uchikiri(n), key="btn_uchikiri", width=140, disabled=g["junbi_suu"] > 0),
                     C.button("行を取消", lambda: self.do_torikeshi(n), kind="danger", key="btn_torikeshi", width=150,
                              disabled=g["shukka_suu"] > 0 or g["junbi_suu"] > 0)]
        return acts

    def gyou_body(self, g: dict) -> list[ft.Control]:
        if self.hk and self.hk["gyou"] == g["gyou_no"]:
            return self.hk_view(g)
        ctrls: list[ft.Control] = []
        t = C.Table([("現品票", 4), ("引当数", 96, "right"), ("", 8), ("状態", 3), ("出荷・置き場所", 4), ("", 52)],
                    scroll=False)
        t.set_rows([[C.txt(h["genpinhyo_no"], T.FS_SUB, bold=True, no_wrap=True),
                     C.txt(f"{C.fmt_qty(h['suuryou'])} {g['tani']}", T.FS_SUB), "",
                     C.badge(label("T_JUCHU_HIKIATE.JOUTAI_KBN", h["joutai_kbn"]),
                             {"SHUKKA": "ok", "JUNBI": "primary"}.get(h["joutai_kbn"], "neutral")),
                     ft.Column([C.txt(h["shukka_no"] or "—", T.FS_SUB, max_lines=1),
                                C.txt(h["hokan_basho_mei"] or "", T.FS_SMALL, color=T.SUB, max_lines=1)], spacing=0, tight=True),
                     C.icon_button(ft.Icons.LINK_OFF, (lambda no=h["genpinhyo_no"]: self.do_kaijo(g["gyou_no"], no)),
                                   tooltip="このロットの引当を外す", key=f"kaijo_{i}")
                     if self.touroku and h["joutai_kbn"] == "HIKIATE" else ""]
                    for i, h in enumerate(g["hikiate"])], empty_text="引き当てたロットはありません")
        ctrls += [C.txt("引き当てたロット", T.FS_SUB, color=T.SUB, bold=True), t.control]
        if g["kaijo"]:
            t2 = C.Table([("現品票・外した日時", 4), ("数量", 96, "right"), ("", 8), ("区分", 96), ("理由", 4)], scroll=False)
            t2.set_rows([[ft.Column([C.txt(k["genpinhyo_no"], T.FS_SUB, no_wrap=True),
                                     C.txt(C.fmt_dt(k["kaijo_nichiji"]), T.FS_SMALL, color=T.SUB)], spacing=0, tight=True),
                          C.txt(f"{C.fmt_qty(k['suuryou'])} {g['tani']}", T.FS_SUB), "",
                          C.txt(label("T_JUCHU_HIKIATE.JOUTAI_KBN", k["joutai_kbn"]), T.FS_SUB, bold=k["joutai_kbn"] == "JIDOU_KAIJO",
                                color=T.ORANGE if k["joutai_kbn"] == "JIDOU_KAIJO" else T.TEXT),
                          C.txt(k["kaijo_riyuu"] or "", T.FS_SUB, max_lines=2)] for k in g["kaijo"]])
            ctrls += [C.txt("引当を外した履歴", T.FS_SUB, color=T.SUB, bold=True), t2.control]
        if g["kanryou_riyuu"]:
            ctrls.append(C.txt(f"完了理由：{g['kanryou_riyuu']}", T.FS_SUB, color=T.SUB))
        ctrls += self.seizou_parts(g)
        return ctrls

    def seizou_parts(self, g: dict) -> list[ft.Control]:
        """行から作った製造指示と「製造指示を作る」（引当待ちが残る未完了の行。DESIGN_NOTES 166）。"""
        shiji = g.get("seizou_shiji") or []
        can_open = self.can("/seizou-shiji")
        can_make = can_open and g["joutai_kbn"] == "OPEN" and g["mi_hikiate_suu"] > 0 and (
            not self.ctx.kengen_mode or kengen_ari(self.u.get("kengen"), kengen.SEIZOU_SHIJI_TOUROKU))
        if not shiji and not can_make:
            return []
        acts = [C.outline_button("製造指示を作る", lambda: self.ctx.navigate("/seizou-shiji", juchu=self.sel, gyou=g["gyou_no"]),
                                 icon=ft.Icons.ASSIGNMENT_OUTLINED, key="btn_seizou", width=200)] if can_make else []
        ctrls: list[ft.Control] = [ft.Row([C.txt("製造指示", T.FS_SUB, color=T.SUB, bold=True, expand=True), *acts],
                                          vertical_alignment=ft.CrossAxisAlignment.CENTER)]
        if shiji:
            t = C.Table([("製造指示", 4), ("進み具合", 104), ("発行・引継ぎ / 指示", 4, "right"), ("", 8), ("納期", 100)],
                        on_row_click=(lambda no: self.ctx.navigate("/seizou-shiji", no=no)) if can_open else None,
                        scroll=False)
            t.set_rows([[C.txt(s["seizou_shiji_no"], T.FS_SUB, bold=True, no_wrap=True),
                         C.badge(label("SEIZOU_SHINCHOKU", s["shinchoku"]),
                                 {"KANRYOU": "ok", "MI_HAKKOU": "neutral", "UCHIKIRI": "neutral", "TORIKESHI": "neutral",
                                  "RYOUHIN_NASHI": "warn"}.get(s["shinchoku"], "primary")),
                         C.txt(f"{C.fmt_qty(s['chakushu_suu'])} / {C.fmt_qty(s['shiji_suuryou'])} {s['tani']}", T.FS_SUB), "",
                         C.txt(s["nouki_bi"], T.FS_SUB)] for s in shiji], [s["seizou_shiji_no"] for s in shiji])
            ctrls.append(t.control)
        return ctrls

    def hk_view(self, g: dict) -> list[ft.Control]:
        hk = self.hk
        k = hk["k"]
        goukei = C.txt("", T.FS_BODY, bold=True, key="hk_goukei")
        btn_slot = ft.Container()

        def refresh():
            s = self.hk_goukei()
            over = s > _d(k["hitsuyou"])
            goukei.value = f"合計 {C.fmt_qty(s)} / 引当待ち {C.fmt_qty(k['hitsuyou'])} {k['tani']}"
            goukei.color = T.RED if over else T.TEXT
            btn_slot.content = C.primary_button("引き当てる", self.hk_do, width=200, height=T.BTN_H, key="btn_hk_ok",
                                                disabled=s <= 0 or over)
            for c in (goukei, btn_slot):
                try:
                    c.update()
                except Exception:  # noqa: BLE001
                    pass

        def setq(v, no):
            hk["qty"][no] = v
            refresh()

        t = C.Table([("現品票・登録", 4), ("ロット", 96, "right"), ("空き", 96, "right"), ("", 8), ("置き場所", 3),
                     ("引当数", 150)], scroll=False)
        t.set_rows([[ft.Column([C.txt(c["genpinhyo_no"], T.FS_SUB, bold=True, no_wrap=True),
                                C.txt(C.fmt_dt(c["touroku_nichiji"], fmt="%Y-%m-%d"), T.FS_SMALL, color=T.SUB)],
                               spacing=0, tight=True),
                     C.txt(C.fmt_qty(c["suuryou"]), T.FS_SUB), C.txt(C.fmt_qty(c["aki"]), T.FS_SUB, bold=True), "",
                     C.txt(c["hokan_basho_mei"] or "—", T.FS_SUB, max_lines=1),
                     C.text_input(hk["qty"].get(c["genpinhyo_no"], ""), hint="0", width=140, keyboard=ft.KeyboardType.NUMBER,
                                  key=f"hk_qty_{i}", on_change=lambda v, no=c["genpinhyo_no"]: setq(v, no))]
                    for i, c in enumerate(k["kouho"])], empty_text="引き当てられるロットがありません（出荷拠点の良品在庫）")
        refresh()
        return [ft.Row([C.txt(f"候補（古い順）　空きの合計 {C.fmt_qty(k['aki_goukei'])} {k['tani']}", T.FS_SUB, color=T.SUB,
                              bold=True, expand=True),
                        C.button("提案に戻す", self.hk_teian, kind="text", icon=ft.Icons.RESTART_ALT, key="btn_hk_teian")],
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
                t.control,
                C.next_step("引き当てる数量を直して「引き当てる」を押します（空はそのロットを使わない）"),
                ft.Row([goukei, ft.Container(expand=True),
                        C.button("やめる", self.hk_cancel, kind="text", width=120, key="btn_hk_cancel"), btn_slot],
                       spacing=T.GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER)]

    def shukka_table(self) -> ft.Control:
        t = C.Table([("出荷番号", 3), ("状態", 2), ("出荷日時", 3), ("", 3)], scroll=False)
        souko_ok = self.can("/souko")
        t.set_rows([[C.txt(s["shukka_no"], T.FS_SUB, bold=True, no_wrap=True),
                     C.badge(label("T_SHUKKA.JOUTAI_KBN", s["joutai_kbn"]),
                             {"SHIPPED": "ok", "PREP": "primary"}.get(s["joutai_kbn"], "neutral")),
                     C.fmt_dt(s["shukka_nichiji"]) if s["shukka_nichiji"] else "—",
                     C.button("倉庫で開く", (lambda no=s["shukka_no"]: self.to_souko(no)), kind="text", height=44,
                              size=T.FS_SUB, icon=ft.Icons.WAREHOUSE_OUTLINED, key=f"btn_souko_{i}")
                     if s["joutai_kbn"] == "PREP" and souko_ok else ""]
                    for i, s in enumerate(self.d["shukka"])], empty_text="出荷はまだありません")
        return t.control

    def detail_view(self) -> ft.Control:
        d = self.d
        head = ft.Row([C.button("受注一覧", self.back, kind="text", icon=ft.Icons.ARROW_BACK, width=150, key="btn_back"),
                       C.txt(d["juchu_no"], T.FS_H2, bold=True, key="juchu_no"), _shinchoku(d["shinchoku"]),
                       *([C.badge(label("T_JUCHU.JOUTAI_KBN", d["joutai_kbn"]), "neutral")] if d["joutai_kbn"] != "OPEN" else []),
                       *_keikoku_badges(d["keikoku"])],
                      spacing=12, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        ctrls: list[ft.Control] = [head,
                                   ft.Row([C.label_value(l, v, bold=True) for l, v in self.attrs()], spacing=32, wrap=True,
                                          run_spacing=10)]
        acts = self.header_actions()
        if acts:
            ctrls.append(ft.Row(acts, spacing=T.GAP, wrap=True, run_spacing=T.GAP))
        ctrls += self.keikoku_panel() + self.status()
        ctrls += [C.section_title("明細", size=T.FS_H2 - 2), self.meisai_table()]
        g = self.g(self.gyou)
        if g:
            ctrls.append(C.section_title(f"行 {g['gyou_no']}　{_hin(g)}　{g['hinmoku_mei']}", size=T.FS_H2 - 2))
            ga = self.gyou_actions(g)
            if ga and not self.hk:
                ctrls.append(ft.Row(ga, spacing=T.GAP, wrap=True, run_spacing=T.GAP))
            ctrls += self.gyou_body(g)
        else:
            ctrls.append(C.next_step("明細の行を押すと、引き当てたロットと行の操作が出ます"))
        ctrls += [C.section_title("出荷", size=T.FS_H2 - 2), self.shukka_table(), ft.Container(height=8)]
        return ft.Column(ctrls, spacing=12, scroll=ft.ScrollMode.AUTO, expand=True)

    # ---------------------------------------------------------------- 登録
    def form_parts(self) -> dict:
        n = self.new
        tsuika = bool(n["tsuika"])
        kmei = next((f"{k['kyoten_cd']} {k['kyoten_mei']}" for k in self.kyotens if k["kyoten_cd"] == n["kyoten"]), n["kyoten"])
        saki = n["saki"]
        head: list[ft.Control] = []
        if not tsuika:
            def setv(key):
                def f(v):
                    n[key] = v
                    self.refresh_touroku_btn()
                return f

            head = [ft.Row([C.button(kmei or "出荷拠点を選ぶ", self.choose_kyoten, selected=bool(n["kyoten"]), sub="出荷拠点",
                                     width=260, key="btn_kyoten"),
                            C.button(f"{saki['torihikisaki_cd']}　{saki['torihikisaki_mei']}" if saki else "受注先を選ぶ",
                                     self.choose_saki, selected=bool(saki), width=320, key="btn_saki",
                                     sub=label("JUCHUSAKI_KBN", saki["juchusaki_kbn"]) if saki else "受注先")],
                           spacing=T.GAP, wrap=True, run_spacing=T.GAP),
                    ft.Row([C.label_value("受注日", C.text_input(n["bi"], hint="空は今日（YYYY-MM-DD）", width=230, key="in_bi",
                                                               on_change=setv("bi"))),
                            C.label_value("顧客注文番号", C.text_input(n["po"], hint="相手の注文番号", width=240, key="in_po",
                                                                     on_change=setv("po"))),
                            C.label_value("備考", C.text_input(n["bikou"], hint="任意", width=280, key="in_bikou",
                                                             on_change=setv("bikou")))],
                           spacing=16, wrap=True, run_spacing=10)]
        rows: list[ft.Control] = []
        for i, g in enumerate(n["gyou"]):
            def setg(key, gg=g):
                def f(v):
                    gg[key] = v
                    self.refresh_touroku_btn()
                return f

            h = g["hin"]
            rows.append(ft.Container(ft.Row([
                C.txt(str(i + 1), T.FS_BODY, bold=True),
                C.button(f"{_hin(h)}　{h['hinmoku_mei']}" if h else "品目を選ぶ", (lambda ii=i: self.choose_hin(ii)),
                         selected=bool(h), width=290, key=f"btn_hin_{i}", sub=h["kijun_tani"] if h else None),
                ft.Row([C.text_input(g["qty"], hint="数量", width=120, keyboard=ft.KeyboardType.NUMBER, key=f"in_qty_{i}",
                                     on_change=setg("qty")),
                        C.txt(h["kijun_tani"] if h else "", T.FS_SUB, color=T.SUB)], spacing=6, tight=True),
                C.text_input(g["nouki"], hint="納期 YYYY-MM-DD", width=190, key=f"in_nouki_{i}", on_change=setg("nouki")),
                C.text_input(g["tanka"], hint="単価", width=130, keyboard=ft.KeyboardType.NUMBER, key=f"in_tanka_{i}",
                             on_change=setg("tanka")),
                C.icon_button(ft.Icons.CLOSE, (lambda ii=i: self.rm_gyou(ii)), tooltip="行を消す", key=f"rm_{i}"),
            ], spacing=10, wrap=True, run_spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                border=T.border_bottom(), padding=ft.Padding.symmetric(vertical=8)))
        add = C.outline_button("明細を足す", self.add_gyou_row, icon=ft.Icons.ADD, key="btn_gyou", width=180)
        opt: list[ft.Control] = []
        if not tsuika:
            opt = [ft.Row([ft.Switch(value=n["hikiate"], on_change=lambda e: n.__setitem__("hikiate", bool(e.control.value)),
                                     active_color=T.PRIMARY, key="sw_hikiate"),
                           C.txt("登録と同時に引当", T.FS_BODY)], spacing=8,
                          vertical_alignment=ft.CrossAxisAlignment.CENTER)]
        self.touroku_slot = ft.Container(self.touroku_btn())
        title = f"行を足す（{n['tsuika']}）" if tsuika else "新しい受注"
        return {"title": title, "head": head, "rows": rows, "add": add, "opt": opt,
                "hint": C.next_step("受注先と明細（品目・数量・納期）を入れて「登録する」を押します。単価は販売単価マスタの値が入ります"
                                    if not tsuika else "品目・数量・納期を入れて「行を足す」を押します")}

    def form_view(self) -> ft.Control:
        p = self.form_parts()
        ctrls: list[ft.Control] = [C.section_title(p["title"], size=T.FS_H2 - 2), p["hint"], *p["head"],
                                   C.txt("明細（行・品目・数量・納期・単価）", T.FS_SUB, color=T.SUB, bold=True),
                                   ft.Column(p["rows"], spacing=0), p["add"], *p["opt"]]
        if self.err:
            ctrls.append(C.error_to_panel(self.err))
        ctrls.append(ft.Row([C.button("やめる", self.cancel_new, kind="text", width=120, key="btn_cancel"),
                             ft.Container(expand=True), self.touroku_slot]))
        return ft.Column(ctrls, spacing=12, scroll=ft.ScrollMode.AUTO, expand=True)

    # ---------------------------------------------------------------- 取込
    def torikomi_parts(self) -> dict:
        tk = self.tk
        pick = C.outline_button("ファイルを選んで取り込む", None, icon=ft.Icons.UPLOAD_FILE, key="btn_torikomi", width=300,
                                disabled=not self.browser,
                                action=ft.PickFiles(self.picker, with_data=True, file_type=ft.FilePickerFileType.ANY)
                                if self.picker is not None else None)
        tmpl = C.outline_button("テンプレート", self.template, icon=ft.Icons.DOWNLOAD, key="btn_template", width=200)
        sw = ft.Row([ft.Switch(value=tk["hikiate"], on_change=self.set_tk_hikiate, active_color=T.PRIMARY, key="sw_tk_hikiate"),
                     C.txt("登録と同時に引当", T.FS_BODY)], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        cols = C.annai(C.txt("列：" + "・".join(h + ("＊" if req else "") for _k, h, req in torikomi.JUCHU_RETSU),
                             T.FS_SMALL, color=T.SUB))
        res: list[ft.Control] = []
        if tk["err"]:
            res.append(C.error_to_panel(tk["err"]))
            errs = (tk["err"].detail or {}).get("errors") or []
            if errs:
                t = C.Table([("ファイルの行", 120, "right"), ("", 8), ("内容", 6)], scroll=False)
                t.set_rows([[str(e.get("gyou") or "—"), "", C.txt(e.get("message") or "", T.FS_SUB)] for e in errs])
                res.append(t.control)
        elif tk["res"]:
            r = tk["res"]
            res.append(C.status_line(f"{r['kensuu']} 件の受注を取り込みました", "ok"))
            t = C.Table([("受注番号", 3), ("顧客注文番号", 3), ("行", 80, "right")], on_row_click=self.open_from_tk,
                        scroll=False)
            t.set_rows([[C.txt(j["juchu_no"], T.FS_SUB, bold=True), j["kokyaku_chuumon_no"] or "—", str(j["gyou_suu"])]
                        for j in r["juchu"]], [j["juchu_no"] for j in r["juchu"]])
            res.append(t.control)
        return {"pick": pick, "tmpl": tmpl, "sw": sw, "cols": cols, "res": res,
                "hint": C.next_step("テンプレートに受注明細を1行ずつ書き、「ファイルを選んで取り込む」を押します")}

    async def open_from_tk(self, no):
        self.tab = 0
        await self.open(no)

    def torikomi_view(self) -> ft.Control:
        p = self.torikomi_parts()
        return ft.Column([C.section_title("受注の取込（CSV・Excel）", size=T.FS_H2 - 2), p["hint"],
                          ft.Row([p["pick"], p["tmpl"]], spacing=T.GAP, wrap=True), p["sw"], p["cols"], *p["res"]],
                         spacing=12, scroll=ft.ScrollMode.AUTO, expand=True)

    # ---------------------------------------------------------------- SAP Fiori風
    def draw_fiori(self) -> ft.Control:
        """上の白い帯＝フィルターバー＋タブ、左の列＝受注の一覧、右の列＝選んだ受注の Object page か新規の入力。
        横 C.FCL_2COL_MIN_W 未満では右の列を全幅で出す（「一覧へ戻る」で戻る）。取込は1枚のページ。"""
        tabs = C.tabs([(TABS[0], len(self.rows) or None), (TABS[1], None)], self.tab, self.set_tab) if self.touroku else None
        if self.tab == 1:
            p = self.torikomi_parts()
            page = C.object_page(C.object_header("受注の取込", sub="CSV・Excel"),
                                 [C.obj_section("ファイル", [ft.Row([p["pick"], p["tmpl"]], spacing=T.GAP, wrap=True),
                                                         p["sw"], p["cols"]])]
                                 + ([C.obj_section("結果", p["res"])] if p["res"] else []), top=[p["hint"]])
            return C.fiori_page(page, tabs=tabs)
        mid = self.fiori_form() if self.new else (self.fiori_detail() if self.d else None)
        if mid is not None and not C.fcl_wide(self.ctx):
            # 詳細を全幅で出すときは一覧が無いので、一覧の絞り込みは出さない（詳細の列の高さを残す）
            return C.fiori_page(C.fcl(mid), tabs=tabs, own_surface=True)
        head = ft.Column([self.filter_bar()] + ([tabs] if tabs else []), spacing=4)
        n_kei = sum(1 for r in self.rows if r["keikoku"])
        begin = C.list_column("受注", len(self.rows), self.list_table(True), actions=self.list_actions(fiori=True),
                              head=([C.badge(f"警告 {n_kei}", "warn")] if n_kei else []) + (self.status() if mid is None else []))
        mid = mid or C.empty_page("受注が選ばれていません", hint="左から受注を選ぶか、「新規」を押してください")
        return C.fiori_page(C.fcl(begin, mid, ratio=(4, 6)), tabs=head, own_surface=True)

    def fiori_detail(self) -> ft.Control:
        d = self.d
        full = not C.fcl_wide(self.ctx)
        header = C.object_header(
            d["juchu_no"], sub=f"{label('JUCHUSAKI_KBN', d['juchusaki_kbn'])}　{d['saki_mei']}", key="juchu_no",
            tags=[_shinchoku(d["shinchoku"])]
            + ([C.badge(label("T_JUCHU.JOUTAI_KBN", d["joutai_kbn"]), "neutral")] if d["joutai_kbn"] != "OPEN" else [])
            + _keikoku_badges(d["keikoku"]),
            attrs=self.attrs()[1:],
            actions=[C.button("一覧へ戻る" if full else "閉じる", self.back, kind="text",
                              icon=ft.Icons.ARROW_BACK if full else ft.Icons.CLOSE, key="btn_back")])
        # 行ごとの警告は明細の表の下（行には引当不足などの札が付いている。明細を見出しのすぐ下に見せる）
        sections: list[ft.Control] = [C.obj_section("明細", [self.meisai_table()] + self.keikoku_panel(),
                                                    count=len(d["meisai"]))]
        g = self.g(self.gyou)
        if g:
            sections.append(C.obj_section(f"行 {g['gyou_no']}　{_hin(g)}　{g['hinmoku_mei']}", self.gyou_body(g)))
            ga = self.gyou_actions(g)
            if ga and not self.hk:
                sections[-1].controls.insert(1, ft.Row(ga, spacing=8, wrap=True, run_spacing=8))
        else:
            sections.append(C.next_step("明細の行を押すと、引き当てたロットと行の操作が出ます"))
        sections.append(C.obj_section("出荷", self.shukka_table(), count=len(d["shukka"])))
        acts = self.header_actions()
        footer = C.footer_bar(acts, layout="wrap") if acts else None
        return C.object_page(header, sections, footer=footer, top=self.status())

    def fiori_form(self) -> ft.Control:
        p = self.form_parts()
        body: list[ft.Control] = [p["hint"]]
        if p["head"]:
            body.append(C.obj_section("受注先", p["head"] + p["opt"]))
        body.append(C.obj_section("明細", [ft.Column(p["rows"], spacing=0)], actions=[p["add"]]))
        if self.err:
            body.append(C.error_to_panel(self.err))
        return C.column_page(ft.Column(body, spacing=24, tight=True),
                             header=C.object_header(p["title"], sub="受注先・明細"),
                             footer=C.footer_bar([C.button("やめる", self.cancel_new, kind="text", width=120, key="btn_cancel"),
                                                  self.touroku_slot]))


async def build(ctx, params: dict) -> ft.Control:
    s = Juchu(ctx, params)
    await C.run_guarded(ctx, s.load)
    s.draw()
    return s.root
