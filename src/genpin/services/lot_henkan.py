"""ロット変換：分割・統合と数量一致の検証（作業と無関係に起きる分割・統合）。

分割は元ロットを残し、切り出し分だけ新しい現品票を作る（入力＝元ロット×切り出し合計、出力＝新ロット群）。
統合は入力ロットを全量消費して新しいロット1つを作る（混載規則：品目・BOP版・品質状態の一致）。
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from genpin.db.base import D, Database, insert, one, update, utcnow
from ._common import (LOT_SELECT, add_rireki, add_ukeharai, buzai_shiyou_chuu, create_lot, get_kyoten, get_lot, hikitsugi,
                      int_array, lot_summary, next_doc_no, seizou_kigen_matome, step_info)
from .errors import GyoumuError
from ._lot_joutai import lot_koushin
from . import _hikiate as H
from . import _torikeshi as T
from . import seizou_shiji
from genpin.schema.codes import HENKAN_RIYUU_BY_SHUBETSU, label

# 他のサービスから使う内部部品（UI からは使わない。SERVICE_API.md に載せない）
_INTERNAL = ("create_henkan", "add_input", "add_output", "bunkatsu_core", "check_henkan_riyuu")

SHORI_BUNKATSU = "LOT_HENKAN.BUNKATSU"
SHORI_TOUGOU = "LOT_HENKAN.TOUGOU"


def check_henkan_riyuu(shubetsu: str, riyuu_kbn: str | None) -> str:
    """分割・統合の理由（HENKAN_RIYUU_KBN）を確かめる。分割＝一部リワーク／サンプル抜き取り／出荷単位調整／その他、
    統合＝出荷単位調整／その他。例外: HENKAN_RIYUU_FUSEI（未指定・種別に合わない値）"""
    ok = HENKAN_RIYUU_BY_SHUBETSU.get(shubetsu, [])
    if riyuu_kbn not in ok:
        raise GyoumuError("HENKAN_RIYUU_FUSEI", shubetsu=label("HENKAN_SHUBETSU_KBN", shubetsu),
                          eraberu="／".join(label("HENKAN_RIYUU_KBN", x) for x in ok), riyuu_kbn=riyuu_kbn)
    return riyuu_kbn


async def create_henkan(db: Database, user: str, shori: str, *, houjin_id: int, kyoten: dict, shubetsu: str,
                        jisseki_id: int | None = None, torikeshi_taishou_id: int | None = None,
                        riyuu_kbn: str | None = None, now: datetime | None = None) -> dict:
    """T_LOT_HENKAN を確定で1行作る。riyuu_kbn＝HENKAN_RIYUU_KBN（分割・統合の理由。それ以外は None）。
    戻り値: {'lot_henkan_id', 'lot_henkan_no'}"""
    now = now or utcnow()
    no = await next_doc_no(db, "T_LOT_HENKAN", "lot_henkan_no", "LT", kyoten, now)
    hid = await insert(db, "T_LOT_HENKAN", {
        "houjin_id": houjin_id, "lot_henkan_no": no, "henkan_shubetsu_kbn": shubetsu, "joutai_kbn": "CONFIRMED",
        "koutei_jisseki_id": jisseki_id, "torikeshi_taishou_lot_henkan_id": torikeshi_taishou_id,
        "henkan_riyuu_kbn": riyuu_kbn, "hassei_nichiji": now}, user, shori)
    return {"lot_henkan_id": hid, "lot_henkan_no": no}


async def add_input(db, user, shori, henkan_id, lot, qty) -> int:
    return await insert(db, "T_LOT_HENKAN_NYUURYOKU", {"lot_henkan_id": henkan_id, "lot_id": lot["lot_id"],
                                                       "hinmoku_id": lot["hinmoku_id"], "tounyuu_suuryou": D(qty)},
                        user, shori)


async def add_output(db, user, shori, henkan_id, lot, qty, kbn, rank_cd=None) -> int:
    return await insert(db, "T_LOT_HENKAN_SHUTSURYOKU", {"lot_henkan_id": henkan_id, "lot_id": lot["lot_id"],
                                                         "hinmoku_id": lot["hinmoku_id"], "sanshutsu_suuryou": D(qty),
                                                         "shutsuryoku_kbn": kbn, "rank_cd": rank_cd}, user, shori)


async def bunkatsu_core(db: Database, user: str, shori: str, lot: dict, kiridashi: list, *,
                        jisseki_id: int | None = None, hinshitsu: str | None = None, basho_id: int | None = None,
                        shutsuryoku_kbn: str | None = None, koutei_joutai: str | None = None,
                        riyuu_kbn: str | None = None, now: datetime | None = None) -> tuple[dict, list[dict]]:
    """分割の本体（検証は呼び出し側）。呼び出し側のトランザクション内で使う。
    新しいロットは戻り先・復帰先を受け継がない（リワーク中のロットは分割しない。工程の完了で切り出す不良は新しい不合格の
    ロット。DESIGN_NOTES 206）。

    戻り値: (henkan {'lot_henkan_id','lot_henkan_no'}, 新ロットの list)
    """
    now = now or utcnow()
    qs = [D(q) for q in kiridashi]
    total = sum(qs, Decimal(0))
    kyoten = await get_kyoten(db, kyoten_id=lot["shozai_kyoten_id"])
    h = await create_henkan(db, user, shori, houjin_id=lot["shoyuu_houjin_id"], kyoten=kyoten, shubetsu="SPLIT",
                            jisseki_id=jisseki_id, riyuu_kbn=riyuu_kbn, now=now)
    await add_input(db, user, shori, h["lot_henkan_id"], lot, total)
    await add_ukeharai(db, user, shori, lot_id=lot["lot_id"], houjin_id=lot["shoyuu_houjin_id"],
                       hinmoku_id=lot["hinmoku_id"], kyoten_id=lot["shozai_kyoten_id"], kbn="INPUT", suuryou=-total,
                       src_kbn="LOT_HENKAN", src_id=h["lot_henkan_id"], now=now)
    nokori = D(lot["genzai_suuryou"]) - total
    await lot_koushin(db, user, shori, lot["lot_id"], {"genzai_suuryou": nokori})
    kj = koutei_joutai if koutei_joutai is not None else (
        "WAIT" if lot["koutei_joutai_kbn"] == "RUN" else lot["koutei_joutai_kbn"])
    news = []
    for q in qs:
        nl = await create_lot(db, user, shori, houjin_id=lot["shoyuu_houjin_id"], hinmoku_id=lot["hinmoku_id"],
                              suuryou=q, tani=lot["tani"], kyoten=kyoten, hakkou_kbn="OUTPUT",
                              butsuri=lot["butsuri_joutai_kbn"], hinshitsu=hinshitsu or lot["hinshitsu_joutai_kbn"],
                              seihin_bop_id=lot["seihin_bop_id"], usage_id=lot["genzai_bop_shiyou_kasho_id"],
                              step_id=lot["genzai_koutei_group_step_id"], koutei_joutai=kj,
                              basho_id=basho_id if basho_id is not None else lot["shozai_hokan_basho_id"],
                              gaibu_shiji_no=lot["gaibu_shiji_no"], youto=lot["youto_kbn"],
                              seizou_shiji_id=lot["seizou_shiji_id"], **hikitsugi(lot), now=now)
        await add_output(db, user, shori, h["lot_henkan_id"], nl, q, shutsuryoku_kbn or "GOOD")
        await add_ukeharai(db, user, shori, lot_id=nl["lot_id"], houjin_id=nl["shoyuu_houjin_id"],
                           hinmoku_id=nl["hinmoku_id"], kyoten_id=nl["shozai_kyoten_id"], kbn="OUTPUT", suuryou=q,
                           src_kbn="LOT_HENKAN", src_id=h["lot_henkan_id"], now=now)
        if nl["genzai_koutei_group_step_id"]:
            await add_rireki(db, user, shori, lot=nl, usage_id=nl["genzai_bop_shiyou_kasho_id"],
                             step_id=nl["genzai_koutei_group_step_id"], jishou="ARRIVE",
                             kyoten_id=nl["shozai_kyoten_id"], jisseki_id=jisseki_id, now=now)
        news.append(nl)
    return h, news


def _check_lot_usable(lot: dict, kyoten_cd: str | None = None):
    if lot["butsuri_joutai_kbn"] not in ("WIP", "STOCK"):
        raise GyoumuError("LOT_SHIYOU_FUKA", joutai=label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"]))
    if lot["koutei_joutai_kbn"] == "RUN":
        raise GyoumuError("LOT_SHIYOU_FUKA", joutai="着手中")
    if lot["horyuu_flg"]:
        raise GyoumuError("HORYUU_LOT_SOUSA_FUKA")
    if e := buzai_shiyou_chuu(lot):
        raise e
    if kyoten_cd and lot["shozai_kyoten_cd"] != kyoten_cd:
        raise GyoumuError("SHOZAI_CHIGAI", kyoten_mei=lot["shozai_kyoten_mei"])


async def bunkatsu(db: Database, user: str, genpinhyo_no: str, kiridashi_suuryou: list, kyoten_cd: str | None = None, *,
                   henkan_riyuu_kbn: str, shukka_meisai_id: int | None = None) -> dict:
    """ロットを分割する（元ロットを残し、切り出し分だけ新しい現品票を発行）。

    引数: genpinhyo_no＝元ロット、kiridashi_suuryou＝切り出す数量の list（例 [100, 50]）、kyoten_cd＝操作した拠点、
          henkan_riyuu_kbn＝分割の理由（REWORK 一部リワーク／SAMPLE サンプル抜き取り／SHIP_UNIT 出荷単位調整／OTHER その他）。
          T_LOT_HENKAN.HENKAN_RIYUU_KBN に記録する。shukka_meisai_id＝倉庫のピッキングで切り出すときの出荷明細（souko.picking が
          渡す。その明細の受注の出荷準備中の引当は切り出す側として数える）
    条件: 元ロットが仕掛中か在庫、着手中でない、保留中でない、リワーク中でない（REWORK_CHUU。DESIGN_NOTES 206）。切り出し合計 < 元の数量（元に残す数量が要る）。
          受注の引当は元のロットに残るので、元に残す数量は（引当中＋受注の出荷準備中）以上（HIKIATE_ZUMI）
    記録: T_LOT_HENKAN（分割・確定）、入力1行（元ロット×合計）、出力（新ロットごと）、新しい T_LOT と発行履歴（産出時発行）、
          T_LOT_UKEHARAI（元ロット 投入−合計、新ロット 産出＋）、T_LOT_KOUTEI_RIREKI（新ロットの到着）。
          新しいロットは元ロットの製造日・使用期限を引き継ぐ（DESIGN_NOTES 170）。登録処理は LOT_HENKAN.BUNKATSU
          （ピッキングで切り出すとき＝shukka_meisai_id ありは SOUKO.PICKING。henkan_torikeshi の対象外。DESIGN_NOTES 226）
    戻り値: {'lot_henkan_no', 'lot_henkan_id', 'moto_lot': lot_summary, 'shin_lots': [lot_summary]}
    例外: HENKAN_RIYUU_FUSEI, SUURYOU_FUSEI, BUNKATSU_SUURYOU_FUSEI, HORYUU_LOT_SOUSA_FUKA, LOT_SHIYOU_FUKA, SHOZAI_CHIGAI,
          HIKIATE_ZUMI, REWORK_CHUU
    """
    check_henkan_riyuu("SPLIT", henkan_riyuu_kbn)
    qs = [D(q) for q in kiridashi_suuryou]
    if not qs or any(q <= 0 for q in qs):
        raise GyoumuError("SUURYOU_FUSEI", suuryou=kiridashi_suuryou)
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        _check_lot_usable(lot, kyoten_cd)
        if lot["modorisaki_koutei_group_step_id"] or lot["fukkisaki_koutei_group_step_id"]:   # DESIGN_NOTES 206
            raise GyoumuError("REWORK_CHUU", genpinhyo_no=genpinhyo_no, sousa="分割")
        total = sum(qs, Decimal(0))
        if total >= D(lot["genzai_suuryou"]):
            raise GyoumuError("BUNKATSU_SUURYOU_FUSEI", goukei=total, genzai=lot["genzai_suuryou"])
        await H.check_nokori(db, lot, D(lot["genzai_suuryou"]) - total, shukka_meisai_id=shukka_meisai_id)
        shori = "SOUKO.PICKING" if shukka_meisai_id else SHORI_BUNKATSU   # ピッキングの分割は取り消せない（DESIGN_NOTES 226）
        h, news = await bunkatsu_core(db, user, shori, lot, qs, riyuu_kbn=henkan_riyuu_kbn)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[lot["lot_id"]])
        moto = await get_lot(db, lot_id=lot["lot_id"])
    return {"lot_henkan_no": h["lot_henkan_no"], "lot_henkan_id": h["lot_henkan_id"], "moto_lot": lot_summary(moto),
            "shin_lots": [lot_summary(x) for x in news]}


# 統合の混載規則（列, 違うときの理由）。tougou と tougou_kenshou で共用する。
KONSAI_RULES = [("shoyuu_houjin_id", "所有法人が違います"), ("hinmoku_id", "品目が違います"),
                ("seihin_bop_id", "製品BOPの版が違います"), ("hinshitsu_joutai_kbn", "品質状態が違います"),
                ("shozai_kyoten_id", "所在拠点が違います"), ("genzai_bop_shiyou_kasho_id", "工程の位置が違います"),
                ("genzai_koutei_group_step_id", "工程の位置が違います"), ("butsuri_joutai_kbn", "物理状態が違います"),
                ("youto_kbn", "用途が違います")]   # 用途は DESIGN_NOTES 197


def _check_rework_nashi(lot: dict):
    """リワーク中（戻り先・復帰先がある）のロットは統合しない（DESIGN_NOTES 197）。"""
    if lot["modorisaki_koutei_group_step_id"] or lot["fukkisaki_koutei_group_step_id"]:
        raise GyoumuError("KONSAI_FUKA", riyuu=f"{lot['genpinhyo_no']} はリワーク中です（復帰先まで1ロットで流します）")


async def tougou(db: Database, user: str, genpinhyo_nos: list[str], kyoten_cd: str | None = None, *,
                 henkan_riyuu_kbn: str) -> dict:
    """複数のロットを1つに統合する（入力ロットは全量消費、新しい現品票を1枚発行）。

    引数: henkan_riyuu_kbn＝統合の理由（SHIP_UNIT 出荷単位調整／OTHER その他）。T_LOT_HENKAN.HENKAN_RIYUU_KBN に記録する

    混載規則: 所有法人・品目・製品BOP（版）・品質状態・所在拠点・現在の使用箇所とステップ・物理状態・用途が一致すること。
             どれも保留中・着手中・リワーク中（戻り先・復帰先がある）でないこと。受注の引当（引当中・出荷準備中）が無いこと（入力ロットは全量消費するので、
             引当があれば HIKIATE_ZUMI。先に受注の引当を外す）。
    記録: T_LOT_HENKAN（統合）、入力（各ロット全量）、出力（新ロット1）、受払（投入−／産出＋）、新ロットの到着。
          新しいロットの製造日は入力のうち最も古いもの、使用期限は最も早いもの（期限なしは数えない。DESIGN_NOTES 170）
    戻り値: {'lot_henkan_no','lot_henkan_id','shin_lot': lot_summary,'moto_lots':[lot_summary]}
    例外: HENKAN_RIYUU_FUSEI、KONSAI_FUKA（どの条件が違うかを riyuu に入れる）、HORYUU_LOT_SOUSA_FUKA、LOT_SHIYOU_FUKA、
          HIKIATE_ZUMI
    """
    check_henkan_riyuu("MERGE", henkan_riyuu_kbn)
    if len(genpinhyo_nos) < 2 or len(set(genpinhyo_nos)) != len(genpinhyo_nos):
        raise GyoumuError("KONSAI_FUKA", riyuu="異なる現品票を2枚以上指定してください")
    async with db.transaction():
        lots = [await get_lot(db, n) for n in genpinhyo_nos]
        for lt in lots:
            _check_lot_usable(lt, kyoten_cd)
            _check_rework_nashi(lt)
            await H.check_nashi(db, lt)
        base = lots[0]
        for col, msg in KONSAI_RULES:
            if any(lt[col] != base[col] for lt in lots[1:]):
                raise GyoumuError("KONSAI_FUKA", riyuu=msg)
        now = utcnow()
        kyoten = await get_kyoten(db, kyoten_id=base["shozai_kyoten_id"])
        h = await create_henkan(db, user, SHORI_TOUGOU, houjin_id=base["shoyuu_houjin_id"], kyoten=kyoten,
                                shubetsu="MERGE", riyuu_kbn=henkan_riyuu_kbn, now=now)
        total = Decimal(0)
        for lt in lots:
            q = D(lt["genzai_suuryou"])
            total += q
            await add_input(db, user, SHORI_TOUGOU, h["lot_henkan_id"], lt, q)
            await add_ukeharai(db, user, SHORI_TOUGOU, lot_id=lt["lot_id"], houjin_id=lt["shoyuu_houjin_id"],
                               hinmoku_id=lt["hinmoku_id"], kyoten_id=lt["shozai_kyoten_id"], kbn="INPUT", suuryou=-q,
                               src_kbn="LOT_HENKAN", src_id=h["lot_henkan_id"], now=now)
            await lot_koushin(db, user, SHORI_TOUGOU, lt["lot_id"], {"genzai_suuryou": 0, "butsuri_joutai_kbn": "CONSUMED"})
        seizou, kigen = seizou_kigen_matome(lots)   # 製造日は最も古いもの、期限は最も早いもの（DESIGN_NOTES 170）
        nl = await create_lot(db, user, SHORI_TOUGOU, houjin_id=base["shoyuu_houjin_id"], hinmoku_id=base["hinmoku_id"],
                              suuryou=total, tani=base["tani"], kyoten=kyoten, hakkou_kbn="OUTPUT",
                              butsuri=base["butsuri_joutai_kbn"], hinshitsu=base["hinshitsu_joutai_kbn"],
                              seihin_bop_id=base["seihin_bop_id"], usage_id=base["genzai_bop_shiyou_kasho_id"],
                              step_id=base["genzai_koutei_group_step_id"], koutei_joutai=base["koutei_joutai_kbn"],
                              basho_id=base["shozai_hokan_basho_id"], youto=base["youto_kbn"],
                              gaibu_shiji_no=base["gaibu_shiji_no"] if all(
                                  lt["gaibu_shiji_no"] == base["gaibu_shiji_no"] for lt in lots) else None,
                              seizou_shiji_id=base["seizou_shiji_id"] if all(   # 混載の規則には入れない（DESIGN_NOTES 162）
                                  lt["seizou_shiji_id"] == base["seizou_shiji_id"] for lt in lots) else None,
                              seizou_bi=seizou, shiyou_kigen_bi=kigen, now=now)
        await add_output(db, user, SHORI_TOUGOU, h["lot_henkan_id"], nl, total, "GOOD")
        await add_ukeharai(db, user, SHORI_TOUGOU, lot_id=nl["lot_id"], houjin_id=nl["shoyuu_houjin_id"],
                           hinmoku_id=nl["hinmoku_id"], kyoten_id=nl["shozai_kyoten_id"], kbn="OUTPUT", suuryou=total,
                           src_kbn="LOT_HENKAN", src_id=h["lot_henkan_id"], now=now)
        if nl["genzai_koutei_group_step_id"]:
            await add_rireki(db, user, SHORI_TOUGOU, lot=nl, usage_id=nl["genzai_bop_shiyou_kasho_id"],
                             step_id=nl["genzai_koutei_group_step_id"], jishou="ARRIVE",
                             kyoten_id=nl["shozai_kyoten_id"], now=now)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[lt["lot_id"] for lt in lots] + [nl["lot_id"]])
        moto = [await get_lot(db, lot_id=lt["lot_id"]) for lt in lots]
    return {"lot_henkan_no": h["lot_henkan_no"], "lot_henkan_id": h["lot_henkan_id"], "shin_lot": lot_summary(nl),
            "moto_lots": [lot_summary(x) for x in moto]}


async def suuryou_icchi_kenshou(db: Database, lot_henkan_id: int) -> dict:
    """ロット変換の数量一致を確かめる（分割・統合では 入力合計＝出力合計 かつ 品目が同じ であること）。

    戻り値: {'ok': bool, 'henkan_shubetsu_kbn', 'nyuuryoku_goukei': Decimal, 'shutsuryoku_goukei': Decimal,
             'hinmoku_icchi': bool, 'taishou': bool（分割・統合なら True。他の種別は数量が変わってよいので ok=True）}
    """
    h = await one(db, "SELECT * FROM T_LOT_HENKAN WHERE lot_henkan_id = $1 AND sakujo_flg = 0", [lot_henkan_id])
    if not h:
        raise GyoumuError("MASTER_NASHI", taishou="ロット変換", cd=lot_henkan_id)
    i = await one(db, "SELECT COALESCE(sum(tounyuu_suuryou),0) AS s, array_agg(DISTINCT hinmoku_id) AS h "
                      "FROM T_LOT_HENKAN_NYUURYOKU WHERE lot_henkan_id = $1 AND sakujo_flg = 0", [lot_henkan_id])
    o = await one(db, "SELECT COALESCE(sum(sanshutsu_suuryou),0) AS s, array_agg(DISTINCT hinmoku_id) AS h "
                      "FROM T_LOT_HENKAN_SHUTSURYOKU WHERE lot_henkan_id = $1 AND sakujo_flg = 0", [lot_henkan_id])
    taishou = h["henkan_shubetsu_kbn"] in ("SPLIT", "MERGE")
    hin = str(i["h"]) == str(o["h"])
    ok = (not taishou) or (D(i["s"]) == D(o["s"]) and hin)
    return {"ok": ok, "henkan_shubetsu_kbn": h["henkan_shubetsu_kbn"], "nyuuryoku_goukei": D(i["s"]),
            "shutsuryoku_goukei": D(o["s"]), "hinmoku_icchi": hin, "taishou": taishou}


async def tougou_kenshou(db: Database, genpinhyo_nos: list[str], kyoten_cd: str | None = None) -> dict:
    """統合の前に、スキャンした現品票の並びを tougou と同じ規則で確かめる（何も記録しない。統合画面で1枚読むたびに呼ぶ）。

    1枚目を基準にし、各ロットについて「使えるか」（仕掛中か在庫・着手中でない・保留中でない・所在＝kyoten_cd）と
    混載規則（所有法人・品目・製品BOP（版）・品質状態・所在拠点・現在の使用箇所とステップ・物理状態・用途が1枚目と一致、
    リワーク中でない）を見る。
    同じ現品票を2回読んだら、2回目の行の error を KONSAI_FUKA（同じ現品票をすでに読みました）にする。
    戻り値: {'ok': bool（2枚以上で、どのロットにも error が無い）, 'goukei': Decimal（error の無いロットの合計）, 'tani',
             'lots': [lot_summary＋{'seihin_bop_id','bop_itm_cd','bop_han','step_no','koutei_mei','koutei_group_mei',
                                    'error': None | GyoumuError.to_dict()}]}
    例外: LOT_NASHI（読んだ番号のロットが無い）
    """
    lots = [await get_lot(db, n) for n in genpinhyo_nos]
    base = lots[0] if lots else None
    out, seen, goukei = [], set(), Decimal(0)
    for i, lt in enumerate(lots):
        err = None
        try:
            if lt["genpinhyo_no"] in seen:
                raise GyoumuError("KONSAI_FUKA", riyuu="同じ現品票をすでに読みました")
            _check_lot_usable(lt, kyoten_cd)
            _check_rework_nashi(lt)
            await H.check_nashi(db, lt)
            if i > 0:
                for col, msg in KONSAI_RULES:
                    if lt[col] != base[col]:
                        raise GyoumuError("KONSAI_FUKA", riyuu=msg)
        except GyoumuError as ge:
            err = ge.to_dict()
        seen.add(lt["genpinhyo_no"])
        row = lot_summary(lt)
        row.update({"seihin_bop_id": lt["seihin_bop_id"], "bop_itm_cd": None, "bop_han": None, "step_no": None,
                    "koutei_mei": None, "koutei_group_mei": None, "error": err})
        if lt["seihin_bop_id"]:
            b = await one(db, "SELECT i.itm_cd, i.sub1, b.han FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                              "WHERE b.seihin_bop_id = $1", [lt["seihin_bop_id"]])
            if b:
                row["bop_itm_cd"] = f"{b['itm_cd']} {b['sub1'] or ''}".strip()
                row["bop_han"] = b["han"]
        if lt["genzai_bop_shiyou_kasho_id"] and lt["genzai_koutei_group_step_id"]:
            si = await step_info(db, lt["genzai_bop_shiyou_kasho_id"], lt["genzai_koutei_group_step_id"])
            row.update({"step_no": si["step_no"], "koutei_mei": si["koutei_mei"], "koutei_group_mei": si["koutei_group_mei"]})
        if err is None:
            goukei += D(lt["genzai_suuryou"])
        out.append(row)
    ok = len(out) >= 2 and all(r["error"] is None for r in out)
    return {"ok": ok, "goukei": goukei, "tani": base["tani"] if base else None, "lots": out}


# ---------------------------------------------------------------------------
# 分割・統合の取消（DESIGN_NOTES 226）
# ---------------------------------------------------------------------------
SHORI_TORIKESHI = "LOT_HENKAN.TORIKESHI"
# 取り消せる変換の登録処理（人が分割・統合画面で行ったもの）。工程実績の中の分割（不良の切り出し）・ピッキングの分割は対象外
TORIKESHI_TAISHOU_SHORI = (SHORI_BUNKATSU, SHORI_TOUGOU)


async def henkan_torikeshi(db: Database, user: str, lot_henkan_no: str, *, riyuu: str) -> dict:
    """人が行った分割・統合（bunkatsu・tougou）を取り消す（DESIGN_NOTES 226）。

    分割の取消：切り出したロットがどれも手付かず（数量＝切り出した数量・後の取引に使っていない・品質と保留が元のロットと同じ）
      で、元のロットも分割の後に使っていなければ、切り出した数量を元のロットに戻し、切り出したロットを無効（数量0・論理削除）にする。
    統合の取消：統合したロットが手付かず（数量＝合計・後の取引に使っていない・保留でない）なら、入力の各ロットを統合の前の数量と
      物理状態に戻し、統合したロットを無効にする。
    対象外（TORIKESHI_FUKA）：工程実績の中の分割（完了の取消で戻す）・倉庫のピッキングで切り出した分割（出荷準備の取消・出荷の
      取消で戻す）・取消の変換・取り消し済みの変換。月次締めは見ない（打ち消しは取消の日時。完了の取消と同じ）。
    記録: 取消のロット変換（TORIKESHI_TAISHOU_LOT_HENKAN_ID＝元の変換、TORIKESHI_RIYUU＝理由）、打ち消しの T_LOT_UKEHARAI
          （発生元＝取消の変換）。元の変換＝取消（系譜・トレースから外れる）。無効にしたロットを指す処置前の不適合・保留・
          検査結果・使用期限の変更履歴・棚卸の明細は完了の取消と同じに片付ける（DESIGN_NOTES 201）。受注の引当は自動で外す。
    戻り値: {'lot_henkan_no','torikeshi_lot_henkan_no','henkan_shubetsu_kbn','lots': [lot_summary]（戻したロット）,
             'mukou_lots': [現品票番号]（無効にしたロット）,'jidou_kaijo': [..]}
    例外: TORIKESHI_RIYUU_NASHI, MASTER_NASHI, TORIKESHI_FUKA, TORIKESHI_ATO_SHIYOU, TORIKESHI_SHOCHI_ZUMI
    """
    riyuu = T.riyuu_ni(riyuu)
    async with db.transaction():
        h = await one(db, "SELECT * FROM T_LOT_HENKAN WHERE lot_henkan_no = $1 AND sakujo_flg = 0", [lot_henkan_no])
        if not h:
            raise GyoumuError("MASTER_NASHI", taishou="ロット変換", cd=lot_henkan_no)
        sb = h["henkan_shubetsu_kbn"]
        mei = label("HENKAN_SHUBETSU_KBN", sb) if sb in ("SPLIT", "MERGE") else "ロット変換"

        def fuka(r: str):
            return GyoumuError("TORIKESHI_FUKA", torihiki=mei, no=lot_henkan_no, riyuu=r)
        if h["torikeshi_taishou_lot_henkan_id"] is not None:
            raise fuka("取消の変換です")
        if h["joutai_kbn"] != "CONFIRMED":
            raise fuka(f"{label('T_LOT_HENKAN.JOUTAI_KBN', h['joutai_kbn'])}です")
        if sb not in ("SPLIT", "MERGE") or h["koutei_jisseki_id"]:
            raise fuka("工程実績の中の変換です（工程実績入力で完了を取り消してください）")
        hid, since = h["lot_henkan_id"], h["hassei_nichiji"]
        ins = await db.query("SELECT * FROM T_LOT_HENKAN_NYUURYOKU WHERE lot_henkan_id = $1 AND sakujo_flg = 0 "
                             "ORDER BY lot_henkan_nyuuryoku_id", [hid])
        outs = await db.query("SELECT * FROM T_LOT_HENKAN_SHUTSURYOKU WHERE lot_henkan_id = $1 AND sakujo_flg = 0 "
                              "ORDER BY lot_henkan_shutsuryoku_id", [hid])
        out_ids = [o["lot_id"] for o in outs]
        # ピッキングの分割（配分・出荷準備で作った出荷明細が切り出したロットへ付け替えてある。移行前のものは登録処理が分割のまま）
        picking = await one(db, """SELECT s.shukka_no FROM T_SHUKKA_MEISAI m JOIN T_SHUKKA s ON s.shukka_id = m.shukka_id
                                    WHERE m.lot_id = ANY($1::bigint[]) AND m.sakujo_flg = 0
                                      AND m.touroku_shori IN ('SOUKO.HAIBUN', 'JUCHU.SHUKKA_JUNBI') LIMIT 1""",
                                [int_array(out_ids)])
        if h["touroku_shori"] not in TORIKESHI_TAISHOU_SHORI or picking:
            raise fuka("出荷のピッキングで切り出した分割です（出荷準備の配分を取り消すか、出荷を取り消してください）"
                       if h["touroku_shori"] == "SOUKO.PICKING" or picking else "分割・統合の画面で行った変換ではありません")
        own = [r["lot_koutei_rireki_id"] for r in await db.query(
            """SELECT lot_koutei_rireki_id FROM T_LOT_KOUTEI_RIREKI WHERE lot_id = ANY($1::bigint[]) AND jishou_kbn = 'ARRIVE'
                AND touroku_shori = $2 AND hassei_nichiji = $3::timestamptz AND sakujo_flg = 0""",
            [int_array(out_ids), h["touroku_shori"], since])]
        in_lots = [await get_lot(db, lot_id=i["lot_id"]) for i in ins]
        out_lots = []
        for o in outs:
            ol = await one(db, LOT_SELECT.replace("WHERE l.sakujo_flg = 0", "WHERE 1 = 1") + " AND l.lot_id = $1",
                           [o["lot_id"]])
            if ol["sakujo_flg"]:
                raise fuka(f"ロット {ol['genpinhyo_no']} はもう無効です")
            await T.tomeru(db, ol, since, mei, henkan_ids=[hid], rireki_ids=own)
            if D(ol["genzai_suuryou"]) != D(o["sanshutsu_suuryou"]):
                raise fuka(f"ロット {ol['genpinhyo_no']} の数量が{mei}のときと違います")
            if ol["horyuu_flg"]:
                raise fuka(f"ロット {ol['genpinhyo_no']} が保留中です（先に保留を解除してください）")
            out_lots.append(ol)
        for il in in_lots:
            await T.tomeru(db, il, since, mei, henkan_ids=[hid], rireki_ids=own)
        if sb == "SPLIT":
            moto = in_lots[0]
            for ol in out_lots:
                if ol["hinshitsu_joutai_kbn"] != moto["hinshitsu_joutai_kbn"]:
                    raise fuka(f"ロット {ol['genpinhyo_no']} の品質（{label('HINSHITSU_JOUTAI_KBN', ol['hinshitsu_joutai_kbn'])}）"
                               f"が元のロット {moto['genpinhyo_no']} と違います")
        else:
            for il, i in zip(in_lots, ins):
                if D(il["genzai_suuryou"]) != 0 or il["butsuri_joutai_kbn"] != "CONSUMED":
                    raise fuka(f"ロット {il['genpinhyo_no']} が{mei}のときのままではありません")
        await T.futekigou_kakunin(db, out_ids)
        now = utcnow()
        kyoten = await get_kyoten(db, kyoten_id=in_lots[0]["shozai_kyoten_id"])
        c = await create_henkan(db, user, SHORI_TORIKESHI, houjin_id=h["houjin_id"], kyoten=kyoten, shubetsu=sb,
                                torikeshi_taishou_id=hid, now=now)
        await update(db, "T_LOT_HENKAN", c["lot_henkan_id"], {"torikeshi_riyuu": riyuu}, user, SHORI_TORIKESHI)
        mukou = set(out_ids) - {i["lot_id"] for i in ins}
        out_butsuri = out_lots[0]["butsuri_joutai_kbn"] if out_lots else None
        for u in await db.query("SELECT * FROM T_LOT_UKEHARAI WHERE hasseimoto_shubetsu_kbn = 'LOT_HENKAN' "
                                "AND hasseimoto_id = $1 AND sakujo_flg = 0 ORDER BY lot_ukeharai_id", [hid]):
            await add_ukeharai(db, user, SHORI_TORIKESHI, lot_id=u["lot_id"], houjin_id=u["shoyuu_houjin_id"],
                               hinmoku_id=u["hinmoku_id"], kyoten_id=u["kyoten_id"], kbn=u["ukeharai_kbn"],
                               suuryou=-D(u["zougen_suuryou"]), src_kbn="LOT_HENKAN", src_id=c["lot_henkan_id"], now=now)
            ul = await one(db, "SELECT genzai_suuryou, butsuri_joutai_kbn FROM T_LOT WHERE lot_id = $1", [u["lot_id"]])
            vals = {"genzai_suuryou": D(ul["genzai_suuryou"]) - D(u["zougen_suuryou"])}
            if u["lot_id"] in mukou:
                vals["sakujo_flg"] = 1
            elif sb == "MERGE" and ul["butsuri_joutai_kbn"] == "CONSUMED":   # 統合の入力は統合の前の物理状態（＝出力と同じ）へ
                vals["butsuri_joutai_kbn"] = out_butsuri
            await lot_koushin(db, user, SHORI_TORIKESHI, u["lot_id"], vals)
        await update(db, "T_LOT_HENKAN", hid, {"joutai_kbn": "CANCELLED"}, user, SHORI_TORIKESHI)
        await T.mukou_katazuke(db, user, SHORI_TORIKESHI, sorted(mukou), now)
        all_ids = [i["lot_id"] for i in ins] + out_ids
        kaijo = await H.seiri(db, user, SHORI_TORIKESHI, all_ids, f"{mei}の取消（{lot_henkan_no}）", now)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=all_ids)
        lots = [lot_summary(await get_lot(db, lot_id=i["lot_id"])) for i in ins]
    return {"lot_henkan_no": lot_henkan_no, "torikeshi_lot_henkan_no": c["lot_henkan_no"], "henkan_shubetsu_kbn": sb,
            "lots": lots, "mukou_lots": [ol["genpinhyo_no"] for ol in out_lots if ol["lot_id"] in mukou],
            "jidou_kaijo": kaijo}
