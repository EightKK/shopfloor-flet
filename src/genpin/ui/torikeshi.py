"""取引の取消の入口（出荷・受入・移動の出発／到着・人が行った分割／統合。DESIGN_NOTES 222〜226）。

移動・出荷・受入の画面（出荷・受入・出発・到着）と分割・統合の画面（分割・統合）が、取引を行った画面の中に置く。
形は品質・訂正の「完了の取消」にそろえる：候補の一覧（取り消せないものは理由つきで押せない）→ 確認（取り消すと何が戻るか
＝idou.torikeshi_kakunin の結果と、必須の理由）→ 実行（idou.torikeshi）→ 通知と一覧の引き直し。
下に「取り消した取引」（取消の札と理由。idou.torikeshi_rireki）を出す。

権限（DESIGN_NOTES 222）：取消は承認の操作。出荷・受入・移動は IDOU の承認、分割・統合は LOT_HENKAN の承認。サンプルの
権限表に機能の承認を持つロールが無いので、完了の取消と同じく班長（KOUTEI_JISSEKI の承認）でもよい。権限で画面を出し分ける
設定のときだけ確かめる（受注・かんばんの登録の出し分けと同じ）。
"""
from __future__ import annotations

from typing import Any, Callable

import flet as ft

from genpin.services import idou, master
from genpin.services.kengen import kengen_ari

from . import components as C
from . import theme as T

KENGEN_IDOU_TORIKESHI: list[tuple[str, str]] = [("IDOU", "APPROVE"), ("KOUTEI_JISSEKI", "APPROVE")]
KENGEN_HENKAN_TORIKESHI: list[tuple[str, str]] = [("LOT_HENKAN", "APPROVE"), ("KOUTEI_JISSEKI", "APPROVE")]
IDOU_SHUBETSU = ["SHUKKA", "UKEIRE", "SHUPPATSU", "TOUCHAKU"]
HENKAN_SHUBETSU = ["HENKAN"]
KENSUU = 10   # 種類ごとの候補の数（候補ごとに取消を試すので多くしない）
# 種類の絞り込みボタンの幅（すべて＋4 種類と間隔が、1280px 幅の左の欄の内容の幅 約535px に 1 段で収まる）
FILT_W_ALL, FILT_W = 60, 104
TZ_HOURS = {"Asia/Tokyo": 9, "Asia/Bangkok": 7}


def torikeshi_kengen(ctx, hitsuyou: list[tuple[str, str]]) -> bool:
    """取消の入口を出すか（権限で画面を出し分ける設定のときだけ利用者の権限で決める。DESIGN_NOTES 222）。"""
    return not ctx.kengen_mode or kengen_ari((ctx.user or {}).get("kengen"), hitsuyou)


def _key(r: dict) -> str:
    return f"{r['shubetsu']}:{r['no']}"


def _nos(nos: list, n: int = 3) -> str:
    nos = list(nos or [])
    return "、".join(nos[:n]) + (f" ほか{len(nos) - n}" if len(nos) > n else "")


def kekka_bun(shubetsu: str, k: dict | None, *, kako: bool = False) -> str:
    """取消で何が戻るか（確認＝これから、通知＝kako=True）。k は torikeshi_kakunin の 'kekka' か torikeshi の戻り値。"""
    if not k:
        return ""
    parts: list[str] = []

    def v(mirai: str, sumi: str) -> str:
        return sumi if kako else mirai

    if shubetsu == "SHUKKA":
        lots = _nos([x["genpinhyo_no"] for x in k.get("lots") or []])
        if k.get("shin_shukka_no"):
            parts.append(f"ロット {lots} は出荷場のまま、" + v("準備中の出荷（確定の前）に戻します",
                                                        f"準備中の出荷 {k['shin_shukka_no']} に戻しました"))
        else:
            parts.append(f"ロット {lots} を" + v("出荷の前に戻します", "出荷の前に戻しました"))
        if k.get("juchu_nos"):
            parts.append(f"受注 {'、'.join(k['juchu_nos'])} の引当は出荷準備中に" + v("戻ります", "戻りました"))
    elif shubetsu == "UKEIRE":
        parts.append(f"現品票 {k.get('genpinhyo_no')} を" + v("無効にします", "無効にしました") + "（ラベルを回収してください）")
        if k.get("shukka_no"):
            parts.append(f"出荷 {k['shukka_no']} は未受入に" + v("戻ります", "戻りました"))
    elif shubetsu == "SHUPPATSU":
        lot = k.get("lot") or {}
        parts.append(f"ロット {lot.get('genpinhyo_no')} を出発の前（{lot.get('shozai_kyoten_cd') or ''}）に"
                     + v("戻し、伝票を取消にします", "戻しました"))
    elif shubetsu == "TOUCHAKU":
        lot = k.get("lot") or {}
        parts.append(f"ロット {lot.get('genpinhyo_no')} を輸送中に" + v("戻します", "戻しました"))
    elif shubetsu == "HENKAN":
        lots = _nos([x["genpinhyo_no"] for x in k.get("lots") or []])
        parts.append(f"ロット {lots} を元に" + v("戻します", "戻しました"))
        if k.get("mukou_lots"):
            parts.append(f"現品票 {_nos(k['mukou_lots'])} を" + v("無効にします", "無効にしました") + "（ラベルを回収してください）")
    if k.get("jidou_kaijo") and not kako:
        parts.append(f"受注の引当 {len(k['jidou_kaijo'])} 件を自動で外します")
    return "。".join(parts) + "。"


class TorikeshiPanel:
    """取消の候補・確認・実行と、取り消した取引（画面に組み込む部品）。

        self.tk = TorikeshiPanel(ctx, IDOU_SHUBETSU, redraw=self.draw)
        await self.tk.load()
        body = self.tk.view(narrow=...)     # SAP Fiori風は self.tk.view_fiori(back=...)
    """

    def __init__(self, ctx, shubetsu: list[str], *, redraw: Callable[[], Any], filt: str | None = None,
                 sel: str | None = None):
        self.ctx = ctx
        self.db = ctx.db
        self.shubetsu = list(shubetsu)
        self.redraw = redraw
        self.filt: str | None = filt if filt in self.shubetsu else None
        self.sel_no: str | None = sel          # 開いたときに選んでおく番号（倉庫から来たとき）
        self.kouho: list[dict] = []
        self.rireki: list[dict] = []
        self.sel: str | None = None
        self.err = None
        self.result: str | None = None
        self.tz = 9
        self.tz_kyoten: str | None = None

    @property
    def kyoten(self) -> str | None:
        return (self.ctx.user or {}).get("kyoten_cd")

    # ---------------------------------------------------------------- データ
    async def load(self):
        kyoten = self.kyoten
        rows: list[dict] = []
        if kyoten and self.tz_kyoten != kyoten:   # 日時は拠点の時刻で出す
            k = next((x for x in await master.kyoten_list(self.db) if x["kyoten_cd"] == kyoten), {})
            self.tz, self.tz_kyoten = TZ_HOURS.get(k.get("timezone"), 9), kyoten
        if kyoten:
            for sb in ([self.filt] if self.filt else self.shubetsu):
                rows += await idou.torikeshi_kouho(self.db, kyoten, shubetsu=sb, kensuu=KENSUU)
            self.rireki = await idou.torikeshi_rireki(self.db, kyoten, shubetsu=self.shubetsu, kensuu=KENSUU)
        else:
            self.rireki = []
        rows.sort(key=lambda r: (str(r["nichiji"] or ""), r["no"]), reverse=True)
        self.kouho = rows
        if self.sel_no:
            hit = next((r for r in rows if r["no"] == self.sel_no and r["kanou"]), None)
            self.sel = _key(hit) if hit else None
            self.sel_no = None
        elif self.sel and not any(_key(r) == self.sel and r["kanou"] for r in rows):
            self.sel = None
        self.ctx.log("torikeshi-kouho", {"kyoten": kyoten, "filt": self.filt, "n": len(rows),
                                         "kanou": sum(1 for r in rows if r["kanou"]), "rireki": len(self.rireki)})

    def row(self) -> dict | None:
        return next((r for r in self.kouho if _key(r) == self.sel), None)

    def dt(self, v) -> str:
        return C.fmt_dt(v, self.tz, "%m/%d %H:%M") if v else "—"

    async def pick(self, k: str):
        r = next((x for x in self.kouho if _key(x) == k), None)
        if not r or not r["kanou"]:
            return
        self.sel, self.err, self.result = k, None, None
        self.redraw()

    async def set_filt(self, sb: str | None):
        self.filt, self.sel, self.err = sb, None, None
        await C.run_guarded(self.ctx, self.load)
        self.redraw()

    # ---------------------------------------------------------------- 確認と実行
    async def ask(self):
        """取消を確かめ（何も記録しない）、取り消すと何が戻るかと理由の欄のダイアログを出す。"""
        r = self.row()
        if not r:
            return

        async def on_err(ge):
            self.err = ge
            self.redraw()

        c = await C.run_guarded(self.ctx, lambda: idou.torikeshi_kakunin(self.db, r["shubetsu"], r["no"]), on_error=on_err)
        if c is None:
            return
        if not c["kanou"]:
            self.err = c["error"]
            await self.load()
            self.redraw()
            return
        slot = ft.Container()

        async def ok():
            v = (riyuu.value or "").strip()
            if not v:
                return
            C.close_dialog(self.ctx)
            await self.jikkou(r, v)

        def ok_btn(on: bool) -> ft.Control:
            return C.button("取り消す", ok, kind="danger", width=180, height=T.BTN_H, disabled=not on, key="dlg_ok")

        def changed(v: str):
            slot.content = ok_btn(bool(v.strip()))
            try:
                slot.update()
            except Exception:  # noqa: BLE001  (まだページに載っていない)
                pass

        riyuu = C.text_input("", hint="取消の理由（必須）", key="torikeshi_riyuu", on_change=changed)
        slot.content = ok_btn(False)
        content = ft.Column([
            C.txt(f"{r['shubetsu_mei']} {r['no']}（{self.dt(r['nichiji'])}　{r['naiyou']}）を取り消します。", T.FS_BODY,
                  bold=True),
            C.txt(kekka_bun(r["shubetsu"], c["kekka"]), T.FS_BODY, key="torikeshi_kekka"),
            C.txt("取消の理由", T.FS_SUB, color=T.SUB, bold=True),
            riyuu,
        ], spacing=10, tight=True)
        self.ctx.page.show_dialog(ft.AlertDialog(
            modal=True, title=C.txt(f"{r['shubetsu_mei']}の取消", T.FS_H2, bold=True),
            content=ft.Container(content, width=560),
            actions=[C.outline_button("やめる", lambda: C.close_dialog(self.ctx), width=140, key="dlg_cancel"), slot],
            actions_alignment=ft.MainAxisAlignment.END, shape=ft.RoundedRectangleBorder(radius=T.RADIUS_CARD),
            bgcolor=T.SURFACE))
        self.ctx.log("torikeshi-kakunin", {"shubetsu": r["shubetsu"], "no": r["no"]})

    async def jikkou(self, r: dict, riyuu: str) -> dict | None:
        """取り消す（理由が空なら何もしない）。結果を通知し、候補と取り消した取引を引き直す。"""
        riyuu = (riyuu or "").strip()
        if not riyuu:
            return None

        async def on_err(ge):
            self.err = ge

        self.err, self.result = None, None
        res = await C.run_guarded(self.ctx, lambda: idou.torikeshi(self.db, self.ctx.user["user_cd"], r["shubetsu"],
                                                                   r["no"], riyuu=riyuu), on_error=on_err)
        if res is not None:
            self.ctx.log("torikeshi-torihiki", {"shubetsu": r["shubetsu"], "no": r["no"],
                                                "kaijo": len(res.get("jidou_kaijo") or [])})
            self.result = f"{r['shubetsu_mei']} {r['no']} を取り消しました。" + kekka_bun(r["shubetsu"], res, kako=True)
            self.ctx.notify(self.result + C.jidou_kaijo_bun(res.get("jidou_kaijo")), "warn")
            self.sel = None
        await C.run_guarded(self.ctx, self.load)
        self.redraw()
        return res

    # ---------------------------------------------------------------- 描画の部品
    def filt_buttons(self) -> list[ft.Control]:
        if len(self.shubetsu) < 2:
            return []
        items = [(None, "すべて")] + [(s, idou.TORIKESHI_SHUBETSU[s]) for s in self.shubetsu]
        return [C.button(lbl, (lambda s=s: self.set_filt(s)), selected=self.filt == s, height=52, size=T.FS_SUB + 1,
                         width=FILT_W_ALL if s is None else FILT_W, key=f"tk_filt_{s or 'all'}") for s, lbl in items]

    def kouho_list(self) -> ft.Control:
        rows: list[ft.Control] = []
        for i, r in enumerate(self.kouho):
            k = _key(r)
            dis = not r["kanou"]
            e = r.get("error") or {}
            # 理由は行数で切らず全文を折り返して出す（切ると取り消せない理由が読めず、タッチ端末にはツールチップも無い）
            below = (C.txt(e.get("message") or "", T.FS_SMALL, color=T.ORANGE if e.get("level") == "WARN" else T.RED,
                           key=f"tk_why_{i}") if dis and e else None)
            title = ft.Row([C.badge(r["shubetsu_mei"], "neutral"),
                            C.txt(r["no"], T.FS_BODY, bold=True, color=T.FAINT if dis else None, no_wrap=True)],
                           spacing=8, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)
            rows.append(C.list_row(title, leading=C.state_icon("ng" if dis else "ok", 22),
                                   subtitle=f"{self.dt(r['nichiji'])}　{r['naiyou']}　{_nos(r['genpinhyo_nos'])}",
                                   below=below, selected=k == self.sel,
                                   on_click=None if dis else (lambda kk=k: self.pick(kk)), key=f"tk_{i}"))
        if not rows:
            rows.append(C.empty_state("取り消せる取引はありません"))
        return ft.Column(rows, spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)

    def rireki_rows(self) -> list[ft.Control]:
        out: list[ft.Control] = []
        for i, r in enumerate(self.rireki):
            out.append(C.list_row(
                ft.Row([C.badge("取消", "warn"), C.txt(f"{r['shubetsu_mei']} {r['no']}", T.FS_SUB, bold=True)],
                       spacing=8, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                subtitle=f"{self.dt(r['torikeshi_nichiji'])}　{r['torikeshisha'] or ''}　{_nos(r['genpinhyo_nos'], 2)}",
                below=C.txt(f"理由：{r['riyuu'] or '—'}", T.FS_SMALL, color=T.SUB, max_lines=2),
                key=f"tk_rireki_{i}"))
        if not out:
            out.append(C.txt("取り消した取引はありません", T.FS_SUB, color=T.SUB))
        return out

    def do_button(self) -> ft.Control:
        return C.button("取り消す", self.ask, kind="danger", height=T.BTN_H_MAIN, width=220, disabled=self.row() is None,
                        icon=ft.Icons.UNDO, key="btn_torikeshi")

    def detail_lines(self) -> list[ft.Control]:
        """選んだ取引（標準の右の欄）。選んでいなければ次の一歩。"""
        r = self.row()
        if not r:
            return [C.next_step("取り消す取引を選んでください", key="tk_tsugi")]
        return [C.txt(f"{r['shubetsu_mei']} {r['no']}", T.FS_H2 - 2, bold=True, key="tk_sel"),
                C.label_value("日時", self.dt(r["nichiji"])), C.label_value("内容", r["naiyou"] or "—"),
                C.label_value("ロット", "、".join(r["genpinhyo_nos"]) or "—")]

    def message_lines(self) -> list[ft.Control]:
        """止めた理由（赤・橙）か、取り消した結果。"""
        out: list[ft.Control] = []
        if self.err is not None:
            out.append(C.error_to_panel(self.err))
        elif self.result:   # 何が戻ったかまで読めるよう折り返す（C.status_line は1行で、右の欄の幅で切れていた）
            out.append(ft.Row([ft.Icon(ft.Icons.CHECK_CIRCLE_OUTLINE, color=T.GREEN, size=T.FS_SUB + 6),
                               C.txt(self.result, T.FS_SUB, bold=True, expand=True, key="tk_result")],
                              spacing=8, vertical_alignment=ft.CrossAxisAlignment.START))
        return out

    # ---------------------------------------------------------------- 標準・SmartHR風・SmartCraft風
    def view(self, *, narrow: bool = False, head: list[ft.Control] | None = None) -> ft.Control:
        """左＝取り消せる取引（種類で絞る）、右＝選んだ取引と「取り消す」、取り消した取引。head は左の上に足すもの。"""
        left = ft.Column([
            ft.Row(list(head or []) + [C.txt(f"取り消せる取引（{len(self.kouho)}）", T.FS_BODY + 1, bold=True, expand=True)],
                   spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            *([ft.Row(self.filt_buttons(), spacing=6, wrap=True, run_spacing=6)] if self.filt_buttons() else []),
            ft.Container(self.kouho_list(), expand=True),
        ], spacing=8, expand=True)
        right = ft.Column([*self.detail_lines(), *self.message_lines(), ft.Row([ft.Container(expand=True), self.do_button()]),
                           C.section_title("取り消した取引", size=T.FS_BODY + 1), *self.rireki_rows()],
                          spacing=10, scroll=ft.ScrollMode.AUTO, expand=True)
        if narrow:
            return ft.Column([ft.Container(left, expand=3), ft.Container(right, expand=2)], spacing=12, expand=True)
        return ft.Row([ft.Container(left, expand=True), ft.Container(width=1, bgcolor=T.LINE),
                       ft.Container(right, width=380)], spacing=16, expand=True,
                      vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    # ---------------------------------------------------------------- SAP Fiori風
    def view_fiori(self, *, actions: list[ft.Control] | None = None) -> ft.Control:
        """左の列＝表のツールバー（題と件数・actions）と種類の切替と候補、右の列＝選んだ取引の Object page
        （見出し・取り消した取引のセクション、「取り消す」はフッター）。"""
        begin = ft.Container(ft.Column([
            C.list_toolbar("取り消せる取引", len(self.kouho), actions=actions),
            *([ft.Row(self.filt_buttons(), spacing=6, wrap=True, run_spacing=6)] if self.filt_buttons() else []),
            ft.Container(self.kouho_list(), expand=True)], spacing=8, expand=True), padding=16)
        r = self.row()
        header = C.object_header(f"{r['shubetsu_mei']} {r['no']}", sub=r["naiyou"] or None,
                                 attrs=[("日時", self.dt(r["nichiji"])),
                                        ("ロット", "、".join(r["genpinhyo_nos"]) or "—")]) if r else None
        body: list[ft.Control] = ([] if r else self.detail_lines()) + self.message_lines()   # 選んだ取引は見出しに出す
        body.append(C.obj_section("取り消した取引", self.rireki_rows(), count=len(self.rireki)))
        mid = C.column_page(ft.Column(body, spacing=14, tight=True), header=header,
                            footer=C.footer_bar([self.do_button()]))
        return C.fcl(begin, mid, ratio=(5, 5))
