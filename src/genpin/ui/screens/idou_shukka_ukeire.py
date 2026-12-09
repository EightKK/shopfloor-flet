"""拠点間移動・出荷・受入：移動伝票と出荷を区分・状態で一覧し、出発（新規）と到着・受入を登録する。

区分：法人内移動／外注先へ支給（無償）／有償支給／法人間出荷／顧客出荷（＋外注先からの戻り）。状態：出発前／輸送中／到着・受入済。
出す側の操作は利用者の拠点（ctx.user の kyoten_cd）にあるロット、受ける側の操作は移動先の拠点（移動伝票）か
受入法人の拠点（法人間出荷・有償支給）で行う。上部バーの利用者切替で法人Bの担当にすれば受入ができる。
受入済みの行には受入単価を出し、原価の登録（GENKA WRITE）があれば「単価を直す」で訂正できる（DESIGN_NOTES 149）。
「取消」：拠点の出荷・受入・移動の出発・到着を取り消す（候補 → 理由を入れて取り消す。承認の権限。DESIGN_NOTES 222〜225。
部品は ui/torikeshi.py）。伝票の詳細の「取消」から、その伝票を選んだ状態で開く。倉庫の出荷準備・仕入先受入からも来る
（?torikeshi=SHUKKA|UKEIRE）。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

import flet as ft

from genpin.schema import codes
from genpin.services import genka, idou, master

from .. import components as C
from ..i18n import lang
from .. import theme as T
from ..torikeshi import IDOU_SHUBETSU, KENGEN_IDOU_TORIKESHI, TorikeshiPanel, torikeshi_kengen
from .zaiko_ukeharai import KENGEN_SHIME, genka_kengen, open_ukeire_tanka

ROUTE = "/idou"
TITLE = "移動・出荷・受入"
GROUP = "在庫・系譜"
ORDER = 30
ICON = ft.Icons.LOCAL_SHIPPING_OUTLINED
FIORI_SURFACE = True   # SAP Fiori風では自分で面を持つ（C.fiori_page＋C.fcl）
KENGEN = [("IDOU", "WRITE")]   # 権限で出し分けるときに必要な権限（どれか1つ。services/kengen.py）

KUBUN_NEW = [("HOUJINNAI", "法人内移動", "拠点"), ("GAICHUU_SHIKYUU", "外注先へ支給（無償）", "外注先の拠点"),
             ("YUUSHOU_SHIKYUU", "有償支給", "外注先"), ("HOUJINKAN", "法人間出荷", "相手法人"),
             ("KOKYAKU", "顧客出荷", "顧客")]
# 区分の意味（新規の区分の行に添える。持ち主が変わるかどうかが違い）
KUBUN_IMI = {"HOUJINNAI": "自社の別の拠点へ運ぶ", "GAICHUU_SHIKYUU": "自社の物のまま外注先に預ける",
             "YUUSHOU_SHIKYUU": "外注先に売って渡し、加工後に買い戻す", "HOUJINKAN": "グループの別の会社へ売って出す",
             "KOKYAKU": "顧客へ出す（ピッキングをするなら倉庫＞出荷準備）"}
KUBUN_ALL = [(None, "すべて")] + [(k, v) for k, v in idou.DENPYOU_KUBUN.items()]
JOUTAI_ALL = [(None, "すべて"), ("PREP", "出発前"), ("TRANSIT", "輸送中"), ("DONE", "到着・受入済")]
TZ_HOURS = {"Asia/Tokyo": 9, "Asia/Bangkok": 7}


def item_text(x: dict) -> str:
    return f"{x.get('itm_cd') or ''} {x.get('sub1') or ''}".strip()


def no_ctrl(no: str, size: float = T.FS_BODY + 2, head_size: float = T.FS_SMALL, key: str | None = None) -> ft.Row:
    """現品票番号（全体を同じ大きさで）。"""
    return ft.Row([C.genpin_no(no, max(head_size + 3, T.FS_BODY), key=key)], tight=True)


class IdouShukkaUkeire:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.page = ctx.page
        self.mode = "list"
        self.kubun: str | None = params.get("kubun") or None
        self.joutai: str | None = params.get("joutai") or None
        self.sel_no: str | None = params.get("no")
        self.rows: list[dict] = []
        self.sel: dict | None = None
        self.result: dict | None = None
        self.error = None
        # 新規
        self.n_kubun = "HOUJINNAI"
        self.n_ikisaki: str | None = None
        self.n_kouho: list[dict] = []
        self.n_lots: list[dict] = []        # {'lot': lot_summary, 'errors': [...], 'chuui': [...]}
        self.n_error = None
        self.aite = C.text_input("", hint="任意（控えとして残す）", key="aite_denpyou_no")
        self.tz = 9
        self.width = None
        self.tk: TorikeshiPanel | None = None   # 取消（DESIGN_NOTES 222）
        self.root = ft.Container(expand=True, on_size_change=self.on_root_size)

    @property
    def narrow(self) -> bool:
        """本文の幅が狭い（左ナビを開いた 1024 幅など）ときは詳細を一覧の下に置く。"""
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
                self.ctx.log("idou-resize-error", repr(ex))

    # ---- データ ----
    @property
    def user(self) -> dict:
        return self.ctx.user

    async def load(self):
        ks = await master.kyoten_list(self.ctx.db)
        self.kyoten = {k["kyoten_cd"]: k for k in ks}
        self.tz = TZ_HOURS.get(self.kyoten.get(self.user.get("kyoten_cd"), {}).get("timezone"), 9)
        await self.reload()

    async def reload(self):
        self.rows = await idou.denpyou_ichiran(self.ctx.db, houjin_cd=self.user.get("houjin_cd"), kubun=self.kubun,
                                               joutai=self.joutai)
        self.sel = next((r for r in self.rows if r["denpyou_no"] == self.sel_no), None)
        self.ctx.log("idou-list", {"houjin": self.user.get("houjin_cd"), "kubun": self.kubun, "joutai": self.joutai,
                                   "n": len(self.rows)})

    def dt(self, iso, fmt="%m/%d %H:%M"):
        return C.fmt_dt(iso, self.tz, fmt) if iso else "—"

    def can_receive(self, d: dict) -> tuple[bool, str]:
        """この利用者が到着・受入を登録できるか（できないときは短い理由）。"""
        u = self.user
        if d["joutai"] != "TRANSIT":
            return False, ""
        if d["shubetsu"] == "IDOU":
            if d["saki_kyoten_cd"] == u.get("kyoten_cd"):
                return True, ""
            return False, f"到着は {d['saki_kyoten_cd']} {d['saki_mei']} で登録します"
        if d["kubun"] == "KOKYAKU":
            return False, ""
        if d["saki_houjin_cd"] == u.get("houjin_cd"):
            return True, ""
        return False, f"受入は 法人{d['saki_houjin_cd']} {d['saki_houjin_mei'] or ''} の拠点で登録します"

    # ---- 取消（DESIGN_NOTES 222〜225） ----
    @property
    def can_torikeshi(self) -> bool:
        return torikeshi_kengen(self.ctx, KENGEN_IDOU_TORIKESHI)

    def torikeshi_shubetsu(self, d: dict) -> str | None:
        """伝票の詳細から取り消せる取引の種類（この拠点で取り消すもの。無ければ None）。"""
        k = self.user.get("kyoten_cd")
        if d["shubetsu"] == "IDOU":
            if d["joutai"] == "TRANSIT" and d["moto_kyoten_cd"] == k:
                return "SHUPPATSU"
            if d["joutai"] == "DONE" and d["saki_kyoten_cd"] == k:
                return "TOUCHAKU"
            return None
        if d["joutai"] != "PREP" and d["moto_kyoten_cd"] == k:
            return "SHUKKA"
        return None

    async def open_torikeshi(self, filt: str | None = None, sel: str | None = None):
        if not self.can_torikeshi:
            return
        self.tk = TorikeshiPanel(self.ctx, IDOU_SHUBETSU, redraw=self.draw, filt=filt, sel=sel)
        await C.run_guarded(self.ctx, self.tk.load)
        self.mode = "torikeshi"
        self.ctx.log("idou-torikeshi", {"filt": filt, "sel": sel})
        self.draw()

    def draw_torikeshi(self) -> ft.Control:
        back = C.outline_button("一覧へ戻る", self.back_to_list, width=150, key="btn_tk_back")
        if C.is_fiori():
            return C.fiori_page(self.tk.view_fiori(actions=[back]), own_surface=True)
        return self.panel(self.tk.view(narrow=self.narrow, head=[back]), expand=True, padding=ft.Padding.all(14))

    # ---- 一覧の操作 ----
    async def pick(self, no):
        self.sel_no = no
        self.sel = next((r for r in self.rows if r["denpyou_no"] == no), None)
        self.ctx.log("idou-select", no)
        self.draw()

    async def set_joutai(self, j):
        self.joutai = j
        await self.reload()
        self.draw()

    def choose_kubun(self):
        async def chosen(v):
            self.kubun = None if v == "_ALL" else v
            await self.reload()
            self.draw()

        C.choice_dialog(self.ctx, "区分", [{"value": k or "_ALL", "label": lbl} for k, lbl in KUBUN_ALL], chosen)

    # ---- 到着・受入 ----
    async def receive(self):
        d = self.sel
        ok, _ = self.can_receive(d)
        if not d or not ok:
            return
        u = self.user
        if d["shubetsu"] == "IDOU":
            lots = "、".join(x["genpinhyo_no"] for x in d["lots"])
            C.confirm_dialog(self.ctx, "到着を登録", f"{d['denpyou_no']}（{lots}）の到着を {u['kyoten_cd']} "
                                                  f"{u['kyoten_mei']} で登録します。", lambda: self.do_receive({}),
                             ok_text="到着を登録")
        elif d["kubun"] == "HOUJINKAN":
            await self.dialog_houjinkan(d)
        else:
            await self.dialog_yuushou(d)

    async def dialog_houjinkan(self, d):
        u = self.user
        bops = [b for b in await master.seihin_bop_list(self.ctx.db, u["houjin_cd"]) if b["joutai_kbn"] == "APPROVED"]
        moto = {(h["itm_cd"], h["sub1"] or ""): h for h in await master.hinmoku_list(self.ctx.db, houjin_cd=d["moto_houjin_cd"])}
        saki = await master.hinmoku_list(self.ctx.db, houjin_cd=u["houjin_cd"])
        state = {"bop": None}
        prev = []
        tanka_tf: dict[int, ft.TextField] = {}   # 出荷明細ID → 受入単価の欄（初期値は仕入単価マスタ）
        for i, x in enumerate(d["lots"]):
            if x["ukeire"]:
                continue
            m = moto.get((x["itm_cd"], x["sub1"] or ""), {})
            gc = m.get("kyoutsuu_hinmoku_cd")
            to = next((h for h in saki if gc and h.get("kyoutsuu_hinmoku_cd") == gc), None)
            row = [
                C.txt(f"{x['genpinhyo_no']}　{item_text(x)}　{C.fmt_qty(x['suuryou'])} {x['tani']}", T.FS_SUB, expand=True),
                C.txt("→", T.FS_BODY),
                C.txt(f"{item_text(to)}（{gc}）" if to else "対応なし", T.FS_SUB, color=T.TEXT if to else T.RED, expand=True),
            ]
            if to:
                tk = await genka.ukeire_tanka_shokichi(self.ctx.db, kyoten_cd=u["kyoten_cd"], hinmoku_id=to["hinmoku_id"],
                                                       shukka_meisai_id=x["shukka_meisai_id"])
                tf = C.text_input(self.tanka_text(tk["tanka"]), hint="単価", width=120, keyboard=ft.KeyboardType.NUMBER,
                                  key=f"ukeire_tanka_{i}")
                tanka_tf[x["shukka_meisai_id"]] = tf
                row += [tf, C.txt(f"{tk['tsuuka_cd'] or ''}/{tk['tani']}", T.FS_SMALL, color=T.SUB)]
            prev.append(ft.Row(row, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        bop_col = ft.Column(spacing=0)

        def draw_bops():
            items = [(None, "在庫として受け入れる", "")] + [
                (b["seihin_bop_id"], f"{b['itm_cd']} {b['sub1'] or ''}　版{b['han']}".strip(), b["hinmoku_mei"])
                for b in bops]
            bop_col.controls = [C.list_row(lbl, subtitle=sub or None, selected=state["bop"] == bid,
                                           on_click=(lambda i=bid: set_bop(i)), key=f"ukeire_bop_{bid or 0}")
                                for bid, lbl, sub in items]

        def set_bop(i):
            state["bop"] = i
            draw_bops()
            dlg.update()

        draw_bops()

        async def ok():
            C.close_dialog(self.ctx)
            await self.do_receive({"seihin_bop_id": state["bop"],
                                   "tanka_meisai": {k: (tf.value or "").strip() or None for k, tf in tanka_tf.items()}})

        content = ft.Column([
            C.txt(f"{d['denpyou_no']}　法人{d['moto_houjin_cd']} {d['moto_kyoten_cd']} から", T.FS_BODY),
            C.txt("品目の対応（グループ共通品目）", T.FS_SUB, color=T.SUB, bold=True),
            ft.Column(prev, spacing=6),
            C.txt("受入後", T.FS_SUB, color=T.SUB, bold=True),
            ft.Container(bop_col, border=T.border_all(), border_radius=T.RADIUS),
            C.txt(f"受入拠点 {u['kyoten_cd']} {u['kyoten_mei']}。新しい現品票を発行します。", T.FS_SUB, color=T.SUB),
        ], spacing=10, tight=True, scroll=ft.ScrollMode.AUTO)
        dlg = self.dialog("受入を登録", content, ok, "受入を登録")

    async def dialog_yuushou(self, d):
        u = self.user
        items = [h for h in await master.hinmoku_list(self.ctx.db, houjin_cd=u["houjin_cd"]) if h["hinmoku_kbn"] != "RAW"]
        mi = [x for x in d["lots"] if not x["ukeire"]]
        state = {"item": None}
        first = mi[0] if mi else {}
        cur = next((h for h in items if (h["itm_cd"], h["sub1"] or "") == (first.get("itm_cd"), first.get("sub1") or "")), None)
        state["item"] = cur["hinmoku_id"] if cur else None
        qty = C.text_input(str(C.fmt_qty(first.get("suuryou"))).replace(",", "") if first else "", width=200,
                           keyboard=ft.KeyboardType.NUMBER, key="ukeire_qty")
        tanka = C.text_input("", hint="単価", width=200, keyboard=ft.KeyboardType.NUMBER, key="ukeire_tanka")
        tanka_tani = C.txt("", T.FS_SMALL, color=T.SUB)

        async def set_tanka():
            """品目を選ぶたびに、単価を仕入単価マスタ（外注先×品目）の値にする。"""
            if not (state["item"] and first):
                return
            tk = await genka.ukeire_tanka_shokichi(self.ctx.db, kyoten_cd=u["kyoten_cd"], hinmoku_id=state["item"],
                                                   shukka_meisai_id=first["shukka_meisai_id"])
            tanka.value = self.tanka_text(tk["tanka"])
            tanka_tani.value = f"{tk['tsuuka_cd'] or ''}/{tk['tani']}"
        col = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO, height=240)

        def draw_items():
            col.controls = [C.list_row(f"{item_text(h)}", subtitle=h["hinmoku_mei"], selected=state["item"] == h["hinmoku_id"],
                                       on_click=(lambda i=h["hinmoku_id"]: set_item(i)), key=f"ukeire_item_{h['hinmoku_id']}")
                            for h in items]

        async def set_item(i):
            state["item"] = i
            draw_items()
            await set_tanka()
            dlg.update()

        draw_items()
        await set_tanka()

        async def ok():
            try:
                q = Decimal((qty.value or "").replace(",", "").strip())
            except (InvalidOperation, ValueError):
                self.ctx.notify("数量を入れてください", "error")
                return
            C.close_dialog(self.ctx)
            await self.do_receive({"hinmoku_id": state["item"], "suuryou": q, "tanka": (tanka.value or "").strip() or None})

        content = ft.Column([
            C.txt(f"{d['denpyou_no']}　{d['saki_mei']} からの戻り", T.FS_BODY),
            C.txt("受け入れる品目", T.FS_SUB, color=T.SUB, bold=True),
            ft.Container(col, border=T.border_all(), border_radius=T.RADIUS),
            ft.Row([C.txt("数量（1ロットあたり）", T.FS_SUB, color=T.SUB, bold=True), qty], spacing=12,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Row([C.txt("単価", T.FS_SUB, color=T.SUB, bold=True), tanka, tanka_tani], spacing=12,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ], spacing=10, tight=True)
        dlg = self.dialog("受入を登録", content, ok, "受入を登録")

    def tanka_row(self, uk: dict, i: int) -> ft.Control | None:
        """受入済みの行の受入単価（受け入れた法人の利用者にだけ。未入力は橙の「単価なし」）と、原価の登録（GENKA WRITE）が
        あるときの「単価を直す」（受入単価の訂正。締めた月の受入は TANKA_SHIME_ZUMI を赤で。DESIGN_NOTES 149）。"""
        if not uk.get("ukeire_no") or uk.get("houjin_cd") != self.user.get("houjin_cd"):
            return None
        t = uk.get("ukeire_tanka")
        parts: list[ft.Control] = [
            C.txt(f"受入 {uk['ukeire_no']}", T.FS_SMALL, color=T.SUB, no_wrap=True),
            C.txt(f"@{C.fmt_qty(t)} {uk.get('tsuuka_cd') or ''}/{uk.get('tani') or ''}" if t is not None else "単価なし",
                  T.FS_SMALL, bold=t is None, color=T.SUB if t is not None else T.ORANGE, no_wrap=True,
                  key=f"tanka_{i}")]
        if genka_kengen(self.ctx, KENGEN_SHIME):
            parts += [C.button("単価を直す", lambda no=uk["ukeire_no"]: self.open_tanka(no), height=44, width=130,
                               size=T.FS_SUB, key=f"btn_tanka_{i}")]
        return ft.Row(parts, spacing=8, wrap=True, run_spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    async def open_tanka(self, ukeire_no: str):
        """受入単価の訂正（部品は zaiko_ukeharai.ukeire_tanka_dialog）。直したら一覧を読み直す。"""
        async def done(_res):
            await self.reload()
            self.draw()

        self.ctx.log("idou-tanka", ukeire_no)
        return await open_ukeire_tanka(self.ctx, ukeire_no, done)

    @staticmethod
    def tanka_text(v) -> str:
        """単価の欄の初期値（桁区切りなし。無ければ空）。"""
        return C.fmt_qty(v, blank="").replace(",", "") if v is not None else ""

    def dialog(self, title, content, on_ok, ok_text) -> ft.AlertDialog:
        dlg = ft.AlertDialog(
            modal=True, title=C.txt(title, T.FS_H2, bold=True), content=ft.Container(content, width=620),
            actions=[C.outline_button("やめる", lambda: C.close_dialog(self.ctx), width=140, key="dlg_cancel"),
                     C.primary_button(ok_text, on_ok, width=200, height=T.BTN_H, key="dlg_ok")],
            actions_alignment=ft.MainAxisAlignment.END, shape=ft.RoundedRectangleBorder(radius=T.RADIUS),
            bgcolor=T.SURFACE)
        self.page.show_dialog(dlg)
        return dlg

    async def do_receive(self, kw: dict):
        d = self.sel
        u = self.user

        async def on_err(ge):
            self.error = ge
            self.draw()

        self.error = None
        r = await C.run_guarded(self.ctx, lambda: idou.touchaku_ukeire(
            self.ctx.db, u["user_cd"], denpyou_no=d["denpyou_no"], kyoten_cd=u["kyoten_cd"], **kw), on_error=on_err)
        if r:
            self.ctx.log("idou-receive", {"denpyou_no": r["denpyou_no"], "kubun": r["kubun"],
                                          "taiou": [(t["shukka_genpinhyo_no"], t["ukeire_genpinhyo_no"]) for t in r["taiou"]],
                                          "lots": [x["genpinhyo_no"] for x in r["lots"]]})
            self.result = {"kind": "receive", **r}
            self.mode = "result"
            await self.reload()
            self.draw()

    # ---- 新規（出発） ----
    async def open_new(self):
        self.mode = "new"
        self.n_lots = []
        self.n_error = None
        self.aite.value = ""
        await self.set_n_kubun(self.n_kubun, draw=False)
        self.draw()
        await self.scan.focus()

    async def set_n_kubun(self, k, draw=True):
        self.n_kubun = k
        self.n_kouho = await idou.ikisaki_kouho(self.ctx.db, self.user["kyoten_cd"], k)
        self.n_ikisaki = self.n_kouho[0]["cd"] if len(self.n_kouho) == 1 else None
        for x in self.n_lots:   # 区分で条件が変わる（出荷は保留・不合格を積めない）
            r = await idou.tsumi_kakunin(self.ctx.db, x["lot"]["genpinhyo_no"], self.user["kyoten_cd"], k)
            x.update(r)
        if draw:
            self.draw()

    def set_ikisaki(self, cd):
        self.n_ikisaki = cd
        self.draw()

    async def start_from_lot(self, no: str, saki: str | None, kubun: str | None = None):
        """工程実績入力の登録結果などから来たとき：新規（出発を登録）を開き、ロットを積み、行き先を選んでおく。
        区分は kubun（法人間移動のステップなら HOUJINKAN）、無ければ行き先が外注先の拠点なら外注先へ支給、ほかは法人内移動。"""
        k = self.kyoten.get(saki or "") or {}
        self.mode = "new"
        self.n_lots, self.n_error = [], None
        if kubun not in dict((x[0], 1) for x in KUBUN_NEW):
            kubun = "GAICHUU_SHIKYUU" if k.get("kyoten_kbn") == "SUBCON" else "HOUJINNAI"
        await self.set_n_kubun(kubun, draw=False)
        if saki and any(c["cd"] == saki for c in self.n_kouho):
            self.n_ikisaki = saki
        await self.on_scan(no)
        self.ctx.log("idou-from-lot", {"no": no, "saki": saki, "kubun": self.n_kubun})

    async def tsumi_kouho(self):
        rows = await idou.tsumi_kouho(self.ctx.db, self.user["kyoten_cd"], self.n_kubun)
        have = {x["lot"]["genpinhyo_no"] for x in self.n_lots}
        return [{"value": r["genpinhyo_no"], "label": r["genpinhyo_no"],
                 "sub": f"{item_text(r)}　{r['hinmoku_mei']}　{C.fmt_qty(r['suuryou'])} {r['tani']}",
                 "trailing": codes.label("BUTSURI_JOUTAI_KBN", r["butsuri_joutai_kbn"]),
                 "disabled": r["genpinhyo_no"] in have} for r in rows]

    async def on_scan(self, v: str):
        no = v.strip().upper()
        self.n_error = None
        if any(x["lot"]["genpinhyo_no"] == no for x in self.n_lots):
            self.n_error = {"message": f"{no} はすでに積んでいます。", "level": "WARN"}
            self.draw()
            return

        async def on_err(ge):
            self.n_error = ge

        r = await C.run_guarded(self.ctx, lambda: idou.tsumi_kakunin(self.ctx.db, no, self.user["kyoten_cd"], self.n_kubun),
                                on_error=on_err)
        if r:
            if r["errors"]:
                self.n_error = r["errors"][0]
            else:
                self.n_lots.append(r)
                self.ctx.log("idou-tsumi", no)
        self.draw()

    def remove_lot(self, no):
        self.n_lots = [x for x in self.n_lots if x["lot"]["genpinhyo_no"] != no]
        self.draw()

    async def shuppatsu(self):
        u = self.user
        if not self.n_ikisaki or not self.n_lots or any(x["errors"] for x in self.n_lots):
            return

        async def on_err(ge):
            self.n_error = ge
            self.draw()

        r = await C.run_guarded(self.ctx, lambda: idou.shuppatsu_touroku(
            self.ctx.db, u["user_cd"], kyoten_cd=u["kyoten_cd"], kubun=self.n_kubun,
            genpinhyo_nos=[x["lot"]["genpinhyo_no"] for x in self.n_lots], ikisaki_cd=self.n_ikisaki,
            aite_denpyou_no=(self.aite.value or "").strip() or None), on_error=on_err)
        if r:
            self.ctx.log("idou-shuppatsu", {"kubun": r["kubun"], "denpyou_nos": r["denpyou_nos"],
                                            "lots": [x["genpinhyo_no"] for x in r["lots"]]})
            self.result = {"kind": "shuppatsu", **r}
            self.mode = "result"
            self.sel_no = r["denpyou_nos"][0] if r["denpyou_nos"] else None
            await self.reload()
            self.draw()

    async def back_to_list(self):
        self.mode = "list"
        self.result = None
        self.error = None
        await self.reload()
        self.draw()

    # ---- 描画 ----
    def draw(self):
        if self.mode == "torikeshi" and self.tk is not None:
            body = self.draw_torikeshi()
        elif self.mode == "new":
            body = self.draw_new()
        elif self.mode == "result":
            body = self.draw_result()
        else:
            body = self.draw_list()
        # 場面ごとの key で載せる（新規のスキャン欄を送り直さない。C.set_body。DESIGN_NOTES 275）
        C.set_body(self.root, body, f"idou_{self.mode}")
        C.update_body(self.root)   # 送った後、作り直した部品・使い続ける部品を整える（DESIGN_NOTES 275・278）

    def panel(self, content, **kw) -> ft.Container:
        return ft.Container(content, bgcolor=T.SURFACE, border=T.border_all(), border_radius=T.RADIUS, **kw)

    async def clear_filter(self):
        self.kubun, self.joutai = None, None
        await self.reload()
        self.draw()

    def draw_list(self) -> ft.Control:
        u = self.user
        klabel = dict(KUBUN_ALL).get(self.kubun, "すべて")
        joutai_btns = [C.button(lbl, (lambda j=j: self.set_joutai(j)), selected=self.joutai == j, height=52,
                                width=(74 if j in (None, "PREP", "TRANSIT") else 126) if lang() == "ja"
                                else {None: 64, "PREP": 160, "TRANSIT": 112}.get(j, 176), size=T.FS_SUB + 1,
                                key=f"f_joutai_{j or 'all'}") for j, lbl in JOUTAI_ALL]
        filt = ft.Row([
            C.txt("区分", T.FS_SUB, color=T.SUB),
            C.button(klabel, self.choose_kubun, height=52, width=176, icon=ft.Icons.ARROW_DROP_DOWN, size=T.FS_SUB + 1,
                     key="f_kubun"),
            ft.Container(width=6),
            C.txt("状態", T.FS_SUB, color=T.SUB),
            *joutai_btns,
        ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        tbl = C.Table([("伝票番号・区分", 168), ("品目・数量・行き先", 1), ("状態", 104)], on_row_click=self.pick,
                      row_height=60)
        rows = []
        for d in self.rows:
            x0 = d["lots"][0] if d["lots"] else {}
            more = f" ほか{len(d['lots']) - 1}" if len(d["lots"]) > 1 else ""
            qty = sum((Decimal(str(x["suuryou"])) for x in d["lots"]), Decimal(0))
            jc = {"TRANSIT": T.TEXT, "PREP": T.ORANGE}.get(d["joutai"], T.SUB)
            mine_in = d["joutai"] == "TRANSIT" and self.can_receive(d)[0]
            rows.append([
                ft.Column([C.txt(d["denpyou_no"], T.FS_SUB + 1, bold=True, no_wrap=True),
                           C.txt(d["kubun_mei"], T.FS_SMALL, color=T.SUB, max_lines=1)], spacing=0, tight=True),
                ft.Column([C.txt(f"{item_text(x0)}{more}　{C.fmt_qty(qty)} {x0.get('tani', '')}", T.FS_BODY, max_lines=1),
                           C.txt(f"{d['moto_kyoten_cd']} → {d['saki_cd'] or ''}　{d['saki_mei'] or ''}", T.FS_SMALL,
                                 color=T.SUB, max_lines=1)], spacing=0, tight=True),
                ft.Column([C.txt(d["joutai_mei"], T.FS_SUB + 1, bold=d["joutai"] == "TRANSIT", color=jc),
                           C.badge("ここで受ける", "primary", size=T.FS_SMALL - 2) if mine_in
                           else C.txt(self.dt(d["shuppatsu_nichiji"], "%m/%d"), T.FS_SMALL, color=T.SUB)],
                          spacing=1, tight=True),
            ])
        tbl.set_rows(rows, keys=[d["denpyou_no"] for d in self.rows], empty_text="該当する伝票はありません")
        for c in tbl.body.controls:   # 選択中の行の地
            if getattr(c, "key", None) == f"row_{self.sel_no}":
                c.bgcolor = T.SELECTED_BG
        tk_btn = [C.outline_button("取消", self.open_torikeshi, height=52, width=110, size=T.FS_BODY, icon=ft.Icons.UNDO,
                                   key="btn_torikeshi_open")] if self.can_torikeshi else []
        if C.is_fiori():
            # Worklist＋FCL：上の白い帯＝フィルターバー（区分）と状態の切替、左の列＝表のツールバー（題と件数・新規）＋表、
            # 右の列＝選んだ伝票の Object page
            fbar = C.filter_bar([{"key": "kubun", "label": "区分", "value": klabel if self.kubun else None,
                                  "active": bool(self.kubun), "on_click": self.choose_kubun}],
                                on_clear=self.clear_filter, clear_disabled=not (self.kubun or self.joutai))
            strip = ft.Row([ft.Container(fbar, expand=True),
                            ft.Column([C.txt("状態", T.FS_SMALL, color=T.SUB),
                                       ft.Row(joutai_btns, spacing=6, tight=True)], spacing=4, tight=True)],
                           spacing=16, vertical_alignment=ft.CrossAxisAlignment.END)
            begin = ft.Container(ft.Column([
                C.list_toolbar("移動伝票・出荷", len(self.rows),
                               actions=tk_btn + [C.outline_button("新規（出発を登録）", self.open_new, width=200,
                                                                  size=T.FS_BODY, key="btn_new")]),
                tbl.control], spacing=6, expand=True), padding=16)
            return C.fiori_page(C.fcl(begin, self.draw_detail(), ratio=(6, 4)),
                                tabs=ft.Container(strip, padding=ft.Padding.only(top=8, bottom=6)), own_surface=True)
        left = self.panel(ft.Column([
            ft.Row([C.txt("移動伝票・出荷", T.FS_H2, bold=True), C.txt(f"{len(self.rows)}件", T.FS_BODY, color=T.SUB),
                    ft.Container(expand=True), *tk_btn,
                    C.primary_button("新規（出発を登録）", self.open_new, height=52, width=200, size=T.FS_BODY,
                                     key="btn_new")], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            C.txt(f"法人{u.get('houjin_cd')} {u.get('houjin_mei') or ''}　{u.get('kyoten_cd')} {u.get('kyoten_mei') or ''}"
                  "　の出す・受ける伝票", T.FS_SMALL, color=T.SUB),
            tbl.control,
        ], spacing=6, expand=True), expand=True, padding=ft.Padding.all(14))
        if self.narrow:   # 狭い画面：詳細は一覧の下
            right = self.panel(self.draw_detail(), expand=2 if self.sel else None, padding=ft.Padding.all(14))
            body = ft.Column([ft.Container(left.content, expand=3, bgcolor=T.SURFACE, border=T.border_all(),
                                           border_radius=T.RADIUS, padding=ft.Padding.all(14)), right],
                             spacing=12, expand=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        else:
            right = self.panel(self.draw_detail(), width=360, padding=ft.Padding.all(16))
            body = ft.Row([left, right], spacing=12, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH)
        return ft.Column([filt, body], spacing=12, expand=True)

    def draw_detail(self) -> ft.Control:
        d = self.sel
        fiori = C.is_fiori()
        if not d and fiori:
            return C.empty_page("伝票が選ばれていません", hint="伝票を押すと詳細が出ます")
        if not d:
            return ft.Column([C.next_step("伝票を押すと詳細が出ます"),
                              C.txt("届いた物は「ここで受ける」の伝票から到着・受入を登録します", T.FS_SUB, color=T.SUB)],
                             spacing=8, tight=True)
        ok, why = self.can_receive(d)
        saki_txt = (d["saki_mei"] or "") + (f"（{d['saki_kyoten_cd']}）" if d.get("saki_kyoten_cd")
                                           and d["kubun"] != "HOUJINNAI" else "")
        lines: list[ft.Control] = [
            ft.Row([C.txt(d["denpyou_no"], T.FS_H2, bold=True, key="detail_denpyou_no")], wrap=True),
            C.txt(f"{d['kubun_mei']}　{d['joutai_mei']}", T.FS_BODY, bold=True,
                  color=T.TEXT if d["joutai"] == "TRANSIT" else T.SUB),
            C.label_value("出発元", f"法人{d['moto_houjin_cd']} {d['moto_houjin_mei']}　{d['moto_kyoten_cd']} {d['moto_kyoten_mei']}"),
            C.label_value("行き先", saki_txt),
            C.label_value("出発／到着", f"{self.dt(d['shuppatsu_nichiji'])} ／ {self.dt(d['touchaku_nichiji'])}"),
        ]
        if d.get("aite_denpyou_no"):
            lines.append(C.label_value("便番号" if d["shubetsu"] == "IDOU" else "相手伝票番号（参照）", d["aite_denpyou_no"]))
        lines.append(C.section_title("ロット", size=T.FS_BODY + 1))
        n_head = len(lines)
        for x in d["lots"]:
            row = [ft.Row([no_ctrl(x["genpinhyo_no"]), ft.Container(expand=True),
                           C.txt(f"{C.fmt_qty(x['suuryou'])} {x['tani']}", T.FS_BODY)],
                          vertical_alignment=ft.CrossAxisAlignment.END),
                   C.txt(f"{item_text(x)}　{x['hinmoku_mei']}", T.FS_SMALL, color=T.SUB)]
            if x.get("ukeire"):
                uk = x["ukeire"]
                row.append(ft.Row([C.txt("⇔", T.FS_BODY, color=T.PRIMARY), no_ctrl(uk["genpinhyo_no"]),
                                   C.txt(f"法人{uk['houjin_cd']} {item_text(uk)}", T.FS_SMALL, color=T.SUB)],
                                  spacing=6, vertical_alignment=ft.CrossAxisAlignment.END, wrap=True))
                tanka = self.tanka_row(uk, len(lines) - n_head)
                if tanka is not None:
                    row.append(tanka)
            lines.append(ft.Container(ft.Column(row, spacing=2), border=T.border_bottom(),
                                      padding=ft.Padding.only(bottom=6)))
        if self.error is not None:
            lines.append(C.error_to_panel(self.error))
        acts: list[ft.Control] = []
        if ok:
            acts.append(C.primary_button("到着を登録" if d["shubetsu"] == "IDOU" else "受入を登録", self.receive,
                                         key="btn_receive"))
        elif why:
            acts.append(C.status_line(why, "info", size=T.FS_SUB))
        uk_nos = [x["ukeire"]["genpinhyo_no"] for x in d["lots"] if x.get("ukeire")]
        tno = uk_nos[0] if uk_nos else (d["lots"][0]["genpinhyo_no"] if d["lots"] else None)
        if tno:
            acts.append(C.outline_button("トレース照会", lambda: self.ctx.navigate("/trace", genpinhyo_no=tno),
                                         key="btn_to_trace"))
        tsb = self.torikeshi_shubetsu(d) if self.can_torikeshi else None
        if tsb:   # この伝票を選んだ状態で取消を開く（取り消せるかは開いた先で確かめる）
            acts.append(C.outline_button("取消", lambda: self.open_torikeshi(tsb, d["denpyou_no"]), icon=ft.Icons.UNDO,
                                         key="btn_to_torikeshi"))
        if fiori:
            # Object page：見出し（伝票番号・区分・状態の札・要点。右にトレース照会）、セクション「ロット」、
            # 到着・受入の登録はフッター（登録できないときは理由をセクションの上に）
            jk = {"TRANSIT": "primary", "PREP": "warn"}.get(d["joutai"], "neutral")
            attrs = [("出発元", f"法人{d['moto_houjin_cd']} {d['moto_houjin_mei']}　{d['moto_kyoten_cd']} {d['moto_kyoten_mei']}"),
                     ("行き先", saki_txt),
                     ("出発／到着", f"{self.dt(d['shuppatsu_nichiji'])} ／ {self.dt(d['touchaku_nichiji'])}")]
            if d.get("aite_denpyou_no"):
                attrs.append(("便番号" if d["shubetsu"] == "IDOU" else "相手伝票番号（参照）", d["aite_denpyou_no"]))
            header = C.object_header(C.txt(d["denpyou_no"], T.FS_H1, bold=True, key="detail_denpyou_no"),
                                     sub=d["kubun_mei"], tags=[C.badge(d["joutai_mei"], jk)], attrs=attrs,
                                     actions=[a for a in acts if getattr(a, "key", None) in ("btn_to_trace", "btn_to_torikeshi")])
            body: list[ft.Control] = [a for a in acts if getattr(a, "key", None) not in ("btn_receive", "btn_to_trace",
                                                                                         "btn_to_torikeshi")]
            body.append(C.obj_section("ロット", lines[n_head:n_head + len(d["lots"])], count=len(d["lots"])))
            if self.error is not None:
                body.append(C.error_to_panel(self.error))
            recv = [a for a in acts if getattr(a, "key", None) == "btn_receive"]
            return C.column_page(ft.Column(body, spacing=14, tight=True), header=header,
                                 footer=C.footer_bar(recv) if recv else None)
        return ft.Column([ft.Column(lines, spacing=10, scroll=ft.ScrollMode.AUTO, expand=True),
                          ft.Column(acts, spacing=T.GAP)], spacing=12, expand=True)

    def draw_new(self) -> ft.Control:
        u = self.user
        # 描き直しても同じ欄を使い続ける（区分・行き先の行を押した直後の読取を落とさない。DESIGN_NOTES 275）
        self.scan = C.scan_field(self, "tsumi_scan", "積む現品票をスキャン", self.on_scan, candidates=self.tsumi_kouho)
        kubun_rows = [C.list_row(lbl, subtitle=KUBUN_IMI.get(k), selected=k == self.n_kubun,
                                 on_click=(lambda k=k: self.set_n_kubun(k)), key=f"n_kubun_{k}") for k, lbl, _ in KUBUN_NEW]
        saki_lbl = dict((k, s) for k, _, s in KUBUN_NEW)[self.n_kubun]
        saki_rows = [C.list_row(f"{x['cd']}　{x['mei']}", subtitle=x.get("sub") or None, selected=x["cd"] == self.n_ikisaki,
                                on_click=(lambda c=x["cd"]: self.set_ikisaki(c)), key=f"n_saki_{x['cd']}")
                     for x in self.n_kouho] or [C.empty_state("行き先の候補がありません")]
        left = self.panel(ft.Column([
            C.txt("① 区分", T.FS_SUB, color=T.SUB, bold=True), ft.Column(kubun_rows, spacing=0),
            ft.Container(height=6),
            C.txt(f"② 行き先（{saki_lbl}）", T.FS_SUB, color=T.SUB, bold=True), ft.Column(saki_rows, spacing=0),
            ft.Container(height=6),
            C.txt("便番号" if self.n_kubun in ("HOUJINNAI", "GAICHUU_SHIKYUU") else "相手伝票番号", T.FS_SUB,
                  color=T.SUB, bold=True),
            self.aite,
        ], spacing=6, scroll=ft.ScrollMode.AUTO), width=290 if self.narrow else 360, padding=ft.Padding.all(14))
        lot_rows = []
        for x in self.n_lots:
            lot = x["lot"]
            below = None
            if x["errors"]:
                below = C.txt(x["errors"][0]["message"], T.FS_SMALL, color=T.RED)
            elif x.get("chuui"):
                below = C.txt("、".join(x["chuui"]), T.FS_SMALL, color=T.ORANGE)
            lot_rows.append(C.list_row(
                no_ctrl(lot["genpinhyo_no"], T.FS_H2, T.FS_SUB),
                leading=C.state_icon("ng" if x["errors"] else "ok"),
                subtitle=f"{item_text(lot)}　{lot['hinmoku_mei']}　{C.fmt_qty(lot['suuryou'])} {lot['tani']}　"
                         f"{codes.label('BUTSURI_JOUTAI_KBN', lot['butsuri_joutai_kbn'])}",
                below=below,
                trailing=C.icon_button(ft.Icons.CLOSE, (lambda n=lot["genpinhyo_no"]: self.remove_lot(n)), tooltip="外す",
                                       key=f"rm_{lot['genpinhyo_no']}"),
                key=f"tsumi_{lot['genpinhyo_no']}"))
        ok = bool(self.n_ikisaki and self.n_lots and not any(x["errors"] for x in self.n_lots))
        saki = next((x for x in self.n_kouho if x["cd"] == self.n_ikisaki), None)
        summary = (f"{dict((k, l) for k, l, _ in KUBUN_NEW)[self.n_kubun]}　{u['kyoten_cd']} → "
                   f"{(saki['cd'] + ' ' + saki['mei']) if saki else '（行き先を選んでください）'}　{len(self.n_lots)}ロット")
        if C.is_fiori():
            # 新規の Object page を2列に：左＝① 区分・② 行き先・便番号のセクション、右＝③ 積むロット（見出しに出す拠点、
            # スキャンと積んだロット）、やめる・出発を登録はフッター
            begin = C.column_page(ft.Column([
                C.obj_section("① 区分", ft.Column(kubun_rows, spacing=0)),
                C.obj_section(f"② 行き先（{saki_lbl}）", ft.Column(saki_rows, spacing=0)),
                C.obj_section("便番号" if self.n_kubun in ("HOUJINNAI", "GAICHUU_SHIKYUU") else "相手伝票番号", self.aite),
            ], spacing=24, tight=True))
            mid = C.column_page(
                ft.Column([self.scan.control,
                           *([C.error_to_panel(self.n_error)] if self.n_error is not None else []),
                           ft.Container(ft.Column(lot_rows or [C.empty_state("ロットを積んでください")], spacing=0,
                                                  scroll=ft.ScrollMode.AUTO), expand=True),
                           C.txt(summary, T.FS_BODY, key="new_summary")], spacing=10, expand=True),
                header=C.object_header("③ 積むロット", sub=f"出す拠点 {u['kyoten_cd']} {u['kyoten_mei']}"),
                footer=C.footer_bar([C.outline_button("やめる", self.back_to_list, width=140, key="btn_cancel_new"),
                                     C.primary_button("出発を登録", self.shuppatsu, disabled=not ok, width=240,
                                                      key="btn_shuppatsu")]),
                scroll=False)
            return C.fcl(begin, mid, ratio=(4, 6))
        right = self.panel(ft.Column([
            ft.Row([C.txt("③ 積むロット", T.FS_H2 - 2, bold=True), ft.Container(expand=True),
                    C.txt(f"出す拠点 {u['kyoten_cd']} {u['kyoten_mei']}", T.FS_SUB, color=T.SUB)],
                   vertical_alignment=ft.CrossAxisAlignment.END),
            self.scan.control,
            *([C.error_to_panel(self.n_error)] if self.n_error is not None else []),
            ft.Container(ft.Column(lot_rows or [C.empty_state("ロットを積んでください")], spacing=0,
                                   scroll=ft.ScrollMode.AUTO), expand=True),
            C.txt(summary, T.FS_BODY, key="new_summary"),
            ft.Row([C.outline_button("やめる", self.back_to_list, width=140, key="btn_cancel_new"),
                    C.primary_button("出発を登録", self.shuppatsu, disabled=not ok, expand=True, key="btn_shuppatsu")],
                   spacing=T.GAP),
        ], spacing=10, expand=True), expand=True, padding=ft.Padding.all(14))
        return ft.Row([left, right], spacing=12, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    def draw_result(self) -> ft.Control:
        r = self.result
        out: list[ft.Control] = []
        acts: list[ft.Control] = []
        if r["kind"] == "shuppatsu":
            out.append(C.status_line(f"出発を登録しました。{len(r['lots'])}ロットは"
                                     f"{'出荷済' if r['kubun'] in ('HOUJINKAN', 'YUUSHOU_SHIKYUU', 'KOKYAKU') else '輸送中'}です。",
                                     "ok", size=T.FS_H2))
            out.append(C.label_value("伝票番号", "、".join(r["denpyou_nos"]), size=T.FS_H2, bold=True))
            for x in r["lots"]:
                out.append(C.list_row(no_ctrl(x["genpinhyo_no"], T.FS_H2, T.FS_SUB),
                                      subtitle=f"{item_text(x)}　{x['hinmoku_mei']}　{x['shozai_kyoten_cd']}",
                                      trailing=codes.label("BUTSURI_JOUTAI_KBN", x["butsuri_joutai_kbn"])))
            acts.append(C.outline_button("続けて登録", self.open_new, key="btn_again"))
        elif r["taiou"]:
            out.append(C.status_line("受入を登録しました。新しい現品票を発行しました。", "ok", size=T.FS_H2))
            t0 = r["taiou"][0]
            out.append(C.txt("新しい現品票", T.FS_SUB, color=T.SUB))
            out.append(C.genpin_no(t0["ukeire_genpinhyo_no"], 32, key="result_new_no"))
            tbl = C.Table([("出荷側の現品票", 3), ("品目", 2), ("", 40, "center"), ("受入側の新しい現品票", 3), ("品目", 2),
                           ("数量", 2, "right")], scroll=False)
            tbl.set_rows([[no_ctrl(t["shukka_genpinhyo_no"]), f"{t['shukka_itm_cd']} {t['shukka_sub1'] or ''}".strip(),
                           C.txt("⇔", T.FS_H2, color=T.PRIMARY),
                           no_ctrl(t["ukeire_genpinhyo_no"]), f"法人{t['houjin_cd']} {item_text(t)}",
                           f"{C.fmt_qty(t['suuryou'])} {t['tani']}"] for t in r["taiou"]])
            out.append(C.label_value("受入番号", "、".join(t["ukeire_no"] for t in r["taiou"])))
            out.append(tbl.control)
            acts.append(C.primary_button("トレース照会で見る",
                                         lambda: self.ctx.navigate("/trace", genpinhyo_no=t0["ukeire_genpinhyo_no"]),
                                         key="btn_result_trace"))
        else:
            out.append(C.status_line("到着を登録しました。", "ok", size=T.FS_H2))
            for x in r["lots"]:
                out.append(C.list_row(no_ctrl(x["genpinhyo_no"], T.FS_H2, T.FS_SUB),
                                      subtitle=f"{item_text(x)}　{x['hinmoku_mei']}　{x['shozai_kyoten_cd']}",
                                      trailing=codes.label("BUTSURI_JOUTAI_KBN", x["butsuri_joutai_kbn"])))
        acts.append(C.outline_button("一覧へ戻る", self.back_to_list, key="btn_back"))
        if C.is_fiori():   # 結果のページ：中身は1列、操作はフッター（強調ボタンが右端になるよう逆順）
            return C.fcl(C.column_page(ft.Column(out, spacing=12, tight=True), padding=24,
                                       footer=C.footer_bar(list(reversed(acts)))))
        return self.panel(ft.Row([
            ft.Container(ft.Column(out, spacing=12, scroll=ft.ScrollMode.AUTO), expand=True,
                         padding=ft.Padding.symmetric(horizontal=28, vertical=24)),
            ft.Container(ft.Column(acts, spacing=T.GAP), width=280, padding=ft.Padding.all(16), border=T.border_left()),
        ], spacing=0, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH), expand=True)


async def build(ctx, params: dict) -> ft.Control:
    params = params or {}
    s = IdouShukkaUkeire(ctx, params)
    await s.load()
    if params.get("tsumu"):   # ?tsumu=現品票番号&saki=行き先の拠点コード（工程実績入力の「移動を登録」）
        await s.start_from_lot(params["tsumu"], params.get("saki"), params.get("kubun_new"))
    elif params.get("torikeshi"):   # ?torikeshi=SHUKKA|UKEIRE|SHUPPATSU|TOUCHAKU|1[&tk_no=番号]（倉庫・伝票の詳細から）
        tk = params["torikeshi"]
        await s.open_torikeshi(tk if tk in IDOU_SHUBETSU else None, params.get("tk_no"))
    s.draw()
    return s.root
