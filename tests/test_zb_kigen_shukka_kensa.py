"""(zb) 製造日・使用期限・出荷前検査：製造日と期限の決め方と受け継ぎ（発行・産出・受入・分割・統合・法人間）、先入れ先出しの順、
期限切れの止め（読み込み・開始・部材・出荷・ピッキング・積込・引当・配分）と期限の変更、アラート、出荷前検査の門、
在庫照会の値、移行（DESIGN_NOTES 169〜177）。"""
from decimal import Decimal as D

import pytest

from genpin.db.base import set_clock
from genpin.schema import codes
from genpin.services import genpinhyo, hinshitsu as hs, idou, juchu, kanri, koutei_jisseki as kj, lot_henkan, souko, zaiko
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst, lot, seed_haibun_torikeshi

FG_TH = "TH1-0007100003"   # タイの製品 TH-7310 A（出荷前検査あり。サンプルで最終検査に合格）


async def _hin(db, itm_cd, sub1="", houjin_id=1):
    return (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = $1 AND sub1 = $2 AND houjin_id = $3",
                           [itm_cd, sub1, houjin_id]))[0]["hinmoku_id"]


async def _bop(db, itm_cd, han):
    return (await db.query("SELECT b.seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                           "WHERE i.itm_cd = $1 AND b.han = $2", [itm_cd, han]))[0]["seihin_bop_id"]


async def _recv(db, itm, q, **kw):
    r = await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=await _hin(db, itm),
                          suuryou=q, torihikisaki_cd="T-SUP01", hokan_basho_cd="SHELF", **kw)
    return r["lot"]


def _hz(v) -> str | None:
    return str(v)[:10] if v else None


# ---------------------------------------------------------------------------
# 製造日・使用期限の決め方と受け継ぎ
# ---------------------------------------------------------------------------
async def test_hakkou_wa_kyoten_no_kyou(db):
    """発行の製造日は拠点の暦日（JST 1:00 は UTC では前日）。有効日数の無い品目は期限なし。"""
    set_clock(jst(29, 1))
    r = await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=await _bop(db, "FG-7310-A", 3),
                               hinmoku_id=await _hin(db, "SEMI-2030"), suuryou=10, kyoten_cd="JP1")
    l = await lot(db, r["genpinhyo_no"])
    assert (_hz(l["seizou_bi"]), l["shiyou_kigen_bi"]) == ("2026-11-29", None)
    assert (r["lot"]["seizou_bi"], r["lot"]["shiyou_kigen_bi"]) == ("2026-11-29", None)


async def test_shiire_ukeire_no_hizuke(db):
    """仕入先受入：省略で製造日＝受入日・期限＝製造日＋有効日数、入力した製造日・期限を使う、期限が製造日より前・日付の誤りは止める。"""
    set_clock(jst(28, 10))
    a = await _recv(db, "PL-MAT-20", 1)                                   # 有効日数 365
    assert (a["seizou_bi"], a["shiyou_kigen_bi"]) == ("2026-11-28", "2027-11-28")
    b = await _recv(db, "PL-MAT-20", 1, seizou_bi="2026/10/01")
    assert (b["seizou_bi"], b["shiyou_kigen_bi"]) == ("2026-10-01", "2027-10-01")
    c = await _recv(db, "PL-MAT-20", 1, seizou_bi="2026-10-01", shiyou_kigen_bi="2026-12-31")
    assert (c["seizou_bi"], c["shiyou_kigen_bi"]) == ("2026-10-01", "2026-12-31")
    d = await _recv(db, "PL-MAT-31", 1)                                   # 有効日数なし
    assert (d["seizou_bi"], d["shiyou_kigen_bi"]) == ("2026-11-28", None)
    with pytest.raises(GyoumuError) as e:
        await _recv(db, "PL-MAT-20", 1, seizou_bi="2026-10-01", shiyou_kigen_bi="2026-09-30")
    assert e.value.code == "KIGEN_FUSEI"
    with pytest.raises(GyoumuError) as e:
        await _recv(db, "PL-MAT-20", 1, seizou_bi="2026-13-01")
    assert e.value.code == "SEIZOU_HIZUKE_FUSEI"
    await assert_balances(db)


async def test_bunkatsu_tougou_no_uketsugi(db):
    """分割は元の製造日・期限を受け継ぎ、統合は製造日の最も古いもの・期限の最も早いもの（期限なしは数えない）。"""
    set_clock(jst(28, 10))
    a = await _recv(db, "PL-MAT-20", 4, seizou_bi="2026-10-01", shiyou_kigen_bi="2027-03-31")
    b = await _recv(db, "PL-MAT-20", 2, seizou_bi="2026-09-15", shiyou_kigen_bi="2027-06-30")
    sp = await lot_henkan.bunkatsu(db, "ito", a["genpinhyo_no"], [1], "JP1", henkan_riyuu_kbn="SHIP_UNIT")
    n = await lot(db, sp["shin_lots"][0]["genpinhyo_no"])
    assert (_hz(n["seizou_bi"]), _hz(n["shiyou_kigen_bi"])) == ("2026-10-01", "2027-03-31")
    await hs.kigen_henkou(db, "yamada", a["genpinhyo_no"], None, "期限の管理をやめた")   # 期限なし
    t = await lot_henkan.tougou(db, "ito", [a["genpinhyo_no"], b["genpinhyo_no"]], "JP1", henkan_riyuu_kbn="SHIP_UNIT")
    m = await lot(db, t["shin_lot"]["genpinhyo_no"])
    assert (_hz(m["seizou_bi"]), _hz(m["shiyou_kigen_bi"])) == ("2026-09-15", "2027-06-30")
    await assert_balances(db)


async def test_sample_no_uketsugi(db):
    """サンプルの流れ：選別（ランク分け）は元の製造日を受け継ぎ、法人間の受入も出荷側を受け継ぐ。品目の変わる組立は今日が製造日で、
    部材の期限は受け継がない。同じ品目のまま工程を進んでもロットの製造日は変わらない。"""
    src = await lot(db, "JP1-0004821770")
    assert _hz(src["seizou_bi"]) == "2026-11-17"                          # JST 8:00 の発行（UTC では前日）
    for no in ("JP1-0004821777", "JP1-0004821778"):                        # 選別の産出
        assert _hz((await lot(db, no))["seizou_bi"]) == "2026-11-17"
    taiou = await db.query("""SELECT s.seizou_bi AS s_bi, s.shiyou_kigen_bi AS s_kg, u.seizou_bi AS u_bi, u.shiyou_kigen_bi AS u_kg
                                FROM T_LOT_TAIOU t JOIN T_LOT s ON s.lot_id = t.shukka_lot_id JOIN T_LOT u ON u.lot_id = t.ukeire_lot_id
                               WHERE t.taiou_shubetsu_kbn = 'INTERCO' AND t.sakujo_flg = 0""")
    assert taiou and all((r["s_bi"], r["s_kg"]) == (r["u_bi"], r["u_kg"]) for r in taiou)
    fg = await lot(db, FG_TH)                                              # タイで組立（ICT 25日）
    assert (_hz(fg["seizou_bi"]), fg["shiyou_kigen_bi"]) == ("2026-11-25", None)
    assert (await lot(db, "JP1-0004790450"))["shiyou_kigen_bi"] is not None  # 投入した光沢剤には期限がある
    assert _hz((await lot(db, "JP1-0004821802"))["seizou_bi"]) == "2026-11-25"   # 発行の日のまま（成形の後も）


async def test_houjinkan_ukeire_no_uketsugi(db):
    """法人間の受入は品目コードが変わっても出荷側ロットの製造日・期限を受け継ぐ。"""
    await seed_haibun_torikeshi(db)
    set_clock(jst(28, 9))
    await hs.kigen_henkou(db, "yamada", "JP1-0004821780", "2027-03-01", "顧客の要求で期限を付けた")
    sh = await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="GROUP", aite_houjin_cd="B",
                           meisai=[{"genpinhyo_no": "JP1-0004821780", "suuryou": 40}])
    set_clock(jst(28, 15))
    r = await idou.ukeire(db, "somchai", kyoten_cd="TH1", ukeiremoto_kbn="GROUP",
                          shukka_meisai_id=sh["meisai"][0]["shukka_meisai_id"], hokan_basho_cd="SHELF",
                          seizou_bi="2026-01-01")                         # GROUP は渡しても使わない
    src = await lot(db, "JP1-0004821780")
    assert r["lot"]["itm_cd"] == "TH-7310"
    assert (r["lot"]["seizou_bi"], r["lot"]["shiyou_kigen_bi"]) == (_hz(src["seizou_bi"]), "2027-03-01")
    await assert_balances(db)


# ---------------------------------------------------------------------------
# 先入れ先出しの順
# ---------------------------------------------------------------------------
async def test_fifo_haibun(db):
    """倉庫の配分：使用期限の早い順（期限なしは最後）→ 製造日の古い順。"""
    set_clock(jst(28, 9))
    hid = await _hin(db, "PL-MAT-11")
    zaiko0 = {r["hinmoku_id"]: r for r in await souko.haibun_kanou_zaiko(db, "JP1")}[hid]["suuryou"]
    a = await _recv(db, "PL-MAT-11", 1, seizou_bi="2026-08-01")                      # 期限なし・古い
    b = await _recv(db, "PL-MAT-11", 1, seizou_bi="2026-11-01", shiyou_kigen_bi="2027-05-01")
    c = await _recv(db, "PL-MAT-11", 1, seizou_bi="2026-11-02", shiyou_kigen_bi="2027-01-31")
    d = await souko.haibun(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="GROUP", aite_houjin_cd="B",
                           gyou=[{"hinmoku_id": hid, "suuryou": zaiko0 + 3}])
    nos = [m["genpinhyo_no"] for m in d["meisai"]]
    # 期限ありの早い順が先頭、期限なしは後ろで製造日の古い順（サンプルのめっき材は 11/16 製造）
    assert nos[:3] == [c["genpinhyo_no"], b["genpinhyo_no"], a["genpinhyo_no"]] and len(nos) > 3


async def test_fifo_juchu_hikiate(db):
    """受注の引当の候補：期限の早い順（期限なしは最後）→ 製造日の古い順。期限切れのロットは候補に出さず、選んでも引き当てない。"""
    set_clock(jst(28, 9))
    x = await _recv(db, "FG-9100", 5, seizou_bi="2026-10-01")
    y = await _recv(db, "FG-9100", 5, seizou_bi="2026-09-01")
    z = await _recv(db, "FG-9100", 5, seizou_bi="2026-11-20", shiyou_kigen_bi="2027-01-31")
    w = await _recv(db, "FG-9100", 5, seizou_bi="2026-11-01", shiyou_kigen_bi="2026-11-27")   # 期限切れ
    r = await juchu.juchu_touroku(db, "watanabe", kyoten_cd="JP1", juchusaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                                  meisai=[{"itm_cd": "FG-9100", "suuryou": 3, "nouki_bi": "2026-12-20"}])
    k = await juchu.hikiate_kouho(db, r["juchu_no"], 1)
    nos = [c["genpinhyo_no"] for c in k["kouho"]]
    assert w["genpinhyo_no"] not in nos
    assert nos[0] == z["genpinhyo_no"] and nos.index(y["genpinhyo_no"]) < nos.index(x["genpinhyo_no"])
    assert k["kouho"][0]["shiyou_kigen_bi"] == "2027-01-31" and k["kouho"][0]["teian"] == 3
    with pytest.raises(GyoumuError) as e:
        await juchu.hikiate(db, "watanabe", r["juchu_no"], 1, lots=[{"genpinhyo_no": w["genpinhyo_no"], "suuryou": 1}])
    assert e.value.code == "HIKIATE_TAISHOU_GAI" and "使用期限" in e.value.message
    h = await juchu.hikiate(db, "watanabe", r["juchu_no"], 1)
    assert [x_["genpinhyo_no"] for x_ in h["hikiate"]] == [z["genpinhyo_no"]]


# ---------------------------------------------------------------------------
# 期限切れの止めと期限の変更
# ---------------------------------------------------------------------------
async def test_kigen_gire_wa_kaishi_dekinai(db):
    """期限切れ（拠点の今日 > 期限）は読み込みの検証・開始で止める。期限の当日は使える。"""
    no = "JP1-0004821802"
    seizou = _hz((await lot(db, no))["seizou_bi"])
    set_clock(jst(27, 9))
    await hs.kigen_henkou(db, "yamada", no, "2026-11-27", "試験で期限を付けた")
    set_clock(jst(27, 23, 30))                                             # 期限の当日（拠点の暦日）
    y = await kj.lot_yomikomi(db, no, "JP1")
    assert "KIGEN_GIRE" not in [e["code"] for e in y["errors"]]
    set_clock(jst(28, 0, 30))                                              # UTC では 27日だが拠点では 28日
    y = await kj.lot_yomikomi(db, no, "JP1")
    assert "KIGEN_GIRE" in [e["code"] for e in y["errors"]]
    with pytest.raises(GyoumuError) as e:
        await kj.kaishi(db, "takahashi", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1002", sagyouku_cd="PL1")
    assert e.value.code == "KIGEN_GIRE" and "2026-11-27" in e.value.message
    # 期限を延ばすと（理由と履歴つき）開始できる
    r = await hs.kigen_henkou(db, "yamada", no, "2026-12-31", "再検査で延長")
    assert (r["mae_kigen_bi"], r["ato_kigen_bi"]) == ("2026-11-27", "2026-12-31")
    rire = await hs.kigen_rireki(db, no)
    assert [(x["mae_kigen_bi"], x["ato_kigen_bi"], x["henkou_riyuu"]) for x in rire] == \
        [("2026-11-27", "2026-12-31", "再検査で延長"), (None, "2026-11-27", "試験で期限を付けた")]
    assert seizou <= "2026-11-27"
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1002", sagyouku_cd="PL1")
    assert j["koutei_jisseki_id"]


async def test_kigen_henkou_no_kenshou(db):
    """期限の変更：理由は必須、製造日より前・同じ期限・使い終わったロットは変えられない。"""
    set_clock(jst(28, 9))
    with pytest.raises(GyoumuError) as e:
        await hs.kigen_henkou(db, "yamada", "JP1-0004790455", "2027-01-31", "  ")
    assert e.value.code == "KIGEN_RIYUU_NASHI"
    with pytest.raises(GyoumuError) as e:
        await hs.kigen_henkou(db, "yamada", "JP1-0004790455", "2026-05-01", "誤り")
    assert e.value.code == "KIGEN_FUSEI"
    with pytest.raises(GyoumuError) as e:
        await hs.kigen_henkou(db, "yamada", "JP1-0004790455", "2026-11-20", "同じ")
    assert e.value.code == "KIGEN_ONAJI"
    shipped = (await db.query("SELECT genpinhyo_no FROM T_LOT WHERE butsuri_joutai_kbn = 'SHIPPED' LIMIT 1"))[0]["genpinhyo_no"]
    with pytest.raises(GyoumuError) as e:
        await hs.kigen_henkou(db, "yamada", shipped, "2027-01-31", "出荷済み")
    assert e.value.code == "KIGEN_HENKOU_FUKA"
    info = await hs.lot_hinshitsu(db, "JP1-0004790455")
    assert info["kigen_joutai"] == "GIRE" and info["kigen_rireki"] == []


async def test_kigen_gire_no_buzai(db):
    """期限切れの部材は投入できない。品目違いは期限より先に知らせる。"""
    set_clock(jst(28, 9))
    await hs.kigen_henkou(db, "yamada", "JP1-0004790461", "2026-11-27", "試験")
    j = await kj.kaishi(db, "takahashi", genpinhyo_no="JP1-0004821785", kyoten_cd="JP1", sagyousha_cd="S1001",
                        souchi_cd="PL-300-07")
    with pytest.raises(GyoumuError) as e:
        await kj.buzai_scan(db, "takahashi", j["koutei_jisseki_id"], "JP1-0004790461")
    assert e.value.code == "KIGEN_GIRE"
    with pytest.raises(GyoumuError) as e:
        await kj.buzai_scan(db, "takahashi", j["koutei_jisseki_id"], "JP1-0004790455")   # 期限切れだが品目違い
    assert e.value.code == "BUZAI_HINMOKU_CHIGAI"


async def test_kigen_gire_wa_shukka_dekinai(db):
    """期限切れは顧客・法人間の出荷、ピッキング、積込の確認で止め、配分の在庫から除く。廃棄はできる。"""
    await seed_haibun_torikeshi(db)
    set_clock(jst(27, 10))
    await hs.kigen_henkou(db, "yamada", "JP1-0004821780", "2026-11-27", "試験")
    hid = await _hin(db, "FG-7310-A")
    d = await souko.haibun(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                           gyou=[{"hinmoku_id": hid, "suuryou": 30}])
    set_clock(jst(28, 9))
    assert hid not in {r["hinmoku_id"] for r in await souko.haibun_kanou_zaiko(db, "JP1")}
    sd = await souko.shukka_junbi_shousai(db, d["shukka_no"])
    assert sd["meisai"][0]["kigen_gire"] is True
    with pytest.raises(GyoumuError) as e:
        await souko.picking(db, "ito", d["shukka_no"], "JP1-0004821780")
    assert e.value.code == "KIGEN_GIRE"
    await souko.haibun_torikeshi(db, "ito", d["shukka_no"])
    for kbn, kw in (("CUSTOMER", {"torihikisaki_cd": "T-CUST01"}), ("GROUP", {"aite_houjin_cd": "B"})):
        with pytest.raises(GyoumuError) as e:
            await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn=kbn, meisai=[{"genpinhyo_no": "JP1-0004821780",
                                                                                      "suuryou": 10}], **kw)
        assert e.value.code == "KIGEN_GIRE"
    t = await idou.tsumi_kakunin(db, "JP1-0004821780", "JP1", "KOKYAKU")
    assert "KIGEN_GIRE" in [x["code"] for x in t["errors"]]
    t = await idou.tsumi_kakunin(db, "JP1-0004821780", "JP1", "KYOTENKAN")   # 拠点間の移動は止めない
    assert "KIGEN_GIRE" not in [x["code"] for x in t["errors"]]
    # 廃棄（不適合の処置）はできる
    r = await hs.shochi_kettei(db, "yamada", "JP1-0004821780", "SCRAP", bikou="期限切れ")
    assert r["lot"]["butsuri_joutai_kbn"] == "SCRAPPED"
    await assert_balances(db)


async def test_kigen_alert(db):
    """アラート：使用期限切れ（サンプルの光沢剤 旧仕様）と、N 日以内に期限が来るロット。在庫照会の札。"""
    set_clock(jst(28, 9))
    await hs.kigen_henkou(db, "yamada", "JP1-0004790461", "2026-12-20", "試験")
    al = {a["alert_rule_cd"]: a for a in await kanri.alert_hantei(db, "A")}
    assert al["AL-KIGEN-GIRE"]["kensuu"] == 1 and "JP1-0004790455" in al["AL-KIGEN-GIRE"]["items"][0]
    assert "8日超過" in al["AL-KIGEN-GIRE"]["items"][0]
    # サンプルの期限間近の例 4790456（期限 12/7。DESIGN_NOTES 211）と、期限を 12/20 にした 4790461（期限の早い順）
    assert [x.split("　")[0] for x in al["AL-KIGEN-MAJIKA"]["items"]] == ["JP1-0004790456", "JP1-0004790461"]
    assert "あと9日" in al["AL-KIGEN-MAJIKA"]["items"][0] and "あと22日" in al["AL-KIGEN-MAJIKA"]["items"][1]
    m = {x["genpinhyo_no"]: x for x in await zaiko.zaiko_lot_meisai(db, itm_cd="PL-MAT-12")}
    assert m["JP1-0004790455"]["kigen_joutai"] == "GIRE" and m["JP1-0004790455"]["shiyou_kigen_bi"] == "2026-11-20"
    m = {x["genpinhyo_no"]: x for x in await zaiko.zaiko_lot_meisai(db, itm_cd="PL-MAT-20")}
    assert m["JP1-0004790461"]["kigen_joutai"] == "MAJIKA" and m["JP1-0004790450"]["kigen_joutai"] is None
    assert m["JP1-0004790461"]["keika_nissuu_seizou"] == 12                # 製造日 11/16 から
    rule = await db.query("SELECT jouken FROM M_ALERT_RULE WHERE alert_rule_cd = 'AL-KIGEN-MAJIKA'")
    assert rule[0]["jouken"] == '{"nissuu": 30}'


# ---------------------------------------------------------------------------
# 出荷前検査の門
# ---------------------------------------------------------------------------
async def _th_pending(db):
    """JP1 の製品 1780 から 40 個をタイへ（法人間）出し、品質を未判定にして TH1 で在庫に受け入れる（出荷前検査が要る TH-7310 A）。"""
    await seed_haibun_torikeshi(db)
    set_clock(jst(28, 9))
    sh = await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="GROUP", aite_houjin_cd="B",
                           meisai=[{"genpinhyo_no": "JP1-0004821780", "suuryou": 40}])
    set_clock(jst(28, 15))
    r = await idou.ukeire(db, "somchai", kyoten_cd="TH1", ukeiremoto_kbn="GROUP", hinshitsu="PENDING",
                          shukka_meisai_id=sh["meisai"][0]["shukka_meisai_id"], hokan_basho_cd="SHELF")
    return r["lot"]["genpinhyo_no"]


async def test_shukka_kensa_mon(db):
    """出荷前検査が要る品目：顧客へは品質が合格・条件付きのロットだけ。法人間は止めない。検査に合格すれば出せる。"""
    no = await _th_pending(db)
    hid = await _hin(db, "TH-7310", "A", houjin_id=2)
    m = {x["genpinhyo_no"]: x for x in await zaiko.zaiko_lot_meisai(db, itm_cd="TH-7310")}
    assert m[no]["shukka_kensa_mi"] is True and m[FG_TH]["shukka_kensa_mi"] is False
    with pytest.raises(GyoumuError) as e:
        await idou.shukka(db, "somchai", kyoten_cd="TH1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-THCUST",
                          meisai=[{"genpinhyo_no": no, "suuryou": 5}])
    assert e.value.code == "SHUKKA_KENSA_MI" and "未判定" in e.value.message
    t = await idou.tsumi_kakunin(db, no, "TH1", "KOKYAKU")
    assert "SHUKKA_KENSA_MI" in [x["code"] for x in t["errors"]]
    # 配分：顧客向けは検査済みの数量だけ（未了の数量は別に出す）。グループ法人向けは数える
    fg = (await lot(db, FG_TH))["genzai_suuryou"]
    z = {r["hinmoku_id"]: r for r in await souko.haibun_kanou_zaiko(db, "TH1", "CUSTOMER")}[hid]
    assert (z["suuryou"], z["kensa_mi_suuryou"]) == (fg, D(40))
    z = {r["hinmoku_id"]: r for r in await souko.haibun_kanou_zaiko(db, "TH1")}[hid]
    assert (z["suuryou"], z["kensa_mi_suuryou"]) == (fg + 40, 0)
    with pytest.raises(GyoumuError) as e:
        await souko.haibun(db, "somchai", kyoten_cd="TH1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-THCUST",
                           gyou=[{"hinmoku_id": hid, "suuryou": fg + 1}])
    assert e.value.code == "HAIBUN_ZAIKO_FUSOKU"
    sh = await idou.shukka(db, "somchai", kyoten_cd="TH1", shukkasaki_kbn="GROUP", aite_houjin_cd="A",
                           meisai=[{"genpinhyo_no": no, "suuryou": 5}])
    assert sh["shukka_no"]
    # 在庫のロットに最終検査（合格）を記録すると顧客へ出せる
    k = await hs.kensa_touroku(db, "somchai", no, "SAISHU", meisai=[{"koumoku_no": 1, "hantei_kbn": "OK"},
                                                                    {"koumoku_no": 2, "hantei_kbn": "OK"}])
    assert k["hantei_kbn"] == "PASS" and k["lot"]["hinshitsu_joutai_kbn"] == "PASS"
    sh = await idou.shukka(db, "somchai", kyoten_cd="TH1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-THCUST",
                           meisai=[{"genpinhyo_no": no, "suuryou": 5}])
    assert sh["shukka_no"]
    await assert_balances(db)


async def test_shukka_kensa_picking(db):
    """検査に合格したロットは、顧客向けの配分・ピッキング・確定まで通る。"""
    set_clock(jst(28, 11))
    hid = await _hin(db, "TH-7310", "A", houjin_id=2)
    d = await souko.haibun(db, "somchai", kyoten_cd="TH1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-THCUST",
                           gyou=[{"hinmoku_id": hid, "suuryou": 10}])
    assert [m["genpinhyo_no"] for m in d["meisai"]] == [FG_TH] and d["meisai"][0]["shukka_kensa_mi"] is False
    p = await souko.picking(db, "somchai", d["shukka_no"], FG_TH)
    r = await souko.shukka_kakutei(db, "somchai", d["shukka_no"])
    assert r["meisai"][0]["genpinhyo_no"] == p["genpinhyo_no"]
    await assert_balances(db)


async def test_shukka_kensa_flg_nashi_wa_kawaranai(db):
    """出荷前検査の要らない品目（フラグ0）は、未判定のロットも今までどおり顧客へ出せる。受注の引当は検査に関係なくできる。"""
    set_clock(jst(28, 9))
    a = await _recv(db, "FG-9100", 5, hinshitsu="PENDING")
    sh = await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                           meisai=[{"genpinhyo_no": a["genpinhyo_no"], "suuryou": 2}])
    assert sh["shukka_no"]
    no = await _th_pending(db)
    r = await juchu.juchu_touroku(db, "somchai", kyoten_cd="TH1", juchusaki_kbn="CUSTOMER", torihikisaki_cd="T-THCUST",
                                  meisai=[{"itm_cd": "TH-7310", "sub1": "A", "suuryou": 60, "nouki_bi": "2026-12-20"}],
                                  hikiate=True)
    hk = r["hikiate_kekka"]["hikiate"]
    assert no in [x["genpinhyo_no"] for x in hk]                           # 検査未了でも引当はできる


async def test_kokyaku_shukka_wa_zaiko_dake(db):
    """顧客へは工程を終えた在庫だけ（仕掛中のロットは止める。DESIGN_NOTES 176）。"""
    set_clock(jst(28, 9))
    with pytest.raises(GyoumuError) as e:
        await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                          meisai=[{"genpinhyo_no": "JP1-0004821802", "suuryou": 1}])
    assert e.value.code == "KOKYAKU_SHUKKA_ZAIKO_NOMI"
    t = await idou.tsumi_kakunin(db, "JP1-0004821802", "JP1", "KOKYAKU")
    assert "KOKYAKU_SHUKKA_ZAIKO_NOMI" in [x["code"] for x in t["errors"]]


# ---------------------------------------------------------------------------
# 移行
# ---------------------------------------------------------------------------
async def test_upgrade_adds_kigen(db):
    """製造日・使用期限の無い版の DB に migrate.upgrade が列・表・制約・区分・アラート条件を足す（schema.sql と同じ定義）。
    前の版のロットの製造日は拠点の暦日での登録日、期限は入れない（DESIGN_NOTES 177）。"""
    from genpin.db import migrate
    cols = """SELECT table_name, column_name, data_type, is_nullable, column_default FROM information_schema.columns
               WHERE table_schema = 'public' AND ((table_name = 'm_hinmoku' AND column_name IN ('yuukou_nissuu', 'shukka_kensa_flg'))
                  OR (table_name = 't_lot' AND column_name IN ('seizou_bi', 'shiyou_kigen_bi')) OR table_name = 't_lot_kigen_rireki')
               ORDER BY table_name, column_name"""
    ck = """SELECT c.conname, pg_get_constraintdef(c.oid) AS d FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
             WHERE t.relname IN ('m_hinmoku', 't_lot_kigen_rireki') OR c.conname = 'ck_m_alert_rule_1' ORDER BY 1"""
    ix = "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 't_lot_kigen_rireki' ORDER BY 1"
    before = [await db.query(q) for q in (cols, ck, ix)]
    rules = await db.query("SELECT alert_rule_cd, taishou_kbn, jouken, tsuuchisaki FROM M_ALERT_RULE "
                           "WHERE taishou_kbn LIKE 'KIGEN%' ORDER BY 1")
    assert len(rules) == 2
    old = ", ".join(f"'{c}'" for c, _j, _e in codes.CODES["M_ALERT_RULE.TAISHOU_KBN"] if not c.startswith("KIGEN"))
    await db.exec_script(f"""DROP TABLE T_LOT_KIGEN_RIREKI;
        ALTER TABLE T_LOT DROP COLUMN SEIZOU_BI; ALTER TABLE T_LOT DROP COLUMN SHIYOU_KIGEN_BI;
        ALTER TABLE M_HINMOKU DROP COLUMN YUUKOU_NISSUU; ALTER TABLE M_HINMOKU DROP COLUMN SHUKKA_KENSA_FLG;
        ALTER TABLE M_HINMOKU RENAME CONSTRAINT CK_M_HINMOKU_4 TO CK_M_HINMOKU_3;
        DELETE FROM M_ALERT_RULE WHERE taishou_kbn IN ('KIGEN_GIRE', 'KIGEN_MAJIKA');
        ALTER TABLE M_ALERT_RULE DROP CONSTRAINT CK_M_ALERT_RULE_1;
        ALTER TABLE M_ALERT_RULE ADD CONSTRAINT CK_M_ALERT_RULE_1 CHECK (TAISHOU_KBN IN ({old}));
        DELETE FROM M_CODE WHERE code_shubetsu = 'M_ALERT_RULE.TAISHOU_KBN' AND code LIKE 'KIGEN%';""")
    done = await migrate.upgrade(db)
    assert {"ck_m_alert_rule_1:KIGEN_MAJIKA", "m_hinmoku.shukka_kensa_flg", "t_lot.seizou_bi",
            "t_lot_kigen_rireki.lot_kigen_rireki_id"} <= set(done)
    assert [await db.query(q) for q in (cols, ck, ix)] == before
    assert await db.query("SELECT alert_rule_cd, taishou_kbn, jouken, tsuuchisaki FROM M_ALERT_RULE "
                          "WHERE taishou_kbn LIKE 'KIGEN%' ORDER BY 1") == rules
    assert len(await db.query("SELECT 1 FROM M_CODE WHERE code_shubetsu = 'M_ALERT_RULE.TAISHOU_KBN' "
                              "AND code LIKE 'KIGEN%'")) == 2
    # 製造日：拠点の暦日での登録日（JST 8:00 の発行は UTC では前日）。期限は入れない。品目は期限なし・出荷前検査なし
    assert _hz((await lot(db, "JP1-0004821770"))["seizou_bi"]) == "2026-11-17"
    assert _hz((await lot(db, "TH1-0007100001"))["seizou_bi"]) == "2026-11-16"
    assert (await db.query("SELECT count(*) AS n FROM T_LOT WHERE shiyou_kigen_bi IS NOT NULL"))[0]["n"] == 0
    assert (await db.query("SELECT count(*) AS n FROM M_HINMOKU WHERE yuukou_nissuu IS NOT NULL OR shukka_kensa_flg <> 0"))[0]["n"] == 0
    assert await migrate.upgrade(db) == []
    assert await db.query("SELECT 1 FROM pg_trigger WHERE tgname = 'tr_kansa_t_lot_kigen_rireki'")
