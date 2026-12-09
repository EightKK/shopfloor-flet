"""(q) 製品構成の再レビューの指摘：作成中の版は対象ごとに1つ（DESIGN_NOTES 251）、承認の確認の差を中身で比べて名前で出す（252）、
工程グループの承認の確認に製品側の付け替えの見通し（253）、写して作るときの適用開始日（254）、品目割当の重複の文、
付け替えで移せないものの種類、開く先の行（sel）。画面：入力の破棄の確認（数の欄の比べ方・画面を離れるときの登録）、
選ぶダイアログの高さと区分のボタン、承認の確認の文。"""
import pytest
from test_q_kousei_tsukekae import _han, _kyoten, _sm, _steps, _uwagaki

from genpin.db.base import update
from genpin.services import hoshu, kousei
from genpin.services.errors import GyoumuError


async def _appr(db, itm_cd: str) -> dict:
    return next(b for b in await kousei.kousei_ichiran(db) if b["itm_cd"] == itm_cd and b["joutai_kbn"] == "APPROVED")


async def _bop(db, bid: int) -> dict:
    return await kousei.bop_kousei(db, bid)


async def _group(db, gid: int) -> dict:
    return next(g for g in await kousei.koutei_group_ichiran(db) if g["koutei_group_id"] == gid)


async def test_sakusei_chuu_no_han_wa_hitotsu(db):
    """作成中の版がある対象には新しい版を作らない（製品BOP・工程グループ・作業標準・検査規格。DESIGN_NOTES 251）。
    削除すれば作れる。前の作り方で残った複数の作成中の版は、承認の確認に「ほかの作成中の版」として出す。"""
    x = await _appr(db, "FG-111X")
    v2 = await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", x["seihin_bop_id"])
    for src in (x["seihin_bop_id"], v2["id"]):           # 承認済の版からも、作成中の版からも作らない
        with pytest.raises(GyoumuError) as e:
            await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", src)
        assert e.value.code == "HOSHU_HAN_SAKUSEI_CHUU_ARI" and e.value.detail["draft_id"] == v2["id"]
        assert f"作成中の版{v2['han']}" in e.value.message
    g = next(g for g in await kousei.koutei_group_ichiran(db) if g["koutei_group_cd"] == "G-111A")
    await hoshu.han_shinki(db, "admin", "M_KOUTEI_GROUP", g["koutei_group_id"])
    with pytest.raises(GyoumuError) as e:
        await hoshu.han_shinki(db, "admin", "M_KOUTEI_GROUP", g["koutei_group_id"])
    assert e.value.code == "HOSHU_HAN_SAKUSEI_CHUU_ARI"
    fg = await _appr(db, "FG-7310-A")
    hy = fg["shiyou_kasho"][0]["steps"][1]["sagyou_hyoujun"][0]
    await hoshu.han_shinki(db, "admin", "M_SAGYOU_HYOUJUN", hy["sagyou_hyoujun_id"])
    with pytest.raises(GyoumuError) as e:
        await hoshu.han_shinki(db, "admin", "M_SAGYOU_HYOUJUN", hy["sagyou_hyoujun_id"])
    assert e.value.code == "HOSHU_HAN_SAKUSEI_CHUU_ARI"
    k = (await db.query("SELECT kensa_kikaku_id AS id FROM M_KENSA_KIKAKU WHERE joutai_kbn = 'APPROVED' AND sakujo_flg = 0 "
                        "ORDER BY 1 LIMIT 1"))[0]["id"]
    await hoshu.han_shinki(db, "admin", "M_KENSA_KIKAKU", k)
    with pytest.raises(GyoumuError) as e:
        await hoshu.han_shinki(db, "admin", "M_KENSA_KIKAKU", k)
    assert e.value.code == "HOSHU_HAN_SAKUSEI_CHUU_ARI"
    # 削除すれば作れる（版の番号は使い回さない）
    await kousei.sakujo(db, "admin", "M_SEIHIN_BOP", v2["id"])
    v3 = await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", x["seihin_bop_id"])
    assert v3["han"] == v2["han"] + 1
    # 前の作り方で残った作成中の版（版3 と、もう1つ）：承認の確認に出す
    await update(db, "M_SEIHIN_BOP", v3["id"], {"joutai_kbn": "OBSOLETE"}, "admin", "TEST")
    v4 = await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", x["seihin_bop_id"])
    await update(db, "M_SEIHIN_BOP", v3["id"], {"joutai_kbn": "DRAFT"}, "admin", "TEST")
    m = await kousei.shounin_mitooshi(db, "M_SEIHIN_BOP", v4["id"])
    assert m["hoka_sakusei"] == [v3["han"]]
    assert (await kousei.shounin_mitooshi(db, "M_SEIHIN_BOP", x["seihin_bop_id"]))["hoka_sakusei"] == [v3["han"], v4["han"]]


async def test_shounin_no_sa_wa_nakami_de_kuraberu(db):
    """承認の確認の差は件数ではなく中身で比べる（DESIGN_NOTES 252）：使用箇所の順番だけ変えた版は「同じ」にならない。
    既定の拠点・標準LT・拠点の上書き・品目割当の数量・扱い・進み方の差も1件ずつ名前で出す。どれも一致した時だけ「同じ」。"""
    a = await _appr(db, "FG-7310-A")
    n = await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", a["seihin_bop_id"])
    m = await kousei.shounin_mitooshi(db, "M_SEIHIN_BOP", n["id"])
    assert m["onaji"] and m["sa"] == ["前の版と同じ内容です"]
    b = await _bop(db, n["id"])
    us = {u["koutei_group_cd"]: u for u in b["shiyou_kasho"]}
    await hoshu.hoshu_hozon(db, "admin", "M_BOP_SHIYOU_KASHO", {"shiyou_jun": "45"}, us["G-LD"]["bop_shiyou_kasho_id"])
    m = await kousei.shounin_mitooshi(db, "M_SEIHIN_BOP", n["id"])
    assert not m["onaji"] and m["sa"] == ["順番を変更：G-LD 30→45"], m["sa"]
    await hoshu.hoshu_hozon(db, "admin", "M_BOP_SHIYOU_KASHO", {"kitei_jisshi_kyoten_id": await _kyoten(db, "JP1"),
                                                                "hyoujun_lt": "3.5"}, us["G-KK"]["bop_shiyou_kasho_id"])
    sm = us["G-SM"]
    mekki = next(s for s in sm["steps"] if s["koutei_cd"] == "MEKKI")
    await _uwagaki(db, sm["bop_shiyou_kasho_id"], mekki["koutei_group_step_id"])
    w = next(x for x in mekki["tounyuu"] if x["itm_cd"] == "PL-MAT-14")
    await hoshu.hoshu_hozon(db, "admin", "M_BOP_HINMOKU_WARIATE", {"kousei_suuryou": "0.006"}, w["bop_hinmoku_wariate_id"])
    r = b["seni"][0]
    await kousei.sakujo(db, "admin", "M_BOP_SENI", r["bop_seni_id"])
    m = await kousei.shounin_mitooshi(db, "M_SEIHIN_BOP", n["id"])
    sa = m["sa"]
    assert "既定の実施拠点を変更：G-KK JP2→JP1" in sa and "標準LTを変更：G-KK 2日→3.5日" in sa, sa
    assert "拠点の上書きを足す：30 メッキ・膜厚選別（G-SM）JP2" in sa, sa
    assert "数量を変更：PL-MAT-14（30 メッキ・膜厚選別） 0.002→0.006" in sa, sa
    assert any(x.startswith("外す：進み方 ") for x in sa) and len(sa) == 6, sa
    # 同じ値の表記違い（0.0060）は差にしない
    await hoshu.hoshu_hozon(db, "admin", "M_BOP_HINMOKU_WARIATE", {"kousei_suuryou": "0.0020"}, w["bop_hinmoku_wariate_id"])
    assert not any(x.startswith("数量を変更") for x in (await kousei.shounin_mitooshi(db, "M_SEIHIN_BOP", n["id"]))["sa"])


async def test_group_no_sa_to_tsukekae_no_mitooshi(db):
    """工程グループの承認の確認：工程の順番・種別、進み方の差を名前で出す（DESIGN_NOTES 252）。前の版を使う製品ごとに、
    この版へ付け替えたときの見通し（移せる行の数・移せない工程と件数。DESIGN_NOTES 253）を出す。"""
    g1 = next(g for g in await kousei.koutei_group_ichiran(db) if g["koutei_group_cd"] == "G-111A")
    g2 = (await hoshu.han_shinki(db, "admin", "M_KOUTEI_GROUP", g1["koutei_group_id"]))["id"]
    m = await kousei.shounin_mitooshi(db, "M_KOUTEI_GROUP", g2)
    assert m["onaji"] and [t["itm_cd"] for t in m["tsukekae"]] == ["MID-111"]
    t = m["tsukekae"][0]
    assert t["utsusenai_kensuu"] == 0 and t["utsuseru"] == 4
    st = await _steps(db, g2)
    await hoshu.hoshu_hozon(db, "admin", "M_KOUTEI_GROUP_STEP", {"step_no": "15"}, st[10]["id"])
    m = await kousei.shounin_mitooshi(db, "M_KOUTEI_GROUP", g2)
    assert m["sa"] == ["順番を変更：プレス 10→15"], m["sa"]
    await hoshu.hoshu_hozon(db, "admin", "M_KOUTEI_GROUP_STEP", {"step_no": "10"}, st[10]["id"])
    await kousei.sakujo(db, "admin", "M_KOUTEI_GROUP_STEP", st[20]["id"])        # バリ取りを外す
    m = await kousei.shounin_mitooshi(db, "M_KOUTEI_GROUP", g2)
    assert "外す：20 バリ取り" in m["sa"] and any(x.startswith("外す：進み方 10 プレス → 20 バリ取り") for x in m["sa"]), m["sa"]
    t = m["tsukekae"][0]
    assert t["utsusenai_kensuu"] == 2 and t["utsuseru"] == 2 and t["shurui"] == "品目の割当"
    assert [(x["step_no"], x["koutei_mei"]) for x in t["utsusenai"]] == [(20, "バリ取り")]


async def test_futai_no_sa(db):
    """作業標準：手順の内容・標準作業時間の差を出す（数ではなく中身。DESIGN_NOTES 252）。"""
    fg = await _appr(db, "FG-7310-A")
    hy = fg["shiyou_kasho"][0]["steps"][1]["sagyou_hyoujun"][0]
    n = await hoshu.han_shinki(db, "admin", "M_SAGYOU_HYOUJUN", hy["sagyou_hyoujun_id"])
    t = (await db.query("SELECT sagyou_hyoujun_tejun_id AS id, tejun_no FROM M_SAGYOU_HYOUJUN_TEJUN WHERE sagyou_hyoujun_id = $1 "
                        "AND sakujo_flg = 0 ORDER BY tejun_no LIMIT 1", [n["id"]]))[0]
    await hoshu.hoshu_hozon(db, "admin", "M_SAGYOU_HYOUJUN_TEJUN", {"tejun_naiyou": "あたらしい手順"}, t["id"])
    m = await kousei.shounin_mitooshi(db, "M_SAGYOU_HYOUJUN", n["id"])
    assert not m["onaji"] and len(m["sa"]) == 1 and m["sa"][0].startswith(f"内容を変更：手順 {t['tejun_no']} "), m["sa"]
    assert m["sa"][0].endswith("→あたらしい手順")


async def test_utsusenai_shurui_to_juufuku_to_tekiyou(db):
    """付け替えで移せないのが拠点の上書きだけなら、文も「実施拠点の上書き」と言う。同じ工程に同じ品目を2回足すと、
    どの品目かと直し方を言う。写して作るときは入れた適用開始日にする（DESIGN_NOTES 254）。"""
    g1, _b, uid = await _sm(db)
    s1 = await _steps(db, g1)
    for w in await db.query("SELECT bop_hinmoku_wariate_id AS id FROM M_BOP_HINMOKU_WARIATE WHERE bop_shiyou_kasho_id = $1 "
                            "AND koutei_group_step_id = $2 AND sakujo_flg = 0", [uid, s1[30]["id"]]):
        await hoshu.hoshu_sakujo(db, "admin", "M_BOP_HINMOKU_WARIATE", w["id"])
    await _uwagaki(db, uid, s1[30]["id"])
    g2 = await _han(db, g1)
    await kousei.sakujo(db, "admin", "M_KOUTEI_GROUP_STEP", (await _steps(db, g2))[30]["id"])
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "admin", "M_BOP_SHIYOU_KASHO", {"koutei_group_id": g2}, uid)
    assert e.value.code == "BOP_TSUKEKAE_FUKA" and "の実施拠点の上書き 1 件" in e.value.message
    assert "品目の割当" not in e.value.message and "先に実施拠点の上書きを外す" in e.value.message
    # 品目割当の重複
    w = (await db.query("""SELECT w.* FROM M_BOP_HINMOKU_WARIATE w WHERE bop_shiyou_kasho_id = $1 AND sakujo_flg = 0
                           AND tounyuu_sanshutsu_kbn = 'IN' ORDER BY 1 LIMIT 1""", [uid]))[0]
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "admin", "M_BOP_HINMOKU_WARIATE", {
            "bop_shiyou_kasho_id": uid, "koutei_group_step_id": w["koutei_group_step_id"], "tounyuu_sanshutsu_kbn": "IN",
            "hinmoku_id": w["hinmoku_id"], "kousei_suuryou": "2"})
    assert e.value.code == "BOP_WARIATE_JUUFUKU" and "この工程にはもう SEMI-2030" in e.value.message and "「直す」" in e.value.message
    await hoshu.hoshu_hozon(db, "admin", "M_BOP_HINMOKU_WARIATE", {"kousei_suuryou": "2"}, w["bop_hinmoku_wariate_id"])  # 自分は可
    # 写して作るときの適用開始日
    y = await _appr(db, "FG-111Y")
    n = await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", y["seihin_bop_id"], tekiyou_kaishi_bi="2026-11-20")
    assert str((await _bop(db, n["id"]))["tekiyou_kaishi_bi"])[:10] == "2026-11-20"


# ---------------------------------------------------------------------------------------------------- 画面
async def _ctx(db):
    from test_ui_screens import FakePage

    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext

    ctx = AppContext(FakePage())
    ctx.db = db
    ctx.screens = load_screens()
    await ctx.set_user("admin", None)
    return ctx


def test_onaji_ka():
    """入力の破棄の確認：数の欄は数として比べる（「1」と「1.000」は同じ。文字の欄は文字で比べる）。"""
    from genpin.ui.screens.kousei import _onaji_ka

    assert _onaji_ka("1", "1.000000", "num") and _onaji_ka("10", "10", "int") and not _onaji_ka("1", "2", "num")
    assert not _onaji_ka("1", "1.0", "text") and _onaji_ka(None, "", "num") and not _onaji_ka("x", "1", "num")


@pytest.mark.parametrize("theme", ["standard", "fiori"])
async def test_gamen_sakusei_chuu_to_shounin_kakunin(db, theme, monkeypatch):
    """承認済の版の主操作は、作成中の版があれば「作成中の版N を開く」。承認の確認は差を5件まで名前で出し、残りは件数。
    画面は build で「離れる前の確認」を登録し、入力が変わっていれば破棄を確かめる（数の表記違いは変わったにしない）。"""
    from test_ui_screens import _texts

    from genpin.ui import components as C
    from genpin.ui import theme as T
    from genpin.ui.screens import kousei as SK

    ctx = await _ctx(db)
    kakunin = []
    monkeypatch.setattr(C, "confirm_dialog", lambda ctx_, title, msg, on_ok, **kw: kakunin.append((title, msg, on_ok, kw)))
    a = await _appr(db, "FG-7310-A")
    n = await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", a["seihin_bop_id"])
    b = await _bop(db, n["id"])
    for u in b["shiyou_kasho"]:      # 7 件の差（順番 4・標準LT 3）
        await hoshu.hoshu_hozon(db, "admin", "M_BOP_SHIYOU_KASHO", {"shiyou_jun": str(u["shiyou_jun"] + 5),
                                                                    "hyoujun_lt": str(u["hyoujun_lt"] + 1)},
                                u["bop_shiyou_kasho_id"])
    try:
        T.apply(theme)
        root = await SK.build(ctx, {"view": "seihin", "bop": str(a["seihin_bop_id"])})
        assert ctx.leave_guard is not None
        t = _texts(root)
        assert f"作成中の版{n['han']} を開く" in t and "製品BOP の新しい版を作る" not in t
        k = SK.Kousei(ctx, {"view": "seihin", "bop": str(n["id"])})
        await k.load()
        k.draw()
        await k.han_shounin("M_SEIHIN_BOP", n["id"])
        title, msg, _ok, _kw = kakunin[-1]
        m = _texts(msg)
        assert title == "承認" and "前の版との違い（8 件）" in m and "・順番を変更：G-SM 10→15" in m and "ほか 3 件" in m, m
        assert sum(1 for x in m if x.startswith("・")) == 5
        # 入力の破棄：数の表記違いは変わっていない
        u = k.bop["shiyou_kasho"][0]
        k.pick(("u", u["bop_shiyou_kasho_id"]))
        k.f_usage(k.bop, u)
        v = str(k.form["vals"]["hyoujun_lt"])
        k.form["vals"]["hyoujun_lt"] = v + ("0" if "." in v else ".00")
        assert not k.dirty()
        k.form["vals"]["hyoujun_lt"] = "9"
        assert k.dirty()
        moved = []
        kakunin.clear()
        k.guard(lambda: moved.append(1), on_cancel=lambda: moved.append("back"))
        assert moved == [] and kakunin[-1][0] == "入力の破棄" and kakunin[-1][3].get("on_cancel") is not None
        kakunin[-1][3]["on_cancel"]()
        assert moved == ["back"] and k.form is not None
        await C.call(kakunin[-1][2])
        assert moved == ["back", 1] and k.form is None
    finally:
        T.apply("standard")


async def test_shell_kiroku_to_modoru(db):
    """シェル：URL への記録が続いても、記録したルートの通知では作り直さない。ブラウザの戻るで入力中なら「離れる前の確認」を
    問い合わせ、「入力に戻る」なら元の URL を積み直す。作り直すたびに登録を外す。"""
    from types import SimpleNamespace

    from test_ui_screens import FakePage

    from genpin.ui import components as C
    from genpin.ui.app import Shell
    from genpin.ui.context import AppContext

    page = FakePage()
    page.route = "/kousei"
    ctx = AppContext(page)
    sh = Shell(page, ctx)
    renders, pushed = [], []

    async def render(route=None):
        renders.append(route)
        ctx.leave_guard = None

    sh.render = render
    orig_spawn = C.spawn
    try:
        C.spawn = lambda fn, *a: pushed.append((getattr(fn, "__name__", ""), a))
        ctx.navigate("/kousei", _kiroku=True, view="seihin", bop=1)
        ctx.navigate("/kousei", _kiroku=True, view="seihin", bop=2)
        assert [a for _n, a in pushed] == [("/kousei?view=seihin&bop=1",), ("/kousei?view=seihin&bop=2",)]
        await sh.on_route_change(SimpleNamespace(route="/kousei?view=seihin&bop=1"))   # 1回目の通知が後から来ても
        await sh.on_route_change(SimpleNamespace(route="/kousei?view=seihin&bop=2"))
        assert renders == [] and sh.kiroku_routes == []
        asked = []
        ctx.leave_guard = lambda proceed, on_cancel=None: asked.append((proceed, on_cancel))
        await sh.on_route_change(SimpleNamespace(route="/kousei?view=ichiran"))      # ブラウザの戻る
        assert renders == [] and len(asked) == 1
        pushed.clear()
        asked[0][1]()                                                                 # 入力に戻る：元の URL を積み直す
        assert pushed[-1][1] == ("/kousei?view=seihin&bop=2",) and sh.kiroku_routes == ["/kousei?view=seihin&bop=2"]
        await sh.on_route_change(SimpleNamespace(route="/kousei?view=seihin&bop=2"))
        assert renders == []
        ctx.navigate("/zaiko")                                                        # 左ナビ：確かめてから移る
        assert len(asked) == 2 and not any(a == ("/zaiko",) for _n, a in pushed)
        asked[1][0]()
        assert pushed[-1][1] == ("/zaiko",)
    finally:
        C.spawn = orig_spawn


def test_choice_dialog_no_takasa():
    """選ぶダイアログ：区分は文字の幅のボタンを1行に並べ（折り返す）、隠す切替も同じ行。一覧の高さは画面の高さに収める。"""
    from types import SimpleNamespace

    import flet as ft

    from genpin.ui import components as C

    shown = []
    page = SimpleNamespace(height=768, show_dialog=lambda d: shown.append(d))
    ctx = SimpleNamespace(page=page)
    items = [{"value": i, "label": f"品目{i}", "kbn": "RAW" if i % 2 else "MID"} for i in range(30)]
    C.choice_dialog(ctx, "品目", items, lambda v: None, height=460, kubun=[("すべて", None), ("原材料", "RAW"), ("中間品", "MID")],
                    kakusu=("廃止の版も出す", lambda it: False))
    body = shown[-1].content.content
    head, lst = body.controls[0], body.controls[-1]
    chips = body.controls[1]
    assert isinstance(chips, ft.Row) and chips.wrap and len(chips.controls) == 4
    assert all(b.alignment is None and b.width is None and not b.expand for b in chips.controls)
    assert lst.height <= 768 - 250 - 64 - 56 and lst.height < 460
    assert head is not None
