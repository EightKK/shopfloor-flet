"""かんばん（Web 画面）：拠点ごとのかんばんの一覧（在庫・仕掛・補充待ちの枚数）、詳細（回っているロット）、設定の登録・変更・廃止
（DESIGN_NOTES 190〜）。

一覧：在庫切れ → 補充待ちの割合の大きい順 → 品目。枚数は四角で見せる（在庫＝主操作色の塗り、仕掛＝主操作色の枠、
  補充待ち＝橙の塗り）。在庫切れは橙の小札（赤は使わない。止まる誤りではない）。絞り込みは拠点（既定は端末の拠点）。
  補充待ちのある行（端末の拠点）の「発行」で、現品票発行をそのかんばんを選んだ状態で開く（kanban）。
詳細：設定の値、発行に使う製品BOP の版と発行する品目、回っているロット（仕掛を工程の順に、在庫を現品票番号順に）。
  行を押すと（標準・SmartHR風・SmartCraft風は全幅のページ、SAP Fiori風は一覧と詳細の2列）。
設定：対象品目・拠点・枚数・収容数・発行数量・発行する品目・備考。登録・変更・廃止はかんばんの登録
  （kengen.KANBAN_TOUROKU）のときだけ出す。参照はかんばんの参照（KANBAN_SANSHOU）。
"""
from __future__ import annotations

import flet as ft

from genpin.services import kanban, kengen, master
from genpin.services.kengen import kengen_ari

from .. import components as C
from .. import theme as T

ROUTE = "/kanban"
TITLE = "かんばん"
GROUP = "実行"
ORDER = 7
ICON = ft.Icons.VIEW_MODULE_OUTLINED
FIORI_SURFACE = True   # SAP Fiori風では自分で面を持つ（C.fiori_page＋C.fcl）
KENGEN = kengen.KANBAN_SANSHOU

SHIKAKU_MAX = 12   # 一覧で並べる四角の数の上限（超えた分は「＋N」）
BUTSURI = {"WIP": "仕掛中", "TRANSIT": "輸送中", "STOCK": "在庫"}


def _hin(r: dict | None) -> str:
    return f"{(r or {}).get('itm_cd') or ''} {(r or {}).get('sub1') or ''}".strip()


def _plain(v) -> str:
    return "" if v is None else C.fmt_qty(v).replace(",", "")


def shikaku(r: dict, *, size: float = 14, limit: int | None = SHIKAKU_MAX) -> ft.Control:
    """枚数の四角：在庫（塗り）→ 仕掛（枠）→ 補充待ち（橙の塗り）の順に左から並べる。"""
    kinds = ["zaiko"] * r["zaiko_maisuu"] + ["shikakari"] * r["shikakari_maisuu"] + ["hojuu"] * r["hojuu_machi"]
    more = 0
    if limit is not None and len(kinds) > limit:
        more, kinds = len(kinds) - limit, kinds[:limit]
    boxes: list[ft.Control] = []
    for k in kinds:
        if k == "zaiko":
            boxes.append(ft.Container(width=size, height=size, bgcolor=T.PRIMARY, border_radius=3))
        elif k == "shikakari":
            boxes.append(ft.Container(width=size, height=size, border=T.border_all(T.PRIMARY, 2), border_radius=3))
        else:
            boxes.append(ft.Container(width=size, height=size, bgcolor=T.ORANGE, border_radius=3))
    if more:
        boxes.append(C.txt(f"＋{more}", T.FS_SMALL, color=T.SUB))
    return ft.Row(boxes, spacing=4, wrap=True, run_spacing=4, tight=True)


def kazu_text(r: dict) -> str:
    return f"在庫 {r['zaiko_maisuu']}・仕掛 {r['shikakari_maisuu']} / {r['maisuu']} 枚"


def tags(r: dict) -> list[ft.Control]:
    out = []
    if r["zaiko_kire"]:
        out.append(C.badge("在庫切れ", "warn"))
    if r["hojuu_machi"]:
        out.append(C.badge(f"補充待ち {r['hojuu_machi']}", "warn"))
    return out


class Kanban:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.u = ctx.user
        self.root = ft.Container(expand=True)
        self.touroku = not ctx.kengen_mode or kengen_ari(self.u.get("kengen"), kengen.KANBAN_TOUROKU)
        self.kitei_kyoten = self.u.get("kyoten_cd")
        self.f = {"kyoten": params.get("kyoten") or self.kitei_kyoten}
        self.rows: list[dict] = []
        no = params.get("no") or ""
        self.sel: int | None = int(no) if no.isdigit() else None
        self.d: dict | None = None
        self.form: dict | None = None    # 登録・変更の入力 {'mode','kyoten','hin','hakkou_hin','kouho','bop','maisuu',...}
        self.err = None
        self.last: dict | None = None
        self.kyotens: list[dict] = []
        self.taishou: list[dict] | None = None

    async def guarded(self, fn, on_error=None):
        return await C.run_guarded(self.ctx, fn, on_error=on_error)

    def can(self, route: str) -> bool:
        m = next((x for x in getattr(self.ctx, "screens", None) or [] if getattr(x, "ROUTE", None) == route), None)
        return m is not None and self.ctx.can_open(m)

    # ================================================================ 読み込み
    async def ichiran(self):
        self.rows = await kanban.ichiran(self.db, houjin_cd=self.u.get("houjin_cd"), kyoten_cd=self.f["kyoten"])

    async def load(self):
        if not self.kyotens:
            self.kyotens = [k for k in await master.kyoten_list(self.db, self.u.get("houjin_cd")) if k["kyoten_kbn"] != "SUBCON"]
        await self.ichiran()
        if self.sel:
            self.d = await self.guarded(lambda: kanban.shousai(self.db, self.sel))
            if self.d is None:
                self.sel = None
        self.ctx.log("kanban", {"rows": len(self.rows), "sel": self.sel, "kyoten": self.f["kyoten"],
                                "hojuu": sum(r["hojuu_machi"] for r in self.rows),
                                "kire": sum(1 for r in self.rows if r["zaiko_kire"])})

    async def reload(self):
        await self.guarded(self.load)
        self.draw()

    # ================================================================ 絞り込み
    def pick_kyoten(self):
        items = [{"value": "", "label": "すべて"}] + [{"value": k["kyoten_cd"], "label": f"{k['kyoten_cd']} {k['kyoten_mei']}"}
                                                    for k in self.kyotens]

        async def chosen(v):
            self.f["kyoten"] = v or None
            await self.reload()

        C.choice_dialog(self.ctx, "拠点", items, chosen)

    async def clear_filter(self):
        self.f = {"kyoten": self.kitei_kyoten}
        await self.reload()

    def filter_bar(self) -> ft.Control:
        return C.filter_bar([{"key": "kyoten", "label": "拠点", "value": self.f["kyoten"] or "すべて",
                              "active": self.f["kyoten"] != self.kitei_kyoten, "on_click": self.pick_kyoten}],
                            on_clear=self.clear_filter, clear_disabled=self.f["kyoten"] == self.kitei_kyoten)

    # ================================================================ 一覧・詳細の操作
    async def open(self, kid: int):
        self.sel, self.form, self.err, self.last = kid, None, None, None
        self.d = await self.guarded(lambda: kanban.shousai(self.db, kid))
        if self.d:
            self.ctx.log("kanban-shousai", {"kanban_id": kid, "itm_cd": self.d["itm_cd"], "lots": len(self.d["lots"]),
                                            "hojuu": self.d["hojuu_machi"]})
        self.draw()

    async def back(self):
        self.sel, self.d, self.form, self.err, self.last = None, None, None, None, None
        await self.reload()

    def hakkou_ok(self, r: dict) -> bool:
        return (r["hojuu_machi"] > 0 and not r["hakkou_dekinai"] and r["kyoten_cd"] == self.u.get("kyoten_cd")
                and self.can("/genpinhyo-hakkou"))

    def to_hakkou(self, kid: int):
        self.ctx.navigate("/genpinhyo-hakkou", kanban=str(kid))

    def haishi(self):
        d = self.d

        async def run():
            r = await self.guarded(lambda: kanban.haishi(self.db, self.u["user_cd"], d["kanban_id"]))
            if r:
                self.ctx.log("kanban-haishi", {"kanban_id": d["kanban_id"]})
                self.ctx.notify(f"{_hin(d)}（{d['kyoten_cd']}）のかんばんを廃止しました")
                await self.back()

        C.confirm_dialog(self.ctx, "かんばんの廃止", f"{_hin(d)}（{d['kyoten_cd']}）のかんばんを廃止します。回っているロットはそのままです。",
                         run, ok_text="廃止する", danger=True)

    # ================================================================ 登録・変更
    async def start_new(self):
        self.err, self.last = None, None
        if self.taishou is None:
            self.taishou = await kanban.taishou_kouho(self.db, self.u.get("houjin_cd"))
        self.form = {"mode": "new", "kyoten": self.f["kyoten"] or self.kitei_kyoten, "hin": None, "hakkou_hin": None,
                     "kouho": [], "bop": None, "dekinai": None, "maisuu": "", "shuuyou": "", "hakkou": "", "bikou": ""}
        self.sel, self.d = None, None
        self.ctx.log("kanban-new", {"taishou": len(self.taishou)})
        self.draw()

    def start_edit(self):
        d = self.d
        self.err, self.last = None, None
        self.form = {"mode": "edit", "kyoten": d["kyoten_cd"], "hin": {"hinmoku_id": d["hinmoku_id"], "itm_cd": d["itm_cd"],
                                                                      "sub1": d["sub1"], "hinmoku_mei": d["hinmoku_mei"],
                                                                      "kijun_tani": d["tani"]},
                     "hakkou_hin": d["hakkou_hinmoku"], "kouho": d["hinmoku_kouho"], "bop": d["bop"],
                     "dekinai": None, "maisuu": str(d["maisuu"]), "shuuyou": _plain(d["shuuyou_suu"]),
                     "hakkou": _plain(d["hakkou_suuryou"]), "bikou": d["bikou"] or ""}
        self.draw()

    def cancel_form(self):
        self.form, self.err = None, None
        self.draw()

    async def load_kouho(self):
        """対象品目・拠点を選んだら、発行に使う版と発行する品目の候補を読む。"""
        fm = self.form
        if not (fm["hin"] and fm["kyoten"]):
            return
        r = await self.guarded(lambda: kanban.hinmoku_kouho(self.db, fm["hin"]["hinmoku_id"], fm["kyoten"]))
        if r:
            fm["bop"], fm["kouho"], fm["dekinai"] = r["bop"], r["hinmoku_kouho"], r["hakkou_dekinai"]
            fm["hakkou_hin"] = fm["kouho"][0] if len(fm["kouho"]) == 1 else None

    def choose_kyoten(self):
        items = [{"value": k["kyoten_cd"], "label": f"{k['kyoten_cd']} {k['kyoten_mei']}"} for k in self.kyotens]

        async def chosen(v):
            self.form["kyoten"] = v
            await self.load_kouho()
            self.draw()

        C.choice_dialog(self.ctx, "拠点（作って置く拠点）", items, chosen)

    def choose_hin(self):
        rows = self.taishou or []
        items = [{"value": h["hinmoku_id"], "label": f"{_hin(h)}　{h['hinmoku_mei']}", "sub": h["kijun_tani"]} for h in rows]

        async def chosen(v):
            self.form["hin"] = next(h for h in rows if h["hinmoku_id"] == v)
            await self.load_kouho()
            self.draw()

        C.choice_dialog(self.ctx, "対象品目（承認済の製品BOP がある品目）", items, chosen, height=420,
                        empty_text="承認済の製品BOP がありません")

    def choose_hakkou_hin(self):
        rows = self.form["kouho"]
        items = [{"value": h["hinmoku_id"], "label": f"{_hin(h)}　{h['hinmoku_mei']}", "sub": h["tani"]} for h in rows]

        async def chosen(v):
            self.form["hakkou_hin"] = next(h for h in rows if h["hinmoku_id"] == v)
            self.draw()

        C.choice_dialog(self.ctx, "発行する品目（最初の工程の品目）", items, chosen)

    def form_ok(self) -> bool:
        fm = self.form or {}
        return bool(fm.get("hin") and fm.get("kyoten") and fm.get("hakkou_hin") and fm.get("bop")
                    and fm.get("maisuu", "").strip() and fm.get("shuuyou", "").strip())

    def form_btn(self) -> ft.Control:
        return C.primary_button("登録する" if self.form["mode"] == "new" else "直す", self.save, width=220,
                                disabled=not self.form_ok(), key="btn_kb_save")

    def refresh_btn(self):
        slot = getattr(self, "btn_slot", None)
        if slot is not None:
            slot.content = self.form_btn()
            try:
                slot.update()
            except Exception:  # noqa: BLE001
                pass

    async def on_err(self, ge):
        self.err = ge
        self.ctx.log("kanban-error", ge.code)
        self.draw()

    async def save(self):
        fm = self.form
        hh = fm["hakkou_hin"]
        if fm["mode"] == "new":
            r = await self.guarded(lambda: kanban.touroku(
                self.db, self.u["user_cd"], kyoten_cd=fm["kyoten"], hinmoku_id=fm["hin"]["hinmoku_id"],
                maisuu=fm["maisuu"].strip(), shuuyou_suu=fm["shuuyou"].strip(), hakkou_suuryou=fm["hakkou"].strip() or None,
                hakkou_hinmoku_id=hh["hinmoku_id"] if hh and len(fm["kouho"]) > 1 else None,
                bikou=fm["bikou"].strip() or None), on_error=self.on_err)
            text = "かんばんを登録しました"
        else:
            d = self.d
            r = await self.guarded(lambda: kanban.henkou(
                self.db, self.u["user_cd"], d["kanban_id"], maisuu=fm["maisuu"].strip(), shuuyou_suu=fm["shuuyou"].strip(),
                hakkou_suuryou=fm["hakkou"].strip() or None,
                hakkou_hinmoku_id=hh["hinmoku_id"] if hh and len(fm["kouho"]) > 1 else None,
                bikou=fm["bikou"].strip() or None), on_error=self.on_err)
            text = "かんばんを直しました"
        if r:
            self.ctx.log("kanban-save", {"mode": fm["mode"], "kanban_id": r["kanban_id"], "hojuu": r["hojuu_machi"]})
            self.ctx.notify(f"{_hin(r)}（{r['kyoten_cd']}）の{text}")
            self.form, self.err = None, None
            self.d, self.sel, self.last = r, r["kanban_id"], {"kind": "ok", "text": text}
            await self.guarded(self.ichiran)
            self.draw()

    # ================================================================ 描画
    def draw(self):
        self.root.content = self.draw_fiori() if C.is_fiori() else (
            self.form_view() if self.form else (self.detail_view() if self.d else self.list_view()))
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
        return [C.primary_button("新しいかんばん", self.start_new, icon=ft.Icons.ADD, height=T.BTN_H, width=220, key="btn_new")]

    def list_table(self, compact: bool) -> ft.Control:
        cols = [("品目", 5), ("枚数", 120, "right")] if compact else \
            [("品目", 4), ("かんばん", 4), ("枚数", 3), ("", 130)]
        t = C.SelTable(cols, self.open, key="kb")
        rows = []
        for r in self.rows:
            hin = ft.Column([ft.Row([C.txt(_hin(r), T.FS_BODY, bold=True, no_wrap=True), *tags(r)], spacing=6, wrap=True,
                                    run_spacing=4),
                             C.txt(f"{r['hinmoku_mei']}　{r['kyoten_cd']}", T.FS_SMALL, color=T.SUB, max_lines=1)],
                            spacing=2, tight=True)
            if compact:
                rows.append([ft.Column([hin, shikaku(r, size=12)], spacing=6, tight=True),
                             C.txt(kazu_text(r), T.FS_SUB)])
                continue
            kazu = ft.Column([C.txt(kazu_text(r), T.FS_SUB, bold=True),
                              C.txt(f"補充待ち {r['hojuu_machi']}", T.FS_SMALL, color=T.ORANGE if r["hojuu_machi"] else T.SUB)],
                             spacing=0, tight=True)
            act = C.button("発行", (lambda kid=r["kanban_id"]: self.to_hakkou(kid)), kind="primary", width=120, height=44,
                           icon=ft.Icons.QR_CODE_2, key=f"btn_kb_hakkou_{r['kanban_id']}") if self.hakkou_ok(r) else ""
            rows.append([hin, shikaku(r), kazu, act])
        t.set_rows(rows, [r["kanban_id"] for r in self.rows], self.sel, empty_text="かんばんはありません")
        return t.control

    def list_view(self) -> ft.Control:
        n_h = sum(r["hojuu_machi"] for r in self.rows)
        n_k = sum(1 for r in self.rows if r["zaiko_kire"])
        head = ft.Row([C.txt(f"かんばん（{len(self.rows)}件）", T.FS_SUB, color=T.SUB, bold=True),
                       C.badge(f"在庫切れ {n_k}", "warn") if n_k else ft.Container(),
                       C.badge(f"補充待ち {n_h} 枚", "warn") if n_h else ft.Container(), ft.Container(expand=True),
                       *self.list_actions()], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Column([self.filter_bar(), head, *self.status(), ft.Container(self.list_table(False), expand=True),
                          C.next_step("補充待ちのあるかんばんは「発行」で現品票を発行します" if n_h else
                                      "かんばんを押すと回っているロットが出ます")],
                         spacing=10, expand=True)

    # ---------------------------------------------------------------- 詳細
    def header_actions(self) -> list[ft.Control]:
        d = self.d
        acts: list[ft.Control] = []
        if self.hakkou_ok(d):
            acts.append(C.primary_button("現品票を発行", lambda: self.to_hakkou(d["kanban_id"]), icon=ft.Icons.QR_CODE_2,
                                         height=T.BTN_H, width=220, key="btn_to_hakkou"))
        if self.touroku:
            acts.append(C.outline_button("変更", self.start_edit, key="btn_henkou", width=120))
            acts.append(C.button("廃止", self.haishi, kind="danger", key="btn_haishi", width=120))
        return acts

    def attrs(self) -> list[tuple[str, str]]:
        d = self.d
        hh = d["hakkou_hinmoku"]
        a = [("拠点", f"{d['kyoten_cd']} {d['kyoten_mei']}"), ("枚数", f"{d['maisuu']} 枚"),
             ("収容数", f"{C.fmt_qty(d['shuuyou_suu'])} {d['tani']}"),
             ("発行数量", f"{C.fmt_qty(d['hakkou_suuryou'])} {d['hakkou_tani'] or ''}".rstrip()),
             ("発行する品目", f"{_hin(hh)}　{hh['hinmoku_mei']}" if hh else "—"),
             ("製品BOP", f"版{d['bop']['han']}（{d['bop']['tekiyou_kaishi_bi']} から）" if d["bop"] else "—"),
             ("在庫の数量", f"{C.fmt_qty(d['zaiko_suuryou'])} {d['tani']}")]
        if d["bikou"]:
            a.append(("備考", d["bikou"]))
        return a

    def mai_panel(self) -> ft.Control:
        d = self.d
        legend = ft.Row([shikaku({"zaiko_maisuu": 1, "shikakari_maisuu": 0, "hojuu_machi": 0}, size=12),
                         C.txt(f"在庫 {d['zaiko_maisuu']}", T.FS_SUB),
                         shikaku({"zaiko_maisuu": 0, "shikakari_maisuu": 1, "hojuu_machi": 0}, size=12),
                         C.txt(f"仕掛 {d['shikakari_maisuu']}", T.FS_SUB),
                         shikaku({"zaiko_maisuu": 0, "shikakari_maisuu": 0, "hojuu_machi": 1}, size=12),
                         C.txt(f"補充待ち {d['hojuu_machi']}", T.FS_SUB, color=T.ORANGE if d["hojuu_machi"] else T.TEXT)],
                        spacing=6, wrap=True, run_spacing=6)
        return ft.Column([shikaku(d, size=22, limit=None), legend], spacing=10, tight=True)

    def dekinai_panel(self) -> list[ft.Control]:
        e = self.d["hakkou_dekinai"]
        return [C.message_panel(e["message"], "WARN")] if e else []

    def lot_table(self) -> ft.Control:
        compact = C.is_fiori()
        cols = [("現品票・品目", 5), ("数量", 3, "right"), ("", 1), ("状態・工程", 4)] if compact else \
            [("現品票", 200), ("品目", 3), ("数量", 2, "right"), ("", 1), ("状態・工程", 4), ("製造指示", 3)]
        t = C.Table(cols, scroll=False)
        rows = []
        for x in self.d["lots"]:
            no = ft.Row([C.txt(x["genpinhyo_no"], T.FS_SUB, bold=True, no_wrap=True),
                         C.badge("在庫" if x["kubun"] == "ZAIKO" else "仕掛", "primary" if x["kubun"] == "ZAIKO" else "neutral")],
                        spacing=6, tight=True)
            st = BUTSURI.get(x["butsuri_joutai_kbn"], x["butsuri_joutai_kbn"]) + ("・保留" if x["horyuu_flg"] else "")
            kou = f"{x['step_no']} {x['koutei_mei']}" if x["koutei_mei"] else "—"
            q = C.txt(f"{C.fmt_qty(x['suuryou'])} {x['tani']}", T.FS_SUB)
            if compact:
                rows.append([ft.Column([no, C.txt(_hin(x), T.FS_SMALL, color=T.SUB)], spacing=0, tight=True), q, "",
                             ft.Column([C.txt(st, T.FS_SUB), C.txt(kou, T.FS_SMALL, color=T.SUB, max_lines=1)], spacing=0,
                                       tight=True)])
            else:
                rows.append([no, C.txt(_hin(x), T.FS_SUB, max_lines=1), q, "",
                             ft.Column([C.txt(st, T.FS_SUB), C.txt(kou, T.FS_SMALL, color=T.SUB, max_lines=1)], spacing=0,
                                       tight=True),
                             C.txt(x["seizou_shiji_no"] or "—", T.FS_SUB, max_lines=1)])
        t.set_rows(rows, empty_text="回っているロットはありません")
        return t.control

    def next_hint(self) -> ft.Control:
        d = self.d
        if self.hakkou_ok(d):
            return C.next_step("「現品票を発行」で補充待ちの分の現品票を発行します")
        if d["hakkou_dekinai"] and self.touroku:
            return C.next_step("「変更」で発行する品目を選びます")
        return C.next_step("在庫が使われて補充待ちが出たら発行します")

    def detail_view(self) -> ft.Control:
        d = self.d
        head = ft.Row([C.button("かんばん一覧", self.back, kind="text", icon=ft.Icons.ARROW_BACK, width=180, key="btn_back"),
                       C.txt(f"{_hin(d)}　{d['hinmoku_mei']}", T.FS_H2, bold=True, key="kanban_hin"), *tags(d)],
                      spacing=12, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        ctrls: list[ft.Control] = [head, ft.Row([C.label_value(l, v, bold=True) for l, v in self.attrs()], spacing=32,
                                                wrap=True, run_spacing=10)]
        acts = self.header_actions()
        if acts:
            ctrls.append(ft.Row(acts, spacing=T.GAP, wrap=True, run_spacing=T.GAP))
        ctrls += self.dekinai_panel() + self.status() + [self.next_hint()]
        ctrls += [C.section_title("かんばん", size=T.FS_H2 - 2), self.mai_panel(),
                  C.section_title(f"回っているロット（{len(d['lots'])}）", size=T.FS_H2 - 2), self.lot_table(),
                  ft.Container(height=8)]
        return ft.Column(ctrls, spacing=12, scroll=ft.ScrollMode.AUTO, expand=True)

    # ---------------------------------------------------------------- 登録・変更
    def form_parts(self) -> dict:
        fm = self.form
        new = fm["mode"] == "new"
        kmei = next((f"{k['kyoten_cd']} {k['kyoten_mei']}" for k in self.kyotens if k["kyoten_cd"] == fm["kyoten"]), fm["kyoten"])
        hin, hh = fm["hin"], fm["hakkou_hin"]

        def setv(key):
            def f(v):
                fm[key] = v
                self.refresh_btn()
            return f

        sel = [ft.Row([C.button(f"{_hin(hin)}　{hin['hinmoku_mei']}" if hin else "対象品目を選ぶ", self.choose_hin,
                                selected=bool(hin), sub="対象品目", width=300, disabled=not new, key="btn_kb_hin"),
                       C.button(kmei or "拠点を選ぶ", self.choose_kyoten, selected=bool(fm["kyoten"]), sub="拠点", width=220,
                                disabled=not new, key="btn_kb_kyoten"),
                       C.button(f"{_hin(hh)}　{hh['hinmoku_mei']}" if hh else "発行する品目を選ぶ", self.choose_hakkou_hin,
                                selected=bool(hh), sub="発行する品目", width=300, disabled=len(fm["kouho"]) < 2,
                                key="btn_kb_hakkou_hin")], spacing=T.GAP, wrap=True, run_spacing=T.GAP)]
        if fm["bop"]:
            sel.append(C.txt(f"製品BOP 版{fm['bop']['han']}（{fm['bop']['tekiyou_kaishi_bi']} から）", T.FS_SUB, color=T.SUB))
        if fm["dekinai"]:
            sel.append(C.message_panel(fm["dekinai"]["message"], "WARN"))
        tani = hin["kijun_tani"] if hin else ""
        vals = [ft.Row([C.label_value("枚数", ft.Row([C.text_input(fm["maisuu"], hint="枚数", width=120, key="in_kb_maisuu",
                                                                  keyboard=ft.KeyboardType.NUMBER, on_change=setv("maisuu")),
                                                     C.txt("枚", T.FS_SUB, color=T.SUB)], spacing=6, tight=True)),
                        C.label_value("収容数", ft.Row([C.text_input(fm["shuuyou"], hint="1枚の数量", width=150,
                                                                   key="in_kb_shuuyou", keyboard=ft.KeyboardType.NUMBER,
                                                                   on_change=setv("shuuyou")),
                                                      C.txt(tani, T.FS_SUB, color=T.SUB)], spacing=6, tight=True)),
                        C.label_value("発行数量", ft.Row([C.text_input(fm["hakkou"], hint="省略は収容数", width=170,
                                                                    key="in_kb_hakkou", keyboard=ft.KeyboardType.NUMBER,
                                                                    on_change=setv("hakkou")),
                                                       C.txt(hh["tani"] if hh else "", T.FS_SUB, color=T.SUB)], spacing=6,
                                                      tight=True))],
                       spacing=16, wrap=True, run_spacing=10),
                C.label_value("備考", C.text_input(fm["bikou"], hint="任意", width=420, key="in_kb_bikou",
                                                 on_change=setv("bikou")))]
        self.btn_slot = ft.Container(self.form_btn())
        return {"title": "新しいかんばん" if new else "かんばんを直す", "sel": sel, "vals": vals,
                "hint": C.next_step("対象品目・拠点・枚数・収容数を入れて「登録する」を押します" if new else
                                    "枚数・収容数・発行数量を直して「直す」を押します")}

    def form_view(self) -> ft.Control:
        p = self.form_parts()
        ctrls: list[ft.Control] = [C.section_title(p["title"], size=T.FS_H2 - 2), p["hint"], *p["sel"], *p["vals"]]
        if self.err:
            ctrls.append(C.error_to_panel(self.err))
        ctrls.append(ft.Row([C.button("やめる", self.cancel_form, kind="text", width=120, key="btn_cancel"),
                             ft.Container(expand=True), self.btn_slot]))
        return ft.Column(ctrls, spacing=12, scroll=ft.ScrollMode.AUTO, expand=True)

    # ---------------------------------------------------------------- SAP Fiori風
    def draw_fiori(self) -> ft.Control:
        """上の白い帯＝フィルターバー、左の列＝かんばんの一覧、右の列＝選んだかんばんの Object page か登録・変更の入力。
        横 C.FCL_2COL_MIN_W 未満では右の列を全幅で出す（「一覧へ戻る」で戻る）。"""
        mid = self.fiori_form() if self.form else (self.fiori_detail() if self.d else None)
        if mid is not None and not C.fcl_wide(self.ctx):
            # 詳細を全幅で出すときは一覧が無いので、一覧の絞り込みは出さない（詳細の列の高さを残す）
            return C.fiori_page(C.fcl(mid), own_surface=True)
        head = self.filter_bar()
        n_k = sum(1 for r in self.rows if r["zaiko_kire"])
        begin = C.list_column("かんばん", len(self.rows), self.list_table(True), actions=self.list_actions(fiori=True),
                              head=([C.badge(f"在庫切れ {n_k}", "warn")] if n_k else []) + (self.status() if mid is None else []))
        mid = mid or C.empty_page("かんばんが選ばれていません", hint="左からかんばんを選ぶか、「新規」を押してください")
        return C.fiori_page(C.fcl(begin, mid, ratio=(4, 6)), tabs=head, own_surface=True)

    def fiori_detail(self) -> ft.Control:
        d = self.d
        full = not C.fcl_wide(self.ctx)
        header = C.object_header(
            _hin(d), sub=f"{d['hinmoku_mei']}　{d['kyoten_cd']}", key="kanban_hin", tags=tags(d), attrs=self.attrs()[1:],
            actions=[C.button("一覧へ戻る" if full else "閉じる", self.back, kind="text",
                              icon=ft.Icons.ARROW_BACK if full else ft.Icons.CLOSE, key="btn_back")])
        sections = [C.obj_section("かんばん", [self.mai_panel()]),
                    C.obj_section("回っているロット", self.lot_table(), count=len(d["lots"]))]
        acts = self.header_actions()
        footer = C.footer_bar(acts, layout="wrap") if acts else None
        return C.object_page(header, sections, footer=footer, top=self.dekinai_panel() + self.status() + [self.next_hint()])

    def fiori_form(self) -> ft.Control:
        p = self.form_parts()
        body: list[ft.Control] = [p["hint"], C.obj_section("何を・どこで", p["sel"]), C.obj_section("何枚・いくつ", p["vals"])]
        if self.err:
            body.append(C.error_to_panel(self.err))
        return C.column_page(ft.Column(body, spacing=24, tight=True), header=C.object_header(p["title"], sub="対象品目・枚数・収容数"),
                             footer=C.footer_bar([C.button("やめる", self.cancel_form, kind="text", width=120, key="btn_cancel"),
                                                  self.btn_slot]))


async def build(ctx, params: dict) -> ft.Control:
    s = Kanban(ctx, params)
    await C.run_guarded(ctx, s.load)
    s.draw()
    return s.root
