"""在庫照会：在庫残高（所有法人×所在拠点×品目×状態）、工程別仕掛、外注先預け、輸送中、経過期間別、滞留判定。"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from genpin.db.base import D, Database, parse_ts, to_local, utcnow
from ._common import LOT_SELECT, get_kyoten, int_array, kigen_joutai, kyoten_kyou, shukka_kensa_mi, step_info_many

_INTERNAL = ("tairyuu_info", "tairyuu_info_many")  # koutei_jisseki.sagyou_list が使う内部部品


def _seizou_keika(lot: dict, now: datetime) -> int:
    """製造日からの経過日数（所在拠点の今日−製造日。DESIGN_NOTES 171）。"""
    kyou = date.fromisoformat(kyoten_kyou(lot.get("shozai_timezone"), now))
    return (kyou - date.fromisoformat(str(lot["seizou_bi"])[:10])).days


async def zaiko_shoukai(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None,
                        itm_cd: str | None = None, butsuri_joutai_kbn: str | None = None) -> list[dict]:
    """在庫残高（V_ZAIKO_ZANDAKA）を名前つきで返す。条件は省略可。

    戻り値: [{'houjin_cd','kyoten_cd','kyoten_mei','kyoten_kbn','itm_cd','sub1','hinmoku_mei','tani',
              'butsuri_joutai_kbn','hinshitsu_joutai_kbn','horyuu_flg','suuryou': Decimal,'lot_suu': int,
              'hikiate_zumi': Decimal（受注の引当中＋出荷準備中）,'hikiate_kanou': Decimal（良品在庫の行だけ：数量−引当中−準備中の出荷。
              ほかの行は0）}]
    受払表は変えない（引当は受払を作らない。DESIGN_NOTES 128）。
    """
    conds, params = [], []
    for col, v in (("h.houjin_cd", houjin_cd), ("k.kyoten_cd", kyoten_cd), ("i.itm_cd", itm_cd),
                   ("z.butsuri_joutai_kbn", butsuri_joutai_kbn)):
        if v is not None:
            params.append(v)
            conds.append(f"{col} = ${len(params)}")
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    rows = await db.query(f"""
        SELECT h.houjin_cd, k.kyoten_cd, k.kyoten_mei, k.kyoten_kbn, i.itm_cd, i.sub1, i.hinmoku_mei, i.kijun_tani AS tani,
               z.butsuri_joutai_kbn, z.hinshitsu_joutai_kbn, z.horyuu_flg, z.suuryou, z.lot_suu,
               z.shoyuu_houjin_id, z.shozai_kyoten_id, z.hinmoku_id
          FROM V_ZAIKO_ZANDAKA z
          JOIN M_HOUJIN h ON h.houjin_id = z.shoyuu_houjin_id
          JOIN M_KYOTEN k ON k.kyoten_id = z.shozai_kyoten_id
          JOIN M_HINMOKU i ON i.hinmoku_id = z.hinmoku_id{where}
         ORDER BY h.houjin_cd, k.kyoten_cd, i.itm_cd, i.sub1, z.butsuri_joutai_kbn, z.hinshitsu_joutai_kbn""", params)
    hk = {(r["shoyuu_houjin_id"], r["shozai_kyoten_id"], r["hinmoku_id"], r["butsuri_joutai_kbn"], r["hinshitsu_joutai_kbn"],
           r["horyuu_flg"]): r for r in await db.query(f"""
        SELECT l.shoyuu_houjin_id, l.shozai_kyoten_id, l.hinmoku_id, l.butsuri_joutai_kbn, l.hinshitsu_joutai_kbn, l.horyuu_flg,
               sum({_HIKIATE}) AS hikiate, sum({_JUNBI}) AS junbi, sum({_HAIBUN}) AS haibun
          FROM T_LOT l WHERE l.sakujo_flg = 0 AND l.genzai_suuryou <> 0
         GROUP BY 1, 2, 3, 4, 5, 6""")}
    for r in rows:
        x = hk.get((r.pop("shoyuu_houjin_id"), r.pop("shozai_kyoten_id"), r.pop("hinmoku_id"), r["butsuri_joutai_kbn"],
                    r["hinshitsu_joutai_kbn"], r["horyuu_flg"])) or {}
        r["hikiate_zumi"] = D(x.get("hikiate")) + D(x.get("junbi"))
        ok = r["butsuri_joutai_kbn"] == "STOCK" and not r["horyuu_flg"] and r["hinshitsu_joutai_kbn"] != "FAIL"
        r["hikiate_kanou"] = max(D(r["suuryou"]) - D(x.get("hikiate")) - D(x.get("haibun")), Decimal(0)) if ok else Decimal(0)
    return rows


# ロットごとの受注の引当中・出荷準備中と、準備中の出荷の出荷明細の数量（在庫照会の「引当済」「引当可能」。DESIGN_NOTES 128）
_HIKIATE = """COALESCE((SELECT sum(h.hikiate_suuryou) FROM T_JUCHU_HIKIATE h WHERE h.lot_id = l.lot_id
                          AND h.joutai_kbn = 'HIKIATE' AND h.sakujo_flg = 0), 0)"""
_JUNBI = """COALESCE((SELECT sum(h.hikiate_suuryou) FROM T_JUCHU_HIKIATE h WHERE h.lot_id = l.lot_id
                        AND h.joutai_kbn = 'JUNBI' AND h.sakujo_flg = 0), 0)"""
_HAIBUN = """COALESCE((SELECT sum(x.suuryou) FROM T_SHUKKA_MEISAI x JOIN T_SHUKKA s ON s.shukka_id = x.shukka_id
                         WHERE x.lot_id = l.lot_id AND x.sakujo_flg = 0 AND s.joutai_kbn = 'PREP' AND s.sakujo_flg = 0), 0)"""


async def koutei_betsu_shikake(db: Database, *, kyoten_cd: str | None = None, houjin_cd: str | None = None) -> list[dict]:
    """工程別の仕掛（物理状態＝仕掛中を 所在拠点×現在ステップ×品目 で集計）。

    戻り値: [{'houjin_cd','kyoten_cd','kyoten_mei','koutei_group_mei','shiyou_jun','step_no','koutei_mei',
              'koutei_joutai_kbn','itm_cd','sub1','hinmoku_mei','tani','lot_suu','suuryou'}]
    """
    conds, params = ["l.butsuri_joutai_kbn = 'WIP'", "l.sakujo_flg = 0"], []
    if kyoten_cd:
        params.append(kyoten_cd)
        conds.append(f"k.kyoten_cd = ${len(params)}")
    if houjin_cd:
        params.append(houjin_cd)
        conds.append(f"h.houjin_cd = ${len(params)}")
    return await db.query(f"""
        SELECT h.houjin_cd, k.kyoten_cd, k.kyoten_mei, g.koutei_group_mei, u.shiyou_jun, s.step_no, p.koutei_mei,
               l.koutei_joutai_kbn, i.itm_cd, i.sub1, i.hinmoku_mei, l.tani, count(*) AS lot_suu,
               sum(l.genzai_suuryou) AS suuryou
          FROM T_LOT l
          JOIN M_HOUJIN h ON h.houjin_id = l.shoyuu_houjin_id
          JOIN M_KYOTEN k ON k.kyoten_id = l.shozai_kyoten_id
          JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
          LEFT JOIN M_BOP_SHIYOU_KASHO u ON u.bop_shiyou_kasho_id = l.genzai_bop_shiyou_kasho_id
          LEFT JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = u.koutei_group_id
          LEFT JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_step_id = l.genzai_koutei_group_step_id
          LEFT JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
         WHERE {' AND '.join(conds)}
         GROUP BY h.houjin_cd, k.kyoten_cd, k.kyoten_mei, g.koutei_group_mei, u.shiyou_jun, s.step_no, p.koutei_mei,
                  l.koutei_joutai_kbn, i.itm_cd, i.sub1, i.hinmoku_mei, l.tani
         ORDER BY h.houjin_cd, k.kyoten_cd, u.shiyou_jun, s.step_no, i.itm_cd, i.sub1""", params)


async def gaichuusaki_azuke(db: Database, *, houjin_cd: str | None = None) -> list[dict]:
    """外注先の預け在庫（所在＝拠点区分が外注先の拠点。所有は自法人のまま）。輸送中で外注先へ向かうものも含む。

    戻り値: [{'genpinhyo_no','houjin_cd','kyoten_cd','kyoten_mei','itm_cd','sub1','hinmoku_mei','suuryou','tani',
              'butsuri_joutai_kbn','koutei_joutai_kbn'}]
    """
    params, cond = [], ""
    if houjin_cd:
        params.append(houjin_cd)
        cond = " AND h.houjin_cd = $1"
    rows = await db.query(LOT_SELECT + " AND k.kyoten_kbn = 'SUBCON' AND l.genzai_suuryou > 0 "
                                       "AND l.butsuri_joutai_kbn IN ('WIP','STOCK','TRANSIT')" + cond
                          + " ORDER BY k.kyoten_cd, l.genpinhyo_no", params)
    return [{"genpinhyo_no": r["genpinhyo_no"], "houjin_cd": r["houjin_cd"], "kyoten_cd": r["shozai_kyoten_cd"],
             "kyoten_mei": r["shozai_kyoten_mei"], "itm_cd": r["itm_cd"], "sub1": r["sub1"],
             "hinmoku_mei": r["hinmoku_mei"], "suuryou": r["genzai_suuryou"], "tani": r["tani"],
             "butsuri_joutai_kbn": r["butsuri_joutai_kbn"], "koutei_joutai_kbn": r["koutei_joutai_kbn"]} for r in rows]


async def yusouchuu(db: Database, *, houjin_cd: str | None = None) -> list[dict]:
    """輸送中の在庫（移動伝票が輸送中のロット）。

    戻り値: [{'genpinhyo_no','houjin_cd','itm_cd','sub1','hinmoku_mei','suuryou','tani','idou_denpyou_no','bin_no',
              'idou_moto_kyoten_cd','idou_saki_kyoten_cd','idou_saki_kyoten_mei','shuppatsu_nichiji'}]
    """
    params, cond = [], ""
    if houjin_cd:
        params.append(houjin_cd)
        cond = " AND h.houjin_cd = $1"
    return await db.query(f"""
        SELECT l.genpinhyo_no, h.houjin_cd, i.itm_cd, i.sub1, i.hinmoku_mei, l.genzai_suuryou AS suuryou, l.tani,
               d.idou_denpyou_no, d.bin_no, km.kyoten_cd AS idou_moto_kyoten_cd, ks.kyoten_cd AS idou_saki_kyoten_cd,
               ks.kyoten_mei AS idou_saki_kyoten_mei, d.shuppatsu_nichiji
          FROM T_IDOU_DENPYOU d
          JOIN T_LOT l ON l.lot_id = d.lot_id AND l.sakujo_flg = 0
          JOIN M_HOUJIN h ON h.houjin_id = l.shoyuu_houjin_id
          JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
          JOIN M_KYOTEN km ON km.kyoten_id = d.idou_moto_kyoten_id
          JOIN M_KYOTEN ks ON ks.kyoten_id = d.idou_saki_kyoten_id
         WHERE d.joutai_kbn = 'TRANSIT' AND d.sakujo_flg = 0{cond}
         ORDER BY d.shuppatsu_nichiji""", params)


async def keika_kikan_betsu(db: Database, *, kyoten_cd: str | None = None, kugiri: tuple = (7, 30, 90)) -> list[dict]:
    """経過期間別の在庫（ロットの製造日からの経過日数で区切る。DESIGN_NOTES 171）。

    引数: kugiri＝区切りの日数（既定 7・30・90 → 「0-7日」「8-30日」「31-90日」「91日超」）
    戻り値: [{'kyoten_cd','itm_cd','sub1','hinmoku_mei','tani','kikan','lot_suu','suuryou'}]
    """
    now = utcnow()
    params = []
    cond = ""
    if kyoten_cd:
        params.append(kyoten_cd)
        cond = " AND l.shozai_kyoten_cd = $1"
    lots = await db.query(f"SELECT * FROM ({LOT_SELECT}) l WHERE l.genzai_suuryou > 0 "
                          f"AND l.butsuri_joutai_kbn IN ('WIP','STOCK','TRANSIT'){cond}", params)
    labels = []
    lo = 0
    for k in kugiri:
        labels.append((lo, k, f"{lo}-{k}日"))
        lo = k + 1
    out: dict[tuple, dict] = {}
    for l in lots:
        days = _seizou_keika(l, now)
        kikan = next((lab for a, b, lab in labels if a <= days <= b), f"{kugiri[-1]}日超")
        key = (l["shozai_kyoten_cd"], l["itm_cd"], l["sub1"], kikan)
        r = out.setdefault(key, {"kyoten_cd": l["shozai_kyoten_cd"], "itm_cd": l["itm_cd"], "sub1": l["sub1"],
                                 "hinmoku_mei": l["hinmoku_mei"], "tani": l["tani"], "kikan": kikan, "lot_suu": 0,
                                 "suuryou": Decimal(0)})
        r["lot_suu"] += 1
        r["suuryou"] += D(l["genzai_suuryou"])
    order = {lab: i for i, (_a, _b, lab) in enumerate(labels)}
    return sorted(out.values(), key=lambda r: (r["kyoten_cd"], r["itm_cd"], r["sub1"], order.get(r["kikan"], 99)))


async def _hikadoubi(db: Database, kyoten_id: int, start: datetime, end: datetime, tz: str | None) -> int:
    """start と end の間（両端の日を除く）の非稼働日の数（拠点カレンダー。登録の無い日は稼働日とみなす）。"""
    d0 = to_local(start, tz).date()
    d1 = to_local(end, tz).date()
    if (d1 - d0).days < 2:
        return 0
    r = await db.query("SELECT count(*) AS n FROM M_KYOTEN_CALENDAR WHERE kyoten_id = $1 AND hizuke > $2::date "
                       "AND hizuke < $3::date AND kadoubi_flg = 0 AND sakujo_flg = 0",
                       [kyoten_id, d0.isoformat(), d1.isoformat()])
    return int(r[0]["n"])


def _tairyuu_calc(lot: dict, rows: list[dict], si: dict, now: datetime, off: int) -> dict:
    """tairyuu_info の計算部分（rows＝そのロットの工程遷移履歴を新しい順、off＝非稼働日の数）。"""
    machi = None
    entry = None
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
    keika = Decimal(int((now - entry).total_seconds())) / Decimal(86400) - off
    if keika < 0:
        keika = Decimal(0)
    return {"machi_fun": int((now - machi).total_seconds() // 60), "keika_nissuu": keika.quantize(Decimal("0.01")),
            "hyoujun_lt": lt, "chouka": lt is not None and keika > D(lt)}


def _entry_of(lot: dict, rows: list[dict]):
    """非稼働日を数える起点（_tairyuu_calc の entry と同じ）。"""
    machi = entry = None
    for r in rows:
        if machi is None and r["koutei_group_step_id"] == lot["genzai_koutei_group_step_id"] and r["jishou_kbn"] in (
                "ARRIVE", "RETURN", "REWORK", "CANCEL"):
            machi = parse_ts(r["hassei_nichiji"])
        if r["bop_shiyou_kasho_id"] == lot["genzai_bop_shiyou_kasho_id"]:
            entry = parse_ts(r["hassei_nichiji"])
        else:
            break
    return entry or machi or parse_ts(lot["touroku_nichiji"])


_RIREKI_SQL = ("SELECT lot_id, bop_shiyou_kasho_id, koutei_group_step_id, jishou_kbn, hassei_nichiji FROM T_LOT_KOUTEI_RIREKI "
               "WHERE lot_id = ANY($1::bigint[]) AND sakujo_flg = 0 "
               "ORDER BY lot_id, hassei_nichiji DESC, lot_koutei_rireki_id DESC")


async def tairyuu_info(db: Database, lot: dict, si: dict, now: datetime | None = None) -> dict:
    """1ロットの待ち時間と滞留判定。

    machi_fun＝現在ステップに着いてからの分。keika_nissuu＝現在の使用箇所に入ってからの稼働日数（非稼働日を除く）。
    chouka＝keika_nissuu が使用箇所の標準LT（日）を超えた。
    戻り値: {'machi_fun': int, 'keika_nissuu': Decimal, 'hyoujun_lt': Decimal|None, 'chouka': bool}
    """
    now = now or utcnow()
    rows = await db.query(_RIREKI_SQL, [int_array([lot["lot_id"]])])
    tz = (await get_kyoten(db, kyoten_id=lot["shozai_kyoten_id"]))["timezone"]
    off = await _hikadoubi(db, lot["shozai_kyoten_id"], _entry_of(lot, rows), now, tz)
    return _tairyuu_calc(lot, rows, si, now, off)


async def tairyuu_info_many(db: Database, items: list[tuple[dict, dict]], now: datetime | None = None) -> list[dict]:
    """tairyuu_info を多数のロットについてまとめて求める（照会の回数をロット数によらず数回にする）。

    items＝[(lot, si)]。戻り値は items と同じ順の tairyuu_info の結果。"""
    now = now or utcnow()
    if not items:
        return []
    lot_ids = list(dict.fromkeys(lot["lot_id"] for lot, _ in items))
    by_lot: dict[int, list[dict]] = {i: [] for i in lot_ids}
    for r in await db.query(_RIREKI_SQL, [int_array(lot_ids)]):
        by_lot[r["lot_id"]].append(r)
    kyoten_ids = list(dict.fromkeys(lot["shozai_kyoten_id"] for lot, _ in items))
    tzs = {r["kyoten_id"]: r["timezone"] for r in await db.query(
        "SELECT kyoten_id, timezone FROM M_KYOTEN WHERE sakujo_flg = 0 AND kyoten_id = ANY($1::bigint[])",
        [int_array(kyoten_ids)])}
    for kid in kyoten_ids:
        if kid not in tzs:   # tairyuu_info と同じ例外
            await get_kyoten(db, kyoten_id=kid)
    spans = []
    for lot, _ in items:
        tz = tzs[lot["shozai_kyoten_id"]]
        d0 = to_local(_entry_of(lot, by_lot[lot["lot_id"]]), tz).date()
        d1 = to_local(now, tz).date()
        spans.append((d0, d1))
    need = [(lot["shozai_kyoten_id"], d0, d1) for (lot, _), (d0, d1) in zip(items, spans) if (d1 - d0).days >= 2]
    holidays: dict[int, list] = {}
    if need:
        lo = min(d0 for _, d0, _ in need)
        hi = max(d1 for _, _, d1 in need)
        for r in await db.query("SELECT kyoten_id, hizuke FROM M_KYOTEN_CALENDAR WHERE kyoten_id = ANY($1::bigint[]) "
                                "AND hizuke > $2::date AND hizuke < $3::date AND kadoubi_flg = 0 AND sakujo_flg = 0",
                                [int_array({k for k, _, _ in need}), lo.isoformat(), hi.isoformat()]):
            holidays.setdefault(r["kyoten_id"], []).append(datetime.fromisoformat(str(r["hizuke"])[:10]).date())
    out = []
    for (lot, si), (d0, d1) in zip(items, spans):
        off = 0
        if (d1 - d0).days >= 2:
            off = sum(1 for h in holidays.get(lot["shozai_kyoten_id"], []) if d0 < h < d1)
        out.append(_tairyuu_calc(lot, by_lot[lot["lot_id"]], si, now, off))
    return out


async def tairyuu_ichiran(db: Database, *, kyoten_cd: str | None = None) -> list[dict]:
    """滞留しているロット（使用箇所に入ってからの稼働日数が標準LTを超えた仕掛）。

    戻り値: [{'genpinhyo_no','kyoten_cd','itm_cd','sub1','hinmoku_mei','suuryou','koutei_group_mei','step_no','koutei_mei',
              'keika_nissuu','hyoujun_lt','machi_fun'}]
    """
    params, cond = [], ""
    if kyoten_cd:
        params.append(kyoten_cd)
        cond = " AND k.kyoten_cd = $1"
    lots = await db.query(LOT_SELECT + " AND l.butsuri_joutai_kbn = 'WIP' AND l.genzai_koutei_group_step_id IS NOT NULL "
                                       "AND l.koutei_joutai_kbn IN ('WAIT','RUN')" + cond + " ORDER BY l.genpinhyo_no", params)
    now = utcnow()
    out = []
    sis = await step_info_many(db, [(lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"]) for lot in lots])
    infos = await tairyuu_info_many(db, [(lot, sis[(lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])])
                                         for lot in lots], now)
    for lot, info in zip(lots, infos):
        si = sis[(lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])]
        if info["chouka"]:
            out.append({"genpinhyo_no": lot["genpinhyo_no"], "kyoten_cd": lot["shozai_kyoten_cd"], "itm_cd": lot["itm_cd"],
                        "sub1": lot["sub1"], "hinmoku_mei": lot["hinmoku_mei"], "suuryou": lot["genzai_suuryou"],
                        "koutei_group_mei": si["koutei_group_mei"], "step_no": si["step_no"],
                        "koutei_mei": si["koutei_mei"], "keika_nissuu": info["keika_nissuu"],
                        "hyoujun_lt": info["hyoujun_lt"], "machi_fun": info["machi_fun"]})
    return out


async def lot_ichiran(db: Database, *, kyoten_cd: str | None = None, itm_cds: list[str] | None = None,
                      hinmoku_kbn: str | None = None, butsuri_joutai_kbns: list[str] | None = None,
                      zero_igai: bool = True, limit: int = 200) -> list[dict]:
    """ロット（現品票）の一覧。画面の候補（デモ用のスキャン候補など）に使う。

    引数: kyoten_cd＝所在拠点、itm_cds＝品目コードの list、hinmoku_kbn＝RAW/MID/FG、
          butsuri_joutai_kbns＝物理状態の list（例 ['WIP','STOCK']）、zero_igai＝数量0のロットを除く
    戻り値: [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','hinmoku_kbn','suuryou','tani','butsuri_joutai_kbn',
              'hinshitsu_joutai_kbn','horyuu_flg','koutei_joutai_kbn','shozai_kyoten_cd','step_no','koutei_mei'}]（現品票番号順）
    """
    conds, params = [], []
    if kyoten_cd:
        params.append(kyoten_cd)
        conds.append(f"k.kyoten_cd = ${len(params)}")
    if itm_cds:
        params.append("\t".join(itm_cds))
        conds.append(f"i.itm_cd = ANY(string_to_array(${len(params)}, E'\\t'))")
    if hinmoku_kbn:
        params.append(hinmoku_kbn)
        conds.append(f"i.hinmoku_kbn = ${len(params)}")
    if butsuri_joutai_kbns:
        params.append("\t".join(butsuri_joutai_kbns))
        conds.append(f"l.butsuri_joutai_kbn = ANY(string_to_array(${len(params)}, E'\\t'))")
    if zero_igai:
        conds.append("l.genzai_suuryou > 0")
    where = "".join(" AND " + c for c in conds)
    params.append(int(limit))
    rows = await db.query(LOT_SELECT + where + f" ORDER BY l.genpinhyo_no LIMIT ${len(params)}", params)
    out = []
    sis = await step_info_many(db, [(r["genzai_bop_shiyou_kasho_id"], r["genzai_koutei_group_step_id"]) for r in rows
                                    if r["genzai_bop_shiyou_kasho_id"] and r["genzai_koutei_group_step_id"]])
    for r in rows:
        step_no = koutei_mei = None
        if r["genzai_bop_shiyou_kasho_id"] and r["genzai_koutei_group_step_id"]:
            si = sis[(r["genzai_bop_shiyou_kasho_id"], r["genzai_koutei_group_step_id"])]
            step_no, koutei_mei = si["step_no"], si["koutei_mei"]
        out.append({"genpinhyo_no": r["genpinhyo_no"], "itm_cd": r["itm_cd"], "sub1": r["sub1"],
                    "hinmoku_mei": r["hinmoku_mei"], "hinmoku_kbn": r["hinmoku_kbn"], "suuryou": r["genzai_suuryou"],
                    "tani": r["tani"], "butsuri_joutai_kbn": r["butsuri_joutai_kbn"],
                    "hinshitsu_joutai_kbn": r["hinshitsu_joutai_kbn"], "horyuu_flg": r["horyuu_flg"],
                    "koutei_joutai_kbn": r["koutei_joutai_kbn"], "shozai_kyoten_cd": r["shozai_kyoten_cd"],
                    "step_no": step_no, "koutei_mei": koutei_mei})
    return out


def _kikan_label(days: int, kugiri: tuple) -> str:
    """経過日数を keika_kikan_betsu と同じ区切りの名前（「0-7日」…「90日超」）にする。"""
    lo = 0
    for k in kugiri:
        if lo <= days <= k:
            return f"{lo}-{k}日"
        lo = k + 1
    return f"{kugiri[-1]}日超"


async def zaiko_lot_meisai(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None,
                           itm_cd: str | None = None, sub1: str | None = None, butsuri_joutai_kbn: str | None = None,
                           hinshitsu_joutai_kbn: str | None = None, horyuu_flg: int | None = None,
                           kugiri: tuple = (7, 30, 90), limit: int = 500) -> list[dict]:
    """在庫照会の行を選んだときのロット（現品票）明細。数量が0でないロット（V_ZAIKO_ZANDAKA と同じ範囲）。

    引数: 条件は zaiko_shoukai の1行の値をそのまま渡す（省略は条件なし）。sub1 は '' で「SUB1 なし」。
          kugiri＝経過期間の区切り（keika_kikan_betsu と同じ）
    戻り値: [{'lot_id','genpinhyo_no','houjin_cd','kyoten_cd','kyoten_mei','kyoten_kbn','itm_cd','sub1','hinmoku_mei',
              'suuryou','tani','butsuri_joutai_kbn','hinshitsu_joutai_kbn','horyuu_flg','koutei_joutai_kbn',
              'koutei_group_mei','step_no','koutei_mei','touroku_nichiji',
              'seizou_bi','shiyou_kigen_bi'（無ければ None）,'kigen_joutai': 'GIRE'（期限切れ）|'MAJIKA'（30日以内）|None,
              'shukka_kensa_mi': bool（出荷前検査が要る品目で、品質が合格・条件付きでない）,
              'keika_nissuu_seizou': int（製造日からの日数）,'kikan': 経過期間の名前,
              'tairyuu': None | {'keika_nissuu','hyoujun_lt','chouka','machi_fun'}（現在ステップがある仕掛中・輸送中のみ。tairyuu_info）,
              'idou_denpyou_no','idou_moto_kyoten_cd','shuppatsu_nichiji'（輸送中の移動伝票。無ければ None）,
              'seizou_shiji_no'（製造指示。無ければ None）,
              'hikiate_zumi'（受注の引当中＋出荷準備中）,'hikiate_kanou'（良品在庫なら 数量−引当中−準備中の出荷、ほかは0）}]
              （現品票番号順）
    """
    conds, params = ["l.genzai_suuryou <> 0"], []
    for col, v in (("h.houjin_cd", houjin_cd), ("k.kyoten_cd", kyoten_cd), ("i.itm_cd", itm_cd),
                   ("COALESCE(i.sub1, '')", sub1), ("l.butsuri_joutai_kbn", butsuri_joutai_kbn),
                   ("l.hinshitsu_joutai_kbn", hinshitsu_joutai_kbn), ("l.horyuu_flg", horyuu_flg)):
        if v is not None:
            params.append(v)
            conds.append(f"{col} = ${len(params)}")
    params.append(int(limit))
    rows = await db.query(LOT_SELECT.replace(" AS buzai_shiyou_jisseki_no",
                                             f" AS buzai_shiyou_jisseki_no, {_HIKIATE} AS hk_hikiate, {_JUNBI} AS hk_junbi, "
                                             f"{_HAIBUN} AS hk_haibun")
                          + "".join(" AND " + c for c in conds) + f" ORDER BY l.genpinhyo_no LIMIT ${len(params)}", params)
    now = utcnow()
    idou: dict[int, dict] = {}
    if any(r["butsuri_joutai_kbn"] == "TRANSIT" for r in rows):
        for d in await db.query("""SELECT d.lot_id, d.idou_denpyou_no, d.shuppatsu_nichiji, km.kyoten_cd AS idou_moto_kyoten_cd
                                     FROM T_IDOU_DENPYOU d JOIN M_KYOTEN km ON km.kyoten_id = d.idou_moto_kyoten_id
                                    WHERE d.joutai_kbn = 'TRANSIT' AND d.sakujo_flg = 0"""):
            idou[d["lot_id"]] = d
    out = []
    has_step = [r for r in rows if r["genzai_bop_shiyou_kasho_id"] and r["genzai_koutei_group_step_id"]]
    sis = await step_info_many(db, [(r["genzai_bop_shiyou_kasho_id"], r["genzai_koutei_group_step_id"]) for r in has_step])
    t_rows = [r for r in has_step if r["butsuri_joutai_kbn"] in ("WIP", "TRANSIT") and r["koutei_joutai_kbn"] in ("WAIT", "RUN")]
    t_map = dict(zip((r["lot_id"] for r in t_rows), await tairyuu_info_many(
        db, [(r, sis[(r["genzai_bop_shiyou_kasho_id"], r["genzai_koutei_group_step_id"])]) for r in t_rows], now)))
    for r in rows:
        step_no = koutei_mei = group_mei = None
        tairyuu = None
        if r["genzai_bop_shiyou_kasho_id"] and r["genzai_koutei_group_step_id"]:
            si = sis[(r["genzai_bop_shiyou_kasho_id"], r["genzai_koutei_group_step_id"])]
            step_no, koutei_mei, group_mei = si["step_no"], si["koutei_mei"], si["koutei_group_mei"]
            if r["lot_id"] in t_map:
                t = t_map[r["lot_id"]]
                tairyuu = {"keika_nissuu": t["keika_nissuu"], "hyoujun_lt": t["hyoujun_lt"], "chouka": t["chouka"],
                           "machi_fun": t["machi_fun"]}
        days = _seizou_keika(r, now)
        d = idou.get(r["lot_id"]) or {}
        out.append({"lot_id": r["lot_id"], "genpinhyo_no": r["genpinhyo_no"], "houjin_cd": r["houjin_cd"],
                    "kyoten_cd": r["shozai_kyoten_cd"], "kyoten_mei": r["shozai_kyoten_mei"],
                    "kyoten_kbn": r["shozai_kyoten_kbn"], "itm_cd": r["itm_cd"], "sub1": r["sub1"],
                    "hinmoku_mei": r["hinmoku_mei"], "suuryou": r["genzai_suuryou"], "tani": r["tani"],
                    "butsuri_joutai_kbn": r["butsuri_joutai_kbn"], "hinshitsu_joutai_kbn": r["hinshitsu_joutai_kbn"],
                    "horyuu_flg": r["horyuu_flg"], "koutei_joutai_kbn": r["koutei_joutai_kbn"],
                    "koutei_group_mei": group_mei, "step_no": step_no, "koutei_mei": koutei_mei,
                    "touroku_nichiji": r["touroku_nichiji"], "seizou_bi": r["seizou_bi"],
                    "shiyou_kigen_bi": r["shiyou_kigen_bi"],
                    "kigen_joutai": kigen_joutai(r["shiyou_kigen_bi"], kyoten_kyou(r["shozai_timezone"], now)),
                    "shukka_kensa_mi": shukka_kensa_mi(r), "keika_nissuu_seizou": days,
                    "kikan": _kikan_label(days, kugiri), "tairyuu": tairyuu,
                    "idou_denpyou_no": d.get("idou_denpyou_no"), "idou_moto_kyoten_cd": d.get("idou_moto_kyoten_cd"),
                    "shuppatsu_nichiji": d.get("shuppatsu_nichiji"), "seizou_shiji_no": r["seizou_shiji_no"],
                    "hikiate_zumi": D(r["hk_hikiate"]) + D(r["hk_junbi"]),
                    "hikiate_kanou": max(D(r["genzai_suuryou"]) - D(r["hk_hikiate"]) - D(r["hk_haibun"]), Decimal(0))
                    if r["butsuri_joutai_kbn"] == "STOCK" and not r["horyuu_flg"] and r["hinshitsu_joutai_kbn"] != "FAIL"
                    else Decimal(0)})
    return out


async def kigen_ichiran(db: Database, *, houjin_cd: str | None = None, nissuu: int | None = None) -> list[dict]:
    """使用期限が切れた（nissuu 省略）・nissuu 日以内に切れる（期限切れは含まない）ロット。数量が0でない、出荷・消費・廃棄の済んで
    いないもの（在庫・仕掛中・輸送中）。期限は所在拠点の今日で判定（期限当日は使える。DESIGN_NOTES 172・174）。

    戻り値: [{'genpinhyo_no','houjin_cd','kyoten_cd','itm_cd','sub1','hinmoku_mei','suuryou','tani','butsuri_joutai_kbn',
              'shiyou_kigen_bi','nokori_nissuu': int（期限までの日数。切れていれば負）}]（期限の早い順）
    """
    now = utcnow()
    rows = await db.query(f"SELECT * FROM ({LOT_SELECT}) l WHERE l.genzai_suuryou > 0 AND l.shiyou_kigen_bi IS NOT NULL "
                          "AND l.butsuri_joutai_kbn IN ('WIP','STOCK','TRANSIT') AND ($1::text IS NULL OR l.houjin_cd = $1) "
                          "ORDER BY l.shiyou_kigen_bi, l.genpinhyo_no", [houjin_cd])
    out = []
    for r in rows:
        kyou = date.fromisoformat(kyoten_kyou(r["shozai_timezone"], now))
        nokori = (date.fromisoformat(str(r["shiyou_kigen_bi"])[:10]) - kyou).days
        if (nokori < 0) if nissuu is None else (0 <= nokori <= int(nissuu)):
            out.append({"genpinhyo_no": r["genpinhyo_no"], "houjin_cd": r["houjin_cd"], "kyoten_cd": r["shozai_kyoten_cd"],
                        "itm_cd": r["itm_cd"], "sub1": r["sub1"], "hinmoku_mei": r["hinmoku_mei"],
                        "suuryou": D(r["genzai_suuryou"]), "tani": r["tani"], "butsuri_joutai_kbn": r["butsuri_joutai_kbn"],
                        "shiyou_kigen_bi": str(r["shiyou_kigen_bi"])[:10], "nokori_nissuu": nokori})
    return out
