"""製品構成（BOM・BOP）。製品が出来上がるまでに通る工程グループ・工程と、工程ごとの投入品目・産出品目（品目や単位の変化）・
使う装置・作業標準を、階層で見て、その場で登録・変更・削除する（services/kousei.py と、1行ごとの保存は services/hoshu.py）。

タブ
- 一覧：すべての製品を「製品 ▸ 工程グループ ▸ 工程」の階層の表で見る（投入・部材、産出・変化、装置、作業標準）。
  検索は製品のほか、中で使う品目・工程・装置型式にも当たる（どの製品で使っているかを探せる）。
- 並びは実際に流れる順の逆（進み方をたどった順。最後の工程が上で、下から上へ進むほど出来上がりに近づく）。工程の中も
  産出が上、投入・部材が下。
- 製品の構成：1つの製品BOP（版）の木。行を選ぶと右に中身と操作（足す・直す・削除）。「部材表」で品目ごとの集計。
  入口の品目（最初の工程に投入する中間品）を作る製品BOP があれば、木・部材表・一覧の下に「元になる中間品」として
  遡って続けて出す（services/kousei.moto_bop。DESIGN_NOTES 94）。
- 工程グループ：複数の製品で共有する工程グループの木（工程の並び・装置型式・進み方・使っている製品）。

直せるのは作成中の版だけ（承認済は「新しい版」を作る）。作業標準・検査規格も同じで、承認した版が使われる（全製品に共通。
DESIGN_NOTES 220）。装置型式・単位換算は版を持たないので、いつでも直せる（全製品に共通）。画面の右の入力欄は、選んだ行に合わせて必要な項目だけを出す。
"""
from __future__ import annotations

from datetime import date

import flet as ft

from genpin.schema import codes
from genpin.schema.codes import label
from genpin.services import hoshu, kousei
from genpin.services.kengen import kengen_ari

from .. import components as C
from .. import theme as T

ROUTE = "/kousei"
TITLE = "製品構成（BOM・BOP）"
GROUP = "マスタ"
ORDER = 15
ICON = ft.Icons.ACCOUNT_TREE_OUTLINED
CARD = False

VIEWS = [("ichiran", "一覧"), ("seihin", "製品の構成"), ("group", "工程グループ")]
FORM_W = 340
INDENT = 22
JOUTAI_BADGE = {"APPROVED": "ok", "DRAFT": "primary", "OBSOLETE": "neutral"}
ICHIRAN_COLS = [("工程グループ・工程（上が最後）", 5), ("産出・変化", 5), ("投入・部材", 5), ("装置", 3), ("作業標準", 3)]


def _gyaku(rows: list[dict]) -> list[dict]:
    """実際に流れる順の逆（最後の工程が上。下から上へ進むほど出来上がりに近づく）。"""
    return sorted(rows, key=lambda r: -r["nagare_jun"])


def _tsugi(u: dict) -> str:
    """工程グループの次の行き先（木・一覧の補足）。"""
    if not u["tsugi"]:
        return "最後の工程グループ"
    return "次：" + "、".join(f"{t['shiyou_jun']} {t['koutei_group_mei']}"
                             + ("" if t["seni_shubetsu_kbn"] == "NORMAL"
                                else f"（{label('M_BOP_SENI.SENI_SHUBETSU_KBN', t['seni_shubetsu_kbn'])}）") for t in u["tsugi"])


def _hin(x: dict) -> str:
    return f"{x.get('itm_cd') or ''} {x.get('sub1') or ''}".strip()


def _moto_sub(m: dict, bops: list[dict]) -> str:
    """元になる中間品の補足：どの製品のどの工程で投入するか、版と状態。"""
    h = m["hinmoku"]
    saki = next((x for x in bops if x["seihin_bop_id"] == m["saki_seihin_bop_id"]), None)
    mb = m["bop"]
    return (f"{_hin(saki) if saki else ''} の {h['shiyou_jun']} {h['koutei_group_mei']}・{h['step_no']} {h['koutei_mei']}"
            f" で投入　版{mb['han']} {label('HAN_JOUTAI_KBN', mb['joutai_kbn'])}")


def _q(v) -> str:
    return C.fmt_qty(v).replace(",", "") if v is not None else ""


def _joutai(kbn: str) -> ft.Control:
    return C.badge(label("HAN_JOUTAI_KBN", kbn), JOUTAI_BADGE.get(kbn, "neutral"))


def _henka_text(h: dict | None) -> tuple[str, str] | None:
    """品目・単位の変化の小札（文, 種類）。"""
    if not h:
        return None
    if h["tani"]:
        if h["keisuu"] is None:
            return f"{h['moto_tani']} → {h['saki_tani']}　換算なし", "warn"
        return f"1 {h['moto_tani']} → {C.fmt_qty(h['keisuu'])} {h['saki_tani']}", "primary"
    return "品目が変わる", "neutral"


def _kv(k: str, v, *, bold: bool = False) -> ft.Control:
    val = v if isinstance(v, ft.Control) else C.txt("—" if v in (None, "") else v, T.FS_BODY, bold=bold, expand=True)
    return ft.Row([ft.Container(C.txt(k, T.FS_SMALL, color=T.SUB), width=104), val], spacing=8,
                  vertical_alignment=ft.CrossAxisAlignment.START)


def _lines(items: list, empty: str = "—") -> ft.Control:
    """一覧のセル：(文, 太字, 色) の縦並び。"""
    if not items:
        return C.txt(empty, T.FS_SUB, color=T.FAINT)
    out = []
    for it in items:
        if isinstance(it, ft.Control):
            out.append(it)
        else:
            t, b, c = (tuple(it) + (False, T.TEXT))[:3] if isinstance(it, tuple) and len(it) != 2 else (
                (it[0], it[1], T.TEXT) if isinstance(it, tuple) else (it, False, T.TEXT))
            out.append(C.txt(t, T.FS_SUB, bold=b, color=c))
    return ft.Column(out, spacing=2, tight=True)


def _code_items(table: str, col: str) -> list[dict]:
    c = next(x for x in hoshu.hoshu_meta(table)["columns"] if x["col"] == col)
    return [{"value": cd, "label": ja} for cd, ja in c["codes"]]


class Kousei:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.u = ctx.user
        self.root = ft.Container(expand=True)
        keys = [k for k, _ in VIEWS]
        num = lambda k: int(params[k]) if str(params.get(k, "")).isdigit() else None  # noqa: E731
        self.bop_id, self.group_id = num("bop"), num("group")
        self.view = params.get("view") if params.get("view") in keys else (
            "seihin" if self.bop_id else "group" if self.group_id else "ichiran")
        self.bops: list[dict] = []
        self.groups: list[dict] = []
        self.houjin: str | None = None      # 一覧の法人の絞り込み
        self.haishi = False                 # 一覧に廃止の版も出すか
        self.kensaku = ""
        self.hiraki: set | None = None      # 一覧で開いている製品BOP
        self.tojita: set = set()            # 製品の構成で畳んだ使用箇所
        self.sub = "nagare"                 # 製品の構成：nagare（工程の流れ）／buzai（部材表）
        self.sel: tuple = ("bop",)
        self.gsel: tuple = ("g",)
        self.nodes: dict = {}
        self.form: dict | None = None
        self.err = None
        self.skeleton()

    def skeleton(self):
        """画面の骨組み。選ぶ・保存するたびに作り直すと木の送り位置が先頭へ戻るので、枠（タブ・木・右の欄）は使い回し、
        中身だけを入れ替える。"""
        self.tabs_box = ft.Container(padding=ft.Padding.only(left=8, right=8))
        self.body_box = ft.Container(expand=True)
        if C.is_fiori():
            self.skeleton_fiori()
            return
        self.root.content = ft.Container(ft.Column([self.tabs_box, self.body_box], spacing=0, expand=True),
                                         expand=True, bgcolor=T.SURFACE, border=T.border_all(), border_radius=T.RADIUS_CARD,
                                         shadow=T.SHADOW_CARD, clip_behavior=ft.ClipBehavior.HARD_EDGE)
        self.parts: dict = {}
        for v in ("seihin", "group"):
            top = ft.Container()
            lst = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)
            right = ft.Container(width=FORM_W, padding=16, bgcolor=T.PANEL_BG)
            box = ft.Row([ft.Container(ft.Column([top, lst], spacing=10, expand=True), expand=True, padding=16),
                          ft.Container(width=1, bgcolor=T.LINE), right],
                         spacing=0, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH)
            self.parts[v] = {"box": box, "top": top, "list": lst, "right": right}
        bar = ft.Container()
        lst = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)
        cell = lambda c, w: ft.Container(c, expand=w)  # noqa: E731
        head = ft.Container(ft.Row([cell(C.txt(n, T.FS_SMALL, color=T.SUB, bold=True), w) for n, w in ICHIRAN_COLS], spacing=12),
                            padding=ft.Padding.symmetric(horizontal=10, vertical=10), bgcolor=T.HEAD_BG, border_radius=T.RADIUS)
        self.parts["ichiran"] = {"box": ft.Container(ft.Column([bar, head, lst], spacing=10, expand=True), padding=16,
                                                     expand=True), "top": bar, "list": lst}

    def skeleton_fiori(self):
        """SAP Fiori風（T.LAYOUT == "fiori"）の骨組み。タブは白い帯（C.fiori_page）。
        一覧＝List report（検索・法人の帯＋表のツールバー＋階層の表。1列）。
        製品の構成・工程グループ＝Flexible Column Layout：左の列＝木、右の列＝選んだ行の Object page（_panel・form_panel）。"""
        self.root.content = C.fiori_page(self.body_box, tabs=self.tabs_box, own_surface=True)
        self.parts = {}
        for v in ("seihin", "group"):
            top = ft.Container()
            lst = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)
            right = ft.Container(expand=True)
            box = C.fcl(ft.Container(ft.Column([top, lst], spacing=10, expand=True), padding=16), right, ratio=(6, 4))
            self.parts[v] = {"box": box, "top": top, "list": lst, "right": right}
        bar = ft.Container()
        lst = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)
        cell = lambda c, w: ft.Container(c, expand=w)  # noqa: E731
        head = ft.Container(ft.Row([cell(C.txt(n, T.FS_SMALL, color=T.SUB, bold=True), w) for n, w in ICHIRAN_COLS], spacing=12),
                            padding=ft.Padding.symmetric(horizontal=10, vertical=10), bgcolor=T.HEAD_BG,
                            border=T.border_bottom(T.HEAD_LINE) if T.HEAD_LINE else None,
                            border_radius=None if T.HEAD_LINE else T.RADIUS)
        self.parts["ichiran"] = {"box": C.fcl(ft.Container(ft.Column([bar, head, lst], spacing=10, expand=True), padding=16)),
                                 "top": bar, "list": lst}

    # ------------------------------------------------------------------ 状態
    @property
    def can_edit(self) -> bool:
        return not self.ctx.kengen_mode or kengen_ari(self.u.get("kengen"), [("MASTER", "WRITE")])

    @property
    def bop(self) -> dict | None:
        return next((b for b in self.bops if b["seihin_bop_id"] == self.bop_id), None)

    @property
    def grp(self) -> dict | None:
        return next((g for g in self.groups if g["koutei_group_id"] == self.group_id), None)

    async def load(self):
        self.bops = await kousei.kousei_ichiran(self.db)
        self.groups = await kousei.koutei_group_ichiran(self.db)
        mine = lambda xs: [x for x in xs if x["houjin_id"] == self.u.get("houjin_id")] or xs  # noqa: E731
        if self.bop is None:
            ok = [b for b in mine(self.bops) if b["joutai_kbn"] == "APPROVED"] or mine(self.bops)
            self.bop_id = ok[0]["seihin_bop_id"] if ok else None
            self.sel = ("bop",)
        if self.grp is None:
            ok = [g for g in mine(self.groups) if g["joutai_kbn"] == "APPROVED"] or mine(self.groups)
            self.group_id = ok[0]["koutei_group_id"] if ok else None
            self.gsel = ("g",)
        if self.hiraki is None:
            self.hiraki = {b["seihin_bop_id"] for b in self.bops if b["joutai_kbn"] == "APPROVED"}
        self.ctx.log("kousei-load", {"bops": len(self.bops), "groups": len(self.groups), "view": self.view})

    async def reload(self):
        await C.run_guarded(self.ctx, self.load)
        self.draw()

    async def set_view(self, i: int):
        self.view, self.form, self.err = VIEWS[i][0], None, None
        self.draw()
        self.ctx.log("kousei-view", self.view)

    def open_bop(self, bid: int):
        self.view, self.bop_id, self.sel, self.form, self.err, self.sub = "seihin", bid, ("bop",), None, None, "nagare"
        self.tojita = set()
        self.draw()
        self.ctx.log("kousei-view", {"view": "seihin", "bop": bid})

    def open_group(self, gid: int):
        self.view, self.group_id, self.gsel, self.form, self.err = "group", gid, ("g",), None, None
        self.draw()
        self.ctx.log("kousei-view", {"view": "group", "group": gid})

    def pick(self, key: tuple):
        if self.view == "group":
            self.gsel = key
        else:
            self.sel = key
        self.form, self.err = None, None
        self.draw()
        self.ctx.log("kousei-pick", list(key))

    # ------------------------------------------------------------------ 保存・削除
    async def run(self, fn, done, *, select: tuple | None = None, after=None):
        """登録系の処理を実行し、成功したら通知して読み直す。業務エラーは右の欄に出す。done は通知の文か、戻り値から文を作る関数。"""
        async def on_err(ge):
            self.err = ge
            self.draw()

        r = await C.run_guarded(self.ctx, fn, on_error=on_err)
        if r is None:
            return None
        self.err, self.form = None, None
        if select:
            if self.view == "group":
                self.gsel = select
            else:
                self.sel = select
        if after:
            after(r)
        done = done if isinstance(done, str) else done(r)
        self.ctx.notify(done)
        self.ctx.log("kousei-hozon", done)
        await self.reload()
        return r

    def start_form(self, title: str, table: str, fields: list[dict], *, row_id=None, vals: dict | None = None,
                   labels: dict | None = None, fixed: dict | None = None, save=None, done: str | None = None,
                   sakujo: tuple | None = None, select=None):
        """右の欄を入力欄にする。fields=[{'col','jp','kind'（text/int/num/date/multi/choice）,'required','items','hint'}]。
        save(values) を渡さなければ hoshu.hoshu_hozon(table, …)。sakujo=(表, ID, 名前) で「削除」を出す。
        select(結果) は保存後に選ぶ行のキーを返す。"""
        self.form = {"title": title, "table": table, "id": row_id, "fields": fields,
                     "vals": {f["col"]: "" for f in fields} | {k: ("" if v is None else str(v)) for k, v in (vals or {}).items()},
                     "labels": dict(labels or {}), "fixed": dict(fixed or {}), "save": save,
                     "done": done or f"{title}を保存しました", "sakujo": sakujo, "select": select}
        self.err = None
        self.draw()
        self.ctx.log("kousei-form", title)

    async def form_hozon(self):
        f = self.form
        values = {**f["fixed"], **f["vals"]}

        async def go():
            if f["save"]:
                return await f["save"](values)
            return await hoshu.hoshu_hozon(self.db, self.u["user_cd"], f["table"], values, f["id"])

        sel = f["select"]
        await self.run(go, f["done"], after=(lambda r: self._select(sel(r))) if sel else None)

    def _select(self, key):
        if key:
            if self.view == "group":
                self.gsel = key
            else:
                self.sel = key

    def form_yameru(self):
        self.form, self.err = None, None
        self.draw()

    async def form_choose(self, f: dict):
        items = f["items"]
        if callable(items):
            items = await items()
        items = list(items)
        if not f.get("required"):
            items = [{"value": "", "label": "（なし）"}] + items

        def chosen(v):
            fm = self.form
            if not fm:
                return
            fm["vals"][f["col"]] = "" if v in (None, "") else str(v)
            fm["labels"][f["col"]] = next((i["label"] for i in items if i["value"] == v), "") if v not in (None, "") else ""
            for dep in f.get("clears", []):
                fm["vals"][dep], fm["labels"][dep] = "", ""
            self.draw()

        C.choice_dialog(self.ctx, f["jp"], items, chosen, height=420)

    def ask_sakujo(self, table: str, row_id: int, mei: str, *, ko: str = "", select: tuple | None = None):
        """削除の確認。ko＝一緒に消える中身の説明。"""
        async def go():
            await self.run(lambda: kousei.sakujo(self.db, self.u["user_cd"], table, row_id), f"{mei}を削除しました",
                           select=select or (("g",) if self.view == "group" else ("bop",)))

        C.confirm_dialog(self.ctx, "削除", f"{mei}を削除します。" + (f"{ko}も一緒に消えます。" if ko else ""), go,
                         ok_text="削除する", danger=True)

    async def sentaku(self, shurui: str, houjin_id=None) -> list[dict]:
        return await kousei.sentakushi(self.db, shurui, houjin_id)

    # ------------------------------------------------------------------ 入力欄の定義（製品BOP）
    def f_bop_shinki(self):
        hid = self.u.get("houjin_id")

        async def save(v):
            han = max([b["han"] for b in self.bops if str(b["hinmoku_id"]) == str(v.get("hinmoku_id"))] or [0]) + 1
            return await hoshu.hoshu_hozon(self.db, self.u["user_cd"], "M_SEIHIN_BOP", {**v, "han": han})

        def after(r):
            self.bop_id, self.sel = r["id"], ("bop",)

        self.start_form("新しい製品BOP", "M_SEIHIN_BOP", [
            {"col": "hinmoku_id", "jp": "作る品目（最終の品目）", "kind": "choice", "required": True,
             "items": lambda: self.sentaku("hinmoku", hid)},
            {"col": "tekiyou_kaishi_bi", "jp": "適用開始日", "kind": "date"}],
            vals={"tekiyou_kaishi_bi": date.today().isoformat()}, fixed={"houjin_id": hid}, save=save,
            done="製品BOP（作成中の版）を作りました", select=lambda r: after(r) or ("bop",))

    def f_bop_henshuu(self, b: dict):
        self.start_form("適用開始日", "M_SEIHIN_BOP", [{"col": "tekiyou_kaishi_bi", "jp": "適用開始日", "kind": "date"}],
                        row_id=b["seihin_bop_id"], vals={"tekiyou_kaishi_bi": b["tekiyou_kaishi_bi"]})

    def f_usage(self, b: dict, u: dict | None = None):
        fields = [
            {"col": "shiyou_jun", "jp": "順番（小さい順に通る）", "kind": "int", "required": True},
            {"col": "koutei_group_id", "jp": "工程グループ", "kind": "choice", "required": True,
             "items": lambda: self.sentaku("koutei_group", b["houjin_id"])},
            {"col": "kitei_jisshi_kyoten_id", "jp": "実施拠点（既定）", "kind": "choice", "required": True,
             "items": lambda: self.sentaku("kyoten")},
            {"col": "hyoujun_lt", "jp": "標準LT（日）", "kind": "num"}]
        if u:
            self.start_form("工程グループ（使用箇所）", "M_BOP_SHIYOU_KASHO", fields, row_id=u["bop_shiyou_kasho_id"],
                            vals={"shiyou_jun": u["shiyou_jun"], "koutei_group_id": u["koutei_group_id"],
                                  "kitei_jisshi_kyoten_id": u["kitei_jisshi_kyoten_id"], "hyoujun_lt": _q(u["hyoujun_lt"])},
                            labels={"koutei_group_id": f"{u['koutei_group_cd']}　{u['koutei_group_mei']}",
                                    "kitei_jisshi_kyoten_id": f"{u['kitei_jisshi_kyoten_cd']}　{u['kitei_jisshi_kyoten_mei']}"})
            return
        us = b["shiyou_kasho"]
        last = us[-1] if us else None

        async def save(v):
            return await kousei.shiyou_kasho_tsuika(self.db, self.u["user_cd"], v)

        self.start_form("工程グループを足す", "M_BOP_SHIYOU_KASHO", fields,
                        vals={"shiyou_jun": (last["shiyou_jun"] + 10) if last else 10,
                              "kitei_jisshi_kyoten_id": last["kitei_jisshi_kyoten_id"] if last else self.u.get("kyoten_id")},
                        labels={"kitei_jisshi_kyoten_id": f"{last['kitei_jisshi_kyoten_cd']}　{last['kitei_jisshi_kyoten_mei']}"
                                if last else f"{self.u.get('kyoten_cd')}　{self.u.get('kyoten_mei')}"},
                        fixed={"seihin_bop_id": b["seihin_bop_id"]}, save=save, done="工程グループを足しました",
                        select=lambda r: ("u", r["id"]))

    def f_wariate(self, b: dict, u: dict, s: dict, io: str, w: dict | None = None):
        hin = {"col": "hinmoku_id", "jp": "品目", "kind": "choice", "required": True,
               "items": lambda: self.sentaku("hinmoku", b["houjin_id"])}
        if io == "IN":
            fields = [hin, {"col": "kousei_suuryou", "jp": "構成数量（投入1あたり。品目の基準単位）", "kind": "num"}]
        else:
            fields = [hin, {"col": "sanshutsu_hiritsu", "jp": "産出比率（1＝全量）", "kind": "num"},
                      {"col": "hyoujun_budomari", "jp": "標準歩留（1＝100%）", "kind": "num"}]
        name = "投入品目" if io == "IN" else "産出品目"
        if w:
            self.start_form(name, "M_BOP_HINMOKU_WARIATE", fields, row_id=w["bop_hinmoku_wariate_id"],
                            vals={"hinmoku_id": w["hinmoku_id"], "kousei_suuryou": _q(w["kousei_suuryou"]),
                                  "sanshutsu_hiritsu": _q(w["sanshutsu_hiritsu"]), "hyoujun_budomari": _q(w["hyoujun_budomari"])},
                            labels={"hinmoku_id": f"{_hin(w)}　{w['hinmoku_mei']}"})
            return
        self.start_form(f"{name}を足す", "M_BOP_HINMOKU_WARIATE", fields,
                        vals={"kousei_suuryou": "1"} if io == "IN" else {"sanshutsu_hiritsu": "1"},
                        fixed={"bop_shiyou_kasho_id": u["bop_shiyou_kasho_id"], "koutei_group_step_id": s["koutei_group_step_id"],
                               "tounyuu_sanshutsu_kbn": io},
                        done=f"{name}を足しました", select=lambda r: ("w", r["id"]))

    def f_seni(self, b: dict, r: dict | None = None):
        us = b["shiyou_kasho"]
        u_items = [{"value": u["bop_shiyou_kasho_id"], "label": f"{u['shiyou_jun']}　{u['koutei_group_mei']}"} for u in us]

        async def steps():
            saki = (self.form or {}).get("vals", {}).get("seni_saki_bop_shiyou_kasho_id")
            u = next((x for x in us if str(x["bop_shiyou_kasho_id"]) == str(saki)), None)
            return [{"value": s["koutei_group_step_id"], "label": f"{s['step_no']}　{s['koutei_mei']}"}
                    for s in (u["steps"] if u else [])]

        fields = [
            {"col": "seni_moto_bop_shiyou_kasho_id", "jp": "どこから", "kind": "choice", "required": True, "items": u_items},
            {"col": "seni_saki_bop_shiyou_kasho_id", "jp": "どこへ", "kind": "choice", "required": True, "items": u_items,
             "clears": ["seni_saki_koutei_group_step_id"]},
            {"col": "seni_saki_koutei_group_step_id", "jp": "入る工程（空なら最初の工程。リワークの戻り先）", "kind": "choice",
             "items": steps},
            {"col": "seni_shubetsu_kbn", "jp": "種別", "kind": "choice", "required": True,
             "items": _code_items("M_BOP_SENI", "seni_shubetsu_kbn")}]
        if r:
            self.start_form("進み方", "M_BOP_SENI", fields, row_id=r["bop_seni_id"],
                            vals={"seni_moto_bop_shiyou_kasho_id": r["moto_id"], "seni_saki_bop_shiyou_kasho_id": r["saki_id"],
                                  "seni_saki_koutei_group_step_id": r["saki_step_id"], "seni_shubetsu_kbn": r["seni_shubetsu_kbn"]},
                            labels={"seni_moto_bop_shiyou_kasho_id": f"{r['moto_shiyou_jun']}　{r['moto_koutei_group_mei']}",
                                    "seni_saki_bop_shiyou_kasho_id": f"{r['saki_shiyou_jun']}　{r['saki_koutei_group_mei']}",
                                    "seni_saki_koutei_group_step_id": f"{r['saki_step_no']}　{r['saki_koutei_mei']}"
                                    if r["saki_step_id"] else "",
                                    "seni_shubetsu_kbn": label("M_BOP_SENI.SENI_SHUBETSU_KBN", r["seni_shubetsu_kbn"])})
            return
        self.start_form("進み方を足す", "M_BOP_SENI", fields, vals={"seni_shubetsu_kbn": "NORMAL"},
                        labels={"seni_shubetsu_kbn": label("M_BOP_SENI.SENI_SHUBETSU_KBN", "NORMAL")},
                        fixed={"seihin_bop_id": b["seihin_bop_id"]}, done="進み方を足しました",
                        select=lambda x: ("seni", x["id"]))

    async def kyoten_uwagaki(self, u: dict, s: dict):
        items = await self.sentaku("kyoten")

        async def chosen(v):
            vals = {"bop_shiyou_kasho_id": u["bop_shiyou_kasho_id"], "koutei_group_step_id": s["koutei_group_step_id"],
                    "jisshi_kyoten_id": v}
            await self.run(lambda: hoshu.hoshu_hozon(self.db, self.u["user_cd"], "M_BOP_STEP_KYOTEN", vals,
                                                     s["bop_step_kyoten_id"]), "この工程の実施拠点を変えました")

        C.choice_dialog(self.ctx, f"{s['koutei_mei']} の実施拠点", items, chosen, height=420)

    async def kyoten_modosu(self, s: dict):
        await self.run(lambda: hoshu.hoshu_sakujo(self.db, self.u["user_cd"], "M_BOP_STEP_KYOTEN", s["bop_step_kyoten_id"]),
                       "既定の実施拠点に戻しました")

    # ------------------------------------------------------------------ 入力欄の定義（工程に付くもの：版なし）
    async def katashiki_tasu(self, houjin_id: int, s: dict):
        have = {k["souchi_katashiki_id"] for k in s["souchi_katashiki"]}
        items = [i for i in await self.sentaku("souchi_katashiki", houjin_id) if i["value"] not in have]

        async def chosen(v):
            vals = {"houjin_id": houjin_id, "koutei_id": s["koutei_id"], "souchi_katashiki_id": v}
            await self.run(lambda: hoshu.hoshu_hozon(self.db, self.u["user_cd"], "M_KOUTEI_SOUCHI_KATASHIKI", vals),
                           f"{s['koutei_mei']} で使える装置型式を足しました")

        C.choice_dialog(self.ctx, f"{s['koutei_mei']} で使える装置型式", items, chosen, height=420,
                        empty_text="足せる装置型式がありません")

    def f_hyoujun(self, b: dict, s: dict, h: dict | None = None):
        body = [{"col": "hyoujun_jikan_fun", "jp": "標準作業時間（分）", "kind": "num"},
                {"col": "chuui_jikou", "jp": "注意事項", "kind": "multi"},
                {"col": "bunsho_sanshou", "jp": "作業標準書（文書の場所）", "kind": "text"}]
        if h:
            self.start_form("作業標準", "M_SAGYOU_HYOUJUN", body, row_id=h["sagyou_hyoujun_id"],
                            vals={"hyoujun_jikan_fun": _q(h["hyoujun_jikan_fun"]), "chuui_jikou": h["chuui_jikou"],
                                  "bunsho_sanshou": h["bunsho_sanshou"]})
            return
        have = {x["hinmoku_id"] for x in s["sagyou_hyoujun"]}
        seen, items = set(), []
        cand = [{**b, "hinmoku_id": b["hinmoku_id"]}] + [w for u in b["shiyou_kasho"] for st in u["steps"]
                                                         for w in st["tounyuu"] + st["sanshutsu"]]
        mine = set(s["nagare_hinmoku_ids"])       # 木に出すのは、この工程を実際に流れる品目の作業標準だけ
        for w in sorted(cand, key=lambda x: (x["itm_cd"], x["sub1"] or "")):
            if w["hinmoku_id"] in seen or w["hinmoku_id"] in have or w["hinmoku_id"] not in mine:
                continue
            seen.add(w["hinmoku_id"])
            items.append({"value": w["hinmoku_id"], "label": f"{_hin(w)}　{w['hinmoku_mei']}"})
        self.start_form("作業標準を足す", "M_SAGYOU_HYOUJUN",
                        [{"col": "hinmoku_id", "jp": "品目（この工程を流れる品目）", "kind": "choice", "required": True,
                          "items": items}] + body,
                        fixed={"houjin_id": b["houjin_id"], "koutei_id": s["koutei_id"], "han": 1},
                        done="作業標準を足しました。続けて手順を足せます")

    def f_tejun(self, h: dict, t: dict | None = None):
        fields = [{"col": "tejun_no", "jp": "手順番号", "kind": "int", "required": True},
                  {"col": "tejun_naiyou", "jp": "手順の内容", "kind": "multi", "required": True},
                  {"col": "kanri_point", "jp": "管理のポイント", "kind": "multi"}]
        if t:
            self.start_form("手順", "M_SAGYOU_HYOUJUN_TEJUN", fields, row_id=t["sagyou_hyoujun_tejun_id"],
                            vals={k: t[k] for k in ("tejun_no", "tejun_naiyou", "kanri_point")},
                            sakujo=("M_SAGYOU_HYOUJUN_TEJUN", t["sagyou_hyoujun_tejun_id"], f"手順 {t['tejun_no']}"))
            return
        self.start_form("手順を足す", "M_SAGYOU_HYOUJUN_TEJUN", fields,
                        vals={"tejun_no": max([x["tejun_no"] for x in h["tejun"]] or [0]) + 1},
                        fixed={"sagyou_hyoujun_id": h["sagyou_hyoujun_id"]}, done="手順を足しました")

    async def han_shinki_ko(self, table: str, row_id: int):
        """工程に付く版の表（検査規格）の新しい版（作成中）を作り、作った版を選ぶ。"""
        await self.run(lambda: hoshu.han_shinki(self.db, self.u["user_cd"], table, row_id),
                       "新しい版（作成中）を作りました。直してから承認してください",
                       after=lambda r: self._select(self.sel[:-1] + (r["id"],)))

    async def hyoujun_han(self, h: dict):
        await self.run(lambda: hoshu.han_shinki(self.db, self.u["user_cd"], "M_SAGYOU_HYOUJUN", h["sagyou_hyoujun_id"]),
                       "作業標準の新しい版（作成中）を作りました。直してから承認してください",
                       after=lambda r: self._select(self.sel[:-1] + (r["id"],)))

    def f_kansan(self, b: dict, w: dict, k: dict | None = None):
        fields = [{"col": "tani", "jp": "単位（例：フープ、箱）", "kind": "text", "required": True},
                  {"col": "kansan_keisuu", "jp": f"1 単位が何 {w['kijun_tani']} か", "kind": "num", "required": True}]
        if k:
            self.start_form("単位換算", "M_HINMOKU_TANI_KANSAN", fields, row_id=k["hinmoku_tani_kansan_id"],
                            vals={"tani": k["tani"], "kansan_keisuu": _q(k["kansan_keisuu"])},
                            sakujo=("M_HINMOKU_TANI_KANSAN", k["hinmoku_tani_kansan_id"], f"単位換算（{k['tani']}）"))
            return
        self.start_form("単位換算を足す", "M_HINMOKU_TANI_KANSAN", fields,
                        fixed={"houjin_id": b["houjin_id"], "hinmoku_id": w["hinmoku_id"]}, done="単位換算を足しました")

    # ------------------------------------------------------------------ 入力欄の定義（工程グループ）
    def f_group_shinki(self):
        def after(r):
            self.group_id = r["id"]

        self.start_form("新しい工程グループ", "M_KOUTEI_GROUP", [
            {"col": "koutei_group_cd", "jp": "工程グループコード", "kind": "text", "required": True},
            {"col": "koutei_group_mei", "jp": "工程グループ名", "kind": "text", "required": True},
            {"col": "tekiyou_kaishi_bi", "jp": "適用開始日", "kind": "date"}],
            vals={"tekiyou_kaishi_bi": date.today().isoformat()}, fixed={"houjin_id": self.u.get("houjin_id"), "han": 1},
            done="工程グループ（作成中の版）を作りました", select=lambda r: after(r) or ("g",))

    def f_group_henshuu(self, g: dict):
        self.start_form("工程グループ", "M_KOUTEI_GROUP", [
            {"col": "koutei_group_mei", "jp": "工程グループ名", "kind": "text", "required": True},
            {"col": "tekiyou_kaishi_bi", "jp": "適用開始日", "kind": "date"}], row_id=g["koutei_group_id"],
            vals={"koutei_group_mei": g["koutei_group_mei"], "tekiyou_kaishi_bi": g["tekiyou_kaishi_bi"]})

    def f_gstep(self, g: dict, s: dict | None = None):
        fields = [
            {"col": "step_no", "jp": "順番（小さい順に通る）", "kind": "int", "required": True},
            {"col": "koutei_id", "jp": "工程", "kind": "choice", "required": True,
             "items": lambda: self.sentaku("koutei", g["houjin_id"])},
            {"col": "step_shubetsu_kbn", "jp": "種別", "kind": "choice", "required": True,
             "items": _code_items("M_KOUTEI_GROUP_STEP", "step_shubetsu_kbn")},
            {"col": "shikyuu_keitai_kbn", "jp": "支給形態（外注のときだけ）", "kind": "choice",
             "items": _code_items("M_KOUTEI_GROUP_STEP", "shikyuu_keitai_kbn")}]
        if s:
            self.start_form("工程（ステップ）", "M_KOUTEI_GROUP_STEP", fields, row_id=s["koutei_group_step_id"],
                            vals={k: s[k] for k in ("step_no", "koutei_id", "step_shubetsu_kbn", "shikyuu_keitai_kbn")},
                            labels={"koutei_id": f"{s['koutei_cd']}　{s['koutei_mei']}",
                                    "step_shubetsu_kbn": label("STEP_SHUBETSU_KBN", s["step_shubetsu_kbn"]),
                                    "shikyuu_keitai_kbn": label("SHIKYUU_KEITAI_KBN", s["shikyuu_keitai_kbn"]) or ""})
            return
        last = g["steps"][-1] if g["steps"] else None

        async def save(v):
            return await kousei.step_tsuika(self.db, self.u["user_cd"], v)

        self.start_form("工程を足す", "M_KOUTEI_GROUP_STEP", fields,
                        vals={"step_no": (last["step_no"] + 10) if last else 10, "step_shubetsu_kbn": "INHOUSE"},
                        labels={"step_shubetsu_kbn": label("STEP_SHUBETSU_KBN", "INHOUSE")},
                        fixed={"koutei_group_id": g["koutei_group_id"]}, save=save, done="工程を足しました",
                        select=lambda r: ("gs", r["id"]))

    def f_koutei(self, g: dict, s: dict | None = None):
        kbn = {"col": "koutei_kbn", "jp": "工程区分", "kind": "choice", "required": True,
               "items": _code_items("M_KOUTEI", "koutei_kbn")}
        if s:
            self.start_form("工程の名前・区分（全製品に共通）", "M_KOUTEI",
                            [{"col": "koutei_mei", "jp": "工程名", "kind": "text", "required": True}, kbn],
                            row_id=s["koutei_id"], vals={"koutei_mei": s["koutei_mei"], "koutei_kbn": s["koutei_kbn"]},
                            labels={"koutei_kbn": label("KOUTEI_KBN", s["koutei_kbn"])})
            return
        self.start_form("新しい工程を作る", "M_KOUTEI",
                        [{"col": "koutei_cd", "jp": "工程コード", "kind": "text", "required": True},
                         {"col": "koutei_mei", "jp": "工程名", "kind": "text", "required": True}, kbn],
                        vals={"koutei_kbn": "PROC"}, labels={"koutei_kbn": label("KOUTEI_KBN", "PROC")},
                        fixed={"houjin_id": g["houjin_id"]}, done="工程を作りました。「工程を足す」で選べます")

    def f_gseni(self, g: dict, e: dict | None = None):
        s_items = [{"value": s["koutei_group_step_id"], "label": f"{s['step_no']}　{s['koutei_mei']}"} for s in g["steps"]]
        fields = [
            {"col": "seni_moto_koutei_group_step_id", "jp": "どの工程から", "kind": "choice", "required": True, "items": s_items},
            {"col": "seni_saki_koutei_group_step_id", "jp": "どの工程へ", "kind": "choice", "required": True, "items": s_items},
            {"col": "seni_shubetsu_kbn", "jp": "種別", "kind": "choice", "required": True,
             "items": _code_items("M_KOUTEI_GROUP_SENI", "seni_shubetsu_kbn")}]
        nm = {s["koutei_group_step_id"]: f"{s['step_no']}　{s['koutei_mei']}" for s in g["steps"]}
        if e:
            self.start_form("進み方", "M_KOUTEI_GROUP_SENI", fields, row_id=e["koutei_group_seni_id"],
                            vals={"seni_moto_koutei_group_step_id": e["moto_step_id"],
                                  "seni_saki_koutei_group_step_id": e["saki_step_id"], "seni_shubetsu_kbn": e["seni_shubetsu_kbn"]},
                            labels={"seni_moto_koutei_group_step_id": nm.get(e["moto_step_id"], ""),
                                    "seni_saki_koutei_group_step_id": nm.get(e["saki_step_id"], ""),
                                    "seni_shubetsu_kbn": label("M_KOUTEI_GROUP_SENI.SENI_SHUBETSU_KBN", e["seni_shubetsu_kbn"])})
            return
        self.start_form("進み方を足す", "M_KOUTEI_GROUP_SENI", fields, vals={"seni_shubetsu_kbn": "NORMAL"},
                        labels={"seni_shubetsu_kbn": label("M_KOUTEI_GROUP_SENI.SENI_SHUBETSU_KBN", "NORMAL")},
                        fixed={"koutei_group_id": g["koutei_group_id"]}, done="進み方を足しました",
                        select=lambda r: ("ge", r["id"]))

    # ------------------------------------------------------------------ 版
    async def han_shinki(self, table: str, row_id: int):
        def after(r):
            if table == "M_SEIHIN_BOP":
                self.bop_id, self.sel = r["id"], ("bop",)
            else:
                self.group_id, self.gsel = r["id"], ("g",)

        await self.run(lambda: hoshu.han_shinki(self.db, self.u["user_cd"], table, row_id),
                       "新しい版（作成中）を作りました。直してから承認してください", after=after)

    def han_shounin(self, table: str, row_id: int):
        tsukau = "これからの検査に使われます" if table == "M_KENSA_KIKAKU" else (
            "これからの作業に使われます" if table == "M_SAGYOU_HYOUJUN" else "これから発行する現品票に使われます")

        def done(r):
            kyuu = r.get("kyuuhan_shiji") or []   # 廃止した版の未完了の製造指示（旧版のまま作り切れる。DESIGN_NOTES 219）
            return f"承認しました。{tsukau}" + (f"（旧版の未完了の製造指示 {len(kyuu)} 件）" if kyuu else "")

        async def go():
            await self.run(lambda: hoshu.han_shounin(self.db, self.u["user_cd"], table, row_id), done)

        C.confirm_dialog(self.ctx, "承認", "この版を承認します。承認すると直せなくなり、前の承認済の版は廃止になります。", go,
                         ok_text="承認する")

    # ------------------------------------------------------------------ 描画
    def draw(self):
        idx = [k for k, _ in VIEWS].index(self.view)
        counts = [len({b["hinmoku_id"] for b in self.bops}), None, None]
        self.tabs_box.content = C.tabs([(n, counts[i]) for i, (_, n) in enumerate(VIEWS)], idx, self.set_view)
        {"ichiran": self.v_ichiran, "seihin": self.v_seihin, "group": self.v_group}[self.view]()
        box = self.parts[self.view]["box"]
        if self.body_box.content is not box:
            self.body_box.content = box
        try:
            self.root.update()
        except Exception:  # noqa: BLE001
            pass

    def fill(self, top: ft.Control | None, rows: list, right: ft.Control | None = None):
        """今のタブの枠に中身を入れる（上の行・送れる一覧・右の欄）。"""
        p = self.parts[self.view]
        p["top"].content = top
        p["list"].controls = rows
        if "right" in p:
            p["right"].content = right

    def tree_row(self, key: tuple, level: int, icon, title, *, sub: str | None = None, trailing=None,
                 badges: list | None = None, bold: bool = False, icon_color: str | None = None, chevron: bool | None = None,
                 on_chevron=None, color: str | None = None) -> ft.Control:
        """木の1行。選ぶと右に中身が出る。chevron＝True（開いている）／False（畳んでいる）／None（子なし）。
        色の既定は呼んだ時点のテーマ（既定引数にテーマの色を入れると切り替えても古い色になる）。"""
        icon_color = icon_color or T.SUB
        color = color or T.TEXT
        cur = self.gsel if self.view == "group" else self.sel
        sel = key == cur
        lead: list[ft.Control] = []
        if chevron is not None:
            lead.append(ft.Container(ft.Icon(ft.Icons.EXPAND_MORE if chevron else ft.Icons.CHEVRON_RIGHT, size=22, color=T.SUB),
                                     width=30, height=36, alignment=ft.Alignment.CENTER, on_click=on_chevron, ink=True,
                                     border_radius=T.RADIUS))
        elif level:
            lead.append(ft.Container(width=30))
        if icon:
            lead.append(ft.Icon(icon, size=20, color=T.PRIMARY if sel else icon_color))
        main: list[ft.Control] = [ft.Row([C.txt(title, T.FS_BODY, bold=bold or sel, color=color, expand=True)]
                                         + list(badges or []), spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER)]
        if sub:
            main.append(C.txt(sub, T.FS_SMALL, color=T.SUB))
        # 行の高さの下限（1行だけの行も 44 以上にする）は、高さだけの空の部品で持たせる
        row = [ft.Container(width=0, height=34)] + lead + [ft.Column(main, spacing=0, tight=True, expand=True)]
        if trailing is not None:
            row.append(trailing if isinstance(trailing, ft.Control) else C.txt(trailing, T.FS_SUB, color=T.SUB, no_wrap=True))
        return ft.Container(ft.Row(row, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                            padding=ft.Padding.only(left=6 + level * INDENT - (4 if sel else 0), right=8, top=5, bottom=5),
                            border=ft.Border.only(bottom=ft.BorderSide(1, T.LINE),
                                                  left=ft.BorderSide(4, T.PRIMARY) if sel else None),
                            bgcolor=T.SELECTED_BG if sel else None,
                            on_click=lambda e, k=key: self.pick(k), ink=True, key="n_" + "_".join(str(x) for x in key))

    # ---------------- 一覧
    def v_ichiran(self):
        houjins = sorted({b["houjin_cd"] for b in self.bops})
        ken = self.kensaku.lower()

        def hit(b: dict) -> bool:
            if self.houjin and b["houjin_cd"] != self.houjin:
                return False
            if not self.haishi and b["joutai_kbn"] == "OBSOLETE":
                return False
            return not ken or ken in self.bop_text(b)

        rows = [b for b in self.bops if hit(b)]

        async def on_search(v):
            self.kensaku = v.strip()
            self.draw()
            self.ctx.log("kousei-kensaku", {"q": self.kensaku, "kensuu": len([b for b in self.bops if hit(b)])})

        def set_houjin(h):
            self.houjin = h
            self.draw()

        def toggle_haishi():
            self.haishi = not self.haishi
            self.draw()

        def all_open(on: bool):
            self.hiraki = {b["seihin_bop_id"] for b in rows} if on else set()
            self.draw()

        fb = lambda t, on, sel, key: C.button(t, on, selected=sel, height=46, key=key)  # noqa: E731
        if C.is_fiori():
            # List report：上に検索と法人の絞り込み（フィルターの帯）、表の上に「製品BOP（件数）」と表に効く操作
            bar = ft.Column([
                ft.Row([C.text_input(self.kensaku, hint="検索（製品・品目・工程・装置型式）", on_submit=on_search,
                                     expand=True, key="ks_kensaku")], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Row([fb("すべての法人", lambda: set_houjin(None), self.houjin is None, "ks_h_all")]
                       + [fb(f"法人{h}", lambda hh=h: set_houjin(hh), self.houjin == h, f"ks_h_{h}") for h in houjins]
                       + [ft.Container(expand=True), fb("廃止の版も出す", toggle_haishi, self.haishi, "ks_haishi")],
                       spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                C.list_toolbar("製品BOP", len(rows), actions=[
                    C.button("すべて開く", lambda: all_open(True), kind="text", width=130, height=46, key="ks_open"),
                    C.button("すべて畳む", lambda: all_open(False), kind="text", width=130, height=46, key="ks_close")]
                    + ([C.primary_button("新規", self.shinki_bop, width=110, height=46, icon=ft.Icons.ADD, key="ks_shinki")]
                       if self.can_edit else []))], spacing=12)
        else:
            bar = None
        bar = bar or ft.Column([
            ft.Row([C.text_input(self.kensaku, hint="検索（製品・品目・工程・装置型式）", on_submit=on_search, expand=True,
                                 key="ks_kensaku"),
                    C.outline_button("すべて開く", lambda: all_open(True), width=130, height=46, key="ks_open"),
                    C.outline_button("すべて畳む", lambda: all_open(False), width=130, height=46, key="ks_close")]
                   + ([C.primary_button("新規", self.shinki_bop, width=110, height=46, icon=ft.Icons.ADD, key="ks_shinki")]
                      if self.can_edit else []), spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Row([fb("すべての法人", lambda: set_houjin(None), self.houjin is None, "ks_h_all")]
                   + [fb(f"法人{h}", lambda hh=h: set_houjin(hh), self.houjin == h, f"ks_h_{h}") for h in houjins]
                   + [ft.Container(expand=True),
                      fb("廃止の版も出す", toggle_haishi, self.haishi, "ks_haishi")], spacing=8)], spacing=8)
        body: list[ft.Control] = []
        for b in rows:
            opened = b["seihin_bop_id"] in (self.hiraki or set())
            body.append(self.ichiran_seihin(b, opened))
            if not opened:
                continue
            self.ichiran_usages(b, body)
            for m in kousei.moto_bop(self.bops, b):   # 元になる中間品の製品BOP（遡り）
                mb = m["bop"]
                body.append(ft.Container(
                    ft.Row([ft.Icon(ft.Icons.SUBDIRECTORY_ARROW_RIGHT, size=20, color=T.PRIMARY),
                            C.badge("元の中間品", "primary"), C.txt(_hin(mb), T.FS_BODY, bold=True),
                            C.txt(mb["hinmoku_mei"], T.FS_BODY),
                            C.txt(_moto_sub(m, self.bops), T.FS_SMALL, color=T.SUB, expand=True),
                            C.button("構成を開く", lambda i=mb["seihin_bop_id"]: self.open_bop(i), kind="text", height=40,
                                     width=120, key=f"ks_moto_{b['seihin_bop_id']}_{mb['seihin_bop_id']}")],
                           spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    padding=ft.Padding.only(left=6 + INDENT * (m["dan"] - 1), right=4, top=6, bottom=6),
                    bgcolor=T.SELECTED_BG, border=T.border_bottom()))
                self.ichiran_usages(mb, body)
        if not rows:
            body.append(C.empty_state("当てはまる製品がありません"))
        self.fill(bar, body)

    def ichiran_usages(self, b: dict, body: list):
        """一覧：製品BOP の工程グループと工程の行（流れる順の逆）。"""
        multi = len(b["shiyou_kasho"]) > 1
        for u in _gyaku(b["shiyou_kasho"]):
            body.append(ft.Container(
                ft.Row([ft.Icon(ft.Icons.LAYERS_OUTLINED, size=18, color=T.SUB),
                        C.txt(f"{u['shiyou_jun']}　{u['koutei_group_mei']}", T.FS_BODY, bold=True),
                        C.txt(f"{u['koutei_group_cd']} 版{u['koutei_group_han']}　{u['kitei_jisshi_kyoten_cd']} "
                              f"{u['kitei_jisshi_kyoten_mei']}" + (f"　標準LT {C.fmt_qty(u['hyoujun_lt'])}日"
                                                                   if u["hyoujun_lt"] is not None else "")
                              + (f"　{_tsugi(u)}" if multi else ""),
                              T.FS_SMALL, color=T.SUB, expand=True)], spacing=8,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding.only(left=10 + INDENT, right=10, top=8, bottom=8), border=T.border_bottom()))
            for s in _gyaku(u["steps"]):
                body.append(self.ichiran_step(u, s))

    @staticmethod
    def bop_text(b: dict) -> str:
        parts = [b["itm_cd"], b["sub1"] or "", b["hinmoku_mei"] or ""]
        for u in b["shiyou_kasho"]:
            parts += [u["koutei_group_cd"], u["koutei_group_mei"] or ""]
            for s in u["steps"]:
                parts += [s["koutei_cd"], s["koutei_mei"] or ""]
                for w in s["tounyuu"] + s["sanshutsu"]:
                    parts += [w["itm_cd"], w["sub1"] or "", w["hinmoku_mei"] or ""]
                for k in s["souchi_katashiki"]:
                    parts += [k["souchi_katashiki_cd"], k["souchi_katashiki_mei"] or ""] + [x["souchi_cd"] for x in k["souchi"]]
        return " ".join(parts).lower()

    def ichiran_seihin(self, b: dict, opened: bool) -> ft.Control:
        bid = b["seihin_bop_id"]

        def toggle(e=None):
            self.hiraki = (self.hiraki or set()) ^ {bid}
            self.draw()

        n_step = sum(len(u["steps"]) for u in b["shiyou_kasho"])
        n_buzai = len([x for x in kousei.buzai_hyou(b) if x["shurui"] == "BUZAI"])
        warn = [C.badge(f"見直す点 {len(b['kakunin'])}", "warn")] if b["kakunin"] and b["joutai_kbn"] != "OBSOLETE" else []
        return ft.Container(
            ft.Row([ft.Icon(ft.Icons.EXPAND_MORE if opened else ft.Icons.CHEVRON_RIGHT, size=24, color=T.SUB),
                    C.txt(_hin(b), T.FS_BODY + 1, bold=True), C.txt(b["hinmoku_mei"], T.FS_BODY),
                    C.badge(f"版{b['han']}", "neutral"), _joutai(b["joutai_kbn"])] + warn
                   + [C.txt(f"法人{b['houjin_cd']}　工程グループ {len(b['shiyou_kasho'])}・工程 {n_step}・部材 {n_buzai}",
                            T.FS_SMALL, color=T.SUB, expand=True, align=ft.TextAlign.END),
                      C.button("構成を開く", lambda: self.open_bop(bid), kind="text", height=40, width=120,
                               key=f"ks_open_{bid}")],
                   spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding.only(left=6, right=4, top=6, bottom=6), bgcolor=T.PANEL_BG, border=T.border_bottom(T.LINE_STRONG),
            on_click=toggle, ink=True, key=f"ks_bop_{bid}")

    def ichiran_step(self, u: dict, s: dict) -> ft.Control:
        ins = [(f"{_hin(w)} {w['hinmoku_mei']}　{C.fmt_qty(w['kousei_suuryou'])} {w['kijun_tani']}", w["shuzai"],
                T.TEXT if w["shuzai"] else T.SUB) for w in s["tounyuu"]]
        outs: list = []
        for w in s["sanshutsu"]:
            r = w["sanshutsu_hiritsu"]
            outs.append((f"{_hin(w)} {w['hinmoku_mei']}" + (f"　比率 {C.fmt_qty(r)}" if r is not None and r != 1 else "")
                         + f"　{w['kijun_tani']}", True))
        h = _henka_text(s["henka"])
        if h:
            outs.append(ft.Row([C.badge(h[0], h[1])], tight=True))
        kat = [f"{k['souchi_katashiki_cd']} {k['souchi_katashiki_mei'] or ''}（{len(k['souchi'])}台）" for k in s["souchi_katashiki"]]
        hy = [f"{_hin(x)} 版{x['han']}" + (f"・{C.fmt_qty(x['hyoujun_jikan_fun'])}分" if x["hyoujun_jikan_fun"] is not None else "")
              + ("" if x["joutai_kbn"] == "APPROVED" else f"（{label('HAN_JOUTAI_KBN', x['joutai_kbn'])}）")
              for x in s["sagyou_hyoujun"]]
        sub = f"{label('STEP_SHUBETSU_KBN', s['step_shubetsu_kbn'])}・{s['jisshi_kyoten_cd']}" + ("（上書き）" if s["uwagaki"] else "")
        first = ft.Container(ft.Column([C.txt(f"{s['step_no']}　{s['koutei_mei']}", T.FS_BODY, bold=True),
                                        C.txt(sub, T.FS_SMALL, color=T.SUB)], spacing=0, tight=True),
                             padding=ft.Padding.only(left=INDENT * 2))
        cells = [first, _lines(outs), _lines(ins), _lines(kat), _lines(hy)]
        return ft.Container(ft.Row([ft.Container(c, expand=w) for c, (_n, w) in zip(cells, ICHIRAN_COLS)], spacing=12,
                                   vertical_alignment=ft.CrossAxisAlignment.START),
                            padding=ft.Padding.symmetric(horizontal=10, vertical=8), border=T.border_bottom())

    def shinki_bop(self):
        self.view = "seihin"
        self.f_bop_shinki()

    # ---------------- 製品の構成
    def choose_seihin(self):
        items = [{"value": b["seihin_bop_id"], "label": f"{_hin(b)}　{b['hinmoku_mei']}",
                  "sub": f"法人{b['houjin_cd']}　版{b['han']}　{label('HAN_JOUTAI_KBN', b['joutai_kbn'])}"} for b in self.bops]
        C.choice_dialog(self.ctx, "製品BOP を選ぶ", items, self.open_bop, height=460)

    def v_seihin(self):
        b = self.bop
        if not b:
            self.fill(None, [C.empty_state("製品BOP がありません")]
                      + ([C.primary_button("新しい製品BOP を作る", self.f_bop_shinki, key="kb_shinki")]
                         if self.can_edit and not self.form else []), self.panel(lambda: ft.Column([])))
            return
        self.nodes = {("bop",): {"kind": "bop"}}

        def set_sub(v):
            self.sub = v
            self.draw()

        top = ft.Row([C.button(f"{_hin(b)}　{b['hinmoku_mei']}", self.choose_seihin, height=T.BTN_H, expand=True,
                               icon=ft.Icons.UNFOLD_MORE, sub=f"版{b['han']}　{label('HAN_JOUTAI_KBN', b['joutai_kbn'])}",
                               key="kb_seihin"),
                      C.button("工程の流れ", lambda: set_sub("nagare"), selected=self.sub == "nagare", width=124, key="kb_nagare"),
                      C.button("部材表", lambda: set_sub("buzai"), selected=self.sub == "buzai", width=96, key="kb_buzai")],
                     spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        tree = self.seihin_tree(b)      # 部材表のときも、右の欄が行を引けるよう木は作る
        if self.sel not in self.nodes:
            self.sel = ("bop",)
            tree = self.seihin_tree(b)
        self.fill(top, [self.buzai_table(b)] if self.sub == "buzai" else tree, self.panel(self.p_seihin))

    def seihin_tree(self, b: dict) -> list[ft.Control]:
        rows: list[ft.Control] = [self.tree_row(("bop",), 0, ft.Icons.INVENTORY_2_OUTLINED, f"{_hin(b)}　{b['hinmoku_mei']}",
                                                bold=True, badges=[C.badge(f"版{b['han']}", "neutral"), _joutai(b["joutai_kbn"])],
                                                sub=f"法人{b['houjin_cd']}　適用開始 {b['tekiyou_kaishi_bi'] or '—'}")]
        self.usage_rows(b, rows)
        self.seni_rows(b, rows)
        motos = kousei.moto_bop(self.bops, b)
        if motos:
            rows.append(ft.Container(C.txt("元になる中間品（遡り）", T.FS_SMALL, color=T.SUB, bold=True),
                                     padding=ft.Padding.only(left=6, top=18, bottom=4)))
        for m in motos:
            mb = m["bop"]
            key = ("mb", mb["seihin_bop_id"])
            self.nodes[key] = {"kind": "mb", "m": m, "moto": mb}
            rows.append(self.tree_row(key, 0, ft.Icons.SUBDIRECTORY_ARROW_RIGHT, f"{_hin(mb)}　{mb['hinmoku_mei']}", bold=True,
                                      icon_color=T.PRIMARY, badges=[C.badge("元の中間品", "primary")],
                                      sub=_moto_sub(m, self.bops),
                                      trailing=C.button("構成を開く", lambda i=mb["seihin_bop_id"]: self.open_bop(i),
                                                        kind="text", height=40, width=120,
                                                        key=f"kb_moto_{mb['seihin_bop_id']}")))
            self.usage_rows(mb, rows, moto=mb)
        return rows

    def usage_rows(self, b: dict, rows: list, moto: dict | None = None):
        """製品の構成の木：工程グループ（使用箇所）と、その中の工程・品目などの行。moto＝元になる中間品の製品BOP の行
        （右の欄はその製品BOP の中身を出す）。"""
        ex = {"moto": moto} if moto else {}
        multi = len(b["shiyou_kasho"]) > 1
        for u in _gyaku(b["shiyou_kasho"]):
            uid = u["bop_shiyou_kasho_id"]
            ukey = ("u", uid)
            self.nodes[ukey] = {"kind": "u", "u": u, **ex}
            opened = uid not in self.tojita

            def toggle(e, i=uid):
                self.tojita ^= {i}
                self.draw()

            rows.append(self.tree_row(ukey, 1, ft.Icons.LAYERS_OUTLINED, f"{u['shiyou_jun']}　{u['koutei_group_mei']}", bold=True,
                                      sub=f"{u['koutei_group_cd']} 版{u['koutei_group_han']}　{u['kitei_jisshi_kyoten_cd']} "
                                          f"{u['kitei_jisshi_kyoten_mei']}"
                                          + (f"　標準LT {C.fmt_qty(u['hyoujun_lt'])}日" if u["hyoujun_lt"] is not None else "")
                                          + (f"　{_tsugi(u)}" if multi else ""),
                                      chevron=opened, on_chevron=toggle, trailing=f"工程 {len(u['steps'])}"))
            if not opened:
                # 畳んでいても、右の欄が中の行を引けるよう登録だけはする
                self.seihin_steps(b, u, [], moto=moto)
                continue
            self.seihin_steps(b, u, rows, moto=moto)

    def seni_rows(self, b: dict, rows: list):
        """製品の構成の木：工程グループの間の進み方。"""
        if b["seni"] or b["shiyou_kasho"]:
            rows.append(ft.Container(C.txt("工程グループの間の進み方", T.FS_SMALL, color=T.SUB, bold=True),
                                     padding=ft.Padding.only(left=6 + INDENT, top=14, bottom=4)))
        for r in b["seni"]:
            key = ("seni", r["bop_seni_id"])
            self.nodes[key] = {"kind": "seni", "r": r}
            rework = r["seni_shubetsu_kbn"] == "REWORK"
            rows.append(self.tree_row(key, 1, ft.Icons.REPLAY if rework else ft.Icons.ARROW_FORWARD,
                                      f"{r['moto_shiyou_jun']} {r['moto_koutei_group_mei']} → {r['saki_shiyou_jun']} "
                                      f"{r['saki_koutei_group_mei']}"
                                      + (f"（{r['saki_step_no']} {r['saki_koutei_mei']} へ）" if r["saki_step_id"] else ""),
                                      icon_color=T.ORANGE if rework else T.SUB,
                                      badges=[C.badge(label("M_BOP_SENI.SENI_SHUBETSU_KBN", r["seni_shubetsu_kbn"]),
                                                      "warn" if rework else "neutral")]))
        if b["shiyou_kasho"] and not b["seni"]:
            rows.append(ft.Container(C.txt("進み方はありません（工程グループが1つ）" if len(b["shiyou_kasho"]) == 1
                                           else "進み方がまだありません", T.FS_SUB, color=T.FAINT),
                                     padding=ft.Padding.only(left=6 + INDENT, top=4, bottom=8)))

    def seihin_steps(self, b: dict, u: dict, rows: list, moto: dict | None = None):
        uid = u["bop_shiyou_kasho_id"]
        ex = {"moto": moto} if moto else {}
        for s in _gyaku(u["steps"]):
            sid = s["koutei_group_step_id"]
            skey = ("s", uid, sid)
            self.nodes[skey] = {"kind": "s", "u": u, "s": s, **ex}
            badges = []
            if s["step_shubetsu_kbn"] != "INHOUSE":
                badges.append(C.badge(label("STEP_SHUBETSU_KBN", s["step_shubetsu_kbn"]), "warn"))
            h = _henka_text(s["henka"])
            if h:
                badges.append(C.badge(h[0], h[1]))
            rows.append(self.tree_row(skey, 2, ft.Icons.SETTINGS_OUTLINED, f"{s['step_no']}　{s['koutei_mei']}", bold=True,
                                      badges=badges,
                                      sub=f"{s['jisshi_kyoten_cd']} {s['jisshi_kyoten_mei']}" + ("（この工程だけ別の拠点）"
                                                                                                 if s["uwagaki"] else "")))
            for w in s["sanshutsu"]:
                key = ("w", w["bop_hinmoku_wariate_id"])
                self.nodes[key] = {"kind": "w", "u": u, "s": s, "w": w, "io": "OUT", **ex}
                r = w["sanshutsu_hiritsu"]
                rows.append(self.tree_row(key, 3, ft.Icons.LOGOUT, f"{_hin(w)}　{w['hinmoku_mei']}", icon_color=T.GREEN,
                                          badges=[C.badge("産出", "ok")],
                                          trailing=(f"比率 {C.fmt_qty(r)}　" if r is not None and r != 1 else "") + w["kijun_tani"]))
            for w in s["tounyuu"]:
                key = ("w", w["bop_hinmoku_wariate_id"])
                self.nodes[key] = {"kind": "w", "u": u, "s": s, "w": w, "io": "IN", **ex}
                rows.append(self.tree_row(key, 3, ft.Icons.LOGIN, f"{_hin(w)}　{w['hinmoku_mei']}",
                                          icon_color=T.PRIMARY if w["shuzai"] else T.SUB,
                                          badges=[C.badge("投入" if w["shuzai"] else "部材", "primary" if w["shuzai"] else "neutral")],
                                          trailing=f"{C.fmt_qty(w['kousei_suuryou'])} {w['kijun_tani']}"))
            for k in s["souchi_katashiki"]:
                key = ("kt", uid, sid, k["koutei_souchi_katashiki_id"])
                self.nodes[key] = {"kind": "kt", "u": u, "s": s, "k": k, **ex}
                rows.append(self.tree_row(key, 3, ft.Icons.PRECISION_MANUFACTURING_OUTLINED,
                                          f"{k['souchi_katashiki_cd']}　{k['souchi_katashiki_mei'] or ''}",
                                          badges=[C.badge("装置", "neutral")], trailing=f"{len(k['souchi'])}台"))
            for x in s["sagyou_hyoujun"]:
                key = ("hy", uid, sid, x["sagyou_hyoujun_id"])
                self.nodes[key] = {"kind": "hy", "u": u, "s": s, "h": x, **ex}
                rows.append(self.tree_row(key, 3, ft.Icons.DESCRIPTION_OUTLINED, f"作業標準　{_hin(x)}",
                                          badges=[C.badge(f"版{x['han']} {label('HAN_JOUTAI_KBN', x['joutai_kbn'])}",
                                                          JOUTAI_BADGE.get(x["joutai_kbn"], "neutral"))],
                                          trailing=(f"{C.fmt_qty(x['hyoujun_jikan_fun'])}分・" if x["hyoujun_jikan_fun"] is not None
                                                    else "") + f"手順 {len(x['tejun'])}"))
            for x in s["kensa_kikaku"]:
                key = ("ke", uid, sid, x["kensa_kikaku_id"])
                self.nodes[key] = {"kind": "ke", "u": u, "s": s, "x": x, **ex}
                rows.append(self.tree_row(key, 3, ft.Icons.FACT_CHECK_OUTLINED, f"検査規格　{_hin(x)}",
                                          badges=[C.badge(f"版{x['han']} {label('HAN_JOUTAI_KBN', x['joutai_kbn'])}",
                                                          JOUTAI_BADGE.get(x["joutai_kbn"], "neutral"))],
                                          trailing=f"項目 {x['koumoku_suu']}"))

    def buzai_table(self, b: dict) -> ft.Control:
        """部材表。元になる中間品の製品BOP があれば、その部材表も下に続ける（遡り）。"""
        motos = kousei.moto_bop(self.bops, b)
        if not motos:
            return self.buzai_one(b)
        out: list[ft.Control] = [self.buzai_one(b)]
        for m in motos:
            mb = m["bop"]
            out.append(ft.Container(ft.Row([ft.Icon(ft.Icons.SUBDIRECTORY_ARROW_RIGHT, size=20, color=T.PRIMARY),
                                             C.badge("元の中間品", "primary"),
                                             C.txt(f"{_hin(mb)}　{mb['hinmoku_mei']}", T.FS_BODY, bold=True),
                                             C.txt(_moto_sub(m, self.bops), T.FS_SMALL, color=T.SUB, expand=True)],
                                            spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                                    padding=ft.Padding.only(top=14, bottom=2)))
            out.append(self.buzai_one(mb))
        return ft.Column(out, spacing=8)

    def buzai_one(self, b: dict) -> ft.Control:
        mei = {"BUZAI": ("部材", "neutral"), "SHUZAI": ("投入品", "primary"), "SANSHUTSU": ("産出品", "ok")}
        t = C.Table([("種類", 96), ("品目", 4), ("投入する工程・数量", 5), ("産出する工程", 4)], scroll=False)
        rows = []
        for x in kousei.buzai_hyou(b):
            rows.append([ft.Row([C.badge(*mei[x["shurui"]])], tight=True),
                         ft.Column([C.txt(_hin(x), T.FS_BODY, bold=True),
                                    C.txt(f"{x['hinmoku_mei']}　{x['kijun_tani']}", T.FS_SMALL, color=T.SUB)], spacing=0, tight=True),
                         _lines([f"{i['basho']}　{C.fmt_qty(i['kousei_suuryou'])} {x['kijun_tani']}" for i in x["tounyuu"]]),
                         _lines([o["basho"] + (f"　比率 {C.fmt_qty(o['sanshutsu_hiritsu'])}"
                                               if o["sanshutsu_hiritsu"] is not None and o["sanshutsu_hiritsu"] != 1 else "")
                                 for o in x["sanshutsu"]])])
        t.set_rows(rows, empty_text="品目の割当がありません")
        return t.control

    # ---------------- 右の欄
    def panel(self, detail) -> ft.Control:
        if self.form:
            return self.form_panel()
        body = detail()
        if self.err and not C.is_fiori():   # SAP Fiori風は _panel が本文の中に出す
            body.controls.append(C.error_to_panel(self.err))
        return body

    def form_panel(self) -> ft.Control:
        f = self.form
        ctrls: list[ft.Control] = []
        focus = True
        for fd in f["fields"]:
            col = fd["col"]
            lab = fd["jp"] + ("＊" if fd.get("required") else "")
            v = f["vals"].get(col, "")
            if fd["kind"] == "choice":
                ctl = C.button(f["labels"].get(col) or (v if v else "選ぶ"), (lambda x=fd: self.form_choose(x)),
                               selected=bool(v), height=48, key=f"f_{col}")
            elif fd["kind"] == "multi":
                ctl = ft.TextField(value=v, multiline=True, min_lines=2, max_lines=6, text_size=T.FS_BODY,
                                   border_color=T.LINE_STRONG, focused_border_color=T.PRIMARY, border_radius=T.RADIUS,
                                   bgcolor=T.SURFACE, content_padding=ft.Padding.symmetric(horizontal=12, vertical=12),
                                   key=f"f_{col}",
                                   on_change=lambda e, c=col: f["vals"].__setitem__(c, e.control.value or ""))
            else:
                num = fd["kind"] in ("int", "num")
                ctl = C.text_input(v, hint={"date": "YYYY-MM-DD", "num": "数", "int": "整数"}.get(fd["kind"], ""),
                                   size=T.FS_BODY, key=f"f_{col}", autofocus=focus and not v,
                                   keyboard=ft.KeyboardType.NUMBER if num else ft.KeyboardType.TEXT,
                                   on_change=lambda val, c=col: f["vals"].__setitem__(c, val))
                focus = False
            ctrls.append(ft.Column([C.txt(lab, T.FS_SMALL, color=T.SUB), ctl], spacing=2, tight=True))
        if C.is_fiori():
            # Object page（編集中）：見出し・項目のセクション・フッター（削除｜やめる・保存）
            body: list[ft.Control] = [C.obj_section("項目", ft.Column(ctrls, spacing=10, tight=True))]
            if self.err:
                body.insert(0, C.error_to_panel(self.err))
            acts: list[ft.Control] = []
            if f["sakujo"]:
                tb, rid, mei = f["sakujo"]
                acts.append(C.button("削除", lambda: self.ask_sakujo(tb, rid, mei, select=self.gsel if self.view == "group"
                                                                   else self.sel), kind="danger", key="f_sakujo"))
            acts += [C.outline_button("やめる", self.form_yameru, width=110, key="f_yameru"),
                     C.primary_button("保存", self.form_hozon, height=T.BTN_H, width=120, key="f_hozon")]
            return C.column_page(ft.Column(body, spacing=16, tight=True),
                                 header=C.object_header(f["title"], tags=[C.badge("編集中", "primary")]),
                                 footer=C.footer_bar(acts))
        foot: list[ft.Control] = []
        if self.err:
            foot.append(C.error_to_panel(self.err))
        foot.append(ft.Row([C.outline_button("やめる", self.form_yameru, width=110, key="f_yameru"),
                            C.primary_button("保存", self.form_hozon, height=T.BTN_H, expand=True, key="f_hozon")], spacing=8))
        if f["sakujo"]:
            tb, rid, mei = f["sakujo"]
            foot.append(C.button("削除", lambda: self.ask_sakujo(tb, rid, mei, select=self.gsel if self.view == "group"
                                                               else self.sel), kind="danger", key="f_sakujo"))
        return ft.Column([C.txt(f["title"], T.FS_H2 - 2, bold=True),
                          ft.Column(ctrls, spacing=10, scroll=ft.ScrollMode.AUTO, expand=True)] + foot, spacing=10)

    def _panel(self, title: str, sub: str | None, kvs: list, btns: list, extra: list | None = None) -> ft.Column:
        if C.is_fiori():
            # Object page：見出し（題・補足）、セクション「詳細」（項目）と続き（extra）、下に操作の欄
            body: list[ft.Control] = []
            if kvs:
                body.append(C.obj_section("詳細", ft.Column(kvs, spacing=8, tight=True)))
            body += list(extra or [])
            if self.err:
                body.append(C.error_to_panel(self.err))
            return C.column_page(ft.Column(body, spacing=16, tight=True), header=C.object_header(title, sub=sub),
                                 footer=C.footer_bar(btns, layout="stack") if btns else None)
        head: list[ft.Control] = [C.txt(title, T.FS_H2 - 2, bold=True)]
        if sub:
            head.append(C.txt(sub, T.FS_SMALL, color=T.SUB))
        return ft.Column([ft.Column(head, spacing=0, tight=True),
                          ft.Column(kvs + (extra or []), spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)] + btns, spacing=10)

    def _kotei(self, what: str, table: str, row_id: int, joutai: str) -> list[ft.Control]:
        """承認済・廃止の版の右の欄：直せない理由と「新しい版」。"""
        out: list[ft.Control] = [C.status_line(f"{label('HAN_JOUTAI_KBN', joutai)}の版は直せません", "info", size=T.FS_SUB)]
        if self.can_edit:
            out.append(C.primary_button("新しい版を作って直す", lambda: self.han_shinki(table, row_id), height=T.BTN_H,
                                        key="kb_han"))
        return out

    def p_seihin(self) -> ft.Column:
        n = self.nodes.get(self.sel) or {"kind": "bop"}
        b = n.get("moto") or self.bop   # 元になる中間品の行なら、その製品BOP の中身を出す
        kind = n["kind"]
        if kind == "mb":
            m = n["m"]
            mb = m["bop"]
            return self._panel(f"{_hin(mb)}　{mb['hinmoku_mei']}", "元になる中間品の製品BOP", [
                _kv("版", ft.Row([C.txt(str(mb["han"]), T.FS_BODY, bold=True), _joutai(mb["joutai_kbn"])], spacing=8)),
                _kv("法人", mb["houjin_cd"]), _kv("品目区分", label("HINMOKU_KBN", mb["hinmoku_kbn"])),
                _kv("投入する工程", _moto_sub(m, self.bops).split("　版")[0]),
                _kv("工程グループ", "、".join(f"{u['shiyou_jun']} {u['koutei_group_mei']}" for u in mb["shiyou_kasho"]))],
                [C.primary_button("この製品BOP を開く", lambda: self.open_bop(mb["seihin_bop_id"]), height=T.BTN_H,
                                  icon=ft.Icons.OPEN_IN_NEW, key="kb_moto_open")])
        draft = b["henshuu_ka"] and self.can_edit
        ob = lambda t, fn, **kw: C.outline_button(t, fn, **kw)  # noqa: E731
        if kind == "bop":
            kak = [C.status_line(x, "warn", size=T.FS_SUB) for x in b["kakunin"]] if b["joutai_kbn"] != "OBSOLETE" else []
            btns: list[ft.Control] = []
            if draft:
                btns += [C.primary_button("工程グループを足す", lambda: self.f_usage(b), height=T.BTN_H, icon=ft.Icons.ADD,
                                          key="kb_usage"),
                         ft.Row([ob("進み方を足す", lambda: self.f_seni(b), expand=1, key="kb_seni"),
                                 ob("適用開始日", lambda: self.f_bop_henshuu(b), expand=1, key="kb_bi")], spacing=8),
                         ft.Row([ob("承認", lambda: self.han_shounin("M_SEIHIN_BOP", b["seihin_bop_id"]), expand=1,
                                    key="kb_shounin"),
                                 C.button("この版を削除", lambda: self.ask_sakujo(
                                     "M_SEIHIN_BOP", b["seihin_bop_id"], f"{_hin(b)} 版{b['han']}", ko="工程グループ・品目の割当・進み方"),
                                     kind="danger", expand=1, key="kb_sakujo")], spacing=8)]
            else:
                btns += self._kotei("製品BOP", "M_SEIHIN_BOP", b["seihin_bop_id"], b["joutai_kbn"])
            if self.can_edit:
                btns.append(C.button("新しい製品BOP を作る", self.f_bop_shinki, kind="text", icon=ft.Icons.ADD, key="kb_shinki"))
            hans = [x for x in self.bops if x["hinmoku_id"] == b["hinmoku_id"]]
            others = [ft.Row([C.button(f"版{x['han']} {label('HAN_JOUTAI_KBN', x['joutai_kbn'])}",
                                       (lambda i=x["seihin_bop_id"]: self.open_bop(i)), height=40,
                                       selected=x["seihin_bop_id"] == b["seihin_bop_id"], size=T.FS_SUB,
                                       width=132, key=f"kb_han_{x['han']}") for x in hans], spacing=6,
                              scroll=ft.ScrollMode.AUTO)] if len(hans) > 1 else []
            return self._panel(f"{_hin(b)}　{b['hinmoku_mei']}", "製品BOP（作る順番と、工程ごとの品目）", [
                _kv("版", ft.Row([C.txt(str(b["han"]), T.FS_BODY, bold=True), _joutai(b["joutai_kbn"])], spacing=8)),
                _kv("適用開始日", b["tekiyou_kaishi_bi"]), _kv("法人", b["houjin_cd"]),
                _kv("品目区分", label("HINMOKU_KBN", b["hinmoku_kbn"])), _kv("基準単位", b["kijun_tani"]),
                _kv("工程グループ", f"{len(b['shiyou_kasho'])}　（工程 {sum(len(u['steps']) for u in b['shiyou_kasho'])}）")],
                btns, others + kak)
        u = n.get("u")
        s = n.get("s")
        if kind == "u":
            btns = []
            if draft:
                btns += [C.primary_button("直す", lambda: self.f_usage(b, u), height=T.BTN_H, key="kb_henshuu"),
                         C.button("この工程グループを外す", lambda: self.ask_sakujo(
                             "M_BOP_SHIYOU_KASHO", u["bop_shiyou_kasho_id"], f"{u['shiyou_jun']} {u['koutei_group_mei']}",
                             ko="品目の割当・進み方"), kind="danger", key="kb_sakujo")]
            btns.append(ob("工程グループの中身を開く", lambda: self.open_group(u["koutei_group_id"]), key="kb_group",
                           icon=ft.Icons.OPEN_IN_NEW))
            return self._panel(f"{u['shiyou_jun']}　{u['koutei_group_mei']}", "工程グループ（この製品での使い方）", [
                _kv("順番", str(u["shiyou_jun"])),
                _kv("工程グループ", ft.Row([C.txt(f"{u['koutei_group_cd']} 版{u['koutei_group_han']}", T.FS_BODY),
                                            _joutai(u["koutei_group_joutai_kbn"])], spacing=8)),
                _kv("実施拠点", f"{u['kitei_jisshi_kyoten_cd']} {u['kitei_jisshi_kyoten_mei']}"),
                _kv("標準LT", f"{C.fmt_qty(u['hyoujun_lt'])} 日" if u["hyoujun_lt"] is not None else None),
                _kv("工程", "、".join(f"{x['step_no']} {x['koutei_mei']}" for x in u["steps"]))], btns)
        if kind == "s":
            h = _henka_text(s["henka"])
            btns = []
            if draft:
                btns += [ft.Row([C.primary_button("投入品目を足す", lambda: self.f_wariate(b, u, s, "IN"), height=T.BTN_H,
                                                  expand=1, size=T.FS_BODY, key="kb_in"),
                                 C.primary_button("産出品目を足す", lambda: self.f_wariate(b, u, s, "OUT"), height=T.BTN_H,
                                                  expand=1, size=T.FS_BODY, key="kb_out")], spacing=8),
                         ft.Row([ob("実施拠点を変える", lambda: self.kyoten_uwagaki(u, s), expand=1, key="kb_kyoten")]
                                + ([ob("既定に戻す", lambda: self.kyoten_modosu(s), expand=1, key="kb_kyoten_modosu")]
                                   if s["uwagaki"] else []), spacing=8)]
            if self.can_edit:
                btns.append(ft.Row([ob("装置型式を足す", lambda: self.katashiki_tasu(b["houjin_id"], s), expand=1, key="kb_kt"),
                                    ob("作業標準を足す", lambda: self.f_hyoujun(b, s), expand=1, key="kb_hy")], spacing=8))
            btns.append(C.button("工程グループの中身を開く", lambda: self.open_group(u["koutei_group_id"]), kind="text",
                                 key="kb_group", icon=ft.Icons.OPEN_IN_NEW))
            return self._panel(f"{s['step_no']}　{s['koutei_mei']}", f"工程（{u['shiyou_jun']} {u['koutei_group_mei']} の中）", [
                _kv("工程", f"{s['koutei_cd']}　{label('KOUTEI_KBN', s['koutei_kbn'])}"),
                _kv("種別", label("STEP_SHUBETSU_KBN", s["step_shubetsu_kbn"])
                    + (f"（{label('SHIKYUU_KEITAI_KBN', s['shikyuu_keitai_kbn'])}支給）" if s["shikyuu_keitai_kbn"] else "")),
                _kv("実施拠点", f"{s['jisshi_kyoten_cd']} {s['jisshi_kyoten_mei']}" + ("（この工程だけ別の拠点）" if s["uwagaki"] else "")),
                _kv("投入", f"{len(s['tounyuu'])} 品目"), _kv("産出", f"{len(s['sanshutsu'])} 品目"),
                _kv("変化", ft.Row([C.badge(h[0], h[1])], tight=True) if h else "品目・単位は変わらない"),
                _kv("装置型式", "、".join(k["souchi_katashiki_cd"] for k in s["souchi_katashiki"]) or "使わない"),
                _kv("作業標準", f"{len(s['sagyou_hyoujun'])} 件")], btns)
        if kind == "w":
            w, io = n["w"], n["io"]
            mei = "投入品目" if io == "IN" else "産出品目"
            kvs = [_kv("品目", f"{_hin(w)}　{w['hinmoku_mei']}", bold=True), _kv("品目区分", label("HINMOKU_KBN", w["hinmoku_kbn"])),
                   _kv("基準単位", w["kijun_tani"])]
            if io == "IN":
                kvs += [_kv("構成数量", f"{C.fmt_qty(w['kousei_suuryou'])} {w['kijun_tani']}（投入1あたり）"),
                        _kv("扱い", "投入（この工程に流すロットの品目）" if w["shuzai"] else "部材（現品票をスキャンして使う）")]
            else:
                kvs += [_kv("産出比率", C.fmt_qty(w["sanshutsu_hiritsu"])), _kv("標準歩留", C.fmt_qty(w["hyoujun_budomari"]))]
            extra: list[ft.Control] = [C.txt("単位換算", T.FS_SMALL, color=T.SUB, bold=True)]
            for k in w["tani_kansan"]:
                extra.append(C.list_row(f"1 {k['tani']} ＝ {C.fmt_qty(k['kansan_keisuu'])} {w['kijun_tani']}", height=44,
                                        on_click=(lambda kk=k: self.f_kansan(b, w, kk)) if self.can_edit else None,
                                        trailing=ft.Icon(ft.Icons.EDIT_OUTLINED, size=18, color=T.SUB) if self.can_edit else None,
                                        key=f"kb_kansan_{k['hinmoku_tani_kansan_id']}"))
            if not w["tani_kansan"]:
                extra.append(C.txt("なし（基準単位だけで数える）", T.FS_SUB, color=T.FAINT))
            btns = []
            if draft:
                btns += [C.primary_button("直す", lambda: self.f_wariate(b, u, s, io, w), height=T.BTN_H, key="kb_henshuu"),
                         C.button("この品目を外す", lambda: self.ask_sakujo("M_BOP_HINMOKU_WARIATE", w["bop_hinmoku_wariate_id"],
                                                                          f"{mei} {_hin(w)}", select=("s", u["bop_shiyou_kasho_id"],
                                                                                                    s["koutei_group_step_id"])),
                                  kind="danger", key="kb_sakujo")]
            if self.can_edit:
                btns.append(ob("単位換算を足す", lambda: self.f_kansan(b, w), key="kb_kansan"))
            return self._panel(mei, f"{s['step_no']} {s['koutei_mei']}", kvs, btns, extra)
        if kind == "kt":
            return self.p_katashiki(n["k"], s, ("s", u["bop_shiyou_kasho_id"], s["koutei_group_step_id"]))
        if kind == "hy":
            x = n["h"]
            hy_draft = x["joutai_kbn"] == "DRAFT" and self.can_edit   # 直せるのは作成中の版だけ（DESIGN_NOTES 220）
            extra = [C.txt(f"手順（{len(x['tejun'])}）", T.FS_SMALL, color=T.SUB, bold=True)]
            for t in x["tejun"]:
                extra.append(C.list_row(C.txt(f"{t['tejun_no']}　{t['tejun_naiyou']}", T.FS_SUB), subtitle=t["kanri_point"],
                                        on_click=(lambda tt=t: self.f_tejun(x, tt)) if hy_draft else None, height=44,
                                        key=f"kb_tejun_{t['tejun_no']}"))
            btns = []
            if hy_draft:
                btns += [C.primary_button("手順を足す", lambda: self.f_tejun(x), height=T.BTN_H, icon=ft.Icons.ADD, key="kb_tejun"),
                         ft.Row([ob("直す", lambda: self.f_hyoujun(b, s, x), expand=1, key="kb_henshuu"),
                                 ob("承認", lambda: self.han_shounin("M_SAGYOU_HYOUJUN", x["sagyou_hyoujun_id"]), expand=1,
                                    key="kb_shounin")], spacing=8),
                         C.button("この作業標準を削除", lambda: self.ask_sakujo(
                             "M_SAGYOU_HYOUJUN", x["sagyou_hyoujun_id"], f"作業標準 {_hin(x)} 版{x['han']}", ko="手順",
                             select=("s", u["bop_shiyou_kasho_id"], s["koutei_group_step_id"])), kind="danger", key="kb_sakujo")]
            elif self.can_edit:
                btns += [C.status_line(f"{label('HAN_JOUTAI_KBN', x['joutai_kbn'])}の版は直せません", "info", size=T.FS_SUB),
                         C.primary_button("新しい版を作って直す", lambda: self.hyoujun_han(x), height=T.BTN_H, key="kb_han")]
            return self._panel(f"作業標準　{_hin(x)}", f"{s['koutei_mei']}　{x['hinmoku_mei']}（全製品に共通）", [
                _kv("版", ft.Row([C.txt(str(x["han"]), T.FS_BODY, bold=True), _joutai(x["joutai_kbn"])], spacing=8)),
                _kv("標準作業時間", f"{C.fmt_qty(x['hyoujun_jikan_fun'])} 分" if x["hyoujun_jikan_fun"] is not None else None),
                _kv("注意事項", x["chuui_jikou"]), _kv("作業標準書", x["bunsho_sanshou"])], btns, extra)
        if kind == "ke":
            x = n["x"]
            btns = []
            if self.can_edit and x["joutai_kbn"] == "DRAFT":
                btns.append(C.primary_button("承認", lambda: self.han_shounin("M_KENSA_KIKAKU", x["kensa_kikaku_id"]),
                                             height=T.BTN_H, key="kb_shounin"))
            elif self.can_edit:
                btns.append(ob("新しい版", lambda: self.han_shinki_ko("M_KENSA_KIKAKU", x["kensa_kikaku_id"]), key="kb_han"))
            btns.append(ob("検査項目を見る", lambda: self.ctx.navigate("/master", tab="kensa"), key="kb_kensa",
                           icon=ft.Icons.OPEN_IN_NEW))
            return self._panel(f"検査規格　{_hin(x)}", s["koutei_mei"], [
                _kv("版", ft.Row([C.txt(str(x["han"]), T.FS_BODY, bold=True), _joutai(x["joutai_kbn"])], spacing=8)),
                _kv("抜取方式", x["nukitori_houshiki_kbn"]), _kv("検査項目", f"{x['koumoku_suu']} 項目")], btns)
        if kind == "seni":
            r = n["r"]
            btns = []
            if draft:
                btns += [C.primary_button("直す", lambda: self.f_seni(b, r), height=T.BTN_H, key="kb_henshuu"),
                         C.button("この進み方を削除", lambda: self.ask_sakujo("M_BOP_SENI", r["bop_seni_id"], "進み方"),
                                  kind="danger", key="kb_sakujo")]
            return self._panel("進み方", "工程グループを終えたロットの行き先", [
                _kv("どこから", f"{r['moto_shiyou_jun']} {r['moto_koutei_group_mei']}"),
                _kv("どこへ", f"{r['saki_shiyou_jun']} {r['saki_koutei_group_mei']}"),
                _kv("入る工程", f"{r['saki_step_no']} {r['saki_koutei_mei']}" if r["saki_step_id"] else "最初の工程"),
                _kv("種別", label("M_BOP_SENI.SENI_SHUBETSU_KBN", r["seni_shubetsu_kbn"]))], btns)
        return ft.Column([])

    def p_katashiki(self, k: dict, s: dict, back: tuple) -> ft.Column:
        extra: list[ft.Control] = [C.txt(f"この型式の装置（{len(k['souchi'])}）", T.FS_SMALL, color=T.SUB, bold=True)]
        for d in k["souchi"]:
            run = d["kadou_joutai_kbn"] == "RUN"
            extra.append(C.list_row(C.txt(f"{d['souchi_cd']}　{d['souchi_mei'] or ''}", T.FS_SUB), height=44,
                                    subtitle=f"{d['kyoten_cd']} {d['sagyouku_cd'] or ''}",
                                    trailing=C.badge(label("KADOU_JOUTAI_KBN", d["kadou_joutai_kbn"]), "ok" if run else "warn")))
        btns = []
        if self.can_edit:
            btns.append(C.button("この工程から外す", lambda: self.ask_sakujo(
                "M_KOUTEI_SOUCHI_KATASHIKI", k["koutei_souchi_katashiki_id"], f"{s['koutei_mei']} の装置型式 {k['souchi_katashiki_cd']}",
                select=back), kind="danger", key="kb_sakujo"))
        return self._panel(f"{k['souchi_katashiki_cd']}　{k['souchi_katashiki_mei'] or ''}",
                           f"{s['koutei_mei']} で使える装置型式（全製品に共通）",
                           [_kv("型番", k["kataban"])], btns, extra)

    # ---------------- 工程グループ
    def choose_group(self):
        items = [{"value": g["koutei_group_id"], "label": f"{g['koutei_group_cd']}　{g['koutei_group_mei']}",
                  "sub": f"法人{g['houjin_cd']}　版{g['han']}　{label('HAN_JOUTAI_KBN', g['joutai_kbn'])}"} for g in self.groups]
        C.choice_dialog(self.ctx, "工程グループを選ぶ", items, self.open_group, height=460)

    def v_group(self):
        g = self.grp
        if not g:
            self.fill(None, [C.empty_state("工程グループがありません")]
                      + ([C.primary_button("新しい工程グループを作る", self.f_group_shinki, key="kg_shinki")]
                         if self.can_edit and not self.form else []), self.panel(lambda: ft.Column([])))
            return
        self.nodes = {("g",): {"kind": "g"}}
        top = ft.Row([C.button(f"{g['koutei_group_cd']}　{g['koutei_group_mei']}", self.choose_group, height=T.BTN_H, expand=True,
                               icon=ft.Icons.UNFOLD_MORE, sub=f"版{g['han']}　{label('HAN_JOUTAI_KBN', g['joutai_kbn'])}",
                               key="kg_group")], spacing=8)
        rows: list[ft.Control] = [self.tree_row(("g",), 0, ft.Icons.LAYERS_OUTLINED, f"{g['koutei_group_cd']}　{g['koutei_group_mei']}",
                                                bold=True, badges=[C.badge(f"版{g['han']}", "neutral"), _joutai(g["joutai_kbn"])],
                                                sub=f"法人{g['houjin_cd']}　適用開始 {g['tekiyou_kaishi_bi'] or '—'}")]
        for s in _gyaku(g["steps"]):
            key = ("gs", s["koutei_group_step_id"])
            self.nodes[key] = {"kind": "gs", "s": s}
            badges = [C.badge(label("STEP_SHUBETSU_KBN", s["step_shubetsu_kbn"]), "warn")] if s["step_shubetsu_kbn"] != "INHOUSE" else []
            rows.append(self.tree_row(key, 1, ft.Icons.SETTINGS_OUTLINED, f"{s['step_no']}　{s['koutei_mei']}", bold=True,
                                      badges=badges, sub=f"{s['koutei_cd']}　{label('KOUTEI_KBN', s['koutei_kbn'])}"))
            for k in s["souchi_katashiki"]:
                kk = ("gkt", s["koutei_group_step_id"], k["koutei_souchi_katashiki_id"])
                self.nodes[kk] = {"kind": "gkt", "s": s, "k": k}
                rows.append(self.tree_row(kk, 2, ft.Icons.PRECISION_MANUFACTURING_OUTLINED,
                                          f"{k['souchi_katashiki_cd']}　{k['souchi_katashiki_mei'] or ''}",
                                          badges=[C.badge("装置", "neutral")], trailing=f"{len(k['souchi'])}台"))
        head = lambda t: ft.Container(C.txt(t, T.FS_SMALL, color=T.SUB, bold=True),  # noqa: E731
                                      padding=ft.Padding.only(left=6 + INDENT, top=14, bottom=4))
        rows.append(head("工程の間の進み方"))
        nm = {s["koutei_group_step_id"]: f"{s['step_no']} {s['koutei_mei']}" for s in g["steps"]}
        for e in g["seni"]:
            key = ("ge", e["koutei_group_seni_id"])
            self.nodes[key] = {"kind": "ge", "e": e}
            rows.append(self.tree_row(key, 1, ft.Icons.ARROW_FORWARD, f"{nm.get(e['moto_step_id'])} → {nm.get(e['saki_step_id'])}",
                                      badges=[C.badge(label("M_KOUTEI_GROUP_SENI.SENI_SHUBETSU_KBN", e["seni_shubetsu_kbn"]),
                                                      "neutral")]))
        if not g["seni"]:
            rows.append(ft.Container(C.txt("進み方はありません（工程が1つ）" if len(g["steps"]) <= 1 else "進み方がまだありません",
                                           T.FS_SUB, color=T.FAINT), padding=ft.Padding.only(left=6 + INDENT, top=4, bottom=8)))
        rows.append(head(f"この工程グループを使う製品（{len(g['shiyou_seihin'])}）"))
        for p in g["shiyou_seihin"]:
            key = ("gp", p["seihin_bop_id"])
            self.nodes[key] = {"kind": "gp", "p": p}
            rows.append(self.tree_row(key, 1, ft.Icons.INVENTORY_2_OUTLINED, _hin(p),
                                      badges=[C.badge(f"版{p['han']}", "neutral"), _joutai(p["joutai_kbn"])]))
        if self.gsel not in self.nodes:
            self.gsel = ("g",)
        self.fill(top, rows, self.panel(self.p_group))

    def p_group(self) -> ft.Column:
        g = self.grp
        n = self.nodes.get(self.gsel) or {"kind": "g"}
        kind = n["kind"]
        draft = g["henshuu_ka"] and self.can_edit
        ob = lambda t, fn, **kw: C.outline_button(t, fn, **kw)  # noqa: E731
        if kind == "g":
            btns: list[ft.Control] = []
            if draft:
                btns += [C.primary_button("工程を足す", lambda: self.f_gstep(g), height=T.BTN_H, icon=ft.Icons.ADD, key="kg_step"),
                         ft.Row([ob("進み方を足す", lambda: self.f_gseni(g), expand=1, key="kg_seni"),
                                 ob("名前・開始日", lambda: self.f_group_henshuu(g), expand=1, key="kg_henshuu")], spacing=8),
                         ft.Row([ob("承認", lambda: self.han_shounin("M_KOUTEI_GROUP", g["koutei_group_id"]), expand=1,
                                    key="kg_shounin"),
                                 C.button("この版を削除", lambda: self.ask_sakujo(
                                     "M_KOUTEI_GROUP", g["koutei_group_id"], f"{g['koutei_group_cd']} 版{g['han']}", ko="工程・進み方"),
                                     kind="danger", expand=1, key="kg_sakujo")], spacing=8)]
            else:
                btns += self._kotei("工程グループ", "M_KOUTEI_GROUP", g["koutei_group_id"], g["joutai_kbn"])
            if self.can_edit:
                btns.append(ft.Row([C.button("グループを作る", self.f_group_shinki, kind="text", icon=ft.Icons.ADD, expand=1,
                                             size=T.FS_SUB, height=44, key="kg_shinki"),
                                    C.button("工程を作る", lambda: self.f_koutei(g), kind="text", icon=ft.Icons.ADD, expand=1,
                                             size=T.FS_SUB, height=44, key="kg_koutei")], spacing=0))
            return self._panel(f"{g['koutei_group_cd']}　{g['koutei_group_mei']}", "工程グループ（続けて行う工程のまとまり）", [
                _kv("版", ft.Row([C.txt(str(g["han"]), T.FS_BODY, bold=True), _joutai(g["joutai_kbn"])], spacing=8)),
                _kv("適用開始日", g["tekiyou_kaishi_bi"]), _kv("法人", g["houjin_cd"]), _kv("工程", f"{len(g['steps'])}"),
                _kv("使う製品", f"{len(g['shiyou_seihin'])}")], btns)
        if kind == "gs":
            s = n["s"]
            btns = []
            if draft:
                btns += [C.primary_button("直す", lambda: self.f_gstep(g, s), height=T.BTN_H, key="kg_henshuu"),
                         C.button("この工程を外す", lambda: self.ask_sakujo("M_KOUTEI_GROUP_STEP", s["koutei_group_step_id"],
                                                                          f"{s['step_no']} {s['koutei_mei']}", ko="前後の進み方"),
                                  kind="danger", key="kg_sakujo")]
            if self.can_edit:
                btns.append(ft.Row([ob("装置型式を足す", lambda: self.katashiki_tasu(g["houjin_id"], s), expand=1, key="kg_kt"),
                                    ob("工程の名前", lambda: self.f_koutei(g, s), expand=1, key="kg_koutei_mei")], spacing=8))
            return self._panel(f"{s['step_no']}　{s['koutei_mei']}", "工程（ステップ）", [
                _kv("工程", f"{s['koutei_cd']}　{label('KOUTEI_KBN', s['koutei_kbn'])}"),
                _kv("種別", label("STEP_SHUBETSU_KBN", s["step_shubetsu_kbn"])),
                _kv("支給形態", label("SHIKYUU_KEITAI_KBN", s["shikyuu_keitai_kbn"]) or None),
                _kv("装置型式", "、".join(k["souchi_katashiki_cd"] for k in s["souchi_katashiki"]) or "使わない")], btns)
        if kind == "gkt":
            return self.p_katashiki(n["k"], n["s"], ("gs", n["s"]["koutei_group_step_id"]))
        if kind == "ge":
            e = n["e"]
            nm = {s["koutei_group_step_id"]: f"{s['step_no']} {s['koutei_mei']}" for s in g["steps"]}
            btns = []
            if draft:
                btns += [C.primary_button("直す", lambda: self.f_gseni(g, e), height=T.BTN_H, key="kg_henshuu"),
                         C.button("この進み方を削除", lambda: self.ask_sakujo("M_KOUTEI_GROUP_SENI", e["koutei_group_seni_id"],
                                                                            "進み方"), kind="danger", key="kg_sakujo")]
            return self._panel("進み方", "工程を終えたロットが次に進む工程", [
                _kv("どの工程から", nm.get(e["moto_step_id"])), _kv("どの工程へ", nm.get(e["saki_step_id"])),
                _kv("種別", label("M_KOUTEI_GROUP_SENI.SENI_SHUBETSU_KBN", e["seni_shubetsu_kbn"]))], btns)
        if kind == "gp":
            p = n["p"]
            return self._panel(_hin(p), "この工程グループを使う製品BOP", [
                _kv("版", ft.Row([C.txt(str(p["han"]), T.FS_BODY, bold=True), _joutai(p["joutai_kbn"])], spacing=8))],
                [C.primary_button("製品の構成を開く", lambda: self.open_bop(p["seihin_bop_id"]), height=T.BTN_H, key="kg_open")])
        return ft.Column([])


async def build(ctx, params: dict) -> ft.Control:
    k = Kousei(ctx, params)
    await C.run_guarded(ctx, k.load)
    k.draw()
    return k.root
