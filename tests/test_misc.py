"""現品票の発行・再発行、作業リスト・在庫照会・滞留、中断・再開・保留、リワーク、マスタ参照、サンプルデータとスキーマ適用。"""
from decimal import Decimal as D

import pytest

from genpin.db.base import fixed_clock
from genpin.db.migrate import apply_schema, ensure_schema, is_applied, reset_all
from genpin.db.node_bridge import NodeBridgeDatabase
from genpin.schema import codes
from genpin.services import genpinhyo, koutei_jisseki as kj, master, zaiko
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst, lot, step_id


async def _bop(db, itm, han):
    return (await db.query("SELECT b.seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                           "WHERE i.itm_cd = $1 AND b.han = $2", [itm, han]))[0]["seihin_bop_id"]


async def _hin(db, itm, sub1=""):
    return (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = $1 AND sub1 = $2", [itm, sub1]))[0]["hinmoku_id"]


async def test_hakkou_saihakkou(db):
    bop = await _bop(db, "SEMI-2040", 2)
    with fixed_clock(jst(27, 9)):
        r = await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=bop, hinmoku_id=await _hin(db, "SEMI-2030"), suuryou=420,
                                   gaibu_shiji_no="PO-26-11-0140")
    assert r["genpinhyo_no"] == "JP1-0004821803" and r["koutei"]["step_no"] == 10 and r["koutei"]["jisshi_kyoten_cd"] == "JP1"
    l = await lot(db, r["genpinhyo_no"])
    assert (l["butsuri_joutai_kbn"], l["koutei_joutai_kbn"], l["genzai_suuryou"], l["gaibu_shiji_no"]) == \
        ("WIP", "WAIT", D(420), "PO-26-11-0140")
    u = await db.query("SELECT ukeharai_kbn, zougen_suuryou, hasseimoto_shubetsu_kbn FROM T_LOT_UKEHARAI WHERE lot_id = $1",
                       [l["lot_id"]])
    assert [(x["ukeharai_kbn"], x["zougen_suuryou"], x["hasseimoto_shubetsu_kbn"]) for x in u] == [("OUTPUT", D(420), "HAKKOU")]
    s = await genpinhyo.saihakkou(db, "nakamura", r["genpinhyo_no"], "JP1")
    assert s["genpinhyo_no"] == r["genpinhyo_no"] and s["hakkou_kaisuu"] == 2
    assert [x["hakkou_kbn"] for x in await genpinhyo.hakkou_rireki(db, r["genpinhyo_no"])] == ["START", "REISSUE"]
    with pytest.raises(GyoumuError) as e:
        await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=await _bop(db, "SEMI-2040", 3),
                               hinmoku_id=await _hin(db, "SEMI-2030"), suuryou=10)
    assert e.value.code == "BOP_MI_SHOUNIN"
    with pytest.raises(GyoumuError) as e:
        await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=bop, hinmoku_id=await _hin(db, "SEMI-2030"), suuryou=10,
                               genpinhyo_no="JP1-0004821802")
    assert e.value.code == "GENPINHYO_NO_FUSEI"
    with pytest.raises(GyoumuError) as e:
        await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=bop, hinmoku_id=await _hin(db, "PL-MAT-11"), suuryou=10)
    assert e.value.code == "BOP_HINMOKU_CHIGAI"


async def test_saiban_wa_shiyouzumi_wo_tobasu(db):
    await db.execute("UPDATE M_SAIBAN_HANI SET tsugi_no = 4821808 WHERE settoubu = 'JP1-'")
    assert (await genpinhyo.saiban(db, "admin", "JP1"))["genpinhyo_no"] == "JP1-0004821809"
    await db.execute("UPDATE M_SAIBAN_HANI SET tsugi_no = 8109999 WHERE settoubu = 'KS1-'")
    assert (await genpinhyo.saiban(db, "admin", "KSHA"))["genpinhyo_no"] == "KS1-0008109999"
    with pytest.raises(GyoumuError) as e:
        await genpinhyo.saiban(db, "admin", "KSHA")
    assert e.value.code == "SAIBAN_HANI_NASHI"
    st = await db.query("SELECT joutai_kbn FROM M_SAIBAN_HANI WHERE settoubu = 'KS1-'")
    assert st[0]["joutai_kbn"] == "EXHAUSTED"


async def test_sagyou_list(db):
    with fixed_clock(jst(27, 9)):
        r = await kj.sagyou_list(db, "JP1", ["MAESHORI", "MEKKI"])
    d = {x["genpinhyo_no"]: x for x in r["chakushu_dekiru"]}
    assert {"JP1-0004821802", "JP1-0004821808", "JP1-0004821785", "JP1-0004821779"} <= set(d)
    assert d["JP1-0004821779"]["joutai"] == "リワーク" and d["JP1-0004821802"]["joutai"] == "開始待ち"
    assert d["JP1-0004821785"]["hyoujun_chouka"] and not d["JP1-0004821802"]["hyoujun_chouka"]
    assert d["JP1-0004821802"]["machi_fun"] == 23 * 60     # 11/26 10:00 に前処理へ到着
    assert "JP1-0004821811" not in d and "JP1-0004821797" not in d
    assert [(x["genpinhyo_no"], x["joutai"]) for x in r["sagyouchuu"]] == [("JP1-0004821812", "中断")]
    with fixed_clock(jst(27, 9)):
        r2 = await kj.sagyou_list(db, "JP1")
    assert ("JP1-0004821797", "作業中") in [(x["genpinhyo_no"], x["joutai"]) for x in r2["sagyouchuu"]]
    assert "JP1-0004821811" not in [x["genpinhyo_no"] for x in r2["chakushu_dekiru"]]


async def test_zaiko(db):
    z = await zaiko.zaiko_shoukai(db, houjin_cd="A", itm_cd="SEMI-2040")
    assert z and all(x["houjin_cd"] == "A" for x in z)
    tot = await db.query("SELECT sum(genzai_suuryou) AS s FROM T_LOT WHERE sakujo_flg = 0")
    allz = await zaiko.zaiko_shoukai(db)
    assert sum(x["suuryou"] for x in allz) == tot[0]["s"]
    s = await zaiko.koutei_betsu_shikake(db, kyoten_cd="JP1")
    row = next(x for x in s if x["step_no"] == 20 and x["koutei_joutai_kbn"] == "WAIT" and x["koutei_group_mei"] == "成形・メッキ")
    assert row["suuryou"] == D(500 + 450 + 280) and row["lot_suu"] == 3
    assert [x["genpinhyo_no"] for x in await zaiko.yusouchuu(db)] == ["JP1-0004821781"]
    k = await zaiko.keika_kikan_betsu(db, kyoten_cd="JP1")
    assert k and {x["kikan"] for x in k} <= {"0-7日", "8-30日", "31-90日", "90日超"}
    with fixed_clock(jst(27, 9)):
        t = await zaiko.tairyuu_ichiran(db, kyoten_cd="JP1")
    assert "JP1-0004821785" in [x["genpinhyo_no"] for x in t]
    assert "JP1-0004821802" not in [x["genpinhyo_no"] for x in t]


async def test_chuudan_saikai_horyuu(db):
    jid = (await db.query("SELECT koutei_jisseki_id FROM T_KOUTEI_JISSEKI WHERE joutai_kbn = 'PAUSED'"))[0]["koutei_jisseki_id"]
    with fixed_clock(jst(27, 8)):
        r = await kj.saikai(db, "sato", jid)
    assert r["joutai_kbn"] == "STARTED"
    with pytest.raises(GyoumuError) as e:
        await kj.chuudan(db, "sato", jid, "")
    assert e.value.code == "CHUUDAN_RIYUU_HITSUYOU"
    with fixed_clock(jst(27, 8, 10)):
        h = await kj.horyuu(db, "sato", "JP1-0004821812", "INVEST", "異音の確認")
    assert h["chuudan_koutei_jisseki_id"] == jid
    with pytest.raises(GyoumuError) as e:
        await kj.saikai(db, "sato", jid)
    assert e.value.code == "HORYUU_CHUU" and "異音の確認" in e.value.message
    await kj.horyuu_kaijo(db, "yamada", "JP1-0004821812")
    with fixed_clock(jst(27, 8, 20)):
        await kj.saikai(db, "sato", jid)
    with fixed_clock(jst(27, 8, 50)):
        k = await kj.kanryou(db, "sato", jid, ryouhin_suu=250)
    # 区間：07:30-07:45（段取りで中断）、08:00-08:10（保留で中断）、08:20-08:50 → 計55分
    assert k["koutei_jisseki"]["sagyousha"][0]["kousuu_fun"] == D(55)
    kukan = k["koutei_jisseki"]["kukan"]
    assert [x["chuudan_riyuu_cd"] for x in kukan] == ["DANDORI", None, None]
    await assert_balances(db)


async def test_rework(db):
    r = await kj.rework_shiji(db, "yamada", "JP1-0004821783", "再前処理")
    assert r["modorisaki"] == {"step_no": 20, "koutei_mei": "前処理"} and r["fukkisaki"]["step_no"] == 30
    l = await lot(db, "JP1-0004821783")
    assert (l["hinshitsu_joutai_kbn"], l["koutei_joutai_kbn"]) == ("PENDING", "WAIT")
    assert l["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 20)
    j = await kj.kaishi(db, "sato", genpinhyo_no="JP1-0004821783", kyoten_cd="JP1", sagyousha_cd="S1002")
    k = await kj.kanryou(db, "sato", j["koutei_jisseki_id"], ryouhin_suu=10)
    assert k["lots"][0]["ikisaki"]["kitei"]["seni_shubetsu_kbn"] == "RETURN"
    l = await lot(db, "JP1-0004821783")
    assert l["modorisaki_koutei_group_step_id"] is not None   # 復帰先の完了まではリワーク中
    with pytest.raises(GyoumuError) as e:
        await kj.rework_shiji(db, "yamada", "JP1-0004821773")   # 追加膜厚測定にはリワークのルールが無い
    assert e.value.code == "REWORK_SENI_NASHI"


async def test_master(db):
    assert [h["houjin_cd"] for h in await master.houjin_list(db)] == ["A", "B"]
    ks = {k["kyoten_cd"]: k for k in await master.kyoten_list(db)}
    assert ks["KSHA"]["kyoten_kbn"] == "SUBCON" and ks["KSHA"]["houjin_cd"] == "A" and ks["TH1"]["houjin_cd"] == "B"
    hs = await master.hinmoku_list(db, kensaku="SEMI-2040")
    assert {(h["sub1"], h["kyoutsuu_hinmoku_cd"]) for h in hs} == {("A", "GC-2040-A"), ("B", "GC-2040-B")}
    gs = {g["koutei_group_cd"]: g for g in await master.koutei_group_list(db, "A")}
    assert [s["koutei_mei"] for s in gs["G-SM"]["steps"]] == ["成形", "前処理", "メッキ・膜厚選別"]
    assert gs["G-LD"]["steps"][0]["shikyuu_keitai_kbn"] == "FREE"
    b = await master.seihin_bop_shousai(db, await _bop(db, "SEMI-2040", 2))
    assert [u["koutei_group_mei"] for u in b["shiyou_kasho"]] == ["成形・メッキ", "外観検査・梱包", "追加膜厚測定"]
    s30 = b["shiyou_kasho"][0]["steps"][2]
    assert [x["itm_cd"] for x in s30["tounyuu"]] == ["SEMI-2030", "PL-MAT-11", "PL-MAT-14", "PL-MAT-20", "PL-MAT-31"]
    assert [x["sub1"] for x in s30["sanshutsu"]] == ["A", "B"]
    assert b["shiyou_kasho"][2]["steps"][0]["uwagaki"] and b["shiyou_kasho"][2]["steps"][0]["jisshi_kyoten_cd"] == "JP2"
    assert {x["seni_shubetsu_kbn"] for x in b["seni"]} == {"NORMAL", "SPECIAL", "REWORK"}
    assert [c["code"] for c in await master.code_list(db, "KOUTEI_JOUTAI_KBN")] == ["WAIT", "RUN", "DONE"]
    assert codes.label("BUTSURI_JOUTAI_KBN", "TRANSIT") == "輸送中"
    assert len(await master.kensa_kikaku_list(db)) == 3
    assert (await master.hinmoku_shiyou_kasho(db, await _hin(db, "PL-MAT-20")))["wariate"]
    assert {u["login_id"] for u in await master.user_list(db)} >= {"takahashi", "sato", "nakamura"}
    assert len(await master.souchi_list(db, "JP1")) == 4
    assert len(await master.sagyousha_list(db, "A")) == 6
    assert len(await master.torihikisaki_list(db, "B")) == 3
    assert len(await master.kyoutsuu_hinmoku_list(db)) == 3
    assert len(await master.koutei_list(db)) == 16      # 打抜き（単位が変わる例）、中間品111 の4工程（DESIGN_NOTES 93）を含む
    assert await master.sagyouku_list(db, "JP1")
    assert len(await master.seihin_bop_list(db)) == 9   # LF-PC v1、中間品111 と 111X・111Y（DESIGN_NOTES 93）を含む


async def test_seed_shikake_kensuu(db):
    """仕掛ロット（物理状態＝仕掛中または輸送中）が 20〜30 個、各種の状態を含む。"""
    rows = await db.query("SELECT count(*) AS n FROM T_LOT WHERE sakujo_flg = 0 AND butsuri_joutai_kbn IN ('WIP','TRANSIT')")
    assert 20 <= rows[0]["n"] <= 30
    l = await lot(db, "JP1-0004821802")
    assert (l["itm_cd"], l["genzai_suuryou"], l["koutei_joutai_kbn"]) == ("SEMI-2030", D(500), "WAIT")
    assert l["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 20)
    await assert_balances(db)


async def test_seed_py_to_seed_sql_ga_icchi(db):
    """seed.sql（生成物）と seed.py（正本）を流した結果の行数が一致する。reset_all・ensure_schema も確かめる。"""
    other = await NodeBridgeDatabase.start()
    try:
        assert not await is_applied(other)
        await apply_schema(other, use_seed_sql=False)
        assert not await ensure_schema(other)
        for t in ("T_LOT", "T_LOT_UKEHARAI", "T_LOT_HENKAN", "T_KOUTEI_JISSEKI", "T_LOT_TAIOU", "M_HINMOKU", "T_LOT_KOUTEI_RIREKI"):
            a = (await db.query(f"SELECT count(*) AS n FROM {t}"))[0]["n"]
            b = (await other.query(f"SELECT count(*) AS n FROM {t}"))[0]["n"]
            assert a == b, t
        await other.execute("DELETE FROM T_KANSA_LOG")
        await reset_all(other)
        assert (await other.query("SELECT count(*) AS n FROM T_LOT"))[0]["n"] == \
            (await db.query("SELECT count(*) AS n FROM T_LOT"))[0]["n"]
    finally:
        await other.close()
