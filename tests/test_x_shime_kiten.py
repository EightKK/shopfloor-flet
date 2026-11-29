"""(x) 締めを起点にした受払表・原価（月次締めロット）：起点から作った結果と全期間から作った結果（数量・金額・明細・期首・期末・
輸送中・警告・CSV）の一致。締めを重ねる、締めの後に過去の日時の取引を登録する、締めをまたぐ移動・工程の移り・取消、締めた月に
作られて後で動くロット。読む件数が減ること、保存したロットの状態が全期間から作った状態と同じこと、移行で作り直すこと。
締めた期間に効く仕入単価・賃率の変更を止めること、締めた月の明細が保存値と合うこと。"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from genpin.db.base import set_clock
from genpin.services import genka_keisan as GK, hoshu, idou, koutei_jisseki as kj, lot_henkan, ukeharai as U
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst

JST = timezone(timedelta(hours=9))


def at(y, mo, d, hh, mm=0):
    return datetime(y, mo, d, hh, mm, tzinfo=JST)


async def _zenkikan(monkeypatch, fn):
    """fn() を起点から（今の作り方）と全期間から（起点を使わない）の2回流し、両方を返す。"""
    a = await fn()
    monkeypatch.setattr(U, "_KITEN", False)
    try:
        b = await fn()
    finally:
        monkeypatch.setattr(U, "_KITEN", True)
    return a, b


async def _kanryou(db, no, t0, t1, souchi=None, **kw):
    set_clock(t0)
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1001", sagyouku_cd="PL1",
                        souchi_cd=souchi)
    y = await kj.lot_yomikomi(db, no, "JP1")
    for b in y["buzai"]:
        m = (await db.query("""SELECT genpinhyo_no FROM T_LOT WHERE hinmoku_id = $1 AND genzai_suuryou > 0 AND horyuu_flg = 0
                                AND butsuri_joutai_kbn = 'STOCK' ORDER BY genpinhyo_no LIMIT 1""", [b["hinmoku_id"]]))
        await kj.buzai_scan(db, "takahashi", j["koutei_jisseki_id"], m[0]["genpinhyo_no"])
    set_clock(t1)
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], **kw)
    return j["koutei_jisseki_id"]


async def _ukeire(db, qty, t, okure=None):
    """PL-MAT-11 の受入（仕入単価マスタの単価）。okure を渡すと、登録の後に発生日時をその日時にする（遅れて登録された取引）。"""
    set_clock(t)
    hid = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'PL-MAT-11'"))[0]["hinmoku_id"]
    u = await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=hid, suuryou=qty,
                          torihikisaki_cd="T-SUP01", hokan_basho_cd="SHELF")
    lot_id = (await db.query("SELECT lot_id FROM T_UKEIRE WHERE ukeire_no = $1", [u["ukeire_no"]]))[0]["lot_id"]
    if okure:
        await db.execute("UPDATE T_LOT_UKEHARAI SET hassei_nichiji = $1 WHERE lot_id = $2", [okure, lot_id])
        await db.execute("UPDATE T_UKEIRE SET ukeire_nichiji = $1 WHERE lot_id = $2", [okure, lot_id])
        await db.execute("UPDATE T_LOT_KOUTEI_RIREKI SET hassei_nichiji = $1 WHERE lot_id = $2", [okure, lot_id])
    return (await db.query("SELECT genpinhyo_no FROM T_LOT WHERE lot_id = $1", [lot_id]))[0]["genpinhyo_no"]


async def _subete(db, tsuki, kikan, meisai_kensuu=6):
    """比べる結果をまとめて作る：月ごとの金額の受払表（法人A・B）・金額の CSV（集計・明細＝全行の明細）、期間ごとの数量の
    受払表（全法人・A）・CSV（集計・明細）、輸送中・移動のある行と先頭の行の明細（数量・金額）。"""
    out = {}
    for m in tsuki:
        a, b = GK.tsuki_kikan(m)
        for hj in ("A", "B"):
            h = await GK.kingaku_hyou(db, houjin_cd=hj, nengetsu=m)
            out[("kingaku", hj, m)] = h
            rows = [r for r in h["rows"] if r["yusouchuu"] or r["suuryou"]["IDOU_IRI"] or r["kingaku"]["KAKOUHI"]]
            for r in (rows + h["rows"])[:meisai_kensuu]:
                out[("kingaku_meisai", hj, m, tuple(r["key"].values()))] = await GK.kingaku_meisai(db, **r["key"], nengetsu=m)
        for shurui in ("SHUUKEI", "MEISAI"):
            out[("kingaku_csv", shurui, m)] = await U.ukeharai_csv(db, shurui=shurui, kaishi=a, shuuryou=b, kingaku=True)
    for a, b in kikan:
        for hj in (None, "A"):
            h = await U.ukeharai_hyou(db, houjin_cd=hj, kaishi=a, shuuryou=b)
            out[("suuryou", hj, a, b)] = h
        rows = [r for r in h["rows"] if r["yusouchuu"] or r["suuryou"]["IDOU_IRI"] or r["suuryou"]["IDOU_DE"]]
        for r in (rows + h["rows"])[:meisai_kensuu]:
            out[("suuryou_meisai", a, b, tuple(r["key"].values()))] = await U.ukeharai_meisai(db, **r["key"], kaishi=a,
                                                                                              shuuryou=b)
        for shurui in ("SHUUKEI", "MEISAI"):
            out[("suuryou_csv", shurui, a, b)] = await U.ukeharai_csv(db, shurui=shurui, kaishi=a, shuuryou=b)
    return out


async def _kurabe(db, monkeypatch, tsuki, kikan):
    a, b = await _zenkikan(monkeypatch, lambda: _subete(db, tsuki, kikan))
    assert a.keys() == b.keys()
    for k in a:
        assert a[k] == b[k], k
    return a


async def _joutai_kurabe(db, hj, nengetsu):
    """保存した月次締めロット＝全期間から作ったその時点のロットの状態（締めの後に過去の取引が登録されたロットは除く）。"""
    hid = (await db.query("SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = $1", [hj]))[0]["houjin_id"]
    s = (await db.query("SELECT getsuji_shime_id, shime_nichiji FROM T_GETSUJI_SHIME WHERE houjin_id = $1 "
                        "AND shime_nengetsu = $2 AND sakujo_flg = 0", [hid, nengetsu]))[0]
    rows = {r["lot_id"]: r for r in await db.query("SELECT * FROM T_GETSUJI_SHIME_LOT WHERE getsuji_shime_id = $1 "
                                                   "AND sakujo_flg = 0", [s["getsuji_shime_id"]])}
    T = U.kiten_nichiji(nengetsu)
    ctx = await GK._ctx(db, hid, toraeru=[T])
    full = ctx.toraeta[T]
    okure = {r["lot_id"] for r in await db.query(
        "SELECT lot_id FROM T_LOT_UKEHARAI WHERE hassei_nichiji < $1 AND touroku_nichiji > $2", [T, s["shime_nichiji"]])}
    assert set(rows) - okure == set(full) - okure
    for lid in set(rows) - okure:
        r, x = rows[lid], full[lid]
        de = x["de"]
        assert (r["kyoten_id"], r["koutei_group_step_id"], bool(r["koutei_shuuryou_flg"]), bool(r["ukeharai_ari_flg"]),
                r["suuryou"], r["yusou_suuryou"], r["koutei_group_cd"], r["koutei_cd"], bool(r["zenkikan_flg"])) == \
            (x["kyoten_id"], x["koutei_group_step_id"], x["done"], x["born"], x["bal"], x["transit"],
             x["koutei_group_cd"], x["koutei_cd"], x["zenkikan"]), lid
        assert r["idou_denpyou_id"] == (de["idou_denpyou_id"] if de else None)
        if de:
            assert (r["idou_moto_kyoten_id"], r["idou_moto_koutei_group_cd"], r["idou_moto_koutei_cd"], r["yusou_nengetsu"]) == \
                (de["kyoten_id"], de["koutei_group_cd"], de["koutei_cd"], ctx.month[de["seq"]])
    return rows


def _meisai_hozonchi(m, row):
    """締めた月の明細の金額を列ごとに足すと、保存した列の金額になる（期首＋明細の和＝期末）。"""
    for cd in U.DOUKI_RETSU:
        s = sum((x["kingaku"] for x in m["meisai"] if x["retsu_cd"] == cd), D(0))
        assert U.RETSU_BY_CD[cd]["fugou"] * s == row["kingaku"][cd], (cd, row["key"])
        q = sum((x["zougen"] for x in m["meisai"] if x["retsu_cd"] == cd), D(0))
        assert U.RETSU_BY_CD[cd]["fugou"] * q == row["suuryou"][cd], (cd, row["key"])
    last = m["meisai"][-1]["kingaku_zandaka"] if m["meisai"] else m["kishu_kingaku"]
    assert last == m["kimatsu_kingaku"] == row["kimatsu_kingaku"]


async def test_kiten_itchi(db, monkeypatch):
    """締めを2回重ね、締めをまたぐ移動・工程・取消、締めた月に作られて後で動くロット、締めの後に過去の日時で登録した取引で、
    起点から作った結果が全期間から作った結果と一致する。読む件数は減る。"""
    # ---- 11月：前処理の着手（12月に完了）、仕掛のロットの分割。1781 は 11/27 から輸送中 ----
    set_clock(at(2026, 11, 28, 9))
    j1802 = await kj.kaishi(db, "takahashi", genpinhyo_no="JP1-0004821802", kyoten_cd="JP1", sagyousha_cd="S1001",
                            sagyouku_cd="PL1")
    set_clock(at(2026, 11, 28, 11))
    await lot_henkan.bunkatsu(db, "ito", "JP1-0004821808", [50], "JP1", henkan_riyuu_kbn="SAMPLE")
    # ---- 12/1 に11月を締める（A・B） ----
    set_clock(at(2026, 12, 1, 10))
    ra = await GK.getsuji_shime(db, "suzuki", "A", "2026-11")
    await GK.getsuji_shime(db, "admin", "B", "2026-11")
    assert ra["lot_suu"] > 0
    yus = await db.query("SELECT l.genpinhyo_no, s.yusou_suuryou, s.yusou_nengetsu FROM T_GETSUJI_SHIME_LOT s "
                         "JOIN T_LOT l ON l.lot_id = s.lot_id WHERE s.getsuji_shime_id = $1 AND s.yusou_suuryou IS NOT NULL",
                         [ra["getsuji_shime_id"]])
    assert [(r["genpinhyo_no"], r["yusou_suuryou"], r["yusou_nengetsu"]) for r in yus] == [("JP1-0004821781", D(180), "2026-11")]
    await _joutai_kurabe(db, "A", "2026-11")
    await _kurabe(db, monkeypatch, ["2026-12"], [("2026-12-01", "2026-12-31")])

    # ---- 12月：11月に着手した工程の完了、輸送中の到着、11月に作られたロットの工程（選別）、12月の受入と出発（輸送中のまま
    #      12月を締める）、仕掛の分割、11月の日時の受入を遅れて登録 ----
    set_clock(at(2026, 12, 2, 10))
    await kj.kanryou(db, "takahashi", j1802["koutei_jisseki_id"], ryouhin_suu=496, furyou={"DAKON": 3, "IBUTSU": 1})
    new_lot = await _ukeire(db, 10, at(2026, 12, 3, 9))
    set_clock(at(2026, 12, 3, 10))
    d1781 = (await db.query("SELECT idou_denpyou_no FROM T_IDOU_DENPYOU WHERE joutai_kbn = 'TRANSIT'"))[0]["idou_denpyou_no"]
    await idou.idou_touchaku(db, "ito", d1781)
    j1785 = await _kanryou(db, "JP1-0004821785", at(2026, 12, 4, 9), at(2026, 12, 4, 10), souchi="PL-300-07",
                           rank_suu={"A": 400, "B": 80})
    set_clock(at(2026, 12, 5, 9))
    mv = await idou.idou_shuppatsu(db, "ito", new_lot, "JP2")
    set_clock(at(2026, 12, 6, 9))
    await lot_henkan.bunkatsu(db, "ito", "JP1-0004821808", [20], "JP1", henkan_riyuu_kbn="SAMPLE")
    await _ukeire(db, 4, at(2026, 12, 7, 9), okure=at(2026, 11, 30, 17))
    set_clock(at(2026, 12, 10, 9))
    r = await _kurabe(db, monkeypatch, ["2026-11", "2026-12"],
                      [("2026-12-01", "2026-12-31"), ("2026-12-05", "2026-12-31"), ("2026-11-01", "2026-11-30")])
    # 遅れて登録した受入（11/30）は12月の金額に入り、日で数える受払表では11月に入る
    r12 = next(x for x in r[("kingaku", "A", "2026-12")]["rows"] if x["itm_cd"] == "PL-MAT-11" and x["kyoten_cd"] == "JP1")
    assert r12["suuryou"]["UKEIRE"] == D(14)
    # 読む件数：12月の試算は11月の締めより後（と遅れて登録したロット）の分だけ
    kensuu = {}
    for kiten in (True, False):
        monkeypatch.setattr(U, "_KITEN", kiten)
        U._KENSUU.clear()
        await GK.kingaku_hyou(db, houjin_cd="A", nengetsu="2026-12")
        kensuu[kiten] = dict(U._KENSUU)
    monkeypatch.setattr(U, "_KITEN", True)
    assert kensuu[True]["ukeharai"] < kensuu[False]["ukeharai"] and kensuu[True]["rireki"] < kensuu[False]["rireki"]

    # ---- 1/2 に12月を締める。12/5 に出発したロットは輸送中のまま（移動出の月は12月） ----
    set_clock(at(2027, 1, 2, 10))
    rd = await GK.getsuji_shime(db, "suzuki", "A", "2026-12")
    await GK.getsuji_shime(db, "admin", "B", "2026-12")
    yus = await db.query("SELECT l.genpinhyo_no, s.yusou_suuryou, s.yusou_nengetsu, s.idou_moto_koutei_cd FROM T_GETSUJI_SHIME_LOT s "
                         "JOIN T_LOT l ON l.lot_id = s.lot_id WHERE s.getsuji_shime_id = $1 AND s.yusou_suuryou IS NOT NULL",
                         [rd["getsuji_shime_id"]])
    assert [(x["genpinhyo_no"], x["yusou_suuryou"], x["yusou_nengetsu"], x["idou_moto_koutei_cd"]) for x in yus] == [
        (new_lot, D(10), "2026-12", "")]
    await _joutai_kurabe(db, "A", "2026-12")

    # ---- 1月：締めをまたいだ移動の到着、12月の完了の取消（品目が変わる選別と変わらない前処理）、12月・11月の日時の受入を
    #      遅れて登録 ----
    set_clock(at(2027, 1, 3, 10))
    await idou.idou_touchaku(db, "ito", mv["idou_denpyou_no"])
    set_clock(at(2027, 1, 4, 9))
    await kj.kanryou_torikeshi(db, "nakamura", j1785)
    set_clock(at(2027, 1, 4, 10))
    await kj.kanryou_torikeshi(db, "nakamura", j1802["koutei_jisseki_id"])
    await _ukeire(db, 3, at(2027, 1, 5, 9), okure=at(2026, 12, 31, 17))
    await _ukeire(db, 2, at(2027, 1, 5, 10), okure=at(2026, 11, 29, 12))
    set_clock(at(2027, 1, 10, 9))
    r = await _kurabe(db, monkeypatch, ["2026-11", "2026-12", "2027-01"],
                      [("2027-01-01", "2027-01-31"), ("2026-12-01", "2026-12-31"), ("2026-12-15", "2027-01-31"),
                       ("2026-11-01", "2026-11-30")])
    h1 = r[("kingaku", "A", "2027-01")]
    assert h1["shisan"] and h1["keikoku"] == []
    j = next(x for x in h1["rows"] if x["itm_cd"] == "PL-MAT-11" and x["kyoten_cd"] == "JP1")
    assert j["suuryou"]["UKEIRE"] == D(5)            # 12/31 と 11/29 の日時で遅れて登録した受入は1月に入る
    s = next(x for x in h1["rows"] if x["itm_cd"] == "PL-MAT-11" and x["kyoten_cd"] == "JP2")
    moto = next(x for x in r[("kingaku", "A", "2026-12")]["rows"] if x["itm_cd"] == "PL-MAT-11" and x["kyoten_cd"] == "JP1")
    assert s["suuryou"]["IDOU_IRI"] == D(10)       # 12月の移動元の平均単価（保存値）で受ける
    assert s["kingaku"]["IDOU_IRI"] == (moto["heikin_tanka"] * 10).quantize(D(1)) and s["kishu_zan"] == 0
    # 締めた月（11月・12月）の明細は保存値と合う
    for m in ("2026-11", "2026-12"):
        h = r[("kingaku", "A", m)]
        assert not h["shisan"]
        for row in h["rows"]:
            _meisai_hozonchi(await GK.kingaku_meisai(db, **row["key"], nengetsu=m), row)
    # 読む件数：1月の試算は12月の締めより後の分（と遅れて登録したロットの全期間）
    for kiten in (True, False):
        monkeypatch.setattr(U, "_KITEN", kiten)
        U._KENSUU.clear()
        await GK.kingaku_hyou(db, houjin_cd="A", nengetsu="2027-01")
        await U.ukeharai_hyou(db, houjin_cd="A", kaishi="2027-01-01", shuuryou="2027-01-31")
        kensuu[kiten] = dict(U._KENSUU)
    monkeypatch.setattr(U, "_KITEN", True)
    assert kensuu[True]["ukeharai"] * 3 < kensuu[False]["ukeharai"]
    assert kensuu[True]["rireki"] * 3 < kensuu[False]["rireki"]
    await assert_balances(db)

    # ---- 月次締めロットの表が無かった版の DB：移行で締めた月ごとに作り直し、結果は変わらない ----
    from genpin.db import migrate
    await db.exec_script("DROP TABLE T_GETSUJI_SHIME_LOT;")
    assert "t_getsuji_shime_lot.getsuji_shime_lot_id" in await migrate.upgrade(db)
    n = (await db.query("SELECT count(*) AS n FROM T_GETSUJI_SHIME_LOT WHERE sakujo_flg = 0"))[0]["n"]
    assert n > 0
    await _joutai_kurabe(db, "A", "2026-12")
    r2 = await _kurabe(db, monkeypatch, ["2026-12", "2027-01"], [("2027-01-01", "2027-01-31")])
    assert r2[("kingaku", "A", "2027-01")] == r[("kingaku", "A", "2027-01")]


async def test_kiten_zenkikan_lot(db, monkeypatch):
    """起点の状態を使えないロット（締めの後に起点より前の日時の工程の移りが登録された・分割でつながる）は全期間から
    再現し、結果は一致する。締めが無ければ全期間から。"""
    set_clock(at(2026, 12, 1, 10))
    await GK.getsuji_shime(db, "suzuki", "A", "2026-11")
    # 11/30 の日時で 1808 の工程の移り（スキップ）を締めの後に登録する（オフラインの同期など）
    l = (await db.query("SELECT * FROM T_LOT WHERE genpinhyo_no = 'JP1-0004821808'"))[0]
    st = (await db.query("""SELECT s.koutei_group_step_id FROM M_KOUTEI_GROUP_STEP s JOIN M_KOUTEI_GROUP g
                              ON g.koutei_group_id = s.koutei_group_id WHERE g.koutei_group_cd = 'G-KK' AND s.step_no = 10"""))
    await db.execute("""INSERT INTO T_LOT_KOUTEI_RIREKI (houjin_id, lot_id, bop_shiyou_kasho_id, koutei_group_step_id,
                          jishou_kbn, kyoten_id, hassei_nichiji, tourokusha, touroku_shori, koushinsha, koushin_shori,
                          touroku_nichiji, koushin_nichiji)
                        VALUES ($1, $2, $3, $4, 'SKIP', $5, $6, 'test', 'TEST', 'test', 'TEST', $7, $7)""",
                     [l["shoyuu_houjin_id"], l["lot_id"], l["genzai_bop_shiyou_kasho_id"], st[0]["koutei_group_step_id"],
                      l["shozai_kyoten_id"], at(2026, 11, 30, 12), at(2026, 12, 2, 9)])
    set_clock(at(2026, 12, 3, 9))
    await lot_henkan.bunkatsu(db, "ito", "JP1-0004821808", [10], "JP1", henkan_riyuu_kbn="SAMPLE")
    kiten = await U._kiten(db, l["shoyuu_houjin_id"], "2026-11")
    d = await U._load(db, l["shoyuu_houjin_id"], kiten)
    assert l["lot_id"] in d["saigen"] and l["lot_id"] not in d["kiten_st"]
    await _kurabe(db, monkeypatch, ["2026-12"], [("2026-12-01", "2026-12-31")])
    # 全期間からと指定した（ZENKIKAN_FLG）ロットも全期間から再現する（輸送中の 1781 で確かめる）
    l81 = (await db.query("SELECT lot_id FROM T_LOT WHERE genpinhyo_no = 'JP1-0004821781'"))[0]["lot_id"]
    await db.execute("UPDATE T_GETSUJI_SHIME_LOT SET zenkikan_flg = 1 WHERE lot_id = $1", [l81])
    d = await U._load(db, l["shoyuu_houjin_id"], await U._kiten(db, l["shoyuu_houjin_id"], "2026-11"))
    assert l81 in d["saigen"] and d["kiten_de"] == []
    await _kurabe(db, monkeypatch, ["2026-12"], [("2026-12-01", "2026-12-31")])
    # 締めが無い法人は全期間から（起点は None）
    await db.execute("UPDATE T_GETSUJI_SHIME SET sakujo_flg = 1")
    assert await U._kiten(db, l["shoyuu_houjin_id"], "2026-11") is None
    await _kurabe(db, monkeypatch, ["2026-11"], [("2026-12-01", "2026-12-31")])


async def test_shime_master_kotei(db):
    """締めた期間に効く仕入単価・賃率は、マスタ保守（保存・削除・一括取込）で登録・変更・削除できない（有効開始日が
    最後に締めた月の末日以前。変更前・変更後のどちらでも）。締めの後の日付の行は今までどおり。"""
    a = (await db.query("SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = 'A'"))[0]["houjin_id"]
    jp1 = (await db.query("SELECT kyoten_id FROM M_KYOTEN WHERE kyoten_cd = 'JP1'"))[0]["kyoten_id"]
    sm1 = (await db.query("SELECT sagyouku_id FROM M_SAGYOUKU WHERE sagyouku_cd = 'SM1'"))[0]["sagyouku_id"]
    cv = {"houjin_id": a, "kyoten_id": jp1, "sagyouku_id": sm1, "chinritsu": "3700"}

    async def ng(fn):
        with pytest.raises(GyoumuError) as e:
            await fn
        assert e.value.code == "TANKA_MASTER_SHIME_ZUMI" and e.value.level == "ERROR"
        return e.value

    # サンプルは 2026-10 まで締めてある：10/31 以前は不可、11/1 から可
    e = await ng(hoshu.hoshu_hozon(db, "suzuki", "M_CHINRITSU", {**cv, "tekiyou_kaishi_bi": "2026-10-31"}))
    assert "2026-10" in e.message and "2026-11-01" in e.message
    r = await hoshu.hoshu_hozon(db, "suzuki", "M_CHINRITSU", {**cv, "tekiyou_kaishi_bi": "2026-11-01"})
    # 11月を締めると、11/1 の行は変更・削除できない。12/1 の行は登録でき、11月の日付への変更（変更後）は不可
    set_clock(at(2026, 12, 1, 10))
    await GK.getsuji_shime(db, "suzuki", "A", "2026-11")
    await ng(hoshu.hoshu_hozon(db, "suzuki", "M_CHINRITSU", {"chinritsu": "3800"}, r["id"]))
    await ng(hoshu.hoshu_sakujo(db, "suzuki", "M_CHINRITSU", r["id"]))
    r2 = await hoshu.hoshu_hozon(db, "suzuki", "M_CHINRITSU", {**cv, "tekiyou_kaishi_bi": "2026-12-01"})
    await ng(hoshu.hoshu_hozon(db, "suzuki", "M_CHINRITSU", {"tekiyou_kaishi_bi": "2026-11-30"}, r2["id"]))
    assert (await hoshu.hoshu_hozon(db, "suzuki", "M_CHINRITSU", {"chinritsu": "3900"}, r2["id"]))["chinritsu"] == D(3900)
    await hoshu.hoshu_sakujo(db, "suzuki", "M_CHINRITSU", r2["id"])
    # 仕入単価も同じ（11/20 の改定の行は11月に効く）
    sid = (await db.query("SELECT shiire_tanka_id FROM M_SHIIRE_TANKA WHERE tekiyou_kaishi_bi = '2026-11-20'"))[0]["shiire_tanka_id"]
    await ng(hoshu.hoshu_hozon(db, "suzuki", "M_SHIIRE_TANKA", {"tanka": "1300"}, sid))
    await ng(hoshu.hoshu_sakujo(db, "suzuki", "M_SHIIRE_TANKA", sid))
    # 一括取込も同じ（1行でも止まれば何も入らない）
    head = ["HOUJIN_ID", "TORIHIKISAKI_ID", "HINMOKU_ID", "TANI", "TEKIYOU_KAISHI_BI", "TANKA"]
    with pytest.raises(GyoumuError) as e:
        await hoshu.torikomi(db, "suzuki", "M_SHIIRE_TANKA", head,
                             [["A", "T-SUP01", "PL-MAT-12", "L", "2026-12-01", "2700"],
                              ["A", "T-SUP01", "PL-MAT-12", "L", "2026-11-15", "2650"]])
    assert e.value.code == "HOSHU_TORIKOMI_ERR" and "3行目" in e.value.message and "2026-11" in e.value.message
    assert not await db.query("SELECT 1 FROM M_SHIIRE_TANKA WHERE tanka = 2700")
    res = await hoshu.torikomi(db, "suzuki", "M_SHIIRE_TANKA", head, [["A", "T-SUP01", "PL-MAT-12", "L", "2026-12-01", "2700"]])
    assert res["touroku"] == 1
    # 法人B は 10月までなので 11/15 の行を足せる（締めは法人ごと）
    b = (await db.query("SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = 'B'"))[0]["houjin_id"]
    th1 = (await db.query("SELECT kyoten_id FROM M_KYOTEN WHERE kyoten_cd = 'TH1'"))[0]["kyoten_id"]
    as1 = (await db.query("SELECT sagyouku_id FROM M_SAGYOUKU WHERE sagyouku_cd = 'AS1'"))[0]["sagyouku_id"]
    await hoshu.hoshu_hozon(db, "admin", "M_CHINRITSU", {"houjin_id": b, "kyoten_id": th1, "sagyouku_id": as1,
                                                         "tekiyou_kaishi_bi": "2026-11-15", "chinritsu": "230"})
