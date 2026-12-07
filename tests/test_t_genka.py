"""(t) 原価の準備：仕入単価・賃率の引き当て、受入単価（初期値・入力・訂正と締めの判定）、マスタ保守、権限、既存 DB の移行。"""
from decimal import Decimal as D

import pytest

from genpin.db.base import set_clock
from genpin.services import genka, hoshu, idou, kengen
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst


async def _id(db, sql, params=None):
    return (await db.query(sql, params or []))[0]["id"]


async def _hin(db, itm_cd, sub1=""):
    return await _id(db, "SELECT hinmoku_id AS id FROM M_HINMOKU WHERE itm_cd = $1 AND sub1 = $2", [itm_cd, sub1])


async def _tori(db, cd):
    return await _id(db, "SELECT torihikisaki_id AS id FROM M_TORIHIKISAKI WHERE torihikisaki_cd = $1", [cd])


async def _shime(db, houjin_cd, nengetsu, nichiji):
    """月次締めの見出しだけを入れる（締めの計算はまだ無いので、判定の確かめ用）。"""
    await db.execute("""INSERT INTO T_GETSUJI_SHIME (houjin_id, shime_nengetsu, tsuuka_cd, shime_nichiji, shimesha)
                        SELECT houjin_id, $2, kinou_tsuuka_cd, $3, 'suzuki' FROM M_HOUJIN WHERE houjin_cd = $1""",
                     [houjin_cd, nengetsu, nichiji])


async def test_seed_genka(db):
    """サンプル：受入はすべて単価を持つ（マスタの値。旧仕様の光沢剤だけ手入力 2650）。賃率はすべての作業区にある。締めは10月まで。"""
    rows = await db.query("""SELECT u.ukeire_no, u.ukeire_tanka, i.itm_cd, l.genpinhyo_no FROM T_UKEIRE u
                               JOIN T_LOT l ON l.lot_id = u.lot_id JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                              ORDER BY u.ukeire_id""")
    assert rows and all(r["ukeire_tanka"] is not None for r in rows)
    by = {r["itm_cd"]: r["ukeire_tanka"] for r in rows}
    lot = {r["genpinhyo_no"]: r["ukeire_tanka"] for r in rows}
    # 旧仕様の光沢剤：期限切れの 4790455 は手入力 2650、期限間近の 4790456（DESIGN_NOTES 214）はマスタの 2600
    assert lot["JP1-0004790455"] == D("2650") and lot["JP1-0004790456"] == D("2600") and by["PL-MAT-11"] == D("1200") and by["TH-PIN-01"] == D("0.85")
    assert by["TH-2040"] == D("28.5") and by["FG-7310-A"] == D("820") and by["SEMI-2040"] == D("95")
    nashi = await db.query("""SELECT s.sagyouku_cd FROM M_SAGYOUKU s WHERE NOT EXISTS
                                (SELECT 1 FROM M_CHINRITSU c WHERE c.sagyouku_id = s.sagyouku_id AND c.kyoten_id = s.kyoten_id)""")
    assert nashi == []
    # 月次締めは 2026-10 まで（10月は取引が無いので明細は無い。DESIGN_NOTES 117）
    assert [r["shime_nengetsu"] for r in await db.query("SELECT shime_nengetsu FROM T_GETSUJI_SHIME")] == ["2026-10"] * 2
    assert await db.query("SELECT 1 FROM T_GETSUJI_SHIME_MEISAI") == []


async def test_shiire_tanka_hikiate(db):
    """指定日に有効な行（有効開始日が最も新しいもの）。同じ単位を優先し、無ければ単位換算で直す。"""
    sup, mat11, mat31 = await _tori(db, "T-SUP01"), await _hin(db, "PL-MAT-11"), await _hin(db, "PL-MAT-31")
    t = lambda **kw: genka.shiire_tanka(db, torihikisaki_id=sup, **kw)  # noqa: E731
    assert (await t(hinmoku_id=mat11, tani="kg", hizuke="2026-11-19"))["tanka"] == D("1200")
    r = await t(hinmoku_id=mat11, tani="kg", hizuke="2026-11-20")
    assert r["tanka"] == D("1250") and str(r["tekiyou_kaishi_bi"]) == "2026-11-20" and not r["kansan"]
    assert await t(hinmoku_id=mat11, tani="kg", hizuke="2026-03-31") is None
    # 日時は拠点のタイムゾーンの暦日（11/19 15:30 UTC＝日本の 11/20 0:30）
    assert (await t(hinmoku_id=mat11, tani="kg", hizuke=jst(20, 0, 30), tz="Asia/Tokyo"))["tanka"] == D("1250")
    assert (await t(hinmoku_id=mat31, tani="巻", hizuke="2026-11-20"))["tanka"] == D("4200")
    assert (await t(hinmoku_id=mat31, tani="m", hizuke="2026-11-20"))["tanka"] == D("45")
    # m の行を消すと、巻（1巻＝100m）の単価から換算する
    m_id = await _id(db, "SELECT shiire_tanka_id AS id FROM M_SHIIRE_TANKA WHERE hinmoku_id = $1 AND tani = 'm'", [mat31])
    await db.execute("UPDATE M_SHIIRE_TANKA SET sakujo_flg = 1 WHERE shiire_tanka_id = $1", [m_id])   # 締めた月に効くので SQL で
    r = await t(hinmoku_id=mat31, tani="m", hizuke="2026-11-20")
    assert r["tanka"] == D("42") and r["kansan"] and r["moto_tani"] == "巻"
    assert await t(hinmoku_id=mat31, tani="kg", hizuke="2026-11-20") is None   # 換算の無い単位


async def test_chinritsu_hikiate(db):
    ku = await _id(db, "SELECT s.sagyouku_id AS id FROM M_SAGYOUKU s JOIN M_KYOTEN k ON k.kyoten_id = s.kyoten_id "
                       "WHERE k.kyoten_cd = 'JP1' AND s.sagyouku_cd = 'PL1'")
    assert (await genka.chinritsu(db, sagyouku_id=ku, hizuke="2026-11-20"))["chinritsu"] == D("4200")
    assert (await genka.chinritsu(db, sagyouku_id=ku, hizuke="2026-11-21"))["chinritsu"] == D("4500")
    assert await genka.chinritsu(db, sagyouku_id=ku, hizuke="2026-01-01") is None
    th = await _id(db, "SELECT sagyouku_id AS id FROM M_SAGYOUKU WHERE sagyouku_cd = 'AS1'")
    assert (await genka.chinritsu(db, sagyouku_id=th, hizuke="2026-11-25"))["chinritsu"] == D("220")
    assert genka.kakouhi(90, D("4200")) == D("6300")            # 90分 × 4200/時
    assert genka.kakouhi(D("12.5"), 3600) == D("750")


async def test_ukeire_tanka(db):
    """受入：単価を省けば仕入単価マスタ（受入の日）、入れればその値、マスタも無ければ NULL。負は断る。"""
    mat11 = await _hin(db, "PL-MAT-11")
    set_clock(jst(28, 9))
    sk = await genka.ukeire_tanka_shokichi(db, kyoten_cd="JP1", hinmoku_id=mat11, torihikisaki_cd="T-SUP01")
    assert sk["tanka"] == D("1250") and sk["tani"] == "kg" and sk["tsuuka_cd"] == "JPY"
    kw = dict(kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=mat11, suuryou=10, torihikisaki_cd="T-SUP01")
    r = await idou.ukeire(db, "ito", **kw)
    assert r["ukeire_tanka"] == D("1250")
    r = await idou.ukeire(db, "ito", **kw, tanka="1,230.5")
    assert r["ukeire_tanka"] == D("1230.5")
    got = await db.query("SELECT ukeire_tanka FROM T_UKEIRE WHERE ukeire_no = $1", [r["ukeire_no"]])
    assert got[0]["ukeire_tanka"] == D("1230.5")
    r = await idou.ukeire(db, "ito", **{**kw, "torihikisaki_cd": None})        # 取引先なし → マスタを引けない
    assert r["ukeire_tanka"] is None
    for bad in ("-1", "abc"):
        with pytest.raises(GyoumuError) as e:
            await idou.ukeire(db, "ito", **kw, tanka=bad)
        assert e.value.code == "TANKA_FUSEI"
    # タイ（THB）：受入の日に有効なマスタ
    pin = await _hin(db, "TH-PIN-01")
    sk = await genka.ukeire_tanka_shokichi(db, kyoten_cd="TH1", hinmoku_id=pin, torihikisaki_cd="T-THSUP")
    assert sk["tanka"] == D("0.85") and sk["tsuuka_cd"] == "THB"
    await assert_balances(db)


async def test_touchaku_ukeire_tanka(db):
    """有償支給の戻り（外注先×品目のマスタ）と法人間の受入（相手法人の取引先×品目のマスタ）。明細ごとの単価を渡せる。"""
    set_clock(jst(28, 10))
    no = (await db.query("SELECT shukka_no FROM T_SHUKKA WHERE gaibu_denpyou_no = 'KS-PO-26-0091'"))[0]["shukka_no"]
    b = await _hin(db, "SEMI-2040", "B")
    meisai = (await idou.denpyou_shousai(db, no))["lots"][0]["shukka_meisai_id"]
    sk = await genka.ukeire_tanka_shokichi(db, kyoten_cd="JP1", hinmoku_id=b, shukka_meisai_id=meisai)
    assert sk["tanka"] == D("95")
    r = await idou.touchaku_ukeire(db, "ito", denpyou_no=no, kyoten_cd="JP1", hinmoku_id=b, tanka_meisai={meisai: "99"})
    assert r["taiou"][0]["ukeire_tanka"] == D("99")
    # 法人間：タイの製品をもう 10 個日本へ。単価を省くと 法人A の取引先 T-B × FG-7310-A の 820
    set_clock(jst(28, 11))
    sh = await idou.shukka(db, "somchai", kyoten_cd="TH1", shukkasaki_kbn="GROUP", aite_houjin_cd="A",
                           meisai=[{"genpinhyo_no": "TH1-0007100003", "suuryou": 10}])
    r = await idou.touchaku_ukeire(db, "ito", denpyou_no=sh["shukka_no"], kyoten_cd="JP1")
    assert r["taiou"][0]["ukeire_tanka"] == D("820")
    await assert_balances(db)


async def test_ukeire_tanka_shuusei(db):
    """締めていない月の受入は単価を直せる。締めに入った受入は断る。締めの後に登録された受入は次の締めまで直せる。"""
    no = "RC-JP1-261116-0001"
    set_clock(jst(28, 12))
    r = await genka.ukeire_tanka_shuusei(db, "suzuki", no, "1210")
    assert (r["mae_tanka"], r["ukeire_tanka"]) == (D("1200"), D("1210"))
    assert (await genka.ukeire_tanka_shuusei(db, "suzuki", no, ""))["ukeire_tanka"] is None   # 未入力に戻す
    with pytest.raises(GyoumuError) as e:
        await genka.ukeire_tanka_shuusei(db, "suzuki", no, "-5")
    assert e.value.code == "TANKA_FUSEI"
    with pytest.raises(GyoumuError) as e:
        await genka.ukeire_tanka_shuusei(db, "suzuki", "RC-XXX", "1")
    assert e.value.code == "MASTER_NASHI"
    await _shime(db, "B", "2026-11", jst(28, 13))          # ほかの法人の締めは関係ない
    await genka.ukeire_tanka_shuusei(db, "suzuki", no, "1200")
    await _shime(db, "A", "2026-11", jst(28, 13))
    with pytest.raises(GyoumuError) as e:
        await genka.ukeire_tanka_shuusei(db, "suzuki", no, "1220")
    assert e.value.code == "TANKA_SHIME_ZUMI" and "2026-11" in e.value.message
    # 11月の締めの後（11/29）に登録した受入は 11月に属するが、次の締め（12月）までは直せる
    set_clock(jst(29, 9))
    late = await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=await _hin(db, "PL-MAT-11"),
                             suuryou=5, torihikisaki_cd="T-SUP01")
    assert (await genka.ukeire_tanka_shuusei(db, "suzuki", late["ukeire_no"], "1240"))["ukeire_tanka"] == D("1240")
    await _shime(db, "A", "2026-12", jst(29, 23))
    with pytest.raises(GyoumuError) as e:
        await genka.ukeire_tanka_shuusei(db, "suzuki", late["ukeire_no"], "1250")
    assert e.value.code == "TANKA_SHIME_ZUMI" and "2026-12" in e.value.message
    # 締めの判定（属する月・登録日時）
    hj = await _id(db, "SELECT houjin_id AS id FROM M_HOUJIN WHERE houjin_cd = 'A'")
    assert (await genka.shime_zumi(db, hj, "2026-11", jst(20, 9)))["shime_nengetsu"] == "2026-11"
    assert (await genka.shime_zumi(db, hj, "2026-11", jst(29, 9)))["shime_nengetsu"] == "2026-12"
    assert await genka.shime_zumi(db, hj, "2027-01", jst(29, 9)) is None
    assert genka.nengetsu(jst(1, 8), "Asia/Tokyo") == "2026-11" and genka.nengetsu(jst(1, 8), "UTC") == "2026-10"


async def test_ukeire_joho(db):
    """訂正のダイアログに出す受入の内容（genka.ukeire_joho）と、移動・出荷・受入の一覧の受入済みの行の単価（DESIGN_NOTES 149）。"""
    no = "RC-JP1-261116-0001"
    set_clock(jst(28, 12))
    j = await genka.ukeire_joho(db, no)
    assert (j["ukeire_no"], j["houjin_cd"], j["tsuuka_cd"], j["itm_cd"], j["tani"]) == (no, "A", "JPY", "PL-MAT-11", "kg")
    assert j["ukeire_tanka"] == D("1200") and j["suuryou"] == D("50") and j["shime_nengetsu"] is None
    with pytest.raises(GyoumuError) as e:
        await genka.ukeire_joho(db, "RC-XXX")
    assert e.value.code == "MASTER_NASHI"
    await _shime(db, "A", "2026-11", jst(28, 13))
    assert (await genka.ukeire_joho(db, no))["shime_nengetsu"] == "2026-11"
    # 一覧の受入済みの行：受入番号・単価・受入法人の通貨
    d = await idou.denpyou_shousai(db, "SH-TH1-261126-0001")
    uk = d["lots"][0]["ukeire"]
    assert uk["ukeire_no"] == "RC-JP1-261127-0001" and uk["ukeire_tanka"] == D("820") and uk["tsuuka_cd"] == "JPY"
    uk = (await idou.denpyou_shousai(db, "SH-JP2-261124-0001"))["lots"][0]["ukeire"]
    assert uk["houjin_cd"] == "B" and uk["tsuuka_cd"] == "THB" and uk["ukeire_tanka"] == D("28.5")


async def test_hoshu_genka(db):
    """マスタ保守のまとまり「原価」：登録・変更・削除と整合の確かめ。"""
    g = {x["group"]: x for x in hoshu.hoshu_tables()}
    assert [t["table"] for t in g["原価"]["tables"]] == ["M_SHIIRE_TANKA", "M_CHINRITSU"]
    assert g["原価"]["kengen"] == [("GENKA", "WRITE")] and g["品目"]["kengen"] == [("MASTER", "WRITE")]
    cols = {c["col"]: c for c in hoshu.hoshu_meta("M_SHIIRE_TANKA")["columns"]}
    assert cols["tanka"]["kind"] == "num" and cols["tekiyou_kaishi_bi"]["kind"] == "date" and cols["tani"]["required"]
    a = await _id(db, "SELECT houjin_id AS id FROM M_HOUJIN WHERE houjin_cd = 'A'")
    b = await _id(db, "SELECT houjin_id AS id FROM M_HOUJIN WHERE houjin_cd = 'B'")
    v = {"houjin_id": a, "torihikisaki_id": await _tori(db, "T-SUP01"), "hinmoku_id": await _hin(db, "PL-MAT-14"),
         "tani": "L", "tekiyou_kaishi_bi": "2026-12-01", "tanka": "1850"}
    r = await hoshu.hoshu_hozon(db, "suzuki", "M_SHIIRE_TANKA", v)
    assert r["tanka"] == D("1850")
    r = await hoshu.hoshu_hozon(db, "suzuki", "M_SHIIRE_TANKA", {"tanka": "1900"}, r["id"])
    assert r["tanka"] == D("1900")
    assert (await genka.shiire_tanka(db, torihikisaki_id=v["torihikisaki_id"], hinmoku_id=v["hinmoku_id"], tani="L",
                                     hizuke="2026-12-05"))["tanka"] == D("1900")
    for over, code in [({}, "HOSHU_JUUFUKU"), ({"tekiyou_kaishi_bi": "2027-01-01", "tani": "kg"}, "HOSHU_CHECK"),
                       ({"tekiyou_kaishi_bi": "2027-01-01", "torihikisaki_id": await _tori(db, "T-THSUP")}, "HOSHU_CHECK"),
                       ({"tekiyou_kaishi_bi": "2027-01-01", "tanka": "-1"}, "HOSHU_CHECK")]:
        with pytest.raises(GyoumuError) as e:
            await hoshu.hoshu_hozon(db, "suzuki", "M_SHIIRE_TANKA", {**v, **over})
        assert e.value.code == code, over
    jp1 = await _id(db, "SELECT kyoten_id AS id FROM M_KYOTEN WHERE kyoten_cd = 'JP1'")
    kk1 = await _id(db, "SELECT sagyouku_id AS id FROM M_SAGYOUKU WHERE sagyouku_cd = 'KK1'")   # JP2 の作業区
    sm1 = await _id(db, "SELECT sagyouku_id AS id FROM M_SAGYOUKU WHERE sagyouku_cd = 'SM1'")
    cv = {"houjin_id": a, "kyoten_id": jp1, "sagyouku_id": sm1, "tekiyou_kaishi_bi": "2026-12-01", "chinritsu": "3700"}
    r = await hoshu.hoshu_hozon(db, "suzuki", "M_CHINRITSU", cv)
    assert (await genka.chinritsu(db, sagyouku_id=sm1, hizuke="2026-12-01"))["chinritsu"] == D("3700")
    for over in ({"sagyouku_id": kk1, "tekiyou_kaishi_bi": "2027-01-01"}, {"houjin_id": b, "tekiyou_kaishi_bi": "2027-01-01"}):
        with pytest.raises(GyoumuError) as e:
            await hoshu.hoshu_hozon(db, "suzuki", "M_CHINRITSU", {**cv, **over})
        assert e.value.code == "HOSHU_CHECK"
    await hoshu.hoshu_sakujo(db, "suzuki", "M_CHINRITSU", r["id"])
    assert (await genka.chinritsu(db, sagyouku_id=sm1, hizuke="2026-12-01"))["chinritsu"] == D("3600")


async def test_kengen_genka(db):
    """ロール「原価」：原価の承認（単価・賃率の保守、締め、金額の照会）。ほかの利用者は持たない（ADMIN は全権）。"""
    assert "GENKA" in kengen.KINOU
    s = await kengen.riyousha_kengen(db, "suzuki")
    assert s["roles"] == ["GENKA"] and s["role_mei"] == ["原価"] and s["kengen"]["GENKA"] == "APPROVE"
    assert kengen.kengen_ari(s, [("GENKA", "WRITE")]) and kengen.kengen_ari(s, [("ZAIKO", "READ")])
    assert not kengen.kengen_ari(s, [("MASTER", "WRITE")])
    for login in ("takahashi", "ito", "nakamura"):
        assert not kengen.kengen_ari(await kengen.riyousha_kengen(db, login), [("GENKA", "READ")]), login
    assert kengen.kengen_ari(await kengen.riyousha_kengen(db, "admin"), [("GENKA", "APPROVE")])
    assert (await kengen.kengen_hyou(db))["hyou"]["GENKA:GENKA"] == "APPROVE"


async def test_upgrade_adds_genka(db):
    """原価の表・列が無い版の DB に migrate.upgrade が足し（schema.sql と同じ定義）、サンプルのマスタを入れる。2回目は何もしない。"""
    from genpin.db import migrate
    from genpin.schema.seed import CHINRITSU, SHIIRE_TANKA

    sql = """SELECT table_name, column_name, data_type, numeric_precision, numeric_scale, is_nullable, column_default
               FROM information_schema.columns WHERE table_schema = 'public'
                AND table_name IN ('m_shiire_tanka', 'm_chinritsu', 't_getsuji_shime', 't_getsuji_shime_meisai', 't_ukeire')
              ORDER BY table_name, column_name"""   # 足した列は表の最後に付くので、並びは比べない
    ck = """SELECT c.conname, pg_get_constraintdef(c.oid) AS d FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
             WHERE t.relname IN ('m_shiire_tanka', 'm_chinritsu', 't_getsuji_shime', 't_getsuji_shime_meisai', 't_ukeire')
             ORDER BY 1"""
    ix = """SELECT indexname, indexdef FROM pg_indexes
             WHERE tablename IN ('m_shiire_tanka', 'm_chinritsu', 't_getsuji_shime', 't_getsuji_shime_meisai') ORDER BY 1"""
    before = (await db.query(sql), await db.query(ck), await db.query(ix))
    await db.exec_script("""DROP TABLE T_GETSUJI_SHIME_LOT; DROP TABLE T_GETSUJI_SHIME_MEISAI; DROP TABLE T_GETSUJI_SHIME;
                            DROP TABLE M_CHINRITSU;
                            DROP TABLE M_SHIIRE_TANKA; ALTER TABLE T_UKEIRE DROP COLUMN UKEIRE_TANKA;""")
    done = await migrate.upgrade(db)
    assert {"t_ukeire.ukeire_tanka", "m_shiire_tanka.shiire_tanka_id", "t_getsuji_shime.getsuji_shime_id",
            "t_getsuji_shime_lot.getsuji_shime_lot_id"} <= set(done)
    assert (await db.query(sql), await db.query(ck), await db.query(ix)) == before
    assert len(await db.query("SELECT 1 FROM M_SHIIRE_TANKA")) == len(SHIIRE_TANKA)
    assert len(await db.query("SELECT 1 FROM M_CHINRITSU")) == len(CHINRITSU)
    assert len(await db.query("SELECT 1 FROM M_USER WHERE login_id = 'suzuki'")) == 1     # 既にあるロール・利用者は足さない
    assert await migrate.upgrade(db) == []
    assert await db.query("SELECT 1 FROM pg_trigger WHERE tgname = 'tr_kansa_m_shiire_tanka'")
