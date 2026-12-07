"""設備（Web 画面）：装置の一覧と今の状態、装置ごとの状態の変更・履歴・期間の集計（DESIGN_NOTES 178〜）。

一覧：拠点で絞る。状態の小札は稼働＝主操作色、停止＝橙（続けられる注意）、保全中・廃止＝灰。赤は使わない（操作を止める
  エラー専用）。行を押すと詳細（標準・SmartHR風・SmartCraft風は全幅のページ、SAP Fiori風は一覧と詳細の2列）。
詳細：状態の変更（大きいボタン。停止・保全中は理由を選ぶ。作業中の工程実績は中断になる）、期間の集計（今日・7日・30日）、履歴。
参照は設備の参照か工程実績の登録（kengen.SOUCHI_SANSHOU）。状態の変更は設備の登録（SOUCHI_HENKOU）のときだけ出す。
"""
from __future__ import annotations

import flet as ft

from genpin.schema.codes import CODES, label
from genpin.services import kengen, souchi
from genpin.services.kengen import kengen_ari

from .. import components as C
from .. import theme as T

ROUTE = "/souchi"
TITLE = "設備"
GROUP = "実行"
ORDER = 45
ICON = ft.Icons.FACTORY_OUTLINED
FIORI_SURFACE = True   # SAP Fiori風では自分で面を持つ（C.fiori_page＋C.fcl）
KENGEN = kengen.SOUCHI_SANSHOU

JOUTAI_KIND = {"RUN": "primary", "STOP": "warn", "MAINT": "neutral", "RETIRED": "neutral"}
# 状態の変更のボタン（並び＝押す頻度の順）
HENKOU = [("RUN", "稼働にする", ft.Icons.PLAY_ARROW_ROUNDED), ("STOP", "停止にする", ft.Icons.PAUSE_CIRCLE_OUTLINE),
          ("MAINT", "保全にする", ft.Icons.BUILD_OUTLINED), ("RETIRED", "廃止にする", ft.Icons.BLOCK)]
TZ_HOURS = {"Asia/Tokyo": 9, "Asia/Bangkok": 7}   # 拠点の時間帯（idou_shukka_ukeire と同じ。ほかは日本時間で出す）


def joutai_badge(kbn: str, size: float | None = None) -> ft.Control:
    return C.badge(label("KADOU_JOUTAI_KBN", kbn), JOUTAI_KIND.get(kbn, "neutral"), **({"size": size} if size else {}))


def _riyuu(kbn: str | None) -> str:
    return label("TEISHI_RIYUU_KBN", kbn) if kbn else ""


def _dt(iso: str | None, tz: str | None) -> str:
    return C.fmt_dt(iso, TZ_HOURS.get(tz or "", 9), "%m/%d %H:%M") if iso else "—"


def _shiyou(r: dict) -> str:
    return "、".join(f"{x['genpinhyo_no']}（{label('T_KOUTEI_JISSEKI.JOUTAI_KBN', x['joutai_kbn'])}）" for x in r["shiyou_chuu"])


class Souchi:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.u = ctx.user
        self.root = ft.Container(expand=True)
        self.henkou = not ctx.kengen_mode or kengen_ari(self.u.get("kengen"), kengen.SOUCHI_HENKOU)
        self.all: list[dict] = []
        self.kyoten: str | None = params.get("kyoten") or self.u.get("kyoten_cd")
        self.sel: tuple | None = (params.get("kyoten") or self.u.get("kyoten_cd"), params["cd"]) if params.get("cd") else None
        self.d: dict | None = None          # souchi_rireki の結果
        self.sk: dict | None = None         # 集計（選んだ装置）
        self.kikan = "7D"
        self.err = None
        self.last: dict | None = None

    async def guarded(self, fn, on_error=None):
        return await C.run_guarded(self.ctx, fn, on_error=on_error)

    @property
    def rows(self) -> list[dict]:
        return [r for r in self.all if not self.kyoten or r["kyoten_cd"] == self.kyoten]

    # ================================================================ 読み込み
    async def load(self):
        self.all = await souchi.souchi_ichiran(self.db, houjin_cd=self.u.get("houjin_cd"))
        if self.kyoten and not any(r["kyoten_cd"] == self.kyoten for r in self.all):
            self.kyoten = None
        if self.sel:
            await self.load_detail()
        self.ctx.log("souchi", {"rows": len(self.rows), "kyoten": self.kyoten, "sel": self.sel,
                                "teishi": sum(1 for r in self.rows if r["kadou_joutai_kbn"] == "STOP")})

    async def load_detail(self):
        kyo, cd = self.sel
        self.d = await self.guarded(lambda: souchi.souchi_rireki(self.db, kyo, cd))
        if self.d is None:
            self.sel, self.sk = None, None
            return
        tz = self.d["souchi"]["timezone"]
        self.sk = (await souchi.shuukei(self.db, kaishi=souchi.kikan_kaishi(self.kikan, tz), kyoten_cd=kyo,
                                        souchi_cd=cd))["souchi"][0]

    async def reload(self):
        await self.guarded(self.load)
        self.draw()

    # ================================================================ 操作
    def pick_kyoten(self):
        kyo = list(dict.fromkeys((r["kyoten_cd"], r["kyoten_mei"]) for r in self.all))
        items = [{"value": "", "label": "すべて"}] + [{"value": k, "label": f"{k} {m}"} for k, m in kyo]

        async def chosen(v):
            self.kyoten = v or None
            self.draw()

        C.choice_dialog(self.ctx, "拠点", items, chosen)

    async def clear_filter(self):
        self.kyoten = None
        self.draw()

    def filter_bar(self) -> ft.Control:
        return C.filter_bar([{"key": "kyoten", "label": "拠点", "value": self.kyoten, "active": bool(self.kyoten),
                              "on_click": self.pick_kyoten}], on_clear=self.clear_filter, clear_disabled=not self.kyoten)

    async def open(self, key: str):
        kyo, cd = key.split("/", 1)
        self.sel, self.err, self.last = (kyo, cd), None, None
        await self.guarded(self.load_detail)
        if self.d:
            self.ctx.log("souchi-shousai", {"cd": cd, "joutai": self.d["souchi"]["kadou_joutai_kbn"],
                                            "rireki": len(self.d["rireki"]), "kikan": self.kikan,
                                            "teishi_fun": self.sk["teishi_fun"] if self.sk else None})
        self.draw()

    async def back(self):
        self.sel, self.d, self.sk, self.err, self.last = None, None, None, None, None
        await self.reload()

    async def set_kikan(self, i: int):
        self.kikan = souchi.KIKAN[i][0]
        await self.guarded(self.load_detail)
        self.ctx.log("souchi-kikan", {"kikan": self.kikan, "teishi_fun": self.sk["teishi_fun"] if self.sk else None})
        self.draw()

    def henkou_dialog(self, joutai: str):
        s = self.d["souchi"]
        v = {"riyuu": None, "bikou": ""}
        need = joutai in ("STOP", "MAINT")
        err = ft.Container()
        rslot = ft.Container()

        def draw_r():
            rslot.content = ft.Row([C.button(n, (lambda c=c: set_r(c)), selected=v["riyuu"] == c, width=150, height=52,
                                             key=f"hk_riyuu_{c}") for c, n, _e in CODES["TEISHI_RIYUU_KBN"]],
                                   spacing=8, wrap=True, run_spacing=8)
            try:
                rslot.update()
            except Exception:  # noqa: BLE001
                pass

        def set_r(c):
            v["riyuu"] = c
            draw_r()

        draw_r()

        async def on_e(ge):
            err.content = C.error_to_panel(ge)
            try:
                err.update()
            except Exception:  # noqa: BLE001
                pass
            self.ctx.log("souchi-error", ge.code)

        async def ok():
            r = await C.run_guarded(self.ctx, lambda: souchi.joutai_henkou(
                self.db, self.u["user_cd"], s["kyoten_cd"], s["souchi_cd"], joutai, v["riyuu"], v["bikou"]), on_error=on_e)
            if r:
                C.close_dialog(self.ctx)
                text = f"{s['souchi_cd']} を{label('KADOU_JOUTAI_KBN', joutai)}にしました"
                if r["chuudan"]:   # 工程実績番号 → 現場が見る現品票番号
                    no = {x["koutei_jisseki_no"]: x["genpinhyo_no"] for x in s["shiyou_chuu"]}
                    text += "（作業中の " + "、".join(no.get(j, j) for j in r["chuudan"]) + " を中断）"
                self.last = {"kind": "warn" if joutai != "RUN" else "ok", "text": text}
                self.ctx.log("souchi-henkou", {"cd": s["souchi_cd"], "joutai": joutai, "riyuu": v["riyuu"],
                                               "chuudan": r["chuudan"]})
                self.ctx.notify(text)
                await self.guarded(self.load)
                self.draw()

        body: list[ft.Control] = [C.txt(f"{s['souchi_cd']}　{s['souchi_mei'] or ''}　今：{label('KADOU_JOUTAI_KBN', s['kadou_joutai_kbn'])}",
                                        T.FS_SUB, color=T.SUB)]
        sagyou = [x for x in s["shiyou_chuu"] if x["joutai_kbn"] == "STARTED"]
        if joutai != "RUN" and sagyou:
            body.append(C.message_panel("作業中の " + "、".join(x["genpinhyo_no"] for x in sagyou) + " を中断にします。", "WARN"))
        if need:
            body.append(C.label_value("理由", rslot))
        body.append(C.label_value("備考", C.text_input("", hint="任意", width=480, key="hk_bikou",
                                                     on_change=lambda t: v.__setitem__("bikou", t))))
        body.append(err)
        dlg = ft.AlertDialog(
            modal=True, title=C.txt(f"{label('KADOU_JOUTAI_KBN', joutai)}にする", T.FS_H2, bold=True),
            content=ft.Container(ft.Column(body, spacing=12, tight=True), width=620),
            actions=[C.outline_button("やめる", lambda: C.close_dialog(self.ctx), width=140, key="dlg_cancel"),
                     C.button(f"{label('KADOU_JOUTAI_KBN', joutai)}にする", ok, kind="primary", width=200, height=T.BTN_H,
                              key="dlg_ok")],
            actions_alignment=ft.MainAxisAlignment.END, shape=ft.RoundedRectangleBorder(radius=T.RADIUS_CARD),
            bgcolor=T.SURFACE)
        self.ctx.page.show_dialog(dlg)

    # ================================================================ 描画
    def draw(self):
        self.root.content = self.draw_fiori() if C.is_fiori() else (self.detail_view() if self.d else self.list_view())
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
    def counts(self) -> list[ft.Control]:
        out = []
        for kbn, kind in (("STOP", "warn"), ("MAINT", "neutral")):
            n = sum(1 for r in self.rows if r["kadou_joutai_kbn"] == kbn)
            if n:
                out.append(C.badge(f"{label('KADOU_JOUTAI_KBN', kbn)} {n}", kind))
        return out

    def list_table(self, compact: bool) -> ft.Control:
        cols = [("装置", 1), ("状態", 120)] if compact else \
            [("装置", 4), ("拠点・作業区", 3), ("状態", 120), ("経過", 130), ("理由・使用中", 5)]
        t = C.SelTable(cols, self.open, key="sl")
        rows = []
        for r in self.rows:
            stop = r["kadou_joutai_kbn"] == "STOP"
            name = ft.Column([C.txt(r["souchi_cd"], T.FS_BODY, bold=True, no_wrap=True),
                              C.txt(f"{r['souchi_mei'] or ''}　{r['souchi_katashiki_cd'] or ''}", T.FS_SMALL, color=T.SUB,
                                    max_lines=1)], spacing=2, tight=True)
            st = ft.Column([joutai_badge(r["kadou_joutai_kbn"])]
                           + ([C.txt(C.fmt_fun(r["keika_fun"]), T.FS_SMALL, color=T.ORANGE if stop else T.SUB)] if compact else []),
                           spacing=2, tight=True)
            if compact:
                rows.append([name, st])
                continue
            note = " ".join(x for x in (_riyuu(r["teishi_riyuu_kbn"]), r["bikou"] or "") if x)
            rows.append([name, C.txt(f"{r['kyoten_cd']}　{r['sagyouku_mei'] or r['sagyouku_cd'] or ''}", T.FS_SUB, max_lines=1),
                         st, C.txt(C.fmt_fun(r["keika_fun"]), T.FS_SUB, bold=stop, color=T.ORANGE if stop else T.TEXT),
                         ft.Column([C.txt(note or "—", T.FS_SUB, max_lines=1)]
                                   + ([C.txt("使用中 " + _shiyou(r), T.FS_SMALL, color=T.SUB, max_lines=1)] if r["shiyou_chuu"] else []),
                                   spacing=0, tight=True)])
        sel = f"{self.sel[0]}/{self.sel[1]}" if self.sel else None
        t.set_rows(rows, [f"{r['kyoten_cd']}/{r['souchi_cd']}" for r in self.rows], sel, empty_text="装置はありません")
        return t.control

    def list_view(self) -> ft.Control:
        head = ft.Row([C.txt(f"装置（{len(self.rows)}台）", T.FS_SUB, color=T.SUB, bold=True), *self.counts()],
                      spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Column([self.filter_bar(), head, *self.status(), ft.Container(self.list_table(False), expand=True),
                          C.next_step("装置を押すと状態の変更・集計・履歴が出ます")], spacing=10, expand=True)

    # ---------------------------------------------------------------- 詳細
    def henkou_buttons(self) -> list[ft.Control]:
        if not self.henkou:
            return []
        cur = self.d["souchi"]["kadou_joutai_kbn"]
        return [C.button(t, (lambda j=j: self.henkou_dialog(j)), kind="primary" if j == "RUN" else ("text" if j == "RETIRED" else "outline"),
                         icon=ic, height=T.BTN_H, width=180 if j != "RETIRED" else 150, key=f"btn_{j.lower()}",
                         destructive=j == "RETIRED")
                for j, t, ic in HENKOU if j != cur]

    def attrs(self) -> list[tuple[str, str]]:
        s = self.d["souchi"]
        a = [("拠点", f"{s['kyoten_cd']} {s['kyoten_mei']}"), ("作業区", s["sagyouku_mei"] or s["sagyouku_cd"] or "—"),
             ("型式", f"{s['souchi_katashiki_cd'] or ''} {s['souchi_katashiki_mei'] or ''}".strip() or "—"),
             ("この状態から", f"{_dt(s['kaishi_nichiji'], s['timezone'])}（{C.fmt_fun(s['keika_fun'])}）")]
        if s["teishi_riyuu_kbn"]:
            a.append(("理由", _riyuu(s["teishi_riyuu_kbn"])))
        if s["bikou"]:
            a.append(("備考", s["bikou"]))
        if s["teishi_koutei_jisseki_no"]:
            a.append(("中断で停止", s["teishi_koutei_jisseki_no"]))
        if s["shiyou_chuu"]:
            a.append(("使用中", _shiyou(s)))
        return a

    def shuukei_view(self) -> ft.Control:
        x = self.sk
        sel = next(i for i, (k, _n) in enumerate(souchi.KIKAN) if k == self.kikan)
        tabs = C.tabs([(n, None) for _k, n in souchi.KIKAN], sel, self.set_kikan)
        if not x:
            return tabs
        ritsu = "—" if x["koyomi_hiteishi_ritsu"] is None else f"{x['koyomi_hiteishi_ritsu']}%"
        kpi = ft.Row([C.label_value("停止", f"{C.fmt_hm(x['teishi_fun'])}（{x['teishi_kaisuu']}回）", size=T.FS_H2, bold=True,
                                    value_color=T.ORANGE if x["teishi_fun"] else None),
                      C.label_value("保全", f"{C.fmt_hm(x['hozen_fun'])}（{x['hozen_kaisuu']}回）", size=T.FS_H2, bold=True),
                      C.label_value("平均復旧", C.fmt_hm(x["heikin_fukkyuu_fun"]) if x["heikin_fukkyuu_fun"] is not None else "—",
                                    size=T.FS_H2, bold=True),
                      C.label_value("実作業", C.fmt_hm(x["jissagyou_fun"]), size=T.FS_H2, bold=True),
                      C.label_value("止まっていなかった割合（暦時間）", ritsu, size=T.FS_H2, bold=True)],
                     spacing=32, wrap=True, run_spacing=10)
        t = C.Table([("状態", 110), ("理由", 3), ("時間", 2, "right"), ("回数", 90, "right")], scroll=False)
        t.set_rows([[joutai_badge(g["joutai_kbn"]), _riyuu(g["teishi_riyuu_kbn"]) or "（理由なし）", C.fmt_hm(g["fun"]),
                     str(g["kaisuu"])] for g in x["riyuu"]], empty_text="この期間の停止・保全はありません")
        return ft.Column([tabs, kpi, t.control], spacing=12, tight=True)

    def rireki_table(self) -> ft.Control:
        tz = self.d["souchi"]["timezone"]
        t = C.Table([("開始", 130), ("終了", 130), ("状態", 110), ("時間", 110, "right"), ("", 16), ("理由・備考", 5)], scroll=False)
        rows = []
        for r in self.d["rireki"]:
            note = " ".join(x for x in (_riyuu(r["teishi_riyuu_kbn"]), r["bikou"] or "") if x)
            if r["koutei_jisseki_no"]:
                note += f"　工程実績 {r['koutei_jisseki_no']}（{r['genpinhyo_no']}）"
            rows.append([C.txt(_dt(r["kaishi_nichiji"], tz), T.FS_SUB),
                         C.txt(_dt(r["shuuryou_nichiji"], tz) if r["shuuryou_nichiji"] else "今", T.FS_SUB,
                               bold=not r["shuuryou_nichiji"]),
                         joutai_badge(r["kadou_joutai_kbn"]), C.txt(C.fmt_fun(r["jikan_fun"]), T.FS_SUB), "",
                         C.txt(note.strip() or "—", T.FS_SUB, max_lines=2)])
        t.set_rows(rows, empty_text="履歴はありません")
        return t.control

    def next_hint(self) -> ft.Control:
        cur = self.d["souchi"]["kadou_joutai_kbn"]
        if not self.henkou:
            return C.next_step("期間を切り替えて停止の時間と理由を見ます")
        if cur == "RUN":
            return C.next_step("装置が止まったら「停止にする」で理由を選びます")
        return C.next_step("直ったら「稼働にする」を押します")

    def detail_view(self) -> ft.Control:
        s = self.d["souchi"]
        head = ft.Row([C.button("装置一覧", self.back, kind="text", icon=ft.Icons.ARROW_BACK, width=150, key="btn_back"),
                       C.txt(s["souchi_cd"], T.FS_H2, bold=True, key="souchi_cd"), C.txt(s["souchi_mei"] or "", T.FS_BODY),
                       joutai_badge(s["kadou_joutai_kbn"], T.FS_BODY)],
                      spacing=12, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        ctrls: list[ft.Control] = [head, ft.Row([C.label_value(l, v, bold=True) for l, v in self.attrs()], spacing=32,
                                                wrap=True, run_spacing=10)]
        btns = self.henkou_buttons()
        if btns:
            ctrls.append(ft.Row(btns, spacing=T.GAP, wrap=True, run_spacing=T.GAP))
        ctrls += self.status() + [self.next_hint()]
        ctrls += [C.section_title("期間の集計", size=T.FS_H2 - 2), self.shuukei_view(),
                  C.section_title(f"履歴（{len(self.d['rireki'])}）", size=T.FS_H2 - 2), self.rireki_table(),
                  ft.Container(height=8)]
        return ft.Column(ctrls, spacing=12, scroll=ft.ScrollMode.AUTO, expand=True)

    # ---------------------------------------------------------------- SAP Fiori風
    def draw_fiori(self) -> ft.Control:
        """上の白い帯＝フィルターバー、左の列＝装置の一覧、右の列＝選んだ装置の Object page。
        横 C.FCL_2COL_MIN_W 未満では右の列を全幅で出す（「一覧へ戻る」で戻る）。"""
        head = self.filter_bar()
        mid = self.fiori_detail() if self.d else None
        if mid is not None and not C.fcl_wide(self.ctx):
            return C.fiori_page(C.fcl(mid), tabs=head, own_surface=True)
        begin = C.list_column("装置", len(self.rows), self.list_table(True), head=self.counts() + (self.status() if mid is None else []))
        mid = mid or C.empty_page("装置が選ばれていません", hint="左から装置を選んでください")
        return C.fiori_page(C.fcl(begin, mid, ratio=(4, 6)), tabs=head, own_surface=True)

    def fiori_detail(self) -> ft.Control:
        s = self.d["souchi"]
        full = not C.fcl_wide(self.ctx)
        header = C.object_header(
            s["souchi_cd"], sub=s["souchi_mei"] or "", key="souchi_cd", tags=[joutai_badge(s["kadou_joutai_kbn"])],
            attrs=self.attrs(),
            actions=[C.button("一覧へ戻る" if full else "閉じる", self.back, kind="text",
                              icon=ft.Icons.ARROW_BACK if full else ft.Icons.CLOSE, key="btn_back")])
        sections = [C.obj_section("期間の集計", [self.shuukei_view()]),
                    C.obj_section("履歴", self.rireki_table(), count=len(self.d["rireki"]))]
        btns = self.henkou_buttons()
        footer = C.footer_bar(btns, layout="wrap") if btns else None
        return C.object_page(header, sections, footer=footer, top=self.status() + [self.next_hint()])


async def build(ctx, params: dict) -> ft.Control:
    s = Souchi(ctx, params)
    await C.run_guarded(ctx, s.load)
    s.draw()
    return s.root
