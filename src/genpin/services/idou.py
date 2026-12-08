"""移動・出荷・受入。

- 法人内の拠点間移動・外注先への無償支給（出発・到着）＝ T_IDOU_DENPYOU（受払は作らない。ロットはそのまま）
  出発でロットを輸送中・所在＝移動先拠点にし、到着で仕掛中（工程が残っていれば）か在庫に戻す。ロットは全量で動く。
- 出荷＝ T_SHUKKA／T_SHUKKA_MEISAI＋受払（出荷−）。出荷先は顧客／グループ法人／外注先（有償支給）。
- 受入＝ T_UKEIRE＋新しいロット＋受払（受入＋）。法人間・有償支給の戻りは T_LOT_TAIOU で出荷側ロットとつなぐ。
  法人間の品目はグループ共通品目（M_HINMOKU_TAIOU）で対応させる。
"""
from __future__ import annotations

from decimal import Decimal

from genpin.db.base import D, Database, insert, norm, one, update, utcnow
from genpin.schema.codes import label
from ._common import (add_rireki, add_ukeharai, buzai_shiyou_chuu, create_lot, first_step_id, first_usage, get_houjin, get_kyoten,
                      get_lot, hikitsugi, hizuke_ni, int_array, kigen_gire, kigen_keisan, kyoten_kyou, lot_summary, next_doc_no,
                      shukka_kensa_mi, step_info)
from .errors import GyoumuError
from . import _hikiate as H
from . import _torikeshi as T
from . import genka
from . import seizou_shiji

S_SHUPPATSU = "IDOU.SHUPPATSU"
S_TOUCHAKU = "IDOU.TOUCHAKU"
S_SHUKKA = "IDOU.SHUKKA"
S_UKEIRE = "IDOU.UKEIRE"


async def _basho(db, kyoten_id, basho_cd):
    if not basho_cd:
        return None
    r = await one(db, "SELECT hokan_basho_id FROM M_HOKAN_BASHO WHERE kyoten_id = $1 AND hokan_basho_cd = $2 "
                      "AND sakujo_flg = 0", [kyoten_id, basho_cd])
    if not r:
        raise GyoumuError("MASTER_NASHI", taishou="場所", cd=basho_cd)
    return r["hokan_basho_id"]


async def idou_shuppatsu(db: Database, user: str, genpinhyo_no: str, idou_saki_kyoten_cd: str, *,
                         bin_no: str | None = None, idou_saki_hokan_basho_cd: str | None = None) -> dict:
    """移動の出発（法人内の拠点間移動、外注先への無償支給、外注先からの戻り）。

    条件: 移動先拠点の管理元法人＝ロットの所有法人（違えば出荷と受入で登録する）。ロットは仕掛中か在庫で、着手中でない。
          受注の引当（引当中・出荷準備中）が1つでもあれば動かさない（移動はロット全量で動く。HIKIATE_ZUMI_IDOU）。
    記録: T_IDOU_DENPYOU（輸送中、出発日時、出発前の物理状態・場所＝出発の取消で戻す値。DESIGN_NOTES 225）。
          T_LOT は物理状態＝輸送中、所在拠点＝移動先、所在場所＝移動先場所。
    戻り値: {'idou_denpyou_no','idou_denpyou_id','kubun': 'HOUJINNAI'|'GAICHUU_SHIKYUU'|'GAICHUU_MODORI','lot': lot_summary}
    例外: HOUJIN_CHIGAI_IDOU, IDOU_SAKI_ONAJI, LOT_SHIYOU_FUKA, HIKIATE_ZUMI_IDOU
    """
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        await haibun_zumi_check(db, lot)
        await H.check_nashi(db, lot, idou=True)
        saki = await get_kyoten(db, idou_saki_kyoten_cd)
        moto = await get_kyoten(db, kyoten_id=lot["shozai_kyoten_id"])
        if saki["houjin_id"] != lot["shoyuu_houjin_id"]:
            raise GyoumuError("HOUJIN_CHIGAI_IDOU")
        if saki["kyoten_id"] == moto["kyoten_id"]:
            raise GyoumuError("IDOU_SAKI_ONAJI")
        if lot["butsuri_joutai_kbn"] not in ("WIP", "STOCK") or lot["koutei_joutai_kbn"] == "RUN" or \
                D(lot["genzai_suuryou"]) <= 0:
            j = "着手中" if lot["koutei_joutai_kbn"] == "RUN" else label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"])
            raise GyoumuError("LOT_SHIYOU_FUKA", joutai=j)
        if e := buzai_shiyou_chuu(lot):
            raise e
        basho = await _basho(db, saki["kyoten_id"], idou_saki_hokan_basho_cd)
        now = utcnow()
        no = await next_doc_no(db, "T_IDOU_DENPYOU", "idou_denpyou_no", "MV", moto, now)
        did = await insert(db, "T_IDOU_DENPYOU", {
            "houjin_id": lot["shoyuu_houjin_id"], "idou_denpyou_no": no, "lot_id": lot["lot_id"],
            "idou_moto_kyoten_id": moto["kyoten_id"], "idou_saki_kyoten_id": saki["kyoten_id"],
            "idou_saki_hokan_basho_id": basho, "bin_no": bin_no, "shuppatsu_nichiji": now, "joutai_kbn": "TRANSIT",
            "mae_butsuri_joutai_kbn": lot["butsuri_joutai_kbn"], "mae_hokan_basho_id": lot["shozai_hokan_basho_id"]},
            user, S_SHUPPATSU)
        await update(db, "T_LOT", lot["lot_id"], {"butsuri_joutai_kbn": "TRANSIT", "shozai_kyoten_id": saki["kyoten_id"],
                                                  "shozai_hokan_basho_id": basho}, user, S_SHUPPATSU)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[lot["lot_id"]])
        lot = await get_lot(db, lot_id=lot["lot_id"])
    kubun = "GAICHUU_SHIKYUU" if saki["kyoten_kbn"] == "SUBCON" else (
        "GAICHUU_MODORI" if moto["kyoten_kbn"] == "SUBCON" else "HOUJINNAI")
    return {"idou_denpyou_no": no, "idou_denpyou_id": did, "kubun": kubun, "lot": lot_summary(lot)}


async def idou_touchaku(db: Database, user: str, idou_denpyou_no: str, *, hokan_basho_cd: str | None = None) -> dict:
    """移動の到着。ロットを仕掛中（工程が残っていれば）か在庫に戻し、工程遷移履歴に到着を追記する。

    戻り値: {'idou_denpyou_no','lot': lot_summary}
    例外: IDOU_JOUTAI（輸送中でない）
    """
    async with db.transaction():
        d = await one(db, "SELECT * FROM T_IDOU_DENPYOU WHERE idou_denpyou_no = $1 AND sakujo_flg = 0", [idou_denpyou_no])
        if not d:
            raise GyoumuError("MASTER_NASHI", taishou="移動伝票", cd=idou_denpyou_no)
        if d["joutai_kbn"] != "TRANSIT":
            raise GyoumuError("IDOU_JOUTAI", idou_denpyou_no=idou_denpyou_no,
                              joutai=label("T_IDOU_DENPYOU.JOUTAI_KBN", d["joutai_kbn"]))
        lot = await get_lot(db, lot_id=d["lot_id"])
        basho = await _basho(db, d["idou_saki_kyoten_id"], hokan_basho_cd) or d["idou_saki_hokan_basho_id"]
        now = utcnow()
        butsuri = "WIP" if lot["genzai_koutei_group_step_id"] and lot["koutei_joutai_kbn"] in ("WAIT", "RUN") else "STOCK"
        await update(db, "T_IDOU_DENPYOU", d["idou_denpyou_id"], {"joutai_kbn": "ARRIVED", "touchaku_nichiji": now},
                     user, S_TOUCHAKU)
        await update(db, "T_LOT", lot["lot_id"], {"butsuri_joutai_kbn": butsuri, "shozai_hokan_basho_id": basho},
                     user, S_TOUCHAKU)
        if lot["genzai_koutei_group_step_id"]:
            await add_rireki(db, user, S_TOUCHAKU, lot=lot, usage_id=lot["genzai_bop_shiyou_kasho_id"],
                             step_id=lot["genzai_koutei_group_step_id"], jishou="ARRIVE",
                             kyoten_id=d["idou_saki_kyoten_id"], now=now)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[lot["lot_id"]])
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"idou_denpyou_no": idou_denpyou_no, "lot": lot_summary(lot)}


async def gaichuu_shikyuu(db: Database, user: str, genpinhyo_no: str, gaichuusaki_kyoten_cd: str, **kw) -> dict:
    """外注先への無償支給の出発（idou_shuppatsu の別名。移動先は拠点区分＝外注先であること）。"""
    k = await get_kyoten(db, gaichuusaki_kyoten_cd)
    if k["kyoten_kbn"] != "SUBCON":
        raise GyoumuError("MASTER_NASHI", taishou="外注先拠点", cd=gaichuusaki_kyoten_cd)
    return await idou_shuppatsu(db, user, genpinhyo_no, gaichuusaki_kyoten_cd, **kw)


async def shukka(db: Database, user: str, *, kyoten_cd: str, shukkasaki_kbn: str, meisai: list[dict],
                 torihikisaki_cd: str | None = None, aite_houjin_cd: str | None = None,
                 gaibu_denpyou_no: str | None = None) -> dict:
    """出荷（顧客／グループ法人／外注先＝有償支給）。

    引数: meisai＝[{'genpinhyo_no': .., 'suuryou': ..（省略時は全量）}]
          shukkasaki_kbn＝CUSTOMER（torihikisaki_cd 必須）/ GROUP（aite_houjin_cd 必須）/ SUBCON（torihikisaki_cd 必須）
    条件: 各ロットが出荷拠点にあり、仕掛中か在庫、保留中・不合格・着手中でない。数量はロットの現在数量以下で、
          受注の引当中を割らない（数量 ≤ ロットの数量 − 引当中。超えれば HIKIATE_ZUMI。受注の出荷は受注の出荷準備から）。
          使用期限が切れていない（KIGEN_GIRE）。顧客向けは在庫のロットだけで（KOKYAKU_SHUKKA_ZAIKO_NOMI）、出荷前検査が要る品目は
          品質が合格・条件付き（SHUKKA_KENSA_MI。DESIGN_NOTES 175・176）。
    記録: T_SHUKKA（出荷済）、T_SHUKKA_MEISAI、T_LOT_UKEHARAI（出荷−、発生元＝出荷）。
          ロットの数量を減らし、0 になれば物理状態＝出荷済。現在ステップが法人間移動のステップなら工程遷移履歴に完了を追記。
    戻り値: {'shukka_no','shukka_id','meisai': [{'shukka_meisai_id','genpinhyo_no','suuryou'}]}
    例外: SHUKKA_SAKI_FUMEI, SHUKKA_SUURYOU_CHOUKA, HORYUU_LOT_SOUSA_FUKA, FUGOUKAKU, LOT_SHIYOU_FUKA, SHOZAI_CHIGAI,
          HIKIATE_ZUMI, KIGEN_GIRE, SHUKKA_KENSA_MI, KOKYAKU_SHUKKA_ZAIKO_NOMI, REWORK_CHUU（リワーク中。DESIGN_NOTES 206）
    """
    async with db.transaction():
        k = await get_kyoten(db, kyoten_cd)
        tori_id, aite_id = await _shukkasaki(db, k, shukkasaki_kbn, torihikisaki_cd, aite_houjin_cd)
        now = utcnow()
        no = await next_doc_no(db, "T_SHUKKA", "shukka_no", "SH", k, now)
        sid = await insert(db, "T_SHUKKA", {"houjin_id": k["houjin_id"], "shukka_no": no, "shukkasaki_kbn": shukkasaki_kbn,
                                            "kyoten_id": k["kyoten_id"], "torihikisaki_id": tori_id,
                                            "aite_houjin_id": aite_id, "gaibu_denpyou_no": gaibu_denpyou_no,
                                            "shukka_nichiji": now, "joutai_kbn": "SHIPPED"}, user, S_SHUKKA)
        out = []
        for m in meisai:
            lot = await get_lot(db, m["genpinhyo_no"])
            await haibun_zumi_check(db, lot)
            genzai = D(lot["genzai_suuryou"])
            q = D(m.get("suuryou")) if m.get("suuryou") is not None else genzai
            await H.check_aki(db, lot, q)
            mid = await insert(db, "T_SHUKKA_MEISAI", {"shukka_id": sid, "lot_id": lot["lot_id"], "suuryou": q},
                               user, S_SHUKKA)
            await ship_lot(db, user, S_SHUKKA, k, sid, lot, q, now, shukkasaki_kbn=shukkasaki_kbn, meisai_id=mid)
            out.append({"shukka_meisai_id": mid, "genpinhyo_no": lot["genpinhyo_no"], "suuryou": q})
    return {"shukka_no": no, "shukka_id": sid, "meisai": out}


async def _shukkasaki(db: Database, k: dict, shukkasaki_kbn: str, torihikisaki_cd: str | None,
                      aite_houjin_cd: str | None) -> tuple[int | None, int | None]:
    """出荷先の取引先 ID・相手法人 ID（CUSTOMER・SUBCON は取引先、GROUP は相手法人）。"""
    tori_id, aite_id = None, None
    if shukkasaki_kbn == "GROUP":
        if not aite_houjin_cd:
            raise GyoumuError("SHUKKA_SAKI_FUMEI", shukkasaki_kbn="相手法人")
        aite = await get_houjin(db, aite_houjin_cd)
        aite_id = aite["houjin_id"]
        t = await one(db, "SELECT torihikisaki_id FROM M_TORIHIKISAKI WHERE houjin_id = $1 AND aite_houjin_id = $2 "
                          "AND sakujo_flg = 0 LIMIT 1", [k["houjin_id"], aite_id])
        tori_id = t["torihikisaki_id"] if t else None
    elif shukkasaki_kbn in ("CUSTOMER", "SUBCON"):
        if not torihikisaki_cd:
            raise GyoumuError("SHUKKA_SAKI_FUMEI", shukkasaki_kbn="取引先")
        t = await one(db, "SELECT torihikisaki_id FROM M_TORIHIKISAKI WHERE houjin_id = $1 AND torihikisaki_cd = $2 "
                          "AND sakujo_flg = 0", [k["houjin_id"], torihikisaki_cd])
        if not t:
            raise GyoumuError("MASTER_NASHI", taishou="取引先", cd=torihikisaki_cd)
        tori_id = t["torihikisaki_id"]
    else:
        raise GyoumuError("SHUKKA_SAKI_FUMEI", shukkasaki_kbn=shukkasaki_kbn)
    return tori_id, aite_id


async def haibun_zumi_check(db: Database, lot: dict, shukka_id: int | None = None) -> None:
    """ロットが準備中の出荷（配分済み）に入っていれば HAIBUN_ZUMI（その出荷自身＝shukka_id は除く）。"""
    r = await one(db, """SELECT s.shukka_no FROM T_SHUKKA_MEISAI m JOIN T_SHUKKA s ON s.shukka_id = m.shukka_id
                          WHERE m.lot_id = $1 AND m.sakujo_flg = 0 AND s.joutai_kbn = 'PREP' AND s.sakujo_flg = 0
                            AND ($2::bigint IS NULL OR s.shukka_id <> $2) LIMIT 1""", [lot["lot_id"], shukka_id])
    if r:
        raise GyoumuError("HAIBUN_ZUMI", genpinhyo_no=lot["genpinhyo_no"], shukka_no=r["shukka_no"])


def shukka_kenshou(lot: dict, shukkasaki_kbn: str | None, kyou: str | None = None) -> list[GyoumuError]:
    """出荷の品質・期限の門（DESIGN_NOTES 172・175・176）。止める理由の list（空なら出せる）。
    - リワーク中（戻り先・復帰先がある）のロットは出荷先によらず出さない（REWORK_CHUU。DESIGN_NOTES 206）
    - 使用期限切れ（拠点の今日 > 期限）は出荷先によらず出さない（KIGEN_GIRE）
    - 顧客向け（CUSTOMER）は、出荷前検査が要る品目で品質が合格・条件付きでないロット（SHUKKA_KENSA_MI）と、
      在庫でない（仕掛中など工程の途中の）ロット（KOKYAKU_SHUKKA_ZAIKO_NOMI）を出さない
    保留・不合格・状態の検証は呼び出し側（今までどおり）。lot は LOT_SELECT の行。"""
    errs: list[GyoumuError] = []
    if lot["modorisaki_koutei_group_step_id"] or lot["fukkisaki_koutei_group_step_id"]:   # DESIGN_NOTES 206
        errs.append(GyoumuError("REWORK_CHUU", genpinhyo_no=lot["genpinhyo_no"], sousa="出荷"))
    if e := kigen_gire(lot, kyou):
        errs.append(e)
    if shukkasaki_kbn == "CUSTOMER":
        if shukka_kensa_mi(lot):
            errs.append(GyoumuError("SHUKKA_KENSA_MI", genpinhyo_no=lot["genpinhyo_no"],
                                    hinshitsu=label("HINSHITSU_JOUTAI_KBN", lot["hinshitsu_joutai_kbn"])))
        if lot["butsuri_joutai_kbn"] == "WIP":
            errs.append(GyoumuError("KOKYAKU_SHUKKA_ZAIKO_NOMI", genpinhyo_no=lot["genpinhyo_no"],
                                    joutai=label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"])))
    return errs


async def ship_lot(db: Database, user: str, shori: str, k: dict, sid: int, lot: dict, q, now, *,
                   shukkasaki_kbn: str | None = None, meisai_id: int | None = None) -> None:
    """1ロットの出荷（検証、受払の出荷−、ロットの数量・状態、法人間移動のステップの完了）。明細は呼び出し側。
    shukkasaki_kbn＝出荷先区分（省略時は出荷 sid から引く）。期限切れ・顧客向けの出荷前検査・顧客へは在庫だけの門（shukka_kenshou）を
    ここで最後に確かめる。meisai_id＝出荷明細（渡せば出荷前の物理状態・工程状態を明細に残す。出荷の取消で戻す。DESIGN_NOTES 223）。"""
    if lot["shozai_kyoten_id"] != k["kyoten_id"]:
        raise GyoumuError("SHOZAI_CHIGAI", kyoten_mei=lot["shozai_kyoten_mei"])
    if lot["horyuu_flg"]:
        raise GyoumuError("HORYUU_LOT_SOUSA_FUKA")
    if lot["hinshitsu_joutai_kbn"] == "FAIL":
        raise GyoumuError("FUGOUKAKU")
    if lot["butsuri_joutai_kbn"] not in ("WIP", "STOCK") or lot["koutei_joutai_kbn"] == "RUN":
        raise GyoumuError("LOT_SHIYOU_FUKA", joutai=label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"]))
    if e := buzai_shiyou_chuu(lot):
        raise e
    if shukkasaki_kbn is None:
        s = await one(db, "SELECT shukkasaki_kbn FROM T_SHUKKA WHERE shukka_id = $1", [sid])
        shukkasaki_kbn = s["shukkasaki_kbn"] if s else None
    if errs := shukka_kenshou(lot, shukkasaki_kbn, kyoten_kyou(k.get("timezone"), now)):
        raise errs[0]
    genzai = D(lot["genzai_suuryou"])
    q = D(q)
    if q <= 0 or q > genzai:
        raise GyoumuError("SHUKKA_SUURYOU_CHOUKA", suuryou=q, genzai=genzai)
    if meisai_id:
        await update(db, "T_SHUKKA_MEISAI", meisai_id, {"mae_butsuri_joutai_kbn": lot["butsuri_joutai_kbn"],
                                                        "mae_koutei_joutai_kbn": lot["koutei_joutai_kbn"]}, user, shori)
    await add_ukeharai(db, user, shori, lot_id=lot["lot_id"], houjin_id=lot["shoyuu_houjin_id"],
                       hinmoku_id=lot["hinmoku_id"], kyoten_id=k["kyoten_id"], kbn="SHIP", suuryou=-q,
                       src_kbn="SHUKKA", src_id=sid, now=now)
    vals = {"genzai_suuryou": genzai - q}
    if genzai - q == 0:
        vals["butsuri_joutai_kbn"] = "SHIPPED"
    if lot["genzai_koutei_group_step_id"]:
        si = await step_info(db, lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])
        if si["step_shubetsu_kbn"] == "INTERCO" and genzai - q == 0:
            vals["koutei_joutai_kbn"] = "DONE"
            await add_rireki(db, user, shori, lot=lot, usage_id=si["bop_shiyou_kasho_id"],
                             step_id=si["koutei_group_step_id"], jishou="COMPLETE", kyoten_id=k["kyoten_id"], now=now)
    await update(db, "T_LOT", lot["lot_id"], vals, user, shori)
    await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[lot["lot_id"]])   # 製造指示の完了（DESIGN_NOTES 164）


async def _taiou_hinmoku(db: Database, moto_hinmoku_id: int, saki_houjin_id: int) -> tuple[dict, Decimal]:
    """出荷側の品目 → 受入法人の品目（グループ共通品目で対応）。戻り値: (受入側品目の行, 数量の換算倍率)"""
    r = await one(db, """SELECT x2.hinmoku_id, x1.kansan_keisuu AS k1, x2.kansan_keisuu AS k2
                           FROM M_HINMOKU_TAIOU x1
                           JOIN M_HINMOKU_TAIOU x2 ON x2.kyoutsuu_hinmoku_id = x1.kyoutsuu_hinmoku_id AND x2.sakujo_flg = 0
                           JOIN M_HINMOKU i2 ON i2.hinmoku_id = x2.hinmoku_id AND i2.houjin_id = $2 AND i2.sakujo_flg = 0
                          WHERE x1.hinmoku_id = $1 AND x1.sakujo_flg = 0 LIMIT 1""", [moto_hinmoku_id, saki_houjin_id])
    if not r:
        i = await one(db, "SELECT itm_cd FROM M_HINMOKU WHERE hinmoku_id = $1", [moto_hinmoku_id])
        raise GyoumuError("HINMOKU_TAIOU_NASHI", itm_cd=i["itm_cd"] if i else moto_hinmoku_id)
    item = await one(db, "SELECT * FROM M_HINMOKU WHERE hinmoku_id = $1", [r["hinmoku_id"]])
    return item, D(r["k1"]) / D(r["k2"])


async def ukeire(db: Database, user: str, *, kyoten_cd: str, ukeiremoto_kbn: str, suuryou=None,
                 hinmoku_id: int | None = None, shukka_meisai_id: int | None = None, torihikisaki_cd: str | None = None,
                 gaibu_denpyou_no: str | None = None, shiiresaki_lot_no: str | None = None,
                 seihin_bop_id: int | None = None, genpinhyo_no: str | None = None, hinshitsu: str | None = None,
                 hokan_basho_cd: str | None = None, tanka=None, seizou_bi: str | None = None,
                 shiyou_kigen_bi: str | None = None) -> dict:
    """受入（受入法人で新しいロットを作る）。

    引数:
        ukeiremoto_kbn … SUPPLIER（仕入先。hinmoku_id・suuryou・torihikisaki_cd 必須）
                         GROUP（グループ法人。shukka_meisai_id 必須。品目はグループ共通品目で対応、数量は換算係数で換算）
                         SUBCON（外注先＝有償支給の戻り。shukka_meisai_id・hinmoku_id・suuryou 必須）
        seihin_bop_id  … 受入ロットを受入法人の製品BOPの仕掛として始めるとき（最初のステップの待ち）。省略時は在庫
        genpinhyo_no   … 事前印刷のラベル番号（拠点の範囲内）
        hinshitsu      … 品質状態（省略時：GROUP は出荷側ロットを引き継ぎ、ほかは PASS）
        tanka          … 受入単価（受入の単位＝品目の基準単位あたり・受入法人の機能通貨）。省略（None・空）時は受入元の取引先の
                         仕入単価マスタ（受入の日に有効なもの）、それも無ければ NULL（DESIGN_NOTES 98）
        seizou_bi・shiyou_kigen_bi … 製造日・使用期限（'YYYY-MM-DD'。SUPPLIER・SUBCON だけ。省略時は 製造日＝受入拠点の今日、
                         期限＝製造日＋品目の有効日数）。GROUP は出荷側ロットの製造日・期限を引き継ぐ（品目コードが変わっても。
                         渡しても使わない）。DESIGN_NOTES 170
    記録: T_UKEIRE（受入単価を含む）、新しい T_LOT と発行履歴（受入時発行）、T_LOT_UKEHARAI（受入＋、発生元＝受入）。
          GROUP・SUBCON は T_LOT_TAIOU（法人間／有償支給。出荷明細と受入の両側を持つ）で系譜をつなぐ。
    戻り値: {'ukeire_no','ukeire_id','ukeire_tanka': Decimal|None,'lot': lot_summary,'lot_taiou_id': int|None,
             'shukka_lot_genpinhyo_no': str|None}
    例外: UKEIRE_MOTO_FUSEI, UKEIRE_ZUMI, HINMOKU_TAIOU_NASHI, TANKA_FUSEI, SEIZOU_HIZUKE_FUSEI（日付の形）,
          KIGEN_FUSEI（期限が製造日より前）
    """
    tanka_in = genka.tanka_ni(tanka)
    seizou_in, kigen_in = hizuke_ni(seizou_bi), hizuke_ni(shiyou_kigen_bi)
    async with db.transaction():
        k = await get_kyoten(db, kyoten_cd)
        tori_id, aite_id, sm, moto_lot = None, None, None, None
        if ukeiremoto_kbn in ("GROUP", "SUBCON"):
            if not shukka_meisai_id:
                raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu="出荷明細を指定してください")
            sm = await one(db, """SELECT m.*, s.houjin_id AS shukka_houjin_id, s.aite_houjin_id, s.shukkasaki_kbn,
                                         s.joutai_kbn AS shukka_joutai_kbn, s.shukka_no, s.torihikisaki_id AS s_tori
                                    FROM T_SHUKKA_MEISAI m JOIN T_SHUKKA s ON s.shukka_id = m.shukka_id
                                   WHERE m.shukka_meisai_id = $1 AND m.sakujo_flg = 0""", [shukka_meisai_id])
            if not sm or sm["shukka_joutai_kbn"] != "SHIPPED":
                raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu="出荷済の出荷明細ではありません")
            done = await one(db, "SELECT u.ukeire_no FROM T_LOT_TAIOU t JOIN T_UKEIRE u ON u.ukeire_id = t.ukeire_id "
                                 "WHERE t.shukka_meisai_id = $1 AND t.sakujo_flg = 0", [shukka_meisai_id])
            if done:
                raise GyoumuError("UKEIRE_ZUMI", ukeire_no=done["ukeire_no"])
            moto_lot = await get_lot(db, lot_id=sm["lot_id"])
            if ukeiremoto_kbn == "GROUP":
                if sm["shukkasaki_kbn"] != "GROUP" or sm["aite_houjin_id"] != k["houjin_id"]:
                    raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu="この法人あての出荷ではありません")
                aite_id = sm["shukka_houjin_id"]
                t = await one(db, "SELECT torihikisaki_id FROM M_TORIHIKISAKI WHERE houjin_id = $1 AND aite_houjin_id = $2 "
                                  "AND sakujo_flg = 0 LIMIT 1", [k["houjin_id"], aite_id])
                tori_id = t["torihikisaki_id"] if t else None
                if hinmoku_id is None:
                    item, bairitsu = await _taiou_hinmoku(db, moto_lot["hinmoku_id"], k["houjin_id"])
                    hinmoku_id = item["hinmoku_id"]
                    if suuryou is None:
                        suuryou = D(sm["suuryou"]) * bairitsu
                elif suuryou is None:
                    suuryou = D(sm["suuryou"])
            else:
                if sm["shukkasaki_kbn"] != "SUBCON" or sm["shukka_houjin_id"] != k["houjin_id"]:
                    raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu="自法人の外注先への有償支給の出荷ではありません")
                tori_id = sm["s_tori"]
                if hinmoku_id is None or suuryou is None:
                    raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu="品目と数量を指定してください")
        elif ukeiremoto_kbn == "SUPPLIER":
            if hinmoku_id is None or suuryou is None:
                raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu="品目と数量を指定してください")
            if torihikisaki_cd:
                t = await one(db, "SELECT torihikisaki_id FROM M_TORIHIKISAKI WHERE houjin_id = $1 AND torihikisaki_cd = $2 "
                                  "AND sakujo_flg = 0", [k["houjin_id"], torihikisaki_cd])
                if not t:
                    raise GyoumuError("MASTER_NASHI", taishou="取引先", cd=torihikisaki_cd)
                tori_id = t["torihikisaki_id"]
        else:
            raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu=f"受入元区分 {ukeiremoto_kbn}")
        item = await one(db, "SELECT * FROM M_HINMOKU WHERE hinmoku_id = $1 AND sakujo_flg = 0", [hinmoku_id])
        if not item or item["houjin_id"] != k["houjin_id"]:
            raise GyoumuError("MASTER_NASHI", taishou="受入法人の品目", cd=hinmoku_id)
        q = D(suuryou)
        if q <= 0:
            raise GyoumuError("SUURYOU_FUSEI", suuryou=suuryou)
        now = utcnow()
        if tanka_in is None:
            tanka_in = await genka.shokichi_by_id(db, torihikisaki_id=tori_id, hinmoku_id=hinmoku_id, tani=item["kijun_tani"],
                                                  hizuke=now, tz=k["timezone"])
        usage = step = None
        kj = None
        if seihin_bop_id:
            usage = await first_usage(db, seihin_bop_id)
            step = await first_step_id(db, usage)
            kj = "WAIT"
        basho = await _basho(db, k["kyoten_id"], hokan_basho_cd)
        hs = hinshitsu or (moto_lot["hinshitsu_joutai_kbn"] if (moto_lot and ukeiremoto_kbn == "GROUP") else "PASS")
        if ukeiremoto_kbn == "GROUP":   # 法人間は出荷側ロットの製造日・期限を引き継ぐ（DESIGN_NOTES 170）
            hiki = hikitsugi(moto_lot)
        else:
            sb = seizou_in or kyoten_kyou(k["timezone"], now)
            kg = kigen_in or kigen_keisan(sb, item.get("yuukou_nissuu"))
            if kg and kg < sb:
                raise GyoumuError("KIGEN_FUSEI", kigen=kg, seizou_bi=sb)
            hiki = {"seizou_bi": sb, "shiyou_kigen_bi": kg}
        lot = await create_lot(db, user, S_UKEIRE, houjin_id=k["houjin_id"], hinmoku_id=hinmoku_id, suuryou=q,
                               tani=item["kijun_tani"], kyoten=k, hakkou_kbn="RECEIPT",
                               butsuri="WIP" if seihin_bop_id else "STOCK", hinshitsu=hs, seihin_bop_id=seihin_bop_id,
                               usage_id=usage, step_id=step, koutei_joutai=kj, basho_id=basho,
                               shiiresaki_lot_no=shiiresaki_lot_no, genpinhyo_no=genpinhyo_no, **hiki, now=now)
        uno = await next_doc_no(db, "T_UKEIRE", "ukeire_no", "RC", k, now)
        uid = await insert(db, "T_UKEIRE", {"houjin_id": k["houjin_id"], "ukeire_no": uno, "ukeiremoto_kbn": ukeiremoto_kbn,
                                            "torihikisaki_id": tori_id, "aite_houjin_id": aite_id,
                                            "gaibu_denpyou_no": gaibu_denpyou_no, "lot_id": lot["lot_id"],
                                            "kyoten_id": k["kyoten_id"], "suuryou": q,
                                            "shiiresaki_lot_no": shiiresaki_lot_no, "ukeire_nichiji": now,
                                            "ukeire_tanka": tanka_in},
                           user, S_UKEIRE)
        await add_ukeharai(db, user, S_UKEIRE, lot_id=lot["lot_id"], houjin_id=k["houjin_id"], hinmoku_id=hinmoku_id,
                           kyoten_id=k["kyoten_id"], kbn="RECEIPT", suuryou=q, src_kbn="UKEIRE", src_id=uid, now=now)
        if seihin_bop_id:
            await add_rireki(db, user, S_UKEIRE, lot=lot, usage_id=usage, step_id=step, jishou="ARRIVE",
                             kyoten_id=k["kyoten_id"], now=now)
        tid = None
        if sm:
            tid = await insert(db, "T_LOT_TAIOU", {"shukka_lot_id": sm["lot_id"], "ukeire_lot_id": lot["lot_id"],
                                                   "suuryou": q, "taiou_shubetsu_kbn": "INTERCO" if ukeiremoto_kbn == "GROUP"
                                                   else "PAID_SUPPLY", "shukka_meisai_id": shukka_meisai_id,
                                                   "ukeire_id": uid}, user, S_UKEIRE)
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"ukeire_no": uno, "ukeire_id": uid, "ukeire_tanka": tanka_in, "lot": lot_summary(lot), "lot_taiou_id": tid,
            "shukka_lot_genpinhyo_no": moto_lot["genpinhyo_no"] if moto_lot else None}


async def mi_ukeire_shukka(db: Database, houjin_cd: str) -> list[dict]:
    """この法人あてで、まだ受入していないグループ法人からの出荷明細（受入画面の候補）。

    戻り値: [{'shukka_meisai_id','shukka_no','shukka_nichiji','shukka_houjin_cd','genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou'}]
    """
    return await db.query("""
        SELECT m.shukka_meisai_id, s.shukka_no, s.shukka_nichiji, h.houjin_cd AS shukka_houjin_cd, l.genpinhyo_no,
               i.itm_cd, i.sub1, i.hinmoku_mei, m.suuryou
          FROM T_SHUKKA s JOIN T_SHUKKA_MEISAI m ON m.shukka_id = s.shukka_id AND m.sakujo_flg = 0
          JOIN M_HOUJIN a ON a.houjin_id = s.aite_houjin_id
          JOIN M_HOUJIN h ON h.houjin_id = s.houjin_id
          JOIN T_LOT l ON l.lot_id = m.lot_id
          JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
         WHERE s.shukkasaki_kbn = 'GROUP' AND s.joutai_kbn = 'SHIPPED' AND s.sakujo_flg = 0 AND a.houjin_cd = $1
           AND NOT EXISTS (SELECT 1 FROM T_LOT_TAIOU t WHERE t.shukka_meisai_id = m.shukka_meisai_id AND t.sakujo_flg = 0)
         ORDER BY s.shukka_nichiji""", [houjin_cd])


# ---------------------------------------------------------------------------
# 画面「拠点間移動・出荷・受入」用（一覧・積込の確認・出発の一括登録・到着／受入の一括登録）
# ---------------------------------------------------------------------------
S_SHUPPATSU_TOUROKU = "IDOU.SHUPPATSU_TOUROKU"

# 画面の区分（移動伝票と出荷をまとめた見え方）
DENPYOU_KUBUN = {
    "HOUJINNAI": "法人内移動",
    "GAICHUU_SHIKYUU": "外注先へ支給（無償）",
    "GAICHUU_MODORI": "外注先からの戻り",
    "YUUSHOU_SHIKYUU": "有償支給",
    "HOUJINKAN": "法人間出荷",
    "KOKYAKU": "顧客出荷",
}
DENPYOU_JOUTAI = {"PREP": "出発前", "TRANSIT": "輸送中", "DONE": "到着・受入済"}
_SHUKKA_KUBUN = {"GROUP": "HOUJINKAN", "SUBCON": "YUUSHOU_SHIKYUU", "CUSTOMER": "KOKYAKU"}


async def _denpyou_rows(db: Database, *, houjin_cd: str | None, denpyou_no: str | None) -> list[dict]:
    idou_rows = await db.query("""
        SELECT d.idou_denpyou_no AS denpyou_no, d.joutai_kbn, d.shuppatsu_nichiji, d.touchaku_nichiji, d.bin_no,
               h.houjin_cd AS moto_houjin_cd, h.houjin_mei AS moto_houjin_mei,
               km.kyoten_cd AS moto_kyoten_cd, km.kyoten_mei AS moto_kyoten_mei, km.kyoten_kbn AS moto_kyoten_kbn,
               ks.kyoten_cd AS saki_kyoten_cd, ks.kyoten_mei AS saki_kyoten_mei, ks.kyoten_kbn AS saki_kyoten_kbn,
               l.genpinhyo_no, l.tani, l.butsuri_joutai_kbn, i.itm_cd, i.sub1, i.hinmoku_mei,
               -- 移動は全量で数量の列が無いので、出発の時点の数量（受払の累計）を出す。後で加工・出荷されても伝票の数は変わらない
               COALESCE((SELECT sum(u.zougen_suuryou) FROM T_LOT_UKEHARAI u WHERE u.lot_id = d.lot_id AND u.sakujo_flg = 0
                           AND u.hassei_nichiji <= COALESCE(d.shuppatsu_nichiji, now())), l.genzai_suuryou) AS idou_suuryou
          FROM T_IDOU_DENPYOU d
          JOIN M_HOUJIN h ON h.houjin_id = d.houjin_id
          JOIN M_KYOTEN km ON km.kyoten_id = d.idou_moto_kyoten_id
          JOIN M_KYOTEN ks ON ks.kyoten_id = d.idou_saki_kyoten_id
          JOIN T_LOT l ON l.lot_id = d.lot_id
          JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
         WHERE d.sakujo_flg = 0 AND d.joutai_kbn <> 'CANCELLED'
           AND ($1::text IS NULL OR h.houjin_cd = $1) AND ($2::text IS NULL OR d.idou_denpyou_no = $2)""",
                               [houjin_cd, denpyou_no])
    out = []
    for r in idou_rows:
        kubun = "GAICHUU_SHIKYUU" if r["saki_kyoten_kbn"] == "SUBCON" else (
            "GAICHUU_MODORI" if r["moto_kyoten_kbn"] == "SUBCON" else "HOUJINNAI")
        joutai = {"PREP": "PREP", "TRANSIT": "TRANSIT"}.get(r["joutai_kbn"], "DONE")
        out.append({
            "denpyou_no": r["denpyou_no"], "shubetsu": "IDOU", "kubun": kubun, "kubun_mei": DENPYOU_KUBUN[kubun],
            "joutai": joutai, "joutai_mei": "到着" if joutai == "DONE" else DENPYOU_JOUTAI[joutai],
            "moto_houjin_cd": r["moto_houjin_cd"], "moto_houjin_mei": r["moto_houjin_mei"],
            "moto_kyoten_cd": r["moto_kyoten_cd"], "moto_kyoten_mei": r["moto_kyoten_mei"],
            "saki_houjin_cd": r["moto_houjin_cd"], "saki_houjin_mei": r["moto_houjin_mei"],
            "saki_kyoten_cd": r["saki_kyoten_cd"], "saki_cd": r["saki_kyoten_cd"], "saki_mei": r["saki_kyoten_mei"],
            "shuppatsu_nichiji": r["shuppatsu_nichiji"], "touchaku_nichiji": r["touchaku_nichiji"],
            "aite_denpyou_no": r["bin_no"],
            "lots": [{"genpinhyo_no": r["genpinhyo_no"], "itm_cd": r["itm_cd"], "sub1": r["sub1"],
                      "hinmoku_mei": r["hinmoku_mei"], "suuryou": r["idou_suuryou"], "tani": r["tani"],
                      "butsuri_joutai_kbn": r["butsuri_joutai_kbn"], "shukka_meisai_id": None, "ukeire": None}],
        })
    sh_rows = await db.query("""
        SELECT s.shukka_no AS denpyou_no, s.shukkasaki_kbn, s.joutai_kbn, s.shukka_nichiji, s.gaibu_denpyou_no,
               h.houjin_cd AS moto_houjin_cd, h.houjin_mei AS moto_houjin_mei,
               k.kyoten_cd AS moto_kyoten_cd, k.kyoten_mei AS moto_kyoten_mei,
               t.torihikisaki_cd, t.torihikisaki_mei, a.houjin_cd AS aite_houjin_cd, a.houjin_mei AS aite_houjin_mei,
               m.shukka_meisai_id, m.suuryou, l.genpinhyo_no, l.tani, l.butsuri_joutai_kbn,
               i.itm_cd, i.sub1, i.hinmoku_mei,
               ul.genpinhyo_no AS u_genpinhyo_no, ui.itm_cd AS u_itm_cd, ui.sub1 AS u_sub1, ui.hinmoku_mei AS u_hinmoku_mei,
               ul.tani AS u_tani, x.suuryou AS u_suuryou, u.ukeire_no, u.ukeire_nichiji, uh.houjin_cd AS u_houjin_cd,
               uk.kyoten_cd AS u_kyoten_cd, x.taiou_shubetsu_kbn, u.ukeire_tanka AS u_ukeire_tanka,
               uj.kinou_tsuuka_cd AS u_tsuuka_cd
          FROM T_SHUKKA s
          JOIN M_HOUJIN h ON h.houjin_id = s.houjin_id
          JOIN M_KYOTEN k ON k.kyoten_id = s.kyoten_id
          LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = s.torihikisaki_id
          LEFT JOIN M_HOUJIN a ON a.houjin_id = s.aite_houjin_id
          JOIN T_SHUKKA_MEISAI m ON m.shukka_id = s.shukka_id AND m.sakujo_flg = 0
          JOIN T_LOT l ON l.lot_id = m.lot_id
          JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
          LEFT JOIN T_LOT_TAIOU x ON x.shukka_meisai_id = m.shukka_meisai_id AND x.sakujo_flg = 0
          LEFT JOIN T_UKEIRE u ON u.ukeire_id = x.ukeire_id
          LEFT JOIN T_LOT ul ON ul.lot_id = x.ukeire_lot_id
          LEFT JOIN M_HINMOKU ui ON ui.hinmoku_id = ul.hinmoku_id
          LEFT JOIN M_HOUJIN uh ON uh.houjin_id = ul.shoyuu_houjin_id
          LEFT JOIN M_KYOTEN uk ON uk.kyoten_id = u.kyoten_id
          LEFT JOIN M_HOUJIN uj ON uj.houjin_id = u.houjin_id
         WHERE s.sakujo_flg = 0 AND s.joutai_kbn <> 'CANCELLED'
           AND ($1::text IS NULL OR h.houjin_cd = $1 OR a.houjin_cd = $1) AND ($2::text IS NULL OR s.shukka_no = $2)
         ORDER BY s.shukka_no, m.shukka_meisai_id""", [houjin_cd, denpyou_no])
    by_no: dict[str, dict] = {}
    for r in sh_rows:
        d = by_no.get(r["denpyou_no"])
        if d is None:
            kubun = _SHUKKA_KUBUN[r["shukkasaki_kbn"]]
            group = r["shukkasaki_kbn"] == "GROUP"
            d = by_no[r["denpyou_no"]] = {
                "denpyou_no": r["denpyou_no"], "shubetsu": "SHUKKA", "kubun": kubun, "kubun_mei": DENPYOU_KUBUN[kubun],
                "joutai": "PREP" if r["joutai_kbn"] == "PREP" else "TRANSIT", "joutai_mei": "",
                "moto_houjin_cd": r["moto_houjin_cd"], "moto_houjin_mei": r["moto_houjin_mei"],
                "moto_kyoten_cd": r["moto_kyoten_cd"], "moto_kyoten_mei": r["moto_kyoten_mei"],
                "saki_houjin_cd": r["aite_houjin_cd"] if group else r["moto_houjin_cd"],
                "saki_houjin_mei": r["aite_houjin_mei"] if group else r["moto_houjin_mei"],
                "saki_kyoten_cd": None,
                "saki_cd": r["aite_houjin_cd"] if group else r["torihikisaki_cd"],
                "saki_mei": (f"法人{r['aite_houjin_cd']} {r['aite_houjin_mei']}" if group else r["torihikisaki_mei"]),
                "shuppatsu_nichiji": r["shukka_nichiji"], "touchaku_nichiji": None,
                "aite_denpyou_no": r["gaibu_denpyou_no"], "lots": [],
            }
            out.append(d)
        uke = None
        if r["u_genpinhyo_no"]:
            uke = {"genpinhyo_no": r["u_genpinhyo_no"], "itm_cd": r["u_itm_cd"], "sub1": r["u_sub1"],
                   "hinmoku_mei": r["u_hinmoku_mei"], "suuryou": r["u_suuryou"], "tani": r["u_tani"],
                   "ukeire_no": r["ukeire_no"], "ukeire_nichiji": r["ukeire_nichiji"], "houjin_cd": r["u_houjin_cd"],
                   "kyoten_cd": r["u_kyoten_cd"], "taiou_shubetsu_kbn": r["taiou_shubetsu_kbn"],
                   "ukeire_tanka": r["u_ukeire_tanka"], "tsuuka_cd": r["u_tsuuka_cd"]}
            if d["touchaku_nichiji"] is None or (r["ukeire_nichiji"] or "") > d["touchaku_nichiji"]:
                d["touchaku_nichiji"] = r["ukeire_nichiji"]
            d["saki_kyoten_cd"] = r["u_kyoten_cd"]
        d["lots"].append({"genpinhyo_no": r["genpinhyo_no"], "itm_cd": r["itm_cd"], "sub1": r["sub1"],
                          "hinmoku_mei": r["hinmoku_mei"], "suuryou": r["suuryou"], "tani": r["tani"],
                          "butsuri_joutai_kbn": r["butsuri_joutai_kbn"], "shukka_meisai_id": r["shukka_meisai_id"],
                          "ukeire": uke})
    for d in by_no.values():
        if d["joutai"] == "PREP":
            d["joutai_mei"] = DENPYOU_JOUTAI["PREP"]
        elif d["kubun"] == "KOKYAKU":
            d["joutai"], d["joutai_mei"] = "DONE", "出荷済"
        elif all(x["ukeire"] for x in d["lots"]):
            d["joutai"], d["joutai_mei"] = "DONE", "受入済"
        else:
            d["joutai_mei"] = DENPYOU_JOUTAI["TRANSIT"]
    out.sort(key=lambda d: (d["shuppatsu_nichiji"] or "9999", d["denpyou_no"]), reverse=True)
    return out


async def denpyou_ichiran(db: Database, *, houjin_cd: str | None = None, kubun: str | None = None,
                          joutai: str | None = None) -> list[dict]:
    """移動伝票と出荷をまとめた一覧（画面「拠点間移動・出荷・受入」。新しい順）。

    引数: houjin_cd＝この法人が出す側か受ける側の伝票だけ（省略時はすべて）、
          kubun＝HOUJINNAI/GAICHUU_SHIKYUU/GAICHUU_MODORI/YUUSHOU_SHIKYUU/HOUJINKAN/KOKYAKU、joutai＝PREP/TRANSIT/DONE
    状態: 移動伝票は 準備→出発前、輸送中→輸送中、到着→到着・受入済。出荷は 法人間・有償支給なら全明細が受入済で
          到着・受入済（それまでは輸送中）、顧客出荷は出荷済＝到着・受入済。取消は出さない。
    戻り値: [{'denpyou_no','shubetsu'（IDOU/SHUKKA）,'kubun','kubun_mei','joutai','joutai_mei',
              'moto_houjin_cd','moto_houjin_mei','moto_kyoten_cd','moto_kyoten_mei',
              'saki_houjin_cd','saki_houjin_mei'（受ける側の法人。顧客出荷は出す側の法人）,'saki_kyoten_cd'（移動先・受入拠点）,
              'saki_cd','saki_mei'（行き先の表示：拠点・法人・取引先）,'shuppatsu_nichiji','touchaku_nichiji'（到着・最後の受入）,
              'aite_denpyou_no'（出荷は外部伝票番号、移動伝票は便番号）,
              'lots': [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','butsuri_joutai_kbn','shukka_meisai_id',
                        'ukeire': None | {'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','ukeire_no',
                                          'ukeire_nichiji','houjin_cd','kyoten_cd','taiou_shubetsu_kbn',
                                          'ukeire_tanka'（Decimal。None＝未入力）,'tsuuka_cd'（受入法人の機能通貨）}}]}]
    """
    rows = await _denpyou_rows(db, houjin_cd=houjin_cd, denpyou_no=None)
    return [r for r in rows if (not kubun or r["kubun"] == kubun) and (not joutai or r["joutai"] == joutai)]


async def denpyou_shousai(db: Database, denpyou_no: str) -> dict:
    """伝票1件（移動伝票番号か出荷番号）。戻り値: denpyou_ichiran の1行。例外: MASTER_NASHI"""
    rows = await _denpyou_rows(db, houjin_cd=None, denpyou_no=denpyou_no)
    if not rows:
        raise GyoumuError("MASTER_NASHI", taishou="伝票", cd=denpyou_no)
    return rows[0]


def _tsumi_errors(lot: dict, kyoten: dict, kubun: str) -> list[dict]:
    errs: list[GyoumuError] = []
    if lot["butsuri_joutai_kbn"] == "TRANSIT":
        errs.append(GyoumuError("YUSOU_CHUU", kyoten_mei=lot["shozai_kyoten_mei"]))
    elif lot["shozai_kyoten_id"] != kyoten["kyoten_id"]:
        errs.append(GyoumuError("SHOZAI_CHIGAI", kyoten_mei=lot["shozai_kyoten_mei"]))
    if lot["butsuri_joutai_kbn"] not in ("WIP", "STOCK", "TRANSIT") or D(lot["genzai_suuryou"]) <= 0:
        errs.append(GyoumuError("LOT_SHIYOU_FUKA", joutai=label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"])))
    elif lot["koutei_joutai_kbn"] == "RUN":
        errs.append(GyoumuError("LOT_SHIYOU_FUKA", joutai="着手中"))
    if e := buzai_shiyou_chuu(lot):
        errs.append(e)
    if kubun in ("HOUJINKAN", "YUUSHOU_SHIKYUU", "KOKYAKU"):
        if lot["horyuu_flg"]:
            errs.append(GyoumuError("HORYUU_LOT_SOUSA_FUKA"))
        if lot["hinshitsu_joutai_kbn"] == "FAIL":
            errs.append(GyoumuError("FUGOUKAKU"))
        # 期限切れ・顧客向けの出荷前検査と在庫だけ（ship_lot と同じ門。DESIGN_NOTES 172・175・176）
        errs += shukka_kenshou(lot, {v: k_ for k_, v in _SHUKKA_KUBUN.items()}[kubun], kyoten_kyou(kyoten.get("timezone")))
    elif lot["shoyuu_houjin_id"] != kyoten["houjin_id"]:
        errs.append(GyoumuError("HOUJIN_CHIGAI_IDOU"))
    return [e.to_dict() for e in errs]


async def tsumi_kakunin(db: Database, genpinhyo_no: str, kyoten_cd: str, kubun: str) -> dict:
    """出発に積む現品票をスキャンしたときの確認（何も記録しない）。

    引数: kyoten_cd＝出す拠点（端末の拠点）、kubun＝denpyou_ichiran の区分（出荷系は保留・不合格も確かめる）
    戻り値: {'lot': lot_summary＋{'koutei_joutai_kbn'}, 'errors': [GyoumuError.to_dict()]（空なら積める）,
             'chuui': [文字列]（保留中の移動など。積めるが注意）}
    例外: LOT_NASHI
    """
    lot = await get_lot(db, genpinhyo_no)
    k = await get_kyoten(db, kyoten_cd)
    chuui = []
    if lot["horyuu_flg"] and kubun not in ("HOUJINKAN", "YUUSHOU_SHIKYUU", "KOKYAKU"):
        chuui.append("保留中のロットです")
    errs = _tsumi_errors(lot, k, kubun)
    try:   # 積んだロットは全量で出す（移動・出荷とも）ので、受注の引当があれば積めない
        await H.check_nashi(db, lot, idou=True)
    except GyoumuError as e:
        errs.append(e.to_dict())
    return {"lot": lot_summary(lot), "errors": errs, "chuui": chuui}


async def tsumi_kouho(db: Database, kyoten_cd: str, kubun: str) -> list[dict]:
    """その拠点から出せるロットの候補（デモ用の「候補」ボタン）。戻り値: [lot_summary]（現品票番号順）"""
    k = await get_kyoten(db, kyoten_cd)
    rows = await db.query(LOT_SELECT_BY_KYOTEN, [k["kyoten_id"]])
    hk = await H.hikiate_map(db, [r["lot_id"] for r in rows])
    junbi = {r["lot_id"] for r in await db.query(
        "SELECT DISTINCT lot_id FROM T_JUCHU_HIKIATE WHERE joutai_kbn = 'JUNBI' AND sakujo_flg = 0")}
    return [lot_summary(r) for r in rows if not _tsumi_errors(r, k, kubun) and r["lot_id"] not in hk and r["lot_id"] not in junbi]


LOT_SELECT_BY_KYOTEN = """
SELECT l.*, i.itm_cd, i.sub1, i.sub2, i.sub3, i.hinmoku_mei, i.kijun_tani, i.hinmoku_kbn, i.yuukou_nissuu, i.shukka_kensa_flg,
       h.houjin_cd, k.kyoten_cd AS shozai_kyoten_cd, k.kyoten_mei AS shozai_kyoten_mei, k.kyoten_kbn AS shozai_kyoten_kbn,
       k.timezone AS shozai_timezone
  FROM T_LOT l
  JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
  JOIN M_HOUJIN h ON h.houjin_id = l.shoyuu_houjin_id
  JOIN M_KYOTEN k ON k.kyoten_id = l.shozai_kyoten_id
 WHERE l.sakujo_flg = 0 AND l.shozai_kyoten_id = $1 AND l.butsuri_joutai_kbn IN ('WIP', 'STOCK') AND l.genzai_suuryou > 0
 ORDER BY l.genpinhyo_no
"""


async def ikisaki_kouho(db: Database, kyoten_cd: str, kubun: str) -> list[dict]:
    """出発の行き先の候補。

    HOUJINNAI＝同じ法人の外注先以外の拠点（出す拠点を除く）、GAICHUU_SHIKYUU＝同じ法人の外注先拠点、
    HOUJINKAN＝ほかのグループ法人、YUUSHOU_SHIKYUU＝外注先の取引先、KOKYAKU＝顧客の取引先。
    戻り値: [{'cd','mei','sub'}]（cd は shuppatsu_touroku の ikisaki_cd に渡す値）
    """
    k = await get_kyoten(db, kyoten_cd)
    if kubun in ("HOUJINNAI", "GAICHUU_SHIKYUU"):
        rows = await db.query("""SELECT kyoten_cd, kyoten_mei, kyoten_kbn FROM M_KYOTEN
                                  WHERE houjin_id = $1 AND kyoten_id <> $2 AND sakujo_flg = 0 ORDER BY kyoten_cd""",
                              [k["houjin_id"], k["kyoten_id"]])
        want_subcon = kubun == "GAICHUU_SHIKYUU"
        return [{"cd": r["kyoten_cd"], "mei": r["kyoten_mei"], "sub": label("KYOTEN_KBN", r["kyoten_kbn"])}
                for r in rows if (r["kyoten_kbn"] == "SUBCON") == want_subcon]
    if kubun == "HOUJINKAN":
        rows = await db.query("SELECT houjin_cd, houjin_mei FROM M_HOUJIN WHERE houjin_id <> $1 AND sakujo_flg = 0 "
                              "ORDER BY houjin_cd", [k["houjin_id"]])
        return [{"cd": r["houjin_cd"], "mei": r["houjin_mei"], "sub": f"法人{r['houjin_cd']}"} for r in rows]
    tkbn = {"YUUSHOU_SHIKYUU": "SUBCON", "KOKYAKU": "CUSTOMER"}.get(kubun)
    if not tkbn:
        return []
    rows = await db.query("""SELECT torihikisaki_cd, torihikisaki_mei, gaibu_cd FROM M_TORIHIKISAKI
                              WHERE houjin_id = $1 AND torihikisaki_kbn = $2 AND sakujo_flg = 0 ORDER BY torihikisaki_cd""",
                          [k["houjin_id"], tkbn])
    return [{"cd": r["torihikisaki_cd"], "mei": r["torihikisaki_mei"], "sub": r["gaibu_cd"] or ""} for r in rows]


async def shuppatsu_touroku(db: Database, user: str, *, kyoten_cd: str, kubun: str, genpinhyo_nos: list[str],
                            ikisaki_cd: str, aite_denpyou_no: str | None = None) -> dict:
    """出発を登録する（積んだロットをまとめて。1トランザクション）。

    引数: kubun＝HOUJINNAI/GAICHUU_SHIKYUU（移動伝票をロットごとに作る。ikisaki_cd＝拠点コード、aite_denpyou_no は便番号に入れる）
          HOUJINKAN（ikisaki_cd＝相手法人コード）/ YUUSHOU_SHIKYUU / KOKYAKU（ikisaki_cd＝取引先コード）＝出荷1件・明細はロットごと（全量）
    条件: 各ロットが kyoten_cd にあること（SHOZAI_CHIGAI）。法人間は相手法人の品目にグループ共通品目で対応があること
          （HINMOKU_TAIOU_NASHI）。そのほかは idou_shuppatsu・shukka の条件。
    戻り値: {'kubun','denpyou_nos': [..],'lots': [lot_summary]（出発後）}
    例外: SHOZAI_CHIGAI, UKEIRE_MOTO_FUSEI（ロットが無い・区分が不正）ほか idou_shuppatsu・shukka の例外
    """
    nos = [n for n in dict.fromkeys(genpinhyo_nos) if n]
    if not nos:
        raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu="出発するロットがありません")
    async with db.transaction():
        k = await get_kyoten(db, kyoten_cd)
        for n in nos:
            lot = await get_lot(db, n)
            if lot["shozai_kyoten_id"] != k["kyoten_id"]:
                raise GyoumuError("SHOZAI_CHIGAI", kyoten_mei=lot["shozai_kyoten_mei"])
        denpyou = []
        if kubun in ("HOUJINNAI", "GAICHUU_SHIKYUU"):
            for n in nos:
                if kubun == "GAICHUU_SHIKYUU":
                    r = await gaichuu_shikyuu(db, user, n, ikisaki_cd, bin_no=aite_denpyou_no)
                else:
                    saki = await get_kyoten(db, ikisaki_cd)
                    if saki["kyoten_kbn"] == "SUBCON":
                        raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu="外注先へは「外注先へ支給（無償）」で登録してください")
                    r = await idou_shuppatsu(db, user, n, ikisaki_cd, bin_no=aite_denpyou_no)
                denpyou.append(r["idou_denpyou_no"])
        elif kubun in _SHUKKA_KUBUN.values():
            skbn = {v: k_ for k_, v in _SHUKKA_KUBUN.items()}[kubun]
            if skbn == "GROUP":   # 受入側で品目を引き当てられないものは出さない（受入で止まらないように）
                aite = await get_houjin(db, ikisaki_cd)
                for n in nos:
                    await _taiou_hinmoku(db, (await get_lot(db, n))["hinmoku_id"], aite["houjin_id"])
            r = await shukka(db, user, kyoten_cd=kyoten_cd, shukkasaki_kbn=skbn,
                             meisai=[{"genpinhyo_no": n} for n in nos],
                             torihikisaki_cd=None if skbn == "GROUP" else ikisaki_cd,
                             aite_houjin_cd=ikisaki_cd if skbn == "GROUP" else None,
                             gaibu_denpyou_no=aite_denpyou_no)
            denpyou.append(r["shukka_no"])
        else:
            raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu=f"区分 {kubun}")
        lots = [lot_summary(await get_lot(db, n)) for n in nos]
    return {"kubun": kubun, "denpyou_nos": denpyou, "lots": lots}


async def touchaku_ukeire(db: Database, user: str, *, denpyou_no: str, kyoten_cd: str,
                          seihin_bop_id: int | None = None, hinmoku_id: int | None = None, suuryou=None,
                          hokan_basho_cd: str | None = None, tanka=None, tanka_meisai: dict | None = None) -> dict:
    """輸送中の伝票の到着（移動伝票）または受入（法人間出荷・有償支給。まだ受け入れていない明細をまとめて）。1トランザクション。

    引数: kyoten_cd＝受ける拠点（端末の拠点）。移動伝票は移動先拠点、法人間は相手法人の拠点、有償支給は出した法人の拠点であること。
          seihin_bop_id＝法人間の受入ロットを受入法人の製品BOPの仕掛として始めるとき（省略時は在庫）
          hinmoku_id・suuryou＝有償支給の戻りの品目（自法人）と数量（省略時は出荷数量）。明細が複数でも同じ品目
          tanka＝受入単価（全明細に同じ値）、tanka_meisai＝{出荷明細ID: 受入単価}（こちらが優先）。省略時は ukeire と同じ
    戻り値: {'denpyou_no','kubun','shubetsu',
             'taiou': [{'shukka_genpinhyo_no','shukka_itm_cd','shukka_sub1','shukka_suuryou','ukeire_genpinhyo_no','itm_cd','sub1',
                        'hinmoku_mei','suuryou','tani','houjin_cd','ukeire_no','ukeire_tanka','lot_taiou_id'}]（受入のとき）,
             'lots': [lot_summary]（到着のとき）, 'denpyou': denpyou_shousai の形（登録後）}
    例外: IDOU_JOUTAI, UKEIRE_ZUMI, UKEIRE_MOTO_FUSEI（顧客出荷・受ける拠点が違う）, HINMOKU_TAIOU_NASHI ほか ukeire の例外
    """
    async with db.transaction():
        d = await denpyou_shousai(db, denpyou_no)
        k = await get_kyoten(db, kyoten_cd)
        out = {"denpyou_no": denpyou_no, "kubun": d["kubun"], "shubetsu": d["shubetsu"], "taiou": [], "lots": []}
        if d["shubetsu"] == "IDOU":
            if d["saki_kyoten_cd"] != k["kyoten_cd"]:
                raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu=f"到着は移動先（{d['saki_kyoten_cd']} {d['saki_mei']}）で登録してください")
            r = await idou_touchaku(db, user, denpyou_no, hokan_basho_cd=hokan_basho_cd)
            out["lots"].append(r["lot"])
        else:
            if d["kubun"] == "KOKYAKU":
                raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu="顧客への出荷は受入を登録しません")
            if d["saki_houjin_cd"] != k["houjin_cd"]:
                raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu=f"受入は法人{d['saki_houjin_cd']}の拠点で登録してください")
            mi = [x for x in d["lots"] if not x["ukeire"]]
            if not mi:
                raise GyoumuError("UKEIRE_ZUMI", ukeire_no=", ".join(x["ukeire"]["ukeire_no"] for x in d["lots"]))
            for x in mi:
                tk = (tanka_meisai or {}).get(x["shukka_meisai_id"])
                tk = tanka if tk is None or (isinstance(tk, str) and not tk.strip()) else tk
                if d["kubun"] == "HOUJINKAN":
                    r = await ukeire(db, user, kyoten_cd=kyoten_cd, ukeiremoto_kbn="GROUP",
                                     shukka_meisai_id=x["shukka_meisai_id"], seihin_bop_id=seihin_bop_id,
                                     gaibu_denpyou_no=d["aite_denpyou_no"], hokan_basho_cd=hokan_basho_cd, tanka=tk)
                else:
                    if hinmoku_id is None:
                        raise GyoumuError("UKEIRE_MOTO_FUSEI", riyuu="受け入れる品目を選んでください")
                    r = await ukeire(db, user, kyoten_cd=kyoten_cd, ukeiremoto_kbn="SUBCON",
                                     shukka_meisai_id=x["shukka_meisai_id"], hinmoku_id=hinmoku_id,
                                     suuryou=suuryou if suuryou is not None else x["suuryou"],
                                     gaibu_denpyou_no=d["aite_denpyou_no"], hokan_basho_cd=hokan_basho_cd, tanka=tk)
                nl = r["lot"]
                out["taiou"].append({
                    "shukka_genpinhyo_no": x["genpinhyo_no"], "shukka_itm_cd": x["itm_cd"], "shukka_sub1": x["sub1"],
                    "shukka_suuryou": x["suuryou"], "ukeire_genpinhyo_no": nl["genpinhyo_no"], "itm_cd": nl["itm_cd"],
                    "sub1": nl["sub1"], "hinmoku_mei": nl["hinmoku_mei"], "suuryou": nl["suuryou"], "tani": nl["tani"],
                    "houjin_cd": nl["houjin_cd"], "ukeire_no": r["ukeire_no"], "ukeire_tanka": r["ukeire_tanka"],
                    "lot_taiou_id": r["lot_taiou_id"]})
        out["denpyou"] = await denpyou_shousai(db, denpyou_no)
    return out


# ---------------------------------------------------------------------------
# 取消：出荷・受入・移動の出発／到着（DESIGN_NOTES 222〜225。分割・統合の取消は lot_henkan.henkan_torikeshi）
# 元の記録は残し、打ち消す記録を足す。後の取引で使ったロットは止める（先に後の取引を取り消す）。
# ---------------------------------------------------------------------------
S_SHUKKA_TORIKESHI = "IDOU.SHUKKA_TORIKESHI"
S_KAKUTEI_TORIKESHI = "SOUKO.SHUKKA_KAKUTEI_TORIKESHI"
S_UKEIRE_TORIKESHI = "IDOU.UKEIRE_TORIKESHI"
S_SHUPPATSU_TORIKESHI = "IDOU.SHUPPATSU_TORIKESHI"
S_TOUCHAKU_TORIKESHI = "IDOU.TOUCHAKU_TORIKESHI"
_SHUKKA_SHORI = (S_SHUKKA, "SOUKO.SHUKKA_KAKUTEI")


def _modoshi_butsuri(lot: dict, mae: str | None, *, step_kanryou: bool = False) -> str:
    """戻す物理状態。前の値が無い（移行前の取引）ときは、工程が残っていれば（待ち・着手中か、法人間のステップを出荷で
    終えていた）仕掛中、ほかは在庫。"""
    if mae:
        return mae
    return "WIP" if lot["genzai_koutei_group_step_id"] and (
        step_kanryou or lot["koutei_joutai_kbn"] in ("WAIT", "RUN")) else "STOCK"


async def shukka_torikeshi(db: Database, user: str, shukka_no: str, *, riyuu: str) -> dict:
    """出荷済の出荷を取り消す（顧客・グループ法人・外注先〈有償支給〉。DESIGN_NOTES 223）。

    直接の出荷（shukka・shuppatsu_touroku で作ったもの）は出荷を取消にし、ロットを出荷の前に戻す。
    倉庫の出荷（souko.shukka_kakutei で確定したもの。受注の出荷準備を含む）は出荷を取消にし、同じ出荷先・同じ明細の準備中の
    出荷（新しい出荷番号。MOTO_SHUKKA_ID＝元の出荷）を作る（ロットは出荷場のまま＝ピッキング済み）。受注の引当は出荷済から
    出荷準備中に戻して新しい明細を指し、受注明細・受注の状態を数え直す。もう一度 souko.shukka_kakutei で確定でき、
    souko.haibun_torikeshi で準備を取り消せる。
    条件: 出荷済。相手（グループ法人・外注先の戻り）がまだ受け入れていない（TORIKESHI_AITE_UKEIRE_ZUMI）。出荷の後にロットを
          使っていない（TORIKESHI_ATO_SHIYOU）。受注の明細が打ち切り・取消でない（TORIKESHI_FUKA）。月次締めは見ない
          （打ち消しは取消の日時に入る。完了の取消と同じ）。
    記録: T_LOT_UKEHARAI（出荷＋、発生元＝出荷の取消・出荷ID）、T_LOT（数量を戻し、出荷済になっていれば出荷前の物理状態・
          工程状態に戻す）、法人間移動のステップを出荷で終えていれば T_LOT_KOUTEI_RIREKI（取消による戻り。工程実績なし）、
          T_SHUKKA（取消・取消理由）。倉庫の出荷は新しい T_SHUKKA（準備）・T_SHUKKA_MEISAI・T_JUCHU_HIKIATE（出荷準備中）。
    戻り値: {'shukka_no','joutai_kbn': 'CANCELLED','shin_shukka_no': str|None（倉庫の出荷で作った準備中の出荷）,
             'lots': [lot_summary],'juchu_nos': [受注番号],'jidou_kaijo': [..]}
    例外: TORIKESHI_RIYUU_NASHI, MASTER_NASHI, SHUKKA_JOUTAI, TORIKESHI_AITE_UKEIRE_ZUMI, TORIKESHI_ATO_SHIYOU, TORIKESHI_FUKA
    """
    riyuu = T.riyuu_ni(riyuu)
    async with db.transaction():
        s = await one(db, "SELECT * FROM T_SHUKKA WHERE shukka_no = $1 AND sakujo_flg = 0", [shukka_no])
        if not s:
            raise GyoumuError("MASTER_NASHI", taishou="出荷", cd=shukka_no)
        if s["joutai_kbn"] != "SHIPPED":
            raise GyoumuError("SHUKKA_JOUTAI", shukka_no=shukka_no, joutai=label("T_SHUKKA.JOUTAI_KBN", s["joutai_kbn"]))
        sid, since = s["shukka_id"], s["shukka_nichiji"]
        souko_ = s["touroku_shori"] != S_SHUKKA
        shori = S_KAKUTEI_TORIKESHI if souko_ else S_SHUKKA_TORIKESHI
        ms = await db.query("""SELECT m.*, l.genpinhyo_no FROM T_SHUKKA_MEISAI m JOIN T_LOT l ON l.lot_id = m.lot_id
                                WHERE m.shukka_id = $1 AND m.sakujo_flg = 0 ORDER BY m.shukka_meisai_id""", [sid])
        for m in ms:
            t = await one(db, """SELECT u.ukeire_no FROM T_LOT_TAIOU t JOIN T_UKEIRE u ON u.ukeire_id = t.ukeire_id
                                  WHERE t.shukka_meisai_id = $1 AND t.sakujo_flg = 0""", [m["shukka_meisai_id"]])
            if t:
                raise GyoumuError("TORIKESHI_AITE_UKEIRE_ZUMI", shukka_no=shukka_no, genpinhyo_no=m["genpinhyo_no"],
                                  ukeire_no=t["ukeire_no"])
        hk = await db.query("""SELECT h.juchu_hikiate_id, h.shukka_meisai_id, h.juchu_meisai_id, jm.joutai_kbn, jm.gyou_no,
                                      j.juchu_no
                                 FROM T_JUCHU_HIKIATE h JOIN T_SHUKKA_MEISAI x ON x.shukka_meisai_id = h.shukka_meisai_id
                                 JOIN T_JUCHU_MEISAI jm ON jm.juchu_meisai_id = h.juchu_meisai_id
                                 JOIN T_JUCHU j ON j.juchu_id = jm.juchu_id
                                WHERE x.shukka_id = $1 AND h.joutai_kbn = 'SHUKKA' AND h.sakujo_flg = 0
                                ORDER BY h.juchu_hikiate_id""", [sid])
        for h in hk:
            if h["joutai_kbn"] in ("CLOSED", "CANCELLED"):
                raise GyoumuError("TORIKESHI_FUKA", torihiki="出荷", no=shukka_no,
                                  riyuu=f"受注 {h['juchu_no']} の行 {h['gyou_no']} が"
                                        f"{label('T_JUCHU_MEISAI.JOUTAI_KBN', h['joutai_kbn'])}です")
        lot_ids = list(dict.fromkeys(m["lot_id"] for m in ms))
        # 出荷で法人間移動のステップを終えた記録（ship_lot の完了）。この出荷のものとして数えない
        kanryou = {r["lot_id"]: r for r in await db.query(
            """SELECT lot_koutei_rireki_id, lot_id, bop_shiyou_kasho_id, koutei_group_step_id FROM T_LOT_KOUTEI_RIREKI
                WHERE lot_id = ANY($1::bigint[]) AND jishou_kbn = 'COMPLETE' AND koutei_jisseki_id IS NULL AND sakujo_flg = 0
                  AND hassei_nichiji = $2::timestamptz AND touroku_shori = ANY($3::text[])""",
            [int_array(lot_ids), since, "{" + ",".join(_SHUKKA_SHORI) + "}"])}
        for lid in lot_ids:
            await T.tomeru(db, await get_lot(db, lot_id=lid), since, "出荷", shukka_ids=[sid],
                           rireki_ids=[r["lot_koutei_rireki_id"] for r in kanryou.values()])
        now = utcnow()
        uke = {u["lot_id"]: u for u in await db.query(
            "SELECT * FROM T_LOT_UKEHARAI WHERE hasseimoto_shubetsu_kbn = 'SHUKKA' AND hasseimoto_id = $1 AND sakujo_flg = 0",
            [sid])}
        for m in reversed(ms):
            lot = await get_lot(db, lot_id=m["lot_id"])
            u = uke.get(m["lot_id"])
            q = -D(u["zougen_suuryou"]) if u else D(m["suuryou"])
            k_rireki = kanryou.get(m["lot_id"])
            if k_rireki:   # 先に工程の位置を戻し、打ち消しの受払は戻した位置（法人間移動のステップ）に入れる
                await add_rireki(db, user, shori, lot=lot, usage_id=k_rireki["bop_shiyou_kasho_id"],
                                 step_id=k_rireki["koutei_group_step_id"], jishou="CANCEL", kyoten_id=s["kyoten_id"], now=now)
            await add_ukeharai(db, user, shori, lot_id=lot["lot_id"], houjin_id=lot["shoyuu_houjin_id"],
                               hinmoku_id=lot["hinmoku_id"], kyoten_id=u["kyoten_id"] if u else s["kyoten_id"], kbn="SHIP",
                               suuryou=q, src_kbn="SHUKKA_TORIKESHI", src_id=sid, now=now)
            vals = {"genzai_suuryou": D(lot["genzai_suuryou"]) + q}
            if lot["butsuri_joutai_kbn"] == "SHIPPED":
                vals["butsuri_joutai_kbn"] = _modoshi_butsuri(lot, m["mae_butsuri_joutai_kbn"], step_kanryou=bool(k_rireki))
                if m["mae_butsuri_joutai_kbn"]:
                    vals["koutei_joutai_kbn"] = m["mae_koutei_joutai_kbn"]
                elif k_rireki:
                    vals["koutei_joutai_kbn"] = "WAIT"
            await update(db, "T_LOT", lot["lot_id"], vals, user, shori)
        await update(db, "T_SHUKKA", sid, {"joutai_kbn": "CANCELLED", "torikeshi_riyuu": riyuu}, user, shori)
        shin_no = None
        if souko_:   # 倉庫の出荷：確定の前（準備中・ピッキング済み）に戻す
            k = await get_kyoten(db, kyoten_id=s["kyoten_id"])
            shin_no = await next_doc_no(db, "T_SHUKKA", "shukka_no", "SH", k, now)
            sid2 = await insert(db, "T_SHUKKA", {
                "houjin_id": s["houjin_id"], "shukka_no": shin_no, "shukkasaki_kbn": s["shukkasaki_kbn"],
                "kyoten_id": s["kyoten_id"], "torihikisaki_id": s["torihikisaki_id"], "aite_houjin_id": s["aite_houjin_id"],
                "gaibu_denpyou_no": s["gaibu_denpyou_no"], "shukka_nichiji": None, "joutai_kbn": "PREP",
                "moto_shukka_id": sid}, user, shori)
            tsukekae = {}
            for m in ms:
                tsukekae[m["shukka_meisai_id"]] = await insert(db, "T_SHUKKA_MEISAI", {
                    "shukka_id": sid2, "lot_id": m["lot_id"], "suuryou": m["suuryou"]}, user, shori)
            for h in hk:
                await update(db, "T_JUCHU_HIKIATE", h["juchu_hikiate_id"],
                             {"joutai_kbn": "JUNBI", "shukka_meisai_id": tsukekae[h["shukka_meisai_id"]]}, user, shori)
            await H.joutai_koushin(db, user, shori, list(dict.fromkeys(h["juchu_meisai_id"] for h in hk)))
        kaijo = await H.seiri(db, user, shori, lot_ids, f"出荷の取消（{shukka_no}）", now)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=lot_ids)
        lots = [lot_summary(await get_lot(db, lot_id=i)) for i in lot_ids]
    return {"shukka_no": shukka_no, "joutai_kbn": "CANCELLED", "shin_shukka_no": shin_no, "lots": lots,
            "juchu_nos": list(dict.fromkeys(h["juchu_no"] for h in hk)), "jidou_kaijo": kaijo}


async def ukeire_torikeshi(db: Database, user: str, ukeire_no: str, *, riyuu: str) -> dict:
    """受入を取り消す（仕入先・グループ法人・外注先〈有償支給の戻り〉。DESIGN_NOTES 224）。

    条件: 受入済。受け入れたロットに手を付けていない（数量＝受入数量で、受入の後の取引に使っていない。TORIKESHI_ATO_SHIYOU・
          TORIKESHI_FUKA）。ロットの処置の決まった不適合が無い（TORIKESHI_SHOCHI_ZUMI）。月次締めは見ない（打ち消しは取消の日時）。
    記録: T_LOT_UKEHARAI（受入−、発生元＝受入の取消・受入ID）、T_LOT（数量0・論理削除）、T_UKEIRE（取消・取消理由）。
          法人間・有償支給は T_LOT_TAIOU を論理削除する（出荷側は未受入に戻り、もう一度受け入れられる）。
          ロットを指す処置前の不適合・保留・検査結果・使用期限の変更履歴・棚卸の明細は完了の取消と同じに片付ける（DESIGN_NOTES 201）。
          ロットの受注の引当は自動で外す。
    戻り値: {'ukeire_no','joutai_kbn': 'CANCELLED','genpinhyo_no'（無効にしたロット）,'shukka_no': str|None（未受入に戻した出荷）,
             'jidou_kaijo': [..]}
    例外: TORIKESHI_RIYUU_NASHI, MASTER_NASHI, UKEIRE_JOUTAI, TORIKESHI_ATO_SHIYOU, TORIKESHI_FUKA, TORIKESHI_SHOCHI_ZUMI
    """
    riyuu = T.riyuu_ni(riyuu)
    async with db.transaction():
        u = await one(db, "SELECT * FROM T_UKEIRE WHERE ukeire_no = $1 AND sakujo_flg = 0", [ukeire_no])
        if not u:
            raise GyoumuError("MASTER_NASHI", taishou="受入", cd=ukeire_no)
        if u["joutai_kbn"] != "DONE":
            raise GyoumuError("UKEIRE_JOUTAI", ukeire_no=ukeire_no, joutai=label("T_UKEIRE.JOUTAI_KBN", u["joutai_kbn"]))
        uid, since = u["ukeire_id"], u["ukeire_nichiji"]
        lot = await get_lot(db, lot_id=u["lot_id"])
        own = [r["lot_koutei_rireki_id"] for r in await db.query(
            "SELECT lot_koutei_rireki_id FROM T_LOT_KOUTEI_RIREKI WHERE lot_id = $1 AND touroku_shori = $2 AND sakujo_flg = 0",
            [lot["lot_id"], S_UKEIRE])]
        await T.tomeru(db, lot, since, "受入", ukeire_ids=[uid], rireki_ids=own)
        if D(lot["genzai_suuryou"]) != D(u["suuryou"]) or lot["butsuri_joutai_kbn"] not in ("WIP", "STOCK") \
                or lot["koutei_joutai_kbn"] == "RUN":
            raise GyoumuError("TORIKESHI_FUKA", torihiki="受入", no=ukeire_no,
                              riyuu=f"ロット {lot['genpinhyo_no']} が受け入れたときのままではありません（数量 {norm(lot['genzai_suuryou'])}・"
                                    f"{label('BUTSURI_JOUTAI_KBN', lot['butsuri_joutai_kbn'])}）")
        await T.futekigou_kakunin(db, [lot["lot_id"]])
        now = utcnow()
        for x in await db.query("SELECT * FROM T_LOT_UKEHARAI WHERE hasseimoto_shubetsu_kbn = 'UKEIRE' AND hasseimoto_id = $1 "
                                "AND sakujo_flg = 0 ORDER BY lot_ukeharai_id", [uid]):
            await add_ukeharai(db, user, S_UKEIRE_TORIKESHI, lot_id=x["lot_id"], houjin_id=x["shoyuu_houjin_id"],
                               hinmoku_id=x["hinmoku_id"], kyoten_id=x["kyoten_id"], kbn=x["ukeharai_kbn"],
                               suuryou=-D(x["zougen_suuryou"]), src_kbn="UKEIRE_TORIKESHI", src_id=uid, now=now)
        await update(db, "T_LOT", lot["lot_id"], {"genzai_suuryou": 0, "sakujo_flg": 1}, user, S_UKEIRE_TORIKESHI)
        await T.mukou_katazuke(db, user, S_UKEIRE_TORIKESHI, [lot["lot_id"]], now)
        await update(db, "T_UKEIRE", uid, {"joutai_kbn": "CANCELLED", "torikeshi_riyuu": riyuu}, user, S_UKEIRE_TORIKESHI)
        taiou = await db.query("""SELECT t.lot_taiou_id, t.shukka_lot_id, s.shukka_no FROM T_LOT_TAIOU t
                                    LEFT JOIN T_SHUKKA_MEISAI m ON m.shukka_meisai_id = t.shukka_meisai_id
                                    LEFT JOIN T_SHUKKA s ON s.shukka_id = m.shukka_id
                                   WHERE t.ukeire_id = $1 AND t.sakujo_flg = 0""", [uid])
        for t in taiou:   # ロット対応の論理削除は受入が取消のときだけ通る（FN_SAKUJO_GUARD）
            await update(db, "T_LOT_TAIOU", t["lot_taiou_id"], {"sakujo_flg": 1}, user, S_UKEIRE_TORIKESHI)
        kaijo = await H.seiri(db, user, S_UKEIRE_TORIKESHI, [lot["lot_id"]], f"受入の取消（{ukeire_no}）", now)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[lot["lot_id"]] + [t["shukka_lot_id"] for t in taiou])
    return {"ukeire_no": ukeire_no, "joutai_kbn": "CANCELLED", "genpinhyo_no": lot["genpinhyo_no"],
            "shukka_no": taiou[0]["shukka_no"] if taiou else None, "jidou_kaijo": kaijo}


async def _idou_denpyou(db: Database, idou_denpyou_no: str, joutai: str) -> dict:
    d = await one(db, "SELECT * FROM T_IDOU_DENPYOU WHERE idou_denpyou_no = $1 AND sakujo_flg = 0", [idou_denpyou_no])
    if not d:
        raise GyoumuError("MASTER_NASHI", taishou="移動伝票", cd=idou_denpyou_no)
    if d["joutai_kbn"] != joutai:
        raise GyoumuError("IDOU_JOUTAI", idou_denpyou_no=idou_denpyou_no,
                          joutai=label("T_IDOU_DENPYOU.JOUTAI_KBN", d["joutai_kbn"]))
    return d


async def shuppatsu_torikeshi(db: Database, user: str, idou_denpyou_no: str, *, riyuu: str) -> dict:
    """移動の出発を取り消す（法人内の拠点間移動・外注先への無償支給〈gaichuu_shikyuu〉・外注先からの戻り。DESIGN_NOTES 225）。

    条件: 移動伝票が輸送中で、ロットが輸送中のまま（出発の後に使っていない。TORIKESHI_ATO_SHIYOU）。出発が月次締めに入って
          いない（移動は受払を作らず、受払表は伝票の日時から作るため。TORIKESHI_SHIME_ZUMI）。
    記録: T_IDOU_DENPYOU（取消・取消理由）。T_LOT は所在拠点＝移動元、所在場所・物理状態＝出発前の値（伝票に残した値。
          移行前の伝票は場所なし、物理状態は工程が残っていれば仕掛中・ほかは在庫）。受払・工程遷移履歴は作らない。
    戻り値: {'idou_denpyou_no','joutai_kbn': 'CANCELLED','lot': lot_summary}
    例外: TORIKESHI_RIYUU_NASHI, MASTER_NASHI, IDOU_JOUTAI, TORIKESHI_SHIME_ZUMI, TORIKESHI_ATO_SHIYOU, TORIKESHI_FUKA
    """
    riyuu = T.riyuu_ni(riyuu)
    async with db.transaction():
        d = await _idou_denpyou(db, idou_denpyou_no, "TRANSIT")
        moto = await get_kyoten(db, kyoten_id=d["idou_moto_kyoten_id"])
        await T.shime_kakunin(db, d["houjin_id"], d["shuppatsu_nichiji"], d["touroku_nichiji"], moto["timezone"],
                              "移動", idou_denpyou_no)
        lot = await get_lot(db, lot_id=d["lot_id"])
        await T.tomeru(db, lot, d["shuppatsu_nichiji"], "移動", idou_ids=[d["idou_denpyou_id"]])
        if lot["butsuri_joutai_kbn"] != "TRANSIT" or lot["shozai_kyoten_id"] != d["idou_saki_kyoten_id"]:
            raise GyoumuError("TORIKESHI_FUKA", torihiki="移動", no=idou_denpyou_no,
                              riyuu=f"ロット {lot['genpinhyo_no']} が輸送中ではありません")
        mae = d["mae_butsuri_joutai_kbn"]
        await update(db, "T_IDOU_DENPYOU", d["idou_denpyou_id"], {"joutai_kbn": "CANCELLED", "torikeshi_riyuu": riyuu},
                     user, S_SHUPPATSU_TORIKESHI)
        await update(db, "T_LOT", lot["lot_id"], {"butsuri_joutai_kbn": _modoshi_butsuri(lot, mae),
                                                  "shozai_kyoten_id": d["idou_moto_kyoten_id"],
                                                  "shozai_hokan_basho_id": d["mae_hokan_basho_id"] if mae else None},
                     user, S_SHUPPATSU_TORIKESHI)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[lot["lot_id"]])
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"idou_denpyou_no": idou_denpyou_no, "joutai_kbn": "CANCELLED", "lot": lot_summary(lot)}


async def touchaku_torikeshi(db: Database, user: str, idou_denpyou_no: str, *, riyuu: str) -> dict:
    """移動の到着を取り消す（輸送中に戻す。DESIGN_NOTES 225）。続けて shuppatsu_torikeshi で出発も取り消せる。

    条件: 移動伝票が到着で、到着の後にロットを使っていない（TORIKESHI_ATO_SHIYOU。受注の引当中は数えず、自動で外す）。
          到着が月次締めに入っていない（TORIKESHI_SHIME_ZUMI）。
    記録: T_IDOU_DENPYOU（輸送中・到着日時を空・取消理由）。T_LOT は物理状態＝輸送中、所在場所＝伝票の移動先場所。
          到着で足した工程遷移履歴（到着）は論理削除する（到着が無かったことにする。伝票の到着日時と同じ扱い）。
    戻り値: {'idou_denpyou_no','joutai_kbn': 'TRANSIT','lot': lot_summary,'jidou_kaijo': [..]}
    例外: TORIKESHI_RIYUU_NASHI, MASTER_NASHI, IDOU_JOUTAI, TORIKESHI_SHIME_ZUMI, TORIKESHI_ATO_SHIYOU, TORIKESHI_FUKA
    """
    riyuu = T.riyuu_ni(riyuu)
    async with db.transaction():
        d = await _idou_denpyou(db, idou_denpyou_no, "ARRIVED")
        saki = await get_kyoten(db, kyoten_id=d["idou_saki_kyoten_id"])
        t = d["touchaku_nichiji"]
        await T.shime_kakunin(db, d["houjin_id"], t, t, saki["timezone"], "移動の到着", idou_denpyou_no)
        lot = await get_lot(db, lot_id=d["lot_id"])
        own = [r["lot_koutei_rireki_id"] for r in await db.query(
            """SELECT lot_koutei_rireki_id FROM T_LOT_KOUTEI_RIREKI WHERE lot_id = $1 AND jishou_kbn = 'ARRIVE'
                AND touroku_shori = $2 AND hassei_nichiji = $3::timestamptz AND sakujo_flg = 0""", [lot["lot_id"], S_TOUCHAKU, t])]
        await T.tomeru(db, lot, t, "移動の到着", idou_ids=[d["idou_denpyou_id"]], rireki_ids=own)
        if lot["shozai_kyoten_id"] != d["idou_saki_kyoten_id"] or lot["butsuri_joutai_kbn"] not in ("WIP", "STOCK") \
                or lot["koutei_joutai_kbn"] == "RUN":
            raise GyoumuError("TORIKESHI_FUKA", torihiki="移動の到着", no=idou_denpyou_no,
                              riyuu=f"ロット {lot['genpinhyo_no']} が到着したときのままではありません")
        now = utcnow()
        await update(db, "T_IDOU_DENPYOU", d["idou_denpyou_id"], {"joutai_kbn": "TRANSIT", "touchaku_nichiji": None,
                                                                  "torikeshi_riyuu": riyuu}, user, S_TOUCHAKU_TORIKESHI)
        await update(db, "T_LOT", lot["lot_id"], {"butsuri_joutai_kbn": "TRANSIT",
                                                  "shozai_hokan_basho_id": d["idou_saki_hokan_basho_id"]},
                     user, S_TOUCHAKU_TORIKESHI)
        for rid in own:
            await update(db, "T_LOT_KOUTEI_RIREKI", rid, {"sakujo_flg": 1}, user, S_TOUCHAKU_TORIKESHI)
        kaijo = await H.seiri(db, user, S_TOUCHAKU_TORIKESHI, [lot["lot_id"]], f"到着の取消（{idou_denpyou_no}）", now)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[lot["lot_id"]])
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"idou_denpyou_no": idou_denpyou_no, "joutai_kbn": "TRANSIT", "lot": lot_summary(lot), "jidou_kaijo": kaijo}


TORIKESHI_SHUBETSU = {"SHUKKA": "出荷", "UKEIRE": "受入", "SHUPPATSU": "移動の出発", "TOUCHAKU": "移動の到着",
                      "HENKAN": "分割・統合"}


async def _torikeshi_fn(db: Database, user: str, shubetsu: str, no: str, riyuu: str):
    from . import lot_henkan
    fn = {"SHUKKA": shukka_torikeshi, "UKEIRE": ukeire_torikeshi, "SHUPPATSU": shuppatsu_torikeshi,
          "TOUCHAKU": touchaku_torikeshi, "HENKAN": lot_henkan.henkan_torikeshi}.get(shubetsu)
    if fn is None:
        raise GyoumuError("MASTER_NASHI", taishou="取消の種類", cd=shubetsu)
    return await fn(db, user, no, riyuu=riyuu)


async def torikeshi_kakunin(db: Database, shubetsu: str, no: str) -> dict:
    """取消できるかを確かめる（取消を試して戻す。何も記録しない）。

    引数: shubetsu＝SHUKKA（出荷番号）/ UKEIRE（受入番号）/ SHUPPATSU・TOUCHAKU（移動伝票番号）/ HENKAN（ロット変換番号）
    戻り値: {'kanou': bool,'error': None | GyoumuError.to_dict()（止める理由と次にすること）,'kekka': 取消した場合の戻り値 | None}
    """
    return await T.kakunin(db, lambda: _torikeshi_fn(db, "KAKUNIN", shubetsu, no, "確認"))


async def torikeshi(db: Database, user: str, shubetsu: str, no: str, *, riyuu: str) -> dict:
    """種類を選んで取り消す（画面の「取消」ボタン用。shubetsu は torikeshi_kakunin と同じ）。
    戻り値・例外: shukka_torikeshi・ukeire_torikeshi・shuppatsu_torikeshi・touchaku_torikeshi・lot_henkan.henkan_torikeshi のもの"""
    return await _torikeshi_fn(db, user, shubetsu, no, riyuu)


async def torikeshi_kouho(db: Database, kyoten_cd: str, *, shubetsu: str | None = None, kensuu: int = 20,
                          kakunin: bool = True) -> list[dict]:
    """拠点の取り消せる候補の取引（新しい順。種類ごとに kensuu 件まで）。出荷＝出荷済（出荷拠点）、受入＝受入済（受入拠点）、
    移動の出発＝輸送中（移動元）、移動の到着＝到着（移動先）、分割・統合＝人が分割・統合画面で行った確定の変換（入力ロットの
    今の拠点）。

    引数: shubetsu＝TORIKESHI_SHUBETSU のキーで絞る（省略時はすべて）、kakunin＝各行を torikeshi_kakunin で確かめる
    戻り値: [{'shubetsu','shubetsu_mei','no','nichiji','naiyou'（行き先・相手など）,'genpinhyo_nos': [..],
              'kanou': bool|None（kakunin=False は None）,'error': None | dict}]（日時の新しい順）
    """
    from . import lot_henkan
    k = await get_kyoten(db, kyoten_cd)
    n = int(kensuu)
    rows: list[dict] = []
    if shubetsu in (None, "SHUKKA"):
        for r in await db.query(f"""
                SELECT s.shukka_no AS no, s.shukka_nichiji AS nichiji, s.shukkasaki_kbn,
                       COALESCE(t.torihikisaki_mei, '法人' || a.houjin_cd || ' ' || a.houjin_mei) AS saki,
                       string_agg(l.genpinhyo_no, ',' ORDER BY m.shukka_meisai_id) AS nos
                  FROM T_SHUKKA s JOIN T_SHUKKA_MEISAI m ON m.shukka_id = s.shukka_id AND m.sakujo_flg = 0
                  JOIN T_LOT l ON l.lot_id = m.lot_id
                  LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = s.torihikisaki_id AND s.shukkasaki_kbn <> 'GROUP'
                  LEFT JOIN M_HOUJIN a ON a.houjin_id = s.aite_houjin_id
                 WHERE s.kyoten_id = $1 AND s.joutai_kbn = 'SHIPPED' AND s.sakujo_flg = 0
                 GROUP BY s.shukka_id, s.shukka_no, s.shukka_nichiji, s.shukkasaki_kbn, t.torihikisaki_mei, a.houjin_cd,
                          a.houjin_mei
                 ORDER BY s.shukka_nichiji DESC, s.shukka_no DESC LIMIT {n}""", [k["kyoten_id"]]):
            rows.append({"shubetsu": "SHUKKA", "no": r["no"], "nichiji": r["nichiji"],
                         "naiyou": f"{label('SHUKKASAKI_KBN', r['shukkasaki_kbn'])} {r['saki'] or ''}".strip(),
                         "genpinhyo_nos": r["nos"].split(",")})
    if shubetsu in (None, "UKEIRE"):
        for r in await db.query(f"""
                SELECT u.ukeire_no AS no, u.ukeire_nichiji AS nichiji, u.ukeiremoto_kbn, l.genpinhyo_no,
                       COALESCE(t.torihikisaki_mei, '法人' || a.houjin_cd) AS moto
                  FROM T_UKEIRE u JOIN T_LOT l ON l.lot_id = u.lot_id
                  LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = u.torihikisaki_id
                  LEFT JOIN M_HOUJIN a ON a.houjin_id = u.aite_houjin_id
                 WHERE u.kyoten_id = $1 AND u.joutai_kbn = 'DONE' AND u.sakujo_flg = 0
                 ORDER BY u.ukeire_nichiji DESC, u.ukeire_no DESC LIMIT {n}""", [k["kyoten_id"]]):
            rows.append({"shubetsu": "UKEIRE", "no": r["no"], "nichiji": r["nichiji"],
                         "naiyou": f"{label('UKEIREMOTO_KBN', r['ukeiremoto_kbn'])} {r['moto'] or ''}".strip(),
                         "genpinhyo_nos": [r["genpinhyo_no"]]})
    for sb, joutai, col, kcol in (("SHUPPATSU", "TRANSIT", "shuppatsu_nichiji", "idou_moto_kyoten_id"),
                                  ("TOUCHAKU", "ARRIVED", "touchaku_nichiji", "idou_saki_kyoten_id")):
        if shubetsu not in (None, sb):
            continue
        for r in await db.query(f"""
                SELECT d.idou_denpyou_no AS no, d.{col} AS nichiji, l.genpinhyo_no, km.kyoten_cd AS moto, ks.kyoten_cd AS saki
                  FROM T_IDOU_DENPYOU d JOIN T_LOT l ON l.lot_id = d.lot_id
                  JOIN M_KYOTEN km ON km.kyoten_id = d.idou_moto_kyoten_id
                  JOIN M_KYOTEN ks ON ks.kyoten_id = d.idou_saki_kyoten_id
                 WHERE d.{kcol} = $1 AND d.joutai_kbn = '{joutai}' AND d.sakujo_flg = 0
                 ORDER BY d.{col} DESC, d.idou_denpyou_no DESC LIMIT {n}""", [k["kyoten_id"]]):
            rows.append({"shubetsu": sb, "no": r["no"], "nichiji": r["nichiji"], "naiyou": f"{r['moto']} → {r['saki']}",
                         "genpinhyo_nos": [r["genpinhyo_no"]]})
    if shubetsu in (None, "HENKAN"):
        for r in await db.query(f"""
                SELECT h.lot_henkan_no AS no, h.hassei_nichiji AS nichiji, h.henkan_shubetsu_kbn,
                       (SELECT string_agg(l.genpinhyo_no, ',' ORDER BY l.genpinhyo_no) FROM (
                            SELECT lot_id FROM T_LOT_HENKAN_NYUURYOKU WHERE lot_henkan_id = h.lot_henkan_id AND sakujo_flg = 0
                            UNION SELECT lot_id FROM T_LOT_HENKAN_SHUTSURYOKU WHERE lot_henkan_id = h.lot_henkan_id
                              AND sakujo_flg = 0) x JOIN T_LOT l ON l.lot_id = x.lot_id) AS nos
                  FROM T_LOT_HENKAN h
                 WHERE h.joutai_kbn = 'CONFIRMED' AND h.sakujo_flg = 0 AND h.koutei_jisseki_id IS NULL
                   AND h.torikeshi_taishou_lot_henkan_id IS NULL AND h.henkan_shubetsu_kbn IN ('SPLIT', 'MERGE')
                   AND h.touroku_shori = ANY($2::text[])
                   AND EXISTS (SELECT 1 FROM T_LOT_HENKAN_NYUURYOKU i JOIN T_LOT l ON l.lot_id = i.lot_id
                                WHERE i.lot_henkan_id = h.lot_henkan_id AND l.shozai_kyoten_id = $1)
                 ORDER BY h.hassei_nichiji DESC, h.lot_henkan_no DESC LIMIT {n}""",
                                [k["kyoten_id"], "{" + ",".join(lot_henkan.TORIKESHI_TAISHOU_SHORI) + "}"]):
            rows.append({"shubetsu": "HENKAN", "no": r["no"], "nichiji": r["nichiji"],
                         "naiyou": label("HENKAN_SHUBETSU_KBN", r["henkan_shubetsu_kbn"]),
                         "genpinhyo_nos": r["nos"].split(",") if r["nos"] else []})
    for r in rows:
        r["shubetsu_mei"] = TORIKESHI_SHUBETSU[r["shubetsu"]]
        if kakunin:
            c = await torikeshi_kakunin(db, r["shubetsu"], r["no"])
            r["kanou"], r["error"] = c["kanou"], c["error"]
        else:
            r["kanou"], r["error"] = None, None
    rows.sort(key=lambda r: (str(r["nichiji"] or ""), r["no"]), reverse=True)
    return rows


async def torikeshi_rireki(db: Database, kyoten_cd: str, *, shubetsu: list[str] | None = None,
                           kensuu: int = 20) -> list[dict]:
    """拠点で取り消した取引（画面の「取り消した取引」。何も記録しない）。種類ごとに kensuu 件まで。
    拠点の決め方は torikeshi_kouho と同じ（出荷＝出荷拠点、受入＝受入拠点、出発の取消＝移動元、到着の取消＝移動先、
    分割・統合＝入力ロットの今の拠点）。到着の取消は、伝票が取消のあと更新されていない（輸送中のまま）ものだけ。

    引数: shubetsu＝TORIKESHI_SHUBETSU のキーの並びで絞る（省略時はすべて）
    戻り値: [{'shubetsu','shubetsu_mei','no'（取り消した取引の番号）,'torikeshi_nichiji','riyuu'（取消の理由）,
              'torikeshisha'（取り消した利用者の表示名）,'naiyou'（行き先・相手など）,'genpinhyo_nos': [..]}]
            （取消の日時の新しい順）
    """
    k = await get_kyoten(db, kyoten_cd)
    n = int(kensuu)
    want = set(shubetsu or TORIKESHI_SHUBETSU)
    kid = [k["kyoten_id"]]
    rows: list[dict] = []
    if "SHUKKA" in want:
        for r in await db.query(f"""
                SELECT s.shukka_no AS no, s.koushin_nichiji AS nichiji, s.torikeshi_riyuu AS riyuu, s.shukkasaki_kbn,
                       COALESCE(us.hyouji_mei, s.koushinsha) AS sha,
                       COALESCE(t.torihikisaki_mei, '法人' || a.houjin_cd || ' ' || a.houjin_mei) AS saki,
                       (SELECT string_agg(l.genpinhyo_no, ',' ORDER BY m.shukka_meisai_id) FROM T_SHUKKA_MEISAI m
                          JOIN T_LOT l ON l.lot_id = m.lot_id WHERE m.shukka_id = s.shukka_id AND m.sakujo_flg = 0) AS nos
                  FROM T_SHUKKA s
                  LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = s.torihikisaki_id AND s.shukkasaki_kbn <> 'GROUP'
                  LEFT JOIN M_HOUJIN a ON a.houjin_id = s.aite_houjin_id
                  LEFT JOIN M_USER us ON us.login_id = s.koushinsha AND us.sakujo_flg = 0
                 WHERE s.kyoten_id = $1 AND s.joutai_kbn = 'CANCELLED' AND s.torikeshi_riyuu IS NOT NULL
                   AND s.sakujo_flg = 0
                 ORDER BY s.koushin_nichiji DESC, s.shukka_no DESC LIMIT {n}""", kid):
            rows.append({"shubetsu": "SHUKKA", "no": r["no"], "torikeshi_nichiji": r["nichiji"], "riyuu": r["riyuu"],
                         "torikeshisha": r["sha"],
                         "naiyou": f"{label('SHUKKASAKI_KBN', r['shukkasaki_kbn'])} {r['saki'] or ''}".strip(),
                         "genpinhyo_nos": r["nos"].split(",") if r["nos"] else []})
    if "UKEIRE" in want:
        for r in await db.query(f"""
                SELECT u.ukeire_no AS no, u.koushin_nichiji AS nichiji, u.torikeshi_riyuu AS riyuu, u.ukeiremoto_kbn,
                       l.genpinhyo_no, COALESCE(us.hyouji_mei, u.koushinsha) AS sha,
                       COALESCE(t.torihikisaki_mei, '法人' || a.houjin_cd) AS moto
                  FROM T_UKEIRE u JOIN T_LOT l ON l.lot_id = u.lot_id
                  LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = u.torihikisaki_id
                  LEFT JOIN M_HOUJIN a ON a.houjin_id = u.aite_houjin_id
                  LEFT JOIN M_USER us ON us.login_id = u.koushinsha AND us.sakujo_flg = 0
                 WHERE u.kyoten_id = $1 AND u.joutai_kbn = 'CANCELLED' AND u.sakujo_flg = 0
                 ORDER BY u.koushin_nichiji DESC, u.ukeire_no DESC LIMIT {n}""", kid):
            rows.append({"shubetsu": "UKEIRE", "no": r["no"], "torikeshi_nichiji": r["nichiji"], "riyuu": r["riyuu"],
                         "torikeshisha": r["sha"],
                         "naiyou": f"{label('UKEIREMOTO_KBN', r['ukeiremoto_kbn'])} {r['moto'] or ''}".strip(),
                         "genpinhyo_nos": [r["genpinhyo_no"]]})
    for sb, cond, kcol in (("SHUPPATSU", "d.joutai_kbn = 'CANCELLED' AND d.torikeshi_riyuu IS NOT NULL",
                            "idou_moto_kyoten_id"),
                           ("TOUCHAKU", f"d.joutai_kbn = 'TRANSIT' AND d.koushin_shori = '{S_TOUCHAKU_TORIKESHI}'",
                            "idou_saki_kyoten_id")):
        if sb not in want:
            continue
        for r in await db.query(f"""
                SELECT d.idou_denpyou_no AS no, d.koushin_nichiji AS nichiji, d.torikeshi_riyuu AS riyuu, l.genpinhyo_no,
                       km.kyoten_cd AS moto, ks.kyoten_cd AS saki, COALESCE(us.hyouji_mei, d.koushinsha) AS sha
                  FROM T_IDOU_DENPYOU d JOIN T_LOT l ON l.lot_id = d.lot_id
                  JOIN M_KYOTEN km ON km.kyoten_id = d.idou_moto_kyoten_id
                  JOIN M_KYOTEN ks ON ks.kyoten_id = d.idou_saki_kyoten_id
                  LEFT JOIN M_USER us ON us.login_id = d.koushinsha AND us.sakujo_flg = 0
                 WHERE d.{kcol} = $1 AND {cond} AND d.sakujo_flg = 0
                 ORDER BY d.koushin_nichiji DESC, d.idou_denpyou_no DESC LIMIT {n}""", kid):
            rows.append({"shubetsu": sb, "no": r["no"], "torikeshi_nichiji": r["nichiji"], "riyuu": r["riyuu"],
                         "torikeshisha": r["sha"], "naiyou": f"{r['moto']} → {r['saki']}",
                         "genpinhyo_nos": [r["genpinhyo_no"]]})
    if "HENKAN" in want:
        for r in await db.query(f"""
                SELECT h.lot_henkan_no AS no, c.hassei_nichiji AS nichiji, c.torikeshi_riyuu AS riyuu,
                       h.henkan_shubetsu_kbn, COALESCE(us.hyouji_mei, c.tourokusha) AS sha,
                       (SELECT string_agg(l.genpinhyo_no, ',' ORDER BY l.genpinhyo_no) FROM (
                            SELECT lot_id FROM T_LOT_HENKAN_NYUURYOKU WHERE lot_henkan_id = h.lot_henkan_id AND sakujo_flg = 0
                            UNION SELECT lot_id FROM T_LOT_HENKAN_SHUTSURYOKU WHERE lot_henkan_id = h.lot_henkan_id
                              AND sakujo_flg = 0) x JOIN T_LOT l ON l.lot_id = x.lot_id) AS nos
                  FROM T_LOT_HENKAN c JOIN T_LOT_HENKAN h ON h.lot_henkan_id = c.torikeshi_taishou_lot_henkan_id
                  LEFT JOIN M_USER us ON us.login_id = c.tourokusha AND us.sakujo_flg = 0
                 WHERE c.sakujo_flg = 0 AND h.henkan_shubetsu_kbn IN ('SPLIT', 'MERGE')
                   AND EXISTS (SELECT 1 FROM T_LOT_HENKAN_NYUURYOKU i JOIN T_LOT l ON l.lot_id = i.lot_id
                                WHERE i.lot_henkan_id = h.lot_henkan_id AND l.shozai_kyoten_id = $1)
                 ORDER BY c.hassei_nichiji DESC, h.lot_henkan_no DESC LIMIT {n}""", kid):
            rows.append({"shubetsu": "HENKAN", "no": r["no"], "torikeshi_nichiji": r["nichiji"], "riyuu": r["riyuu"],
                         "torikeshisha": r["sha"], "naiyou": label("HENKAN_SHUBETSU_KBN", r["henkan_shubetsu_kbn"]),
                         "genpinhyo_nos": r["nos"].split(",") if r["nos"] else []})
    for r in rows:
        r["shubetsu_mei"] = TORIKESHI_SHUBETSU[r["shubetsu"]]
    rows.sort(key=lambda r: (str(r["torikeshi_nichiji"] or ""), r["no"]), reverse=True)
    return rows
