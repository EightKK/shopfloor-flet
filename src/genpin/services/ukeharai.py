"""受払表（数量）：拠点×工程グループ×工程×品目×単位ごとの 期首残・受（受入・産出・前工程から・移動入）・
払（投入・出荷・廃棄・次工程へ・移動出）・棚卸調整・期末残、と輸送中。行を選んだときの時系列の明細と CSV。

- 列は受払区分→列の対応表 RETSU の1か所で決める。集計・CSV・画面・月次締めはこの表を読んで列を作る
  （新しい区分は RETSU に1行足せば列が増える）。金額の評価規則（KINGAKU_KISOKU）は段階3（総平均）で使う。
- 受払は T_LOT_UKEHARAI、工程の割り当てと工程間の振替は T_LOT_KOUTEI_RIREKI、拠点間の移動は T_IDOU_DENPYOU から
  再現する（_ukeharai_events）。日は拠点のタイムゾーンの暦日。集計は Python で行う。
- 分割・統合は明細には出し、集計では相殺する（列 BUNKATSU は表示しない。正味は0）。数量0の受払は出さない。
- kingaku=True で金額（総平均。services/genka_keisan.py）も出す。期間は1か月（初日〜末日）だけ。
- 開始日より前に締めた月があれば、その締めのロットの状態（T_GETSUJI_SHIME_LOT）を起点にし、起点より後の受払・遷移・移動
  だけを読む（_kiten・_shori。結果は全期間から作ったものと同じ）。
判断は docs/DESIGN_NOTES.md 102〜107（金額は 108〜117、起点は 143〜147）。
"""
from __future__ import annotations

import csv
import io
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from genpin.db.base import D, Database, norm, one, parse_ts, to_local
from genpin.schema.codes import label
from ._common import int_array
from .errors import GyoumuError

# ---------------------------------------------------------------------------
# 受払区分 → 列の対応表（将来の受注・引当・返品などは、ここに1行足す）
# ---------------------------------------------------------------------------
# 側（gawa）
GAWA = {"ZAN": "残高", "UKE": "受", "HARAI": "払", "CHOUSEI": "調整", "SOUSAI": "相殺", "SANKOU": "参考"}
# 金額の評価規則（段階3の総平均・締めで使う。販売単価とは混ぜない）
KINGAKU_KISOKU = {
    "KURIKOSHI": "前月の締めの期末金額を繰り越す",
    "UKEIRE_TANKA": "受入で入れた単価（T_UKEIRE.UKEIRE_TANKA）",
    "GENKA_KEISAN": "原価計算で決まる（投入の金額＋加工費を産出数量の比で配る）",
    "MAE_KOUTEI_HEIKIN": "前の工程の平均単価（払い出した工程の評価のまま）",
    "MOTO_HEIKIN": "元拠点の平均単価",
    "KAKOUHI": "工数×賃率（数量0・金額だけ）",
    "HEIKIN": "その月の総平均単価",
    "SOUSAI": "相殺（元のロットの評価のまま。正味0）",
    "ZANDAKA": "期首＋受−払±調整（端数はここで吸収）",
}

# cd＝列キー（T_GETSUJI_SHIME_MEISAI.RETSU_CD）、fugou＝残高への符号（列の値×符号を足すと期末残。0＝残高・参考の列）、
# kbn＝この列に入る実の受払区分（UKEHARAI_KBN）。擬似区分は kbn なし。suuryou_hyouji／kingaku_hyouji＝表に出すか。
RETSU: list[dict] = [
    {"cd": "KISHU", "mei": "期首残", "gawa": "ZAN", "fugou": 0, "kingaku": "KURIKOSHI", "kbn": None,
     "suuryou_hyouji": True, "kingaku_hyouji": True},
    {"cd": "UKEIRE", "mei": "受入", "gawa": "UKE", "fugou": 1, "kingaku": "UKEIRE_TANKA", "kbn": "RECEIPT",
     "suuryou_hyouji": True, "kingaku_hyouji": True},
    {"cd": "SANSHUTSU", "mei": "産出", "gawa": "UKE", "fugou": 1, "kingaku": "GENKA_KEISAN", "kbn": "OUTPUT",
     "suuryou_hyouji": True, "kingaku_hyouji": True},
    {"cd": "KOUTEI_KARA", "mei": "前工程から", "gawa": "UKE", "fugou": 1, "kingaku": "MAE_KOUTEI_HEIKIN", "kbn": None,
     "suuryou_hyouji": True, "kingaku_hyouji": True},
    {"cd": "IDOU_IRI", "mei": "移動入", "gawa": "UKE", "fugou": 1, "kingaku": "MOTO_HEIKIN", "kbn": None,
     "suuryou_hyouji": True, "kingaku_hyouji": True},
    {"cd": "KAKOUHI", "mei": "加工費", "gawa": "UKE", "fugou": 1, "kingaku": "KAKOUHI", "kbn": None,
     "suuryou_hyouji": False, "kingaku_hyouji": True},
    {"cd": "TOUNYUU", "mei": "投入", "gawa": "HARAI", "fugou": -1, "kingaku": "HEIKIN", "kbn": "INPUT",
     "suuryou_hyouji": True, "kingaku_hyouji": True},
    {"cd": "SHUKKA", "mei": "出荷", "gawa": "HARAI", "fugou": -1, "kingaku": "HEIKIN", "kbn": "SHIP",
     "suuryou_hyouji": True, "kingaku_hyouji": True},
    {"cd": "HAIKI", "mei": "廃棄", "gawa": "HARAI", "fugou": -1, "kingaku": "HEIKIN", "kbn": "SCRAP",
     "suuryou_hyouji": True, "kingaku_hyouji": True},
    {"cd": "KOUTEI_E", "mei": "次工程へ", "gawa": "HARAI", "fugou": -1, "kingaku": "HEIKIN", "kbn": None,
     "suuryou_hyouji": True, "kingaku_hyouji": True},
    {"cd": "IDOU_DE", "mei": "移動出", "gawa": "HARAI", "fugou": -1, "kingaku": "HEIKIN", "kbn": None,
     "suuryou_hyouji": True, "kingaku_hyouji": True},
    {"cd": "TANAOROSHI", "mei": "棚卸調整", "gawa": "CHOUSEI", "fugou": 1, "kingaku": "HEIKIN", "kbn": "ADJUST",
     "suuryou_hyouji": True, "kingaku_hyouji": True},
    {"cd": "BUNKATSU", "mei": "分割・統合", "gawa": "SOUSAI", "fugou": 1, "kingaku": "SOUSAI", "kbn": None,
     "suuryou_hyouji": False, "kingaku_hyouji": False},
    {"cd": "KIMATSU", "mei": "期末残", "gawa": "ZAN", "fugou": 0, "kingaku": "ZANDAKA", "kbn": None,
     "suuryou_hyouji": True, "kingaku_hyouji": True},
    {"cd": "YUSOUCHUU", "mei": "輸送中", "gawa": "SANKOU", "fugou": 0, "kingaku": "MOTO_HEIKIN", "kbn": None,
     "suuryou_hyouji": True, "kingaku_hyouji": True},
]
RETSU_BY_CD = {r["cd"]: r for r in RETSU}
KBN_RETSU = {r["kbn"]: r["cd"] for r in RETSU if r["kbn"]}   # 実の受払区分 → 列キー
# 受払・残高の計算に入る列（期首・期末・輸送中を除く）
DOUKI_RETSU = [r["cd"] for r in RETSU if r["fugou"]]
# 発生元の種別（実の HASSEIMOTO_SHUBETSU_KBN に、擬似の受払の発生元を足したもの）
HASSEIMOTO_GIJI = {"KOUTEI_RIREKI": "工程の移り", "IDOU": "移動伝票", "KOUTEI_JISSEKI": "工程実績"}


def retsu_teigi(*, kingaku: bool = False) -> list[dict]:
    """表に出す列の定義（RETSU の表示順。kingaku=True なら金額の列として出すもの）。

    戻り値: [{'cd','mei','gawa','gawa_mei','fugou','kingaku','kingaku_mei'}]
    """
    key = "kingaku_hyouji" if kingaku else "suuryou_hyouji"
    return [{"cd": r["cd"], "mei": r["mei"], "gawa": r["gawa"], "gawa_mei": GAWA[r["gawa"]], "fugou": r["fugou"],
             "kingaku": r["kingaku"], "kingaku_mei": KINGAKU_KISOKU[r["kingaku"]]} for r in RETSU if r[key]]


def kimatsu_keisan(kishu: Decimal, retsu: dict) -> Decimal:
    """期首残＋受−払±調整（相殺の列も含める）。retsu＝{列キー: 列の値}（払は正の数）。"""
    return D(kishu) + sum((RETSU_BY_CD[cd]["fugou"] * D(retsu.get(cd, 0)) for cd in DOUKI_RETSU), Decimal(0))


# ---------------------------------------------------------------------------
# 起点（月次締めロット T_GETSUJI_SHIME_LOT。DESIGN_NOTES 143〜）
# ---------------------------------------------------------------------------
_KITEN = True                      # 起点を使う（False＝いつも全期間から。テストで全期間からの計算と比べるときに切る）
KITEN_HABA = timedelta(hours=14)   # 起点の日時＝締めた月の翌月1日 0:00 を UTC+14 で見た時刻（どの拠点の暦でも翌月の前）
_KENSUU: Counter = Counter()       # 内部の計数：読んだ受払（ukeharai）・遷移履歴（rireki）・移動伝票（idou）の件数
_UTC_MIN = datetime.min.replace(tzinfo=timezone.utc)


def kiten_nichiji(nengetsu: str) -> datetime:
    """締めた月 nengetsu（'YYYY-MM'）の起点の日時（UTC）。この時刻より前の受払・遷移・移動が締めの状態に入っている。"""
    y, m = int(nengetsu[:4]), int(nengetsu[5:7])
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return datetime(y, m, 1, tzinfo=timezone.utc) - KITEN_HABA


class _St:
    """ロットの再現中の状態。step＝今のステップ（工程グループ内ステップID）、done＝そのステップを終えて工程を離れた
    （在庫になった）。kyoten＝所在拠点（出発で移動先になる）。bal＝受払の累計。transit＝輸送中の数量、de＝その移動出。"""
    __slots__ = ("kyoten", "step", "done", "bal", "born", "transit", "de")

    def __init__(self):
        self.kyoten = None
        self.step = None
        self.done = False
        self.bal = Decimal(0)
        self.born = False
        self.transit = None
        self.de = None


async def _kiten(db: Database, houjin_id: int | None, made: str) -> dict | None:
    """法人の締めのうち、月が made（'YYYY-MM'）以前で最も新しいものの起点。締めが無い・起点を使わないときは None。

    戻り値: {'getsuji_shime_id','nengetsu','snap'（締め日時。この後に登録・変更された起点より前の取引は全期間から再現）,
             't'（起点の日時）,'lots': {ロットID: T_GETSUJI_SHIME_LOT の行}}
    """
    if not _KITEN or houjin_id is None:
        return None
    s = await one(db, """SELECT getsuji_shime_id, shime_nengetsu, shime_nichiji FROM T_GETSUJI_SHIME
                          WHERE houjin_id = $1 AND shime_nengetsu <= $2 AND sakujo_flg = 0
                          ORDER BY shime_nengetsu DESC LIMIT 1""", [houjin_id, made])
    if not s:
        return None
    lots = {r["lot_id"]: r for r in await db.query(
        "SELECT * FROM T_GETSUJI_SHIME_LOT WHERE getsuji_shime_id = $1 AND sakujo_flg = 0 ORDER BY getsuji_shime_lot_id",
        [s["getsuji_shime_id"]])}
    return {"getsuji_shime_id": s["getsuji_shime_id"], "nengetsu": s["shime_nengetsu"], "snap": parse_ts(s["shime_nichiji"]),
            "t": kiten_nichiji(s["shime_nengetsu"]), "lots": lots}


_UKE_SQL = """
        SELECT u.lot_ukeharai_id, u.shoyuu_houjin_id, u.lot_id, u.hinmoku_id, u.kyoten_id, u.ukeharai_kbn, u.zougen_suuryou,
               u.hasseimoto_shubetsu_kbn, u.hasseimoto_id, u.hassei_nichiji, u.touroku_nichiji, l.genpinhyo_no, l.tani,
               h.lot_henkan_id, h.lot_henkan_no, h.henkan_shubetsu_kbn, h.koutei_jisseki_id,
               h.torikeshi_taishou_lot_henkan_id, j.koutei_jisseki_no, j.koutei_group_step_id AS j_step_id,
               j.lot_id AS j_lot_id,
               COALESCE(h.lot_henkan_no, ui.ukeire_no, s.shukka_no, f.futekigou_no, t.tanaoroshi_no,
                        CASE WHEN u.hasseimoto_shubetsu_kbn = 'HAKKOU' THEN l.genpinhyo_no END) AS hasseimoto_no
          FROM T_LOT_UKEHARAI u
          JOIN T_LOT l ON l.lot_id = u.lot_id
          LEFT JOIN T_LOT_HENKAN h ON u.hasseimoto_shubetsu_kbn = 'LOT_HENKAN' AND h.lot_henkan_id = u.hasseimoto_id
          LEFT JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = h.koutei_jisseki_id
          LEFT JOIN T_UKEIRE ui ON u.hasseimoto_shubetsu_kbn IN ('UKEIRE', 'UKEIRE_TORIKESHI') AND ui.ukeire_id = u.hasseimoto_id
          LEFT JOIN T_SHUKKA s ON u.hasseimoto_shubetsu_kbn IN ('SHUKKA', 'SHUKKA_TORIKESHI') AND s.shukka_id = u.hasseimoto_id
          LEFT JOIN T_FUTEKIGOU f ON u.hasseimoto_shubetsu_kbn = 'FUTEKIGOU' AND f.futekigou_id = u.hasseimoto_id
          LEFT JOIN T_TANAOROSHI t ON u.hasseimoto_shubetsu_kbn = 'TANAOROSHI' AND t.tanaoroshi_id = u.hasseimoto_id
         WHERE u.sakujo_flg = 0 AND ($1::bigint IS NULL OR u.shoyuu_houjin_id = $1) {w}
         ORDER BY u.hassei_nichiji, u.lot_ukeharai_id"""
_RIREKI_SQL = """
        SELECT r.lot_koutei_rireki_id, r.lot_id, r.koutei_group_step_id, r.jishou_kbn, r.koutei_jisseki_id, r.kyoten_id,
               r.hassei_nichiji, r.touroku_nichiji, r.touroku_shori, j.koutei_jisseki_no, j.koutei_group_step_id AS j_step_id
          FROM T_LOT_KOUTEI_RIREKI r LEFT JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = r.koutei_jisseki_id
         WHERE r.sakujo_flg = 0 AND ($1::bigint IS NULL OR r.houjin_id = $1) {w}
         ORDER BY r.hassei_nichiji, r.lot_koutei_rireki_id"""
_IDOU_SQL = """
        SELECT d.idou_denpyou_id, d.idou_denpyou_no, d.lot_id, d.idou_moto_kyoten_id, d.idou_saki_kyoten_id,
               d.shuppatsu_nichiji, d.touchaku_nichiji, d.joutai_kbn, d.touroku_nichiji, d.koushin_nichiji
          FROM T_IDOU_DENPYOU d
         WHERE d.sakujo_flg = 0 AND d.joutai_kbn <> 'CANCELLED' AND d.shuppatsu_nichiji IS NOT NULL
           AND ($1::bigint IS NULL OR d.houjin_id = $1) {w}
         ORDER BY d.shuppatsu_nichiji, d.idou_denpyou_id"""


async def _tsunagari(db: Database, lots: set) -> set:
    """分割・統合（入力の位置を出力が引き継ぐ）でつながるロットをすべて足す。"""
    out, new = set(lots), set(lots)
    while new:
        rows = await db.query("""
            SELECT DISTINCT x.lot_id FROM (SELECT lot_henkan_id, lot_id FROM T_LOT_HENKAN_NYUURYOKU
                                           UNION ALL SELECT lot_henkan_id, lot_id FROM T_LOT_HENKAN_SHUTSURYOKU) x
              JOIN T_LOT_HENKAN h ON h.lot_henkan_id = x.lot_henkan_id AND h.henkan_shubetsu_kbn IN ('SPLIT', 'MERGE')
             WHERE x.lot_henkan_id IN (SELECT lot_henkan_id FROM T_LOT_HENKAN_NYUURYOKU WHERE lot_id = ANY($1::bigint[])
                                       UNION SELECT lot_henkan_id FROM T_LOT_HENKAN_SHUTSURYOKU WHERE lot_id = ANY($1::bigint[]))""",
                              [int_array(sorted(new))])
        new = {r["lot_id"] for r in rows} - out
        out |= new
    return out


async def _saigen_lot(db: Database, houjin_id: int, kiten: dict, uke: list, rireki: list, idou: list,
                      idou_by: dict) -> set:
    """起点の状態を使えず、全期間の受払から再現するロット（DESIGN_NOTES 145）。
    ①起点の状態で全期間と指定したもの ②起点より前の日時の受払・遷移履歴が締めの後に登録・変更された
    ③起点より前に出発・到着した移動伝票が締めの後に登録・変更された（起点で輸送中の伝票が起点の後に着いたのは除く）
    ④起点で輸送中の伝票が見つからない ⑤起点に無い（数量0で外した）のに起点より前の取引がある、と
    ①〜⑤と分割・統合でつながるロット。"""
    T, snap, lots = kiten["t"], kiten["snap"], kiten["lots"]
    R = {lid for lid, r in lots.items() if r["zenkikan_flg"]}
    for r in await db.query("""SELECT lot_id FROM T_LOT_UKEHARAI WHERE shoyuu_houjin_id = $1 AND hassei_nichiji < $2
                                  AND GREATEST(touroku_nichiji, koushin_nichiji) > $3
                               UNION SELECT lot_id FROM T_LOT_KOUTEI_RIREKI WHERE houjin_id = $1 AND hassei_nichiji < $2
                                  AND GREATEST(touroku_nichiji, koushin_nichiji) > $3""", [houjin_id, T, snap]):
        R.add(r["lot_id"])
    for r in await db.query("""SELECT idou_denpyou_id, lot_id, touchaku_nichiji, joutai_kbn, touroku_nichiji, sakujo_flg
                                 FROM T_IDOU_DENPYOU WHERE houjin_id = $1 AND GREATEST(touroku_nichiji, koushin_nichiji) > $3
                                  AND (shuppatsu_nichiji < $2 OR touchaku_nichiji < $2)""", [houjin_id, T, snap]):
        k = lots.get(r["lot_id"])
        ok = (k is not None and k["yusou_suuryou"] is not None and k["idou_denpyou_id"] == r["idou_denpyou_id"]
              and r["sakujo_flg"] == 0 and r["joutai_kbn"] != "CANCELLED" and parse_ts(r["touroku_nichiji"]) <= snap
              and (r["touchaku_nichiji"] is None or parse_ts(r["touchaku_nichiji"]) >= T))
        if not ok:
            R.add(r["lot_id"])
    for lid, k in lots.items():
        if k["yusou_suuryou"] is not None and k["idou_denpyou_id"] not in idou_by:
            R.add(lid)
    cand = ({r["lot_id"] for r in uke} | {r["lot_id"] for r in rireki} | {r["lot_id"] for r in idou}) - set(lots) - R
    if cand:
        for r in await db.query("""SELECT lot_id FROM T_LOT_UKEHARAI WHERE lot_id = ANY($1::bigint[]) AND hassei_nichiji < $2
                                      AND sakujo_flg = 0
                                   UNION SELECT lot_id FROM T_LOT_KOUTEI_RIREKI WHERE lot_id = ANY($1::bigint[])
                                      AND hassei_nichiji < $2 AND sakujo_flg = 0
                                   UNION SELECT lot_id FROM T_IDOU_DENPYOU WHERE lot_id = ANY($1::bigint[])
                                      AND shuppatsu_nichiji < $2 AND sakujo_flg = 0""", [int_array(sorted(cand)), T]):
            R.add(r["lot_id"])
    return await _tsunagari(db, R) if R else R


def _ev(key, retsu, q, t, touroku, lot_id, genpinhyo_no, seq, **kw) -> dict:
    """受払イベントの dict（_ukeharai_events の項目）。"""
    e = {"key": key, "houjin_id": key[0], "kyoten_id": key[1], "hinmoku_id": key[2], "tani": key[3],
         "koutei_group_cd": key[4], "koutei_cd": key[5], "koutei_group_step_id": None, "retsu_cd": retsu,
         "suuryou": q, "hassei_nichiji": t, "touroku_nichiji": touroku, "lot_id": lot_id,
         "genpinhyo_no": genpinhyo_no, "hasseimoto_shubetsu_kbn": None, "hasseimoto_id": None,
         "hasseimoto_no": None, "ukeharai_kbn": None, "lot_ukeharai_id": None, "lot_henkan_id": None,
         "henkan_shubetsu_kbn": None, "torikeshi": False, "koutei_jisseki_id": None, "koutei_jisseki_no": None,
         "jishou_kbn": None, "idou_denpyou_id": None, "aite_kyoten_id": None, "shuppatsu_nichiji": None,
         "touchaku_nichiji": None, "saki_key": None, "bunkatsu_tougou": False, "seq": seq}
    e.update(kw)
    return e


async def _load(db: Database, houjin_id: int | None, kiten: dict | None = None) -> dict:
    """再現の材料。kiten（_kiten の戻り値）があれば、起点より後の受払・遷移履歴・移動伝票と、全期間から再現するロットの
    起点より前のものだけを読み、ほかのロットは起点の状態（kiten_st・kiten_zan・kiten_de）から始める。"""
    p = [houjin_id]
    out = {"kiten_st": {}, "kiten_zan": {}, "kiten_contrib": {}, "kiten_de": [], "kiten_idou": [], "saigen": set()}
    if kiten is None:
        uke = await db.query(_UKE_SQL.format(w=""), p)
        rireki = await db.query(_RIREKI_SQL.format(w=""), p)
        idou = await db.query(_IDOU_SQL.format(w=""), p)
    else:
        T = kiten["t"]
        uke = await db.query(_UKE_SQL.format(w="AND u.hassei_nichiji >= $2"), [houjin_id, T])
        rireki = await db.query(_RIREKI_SQL.format(w="AND r.hassei_nichiji >= $2"), [houjin_id, T])
        idou = await db.query(_IDOU_SQL.format(w="AND d.shuppatsu_nichiji >= $2"), [houjin_id, T])
        tr = sorted({r["idou_denpyou_id"] for r in kiten["lots"].values()
                     if r["yusou_suuryou"] is not None and r["idou_denpyou_id"]})
        idou_by = {r["idou_denpyou_id"]: r for r in await db.query(
            _IDOU_SQL.format(w="AND d.idou_denpyou_id = ANY($2::bigint[])"), [houjin_id, int_array(tr)])} if tr else {}
        R = await _saigen_lot(db, houjin_id, kiten, uke, rireki, idou, idou_by)
        out["saigen"] = R
        if R:
            ids = int_array(sorted(R))
            w = "AND {c}.hassei_nichiji < $2 AND {c}.lot_id = ANY($3::bigint[])"
            uke = sorted(uke + await db.query(_UKE_SQL.format(w=w.format(c="u")), [houjin_id, T, ids]),
                         key=lambda r: (parse_ts(r["hassei_nichiji"]), r["lot_ukeharai_id"]))
            rireki = sorted(rireki + await db.query(_RIREKI_SQL.format(w=w.format(c="r")), [houjin_id, T, ids]),
                            key=lambda r: (parse_ts(r["hassei_nichiji"]), r["lot_koutei_rireki_id"]))
            idou = sorted(idou + await db.query(_IDOU_SQL.format(w="AND d.shuppatsu_nichiji < $2 AND d.lot_id = ANY($3::bigint[])"),
                                                [houjin_id, T, ids]),
                          key=lambda r: (parse_ts(r["shuppatsu_nichiji"]), r["idou_denpyou_id"]))
        tsukau = {k["idou_denpyou_id"] for lid, k in kiten["lots"].items() if lid not in R and k["yusou_suuryou"] is not None}
        out["kiten_idou"] = [x for i, x in idou_by.items() if i in tsukau]
        _KENSUU["idou"] += len(out["kiten_idou"])
    _KENSUU["ukeharai"] += len(uke)
    _KENSUU["rireki"] += len(rireki)
    _KENSUU["idou"] += len(idou)
    lots = {r["lot_id"]: r for r in await db.query(
        "SELECT lot_id, shoyuu_houjin_id, hinmoku_id, tani, genpinhyo_no FROM T_LOT "
        "WHERE ($1::bigint IS NULL OR shoyuu_houjin_id = $1)", p)}
    jids = sorted({r["koutei_jisseki_id"] for r in uke if r["koutei_jisseki_id"]})
    targets = {(r["koutei_jisseki_id"], r["lot_id"]) for r in await db.query(
        "SELECT koutei_jisseki_id, lot_id FROM T_KOUTEI_JISSEKI_LOT WHERE yakuwari_kbn = 'TARGET' "
        "AND koutei_jisseki_id = ANY($1::bigint[]) "
        "UNION SELECT koutei_jisseki_id, lot_id FROM T_KOUTEI_JISSEKI WHERE koutei_jisseki_id = ANY($1::bigint[])",
        [int_array(jids)])} if jids else set()
    rl = sorted({r["lot_id"] for r in rireki})
    ng = {r["lot_id"] for r in await db.query(
        "SELECT DISTINCT lot_id FROM T_LOT_HENKAN_SHUTSURYOKU WHERE shutsuryoku_kbn = 'NG' AND sakujo_flg = 0 "
        "AND lot_id = ANY($1::bigint[])", [int_array(rl)])} if rl else set()
    hids = sorted({r["lot_henkan_id"] for r in uke if r["lot_henkan_id"] and r["henkan_shubetsu_kbn"] in ("SPLIT", "MERGE")})
    oya: dict[int, int] = {}
    if hids:
        for r in await db.query("""SELECT i.lot_henkan_id, i.lot_id FROM T_LOT_HENKAN_NYUURYOKU i
                                     JOIN T_LOT_HENKAN h ON h.lot_henkan_id = i.lot_henkan_id
                                    WHERE h.henkan_shubetsu_kbn IN ('SPLIT','MERGE') AND i.sakujo_flg = 0
                                      AND i.lot_henkan_id = ANY($1::bigint[])
                                    ORDER BY i.lot_henkan_nyuuryoku_id""", [int_array(hids)]):
            oya.setdefault(r["lot_henkan_id"], r["lot_id"])
    steps = {r["koutei_group_step_id"]: r for r in await db.query(
        """SELECT s.koutei_group_step_id, s.step_no, g.koutei_group_cd, p.koutei_cd
             FROM M_KOUTEI_GROUP_STEP s JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = s.koutei_group_id
             JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id""")}
    if kiten is not None:   # 起点の状態（全期間から再現するロットを除く）
        idou_k = {x["idou_denpyou_id"]: x for x in out["kiten_idou"]}
        for lid, r in kiten["lots"].items():
            if lid in out["saigen"]:
                continue
            s = _St()
            s.kyoten, s.step, s.done = r["kyoten_id"], r["koutei_group_step_id"], bool(r["koutei_shuuryou_flg"])
            s.bal, s.born = D(r["suuryou"]), bool(r["ukeharai_ari_flg"])
            s.transit = D(r["yusou_suuryou"]) if r["yusou_suuryou"] is not None else None
            key = (r["houjin_id"], r["kyoten_id"], r["hinmoku_id"], r["tani"], r["koutei_group_cd"], r["koutei_cd"])
            q = s.bal - (s.transit if s.transit is not None else Decimal(0))
            out["kiten_contrib"][lid] = {key: q} if q != 0 else {}
            if q != 0:
                out["kiten_zan"][key] = out["kiten_zan"].get(key, Decimal(0)) + q
            if s.transit is not None:
                x = idou_k[r["idou_denpyou_id"]]
                moto = (r["houjin_id"], r["idou_moto_kyoten_id"], r["hinmoku_id"], r["tani"],
                        r["idou_moto_koutei_group_cd"] or "", r["idou_moto_koutei_cd"] or "")
                t0 = parse_ts(x["shuppatsu_nichiji"])
                s.de = _ev(moto, "IDOU_DE", -s.transit, t0, parse_ts(x["touroku_nichiji"]), lid,
                           (lots.get(lid) or {}).get("genpinhyo_no"), -1 - len(out["kiten_de"]),
                           hasseimoto_shubetsu_kbn="IDOU", hasseimoto_id=x["idou_denpyou_id"],
                           hasseimoto_no=x["idou_denpyou_no"], idou_denpyou_id=x["idou_denpyou_id"],
                           shuppatsu_nichiji=t0, touchaku_nichiji=parse_ts(x["touchaku_nichiji"]),
                           aite_kyoten_id=x["idou_saki_kyoten_id"], saki_key=(moto[0], x["idou_saki_kyoten_id"]) + moto[2:],
                           koutei_group_step_id=None if s.done else s.step, kiten=True,
                           yusou_nengetsu=r["yusou_nengetsu"])
                out["kiten_de"].append(s.de)
            out["kiten_st"][lid] = s
    return {"uke": uke, "rireki": rireki, "idou": idou, "lots": lots, "targets": targets, "ng": ng, "oya": oya,
            "steps": steps, **out}


async def _ukeharai_events(db: Database, *, houjin_id: int | None = None) -> list[dict]:
    """受払イベント列（全期間から。発生順）。内容と規則は _shori。"""
    return (await _shori(db, houjin_id=houjin_id))["events"]


async def _shori(db: Database, *, houjin_id: int | None = None, kiten: dict | None = None,
                 toraeru: tuple | list = ()) -> dict:
    """受払イベント列（発生順）。実の受払（T_LOT_UKEHARAI）に、遷移履歴から再現した工程間の振替（前工程から／次工程へ）と
    移動伝票の移動出／移動入を足したもの。数量0は出さない。houjin_id＝ロットの所有法人で絞る（省略は全部）。

    kiten（_kiten の戻り値）：起点（締めた月の終わりのロットの状態）から始め、起点より後のイベントだけを作る（起点の状態を
      使えないロットは全期間から。DESIGN_NOTES 143〜146）。起点より前の分は戻り値の kiten_zan（行ごとの数量）と
      kiten_de（起点で輸送中のロットの移動出。期首にはもう入っている）。どちらの作り方でも起点より後のイベントは同じ。
    toraeru＝[日時]：その日時（より前のイベントまで）のロットの状態を取る（月次締めで保存する。toraeta に入る）。

    戻り値: {'events': [イベント],'kiten_zan': {行のキー: Decimal},'kiten_de': [イベント],
             'toraeta': {日時: {ロットID: 状態の dict}}}
    イベント（dict）: 'key'＝行のキー (houjin_id, kyoten_id, hinmoku_id, tani, koutei_group_cd, koutei_cd)、
      'houjin_id','kyoten_id','hinmoku_id','tani','koutei_group_cd','koutei_cd'（工程なしは ''）,'koutei_group_step_id'（なしは None）,
      'retsu_cd'（RETSU の列キー）,'suuryou'（Decimal ±。残高への増減）,'hassei_nichiji'・'touroku_nichiji'（UTC の datetime）,
      'lot_id','genpinhyo_no','hasseimoto_shubetsu_kbn'（実の発生元種別、または KOUTEI_RIREKI・IDOU）,'hasseimoto_id','hasseimoto_no',
      'ukeharai_kbn'・'lot_ukeharai_id'（実の受払のとき）,'lot_henkan_id','henkan_shubetsu_kbn','torikeshi'（取消の打ち消し）,
      'koutei_jisseki_id','koutei_jisseki_no','jishou_kbn'（振替の元になった事象）,'idou_denpyou_id','aite_kyoten_id'（移動の相手）,
      'shuppatsu_nichiji','touchaku_nichiji'（移動。未到着は None）,'saki_key'（移動出：移動先での行のキー＝輸送中を出す行）,
      'bunkatsu_tougou'（分割・統合。集計では相殺）,'seq'（発生順の通し番号）

    再現の規則（DESIGN_NOTES 103〜106）:
      - 工程実績つきのロット変換の受払のうち、対象ロット（投入）と産出ロットはその工程実績のステップに入れる。投入部材は
        部材ロットの今の位置。工程実績の無い分割・統合の産出は元のロット（入力の1本目）と同じ位置。
      - それ以外の受払はロットの今の位置。位置は遷移履歴の事象で変わる（完了・在庫への産出・工程実績の無い取消による戻り
        ＝そのステップを終えて工程なし。到着・着手・リワーク戻し・復帰・スキップ・引継ぎ・工程実績つきの取消＝そのステップ。
        同じステップへの到着（移動の到着・分割の産出）は今の状態のまま）。
      - 同じ日時の順：①工程実績のステップ・元ロットの位置に入れる受払（分割・統合の投入も） ②ほかの受払 ③移動 ④遷移履歴（ロットごとにまとめ、
        最後の位置への振替を1回だけ作る）⑤そのロットの最初の受払（発行・受入）＝同じ日時の遷移履歴の位置に入る。
      - 移動：出発で元拠点の行に移動出（その時点の数量）、到着で移動先の行に移動入（同じ数量）。出発から到着までは移動先の行の
        輸送中（期末残には入れない）。取消の移動伝票・出発していない伝票は出さない。
    """
    d = await _load(db, houjin_id, kiten)
    steps, lots, targets, ng, oya = d["steps"], d["lots"], d["targets"], d["ng"], d["oya"]
    st: dict[int, _St] = dict(d["kiten_st"])
    contrib: dict[int, dict] = {lid: dict(v) for lid, v in d["kiten_contrib"].items()}
    first: dict[int, datetime] = {lid: _UTC_MIN for lid in st}
    for r in d["uke"] + d["rireki"]:
        if r["lot_id"] in d["kiten_st"]:
            continue
        t = parse_ts(r["hassei_nichiji"])
        first[r["lot_id"]] = min(first.get(r["lot_id"], t), t)

    items = []   # (時刻, 段, 同順の番号, 種類, 内容)
    for r in d["uke"]:
        if D(r["zougen_suuryou"]) == 0:
            continue
        t = parse_ts(r["hassei_nichiji"])
        jid = r["koutei_jisseki_id"]
        if jid and ((jid, r["lot_id"]) in targets or r["ukeharai_kbn"] == "OUTPUT"):
            kind, phase = "jisseki", 0
        elif r["henkan_shubetsu_kbn"] in ("SPLIT", "MERGE") and not jid:
            # 分割・統合の産出は元のロットの位置へ。元のロットの投入も同じ段に置き、明細を 投入→産出 の順にする
            kind, phase = ("oya" if r["ukeharai_kbn"] == "OUTPUT" else "uke"), 0
        else:
            # 出荷の取消の打ち消し（出荷＋）は同じ日時の遷移履歴（取消による戻り）の後＝戻した位置に入れる（DESIGN_NOTES 223）
            kind, phase = "uke", (4 if t == first.get(r["lot_id"]) or r["hasseimoto_shubetsu_kbn"] == "SHUKKA_TORIKESHI" else 1)
        items.append((t, phase, r["lot_ukeharai_id"], kind, r))
    for r in d["idou"]:
        items.append((parse_ts(r["shuppatsu_nichiji"]), 2, r["idou_denpyou_id"], "shuppatsu", r))
        if r["touchaku_nichiji"]:
            items.append((parse_ts(r["touchaku_nichiji"]), 2, r["idou_denpyou_id"], "touchaku", r))
    for r in d["kiten_idou"]:     # 起点で輸送中のロットの到着
        if r["touchaku_nichiji"]:
            items.append((parse_ts(r["touchaku_nichiji"]), 2, r["idou_denpyou_id"], "touchaku", r))
    batch: dict[tuple, list] = {}
    for r in d["rireki"]:
        k = (parse_ts(r["hassei_nichiji"]), r["lot_id"])
        if k not in batch:
            batch[k] = []
            items.append((k[0], 3, r["lot_koutei_rireki_id"], "rireki", batch[k]))
        batch[k].append(r)
    items.sort(key=lambda x: (x[0], x[1], x[2]))

    events: list[dict] = []

    def s_of(lot_id) -> _St:
        if lot_id not in st:
            st[lot_id] = _St()
        return st[lot_id]

    def row(lot_id, s: _St) -> tuple:
        lot = lots.get(lot_id) or {}
        g = steps.get(s.step) if (s.step and not s.done) else None
        return (lot.get("shoyuu_houjin_id"), s.kyoten, lot.get("hinmoku_id"), lot.get("tani"),
                g["koutei_group_cd"] if g else "", g["koutei_cd"] if g else "")

    def emit(key, retsu, q, t, touroku, lot_id, **kw):
        if q == 0:
            return None
        e = _ev(key, retsu, q, t, touroku, lot_id, (lots.get(lot_id) or {}).get("genpinhyo_no"), len(events), **kw)
        events.append(e)
        c = contrib.setdefault(lot_id, {})
        c[key] = c.get(key, Decimal(0)) + q
        return e

    def furikae(lot_id, mae, ato, q, t, touroku, step_mae, step_ato, **src):
        """工程の行が変わったときの振替（旧の行に次工程へ−、新しい行に前工程から＋）。"""
        if mae == ato or q == 0:
            return
        emit(mae, "KOUTEI_E", -q, t, touroku, lot_id, koutei_group_step_id=step_mae, **src)
        emit(ato, "KOUTEI_KARA", q, t, touroku, lot_id, koutei_group_step_id=step_ato, **src)

    def uke_src(r):
        return {"hasseimoto_shubetsu_kbn": r["hasseimoto_shubetsu_kbn"], "hasseimoto_id": r["hasseimoto_id"],
                "hasseimoto_no": r["hasseimoto_no"], "lot_henkan_id": r["lot_henkan_id"],
                "henkan_shubetsu_kbn": r["henkan_shubetsu_kbn"],
                "torikeshi": r["torikeshi_taishou_lot_henkan_id"] is not None
                or r["hasseimoto_shubetsu_kbn"] in ("SHUKKA_TORIKESHI", "UKEIRE_TORIKESHI"),
                "koutei_jisseki_id": r["koutei_jisseki_id"], "koutei_jisseki_no": r["koutei_jisseki_no"]}

    def joutai(T: datetime) -> dict:
        """日時 T（より前のイベントまで）のロットの状態。数量0で輸送中でなく行の数量も無いロットは持たない。
        行ごとの数量が状態（今の行に 数量−輸送中）と合わないロットは zenkikan（起点から始めず全期間から再現する）。"""
        out = {}
        for lid in sorted(set(st) | {x for x, f in first.items() if f < T}):
            s = st.get(lid) or _St()
            act = {k: v for k, v in contrib.get(lid, {}).items() if v != 0}
            if s.bal == 0 and s.transit is None and not act:
                continue
            lot = lots.get(lid) or {}
            key = row(lid, s)
            q = s.bal - (s.transit if s.transit is not None else Decimal(0))
            zen = act != ({key: q} if q != 0 else {}) or (s.transit is not None and s.de is None) or not lot
            out[lid] = {"lot_id": lid, "houjin_id": lot.get("shoyuu_houjin_id"), "kyoten_id": s.kyoten,
                        "hinmoku_id": lot.get("hinmoku_id"), "tani": lot.get("tani"), "koutei_group_cd": key[4],
                        "koutei_cd": key[5], "koutei_group_step_id": s.step, "done": s.done, "born": s.born,
                        "bal": s.bal, "transit": s.transit, "de": s.de, "zenkikan": zen}
        return out

    pending = sorted(toraeru)
    toraeta: dict[datetime, dict] = {}
    for t, _phase, _n, kind, r in items:
        while pending and t >= pending[0]:
            T = pending.pop(0)
            toraeta[T] = joutai(T)
        if kind in ("jisseki", "oya", "uke"):
            lid = r["lot_id"]
            s = s_of(lid)
            q = D(r["zougen_suuryou"])
            touroku = parse_ts(r["touroku_nichiji"])
            if s.kyoten is None:
                s.kyoten = r["kyoten_id"]
            if kind != "uke":
                mae, step_mae = row(lid, s), (None if s.done else s.step)
                if kind == "jisseki":
                    s.step, s.done = r["j_step_id"], False
                else:
                    p = st.get(oya.get(r["lot_henkan_id"]))
                    if p is not None:
                        s.kyoten, s.step, s.done = p.kyoten, p.step, p.done
                if s.born:   # 取消の打ち消しで工程実績のステップへ戻す＝取消による戻り
                    furikae(lid, mae, row(lid, s), s.bal, t, touroku, step_mae, None if s.done else s.step,
                            jishou_kbn="CANCEL" if r["torikeshi_taishou_lot_henkan_id"] else None, **uke_src(r))
            retsu = "BUNKATSU" if r["henkan_shubetsu_kbn"] in ("SPLIT", "MERGE") else KBN_RETSU.get(r["ukeharai_kbn"])
            emit(row(lid, s), retsu, q, t, touroku, lid, koutei_group_step_id=None if s.done else s.step,
                 ukeharai_kbn=r["ukeharai_kbn"], lot_ukeharai_id=r["lot_ukeharai_id"],
                 bunkatsu_tougou=retsu == "BUNKATSU", **uke_src(r))
            s.bal += q
            s.born = True
        elif kind == "shuppatsu":
            lid = r["lot_id"]
            s = s_of(lid)
            if s.kyoten is None:
                s.kyoten = r["idou_moto_kyoten_id"]
            q = s.bal
            src = {"hasseimoto_shubetsu_kbn": "IDOU", "hasseimoto_id": r["idou_denpyou_id"],
                   "hasseimoto_no": r["idou_denpyou_no"], "idou_denpyou_id": r["idou_denpyou_id"],
                   "shuppatsu_nichiji": t, "touchaku_nichiji": parse_ts(r["touchaku_nichiji"])}
            mae = row(lid, s)
            s.kyoten = r["idou_saki_kyoten_id"]
            s.transit = q
            s.de = emit(mae, "IDOU_DE", -q, t, parse_ts(r["touroku_nichiji"]), lid,
                        aite_kyoten_id=r["idou_saki_kyoten_id"], saki_key=row(lid, s),
                        koutei_group_step_id=None if s.done else s.step, **src)
        elif kind == "touchaku":
            lid = r["lot_id"]
            s = s_of(lid)
            q = s.transit if s.transit is not None else Decimal(0)
            s.transit = None
            s.de = None
            s.kyoten = r["idou_saki_kyoten_id"]
            emit(row(lid, s), "IDOU_IRI", q, t, parse_ts(r["koushin_nichiji"] or r["touroku_nichiji"]), lid,
                 aite_kyoten_id=r["idou_moto_kyoten_id"], koutei_group_step_id=None if s.done else s.step,
                 hasseimoto_shubetsu_kbn="IDOU", hasseimoto_id=r["idou_denpyou_id"], hasseimoto_no=r["idou_denpyou_no"],
                 idou_denpyou_id=r["idou_denpyou_id"], shuppatsu_nichiji=parse_ts(r["shuppatsu_nichiji"]),
                 touchaku_nichiji=t)
        else:   # 遷移履歴（同じロット・同じ日時をまとめて）
            lid = r[0]["lot_id"]
            s = s_of(lid)
            mae, step_mae = row(lid, s), (None if s.done else s.step)
            for x in r:
                if s.kyoten is None:
                    s.kyoten = x["kyoten_id"]
                _seni(s, x, lid in ng)
            last = r[-1]
            if s.born:
                furikae(lid, mae, row(lid, s), s.bal, t, max(parse_ts(x["touroku_nichiji"]) for x in r),
                        step_mae, None if s.done else s.step, hasseimoto_shubetsu_kbn="KOUTEI_RIREKI",
                        hasseimoto_id=last["lot_koutei_rireki_id"],
                        hasseimoto_no=last["koutei_jisseki_no"] or label("JISHOU_KBN", last["jishou_kbn"]),
                        koutei_jisseki_id=last["koutei_jisseki_id"], koutei_jisseki_no=last["koutei_jisseki_no"],
                        jishou_kbn=last["jishou_kbn"])
    for T in pending:
        toraeta[T] = joutai(T)
    return {"events": events, "kiten_zan": d["kiten_zan"], "kiten_de": d["kiten_de"], "toraeta": toraeta}


IDOU_RETSU = ("IDOU_DE", "IDOU_IRI")   # 移動の列（会計向けの合計では、この列キーを受払区分の代わりに使う）


async def kyoten_hi_ukeharai(db: Database) -> list[dict]:
    """拠点・日・品目・受払区分ごとの数量の合計（会計向けの連携 ACC の中身。kanri.renkei_sakusei。DESIGN_NOTES 229）。
    受払表と同じイベント（_shori。全期間から）を、受払表と同じ日（イベントの拠点のタイムゾーンの暦日）で足す。
      - 実の受払は受払区分（RECEIPT・OUTPUT・INPUT・SHIP・SCRAP・ADJUST）。数量は増減（払は負）。
      - 拠点間の移動（移動伝票。外注先への無償支給・戻りを含む）は IDOU_DE（出発した拠点・出発の日に −数量）と
        IDOU_IRI（到着した拠点・到着の日に ＋数量）。数量は出発のときのロットの数量。取り消した伝票・出発していない伝票は
        出さない。輸送中（出発の後、到着の前）はどの拠点の合計にも入らない（受払表の期末残と同じ）。
      - 工程間の振替（前工程から・次工程へ）と分割・統合は同じ拠点・同じ品目の中で相殺するので出さない（受払表も列に出さない）。
    戻り値: [{'houjin_id'（ロットの所有法人）,'kyoten_id','hizuke': date,'hinmoku_id','kbn','suuryou': Decimal}]
            （法人・拠点・日・品目・区分でまとめたもの。合計が0の組も出す）
    """
    tz = {r["kyoten_id"]: r["timezone"] for r in await db.query("SELECT kyoten_id, timezone FROM M_KYOTEN")}
    out: dict[tuple, Decimal] = {}
    for e in (await _shori(db))["events"]:
        if e["retsu_cd"] in IDOU_RETSU:
            kbn = e["retsu_cd"]
        elif e["ukeharai_kbn"] and KBN_RETSU.get(e["ukeharai_kbn"]) == e["retsu_cd"]:
            kbn = e["ukeharai_kbn"]
        else:
            continue
        k = (e["houjin_id"], e["kyoten_id"], to_local(e["hassei_nichiji"], tz.get(e["kyoten_id"])).date(),
             e["hinmoku_id"], kbn)
        out[k] = out.get(k, Decimal(0)) + e["suuryou"]
    return [{"houjin_id": k[0], "kyoten_id": k[1], "hizuke": k[2], "hinmoku_id": k[3], "kbn": k[4], "suuryou": q}
            for k, q in out.items()]


_SHUKKA_TORIKESHI_SHORI = ("IDOU.SHUKKA_TORIKESHI", "SOUKO.SHUKKA_KAKUTEI_TORIKESHI")


def _seni(s: _St, r: dict, is_ng: bool) -> None:
    """遷移履歴1行でロットの位置を変える（DESIGN_NOTES 103）。"""
    j, step = r["jishou_kbn"], r["koutei_group_step_id"]
    if j == "COMPLETE":
        s.step, s.done = step, True
    elif j == "ARRIVE":
        if r["koutei_jisseki_id"] and step == r["j_step_id"] and not is_ng:
            s.step, s.done = step, True     # 工程実績のステップに着いた産出＝行き先が無く在庫になった
        elif s.step != step:
            s.step, s.done = step, False
        # 同じステップへの到着（移動の到着・分割の産出）は状態を変えない
    elif j == "CANCEL":
        # 工程実績の無い取消＝引継ぎの取消（終えた在庫へ戻る）。出荷の取消（出荷で終えた法人間移動のステップへ戻す）は
        # そのステップの途中（DESIGN_NOTES 223）
        s.step, s.done = step, r["koutei_jisseki_id"] is None and r.get("touroku_shori") not in _SHUKKA_TORIKESHI_SHORI
    else:   # START・REWORK・RETURN・SKIP・HIKITSUGI ほか
        s.step, s.done = step, False


def _hizuke(t: datetime, tz: str | None) -> str:
    return to_local(t, tz).date().isoformat()


def _kikan(kaishi, shuuryou) -> tuple[str, str]:
    def f(v):
        if isinstance(v, datetime):
            v = v.date()
        if isinstance(v, date):
            return v.isoformat()
        try:
            return date.fromisoformat(str(v)[:10]).isoformat()
        except (TypeError, ValueError):
            return None
    a, b = f(kaishi), f(shuuryou)
    if not a or not b or a > b:
        raise GyoumuError("KIKAN_FUSEI", kaishi=kaishi, shuuryou=shuuryou)
    return a, b


def _shuukei(events: list[dict], kaishi: str, shuuryou: str, tz: dict, kiten_zan: dict | None = None,
             kiten_de: list | tuple = ()) -> dict[tuple, dict]:
    """イベントを行×列に集計する（期首＝開始日より前の累計、受払＝期間内、輸送中＝終了日の終わりに輸送中の数量）。

    tz＝{拠点ID: タイムゾーン}。kiten_zan・kiten_de＝起点から作ったイベントのとき、起点の行ごとの数量（期首に足す）と
    起点で輸送中のロットの移動出（輸送中だけに使う）。戻り値: {行のキー: {'KISHU': Decimal, 列キー: Decimal（払は正の数）, …,
    'KIMATSU', 'YUSOUCHUU', 'ugoki': bool（期間内のイベントがある）}}
    """
    out: dict[tuple, dict] = {}

    def acc(key):
        if key not in out:
            out[key] = {cd: Decimal(0) for cd in RETSU_BY_CD}
            out[key]["ugoki"] = False
        return out[key]

    for k, q in (kiten_zan or {}).items():
        acc(k)["KISHU"] += q
    for e in kiten_de:
        t1 = e["touchaku_nichiji"]
        if t1 is None or _hizuke(t1, tz.get(e["aite_kyoten_id"])) > shuuryou:
            acc(e["saki_key"])["YUSOUCHUU"] += -e["suuryou"]
    for e in events:
        h = _hizuke(e["hassei_nichiji"], tz.get(e["kyoten_id"]))
        if h > shuuryou:
            continue
        a = acc(e["key"])
        if h < kaishi:
            a["KISHU"] += e["suuryou"]
        else:
            a[e["retsu_cd"]] += RETSU_BY_CD[e["retsu_cd"]]["fugou"] * e["suuryou"]
            a["ugoki"] = True
        if e["retsu_cd"] == "IDOU_DE":
            t1 = e["touchaku_nichiji"]
            if t1 is None or _hizuke(t1, tz.get(e["aite_kyoten_id"])) > shuuryou:
                acc(e["saki_key"])["YUSOUCHUU"] += -e["suuryou"]
    for a in out.values():
        a["KIMATSU"] = kimatsu_keisan(a["KISHU"], a)
    return out


async def _meishou(db: Database) -> dict:
    """行に出す名前（拠点・法人・品目・工程グループ（版の最も新しいもの）・工程）。"""
    kyoten = {r["kyoten_id"]: r for r in await db.query(
        "SELECT k.kyoten_id, k.kyoten_cd, k.kyoten_mei, k.timezone, k.houjin_id FROM M_KYOTEN k")}
    houjin = {r["houjin_id"]: r for r in await db.query("SELECT houjin_id, houjin_cd, houjin_mei FROM M_HOUJIN")}
    hin = {r["hinmoku_id"]: r for r in await db.query(
        "SELECT hinmoku_id, houjin_id, itm_cd, sub1, sub2, sub3, hinmoku_mei, kijun_tani FROM M_HINMOKU")}
    group: dict[tuple, str] = {}
    for r in await db.query("SELECT houjin_id, koutei_group_cd, koutei_group_mei FROM M_KOUTEI_GROUP "
                            "ORDER BY houjin_id, koutei_group_cd, han"):
        group[(r["houjin_id"], r["koutei_group_cd"])] = r["koutei_group_mei"]
    koutei = {(r["houjin_id"], r["koutei_cd"]): r["koutei_mei"] for r in await db.query(
        "SELECT houjin_id, koutei_cd, koutei_mei FROM M_KOUTEI")}
    return {"kyoten": kyoten, "houjin": houjin, "hin": hin, "group": group, "koutei": koutei}


def _gyou_namae(key: tuple, m: dict) -> dict:
    hj, kid, hid, tani, gcd, kcd = key
    k, h, i = m["kyoten"].get(kid) or {}, m["houjin"].get(hj) or {}, m["hin"].get(hid) or {}
    return {"houjin_cd": h.get("houjin_cd"), "kyoten_cd": k.get("kyoten_cd"), "kyoten_mei": k.get("kyoten_mei"),
            "itm_cd": i.get("itm_cd"), "sub1": i.get("sub1") or "", "sub2": i.get("sub2") or "",
            "sub3": i.get("sub3") or "", "hinmoku_mei": i.get("hinmoku_mei"), "tani": tani,
            "koutei_group_cd": gcd, "koutei_group_mei": m["group"].get((hj, gcd), "") if gcd else "",
            "koutei_cd": kcd, "koutei_mei": m["koutei"].get((hj, kcd), "") if kcd else ""}


def _sort_key(r: dict) -> tuple:
    return (r["houjin_cd"] or "", r["kyoten_cd"] or "", r["itm_cd"] or "", r["sub1"], r["sub2"], r["sub3"], r["tani"] or "",
            r["koutei_group_cd"] == "", r["koutei_group_cd"], r["koutei_cd"])


async def _houjin_id(db: Database, houjin_cd: str | None) -> int | None:
    if not houjin_cd:
        return None
    r = await one(db, "SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = $1 AND sakujo_flg = 0", [houjin_cd])
    if not r:
        raise GyoumuError("MASTER_NASHI", taishou="法人", cd=houjin_cd)
    return r["houjin_id"]


# ---------------------------------------------------------------------------
# 公開
# ---------------------------------------------------------------------------
_KEY_COLS = ("houjin_cd", "kyoten_cd", "itm_cd", "sub1", "sub2", "sub3", "tani", "koutei_group_cd", "koutei_cd")


def _mae_tsuki(nengetsu: str) -> str:
    y, m = int(nengetsu[:4]), int(nengetsu[5:7]) - 1
    return f"{y - (m < 1):04d}-{(m - 1) % 12 + 1:02d}"


async def _events_kikan(db: Database, houjin_id: int | None, kaishi: str) -> dict:
    """開始日 kaishi より前を起点（その前の月までに締めた最も新しい締めの状態）でまとめられる法人は起点から、ほかは
    全期間からイベントを作る（DESIGN_NOTES 144）。houjin_id＝None は全法人（起点を使える法人があれば法人ごとに作って足す）。
    戻り値: _shori と同じ（events・kiten_zan・kiten_de）"""
    made = _mae_tsuki(kaishi[:7])
    hs = [houjin_id] if houjin_id is not None else (
        [r["houjin_id"] for r in await db.query("SELECT houjin_id FROM M_HOUJIN ORDER BY houjin_id")] if _KITEN else [])
    kitens = {h: await _kiten(db, h, made) for h in hs}
    if houjin_id is None and not any(kitens.values()):
        return await _shori(db)
    out = {"events": [], "kiten_zan": {}, "kiten_de": []}
    for h in hs:
        r = await _shori(db, houjin_id=h, kiten=kitens[h])
        out["events"] += r["events"]
        out["kiten_zan"].update(r["kiten_zan"])
        out["kiten_de"] += r["kiten_de"]
    return out


async def _hyou(db: Database, *, houjin_cd, kyoten_cd, itm_cd, kaishi, shuuryou) -> dict:
    """ukeharai_hyou・ukeharai_csv の共通部分。rows の各行に内部の行のキー（'_key'）も持たせる。"""
    a, b = _kikan(kaishi, shuuryou)
    r = await _events_kikan(db, await _houjin_id(db, houjin_cd), a)
    events = r["events"]
    m = await _meishou(db)
    tz = {k: v["timezone"] for k, v in m["kyoten"].items()}
    agg = _shuukei(events, a, b, tz, r["kiten_zan"], r["kiten_de"])
    rows = []
    for key, v in agg.items():
        if not (v["ugoki"] or v["KISHU"] != 0 or v["YUSOUCHUU"] != 0):
            continue
        n = _gyou_namae(key, m)
        if kyoten_cd and n["kyoten_cd"] != kyoten_cd:
            continue
        if itm_cd and n["itm_cd"] != itm_cd:
            continue
        rows.append({"_key": key, "key": {c: n[c] for c in _KEY_COLS}, **n,
                     "suuryou": {cd: v[cd] for cd in RETSU_BY_CD},
                     "kishu_zan": v["KISHU"], "kimatsu_zan": v["KIMATSU"], "yusouchuu": v["YUSOUCHUU"]})
    rows.sort(key=_sort_key)
    return {"kaishi": a, "shuuryou": b, "rows": rows, "events": events, "m": m, "tz": tz}


async def ukeharai_hyou(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None,
                        itm_cd: str | None = None, kaishi: str, shuuryou: str, kingaku: bool = False) -> dict:
    """数量の受払表（拠点×工程グループ×工程×品目×単位）。日は拠点のタイムゾーンの暦日。

    引数: kaishi・shuuryou＝'YYYY-MM-DD'（両端を含む）。houjin_cd（ロットの所有法人）・kyoten_cd・itm_cd（SUB は問わない）で絞る
    行: 期首残（開始日より前の累計）か期間内の受払か輸送中がある行（結果が0でも出す）。工程なし＝工程グループ・工程が ''。
        期首残＋受（受入・産出・前工程から・移動入）−払（投入・出荷・廃棄・次工程へ・移動出）±棚卸調整＝期末残。
        払の列は正の数（取消の打ち消しは同じ列から差し引く）。分割・統合は列に出さない（相殺）。
        輸送中＝終了日の終わりに移動中の数量（移動先の行に出し、期末残には入れない）。
    戻り値: {'kaishi','shuuryou','retsu': retsu_teigi() の list,
             'rows': [{'key': {'houjin_cd','kyoten_cd','itm_cd','sub1','sub2','sub3','tani','koutei_group_cd','koutei_cd'}
                                （ukeharai_meisai にそのまま渡せる）,
                       'houjin_cd','kyoten_cd','kyoten_mei','itm_cd','sub1','sub2','sub3','hinmoku_mei','tani',
                       'koutei_group_cd','koutei_group_mei','koutei_cd','koutei_mei',
                       'suuryou': {列キー: Decimal}（RETSU の全列。表示しない BUNKATSU・KAKOUHI も入る）,
                       'kishu_zan','kimatsu_zan','yusouchuu': Decimal}]（法人・拠点・品目・工程なしを後に・工程の順）}
    kingaku=True（金額も出す。原価の権限がある利用者だけに出すこと）: 期間は1か月（初日〜末日。違えば KINGAKU_KIKAN）。
      数量も金額も「取引の月」で数える（締めた月は月次締めの保存値、締めていない月は試算。genka_keisan.kingaku_hyou）。
      戻り値に 'kingaku': True,'nengetsu','kingaku_retsu': retsu_teigi(kingaku=True),'shisan': bool（どれかの法人が試算）,
      'keikoku': [警告] が付き、各行に 'kingaku': {列キー: Decimal},'kishu_kingaku','kimatsu_kingaku','yusouchuu_kingaku',
      'heikin_tanka','tsuuka_cd','shisan','keikoku' が付く（genka_keisan.kingaku_hyou の行と同じ）
    例外: KIKAN_FUSEI（日付の形・開始＞終了）、MASTER_NASHI（法人）、KINGAKU_KIKAN
    """
    if kingaku:
        from . import genka_keisan
        h = await genka_keisan._hyou_kingaku(db, houjin_cd=houjin_cd, kyoten_cd=kyoten_cd, itm_cd=itm_cd,
                                             nengetsu=genka_keisan.kikan_nengetsu(kaishi, shuuryou))
        return {"kaishi": h["kaishi"], "shuuryou": h["shuuryou"], "retsu": h["retsu"], "kingaku": True,
                "nengetsu": h["nengetsu"], "kingaku_retsu": h["kingaku_retsu"], "shisan": h["shisan"],
                "keikoku": h["keikoku"], "rows": [{k: v for k, v in r.items() if k != "_key"} for r in h["rows"]]}
    h = await _hyou(db, houjin_cd=houjin_cd, kyoten_cd=kyoten_cd, itm_cd=itm_cd, kaishi=kaishi, shuuryou=shuuryou)
    rows = [{k: v for k, v in r.items() if k != "_key"} for r in h["rows"]]
    return {"kaishi": h["kaishi"], "shuuryou": h["shuuryou"], "retsu": retsu_teigi(), "rows": rows}


def _meisai_row(e: dict, zandaka: Decimal, m: dict, tz: str | None) -> dict:
    r = RETSU_BY_CD[e["retsu_cd"]]
    shu = e["hasseimoto_shubetsu_kbn"]
    shu_mei = HASSEIMOTO_GIJI.get(shu) or label("HASSEIMOTO_SHUBETSU_KBN", shu)
    if e["torikeshi"]:
        shu_mei += "の取消"
    if e["jishou_kbn"] and e["retsu_cd"] in ("KOUTEI_KARA", "KOUTEI_E"):
        shu_mei = f"{shu_mei}（{label('JISHOU_KBN', e['jishou_kbn'])}）"
    aite = (m["kyoten"].get(e["aite_kyoten_id"]) or {}) if e["aite_kyoten_id"] else {}
    lt = to_local(e["hassei_nichiji"], tz)
    return {"hassei_nichiji": e["hassei_nichiji"].isoformat(), "nichiji": lt.strftime("%Y-%m-%d %H:%M"),
            "hizuke": lt.date().isoformat(), "retsu_cd": e["retsu_cd"], "retsu_mei": r["mei"], "gawa": r["gawa"],
            "hasseimoto_shubetsu_kbn": shu, "hasseimoto_mei": shu_mei, "hasseimoto_no": e["hasseimoto_no"],
            "koutei_jisseki_no": e["koutei_jisseki_no"], "genpinhyo_no": e["genpinhyo_no"], "zougen": e["suuryou"],
            "zandaka": zandaka, "bunkatsu_tougou": e["bunkatsu_tougou"], "torikeshi": e["torikeshi"],
            "aite_kyoten_cd": aite.get("kyoten_cd")}


async def _meisai_key(db: Database, *, kyoten_cd: str, itm_cd: str, sub1: str = "", sub2: str = "", sub3: str = "",
                      tani: str | None = None, koutei_group_cd: str = "", koutei_cd: str = "",
                      houjin_cd: str | None = None) -> tuple[tuple, dict]:
    """明細の行のキー（内部の tuple）と拠点の行。"""
    k = await one(db, "SELECT kyoten_id, houjin_id, timezone FROM M_KYOTEN WHERE kyoten_cd = $1 AND sakujo_flg = 0",
                  [kyoten_cd])
    if not k:
        raise GyoumuError("MASTER_NASHI", taishou="拠点", cd=kyoten_cd)
    hj = await _houjin_id(db, houjin_cd) or k["houjin_id"]
    i = await one(db, "SELECT hinmoku_id, kijun_tani FROM M_HINMOKU WHERE houjin_id = $1 AND itm_cd = $2 AND sub1 = $3 "
                      "AND sub2 = $4 AND sub3 = $5", [hj, itm_cd, sub1 or "", sub2 or "", sub3 or ""])
    if not i:
        raise GyoumuError("MASTER_NASHI", taishou="品目", cd=f"{itm_cd} {sub1 or ''}".strip())
    return (hj, k["kyoten_id"], i["hinmoku_id"], tani or i["kijun_tani"], koutei_group_cd or "", koutei_cd or ""), k


async def ukeharai_meisai(db: Database, *, kyoten_cd: str, itm_cd: str, sub1: str = "", sub2: str = "", sub3: str = "",
                          tani: str | None = None, koutei_group_cd: str = "", koutei_cd: str = "",
                          houjin_cd: str | None = None, kaishi: str, shuuryou: str, kingaku: bool = False) -> dict:
    """受払表の1行の明細（期間内の受払を時系列で。分割・統合も出す）。行のキーは ukeharai_hyou の rows[].key をそのまま渡す。

    引数: houjin_cd 省略時は拠点の管理元法人（品目の法人）、tani 省略時は品目の基準単位、工程なしは koutei_group_cd・koutei_cd＝''
    戻り値: {'key','kishu_zan','kimatsu_zan','yusouchuu': Decimal,
             'meisai': [{'hassei_nichiji'（UTC の ISO 文字列）,'nichiji'（拠点の時刻 'YYYY-MM-DD HH:MM'）,'hizuke',
                         'retsu_cd','retsu_mei','gawa','hasseimoto_shubetsu_kbn','hasseimoto_mei'（例「受入」「工程の移り（到着）」
                         「ロット変換の取消」）,'hasseimoto_no'（受入番号・出荷番号・変換番号・移動伝票番号・不適合番号・棚卸番号、
                         工程の移りは工程実績番号か事象名）,'koutei_jisseki_no','genpinhyo_no','zougen'（±）,
                         'zandaka'（期首残からの累計）,'bunkatsu_tougou','torikeshi','aite_kyoten_cd'（移動の相手）}],
             'yusou': [{'idou_denpyou_no','genpinhyo_no','suuryou','shuppatsu_nichiji'}]（終了日の終わりに輸送中のもの）}
    kingaku=True: 期間は1か月（初日〜末日）。genka_keisan.kingaku_meisai の戻り値（取引の月の明細に金額・金額の残高）を返す
    例外: KIKAN_FUSEI、MASTER_NASHI（拠点・法人・品目）、KINGAKU_KIKAN
    """
    kw = {"kyoten_cd": kyoten_cd, "itm_cd": itm_cd, "sub1": sub1, "sub2": sub2, "sub3": sub3, "tani": tani,
          "koutei_group_cd": koutei_group_cd, "koutei_cd": koutei_cd, "houjin_cd": houjin_cd}
    if kingaku:
        from . import genka_keisan
        return await genka_keisan.kingaku_meisai(db, **kw, nengetsu=genka_keisan.kikan_nengetsu(kaishi, shuuryou))
    a, b = _kikan(kaishi, shuuryou)
    key, k = await _meisai_key(db, **kw)
    hj = key[0]
    ev = await _events_kikan(db, hj, a)
    events = ev["events"]
    m = await _meishou(db)
    tz = {kid: v["timezone"] for kid, v in m["kyoten"].items()}
    v = _shuukei(events, a, b, tz, ev["kiten_zan"], ev["kiten_de"]).get(key) or {
        "KISHU": Decimal(0), "KIMATSU": Decimal(0), "YUSOUCHUU": Decimal(0)}
    zan = v["KISHU"]
    meisai, yusou = [], []
    for e in sorted((x for x in list(ev["kiten_de"]) + events if x["retsu_cd"] == "IDOU_DE" and x["saki_key"] == key),
                    key=lambda x: (x["hassei_nichiji"], x["idou_denpyou_id"])):
        t1 = e["touchaku_nichiji"]
        if _hizuke(e["hassei_nichiji"], tz.get(e["kyoten_id"])) <= b and (
                t1 is None or _hizuke(t1, tz.get(key[1])) > b):
            yusou.append({"idou_denpyou_no": e["hasseimoto_no"], "genpinhyo_no": e["genpinhyo_no"],
                          "suuryou": -e["suuryou"], "shuppatsu_nichiji": e["hassei_nichiji"].isoformat()})
    for e in events:
        if e["key"] != key:
            continue
        h = _hizuke(e["hassei_nichiji"], k["timezone"])
        if h < a or h > b:
            continue
        zan += e["suuryou"]
        meisai.append(_meisai_row(e, zan, m, k["timezone"]))
    n = _gyou_namae(key, m)
    return {"key": {c: n[c] for c in _KEY_COLS},
            "kishu_zan": v["KISHU"], "kimatsu_zan": v["KIMATSU"], "yusouchuu": v["YUSOUCHUU"], "meisai": meisai,
            "yusou": yusou}


_KEY_HEADER = [("houjin_cd", "法人"), ("kyoten_cd", "拠点コード"), ("kyoten_mei", "拠点名"), ("itm_cd", "品目コード"),
               ("sub1", "SUB1"), ("sub2", "SUB2"), ("sub3", "SUB3"), ("hinmoku_mei", "品目名"), ("tani", "単位"),
               ("koutei_group_cd", "工程グループコード"), ("koutei_group_mei", "工程グループ名"), ("koutei_cd", "工程コード"),
               ("koutei_mei", "工程名")]


def _csv_text(header: list[str], rows: list[list]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        w.writerow(["" if x is None else (format(norm(x), "f") if isinstance(x, Decimal) else str(x)) for x in r])
    return "﻿" + buf.getvalue()


async def ukeharai_csv(db: Database, *, shurui: str = "SHUUKEI", houjin_cd: str | None = None,
                       kyoten_cd: str | None = None, itm_cd: str | None = None, kaishi: str, shuuryou: str,
                       kingaku: bool = False) -> str:
    """受払表の CSV（Excel で開けるよう先頭に BOM、改行 CRLF）。条件は ukeharai_hyou と同じ。

    引数: shurui＝'SHUUKEI'（集計表：行のキーと名前＋retsu_teigi() の列）／
          'MEISAI'（明細：集計表の各行の期間内の受払を、行ごとに時系列で。行のキー＋日時・区分・発生元・番号・現品票番号・
          増減・残高。分割・統合も出す）
          kingaku=True（原価の権限がある利用者だけに出すこと）: 期間は1か月。集計表は数量の列の後に金額の列
          （retsu_teigi(kingaku=True) の各列「〇〇（金額）」）・平均単価・通貨・試算（○）、明細は 金額・金額の残高 を足す
          （数量も取引の月で数える。genka_keisan.kingaku_hyou）
    戻り値: CSV の文字列
    例外: KIKAN_FUSEI、MASTER_NASHI、CSV_SHURUI_FUSEI、KINGAKU_KIKAN
    """
    if shurui not in ("SHUUKEI", "MEISAI"):
        raise GyoumuError("CSV_SHURUI_FUSEI", shurui=shurui)
    head = [x for _c, x in _KEY_HEADER]
    if kingaku:
        from . import genka_keisan
        h = await genka_keisan._hyou_kingaku(db, houjin_cd=houjin_cd, kyoten_cd=kyoten_cd, itm_cd=itm_cd,
                                             nengetsu=genka_keisan.kikan_nengetsu(kaishi, shuuryou))
        if shurui == "SHUUKEI":
            retsu, kretsu = h["retsu"], h["kingaku_retsu"]
            header = (head + [r["mei"] for r in retsu] + [r["mei"] + "（金額）" for r in kretsu]
                      + ["平均単価", "通貨", "試算"])
            out = [[r[c] for c, _x in _KEY_HEADER] + [r["suuryou"].get(x["cd"]) for x in retsu]
                   + [r["kingaku"].get(x["cd"]) for x in kretsu]
                   + [r["heikin_tanka"], r["tsuuka_cd"], "○" if r["shisan"] else ""] for r in h["rows"]]
            return _csv_text(header, out)
        header = head + ["日時", "区分", "発生元", "発生元の番号", "工程実績番号", "現品票番号", "増減", "残高", "金額",
                         "金額の残高", "分割・統合"]
        out = []
        for r in h["rows"]:
            ktz = h["m"]["kyoten"].get(r["_key"][1], {}).get("timezone")
            res = h["res"][r["_key"][0]]
            zan = r["kishu_zan"]
            for e, a, za in genka_keisan._meisai_kingaku(res, r["_key"], r["kishu_kingaku"]):
                zan += e["suuryou"]
                x = _meisai_row(e, zan, h["m"], ktz)
                out.append([r[c] for c, _x in _KEY_HEADER] + [x["nichiji"], x["retsu_mei"], x["hasseimoto_mei"],
                                                               x["hasseimoto_no"], x["koutei_jisseki_no"],
                                                               x["genpinhyo_no"], x["zougen"], x["zandaka"], a, za,
                                                               "○" if x["bunkatsu_tougou"] else ""])
        return _csv_text(header, out)
    h = await _hyou(db, houjin_cd=houjin_cd, kyoten_cd=kyoten_cd, itm_cd=itm_cd, kaishi=kaishi, shuuryou=shuuryou)
    if shurui == "SHUUKEI":
        retsu = retsu_teigi()
        header = head + [r["mei"] for r in retsu]
        out = [[r[c] for c, _x in _KEY_HEADER] + [r["suuryou"].get(x["cd"]) for x in retsu] for r in h["rows"]]
        return _csv_text(header, out)
    a, b, m, tz = h["kaishi"], h["shuuryou"], h["m"], h["tz"]
    by_key: dict[tuple, list] = {}
    for e in h["events"]:
        by_key.setdefault(e["key"], []).append(e)
    header = head + ["日時", "区分", "発生元", "発生元の番号", "工程実績番号", "現品票番号", "増減", "残高", "分割・統合"]
    out = []
    for r in h["rows"]:
        ktz = tz.get(r["_key"][1])
        zan = r["kishu_zan"]
        for e in by_key.get(r["_key"], []):
            d = _hizuke(e["hassei_nichiji"], ktz)
            if d < a or d > b:
                continue
            zan += e["suuryou"]
            x = _meisai_row(e, zan, m, ktz)
            out.append([r[c] for c, _x in _KEY_HEADER] + [x["nichiji"], x["retsu_mei"], x["hasseimoto_mei"],
                                                           x["hasseimoto_no"], x["koutei_jisseki_no"], x["genpinhyo_no"],
                                                           x["zougen"], x["zandaka"],
                                                           "○" if x["bunkatsu_tougou"] else ""])
    return _csv_text(header, out)
