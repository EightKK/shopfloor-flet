"""管理（Web 画面）：監査ログ、連携（送信キュー・再送・受信）、拠点カレンダー、アラート、権限表。

タブ1「監査ログ」：誰が・いつ・どの表のどの行を・どう変えたか（DB のトリガーが記録）。表・利用者で絞れる。
タブ2「連携」：取引から送るデータを作り、送信（模擬）。宛先を止めると失敗し、再送できる。
タブ3「カレンダー」：拠点・月を選び、日を押して稼働・非稼働を切り替える（滞留の日数に使う）。
タブ4「アラート」：有効なアラート条件ごとに当てはまる対象（滞留・長い保留・棚卸差異・連携エラー）。
タブ5「権限」：ロール×機能の権限表（変更はマスタ保守のロール権限で）。
"""
from __future__ import annotations

import json
from datetime import date

import flet as ft

from genpin.schema.codes import label
from genpin.services import kanri, kengen, master

from .. import components as C
from .. import theme as T

ROUTE = "/kanri"
TITLE = "管理"
GROUP = "設定"
ORDER = 20
ICON = ft.Icons.ADMIN_PANEL_SETTINGS_OUTLINED
FIORI_SURFACE = True   # SAP Fiori風では自分で面を持つ（C.fiori_page）
KENGEN = [("KANRI", "READ")]   # 権限で出し分けるときに必要な権限（どれか1つ。services/kengen.py）

TABS = ["監査ログ", "連携", "カレンダー", "アラート", "権限"]
YOUBI = "月火水木金土日"


class Kanri:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.u = ctx.user
        self.root = ft.Container(expand=True)
        self.tab = int(params["tab"]) if str(params.get("tab", "")).isdigit() and int(params["tab"]) < len(TABS) else 0
        self.f_table = ""
        self.f_user = ""
        self.logs: list[dict] = []
        self.renkei: dict = {"soushin": [], "kensuu": {}, "jushin": [], "teishi": []}
        self.r_joutai: str | None = None
        self.r_sel: str | None = None   # SAP Fiori風：右の列に出す送信・受信のメッセージ ID
        today = date.today()
        self.cal_kyoten = self.u.get("kyoten_cd")
        self.cal_ym = (2026, 11) if today.year < 2026 else (today.year, today.month)
        self.cal: dict | None = None
        self.alerts: list[dict] = []
        self.hyou: dict | None = None

    async def load(self):
        if self.tab == 0:
            self.logs = await kanri.kansa_log_ichiran(self.db, taishou_table=self.f_table or None,
                                                      login_id=self.f_user or None)
            self.ctx.log("kanri-kansa", {"rows": len(self.logs)})
        elif self.tab == 1:
            self.renkei = await kanri.renkei_ichiran(self.db, joutai=None if self.r_joutai == "JUSHIN" else self.r_joutai)
            self.ctx.log("kanri-renkei", self.renkei["kensuu"])
        elif self.tab == 2:
            self.cal = await kanri.calendar_tsuki(self.db, self.cal_kyoten, *self.cal_ym)
            self.ctx.log("kanri-cal", {"kyoten": self.cal_kyoten, "ym": list(self.cal_ym)})
        elif self.tab == 3:
            self.alerts = await kanri.alert_hantei(self.db, self.u.get("houjin_cd"))
            self.ctx.log("kanri-alert", {a["alert_rule_cd"]: a["kensuu"] for a in self.alerts})
        else:
            self.hyou = await kengen.kengen_hyou(self.db)
            self.ctx.log("kanri-kengen", len(self.hyou["roles"]))

    async def reload(self):
        await C.run_guarded(self.ctx, self.load)
        self.draw()

    async def set_tab(self, i):
        self.tab = i
        await self.reload()

    def draw(self):
        body = [self.tab_kansa, self.tab_renkei, self.tab_cal, self.tab_alert, self.tab_kengen][self.tab]()
        if C.is_fiori():   # タブは白い帯。連携は一覧と詳細の2列（fcl）、ほかは白い面
            self.root.content = C.fiori_page(body, tabs=C.tabs([(t, None) for t in TABS], self.tab, self.set_tab),
                                             own_surface=self.tab == 1)
            try:
                self.root.update()
            except Exception:  # noqa: BLE001
                pass
            return
        self.root.content = ft.Column([C.tabs([(t, None) for t in TABS], self.tab, self.set_tab),
                                       ft.Container(body, expand=True, padding=ft.Padding.only(top=10))],
                                      spacing=0, expand=True)
        try:
            self.root.update()
        except Exception:  # noqa: BLE001
            pass

    # ---- 監査ログ ----
    async def kansa_filter(self, what: str, v: str):
        setattr(self, what, v.strip())
        await self.reload()

    def tab_kansa(self) -> ft.Control:
        t = C.Table([("日時", 130), ("利用者", 2), ("操作", 4), ("表", 3), ("ID", 70, "right"), ("", 12), ("変更内容", 7)])
        rows = []
        for r in self.logs:
            try:
                naiyou = json.loads(r["henkou_naiyou"] or "{}")
                text = "、".join(f"{k}: {v[0]}→{v[1]}" if isinstance(v, list) and len(v) == 2 else f"{k}: {v}"
                                for k, v in list(naiyou.items())[:6])
            except ValueError:
                text = r["henkou_naiyou"] or ""
            rows.append([C.fmt_dt(r["hassei_nichiji"], fmt="%m/%d %H:%M:%S"),
                         C.txt(f"{r['login_id'] or ''} {r['hyouji_mei'] or ''}", T.FS_SUB, max_lines=1),
                         C.txt(r["sousa"], T.FS_SUB, max_lines=1), C.txt(r["taishou_table"], T.FS_SUB),
                         str(r["taishou_id"] or ""), "", C.txt(text, T.FS_SMALL, color=T.SUB, max_lines=2)])
        t.set_rows(rows, empty_text="記録はありません")
        if C.is_fiori():
            # List report：ラベル付きの絞り込みの帯＋表のツールバー（題と件数）＋表
            bar = ft.Row([C.filter_field("表", C.text_input(self.f_table, hint="例 T_LOT", width=220, key="k_table",
                                                    on_submit=lambda v: self.kansa_filter("f_table", v))),
                          C.filter_field("利用者", C.text_input(self.f_user, hint="例 nakamura", width=220, key="k_user",
                                                       on_submit=lambda v: self.kansa_filter("f_user", v))),
                          C.outline_button("再表示", self.reload, width=120, key="k_reload")],
                         spacing=16, vertical_alignment=ft.CrossAxisAlignment.END)
            return ft.Column([bar, C.list_toolbar("監査ログ（新しい順）", len(self.logs)),
                              ft.Container(t.control, expand=True)], spacing=12, expand=True)
        bar = ft.Row([C.text_input(self.f_table, hint="表（例 T_LOT）", width=220, key="k_table",
                                   on_submit=lambda v: self.kansa_filter("f_table", v)),
                      C.text_input(self.f_user, hint="利用者（例 nakamura）", width=220, key="k_user",
                                   on_submit=lambda v: self.kansa_filter("f_user", v)),
                      C.outline_button("再表示", self.reload, width=120, key="k_reload"),
                      C.txt(f"新しい順に {len(self.logs)} 件", T.FS_SUB, color=T.SUB)], spacing=10,
                     vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Column([bar, ft.Container(t.control, expand=True)], spacing=10, expand=True)

    # ---- 連携 ----
    async def r_sakusei(self):
        r = await C.run_guarded(self.ctx, lambda: kanri.renkei_sakusei(self.db, self.u["user_cd"]))
        if r:
            s = r["sakusei"]
            self.ctx.notify("送るデータを作りました（" + "、".join(f"{kanri.ATESAKI[k]} {v}" for k, v in s.items()) + "）")
            self.ctx.log("renkei-sakusei", s)
            await self.reload()

    async def r_soushin(self, saisou: bool = False):
        r = await C.run_guarded(self.ctx, lambda: kanri.renkei_soushin(self.db, self.u["user_cd"], saisou=saisou))
        if r:
            self.ctx.notify(f"送信 {r['sent']} 件、失敗 {r['failed']} 件", "warn" if r["failed"] else "info")
            self.ctx.log("renkei-soushin", r)
            await self.reload()

    async def r_teishi(self, atesaki: str):
        kanri.renkei_teishi_settei(atesaki, atesaki not in kanri.renkei_teishi())
        await self.reload()

    async def r_joutai_set(self, j):
        self.r_joutai = j
        await self.reload()

    def tab_renkei(self) -> ft.Control:
        rk = self.renkei
        cnt = rk["kensuu"]
        # 1段目：操作。2段目：状態の絞り込み（＋受信）と、宛先を止める（障害のデモ）。Wrap の中に expand を置かない
        head = ft.Row([
            C.primary_button("送るデータを作る", self.r_sakusei, height=T.BTN_H, width=200, key="r_sakusei"),
            C.outline_button("送信", lambda: self.r_soushin(False), width=110, key="r_soushin"),
            C.outline_button("失敗を再送", lambda: self.r_soushin(True), width=140, key="r_saisou",
                             disabled=not cnt.get("FAILED")),
            ft.Container(expand=True),
            C.txt("宛先を止める", T.FS_SMALL, color=T.SUB),   # 障害のデモ：止めた宛先への送信は失敗になる
        ] + [C.button(v, (lambda kk=k: self.r_teishi(kk)), kind="danger" if k in rk["teishi"] else "outline",
                      sub="停止中" if k in rk["teishi"] else None, width=96, height=44, key=f"r_teishi_{k}")
             for k, v in kanri.ATESAKI.items()], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        tabs = ft.Row([C.button(f"{n} {(len(rk['jushin']) if j == 'JUSHIN' else cnt.get(j, 0)) if j else sum(cnt.values())}",
                                (lambda jj=j: self.r_joutai_set(jj)), selected=self.r_joutai == j, width=130, height=40,
                                key=f"r_j_{j or 'ALL'}")
                       for j, n in ((None, "すべて"), ("PENDING", "送信待ち"), ("SENT", "送信済"), ("FAILED", "失敗"),
                                    ("JUSHIN", "受信"))], spacing=8)
        if C.is_fiori():
            return self.renkei_fiori(tabs)
        t = self.renkei_table()
        return ft.Column([head, tabs, ft.Container(t.control, expand=True)], spacing=10, expand=True)

    R_JMAP = {"RECEIVED": ("受信", "neutral"), "PROCESSED": ("処理済", "ok"), "ERROR": ("エラー", "error"),
              "PENDING": ("送信待ち", "neutral"), "SENT": ("送信済", "ok"), "FAILED": ("失敗", "error")}

    def renkei_rows(self) -> list[dict]:
        return self.renkei["jushin"] if self.r_joutai == "JUSHIN" else self.renkei["soushin"]

    def renkei_table(self, on_click=None, compact: bool = False) -> "C.Table":
        """送信（または受信）の表。on_click を渡すと行を押せる（SAP Fiori風：右の列に詳細）。compact は内容の列を省く。"""
        rk = self.renkei
        jmap = self.R_JMAP
        keys = None
        if self.r_joutai == "JUSHIN":
            cols = [("メッセージ", 3), ("受信元", 120), ("状態", 110), ("受信日時", 130), ("", 12), ("内容", 6)]
            rows = [[C.txt(r["message_id"], T.FS_SUB, bold=True), label("SOUSHINMOTO_KBN", r["soushinmoto_kbn"]),
                     C.badge(*jmap.get(r["joutai_kbn"], (r["joutai_kbn"], "neutral"))),
                     C.fmt_dt(r["touroku_nichiji"], fmt="%m/%d %H:%M"), "",
                     C.txt((r["naiyou"] or "")[:160], T.FS_SMALL, color=T.SUB, max_lines=2)] for r in rk["jushin"]]
            empty = "受信はありません"
        else:
            cols = [("メッセージ", 3), ("宛先", 120), ("状態", 110), ("再送", 70, "right"), ("", 12), ("内容", 6)]
            rows = [[C.txt(r["message_id"], T.FS_SUB, bold=True), kanri.ATESAKI.get(r["atesaki_shubetsu"], r["atesaki_shubetsu"]),
                     C.badge(*jmap.get(r["joutai_kbn"], (r["joutai_kbn"], "neutral"))), str(r["saisou_kaisuu"] or 0), "",
                     C.txt((r["naiyou"] or "")[:160], T.FS_SMALL, color=T.SUB, max_lines=2)] for r in rk["soushin"]]
            empty = "送信のデータはありません。「送るデータを作る」を押してください"
        if compact:
            cols, rows = cols[:4], [r[:4] for r in rows]
        if on_click is not None:
            keys = [r["message_id"] for r in self.renkei_rows()]
            t = C.SelTable(cols, on_click, key="rk")
            t.set_rows(rows, keys, self.r_sel, empty_text=empty)
            return t
        t = C.Table(cols)
        t.set_rows(rows, keys, empty_text=empty)
        return t

    async def r_pick(self, mid):
        self.r_sel = mid
        self.draw()

    def renkei_fiori(self, joutai_tabs: ft.Control) -> ft.Control:
        """SAP Fiori風の連携：左＝Worklist（状態の切替＋表）、右＝選んだメッセージの Object page、送信はフッター。"""
        rk = self.renkei
        cnt = rk["kensuu"]
        teishi = ft.Row([C.txt("宛先を止める", T.FS_SMALL, color=T.SUB)]
                        + [C.button(v, (lambda kk=k: self.r_teishi(kk)), kind="danger" if k in rk["teishi"] else "outline",
                                    sub="停止中" if k in rk["teishi"] else None, width=96, height=44, key=f"r_teishi_{k}")
                           for k, v in kanri.ATESAKI.items()], spacing=8, wrap=True,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER)
        name = {None: "連携のメッセージ", "PENDING": "送信待ち", "SENT": "送信済", "FAILED": "失敗", "JUSHIN": "受信"}
        t = self.renkei_table(self.r_pick, compact=True)
        joutai_tabs.wrap, joutai_tabs.run_spacing = True, 8   # 狭い列では折り返す（横 960 で右端が切れないように）
        begin = ft.Container(ft.Column([
            C.list_toolbar(name.get(self.r_joutai, "連携"), len(self.renkei_rows()),
                           actions=[C.outline_button("送るデータを作る", self.r_sakusei, width=200, key="r_sakusei")]),
            joutai_tabs, teishi,
            ft.Container(t.control, expand=True)], spacing=10, expand=True), padding=16)
        r = next((x for x in self.renkei_rows() if x["message_id"] == self.r_sel), None)
        if r:
            jushin = self.r_joutai == "JUSHIN"
            attrs = ([("受信元", label("SOUSHINMOTO_KBN", r["soushinmoto_kbn"])),
                      ("受信日時", C.fmt_dt(r["touroku_nichiji"], fmt="%m/%d %H:%M"))] if jushin
                     else [("宛先", kanri.ATESAKI.get(r["atesaki_shubetsu"], r["atesaki_shubetsu"])),
                           ("再送", str(r["saisou_kaisuu"] or 0))])
            header = C.object_header(C.txt(r["message_id"], T.FS_H2, bold=True),
                                     tags=[C.badge(*self.R_JMAP.get(r["joutai_kbn"], (r["joutai_kbn"], "neutral")))],
                                     attrs=attrs)
            body = C.obj_section("内容", C.txt(r["naiyou"] or "—", T.FS_SUB, selectable=True))
        else:
            header = None
            body = C.empty_state("メッセージが選ばれていません")
        foot = C.footer_bar([
            C.outline_button("失敗を再送", lambda: self.r_soushin(True), width=140, key="r_saisou",
                             disabled=not cnt.get("FAILED")),
            C.primary_button("送信", lambda: self.r_soushin(False), width=140, height=T.BTN_H, key="r_soushin")])
        return C.fcl(begin, C.column_page(body, header=header, footer=foot), ratio=(6, 4))

    # ---- カレンダー ----
    async def cal_move(self, d: int):
        y, m = self.cal_ym
        m += d
        if m == 0:
            y, m = y - 1, 12
        elif m == 13:
            y, m = y + 1, 1
        self.cal_ym = (y, m)
        await self.reload()

    async def cal_kyoten_choose(self):
        items = [{"value": k["kyoten_cd"], "label": f"{k['kyoten_cd']} {k['kyoten_mei']}"} for k in await master.kyoten_list(self.db)]

        async def chosen(v):
            self.cal_kyoten = v
            await self.reload()

        C.choice_dialog(self.ctx, "拠点", items, chosen)

    async def cal_toggle(self, h: dict):
        new = 0 if h["kadoubi"] == 1 else 1
        r = await C.run_guarded(self.ctx, lambda: kanri.calendar_settei(self.db, self.u["user_cd"], self.cal_kyoten,
                                                                        h["hizuke"], new))
        if r:
            self.ctx.log("cal-settei", r)
            await self.reload()

    async def cal_sakusei(self):
        r = await C.run_guarded(self.ctx, lambda: kanri.calendar_tsuki_sakusei(self.db, self.u["user_cd"], self.cal_kyoten,
                                                                               *self.cal_ym))
        if r:
            self.ctx.notify(f"{r['tsuika']} 日を登録しました（土日＝非稼働）")
            await self.reload()

    def tab_cal(self) -> ft.Control:
        c = self.cal
        y, m = self.cal_ym
        head = ft.Row([C.button(f"拠点 {self.cal_kyoten}", self.cal_kyoten_choose, width=160, key="cal_kyoten"),
                       C.icon_button(ft.Icons.CHEVRON_LEFT, lambda: self.cal_move(-1), key="cal_prev"),
                       C.txt(f"{y}年{m}月", T.FS_H2, bold=True),
                       C.icon_button(ft.Icons.CHEVRON_RIGHT, lambda: self.cal_move(1), key="cal_next"),
                       C.txt(f"稼働 {c['kadoubi_suu']} 日" + (f"　未登録 {c['mitouroku_suu']} 日" if c["mitouroku_suu"] else ""),
                             T.FS_BODY, color=T.SUB) if c else C.txt(""),
                       ft.Container(expand=True),
                       C.outline_button("未登録の日を登録", self.cal_sakusei, width=200, key="cal_sakusei",
                                        disabled=not (c and c["mitouroku_suu"]))],
                      spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        if not c:
            return head
        cells: list[ft.Control] = [ft.Container(C.txt(w, T.FS_SUB, color=T.SUB, align=ft.TextAlign.CENTER), width=96,
                                                alignment=ft.Alignment.CENTER) for w in YOUBI]
        cells += [ft.Container(width=96) for _ in range(c["hi"][0]["youbi"])]
        for h in c["hi"]:
            k = h["kadoubi"]
            bg, fg, sub = {1: (T.SURFACE, T.TEXT, "稼働"), 0: (T.DISABLED_BG, T.SUB, "休み")}.get(k, (T.ORANGE_BG, T.ORANGE, "未登録"))
            cells.append(ft.Container(ft.Column([C.txt(str(int(h["hizuke"][8:])), T.FS_H2, bold=True, color=fg),
                                                 C.txt(sub, T.FS_SMALL, color=fg)], spacing=0, tight=True,
                                                horizontal_alignment=ft.CrossAxisAlignment.CENTER),
                                      width=96, height=64, bgcolor=bg, border=T.border_all(), border_radius=T.RADIUS,
                                      alignment=ft.Alignment.CENTER, ink=True, key=f"cal_{h['hizuke']}",
                                      on_click=lambda e, hh=h: C.spawn(self.cal_toggle, hh)))
        grid = ft.Row(cells, wrap=True, spacing=8, run_spacing=8, width=7 * 96 + 6 * 8)
        return ft.Column([head, grid, C.txt("日を押すと稼働・休みを切り替えます", T.FS_SMALL, color=T.SUB)], spacing=12,
                         scroll=ft.ScrollMode.AUTO, expand=True)

    # ---- アラート ----
    def tab_alert(self) -> ft.Control:
        ctrls: list[ft.Control] = [C.txt(f"法人 {self.u.get('houjin_cd')} で、今アラートの条件に当てはまっているもの",
                                         T.FS_SUB, color=T.SUB)]
        if not self.alerts:
            ctrls.append(C.empty_state("有効なアラート条件がありません（マスタ保守のアラート条件で登録）"))
        if C.is_fiori():   # 条件ごとのセクション（題＝対象、右に件数の札、中身＝当てはまるもの）
            for a in self.alerts:
                items = ([C.txt(i, T.FS_SUB) for i in a["items"][:12]]
                         + ([C.txt(f"ほか {len(a['items']) - 12} 件", T.FS_SMALL, color=T.SUB)] if len(a["items"]) > 12 else []))
                ctrls.append(C.obj_section(
                    a["taishou_mei"],
                    [C.txt(f"条件 {a['alert_rule_cd']}　通知先 {a['tsuuchisaki'] or '—'}", T.FS_SUB, color=T.SUB)] + items,
                    actions=[C.badge(f"{a['kensuu']} 件", "warn" if a["kensuu"] else "neutral")]))
            return ft.Column(ctrls, spacing=24, scroll=ft.ScrollMode.AUTO, expand=True)
        for a in self.alerts:
            ctrls.append(C.card(ft.Column([
                ft.Row([C.txt(a["taishou_mei"], T.FS_BODY + 1, bold=True),
                        C.txt(f"条件 {a['alert_rule_cd']}　通知先 {a['tsuuchisaki'] or '—'}", T.FS_SUB, color=T.SUB,
                              expand=True),
                        C.txt(f"{a['kensuu']} 件", T.FS_H2, bold=True, color=T.ORANGE if a["kensuu"] else T.SUB)],
                       spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Column([C.txt(i, T.FS_SUB) for i in a["items"][:12]]
                          + ([C.txt(f"ほか {len(a['items']) - 12} 件", T.FS_SMALL, color=T.SUB)] if len(a["items"]) > 12 else []),
                          spacing=2, tight=True)], spacing=8, tight=True), padding=14))
        return ft.Column(ctrls, spacing=10, scroll=ft.ScrollMode.AUTO, expand=True)

    # ---- 権限表 ----
    def tab_kengen(self) -> ft.Control:
        h = self.hyou or {"roles": [], "kinou": [], "hyou": {}}
        cols = [("機能", 3)] + [(r["role_mei"] or r["role_cd"], 2, "center") for r in h["roles"]]
        t = C.Table(cols)
        kind = {"READ": "neutral", "WRITE": "primary", "APPROVE": "ok"}
        rows = []
        for code, name in h["kinou"]:
            row: list = [C.txt(name, T.FS_SUB)]
            for r in h["roles"]:
                v = "APPROVE" if r["role_cd"] in kengen.ZENKEN_ROLES else h["hyou"].get(f"{r['role_cd']}:{code}")
                row.append(C.badge(kengen.LEVEL_MEI[v], kind[v]) if v else C.txt("—", T.FS_SUB, color=T.FAINT))
            rows.append(row)
        t.set_rows(rows)
        if C.is_fiori():
            return ft.Column([C.list_toolbar("権限表", len(h["kinou"])),
                              C.txt("設定画面で「権限で画面を出し分ける」を入にすると効く。変更はマスタ保守のロール権限",
                                    T.FS_SUB, color=T.SUB), ft.Container(t.control, expand=True)], spacing=10, expand=True)
        return ft.Column([C.txt("権限表（設定画面で「権限で画面を出し分ける」を入にすると効く。変更はマスタ保守のロール権限）",
                                T.FS_SUB, color=T.SUB), ft.Container(t.control, expand=True)], spacing=10, expand=True)


async def build(ctx, params: dict) -> ft.Control:
    k = Kanri(ctx, params)
    await C.run_guarded(ctx, k.load)
    k.draw()
    return k.root
