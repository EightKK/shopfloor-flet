"""(zl) 製造指示は良品が出来て流し終えたときだけ完了にする（DESIGN_NOTES 218）。
処置待ちの不良が残る間は未完了、良品が1つも出来ずに流し終えた指示は未完了のまま「良品なし」（警告・アラート）、
進み具合に良品の完成・処置待ちの不良・廃棄の数量を出す。出荷・引継ぎの後も「出来た」は変わらない。"""
from decimal import Decimal as D

import pytest

from genpin.db.base import set_clock
from genpin.services import genpinhyo, hinshitsu, idou, kanri, koutei_jisseki as kj, lot_henkan, seizou_shiji as ss
from conftest import assert_balances, jst, lot, step_id

A = "MO-JP1-261122-0001"     # 中間品111（200。4790911 を発行して工程グループAを終えた在庫＝完了）
F = "MO-JP1-261126-0001"     # 受注 J7 の行1から作った指示（未着手 30）
J7 = "SO-JP1-261126-0003"


async def _bop(db, itm_cd, han):
    return (await db.query("SELECT b.seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                           "WHERE i.itm_cd = $1 AND b.han = $2", [itm_cd, han]))[0]["seihin_bop_id"]


async def _hin(db, itm_cd):
    return (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = $1 AND sub1 = '' AND houjin_id = 1",
                           [itm_cd]))[0]["hinmoku_id"]


async def _hozon(db, no):
    return (await db.query("SELECT joutai_kbn FROM T_SEIZOU_SHIJI WHERE seizou_shiji_no = $1", [no]))[0]["joutai_kbn"]


async def _shiji(db, bop, itm, qty, **kw):
    """指示を登録して全数を発行する。戻り値 (製造指示番号, 現品票番号)。"""
    b, h = await _bop(db, *bop), await _hin(db, itm)
    s = await ss.touroku(db, "takahashi", seihin_bop_id=b, hinmoku_id=h, suuryou=qty, nouki_bi="2026-12-20", **kw)
    g = await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=b, hinmoku_id=h, suuryou=qty, kyoten_cd="JP1",
                               seizou_shiji_no=s["seizou_shiji_no"])
    return s["seizou_shiji_no"], g["genpinhyo_no"]


async def _step(db, no, ryouhin, furyou=None, *, worker="S1006", souchi=None):
    """工程を1つ着手して完了する（作業区 SM1）。戻り値 kanryou の戻り値。"""
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd=worker, sagyouku_cd="SM1",
                        souchi_cd=souchi)
    return await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=ryouhin, furyou=furyou)


def _ng(r):
    return next(x["genpinhyo_no"] for x in r["lots"] if x["shutsuryoku_kbn"] == "NG")


def _q(v, tani="個"):
    return [{"suuryou": D(v), "tani": tani}]


async def test_zensuu_furyou_to_haiki(db):
    """全数が不良（処置待ち）なら完了にしない。廃棄すると「良品なし」で警告・アラートに出る。打切りで閉じる。"""
    set_clock(jst(27, 9))
    no, g = await _shiji(db, ("SEMI-2040", 2), "SEMI-2030", 10)
    set_clock(jst(27, 9, 30))
    r = await _step(db, g, 0, {"DAKON": 10}, worker="S1001", souchi="CL-120-01")
    ng = _ng(r)
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["shinchoku"], d["mikanryou_lot_suu"]) == ("OPEN", "SHIKAKARI", 0)
    assert d["furyou"] == {"lot_suu": 1, "suuryou": _q(10)} and d["kansei"] == [] and d["kabusoku"] is None
    assert not d["keikoku"] and await _hozon(db, no) == "OPEN"

    set_clock(jst(27, 10))
    await hinshitsu.shochi_kettei(db, "nakamura", ng, "SCRAP")
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["shinchoku"], d["mi_chakushu_suu"]) == ("OPEN", "RYOUHIN_NASHI", D(0))
    assert d["furyou"]["lot_suu"] == 0 and d["haiki"] == _q(10) and d["kansei"] == []
    assert [k["code"] for k in d["keikoku"]] == ["SEIZOU_RYOUHIN_NASHI"]
    assert "廃棄 10 個" in d["keikoku"][0]["message"] and d["keikoku"][0]["detail"]["seizou_shiji_no"] == no
    assert await _hozon(db, no) == "OPEN"
    assert no in [x["seizou_shiji_no"] for x in await ss.ichiran(db, joutai_kbn="OPEN", keikoku_nomi=True, limit=None)]
    al = next(a for a in await kanri.alert_hantei(db, "A") if a["taishou_kbn"] == "SEIZOU_OKURE")
    assert f"{no}　SEMI-2030　納期 2026-12-20　良品なし" in al["items"]

    d = await ss.uchikiri(db, "takahashi", no, riyuu="全数不良のため作り直す")
    assert (d["joutai_kbn"], d["shinchoku"], d["keikoku"]) == ("CLOSED", "UCHIKIRI", [])
    await assert_balances(db)


async def test_hakkou_zensuu_haiki(db):
    """発行した全数を（工程を流さずに）廃棄した指示も完了にしない（良品なし）。"""
    set_clock(jst(27, 9))
    no, g = await _shiji(db, ("SEMI-2040", 2), "SEMI-2030", 10)
    await hinshitsu.shochi_kettei(db, "nakamura", g, "SCRAP")
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["shinchoku"], d["haiki"]) == ("OPEN", "RYOUHIN_NASHI", _q(10))
    assert await _hozon(db, no) == "OPEN"
    assert [x["shinchoku"] for x in await ss.ichiran(db, joutai_kbn="DONE", limit=None) if x["seizou_shiji_no"] == no] == []
    await assert_balances(db)


async def test_saigo_no_koutei_de_zensuu_ng(db):
    """最後の工程（品目が変わらない）で全数が不良なら、数量0のまま在庫になる元のロットは完成に数えない。"""
    set_clock(jst(27, 9))
    no, g = await _shiji(db, ("MID-111", 1), "MID-111", 20)
    set_clock(jst(27, 9, 30))
    await _step(db, g, 20)
    set_clock(jst(27, 10))
    ng = _ng(await _step(db, g, 0, {"SONOTA": 20}))
    assert ((await lot(db, g))["butsuri_joutai_kbn"], (await lot(db, g))["genzai_suuryou"]) == ("STOCK", D(0))
    assert (await ss.shousai(db, no))["shinchoku"] == "SHIKAKARI"
    await hinshitsu.shochi_kettei(db, "nakamura", ng, "SCRAP")
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["shinchoku"], d["kansei"], d["haiki"]) == ("OPEN", "RYOUHIN_NASHI", [], _q(20))
    await assert_balances(db)


async def test_tokusai_de_kansei(db):
    """最後の工程の不良を特別採用すれば、その数量が完成になり完了する。"""
    set_clock(jst(27, 9))
    no, g = await _shiji(db, ("MID-111", 1), "MID-111", 20)
    set_clock(jst(27, 9, 30))
    await _step(db, g, 20)
    set_clock(jst(27, 10))
    ng = _ng(await _step(db, g, 15, {"SONOTA": 5}))
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["furyou"]["suuryou"], d["kansei"]) == ("OPEN", _q(5), _q(15))
    await hinshitsu.shochi_kettei(db, "nakamura", ng, "CONCESSION")
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["kansei"], d["kabusoku"], await _hozon(db, no)) == ("DONE", _q(20), D(0), "DONE")
    await assert_balances(db)


async def test_ichibu_haiki_ryouhin_kansei_shukka(db):
    """一部を廃棄しても残りが良品で工程を終えれば完了。完成・廃棄・過不足を出す。完了の取消で戻り、出荷の後も完了のまま。"""
    set_clock(jst(27, 9))
    no, g = await _shiji(db, ("MID-111", 1), "MID-111", 100)
    set_clock(jst(27, 9, 30))
    ng = _ng(await _step(db, g, 90, {"SONOTA": 10}))
    d = await ss.shousai(db, no)
    assert (d["shinchoku"], d["mikanryou_lot_suu"], d["furyou"]["lot_suu"]) == ("SHIKAKARI", 1, 1)
    await hinshitsu.shochi_kettei(db, "nakamura", ng, "SCRAP")
    set_clock(jst(27, 10))
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=g, kyoten_cd="JP1", sagyousha_cd="S1006", sagyouku_cd="SM1")
    set_clock(jst(27, 10, 30))
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=90)
    assert (await lot(db, g))["butsuri_joutai_kbn"] == "STOCK"
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["shinchoku"], await _hozon(db, no)) == ("DONE", "KANRYOU", "DONE")
    assert (d["kansei"], d["haiki"], d["kabusoku"]) == (_q(90), _q(10), D(-10))
    row = next(x for x in await ss.ichiran(db, joutai_kbn="DONE", limit=None) if x["seizou_shiji_no"] == no)
    assert (row["kansei"], row["haiki"]) == (_q(90), _q(10))

    # 最後の完了を取り消すと仕掛に戻り、完成も消える。やり直せばまた完了
    set_clock(jst(27, 11))
    await kj.kanryou_torikeshi(db, "takahashi", j["koutei_jisseki_id"])
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["shinchoku"], d["kansei"], await _hozon(db, no)) == ("OPEN", "SHIKAKARI", [], "OPEN")
    set_clock(jst(27, 11, 30))
    await _step(db, g, 90)
    assert (await ss.shousai(db, no))["joutai_kbn"] == "DONE" and await _hozon(db, no) == "DONE"

    # 分割・同じ指示どうしの統合は内側の動きで完成を変えない。一部を出荷しても、全部を出荷して数量が 0 になっても完了のまま
    set_clock(jst(27, 12))
    sp = await lot_henkan.bunkatsu(db, "takahashi", g, [30], "JP1", henkan_riyuu_kbn="SHIP_UNIT")
    assert (await ss.shousai(db, no))["kansei"] == _q(90)
    await lot_henkan.tougou(db, "takahashi", [g, sp["shin_lots"][0]["genpinhyo_no"]], "JP1", henkan_riyuu_kbn="OTHER")
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["kansei"], d["uchiwake"]["ZAIKO"]["lot_suu"]) == ("DONE", _q(90), 1)
    g = next(x["genpinhyo_no"] for x in d["lots"] if x["suuryou"] > 0)
    set_clock(jst(27, 13))
    await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                      meisai=[{"genpinhyo_no": g, "suuryou": 40}])
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["kansei"]) == ("DONE", _q(90))
    await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                      meisai=[{"genpinhyo_no": x["genpinhyo_no"]} for x in d["lots"] if x["suuryou"] > 0])
    d = await ss.shousai(db, no)
    assert all(x["suuryou"] == 0 for x in d["lots"])
    assert (d["joutai_kbn"], d["shinchoku"], d["kansei"], d["keikoku"]) == ("DONE", "KANRYOU", _q(90), [])
    assert await ss.joutai_minaoshi(db, "takahashi", lot_ids=[(await lot(db, g))["lot_id"]]) == []
    await assert_balances(db)


async def test_rework_shite_kansei(db):
    """全数が不良でも、手直し（リワーク）して良品で工程を終えれば完了。
    サンプルの中間品111 にはリワークの遷移ルールが無いので、プレスへ戻すルールをマスタに足して作る。"""
    b = await _bop(db, "MID-111", 1)
    u = (await db.query("SELECT bop_shiyou_kasho_id FROM M_BOP_SHIYOU_KASHO WHERE seihin_bop_id = $1 AND sakujo_flg = 0",
                        [b]))[0]["bop_shiyou_kasho_id"]
    await db.execute("""INSERT INTO M_BOP_SENI (seihin_bop_id, seni_moto_bop_shiyou_kasho_id, seni_saki_bop_shiyou_kasho_id,
                                                seni_saki_koutei_group_step_id, seni_shubetsu_kbn, tourokusha, touroku_shori,
                                                koushinsha, koushin_shori)
                        VALUES ($1, $2, $2, $3, 'REWORK', 'test', 'test', 'test', 'test')""",
                     [b, u, await step_id(db, "G-111A", 10)])
    set_clock(jst(27, 9))
    no, g = await _shiji(db, ("MID-111", 1), "MID-111", 50)
    set_clock(jst(27, 9, 30))
    ng = _ng(await _step(db, g, 0, {"SONOTA": 50}))
    assert (await ss.shousai(db, no))["shinchoku"] == "SHIKAKARI"
    set_clock(jst(27, 10))
    await hinshitsu.shochi_kettei(db, "nakamura", ng, "REWORK")
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["furyou"]["lot_suu"], d["mikanryou_lot_suu"]) == ("OPEN", 0, 1)
    t = 10
    while (await lot(db, ng))["koutei_joutai_kbn"] != "DONE":
        t += 1
        set_clock(jst(27, t))
        await _step(db, ng, 50)
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["shinchoku"], d["kansei"], d["haiki"]) == ("DONE", "KANRYOU", _q(50), [])
    assert await _hozon(db, no) == "DONE"
    await assert_balances(db)


async def test_hinmoku_kawaru_kouteide_zensuu_ng(db):
    """品目が変わる工程（溶接）で全数が NG になり廃棄した指示は「良品なし」（消費した投入は完成に数えない）。"""
    set_clock(jst(27, 9))
    no, g = await _shiji(db, ("FG-111Y", 1), "MID-111", 30)
    set_clock(jst(27, 9, 30))
    r = await _step(db, g, 0, {"SONOTA": 30}, worker="S1003")
    assert (await lot(db, g))["butsuri_joutai_kbn"] == "CONSUMED"
    ng = _ng(r)
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["shinchoku"], d["furyou"]["lot_suu"], d["kansei"]) == ("OPEN", "SHIKAKARI", 1, [])
    set_clock(jst(27, 10))
    await hinshitsu.shochi_kettei(db, "nakamura", ng, "SCRAP")
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["shinchoku"], d["kansei"]) == ("OPEN", "RYOUHIN_NASHI", [])
    assert d["haiki"] == [{"suuryou": D(30), "tani": (await lot(db, ng))["tani"]}]
    assert await _hozon(db, no) == "OPEN"
    await assert_balances(db)


async def test_hikitsugi_shita_chuukanhin(db):
    """次の製品へ引き継いだ中間品の指示は完了のまま（引継ぎの時点の数量を完成に数える）。引継ぎの先で使い切っても変わらない。"""
    set_clock(jst(27, 12))
    a = await ss.shousai(db, A)
    assert (a["joutai_kbn"], a["kansei"], a["kabusoku"]) == ("DONE", _q(200), D(0))
    await kj.hikitsugi(db, "nakamura", "JP1-0004790911", await _bop(db, "FG-111Y", 1))
    a = await ss.shousai(db, A)
    assert (a["joutai_kbn"], a["shinchoku"], a["kansei"], await _hozon(db, A)) == ("DONE", "KANRYOU", _q(200), "DONE")
    set_clock(jst(27, 13))
    await _step(db, "JP1-0004790911", 200, worker="S1003")
    assert (await lot(db, "JP1-0004790911"))["butsuri_joutai_kbn"] == "CONSUMED"
    a = await ss.shousai(db, A)
    assert (a["joutai_kbn"], a["kansei"]) == ("DONE", _q(200))
    await assert_balances(db)


async def test_juchu_kara_ryouhin_nashi(db):
    """受注から作るときの不足の目安：良品なしの指示・処置待ちの不良は見込まない。"""
    set_clock(jst(27, 12))
    await ss.torikeshi(db, "takahashi", F)
    k = await ss.juchu_kara(db, J7, 1)
    assert k["fusoku"] == D(30)
    no, g = await _shiji(db, ("FG-7310-A", 3), "SEMI-2030", 20, juchu_no=J7, gyou_no=1)
    assert (await ss.juchu_kara(db, J7, 1))["fusoku"] == D(10)          # 仕掛の 20 を見込む
    await hinshitsu.shochi_kettei(db, "nakamura", g, "SCRAP")
    k = await ss.juchu_kara(db, J7, 1)
    s = next(x for x in k["shiji"] if x["seizou_shiji_no"] == no)
    assert (s["shinchoku"], s["haiki"], k["fusoku"]) == ("RYOUHIN_NASHI", _q(20), D(30))
    await assert_balances(db)


@pytest.mark.parametrize("theme", ["standard", "fiori", "smartcraft"])
async def test_gamen_ryouhin_nashi(db, theme):
    """画面：詳細に「良品なし」（小札・警告・次の一歩）と完成・廃棄の数量が出る。"""
    pytest.importorskip("flet")
    from genpin.ui import theme as T
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext
    from test_ui_screens import FakePage, _texts

    set_clock(jst(27, 9))
    no, g = await _shiji(db, ("SEMI-2040", 2), "SEMI-2030", 10)
    await hinshitsu.shochi_kettei(db, "nakamura", g, "SCRAP")
    ctx = AppContext(FakePage())
    ctx.db = db
    ctx.screens = load_screens()
    await ctx.set_user("takahashi", "PL1")
    m = next(x for x in ctx.screens if x.ROUTE == "/seizou-shiji")
    try:
        T.apply(theme)
        tx = _texts(await m.build(ctx, {"no": no}))
        assert "良品なし" in tx and any("廃棄 10 個" in t for t in tx)
        assert any("良品が出来ていません" in t for t in tx)
        assert any("完成 200 個" in t for t in _texts(await m.build(ctx, {"no": A})))
        assert _texts(await m.build(ctx, {}))
    finally:
        T.apply("standard")


async def test_kensa_fugoukaku_de_mikanryou_ni_modoru(db):
    """完了した指示の完成品が検査で不合格になると、保存した状態も未完了に戻る（処置待ちの不良がある間は完了にしない）。
    特別採用で不合格が消えれば完了に戻る（DESIGN_NOTES 218）。"""
    from genpin.services import hoshu
    set_clock(jst(27, 9))
    hin = await _hin(db, "MID-111")
    kt = (await db.query("SELECT koutei_id FROM M_KOUTEI WHERE koutei_cd = 'GAIKAN' AND houjin_id = 1"))[0]["koutei_id"]
    k = await hoshu.hoshu_hozon(db, "admin", "M_KENSA_KIKAKU", {"houjin_id": 1, "hinmoku_id": hin, "koutei_id": kt, "han": 1})
    await hoshu.hoshu_hozon(db, "admin", "M_KENSA_KIKAKU_KOUMOKU", {
        "kensa_kikaku_id": k["id"], "koumoku_no": 1, "koumoku_mei": "外観", "hantei_houshiki_kbn": "VISUAL"})
    await hoshu.han_shounin(db, "admin", "M_KENSA_KIKAKU", k["id"])
    no, g = await _shiji(db, ("MID-111", 1), "MID-111", 20)
    set_clock(jst(27, 9, 30))
    await _step(db, g, 20)
    set_clock(jst(27, 10))
    await _step(db, g, 20)
    assert (await lot(db, g))["butsuri_joutai_kbn"] == "STOCK" and await _hozon(db, no) == "DONE"

    set_clock(jst(27, 11))
    r = await hinshitsu.kensa_touroku(db, "yamada", g, "GAIKAN", meisai=[{"koumoku_no": 1, "hantei_kbn": "NG"}])
    assert (r["hantei_kbn"], r["lot"]["hinshitsu_joutai_kbn"]) == ("FAIL", "FAIL")
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["furyou"], d["kansei"], await _hozon(db, no)) == ("OPEN", {"lot_suu": 1, "suuryou": _q(20)}, [], "OPEN")

    set_clock(jst(27, 12))
    await hinshitsu.shochi_kettei(db, "nakamura", g, "CONCESSION")
    d = await ss.shousai(db, no)
    assert (d["joutai_kbn"], d["kansei"], await _hozon(db, no)) == ("DONE", _q(20), "DONE")
    await assert_balances(db)
