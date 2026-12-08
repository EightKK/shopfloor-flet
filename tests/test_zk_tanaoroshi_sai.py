"""(zk) 棚卸の差異：帳簿は実棚を入れた時点の数量、確定は差異を今の数量に加える（DESIGN_NOTES 217）。

数えた後に分割・出荷したロット、開始から数えるまでに動いたロット、今の数量＋差異が負になるロット、受注引当の自動解除を確かめる。
"""
from decimal import Decimal as D

from genpin.db.base import set_clock
from genpin.services import idou, juchu, lot_henkan, souko
from conftest import assert_balances, jst, lot

NO = "JP1-0004790268"        # PL-MAT-31 在庫 100（JP1）
L3 = "JP1-0004790953"        # 受注引当 150（J4 70・J5 80）


async def _qty(db, no):
    return D((await lot(db, no))["genzai_suuryou"])


async def _chousei_ukeharai(db, no):
    return await db.query("""SELECT u.zougen_suuryou AS suuryou FROM T_LOT_UKEHARAI u JOIN T_LOT l ON l.lot_id = u.lot_id
                              WHERE l.genpinhyo_no = $1 AND u.ukeharai_kbn = 'ADJUST' AND u.sakujo_flg = 0
                              ORDER BY u.lot_ukeharai_id""", [no])


async def test_choubo_doori_bunkatsu(db):
    """帳簿どおりの実棚を入れた後に分割しても、確定で合計が変わらない（調整も出ない）。"""
    set_clock(jst(27, 9))
    t = await souko.tanaoroshi_kaishi(db, "nakamura", "JP1")
    choubo = await _qty(db, NO)
    assert choubo == D(100)
    r = await souko.jitsudana_nyuuryoku(db, "nakamura", t["tanaoroshi_no"], NO, choubo)
    assert (r["choubo_suuryou"], r["sai_suuryou"]) == (D(100), D(0))
    set_clock(jst(27, 10))
    sp = await lot_henkan.bunkatsu(db, "nakamura", NO, [30], "JP1", henkan_riyuu_kbn="OTHER")
    piece = sp["shin_lots"][0]["genpinhyo_no"]
    set_clock(jst(27, 11))
    k = await souko.tanaoroshi_kakutei(db, "nakamura", t["tanaoroshi_no"])
    assert k["chousei"] == [] and k["tobashi"] == []
    assert (await _qty(db, NO), await _qty(db, piece)) == (D(70), D(30))
    assert await _chousei_ukeharai(db, NO) == []
    await assert_balances(db)


async def test_sai_dake_hanei_shukka(db):
    """帳簿 100・実棚 98 を入れた後に一部を出荷しても、確定は差異 −2 だけを今の数量に加える。"""
    set_clock(jst(27, 9))
    t = await souko.tanaoroshi_kaishi(db, "nakamura", "JP1")
    r = await souko.jitsudana_nyuuryoku(db, "nakamura", t["tanaoroshi_no"], NO, 98)
    assert (r["choubo_suuryou"], r["sai_suuryou"]) == (D(100), D(-2))
    set_clock(jst(27, 10))
    await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                      meisai=[{"genpinhyo_no": NO, "suuryou": 20}])
    assert await _qty(db, NO) == D(80)
    set_clock(jst(27, 11))
    k = await souko.tanaoroshi_kakutei(db, "nakamura", t["tanaoroshi_no"])
    assert k["chousei"] == [{"genpinhyo_no": NO, "zougen": D(-2)}]
    assert await _qty(db, NO) == D(78)
    assert [x["suuryou"] for x in await _chousei_ukeharai(db, NO)] == [D(-2)]
    await assert_balances(db)


async def test_sai_dake_hanei_bunkatsu_kanou(db):
    """実棚 98 を入れた後に 30 を分割すると、確定は元のロットに −2 だけ加える（分割した 30 はそのまま）。"""
    set_clock(jst(27, 9))
    t = await souko.tanaoroshi_kaishi(db, "nakamura", "JP1")
    await souko.jitsudana_nyuuryoku(db, "nakamura", t["tanaoroshi_no"], NO, 98)
    set_clock(jst(27, 10))
    sp = await lot_henkan.bunkatsu(db, "nakamura", NO, [30], "JP1", henkan_riyuu_kbn="OTHER")
    piece = sp["shin_lots"][0]["genpinhyo_no"]
    set_clock(jst(27, 11))
    await souko.tanaoroshi_kakutei(db, "nakamura", t["tanaoroshi_no"])
    assert (await _qty(db, NO), await _qty(db, piece)) == (D(68), D(30))
    await assert_balances(db)


async def test_choubo_wa_nyuuryoku_jiten(db):
    """開始から入力までの間に動いたロットは、入力した時点の数量が帳簿になる（数え直しも取り直す）。"""
    set_clock(jst(27, 9))
    t = await souko.tanaoroshi_kaishi(db, "nakamura", "JP1")
    assert next(m for m in t["meisai"] if m["genpinhyo_no"] == NO)["choubo_suuryou"] == D(100)
    set_clock(jst(27, 10))
    await lot_henkan.bunkatsu(db, "nakamura", NO, [30], "JP1", henkan_riyuu_kbn="OTHER")
    s = await souko.tanaoroshi_shousai(db, t["tanaoroshi_no"])
    m = next(m for m in s["meisai"] if m["genpinhyo_no"] == NO)
    assert (m["choubo_suuryou"], m["genzai_suuryou"]) == (D(70), D(70))    # 数えていない行は今の数量
    r = await souko.jitsudana_nyuuryoku(db, "nakamura", t["tanaoroshi_no"], NO, 69)
    assert (r["choubo_suuryou"], r["sai_suuryou"]) == (D(70), D(-1))
    # 数え直し：その時点の数量で帳簿を取り直す
    set_clock(jst(27, 10, 30))
    await lot_henkan.bunkatsu(db, "nakamura", NO, [9], "JP1", henkan_riyuu_kbn="OTHER")
    r = await souko.jitsudana_nyuuryoku(db, "nakamura", t["tanaoroshi_no"], NO, 60)
    assert (r["choubo_suuryou"], r["sai_suuryou"]) == (D(61), D(-1))
    s = await souko.tanaoroshi_shousai(db, t["tanaoroshi_no"])
    m = next(m for m in s["meisai"] if m["genpinhyo_no"] == NO)
    assert (m["choubo_suuryou"], m["jitsudana_suuryou"], m["sai_suuryou"]) == (D(61), D(60), D(-1))
    set_clock(jst(27, 11))
    k = await souko.tanaoroshi_kakutei(db, "nakamura", t["tanaoroshi_no"])
    assert k["chousei"] == [{"genpinhyo_no": NO, "zougen": D(-1)}]
    assert await _qty(db, NO) == D(60)
    await assert_balances(db)


async def test_fu_ni_naru_lot_wa_tobasu(db):
    """今の数量＋差異が負になるロットは調整せず、飛ばした一覧に理由つきで出す。"""
    set_clock(jst(27, 9))
    t = await souko.tanaoroshi_kaishi(db, "nakamura", "JP1")
    await souko.jitsudana_nyuuryoku(db, "nakamura", t["tanaoroshi_no"], NO, 90)        # 差異 −10
    set_clock(jst(27, 10))
    await lot_henkan.bunkatsu(db, "nakamura", NO, [95], "JP1", henkan_riyuu_kbn="OTHER")   # 残り 5
    set_clock(jst(27, 11))
    k = await souko.tanaoroshi_kakutei(db, "nakamura", t["tanaoroshi_no"])
    assert k["chousei"] == []
    assert [(x["genpinhyo_no"], x["sai_suuryou"]) for x in k["tobashi"]] == [(NO, D(-10))]
    assert "負" in k["tobashi"][0]["riyuu"]
    assert await _qty(db, NO) == D(5)
    assert await _chousei_ukeharai(db, NO) == []
    await assert_balances(db)


async def test_jidou_kaijo(db):
    """棚卸で減ったロットの受注引当の自動解除は、差異を加えた後の数量で今までどおり働く。"""
    set_clock(jst(27, 12))
    j5 = (await db.query("SELECT juchu_no FROM T_JUCHU WHERE kokyaku_chuumon_no = 'C5001-PO-7750'"))[0]["juchu_no"]
    t = await souko.tanaoroshi_kaishi(db, "ito", "JP1")
    r = await souko.jitsudana_nyuuryoku(db, "ito", t["tanaoroshi_no"], L3, 100)
    assert (r["choubo_suuryou"], r["sai_suuryou"]) == (D(150), D(-50))
    k = await souko.tanaoroshi_kakutei(db, "ito", t["tanaoroshi_no"])
    assert k["chousei"] == [{"genpinhyo_no": L3, "zougen": D(-50)}]
    assert [(x["juchu_no"], x["genpinhyo_no"], x["suuryou"]) for x in k["jidou_kaijo"]] == [(j5, L3, D(50))]
    li = await juchu.lot_hikiate(db, L3)
    assert sum(D(x["suuryou"]) for x in li["juchu"]) == D(100) and li["aki"] == D(0)
    assert await _qty(db, L3) == D(100)
    await assert_balances(db)
