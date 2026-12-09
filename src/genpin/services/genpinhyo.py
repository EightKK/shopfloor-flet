"""現品票：採番・発行（仕掛開始）・再発行。"""
from __future__ import annotations

from genpin.db.base import D, Database, insert, one, utcnow
from ._common import (add_rireki, add_ukeharai, create_lot, first_step_id, first_usage, get_kyoten, get_lot,
                      lot_summary, saiban_genpinhyo, step_info, wariate)
from .errors import GyoumuError

SHORI_SAIBAN = "GENPINHYO.SAIBAN"
SHORI_HAKKOU = "GENPINHYO.HAKKOU"
SHORI_SAIHAKKOU = "GENPINHYO.SAIHAKKOU"


async def saiban(db: Database, user: str, kyoten_cd: str) -> dict:
    """拠点の採番範囲（M_SAIBAN_HANI）から現品票番号を1つ取る（番号だけ予約したいとき）。

    引数: user＝利用者コード、kyoten_cd＝拠点コード
    戻り値: {'genpinhyo_no': 'JP1-0004821803', 'saiban_hani_id': int}
    例外: SAIBAN_HANI_NASHI（使える範囲が無い）
    """
    async with db.transaction():
        k = await get_kyoten(db, kyoten_cd)
        no, hani = await saiban_genpinhyo(db, user, SHORI_SAIBAN, k["kyoten_id"], k["kyoten_cd"])
    return {"genpinhyo_no": no, "saiban_hani_id": hani}


async def hakkou(db: Database, user: str, *, seihin_bop_id: int, hinmoku_id: int, suuryou, kyoten_cd: str | None = None,
                 gaibu_shiji_no: str | None = None, genpinhyo_no: str | None = None, youto: str = "NORMAL",
                 seizou_shiji_no: str | None = None, kanban_id: int | None = None) -> dict:
    """現品票を発行して仕掛を始める（仕掛開始）。

    引数:
        seihin_bop_id … 製品BOP（版）。承認済であること。廃止の版は、その版で登録した未完了の製造指示を seizou_shiji_no に
                        指定したときだけ使える（登録済みの指示は登録したときの版で作り切る。DESIGN_NOTES 219）
        hinmoku_id    … 品目。最初のステップの品目割当（投入または産出）にあること（割当が無ければ不問）
        suuryou       … 数量（基準単位。Decimal か文字列）
        kyoten_cd     … 発行拠点。省略時は最初のステップの実施拠点
        gaibu_shiji_no… 外部指示番号（参照のみ。検証・集計に使わない）
        genpinhyo_no  … 事前印刷のラベル番号を使うとき（拠点の範囲内で未使用であること）
        youto         … 用途 NORMAL/SAMPLE/EVAL
        seizou_shiji_no … 製造指示（任意）。未完了で、製品BOP・品目・発行拠点が指示と同じで、着手分＋この数量が指示数量以下で
                          あること（着手分＝発行・引継ぎ）。ロットを指示に紐づけ、充当（発行）を記録し、指示の完了を見直す
                          （DESIGN_NOTES 162・164・187）
        kanban_id     … かんばん（任意。製造指示と同時には指定できない）。製品BOP（今日使う版）・品目・発行拠点・数量が設定どおりで、
                          同じトランザクションで数え直した補充待ちが 1 以上であること（DESIGN_NOTES 193）
    記録: T_LOT（仕掛中・未判定・最初のステップの待ち。製造指示）、T_GENPINHYO_HAKKOU_RIREKI（仕掛開始）、
          T_LOT_UKEHARAI（産出＋、発生元＝現品票発行）、T_LOT_KOUTEI_RIREKI（到着）、T_SEIZOU_SHIJI_JUUTOU（製造指示のとき）
    戻り値: {'lot': lot_summary, 'genpinhyo_no', 'koutei': {'step_no','koutei_mei','jisshi_kyoten_cd','jisshi_kyoten_mei'},
             'genpinhyo_hakkou_rireki_id', 'seizou_shiji_no', 'kanban_id'}
    例外: BOP_MI_SHOUNIN, BOP_HINMOKU_CHIGAI, SAIBAN_HANI_NASHI, GENPINHYO_NO_FUSEI,
          SEIZOU_SHIJI_JOUTAI, SEIZOU_SHIJI_FUICCHI, SEIZOU_SHIJI_CHOUKA（製造指示を指定したとき）、
          KANBAN_SHIJI_DOUJI, KANBAN_FUICCHI, KANBAN_HOJUU_NASHI, KANBAN_BOP_NASHI, KANBAN_HAKKOU_HINMOKU（かんばんを指定したとき）
    """
    from . import kanban, seizou_shiji   # 循環 import を避ける
    q = D(suuryou)
    if q <= 0:
        raise GyoumuError("SUURYOU_FUSEI", suuryou=suuryou)
    if seizou_shiji_no and kanban_id:
        raise GyoumuError("KANBAN_SHIJI_DOUJI")
    async with db.transaction():
        bop = await one(db, """SELECT b.*, i.itm_cd FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                                WHERE b.seihin_bop_id = $1 AND b.sakujo_flg = 0""", [seihin_bop_id])
        if not bop:
            raise GyoumuError("MASTER_NASHI", taishou="製品BOP", cd=seihin_bop_id)
        if bop["joutai_kbn"] != "APPROVED" and not (bop["joutai_kbn"] == "OBSOLETE" and seizou_shiji_no and await one(
                db, """SELECT 1 AS x FROM T_SEIZOU_SHIJI WHERE seizou_shiji_no = $1 AND seihin_bop_id = $2
                        AND sakujo_flg = 0""", [seizou_shiji_no, seihin_bop_id])):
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
        k = await get_kyoten(db, kyoten_cd) if kyoten_cd else await get_kyoten(db, kyoten_id=si["jisshi_kyoten_id"])
        shiji = None
        if seizou_shiji_no:
            shiji = await seizou_shiji.hakkou_kenshou(db, seizou_shiji_no, seihin_bop_id=seihin_bop_id, hinmoku_id=hinmoku_id,
                                                      kyoten_id=k["kyoten_id"], suuryou=q)
        if kanban_id:
            await kanban.hakkou_kenshou(db, kanban_id, seihin_bop_id=seihin_bop_id, hinmoku_id=hinmoku_id,
                                        kyoten_id=k["kyoten_id"], suuryou=q)
        now = utcnow()
        lot = await create_lot(db, user, SHORI_HAKKOU, houjin_id=bop["houjin_id"], hinmoku_id=hinmoku_id, suuryou=q,
                               tani=item["kijun_tani"], kyoten=k, hakkou_kbn="START", butsuri="WIP",
                               seihin_bop_id=seihin_bop_id, usage_id=usage, step_id=step, koutei_joutai="WAIT",
                               gaibu_shiji_no=gaibu_shiji_no, youto=youto, genpinhyo_no=genpinhyo_no,
                               seizou_shiji_id=shiji["seizou_shiji_id"] if shiji else None, now=now)
        await add_ukeharai(db, user, SHORI_HAKKOU, lot_id=lot["lot_id"], houjin_id=bop["houjin_id"],
                           hinmoku_id=hinmoku_id, kyoten_id=k["kyoten_id"], kbn="OUTPUT", suuryou=q,
                           src_kbn="HAKKOU", src_id=lot["genpinhyo_hakkou_rireki_id"], now=now)
        await add_rireki(db, user, SHORI_HAKKOU, lot=lot, usage_id=usage, step_id=step, jishou="ARRIVE",
                         kyoten_id=k["kyoten_id"], now=now)
        if shiji:
            await seizou_shiji.juutou(db, user, SHORI_HAKKOU, shiji=shiji, lot=lot, kbn="HAKKOU", suuryou=q, now=now)
            await seizou_shiji.joutai_minaoshi(db, user, seizou_shiji_ids=[shiji["seizou_shiji_id"]])
    return {"lot": lot_summary(lot), "genpinhyo_no": lot["genpinhyo_no"], "seizou_shiji_no": seizou_shiji_no or None,
            "kanban_id": int(kanban_id) if kanban_id else None,
            "genpinhyo_hakkou_rireki_id": lot["genpinhyo_hakkou_rireki_id"],
            "koutei": {"step_no": si["step_no"], "koutei_mei": si["koutei_mei"],
                       "jisshi_kyoten_cd": si["jisshi_kyoten_cd"], "jisshi_kyoten_mei": si["jisshi_kyoten_mei"]}}


async def saihakkou(db: Database, user: str, genpinhyo_no: str, kyoten_cd: str) -> dict:
    """現品票を再発行する（番号は変えない。発行履歴に再発行の行を足すだけ）。

    戻り値: {'genpinhyo_no', 'genpinhyo_hakkou_rireki_id', 'hakkou_kaisuu'（この番号の発行回数）}
    """
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        k = await get_kyoten(db, kyoten_cd)
        rid = await insert(db, "T_GENPINHYO_HAKKOU_RIREKI", {
            "houjin_id": lot["shoyuu_houjin_id"], "lot_id": lot["lot_id"], "genpinhyo_no": lot["genpinhyo_no"],
            "hakkou_kbn": "REISSUE", "saiban_hani_id": None, "kyoten_id": k["kyoten_id"],
            "hakkou_nichiji": utcnow()}, user, SHORI_SAIHAKKOU)
        n = await one(db, "SELECT count(*) AS n FROM T_GENPINHYO_HAKKOU_RIREKI WHERE genpinhyo_no = $1 AND sakujo_flg = 0",
                      [lot["genpinhyo_no"]])
    return {"genpinhyo_no": lot["genpinhyo_no"], "genpinhyo_hakkou_rireki_id": rid, "hakkou_kaisuu": n["n"]}


async def hakkou_rireki(db: Database, genpinhyo_no: str) -> list[dict]:
    """現品票の発行履歴（古い順）。

    戻り値: [{'genpinhyo_hakkou_rireki_id','hakkou_kbn','hakkou_nichiji','kyoten_cd','tourokusha'}]
    """
    return await db.query("""SELECT r.genpinhyo_hakkou_rireki_id, r.hakkou_kbn, r.hakkou_nichiji, k.kyoten_cd, r.tourokusha
                               FROM T_GENPINHYO_HAKKOU_RIREKI r JOIN M_KYOTEN k ON k.kyoten_id = r.kyoten_id
                              WHERE r.genpinhyo_no = $1 AND r.sakujo_flg = 0
                              ORDER BY r.hakkou_nichiji, r.genpinhyo_hakkou_rireki_id""", [genpinhyo_no])


async def lot_shousai(db: Database, genpinhyo_no: str) -> dict:
    """ロット（現品票）の要約を返す（画面の「ロット詳細」の見出し用）。戻り値: lot_summary＋品目区分（hinmoku_kbn）・BOP・
    現在ステップ"""
    lot = await get_lot(db, genpinhyo_no)
    res = lot_summary(lot)
    res.update({"seihin_bop_id": lot["seihin_bop_id"], "gaibu_shiji_no": lot["gaibu_shiji_no"],
                "hinmoku_kbn": lot.get("hinmoku_kbn"),
                "seizou_shiji_no": lot["seizou_shiji_no"],
                "genzai_bop_shiyou_kasho_id": lot["genzai_bop_shiyou_kasho_id"],
                "genzai_koutei_group_step_id": lot["genzai_koutei_group_step_id"],
                "modorisaki_koutei_group_step_id": lot["modorisaki_koutei_group_step_id"],
                "fukkisaki_koutei_group_step_id": lot["fukkisaki_koutei_group_step_id"]})
    if lot["genzai_bop_shiyou_kasho_id"] and lot["genzai_koutei_group_step_id"]:
        si = await step_info(db, lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])
        res["koutei"] = {"step_no": si["step_no"], "koutei_mei": si["koutei_mei"], "koutei_group_mei": si["koutei_group_mei"],
                         "jisshi_kyoten_cd": si["jisshi_kyoten_cd"]}
    return res
