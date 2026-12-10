"""マスタ参照（Web 画面。編集なし）。画面設計 06章 画面1（製品BOPエディタ）の見え方を参照用にしたもの。

タブ
- 品目：法人・区分で絞り込み、品目（区分・単位・ロット管理・グループ共通品目との対応）。行を選ぶと使用箇所と仕掛・在庫のロット
- 工程：工程グループ（版・状態）を選ぶと工程（ステップ。種別・支給形態）・工程の間の進み方・使う製品BOP。「工程の一覧」で工程と装置型式
- 製品BOP：版を選ぶ → 工程グループの並び（作る順。上が最初）→ 選んだ工程グループの工程 → 選んだ工程の投入・産出の品目、
  下に工程グループの間の進み方
用語は製品構成（/kousei）にそろえる（使用箇所＝製品の中の工程グループ、ステップ＝工程、遷移ルール＝進み方、品目割当＝投入・産出の品目）。
製品BOP・工程グループ・品目の使用箇所から「製品構成で開く」で、製品構成の該当の製品・工程グループを開く（見て直すのは製品構成）。
- グループ共通品目：共通品目ごとに各法人の対応品目と換算係数
- 検査規格：規格（品目・工程・版・抜取方式）を選ぶと検査項目（下限・上限・判定方式）
- 作業標準：作業標準（品目・工程・版）を選ぶと標準作業時間・注意事項・作業標準書と手順（内容・管理のポイント）
- 組織：法人・拠点・作業区・装置
- コード：コード種別（M_CODE）を選ぶと区分値の一覧
"""
from __future__ import annotations

from typing import Any

import flet as ft

from genpin.schema import codes
from genpin.schema.codes import label
from genpin.services import master

from .. import components as C
from .. import theme as T

ROUTE = "/master"
TITLE = "マスタ参照"
GROUP = "マスタ"
ORDER = 10
ICON = ft.Icons.LIBRARY_BOOKS_OUTLINED
FIORI_SURFACE = True   # SAP Fiori風では自分で面を持つ（C.fiori_page。一覧と詳細は Flexible Column Layout）

TABS = [("hinmoku", "品目"), ("kyoutsuu", "グループ共通品目"), ("koutei", "工程と工程グループ"), ("bop", "製品BOP"),
        ("kensa", "検査規格"), ("hyoujun", "作業標準"), ("soshiki", "組織"), ("code", "コード")]


def _hin(row: dict) -> str:
    return f"{row.get('itm_cd') or ''} {row.get('sub1') or ''}".strip()


def _han_badge(joutai: str) -> ft.Control:
    """版の状態（作成中・承認済・廃止）のバッジ。4つの版の表で同じ（DESIGN_NOTES 220）。"""
    return C.badge(label("HAN_JOUTAI_KBN", joutai), "ok" if joutai == "APPROVED" else "neutral")


def _kigen_kensa(row: dict) -> str:
    """有効日数・出荷前検査の要約（どちらも無ければ空。DESIGN_NOTES 169・175）。"""
    return "・".join(x for x in (f"期限 {row['yuukou_nissuu']}日" if row.get("yuukou_nissuu") is not None else "",
                                 "出荷前検査" if row.get("shukka_kensa_flg") else "") if x)


def _lot_kanri_cell(row: dict) -> ft.Control:
    """ロット管理の列（下に有効日数・出荷前検査）。"""
    s = _kigen_kensa(row)
    lk = C.txt(label("LOT_KANRI_KBN", row["lot_kanri_kbn"]), T.FS_BODY)
    return ft.Column([lk, C.txt(s, T.FS_SMALL, color=T.SUB, max_lines=2)], spacing=0, tight=True) if s else lk



SelTable = C.SelTable   # 共通部品（components.SelTable）に移した



def sub_title(text: str, trailing: str | None = None) -> ft.Control:
    row = [C.txt(text, T.FS_BODY + 1, bold=True)]
    if trailing:
        row.append(C.txt(trailing, T.FS_SUB, color=T.SUB))
    return ft.Container(ft.Row(row, spacing=12, vertical_alignment=ft.CrossAxisAlignment.END),
                        padding=ft.Padding.only(top=14, bottom=4))


def side_list(items: list[dict], selected, on_select, *, width: float = 280, key: str = "s") -> ft.Control:
    """左の選択リスト。items=[{'value','label','sub'}]。"""
    rows = [C.list_row(C.txt(it["label"], T.FS_BODY, bold=it["value"] == selected, color=it.get("color", T.TEXT)),
                       subtitle=it.get("sub"), selected=it["value"] == selected,
                       on_click=lambda v=it["value"]: on_select(v), key=f"{key}_{i}")
            for i, it in enumerate(items)]
    return ft.Container(ft.Column(rows or [C.empty_state("ありません")], spacing=0, scroll=ft.ScrollMode.AUTO),
                        width=width, border=T.border_right(), padding=ft.Padding.only(right=8))


class Master:
    def kousei_btn(self, key: str, **params) -> list[ft.Control]:
        """製品構成（/kousei）で該当の製品BOP・工程グループを開くボタン（開けない利用者には出さない）。"""
        m = next((x for x in getattr(self.ctx, "screens", None) or [] if getattr(x, "ROUTE", None) == "/kousei"), None)
        if m is None or not self.ctx.can_open(m):
            return []
        return [C.button("製品構成で開く", lambda: self.ctx.navigate("/kousei", **params), kind="outline",
                         icon=ft.Icons.OPEN_IN_NEW, height=T.BTN_H - 8, size=T.FS_SUB, key=key)]

    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.root = ft.Container(expand=True)
        keys = [k for k, _ in TABS]
        self.tab = keys.index(params["tab"]) if params.get("tab") in keys else 0
        self.cache: dict[str, Any] = {}
        # 品目
        self.h_houjin = None
        self.h_kbn = None
        self.h_sel = None
        self.h_usage = None
        # 工程
        self.g_sel = None
        # BOP
        self.bop_id = int(params["bop"]) if str(params.get("bop", "")).isdigit() else None
        self.bop = None
        self.usage_id = None
        self.step_id = None
        # コード
        self.code_sel = None
        # 検査規格
        self.k_sel = None
        # 作業標準
        self.w_sel = None

    async def get(self, name: str, fn):
        if name not in self.cache:
            self.cache[name] = await fn()
        return self.cache[name]

    def draw(self):
        tabs = C.tabs([(n, None) for _, n in TABS], self.tab, self.set_tab)
        if C.is_fiori():   # タブは白い帯、中身は一覧と詳細の列（C.fcl）か白い面（fiori_page が見分ける）
            self.root.content = C.fiori_page(self.body, tabs=tabs)
            try:
                self.root.update()
            except Exception:  # noqa: BLE001
                pass
            return
        self.root.content = ft.Column([tabs, ft.Container(self.body, expand=True, padding=ft.Padding.only(top=12))],
                                      spacing=0, expand=True)
        try:
            self.root.update()
        except Exception:  # noqa: BLE001
            pass

    async def set_tab(self, i: int):
        self.tab = i
        await self.render()

    async def render(self):
        name = TABS[self.tab][0]
        fn = self.renderers()[name]
        body = await C.run_guarded(self.ctx, fn)
        self.body = body if body is not None else C.empty_state("表示できません")
        self.draw()
        self.ctx.log("r2a-master", name)

    def renderers(self) -> dict:
        return {"hinmoku": self.r_hinmoku, "kyoutsuu": self.r_kyoutsuu, "koutei": self.r_koutei, "bop": self.r_bop,
                "kensa": self.r_kensa, "hyoujun": self.r_hyoujun, "soshiki": self.r_soshiki, "code": self.r_code}

    # ------------------------------------------------------------------ 品目
    async def r_hinmoku(self) -> ft.Control:
        db = self.db
        houjins = await self.get("houjin", lambda: master.houjin_list(db))
        rows = await self.get("hinmoku", lambda: master.hinmoku_list(db))
        rows = [r for r in rows if (not self.h_houjin or r["houjin_cd"] == self.h_houjin)
                and (not self.h_kbn or r["hinmoku_kbn"] == self.h_kbn)]
        if C.is_fiori():
            return self.f_hinmoku(houjins, rows)

        def fbtn(text, on, sel, key):
            return C.button(text, on, selected=sel, height=T.BTN_H, key=key)

        # 折り返しの Row（Wrap）だと中央寄せのボタンが幅いっぱいに伸びるので、法人と区分を2行の普通の Row にする
        bar = ft.Column([
            ft.Row([fbtn("すべての法人", lambda: self.set_h("h_houjin", None), self.h_houjin is None, "hf_all")]
                   + [fbtn(f"法人{h['houjin_cd']} {h['houjin_mei']}", lambda c=h["houjin_cd"]: self.set_h("h_houjin", c),
                           self.h_houjin == h["houjin_cd"], f"hf_{h['houjin_cd']}") for h in houjins], spacing=T.GAP),
            ft.Row([fbtn("すべての区分", lambda: self.set_h("h_kbn", None), self.h_kbn is None, "hk_all")]
                   + [fbtn(n, lambda c=c: self.set_h("h_kbn", c), self.h_kbn == c, f"hk_{c}")
                      for c, n, _ in codes.CODES["HINMOKU_KBN"]], spacing=T.GAP)], spacing=T.GAP)
        t = SelTable([("法人", 60), ("品目コード", 3), ("品目名", 4), ("区分", 90), ("単位", 70), ("ロット管理", 120),
                      ("グループ共通品目", 4), ("換算係数", 100, "right")], self.pick_hinmoku, key="h")
        t.set_rows([[r["houjin_cd"], C.txt(_hin(r), T.FS_BODY, bold=True), r["hinmoku_mei"],
                     label("HINMOKU_KBN", r["hinmoku_kbn"]), r["kijun_tani"], _lot_kanri_cell(r),
                     C.txt(f"{r['kyoutsuu_hinmoku_cd']}　{r['kyoutsuu_hinmoku_mei'] or ''}" if r["kyoutsuu_hinmoku_cd"]
                           else "—", T.FS_SUB, color=T.TEXT if r["kyoutsuu_hinmoku_cd"] else T.FAINT),
                     C.fmt_qty(r["kansan_keisuu"])]
                    for r in rows], [r["hinmoku_id"] for r in rows], self.h_sel)
        parts: list[ft.Control] = [bar, ft.Container(t.control, expand=3, padding=ft.Padding.only(top=8))]
        if self.h_sel and self.h_usage is not None:
            h = next((r for r in rows if r["hinmoku_id"] == self.h_sel), None)
            u = self.h_usage
            w, l = self.usage_tables(u, scroll=True, hiraku=self.kousei_btn)
            parts.append(ft.Container(ft.Column([
                sub_title(f"{_hin(h) if h else ''}　{h['hinmoku_mei'] if h else ''}"),
                ft.Row([ft.Column([C.txt("使用箇所", T.FS_SUB, color=T.SUB, bold=True), w.control], expand=3, spacing=4),
                        ft.Column([C.txt(f"仕掛・在庫のロット {len(u['lots'])}", T.FS_SUB, color=T.SUB, bold=True),
                                   l.control], expand=2, spacing=4)], spacing=24, expand=True,
                       vertical_alignment=ft.CrossAxisAlignment.STRETCH)], spacing=4, expand=True),
                expand=2, border=T.border_top()))
        return ft.Column(parts, spacing=4, expand=True)

    @staticmethod
    def usage_tables(u: dict, *, scroll: bool, hiraku=None):
        """品目の使用箇所の表とロットの表（標準と SAP Fiori風で共用）。hiraku(key, bop=ID) は行の「製品構成で開く」。"""
        cols = [("製品BOP", 3), ("版", 60), ("工程グループ", 3), ("工程", 3), ("区分", 80)]
        btn = (lambda i, r: (hiraku(f"hw_kousei_{i}", bop=r["seihin_bop_id"]) or [""])[0]) if hiraku else None
        w = SelTable(cols + ([("", 170)] if btn else []), scroll=scroll, key="hw")
        w.set_rows([[r["itm_cd"], str(r["han"]), f"{r['shiyou_jun']} {r['koutei_group_mei']}",
                     f"{r['step_no']} {r['koutei_mei']}", "投入" if r["tounyuu_sanshutsu_kbn"] == "IN" else "産出"]
                    + ([btn(i, r)] if btn else [])
                    for i, r in enumerate(u["wariate"])], empty_text="製品BOPで使われていません")
        l = SelTable([("現品票番号", 3), ("状態", 2), ("数量", 2, "right"), ("所在", 2)], scroll=scroll, key="hl")
        l.set_rows([[r["genpinhyo_no"], label("BUTSURI_JOUTAI_KBN", r["butsuri_joutai_kbn"]),
                     C.fmt_qty(r["genzai_suuryou"]), r["kyoten_cd"]] for r in u["lots"]],
                   empty_text="仕掛・在庫のロットはありません")
        return w, l

    def f_hinmoku(self, houjins: list[dict], rows: list[dict]) -> ft.Control:
        """SAP Fiori風の品目：List report（フィルターバー＋表）→ 行を選ぶと右の列に品目の Object page。
        詳細を開いているあいだ、左の表は要点の列だけにする（Flexible Column Layout で列が狭くなるため）。"""
        hm = {h["houjin_cd"]: h["houjin_mei"] for h in houjins}
        kbn = {c: n for c, n, _ in codes.CODES["HINMOKU_KBN"]}

        def pick(attr, title, items):
            async def chosen(v):
                await self.set_h(attr, v or None)

            C.choice_dialog(self.ctx, title, [{"value": "", "label": "すべて"}] + items, chosen)

        filt = C.filter_bar([
            {"key": "houjin", "label": "法人", "value": f"法人{self.h_houjin} {hm.get(self.h_houjin, '')}" if self.h_houjin
             else None, "active": bool(self.h_houjin),
             "on_click": lambda: pick("h_houjin", "法人", [{"value": c, "label": f"法人{c} {n}"} for c, n in hm.items()])},
            {"key": "kbn", "label": "区分", "value": kbn.get(self.h_kbn) if self.h_kbn else None, "active": bool(self.h_kbn),
             "on_click": lambda: pick("h_kbn", "区分", [{"value": c, "label": n} for c, n in kbn.items()])},
        ], on_clear=self.f_clear_h,clear_disabled=not (self.h_houjin or self.h_kbn))
        h = next((r for r in rows if r["hinmoku_id"] == self.h_sel), None) if self.h_sel else None
        u = self.h_usage
        open_mid = h is not None and u is not None
        if open_mid:
            t = SelTable([("品目コード", 3), ("品目名", 4), ("区分", 90)], self.pick_hinmoku, key="h")
            t.set_rows([[C.txt(_hin(r), T.FS_BODY, bold=True), r["hinmoku_mei"], label("HINMOKU_KBN", r["hinmoku_kbn"])]
                        for r in rows], [r["hinmoku_id"] for r in rows], self.h_sel)
        else:
            t = SelTable([("法人", 60), ("品目コード", 3), ("品目名", 4), ("区分", 90), ("単位", 70), ("ロット管理", 120),
                          ("グループ共通品目", 4), ("換算係数", 100, "right")], self.pick_hinmoku, key="h")
            t.set_rows([[r["houjin_cd"], C.txt(_hin(r), T.FS_BODY, bold=True), r["hinmoku_mei"],
                         label("HINMOKU_KBN", r["hinmoku_kbn"]), r["kijun_tani"], _lot_kanri_cell(r),
                         C.txt(f"{r['kyoutsuu_hinmoku_cd']}　{r['kyoutsuu_hinmoku_mei'] or ''}" if r["kyoutsuu_hinmoku_cd"]
                               else "—", T.FS_SUB, color=T.TEXT if r["kyoutsuu_hinmoku_cd"] else T.FAINT),
                         C.fmt_qty(r["kansan_keisuu"])]
                        for r in rows], [r["hinmoku_id"] for r in rows], self.h_sel)
        begin = C.list_column("品目", len(rows), t.control, filt=filt)
        if not open_mid:
            return C.fcl(begin)
        w, l = self.usage_tables(u, scroll=False, hiraku=self.kousei_btn)
        header = C.object_header(
            _hin(h), sub=h["hinmoku_mei"],
            tags=[C.badge(label("HINMOKU_KBN", h["hinmoku_kbn"]), "primary"),
                  C.badge(label("LOT_KANRI_KBN", h["lot_kanri_kbn"]), "neutral")],
            attrs=[("法人", f"法人{h['houjin_cd']} {hm.get(h['houjin_cd'], '')}"), ("単位", h["kijun_tani"]),
                   ("グループ共通品目", f"{h['kyoutsuu_hinmoku_cd']}　{h['kyoutsuu_hinmoku_mei'] or ''}"
                    if h["kyoutsuu_hinmoku_cd"] else None),
                   ("換算係数", C.fmt_qty(h["kansan_keisuu"])),
                   ("有効日数", f"{h['yuukou_nissuu']}日" if h.get("yuukou_nissuu") is not None else "—"),
                   ("出荷前検査", "要" if h.get("shukka_kensa_flg") else "—")])
        mid = C.object_page(header, [C.obj_section("使用箇所", w.control, count=len(u["wariate"])),
                               C.obj_section("仕掛・在庫のロット", l.control, count=len(u["lots"]))])
        return C.fcl(begin, mid, ratio=(5, 5))

    async def f_clear_h(self):
        self.h_houjin = None
        await self.set_h("h_kbn", None)

    async def set_h(self, attr, v):
        setattr(self, attr, v)
        self.h_sel = None
        self.h_usage = None
        await self.render()

    async def pick_hinmoku(self, hid):
        self.h_sel = hid
        self.h_usage = await master.hinmoku_shiyou_kasho(self.db, hid)
        await self.render()

    # ------------------------------------------------------------------ 工程
    async def r_koutei(self) -> ft.Control:
        db = self.db
        groups = await self.get("groups", lambda: master.koutei_group_list(db))
        items = [{"value": g["koutei_group_id"], "label": g["koutei_group_mei"],
                  "sub": f"法人{g['houjin_cd']}　{g['koutei_group_cd']}　版{g['han']}　"
                         f"{label('HAN_JOUTAI_KBN', g['joutai_kbn'])}"} for g in groups]
        items.append({"value": "KOUTEI", "label": "工程の一覧", "sub": "工程と使える装置型式"})
        if self.g_sel is None and groups:
            self.g_sel = groups[0]["koutei_group_id"]
        left = side_list(items, self.g_sel, self.pick_group, width=240, key="g")
        fiori = C.is_fiori()
        mid = None
        if self.g_sel == "KOUTEI":
            ks = await self.get("koutei", lambda: master.koutei_list(db))
            t = SelTable([("法人", 60), ("工程コード", 3), ("工程名", 3), ("区分", 90), ("装置型式", 4)], key="k")
            t.set_rows([[k["houjin_cd"], k["koutei_cd"], C.txt(k["koutei_mei"], T.FS_BODY, bold=True),
                         label("KOUTEI_KBN", k["koutei_kbn"]), "、".join(k["souchi_katashiki"]) or "—"] for k in ks])
            right = ft.Column([sub_title("工程", f"{len(ks)}件"), t.control], spacing=0, expand=True)
            if fiori:
                mid = C.column_page(t.control, header=C.object_header("工程の一覧", sub=f"{len(ks)}件"), scroll=False)
        else:
            g = next((x for x in groups if x["koutei_group_id"] == self.g_sel), None)
            if not g:
                right = C.empty_state("工程グループを選んでください")
                mid = C.column_page(right)
            else:
                st = SelTable([("順", 60), ("工程コード", 2), ("工程", 3), ("種別", 2), ("支給形態", 2)], scroll=False, key="gs")
                st.set_rows([[str(s["step_no"]), s["koutei_cd"], C.txt(s["koutei_mei"], T.FS_BODY, bold=True),
                              label("STEP_SHUBETSU_KBN", s["step_shubetsu_kbn"]),
                              label("SHIKYUU_KEITAI_KBN", s["shikyuu_keitai_kbn"]) or "—"] for s in g["steps"]])
                se = SelTable([("元", 2), ("先", 2), ("種別", 3)], scroll=False, key="ge")
                se.set_rows([[str(x["moto_step_no"]), str(x["saki_step_no"]),
                              label("M_KOUTEI_GROUP_SENI.SENI_SHUBETSU_KBN", x["seni_shubetsu_kbn"])] for x in g["seni"]],
                            empty_text="進み方はありません")
                kbtn = self.kousei_btn("btn_kousei_group", group=g["koutei_group_id"])
                right = ft.Column([
                    ft.Row([C.txt(g["koutei_group_mei"], T.FS_H2, bold=True),
                            C.txt(f"{g['koutei_group_cd']}　版{g['han']}　{label('HAN_JOUTAI_KBN', g['joutai_kbn'])}"
                                  f"　適用開始 {g['tekiyou_kaishi_bi'] or '—'}　法人{g['houjin_cd']}", T.FS_SUB, color=T.SUB,
                                  expand=True)] + kbtn,
                           spacing=14, vertical_alignment=ft.CrossAxisAlignment.END),
                    sub_title("工程（作る順。上が最初）", f"{len(g['steps'])}"), st.control,
                    sub_title("工程の間の進み方"), se.control,
                    sub_title("この工程グループを使う製品BOP"),
                    C.txt("、".join(f"{x['itm_cd']} 版{x['han']}" for x in g["shiyou_seihin"]) or "—", T.FS_BODY),
                ], spacing=2, scroll=ft.ScrollMode.AUTO, expand=True)
                if fiori:   # 工程グループの Object page
                    header = C.object_header(
                        g["koutei_group_mei"], sub=g["koutei_group_cd"],
                        tags=[C.badge(label("HAN_JOUTAI_KBN", g["joutai_kbn"]),
                                      "ok" if g["joutai_kbn"] == "APPROVED" else "neutral")],
                        attrs=[("版", str(g["han"])), ("適用開始", g["tekiyou_kaishi_bi"]), ("法人", f"法人{g['houjin_cd']}")],
                        actions=kbtn or None)
                    mid = C.object_page(header, [
                        C.obj_section("工程（作る順。上が最初）", st.control, count=len(g["steps"])),
                        C.obj_section("工程の間の進み方", se.control),
                        C.obj_section("この工程グループを使う製品BOP", C.txt(
                            "、".join(f"{x['itm_cd']} 版{x['han']}" for x in g["shiyou_seihin"]) or "—", T.FS_BODY))])
        if fiori:
            return C.fcl(C.list_column("工程グループ", len(groups), C.select_list(items, self.g_sel, self.pick_group, key="g")), mid,
                          ratio=(4, 6))
        return ft.Row([left, ft.Container(right, expand=True, padding=ft.Padding.only(left=16))], spacing=0, expand=True,
                      vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    async def pick_group(self, v):
        self.g_sel = v
        await self.render()

    # ------------------------------------------------------------------ 製品BOP
    async def r_bop(self) -> ft.Control:
        db = self.db
        bops = await self.get("bops", lambda: master.seihin_bop_list(db))
        if self.bop_id is None and bops:
            ok = [b for b in bops if b["joutai_kbn"] == "APPROVED"]
            self.bop_id = (ok or bops)[0]["seihin_bop_id"]
        if self.bop_id is not None and (self.bop is None or self.bop["seihin_bop_id"] != self.bop_id):
            self.bop = await master.seihin_bop_shousai(db, self.bop_id)
            us = sorted(self.bop["shiyou_kasho"], key=lambda u: u["shiyou_jun"])
            self.usage_id = us[0]["bop_shiyou_kasho_id"] if us else None
            self.step_id = None
        items = [{"value": b["seihin_bop_id"], "label": f"{_hin(b)}　版{b['han']}",
                  "sub": f"法人{b['houjin_cd']}　{label('HAN_JOUTAI_KBN', b['joutai_kbn'])}　{b['hinmoku_mei']}",
                  "color": T.TEXT if b["joutai_kbn"] == "APPROVED" else T.SUB} for b in bops]
        left = side_list(items, self.bop_id, self.pick_bop, width=230, key="b")
        fiori = C.is_fiori()
        b = self.bop
        if not b:
            if fiori:
                return C.fcl(C.list_column("製品BOP", len(bops), C.select_list(items, self.bop_id, self.pick_bop, key="b")),
                              C.empty_page("製品BOPを選んでください"), ratio=(3, 7))
            return ft.Row([left, C.empty_state("製品BOPを選んでください")], expand=True)
        us = sorted(b["shiyou_kasho"], key=lambda u: u["shiyou_jun"])
        usage = next((u for u in us if u["bop_shiyou_kasho_id"] == self.usage_id), None)
        ut = SelTable([("順", 50), ("工程グループ", 4), ("実施拠点", 2), ("標準LT", 80, "right"), ("工程数", 90, "right")],
                      self.pick_usage, scroll=False, key="u")
        ut.set_rows([[str(u["shiyou_jun"]), C.txt(u["koutei_group_mei"], T.FS_BODY, bold=True),
                      u["kitei_jisshi_kyoten_cd"] or "—", f"{C.fmt_qty(u['hyoujun_lt'])}日" if u["hyoujun_lt"] is not None else "—",
                      str(len(u["steps"]))] for u in us], [u["bop_shiyou_kasho_id"] for u in us], self.usage_id)
        kbtn = self.kousei_btn("btn_kousei_bop", bop=b["seihin_bop_id"])
        parts: list[ft.Control] = [
            ft.Row([C.txt(f"{_hin(b)}　版{b['han']}", T.FS_H2, bold=True),
                    C.txt(f"{b['hinmoku_mei']}　{label('HAN_JOUTAI_KBN', b['joutai_kbn'])}　法人{b['houjin_cd']}",
                          T.FS_SUB, color=T.SUB, expand=True)] + kbtn, spacing=14,
                   vertical_alignment=ft.CrossAxisAlignment.END),
            sub_title("工程グループの順（作る順。上が最初）", f"{len(us)}"), ut.control]
        # SAP Fiori風のセクション（題, 中身, 件数）。並びは作る順（製品構成の「作る順」と同じ向き）
        secs: list[tuple] = [("工程グループの順（作る順。上が最初）", ut.control, len(us))]
        if usage:
            steps = sorted(usage["steps"], key=lambda s: s["step_no"])
            if self.step_id is None and steps:
                self.step_id = steps[0]["koutei_group_step_id"]
            stt = SelTable([("順", 50), ("工程", 3), ("種別", 2), ("実施拠点", 3), ("支給形態", 2), ("投入・産出", 130)],
                           self.pick_step, scroll=False, key="st")
            stt.set_rows([[str(s["step_no"]), C.txt(s["koutei_mei"], T.FS_BODY, bold=True),
                           label("STEP_SHUBETSU_KBN", s["step_shubetsu_kbn"]),
                           C.txt(f"{s['jisshi_kyoten_cd']} {s['jisshi_kyoten_mei']}{'　上書き' if s['uwagaki'] else ''}",
                                 T.FS_SUB),
                           label("SHIKYUU_KEITAI_KBN", s["shikyuu_keitai_kbn"]) or "—",
                           f"投入{len(s['tounyuu'])}・産出{len(s['sanshutsu'])}"] for s in steps],
                          [s["koutei_group_step_id"] for s in steps], self.step_id)
            parts += [sub_title(f"工程（{usage['shiyou_jun']} {usage['koutei_group_mei']}）"), stt.control]
            secs.append((f"工程（{usage['shiyou_jun']} {usage['koutei_group_mei']}）", stt.control, None))
            step = next((s for s in steps if s["koutei_group_step_id"] == self.step_id), None)
            if step:
                wt = SelTable([("区分", 70), ("品目", 3), ("品目名", 3), ("構成数量", 110, "right"), ("産出比率", 100, "right"),
                               ("標準歩留", 100, "right")], scroll=False, key="w")
                wt.set_rows([["投入", _hin(x), x["hinmoku_mei"], f"{C.fmt_qty(x['kousei_suuryou'])} {x['kijun_tani'] or ''}",
                              "—", "—"] for x in step["tounyuu"]]
                            + [["産出", _hin(x), x["hinmoku_mei"], "—",
                                C.fmt_qty(x["sanshutsu_hiritsu"]), C.fmt_qty(x["hyoujun_budomari"])] for x in step["sanshutsu"]],
                            empty_text="投入・産出の品目はありません")
                parts += [sub_title(f"投入・産出の品目（工程 {step['step_no']} {step['koutei_mei']}）"), wt.control]
                secs.append((f"投入・産出の品目（工程 {step['step_no']} {step['koutei_mei']}）", wt.control, None))
        rt = SelTable([("元", 3), ("先", 3), ("先の工程", 2), ("種別", 2)], scroll=False, key="r")
        rt.set_rows([[f"{x['moto_shiyou_jun']} {x['moto_koutei_group_mei']}" if x["moto_shiyou_jun"] is not None else "—",
                      f"{x['saki_shiyou_jun']} {x['saki_koutei_group_mei']}", str(x["saki_step_no"] or "—"),
                      C.txt(label("M_BOP_SENI.SENI_SHUBETSU_KBN", x["seni_shubetsu_kbn"]), T.FS_BODY,
                            color=T.ORANGE if x["seni_shubetsu_kbn"] == "REWORK" else T.TEXT)] for x in b["seni"]],
                    empty_text="進み方はありません")
        parts += [sub_title("工程グループの間の進み方", f"{len(b['seni'])}"), rt.control]
        if fiori:   # 左の列＝製品BOP の版の一覧、右の列＝選んだ版の Object page（順・工程・投入・産出の品目・進み方）
            secs.append(("工程グループの間の進み方", rt.control, len(b["seni"])))
            header = C.object_header(
                f"{_hin(b)}　版{b['han']}", sub=b["hinmoku_mei"],
                tags=[C.badge(label("HAN_JOUTAI_KBN", b["joutai_kbn"]), "ok" if b["joutai_kbn"] == "APPROVED" else "neutral")],
                attrs=[("法人", f"法人{b['houjin_cd']}"), ("工程グループ", f"{len(us)}")], actions=kbtn or None)
            return C.fcl(C.list_column("製品BOP", len(bops), C.select_list(items, self.bop_id, self.pick_bop, key="b")),
                          C.object_page(header, [C.obj_section(t, c, count=n) for t, c, n in secs]), ratio=(3, 7))
        right = ft.Column(parts, spacing=2, scroll=ft.ScrollMode.AUTO, expand=True)
        return ft.Row([left, ft.Container(right, expand=True, padding=ft.Padding.only(left=16, right=8))], spacing=0,
                      expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    async def pick_bop(self, v):
        self.bop_id = v
        await self.render()

    async def pick_usage(self, v):
        self.usage_id = v
        self.step_id = None
        await self.render()

    async def pick_step(self, v):
        self.step_id = v
        await self.render()

    # ------------------------------------------------------------------ 組織
    async def r_soshiki(self) -> ft.Control:
        db = self.db
        hs = await self.get("houjin", lambda: master.houjin_list(db))
        ks = await self.get("kyoten", lambda: master.kyoten_list(db))
        ss = await self.get("sagyouku", lambda: master.sagyouku_list(db))
        ds = await self.get("souchi", lambda: master.souchi_list(db))
        th = SelTable([("法人", 70), ("法人名", 4), ("国", 70), ("機能通貨", 90), ("基準タイムゾーン", 3)], scroll=False, key="oh")
        th.set_rows([[h["houjin_cd"], C.txt(h["houjin_mei"], T.FS_BODY, bold=True), h["kuni_cd"] or "", h["kinou_tsuuka_cd"] or "",
                      h["kijun_timezone"] or ""] for h in hs])
        tk = SelTable([("法人", 70), ("拠点", 90), ("拠点名", 4), ("区分", 2), ("タイムゾーン", 3), ("取引先", 2)], scroll=False,
                      key="ok")
        tk.set_rows([[k["houjin_cd"], C.txt(k["kyoten_cd"], T.FS_BODY, bold=True), k["kyoten_mei"],
                      label("KYOTEN_KBN", k["kyoten_kbn"]), k["timezone"] or "", k["torihikisaki_cd"] or "—"] for k in ks])
        km = {k["kyoten_cd"]: k["kyoten_mei"] for k in ks}
        ts = SelTable([("拠点", 3), ("作業区", 2), ("作業区名", 4)], scroll=False, key="os")
        ts.set_rows([[f"{s['kyoten_cd']} {km.get(s['kyoten_cd'], '')}", C.txt(s["sagyouku_cd"], T.FS_BODY, bold=True),
                      s["sagyouku_mei"]] for s in ss])
        td = SelTable([("拠点", 70), ("作業区", 80), ("装置", 3), ("装置名", 4), ("型式", 3), ("稼働状態", 100)], scroll=False,
                      key="od")
        td.set_rows([[d["kyoten_cd"], d["sagyouku_cd"] or "—", C.txt(d["souchi_cd"], T.FS_BODY, bold=True), d["souchi_mei"] or "",
                      f"{d['souchi_katashiki_cd']} {d['souchi_katashiki_mei'] or ''}",
                      C.txt(label("KADOU_JOUTAI_KBN", d["kadou_joutai_kbn"]), T.FS_BODY,
                            color=T.TEXT if d["kadou_joutai_kbn"] == "RUN" else T.ORANGE)] for d in ds])
        if C.is_fiori():   # 選ぶものが無い参照なので1枚のページにセクションを並べる
            return ft.Column([C.obj_section("法人", th.control, count=len(hs)),
                              C.obj_section("拠点", tk.control, count=len(ks)),
                              C.obj_section("作業区", ts.control, count=len(ss)),
                              C.obj_section("装置", td.control, count=len(ds))],
                             spacing=24, scroll=ft.ScrollMode.AUTO, expand=True)
        return ft.Column([sub_title("法人", f"{len(hs)}"), th.control, sub_title("拠点", f"{len(ks)}"), tk.control,
                          sub_title("作業区", f"{len(ss)}"), ts.control, sub_title("装置", f"{len(ds)}"), td.control],
                         spacing=2, scroll=ft.ScrollMode.AUTO, expand=True)

    # ------------------------------------------------------------------ グループ共通品目
    async def r_kyoutsuu(self) -> ft.Control:
        rows = await self.get("kyoutsuu", lambda: master.kyoutsuu_hinmoku_list(self.db))
        t = SelTable([("共通品目", 3), ("名称", 4), ("単位", 70), ("法人", 70), ("品目", 3), ("品名", 5),
                      ("換算係数", 100, "right")], key="gk")
        data = []
        for g in rows:
            for i, x in enumerate(g["taiou"] or [None]):
                head = i == 0
                data.append([C.txt(g["kyoutsuu_hinmoku_cd"], T.FS_BODY, bold=True) if head else "",
                             g["kyoutsuu_hinmoku_mei"] if head else "", (g["kijun_tani"] or "") if head else "",
                             x["houjin_cd"] if x else "—", _hin(x) if x else "対応なし", x["hinmoku_mei"] if x else "",
                             C.fmt_qty(x["kansan_keisuu"]) if x else ""])
        t.set_rows(data)
        if C.is_fiori():   # List report（表のツールバー＋表）
            return ft.Column([C.list_toolbar("グループ共通品目と各法人の品目", len(rows)),
                              ft.Container(t.control, expand=True)], spacing=6, expand=True)
        return ft.Column([sub_title("グループ共通品目と各法人の品目", f"{len(rows)}"), t.control], spacing=2, expand=True)

    # ------------------------------------------------------------------ 検査規格
    async def r_kensa(self) -> ft.Control:
        ks = await self.get("kensa", lambda: master.kensa_kikaku_list(self.db))
        if self.k_sel is None and ks:
            self.k_sel = ks[0]["kensa_kikaku_id"]
        items = [{"value": k["kensa_kikaku_id"], "label": f"{_hin(k)}　{k['koutei_mei']}",
                  "sub": f"法人{k['houjin_cd']}　版{k['han']}（{label('HAN_JOUTAI_KBN', k['joutai_kbn'])}）"
                         f"　{k['nukitori_houshiki_kbn'] or ''}",
                  "color": T.TEXT if k["joutai_kbn"] == "APPROVED" else T.SUB} for k in ks]
        left = side_list(items, self.k_sel, self.pick_kensa, width=320, key="k")
        k = next((x for x in ks if x["kensa_kikaku_id"] == self.k_sel), None)
        t = SelTable([("No", 60), ("検査項目", 5), ("下限", 100, "right"), ("上限", 100, "right"), ("判定方式", 3)], key="kk",
                     scroll=not C.is_fiori())   # SAP Fiori風はページごと送る
        t.set_rows([[str(m["koumoku_no"]), C.txt(m["kensa_koumoku_mei"], T.FS_BODY, bold=True), C.fmt_qty(m["kagen"]),
                     C.fmt_qty(m["jougen"]), label("HANTEI_HOUSHIKI_KBN", m["hantei_houshiki_kbn"])]
                    for m in (k["koumoku"] if k else [])])
        if C.is_fiori():   # 左＝検査規格の一覧、右＝選んだ規格の Object page（検査項目）
            begin = C.list_column("検査規格", len(ks), C.select_list(items, self.k_sel, self.pick_kensa, key="k"))
            if not k:
                return C.fcl(begin, C.empty_page("検査規格を選んでください"))
            header = C.object_header(f"{_hin(k)}　{k['koutei_mei']}", tags=[_han_badge(k["joutai_kbn"])],
                                     attrs=[("版", str(k["han"])), ("抜取方式", k["nukitori_houshiki_kbn"]),
                                            ("法人", f"法人{k['houjin_cd']}")])
            return C.fcl(begin, C.column_page(C.obj_section("検査項目", t.control, count=len(k["koumoku"])),
                                               header=header), ratio=(4, 6))
        right = ft.Column([
            ft.Row([C.txt(f"{_hin(k)}　{k['koutei_mei']}" if k else "", T.FS_H2, bold=True),
                    C.txt(f"版{k['han']}　{k['nukitori_houshiki_kbn'] or ''}" if k else "", T.FS_SUB, color=T.SUB),
                    *([_han_badge(k["joutai_kbn"])] if k else [])],
                   spacing=14, vertical_alignment=ft.CrossAxisAlignment.END),
            ft.Container(height=6), t.control], spacing=4, expand=True)
        return ft.Row([left, ft.Container(right, expand=True, padding=ft.Padding.only(left=16))], spacing=0, expand=True,
                      vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    async def pick_kensa(self, v):
        self.k_sel = v
        await self.render()

    # ------------------------------------------------------------------ 作業標準
    async def r_hyoujun(self) -> ft.Control:
        ws = await self.get("hyoujun", lambda: master.sagyou_hyoujun_list(self.db))
        if self.w_sel is None and ws:
            self.w_sel = ws[0]["sagyou_hyoujun_id"]
        items = [{"value": w["sagyou_hyoujun_id"], "label": f"{_hin(w)}　{w['koutei_mei']}",
                  "sub": f"法人{w['houjin_cd']}　版{w['han']}（{label('HAN_JOUTAI_KBN', w['joutai_kbn'])}）",
                  "color": T.TEXT if w["joutai_kbn"] == "APPROVED" else T.SUB} for w in ws]
        left = side_list(items, self.w_sel, self.pick_hyoujun, width=320, key="w")
        w = next((x for x in ws if x["sagyou_hyoujun_id"] == self.w_sel), None)
        t = SelTable([("No", 60), ("手順の内容", 6), ("管理のポイント", 5)], key="wt", scroll=not C.is_fiori())
        t.set_rows([[str(x["tejun_no"]), C.txt(x["tejun_naiyou"], T.FS_BODY, bold=True), x["kanri_point"] or ""]
                    for x in (w["tejun"] if w else [])])
        info = []
        if w:
            for k, v in [("標準作業時間（分）", C.fmt_qty(w["hyoujun_jikan_fun"])), ("注意事項", w["chuui_jikou"] or "—"),
                         ("作業標準書", w["bunsho_sanshou"] or "—")]:
                info.append(ft.Row([ft.Container(C.txt(k, T.FS_SUB, color=T.SUB), width=150), C.txt(v, T.FS_BODY, expand=True)],
                                   spacing=8, vertical_alignment=ft.CrossAxisAlignment.START))
        if C.is_fiori():   # 左＝作業標準の一覧、右＝選んだ作業標準の Object page（注意事項・手順）
            begin = C.list_column("作業標準", len(ws), C.select_list(items, self.w_sel, self.pick_hyoujun, key="w"))
            if not w:
                return C.fcl(begin, C.empty_page("作業標準を選んでください"))
            header = C.object_header(
                f"{_hin(w)}　{w['koutei_mei']}", sub=w["hinmoku_mei"],
                tags=[_han_badge(w["joutai_kbn"])],
                attrs=[("版", str(w["han"])), ("標準作業時間（分）", C.fmt_qty(w["hyoujun_jikan_fun"])),
                       ("作業標準書", w["bunsho_sanshou"]), ("法人", f"法人{w['houjin_cd']}")])
            return C.fcl(begin, C.object_page(header, [
                C.obj_section("注意事項", C.txt(w["chuui_jikou"] or "—", T.FS_BODY)),
                C.obj_section("手順", t.control, count=len(w["tejun"]))]), ratio=(4, 6))
        right = ft.Column([
            ft.Row([C.txt(f"{_hin(w)}　{w['koutei_mei']}" if w else "", T.FS_H2, bold=True),
                    C.txt(f"版{w['han']}　{w['hinmoku_mei']}" if w else "", T.FS_SUB, color=T.SUB),
                    *([_han_badge(w["joutai_kbn"])] if w else [])],
                   spacing=14, vertical_alignment=ft.CrossAxisAlignment.END),
            ft.Container(height=4), *info, ft.Container(height=8), t.control], spacing=4, expand=True)
        return ft.Row([left, ft.Container(right, expand=True, padding=ft.Padding.only(left=16))], spacing=0, expand=True,
                      vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    async def pick_hyoujun(self, v):
        self.w_sel = v
        await self.render()

    # ------------------------------------------------------------------ コード
    async def r_code(self) -> ft.Control:
        db = self.db
        sh = await self.get("code_shubetsu", lambda: master.code_shubetsu_list(db))
        if self.code_sel is None and sh:
            self.code_sel = sh[0]["code_shubetsu"]
        cols: dict[str, list[str]] = {}
        for (tbl, col), s in codes.COLUMN_CODES.items():
            cols.setdefault(s, []).append(f"{tbl}.{col}")
        items = [{"value": s["code_shubetsu"], "label": s["code_shubetsu"], "sub": f"{s['kensuu']}件"} for s in sh]
        left = side_list(items, self.code_sel, self.pick_code, width=300, key="c")
        rows = await master.code_list(db, self.code_sel) if self.code_sel else []
        t = SelTable([("コード", 3), ("表示名", 3), ("表示名（英語）", 4)], key="cv", scroll=not C.is_fiori())
        t.set_rows([[C.txt(r["code"], T.FS_BODY, bold=True), r["hyouji_mei_ja"], r["hyouji_mei_en"] or ""] for r in rows])
        used = cols.get(self.code_sel or "", [])
        if C.is_fiori():   # 左＝コード種別の一覧、右＝選んだ種別の Object page（区分値）
            begin = C.list_column("コード種別", len(sh), C.select_list(items, self.code_sel, self.pick_code, key="c"))
            header = C.object_header(self.code_sel or "", sub=f"{len(rows)}件",
                                     attrs=[("使う列", "、".join(used) if used else "（区分列ではない）")])
            return C.fcl(begin, C.object_page(header, [C.obj_section("区分値", t.control, count=len(rows))]), ratio=(4, 6))
        right = ft.Column([
            ft.Row([C.txt(self.code_sel or "", T.FS_H2, bold=True), C.txt(f"{len(rows)}件", T.FS_SUB, color=T.SUB)],
                   spacing=14, vertical_alignment=ft.CrossAxisAlignment.END),
            C.txt("使う列：" + ("、".join(used) if used else "（区分列ではない）"), T.FS_SUB, color=T.SUB),
            ft.Container(height=6), t.control], spacing=4, expand=True)
        return ft.Row([left, ft.Container(right, expand=True, padding=ft.Padding.only(left=16))], spacing=0, expand=True,
                      vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    async def pick_code(self, v):
        self.code_sel = v
        await self.render()


async def build(ctx, params: dict) -> ft.Control:
    m = Master(ctx, params)
    name = TABS[m.tab][0]
    fn = m.renderers()[name]
    body = await C.run_guarded(ctx, fn)
    m.body = body if body is not None else C.empty_state("表示できません")
    m.draw()
    return m.root
