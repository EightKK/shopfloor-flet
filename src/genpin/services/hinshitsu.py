"""品質の後処理：保留・不合格のロットの一覧、不適合の起票、処置の決定（リワーク／特別採用／廃棄）、保留の解除、
検査記録（規格の候補・判定）、完了の取消の対象一覧。

業務フロー（flow3 例外）の「保留にして不適合を起票 → 処置を決める → 特別採用を承認・保留を解除／リワーク／廃棄の受払」と、
「班長に訂正を頼む → 完了の取消」に当たる。判断は docs/DESIGN_NOTES.md の「品質の後処理」。
"""
from __future__ import annotations

from decimal import Decimal

from genpin.db.base import D, Database, insert, norm, one, update, utcnow
from genpin.schema.codes import label
from ._common import (LOT_SELECT, add_rireki, add_ukeharai, buzai_shiyou_chuu, get_kyoten, get_lot, hizuke_ni, ikisaki_kouho, int_array,
                      kigen_joutai, kyoten_kyou, lot_summary, next_doc_no, step_info)
from .errors import GyoumuError
from . import _hikiate as H
from . import koutei_jisseki as kj
from . import seizou_shiji

S_KIHYOU = "HINSHITSU.FUTEKIGOU_KIHYOU"
S_SHOCHI = "HINSHITSU.SHOCHI_KETTEI"
S_KAIJO = "HINSHITSU.HORYUU_KAIJO"
S_KENSA = "HINSHITSU.KENSA"
S_KIGEN = "HINSHITSU.KIGEN_HENKOU"

SHOCHI = ("REWORK", "CONCESSION", "SCRAP")
_DEAD = ("CONSUMED", "SHIPPED", "SCRAPPED")


# ---------------------------------------------------------------------------
# 内部の部品
# ---------------------------------------------------------------------------
async def _open_futekigou(db: Database, lot_id: int) -> dict | None:
    """処置が終わっていない不適合（起票・処置決定）のうち新しいもの。"""
    return await one(db, "SELECT * FROM T_FUTEKIGOU WHERE lot_id = $1 AND joutai_kbn IN ('OPEN','DECIDED') "
                         "AND sakujo_flg = 0 ORDER BY futekigou_id DESC LIMIT 1", [lot_id])


async def _release_holds(db: Database, user: str, shori: str, lot: dict, now) -> int:
    rows = await db.query("SELECT lot_horyuu_id FROM T_LOT_HORYUU WHERE lot_id = $1 AND kaijo_nichiji IS NULL "
                          "AND sakujo_flg = 0", [lot["lot_id"]])
    for r in rows:
        await update(db, "T_LOT_HORYUU", r["lot_horyuu_id"], {"kaijo_nichiji": now, "kaijosha": user}, user, shori)
    if lot["horyuu_flg"]:
        await update(db, "T_LOT", lot["lot_id"], {"horyuu_flg": 0}, user, shori)
    return len(rows)


async def _require_not_working(db: Database, lot: dict):
    """作業中（着手・中断の工程実績の対象。一緒に加工する2本目以降の対象を含む）なら SAGYOU_CHUU_SHOCHI、
    作業中の部材なら BUZAI_SHIYOU_CHUU（DESIGN_NOTES 153）。"""
    j = await kj._active_jisseki(db, lot["lot_id"])
    if j:
        raise GyoumuError("SAGYOU_CHUU_SHOCHI", genpinhyo_no=lot["genpinhyo_no"], koutei_jisseki_no=j["koutei_jisseki_no"])
    if e := buzai_shiyou_chuu(lot):
        raise e


def _futekigou_view(f: dict | None) -> dict | None:
    if not f:
        return None
    return {"futekigou_id": f["futekigou_id"], "futekigou_no": f["futekigou_no"], "joutai_kbn": f["joutai_kbn"],
            "shochi_kbn": f["shochi_kbn"], "futekigou_suuryou": f["futekigou_suuryou"], "shouninsha": f["shouninsha"],
            "kensa_kekka_id": f["kensa_kekka_id"], "touroku_nichiji": f["touroku_nichiji"]}


# ---------------------------------------------------------------------------
# 一覧
# ---------------------------------------------------------------------------
async def youshochi_ichiran(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None) -> list[dict]:
    """処置が必要なロット（保留中か不合格で、数量が残り、消費・出荷・廃棄されていないもの）と、
    処置決定のまま復帰を待つリワークのロット。所有法人・所在拠点で絞れる。

    戻り値: [{lot_summary の項目, 'horyuu': {'horyuu_riyuu_kbn','bikou','horyuu_nichiji'}|None,
              'futekigou': {'futekigou_no','joutai_kbn','shochi_kbn',...}|None,
              'step_no','koutei_mei','koutei_group_mei'（現在ステップ）, 'shozai_hokan_basho_mei'}]（現品票番号順）
    """
    sql = LOT_SELECT + """ AND l.genzai_suuryou > 0 AND l.butsuri_joutai_kbn NOT IN ('CONSUMED','SHIPPED','SCRAPPED')
        AND (l.horyuu_flg = 1 OR l.hinshitsu_joutai_kbn = 'FAIL'
             OR EXISTS (SELECT 1 FROM T_FUTEKIGOU f WHERE f.lot_id = l.lot_id AND f.joutai_kbn IN ('OPEN','DECIDED')
                         AND f.sakujo_flg = 0))"""
    params: list = []
    if houjin_cd:
        params.append(houjin_cd)
        sql += f" AND h.houjin_cd = ${len(params)}"
    if kyoten_cd:
        params.append(kyoten_cd)
        sql += f" AND k.kyoten_cd = ${len(params)}"
    lots = await db.query(sql + " ORDER BY l.genpinhyo_no", params)
    if not lots:
        return []
    ids = int_array([x["lot_id"] for x in lots])
    holds = {r["lot_id"]: r for r in await db.query(
        "SELECT DISTINCT ON (lot_id) lot_id, horyuu_riyuu_kbn, bikou, horyuu_nichiji FROM T_LOT_HORYUU "
        "WHERE lot_id = ANY($1::bigint[]) AND kaijo_nichiji IS NULL AND sakujo_flg = 0 "
        "ORDER BY lot_id, horyuu_nichiji DESC", [ids])}
    futs = {r["lot_id"]: r for r in await db.query(
        "SELECT DISTINCT ON (lot_id) * FROM T_FUTEKIGOU WHERE lot_id = ANY($1::bigint[]) "
        "AND joutai_kbn IN ('OPEN','DECIDED') AND sakujo_flg = 0 ORDER BY lot_id, futekigou_id DESC", [ids])}
    out = []
    for x in lots:
        st = {"step_no": None, "koutei_mei": None, "koutei_group_mei": None}
        if x["genzai_koutei_group_step_id"]:
            si = await step_info(db, x["genzai_bop_shiyou_kasho_id"], x["genzai_koutei_group_step_id"])
            st = {"step_no": si["step_no"], "koutei_mei": si["koutei_mei"], "koutei_group_mei": si["koutei_group_mei"]}
        h = holds.get(x["lot_id"])
        out.append({**lot_summary(x), **st, "shozai_hokan_basho_mei": x["shozai_hokan_basho_mei"],
                    "horyuu": ({"horyuu_riyuu_kbn": h["horyuu_riyuu_kbn"], "bikou": h["bikou"],
                                "horyuu_nichiji": h["horyuu_nichiji"]} if h else None),
                    "futekigou": _futekigou_view(futs.get(x["lot_id"]))})
    return out


async def lot_hinshitsu(db: Database, genpinhyo_no: str) -> dict:
    """1ロットの品質の状況（処置画面の右の欄）。

    戻り値: {'lot': lot_summary, 'step': {'step_no','koutei_mei','koutei_group_mei'}|None,
             'horyuu': [{'horyuu_riyuu_kbn','bikou','horyuu_nichiji'}]（解除されていないもの）,
             'futekigou': 処置が終わっていない不適合|None, 'rework_dekiru': bool（リワークの遷移ルールがある）,
             'sagyou_chuu': bool（着手中・中断中の工程実績がある）,
             'kigen_joutai': 'GIRE'|'MAJIKA'|None（使用期限の状態）, 'kigen_rireki': kigen_rireki}
    """
    lot = await get_lot(db, genpinhyo_no)
    step = None
    rework = False
    if lot["genzai_koutei_group_step_id"]:
        si = await step_info(db, lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])
        step = {"step_no": si["step_no"], "koutei_mei": si["koutei_mei"], "koutei_group_mei": si["koutei_group_mei"]}
        rework = bool(await one(db, "SELECT 1 AS x FROM M_BOP_SENI WHERE seni_moto_bop_shiyou_kasho_id = $1 "
                                    "AND seni_shubetsu_kbn = 'REWORK' AND sakujo_flg = 0 LIMIT 1",
                                [lot["genzai_bop_shiyou_kasho_id"]]))
    holds = await db.query("SELECT horyuu_riyuu_kbn, bikou, horyuu_nichiji FROM T_LOT_HORYUU WHERE lot_id = $1 "
                           "AND kaijo_nichiji IS NULL AND sakujo_flg = 0 ORDER BY horyuu_nichiji", [lot["lot_id"]])
    working = await kj._active_jisseki(db, lot["lot_id"])
    return {"lot": {**lot_summary(lot), "shozai_hokan_basho_mei": lot["shozai_hokan_basho_mei"]}, "step": step,
            "horyuu": holds, "futekigou": _futekigou_view(await _open_futekigou(db, lot["lot_id"])),
            "rework_dekiru": rework, "sagyou_chuu": bool(working),
            "kigen_joutai": kigen_joutai(lot["shiyou_kigen_bi"], kyoten_kyou(lot["shozai_timezone"])),
            "kigen_rireki": await kigen_rireki(db, genpinhyo_no)}


# ---------------------------------------------------------------------------
# 起票・処置・解除
# ---------------------------------------------------------------------------
async def futekigou_kihyou(db: Database, user: str, genpinhyo_no: str, *, horyuu_riyuu_kbn: str = "QUALITY",
                           bikou: str | None = None, kensa_kekka_id: int | None = None) -> dict:
    """不適合を起票し（処置前）、ロットを保留にする（保留中なら保留に不適合を結び付ける）。

    数量はロットの現在数量（一部だけのときは先に分割する）。
    記録: T_FUTEKIGOU（起票）、T_LOT_HORYUU（不適合つき）、T_LOT.HORYUU_FLG＝1（作業中なら中断）
    戻り値: {'futekigou_no', 'futekigou_id', 'lot': lot_summary, 'jidou_kaijo': [..]（保留で自動で外した受注の引当）}
    例外: FUTEKIGOU_KIHYOU_ZUMI（処置が終わっていない不適合がある）、LOT_SHOCHI_FUKA（消費済・出荷済・廃棄・数量0）
    """
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        if lot["butsuri_joutai_kbn"] in _DEAD or D(lot["genzai_suuryou"]) <= 0:
            raise GyoumuError("LOT_SHOCHI_FUKA", genpinhyo_no=genpinhyo_no,
                              joutai=label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"]))
        f = await _open_futekigou(db, lot["lot_id"])
        if f:
            raise GyoumuError("FUTEKIGOU_KIHYOU_ZUMI", futekigou_no=f["futekigou_no"])
        k = await get_kyoten(db, kyoten_id=lot["shozai_kyoten_id"])
        now = utcnow()
        fno = await next_doc_no(db, "T_FUTEKIGOU", "futekigou_no", "NC", k, now)
        fid = await insert(db, "T_FUTEKIGOU", {"houjin_id": lot["shoyuu_houjin_id"], "futekigou_no": fno,
                                               "lot_id": lot["lot_id"], "kensa_kekka_id": kensa_kekka_id,
                                               "futekigou_suuryou": D(lot["genzai_suuryou"]), "joutai_kbn": "OPEN"},
                           user, S_KIHYOU)
        kaijo: list[dict] = []
        if lot["horyuu_flg"]:
            await db.execute("UPDATE T_LOT_HORYUU SET futekigou_id = $1, koushinsha = $2, koushin_nichiji = $3, "
                             "koushin_shori = $4 WHERE lot_id = $5 AND kaijo_nichiji IS NULL AND futekigou_id IS NULL "
                             "AND sakujo_flg = 0", [fid, user, now, S_KIHYOU, lot["lot_id"]])
        else:
            h = await kj.horyuu(db, user, genpinhyo_no, horyuu_riyuu_kbn,
                                bikou or label("HORYUU_RIYUU_KBN", horyuu_riyuu_kbn), futekigou_id=fid)
            kaijo = h.get("jidou_kaijo") or []
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"futekigou_no": fno, "futekigou_id": fid, "lot": lot_summary(lot), "jidou_kaijo": kaijo}


async def shochi_kettei(db: Database, user: str, genpinhyo_no: str, shochi_kbn: str, *, bikou: str | None = None) -> dict:
    """不適合の処置を決めて実行する（承認者＝操作者）。処置前の不適合が無ければ起票してから処置する。

    shochi_kbn:
      REWORK     … リワーク（koutei_jisseki.rework_shiji と同じ。戻り先の待ちへ。不適合は処置決定、復帰先の完了で完了）
      CONCESSION … 特別採用。品質＝条件付き、保留を解除、不適合＝完了。工程を終えた不良ロット（そのステップで完了）なら
                   既定の行き先の待ちへ進め（行き先が無ければ在庫）、保留置場から出す
      SCRAP      … 廃棄。受払（廃棄−、発生元＝不適合）、ロット＝廃棄・数量0、保留を解除、不適合＝完了。受注の引当は自動で外す
                   処置決定のリワーク中のロットも廃棄できる（リワークをやめる。その不適合を廃棄で完了。DESIGN_NOTES 206）
    戻り値: {'futekigou_no', 'shochi_kbn', 'lot': lot_summary, 'ikisaki': {'step_no','koutei_mei'}|None,
             'modorisaki'・'fukkisaki'（リワークのとき）, 'jidou_kaijo': [..]（起票の保留・廃棄で自動で外した受注の引当）}
    例外: SHOCHI_FUSEI、SAGYOU_CHUU_SHOCHI（作業中の工程実績がある）、FUTEKIGOU_SHOCHI_ZUMI（処置決定済み。リワークの廃棄は除く）、
          REWORK_SENI_NASHI、LOT_SHOCHI_FUKA
    """
    if shochi_kbn not in SHOCHI:
        raise GyoumuError("SHOCHI_FUSEI", shochi_kbn=shochi_kbn)
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        await _require_not_working(db, lot)
        f = await _open_futekigou(db, lot["lot_id"])
        # 処置決定のリワークは、廃棄に限って変えられる（リワークをやめる。途中で不合格になったときの出口。DESIGN_NOTES 206）
        if f and f["joutai_kbn"] == "DECIDED" and not (f["shochi_kbn"] == "REWORK" and shochi_kbn == "SCRAP"):
            raise GyoumuError("FUTEKIGOU_SHOCHI_ZUMI", futekigou_no=f["futekigou_no"],
                              shochi=label("SHOCHI_KBN", f["shochi_kbn"]))
        kaijo: list[dict] = []
        if not f:
            kaijo += (await futekigou_kihyou(db, user, genpinhyo_no, bikou=bikou))["jidou_kaijo"]
            f = await _open_futekigou(db, lot["lot_id"])
        if shochi_kbn == "REWORK":
            r = await kj.rework_shiji(db, user, genpinhyo_no, bikou)
            return {"futekigou_no": r["futekigou_no"], "shochi_kbn": "REWORK", "lot": r["lot"], "ikisaki": None,
                    "modorisaki": r["modorisaki"], "fukkisaki": r["fukkisaki"], "jidou_kaijo": kaijo + r["jidou_kaijo"]}
        lot = await get_lot(db, lot_id=lot["lot_id"])
        now = utcnow()
        ikisaki = None
        if shochi_kbn == "CONCESSION":
            await _release_holds(db, user, S_SHOCHI, lot, now)
            vals: dict = {"hinshitsu_joutai_kbn": "COND", "horyuu_flg": 0}
            if lot["butsuri_joutai_kbn"] == "WIP" and lot["koutei_joutai_kbn"] == "DONE" and lot["genzai_koutei_group_step_id"]:
                kouho = await ikisaki_kouho(db, lot["hinmoku_id"], lot["genzai_bop_shiyou_kasho_id"],
                                            lot["genzai_koutei_group_step_id"], lot["shozai_kyoten_id"])
                kitei = next((c for c in kouho if c["kitei"]), None)
                vals["shozai_hokan_basho_id"] = None
                if kitei:
                    vals.update({"genzai_bop_shiyou_kasho_id": kitei["bop_shiyou_kasho_id"],
                                 "genzai_koutei_group_step_id": kitei["koutei_group_step_id"], "koutei_joutai_kbn": "WAIT"})
                    ikisaki = {"step_no": kitei["step_no"], "koutei_mei": kitei["koutei_mei"],
                               "jisshi_kyoten_cd": kitei["jisshi_kyoten_cd"], "idou_hitsuyou": kitei["idou_hitsuyou"]}
                else:
                    vals["butsuri_joutai_kbn"] = "STOCK"
                await update(db, "T_LOT", lot["lot_id"], vals, user, S_SHOCHI)
                if kitei:
                    await add_rireki(db, user, S_SHOCHI, lot=lot, usage_id=kitei["bop_shiyou_kasho_id"],
                                     step_id=kitei["koutei_group_step_id"], jishou="ARRIVE",
                                     kyoten_id=lot["shozai_kyoten_id"], now=now)
                else:   # 行き先が無く在庫に入れた＝その工程を終えた（受払表の工程別の残高を再現するため。DESIGN_NOTES 103）
                    await add_rireki(db, user, S_SHOCHI, lot=lot, usage_id=lot["genzai_bop_shiyou_kasho_id"],
                                     step_id=lot["genzai_koutei_group_step_id"], jishou="COMPLETE",
                                     kyoten_id=lot["shozai_kyoten_id"], now=now)
            else:
                await update(db, "T_LOT", lot["lot_id"], vals, user, S_SHOCHI)
        else:  # SCRAP
            q = D(lot["genzai_suuryou"])
            if lot["butsuri_joutai_kbn"] in _DEAD or q <= 0:
                raise GyoumuError("LOT_SHOCHI_FUKA", genpinhyo_no=genpinhyo_no,
                                  joutai=label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"]))
            await _release_holds(db, user, S_SHOCHI, lot, now)
            await add_ukeharai(db, user, S_SHOCHI, lot_id=lot["lot_id"], houjin_id=lot["shoyuu_houjin_id"],
                               hinmoku_id=lot["hinmoku_id"], kyoten_id=lot["shozai_kyoten_id"], kbn="SCRAP",
                               suuryou=-q, src_kbn="FUTEKIGOU", src_id=f["futekigou_id"], now=now)
            await update(db, "T_LOT", lot["lot_id"], {"genzai_suuryou": Decimal(0), "butsuri_joutai_kbn": "SCRAPPED",
                                                      "horyuu_flg": 0, "modorisaki_koutei_group_step_id": None,
                                                      "fukkisaki_koutei_group_step_id": None}, user, S_SHOCHI)
            kaijo += await H.seiri(db, user, S_SHOCHI, [lot["lot_id"]], f"廃棄（{f['futekigou_no']}）", now)
        await update(db, "T_FUTEKIGOU", f["futekigou_id"], {"shochi_kbn": shochi_kbn, "shouninsha": user,
                                                             "joutai_kbn": "CLOSED"}, user, S_SHOCHI)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[lot["lot_id"]])   # 製造指示の完了（DESIGN_NOTES 164）
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"futekigou_no": f["futekigou_no"], "shochi_kbn": shochi_kbn, "lot": lot_summary(lot), "ikisaki": ikisaki,
            "jidou_kaijo": kaijo}


async def horyuu_kaijo(db: Database, user: str, genpinhyo_no: str) -> dict:
    """保留を解除する（不合格でなく、処置前の不適合も無いロット。調査の保留が晴れたときなど）。

    不合格・処置前の不適合があるときは解除しない（処置で解除する：特別採用・リワーク・廃棄）。
    戻り値: {'kaijo_kensuu', 'lot': lot_summary}
    例外: HORYUU_NASHI、HORYUU_KAIJO_FUKA（不合格か、処置前の不適合がある）
    """
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        f = await _open_futekigou(db, lot["lot_id"])
        if lot["hinshitsu_joutai_kbn"] == "FAIL" or (f and f["joutai_kbn"] == "OPEN"):
            raise GyoumuError("HORYUU_KAIJO_FUKA", genpinhyo_no=genpinhyo_no)
        r = await kj.horyuu_kaijo(db, user, genpinhyo_no)
    return r


# ---------------------------------------------------------------------------
# 検査記録
# ---------------------------------------------------------------------------
async def kensa_kikaku_kouho(db: Database, genpinhyo_no: str) -> dict:
    """ロットの品目に使える検査規格（工程ごとの承認済の版。作成中・廃止の版は出さない。DESIGN_NOTES 220）と項目。
    今の工程の規格を先頭にする。

    戻り値: {'lot': lot_summary, 'kikaku': [{'kensa_kikaku_id','koutei_cd','koutei_mei','han','nukitori_houshiki_kbn',
              'genzai': bool（今の工程）, 'koumoku': [{'koumoku_no','kensa_koumoku_mei','kagen','jougen','hantei_houshiki_kbn'}]}]}
    """
    lot = await get_lot(db, genpinhyo_no)
    cur_koutei = None
    if lot["genzai_koutei_group_step_id"]:
        si = await step_info(db, lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])
        cur_koutei = si["koutei_cd"]
    specs = await db.query("""SELECT DISTINCT ON (s.koutei_id) s.kensa_kikaku_id, s.han, s.nukitori_houshiki_kbn,
                                     p.koutei_cd, p.koutei_mei
                                FROM M_KENSA_KIKAKU s JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                               WHERE s.hinmoku_id = $1 AND s.joutai_kbn = 'APPROVED' AND s.sakujo_flg = 0
                               ORDER BY s.koutei_id, s.han DESC""", [lot["hinmoku_id"]])
    out = []
    for s in specs:
        items = await db.query("""SELECT koumoku_no, kensa_koumoku_mei, kagen, jougen, hantei_houshiki_kbn
                                    FROM M_KENSA_KIKAKU_KOUMOKU WHERE kensa_kikaku_id = $1 AND sakujo_flg = 0
                                   ORDER BY koumoku_no""", [s["kensa_kikaku_id"]])
        out.append({**s, "genzai": s["koutei_cd"] == cur_koutei, "koumoku": items})
    out.sort(key=lambda x: (not x["genzai"], x["koutei_cd"]))
    return {"lot": lot_summary(lot), "kikaku": out}


def koumoku_hantei(koumoku: dict, sokuteichi) -> str | None:
    """計量の項目の判定（下限 ≤ 測定値 ≤ 上限なら OK）。測定値が無い・計量でないときは None。"""
    if sokuteichi in (None, "") or koumoku.get("hantei_houshiki_kbn") not in (None, "VAR"):
        return None
    v = D(sokuteichi)
    lo, hi = koumoku.get("kagen"), koumoku.get("jougen")
    if (lo is not None and v < D(lo)) or (hi is not None and v > D(hi)):
        return "NG"
    return "OK"


async def kensa_touroku(db: Database, user: str, genpinhyo_no: str, koutei_cd: str, *, meisai: list[dict],
                        hantei_kbn: str | None = None, nukitori_suu=None) -> dict:
    """検査結果を登録する（画面用）。項目の判定を規格から決め、総合判定を出し、不合格なら不適合を起票して保留にする。

    meisai: [{'koumoku_no', 'sokuteichi'（計量）, 'hantei_kbn'（計数・目視の OK/NG）}]。計量は測定値から判定する。
    hantei_kbn: 総合判定 PASS/FAIL/COND。省略時は項目に NG が1つでもあれば FAIL、無ければ PASS。
        項目に NG があるのに PASS は指定できない（KENSA_HANTEI_FUSEI。COND は指定できる）。
    記録: koutei_jisseki.kensa_kekka_touroku（T_KENSA_KEKKA・明細、ロットの品質状態）、不合格なら futekigou_kihyou。
        いま不合格のロットは、合格・条件付きの判定では品質状態を変えない（処置で戻す。DESIGN_NOTES 154）。
    戻り値: {'kensa_kekka_no', 'hantei_kbn', 'ng_koumoku': [koumoku_no], 'futekigou_no'|None, 'lot': lot_summary,
             'jidou_kaijo': [..]（不合格で自動で外した受注の引当）, 'hinshitsu_sueoki': bool（不合格のまま据え置いた）}
    例外: KENSA_KIKAKU_NASHI、KENSA_MI_NYUURYOKU（判定できない項目がある）、KENSA_HANTEI_FUSEI
    """
    async with db.transaction():
        cand = await kensa_kikaku_kouho(db, genpinhyo_no)
        spec = next((s for s in cand["kikaku"] if s["koutei_cd"] == koutei_cd), None)
        if not spec:
            raise GyoumuError("KENSA_KIKAKU_NASHI", itm_cd=cand["lot"]["itm_cd"], koutei_cd=koutei_cd)
        given = {int(m["koumoku_no"]): m for m in meisai}
        rows, ng, missing = [], [], []
        for it in spec["koumoku"]:
            m = given.get(int(it["koumoku_no"]), {})
            h = koumoku_hantei(it, m.get("sokuteichi")) or m.get("hantei_kbn")
            if h not in ("OK", "NG"):
                missing.append(it["koumoku_no"])
                continue
            if h == "NG":
                ng.append(it["koumoku_no"])
            rows.append({"koumoku_no": it["koumoku_no"], "sokuteichi": m.get("sokuteichi") or None, "hantei_kbn": h})
        if missing:
            raise GyoumuError("KENSA_MI_NYUURYOKU", koumoku=", ".join(str(x) for x in missing))
        hk = hantei_kbn or ("FAIL" if ng else "PASS")
        if hk == "PASS" and ng:
            raise GyoumuError("KENSA_HANTEI_FUSEI", koumoku=", ".join(str(x) for x in ng))
        r = await kj.kensa_kekka_touroku(db, user, genpinhyo_no, koutei_cd, hk, meisai=rows, nukitori_suu=nukitori_suu)
        fno = None
        kaijo = list(r["jidou_kaijo"])
        if hk == "FAIL":
            lot = await get_lot(db, genpinhyo_no)
            f = await _open_futekigou(db, lot["lot_id"])
            if f:
                fno = f["futekigou_no"]
            else:
                fr = await futekigou_kihyou(db, user, genpinhyo_no, bikou="検査不合格", kensa_kekka_id=r["kensa_kekka_id"])
                fno = fr["futekigou_no"]
                kaijo += fr["jidou_kaijo"]
        lot = await get_lot(db, genpinhyo_no)
    return {"kensa_kekka_no": r["kensa_kekka_no"], "hantei_kbn": hk, "ng_koumoku": ng, "futekigou_no": fno,
            "lot": lot_summary(lot), "jidou_kaijo": kaijo, "hinshitsu_sueoki": r["hinshitsu_sueoki"]}


async def kensa_rireki(db: Database, genpinhyo_no: str) -> list[dict]:
    """ロットの検査結果（新しい順）。戻り値: [{'kensa_kekka_no','hantei_kbn','koutei_mei','han','kensasha','touroku_nichiji'}]"""
    lot = await get_lot(db, genpinhyo_no)
    return await db.query("""SELECT r.kensa_kekka_no, r.hantei_kbn, p.koutei_mei, s.han, r.kensasha, r.touroku_nichiji
                               FROM T_KENSA_KEKKA r LEFT JOIN M_KENSA_KIKAKU s ON s.kensa_kikaku_id = r.kensa_kikaku_id
                               LEFT JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                              WHERE r.lot_id = $1 AND r.sakujo_flg = 0 ORDER BY r.touroku_nichiji DESC, r.kensa_kekka_id DESC""",
                          [lot["lot_id"]])


# ---------------------------------------------------------------------------
# 使用期限の変更（DESIGN_NOTES 173）
# ---------------------------------------------------------------------------
async def kigen_henkou(db: Database, user: str, genpinhyo_no: str, shiyou_kigen_bi, riyuu: str) -> dict:
    """ロットの使用期限を変える（再検査で延長・短縮など。期限切れのロットも変えられる）。理由は必須。
    shiyou_kigen_bi＝新しい期限 'YYYY-MM-DD'（空・None で期限なし）。

    記録: T_LOT_KIGEN_RIREKI（前の期限・後の期限・理由・日時）、T_LOT.SHIYOU_KIGEN_BI
    戻り値: {'lot': lot_summary, 'mae_kigen_bi', 'ato_kigen_bi'}
    例外: KIGEN_RIYUU_NASHI、SEIZOU_HIZUKE_FUSEI（日付の形）、KIGEN_FUSEI（製造日より前）、KIGEN_ONAJI、
          KIGEN_HENKOU_FUKA（消費済・出荷済・廃棄のロット）
    """
    riyuu = (riyuu or "").strip()
    if not riyuu:
        raise GyoumuError("KIGEN_RIYUU_NASHI")
    ato = hizuke_ni(shiyou_kigen_bi)
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        if lot["butsuri_joutai_kbn"] in _DEAD:
            raise GyoumuError("KIGEN_HENKOU_FUKA", genpinhyo_no=genpinhyo_no,
                              joutai=label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"]))
        mae = str(lot["shiyou_kigen_bi"])[:10] if lot["shiyou_kigen_bi"] else None
        if ato and ato < str(lot["seizou_bi"])[:10]:
            raise GyoumuError("KIGEN_FUSEI", kigen=ato, seizou_bi=str(lot["seizou_bi"])[:10])
        if ato == mae:
            raise GyoumuError("KIGEN_ONAJI", kigen=ato or "期限なし")
        now = utcnow()
        await insert(db, "T_LOT_KIGEN_RIREKI", {"houjin_id": lot["shoyuu_houjin_id"], "lot_id": lot["lot_id"],
                                                "mae_kigen_bi": mae, "ato_kigen_bi": ato, "henkou_riyuu": riyuu,
                                                "henkou_nichiji": now}, user, S_KIGEN)
        await update(db, "T_LOT", lot["lot_id"], {"shiyou_kigen_bi": ato}, user, S_KIGEN)
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"lot": lot_summary(lot), "mae_kigen_bi": mae, "ato_kigen_bi": ato}


async def kigen_rireki(db: Database, genpinhyo_no: str) -> list[dict]:
    """ロットの使用期限の変更履歴（新しい順）。
    戻り値: [{'mae_kigen_bi','ato_kigen_bi','henkou_riyuu','henkou_nichiji','tourokusha'}]"""
    lot = await get_lot(db, genpinhyo_no)
    return await db.query("""SELECT mae_kigen_bi, ato_kigen_bi, henkou_riyuu, henkou_nichiji, tourokusha FROM T_LOT_KIGEN_RIREKI
                              WHERE lot_id = $1 AND sakujo_flg = 0 ORDER BY henkou_nichiji DESC, lot_kigen_rireki_id DESC""",
                          [lot["lot_id"]])


# ---------------------------------------------------------------------------
# 完了の取消（班長の画面）
# ---------------------------------------------------------------------------
async def kanryou_ichiran(db: Database, genpinhyo_no: str) -> list[dict]:
    """完了の取消の対象になる工程実績：ロットを対象にした完了と、ロットを産出した完了（新しい順）。

    戻り値: [{'koutei_jisseki_id','koutei_jisseki_no','moto_genpinhyo_no'（対象ロット）,'step_no','koutei_mei',
              'koutei_group_mei','kanryou_nichiji','ryouhin_suu','furyou_suu','sanshutsu': [現品票番号]}]
    """
    lot = await get_lot(db, genpinhyo_no)
    rows = await db.query("""SELECT j.koutei_jisseki_id, j.koutei_jisseki_no, j.lot_id, j.bop_shiyou_kasho_id, j.koutei_group_step_id,
                                    j.kanryou_nichiji, j.ryouhin_suu, j.furyou_suu, l.genpinhyo_no AS moto_genpinhyo_no
                               FROM T_KOUTEI_JISSEKI j JOIN T_LOT l ON l.lot_id = j.lot_id
                              WHERE j.joutai_kbn = 'DONE' AND j.sakujo_flg = 0
                                AND (j.lot_id = $1 OR j.koutei_jisseki_id IN (
                                     SELECT x.koutei_jisseki_id FROM T_KOUTEI_JISSEKI_LOT x
                                      WHERE x.lot_id = $1 AND x.yakuwari_kbn = 'TARGET' AND x.sakujo_flg = 0)
                                  OR j.koutei_jisseki_id IN (
                                     SELECT h.koutei_jisseki_id FROM T_LOT_HENKAN_SHUTSURYOKU o
                                       JOIN T_LOT_HENKAN h ON h.lot_henkan_id = o.lot_henkan_id
                                      WHERE o.lot_id = $1 AND o.sakujo_flg = 0 AND h.sakujo_flg = 0
                                        AND h.joutai_kbn = 'CONFIRMED' AND h.koutei_jisseki_id IS NOT NULL))
                              ORDER BY j.kanryou_nichiji DESC, j.koutei_jisseki_id DESC""", [lot["lot_id"]])
    out = []
    for r in rows:
        si = await step_info(db, r["bop_shiyou_kasho_id"], r["koutei_group_step_id"])
        outs = await db.query("""SELECT DISTINCT l.genpinhyo_no FROM T_LOT_HENKAN h
                                   JOIN T_LOT_HENKAN_SHUTSURYOKU o ON o.lot_henkan_id = h.lot_henkan_id AND o.sakujo_flg = 0
                                   JOIN T_LOT l ON l.lot_id = o.lot_id
                                  WHERE h.koutei_jisseki_id = $1 AND h.joutai_kbn = 'CONFIRMED' AND h.sakujo_flg = 0
                                    AND h.torikeshi_taishou_lot_henkan_id IS NULL AND l.lot_id <> $2
                                  ORDER BY l.genpinhyo_no""", [r["koutei_jisseki_id"], r["lot_id"]])
        out.append({"koutei_jisseki_id": r["koutei_jisseki_id"], "koutei_jisseki_no": r["koutei_jisseki_no"],
                    "moto_genpinhyo_no": r["moto_genpinhyo_no"], "step_no": si["step_no"], "koutei_mei": si["koutei_mei"],
                    "koutei_group_mei": si["koutei_group_mei"], "kanryou_nichiji": r["kanryou_nichiji"],
                    "ryouhin_suu": norm(r["ryouhin_suu"]) if r["ryouhin_suu"] is not None else None,
                    "furyou_suu": norm(r["furyou_suu"]) if r["furyou_suu"] is not None else None,
                    "sanshutsu": [x["genpinhyo_no"] for x in outs]})
    return out


# ---------------------------------------------------------------------------
# 画面の「候補」（デモ用。スキャンの代わりに選ぶ）
# ---------------------------------------------------------------------------
async def kensa_kouho(db: Database, kyoten_cd: str | None = None, limit: int = 40) -> list[dict]:
    """検査規格（承認済の版）のある品目のロット（仕掛中・在庫、数量あり）。所在拠点で絞れる。

    戻り値: [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','shozai_kyoten_cd','hinshitsu_joutai_kbn'}]
    """
    sql = LOT_SELECT + """ AND l.genzai_suuryou > 0 AND l.butsuri_joutai_kbn IN ('WIP','STOCK')
        AND EXISTS (SELECT 1 FROM M_KENSA_KIKAKU s WHERE s.hinmoku_id = l.hinmoku_id AND s.joutai_kbn = 'APPROVED'
                       AND s.sakujo_flg = 0)"""
    params: list = []
    if kyoten_cd:
        params.append(kyoten_cd)
        sql += f" AND k.kyoten_cd = ${len(params)}"
    rows = await db.query(sql + f" ORDER BY l.genpinhyo_no DESC LIMIT {int(limit)}", params)
    return [{"genpinhyo_no": r["genpinhyo_no"], "itm_cd": r["itm_cd"], "sub1": r["sub1"], "hinmoku_mei": r["hinmoku_mei"],
             "suuryou": r["genzai_suuryou"], "tani": r["tani"], "shozai_kyoten_cd": r["shozai_kyoten_cd"],
             "hinshitsu_joutai_kbn": r["hinshitsu_joutai_kbn"]} for r in rows]


async def torikeshi_kouho(db: Database, kyoten_cd: str | None = None, limit: int = 30) -> list[dict]:
    """最近の完了（取り消しを頼まれそうなもの）の対象ロット。実施拠点で絞れる。新しい順。

    戻り値: [{'genpinhyo_no','koutei_jisseki_no','koutei_mei','kanryou_nichiji'}]
    """
    sql = """SELECT l.genpinhyo_no, j.koutei_jisseki_no, p.koutei_mei, j.kanryou_nichiji
               FROM T_KOUTEI_JISSEKI j JOIN T_LOT l ON l.lot_id = j.lot_id
               JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_step_id = j.koutei_group_step_id
               JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
               JOIN M_KYOTEN k ON k.kyoten_id = j.jisshi_kyoten_id
              WHERE j.joutai_kbn = 'DONE' AND j.sakujo_flg = 0"""
    params: list = []
    if kyoten_cd:
        params.append(kyoten_cd)
        sql += f" AND k.kyoten_cd = ${len(params)}"
    return await db.query(sql + f" ORDER BY j.kanryou_nichiji DESC, j.koutei_jisseki_id DESC LIMIT {int(limit)}", params)
