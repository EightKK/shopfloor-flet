"""移動・出荷・受入。

- 法人内の拠点間移動・外注先への無償支給（出発・到着）＝ T_IDOU_DENPYOU（受払は作らない。ロットはそのまま）
  出発でロットを輸送中・所在＝移動先拠点にし、到着で仕掛中（工程が残っていれば）か在庫に戻す。ロットは全量で動く。
- 出荷＝ T_SHUKKA／T_SHUKKA_MEISAI＋受払（出荷−）。出荷先は顧客／グループ法人／外注先（有償支給）。
- 受入＝ T_UKEIRE＋新しいロット＋受払（受入＋）。法人間・有償支給の戻りは T_LOT_TAIOU で出荷側ロットとつなぐ。
  法人間の品目はグループ共通品目（M_HINMOKU_TAIOU）で対応させる。
"""
from __future__ import annotations

from decimal import Decimal

from genpin.db.base import D, Database, insert, one, update, utcnow
from genpin.schema.codes import label
from ._common import (add_rireki, add_ukeharai, buzai_shiyou_chuu, create_lot, first_step_id, first_usage, get_houjin, get_kyoten,
                      get_lot, hikitsugi, hizuke_ni, kigen_gire, kigen_keisan, kyoten_kyou, lot_summary, next_doc_no,
                      shukka_kensa_mi, step_info)
from .errors import GyoumuError
from . import _hikiate as H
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
    記録: T_IDOU_DENPYOU（輸送中、出発日時）。T_LOT は物理状態＝輸送中、所在拠点＝移動先、所在場所＝移動先場所。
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
            "idou_saki_hokan_basho_id": basho, "bin_no": bin_no, "shuppatsu_nichiji": now, "joutai_kbn": "TRANSIT"},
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
            await ship_lot(db, user, S_SHUKKA, k, sid, lot, q, now, shukkasaki_kbn=shukkasaki_kbn)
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
                   shukkasaki_kbn: str | None = None) -> None:
    """1ロットの出荷（検証、受払の出荷−、ロットの数量・状態、法人間移動のステップの完了）。明細は呼び出し側。
    shukkasaki_kbn＝出荷先区分（省略時は出荷 sid から引く）。期限切れ・顧客向けの出荷前検査・顧客へは在庫だけの門（shukka_kenshou）を
    ここで最後に確かめる。"""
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
