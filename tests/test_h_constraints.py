"""(h) 一意制約（SAKUJO_FLG=0 の部分一意インデックス）と論理削除の扱い、DDL の共通規約。"""
import pytest

from genpin.db.base import DatabaseError, insert, update
from genpin.services import koutei_jisseki as kj
from conftest import lot


async def _houjin_a(db):
    return (await db.query("SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = 'A'"))[0]["houjin_id"]


async def test_ichii_to_ronri_sakujo(db):
    a = await _houjin_a(db)
    vals = {"houjin_id": a, "itm_cd": "SEMI-2030", "sub1": "", "sub2": "", "sub3": "", "hinmoku_mei": "重複",
            "hinmoku_kbn": "MID", "kijun_tani": "個"}
    with pytest.raises(DatabaseError) as e:
        await insert(db, "M_HINMOKU", vals, "admin", "TEST")
    assert e.value.is_unique_violation
    old = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'PL-MAT-12'"))[0]["hinmoku_id"]
    await update(db, "M_HINMOKU", old, {"sakujo_flg": 1}, "admin", "TEST")          # 論理削除したキーは使える
    new = await insert(db, "M_HINMOKU", {**vals, "itm_cd": "PL-MAT-12", "hinmoku_mei": "光沢剤（新）", "kijun_tani": "L"},
                       "admin", "TEST")
    assert new != old
    row = (await db.query("SELECT * FROM M_HINMOKU WHERE hinmoku_id = $1", [new]))[0]
    assert row["tourokusha"] == "admin" and row["touroku_shori"] == "TEST" and row["sakujo_flg"] == 0
    assert row["koushinsha"] == "admin" and row["touroku_nichiji"] == row["koushin_nichiji"]
    l = await lot(db, "JP1-0004821802")
    with pytest.raises(DatabaseError) as e:
        await insert(db, "T_LOT", {"genpinhyo_no": "JP1-0004821802", "shoyuu_houjin_id": a, "lot_no": "X-1",
                                   "hinmoku_id": l["hinmoku_id"], "tani": "個", "shozai_kyoten_id": l["shozai_kyoten_id"],
                                   "seizou_bi": "2026-11-17", "butsuri_joutai_kbn": "STOCK"},   # 工程の外の在庫（DESIGN_NOTES 227）
                     "admin", "TEST")
    assert e.value.is_unique_violation


async def test_jisseki_kei_wa_ronri_sakujo_dekinai(db):
    u = (await db.query("SELECT lot_ukeharai_id FROM T_LOT_UKEHARAI ORDER BY lot_ukeharai_id LIMIT 1"))[0]["lot_ukeharai_id"]
    with pytest.raises(DatabaseError) as e:
        await update(db, "T_LOT_UKEHARAI", u, {"sakujo_flg": 1}, "admin", "TEST")
    assert "取消取引を経ずに論理削除できません" in e.value.message
    h = (await db.query("SELECT lot_henkan_id FROM T_LOT_HENKAN WHERE joutai_kbn = 'CONFIRMED' LIMIT 1"))[0]["lot_henkan_id"]
    with pytest.raises(DatabaseError):
        await update(db, "T_LOT_HENKAN", h, {"sakujo_flg": 1}, "admin", "TEST")
    t = (await db.query("SELECT lot_taiou_id FROM T_LOT_TAIOU LIMIT 1"))[0]["lot_taiou_id"]
    with pytest.raises(DatabaseError):
        await update(db, "T_LOT_TAIOU", t, {"sakujo_flg": 1}, "admin", "TEST")
    # 取消取引を経た変換は論理削除できる
    j = await kj.kaishi(db, "takahashi", genpinhyo_no="JP1-0004821802", kyoten_cd="JP1", sagyousha_cd="S1001")
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=499, furyou={"DAKON": 1})
    await kj.kanryou_torikeshi(db, "nakamura", j["koutei_jisseki_id"])
    hc = (await db.query("SELECT lot_henkan_id FROM T_LOT_HENKAN WHERE koutei_jisseki_id = $1 AND joutai_kbn = 'CANCELLED'",
                         [j["koutei_jisseki_id"]]))[0]["lot_henkan_id"]
    assert await update(db, "T_LOT_HENKAN", hc, {"sakujo_flg": 1}, "admin", "TEST") == 1


async def test_kubun_check_to_saiban_hani(db):
    l = await lot(db, "JP1-0004821802")
    with pytest.raises(DatabaseError) as e:
        await db.execute("UPDATE T_LOT SET butsuri_joutai_kbn = '仕掛中' WHERE lot_id = $1", [l["lot_id"]])
    assert e.value.sqlstate == "23514"     # 区分値は英大文字コードだけ
    a = await _houjin_a(db)
    with pytest.raises(DatabaseError) as e:   # 採番範囲は全社で重ならない
        await insert(db, "M_SAIBAN_HANI", {"houjin_id": a, "kyoten_id": l["shozai_kyoten_id"], "settoubu": "JPX-",
                                           "kaishi_no": 4899000, "shuuryou_no": 4900500, "tsugi_no": 4899000,
                                           "joutai_kbn": "ACTIVE"}, "admin", "TEST")
    assert e.value.sqlstate == "23P01"


async def test_ddl_kyoutsuu_kiyaku(db):
    rows = await db.query("""SELECT t.table_name, count(c.column_name) AS n FROM information_schema.tables t
                               LEFT JOIN information_schema.columns c ON c.table_name = t.table_name AND c.table_schema = 'public'
                                AND c.column_name IN ('tourokusha','touroku_nichiji','touroku_shori','koushinsha',
                                                      'koushin_nichiji','koushin_shori','sakujo_flg') AND c.is_nullable = 'NO'
                              WHERE t.table_schema = 'public' AND t.table_type = 'BASE TABLE' GROUP BY t.table_name""")
    assert len(rows) == 76 and all(r["n"] == 7 for r in rows)   # 使用期限変更履歴・装置状態履歴・製造指示充当・かんばん設定を足した
    v = await db.query("SELECT table_name FROM information_schema.views WHERE table_schema = 'public' ORDER BY 1")
    assert [x["table_name"] for x in v] == ["v_lot_keifu", "v_zaiko_zandaka"]
    pk = await db.query("""SELECT count(*) AS n FROM information_schema.columns WHERE table_schema = 'public'
                            AND is_identity = 'YES' AND data_type = 'bigint'""")
    assert pk[0]["n"] == 76
    ix = await db.query("SELECT count(*) AS n FROM pg_indexes WHERE schemaname = 'public' AND indexdef LIKE '%WHERE (sakujo_flg = 0)%'")
    assert ix[0]["n"] > 50
    c = await db.query("SELECT count(*) AS n FROM M_CODE WHERE code_shubetsu = 'BUTSURI_JOUTAI_KBN'")
    assert c[0]["n"] == 7


async def test_view_wa_ronri_sakujo_wo_nozoku(db):
    before = await db.query("SELECT sum(lot_suu) AS n FROM V_ZAIKO_ZANDAKA")
    l = await lot(db, "JP1-0004821814")
    await update(db, "T_LOT", l["lot_id"], {"sakujo_flg": 1}, "admin", "TEST")
    after = await db.query("SELECT sum(lot_suu) AS n FROM V_ZAIKO_ZANDAKA")
    assert after[0]["n"] == before[0]["n"] - 1
