"""(v) 原価計算（総平均）と月次締め：手計算との一致、加工費、産出の按分（組立・選別）、移動・工程間振替・廃棄・棚卸調整・
取消の打ち消し、端数（JPY・THB）、金額の式、締め（順序・当月不可・欠けで止まる・後の取引・二重締め）、試算の警告、CSV。"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from genpin.db.base import set_clock
from genpin.services import genka, genka_keisan as GK, hinshitsu, hoshu, idou, koutei_jisseki as kj, ukeharai
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst

NOV = "2026-11"
JST = timezone(timedelta(hours=9))
UKE = ("UKEIRE", "SANSHUTSU", "KOUTEI_KARA", "IDOU_IRI", "KAKOUHI")


def dec1(hh=1, mm=0):
    return datetime(2026, 12, 1, hh, mm, tzinfo=JST)


def _row(h, kyoten, itm, sub1="", koutei=""):
    rs = [r for r in h["rows"] if r["kyoten_cd"] == kyoten and r["itm_cd"] == itm and r["sub1"] == sub1
          and r["koutei_cd"] == koutei]
    assert len(rs) <= 1
    return rs[0] if rs else None


def _check_shiki(h, keta):
    """全行で 期首＋受−払±調整＝期末（数量・金額とも）。金額は通貨の桁。"""
    for r in h["rows"]:
        for x in ("suuryou", "kingaku"):
            v = r[x]
            assert ukeharai.kimatsu_keisan(v["KISHU"], v) == v["KIMATSU"], (x, r["key"])
        for c, a in r["kingaku"].items():
            assert a == a.quantize(D(1).scaleb(-keta)), (c, a, r["key"])
        assert r["suuryou"]["KAKOUHI"] == 0


def _check_goukei(h):
    """拠点×品目で合計すると 前工程から＝次工程へ（金額も）。法人で合計すると 移動出＝移動入＋輸送中の増え（期首の輸送中は0）。"""
    tot = defaultdict(lambda: defaultdict(D))
    for r in h["rows"]:
        for c, a in r["kingaku"].items():
            tot[(r["kyoten_cd"], r["itm_cd"], r["sub1"])][c] += a
    for k, v in tot.items():
        assert v["KOUTEI_KARA"] == v["KOUTEI_E"], k
    de = sum((r["kingaku"]["IDOU_DE"] for r in h["rows"]), D(0))
    iri = sum((r["kingaku"]["IDOU_IRI"] for r in h["rows"]), D(0))
    yus = sum((r["kingaku"]["YUSOUCHUU"] for r in h["rows"]), D(0))
    return de, iri, yus


async def _hyou(db, hj="A", m=NOV):
    h = await GK.kingaku_hyou(db, houjin_cd=hj, nengetsu=m)
    _check_shiki(h, h["keta"])
    return h


async def _meisai(db, r, m=NOV):
    return await GK.kingaku_meisai(db, **r["key"], nengetsu=m)


async def test_seed_shisan(db):
    """サンプル：10月まで締めてあり（取引が無いので空）、11月は試算。警告は無く、式・振替・移動の合計が合う。"""
    set_clock(jst(28, 9))
    st = {x["houjin_cd"]: x for x in await GK.shime_joutai(db)}
    for hj in ("A", "B"):
        assert [s["nengetsu"] for s in st[hj]["shime"]] == ["2026-10"] and st[hj]["tsugi_nengetsu"] == NOV
        assert not st[hj]["tsugi_kanou"] and "まだ終わっていない" in st[hj]["tsugi_fuka_riyuu"]
    assert (await db.query("SELECT count(*) AS n FROM T_GETSUJI_SHIME_MEISAI"))[0]["n"] == 0
    oct_ = await _hyou(db, "A", "2026-10")
    assert oct_["shisan"] is False and oct_["rows"] == [] and oct_["shime_nichiji"].startswith("2026-11-15T22:00")   # 11/16 7:00 JST（DESIGN_NOTES 210）
    h = await _hyou(db)
    assert h["shisan"] is True and h["keikoku"] == [] and h["tsuuka_cd"] == "JPY" and h["keta"] == 0
    assert all(r["shisan"] and r["keikoku"] == [] for r in h["rows"])
    de, iri, yus = _check_goukei(h)
    assert de == iri + yus and yus > 0
    hb = await _hyou(db, "B")
    assert hb["tsuuka_cd"] == "THB" and hb["keta"] == 2 and hb["keikoku"] == []
    _check_goukei(hb)
    # 数量は日で数える受払表（11月）と同じ（遅れて登録された取引が無いので）
    q = await ukeharai.ukeharai_hyou(db, houjin_cd="A", kaishi="2026-11-01", shuuryou="2026-11-30")
    assert {tuple(r["key"].values()): r["suuryou"] for r in q["rows"]} == \
        {tuple(r["key"].values()): r["suuryou"] for r in h["rows"]}
    # 総平均の式（受の金額の端数の分だけずれる）
    for r in h["rows"]:
        den = r["suuryou"]["KISHU"] + sum((r["suuryou"][c] for c in UKE), D(0))
        num = r["kingaku"]["KISHU"] + sum((r["kingaku"][c] for c in UKE), D(0))
        if den > 0:
            assert abs(r["heikin_tanka"] * den - num) <= D(3), r["key"]


async def test_heikin_ukeire_2kai(db):
    """受入2回で単価が変わる：(1200×75＋1300×10)÷85。払出（投入）はその単価×数量を円で丸めたもの。"""
    set_clock(jst(28, 9))
    hid = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'PL-MAT-11'"))[0]["hinmoku_id"]
    r0 = _row(await _hyou(db), "JP1", "PL-MAT-11")
    assert r0["kingaku"]["UKEIRE"] == D(1200) * 75 and r0["heikin_tanka"] == D(1200)
    await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=hid, suuryou=10,
                      torihikisaki_cd="T-SUP01", hokan_basho_cd="SHELF", tanka="1300")
    r = _row(await _hyou(db), "JP1", "PL-MAT-11")
    p = (D(90000) + D(13000)) / D(85)
    assert r["suuryou"]["UKEIRE"] == D(85) and r["kingaku"]["UKEIRE"] == D(103000)
    assert r["heikin_tanka"] == genka.tanka_marume(p) == D("1211.764706")
    assert r["suuryou"]["TOUNYUU"] == D("7.5") and r["kimatsu_zan"] == D("77.5")
    m = await _meisai(db, r)
    # 払出は1行ごとに 単価×数量 を円で丸める
    tl = [x for x in m["meisai"] if x["retsu_cd"] == "TOUNYUU"]
    assert len(tl) >= 2 and all(x["kingaku"] == genka.kingaku_marume(x["zougen"] * D("1211.764706"), 0) for x in tl)
    tk = -sum((x["kingaku"] for x in tl), D(0))
    assert r["kingaku"]["TOUNYUU"] == tk and r["kingaku"]["KIMATSU"] == D(103000) - tk
    assert [x["kingaku"] for x in m["meisai"] if x["retsu_cd"] == "UKEIRE"] == [D(60000), D(30000), D(13000)]
    assert m["meisai"][-1]["kingaku_zandaka"] == m["kimatsu_kingaku"] == r["kingaku"]["KIMATSU"]
    # 受入単価を直すと試算が変わる（締めていない月）
    no = m["meisai"][-1]["hasseimoto_no"]
    await genka.ukeire_tanka_shuusei(db, "suzuki", no, "1400")
    r = _row(await _hyou(db), "JP1", "PL-MAT-11")
    assert r["kingaku"]["UKEIRE"] == D(104000)


async def test_kakouhi_kumitate(db):
    """組立（タイ・THB）：産出＝投入（メッキ品 200×28.50＋ピン 400×0.85）＋加工費、良品と不良に同じ単価で配る。
    品目が変わらない工程（最終検査）の加工費はその工程の行の受（加工費）。"""
    set_clock(jst(28, 9))
    h = await _hyou(db, "B")
    j = (await db.query("""SELECT j.koutei_jisseki_no, sum(w.kousuu_fun) AS fun FROM T_KOUTEI_JISSEKI j
                             JOIN T_KOUTEI_JISSEKI_SAGYOUSHA w ON w.koutei_jisseki_id = j.koutei_jisseki_id
                             JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_step_id = j.koutei_group_step_id
                             JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                            WHERE p.koutei_cd = $1 GROUP BY j.koutei_jisseki_no, j.kanryou_nichiji
                            ORDER BY j.kanryou_nichiji""", ["KUMITATE"]))
    kak = sum((genka.kingaku_marume(genka.kakouhi(x["fun"], D(220)), 2) for x in j), D(0))
    assert kak > 0
    r = _row(h, "TH1", "TH-7310", "A", "KUMITATE")
    assert r["kingaku"]["SANSHUTSU"] == D("5700.00") + D("340.00") + kak
    assert r["suuryou"]["SANSHUTSU"] == D(200) and r["kingaku"]["KAKOUHI"] == 0
    m = await _meisai(db, r, NOV)
    outs = [x for x in m["meisai"] if x["retsu_cd"] == "SANSHUTSU"]
    assert sorted(x["zougen"] for x in outs) == [D(2), D(198)]
    tanka = r["kingaku"]["SANSHUTSU"] / 200
    for x in outs:
        assert x["kingaku"] == genka.kingaku_marume(tanka * x["zougen"], 2)
    # 不良（不合格の出力ロット 2）は組立の行に残る：期末 2 個＝良品と同じ単価
    assert r["kimatsu_zan"] == D(2) and r["kingaku"]["KIMATSU"] == genka.kingaku_marume(tanka * 2, 2)
    # 投入した側：メッキ品・ピンは平均単価で払い出す
    assert _row(h, "TH1", "TH-2040", "A", "KUMITATE")["kingaku"]["TOUNYUU"] == D("5700.00")
    assert _row(h, "TH1", "TH-PIN-01")["kingaku"]["TOUNYUU"] == D("340.00")
    # 最終検査（品目が変わらない）：加工費は行の受、前工程から＝組立の次工程へ
    s = _row(h, "TH1", "TH-7310", "A", "SAISHU")
    assert s["kingaku"]["KAKOUHI"] > 0 and s["suuryou"]["KAKOUHI"] == 0
    assert s["kingaku"]["KOUTEI_KARA"] == r["kingaku"]["KOUTEI_E"]
    mk = await _meisai(db, s)
    kl = [x for x in mk["meisai"] if x["retsu_cd"] == "KAKOUHI"]
    assert kl and all(x["kingaku_nomi"] and x["zougen"] == 0 and x["hasseimoto_mei"] == "工程実績" for x in kl)
    assert sum((x["kingaku"] for x in kl), D(0)) == s["kingaku"]["KAKOUHI"]


async def test_kakouhi_seikei_sentaku(db):
    """成形（品目が変わらない）の加工費＝工数÷60×賃率（成形ライン 3600）を実績ごとに丸めた和。
    メッキ・膜厚選別（選別）の産出は 投入（成形品・部材）＋加工費 を、ランクA・B・不良の数量の比で配る。"""
    set_clock(jst(28, 9))
    h = await _hyou(db)
    js = await db.query("""SELECT j.koutei_jisseki_id, j.koutei_jisseki_no, sum(w.kousuu_fun) AS fun, p.koutei_cd,
                                  c.chinritsu FROM T_KOUTEI_JISSEKI j
                             JOIN T_KOUTEI_JISSEKI_SAGYOUSHA w ON w.koutei_jisseki_id = j.koutei_jisseki_id
                             JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_step_id = j.koutei_group_step_id
                             JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                             JOIN M_HINMOKU i ON i.hinmoku_id = (SELECT hinmoku_id FROM T_LOT WHERE lot_id = j.lot_id)
                             JOIN M_CHINRITSU c ON c.sagyouku_id = j.sagyouku_id AND c.tekiyou_kaishi_bi = (
                                  SELECT max(tekiyou_kaishi_bi) FROM M_CHINRITSU c2 WHERE c2.sagyouku_id = j.sagyouku_id
                                     AND c2.tekiyou_kaishi_bi <= (j.kanryou_nichiji AT TIME ZONE 'Asia/Tokyo')::date)
                            WHERE j.joutai_kbn = 'DONE' AND i.itm_cd = 'SEMI-2030' AND j.jisshi_kyoten_id =
                                  (SELECT kyoten_id FROM M_KYOTEN WHERE kyoten_cd = 'JP1')
                            GROUP BY 1, 2, 4, 5""")
    seikei = sum((genka.kingaku_marume(genka.kakouhi(x["fun"], x["chinritsu"]), 0) for x in js if x["koutei_cd"] == "SEIKEI"),
                 D(0))
    assert _row(h, "JP1", "SEMI-2030", "", "SEIKEI")["kingaku"]["KAKOUHI"] == seikei > 0
    # 選別：1つの変換ごとに 産出の和＝投入の和＋加工費、どの出力も同じ単価（端数の分だけずれる）
    rows = [_row(h, "JP1", "SEMI-2030", "", "MEKKI"), _row(h, "JP1", "SEMI-2040", "A", "MEKKI"),
            _row(h, "JP1", "SEMI-2040", "B", "MEKKI")] + [r for r in h["rows"] if r["itm_cd"].startswith("PL-MAT")]
    lines = defaultdict(list)
    for r in rows:
        for x in (await _meisai(db, r))["meisai"]:
            if x["hasseimoto_mei"] == "ロット変換" and x["retsu_cd"] in ("TOUNYUU", "SANSHUTSU"):
                lines[x["hasseimoto_no"]].append(x)
    kak = {x["koutei_jisseki_no"]: genka.kingaku_marume(genka.kakouhi(x["fun"], x["chinritsu"]), 0)
           for x in js if x["koutei_cd"] == "MEKKI"}
    sort = [ls for ls in lines.values() if len({x["genpinhyo_no"] for x in ls if x["retsu_cd"] == "SANSHUTSU"}) >= 3]
    assert len(sort) == 4
    for ls in sort:
        outs = [x for x in ls if x["retsu_cd"] == "SANSHUTSU"]
        pool = -sum((x["kingaku"] for x in ls if x["retsu_cd"] == "TOUNYUU"), D(0)) + kak[ls[0]["koutei_jisseki_no"]]
        assert sum((x["kingaku"] for x in outs), D(0)) == pool
        w = sum((x["zougen"] for x in outs), D(0))
        for x in outs:
            assert abs(x["kingaku"] - pool * x["zougen"] / w) <= D(1)


async def test_idou_furikae(db):
    """移動：移動出は元拠点の行の平均単価、移動入は同じ金額、輸送中（1781 の 180）は元拠点の単価で。
    工程間振替：前工程から＝払い出した行の次工程への金額。"""
    set_clock(jst(28, 9))
    h = await _hyou(db)
    moto = _row(h, "JP1", "SEMI-2040", "A", "GAIKAN")
    saki = _row(h, "JP2", "SEMI-2040", "A", "GAIKAN")
    p = moto["heikin_tanka"]
    mm = await _meisai(db, moto)
    de = [x for x in mm["meisai"] if x["retsu_cd"] == "IDOU_DE"]
    # 元の行は期末の数量が0になるので、端数を払の1つ（金額の最も大きいもの）に寄せる（DESIGN_NOTES 230）。ほかは単価×数量
    sa = [x["kingaku"] - genka.kingaku_marume(p * x["zougen"], 0) for x in de]
    assert de and sum(1 for s in sa if s) <= 1 and all(abs(s) <= 2 for s in sa)
    assert moto["kimatsu_zan"] == 0 and moto["kimatsu_kingaku"] == 0
    ms = await _meisai(db, saki)
    iri = {x["hasseimoto_no"]: x["kingaku"] for x in ms["meisai"] if x["retsu_cd"] == "IDOU_IRI"}
    for x in de:
        if x["genpinhyo_no"] != "JP1-0004821781":
            assert iri[x["hasseimoto_no"]] == -x["kingaku"]
    assert saki["yusouchuu"] == D(180) and saki["yusouchuu_kingaku"] == genka.kingaku_marume(p * 180, 0)
    assert saki["heikin_tanka"] != p     # 移動先は加工費が乗って別の単価
    # 振替
    mae = await _meisai(db, _row(h, "JP1", "SEMI-2030", "", "MAESHORI"))
    mek = await _meisai(db, _row(h, "JP1", "SEMI-2030", "", "MEKKI"))
    e = sorted((x["genpinhyo_no"], x["hassei_nichiji"], -x["kingaku"]) for x in mae["meisai"] if x["retsu_cd"] == "KOUTEI_E")
    k = sorted((x["genpinhyo_no"], x["hassei_nichiji"], x["kingaku"]) for x in mek["meisai"] if x["retsu_cd"] == "KOUTEI_KARA")
    assert e and set(e) <= set(k)
    # 到着すると移動入、輸送中は0。合計は合う
    set_clock(jst(29, 10))
    d = (await db.query("SELECT idou_denpyou_no FROM T_IDOU_DENPYOU WHERE joutai_kbn = 'TRANSIT'"))[0]["idou_denpyou_no"]
    await idou.idou_touchaku(db, "ito", d)
    h2 = await _hyou(db)
    s2 = _row(h2, "JP2", "SEMI-2040", "A", "GAIKAN")
    assert s2["yusouchuu"] == 0 and s2["yusouchuu_kingaku"] == 0
    assert s2["kingaku"]["IDOU_IRI"] == saki["kingaku"]["IDOU_IRI"] + saki["yusouchuu_kingaku"]
    de2, iri2, yus2 = _check_goukei(h2)
    assert de2 == iri2 and yus2 == 0


async def test_haiki_tanaoroshi(db):
    """廃棄・棚卸調整はその行の平均単価×数量（廃棄損として列に出る）。"""
    set_clock(jst(28, 9))
    h = await _hyou(db)
    r = _row(h, "JP1", "PL-MAT-31")
    assert r["suuryou"]["TANAOROSHI"] == D(-5)
    assert r["kingaku"]["TANAOROSHI"] == genka.kingaku_marume(r["heikin_tanka"] * -5, 0) == D(-225)
    ng = (await db.query("""SELECT l.genpinhyo_no, l.genzai_suuryou FROM T_LOT l
                             JOIN T_LOT_HENKAN_SHUTSURYOKU o ON o.lot_id = l.lot_id
                            WHERE o.shutsuryoku_kbn = 'NG' AND l.genzai_suuryou > 0 AND l.sakujo_flg = 0
                              AND l.butsuri_joutai_kbn = 'WIP' ORDER BY l.genpinhyo_no"""))[0]
    await hinshitsu.shochi_kettei(db, "yamada", ng["genpinhyo_no"], "SCRAP")
    h = await _hyou(db)
    hk = [x for x in h["rows"] if x["suuryou"]["HAIKI"]]
    assert len(hk) == 1 and hk[0]["kingaku"]["HAIKI"] == genka.kingaku_marume(hk[0]["heikin_tanka"] * ng["genzai_suuryou"], 0)
    assert hk[0]["kingaku"]["HAIKI"] > 0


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


async def test_torikeshi(db):
    """取消の打ち消しは平均単価：品目が変わらない工程（前処理）は加工費も戻し、選別（メッキ）は産出・投入を平均単価で戻す。"""
    h0 = await _hyou(db)
    j = await _kanryou(db, "JP1-0004821802", jst(28, 9), jst(28, 10), ryouhin_suu=496, furyou={"DAKON": 3, "IBUTSU": 1})
    h1 = await _hyou(db)
    k0 = _row(h0, "JP1", "SEMI-2030", "", "MAESHORI")["kingaku"]["KAKOUHI"]
    k1 = _row(h1, "JP1", "SEMI-2030", "", "MAESHORI")["kingaku"]["KAKOUHI"]
    assert k1 > k0
    set_clock(jst(28, 11))
    await kj.kanryou_torikeshi(db, "nakamura", j)
    h2 = await _hyou(db)
    r = _row(h2, "JP1", "SEMI-2030", "", "MAESHORI")
    assert r["kingaku"]["KAKOUHI"] == k0
    m = await _meisai(db, r)
    kl = [x["kingaku"] for x in m["meisai"] if x["retsu_cd"] == "KAKOUHI" and x["genpinhyo_no"] == "JP1-0004821802"]
    assert len(kl) == 2 and kl[0] == -kl[1] == k1 - k0
    # 選別の取消：1785（メッキの待ち 480）
    j = await _kanryou(db, "JP1-0004821785", jst(28, 12), jst(28, 13), souchi="PL-300-07", rank_suu={"A": 400, "B": 80})
    set_clock(jst(28, 14))
    await kj.kanryou_torikeshi(db, "nakamura", j)
    h3 = await _hyou(db)
    a = _row(h3, "JP1", "SEMI-2040", "A", "MEKKI")
    ma = await _meisai(db, a)
    tk = [x for x in ma["meisai"] if x["torikeshi"] and x["retsu_cd"] == "SANSHUTSU"]
    assert len(tk) == 1 and tk[0]["zougen"] == D(-400)
    assert tk[0]["kingaku"] == genka.kingaku_marume(a["heikin_tanka"] * -400, 0)
    s = _row(h3, "JP1", "SEMI-2030", "", "MEKKI")
    ms = await _meisai(db, s)
    back = [x for x in ms["meisai"] if x["torikeshi"] and x["retsu_cd"] == "TOUNYUU"]
    assert len(back) == 1 and back[0]["zougen"] == D(480)
    assert back[0]["kingaku"] == genka.kingaku_marume(s["heikin_tanka"] * 480, 0)
    _check_goukei(h3)
    await assert_balances(db)


def test_hasuu():
    """端数：通貨の桁で ROUND_HALF_UP（負の数は絶対値で）。JPY 0 桁、THB・USD 2 桁、平均単価は 6 桁。"""
    assert genka.tsuuka_keta("JPY") == 0 and genka.tsuuka_keta("THB") == 2 and genka.tsuuka_keta("USD") == 2
    assert genka.kingaku_marume(D("2.5"), 0) == D(3) and genka.kingaku_marume(D("-2.5"), 0) == D(-3)
    assert genka.kingaku_marume(D("1.005"), 2) == D("1.01") and genka.kingaku_marume(D("1.004"), 2) == D("1.00")
    assert genka.tanka_marume(D(103000) / D(85)) == D("1211.764706")


async def test_hasuu_kimatsu(db):
    """端数：期末の数量が0になった行は、端数をその月の払に寄せて金額0（DESIGN_NOTES 230。以前は期末に残して翌月の平均に
    入れていた）。数量の残る行の期末は翌月の期首になる（締めていない月をつないで試算）。"""
    set_clock(jst(28, 9))
    h = await _hyou(db)
    assert [r for r in h["rows"] if r["kimatsu_zan"] == 0 and r["kimatsu_kingaku"] != 0] == []
    hb = await _hyou(db, "B")
    assert any(r["kingaku"]["KIMATSU"].as_tuple().exponent == -2 for r in hb["rows"])
    # 翌月（12月）の試算は11月の期末を期首にする（締めていない月をつないで試算）
    set_clock(dec1(9))
    h12 = await _hyou(db, "A", "2026-12")
    assert h12["shisan"]
    k11 = {tuple(r["key"].values()): (r["kimatsu_zan"], r["kimatsu_kingaku"]) for r in h["rows"]
           if r["kimatsu_zan"] or r["kimatsu_kingaku"]}
    k12 = {tuple(r["key"].values()): (r["kishu_zan"], r["kishu_kingaku"]) for r in h12["rows"]
           if r["kishu_zan"] or r["kishu_kingaku"]}
    assert k11 == k12


async def test_shime(db):
    """締め：当月は不可（拠点のタイムゾーンで判定）、順序、締めた月は保存値で後の取引で変わらず次の月に入る、二重締め不可。"""
    set_clock(jst(28, 9))
    with pytest.raises(GyoumuError) as e:
        await GK.getsuji_shime(db, "suzuki", "A", NOV)
    assert e.value.code == "SHIME_TOUGETSU" and e.value.level == "ERROR"
    set_clock(dec1(1))                       # 日本は 12/1 1:00、タイは 11/30 23:00
    with pytest.raises(GyoumuError) as e:
        await GK.getsuji_shime(db, "admin", "B", NOV)
    assert e.value.code == "SHIME_TOUGETSU" and e.value.detail["kyoten_cd"] == "TH1"
    with pytest.raises(GyoumuError) as e:
        await GK.getsuji_shime(db, "suzuki", "A", "2026-12")
    assert e.value.code == "SHIME_JUNBAN" and e.value.detail["mae"] == NOV
    with pytest.raises(GyoumuError) as e:
        await GK.getsuji_shime(db, "suzuki", "A", "2026-10")
    assert e.value.code == "SHIME_ZUMI"
    with pytest.raises(GyoumuError) as e:
        await GK.getsuji_shime(db, "suzuki", "A", "2026-13")
    assert e.value.code == "NENGETSU_FUSEI"
    st = {x["houjin_cd"]: x for x in await GK.shime_joutai(db)}
    assert st["A"]["tsugi_kanou"] and not st["B"]["tsugi_kanou"]

    before = await _hyou(db)
    res = await GK.getsuji_shime(db, "suzuki", "A", NOV)
    assert res["gyou_suu"] == len(before["rows"]) and res["keikoku"] == []
    assert res["kimatsu_kingaku"] == sum((r["kimatsu_kingaku"] for r in before["rows"]), D(0))
    after = await _hyou(db)
    assert after["shisan"] is False and after["shime_nichiji"] == res["shime_nichiji"] and after["keikoku"] == []
    strip = lambda h: {tuple(r["key"].values()): (r["suuryou"], r["kingaku"], r["heikin_tanka"]) for r in h["rows"]}  # noqa: E731
    assert strip(after) == strip(before)
    # 明細の表：行ごとに期首・期末があり、平均単価は同じ行で同じ
    ms = await db.query("SELECT * FROM T_GETSUJI_SHIME_MEISAI WHERE getsuji_shime_id = $1", [res["getsuji_shime_id"]])
    assert len(ms) == res["meisai_suu"]
    by = defaultdict(list)
    for x in ms:
        by[(x["kyoten_id"], x["hinmoku_id"], x["tani"], x["koutei_group_cd"], x["koutei_cd"])].append(x)
    for k, xs in by.items():
        assert {"KISHU", "KIMATSU"} <= {x["retsu_cd"] for x in xs} and len({x["heikin_tanka"] for x in xs}) == 1
        assert all(x["touroku_shori"] == "GENKA.GETSUJI_SHIME" and x["tourokusha"] == "suzuki" for x in xs)
    log = await db.query("SELECT sousa FROM T_KANSA_LOG WHERE taishou_table = 'T_GETSUJI_SHIME' AND taishou_id = $1",
                         [res["getsuji_shime_id"]])
    assert log and log[0]["sousa"] == "INSERT GENKA.GETSUJI_SHIME"
    with pytest.raises(GyoumuError) as e:
        await GK.getsuji_shime(db, "suzuki", "A", NOV)
    assert e.value.code == "SHIME_ZUMI"
    st = {x["houjin_cd"]: x for x in await GK.shime_joutai(db, "A")}
    assert st["A"]["saigo_nengetsu"] == NOV and st["A"]["tsugi_nengetsu"] == "2026-12" and not st["A"]["tsugi_kanou"]

    # 締めた後に、11月の日時の受入が登録された（オフラインの同期など）：11月は変わらず、12月（次の締めていない月）に入る
    set_clock(dec1(3))
    hid = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'PL-MAT-11'"))[0]["hinmoku_id"]
    u = await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=hid, suuryou=4,
                          torihikisaki_cd="T-SUP01", hokan_basho_cd="SHELF")
    lot_id = (await db.query("SELECT lot_id FROM T_UKEIRE WHERE ukeire_no = $1", [u["ukeire_no"]]))[0]["lot_id"]
    await db.execute("UPDATE T_LOT_UKEHARAI SET hassei_nichiji = $1 WHERE lot_id = $2", [jst(30, 17), lot_id])
    await db.execute("UPDATE T_UKEIRE SET ukeire_nichiji = $1 WHERE lot_id = $2", [jst(30, 17), lot_id])
    assert strip(await _hyou(db)) == strip(before)
    h12 = await _hyou(db, "A", "2026-12")
    r12 = _row(h12, "JP1", "PL-MAT-11")
    r11 = _row(before, "JP1", "PL-MAT-11")
    assert r12["suuryou"]["UKEIRE"] == D(4) and r12["kingaku"]["UKEIRE"] == D(1250) * 4
    assert (r12["kishu_zan"], r12["kishu_kingaku"]) == (r11["kimatsu_zan"], r11["kimatsu_kingaku"])
    assert r12["heikin_tanka"] == genka.tanka_marume((r11["kimatsu_kingaku"] + 5000) / (r11["kimatsu_zan"] + 4))
    # 日で数える受払表では 11/30 に入る（会計の月とは違う）
    q = await ukeharai.ukeharai_hyou(db, kaishi="2026-11-01", shuuryou="2026-11-30", kyoten_cd="JP1", itm_cd="PL-MAT-11")
    assert q["rows"][0]["suuryou"]["UKEIRE"] == r11["suuryou"]["UKEIRE"] + 4
    # この受入はまだ締めに入っていないので単価を直せる
    await genka.ukeire_tanka_shuusei(db, "suzuki", u["ukeire_no"], "1300")
    assert _row(await _hyou(db, "A", "2026-12"), "JP1", "PL-MAT-11")["kingaku"]["UKEIRE"] == D(5200)
    # 締めた月の明細は保存した単価で再現し、残高は保存値の期末に合う
    m = await _meisai(db, _row(before, "JP1", "SEMI-2030", "", "MEKKI"))
    assert m["shisan"] is False and m["meisai"][-1]["kingaku_zandaka"] == m["kimatsu_kingaku"]


async def test_shime_kake(db):
    """単価・賃率の欠け：試算は0円で行に警告（受入番号・工程実績番号）、締めは SHIME_KAKE で止まる。補えば締められる。"""
    set_clock(jst(28, 9))
    u = (await db.query("SELECT ukeire_no FROM T_UKEIRE u JOIN M_KYOTEN k ON k.kyoten_id = u.kyoten_id "
                        "WHERE k.kyoten_cd = 'TH1' AND u.ukeiremoto_kbn = 'SUPPLIER'"))[0]["ukeire_no"]
    await genka.ukeire_tanka_shuusei(db, "suzuki", u, None)
    cid = (await db.query("SELECT chinritsu_id FROM M_CHINRITSU c JOIN M_SAGYOUKU s ON s.sagyouku_id = c.sagyouku_id "
                          "WHERE s.sagyouku_cd = 'AS1'"))[0]["chinritsu_id"]
    with pytest.raises(GyoumuError) as e:     # 有効開始日 4/1 は締めた 10月以前なのでマスタ保守では消せない
        await hoshu.hoshu_sakujo(db, "suzuki", "M_CHINRITSU", cid)
    assert e.value.code == "TANKA_MASTER_SHIME_ZUMI"
    await db.execute("UPDATE M_CHINRITSU SET sakujo_flg = 1 WHERE chinritsu_id = $1", [cid])
    h = await _hyou(db, "B")
    codes = [w["code"] for w in h["keikoku"]]
    assert "GENKA_TANKA_NASHI" in codes and "GENKA_CHINRITSU_NASHI" in codes
    w = next(w for w in h["keikoku"] if w["code"] == "GENKA_TANKA_NASHI")
    assert w["ukeire_no"] == u and w["level"] == "WARN" and w["key"]["itm_cd"] == "TH-PIN-01"
    r = _row(h, "TH1", "TH-PIN-01")
    assert r["kingaku"]["UKEIRE"] == 0 and [x["code"] for x in r["keikoku"]] == ["GENKA_TANKA_NASHI"]
    jw = [w for w in h["keikoku"] if w["code"] == "GENKA_CHINRITSU_NASHI"]
    assert all(w["koutei_jisseki_no"].startswith("WR-TH1-") and w["sagyouku_cd"] == "AS1" for w in jw)
    set_clock(datetime(2026, 12, 2, 10, tzinfo=JST))
    with pytest.raises(GyoumuError) as e:
        await GK.getsuji_shime(db, "admin", "B", NOV)
    assert e.value.code == "SHIME_KAKE" and e.value.level == "ERROR" and u in e.value.message
    assert await db.query("SELECT 1 FROM T_GETSUJI_SHIME WHERE shime_nengetsu = '2026-11'") == []
    await genka.ukeire_tanka_shuusei(db, "suzuki", u, "0.85")
    await db.execute("UPDATE M_CHINRITSU SET sakujo_flg = 0 WHERE chinritsu_id = $1", [cid])
    res = await GK.getsuji_shime(db, "admin", "B", NOV)
    assert res["tsuuka_cd"] == "THB"
    hb = await _hyou(db, "B")
    assert not hb["shisan"] and _row(hb, "TH1", "TH-PIN-01")["kingaku"]["UKEIRE"] == D("4250.00")


async def test_saisho_no_shime(db):
    """締めが無い法人：次に締められる月は取引のある最も古い月。それより後の月から始めることはできない。"""
    await db.execute("UPDATE T_GETSUJI_SHIME SET sakujo_flg = 1")
    set_clock(datetime(2027, 1, 5, 10, tzinfo=JST))
    st = (await GK.shime_joutai(db, "A"))[0]
    assert st["saigo_nengetsu"] is None and st["tsugi_nengetsu"] == NOV and st["tsugi_kanou"]
    with pytest.raises(GyoumuError) as e:
        await GK.getsuji_shime(db, "suzuki", "A", "2026-12")
    assert e.value.code == "SHIME_JUNBAN" and e.value.detail["mae"] == NOV
    h11 = await _hyou(db)
    h12 = await _hyou(db, "A", "2026-12")
    await GK.getsuji_shime(db, "suzuki", "A", NOV)
    await GK.getsuji_shime(db, "suzuki", "A", "2026-12")
    strip = lambda h: {tuple(r["key"].values()): (r["suuryou"], r["kingaku"]) for r in h["rows"]}  # noqa: E731
    assert strip(await _hyou(db)) == strip(h11) and strip(await _hyou(db, "A", "2026-12")) == strip(h12)


async def test_ukeharai_kingaku_csv(db):
    """受払表の kingaku=True：期間は1か月だけ。行に金額・平均単価、CSV に金額の列（kingaku=False なら出さない）。"""
    set_clock(jst(28, 9))
    with pytest.raises(GyoumuError) as e:
        await ukeharai.ukeharai_hyou(db, kaishi="2026-11-01", shuuryou="2026-11-28", kingaku=True)
    assert e.value.code == "KINGAKU_KIKAN"
    h = await ukeharai.ukeharai_hyou(db, kaishi="2026-11-01", shuuryou="2026-11-30", kingaku=True)
    assert h["kingaku"] and h["shisan"] and {r["houjin_cd"] for r in h["rows"]} == {"A", "B"}
    assert [c["cd"] for c in h["kingaku_retsu"]][:2] == ["KISHU", "UKEIRE"] and "KAKOUHI" in [c["cd"] for c in h["kingaku_retsu"]]
    r = _row(h, "JP1", "PL-MAT-11")
    assert r["kingaku"]["UKEIRE"] == D(90000) and r["tsuuka_cd"] == "JPY" and _row(h, "TH1", "TH-PIN-01")["tsuuka_cd"] == "THB"
    m = await ukeharai.ukeharai_meisai(db, **r["key"], kaishi="2026-11-01", shuuryou="2026-11-30", kingaku=True)
    assert m["meisai"][0]["kingaku"] == D(60000)
    c = await ukeharai.ukeharai_csv(db, houjin_cd="A", kaishi="2026-11-01", shuuryou="2026-11-30", kingaku=True)
    head = c.lstrip("﻿").split("\r\n")[0].split(",")
    assert "受入（金額）" in head and "加工費（金額）" in head and "平均単価" in head and "試算" in head
    c = await ukeharai.ukeharai_csv(db, shurui="MEISAI", houjin_cd="A", kaishi="2026-11-01", shuuryou="2026-11-30",
                                    kingaku=True)
    head = c.lstrip("﻿").split("\r\n")[0].split(",")
    assert "金額" in head and "金額の残高" in head and len(c.split("\r\n")) > 50
    c = await ukeharai.ukeharai_csv(db, houjin_cd="A", kaishi="2026-11-01", shuuryou="2026-11-30")
    assert "（金額）" not in c and "平均単価" not in c
