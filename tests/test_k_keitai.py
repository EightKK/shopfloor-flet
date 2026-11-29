"""(k) 形態の変化：工程で単位が変わる（単位換算マスタ）、同じ品目のロットを一緒に加工する、グループ内の分岐の絞り込み。"""
from decimal import Decimal as D

import pytest

from genpin.services import _common, hinshitsu as hs, koutei_jisseki as kj
from genpin.services.errors import GyoumuError
from conftest import assert_balances, lot, step_id

HOOP = "JP1-0004790901"     # リードフレーム（フープ）3 本。打抜きで個片（1 フープ ＝ 5000 個）
MATS = ["JP1-0004790301", "JP1-0004790355", "JP1-0004790356", "JP1-0004790461", "JP1-0004790268"]


async def _kansan_off(db, itm_cd):
    await db.execute("UPDATE M_HINMOKU_TANI_KANSAN SET sakujo_flg = 1 WHERE hinmoku_id = "
                     "(SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = $1)", [itm_cd])


async def test_tani_ga_kawaru_kanryou(db):
    y = await kj.lot_yomikomi(db, HOOP, "JP1")
    sc = y["shinchoku"]
    assert (sc["tounyuu"], sc["tani"], sc["tounyuu_moto"], sc["moto_tani"], sc["keisuu"]) == \
        (D(15000), "個", D(3), "フープ", D(5000))
    assert y["kansan_error"] is None and y["joutai"] == "KAISHI_MACHI"
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=HOOP, kyoten_cd="JP1", sagyousha_cd="S1001")
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=15000, furyou={"HENKEI": 1})
    assert e.value.code == "SUURYOU_CHOUKA"
    r = await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=14980, furyou={"HENKEI": 20})
    assert (r["kekka"]["tounyuu"], r["kekka"]["tani"], r["kekka"]["tounyuu_moto"]) == (D(15000), "個", D(3))
    good, ng = r["lots"]
    assert (good["itm_cd"], good["suuryou"], ng["itm_cd"], ng["suuryou"]) == ("LF-PC", D(14980), "LF-PC", D(20))
    g = await lot(db, good["genpinhyo_no"])
    assert (g["tani"], g["genzai_suuryou"]) == ("個", D(14980))
    h = await lot(db, HOOP)
    assert (h["genzai_suuryou"], h["butsuri_joutai_kbn"]) == (D(0), "CONSUMED")
    await assert_balances(db)
    # 取消で元に戻る
    await kj.kanryou_torikeshi(db, "nakamura", j["koutei_jisseki_id"])
    h = await lot(db, HOOP)
    assert (h["genzai_suuryou"], h["koutei_joutai_kbn"]) == (D(3), "WAIT")
    await assert_balances(db)


async def test_kansan_nashi_and_gyaku(db):
    await _kansan_off(db, "LF-PC")
    y = await kj.lot_yomikomi(db, HOOP, "JP1")
    assert y["kansan_error"]["code"] == "TANI_KANSAN_NASHI"
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=HOOP, kyoten_cd="JP1", sagyousha_cd="S1001")
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=3)
    assert e.value.code == "TANI_KANSAN_NASHI" and "フープ" in e.value.message
    # 投入側に「産出側の単位」の換算があれば逆数を使う（1 個 ＝ 0.0002 フープ → 1 フープ ＝ 5000 個）
    hoop = (await db.query("SELECT hinmoku_id, houjin_id FROM M_HINMOKU WHERE itm_cd = 'LF-HOOP'"))[0]
    await db.execute("INSERT INTO M_HINMOKU_TANI_KANSAN (houjin_id, hinmoku_id, tani, kansan_keisuu) VALUES ($1, $2, '個', 0.0002)",
                     [hoop["houjin_id"], hoop["hinmoku_id"]])
    pc = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'LF-PC'"))[0]["hinmoku_id"]
    assert await _common.kansan_keisuu(db, hoop["hinmoku_id"], "フープ", pc, "個") == D(5000)
    r = await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=15000)
    assert r["lots"][0]["suuryou"] == D(15000)
    await assert_balances(db)


async def _to_mekki(db, no):
    """前処理まで済ませて、メッキ・膜厚選別（選別＝品目が変わる）の待ちにする。"""
    l = await lot(db, no)
    while l["genzai_koutei_group_step_id"] != await step_id(db, "G-SM", 30):
        j = await kj.kaishi(db, "takahashi", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1001",
                            souchi_cd="CL-120-01" if l["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 10) else None)
        await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=l["genzai_suuryou"])
        l = await lot(db, no)


async def test_issho_ni_kakou(db):
    a, b = "JP1-0004821802", "JP1-0004821814"
    await _to_mekki(db, a)
    await _to_mekki(db, b)
    qa, qb = (await lot(db, a))["genzai_suuryou"], (await lot(db, b))["genzai_suuryou"]
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=a, kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="PL-300-07")
    jid = j["koutei_jisseki_id"]
    y = await kj.lot_yomikomi(db, a, "JP1")
    assert y["taishou_tsuika_dekiru"] and [t["genpinhyo_no"] for t in y["taishou"]] == [a]
    with pytest.raises(GyoumuError) as e:                       # 部材は対象にできない（画面は部材として読む）
        await kj.taishou_kakunin(db, jid, MATS[0])
    assert e.value.code == "TAISHOU_HINMOKU_CHIGAI"
    with pytest.raises(GyoumuError) as e:                       # 別のステップで待っているロット
        await kj.taishou_kakunin(db, jid, "JP1-0004821810")
    assert e.value.code == "KOUTEI_MIKANRYOU"
    with pytest.raises(GyoumuError) as e:                       # 製品BOP が違う（FG-7310-A 用のロット）
        await kj.taishou_kakunin(db, jid, "JP1-0004821817")
    assert e.value.code == "TAISHOU_TSUIKA_FUKA" and "製品BOP" in e.value.message
    with pytest.raises(GyoumuError) as e:                       # リワーク中（復帰先あり）のロットは混ぜない
        await kj.taishou_kakunin(db, jid, "JP1-0004821779")
    assert e.value.code == "TAISHOU_TSUIKA_FUKA"
    assert b in [x["genpinhyo_no"] for x in await kj.taishou_kouho(db, jid)]
    assert (await kj.taishou_kakunin(db, jid, b))["lot"]["genpinhyo_no"] == b
    r = await kj.taishou_tsuika(db, "takahashi", jid, b)
    assert r["tounyuu"] == qa + qb and [t["genpinhyo_no"] for t in r["taishou"]] == [a, b]
    with pytest.raises(GyoumuError) as e:
        await kj.taishou_tsuika(db, "takahashi", jid, b)
    assert e.value.code == "TAISHOU_TSUIKA_ZUMI"
    assert (await lot(db, b))["koutei_joutai_kbn"] == "RUN"
    yb = await kj.lot_yomikomi(db, b, "JP1")                   # 2本目を読んでも同じ作業が出る
    assert yb["joutai"] == "SAGYOU_CHUU" and yb["jisseki"]["koutei_jisseki_id"] == jid
    assert yb["shinchoku"]["tounyuu"] == qa + qb
    for m in MATS:
        await kj.buzai_scan(db, "takahashi", jid, m)
    y = await kj.lot_yomikomi(db, a, "JP1")
    assert y["buzai_nokori_tensuu"] == 0                        # 部材の必要量は合計の数量で計算
    total = qa + qb
    k = await kj.kanryou(db, "takahashi", jid, rank_suu={"A": total - 100, "B": 90}, furyou={"MURA": 10})
    assert k["kekka"]["taishou"] == [a, b]
    for no in (a, b):
        l = await lot(db, no)
        assert (l["genzai_suuryou"], l["butsuri_joutai_kbn"]) == (D(0), "CONSUMED")
    h = await db.query("""SELECT l.genpinhyo_no FROM T_LOT_HENKAN_NYUURYOKU i JOIN T_LOT l ON l.lot_id = i.lot_id
                           JOIN T_LOT_HENKAN h ON h.lot_henkan_id = i.lot_henkan_id
                          WHERE h.koutei_jisseki_id = $1 AND l.genpinhyo_no IN ($2, $3)""", [jid, a, b])
    assert {x["genpinhyo_no"] for x in h} == {a, b}
    await assert_balances(db)
    assert jid in [x["koutei_jisseki_id"] for x in await hs.kanryou_ichiran(db, b)]
    # 完了の取消で両方とも戻る
    await kj.kanryou_torikeshi(db, "nakamura", jid)
    for no, q in ((a, qa), (b, qb)):
        l = await lot(db, no)
        assert (l["genzai_suuryou"], l["koutei_joutai_kbn"], l["butsuri_joutai_kbn"]) == (q, "WAIT", "WIP")
    await assert_balances(db)


async def test_issho_ni_kakou_torikeshi_and_fuka(db):
    a, b = "JP1-0004821802", "JP1-0004821814"
    await _to_mekki(db, b)
    # 品目が変わらない工程（前処理）では追加できない
    j0 = await kj.kaishi(db, "takahashi", genpinhyo_no=a, kyoten_cd="JP1", sagyousha_cd="S1001")
    with pytest.raises(GyoumuError) as e:
        await kj.taishou_kakunin(db, j0["koutei_jisseki_id"], "JP1-0004821810")
    assert e.value.code == "TAISHOU_TSUIKA_FUKA"
    await kj.chakushu_torikeshi(db, "takahashi", j0["koutei_jisseki_id"])
    await _to_mekki(db, a)
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=a, kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="PL-300-07")
    await kj.taishou_tsuika(db, "takahashi", j["koutei_jisseki_id"], b)
    await kj.chakushu_torikeshi(db, "takahashi", j["koutei_jisseki_id"])   # 着手の取消で両方とも待ちへ
    assert [(await lot(db, no))["koutei_joutai_kbn"] for no in (a, b)] == ["WAIT", "WAIT"]


async def test_group_bunki_shibori(db):
    """グループ内の分岐（BRANCH）も、遷移先の投入品目にロットの品目が無ければ候補にしない。"""
    s10, s30 = await step_id(db, "G-SM", 10), await step_id(db, "G-SM", 30)
    g = (await db.query("SELECT koutei_group_id FROM M_KOUTEI_GROUP WHERE koutei_group_cd = 'G-SM'"))[0]["koutei_group_id"]
    await db.execute("INSERT INTO M_KOUTEI_GROUP_SENI (koutei_group_id, seni_moto_koutei_group_step_id, "
                     "seni_saki_koutei_group_step_id, seni_shubetsu_kbn) VALUES ($1, $2, $3, 'BRANCH')", [g, s10, s30])
    l = await lot(db, "JP1-0004821810")
    k = await _common.ikisaki_kouho(db, l["hinmoku_id"], l["genzai_bop_shiyou_kasho_id"], s10, l["shozai_kyoten_id"])
    assert [(c["step_no"], c["seni_shubetsu_kbn"]) for c in k] == [(20, "NORMAL"), (30, "BRANCH")]
    await db.execute("UPDATE M_BOP_HINMOKU_WARIATE SET sakujo_flg = 1 WHERE koutei_group_step_id = $1 "
                     "AND tounyuu_sanshutsu_kbn = 'IN' AND hinmoku_id = $2", [s30, l["hinmoku_id"]])
    k = await _common.ikisaki_kouho(db, l["hinmoku_id"], l["genzai_bop_shiyou_kasho_id"], s10, l["shozai_kyoten_id"])
    assert [(c["step_no"], c["seni_shubetsu_kbn"]) for c in k] == [(20, "NORMAL")]
