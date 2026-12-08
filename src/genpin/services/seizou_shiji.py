"""製造指示：登録・変更・取消・打切り、一覧・詳細（進み具合と警告）、現品票発行の候補、受注からの作成、完了の見直し。

- 製造指示（T_SEIZOU_SHIJI）＝何を（製品BOPの版と、現品票で発行する品目）・どこで（製造拠点＝発行拠点）・いつまでに（納期）・
  いくつ（指示数量。発行する品目の基準単位。完成品の数への換算はしない）作るか。優先度（急ぎ・通常・低）と、任意の受注明細・
  外部指示番号を持つ。生産計画・所要量計算・負荷計算・日程の自動計画は持たない。
- 現品票の発行（genpinhyo.hakkou の seizou_shiji_no）でロットが指示に紐づき（T_LOT.SEIZOU_SHIJI_ID）、工程の完了の産出・不良、
  分割、統合（入力がすべて同じ指示のとき）で受け継ぐ。次の製品への引継ぎ（koutei_jisseki.hikitsugi）では前の指示から外れ、
  引継ぎ先の製品BOP の指示を選べばそれに付け替わる（DESIGN_NOTES 186・188）。
- 指示に充てたロットは製造指示充当（T_SEIZOU_SHIJI_JUUTOU。区分＝発行・引継ぎ）に残す。着手分＝その数量の合計（ロットの紐づけが
  後で変わっても減らない）。着手分の合計は指示数量を超えられない（発行も引継ぎも）。
- 進み具合は毎回数える（表に持たない）：着手分（発行分＋引継ぎ分）、未着手＝指示数量−着手分、
  内訳＝今紐づいているロット（数量あり・論理削除でない）を仕掛中・輸送中・在庫に分けた数（DESIGN_NOTES 187・189）。
- 状態：未完了（OPEN）→ 完了（DONE。指示数量まで着手し、工程の残る仕掛＝仕掛中か輸送中で工程状態が待ち・着手中のロットも、
  処置待ちの不良＝数量のある不合格のロットも無く、良品が出来た）は joutai_minaoshi が自動で付け外しする（ロットの状態・数量・発行を
  変える処理がそれぞれ呼ぶ）。良品が出来ないまま流し終えた指示は未完了のまま「良品なし」にする。打切り（CLOSED）・取消（CANCELLED）は手で。
  一覧・詳細はいまのロットから完了かを数え直して返す（保存した状態に頼らない）。進み具合には良品の完成・処置待ちの不良・廃棄の数量も出す。
- 警告（未完了のもの。GyoumuError WARN の to_dict）：納期遅れ（製造拠点の今日が納期の後）、遅れ見込み（仕掛のロットの残りの
  標準LTを拠点カレンダーの稼働日で今日に足すと納期の後）、着手遅れ（未着手が残っていて、着手期限＝納期−製品BOPの標準LTの合計
  〈稼働日〉を過ぎた。コードは SEIZOU_HAKKOU_OKURE のまま）、良品なし（SEIZOU_RYOUHIN_NASHI）。
判断は docs/DESIGN_NOTES.md 161〜168・186〜189・218。
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from decimal import Decimal

from genpin.db.base import D, Database, insert, norm, one, to_local, update, utcnow
from genpin.schema.codes import label
from ._common import LOT_SELECT, first_step_id, first_usage, get_kyoten, int_array, next_doc_no, step_info, \
    step_info_many, wariate
from .errors import GyoumuError
from ._lot_joutai import lot_koushin

# 他のサービスから使う内部部品（UI からは使わない。SERVICE_API.md に載せない）
_INTERNAL = ("joutai_minaoshi", "hakkou_kenshou", "hikitsugi_kenshou", "hikitsugi_shiji", "juutou", "juutou_torikeshi")

S_TOUROKU = "SEIZOU_SHIJI.TOUROKU"
S_HENKOU = "SEIZOU_SHIJI.HENKOU"
S_TORIKESHI = "SEIZOU_SHIJI.TORIKESHI"
S_UCHIKIRI = "SEIZOU_SHIJI.UCHIKIRI"
S_MINAOSHI = "SEIZOU_SHIJI.MINAOSHI"
S_IKOU = "SEIZOU_SHIJI.IKOU"

YUUSENDO_JUN = {"HIGH": 0, "NORMAL": 1, "LOW": 2}
# 一覧の状態の絞り込み（MIKANRYOU＝未完了〈既定〉。完了・未完了はロットから数え直した状態で絞る）
JOUTAI_SHITEI = ("OPEN", "DONE", "CLOSED", "CANCELLED")
_MAX_NISSUU = 3660   # 稼働日を数えるときの上限（カレンダーが全部非稼働でも止まるように）


class _Mishitei:
    """「省略（変えない）」の印。None（空にする）と区別する。"""
    def __repr__(self) -> str:
        return "MISHITEI"


_MISHITEI = _Mishitei()


# ---------------------------------------------------------------------------
# 内部の部品
# ---------------------------------------------------------------------------
def _hizuke(v) -> str:
    if v is None or (isinstance(v, str) and not v.strip()):
        raise GyoumuError("SEIZOU_HIZUKE_FUSEI", hizuke="（空）")
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    try:
        return date.fromisoformat(str(v).strip()[:10].replace("/", "-")).isoformat()
    except ValueError as ex:
        raise GyoumuError("SEIZOU_HIZUKE_FUSEI", hizuke=v) from ex


def _suuryou(v) -> Decimal:
    try:
        q = D(v.replace(",", "").strip() if isinstance(v, str) else v)
    except Exception as ex:   # noqa: BLE001
        raise GyoumuError("SUURYOU_FUSEI", suuryou=v) from ex
    if not q.is_finite() or q <= 0:
        raise GyoumuError("SUURYOU_FUSEI", suuryou=v)
    return q


def _yuusendo(v) -> str:
    if v not in YUUSENDO_JUN:
        raise GyoumuError("MASTER_NASHI", taishou="優先度", cd=v)
    return v


def _d(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def kyou_of(timezone: str | None) -> date:
    """拠点の今日（拠点のタイムゾーンの暦日）。"""
    return to_local(utcnow(), timezone).date()


def kadoubi_tasu(d: date, n: int, hikadoubi: set) -> date:
    """d に稼働日を n 日足した日（d の翌日から数える。非稼働日＝hikadoubi。登録の無い日は稼働日）。n<=0 は d。"""
    i = 0
    while n > 0 and i < _MAX_NISSUU:
        d += timedelta(days=1)
        i += 1
        if d not in hikadoubi:
            n -= 1
    return d


def kadoubi_hiku(d: date, n: int, hikadoubi: set) -> date:
    """d から稼働日を n 日さかのぼった日（kadoubi_tasu の逆。その日から n 稼働日足すと d になる最も遅い日）。"""
    i = 0
    while n > 0 and i < _MAX_NISSUU:
        d -= timedelta(days=1)
        i += 1
        if d not in hikadoubi:
            n -= 1
    return d


def _nissuu(v) -> int:
    """標準LT（日。小数あり）を稼働日の日数に切り上げる。None は0日。"""
    if v is None:
        return 0
    x = D(v)
    return max(int(math.ceil(x)), 0) if x > 0 else 0


_BASE_SQL = """
SELECT s.seizou_shiji_id, s.seizou_shiji_no, s.houjin_id, s.kyoten_id, s.seihin_bop_id, s.hinmoku_id, s.shiji_suuryou,
       s.tani, s.nouki_bi, s.yuusendo_kbn, s.joutai_kbn AS hozon_joutai_kbn, s.juchu_meisai_id, s.gaibu_shiji_no,
       s.kanryou_riyuu, s.bikou, s.touroku_nichiji,
       h.houjin_cd, k.kyoten_cd, k.kyoten_mei, k.timezone, i.itm_cd, i.sub1, i.hinmoku_mei,
       bi.itm_cd AS bop_itm_cd, bi.sub1 AS bop_sub1, bi.hinmoku_mei AS bop_hinmoku_mei, b.han AS bop_han,
       j.juchu_no, jm.gyou_no
  FROM T_SEIZOU_SHIJI s
  JOIN M_HOUJIN h ON h.houjin_id = s.houjin_id
  JOIN M_KYOTEN k ON k.kyoten_id = s.kyoten_id
  JOIN M_HINMOKU i ON i.hinmoku_id = s.hinmoku_id
  JOIN M_SEIHIN_BOP b ON b.seihin_bop_id = s.seihin_bop_id
  JOIN M_HINMOKU bi ON bi.hinmoku_id = b.hinmoku_id
  LEFT JOIN T_JUCHU_MEISAI jm ON jm.juchu_meisai_id = s.juchu_meisai_id
  LEFT JOIN T_JUCHU j ON j.juchu_id = jm.juchu_id
 WHERE s.sakujo_flg = 0
"""


async def _shiji(db: Database, seizou_shiji_no: str) -> dict:
    r = await one(db, _BASE_SQL + " AND s.seizou_shiji_no = $1", [seizou_shiji_no])
    if not r:
        raise GyoumuError("MASTER_NASHI", taishou="製造指示", cd=seizou_shiji_no)
    return r


# 良品の完成（DESIGN_NOTES 218）：指示のロットのうち工程をすべて終えた良品（工程状態＝完了・不合格でない・在庫／輸送中／
# 出荷済／消費済。自分の工程の完了で投入として消費したロットは除く）は「今の数量＋後で外へ出た数量（出荷、別の変換への投入。
# 分割と、産出がこの指示に残る統合は内側の動きなので数えない）」、次の製品へ引き継いだロット（MAE_SEIZOU_SHIJI_ID）は
# 引継ぎの時点の受払の累計。どちらも数量が 0 より大きいものだけを数える。
_KANSEI_SQL = """
SELECT sid, tani, count(*) AS n, sum(q) AS q FROM (
  SELECT l.seizou_shiji_id AS sid, l.tani,
         l.genzai_suuryou - COALESCE((
           SELECT sum(u.zougen_suuryou) FROM T_LOT_UKEHARAI u
            WHERE u.lot_id = l.lot_id AND u.sakujo_flg = 0
              AND (u.ukeharai_kbn = 'SHIP'
                   OR (u.ukeharai_kbn = 'INPUT' AND u.hasseimoto_shubetsu_kbn = 'LOT_HENKAN' AND EXISTS (
                         SELECT 1 FROM T_LOT_HENKAN h
                          WHERE h.lot_henkan_id = u.hasseimoto_id AND h.joutai_kbn = 'CONFIRMED'
                            AND h.torikeshi_taishou_lot_henkan_id IS NULL AND h.henkan_shubetsu_kbn <> 'SPLIT'
                            AND NOT EXISTS (SELECT 1 FROM T_LOT_HENKAN_SHUTSURYOKU o JOIN T_LOT ol ON ol.lot_id = o.lot_id
                                             WHERE o.lot_henkan_id = h.lot_henkan_id AND o.sakujo_flg = 0
                                               AND ol.seizou_shiji_id = l.seizou_shiji_id))))), 0) AS q
    FROM T_LOT l
   WHERE l.seizou_shiji_id = ANY($1::bigint[]) AND l.sakujo_flg = 0 AND l.koutei_joutai_kbn = 'DONE'
     AND l.hinshitsu_joutai_kbn <> 'FAIL' AND l.butsuri_joutai_kbn IN ('STOCK', 'TRANSIT', 'SHIPPED', 'CONSUMED')
     AND (l.butsuri_joutai_kbn <> 'CONSUMED' OR NOT EXISTS (
           SELECT 1 FROM T_KOUTEI_JISSEKI_LOT x
             JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = x.koutei_jisseki_id AND j.joutai_kbn = 'DONE'
             JOIN T_LOT_HENKAN h ON h.koutei_jisseki_id = j.koutei_jisseki_id AND h.joutai_kbn = 'CONFIRMED'
                                AND h.torikeshi_taishou_lot_henkan_id IS NULL
             JOIN T_LOT_HENKAN_NYUURYOKU n ON n.lot_henkan_id = h.lot_henkan_id AND n.lot_id = x.lot_id AND n.sakujo_flg = 0
            WHERE x.lot_id = l.lot_id AND x.yakuwari_kbn = 'TARGET' AND x.sakujo_flg = 0))
  UNION ALL
  SELECT l.mae_seizou_shiji_id, l.tani,
         COALESCE((SELECT sum(u.zougen_suuryou) FROM T_LOT_UKEHARAI u
                    WHERE u.lot_id = l.lot_id AND u.sakujo_flg = 0
                      AND u.hassei_nichiji <= COALESCE(
                            (SELECT max(r.hassei_nichiji) FROM T_LOT_KOUTEI_RIREKI r
                              WHERE r.lot_id = l.lot_id AND r.jishou_kbn = 'HIKITSUGI' AND r.sakujo_flg = 0),
                            u.hassei_nichiji)), 0)
    FROM T_LOT l
   WHERE l.mae_seizou_shiji_id = ANY($1::bigint[]) AND l.sakujo_flg = 0
) k
WHERE q > 0
GROUP BY 1, 2 ORDER BY 1, 2
"""


def _ryou(m: dict[str, Decimal]) -> list[dict]:
    return [{"suuryou": q, "tani": t} for t, q in m.items()]


async def _progress(db: Database, rows: list[dict]) -> list[dict]:
    """rows（_BASE_SQL の行）に進み具合を足す（照会4回。指示の件数によらない）。着手分は製造指示充当から、内訳・仕掛・
    処置待ちの不良は今紐づいたロットから、良品の完成は _KANSEI_SQL、廃棄は受払（廃棄）から数える（DESIGN_NOTES 218）。"""
    ids = [r["seizou_shiji_id"] for r in rows]
    juutou: dict[int, dict[str, Decimal]] = {}
    live: dict[int, list[dict]] = {}
    kansei: dict[int, dict[str, Decimal]] = {}
    haiki: dict[int, dict[str, Decimal]] = {}
    if ids:
        arr = int_array(ids)
        for x in await db.query("""SELECT j.seizou_shiji_id, j.juutou_kbn, sum(j.suuryou) AS q FROM T_SEIZOU_SHIJI_JUUTOU j
                                     JOIN T_LOT l ON l.lot_id = j.lot_id AND l.sakujo_flg = 0
                                    WHERE j.seizou_shiji_id = ANY($1::bigint[]) AND j.sakujo_flg = 0
                                    GROUP BY 1, 2""", [arr]):
            juutou.setdefault(x["seizou_shiji_id"], {})[x["juutou_kbn"]] = D(x["q"])
        for x in await db.query("""SELECT l.seizou_shiji_id, l.butsuri_joutai_kbn, l.koutei_joutai_kbn, l.tani,
                                          (l.hinshitsu_joutai_kbn = 'FAIL') AS fail,
                                          count(*) AS n, sum(l.genzai_suuryou) AS q FROM T_LOT l
                                    WHERE l.seizou_shiji_id = ANY($1::bigint[]) AND l.sakujo_flg = 0 AND l.genzai_suuryou > 0
                                    GROUP BY 1, 2, 3, 4, 5 ORDER BY 1, 2, 3, 4, 5""", [arr]):
            live.setdefault(x["seizou_shiji_id"], []).append(x)
        for x in await db.query(_KANSEI_SQL, [arr]):
            m = kansei.setdefault(x["sid"], {})
            m[x["tani"]] = m.get(x["tani"], Decimal(0)) + D(x["q"])
        for x in await db.query("""SELECT l.seizou_shiji_id, l.tani, -sum(u.zougen_suuryou) AS q FROM T_LOT_UKEHARAI u
                                     JOIN T_LOT l ON l.lot_id = u.lot_id AND l.sakujo_flg = 0
                                    WHERE l.seizou_shiji_id = ANY($1::bigint[]) AND u.ukeharai_kbn = 'SCRAP' AND u.sakujo_flg = 0
                                    GROUP BY 1, 2 HAVING sum(u.zougen_suuryou) <> 0 ORDER BY 1, 2""", [arr]):
            haiki.setdefault(x["seizou_shiji_id"], {})[x["tani"]] = D(x["q"])
    for r in rows:
        sid = r["seizou_shiji_id"]
        shiji = D(r["shiji_suuryou"])
        ju = juutou.get(sid, {})
        hakkou, hikitsugi = ju.get("HAKKOU", Decimal(0)), ju.get("HIKITSUGI", Decimal(0))
        hk = hakkou + hikitsugi
        uchi = {"SHIKAKARI": {"lot_suu": 0, "suuryou": {}}, "YUSOU": {"lot_suu": 0, "suuryou": {}},
                "ZAIKO": {"lot_suu": 0, "suuryou": {}}}
        furyou = {"lot_suu": 0, "suuryou": {}}
        mikanryou = 0
        for x in live.get(sid, []):
            kbn = {"WIP": "SHIKAKARI", "TRANSIT": "YUSOU", "STOCK": "ZAIKO"}.get(x["butsuri_joutai_kbn"])
            if kbn:
                u = uchi[kbn]
                u["lot_suu"] += int(x["n"])
                u["suuryou"][x["tani"]] = u["suuryou"].get(x["tani"], Decimal(0)) + D(x["q"])
            if x["butsuri_joutai_kbn"] in ("WIP", "TRANSIT") and x["koutei_joutai_kbn"] in ("WAIT", "RUN"):
                mikanryou += int(x["n"])
            elif kbn and x["fail"]:
                # 処置の決まっていない不良（不合格のロット。手直し・特採・廃棄まで終わっていない。DESIGN_NOTES 218）
                furyou["lot_suu"] += int(x["n"])
                furyou["suuryou"][x["tani"]] = furyou["suuryou"].get(x["tani"], Decimal(0)) + D(x["q"])
        ks = kansei.get(sid, {})
        nagashi_owari = hk >= shiji and mikanryou == 0 and furyou["lot_suu"] == 0
        kanryou = nagashi_owari and bool(ks)
        st = r["hozon_joutai_kbn"]
        joutai = st if st in ("CLOSED", "CANCELLED") else ("DONE" if kanryou else "OPEN")
        if st == "CANCELLED":
            sh = "TORIKESHI"
        elif st == "CLOSED":
            sh = "UCHIKIRI"
        elif kanryou:
            sh = "KANRYOU"
        elif hk <= 0:
            sh = "MI_HAKKOU"
        elif hk < shiji:
            sh = "ICHIBU"
        elif nagashi_owari:
            sh = "RYOUHIN_NASHI"   # 流し終えたのに良品が1つも出来ていない（人が打切りで閉じる。DESIGN_NOTES 218）
        else:
            sh = "SHIKAKARI"
        r.update({"chakushu_suu": hk, "hakkou_suu": hakkou, "hikitsugi_suu": hikitsugi,
                  "mi_chakushu_suu": max(shiji - hk, Decimal(0)) if joutai == "OPEN" else Decimal(0),
                  "mikanryou_lot_suu": mikanryou, "joutai_kbn": joutai, "shinchoku": sh,
                  "uchiwake": {k: {"lot_suu": v["lot_suu"], "suuryou": _ryou(v["suuryou"])} for k, v in uchi.items()},
                  "kansei": _ryou(ks), "furyou": {"lot_suu": furyou["lot_suu"], "suuryou": _ryou(furyou["suuryou"])},
                  "haiki": _ryou(haiki.get(sid, {})),
                  # 指示数量との過不足（完成の単位が指示の単位だけのとき。換算はしない。DESIGN_NOTES 161・218）
                  "kabusoku": ks[r["tani"]] - shiji if ks and set(ks) == {r["tani"]} else None})
    return rows


async def _hikadoubi_map(db: Database, kyoten_ids, lo: date, hi: date) -> dict[int, set]:
    ids = list(dict.fromkeys(int(i) for i in kyoten_ids))
    out: dict[int, set] = {i: set() for i in ids}
    if ids:
        for x in await db.query("SELECT kyoten_id, hizuke FROM M_KYOTEN_CALENDAR WHERE kyoten_id = ANY($1::bigint[]) "
                                "AND hizuke BETWEEN $2::date AND $3::date AND kadoubi_flg = 0 AND sakujo_flg = 0",
                                [int_array(ids), lo.isoformat(), hi.isoformat()]):
            out[x["kyoten_id"]].add(_d(x["hizuke"]))
    return out


def _zan_text(r: dict) -> str:
    parts = []
    if r["mi_chakushu_suu"] > 0:
        parts.append(f"未着手 {norm(r['mi_chakushu_suu'])} {r['tani']}")
    n = r["mikanryou_lot_suu"]
    if n:
        parts.append(f"仕掛 {n} ロット")
    if r["furyou"]["lot_suu"]:
        parts.append(f"処置待ちの不良 {r['furyou']['lot_suu']} ロット")
    return "・".join(parts) or "—"


def _ryou_text(v: list[dict]) -> str:
    return "・".join(f"{norm(x['suuryou'])} {x['tani']}" for x in v)


async def _warnings(db: Database, rows: list[dict]) -> list[dict]:
    """_progress 済みの rows に警告・着手期限・今日を足す（照会はロット数・指示数によらず数回）。"""
    from .zaiko import tairyuu_info_many   # 循環 import を避ける
    for r in rows:
        r["kyou"] = kyou_of(r["timezone"])
        r["keikoku"] = []
        r["chakushu_kigen"] = None
        r["mikomi_bi"] = None
    if not rows:
        return rows
    bop_ids = {r["seihin_bop_id"] for r in rows}
    act = [r for r in rows if r["joutai_kbn"] == "OPEN"]
    lots = []
    if act:
        lots = await db.query(LOT_SELECT + """ AND l.seizou_shiji_id = ANY($1::bigint[]) AND l.genzai_suuryou > 0
                                               AND l.butsuri_joutai_kbn IN ('WIP', 'TRANSIT')
                                               AND l.koutei_joutai_kbn IN ('WAIT', 'RUN')
                                               AND l.genzai_bop_shiyou_kasho_id IS NOT NULL
                                               AND l.genzai_koutei_group_step_id IS NOT NULL
                                             ORDER BY l.genpinhyo_no""",
                              [int_array(r["seizou_shiji_id"] for r in act)])
        bop_ids |= {lot["seihin_bop_id"] for lot in lots if lot["seihin_bop_id"]}
    usages: dict[int, list[tuple[int, Decimal | None]]] = {}
    for u in await db.query("SELECT seihin_bop_id, shiyou_jun, hyoujun_lt FROM M_BOP_SHIYOU_KASHO "
                            "WHERE seihin_bop_id = ANY($1::bigint[]) AND sakujo_flg = 0 ORDER BY seihin_bop_id, shiyou_jun",
                            [int_array(bop_ids)]):
        usages.setdefault(u["seihin_bop_id"], []).append((u["shiyou_jun"], u["hyoujun_lt"]))
    kyou_all = [r["kyou"] for r in rows]
    nouki_all = [_d(r["nouki_bi"]) for r in rows]
    span = max([sum(_nissuu(lt) for _, lt in v) for v in usages.values()] or [0]) * 3 + 60
    hol = await _hikadoubi_map(db, {r["kyoten_id"] for r in rows},
                               min(kyou_all + nouki_all) - timedelta(days=span), max(kyou_all + nouki_all) + timedelta(days=span))
    # 仕掛のロットの残りの標準LT（いまの使用箇所の残り＋後の使用箇所の合計）
    by_shiji: dict[int, list[tuple[dict, int]]] = {}
    if lots:
        sis = await step_info_many(db, [(lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"]) for lot in lots])
        items = [(lot, sis[(lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])]) for lot in lots]
        infos = await tairyuu_info_many(db, items)
        for (lot, si), info in zip(items, infos):
            lt = D(si["hyoujun_lt"]) if si["hyoujun_lt"] is not None else Decimal(0)
            nokori = max(lt - D(info["keika_nissuu"]), Decimal(0))
            nokori += sum((D(x) for j, x in usages.get(lot["seihin_bop_id"], []) if j > si["shiyou_jun"] and x is not None),
                          Decimal(0))
            by_shiji.setdefault(lot["seizou_shiji_id"], []).append((lot, int(math.ceil(nokori))))
    for r in rows:
        if r["joutai_kbn"] != "OPEN":
            continue
        h = hol.get(r["kyoten_id"], set())
        kyou, nouki = r["kyou"], _d(r["nouki_bi"])
        lt_all = sum(_nissuu(x) for _, x in usages.get(r["seihin_bop_id"], []))
        kigen = kadoubi_hiku(nouki, lt_all, h)
        r["chakushu_kigen"] = kigen.isoformat()
        kei = []
        okure = nouki < kyou
        if okure:
            kei.append(GyoumuError("SEIZOU_NOUKI_OKURE", nouki_bi=nouki.isoformat(), zan=_zan_text(r)).to_dict())
        mikomi = [(kadoubi_tasu(kyou, n, h), lot) for lot, n in by_shiji.get(r["seizou_shiji_id"], [])]
        if mikomi:
            last, lot = max(mikomi, key=lambda x: (x[0], x[1]["genpinhyo_no"]))
            r["mikomi_bi"] = last.isoformat()
            if not okure and last > nouki:
                kei.append(GyoumuError("SEIZOU_OKURE_MIKOMI", genpinhyo_no=lot["genpinhyo_no"], mikomi_bi=last.isoformat(),
                                       nouki_bi=nouki.isoformat()).to_dict())
        if r["mi_chakushu_suu"] > 0 and kyou > kigen:
            kei.append(GyoumuError("SEIZOU_HAKKOU_OKURE", kigen_bi=kigen.isoformat(), nouki_bi=nouki.isoformat(), lt=lt_all,
                                   mi_chakushu=f"{norm(r['mi_chakushu_suu'])} {r['tani']}").to_dict())
        if r["shinchoku"] == "RYOUHIN_NASHI":
            kei.append(GyoumuError("SEIZOU_RYOUHIN_NASHI", chakushu=f"{norm(r['chakushu_suu'])} {r['tani']}",
                                   ushinai=f"（廃棄 {_ryou_text(r['haiki'])}）" if r["haiki"] else "").to_dict())
        for e in kei:
            e["detail"]["seizou_shiji_no"] = r["seizou_shiji_no"]
        r["keikoku"] = kei
    return rows


def _view(r: dict) -> dict:
    """一覧・詳細の1件（JSON にできる値）。"""
    return {"seizou_shiji_no": r["seizou_shiji_no"], "houjin_cd": r["houjin_cd"], "kyoten_cd": r["kyoten_cd"],
            "kyoten_mei": r["kyoten_mei"], "seihin_bop_id": r["seihin_bop_id"], "bop_itm_cd": r["bop_itm_cd"],
            "bop_sub1": r["bop_sub1"], "bop_hinmoku_mei": r["bop_hinmoku_mei"], "bop_han": r["bop_han"],
            "hinmoku_id": r["hinmoku_id"], "itm_cd": r["itm_cd"], "sub1": r["sub1"], "hinmoku_mei": r["hinmoku_mei"],
            "shiji_suuryou": D(r["shiji_suuryou"]), "tani": r["tani"], "nouki_bi": str(r["nouki_bi"])[:10],
            "yuusendo_kbn": r["yuusendo_kbn"], "joutai_kbn": r["joutai_kbn"], "hozon_joutai_kbn": r["hozon_joutai_kbn"],
            "shinchoku": r["shinchoku"], "chakushu_suu": r["chakushu_suu"], "hakkou_suu": r["hakkou_suu"],
            "hikitsugi_suu": r["hikitsugi_suu"], "mi_chakushu_suu": r["mi_chakushu_suu"],
            "mikanryou_lot_suu": r["mikanryou_lot_suu"], "uchiwake": r["uchiwake"], "kansei": r["kansei"],
            "furyou": r["furyou"], "haiki": r["haiki"], "kabusoku": r["kabusoku"],
            "juchu_no": r["juchu_no"], "gyou_no": r["gyou_no"], "gaibu_shiji_no": r["gaibu_shiji_no"],
            "kanryou_riyuu": r["kanryou_riyuu"], "bikou": r["bikou"], "kyou": r["kyou"].isoformat(),
            "chakushu_kigen": r["chakushu_kigen"], "mikomi_bi": r["mikomi_bi"], "keikoku": r["keikoku"]}


def _jun(r: dict):
    return (YUUSENDO_JUN.get(r["yuusendo_kbn"], 1), str(r["nouki_bi"])[:10], r["seizou_shiji_no"])


async def _bop_hinmoku(db: Database, seihin_bop_id: int, hinmoku_id: int) -> tuple[dict, dict]:
    """製品BOP（承認済）と発行する品目を genpinhyo.hakkou と同じに確かめる。戻り値 (bop, 品目)。"""
    bop = await one(db, """SELECT b.*, i.itm_cd FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                            WHERE b.seihin_bop_id = $1 AND b.sakujo_flg = 0""", [seihin_bop_id])
    if not bop:
        raise GyoumuError("MASTER_NASHI", taishou="製品BOP", cd=seihin_bop_id)
    if bop["joutai_kbn"] != "APPROVED":
        raise GyoumuError("BOP_MI_SHOUNIN", itm_cd=bop["itm_cd"], han=bop["han"])
    item = await one(db, "SELECT * FROM M_HINMOKU WHERE hinmoku_id = $1 AND sakujo_flg = 0", [hinmoku_id])
    if not item or item["houjin_id"] != bop["houjin_id"]:
        raise GyoumuError("MASTER_NASHI", taishou="品目", cd=hinmoku_id)
    usage = await first_usage(db, seihin_bop_id)
    step = await first_step_id(db, usage)
    w = await wariate(db, usage, step)
    allowed = [x["hinmoku_id"] for x in w["IN"] + w["OUT"]]
    if allowed and hinmoku_id not in allowed:
        raise GyoumuError("BOP_HINMOKU_CHIGAI", itm_cd=item["itm_cd"])
    si = await step_info(db, usage, step)
    bop["kitei_kyoten_id"] = si["jisshi_kyoten_id"]
    return bop, item


# ---------------------------------------------------------------------------
# 完了の見直し（ロットの状態・数量・発行を変える処理が呼ぶ）
# ---------------------------------------------------------------------------
async def joutai_minaoshi(db: Database, user: str, *, lot_ids=(), seizou_shiji_ids=()) -> list[str]:
    """ロット（lot_ids）が紐づく製造指示と seizou_shiji_ids の、保存した状態（未完了・完了）を数え直した状態に合わせる。

    完了＝指示数量まで着手し（発行・引継ぎ）、工程の残る仕掛（仕掛中か輸送中で、工程状態が待ち・着手中のロット）も
    処置待ちの不良（数量のある不合格のロット）も無く、良品が出来た（工程をすべて終えた良品か、次の製品へ引き継いだロットがある）。
    良品が出来ないまま流し終えた指示は未完了のまま（進み具合＝良品なし）。満たさなくなれば未完了に戻す。打切り・取消は変えない。
    呼び出し側のトランザクションの中で呼ぶ（DESIGN_NOTES 164・186・218）。
    戻り値: 状態を変えた製造指示番号の list
    """
    ids = {int(i) for i in seizou_shiji_ids if i is not None}
    lids = [int(i) for i in lot_ids if i is not None]
    if lids:
        ids |= {r["seizou_shiji_id"] for r in await db.query(
            "SELECT DISTINCT seizou_shiji_id FROM T_LOT WHERE lot_id = ANY($1::bigint[]) AND seizou_shiji_id IS NOT NULL",
            [int_array(lids)])}
    if not ids:
        return []
    rows = await db.query(_BASE_SQL + " AND s.seizou_shiji_id = ANY($1::bigint[]) AND s.joutai_kbn IN ('OPEN', 'DONE')",
                          [int_array(ids)])
    out = []
    for r in await _progress(db, rows):
        if r["joutai_kbn"] != r["hozon_joutai_kbn"]:
            await update(db, "T_SEIZOU_SHIJI", r["seizou_shiji_id"], {"joutai_kbn": r["joutai_kbn"]}, user, S_MINAOSHI)
            out.append(r["seizou_shiji_no"])
    return out


async def hakkou_kenshou(db: Database, seizou_shiji_no: str, *, seihin_bop_id: int, hinmoku_id: int, kyoten_id: int,
                         suuryou: Decimal) -> dict:
    """現品票の発行で指示を使えるか（genpinhyo.hakkou が呼ぶ）。未完了・製品BOP・品目・発行拠点が同じ・着手分＋今回 ≤ 指示数量。
    指示の製品BOP の版が後の承認で廃止になっていても、その版のまま発行できる（登録済みの指示は登録したときの版で作り切る。
    版の状態は genpinhyo.hakkou が確かめる。DESIGN_NOTES 219）。
    戻り値: 製造指示の行（seizou_shiji_id など）。例外: MASTER_NASHI, SEIZOU_SHIJI_JOUTAI, SEIZOU_SHIJI_FUICCHI, SEIZOU_SHIJI_CHOUKA"""
    r = (await _progress(db, [await _shiji(db, seizou_shiji_no)]))[0]
    if r["joutai_kbn"] != "OPEN":
        raise GyoumuError("SEIZOU_SHIJI_JOUTAI", seizou_shiji_no=seizou_shiji_no,
                          joutai=label("T_SEIZOU_SHIJI.JOUTAI_KBN", r["joutai_kbn"]))
    if r["seihin_bop_id"] != seihin_bop_id:
        b = await one(db, """SELECT i.itm_cd, i.sub1, b.han FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                              WHERE b.seihin_bop_id = $1""", [seihin_bop_id]) or {}
        raise GyoumuError("SEIZOU_SHIJI_FUICCHI", seizou_shiji_no=seizou_shiji_no, koumoku="製品BOP",
                          shiji=f"{r['bop_itm_cd']} 版{r['bop_han']}", shitei=f"{b.get('itm_cd', seihin_bop_id)} 版{b.get('han', '')}")
    if r["hinmoku_id"] != hinmoku_id:
        i = await one(db, "SELECT itm_cd FROM M_HINMOKU WHERE hinmoku_id = $1", [hinmoku_id]) or {}
        raise GyoumuError("SEIZOU_SHIJI_FUICCHI", seizou_shiji_no=seizou_shiji_no, koumoku="品目", shiji=r["itm_cd"],
                          shitei=i.get("itm_cd", hinmoku_id))
    if r["kyoten_id"] != kyoten_id:
        k = await get_kyoten(db, kyoten_id=kyoten_id)
        raise GyoumuError("SEIZOU_SHIJI_FUICCHI", seizou_shiji_no=seizou_shiji_no, koumoku="発行拠点", shiji=r["kyoten_cd"],
                          shitei=k["kyoten_cd"])
    nokori = D(r["shiji_suuryou"]) - r["chakushu_suu"]
    if D(suuryou) > nokori:
        raise GyoumuError("SEIZOU_SHIJI_CHOUKA", seizou_shiji_no=seizou_shiji_no, nokori=norm(max(nokori, Decimal(0))),
                          tani=r["tani"], suuryou=norm(D(suuryou)))
    return r


async def hikitsugi_kenshou(db: Database, seizou_shiji_no: str, *, lot: dict, seihin_bop_id: int) -> dict:
    """次の製品への引継ぎで指示を選べるか（koutei_jisseki.hikitsugi が呼ぶ。ロットの今の充当は外してから呼ぶ）。
    未完了・製品BOP が引継ぎ先と同じ・品目がロットの品目と同じ・製造拠点がロットの所在拠点と同じ・単位が同じ・
    着手分＋ロットの数量 ≤ 指示数量（DESIGN_NOTES 188）。指示の製品BOP の版が廃止になっていても、引継ぎ先がその版なら選べる
    （発行と同じく、登録済みの指示は登録したときの版で作り切る。廃止の版への引継ぎは指示を指定したときだけ。DESIGN_NOTES 219）。
    戻り値: 製造指示の行。例外: MASTER_NASHI, SEIZOU_SHIJI_JOUTAI, SEIZOU_SHIJI_FUICCHI, SEIZOU_HIKITSUGI_CHOUKA"""
    r = (await _progress(db, [await _shiji(db, seizou_shiji_no)]))[0]
    if r["joutai_kbn"] != "OPEN":
        raise GyoumuError("SEIZOU_SHIJI_JOUTAI", seizou_shiji_no=seizou_shiji_no,
                          joutai=label("T_SEIZOU_SHIJI.JOUTAI_KBN", r["joutai_kbn"]))
    chigai = None
    if r["seihin_bop_id"] != int(seihin_bop_id):
        b = await one(db, """SELECT i.itm_cd, b.han FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                              WHERE b.seihin_bop_id = $1""", [seihin_bop_id]) or {}
        chigai = ("製品BOP", f"{r['bop_itm_cd']} 版{r['bop_han']}", f"{b.get('itm_cd', seihin_bop_id)} 版{b.get('han', '')}")
    elif r["hinmoku_id"] != lot["hinmoku_id"]:
        chigai = ("品目", r["itm_cd"], lot.get("itm_cd") or lot["hinmoku_id"])
    elif r["kyoten_id"] != lot["shozai_kyoten_id"]:
        k = await get_kyoten(db, kyoten_id=lot["shozai_kyoten_id"])
        chigai = ("製造拠点", r["kyoten_cd"], k["kyoten_cd"])
    elif r["tani"] != lot["tani"]:
        chigai = ("単位", r["tani"], lot["tani"])
    if chigai:
        raise GyoumuError("SEIZOU_SHIJI_FUICCHI", seizou_shiji_no=seizou_shiji_no, koumoku=chigai[0], shiji=chigai[1],
                          shitei=chigai[2])
    nokori = D(r["shiji_suuryou"]) - r["chakushu_suu"]
    q = D(lot["genzai_suuryou"])
    if q > nokori:
        raise GyoumuError("SEIZOU_HIKITSUGI_CHOUKA", seizou_shiji_no=seizou_shiji_no, nokori=norm(max(nokori, Decimal(0))),
                          tani=r["tani"], genpinhyo_no=lot["genpinhyo_no"], suuryou=norm(q))
    return r


async def hikitsugi_shiji(db: Database, seihin_bop_ids, kyoten_ids) -> list[dict]:
    """引継ぎで選べる製造指示の候補の元（koutei_jisseki が引継ぎの候補に添える）：製品BOP・製造拠点が当たる未完了の指示を
    優先度→納期→番号の順に（照会5回）。ロットの品目・単位・数量での絞り込みは呼び出し側。
    戻り値: [{'seizou_shiji_id','seizou_shiji_no','seihin_bop_id','hinmoku_id','kyoten_id','tani','nouki_bi','yuusendo_kbn',
              'shiji_suuryou','chakushu_suu','nokori'}]"""
    bids = list({int(i) for i in seihin_bop_ids})
    kids = list({int(i) for i in kyoten_ids})
    if not bids or not kids:
        return []
    rows = await db.query(_BASE_SQL + """ AND s.joutai_kbn IN ('OPEN', 'DONE') AND s.seihin_bop_id = ANY($1::bigint[])
                                          AND s.kyoten_id = ANY($2::bigint[])""", [int_array(bids), int_array(kids)])
    rows = [r for r in await _progress(db, rows) if r["joutai_kbn"] == "OPEN"]
    rows.sort(key=_jun)
    return [{"seizou_shiji_id": r["seizou_shiji_id"], "seizou_shiji_no": r["seizou_shiji_no"], "seihin_bop_id": r["seihin_bop_id"],
             "hinmoku_id": r["hinmoku_id"], "kyoten_id": r["kyoten_id"], "tani": r["tani"], "nouki_bi": str(r["nouki_bi"])[:10],
             "yuusendo_kbn": r["yuusendo_kbn"], "shiji_suuryou": D(r["shiji_suuryou"]), "chakushu_suu": r["chakushu_suu"],
             "nokori": max(D(r["shiji_suuryou"]) - r["chakushu_suu"], Decimal(0))} for r in rows]


async def juutou(db: Database, user: str, shori: str, *, shiji: dict, lot: dict, kbn: str, suuryou, now=None) -> int:
    """製造指示にロットを充てた記録を足す（発行・引継ぎ。DESIGN_NOTES 187）。戻り値: 製造指示充当ID"""
    return await insert(db, "T_SEIZOU_SHIJI_JUUTOU", {
        "houjin_id": shiji["houjin_id"], "seizou_shiji_id": shiji["seizou_shiji_id"], "lot_id": lot["lot_id"],
        "juutou_kbn": kbn, "suuryou": D(suuryou), "tani": lot["tani"], "juutou_nichiji": now or utcnow()}, user, shori)


async def juutou_torikeshi(db: Database, user: str, shori: str, *, lot_id: int, seizou_shiji_id: int | None) -> bool:
    """ロットの引継ぎの充当（いまの指示への最も新しいもの）を論理削除する（引継ぎの取消・選び直し）。消したら True。"""
    if seizou_shiji_id is None:
        return False
    r = await one(db, """SELECT seizou_shiji_juutou_id FROM T_SEIZOU_SHIJI_JUUTOU
                          WHERE lot_id = $1 AND seizou_shiji_id = $2 AND juutou_kbn = 'HIKITSUGI' AND sakujo_flg = 0
                          ORDER BY seizou_shiji_juutou_id DESC LIMIT 1""", [lot_id, seizou_shiji_id])
    if not r:
        return False
    await update(db, "T_SEIZOU_SHIJI_JUUTOU", r["seizou_shiji_juutou_id"], {"sakujo_flg": 1}, user, shori)
    return True


async def juutou_ikou(db: Database) -> None:
    """製造指示充当の表が無かった版の DB を移す（migrate.UPGRADES。DESIGN_NOTES 187）。
    ①今の紐づけから発行の充当を作る（仕掛開始の発行履歴と、その発行の受払の数量。前の版の「発行済」と同じ数え方）。
    ②前の版で引継ぎにより指示を受け継いだロット（ロットの製品BOP が指示の製品BOP と違う）は指示から外し、前の指示に残す。
    ③未完了・完了の指示の完了を見直す。"""
    await db.execute("""INSERT INTO T_SEIZOU_SHIJI_JUUTOU (houjin_id, seizou_shiji_id, lot_id, juutou_kbn, suuryou, tani,
                                                          juutou_nichiji, tourokusha, touroku_shori, koushinsha, koushin_shori)
                        SELECT s.houjin_id, l.seizou_shiji_id, l.lot_id, 'HAKKOU', u.zougen_suuryou, l.tani, r.hakkou_nichiji,
                               r.tourokusha, $1, r.tourokusha, $1
                          FROM T_LOT l JOIN T_SEIZOU_SHIJI s ON s.seizou_shiji_id = l.seizou_shiji_id
                          JOIN T_GENPINHYO_HAKKOU_RIREKI r ON r.lot_id = l.lot_id AND r.hakkou_kbn = 'START' AND r.sakujo_flg = 0
                          JOIN T_LOT_UKEHARAI u ON u.hasseimoto_shubetsu_kbn = 'HAKKOU' AND u.hasseimoto_id = r.genpinhyo_hakkou_rireki_id
                           AND u.lot_id = l.lot_id AND u.sakujo_flg = 0
                         WHERE l.sakujo_flg = 0 AND u.zougen_suuryou > 0
                           AND NOT EXISTS (SELECT 1 FROM T_SEIZOU_SHIJI_JUUTOU j WHERE j.lot_id = l.lot_id
                                            AND j.juutou_kbn = 'HAKKOU' AND j.sakujo_flg = 0)""", [S_IKOU])
    for r in await db.query("""SELECT l.* FROM T_LOT l JOIN T_SEIZOU_SHIJI s ON s.seizou_shiji_id = l.seizou_shiji_id
                                WHERE l.seihin_bop_id IS DISTINCT FROM s.seihin_bop_id ORDER BY l.lot_id"""):
        await lot_koushin(db, "SYSTEM", S_IKOU, r["lot_id"],
                          {"mae_seizou_shiji_id": r["seizou_shiji_id"], "seizou_shiji_id": None}, ima=r)
    ids = [r["seizou_shiji_id"] for r in await db.query(
        "SELECT seizou_shiji_id FROM T_SEIZOU_SHIJI WHERE joutai_kbn IN ('OPEN', 'DONE') AND sakujo_flg = 0")]
    await joutai_minaoshi(db, "SYSTEM", seizou_shiji_ids=ids)


# ---------------------------------------------------------------------------
# 登録・変更・取消・打切り
# ---------------------------------------------------------------------------
async def touroku(db: Database, user: str, *, seihin_bop_id: int, hinmoku_id: int, suuryou, nouki_bi,
                  kyoten_cd: str | None = None, yuusendo: str = "NORMAL", juchu_no: str | None = None,
                  gyou_no: int | None = None, gaibu_shiji_no: str | None = None, bikou: str | None = None) -> dict:
    """製造指示を登録する（未完了）。

    引数:
        seihin_bop_id … 製品BOP（版）。承認済であること
        hinmoku_id    … 現品票で発行する品目（genpinhyo.hakkou と同じく、最初のステップの品目割当にあること。割当が無ければ不問）
        suuryou       … 指示数量（品目の基準単位。完成品の数への換算はしない）
        nouki_bi      … 納期（YYYY-MM-DD）
        kyoten_cd     … 製造拠点（現品票を発行する拠点）。省略時は最初のステップの実施拠点。製品BOPの法人の拠点であること
        yuusendo      … 優先度 HIGH 急ぎ／NORMAL 通常／LOW 低
        juchu_no・gyou_no … 受注明細から作ったとき（同じ法人の未完了の行）。品目・数量・納期は受注に合わせなくてよい
        gaibu_shiji_no・bikou … 任意
    記録: T_SEIZOU_SHIJI（番号 MO-<拠点>-<YYMMDD>-<連番>、状態＝未完了）
    戻り値: shousai と同じ形
    例外: BOP_MI_SHOUNIN, BOP_HINMOKU_CHIGAI, MASTER_NASHI, SUURYOU_FUSEI, SEIZOU_HIZUKE_FUSEI, SEIZOU_KYOTEN_FUSEI,
          SEIZOU_JUCHU_FUSEI
    """
    q = _suuryou(suuryou)
    nouki = _hizuke(nouki_bi)
    yuusendo = _yuusendo(yuusendo)
    async with db.transaction():
        bop, item = await _bop_hinmoku(db, seihin_bop_id, hinmoku_id)
        k = await get_kyoten(db, kyoten_cd) if kyoten_cd else await get_kyoten(db, kyoten_id=bop["kitei_kyoten_id"])
        if k["houjin_id"] != bop["houjin_id"]:
            raise GyoumuError("SEIZOU_KYOTEN_FUSEI", kyoten_cd=k["kyoten_cd"])
        meisai_id = None
        if juchu_no:
            m = await one(db, """SELECT m.juchu_meisai_id, m.joutai_kbn, j.houjin_id FROM T_JUCHU j
                                   JOIN T_JUCHU_MEISAI m ON m.juchu_id = j.juchu_id AND m.sakujo_flg = 0
                                  WHERE j.juchu_no = $1 AND m.gyou_no = $2 AND j.sakujo_flg = 0""", [juchu_no, gyou_no])
            if not m:
                raise GyoumuError("SEIZOU_JUCHU_FUSEI", juchu_no=juchu_no, gyou_no=gyou_no, riyuu="行がありません")
            if m["houjin_id"] != bop["houjin_id"]:
                raise GyoumuError("SEIZOU_JUCHU_FUSEI", juchu_no=juchu_no, gyou_no=gyou_no, riyuu="法人が違います")
            if m["joutai_kbn"] != "OPEN":
                raise GyoumuError("SEIZOU_JUCHU_FUSEI", juchu_no=juchu_no, gyou_no=gyou_no,
                                  riyuu=label("T_JUCHU_MEISAI.JOUTAI_KBN", m["joutai_kbn"]))
            meisai_id = m["juchu_meisai_id"]
        now = utcnow()
        no = await next_doc_no(db, "T_SEIZOU_SHIJI", "seizou_shiji_no", "MO", k, now)
        await insert(db, "T_SEIZOU_SHIJI", {
            "seizou_shiji_no": no, "houjin_id": bop["houjin_id"], "kyoten_id": k["kyoten_id"],
            "seihin_bop_id": seihin_bop_id, "hinmoku_id": hinmoku_id, "shiji_suuryou": q, "tani": item["kijun_tani"],
            "nouki_bi": nouki, "yuusendo_kbn": yuusendo, "joutai_kbn": "OPEN", "juchu_meisai_id": meisai_id,
            "gaibu_shiji_no": (gaibu_shiji_no or "").strip() or None, "bikou": (bikou or "").strip() or None},
            user, S_TOUROKU)
    return await shousai(db, no)


async def henkou(db: Database, user: str, seizou_shiji_no: str, *, suuryou=None, nouki_bi=None, yuusendo: str | None = None,
                 bikou=_MISHITEI, seihin_bop_id: int | None = None) -> dict:
    """指示数量・納期・優先度・備考・製品BOP の版を変える（未完了・完了のとき。None は変えない。備考は None で空にする）。
    数量は着手分（発行・引継ぎ）より少なくできない。数量を変えたら完了を見直す。
    製品BOP の版（seihin_bop_id）は未着手（着手分 0）の未完了の指示だけ、同じ製品の別の承認済の版へ付け替えられる。発行する品目が
    新しい版の最初のステップの品目割当に無ければ止める（DESIGN_NOTES 219。候補は han_tsukekae_kouho）。
    戻り値: shousai と同じ形。例外: SEIZOU_SHIJI_JOUTAI, SEIZOU_SUURYOU_KAGEN, SUURYOU_FUSEI, SEIZOU_HIZUKE_FUSEI,
          SEIZOU_HAN_HENKOU_FUKA（着手済み）, SEIZOU_HAN_FUSEI（別の製品）, BOP_MI_SHOUNIN, BOP_HINMOKU_CHIGAI"""
    async with db.transaction():
        r = (await _progress(db, [await _shiji(db, seizou_shiji_no)]))[0]
        if r["hozon_joutai_kbn"] not in ("OPEN", "DONE"):
            raise GyoumuError("SEIZOU_SHIJI_JOUTAI", seizou_shiji_no=seizou_shiji_no,
                              joutai=label("T_SEIZOU_SHIJI.JOUTAI_KBN", r["hozon_joutai_kbn"]))
        vals: dict = {}
        if seihin_bop_id is not None and int(seihin_bop_id) != r["seihin_bop_id"]:
            vals["seihin_bop_id"] = await _han_tsukekae_kenshou(db, r, int(seihin_bop_id))
        if suuryou is not None:
            q = _suuryou(suuryou)
            if q < r["chakushu_suu"]:
                raise GyoumuError("SEIZOU_SUURYOU_KAGEN", suuryou=norm(q), chakushu=norm(r["chakushu_suu"]))
            vals["shiji_suuryou"] = q
        if nouki_bi is not None:
            vals["nouki_bi"] = _hizuke(nouki_bi)
        if yuusendo is not None:
            vals["yuusendo_kbn"] = _yuusendo(yuusendo)
        if not isinstance(bikou, _Mishitei):
            vals["bikou"] = (bikou or "").strip() or None
        if vals:
            await update(db, "T_SEIZOU_SHIJI", r["seizou_shiji_id"], vals, user, S_HENKOU)
            await joutai_minaoshi(db, user, seizou_shiji_ids=[r["seizou_shiji_id"]])
    return await shousai(db, seizou_shiji_no)


async def _han_tsukekae_kenshou(db: Database, r: dict, seihin_bop_id: int) -> int:
    """未着手の指示（_BASE_SQL の行＋進み具合）を製品BOP の別の版へ付け替えられるか（DESIGN_NOTES 219）。戻り値: seihin_bop_id"""
    if r["chakushu_suu"] > 0 or r["hozon_joutai_kbn"] != "OPEN":
        raise GyoumuError("SEIZOU_HAN_HENKOU_FUKA", seizou_shiji_no=r["seizou_shiji_no"], chakushu=norm(r["chakushu_suu"]),
                          tani=r["tani"])
    ima = await one(db, "SELECT hinmoku_id FROM M_SEIHIN_BOP WHERE seihin_bop_id = $1", [r["seihin_bop_id"]])
    b = await one(db, """SELECT b.hinmoku_id, b.han, i.itm_cd FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                          WHERE b.seihin_bop_id = $1 AND b.sakujo_flg = 0""", [seihin_bop_id])
    if not b:
        raise GyoumuError("MASTER_NASHI", taishou="製品BOP", cd=seihin_bop_id)
    if b["hinmoku_id"] != ima["hinmoku_id"]:
        raise GyoumuError("SEIZOU_HAN_FUSEI", han=b["han"], itm_cd=b["itm_cd"], seizou_shiji_no=r["seizou_shiji_no"],
                          shiji_itm_cd=r["bop_itm_cd"])
    await _bop_hinmoku(db, seihin_bop_id, r["hinmoku_id"])   # 承認済・発行する品目が最初のステップにあるか
    return seihin_bop_id


async def han_tsukekae_kouho(db: Database, seizou_shiji_no: str) -> list[dict]:
    """製造指示の製品BOP の版を付け替えられる先（henkou の seihin_bop_id。DESIGN_NOTES 219）：同じ製品の承認済の版のうち、
    今の版でなく、発行する品目が最初のステップの品目割当にあるもの（割当が無ければ不問）。指示が未完了で未着手（着手分 0）の
    ときだけ。戻り値: [{'seihin_bop_id','han','tekiyou_kaishi_bi'}]（版の新しい順。付け替えられなければ空）"""
    r = (await _progress(db, [await _shiji(db, seizou_shiji_no)]))[0]
    if r["chakushu_suu"] > 0 or r["hozon_joutai_kbn"] != "OPEN":
        return []
    rows = await db.query("""SELECT b.seihin_bop_id, b.han, b.tekiyou_kaishi_bi FROM M_SEIHIN_BOP b
                              WHERE b.hinmoku_id = (SELECT hinmoku_id FROM M_SEIHIN_BOP WHERE seihin_bop_id = $1)
                                AND b.joutai_kbn = 'APPROVED' AND b.sakujo_flg = 0 AND b.seihin_bop_id <> $1
                              ORDER BY b.han DESC""", [r["seihin_bop_id"]])
    out = []
    for b in rows:
        try:
            await _bop_hinmoku(db, b["seihin_bop_id"], r["hinmoku_id"])
        except GyoumuError:
            continue
        out.append({"seihin_bop_id": b["seihin_bop_id"], "han": b["han"],
                    "tekiyou_kaishi_bi": str(b["tekiyou_kaishi_bi"])[:10] if b["tekiyou_kaishi_bi"] else None})
    return out


async def torikeshi(db: Database, user: str, seizou_shiji_no: str, *, riyuu: str | None = None) -> dict:
    """取消（ロットを1つも充てていない〈発行・引継ぎ〉・紐づいたロットも無い未完了の指示だけ）。戻り値: shousai と同じ形。
    例外: SEIZOU_SHIJI_JOUTAI, SEIZOU_TORIKESHI_FUKA"""
    async with db.transaction():
        r = await _shiji(db, seizou_shiji_no)
        if r["hozon_joutai_kbn"] != "OPEN":
            raise GyoumuError("SEIZOU_SHIJI_JOUTAI", seizou_shiji_no=seizou_shiji_no,
                              joutai=label("T_SEIZOU_SHIJI.JOUTAI_KBN", r["hozon_joutai_kbn"]))
        if await one(db, """SELECT 1 AS x FROM T_LOT WHERE seizou_shiji_id = $1 AND sakujo_flg = 0
                             UNION ALL SELECT 1 FROM T_SEIZOU_SHIJI_JUUTOU WHERE seizou_shiji_id = $1 AND sakujo_flg = 0
                             LIMIT 1""", [r["seizou_shiji_id"]]):
            raise GyoumuError("SEIZOU_TORIKESHI_FUKA", seizou_shiji_no=seizou_shiji_no)
        await update(db, "T_SEIZOU_SHIJI", r["seizou_shiji_id"],
                     {"joutai_kbn": "CANCELLED", "kanryou_riyuu": (riyuu or "").strip() or None}, user, S_TORIKESHI)
    return await shousai(db, seizou_shiji_no)


async def uchikiri(db: Database, user: str, seizou_shiji_no: str, *, riyuu: str) -> dict:
    """打切り（未完了の指示の残りを止める。理由は必須）。紐づいたロットはそのまま（仕掛は作り続けられる）。
    戻り値: shousai と同じ形。例外: SEIZOU_SHIJI_JOUTAI, SEIZOU_RIYUU_NASHI"""
    if not (riyuu or "").strip():
        raise GyoumuError("SEIZOU_RIYUU_NASHI")
    async with db.transaction():
        r = await _shiji(db, seizou_shiji_no)
        if r["hozon_joutai_kbn"] != "OPEN":
            raise GyoumuError("SEIZOU_SHIJI_JOUTAI", seizou_shiji_no=seizou_shiji_no,
                              joutai=label("T_SEIZOU_SHIJI.JOUTAI_KBN", r["hozon_joutai_kbn"]))
        await update(db, "T_SEIZOU_SHIJI", r["seizou_shiji_id"], {"joutai_kbn": "CLOSED", "kanryou_riyuu": riyuu.strip()},
                     user, S_UCHIKIRI)
    return await shousai(db, seizou_shiji_no)


# ---------------------------------------------------------------------------
# 一覧・詳細・候補
# ---------------------------------------------------------------------------
async def ichiran(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None,
                  joutai_kbn: str | None = "OPEN", keikoku_nomi: bool = False, limit: int | None = 200) -> list[dict]:
    """製造指示の一覧（優先度 急ぎ→通常→低、納期の早い順、番号順）。進み具合・警告つき。

    引数: joutai_kbn＝OPEN 未完了（既定）／DONE 完了／CLOSED 打切り／CANCELLED 取消／None 全部。未完了・完了はロットから
          数え直した状態で絞る。keikoku_nomi＝警告のあるものだけ。limit＝返す件数（None は切らない）。絞ってから切る（DESIGN_NOTES 158）
    戻り値: [{'seizou_shiji_no','houjin_cd','kyoten_cd','kyoten_mei','seihin_bop_id','bop_itm_cd','bop_sub1','bop_hinmoku_mei','bop_han',
              'hinmoku_id','itm_cd','sub1','hinmoku_mei','shiji_suuryou','tani','nouki_bi','yuusendo_kbn',
              'joutai_kbn'（数え直した状態）,'hozon_joutai_kbn'（表の状態）,'shinchoku'（SEIZOU_SHINCHOKU のコード）,
              'chakushu_suu'（着手分＝発行分＋引継ぎ分）,'hakkou_suu'（発行分）,'hikitsugi_suu'（引継ぎ分）,
              'mi_chakushu_suu'（未着手。未完了のときだけ）,'mikanryou_lot_suu'（工程の残る仕掛のロット数）,
              'uchiwake': {'SHIKAKARI'|'YUSOU'|'ZAIKO': {'lot_suu','suuryou': [{'suuryou','tani'}]}},
              'kansei'（良品の完成。工程をすべて終えた良品と次の製品へ引き継いだ分。出荷・消費の後も減らない）: [{'suuryou','tani'}],
              'furyou'（処置待ちの不良＝不合格のロット）: {'lot_suu','suuryou': [{'suuryou','tani'}]},
              'haiki'（廃棄した数量）: [{'suuryou','tani'}],
              'kabusoku'（完成 − 指示数量。完成の単位が指示の単位だけのとき。ほかは None）,
              'juchu_no','gyou_no','gaibu_shiji_no','kanryou_riyuu','bikou','kyou'（製造拠点の今日）,'chakushu_kigen','mikomi_bi',
              'keikoku': [GyoumuError.to_dict()（WARN。detail に seizou_shiji_no）]}]
    """
    if joutai_kbn is not None and joutai_kbn not in JOUTAI_SHITEI:
        raise GyoumuError("MASTER_NASHI", taishou="状態", cd=joutai_kbn)
    hozon = {"OPEN": ["OPEN", "DONE"], "DONE": ["OPEN", "DONE"], "CLOSED": ["CLOSED"], "CANCELLED": ["CANCELLED"]}.get(
        joutai_kbn or "", None)
    rows = await db.query(_BASE_SQL + """ AND ($1::text IS NULL OR h.houjin_cd = $1) AND ($2::text IS NULL OR k.kyoten_cd = $2)
                                          AND ($3::text[] IS NULL OR s.joutai_kbn = ANY($3::text[]))""",
                          [houjin_cd, kyoten_cd, "{" + ",".join(hozon) + "}" if hozon else None])
    rows = await _progress(db, rows)
    if joutai_kbn in ("OPEN", "DONE"):
        rows = [r for r in rows if r["joutai_kbn"] == joutai_kbn]
    rows = await _warnings(db, rows)
    if keikoku_nomi:
        rows = [r for r in rows if r["keikoku"]]
    rows.sort(key=_jun)
    if limit is not None:
        rows = rows[:int(limit)]
    return [_view(r) for r in rows]


async def shousai(db: Database, seizou_shiji_no: str) -> dict:
    """製造指示1件（ichiran の1行と同じ項目＋紐づいたロット・充てたロットと工程別の仕掛、引き継げる在庫）。

    戻り値: ichiran の行 ＋ {'lots': [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','butsuri_joutai_kbn',
              'hinshitsu_joutai_kbn','koutei_joutai_kbn','horyuu_flg','shozai_kyoten_cd','step_no','koutei_mei',
              'juutou_kbn'（この指示に充てた区分 HAKKOU 発行／HIKITSUGI 引継ぎ。受け継いだだけのロットは None）,
              'genzai'（いまこの指示に紐づいている。False＝次の製品へ引き継いで外れた）,
              'hakkou'（juutou_kbn が発行）,'mikanryou'（工程の残る仕掛）}]（今紐づくロットを先に、数量のあるロットを先に、現品票番号順）,
             'koutei_betsu': [{'koutei_cd','koutei_mei','step_no','lot_suu','suuryou': [{'suuryou','tani'}]}]（工程の残る仕掛の、いまの工程ごと）,
             'hikitsugi_lots': hikitsugi_dekiru_lots の戻り値（未完了で未着手が残るときだけ。ほかは []）}
    """
    r = (await _warnings(db, await _progress(db, [await _shiji(db, seizou_shiji_no)])))[0]
    out = _view(r)
    sid = r["seizou_shiji_id"]
    kbn = {x["lot_id"]: x["juutou_kbn"] for x in await db.query(
        "SELECT lot_id, juutou_kbn FROM T_SEIZOU_SHIJI_JUUTOU WHERE seizou_shiji_id = $1 AND sakujo_flg = 0 "
        "ORDER BY seizou_shiji_juutou_id", [sid])}
    lots = await db.query(LOT_SELECT + """ AND (l.seizou_shiji_id = $1 OR l.lot_id = ANY($2::bigint[]))
                          ORDER BY (l.seizou_shiji_id IS NOT DISTINCT FROM $1) DESC, (l.genzai_suuryou > 0) DESC,
                                   l.genpinhyo_no""", [sid, int_array(kbn)])
    sis = await step_info_many(db, [(x["genzai_bop_shiyou_kasho_id"], x["genzai_koutei_group_step_id"]) for x in lots
                                    if x["genzai_bop_shiyou_kasho_id"] and x["genzai_koutei_group_step_id"]])
    rows, betsu = [], {}
    for x in lots:
        si = sis.get((x["genzai_bop_shiyou_kasho_id"], x["genzai_koutei_group_step_id"]))
        genzai = x["seizou_shiji_id"] == sid
        mikan = genzai and D(x["genzai_suuryou"]) > 0 and x["butsuri_joutai_kbn"] in ("WIP", "TRANSIT") and \
            x["koutei_joutai_kbn"] in ("WAIT", "RUN")
        rows.append({"genpinhyo_no": x["genpinhyo_no"], "itm_cd": x["itm_cd"], "sub1": x["sub1"], "hinmoku_mei": x["hinmoku_mei"],
                     "suuryou": D(x["genzai_suuryou"]), "tani": x["tani"], "butsuri_joutai_kbn": x["butsuri_joutai_kbn"],
                     "hinshitsu_joutai_kbn": x["hinshitsu_joutai_kbn"], "koutei_joutai_kbn": x["koutei_joutai_kbn"],
                     "horyuu_flg": x["horyuu_flg"], "shozai_kyoten_cd": x["shozai_kyoten_cd"],
                     "step_no": si["step_no"] if si else None, "koutei_mei": si["koutei_mei"] if si else None,
                     "juutou_kbn": kbn.get(x["lot_id"]), "genzai": genzai, "hakkou": kbn.get(x["lot_id"]) == "HAKKOU",
                     "mikanryou": mikan})
        if mikan and si:
            key = (si["shiyou_jun"], si["step_no"], si["koutei_cd"])
            b = betsu.setdefault(key, {"koutei_cd": si["koutei_cd"], "koutei_mei": si["koutei_mei"], "step_no": si["step_no"],
                                       "lot_suu": 0, "suuryou": {}})
            b["lot_suu"] += 1
            b["suuryou"][x["tani"]] = b["suuryou"].get(x["tani"], Decimal(0)) + D(x["genzai_suuryou"])
    out["lots"] = rows
    out["koutei_betsu"] = [{**b, "suuryou": [{"suuryou": q, "tani": t} for t, q in b["suuryou"].items()]}
                           for _k, b in sorted(betsu.items(), key=lambda kv: kv[0])]
    out["hikitsugi_lots"] = await hikitsugi_dekiru_lots(db, r) if r["joutai_kbn"] == "OPEN" and r["mi_chakushu_suu"] > 0 else []
    return out


async def hikitsugi_dekiru_lots(db: Database, r: dict) -> list[dict]:
    """製造指示（_BASE_SQL の行＋進み具合）に引継ぎで充てられる在庫のロット：製造拠点にある、指示の品目・単位の在庫で、
    前の製品BOP の工程がすべて終わり（次の製品が未定）、次の製品の候補に指示の製品BOP があるもの（DESIGN_NOTES 188）。
    戻り値: [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','horyuu_flg','hinshitsu_joutai_kbn',
              'tariru'（数量 ≤ 未着手）,'erabenai'（不合格・保留中）}]（足りるものを先に、現品票番号順）"""
    from .koutei_jisseki import _hikitsugi_info_many   # 循環 import を避ける
    lots = await db.query(LOT_SELECT + """ AND l.shozai_kyoten_id = $1 AND l.hinmoku_id = $2 AND l.tani = $3
                                           AND l.butsuri_joutai_kbn = 'STOCK' AND l.koutei_joutai_kbn = 'DONE'
                                           AND l.seihin_bop_id IS NOT NULL AND l.genzai_suuryou > 0
                                         ORDER BY l.genpinhyo_no""", [r["kyoten_id"], r["hinmoku_id"], r["tani"]])
    infos = await _hikitsugi_info_many(db, lots, shiji=False)
    zan = r["mi_chakushu_suu"]
    out = []
    for lt in lots:
        info = infos.get(lt["lot_id"])
        if not info or info["joutai"] != "MACHI" or not any(c["seihin_bop_id"] == r["seihin_bop_id"] for c in info["kouho"]):
            continue
        out.append({"genpinhyo_no": lt["genpinhyo_no"], "itm_cd": lt["itm_cd"], "sub1": lt["sub1"],
                    "hinmoku_mei": lt["hinmoku_mei"], "suuryou": D(lt["genzai_suuryou"]), "tani": lt["tani"],
                    "horyuu_flg": lt["horyuu_flg"], "hinshitsu_joutai_kbn": lt["hinshitsu_joutai_kbn"],
                    "tariru": D(lt["genzai_suuryou"]) <= zan,
                    "erabenai": bool(lt["horyuu_flg"]) or lt["hinshitsu_joutai_kbn"] == "FAIL"})
    out.sort(key=lambda x: (not x["tariru"] or x["erabenai"], x["genpinhyo_no"]))
    return out


async def hakkou_kouho(db: Database, kyoten_cd: str) -> list[dict]:
    """現品票発行の画面で選べる製造指示：この拠点の未完了で未着手が残るもの（優先度→納期→番号の順）。
    戻り値: ichiran の行と同じ形"""
    return [r for r in await ichiran(db, kyoten_cd=kyoten_cd, joutai_kbn="OPEN", limit=None) if r["mi_chakushu_suu"] > 0]


async def mi_chakushu_kensuu(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None) -> int:
    """未着手（発行・引継ぎのどちらもしていない分）が残る未完了の製造指示の件数（ホームの業務の流れの件数）。"""
    rows = await db.query(_BASE_SQL + """ AND s.joutai_kbn IN ('OPEN', 'DONE') AND ($1::text IS NULL OR h.houjin_cd = $1)
                                          AND ($2::text IS NULL OR k.kyoten_cd = $2)""", [houjin_cd, kyoten_cd])
    return sum(1 for r in await _progress(db, rows) if r["joutai_kbn"] == "OPEN" and r["mi_chakushu_suu"] > 0)


async def bop_kouho(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """登録の画面で選べる製品BOP（承認済）と、発行できる品目・既定の製造拠点。
    戻り値: [{'seihin_bop_id','itm_cd','sub1','hinmoku_mei','han','kitei_kyoten_cd',
              'hinmoku': [{'hinmoku_id','itm_cd','sub1','hinmoku_mei','kijun_tani'}]}]"""
    bops = await db.query("""SELECT b.seihin_bop_id, i.itm_cd, i.sub1, i.hinmoku_mei, b.han, b.hinmoku_id, b.houjin_id
                               FROM M_SEIHIN_BOP b JOIN M_HOUJIN h ON h.houjin_id = b.houjin_id
                               JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                              WHERE b.sakujo_flg = 0 AND b.joutai_kbn = 'APPROVED' AND ($1::text IS NULL OR h.houjin_cd = $1)
                              ORDER BY i.itm_cd, i.sub1, b.han""", [houjin_cd])
    out = []
    for b in bops:
        try:
            usage = await first_usage(db, b["seihin_bop_id"])
            step = await first_step_id(db, usage)
        except GyoumuError:
            continue
        w = await wariate(db, usage, step)
        si = await step_info(db, usage, step)
        hin = {x["hinmoku_id"]: x for x in w["IN"] + w["OUT"]}
        if not hin:
            x = await one(db, "SELECT * FROM M_HINMOKU WHERE hinmoku_id = $1", [b["hinmoku_id"]])
            hin = {x["hinmoku_id"]: x}
        out.append({"seihin_bop_id": b["seihin_bop_id"], "itm_cd": b["itm_cd"], "sub1": b["sub1"], "hinmoku_mei": b["hinmoku_mei"],
                    "han": b["han"], "kitei_kyoten_cd": si["jisshi_kyoten_cd"],
                    "hinmoku": [{"hinmoku_id": h["hinmoku_id"], "itm_cd": h["itm_cd"], "sub1": h["sub1"],
                                 "hinmoku_mei": h["hinmoku_mei"], "kijun_tani": h["kijun_tani"]} for h in hin.values()]})
    return out


async def juchu_kara(db: Database, juchu_no: str, gyou_no: int) -> dict:
    """受注明細から製造指示を作るときの初期値（画面が使う。決めるのは人）。

    戻り値: {'juchu_no','gyou_no','houjin_cd','kyoten_cd'（受注の出荷拠点）,'hinmoku_id','itm_cd','sub1','hinmoku_mei','tani',
             'nouki_bi','fusoku'（引当待ち − この行から作った未完了の指示の未着手・工程の残る仕掛のロット数量〈不合格のロットは
                                   除く〉。0以上。良品なしの指示・処置待ちの不良は見込まない。DESIGN_NOTES 218）,
             'bop': [{'seihin_bop_id','itm_cd','sub1','han'}]（受注の品目を作る承認済の製品BOP）,
             'shiji': [この行から作った製造指示（juchu_meisai_betsu の形）]}
    例外: MASTER_NASHI, SEIZOU_JUCHU_FUSEI
    """
    from . import juchu   # 循環 import を避ける
    j = await juchu._juchu(db, juchu_no)
    m = (await juchu._meisai_rows(db, j["juchu_id"], int(gyou_no)))[0]
    if m["joutai_kbn"] != "OPEN":
        raise GyoumuError("SEIZOU_JUCHU_FUSEI", juchu_no=juchu_no, gyou_no=gyou_no,
                          riyuu=label("T_JUCHU_MEISAI.JOUTAI_KBN", m["joutai_kbn"]))
    s = (await juchu._suu_map(db, [m["juchu_meisai_id"]]))[m["juchu_meisai_id"]]
    _zan, mi = juchu._zan(m, s)
    shiji = (await juchu_meisai_betsu(db, [m["juchu_meisai_id"]])).get(m["juchu_meisai_id"], [])
    machi = sum((x["mi_chakushu_suu"] + x["mikanryou_suu"] for x in shiji if x["joutai_kbn"] == "OPEN" and x["tani"] == m["tani"]),
                Decimal(0))
    bops = await db.query("""SELECT b.seihin_bop_id, i.itm_cd, i.sub1, b.han FROM M_SEIHIN_BOP b
                               JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                              WHERE b.hinmoku_id = $1 AND b.joutai_kbn = 'APPROVED' AND b.sakujo_flg = 0
                              ORDER BY b.han DESC""", [m["hinmoku_id"]])
    return {"juchu_no": juchu_no, "gyou_no": m["gyou_no"], "houjin_cd": j["houjin_cd"], "kyoten_cd": j["kyoten_cd"],
            "hinmoku_id": m["hinmoku_id"], "itm_cd": m["itm_cd"], "sub1": m["sub1"], "hinmoku_mei": m["hinmoku_mei"],
            "tani": m["tani"], "nouki_bi": str(m["nouki_bi"])[:10], "fusoku": max(mi - machi, Decimal(0)),
            "bop": bops, "shiji": shiji}


async def juchu_meisai_betsu(db: Database, meisai_ids) -> dict[int, list[dict]]:
    """受注明細ごとの、その行から作った製造指示（取消を含む。番号順）。
    戻り値: {受注明細ID: [{'seizou_shiji_no','joutai_kbn','shinchoku','shiji_suuryou','tani','chakushu_suu','mi_chakushu_suu',
                           'mikanryou_suu'（工程の残る仕掛のロットの数量。指示と同じ単位の分。不合格のロットは除く）,
                           'kansei','furyou','haiki','kabusoku'（ichiran と同じ）,'nouki_bi'}]}"""
    ids = [int(i) for i in meisai_ids]
    if not ids:
        return {}
    rows = await _progress(db, await db.query(_BASE_SQL + " AND s.juchu_meisai_id = ANY($1::bigint[]) ORDER BY s.seizou_shiji_no",
                                              [int_array(ids)]))
    mikan: dict[int, Decimal] = {}
    if rows:
        for x in await db.query("""SELECT l.seizou_shiji_id, sum(l.genzai_suuryou) AS q FROM T_LOT l
                                     JOIN T_SEIZOU_SHIJI s ON s.seizou_shiji_id = l.seizou_shiji_id AND s.tani = l.tani
                                    WHERE l.seizou_shiji_id = ANY($1::bigint[]) AND l.sakujo_flg = 0 AND l.genzai_suuryou > 0
                                      AND l.butsuri_joutai_kbn IN ('WIP', 'TRANSIT') AND l.koutei_joutai_kbn IN ('WAIT', 'RUN')
                                      AND l.hinshitsu_joutai_kbn <> 'FAIL'
                                    GROUP BY 1""", [int_array(r["seizou_shiji_id"] for r in rows)]):
            mikan[x["seizou_shiji_id"]] = D(x["q"])
    out: dict[int, list[dict]] = {}
    for r in rows:
        out.setdefault(r["juchu_meisai_id"], []).append(
            {"seizou_shiji_no": r["seizou_shiji_no"], "joutai_kbn": r["joutai_kbn"], "shinchoku": r["shinchoku"],
             "shiji_suuryou": D(r["shiji_suuryou"]), "tani": r["tani"], "chakushu_suu": r["chakushu_suu"],
             "mi_chakushu_suu": r["mi_chakushu_suu"], "mikanryou_suu": mikan.get(r["seizou_shiji_id"], Decimal(0)),
             "kansei": r["kansei"], "furyou": r["furyou"], "haiki": r["haiki"], "kabusoku": r["kabusoku"],
             "nouki_bi": str(r["nouki_bi"])[:10]})
    return out
