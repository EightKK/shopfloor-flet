"""(u) 数量の受払表：全行の残高の式、ロットの現在数量・工程別仕掛との一致、工程間振替の合計0、取消・リワーク・スキップ・
分割・統合・移動・出荷・廃棄・棚卸・タイムゾーンの日の境界、明細と CSV。"""
from collections import defaultdict
from decimal import Decimal as D

import pytest

from genpin.db.base import parse_ts, set_clock, to_local
from genpin.services import hinshitsu, idou, koutei_jisseki as kj, lot_henkan, ukeharai, zaiko
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst, lot, step_id

ZEN = {"kaishi": "2026-01-01", "shuuryou": "2099-12-31"}   # 全期間（期末＝今）


def _check_shiki(h):
    """全行で 期首残＋受−払±調整＝期末残、分割・統合は相殺（列の値0）、加工費（数量）は0。"""
    for r in h["rows"]:
        s = r["suuryou"]
        uke = sum((s[c] for c in ("UKEIRE", "SANSHUTSU", "KOUTEI_KARA", "IDOU_IRI")), D(0))
        harai = sum((s[c] for c in ("TOUNYUU", "SHUKKA", "HAIKI", "KOUTEI_E", "IDOU_DE")), D(0))
        assert r["kishu_zan"] + uke - harai + s["TANAOROSHI"] == r["kimatsu_zan"], r
        assert s["BUNKATSU"] == 0 and s["KAKOUHI"] == 0, r
        assert s["KISHU"] == r["kishu_zan"] and s["KIMATSU"] == r["kimatsu_zan"] and s["YUSOUCHUU"] == r["yusouchuu"]


async def _check_genzai(db, h):
    """期末を今にしたとき：拠点×品目×単位の（期末残＋輸送中）の合計＝ロットの現在数量（論理削除・数量0のロットも含めて）。
    工程ごとの期末残＝工程別仕掛（物理状態＝仕掛中のロット）。"""
    mine = defaultdict(D)
    for r in h["rows"]:
        mine[(r["houjin_cd"], r["kyoten_cd"], r["itm_cd"], r["sub1"], r["tani"])] += r["kimatsu_zan"] + r["yusouchuu"]
    lots = defaultdict(D)
    for r in await db.query("""SELECT h.houjin_cd, k.kyoten_cd, i.itm_cd, i.sub1, l.tani, l.genzai_suuryou
                                 FROM T_LOT l JOIN M_HOUJIN h ON h.houjin_id = l.shoyuu_houjin_id
                                 JOIN M_KYOTEN k ON k.kyoten_id = l.shozai_kyoten_id
                                 JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id"""):
        lots[(r["houjin_cd"], r["kyoten_cd"], r["itm_cd"], r["sub1"], r["tani"])] += r["genzai_suuryou"]
    nz = lambda d: {k: v for k, v in d.items() if v != 0}  # noqa: E731
    assert nz(mine) == nz(lots)
    koutei = defaultdict(D)
    for r in h["rows"]:
        if r["koutei_cd"]:
            koutei[(r["kyoten_cd"], r["koutei_mei"], r["itm_cd"], r["sub1"], r["tani"])] += r["kimatsu_zan"]
    shikake = defaultdict(D)
    for r in await zaiko.koutei_betsu_shikake(db):
        assert r["koutei_mei"], r          # 仕掛中のロットはどれもステップを持つ
        shikake[(r["kyoten_cd"], r["koutei_mei"], r["itm_cd"], r["sub1"], r["tani"])] += r["suuryou"]
    assert nz(koutei) == nz(shikake)


async def _check_furikae(db, h, kaishi, shuuryou):
    """工程の行を合計すると工程を入れない集計と一致：振替（前工程から＝次工程へ）は拠点×品目で合計0、
    実の受払の列は T_LOT_UKEHARAI を拠点の暦日で集計したもの（分割・統合を除く）と同じ。"""
    tot = defaultdict(lambda: defaultdict(D))
    for r in h["rows"]:
        k = (r["kyoten_cd"], r["itm_cd"], r["sub1"])
        for c, v in r["suuryou"].items():
            tot[k][c] += v
    for k, v in tot.items():
        assert v["KOUTEI_KARA"] == v["KOUTEI_E"], k
    sql = defaultdict(lambda: defaultdict(D))
    for r in await db.query("""SELECT k.kyoten_cd, k.timezone, i.itm_cd, i.sub1, u.ukeharai_kbn, u.zougen_suuryou,
                                      u.hassei_nichiji, h.henkan_shubetsu_kbn
                                 FROM T_LOT_UKEHARAI u JOIN M_KYOTEN k ON k.kyoten_id = u.kyoten_id
                                 JOIN M_HINMOKU i ON i.hinmoku_id = u.hinmoku_id
                                 LEFT JOIN T_LOT_HENKAN h ON u.hasseimoto_shubetsu_kbn = 'LOT_HENKAN'
                                      AND h.lot_henkan_id = u.hasseimoto_id
                                WHERE u.sakujo_flg = 0"""):
        d = to_local(parse_ts(r["hassei_nichiji"]), r["timezone"]).date().isoformat()
        if kaishi <= d <= shuuryou and r["henkan_shubetsu_kbn"] not in ("SPLIT", "MERGE"):
            c = ukeharai.KBN_RETSU[r["ukeharai_kbn"]]
            sql[(r["kyoten_cd"], r["itm_cd"], r["sub1"])][c] += ukeharai.RETSU_BY_CD[c]["fugou"] * r["zougen_suuryou"]
    for k in set(tot) | set(sql):
        for c in ukeharai.KBN_RETSU.values():
            assert tot[k][c] == sql[k][c], (k, c)


async def _all(db, **kw):
    h = await ukeharai.ukeharai_hyou(db, **{**ZEN, **kw})
    _check_shiki(h)
    return h


def _row(h, kyoten, itm, sub1="", koutei=""):
    rs = [r for r in h["rows"] if r["kyoten_cd"] == kyoten and r["itm_cd"] == itm and r["sub1"] == sub1
          and r["koutei_cd"] == koutei]
    assert len(rs) <= 1
    return rs[0] if rs else None


async def test_seed_shiki_genzai_furikae(db):
    """サンプル：全期間・途中の期間の式、今の数量・工程別仕掛との一致、振替の合計0。前の期間の期末残＝次の期首残。"""
    h = await _all(db)
    assert h["retsu"][0]["cd"] == "KISHU" and h["retsu"][-1]["cd"] == "YUSOUCHUU"
    assert "BUNKATSU" not in [c["cd"] for c in h["retsu"]] and "KAKOUHI" not in [c["cd"] for c in h["retsu"]]
    await _check_genzai(db, h)
    await _check_furikae(db, h, ZEN["kaishi"], ZEN["shuuryou"])
    h1 = await ukeharai.ukeharai_hyou(db, kaishi="2026-11-01", shuuryou="2026-11-21")
    h2 = await ukeharai.ukeharai_hyou(db, kaishi="2026-11-22", shuuryou="2026-11-30")
    _check_shiki(h1)
    _check_shiki(h2)
    await _check_furikae(db, h2, "2026-11-22", "2026-11-30")
    k1 = {tuple(r["key"].values()): r["kimatsu_zan"] for r in h1["rows"] if r["kimatsu_zan"]}
    k2 = {tuple(r["key"].values()): r["kishu_zan"] for r in h2["rows"] if r["kishu_zan"]}
    assert k1 == k2
    # 産出は工程実績のステップの行（同じ日時に次のステップへ着いても取り違えない）、そこから次工程へ
    mekki = _row(h, "JP1", "SEMI-2040", "A", "MEKKI")
    assert mekki["suuryou"]["SANSHUTSU"] == D(830) and mekki["suuryou"]["KOUTEI_E"] == D(830)
    assert _row(h, "JP1", "SEMI-2040", "A", "GAIKAN")["suuryou"]["SANSHUTSU"] == 0
    # 最後の工程を終えて在庫になった産出（111Y の梱包）は工程なしの行へ（前工程から）
    r = _row(h, "JP1", "FG-111Y")
    assert r["suuryou"]["KOUTEI_KARA"] == D(118) and r["kimatsu_zan"] == D(118)
    # 動きの無い行も出す：材料は 11/22 以降に動きが無くても期首残の行がある
    r = _row(h2, "JP1", "PL-MAT-12")
    assert r and r["kishu_zan"] == D(5) and r["kimatsu_zan"] == D(5)   # 4790455（2）と期限間近の 4790456（3。DESIGN_NOTES 209）
    # 工程なしの行は工程の行より後
    jp1_11 = [x for x in h["rows"] if x["kyoten_cd"] == "JP1" and x["itm_cd"] == "MID-111"]
    assert jp1_11[-1]["koutei_cd"] == "" and all(x["koutei_cd"] for x in jp1_11[:-1])
    # 絞り込み
    hb = await ukeharai.ukeharai_hyou(db, houjin_cd="B", **ZEN)
    assert hb["rows"] and {x["kyoten_cd"] for x in hb["rows"]} == {"TH1"}
    hk = await ukeharai.ukeharai_hyou(db, kyoten_cd="JP2", itm_cd="SEMI-2040", **ZEN)
    assert hk["rows"] and all(x["kyoten_cd"] == "JP2" and x["itm_cd"] == "SEMI-2040" for x in hk["rows"])
    with pytest.raises(GyoumuError) as e:
        await ukeharai.ukeharai_hyou(db, kaishi="2026-11-30", shuuryou="2026-11-01")
    assert e.value.code == "KIKAN_FUSEI"


async def test_idou_yusouchuu(db):
    """移動：出発で元拠点に移動出、到着で移動先に移動入。その間は移動先の行の輸送中（期末残に入れない）。"""
    # 1781（A 180）は 11/27 7:30 JST に JP2 へ出発して輸送中
    h = await _all(db)
    moto = _row(h, "JP1", "SEMI-2040", "A", "GAIKAN")
    saki = _row(h, "JP2", "SEMI-2040", "A", "GAIKAN")
    assert saki["yusouchuu"] == D(180)
    y = await zaiko.yusouchuu(db)
    assert sum(x["suuryou"] for x in y if x["idou_saki_kyoten_cd"] == "JP2" and x["itm_cd"] == "SEMI-2040") == D(180)
    m = await ukeharai.ukeharai_meisai(db, **saki["key"], **ZEN)
    assert [x["genpinhyo_no"] for x in m["yusou"]] == ["JP1-0004821781"] and m["yusouchuu"] == D(180)
    mm = await ukeharai.ukeharai_meisai(db, **moto["key"], **ZEN)
    de = [x for x in mm["meisai"] if x["genpinhyo_no"] == "JP1-0004821781" and x["retsu_cd"] == "IDOU_DE"]
    assert len(de) == 1 and de[0]["zougen"] == D(-180) and de[0]["aite_kyoten_cd"] == "JP2"
    assert de[0]["hasseimoto_mei"] == "移動伝票" and de[0]["hasseimoto_no"].startswith("MV-JP1-")
    # 11/29 に到着：11/28 までの表は輸送中のまま、11/29 の表は移動入
    set_clock(jst(29, 10))
    d = (await db.query("SELECT idou_denpyou_no FROM T_IDOU_DENPYOU d JOIN T_LOT l ON l.lot_id = d.lot_id "
                        "WHERE l.genpinhyo_no = 'JP1-0004821781' AND d.joutai_kbn = 'TRANSIT'"))[0]["idou_denpyou_no"]
    await idou.idou_touchaku(db, "ito", d)
    h28 = await ukeharai.ukeharai_hyou(db, kaishi="2026-11-27", shuuryou="2026-11-28", kyoten_cd="JP2")
    _check_shiki(h28)
    r = _row(h28, "JP2", "SEMI-2040", "A", "GAIKAN")
    assert r["yusouchuu"] == D(180) and r["suuryou"]["IDOU_IRI"] == 0
    h29 = await ukeharai.ukeharai_hyou(db, kaishi="2026-11-29", shuuryou="2026-11-29", kyoten_cd="JP2")
    r = _row(h29, "JP2", "SEMI-2040", "A", "GAIKAN")
    assert r["yusouchuu"] == 0 and r["suuryou"]["IDOU_IRI"] == D(180) and r["kimatsu_zan"] - r["kishu_zan"] == D(180)
    h = await _all(db)
    await _check_genzai(db, h)
    await _check_furikae(db, h, ZEN["kaishi"], ZEN["shuuryou"])


async def test_torikeshi_rework_skip(db):
    """完了の取消（打ち消しは同じ列で差し引き、取消による戻りで工程が戻る）、リワーク戻し、スキップ。"""
    no = "JP1-0004821802"   # 成形を終えて前処理の待ち（500）
    set_clock(jst(28, 9))
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1001")
    set_clock(jst(28, 10))
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=496, furyou={"DAKON": 3, "IBUTSU": 1})
    h = await ukeharai.ukeharai_hyou(db, kaishi="2026-11-28", shuuryou="2026-11-28", kyoten_cd="JP1")
    _check_shiki(h)
    mae = _row(h, "JP1", "SEMI-2030", "", "MAESHORI")
    mek = _row(h, "JP1", "SEMI-2030", "", "MEKKI")
    # 良品 496 はメッキへ（前処理の次工程へ・メッキの前工程から）、不良 4 は分割で前処理の行に残る（相殺）
    assert (mae["suuryou"]["KOUTEI_E"], mae["kimatsu_zan"] - mae["kishu_zan"]) == (D(496), D(-496))
    assert mek["suuryou"]["KOUTEI_KARA"] == D(496)
    set_clock(jst(28, 11))
    await kj.kanryou_torikeshi(db, "nakamura", j["koutei_jisseki_id"])
    h = await _all(db)
    await _check_genzai(db, h)
    await _check_furikae(db, h, ZEN["kaishi"], ZEN["shuuryou"])
    h = await ukeharai.ukeharai_hyou(db, kaishi="2026-11-28", shuuryou="2026-11-28", kyoten_cd="JP1")
    _check_shiki(h)
    mae = _row(h, "JP1", "SEMI-2030", "", "MAESHORI")
    mek = _row(h, "JP1", "SEMI-2030", "", "MEKKI")
    # メッキへ行った 496 は取消による戻りで前処理へ。不良分の分割とその取消は相殺。前処理・メッキとも残高は元どおり
    assert (mae["suuryou"]["KOUTEI_E"], mae["suuryou"]["KOUTEI_KARA"]) == (D(496), D(496))
    assert mae["kimatsu_zan"] == mae["kishu_zan"]
    assert (mek["suuryou"]["KOUTEI_KARA"], mek["suuryou"]["KOUTEI_E"]) == (D(496), D(496))
    assert mek["kimatsu_zan"] == mek["kishu_zan"]
    m = await ukeharai.ukeharai_meisai(db, **mae["key"], kaishi="2026-11-28", shuuryou="2026-11-28")
    mine = [x for x in m["meisai"] if x["genpinhyo_no"] in (no, "JP1-0004821803")]
    assert any(x["bunkatsu_tougou"] and x["torikeshi"] for x in mine)
    assert [(x["retsu_cd"], x["zougen"]) for x in mine if x["hasseimoto_mei"] == "ロット変換の取消（取消による戻り）"] == [
        ("KOUTEI_KARA", D(496))]
    l = await lot(db, no)
    assert l["genzai_suuryou"] == D(500)

    # リワーク：1779（120）はリワーク戻しで前処理へ → 前処理を終えてメッキの待ち（サンプル）
    r = _row(h, "JP1", "SEMI-2030", "", "MEKKI")
    m = await ukeharai.ukeharai_meisai(db, **r["key"], **ZEN)
    rw = [x for x in m["meisai"] if x["genpinhyo_no"] == "JP1-0004821779"]
    assert [x["retsu_cd"] for x in rw if x["hasseimoto_mei"] == "工程の移り（リワーク戻し）"] == ["KOUTEI_E"]
    mae = _row(await _all(db), "JP1", "SEMI-2030", "", "MAESHORI")
    m = await ukeharai.ukeharai_meisai(db, **mae["key"], **ZEN)
    rw = [x for x in m["meisai"] if x["genpinhyo_no"] == "JP1-0004821779"]
    assert [(x["retsu_cd"], x["zougen"]) for x in rw] == [("KOUTEI_KARA", D(120)), ("KOUTEI_E", D(-120))]

    # スキップ（今のサービスは作らないが、事象としてはある）：1785（メッキの待ち）を外観検査へ飛ばす
    l = await lot(db, "JP1-0004821785")
    s_to = await step_id(db, "G-KK", 10)
    u = (await db.query("SELECT bop_shiyou_kasho_id FROM M_BOP_SHIYOU_KASHO u JOIN M_KOUTEI_GROUP g "
                        "ON g.koutei_group_id = u.koutei_group_id WHERE u.seihin_bop_id = $1 AND g.koutei_group_cd = 'G-KK'",
                        [l["seihin_bop_id"]]))[0]["bop_shiyou_kasho_id"]
    await db.execute("""INSERT INTO T_LOT_KOUTEI_RIREKI (houjin_id, lot_id, bop_shiyou_kasho_id, koutei_group_step_id,
                          jishou_kbn, kyoten_id, hassei_nichiji, tourokusha, touroku_shori, koushinsha, koushin_shori)
                        VALUES ($1, $2, $3, $4, 'SKIP', $5, $6, 'test', 'TEST', 'test', 'TEST')""",
                     [l["shoyuu_houjin_id"], l["lot_id"], u, s_to, l["shozai_kyoten_id"], jst(28, 12)])
    await db.execute("UPDATE T_LOT SET genzai_bop_shiyou_kasho_id = $1, genzai_koutei_group_step_id = $2 WHERE lot_id = $3",
                     [u, s_to, l["lot_id"]])
    h = await _all(db)
    await _check_genzai(db, h)
    g = _row(h, "JP1", "SEMI-2030", "", "GAIKAN")
    m = await ukeharai.ukeharai_meisai(db, **g["key"], **ZEN)
    assert [(x["retsu_cd"], x["zougen"], x["hasseimoto_mei"]) for x in m["meisai"]] == [
        ("KOUTEI_KARA", D(480), "工程の移り（スキップ）")]
    await assert_balances(db)


async def test_bunkatsu_tougou(db):
    """分割・統合は集計の列に出さず（相殺）、明細には出す。残高は変わらない。"""
    set_clock(jst(28, 9))
    before = _row(await _all(db), "JP1", "PL-MAT-31")
    sp = await lot_henkan.bunkatsu(db, "ito", "JP1-0004790250", [100, 80], "JP1", henkan_riyuu_kbn="OTHER")
    set_clock(jst(28, 10))
    news = [x["genpinhyo_no"] for x in sp["shin_lots"]]
    await lot_henkan.tougou(db, "ito", news, "JP1", henkan_riyuu_kbn="OTHER")
    # 工程の途中のロット（仕掛中）の分割は、元のロットと同じ工程の行で相殺する
    set_clock(jst(28, 11))
    await lot_henkan.bunkatsu(db, "ito", "JP1-0004821808", [50], "JP1", henkan_riyuu_kbn="SAMPLE")
    h = await _all(db)
    await _check_genzai(db, h)
    await _check_furikae(db, h, ZEN["kaishi"], ZEN["shuuryou"])
    after = _row(h, "JP1", "PL-MAT-31")
    assert after["kimatsu_zan"] == before["kimatsu_zan"]
    assert {c: after["suuryou"][c] for c in ukeharai.DOUKI_RETSU} == {c: before["suuryou"][c] for c in ukeharai.DOUKI_RETSU}
    m = await ukeharai.ukeharai_meisai(db, **after["key"], kaishi="2026-11-28", shuuryou="2026-11-28")
    assert len(m["meisai"]) == 1 + 2 + 2 + 1 and all(x["bunkatsu_tougou"] for x in m["meisai"])
    assert [x["zougen"] for x in m["meisai"]][:3] == [D(-180), D(100), D(80)]
    assert m["meisai"][-1]["zandaka"] == m["kimatsu_zan"] == before["kimatsu_zan"]
    assert m["meisai"][0]["hasseimoto_mei"] == "ロット変換" and m["meisai"][0]["hasseimoto_no"].startswith("LT-JP1-")
    await assert_balances(db)


async def test_shukka_haiki_tanaoroshi(db):
    """出荷・廃棄（不適合の処置）・棚卸調整の列。特別採用で在庫にしたロットは工程なしへ移る。"""
    h = await _all(db)
    # 棚卸（サンプル）：マスキング材 −5（帳簿 485 → 実棚 480）
    r = _row(h, "JP1", "PL-MAT-31")
    assert r["suuryou"]["TANAOROSHI"] == D(-5)
    m = await ukeharai.ukeharai_meisai(db, **r["key"], **ZEN)
    ta = [x for x in m["meisai"] if x["retsu_cd"] == "TANAOROSHI"]
    assert ta and ta[0]["hasseimoto_mei"] == "棚卸" and sum(x["zougen"] for x in ta) == r["suuryou"]["TANAOROSHI"]
    # 出荷（サンプル）：顧客へ 1778 から 70、K社へ有償支給 20×2
    r = _row(h, "JP1", "SEMI-2040", "B")
    assert r["suuryou"]["SHUKKA"] == D(110)
    # 廃棄：不良ロット（メッキで不合格、保留置場）を廃棄する
    ng = (await db.query("""SELECT l.genpinhyo_no, l.genzai_suuryou FROM T_LOT l JOIN T_LOT_HENKAN_SHUTSURYOKU o ON o.lot_id = l.lot_id
                             WHERE o.shutsuryoku_kbn = 'NG' AND l.genzai_suuryou > 0 AND l.sakujo_flg = 0
                               AND l.butsuri_joutai_kbn = 'WIP' ORDER BY l.genpinhyo_no"""))
    assert len(ng) >= 2
    set_clock(jst(28, 9))
    await hinshitsu.shochi_kettei(db, "yamada", ng[0]["genpinhyo_no"], "SCRAP")
    set_clock(jst(28, 10))
    res = await hinshitsu.shochi_kettei(db, "yamada", ng[1]["genpinhyo_no"], "CONCESSION")
    h = await _all(db)
    await _check_genzai(db, h)
    await _check_furikae(db, h, ZEN["kaishi"], ZEN["shuuryou"])
    h28 = await ukeharai.ukeharai_hyou(db, kaishi="2026-11-28", shuuryou="2026-11-28")
    _check_shiki(h28)
    haiki = [x for x in h28["rows"] if x["suuryou"]["HAIKI"]]
    assert len(haiki) == 1 and haiki[0]["suuryou"]["HAIKI"] == ng[0]["genzai_suuryou"] and haiki[0]["koutei_cd"]
    m = await ukeharai.ukeharai_meisai(db, **haiki[0]["key"], kaishi="2026-11-28", shuuryou="2026-11-28")
    assert [(x["retsu_cd"], x["hasseimoto_mei"]) for x in m["meisai"]] == [("HAIKI", "不適合")]
    assert m["meisai"][0]["hasseimoto_no"].startswith("NC-")
    # 特別採用：行き先があれば次の工程へ（前の工程の行に次工程へ、行き先の工程の行に前工程から）
    ev = [e for e in await ukeharai._ukeharai_events(db) if e["genpinhyo_no"] == ng[1]["genpinhyo_no"]
          and e["hassei_nichiji"] >= jst(28, 10)]
    assert res["ikisaki"] is not None
    assert [(e["retsu_cd"], e["suuryou"]) for e in ev] == [("KOUTEI_E", -ng[1]["genzai_suuryou"]),
                                                          ("KOUTEI_KARA", ng[1]["genzai_suuryou"])]
    assert ev[1]["koutei_cd"] and ev[1]["koutei_cd"] != ev[0]["koutei_cd"] and ev[1]["jishou_kbn"] == "ARRIVE"


async def test_concession_zaiko(db):
    """特別採用で行き先が無い（最後の工程の不良）ロットは在庫になり、工程なしの行へ移る（DESIGN_NOTES 103）。"""
    # 製品 TH-7310 の組立の不良 2（タイ、最後の工程ではないので行き先がある）ではなく、
    # 111Y の溶接の不良 2（JP1）を梱包の後の工程の無い位置に置いて特別採用する
    ng = (await db.query("""SELECT l.genpinhyo_no, l.lot_id FROM T_LOT l JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                             JOIN T_LOT_HENKAN_SHUTSURYOKU o ON o.lot_id = l.lot_id
                            WHERE o.shutsuryoku_kbn = 'NG' AND i.itm_cd = 'FG-111Y'"""))[0]
    last = await step_id(db, "G-111C", 20)
    u = (await db.query("SELECT bop_shiyou_kasho_id FROM M_BOP_SHIYOU_KASHO u JOIN M_KOUTEI_GROUP g "
                        "ON g.koutei_group_id = u.koutei_group_id WHERE g.koutei_group_cd = 'G-111C'"))[0]["bop_shiyou_kasho_id"]
    set_clock(jst(28, 8))
    await db.execute("""INSERT INTO T_LOT_KOUTEI_RIREKI (houjin_id, lot_id, bop_shiyou_kasho_id, koutei_group_step_id,
                          jishou_kbn, kyoten_id, hassei_nichiji, tourokusha, touroku_shori, koushinsha, koushin_shori)
                        SELECT shoyuu_houjin_id, lot_id, $2, $3, 'REWORK', shozai_kyoten_id, $4, 'test', 'TEST', 'test', 'TEST'
                          FROM T_LOT WHERE lot_id = $1""", [ng["lot_id"], u, last, jst(28, 8)])
    await db.execute("UPDATE T_LOT SET genzai_bop_shiyou_kasho_id = $1, genzai_koutei_group_step_id = $2, "
                     "koutei_joutai_kbn = 'DONE' WHERE lot_id = $3", [u, last, ng["lot_id"]])
    set_clock(jst(28, 9))
    res = await hinshitsu.shochi_kettei(db, "yamada", ng["genpinhyo_no"], "CONCESSION")
    assert res["ikisaki"] is None
    assert (await lot(db, ng["genpinhyo_no"]))["butsuri_joutai_kbn"] == "STOCK"
    h = await _all(db)
    await _check_genzai(db, h)
    r = _row(h, "JP1", "FG-111Y")
    m = await ukeharai.ukeharai_meisai(db, **r["key"], kaishi="2026-11-28", shuuryou="2026-11-28")
    assert [(x["retsu_cd"], x["zougen"], x["hasseimoto_mei"]) for x in m["meisai"]] == [
        ("KOUTEI_KARA", D(2), "工程の移り（完了）")]


async def test_timezone_hi_no_kyoukai(db):
    """日は拠点のタイムゾーンの暦日：日本の拠点の 0:00〜9:00（UTC では前日）の受払はその日に入る。"""
    set_clock(jst(28, 3))   # 2026-11-27 18:00 UTC
    await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=(await lot(db, "JP1-0004790300"))["hinmoku_id"],
                      suuryou=10, torihikisaki_cd="T-SUP01", hokan_basho_cd="SHELF")
    h27 = await ukeharai.ukeharai_hyou(db, kaishi="2026-11-27", shuuryou="2026-11-27", kyoten_cd="JP1", itm_cd="PL-MAT-11")
    h28 = await ukeharai.ukeharai_hyou(db, kaishi="2026-11-28", shuuryou="2026-11-28", kyoten_cd="JP1", itm_cd="PL-MAT-11")
    assert h27["rows"][0]["suuryou"]["UKEIRE"] == 0
    assert h28["rows"][0]["suuryou"]["UKEIRE"] == D(10)
    assert h28["rows"][0]["kishu_zan"] == h27["rows"][0]["kimatsu_zan"]
    m = await ukeharai.ukeharai_meisai(db, kyoten_cd="JP1", itm_cd="PL-MAT-11", kaishi="2026-11-28", shuuryou="2026-11-28")
    assert m["meisai"][0]["nichiji"] == "2026-11-28 03:00" and m["meisai"][0]["hassei_nichiji"].startswith("2026-11-27T18:00")
    assert m["meisai"][0]["hasseimoto_mei"] == "受入" and m["meisai"][0]["hasseimoto_no"].startswith("RC-JP1-261128-")
    # タイの拠点（UTC+7）は同じ時刻でも 11/28 の 1:00
    hb = await ukeharai.ukeharai_hyou(db, kaishi="2026-11-27", shuuryou="2026-11-27", kyoten_cd="TH1")
    assert all(r["suuryou"]["UKEIRE"] == 0 for r in hb["rows"])


async def test_csv(db):
    """CSV：集計表（列定義から見出し）と明細（行ごとの時系列、残高）。"""
    s = await ukeharai.ukeharai_csv(db, shurui="SHUUKEI", kyoten_cd="JP1", itm_cd="PL-MAT-31", **ZEN)
    assert s.startswith("﻿")
    lines = s.lstrip("﻿").split("\r\n")
    head = lines[0].split(",")
    assert head[:3] == ["法人", "拠点コード", "拠点名"]
    assert head[13:] == [c["mei"] for c in ukeharai.retsu_teigi()]
    row = dict(zip(head, lines[1].split(",")))
    assert row["品目コード"] == "PL-MAT-31" and row["期末残"] == "580" and row["棚卸調整"] == "-5"
    s = await ukeharai.ukeharai_csv(db, shurui="MEISAI", kyoten_cd="JP1", itm_cd="PL-MAT-31", **ZEN)
    lines = [x for x in s.lstrip("﻿").split("\r\n") if x]
    head = lines[0].split(",")
    rows = [dict(zip(head, x.split(","))) for x in lines[1:]]
    assert rows[0]["区分"] == "受入" and rows[-1]["残高"] == "580"
    with pytest.raises(GyoumuError) as e:
        await ukeharai.ukeharai_csv(db, shurui="X", **ZEN)
    assert e.value.code == "CSV_SHURUI_FUSEI"
