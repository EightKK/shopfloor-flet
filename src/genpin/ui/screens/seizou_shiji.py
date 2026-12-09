"""製造指示（Web 画面）：製造指示の一覧・登録・詳細（変更・打切り・取消、紐づいたロットと工程別の仕掛）（DESIGN_NOTES 161〜）。

一覧：優先度（急ぎ→通常→低）、納期の早い順。絞り込みは製造拠点・状態（既定は未完了）・警告のみ。行を押すと詳細（標準・SmartHR風・
  SmartCraft風は全幅のページ、SAP Fiori風は一覧と詳細の2列）。進み具合・警告（納期遅れ・遅れ見込み・着手遅れ）はロットから毎回数える。
  着手＝発行と引継ぎで充てた数量（製造指示充当。DESIGN_NOTES 187・189）。
登録：製品BOP・発行する品目・製造拠点・数量・納期・優先度。受注の画面の「製造指示を作る」から開くと（juchu・gyou）受注明細に紐づけ、
  品目・数量（不足の目安）・納期を初期値に入れる。
詳細の「現品票を発行」で現品票発行の画面をこの指示を選んだ状態で開く（shiji）。詳細の「引き継げる在庫」の「引き継ぐ」で、
  工程実績入力をそのロットとこの指示を選んだ状態で開く（no・shiji。DESIGN_NOTES 188）。
参照は製造指示の参照（kengen.SEIZOU_SHIJI_SANSHOU）。登録・変更・打切り・取消は製造指示の登録（SEIZOU_SHIJI_TOUROKU）のときだけ出す。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

import flet as ft

from genpin.schema.codes import label
from genpin.services import kengen, master, seizou_shiji
from genpin.services.kengen import kengen_ari

from .. import components as C
from .. import theme as T

ROUTE = "/seizou-shiji"
TITLE = "製造指示"
GROUP = "実行"
ORDER = 5
ICON = ft.Icons.ASSIGNMENT_OUTLINED
FIORI_SURFACE = True   # SAP Fiori風では自分で面を持つ（C.fiori_page＋C.fcl）
KENGEN = kengen.SEIZOU_SHIJI_SANSHOU

JOUTAI = [("OPEN", "未完了"), ("DONE", "完了"), ("CLOSED", "打切り"), ("CANCELLED", "取消")]
KEIKOKU_MEI = {"SEIZOU_NOUKI_OKURE": "納期遅れ", "SEIZOU_OKURE_MIKOMI": "遅れ見込み", "SEIZOU_HAKKOU_OKURE": "着手遅れ",
               "SEIZOU_RYOUHIN_NASHI": "良品なし"}
SHINCHOKU_KIND = {"KANRYOU": "ok", "MI_HAKKOU": "neutral", "UCHIKIRI": "neutral", "TORIKESHI": "neutral",
                  "RYOUHIN_NASHI": "warn"}
YUUSENDO = [("HIGH", "急ぎ"), ("NORMAL", "通常"), ("LOW", "低")]
BUTSURI = {"WIP": "仕掛中", "TRANSIT": "輸送中", "STOCK": "在庫"}


def _d(v) -> Decimal:
    try:
        return Decimal(str(v).replace(",", "").strip()) if str(v if v is not None else "").strip() else Decimal(0)
    except InvalidOperation:
        return Decimal(-1)


def _plain(v) -> str:
    if v is None or v == "":
        return ""
    return format(Decimal(str(v)).normalize(), "f")


def _hin(r: dict, pre: str = "") -> str:
    return f"{r.get(pre + 'itm_cd') or ''} {r.get(pre + 'sub1') or ''}".strip()


def _okure(keikoku: list) -> bool:
    return any(k["code"] == "SEIZOU_NOUKI_OKURE" for k in keikoku or [])


def keikoku_badges(keikoku: list) -> list[ft.Control]:
    """警告の小札（橙。同じ種類は1つ）。"""
    return [C.badge(KEIKOKU_MEI.get(c, c), "warn") for c in dict.fromkeys(k["code"] for k in keikoku or [])]


def shinchoku_badge(code: str) -> ft.Control:
    return C.badge(label("SEIZOU_SHINCHOKU", code), SHINCHOKU_KIND.get(code, "primary"))


def lot_badges(x: dict) -> list[ft.Control]:
    """ロットの充て方の小札：発行・引継ぎ（この指示に充てた）、引継ぎ済（次の製品へ引き継いで指示から外れた）。"""
    out = []
    if x.get("juutou_kbn") == "HAKKOU":
        out.append(C.badge("発行", "primary"))
    elif x.get("juutou_kbn") == "HIKITSUGI":
        out.append(C.badge("引継ぎ", "primary"))
    if not x.get("genzai", True):
        out.append(C.badge("引継ぎ済", "neutral"))
    return out


def yuusendo_badge(kbn: str | None) -> list[ft.Control]:
    """急ぎ・低のときだけ小札（通常は出さない）。急ぎは主操作色、低は灰。"""
    if kbn == "HIGH":
        return [C.badge("急ぎ", "primary")]
    if kbn == "LOW":
        return [C.badge("低", "neutral")]
    return []


def _ryou(v: list[dict]) -> str:
    return "・".join(f"{C.fmt_qty(q['suuryou'])} {q['tani']}" for q in v)


def _kansei(r: dict) -> str:
    """良品の完成（指示数量との過不足は単位が同じときだけ。DESIGN_NOTES 218）。"""
    if not r["kansei"]:
        return ""
    s = f"完成 {_ryou(r['kansei'])}"
    k = r.get("kabusoku")
    if k:
        s += f"（指示より {C.fmt_qty(abs(k))} {'多い' if k > 0 else '少ない'}）"
    return s


def _uchiwake(r: dict) -> str:
    """進み具合：良品の完成、今の仕掛・輸送・在庫、処置待ちの不良、廃棄。"""
    parts = [_kansei(r)] if r["kansei"] else []
    for k, n in (("SHIKAKARI", "仕掛"), ("YUSOU", "輸送"), ("ZAIKO", "在庫")):
        u = r["uchiwake"][k]
        if u["lot_suu"]:
            parts.append(f"{n} {u['lot_suu']}ロット " + _ryou(u["suuryou"]))
    if r["furyou"]["lot_suu"]:
        parts.append(f"処置待ちの不良 {r['furyou']['lot_suu']}ロット " + _ryou(r["furyou"]["suuryou"]))
    if r["haiki"]:
        parts.append("廃棄 " + _ryou(r["haiki"]))
    return "　".join(parts) or "—"


def _ichiran_sub(r: dict) -> str:
    """一覧の数量の下の1行：未着手 → 仕掛・不良 → 完成・廃棄 の順に、いま見るべきもの。"""
    if r["mi_chakushu_suu"] > 0:
        return f"未着手 {C.fmt_qty(r['mi_chakushu_suu'])}"
    if r["mikanryou_lot_suu"] or r["furyou"]["lot_suu"]:
        return "・".join(([f"仕掛 {r['mikanryou_lot_suu']} ロット"] if r["mikanryou_lot_suu"] else [])
                        + ([f"不良 {r['furyou']['lot_suu']} ロット"] if r["furyou"]["lot_suu"] else []))
    return "・".join(x for x in (_kansei(r), "廃棄 " + _ryou(r["haiki"]) if r["haiki"] else "") if x) or "—"


class SeizouShiji:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.u = ctx.user
        self.root = ft.Container(expand=True)
        self.touroku = not ctx.kengen_mode or kengen_ari(self.u.get("kengen"), kengen.SEIZOU_SHIJI_TOUROKU)
        self.f = {"kyoten": None, "joutai": "OPEN", "keikoku": False}
        self.rows: list[dict] = []
        self.sel: str | None = params.get("no") or None
        self.d: dict | None = None
        self.new: dict | None = None
        self.err = None
        self.last: dict | None = None
        self.kyotens: list[dict] = []
        self.bops: list[dict] | None = None
        self.juchu_param = (params.get("juchu"), params.get("gyou")) if params.get("juchu") and params.get("gyou") else None

    async def guarded(self, fn, on_error=None):
        return await C.run_guarded(self.ctx, fn, on_error=on_error)

    def can(self, route: str) -> bool:
        m = next((x for x in getattr(self.ctx, "screens", None) or [] if getattr(x, "ROUTE", None) == route), None)
        return m is not None and self.ctx.can_open(m)

    # ================================================================ 読み込み
    async def ichiran(self):
        f = self.f
        self.rows = await seizou_shiji.ichiran(self.db, houjin_cd=self.u.get("houjin_cd"), kyoten_cd=f["kyoten"],
                                               joutai_kbn=f["joutai"], keikoku_nomi=f["keikoku"])

    async def load(self):
        if not self.kyotens:
            self.kyotens = [k for k in await master.kyoten_list(self.db, self.u.get("houjin_cd")) if k["kyoten_kbn"] != "SUBCON"]
        await self.ichiran()
        if self.sel:
            self.d = await self.guarded(lambda: seizou_shiji.shousai(self.db, self.sel))
            if self.d is None:
                self.sel = None
        self.ctx.log("seizou-shiji", {"rows": len(self.rows), "sel": self.sel, "f": self.f,
                                      "keikoku": sum(1 for r in self.rows if r["keikoku"])})

    async def reload(self):
        await self.guarded(self.load)
        self.draw()

    # ================================================================ 絞り込み
    def pick_filter(self, name: str):
        if name == "kyoten":
            items = [{"value": k["kyoten_cd"], "label": f"{k['kyoten_cd']} {k['kyoten_mei']}"} for k in self.kyotens]
            title = "製造拠点"
        elif name == "joutai":
            items = [{"value": c, "label": n} for c, n in JOUTAI]
            title = "状態"
        else:
            items = [{"value": "1", "label": "警告のあるものだけ"}]
            title = "警告"
        items = [{"value": "", "label": "すべて"}] + items

        async def chosen(v):
            self.f[name] = (v == "1") if name == "keikoku" else (v or None)
            await self.reload()

        C.choice_dialog(self.ctx, title, items, chosen)

    async def clear_filter(self):
        self.f = {"kyoten": None, "joutai": "OPEN", "keikoku": False}
        await self.reload()

    def filter_bar(self) -> ft.Control:
        vals = {"kyoten": self.f["kyoten"], "joutai": dict(JOUTAI).get(self.f["joutai"]) if self.f["joutai"] else "すべて",
                "keikoku": "警告のあるものだけ" if self.f["keikoku"] else None}
        names = {"kyoten": "製造拠点", "joutai": "状態", "keikoku": "警告"}
        fields = [{"key": k, "label": n, "value": vals[k], "active": self.f[k] not in (None, False, "OPEN"),
                   "on_click": lambda kk=k: self.pick_filter(kk)} for k, n in names.items()]
        return C.filter_bar(fields, on_clear=self.clear_filter,
                            clear_disabled=self.f == {"kyoten": None, "joutai": "OPEN", "keikoku": False})

    # ================================================================ 一覧・詳細の操作
    async def open(self, no: str):
        self.sel, self.new, self.err, self.last = no, None, None, None
        self.d = await self.guarded(lambda: seizou_shiji.shousai(self.db, no))
        if self.d:
            self.ctx.log("seizou-shiji-shousai", {"no": no, "shinchoku": self.d["shinchoku"], "lots": len(self.d["lots"]),
                                                  "keikoku": [k["code"] for k in self.d["keikoku"]]})
        self.draw()

    async def back(self):
        self.sel, self.d, self.new, self.err, self.last = None, None, None, None, None
        await self.reload()

    async def after(self, d: dict, text: str):
        self.d, self.sel, self.err, self.last = d, d["seizou_shiji_no"], None, {"kind": "ok", "text": text}
        await self.guarded(self.ichiran)
        self.draw()

    async def on_err(self, ge):
        self.err = ge
        self.ctx.log("seizou-shiji-error", ge.code)
        self.draw()

    def to_hakkou(self):
        self.ctx.navigate("/genpinhyo-hakkou", shiji=self.sel)

    def to_hikitsugi(self, genpinhyo_no: str):
        self.ctx.navigate("/koutei-jisseki", no=genpinhyo_no, shiji=self.sel)

    def to_kousei(self):
        self.ctx.navigate("/kousei", bop=self.d["seihin_bop_id"])

    def links(self) -> list[ft.Control]:
        """詳細の画面間リンク（受注・製品構成）。"""
        d = self.d
        out: list[ft.Control] = []
        if d["juchu_no"] and self.can("/juchu"):
            out.append(C.button(f"受注 {d['juchu_no']} を開く", self.to_juchu, kind="text", icon=ft.Icons.RECEIPT_LONG_OUTLINED,
                                key="btn_to_juchu"))
        if self.can("/kousei"):
            out.append(C.button("製品構成で開く", self.to_kousei, kind="text", icon=ft.Icons.ACCOUNT_TREE_OUTLINED,
                                key="btn_to_kousei"))
        return out

    def to_juchu(self):
        self.ctx.navigate("/juchu", no=self.d["juchu_no"])

    def _dialog(self, title: str, body: list[ft.Control], ok_text: str, on_ok, *, danger: bool = False):
        err = ft.Container()

        async def on_e(ge):
            err.content = C.error_to_panel(ge)
            try:
                err.update()
            except Exception:  # noqa: BLE001
                pass
            self.ctx.log("seizou-shiji-error", ge.code)

        async def ok():
            r = await C.run_guarded(self.ctx, on_ok, on_error=on_e)
            if r:
                C.close_dialog(self.ctx)
                await self.after(r[0], r[1])

        dlg = ft.AlertDialog(
            modal=True, title=C.txt(title, T.FS_H2, bold=True),
            content=ft.Container(ft.Column(body + [err], spacing=12, tight=True), width=600),
            actions=[C.outline_button("やめる", lambda: C.close_dialog(self.ctx), width=140, key="dlg_cancel"),
                     C.button(ok_text, ok, kind="danger" if danger else "primary", width=180, height=T.BTN_H, key="dlg_ok")],
            actions_alignment=ft.MainAxisAlignment.END, shape=ft.RoundedRectangleBorder(radius=T.RADIUS_CARD),
            bgcolor=T.SURFACE)
        self.ctx.page.show_dialog(dlg)
        return dlg

    async def henkou_dialog(self):
        d = self.d
        # 未着手の指示は、同じ製品の別の承認済の版へ付け替えられる（DESIGN_NOTES 219）
        hans = await C.run_guarded(self.ctx, lambda: seizou_shiji.han_tsukekae_kouho(self.db, d["seizou_shiji_no"])) or []
        v = {"q": _plain(d["shiji_suuryou"]), "n": d["nouki_bi"], "y": d["yuusendo_kbn"], "b": d["bikou"] or "",
             "bop": d["seihin_bop_id"]}
        orig = dict(v)
        yslot = ft.Container()
        hslot = ft.Container()

        def draw_h():
            opts = [(d["seihin_bop_id"], d["bop_han"])] + [(h["seihin_bop_id"], h["han"]) for h in hans]
            hslot.content = ft.Row([C.button(f"版{han}", (lambda i=i: set_h(i)), selected=v["bop"] == i, width=100,
                                             key=f"hk_han_{han}") for i, han in opts], spacing=8, wrap=True)
            try:
                hslot.update()
            except Exception:  # noqa: BLE001
                pass

        def set_h(i):
            v["bop"] = i
            draw_h()

        draw_h()

        def draw_y():
            yslot.content = ft.Row([C.button(n, (lambda c=c: set_y(c)), selected=v["y"] == c, width=100, key=f"hk_y_{c}")
                                    for c, n in YUUSENDO], spacing=8)
            try:
                yslot.update()
            except Exception:  # noqa: BLE001
                pass

        def set_y(c):
            v["y"] = c
            draw_y()

        draw_y()

        async def run():
            kw: dict = {}
            if v["q"].strip() != orig["q"]:
                kw["suuryou"] = v["q"].strip()
            if v["n"].strip() != orig["n"]:
                kw["nouki_bi"] = v["n"].strip()
            if v["y"] != orig["y"]:
                kw["yuusendo"] = v["y"]
            if v["b"].strip() != orig["b"].strip():
                kw["bikou"] = v["b"].strip() or None
            if v["bop"] != orig["bop"]:
                kw["seihin_bop_id"] = v["bop"]
            if not kw:
                return (d, "変更はありません")
            r = await seizou_shiji.henkou(self.db, self.u["user_cd"], d["seizou_shiji_no"], **kw)
            self.ctx.log("seizou-shiji-henkou", {"no": d["seizou_shiji_no"], "kw": list(kw), "joutai": r["joutai_kbn"]})
            return (r, f"{d['seizou_shiji_no']} を直しました")

        self._dialog("製造指示を直す", [
            C.txt(f"{d['seizou_shiji_no']}　{_hin(d)}　発行・引継ぎ {C.fmt_qty(d['chakushu_suu'])} {d['tani']}", T.FS_SUB,
                  color=T.SUB),
            ft.Row([C.label_value("指示数量", ft.Row([C.text_input(v["q"], hint="数量", width=150, keyboard=ft.KeyboardType.NUMBER,
                                                                   key="hk_suuryou", on_change=lambda s: v.__setitem__("q", s)),
                                                      C.txt(d["tani"], T.FS_SUB, color=T.SUB)], spacing=6, tight=True)),
                    C.label_value("納期", C.text_input(v["n"], hint="YYYY-MM-DD", width=190, key="hk_nouki",
                                                     on_change=lambda s: v.__setitem__("n", s)))],
                   spacing=16, wrap=True, run_spacing=10),
            C.label_value("優先度", yslot),
            *([C.label_value("製品BOP の版", hslot)] if hans else []),
            C.label_value("備考", C.text_input(v["b"], hint="任意", width=420, key="hk_bikou",
                                             on_change=lambda s: v.__setitem__("b", s)))], "直す", run)

    def uchikiri_dialog(self):
        d = self.d
        v = {"r": ""}

        async def run():
            r = await seizou_shiji.uchikiri(self.db, self.u["user_cd"], d["seizou_shiji_no"], riyuu=v["r"])
            self.ctx.log("seizou-shiji-uchikiri", {"no": d["seizou_shiji_no"]})
            return (r, f"{d['seizou_shiji_no']} を打ち切りました")

        msg = (f"未着手 {C.fmt_qty(d['mi_chakushu_suu'])} {d['tani']} に着手しないで終えます。紐づいたロットはそのまま作れます。"
               if d["mi_chakushu_suu"] > 0 else "この指示を終えます。紐づいたロットはそのまま作れます。")
        self._dialog("打切り", [
            C.txt(msg, T.FS_BODY),
            C.label_value("理由", C.text_input("", hint="例：受注の取消", width=480, key="uk_riyuu",
                                             on_change=lambda s: v.__setitem__("r", s)))], "打ち切る", run)

    def torikeshi_dialog(self):
        d = self.d

        async def run():
            r = await seizou_shiji.torikeshi(self.db, self.u["user_cd"], d["seizou_shiji_no"])
            self.ctx.log("seizou-shiji-torikeshi", {"no": d["seizou_shiji_no"]})
            return (r, f"{d['seizou_shiji_no']} を取り消しました")

        self._dialog("取消", [C.txt(f"{d['seizou_shiji_no']} を取り消します。", T.FS_BODY)], "取り消す", run, danger=True)

    # ================================================================ 登録
    async def start_new(self, juchu: tuple | None = None):
        self.err, self.last = None, None
        if self.bops is None:
            self.bops = await seizou_shiji.bop_kouho(self.db, self.u.get("houjin_cd"))
        n = {"bop": None, "hin": None, "kyoten": None, "qty": "", "nouki": "", "y": "NORMAL", "gaibu": "", "bikou": "",
             "juchu": None}
        if juchu:
            jk = await self.guarded(lambda: seizou_shiji.juchu_kara(self.db, juchu[0], int(juchu[1])))
            if jk:
                n["juchu"] = jk
                n["nouki"] = jk["nouki_bi"]
                n["qty"] = _plain(jk["fusoku"]) if jk["fusoku"] > 0 else ""
                ids = {b["seihin_bop_id"] for b in jk["bop"]}
                bop = next((b for b in self.bops if b["seihin_bop_id"] in ids), None)
                if bop:
                    self.set_bop(n, bop)
                n["kyoten"] = jk["kyoten_cd"] if any(k["kyoten_cd"] == jk["kyoten_cd"] for k in self.kyotens) else n["kyoten"]
        self.new = n
        self.sel, self.d = None, None
        self.ctx.log("seizou-shiji-new", {"juchu": f"{juchu[0]}-{juchu[1]}" if juchu else None, "bops": len(self.bops),
                                          "bop": n["bop"]["seihin_bop_id"] if n["bop"] else None})
        self.draw()

    @staticmethod
    def set_bop(n: dict, bop: dict):
        n["bop"] = bop
        n["hin"] = bop["hinmoku"][0] if len(bop["hinmoku"]) == 1 else None
        n["kyoten"] = n["kyoten"] or bop["kitei_kyoten_cd"]

    def cancel_new(self):
        self.new, self.err = None, None
        self.draw()

    def choose_bop(self):
        jk = self.new.get("juchu")
        ids = {b["seihin_bop_id"] for b in jk["bop"]} if jk else None
        bops = [b for b in self.bops or [] if ids is None or b["seihin_bop_id"] in ids] or (self.bops or [])
        items = [{"value": b["seihin_bop_id"], "label": f"{_hin(b)}　{b['hinmoku_mei']}　版{b['han']}",
                  "sub": f"製造拠点 {b['kitei_kyoten_cd']}　発行する品目 " + "・".join(_hin(h) for h in b["hinmoku"])}
                 for b in bops]

        async def chosen(v):
            self.set_bop(self.new, next(b for b in bops if b["seihin_bop_id"] == v))
            self.draw()

        C.choice_dialog(self.ctx, "製品BOP（承認済）", items, chosen, height=420, empty_text="承認済の製品BOPがありません")

    def choose_hin(self):
        hin = self.new["bop"]["hinmoku"]
        items = [{"value": h["hinmoku_id"], "label": f"{_hin(h)}　{h['hinmoku_mei']}", "sub": h["kijun_tani"]} for h in hin]

        async def chosen(v):
            self.new["hin"] = next(h for h in hin if h["hinmoku_id"] == v)
            self.draw()

        C.choice_dialog(self.ctx, "発行する品目", items, chosen)

    def choose_kyoten(self):
        items = [{"value": k["kyoten_cd"], "label": f"{k['kyoten_cd']} {k['kyoten_mei']}"} for k in self.kyotens]

        async def chosen(v):
            self.new["kyoten"] = v
            self.draw()

        C.choice_dialog(self.ctx, "製造拠点", items, chosen)

    def set_y(self, c: str):
        self.new["y"] = c
        self.draw()

    def new_ok(self) -> bool:
        n = self.new or {}
        return bool(n.get("bop") and n.get("hin") and n.get("kyoten")) and _d(n.get("qty")) > 0 and \
            len((n.get("nouki") or "").strip()) >= 8

    def touroku_btn(self) -> ft.Control:
        return C.primary_button("登録する", self.do_touroku, width=220, disabled=not self.new_ok(), key="btn_touroku")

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
        jk = n.get("juchu")
        r = await self.guarded(lambda: seizou_shiji.touroku(
            self.db, self.u["user_cd"], seihin_bop_id=n["bop"]["seihin_bop_id"], hinmoku_id=n["hin"]["hinmoku_id"],
            suuryou=n["qty"].strip(), nouki_bi=n["nouki"].strip(), kyoten_cd=n["kyoten"], yuusendo=n["y"],
            juchu_no=jk["juchu_no"] if jk else None, gyou_no=jk["gyou_no"] if jk else None,
            gaibu_shiji_no=n["gaibu"].strip() or None, bikou=n["bikou"].strip() or None), on_error=self.on_err)
        if r:
            self.ctx.log("seizou-shiji-touroku", {"no": r["seizou_shiji_no"], "juchu": r["juchu_no"],
                                                  "keikoku": [k["code"] for k in r["keikoku"]]})
            self.ctx.notify(f"製造指示 {r['seizou_shiji_no']} を登録しました")
            self.new = None
            await self.after(r, f"製造指示 {r['seizou_shiji_no']} を登録しました")

    # ================================================================ 描画
    def draw(self):
        self.root.content = self.draw_fiori() if C.is_fiori() else (
            self.form_view() if self.new else (self.detail_view() if self.d else self.list_view()))
        try:
            self.root.update()
        except Exception:  # noqa: BLE001
            pass

    def status(self) -> list[ft.Control]:
        if self.err:
            return [C.error_to_panel(self.err)]
        if self.last:
            return [C.status_line(self.last["text"], self.last["kind"])]
        return []

    # ---------------------------------------------------------------- 一覧
    def list_actions(self, fiori: bool = False) -> list[ft.Control]:
        if not self.touroku:
            return []
        if fiori:
            return [C.button("新規", self.start_new, kind="text", icon=ft.Icons.ADD, height=T.BTN_H - 8, width=96, key="btn_new")]
        return [C.primary_button("新しい製造指示", self.start_new, icon=ft.Icons.ADD, height=T.BTN_H, width=220, key="btn_new")]

    def list_table(self, compact: bool) -> ft.Control:
        if compact:
            cols = [("製造指示・品目", 1), ("納期", 100)]
        else:
            cols = [("製造指示・品目", 5), ("納期", 104), ("発行・引継ぎ / 指示", 170, "right"), ("", 1), ("進み具合", 104),
                    ("警告", 3)]
        t = C.SelTable(cols, self.open, key="sl")
        rows = []
        for r in self.rows:
            okure = _okure(r["keikoku"])
            first: list[ft.Control] = [
                ft.Row([C.txt(r["seizou_shiji_no"], T.FS_BODY, bold=True, no_wrap=True), *yuusendo_badge(r["yuusendo_kbn"])],
                       spacing=6, tight=True),
                C.txt(f"{_hin(r, 'bop_')} 版{r['bop_han']}　{r['bop_hinmoku_mei']}", T.FS_SMALL, color=T.SUB, max_lines=1)]
            if compact:
                first.append(ft.Row([shinchoku_badge(r["shinchoku"]), *keikoku_badges(r["keikoku"])], spacing=4, wrap=True,
                                    run_spacing=4))
            nouki = C.txt(r["nouki_bi"], T.FS_SUB, bold=okure, color=T.ORANGE if okure else T.TEXT)
            row: list = [ft.Column(first, spacing=2, tight=True), nouki]
            if not compact:
                row += [ft.Column([C.txt(f"{C.fmt_qty(r['chakushu_suu'])} / {C.fmt_qty(r['shiji_suuryou'])} {r['tani']}", T.FS_SUB,
                                         bold=True),
                                   C.txt(_ichiran_sub(r), T.FS_SMALL, color=T.SUB, max_lines=1)],
                                  spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.END),
                        "", shinchoku_badge(r["shinchoku"]),
                        ft.Row(keikoku_badges(r["keikoku"]), spacing=4, wrap=True, run_spacing=4)]
            rows.append(row)
        t.set_rows(rows, [r["seizou_shiji_no"] for r in self.rows], self.sel, empty_text="条件に合う製造指示はありません")
        return t.control

    def list_view(self) -> ft.Control:
        n_kei = sum(1 for r in self.rows if r["keikoku"])
        head = ft.Row([C.txt(f"製造指示（{len(self.rows)}件）", T.FS_SUB, color=T.SUB, bold=True),
                       C.badge(f"警告 {n_kei}", "warn") if n_kei else ft.Container(), ft.Container(expand=True),
                       *self.list_actions()], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Column([self.filter_bar(), head, *self.status(), ft.Container(self.list_table(False), expand=True),
                          C.next_step("製造指示を押すと進み具合とロットが出ます" if self.rows else
                                      "「新しい製造指示」を押して、何をいつまでにいくつ作るかを登録します")],
                         spacing=10, expand=True)

    # ---------------------------------------------------------------- 詳細
    def header_actions(self) -> list[ft.Control]:
        d = self.d
        acts: list[ft.Control] = []
        if d["joutai_kbn"] == "OPEN" and d["mi_chakushu_suu"] > 0 and self.can("/genpinhyo-hakkou"):
            acts.append(C.primary_button("現品票を発行", self.to_hakkou, icon=ft.Icons.QR_CODE_2, height=T.BTN_H, width=220,
                                         key="btn_to_hakkou"))
        if not self.touroku or d["hozon_joutai_kbn"] in ("CLOSED", "CANCELLED"):
            return acts
        acts.append(C.outline_button("変更", self.henkou_dialog, key="btn_henkou", width=120))
        if d["hozon_joutai_kbn"] == "OPEN":
            acts.append(C.outline_button("打切り", self.uchikiri_dialog, key="btn_uchikiri", width=130))
            acts.append(C.button("取消", self.torikeshi_dialog, kind="danger", key="btn_torikeshi", width=120,
                                 disabled=bool(d["lots"])))
        return acts

    def attrs(self) -> list[tuple[str, str]]:
        d = self.d
        a = [("製品BOP", f"{_hin(d, 'bop_')} 版{d['bop_han']}"), ("発行する品目", f"{_hin(d)}　{d['hinmoku_mei']}"),
             ("製造拠点", f"{d['kyoten_cd']} {d['kyoten_mei']}"), ("納期", d["nouki_bi"]),
             ("指示数量", f"{C.fmt_qty(d['shiji_suuryou'])} {d['tani']}"),
             ("発行・引継ぎ", f"{C.fmt_qty(d['chakushu_suu'])} {d['tani']}"
                         + (f"（引継ぎ {C.fmt_qty(d['hikitsugi_suu'])}）" if d["hikitsugi_suu"] > 0 else "")),
             ("未着手", f"{C.fmt_qty(d['mi_chakushu_suu'])} {d['tani']}"),
             ("優先度", label("YUUSENDO_KBN", d["yuusendo_kbn"]))]
        if d["chakushu_kigen"]:
            a.append(("着手期限", d["chakushu_kigen"]))
        if d["mikomi_bi"]:
            a.append(("仕上がり見込み", d["mikomi_bi"]))
        if d["juchu_no"]:
            a.append(("受注", f"{d['juchu_no']}-{d['gyou_no']}"))
        if d["gaibu_shiji_no"]:
            a.append(("外部指示番号", d["gaibu_shiji_no"]))
        if d["kanryou_riyuu"]:
            a.append(("理由", d["kanryou_riyuu"]))
        if d["bikou"]:
            a.append(("備考", d["bikou"]))
        return a

    def tags(self) -> list[ft.Control]:
        d = self.d
        return [shinchoku_badge(d["shinchoku"]), *yuusendo_badge(d["yuusendo_kbn"]), *keikoku_badges(d["keikoku"])]

    def keikoku_panel(self) -> list[ft.Control]:
        kei = self.d["keikoku"]
        if not kei:
            return []
        return [C.message_panel("\n".join(k["message"] for k in kei), "WARN", title=f"警告 {len(kei)} 件")]

    def koutei_table(self) -> ft.Control:
        t = C.Table([("工程", 4), ("ロット", 80, "right"), ("数量", 3, "right")], scroll=False)
        t.set_rows([[C.txt(f"{b['step_no']}　{b['koutei_mei']}", T.FS_SUB, bold=True), str(b["lot_suu"]),
                     "・".join(f"{C.fmt_qty(q['suuryou'])} {q['tani']}" for q in b["suuryou"])]
                    for b in self.d["koutei_betsu"]], empty_text="工程の残る仕掛はありません")
        return t.control

    def lot_table(self) -> ft.Control:
        compact = C.is_fiori()
        cols = [("現品票・品目", 5), ("数量", 3, "right"), ("", 1), ("状態・工程", 4)] if compact else \
            [("現品票", 200), ("品目", 3), ("数量", 2, "right"), ("", 1), ("状態", 2), ("工程・所在", 4)]
        t = C.Table(cols, scroll=False)
        rows = []
        for x in self.d["lots"]:
            no = ft.Row([C.txt(x["genpinhyo_no"], T.FS_SUB, bold=True, no_wrap=True,
                               color=T.TEXT if x["suuryou"] > 0 and x["genzai"] else T.FAINT)]
                        + lot_badges(x), spacing=6, tight=True)
            st = BUTSURI.get(x["butsuri_joutai_kbn"], x["butsuri_joutai_kbn"]) if x["suuryou"] > 0 else "数量なし"
            if x["horyuu_flg"]:
                st += "・保留"
            if x["hinshitsu_joutai_kbn"] == "FAIL":
                st += "・不合格"
            kou = (f"{x['step_no']} {x['koutei_mei']}" if x["koutei_mei"] else "—") + f"　{x['shozai_kyoten_cd']}"
            q = C.txt(f"{C.fmt_qty(x['suuryou'])} {x['tani']}", T.FS_SUB)
            if compact:
                rows.append([ft.Column([no, C.txt(_hin(x), T.FS_SMALL, color=T.SUB)], spacing=0, tight=True), q, "",
                             ft.Column([C.txt(st, T.FS_SUB, color=T.ORANGE if x["mikanryou"] else T.TEXT),
                                        C.txt(kou, T.FS_SMALL, color=T.SUB, max_lines=1)], spacing=0, tight=True)])
            else:
                rows.append([no, C.txt(_hin(x), T.FS_SUB, max_lines=1), q, "",
                             C.txt(st, T.FS_SUB, color=T.PRIMARY_DARK if x["mikanryou"] else T.TEXT, bold=x["mikanryou"]),
                             C.txt(kou, T.FS_SUB, max_lines=1)])
        t.set_rows(rows, empty_text="紐づいたロットはありません（現品票の発行・引継ぎで紐づきます）")
        return t.control

    def hikitsugi_ok(self) -> bool:
        d = self.d
        return bool(d["hikitsugi_lots"]) and d["joutai_kbn"] == "OPEN" and self.can("/koutei-jisseki")

    def hikitsugi_table(self) -> ft.Control:
        """引き継げる在庫：この指示の残りに充てられる、次の製品が未定の中間品の在庫。「引き継ぐ」で工程実績入力へ。"""
        t = C.Table([("現品票・品目", 5), ("数量", 3, "right"), ("", 1), ("", 150)], scroll=False)
        rows = []
        for x in self.d["hikitsugi_lots"]:
            ok = x["tariru"] and not x["erabenai"]
            st = "保留" if x["horyuu_flg"] else ("不合格" if x["hinshitsu_joutai_kbn"] == "FAIL" else
                                                ("" if x["tariru"] else "未着手を超える"))
            rows.append([ft.Column([C.txt(x["genpinhyo_no"], T.FS_SUB, bold=True, no_wrap=True),
                                    C.txt(f"{_hin(x)}　{x['hinmoku_mei']}", T.FS_SMALL, color=T.SUB, max_lines=1)],
                                   spacing=0, tight=True),
                         ft.Column([C.txt(f"{C.fmt_qty(x['suuryou'])} {x['tani']}", T.FS_SUB)]
                                   + ([C.txt(st, T.FS_SMALL, color=T.ORANGE)] if st else []),
                                   spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.END), "",
                         C.button("引き継ぐ", (lambda no=x["genpinhyo_no"]: self.to_hikitsugi(no)), kind="primary" if ok else "outline",
                                  width=140, height=44, disabled=not ok, key=f"btn_hikitsugi_{x['genpinhyo_no']}")])
        t.set_rows(rows, empty_text="引き継げる在庫はありません")
        return t.control

    def next_hint(self) -> ft.Control:
        d = self.d
        if d["joutai_kbn"] == "OPEN" and d["mi_chakushu_suu"] > 0 and self.hikitsugi_ok():
            return C.next_step("在庫の中間品を「引き継ぐ」か、「現品票を発行」で残りに充てます")
        if d["joutai_kbn"] == "OPEN" and d["mi_chakushu_suu"] > 0:
            return C.next_step("「現品票を発行」で残りの数量の現品票を発行します")
        if d["shinchoku"] == "RYOUHIN_NASHI":
            return C.next_step("良品が出来ていません。「打切り」に理由を入れて閉じます")
        if d["joutai_kbn"] == "OPEN" and d["furyou"]["lot_suu"] and not d["mikanryou_lot_suu"]:
            return C.next_step("不合格のロットの処置（品質・訂正）を決めると、完了になるかを見直します")
        if d["joutai_kbn"] == "OPEN":
            return C.next_step("工程の実績が進むと、仕掛がなくなったところで完了になります")
        return C.next_step("一覧に戻ってほかの製造指示を選びます")

    def detail_view(self) -> ft.Control:
        d = self.d
        head = ft.Row([C.button("製造指示一覧", self.back, kind="text", icon=ft.Icons.ARROW_BACK, width=180, key="btn_back"),
                       C.txt(d["seizou_shiji_no"], T.FS_H2, bold=True, key="seizou_shiji_no"), *self.tags()],
                      spacing=12, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        ctrls: list[ft.Control] = [head, ft.Row([C.label_value(l, v, bold=True) for l, v in self.attrs()], spacing=32,
                                                wrap=True, run_spacing=10)]
        acts = self.header_actions()
        if acts:
            ctrls.append(ft.Row(acts, spacing=T.GAP, wrap=True, run_spacing=T.GAP))
        if self.links():
            ctrls.append(ft.Row(self.links(), spacing=8, wrap=True))
        ctrls += self.keikoku_panel() + self.status() + [self.next_hint()]
        ctrls += [C.section_title("進み具合", size=T.FS_H2 - 2), C.txt(_uchiwake(d), T.FS_SUB)]
        if self.hikitsugi_ok():
            ctrls += [C.section_title(f"引き継げる在庫（{len(d['hikitsugi_lots'])}）", size=T.FS_H2 - 2), self.hikitsugi_table()]
        ctrls += [C.section_title("工程別の仕掛", size=T.FS_H2 - 2), self.koutei_table(),
                  C.section_title(f"ロット（{len(d['lots'])}）", size=T.FS_H2 - 2), self.lot_table(), ft.Container(height=8)]
        return ft.Column(ctrls, spacing=12, scroll=ft.ScrollMode.AUTO, expand=True)

    # ---------------------------------------------------------------- 登録
    def form_parts(self) -> dict:
        n = self.new
        bop, hin = n["bop"], n["hin"]
        kmei = next((f"{k['kyoten_cd']} {k['kyoten_mei']}" for k in self.kyotens if k["kyoten_cd"] == n["kyoten"]), n["kyoten"])

        def setv(key):
            def f(v):
                n[key] = v
                self.refresh_touroku_btn()
            return f

        jk = n["juchu"]
        juchu: list[ft.Control] = []
        if jk:
            juchu = [C.label_value("受注から作る", f"{jk['juchu_no']}-{jk['gyou_no']}　{_hin(jk)}　{jk['hinmoku_mei']}", bold=True,
                                   sub=f"納期 {jk['nouki_bi']}　不足の目安 {C.fmt_qty(jk['fusoku'])} {jk['tani']}"
                                   + (f"　この行の製造指示 {len(jk['shiji'])} 件" if jk["shiji"] else ""))]
        sel = [ft.Row([C.button(f"{_hin(bop)} 版{bop['han']}" if bop else "製品BOPを選ぶ", self.choose_bop, selected=bool(bop),
                                sub=bop["hinmoku_mei"] if bop else "製品BOP", width=280, key="btn_bop"),
                       C.button(f"{_hin(hin)}　{hin['hinmoku_mei']}" if hin else "発行する品目を選ぶ", self.choose_hin,
                                selected=bool(hin), sub=hin["kijun_tani"] if hin else "発行する品目", width=280,
                                disabled=not bop, key="btn_hin"),
                       C.button(kmei or "製造拠点を選ぶ", self.choose_kyoten, selected=bool(n["kyoten"]), sub="製造拠点",
                                width=220, key="btn_kyoten")], spacing=T.GAP, wrap=True, run_spacing=T.GAP)]
        vals = [ft.Row([C.label_value("指示数量", ft.Row([C.text_input(n["qty"], hint="数量", width=150, key="in_qty",
                                                                     keyboard=ft.KeyboardType.NUMBER, on_change=setv("qty")),
                                                        C.txt(hin["kijun_tani"] if hin else "", T.FS_SUB, color=T.SUB)],
                                                       spacing=6, tight=True)),
                        C.label_value("納期", C.text_input(n["nouki"], hint="YYYY-MM-DD", width=190, key="in_nouki",
                                                         on_change=setv("nouki"))),
                        C.label_value("優先度", ft.Row([C.button(nm, (lambda c=c: self.set_y(c)), selected=n["y"] == c, width=96,
                                                                 key=f"btn_y_{c}") for c, nm in YUUSENDO], spacing=8))],
                       spacing=16, wrap=True, run_spacing=10),
                ft.Row([C.label_value("外部指示番号", C.text_input(n["gaibu"], hint="任意", width=240, key="in_gaibu",
                                                               on_change=setv("gaibu"))),
                        C.label_value("備考", C.text_input(n["bikou"], hint="任意", width=320, key="in_bikou",
                                                         on_change=setv("bikou")))], spacing=16, wrap=True, run_spacing=10)]
        self.touroku_slot = ft.Container(self.touroku_btn())
        return {"title": "新しい製造指示", "juchu": juchu, "sel": sel, "vals": vals,
                "hint": C.next_step("製品BOP・発行する品目・数量・納期を入れて「登録する」を押します")}

    def form_view(self) -> ft.Control:
        p = self.form_parts()
        ctrls: list[ft.Control] = [C.section_title(p["title"], size=T.FS_H2 - 2), p["hint"], *p["juchu"], *p["sel"], *p["vals"]]
        if self.err:
            ctrls.append(C.error_to_panel(self.err))
        ctrls.append(ft.Row([C.button("やめる", self.cancel_new, kind="text", width=120, key="btn_cancel"),
                             ft.Container(expand=True), self.touroku_slot]))
        return ft.Column(ctrls, spacing=12, scroll=ft.ScrollMode.AUTO, expand=True)

    # ---------------------------------------------------------------- SAP Fiori風
    def draw_fiori(self) -> ft.Control:
        """上の白い帯＝フィルターバー、左の列＝製造指示の一覧、右の列＝選んだ指示の Object page か新規の入力。
        横 C.FCL_2COL_MIN_W 未満では右の列を全幅で出す（「一覧へ戻る」で戻る）。"""
        mid = self.fiori_form() if self.new else (self.fiori_detail() if self.d else None)
        if mid is not None and not C.fcl_wide(self.ctx):
            # 詳細を全幅で出すときは一覧が無いので、一覧の絞り込みは出さない（詳細の列の高さを残す）
            return C.fiori_page(C.fcl(mid), own_surface=True)
        head = self.filter_bar()
        n_kei = sum(1 for r in self.rows if r["keikoku"])
        begin = C.list_column("製造指示", len(self.rows), self.list_table(True), actions=self.list_actions(fiori=True),
                              head=([C.badge(f"警告 {n_kei}", "warn")] if n_kei else []) + (self.status() if mid is None else []))
        mid = mid or C.empty_page("製造指示が選ばれていません", hint="左から製造指示を選ぶか、「新規」を押してください")
        return C.fiori_page(C.fcl(begin, mid, ratio=(4, 6)), tabs=head, own_surface=True)

    def fiori_detail(self) -> ft.Control:
        d = self.d
        full = not C.fcl_wide(self.ctx)
        header = C.object_header(
            d["seizou_shiji_no"], sub=f"{_hin(d, 'bop_')} 版{d['bop_han']}　{d['bop_hinmoku_mei']}", key="seizou_shiji_no",
            tags=self.tags(), attrs=self.attrs()[2:],
            actions=[C.button("一覧へ戻る" if full else "閉じる", self.back, kind="text",
                              icon=ft.Icons.ARROW_BACK if full else ft.Icons.CLOSE, key="btn_back")])
        sections = [C.obj_section("進み具合", [C.txt(_uchiwake(d), T.FS_SUB)]),
                    C.obj_section("工程別の仕掛", self.koutei_table(), count=len(d["koutei_betsu"])),
                    C.obj_section("ロット", self.lot_table(), count=len(d["lots"]))]
        if self.hikitsugi_ok():
            sections.insert(1, C.obj_section("引き継げる在庫", self.hikitsugi_table(), count=len(d["hikitsugi_lots"])))
        if self.links():
            sections.insert(0, ft.Row(self.links(), spacing=8, wrap=True))
        acts = self.header_actions()
        footer = C.footer_bar(acts, layout="wrap") if acts else None
        return C.object_page(header, sections, footer=footer, top=self.keikoku_panel() + self.status() + [self.next_hint()])

    def fiori_form(self) -> ft.Control:
        p = self.form_parts()
        body: list[ft.Control] = [p["hint"], *p["juchu"], C.obj_section("何を・どこで", p["sel"]),
                                  C.obj_section("いつまでに・いくつ", p["vals"])]
        if self.err:
            body.append(C.error_to_panel(self.err))
        return C.column_page(ft.Column(body, spacing=24, tight=True), header=C.object_header(p["title"], sub="製品BOP・数量・納期"),
                             footer=C.footer_bar([C.button("やめる", self.cancel_new, kind="text", width=120, key="btn_cancel"),
                                                  self.touroku_slot]))


async def build(ctx, params: dict) -> ft.Control:
    s = SeizouShiji(ctx, params)
    await C.run_guarded(ctx, s.load)
    if s.juchu_param and s.touroku:
        await s.start_new(s.juchu_param)
    else:
        s.draw()
    return s.root
