"""製品構成（BOM・BOP）。製品が出来上がるまでに通る工程グループ・工程と、工程ごとの投入品目・産出品目（品目や単位の変化）・
使う装置・作業標準を、階層で見て、その場で登録・変更・削除する（services/kousei.py と、1行ごとの保存は services/hoshu.py）。

タブ
- 一覧：すべての製品を「製品 ▸ 工程グループ ▸ 工程」の階層の表で見る（投入・部材、産出・変化、装置、作業標準）。
  検索は製品のほか、中で使う品目・工程・装置型式にも当たる（どの製品で使っているかを探せる）。
- 並びは「製品から（逆順）」（既定。最後の工程が上で、下から上へ進むほど出来上がりに近づく。工程の中も産出が上、
  投入・部材が下）と「作る順」（最初の工程が上。工程の中は投入・部材が上）の切替。選んだ並びはブラウザに覚える
  （SharedPreferences。DESIGN_NOTES 91・243）。木・一覧・部材表・右の欄の工程の並びをそろえる。
- 製品の構成：1つの製品BOP（版）の木。行を選ぶと右に中身と操作（足す・直す・削除）。「部材表」で品目ごとの集計。
  入口の品目（最初の工程に投入する中間品）を作る製品BOP があれば、木・部材表・一覧の下に「元になる中間品」として
  遡って続けて出す（services/kousei.moto_bop。DESIGN_NOTES 94）。
- 工程グループ：複数の製品で共有する工程グループの木（工程の並び・装置型式・進み方・使っている製品）。

直せるのは作成中の版だけ（承認済は「新しい版」を作る）。作業標準・検査規格も同じで、承認した版が使われる（全製品に共通。
DESIGN_NOTES 220）。装置型式・単位換算は版を持たないので、いつでも直せる（全製品に共通。右の欄で「全製品に共通」の区画に
分け、足す・外すの確認に効く製品BOP の数を出す。DESIGN_NOTES 241）。画面の右の入力欄は、選んだ行に合わせて必要な項目だけを出す。
入力の途中で木の別の行・タブ・製品・版・並びを替えるときは、入力が変わっていれば破棄の確認を出す（DESIGN_NOTES 244）。
承認の前に、対象・廃止になる版・前の版との差・影響（未完了の製造指示、前の版を使う製品BOP）を見せる（DESIGN_NOTES 242）。
タブ・製品・工程グループの切替は URL（view・bop・group）に残す（戻る・再読込・URL の受け渡しで同じ所を開く）。
"""
from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal, InvalidOperation

import flet as ft

from genpin.schema import codes
from genpin.schema.codes import label
from genpin.services import hoshu, kousei
from genpin.services.kengen import kengen_ari

from .. import components as C
from .. import theme as T
from ..i18n import lang

ROUTE = "/kousei"
TITLE = "製品構成（BOM・BOP）"
GROUP = "マスタ"
ORDER = 15
ICON = ft.Icons.ACCOUNT_TREE_OUTLINED
CARD = False
FIORI_SURFACE = True   # SAP Fiori風では自分で面を持つ（C.fiori_page。列ごとに白い面の Flexible Column Layout）

VIEWS = [("ichiran", "一覧"), ("seihin", "製品の構成"), ("group", "工程グループ")]
FORM_W = 340
INDENT = 22
JOUTAI_BADGE = {"APPROVED": "ok", "DRAFT": "warn", "OBSOLETE": "neutral"}   # 作成中は品目の種類の札（投入）と色を分ける
NARABI = [("gyaku", "製品から（逆順）"), ("jun", "作る順")]
NARABI_UE = {"gyaku": "上が製品・最後の工程", "jun": "上が最初の工程"}
NARABI_UE_GROUP = {"gyaku": "上が最後の工程", "jun": "上が最初の工程"}     # 工程グループの木（製品は無い）
NARABI_PREF_KEY = "genpin_kousei_narabi"     # 並びの選択（SharedPreferences＝ブラウザの localStorage）
HIN_KUBUN = [("すべて", None), ("原材料", "RAW"), ("中間品", "MID"), ("製品", "FG")]
SA_MAX = 5           # 承認の確認で名前を出す差・見通しの件数（超える分は「ほか n 件」）
KOTEI_HAN = {"M_SEIHIN_BOP": "製品BOP の新しい版を作る", "M_KOUTEI_GROUP": "工程グループの新しい版を作る"}   # 何の版かを名指しする


def ichiran_cols(narabi: str) -> list[tuple[str, int]]:
    """一覧の列（並びに合わせて、作る順なら投入・部材を産出より前に置く）。"""
    jun = narabi == "jun"
    io = [("投入・部材", 5), ("産出・変化", 5)] if jun else [("産出・変化", 5), ("投入・部材", 5)]
    return [(f"工程グループ・工程（{'上が最初' if jun else '上が最後'}）", 5)] + io + [("装置", 3), ("作業標準", 3)]


def _narabi(rows: list[dict], narabi: str) -> list[dict]:
    """実際に流れる順（nagare_jun。進み方をたどった順）に並べる。gyaku＝逆（最後の工程が上）、jun＝作る順（最初が上）。"""
    return sorted(rows, key=lambda r: r["nagare_jun"] if narabi == "jun" else -r["nagare_jun"])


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
            f" で投入　{_han_bun(mb['han'], mb['joutai_kbn'])}")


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


def _onaji_ka(a, b, kind: str | None) -> bool:
    """入力欄の値が同じか（数の欄は Decimal にそろえて比べる。数として読めなければ文字で比べる）。"""
    a, b = ("" if a is None else str(a)).strip(), ("" if b is None else str(b)).strip()
    if kind in ("int", "num") and a and b:
        try:
            return Decimal(a.replace(",", "")) == Decimal(b.replace(",", ""))
        except (InvalidOperation, ValueError):
            pass
    return a == b


def _han_bun(han, kbn: str) -> str:
    """版と状態（「版2 承認済」。英語表示では「v2 Approved」。日本語の「版」と英語の状態が混ざらないように）。"""
    return f"v{han} {label('HAN_JOUTAI_KBN', kbn)}" if lang() == "en" else f"版{han} {label('HAN_JOUTAI_KBN', kbn)}"


def _kotei_bun(kbn: str) -> str:
    """承認済・廃止の版を直せない理由の1行（日本語の決まった文にして、英語表示では i18n の訳に置き換える）。"""
    return f"{label('HAN_JOUTAI_KBN', kbn, 'ja')}の版は直せません"


def _group_label(cd: str, han, joutai: str, mei: str | None = None) -> str:
    """工程グループの版つきの表示（「G-111A 版2（承認済）　中間品111 加工」）。"""
    j = label("HAN_JOUTAI_KBN", joutai)
    return (f"{cd} v{han} ({j})" if lang() == "en" else f"{cd} 版{han}（{j}）") + (f"　{mei}" if mei else "")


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
        self.narabi = "gyaku"               # gyaku（製品から。既定）／jun（作る順）。load_narabi で覚えた値を読む
        self.kekka: tuple | None = None     # 承認の結果（右の欄の上に残す1行：(文, 種類)）
        self.url: str | None = None         # URL に残した今の状態（view・bop・group）
        # 開いたときに木で選ぶ行（?sel=w.12・s.3.45 など。マスタ保守の「製品構成で開く」。kousei.hiraku_saki の sel）
        sp = str(params.get("sel") or "").split(".")
        self.sel_param = tuple([sp[0]] + [int(x) for x in sp[1:]]) if len(sp) > 1 and all(x.isdigit() for x in sp[1:]) else None
        if self.sel_param:
            if self.sel_param[0] in ("gs", "ge"):
                self.gsel = self.sel_param
            else:
                self.sel = self.sel_param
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
        head = ft.Container(padding=ft.Padding.symmetric(horizontal=10, vertical=10), bgcolor=T.HEAD_BG, border_radius=T.RADIUS)
        self.parts["ichiran"] = {"box": ft.Container(ft.Column([bar, head, lst], spacing=10, expand=True), padding=16,
                                                     expand=True), "top": bar, "list": lst, "head": head}

    def skeleton_fiori(self):
        """SAP Fiori風（T.LAYOUT == "fiori"）の骨組み。タブは白い帯（C.fiori_page）。
        一覧＝List report（フィルターバー＋表のツールバー＋階層の表。1列）。
        製品の構成＝Flexible Column Layout：左の列＝木、右の列＝選んだ行の Object page（fp_seihin・form_panel）。
        工程グループ＝左の列＝工程グループの一覧（C.list_column＋C.select_list）、中の列＝木、右の列＝Object page（fp_group）。
        木を見ながら直す画面なので、横 960 でも列を減らさない（docs/UI_GUIDELINES.md §2 の例外）。"""
        self.root.content = C.fiori_page(self.body_box, tabs=self.tabs_box, own_surface=True)
        self.parts = {}
        for v in ("seihin", "group"):
            top = ft.Container()
            lst = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)
            right = ft.Container(expand=True)
            # 新規の入力中は木を隠して C.empty_page を出す（fill）。木の部品は外さずに visible で切り替える
            # （一度ページから外した部品を付け直すと、ブラウザ側で更新が止まることがある）
            tree = ft.Container(ft.Column([top, lst], spacing=10, expand=True), padding=16, expand=True)
            empty = ft.Container(expand=True, visible=False)
            begin = ft.Container(ft.Column([tree, empty], spacing=0, expand=True))
            glist = ft.Container(expand=True) if v == "group" else None
            box = C.fcl(glist, begin, end=right, ratio=(3, 4, 4)) if glist else C.fcl(begin, right, ratio=(6, 4))
            self.parts[v] = {"box": box, "top": top, "list": lst, "right": right, "begin": begin, "tree": tree,
                             "empty": empty, "glist": glist}
        bar = ft.Container()
        lst = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)
        head = ft.Container(padding=ft.Padding.symmetric(horizontal=10, vertical=10), bgcolor=T.HEAD_BG,
                            border=T.border_bottom(T.HEAD_LINE) if T.HEAD_LINE else None,
                            border_radius=None if T.HEAD_LINE else T.RADIUS)
        self.parts["ichiran"] = {"box": C.fcl(ft.Container(ft.Column([bar, head, lst], spacing=10, expand=True), padding=16)),
                                 "top": bar, "list": lst, "head": head}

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
        if self.url is None:      # 開いた直後：URL の製品BOP・工程グループが無ければ、黙ってすり替えずに一言知らせる
            if self.bop_id and self.bop is None:
                self.ctx.notify(f"製品BOP {self.bop_id} が見つかりません（削除されたか、URL が違います）。ほかの製品BOP を開きます",
                                "warn")
            if self.group_id and self.grp is None:
                self.ctx.notify(f"工程グループ {self.group_id} が見つかりません（削除されたか、URL が違います）。"
                                "ほかの工程グループを開きます", "warn")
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

    async def sel_mieru(self):
        """開いたときに選んだ行（sel）を、木の見える位置まで送る（画面に載った後に呼ぶ）。"""
        cur = self.gsel if self.view == "group" else self.sel
        if not self.sel_param or cur != self.sel_param:
            return
        try:
            await asyncio.sleep(0.3)     # 木が画面に並んでから送る
            await self.parts[self.view]["list"].scroll_to(scroll_key="n_" + "_".join(str(x) for x in cur), duration=300)
            self.ctx.log("kousei-sel", list(cur))
        except Exception as ex:  # noqa: BLE001  (送れなくても選んだ行は右の欄に出ている)
            self.ctx.log("kousei-sel-ng", str(ex))

    async def load_narabi(self):
        """覚えた並びを読む（読めなければ既定の「製品から」）。"""
        prefs = getattr(self.ctx, "prefs", None)
        if prefs is None:
            return
        try:
            v = await asyncio.wait_for(prefs.get(NARABI_PREF_KEY), 3)
        except Exception:  # noqa: BLE001  (保存先が使えないときは既定のまま)
            return
        if v in dict(NARABI):
            self.narabi = v

    def set_narabi(self, i: int):
        def go():
            self.narabi = NARABI[i][0]
            self.draw()
            self.ctx.log("kousei-narabi", self.narabi)
            prefs = getattr(self.ctx, "prefs", None)
            if prefs is not None:
                C.spawn(prefs.set, NARABI_PREF_KEY, self.narabi)
        self.guard(go)

    def narabi_bar(self, wrap: bool = False) -> ft.Control:
        """木の上の並びの行：今の向き（上が何か）と切替。wrap=True は狭い列（向きの文と切替を折り返す）。"""
        i = [k for k, _ in NARABI].index(self.narabi)
        ue = (NARABI_UE_GROUP if self.view == "group" else NARABI_UE)[self.narabi]
        if wrap:
            return ft.Row([ft.Row([ft.Icon(ft.Icons.SWAP_VERT, size=20, color=T.SUB),
                                   C.txt(ue, T.FS_SUB, color=T.SUB, bold=True)], spacing=6, tight=True),
                           C.view_switch([n for _, n in NARABI], i, self.set_narabi, keys=["k_narabi_gyaku", "k_narabi_jun"])],
                          spacing=8, run_spacing=6, wrap=True, alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                          vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Row([ft.Icon(ft.Icons.SWAP_VERT, size=20, color=T.SUB),
                       C.txt(ue, T.FS_SUB, color=T.SUB, bold=True, expand=True),
                       C.view_switch([n for _, n in NARABI], i, self.set_narabi, keys=["k_narabi_gyaku", "k_narabi_jun"])],
                      spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def jun(self, rows: list[dict]) -> list[dict]:
        return _narabi(rows, self.narabi)

    # ---------------- 入力中のフォームを守る
    def dirty(self) -> bool:
        """フォームの値が開いた時から変わっているか。数の欄は数として比べる（「1」と「1.0」は同じ）。"""
        f = self.form
        if not f:
            return False
        kinds = {fd["col"]: fd["kind"] for fd in f["fields"]}
        return any(_onaji_ka(f["vals"].get(k), v, kinds.get(k)) is False for k, v in f["orig"].items())

    def guard(self, fn, on_cancel=None):
        """フォームの入力が変わっていれば破棄の確認を出し、「破棄する」で fn を呼ぶ。変わっていなければすぐ呼ぶ
        （木の別の行・タブ・製品・版・並びの切替の前。DESIGN_NOTES 244）。画面を離れる前の確認（ctx.leave_guard）にも
        登録する（左ナビ・上部バー・ブラウザの戻るなど。on_cancel は「入力に戻る」で呼ぶ。DESIGN_NOTES 256）。"""
        if not self.dirty():
            return fn()

        def ok():
            self.form, self.err = None, None
            self.ctx.log("kousei-hakai", True)
            return fn()

        C.confirm_dialog(self.ctx, "入力の破棄", f"「{self.form['title']}」の保存していない入力を破棄します。", ok,
                         ok_text="破棄する", cancel_text="入力に戻る", danger=True, on_cancel=on_cancel)
        self.ctx.log("kousei-hakai-kakunin", self.form["title"])
        return None

    def kiroku(self):
        """今のタブ・製品・工程グループを URL に残す（画面は作り直さない）。"""
        p = {"view": self.view}
        if self.view == "seihin" and self.bop_id:
            p["bop"] = self.bop_id
        if self.view == "group" and self.group_id:
            p["group"] = self.group_id
        key = repr(sorted(p.items()))
        if self.url is None:
            self.url = key        # 開いた直後（URL は開いたときのまま）
            return
        if key != self.url:
            self.url = key
            self.ctx.navigate(ROUTE, _kiroku=True, **p)

    def set_view(self, i: int):
        def go():
            self.view, self.form, self.err, self.kekka = VIEWS[i][0], None, None, None
            self.draw()
            self.ctx.log("kousei-view", self.view)
        self.guard(go)

    def open_bop(self, bid: int):
        def go():
            self.view, self.bop_id, self.sel, self.form, self.err, self.sub = "seihin", bid, ("bop",), None, None, "nagare"
            self.tojita, self.kekka = set(), None
            self.draw()
            self.ctx.log("kousei-view", {"view": "seihin", "bop": bid})
        self.guard(go)

    def open_group(self, gid: int):
        def go():
            self.view, self.group_id, self.gsel, self.form, self.err, self.kekka = "group", gid, ("g",), None, None, None
            self.draw()
            self.ctx.log("kousei-view", {"view": "group", "group": gid})
        self.guard(go)

    def pick(self, key: tuple):
        def go():
            if self.view == "group":
                self.gsel = key
            else:
                self.sel = key
            self.form, self.err, self.kekka = None, None, None
            self.draw()
            self.ctx.log("kousei-pick", list(key))
        self.guard(go)

    # ------------------------------------------------------------------ 保存・削除
    async def run(self, fn, done, *, select: tuple | None = None, after=None):
        """登録系の処理を実行し、成功したら通知して読み直す。業務エラーは右の欄に出す。done は通知の文か、戻り値から文を作る関数。"""
        async def on_err(ge):
            self.err = ge
            self.draw()

        r = await C.run_guarded(self.ctx, fn, on_error=on_err)
        if r is None:
            return None
        self.err, self.form, self.kekka = None, None, None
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
                   sakujo: tuple | None = None, select=None, kbn: dict | None = None, tani: dict | None = None):
        """右の欄を入力欄にする。fields=[{'col','jp','kind'（text/int/num/date/multi/choice）,'required','items','hint',
        'kubun'（選ぶ欄の区分の絞り込み）,'note'（値から欄の下の札を作る関数）}]。
        save(values) を渡さなければ hoshu.hoshu_hozon(table, …)。sakujo=(表, ID, 名前) で「削除」を出す。
        select(結果) は保存後に選ぶ行のキーを返す。kbn・tani は選ぶ欄の今の値の区分・基準単位（{列: 値}）。"""
        self.form = {"title": title, "table": table, "id": row_id, "fields": fields,
                     "vals": {f["col"]: "" for f in fields} | {k: ("" if v is None else str(v)) for k, v in (vals or {}).items()},
                     "labels": dict(labels or {}), "fixed": dict(fixed or {}), "save": save,
                     "done": done or f"{title}を保存しました", "sakujo": sakujo, "select": select, "kbn": dict(kbn or {}),
                     "tani": dict(tani or {}),
                     "basho": None if table in ("M_SEIHIN_BOP", "M_KOUTEI_GROUP") and row_id is None else self.basho()}
        self.form["orig"] = dict(self.form["vals"])     # 破棄の確認に使う（開いた時の値）
        self.err = None
        self.draw()
        self.ctx.log("kousei-form", title)

    def basho(self) -> str | None:
        """入力欄の見出しの補足：どの製品・版（工程グループ・版）の、どの工程グループ・工程の話か。"""
        if self.view == "group":
            g, n = self.grp, self.nodes.get(self.gsel) or {}
            if not g:
                return None
            s = n.get("s")
            return f"{g['koutei_group_cd']} 版{g['han']}" + (f"　{s['step_no']} {s['koutei_mei']}" if s else "")
        n = self.nodes.get(self.sel) or {}
        b = n.get("moto") or self.bop
        if not b:
            return None
        u, s = n.get("u"), n.get("s")
        return (f"{_hin(b)} 版{b['han']}" + (f"　{u['shiyou_jun']} {u['koutei_group_mei']}" if u and not s else "")
                + (f"　{s['step_no']} {s['koutei_mei']}" if s else ""))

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
            if self.field_err()[0] == f["col"]:      # 値を選び直したら、その欄の「入れてください」を消す
                self.err = None
            it = next((i for i in items if i["value"] == v), None) if v not in (None, "") else None
            fm["labels"][f["col"]] = it["label"] if it else ""
            fm["kbn"][f["col"]] = it.get("kbn") if it else None
            fm["tani"][f["col"]] = it.get("tani") if it else None
            for dep in f.get("clears", []):
                fm["vals"][dep], fm["labels"][dep] = "", ""
            self.draw()

        C.choice_dialog(self.ctx, f["jp"], items, chosen, height=420, kubun=f.get("kubun"), kakusu=f.get("kakusu"))

    def ask_sakujo(self, table: str, row_id: int, mei: str, *, ko: str = "", select: tuple | None = None,
                   eikyou: str = ""):
        """削除の確認。ko＝一緒に消える中身の説明。eikyou＝版の無いもの（全製品に共通）の、効く製品BOP の数の文。"""
        async def go():
            await self.run(lambda: kousei.sakujo(self.db, self.u["user_cd"], table, row_id), f"{mei}を削除しました",
                           select=select or (("g",) if self.view == "group" else ("bop",)))

        C.confirm_dialog(self.ctx, "削除", f"{mei}を削除します。" + (f"{ko}も一緒に消えます。" if ko else "") + eikyou, go,
                         ok_text="削除する", danger=True)

    async def sentaku(self, shurui: str, houjin_id=None) -> list[dict]:
        return await kousei.sentakushi(self.db, shurui, houjin_id)

    def group_items(self, houjin_id) -> list[dict]:
        """工程グループの選択肢（版と状態を表題に出す。選んだ後の欄にも版が出るように。廃止の版は除く）。"""
        return [{"value": g["koutei_group_id"], "kbn": g["joutai_kbn"], "sub": g["koutei_group_mei"],
                 "label": _group_label(g["koutei_group_cd"], g["han"], g["joutai_kbn"])}
                for g in sorted(self.groups, key=lambda x: (x["koutei_group_cd"], x["han"]))
                if g["houjin_id"] == houjin_id and g["joutai_kbn"] != "OBSOLETE"]

    async def hin_items(self, houjin_id, yoto: str) -> list[dict]:
        """品目の選択肢。yoto＝IN（原材料・中間品を先に）／OUT（中間品・製品を先に）／BOP（製品・中間品を先に。製品BOP の
        ある品目は補足に版と状態）。"""
        items = await self.sentaku("hinmoku", houjin_id)
        jun = {"IN": ["RAW", "MID", "FG"], "OUT": ["MID", "FG", "RAW"], "BOP": ["FG", "MID", "RAW"]}[yoto]
        if yoto == "BOP":
            for it in items:
                hs = [b for b in self.bops if b["hinmoku_id"] == it["value"] and b["joutai_kbn"] != "OBSOLETE"]
                if hs:
                    it["sub"] = (it.get("sub") or "") + "　BOP あり " + "・".join(
                        f"{_han_bun(b['han'], b['joutai_kbn'])}" for b in hs)
        return sorted(items, key=lambda i: jun.index(i.get("kbn")) if i.get("kbn") in jun else len(jun))

    def kyoutsuu(self, *, koutei_id=None, hinmoku_id=None) -> int:
        """版の無い付帯情報が効く製品BOP の数（廃止の版を除く。DESIGN_NOTES 241）。"""
        return len(kousei.kyoutsuu_seihin(self.bops, koutei_id=koutei_id, hinmoku_id=hinmoku_id))

    # ------------------------------------------------------------------ 入力欄の定義（製品BOP）
    def f_bop_shinki(self):
        hid = self.u.get("houjin_id")

        async def save(v):
            hs = [b for b in self.bops if str(b["hinmoku_id"]) == str(v.get("hinmoku_id")) and b["joutai_kbn"] != "OBSOLETE"]
            draft = next((b for b in hs if b["joutai_kbn"] == "DRAFT"), None)
            ok = next((b for b in hs if b["joutai_kbn"] == "APPROVED"), None)
            if draft:      # 同じ品目に作成中の版があれば、それを開く（空の版を増やさない。DESIGN_NOTES 245）
                C.confirm_dialog(self.ctx, "作成中の版があります",
                                 f"{_hin(draft)} には版{draft['han']}（作成中）があります。この版を開いて直します。",
                                 lambda: self.form_drop_and(lambda: self.open_bop(draft["seihin_bop_id"])),
                                 ok_text="この版を開く", cancel_text="戻る")
                return None
            if ok:         # 承認済の版があれば、中身を写した新しい版を作る（入れた適用開始日を使う。DESIGN_NOTES 254）
                bi = (v.get("tekiyou_kaishi_bi") or "").strip() or None
                C.confirm_dialog(self.ctx, "承認済の版があります",
                                 f"{_hin(ok)} には版{ok['han']}（承認済）があります。中身を写した新しい版を作って直します。"
                                 + (f"適用開始日は {bi} にします。" if bi else ""),
                                 lambda: self.form_drop_and(lambda: self.han_shinki("M_SEIHIN_BOP", ok["seihin_bop_id"],
                                                                                    tekiyou=bi)),
                                 ok_text="写して作る", cancel_text="戻る")
                return None
            han = max([b["han"] for b in self.bops if str(b["hinmoku_id"]) == str(v.get("hinmoku_id"))] or [0]) + 1
            return await hoshu.hoshu_hozon(self.db, self.u["user_cd"], "M_SEIHIN_BOP", {**v, "han": han})

        def after(r):
            self.bop_id, self.sel = r["id"], ("bop",)

        self.start_form("新しい製品BOP", "M_SEIHIN_BOP", [
            {"col": "hinmoku_id", "jp": "作る品目（最終の品目）", "kind": "choice", "required": True,
             "items": lambda: self.hin_items(hid, "BOP"), "kubun": HIN_KUBUN},
            {"col": "tekiyou_kaishi_bi", "jp": "適用開始日", "kind": "date"}],
            vals={"tekiyou_kaishi_bi": date.today().isoformat()}, fixed={"houjin_id": hid}, save=save,
            done="製品BOP（作成中の版）を作りました", select=lambda r: after(r) or ("bop",))

    async def form_drop_and(self, fn):
        """フォームを閉じてから fn（確認ダイアログで別の操作へ回すとき）。"""
        self.form, self.err = None, None
        await C.call(fn)

    def f_bop_henshuu(self, b: dict):
        self.start_form("適用開始日", "M_SEIHIN_BOP", [{"col": "tekiyou_kaishi_bi", "jp": "適用開始日", "kind": "date"}],
                        row_id=b["seihin_bop_id"], vals={"tekiyou_kaishi_bi": b["tekiyou_kaishi_bi"]})

    def f_usage(self, b: dict, u: dict | None = None):
        fields = [
            {"col": "shiyou_jun", "jp": "順番（小さい順に通る）", "kind": "int", "required": True},
            {"col": "koutei_group_id", "jp": "工程グループ", "kind": "choice", "required": True,
             "items": self.group_items(b["houjin_id"])},
            {"col": "kitei_jisshi_kyoten_id", "jp": "実施拠点（既定）", "kind": "choice", "required": True,
             "items": lambda: self.sentaku("kyoten")},
            {"col": "hyoujun_lt", "jp": "標準LT（日）", "kind": "num"}]
        if u:
            uid = u["bop_shiyou_kasho_id"]

            async def hozon(v):
                return await hoshu.hoshu_hozon(self.db, self.u["user_cd"], "M_BOP_SHIYOU_KASHO", v, uid)

            async def save(v):
                gid = v.get("koutei_group_id")
                if str(gid) == str(u["koutei_group_id"]) or not str(gid or "").isdigit():
                    return await hozon(v)       # 移せるものは移す。移した・残った件数は保存の文に出す（hozon_bun）
                # 別の工程グループ（別の版など）に付け替える：割当などを同じ工程へ移す（DESIGN_NOTES 239）
                mi = await kousei.tsukekae_mitooshi(self.db, uid, int(gid))
                n = mi["wariate"] + mi["kyoten"] + mi["seni"]
                if mi["utsusenai"] or not n:
                    return await hozon(v)       # 移せないときはサービスが件数と工程名で止める
                parts = [f"品目の割当 {mi['wariate']} 件" if mi["wariate"] else "",
                         f"実施拠点の上書き {mi['kyoten']} 件" if mi["kyoten"] else "",
                         f"進み方の入る工程 {mi['seni']} 件" if mi["seni"] else ""]
                ng = next((x for x in self.groups if str(x["koutei_group_id"]) == str(gid)), None)
                g = (f"{u['koutei_group_cd']} 版{u['koutei_group_han']} → "
                     + (f"{ng['koutei_group_cd']} 版{ng['han']}" if ng and ng["koutei_group_cd"] != u["koutei_group_cd"]
                        else f"版{ng['han']}" if ng else (self.form["labels"].get("koutei_group_id") or "")))

                async def go():
                    await self.run(lambda: hozon(v), "工程グループを付け替えました（割当も移しました）",
                                   after=lambda r: self._select(("u", uid)))

                C.confirm_dialog(self.ctx, "工程グループの付け替え",
                                 f"{g} に付け替えます。{'・'.join(p for p in parts if p)}を新しい版の同じ工程へ移します。",
                                 go, ok_text="付け替える", cancel_text="戻る")
                return None

            def hozon_bun(r) -> str:
                """保存の文。今の版に無い工程を指していた行を移した・移せずに残った件数も出す（DESIGN_NOTES 249）。"""
                t = r.get("tsukekae") or {}
                nokori = sum(x["kensuu"] for x in t.get("nokori") or [])
                return "工程グループを保存しました" + (f"（品目の割当など {t['utsushita']} 件を同じ工程へ移しました）"
                                                    if t.get("utsushita") else "") + (
                    f"。今の版に無い工程を指す品目の割当など {nokori} 件は移せずに残っています（見直す点から外せます）"
                    if nokori else "")

            self.start_form("工程グループ（この製品での使い方）", "M_BOP_SHIYOU_KASHO", fields, row_id=uid,
                            vals={"shiyou_jun": u["shiyou_jun"], "koutei_group_id": u["koutei_group_id"],
                                  "kitei_jisshi_kyoten_id": u["kitei_jisshi_kyoten_id"], "hyoujun_lt": _q(u["hyoujun_lt"])},
                            labels={"koutei_group_id": _group_label(u["koutei_group_cd"], u["koutei_group_han"],
                                                                    u["koutei_group_joutai_kbn"]),
                                    "kitei_jisshi_kyoten_id": f"{u['kitei_jisshi_kyoten_cd']}　{u['kitei_jisshi_kyoten_mei']}"},
                            save=save, done=hozon_bun)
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
        # この工程に同じ向き（投入・産出）で登録済みの品目は選べなくする（同じ品目を2回足さない。直すときは行を選んで「直す」）
        aru = {x["hinmoku_id"] for x in (s["tounyuu"] if io == "IN" else s["sanshutsu"])} - ({w["hinmoku_id"]} if w else set())

        async def items():
            its = await self.hin_items(b["houjin_id"], io)
            for it in its:
                if it["value"] in aru:
                    it["disabled"] = True
                    it["sub"] = ((it.get("sub") or "") + "　登録済み").strip()
            return its

        hin = {"col": "hinmoku_id", "jp": "品目", "kind": "choice", "required": True, "items": items, "kubun": HIN_KUBUN}
        if io == "IN":
            # 投入か部材かは品目で決まる（kousei の主材の決め方）。選んだ品目の扱いを欄の下の札で見せる
            outs = {x["hinmoku_id"] for uu in b["shiyou_kasho"] for st in uu["steps"] for x in st["sanshutsu"]}

            def note(vals, kbn):
                v = vals.get("hinmoku_id")
                if not str(v or "").isdigit():
                    return None
                shu = (kbn or "RAW") != "RAW" or int(v) in outs or int(v) == b["hinmoku_id"]
                return C.badge("投入（流す品目）" if shu else "部材（現品票をスキャンして使う）", "primary" if shu else "neutral")

            hin["note"] = note
            fields = [hin, {"col": "kousei_suuryou", "jp": "構成数量（投入1あたり。品目の基準単位）", "kind": "num",
                            "tani": "hinmoku_id"}]     # 欄の右に、選んだ品目の基準単位
        else:
            fields = [hin, {"col": "sanshutsu_hiritsu", "jp": "産出比率（1＝全量）", "kind": "num"},
                      {"col": "hyoujun_budomari", "jp": "標準歩留（1＝100%）", "kind": "num"}]
        if w:
            name = ("投入品目" if w["shuzai"] else "部材") if io == "IN" else "産出品目"
            self.start_form(name, "M_BOP_HINMOKU_WARIATE", fields, row_id=w["bop_hinmoku_wariate_id"],
                            vals={"hinmoku_id": w["hinmoku_id"], "kousei_suuryou": _q(w["kousei_suuryou"]),
                                  "sanshutsu_hiritsu": _q(w["sanshutsu_hiritsu"]), "hyoujun_budomari": _q(w["hyoujun_budomari"])},
                            labels={"hinmoku_id": f"{_hin(w)}　{w['hinmoku_mei']}"},
                            kbn={"hinmoku_id": w["hinmoku_kbn"]}, tani={"hinmoku_id": w["kijun_tani"]})
            return
        name = "投入・部材" if io == "IN" else "産出品目"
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

    def koritsu_btn(self, b: dict, u: dict, *, fiori: bool = False) -> list[ft.Control]:
        """今の版に無い工程を指したまま移せない行を外すボタン（作成中の版で、その行があるときだけ。DESIGN_NOTES 249）。"""
        if not (b["henshuu_ka"] and self.can_edit and u.get("koritsu_nokori")):
            return []
        fn = lambda: self.ask_koritsu_hazusu(u)  # noqa: E731
        if fiori:
            return [self.hbtn("移せない割当を外す", fn, kind="danger", key="kb_koritsu")]
        return [C.button("移せない割当を外す", fn, kind="danger", key="kb_koritsu")]

    async def ask_koritsu_hazusu(self, u: dict):
        """移せない行を外す前の確認：何を（品目・工程）、何件、元に戻せないこと。"""
        rows = await C.run_guarded(self.ctx, lambda: kousei.koritsu_meisai(self.db, u["bop_shiyou_kasho_id"]))
        if not rows:
            return
        n_seni = sum(1 for x in rows if x["table"] == "M_BOP_SENI")
        lines: list[ft.Control] = [
            C.txt(f"{u['shiyou_jun']} {u['koutei_group_mei']} の、今の版に無い工程を指したまま移せない {len(rows)} 件を外します。",
                  T.FS_BODY, bold=True)]
        lines += [C.txt(f"・{x['shurui']}　{x['naiyou']}（{x['step_no']} {x['koutei_mei']}：{x['riyuu']}）", T.FS_SUB)
                  for x in rows[:20]]
        if len(rows) > 20:
            lines.append(C.txt(f"ほか {len(rows) - 20} 件", T.FS_SUB))
        if n_seni:
            lines.append(C.status_line(f"進み方 {n_seni} 件は残し、入る工程を工程グループの最初の工程に戻します", "info",
                                       size=T.FS_SUB, wrap=True))
        lines.append(C.status_line("外した品目の割当・実施拠点の上書きは元に戻せません（要るものは、今の版の工程に足し直してください）",
                                   "warn", size=T.FS_SUB, wrap=True))

        def bun(r) -> str:
            parts = [f"品目の割当 {r['wariate']} 件" if r["wariate"] else "",
                     f"実施拠点の上書き {r['kyoten']} 件" if r["kyoten"] else "",
                     f"進み方の入る工程 {r['seni']} 件" if r["seni"] else ""]
            return "今の版に無い工程を指していた " + "・".join(p for p in parts if p) + " を外しました"

        async def go():
            await self.run(lambda: kousei.koritsu_hazusu(self.db, self.u["user_cd"], u["bop_shiyou_kasho_id"]), bun,
                           select=("u", u["bop_shiyou_kasho_id"]))

        C.confirm_dialog(self.ctx, "移せない割当を外す", ft.Column(lines, spacing=8, tight=True), go, ok_text="外す",
                         cancel_text="戻る", danger=True)

    # ------------------------------------------------------------------ 入力欄の定義（工程に付くもの：版なし）
    async def katashiki_tasu(self, houjin_id: int, s: dict):
        have = {k["souchi_katashiki_id"] for k in s["souchi_katashiki"]}
        items = [i for i in await self.sentaku("souchi_katashiki", houjin_id) if i["value"] not in have]
        n = self.kyoutsuu(koutei_id=s["koutei_id"])

        async def chosen(v):
            vals = {"houjin_id": houjin_id, "koutei_id": s["koutei_id"], "souchi_katashiki_id": v}
            mei = next((i["label"] for i in items if i["value"] == v), "")

            async def go():
                await self.run(lambda: hoshu.hoshu_hozon(self.db, self.u["user_cd"], "M_KOUTEI_SOUCHI_KATASHIKI", vals),
                               f"{s['koutei_mei']} で使える装置型式を足しました")

            # 版を持たず、この工程を使うすべての製品に効く（DESIGN_NOTES 241）
            C.confirm_dialog(self.ctx, "装置型式を足す",
                             f"{s['koutei_mei']} で使える装置型式に {mei} を足します。この工程を使う製品BOP {n} 件に効きます。",
                             go, ok_text="足す")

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

    async def hyoujun_han(self, h: dict):
        await self.run(lambda: hoshu.han_shinki(self.db, self.u["user_cd"], "M_SAGYOU_HYOUJUN", h["sagyou_hyoujun_id"]),
                       "作業標準の新しい版（作成中）を作りました。直してから承認してください",
                       after=lambda r: self._select(self.sel[:-1] + (r["id"],)))

    def f_kansan(self, b: dict, w: dict, k: dict | None = None, n_k: int | None = None):
        fields = [{"col": "tani", "jp": "単位（例：フープ、箱）", "kind": "text", "required": True},
                  {"col": "kansan_keisuu", "jp": f"1 単位が何 {w['kijun_tani']} か", "kind": "num", "required": True}]
        if k:
            self.start_form("単位換算（全製品に共通）", "M_HINMOKU_TANI_KANSAN", fields, row_id=k["hinmoku_tani_kansan_id"],
                            vals={"tani": k["tani"], "kansan_keisuu": _q(k["kansan_keisuu"])},
                            sakujo=("M_HINMOKU_TANI_KANSAN", k["hinmoku_tani_kansan_id"], f"単位換算（{k['tani']}）",
                                    f"この品目を使う製品BOP {n_k} 件に効きます。" if n_k is not None else ""))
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
    async def han_shinki(self, table: str, row_id: int, *, tekiyou: str | None = None):
        def after(r):
            if table == "M_SEIHIN_BOP":
                self.bop_id, self.sel = r["id"], ("bop",)
            else:
                self.group_id, self.gsel = r["id"], ("g",)

        await self.run(lambda: hoshu.han_shinki(self.db, self.u["user_cd"], table, row_id, tekiyou_kaishi_bi=tekiyou),
                       "新しい版（作成中）を作りました。直してから承認してください", after=after)

    async def han_shounin(self, table: str, row_id: int):
        """承認の確認：対象と版、廃止になる版、前の承認済の版との差、影響（DESIGN_NOTES 242）。結果は右の欄の上に残す。"""
        m = await C.run_guarded(self.ctx, lambda: kousei.shounin_mitooshi(self.db, table, row_id))
        if m is None:
            return
        tsukau = "これからの検査に使われます" if table == "M_KENSA_KIKAKU" else (
            "これからの作業に使われます" if table == "M_SAGYOU_HYOUJUN" else "これから発行する現品票に使われます")
        lines: list[ft.Control] = [C.txt(f"{m['taishou']} を承認します。承認すると直せなくなります。", T.FS_BODY, bold=True)]
        if m["hoka_sakusei"]:     # 作成中の版は1つの決まりの前に作られた版（承認しても作成中のまま残る。DESIGN_NOTES 251）
            lines.append(C.status_line("ほかの作成中の版：" + "・".join(f"版{h}" for h in m["hoka_sakusei"])
                                       + "（承認しても作成中のまま残ります。要らなければ削除してください）", "warn",
                                       size=T.FS_SUB, wrap=True))
        if m["mae"]:
            lines.append(C.status_line(f"版{m['mae']['han']}（承認済）は廃止になります", "warn", size=T.FS_SUB, wrap=True))
            if m["onaji"]:
                lines.append(C.txt("前の版との違い：前の版と同じ内容です", T.FS_SUB, color=T.SUB))
            else:     # 5件までは名前で出し、超える分は件数（ダイアログを長くしすぎない。DESIGN_NOTES 252）
                lines.append(C.txt(f"前の版との違い（{len(m['sa'])} 件）", T.FS_SMALL, color=T.SUB, bold=True))
                lines += [C.txt(f"・{x}", T.FS_SUB) for x in m["sa"][:SA_MAX]]
                if len(m["sa"]) > SA_MAX:
                    lines.append(C.txt(f"ほか {len(m['sa']) - SA_MAX} 件", T.FS_SUB, color=T.SUB))
        if m["kyuuhan_shiji"]:
            lines.append(C.status_line(f"版{m['mae']['han']}で未完了の製造指示 {len(m['kyuuhan_shiji'])} 件は、版{m['mae']['han']}のまま"
                                       f"作り切ります（{'、'.join(m['kyuuhan_shiji'][:5])}"
                                       f"{' ほか' if len(m['kyuuhan_shiji']) > 5 else ''}）", "info", size=T.FS_SUB, wrap=True))
        if m["eikyou_bop"]:
            lines.append(C.status_line(f"版{m['mae']['han']}を使う製品BOP {len(m['eikyou_bop'])} 件は、承認後は廃止の版を使うことに"
                                       "なります。製品ごとに新しい版を作って付け替えてください", "warn", size=T.FS_SUB, wrap=True))
            # 製品ごとの付け替えの見通し（移せない割当があれば、どの工程の何件か。DESIGN_NOTES 253）
            ts = sorted(m["tsukekae"], key=lambda t: -t["utsusenai_kensuu"])
            for t in ts[:SA_MAX]:
                nm = f"{_hin(t)} 版{t['han']}" + (f"（{t['shiyou_jun']}）" if sum(1 for x in ts if x["seihin_bop_id"] == t["seihin_bop_id"]) > 1
                                                  else "")
                if t["utsusenai_kensuu"]:
                    koutei = "、".join(f"{x['step_no']} {x['koutei_mei']}" for x in t["utsusenai"])
                    lines.append(C.status_line(f"{nm}：{koutei} の{t['shurui']} {t['utsusenai_kensuu']} 件は移せません"
                                               "（先に外すか、同じ工程を残す）", "warn", size=T.FS_SUB, wrap=True))
                else:
                    lines.append(C.txt(f"・{nm}：" + (f"品目の割当など {t['utsuseru']} 件はそのまま移せます" if t["utsuseru"]
                                                      else "付け替えるだけで移す行はありません"), T.FS_SUB))
            if len(ts) > SA_MAX:
                n_ng = sum(1 for t in ts[SA_MAX:] if t["utsusenai_kensuu"])
                lines.append(C.txt(f"ほか {len(ts) - SA_MAX} 件" + (f"（うち移せないものがある {n_ng} 件）" if n_ng else ""),
                                   T.FS_SUB, color=T.SUB))
        if m["kakunin"]:
            lines.append(C.status_line(f"見直す点 {len(m['kakunin'])} 件（右の欄）", "warn", size=T.FS_SUB, wrap=True))

        def done(r):
            if table == "M_KOUTEI_GROUP":
                n = len(m["eikyou_bop"])
                text = (f"承認しました。製品BOP {n} 件は前の版のままです。製品の構成で新しい版を作って付け替えてください"
                        if n else "承認しました。製品BOP の工程グループに選べます")
                self.kekka = (text, "warn" if n else "ok")
                return text
            kyuu = r.get("kyuuhan_shiji") or []   # 廃止した版の未完了の製造指示（旧版のまま作り切れる。DESIGN_NOTES 219）
            text = f"承認しました。{tsukau}" + (f"（旧版の未完了の製造指示 {len(kyuu)} 件は旧版のまま）" if kyuu else "")
            self.kekka = (text, "ok")
            return text

        async def go():
            await self.run(lambda: hoshu.han_shounin(self.db, self.u["user_cd"], table, row_id), done)

        C.confirm_dialog(self.ctx, "承認", ft.Column(lines, spacing=8, tight=True), go, ok_text="承認する", cancel_text="戻る")

    # ------------------------------------------------------------------ 描画
    def draw(self):
        idx = [k for k, _ in VIEWS].index(self.view)
        counts = [len(self.ichiran_rows()), None, None]     # 一覧：表に出ている製品BOP の数（検索・絞り込みに合わせる）
        self.tabs_box.content = C.tabs([(n, counts[i]) for i, (_, n) in enumerate(VIEWS)], idx, self.set_view)
        {"ichiran": self.v_ichiran, "seihin": self.v_seihin, "group": self.v_group}[self.view]()
        box = self.parts[self.view]["box"]
        if self.body_box.content is not box:
            self.body_box.content = box
        self.kiroku()
        try:
            self.root.update()
        except Exception:  # noqa: BLE001
            pass

    def fill(self, top: ft.Control | None, rows: list, right: ft.Control | None = None, *, page: ft.Control | None = None):
        """今のタブの枠に中身を入れる（上の行・送れる一覧・右の欄）。page を渡すと（SAP Fiori風）、木の列をその部品
        （C.empty_page など）に切り替える（木は隠すだけ）。"""
        p = self.parts[self.view]
        p["top"].content = top
        p["list"].controls = rows
        if "right" in p:
            p["right"].content = right
        if p.get("begin") is not None:
            p["empty"].content, p["empty"].visible, p["tree"].visible = page, page is not None, page is None

    def tree_row(self, key: tuple, level: int, icon, title, *, sub: str | None = None, trailing=None,
                 badges: list | None = None, bold: bool = False, icon_color: str | None = None, chevron: bool | None = None,
                 on_chevron=None, color: str | None = None, badges_below: bool = False) -> ft.Control:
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
        if badges_below:    # 狭い列：札を2行目に回し、表題（コード）を途中で折り返さない
            main = [C.txt(title, T.FS_BODY, bold=bold or sel, color=color, no_wrap=True)]
            if badges:
                main.append(ft.Row(list(badges), spacing=6, run_spacing=4, wrap=True))
        else:
            main = [ft.Row([C.txt(title, T.FS_BODY, bold=bold or sel, color=color, expand=True)]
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
                            on_click=lambda e, k=key: self.pick(k), ink=True,
                            key=ft.ScrollKey("n_" + "_".join(str(x) for x in key)))   # 開いたときに選んだ行へ送る（sel_mieru）

    # ---------------- 一覧
    def ichiran_hit(self, b: dict) -> bool:
        if self.houjin and b["houjin_cd"] != self.houjin:
            return False
        if not self.haishi and b["joutai_kbn"] == "OBSOLETE":
            return False
        ken = self.kensaku.lower()
        return not ken or ken in self.bop_text(b)

    def ichiran_rows(self) -> list[dict]:
        return [b for b in self.bops if self.ichiran_hit(b)]

    def v_ichiran(self):
        houjins = sorted({b["houjin_cd"] for b in self.bops})
        rows = self.ichiran_rows()

        def search(v: str):
            self.kensaku = v.strip()
            if self.kensaku:            # 当たった製品だけを開く
                self.hiraki = {b["seihin_bop_id"] for b in self.ichiran_rows()}
            self.draw()
            self.ctx.log("kousei-kensaku", {"q": self.kensaku, "kensuu": len(self.ichiran_rows())})

        def clear():
            self.kensaku, self.houjin, self.haishi = "", None, False
            self.hiraki = {b["seihin_bop_id"] for b in self.bops if b["joutai_kbn"] == "APPROVED"}
            self.draw()
            self.ctx.log("kousei-kensaku", {"q": "", "kensuu": len(self.ichiran_rows())})

        def set_houjin(h):
            self.houjin = h
            self.draw()

        def toggle_haishi():
            self.haishi = not self.haishi
            self.draw()

        def all_open(on: bool):
            self.hiraki = {b["seihin_bop_id"] for b in rows} if on else set()
            self.draw()

        q = C.text_input(self.kensaku, hint="検索（製品・品目・工程・装置型式）", on_submit=search, expand=True, key="ks_kensaku")
        kensaku_btns = [C.outline_button("検索", lambda: search(q.value or ""), width=96, height=46, key="ks_kensaku_btn",
                                         icon=ft.Icons.SEARCH),
                        C.button("条件を消す", clear, kind="text", width=120, height=46, key="ks_clear",
                                 disabled=not (self.kensaku or self.houjin or self.haishi))]
        fb = lambda t, on, sel, key: C.button(t, on, selected=sel, height=46, key=key)  # noqa: E731
        narabi = C.view_switch([n for _, n in NARABI], [k for k, _ in NARABI].index(self.narabi), self.set_narabi,
                               keys=["k_narabi_gyaku", "k_narabi_jun"])
        if C.is_fiori():
            # List report：上にフィルターバー（検索・法人・版の状態を1行。ラベル付きの欄）、表の上に「製品BOP（件数）」と
            # 表に効く操作
            def choose_houjin():
                C.choice_dialog(self.ctx, "法人", [{"value": "", "label": "すべて"}]
                                + [{"value": h, "label": f"法人{h}"} for h in houjins],
                                lambda v: set_houjin(v or None))

            def choose_haishi():
                def chosen(v):
                    self.haishi = v == "all"
                    self.draw()
                C.choice_dialog(self.ctx, "版の状態", [{"value": "", "label": "廃止の版を除く"},
                                                    {"value": "all", "label": "廃止の版も出す"}], chosen)

            filt = C.filter_bar([
                {"key": "houjin", "label": "法人", "value": f"法人{self.houjin}" if self.houjin else None,
                 "active": bool(self.houjin), "on_click": choose_houjin},
                {"key": "haishi", "label": "版の状態", "value": "廃止の版も出す" if self.haishi else "廃止の版を除く",
                 "active": self.haishi, "on_click": choose_haishi}],
                lead=[C.filter_field("検索", ft.Row([q, C.button("検索", lambda: search(q.value or ""), kind="outline",
                                                                  height=46, width=96, icon=ft.Icons.SEARCH,
                                                                  key="ks_kensaku_btn")],
                                                    spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER), expand=2)],
                on_clear=clear, clear_disabled=not (self.kensaku or self.houjin or self.haishi))
            bar = ft.Column([
                filt,
                C.list_toolbar("製品BOP", len(rows), actions=[
                    narabi,
                    C.button("すべて開く", lambda: all_open(True), kind="text", width=130, height=46, key="ks_open"),
                    C.button("すべて畳む", lambda: all_open(False), kind="text", width=130, height=46, key="ks_close")]
                    + ([C.primary_button("新規", self.shinki_bop, width=110, height=46, icon=ft.Icons.ADD, key="ks_shinki")]
                       if self.can_edit else []))], spacing=12)
        else:
            bar = ft.Column([
                ft.Row([q] + kensaku_btns + ([C.primary_button("新規", self.shinki_bop, width=110, height=46, icon=ft.Icons.ADD,
                                                               key="ks_shinki")] if self.can_edit else []),
                       spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Row([fb("すべての法人", lambda: set_houjin(None), self.houjin is None, "ks_h_all")]
                       + [fb(f"法人{h}", lambda hh=h: set_houjin(hh), self.houjin == h, f"ks_h_{h}") for h in houjins]
                       + [fb("廃止の版も出す", toggle_haishi, self.haishi, "ks_haishi"), ft.Container(expand=True),
                          C.outline_button("すべて開く", lambda: all_open(True), width=120, height=46, key="ks_open"),
                          C.outline_button("すべて畳む", lambda: all_open(False), width=120, height=46, key="ks_close")],
                       spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Row([ft.Icon(ft.Icons.SWAP_VERT, size=20, color=T.SUB),
                        C.txt(NARABI_UE[self.narabi], T.FS_SUB, color=T.SUB, bold=True, expand=True), narabi],
                       spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)], spacing=8)
        self.parts["ichiran"]["head"].content = self.ichiran_head()
        body: list[ft.Control] = []
        for b in rows:
            opened = b["seihin_bop_id"] in (self.hiraki or set())
            body.append(self.ichiran_seihin(b, opened))
            if not opened:
                continue
            motos = kousei.moto_bop(self.bops, b)   # 元になる中間品の製品BOP（遡り）
            if self.narabi == "jun":
                # 作る順：先に作る元の中間品（いちばん遠い元から）を製品の工程の前に出す。製品自身の工程の前に区切りの行を
                # 入れる（番号が中間品と同じ 10 から始まるので、中間品の続きに読めないように）
                for m in reversed(motos):
                    self.ichiran_moto(b, m, body)
                if motos:
                    body.append(self.ichiran_kugiri(b))
                self.ichiran_usages(b, body)
            else:
                self.ichiran_usages(b, body)
                for m in motos:
                    self.ichiran_moto(b, m, body)
        if not rows:
            jouken = [f"検索「{self.kensaku}」" if self.kensaku else "", f"法人{self.houjin}" if self.houjin else "",
                      "" if self.haishi else "廃止の版は除く"]
            body.append(C.empty_state("当てはまる製品がありません（" + "・".join(x for x in jouken if x) + "）"))
        self.fill(bar, body)

    def ichiran_head(self) -> ft.Control:
        cell = lambda c, w: ft.Container(c, expand=w)  # noqa: E731
        return ft.Row([cell(C.txt(n, T.FS_SMALL, color=T.SUB, bold=True), w) for n, w in ichiran_cols(self.narabi)], spacing=12)

    def ichiran_moto(self, b: dict, m: dict, body: list):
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
            bgcolor=T.PANEL_BG, border=T.border_bottom()))     # 選択中の色（SELECTED_BG）と取り違えない
        self.ichiran_usages(mb, body)

    def ichiran_kugiri(self, b: dict) -> ft.Control:
        """作る順の一覧で、元の中間品の工程の後に置く、製品自身の工程の区切りの行。"""
        return ft.Container(
            ft.Row([ft.Icon(ft.Icons.INVENTORY_2_OUTLINED, size=20, color=T.SUB), C.badge("この製品の工程", "neutral"),
                    C.txt(_hin(b), T.FS_BODY, bold=True), C.txt(b["hinmoku_mei"], T.FS_BODY, expand=True)],
                   spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding.only(left=6, right=4, top=6, bottom=6), bgcolor=T.PANEL_BG, border=T.border_bottom(),
            key=f"ks_kugiri_{b['seihin_bop_id']}")

    def ichiran_usages(self, b: dict, body: list):
        """一覧：製品BOP の工程グループと工程の行（並びの切替に合わせる）。"""
        multi = len(b["shiyou_kasho"]) > 1
        for u in self.jun(b["shiyou_kasho"]):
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
            for s in self.jun(u["steps"]):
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

    @staticmethod
    def step_text(s: dict) -> str:
        parts = [s["koutei_cd"], s["koutei_mei"] or ""]
        for w in s["tounyuu"] + s["sanshutsu"]:
            parts += [w["itm_cd"], w["sub1"] or "", w["hinmoku_mei"] or ""]
        for k in s["souchi_katashiki"]:
            parts += [k["souchi_katashiki_cd"], k["souchi_katashiki_mei"] or ""] + [x["souchi_cd"] for x in k["souchi"]]
        return " ".join(parts).lower()

    def ichiran_step(self, u: dict, s: dict) -> ft.Control:
        ken = self.kensaku.lower()
        hit = lambda w: bool(ken) and ken in f"{w['itm_cd']} {w['sub1'] or ''} {w['hinmoku_mei'] or ''}".lower()  # noqa: E731
        ins = [(f"{_hin(w)} {w['hinmoku_mei']}　{C.fmt_qty(w['kousei_suuryou'])} {w['kijun_tani']}", w["shuzai"] or hit(w),
                T.PRIMARY_DARK if hit(w) else (T.TEXT if w["shuzai"] else T.SUB)) for w in s["tounyuu"]]
        outs: list = []
        for w in s["sanshutsu"]:
            r = w["sanshutsu_hiritsu"]
            outs.append((f"{_hin(w)} {w['hinmoku_mei']}" + (f"　比率 {C.fmt_qty(r)}" if r is not None and r != 1 else "")
                         + f"　{w['kijun_tani']}", True, T.PRIMARY_DARK if hit(w) else T.TEXT))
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
        io = [_lines(ins), _lines(outs)] if self.narabi == "jun" else [_lines(outs), _lines(ins)]
        cells = [first] + io + [_lines(kat), _lines(hy)]
        atari = bool(ken) and ken in self.step_text(s)     # 検索で当たった工程の行に地を付ける
        return ft.Container(ft.Row([ft.Container(c, expand=w) for c, (_n, w) in zip(cells, ichiran_cols(self.narabi))],
                                   spacing=12, vertical_alignment=ft.CrossAxisAlignment.START),
                            padding=ft.Padding.symmetric(horizontal=10, vertical=8), border=T.border_bottom(),
                            bgcolor=T.SELECTED_BG if atari else None, key=f"ks_step_{u['bop_shiyou_kasho_id']}_{s['koutei_group_step_id']}"
                            if atari else None)

    def shinki_bop(self):
        def go():
            self.view, self.kekka = "seihin", None
            self.f_bop_shinki()
        self.guard(go)

    # ---------------- 製品の構成
    def choose_seihin(self):
        items = [{"value": b["seihin_bop_id"], "label": f"{_hin(b)}　{b['hinmoku_mei']}", "kbn": b["joutai_kbn"],
                  "sub": f"法人{b['houjin_cd']}　{_han_bun(b['han'], b['joutai_kbn'])}"} for b in self.bops]
        C.choice_dialog(self.ctx, "製品BOP を選ぶ", items, self.open_bop, height=460, search=True,
                        kakusu=("廃止の版も出す", lambda i: i.get("kbn") == "OBSOLETE"))

    def shinki_chuu(self) -> bool:
        """新しい製品BOP を入力しているところか（左の木は空にする）。"""
        return bool(self.form) and self.form["table"] == "M_SEIHIN_BOP" and self.form["id"] is None

    def v_seihin(self):
        b = self.bop
        if C.is_fiori() and (self.shinki_chuu() or not b):
            # 新規の入力中は左の列を空のページにする（別の製品の木を残さない）。製品BOP が無いときは右に作る操作
            self.fill(None, [], self.panel(lambda: C.object_page(
                C.object_header("製品BOP", actions=[self.hbtn("新しい製品BOP を作る", lambda: self.guard(self.f_bop_shinki), kind="primary",
                                                               key="kb_shinki")] if self.can_edit else None), [])),
                page=C.empty_page("新しい製品BOP を作成中" if self.form else "製品BOP がありません"))
            return
        if self.shinki_chuu() or not b:
            self.fill(None, [C.empty_state("新しい製品BOP を作成中" if self.form else "製品BOP がありません")]
                      + ([C.primary_button("新しい製品BOP を作る", lambda: self.guard(self.f_bop_shinki), key="kb_shinki")]
                         if self.can_edit and not self.form else []), self.panel(lambda: ft.Column([])))
            return
        self.nodes = {("bop",): {"kind": "bop"}}

        def set_sub(i):
            def go():
                self.sub = ("nagare", "buzai")[i]
                self.draw()
            self.guard(go)

        if C.is_fiori():
            # 製品の切替は品目コードを表題に、名前と版・状態を補足に（狭い列でも名前が切れにくい）
            seihin = C.button(_hin(b), self.choose_seihin, height=T.BTN_H, expand=True,
                              icon=ft.Icons.UNFOLD_MORE, key="kb_seihin",
                              sub=f"{b['hinmoku_mei']}　{_han_bun(b['han'], b['joutai_kbn'])}")
        else:
            seihin = C.button(f"{_hin(b)}　{b['hinmoku_mei']}", self.choose_seihin, height=T.BTN_H,
                              expand=True, icon=ft.Icons.UNFOLD_MORE,
                              sub=f"{_han_bun(b['han'], b['joutai_kbn'])}", key="kb_seihin")
        top = ft.Column([
            ft.Row([seihin,
                    C.view_switch(["工程の流れ", "部材表"], 0 if self.sub == "nagare" else 1, set_sub, keys=["kb_nagare", "kb_buzai"])],
                   spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            self.narabi_bar()], spacing=6)
        tree = self.seihin_tree(b)      # 部材表のときも、右の欄が行を引けるよう木は作る
        if self.sel not in self.nodes:
            self.sel = ("bop",)
            tree = self.seihin_tree(b)
        self.fill(top, [self.buzai_table(b)] if self.sub == "buzai" else tree, self.panel(self.p_seihin))

    def seihin_tree(self, b: dict) -> list[ft.Control]:
        """製品の構成の木。作る順のときは、先に作る元の中間品（いちばん遠い元から）を製品の上に出す。"""
        head = self.tree_row(("bop",), 0, ft.Icons.INVENTORY_2_OUTLINED, f"{_hin(b)}　{b['hinmoku_mei']}",
                             bold=True, badges=[C.badge(f"版{b['han']}", "neutral"), _joutai(b["joutai_kbn"])]
                             + ([C.badge(f"見直す {len(b['kakunin'])}", "warn")] if b["kakunin"] and b["joutai_kbn"] != "OBSOLETE"
                                else []),
                             sub=f"法人{b['houjin_cd']}　適用開始 {b['tekiyou_kaishi_bi'] or '—'}")
        mine: list[ft.Control] = [head]
        self.usage_rows(b, mine)
        self.seni_rows(b, mine)
        motos = kousei.moto_bop(self.bops, b)
        moto_rows: list[ft.Control] = []
        if motos:
            moto_rows.append(ft.Container(C.txt("元になる中間品（先に作る）" if self.narabi == "jun" else "元になる中間品（遡り）",
                                                T.FS_SMALL, color=T.SUB, bold=True),
                                          padding=ft.Padding.only(left=6, top=18 if self.narabi != "jun" else 4, bottom=4)))
        for m in (reversed(motos) if self.narabi == "jun" else motos):
            mb = m["bop"]
            key = ("mb", mb["seihin_bop_id"])
            self.nodes[key] = {"kind": "mb", "m": m, "moto": mb}
            moto_rows.append(self.tree_row(key, 0, ft.Icons.SUBDIRECTORY_ARROW_RIGHT, f"{_hin(mb)}　{mb['hinmoku_mei']}", bold=True,
                                           icon_color=T.PRIMARY, badges=[C.badge("元の中間品", "primary")],
                                           sub=_moto_sub(m, self.bops),
                                           trailing=C.button("構成を開く", lambda i=mb["seihin_bop_id"]: self.open_bop(i),
                                                             kind="text", height=40, width=120,
                                                             key=f"kb_moto_{mb['seihin_bop_id']}")))
            self.usage_rows(mb, moto_rows, moto=mb)
        if self.narabi == "jun" and motos:
            return moto_rows + [ft.Container(height=14)] + mine
        return mine + moto_rows

    def usage_rows(self, b: dict, rows: list, moto: dict | None = None):
        """製品の構成の木：工程グループ（使用箇所）と、その中の工程・品目などの行。moto＝元になる中間品の製品BOP の行
        （右の欄はその製品BOP の中身を出す）。"""
        ex = {"moto": moto} if moto else {}
        multi = len(b["shiyou_kasho"]) > 1
        mi = self.minaosu(b)
        for u in self.jun(b["shiyou_kasho"]):
            uid = u["bop_shiyou_kasho_id"]
            ukey = ("u", uid)
            self.nodes[ukey] = {"kind": "u", "u": u, **ex}
            opened = uid not in self.tojita

            def toggle(e, i=uid):
                self.tojita ^= {i}
                self.draw()

            rows.append(self.tree_row(ukey, 1, ft.Icons.LAYERS_OUTLINED, f"{u['shiyou_jun']}　{u['koutei_group_mei']}", bold=True,
                                      badges=[C.badge("見直す", "warn")] if (uid, None) in mi else None,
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

    def minaosu(self, b: dict) -> set:
        """見直す点のある場所 {(使用箇所 ID, ステップ ID または None)}（木の行に「見直す」の札。廃止の版は出さない）。"""
        if b["joutai_kbn"] == "OBSOLETE":
            return set()
        return {(x["bop_shiyou_kasho_id"], x["koutei_group_step_id"]) for x in b.get("kakunin_ichi") or []
                if x["bop_shiyou_kasho_id"]}

    def seihin_steps(self, b: dict, u: dict, rows: list, moto: dict | None = None):
        uid = u["bop_shiyou_kasho_id"]
        ex = {"moto": moto} if moto else {}
        mi = self.minaosu(b)
        for s in self.jun(u["steps"]):
            sid = s["koutei_group_step_id"]
            skey = ("s", uid, sid)
            self.nodes[skey] = {"kind": "s", "u": u, "s": s, **ex}
            badges = [C.badge("見直す", "warn")] if (uid, sid) in mi else []
            if s["step_shubetsu_kbn"] != "INHOUSE":
                badges.append(C.badge(label("STEP_SHUBETSU_KBN", s["step_shubetsu_kbn"]), "warn"))
            h = _henka_text(s["henka"])
            if h:
                badges.append(C.badge(h[0], h[1]))
            rows.append(self.tree_row(skey, 2, ft.Icons.SETTINGS_OUTLINED, f"{s['step_no']}　{s['koutei_mei']}", bold=True,
                                      badges=badges,
                                      sub=f"{s['jisshi_kyoten_cd']} {s['jisshi_kyoten_mei']}" + ("（この工程だけ別の拠点）"
                                                                                                 if s["uwagaki"] else "")))
            outs, ins = [], []
            for w in s["sanshutsu"]:
                key = ("w", w["bop_hinmoku_wariate_id"])
                self.nodes[key] = {"kind": "w", "u": u, "s": s, "w": w, "io": "OUT", **ex}
                r = w["sanshutsu_hiritsu"]
                outs.append(self.tree_row(key, 3, ft.Icons.LOGOUT, f"{_hin(w)}　{w['hinmoku_mei']}", icon_color=T.GREEN,
                                          badges=[C.badge("産出", "ok")],
                                          trailing=(f"比率 {C.fmt_qty(r)}　" if r is not None and r != 1 else "") + w["kijun_tani"]))
            for w in s["tounyuu"]:
                key = ("w", w["bop_hinmoku_wariate_id"])
                self.nodes[key] = {"kind": "w", "u": u, "s": s, "w": w, "io": "IN", **ex}
                ins.append(self.tree_row(key, 3, ft.Icons.LOGIN, f"{_hin(w)}　{w['hinmoku_mei']}",
                                         icon_color=T.PRIMARY if w["shuzai"] else T.SUB,
                                         badges=[C.badge("投入" if w["shuzai"] else "部材", "primary" if w["shuzai"] else "neutral")],
                                         trailing=f"{C.fmt_qty(w['kousei_suuryou'])} {w['kijun_tani']}"))
            rows += (ins + outs) if self.narabi == "jun" else (outs + ins)   # 作る順は投入・部材が先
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
                                          badges=[C.badge(f"{_han_bun(x['han'], x['joutai_kbn'])}",
                                                          JOUTAI_BADGE.get(x["joutai_kbn"], "neutral"))],
                                          trailing=(f"{C.fmt_qty(x['hyoujun_jikan_fun'])}分・" if x["hyoujun_jikan_fun"] is not None
                                                    else "") + f"手順 {len(x['tejun'])}"))
            for x in s["kensa_kikaku"]:
                key = ("ke", uid, sid, x["kensa_kikaku_id"])
                self.nodes[key] = {"kind": "ke", "u": u, "s": s, "x": x, **ex}
                rows.append(self.tree_row(key, 3, ft.Icons.FACT_CHECK_OUTLINED, f"検査規格　{_hin(x)}",
                                          badges=[C.badge(f"{_han_bun(x['han'], x['joutai_kbn'])}",
                                                          JOUTAI_BADGE.get(x["joutai_kbn"], "neutral"))],
                                          trailing=f"項目 {x['koumoku_suu']}"))

    def buzai_table(self, b: dict) -> ft.Control:
        """部材表。元になる中間品の製品BOP があれば、その部材表も続ける（遡り。作る順なら先に作る元を上に）。"""
        motos = kousei.moto_bop(self.bops, b)
        if not motos:
            return ft.Column([self.buzai_one(b)], spacing=8)
        own = [self.buzai_one(b)]
        others: list[ft.Control] = []
        for m in (reversed(motos) if self.narabi == "jun" else motos):
            mb = m["bop"]
            others.append(ft.Container(ft.Row([ft.Icon(ft.Icons.SUBDIRECTORY_ARROW_RIGHT, size=20, color=T.PRIMARY),
                                                C.badge("元の中間品", "primary"),
                                                C.txt(f"{_hin(mb)}　{mb['hinmoku_mei']}", T.FS_BODY, bold=True),
                                                C.txt(_moto_sub(m, self.bops), T.FS_SMALL, color=T.SUB, expand=True)],
                                               spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                                       padding=ft.Padding.only(top=14, bottom=2)))
            others.append(self.buzai_one(mb))
        if self.narabi == "jun":
            seihin = ft.Container(ft.Row([ft.Icon(ft.Icons.INVENTORY_2_OUTLINED, size=20, color=T.SUB),
                                          C.txt(f"{_hin(b)}　{b['hinmoku_mei']}", T.FS_BODY, bold=True)], spacing=8),
                                  padding=ft.Padding.only(top=14, bottom=2))
            return ft.Column(others + [seihin] + own, spacing=8)
        return ft.Column(own + others, spacing=8)

    def buzai_one(self, b: dict) -> ft.Control:
        mei = {"BUZAI": ("部材", "neutral"), "SHUZAI": ("流す品目", "primary"), "SANSHUTSU": ("産出品", "ok")}
        t = C.Table([("種類", 96), ("品目", 4), ("投入する工程（順番-工程）・数量", 5), ("製品1あたり", 2), ("産出する工程", 4)],
                    scroll=False)
        rows = []
        xs = kousei.buzai_hyou(b)
        if self.narabi != "jun":         # 製品から：出来る品目 → 流す品目 → 部材
            order = {"SANSHUTSU": 0, "SHUZAI": 1, "BUZAI": 2}
            xs = sorted(xs, key=lambda x: order[x["shurui"]])
        jun = (lambda v: v) if self.narabi == "jun" else (lambda v: list(reversed(v)))  # noqa: E731
        for x in xs:
            rows.append([ft.Row([C.badge(*mei[x["shurui"]])], tight=True),
                         ft.Column([C.txt(_hin(x), T.FS_BODY, bold=True),
                                    C.txt(f"{x['hinmoku_mei']}　{x['kijun_tani']}", T.FS_SMALL, color=T.SUB)], spacing=0, tight=True),
                         _lines([f"{i['basho']}　{C.fmt_qty(i['kousei_suuryou'])} {x['kijun_tani']}" for i in jun(x["tounyuu"])]),
                         C.txt(f"{C.fmt_qty(x['seihin_atari'])} {x['kijun_tani']}" if x["seihin_atari"] is not None
                               else ("—" if x["shurui"] != "BUZAI" else "求められない"), T.FS_SUB,
                               color=T.TEXT if x["seihin_atari"] is not None else T.FAINT),
                         _lines([o["basho"] + (f"　比率 {C.fmt_qty(o['sanshutsu_hiritsu'])}"
                                               if o["sanshutsu_hiritsu"] is not None and o["sanshutsu_hiritsu"] != 1 else "")
                                 for o in jun(x["sanshutsu"])])])
        t.set_rows(rows, empty_text="品目の割当がありません")
        return t.control

    # ---------------- 右の欄
    def panel(self, detail) -> ft.Control:
        if self.form:
            return self.form_panel()
        body = detail()
        if self.err and not C.is_fiori():   # SAP Fiori風は fpage が見出しの直下に出す
            body.controls.append(C.error_to_panel(self.err))
        return body

    def field_err(self) -> tuple[str | None, str | None]:
        """業務エラーが入力欄の1つの話なら、その欄の列と文（必須・値の誤り）。"""
        f, e = self.form, self.err
        if not f or e is None or getattr(e, "code", None) not in ("HOSHU_HISSU", "HOSHU_ATAI_FUSEI"):
            return None, None
        koumoku = (getattr(e, "detail", None) or {}).get("koumoku")
        try:
            jp = {c["col"]: c["jp"] for c in hoshu.hoshu_meta(f["table"])["columns"]}
        except Exception:  # noqa: BLE001
            return None, None
        col = next((fd["col"] for fd in f["fields"] if jp.get(fd["col"]) == koumoku), None)
        if not col:
            return None, None
        return col, ("入れてください" if e.code == "HOSHU_HISSU" else e.message)

    def form_panel(self) -> ft.Control:
        f = self.form
        ctrls: list[ft.Control] = []
        focus = True
        err_col, err_text = self.field_err()
        for fd in f["fields"]:
            col = fd["col"]
            lab = fd["jp"] + ("（必須）" if fd.get("required") else "")
            v = f["vals"].get(col, "")
            bad = col == err_col
            if fd["kind"] == "choice" and C.is_smartcraft():
                # SmartCraft風：選ぶ欄も入力欄と同じ形（枠線にラベルが浮く欄）
                ctl = C.float_field(lab, f["labels"].get(col) or (v if v else "選ぶ"), (lambda x=fd: self.form_choose(x)),
                                    active=bool(v), key=f"f_{col}")
            elif fd["kind"] == "choice":
                ctl = C.button(f["labels"].get(col) or (v if v else "選ぶ"), (lambda x=fd: self.form_choose(x)),
                               selected=bool(v), height=48, key=f"f_{col}")
                if bad:
                    ctl.border = T.border_all(T.RED, 2)
            elif fd["kind"] == "multi":
                ctl = ft.TextField(value=v, multiline=True, min_lines=2, max_lines=6, text_size=T.FS_BODY,
                                   border_color=T.RED if bad else T.LINE_STRONG, focused_border_color=T.PRIMARY,
                                   border_radius=T.RADIUS,
                                   bgcolor=T.SURFACE, content_padding=ft.Padding.symmetric(horizontal=12, vertical=12),
                                   key=f"f_{col}",
                                   on_change=lambda e, c=col: self.field_changed(c, e.control.value or ""))
            else:
                num = fd["kind"] in ("int", "num")
                ctl = C.text_input(v, hint={"date": "YYYY-MM-DD"}.get(fd["kind"], ""),
                                   size=T.FS_BODY, key=f"f_{col}", autofocus=focus and not v,
                                   keyboard=ft.KeyboardType.NUMBER if num else ft.KeyboardType.TEXT,
                                   on_change=lambda val, c=col: self.field_changed(c, val))
                if bad:
                    ctl.border_color = T.RED
                focus = False
                tani = f["tani"].get(fd["tani"]) if fd.get("tani") else None
                if tani:            # 数量の単位（選んだ品目の基準単位）を欄の右に
                    ctl.expand = True
                    ctl = ft.Row([ctl, C.txt(tani, T.FS_BODY, color=T.SUB, bold=True)], spacing=8,
                                 vertical_alignment=ft.CrossAxisAlignment.CENTER)
            parts: list[ft.Control] = [ctl] if fd["kind"] == "choice" and C.is_smartcraft() else \
                [C.txt(lab, T.FS_SMALL, color=T.RED if bad else T.SUB, bold=bad), ctl]
            note = fd.get("note")
            if note:
                n = note(f["vals"], f["kbn"].get(col))
                if n is not None:
                    parts.append(ft.Row([n], tight=True))
            if bad:
                msg = C.txt(err_text, T.FS_SMALL, color=T.RED, bold=True)
                parts.append(msg)
                self.ferr_ctrls = {"col": col, "label": parts[0] if parts[0] is not ctl else None, "ctl": ctl, "msg": msg}
            ctrls.append(ft.Column(parts, spacing=2, tight=True))
        # 項目の話のエラーは欄の下に出し、下の帯は要約だけにする
        err_panel = (C.message_panel("入力を確かめてください（1件）", "ERROR") if err_col
                     else (C.error_to_panel(self.err) if self.err else None))
        if err_col:
            err_panel = ft.Container(err_panel)
            self.ferr_ctrls["panel"] = err_panel
        if C.is_fiori():
            # Object page（編集中）：見出し（対象の場所・編集中の札。削除は見出しの右）、エラーは見出しの直下、
            # 項目のセクション、フッターは「やめる／保存」だけ
            acts: list[ft.Control] = []
            if f["sakujo"]:
                tb, rid, mei, *ek = f["sakujo"]
                acts.append(self.hbtn("削除", lambda: self.ask_sakujo(tb, rid, mei, select=self.gsel if self.view == "group"
                                                                    else self.sel, eikyou="".join(ek)), kind="danger",
                                      key="f_sakujo"))
            return C.object_page(C.object_header(f["title"], sub=f.get("basho"), tags=[C.badge("編集中", "primary")],
                                                 actions=acts or None),
                                 [C.obj_section("項目", ft.Column(ctrls, spacing=10, tight=True))],
                                 top=[err_panel] if err_panel else None,
                                 footer=C.footer_bar([C.outline_button("やめる", self.form_yameru, width=110, key="f_yameru"),
                                                      C.primary_button("保存", self.form_hozon, height=T.BTN_H, width=120,
                                                                       key="f_hozon")]))
        foot: list[ft.Control] = []
        if err_panel:
            foot.append(err_panel)
        foot.append(ft.Row([C.outline_button("やめる", self.form_yameru, width=110, key="f_yameru"),
                            C.primary_button("保存", self.form_hozon, height=T.BTN_H, expand=True, key="f_hozon")], spacing=8))
        if f["sakujo"]:
            tb, rid, mei, *ek = f["sakujo"]
            foot.append(C.button("削除", lambda: self.ask_sakujo(tb, rid, mei, select=self.gsel if self.view == "group"
                                                               else self.sel, eikyou="".join(ek)), kind="danger",
                                 key="f_sakujo"))
        head: list[ft.Control] = [C.txt(f["title"], T.FS_H2 - 2, bold=True)]
        if f.get("basho"):      # どの製品・版・工程の話か
            head.append(C.txt(f["basho"], T.FS_SMALL, color=T.SUB))
        return ft.Column([ft.Column(head, spacing=0, tight=True),
                          ft.Column(ctrls, spacing=10, scroll=ft.ScrollMode.AUTO, expand=True)] + foot, spacing=10)

    def field_changed(self, col: str, val: str):
        """入力欄の値が変わった：値を覚え、その欄に「入れてください」などが出ていれば消す（画面は作り直さない。入力中の
        フォーカスを保つため、色と表示だけを変える）。"""
        if not self.form:
            return
        self.form["vals"][col] = val
        fe = getattr(self, "ferr_ctrls", None)
        if not (self.err and fe and fe.get("col") == col and self.field_err()[0] == col):
            return
        self.err = None
        lab, ctl = fe.get("label"), fe.get("ctl")
        if lab is not None:
            lab.color, lab.weight = T.SUB, None
        if isinstance(ctl, ft.Row):      # 単位つきの欄（入力欄＋単位）
            ctl = next((x for x in ctl.controls if isinstance(x, ft.TextField)), ctl)
        if isinstance(ctl, ft.TextField):
            ctl.border_color = T.LINE_STRONG if ctl.multiline else (T.FIELD_LINE or T.LINE_STRONG)
        fe["msg"].visible = False
        if fe.get("panel") is not None:
            fe["panel"].visible = False
        self.ferr_ctrls = None
        for c in (lab, ctl, fe["msg"], fe.get("panel")):
            try:
                if c is not None:
                    c.update()
            except Exception:  # noqa: BLE001  (画面に出ていない)
                pass

    def kyoutsuu_ku(self, what: str, n: int, btns: list) -> list[ft.Control]:
        """版を持たない操作（全製品に共通）の区画：見出しと、効く製品BOP の数、操作（DESIGN_NOTES 241）。"""
        if not btns:
            return []
        return [ft.Container(ft.Column([
            ft.Row([ft.Icon(ft.Icons.PUBLIC, size=18, color=T.SUB), C.txt("全製品に共通", T.FS_SMALL, color=T.SUB, bold=True),
                    C.txt(f"{what}を使う製品BOP {n} 件に効く", T.FS_SMALL, color=T.SUB, expand=True)],
                   spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER)] + btns, spacing=6, tight=True),
            padding=ft.Padding.only(top=8), border=ft.Border.only(top=ft.BorderSide(1, T.LINE)))]

    def _panel(self, title: str, sub: str | None, kvs: list, btns: list, extra: list | None = None) -> ft.Column:
        """標準・SmartHR風・SmartCraft風の右の欄（SAP Fiori風は fp_seihin・fp_group の Object page）。"""
        if self.kekka:      # 承認の結果（次の手）を右の欄の上に残す
            kvs = [C.status_line(self.kekka[0], self.kekka[1], size=T.FS_SUB, wrap=True)] + list(kvs)
        head: list[ft.Control] = [C.txt(title, T.FS_H2 - 2, bold=True)]
        if sub:
            head.append(C.txt(sub, T.FS_SMALL, color=T.SUB))
        return ft.Column([ft.Column(head, spacing=0, tight=True),
                          ft.Column(kvs + (extra or []), spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)] + btns, spacing=10)

    def sakusei_chuu(self, table: str, x: dict) -> dict | None:
        """同じ対象（製品BOP は品目、工程グループは法人＋コード）のほかの作成中の版（作成中の版は対象ごとに1つ。DESIGN_NOTES 251）。"""
        if table == "M_SEIHIN_BOP":
            return next((b for b in self.bops if b["hinmoku_id"] == x["hinmoku_id"] and b["joutai_kbn"] == "DRAFT"
                         and b["seihin_bop_id"] != x["seihin_bop_id"]), None)
        return next((g for g in self.groups if (g["houjin_id"], g["koutei_group_cd"]) == (x["houjin_id"], x["koutei_group_cd"])
                     and g["joutai_kbn"] == "DRAFT" and g["koutei_group_id"] != x["koutei_group_id"]), None)

    def han_sousa(self, table: str, x: dict) -> tuple[str, object]:
        """承認済・廃止の版の主操作：作成中の版があれば「作成中の版N を開く」、無ければ「新しい版を作る」（DESIGN_NOTES 251）。"""
        d = self.sakusei_chuu(table, x)
        if d:
            if table == "M_SEIHIN_BOP":
                return f"作成中の版{d['han']} を開く", lambda: self.open_bop(d["seihin_bop_id"])
            return f"作成中の版{d['han']} を開く", lambda: self.open_group(d["koutei_group_id"])
        rid = x["seihin_bop_id"] if table == "M_SEIHIN_BOP" else x["koutei_group_id"]
        return KOTEI_HAN[table], lambda: self.han_shinki(table, rid)

    def hy_sousa(self, u: dict, s: dict, x: dict) -> tuple[str, object]:
        """承認済の作業標準の主操作：同じ品目×工程の作成中の版があれば「作成中の版N を開く」（DESIGN_NOTES 251）。"""
        d = next((h for h in s["sagyou_hyoujun"] if h["hinmoku_id"] == x["hinmoku_id"] and h["joutai_kbn"] == "DRAFT"
                  and h["sagyou_hyoujun_id"] != x["sagyou_hyoujun_id"]), None)
        if d:
            return f"作成中の版{d['han']} を開く", lambda: self.pick(("hy", u["bop_shiyou_kasho_id"], s["koutei_group_step_id"],
                                                                     d["sagyou_hyoujun_id"]))
        return "作業標準の新しい版を作る", lambda: self.hyoujun_han(x)

    def _kotei(self, table: str, x: dict, joutai: str) -> list[ft.Control]:
        """承認済・廃止の版の右の欄：直せない理由と「新しい版」（作成中の版があれば「作成中の版N を開く」）。"""
        out: list[ft.Control] = [C.status_line(_kotei_bun(joutai), "info", size=T.FS_SUB)]
        if self.can_edit:
            t, fn = self.han_sousa(table, x)
            out.append(C.primary_button(t, fn, height=T.BTN_H, key="kb_han"))
        return out

    # 右の欄の項目（標準・SAP Fiori風で共用）
    def kv_usage(self, u: dict) -> list[ft.Control]:
        return [_kv("順番", str(u["shiyou_jun"])),
                _kv("工程グループ", ft.Row([C.txt(f"{u['koutei_group_cd']} 版{u['koutei_group_han']}", T.FS_BODY),
                                            _joutai(u["koutei_group_joutai_kbn"])], spacing=8)),
                _kv("実施拠点", f"{u['kitei_jisshi_kyoten_cd']} {u['kitei_jisshi_kyoten_mei']}"),
                _kv("標準LT", f"{C.fmt_qty(u['hyoujun_lt'])} 日" if u["hyoujun_lt"] is not None else None)]

    def kv_step(self, s: dict) -> list[ft.Control]:
        h = _henka_text(s["henka"])
        return [_kv("工程", f"{s['koutei_cd']}　{label('KOUTEI_KBN', s['koutei_kbn'])}"),
                _kv("種別", label("STEP_SHUBETSU_KBN", s["step_shubetsu_kbn"])
                    + (f"（{label('SHIKYUU_KEITAI_KBN', s['shikyuu_keitai_kbn'])}支給）" if s["shikyuu_keitai_kbn"] else "")),
                _kv("実施拠点", f"{s['jisshi_kyoten_cd']} {s['jisshi_kyoten_mei']}" + ("（この工程だけ別の拠点）" if s["uwagaki"] else "")),
                _kv("変化", ft.Row([C.badge(h[0], h[1])], tight=True) if h else "品目・単位は変わらない")]

    @staticmethod
    def kv_wariate(w: dict, io: str) -> list[ft.Control]:
        kvs = [_kv("品目", f"{_hin(w)}　{w['hinmoku_mei']}", bold=True), _kv("品目区分", label("HINMOKU_KBN", w["hinmoku_kbn"])),
               _kv("基準単位", w["kijun_tani"])]
        if io == "IN":
            return kvs + [_kv("構成数量", f"{C.fmt_qty(w['kousei_suuryou'])} {w['kijun_tani']}（投入1あたり）"),
                          _kv("扱い", "投入（この工程に流すロットの品目）" if w["shuzai"] else "部材（現品票をスキャンして使う）")]
        return kvs + [_kv("産出比率", C.fmt_qty(w["sanshutsu_hiritsu"])), _kv("標準歩留", C.fmt_qty(w["hyoujun_budomari"]))]

    @staticmethod
    def kv_seni(r: dict) -> list[ft.Control]:
        return [_kv("どこから", f"{r['moto_shiyou_jun']} {r['moto_koutei_group_mei']}"),
                _kv("どこへ", f"{r['saki_shiyou_jun']} {r['saki_koutei_group_mei']}"),
                _kv("入る工程", f"{r['saki_step_no']} {r['saki_koutei_mei']}" if r["saki_step_id"] else "最初の工程"),
                _kv("種別", label("M_BOP_SENI.SENI_SHUBETSU_KBN", r["seni_shubetsu_kbn"]))]

    @staticmethod
    def kv_gstep(s: dict) -> list[ft.Control]:
        return [_kv("工程", f"{s['koutei_cd']}　{label('KOUTEI_KBN', s['koutei_kbn'])}"),
                _kv("種別", label("STEP_SHUBETSU_KBN", s["step_shubetsu_kbn"])),
                _kv("支給形態", label("SHIKYUU_KEITAI_KBN", s["shikyuu_keitai_kbn"]) or None),
                _kv("装置型式", "、".join(k["souchi_katashiki_cd"] for k in s["souchi_katashiki"]) or "使わない")]

    # ---------------- 右の欄（SAP Fiori風：Object page）
    # 対象への操作（承認・直す・新しい版・削除）は見出しの右（強調は1つ）、子を足す操作はその子のセクションの右上、
    # フッターは入力中の「やめる／保存」だけ。承認の結果・業務エラー・見直す点は見出しの直下（object_page の top）。
    @staticmethod
    def hbtn(text: str, fn, *, kind: str = "outline", key: str, icon=None) -> ft.Control:
        """見出しの右の操作ボタン（文字の幅）。"""
        return C.button(text, fn, kind=kind, height=T.BTN_H - 8, size=T.FS_SUB, icon=icon, key=key)

    @staticmethod
    def sbtn(text: str, fn, *, key: str, icon=ft.Icons.ADD) -> ft.Control:
        """セクションの右上の「足す」ボタン。"""
        return C.button(text, fn, kind="text", height=T.BTN_H - 8, size=T.FS_SUB, icon=icon, key=key)

    @staticmethod
    def sacts(acts: list) -> list | None:
        """セクションの右上の操作が2つ以上なら、題と幅を分け合って折り返す（狭い列で題が縦に潰れない）。"""
        if len(acts) < 2:
            return acts or None
        for a in acts:      # 折り返す行の中では alignment のあるボタンが横いっぱいに広がるので外す
            a.alignment = None
        return [ft.Container(ft.Row(acts, spacing=4, run_spacing=0, wrap=True, alignment=ft.MainAxisAlignment.END),
                             expand=1)]

    def frow(self, key: tuple, title: str, *, sub: str | None = None, trailing=None, badges: list | None = None) -> ft.Control:
        """セクションの中の行（押すとその行を木で選ぶ）。"""
        t = ft.Row([C.txt(title, T.FS_SUB, bold=True, expand=True)] + list(badges or []), spacing=6,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return C.list_row(t, subtitle=sub, trailing=trailing if trailing is None or isinstance(trailing, ft.Control)
                          else C.txt(trailing, T.FS_SUB, color=T.SUB), height=44,
                          on_click=lambda k=key: self.pick(k), key="fs_" + "_".join(str(x) for x in key))

    @staticmethod
    def kyoutsuu_note(what: str, n: int) -> ft.Control:
        """版を持たない付帯情報の注記（全製品に共通。効く製品BOP の数。DESIGN_NOTES 241）。"""
        return ft.Row([ft.Icon(ft.Icons.PUBLIC, size=18, color=T.SUB),
                       C.txt(f"全製品に共通　{what}を使う製品BOP {n} 件に効く", T.FS_SMALL, color=T.SUB, expand=True)],
                      spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    @staticmethod
    def nashi(text: str = "ありません") -> ft.Control:
        return C.txt(text, T.FS_SUB, color=T.FAINT)

    def fpage(self, title: str, sub: str | None, *, tags: list, attrs: list, acts: list, kvs: list | None = None,
              secs: list | None = None, top: list | None = None) -> ft.Control:
        """Object page（見出し・見出しの直下・セクション）。承認の結果と業務エラーは見出しの直下に出す（フッターの陰に入れない）。"""
        head: list[ft.Control] = []
        if self.kekka:
            head.append(C.status_line(self.kekka[0], self.kekka[1], size=T.FS_SUB, wrap=True))
        if self.err:
            head.append(C.error_to_panel(self.err))
        sections = ([C.obj_section("詳細", ft.Column(kvs, spacing=8, tight=True))] if kvs else []) + list(secs or [])
        return C.object_page(C.object_header(title, sub=sub, tags=tags, attrs=attrs, actions=acts or None), sections,
                             top=head + list(top or []))

    def bop_head(self, b: dict, own: bool = False) -> tuple[list, list]:
        """製品BOP の版・状態の札と要点（子の行を選んでいるときも親の製品の版・状態が分かるように）。"""
        tags = [C.badge(f"版{b['han']}" if own else f"製品BOP 版{b['han']}", "neutral"), _joutai(b["joutai_kbn"])]
        if own and b["kakunin"] and b["joutai_kbn"] != "OBSOLETE":
            tags.append(C.badge(f"見直す点 {len(b['kakunin'])}", "warn"))
        attrs = ([("品目区分", label("HINMOKU_KBN", b["hinmoku_kbn"]))] if own
                 else [("製品", f"{_hin(b)}　{b['hinmoku_mei']}")])
        return tags, attrs + [("適用開始日", b["tekiyou_kaishi_bi"]), ("法人", b["houjin_cd"])]

    def kotei_line(self, joutai: str) -> list[ft.Control]:
        """承認済・廃止の版の、直せない理由（見出しの直下）。"""
        return [C.status_line(_kotei_bun(joutai), "info", size=T.FS_SUB)] if self.can_edit else []

    def kakunin_lines(self, b: dict, *, uid=None, sid=None, bop: bool = False) -> list[ft.Control]:
        """見直す点の行（bop＝製品全体：押すとその行を選ぶ。uid・sid＝その工程グループ・工程の分だけ）。"""
        if b["joutai_kbn"] == "OBSOLETE":
            return []
        out = []
        for x in b.get("kakunin_ichi") or []:
            if not bop and (x["bop_shiyou_kasho_id"] != uid or x["koutei_group_step_id"] != sid):
                continue
            line = C.status_line(x["text"], "warn", size=T.FS_SUB, wrap=True)
            if bop and x["bop_shiyou_kasho_id"]:
                key = ("s", x["bop_shiyou_kasho_id"], x["koutei_group_step_id"]) if x["koutei_group_step_id"] \
                    else ("u", x["bop_shiyou_kasho_id"])
                line = ft.Container(line, on_click=lambda e, k=key: self.pick(k), ink=True, border_radius=T.RADIUS,
                                    key="kb_kakunin_" + "_".join(str(v) for v in key))
            out.append(line)
        return out

    def fp_seihin(self) -> ft.Control:
        """製品の構成の右の列（SAP Fiori風）。"""
        n = self.nodes.get(self.sel) or {"kind": "bop"}
        if self.sub == "buzai":
            n = {"kind": "bop"}
        b = n.get("moto") or self.bop
        kind = n["kind"]
        draft = b["henshuu_ka"] and self.can_edit
        tags, attrs = self.bop_head(b, own=kind in ("bop", "mb"))
        u, s = n.get("u"), n.get("s")
        if kind == "mb":
            m = n["m"]
            return self.fpage(f"{_hin(b)}　{b['hinmoku_mei']}", "元になる中間品の製品BOP", tags=tags, attrs=attrs,
                              acts=[self.hbtn("この製品BOP を開く", lambda: self.open_bop(b["seihin_bop_id"]), kind="primary",
                                              icon=ft.Icons.OPEN_IN_NEW, key="kb_moto_open")],
                              kvs=[_kv("投入する工程", _moto_sub(m, self.bops).split("　版")[0]),
                                   _kv("工程グループ", "、".join(f"{x['shiyou_jun']} {x['koutei_group_mei']}"
                                                              for x in self.jun(b["shiyou_kasho"])))])
        if kind == "bop":
            acts: list[ft.Control] = []
            if draft:
                # 適用開始日は「詳細」のセクションで直す（見出しの操作を960 幅でも1行に収める）
                acts = [self.hbtn("承認", lambda: self.han_shounin("M_SEIHIN_BOP", b["seihin_bop_id"]), kind="primary",
                                  icon=ft.Icons.TASK_ALT, key="kb_shounin"),
                        self.hbtn("この版を削除", lambda: self.ask_sakujo(
                            "M_SEIHIN_BOP", b["seihin_bop_id"], f"{_hin(b)} 版{b['han']}", ko="工程グループ・品目の割当・進み方"),
                            kind="danger", key="kb_sakujo")]
            elif self.can_edit:
                t, fn = self.han_sousa("M_SEIHIN_BOP", b)
                acts = [self.hbtn(t, fn, kind="primary", key="kb_han")]
            kak = self.kakunin_lines(b, bop=True)
            top = ([] if draft else self.kotei_line(b["joutai_kbn"])) + (
                [C.obj_section("見直す点", ft.Column(kak, spacing=6, tight=True), count=len(kak))] if kak else [])
            us = self.jun(b["shiyou_kasho"])
            hans = [x for x in self.bops if x["hinmoku_id"] == b["hinmoku_id"]]
            secs = [
                C.obj_section("工程グループ", [self.frow(("u", x["bop_shiyou_kasho_id"]), f"{x['shiyou_jun']}　{x['koutei_group_mei']}",
                                                      sub=f"{x['koutei_group_cd']} 版{x['koutei_group_han']}　"
                                                          f"{x['kitei_jisshi_kyoten_cd']} {x['kitei_jisshi_kyoten_mei']}",
                                                      trailing=f"工程 {len(x['steps'])}") for x in us] or [self.nashi()],
                              count=len(us), actions=[self.sbtn("工程グループを足す", lambda: self.f_usage(b), key="kb_usage")]
                              if draft else None),
                C.obj_section("工程グループの間の進み方", [
                    self.frow(("seni", r["bop_seni_id"]), f"{r['moto_shiyou_jun']} {r['moto_koutei_group_mei']} → "
                                                          f"{r['saki_shiyou_jun']} {r['saki_koutei_group_mei']}",
                              badges=[C.badge(label("M_BOP_SENI.SENI_SHUBETSU_KBN", r["seni_shubetsu_kbn"]),
                                              "warn" if r["seni_shubetsu_kbn"] == "REWORK" else "neutral")])
                    for r in b["seni"]] or [self.nashi()], count=len(b["seni"]),
                    actions=[self.sbtn("進み方を足す", lambda: self.f_seni(b), key="kb_seni")] if draft else None),
                C.obj_section("版", ft.Row([C.button(f"{_han_bun(x['han'], x['joutai_kbn'])}",
                                                     (lambda i=x["seihin_bop_id"]: self.open_bop(i)), height=40,
                                                     selected=x["seihin_bop_id"] == b["seihin_bop_id"], size=T.FS_SUB,
                                                     width=132, key=f"kb_han_{x['han']}") for x in hans],
                                           spacing=6, run_spacing=6, wrap=True), count=len(hans))]
            return self.fpage(f"{_hin(b)}　{b['hinmoku_mei']}", "製品BOP（作る順番と、工程ごとの品目）", tags=tags,
                              attrs=attrs, acts=acts, top=top,
                              kvs=[_kv("基準単位", b["kijun_tani"]),
                                   _kv("工程グループ", f"{len(us)}　（工程 {sum(len(x['steps']) for x in us)}）")]
                              + ([_kv("適用開始日", ft.Row([C.txt(b["tekiyou_kaishi_bi"] or "—", T.FS_BODY),
                                                          self.sbtn("変える", lambda: self.f_bop_henshuu(b), key="kb_bi",
                                                                    icon=ft.Icons.EDIT_OUTLINED)],
                                                         spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))]
                                 if draft else []), secs=secs)
        if kind == "u":
            acts = []
            if draft:
                acts = [self.hbtn("直す", lambda: self.f_usage(b, u), kind="primary", key="kb_henshuu"),
                        self.hbtn("この工程グループを外す", lambda: self.ask_sakujo(
                            "M_BOP_SHIYOU_KASHO", u["bop_shiyou_kasho_id"], f"{u['shiyou_jun']} {u['koutei_group_mei']}",
                            ko="品目の割当・進み方"), kind="danger", key="kb_sakujo")]
            acts.append(self.hbtn("工程グループの中身を開く", lambda: self.open_group(u["koutei_group_id"]), kind="text",
                                  icon=ft.Icons.OPEN_IN_NEW, key="kb_group"))
            kak = self.kakunin_lines(b, uid=u["bop_shiyou_kasho_id"], sid=None)
            kb = self.koritsu_btn(b, u, fiori=True)
            if kb:
                kak = kak + [ft.Row(kb)]
            return self.fpage(f"{u['shiyou_jun']}　{u['koutei_group_mei']}", "工程グループ（この製品での使い方）", tags=tags,
                              attrs=attrs, acts=acts, top=kak, kvs=self.kv_usage(u), secs=[
                                  C.obj_section("工程", [self.frow(("s", u["bop_shiyou_kasho_id"], x["koutei_group_step_id"]),
                                                                   f"{x['step_no']}　{x['koutei_mei']}",
                                                                   sub=f"{x['jisshi_kyoten_cd']} {x['jisshi_kyoten_mei']}")
                                                        for x in self.jun(u["steps"])] or [self.nashi()], count=len(u["steps"]))])
        if kind == "s":
            uid, sid = u["bop_shiyou_kasho_id"], s["koutei_group_step_id"]
            acts = []
            if draft:
                acts = [self.hbtn("実施拠点を変える", lambda: self.kyoten_uwagaki(u, s), key="kb_kyoten")]
                if s["uwagaki"]:
                    acts.append(self.hbtn("既定に戻す", lambda: self.kyoten_modosu(s), key="kb_kyoten_modosu"))
            acts.append(self.hbtn("工程グループの中身を開く", lambda: self.open_group(u["koutei_group_id"]), kind="text",
                                  icon=ft.Icons.OPEN_IN_NEW, key="kb_group"))
            n_k = self.kyoutsuu(koutei_id=s["koutei_id"])
            ins = C.obj_section("投入・部材", [
                self.frow(("w", w["bop_hinmoku_wariate_id"]), f"{_hin(w)}　{w['hinmoku_mei']}",
                          badges=[C.badge("投入" if w["shuzai"] else "部材", "primary" if w["shuzai"] else "neutral")],
                          trailing=f"{C.fmt_qty(w['kousei_suuryou'])} {w['kijun_tani']}") for w in s["tounyuu"]]
                or [self.nashi()], count=len(s["tounyuu"]),
                actions=[self.sbtn("投入・部材を足す", lambda: self.f_wariate(b, u, s, "IN"), key="kb_in")] if draft else None)
            outs = C.obj_section("産出品目", [
                self.frow(("w", w["bop_hinmoku_wariate_id"]), f"{_hin(w)}　{w['hinmoku_mei']}",
                          badges=[C.badge("産出", "ok")],
                          trailing=(f"比率 {C.fmt_qty(w['sanshutsu_hiritsu'])}　" if w["sanshutsu_hiritsu"] is not None
                                    and w["sanshutsu_hiritsu"] != 1 else "") + w["kijun_tani"]) for w in s["sanshutsu"]]
                or [self.nashi()], count=len(s["sanshutsu"]),
                actions=[self.sbtn("産出品目を足す", lambda: self.f_wariate(b, u, s, "OUT"), key="kb_out")] if draft else None)
            secs = [ins, outs] if self.narabi == "jun" else [outs, ins]
            secs.append(C.obj_section("装置型式", [self.kyoutsuu_note("この工程", n_k)] + [
                self.frow(("kt", uid, sid, k["koutei_souchi_katashiki_id"]),
                          f"{k['souchi_katashiki_cd']}　{k['souchi_katashiki_mei'] or ''}", trailing=f"{len(k['souchi'])}台")
                for k in s["souchi_katashiki"]], count=len(s["souchi_katashiki"]),
                actions=[self.sbtn("装置型式を足す", lambda: self.katashiki_tasu(b["houjin_id"], s), key="kb_kt")]
                if self.can_edit else None))
            secs.append(C.obj_section("作業標準", [self.kyoutsuu_note("この工程", n_k)] + [
                self.frow(("hy", uid, sid, x["sagyou_hyoujun_id"]), f"作業標準　{_hin(x)}",
                          badges=[C.badge(f"{_han_bun(x['han'], x['joutai_kbn'])}",
                                          JOUTAI_BADGE.get(x["joutai_kbn"], "neutral"))], trailing=f"手順 {len(x['tejun'])}")
                for x in s["sagyou_hyoujun"]], count=len(s["sagyou_hyoujun"]),
                actions=[self.sbtn("作業標準を足す", lambda: self.f_hyoujun(b, s), key="kb_hy")] if self.can_edit else None))
            if s["kensa_kikaku"]:
                secs.append(C.obj_section("検査規格", [
                    self.frow(("ke", uid, sid, x["kensa_kikaku_id"]), f"検査規格　{_hin(x)}",
                              badges=[C.badge(f"{_han_bun(x['han'], x['joutai_kbn'])}",
                                              JOUTAI_BADGE.get(x["joutai_kbn"], "neutral"))], trailing=f"項目 {x['koumoku_suu']}")
                    for x in s["kensa_kikaku"]], count=len(s["kensa_kikaku"])))
            return self.fpage(f"{s['step_no']}　{s['koutei_mei']}", f"工程（{u['shiyou_jun']} {u['koutei_group_mei']} の中）",
                              tags=tags, attrs=attrs, acts=acts, top=self.kakunin_lines(b, uid=uid, sid=sid),
                              kvs=self.kv_step(s), secs=secs)
        if kind == "w":
            w, io = n["w"], n["io"]
            mei = ("投入品目" if w["shuzai"] else "部材") if io == "IN" else "産出品目"   # 木の札と同じ語
            acts = []
            if draft:
                acts = [self.hbtn("直す", lambda: self.f_wariate(b, u, s, io, w), kind="primary", key="kb_henshuu"),
                        self.hbtn("この品目を外す", lambda: self.ask_sakujo(
                            "M_BOP_HINMOKU_WARIATE", w["bop_hinmoku_wariate_id"], f"{mei} {_hin(w)}",
                            select=("s", u["bop_shiyou_kasho_id"], s["koutei_group_step_id"])), kind="danger", key="kb_sakujo")]
            n_k = self.kyoutsuu(hinmoku_id=w["hinmoku_id"])
            rows: list[ft.Control] = [self.kyoutsuu_note("この品目", n_k)]
            for k in w["tani_kansan"]:
                rows.append(C.list_row(C.txt(f"1 {k['tani']} ＝ {C.fmt_qty(k['kansan_keisuu'])} {w['kijun_tani']}", T.FS_SUB),
                                       height=44, on_click=(lambda kk=k: self.f_kansan(b, w, kk, n_k)) if self.can_edit else None,
                                       trailing=ft.Icon(ft.Icons.EDIT_OUTLINED, size=18, color=T.SUB) if self.can_edit else None,
                                       key=f"kb_kansan_{k['hinmoku_tani_kansan_id']}"))
            if not w["tani_kansan"]:
                rows.append(self.nashi("なし（基準単位だけで数える）"))
            return self.fpage(f"{_hin(w)}　{w['hinmoku_mei']}", f"{mei}（{s['step_no']} {s['koutei_mei']}）", tags=tags,
                              attrs=attrs, acts=acts, kvs=self.kv_wariate(w, io), secs=[
                                  C.obj_section("単位換算", rows, count=len(w["tani_kansan"]),
                                                actions=[self.sbtn("単位換算を足す", lambda: self.f_kansan(b, w), key="kb_kansan")]
                                                if self.can_edit else None)])
        if kind == "kt":
            return self.fp_katashiki(n["k"], s, ("s", u["bop_shiyou_kasho_id"], s["koutei_group_step_id"]), tags, attrs)
        if kind == "hy":
            x = n["h"]
            hy_draft = x["joutai_kbn"] == "DRAFT" and self.can_edit   # 直せるのは作成中の版だけ（DESIGN_NOTES 220）
            acts = []
            if hy_draft:
                acts = [self.hbtn("承認", lambda: self.han_shounin("M_SAGYOU_HYOUJUN", x["sagyou_hyoujun_id"]), kind="primary",
                                  icon=ft.Icons.TASK_ALT, key="kb_shounin"),
                        self.hbtn("直す", lambda: self.f_hyoujun(b, s, x), key="kb_henshuu"),
                        self.hbtn("この作業標準を削除", lambda: self.ask_sakujo(
                            "M_SAGYOU_HYOUJUN", x["sagyou_hyoujun_id"], f"作業標準 {_hin(x)} 版{x['han']}", ko="手順",
                            select=("s", u["bop_shiyou_kasho_id"], s["koutei_group_step_id"])), kind="danger", key="kb_sakujo")]
            elif self.can_edit:
                t, fn = self.hy_sousa(u, s, x)
                acts = [self.hbtn(t, fn, kind="primary", key="kb_han")]
            n_k = self.kyoutsuu(koutei_id=s["koutei_id"])
            tejun = [C.list_row(C.txt(f"{t['tejun_no']}　{t['tejun_naiyou']}", T.FS_SUB), subtitle=t["kanri_point"],
                                on_click=(lambda tt=t: self.f_tejun(x, tt)) if hy_draft else None, height=44,
                                key=f"kb_tejun_{t['tejun_no']}") for t in x["tejun"]]
            return self.fpage(f"作業標準　{_hin(x)}", f"{s['koutei_mei']}　{x['hinmoku_mei']}",
                              tags=[C.badge(f"版{x['han']}", "neutral"), _joutai(x["joutai_kbn"])],
                              attrs=[("製品BOP", f"{_hin(b)} {_han_bun(b['han'], b['joutai_kbn'])}"),
                                     ("工程", f"{s['step_no']} {s['koutei_mei']}")],
                              acts=acts, top=([] if hy_draft else self.kotei_line(x["joutai_kbn"]))
                              + [self.kyoutsuu_note("この工程", n_k)],
                              kvs=[_kv("標準作業時間", f"{C.fmt_qty(x['hyoujun_jikan_fun'])} 分" if x["hyoujun_jikan_fun"] is not None
                                       else None),
                                   _kv("注意事項", x["chuui_jikou"]), _kv("作業標準書", x["bunsho_sanshou"])],
                              secs=[C.obj_section("手順", tejun or [self.nashi()], count=len(x["tejun"]),
                                                  actions=[self.sbtn("手順を足す", lambda: self.f_tejun(x), key="kb_tejun")]
                                                  if hy_draft else None)])
        if kind == "ke":
            x = n["x"]
            acts = []
            if self.can_edit and x["joutai_kbn"] == "DRAFT":
                acts = [self.hbtn("承認", lambda: self.han_shounin("M_KENSA_KIKAKU", x["kensa_kikaku_id"]), kind="primary",
                                  icon=ft.Icons.TASK_ALT, key="kb_shounin"),
                        self.hbtn("検査項目を直す（マスタ保守）", lambda: self.guard(lambda: self.ctx.navigate(
                            "/master-hoshu", table="M_KENSA_KIKAKU_KOUMOKU", kensa_kikaku_id=x["kensa_kikaku_id"])),
                            icon=ft.Icons.OPEN_IN_NEW, key="kb_kensa_hoshu")]
            elif self.can_edit:
                acts = [self.hbtn("新しい版はマスタ保守で", lambda: self.guard(lambda: self.ctx.navigate(
                    "/master-hoshu", table="M_KENSA_KIKAKU", row=x["kensa_kikaku_id"])), icon=ft.Icons.OPEN_IN_NEW,
                    key="kb_kensa_hoshu")]
            acts.append(self.hbtn("検査項目を見る", lambda: self.guard(lambda: self.ctx.navigate("/master", tab="kensa")),
                                  kind="text", icon=ft.Icons.OPEN_IN_NEW, key="kb_kensa"))
            return self.fpage(f"検査規格　{_hin(x)}", s["koutei_mei"],
                              tags=[C.badge(f"版{x['han']}", "neutral"), _joutai(x["joutai_kbn"])],
                              attrs=[("製品BOP", f"{_hin(b)} {_han_bun(b['han'], b['joutai_kbn'])}"),
                                     ("工程", f"{s['step_no']} {s['koutei_mei']}")], acts=acts,
                              kvs=[_kv("抜取方式", x["nukitori_houshiki_kbn"]), _kv("検査項目", f"{x['koumoku_suu']} 項目")])
        if kind == "seni":
            r = n["r"]
            acts = []
            if draft:
                acts = [self.hbtn("直す", lambda: self.f_seni(b, r), kind="primary", key="kb_henshuu"),
                        self.hbtn("この進み方を削除", lambda: self.ask_sakujo("M_BOP_SENI", r["bop_seni_id"], "進み方"),
                                  kind="danger", key="kb_sakujo")]
            return self.fpage("進み方", "工程グループを終えたロットの行き先", tags=tags, attrs=attrs, acts=acts,
                              kvs=self.kv_seni(r))
        return C.empty_page("選んでください")

    def fp_katashiki(self, k: dict, s: dict, back: tuple, tags: list, attrs: list) -> ft.Control:
        """装置型式の右の列（SAP Fiori風。版を持たず、この工程を使う全製品に効く）。"""
        n = self.kyoutsuu(koutei_id=s["koutei_id"])
        acts = [self.hbtn("この工程から外す", lambda: self.ask_sakujo(
            "M_KOUTEI_SOUCHI_KATASHIKI", k["koutei_souchi_katashiki_id"], f"{s['koutei_mei']} の装置型式 {k['souchi_katashiki_cd']}",
            select=back, eikyou=f"この工程を使う製品BOP {n} 件に効きます。"), kind="danger", key="kb_sakujo")] if self.can_edit else []
        rows = [C.list_row(C.txt(f"{d['souchi_cd']}　{d['souchi_mei'] or ''}", T.FS_SUB), height=44,
                           subtitle=f"{d['kyoten_cd']} {d['sagyouku_cd'] or ''}",
                           trailing=C.badge(label("KADOU_JOUTAI_KBN", d["kadou_joutai_kbn"]),
                                            "ok" if d["kadou_joutai_kbn"] == "RUN" else "warn")) for d in k["souchi"]]
        return self.fpage(f"{k['souchi_katashiki_cd']}　{k['souchi_katashiki_mei'] or ''}", f"{s['koutei_mei']} で使える装置型式",
                          tags=tags, attrs=attrs, acts=acts, top=[self.kyoutsuu_note("この工程", n)],
                          kvs=[_kv("型番", k["kataban"])],
                          secs=[C.obj_section("この型式の装置", rows or [self.nashi()], count=len(k["souchi"]))])

    def fp_group(self) -> ft.Control:
        """工程グループの右の列（SAP Fiori風）。"""
        g = self.grp
        n = self.nodes.get(self.gsel) or {"kind": "g"}
        kind = n["kind"]
        draft = g["henshuu_ka"] and self.can_edit
        mae = self.mae_no_seihin(g)
        own = kind == "g"
        tags = [C.badge(f"版{g['han']}" if own else f"工程グループ 版{g['han']}", "neutral"), _joutai(g["joutai_kbn"])]
        attrs = ([] if own else [("工程グループ", f"{g['koutei_group_cd']}　{g['koutei_group_mei']}")]) + [
            ("適用開始日", g["tekiyou_kaishi_bi"]), ("法人", g["houjin_cd"])]
        if kind == "g":
            acts: list[ft.Control] = []
            if draft:
                acts = [self.hbtn("承認", lambda: self.han_shounin("M_KOUTEI_GROUP", g["koutei_group_id"]), kind="primary",
                                  icon=ft.Icons.TASK_ALT, key="kg_shounin"),
                        self.hbtn("名前・開始日", lambda: self.f_group_henshuu(g), key="kg_henshuu"),
                        self.hbtn("この版を削除", lambda: self.ask_sakujo(
                            "M_KOUTEI_GROUP", g["koutei_group_id"], f"{g['koutei_group_cd']} 版{g['han']}", ko="工程・進み方"),
                            kind="danger", key="kg_sakujo")]
            elif self.can_edit:
                t, fn = self.han_sousa("M_KOUTEI_GROUP", g)
                acts = [self.hbtn(t, fn, kind="primary", key="kb_han")]
            nm = {x["koutei_group_step_id"]: f"{x['step_no']} {x['koutei_mei']}" for x in g["steps"]}
            step_acts = ([self.sbtn("工程を足す", lambda: self.f_gstep(g), key="kg_step")] if draft else []) + (
                [self.sbtn("工程を作る", lambda: self.f_koutei(g), key="kg_koutei")] if self.can_edit else [])
            secs = [
                C.obj_section("工程", [self.frow(("gs", x["koutei_group_step_id"]), f"{x['step_no']}　{x['koutei_mei']}",
                                                 sub=f"{x['koutei_cd']}　{label('KOUTEI_KBN', x['koutei_kbn'])}",
                                                 badges=[C.badge(label("STEP_SHUBETSU_KBN", x["step_shubetsu_kbn"]), "warn")]
                                                 if x["step_shubetsu_kbn"] != "INHOUSE" else None)
                                       for x in self.jun(g["steps"])] or [self.nashi()], count=len(g["steps"]),
                              actions=self.sacts(step_acts)),
                C.obj_section("工程の間の進み方", [
                    self.frow(("ge", e["koutei_group_seni_id"]), f"{nm.get(e['moto_step_id'])} → {nm.get(e['saki_step_id'])}",
                              badges=[C.badge(label("M_KOUTEI_GROUP_SENI.SENI_SHUBETSU_KBN", e["seni_shubetsu_kbn"]), "neutral")])
                    for e in g["seni"]] or [self.nashi()], count=len(g["seni"]),
                    actions=[self.sbtn("進み方を足す", lambda: self.f_gseni(g), key="kg_seni")] if draft else None),
                C.obj_section("この工程グループを使う製品", [
                    self.frow(("gp", p["seihin_bop_id"]), _hin(p), badges=[C.badge(f"版{p['han']}", "neutral"),
                                                                           _joutai(p["joutai_kbn"])])
                    for p in g["shiyou_seihin"]] or [self.nashi()], count=len(g["shiyou_seihin"]))]
            if mae:
                secs.append(C.obj_section("ほかの版を使う製品", [
                    self.frow(("gp", p["seihin_bop_id"]), _hin(p), badges=[
                        C.badge(f"版{p['han']}", "neutral"), _joutai(p["joutai_kbn"]),
                        C.badge(f"工程グループ 版{x['han']}", "warn" if x["joutai_kbn"] == "OBSOLETE" else "neutral")])
                    for x, p in mae], count=len(mae)))
            return self.fpage(f"{g['koutei_group_cd']}　{g['koutei_group_mei']}", "工程グループ（続けて行う工程のまとまり）",
                              tags=tags, attrs=attrs, acts=acts, top=[] if draft else self.kotei_line(g["joutai_kbn"]),
                              secs=secs)
        if kind == "gs":
            s = n["s"]
            acts = []
            if draft:
                acts = [self.hbtn("直す", lambda: self.f_gstep(g, s), kind="primary", key="kg_henshuu"),
                        self.hbtn("この工程を外す", lambda: self.ask_sakujo(
                            "M_KOUTEI_GROUP_STEP", s["koutei_group_step_id"], f"{s['step_no']} {s['koutei_mei']}", ko="前後の進み方"),
                            kind="danger", key="kg_sakujo")]
            if self.can_edit:
                acts.append(self.hbtn("工程の名前", lambda: self.f_koutei(g, s), key="kg_koutei_mei"))
            n_k = self.kyoutsuu(koutei_id=s["koutei_id"])
            return self.fpage(f"{s['step_no']}　{s['koutei_mei']}", "工程（ステップ）", tags=tags, attrs=attrs, acts=acts,
                              kvs=self.kv_gstep(s), secs=[C.obj_section("装置型式", [self.kyoutsuu_note("この工程", n_k)] + [
                                  self.frow(("gkt", s["koutei_group_step_id"], k["koutei_souchi_katashiki_id"]),
                                            f"{k['souchi_katashiki_cd']}　{k['souchi_katashiki_mei'] or ''}",
                                            trailing=f"{len(k['souchi'])}台") for k in s["souchi_katashiki"]],
                                  count=len(s["souchi_katashiki"]),
                                  actions=[self.sbtn("装置型式を足す", lambda: self.katashiki_tasu(g["houjin_id"], s), key="kg_kt")]
                                  if self.can_edit else None)])
        if kind == "gkt":
            return self.fp_katashiki(n["k"], n["s"], ("gs", n["s"]["koutei_group_step_id"]), tags, attrs)
        if kind == "ge":
            e = n["e"]
            nm = {x["koutei_group_step_id"]: f"{x['step_no']} {x['koutei_mei']}" for x in g["steps"]}
            acts = []
            if draft:
                acts = [self.hbtn("直す", lambda: self.f_gseni(g, e), kind="primary", key="kg_henshuu"),
                        self.hbtn("この進み方を削除", lambda: self.ask_sakujo("M_KOUTEI_GROUP_SENI", e["koutei_group_seni_id"],
                                                                         "進み方"), kind="danger", key="kg_sakujo")]
            return self.fpage("進み方", "工程を終えたロットが次に進む工程", tags=tags, attrs=attrs, acts=acts,
                              kvs=[_kv("どの工程から", nm.get(e["moto_step_id"])), _kv("どの工程へ", nm.get(e["saki_step_id"])),
                                   _kv("種別", label("M_KOUTEI_GROUP_SENI.SENI_SHUBETSU_KBN", e["seni_shubetsu_kbn"]))])
        if kind == "gp":
            p = n["p"]
            x = n.get("gban")
            return self.fpage(_hin(p), "この工程グループを使う製品BOP" if not x else f"工程グループの版{x['han']}を使う製品BOP",
                              tags=tags, attrs=attrs,
                              acts=[self.hbtn("製品の構成を開く", lambda: self.open_bop(p["seihin_bop_id"]), kind="primary",
                                              icon=ft.Icons.OPEN_IN_NEW, key="kg_open")],
                              kvs=[_kv("版", ft.Row([C.txt(str(p["han"]), T.FS_BODY, bold=True), _joutai(p["joutai_kbn"])], spacing=8))]
                              + ([_kv("使う版", ft.Row([C.txt(f"{x['koutei_group_cd']} 版{x['han']}", T.FS_BODY),
                                                        _joutai(x["joutai_kbn"])], spacing=8))] if x else []))
        return C.empty_page("選んでください")

    def p_seihin(self) -> ft.Control:
        if C.is_fiori():
            return self.fp_seihin()
        n = self.nodes.get(self.sel) or {"kind": "bop"}
        if self.sub == "buzai":
            n = {"kind": "bop"}         # 部材表のときは、見えていない木の行ではなく製品BOP の要約を出す
        b = n.get("moto") or self.bop   # 元になる中間品の行なら、その製品BOP の中身を出す
        kind = n["kind"]
        if kind == "mb":
            m = n["m"]
            mb = m["bop"]
            return self._panel(f"{_hin(mb)}　{mb['hinmoku_mei']}", "元になる中間品の製品BOP", [
                _kv("版", ft.Row([C.txt(str(mb["han"]), T.FS_BODY, bold=True), _joutai(mb["joutai_kbn"])], spacing=8)),
                _kv("法人", mb["houjin_cd"]), _kv("品目区分", label("HINMOKU_KBN", mb["hinmoku_kbn"])),
                _kv("投入する工程", _moto_sub(m, self.bops).split("　版")[0]),
                _kv("工程グループ", "、".join(f"{u['shiyou_jun']} {u['koutei_group_mei']}" for u in self.jun(mb["shiyou_kasho"])))],
                [C.primary_button("この製品BOP を開く", lambda: self.open_bop(mb["seihin_bop_id"]), height=T.BTN_H,
                                  icon=ft.Icons.OPEN_IN_NEW, key="kb_moto_open")])
        draft = b["henshuu_ka"] and self.can_edit
        ob = lambda t, fn, **kw: C.outline_button(t, fn, **kw)  # noqa: E731
        if kind == "bop":
            kak = []
            if b["joutai_kbn"] != "OBSOLETE":
                for x in b.get("kakunin_ichi") or []:
                    line = C.status_line(x["text"], "warn", size=T.FS_SUB, wrap=True)
                    if x["bop_shiyou_kasho_id"]:      # 押すとその行を選ぶ
                        key = ("s", x["bop_shiyou_kasho_id"], x["koutei_group_step_id"]) if x["koutei_group_step_id"] \
                            else ("u", x["bop_shiyou_kasho_id"])
                        line = ft.Container(line, on_click=lambda e, k=key: self.pick(k), ink=True, border_radius=T.RADIUS,
                                            key="kb_kakunin_" + "_".join(str(v) for v in key))
                    kak.append(line)
            btns: list[ft.Control] = []
            if draft:
                btns += [C.primary_button("工程グループを足す", lambda: self.f_usage(b), height=T.BTN_H, icon=ft.Icons.ADD,
                                          key="kb_usage"),
                         ft.Row([ob("進み方を足す", lambda: self.f_seni(b), expand=1, key="kb_seni"),
                                 ob("適用開始日", lambda: self.f_bop_henshuu(b), expand=1, key="kb_bi")], spacing=8),
                         # 終える操作（承認）は右、壊す操作（削除）は左に離す
                         ft.Container(ft.Row([C.button("この版を削除", lambda: self.ask_sakujo(
                             "M_SEIHIN_BOP", b["seihin_bop_id"], f"{_hin(b)} 版{b['han']}", ko="工程グループ・品目の割当・進み方"),
                             kind="danger", height=44, size=T.FS_SUB, key="kb_sakujo"), ft.Container(expand=True),
                             ob("承認", lambda: self.han_shounin("M_SEIHIN_BOP", b["seihin_bop_id"]), width=140,
                                icon=ft.Icons.TASK_ALT, key="kb_shounin")],
                             vertical_alignment=ft.CrossAxisAlignment.CENTER),
                             padding=ft.Padding.only(top=8), border=ft.Border.only(top=ft.BorderSide(1, T.LINE)))]
            else:
                btns += self._kotei("M_SEIHIN_BOP", b, b["joutai_kbn"])
            if self.can_edit:
                btns.append(C.button("新しい製品BOP を作る", lambda: self.guard(self.f_bop_shinki), kind="text", icon=ft.Icons.ADD, key="kb_shinki"))
            hans = [x for x in self.bops if x["hinmoku_id"] == b["hinmoku_id"]]
            others = [ft.Row([C.button(f"{_han_bun(x['han'], x['joutai_kbn'])}",
                                       (lambda i=x["seihin_bop_id"]: self.open_bop(i)), height=40,
                                       selected=x["seihin_bop_id"] == b["seihin_bop_id"], size=T.FS_SUB,
                                       width=132, key=f"kb_han_{x['han']}") for x in hans], spacing=6,
                              run_spacing=6, wrap=True)] if len(hans) > 1 else []     # 版が多くても欄の端で切らない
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
            kvs = self.kv_usage(u) + [
                   _kv("工程", "、".join(f"{x['step_no']} {x['koutei_mei']}" for x in self.jun(u["steps"])))]
            kvs += [C.status_line(x["text"], "warn", size=T.FS_SUB, wrap=True) for x in b.get("kakunin_ichi") or []
                    if x["bop_shiyou_kasho_id"] == u["bop_shiyou_kasho_id"] and not x["koutei_group_step_id"]
                    and b["joutai_kbn"] != "OBSOLETE"]
            kvs += self.koritsu_btn(b, u)
            return self._panel(f"{u['shiyou_jun']}　{u['koutei_group_mei']}", "工程グループ（この製品での使い方）", kvs, btns)
        if kind == "s":
            btns = []
            if draft:
                btns += [ft.Row([C.primary_button("投入・部材を足す", lambda: self.f_wariate(b, u, s, "IN"), height=T.BTN_H,
                                                  expand=1, size=T.FS_BODY, key="kb_in"),
                                 ob("産出品目を足す", lambda: self.f_wariate(b, u, s, "OUT"), height=T.BTN_H,
                                    expand=1, size=T.FS_BODY, key="kb_out")], spacing=8),
                         ft.Row([ob("実施拠点を変える", lambda: self.kyoten_uwagaki(u, s), expand=1, key="kb_kyoten")]
                                + ([ob("既定に戻す", lambda: self.kyoten_modosu(s), expand=1, key="kb_kyoten_modosu")]
                                   if s["uwagaki"] else []), spacing=8)]
            btns.append(C.button("工程グループの中身を開く", lambda: self.open_group(u["koutei_group_id"]), kind="text",
                                 key="kb_group", icon=ft.Icons.OPEN_IN_NEW))
            if self.can_edit:
                btns += self.kyoutsuu_ku("この工程", self.kyoutsuu(koutei_id=s["koutei_id"]), [
                    ft.Row([ob("装置型式を足す", lambda: self.katashiki_tasu(b["houjin_id"], s), expand=1, key="kb_kt"),
                            ob("作業標準を足す", lambda: self.f_hyoujun(b, s), expand=1, key="kb_hy")], spacing=8)])
            ks = self.kv_step(s)
            kvs = ks[:3] + [_kv("投入・部材", f"{len(s['tounyuu'])} 品目"), _kv("産出", f"{len(s['sanshutsu'])} 品目")] + ks[3:] + [
                   _kv("装置型式", "、".join(k["souchi_katashiki_cd"] for k in s["souchi_katashiki"]) or "使わない"),
                   _kv("作業標準", f"{len(s['sagyou_hyoujun'])} 件")]
            kvs += [C.status_line(x["text"], "warn", size=T.FS_SUB, wrap=True) for x in b.get("kakunin_ichi") or []
                    if x["koutei_group_step_id"] == s["koutei_group_step_id"]
                    and x["bop_shiyou_kasho_id"] == u["bop_shiyou_kasho_id"] and b["joutai_kbn"] != "OBSOLETE"]
            return self._panel(f"{s['step_no']}　{s['koutei_mei']}", f"工程（{u['shiyou_jun']} {u['koutei_group_mei']} の中）", kvs, btns)
        if kind == "w":
            w, io = n["w"], n["io"]
            mei = ("投入品目" if w["shuzai"] else "部材") if io == "IN" else "産出品目"   # 木の札と同じ語
            kvs = self.kv_wariate(w, io)
            n_k = self.kyoutsuu(hinmoku_id=w["hinmoku_id"])
            extra: list[ft.Control] = [C.txt("単位換算", T.FS_SMALL, color=T.SUB, bold=True)]
            for k in w["tani_kansan"]:
                extra.append(C.list_row(f"1 {k['tani']} ＝ {C.fmt_qty(k['kansan_keisuu'])} {w['kijun_tani']}", height=44,
                                        on_click=(lambda kk=k: self.f_kansan(b, w, kk, n_k)) if self.can_edit else None,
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
                btns += self.kyoutsuu_ku("この品目", n_k, [ob("単位換算を足す", lambda: self.f_kansan(b, w), key="kb_kansan")])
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
                btns += [C.status_line(_kotei_bun(x['joutai_kbn']), "info", size=T.FS_SUB),
                         C.primary_button(*self.hy_sousa(u, s, x), height=T.BTN_H, key="kb_han")]
            return self._panel(f"作業標準　{_hin(x)}", f"{s['koutei_mei']}　{x['hinmoku_mei']}（全製品に共通）", [
                _kv("版", ft.Row([C.txt(str(x["han"]), T.FS_BODY, bold=True), _joutai(x["joutai_kbn"])], spacing=8)),
                _kv("標準作業時間", f"{C.fmt_qty(x['hyoujun_jikan_fun'])} 分" if x["hyoujun_jikan_fun"] is not None else None),
                _kv("注意事項", x["chuui_jikou"]), _kv("作業標準書", x["bunsho_sanshou"]),
                _kv("効く製品", f"この工程を使う製品BOP {self.kyoutsuu(koutei_id=s['koutei_id'])} 件")], btns, extra)
        if kind == "ke":
            x = n["x"]
            btns = []
            if self.can_edit and x["joutai_kbn"] == "DRAFT":
                btns.append(C.primary_button("承認", lambda: self.han_shounin("M_KENSA_KIKAKU", x["kensa_kikaku_id"]),
                                             height=T.BTN_H, key="kb_shounin"))
                btns.append(ob("検査項目を直す（マスタ保守）",
                               lambda: self.guard(lambda: self.ctx.navigate("/master-hoshu", table="M_KENSA_KIKAKU_KOUMOKU",
                                                                            kensa_kikaku_id=x["kensa_kikaku_id"])),
                               key="kb_kensa_hoshu", icon=ft.Icons.OPEN_IN_NEW))
            elif self.can_edit:
                # 検査項目はこの画面では直せないので、版を作るのもマスタ保守で（作ってすぐ項目を直せる所）
                btns.append(ob("新しい版はマスタ保守で",
                               lambda: self.guard(lambda: self.ctx.navigate("/master-hoshu", table="M_KENSA_KIKAKU",
                                                                            row=x["kensa_kikaku_id"])),
                               key="kb_kensa_hoshu", icon=ft.Icons.OPEN_IN_NEW))
            btns.append(ob("検査項目を見る", lambda: self.guard(lambda: self.ctx.navigate("/master", tab="kensa")), key="kb_kensa",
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
            return self._panel("進み方", "工程グループを終えたロットの行き先", self.kv_seni(r), btns)
        return ft.Column([])

    def p_katashiki(self, k: dict, s: dict, back: tuple) -> ft.Column:
        extra: list[ft.Control] = [C.txt(f"この型式の装置（{len(k['souchi'])}）", T.FS_SMALL, color=T.SUB, bold=True)]
        for d in k["souchi"]:
            run = d["kadou_joutai_kbn"] == "RUN"
            extra.append(C.list_row(C.txt(f"{d['souchi_cd']}　{d['souchi_mei'] or ''}", T.FS_SUB), height=44,
                                    subtitle=f"{d['kyoten_cd']} {d['sagyouku_cd'] or ''}",
                                    trailing=C.badge(label("KADOU_JOUTAI_KBN", d["kadou_joutai_kbn"]), "ok" if run else "warn")))
        n = self.kyoutsuu(koutei_id=s["koutei_id"])
        btns = []
        if self.can_edit:
            btns = self.kyoutsuu_ku("この工程", n, [C.button("この工程から外す", lambda: self.ask_sakujo(
                "M_KOUTEI_SOUCHI_KATASHIKI", k["koutei_souchi_katashiki_id"], f"{s['koutei_mei']} の装置型式 {k['souchi_katashiki_cd']}",
                select=back, eikyou=f"この工程を使う製品BOP {n} 件に効きます。"), kind="danger", key="kb_sakujo")])
        return self._panel(f"{k['souchi_katashiki_cd']}　{k['souchi_katashiki_mei'] or ''}",
                           f"{s['koutei_mei']} で使える装置型式（全製品に共通）",
                           [_kv("型番", k["kataban"])], btns, extra)

    # ---------------- 工程グループ
    def choose_group(self):
        items = [{"value": g["koutei_group_id"], "label": f"{g['koutei_group_cd']}　{g['koutei_group_mei']}",
                  "sub": f"法人{g['houjin_cd']}　{_han_bun(g['han'], g['joutai_kbn'])}"} for g in self.groups]
        C.choice_dialog(self.ctx, "工程グループを選ぶ", items, self.open_group, height=460, search=True)

    def mae_no_seihin(self, g: dict) -> list[tuple[dict, dict]]:
        """同じ工程グループ（法人＋コード）のほかの版を使う、廃止でない製品BOP（版の付け替えが要るもの）：[(版, 製品BOP)]。"""
        out = []
        for x in self.groups:
            if (x["houjin_id"], x["koutei_group_cd"]) == (g["houjin_id"], g["koutei_group_cd"]) and x["koutei_group_id"] != g["koutei_group_id"]:
                out += [(x, p) for p in x["shiyou_seihin"] if p["joutai_kbn"] != "OBSOLETE"]
        return out

    def group_list(self) -> ft.Control:
        """SAP Fiori風の工程グループの一覧の列（版・状態の札つき。選ぶと中の列に木、右の列に中身）。"""
        items = [{"value": x["koutei_group_id"], "label": f"{x['koutei_group_cd']}　{x['koutei_group_mei']}",
                  "sub": f"法人{x['houjin_cd']}　使う製品 {len(x['shiyou_seihin'])}",
                  "tags": [C.badge(f"版{x['han']}", "neutral"), _joutai(x["joutai_kbn"])]} for x in self.groups]
        acts = [C.button("新規", lambda: self.guard(self.f_group_shinki), kind="text", icon=ft.Icons.ADD, height=T.BTN_H - 8,
                         key="kg_shinki")] if self.can_edit else None
        return C.list_column("グループ", None, C.select_list(items, self.group_id, self.open_group, key="kg_list"),
                             actions=acts)

    def v_group(self):
        g = self.grp
        if C.is_fiori():
            self.parts["group"]["glist"].content = self.group_list()
            if not g or (self.form and self.form["table"] == "M_KOUTEI_GROUP" and self.form["id"] is None):
                self.fill(None, [], self.panel(lambda: C.object_page(C.object_header("工程グループ"), [])),
                          page=C.empty_page("新しい工程グループを作成中" if self.form else "工程グループがありません"))
                return
        shinki = ([C.primary_button("新規", lambda: self.guard(self.f_group_shinki), width=110, height=T.BTN_H, icon=ft.Icons.ADD,
                                    key="kg_shinki")] if self.can_edit else [])
        if not g or (self.form and self.form["table"] == "M_KOUTEI_GROUP" and self.form["id"] is None):
            self.fill(ft.Row(shinki) if g else None,
                      [C.empty_state("新しい工程グループを作成中" if self.form else "工程グループがありません")]
                      + ([C.primary_button("新しい工程グループを作る", lambda: self.guard(self.f_group_shinki), key="kg_shinki")]
                         if self.can_edit and not self.form else []), self.panel(lambda: ft.Column([])))
            return
        self.nodes = {("g",): {"kind": "g"}}
        if C.is_fiori():    # 工程グループの切替は左の一覧の列
            top = self.narabi_bar(wrap=True)
        else:
            top = ft.Column([
                ft.Row([C.button(f"{g['koutei_group_cd']}　{g['koutei_group_mei']}", self.choose_group,
                                 height=T.BTN_H, expand=True, icon=ft.Icons.UNFOLD_MORE,
                                 sub=f"{_han_bun(g['han'], g['joutai_kbn'])}", key="kg_group")] + shinki,
                       spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                self.narabi_bar()], spacing=6)
        rows: list[ft.Control] = [self.tree_row(("g",), 0, ft.Icons.LAYERS_OUTLINED, f"{g['koutei_group_cd']}　{g['koutei_group_mei']}",
                                                bold=True, badges=[C.badge(f"版{g['han']}", "neutral"), _joutai(g["joutai_kbn"])],
                                                sub=f"法人{g['houjin_cd']}　適用開始 {g['tekiyou_kaishi_bi'] or '—'}")]
        for s in self.jun(g["steps"]):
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
            rows.append(ft.Container(C.txt("進み方はありません（工程が1つ）" if len(g["steps"]) == 1 else "進み方はありません" if not g["steps"] else "進み方がまだありません",
                                           T.FS_SUB, color=T.FAINT), padding=ft.Padding.only(left=6 + INDENT, top=4, bottom=8)))
        rows.append(head(f"この工程グループを使う製品（{len(g['shiyou_seihin'])}）"))
        for p in g["shiyou_seihin"]:
            key = ("gp", p["seihin_bop_id"])
            self.nodes[key] = {"kind": "gp", "p": p}
            rows.append(self.tree_row(key, 1, ft.Icons.INVENTORY_2_OUTLINED, _hin(p), badges_below=C.is_fiori(),
                                      badges=[C.badge(f"版{p['han']}", "neutral"), _joutai(p["joutai_kbn"])]))
        mae = self.mae_no_seihin(g)
        if mae:         # ほかの版を使う製品（版を上げたあと、付け替えが要る製品が分かるように）
            rows.append(head(f"ほかの版を使う製品（{len(mae)}）"))
        for x, p in mae:
            key = ("gp", p["seihin_bop_id"])
            if key in self.nodes:
                continue
            self.nodes[key] = {"kind": "gp", "p": p, "gban": x}
            rows.append(self.tree_row(key, 1, ft.Icons.INVENTORY_2_OUTLINED, _hin(p), badges_below=C.is_fiori(),
                                      badges=[C.badge(f"版{p['han']}", "neutral"), _joutai(p["joutai_kbn"]),
                                              C.badge(f"工程グループ 版{x['han']}", "warn" if x["joutai_kbn"] == "OBSOLETE" else "neutral")]))
        if self.gsel not in self.nodes:
            self.gsel = ("g",)
        self.fill(top, rows, self.panel(self.p_group))

    def p_group(self) -> ft.Control:
        if C.is_fiori():
            return self.fp_group()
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
                         ft.Container(ft.Row([C.button("この版を削除", lambda: self.ask_sakujo(
                             "M_KOUTEI_GROUP", g["koutei_group_id"], f"{g['koutei_group_cd']} 版{g['han']}", ko="工程・進み方"),
                             kind="danger", height=44, size=T.FS_SUB, key="kg_sakujo"), ft.Container(expand=True),
                             ob("承認", lambda: self.han_shounin("M_KOUTEI_GROUP", g["koutei_group_id"]), width=140,
                                icon=ft.Icons.TASK_ALT, key="kg_shounin")],
                             vertical_alignment=ft.CrossAxisAlignment.CENTER),
                             padding=ft.Padding.only(top=8), border=ft.Border.only(top=ft.BorderSide(1, T.LINE)))]
            else:
                btns += self._kotei("M_KOUTEI_GROUP", g, g["joutai_kbn"])
            if self.can_edit:
                btns.append(C.button("工程を作る", lambda: self.f_koutei(g), kind="text", icon=ft.Icons.ADD,
                                     size=T.FS_SUB, height=44, key="kg_koutei"))
            return self._panel(f"{g['koutei_group_cd']}　{g['koutei_group_mei']}", "工程グループ（続けて行う工程のまとまり）", [
                _kv("版", ft.Row([C.txt(str(g["han"]), T.FS_BODY, bold=True), _joutai(g["joutai_kbn"])], spacing=8)),
                _kv("適用開始日", g["tekiyou_kaishi_bi"]), _kv("法人", g["houjin_cd"]), _kv("工程", f"{len(g['steps'])}"),
                _kv("使う製品", f"{len(g['shiyou_seihin'])}" + (f"（ほかの版を使う製品 {len(self.mae_no_seihin(g))}）"
                                                               if self.mae_no_seihin(g) else ""))], btns)
        if kind == "gs":
            s = n["s"]
            btns = []
            if draft:
                btns += [C.primary_button("直す", lambda: self.f_gstep(g, s), height=T.BTN_H, key="kg_henshuu"),
                         C.button("この工程を外す", lambda: self.ask_sakujo("M_KOUTEI_GROUP_STEP", s["koutei_group_step_id"],
                                                                          f"{s['step_no']} {s['koutei_mei']}", ko="前後の進み方"),
                                  kind="danger", key="kg_sakujo")]
            if self.can_edit:
                btns += self.kyoutsuu_ku("この工程", self.kyoutsuu(koutei_id=s["koutei_id"]), [
                    ft.Row([ob("装置型式を足す", lambda: self.katashiki_tasu(g["houjin_id"], s), expand=1, key="kg_kt"),
                            ob("工程の名前", lambda: self.f_koutei(g, s), expand=1, key="kg_koutei_mei")], spacing=8)])
            return self._panel(f"{s['step_no']}　{s['koutei_mei']}", "工程（ステップ）", self.kv_gstep(s), btns)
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
            x = n.get("gban")
            return self._panel(_hin(p), "この工程グループを使う製品BOP" if not x else f"工程グループの版{x['han']}を使う製品BOP", [
                _kv("版", ft.Row([C.txt(str(p["han"]), T.FS_BODY, bold=True), _joutai(p["joutai_kbn"])], spacing=8))]
                + ([_kv("使う版", ft.Row([C.txt(f"{x['koutei_group_cd']} 版{x['han']}", T.FS_BODY), _joutai(x["joutai_kbn"])],
                                         spacing=8))] if x else []),
                [C.primary_button("製品の構成を開く", lambda: self.open_bop(p["seihin_bop_id"]), height=T.BTN_H, key="kg_open")])
        return ft.Column([])


async def build(ctx, params: dict) -> ft.Control:
    k = Kousei(ctx, params)
    ctx.leave_guard = k.guard     # 左ナビ・上部バー・ブラウザの戻るで離れる前にも、入力の破棄を確かめる（シェルが画面ごとに外す）
    await k.load_narabi()
    await C.run_guarded(ctx, k.load)
    k.draw()
    if k.sel_param:
        k.root.data = {"on_mount": k.sel_mieru}
    return k.root
