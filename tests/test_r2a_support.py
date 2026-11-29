"""分割・統合／在庫照会／マスタ参照の画面用に足した照会（lot_henkan.tougou_kenshou、zaiko.zaiko_lot_meisai、
master.code_shubetsu_list）。"""
from decimal import Decimal as D

import pytest

from genpin.services import lot_henkan, master, zaiko
from genpin.services.errors import GyoumuError


async def test_tougou_kenshou(db):
    r = await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821808", [100, 50], "JP1", henkan_riyuu_kbn="SAMPLE")
    a, b = [x["genpinhyo_no"] for x in r["shin_lots"]]
    k = await lot_henkan.tougou_kenshou(db, [a, b], "JP1")
    assert k["ok"] and k["goukei"] == D(150) and [x["error"] for x in k["lots"]] == [None, None]
    assert k["lots"][0]["step_no"] is not None and k["lots"][0]["bop_han"] is not None
    one = await lot_henkan.tougou_kenshou(db, [a], "JP1")
    assert not one["ok"] and one["lots"][0]["error"] is None      # 1枚だけでは統合できない
    dup = await lot_henkan.tougou_kenshou(db, [a, a], "JP1")
    assert not dup["ok"] and dup["lots"][1]["error"]["code"] == "KONSAI_FUKA" and dup["goukei"] == D(100)
    # 品目の違うロット（部材）は混載不可。実際の tougou も同じ理由で拒否する
    ng = await lot_henkan.tougou_kenshou(db, [a, "JP1-0004790355"], "JP1")
    err = ng["lots"][1]["error"]
    assert not ng["ok"] and err["code"] == "KONSAI_FUKA"
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.tougou(db, "nakamura", [a, "JP1-0004790355"], "JP1", henkan_riyuu_kbn="SHIP_UNIT")
    assert e.value.message == err["message"]
    hold = await lot_henkan.tougou_kenshou(db, [a, "JP1-0004821811"], "JP1")   # 保留中
    assert hold["lots"][1]["error"]["code"] == "HORYUU_LOT_SOUSA_FUKA"
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.tougou_kenshou(db, [a, "JP1-9999999999"], "JP1")
    assert e.value.code == "LOT_NASHI"
    # 検証は何も記録しない（統合はまだできる）
    m = await lot_henkan.tougou(db, "nakamura", [a, b], "JP1", henkan_riyuu_kbn="SHIP_UNIT")
    assert m["shin_lot"]["suuryou"] == D(150)


async def test_zaiko_lot_meisai(db):
    rows = await zaiko.zaiko_shoukai(db)
    assert rows
    for z in rows[:12]:
        lots = await zaiko.zaiko_lot_meisai(db, houjin_cd=z["houjin_cd"], kyoten_cd=z["kyoten_cd"], itm_cd=z["itm_cd"],
                                            sub1=z["sub1"] or "", butsuri_joutai_kbn=z["butsuri_joutai_kbn"],
                                            hinshitsu_joutai_kbn=z["hinshitsu_joutai_kbn"], horyuu_flg=z["horyuu_flg"])
        assert len(lots) == z["lot_suu"]
        assert sum((D(x["suuryou"]) for x in lots), D(0)) == D(z["suuryou"])
    wip = await zaiko.zaiko_lot_meisai(db, kyoten_cd="JP1", butsuri_joutai_kbn="WIP")
    r = next(x for x in wip if x["genpinhyo_no"] == "JP1-0004821802")
    assert (r["step_no"], r["koutei_mei"]) == (20, "前処理") and r["tairyuu"] is not None
    assert isinstance(r["keika_nissuu_touroku"], int) and r["kikan"].endswith(("日", "日超"))
    # 滞留一覧に出るロットは明細でも chouka
    tai = {t["genpinhyo_no"] for t in await zaiko.tairyuu_ichiran(db)}
    allw = await zaiko.zaiko_lot_meisai(db, butsuri_joutai_kbn="WIP")
    assert tai == {x["genpinhyo_no"] for x in allw if x["tairyuu"] and x["tairyuu"]["chouka"]}
    # 輸送中のロットには移動伝票が付く
    for y in await zaiko.yusouchuu(db):
        m = await zaiko.zaiko_lot_meisai(db, butsuri_joutai_kbn="TRANSIT", itm_cd=y["itm_cd"])
        hit = next(x for x in m if x["genpinhyo_no"] == y["genpinhyo_no"])
        assert hit["idou_denpyou_no"] == y["idou_denpyou_no"]


async def test_code_shubetsu_list(db):
    rows = await master.code_shubetsu_list(db)
    d = {r["code_shubetsu"]: r["kensuu"] for r in rows}
    assert d["BUTSURI_JOUTAI_KBN"] == 7 and d["HINSHITSU_JOUTAI_KBN"] == 4
    assert len(await master.code_list(db, "BUTSURI_JOUTAI_KBN")) == 7
