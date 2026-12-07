"""製造指示：登録・変更・取消・打切り、一覧・詳細（進み具合と警告）、現品票発行の候補、受注からの作成、完了の見直し。

- 製造指示（T_SEIZOU_SHIJI）＝何を（製品BOPの版と、現品票で発行する品目）・どこで（製造拠点＝発行拠点）・いつまでに（納期）・
  いくつ（指示数量。発行する品目の基準単位。完成品の数への換算はしない）作るか。優先度（急ぎ・通常・低）と、任意の受注明細・
  外部指示番号を持つ。生産計画・所要量計算・負荷計算・日程の自動計画は持たない。
- 現品票の発行（genpinhyo.hakkou の seizou_shiji_no）でロットが指示に紐づき（T_LOT.SEIZOU_SHIJI_ID）、工程の完了の産出・不良、
  分割、統合（入力がすべて同じ指示のとき）、次の製品への引継ぎで受け継ぐ。発行の合計は指示数量を超えられない。
- 進み具合は紐づいたロットから毎回数える（表に持たない）：発行済＝紐づいた仕掛開始のロットの発行時の数量の合計、未発行＝指示数量−発行済、
  内訳＝今あるロット（数量あり・論理削除でない）を仕掛中・輸送中・在庫に分けた数。
- 状態：未完了（OPEN）→ 完了（DONE。指示数量まで発行し、工程の残る仕掛＝仕掛中か輸送中で工程状態が待ち・着手中のロットが無い）
  は joutai_minaoshi が自動で付け外しする（ロットの状態・数量・発行を変える処理がそれぞれ呼ぶ）。打切り（CLOSED）・取消（CANCELLED）は手で。
  一覧・詳細はいまのロットから完了かを数え直して返す（保存した状態に頼らない）。
- 警告（未完了のもの。GyoumuError WARN の to_dict）：納期遅れ（製造拠点の今日が納期の後）、遅れ見込み（仕掛のロットの残りの
  標準LTを拠点カレンダーの稼働日で今日に足すと納期の後）、発行遅れ（未発行が残っていて、着手期限＝納期−製品BOPの標準LTの合計
  〈稼働日〉を過ぎた）。
判断は docs/DESIGN_NOTES.md 161〜。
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

# 他のサービスから使う内部部品（UI からは使わない。SERVICE_API.md に載せない）
_INTERNAL = ("joutai_minaoshi", "hakkou_kenshou")

S_TOUROKU = "SEIZOU_SHIJI.TOUROKU"
S_HENKOU = "SEIZOU_SHIJI.HENKOU"
S_TORIKESHI = "SEIZOU_SHIJI.TORIKESHI"
S_UCHIKIRI = "SEIZOU_SHIJI.UCHIKIRI"
S_MINAOSHI = "SEIZOU_SHIJI.MINAOSHI"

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


async def _progress(db: Database, rows: list[dict]) -> list[dict]:
    """rows（_BASE_SQL の行）に進み具合を足す（照会2回）。完了かはロットから数え直す。"""
    ids = [r["seizou_shiji_id"] for r in rows]
    hakkou: dict[int, Decimal] = {}
    live: dict[int, list[dict]] = {}
    if ids:
        for x in await db.query("""SELECT l.seizou_shiji_id, sum(u.zougen_suuryou) AS q FROM T_LOT l
                                     JOIN T_GENPINHYO_HAKKOU_RIREKI r ON r.lot_id = l.lot_id AND r.hakkou_kbn = 'START'
                                      AND r.sakujo_flg = 0
                                     JOIN T_LOT_UKEHARAI u ON u.hasseimoto_shubetsu_kbn = 'HAKKOU'
                                      AND u.hasseimoto_id = r.genpinhyo_hakkou_rireki_id AND u.lot_id = l.lot_id
                                      AND u.sakujo_flg = 0
                                    WHERE l.seizou_shiji_id = ANY($1::bigint[]) AND l.sakujo_flg = 0
                                    GROUP BY l.seizou_shiji_id""", [int_array(ids)]):
            hakkou[x["seizou_shiji_id"]] = D(x["q"])
        for x in await db.query("""SELECT l.seizou_shiji_id, l.butsuri_joutai_kbn, l.koutei_joutai_kbn, l.tani,
                                          count(*) AS n, sum(l.genzai_suuryou) AS q FROM T_LOT l
                                    WHERE l.seizou_shiji_id = ANY($1::bigint[]) AND l.sakujo_flg = 0 AND l.genzai_suuryou > 0
                                    GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4""", [int_array(ids)]):
            live.setdefault(x["seizou_shiji_id"], []).append(x)
    for r in rows:
        sid = r["seizou_shiji_id"]
        shiji = D(r["shiji_suuryou"])
        hk = hakkou.get(sid, Decimal(0))
        uchi = {"SHIKAKARI": {"lot_suu": 0, "suuryou": {}}, "YUSOU": {"lot_suu": 0, "suuryou": {}},
                "ZAIKO": {"lot_suu": 0, "suuryou": {}}}
        mikanryou = 0
        for x in live.get(sid, []):
            kbn = {"WIP": "SHIKAKARI", "TRANSIT": "YUSOU", "STOCK": "ZAIKO"}.get(x["butsuri_joutai_kbn"])
            if kbn:
                u = uchi[kbn]
                u["lot_suu"] += int(x["n"])
                u["suuryou"][x["tani"]] = u["suuryou"].get(x["tani"], Decimal(0)) + D(x["q"])
            if x["butsuri_joutai_kbn"] in ("WIP", "TRANSIT") and x["koutei_joutai_kbn"] in ("WAIT", "RUN"):
                mikanryou += int(x["n"])
        kanryou = hk >= shiji and mikanryou == 0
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
        else:
            sh = "SHIKAKARI"
        r.update({"hakkou_suu": hk, "mi_hakkou_suu": max(shiji - hk, Decimal(0)) if joutai == "OPEN" else Decimal(0),
                  "mikanryou_lot_suu": mikanryou, "joutai_kbn": joutai, "shinchoku": sh,
                  "uchiwake": {k: {"lot_suu": v["lot_suu"],
                                   "suuryou": [{"suuryou": q, "tani": t} for t, q in v["suuryou"].items()]}
                               for k, v in uchi.items()}})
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
    if r["mi_hakkou_suu"] > 0:
        parts.append(f"未発行 {norm(r['mi_hakkou_suu'])} {r['tani']}")
    n = r["mikanryou_lot_suu"]
    if n:
        parts.append(f"仕掛 {n} ロット")
    return "・".join(parts) or "—"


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
        if r["mi_hakkou_suu"] > 0 and kyou > kigen:
            kei.append(GyoumuError("SEIZOU_HAKKOU_OKURE", kigen_bi=kigen.isoformat(), nouki_bi=nouki.isoformat(), lt=lt_all,
                                   mi_hakkou=f"{norm(r['mi_hakkou_suu'])} {r['tani']}").to_dict())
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
            "shinchoku": r["shinchoku"], "hakkou_suu": r["hakkou_suu"], "mi_hakkou_suu": r["mi_hakkou_suu"],
            "mikanryou_lot_suu": r["mikanryou_lot_suu"], "uchiwake": r["uchiwake"],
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

    完了＝指示数量まで発行し、工程の残る仕掛（仕掛中か輸送中で、工程状態が待ち・着手中のロット）が無い。満たさなくなれば
    未完了に戻す。打切り・取消は変えない。呼び出し側のトランザクションの中で呼ぶ（DESIGN_NOTES 164）。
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
    """現品票の発行で指示を使えるか（genpinhyo.hakkou が呼ぶ）。未完了・製品BOP・品目・発行拠点が同じ・発行済＋今回 ≤ 指示数量。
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
    nokori = D(r["shiji_suuryou"]) - r["hakkou_suu"]
    if D(suuryou) > nokori:
        raise GyoumuError("SEIZOU_SHIJI_CHOUKA", seizou_shiji_no=seizou_shiji_no, nokori=norm(max(nokori, Decimal(0))),
                          tani=r["tani"], suuryou=norm(D(suuryou)))
    return r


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
                 bikou=_MISHITEI) -> dict:
    """指示数量・納期・優先度・備考を変える（未完了・完了のとき。None は変えない。備考は None で空にする）。
    数量は発行済の数より少なくできない。数量を変えたら完了を見直す。
    戻り値: shousai と同じ形。例外: SEIZOU_SHIJI_JOUTAI, SEIZOU_SUURYOU_KAGEN, SUURYOU_FUSEI, SEIZOU_HIZUKE_FUSEI"""
    async with db.transaction():
        r = (await _progress(db, [await _shiji(db, seizou_shiji_no)]))[0]
        if r["hozon_joutai_kbn"] not in ("OPEN", "DONE"):
            raise GyoumuError("SEIZOU_SHIJI_JOUTAI", seizou_shiji_no=seizou_shiji_no,
                              joutai=label("T_SEIZOU_SHIJI.JOUTAI_KBN", r["hozon_joutai_kbn"]))
        vals: dict = {}
        if suuryou is not None:
            q = _suuryou(suuryou)
            if q < r["hakkou_suu"]:
                raise GyoumuError("SEIZOU_SUURYOU_KAGEN", suuryou=norm(q), hakkou=norm(r["hakkou_suu"]))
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


async def torikeshi(db: Database, user: str, seizou_shiji_no: str, *, riyuu: str | None = None) -> dict:
    """取消（現品票を1枚も発行していない未完了の指示だけ）。戻り値: shousai と同じ形。
    例外: SEIZOU_SHIJI_JOUTAI, SEIZOU_TORIKESHI_FUKA"""
    async with db.transaction():
        r = await _shiji(db, seizou_shiji_no)
        if r["hozon_joutai_kbn"] != "OPEN":
            raise GyoumuError("SEIZOU_SHIJI_JOUTAI", seizou_shiji_no=seizou_shiji_no,
                              joutai=label("T_SEIZOU_SHIJI.JOUTAI_KBN", r["hozon_joutai_kbn"]))
        if await one(db, "SELECT 1 AS x FROM T_LOT WHERE seizou_shiji_id = $1 AND sakujo_flg = 0 LIMIT 1",
                     [r["seizou_shiji_id"]]):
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
              'hakkou_suu','mi_hakkou_suu','mikanryou_lot_suu'（工程の残る仕掛のロット数）,
              'uchiwake': {'SHIKAKARI'|'YUSOU'|'ZAIKO': {'lot_suu','suuryou': [{'suuryou','tani'}]}},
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
    """製造指示1件（ichiran の1行と同じ項目＋紐づいたロットと工程別の仕掛）。

    戻り値: ichiran の行 ＋ {'lots': [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','butsuri_joutai_kbn',
              'hinshitsu_joutai_kbn','koutei_joutai_kbn','horyuu_flg','shozai_kyoten_cd','step_no','koutei_mei','hakkou'（仕掛開始）,
              'mikanryou'（工程の残る仕掛）}]（数量のあるロットを先に、現品票番号順）,
             'koutei_betsu': [{'koutei_cd','koutei_mei','step_no','lot_suu','suuryou': [{'suuryou','tani'}]}]（工程の残る仕掛の、いまの工程ごと）}
    """
    r = (await _warnings(db, await _progress(db, [await _shiji(db, seizou_shiji_no)])))[0]
    out = _view(r)
    lots = await db.query(LOT_SELECT + """ AND l.seizou_shiji_id = $1
                          ORDER BY (l.genzai_suuryou > 0) DESC, l.genpinhyo_no""", [r["seizou_shiji_id"]])
    start = {x["lot_id"] for x in await db.query(
        "SELECT DISTINCT r.lot_id FROM T_GENPINHYO_HAKKOU_RIREKI r JOIN T_LOT l ON l.lot_id = r.lot_id "
        "WHERE l.seizou_shiji_id = $1 AND r.hakkou_kbn = 'START' AND r.sakujo_flg = 0", [r["seizou_shiji_id"]])}
    sis = await step_info_many(db, [(x["genzai_bop_shiyou_kasho_id"], x["genzai_koutei_group_step_id"]) for x in lots
                                    if x["genzai_bop_shiyou_kasho_id"] and x["genzai_koutei_group_step_id"]])
    rows, betsu = [], {}
    for x in lots:
        si = sis.get((x["genzai_bop_shiyou_kasho_id"], x["genzai_koutei_group_step_id"]))
        mikan = D(x["genzai_suuryou"]) > 0 and x["butsuri_joutai_kbn"] in ("WIP", "TRANSIT") and \
            x["koutei_joutai_kbn"] in ("WAIT", "RUN")
        rows.append({"genpinhyo_no": x["genpinhyo_no"], "itm_cd": x["itm_cd"], "sub1": x["sub1"], "hinmoku_mei": x["hinmoku_mei"],
                     "suuryou": D(x["genzai_suuryou"]), "tani": x["tani"], "butsuri_joutai_kbn": x["butsuri_joutai_kbn"],
                     "hinshitsu_joutai_kbn": x["hinshitsu_joutai_kbn"], "koutei_joutai_kbn": x["koutei_joutai_kbn"],
                     "horyuu_flg": x["horyuu_flg"], "shozai_kyoten_cd": x["shozai_kyoten_cd"],
                     "step_no": si["step_no"] if si else None, "koutei_mei": si["koutei_mei"] if si else None,
                     "hakkou": x["lot_id"] in start, "mikanryou": mikan})
        if mikan and si:
            key = (si["shiyou_jun"], si["step_no"], si["koutei_cd"])
            b = betsu.setdefault(key, {"koutei_cd": si["koutei_cd"], "koutei_mei": si["koutei_mei"], "step_no": si["step_no"],
                                       "lot_suu": 0, "suuryou": {}})
            b["lot_suu"] += 1
            b["suuryou"][x["tani"]] = b["suuryou"].get(x["tani"], Decimal(0)) + D(x["genzai_suuryou"])
    out["lots"] = rows
    out["koutei_betsu"] = [{**b, "suuryou": [{"suuryou": q, "tani": t} for t, q in b["suuryou"].items()]}
                           for _k, b in sorted(betsu.items(), key=lambda kv: kv[0])]
    return out


async def hakkou_kouho(db: Database, kyoten_cd: str) -> list[dict]:
    """現品票発行の画面で選べる製造指示：この拠点の未完了で未発行が残るもの（優先度→納期→番号の順）。
    戻り値: ichiran の行と同じ形"""
    return [r for r in await ichiran(db, kyoten_cd=kyoten_cd, joutai_kbn="OPEN", limit=None) if r["mi_hakkou_suu"] > 0]


async def mi_hakkou_kensuu(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None) -> int:
    """未発行が残る未完了の製造指示の件数（ホームの業務の流れの件数）。"""
    rows = await db.query(_BASE_SQL + """ AND s.joutai_kbn IN ('OPEN', 'DONE') AND ($1::text IS NULL OR h.houjin_cd = $1)
                                          AND ($2::text IS NULL OR k.kyoten_cd = $2)""", [houjin_cd, kyoten_cd])
    return sum(1 for r in await _progress(db, rows) if r["joutai_kbn"] == "OPEN" and r["mi_hakkou_suu"] > 0)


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
             'nouki_bi','fusoku'（引当待ち − この行から作った未完了の指示の未発行・工程の残る仕掛のロット数量。0以上）,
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
    machi = sum((x["mi_hakkou_suu"] + x["mikanryou_suu"] for x in shiji if x["joutai_kbn"] == "OPEN" and x["tani"] == m["tani"]),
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
    戻り値: {受注明細ID: [{'seizou_shiji_no','joutai_kbn','shinchoku','shiji_suuryou','tani','hakkou_suu','mi_hakkou_suu',
                           'mikanryou_suu'（工程の残る仕掛のロットの数量。指示と同じ単位の分）,'nouki_bi'}]}"""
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
                                    GROUP BY 1""", [int_array(r["seizou_shiji_id"] for r in rows)]):
            mikan[x["seizou_shiji_id"]] = D(x["q"])
    out: dict[int, list[dict]] = {}
    for r in rows:
        out.setdefault(r["juchu_meisai_id"], []).append(
            {"seizou_shiji_no": r["seizou_shiji_no"], "joutai_kbn": r["joutai_kbn"], "shinchoku": r["shinchoku"],
             "shiji_suuryou": D(r["shiji_suuryou"]), "tani": r["tani"], "hakkou_suu": r["hakkou_suu"],
             "mi_hakkou_suu": r["mi_hakkou_suu"], "mikanryou_suu": mikan.get(r["seizou_shiji_id"], Decimal(0)),
             "nouki_bi": str(r["nouki_bi"])[:10]})
    return out
