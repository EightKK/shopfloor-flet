"""照会をまとめた版（sagyou_list・lot_ichiran・tairyuu_ichiran・zaiko_lot_meisai）が、1ロットずつ照会していた
もとの版と同じ結果を返すこと。もとの版はこのファイルの ref_* に写してある（比較の基準）。

時刻は数か所に固定する（非稼働日を数える場合＝2日以上空く場合も含める）。
"""
from datetime import datetime, timedelta, timezone

import pytest

from genpin.db.base import fixed_clock, parse_ts, to_local, utcnow, D
from genpin.services import kanban, koutei_jisseki as kj, zaiko
from genpin.services._common import LOT_SELECT, get_kyoten, kyoten_kyou, step_info
from conftest import jst

JST = timezone(timedelta(hours=9))
CLOCKS = [jst(27, 9), jst(28, 15, 30), datetime(2026, 12, 21, 8, 0, tzinfo=JST), datetime(2027, 1, 12, 10, 0, tzinfo=JST)]


# ---- もとの版（1ロットずつ照会） ----
async def ref_hikadoubi(db, kyoten_id, start, end, tz):
    d0 = to_local(start, tz).date()
    d1 = to_local(end, tz).date()
    if (d1 - d0).days < 2:
        return 0
    r = await db.query("SELECT count(*) AS n FROM M_KYOTEN_CALENDAR WHERE kyoten_id = $1 AND hizuke > $2::date "
                       "AND hizuke < $3::date AND kadoubi_flg = 0 AND sakujo_flg = 0",
                       [kyoten_id, d0.isoformat(), d1.isoformat()])
    return int(r[0]["n"])


async def ref_tairyuu_info(db, lot, si, now):
    rows = await db.query("SELECT bop_shiyou_kasho_id, koutei_group_step_id, jishou_kbn, hassei_nichiji FROM T_LOT_KOUTEI_RIREKI "
                          "WHERE lot_id = $1 AND sakujo_flg = 0 ORDER BY hassei_nichiji DESC, lot_koutei_rireki_id DESC",
                          [lot["lot_id"]])
    machi = entry = None
    for r in rows:
        if machi is None and r["koutei_group_step_id"] == lot["genzai_koutei_group_step_id"] and r["jishou_kbn"] in (
                "ARRIVE", "RETURN", "REWORK", "CANCEL"):
            machi = parse_ts(r["hassei_nichiji"])
        if r["bop_shiyou_kasho_id"] == lot["genzai_bop_shiyou_kasho_id"]:
            entry = parse_ts(r["hassei_nichiji"])
        else:
            break
    machi = machi or parse_ts(lot["touroku_nichiji"])
    entry = entry or machi
    lt = si.get("hyoujun_lt")
    tz = (await get_kyoten(db, kyoten_id=lot["shozai_kyoten_id"]))["timezone"]
    off = await ref_hikadoubi(db, lot["shozai_kyoten_id"], entry, now, tz)
    from decimal import Decimal
    keika = Decimal(int((now - entry).total_seconds())) / Decimal(86400) - off
    if keika < 0:
        keika = Decimal(0)
    return {"machi_fun": int((now - machi).total_seconds() // 60), "keika_nissuu": keika.quantize(Decimal("0.01")),
            "hyoujun_lt": lt, "chouka": lt is not None and keika > D(lt)}


async def ref_sagyou_list(db, kyoten_cd, koutei_cds=None):
    k = await get_kyoten(db, kyoten_cd)
    lots = await db.query(LOT_SELECT + " AND l.shozai_kyoten_id = $1 AND l.butsuri_joutai_kbn = 'WIP' "
                                       "AND l.genzai_koutei_group_step_id IS NOT NULL ORDER BY l.genpinhyo_no",
                          [k["kyoten_id"]])
    now = utcnow()
    kire = await kanban.kire_bop_ids(db, k["kyoten_id"], kyoten_kyou(k["timezone"]))   # かんばんの在庫切れ（DESIGN_NOTES 194。並びの比較のために足した）
    dekiru, chuu = [], []
    for lot in lots:
        si = await step_info(db, lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])
        if si["jisshi_kyoten_id"] != k["kyoten_id"]:
            continue
        if koutei_cds and si["koutei_cd"] not in koutei_cds:
            continue
        info = await ref_tairyuu_info(db, lot, si, now)
        row = {"lot_id": lot["lot_id"], "genpinhyo_no": lot["genpinhyo_no"], "itm_cd": lot["itm_cd"], "sub1": lot["sub1"],
               "hinmoku_mei": lot["hinmoku_mei"], "suuryou": lot["genzai_suuryou"], "tani": lot["tani"],
               "step_no": si["step_no"], "koutei_cd": si["koutei_cd"], "koutei_mei": si["koutei_mei"],
               "machi_fun": info["machi_fun"], "hyoujun_chouka": info["chouka"], "koutei_jisseki_id": None,
               # 製造指示の納期・優先度（DESIGN_NOTES 166。並びの比較のために足した）
               "seizou_shiji_no": lot["seizou_shiji_no"],
               "nouki_bi": str(lot["seizou_nouki_bi"])[:10] if lot["seizou_nouki_bi"] else None,
               "yuusendo_kbn": lot["seizou_yuusendo_kbn"], "zaiko_kire": lot["seihin_bop_id"] in kire}
        row["nouki_okure"] = bool(row["nouki_bi"] and row["nouki_bi"] < to_local(now, k.get("timezone")).date().isoformat())
        if lot["koutei_joutai_kbn"] == "WAIT":
            if lot["horyuu_flg"] or lot["hinshitsu_joutai_kbn"] == "FAIL":
                continue
            row["joutai"] = "リワーク" if lot["modorisaki_koutei_group_step_id"] else "開始待ち"
            dekiru.append(row)
        elif lot["koutei_joutai_kbn"] == "RUN":
            j = (await db.query("SELECT * FROM T_KOUTEI_JISSEKI WHERE lot_id = $1 AND joutai_kbn IN ('STARTED','PAUSED') "
                                "AND sakujo_flg = 0 ORDER BY koutei_jisseki_id DESC LIMIT 1", [lot["lot_id"]]) or [None])[0]
            if not j:
                continue
            row["joutai"] = "中断" if j["joutai_kbn"] == "PAUSED" else "作業中"
            row["koutei_jisseki_id"] = j["koutei_jisseki_id"]
            row["machi_fun"] = int(kj._minutes(j["chakushu_nichiji"], now))
            # 作業者名と着手日時（DESIGN_NOTES 233。作業中の一覧に誰がいつ始めたかを出すために足した）
            row["sagyousha"] = [w["sagyousha_mei"] for w in await db.query(
                "SELECT w.sagyousha_mei FROM T_KOUTEI_JISSEKI_SAGYOUSHA x JOIN M_SAGYOUSHA w ON w.sagyousha_id = x.sagyousha_id "
                "WHERE x.koutei_jisseki_id = $1 AND x.sakujo_flg = 0 ORDER BY x.tsuika_nichiji, x.koutei_jisseki_sagyousha_id",
                [j["koutei_jisseki_id"]])]
            row["chakushu_nichiji"] = j["chakushu_nichiji"]
            chuu.append(row)
    dekiru.sort(key=kj.sagyou_jun)
    chuu.sort(key=kj.sagyou_jun)
    return {"chakushu_dekiru": dekiru, "sagyouchuu": chuu}


async def all_wip_lots(db):
    return await db.query(LOT_SELECT + " AND l.genzai_koutei_group_step_id IS NOT NULL ORDER BY l.genpinhyo_no")


# ---- 比較 ----
@pytest.mark.parametrize("clock", CLOCKS, ids=lambda c: c.strftime("%m%d%H%M"))
async def test_sagyou_list_same_as_before(db, clock):
    for kyoten, cds in [("JP1", None), ("JP1", ["MAESHORI", "MEKKI"]), ("JP2", None), ("TH1", None), ("KSHA", None)]:
        with fixed_clock(clock):
            new = await kj.sagyou_list(db, kyoten, cds)
            old = await ref_sagyou_list(db, kyoten, cds)
        assert new == old, (kyoten, cds)
    assert new is not None


@pytest.mark.parametrize("clock", CLOCKS, ids=lambda c: c.strftime("%m%d%H%M"))
async def test_tairyuu_info_many_same_as_each(db, clock):
    lots = await all_wip_lots(db)
    assert len(lots) > 20
    items = [(lot, await step_info(db, lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])) for lot in lots]
    with fixed_clock(clock):
        now = utcnow()
        many = await zaiko.tairyuu_info_many(db, items, now)
        each = [await ref_tairyuu_info(db, lot, si, now) for lot, si in items]
        single = [await zaiko.tairyuu_info(db, lot, si, now) for lot, si in items]
    assert many == each == single
    # 非稼働日を引く場合が含まれていること（2日以上空く時刻で）
    if clock.year == 2027:
        offs = []
        for lot, _ in items:
            tz = (await get_kyoten(db, kyoten_id=lot["shozai_kyoten_id"]))["timezone"]
            offs.append(await ref_hikadoubi(db, lot["shozai_kyoten_id"], parse_ts(lot["touroku_nichiji"]), now, tz))
        assert any(o > 0 for o in offs)


async def test_ichiran_same_as_before(db):
    """lot_ichiran・zaiko_lot_meisai・tairyuu_ichiran：ステップ名と滞留の値が1件ずつ引いた値と一致する。"""
    with fixed_clock(CLOCKS[2]):
        now = utcnow()
        rows = await zaiko.lot_ichiran(db, limit=500)
        meisai = await zaiko.zaiko_lot_meisai(db)
        tai = await zaiko.tairyuu_ichiran(db)
        lots = {r["genpinhyo_no"]: r for r in await db.query(LOT_SELECT)}
        for r in rows:
            lot = lots[r["genpinhyo_no"]]
            if lot["genzai_bop_shiyou_kasho_id"] and lot["genzai_koutei_group_step_id"]:
                si = await step_info(db, lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])
                assert (r["step_no"], r["koutei_mei"]) == (si["step_no"], si["koutei_mei"])
            else:
                assert r["step_no"] is None and r["koutei_mei"] is None
        n_tairyuu = 0
        for m in meisai:
            lot = lots[m["genpinhyo_no"]]
            if m["tairyuu"] is not None:
                si = await step_info(db, lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])
                t = await ref_tairyuu_info(db, lot, si, now)
                assert m["tairyuu"] == {k: t[k] for k in ("keika_nissuu", "hyoujun_lt", "chouka", "machi_fun")}
                n_tairyuu += 1
        assert n_tairyuu > 10
        expect = []
        for lot in await db.query(LOT_SELECT + " AND l.butsuri_joutai_kbn = 'WIP' AND l.genzai_koutei_group_step_id IS NOT NULL "
                                               "AND l.koutei_joutai_kbn IN ('WAIT','RUN') ORDER BY l.genpinhyo_no"):
            si = await step_info(db, lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])
            if (await ref_tairyuu_info(db, lot, si, now))["chouka"]:
                expect.append(lot["genpinhyo_no"])
        assert [t["genpinhyo_no"] for t in tai] == expect and expect


async def test_query_count_does_not_grow_with_lots(db):
    """sagyou_list の照会の回数がロット数によらない（以前はロットごとに数回）。"""
    calls = []
    orig = db.query

    async def counting(sql, params=None):
        calls.append(sql)
        return await orig(sql, params)

    db.query = counting
    try:
        with fixed_clock(CLOCKS[0]):
            r = await kj.sagyou_list(db, "JP1")
    finally:
        db.query = orig
    assert len(r["chakushu_dekiru"]) + len(r["sagyouchuu"]) > 5
    assert len(calls) <= 9, len(calls)   # かんばんの在庫切れの照会1回（DESIGN_NOTES 194）・作業者名の照会1回（DESIGN_NOTES 233）を足した
