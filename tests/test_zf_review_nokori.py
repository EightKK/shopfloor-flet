"""(zf) 設計レビューで残った不具合の候補の確認と修正（DESIGN_NOTES 197〜）。

197 統合の混載規則に用途を足し、リワーク中のロットは統合しない（戻り先・復帰先と処置決定の不適合を失わないため）。
198 完了の取消は、この完了で作ったロット（と完了の後に対象ロットへ起票した不適合）の処置が決まっていれば止める。
    処置前（起票だけ）の不良ロットは今までどおり取り消し、その不適合は論理削除・保留は解除する。
199 受注の金額の合計は単価の無い行を除いた合計で、除いた行の数（tanka_nashi_suu）を返し、画面に出す。
200 受注の取込で引き当てるときは、取り込んだ受注の行を納期の早い順（受注日・受注番号・行番号）に引き当てる。
"""
from decimal import Decimal as D

import pytest

from genpin.db.base import set_clock
from genpin.services import hinshitsu as hs, juchu, koutei_jisseki as kj, lot_henkan, torikomi
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst, lot

NO = "JP1-0004821802"
NG_NO = "JP1-0004821803"      # 前処理の完了で切り出す不良ロット
SAME = "JP1-0004821808"       # 前処理の待ち（統合の相手。リワークした NG_NO と同じ位置）


async def _maeshori(db) -> int:
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=NO, kyoten_cd="JP1", sagyousha_cd="S1001")
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=496, furyou={"DAKON": 3, "IBUTSU": 1})
    return j["koutei_jisseki_id"]


async def _futekigou(db, no, *, sakujo=False):
    return await db.query("SELECT f.* FROM T_FUTEKIGOU f JOIN T_LOT l ON l.lot_id = f.lot_id WHERE l.genpinhyo_no = $1 "
                          "AND f.sakujo_flg = $2 ORDER BY f.futekigou_id", [no, 1 if sakujo else 0])


# ---------------------------------------------------------------------------
# 197 統合：用途・リワーク中
# ---------------------------------------------------------------------------
async def test_tougou_youto_chigai(db):
    """用途の違うロットは統合できない（統合の前の確かめでも同じ）。同じ用途なら新しいロットが受け継ぐ。"""
    await db.execute("UPDATE T_LOT SET youto_kbn = 'SAMPLE' WHERE genpinhyo_no = $1", [SAME])
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.tougou(db, "nakamura", [NO, SAME], "JP1", henkan_riyuu_kbn="SHIP_UNIT")
    assert e.value.code == "KONSAI_FUKA" and "用途" in e.value.message
    k = await lot_henkan.tougou_kenshou(db, [NO, SAME], "JP1")
    assert not k["ok"] and k["lots"][1]["error"]["code"] == "KONSAI_FUKA" and "用途" in k["lots"][1]["error"]["message"]
    await db.execute("UPDATE T_LOT SET youto_kbn = 'SAMPLE' WHERE genpinhyo_no = $1", [NO])
    r = await lot_henkan.tougou(db, "nakamura", [NO, SAME], "JP1", henkan_riyuu_kbn="SHIP_UNIT")
    assert (await lot(db, r["shin_lot"]["genpinhyo_no"]))["youto_kbn"] == "SAMPLE"
    await assert_balances(db)


async def test_tougou_rework_chuu(db):
    """リワーク中のロット（戻り先・復帰先あり）は、ほかのロットと統合できず、分割もできない（DESIGN_NOTES 197・206）。"""
    await _maeshori(db)
    await hs.shochi_kettei(db, "yamada", NG_NO, "REWORK")
    n, s = await lot(db, NG_NO), await lot(db, SAME)
    assert n["fukkisaki_koutei_group_step_id"] and n["genzai_koutei_group_step_id"] == s["genzai_koutei_group_step_id"]
    for nos in ([NG_NO, SAME], [SAME, NG_NO]):
        with pytest.raises(GyoumuError) as e:
            await lot_henkan.tougou(db, "nakamura", nos, "JP1", henkan_riyuu_kbn="SHIP_UNIT")
        assert e.value.code == "KONSAI_FUKA" and "リワーク中" in e.value.message
        k = await lot_henkan.tougou_kenshou(db, nos, "JP1")
        assert not k["ok"] and k["lots"][nos.index(NG_NO)]["error"]["code"] == "KONSAI_FUKA"
    with pytest.raises(GyoumuError) as e:   # 分けることもできない（DESIGN_NOTES 206）
        await lot_henkan.bunkatsu(db, "nakamura", NG_NO, [2], "JP1", henkan_riyuu_kbn="OTHER")
    assert e.value.code == "REWORK_CHUU"
    n = await lot(db, NG_NO)
    assert (n["butsuri_joutai_kbn"], n["fukkisaki_koutei_group_step_id"] is not None) == ("WIP", True)
    assert [(x["shochi_kbn"], x["joutai_kbn"]) for x in await _futekigou(db, NG_NO)] == [("REWORK", "DECIDED")]
    await assert_balances(db)


# ---------------------------------------------------------------------------
# 198 完了の取消と不良ロットの処置
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("shochi", ["CONCESSION", "REWORK", "SCRAP"])
async def test_kanryou_torikeshi_shochi_zumi(db, shochi):
    jid = await _maeshori(db)
    r = await hs.shochi_kettei(db, "yamada", NG_NO, shochi)
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert e.value.code == "KANRYOU_TORIKESHI_SHOCHI_ZUMI"
    assert NG_NO in e.value.message and r["futekigou_no"] in e.value.message
    assert (await lot(db, NG_NO))["sakujo_flg"] == 0
    assert (await kj._jisseki(db, jid))["joutai_kbn"] == "DONE"
    await assert_balances(db)


async def test_kanryou_torikeshi_taishou_shochi_zumi(db):
    """完了の後に対象ロット（品目が変わらない工程では良品のまま進むロット）を廃棄したら、完了は取り消せない。"""
    jid = await _maeshori(db)
    r = await hs.shochi_kettei(db, "yamada", NO, "SCRAP")
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert e.value.code == "KANRYOU_TORIKESHI_SHOCHI_ZUMI" and NO in e.value.message and r["futekigou_no"] in e.value.message


async def test_kanryou_torikeshi_mi_shochi(db):
    """起票だけ（処置前）の不良ロットがある完了は取り消せる。不適合は論理削除、保留は解除し、要処置の一覧に残らない。"""
    jid = await _maeshori(db)
    f = await hs.futekigou_kihyou(db, "yamada", NG_NO)
    assert (await lot(db, NG_NO))["horyuu_flg"] == 1
    r = await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert r["mukou_lots"] == [NG_NO]
    assert await _futekigou(db, NG_NO) == []
    assert [x["futekigou_no"] for x in await _futekigou(db, NG_NO, sakujo=True)] == [f["futekigou_no"]]
    h = await db.query("SELECT h.kaijo_nichiji FROM T_LOT_HORYUU h JOIN T_LOT l ON l.lot_id = h.lot_id "
                       "WHERE l.genpinhyo_no = $1 AND h.sakujo_flg = 0", [NG_NO])
    assert h and all(x["kaijo_nichiji"] is not None for x in h)
    assert NG_NO not in {x["genpinhyo_no"] for x in await hs.youshochi_ichiran(db)}
    t = await lot(db, NO)
    assert (t["koutei_joutai_kbn"], t["genzai_suuryou"]) == ("WAIT", D(500))
    await assert_balances(db)


# ---------------------------------------------------------------------------
# 199 受注の金額：単価の無い行
# ---------------------------------------------------------------------------
async def test_juchu_kingaku_tanka_nashi(db):
    set_clock(jst(27, 12))
    try:
        hid = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'FG-9100' AND houjin_id = 1"))[0]["hinmoku_id"]
        r = await juchu.juchu_touroku(db, "watanabe", kyoten_cd="JP1", juchusaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                                      kokyaku_chuumon_no="PO-ZF-1",
                                      meisai=[{"hinmoku_id": hid, "suuryou": 3, "nouki_bi": "2026-12-09", "tanka": "500"},
                                              {"hinmoku_id": hid, "suuryou": 2, "nouki_bi": "2026-12-09", "tanka_nashi": True}])
        assert [m["kingaku"] for m in r["meisai"]] == [D(1500), None]
        assert (r["kingaku"], r["tanka_nashi_suu"]) == (D(1500), 1)
        ichi = {x["juchu_no"]: x for x in await juchu.juchu_ichiran(db)}
        assert (ichi[r["juchu_no"]]["kingaku"], ichi[r["juchu_no"]]["tanka_nashi_suu"]) == (D(1500), 1)
        # 単価を入れれば 0、取消した行は数えない
        r2 = (await juchu.meisai_henkou(db, "watanabe", r["juchu_no"], 2, tanka="400"))["shousai"]
        assert (r2["kingaku"], r2["tanka_nashi_suu"]) == (D(2300), 0)
        await juchu.meisai_henkou(db, "watanabe", r["juchu_no"], 2, tanka=None)
        await juchu.meisai_torikeshi(db, "watanabe", r["juchu_no"], 2)
        s = await juchu.juchu_shousai(db, r["juchu_no"])
        assert (s["kingaku"], s["tanka_nashi_suu"]) == (D(1500), 0)
        # サンプルの受注はすべて単価あり
        assert all(x["tanka_nashi_suu"] == 0 for x in ichi.values() if x["juchu_no"] != r["juchu_no"])
    finally:
        set_clock(None)


# ---------------------------------------------------------------------------
# 200 受注の取込の引当は納期の早い順
# ---------------------------------------------------------------------------
async def test_torikomi_hikiate_nouki_jun(db):
    """ファイルでは納期の遅い受注が先でも、取込の引当は納期の早い受注から（FG-7310-A の空きは 1780 の 40）。"""
    set_clock(jst(27, 12))
    try:
        head = "顧客注文番号,受注先区分,取引先コード,相手法人コード,出荷拠点,受注日,品目コード,SUB1,数量,納期,販売単価,備考\n"
        body = ("PO-ZF-LATE,顧客,T-CUST01,,JP1,,FG-7310-A,,40,2026-12-20,,\n"
                "PO-ZF-EARLY,顧客,T-CUST01,,JP1,,FG-7310-A,,30,2026-12-18,,\n"
                "PO-ZF-EARLY,顧客,T-CUST01,,JP1,,FG-7310-A,,10,2026-12-10,,\n")
        r = await torikomi.juchu_torikomi(db, "watanabe", "j.csv", (head + body).encode("utf-8"), hikiate=True)
        no = {x["kokyaku_chuumon_no"]: x["juchu_no"] for x in r["juchu"]}
        early = await juchu.juchu_shousai(db, no["PO-ZF-EARLY"])
        late = await juchu.juchu_shousai(db, no["PO-ZF-LATE"])
        assert [m["hikiate_suu"] for m in early["meisai"]] == [D(30), D(10)]
        assert [m["hikiate_suu"] for m in late["meisai"]] == [D(0)]
        # 取込の中の引当は最初の引当なので、処理名は「再引当」ではなく JUCHU.HIKIATE（DESIGN_NOTES 214）
        shori = await db.query("""SELECT DISTINCT h.touroku_shori FROM T_JUCHU_HIKIATE h
                                    JOIN T_JUCHU_MEISAI m ON m.juchu_meisai_id = h.juchu_meisai_id
                                    JOIN T_JUCHU j ON j.juchu_id = m.juchu_id WHERE j.juchu_no = $1""", [no["PO-ZF-EARLY"]])
        assert [x["touroku_shori"] for x in shori] == ["JUCHU.HIKIATE"]
        # 引当なしの取込は今までどおり引き当てない
        r = await torikomi.juchu_torikomi(db, "watanabe", "j.csv",
                                          (head + "PO-ZF-NONE,顧客,T-CUST01,,JP1,,FG-9100,,1,2026-12-10,,\n").encode())
        assert (await juchu.juchu_shousai(db, r["juchu"][0]["juchu_no"]))["meisai"][0]["hikiate_suu"] == D(0)
    finally:
        set_clock(None)
