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
    ("/zaiko", {"view": "4"}),
    ("/hinshitsu", {}), ("/hinshitsu", {"no": "JP1-0004821771"}), ("/hinshitsu", {"tab": "1"}), ("/hinshitsu", {"tab": "2"}),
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
        out.append(c.value)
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
        band, _, main = s.root.content.controls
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
