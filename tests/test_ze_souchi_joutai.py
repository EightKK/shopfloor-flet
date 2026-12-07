"""(ze) 設備：装置の状態の変更と履歴（閉じて足す・今の行は1つ）、理由の要否、作業中の工程実績の中断、工程実績の中断（装置異常）
→ 停止 → 再開で稼働に戻す、一覧・履歴・期間の集計、マスタ保守の経路、アラート、移行（DESIGN_NOTES 178〜185）。"""
import pytest

from genpin.db.base import DatabaseError, insert, set_clock
from genpin.schema import codes
from genpin.services import hoshu, kanri, kengen, koutei_jisseki as kj, souchi
from genpin.services.errors import GyoumuError
from conftest import jst

SAGYOU_CHUU = "JP1-0004821797"   # サンプルで CL-120-02 を使って作業中（11/27 7:00 着手）


async def _sid(db, cd):
    return (await db.query("SELECT souchi_id FROM M_SOUCHI WHERE souchi_cd = $1 AND sakujo_flg = 0", [cd]))[0]["souchi_id"]


async def _rows(db, cd):
    return await db.query("""SELECT r.kadou_joutai_kbn, r.kaishi_nichiji, r.shuuryou_nichiji, r.teishi_riyuu_kbn, r.koutei_jisseki_id,
                                    r.bikou FROM T_SOUCHI_JOUTAI_RIREKI r JOIN M_SOUCHI s ON s.souchi_id = r.souchi_id
                              WHERE s.souchi_cd = $1 AND r.sakujo_flg = 0 ORDER BY r.kaishi_nichiji, r.souchi_joutai_rireki_id""",
                          [cd])


async def _joutai(db, cd):
    return (await db.query("SELECT kadou_joutai_kbn FROM M_SOUCHI WHERE souchi_cd = $1", [cd]))[0]["kadou_joutai_kbn"]


async def _jid(db, no=SAGYOU_CHUU):
    return (await db.query("""SELECT j.koutei_jisseki_id FROM T_KOUTEI_JISSEKI j JOIN T_LOT l ON l.lot_id = j.lot_id
                               WHERE l.genpinhyo_no = $1 AND j.joutai_kbn IN ('STARTED','PAUSED')""", [no]))[0]["koutei_jisseki_id"]


async def _ichi(db, cd, kyoten="JP1"):
    return (await souchi.souchi_ichiran(db, kyoten_cd=kyoten, souchi_cd=cd))[0]


async def _kakunin_renzoku(db):
    """全装置で、今の行は1つで M_SOUCHI の状態と同じ、閉じた行の終了＝次の行の開始。"""
    for s in await db.query("SELECT souchi_cd, kadou_joutai_kbn FROM M_SOUCHI WHERE sakujo_flg = 0"):
        rows = await _rows(db, s["souchi_cd"])
        assert [r["shuuryou_nichiji"] is None for r in rows].count(True) == 1
        assert rows[-1]["shuuryou_nichiji"] is None and rows[-1]["kadou_joutai_kbn"] == s["kadou_joutai_kbn"]
        for a, b in zip(rows, rows[1:]):
            assert a["shuuryou_nichiji"] == b["kaishi_nichiji"]


# ---------------------------------------------------------------------------
# 状態の変更と履歴
# ---------------------------------------------------------------------------
async def test_henkou_to_rireki_no_renzoku(db):
    """変えると今の行を閉じて新しい行を足す。停止・保全中は理由が必須、同じ状態は断る、稼働・廃止の理由は持たない。"""
    await _kakunin_renzoku(db)
    set_clock(jst(28, 9))
    r = await souchi.joutai_henkou(db, "nakamura", "JP1", "PL-300-07", "STOP", "KOSHOU", "  ポンプの異音 ")
    assert r["chuudan"] == [] and r["souchi"]["kadou_joutai_kbn"] == "STOP" and r["souchi"]["teishi_riyuu_kbn"] == "KOSHOU"
    assert r["souchi"]["bikou"] == "ポンプの異音" and r["souchi"]["keika_fun"] == 0
    assert await _joutai(db, "PL-300-07") == "STOP"
    for kbn, riyuu, code in [("STOP", "KOSHOU", "SOUCHI_JOUTAI_ONAJI"), ("MAINT", None, "SOUCHI_RIYUU_HITSUYOU"),
                             ("MAINT", "XXX", "SOUCHI_RIYUU_HITSUYOU"), ("BROKEN", None, "SOUCHI_JOUTAI_FUSEI")]:
        with pytest.raises(GyoumuError) as e:
            await souchi.joutai_henkou(db, "nakamura", "JP1", "PL-300-07", kbn, riyuu)
        assert e.value.code == code
    with pytest.raises(GyoumuError) as e:
        await souchi.joutai_henkou(db, "nakamura", "JP1", "XX-1", "RUN")
    assert e.value.code == "SOUCHI_NASHI"
    set_clock(jst(28, 9, 30))
    r = await souchi.joutai_henkou(db, "nakamura", "JP1", "PL-300-07", "RUN", "KOSHOU")   # 稼働の理由は捨てる
    assert r["souchi"]["teishi_riyuu_kbn"] is None
    h = await souchi.souchi_rireki(db, "JP1", "PL-300-07")
    assert [(x["kadou_joutai_kbn"], x["teishi_riyuu_kbn"], x["jikan_fun"]) for x in h["rireki"][:3]] == [
        ("RUN", None, 0), ("STOP", "KOSHOU", 30), ("RUN", None, 24 * 60 + 19 * 60 + 20)]   # 11/26 13:40 → 11/28 9:00
    assert h["rireki"][1]["shuuryou_nichiji"] == h["rireki"][0]["kaishi_nichiji"]
    await _kakunin_renzoku(db)
    # 今の行（終了日時が空）は装置ごとに1つ（部分一意索引）
    with pytest.raises(DatabaseError) as de:
        await insert(db, "T_SOUCHI_JOUTAI_RIREKI", {"houjin_id": 1, "souchi_id": await _sid(db, "PL-300-07"),
                                                    "kadou_joutai_kbn": "RUN", "kaishi_nichiji": jst(28, 10)}, "admin", "TEST")
    assert de.value.is_unique_violation
    with pytest.raises(DatabaseError):                                   # 理由は停止・保全中の行だけ
        await insert(db, "T_SOUCHI_JOUTAI_RIREKI", {"houjin_id": 1, "souchi_id": await _sid(db, "PL-300-07"),
                                                    "kadou_joutai_kbn": "RUN", "kaishi_nichiji": jst(28, 10),
                                                    "shuuryou_nichiji": jst(28, 11), "teishi_riyuu_kbn": "KOSHOU"},
                     "admin", "TEST")


async def test_teishi_de_sagyou_wo_chuudan(db):
    """作業中の装置を止めると工程実績を中断にする（理由は停止理由から）。稼働に戻すまで再開できない。"""
    set_clock(jst(28, 9))
    jid = await _jid(db)
    r = await souchi.joutai_henkou(db, "nakamura", "JP1", "CL-120-02", "STOP", "ZAIRYOU_MACHI")
    no = (await db.query("SELECT koutei_jisseki_no FROM T_KOUTEI_JISSEKI WHERE koutei_jisseki_id = $1", [jid]))[0]
    assert r["chuudan"] == [no["koutei_jisseki_no"]]
    j = await kj.jisseki_shousai(db, jid)
    assert j["joutai_kbn"] == "PAUSED"
    k = await db.query("SELECT shuuryou_nichiji, chuudan_riyuu_cd FROM T_KOUTEI_JISSEKI_KUKAN WHERE koutei_jisseki_id = $1 "
                       "ORDER BY kaishi_nichiji", [jid])
    assert k[-1]["chuudan_riyuu_cd"] == "BUZAI_MACHI" and k[-1]["shuuryou_nichiji"] is not None
    assert (await _ichi(db, "CL-120-02"))["shiyou_chuu"][0]["joutai_kbn"] == "PAUSED"
    with pytest.raises(GyoumuError) as e:
        await kj.saikai(db, "nakamura", jid)
    assert e.value.code == "SOUCHI_KADOU_FUKA" and "停止" in e.value.message
    set_clock(jst(28, 9, 20))
    await souchi.joutai_henkou(db, "nakamura", "JP1", "CL-120-02", "RUN")
    r = await kj.saikai(db, "nakamura", jid)
    assert r["joutai_kbn"] == "STARTED" and r["souchi_fukki"] == []


async def test_chuudan_souchi_ijou_de_teishi_saikai_de_fukki(db):
    """中断（装置異常）で使っている装置を故障で止め、履歴に工程実績を結ぶ。再開でその停止のままなら稼働に戻す。
    ほかの理由の中断は装置を変えない。"""
    jid = await _jid(db)
    set_clock(jst(28, 9))
    r = await kj.chuudan(db, "nakamura", jid, "KYUUKEI")
    assert r["souchi_teishi"] == [] and await _joutai(db, "CL-120-02") == "RUN"
    set_clock(jst(28, 9, 10))
    r = await kj.saikai(db, "nakamura", jid)
    assert r["souchi_fukki"] == []
    set_clock(jst(28, 10))
    r = await kj.chuudan(db, "nakamura", jid, "SOUCHI_IJOU")
    assert r["souchi_teishi"] == ["CL-120-02"] and r["souchi"][0]["kadou_joutai_kbn"] == "STOP"
    last = (await _rows(db, "CL-120-02"))[-1]
    assert (last["kadou_joutai_kbn"], last["teishi_riyuu_kbn"], last["koutei_jisseki_id"]) == ("STOP", "KOSHOU", jid)
    i = await _ichi(db, "CL-120-02")
    assert i["teishi_koutei_jisseki_no"] == r["koutei_jisseki_no"]
    assert i["shiyou_chuu"] == [{"koutei_jisseki_no": r["koutei_jisseki_no"], "genpinhyo_no": SAGYOU_CHUU, "joutai_kbn": "PAUSED"}]
    # 止まっている間は、同じ装置で新しく着手できない
    with pytest.raises(GyoumuError) as e:
        await kj.souchi_scan(db, "JP1-0004821814", "CL-120-02", "JP1")
    assert e.value.code == "SOUCHI_KADOU_FUKA"
    set_clock(jst(28, 10, 45))
    r = await kj.saikai(db, "nakamura", jid)
    assert r["souchi_fukki"] == ["CL-120-02"] and r["joutai_kbn"] == "STARTED" and r["souchi"][0]["kadou_joutai_kbn"] == "RUN"
    rows = await _rows(db, "CL-120-02")
    assert [(x["kadou_joutai_kbn"], x["koutei_jisseki_id"]) for x in rows[-2:]] == [("STOP", jid), ("RUN", jid)]
    await _kakunin_renzoku(db)
    s = await souchi.shuukei(db, kaishi=jst(28, 0), shuuryou=jst(28, 11), kyoten_cd="JP1", souchi_cd="CL-120-02")
    x = s["souchi"][0]
    assert (x["teishi_fun"], x["teishi_kaisuu"], x["heikin_fukkyuu_fun"]) == (45, 1, 45)
    assert x["riyuu"] == [{"joutai_kbn": "STOP", "teishi_riyuu_kbn": "KOSHOU", "fun": 45, "kaisuu": 1}]
    # 作業区間：0:00〜9:00、9:10〜10:00（11/27 7:00 着手の作業。区間は期間で切る。今＝10:45 からの区間は今で切れて 0）
    assert x["jissagyou_fun"] == 9 * 60 + 50 and s["shuuryou"].startswith("2026-11-28T01:45")


async def test_betsu_no_joutai_nara_saikai_dekinai(db):
    """中断で止めた後に別の状態（保全中）にされたら、再開は SOUCHI_KADOU_FUKA で止め、装置は変えない。保全から稼働に戻せば再開できる。"""
    jid = await _jid(db)
    set_clock(jst(28, 10))
    await kj.chuudan(db, "nakamura", jid, "SOUCHI_IJOU")
    set_clock(jst(28, 10, 30))
    await souchi.joutai_henkou(db, "nakamura", "JP1", "CL-120-02", "MAINT", "TEIKI_HOZEN", "修理")
    with pytest.raises(GyoumuError) as e:
        await kj.saikai(db, "nakamura", jid)
    assert e.value.code == "SOUCHI_KADOU_FUKA" and "保全中" in e.value.message
    assert await _joutai(db, "CL-120-02") == "MAINT"
    # 停止のままでも、別の工程実績の中断で止めた停止なら戻さない
    set_clock(jst(28, 11))
    await souchi.joutai_henkou(db, "nakamura", "JP1", "CL-120-02", "STOP", "KOSHOU")
    with pytest.raises(GyoumuError):
        await kj.saikai(db, "nakamura", jid)
    set_clock(jst(28, 12))
    await souchi.joutai_henkou(db, "nakamura", "JP1", "CL-120-02", "RUN")
    assert (await kj.saikai(db, "nakamura", jid))["souchi_fukki"] == []
    await _kakunin_renzoku(db)


async def test_torikeshi_to_kanryou_wa_teishi_wo_nokosu(db):
    """中断（装置異常）のまま着手を取り消しても装置の停止は残す（故障は実際に起きた）。設備の画面で稼働に戻す。"""
    jid = await _jid(db)
    set_clock(jst(28, 10))
    await kj.chuudan(db, "nakamura", jid, "SOUCHI_IJOU")
    set_clock(jst(28, 10, 5))
    await kj.chakushu_torikeshi(db, "nakamura", jid)
    i = await _ichi(db, "CL-120-02")
    assert i["kadou_joutai_kbn"] == "STOP" and i["shiyou_chuu"] == [] and i["teishi_koutei_jisseki_no"]
    set_clock(jst(28, 11))
    r = await souchi.joutai_henkou(db, "nakamura", "JP1", "CL-120-02", "RUN", bikou="センサー交換")
    assert r["souchi"]["kadou_joutai_kbn"] == "RUN" and r["souchi"]["teishi_koutei_jisseki_no"] is None
    await _kakunin_renzoku(db)


# ---------------------------------------------------------------------------
# 一覧・履歴・集計
# ---------------------------------------------------------------------------
async def test_ichiran_to_rireki(db):
    """サンプル：膜厚計は 11/27 8:10 から故障で停止、めっき槽 PL-300-08 は保全中、成形機2号は作業中。履歴は新しい順。"""
    set_clock(jst(27, 10, 10))
    rows = await souchi.souchi_ichiran(db, houjin_cd="A")
    by = {r["souchi_cd"]: r for r in rows}
    assert [r["souchi_cd"] for r in rows] == ["CL-120-01", "CL-120-02", "PL-300-07", "PL-300-08", "MT-10-01"]
    mt = by["MT-10-01"]
    assert (mt["kadou_joutai_kbn"], mt["teishi_riyuu_kbn"], mt["keika_fun"]) == ("STOP", "KOSHOU", 120)
    assert by["PL-300-08"]["kadou_joutai_kbn"] == "MAINT" and by["PL-300-08"]["teishi_riyuu_kbn"] == "TEIKI_HOZEN"
    assert by["CL-120-02"]["shiyou_chuu"][0]["genpinhyo_no"] == SAGYOU_CHUU
    assert [r["souchi_cd"] for r in await souchi.souchi_ichiran(db, kyoten_cd="TH1")] == ["AS-50-01"]
    h = await souchi.souchi_rireki(db, "JP1", "CL-120-01")
    assert [(x["kadou_joutai_kbn"], x["teishi_riyuu_kbn"]) for x in h["rireki"]] == [
        ("RUN", None), ("MAINT", "TEIKI_HOZEN"), ("RUN", None), ("STOP", "KOSHOU"), ("RUN", None)]
    assert [x["jikan_fun"] for x in h["rireki"][1:4]] == [90, 2 * 24 * 60 + 15, 45]
    assert h["rireki"][3]["bikou"] == "金型の温度が上がらない（ヒーターの断線）" and h["rireki"][-1]["tourokusha"] == "SEED"
    await _kakunin_renzoku(db)


async def test_shuukei_no_kenzan(db):
    """期間の集計：停止・保全の時間（期間で切る）、回数（期間に始まったもの）、平均復旧時間、理由別、実作業、暦時間の割合。"""
    set_clock(jst(28, 8, 10))
    s = await souchi.shuukei(db, kaishi=jst(18, 0), shuuryou=jst(26, 0), houjin_cd="A")
    assert s["kikan_fun"] == 8 * 24 * 60
    x = {r["souchi_cd"]: r for r in s["souchi"]}["CL-120-01"]
    assert (x["teishi_fun"], x["hozen_fun"], x["teishi_kaisuu"], x["hozen_kaisuu"], x["heikin_fukkyuu_fun"]) == (45, 90, 1, 1, 45)
    assert x["riyuu"] == [{"joutai_kbn": "MAINT", "teishi_riyuu_kbn": "TEIKI_HOZEN", "fun": 90, "kaisuu": 1},
                          {"joutai_kbn": "STOP", "teishi_riyuu_kbn": "KOSHOU", "fun": 45, "kaisuu": 1}]
    assert x["jissagyou_fun"] == 60 + 120 + 120                 # 11/20 13-14・11/23 9-11・11/24 9-11（11/17 と 11/26 は外）
    assert x["kiroku_fun"] == 8 * 24 * 60
    assert str(x["koyomi_hiteishi_ritsu"]) == "98.8"             # 1 − 135 ÷ 11520
    # 期間の途中から：停止の途中から数え、回数・平均復旧時間には入れない
    s = await souchi.shuukei(db, kaishi=jst(18, 15, 30), shuuryou=jst(18, 16), kyoten_cd="JP1", souchi_cd="CL-120-01")
    x = s["souchi"][0]
    assert (x["teishi_fun"], x["teishi_kaisuu"], x["heikin_fukkyuu_fun"], x["riyuu"][0]["kaisuu"]) == (15, 0, None, 0)
    # 今も続く停止：今で切る（終了の省略・未来は今まで）。復旧していないので平均復旧時間は無い
    s = await souchi.shuukei(db, kaishi=jst(27, 0), shuuryou=jst(30, 0), kyoten_cd="JP2")
    x = s["souchi"][0]
    assert s["kikan_fun"] == 32 * 60 + 10 and x["souchi_cd"] == "MT-10-01"
    assert (x["teishi_fun"], x["teishi_kaisuu"], x["heikin_fukkyuu_fun"]) == (24 * 60, 1, None)
    assert str(x["koyomi_hiteishi_ritsu"]) == "25.4"             # 1 − 1440 ÷ 1930
    # 記録の始まり（11/1 8:00）より前は分母に入れない
    s = await souchi.shuukei(db, kaishi=jst(1, 0), shuuryou=jst(2, 0), kyoten_cd="JP1", souchi_cd="CL-120-02")
    assert s["souchi"][0]["kiroku_fun"] == 16 * 60 and str(s["souchi"][0]["koyomi_hiteishi_ritsu"]) == "100.0"
    with pytest.raises(GyoumuError) as e:
        await souchi.shuukei(db, kaishi=jst(26, 0), shuuryou=jst(25, 0))
    assert e.value.code == "SOUCHI_KIKAN_FUSEI"


# ---------------------------------------------------------------------------
# マスタ保守・権限・アラート・移行
# ---------------------------------------------------------------------------
async def test_master_hoshu_no_keiro(db):
    """マスタ保守は稼働状態を変えられない（同じ値なら他の列は直せる）。登録すると最初の行を作り、削除は履歴ごと消す。"""
    sid = await _sid(db, "PL-300-07")
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "admin", "M_SOUCHI", {"kadou_joutai_kbn": "STOP"}, sid)
    assert e.value.code == "SOUCHI_JOUTAI_HOSHU_FUKA" and "設備の画面" in e.value.message
    r = await hoshu.hoshu_hozon(db, "admin", "M_SOUCHI", {"kadou_joutai_kbn": "RUN", "souchi_mei": "めっき槽7号"}, sid)
    assert r["souchi_mei"] == "めっき槽7号" and r["kadou_joutai_kbn"] == "RUN"
    src = await hoshu.hoshu_ichigyou(db, "M_SOUCHI", sid)
    set_clock(jst(28, 9))
    new = await hoshu.hoshu_hozon(db, "admin", "M_SOUCHI", {
        "houjin_id": src["houjin_id"], "souchi_katashiki_id": src["souchi_katashiki_id"], "kyoten_id": src["kyoten_id"],
        "sagyouku_id": src["sagyouku_id"], "souchi_cd": "PL-300-09", "kadou_joutai_kbn": "MAINT", "souchi_mei": "めっき槽9号"})
    rows = await _rows(db, "PL-300-09")
    assert [(x["kadou_joutai_kbn"], x["teishi_riyuu_kbn"], x["shuuryou_nichiji"]) for x in rows] == [("MAINT", None, None)]
    await souchi.joutai_henkou(db, "nakamura", "JP1", "PL-300-09", "RUN")
    await hoshu.hoshu_sakujo(db, "admin", "M_SOUCHI", new["id"])
    assert await _rows(db, "PL-300-09") == []
    # 取込：今の行の書き出しをそのまま取り込める。状態を変えた行は断る（1行でも失敗したら全部戻す）
    from genpin.services import torikomi
    name, data = await hoshu.template_csv(db, "M_SOUCHI")
    header, body = torikomi.read_table(name, data)
    cols = [c["col"] for c in hoshu.hoshu_meta("M_SOUCHI")["columns"]]
    assert (await hoshu.torikomi(db, "admin", "M_SOUCHI", header, body))["koushin"] == len(body)
    i = cols.index("kadou_joutai_kbn")
    body[0][i] = "停止" if body[0][i] != "STOP" else "稼働"
    with pytest.raises(GyoumuError) as e:
        await hoshu.torikomi(db, "admin", "M_SOUCHI", header, body)
    assert e.value.code == "HOSHU_TORIKOMI_ERR" and "設備の画面" in e.value.detail["errors"][0]
    await _kakunin_renzoku(db)


async def test_kengen(db):
    """機能 SOUCHI：班長は登録、作業者・品質は参照（DESIGN_NOTES 182）。"""
    t = await kengen.riyousha_kengen(db, "takahashi")
    assert t["kengen"]["SOUCHI"] == "READ" and kengen.kengen_ari(t, kengen.SOUCHI_SANSHOU)
    assert not kengen.kengen_ari(t, kengen.SOUCHI_HENKOU)
    n = await kengen.riyousha_kengen(db, "nakamura")
    assert kengen.kengen_ari(n, kengen.SOUCHI_HENKOU)
    assert (await kengen.riyousha_kengen(db, "yamada"))["kengen"]["SOUCHI"] == "READ"
    assert not kengen.kengen_ari(await kengen.riyousha_kengen(db, "ito"), kengen.SOUCHI_SANSHOU)


async def test_alert_souchi_teishi(db):
    """アラート「装置の長い停止」：停止（保全中は除く）が条件の時間（2時間）を超えて続いている装置。"""
    async def items():
        a = [x for x in await kanri.alert_hantei(db, "A") if x["taishou_kbn"] == "SOUCHI_TEISHI"]
        assert len(a) == 1 and a[0]["alert_rule_cd"] == "AL-SOUCHI"
        return a[0]["items"]
    set_clock(jst(27, 10))
    assert await items() == []                                  # 1時間50分
    set_clock(jst(27, 10, 20))
    assert await items() == ["JP2 MT-10-01　膜厚計　故障　2時間10分停止"]
    set_clock(jst(27, 10, 30))
    await souchi.joutai_henkou(db, "nakamura", "JP2", "MT-10-01", "MAINT", "TEIKI_HOZEN")
    assert await items() == []


async def test_upgrade_adds_souchi_joutai_rireki(db):
    """装置状態履歴の無い版の DB に migrate.upgrade が表・区分・制約・権限・アラート条件と、装置ごとの最初の行（開始＝移行の時刻）を足す。"""
    from genpin.db import migrate
    cols = """SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns
               WHERE table_schema = 'public' AND table_name = 't_souchi_joutai_rireki' ORDER BY column_name"""
    ck = """SELECT c.conname, pg_get_constraintdef(c.oid) AS d FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
             WHERE t.relname = 't_souchi_joutai_rireki' OR c.conname = 'ck_m_alert_rule_1' ORDER BY 1"""
    ix = "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 't_souchi_joutai_rireki' ORDER BY 1"
    before = [await db.query(q) for q in (cols, ck, ix)]
    old = ", ".join(f"'{c}'" for c, _j, _e in codes.CODES["M_ALERT_RULE.TAISHOU_KBN"] if c != "SOUCHI_TEISHI")
    await db.exec_script(f"""DROP TABLE T_SOUCHI_JOUTAI_RIREKI;
        DELETE FROM M_ALERT_RULE WHERE taishou_kbn = 'SOUCHI_TEISHI';
        DELETE FROM M_ROLE_KENGEN WHERE kinou_cd = 'SOUCHI';
        ALTER TABLE M_ALERT_RULE DROP CONSTRAINT CK_M_ALERT_RULE_1;
        ALTER TABLE M_ALERT_RULE ADD CONSTRAINT CK_M_ALERT_RULE_1 CHECK (TAISHOU_KBN IN ({old}));
        DELETE FROM M_CODE WHERE code_shubetsu IN ('TEISHI_RIYUU_KBN') OR code = 'SOUCHI_TEISHI';""")
    set_clock(jst(29, 9))
    done = await migrate.upgrade(db)
    assert {"ck_m_alert_rule_1:SOUCHI_TEISHI", "t_souchi_joutai_rireki.souchi_joutai_rireki_id"} <= set(done)
    assert [await db.query(q) for q in (cols, ck, ix)] == before
    rows = await db.query("""SELECT s.souchi_cd, r.kadou_joutai_kbn, r.kaishi_nichiji, r.shuuryou_nichiji, r.teishi_riyuu_kbn
                               FROM T_SOUCHI_JOUTAI_RIREKI r JOIN M_SOUCHI s ON s.souchi_id = r.souchi_id ORDER BY s.souchi_cd""")
    assert len(rows) == 6 and {r["kaishi_nichiji"][:16] for r in rows} == {"2026-11-29T00:00"}
    assert {r["souchi_cd"]: r["kadou_joutai_kbn"] for r in rows}["MT-10-01"] == "STOP"
    assert all(r["shuuryou_nichiji"] is None and r["teishi_riyuu_kbn"] is None for r in rows)
    await _kakunin_renzoku(db)
    assert len(await db.query("SELECT 1 FROM M_ROLE_KENGEN WHERE kinou_cd = 'SOUCHI' AND sakujo_flg = 0")) == 3
    assert len(await db.query("SELECT 1 FROM M_ALERT_RULE WHERE taishou_kbn = 'SOUCHI_TEISHI'")) == 1
    assert len(await db.query("SELECT 1 FROM M_CODE WHERE code_shubetsu = 'TEISHI_RIYUU_KBN'")) == 6
    assert await migrate.upgrade(db) == []
    assert await db.query("SELECT 1 FROM pg_trigger WHERE tgname = 'tr_kansa_t_souchi_joutai_rireki'")
    # 移行の行（理由なし）からでも状態を変えられる
    set_clock(jst(29, 10))
    r = await souchi.joutai_henkou(db, "nakamura", "JP2", "MT-10-01", "RUN")
    assert r["souchi"]["kadou_joutai_kbn"] == "RUN"


@pytest.mark.parametrize("theme", ["standard", "smarthr", "fiori", "smartcraft"])
async def test_gamen(db, theme):
    """設備の画面：一覧（停止の件数）→ 装置を選ぶ → 期間の切替 → 状態の変更のダイアログ。どのテーマでも例外・エラー通知なし。"""
    pytest.importorskip("flet")
    from test_ui_screens import FakePage, _texts
    from genpin.ui import theme as T
    from genpin.ui.context import AppContext
    from genpin.ui.screens import souchi as gamen

    ctx = AppContext(FakePage())
    ctx.db = db
    await ctx.set_user("nakamura", "PL1")
    tsuuchi = []
    ctx.notify = lambda m, kind="ok", **k: tsuuchi.append((m, kind))
    set_clock(jst(29, 9))
    try:
        T.apply(theme)
        s = gamen.Souchi(ctx, {})
        await s.load()
        s.draw()
        t = _texts(s.root)
        assert "CL-120-01" in t and "PL-300-08" in t and s.kyoten == "JP1"
        await s.open("JP1/PL-300-08")
        t = _texts(s.root)
        assert s.d["souchi"]["kadou_joutai_kbn"] == "MAINT" and "定期保全" in " ".join(t)
        await s.set_kikan(2)
        assert s.kikan == "30D" and s.sk["hozen_fun"] > 0
        s.henkou_dialog("STOP")
        await s.back()
        assert s.d is None and not tsuuchi, tsuuchi
    finally:
        T.apply("standard")
