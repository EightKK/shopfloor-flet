"""(zr) 受払の金額の端数（DESIGN_NOTES 230）：期末の数量が0になる行は、払を1行ずつ丸めた端数をその月の払の1つに含めて
期末金額を0にする。払った先の行の受も同じ金額。締めた月の保存値は変えず、次の締めていない月から効く。"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from genpin.db.base import set_clock
from genpin.services import genka_keisan as GK, idou, ukeharai
from conftest import assert_balances, jst

NOV, DEC, JAN = "2026-11", "2026-12", "2027-01"
JST = timezone(timedelta(hours=9))
UKE = ("UKEIRE", "SANSHUTSU", "KOUTEI_KARA", "IDOU_IRI", "KAKOUHI")
HARAI = ("TOUNYUU", "SHUKKA", "HAIKI", "KOUTEI_E", "IDOU_DE")


def _row(h, kyoten, itm, sub1="", koutei=""):
    rs = [r for r in h["rows"] if r["kyoten_cd"] == kyoten and r["itm_cd"] == itm and r["sub1"] == sub1
          and r["koutei_cd"] == koutei]
    assert len(rs) == 1, (kyoten, itm, sub1, koutei)
    return rs[0]


def _check_hyou(h):
    """行ごとの式、期末の数量が0の行は金額0（払の無い行を除く）、法人の月の合計（期首＋受＝払＋期末±調整）、
    拠点×品目で 前工程から＝次工程へ。"""
    tot = defaultdict(D)
    kt = defaultdict(lambda: defaultdict(D))
    for r in h["rows"]:
        v = r["kingaku"]
        assert ukeharai.kimatsu_keisan(v["KISHU"], v) == v["KIMATSU"], r["key"]
        if r["kimatsu_zan"] == 0 and any(r["suuryou"][c] for c in HARAI):
            assert r["kimatsu_kingaku"] == 0, r["key"]
        for c, a in v.items():
            tot[c] += a
            kt[(r["kyoten_cd"], r["itm_cd"], r["sub1"], r["sub2"], r["sub3"])][c] += a
    assert (tot["KISHU"] + sum((tot[c] for c in UKE), D(0))
            == sum((tot[c] for c in HARAI), D(0)) + tot["KIMATSU"] - tot["TANAOROSHI"] - tot["BUNKATSU"])
    for k, v in kt.items():
        assert v["KOUTEI_KARA"] == v["KOUTEI_E"], k
    return tot


async def _check_furikae(db, houjin_id, m):
    """1行ごとの金額で、行から行への振替が一致する（次工程へ→前工程から、移動出→移動入、投入（＋加工費）→産出）。"""
    k = await GK._kingaku(db, houjin_id, m)
    ctx, res = k["ctx"], k["res"]
    amt = res["kingaku"]
    n = 0
    groups = defaultdict(list)
    for e in res["evs"]:
        s = e["seq"]
        if e["retsu_cd"] == "KOUTEI_KARA":
            src = ctx.by_seq.get(s - 1)
            if src and src["retsu_cd"] == "KOUTEI_E" and src["lot_id"] == e["lot_id"] and ctx.month[src["seq"]] == m:
                assert amt[s] == -amt[src["seq"]], e
                n += 1
        elif e["retsu_cd"] == "IDOU_IRI":
            de = ctx.idou_de.get(e["idou_denpyou_id"])
            if de and ctx.month.get(de["seq"]) == m:
                assert amt[s] == -amt[de["seq"]], e
                n += 1
        if e["lot_henkan_id"] and e["retsu_cd"] in ("TOUNYUU", "SANSHUTSU"):
            groups[e["lot_henkan_id"]].append(e)
    for h, g in groups.items():
        outs = [e for e in g if e["retsu_cd"] == "SANSHUTSU"]
        if not outs or g[0]["torikeshi"] or g[0]["henkan_shubetsu_kbn"] in ("SPLIT", "MERGE"):
            continue
        jid = g[0]["koutei_jisseki_id"]
        fix = ctx.kakouhi[jid]["kingaku"] if jid and ctx.henka_j.get(jid) == h else D(0)
        assert sum((amt[e["seq"]] for e in outs), D(0)) == fix - sum((amt[e["seq"]] for e in g if e not in outs), D(0))
    return n


async def _houjin_id(db, cd):
    return (await db.query("SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = $1", [cd]))[0]["houjin_id"]


async def test_seed_kimatsu_zero(db):
    """サンプル（法人A・B の締めていない11月・12月）：期末の数量が0の行に金額が残らない。式・合計・振替が合う。"""
    for clock, m in ((jst(28, 9), NOV), (datetime(2026, 12, 1, 9, tzinfo=JST), DEC)):
        set_clock(clock)
        for hj in ("A", "B"):
            h = await GK.kingaku_hyou(db, houjin_cd=hj, nengetsu=m)
            assert h["shisan"] and h["keikoku"] == []
            _check_hyou(h)
            # サンプルの締めていない月は、期末の数量が0の行がすべて0円（払の無い行も含めて）
            assert not [r for r in h["rows"] if r["kimatsu_zan"] == 0 and r["kimatsu_kingaku"] != 0]
            n = await _check_furikae(db, await _houjin_id(db, hj), m)
            assert n > 0 or (hj, m) != ("A", NOV)
    set_clock(jst(28, 9))
    h = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=NOV)
    de = sum((r["kingaku"]["IDOU_DE"] for r in h["rows"]), D(0))
    iri = sum((r["kingaku"]["IDOU_IRI"] for r in h["rows"]), D(0))
    yus = sum((r["kingaku"]["YUSOUCHUU"] for r in h["rows"]), D(0))
    assert de == iri + yus and yus > 0


async def test_seed_san_gyou(db):
    """直す前に ±1 円が残っていた3行：払＝受（期末0）。平均単価・数量・輸送中は変わらない。払った先の受も同じ金額。"""
    set_clock(jst(28, 9))
    h = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=NOV)
    r1 = _row(h, "JP1", "MID-111", "", "BARITORI")
    r2 = _row(h, "JP1", "SEMI-2040", "A", "MEKKI")
    r3 = _row(h, "JP2", "SEMI-2040", "A", "GAIKAN")
    for r in (r1, r2, r3):
        k = r["kingaku"]
        assert r["kimatsu_zan"] == 0 and r["kimatsu_kingaku"] == 0
        assert k["KOUTEI_E"] == k["KISHU"] + sum((k[c] for c in UKE), D(0))
        assert r["heikin_tanka"] is not None
    assert (r1["kingaku"]["KOUTEI_KARA"], r1["kingaku"]["KAKOUHI"], r1["kingaku"]["KOUTEI_E"]) == (6508, 9000, 15508)
    assert (r2["kingaku"]["SANSHUTSU"], r2["kingaku"]["KOUTEI_E"]) == (49806, 49806)
    # めっきの +1 は次工程（JP1 外観）→ その移動出 → JP2 外観の移動入（39004→39005）へ渡り、JP2 外観は寄せずに0になる
    assert (r3["kingaku"]["IDOU_IRI"], r3["kingaku"]["KAKOUHI"], r3["kingaku"]["KOUTEI_E"]) == (39005, 9000, 48005)
    assert _row(h, "JP1", "MID-111")["kingaku"]["KOUTEI_KARA"] == 15508
    g1 = _row(h, "JP1", "SEMI-2040", "A", "GAIKAN")
    assert (g1["kimatsu_zan"], g1["kingaku"]["KOUTEI_KARA"], g1["kingaku"]["IDOU_DE"]) == (0, 49806, 49806)
    # 輸送中（期末残に入らない）は寄せる対象の外：移動出の金額のまま
    assert (r3["yusouchuu"], r3["yusouchuu_kingaku"]) == (180, 10801)
    # 払った先：1行ごとに、次工程へ の金額＝対になる 前工程から の金額
    k = await GK._kingaku(db, await _houjin_id(db, "A"), NOV)
    ctx, res = k["ctx"], k["res"]
    for r in (r1, r2, r3):
        key = next(x["_key"] for x in k["rows"] if x["key"] == r["key"])
        de = [e for e in res["evs"] if e["key"] == key and e["retsu_cd"] == "KOUTEI_E"]
        assert de and sum((-res["kingaku"][e["seq"]] for e in de), D(0)) == r["kingaku"]["KOUTEI_E"]
        for e in de:
            iri = ctx.by_seq[e["seq"] + 1]
            assert iri["retsu_cd"] == "KOUTEI_KARA" and res["kingaku"][iri["seq"]] == -res["kingaku"][e["seq"]]
    # 12月の期首にも端数が繰り越されない
    set_clock(datetime(2026, 12, 1, 9, tzinfo=JST))
    h12 = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=DEC)
    assert not [r for r in h12["rows"] if r["kishu_zan"] == 0 and r["kishu_kingaku"] != 0]


async def test_kimatta_kisoku(db):
    """何度計算しても同じ結果（寄せる払は決まった規則で選ぶ）。明細の残高は期末金額に合う。"""
    set_clock(jst(28, 9))
    strip = lambda h: [(r["key"], r["suuryou"], r["kingaku"], r["heikin_tanka"]) for r in h["rows"]]  # noqa: E731
    a = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=NOV)
    b = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=NOV)
    assert strip(a) == strip(b)
    r = _row(a, "JP1", "MID-111", "", "BARITORI")
    m = await GK.kingaku_meisai(db, **r["key"], nengetsu=NOV)
    assert m["meisai"][-1]["kingaku_zandaka"] == m["kimatsu_kingaku"] == 0
    assert sum((x["kingaku"] for x in m["meisai"]), D(0)) == 0


async def _ukeire(db, tanka, hi):
    hid = (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = 'PL-MAT-31'"))[0]["hinmoku_id"]
    set_clock(hi)
    u = await idou.ukeire(db, "ito", kyoten_cd="JP2", ukeiremoto_kbn="SUPPLIER", hinmoku_id=hid, suuryou=1,
                          torihikisaki_cd="T-SUP01", tanka=tanka)
    return u["lot"]["genpinhyo_no"]


async def _kaite_harau(db, day0, month, year=2026):
    """JP2 に PL-MAT-31 を 1m ずつ 100・101・101 円で受け入れ、1ロットずつ出荷する（平均 100.666667 → 払 101×3＝303。
    受 302 との差 −1 が端数）。"""
    nos = []
    for i, t in enumerate(("100", "101", "101")):
        nos.append(await _ukeire(db, t, datetime(year, month, day0, 9 + i, tzinfo=JST)))
    for i, no in enumerate(nos):
        set_clock(datetime(year, month, day0 + 1, 9 + i, tzinfo=JST))
        await idou.shukka(db, "ito", kyoten_cd="JP2", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                          meisai=[{"genpinhyo_no": no}])


async def test_shime_go_kaishou(db, monkeypatch):
    """端数を残したまま締めた月（寄せる規則より前の締めを、規則を止めて再現）：保存値と明細の再現は変わらず、
    次の締めていない月の規則で解消する。規則のある締めは期末0で保存する。"""
    hasuu_yose = GK._hasuu_yose
    monkeypatch.setattr(GK, "_hasuu_yose", lambda *a, **k: None)
    set_clock(datetime(2026, 12, 1, 9, tzinfo=JST))
    mae11 = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=NOV)
    assert _row(mae11, "JP1", "MID-111", "", "BARITORI")["kimatsu_kingaku"] == 1
    await GK.getsuji_shime(db, "suzuki", "A", NOV)
    await _kaite_harau(db, 2, 12)
    h12 = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=DEC)
    r = _row(h12, "JP2", "PL-MAT-31")
    assert (r["kishu_zan"], r["kimatsu_zan"], r["kingaku"]["UKEIRE"], r["kingaku"]["SHUKKA"], r["kimatsu_kingaku"]) == \
        (0, 0, 302, 303, -1)
    set_clock(datetime(2027, 1, 2, 9, tzinfo=JST))
    await GK.getsuji_shime(db, "suzuki", "A", DEC)
    monkeypatch.setattr(GK, "_hasuu_yose", hasuu_yose)

    # 締めた月は保存値のまま（端数が残る）。明細は保存値に合うように再現する（その行は寄せない）
    set_clock(datetime(2027, 1, 2, 10, tzinfo=JST))
    s11 = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=NOV)
    assert not s11["shisan"] and _row(s11, "JP1", "MID-111", "", "BARITORI")["kimatsu_kingaku"] == 1
    m = await GK.kingaku_meisai(db, **_row(s11, "JP1", "MID-111", "", "BARITORI")["key"], nengetsu=NOV)
    assert m["meisai"][-1]["kingaku_zandaka"] == m["kimatsu_kingaku"] == 1
    s12 = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=DEC)
    r = _row(s12, "JP2", "PL-MAT-31")
    assert (r["kimatsu_zan"], r["kimatsu_kingaku"]) == (0, -1)
    m = await GK.kingaku_meisai(db, **r["key"], nengetsu=DEC)
    assert m["meisai"][-1]["kingaku_zandaka"] == m["kimatsu_kingaku"] == -1

    # 1月（締めていない）：期首 −1。動きの無い行の端数は繰り越されるだけ（払が無い）
    h1 = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=JAN)
    r = _row(h1, "JP2", "PL-MAT-31")
    assert (r["kishu_zan"], r["kishu_kingaku"], r["kimatsu_kingaku"]) == (0, -1, -1)
    # 1月に同じ受入と出荷：期首の −1 を含めて払に寄せ、期末0（受 302＋期首 −1＝払 301）
    await _kaite_harau(db, 5, 1, 2027)
    set_clock(datetime(2027, 1, 10, 9, tzinfo=JST))
    h1 = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=JAN)
    _check_hyou(h1)
    r = _row(h1, "JP2", "PL-MAT-31")
    assert (r["kishu_kingaku"], r["kingaku"]["UKEIRE"], r["kingaku"]["SHUKKA"], r["kimatsu_zan"], r["kimatsu_kingaku"]) \
        == (-1, 302, 301, 0, 0)
    # 寄せたのは金額の最も大きい払（同じなら時系列で先）の1つだけ
    m = await GK.kingaku_meisai(db, **r["key"], nengetsu=JAN)
    harai = [x["kingaku"] for x in m["meisai"] if x["kingaku"] < 0]
    assert len(harai) == 3 and sum(harai) == -301 and m["meisai"][-1]["kingaku_zandaka"] == 0
    # 端数を寄せたままの1月を締めると、期末0で保存する
    set_clock(datetime(2027, 2, 2, 9, tzinfo=JST))
    mae = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=JAN)
    await GK.getsuji_shime(db, "suzuki", "A", JAN)
    ato = await GK.kingaku_hyou(db, houjin_cd="A", nengetsu=JAN)
    assert not ato["shisan"]
    strip = lambda h: {tuple(r["key"].values()): (r["suuryou"], r["kingaku"], r["heikin_tanka"]) for r in h["rows"]}  # noqa: E731
    assert strip(ato) == strip(mae)
    assert _row(ato, "JP2", "PL-MAT-31")["kimatsu_kingaku"] == 0
    await assert_balances(db)
