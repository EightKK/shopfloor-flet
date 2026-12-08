"""サービス層の共通部品（マスタの引き当て、採番、受払・工程遷移履歴の追記、ロットの新規作成、遷移の計算）。

UI からは直接使わない（各サービスモジュールの公開関数を使う）。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from genpin.db.base import D, Database, insert, one, to_local, update, utcnow
from genpin.schema.codes import label
from ._lot_joutai import lot_touroku
from .errors import GyoumuError


def int_array(ids) -> str:
    """BIGINT 配列のパラメータ（'{1,2,3}'）。SQL 側で $n::bigint[] と書く。"""
    return "{" + ",".join(str(int(i)) for i in ids) + "}"


# ---------------------------------------------------------------------------
# マスタの引き当て
# ---------------------------------------------------------------------------
async def get_houjin(db: Database, houjin_cd: str) -> dict:
    r = await one(db, "SELECT houjin_id, houjin_cd, houjin_mei FROM M_HOUJIN WHERE houjin_cd = $1 AND sakujo_flg = 0",
                  [houjin_cd])
    if not r:
        raise GyoumuError("MASTER_NASHI", taishou="法人", cd=houjin_cd)
    return r


async def get_kyoten(db: Database, kyoten_cd: str | None = None, kyoten_id: int | None = None) -> dict:
    sql = ("SELECT k.kyoten_id, k.kyoten_cd, k.kyoten_mei, k.kyoten_kbn, k.timezone, k.houjin_id, k.torihikisaki_id, "
           "h.houjin_cd, h.houjin_mei FROM M_KYOTEN k JOIN M_HOUJIN h ON h.houjin_id = k.houjin_id "
           "WHERE k.sakujo_flg = 0 AND ")
    if kyoten_id is not None:
        r = await one(db, sql + "k.kyoten_id = $1", [kyoten_id])
    else:
        r = await one(db, sql + "k.kyoten_cd = $1", [kyoten_cd])
    if not r:
        raise GyoumuError("MASTER_NASHI", taishou="拠点", cd=kyoten_cd or kyoten_id)
    return r


async def get_sagyouku(db: Database, kyoten_id: int, sagyouku_cd: str | None) -> dict | None:
    if not sagyouku_cd:
        return None
    r = await one(db, "SELECT sagyouku_id, sagyouku_cd, sagyouku_mei FROM M_SAGYOUKU "
                      "WHERE kyoten_id = $1 AND sagyouku_cd = $2 AND sakujo_flg = 0", [kyoten_id, sagyouku_cd])
    if not r:
        raise GyoumuError("MASTER_NASHI", taishou="作業区", cd=sagyouku_cd)
    return r


async def get_sagyousha(db: Database, sagyousha_cd: str, houjin_id: int | None = None) -> dict:
    params = [sagyousha_cd]
    sql = ("SELECT sagyousha_id, sagyousha_cd, sagyousha_mei, houjin_id, sagyouku_id FROM M_SAGYOUSHA "
           "WHERE sagyousha_cd = $1 AND sakujo_flg = 0 AND yuukou_flg = 1")
    if houjin_id is not None:
        sql += " AND houjin_id = $2"
        params.append(houjin_id)
    r = await one(db, sql, params)
    if not r:
        raise GyoumuError("SAGYOUSHA_NASHI", sagyousha_cd=sagyousha_cd)
    return r


async def get_hinmoku(db: Database, houjin_id: int, itm_cd: str, sub1: str = "", sub2: str = "", sub3: str = "") -> dict:
    r = await one(db, "SELECT * FROM M_HINMOKU WHERE houjin_id = $1 AND itm_cd = $2 AND sub1 = $3 AND sub2 = $4 "
                      "AND sub3 = $5 AND sakujo_flg = 0", [houjin_id, itm_cd, sub1 or "", sub2 or "", sub3 or ""])
    if not r:
        raise GyoumuError("MASTER_NASHI", taishou="品目", cd=f"{itm_cd} {sub1}".strip())
    return r


# 作業中（着手・中断）の工程実績に投入部材として読み込まれているときの、その工程実績番号（無ければ NULL）。
# 部材は完了のときに減らすので、読み込んでから完了までの間はほかの操作で動かさない（DESIGN_NOTES 95）。
BUZAI_SHIYOU_CHUU_SQL = """SELECT min(bj.koutei_jisseki_no) FROM T_KOUTEI_JISSEKI_LOT bx
         JOIN T_KOUTEI_JISSEKI bj ON bj.koutei_jisseki_id = bx.koutei_jisseki_id
        WHERE bx.lot_id = l.lot_id AND bx.yakuwari_kbn = 'MATERIAL' AND bx.sakujo_flg = 0 AND bj.sakujo_flg = 0
          AND bj.joutai_kbn IN ('STARTED','PAUSED')"""

LOT_SELECT = """
SELECT l.*, i.itm_cd, i.sub1, i.sub2, i.sub3, i.hinmoku_mei, i.kijun_tani, i.hinmoku_kbn,
       i.yuukou_nissuu, i.shukka_kensa_flg,
       h.houjin_cd, k.kyoten_cd AS shozai_kyoten_cd, k.kyoten_mei AS shozai_kyoten_mei, k.kyoten_kbn AS shozai_kyoten_kbn,
       k.timezone AS shozai_timezone,
       hb.hokan_basho_cd AS shozai_hokan_basho_cd, hb.hokan_basho_mei AS shozai_hokan_basho_mei,
       ss.seizou_shiji_no, ss.nouki_bi AS seizou_nouki_bi, ss.yuusendo_kbn AS seizou_yuusendo_kbn,
       """ + "(" + BUZAI_SHIYOU_CHUU_SQL + ") AS buzai_shiyou_jisseki_no" + """
  FROM T_LOT l
  JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
  JOIN M_HOUJIN h ON h.houjin_id = l.shoyuu_houjin_id
  JOIN M_KYOTEN k ON k.kyoten_id = l.shozai_kyoten_id
  LEFT JOIN M_HOKAN_BASHO hb ON hb.hokan_basho_id = l.shozai_hokan_basho_id
  LEFT JOIN T_SEIZOU_SHIJI ss ON ss.seizou_shiji_id = l.seizou_shiji_id
 WHERE l.sakujo_flg = 0
"""


async def get_lot(db: Database, genpinhyo_no: str | None = None, lot_id: int | None = None) -> dict:
    if lot_id is not None:
        r = await one(db, LOT_SELECT + " AND l.lot_id = $1", [lot_id])
    else:
        r = await one(db, LOT_SELECT + " AND l.genpinhyo_no = $1", [genpinhyo_no])
    if not r:
        raise GyoumuError("LOT_NASHI", genpinhyo_no=genpinhyo_no or lot_id)
    return r


def buzai_shiyou_chuu(lot: dict) -> GyoumuError | None:
    """ロットが作業中の工程実績の投入部材として読み込まれていれば BUZAI_SHIYOU_CHUU を返す（無ければ None）。

    lot は LOT_SELECT の行（buzai_shiyou_jisseki_no を持つ）。移動・出荷・分割・統合・配分・処置・着手の前に確かめる。
    """
    no = lot.get("buzai_shiyou_jisseki_no")
    return GyoumuError("BUZAI_SHIYOU_CHUU", genpinhyo_no=lot["genpinhyo_no"], koutei_jisseki_no=no) if no else None


def hinmoku_hyouji(row: dict) -> str:
    """品目コードの表示（SUB1 があれば「ITM_CD SUB1」）。"""
    s = row.get("itm_cd") or ""
    if row.get("sub1"):
        s += f" {row['sub1']}"
    return s


def lot_summary(lot: dict) -> dict:
    """ロットの要約（UI の一覧・結果表示用）。"""
    return {
        "lot_id": lot["lot_id"], "genpinhyo_no": lot["genpinhyo_no"], "houjin_cd": lot.get("houjin_cd"),
        "hinmoku_id": lot["hinmoku_id"], "itm_cd": lot.get("itm_cd"), "sub1": lot.get("sub1"),
        "hinmoku_mei": lot.get("hinmoku_mei"), "suuryou": lot["genzai_suuryou"], "tani": lot["tani"],
        "butsuri_joutai_kbn": lot["butsuri_joutai_kbn"], "hinshitsu_joutai_kbn": lot["hinshitsu_joutai_kbn"],
        "horyuu_flg": lot["horyuu_flg"], "koutei_joutai_kbn": lot.get("koutei_joutai_kbn"),
        "shozai_kyoten_cd": lot.get("shozai_kyoten_cd"), "shozai_kyoten_mei": lot.get("shozai_kyoten_mei"),
        "seizou_bi": lot.get("seizou_bi"), "shiyou_kigen_bi": lot.get("shiyou_kigen_bi"),
    }


# ---------------------------------------------------------------------------
# 製造日・使用期限・出荷前検査（DESIGN_NOTES 169〜）
# ---------------------------------------------------------------------------
# 先入れ先出しの並び：使用期限の早い順（期限なしは最後）→ 製造日の古い順 → 現品票番号（DESIGN_NOTES 171）
FIFO_ORDER = "l.shiyou_kigen_bi NULLS LAST, l.seizou_bi, l.genpinhyo_no"

# 出荷前検査が済んだ品質状態（DESIGN_NOTES 175）
KENSA_SUMI = ("PASS", "COND")


def kyoten_kyou(tz: str | None, now: datetime | None = None) -> str:
    """拠点の今日（拠点のタイムゾーンの暦日 'YYYY-MM-DD'）。"""
    return to_local(now or utcnow(), tz).date().isoformat()


def hizuke_ni(v) -> str | None:
    """日付の入力（'YYYY-MM-DD'・'YYYY/MM/DD'。空・None は None）を 'YYYY-MM-DD' にする。例外: SEIZOU_HIZUKE_FUSEI"""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    t = str(v).strip().replace("/", "-")[:10]
    try:
        return date.fromisoformat(t).isoformat()
    except ValueError as ex:
        raise GyoumuError("SEIZOU_HIZUKE_FUSEI", hizuke=v) from ex


def kigen_keisan(seizou_bi: str, yuukou_nissuu) -> str | None:
    """使用期限＝製造日＋有効日数（有効日数が None なら None＝期限なし）。"""
    if yuukou_nissuu is None:
        return None
    return (date.fromisoformat(str(seizou_bi)[:10]) + timedelta(days=int(yuukou_nissuu))).isoformat()


def kigen_gire(lot: dict, kyou: str | None = None) -> GyoumuError | None:
    """ロットの使用期限が切れていれば KIGEN_GIRE を返す（無ければ None）。判定は「拠点の今日 > 使用期限」（期限当日は使える）。
    lot は LOT_SELECT の行（shiyou_kigen_bi・shozai_timezone）。kyou を省くと所在拠点の今日。"""
    k = lot.get("shiyou_kigen_bi")
    if not k:
        return None
    kyou = kyou or kyoten_kyou(lot.get("shozai_timezone"))
    if kyou > str(k)[:10]:
        return GyoumuError("KIGEN_GIRE", genpinhyo_no=lot["genpinhyo_no"], kigen=str(k)[:10])
    return None


def kigen_joutai(kigen: str | None, kyou: str, majika_nissuu: int = 30) -> str | None:
    """期限の状態：'GIRE'（切れ）・'MAJIKA'（majika_nissuu 日以内に切れる）・None。画面のバッジ用。"""
    if not kigen:
        return None
    k = str(kigen)[:10]
    if kyou > k:
        return "GIRE"
    if (date.fromisoformat(k) - date.fromisoformat(kyou)).days <= majika_nissuu:
        return "MAJIKA"
    return None


def shukka_kensa_mi(lot: dict) -> bool:
    """出荷前検査が要る品目（SHUKKA_KENSA_FLG＝1）で、品質状態が合格・条件付きでないロットか。"""
    return bool(lot.get("shukka_kensa_flg")) and lot.get("hinshitsu_joutai_kbn") not in KENSA_SUMI


def seizou_kigen_matome(lots: list[dict]) -> tuple[str, str | None]:
    """複数のロットをまとめるとき（統合など）の製造日と使用期限：製造日は最も古いもの、期限は最も早いもの
    （期限なしは「期限なし」として、期限ありが1つでもあればその最早。DESIGN_NOTES 170）。"""
    seizou = min(str(x["seizou_bi"])[:10] for x in lots)
    kigens = [str(x["shiyou_kigen_bi"])[:10] for x in lots if x.get("shiyou_kigen_bi")]
    return seizou, (min(kigens) if kigens else None)


# ---------------------------------------------------------------------------
# BOP・ステップ
# ---------------------------------------------------------------------------
STEP_SELECT = """
SELECT u.bop_shiyou_kasho_id, u.seihin_bop_id, u.shiyou_jun, u.hyoujun_lt, u.koutei_group_id,
       g.koutei_group_cd, g.koutei_group_mei,
       s.koutei_group_step_id, s.step_no, s.step_shubetsu_kbn, s.shikyuu_keitai_kbn,
       p.koutei_id, p.koutei_cd, p.koutei_mei, p.koutei_kbn,
       COALESCE(o.jisshi_kyoten_id, u.kitei_jisshi_kyoten_id) AS jisshi_kyoten_id,
       jk.kyoten_cd AS jisshi_kyoten_cd, jk.kyoten_mei AS jisshi_kyoten_mei
  FROM M_BOP_SHIYOU_KASHO u
  JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = u.koutei_group_id
  JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_id = u.koutei_group_id AND s.sakujo_flg = 0
  JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
  LEFT JOIN M_BOP_STEP_KYOTEN o ON o.bop_shiyou_kasho_id = u.bop_shiyou_kasho_id
                               AND o.koutei_group_step_id = s.koutei_group_step_id AND o.sakujo_flg = 0
  JOIN M_KYOTEN jk ON jk.kyoten_id = COALESCE(o.jisshi_kyoten_id, u.kitei_jisshi_kyoten_id)
 WHERE u.sakujo_flg = 0
"""


async def step_info(db: Database, usage_id: int, step_id: int) -> dict:
    r = await one(db, STEP_SELECT + " AND u.bop_shiyou_kasho_id = $1 AND s.koutei_group_step_id = $2",
                  [usage_id, step_id])
    if not r:
        raise GyoumuError("MASTER_NASHI", taishou="ステップ", cd=f"{usage_id}/{step_id}")
    return r


async def step_info_many(db: Database, pairs) -> dict:
    """step_info をまとめて引く（一覧の照会で1行ずつ引かないため）。pairs＝[(使用箇所ID, ステップID)]。
    戻り値: {(使用箇所ID, ステップID): step_info と同じ行}。1つでも無ければ step_info と同じ MASTER_NASHI。"""
    keys = list(dict.fromkeys((int(u), int(s)) for u, s in pairs if u is not None and s is not None))
    if not keys:
        return {}
    rows = await db.query(STEP_SELECT + " AND (u.bop_shiyou_kasho_id, s.koutei_group_step_id) IN "
                          "(SELECT * FROM unnest($1::bigint[], $2::bigint[]))",
                          [int_array(k[0] for k in keys), int_array(k[1] for k in keys)])
    out: dict = {}
    for r in rows:
        out.setdefault((r["bop_shiyou_kasho_id"], r["koutei_group_step_id"]), r)
    for k in keys:
        if k not in out:
            raise GyoumuError("MASTER_NASHI", taishou="ステップ", cd=f"{k[0]}/{k[1]}")
    return out


async def first_step_id(db: Database, usage_id: int) -> int:
    """使用箇所の最初のステップ（グループ内遷移の入りが無いステップ。複数なら番号の小さい方）。"""
    r = await one(db, """
        SELECT s.koutei_group_step_id FROM M_BOP_SHIYOU_KASHO u
          JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_id = u.koutei_group_id AND s.sakujo_flg = 0
         WHERE u.bop_shiyou_kasho_id = $1
           AND NOT EXISTS (SELECT 1 FROM M_KOUTEI_GROUP_SENI t WHERE t.seni_saki_koutei_group_step_id = s.koutei_group_step_id
                             AND t.sakujo_flg = 0)
         ORDER BY s.step_no LIMIT 1""", [usage_id])
    if not r:
        raise GyoumuError("MASTER_NASHI", taishou="使用箇所の最初のステップ", cd=usage_id)
    return r["koutei_group_step_id"]


async def first_usage(db: Database, seihin_bop_id: int) -> int:
    r = await one(db, "SELECT bop_shiyou_kasho_id FROM M_BOP_SHIYOU_KASHO WHERE seihin_bop_id = $1 AND sakujo_flg = 0 "
                      "ORDER BY shiyou_jun LIMIT 1", [seihin_bop_id])
    if not r:
        raise GyoumuError("MASTER_NASHI", taishou="製品BOPの使用箇所", cd=seihin_bop_id)
    return r["bop_shiyou_kasho_id"]


async def usage_of_step(db: Database, seihin_bop_id: int, step_id: int) -> int | None:
    r = await one(db, """SELECT u.bop_shiyou_kasho_id FROM M_BOP_SHIYOU_KASHO u
                          JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_id = u.koutei_group_id
                         WHERE u.seihin_bop_id = $1 AND s.koutei_group_step_id = $2 AND u.sakujo_flg = 0
                         ORDER BY u.shiyou_jun LIMIT 1""", [seihin_bop_id, step_id])
    return r["bop_shiyou_kasho_id"] if r else None


async def wariate(db: Database, usage_id: int, step_id: int) -> dict:
    """品目割当 {'IN': [...], 'OUT': [...]}。各要素は品目の列＋構成数量・産出比率・標準歩留。"""
    rows = await db.query("""
        SELECT w.tounyuu_sanshutsu_kbn, w.kousei_suuryou, w.sanshutsu_hiritsu, w.hyoujun_budomari,
               i.hinmoku_id, i.itm_cd, i.sub1, i.sub2, i.sub3, i.hinmoku_mei, i.kijun_tani, i.hinmoku_kbn
          FROM M_BOP_HINMOKU_WARIATE w JOIN M_HINMOKU i ON i.hinmoku_id = w.hinmoku_id
         WHERE w.bop_shiyou_kasho_id = $1 AND w.koutei_group_step_id = $2 AND w.sakujo_flg = 0
         ORDER BY w.bop_hinmoku_wariate_id""", [usage_id, step_id])
    res = {"IN": [], "OUT": []}
    for r in rows:
        res[r["tounyuu_sanshutsu_kbn"]].append(r)
    return res


async def souchi_katashiki_of_koutei(db: Database, koutei_id: int) -> list[dict]:
    return await db.query("""SELECT t.souchi_katashiki_id, t.souchi_katashiki_cd, t.souchi_katashiki_mei
                               FROM M_KOUTEI_SOUCHI_KATASHIKI x JOIN M_SOUCHI_KATASHIKI t
                                 ON t.souchi_katashiki_id = x.souchi_katashiki_id
                              WHERE x.koutei_id = $1 AND x.sakujo_flg = 0 ORDER BY t.souchi_katashiki_cd""", [koutei_id])


async def group_next_steps(db: Database, step_id: int) -> list[dict]:
    return await db.query("""SELECT seni_saki_koutei_group_step_id AS step_id, seni_shubetsu_kbn
                               FROM M_KOUTEI_GROUP_SENI WHERE seni_moto_koutei_group_step_id = $1 AND sakujo_flg = 0
                              ORDER BY CASE seni_shubetsu_kbn WHEN 'NORMAL' THEN 0 ELSE 1 END, koutei_group_seni_id""",
                          [step_id])


async def ikisaki_kouho(db: Database, hinmoku_id: int, usage_id: int, step_id: int, shozai_kyoten_id: int) -> list[dict]:
    """完了したステップ（usage_id, step_id）の次の行き先の候補。

    1) グループ内遷移があればそれ（通常・分岐）。
    2) グループの最後なら製品BOPの遷移ルール（通常・特別工程。リワークは不良ロットの処置で使うので含めない）。
       遷移先ステップに投入品目の割当があるときは、ロットの品目がその中にある候補だけを残す。
    各候補: bop_shiyou_kasho_id, koutei_group_step_id, step_no, koutei_mei, koutei_group_mei, seni_shubetsu_kbn,
            jisshi_kyoten_id/cd/mei, idou_hitsuyou（実施拠点が今の所在と違う）, kitei（既定の候補）
    """
    cands = []
    for n in await group_next_steps(db, step_id):
        if n["seni_shubetsu_kbn"] == "BRANCH":
            # グループ内の分岐も、遷移先ステップに投入品目の割当があればロットの品目が入っているときだけ候補にする
            w = await wariate(db, usage_id, n["step_id"])
            if w["IN"] and hinmoku_id not in [x["hinmoku_id"] for x in w["IN"]]:
                continue
        cands.append((usage_id, n["step_id"], n["seni_shubetsu_kbn"]))
    if not cands:
        rules = await db.query("""SELECT seni_saki_bop_shiyou_kasho_id, seni_saki_koutei_group_step_id, seni_shubetsu_kbn
                                    FROM M_BOP_SENI WHERE seni_moto_bop_shiyou_kasho_id = $1 AND sakujo_flg = 0
                                     AND seni_shubetsu_kbn <> 'REWORK'
                                   ORDER BY CASE seni_shubetsu_kbn WHEN 'NORMAL' THEN 0 ELSE 1 END, bop_seni_id""",
                               [usage_id])
        for r in rules:
            s = r["seni_saki_koutei_group_step_id"] or await first_step_id(db, r["seni_saki_bop_shiyou_kasho_id"])
            w = await wariate(db, r["seni_saki_bop_shiyou_kasho_id"], s)
            if w["IN"] and hinmoku_id not in [x["hinmoku_id"] for x in w["IN"]]:
                continue
            cands.append((r["seni_saki_bop_shiyou_kasho_id"], s, r["seni_shubetsu_kbn"]))
    out = []
    for i, (u, s, kbn) in enumerate(cands):
        si = await step_info(db, u, s)
        out.append({
            "bop_shiyou_kasho_id": u, "koutei_group_step_id": s, "step_no": si["step_no"],
            "koutei_cd": si["koutei_cd"], "koutei_mei": si["koutei_mei"], "koutei_group_mei": si["koutei_group_mei"],
            "step_shubetsu_kbn": si["step_shubetsu_kbn"], "seni_shubetsu_kbn": kbn,
            "jisshi_kyoten_id": si["jisshi_kyoten_id"], "jisshi_kyoten_cd": si["jisshi_kyoten_cd"],
            "jisshi_kyoten_mei": si["jisshi_kyoten_mei"],
            "idou_hitsuyou": si["jisshi_kyoten_id"] != shozai_kyoten_id, "kitei": False,
        })
    if out:
        default = next((c for c in out if c["seni_shubetsu_kbn"] == "NORMAL"), out[0])
        default["kitei"] = True
    return out


async def kansan_keisuu(db: Database, moto_hinmoku_id: int, moto_tani: str, saki_hinmoku_id: int,
                        saki_tani: str) -> Decimal | None:
    """投入側（moto）の1単位が産出側（saki）の何単位になるか（M_HINMOKU_TANI_KANSAN：1 TANI ＝ KANSAN_KEISUU × 基準単位）。

    単位が同じなら 1。産出品目に「投入側の単位」の換算があればその係数、投入品目に「産出側の単位」の換算があれば
    その逆数。どちらも無ければ None。
    """
    if moto_tani == saki_tani:
        return Decimal(1)
    r = await one(db, "SELECT kansan_keisuu FROM M_HINMOKU_TANI_KANSAN WHERE hinmoku_id = $1 AND tani = $2 "
                      "AND sakujo_flg = 0 AND kansan_keisuu > 0 LIMIT 1", [saki_hinmoku_id, moto_tani])
    if r:
        return D(r["kansan_keisuu"])
    r = await one(db, "SELECT kansan_keisuu FROM M_HINMOKU_TANI_KANSAN WHERE hinmoku_id = $1 AND tani = $2 "
                      "AND sakujo_flg = 0 AND kansan_keisuu > 0 LIMIT 1", [moto_hinmoku_id, saki_tani])
    if r:
        return Decimal(1) / D(r["kansan_keisuu"])
    return None


def q4(x) -> Decimal:
    """数量の丸め（NUMERIC(18,4) にそろえる。四捨五入）。"""
    from decimal import ROUND_HALF_UP
    return D(x).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def ikisaki_result(kouho: list[dict], tomeoki: str | None = None) -> dict:
    """行き先の結果（UI の登録結果画面用）。'hikitsugi' は製品BOP の最後を終えたとき完了の処理が入れる
    （次の製品の候補。koutei_jisseki.hikitsugi_kouho と同じ形。それ以外は None）。"""
    kitei = next((c for c in kouho if c["kitei"]), None)
    res = {"kouho": kouho, "kitei": kitei, "fukusuu": len(kouho) > 1, "tomeoki": tomeoki,
           "idou_hitsuyou": bool(kitei and kitei["idou_hitsuyou"]), "message": None, "hikitsugi": None}
    if res["idou_hitsuyou"]:
        res["message"] = GyoumuError("IDOU_HITSUYOU", kyoten_mei=kitei["jisshi_kyoten_mei"]).to_dict()
    return res


# ---------------------------------------------------------------------------
# 採番
# ---------------------------------------------------------------------------
def format_genpinhyo_no(settoubu: str, n: int) -> str:
    return f"{settoubu}{n:010d}"


async def saiban_genpinhyo(db: Database, user: str, shori: str, kyoten_id: int, kyoten_cd: str,
                           genpinhyo_no: str | None = None) -> tuple[str, int]:
    """拠点の採番範囲から現品票番号を1つ取る（呼び出し側のトランザクション内で使う）。

    genpinhyo_no を渡したとき（事前発行・印刷済みラベル）は、その番号が拠点の範囲内で未使用かを確かめて使う。
    次番号がすでに使われていれば（事前発行などで）飛ばす。
    戻り値: (現品票番号, 採番範囲ID)
    """
    ranges = await db.query("""SELECT saiban_hani_id, settoubu, kaishi_no, shuuryou_no, tsugi_no FROM M_SAIBAN_HANI
                                WHERE kyoten_id = $1 AND joutai_kbn = 'ACTIVE' AND sakujo_flg = 0
                                ORDER BY kaishi_no""", [kyoten_id])
    if genpinhyo_no:
        for r in ranges:
            if genpinhyo_no.startswith(r["settoubu"]):
                num = genpinhyo_no[len(r["settoubu"]):]
                if num.isdigit() and r["kaishi_no"] <= int(num) <= r["shuuryou_no"]:
                    used = await one(db, "SELECT 1 AS x FROM T_LOT WHERE genpinhyo_no = $1", [genpinhyo_no])
                    if not used:
                        return genpinhyo_no, r["saiban_hani_id"]
        raise GyoumuError("GENPINHYO_NO_FUSEI", genpinhyo_no=genpinhyo_no)
    for r in ranges:
        n = r["tsugi_no"]
        while n <= r["shuuryou_no"]:
            no = format_genpinhyo_no(r["settoubu"], n)
            used = await one(db, "SELECT 1 AS x FROM T_LOT WHERE genpinhyo_no = $1", [no])
            if not used:
                vals = {"tsugi_no": n + 1}
                if n + 1 > r["shuuryou_no"]:
                    vals["joutai_kbn"] = "EXHAUSTED"
                await update(db, "M_SAIBAN_HANI", r["saiban_hani_id"], vals, user, shori)
                return no, r["saiban_hani_id"]
            n += 1
        await update(db, "M_SAIBAN_HANI", r["saiban_hani_id"], {"tsugi_no": r["shuuryou_no"] + 1,
                                                               "joutai_kbn": "EXHAUSTED"}, user, shori)
    raise GyoumuError("SAIBAN_HANI_NASHI", kyoten_cd=kyoten_cd)


async def next_doc_no(db: Database, table: str, column: str, kind: str, kyoten: dict, now: datetime | None = None) -> str:
    """伝票番号 {種別}-{拠点コード}-{拠点の現地日付 YYMMDD}-{連番4桁}（例 WR-JP1-261127-0024）。
    連番は接頭部に続く部分が数字だけの既存番号の数値としての最大値＋1（文字列の最大値では 9999 の次が重複する）。
    9999 を超えたら桁が増える（…-10000）。"""
    now = now or utcnow()
    ymd = to_local(now, kyoten.get("timezone")).strftime("%y%m%d")
    prefix = f"{kind}-{kyoten['kyoten_cd']}-{ymd}-"
    # 接頭部に続く部分が数字だけの行だけを数値にして最大を取る（CASE で守るので数値にできない行は評価されない）
    r = await one(db, f"""SELECT max(CASE WHEN substr({column}, $2::int) ~ '^[0-9]{{1,15}}$'
                                     THEN substr({column}, $2::int)::bigint END) AS m
                            FROM {table} WHERE {column} LIKE $1""", [prefix + "%", len(prefix) + 1])
    seq = int(r["m"]) + 1 if r and r["m"] is not None else 1
    return f"{prefix}{seq:04d}"


# ---------------------------------------------------------------------------
# 追記系
# ---------------------------------------------------------------------------
async def add_rireki(db: Database, user: str, shori: str, *, lot: dict, usage_id, step_id, jishou: str,
                     kyoten_id: int, jisseki_id: int | None = None, now: datetime | None = None) -> int:
    return await insert(db, "T_LOT_KOUTEI_RIREKI", {
        "houjin_id": lot["shoyuu_houjin_id"], "lot_id": lot["lot_id"], "bop_shiyou_kasho_id": usage_id,
        "koutei_group_step_id": step_id, "jishou_kbn": jishou, "koutei_jisseki_id": jisseki_id,
        "kyoten_id": kyoten_id, "hassei_nichiji": now or utcnow()}, user, shori)


async def add_ukeharai(db: Database, user: str, shori: str, *, lot_id: int, houjin_id: int, hinmoku_id: int,
                       kyoten_id: int, kbn: str, suuryou: Decimal, src_kbn: str, src_id: int,
                       now: datetime | None = None) -> int:
    return await insert(db, "T_LOT_UKEHARAI", {
        "shoyuu_houjin_id": houjin_id, "lot_id": lot_id, "hinmoku_id": hinmoku_id, "kyoten_id": kyoten_id,
        "ukeharai_kbn": kbn, "zougen_suuryou": D(suuryou), "hasseimoto_shubetsu_kbn": src_kbn,
        "hasseimoto_id": src_id, "hassei_nichiji": now or utcnow()}, user, shori)


async def hold_basho_id(db: Database, kyoten_id: int) -> int | None:
    r = await one(db, "SELECT hokan_basho_id FROM M_HOKAN_BASHO WHERE kyoten_id = $1 AND hokan_basho_kbn = 'HOLD' "
                      "AND sakujo_flg = 0 ORDER BY hokan_basho_id LIMIT 1", [kyoten_id])
    return r["hokan_basho_id"] if r else None


# create_lot の使用期限の既定（製造日＋品目の有効日数で決める）
KIGEN_JIDOU = object()


def hikitsugi(lot: dict) -> dict:
    """元のロットの製造日・使用期限を引き継ぐときの create_lot の引数（分割・不良の切り出し・法人間の受入。DESIGN_NOTES 170）。"""
    return {"seizou_bi": lot["seizou_bi"], "shiyou_kigen_bi": lot.get("shiyou_kigen_bi")}


async def create_lot(db: Database, user: str, shori: str, *, houjin_id: int, hinmoku_id: int, suuryou, tani: str,
                     kyoten: dict, hakkou_kbn: str, butsuri: str = "WIP", hinshitsu: str = "PENDING",
                     seihin_bop_id: int | None = None, usage_id: int | None = None, step_id: int | None = None,
                     koutei_joutai: str | None = None, basho_id: int | None = None, gaibu_shiji_no: str | None = None,
                     shiiresaki_lot_no: str | None = None, youto: str = "NORMAL", genpinhyo_no: str | None = None,
                     modorisaki_step_id: int | None = None, fukkisaki_step_id: int | None = None,
                     seizou_shiji_id: int | None = None, seizou_bi: str | None = None, shiyou_kigen_bi=KIGEN_JIDOU,
                     now: datetime | None = None) -> dict:
    """新しいロット（現品票）を作り、現品票発行履歴を追記する。受払は呼び出し側で追記する。
    ロットの状態の組み合わせは _lot_joutai.lot_touroku で確かめる（DESIGN_NOTES 227。違反は LOT_JOUTAI_FUSEI）。
    seizou_shiji_id＝製造指示（発行で付け、完了の産出・不良・分割・統合・引継ぎで元のロットから受け継ぐ。DESIGN_NOTES 162）
    seizou_bi＝製造日（省略時は拠点の今日）、shiyou_kigen_bi＝使用期限（省略時は 製造日＋品目の有効日数。None＝期限なし。
    引き継ぐときは元のロットの値をそのまま渡す。DESIGN_NOTES 169・170）

    戻り値: T_LOT の行（get_lot の形）に 'genpinhyo_hakkou_rireki_id' を足した dict
    """
    now = now or utcnow()
    seizou_bi = str(seizou_bi)[:10] if seizou_bi else kyoten_kyou(kyoten.get("timezone"), now)
    if shiyou_kigen_bi is KIGEN_JIDOU:
        i = await one(db, "SELECT yuukou_nissuu FROM M_HINMOKU WHERE hinmoku_id = $1", [hinmoku_id])
        shiyou_kigen_bi = kigen_keisan(seizou_bi, i["yuukou_nissuu"] if i else None)
    no, hani_id = await saiban_genpinhyo(db, user, shori, kyoten["kyoten_id"], kyoten["kyoten_cd"], genpinhyo_no)
    lot_id = await lot_touroku(db, user, shori, {
        "genpinhyo_no": no, "shoyuu_houjin_id": houjin_id, "lot_no": no, "hinmoku_id": hinmoku_id,
        "genzai_suuryou": D(suuryou), "tani": tani, "butsuri_joutai_kbn": butsuri, "hinshitsu_joutai_kbn": hinshitsu,
        "horyuu_flg": 0, "seihin_bop_id": seihin_bop_id, "genzai_bop_shiyou_kasho_id": usage_id,
        "genzai_koutei_group_step_id": step_id, "koutei_joutai_kbn": koutei_joutai,
        "modorisaki_koutei_group_step_id": modorisaki_step_id, "fukkisaki_koutei_group_step_id": fukkisaki_step_id,
        "shozai_kyoten_id": kyoten["kyoten_id"], "shozai_hokan_basho_id": basho_id, "shiiresaki_lot_no": shiiresaki_lot_no,
        "gaibu_shiji_no": gaibu_shiji_no, "youto_kbn": youto, "seizou_shiji_id": seizou_shiji_id,
        "seizou_bi": seizou_bi, "shiyou_kigen_bi": shiyou_kigen_bi})
    rid = await insert(db, "T_GENPINHYO_HAKKOU_RIREKI", {
        "houjin_id": houjin_id, "lot_id": lot_id, "genpinhyo_no": no, "hakkou_kbn": hakkou_kbn,
        "saiban_hani_id": hani_id, "kyoten_id": kyoten["kyoten_id"], "hakkou_nichiji": now}, user, shori)
    lot = await get_lot(db, lot_id=lot_id)
    lot["genpinhyo_hakkou_rireki_id"] = rid
    return lot


def joutai_label(shubetsu: str, code: str | None) -> str:
    return label(shubetsu, code)
