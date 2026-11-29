"""(l) 倉庫：出荷のロット配分とピッキング・確定・取消、配分済みロットの保護、棚卸、仕入先からの受入。"""
from decimal import Decimal as D

import pytest

from genpin.services import idou, souko
from genpin.services.errors import GyoumuError
from conftest import assert_balances, lot, seed_haibun_torikeshi


async def _hin(db, itm_cd, sub1=""):
    return (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = $1 AND sub1 = $2", [itm_cd, sub1]))[0]["hinmoku_id"]


async def _ship_basho(db, kyoten):
    return (await db.query("SELECT b.hokan_basho_id FROM M_HOKAN_BASHO b JOIN M_KYOTEN k ON k.kyoten_id = b.kyoten_id "
                           "WHERE k.kyoten_cd = $1 AND b.hokan_basho_kbn = 'SHIP'", [kyoten]))[0]["hokan_basho_id"]


async def test_haibun_picking_kakutei(db):
    b = await _hin(db, "SEMI-2040", "B")
    zaiko = {r["hinmoku_id"]: r for r in await souko.haibun_kanou_zaiko(db, "JP1")}
    # ランクB：1778（100）・1792（100）・有償支給の戻り 4790902（20）。登録の古い順に配分する
    assert zaiko[b]["suuryou"] == D(220) and zaiko[b]["lot_suu"] == 3
    d = await souko.haibun(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                           gaibu_denpyou_no="SO-2611-0042", gyou=[{"hinmoku_id": b, "suuryou": 150}])
    assert d["joutai_kbn"] == "PREP" and d["gaibu_denpyou_no"] == "SO-2611-0042" and d["saki_mei"] == "サンプル電機"
    m = d["meisai"]
    assert sum(x["suuryou"] for x in m) == D(150) and len(m) == 2
    assert [x["genpinhyo_no"] for x in m] == ["JP1-0004821778", "JP1-0004821792"]
    assert [x["bunkatsu"] for x in m].count(True) == 1           # 最後のロットは一部だけ（ピッキングで分割）
    zaiko = {r["hinmoku_id"]: r for r in await souko.haibun_kanou_zaiko(db, "JP1")}   # 2ロットとも配分済み
    assert (zaiko[b]["suuryou"], zaiko[b]["lot_suu"]) == (D(20), 1)
    ichiran = await souko.shukka_junbi_ichiran(db, "JP1")
    assert ichiran[0]["shukka_no"] == d["shukka_no"] and ichiran[0]["picking_zumi"] == 0
    # 配分済みのロットはほかの出荷・移動に使えない
    full = next(x for x in m if not x["bunkatsu"])
    with pytest.raises(GyoumuError) as e:
        await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                          meisai=[{"genpinhyo_no": full["genpinhyo_no"]}])
    assert e.value.code == "HAIBUN_ZUMI"
    with pytest.raises(GyoumuError) as e:
        await idou.idou_shuppatsu(db, "ito", full["genpinhyo_no"], "JP2")
    assert e.value.code == "HAIBUN_ZUMI"
    # 確定はピッキングが済むまでできない
    with pytest.raises(GyoumuError) as e:
        await souko.shukka_kakutei(db, "ito", d["shukka_no"])
    assert e.value.code == "PICKING_MI"
    with pytest.raises(GyoumuError) as e:                        # 配分していないロット
        await souko.picking(db, "ito", d["shukka_no"], "JP1-0004790300")
    assert e.value.code == "PICKING_TAISHOU_GAI"
    r1 = await souko.picking(db, "ito", d["shukka_no"], full["genpinhyo_no"])
    assert r1["bunkatsu_moto"] is None and not r1["sumi"]
    assert (await lot(db, full["genpinhyo_no"]))["shozai_hokan_basho_id"] == await _ship_basho(db, "JP1")
    part = next(x for x in m if x["bunkatsu"])
    r2 = await souko.picking(db, "ito", d["shukka_no"], part["genpinhyo_no"])
    assert r2["bunkatsu_moto"] == part["genpinhyo_no"] and r2["genpinhyo_no"] != part["genpinhyo_no"]
    assert r2["suuryou"] == part["suuryou"]
    assert (await lot(db, part["genpinhyo_no"]))["genzai_suuryou"] == part["lot_suuryou"] - part["suuryou"]
    assert r2["shousai"]["picking_zumi"] == 2
    assert (await souko.picking(db, "ito", d["shukka_no"], full["genpinhyo_no"]))["sumi"]
    k = await souko.shukka_kakutei(db, "ito", d["shukka_no"])
    assert sum(x["suuryou"] for x in k["meisai"]) == D(150)
    for x in k["meisai"]:
        l = await lot(db, x["genpinhyo_no"])
        assert (l["genzai_suuryou"], l["butsuri_joutai_kbn"]) == (D(0), "SHIPPED")
    s = (await db.query("SELECT joutai_kbn, shukka_nichiji FROM T_SHUKKA WHERE shukka_no = $1", [d["shukka_no"]]))[0]
    assert s["joutai_kbn"] == "SHIPPED" and s["shukka_nichiji"]
    assert d["shukka_no"] not in [s["shukka_no"] for s in await souko.shukka_junbi_ichiran(db, "JP1")]
    await assert_balances(db)


async def test_haibun_fusoku_and_torikeshi(db):
    await seed_haibun_torikeshi(db)
    b = await _hin(db, "SEMI-2040", "B")
    with pytest.raises(GyoumuError) as e:
        await souko.haibun(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                           gyou=[{"hinmoku_id": b, "suuryou": 221}])
    assert e.value.code == "HAIBUN_ZAIKO_FUSOKU" and "220" in e.value.message
    with pytest.raises(GyoumuError) as e:
        await souko.haibun(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01", gyou=[])
    assert e.value.code == "HAIBUN_GYOU_NASHI"
    fg = await _hin(db, "FG-7310-A")
    d = await souko.haibun(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="GROUP", aite_houjin_cd="B",
                           gyou=[{"hinmoku_id": b, "suuryou": 140}, {"hinmoku_id": fg, "suuryou": 100}])
    assert {(g["itm_cd"], g["suuryou"]) for g in d["goukei"]} == {("SEMI-2040", D(140)), ("FG-7310-A", D(100))}
    no = d["meisai"][0]["genpinhyo_no"]
    await souko.picking(db, "ito", d["shukka_no"], no)
    t = await souko.haibun_torikeshi(db, "ito", d["shukka_no"])
    assert no in t["lots"] and (await lot(db, no))["shozai_hokan_basho_id"] is None
    with pytest.raises(GyoumuError) as e:
        await souko.picking(db, "ito", d["shukka_no"], no)
    assert e.value.code == "SHUKKA_JOUTAI"
    assert {r["hinmoku_id"]: r["suuryou"] for r in await souko.haibun_kanou_zaiko(db, "JP1")}[b] == D(220)


async def test_houjinkan_haibun_then_ukeire(db):
    """配分→ピッキング→確定した法人間の出荷は、相手法人で受入できる。"""
    await seed_haibun_torikeshi(db)
    fg = await _hin(db, "FG-7310-A")
    d = await souko.haibun(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="GROUP", aite_houjin_cd="B",
                           gyou=[{"hinmoku_id": fg, "suuryou": 100}])
    assert not [x for x in await idou.mi_ukeire_shukka(db, "B") if x.get("shukka_no") == d["shukka_no"]]
    for x in d["meisai"]:
        await souko.picking(db, "ito", d["shukka_no"], x["genpinhyo_no"])
    await souko.shukka_kakutei(db, "ito", d["shukka_no"])
    mi = [x for x in await idou.mi_ukeire_shukka(db, "B") if x.get("shukka_no") == d["shukka_no"]]
    assert mi
    await assert_balances(db)


async def test_tanaoroshi(db):
    t = await souko.tanaoroshi_kaishi(db, "nakamura", "JP2")
    assert t["joutai_kbn"] == "RUNNING" and t["tanaoroshi_no"].startswith("TN-JP2-")
    with pytest.raises(GyoumuError) as e:
        await souko.tanaoroshi_kaishi(db, "nakamura", "JP2")
    assert e.value.code == "TANAOROSHI_JISSHI_CHUU"
    assert t["lot_suu"] > 0
    rows = t["meisai"]
    a, b = rows[0], rows[1]
    ra = await souko.jitsudana_nyuuryoku(db, "nakamura", t["tanaoroshi_no"], a["genpinhyo_no"], D(a["choubo_suuryou"]) - 3)
    assert ra["sai_suuryou"] == D(-3)
    await souko.jitsudana_nyuuryoku(db, "nakamura", t["tanaoroshi_no"], b["genpinhyo_no"], b["choubo_suuryou"])
    with pytest.raises(GyoumuError) as e:                        # ほかの拠点のロット
        await souko.jitsudana_nyuuryoku(db, "nakamura", t["tanaoroshi_no"], "JP1-0004790300", 1)
    assert e.value.code == "TANAOROSHI_TAISHOU_GAI"
    s = await souko.tanaoroshi_shousai(db, t["tanaoroshi_no"])
    assert (s["nyuuryoku_zumi"], s["sai_suu"]) == (2, 1)
    k = await souko.tanaoroshi_kakutei(db, "nakamura", t["tanaoroshi_no"])
    assert k["chousei"] == [{"genpinhyo_no": a["genpinhyo_no"], "zougen": D(-3)}]
    assert k["mi_nyuuryoku"] == s["lot_suu"] - 2
    assert (await lot(db, a["genpinhyo_no"]))["genzai_suuryou"] == D(a["choubo_suuryou"]) - 3
    u = await db.query("""SELECT u.ukeharai_kbn, u.hasseimoto_shubetsu_kbn FROM T_LOT_UKEHARAI u JOIN T_LOT l ON l.lot_id = u.lot_id
                           WHERE l.genpinhyo_no = $1 ORDER BY u.lot_ukeharai_id DESC LIMIT 1""", [a["genpinhyo_no"]])
    assert (u[0]["ukeharai_kbn"], u[0]["hasseimoto_shubetsu_kbn"]) == ("ADJUST", "TANAOROSHI")
    assert (await souko.tanaoroshi_ichiran(db, "JP2"))[0]["joutai_kbn"] == "CONFIRMED"
    await souko.tanaoroshi_kaishi(db, "nakamura", "JP2")             # 確定したら次を始められる
    await assert_balances(db)


async def test_shiire_ukeire(db):
    """仕入先からの受入（画面は idou.ukeire を SUPPLIER で呼ぶ）。"""
    m11 = await _hin(db, "PL-MAT-11")
    r = await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=m11, suuryou=30,
                          torihikisaki_cd="T-SUP01", shiiresaki_lot_no="MK-2611-009", gaibu_denpyou_no="PO-77",
                          hokan_basho_cd="SHELF")
    l = await lot(db, r["lot"]["genpinhyo_no"])
    assert (l["genzai_suuryou"], l["butsuri_joutai_kbn"], l["shiiresaki_lot_no"]) == (D(30), "STOCK", "MK-2611-009")
    await assert_balances(db)
    rows = await souko.shiire_ukeire_ichiran(db, "JP1")
    assert rows[0]["ukeire_no"] == r["ukeire_no"] and rows[0]["torihikisaki_mei"] == "めっき材料商事"
