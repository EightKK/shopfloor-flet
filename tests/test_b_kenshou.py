"""(b) 着手時の検証NG：工程飛ばし・前工程未完了、保留中、装置型式違い・保全中、実施拠点違い、不合格、輸送中、他の作業者。"""
import pytest

from genpin.services import koutei_jisseki as kj
from genpin.services.errors import GyoumuError
from conftest import lot, step_id


async def _kaishi_err(db, **kw) -> GyoumuError:
    with pytest.raises(GyoumuError) as e:
        await kj.kaishi(db, "takahashi", **kw)
    return e.value


async def test_mae_koutei_mikanryou(db):
    s20 = await step_id(db, "G-SM", 20)
    y = await kj.lot_yomikomi(db, "JP1-0004821797", "JP1", koutei_group_step_id=s20)
    assert y["joutai"] == "CHAKUSHU_FUKA" and y["koutei"]["step_no"] == 20
    assert y["errors"][0]["message"] == ("前の工程がまだ終わっていません。このロットは「10 成形」が作業中のままです。"
                                         "成形の班長に、完了の登録を頼んでください。")
    assert y["errors"][0]["msg_no"] == 1
    e = await _kaishi_err(db, genpinhyo_no="JP1-0004821797", kyoten_cd="JP1", sagyousha_cd="S1001", koutei_group_step_id=s20)
    assert e.code == "KOUTEI_MIKANRYOU"
    rows = await db.query("SELECT count(*) AS n FROM T_KOUTEI_JISSEKI WHERE koutei_group_step_id = $1 AND lot_id = $2",
                          [s20, (await lot(db, "JP1-0004821797"))["lot_id"]])
    assert rows[0]["n"] == 0    # 何も記録しない


async def test_koutei_tobashi(db):
    s30 = await step_id(db, "G-SM", 30)
    e = await _kaishi_err(db, genpinhyo_no="JP1-0004821810", kyoten_cd="JP1", sagyousha_cd="S1001",
                          koutei_group_step_id=s30, souchi_cd="PL-300-07")
    assert e.code == "KOUTEI_MIKANRYOU" and "「10 成形」が開始待ちのまま" in e.message


async def test_horyuu_chuu(db):
    y = await kj.lot_yomikomi(db, "JP1-0004821811", "JP1")
    assert [x["code"] for x in y["errors"]] == ["HORYUU_CHUU"]
    assert y["errors"][0]["message"] == "このロットは保留中です（品質の調査）。現物を保留置場に戻し、品質管理に連絡してください。"
    e = await _kaishi_err(db, genpinhyo_no="JP1-0004821811", kyoten_cd="JP1", sagyousha_cd="S1003", souchi_cd="CL-120-01")
    assert e.code == "HORYUU_CHUU" and e.msg_no == 3


async def test_souchi(db):
    e = await _kaishi_err(db, genpinhyo_no="JP1-0004821785", kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="CL-120-02")
    assert e.code == "SOUCHI_KATASHIKI_CHIGAI" and e.msg_no == 5
    assert e.message == "この装置は使えません。CL-120-02 は型式 CL-120 です。型式 PL-300 の装置をスキャンしてください。"
    e = await _kaishi_err(db, genpinhyo_no="JP1-0004821785", kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="PL-300-08")
    assert e.code == "SOUCHI_KADOU_FUKA" and e.msg_no == 6
    assert e.message == "PL-300-08 は保全中です。別の装置をスキャンするか、班長に確かめてください。"
    e = await _kaishi_err(db, genpinhyo_no="JP1-0004821785", kyoten_cd="JP1", sagyousha_cd="S1001")
    assert e.code == "SOUCHI_MI_SCAN"
    ok = await kj.kaishi(db, "takahashi", genpinhyo_no="JP1-0004821785", kyoten_cd="JP1", sagyousha_cd="S1001",
                         souchi_cd="PL-300-07")
    assert ok["souchi"][0]["souchi_cd"] == "PL-300-07"


async def test_jisshi_kyoten_fugoukaku_yusou(db):
    y = await kj.lot_yomikomi(db, "JP1-0004821772", "JP1")      # 梱包は第二工場
    assert y["errors"][0]["code"] == "JISSHI_KYOTEN_CHIGAI"
    assert y["errors"][0]["message"] == ("この拠点ではできない工程です。「梱包」は第二工場で行います。"
                                         "現物を戻し、班長に移動の予定を確かめてください。")
    y = await kj.lot_yomikomi(db, "JP1-0004821782", "JP1")      # 行き先（外観検査）は第二工場、現物は JP1
    assert y["errors"][0]["code"] == "JISSHI_KYOTEN_CHIGAI"
    y = await kj.lot_yomikomi(db, "JP1-0004821782", "JP2")      # 第二工場で読んでも現物がまだ JP1
    assert [x["code"] for x in y["errors"]] == ["SHOZAI_CHIGAI"]
    y = await kj.lot_yomikomi(db, "JP1-0004821781", "JP2")      # 輸送中
    assert "YUSOU_CHUU" in [x["code"] for x in y["errors"]]
    y = await kj.lot_yomikomi(db, "JP1-0004821783", "JP1")      # 不良ロット（不合格）
    assert "FUGOUKAKU" in [x["code"] for x in y["errors"]]
    fx = next(x for x in y["errors"] if x["code"] == "FUGOUKAKU")
    assert fx["message"] == "このロットは不合格です。処置が決まるまで先の工程に進めません。保留置場に置いてください。"


async def test_ta_sagyousha(db):
    y = await kj.lot_yomikomi(db, "JP1-0004821797", "JP1", sagyousha_cd="S1001")
    assert y["joutai"] == "SAGYOU_CHUU" and y["errors"] == []
    # 着手が今日でないので日付を付ける（DESIGN_NOTES 232）
    assert y["chuui"][0]["message"] == ("このロットは中村さんが 11/27 07:00 から作業中です。"
                                        "一緒に作業するなら「作業に加わる」を押してください。")
    e = await _kaishi_err(db, genpinhyo_no="JP1-0004821797", kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="CL-120-02")
    assert e.code == "TACHAKUSHU" and e.msg_no == 10
    r = await kj.sagyousha_tsuika(db, "takahashi", e.detail["koutei_jisseki_id"], "S1001")
    assert [w["sagyousha_mei"] for w in r["sagyousha"]] == ["中村", "高橋"]
    with pytest.raises(GyoumuError) as e2:
        await kj.sagyousha_tsuika(db, "takahashi", e.detail["koutei_jisseki_id"], "S1001")
    assert e2.value.code == "SAGYOUSHA_JUUFUKU"


async def test_kaishi_saisou_douitsu(db):
    """同じ端末側取引ID の再送は作り直さない（オフライン同期の二重計上防止）。"""
    kw = dict(genpinhyo_no="JP1-0004821808", kyoten_cd="JP1", sagyousha_cd="S1001", tanmatsu_torihiki_id="TAB01-000123",
              nyuuryoku_houshiki="OFFLINE")
    a = await kj.kaishi(db, "takahashi", **kw)
    b = await kj.kaishi(db, "takahashi", **kw)
    assert a["koutei_jisseki_id"] == b["koutei_jisseki_id"] and b["saisou"] and not a["saisou"]


async def test_furyou_lot_wa_fugoukaku_dake(db):
    """不良ロット（不合格・そのステップで完了）を読むと、NG は重要度の順で先頭が「不合格」（No4）。
    画面は先頭の1つだけを見せる（以前は「工程がすべて完了」と「不合格」の2つが出ていた）。"""
    from genpin.services import koutei_jisseki as kj2
    from genpin.services.errors import juuyou_jun
    y = await kj2.lot_yomikomi(db, "JP1-0004821771", "JP1")
    assert y["joutai"] == "CHAKUSHU_FUKA"
    assert [e["code"] for e in y["errors"]][0] == "FUGOUKAKU" and y["errors"][0]["msg_no"] == 4
    assert {e["code"] for e in y["errors"]} == {"FUGOUKAKU", "KOUTEI_SUBETE_KANRYOU"}
    # 保留中（No3）だけのロット
    y = await kj2.lot_yomikomi(db, "JP1-0004821811", "JP1")
    assert [e["code"] for e in y["errors"]] == ["HORYUU_CHUU"]
    assert [e["code"] for e in juuyou_jun([{"code": "KOUTEI_MIKANRYOU"}, {"code": "HORYUU_CHUU"}, {"code": "X"},
                                           {"code": "FUGOUKAKU"}])] == ["FUGOUKAKU", "HORYUU_CHUU", "KOUTEI_MIKANRYOU", "X"]
