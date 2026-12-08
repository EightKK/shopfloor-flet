"""倉庫：出荷のロット配分とピッキング、棚卸。

出荷の配分（設計書に無い機能。DESIGN_NOTES 53〜56）：
  出荷予定（出荷先・品目・数量・参照番号）に在庫ロットを先入れ先出しで配分し、出荷を「準備」（T_SHUKKA.JOUTAI_KBN＝PREP）で
  作る。配分したロットと数量は出荷明細。ピッキング＝配分したロットをスキャンして拠点の出荷場（保管場所の区分＝SHIP）へ移す
  （一部の数量だけ配分したロットはその場で分割する。理由＝出荷単位調整）。全部が出荷場にそろったら出荷を確定する
  （idou.shukka と同じ受払・状態の更新。法人間なら相手法人で受入できる）。受注なしの配分の参照番号（相手伝票番号）は文字列だけで
  照合しない。受注（services/juchu.py）の出荷準備も同じ準備中の出荷を作り、ピッキング・確定・取消はここで行う（確定で受注の出荷済数、
  取消で引当中に戻す。DESIGN_NOTES 126）。受注の引当中の数量は配分しない（DESIGN_NOTES 123）。
棚卸：拠点の在庫・仕掛のロットを並べて始め、実棚数量を入れるたびにその時点のロットの数量を帳簿として取り直して
差異（実棚−帳簿）を残し、確定で差異を今の数量に加える受払（棚卸調整、発生元＝棚卸）にする（DESIGN_NOTES 56・217）。
"""
from __future__ import annotations

from decimal import Decimal

from genpin.db.base import D, Database, insert, norm, one, update, utcnow
from genpin.schema.codes import label
from ._common import (BUZAI_SHIYOU_CHUU_SQL, FIFO_ORDER, LOT_SELECT, add_ukeharai, get_kyoten, get_lot, int_array,
                      kyoten_kyou, lot_summary, next_doc_no, shukka_kensa_mi)
from .errors import GyoumuError
from ._lot_joutai import lot_koushin
from . import _hikiate as H
from . import idou
from . import seizou_shiji
from .lot_henkan import bunkatsu

S_HAIBUN = "SOUKO.HAIBUN"
S_PICKING = "SOUKO.PICKING"
S_KAKUTEI = "SOUKO.SHUKKA_KAKUTEI"
S_HAIBUN_TORIKESHI = "SOUKO.HAIBUN_TORIKESHI"
S_TANA_KAISHI = "SOUKO.TANAOROSHI_KAISHI"
S_TANA_NYUURYOKU = "SOUKO.TANAOROSHI_NYUURYOKU"
S_TANA_KAKUTEI = "SOUKO.TANAOROSHI_KAKUTEI"

SHUKKASAKI = {"CUSTOMER": "顧客", "GROUP": "グループ法人", "SUBCON": "外注先（有償支給）"}


# ---------------------------------------------------------------------------
# 内部の部品
# ---------------------------------------------------------------------------
async def _shukkaba(db: Database, k: dict) -> dict:
    r = await one(db, "SELECT hokan_basho_id, hokan_basho_cd, hokan_basho_mei FROM M_HOKAN_BASHO WHERE kyoten_id = $1 "
                      "AND hokan_basho_kbn = 'SHIP' AND sakujo_flg = 0 ORDER BY hokan_basho_id LIMIT 1", [k["kyoten_id"]])
    if not r:
        raise GyoumuError("SHUKKABA_NASHI", kyoten_cd=k["kyoten_cd"])
    return r


async def _shukka(db: Database, shukka_no: str, joutai: tuple = ("PREP",)) -> dict:
    s = await one(db, "SELECT * FROM T_SHUKKA WHERE shukka_no = $1 AND sakujo_flg = 0", [shukka_no])
    if not s:
        raise GyoumuError("MASTER_NASHI", taishou="出荷", cd=shukka_no)
    if s["joutai_kbn"] not in joutai:
        raise GyoumuError("SHUKKA_JOUTAI", shukka_no=shukka_no, joutai=label("T_SHUKKA.JOUTAI_KBN", s["joutai_kbn"]))
    return s


# 受注の引当中の数量（配分できるのはロットの数量からこれを引いた分。DESIGN_NOTES 123）
_HIKIATE_SUU = """COALESCE((SELECT sum(h.hikiate_suuryou) FROM T_JUCHU_HIKIATE h
                             WHERE h.lot_id = l.lot_id AND h.joutai_kbn = 'HIKIATE' AND h.sakujo_flg = 0), 0)"""
_KANOU = """ AND l.genzai_suuryou > """ + _HIKIATE_SUU + """ AND l.genzai_suuryou > 0 AND l.butsuri_joutai_kbn = 'STOCK' AND l.horyuu_flg = 0
             AND l.hinshitsu_joutai_kbn <> 'FAIL'
             AND NOT EXISTS (""" + BUZAI_SHIYOU_CHUU_SQL.replace("SELECT min(bj.koutei_jisseki_no)", "SELECT 1") + """)
             AND NOT EXISTS (SELECT 1 FROM T_SHUKKA_MEISAI m JOIN T_SHUKKA s ON s.shukka_id = m.shukka_id
                              WHERE m.lot_id = l.lot_id AND m.sakujo_flg = 0 AND s.joutai_kbn = 'PREP' AND s.sakujo_flg = 0)"""
# 使用期限が切れていない（$n＝拠点の今日）。出荷前検査が済んでいない（顧客向けで出荷前検査が要る品目の、品質が合格・条件付きでない）
# ロットの条件（i＝M_HINMOKU。DESIGN_NOTES 172・175）
_KIGEN = " AND (l.shiyou_kigen_bi IS NULL OR l.shiyou_kigen_bi >= ${}::date)"
_KENSA_MI = "(i.shukka_kensa_flg = 1 AND l.hinshitsu_joutai_kbn NOT IN ('PASS', 'COND'))"


def _kanou(kyou_no: int, shukkasaki_kbn: str | None) -> str:
    """配分できるロットの条件（_KANOU＋期限切れでない＋顧客向けなら出荷前検査済み）。kyou_no＝拠点の今日のパラメータ番号。"""
    return _KANOU + _KIGEN.format(kyou_no) + (f" AND NOT {_KENSA_MI}" if shukkasaki_kbn == "CUSTOMER" else "")


# ---------------------------------------------------------------------------
# 出荷の配分
# ---------------------------------------------------------------------------
async def haibun_kanou_zaiko(db: Database, kyoten_cd: str, shukkasaki_kbn: str | None = None) -> list[dict]:
    """拠点で配分できる在庫（在庫・数量あり・保留でも不合格でもない・使用期限が切れていない・ほかの出荷準備に配分されていない）を
    品目ごとに。受注の引当中の数量は除く（数量＝ロットの数量−引当中。引当で空きの無いロットは数えない）。
    shukkasaki_kbn＝'CUSTOMER'（顧客向け）なら、出荷前検査が要る品目で検査が済んでいない（品質が合格・条件付きでない）ロットも除き、
    その数量を 'kensa_mi_suuryou' に出す（それしか無い品目も 数量0 の行で出す。DESIGN_NOTES 175）。

    戻り値: [{'hinmoku_id','itm_cd','sub1','hinmoku_mei','tani','lot_suu','suuryou','kensa_mi_suuryou'}]（品目コード順）
    """
    k = await get_kyoten(db, kyoten_cd)
    kyou = kyoten_kyou(k["timezone"])
    rows = await db.query("""SELECT i.hinmoku_id, i.itm_cd, i.sub1, i.hinmoku_mei, l.tani, count(*)::int AS lot_suu,
                                    sum(l.genzai_suuryou - """ + _HIKIATE_SUU + """) AS suuryou
                               FROM T_LOT l JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                              WHERE l.sakujo_flg = 0 AND l.shozai_kyoten_id = $1""" + _kanou(2, shukkasaki_kbn) + """
                              GROUP BY i.hinmoku_id, i.itm_cd, i.sub1, i.hinmoku_mei, l.tani
                              ORDER BY i.itm_cd, i.sub1""", [k["kyoten_id"], kyou])
    for r in rows:
        r["kensa_mi_suuryou"] = Decimal(0)
    if shukkasaki_kbn == "CUSTOMER":
        by = {(r["hinmoku_id"], r["tani"]): r for r in rows}
        for m in await db.query("""SELECT i.hinmoku_id, i.itm_cd, i.sub1, i.hinmoku_mei, l.tani,
                                          sum(l.genzai_suuryou - """ + _HIKIATE_SUU + """) AS suuryou
                                     FROM T_LOT l JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                                    WHERE l.sakujo_flg = 0 AND l.shozai_kyoten_id = $1""" + _kanou(2, None) + " AND " + _KENSA_MI + """
                                    GROUP BY i.hinmoku_id, i.itm_cd, i.sub1, i.hinmoku_mei, l.tani""", [k["kyoten_id"], kyou]):
            r = by.get((m["hinmoku_id"], m["tani"]))
            if r is None:
                r = by[(m["hinmoku_id"], m["tani"])] = {**m, "lot_suu": 0, "suuryou": Decimal(0)}
                rows.append(r)
            r["kensa_mi_suuryou"] = D(m["suuryou"])
        rows.sort(key=lambda r: (r["itm_cd"], r["sub1"] or ""))
    return rows


async def haibun(db: Database, user: str, *, kyoten_cd: str, shukkasaki_kbn: str, gyou: list[dict],
                 torihikisaki_cd: str | None = None, aite_houjin_cd: str | None = None,
                 gaibu_denpyou_no: str | None = None) -> dict:
    """出荷予定にロットを配分し、出荷を準備（PREP）で作る。

    引数: gyou＝[{'hinmoku_id', 'suuryou'}]（品目ごとの出荷数量）、shukkasaki_kbn＝CUSTOMER/GROUP/SUBCON（idou.shukka と同じ）、
          gaibu_denpyou_no＝参照番号（受注番号など。照合しない）
    配分: 拠点の配分できる在庫（haibun_kanou_zaiko の条件。顧客向けは出荷前検査が済んだロットだけ）を、先入れ先出し
          （使用期限の早い順〈期限なしは最後〉→ 製造日の古い順 → 現品票番号。DESIGN_NOTES 171）に全量ずつ取り、
          最後のロットは必要な数量だけ（ピッキングで分割する）。受注の引当中の数量は使わない（ロットの数量−引当中まで）。
    記録: T_SHUKKA（準備、出荷日時なし）、T_SHUKKA_MEISAI（配分したロットと数量）。受払・ロットはまだ動かさない。
    戻り値: shukka_junbi_shousai と同じ形
    例外: HAIBUN_GYOU_NASHI、HAIBUN_ZAIKO_FUSOKU、SUURYOU_FUSEI、SHUKKA_SAKI_FUMEI、MASTER_NASHI
    """
    gyou = [g for g in gyou or [] if g.get("hinmoku_id")]
    if not gyou:
        raise GyoumuError("HAIBUN_GYOU_NASHI")
    async with db.transaction():
        k = await get_kyoten(db, kyoten_cd)
        tori_id, aite_id = await idou._shukkasaki(db, k, shukkasaki_kbn, torihikisaki_cd, aite_houjin_cd)
        plan = []
        for g in gyou:
            need = D(g["suuryou"])
            if need <= 0:
                raise GyoumuError("SUURYOU_FUSEI", suuryou=g["suuryou"])
            lots = await db.query("SELECT * FROM (" + LOT_SELECT + " AND l.shozai_kyoten_id = $1 AND l.hinmoku_id = $2"
                                  + _kanou(3, shukkasaki_kbn) + ") l ORDER BY " + FIFO_ORDER,
                                  [k["kyoten_id"], int(g["hinmoku_id"]), kyoten_kyou(k["timezone"])])
            hk = await H.hikiate_map(db, [x["lot_id"] for x in lots])
            for x in lots:
                x["aki"] = D(x["genzai_suuryou"]) - hk.get(x["lot_id"], Decimal(0))
            kanou = sum((x["aki"] for x in lots), Decimal(0))
            if kanou < need:
                item = await one(db, "SELECT itm_cd, sub1 FROM M_HINMOKU WHERE hinmoku_id = $1", [int(g["hinmoku_id"])])
                raise GyoumuError("HAIBUN_ZAIKO_FUSOKU", itm_cd=f"{item['itm_cd']} {item['sub1'] or ''}".strip() if item else "",
                                  hitsuyou=norm(need), kanou=norm(kanou))
            rest = need
            for x in lots:
                if rest <= 0:
                    break
                q = min(rest, x["aki"])
                plan.append((x, q))
                rest -= q
        now = utcnow()
        no = await next_doc_no(db, "T_SHUKKA", "shukka_no", "SH", k, now)
        sid = await insert(db, "T_SHUKKA", {"houjin_id": k["houjin_id"], "shukka_no": no, "shukkasaki_kbn": shukkasaki_kbn,
                                            "kyoten_id": k["kyoten_id"], "torihikisaki_id": tori_id,
                                            "aite_houjin_id": aite_id, "gaibu_denpyou_no": gaibu_denpyou_no,
                                            "shukka_nichiji": None, "joutai_kbn": "PREP"}, user, S_HAIBUN)
        for x, q in plan:
            await insert(db, "T_SHUKKA_MEISAI", {"shukka_id": sid, "lot_id": x["lot_id"], "suuryou": q}, user, S_HAIBUN)
    return await shukka_junbi_shousai(db, no)


async def shukka_junbi_ichiran(db: Database, kyoten_cd: str | None = None) -> list[dict]:
    """準備中の出荷（配分済み・未確定）。進み具合つき。新しい順。

    戻り値: [{'shukka_no','shukkasaki_kbn','saki_mei','gaibu_denpyou_no','kyoten_cd','touroku_nichiji',
              'lot_suu','picking_zumi','hinmoku': '品目の要約',
              'juchu_nos': [受注番号]（受注から出荷準備した出荷。受注なしは空）}]
    """
    rows = await db.query("""SELECT s.shukka_no, s.shukkasaki_kbn, s.gaibu_denpyou_no, s.touroku_nichiji, k.kyoten_cd,
                                    COALESCE(t.torihikisaki_mei, '法人' || a.houjin_cd || ' ' || a.houjin_mei) AS saki_mei,
                                    count(m.shukka_meisai_id)::int AS lot_suu,
                                    count(m.shukka_meisai_id) FILTER (WHERE b.hokan_basho_kbn = 'SHIP'
                                          AND m.suuryou = l.genzai_suuryou)::int AS picking_zumi,
                                    string_agg(DISTINCT i.itm_cd || CASE WHEN i.sub1 <> '' THEN ' ' || i.sub1 ELSE '' END, '・')
                                        AS hinmoku
                               FROM T_SHUKKA s JOIN M_KYOTEN k ON k.kyoten_id = s.kyoten_id
                               LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = s.torihikisaki_id AND s.shukkasaki_kbn <> 'GROUP'
                               LEFT JOIN M_HOUJIN a ON a.houjin_id = s.aite_houjin_id
                               LEFT JOIN T_SHUKKA_MEISAI m ON m.shukka_id = s.shukka_id AND m.sakujo_flg = 0
                               LEFT JOIN T_LOT l ON l.lot_id = m.lot_id
                               LEFT JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                               LEFT JOIN M_HOKAN_BASHO b ON b.hokan_basho_id = l.shozai_hokan_basho_id
                              WHERE s.joutai_kbn = 'PREP' AND s.sakujo_flg = 0 AND ($1::text IS NULL OR k.kyoten_cd = $1)
                              GROUP BY s.shukka_id, s.shukka_no, s.shukkasaki_kbn, s.gaibu_denpyou_no, s.touroku_nichiji,
                                       k.kyoten_cd, t.torihikisaki_mei, a.houjin_cd, a.houjin_mei
                              ORDER BY s.touroku_nichiji DESC, s.shukka_no DESC""", [kyoten_cd])
    if rows:
        nos = await db.query("""SELECT DISTINCT s.shukka_no, j.juchu_no FROM T_SHUKKA s
                                  JOIN T_SHUKKA_MEISAI x ON x.shukka_id = s.shukka_id AND x.sakujo_flg = 0
                                  JOIN T_JUCHU_HIKIATE h ON h.shukka_meisai_id = x.shukka_meisai_id AND h.sakujo_flg = 0
                                  JOIN T_JUCHU_MEISAI m ON m.juchu_meisai_id = h.juchu_meisai_id
                                  JOIN T_JUCHU j ON j.juchu_id = m.juchu_id
                                 WHERE s.shukka_no = ANY($1::text[]) ORDER BY j.juchu_no""",
                              ["{" + ",".join(f'"{r["shukka_no"]}"' for r in rows) + "}"])
        for r in rows:
            r["juchu_nos"] = [n["juchu_no"] for n in nos if n["shukka_no"] == r["shukka_no"]]
    return rows


async def shukka_junbi_shousai(db: Database, shukka_no: str) -> dict:
    """出荷準備の明細（配分したロット・数量・置き場所・ピッキング済みか）。

    戻り値: {'shukka_no','joutai_kbn','shukkasaki_kbn','saki_mei','gaibu_denpyou_no','kyoten_cd',
             'juchu_nos': [受注番号]（受注から出荷準備した出荷。受注なしは空）,
             'meisai': [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou'（配分）,'lot_suuryou'（ロットの現在数量）,'tani',
                         'hokan_basho_mei','picking_zumi': bool,'bunkatsu': bool（一部の配分でピッキング時に分割する）,
                         'kigen_gire': bool（準備中で使用期限が切れた）,
                         'shukka_kensa_mi': bool（準備中の顧客向けで出荷前検査が済んでいない。DESIGN_NOTES 175）}],
             'picking_zumi': int, 'lot_suu': int, 'goukei': [{'itm_cd','sub1','hinmoku_mei','suuryou','tani'}]}
    """
    s = await one(db, """SELECT s.*, k.kyoten_cd, COALESCE(t.torihikisaki_mei, '法人' || a.houjin_cd || ' ' || a.houjin_mei) AS saki_mei
                          FROM T_SHUKKA s JOIN M_KYOTEN k ON k.kyoten_id = s.kyoten_id
                          LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = s.torihikisaki_id AND s.shukkasaki_kbn <> 'GROUP'
                          LEFT JOIN M_HOUJIN a ON a.houjin_id = s.aite_houjin_id
                         WHERE s.shukka_no = $1 AND s.sakujo_flg = 0""", [shukka_no])
    if not s:
        raise GyoumuError("MASTER_NASHI", taishou="出荷", cd=shukka_no)
    rows = await db.query("""SELECT l.genpinhyo_no, i.itm_cd, i.sub1, i.hinmoku_mei, m.suuryou, l.genzai_suuryou AS lot_suuryou,
                                    l.tani, b.hokan_basho_mei, b.hokan_basho_kbn, l.shiyou_kigen_bi, l.hinshitsu_joutai_kbn,
                                    i.shukka_kensa_flg
                               FROM T_SHUKKA_MEISAI m JOIN T_LOT l ON l.lot_id = m.lot_id
                               JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                               LEFT JOIN M_HOKAN_BASHO b ON b.hokan_basho_id = l.shozai_hokan_basho_id
                              WHERE m.shukka_id = $1 AND m.sakujo_flg = 0
                              ORDER BY i.itm_cd, i.sub1, m.shukka_meisai_id""", [s["shukka_id"]])
    meisai, goukei = [], {}
    prep = s["joutai_kbn"] == "PREP"
    kyou = kyoten_kyou((await get_kyoten(db, kyoten_id=s["kyoten_id"]))["timezone"]) if prep and rows else None
    for r in rows:
        bunk = D(r["suuryou"]) < D(r["lot_suuryou"])
        done = r["hokan_basho_kbn"] == "SHIP" and not bunk if prep else True
        meisai.append({"genpinhyo_no": r["genpinhyo_no"], "itm_cd": r["itm_cd"], "sub1": r["sub1"],
                       "hinmoku_mei": r["hinmoku_mei"], "suuryou": D(r["suuryou"]), "lot_suuryou": D(r["lot_suuryou"]),
                       "tani": r["tani"], "hokan_basho_mei": r["hokan_basho_mei"], "picking_zumi": done,
                       "bunkatsu": bunk and prep,
                       "kigen_gire": prep and r["shiyou_kigen_bi"] is not None and kyou > str(r["shiyou_kigen_bi"])[:10],
                       "shukka_kensa_mi": prep and s["shukkasaki_kbn"] == "CUSTOMER" and shukka_kensa_mi(r)})
        key = (r["itm_cd"], r["sub1"])
        g = goukei.setdefault(key, {"itm_cd": r["itm_cd"], "sub1": r["sub1"], "hinmoku_mei": r["hinmoku_mei"],
                                    "suuryou": Decimal(0), "tani": r["tani"]})
        g["suuryou"] += D(r["suuryou"])
    juchu = await db.query("""SELECT DISTINCT j.juchu_no FROM T_JUCHU_HIKIATE h
                               JOIN T_SHUKKA_MEISAI x ON x.shukka_meisai_id = h.shukka_meisai_id
                               JOIN T_JUCHU_MEISAI m ON m.juchu_meisai_id = h.juchu_meisai_id JOIN T_JUCHU j ON j.juchu_id = m.juchu_id
                              WHERE x.shukka_id = $1 AND h.sakujo_flg = 0 ORDER BY j.juchu_no""", [s["shukka_id"]])
    return {"shukka_no": s["shukka_no"], "joutai_kbn": s["joutai_kbn"], "shukkasaki_kbn": s["shukkasaki_kbn"],
            "saki_mei": s["saki_mei"], "gaibu_denpyou_no": s["gaibu_denpyou_no"], "kyoten_cd": s["kyoten_cd"],
            "juchu_nos": [r["juchu_no"] for r in juchu], "meisai": meisai, "picking_zumi": sum(1 for m in meisai if m["picking_zumi"]), "lot_suu": len(meisai),
            "goukei": list(goukei.values())}


async def picking(db: Database, user: str, shukka_no: str, genpinhyo_no: str) -> dict:
    """ピッキング：配分したロットをスキャンして出荷場へ移す。一部の数量だけ配分したロットは配分の数量を切り出し
    （分割、理由＝出荷単位調整）、切り出したロットを出荷場へ移して明細を付け替える。受注から作った出荷なら、その明細の
    出荷準備中の引当も新しいロットへ付け替える（元のロットに残る数量はほかの受注の引当中を割れない）。

    戻り値: {'genpinhyo_no'（出荷場へ移したロット。分割したら新しい現品票）,'bunkatsu_moto': 元の現品票|None,
             'suuryou','sumi': bool（すでにピッキング済みだった）,'shousai': shukka_junbi_shousai}
    例外: SHUKKA_JOUTAI、PICKING_TAISHOU_GAI、SHUKKABA_NASHI、KIGEN_GIRE、SHUKKA_KENSA_MI（顧客向け）、分割の例外
    """
    async with db.transaction():
        s = await _shukka(db, shukka_no)
        k = await get_kyoten(db, kyoten_id=s["kyoten_id"])
        ship = await _shukkaba(db, k)
        lot = await get_lot(db, genpinhyo_no)
        m = await one(db, "SELECT * FROM T_SHUKKA_MEISAI WHERE shukka_id = $1 AND lot_id = $2 AND sakujo_flg = 0",
                      [s["shukka_id"], lot["lot_id"]])
        if not m:
            rest = await db.query("""SELECT l.genpinhyo_no FROM T_SHUKKA_MEISAI x JOIN T_LOT l ON l.lot_id = x.lot_id
                                      LEFT JOIN M_HOKAN_BASHO b ON b.hokan_basho_id = l.shozai_hokan_basho_id
                                     WHERE x.shukka_id = $1 AND x.sakujo_flg = 0
                                       AND (b.hokan_basho_kbn IS DISTINCT FROM 'SHIP' OR x.suuryou < l.genzai_suuryou)
                                     ORDER BY l.genpinhyo_no""", [s["shukka_id"]])
            raise GyoumuError("PICKING_TAISHOU_GAI", genpinhyo_no=genpinhyo_no,
                              kouho="、".join(r["genpinhyo_no"] for r in rest[:3]) or "なし")
        # 配分の後で期限が切れた・出荷前検査が済んでいない（顧客向け）ロットは出荷場へ移さない（DESIGN_NOTES 172・175）
        if errs := idou.shukka_kenshou(lot, s["shukkasaki_kbn"], kyoten_kyou(k["timezone"])):
            raise errs[0]
        q = D(m["suuryou"])
        moto = None
        if q < D(lot["genzai_suuryou"]):
            r = await bunkatsu(db, user, lot["genpinhyo_no"], [q], k["kyoten_cd"], henkan_riyuu_kbn="SHIP_UNIT",
                               shukka_meisai_id=m["shukka_meisai_id"])
            new_no = r["shin_lots"][0]["genpinhyo_no"]
            moto = lot["genpinhyo_no"]
            lot = await get_lot(db, new_no)
            await update(db, "T_SHUKKA_MEISAI", m["shukka_meisai_id"], {"lot_id": lot["lot_id"]}, user, S_PICKING)
            await H.tsukekae(db, user, S_PICKING, m["shukka_meisai_id"], lot["lot_id"])
        sumi = lot["shozai_hokan_basho_id"] == ship["hokan_basho_id"] and moto is None
        if not sumi:
            await lot_koushin(db, user, S_PICKING, lot["lot_id"], {"shozai_hokan_basho_id": ship["hokan_basho_id"]})
    return {"genpinhyo_no": lot["genpinhyo_no"], "bunkatsu_moto": moto, "suuryou": q, "sumi": sumi,
            "shousai": await shukka_junbi_shousai(db, shukka_no)}


async def shukka_kakutei(db: Database, user: str, shukka_no: str) -> dict:
    """出荷を確定する（全部のロットが出荷場にそろっていること）。idou.shukka と同じ受払（出荷−）・ロットの更新をし、
    出荷を出荷済（出荷日時＝今）にする。法人間なら相手法人の拠点で受入できる。受注から作った出荷なら、その引当を出荷済にして
    受注明細の出荷済数を増やす（残数0で明細が完了、全明細で受注が完了）。

    戻り値: {'shukka_no','meisai': [{'genpinhyo_no','suuryou'}]}
    例外: SHUKKA_JOUTAI、PICKING_MI、出荷の検証（保留・不合格など）
    """
    async with db.transaction():
        s = await _shukka(db, shukka_no)
        d = await shukka_junbi_shousai(db, shukka_no)
        nokori = d["lot_suu"] - d["picking_zumi"]
        if nokori or not d["meisai"]:
            raise GyoumuError("PICKING_MI", nokori=nokori)
        k = await get_kyoten(db, kyoten_id=s["kyoten_id"])
        now = utcnow()
        out = []
        for m in await db.query("SELECT shukka_meisai_id, lot_id, suuryou FROM T_SHUKKA_MEISAI WHERE shukka_id = $1 "
                                "AND sakujo_flg = 0 ORDER BY shukka_meisai_id", [s["shukka_id"]]):
            lot = await get_lot(db, lot_id=m["lot_id"])
            await idou.ship_lot(db, user, S_KAKUTEI, k, s["shukka_id"], lot, m["suuryou"], now,
                                shukkasaki_kbn=s["shukkasaki_kbn"], meisai_id=m["shukka_meisai_id"])
            out.append({"genpinhyo_no": lot["genpinhyo_no"], "suuryou": D(m["suuryou"])})
        await update(db, "T_SHUKKA", s["shukka_id"], {"joutai_kbn": "SHIPPED", "shukka_nichiji": now}, user, S_KAKUTEI)
        await H.shukka_kakutei(db, user, S_KAKUTEI, s["shukka_id"])
    return {"shukka_no": shukka_no, "meisai": out}


async def haibun_torikeshi(db: Database, user: str, shukka_no: str) -> dict:
    """配分を取り消す（出荷＝取消）。出荷場へ移したロットは置き場所を空ける（棚へ戻すのは現物の運用）。
    受注から作った出荷なら、出荷準備中の引当を引当中に戻す（そのロットが使えなくなっていれば自動で外す）。

    戻り値: {'shukka_no','lots': [現品票番号],'jidou_kaijo': [{'juchu_no','gyou_no','genpinhyo_no','suuryou','riyuu'}]}
    """
    async with db.transaction():
        s = await _shukka(db, shukka_no)
        k = await get_kyoten(db, kyoten_id=s["kyoten_id"])
        ship = await _shukkaba(db, k)
        lots = await db.query("""SELECT l.lot_id, l.genpinhyo_no, l.shozai_hokan_basho_id FROM T_SHUKKA_MEISAI m
                                  JOIN T_LOT l ON l.lot_id = m.lot_id WHERE m.shukka_id = $1 AND m.sakujo_flg = 0""",
                              [s["shukka_id"]])
        for l in lots:
            if l["shozai_hokan_basho_id"] == ship["hokan_basho_id"]:
                await lot_koushin(db, user, S_HAIBUN_TORIKESHI, l["lot_id"], {"shozai_hokan_basho_id": None})
        await update(db, "T_SHUKKA", s["shukka_id"], {"joutai_kbn": "CANCELLED"}, user, S_HAIBUN_TORIKESHI)
        kaijo = await H.junbi_torikeshi(db, user, S_HAIBUN_TORIKESHI, s["shukka_id"])
    return {"shukka_no": shukka_no, "lots": [l["genpinhyo_no"] for l in lots], "jidou_kaijo": kaijo}


async def shukka_kakutei_torikeshi(db: Database, user: str, shukka_no: str, *, riyuu: str) -> dict:
    """確定した出荷を取り消し、確定の前（準備中・ピッキング済み）に戻す（DESIGN_NOTES 223）。中身は idou.shukka_torikeshi：
    元の出荷は取消になり、同じ明細の準備中の出荷（新しい出荷番号）ができる。受注の引当は出荷準備中に戻る。
    もう一度 shukka_kakutei で確定するか、haibun_torikeshi で準備を取り消す。
    戻り値・例外: idou.shukka_torikeshi と同じ（'shin_shukka_no'＝準備中に戻した出荷）。倉庫で確定した出荷でなければ
    TORIKESHI_FUKA（直接の出荷は idou.shukka_torikeshi で取り消す）"""
    s = await one(db, "SELECT touroku_shori FROM T_SHUKKA WHERE shukka_no = $1 AND sakujo_flg = 0", [shukka_no])
    if s and s["touroku_shori"] == idou.S_SHUKKA:
        raise GyoumuError("TORIKESHI_FUKA", torihiki="出荷", no=shukka_no, riyuu="倉庫で確定した出荷ではありません")
    return await idou.shukka_torikeshi(db, user, shukka_no, riyuu=riyuu)


# ---------------------------------------------------------------------------
# 棚卸
# ---------------------------------------------------------------------------
async def tanaoroshi_kaishi(db: Database, user: str, kyoten_cd: str) -> dict:
    """棚卸を始める：拠点の在庫・仕掛のロット（数量あり、着手中でない）を明細に並べる。拠点ごとに実施中は1つ。
    明細の帳簿数量は開始時の数量を仮に入れ、実棚を入れたときにその時点の数量で取り直す（DESIGN_NOTES 217）。

    記録: T_TANAOROSHI（実施中、基準日時＝今）、T_TANAOROSHI_MEISAI（帳簿数量＝開始時の数量）
    戻り値: tanaoroshi_shousai と同じ形
    例外: TANAOROSHI_JISSHI_CHUU
    """
    async with db.transaction():
        k = await get_kyoten(db, kyoten_cd)
        cur = await one(db, "SELECT tanaoroshi_no FROM T_TANAOROSHI WHERE kyoten_id = $1 AND joutai_kbn IN ('PREP','RUNNING') "
                            "AND sakujo_flg = 0 LIMIT 1", [k["kyoten_id"]])
        if cur:
            raise GyoumuError("TANAOROSHI_JISSHI_CHUU", kyoten_cd=kyoten_cd, tanaoroshi_no=cur["tanaoroshi_no"])
        now = utcnow()
        no = await next_doc_no(db, "T_TANAOROSHI", "tanaoroshi_no", "TN", k, now)
        tid = await insert(db, "T_TANAOROSHI", {"houjin_id": k["houjin_id"], "tanaoroshi_no": no, "kyoten_id": k["kyoten_id"],
                                                "kijun_nichiji": now, "joutai_kbn": "RUNNING"}, user, S_TANA_KAISHI)
        lots = await db.query("""SELECT lot_id, genzai_suuryou FROM T_LOT WHERE shozai_kyoten_id = $1 AND sakujo_flg = 0
                                    AND genzai_suuryou > 0 AND butsuri_joutai_kbn IN ('WIP','STOCK')
                                    AND koutei_joutai_kbn IS DISTINCT FROM 'RUN' ORDER BY genpinhyo_no""", [k["kyoten_id"]])
        for l in lots:
            await insert(db, "T_TANAOROSHI_MEISAI", {"tanaoroshi_id": tid, "lot_id": l["lot_id"],
                                                     "choubo_suuryou": D(l["genzai_suuryou"])}, user, S_TANA_KAISHI)
    return await tanaoroshi_shousai(db, no)


async def tanaoroshi_ichiran(db: Database, kyoten_cd: str | None = None) -> list[dict]:
    """棚卸の一覧（新しい順）。戻り値: [{'tanaoroshi_no','kyoten_cd','kijun_nichiji','joutai_kbn','lot_suu','nyuuryoku_zumi','sai_suu'}]"""
    return await db.query("""SELECT t.tanaoroshi_no, k.kyoten_cd, t.kijun_nichiji, t.joutai_kbn,
                                    count(m.tanaoroshi_meisai_id)::int AS lot_suu,
                                    count(m.jitsudana_suuryou)::int AS nyuuryoku_zumi,
                                    count(*) FILTER (WHERE m.sai_suuryou <> 0)::int AS sai_suu
                               FROM T_TANAOROSHI t JOIN M_KYOTEN k ON k.kyoten_id = t.kyoten_id
                               LEFT JOIN T_TANAOROSHI_MEISAI m ON m.tanaoroshi_id = t.tanaoroshi_id AND m.sakujo_flg = 0
                              WHERE t.sakujo_flg = 0 AND ($1::text IS NULL OR k.kyoten_cd = $1)
                              GROUP BY t.tanaoroshi_id, t.tanaoroshi_no, k.kyoten_cd, t.kijun_nichiji, t.joutai_kbn
                              ORDER BY t.kijun_nichiji DESC, t.tanaoroshi_no DESC""", [kyoten_cd])


async def tanaoroshi_shousai(db: Database, tanaoroshi_no: str) -> dict:
    """棚卸の明細。帳簿（choubo_suuryou）は、実棚を入れた行は入れた時点の数量、まだの行は実施中ならロットの今の数量
    （入れたときにこの値が帳簿になる。確定後は明細に残した値）。genzai_suuryou はロットの今の数量（DESIGN_NOTES 217）。

    戻り値: {'tanaoroshi_no','kyoten_cd','joutai_kbn','kijun_nichiji',
    'meisai': [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','tani','hokan_basho_mei','butsuri_joutai_kbn',
                'choubo_suuryou','genzai_suuryou','jitsudana_suuryou'|None,'sai_suuryou'|None}], 'lot_suu','nyuuryoku_zumi','sai_suu'}"""
    t = await one(db, """SELECT t.*, k.kyoten_cd FROM T_TANAOROSHI t JOIN M_KYOTEN k ON k.kyoten_id = t.kyoten_id
                          WHERE t.tanaoroshi_no = $1 AND t.sakujo_flg = 0""", [tanaoroshi_no])
    if not t:
        raise GyoumuError("MASTER_NASHI", taishou="棚卸", cd=tanaoroshi_no)
    rows = await db.query("""SELECT l.genpinhyo_no, i.itm_cd, i.sub1, i.hinmoku_mei, l.tani, b.hokan_basho_mei,
                                    l.butsuri_joutai_kbn,
                                    CASE WHEN m.jitsudana_suuryou IS NULL AND $2 = 'RUNNING' THEN l.genzai_suuryou
                                         ELSE m.choubo_suuryou END AS choubo_suuryou,
                                    l.genzai_suuryou, m.jitsudana_suuryou, m.sai_suuryou
                               FROM T_TANAOROSHI_MEISAI m JOIN T_LOT l ON l.lot_id = m.lot_id
                               JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                               LEFT JOIN M_HOKAN_BASHO b ON b.hokan_basho_id = l.shozai_hokan_basho_id
                              WHERE m.tanaoroshi_id = $1 AND m.sakujo_flg = 0
                              ORDER BY i.itm_cd, i.sub1, l.genpinhyo_no""", [t["tanaoroshi_id"], t["joutai_kbn"]])
    return {"tanaoroshi_no": t["tanaoroshi_no"], "kyoten_cd": t["kyoten_cd"], "joutai_kbn": t["joutai_kbn"],
            "kijun_nichiji": t["kijun_nichiji"], "meisai": rows, "lot_suu": len(rows),
            "nyuuryoku_zumi": sum(1 for r in rows if r["jitsudana_suuryou"] is not None),
            "sai_suu": sum(1 for r in rows if r["sai_suuryou"] not in (None, 0) and D(r["sai_suuryou"]) != 0)}


async def jitsudana_nyuuryoku(db: Database, user: str, tanaoroshi_no: str, genpinhyo_no: str, suuryou) -> dict:
    """実棚数量を入れる（数え直しは上書き）。明細に無いロットでも、その拠点のロットなら行を足す。
    入れるたびに（数え直しも）、その時点のロットの数量を帳簿数量として取り直し、差異＝実棚−帳簿を残す
    （開始から数えるまでに動いた分は差異に入れない。DESIGN_NOTES 217）。

    記録: T_TANAOROSHI_MEISAI（帳簿数量・実棚数量・差異）
    戻り値: {'genpinhyo_no','choubo_suuryou','jitsudana_suuryou','sai_suuryou','tsuika': bool}
    例外: SHUKKA_JOUTAI に準じる TANAOROSHI 状態、TANAOROSHI_TAISHOU_GAI、SUURYOU_FUSEI
    """
    q = D(suuryou)
    if q < 0:
        raise GyoumuError("SUURYOU_FUSEI", suuryou=suuryou)
    async with db.transaction():
        t = await one(db, """SELECT t.*, k.kyoten_cd FROM T_TANAOROSHI t JOIN M_KYOTEN k ON k.kyoten_id = t.kyoten_id
                              WHERE t.tanaoroshi_no = $1 AND t.sakujo_flg = 0""", [tanaoroshi_no])
        if not t:
            raise GyoumuError("MASTER_NASHI", taishou="棚卸", cd=tanaoroshi_no)
        if t["joutai_kbn"] != "RUNNING":
            raise GyoumuError("SHUKKA_JOUTAI", shukka_no=tanaoroshi_no,
                              joutai=label("T_TANAOROSHI.JOUTAI_KBN", t["joutai_kbn"]))
        lot = await get_lot(db, genpinhyo_no)
        m = await one(db, "SELECT * FROM T_TANAOROSHI_MEISAI WHERE tanaoroshi_id = $1 AND lot_id = $2 AND sakujo_flg = 0",
                      [t["tanaoroshi_id"], lot["lot_id"]])
        tsuika = False
        if not m:
            if lot["shozai_kyoten_id"] != t["kyoten_id"]:
                raise GyoumuError("TANAOROSHI_TAISHOU_GAI", genpinhyo_no=genpinhyo_no, kyoten_cd=t["kyoten_cd"])
            mid = await insert(db, "T_TANAOROSHI_MEISAI", {"tanaoroshi_id": t["tanaoroshi_id"], "lot_id": lot["lot_id"],
                                                           "choubo_suuryou": D(lot["genzai_suuryou"])}, user, S_TANA_NYUURYOKU)
            m = await one(db, "SELECT * FROM T_TANAOROSHI_MEISAI WHERE tanaoroshi_meisai_id = $1", [mid])
            tsuika = True
        choubo = D(lot["genzai_suuryou"])          # 数えた瞬間の帳簿（DESIGN_NOTES 217）
        sai = q - choubo
        await update(db, "T_TANAOROSHI_MEISAI", m["tanaoroshi_meisai_id"],
                     {"choubo_suuryou": choubo, "jitsudana_suuryou": q, "sai_suuryou": sai}, user, S_TANA_NYUURYOKU)
    return {"genpinhyo_no": lot["genpinhyo_no"], "choubo_suuryou": choubo, "jitsudana_suuryou": q,
            "sai_suuryou": sai, "tsuika": tsuika}


async def tanaoroshi_kakutei(db: Database, user: str, tanaoroshi_no: str) -> dict:
    """棚卸を確定する。実棚を入れた行は、入力時に残した差異（実棚−数えた時点の帳簿）をロットの今の数量に加え、
    差異を受払（棚卸調整、発生元＝棚卸）にする（実棚の値で上書きしない。数えた後に分割・消費・出荷・移動で動いた分は
    そのまま残る。DESIGN_NOTES 217）。差異 0 の行と実棚を入れていない行は調整しない。着手中・出荷済などになったロット、
    部材として読み込み中のロット、今の数量＋差異が負になるロット（数えた後に、数えた数より多く出て行った）は調整せず、
    理由つきで返す。減らしたロットの数量が受注の引当を下回れば、足りない分の引当を自動で外す。

    記録: T_LOT_UKEHARAI（棚卸調整）、T_LOT（数量）、T_TANAOROSHI（確定）
    戻り値: {'tanaoroshi_no','chousei': [{'genpinhyo_no','zougen'}],'mi_nyuuryoku': 件数,
             'tobashi': [{'genpinhyo_no','sai_suuryou','riyuu'}],
             'jidou_kaijo': [{'juchu_no','gyou_no','genpinhyo_no','suuryou','riyuu'}]}
    """
    async with db.transaction():
        t = await one(db, "SELECT * FROM T_TANAOROSHI WHERE tanaoroshi_no = $1 AND sakujo_flg = 0", [tanaoroshi_no])
        if not t:
            raise GyoumuError("MASTER_NASHI", taishou="棚卸", cd=tanaoroshi_no)
        if t["joutai_kbn"] != "RUNNING":
            raise GyoumuError("SHUKKA_JOUTAI", shukka_no=tanaoroshi_no,
                              joutai=label("T_TANAOROSHI.JOUTAI_KBN", t["joutai_kbn"]))
        now = utcnow()
        chousei, tobashi, mi = [], [], 0
        for m in await db.query("SELECT * FROM T_TANAOROSHI_MEISAI WHERE tanaoroshi_id = $1 AND sakujo_flg = 0 "
                                "ORDER BY tanaoroshi_meisai_id", [t["tanaoroshi_id"]]):
            if m["jitsudana_suuryou"] is None:
                mi += 1
                continue
            z = D(m["sai_suuryou"])
            if z == 0:
                continue
            lot = await get_lot(db, lot_id=m["lot_id"])
            riyuu = None
            if lot["butsuri_joutai_kbn"] not in ("WIP", "STOCK"):
                riyuu = label("T_LOT.BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"])
            elif lot["koutei_joutai_kbn"] == "RUN":
                riyuu = "着手中"
            elif lot["buzai_shiyou_jisseki_no"]:
                riyuu = "部材として読み込み中"
            elif D(lot["genzai_suuryou"]) + z < 0:
                riyuu = f"差異を足すと負（今の数量 {norm(lot['genzai_suuryou'])}）"
            if riyuu:
                tobashi.append({"genpinhyo_no": lot["genpinhyo_no"], "sai_suuryou": z, "riyuu": riyuu})
                continue
            await add_ukeharai(db, user, S_TANA_KAKUTEI, lot_id=lot["lot_id"], houjin_id=lot["shoyuu_houjin_id"],
                               hinmoku_id=lot["hinmoku_id"], kyoten_id=lot["shozai_kyoten_id"], kbn="ADJUST",
                               suuryou=z, src_kbn="TANAOROSHI", src_id=t["tanaoroshi_id"], now=now)
            await lot_koushin(db, user, S_TANA_KAKUTEI, lot["lot_id"], {"genzai_suuryou": D(lot["genzai_suuryou"]) + z})
            chousei.append({"genpinhyo_no": lot["genpinhyo_no"], "zougen": z, "lot_id": lot["lot_id"]})
        await update(db, "T_TANAOROSHI", t["tanaoroshi_id"], {"joutai_kbn": "CONFIRMED"}, user, S_TANA_KAKUTEI)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[c["lot_id"] for c in chousei])   # DESIGN_NOTES 164
        kaijo = await H.seiri(db, user, S_TANA_KAKUTEI, [c.pop("lot_id") for c in chousei if c["zougen"] < 0],
                              f"棚卸 {tanaoroshi_no}", now)
        for c in chousei:
            c.pop("lot_id", None)
    return {"tanaoroshi_no": tanaoroshi_no, "chousei": chousei, "mi_nyuuryoku": mi, "tobashi": tobashi, "jidou_kaijo": kaijo}


# ---------------------------------------------------------------------------
# 仕入先からの受入（登録は idou.ukeire を ukeiremoto_kbn＝SUPPLIER で呼ぶ）
# ---------------------------------------------------------------------------
async def shiire_ukeire_ichiran(db: Database, kyoten_cd: str, limit: int = 30) -> list[dict]:
    """拠点の仕入先からの受入（新しい順。取り消した受入は出さない。DESIGN_NOTES 224）。

    戻り値: [{'ukeire_no','ukeire_nichiji','torihikisaki_mei','genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani',
              'shiiresaki_lot_no','gaibu_denpyou_no','ukeire_tanka'}]
    """
    return await db.query(f"""SELECT u.ukeire_no, u.ukeire_nichiji, t.torihikisaki_mei, l.genpinhyo_no, i.itm_cd, i.sub1,
                                     i.hinmoku_mei, u.suuryou, l.tani, u.shiiresaki_lot_no, u.gaibu_denpyou_no, u.ukeire_tanka
                                FROM T_UKEIRE u JOIN M_KYOTEN k ON k.kyoten_id = u.kyoten_id
                                JOIN T_LOT l ON l.lot_id = u.lot_id JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                                LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = u.torihikisaki_id
                               WHERE u.ukeiremoto_kbn = 'SUPPLIER' AND u.joutai_kbn = 'DONE' AND u.sakujo_flg = 0
                                 AND k.kyoten_cd = $1
                               ORDER BY u.ukeire_nichiji DESC NULLS LAST, u.ukeire_no DESC LIMIT {int(limit)}""", [kyoten_cd])
