"""全画面を全テーマで組み立てる（ブラウザなし。テスト用の DB と、何もしないページで build を呼ぶ）。

テーマで組み方が変わる（SAP Fiori風の LAYOUT="fiori"、SmartCraft風の LAYOUT="smartcraft"）ので、画面ごと・テーマごとに build が例外なく部品を返すことを確かめる。
見た目の確認はブラウザ（tools/check_web.py）で行う。"""
import pytest

pytest.importorskip("flet")

import flet as ft  # noqa: E402

# (ルート, params)。選んだ状態の詳細（Object page 側）も組み立てるよう、選ぶ対象を params で渡せる画面は渡す
CASES = [
    ("/", {}),
    ("/zaiko", {}), ("/zaiko", {"view": "1"}), ("/zaiko", {"view": "2"}), ("/zaiko", {"view": "3"}),
    ("/zaiko", {"view": "4"}), ("/zaiko", {"view": "5"}), ("/zaiko", {"view": "5", "uh": "kingaku"}),
    ("/hinshitsu", {}), ("/hinshitsu", {"no": "JP1-0004821771"}), ("/hinshitsu", {"tab": "1"}), ("/hinshitsu", {"tab": "2"}),
    ("/souchi", {}), ("/souchi", {"kyoten": "JP1", "cd": "CL-120-02"}), ("/souchi", {"kyoten": "JP1", "cd": "PL-300-08"}),
    ("/souko", {}), ("/souko", {"tab": "1"}), ("/souko", {"tab": "2"}),
    ("/idou", {}), ("/idou", {"no": "MV-JP1-261127-0001"}), ("/idou", {"tsumu": "JP1-0004821808"}),
    ("/trace", {}), ("/trace", {"genpinhyo_no": "JP1-0004821780"}),
    ("/trace", {"genpinhyo_no": "JP1-0004821780", "houkou": "ZENPOU"}),
    ("/master", {}), ("/master", {"tab": "bop"}), ("/master", {"tab": "hinmoku"}), ("/master", {"tab": "koutei"}),
    ("/master", {"tab": "kensa"}), ("/master", {"tab": "hyoujun"}), ("/master", {"tab": "soshiki"}),
    ("/master", {"tab": "code"}), ("/master", {"tab": "kyoutsuu"}),
    ("/kousei", {}), ("/kousei", {"view": "seihin"}), ("/kousei", {"view": "group"}),
    ("/master-hoshu", {}), ("/master-hoshu", {"table": "M_SEIHIN_BOP"}), ("/master-hoshu", {"table": "M_KOUTEI"}),
    ("/master-hoshu", {"table": "M_SHIIRE_TANKA"}), ("/master-hoshu", {"table": "M_CHINRITSU"}),
    ("/kanri", {}), ("/kanri", {"tab": "1"}), ("/kanri", {"tab": "2"}), ("/kanri", {"tab": "3"}), ("/kanri", {"tab": "4"}),
    ("/settei", {}),
    ("/sekkei", {}),
    ("/koutei-jisseki", {}), ("/koutei-jisseki", {"no": "JP1-0004821802"}),
    ("/genpinhyo-hakkou", {}), ("/bunkatsu-tougou", {"no": "JP1-0004821810"}),
    ("/juchu", {}), ("/juchu", {"no": "SO-JP1-261126-0002"}), ("/juchu", {"no": "SO-JP1-261126-0001"}),
    ("/juchu", {"tab": "1"}), ("/master-hoshu", {"table": "M_HANBAI_TANKA"}), ("/souko", {"no": "SH-JP1-261126-0002"}),
    # 製造指示（一覧・詳細・受注から作る）と、指示を選んだ状態の現品票発行
    ("/seizou-shiji", {}), ("/seizou-shiji", {"no": "MO-JP1-261122-0003"}), ("/seizou-shiji", {"no": "MO-JP1-261126-0001"}),
    ("/seizou-shiji", {"juchu": "SO-JP1-261126-0003", "gyou": "1"}), ("/genpinhyo-hakkou", {"shiji": "MO-JP1-261122-0005"}),
    # 引継ぎで指示を選ぶ（引き継げる在庫のある指示・指示を選んだ状態の工程実績入力）とかんばん（一覧・詳細・発行）
    ("/seizou-shiji", {"no": "MO-JP1-261122-0006"}), ("/koutei-jisseki", {"no": "JP1-0004790911", "shiji": "MO-JP1-261122-0006"}),
    ("/kanban", {}), ("/kanban", {"no": "1"}), ("/kanban", {"no": "2"}), ("/kanban", {"kyoten": ""}),
    ("/genpinhyo-hakkou", {"kanban": "1"}),
]


class FakePage:
    """ft.Page の代わり（画面が使うものだけ。描画はしない）。"""

    def __init__(self):
        self.services: list = []
        self.controls: list = []
        self.route = "/"
        self.width = 1280
        self.height = 800
        self.title = ""

    def update(self, *a, **k):
        pass

    def show_dialog(self, *a, **k):
        pass

    def pop_dialog(self, *a, **k):
        pass

    async def push_route(self, *a, **k):
        pass


def _walk(c, seen=None):
    """部品の木をたどって数える（組み立てた結果が空でないことの確かめ）。"""
    n = 1
    for attr in ("content", "controls", "actions"):
        v = getattr(c, attr, None)
        if isinstance(v, ft.Control):
            n += _walk(v)
        elif isinstance(v, list):
            n += sum(_walk(x) for x in v if isinstance(x, ft.Control))
    return n


@pytest.mark.parametrize("theme", ["standard", "smarthr", "fiori", "smartcraft"])
async def test_screens_build(db, theme):
    from genpin.ui import theme as T
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext

    ctx = AppContext(FakePage())
    ctx.db = db
    ctx.screens = load_screens()
    await ctx.set_user("takahashi", "PL1")
    by_route = {m.ROUTE: m for m in ctx.screens}
    assert set(r for r, _ in CASES) <= set(by_route), set(r for r, _ in CASES) - set(by_route)
    failed = []
    try:
        T.apply(theme)
        for route, params in CASES:
            try:
                c = await by_route[route].build(ctx, dict(params))
                assert isinstance(c, ft.Control) and _walk(c) > 3
            except Exception as ex:  # noqa: BLE001
                import traceback

                failed.append(f"{route} {params}: {type(ex).__name__}: {ex}\n{traceback.format_exc()[-1500:]}")
    finally:
        T.apply("standard")
    assert not failed, "\n".join(failed)


def _texts(c) -> list[str]:
    """部品の木の文字（ft.Text の value）をすべて集める。"""
    out = []
    if isinstance(c, ft.Text) and isinstance(c.value, str):
        out.append(c.value.replace("\u2011", "-"))   # 改行しないハイフン（C.nobr_hyphen）は「-」として比べる
    for attr in ("content", "controls", "actions", "title"):
        v = getattr(c, attr, None)
        if isinstance(v, ft.Control):
            out += _texts(v)
        elif isinstance(v, list):
            for x in v:
                if isinstance(x, ft.Control):
                    out += _texts(x)
    return out


async def _bop(db, itm_cd):
    r = await db.query("SELECT b.seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                       "WHERE i.itm_cd = $1 AND b.joutai_kbn = 'APPROVED'", [itm_cd])
    return r[0]["seihin_bop_id"]


@pytest.mark.parametrize("theme", ["standard", "fiori", "smartcraft"])
async def test_hikitsugi_no_sousa(db, theme):
    """工程実績入力：次の製品待ちのタブ、工程を終えたロットで次の製品を選ぶ、登録結果で選ぶ（DESIGN_NOTES 93）。"""
    from genpin.services import koutei_jisseki as kj
    from genpin.ui import theme as T
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext
    from genpin.ui.screens import koutei_jisseki as SJ

    ctx = AppContext(FakePage())
    ctx.db = db
    ctx.screens = load_screens()
    await ctx.set_user("nakamura", "SM1")
    try:
        T.apply(theme)
        s = SJ.Jisseki(ctx, {})
        await s.load_list()
        s.tab = 2
        s.draw()
        assert "JP1-0004790911" in _texts(s.root) and "製品111Y（溶接組立）" in _texts(s.root)
        await s.open_lot("JP1-0004790911")
        assert s.y["hikitsugi"]["joutai"] == "MACHI" and "工程がすべて終わりました" in _texts(s.root)
        c = next(x for x in s.y["hikitsugi"]["kouho"] if x["itm_cd"] == "FG-111X")
        await s.select_hikitsugi("JP1-0004790911", c)
        assert (s.y["joutai"], s.y["koutei"]["koutei_mei"]) == ("KAISHI_MACHI", "塗装")
        assert s.y["hikitsugi"]["joutai"] == "SUMI"
        await s.change_hikitsugi()          # 選び直し・未定に戻すのダイアログ（組み立てるだけ）
        # 登録結果：中間品111 の最後（バリ取り）を終えたロットで、次の製品を選ぶ
        no = "JP1-0004790914"
        for q in (180, 180):
            j = await kj.kaishi(db, "nakamura", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1003")
            r = await kj.kanryou(db, "nakamura", j["koutei_jisseki_id"], ryouhin_suu=q)
        s.res, s.res_y, s.scene, s.hikitsugi_sel = r, await kj.lot_yomikomi(db, no, "JP1"), "result", {}
        s.draw()
        assert "次の製品を選んでください（決まるまで在庫に置きます）" in _texts(s.root)
        c = next(x for x in r["lots"][0]["ikisaki"]["hikitsugi"]["kouho"] if x["itm_cd"] == "FG-111Y")
        await s.select_hikitsugi(no, c)
        assert s.hikitsugi_sel[no] == c["seihin_bop_id"] and "10 溶接" in _texts(s.root)
    finally:
        T.apply("standard")


@pytest.mark.parametrize("theme", ["standard", "fiori"])
async def test_kousei_moto_no_hyouji(db, theme):
    """製品構成：製品111X の木・部材表・一覧に、元になる中間品111 の製品BOP を遡って出す（DESIGN_NOTES 94）。"""
    from genpin.ui import theme as T
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext
    from genpin.ui.screens import kousei as SK

    ctx = AppContext(FakePage())
    ctx.db = db
    ctx.screens = load_screens()
    await ctx.set_user("admin", None)
    x, mid = await _bop(db, "FG-111X"), await _bop(db, "MID-111")
    try:
        T.apply(theme)
        k = SK.Kousei(ctx, {"view": "seihin", "bop": str(x)})
        await k.load()
        k.draw()
        assert ("mb", mid) in k.nodes and "元になる中間品（遡り）" in _texts(k.root)
        assert "中間品111 加工" in " ".join(_texts(k.root))
        k.pick(("mb", mid))
        assert "元になる中間品の製品BOP" in _texts(k.root)
        moto_step = next(key for key, n in k.nodes.items() if key[0] == "s" and n.get("moto"))
        k.pick(moto_step)                    # 元の製品BOP の工程を選ぶと、その製品BOP の中身を右に出す
        assert k.nodes[moto_step]["s"]["koutei_mei"] in " ".join(_texts(k.root))
        k.sub = "buzai"
        k.draw()
        assert "元の中間品" in _texts(k.root)
        k.view, k.hiraki = "ichiran", {x}
        k.draw()
        assert "元の中間品" in _texts(k.root)
        k.open_bop(mid)                      # 中間品111 自身には元が無い
        assert not any(key[0] == "mb" for key in k.nodes)
    finally:
        T.apply("standard")


@pytest.mark.parametrize("theme", ["standard", "fiori"])
async def test_kousei_koritsu_wo_hazusu(db, theme, monkeypatch):
    """製品構成：今の版に無い工程を指したまま移せない行は、その工程グループの見直す点の下の「移せない割当を外す」から、
    何を・何件・元に戻せないことを示した確認つきで外せる（DESIGN_NOTES 249）。URL の製品BOP が無ければ一言知らせる。"""
    from test_q_kousei_tsukekae import _koritsu_tsukuru

    from genpin.services import kousei
    from genpin.ui import components as C
    from genpin.ui import theme as T
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext
    from genpin.ui.screens import kousei as SK

    ctx = AppContext(FakePage())
    ctx.db = db
    ctx.screens = load_screens()
    await ctx.set_user("admin", None)
    tsuuchi, kakunin = [], []
    monkeypatch.setattr(ctx, "notify", lambda m, level="info": tsuuchi.append((m, level)))
    monkeypatch.setattr(C, "confirm_dialog", lambda ctx_, title, msg, on_ok, **kw: kakunin.append((title, msg, on_ok, kw)))
    _g1, _g2, b, uid = await _koritsu_tsukuru(db)
    try:
        T.apply(theme)
        k = SK.Kousei(ctx, {"view": "seihin", "bop": "999999"})
        await k.load()
        assert tsuuchi and "製品BOP 999999 が見つかりません" in tsuuchi[0][0] and tsuuchi[0][1] == "warn"
        assert k.bop is not None                     # ほかの製品BOP を開く
        tsuuchi.clear()
        k = SK.Kousei(ctx, {"view": "group", "group": "999999"})
        await k.load()
        assert len(tsuuchi) == 1 and "工程グループ 999999 が見つかりません" in tsuuchi[0][0]
        tsuuchi.clear()
        k = SK.Kousei(ctx, {"view": "seihin", "bop": str(b["seihin_bop_id"])})
        await k.load()
        k.draw()
        assert tsuuchi == []
        k.pick(("u", uid))
        t = " ".join(_texts(k.root))
        assert "移せない割当を外す" in t and "9 件は移せません" in t and "4 件（「直す」で保存し直すと同じ工程へ移ります）" in t
        await k.ask_koritsu_hazusu(k.nodes[("u", uid)]["u"])
        title, msg, on_ok, kw = kakunin[-1]
        m = " ".join(_texts(msg))
        assert title == "移せない割当を外す" and kw.get("danger") and kw.get("ok_text") == "外す"
        assert "移せない 9 件を外します" in m and "PL-MAT-11" in m and "30 メッキ・膜厚選別" in m and "元に戻せません" in m
        assert "進み方 1 件は残し" in m
        await C.call(on_ok)
        assert any("品目の割当 7 件・実施拠点の上書き 1 件・進み方の入る工程 1 件 を外しました" in x for x, _ in tsuuchi)
        assert "移せない割当を外す" not in " ".join(_texts(k.root))
        u = (await kousei.bop_kousei(db, b["seihin_bop_id"]))["shiyou_kasho"][0]
        assert (u["koritsu_nokori"], u["koritsu_utsuseru"]) == (0, 4)
    finally:
        T.apply("standard")


@pytest.mark.parametrize("theme", ["standard", "fiori"])
async def test_trace_shiiresaki_lot_no_hyouji(db, theme):
    """トレース照会：仕入先から受け入れたロットは、一覧と詳細に仕入先ロット番号と受入を出す。"""
    from genpin.services import trace
    from genpin.ui import theme as T
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext
    from genpin.ui.screens import trace_shoukai as ST

    ctx = AppContext(FakePage())
    ctx.db = db
    ctx.screens = load_screens()
    await ctx.set_user("admin", None)
    tr = await trace.koukou_trace(db, "JP1-0004821780")
    n = next(x for x in tr["nodes"] if x["shiiresaki_lot_no"])
    try:
        T.apply(theme)
        s = ST.TraceShoukai(ctx, {"genpinhyo_no": "JP1-0004821780"})
        await s.load()
        s.draw()
        assert f"仕入先ロット {n['shiiresaki_lot_no']}" in " ".join(_texts(s.side_list()))
        s.sel, s.detail = n["lot_id"], await trace.node_shousai(db, n["genpinhyo_no"])
        t = " ".join(_texts(s.side_detail()))
        assert f"仕入先ロット {n['shiiresaki_lot_no']}" in t and n["ukeire_no"] in t
    finally:
        T.apply("standard")


async def test_smartcraft_sagyou_gamen(db):
    """SmartCraft風の工程実績入力：作業リストは指示のカード、作業画面は要点の帯＋斜めの大ボタン（状態で文言が変わる）と
    作業カード。開始すると「終了する」、中断すると「再開する」になる。操作の key は標準と同じ。"""
    from genpin.ui import theme as T
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext
    from genpin.ui.screens import koutei_jisseki as SJ

    ctx = AppContext(FakePage())
    ctx.db = db
    ctx.screens = load_screens()
    await ctx.set_user("takahashi", "PL1")
    try:
        T.apply("smartcraft")
        s = SJ.Jisseki(ctx, {})
        await s.load_list()
        s.draw()
        assert "現品票をスキャンしてください。" in _texts(s.root) and s.root.bgcolor == T.BG
        no = s.slist["chakushu_dekiru"][0]["genpinhyo_no"]
        await s.open_lot(no)
        texts = _texts(s.root)
        assert "現品票" in texts and no in texts and "作業" in texts
        band, _, main = s.root.content.controls[0].content.controls   # 場面ごとのキーを付けた入れ物の中（C.set_body。DESIGN_NOTES 259・275）
        right = main.content.controls[1].content.controls      # 右の列：作業カード → 斜めの大ボタン → 操作
        assert right[1].key == "btn_main" and "btn_main" not in str([c.key for c in band.content.controls])
        y = s.y
        if y["joutai"] == "KAISHI_MACHI" and not y["errors"] and not y["souchi_hitsuyou"]:
            assert "開始する" in texts and "未開始" in texts
            await s.kaishi()
            s.draw()
            assert "終了する" in _texts(s.root) and "作業中" in _texts(s.root)
    finally:
        T.apply("standard")


async def test_smartcraft_sagyou_shiji(db):
    """SmartCraft風の作業カードに、ロットの製造指示・納期（過ぎていれば橙）・急ぎ・在庫切れを出す（標準の左の情報欄・
    作業リストと同じ内容）。指示もかんばんの在庫切れも無いロットでは何も足さない。"""
    from genpin.db.base import set_clock
    from genpin.services import koutei_jisseki as kj
    from genpin.ui import theme as T
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext
    from genpin.ui.screens import koutei_jisseki as SJ
    from conftest import jst

    set_clock(jst(27, 12))
    ctx = AppContext(FakePage())
    ctx.db = db
    ctx.screens = load_screens()
    await ctx.set_user("takahashi", "PL1")
    rows = (await kj.sagyou_list(db, "JP1"))["chakushu_dekiru"]
    okure = next(r for r in rows if r["nouki_okure"])
    kire = next(r for r in rows if r["zaiko_kire"] and not r["seizou_shiji_no"])
    isogi = next(r for r in rows if r["yuusendo_kbn"] == "HIGH")
    nashi = next(r for r in rows if not r["seizou_shiji_no"] and not r["zaiko_kire"])
    try:
        T.apply("smartcraft")
        s = SJ.Jisseki(ctx, {})
        await s.open_lot(okure["genpinhyo_no"])
        card = _find_key(s.root, "sc_work_card")
        sj = _find_key(card, "sc_shiji")
        assert okure["seizou_shiji_no"] in _texts(sj) and f"納期 {okure['nouki_bi']}" in _texts(sj)
        nouki = next(c for c in _all(sj) if isinstance(c, ft.Text) and c.value == f"納期 {okure['nouki_bi']}")
        assert nouki.color == T.ORANGE
        # 1行（作業時間の下）に詰める。良品と不良も1行に並べる（960×768 でカードの下の操作を送らずに見せる）
        assert isinstance(sj, ft.Row) and sj.wrap
        assert any(isinstance(c, ft.Row) and {"良品", "不良"} <= set(_texts(c)) for c in _all(card))
        await s.open_lot(isogi["genpinhyo_no"])
        assert "急ぎ" in _texts(_find_key(s.root, "sc_shiji"))
        await s.open_lot(kire["genpinhyo_no"])
        assert _texts(_find_key(s.root, "sc_shiji")) == ["かんばん", "在庫切れ"]
        await s.open_lot(nashi["genpinhyo_no"])
        assert _find_key(s.root, "sc_shiji") is None and _find_key(s.root, "sc_work_card") is not None
    finally:
        T.apply("standard")


def _all(c):
    """部品の木のすべての部品。"""
    yield c
    for attr in ("content", "controls", "actions", "title"):
        v = getattr(c, attr, None)
        for x in (v if isinstance(v, list) else [v]):
            if isinstance(x, ft.Control):
                yield from _all(x)


def test_close_all_dialogs():
    """画面を移るときに開いているダイアログを閉じる（スナックバーと閉じたものには触らない。何も無くても例外にしない）。"""
    from types import SimpleNamespace

    from genpin.ui import components as C

    class Dlg(ft.AlertDialog):
        def update(self):
            self.n_update = getattr(self, "n_update", 0) + 1

    a, b, closed = Dlg(open=True), Dlg(open=True), Dlg(open=False)
    sb = ft.SnackBar(content=ft.Text("通知"), open=True)
    page = SimpleNamespace(_dialogs=SimpleNamespace(controls=[a, closed, b, sb]))
    assert C.close_all_dialogs(page) == 2
    assert (a.open, b.open, sb.open) == (False, False, True) and not hasattr(closed, "n_update")
    assert C.close_all_dialogs(page) == 0                     # 二重に閉じない
    assert C.close_all_dialogs(SimpleNamespace()) == 0        # ダイアログの束が無いページ
    assert C.close_all_dialogs(SimpleNamespace(_dialogs=SimpleNamespace(controls=[]))) == 0


def test_close_dialog_skips_snackbar():
    """close_dialog は、いちばん上の「ダイアログ」を閉じる（後から出た通知のスナックバーは閉じない）。"""
    from types import SimpleNamespace

    from genpin.ui import components as C

    class Dlg(ft.AlertDialog):
        def update(self):
            pass

    lower, upper = Dlg(open=True), Dlg(open=True)
    sb = ft.SnackBar(content=ft.Text("通知"), open=True)
    ctx = SimpleNamespace(page=SimpleNamespace(_dialogs=SimpleNamespace(controls=[lower, upper, sb])))
    C.close_dialog(ctx)
    assert (lower.open, upper.open, sb.open) == (True, False, True)
    C.close_dialog(ctx)
    assert (lower.open, sb.open) == (False, True)
    C.close_dialog(ctx)                                        # ダイアログが無ければ何もしない（通知は残す）
    assert sb.open
    popped = []                                                # ダイアログの束が無いページは Flet の pop_dialog に任せる
    C.close_dialog(SimpleNamespace(page=SimpleNamespace(pop_dialog=lambda: popped.append(1))))
    assert popped == [1]


def test_footer_order():
    """フッターの並び：壊す操作（danger・destructive）は左へ離し、強調ボタン（primary）は右端。ほかは渡した順。"""
    from genpin.ui import components as C

    p = C.primary_button("確定", lambda: None, key="p")
    a = C.outline_button("変更", lambda: None, key="a")
    d = C.button("取消", lambda: None, kind="danger", key="d")
    t = C.button("廃止", lambda: None, kind="text", destructive=True, key="t")
    b = C.outline_button("打切り", lambda: None, key="b")
    for layout in ("row", "wrap"):
        row = C.footer_bar([p, a, d, t, b], layout=layout).content
        keys = [c.key for c in row.controls if c.key]
        assert keys == ["d", "t", "a", "b", "p"], (layout, keys)
        i_gap = 2   # 壊す操作の後に間（row は伸びる余白、wrap は決まった幅）
        assert row.controls[i_gap].key is None and row.controls[i_gap].content is None


def _find_key(c, key):
    """部品の木から key の部品を探す。"""
    if getattr(c, "key", None) == key:
        return c
    for attr in ("content", "controls", "actions", "title"):
        v = getattr(c, attr, None)
        for x in (v if isinstance(v, list) else [v]):
            if isinstance(x, ft.Control):
                hit = _find_key(x, key)
                if hit is not None:
                    return hit
    return None


@pytest.mark.parametrize("theme", ["standard", "fiori", "smartcraft"])
async def test_ukeire_tanka_gamen(db, theme):
    """受入の単価の欄：倉庫の仕入先受入・有償支給の戻り・法人間の受入で、初期値に仕入単価マスタの値が入る（DESIGN_NOTES 98）。"""
    from genpin.db.base import set_clock
    from genpin.services import idou
    from genpin.ui import theme as T
    from genpin.ui.context import AppContext
    from genpin.ui.screens import idou_shukka_ukeire as SI
    from genpin.ui.screens import souko as SS
    from conftest import jst

    page = FakePage()
    shown = []
    page.show_dialog = lambda d, *a, **k: shown.append(d)
    ctx = AppContext(page)
    ctx.db = db
    await ctx.set_user("ito")
    set_clock(jst(28, 10))
    try:
        T.apply(theme)
        s = SS.Souko(ctx, {"tab": "1"})
        await s.load()
        s.uk["tori"] = {"value": "T-SUP01", "label": "T-SUP01"}
        hin = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'PL-MAT-11'"))[0]["hinmoku_id"]
        s.uk["hin"] = {"value": hin, "label": "PL-MAT-11", "sub": "原材料　kg"}
        await s.uk_tanka_shokichi()
        s.draw()
        assert _find_key(s.root, "uk_tanka").value == "1250" and "JPY/kg" in _texts(s.root)
        # 有償支給の戻り（受入待ち）：外注先 K社 × ランクB の 95
        ui = SI.IdouShukkaUkeire(ctx, {})
        await ui.load()
        no = (await db.query("SELECT shukka_no FROM T_SHUKKA WHERE gaibu_denpyou_no = 'KS-PO-26-0091'"))[0]["shukka_no"]
        await ui.pick(no)
        await ui.dialog_yuushou(ui.sel)
        assert _find_key(shown[-1], "ukeire_tanka").value == "95"
        # 法人間（タイ → 日本）：法人A の取引先 T-B × FG-7310-A の 820
        sh = await idou.shukka(db, "somchai", kyoten_cd="TH1", shukkasaki_kbn="GROUP", aite_houjin_cd="A",
                               meisai=[{"genpinhyo_no": "TH1-0007100003", "suuryou": 10}])
        await ui.reload()
        await ui.pick(sh["shukka_no"])
        await ui.dialog_houjinkan(ui.sel)
        assert _find_key(shown[-1], "ukeire_tanka_0").value == "820"
    finally:
        T.apply("standard")
        set_clock(None)


@pytest.mark.parametrize("theme", ["standard", "smarthr", "fiori", "smartcraft"])
async def test_ukeharai_tab(db, theme):
    """在庫照会の受払：数量の表・明細・CSV は全員、金額・締めのボタンは原価の権限（GENKA）があるときだけ（DESIGN_NOTES 118）。"""
    from datetime import datetime, timedelta, timezone

    from genpin.db.base import set_clock
    from genpin.services import ukeharai
    from genpin.ui import theme as T
    from genpin.ui.context import AppContext
    from genpin.ui.screens import zaiko_shoukai as SZ
    from conftest import jst

    ctx = AppContext(FakePage())
    ctx.db = db
    set_clock(jst(28, 9))
    try:
        T.apply(theme)
        # 作業者（原価の権限なし）：数量だけ。金額を求めても数量になる
        await ctx.set_user("takahashi", "PL1")
        z = SZ.Zaiko(ctx, {"view": "5", "uh": "kingaku"})
        await z.load_master()
        await z.load()
        z.draw()
        tx = _texts(z.root)
        assert z.uh.mode == "suuryou" and not z.uh.kingaku and z.uh.rows
        assert _find_key(z.root, "uh_mode_kingaku") is None and _find_key(z.root, "uh_shime") is None
        assert _find_key(z.root, "uh_csv_shuukei") is not None
        for x in ukeharai.retsu_teigi():   # 列は対応表から
            assert x["mei"] in tx
        assert "加工費" not in tx and "工程なし" in tx and any("11/1〜28" in t for t in tx)
        i = next(i for i, r in enumerate(z.uh.rows) if r["koutei_cd"] == "YOUSETSU")
        await z.uh.open_row(i)
        assert z.uh.meisai["meisai"] and "受払明細" in _texts(z.root) and "産出" in _texts(z.root)
        name, data = await z.uh.csv_data("SHUUKEI")
        assert name.endswith(".csv") and "（金額）" not in data.decode("utf-8")
        ctx.page.width = 1000            # 狭い画面（Fiori は明細を全幅に）
        z.draw()
        await z.uh.close_meisai()
        ctx.page.width = 1280
        # 原価の担当：金額（試算・取引の月）と締めのボタン（今月なので押せず理由を出す）
        await ctx.set_user("suzuki")
        await z.uh.set_mode("kingaku")
        tx = _texts(z.root)
        assert z.uh.kingaku and z.uh.hyou["kingaku"] and "法人A 試算" in tx and "加工費" in tx and "平均単価" in tx
        assert any("取引の月" in t for t in tx) and "11月を締める" in tx
        btn = _find_key(z.root, "uh_shime")
        assert btn is not None and btn.on_click is None and _find_key(z.root, "uh_shime_riyuu") is not None
        await z.uh.open_row(i)
        assert any("kingaku" in x for x in z.uh.meisai["meisai"]) and "期末金額" in _texts(z.root)
        name, data = await z.uh.csv_data("SHUUKEI")
        assert "_kingaku" in name and "（金額）" in data.decode("utf-8")
        # 12月になれば締められる。単価の欠けは赤で止め、直せば締まる
        set_clock(datetime(2026, 12, 1, 12, tzinfo=timezone(timedelta(hours=9))))
        await db.execute("UPDATE T_UKEIRE SET ukeire_tanka = NULL WHERE ukeire_id = (SELECT min(u.ukeire_id) FROM T_UKEIRE u "
                         "JOIN M_KYOTEN k ON k.kyoten_id = u.kyoten_id JOIN M_HOUJIN h ON h.houjin_id = k.houjin_id "
                         "WHERE h.houjin_cd = 'A' AND u.ukeire_nichiji >= '2026-11-01')")
        await z.uh.reload()
        assert _find_key(z.root, "uh_shime").on_click is not None and z.uh.hyou["keikoku"]
        assert any("試算の警告" in t for t in _texts(z.root))
        await z.uh.shime("A", "2026-11")
        assert z.uh.shime_err.code == "SHIME_KAKE" and any("単価・賃率が欠けている" in t for t in _texts(z.root))
        await db.execute("UPDATE T_UKEIRE SET ukeire_tanka = 100 WHERE ukeire_tanka IS NULL")
        await z.uh.shime("A", "2026-11")
        assert z.uh.shime_err is None and z.uh.shime_last["nengetsu"] == "2026-11"
        tx = _texts(z.root)
        assert any(t.startswith("法人A 締め済み") for t in tx) and "12月を締める" in tx
    finally:
        T.apply("standard")
        set_clock(None)


def _heights(col) -> list:
    return [c.height for c in col.controls]


@pytest.mark.parametrize("theme", ["standard", "smarthr", "fiori", "smartcraft"])
async def test_ukeharai_koteiretsu(db, theme):
    """受払表は左の2列（品目・拠点と工程）を固定し、数の列だけを横に送る。両側は同じ縦の送りに入り、行と見出しの高さが
    そろう（縦に送ってもずれない）。右端の影は送れる幅があるときだけ出て、右端まで送ると消える（DESIGN_NOTES 149）。"""
    from genpin.db.base import set_clock
    from genpin.services import ukeharai
    from genpin.ui import theme as T
    from genpin.ui.context import AppContext
    from genpin.ui.screens import zaiko_shoukai as SZ
    from conftest import jst

    class Ev:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    ctx = AppContext(FakePage())
    ctx.db = db
    set_clock(jst(28, 9))
    try:
        T.apply(theme)
        for user, kingaku in (("takahashi", False), ("suzuki", True)):
            await ctx.set_user(user, "PL1")
            z = SZ.Zaiko(ctx, {"view": "5", "uh": "kingaku" if kingaku else ""})
            await z.load_master()
            await z.load()
            z.draw()
            assert z.uh.kingaku == kingaku and z.uh.rows
            ft_ = z.uh.frozen
            fixed, scroll = _find_key(z.root, "uh_fixed"), _find_key(z.root, "uh_scroll")
            assert fixed is not None and scroll is not None and scroll.scroll == ft.ScrollMode.AUTO
            ftx, stx = _texts(fixed), _texts(scroll)
            assert "品目" in ftx and "拠点・工程" in ftx and "工程なし" in ftx
            assert not any(x["mei"] in ftx for x in ukeharai.retsu_teigi(kingaku=kingaku))
            assert all(x["mei"] in stx for x in ukeharai.retsu_teigi(kingaku=kingaku)) and "品目" not in stx
            assert ("平均単価" in stx) == kingaku
            # 同じ縦の送り（固定側と送る側を並べた Row を、送れる Column が包む）
            outer = ft_.control
            assert outer.scroll == ft.ScrollMode.AUTO and fixed in outer.controls[0].controls
            # 行と見出しの高さがそろう（見出し＋行の数も同じ）
            hl, hr = _heights(ft_.left), _heights(ft_.right)
            assert len(hl) == len(hr) == len(z.uh.rows) + 1 and hl == hr and None not in hl
            assert _find_key(z.root, "uh_0") is not None and _find_key(z.root, "uh_s_0") is not None
            # 右端の影：1280 幅では数の列が収まらないので最初から出る。右端まで送ると消え、戻すと出る
            assert ft_.shade.visible
            ft_._on_scroll(Ev(pixels=ft_.scroll_w, max_scroll_extent=ft_.scroll_w - 500))
            assert not ft_.shade.visible
            ft_._on_scroll(Ev(pixels=10, max_scroll_extent=ft_.scroll_w - 500))
            assert ft_.shade.visible
            ft_._on_size(Ev(width=ft_.scroll_w + 50))       # 広い画面で全部の列が収まる
            assert not ft_.shade.visible
            # 送る側の行を押しても固定側と同じ行が選ばれ、両側に選択の地が付く
            i = next(i for i, r in enumerate(z.uh.rows) if r["koutei_cd"] == "YOUSETSU")
            await z.uh.open_row(i)
            if theme == "fiori":    # 明細を開くと左の列は品目・期末残だけ（固定の表は使わない）
                assert z.uh.meisai is not None
            else:
                assert _find_key(z.root, f"uh_{i}").bgcolor == T.SELECTED_BG == _find_key(z.root, f"uh_s_{i}").bgcolor
            await z.uh.close_meisai()
    finally:
        T.apply("standard")
        set_clock(None)


@pytest.mark.parametrize("theme", ["standard", "smarthr", "fiori", "smartcraft"])
async def test_ukeharai_keikoku_tanka(db, theme):
    """受払表の金額の警告「単価なし」から、その受入の単価の訂正を開ける（GENKA の登録）。直すと受払表を開き直し、警告が消える。
    締めた月に入った受入は最初から TANKA_SHIME_ZUMI を赤で出し、「単価を直す」は押せない（DESIGN_NOTES 149）。"""
    from genpin.db.base import set_clock
    from genpin.ui import theme as T
    from genpin.ui.context import AppContext
    from genpin.ui.screens import zaiko_shoukai as SZ
    from genpin.ui.screens import zaiko_ukeharai as UH
    from conftest import jst

    page = FakePage()
    shown = []
    page.show_dialog = lambda d, *a, **k: shown.append(d)
    ctx = AppContext(page)
    ctx.db = db
    set_clock(jst(28, 9))
    try:
        T.apply(theme)
        no = "RC-JP1-261116-0001"
        await db.execute("UPDATE T_UKEIRE SET ukeire_tanka = NULL WHERE ukeire_no = $1", [no])
        await ctx.set_user("suzuki")
        z = SZ.Zaiko(ctx, {"view": "5", "uh": "kingaku"})
        await z.load_master()
        await z.load()
        z.draw()
        ks = [k for k in z.uh.hyou["keikoku"] if k.get("ukeire_no") == no]
        assert ks and ks[0]["code"] == "GENKA_TANKA_NASHI"
        i = z.uh.hyou["keikoku"].index(ks[0])
        if i == 0:
            btn = _find_key(z.root, "uh_tanka_0")
            assert btn is not None and btn.on_click is not None
        # 一覧のダイアログの行のボタン
        await _find_key(z.root, "uh_keikoku").on_click(None)
        assert _find_key(shown[-1], f"uh_tanka_{i}") is not None
        await _find_key(shown[-1], f"uh_tanka_{i}").on_click(None)
        dlg = shown[-1]
        assert "受入単価の訂正" in _texts(dlg) and _find_key(dlg, "dlg_ok").on_click is not None
        f = _find_key(dlg, "tanka_shuusei")
        f.value = "1205"
        await f.on_change(None)
        await _find_key(dlg, "dlg_ok").on_click(None)
        assert (await db.query("SELECT ukeire_tanka FROM T_UKEIRE WHERE ukeire_no = $1", [no]))[0]["ukeire_tanka"] == 1205
        assert not any(k.get("ukeire_no") == no for k in z.uh.hyou["keikoku"])   # 開き直した
        # 締めた月に入った受入：最初から赤、押せない
        await db.execute("UPDATE T_GETSUJI_SHIME SET shime_nengetsu = '2026-11', shime_nichiji = now() "
                         "WHERE houjin_id = (SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = 'A')")
        dlg = await UH.open_ukeire_tanka(ctx, no)
        assert any("月次締めに入っている" in t for t in _texts(dlg)) and _find_key(dlg, "dlg_ok").on_click is None
        # 原価の登録が無い利用者（物流）には開かない。警告のボタンも出ない
        await ctx.set_user("ito")
        assert await UH.open_ukeire_tanka(ctx, no) is None
    finally:
        T.apply("standard")
        set_clock(None)


@pytest.mark.parametrize("theme", ["standard", "smarthr", "fiori", "smartcraft"])
async def test_idou_ukeire_tanka(db, theme):
    """移動・出荷・受入の受入済みの行（法人間の受入・有償支給の戻り）：受け入れた法人の利用者に受入単価（未入力は橙の
    「単価なし」）を出し、GENKA の登録があれば「単価を直す」で訂正できる。締めた月の受入は赤（DESIGN_NOTES 149）。"""
    from genpin.db.base import set_clock
    from genpin.ui import theme as T
    from genpin.ui.context import AppContext
    from genpin.ui.screens import idou_shukka_ukeire as SI
    from conftest import jst

    page = FakePage()
    shown = []
    page.show_dialog = lambda d, *a, **k: shown.append(d)
    ctx = AppContext(page)
    ctx.db = db
    set_clock(jst(28, 9))
    try:
        T.apply(theme)
        await db.execute("UPDATE T_UKEIRE SET ukeire_tanka = NULL WHERE ukeire_no = 'RC-JP1-261126-0001'")
        # 物流（原価の権限なし）：単価は見えるが直せない
        await ctx.set_user("ito", "PL1")
        s = SI.IdouShukkaUkeire(ctx, {"no": "SH-TH1-261126-0001"})   # 法人B → 法人A（受入 RC-JP1-261127-0001）
        await s.load()
        s.draw()
        assert _find_key(s.root, "tanka_0").value.startswith("@820") and _find_key(s.root, "btn_tanka_0") is None
        await s.pick("SH-JP1-261125-0001")                        # 有償支給の戻り（単価なし）
        t = _find_key(s.root, "tanka_0")
        assert t.value == "単価なし" and t.color == T.ORANGE
        await s.pick("SH-JP2-261124-0001")                        # 法人A → 法人B：受入は法人B なので出さない
        assert _find_key(s.root, "tanka_0") is None
        # 原価の担当：直せる
        await ctx.set_user("suzuki")
        await s.pick("SH-JP1-261125-0001")
        btn = _find_key(s.root, "btn_tanka_0")
        assert btn is not None
        await btn.on_click(None)
        dlg = shown[-1]
        f = _find_key(dlg, "tanka_shuusei")
        f.value = "96"
        await f.on_change(None)
        await _find_key(dlg, "dlg_ok").on_click(None)
        assert _find_key(s.root, "tanka_0").value.startswith("@96")
        # 締めた月に入った受入：赤で、押せない
        await db.execute("UPDATE T_GETSUJI_SHIME SET shime_nengetsu = '2026-11', shime_nichiji = now() "
                         "WHERE houjin_id = (SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = 'A')")
        n = len(shown)
        await _find_key(s.root, "btn_tanka_0").on_click(None)
        assert len(shown) == n + 1
        dlg = shown[-1]
        assert any("月次締めに入っている" in t for t in _texts(dlg)) and _find_key(dlg, "dlg_ok").on_click is None
    finally:
        T.apply("standard")
        set_clock(None)


@pytest.mark.parametrize("theme", ["standard", "fiori"])
async def test_ukeire_tanka_shuusei_gamen(db, theme):
    """倉庫の最近の受入：原価の権限があるときだけ行を押して単価を直せる。締めた月の受入は赤で断る（DESIGN_NOTES 99・119）。"""
    from genpin.ui import theme as T
    from genpin.ui.context import AppContext
    from genpin.ui.screens import souko as SS

    page = FakePage()
    shown = []
    page.show_dialog = lambda d, *a, **k: shown.append(d)
    ctx = AppContext(page)
    ctx.db = db
    try:
        T.apply(theme)
        await ctx.set_user("ito", "PL1")      # 物流：単価は見えるが直せない
        s = SS.Souko(ctx, {"tab": "1"})
        await s.load()
        s.draw()
        no = s.uk_rows[0]["ukeire_no"]
        assert s.uk_rows and _find_key(s.root, f"row_{no}").on_click is None
        assert s.tanka_dialog(no) is None
        await ctx.set_user("admin", "PL1")    # 管理者（全権）：直せる
        s.draw()
        assert _find_key(s.root, f"row_{no}").on_click is not None
        dlg = s.tanka_dialog(no)
        # 欄の値を変えて直す
        f = _find_key(dlg, "tanka_shuusei")
        f.value = "1234.5"
        await f.on_change(None)
        await _find_key(dlg, "dlg_ok").on_click(None)
        r = next(x for x in s.uk_rows if x["ukeire_no"] == no)
        assert str(r["ukeire_tanka"]).startswith("1234.5")
        # 締めた月に入った受入は直せない（赤）
        await db.execute("UPDATE T_GETSUJI_SHIME SET shime_nengetsu = '2026-11', shime_nichiji = now() "
                         "WHERE houjin_id = (SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = 'A')")
        dlg = s.tanka_dialog(no)
        f = _find_key(dlg, "tanka_shuusei")
        f.value = "1"
        await f.on_change(None)
        await _find_key(dlg, "dlg_ok").on_click(None)
        assert any("月次締めに入っている" in t for t in _texts(dlg))
    finally:
        T.apply("standard")



@pytest.mark.parametrize("theme", ["standard", "smarthr", "fiori", "smartcraft"])
async def test_juchu_gamen(db, theme):
    """受注の画面：一覧（警告の札・納期遅れ）→ 詳細 → 行の引当の選び直し → 出荷準備（→ 倉庫へ）→ 登録（単価の初期値・
    登録と同時に引当）→ 取込（エラーの表・成功）。権限：営業は登録系あり、倉庫の人は参照だけ、作業者は開けない（DESIGN_NOTES 133〜）。"""
    from genpin.db.base import set_clock
    from genpin.services import torikomi
    from genpin.ui import theme as T
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext
    from genpin.ui.screens import juchu as SJ
    from conftest import jst

    page = FakePage()
    shown = []
    page.show_dialog = lambda d, *a, **k: shown.append(d)
    ctx = AppContext(page)
    ctx.db = db
    ctx.screens = load_screens()
    ctx.kengen_mode = True
    set_clock(jst(27, 12))
    try:
        T.apply(theme)
        await ctx.set_user("watanabe")
        s = SJ.Juchu(ctx, {})
        await s.load()
        s.draw()
        tx = _texts(s.root)
        assert s.touroku and len(s.rows) == 8 and "納期遅れ" in tx and "自動解除" in tx and "警告 2" in tx
        assert _find_key(s.root, "btn_new") is not None and _find_key(s.root, "btn_saihikiate") is not None
        # 一部引当（C5001-PO-7750：300 のうち 200）を開き、行を選んで引当を選び直す
        no = next(r["juchu_no"] for r in s.rows if r["kokyaku_chuumon_no"] == "C5001-PO-7750")
        await s.open(no)
        assert s.d["shinchoku"] == "ICHIBU" and any(t.startswith("明細") for t in _texts(s.root))
        s.pick_gyou(1)
        assert "引き当てたロット" in _texts(s.root) and _find_key(s.root, "btn_hk") is not None
        await s.open_hk(1)
        assert s.hk and _find_key(s.root, "btn_hk_ok") is not None
        if s.hk["k"]["kouho"]:
            first = s.hk["k"]["kouho"][0]
            s.hk["qty"] = {first["genpinhyo_no"]: str(min(first["aki"], s.hk["k"]["hitsuyou"]))}
            await s.hk_do()
            assert s.hk is None and s.err is None and s.last
        # 出荷準備：引当のある行を選ぶダイアログ → 準備中の出荷 → 倉庫でピッキングへのボタン
        dlg = s.junbi_dialog()
        await _find_key(dlg, "dlg_ok").on_click(None)
        assert s.last and s.last.get("shukka_no")
        assert _find_key(s.root, "btn_to_souko") is None      # 営業は倉庫の画面を開けない（ピッキングは倉庫の人）
        ctx.kengen_mode = False
        s.draw()
        assert _find_key(s.root, "btn_to_souko") is not None
        ctx.kengen_mode = True
        assert s.d["shinchoku"] == "JUNBI"
        # 行の変更のダイアログ（納期）
        dlg = s.henkou_dialog(1)
        f = _find_key(dlg, "hk_nouki")
        f.value = "2026-12-24"
        await f.on_change(None)
        await _find_key(dlg, "dlg_ok").on_click(None)
        assert str(s.g(1)["nouki_bi"])[:10] == "2026-12-24"
        # 登録：受注先と品目を選ぶと単価の初期値（販売単価マスタ）、登録と同時に引当
        await s.back()
        await s.start_new()
        s.new["saki"] = next(k for k in s.kouho if k["torihikisaki_cd"] == "T-CUST01")
        hin = (await master_hin(db, "FG-9100"))
        g = s.new["gyou"][0]
        g["hin"] = hin
        await s.tanka_shokichi(g)
        assert g["tanka"] == "450"
        g.update({"qty": "10", "nouki": "2026-12-20"})
        s.new["hikiate"] = True
        s.draw()
        assert _find_key(s.root, "btn_touroku").on_click is not None
        await s.do_touroku()
        assert s.new is None and s.d and s.d["meisai"][0]["hanbai_tanka"] == 450
        # FG-9100 の在庫はサンプルの受注で引当済み：ある分だけ（0）引き当て、足りないことを橙で出す
        assert "hikiate_kekka" in s.d and s.last["kind"] == "warn" and any("足りません" in t for t in _texts(s.root))
        # 行の追加
        await s.start_tsuika()
        s.new["gyou"][0].update({"hin": hin, "qty": "5", "nouki": "2026-12-22", "tanka": ""})
        await s.do_touroku()
        assert len(s.d["meisai"]) == 2 and s.d["meisai"][1]["hanbai_tanka"] is None
        # 取込：エラーの表と成功
        s.tab = 1
        s.draw()
        assert _find_key(s.root, "btn_template") is not None
        bad = "顧客注文番号,受注先区分,取引先コード,出荷拠点,品目コード,数量,納期\nX-1,顧客,T-CUST01,JP1,NO-SUCH,1,2026-12-10\n"
        await s.torikomi_bytes("bad.csv", bad.encode("utf-8"), confirm=False)
        assert s.tk["err"] is not None and s.tk["err"].code == "JUCHU_TORIKOMI_ERR" and "ファイルの行" in _texts(s.root)
        name, data = torikomi.juchu_template()
        await s.torikomi_bytes(name, data, confirm=False)
        assert s.tk["res"]["kensuu"] == 1 and "1 件の受注を取り込みました" in _texts(s.root)
        # 倉庫の人（物流）：開けるが参照だけ（登録系のボタン・取込のタブが無い）
        await ctx.set_user("ito")
        assert ctx.can_open(SJ)
        s = SJ.Juchu(ctx, {"no": no})
        await s.load()
        s.draw()
        assert not s.touroku and s.d and _find_key(s.root, "btn_new") is None and _find_key(s.root, "btn_junbi") is None
        assert _find_key(s.root, "tab_1") is None
        s.pick_gyou(1)
        assert _find_key(s.root, "btn_hk") is None and _find_key(s.root, "btn_souko_0") is not None
        # 作業者：開けない
        await ctx.set_user("takahashi", "PL1")
        assert not ctx.can_open(SJ)
    finally:
        T.apply("standard")
        set_clock(None)
        ctx.kengen_mode = False


async def master_hin(db, itm_cd):
    from genpin.services import master
    return next(h for h in await master.hinmoku_list(db, houjin_cd="A") if h["itm_cd"] == itm_cd)


@pytest.mark.parametrize("theme", ["standard", "fiori"])
async def test_zaiko_hikiate_retsu(db, theme):
    """在庫照会：品目別とロット別（在庫だけの明細）に引当済・引当可能の列（DESIGN_NOTES 128・137）。"""
    from genpin.ui import theme as T
    from genpin.ui.context import AppContext
    from genpin.ui.screens import zaiko_shoukai as SZ

    ctx = AppContext(FakePage())
    ctx.db = db
    await ctx.set_user("watanabe")
    try:
        T.apply(theme)
        z = SZ.Zaiko(ctx, {})
        await z.load_master()
        await z.load()
        z.draw()
        if theme == "standard":
            assert "引当済" in _texts(z.root) and "引当可能" in _texts(z.root)
        i = next(i for i, r in enumerate(z.rows) if r["itm_cd"] == "FG-9100" and r["butsuri_joutai_kbn"] == "STOCK"
                 and r["kyoten_cd"] == "JP1" and not r["horyuu_flg"])
        await z.open_row(i)
        tx = _texts(z.root)
        assert "引当済" in tx and "引当可能" in tx and "使用箇所に入ってから" not in tx
    finally:
        T.apply("standard")


@pytest.mark.parametrize("theme", ["standard", "smarthr"])
def test_topbar_gamenmei_960(theme):
    """標準の上部バー：画面名は残りの幅に収まり、入らなければ「…」で切る（960 幅で長い画面名〈移動・出荷・受入〉が
    右の利用者を押し出していた）。パンくずの行が伸び縮みする枠に入り、画面名は1行・省略つきで伸び縮みする。"""
    from genpin.ui import theme as T
    from genpin.ui.app import Shell
    from genpin.ui.context import AppContext

    try:
        T.apply(theme)
        page = FakePage()
        page.width = 960
        sh = Shell(page, AppContext(page))
        crumb = _find_key(sh.root, "crumb")
        assert crumb is not None and crumb.expand
        assert sh.title_text.expand and sh.title_text.max_lines == 1
        assert sh.title_text.overflow == ft.TextOverflow.ELLIPSIS
    finally:
        T.apply("standard")


def test_hoshu_hizuke_retsu_haba():
    """マスタ保守の一覧：日付の列は px で固定（比率の列では日付が2行に折れていた）。文字・参照は比率2、ほかは比率1。"""
    from genpin.ui.screens.master_hoshu import _col_w

    assert _col_w({"kind": "date"}) >= 100
    assert _col_w({"kind": "text"}) == 2 and _col_w({"kind": "ref"}) == 2 and _col_w({"kind": "int"}) == 1
