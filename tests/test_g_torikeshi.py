"""(g) 完了の取消と、下流で使用済みのときの拒否。着手の取消。"""
from decimal import Decimal as D

import pytest

from genpin.services import idou, koutei_jisseki as kj
from genpin.services.errors import GyoumuError
from conftest import assert_balances, lot, step_id

NO = "JP1-0004821802"
MATS = ["JP1-0004790301", "JP1-0004790355", "JP1-0004790356", "JP1-0004790461", "JP1-0004790268"]


async def _maeshori(db):
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=NO, kyoten_cd="JP1", sagyousha_cd="S1001")
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=496, furyou={"DAKON": 3, "IBUTSU": 1})
    return j["koutei_jisseki_id"]


async def _mekki(db):
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=NO, kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="PL-300-07")
    for m in MATS:
        await kj.buzai_scan(db, "takahashi", j["koutei_jisseki_id"], m)
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], rank_suu={"A": 300, "B": 170}, furyou={"MURA": 26})
    return j["koutei_jisseki_id"]


async def test_kanryou_torikeshi_hinmoku_kawaranai(db):
    jid = await _maeshori(db)
    r = await kj.kanryou_torikeshi(db, "nakamura", jid)
    assert r["mukou_lots"] == ["JP1-0004821803"] and len(r["torikeshi_lot_henkan_nos"]) == 1
    l = await lot(db, NO)
    assert (l["genzai_suuryou"], l["koutei_joutai_kbn"]) == (D(500), "WAIT")
    assert l["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 20)
    assert (await lot(db, "JP1-0004821803"))["sakujo_flg"] == 1
    h = await db.query("SELECT joutai_kbn, torikeshi_taishou_lot_henkan_id FROM T_LOT_HENKAN WHERE koutei_jisseki_id = $1 "
                       "ORDER BY lot_henkan_id", [jid])
    assert h[0]["joutai_kbn"] == "CANCELLED" and h[1]["torikeshi_taishou_lot_henkan_id"] is not None
    assert await db.query("SELECT * FROM V_LOT_KEIFU WHERE oya_lot_id = $1", [l["lot_id"]]) == []
    assert (await db.query("SELECT joutai_kbn FROM T_KOUTEI_JISSEKI WHERE koutei_jisseki_id = $1", [jid]))[0]["joutai_kbn"] == "CANCELLED"
    rk = await db.query("SELECT jishou_kbn FROM T_LOT_KOUTEI_RIREKI WHERE lot_id = $1 ORDER BY lot_koutei_rireki_id DESC LIMIT 1",
                        [l["lot_id"]])
    assert rk[0]["jishou_kbn"] == "CANCEL"
    await assert_balances(db)
    # 取り消した後、もう一度同じステップを実施できる
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=NO, kyoten_cd="JP1", sagyousha_cd="S1001")
    assert j["joutai_kbn"] == "STARTED"


async def test_kanryou_torikeshi_kashu_shiyou_zumi(db):
    j20 = await _maeshori(db)
    j30 = await _mekki(db)
    with pytest.raises(GyoumuError) as e:     # 前処理の後でメッキ・膜厚選別をしている
        await kj.kanryou_torikeshi(db, "nakamura", j20)
    assert e.value.code == "KASHU_SHIYOU_ZUMI" and NO in e.value.message
    await idou.idou_shuppatsu(db, "ito", "JP1-0004821804", "JP2")
    with pytest.raises(GyoumuError) as e:     # 産出ロットが移動済み
        await kj.kanryou_torikeshi(db, "nakamura", j30)
    assert e.value.code == "KASHU_SHIYOU_ZUMI" and "JP1-0004821804" in e.value.message
    assert (await lot(db, NO))["butsuri_joutai_kbn"] == "CONSUMED"   # 何もしていない
    await assert_balances(db)


async def test_kanryou_torikeshi_sentaku(db):
    j20 = await _maeshori(db)
    j30 = await _mekki(db)
    r = await kj.kanryou_torikeshi(db, "nakamura", j30)
    assert sorted(r["mukou_lots"]) == ["JP1-0004821804", "JP1-0004821805", "JP1-0004821806"]
    l = await lot(db, NO)
    assert (l["genzai_suuryou"], l["butsuri_joutai_kbn"], l["koutei_joutai_kbn"]) == (D(496), "WIP", "WAIT")
    assert l["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 30)
    m = await lot(db, "JP1-0004790355")
    assert (m["genzai_suuryou"], m["butsuri_joutai_kbn"]) == (D("0.60"), "STOCK")
    assert (await lot(db, "JP1-0004790301"))["genzai_suuryou"] == D(25)
    await assert_balances(db)
    await kj.kanryou_torikeshi(db, "nakamura", j20)     # 下流を取り消したので前処理も取り消せる
    assert (await lot(db, NO))["genzai_suuryou"] == D(500)
    await assert_balances(db)


async def test_chakushu_torikeshi(db):
    j = await kj.kaishi(db, "takahashi", genpinhyo_no="JP1-0004821785", kyoten_cd="JP1", sagyousha_cd="S1001",
                        souchi_cd="PL-300-07")
    await kj.buzai_scan(db, "takahashi", j["koutei_jisseki_id"], "JP1-0004790301")
    await kj.furyou_touroku(db, "takahashi", j["koutei_jisseki_id"], {"MURA": 2})
    r = await kj.chakushu_torikeshi(db, "takahashi", j["koutei_jisseki_id"])
    assert r["lot"]["koutei_joutai_kbn"] == "WAIT"
    rows = await db.query("SELECT sakujo_flg FROM T_KOUTEI_JISSEKI_LOT WHERE koutei_jisseki_id = $1 AND yakuwari_kbn = 'MATERIAL'",
                          [j["koutei_jisseki_id"]])
    assert [x["sakujo_flg"] for x in rows] == [1]
    rows = await db.query("SELECT sakujo_flg FROM T_KOUTEI_JISSEKI_FURYOU WHERE koutei_jisseki_id = $1", [j["koutei_jisseki_id"]])
    assert [x["sakujo_flg"] for x in rows] == [1]
    j20 = await _maeshori(db)
    with pytest.raises(GyoumuError) as e:
        await kj.chakushu_torikeshi(db, "takahashi", j20)
    assert e.value.code == "TORIKESHI_KANRYOU_ZUMI" and e.value.msg_no == 14
    assert e.value.message == "完了を登録したあとは、ここでは取り消せません。班長に訂正を頼んでください。"
