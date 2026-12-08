"""(zd) かんばん（生産指示かんばん。DESIGN_NOTES 190〜195）：仕掛・在庫・補充待ちの数え方（在庫は収容数で切り上げ、不合格・
ほかの拠点・輸送中は数えない）、引継ぎ・出荷・部材の消費・移動で補充待ちが増える、補充待ち 0 では発行できない、
設定どおりの数量でだけ発行できる、版の選び方、在庫切れのアラートと作業リスト、設定の確かめ。"""
import math
from decimal import Decimal as D

import pytest

from genpin.db.base import insert, set_clock
from genpin.services import genpinhyo, idou, kanban, kanri, kengen, koutei_jisseki as kj
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst, lot

K_MID, K_PC, K_Y = 1, 2, 3   # 中間品111（5枚・100）／リードフレーム個片（2枚・5000、フープ1本で発行）／製品111Y（1枚・120）
MACHI = "JP1-0004790911"     # 中間品111 の在庫 200（＝2枚）
Y_DONE = "JP1-0004790930"    # 製品111Y の在庫 118（＝1枚）


async def _bop(db, itm_cd, han=1):
    return (await db.query("SELECT b.seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                           "WHERE i.itm_cd = $1 AND b.han = $2", [itm_cd, han]))[0]["seihin_bop_id"]


async def _hin(db, itm_cd):
    return (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = $1 AND sub1 = '' AND houjin_id = 1",
                           [itm_cd]))[0]["hinmoku_id"]


async def _k(db, kanban_id):
    r = await kanban.shousai(db, kanban_id)
    return r["shikakari_maisuu"], r["zaiko_maisuu"], r["hojuu_machi"], r["zaiko_kire"]


async def _hakkou(db, kanban_id=K_MID, suuryou=100, **kw):
    return await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=kw.pop("bop", None) or await _bop(db, "MID-111"),
                                  hinmoku_id=kw.pop("hinmoku_id", None) or await _hin(db, "MID-111"), suuryou=suuryou,
                                  kyoten_cd=kw.pop("kyoten_cd", "JP1"), kanban_id=kanban_id, **kw)


async def test_sample(db):
    """サンプル：個片は在庫切れ（仕掛1・補充待ち1）、中間品111 は仕掛1・在庫2・補充待ち2、製品111Y は満杯。"""
    set_clock(jst(27, 12))
    li = await kanban.ichiran(db)
    assert [(x["kanban_id"], x["itm_cd"], x["maisuu"], x["shikakari_maisuu"], x["zaiko_maisuu"], x["hojuu_machi"], x["zaiko_kire"])
            for x in li] == [(K_PC, "LF-PC", 2, 1, 0, 1, True), (K_MID, "MID-111", 5, 1, 2, 2, False),
                             (K_Y, "FG-111Y", 1, 0, 1, 0, False)]
    pc = next(x for x in li if x["kanban_id"] == K_PC)
    assert (pc["hakkou_hinmoku"]["itm_cd"], pc["hakkou_suuryou"], pc["hakkou_tani"], pc["hakkou_dekinai"]) == \
        ("LF-HOOP", D(1), "フープ", None)
    s = await kanban.shousai(db, K_MID)
    # 111X に引き継いだ 4790912 は中間品111 の製品BOP ではないので数えない
    assert [(x["genpinhyo_no"], x["kubun"]) for x in s["lots"]] == [("JP1-0004790914", "SHIKAKARI"), (MACHI, "ZAIKO")]
    assert await kanban.hojuu_machi_maisuu(db, kyoten_cd="JP1") == 3
    assert await kanban.hojuu_machi_maisuu(db, kyoten_cd="JP2") == 0
    assert [x["kanban_id"] for x in await kanban.ichiran(db, houjin_cd="B")] == []


async def test_kirage_to_fugoukaku(db):
    """在庫の枚数＝在庫の数量の合計 ÷ 収容数の切り上げ。不合格・使用期限切れの在庫は数えない。"""
    set_clock(jst(27, 12))
    await kanban.henkou(db, "nakamura", K_MID, shuuyou_suu=150)
    assert await _k(db, K_MID) == (1, 2, 2, False)            # 200 ÷ 150 → 2 枚
    await kanban.henkou(db, "nakamura", K_MID, shuuyou_suu=300)
    assert await _k(db, K_MID) == (1, 1, 3, False)            # 200 ÷ 300 → 1 枚
    await kanban.henkou(db, "nakamura", K_MID, shuuyou_suu=100)
    await db.execute("UPDATE T_LOT SET hinshitsu_joutai_kbn = 'FAIL' WHERE genpinhyo_no = $1", [MACHI])
    assert await _k(db, K_MID) == (1, 0, 4, True)
    # 使用期限の切れた在庫も数えない（拠点の今日で判定。期限の当日は使える。DESIGN_NOTES 172）
    await db.execute("UPDATE T_LOT SET hinshitsu_joutai_kbn = 'PASS', shiyou_kigen_bi = '2026-11-26' WHERE genpinhyo_no = $1",
                     [MACHI])
    assert await _k(db, K_MID) == (1, 0, 4, True)
    s = (await kj.sagyou_list(db, "JP1"))["chakushu_dekiru"]
    assert "JP1-0004790914" in [x["genpinhyo_no"] for x in s if x["zaiko_kire"]]
    await db.execute("UPDATE T_LOT SET shiyou_kigen_bi = '2026-11-27' WHERE genpinhyo_no = $1", [MACHI])
    assert await _k(db, K_MID) == (1, 2, 2, False)
    # 枚数を減らして仕掛＋在庫より少なくしても、補充待ちは 0（負にしない）
    await db.execute("UPDATE T_LOT SET hinshitsu_joutai_kbn = 'PASS' WHERE genpinhyo_no = $1", [MACHI])
    await kanban.henkou(db, "nakamura", K_MID, maisuu=2)
    assert await _k(db, K_MID) == (1, 2, 0, False)


async def test_hikitsugi_de_hojuu_machi(db):
    """在庫を次の製品に引き継ぐと在庫が減り、補充待ちが増える（引き継いだロットは別の製品の仕掛）。取消で戻る。"""
    set_clock(jst(27, 12))
    await kj.hikitsugi(db, "nakamura", MACHI, await _bop(db, "FG-111Y"))
    assert await _k(db, K_MID) == (1, 0, 4, True)
    assert await _k(db, K_Y) == (1, 1, 0, False)              # 111Y の仕掛として数える（枚数 1 を超えても補充待ちは 0）
    await kj.hikitsugi_torikeshi(db, "nakamura", MACHI)
    assert await _k(db, K_MID) == (1, 2, 2, False)


async def test_shukka_de_hojuu_machi(db):
    """出荷で在庫が減る：残りが収容数未満でも 1 枚（切り上げ）。全部出すと在庫切れ。"""
    set_clock(jst(27, 12))
    await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                      meisai=[{"genpinhyo_no": Y_DONE, "suuryou": 100}])
    assert await _k(db, K_Y) == (0, 1, 0, False)              # 18 個 → 1 枚
    await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                      meisai=[{"genpinhyo_no": Y_DONE}])
    assert await _k(db, K_Y) == (0, 0, 1, True)
    await assert_balances(db)


async def test_idou_de_hojuu_machi(db):
    """ほかの拠点へ移動すると、輸送中も着いた後もこの拠点の在庫に数えない。"""
    set_clock(jst(27, 12))
    mv = await idou.idou_shuppatsu(db, "ito", MACHI, "JP2")
    assert await _k(db, K_MID) == (1, 0, 4, True)
    await idou.idou_touchaku(db, "ito", mv["idou_denpyou_no"])
    assert (await lot(db, MACHI))["kyoten_cd"] == "JP2"
    assert await _k(db, K_MID) == (1, 0, 4, True)
    await assert_balances(db)


async def test_buzai_shouhi_de_hojuu_machi(db):
    """部材として消費すると在庫が減る（数え方は品目と拠点だけで見る。購入品には製品BOP が無く設定できないので、表に直接入れる）。"""
    set_clock(jst(27, 12))
    m = await lot(db, "JP1-0004790301")
    houjin = (await db.query("SELECT houjin_id FROM M_HINMOKU WHERE hinmoku_id = $1", [m["hinmoku_id"]]))[0]["houjin_id"]
    kid = await insert(db, "M_KANBAN", {"houjin_id": houjin, "kyoten_id": m["shozai_kyoten_id"],
                                        "hinmoku_id": m["hinmoku_id"], "maisuu": 100, "shuuyou_suu": 1,
                                        "hakkou_suuryou": 1}, "test", "TEST")
    b = await kanban.shousai(db, kid)
    q = b["zaiko_suuryou"]                                    # この拠点のこの品目の在庫の合計（4790301 を含む）
    assert (b["zaiko_maisuu"], b["hojuu_machi"]) == (math.ceil(q), 100 - math.ceil(q))
    assert b["hakkou_dekinai"]["code"] == "KANBAN_BOP_NASHI"
    j = await kj.kaishi(db, "takahashi", genpinhyo_no="JP1-0004821785", kyoten_cd="JP1", sagyousha_cd="S1001",
                        souchi_cd="PL-300-07", sagyouku_cd="PL1")
    jid = j["koutei_jisseki_id"]
    s1 = await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790301")
    for no in ("JP1-0004790355", "JP1-0004790356", "JP1-0004790461", "JP1-0004790268"):
        await kj.buzai_scan(db, "takahashi", jid, no)
    assert (await kanban.shousai(db, kid))["zaiko_suuryou"] == q   # 完了までは減らない
    await kj.kanryou(db, "takahashi", jid, rank_suu={"A": 300, "B": 154}, furyou={"MAKUATSU": 20, "MURA": 6})
    a = await kanban.shousai(db, kid)
    nokori = q - s1["suuryou"]
    assert a["zaiko_suuryou"] == nokori and s1["suuryou"] > 0
    assert (a["zaiko_maisuu"], a["hojuu_machi"]) == (math.ceil(nokori), 100 - math.ceil(nokori))
    await assert_balances(db)


async def test_hakkou(db):
    """かんばんで発行：設定どおりの数量で発行でき、仕掛が増えて補充待ちが減る。補充待ちが 0 になると発行できない。"""
    set_clock(jst(27, 12))
    r = await _hakkou(db)
    assert r["kanban_id"] == K_MID
    l = await lot(db, r["genpinhyo_no"])
    assert (l["itm_cd"], l["genzai_suuryou"], l["seizou_shiji_id"], l["koutei_joutai_kbn"]) == ("MID-111", D(100), None, "WAIT")
    assert await _k(db, K_MID) == (2, 2, 1, False)
    await _hakkou(db)
    assert await _k(db, K_MID) == (3, 2, 0, False)
    with pytest.raises(GyoumuError) as e:
        await _hakkou(db)
    assert e.value.code == "KANBAN_HOJUU_NASHI"
    assert e.value.message == "MID-111（JP1）のかんばんに補充待ちがありません（枚数 5、仕掛 3、在庫 2）。"
    # 満杯の 111Y も発行できない
    with pytest.raises(GyoumuError) as e:
        await _hakkou(db, K_Y, 120, bop=await _bop(db, "FG-111Y"))
    assert e.value.code == "KANBAN_HOJUU_NASHI"
    await assert_balances(db)


async def test_hakkou_settei_chigai(db):
    """数量・品目・拠点・版が設定と違えば止める。製造指示と同時には指定できない。"""
    set_clock(jst(27, 12))
    with pytest.raises(GyoumuError) as e:
        await _hakkou(db, suuryou=50)
    assert e.value.code == "KANBAN_FUICCHI"
    assert e.value.message == "MID-111（JP1）のかんばんと数量が違います（設定：100 個、指定：50 個）。"
    with pytest.raises(GyoumuError) as e:
        await _hakkou(db, kyoten_cd="JP2")
    assert e.value.code == "KANBAN_FUICCHI" and "拠点" in e.value.message
    with pytest.raises(GyoumuError) as e:
        await _hakkou(db, seizou_shiji_no="MO-JP1-261122-0005")
    assert e.value.code == "KANBAN_SHIJI_DOUJI"
    # 個片のかんばんはフープ（発行する品目）1本で発行する。個片を指定すると止める
    pc_bop = await _bop(db, "LF-PC")
    with pytest.raises(GyoumuError) as e:
        await _hakkou(db, K_PC, 1, bop=pc_bop, hinmoku_id=await _hin(db, "LF-PC"))
    assert e.value.code == "KANBAN_FUICCHI" and "発行する品目" in e.value.message
    r = await _hakkou(db, K_PC, 1, bop=pc_bop, hinmoku_id=await _hin(db, "LF-HOOP"))
    assert r["kanban_id"] == K_PC
    assert await _k(db, K_PC) == (2, 0, 0, True)
    # 何も変わっていない（止めた発行はロットを作らない）
    assert await _k(db, K_MID) == (1, 2, 2, False)
    await assert_balances(db)


async def test_han_no_erabikata(db):
    """発行に使う版：承認済の版（承認したその場で切り替わる。適用開始日が先の版は承認できない）。かんばんと手での発行で
    使える版が食い違わない（DESIGN_NOTES 221）。古い版での発行は止める。"""
    set_clock(jst(27, 12))
    v1 = await _bop(db, "MID-111")
    # 版2 は保守の「新しい版」で作る（使用箇所・品目割当をコピー）
    from genpin.services import hoshu
    n = await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", v1)
    v2 = n["id"]
    await hoshu.hoshu_hozon(db, "admin", "M_SEIHIN_BOP", {"tekiyou_kaishi_bi": "2027-01-01"}, v2)
    with pytest.raises(GyoumuError) as e:                            # 適用開始日が先の版は承認できない
        await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", v2)
    assert e.value.code == "HOSHU_HAN_TEKIYOU_MIRAI"
    assert (await kanban.shousai(db, K_MID))["bop"]["han"] == 1      # 版2 は作成中のまま。かんばんも手でも版1
    with pytest.raises(GyoumuError) as e:
        await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=v2, hinmoku_id=await _hin(db, "MID-111"), suuryou=100,
                               kyoten_cd="JP1")
    assert e.value.code == "BOP_MI_SHOUNIN"
    await hoshu.hoshu_hozon(db, "admin", "M_SEIHIN_BOP", {"tekiyou_kaishi_bi": "2026-11-20"}, v2)
    await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", v2)
    s = await kanban.shousai(db, K_MID)
    assert (s["bop"]["seihin_bop_id"], s["bop"]["han"]) == (v2, 2)
    with pytest.raises(GyoumuError) as e:
        await _hakkou(db, bop=v1)
    assert e.value.code == "BOP_MI_SHOUNIN"                          # 版1 は廃止（手でも発行できない）
    r = await _hakkou(db, bop=v2)
    assert r["kanban_id"] == K_MID
    # 使える版が無ければ発行できない理由を返す
    await db.execute("UPDATE M_SEIHIN_BOP SET joutai_kbn = 'OBSOLETE' WHERE seihin_bop_id = ANY($1::bigint[])",
                     [f"{{{v1},{v2}}}"])
    s = await kanban.shousai(db, K_MID)
    assert s["bop"] is None and s["hakkou_dekinai"]["code"] == "KANBAN_BOP_NASHI"
    with pytest.raises(GyoumuError) as e:
        await kanban.touroku(db, "nakamura", kyoten_cd="JP2", hinmoku_id=await _hin(db, "MID-111"), maisuu=1, shuuyou_suu=10)
    assert e.value.code == "KANBAN_BOP_NASHI"


async def test_alert_to_sagyou_list(db):
    """在庫切れはアラートに出て、作業リストではそのかんばんの品目を作るロットを急ぎと同じ順位にして印を付ける。"""
    set_clock(jst(27, 12))

    async def al():
        return next(a for a in await kanri.alert_hantei(db, "A") if a["taishou_kbn"] == "KANBAN_KIRE")

    a = await al()
    assert (a["alert_rule_cd"], a["kensuu"], a["items"]) == ("AL-KANBAN", 1, ["LF-PC　JP1　仕掛 1／枚数 2　補充待ち 1"])
    s = (await kj.sagyou_list(db, "JP1"))["chakushu_dekiru"]
    kire = [x["genpinhyo_no"] for x in s if x["zaiko_kire"]]
    assert kire == ["JP1-0004790901"]
    # 中間品111 も在庫切れにする（引き継ぐ）→ アラートは 2 件、4790914 にも印
    await kj.hikitsugi(db, "nakamura", MACHI, await _bop(db, "FG-111X"))
    a = await al()
    assert a["kensuu"] == 2 and a["items"][0] == "MID-111　JP1　仕掛 1／枚数 5　補充待ち 4"
    s = (await kj.sagyou_list(db, "JP1"))["chakushu_dekiru"]
    assert {x["genpinhyo_no"] for x in s if x["zaiko_kire"]} == {"JP1-0004790901", "JP1-0004790914"}
    assert not [a for a in await kanri.alert_hantei(db, "B") if a["taishou_kbn"] == "KANBAN_KIRE"]


async def test_settei(db):
    """設定の登録・変更・廃止と確かめ。権限は班長が登録、作業者は参照。"""
    set_clock(jst(27, 12))
    mid = await _hin(db, "MID-111")
    with pytest.raises(GyoumuError) as e:
        await kanban.touroku(db, "nakamura", kyoten_cd="JP1", hinmoku_id=mid, maisuu=3, shuuyou_suu=100)
    assert e.value.code == "KANBAN_JUUFUKU"
    for maisuu in (0, "1.5", "x", -1):
        with pytest.raises(GyoumuError) as e:
            await kanban.touroku(db, "nakamura", kyoten_cd="JP2", hinmoku_id=mid, maisuu=maisuu, shuuyou_suu=100)
        assert e.value.code == "KANBAN_MAISUU_FUSEI"
    with pytest.raises(GyoumuError) as e:
        await kanban.touroku(db, "nakamura", kyoten_cd="JP2", hinmoku_id=mid, maisuu=1, shuuyou_suu=0)
    assert e.value.code == "SUURYOU_FUSEI"
    with pytest.raises(GyoumuError) as e:   # 別の法人の拠点
        await kanban.touroku(db, "nakamura", kyoten_cd="TH1", hinmoku_id=mid, maisuu=1, shuuyou_suu=100)
    assert e.value.code == "KANBAN_KYOTEN_FUSEI"
    pc = await _hin(db, "LF-PC")
    with pytest.raises(GyoumuError) as e:   # フープで発行するのに発行数量が無い
        await kanban.touroku(db, "nakamura", kyoten_cd="JP2", hinmoku_id=pc, maisuu=1, shuuyou_suu=5000,
                             hakkou_hinmoku_id=await _hin(db, "LF-HOOP"))
    assert e.value.code == "KANBAN_HAKKOU_SUURYOU_NASHI"
    with pytest.raises(GyoumuError) as e:   # 最初のステップの品目が2つ（フープ・個片）で、発行する品目を選んでいない
        await kanban.touroku(db, "nakamura", kyoten_cd="JP2", hinmoku_id=pc, maisuu=1, shuuyou_suu=5000, hakkou_suuryou=1)
    assert e.value.code == "KANBAN_HAKKOU_HINMOKU"
    r = await kanban.touroku(db, "nakamura", kyoten_cd="JP2", hinmoku_id=mid, maisuu="3", shuuyou_suu="50", bikou=" 第二工場 ")
    assert (r["kyoten_cd"], r["maisuu"], r["shuuyou_suu"], r["hakkou_suuryou"], r["bikou"], r["hojuu_machi"]) == \
        ("JP2", 3, D(50), D(50), "第二工場", 3)
    assert r["zaiko_kire"] and r["hakkou_hinmoku"]["itm_cd"] == "MID-111"
    r = await kanban.henkou(db, "nakamura", r["kanban_id"], maisuu=4, hakkou_suuryou="60", bikou=None)
    assert (r["maisuu"], r["hakkou_suuryou"], r["bikou"], r["hojuu_machi"]) == (4, D(60), None, 4)
    with pytest.raises(GyoumuError) as e:
        await kanban.henkou(db, "nakamura", r["kanban_id"], hakkou_hinmoku_id=pc)   # 最初のステップの品目でない
    assert e.value.code == "KANBAN_HAKKOU_HINMOKU"
    h = await kanban.haishi(db, "nakamura", r["kanban_id"])
    assert (h["itm_cd"], h["kyoten_cd"]) == ("MID-111", "JP2")
    assert r["kanban_id"] not in [x["kanban_id"] for x in await kanban.ichiran(db)]
    with pytest.raises(GyoumuError) as e:
        await kanban.shousai(db, r["kanban_id"])
    assert e.value.code == "MASTER_NASHI"
    # 廃止した後は同じ拠点・品目でもう一度登録できる
    await kanban.touroku(db, "nakamura", kyoten_cd="JP2", hinmoku_id=mid, maisuu=1, shuuyou_suu=50)
    assert [x["itm_cd"] for x in await kanban.taishou_kouho(db, "A")][:1] and \
        "MID-111" in [x["itm_cd"] for x in await kanban.taishou_kouho(db, "A")]
    hk = await kanban.hinmoku_kouho(db, pc, "JP1")
    assert [x["itm_cd"] for x in hk["hinmoku_kouho"]] == ["LF-HOOP", "LF-PC"] and hk["hakkou_dekinai"] is None
    # 権限：班長は登録、作業者は参照だけ
    n = await kengen.riyousha_kengen(db, "nakamura")
    t = await kengen.riyousha_kengen(db, "takahashi")
    assert kengen.kengen_ari(n, kengen.KANBAN_TOUROKU)
    assert kengen.kengen_ari(t, kengen.KANBAN_SANSHOU) and not kengen.kengen_ari(t, kengen.KANBAN_TOUROKU)
