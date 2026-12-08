"""(z) 設計レビューで見つかった不具合の修正：会計連携の訂正版・マスタ取込の数字だけのコード・伝票番号の桁あふれ・
アラートの受注の件数切り（DESIGN_NOTES 155〜158）。"""
import json

import pytest

from genpin.db.base import set_clock
from genpin.services import hoshu, idou, juchu, kanri
from genpin.services._common import next_doc_no
from genpin.services.errors import GyoumuError
from conftest import jst


# ---- (A) 会計連携の訂正版 ----------------------------------------------------
async def _acc(db, prefix):
    return {r["message_id"]: json.loads(r["naiyou"]) for r in await db.query(
        "SELECT message_id, naiyou FROM T_RENKEI_SOUSHIN WHERE atesaki_shubetsu = 'ACCOUNTING' AND sakujo_flg = 0 "
        "AND message_id LIKE $1 ORDER BY renkei_soushin_id", [prefix + "%"])}


async def _ukeire_at(db, t, no, q):
    set_clock(t)
    hid = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'FG-9100' AND houjin_id = 1"))[0]["hinmoku_id"]
    await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=hid, suuryou=q,
                      torihikisaki_cd="T-SUP01", genpinhyo_no=no, hokan_basho_cd="SHELF")


async def test_kaikei_renkei_teisei(db):
    """1日分を作ったあと、同じ日に遡って受払を登録すると、その日の全量を言い直す訂正版（-R2）ができる。同じ内容では増えない。"""
    try:
        await _ukeire_at(db, jst(28, 10), "JP1-0004829001", 7)
        set_clock(jst(30, 9))
        await kanri.renkei_sakusei(db, "admin")
        m = await _acc(db, "ACC-JP1-20261128")
        assert list(m) == ["ACC-JP1-20261128"] and "teisei" not in m["ACC-JP1-20261128"]
        moto = m["ACC-JP1-20261128"]
        assert (await kanri.renkei_sakusei(db, "admin"))["sakusei"]["ACCOUNTING"] == 0

        await _ukeire_at(db, jst(28, 13), "JP1-0004829002", 5)        # 28日に遡って登録
        set_clock(jst(30, 9))
        assert (await kanri.renkei_sakusei(db, "admin"))["sakusei"]["ACCOUNTING"] == 1
        m = await _acc(db, "ACC-JP1-20261128")
        assert list(m) == ["ACC-JP1-20261128", "ACC-JP1-20261128-R2"]
        r2 = m["ACC-JP1-20261128-R2"]
        assert (r2["teisei"], r2["moto_message_id"]) == (2, "ACC-JP1-20261128")
        body = {k: v for k, v in r2.items() if k not in ("teisei", "moto_message_id")}
        assert body["hi"] == "2026-11-28" and body != moto
        assert any(x["hinmoku"] == "FG-9100" for x in body["ukeharai"])
        assert sum(int(x["suuryou"]) for x in body["ukeharai"] if x["hinmoku"] == "FG-9100") == \
            sum(int(x["suuryou"]) for x in moto["ukeharai"] if x["hinmoku"] == "FG-9100") + 5     # 差分でなく全量
        assert (await kanri.renkei_sakusei(db, "admin"))["sakusei"]["ACCOUNTING"] == 0
        assert list(await _acc(db, "ACC-JP1-20261128")) == ["ACC-JP1-20261128", "ACC-JP1-20261128-R2"]

        await _ukeire_at(db, jst(28, 14), "JP1-0004829003", 3)        # もう一度遡る：-R3
        set_clock(jst(30, 9))
        await kanri.renkei_sakusei(db, "admin")
        m = await _acc(db, "ACC-JP1-20261128")
        assert list(m) == ["ACC-JP1-20261128", "ACC-JP1-20261128-R2", "ACC-JP1-20261128-R3"]
        assert m["ACC-JP1-20261128-R3"]["teisei"] == 3
        assert (await kanri.renkei_sakusei(db, "admin"))["sakusei"]["ACCOUNTING"] == 0
    finally:
        set_clock(None)


# ---- (B) マスタ取込：数字だけのコード -------------------------------------------
async def test_torikomi_suuji_dake_no_code(db):
    """数字だけのコードはコードとして解決する（ID より先）。コードにもラベルにも当たらない数字は ID（実在するものだけ）。"""
    a = (await db.query("SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = 'A'"))[0]["houjin_id"]
    new = await hoshu.hoshu_hozon(db, "admin", "M_HOUJIN", {"houjin_cd": str(a), "houjin_mei": "数字コード法人"})
    assert new["id"] != a
    await hoshu.torikomi(db, "admin", "M_KOUTEI", ["houjin_id", "koutei_cd", "koutei_mei", "koutei_kbn"],
                         [[str(a), "ZK1", "コード指定", "PROC"]])
    got = (await db.query("SELECT houjin_id FROM M_KOUTEI WHERE koutei_cd = 'ZK1'"))[0]["houjin_id"]
    assert got == new["id"]                                       # コード "<A の ID>" の法人であって、ID が同じ A ではない
    # コードに当たらない数字は ID のまま
    b = (await db.query("SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = 'B'"))[0]["houjin_id"]
    assert (await db.query("SELECT 1 FROM M_HOUJIN WHERE houjin_cd = $1", [str(b)])) == []
    await hoshu.torikomi(db, "admin", "M_KOUTEI", ["houjin_id", "koutei_cd", "koutei_mei", "koutei_kbn"],
                         [[str(b), "ZK2", "ID指定", "PROC"]])
    assert (await db.query("SELECT houjin_id FROM M_KOUTEI WHERE koutei_cd = 'ZK2'"))[0]["houjin_id"] == b
    # 存在しない ID
    c = next(c for c in hoshu.hoshu_meta("M_KOUTEI")["columns"] if c["col"] == "houjin_id")
    with pytest.raises(GyoumuError) as e:
        await hoshu._resolve_ref(db, c, "987654", {})
    assert e.value.code == "HOSHU_ATAI_FUSEI"
    with pytest.raises(GyoumuError) as e:
        await hoshu.torikomi(db, "admin", "M_KOUTEI", ["houjin_id", "koutei_cd", "koutei_mei", "koutei_kbn"],
                             [["987654", "ZK3", "なし", "PROC"]])
    assert e.value.code == "HOSHU_TORIKOMI_ERR"


# ---- (C) 伝票番号：9999 を超える連番 ------------------------------------------------
async def test_next_doc_no_9999_koe(db):
    await db.execute("CREATE TEMP TABLE t_zdoc (no text)")
    try:
        ky = {"kyoten_cd": "JP1", "timezone": "Asia/Tokyo"}
        now = jst(28, 10)
        assert await next_doc_no(db, "t_zdoc", "no", "ZZ", ky, now) == "ZZ-JP1-261128-0001"
        for n in ("ZZ-JP1-261128-9999", "ZZ-JP1-261128-10000", "ZZ-JP1-261128-0007", "ZZ-JP1-261128-X"):
            await db.execute("INSERT INTO t_zdoc VALUES ($1)", [n])
        assert await next_doc_no(db, "t_zdoc", "no", "ZZ", ky, now) == "ZZ-JP1-261128-10001"
        assert await next_doc_no(db, "t_zdoc", "no", "ZZ", ky, jst(29, 10)) == "ZZ-JP1-261129-0001"
    finally:
        await db.execute("DROP TABLE IF EXISTS t_zdoc")


# ---- (D) アラート：件数切りは警告で絞ってから ----------------------------------------
async def test_juchu_ichiran_keikoku_limit(db):
    async def touroku(nouki, chuumon, t):
        set_clock(t)
        return await juchu.juchu_touroku(db, "watanabe", kyoten_cd="JP1", juchusaki_kbn="CUSTOMER",
                                         torihikisaki_cd="T-CUST01", kokyaku_chuumon_no=chuumon,
                                         meisai=[{"itm_cd": "FG-9100", "suuryou": 1, "nouki_bi": nouki}])
    try:
        old = await touroku("2026-11-10", "ZR-OLD", jst(1, 9))         # 古い受注で納期遅れ（警告あり）
        for i in range(3):                                             # 新しい受注で納期が先（警告なし）
            await touroku("2027-06-30", f"ZR-NEW{i}", jst(2 + i, 9))
        set_clock(jst(27, 12))
        kw = {"houjin_cd": "A", "joutai_kbn": "OPEN", "keikoku_nomi": True}
        r = await juchu.juchu_ichiran(db, limit=1, **kw)
        assert len(r) == 1 and r[0]["keikoku"]
        full = await juchu.juchu_ichiran(db, limit=None, **kw)
        assert old["juchu_no"] in [x["juchu_no"] for x in full] and all(x["keikoku"] for x in full)
        assert r[0]["juchu_no"] == full[0]["juchu_no"]                              # 新しい順の先頭
        small = await juchu.juchu_ichiran(db, limit=len(full), **kw)
        assert [x["juchu_no"] for x in small] == [x["juchu_no"] for x in full]
        assert len(await juchu.juchu_ichiran(db, houjin_cd="A", limit=1)) == 1      # keikoku_nomi=False は SQL の LIMIT
        assert not any((x["kokyaku_chuumon_no"] or "").startswith("ZR-NEW") for x in full)
        al = {a["alert_rule_cd"]: a for a in await kanri.alert_hantei(db, "A")}
        assert any(old["juchu_no"] in i for i in al["AL-NOUKI"]["items"])
    finally:
        set_clock(None)
