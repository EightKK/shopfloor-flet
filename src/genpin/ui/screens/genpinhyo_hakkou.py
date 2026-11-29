"""現品票発行（仕掛開始）：製品BOP（版）と品目を選び、数量と任意の外部指示番号を入れて発行する。

左＝製品BOP（版）と品目の選択、中央＝数量（テンキー）と外部指示番号、右＝最初のステップ・実施拠点と「現品票を発行」。
発行後は現品票番号を大きく出す（ラベルの印刷は「ラベルを印刷しました」の表示だけ）。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

import flet as ft

from genpin.schema import codes
from genpin.services import genpinhyo, master

from .. import components as C
from .. import theme as T

ROUTE = "/genpinhyo-hakkou"
TITLE = "現品票発行"
GROUP = "実行"
ORDER = 10
ICON = ft.Icons.NEW_LABEL_OUTLINED
KENGEN = [("GENPINHYO", "WRITE")]   # 権限で出し分けるときに必要な権限（どれか1つ。services/kengen.py）
TERMINAL = True


class Hakkou:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.bops: list[dict] = []
        self.bop_id: int | None = int(params["bop"]) if params.get("bop", "").isdigit() else None
        self.bop: dict | None = None
        self.items: list[dict] = []
        self.item_id: int | None = None
        self.first: dict | None = None
        self.qty = ""
        self.result: dict | None = None
        self.error = None
        self.show_all = False   # 承認済以外の版（廃止・作成中）も並べるか。選べないので既定は出さない
        self.gaibu = C.text_input("", hint="既存の指示番号（任意）", width=308, key="gaibu_shiji_no")
        self.root = ft.Container(expand=True)

    # ---- データ ----
    async def load(self):
        hj = self.ctx.user.get("houjin_cd")
        self.bops = await master.seihin_bop_list(self.ctx.db, hj)
        self.hinmoku = {(h["itm_cd"], h["sub1"] or ""): h for h in await master.hinmoku_list(self.ctx.db, houjin_cd=hj)}
        if self.bop_id is None:
            ok = [b for b in self.bops if b["joutai_kbn"] == "APPROVED"]
            self.bop_id = ok[0]["seihin_bop_id"] if ok else None
        await self.select_bop(self.bop_id, draw=False)

    async def select_bop(self, bop_id, draw=True):
        self.bop_id = bop_id
        self.bop = self.first = None
        self.items = []
        self.item_id = None
        self.error = None
        if bop_id is not None:
            self.bop = await master.seihin_bop_shousai(self.ctx.db, bop_id)
            usages = sorted(self.bop.get("shiyou_kasho") or [], key=lambda u: u["shiyou_jun"])
            if usages and usages[0]["steps"]:
                st = sorted(usages[0]["steps"], key=lambda s: s["step_no"])[0]
                self.first = {**st, "koutei_group_mei": usages[0]["koutei_group_mei"], "hyoujun_lt": usages[0]["hyoujun_lt"]}
                seen = set()
                for kbn, rows in (("投入", st.get("tounyuu") or []), ("産出", st.get("sanshutsu") or [])):
                    for r in rows:
                        h = self.hinmoku.get((r["itm_cd"], r["sub1"] or ""))
                        if h and h["hinmoku_id"] not in seen:
                            seen.add(h["hinmoku_id"])
                            self.items.append({**h, "kbn": kbn})
            if not self.items:  # 品目割当が無い BOP は製品BOPの品目そのもの
                h = self.hinmoku.get((self.bop["itm_cd"], self.bop["sub1"] or ""))
                if h:
                    self.items.append({**h, "kbn": ""})
            if len(self.items) >= 1:
                self.item_id = self.items[0]["hinmoku_id"]
        if draw:
            self.draw()
            self.ctx.log("bop", bop_id)

    def item(self) -> dict | None:
        return next((i for i in self.items if i["hinmoku_id"] == self.item_id), None)

    def qty_value(self) -> Decimal | None:
        try:
            q = Decimal(self.qty)
        except (InvalidOperation, ValueError):
            return None
        return q if q > 0 else None

    # ---- 操作 ----
    def toggle_all(self):
        self.show_all = not self.show_all
        self.draw()

    def pick_item(self, hid):
        self.item_id = hid
        self.error = None
        self.draw()

    def key(self, k: str):
        """テンキー：数の文字と右の欄だけを書き換える（テンキーは作り直さない）。"""
        self.qty = C.Tenkey.apply(self.qty, k, 7)
        self.error = None
        if self.result or not hasattr(self, "qty_text"):
            self.draw()
            return
        self.qty_text.value = C.fmt_qty(self.qty) if self.qty else ""
        self.right_box.content = self.right_content()
        for c in (self.qty_text, self.right_box):
            try:
                c.update()
            except Exception:  # noqa: BLE001
                pass

    async def hakkou(self):
        it, q = self.item(), self.qty_value()
        if not (self.bop and it and q):
            return

        async def run():
            return await genpinhyo.hakkou(self.ctx.db, self.ctx.user["user_cd"], seihin_bop_id=self.bop_id,
                                          hinmoku_id=it["hinmoku_id"], suuryou=q, kyoten_cd=self.ctx.user["kyoten_cd"],
                                          gaibu_shiji_no=(self.gaibu.value or "").strip() or None)

        async def on_err(ge):
            self.error = ge
            self.draw()

        r = await C.run_guarded(self.ctx, run, on_error=on_err)
        if r:
            self.result = {**r, "gaibu": (self.gaibu.value or "").strip(), "item": it, "qty": q, "bop": self.bop}
            self.ctx.log("hakkou", r["genpinhyo_no"], str(q))
            self.draw()

    async def saihakkou(self):
        no = self.result["genpinhyo_no"]
        r = await C.run_guarded(self.ctx, lambda: genpinhyo.saihakkou(self.ctx.db, self.ctx.user["user_cd"], no,
                                                                      self.ctx.user["kyoten_cd"]))
        if r:
            self.ctx.notify(f"ラベルを印刷しました（{no}、{r['hakkou_kaisuu']}回目）")

    def again(self):
        self.result = None
        self.qty = ""
        self.gaibu.value = ""
        self.draw()

    # ---- 描画 ----
    def draw(self):
        self.root.content = self.draw_result() if self.result else self.draw_form()
        try:
            self.root.update()
        except Exception:  # noqa: BLE001  (まだページに載っていない)
            pass

    def draw_form(self) -> ft.Control:
        u = self.ctx.user
        # 左：製品BOP と品目
        bop_rows = []
        n_hoka = sum(1 for b in self.bops if b["joutai_kbn"] != "APPROVED")
        for b in self.bops:
            ok = b["joutai_kbn"] == "APPROVED"
            if not ok and not self.show_all:
                continue
            bop_rows.append(C.list_row(
                C.txt(f"{b['itm_cd']} {b['sub1'] or ''}".strip() + f"　版{b['han']}", T.FS_BODY, bold=True,
                      color=T.TEXT if ok else T.FAINT),
                subtitle=f"{b['hinmoku_mei']}　{codes.label('HAN_JOUTAI_KBN', b['joutai_kbn']) or b['joutai_kbn']}",
                selected=b["seihin_bop_id"] == self.bop_id,
                on_click=(lambda i=b["seihin_bop_id"]: self.select_bop(i)) if ok else None,
                key=f"bop_{b['seihin_bop_id']}"))
        item_rows = [C.list_row(C.txt(f"{i['itm_cd']} {i['sub1'] or ''}".strip(), T.FS_BODY, bold=True),
                                subtitle=f"{i['hinmoku_mei']}　{i['kbn']}".rstrip(),
                                trailing=C.txt(i["kijun_tani"], T.FS_SUB, color=T.SUB),
                                selected=i["hinmoku_id"] == self.item_id,
                                on_click=lambda h=i["hinmoku_id"]: self.pick_item(h), key=f"item_{i['itm_cd']}")
                     for i in self.items]
        if n_hoka:
            bop_rows.append(C.button(f"承認済だけにする" if self.show_all else f"廃止・作成中の版も見る（{n_hoka}）",
                                     self.toggle_all, kind="text", height=36, size=T.FS_SMALL, key="bop_all"))
        left = ft.Container(ft.Column([
            C.txt("① 作る製品（製品BOP の版）", T.FS_SUB, color=T.SUB, bold=True),
            ft.Column(bop_rows, spacing=0),
            ft.Container(height=8),
            C.txt("② 最初の工程に入れる品目", T.FS_SUB, color=T.SUB, bold=True),
            ft.Column(item_rows or [C.empty_state("製品BOPを選んでください")], spacing=0),
        ], spacing=6, scroll=ft.ScrollMode.AUTO), width=320, padding=ft.Padding.all(16), border=T.border_right(), bgcolor=T.PANEL_BG)

        # 中央：数量と外部指示番号
        it = self.item()
        tani = it["kijun_tani"] if it else ""
        self.qty_text = C.txt(C.fmt_qty(self.qty) if self.qty else "", T.FS_QTY, bold=True, align=ft.TextAlign.RIGHT,
                              expand=True, key="qty_value")
        qty_box = ft.Container(
            ft.Row([self.qty_text,
                    ft.Container(width=2, height=36, bgcolor=T.TEXT), C.txt(tani, T.FS_SUB, color=T.SUB)],
                   spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            width=308, height=70, border=T.border_all(T.PRIMARY, 2), border_radius=T.RADIUS,
            padding=ft.Padding.symmetric(horizontal=14))
        center = ft.Container(ft.Column([
            C.txt("③ 数量", T.FS_SUB, color=T.SUB, bold=True), qty_box, C.Tenkey(self.key).control,
            ft.Container(height=6),
            C.txt("外部指示番号", T.FS_SUB, color=T.SUB, bold=True), self.gaibu,
        ], spacing=10, horizontal_alignment=ft.CrossAxisAlignment.START, scroll=ft.ScrollMode.AUTO),
            expand=True, padding=ft.Padding.all(16), alignment=ft.Alignment.TOP_CENTER)

        self.right_box = ft.Container(self.right_content(), width=280, padding=ft.Padding.all(16), border=T.border_left(), bgcolor=T.PANEL_BG)
        return ft.Row([left, center, self.right_box], spacing=0, expand=True,
                      vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    def right_content(self) -> ft.Control:
        """右：最初のステップ・実施拠点と「現品票を発行」。"""
        u = self.ctx.user
        it = self.item()
        info: list[ft.Control] = []
        if self.first:
            f = self.first
            info += [
                C.label_value("最初のステップ", f"{f['step_no']} {f['koutei_mei']}", sub=f["koutei_group_mei"]),
                C.label_value("実施拠点", f"{f['jisshi_kyoten_cd']} {f['jisshi_kyoten_mei']}"),
            ]
            if f["jisshi_kyoten_cd"] != u.get("kyoten_cd"):
                info.append(C.status_line(f"この端末は {u.get('kyoten_cd')}", "warn", size=T.FS_SUB))
        if self.bop:
            info.append(C.label_value("製品BOP", f"{self.bop['itm_cd']} {self.bop['sub1'] or ''}　版{self.bop['han']}"))
        if it:
            info.append(C.label_value("品目", it["hinmoku_mei"], sub=f"{it['itm_cd']} {it['sub1'] or ''}".strip()))
        info.append(C.label_value("発行拠点", f"{u.get('kyoten_cd')} {u.get('kyoten_mei')}"))
        if self.error is not None:
            info.append(C.error_to_panel(self.error))
        ok = bool(self.bop and it and self.qty_value())
        tail: list[ft.Control] = []
        if not ok:   # 押せない理由（足りない入力を1つだけ）
            tail.append(C.next_step("作る製品を選んでください" if not (self.bop and it) else "数量を入れると発行できます",
                                    key="tsugi"))
        tail.append(C.primary_button("現品票を発行", self.hakkou, disabled=not ok, key="btn_hakkou"))
        return ft.Column([ft.Column(info, spacing=12, scroll=ft.ScrollMode.AUTO, expand=True), *tail], spacing=12)

    def draw_result(self) -> ft.Control:
        r = self.result
        it = r["item"]
        k = r["koutei"]
        rows = [
            C.label_value("品目", it["hinmoku_mei"], sub=f"{it['itm_cd']} {it['sub1'] or ''}".strip()),
            C.label_value("数量", f"{C.fmt_qty(r['qty'])} {it['kijun_tani']}", size=T.FS_H2, bold=True),
            C.label_value("製品BOP", f"{r['bop']['itm_cd']} {r['bop']['sub1'] or ''}　版{r['bop']['han']}"),
            C.label_value("最初のステップ", f"{k['step_no']} {k['koutei_mei']}　{k['jisshi_kyoten_cd']} {k['jisshi_kyoten_mei']}"),
        ]
        if r.get("gaibu"):
            rows.append(C.label_value("外部指示番号", r["gaibu"]))
        main = ft.Column([
            C.status_line("発行しました。ラベルを印刷しました。", "ok", size=T.FS_H2),
            C.next_step("ラベルを現物に付け、最初の工程に着手します", key="tsugi"),
            ft.Container(height=6),
            C.txt("現品票", T.FS_SUB, color=T.SUB),
            C.genpin_no(r["genpinhyo_no"], 32, key="result_no"),
            ft.Container(height=6),
            ft.Column(rows, spacing=14),
        ], spacing=6, scroll=ft.ScrollMode.AUTO)
        right = ft.Container(ft.Column([
            C.primary_button("工程実績入力へ", lambda: self.ctx.navigate("/koutei-jisseki", no=r["genpinhyo_no"]),
                             key="btn_to_jisseki"),
            C.outline_button("続けて発行", self.again, key="btn_again"),
            C.outline_button("ラベル再印刷", self.saihakkou, key="btn_reprint"),
        ], spacing=T.GAP), width=300, padding=ft.Padding.all(16), border=T.border_left(), bgcolor=T.PANEL_BG)
        return ft.Row([ft.Container(main, expand=True, padding=ft.Padding.symmetric(horizontal=40, vertical=28)), right],
                      spacing=0, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH)


async def build(ctx, params: dict) -> ft.Control:
    h = Hakkou(ctx, params)
    await h.load()
    h.draw()
    return h.root
