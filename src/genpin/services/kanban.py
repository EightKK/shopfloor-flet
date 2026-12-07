"""かんばん（後補充）：設定の登録・変更・廃止、一覧・詳細（仕掛・在庫・補充待ちの枚数）、現品票発行の確かめ、在庫切れ。

- 生産指示かんばん（仕掛けかんばん）だけを扱う。現品票1枚＝かんばん1枚とみなす。工程間・拠点間の引取りかんばん、仕入先かんばんは
  範囲外。納期は持たない（DESIGN_NOTES 205）。
- 設定（M_KANBAN）＝拠点（作って置く拠点）×対象品目（作って置く品目＝製品BOP の対象品目）ごとの枚数・収容数（在庫1枚あたりの
  数量。対象品目の基準単位）・発行数量（1枚で現品票を発行する数量。発行する品目の基準単位）・発行する品目（最初のステップの
  品目が複数のとき）。製品BOP の版は持たず、発行の時点で対象品目の承認済の版のうち、適用開始日が拠点の今日以前で最も新しい版
  （同じ日なら版の大きい方）を使う。廃止は論理削除（DESIGN_NOTES 206）。
- 数え方（表に持たず毎回ロットから。DESIGN_NOTES 207）：
  仕掛の枚数＝その拠点にある、対象品目の製品BOP（どの版でも）で工程の残るロット（仕掛中・輸送中、工程状態が待ち・着手中、
  数量 > 0、不合格でない）のロット数。かんばんで発行したかは問わない。
  在庫の枚数＝その拠点にある対象品目の在庫ロット（物理状態＝在庫、不合格でない、使用期限が切れていない、基準単位）の数量の
  合計 ÷ 収容数の切り上げ。期限切れは拠点の今日で判定する（使えない在庫なので補充の対象。DESIGN_NOTES 207）。
  補充待ち＝max(0, 枚数 −（仕掛＋在庫）)。在庫切れ＝在庫の枚数が 0。
- 発行（genpinhyo.hakkou の kanban_id）は、製品BOP・品目・拠点・数量が設定どおりで、同じトランザクションで数え直した
  補充待ちが 1 以上のときだけ通す（DESIGN_NOTES 208）。
判断は docs/DESIGN_NOTES.md 205〜。
"""
from __future__ import annotations

import math
from decimal import Decimal

from genpin.db.base import D, Database, insert, norm, one, update
from ._common import LOT_SELECT, first_step_id, first_usage, get_kyoten, int_array, kyoten_kyou, step_info_many, wariate
from .errors import GyoumuError

# 他のサービスから使う内部部品（UI からは使わない。SERVICE_API.md に載せない）
_INTERNAL = ("hakkou_kenshou", "kire_bop_ids")

S_TOUROKU = "KANBAN.TOUROKU"
S_HENKOU = "KANBAN.HENKOU"
S_HAISHI = "KANBAN.HAISHI"


class _Mishitei:
    """「省略（変えない）」の印。None（空にする）と区別する。"""
    def __repr__(self) -> str:
        return "MISHITEI"


_MISHITEI = _Mishitei()

_BASE_SQL = """
SELECT kb.kanban_id, kb.houjin_id, kb.kyoten_id, kb.hinmoku_id, kb.maisuu, kb.shuuyou_suu, kb.hakkou_suuryou,
       kb.hakkou_hinmoku_id, kb.bikou, h.houjin_cd, k.kyoten_cd, k.kyoten_mei, k.timezone,
       i.itm_cd, i.sub1, i.hinmoku_mei, i.kijun_tani AS tani, i.hinmoku_kbn
  FROM M_KANBAN kb
  JOIN M_HOUJIN h ON h.houjin_id = kb.houjin_id
  JOIN M_KYOTEN k ON k.kyoten_id = kb.kyoten_id
  JOIN M_HINMOKU i ON i.hinmoku_id = kb.hinmoku_id
 WHERE kb.sakujo_flg = 0
"""

# 工程の残る仕掛（seizou_shiji の「工程の残る仕掛」と同じ。不合格は数えない）
_SHIKAKARI_COND = """l.sakujo_flg = 0 AND l.genzai_suuryou > 0 AND l.butsuri_joutai_kbn IN ('WIP', 'TRANSIT')
                     AND l.koutei_joutai_kbn IN ('WAIT', 'RUN') AND l.hinshitsu_joutai_kbn <> 'FAIL'"""
_ZAIKO_COND = """l.sakujo_flg = 0 AND l.genzai_suuryou > 0 AND l.butsuri_joutai_kbn = 'STOCK'
                 AND l.hinshitsu_joutai_kbn <> 'FAIL'"""


def _kigen_cond(param: str) -> str:
    """使用期限が切れていない（期限なし、または期限 ≥ 拠点の今日）。param は拠点の今日（date）の式。"""
    return f"(l.shiyou_kigen_bi IS NULL OR l.shiyou_kigen_bi >= {param})"


# ---------------------------------------------------------------------------
# 内部の部品
# ---------------------------------------------------------------------------
def _hin(itm_cd, sub1) -> str:
    return f"{itm_cd} {sub1}" if sub1 else itm_cd


def _suu(v, *, seisuu: bool = False):
    try:
        q = D(v.replace(",", "").strip() if isinstance(v, str) else v)
    except Exception as ex:   # noqa: BLE001
        raise GyoumuError("KANBAN_MAISUU_FUSEI" if seisuu else "SUURYOU_FUSEI", maisuu=v, suuryou=v) from ex
    if not q.is_finite() or q <= 0 or (seisuu and q != q.to_integral_value()):
        raise GyoumuError("KANBAN_MAISUU_FUSEI" if seisuu else "SUURYOU_FUSEI", maisuu=v, suuryou=v)
    return int(q) if seisuu else q


async def _bops(db: Database, rows: list[dict]) -> None:
    """rows（_BASE_SQL の行）に発行に使う製品BOP と発行する品目を足す（版は拠点の今日に有効な承認済の最新）。
    'bop': {'seihin_bop_id','han','tekiyou_kaishi_bi'} | None, 'hakkou_hinmoku': {'hinmoku_id','itm_cd','sub1','hinmoku_mei','tani'}
    | None, 'hinmoku_kouho': 最初のステップの品目（発行する品目の候補）, 'hakkou_dekinai': 発行できない理由（GyoumuError.to_dict）| None"""
    from .seizou_shiji import kyou_of   # 循環 import を避ける
    if not rows:
        return
    bops = await db.query("""SELECT b.seihin_bop_id, b.hinmoku_id, b.han, b.tekiyou_kaishi_bi FROM M_SEIHIN_BOP b
                              WHERE b.hinmoku_id = ANY($1::bigint[]) AND b.joutai_kbn = 'APPROVED' AND b.sakujo_flg = 0
                              ORDER BY b.tekiyou_kaishi_bi DESC, b.han DESC""", [int_array({r["hinmoku_id"] for r in rows})])
    hin_cache: dict[int, list[dict]] = {}
    for r in rows:
        kyou = kyou_of(r["timezone"]).isoformat()
        b = next((x for x in bops if x["hinmoku_id"] == r["hinmoku_id"] and str(x["tekiyou_kaishi_bi"])[:10] <= kyou), None)
        r["bop"] = {"seihin_bop_id": b["seihin_bop_id"], "han": b["han"],
                    "tekiyou_kaishi_bi": str(b["tekiyou_kaishi_bi"])[:10]} if b else None
        r["hakkou_hinmoku"] = None
        r["hinmoku_kouho"] = []
        r["hakkou_dekinai"] = None
        if not b:
            r["hakkou_dekinai"] = GyoumuError("KANBAN_BOP_NASHI", itm_cd=_hin(r["itm_cd"], r["sub1"])).to_dict()
            continue
        if b["seihin_bop_id"] not in hin_cache:
            usage = await first_usage(db, b["seihin_bop_id"])
            w = await wariate(db, usage, await first_step_id(db, usage))
            seen: dict[int, dict] = {}
            for x in w["IN"] + w["OUT"]:
                seen.setdefault(x["hinmoku_id"], {"hinmoku_id": x["hinmoku_id"], "itm_cd": x["itm_cd"], "sub1": x["sub1"],
                                                  "hinmoku_mei": x["hinmoku_mei"], "tani": x["kijun_tani"]})
            if not seen:   # 品目割当の無い製品BOP は対象品目そのものを発行する（genpinhyo.hakkou と同じ）
                seen[r["hinmoku_id"]] = {"hinmoku_id": r["hinmoku_id"], "itm_cd": r["itm_cd"], "sub1": r["sub1"],
                                         "hinmoku_mei": r["hinmoku_mei"], "tani": r["tani"]}
            hin_cache[b["seihin_bop_id"]] = list(seen.values())
        kouho = hin_cache[b["seihin_bop_id"]]
        r["hinmoku_kouho"] = kouho
        if r["hakkou_hinmoku_id"] is not None:
            h = next((x for x in kouho if x["hinmoku_id"] == r["hakkou_hinmoku_id"]), None)
        else:
            h = kouho[0] if len(kouho) == 1 else None
        r["hakkou_hinmoku"] = h
        if h is None:
            r["hakkou_dekinai"] = GyoumuError("KANBAN_HAKKOU_HINMOKU", itm_cd=_hin(r["itm_cd"], r["sub1"]), han=b["han"]).to_dict()


async def _kazoe(db: Database, rows: list[dict]) -> None:
    """rows に仕掛・在庫・補充待ちの枚数を足す（照会2回。ロット数・設定数によらない）。"""
    if not rows:
        return
    ks = int_array({r["kyoten_id"] for r in rows})
    hs = int_array({r["hinmoku_id"] for r in rows})
    wip = {(x["kyoten_id"], x["hinmoku_id"]): int(x["n"]) for x in await db.query(
        f"""SELECT l.shozai_kyoten_id AS kyoten_id, b.hinmoku_id, count(*) AS n FROM T_LOT l
              JOIN M_SEIHIN_BOP b ON b.seihin_bop_id = l.seihin_bop_id
             WHERE {_SHIKAKARI_COND} AND l.shozai_kyoten_id = ANY($1::bigint[]) AND b.hinmoku_id = ANY($2::bigint[])
             GROUP BY 1, 2""", [ks, hs])}
    kyou = {r["kyoten_id"]: kyoten_kyou(r["timezone"]) for r in rows}   # 拠点の今日（使用期限の判定）
    stock = {(x["kyoten_id"], x["hinmoku_id"], x["tani"]): D(x["q"]) for x in await db.query(
        f"""SELECT l.shozai_kyoten_id AS kyoten_id, l.hinmoku_id, l.tani, sum(l.genzai_suuryou) AS q FROM T_LOT l
              JOIN unnest($3::bigint[], $4::date[]) AS t(kyoten_id, kyou) ON t.kyoten_id = l.shozai_kyoten_id
             WHERE {_ZAIKO_COND} AND {_kigen_cond("t.kyou")} AND l.hinmoku_id = ANY($2::bigint[])
               AND l.shozai_kyoten_id = ANY($1::bigint[])
             GROUP BY 1, 2, 3""", [ks, hs, int_array(sorted(kyou)), "{" + ",".join(kyou[k] for k in sorted(kyou)) + "}"])}
    for r in rows:
        shuuyou = D(r["shuuyou_suu"])
        q = stock.get((r["kyoten_id"], r["hinmoku_id"], r["tani"]), Decimal(0))
        zaiko = int(math.ceil(q / shuuyou)) if q > 0 else 0
        shikakari = wip.get((r["kyoten_id"], r["hinmoku_id"]), 0)
        r.update({"shikakari_maisuu": shikakari, "zaiko_maisuu": zaiko, "zaiko_suuryou": q,
                  "hojuu_machi": max(0, int(r["maisuu"]) - shikakari - zaiko), "zaiko_kire": zaiko == 0})


def _view(r: dict) -> dict:
    hh = r.get("hakkou_hinmoku")
    return {"kanban_id": r["kanban_id"], "houjin_cd": r["houjin_cd"], "kyoten_cd": r["kyoten_cd"], "kyoten_mei": r["kyoten_mei"],
            "hinmoku_id": r["hinmoku_id"], "itm_cd": r["itm_cd"], "sub1": r["sub1"], "hinmoku_mei": r["hinmoku_mei"],
            "hinmoku_kbn": r["hinmoku_kbn"], "tani": r["tani"], "maisuu": int(r["maisuu"]), "shuuyou_suu": D(r["shuuyou_suu"]),
            "hakkou_suuryou": D(r["hakkou_suuryou"]), "hakkou_hinmoku_id": r["hakkou_hinmoku_id"], "bikou": r["bikou"],
            "shikakari_maisuu": r["shikakari_maisuu"], "zaiko_maisuu": r["zaiko_maisuu"], "zaiko_suuryou": r["zaiko_suuryou"],
            "hojuu_machi": r["hojuu_machi"], "zaiko_kire": r["zaiko_kire"], "bop": r["bop"],
            "hakkou_hinmoku": hh, "hakkou_tani": hh["tani"] if hh else None, "hinmoku_kouho": r["hinmoku_kouho"],
            "hakkou_dekinai": r["hakkou_dekinai"]}


def _jun(r: dict):
    """並び：在庫切れ → 補充待ちの割合の大きい順 → 品目（DESIGN_NOTES 209）。"""
    return (0 if r["zaiko_kire"] else 1, -(Decimal(r["hojuu_machi"]) / Decimal(int(r["maisuu"]))), r["itm_cd"], r["sub1"] or "",
            r["kyoten_cd"])


async def _rows(db: Database, where: str = "", params: list | None = None) -> list[dict]:
    rows = await db.query(_BASE_SQL + where, params or [])
    await _bops(db, rows)
    await _kazoe(db, rows)
    return rows


async def _kanban(db: Database, kanban_id: int) -> dict:
    rows = await _rows(db, " AND kb.kanban_id = $1", [int(kanban_id)])
    if not rows:
        raise GyoumuError("MASTER_NASHI", taishou="かんばん", cd=kanban_id)
    return rows[0]


# ---------------------------------------------------------------------------
# 一覧・詳細
# ---------------------------------------------------------------------------
async def ichiran(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None) -> list[dict]:
    """かんばんの一覧（有効な設定）。並びは 在庫切れ → 補充待ちの割合の大きい順 → 品目。

    戻り値: [{'kanban_id','houjin_cd','kyoten_cd','kyoten_mei','hinmoku_id','itm_cd','sub1','hinmoku_mei','hinmoku_kbn',
              'tani'（対象品目の基準単位）,'maisuu','shuuyou_suu','hakkou_suuryou','hakkou_hinmoku_id'（設定の値。省略は None）,'bikou',
              'shikakari_maisuu','zaiko_maisuu','zaiko_suuryou','hojuu_machi'（補充待ちの枚数）,'zaiko_kire': bool,
              'bop': {'seihin_bop_id','han','tekiyou_kaishi_bi'}|None（発行に使う版）,
              'hakkou_hinmoku': {'hinmoku_id','itm_cd','sub1','hinmoku_mei','tani'}|None,'hakkou_tani',
              'hinmoku_kouho': [最初のステップの品目],'hakkou_dekinai': GyoumuError.to_dict()|None（発行できない理由）}]
    """
    rows = await _rows(db, " AND ($1::text IS NULL OR h.houjin_cd = $1) AND ($2::text IS NULL OR k.kyoten_cd = $2)",
                       [houjin_cd, kyoten_cd])
    rows.sort(key=_jun)
    return [_view(r) for r in rows]


async def shousai(db: Database, kanban_id: int) -> dict:
    """かんばん1件（ichiran の1行＋回っているロット）。

    戻り値: ichiran の行 ＋ {'lots': [{'genpinhyo_no','kubun'（SHIKAKARI 仕掛／ZAIKO 在庫）,'itm_cd','sub1','hinmoku_mei',
              'suuryou','tani','butsuri_joutai_kbn','koutei_joutai_kbn','horyuu_flg','step_no','koutei_mei','seizou_shiji_no','han'}]
              （仕掛を工程の順に、在庫を現品票番号順に）}
    """
    r = await _kanban(db, kanban_id)
    out = _view(r)
    lots = await db.query(LOT_SELECT + f""" AND l.shozai_kyoten_id = $1 AND (
                            (({_SHIKAKARI_COND}) AND l.seihin_bop_id IN (SELECT seihin_bop_id FROM M_SEIHIN_BOP WHERE hinmoku_id = $2))
                            OR (({_ZAIKO_COND}) AND {_kigen_cond("$4::date")} AND l.hinmoku_id = $2 AND l.tani = $3))
                          ORDER BY l.genpinhyo_no""", [r["kyoten_id"], r["hinmoku_id"], r["tani"], kyoten_kyou(r["timezone"])])
    han = {x["seihin_bop_id"]: x["han"] for x in await db.query(
        "SELECT seihin_bop_id, han FROM M_SEIHIN_BOP WHERE hinmoku_id = $1", [r["hinmoku_id"]])}
    sis = await step_info_many(db, [(x["genzai_bop_shiyou_kasho_id"], x["genzai_koutei_group_step_id"]) for x in lots
                                    if x["butsuri_joutai_kbn"] != "STOCK" and x["genzai_bop_shiyou_kasho_id"]
                                    and x["genzai_koutei_group_step_id"]])
    rows = []
    for x in lots:
        zaiko = x["butsuri_joutai_kbn"] == "STOCK"
        si = None if zaiko else sis.get((x["genzai_bop_shiyou_kasho_id"], x["genzai_koutei_group_step_id"]))
        rows.append({"genpinhyo_no": x["genpinhyo_no"], "kubun": "ZAIKO" if zaiko else "SHIKAKARI", "itm_cd": x["itm_cd"],
                     "sub1": x["sub1"], "hinmoku_mei": x["hinmoku_mei"], "suuryou": D(x["genzai_suuryou"]), "tani": x["tani"],
                     "butsuri_joutai_kbn": x["butsuri_joutai_kbn"], "koutei_joutai_kbn": x["koutei_joutai_kbn"],
                     "horyuu_flg": x["horyuu_flg"], "step_no": si["step_no"] if si else None,
                     "koutei_mei": si["koutei_mei"] if si else None, "seizou_shiji_no": x["seizou_shiji_no"],
                     "han": han.get(x["seihin_bop_id"]), "_jun": (si["shiyou_jun"], si["step_no"]) if si else (0, 0)})
    rows.sort(key=lambda x: (x["kubun"] != "SHIKAKARI", x.pop("_jun") if x["kubun"] == "SHIKAKARI" else (0, 0),
                             x["genpinhyo_no"]))
    for x in rows:
        x.pop("_jun", None)
    out["lots"] = rows
    return out


async def hojuu_machi_maisuu(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None) -> int:
    """補充待ちの枚数の合計（ホームの業務の流れの件数）。"""
    return sum(r["hojuu_machi"] for r in await ichiran(db, houjin_cd=houjin_cd, kyoten_cd=kyoten_cd))


async def kire_bop_ids(db: Database, kyoten_id: int, kyou: str) -> set[int]:
    """この拠点の在庫切れのかんばんの対象品目を作る製品BOP（どの版でも）。工程実績入力の作業リストの並び・印に使う。
    kyou は拠点の今日（使用期限の判定）。照会1回（ロット数・設定数によらない。DESIGN_NOTES 209）。
    在庫の枚数が 0 ⇔ 在庫の数量の合計が 0（切り上げのため）。"""
    return {x["seihin_bop_id"] for x in await db.query(
        f"""SELECT b.seihin_bop_id FROM M_KANBAN kb
              JOIN M_HINMOKU i ON i.hinmoku_id = kb.hinmoku_id
              JOIN M_SEIHIN_BOP b ON b.hinmoku_id = kb.hinmoku_id AND b.sakujo_flg = 0
             WHERE kb.sakujo_flg = 0 AND kb.kyoten_id = $1
               AND NOT EXISTS (SELECT 1 FROM T_LOT l WHERE {_ZAIKO_COND} AND {_kigen_cond("$2::date")}
                                  AND l.shozai_kyoten_id = kb.kyoten_id
                                  AND l.hinmoku_id = kb.hinmoku_id AND l.tani = i.kijun_tani)""", [kyoten_id, kyou])}


# ---------------------------------------------------------------------------
# 発行の確かめ（genpinhyo.hakkou が呼ぶ）
# ---------------------------------------------------------------------------
async def hakkou_kenshou(db: Database, kanban_id: int, *, seihin_bop_id: int, hinmoku_id: int, kyoten_id: int,
                         suuryou: Decimal) -> dict:
    """かんばんで現品票を発行できるか。製品BOP（今日使う版）・発行する品目・拠点・数量が設定どおりで、補充待ちが 1 以上。
    呼び出し側のトランザクションの中で数え直す（DESIGN_NOTES 208）。
    戻り値: ichiran の行と同じ形。例外: MASTER_NASHI, KANBAN_BOP_NASHI, KANBAN_HAKKOU_HINMOKU, KANBAN_FUICCHI, KANBAN_HOJUU_NASHI"""
    r = await _kanban(db, kanban_id)
    if r["hakkou_dekinai"]:
        e = r["hakkou_dekinai"]
        raise GyoumuError(e["code"], **e["detail"])
    hin = _hin(r["itm_cd"], r["sub1"])
    hh = r["hakkou_hinmoku"]
    chigai = None
    if r["kyoten_id"] != kyoten_id:
        k = await get_kyoten(db, kyoten_id=kyoten_id)
        chigai = ("拠点", r["kyoten_cd"], k["kyoten_cd"])
    elif r["bop"]["seihin_bop_id"] != seihin_bop_id:
        b = await one(db, "SELECT han FROM M_SEIHIN_BOP WHERE seihin_bop_id = $1", [seihin_bop_id]) or {}
        chigai = ("製品BOP の版", f"版{r['bop']['han']}", f"版{b.get('han', seihin_bop_id)}")
    elif hh["hinmoku_id"] != hinmoku_id:
        i = await one(db, "SELECT itm_cd, sub1 FROM M_HINMOKU WHERE hinmoku_id = $1", [hinmoku_id]) or {}
        chigai = ("発行する品目", _hin(hh["itm_cd"], hh["sub1"]), _hin(i.get("itm_cd", hinmoku_id), i.get("sub1")))
    elif D(suuryou) != D(r["hakkou_suuryou"]):
        chigai = ("数量", f"{norm(D(r['hakkou_suuryou']))} {hh['tani']}", f"{norm(D(suuryou))} {hh['tani']}")
    if chigai:
        raise GyoumuError("KANBAN_FUICCHI", hin=hin, kyoten_cd=r["kyoten_cd"], koumoku=chigai[0], settei=chigai[1],
                          shitei=chigai[2])
    if r["hojuu_machi"] < 1:
        raise GyoumuError("KANBAN_HOJUU_NASHI", hin=hin, kyoten_cd=r["kyoten_cd"], maisuu=r["maisuu"],
                          shikakari=r["shikakari_maisuu"], zaiko=r["zaiko_maisuu"])
    return _view(r)


# ---------------------------------------------------------------------------
# 設定の登録・変更・廃止
# ---------------------------------------------------------------------------
async def _settei_kenshou(db: Database, r: dict) -> None:
    """設定の行（_BASE_SQL の形に maisuu などを入れたもの）を確かめる。製品BOP が無い・発行する品目が決まらない・
    発行する品目が対象品目と違うのに発行数量が無い、は業務エラー。"""
    await _bops(db, [r])
    if r["hakkou_dekinai"]:
        e = r["hakkou_dekinai"]
        raise GyoumuError(e["code"], **e["detail"])
    if r["hakkou_hinmoku_id"] is not None and r["hakkou_hinmoku"] is None:
        raise GyoumuError("KANBAN_HAKKOU_HINMOKU", itm_cd=_hin(r["itm_cd"], r["sub1"]), han=r["bop"]["han"])


async def touroku(db: Database, user: str, *, kyoten_cd: str, hinmoku_id: int, maisuu, shuuyou_suu, hakkou_suuryou=None,
                  hakkou_hinmoku_id: int | None = None, bikou: str | None = None) -> dict:
    """かんばんの設定を登録する。

    引数: kyoten_cd＝作って置く拠点（品目の法人の拠点。外注先は不可）、hinmoku_id＝対象品目（承認済の製品BOP がある品目）、
          maisuu＝枚数（1以上の整数）、shuuyou_suu＝収容数（対象品目の基準単位。正の数）、
          hakkou_suuryou＝発行数量（発行する品目の基準単位。正の数。省略は、発行する品目が対象品目と同じなら収容数）、
          hakkou_hinmoku_id＝発行する品目（製品BOP の最初のステップの品目。1つなら省略可）、bikou＝備考
    記録: M_KANBAN
    戻り値: shousai と同じ形
    例外: MASTER_NASHI, KANBAN_KYOTEN_FUSEI, KANBAN_JUUFUKU, KANBAN_BOP_NASHI, KANBAN_HAKKOU_HINMOKU, KANBAN_MAISUU_FUSEI,
          KANBAN_HAKKOU_SUURYOU_NASHI, SUURYOU_FUSEI
    """
    mai = _suu(maisuu, seisuu=True)
    shuuyou = _suu(shuuyou_suu)
    async with db.transaction():
        k = await get_kyoten(db, kyoten_cd)
        item = await one(db, "SELECT * FROM M_HINMOKU WHERE hinmoku_id = $1 AND sakujo_flg = 0", [hinmoku_id])
        if not item:
            raise GyoumuError("MASTER_NASHI", taishou="品目", cd=hinmoku_id)
        if item["houjin_id"] != k["houjin_id"] or k["kyoten_kbn"] == "SUBCON":
            raise GyoumuError("KANBAN_KYOTEN_FUSEI", kyoten_cd=k["kyoten_cd"])
        if await one(db, "SELECT 1 AS x FROM M_KANBAN WHERE kyoten_id = $1 AND hinmoku_id = $2 AND sakujo_flg = 0",
                     [k["kyoten_id"], hinmoku_id]):
            raise GyoumuError("KANBAN_JUUFUKU", kyoten_cd=k["kyoten_cd"], itm_cd=_hin(item["itm_cd"], item["sub1"]))
        r = {"kanban_id": None, "houjin_id": k["houjin_id"], "kyoten_id": k["kyoten_id"], "hinmoku_id": hinmoku_id,
             "hakkou_hinmoku_id": int(hakkou_hinmoku_id) if hakkou_hinmoku_id else None, "timezone": k["timezone"],
             "itm_cd": item["itm_cd"], "sub1": item["sub1"], "hinmoku_mei": item["hinmoku_mei"], "tani": item["kijun_tani"]}
        await _settei_kenshou(db, r)
        hq = _hakkou_suuryou(r, hakkou_suuryou, shuuyou)
        kid = await insert(db, "M_KANBAN", {
            "houjin_id": k["houjin_id"], "kyoten_id": k["kyoten_id"], "hinmoku_id": hinmoku_id, "maisuu": mai,
            "shuuyou_suu": shuuyou, "hakkou_suuryou": hq, "hakkou_hinmoku_id": r["hakkou_hinmoku_id"],
            "bikou": (bikou or "").strip() or None}, user, S_TOUROKU)
    return await shousai(db, kid)


def _hakkou_suuryou(r: dict, hakkou_suuryou, shuuyou: Decimal) -> Decimal:
    if hakkou_suuryou is not None and str(hakkou_suuryou).strip() != "":
        return _suu(hakkou_suuryou)
    if r["hakkou_hinmoku"]["hinmoku_id"] != r["hinmoku_id"]:
        raise GyoumuError("KANBAN_HAKKOU_SUURYOU_NASHI")
    return shuuyou


async def henkou(db: Database, user: str, kanban_id: int, *, maisuu=None, shuuyou_suu=None, hakkou_suuryou=None,
                 hakkou_hinmoku_id=_MISHITEI, bikou=_MISHITEI) -> dict:
    """枚数・収容数・発行数量・発行する品目・備考を変える（None は変えない。発行する品目・備考は None で空にする）。
    枚数を減らして仕掛・在庫より少なくしてもよい（補充待ちが 0 になり、在庫が減るまで発行しない）。
    戻り値: shousai と同じ形。例外: MASTER_NASHI, KANBAN_MAISUU_FUSEI, SUURYOU_FUSEI, KANBAN_HAKKOU_HINMOKU, KANBAN_BOP_NASHI"""
    async with db.transaction():
        r = await _kanban(db, kanban_id)
        vals: dict = {}
        if maisuu is not None:
            vals["maisuu"] = _suu(maisuu, seisuu=True)
        if shuuyou_suu is not None:
            vals["shuuyou_suu"] = _suu(shuuyou_suu)
        if hakkou_suuryou is not None:
            vals["hakkou_suuryou"] = _suu(hakkou_suuryou)
        if not isinstance(hakkou_hinmoku_id, _Mishitei):
            vals["hakkou_hinmoku_id"] = int(hakkou_hinmoku_id) if hakkou_hinmoku_id else None
            r["hakkou_hinmoku_id"] = vals["hakkou_hinmoku_id"]
            await _settei_kenshou(db, r)
        if not isinstance(bikou, _Mishitei):
            vals["bikou"] = (bikou or "").strip() or None
        if vals:
            await update(db, "M_KANBAN", r["kanban_id"], vals, user, S_HENKOU)
    return await shousai(db, kanban_id)


async def haishi(db: Database, user: str, kanban_id: int) -> dict:
    """設定を廃止する（論理削除）。回っているロットはそのまま。戻り値: {'kanban_id','itm_cd','sub1','kyoten_cd'}
    例外: MASTER_NASHI"""
    async with db.transaction():
        r = await one(db, _BASE_SQL + " AND kb.kanban_id = $1", [int(kanban_id)])
        if not r:
            raise GyoumuError("MASTER_NASHI", taishou="かんばん", cd=kanban_id)
        await update(db, "M_KANBAN", r["kanban_id"], {"sakujo_flg": 1}, user, S_HAISHI)
    return {"kanban_id": r["kanban_id"], "itm_cd": r["itm_cd"], "sub1": r["sub1"], "kyoten_cd": r["kyoten_cd"]}


async def taishou_kouho(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """設定の画面で選べる対象品目：承認済の製品BOP の対象品目（法人の品目）。
    戻り値: [{'hinmoku_id','houjin_cd','itm_cd','sub1','hinmoku_mei','kijun_tani','hinmoku_kbn'}]（品目コード順）"""
    return await db.query("""SELECT DISTINCT i.hinmoku_id, h.houjin_cd, i.itm_cd, i.sub1, i.hinmoku_mei, i.kijun_tani, i.hinmoku_kbn
                               FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                               JOIN M_HOUJIN h ON h.houjin_id = i.houjin_id
                              WHERE b.joutai_kbn = 'APPROVED' AND b.sakujo_flg = 0 AND i.sakujo_flg = 0
                                AND ($1::text IS NULL OR h.houjin_cd = $1)
                              ORDER BY i.itm_cd, i.sub1""", [houjin_cd])


async def hinmoku_kouho(db: Database, hinmoku_id: int, kyoten_cd: str) -> dict:
    """設定の画面で、対象品目を選んだときの発行に使う製品BOP と発行する品目の候補（kyoten_cd の今日で版を選ぶ）。
    戻り値: {'bop': {'seihin_bop_id','han','tekiyou_kaishi_bi'}|None, 'hinmoku_kouho': [...], 'hakkou_dekinai'}"""
    k = await get_kyoten(db, kyoten_cd)
    item = await one(db, "SELECT * FROM M_HINMOKU WHERE hinmoku_id = $1 AND sakujo_flg = 0", [hinmoku_id])
    if not item:
        raise GyoumuError("MASTER_NASHI", taishou="品目", cd=hinmoku_id)
    r = {"hinmoku_id": hinmoku_id, "hakkou_hinmoku_id": None, "timezone": k["timezone"], "itm_cd": item["itm_cd"],
         "sub1": item["sub1"], "hinmoku_mei": item["hinmoku_mei"], "tani": item["kijun_tani"]}
    await _bops(db, [r])
    dek = r["hakkou_dekinai"] if r["hakkou_dekinai"] and r["hakkou_dekinai"]["code"] == "KANBAN_BOP_NASHI" else None
    return {"bop": r["bop"], "hinmoku_kouho": r["hinmoku_kouho"], "hakkou_dekinai": dek}
