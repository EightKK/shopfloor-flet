"""(zj) 完了の取消と部材ロット（DESIGN_NOTES 215）、部材の必要量の丸め（DESIGN_NOTES 216）。

215 完了の取消は、部材ロットへ数量を戻せるか（出荷済・輸送中・廃棄・別の拠点・統合などで別のロットになった）を先に
    確かめ、戻せなければ止める。後の作業の投入部材として残りを消費されただけなら戻す。消費済から戻すときは消費の前の
    物理状態（工程実績ロットの投入部材の行の MAE_BUTSURI_JOUTAI_KBN）。
216 部材の必要量は数量と同じ小数4桁で四捨五入する。4桁でも 0 の行は不要として済みの扱い（スキャンを求めず完了を止めない）。
"""
from decimal import Decimal as D

import pytest

from genpin.db.base import set_clock
from genpin.services import genpinhyo, idou, koutei_jisseki as kj, lot_henkan
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst, lot

TARGET = "JP1-0004821785"     # メッキ・膜厚選別（G-SM step 30）の開始待ち 480
MATS = ["JP1-0004790301", "JP1-0004790355", "JP1-0004790356", "JP1-0004790461", "JP1-0004790268"]
MAT = "JP1-0004790301"        # PL-MAT-11（0.005/個。480 個で 2.4 を使い、22.6 が残る）
MATS_1 = [m for m in MATS if m != "JP1-0004790356"]   # 1 個なら PL-MAT-14 は 0.6 の 1 本で足りる
TH_TARGET = "TH1-0007100000"  # 組立（AS1）の開始待ち 100（部材 TH-PIN-01 は 2/個）


async def _mekki(db, no=TARGET, rank=None, furyou=None):
    set_clock(jst(27, 8, 30))
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="PL-300-07")
    for m in MATS:
        await kj.buzai_scan(db, "takahashi", j["koutei_jisseki_id"], m)
    set_clock(jst(27, 9))
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], rank_suu=rank or {"A": 300, "B": 170},
                     furyou=furyou or {"MURA": 10})
    return j["koutei_jisseki_id"]


async def _joutai(db, jid):
    return (await db.query("SELECT joutai_kbn FROM T_KOUTEI_JISSEKI WHERE koutei_jisseki_id = $1", [jid]))[0]["joutai_kbn"]


async def _mae(db, jid):
    return {r["genpinhyo_no"]: r["mae_butsuri_joutai_kbn"] for r in await db.query(
        "SELECT l.genpinhyo_no, x.mae_butsuri_joutai_kbn FROM T_KOUTEI_JISSEKI_LOT x JOIN T_LOT l ON l.lot_id = x.lot_id "
        "WHERE x.koutei_jisseki_id = $1 AND x.yakuwari_kbn = 'MATERIAL' AND x.sakujo_flg = 0", [jid])}


# ---------------------------------------------------------------- 215 戻せない部材ロット
async def test_shukka_shita_buzai_wa_torikesenai(db):
    jid = await _mekki(db)
    assert (await _mae(db, jid))[MAT] == "STOCK"      # 投入部材の行にも完了の前の物理状態を残す
    set_clock(jst(27, 10))
    await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                      meisai=[{"genpinhyo_no": MAT}])
    mae = dict(await lot(db, MAT))
    set_clock(jst(27, 11))
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou_torikeshi(db, "nakamura", jid)
    assert e.value.code == "BUZAI_MODOSHI_FUKA"
    assert MAT in e.value.message and "出荷済" in e.value.message
    m = await lot(db, MAT)
    assert (m["butsuri_joutai_kbn"], D(m["genzai_suuryou"])) == ("SHIPPED", D(mae["genzai_suuryou"]))
    assert await _joutai(db, jid) == "DONE"
    assert (await lot(db, TARGET))["butsuri_joutai_kbn"] == "CONSUMED"
    await assert_balances(db)


async def test_idou_shuppatsu_shita_buzai_wa_torikesenai(db):
    jid = await _mekki(db)
    set_clock(jst(27, 10))
    await idou.idou_shuppatsu(db, "ito", MAT, "JP2")
    set_clock(jst(27, 11))
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou_torikeshi(db, "nakamura", jid)
    assert e.value.code == "BUZAI_MODOSHI_FUKA" and "輸送中" in e.value.message
    m = await lot(db, MAT)
    assert (m["butsuri_joutai_kbn"], D(m["genzai_suuryou"])) == ("TRANSIT", D("22.6"))
    assert await _joutai(db, jid) == "DONE"
    await assert_balances(db)


async def test_tougou_shita_buzai_wa_torikesenai(db):
    """残りを統合で別のロットにした部材ロットは、そのロットとしてはもう無いので戻さない。"""
    jid = await _mekki(db)
    set_clock(jst(27, 10))
    sp = await lot_henkan.bunkatsu(db, "nakamura", MAT, [5], "JP1", henkan_riyuu_kbn="OTHER")
    await lot_henkan.tougou(db, "nakamura", [MAT, sp["shin_lots"][0]["genpinhyo_no"]], "JP1", henkan_riyuu_kbn="OTHER")
    assert (await lot(db, MAT))["butsuri_joutai_kbn"] == "CONSUMED"
    set_clock(jst(27, 11))
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou_torikeshi(db, "nakamura", jid)
    assert e.value.code == "BUZAI_MODOSHI_FUKA" and "統合" in e.value.message
    assert await _joutai(db, jid) == "DONE"
    await assert_balances(db)


# ---------------------------------------------------------------- 215 仕掛の部材ロット
async def _th(db):
    th = (await db.query("SELECT seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                         "WHERE i.itm_cd = 'TH-7310' AND b.joutai_kbn = 'APPROVED'"))[0]["seihin_bop_id"]
    pin = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'TH-PIN-01'"))[0]["hinmoku_id"]
    return th, pin


async def _pin(db, qty):
    """部材の品目（TH-PIN-01）の仕掛のロット（最初のステップの待ち）を現品票発行で作る。"""
    th, pin = await _th(db)
    return (await genpinhyo.hakkou(db, "somchai", seihin_bop_id=th, hinmoku_id=pin, suuryou=qty,
                                   kyoten_cd="TH1"))["genpinhyo_no"]


async def _kumitate(db, target, pins, ryouhin, hh):
    """hh 時に着手し、hh 時 30 分に完了する（同じ時刻だと自分の着手を後の作業と見る）。"""
    set_clock(jst(27, hh))
    j = await kj.kaishi(db, "somchai", genpinhyo_no=target, kyoten_cd="TH1", sagyousha_cd="S2001", sagyouku_cd="AS1",
                        souchi_cd="AS-50-01")
    for p in pins:
        await kj.buzai_scan(db, "somchai", j["koutei_jisseki_id"], p)
    set_clock(jst(27, hh, 30))
    await kj.kanryou(db, "somchai", j["koutei_jisseki_id"], ryouhin_suu=ryouhin)
    return j["koutei_jisseki_id"]


async def test_shikake_no_buzai_wo_tsukaikitta_kanryou_no_torikeshi(db):
    set_clock(jst(27, 8))
    wip = await _pin(db, 200)
    jid = await _kumitate(db, TH_TARGET, [wip], 100, 9)
    m = await lot(db, wip)
    assert (m["butsuri_joutai_kbn"], D(m["genzai_suuryou"])) == ("CONSUMED", D(0))
    assert (await _mae(db, jid))[wip] == "WIP"
    set_clock(jst(27, 11))
    await kj.kanryou_torikeshi(db, "somchai", jid)
    m = await lot(db, wip)
    assert (m["butsuri_joutai_kbn"], m["koutei_joutai_kbn"], D(m["genzai_suuryou"])) == ("WIP", "WAIT", D(200))
    sl = await kj.sagyou_list(db, "TH1")
    assert wip in [x["genpinhyo_no"] for x in sl["chakushu_dekiru"]]
    await assert_balances(db)


@pytest.mark.parametrize("saki", ["A", "B"])
async def test_buzai_wo_futatsu_no_sagyou_de_tsukatta_kanryou_no_torikeshi(db, saki):
    """部材ロット P1（160）を作業 A が 100、作業 B が残り 60 を消費（B は P2 から 40）。どちらを先に取り消しても戻る。"""
    set_clock(jst(27, 8))
    sp = await lot_henkan.bunkatsu(db, "somchai", TH_TARGET, [50], "TH1", henkan_riyuu_kbn="OTHER")
    t2 = sp["shin_lots"][0]["genpinhyo_no"]
    p1, p2 = await _pin(db, 160), await _pin(db, 100)
    ja = await _kumitate(db, TH_TARGET, [p1], 50, 9)
    assert D((await lot(db, p1))["genzai_suuryou"]) == 60
    jb = await _kumitate(db, t2, [p1, p2], 50, 10)
    m = await lot(db, p1)
    assert (m["butsuri_joutai_kbn"], D(m["genzai_suuryou"])) == ("CONSUMED", D(0))
    assert D((await lot(db, p2))["genzai_suuryou"]) == 60
    set_clock(jst(27, 11))
    if saki == "A":
        await kj.kanryou_torikeshi(db, "somchai", ja)
        m = await lot(db, p1)
        assert (m["butsuri_joutai_kbn"], m["koutei_joutai_kbn"], D(m["genzai_suuryou"])) == ("WIP", "WAIT", D(100))
        await kj.kanryou_torikeshi(db, "somchai", jb)
    else:
        await kj.kanryou_torikeshi(db, "somchai", jb)
        m = await lot(db, p1)
        assert (m["butsuri_joutai_kbn"], D(m["genzai_suuryou"])) == ("WIP", D(60))
        await kj.kanryou_torikeshi(db, "somchai", ja)
    m, m2 = await lot(db, p1), await lot(db, p2)
    assert (m["butsuri_joutai_kbn"], m["koutei_joutai_kbn"], D(m["genzai_suuryou"])) == ("WIP", "WAIT", D(160))
    assert (m2["butsuri_joutai_kbn"], D(m2["genzai_suuryou"])) == ("WIP", D(100))
    assert await _joutai(db, ja) == "CANCELLED" and await _joutai(db, jb) == "CANCELLED"
    await assert_balances(db)


async def test_ato_de_taishou_to_shite_sagyou_shita_buzai_wa_torikesenai(db):
    """残りを後の工程で対象として作業した（着手した）部材ロットへは戻さない。"""
    set_clock(jst(27, 8))
    sp = await lot_henkan.bunkatsu(db, "somchai", TH_TARGET, [50], "TH1", henkan_riyuu_kbn="OTHER")
    p1 = await _pin(db, 160)
    ja = await _kumitate(db, TH_TARGET, [p1], 50, 9)
    assert sp
    set_clock(jst(27, 10))
    await kj.kaishi(db, "somchai", genpinhyo_no=p1, kyoten_cd="TH1", sagyousha_cd="S2001", sagyouku_cd="AS1",
                    souchi_cd="AS-50-01")
    set_clock(jst(27, 11))
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou_torikeshi(db, "somchai", ja)
    assert e.value.code == "BUZAI_MODOSHI_FUKA" and "後の工程" in e.value.message
    await assert_balances(db)


async def test_mae_no_nai_kako_no_kanryou_wa_zaiko_ni_modosu(db):
    """投入部材の行に完了の前の物理状態が無い（移行前の）完了の取消は、今までどおり在庫に戻す。"""
    set_clock(jst(27, 8))
    wip = await _pin(db, 200)
    jid = await _kumitate(db, TH_TARGET, [wip], 100, 9)
    await db.execute("UPDATE T_KOUTEI_JISSEKI_LOT SET mae_butsuri_joutai_kbn = NULL WHERE koutei_jisseki_id = $1 "
                     "AND yakuwari_kbn = 'MATERIAL'", [jid])
    set_clock(jst(27, 11))
    await kj.kanryou_torikeshi(db, "somchai", jid)
    m = await lot(db, wip)
    assert (m["butsuri_joutai_kbn"], D(m["genzai_suuryou"])) == ("STOCK", D(200))
    await assert_balances(db)


# ---------------------------------------------------------------- 216 必要量の丸め
async def _ikko(db):
    set_clock(jst(27, 9))
    sp = await lot_henkan.bunkatsu(db, "nakamura", TARGET, [1], "JP1", henkan_riyuu_kbn="OTHER")
    small = sp["shin_lots"][0]["genpinhyo_no"]
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=small, kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="PL-300-07")
    return small, j["koutei_jisseki_id"]


async def test_ikko_no_lot_de_mekki_wo_kanryou_dekiru(db):
    small, jid = await _ikko(db)
    y = await kj.lot_yomikomi(db, small, "JP1")
    hit = {b["itm_cd"]: b["hitsuyou"] for b in y["buzai"]}
    assert (hit["PL-MAT-11"], hit["PL-MAT-14"], hit["PL-MAT-20"], hit["PL-MAT-31"]) == (D("0.005"), D("0.002"), D("0.001"), D("0.01"))
    assert all(b["joutai"] == "MI" and not b["fuyou"] for b in y["buzai"])
    assert y["buzai_nokori_tensuu"] == len(y["buzai"])
    mae = {m: D((await lot(db, m))["genzai_suuryou"]) for m in MATS_1}
    used = {}
    for m in MATS_1:
        r = await kj.buzai_scan(db, "takahashi", jid, m)
        used[m] = r["suuryou"]
        assert r["status"] == "OK" and r["message"] is None
    assert r["nokori_tensuu"] == 0
    await kj.kanryou(db, "takahashi", jid, rank_suu={"A": 1})
    for m in MATS_1:
        assert D((await lot(db, m))["genzai_suuryou"]) == mae[m] - used[m]
    assert sorted(used.values()) == sorted(hit.values())
    await assert_balances(db)


async def test_yonketa_demo_zero_no_gyou_wa_fuyou(db):
    small, jid = await _ikko(db)
    j = (await db.query("SELECT bop_shiyou_kasho_id, koutei_group_step_id FROM T_KOUTEI_JISSEKI "
                        "WHERE koutei_jisseki_id = $1", [jid]))[0]
    mat20 = (await lot(db, "JP1-0004790461"))["hinmoku_id"]
    # 構成数量を直接小さくする（1 個 × 0.00001 → 4桁で 0）
    await db.execute("UPDATE M_BOP_HINMOKU_WARIATE SET kousei_suuryou = 0.00001 WHERE bop_shiyou_kasho_id = $1 "
                     "AND koutei_group_step_id = $2 AND hinmoku_id = $3",
                     [j["bop_shiyou_kasho_id"], j["koutei_group_step_id"], mat20])
    y = await kj.lot_yomikomi(db, small, "JP1")
    row = next(b for b in y["buzai"] if b["hinmoku_id"] == mat20)
    assert (row["hitsuyou"], row["fuyou"], row["joutai"]) == (D(0), True, "SUMI")
    assert y["buzai_nokori_tensuu"] == len(y["buzai"]) - 1
    with pytest.raises(GyoumuError) as e:
        await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790461")
    assert e.value.code == "BUZAI_FUYOU"
    before = D((await lot(db, "JP1-0004790461"))["genzai_suuryou"])
    for m in MATS_1:
        if m != "JP1-0004790461":
            await kj.buzai_scan(db, "takahashi", jid, m)
    await kj.kanryou(db, "takahashi", jid, rank_suu={"A": 1})
    assert D((await lot(db, "JP1-0004790461"))["genzai_suuryou"]) == before
    assert await _joutai(db, jid) == "DONE"
    await assert_balances(db)
