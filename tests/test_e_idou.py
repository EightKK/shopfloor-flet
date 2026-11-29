"""(e) 法人内移動・外注先への無償支給・法人間の出荷→受入と系譜の接続、顧客への出荷。"""
from decimal import Decimal as D

import pytest

from genpin.services import idou, koutei_jisseki as kj, trace, zaiko
from genpin.services.errors import GyoumuError
from conftest import assert_balances, lot, seed_haibun_torikeshi


async def test_houjinnai_idou(db):
    r = await idou.idou_shuppatsu(db, "ito", "JP1-0004821782", "JP2", bin_no="B-1127-9")
    assert r["kubun"] == "HOUJINNAI" and r["idou_denpyou_no"].startswith("MV-JP1-")
    l = await lot(db, "JP1-0004821782")
    assert (l["butsuri_joutai_kbn"], l["kyoten_cd"]) == ("TRANSIT", "JP2")
    assert "JP1-0004821782" in [x["genpinhyo_no"] for x in await zaiko.yusouchuu(db)]
    n_uke = await db.query("SELECT count(*) AS n FROM T_LOT_UKEHARAI WHERE lot_id = $1", [l["lot_id"]])
    t = await idou.idou_touchaku(db, "tanaka", r["idou_denpyou_no"])
    assert t["lot"]["butsuri_joutai_kbn"] == "WIP"
    n_uke2 = await db.query("SELECT count(*) AS n FROM T_LOT_UKEHARAI WHERE lot_id = $1", [l["lot_id"]])
    assert n_uke == n_uke2      # 移動は受払を作らない
    y = await kj.lot_yomikomi(db, "JP1-0004821782", "JP2")
    assert y["errors"] == [] and y["koutei"]["koutei_mei"] == "外観検査"
    with pytest.raises(GyoumuError) as e:
        await idou.idou_touchaku(db, "tanaka", r["idou_denpyou_no"])
    assert e.value.code == "IDOU_JOUTAI"
    with pytest.raises(GyoumuError) as e:
        await idou.idou_shuppatsu(db, "ito", "JP1-0004821802", "TH1")
    assert e.value.code == "HOUJIN_CHIGAI_IDOU"


async def test_gaichuu_mushou_shikyuu(db):
    r = await idou.gaichuu_shikyuu(db, "ito", "JP1-0004821778", "KSHA")
    assert r["kubun"] == "GAICHUU_SHIKYUU"
    az = {x["genpinhyo_no"]: x for x in await zaiko.gaichuusaki_azuke(db)}
    assert az["JP1-0004821778"]["houjin_cd"] == "A" and az["JP1-0004821778"]["butsuri_joutai_kbn"] == "TRANSIT"
    assert az["JP1-0004821791"]["butsuri_joutai_kbn"] == "WIP"   # サンプルの預け在庫
    await idou.idou_touchaku(db, "kimura", r["idou_denpyou_no"])
    zz = await zaiko.zaiko_shoukai(db, kyoten_cd="KSHA")
    assert {(x["itm_cd"], x["sub1"], x["houjin_cd"]) for x in zz} >= {("SEMI-2040", "B", "A"), ("SEMI-2040", "A", "A")}


async def test_gaichuu_kakou_to_houjinkan(db):
    # 外注先でリード加工 → 第二工場へ戻す → タイ（法人B）へ出荷 → タイで受入
    j = await kj.kaishi(db, "kimura", genpinhyo_no="JP1-0004821791", kyoten_cd="KSHA", sagyousha_cd="S1005")
    r = await kj.kanryou(db, "kimura", j["koutei_jisseki_id"], ryouhin_suu=200)
    ik = r["lots"][0]["ikisaki"]
    assert ik["kitei"]["koutei_mei"] == "タイ移管" and ik["idou_hitsuyou"] and ik["kitei"]["jisshi_kyoten_cd"] == "JP2"
    mv = await idou.idou_shuppatsu(db, "ito", "JP1-0004821791", "JP2")
    assert mv["kubun"] == "GAICHUU_MODORI"
    await idou.idou_touchaku(db, "ito", mv["idou_denpyou_no"])
    with pytest.raises(GyoumuError) as e:
        await idou.shukka(db, "ito", kyoten_cd="JP2", shukkasaki_kbn="GROUP", meisai=[{"genpinhyo_no": "JP1-0004821791"}])
    assert e.value.code == "SHUKKA_SAKI_FUMEI"
    sh = await idou.shukka(db, "ito", kyoten_cd="JP2", shukkasaki_kbn="GROUP", aite_houjin_cd="B",
                           meisai=[{"genpinhyo_no": "JP1-0004821791"}], gaibu_denpyou_no="TH-PO-26-0470")
    l = await lot(db, "JP1-0004821791")
    assert (l["butsuri_joutai_kbn"], l["genzai_suuryou"], l["koutei_joutai_kbn"]) == ("SHIPPED", D(0), "DONE")
    mi = await idou.mi_ukeire_shukka(db, "B")
    assert [x["genpinhyo_no"] for x in mi] == ["JP1-0004821791"]
    smid = sh["meisai"][0]["shukka_meisai_id"]
    with pytest.raises(GyoumuError) as e:
        await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="GROUP", shukka_meisai_id=smid)  # 法人Aあてではない
    assert e.value.code == "UKEIRE_MOTO_FUSEI"
    bop = (await db.query("SELECT b.seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                          "WHERE i.itm_cd = 'TH-7310'"))[0]["seihin_bop_id"]
    rc = await idou.ukeire(db, "somchai", kyoten_cd="TH1", ukeiremoto_kbn="GROUP", shukka_meisai_id=smid,
                           seihin_bop_id=bop, gaibu_denpyou_no="JP-SO-26-1201")
    nl = rc["lot"]
    assert nl["houjin_cd"] == "B" and nl["itm_cd"] == "TH-2040" and nl["sub1"] == "A" and nl["suuryou"] == D(200)
    assert nl["genpinhyo_no"].startswith("TH1-") and nl["koutei_joutai_kbn"] == "WAIT"
    t = await db.query("SELECT * FROM T_LOT_TAIOU WHERE lot_taiou_id = $1", [rc["lot_taiou_id"]])
    assert t[0]["taiou_shubetsu_kbn"] == "INTERCO" and t[0]["shukka_meisai_id"] == smid and t[0]["ukeire_id"] == rc["ukeire_id"]
    e2 = await db.query("SELECT * FROM V_LOT_KEIFU WHERE ko_lot_id = $1", [nl["lot_id"]])
    assert [(x["oya_lot_id"], x["hen_kbn"]) for x in e2] == [(l["lot_id"], "INTERCO")]
    with pytest.raises(GyoumuError) as e:
        await idou.ukeire(db, "somchai", kyoten_cd="TH1", ukeiremoto_kbn="GROUP", shukka_meisai_id=smid)
    assert e.value.code == "UKEIRE_ZUMI"
    assert await idou.mi_ukeire_shukka(db, "B") == []
    back = await trace.koukou_trace(db, nl["genpinhyo_no"])
    assert {"JP1-0004821791", "JP1-0004821790"} <= {n["genpinhyo_no"] for n in back["nodes"]}
    assert back["houjin_cds"] == ["A", "B"]
    # 受入側で着手できる
    y = await kj.lot_yomikomi(db, nl["genpinhyo_no"], "TH1")
    assert y["errors"] == [] and y["koutei"]["koutei_mei"] == "組立"
    await assert_balances(db)


async def test_kokyaku_shukka(db):
    await seed_haibun_torikeshi(db)
    with pytest.raises(GyoumuError) as e:
        await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                          meisai=[{"genpinhyo_no": "JP1-0004821780", "suuryou": 101}])
    assert e.value.code == "SHUKKA_SUURYOU_CHOUKA"
    sh = await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                           meisai=[{"genpinhyo_no": "JP1-0004821780", "suuryou": 40}], gaibu_denpyou_no="SO-889120")
    assert sh["shukka_no"].startswith("SH-JP1-")
    l = await lot(db, "JP1-0004821780")
    assert (l["genzai_suuryou"], l["butsuri_joutai_kbn"]) == (D(60), "STOCK")
    with pytest.raises(GyoumuError) as e:
        await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                          meisai=[{"genpinhyo_no": "JP1-0004790470"}])
    assert e.value.code == "HORYUU_LOT_SOUSA_FUKA"
    fwd = await trace.zenpou_trace(db, "JP1-0004821770")
    assert any(s["shukka_no"] == sh["shukka_no"] and s["torihikisaki_cd"] == "T-CUST01" for s in fwd["shukka"])
    await assert_balances(db)


async def test_yuushou_shikyuu(db):
    """有償支給：外注先への出荷 → 加工品の受入（ロット対応＝有償支給）。"""
    sh = await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="SUBCON", torihikisaki_cd="T-KSHA",
                           meisai=[{"genpinhyo_no": "JP1-0004821792", "suuryou": 40}])
    fg = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'FG-7310-A'"))[0]["hinmoku_id"]
    rc = await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUBCON", shukka_meisai_id=sh["meisai"][0]["shukka_meisai_id"],
                           hinmoku_id=fg, suuryou=40)
    ed = await db.query("SELECT hen_kbn FROM V_LOT_KEIFU WHERE ko_lot_id = $1", [rc["lot"]["lot_id"]])
    assert [x["hen_kbn"] for x in ed] == ["PAID_SUPPLY"]
    await assert_balances(db)
