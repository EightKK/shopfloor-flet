"""(s) 次の製品BOPへの引継ぎ（DESIGN_NOTES 93）。発行の時点では最終製品が決まらない中間品111 を工程グループA まで流し、
在庫になったところで B（塗装仕上げ → 製品111X）か C（溶接組立 → 製品111Y）を選ぶ。"""
from decimal import Decimal as D

import pytest

from genpin.db.migrate import upgrade
from genpin.services import kousei, koutei_jisseki as kj, trace
from genpin.services.errors import GyoumuError
from conftest import assert_balances, lot, step_id

MACHI = "JP1-0004790911"    # A を終えて在庫（次の製品が未定）
SUMI = "JP1-0004790912"     # 111X に引き継いだ直後
Y_DONE = "JP1-0004790930"   # 111Y を最後まで作った製品
HAKKOU = "JP1-0004790914"   # 発行しただけ（プレスの開始待ち）


async def bop_id(db, itm_cd):
    r = await db.query("SELECT b.seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                       "WHERE i.itm_cd = $1 AND b.joutai_kbn = 'APPROVED'", [itm_cd])
    return r[0]["seihin_bop_id"]


async def susumeru(db, no, ryouhin, furyou=None):
    """今のステップを着手から完了まで流す（JP1、部材なし）。"""
    j = await kj.kaishi(db, "nakamura", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1003")
    return await kj.kanryou(db, "nakamura", j["koutei_jisseki_id"], ryouhin_suu=ryouhin, furyou=furyou)


async def test_sample_data(db):
    """サンプル：未定のロットは作業リストの「次の製品待ち」に出て、候補は 111X と 111Y。"""
    machi = await kj.hikitsugi_machi(db, "JP1")
    assert [m["genpinhyo_no"] for m in machi] == [MACHI]
    assert [(c["itm_cd"], c["koutei_mei"]) for c in machi[0]["kouho"]] == [("FG-111X", "塗装"), ("FG-111Y", "溶接")]
    assert not any(c["idou_hitsuyou"] for c in machi[0]["kouho"])
    s = await kj.hikitsugi_kouho(db, SUMI)
    assert s["joutai"] == "SUMI" and s["torikeshi_dekiru"]
    assert [c["itm_cd"] for c in s["kouho"] if c["genzai"]] == ["FG-111X"]
    # 最後まで作った 111Y と、工程の途中のロットは対象外
    assert (await kj.hikitsugi_kouho(db, Y_DONE))["kouho"] == []
    assert (await kj.hikitsugi_kouho(db, HAKKOU))["joutai"] is None
    y = await lot(db, Y_DONE)
    assert (y["itm_cd"], y["butsuri_joutai_kbn"], y["koutei_joutai_kbn"]) == ("FG-111Y", "STOCK", "DONE")
    # 系譜：111Y の製品から遡ると、発行した中間品111 のロットに着く（同じロットのまま製品BOP を付け替えた）
    k = await trace.koukou_trace(db, Y_DONE)
    assert "JP1-0004790913" in [n["genpinhyo_no"] for n in k["nodes"]]


@pytest.mark.parametrize("itm_cd, group, koutei", [("FG-111X", "G-111B", "塗装"), ("FG-111Y", "G-111C", "溶接")])
async def test_bunki_de_seihin_ga_kawaru(db, itm_cd, group, koutei):
    """同じ中間品のロットが、選んだ行き先によって別の製品になる。"""
    r = await kj.hikitsugi(db, "nakamura", MACHI, await bop_id(db, itm_cd))
    assert r["hikitsugi"]["koutei_mei"] == koutei and r["lot"]["genpinhyo_no"] == MACHI
    l = await lot(db, MACHI)
    assert l["seihin_bop_id"] == await bop_id(db, itm_cd)
    assert (l["koutei_joutai_kbn"], l["butsuri_joutai_kbn"]) == ("WAIT", "WIP")
    assert l["genzai_koutei_group_step_id"] == await step_id(db, group, 10)
    rireki = await db.query("SELECT jishou_kbn, koutei_group_step_id FROM T_LOT_KOUTEI_RIREKI WHERE lot_id = $1 "
                            "ORDER BY hassei_nichiji DESC, lot_koutei_rireki_id DESC LIMIT 2", [l["lot_id"]])
    assert [x["jishou_kbn"] for x in rireki] == ["ARRIVE", "HIKITSUGI"]
    assert rireki[1]["koutei_group_step_id"] == await step_id(db, "G-111A", 20)
    # 作業リストに出て、そのまま着手できる。未定の一覧からは消える
    assert MACHI in [x["genpinhyo_no"] for x in (await kj.sagyou_list(db, "JP1"))["chakushu_dekiru"]]
    assert await kj.hikitsugi_machi(db, "JP1") == []
    y = await kj.lot_yomikomi(db, MACHI, "JP1")
    assert (y["joutai"], y["errors"], y["koutei"]["koutei_mei"]) == ("KAISHI_MACHI", [], koutei)
    # 行き先の選び直しの候補に、前の製品BOP（中間品111）の行き先は出ない
    assert (await kj.ikisaki_kouho_shutoku(db, MACHI))["kouho"] == []
    r1 = await susumeru(db, MACHI, 196, {"SONOTA": 4})
    good = next(x for x in r1["lots"] if x["shutsuryoku_kbn"] == "GOOD")
    assert (good["itm_cd"], good["shinki"]) == (itm_cd, True)
    r2 = await susumeru(db, good["genpinhyo_no"], 196)
    fin = await lot(db, good["genpinhyo_no"])
    assert (fin["itm_cd"], fin["butsuri_joutai_kbn"], fin["koutei_joutai_kbn"]) == (itm_cd, "STOCK", "DONE")
    assert r2["lots"][0]["ikisaki"]["hikitsugi"] is None   # 製品の先には何も無い
    nodes = [n["genpinhyo_no"] for n in (await trace.koukou_trace(db, good["genpinhyo_no"]))["nodes"]]
    assert MACHI in nodes
    await assert_balances(db)


async def test_kanryou_de_kouho_wo_dasu_ga_jidou_de_susumenai(db):
    """A の最後を終えると候補を出すが、選ぶまで在庫のまま（自動では引き継がない）。"""
    await susumeru(db, HAKKOU, 180)
    r = await susumeru(db, HAKKOU, 178, {"SONOTA": 2})
    good = next(x for x in r["lots"] if x["shutsuryoku_kbn"] == "GOOD")
    ik = good["ikisaki"]
    assert ik["kouho"] == [] and ik["hikitsugi"]["joutai"] == "MACHI"
    assert [c["itm_cd"] for c in ik["hikitsugi"]["kouho"]] == ["FG-111X", "FG-111Y"]
    assert next(x for x in r["lots"] if x["shutsuryoku_kbn"] == "NG")["ikisaki"]["hikitsugi"] is None
    l = await lot(db, HAKKOU)
    assert (l["seihin_bop_id"], l["koutei_joutai_kbn"], l["butsuri_joutai_kbn"]) == (await bop_id(db, "MID-111"), "DONE",
                                                                                       "STOCK")
    # 読込：工程がすべて完了のエラーと一緒に、次の製品の候補を返す
    y = await kj.lot_yomikomi(db, HAKKOU, "JP1")
    assert y["errors"][0]["code"] == "KOUTEI_SUBETE_KANRYOU" and len(y["hikitsugi"]["kouho"]) == 2


async def test_erabinaoshi_to_mitei_ni_modosu(db):
    x, y = await bop_id(db, "FG-111X"), await bop_id(db, "FG-111Y")
    r = await kj.hikitsugi(db, "nakamura", SUMI, y)           # 選び直し
    assert r["hikitsugi"]["itm_cd"] == "FG-111Y"
    l = await lot(db, SUMI)
    assert (l["seihin_bop_id"], l["genzai_koutei_group_step_id"]) == (y, await step_id(db, "G-111C", 10))
    assert [c["itm_cd"] for c in (await kj.hikitsugi_kouho(db, SUMI))["kouho"] if c["genzai"]] == ["FG-111Y"]
    assert (await kj.hikitsugi(db, "nakamura", SUMI, y))["hikitsugi"]["genzai"]   # 同じものを選んでも何もしない
    await kj.hikitsugi_torikeshi(db, "nakamura", SUMI)        # 未定に戻す
    l = await lot(db, SUMI)
    assert (l["seihin_bop_id"], l["koutei_joutai_kbn"], l["butsuri_joutai_kbn"]) == (await bop_id(db, "MID-111"), "DONE",
                                                                                       "STOCK")
    assert l["genzai_koutei_group_step_id"] == await step_id(db, "G-111A", 20)
    assert SUMI in [m["genpinhyo_no"] for m in await kj.hikitsugi_machi(db, "JP1")]
    with pytest.raises(GyoumuError) as e:
        await kj.hikitsugi_torikeshi(db, "nakamura", SUMI)
    assert e.value.code == "HIKITSUGI_TORIKESHI_FUKA"
    await kj.hikitsugi(db, "nakamura", SUMI, x)                # もう一度選べる
    assert (await lot(db, SUMI))["seihin_bop_id"] == x


async def test_kyohi(db):
    # 工程の途中のロット
    with pytest.raises(GyoumuError) as e:
        await kj.hikitsugi(db, "nakamura", HAKKOU, await bop_id(db, "FG-111X"))
    assert e.value.code == "HIKITSUGI_FUKA"
    # 候補に無い製品BOP（中間品111 を投入しない製品）
    with pytest.raises(GyoumuError) as e:
        await kj.hikitsugi(db, "nakamura", MACHI, await bop_id(db, "SEMI-2040"))
    assert e.value.code == "HIKITSUGI_SAKI_FUMEI"
    # 保留中は候補を出すが選べない
    await kj.horyuu(db, "yamada", MACHI, "QUALITY", "確認")
    v = await kj.hikitsugi_kouho(db, MACHI)
    assert len(v["kouho"]) == 2 and v["errors"][0]["code"] == "HORYUU_CHUU"
    with pytest.raises(GyoumuError) as e:
        await kj.hikitsugi(db, "nakamura", MACHI, await bop_id(db, "FG-111X"))
    assert e.value.code == "HORYUU_CHUU"
    # 引き継いだ後に着手したら、未定に戻せない
    await kj.kaishi(db, "nakamura", genpinhyo_no=SUMI, kyoten_cd="JP1", sagyousha_cd="S1003")
    with pytest.raises(GyoumuError) as e:
        await kj.hikitsugi_torikeshi(db, "nakamura", SUMI)
    assert e.value.code == "HIKITSUGI_TORIKESHI_FUKA"
    with pytest.raises(GyoumuError) as e:
        await kj.hikitsugi(db, "nakamura", SUMI, await bop_id(db, "FG-111Y"))
    assert e.value.code == "HIKITSUGI_FUKA"


async def test_kanryou_torikeshi_ha_hikitsugi_no_ato_kyohi(db):
    """引き継いだロットの、前の製品BOP の最後の完了は取り消せない（先に未定に戻す）。"""
    l = await lot(db, SUMI)
    jid = (await db.query("SELECT koutei_jisseki_id FROM T_KOUTEI_JISSEKI WHERE lot_id = $1 AND joutai_kbn = 'DONE' "
                          "ORDER BY kanryou_nichiji DESC LIMIT 1", [l["lot_id"]]))[0]["koutei_jisseki_id"]
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou_torikeshi(db, "nakamura", jid)
    assert e.value.code == "HIKITSUGI_ZUMI"
    await kj.hikitsugi_torikeshi(db, "nakamura", SUMI)
    await kj.kanryou_torikeshi(db, "nakamura", jid)
    l = await lot(db, SUMI)
    assert (l["koutei_joutai_kbn"], l["genzai_koutei_group_step_id"]) == ("WAIT", await step_id(db, "G-111A", 20))
    await assert_balances(db)


async def test_kousei_moto_wo_sakanoboru(db):
    """製品構成：製品の入口の品目から、元になる中間品の製品BOP を遡る。"""
    b = await kousei.bop_kousei(db, await bop_id(db, "FG-111X"))
    assert [h["itm_cd"] for h in b["iriguchi"]] == ["MID-111"]
    assert [(m["dan"], m["bop"]["itm_cd"], m["hinmoku"]["koutei_mei"]) for m in b["moto"]] == [(1, "MID-111", "塗装")]
    assert [u["koutei_group_mei"] for u in b["moto"][0]["bop"]["shiyou_kasho"]] == ["中間品111 加工"]
    # 元の無い製品・中間品
    for cd in ("MID-111", "FG-7310-A", "SEMI-2040"):
        assert (await kousei.bop_kousei(db, await bop_id(db, cd)))["moto"] == []
    # 一覧から組み立てても同じ（画面は一覧から遡る）
    bops = await kousei.kousei_ichiran(db)
    y = next(x for x in bops if x["itm_cd"] == "FG-111Y")
    assert [m["bop"]["itm_cd"] for m in kousei.moto_bop(bops, y)] == ["MID-111"]


async def test_moto_wa_nidan_made_sakanoboru(db):
    """中間品の元がさらに中間品のとき、2段目まで遡る（輪になっていても止まる）。"""
    bops = await kousei.kousei_ichiran(db)
    by = {b["itm_cd"]: b for b in bops if b["joutai_kbn"] == "APPROVED"}
    x, mid = by["FG-111X"], by["MID-111"]
    lf = by["LF-PC"]
    mid = {**mid, "iriguchi": [{**lf, "hinmoku_id": lf["hinmoku_id"], "shiyou_jun": 10, "koutei_group_mei": "",
                                "step_no": 10, "koutei_mei": "プレス"}]}
    lf = {**lf, "iriguchi": [{"hinmoku_id": x["hinmoku_id"], "shiyou_jun": 10, "koutei_group_mei": "", "step_no": 10,
                              "koutei_mei": ""}]}
    rows = kousei.moto_bop([x, mid, lf], x)
    assert [(m["dan"], m["bop"]["itm_cd"]) for m in rows] == [(1, "MID-111"), (2, "LF-PC")]


async def test_migrate_check_upgrade(db):
    """前の版の DB（事象に HIKITSUGI が無い CHECK 制約）に upgrade で値を足す。サンプルにはもう引継ぎの行があるので、
    前の版の制約は既存の行を確かめない形（NOT VALID）で作り直して再現する。"""
    await db.exec_script("""ALTER TABLE T_LOT_KOUTEI_RIREKI DROP CONSTRAINT CK_T_LOT_KOUTEI_RIREKI_1;
ALTER TABLE T_LOT_KOUTEI_RIREKI ADD CONSTRAINT CK_T_LOT_KOUTEI_RIREKI_1 CHECK (JISHOU_KBN IN ('ARRIVE', 'START', 'COMPLETE', 'REWORK', 'RETURN', 'SKIP', 'CANCEL')) NOT VALID;
DELETE FROM M_CODE WHERE CODE_SHUBETSU = 'JISHOU_KBN' AND CODE = 'HIKITSUGI';""")
    assert "ck_t_lot_koutei_rireki_1:HIKITSUGI" in await upgrade(db)
    assert "ck_t_lot_koutei_rireki_1:HIKITSUGI" not in await upgrade(db)
    assert (await db.query("SELECT count(*)::int AS n FROM M_CODE WHERE CODE_SHUBETSU = 'JISHOU_KBN' "
                           "AND CODE = 'HIKITSUGI'"))[0]["n"] == 1
    await kj.hikitsugi(db, "nakamura", MACHI, await bop_id(db, "FG-111Y"))
    assert (await lot(db, MACHI))["koutei_joutai_kbn"] == "WAIT"
    assert D((await lot(db, MACHI))["genzai_suuryou"]) == 200
