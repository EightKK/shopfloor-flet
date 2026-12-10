"""マスタ保守（Web 画面）。表定義から作る汎用の登録・変更・削除（services/hoshu.py）。

左＝表の一覧（組織・装置・品目・工程・製品BOP・検査規格・作業標準・共通）、中＝行の一覧（検索・絞り込み・新規・Excel/CSV 取込・
テンプレートの保存）、右＝選んだ行の入力欄（保存・複製・削除。版のある表は「新しい版」「承認」、品目と工程は「影響を確認」）。
製品BOP・工程グループの表は、表の形でまとめて入れる・確かめる所。1件ずつ直すのは製品構成（/kousei）で、選んだ行の
「製品構成で開く」で、その製品BOP・工程グループを製品構成で開く（services/kousei.hiraku_saki）。
"""
from __future__ import annotations

import sys

import flet as ft

from genpin.schema.codes import label
from genpin.services import hoshu, kousei, master, torikomi
from genpin.services.kengen import kengen_ari

from .. import components as C
from .. import theme as T

ROUTE = "/master-hoshu"
TITLE = "マスタ保守"
GROUP = "マスタ"
ORDER = 20
ICON = ft.Icons.EDIT_NOTE_OUTLINED
KENGEN = [("MASTER", "WRITE"), ("GENKA", "WRITE"), ("JUCHU", "WRITE")]   # 販売単価は受注の登録（DESIGN_NOTES 130・138）
CARD = False

LIST_W = 190
FORM_W = 340


def _picker(ctx, on_result=None) -> ft.FilePicker:
    """画面を開くたびに FilePicker を作り直す（settei と同じ。使い回すと2回目にファイル選択が開かない）。"""
    old = getattr(ctx, "_file_picker", None)
    if old is not None and old in ctx.page.services:
        ctx.page.services.remove(old)
    p = ft.FilePicker(on_result=on_result)
    ctx.page.services.append(p)
    ctx._file_picker = p
    ctx.page.update()
    return p


def _col_w(c: dict) -> int:
    """一覧の列の幅（C.Table の比率か px）。日付は1行に入る幅で固定する（比率では「2026-10」と「-08」に折れていた）。"""
    return 2 if c["kind"] in ("text", "ref") else 104 if c["kind"] == "date" else 1


def _show(c: dict, r: dict) -> str:
    v = r.get(c["col"])
    if v is None:
        return ""
    if c["kind"] == "ref":
        return r.get(c["col"] + "__label") or str(v)
    if c["kind"] == "code":
        return dict(c["codes"]).get(v, v)
    if c["kind"] == "num":
        return C.fmt_qty(v)
    return str(v)


class Hoshu:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.u = ctx.user
        self.root = ft.Container(expand=True)
        # 権限で出し分けるときは、保守できるまとまり（表の一覧の章）だけを出す（原価の表は原価の権限。hoshu.GROUP_KENGEN）
        self.groups = [g for g in hoshu.hoshu_tables() if not ctx.kengen_mode or kengen_ari(ctx.user.get("kengen"), g["kengen"])]
        tables = [t["table"] for g in self.groups for t in g["tables"]]
        self.table = params.get("table") if params.get("table") in tables else (
            "M_HINMOKU" if "M_HINMOKU" in tables or not tables else tables[0])
        self.meta = hoshu.hoshu_meta(self.table)
        self.kensaku = ""
        self.shibori: dict = {}
        self.res = {"rows": [], "kensuu": 0}
        self.sel = None
        self.form: dict | None = None    # {'id': None|int, 'vals': {col: 値}, 'labels': {col: 表示}}
        self.err = None
        self.picker = _picker(ctx, self.on_pick)

    @property
    def browser(self) -> bool:
        return sys.platform == "emscripten"

    async def load(self):
        self.res = await hoshu.hoshu_ichiran(self.db, self.table, kensaku=self.kensaku or None, shibori=self.shibori)
        self.ctx.log("hoshu-list", {"table": self.table, "kensuu": self.res["kensuu"]})

    async def reload(self):
        await C.run_guarded(self.ctx, self.load)
        self.draw()

    # ---- 操作 ----
    async def set_table(self, t: str):
        self.table, self.meta = t, hoshu.hoshu_meta(t)
        self.kensaku, self.shibori, self.sel, self.form, self.err = "", {}, None, None, None
        await self.reload()

    async def on_search(self, v: str):
        self.kensaku = v.strip()
        await self.reload()

    async def pick_row(self, rid):
        self.sel, self.err = rid, None
        r = await C.run_guarded(self.ctx, lambda: hoshu.hoshu_ichigyou(self.db, self.table, rid))
        if r:
            self.form = self.form_from(r, rid)
            self.ctx.log("hoshu-row", {"table": self.table, "id": rid})
        self.draw()

    def form_from(self, r: dict, rid) -> dict:
        vals, labels = {}, {}
        for c in self.meta["columns"]:
            v = r.get(c["col"])
            vals[c["col"]] = "" if v is None else (C.fmt_qty(v).replace(",", "") if c["kind"] == "num" else str(v))
            if c["kind"] == "ref":
                labels[c["col"]] = r.get(c["col"] + "__label") or ("" if v is None else str(v))
            elif c["kind"] == "code":
                labels[c["col"]] = dict(c["codes"]).get(v, "") if v else ""
        return {"id": rid, "vals": vals, "labels": labels}

    def new_row(self):
        self.sel, self.err = None, None
        vals = {c["col"]: "" for c in self.meta["columns"]}
        labels = {c["col"]: "" for c in self.meta["columns"] if c["kind"] in ("ref", "code")}
        # 法人は利用者の法人を既定に
        if "houjin_id" in vals and self.u.get("houjin_id"):
            vals["houjin_id"], labels["houjin_id"] = str(self.u["houjin_id"]), f"{self.u.get('houjin_cd')} {self.u.get('houjin_mei') or ''}"
        for k, v in self.shibori.items():
            vals[k] = str(v)
            labels[k] = self.shibori_label.get(k, str(v)) if hasattr(self, "shibori_label") else str(v)
        self.form = {"id": None, "vals": vals, "labels": labels}
        self.draw()

    async def fukusei(self):
        if not self.form or self.form["id"] is None:
            return
        f = await C.run_guarded(self.ctx, lambda: hoshu.hoshu_fukusei(self.db, self.table, self.form["id"]))
        if f:
            nf = self.form_from(f, None)
            self.sel, self.form = None, nf
            self.ctx.notify("複製しました。キー（コードなど）を直して保存してください")
            self.draw()

    async def choose(self, c: dict):
        if c["kind"] == "code":
            items = [{"value": cd, "label": f"{cd}　{ja}"} for cd, ja in c["codes"]]
        else:
            rows = await hoshu.hoshu_sentakushi(self.db, c["ref_table"])
            items = [{"value": r["value"], "label": r["label"]} for r in rows]
        if not c["required"]:
            items = [{"value": "", "label": "（なし）"}] + items

        def chosen(v):
            self.form["vals"][c["col"]] = "" if v in (None, "") else str(v)
            self.form["labels"][c["col"]] = next((i["label"] for i in items if i["value"] == v), "") if v not in (None, "") else ""
            self.draw()

        C.choice_dialog(self.ctx, c["jp"], items, chosen, height=420)

    async def hozon(self):
        f = self.form

        async def on_err(ge):
            self.err = ge
            self.draw()

        r = await C.run_guarded(self.ctx, lambda: hoshu.hoshu_hozon(self.db, self.u["user_cd"], self.table, f["vals"], f["id"]),
                                on_error=on_err)
        if r:
            self.err = None
            # 使用箇所の保存で、今の版に無い工程を指したまま移せずに残った行（DESIGN_NOTES 249）
            nokori = sum(x["kensuu"] for x in (r.get("tsukekae") or {}).get("nokori") or [])
            self.ctx.notify(f"{self.meta['jp']}を{'登録' if f['id'] is None else '変更'}しました" + (
                f"。今の版に無い工程を指す品目の割当など {nokori} 件は移せずに残っています（製品構成の見直す点から外せます）"
                if nokori else ""), "warn" if nokori else "info")
            self.ctx.log("hoshu-hozon", {"table": self.table, "id": r["id"], "new": f["id"] is None})
            self.sel = r["id"]
            self.form = self.form_from(r, r["id"])
            await self.reload()

    def sakujo(self):
        rid = self.form["id"]

        async def run():
            async def on_err(ge):
                self.err = ge
                self.draw()

            r = await C.run_guarded(self.ctx, lambda: hoshu.hoshu_sakujo(self.db, self.u["user_cd"], self.table, rid),
                                    on_error=on_err)
            if r:
                self.ctx.notify(f"{self.meta['jp']}を削除しました", "warn")
                self.ctx.log("hoshu-sakujo", {"table": self.table, "id": rid})
                self.sel, self.form, self.err = None, None, None
                await self.reload()

        C.confirm_dialog(self.ctx, "削除", f"この{self.meta['jp']}を削除します。", run, ok_text="削除する", danger=True)

    async def han_shinki(self):
        rid = self.form["id"]
        r = await C.run_guarded(self.ctx, lambda: hoshu.han_shinki(self.db, self.u["user_cd"], self.table, rid))
        if r:
            self.ctx.notify(f"新しい版（版{r['han']}・作成中）を作りました")
            self.ctx.log("hoshu-han", {"table": self.table, "id": r["id"], "han": r["han"]})
            await self.reload()
            await self.pick_row(r["id"])

    def han_shounin(self):
        rid = self.form["id"]

        async def run():
            async def on_err(ge):
                self.err = ge
                self.draw()

            r = await C.run_guarded(self.ctx, lambda: hoshu.han_shounin(self.db, self.u["user_cd"], self.table, rid),
                                    on_error=on_err)
            if r:
                kyuu = r.get("kyuuhan_shiji") or []   # 廃止した版の未完了の製造指示（旧版のまま作り切れる。DESIGN_NOTES 219）
                self.ctx.notify("承認しました" + (f"（前の版 {len(r['haishi'])} 件を廃止）" if r["haishi"] else "")
                                + (f"　旧版の未完了の製造指示 {len(kyuu)} 件" if kyuu else ""))
                self.ctx.log("hoshu-shounin", {"table": self.table, "id": rid})
                await self.reload()
                await self.pick_row(rid)

        C.confirm_dialog(self.ctx, "承認", "この版を承認します。同じ対象の承認済の版は廃止になります。", run, ok_text="承認する")

    async def eikyou(self):
        rid = self.form["id"]
        if self.table == "M_HINMOKU":
            r = await master.hinmoku_shiyou_kasho(self.db, rid)
            a = [f"{w['itm_cd']} 版{w['han']}　{w['koutei_group_mei']} {w['step_no']} {w['koutei_mei']}（{w['tounyuu_sanshutsu_kbn']}）"
                 for w in r["wariate"]]
            lots = r["lots"]
            title_a = "使っている製品BOP（品目割当）"
        else:
            r = await master.koutei_shiyou_kasho(self.db, rid)
            a = [f"{s['koutei_group_cd']} 版{s['han']}（{label('HAN_JOUTAI_KBN', s['joutai_kbn'])}） ステップ {s['step_no']}"
                 for s in r["steps"]] + [f"製品BOP {b['itm_cd']} {b['sub1'] or ''} 版{b['han']}（{label('HAN_JOUTAI_KBN', b['joutai_kbn'])}）"
                                         for b in r["bops"]]
            lots = r["lots"]
            title_a = "使っている工程グループ・製品BOP"
        body = ft.Column([C.txt(title_a, T.FS_SUB, color=T.SUB, bold=True)]
                         + [C.txt(x, T.FS_SUB) for x in a or ["なし"]]
                         + [C.txt(f"仕掛・在庫のロット {len(lots)} 件", T.FS_SUB, color=T.SUB, bold=True)]
                         + [C.txt(f"{x['genpinhyo_no']}　{C.fmt_qty(x.get('genzai_suuryou'))}　{x.get('kyoten_cd') or ''}", T.FS_SUB)
                            for x in lots[:30]], spacing=4, tight=True)
        self.ctx.log("hoshu-eikyou", {"table": self.table, "id": rid, "lots": len(lots)})
        C.info_dialog(self.ctx, "影響の確認（逆展開）", body, width=640)

    # ---- 取込・テンプレート ----
    async def template(self):
        name, data = await hoshu.template_csv(self.db, self.table)
        self.ctx.log("hoshu-template", {"table": self.table, "bytes": len(data)})
        if not self.browser:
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

    async def torikomi_bytes(self, name: str, data: bytes):
        res = await C.run_guarded(self.ctx, lambda: _read(name, data))
        if not res:
            return
        header, rows = res

        async def go():
            async def on_err(ge):
                self.err = ge
                self.draw()

            r = await C.run_guarded(self.ctx, lambda: hoshu.torikomi(self.db, self.u["user_cd"], self.table, header, rows),
                                    on_error=on_err)
            if r:
                self.err = None
                self.ctx.notify(f"取込みました（登録 {r['touroku']}、変更 {r['koushin']}）"
                                + (f"。無視した見出し：{'、'.join(r['mushi'])}" if r["mushi"] else ""))
                self.ctx.log("hoshu-torikomi", {"table": self.table, **{k: r[k] for k in ("touroku", "koushin")}})
                await self.reload()

        C.confirm_dialog(self.ctx, "一括取込", f"「{name}」の {len(rows)} 行を{self.meta['jp']}に取り込みます"
                         "（キーが同じ行は変更、無ければ登録）。", go, ok_text="取り込む")

    # ---- 絞り込み ----
    def choose_shibori(self):
        cols = [c for c in self.meta["columns"] if c["kind"] in ("ref", "code")]
        items = [{"value": c["col"], "label": c["jp"]} for c in cols]

        async def chosen_col(col):
            c = next(x for x in cols if x["col"] == col)
            if c["kind"] == "code":
                vals = [{"value": cd, "label": f"{cd}　{ja}"} for cd, ja in c["codes"]]
            else:
                vals = [{"value": r["value"], "label": r["label"]} for r in await hoshu.hoshu_sentakushi(self.db, c["ref_table"])]

            async def chosen_val(v):
                self.shibori = {col: v}
                self.shibori_label = {col: next((i["label"] for i in vals if i["value"] == v), str(v))}
                await self.reload()

            C.choice_dialog(self.ctx, c["jp"], vals, chosen_val, height=420)

        C.choice_dialog(self.ctx, "絞り込む項目", items, chosen_col)

    async def clear_shibori(self):
        self.shibori = {}
        await self.reload()

    # ---- 描画 ----
    def draw(self):
        if C.is_fiori():
            self.draw_fiori()
            try:
                self.root.update()
            except Exception:  # noqa: BLE001
                pass
            return
        self.root.content = ft.Container(ft.Row([self.left(), ft.Container(width=1, bgcolor=T.LINE),
                                                 ft.Container(self.center(), expand=True, padding=16),
                                                 ft.Container(width=1, bgcolor=T.LINE), self.right()],
                                                spacing=0, vertical_alignment=ft.CrossAxisAlignment.STRETCH),
                                         expand=True, bgcolor=T.SURFACE, border=T.border_all(), border_radius=T.RADIUS_CARD,
                                         shadow=T.SHADOW_CARD, clip_behavior=ft.ClipBehavior.HARD_EDGE)
        try:
            self.root.update()
        except Exception:  # noqa: BLE001
            pass

    def left(self) -> ft.Control:
        items: list[ft.Control] = []
        for g in self.groups:
            items.append(ft.Container(C.txt(g["group"], T.FS_SMALL, color=T.SUB, bold=True),
                                      padding=ft.Padding.only(left=12, top=12, bottom=4)))
            for t in g["tables"]:
                sel = t["table"] == self.table
                items.append(ft.Container(C.txt(t["jp"], T.FS_SUB, bold=sel, color=T.PRIMARY_DARK if sel else T.TEXT),
                                          padding=ft.Padding.symmetric(horizontal=14, vertical=9),
                                          bgcolor=T.SELECTED_BG if sel else None,
                                          on_click=lambda e, tt=t["table"]: C.spawn(self.set_table, tt), ink=True,
                                          key=f"tbl_{t['table']}"))
        return ft.Container(ft.Column(items, spacing=0, scroll=ft.ScrollMode.AUTO), width=LIST_W, bgcolor=T.PANEL_BG)

    def center(self) -> ft.Control:
        m = self.meta
        # 一覧の列：どの行にも値が無い列（使っていない補助コードなど）は出さず、先頭から5列。2行まで折り返して切れにくくする
        cols = [c for c in m["columns"] if c["kind"] != "ts"]
        used = [c for c in cols if any(_show(c, r) for r in self.res["rows"])] or cols
        cols = used[:5]
        t = C.SelTable([(c["jp"], _col_w(c)) for c in cols], self.pick_row, key="hr")
        t.set_rows([[C.txt(_show(c, r), T.FS_SUB, max_lines=2) for c in cols] for r in self.res["rows"]],
                   [r["id"] for r in self.res["rows"]], self.sel, empty_text="行がありません")
        search = C.text_input(self.kensaku, hint="検索（コード・名称など）", on_submit=self.on_search, expand=True,
                              key="hs_kensaku")
        chips: list[ft.Control] = []
        if self.shibori:
            col, v = next(iter(self.shibori.items()))
            jp = next(c["jp"] for c in m["columns"] if c["col"] == col)
            chips = [C.badge(f"{jp}：{getattr(self, 'shibori_label', {}).get(col, v)}", "primary"),
                     C.button("解除", self.clear_shibori, kind="text", width=80, height=40)]
        tools = ft.Column([
            ft.Row([search, C.outline_button("絞り込み", self.choose_shibori, width=120, key="btn_shibori")], spacing=8,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Row([C.outline_button("取込", None, width=110, icon=ft.Icons.UPLOAD_FILE, key="btn_torikomi",
                                     disabled=not self.browser,
                                     action=ft.PickFiles(self.picker, with_data=True, file_type=ft.FilePickerFileType.ANY)),
                    C.outline_button("テンプレート", self.template, width=160, icon=ft.Icons.DOWNLOAD, key="btn_template"),
                    ft.Container(expand=True),
                    C.primary_button("新規", self.new_row, width=120, height=T.BTN_H, icon=ft.Icons.ADD, key="btn_shinki")],
                   spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)], spacing=8)
        head = ft.Row([C.txt(m["jp"], T.FS_H2, bold=True), C.txt(f"{self.res['kensuu']} 件", T.FS_SUB, color=T.SUB)]
                      + chips, spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Column([head, tools] + self.kousei_annai() + [ft.Container(t.control, expand=True)], spacing=10, expand=True)

    def right(self) -> ft.Control:
        if not self.form:
            # 表の設計上の注記（meta['note']）は設計情報の表定義で見る。ここには出さない（設計者向けの文のため）
            body: list[ft.Control] = [C.next_step("直す行を選ぶか、「新規」を押してください")]
            return ft.Container(ft.Column(body, spacing=10), width=FORM_W, padding=16)
        f = self.form
        title = C.txt(("新規：" if f["id"] is None else "") + self.meta["jp"], T.FS_H2 - 2, bold=True)
        ctrls = self.form_ctrls()
        if self.err:   # 入力欄と同じスクロールの先頭に置く（下に置くと低い画面で入力欄が押し縮められて見えた）
            ctrls = [C.error_to_panel(self.err)] + ctrls
        btns: list[ft.Control] = [C.primary_button("保存", self.hozon, height=T.BTN_H, key="btn_hozon")]
        if f["id"] is not None:
            row2 = [C.outline_button("複製", self.fukusei, expand=1, key="btn_fukusei"),
                    C.button("削除", self.sakujo, kind="danger", expand=1, key="btn_sakujo")]
            btns.append(ft.Row(row2, spacing=8))
            if self.meta["han"]:
                hr = [C.outline_button("新しい版", self.han_shinki, expand=1, key="btn_han")]
                if self.table in hoshu.SHOUNIN_TABLES:
                    hr.append(C.outline_button("承認", self.han_shounin, expand=1, key="btn_shounin",
                                               disabled=f["vals"].get("joutai_kbn") != "DRAFT"))
                btns.append(ft.Row(hr, spacing=8))
            if self.meta["eikyou"]:
                btns.append(C.button("影響を確認（逆展開）", self.eikyou, kind="text", key="btn_eikyou",
                                     icon=ft.Icons.ACCOUNT_TREE_OUTLINED))
            if self.kousei_ok():
                btns.append(self.kousei_btn())
        return ft.Container(ft.Column([title, ft.Column(ctrls, spacing=10, scroll=ft.ScrollMode.AUTO, expand=True)]
                                      + btns, spacing=10),
                            width=FORM_W, padding=16)

    def form_ctrls(self) -> list[ft.Control]:
        """入力欄（ラベル＋欄）の並び。標準の右の区画と SAP Fiori風の Object page で共有する。"""
        f = self.form
        ctrls: list[ft.Control] = []
        first_text = True
        for c in self.meta["columns"]:
            lab = c["jp"] + ("＊" if c["required"] else "")
            if c["col"] == "joutai_kbn" and self.table in hoshu.SHOUNIN_TABLES:
                lab = c["jp"] + "（承認で変わる）"
                ctl = C.badge(f["labels"].get(c["col"]) or "作成中", "primary", size=T.FS_BODY)
            elif c["col"] == "kadou_joutai_kbn" and self.table == "M_SOUCHI" and f["id"] is not None:
                # 登録した装置の状態は設備の画面で変える（停止の理由・履歴を残す。DESIGN_NOTES 180）
                lab = c["jp"] + "（設備の画面で変える）"
                ctl = C.badge(f["labels"].get(c["col"]) or "", "warn" if f["vals"].get(c["col"]) == "STOP" else "neutral",
                              size=T.FS_BODY)
            elif c["kind"] in ("ref", "code"):
                shown = f["labels"].get(c["col"]) or "選ぶ"
                ctl = C.button(shown, (lambda cc=c: self.choose(cc)), selected=bool(f["vals"].get(c["col"])),
                               height=46, key=f"f_{c['col']}")
            else:
                ctl = C.text_input(f["vals"].get(c["col"], ""), hint={"date": "YYYY-MM-DD", "num": "数", "int": "整数"}.get(
                    c["kind"], c["jp"]), size=T.FS_BODY, key=f"f_{c['col']}",
                    autofocus=f["id"] is None and first_text and not f["vals"].get(c["col"]),
                    keyboard=ft.KeyboardType.NUMBER if c["kind"] in ("num", "int") else ft.KeyboardType.TEXT,
                    on_change=lambda v, cc=c["col"]: f["vals"].__setitem__(cc, v))
                if not f["vals"].get(c["col"]):
                    first_text = False
            ctrls.append(ft.Column([C.txt(lab, T.FS_SMALL, color=T.SUB), ctl], spacing=2, tight=True))
        return ctrls

    # ---- SAP Fiori風（T.LAYOUT == "fiori"）：Flexible Column Layout ----
    # begin＝表の一覧、mid＝行の一覧（List report）、end＝選んだ行の Object page（見出し・項目のセクション・フッター）。
    # 行を開いているとき、横が C.FCL_3COL_MIN_W 未満なら begin を畳んで mid と end の2列にする（end の「閉じる」で3列に戻る）。
    def draw_fiori(self):
        wide = C.fcl_wide(self.ctx, C.FCL_3COL_MIN_W)
        if self.form is None:
            cols = C.fcl(self.f_begin(), self.f_mid(), ratio=(2, 5))
        elif wide:
            cols = C.fcl(self.f_begin(), self.f_mid(), end=self.f_end(), ratio=(2, 5, 4))
        else:
            cols = C.fcl(self.f_mid(), self.f_end(), ratio=(5, 4))
        self.root.content = cols

    def f_begin(self) -> ft.Control:
        items: list[ft.Control] = [C.list_toolbar("表")]
        for g in self.groups:
            items.append(ft.Container(C.txt(g["group"], T.FS_SMALL, color=T.SUB, bold=True),
                                      padding=ft.Padding.only(left=4, top=10, bottom=2)))
            for t in g["tables"]:
                sel = t["table"] == self.table
                items.append(ft.Container(C.txt(t["jp"], T.FS_SUB, bold=sel, color=T.PRIMARY_DARK if sel else T.TEXT),
                                          padding=ft.Padding.symmetric(horizontal=10, vertical=9),
                                          bgcolor=T.SELECTED_BG if sel else None, border_radius=T.RADIUS,
                                          on_click=lambda e, tt=t["table"]: C.spawn(self.set_table, tt), ink=True,
                                          key=f"tbl_{t['table']}"))
        return ft.Container(ft.Column(items, spacing=0, scroll=ft.ScrollMode.AUTO, expand=True), padding=12)

    def f_mid(self) -> ft.Control:
        m = self.meta
        cols = [c for c in m["columns"] if c["kind"] != "ts"]
        used = [c for c in cols if any(_show(c, r) for r in self.res["rows"])] or cols
        cols = used[:5]
        t = C.SelTable([(c["jp"], _col_w(c)) for c in cols], self.pick_row, key="hr")
        t.set_rows([[C.txt(_show(c, r), T.FS_SUB, max_lines=2) for c in cols] for r in self.res["rows"]],
                   [r["id"] for r in self.res["rows"]], self.sel, empty_text="行がありません")
        search = C.text_input(self.kensaku, hint="検索（コード・名称など）", on_submit=self.on_search, expand=True,
                              key="hs_kensaku")
        chips: list[ft.Control] = []
        if self.shibori:
            col, v = next(iter(self.shibori.items()))
            jp = next(c["jp"] for c in m["columns"] if c["col"] == col)
            chips = [C.badge(f"{jp}：{getattr(self, 'shibori_label', {}).get(col, v)}", "primary"),
                     C.button("解除", self.clear_shibori, kind="text", width=80, height=40)]
        bar = C.list_toolbar(m["jp"], self.res["kensuu"], actions=[
            C.button("取込", None, kind="text", icon=ft.Icons.UPLOAD_FILE, key="btn_torikomi", height=T.BTN_H,
                     disabled=not self.browser,
                     action=ft.PickFiles(self.picker, with_data=True, file_type=ft.FilePickerFileType.ANY)),
            C.button("テンプレート", self.template, kind="text", icon=ft.Icons.DOWNLOAD, key="btn_template",
                     height=T.BTN_H),
            C.primary_button("新規", self.new_row, width=120, height=T.BTN_H, icon=ft.Icons.ADD, key="btn_shinki")])
        tools = ft.Row([search, C.outline_button("絞り込み", self.choose_shibori, width=120, key="btn_shibori")], spacing=8,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER)
        body = [bar, tools] + ([ft.Row(chips, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)] if chips else [])
        body += self.kousei_annai()
        return ft.Container(ft.Column(body + [ft.Container(t.control, expand=True)], spacing=10, expand=True), padding=16)

    def f_end(self) -> ft.Control:
        f = self.form
        m = self.meta
        key_cols = (m["uniques"][0] if m["uniques"] else [])
        cmap = {c["col"]: c for c in m["columns"]}
        parts = [f["labels"].get(k) or f["vals"].get(k) or "" for k in key_cols if k in cmap
                 and cmap[k]["kind"] not in ("ref",)]
        mei = next((f["vals"].get(c["col"]) for c in m["columns"] if c["col"].endswith("_mei") and f["vals"].get(c["col"])),
                   "")
        title = " ".join(p for p in parts if p) or ("新規" if f["id"] is None else str(f["id"]))
        tags: list[ft.Control] = []
        if f["id"] is None:
            tags.append(C.badge("新規", "primary"))
        if "joutai_kbn" in cmap and f["labels"].get("joutai_kbn"):
            tags.append(C.badge(f["labels"]["joutai_kbn"], "ok" if f["vals"].get("joutai_kbn") == "APPROVED" else "primary"))
        close = C.icon_button(ft.Icons.CLOSE, self.close_form, tooltip="閉じる", key="btn_close_form")
        # 製品構成で開く（画面の移動）は見出しの右。フッターは終える操作
        lead = [self.kousei_btn(height=T.BTN_H - 8, size=T.FS_SUB)] if f["id"] is not None and self.kousei_ok() else []
        header = C.object_header(title, sub=" ".join(x for x in (m["jp"], mei) if x), tags=tags, actions=lead + [close])
        body: list[ft.Control] = []
        if self.err:
            body.append(C.error_to_panel(self.err))
        body.append(C.obj_section("項目", ft.Column(self.form_ctrls(), spacing=10, tight=True)))
        acts: list[ft.Control] = []
        if f["id"] is not None:
            acts.append(C.button("削除", self.sakujo, kind="danger", key="btn_sakujo"))
            if m["eikyou"]:
                acts.append(C.button("影響を確認（逆展開）", self.eikyou, kind="text", key="btn_eikyou",
                                     icon=ft.Icons.ACCOUNT_TREE_OUTLINED))
            acts.append(C.outline_button("複製", self.fukusei, key="btn_fukusei"))
            if m["han"]:
                acts.append(C.outline_button("新しい版", self.han_shinki, key="btn_han"))
                if self.table in hoshu.SHOUNIN_TABLES:
                    acts.append(C.outline_button("承認", self.han_shounin, key="btn_shounin",
                                                 disabled=f["vals"].get("joutai_kbn") != "DRAFT"))
        acts.append(C.primary_button("保存", self.hozon, height=T.BTN_H, width=120, key="btn_hozon"))
        footer = C.footer_bar(acts, layout="wrap")   # 狭い列でボタンが多いので右寄せのまま折り返す
        return C.column_page(ft.Column(body, spacing=16, tight=True), header=header, footer=footer)

    def kousei_ok(self) -> bool:
        """選んだ行から製品構成（/kousei）を開けるか（製品BOP・工程グループの表で、製品構成を開ける利用者）。"""
        m = next((x for x in getattr(self.ctx, "screens", None) or [] if getattr(x, "ROUTE", None) == "/kousei"), None)
        return kousei.hiraku_taishou(self.table) and m is not None and self.ctx.can_open(m)

    def kousei_btn(self, **kw) -> ft.Control:
        return C.button("製品構成で開く", self.kousei_hiraku, kind="text", icon=ft.Icons.ACCOUNT_TREE_OUTLINED,
                        key="btn_kousei", **kw)

    def kousei_annai(self) -> list[ft.Control]:
        """製品BOP・工程グループの表の上の案内（案内が入のときだけ）：役割の書き分け。"""
        if not kousei.hiraku_taishou(self.table):
            return []
        return [C.next_step("1件ずつ直すときは行を選んで「製品構成で開く」、まとめて入れるときは「取込」")]

    async def kousei_hiraku(self):
        rid = self.form["id"] if self.form else None
        if rid is None:
            return
        r = await C.run_guarded(self.ctx, lambda: kousei.hiraku_saki(self.db, self.table, rid))
        if not r:
            return
        self.ctx.log("hoshu-kousei", {"table": self.table, "id": rid, **r})
        if r["bop"]:      # sel：その行（品目の割当・工程など）を木で選んで開く
            self.ctx.navigate("/kousei", bop=r["bop"], sel=r.get("sel"))
        elif r["group"]:
            self.ctx.navigate("/kousei", group=r["group"], sel=r.get("sel"))

    def close_form(self):
        self.form, self.sel, self.err = None, None, None
        self.draw()


async def _read(name: str, data: bytes):
    return torikomi.read_table(name, data)


async def build(ctx, params: dict) -> ft.Control:
    h = Hoshu(ctx, params)
    # ほかの画面（製品構成など）から開いたとき：参照の列での絞り込み（?<列>=ID）と、選んでおく行（?row=ID）
    for c in h.meta["columns"]:
        if c["kind"] == "ref" and c["col"] in params and str(params[c["col"]]).isdigit():
            v = int(params[c["col"]])
            vals = await C.run_guarded(ctx, lambda t=c["ref_table"]: hoshu.hoshu_sentakushi(ctx.db, t)) or []
            h.shibori = {c["col"]: v}
            h.shibori_label = {c["col"]: next((i["label"] for i in vals if i["value"] == v), str(v))}
            break
    await C.run_guarded(ctx, h.load)
    if str(params.get("row", "")).isdigit() and any(r["id"] == int(params["row"]) for r in h.res["rows"]):
        await h.pick_row(int(params["row"]))
    else:
        h.draw()
    return h.root
