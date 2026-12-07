"""(w) 受注：登録・引当（候補の順・手で選ぶ・部分引当・再引当）・出荷準備→ピッキング→確定（分納・完了）・準備の取消・
変更の下限・取消・打ち切り、引当の保護（投入・統合・分割・配分・移動・出荷）と自動解除（保留・廃棄・棚卸・完了の取消）、
連携・アラート・在庫照会・CSV 取込・販売単価・権限・移行（DESIGN_NOTES 120〜132）。"""
import json
from decimal import Decimal as D

import pytest

from genpin.db.base import set_clock
from genpin.services import hinshitsu as hs, hoshu, idou, juchu, kanri, kengen, koutei_jisseki as kj, lot_henkan, souko, \
    torikomi, zaiko
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst, lot

L1, L2, L3, L4, L5 = (f"JP1-000479095{i}" for i in range(1, 6))


async def _no(db, chuumon):
    return (await db.query("SELECT juchu_no FROM T_JUCHU WHERE kokyaku_chuumon_no = $1", [chuumon]))[0]["juchu_no"]


async def _hin(db, itm_cd, sub1=""):
    return (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = $1 AND sub1 = $2 AND houjin_id = 1",
                           [itm_cd, sub1]))[0]["hinmoku_id"]


async def _ukeire(db, no, q, t, itm="FG-9100"):
    set_clock(t)
    await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=await _hin(db, itm), suuryou=q,
                      torihikisaki_cd="T-SUP01", genpinhyo_no=no, hokan_basho_cd="SHELF")


async def _touroku(db, q, nouki, *, itm="FG-9100", chuumon=None, hikiate=False, t=None):
    set_clock(t or jst(27, 12))
    r = await juchu.juchu_touroku(db, "watanabe", kyoten_cd="JP1", juchusaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                                  kokyaku_chuumon_no=chuumon, meisai=[{"itm_cd": itm, "suuryou": q, "nouki_bi": nouki}],
                                  hikiate=hikiate)
    return r


def _g(d, gyou_no=1):
    return next(m for m in d["meisai"] if m["gyou_no"] == gyou_no)


async def test_seed_juchu(db):
    """サンプル：状態の違う受注（完了・分納中・出荷準備中・引当済・一部引当・自動解除・未引当（グループ法人）・納期遅れ）。"""
    set_clock(jst(27, 12))
    by = {r["kokyaku_chuumon_no"]: r for r in await juchu.juchu_ichiran(db)}
    st = {k: v["shinchoku"] for k, v in by.items()}
    assert st == {"C5001-PO-7701": "KANRYOU", "C5001-PO-7715": "BUNNOU", "C5001-PO-7730": "JUNBI",
                  "C5001-PO-7741": "HIKIATE_ZUMI", "C5001-PO-7750": "ICHIBU", "C5001-PO-7748": "MI_HIKIATE",
                  "TH-PO-26-0470": "MI_HIKIATE", "C5001-PO-7720": "MI_HIKIATE"}
    assert by["C5001-PO-7701"]["joutai_kbn"] == "DONE" and by["C5001-PO-7701"]["kingaku"] == D(45000)
    assert [e["code"] for e in by["C5001-PO-7748"]["keikoku"]] == ["JUCHU_JIDOU_KAIJO"]
    assert [e["code"] for e in by["C5001-PO-7720"]["keikoku"]] == ["JUCHU_NOUKI_OKURE", "JUCHU_HIKIATE_FUSOKU"]
    g = by["TH-PO-26-0470"]
    assert (g["juchusaki_kbn"], g["aite_houjin_cd"], g["kingaku"]) == ("GROUP", "B", D(33000))   # 1100 × 30
    d = await juchu.juchu_shousai(db, by["C5001-PO-7715"]["juchu_no"])
    m = _g(d)
    assert (m["juchu_suuryou"], m["shukka_suu"], m["hikiate_suu"], m["zan_suu"], m["mi_hikiate_suu"]) == \
        (D(250), D(150), D(100), D(100), D(0))
    assert m["shukka_kingaku"] == D(67500) and len(d["shukka"]) == 1 and d["shukka"][0]["joutai_kbn"] == "SHIPPED"
    d6 = await juchu.juchu_shousai(db, by["C5001-PO-7748"]["juchu_no"])
    k = _g(d6)["kaijo"]
    assert len(k) == 1 and (k[0]["genpinhyo_no"], k[0]["suuryou"], k[0]["joutai_kbn"]) == (L5, D(80), "JIDOU_KAIJO")
    assert "保留" in k[0]["kaijo_riyuu"]
    assert (await juchu.juchu_ichiran(db, keikoku_nomi=True, joutai_kbn="OPEN")) and \
        {r["kokyaku_chuumon_no"] for r in await juchu.juchu_ichiran(db, keikoku_nomi=True)} == {"C5001-PO-7748", "C5001-PO-7720"}
    await assert_balances(db)


async def test_hikiate_kanou_kouho_jun(db):
    """引当可能数＝ロット数量−引当中−準備中の出荷。候補は登録の古い順。一部だけ引き当て、残りは別の受注へ。"""
    await _ukeire(db, "JP1-0004790971", 100, jst(27, 10))
    await _ukeire(db, "JP1-0004790972", 60, jst(27, 11))
    li = await juchu.lot_hikiate(db, L2)    # 200：J2 の引当中 50・J4 の引当中 30・J3 の出荷準備中 120
    assert (li["suuryou"], li["hikiate"], li["junbi"], li["haibun"], li["aki"]) == (D(200), D(80), D(120), D(120), D(0))
    assert {(x["joutai_kbn"], x["suuryou"]) for x in li["juchu"]} == {("HIKIATE", D(50)), ("HIKIATE", D(30)), ("JUNBI", D(120))}
    a = await _touroku(db, 30, "2026-12-20", chuumon="T-A")
    k = await juchu.hikiate_kouho(db, a["juchu_no"], 1)
    assert [x["genpinhyo_no"] for x in k["kouho"]] == ["JP1-0004790971", "JP1-0004790972"]   # 空きのあるロットだけ・古い順
    assert [x["teian"] for x in k["kouho"]] == [D(30), D(0)] and k["hitsuyou"] == D(30) and k["aki_goukei"] == D(160)
    r = await juchu.hikiate(db, "watanabe", a["juchu_no"], 1)
    assert r["hikiate"] == [{"gyou_no": 1, "genpinhyo_no": "JP1-0004790971", "suuryou": D(30)}] and r["fusoku"] == []
    assert _g(r["shousai"])["shinchoku"] == "HIKIATE_ZUMI"
    b = await _touroku(db, 100, "2026-12-21", chuumon="T-B", hikiate=True)   # 残り 70 と次のロット 30
    h = [(x["genpinhyo_no"], x["suuryou"]) for x in _g(b)["hikiate"]]
    assert h == [("JP1-0004790971", D(70)), ("JP1-0004790972", D(30))]
    assert (await juchu.lot_hikiate(db, "JP1-0004790971"))["aki"] == D(0)
    z = {(r["itm_cd"], r["horyuu_flg"]): r for r in await zaiko.zaiko_shoukai(db, itm_cd="FG-9100")}
    assert z[("FG-9100", 0)]["suuryou"] == D(680) and z[("FG-9100", 0)]["hikiate_kanou"] == D(30)
    assert z[("FG-9100", 0)]["hikiate_zumi"] == D(650) and z[("FG-9100", 1)]["hikiate_kanou"] == D(0)   # 保留中は引当できない
    m = {r["genpinhyo_no"]: r for r in await zaiko.zaiko_lot_meisai(db, itm_cd="FG-9100")}
    assert (m["JP1-0004790972"]["hikiate_zumi"], m["JP1-0004790972"]["hikiate_kanou"]) == (D(30), D(30))
    assert m[L2]["hikiate_kanou"] == D(0) and m[L5]["hikiate_kanou"] == D(0)


async def test_hikiate_te_de_erabu(db):
    """手で選んだロットと数量。空きを超える・引当待ちを超える・対象でないロットは止める。部分引当と解除。"""
    await _ukeire(db, "JP1-0004790971", 100, jst(27, 10))
    await _ukeire(db, "JP1-0004790972", 60, jst(27, 11))
    a = await _touroku(db, 80, "2026-12-20")
    no = a["juchu_no"]
    with pytest.raises(GyoumuError) as e:
        await juchu.hikiate(db, "watanabe", no, 1, lots=[{"genpinhyo_no": "JP1-0004790972", "suuryou": 61}])
    assert e.value.code == "HIKIATE_AKI_FUSOKU"
    with pytest.raises(GyoumuError) as e:
        await juchu.hikiate(db, "watanabe", no, 1, lots=[{"genpinhyo_no": "JP1-0004790972", "suuryou": 60},
                                                         {"genpinhyo_no": "JP1-0004790971", "suuryou": 30}])
    assert e.value.code == "HIKIATE_CHOUKA"
    for bad, riyuu in [(L5, "保留"), ("JP1-0004821780", "品目")]:
        with pytest.raises(GyoumuError) as e:
            await juchu.hikiate(db, "watanabe", no, 1, lots=[{"genpinhyo_no": bad, "suuryou": 1}])
        assert e.value.code == "HIKIATE_TAISHOU_GAI" and riyuu in e.value.message
    r = await juchu.hikiate(db, "watanabe", no, 1, lots=[{"genpinhyo_no": "JP1-0004790972", "suuryou": 50}])
    assert r["fusoku"] == [{"gyou_no": 1, "fusoku": D(30)}] and _g(r["shousai"])["shinchoku"] == "ICHIBU"
    r = await juchu.hikiate(db, "watanabe", no, 1, lots=[{"genpinhyo_no": "JP1-0004790972", "suuryou": 10}])
    assert [(x["genpinhyo_no"], x["suuryou"]) for x in _g(r["shousai"])["hikiate"]] == [("JP1-0004790972", D(60))]  # 同じロットは足す
    k = await juchu.hikiate_kaijo(db, "watanabe", no, 1, genpinhyo_no="JP1-0004790972", suuryou=25)
    assert k["kaijo"] == [{"gyou_no": 1, "genpinhyo_no": "JP1-0004790972", "suuryou": D(25)}]
    g = _g(k["shousai"])
    assert (g["hikiate_suu"], g["mi_hikiate_suu"]) == (D(35), D(45))
    assert [(x["suuryou"], x["joutai_kbn"], x["kaijo_riyuu"]) for x in g["kaijo"]] == [(D(25), "KAIJO", "手で解除")]


async def test_fusoku_saihikiate_nouki_jun(db):
    """足りなければある分だけ引き当て、残りは引当待ち。再引当は納期の早い受注から（自動では動かさない）。"""
    await _ukeire(db, "JP1-0004790971", 50, jst(27, 10))
    late = await _touroku(db, 80, "2026-12-25", chuumon="LATE", hikiate=True)
    assert _g(late)["hikiate_suu"] == D(50) and late["hikiate_kekka"]["fusoku"] == [{"gyou_no": 1, "fusoku": D(30)}]
    early = await _touroku(db, 40, "2026-12-02", chuumon="EARLY", hikiate=True)
    assert _g(early)["hikiate_suu"] == D(0) and _g(early)["shinchoku"] == "MI_HIKIATE"
    await _ukeire(db, "JP1-0004790972", 60, jst(27, 13))
    assert _g(await juchu.juchu_shousai(db, early["juchu_no"]))["hikiate_suu"] == D(0)   # 受け入れても自動では引き当てない
    set_clock(jst(27, 14))
    r = await juchu.saihikiate(db, "watanabe", kyoten_cd="JP1")
    got = [(x["juchu_no"], x["suuryou"]) for x in r["hikiate"] if x["genpinhyo_no"] == "JP1-0004790972"]
    j6, j8 = await _no(db, "C5001-PO-7748"), await _no(db, "C5001-PO-7720")
    assert got == [(early["juchu_no"], D(40)), (j6, D(20))]   # 納期の早い順：EARLY（12/02）→ J6（12/03）。LATE（12/25）には残らない
    f = {x["juchu_no"]: x["fusoku"] for x in r["fusoku"]}
    assert (f[late["juchu_no"]], f[j6]) == (D(30), D(60)) and early["juchu_no"] not in f
    assert [(x["juchu_no"], x["genpinhyo_no"], x["suuryou"]) for x in r["hikiate"]][0] == (j8, "JP1-0004821780", D(20))
    j5, j7 = await _no(db, "C5001-PO-7750"), await _no(db, "TH-PO-26-0470")   # J7（12/15・FG-7310-A）は 1780 の残り 20 だけ
    assert [(x["juchu_no"], x["fusoku"]) for x in r["fusoku"]] == [(j6, D(60)), (j5, D(100)), (j7, D(10)), (late["juchu_no"], D(30))]


async def test_shukka_junbi_picking_kakutei_bunnou(db):
    """出荷準備→ピッキング（一部の引当は切り出し、引当を新しいロットへ付け替え）→確定で出荷済数が増え、残数0で完了。分納。"""
    no = await _no(db, "C5001-PO-7715")         # J2：250 のうち 150 出荷済、残り 100 を L1 50・L2 50 に引当
    set_clock(jst(27, 13))
    d = await juchu.shukka_junbi(db, "watanabe", no)
    assert d["juchu_no"] == no and d["juchu_nos"] == [no] and d["gaibu_denpyou_no"] == no and d["saki_mei"] == "サンプル電機"
    assert {(m["genpinhyo_no"], m["suuryou"], m["bunkatsu"]) for m in d["meisai"]} == {(L1, D(50), False), (L2, D(50), True)}
    assert _g(await juchu.juchu_shousai(db, no))["shinchoku"] == "JUNBI"
    with pytest.raises(GyoumuError) as e:      # 準備中は打ち切れない
        await juchu.uchikiri(db, "watanabe", no, 1)
    assert e.value.code == "JUCHU_JUNBI_CHUU"
    for m in d["meisai"]:
        p = await souko.picking(db, "ito", d["shukka_no"], m["genpinhyo_no"])
        if m["genpinhyo_no"] == L2:
            new = p["genpinhyo_no"]
            assert p["bunkatsu_moto"] == L2 and new != L2
    # 切り出した新しいロットに引当（出荷準備中）が付き替わり、元のロットにはほかの受注の引当（J4 30・J3 準備中 120）が残る
    li = await juchu.lot_hikiate(db, new)
    assert [(x["juchu_no"], x["suuryou"], x["joutai_kbn"]) for x in li["juchu"]] == [(no, D(50), "JUNBI")]
    mo = await juchu.lot_hikiate(db, L2)
    assert (mo["suuryou"], mo["hikiate"], mo["junbi"]) == (D(150), D(30), D(120))
    k = await souko.shukka_kakutei(db, "ito", d["shukka_no"])
    assert sum(x["suuryou"] for x in k["meisai"]) == D(100)
    s = await juchu.juchu_shousai(db, no)
    g = _g(s)
    assert (g["shukka_suu"], g["zan_suu"], g["joutai_kbn"], g["shinchoku"]) == (D(250), D(0), "DONE", "KANRYOU")
    assert s["joutai_kbn"] == "DONE" and len(s["shukka"]) == 2 and s["shukka_kingaku"] == D(112500)
    await assert_balances(db)
    # 法人間（グループ法人）の受注も同じ出荷準備→確定で相手法人の受入につながる
    await _ukeire(db, "JP1-0004790981", 40, jst(27, 14), itm="FG-7310-A")
    g7 = await _no(db, "TH-PO-26-0470")
    await juchu.hikiate(db, "watanabe", g7, 1, lots=[{"genpinhyo_no": "JP1-0004790981", "suuryou": 30}])
    d = await juchu.shukka_junbi(db, "watanabe", g7)
    assert d["shukkasaki_kbn"] == "GROUP"
    for m in d["meisai"]:
        await souko.picking(db, "ito", d["shukka_no"], m["genpinhyo_no"])
    await souko.shukka_kakutei(db, "ito", d["shukka_no"])
    assert d["shukka_no"] in {x["shukka_no"] for x in await idou.mi_ukeire_shukka(db, "B")}
    assert (await juchu.juchu_shousai(db, g7))["joutai_kbn"] == "DONE"
    await assert_balances(db)


async def test_junbi_torikeshi(db):
    """準備の取消（倉庫の配分の取消）で引当中に戻る。戻したロットが保留なら自動で外す。"""
    no = await _no(db, "C5001-PO-7730")         # J3：L2 の 120 が出荷準備中
    s = (await juchu.juchu_shousai(db, no))["shukka"][0]["shukka_no"]
    set_clock(jst(27, 13))
    r = await souko.haibun_torikeshi(db, "ito", s)
    assert r["jidou_kaijo"] == []
    g = _g(await juchu.juchu_shousai(db, no))
    assert (g["hikiate_suu"], g["junbi_suu"], g["shinchoku"]) == (D(120), D(0), "HIKIATE_ZUMI")
    d = await juchu.shukka_junbi(db, "watanabe", no)            # もう一度準備
    set_clock(jst(27, 14))
    await kj.horyuu(db, "yamada", L2, "QUALITY", "調査")          # 準備中の引当は外さない（確定で止まる）
    assert _g(await juchu.juchu_shousai(db, no))["junbi_suu"] == D(120)
    r = await souko.haibun_torikeshi(db, "ito", d["shukka_no"])
    assert {(x["juchu_no"], x["suuryou"]) for x in r["jidou_kaijo"]} >= {(no, D(120))}
    g = _g(await juchu.juchu_shousai(db, no))
    assert (g["hikiate_suu"], g["mi_hikiate_suu"]) == (D(0), D(120))
    assert [e["code"] for e in g["keikoku"]] == ["JUCHU_HIKIATE_FUSOKU", "JUCHU_JIDOU_KAIJO"]   # 納期 11/30（あと3日）


async def test_henkou_kagen_torikeshi_uchikiri(db):
    """数量は（出荷済＋準備中）を下回れない。減らした分の引当は外す。取消は出荷の無い行だけ。打ち切りで完了。"""
    j2 = await _no(db, "C5001-PO-7715")         # 出荷済 150、引当 100
    set_clock(jst(27, 13))
    with pytest.raises(GyoumuError) as e:
        await juchu.meisai_henkou(db, "watanabe", j2, 1, suuryou=149)
    assert e.value.code == "JUCHU_SUURYOU_KAGEN"
    r = await juchu.meisai_henkou(db, "watanabe", j2, 1, suuryou=180, nouki_bi="2026-12-02", tanka="460")
    assert sum(x["suuryou"] for x in r["kaijo"]) == D(70)
    g = _g(r["shousai"])
    assert (g["juchu_suuryou"], g["hikiate_suu"], g["nouki_bi"], g["hanbai_tanka"]) == (D(180), D(30), "2026-12-02", D(460))
    r = await juchu.meisai_henkou(db, "watanabe", j2, 1, suuryou=150)          # 出荷済と同じ → 完了
    assert _g(r["shousai"])["joutai_kbn"] == "DONE" and r["shousai"]["joutai_kbn"] == "DONE"
    r = await juchu.meisai_henkou(db, "watanabe", j2, 1, suuryou=160)          # 増やせば未完了に戻る
    assert _g(r["shousai"])["joutai_kbn"] == "OPEN" and r["shousai"]["joutai_kbn"] == "OPEN"
    with pytest.raises(GyoumuError) as e:
        await juchu.meisai_torikeshi(db, "watanabe", j2, 1)
    assert e.value.code == "JUCHU_TORIKESHI_FUKA"
    r = await juchu.uchikiri(db, "watanabe", j2, 1, riyuu="顧客の都合で残りを取りやめ")
    g = _g(r["shousai"])
    assert (g["joutai_kbn"], g["shinchoku"], g["kanryou_riyuu"], g["zan_suu"]) == ("CLOSED", "UCHIKIRI", "顧客の都合で残りを取りやめ", 0)
    assert r["shousai"]["joutai_kbn"] == "DONE" and g["kingaku"] == D(150) * D(460)
    j4 = await _no(db, "C5001-PO-7741")         # 引当済（出荷なし）→ 取消で引当を外す
    r = await juchu.meisai_torikeshi(db, "watanabe", j4, riyuu="注文の取消")
    assert sum(x["suuryou"] for x in r["kaijo"]) == D(100)
    assert r["shousai"]["joutai_kbn"] == "CANCELLED" and _g(r["shousai"])["shinchoku"] == "TORIKESHI"
    with pytest.raises(GyoumuError) as e:
        await juchu.meisai_henkou(db, "watanabe", j4, 1, suuryou=10)
    assert e.value.code == "JUCHU_JOUTAI"
    r = await juchu.meisai_tsuika(db, "watanabe", await _no(db, "C5001-PO-7701"),
                                  [{"itm_cd": "FG-9100", "suuryou": 5, "nouki_bi": "2026-12-20"}])
    assert [m["gyou_no"] for m in r["meisai"]] == [1, 2] and r["joutai_kbn"] == "OPEN"
    assert _g(r, 2)["hanbai_tanka"] == D(450)


async def test_hogo(db):
    """引当の保護（赤で止める）：工程への投入・統合・分割・受注なしの配分・出荷・拠点間の移動・引継ぎ。"""
    set_clock(jst(27, 12))
    # 配分：FG-9100 はすべて引当・保留で空きが無い
    zk = {r["itm_cd"]: r for r in await souko.haibun_kanou_zaiko(db, "JP1")}
    assert "FG-9100" not in zk
    with pytest.raises(GyoumuError) as e:
        await souko.haibun(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                           gyou=[{"hinmoku_id": await _hin(db, "FG-9100"), "suuryou": 1}])
    assert e.value.code == "HAIBUN_ZAIKO_FUSOKU"
    # 出荷・移動・分割・統合
    with pytest.raises(GyoumuError) as e:
        await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                          meisai=[{"genpinhyo_no": L3, "suuryou": 1}])
    assert e.value.code == "HIKIATE_ZUMI" and "C5001" not in e.value.message and "SO-JP1" in e.value.message
    with pytest.raises(GyoumuError) as e:
        await idou.idou_shuppatsu(db, "ito", L3, "JP2")
    assert e.value.code == "HIKIATE_ZUMI_IDOU"
    assert any(x["code"] == "HIKIATE_ZUMI_IDOU" for x in (await idou.tsumi_kakunin(db, L3, "JP1", "HOUJINNAI"))["errors"])
    assert L3 not in [x["genpinhyo_no"] for x in await idou.tsumi_kouho(db, "JP1", "KOKYAKU")]
    await _ukeire(db, "JP1-0004790971", 100, jst(27, 10))
    await _ukeire(db, "JP1-0004790972", 100, jst(27, 10))
    a = await _touroku(db, 60, "2026-12-20")
    await juchu.hikiate(db, "watanabe", a["juchu_no"], 1, lots=[{"genpinhyo_no": "JP1-0004790971", "suuryou": 60}])
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004790971", [41], "JP1", henkan_riyuu_kbn="OTHER")
    assert e.value.code == "HIKIATE_ZUMI"
    await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004790971", [40], "JP1", henkan_riyuu_kbn="OTHER")   # 残り 60＝引当
    assert (await juchu.lot_hikiate(db, "JP1-0004790971"))["hikiate"] == D(60)
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.tougou(db, "nakamura", ["JP1-0004790971", "JP1-0004790972"], "JP1", henkan_riyuu_kbn="OTHER")
    assert e.value.code == "HIKIATE_ZUMI"
    v = await lot_henkan.tougou_kenshou(db, ["JP1-0004790972", "JP1-0004790971"], "JP1")
    assert not v["ok"] and v["lots"][1]["error"]["code"] == "HIKIATE_ZUMI"
    # 受注なしの出荷は空き（数量−引当中）まで
    with pytest.raises(GyoumuError) as e:
        await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                          meisai=[{"genpinhyo_no": "JP1-0004790971", "suuryou": 1}])
    assert e.value.code == "HIKIATE_ZUMI"
    # 受注なしの配分は空きのあるロットの空きだけ（4790972 の 100）
    d = await souko.haibun(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                           gyou=[{"hinmoku_id": await _hin(db, "FG-9100"), "suuryou": 100}])
    assert [(m["genpinhyo_no"], m["suuryou"]) for m in d["meisai"]] == [("JP1-0004790972", D(100))]
    with pytest.raises(GyoumuError) as e:
        await souko.haibun(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                           gyou=[{"hinmoku_id": await _hin(db, "FG-9100"), "suuryou": 41}])   # 空きは分割した 40 だけ
    assert e.value.code == "HAIBUN_ZAIKO_FUSOKU"
    await assert_balances(db)


async def test_hogo_buzai_hikitsugi(db):
    """工程への部材投入は引当を割れない（指定が空きを超えれば赤、省略なら空きまで）。引き当てた在庫の引継ぎも止める。"""
    set_clock(jst(27, 12))
    a = await juchu.juchu_touroku(db, "watanabe", kyoten_cd="JP1", juchusaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                                  meisai=[{"itm_cd": "PL-MAT-31", "suuryou": 478, "nouki_bi": "2026-12-20"},
                                          {"itm_cd": "MID-111", "suuryou": 10, "nouki_bi": "2026-12-20"}])
    await juchu.hikiate(db, "watanabe", a["juchu_no"], 1, lots=[{"genpinhyo_no": "JP1-0004790250", "suuryou": 478}])
    await juchu.hikiate(db, "watanabe", a["juchu_no"], 2, lots=[{"genpinhyo_no": "JP1-0004790911", "suuryou": 10}])
    j = await kj.kaishi(db, "takahashi", genpinhyo_no="JP1-0004821785", kyoten_cd="JP1", sagyousha_cd="S1001",
                        souchi_cd="PL-300-07", sagyouku_cd="PL1")
    with pytest.raises(GyoumuError) as e:
        await kj.buzai_scan(db, "takahashi", j["koutei_jisseki_id"], "JP1-0004790250", suuryou="4.8")
    assert e.value.code == "HIKIATE_ZUMI"
    r = await kj.buzai_scan(db, "takahashi", j["koutei_jisseki_id"], "JP1-0004790250")
    assert r["suuryou"] == D(2) and r["status"] == "FUSOKU"
    with pytest.raises(GyoumuError) as e:
        await kj.hikitsugi(db, "nakamura", "JP1-0004790911",
                           (await kj.hikitsugi_kouho(db, "JP1-0004790911"))["kouho"][0]["seihin_bop_id"])
    assert e.value.code == "HIKIATE_ZUMI"


async def test_jidou_kaijo(db):
    """自動解除（止めずに外して記録）：保留・廃棄・棚卸（足りない分だけ、納期の遅い受注から）・完了の取消。"""
    set_clock(jst(27, 12))
    j4, j5 = await _no(db, "C5001-PO-7741"), await _no(db, "C5001-PO-7750")
    # 棚卸：L3（150。J4 70 納期 12/04・J5 80 納期 12/10）を 100 に → 足りない 50 を納期の遅い J5 から外す
    t = await souko.tanaoroshi_kaishi(db, "ito", "JP1")
    await souko.jitsudana_nyuuryoku(db, "ito", t["tanaoroshi_no"], L3, 100)
    r = await souko.tanaoroshi_kakutei(db, "ito", t["tanaoroshi_no"])
    assert [(x["juchu_no"], x["genpinhyo_no"], x["suuryou"]) for x in r["jidou_kaijo"]] == [(j5, L3, D(50))]
    li = await juchu.lot_hikiate(db, L3)
    assert {(x["juchu_no"], x["suuryou"]) for x in li["juchu"]} == {(j4, D(70)), (j5, D(30))} and li["aki"] == D(0)
    g = _g(await juchu.juchu_shousai(db, j5))
    assert g["mi_hikiate_suu"] == D(150) and g["kaijo"][0]["kaijo_riyuu"].startswith("棚卸")
    # 廃棄：L4（J5 120）を廃棄 → J5 の引当を外す
    f = await hs.shochi_kettei(db, "yamada", L4, "SCRAP")
    assert f["lot"]["butsuri_joutai_kbn"] == "SCRAPPED"
    assert [(x["juchu_no"], x["genpinhyo_no"], x["suuryou"]) for x in f["jidou_kaijo"]] == [(j5, L4, D(120))]
    g = _g(await juchu.juchu_shousai(db, j5))
    assert (g["hikiate_suu"], g["mi_hikiate_suu"]) == (D(30), D(270))
    # 廃棄は先に不適合を起票して保留にするので、保留の時点で外れる（理由は保留）
    assert any(x["kaijo_riyuu"].startswith("保留") and x["suuryou"] == D(120) for x in g["kaijo"])
    # 完了の取消：在庫の製品 111Y（4790930、118）に引き当て、梱包の完了を取り消すと仕掛に戻るので外れる
    a = await juchu.juchu_touroku(db, "watanabe", kyoten_cd="JP1", juchusaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                                  meisai=[{"itm_cd": "FG-111Y", "suuryou": 100, "nouki_bi": "2026-12-20"}], hikiate=True)
    assert _g(a)["hikiate_suu"] == D(100)
    jid = (await db.query("""SELECT j.koutei_jisseki_id FROM T_KOUTEI_JISSEKI j JOIN T_LOT l ON l.lot_id = j.lot_id
                              WHERE l.genpinhyo_no = 'JP1-0004790930' AND j.joutai_kbn = 'DONE'
                              ORDER BY j.kanryou_nichiji DESC LIMIT 1"""))[0]["koutei_jisseki_id"]
    r = await kj.kanryou_torikeshi(db, "nakamura", jid)
    assert [(x["genpinhyo_no"], x["suuryou"]) for x in r["jidou_kaijo"]] == [("JP1-0004790930", D(100))]
    g = _g(await juchu.juchu_shousai(db, a["juchu_no"]))
    assert g["hikiate_suu"] == 0 and any(e["code"] == "JUCHU_JIDOU_KAIJO" for e in g["keikoku"])
    al = {x["alert_rule_cd"]: x for x in await kanri.alert_hantei(db, "A")}
    assert al["AL-HIKIATE-KAIJO"]["kensuu"] >= 3
    await assert_balances(db)


async def test_renkei_alert(db):
    """販売管理への出荷の連携に受注番号・行番号・販売単価・金額。受注なしの出荷は今どおり。アラートの3つ。"""
    lst = (await kanri.renkei_ichiran(db, atesaki="SALES"))["soushin"]
    by = {x["message_id"]: json.loads(x["naiyou"]) for x in lst}
    j1 = await _no(db, "C5001-PO-7701")
    m = by["SAL-SH-JP1-261120-0001"]["meisai"]
    assert len(m) == 1 and (m[0]["juchu_no"], m[0]["gyou_no"], m[0]["hanbai_tanka"], m[0]["kingaku"], m[0]["suuryou"],
                            m[0]["tsuuka"]) == (j1, 1, "450", "45000", "100", "JPY")
    assert by["SAL-SH-JP1-261120-0001"]["sanshou_no"] == j1
    old = next(v for k, v in by.items() if v["sanshou_no"] == "SO-26-1140")      # 受注なしの出荷
    assert "juchu_no" not in old["meisai"][0]
    set_clock(jst(27, 12))
    al = {a["alert_rule_cd"]: a for a in await kanri.alert_hantei(db, "A")}
    j8 = await _no(db, "C5001-PO-7720")
    assert al["AL-NOUKI"]["kensuu"] == 1 and al["AL-NOUKI"]["items"][0].startswith(f"{j8}-1") and \
        al["AL-NOUKI"]["taishou_mei"] == "納期遅れ"
    assert al["AL-HIKIATE"]["kensuu"] == 1 and "過ぎています" in al["AL-HIKIATE"]["items"][0]
    assert al["AL-HIKIATE-KAIJO"]["kensuu"] == 1 and L5 in al["AL-HIKIATE-KAIJO"]["items"][0]
    set_clock(jst(30, 12))     # 11/30：12/03 納期の J6（引当待ち 80）も「引当不足」に入る
    al = {a["alert_rule_cd"]: a for a in await kanri.alert_hantei(db, "A")}
    assert al["AL-HIKIATE"]["kensuu"] == 2


async def test_csv_torikomi(db):
    """受注の CSV 取込：見出し＋明細。同じ顧客注文番号の行が1つの受注。1行でも失敗したら何も登録しない。二重は止める。"""
    set_clock(jst(27, 12))
    name, data = torikomi.juchu_template()
    assert name.endswith(".csv") and data.startswith("﻿".encode())
    head = "顧客注文番号,受注先区分,取引先コード,相手法人コード,出荷拠点,受注日,品目コード,SUB1,数量,納期,販売単価,備考,余り\n"
    ok = (head + "PO-9001,顧客,T-CUST01,,JP1,2026/11/27,FG-9100,,10,2026-12-10,,急ぎ,x\n"
                 "PO-9001,顧客,T-CUST01,,JP1,2026/11/27,SEMI-2040,B,20,2026-12-12,130,,\n"
                 "PO-9002,グループ法人,,B,JP1,,FG-7310-A,,5,46371,,,\n")
    r = await torikomi.juchu_torikomi(db, "watanabe", "j.csv", ok.encode("utf-8"))
    assert r["kensuu"] == 2 and r["mushi"] == ["余り"] and [x["gyou_suu"] for x in r["juchu"]] == [2, 1]
    s = await juchu.juchu_shousai(db, r["juchu"][0]["juchu_no"])
    assert (s["juchu_bi"], s["bikou"], [m["hanbai_tanka"] for m in s["meisai"]]) == ("2026-11-27", "急ぎ", [D(450), D(130)])
    g = await juchu.juchu_shousai(db, r["juchu"][1]["juchu_no"])
    assert g["juchusaki_kbn"] == "GROUP" and g["meisai"][0]["nouki_bi"] == "2026-12-15"     # Excel のシリアル値
    n = len(await db.query("SELECT 1 FROM T_JUCHU"))
    with pytest.raises(GyoumuError) as e:      # 二重の取込と、品目の誤りの行 → 何も登録しない
        await torikomi.juchu_torikomi(db, "watanabe", "j.csv", (head + "PO-9001,顧客,T-CUST01,,JP1,,FG-9100,,1,2026-12-10,,,\n"
                                                                "PO-9003,顧客,T-CUST01,,JP1,,NO-SUCH,,1,2026-12-10,,,\n"
                                                                "PO-9004,顧客,T-CUST01,,JP1,,FG-9100,,1,2026-12-10,,,\n"
                                                                "PO-9005,顧客,T-CUST01,,JP1,,FG-9100,,,2026-12-10,,,\n").encode())
    assert e.value.code == "JUCHU_TORIKOMI_ERR" and e.value.detail["kensuu"] == 3
    assert [x["gyou"] for x in e.value.detail["errors"]] == [2, 3, 5]
    assert len(await db.query("SELECT 1 FROM T_JUCHU")) == n
    with pytest.raises(GyoumuError) as e:
        await torikomi.juchu_torikomi(db, "watanabe", "j.csv", "品目コード,数量\nA,1\n".encode())
    assert e.value.code == "TORIKOMI_FILE_FUSEI"
    r = await torikomi.juchu_torikomi(db, "watanabe", "j.csv", (head + "PO-9006,顧客,T-CUST01,,JP1,,FG-7310-A,,10,2026-12-10,,,\n")
                                      .encode("cp932"), hikiate=True)
    assert _g(await juchu.juchu_shousai(db, r["juchu"][0]["juchu_no"]))["hikiate_suu"] == D(10)   # 1780 の空き 40 から


async def test_tanka_master_kengen(db):
    """販売単価：受注日に有効な単価（改定）。マスタ保守の「販売」は受注の登録の権限。営業・倉庫の人の受注の参照。"""
    set_clock(jst(27, 12))
    tid = (await db.query("SELECT torihikisaki_id FROM M_TORIHIKISAKI WHERE torihikisaki_cd = 'T-CUST01'"))[0]["torihikisaki_id"]
    hid = await _hin(db, "FG-9100")
    assert (await juchu.hanbai_tanka(db, torihikisaki_id=tid, hinmoku_id=hid, tani="個", hizuke="2026-11-30"))["tanka"] == D(450)
    assert (await juchu.hanbai_tanka(db, torihikisaki_id=tid, hinmoku_id=hid, tani="個", hizuke="2026-12-01"))["tanka"] == D(480)
    assert await juchu.hanbai_tanka(db, torihikisaki_id=tid, hinmoku_id=hid, tani="箱") is None
    r = await juchu.juchu_touroku(db, "watanabe", kyoten_cd="JP1", juchusaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                                  juchu_bi="2026-12-01", meisai=[{"hinmoku_id": hid, "suuryou": 3, "nouki_bi": "2026-12-09"},
                                                                 {"hinmoku_id": hid, "suuryou": 2, "nouki_bi": "2026-12-09",
                                                                  "tanka": "500"}])
    assert [m["hanbai_tanka"] for m in r["meisai"]] == [D(480), D(500)] and r["kingaku"] == D(2440)
    for bad, code in [({"juchusaki_kbn": "CUSTOMER", "torihikisaki_cd": "T-SUP01"}, "JUCHU_SAKI_FUMEI"),
                      ({"juchusaki_kbn": "GROUP", "aite_houjin_cd": "A"}, "JUCHU_SAKI_FUMEI"),
                      ({"juchusaki_kbn": "SUBCON", "torihikisaki_cd": "T-KSHA"}, "JUCHU_SAKI_FUMEI")]:
        with pytest.raises(GyoumuError) as e:
            await juchu.juchu_touroku(db, "watanabe", kyoten_cd="JP1", meisai=[{"hinmoku_id": hid, "suuryou": 1,
                                                                                 "nouki_bi": "2026-12-09"}], **bad)
        assert e.value.code == code
    with pytest.raises(GyoumuError) as e:
        await juchu.juchu_touroku(db, "watanabe", kyoten_cd="JP1", juchusaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                                  meisai=[{"hinmoku_id": hid, "suuryou": 1, "nouki_bi": "2026-12-09", "tani": "箱"}])
    assert e.value.code == "JUCHU_HINMOKU_FUSEI"
    assert [x["torihikisaki_cd"] for x in await juchu.juchusaki_kouho(db, "JP1")] == ["T-CUST01", "T-B"]
    # マスタ保守
    g = next(x for x in hoshu.hoshu_tables() if x["group"] == "販売")
    assert g["kengen"] == [("JUCHU", "WRITE")] and [t["table"] for t in g["tables"]] == ["M_HANBAI_TANKA"]
    sup = (await db.query("SELECT torihikisaki_id FROM M_TORIHIKISAKI WHERE torihikisaki_cd = 'T-SUP01'"))[0]["torihikisaki_id"]
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "watanabe", "M_HANBAI_TANKA", {"houjin_id": 1, "torihikisaki_id": sup, "hinmoku_id": hid,
                                                                    "tani": "個", "tekiyou_kaishi_bi": "2026-12-01", "tanka": "1"})
    assert e.value.code == "HOSHU_CHECK"
    await hoshu.hoshu_hozon(db, "watanabe", "M_HANBAI_TANKA", {"houjin_id": 1, "torihikisaki_id": tid, "hinmoku_id": hid,
                                                                "tani": "個", "tekiyou_kaishi_bi": "2027-01-01", "tanka": "490"})
    assert (await juchu.hanbai_tanka(db, torihikisaki_id=tid, hinmoku_id=hid, tani="個", hizuke="2027-01-05"))["tanka"] == D(490)
    # 権限：営業は受注の登録、倉庫（物流）は受注の参照だけ、作業者は受注を見られない
    eig = await kengen.riyousha_kengen(db, "watanabe")
    assert eig["roles"] == ["EIGYOU"] and kengen.kengen_ari(eig, kengen.JUCHU_TOUROKU)
    ito = await kengen.riyousha_kengen(db, "ito")
    assert kengen.kengen_ari(ito, kengen.JUCHU_SANSHOU) and not kengen.kengen_ari(ito, kengen.JUCHU_TOUROKU)
    assert not kengen.kengen_ari(await kengen.riyousha_kengen(db, "takahashi"), kengen.JUCHU_SANSHOU)
    assert kengen.kengen_ari(await kengen.riyousha_kengen(db, "admin"), kengen.JUCHU_TOUROKU)


async def test_upgrade_adds_juchu(db):
    """受注の表が無い版の DB に migrate.upgrade が表・区分・アラートの区分を足し（schema.sql と同じ定義）、マスタのサンプルを入れる。"""
    from genpin.db import migrate
    from genpin.schema.seed import HANBAI_TANKA
    tbl = ("m_hanbai_tanka", "t_juchu", "t_juchu_meisai", "t_juchu_hikiate")
    sql = """SELECT table_name, column_name, data_type, numeric_precision, numeric_scale, is_nullable, column_default, ordinal_position
               FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ANY($1::text[])
              ORDER BY table_name, column_name"""
    ck = """SELECT c.conname, pg_get_constraintdef(c.oid) AS d FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
             WHERE t.relname = ANY($1::text[]) OR c.conname = 'ck_m_alert_rule_1' ORDER BY 1"""
    ix = "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = ANY($1::text[]) ORDER BY 1"
    arr = "{" + ",".join(tbl) + "}"
    before = (await db.query(sql, [arr]), await db.query(ck, [arr]), await db.query(ix, [arr]))
    codes = await db.query("SELECT code_shubetsu, code FROM M_CODE WHERE code_shubetsu LIKE '%JUCHU%' "
                           "OR code_shubetsu = 'M_ALERT_RULE.TAISHOU_KBN' ORDER BY 1, 2")
    # 製造指示の無い版には、後から足した製造指示充当・引継ぎ前の製造指示・かんばんも無い（DESIGN_NOTES 187・191）
    await db.exec_script("""DROP TABLE T_SEIZOU_SHIJI_JUUTOU; DROP TABLE M_KANBAN; ALTER TABLE T_LOT DROP COLUMN MAE_SEIZOU_SHIJI_ID;
                            DELETE FROM M_ALERT_RULE WHERE taishou_kbn = 'KANBAN_KIRE';
                            DELETE FROM M_ROLE_KENGEN WHERE kinou_cd = 'KANBAN';
                            DELETE FROM M_CODE WHERE code_shubetsu = 'T_SEIZOU_SHIJI_JUUTOU.JUUTOU_KBN'
                               OR (code_shubetsu = 'M_ALERT_RULE.TAISHOU_KBN' AND code = 'KANBAN_KIRE');""")
    # 受注の表が無い版には製造指示（受注明細を参照する）も、使用期限の変更履歴・アラートの対象「使用期限」も、
    # 装置状態履歴・アラートの対象「装置の長い停止」も無い
    await db.exec_script("""DROP TABLE T_SOUCHI_JOUTAI_RIREKI;
                            DELETE FROM M_ALERT_RULE WHERE taishou_kbn = 'SOUCHI_TEISHI';""")
    await db.exec_script("""DROP TABLE T_LOT_KIGEN_RIREKI;
                            DELETE FROM M_ALERT_RULE WHERE taishou_kbn IN ('KIGEN_GIRE', 'KIGEN_MAJIKA');""")
    await db.exec_script("""ALTER TABLE T_LOT DROP COLUMN SEIZOU_SHIJI_ID; DROP TABLE T_SEIZOU_SHIJI;
                            DELETE FROM M_ALERT_RULE WHERE taishou_kbn = 'SEIZOU_OKURE';
                            DELETE FROM M_CODE WHERE code_shubetsu = 'M_ALERT_RULE.TAISHOU_KBN' AND code = 'SEIZOU_OKURE';""")
    await db.exec_script("""DROP TABLE T_JUCHU_HIKIATE; DROP TABLE T_JUCHU_MEISAI; DROP TABLE T_JUCHU; DROP TABLE M_HANBAI_TANKA;
                            DELETE FROM M_ALERT_RULE WHERE taishou_kbn IN ('NOUKI_OKURE', 'HIKIATE_FUSOKU', 'HIKIATE_KAIJO');
                            ALTER TABLE M_ALERT_RULE DROP CONSTRAINT CK_M_ALERT_RULE_1;
                            ALTER TABLE M_ALERT_RULE ADD CONSTRAINT CK_M_ALERT_RULE_1 CHECK (TAISHOU_KBN IN
                              ('STAGNATION', 'LONG_HOLD', 'STOCK_DIFF', 'INTEG_ERROR'));
                            DELETE FROM M_CODE WHERE code_shubetsu LIKE '%JUCHU%'
                               OR (code_shubetsu = 'M_ALERT_RULE.TAISHOU_KBN' AND code IN ('NOUKI_OKURE', 'HIKIATE_FUSOKU', 'HIKIATE_KAIJO'));""")
    done = await migrate.upgrade(db)
    assert {"t_juchu.juchu_id", "ck_m_alert_rule_1:HIKIATE_KAIJO", "t_seizou_shiji.seizou_shiji_id"} <= set(done)
    assert (await db.query(sql, [arr]), await db.query(ck, [arr]), await db.query(ix, [arr])) == before
    assert await db.query("SELECT code_shubetsu, code FROM M_CODE WHERE code_shubetsu LIKE '%JUCHU%' "
                          "OR code_shubetsu = 'M_ALERT_RULE.TAISHOU_KBN' ORDER BY 1, 2") == codes
    assert len(await db.query("SELECT 1 FROM M_HANBAI_TANKA")) == len(HANBAI_TANKA)
    assert len(await db.query("SELECT 1 FROM M_ALERT_RULE WHERE taishou_kbn = 'HIKIATE_KAIJO'")) == 1
    assert len(await db.query("SELECT 1 FROM M_USER WHERE login_id = 'watanabe'")) == 1   # 既にある利用者は足さない
    assert await migrate.upgrade(db) == []
    assert await db.query("SELECT 1 FROM pg_trigger WHERE tgname = 'tr_kansa_t_juchu_hikiate'")


async def test_gamen_you_no_kaeri(db):
    """画面が使う戻り値：受注先の候補の取引先ID（販売単価の初期値）、準備中の出荷の一覧の受注番号、
    品質の操作（起票・検査不合格）の自動解除（DESIGN_NOTES 125・133）。"""
    set_clock(jst(27, 12))
    k = {x["torihikisaki_cd"]: x for x in await juchu.juchusaki_kouho(db, "JP1")}
    hid = await _hin(db, "FG-9100")
    assert (await juchu.hanbai_tanka(db, torihikisaki_id=k["T-CUST01"]["torihikisaki_id"], hinmoku_id=hid,
                                     tani="個"))["tanka"] == D(450)
    j3 = await _no(db, "C5001-PO-7730")
    by = {x["shukka_no"]: x for x in await souko.shukka_junbi_ichiran(db, "JP1")}
    assert sorted(len(x["juchu_nos"]) for x in by.values()) == [0, 1]
    assert any(x["juchu_nos"] == [j3] for x in by.values())
    j4 = await _no(db, "C5001-PO-7741")
    r = await hs.futekigou_kihyou(db, "yamada", L3)
    assert {x["juchu_no"] for x in r["jidou_kaijo"]} >= {j4}
    r = await hs.futekigou_kihyou(db, "yamada", "JP1-0004821780")
    assert r["jidou_kaijo"] == []
