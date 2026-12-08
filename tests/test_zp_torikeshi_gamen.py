"""(zp) 取消の入口（画面）：移動・出荷・受入の「取消」と分割・統合の「取消」タブ（DESIGN_NOTES 222〜226 の画面側）。

全テーマで組めること、権限で入口を出し分けること、取り消せない候補は理由つきで押せないこと、理由が空なら取り消さないこと、
実行でサービスが呼ばれて候補・取り消した取引が変わること、取り消した取引がトレース照会で「取消」「無効」と分かること。"""
import pytest

pytest.importorskip("flet")

import flet as ft  # noqa: E402

from genpin.db.base import set_clock  # noqa: E402
from genpin.services import idou, lot_henkan, trace  # noqa: E402
from conftest import assert_balances, jst, seed_haibun_torikeshi  # noqa: E402
from test_ui_screens import FakePage, _find_key, _texts  # noqa: E402

RIYUU = "入力の誤り"


class DlgPage(FakePage):
    """出したダイアログを覚えるページ。"""

    def __init__(self):
        super().__init__()
        self.dialogs: list = []

    def show_dialog(self, d, *a, **k):
        self.dialogs.append(d)


async def _ctx(db, login, sagyouku=None, *, kengen_mode=False):
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext

    ctx = AppContext(DlgPage())
    ctx.db = db
    ctx.screens = load_screens()
    await ctx.set_user(login, sagyouku)
    ctx.kengen_mode = kengen_mode
    ctx.notes = []
    ctx.notify = lambda m, level="info": ctx.notes.append((m, level))
    return ctx


async def _shukka(db):
    """JP1 から顧客への直接の出荷（1780 の 40 個）。"""
    await seed_haibun_torikeshi(db)
    set_clock(jst(28, 10))
    return await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                             meisai=[{"genpinhyo_no": "JP1-0004821780", "suuryou": 40}])


async def _joutai(db, shukka_no):
    return (await db.query("SELECT joutai_kbn, torikeshi_riyuu FROM T_SHUKKA WHERE shukka_no = $1", [shukka_no]))[0]


@pytest.mark.parametrize("theme", ["standard", "smarthr", "fiori", "smartcraft"])
async def test_torikeshi_gamen_kumitate(db, theme):
    """取消の入口のある画面がどのテーマでも組め、候補・取り消した取引が出る。"""
    from genpin.ui import theme as T

    sh = await _shukka(db)
    set_clock(jst(28, 11))
    b = await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821808", [10], "JP1", henkan_riyuu_kbn="OTHER")
    t = await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821802", [5], "JP1", henkan_riyuu_kbn="OTHER")
    set_clock(jst(28, 12))
    await idou.torikeshi(db, "nakamura", "HENKAN", t["lot_henkan_no"], riyuu=RIYUU)
    ctx = await _ctx(db, "admin")
    ctx.user["kyoten_cd"] = "JP1"
    by_route = {m.ROUTE: m for m in ctx.screens}
    cases = [("/idou", {"torikeshi": "1"}), ("/idou", {"torikeshi": "SHUKKA", "tk_no": sh["shukka_no"]}),
             ("/idou", {"no": sh["shukka_no"]}), ("/idou", {}), ("/bunkatsu-tougou", {"mode": "torikeshi"}),
             ("/souko", {}), ("/souko", {"tab": "1"}),
             ("/trace", {"genpinhyo_no": t["shin_lots"][0]["genpinhyo_no"]})]
    try:
        T.apply(theme)
        for route, params in cases:
            c = await by_route[route].build(ctx, dict(params))
            assert isinstance(c, ft.Control), (route, params)
            tx = " ".join(_texts(c))
            if route == "/idou" and params.get("torikeshi"):
                assert sh["shukka_no"] in tx and "取り消した取引" in tx
                assert (_find_key(c, "btn_torikeshi").on_click is not None) == bool(params.get("tk_no"))
            elif route == "/idou":
                assert _find_key(c, "btn_torikeshi_open") is not None
                assert (_find_key(c, "btn_to_torikeshi") is not None) == bool(params.get("no"))
            if route == "/bunkatsu-tougou":
                assert b["lot_henkan_no"] in tx and t["lot_henkan_no"] in tx and f"理由：{RIYUU}" in tx
            if route == "/souko":
                key = "btn_torikeshi_ukeire" if params.get("tab") == "1" else "btn_torikeshi_shukka"
                assert _find_key(c, key) is not None
    finally:
        T.apply("standard")


async def test_torikeshi_kengen(db):
    """権限で出し分けるとき、取消の入口は承認の権限（IDOU・LOT_HENKAN の承認か、班長＝工程実績の承認）だけに出る。
    出し分けない設定（既定）ではだれにでも出る。"""
    from genpin.ui.screens import bunkatsu_tougou as SB
    from genpin.ui.screens import idou_shukka_ukeire as SI
    from genpin.ui.screens import souko as SS

    await _shukka(db)
    # 物流（移動・出荷・受入の登録）だけでは取り消せない
    ctx = await _ctx(db, "ito", kengen_mode=True)
    ctx.user["kyoten_cd"] = "JP1"
    s = SI.IdouShukkaUkeire(ctx, {})
    await s.load()
    s.draw()
    assert not s.can_torikeshi and _find_key(s.root, "btn_torikeshi_open") is None
    await s.open_torikeshi()
    assert s.mode == "list" and s.tk is None
    w = SS.Souko(ctx, {})
    await w.load()
    w.draw()
    assert _find_key(w.root, "btn_torikeshi_shukka") is None
    # 作業者は分割・統合の取消タブを開けない（mode=torikeshi でも分割になる）
    ctx = await _ctx(db, "takahashi", "PL1", kengen_mode=True)
    c = await SB.build(ctx, {"mode": "torikeshi"})
    assert "取消" not in _texts(c) and _find_key(c, "btn_torikeshi") is None
    # 班長は分割・統合の取消タブを開ける
    ctx = await _ctx(db, "nakamura", kengen_mode=True)
    c = await SB.build(ctx, {"mode": "torikeshi"})
    assert "取消" in _texts(c) and _find_key(c, "btn_torikeshi") is not None
    # 管理者（すべての機能）は移動・出荷・受入の取消も開ける
    ctx = await _ctx(db, "admin", kengen_mode=True)
    ctx.user["kyoten_cd"] = "JP1"
    s = SI.IdouShukkaUkeire(ctx, {})
    await s.load()
    s.draw()
    assert _find_key(s.root, "btn_torikeshi_open") is not None
    await s.open_torikeshi()
    assert s.mode == "torikeshi" and s.tk is not None
    # 出し分けない設定では作業者にも出る
    ctx = await _ctx(db, "takahashi", "PL1")
    c = await SB.build(ctx, {"mode": "torikeshi"})
    assert "取消" in _texts(c)


async def test_torikeshi_riyuu_hissu_to_jikkou(db):
    """確認のダイアログは取り消すと何が戻るかを出し、理由が空なら「取り消す」を押せない（実行もしない）。
    理由を入れて取り消すと出荷は取消になり、候補から消え、取り消した取引に理由つきで出る。"""
    from genpin.ui.screens import idou_shukka_ukeire as SI

    sh = await _shukka(db)
    ctx = await _ctx(db, "admin")
    ctx.user["kyoten_cd"] = "JP1"
    s = SI.IdouShukkaUkeire(ctx, {})
    await s.load()
    await s.open_torikeshi("SHUKKA", sh["shukka_no"])
    tk = s.tk
    r = tk.row()
    assert r and r["no"] == sh["shukka_no"] and r["kanou"]
    await tk.ask()
    dlg = ctx.page.dialogs[-1]
    assert "JP1-0004821780" in " ".join(_texts(dlg.content)) and "出荷の前に戻します" in " ".join(_texts(dlg.content))
    ok = dlg.actions[-1].content
    assert ok.on_click is None                        # 理由が空なら押せない
    assert await tk.jikkou(r, "   ") is None          # 空の理由では取り消さない
    assert (await _joutai(db, sh["shukka_no"]))["joutai_kbn"] == "SHIPPED"
    riyuu = _find_key(dlg.content, "torikeshi_riyuu")
    riyuu.value = RIYUU
    await riyuu.on_change(None)
    assert dlg.actions[-1].content.on_click is not None
    set_clock(jst(28, 11))
    await dlg.actions[-1].content.on_click(None)      # ダイアログの「取り消す」
    assert (await _joutai(db, sh["shukka_no"])) == {"joutai_kbn": "CANCELLED", "torikeshi_riyuu": RIYUU}
    assert ctx.notes and sh["shukka_no"] in ctx.notes[-1][0] and ctx.notes[-1][1] == "warn"
    assert sh["shukka_no"] not in {x["no"] for x in tk.kouho}
    rr = next(x for x in tk.rireki if x["no"] == sh["shukka_no"])
    assert (rr["shubetsu"], rr["riyuu"], rr["torikeshisha"]) == ("SHUKKA", RIYUU, "システム管理者")
    s.draw()
    assert f"理由：{RIYUU}" in _texts(s.root)
    await assert_balances(db)


async def test_torikeshi_dekinai_kouho(db):
    """後の取引に使ったロットの出荷は、理由（何を先に取り消すか）つきで出て押せない。先に分割を取り消すと押せる。"""
    from genpin.ui.screens import bunkatsu_tougou as SB
    from genpin.ui.screens import idou_shukka_ukeire as SI

    sh = await _shukka(db)
    set_clock(jst(28, 11))
    b = await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821780", [10], "JP1", henkan_riyuu_kbn="OTHER")
    ctx = await _ctx(db, "admin")
    ctx.user["kyoten_cd"] = "JP1"
    s = SI.IdouShukkaUkeire(ctx, {})
    await s.load()
    await s.open_torikeshi("SHUKKA")
    i, r = next((i, x) for i, x in enumerate(s.tk.kouho) if x["no"] == sh["shukka_no"])
    assert r["kanou"] is False and r["error"]["code"] == "TORIKESHI_ATO_SHIYOU"
    row = _find_key(s.root, f"tk_{i}")
    assert row.on_click is None and r["error"]["message"] in _texts(row)
    await s.tk.pick(f"SHUKKA:{sh['shukka_no']}")
    assert s.tk.sel is None and _find_key(s.root, "btn_torikeshi").on_click is None
    # 分割・統合の画面で分割を取り消す
    set_clock(jst(28, 12))
    c = await SB.build(ctx, {"mode": "torikeshi"})
    assert b["lot_henkan_no"] in " ".join(_texts(c))
    page = SB.BunkatsuTougou(ctx, {"mode": "torikeshi"})
    await page.open_torikeshi()
    await page.tk.pick(f"HENKAN:{b['lot_henkan_no']}")
    res = await page.tk.jikkou(page.tk.row(), RIYUU)
    assert res["mukou_lots"] == [b["shin_lots"][0]["genpinhyo_no"]]
    # 取り消した分割はトレース照会で「取消」と理由、作ったロットは「無効」
    from genpin.ui.screens import trace_shoukai as ST
    d = await trace.node_shousai(db, b["shin_lots"][0]["genpinhyo_no"])
    assert d["seisei_henkan"][0]["joutai_kbn"] == "CANCELLED" and d["seisei_henkan"][0]["torikeshi_riyuu"] == RIYUU
    t = ST.TraceShoukai(ctx, {"genpinhyo_no": b["shin_lots"][0]["genpinhyo_no"]})
    await t.load()
    t.detail = d
    tx = " ".join(_texts(t.side_detail()))
    assert "取消" in tx and f"理由：{RIYUU}" in tx and "無効" in tx
    # 出荷は取り消せるようになる
    await s.tk.load()
    assert next(x for x in s.tk.kouho if x["no"] == sh["shukka_no"])["kanou"] is True
    await assert_balances(db)


async def test_torikeshi_rireki_ukeire_idou(db):
    """取り消した取引：受入（仕入先）・移動の出発・到着の取消が、種類・理由・取り消した人つきで拠点ごとに出る。"""
    set_clock(jst(28, 9))
    hin = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'PL-MAT-11' AND sub1 = '' AND houjin_id = 1"))
    uk = await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=hin[0]["hinmoku_id"],
                           suuryou=100, torihikisaki_cd="T-SUP01", hokan_basho_cd="SHELF")
    set_clock(jst(28, 10))
    mv = await idou.idou_shuppatsu(db, "ito", "JP1-0004821782", "JP2")
    set_clock(jst(28, 11))
    await idou.idou_touchaku(db, "tanaka", mv["idou_denpyou_no"])
    set_clock(jst(28, 12))
    await idou.torikeshi(db, "tanaka", "TOUCHAKU", mv["idou_denpyou_no"], riyuu="到着の誤り")
    await idou.torikeshi(db, "ito", "UKEIRE", uk["ukeire_no"], riyuu=RIYUU)
    jp2 = await idou.torikeshi_rireki(db, "JP2")
    assert [(x["shubetsu"], x["no"], x["riyuu"], x["torikeshisha"]) for x in jp2] == [
        ("TOUCHAKU", mv["idou_denpyou_no"], "到着の誤り", "田中")]
    jp1 = {(x["shubetsu"], x["no"]): x for x in await idou.torikeshi_rireki(db, "JP1")}
    assert jp1[("UKEIRE", uk["ukeire_no"])]["riyuu"] == RIYUU
    assert ("SHUPPATSU", mv["idou_denpyou_no"]) not in jp1
    set_clock(jst(28, 13))
    await idou.torikeshi(db, "ito", "SHUPPATSU", mv["idou_denpyou_no"], riyuu="出発の誤り")
    assert [x["shubetsu"] for x in await idou.torikeshi_rireki(db, "JP2")] == []   # 到着の取消は出発の取消で消える
    jp1 = {(x["shubetsu"], x["no"]): x for x in await idou.torikeshi_rireki(db, "JP1", shubetsu=["SHUPPATSU"])}
    assert list(jp1) == [("SHUPPATSU", mv["idou_denpyou_no"])] and jp1[("SHUPPATSU", mv["idou_denpyou_no"])]["riyuu"] == "出発の誤り"
    await assert_balances(db)


async def test_mukou_lot_wo_kiten_ni_trace(db):
    """取り消した分割で無効にした現品票を、トレース照会の起点に読める（ブラウザの確認で「見つかりません」になり、
    「無効」「取消」の表示に行き着けなかった）。図は起点だけ（取り消した変換は系譜から外れる）で、詳細に「無効」と取消の理由。"""
    from genpin.ui.screens import trace_shoukai as ST

    set_clock(jst(28, 11))
    b = await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821808", [10], "JP1", henkan_riyuu_kbn="OTHER")
    shin = b["shin_lots"][0]["genpinhyo_no"]
    set_clock(jst(28, 12))
    await idou.torikeshi(db, "nakamura", "HENKAN", b["lot_henkan_no"], riyuu=RIYUU)
    z = await trace.keifu_zu(db, shin)
    assert [n["genpinhyo_no"] for n in z["nodes"]] == [shin] and z["nodes"][0]["sakujo_flg"] == 1 and z["edges"] == []
    ctx = await _ctx(db, "nakamura")
    t = ST.TraceShoukai(ctx, {"genpinhyo_no": shin})
    await t.load()
    assert t.error is None and t.detail is not None
    tx = " ".join(_texts(t.side_detail()))
    assert "無効" in tx and "取消" in tx and f"理由：{RIYUU}" in tx
    assert ST.state_text(z["nodes"][0])[0] == "無効" and "無効" in _texts(t.side_list())   # 図のノード・ロットの一覧も
    # 無い番号は今までどおり LOT_NASHI
    t2 = ST.TraceShoukai(ctx, {"genpinhyo_no": "JP1-9999999999"})
    await t2.load()
    assert t2.error is not None and t2.error.code == "LOT_NASHI"
    await assert_balances(db)


async def test_torikeshi_riyuu_zenbun_to_filt_ichidan(db):
    """取り消せない理由は行数で切らない（Fiori 960px 幅で「…」に切れていた）。種類の絞り込みボタンは
    1280px 幅の左の欄の内容の幅（約535px）に 1 段で収まる（標準で「移動の到着」が 2 段目に回っていた）。"""
    from genpin.ui.screens import idou_shukka_ukeire as SI
    from genpin.ui.torikeshi import FILT_W, FILT_W_ALL

    sh = await _shukka(db)
    set_clock(jst(28, 11))
    await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821780", [10], "JP1", henkan_riyuu_kbn="OTHER")
    ctx = await _ctx(db, "admin")
    ctx.user["kyoten_cd"] = "JP1"
    s = SI.IdouShukkaUkeire(ctx, {})
    await s.load()
    await s.open_torikeshi("SHUKKA")
    i = next(i for i, x in enumerate(s.tk.kouho) if x["no"] == sh["shukka_no"])
    why = _find_key(s.root, f"tk_why_{i}")
    assert why.max_lines is None and why.overflow is None
    n = 1 + len(s.tk.shubetsu)
    assert FILT_W_ALL + FILT_W * (n - 1) + 6 * (n - 1) <= 535
