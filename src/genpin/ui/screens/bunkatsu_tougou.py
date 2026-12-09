"""ロット分割・統合（現場端末）。画面設計 06章 画面4。

分割：元ロットの現品票をスキャン（params の no／genpinhyo_no で開くこともできる。工程実績入力の「一部だけ処理」から来る）
      → 左＝元ロットの情報、中央＝分割理由と切り出す数量（テンキー）、右＝「元の数量＝残り＋切り出し」と登録
      → 登録結果：新しい現品票番号（大きく）、元と新の数量、系譜（新しい現品票の元ロット）。
統合：現品票を続けてスキャンして一覧に積む。1枚読むたびに lot_henkan.tougou_kenshou で混載規則を確かめ、
      違反はその場で赤のメッセージにして一覧に積まない → 合計数量 → 登録 → 新しい現品票番号と系譜。

分割理由・統合理由：T_LOT_HENKAN.HENKAN_RIYUU_KBN に記録する（分割＝一部リワーク／サンプル抜き取り／出荷単位調整／その他、
統合＝出荷単位調整／その他。選ばないと登録ボタンが押せない）。
取消：この画面で行った分割・統合を取り消す（候補 → 理由を入れて取り消す。作ったロットは無効、元のロットは元の数量へ。
承認の権限のときだけタブを出す。DESIGN_NOTES 226。部品は ui/torikeshi.py）。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

import flet as ft

from genpin.schema.codes import HENKAN_RIYUU_BY_SHUBETSU, label
from genpin.services import genpinhyo, lot_henkan, trace, zaiko
from genpin.services.errors import GyoumuError

from .. import components as C
from .. import theme as T
from ..torikeshi import HENKAN_SHUBETSU, KENGEN_HENKAN_TORIKESHI, TorikeshiPanel, torikeshi_kengen

ROUTE = "/bunkatsu-tougou"
TITLE = "分割・統合"
GROUP = "実行"
ORDER = 30
ICON = ft.Icons.CALL_SPLIT
KENGEN = [("LOT_HENKAN", "WRITE")]   # 権限で出し分けるときに必要な権限（どれか1つ。services/kengen.py）
TERMINAL = True

# 分割・統合の理由（T_LOT_HENKAN.HENKAN_RIYUU_KBN に記録する。選択肢は codes.HENKAN_RIYUU_BY_SHUBETSU）
BUNKATSU_RIYUU = [(c, label("HENKAN_RIYUU_KBN", c)) for c in HENKAN_RIYUU_BY_SHUBETSU["SPLIT"]]
TOUGOU_RIYUU = [(c, label("HENKAN_RIYUU_KBN", c)) for c in HENKAN_RIYUU_BY_SHUBETSU["MERGE"]]
MODES = ["bunkatsu", "tougou", "torikeshi"]   # タブの並び（取消は承認の権限のときだけ出す）
LEFT_W = 270
RIGHT_W = 310
D0 = Decimal(0)


def _d(v) -> Decimal:
    try:
        return Decimal(str(v)) if v not in (None, "") else D0
    except InvalidOperation:
        return D0


def _hin(row: dict) -> str:
    return f"{row.get('itm_cd') or ''} {row.get('sub1') or ''}".strip()


def _no_big(no: str, size_tail: float = 40, size_head: float = 28, key: str | None = None) -> ft.Control:
    return C.genpin_no(no, size_head + 2, key=key)


def _hinshitsu(lot: dict) -> str:
    return label("HINSHITSU_JOUTAI_KBN", lot.get("hinshitsu_joutai_kbn"))


def _step(lot: dict) -> str:
    k = lot.get("koutei")
    if k:
        return f"{k['step_no']} {k['koutei_mei']}"
    if lot.get("step_no"):
        return f"{lot['step_no']} {lot.get('koutei_mei') or ''}".strip()
    return "—"


class BunkatsuTougou:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.root = ft.Container(expand=True)
        self.mode = params.get("mode") if params.get("mode") in ("tougou", "torikeshi") else "bunkatsu"
        self.can_torikeshi = torikeshi_kengen(ctx, KENGEN_HENKAN_TORIKESHI)   # 取消のタブ（DESIGN_NOTES 226）
        if self.mode == "torikeshi" and not self.can_torikeshi:
            self.mode = "bunkatsu"
        self.tk: TorikeshiPanel | None = None
        # 分割
        self.moto: dict | None = None
        self.riyuu: str | None = None
        self.qty = ""
        self.b_err = None
        self.b_res: dict | None = None
        # 統合
        self.t_lots: list[dict] = []
        self.t_riyuu: str | None = None
        self.t_err = None
        self.t_res: dict | None = None
        self.start_no = params.get("genpinhyo_no") or params.get("no")
        self.start_lot_id = params.get("lot_id")   # 在庫照会・トレース照会から lot_id だけで来たとき
        self.scan: C.ScanField | None = None

    @property
    def u(self) -> dict:
        return self.ctx.user

    # ------------------------------------------------------------------
    def draw(self):
        # 場面ごとの key で載せる（使い続けるスキャン欄を送り直さない。C.set_body・C.scan_field。DESIGN_NOTES 275）
        C.set_body(self.root, ft.Column([self.subbar(), ft.Container(self.body(), expand=True)], spacing=0, expand=True),
                   f"bt_{self.mode}")
        C.update_body(self.root)   # 送った後、作り直した部品・使い続ける部品を整える（DESIGN_NOTES 275・278）
        C.update_scan_hints(self)

    def subbar(self) -> ft.Control:
        items = [("分割", None), ("統合", (len(self.t_lots) or None) if not self.t_res else None)]
        if self.can_torikeshi:
            items.append(("取消", None))
        return ft.Container(
            ft.Row([C.tabs(items, MODES.index(self.mode), self.set_mode), ft.Container(expand=True),
                    C.txt(f"{self.u.get('kyoten_cd', '')} {self.u.get('kyoten_mei', '')}", T.FS_SUB, color=T.SUB)],
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding.only(left=8, right=16), border=T.border_bottom())

    async def set_mode(self, i: int):
        self.mode = MODES[i] if 0 <= i < len(MODES) else "bunkatsu"
        if self.mode == "torikeshi":
            await self.open_torikeshi()
        self.draw()
        await self.focus()

    async def focus(self):
        if self.scan:
            await self.scan.focus()

    async def open_torikeshi(self):
        """取消のタブ：この拠点の人が行った分割・統合の候補を読み直す（DESIGN_NOTES 226）。"""
        self.scan = None   # スキャン欄は無い（フォーカスを移さない）
        if self.tk is None:
            self.tk = TorikeshiPanel(self.ctx, HENKAN_SHUBETSU, redraw=self.draw)
        await C.run_guarded(self.ctx, self.tk.load)

    def body(self) -> ft.Control:
        if self.mode == "torikeshi" and self.tk is not None:
            return ft.Container(self.tk.view(), padding=ft.Padding.symmetric(horizontal=24, vertical=16))
        if self.mode == "bunkatsu":
            return self.draw_b_result() if self.b_res else self.draw_bunkatsu()
        return self.draw_t_result() if self.t_res else self.draw_tougou()

    async def kouho(self) -> list[dict]:
        rows = await zaiko.lot_ichiran(self.db, kyoten_cd=self.u.get("kyoten_cd"), butsuri_joutai_kbns=["WIP", "STOCK"])
        have = {x["genpinhyo_no"] for x in self.t_lots} if self.mode == "tougou" else set()
        out = []
        for r in rows:
            if r["genpinhyo_no"] in have:
                continue
            st = []
            if r["step_no"]:
                st.append(f"{r['step_no']} {r['koutei_mei']}")
            st.append(label("HINSHITSU_JOUTAI_KBN", r["hinshitsu_joutai_kbn"]))
            if r["horyuu_flg"]:
                st.append("保留中")
            if r["koutei_joutai_kbn"] == "RUN":
                st.append("着手中")
            out.append({"value": r["genpinhyo_no"], "label": f"{r['genpinhyo_no']}　{r['hinmoku_mei']}",
                        "sub": f"{_hin(r)}　{C.fmt_qty(r['suuryou'])} {r['tani']}　" + "　".join(st)})
        return out

    def scan_row(self, hint: str, on_scan) -> ft.Control:
        self.scan = C.scan_field(self, f"scan_{self.mode}", hint, on_scan, candidates=self.kouho)
        return self.scan.control

    # ------------------------------------------------------------------
    # 分割
    # ------------------------------------------------------------------
    async def open_moto(self, no: str):
        no = no.strip().upper()

        async def run():
            return await genpinhyo.lot_shousai(self.db, no)

        async def on_err(ge):
            self.moto = None
            self.b_err = ge
            self.draw()

        r = await C.run_guarded(self.ctx, run, on_error=on_err)
        if r:
            self.moto = r
            self.qty = ""
            self.b_err = self.check_moto(r)
            self.b_res = None
            self.ctx.log("r2a-moto", no, str(r["suuryou"]))
            self.draw()

    def check_moto(self, lot: dict):
        """分割できない元ロットは読んだ時点で赤（サービスと同じ条件。登録時はサービスがもう一度確かめる）。"""
        if lot["butsuri_joutai_kbn"] not in ("WIP", "STOCK"):
            return GyoumuError("LOT_SHIYOU_FUKA", joutai=label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"]))
        if lot.get("koutei_joutai_kbn") == "RUN":
            return GyoumuError("LOT_SHIYOU_FUKA", joutai="着手中")
        if lot["horyuu_flg"]:
            return GyoumuError("HORYUU_LOT_SOUSA_FUKA")
        if lot.get("shozai_kyoten_cd") != self.u.get("kyoten_cd"):
            return GyoumuError("SHOZAI_CHIGAI", kyoten_mei=lot.get("shozai_kyoten_mei"))
        return None

    def decimal_mode(self) -> bool:
        q = _d(self.moto["suuryou"]) if self.moto else D0
        return q != q.to_integral_value()

    def b_key(self, k: str):
        self.qty = C.Tenkey.apply(self.qty, k, 9)
        self.redraw_b_parts()

    def b_clear(self):
        self.qty = ""
        self.redraw_b_parts()

    def redraw_b_parts(self):
        if not hasattr(self, "qty_text"):
            self.draw()
            return
        self.qty_text.value = self.qty_disp()
        self.b_right.content = self.b_right_content()
        for c in (self.qty_text, self.b_right):
            try:
                c.update()
            except Exception:  # noqa: BLE001
                pass

    def qty_disp(self) -> str:
        if not self.qty:
            return ""
        return self.qty if self.qty.endswith(".") else C.fmt_qty(self.qty)

    def pick_riyuu(self, cd: str):
        self.riyuu = cd
        self.draw()

    def b_values(self) -> tuple[Decimal, Decimal, Decimal]:
        moto = _d(self.moto["suuryou"]) if self.moto else D0
        kiri = _d(self.qty)
        return moto, kiri, moto - kiri

    def b_ok(self) -> bool:
        if not self.moto or self.b_err is not None and getattr(self.b_err, "code", "") != "BUNKATSU_SUURYOU_FUSEI":
            return False
        moto, kiri, nokori = self.b_values()
        return bool(self.riyuu) and kiri > 0 and nokori > 0

    async def b_touroku(self):
        if not self.b_ok():
            return
        moto, kiri, _ = self.b_values()
        no = self.moto["genpinhyo_no"]
        self.b_busy = True
        self.redraw_b_parts()

        async def run():
            return await lot_henkan.bunkatsu(self.db, self.u["user_cd"], no, [kiri], self.u.get("kyoten_cd"),
                                             henkan_riyuu_kbn=self.riyuu)

        async def on_err(ge):
            self.b_err = ge

        r = await C.run_guarded(self.ctx, run, on_error=on_err)
        self.b_busy = False
        if r:
            keifu = await C.run_guarded(self.ctx, lambda: trace.koukou_trace(self.db, r["shin_lots"][0]["genpinhyo_no"],
                                                                             max_depth=1))
            self.b_res = {**r, "moto_mae": moto, "kiri": kiri, "riyuu": self.riyuu, "keifu": keifu}
            self.ctx.log("r2a-bunkatsu", r["lot_henkan_no"], no, str(r["moto_lot"]["suuryou"]),
                         [x["genpinhyo_no"] for x in r["shin_lots"]], [str(x["suuryou"]) for x in r["shin_lots"]])
        self.draw()

    def b_again(self):
        self.b_res = None
        self.moto = None
        self.qty = ""
        self.riyuu = None
        self.b_err = None
        self.draw()

    async def b_reopen_moto(self):
        no = self.b_res["moto_lot"]["genpinhyo_no"]
        self.b_res = None
        self.riyuu = None
        await self.open_moto(no)

    def draw_bunkatsu(self) -> ft.Control:
        scan = ft.Container(self.scan_row("元ロットの現品票をスキャン", self.open_moto),
                            padding=ft.Padding.symmetric(horizontal=16, vertical=12), border=T.border_bottom())
        if not self.moto:
            body: list[ft.Control] = []
            if self.b_err is not None:
                body.append(C.error_to_panel(self.b_err))
            body.append(C.empty_state("元ロットの現品票を読んでください"))
            return ft.Column([scan, ft.Container(ft.Column(body, spacing=12), padding=16)], spacing=0, expand=True)
        m = self.moto
        left = ft.Container(ft.Column([
            C.txt("元ロット", T.FS_SUB, color=T.SUB, bold=True),
            _no_big(m["genpinhyo_no"], 34, 24, key="moto_no"),
            C.label_value("品目", m.get("hinmoku_mei") or "", sub=_hin(m)),
            C.label_value("数量", f"{C.fmt_qty(m['suuryou'])} {m['tani']}", size=T.FS_H2, bold=True),
            C.label_value("現在ステップ", _step(m), sub=(m.get("koutei") or {}).get("koutei_group_mei")),
            C.label_value("状態", f"{label('BUTSURI_JOUTAI_KBN', m['butsuri_joutai_kbn'])}　"
                                 f"{label('KOUTEI_JOUTAI_KBN', m.get('koutei_joutai_kbn')) if m.get('koutei_joutai_kbn') else ''}"),
            C.label_value("品質状態", _hinshitsu(m)),
            C.label_value("保留", "保留中" if m["horyuu_flg"] else "なし",
                          value_color=T.RED if m["horyuu_flg"] else T.TEXT),
            C.label_value("所在", f"{m.get('shozai_kyoten_cd') or ''} {m.get('shozai_kyoten_mei') or ''}"),
        ], spacing=12, scroll=ft.ScrollMode.AUTO), width=LEFT_W, padding=ft.Padding.all(16), border=T.border_right(), bgcolor=T.PANEL_BG)

        riyuu_btns = [C.button(n, lambda c=c: self.pick_riyuu(c), selected=self.riyuu == c, width=154, size=15,
                               key=f"riyuu_{c}") for c, n in BUNKATSU_RIYUU]
        dec = self.decimal_mode()
        self.qty_text = C.txt(self.qty_disp(), T.FS_QTY, bold=True, align=ft.TextAlign.RIGHT, expand=True,
                              key="kiri_qty")
        qty_box = ft.Container(
            ft.Row([self.qty_text, ft.Container(width=2, height=36, bgcolor=T.TEXT),
                    C.txt(m["tani"], T.FS_SUB, color=T.SUB)], spacing=8,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            width=308, height=70, border=T.border_all(T.PRIMARY, 2), border_radius=T.RADIUS,
            padding=ft.Padding.symmetric(horizontal=14))
        # 高さが 800 未満（960×768 など）ではテンキーと数量の欄を少し低くし、テンキーの最下段まで収める
        short = (self.ctx.page.height or 800) < 800
        if short:
            qty_box.height = 62
        tk: list[ft.Control] = [C.Tenkey(self.b_key, decimal=dec, key_h=54 if short else 62).control]
        if dec:
            tk.append(C.outline_button("クリア", self.b_clear, width=308, key="tk_clear"))
        center = ft.Container(ft.Column([
            C.txt("分割理由", T.FS_SUB, color=T.SUB, bold=True),
            ft.Row(riyuu_btns, spacing=T.GAP, wrap=True, run_spacing=T.GAP, width=318),
            ft.Container(height=0 if short else 4),
            C.txt("切り出す数量", T.FS_SUB, color=T.SUB, bold=True), qty_box, *tk,
        ], spacing=8 if short else 10, scroll=ft.ScrollMode.AUTO), expand=True,
            padding=ft.Padding.symmetric(horizontal=16, vertical=10 if short else 16))
        self.b_right = ft.Container(self.b_right_content(), width=RIGHT_W, padding=ft.Padding.all(16),
                                    border=T.border_left())
        return ft.Column([scan, ft.Row([left, center, self.b_right], spacing=0, expand=True,
                                       vertical_alignment=ft.CrossAxisAlignment.STRETCH)], spacing=0, expand=True)

    def b_right_content(self) -> ft.Control:
        m = self.moto
        moto, kiri, nokori = self.b_values()
        tani = m["tani"]
        info: list[ft.Control] = [
            C.txt("分割後の数量", T.FS_SUB, color=T.SUB, bold=True),
            C.qty_line("元の数量", moto, tani),
            C.qty_line("切り出し（新しい現品票）", kiri if self.qty else "—", tani),
            ft.Container(height=1, bgcolor=T.LINE),
            C.qty_line("残り（元の現品票）", nokori if self.qty else "—", tani, big=True,
                       color=T.RED if self.qty and nokori <= 0 else T.TEXT),
            ft.Container(height=6),
        ]
        if self.qty and kiri > 0:
            if nokori > 0:
                info.append(C.status_line(f"{C.fmt_qty(moto)} ＝ {C.fmt_qty(nokori)} ＋ {C.fmt_qty(kiri)}", "ok",
                                          sub="数量一致"))
            else:
                info.append(C.error_to_panel(GyoumuError("BUNKATSU_SUURYOU_FUSEI", goukei=C.fmt_qty(kiri),
                                                         genzai=C.fmt_qty(moto))))
        if not self.riyuu:
            info.append(C.status_line("分割理由を選んでください", "info", size=T.FS_SUB))
        if self.b_err is not None:
            info.append(C.error_to_panel(self.b_err))
        busy = getattr(self, "b_busy", False)
        btn = C.primary_button("分割して現品票を発行", self.b_touroku, disabled=busy or not self.b_ok(),
                               key="btn_bunkatsu")
        tail: list[ft.Control] = [btn]
        if busy:
            tail.insert(0, C.loading("登録しています"))
        return ft.Column([ft.Column(info, spacing=10, scroll=ft.ScrollMode.AUTO, expand=True), *tail], spacing=12)

    def keifu_rows(self, keifu: dict | None, kind: str) -> list[ft.Control]:
        """後方トレース（深さ1）の辺から「新しい現品票 ← 元ロット」の行を作る（系譜に載ったことの確認）。"""
        if not keifu:
            return [C.status_line("系譜を確かめられませんでした", "warn", size=T.FS_SUB)]
        by_id = {n["lot_id"]: n for n in keifu["nodes"]}
        rows: list[ft.Control] = []
        for e in keifu["edges"]:
            ko, oya = by_id.get(e["ko_lot_id"]), by_id.get(e["oya_lot_id"])
            if not ko or not oya:
                continue
            rows.append(C.list_row(
                ft.Row([C.txt(ko["genpinhyo_no"], T.FS_BODY, bold=True), C.txt("←", T.FS_BODY, color=T.SUB),
                        C.txt(oya["genpinhyo_no"], T.FS_BODY)], spacing=10),
                leading=C.state_icon("ok", 22),
                subtitle=f"{label('HEN_KBN', e['hen_kbn'])}（{kind}）　{C.fmt_dt(e.get('hassei_nichiji'))}",
                key=f"keifu_{oya['genpinhyo_no']}"))
        if not rows:
            rows.append(C.status_line("系譜に元ロットが見つかりません", "error", size=T.FS_SUB))
        return rows

    def to_trace(self, no: str, lot_id=None):
        self.ctx.navigate("/trace", lot_id=lot_id, no=no)

    def draw_b_result(self) -> ft.Control:
        r = self.b_res
        moto = r["moto_lot"]
        shin = r["shin_lots"]
        tani = moto["tani"]
        tbl = C.Table([("現品票", 220), ("数量", 120, "right"), ("扱い", 3)], scroll=False)
        rows = [[C.txt(moto["genpinhyo_no"], T.FS_BODY), C.txt(f"{C.fmt_qty(moto['suuryou'])} {tani}", T.FS_BODY),
                 C.txt(f"元ロット　{C.fmt_qty(r['moto_mae'])} → {C.fmt_qty(moto['suuryou'])}", T.FS_SUB, color=T.SUB)]]
        for s in shin:
            rows.append([C.txt(s["genpinhyo_no"], T.FS_BODY, bold=True),
                         C.txt(f"{C.fmt_qty(s['suuryou'])} {tani}", T.FS_BODY, bold=True),
                         C.txt("新規（切り出し）", T.FS_SUB, color=T.SUB)])
        tbl.set_rows(rows)
        riyuu = dict(BUNKATSU_RIYUU).get(r["riyuu"], "")
        main = ft.Column([
            C.status_line("分割しました。新しい現品票を発行しました。", "ok", size=T.FS_H2),
            ft.Container(height=4),
            C.txt("新しい現品票", T.FS_SUB, color=T.SUB),
            *[_no_big(s["genpinhyo_no"], key=f"shin_no_{i}") for i, s in enumerate(shin)],
            C.txt(f"{shin[0].get('hinmoku_mei') or ''}　{_hin(shin[0])}　数量 {C.fmt_qty(shin[0]['suuryou'])} {tani}",
                  T.FS_BODY + 2),
            ft.Container(height=8),
            tbl.control,
            ft.Container(height=8),
            ft.Row([C.label_value("伝票番号", r["lot_henkan_no"]), C.label_value("分割理由", riyuu or "—")], spacing=48),
            ft.Container(height=8),
            C.txt("系譜", T.FS_SUB, color=T.SUB, bold=True),
            *self.keifu_rows(r.get("keifu"), "分割"),
        ], spacing=6, scroll=ft.ScrollMode.AUTO)
        right = ft.Container(ft.Column([
            C.primary_button("続けて分割", self.b_again, key="btn_b_again"),
            C.outline_button("元ロットをもう一度分割", self.b_reopen_moto, key="btn_b_moto"),
            C.outline_button("トレース照会", lambda: self.to_trace(shin[0]["genpinhyo_no"], shin[0]["lot_id"]),
                             key="btn_b_trace"),
            C.outline_button("ラベル再印刷", lambda: self.reprint(shin[0]["genpinhyo_no"]), key="btn_b_reprint"),
        ], spacing=T.GAP), width=RIGHT_W, padding=ft.Padding.all(16), border=T.border_left(), bgcolor=T.PANEL_BG)
        return ft.Row([ft.Container(main, expand=True, padding=ft.Padding.symmetric(horizontal=36, vertical=24)), right],
                      spacing=0, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    async def reprint(self, no: str):
        r = await C.run_guarded(self.ctx, lambda: genpinhyo.saihakkou(self.db, self.u["user_cd"], no,
                                                                      self.u["kyoten_cd"]))
        if r:
            self.ctx.notify(f"ラベルを印刷しました（{no}、{r['hakkou_kaisuu']}回目）")

    # ------------------------------------------------------------------
    # 統合
    # ------------------------------------------------------------------
    async def t_scan(self, no: str):
        no = no.strip().upper()
        nos = [x["genpinhyo_no"] for x in self.t_lots] + [no]

        async def run():
            return await lot_henkan.tougou_kenshou(self.db, nos, self.u.get("kyoten_cd"))

        async def on_err(ge):
            self.t_err = ge
            self.draw()

        k = await C.run_guarded(self.ctx, run, on_error=on_err)
        if not k:
            return
        new = k["lots"][-1]
        if new["error"]:
            self.t_err = new["error"]
            self.ctx.log("r2a-tougou-ng", no, new["error"]["message"])
        else:
            self.t_lots = k["lots"]
            self.t_err = None
            self.ctx.log("r2a-tougou-add", no, len(self.t_lots), str(k["goukei"]))
        self.draw()

    def t_remove(self, no: str):
        self.t_lots = [x for x in self.t_lots if x["genpinhyo_no"] != no]
        self.t_err = None
        self.draw()

    def t_clear(self):
        self.t_lots = []
        self.t_err = None
        self.draw()

    def t_goukei(self) -> Decimal:
        return sum((_d(x["suuryou"]) for x in self.t_lots), D0)

    def pick_t_riyuu(self, cd: str):
        self.t_riyuu = cd
        self.draw()

    async def t_touroku(self):
        if len(self.t_lots) < 2 or not self.t_riyuu:
            return
        nos = [x["genpinhyo_no"] for x in self.t_lots]
        before = {x["genpinhyo_no"]: x["suuryou"] for x in self.t_lots}
        self.t_busy = True
        self.draw()

        async def run():
            return await lot_henkan.tougou(self.db, self.u["user_cd"], nos, self.u.get("kyoten_cd"),
                                           henkan_riyuu_kbn=self.t_riyuu)

        async def on_err(ge):
            self.t_err = ge

        r = await C.run_guarded(self.ctx, run, on_error=on_err)
        self.t_busy = False
        if r:
            keifu = await C.run_guarded(self.ctx, lambda: trace.koukou_trace(self.db, r["shin_lot"]["genpinhyo_no"],
                                                                             max_depth=1))
            self.t_res = {**r, "before": before, "keifu": keifu, "riyuu": self.t_riyuu}
            self.ctx.log("r2a-tougou", r["lot_henkan_no"], r["shin_lot"]["genpinhyo_no"], str(r["shin_lot"]["suuryou"]),
                         nos)
        self.draw()

    def t_again(self):
        self.t_res = None
        self.t_riyuu = None
        self.t_lots = []
        self.t_err = None
        self.draw()

    def draw_tougou(self) -> ft.Control:
        scan = ft.Container(self.scan_row("統合する現品票をスキャン", self.t_scan),
                            padding=ft.Padding.symmetric(horizontal=16, vertical=12), border=T.border_bottom())
        # 幅が狭い（本文 1100 未満）ときは「品質」「製品BOP」の列を出さない（混載の条件なので右の欄に同じ値が出る）
        wide = (self.ctx.page.width or 1280) >= 1100
        cols = [("", 34), ("現品票番号", 210 if wide else 196), ("品目", 3), ("数量", 110 if wide else 96, "right"),
                ("工程", 3)] + ([("品質", 90), ("製品BOP", 2)] if wide else []) + [("", 64)]
        tbl = C.Table(cols, scroll=True)
        rows = []
        for i, x in enumerate(self.t_lots):
            rows.append([
                C.state_icon("ok", 22),
                C.txt(x["genpinhyo_no"], T.FS_BODY, bold=i == 0),
                C.txt(f"{x.get('hinmoku_mei') or ''}\n{_hin(x)}", T.FS_SUB, max_lines=2),
                C.txt(f"{C.fmt_qty(x['suuryou'])} {x['tani']}", T.FS_BODY),
                C.txt(_step(x), T.FS_SUB),
            ] + ([
                C.txt(_hinshitsu(x), T.FS_SUB),
                C.txt(f"{x.get('bop_itm_cd') or '—'}{'　版' + str(x['bop_han']) if x.get('bop_han') else ''}", T.FS_SUB),
            ] if wide else []) + [
                C.icon_button(ft.Icons.CLOSE, lambda n=x["genpinhyo_no"]: self.t_remove(n), tooltip="外す", box=52,
                              key=f"rm_{i}"),
            ])
        tbl.set_rows(rows, keys=[x["genpinhyo_no"] for x in self.t_lots], empty_text="統合する現品票を2枚以上読んでください")
        msg: list[ft.Control] = []
        if self.t_err is not None:
            msg.append(ft.Container(C.error_to_panel(self.t_err), padding=ft.Padding.only(bottom=8)))
        center = ft.Container(ft.Column([*msg, tbl.control], spacing=0, expand=True), expand=True,
                              padding=ft.Padding.all(16))
        n = len(self.t_lots)
        tani = self.t_lots[0]["tani"] if self.t_lots else ""
        busy = getattr(self, "t_busy", False)
        info: list[ft.Control] = [
            C.txt("統合後", T.FS_SUB, color=T.SUB, bold=True),
            C.qty_line("現品票", f"{n}", "枚"),
            C.qty_line("合計数量", self.t_goukei(), tani, big=True),
        ]
        if self.t_lots:
            b = self.t_lots[0]
            info += [ft.Container(height=1, bgcolor=T.LINE),
                     C.label_value("品目", b.get("hinmoku_mei") or "", sub=_hin(b)),
                     C.label_value("製品BOP", f"{b.get('bop_itm_cd') or '—'}{'　版' + str(b['bop_han']) if b.get('bop_han') else ''}"),
                     C.label_value("工程", _step(b)),
                     C.label_value("品質状態", _hinshitsu(b))]
        if n >= 2:
            info.append(C.status_line("混載できます", "ok", size=T.FS_SUB))
        # 統合理由は登録ボタンのすぐ上に固定で置く（右の欄の情報が多いときもスクロールに隠れないように）
        tail: list[ft.Control] = [
            ft.Container(height=1, bgcolor=T.LINE),
            ft.Row([C.txt("統合理由", T.FS_SUB, color=T.SUB, bold=True)]
                   + ([C.txt("選んでください", T.FS_SUB, color=T.SUB)] if not self.t_riyuu else []), spacing=10),
            ft.Row([C.button(nm, lambda c=c: self.pick_t_riyuu(c), selected=self.t_riyuu == c, expand=1, size=15,
                             key=f"t_riyuu_{c}") for c, nm in TOUGOU_RIYUU], spacing=T.GAP),
        ]
        if busy:
            tail.append(C.loading("登録しています"))
        tail += [C.primary_button("統合して現品票を発行", self.t_touroku, disabled=busy or n < 2 or not self.t_riyuu,
                                  key="btn_tougou"),
                 C.outline_button("すべて外す", self.t_clear, disabled=busy or n == 0, key="btn_t_clear")]
        right = ft.Container(ft.Column([ft.Column(info, spacing=10, scroll=ft.ScrollMode.AUTO, expand=True), *tail],
                                       spacing=T.GAP), width=RIGHT_W, padding=ft.Padding.all(16), border=T.border_left(), bgcolor=T.PANEL_BG)
        return ft.Column([scan, ft.Row([center, right], spacing=0, expand=True,
                                       vertical_alignment=ft.CrossAxisAlignment.STRETCH)], spacing=0, expand=True)

    def draw_t_result(self) -> ft.Control:
        r = self.t_res
        s = r["shin_lot"]
        tani = s["tani"]
        tbl = C.Table([("現品票", 220), ("統合前", 120, "right"), ("統合後", 120, "right"), ("扱い", 2)], scroll=False)
        rows = [[C.txt(m["genpinhyo_no"], T.FS_BODY), C.txt(C.fmt_qty(r["before"].get(m["genpinhyo_no"])), T.FS_BODY),
                 C.txt(C.fmt_qty(m["suuryou"]), T.FS_BODY),
                 C.txt(label("BUTSURI_JOUTAI_KBN", m["butsuri_joutai_kbn"]), T.FS_SUB, color=T.SUB)]
                for m in r["moto_lots"]]
        rows.append([C.txt(s["genpinhyo_no"], T.FS_BODY, bold=True), C.txt("", T.FS_BODY),
                     C.txt(C.fmt_qty(s["suuryou"]), T.FS_BODY, bold=True), C.txt("新規（統合）", T.FS_SUB, color=T.SUB)])
        tbl.set_rows(rows)
        main = ft.Column([
            C.status_line("統合しました。新しい現品票を発行しました。", "ok", size=T.FS_H2),
            ft.Container(height=4),
            C.txt("新しい現品票", T.FS_SUB, color=T.SUB),
            _no_big(s["genpinhyo_no"], key="shin_no_t"),
            C.txt(f"{s.get('hinmoku_mei') or ''}　{_hin(s)}　数量 {C.fmt_qty(s['suuryou'])} {tani}", T.FS_BODY + 2),
            ft.Container(height=8),
            tbl.control,
            ft.Container(height=8),
            ft.Row([C.label_value("伝票番号", r["lot_henkan_no"]),
                    C.label_value("統合理由", dict(TOUGOU_RIYUU).get(r.get("riyuu"), "—"))], spacing=48),
            ft.Container(height=8),
            C.txt("系譜", T.FS_SUB, color=T.SUB, bold=True),
            *self.keifu_rows(r.get("keifu"), "統合"),
        ], spacing=6, scroll=ft.ScrollMode.AUTO)
        right = ft.Container(ft.Column([
            C.primary_button("続けて統合", self.t_again, key="btn_t_again"),
            C.outline_button("トレース照会", lambda: self.to_trace(s["genpinhyo_no"], s["lot_id"]), key="btn_t_trace"),
            C.outline_button("ラベル再印刷", lambda: self.reprint(s["genpinhyo_no"]), key="btn_t_reprint"),
        ], spacing=T.GAP), width=RIGHT_W, padding=ft.Padding.all(16), border=T.border_left(), bgcolor=T.PANEL_BG)
        return ft.Row([ft.Container(main, expand=True, padding=ft.Padding.symmetric(horizontal=36, vertical=24)), right],
                      spacing=0, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH)


async def build(ctx, params: dict) -> ft.Control:
    s = BunkatsuTougou(ctx, params)
    if not s.start_no and s.start_lot_id and s.mode == "bunkatsu":
        from genpin.services import trace as _trace

        s.start_no = await C.run_guarded(ctx, lambda: _trace.genpinhyo_no_of(ctx.db, s.start_lot_id))
    if s.start_no and s.mode == "bunkatsu":
        await s.open_moto(s.start_no)
    if s.mode == "torikeshi":
        await s.open_torikeshi()
    s.draw()
    s.root.data = {"on_mount": s.focus}
    return s.root
