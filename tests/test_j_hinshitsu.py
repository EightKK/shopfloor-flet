"""(j) 品質の後処理：要処置の一覧、不適合の起票、処置（特別採用・廃棄・リワーク）、保留の解除、検査記録、完了の取消の対象一覧。"""
from decimal import Decimal as D

import pytest

from genpin.services import hinshitsu as hs, koutei_jisseki as kj
from genpin.services.errors import GyoumuError
from conftest import assert_balances, lot, step_id

NO = "JP1-0004821802"
NG_NO = "JP1-0004821803"   # 前処理の完了で切り出す不良ロット（DESIGN_NOTES 33）


async def _maeshori(db):
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=NO, kyoten_cd="JP1", sagyousha_cd="S1001")
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=496, furyou={"DAKON": 3, "IBUTSU": 1})
    return j["koutei_jisseki_id"]


async def _futekigou(db, no):
    return await db.query("SELECT f.* FROM T_FUTEKIGOU f JOIN T_LOT l ON l.lot_id = f.lot_id WHERE l.genpinhyo_no = $1 "
                          "AND f.sakujo_flg = 0 ORDER BY f.futekigou_id", [no])


async def test_youshochi_ichiran_and_kaijo(db):
    rows = {r["genpinhyo_no"]: r for r in await hs.youshochi_ichiran(db)}
    assert rows["JP1-0004821811"]["horyuu"]["bikou"] == "品質の調査"
    assert rows["JP1-0004790470"]["horyuu"]["horyuu_riyuu_kbn"] == "INVEST"
    assert all(r["suuryou"] > 0 for r in rows.values())
    only_jp1 = await hs.youshochi_ichiran(db, kyoten_cd="JP1")
    assert {r["shozai_kyoten_cd"] for r in only_jp1} == {"JP1"}
    # 調査の保留は解除できる
    r = await hs.horyuu_kaijo(db, "yamada", "JP1-0004821811")
    assert r["kaijo_kensuu"] == 1 and r["lot"]["horyuu_flg"] == 0
    assert "JP1-0004821811" not in {x["genpinhyo_no"] for x in await hs.youshochi_ichiran(db)}


async def test_kihyou_blocks_kaijo(db):
    r = await hs.futekigou_kihyou(db, "yamada", "JP1-0004821811")
    assert r["futekigou_no"].startswith("NC-JP1-")
    f = (await _futekigou(db, "JP1-0004821811"))[-1]
    assert (f["joutai_kbn"], f["shochi_kbn"], f["futekigou_suuryou"]) == ("OPEN", None, D(200))
    h = await db.query("SELECT futekigou_id FROM T_LOT_HORYUU h JOIN T_LOT l ON l.lot_id = h.lot_id "
                       "WHERE l.genpinhyo_no = $1 AND h.kaijo_nichiji IS NULL", ["JP1-0004821811"])
    assert [x["futekigou_id"] for x in h] == [f["futekigou_id"]]   # 既存の保留に不適合を結び付ける
    with pytest.raises(GyoumuError) as e:
        await hs.futekigou_kihyou(db, "yamada", "JP1-0004821811")
    assert e.value.code == "FUTEKIGOU_KIHYOU_ZUMI"
    with pytest.raises(GyoumuError) as e:
        await hs.horyuu_kaijo(db, "yamada", "JP1-0004821811")
    assert e.value.code == "HORYUU_KAIJO_FUKA"


async def test_tokubetsu_saiyou_moves_ng_lot_on(db):
    await _maeshori(db)
    n = await lot(db, NG_NO)
    assert (n["hinshitsu_joutai_kbn"], n["koutei_joutai_kbn"]) == ("FAIL", "DONE")
    assert n["shozai_hokan_basho_id"] is not None          # 保留置場
    info = await hs.lot_hinshitsu(db, NG_NO)
    assert info["futekigou"] is None and not info["sagyou_chuu"]
    r = await hs.shochi_kettei(db, "yamada", NG_NO, "CONCESSION")
    assert r["shochi_kbn"] == "CONCESSION" and r["ikisaki"]["step_no"] == 30
    n = await lot(db, NG_NO)
    assert (n["hinshitsu_joutai_kbn"], n["koutei_joutai_kbn"], n["horyuu_flg"]) == ("COND", "WAIT", 0)
    assert n["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 30)
    assert n["shozai_hokan_basho_id"] is None
    f = await _futekigou(db, NG_NO)
    assert [(x["shochi_kbn"], x["joutai_kbn"], x["shouninsha"]) for x in f] == [("CONCESSION", "CLOSED", "yamada")]
    # 条件付きは着手できる（不合格・保留の NG が出ない）
    y = await kj.lot_yomikomi(db, NG_NO, "JP1")
    assert not any(e["code"] in ("FUGOUKAKU", "HORYUU_CHUU") for e in y["errors"])


async def test_haiki_records_scrap_ukeharai(db):
    await _maeshori(db)
    r = await hs.shochi_kettei(db, "yamada", NG_NO, "SCRAP")
    assert r["lot"]["butsuri_joutai_kbn"] == "SCRAPPED" and r["lot"]["suuryou"] == D(0)
    u = await db.query("SELECT u.ukeharai_kbn, u.zougen_suuryou, u.hasseimoto_shubetsu_kbn FROM T_LOT_UKEHARAI u "
                       "JOIN T_LOT l ON l.lot_id = u.lot_id WHERE l.genpinhyo_no = $1 ORDER BY u.lot_ukeharai_id", [NG_NO])
    assert (u[-1]["ukeharai_kbn"], u[-1]["zougen_suuryou"], u[-1]["hasseimoto_shubetsu_kbn"]) == ("SCRAP", D(-4), "FUTEKIGOU")
    assert [x["joutai_kbn"] for x in await _futekigou(db, NG_NO)] == ["CLOSED"]
    assert NG_NO not in {x["genpinhyo_no"] for x in await hs.youshochi_ichiran(db)}
    with pytest.raises(GyoumuError) as e:
        await hs.futekigou_kihyou(db, "yamada", NG_NO)
    assert e.value.code == "LOT_SHOCHI_FUKA"
    await assert_balances(db)


async def test_rework_from_kihyou_then_closes_on_return(db):
    await _maeshori(db)
    await hs.futekigou_kihyou(db, "yamada", NG_NO)
    r = await hs.shochi_kettei(db, "yamada", NG_NO, "REWORK")
    assert r["shochi_kbn"] == "REWORK" and r["modorisaki"]["koutei_mei"]
    n = await lot(db, NG_NO)
    assert (n["hinshitsu_joutai_kbn"], n["koutei_joutai_kbn"], n["horyuu_flg"]) == ("PENDING", "WAIT", 0)
    f = await _futekigou(db, NG_NO)
    assert [(x["shochi_kbn"], x["joutai_kbn"]) for x in f] == [("REWORK", "DECIDED")]   # 起票した不適合を使う
    with pytest.raises(GyoumuError) as e:   # 廃棄（リワークをやめる）だけは選べる（DESIGN_NOTES 206）
        await hs.shochi_kettei(db, "yamada", NG_NO, "CONCESSION")
    assert e.value.code == "FUTEKIGOU_SHOCHI_ZUMI"
    # 戻り先から復帰先まで流すと、不適合は完了になる
    for _ in range(5):
        n = await lot(db, NG_NO)
        if n["fukkisaki_koutei_group_step_id"] is None:
            break
        j = await kj.kaishi(db, "takahashi", genpinhyo_no=NG_NO, kyoten_cd="JP1", sagyousha_cd="S1001")
        await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=n["genzai_suuryou"])
    assert (await lot(db, NG_NO))["fukkisaki_koutei_group_step_id"] is None
    assert [x["joutai_kbn"] for x in await _futekigou(db, NG_NO)] == ["CLOSED"]


async def test_shochi_refused_while_working(db):
    # サンプルの JP1-0004821797 は着手中
    with pytest.raises(GyoumuError) as e:
        await hs.shochi_kettei(db, "yamada", "JP1-0004821797", "SCRAP")
    assert e.value.code == "SAGYOU_CHUU_SHOCHI"
    with pytest.raises(GyoumuError) as e:
        await hs.shochi_kettei(db, "yamada", "JP1-0004821811", "XXX")
    assert e.value.code == "SHOCHI_FUSEI"


async def test_kensa_fail_kihyou_and_hold(db):
    r = await db.query("""SELECT l.genpinhyo_no FROM T_LOT l JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                           WHERE i.itm_cd = 'SEMI-2040' AND i.sub1 = 'A' AND l.genzai_suuryou > 0 AND l.sakujo_flg = 0
                             AND l.butsuri_joutai_kbn IN ('WIP','STOCK') AND l.horyuu_flg = 0
                           ORDER BY l.genpinhyo_no LIMIT 1""")
    no = r[0]["genpinhyo_no"]
    c = await hs.kensa_kikaku_kouho(db, no)
    gaikan = next(s for s in c["kikaku"] if s["koutei_cd"] == "GAIKAN")
    assert [k["hantei_houshiki_kbn"] for k in gaikan["koumoku"]] == ["VISUAL", "VAR"]
    assert hs.koumoku_hantei(gaikan["koumoku"][1], "4.2") == "OK"
    assert hs.koumoku_hantei(gaikan["koumoku"][1], "5.5") == "NG"
    with pytest.raises(GyoumuError) as e:   # 目視の判定が無い
        await hs.kensa_touroku(db, "yamada", no, "GAIKAN", meisai=[{"koumoku_no": 2, "sokuteichi": "4.2"}])
    assert e.value.code == "KENSA_MI_NYUURYOKU"
    ok = await hs.kensa_touroku(db, "yamada", no, "GAIKAN", nukitori_suu=5,
                                meisai=[{"koumoku_no": 1, "hantei_kbn": "OK"}, {"koumoku_no": 2, "sokuteichi": "4.2"}])
    assert (ok["hantei_kbn"], ok["futekigou_no"], ok["lot"]["hinshitsu_joutai_kbn"]) == ("PASS", None, "PASS")
    ng = await hs.kensa_touroku(db, "yamada", no, "GAIKAN", nukitori_suu=5,
                                meisai=[{"koumoku_no": 1, "hantei_kbn": "OK"}, {"koumoku_no": 2, "sokuteichi": "5.5"}])
    assert (ng["hantei_kbn"], ng["ng_koumoku"], ng["lot"]["horyuu_flg"]) == ("FAIL", [2], 1)
    assert ng["futekigou_no"].startswith("NC-")
    f = (await _futekigou(db, no))[-1]
    k = await db.query("SELECT kensa_kekka_id FROM T_KENSA_KEKKA WHERE kensa_kekka_no = $1", [ng["kensa_kekka_no"]])
    assert f["kensa_kekka_id"] == k[0]["kensa_kekka_id"]
    m = await db.query("SELECT hantei_kbn, sokuteichi FROM T_KENSA_KEKKA_MEISAI WHERE kensa_kekka_id = $1 "
                       "ORDER BY kensa_kekka_meisai_id", [k[0]["kensa_kekka_id"]])
    assert [x["hantei_kbn"] for x in m] == ["OK", "NG"]
    assert [x["kensa_kekka_no"] for x in await hs.kensa_rireki(db, no)][:2] == [ng["kensa_kekka_no"], ok["kensa_kekka_no"]]


async def test_kanryou_ichiran_for_torikeshi(db):
    jid = await _maeshori(db)
    a = await hs.kanryou_ichiran(db, NO)
    assert a[0]["koutei_jisseki_id"] == jid and a[0]["sanshutsu"] == [NG_NO] and a[0]["ryouhin_suu"] == D(496)
    b = await hs.kanryou_ichiran(db, NG_NO)          # 産出されたロットからも引ける
    assert [x["koutei_jisseki_id"] for x in b] == [jid] and b[0]["moto_genpinhyo_no"] == NO
    await kj.kanryou_torikeshi(db, "nakamura", jid)
    assert jid not in [x["koutei_jisseki_id"] for x in await hs.kanryou_ichiran(db, NO)]
    await assert_balances(db)


async def test_kouho_for_demo(db):
    k = await hs.kensa_kouho(db, "JP1")
    assert k and all(x["shozai_kyoten_cd"] == "JP1" for x in k)
    assert all(x["itm_cd"] == "SEMI-2040" for x in k)        # 規格があるのは SEMI-2040 A・B（JP1 にあるもの）
    jid = await _maeshori(db)
    t = await hs.torikeshi_kouho(db, "JP1")
    assert t[0]["genpinhyo_no"] == NO and t[0]["kanryou_nichiji"]
