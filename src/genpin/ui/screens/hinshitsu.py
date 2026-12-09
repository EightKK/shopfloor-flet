"""品質・訂正（Web 画面）：保留・不合格のロットの処置、検査記録、完了の取消（班長）。

タブ1「保留・不合格」：左＝処置が必要なロットの表（自拠点／すべて）とスキャン欄、右＝選んだロットの状況と操作
  （不適合を起票・特別採用・リワーク・廃棄・保留を解除）。業務フロー flow3 の保留〜処置。
タブ2「検査記録」：ロットを読み、工程ごとの検査規格を選び、項目の測定値・OK/NG を入れて登録する（計量は規格から判定）。
  不合格なら不適合を起票して保留にする（サービス側）。
タブ3「完了の取消」：ロットを読み、そのロットの完了（対象・産出）を選んで取り消す。下流で使われていれば取り消せない。
"""
from __future__ import annotations

import flet as ft

from genpin.schema.codes import label
from genpin.services import hinshitsu as hs
from genpin.services import koutei_jisseki as kj

from .. import components as C
from .. import theme as T

ROUTE = "/hinshitsu"
TITLE = "品質・訂正"
GROUP = "実行"
ORDER = 40
ICON = ft.Icons.FACT_CHECK_OUTLINED
FIORI_SURFACE = True   # SAP Fiori風では自分で面を持つ（C.fiori_page）
KENGEN = [("HORYUU", "WRITE"), ("KOUTEI_JISSEKI", "APPROVE")]   # 権限で出し分けるときに必要な権限（どれか1つ。services/kengen.py）

TABS = ["保留・不合格", "検査記録", "完了の取消"]


def _hin(r: dict) -> str:
    return f"{r.get('itm_cd') or ''} {r.get('sub1') or ''}".strip()


def _qty(r: dict) -> str:
    return f"{C.fmt_qty(r.get('suuryou'))} {r.get('tani') or ''}".strip()


def _state_badges(lot: dict, futekigou: dict | None = None) -> list[ft.Control]:
    out: list[ft.Control] = []
    if futekigou and futekigou.get("joutai_kbn") == "DECIDED" and futekigou.get("shochi_kbn"):
        out.append(C.badge(f"{label('SHOCHI_KBN', futekigou['shochi_kbn'])}中", "primary"))
    if lot.get("horyuu_flg"):
        out.append(C.badge("保留中", "error"))
    hk = lot.get("hinshitsu_joutai_kbn")
    if hk == "FAIL":
        out.append(C.badge("不合格", "error"))
    elif hk == "COND":
        out.append(C.badge("条件付き", "warn"))
    elif hk == "PASS":
        out.append(C.badge("合格", "ok"))
    b = lot.get("butsuri_joutai_kbn")
    if b in ("SCRAPPED", "CONSUMED", "SHIPPED"):
        out.append(C.badge(label("BUTSURI_JOUTAI_KBN", b), "neutral"))
    return out


class Hinshitsu:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.u = ctx.user
        self.root = ft.Container(expand=True)
        self.tab = int(params["tab"]) if str(params.get("tab", "")).isdigit() and int(params["tab"]) < 3 else 0
        # タブ1
        self.all_kyoten = False
        self.rows: list[dict] = []
        self.sel: str | None = params.get("no") or params.get("genpinhyo_no")
        self.info: dict | None = None
        self.err = None
        # タブ2
        self.k_no: str | None = None
        self.k_cand: dict | None = None
        self.k_spec = 0
        self.k_vals: dict = {}
        self.k_badges: dict = {}
        self.k_total: ft.Container | None = None
        self.k_btn: ft.Container | None = None
        self.k_nukitori = ""
        self.k_result: dict | None = None
        self.k_err = None
        self.k_rireki: list[dict] = []
        # タブ3
        self.t_no: str | None = None
        self.t_rows: list[dict] = []
        self.t_sel = None
        self.t_result: dict | None = None
        self.t_err = None

    # ---------------------------------------------------------------- 共通
    async def guarded(self, fn, on_error=None):
        return await C.run_guarded(self.ctx, fn, on_error=on_error)

    async def set_tab(self, i: int):
        self.tab = i
        if i == 0:
            await self.load_list()
        self.draw()

    def draw(self):
        body = [self.tab_list, self.tab_kensa, self.tab_torikeshi][self.tab]()
        tabs = C.tabs([(TABS[0], len(self.rows) if self.rows else None), (TABS[1], None), (TABS[2], None)],
                      self.tab, self.set_tab)
        if C.is_fiori():   # タブは白い帯、保留・不合格は一覧と詳細の2列（Flexible Column Layout）
            self.root.content = C.fiori_page(body, tabs=tabs, own_surface=True)   # どのタブも C.fcl の列
            try:
                self.root.update()
            except Exception:  # noqa: BLE001
                pass
            return
        self.root.content = ft.Column([C.tabs([(TABS[0], len(self.rows) if self.rows else None), (TABS[1], None),
                                               (TABS[2], None)], self.tab, self.set_tab),
                                       ft.Container(body, expand=True, padding=ft.Padding.only(top=10))],
                                      spacing=0, expand=True)
        try:
            self.root.update()
        except Exception:  # noqa: BLE001
            pass

    # ================================================================ タブ1：保留・不合格
    async def load_list(self):
        kyoten = None if self.all_kyoten else self.u.get("kyoten_cd")
        r = await self.guarded(lambda: hs.youshochi_ichiran(self.db, kyoten_cd=kyoten))
        self.rows = r or []
        self.ctx.log("hinshitsu-list", {"kyoten": kyoten, "rows": len(self.rows)})
        if self.sel:
            await self.load_info(self.sel)

    async def load_info(self, no: str):
        self.err = None

        async def on_err(ge):
            self.err = ge
            self.info = None

        self.info = await self.guarded(lambda: hs.lot_hinshitsu(self.db, no), on_error=on_err)
        if self.info:
            self.sel = self.info["lot"]["genpinhyo_no"]
            self.ctx.log("hinshitsu-lot", self.sel)

    async def set_kyoten(self, all_kyoten: bool):
        if self.all_kyoten == all_kyoten:
            return
        self.all_kyoten = all_kyoten
        await self.load_list()
        self.draw()

    async def pick(self, no):
        self.sel = no
        await self.load_info(no)
        self.draw()

    async def on_scan(self, v: str):
        await self.pick(v.strip())

    async def list_kouho(self):
        return [{"value": r["genpinhyo_no"], "label": r["genpinhyo_no"], "sub": f"{_hin(r)}　{_qty(r)}"} for r in self.rows]

    async def after_action(self, msg: str, level: str = "info"):
        self.ctx.notify(msg, level)
        await self.load_list()
        self.draw()

    def ask(self, title: str, message: str, fn, ok_text: str, danger: bool = False):
        async def run():
            async def on_err(ge):
                self.err = ge
                self.draw()

            r = await self.guarded(fn, on_error=on_err)
            if r is not None:
                self.err = None
                await self.after_action(*r)

        C.confirm_dialog(self.ctx, title, message, run, ok_text=ok_text, danger=danger)

    def do_kihyou(self):
        no = self.sel
        items = [{"value": c, "label": label("HORYUU_RIYUU_KBN", c)} for c in ("QUALITY", "CUSTOMER", "INVEST", "OTHER")]

        async def chosen(code):
            async def on_err(ge):
                self.err = ge
                self.draw()

            r = await self.guarded(lambda: hs.futekigou_kihyou(self.db, self.u["user_cd"], no, horyuu_riyuu_kbn=code),
                                   on_error=on_err)
            if r:
                self.ctx.log("hinshitsu-kihyou", r["futekigou_no"])
                if r.get("jidou_kaijo"):
                    self.ctx.log("jidou-kaijo", {"no": no, "kaijo": len(r["jidou_kaijo"])})
                await self.after_action(f"不適合 {r['futekigou_no']} を起票し、{no} を保留にしました"
                                        + C.jidou_kaijo_bun(r.get("jidou_kaijo")), "warn")

        C.choice_dialog(self.ctx, "保留の理由", items, chosen)

    def do_shochi(self, kbn: str):
        no = self.sel
        name = label("SHOCHI_KBN", kbn)

        async def fn():
            r = await hs.shochi_kettei(self.db, self.u["user_cd"], no, kbn)
            self.ctx.log("hinshitsu-shochi", {"no": no, "shochi": kbn, "futekigou": r["futekigou_no"]})
            if kbn == "REWORK":
                m = f"{no} をリワークにしました（戻り先 {r['modorisaki']['step_no']} {r['modorisaki']['koutei_mei']}）"
            elif kbn == "CONCESSION":
                ik = r.get("ikisaki")
                m = f"{no} を特別採用にしました" + (f"（次は {ik['step_no']} {ik['koutei_mei']}）" if ik else "")
            else:
                m = f"{no} を廃棄しました"
            if r.get("jidou_kaijo"):
                self.ctx.log("jidou-kaijo", {"no": no, "kaijo": len(r["jidou_kaijo"])})
                return m + C.jidou_kaijo_bun(r["jidou_kaijo"]), "warn"
            return m, "info"

        msg = {"REWORK": f"{no} をリワークの戻り先へ戻します。",
               "CONCESSION": f"{no} を特別採用にし、保留を解除します。",
               "SCRAP": f"{no} を全数廃棄します。取り消せません。"}[kbn]
        self.ask(f"処置：{name}", msg, fn, f"{name}にする", danger=kbn == "SCRAP")

    def do_kaijo(self):
        no = self.sel

        async def fn():
            r = await hs.horyuu_kaijo(self.db, self.u["user_cd"], no)
            self.ctx.log("hinshitsu-kaijo", no)
            return f"{no} の保留を解除しました（{r['kaijo_kensuu']}件）", "info"

        self.ask("保留の解除", f"{no} の保留を解除します。", fn, "解除する")

    @staticmethod
    def kigen_view(i: dict, attr: bool = False) -> ft.Control:
        """製造日・使用期限（期限切れは赤・間近は橙の札。変更の履歴があれば最後の理由。DESIGN_NOTES 169・173）。"""
        lot = i["lot"]
        v = f"{lot['seizou_bi']}　期限 {lot['shiyou_kigen_bi'] or 'なし'}"
        b = {"GIRE": [C.badge("期限切れ", "error")], "MAJIKA": [C.badge("期限間近", "warn")]}.get(i.get("kigen_joutai"), [])
        rire = i.get("kigen_rireki") or []
        sub = f"変更 {C.fmt_dt(rire[0]['henkou_nichiji'], fmt='%m/%d')}：{rire[0]['henkou_riyuu']}" if rire else None
        if attr:
            return ft.Column([ft.Row([C.txt(v, T.FS_BODY, bold=True)] + b, spacing=6, wrap=True)]
                             + ([C.txt(sub, T.FS_SMALL, color=T.SUB, max_lines=1)] if sub else []), spacing=0, tight=True)
        return ft.Row([C.label_value("製造日・使用期限", v, sub=sub)] + b, spacing=8, wrap=True,
                      vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def do_kigen(self):
        """使用期限の変更（新しい期限と理由。空の期限で「期限なし」。DESIGN_NOTES 173）。"""
        lot = self.info["lot"]
        no = lot["genpinhyo_no"]
        v = {"kigen": lot["shiyou_kigen_bi"] or "", "riyuu": ""}
        err = ft.Container(key="kigen_err")

        async def ok():
            async def on_err(ge):
                err.content = C.error_to_panel(ge)
                try:
                    err.update()
                except Exception:  # noqa: BLE001
                    pass

            r = await self.guarded(lambda: hs.kigen_henkou(self.db, self.u["user_cd"], no, v["kigen"].strip() or None,
                                                           v["riyuu"]), on_error=on_err)
            if r:
                C.close_dialog(self.ctx)
                self.ctx.log("kigen-henkou", {"no": no, "kigen": r["ato_kigen_bi"]})
                await self.after_action(f"{no} の使用期限を {r['ato_kigen_bi'] or 'なし'} にしました")

        content = ft.Column([
            C.txt(f"{no}　製造 {lot['seizou_bi']}　今の期限 {lot['shiyou_kigen_bi'] or 'なし'}", T.FS_BODY),
            C.text_input(v["kigen"], hint="新しい使用期限（空で期限なし）", key="kigen_bi",
                         on_change=lambda x: v.__setitem__("kigen", x)),
            C.text_input("", hint="理由（再検査で延長など）", key="kigen_riyuu", on_change=lambda x: v.__setitem__("riyuu", x)),
            err], spacing=12, tight=True)
        dlg = ft.AlertDialog(
            modal=True, title=C.txt("使用期限の変更", T.FS_H2, bold=True), content=ft.Container(content, width=560),
            actions=[C.outline_button("やめる", lambda: C.close_dialog(self.ctx), width=140, key="dlg_cancel"),
                     C.primary_button("期限を変える", ok, width=200, height=T.BTN_H, key="dlg_ok")],
            actions_alignment=ft.MainAxisAlignment.END, shape=ft.RoundedRectangleBorder(radius=T.RADIUS_CARD),
            bgcolor=T.SURFACE)
        self.ctx.page.show_dialog(dlg)

    def tab_list(self) -> ft.Control:
        scan = C.ScanField(self.ctx, "現品票をスキャン", self.on_scan, candidates=self.list_kouho, key="hs_scan")
        scan.control.expand = True
        t = C.SelTable([("現品票番号", 168), ("品目・工程", 5), ("数量", 84, "right"), ("", 12), ("状態・理由", 5)],
                       self.pick, key="hs")
        rows = []
        for r in self.rows:
            reason = []
            if r["horyuu"]:
                reason.append(r["horyuu"]["bikou"] or label("HORYUU_RIYUU_KBN", r["horyuu"]["horyuu_riyuu_kbn"]))
            f = r["futekigou"]
            if f:
                reason.append(f"{f['futekigou_no']}"
                              + (f"（{label('SHOCHI_KBN', f['shochi_kbn'])}）" if f["shochi_kbn"] else "（処置前）"))
            if not reason and r.get("hinshitsu_joutai_kbn") == "FAIL":
                reason.append("処置待ち")
            rows.append([C.txt(r["genpinhyo_no"], T.FS_BODY, bold=True, no_wrap=True),
                         ft.Column([C.txt(r.get("hinmoku_mei") or _hin(r), T.FS_BODY, max_lines=1),
                                    C.txt("　".join(x for x in (r["shozai_kyoten_cd"] if self.all_kyoten else "", _hin(r),
                                                                f"{r['step_no'] or ''} {r['koutei_mei'] or ''}".strip()) if x),
                                          T.FS_SMALL, color=T.SUB, max_lines=1)], spacing=0, tight=True),
                         _qty(r), "",
                         ft.Column([ft.Row(_state_badges(r, f), spacing=6),
                                    C.txt("　".join(reason), T.FS_SMALL, color=T.SUB, max_lines=1)] if reason
                                   else [ft.Row(_state_badges(r, f), spacing=6)], spacing=2, tight=True)])
        t.set_rows(rows, [r["genpinhyo_no"] for r in self.rows], self.sel, empty_text="処置が必要なロットはありません")
        # 見る範囲：自分の拠点／すべての拠点（選んでいる方に印）
        head = ft.Row([scan.control,
                       C.button(self.u.get("kyoten_cd") or "", lambda: self.set_kyoten(False), width=76,
                                selected=not self.all_kyoten, height=56, key="hs_kyoten_jibun", tooltip="自分の拠点だけ"),
                       C.button("全拠点", lambda: self.set_kyoten(True), width=92, selected=self.all_kyoten, height=56,
                                key="hs_kyoten")],
                      spacing=T.GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        if C.is_fiori():   # 左の列＝表のツールバー（題と件数）＋スキャン＋表、右の列＝選んだロットの Object page
            begin = ft.Container(ft.Column([C.list_toolbar("処置が必要なロット", len(self.rows)), head,
                                            ft.Container(t.control, expand=True)], spacing=10, expand=True), padding=16)
            return C.fcl(begin, self.detail(), ratio=(6, 4))
        left = ft.Column([head, ft.Container(t.control, expand=True)], spacing=10, expand=63)
        return ft.Row([left, ft.Container(width=1, bgcolor=T.LINE), ft.Container(self.detail(), expand=37)],
                      spacing=16, vertical_alignment=ft.CrossAxisAlignment.STRETCH, expand=True)

    def detail(self) -> ft.Control:
        fiori = C.is_fiori()
        if self.err and not self.info:
            e = ft.Column([C.error_to_panel(self.err)], tight=True)
            return C.column_page(e) if fiori else e
        if not self.info:
            if fiori:
                return C.empty_page("ロットが選ばれていません",
                                    hint="処置するロットを左の表から選ぶか、現品票をスキャンしてください")
            return ft.Container(C.next_step("処置するロットを左の表から選ぶか、現品票をスキャンしてください"),
                                padding=ft.Padding.symmetric(vertical=18, horizontal=4))
        i = self.info
        lot = i["lot"]
        f = i["futekigou"]
        dead = lot["butsuri_joutai_kbn"] in ("SCRAPPED", "CONSUMED", "SHIPPED")
        ctrls: list[ft.Control] = [
            C.genpin_no(lot["genpinhyo_no"], T.FS_NO, key="hs_no"),
            ft.Row(_state_badges(lot, f), spacing=6, wrap=True),
            ft.Row([C.label_value("品目", _hin(lot), sub=lot.get("hinmoku_mei")),
                    C.label_value("数量", _qty(lot), bold=True)], spacing=28),
            C.label_value("所在", f"{lot['shozai_kyoten_cd']} {lot['shozai_kyoten_mei'] or ''}"
                                  + (f"　{lot['shozai_hokan_basho_mei']}" if lot.get("shozai_hokan_basho_mei") else "")),
            C.label_value("工程", f"{i['step']['step_no']} {i['step']['koutei_mei']}（{i['step']['koutei_group_mei']}）　"
                                  f"{label('KOUTEI_JOUTAI_KBN', lot.get('koutei_joutai_kbn'))}" if i["step"] else "—"),
            self.kigen_view(i),
        ]
        for h in i["horyuu"]:
            ctrls.append(C.status_line(f"保留：{h['bikou'] or label('HORYUU_RIYUU_KBN', h['horyuu_riyuu_kbn'])}", "error",
                                       sub=C.fmt_dt(h["horyuu_nichiji"], fmt="%m/%d %H:%M")))
        if f:
            ctrls.append(C.status_line(f"不適合 {f['futekigou_no']}　{label('T_FUTEKIGOU.JOUTAI_KBN', f['joutai_kbn'])}"
                                       + (f"（{label('SHOCHI_KBN', f['shochi_kbn'])}）" if f["shochi_kbn"] else ""),
                                       "warn" if f["joutai_kbn"] == "OPEN" else "info"))
        if self.err:
            ctrls.append(C.error_to_panel(self.err))
        if i["sagyou_chuu"]:
            ctrls.append(C.message_panel("作業中です。工程実績入力で着手を取り消すか完了してから処置してください。", "WARN"))
        decided = bool(f and f["joutai_kbn"] == "DECIDED")
        can_shochi = not dead and not i["sagyou_chuu"] and not decided
        need = lot["horyuu_flg"] or lot["hinshitsu_joutai_kbn"] == "FAIL" or (f and f["joutai_kbn"] == "OPEN")
        can_kaijo = bool(lot["horyuu_flg"] and lot["hinshitsu_joutai_kbn"] != "FAIL" and not (f and f["joutai_kbn"] == "OPEN"))
        # 次にすること（今できる操作を1行で）
        if dead:
            tsugi = None
        elif decided:
            tsugi = f"処置は決まっています（{label('SHOCHI_KBN', f['shochi_kbn'])}）。工程実績入力で続けます"
        elif can_shochi and need:
            tsugi = "処置を選んでください"
        elif can_kaijo:
            tsugi = "問題が無ければ「保留を解除」、不適合なら起票します"
        else:
            tsugi = None
        tsugi_ctrl = C.next_step(tsugi, key="hs_tsugi") if tsugi else None
        if tsugi_ctrl:
            ctrls.append(tsugi_ctrl)
        btns = [
            ft.Row([C.outline_button("リワーク", lambda: self.do_shochi("REWORK"), expand=1, sub="前の工程でやり直す",
                                     disabled=not (can_shochi and need and i["rework_dekiru"]), key="btn_rework"),
                    C.outline_button("特別採用", lambda: self.do_shochi("CONCESSION"), expand=1, sub="このまま先へ進める",
                                     disabled=not (can_shochi and need), key="btn_tokusai")],
                   spacing=T.GAP),
            ft.Row([C.button("廃棄", lambda: self.do_shochi("SCRAP"), kind="danger", expand=1, sub="全数を捨てる",
                             disabled=not can_shochi, key="btn_haiki"),
                    C.outline_button("保留を解除", self.do_kaijo, expand=1, sub="問題なしで再開",
                                     disabled=not can_kaijo, key="btn_kaijo")],
                   spacing=T.GAP),
            C.outline_button("不適合を起票して保留", self.do_kihyou, icon=ft.Icons.REPORT_GMAILERRORRED,
                             disabled=dead or bool(f), key="btn_kihyou"),
            C.button("トレース照会", lambda: self.ctx.navigate("/trace", no=lot["genpinhyo_no"]), kind="text",
                     icon=ft.Icons.ACCOUNT_TREE_OUTLINED, key="btn_trace"),
            C.button("使用期限を変える", self.do_kigen, kind="text", icon=ft.Icons.EVENT_OUTLINED, disabled=dead,
                     key="btn_kigen"),
        ]
        if fiori:
            # Object page：見出し（番号・状態の札・要点。右に関連の操作）、セクション「状況」「処置」
            header = C.object_header(
                C.genpin_no(lot["genpinhyo_no"], T.FS_NO, key="hs_no"), tags=_state_badges(lot, f),
                attrs=[("品目", ft.Column([C.txt(_hin(lot), T.FS_BODY, bold=True),
                                           C.txt(lot.get("hinmoku_mei") or "", T.FS_SMALL, color=T.SUB)],
                                          spacing=0, tight=True)),
                       ("数量", _qty(lot)),
                       ("所在", f"{lot['shozai_kyoten_cd']} {lot['shozai_kyoten_mei'] or ''}"
                               + (f"　{lot['shozai_hokan_basho_mei']}" if lot.get("shozai_hokan_basho_mei") else "")),
                       ("工程", f"{i['step']['step_no']} {i['step']['koutei_mei']}（{i['step']['koutei_group_mei']}）"
                               if i["step"] else "—"),
                       ("製造日・使用期限", self.kigen_view(i, attr=True))],
                actions=[btns[3], btns[4]])
            joukyou = [c for c in ctrls[6:] if c is not tsugi_ctrl]
            sections: list[ft.Control] = [tsugi_ctrl] if tsugi_ctrl else []
            if joukyou:
                sections.append(C.obj_section("状況", joukyou))
            sections.append(C.obj_section("処置", btns[:2], actions=[btns[2]]))
            return C.object_page(header, sections)
        return ft.Column(ctrls + [ft.Container(height=4)] + btns, spacing=12, scroll=ft.ScrollMode.AUTO)

    # ================================================================ タブ2：検査記録
    async def k_scan(self, v: str):
        no = v.strip()
        self.k_err = None
        self.k_result = None

        async def on_err(ge):
            self.k_err = ge
            self.k_cand = None

        c = await self.guarded(lambda: hs.kensa_kikaku_kouho(self.db, no), on_error=on_err)
        if c:
            self.k_no = c["lot"]["genpinhyo_no"]
            self.k_cand = c
            self.k_spec = 0
            self.k_vals = {}
            self.k_nukitori = ""
            self.k_rireki = await hs.kensa_rireki(self.db, self.k_no)
            self.ctx.log("kensa-lot", {"no": self.k_no, "kikaku": len(c["kikaku"])})
            if not c["kikaku"]:
                self.k_err = {"message": f"品目 {_hin(c['lot'])} には検査規格がありません。", "level": "WARN"}
        self.draw()

    async def k_kouho(self):
        rows = await hs.kensa_kouho(self.db, self.u.get("kyoten_cd"))
        return [{"value": r["genpinhyo_no"], "label": r["genpinhyo_no"],
                 "sub": f"{_hin(r)}　{_qty(r)}　{label('HINSHITSU_JOUTAI_KBN', r['hinshitsu_joutai_kbn'])}"} for r in rows]

    def spec(self) -> dict | None:
        if not self.k_cand or not self.k_cand["kikaku"]:
            return None
        return self.k_cand["kikaku"][min(self.k_spec, len(self.k_cand["kikaku"]) - 1)]

    async def k_set_spec(self, i: int):
        self.k_spec = i
        self.k_vals = {}
        self.draw()

    def k_judge(self, it: dict) -> str | None:
        v = self.k_vals.get(it["koumoku_no"])
        if it["hantei_houshiki_kbn"] in (None, "VAR"):
            try:
                return hs.koumoku_hantei(it, v)
            except Exception:  # noqa: BLE001  (数でない入力)
                return None
        return v if v in ("OK", "NG") else None

    def k_overall(self) -> str | None:
        s = self.spec()
        if not s:
            return None
        js = [self.k_judge(it) for it in s["koumoku"]]
        if any(j is None for j in js):
            return None
        return "FAIL" if "NG" in js else "PASS"

    def k_refresh_badges(self):
        s = self.spec()
        if not s:
            return
        for it in s["koumoku"]:
            b = self.k_badges.get(it["koumoku_no"])
            if b is not None:
                b.content = self.judge_badge(self.k_judge(it))
                try:
                    b.update()
                except Exception:  # noqa: BLE001
                    pass
        for slot, view in ((self.k_total, self.total_view), (self.k_btn, self.touroku_button)):
            if slot is not None:
                slot.content = view()
                try:
                    slot.update()
                except Exception:  # noqa: BLE001
                    pass

    def touroku_button(self) -> ft.Control:
        return C.primary_button("検査結果を登録", self.k_touroku, width=240, key="k_touroku",
                                disabled=self.k_overall() is None)

    @staticmethod
    def judge_badge(j: str | None) -> ft.Control:
        if j == "OK":
            return C.badge("OK", "ok")
        if j == "NG":
            return C.badge("NG", "error")
        return C.badge("未判定", "neutral")

    def total_view(self) -> ft.Control:
        o = self.k_overall()
        if o is None:
            return C.txt("総合判定　未判定", T.FS_BODY, color=T.SUB)
        return ft.Row([C.txt("総合判定", T.FS_BODY, color=T.SUB),
                       C.badge(label("T_KENSA_KEKKA.HANTEI_KBN", o), "ok" if o == "PASS" else "error", size=T.FS_BODY)],
                      spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def k_on_value(self, no: int, v: str):
        self.k_vals[no] = v.strip()
        self.k_refresh_badges()

    async def k_on_okng(self, no: int, v: str):
        self.k_vals[no] = v
        self.draw()

    async def k_touroku(self):
        s = self.spec()
        if not s or self.k_overall() is None:
            return
        meisai = []
        for it in s["koumoku"]:
            v = self.k_vals.get(it["koumoku_no"])
            if it["hantei_houshiki_kbn"] in (None, "VAR"):
                meisai.append({"koumoku_no": it["koumoku_no"], "sokuteichi": v})
            else:
                meisai.append({"koumoku_no": it["koumoku_no"], "hantei_kbn": v})
        nuki = self.k_nukitori.strip() or None
        no = self.k_no

        async def on_err(ge):
            self.k_err = ge
            self.draw()

        r = await self.guarded(lambda: hs.kensa_touroku(self.db, self.u["user_cd"], no, s["koutei_cd"], meisai=meisai,
                                                        nukitori_suu=nuki), on_error=on_err)
        if r:
            self.k_err = None
            self.k_result = r
            self.k_vals = {}
            self.k_rireki = await hs.kensa_rireki(self.db, no)
            self.ctx.log("kensa-touroku", {"no": no, "hantei": r["hantei_kbn"], "futekigou": r["futekigou_no"]})
            sueoki = "。不合格のままです。処置（特別採用・リワーク）で戻してください" if r.get("hinshitsu_sueoki") else ""
            self.ctx.notify(f"検査結果 {r['kensa_kekka_no']} を登録しました（{label('T_KENSA_KEKKA.HANTEI_KBN', r['hantei_kbn'])}）"
                            + sueoki + C.jidou_kaijo_bun(r.get("jidou_kaijo")),
                            "warn" if r["hantei_kbn"] == "FAIL" or sueoki or r.get("jidou_kaijo") else "info")
            self.draw()

    def tab_kensa(self) -> ft.Control:
        scan = C.ScanField(self.ctx, "検査するロットの現品票をスキャン", self.k_scan, candidates=self.k_kouho, key="k_scan")
        left: list[ft.Control] = [scan.control]
        parts: dict = {}   # SAP Fiori風で組み直すための部品（標準の組み方には使わない）
        if self.k_err:
            left.append(parts.setdefault("err", C.error_to_panel(self.k_err)))
        if not self.k_cand and not self.k_err:
            left.append(parts.setdefault("tsugi", C.next_step("検査するロットの現品票をスキャンすると、検査規格の項目が出ます",
                                                              key="k_tsugi")))
        s = self.spec()
        self.k_badges = {}
        self.k_total = None
        self.k_btn = None
        if self.k_cand:
            lot = self.k_cand["lot"]
            left.append(ft.Row([C.genpin_no(lot["genpinhyo_no"], T.FS_H1, key="k_no"),
                                C.txt(f"{_hin(lot)}　{lot.get('hinmoku_mei') or ''}　{_qty(lot)}", T.FS_BODY, color=T.SUB,
                                      expand=True, max_lines=1)] + _state_badges(lot),
                               spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        if s:
            ks = self.k_cand["kikaku"]
            left.append(parts.setdefault("spec", ft.Row(
                [C.button(f"{k['koutei_mei']}　第{k['han']}版", (lambda ii=i: self.k_set_spec(ii)),
                          selected=i == self.k_spec, key=f"k_spec_{i}", width=280,
                          sub="今の工程" if k["genzai"] else None) for i, k in enumerate(ks)],
                spacing=T.GAP, wrap=True)))
            t = C.Table([("No", 50), ("検査項目", 4), ("規格", 3), ("", 12), ("測定値・判定", 4), ("判定", 90, "center")],
                        scroll=False)
            rows = []
            for it in s["koumoku"]:
                no = it["koumoku_no"]
                kbn = it["hantei_houshiki_kbn"]
                if kbn in (None, "VAR"):
                    rng = f"{C.fmt_qty(it['kagen'], blank='')} 〜 {C.fmt_qty(it['jougen'], blank='')}"
                    inp = C.text_input(self.k_vals.get(no, ""), hint="測定値", width=180,
                                       keyboard=ft.KeyboardType.NUMBER, key=f"k_val_{no}",
                                       on_change=lambda v, nn=no: self.k_on_value(nn, v))
                else:
                    rng = label("HANTEI_HOUSHIKI_KBN", kbn)
                    cur = self.k_vals.get(no)
                    inp = ft.Row([C.button("OK", (lambda nn=no: self.k_on_okng(nn, "OK")), selected=cur == "OK",
                                           width=90, key=f"k_ok_{no}"),
                                  C.button("NG", (lambda nn=no: self.k_on_okng(nn, "NG")), selected=cur == "NG",
                                           width=90, key=f"k_ng_{no}")], spacing=T.GAP)
                b = ft.Container(self.judge_badge(self.k_judge(it)))
                self.k_badges[no] = b
                rows.append([str(no), it["kensa_koumoku_mei"] or "", C.txt(rng, T.FS_SUB, color=T.SUB), "", inp, b])
            t.set_rows(rows)
            left.append(parts.setdefault("table", t.control))
            parts["n"] = len(rows)
            self.k_total = ft.Container(self.total_view())
            self.k_btn = ft.Container(self.touroku_button())
            nuki = parts.setdefault("nuki", C.text_input(
                self.k_nukitori, hint=s.get("nukitori_houshiki_kbn") or "抜取数", width=200,
                keyboard=ft.KeyboardType.NUMBER, key="k_nukitori", on_change=lambda v: setattr(self, "k_nukitori", v)))
            left.append(ft.Row([C.txt("抜取数", T.FS_SUB, color=T.SUB), nuki, ft.Container(expand=True), self.k_total,
                                self.k_btn],
                               spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        if self.k_result:
            r = self.k_result
            if r["hantei_kbn"] == "FAIL":
                left.append(parts.setdefault("result", C.message_panel(
                    f"不合格です。不適合 {r['futekigou_no']} を起票し、保留にしました。"
                    "現物を保留置場に置き、「保留・不合格」で処置を決めてください。", "ERROR")))
            else:
                left.append(parts.setdefault("result", C.status_line(
                    f"{r['kensa_kekka_no']}　{label('T_KENSA_KEKKA.HANTEI_KBN', r['hantei_kbn'])} で登録しました"
                    + ("（不合格のまま。処置で戻してください）" if r.get("hinshitsu_sueoki") else ""),
                    "warn" if r.get("hinshitsu_sueoki") else "ok")))
        right: list[ft.Control] = [C.txt("検査の履歴", T.FS_SUB, color=T.SUB, bold=True)]
        if not self.k_rireki:
            right.append(C.txt("—", T.FS_BODY, color=T.FAINT))
        for x in self.k_rireki:
            right.append(C.list_row(ft.Row([C.badge(label("T_KENSA_KEKKA.HANTEI_KBN", x["hantei_kbn"]),
                                                    "error" if x["hantei_kbn"] == "FAIL" else "ok"),
                                            C.txt(x["kensa_kekka_no"], T.FS_SUB, bold=True)], spacing=8),
                                    subtitle=f"{x['koutei_mei'] or ''}　{C.fmt_dt(x['touroku_nichiji'], fmt='%m/%d %H:%M')}"
                                             f"　{x['kensasha'] or ''}"))
        if C.is_fiori():
            return self._kensa_fiori(scan, parts, right[1:])
        return ft.Row([ft.Column(left, spacing=12, expand=7, scroll=ft.ScrollMode.AUTO),
                       ft.Container(width=1, bgcolor=T.LINE),
                       ft.Column(right, spacing=4, expand=3, scroll=ft.ScrollMode.AUTO)],
                      spacing=16, vertical_alignment=ft.CrossAxisAlignment.STRETCH, expand=True)

    def _kensa_fiori(self, scan, parts: dict, rireki: list) -> ft.Control:
        """SAP Fiori風の検査記録：左の列＝スキャン＋ロットの見出し＋「検査規格」「検査項目」＋フッター（抜取数・総合判定・
        登録）、右の列＝検査の履歴。"""
        heads: list[ft.Control] = [ft.Container(scan.control, padding=ft.Padding.only(left=16, right=16, top=16, bottom=12))]
        if self.k_cand:
            lot = self.k_cand["lot"]
            heads.append(C.object_header(C.genpin_no(lot["genpinhyo_no"], T.FS_H1 + 2, key="k_no"),
                                         sub=f"{_hin(lot)}　{lot.get('hinmoku_mei') or ''}", tags=_state_badges(lot),
                                         attrs=[("数量", _qty(lot))]))
        body: list[ft.Control] = [parts[k] for k in ("err", "tsugi") if k in parts]
        if "spec" in parts:
            body.append(C.obj_section("検査規格", parts["spec"]))
        if "table" in parts:
            body.append(C.obj_section("検査項目", parts["table"], count=parts.get("n")))
        if "result" in parts:
            body.append(parts["result"])
        footer = None
        if "nuki" in parts:
            footer = C.footer_bar([self.k_total, self.k_btn], lead=[C.txt("抜取数", T.FS_SUB, color=T.SUB), parts["nuki"]])
        begin = C.column_page(ft.Column(body, spacing=20, tight=True), header=ft.Column(heads, spacing=0, tight=True),
                              footer=footer)
        mid = C.column_page(C.obj_section("検査の履歴", (rireki if self.k_rireki else [C.empty_state("ありません")]),
                                          count=len(self.k_rireki)))
        return C.fcl(begin, mid, ratio=(7, 3))

    # ================================================================ タブ3：完了の取消
    async def t_scan(self, v: str):
        no = v.strip()
        self.t_err = None
        self.t_result = None
        self.t_sel = None

        async def on_err(ge):
            self.t_err = ge

        r = await self.guarded(lambda: hs.kanryou_ichiran(self.db, no), on_error=on_err)
        if r is not None:
            self.t_no = no
            self.t_rows = r
            self.t_sel = r[0]["koutei_jisseki_id"] if r else None
            self.ctx.log("torikeshi-lot", {"no": no, "rows": len(r)})
        self.draw()

    async def t_kouho(self):
        rows = await hs.torikeshi_kouho(self.db, self.u.get("kyoten_cd"))
        seen, out = set(), []
        for r in rows:
            if r["genpinhyo_no"] in seen:
                continue
            seen.add(r["genpinhyo_no"])
            out.append({"value": r["genpinhyo_no"], "label": r["genpinhyo_no"],
                        "sub": f"{r['koutei_mei']}　完了 {C.fmt_dt(r['kanryou_nichiji'], fmt='%m/%d %H:%M')}"})
        return out

    async def t_pick(self, k):
        self.t_sel = k
        self.draw()

    def t_do(self):
        row = next((r for r in self.t_rows if r["koutei_jisseki_id"] == self.t_sel), None)
        if not row:
            return

        async def run():
            async def on_err(ge):
                self.t_err = ge
                self.draw()

            r = await self.guarded(lambda: kj.kanryou_torikeshi(self.db, self.u["user_cd"], row["koutei_jisseki_id"]),
                                   on_error=on_err)
            if r:
                self.t_err = None
                self.t_result = r
                self.ctx.log("torikeshi", {"jisseki": row["koutei_jisseki_no"], "mukou": r["mukou_lots"]})
                self.ctx.notify(f"{row['koutei_jisseki_no']} の完了を取り消しました" + C.jidou_kaijo_bun(r.get("jidou_kaijo")),
                                "warn")
                self.t_rows = await hs.kanryou_ichiran(self.db, self.t_no) if self.t_no else []
                self.t_sel = None
                self.draw()

        extra = f"新しく作った現品票 {'、'.join(row['sanshutsu'])} は無効になります。" if row["sanshutsu"] else ""
        C.confirm_dialog(self.ctx, "完了の取消",
                         f"{row['moto_genpinhyo_no']} の「{row['step_no']} {row['koutei_mei']}」の完了を取り消し、"
                         f"着手前の待ちに戻します。{extra}", run, ok_text="取り消す", danger=True)

    def tab_torikeshi(self) -> ft.Control:
        scan = C.ScanField(self.ctx, "訂正するロットの現品票をスキャン", self.t_scan, candidates=self.t_kouho, key="t_scan")
        ctrls: list[ft.Control] = [scan.control]
        parts: dict = {}   # SAP Fiori風で組み直すための部品
        if self.t_no is None and not self.t_err:
            ctrls.append(parts.setdefault("tsugi", C.next_step("まちがえて完了を登録したロットの現品票をスキャンしてください",
                                                               key="t_tsugi")))
        if self.t_no is not None:
            ctrls.append(C.txt(f"{self.t_no} の完了", T.FS_H2 - 2, bold=True))
            t = C.SelTable([("工程実績", 196), ("対象ロット", 170), ("工程", 3), ("完了", 112), ("良品", 72, "right"),
                            ("不良", 60, "right"), ("", 12), ("産出した現品票", 3)], self.t_pick, key="tk")
            t.set_rows([[C.txt(r["koutei_jisseki_no"], T.FS_SUB, bold=True), r["moto_genpinhyo_no"],
                         f"{r['step_no']} {r['koutei_mei']}", C.fmt_dt(r["kanryou_nichiji"], fmt="%m/%d %H:%M"),
                         C.fmt_qty(r["ryouhin_suu"]), C.fmt_qty(r["furyou_suu"]), "",
                         C.txt("、".join(r["sanshutsu"]) or "—", T.FS_SUB, max_lines=2)] for r in self.t_rows],
                       [r["koutei_jisseki_id"] for r in self.t_rows], self.t_sel, empty_text="取り消せる完了はありません")
            ctrls.append(ft.Container(parts.setdefault("table", t.control), expand=True))
        if self.t_err:
            ctrls.append(parts.setdefault("err", C.error_to_panel(self.t_err)))
        if self.t_result:
            r = self.t_result
            ctrls.append(parts.setdefault("result", C.status_line(
                f"取り消しました。{r['lot']['genpinhyo_no']} は着手前の待ちに戻りました。"
                + (f"無効にした現品票：{'、'.join(r['mukou_lots'])}（ラベルを回収してください）" if r["mukou_lots"] else ""),
                "ok")))
        do_btn = C.button("完了を取り消す", self.t_do, kind="danger", width=240, height=T.BTN_H_MAIN,
                          disabled=self.t_sel is None, icon=ft.Icons.UNDO, key="t_do")
        if C.is_fiori():
            # 1列の Object page：スキャン＋ロットの見出し、セクション「完了」、フッターの右端に取消（終える操作）
            heads: list[ft.Control] = [ft.Container(scan.control,
                                                    padding=ft.Padding.only(left=16, right=16, top=16, bottom=12))]
            if self.t_no is not None:
                heads.append(C.object_header(self.t_no, key="t_no"))
            body: list[ft.Control] = [parts[k] for k in ("tsugi", "err", "result") if k in parts]
            if "table" in parts:
                body.insert(0, C.obj_section("完了", parts["table"], count=len(self.t_rows), expand=True))
            return C.fcl(C.column_page(ft.Column(body, spacing=16, expand=True), scroll=False,
                                       header=ft.Column(heads, spacing=0, tight=True), footer=C.footer_bar([do_btn])))
        ctrls.append(ft.Row([ft.Container(expand=True), do_btn]))
        return ft.Column(ctrls, spacing=12, expand=True)


async def build(ctx, params: dict) -> ft.Control:
    h = Hinshitsu(ctx, params)
    await h.load_list()
    if params.get("no") and h.tab == 1:
        await h.k_scan(params["no"])
    elif params.get("no") and h.tab == 2:   # 工程実績入力の登録結果の「完了を取り消す」から（そのロットの完了を出す）
        await h.t_scan(params["no"])
    h.draw()
    return h.root
