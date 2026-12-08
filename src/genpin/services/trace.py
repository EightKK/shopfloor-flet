"""トレース：前方・後方（V_LOT_KEIFU の再帰CTE。法人間ロット対応も同じビューにあるので法人をまたいで続く）、
ノードの詳細、影響ロットの一括保留。"""
from __future__ import annotations

from genpin.db.base import Database, insert, one, utcnow
from ._common import LOT_SELECT, get_lot, int_array
from .errors import GyoumuError
from ._lot_joutai import lot_koushin
from . import _hikiate as H
from . import koutei_jisseki as kj

S_IKKATSU_HORYUU = "TRACE.IKKATSU_HORYUU"

_BACK = """
WITH RECURSIVE e AS (
  SELECT k.oya_lot_id, k.ko_lot_id, k.hen_kbn, k.suuryou, k.hasseimoto_id, k.hassei_nichiji, 1 AS depth,
         ARRAY[k.ko_lot_id, k.oya_lot_id] AS path
    FROM V_LOT_KEIFU k WHERE k.ko_lot_id = $1
  UNION ALL
  SELECT k.oya_lot_id, k.ko_lot_id, k.hen_kbn, k.suuryou, k.hasseimoto_id, k.hassei_nichiji, e.depth + 1,
         e.path || k.oya_lot_id
    FROM e JOIN V_LOT_KEIFU k ON k.ko_lot_id = e.oya_lot_id
   WHERE e.depth < $2 AND NOT (k.oya_lot_id = ANY(e.path))
)
SELECT oya_lot_id, ko_lot_id, hen_kbn, suuryou, hasseimoto_id, hassei_nichiji, min(depth) AS depth
  FROM e GROUP BY oya_lot_id, ko_lot_id, hen_kbn, suuryou, hasseimoto_id, hassei_nichiji
 ORDER BY depth, oya_lot_id
"""

_FWD = """
WITH RECURSIVE e AS (
  SELECT k.oya_lot_id, k.ko_lot_id, k.hen_kbn, k.suuryou, k.hasseimoto_id, k.hassei_nichiji, 1 AS depth,
         ARRAY[k.oya_lot_id, k.ko_lot_id] AS path
    FROM V_LOT_KEIFU k WHERE k.oya_lot_id = $1
  UNION ALL
  SELECT k.oya_lot_id, k.ko_lot_id, k.hen_kbn, k.suuryou, k.hasseimoto_id, k.hassei_nichiji, e.depth + 1,
         e.path || k.ko_lot_id
    FROM e JOIN V_LOT_KEIFU k ON k.oya_lot_id = e.ko_lot_id
   WHERE e.depth < $2 AND NOT (k.ko_lot_id = ANY(e.path))
)
SELECT oya_lot_id, ko_lot_id, hen_kbn, suuryou, hasseimoto_id, hassei_nichiji, min(depth) AS depth
  FROM e GROUP BY oya_lot_id, ko_lot_id, hen_kbn, suuryou, hasseimoto_id, hassei_nichiji
 ORDER BY depth, ko_lot_id
"""


async def _nodes(db: Database, lot_ids: set[int]) -> dict[int, dict]:
    if not lot_ids:
        return {}
    rows = await db.query("""
        SELECT l.lot_id, l.genpinhyo_no, l.genzai_suuryou, l.tani, l.butsuri_joutai_kbn, l.hinshitsu_joutai_kbn,
               l.horyuu_flg, l.sakujo_flg, h.houjin_cd, i.itm_cd, i.sub1, i.hinmoku_mei, i.hinmoku_kbn,
               k.kyoten_cd AS shozai_kyoten_cd, k.kyoten_mei AS shozai_kyoten_mei,
               COALESCE(u.shiiresaki_lot_no, l.shiiresaki_lot_no) AS shiiresaki_lot_no,
               u.ukeire_no, t.torihikisaki_cd AS shiiresaki_cd, t.torihikisaki_mei AS shiiresaki_mei
          FROM T_LOT l JOIN M_HOUJIN h ON h.houjin_id = l.shoyuu_houjin_id
          JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id JOIN M_KYOTEN k ON k.kyoten_id = l.shozai_kyoten_id
          LEFT JOIN T_UKEIRE u ON u.lot_id = l.lot_id AND u.ukeiremoto_kbn = 'SUPPLIER' AND u.sakujo_flg = 0
          LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = u.torihikisaki_id
         WHERE l.lot_id = ANY($1::bigint[])""", [int_array(lot_ids)])
    return {r["lot_id"]: r for r in rows}


async def _trace(db, genpinhyo_no, sql, max_depth, key):
    # 起点は取引の取消で無効にした現品票でもよい（node_shousai と同じ。トレース照会で「無効」と分かるように。DESIGN_NOTES 226）
    start = await one(db, LOT_SELECT.replace("WHERE l.sakujo_flg = 0", "WHERE 1 = 1") + " AND l.genpinhyo_no = $1",
                      [genpinhyo_no])
    if not start:
        raise GyoumuError("LOT_NASHI", genpinhyo_no=genpinhyo_no)
    edges = await db.query(sql, [start["lot_id"], max_depth])
    ids = {start["lot_id"]} | {e["oya_lot_id"] for e in edges} | {e["ko_lot_id"] for e in edges}
    info = await _nodes(db, ids)
    depth = {start["lot_id"]: 0}
    for e in edges:
        nid = e[key]
        depth[nid] = min(depth.get(nid, 999), e["depth"])
    nodes = []
    for lid in sorted(ids, key=lambda x: (depth.get(x, 0), info[x]["genpinhyo_no"])):
        n = dict(info[lid])
        n["depth"] = depth.get(lid, 0)
        nodes.append(n)
    return start, nodes, edges


async def koukou_trace(db: Database, genpinhyo_no: str, max_depth: int = 50) -> dict:
    """後方トレース（子→親。製品ロットから原材料ロットへ）。

    戻り値: {'kiten': 起点の現品票番号,
             'nodes': [{'lot_id','genpinhyo_no','houjin_cd','itm_cd','sub1','hinmoku_mei','hinmoku_kbn','genzai_suuryou','tani',
                        'butsuri_joutai_kbn','hinshitsu_joutai_kbn','horyuu_flg','shozai_kyoten_cd','depth',
                        'shiiresaki_lot_no','ukeire_no','shiiresaki_cd','shiiresaki_mei'（仕入先から受け入れたロットのとき。
                        後方トレースの終点で仕入先とそのロット番号まで辿れる。ほかは None）}],
             'edges': [{'oya_lot_id','ko_lot_id','hen_kbn'（HENKAN/INTERCO/PAID_SUPPLY）,'suuryou','hasseimoto_id','hassei_nichiji','depth'}],
             'houjin_cds': 系譜に現れた法人コードの list}
    """
    start, nodes, edges = await _trace(db, genpinhyo_no, _BACK, max_depth, "oya_lot_id")
    return {"kiten": start["genpinhyo_no"], "nodes": nodes, "edges": edges,
            "houjin_cds": sorted({n["houjin_cd"] for n in nodes})}


async def zenpou_trace(db: Database, genpinhyo_no: str, max_depth: int = 50) -> dict:
    """前方トレース（親→子。原材料・中間品のロットから、それを使ったロットと出荷先へ）。

    戻り値: koukou_trace と同じ形 ＋ 'shukka': [{'genpinhyo_no','shukka_no','shukka_nichiji','shukkasaki_kbn',
             'torihikisaki_cd','torihikisaki_mei','aite_houjin_cd','gaibu_denpyou_no','suuryou'}]（行き着いたロットの出荷）
    """
    start, nodes, edges = await _trace(db, genpinhyo_no, _FWD, max_depth, "ko_lot_id")
    ids = [n["lot_id"] for n in nodes]
    shukka = await db.query("""
        SELECT l.genpinhyo_no, s.shukka_no, s.shukka_nichiji, s.shukkasaki_kbn, t.torihikisaki_cd, t.torihikisaki_mei,
               a.houjin_cd AS aite_houjin_cd, s.gaibu_denpyou_no, m.suuryou
          FROM T_SHUKKA_MEISAI m JOIN T_SHUKKA s ON s.shukka_id = m.shukka_id AND s.sakujo_flg = 0
          JOIN T_LOT l ON l.lot_id = m.lot_id
          LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = s.torihikisaki_id
          LEFT JOIN M_HOUJIN a ON a.houjin_id = s.aite_houjin_id
         WHERE m.lot_id = ANY($1::bigint[]) AND m.sakujo_flg = 0 AND s.joutai_kbn = 'SHIPPED'
         ORDER BY s.shukka_nichiji""", [int_array(ids)])
    return {"kiten": start["genpinhyo_no"], "nodes": nodes, "edges": edges,
            "houjin_cds": sorted({n["houjin_cd"] for n in nodes}), "shukka": shukka}


async def node_shousai(db: Database, genpinhyo_no: str) -> dict:
    """トレースのノード（ロット）の詳細：ロット、それを作ったロット変換、対象ロットとしての工程実績（作業者・装置・不良）、
    投入部材として使われた工程実績、検査結果、保留、受払、発行履歴、工程遷移履歴、受け入れたロットなら受入（仕入先・仕入先ロット番号）。

    戻り値: {'lot': {...}, 'seisei_henkan': [{'lot_henkan_no','henkan_shubetsu_kbn','joutai_kbn'（CANCELLED＝取り消した変換）,
              'hassei_nichiji','koutei_jisseki_no','shutsuryoku_kbn','rank_cd','sanshutsu_suuryou',
              'torikeshi_riyuu'（分割・統合の取消の理由。DESIGN_NOTES 226。無ければ None）}],
             'koutei_jisseki': [{'koutei_jisseki_no','joutai_kbn','chakushu_nichiji','kanryou_nichiji','ryouhin_suu','furyou_suu',
                                 'step_no','koutei_mei','kyoten_cd','sagyousha': [名前],'souchi': [装置コード],'furyou': {理由: 数}}],
             'kensa_kekka': [{'kensa_kekka_no','hantei_kbn','kensasha','touroku_nichiji','meisai': [...] }],
             'horyuu': [...], 'ukeharai': [...], 'hakkou_rireki': [...], 'koutei_rireki': [...],
             'ukeire': None | {'ukeire_no','ukeire_nichiji','ukeiremoto_kbn','torihikisaki_cd','torihikisaki_mei',
                               'aite_houjin_cd','gaibu_denpyou_no'（納品書番号など）,'shiiresaki_lot_no','suuryou',
                               'joutai_kbn'（DONE／CANCELLED＝取り消した受入。DESIGN_NOTES 224）,'torikeshi_riyuu'}}
    """
    lot = await one(db, LOT_SELECT.replace("WHERE l.sakujo_flg = 0", "WHERE 1 = 1") + " AND l.genpinhyo_no = $1",
                    [genpinhyo_no])
    if not lot:
        raise GyoumuError("LOT_NASHI", genpinhyo_no=genpinhyo_no)
    lid = lot["lot_id"]
    seisei = await db.query("""
        SELECT h.lot_henkan_no, h.henkan_shubetsu_kbn, h.joutai_kbn, h.hassei_nichiji, j.koutei_jisseki_no,
               o.shutsuryoku_kbn, o.rank_cd, o.sanshutsu_suuryou,
               (SELECT c.torikeshi_riyuu FROM T_LOT_HENKAN c WHERE c.torikeshi_taishou_lot_henkan_id = h.lot_henkan_id
                   AND c.sakujo_flg = 0 ORDER BY c.lot_henkan_id DESC LIMIT 1) AS torikeshi_riyuu
          FROM T_LOT_HENKAN_SHUTSURYOKU o JOIN T_LOT_HENKAN h ON h.lot_henkan_id = o.lot_henkan_id
          LEFT JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = h.koutei_jisseki_id
         WHERE o.lot_id = $1 AND o.sakujo_flg = 0 ORDER BY h.hassei_nichiji""", [lid])
    js = await db.query("""
        SELECT j.koutei_jisseki_id, j.koutei_jisseki_no, j.joutai_kbn, j.chakushu_nichiji, j.kanryou_nichiji,
               j.ryouhin_suu, j.furyou_suu, s.step_no, p.koutei_mei, k.kyoten_cd, x.yakuwari_kbn, x.suuryou
          FROM T_KOUTEI_JISSEKI_LOT x JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = x.koutei_jisseki_id
          JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_step_id = j.koutei_group_step_id
          JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id JOIN M_KYOTEN k ON k.kyoten_id = j.jisshi_kyoten_id
         WHERE x.lot_id = $1 AND x.sakujo_flg = 0 ORDER BY j.chakushu_nichiji""", [lid])
    for j in js:
        jid = j.pop("koutei_jisseki_id")
        j["sagyousha"] = [r["sagyousha_mei"] for r in await db.query(
            "SELECT w.sagyousha_mei FROM T_KOUTEI_JISSEKI_SAGYOUSHA x JOIN M_SAGYOUSHA w ON w.sagyousha_id = x.sagyousha_id "
            "WHERE x.koutei_jisseki_id = $1 AND x.sakujo_flg = 0 ORDER BY x.tsuika_nichiji", [jid])]
        j["souchi"] = [r["souchi_cd"] for r in await db.query(
            "SELECT s.souchi_cd FROM T_KOUTEI_JISSEKI_SOUCHI x JOIN M_SOUCHI s ON s.souchi_id = x.souchi_id "
            "WHERE x.koutei_jisseki_id = $1 AND x.sakujo_flg = 0", [jid])]
        j["furyou"] = {r["furyou_riyuu_cd"]: r["furyou_suu"] for r in await db.query(
            "SELECT furyou_riyuu_cd, furyou_suu FROM T_KOUTEI_JISSEKI_FURYOU WHERE koutei_jisseki_id = $1 AND sakujo_flg = 0",
            [jid])}
    kensa = await db.query("""SELECT kensa_kekka_id, kensa_kekka_no, hantei_kbn, kensasha, nukitori_suu, touroku_nichiji
                                FROM T_KENSA_KEKKA WHERE lot_id = $1 AND sakujo_flg = 0 ORDER BY touroku_nichiji""", [lid])
    for kk in kensa:
        kid = kk.pop("kensa_kekka_id")
        kk["meisai"] = await db.query("""SELECT ki.koumoku_no, ki.kensa_koumoku_mei, m.sokuteichi, m.hantei_kbn, ki.kagen, ki.jougen
                                           FROM T_KENSA_KEKKA_MEISAI m
                                           JOIN M_KENSA_KIKAKU_KOUMOKU ki ON ki.kensa_kikaku_koumoku_id = m.kensa_kikaku_koumoku_id
                                          WHERE m.kensa_kekka_id = $1 AND m.sakujo_flg = 0 ORDER BY ki.koumoku_no""", [kid])
    horyuu = await db.query("SELECT horyuu_riyuu_kbn, bikou, horyuu_nichiji, kaijo_nichiji, kaijosha FROM T_LOT_HORYUU "
                            "WHERE lot_id = $1 AND sakujo_flg = 0 ORDER BY horyuu_nichiji", [lid])
    ukeharai = await db.query("""SELECT u.ukeharai_kbn, u.zougen_suuryou, u.hasseimoto_shubetsu_kbn, u.hasseimoto_id,
                                        u.hassei_nichiji, k.kyoten_cd FROM T_LOT_UKEHARAI u JOIN M_KYOTEN k ON k.kyoten_id = u.kyoten_id
                                  WHERE u.lot_id = $1 AND u.sakujo_flg = 0 ORDER BY u.hassei_nichiji, u.lot_ukeharai_id""", [lid])
    hakkou = await db.query("""SELECT r.hakkou_kbn, r.hakkou_nichiji, k.kyoten_cd FROM T_GENPINHYO_HAKKOU_RIREKI r
                                 JOIN M_KYOTEN k ON k.kyoten_id = r.kyoten_id WHERE r.lot_id = $1 AND r.sakujo_flg = 0
                                ORDER BY r.hakkou_nichiji""", [lid])
    rireki = await db.query("""SELECT r.jishou_kbn, r.hassei_nichiji, s.step_no, p.koutei_mei, k.kyoten_cd
                                 FROM T_LOT_KOUTEI_RIREKI r
                                 LEFT JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_step_id = r.koutei_group_step_id
                                 LEFT JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                                 LEFT JOIN M_KYOTEN k ON k.kyoten_id = r.kyoten_id
                                WHERE r.lot_id = $1 AND r.sakujo_flg = 0 ORDER BY r.hassei_nichiji, r.lot_koutei_rireki_id""", [lid])
    ukeire = await one(db, """SELECT u.ukeire_no, u.ukeire_nichiji, u.ukeiremoto_kbn, t.torihikisaki_cd, t.torihikisaki_mei,
                                     a.houjin_cd AS aite_houjin_cd, u.gaibu_denpyou_no,
                                     COALESCE(u.shiiresaki_lot_no, $2) AS shiiresaki_lot_no, u.suuryou, u.joutai_kbn,
                                     u.torikeshi_riyuu
                                FROM T_UKEIRE u LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = u.torihikisaki_id
                                LEFT JOIN M_HOUJIN a ON a.houjin_id = u.aite_houjin_id
                               WHERE u.lot_id = $1 AND u.sakujo_flg = 0 ORDER BY u.ukeire_id LIMIT 1""",
                       [lid, lot.get("shiiresaki_lot_no")])
    return {"lot": lot, "seisei_henkan": seisei, "koutei_jisseki": js, "kensa_kekka": kensa, "horyuu": horyuu,
            "ukeharai": ukeharai, "hakkou_rireki": hakkou, "koutei_rireki": rireki, "ukeire": ukeire}


async def eikyou_ikkatsu_horyuu(db: Database, user: str, genpinhyo_no: str, *, houkou: str = "ZENPOU",
                                horyuu_riyuu_kbn: str = "QUALITY", bikou: str | None = None) -> dict:
    """影響ロットの一括保留。起点からトレースした範囲（houkou＝'ZENPOU' 前方／'KOUKOU' 後方）のうち、
    数量が残っていて出荷済・消費済・廃棄でないロットを保留にする（すでに保留中のロットは飛ばす）。

    記録: ロットごとに T_LOT_HORYUU を1行（ロットの所有法人の HOUJIN_ID）と T_LOT.HORYUU_FLG＝1。1トランザクション。
          保留にしたロットが作業中（着手）なら、その工程実績を中断にする（保留〈koutei_jisseki.horyuu〉と同じ。DESIGN_NOTES 159）。
    戻り値: {'horyuu': [現品票番号], 'sumi': [すでに保留中], 'taishougai': [{'genpinhyo_no','butsuri_joutai_kbn'}],
             'shukka': 前方のときの出荷先（顧客への連絡用。zenpou_trace の 'shukka'）,
             'jidou_kaijo': [..]（保留にしたロットの受注の引当を自動で外したもの）,
             'chuudan_koutei_jisseki_ids': [中断にした工程実績のID]}
    """
    tr = await (zenpou_trace(db, genpinhyo_no) if houkou == "ZENPOU" else koukou_trace(db, genpinhyo_no))
    held, sumi, gai, ids, chuudan = [], [], [], [], []
    async with db.transaction():
        now = utcnow()
        for n in tr["nodes"]:
            lot = await one(db, "SELECT * FROM T_LOT WHERE lot_id = $1", [n["lot_id"]])
            if lot["sakujo_flg"] or lot["genzai_suuryou"] <= 0 or lot["butsuri_joutai_kbn"] in ("SHIPPED", "CONSUMED",
                                                                                                  "SCRAPPED"):
                gai.append({"genpinhyo_no": lot["genpinhyo_no"], "butsuri_joutai_kbn": lot["butsuri_joutai_kbn"]})
                continue
            if lot["horyuu_flg"]:
                sumi.append(lot["genpinhyo_no"])
                continue
            await insert(db, "T_LOT_HORYUU", {"houjin_id": lot["shoyuu_houjin_id"], "lot_id": lot["lot_id"],
                                              "horyuu_riyuu_kbn": horyuu_riyuu_kbn, "horyuu_nichiji": now,
                                              "bikou": bikou or f"影響調査（起点 {tr['kiten']}）"}, user, S_IKKATSU_HORYUU)
            await lot_koushin(db, user, S_IKKATSU_HORYUU, lot["lot_id"], {"horyuu_flg": 1})
            if jid := await kj.horyuu_chuudan(db, user, S_IKKATSU_HORYUU, lot["lot_id"], now):
                chuudan.append(jid)
            held.append(lot["genpinhyo_no"])
            ids.append(lot["lot_id"])
        kaijo = await H.seiri(db, user, S_IKKATSU_HORYUU, ids, f"影響ロットの一括保留（起点 {tr['kiten']}）", now)
    return {"horyuu": held, "sumi": sumi, "taishougai": gai, "shukka": tr.get("shukka", []), "jidou_kaijo": kaijo,
            "chuudan_koutei_jisseki_ids": sorted(set(chuudan))}


# ---------------------------------------------------------------------------
# 画面「トレーサビリティ照会」用：系譜の図に要る情報（辺の種別・工程・伝票、法人名、段、保留の対象か）
# ---------------------------------------------------------------------------
HEN_SHUBETSU_MEI = {"PROC": "加工", "ASSY": "組立", "SORT": "選別", "SPLIT": "分割", "MERGE": "統合",
                    "INTERCO": "法人間", "PAID_SUPPLY": "有償支給"}


def _horyuu_taishou(n: dict) -> bool:
    """eikyou_ikkatsu_horyuu が保留にする条件（数量が残り、出荷済・消費済・廃棄でなく、まだ保留でない）。"""
    from decimal import Decimal
    return (not n.get("sakujo_flg") and Decimal(str(n["genzai_suuryou"])) > 0 and not n["horyuu_flg"]
            and n["butsuri_joutai_kbn"] not in ("SHIPPED", "CONSUMED", "SCRAPPED"))


async def keifu_zu(db: Database, genpinhyo_no: str, houkou: str = "KOUKOU", max_depth: int = 50) -> dict:
    """系譜の図（トレース照会画面）。koukou_trace／zenpou_trace の結果に、図を描くための情報を足す。

    引数: houkou＝'KOUKOU'（後方：どこから来たか）／'ZENPOU'（前方：どこへ行ったか）
    戻り値: {'kiten','houkou',
             'nodes': [koukou_trace のノード＋{'houjin_mei','shozai_kyoten_mei',
                        'sedai'（起点からの最長の段数。図の列）,'horyuu_taishou': bool（一括保留で保留になるか）}],
             'edges': [koukou_trace の辺＋{'shubetsu'（PROC/ASSY/SORT/SPLIT/MERGE/INTERCO/PAID_SUPPLY）,'shubetsu_mei',
                        'koutei_mei'（変換を作った工程。無ければ None）,'denpyou_no'（ロット変換番号／出荷番号→受入番号）}],
             'houjin': [{'houjin_cd','houjin_mei'}]（系譜に現れた法人。法人コード順）,
             'horyuu_taishou_suu': int, 'shukka': 前方のときの出荷先（zenpou_trace の 'shukka'。後方は []）}
    例外: LOT_NASHI
    """
    houkou = "ZENPOU" if houkou == "ZENPOU" else "KOUKOU"
    tr = await (zenpou_trace(db, genpinhyo_no, max_depth) if houkou == "ZENPOU" else koukou_trace(db, genpinhyo_no, max_depth))
    henkan_ids = [e["hasseimoto_id"] for e in tr["edges"] if e["hen_kbn"] == "HENKAN"]
    taiou_ids = [e["hasseimoto_id"] for e in tr["edges"] if e["hen_kbn"] != "HENKAN"]
    hk = {}
    if henkan_ids:
        for r in await db.query("""
                SELECT h.lot_henkan_id, h.lot_henkan_no, h.henkan_shubetsu_kbn, p.koutei_mei
                  FROM T_LOT_HENKAN h
                  LEFT JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = h.koutei_jisseki_id
                  LEFT JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_step_id = j.koutei_group_step_id
                  LEFT JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                 WHERE h.lot_henkan_id = ANY($1::bigint[])""", [int_array(henkan_ids)]):
            hk[r["lot_henkan_id"]] = r
    tk = {}
    if taiou_ids:
        for r in await db.query("""
                SELECT t.lot_taiou_id, s.shukka_no, u.ukeire_no FROM T_LOT_TAIOU t
                  LEFT JOIN T_SHUKKA_MEISAI m ON m.shukka_meisai_id = t.shukka_meisai_id
                  LEFT JOIN T_SHUKKA s ON s.shukka_id = m.shukka_id
                  LEFT JOIN T_UKEIRE u ON u.ukeire_id = t.ukeire_id
                 WHERE t.lot_taiou_id = ANY($1::bigint[])""", [int_array(taiou_ids)]):
            tk[r["lot_taiou_id"]] = r
    edges = []
    for e in tr["edges"]:
        e = dict(e)
        if e["hen_kbn"] == "HENKAN":
            h = hk.get(e["hasseimoto_id"]) or {}
            e["shubetsu"] = h.get("henkan_shubetsu_kbn") or "PROC"
            e["koutei_mei"] = h.get("koutei_mei")
            e["denpyou_no"] = h.get("lot_henkan_no")
        else:
            t = tk.get(e["hasseimoto_id"]) or {}
            e["shubetsu"] = e["hen_kbn"]
            e["koutei_mei"] = None
            e["denpyou_no"] = " → ".join(x for x in (t.get("shukka_no"), t.get("ukeire_no")) if x) or None
        e["shubetsu_mei"] = HEN_SHUBETSU_MEI.get(e["shubetsu"], e["shubetsu"])
        edges.append(e)
    # 段：起点から辺をたどった最長の段数（DAG。巡回は trace 側で除いてある）
    start_id = next(n["lot_id"] for n in tr["nodes"] if n["genpinhyo_no"] == tr["kiten"])
    nxt: dict[int, list[int]] = {}
    for e in edges:
        a, b = (e["ko_lot_id"], e["oya_lot_id"]) if houkou == "KOUKOU" else (e["oya_lot_id"], e["ko_lot_id"])
        nxt.setdefault(a, []).append(b)
    sedai = {start_id: 0}
    for _ in range(len(tr["nodes"]) + 1):
        changed = False
        for a, bs in nxt.items():
            if a not in sedai:
                continue
            for b in bs:
                if sedai.get(b, -1) < sedai[a] + 1 and sedai[a] + 1 <= len(tr["nodes"]):
                    sedai[b] = sedai[a] + 1
                    changed = True
        if not changed:
            break
    hj = {r["houjin_cd"]: r["houjin_mei"] for r in await db.query(
        "SELECT houjin_cd, houjin_mei FROM M_HOUJIN WHERE sakujo_flg = 0")}
    nodes = []
    for n in tr["nodes"]:
        n = dict(n)
        n["houjin_mei"] = hj.get(n["houjin_cd"])
        n["sedai"] = sedai.get(n["lot_id"], n["depth"])
        n["horyuu_taishou"] = _horyuu_taishou(n)
        nodes.append(n)
    nodes.sort(key=lambda n: (n["sedai"], n["houjin_cd"], n["genpinhyo_no"]))
    return {"kiten": tr["kiten"], "houkou": houkou, "nodes": nodes, "edges": edges,
            "houjin": [{"houjin_cd": c, "houjin_mei": hj.get(c)} for c in tr["houjin_cds"]],
            "horyuu_taishou_suu": sum(1 for n in nodes if n["horyuu_taishou"]),
            "shukka": tr.get("shukka", [])}


async def kiten_kouho(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """トレースの起点の候補（デモ用の「候補」ボタン）：系譜に辺を持つロット（受入・変換の産出・出荷したロット）。

    戻り値: [{'genpinhyo_no','houjin_cd','itm_cd','sub1','hinmoku_mei','genzai_suuryou','tani','butsuri_joutai_kbn'}]（新しい順）
    """
    return await db.query("""
        SELECT l.genpinhyo_no, h.houjin_cd, i.itm_cd, i.sub1, i.hinmoku_mei, l.genzai_suuryou, l.tani, l.butsuri_joutai_kbn
          FROM T_LOT l JOIN M_HOUJIN h ON h.houjin_id = l.shoyuu_houjin_id JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
         WHERE l.sakujo_flg = 0 AND ($1::text IS NULL OR h.houjin_cd = $1)
           AND EXISTS (SELECT 1 FROM V_LOT_KEIFU k WHERE k.ko_lot_id = l.lot_id OR k.oya_lot_id = l.lot_id)
         ORDER BY l.lot_id DESC LIMIT 60""", [houjin_cd])


async def genpinhyo_no_of(db: Database, lot_id: int) -> str:
    """ロットID → 現品票番号（画面を lot_id で開いたとき）。例外: LOT_NASHI"""
    return (await get_lot(db, lot_id=int(lot_id)))["genpinhyo_no"]
