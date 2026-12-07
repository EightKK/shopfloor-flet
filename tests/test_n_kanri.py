"""(n) 共通：権限、監査ログ（トリガー）、拠点カレンダー、連携（作成・送信・失敗・再送）、アラート。"""
import json

from genpin.db.base import set_clock
from genpin.services import genpinhyo, hoshu, idou, kanri, kengen, souko
from conftest import jst


async def test_kengen(db):
    t = await kengen.riyousha_kengen(db, "takahashi")
    assert t["roles"] == ["OPERATOR"] and t["kengen"] == {"KOUTEI_JISSEKI": "WRITE", "TRACE": "READ", "SEIZOU_SHIJI": "READ",
                                                         "SOUCHI": "READ",
                                                         "KANBAN": "READ"}
    assert kengen.kengen_ari(t, [("KOUTEI_JISSEKI", "WRITE")]) and kengen.kengen_ari(t, [("TRACE", "READ")])
    assert not kengen.kengen_ari(t, [("GENPINHYO", "WRITE")]) and kengen.kengen_ari(t, None)
    n = await kengen.riyousha_kengen(db, "nakamura")          # 作業者＋班長：強い方
    assert n["kengen"]["KOUTEI_JISSEKI"] == "APPROVE"
    assert t["role_mei"] == ["作業者"] and n["role_mei"] == ["班長", "作業者"]   # 上部バー・利用者切替に出す名前（ROLE_CD の順）
    assert kengen.kengen_ari(n, [("HORYUU", "WRITE"), ("KOUTEI_JISSEKI", "APPROVE")])
    a = await kengen.riyousha_kengen(db, "admin")
    assert a["zenken"] and kengen.kengen_ari(a, [("KANRI", "READ")])
    h = await kengen.kengen_hyou(db)
    assert h["hyou"]["QC:HORYUU"] == "APPROVE"
    assert "現品票発行の登録" in kengen.hitsuyou_mei([("GENPINHYO", "WRITE")])


async def test_kansa_log(db):
    before = len(await kanri.kansa_log_ichiran(db))
    item = (await db.query("SELECT hinmoku_id AS id FROM M_HINMOKU WHERE itm_cd = 'SEMI-2030'"))[0]["id"]
    bop = (await db.query("SELECT seihin_bop_id AS id FROM M_SEIHIN_BOP WHERE han = 2 AND joutai_kbn = 'APPROVED' "
                          "ORDER BY 1 LIMIT 1"))[0]["id"]
    r = await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=bop, hinmoku_id=item, suuryou=10, kyoten_cd="JP1")
    logs = await kanri.kansa_log_ichiran(db, taishou_table="T_LOT")
    assert logs[0]["sousa"] == "INSERT GENPINHYO.HAKKOU" and logs[0]["login_id"] == "nakamura"
    assert logs[0]["taishou_id"] == r["lot"]["lot_id"] and json.loads(logs[0]["henkou_naiyou"])["genpinhyo_no"] == r["genpinhyo_no"]
    k = await hoshu.hoshu_hozon(db, "admin", "M_KOUTEI", {"houjin_id": 1, "koutei_cd": "K1", "koutei_mei": "a", "koutei_kbn": "PROC"})
    await hoshu.hoshu_hozon(db, "admin", "M_KOUTEI", {"koutei_mei": "b"}, k["id"])
    await hoshu.hoshu_sakujo(db, "admin", "M_KOUTEI", k["id"])
    m = await kanri.kansa_log_ichiran(db, taishou_table="M_KOUTEI", login_id="admin")
    assert [x["sousa"].split()[0] for x in m[:3]] == ["DELETE", "UPDATE", "INSERT"]
    assert json.loads(m[1]["henkou_naiyou"]) == {"koutei_mei": ["a", "b"]}
    assert len(await kanri.kansa_log_ichiran(db, limit=5000)) > before


async def test_calendar(db):
    c = await kanri.calendar_tsuki(db, "JP1", 2026, 11)
    assert c["mitouroku_suu"] == 0 and c["kadoubi_suu"] == 21
    await kanri.calendar_settei(db, "admin", "JP1", "2026-11-23", 0)      # 祝日
    assert (await kanri.calendar_tsuki(db, "JP1", 2026, 11))["kadoubi_suu"] == 20
    j = await kanri.calendar_tsuki(db, "JP1", 2027, 1)
    assert j["mitouroku_suu"] == 31
    assert (await kanri.calendar_tsuki_sakusei(db, "admin", "JP1", 2027, 1))["tsuika"] == 31
    assert (await kanri.calendar_tsuki(db, "JP1", 2027, 1))["kadoubi_suu"] == 21


async def test_renkei(db):
    # サンプル：送るデータを作って送信済み。販売管理を止めていたので顧客出荷の分が失敗のまま。受信の例もある
    lst = await kanri.renkei_ichiran(db)
    seed_failed = lst["kensuu"].get("FAILED", 0)
    assert seed_failed >= 1 and lst["kensuu"].get("SENT", 0) >= 10 and len(lst["jushin"]) == 4
    assert all(x["atesaki_shubetsu"] == "SALES" for x in (await kanri.renkei_ichiran(db, joutai="FAILED"))["soushin"])
    al = {a["alert_rule_cd"]: a for a in await kanri.alert_hantei(db, "A")}
    assert al["AL-RENKEI"]["kensuu"] >= 1
    set_clock(jst(27, 15))
    await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                      gaibu_denpyou_no="SO-1", meisai=[{"genpinhyo_no": "JP1-0004821778", "suuryou": 40}])
    set_clock(jst(28, 12))
    r = await kanri.renkei_sakusei(db, "admin")
    assert r["sakusei"]["ACCOUNTING"] > 0 and r["sakusei"]["SALES"] == 1
    assert (await kanri.renkei_sakusei(db, "admin"))["sakusei"] == {"ACCOUNTING": 0, "SALES": 0, "PURCHASING": 0}
    kanri.renkei_teishi_settei("SALES", True)
    try:
        s = await kanri.renkei_soushin(db, "admin")
        assert s["failed"] == r["sakusei"]["SALES"] and s["sent"] > 0
        lst = await kanri.renkei_ichiran(db, joutai="FAILED")
        assert all(x["atesaki_shubetsu"] == "SALES" for x in lst["soushin"]) and lst["teishi"] == ["SALES"]
        al = {a["alert_rule_cd"]: a for a in await kanri.alert_hantei(db, "A")}
        assert al["AL-RENKEI"]["kensuu"] >= 2
    finally:
        kanri.renkei_teishi_settei("SALES", False)
    s2 = await kanri.renkei_soushin(db, "admin", saisou=True)
    assert s2 == {"sent": r["sakusei"]["SALES"] + seed_failed, "failed": 0}
    x = (await kanri.renkei_ichiran(db, atesaki="SALES"))["soushin"][0]
    assert x["joutai_kbn"] == "SENT" and x["saisou_kaisuu"] == 1 and json.loads(x["naiyou"])["meisai"]


async def test_alert(db):
    set_clock(jst(28, 12))
    al = {a["taishou_kbn"]: a for a in await kanri.alert_hantei(db, "A")}
    assert al["LONG_HOLD"]["kensuu"] >= 1 and any("JP1-0004790470" in i for i in al["LONG_HOLD"]["items"])
    assert al["STAGNATION"]["kensuu"] >= 1 and al["STAGNATION"]["tsuuchisaki"] == "leader-jp1"
    t = await souko.tanaoroshi_kaishi(db, "ito", "JP2")
    m = t["meisai"][0]
    await souko.jitsudana_nyuuryoku(db, "ito", t["tanaoroshi_no"], m["genpinhyo_no"], 0)
    al = {a["alert_rule_cd"]: a for a in await kanri.alert_hantei(db, "A")}
    assert al["AL-TANA"]["kensuu"] == 1 and "JP1-0004790250" in al["AL-TANA"]["items"][0]   # サンプルの JP1 の棚卸
    await souko.tanaoroshi_kakutei(db, "ito", t["tanaoroshi_no"])
    al = {a["alert_rule_cd"]: a for a in await kanri.alert_hantei(db, "A")}
    assert al["AL-TANA"]["kensuu"] == 2 and any(m["genpinhyo_no"] in i for i in al["AL-TANA"]["items"])


def test_i18n():
    from genpin.schema import codes
    from genpin.ui import i18n
    try:
        i18n.set_lang("en")
        assert i18n.tr("開始") == "Start" and i18n.tr(" 保留中") == " On hold" and i18n.tr("未知の文言") == "未知の文言"
        assert codes.label("BUTSURI_JOUTAI_KBN", "STOCK") == "In stock"
    finally:
        i18n.set_lang("ja")
    assert i18n.tr("開始") == "開始" and codes.label("BUTSURI_JOUTAI_KBN", "STOCK") == "在庫"


async def test_renkei_kaikei_wa_kyoten_no_hi(db):
    """会計連携の日は拠点のタイムゾーンの暦日（DESIGN_NOTES 96）。JST 8:59 の出荷は UTC では前日だが、その日に入る。"""
    set_clock(jst(28, 8, 59))
    await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                      gaibu_denpyou_no="SO-2", meisai=[{"genpinhyo_no": "JP1-0004821778", "suuryou": 10}])
    set_clock(jst(29, 0, 30))      # UTC では 28日 15:30。拠点では 29日
    try:
        await kanri.renkei_sakusei(db, "admin")
    finally:
        set_clock(None)
    msgs = {r["message_id"]: json.loads(r["naiyou"]) for r in await db.query(
        "SELECT message_id, naiyou FROM T_RENKEI_SOUSHIN WHERE atesaki_shubetsu = 'ACCOUNTING' AND sakujo_flg = 0")}
    hi = msgs["ACC-JP1-20261128"]
    assert hi["hi"] == "2026-11-28"
    assert {"kbn": "SHIP", "suuryou": "-10"}.items() <= next(r for r in hi["ukeharai"] if r["kbn"] == "SHIP").items()
    assert "ACC-JP1-20261129" not in msgs          # 拠点の今日はまだ送らない
    assert not any(r["kbn"] == "SHIP" and r["suuryou"] == "-10" for r in msgs.get("ACC-JP1-20261127", {}).get("ukeharai", []))
