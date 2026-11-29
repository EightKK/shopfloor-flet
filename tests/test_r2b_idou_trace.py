"""画面「拠点間移動・出荷・受入」「トレーサビリティ照会」用に足した照会・操作
（idou.denpyou_ichiran／denpyou_shousai／tsumi_kakunin／tsumi_kouho／ikisaki_kouho／shuppatsu_touroku／touchaku_ukeire、
trace.keifu_zu／kiten_kouho）。"""
from decimal import Decimal as D

import pytest

from genpin.services import idou, trace
from genpin.services.errors import GyoumuError
from conftest import assert_balances, lot


async def test_denpyou_ichiran_sample(db):
    rows = await idou.denpyou_ichiran(db, houjin_cd="A")
    kinds = {r["kubun"] for r in rows}
    assert "HOUJINKAN" in kinds
    yusou = [r for r in rows if r["joutai"] == "TRANSIT"]
    assert any(x["genpinhyo_no"] == "JP1-0004821781" for r in yusou for x in r["lots"])
    sh = next(r for r in rows if r["denpyou_no"] == "SH-JP2-261124-0001")
    assert (sh["kubun"], sh["joutai"], sh["saki_houjin_cd"]) == ("HOUJINKAN", "DONE", "B")
    assert sh["lots"][0]["ukeire"]["genpinhyo_no"] == "TH1-0007100000"
    only = await idou.denpyou_ichiran(db, houjin_cd="A", kubun="HOUJINKAN", joutai="DONE")
    assert only and all(r["kubun"] == "HOUJINKAN" and r["joutai"] == "DONE" for r in only)
    # 法人B から見ても法人間出荷（受ける側）が見える
    assert "SH-JP2-261124-0001" in [r["denpyou_no"] for r in await idou.denpyou_ichiran(db, houjin_cd="B")]


async def test_tsumi_and_ikisaki(db):
    ok = await idou.tsumi_kakunin(db, "JP1-0004821778", "JP1", "HOUJINKAN")
    assert ok["errors"] == [] and ok["lot"]["genpinhyo_no"] == "JP1-0004821778"
    ng = await idou.tsumi_kakunin(db, "JP1-0004821772", "JP1", "HOUJINKAN")   # JP2 にある
    assert [e["code"] for e in ng["errors"]] == ["SHOZAI_CHIGAI"]
    held = await idou.tsumi_kakunin(db, "JP1-0004790470", "JP1", "KOKYAKU")
    assert "HORYUU_LOT_SOUSA_FUKA" in [e["code"] for e in held["errors"]]
    assert (await idou.tsumi_kakunin(db, "JP1-0004790470", "JP1", "HOUJINNAI"))["chuui"]
    kouho = [x["genpinhyo_no"] for x in await idou.tsumi_kouho(db, "JP1", "HOUJINKAN")]
    assert "JP1-0004821778" in kouho and "JP1-0004790470" not in kouho and "JP1-0004821797" not in kouho
    assert [x["cd"] for x in await idou.ikisaki_kouho(db, "JP1", "HOUJINNAI")] == ["JP2"]
    assert [x["cd"] for x in await idou.ikisaki_kouho(db, "JP1", "GAICHUU_SHIKYUU")] == ["KSHA"]
    assert [x["cd"] for x in await idou.ikisaki_kouho(db, "JP1", "HOUJINKAN")] == ["B"]
    assert [x["cd"] for x in await idou.ikisaki_kouho(db, "JP1", "KOKYAKU")] == ["T-CUST01"]
    assert [x["cd"] for x in await idou.ikisaki_kouho(db, "JP1", "YUUSHOU_SHIKYUU")] == ["T-KSHA"]


async def test_houjinkan_shuppatsu_ukeire_trace(db):
    with pytest.raises(GyoumuError) as e:      # SEMI-2040 B は法人Bの品目に対応が無い → 出荷しない
        await idou.shuppatsu_touroku(db, "takahashi", kyoten_cd="JP1", kubun="HOUJINKAN",
                                     genpinhyo_nos=["JP1-0004821778"], ikisaki_cd="B")
    assert e.value.code == "HINMOKU_TAIOU_NASHI"
    assert (await lot(db, "JP1-0004821778"))["butsuri_joutai_kbn"] == "STOCK"
    r = await idou.shuppatsu_touroku(db, "takahashi", kyoten_cd="JP2", kubun="HOUJINKAN",
                                     genpinhyo_nos=["JP1-0004821772"], ikisaki_cd="B",
                                     aite_denpyou_no="TH-PO-TEST")
    no = r["denpyou_nos"][0]
    assert no.startswith("SH-JP2-") and all(x["butsuri_joutai_kbn"] == "SHIPPED" for x in r["lots"])
    d = await idou.denpyou_shousai(db, no)
    assert (d["kubun"], d["joutai"], d["aite_denpyou_no"], len(d["lots"])) == ("HOUJINKAN", "TRANSIT", "TH-PO-TEST", 1)
    with pytest.raises(GyoumuError) as e:      # 出した法人Aの拠点では受け入れられない
        await idou.touchaku_ukeire(db, "takahashi", denpyou_no=no, kyoten_cd="JP2")
    assert e.value.code == "UKEIRE_MOTO_FUSEI"
    u = await idou.touchaku_ukeire(db, "somchai", denpyou_no=no, kyoten_cd="TH1")
    assert len(u["taiou"]) == 1 and u["denpyou"]["joutai"] == "DONE"
    t = {x["shukka_genpinhyo_no"]: x for x in u["taiou"]}
    nl = t["JP1-0004821772"]
    assert nl["ukeire_genpinhyo_no"].startswith("TH1-") and nl["houjin_cd"] == "B" and nl["itm_cd"] == "TH-2040"
    assert nl["sub1"] == "A" and nl["suuryou"] == D(150)
    with pytest.raises(GyoumuError) as e:
        await idou.touchaku_ukeire(db, "somchai", denpyou_no=no, kyoten_cd="TH1")
    assert e.value.code == "UKEIRE_ZUMI"
    z = await trace.keifu_zu(db, nl["ukeire_genpinhyo_no"], "KOUKOU")
    assert [h["houjin_cd"] for h in z["houjin"]] == ["A", "B"]
    e0 = next(e for e in z["edges"] if e["shubetsu"] == "INTERCO")
    assert e0["shubetsu_mei"] == "法人間" and no in e0["denpyou_no"]
    await assert_balances(db)


async def test_houjinnai_touchaku(db):
    r = await idou.shuppatsu_touroku(db, "takahashi", kyoten_cd="JP1", kubun="HOUJINNAI",
                                     genpinhyo_nos=["JP1-0004821782"], ikisaki_cd="JP2", aite_denpyou_no="BIN-9")
    no = r["denpyou_nos"][0]
    assert (await lot(db, "JP1-0004821782"))["butsuri_joutai_kbn"] == "TRANSIT"
    with pytest.raises(GyoumuError) as e:
        await idou.touchaku_ukeire(db, "takahashi", denpyou_no=no, kyoten_cd="JP1")
    assert e.value.code == "UKEIRE_MOTO_FUSEI"
    u = await idou.touchaku_ukeire(db, "tanaka", denpyou_no=no, kyoten_cd="JP2")
    assert u["lots"][0]["butsuri_joutai_kbn"] == "WIP" and u["denpyou"]["joutai"] == "DONE"
    with pytest.raises(GyoumuError) as e:   # 外注先は無償支給の区分で
        await idou.shuppatsu_touroku(db, "takahashi", kyoten_cd="JP1", kubun="HOUJINNAI",
                                     genpinhyo_nos=["JP1-0004821778"], ikisaki_cd="KSHA")
    assert e.value.code == "UKEIRE_MOTO_FUSEI"
    assert (await lot(db, "JP1-0004821778"))["butsuri_joutai_kbn"] == "STOCK"   # 何も残らない


async def test_yuushou_shikyuu_ukeire(db):
    r = await idou.shuppatsu_touroku(db, "takahashi", kyoten_cd="JP1", kubun="YUUSHOU_SHIKYUU",
                                     genpinhyo_nos=["JP1-0004821778"], ikisaki_cd="T-KSHA")
    no = r["denpyou_nos"][0]
    hid = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'SEMI-2040' AND sub1 = 'B' AND houjin_id = 1"))[0]["hinmoku_id"]
    u = await idou.touchaku_ukeire(db, "takahashi", denpyou_no=no, kyoten_cd="JP1", hinmoku_id=hid)
    assert u["taiou"][0]["suuryou"] == D(100) and u["taiou"][0]["ukeire_genpinhyo_no"].startswith("JP1-")
    z = await trace.keifu_zu(db, "JP1-0004821778", "ZENPOU")
    assert any(e["shubetsu"] == "PAID_SUPPLY" for e in z["edges"])


async def test_keifu_zu_sample(db):
    z = await trace.keifu_zu(db, "JP1-0004821780", "KOUKOU")
    s = {n["genpinhyo_no"]: n for n in z["nodes"]}
    assert s["JP1-0004821780"]["sedai"] == 0 and s["JP1-0004821770"]["sedai"] == 5
    assert s["TH1-0007100003"]["houjin_mei"] == "タイ子会社"
    kinds = {e["shubetsu"] for e in z["edges"]}
    assert {"INTERCO", "ASSY", "SPLIT"} <= kinds
    assert max(n["sedai"] for n in z["nodes"]) == 5
    f = await trace.keifu_zu(db, "JP1-0004821770", "ZENPOU")
    assert f["shukka"] and f["horyuu_taishou_suu"] == sum(1 for n in f["nodes"] if n["horyuu_taishou"])
    h = await trace.eikyou_ikkatsu_horyuu(db, "takahashi", "JP1-0004821770", houkou="ZENPOU", bikou="テスト")
    assert sorted(h["horyuu"]) == sorted(n["genpinhyo_no"] for n in f["nodes"] if n["horyuu_taishou"])
    assert "JP1-0004821780" in [x["genpinhyo_no"] for x in await trace.kiten_kouho(db, "A")]


async def test_genpinhyo_no_of(db):
    l = await lot(db, "JP1-0004821780")
    assert await trace.genpinhyo_no_of(db, l["lot_id"]) == "JP1-0004821780"
    with pytest.raises(GyoumuError):
        await trace.genpinhyo_no_of(db, 999999)
