"""(d) 分割・統合と数量一致。"""
from decimal import Decimal as D

import pytest

from genpin.db.base import insert
from genpin.services import lot_henkan, trace
from genpin.services.errors import GyoumuError
from conftest import assert_balances, lot


async def test_bunkatsu_tougou(db):
    r = await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821808", [100, 50], "JP1", henkan_riyuu_kbn="SAMPLE")
    assert r["moto_lot"]["suuryou"] == D(300) and [x["suuryou"] for x in r["shin_lots"]] == [D(100), D(50)]
    a, b = [x["genpinhyo_no"] for x in r["shin_lots"]]
    assert (a, b) == ("JP1-0004821803", "JP1-0004821804")
    la = await lot(db, a)
    lm = await lot(db, "JP1-0004821808")
    assert la["genzai_koutei_group_step_id"] == lm["genzai_koutei_group_step_id"] and la["koutei_joutai_kbn"] == "WAIT"
    k = await lot_henkan.suuryou_icchi_kenshou(db, r["lot_henkan_id"])
    assert k["ok"] and k["nyuuryoku_goukei"] == D(150) == k["shutsuryoku_goukei"] and k["hinmoku_icchi"]
    m = await lot_henkan.tougou(db, "nakamura", [a, b], "JP1", henkan_riyuu_kbn="SHIP_UNIT")
    assert m["shin_lot"]["suuryou"] == D(150)
    assert all(x["butsuri_joutai_kbn"] == "CONSUMED" and x["suuryou"] == 0 for x in m["moto_lots"])
    k2 = await lot_henkan.suuryou_icchi_kenshou(db, m["lot_henkan_id"])
    assert k2["ok"] and k2["henkan_shubetsu_kbn"] == "MERGE"
    back = await trace.koukou_trace(db, m["shin_lot"]["genpinhyo_no"])
    assert "JP1-0004821808" in {n["genpinhyo_no"] for n in back["nodes"]}
    await assert_balances(db)


async def test_bunkatsu_ng(db):
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821808", [450], "JP1", henkan_riyuu_kbn="SAMPLE")
    assert e.value.code == "BUNKATSU_SUURYOU_FUSEI"
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821811", [10], "JP1", henkan_riyuu_kbn="SAMPLE")
    assert e.value.code == "HORYUU_LOT_SOUSA_FUKA"
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821797", [10], "JP1", henkan_riyuu_kbn="SAMPLE")   # 着手中
    assert e.value.code == "LOT_SHIYOU_FUKA"
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821808", [0], "JP1", henkan_riyuu_kbn="SAMPLE")
    assert e.value.code == "SUURYOU_FUSEI"


async def test_konsai_kisoku(db):
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.tougou(db, "nakamura", ["JP1-0004821808", "JP1-0004821815"], "JP1", henkan_riyuu_kbn="SHIP_UNIT")  # BOP の版が違う
    assert e.value.code == "KONSAI_FUKA" and "製品BOPの版" in e.value.message
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.tougou(db, "nakamura", ["JP1-0004821808", "JP1-0004821785"], "JP1", henkan_riyuu_kbn="SHIP_UNIT")  # 工程の位置が違う
    assert "工程の位置" in e.value.message
    ok = await lot_henkan.tougou(db, "nakamura", ["JP1-0004821808", "JP1-0004821802"], "JP1", henkan_riyuu_kbn="SHIP_UNIT")
    assert ok["shin_lot"]["suuryou"] == D(950)


async def test_suuryou_fuicchi_kenshutsu(db):
    """分割で入力と出力の合計が合わない変換は検証で ok=False になる。"""
    a = await lot(db, "JP1-0004821814")
    b = await lot(db, "JP1-0004821816")
    hid = await insert(db, "T_LOT_HENKAN", {"houjin_id": a["shoyuu_houjin_id"], "lot_henkan_no": "LT-TEST-0001",
                                            "henkan_shubetsu_kbn": "SPLIT", "joutai_kbn": "OPEN",
                                            "hassei_nichiji": "2026-11-27T00:00:00+00:00"}, "t", "TEST")
    await insert(db, "T_LOT_HENKAN_NYUURYOKU", {"lot_henkan_id": hid, "lot_id": a["lot_id"], "hinmoku_id": a["hinmoku_id"],
                                                "tounyuu_suuryou": 10}, "t", "TEST")
    await insert(db, "T_LOT_HENKAN_SHUTSURYOKU", {"lot_henkan_id": hid, "lot_id": b["lot_id"], "hinmoku_id": b["hinmoku_id"],
                                                  "sanshutsu_suuryou": 9, "shutsuryoku_kbn": "GOOD"}, "t", "TEST")
    k = await lot_henkan.suuryou_icchi_kenshou(db, hid)
    assert not k["ok"] and k["nyuuryoku_goukei"] == D(10) and k["shutsuryoku_goukei"] == D(9)


async def test_henkan_riyuu(db):
    """分割・統合の理由（HENKAN_RIYUU_KBN）が保存され、種別に合わない理由・未指定は断る。加工等の変換は NULL。"""
    r = await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821808", [100], "JP1", henkan_riyuu_kbn="REWORK")
    h = (await db.query("SELECT henkan_shubetsu_kbn, henkan_riyuu_kbn FROM T_LOT_HENKAN WHERE lot_henkan_id = $1",
                        [r["lot_henkan_id"]]))[0]
    assert (h["henkan_shubetsu_kbn"], h["henkan_riyuu_kbn"]) == ("SPLIT", "REWORK")
    for bad in (None, "", "SHUKKA", "ZZZ"):
        with pytest.raises(GyoumuError) as e:
            await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821808", [10], "JP1", henkan_riyuu_kbn=bad)
        assert e.value.code == "HENKAN_RIYUU_FUSEI" and "一部リワーク" in e.value.message
    for bad in ("REWORK", "SAMPLE", None):   # 統合で選べるのは出荷単位調整・その他だけ
        with pytest.raises(GyoumuError) as e:
            await lot_henkan.tougou(db, "nakamura", ["JP1-0004821808", "JP1-0004821802"], "JP1", henkan_riyuu_kbn=bad)
        assert e.value.code == "HENKAN_RIYUU_FUSEI"
    m = await lot_henkan.tougou(db, "nakamura", ["JP1-0004821808", "JP1-0004821802"], "JP1", henkan_riyuu_kbn="OTHER")
    h = (await db.query("SELECT henkan_shubetsu_kbn, henkan_riyuu_kbn FROM T_LOT_HENKAN WHERE lot_henkan_id = $1",
                        [m["lot_henkan_id"]]))[0]
    assert (h["henkan_shubetsu_kbn"], h["henkan_riyuu_kbn"]) == ("MERGE", "OTHER")
    # 加工・組立・選別の変換（サンプルデータの工程実績から作ったもの）は理由を持たない
    rows = await db.query("SELECT DISTINCT henkan_shubetsu_kbn FROM T_LOT_HENKAN WHERE henkan_riyuu_kbn IS NOT NULL")
    assert {x["henkan_shubetsu_kbn"] for x in rows} <= {"SPLIT", "MERGE"}
    assert (await db.query("SELECT count(*) AS n FROM T_LOT_HENKAN WHERE henkan_shubetsu_kbn IN ('PROC','ASSY','SORT') "
                           "AND henkan_riyuu_kbn IS NOT NULL"))[0]["n"] == 0
    # サンプルデータのタイの分割（TH1-0007100002）は出荷単位調整
    assert (await db.query("SELECT count(*) AS n FROM T_LOT_HENKAN WHERE henkan_shubetsu_kbn = 'SPLIT' "
                           "AND henkan_riyuu_kbn = 'SHIP_UNIT'"))[0]["n"] >= 1


async def test_henkan_riyuu_check_seiyaku(db):
    """DB の CHECK 制約：統合に分割専用の理由（一部リワーク）は入らない。選別に理由は入らない。"""
    from genpin.db.base import DatabaseError
    hid = (await db.query("SELECT lot_henkan_id FROM T_LOT_HENKAN WHERE henkan_shubetsu_kbn IN ('SORT','ASSY') LIMIT 1"))[0]["lot_henkan_id"]
    with pytest.raises(DatabaseError) as e:
        await db.execute("UPDATE T_LOT_HENKAN SET henkan_riyuu_kbn = 'OTHER' WHERE lot_henkan_id = $1", [hid])
    assert e.value.sqlstate == "23514"
    m = await lot_henkan.tougou(db, "nakamura", ["JP1-0004821808", "JP1-0004821802"], "JP1", henkan_riyuu_kbn="SHIP_UNIT")
    with pytest.raises(DatabaseError):
        await db.execute("UPDATE T_LOT_HENKAN SET henkan_riyuu_kbn = 'REWORK' WHERE lot_henkan_id = $1", [m["lot_henkan_id"]])


async def test_upgrade_adds_henkan_riyuu(db):
    """前の版（理由の列が無い）で作った DB に migrate.upgrade が列・制約・コードを足し、分割できるようになる。"""
    from genpin.db import migrate
    assert await migrate.upgrade(db) == []          # 今の版では何もしない
    await db.exec_script("ALTER TABLE T_LOT_HENKAN DROP COLUMN HENKAN_RIYUU_KBN CASCADE; "
                         "DELETE FROM M_CODE WHERE CODE_SHUBETSU = 'HENKAN_RIYUU_KBN';")
    assert await migrate.upgrade(db) == ["t_lot_henkan.henkan_riyuu_kbn"]
    assert len(await db.query("SELECT 1 FROM M_CODE WHERE CODE_SHUBETSU = 'HENKAN_RIYUU_KBN'")) == 4
    r = await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821808", [10], "JP1", henkan_riyuu_kbn="OTHER")
    assert (await db.query("SELECT henkan_riyuu_kbn FROM T_LOT_HENKAN WHERE lot_henkan_id = $1",
                           [r["lot_henkan_id"]]))[0]["henkan_riyuu_kbn"] == "OTHER"
    from genpin.db.base import DatabaseError
    with pytest.raises(DatabaseError):
        await db.execute("UPDATE T_LOT_HENKAN SET henkan_riyuu_kbn = 'REWORK' WHERE henkan_shubetsu_kbn = 'SORT'")
