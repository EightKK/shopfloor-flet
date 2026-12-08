"""取消の共通部品（services 内部用。UI からは使わない）。判断は docs/DESIGN_NOTES.md 222〜226。

取消は「元の記録を残し、打ち消す記録を足す」。出荷・受入・移動・分割統合の取消（idou.py・souko.py・lot_henkan.py）が使う。
完了の取消（koutei_jisseki.kanryou_torikeshi）にも同じ考えの部品（_downstream_used、無効にしたロットの片付け）があるが、
あちらは触らずに同じ規則をここに持つ（まとめるのは別の作業）。

- riyuu_ni      … 取消の理由（必須。空なら TORIKESHI_RIYUU_NASHI）
- ato_shiyou    … ロットが取引の後に使われたか（使った取引の種類・番号・次にすること）。tomeru で止める
- futekigou_kakunin・mukou_katazuke … 無効にする（数量0・論理削除する）ロットの不適合・保留・検査結果・使用期限の変更履歴・
                  棚卸の明細を、完了の取消と同じに扱う（DESIGN_NOTES 198・201）
- shime_kakunin … 取引が締めた月に入っていれば止める（移動の取消。DESIGN_NOTES 225）
- kakunin       … 取消を試して何も残さずに戻す（画面の確認用）
"""
from __future__ import annotations

from datetime import datetime

from genpin.db.base import Database, one, update
from genpin.schema.codes import label
from ._common import int_array
from .errors import GyoumuError
from ._lot_joutai import lot_koushin

_INTERNAL = ("riyuu_ni", "ato_shiyou", "tomeru", "futekigou_kakunin", "mukou_katazuke", "shime_kakunin", "kakunin")


def riyuu_ni(riyuu: str | None) -> str:
    """取消の理由（前後の空白を除く）。空なら TORIKESHI_RIYUU_NASHI。"""
    r = (riyuu or "").strip() if isinstance(riyuu, str) or riyuu is None else str(riyuu).strip()
    if not r:
        raise GyoumuError("TORIKESHI_RIYUU_NASHI")
    return r


def _ids(v) -> str:
    return int_array(sorted({int(i) for i in v if i is not None}))


async def ato_shiyou(db: Database, lot_id: int, since, *, henkan_ids=(), shukka_ids=(), ukeire_ids=(), idou_ids=(),
                     rireki_ids=()) -> dict | None:
    """ロット lot_id が日時 since 以後の取引で使われたか。取消す取引そのものの記録（henkan_ids・shukka_ids・ukeire_ids・
    idou_ids・rireki_ids）は数えない。取り消した取引（取消のロット変換・取消の出荷・受入、取消の移動伝票、取消した工程実績）と
    取消の打ち消し自身も数えない。受注の引当中（HIKIATE）は数えない（使えなくなれば呼び出し側が自動で外す）。

    見るもの：工程実績（対象・一緒に加工する対象・着手中の部材）、移動伝票、出荷（準備中の出荷への配分はいつでも）、受払
    （ロット変換・出荷・不適合の廃棄・棚卸の調整など）、工程遷移履歴（引継ぎ・スキップ・リワークなど）、棚卸の明細。
    戻り値: None（使われていない）か {'nani','no','tsugi'}（nani＝取引の種類、no＝番号、tsugi＝次にすること）
    """
    p = [lot_id, since]
    r = await one(db, """SELECT j.koutei_jisseki_no, j.joutai_kbn FROM T_KOUTEI_JISSEKI j
                          WHERE j.sakujo_flg = 0 AND j.joutai_kbn <> 'CANCELLED'
                            AND ((j.lot_id = $1 AND j.chakushu_nichiji >= $2::timestamptz)
                                 OR EXISTS (SELECT 1 FROM T_KOUTEI_JISSEKI_LOT x WHERE x.koutei_jisseki_id = j.koutei_jisseki_id
                                               AND x.lot_id = $1 AND x.sakujo_flg = 0
                                               AND ((x.yakuwari_kbn = 'TARGET' AND (j.joutai_kbn IN ('STARTED','PAUSED')
                                                                                   OR x.touroku_nichiji >= $2::timestamptz))
                                                    OR (x.yakuwari_kbn = 'MATERIAL' AND j.joutai_kbn IN ('STARTED','PAUSED')))))
                          ORDER BY j.chakushu_nichiji LIMIT 1""", p)
    if r:
        tsugi = ("先に工程実績入力で着手を取り消してください。" if r["joutai_kbn"] in ("STARTED", "PAUSED")
                 else f"先に工程実績 {r['koutei_jisseki_no']} の完了を取り消してください。")
        return {"nani": "工程実績", "no": r["koutei_jisseki_no"], "tsugi": tsugi}
    r = await one(db, """SELECT idou_denpyou_no FROM T_IDOU_DENPYOU WHERE lot_id = $1 AND sakujo_flg = 0
                            AND joutai_kbn <> 'CANCELLED' AND touroku_nichiji >= $2::timestamptz
                            AND NOT (idou_denpyou_id = ANY($3::bigint[]))
                          ORDER BY touroku_nichiji DESC, idou_denpyou_id DESC LIMIT 1""", p + [_ids(idou_ids)])
    if r:
        return {"nani": "移動", "no": r["idou_denpyou_no"], "tsugi": f"先に移動 {r['idou_denpyou_no']} を取り消してください。"}
    r = await one(db, """SELECT s.shukka_no, s.joutai_kbn FROM T_SHUKKA_MEISAI m JOIN T_SHUKKA s ON s.shukka_id = m.shukka_id
                          WHERE m.lot_id = $1 AND m.sakujo_flg = 0 AND s.sakujo_flg = 0 AND s.joutai_kbn <> 'CANCELLED'
                            AND NOT (s.shukka_id = ANY($3::bigint[]))
                            AND (s.joutai_kbn = 'PREP' OR s.shukka_nichiji >= $2::timestamptz OR m.touroku_nichiji >= $2::timestamptz)
                          ORDER BY s.joutai_kbn = 'PREP' DESC, s.shukka_nichiji DESC LIMIT 1""", p + [_ids(shukka_ids)])
    if r:
        if r["joutai_kbn"] == "PREP":
            return {"nani": "出荷準備", "no": r["shukka_no"], "tsugi": f"先に出荷準備 {r['shukka_no']} の配分を取り消してください。"}
        return {"nani": "出荷", "no": r["shukka_no"], "tsugi": f"先に出荷 {r['shukka_no']} を取り消してください。"}
    r = await one(db, """SELECT u.hasseimoto_shubetsu_kbn AS kbn, h.lot_henkan_no, h.henkan_shubetsu_kbn, f.futekigou_no,
                                t.tanaoroshi_no
                           FROM T_LOT_UKEHARAI u
                           LEFT JOIN T_LOT_HENKAN h ON u.hasseimoto_shubetsu_kbn = 'LOT_HENKAN' AND h.lot_henkan_id = u.hasseimoto_id
                           LEFT JOIN T_SHUKKA s ON u.hasseimoto_shubetsu_kbn = 'SHUKKA' AND s.shukka_id = u.hasseimoto_id
                           LEFT JOIN T_FUTEKIGOU f ON u.hasseimoto_shubetsu_kbn = 'FUTEKIGOU' AND f.futekigou_id = u.hasseimoto_id
                           LEFT JOIN T_TANAOROSHI t ON u.hasseimoto_shubetsu_kbn = 'TANAOROSHI' AND t.tanaoroshi_id = u.hasseimoto_id
                          WHERE u.lot_id = $1 AND u.sakujo_flg = 0 AND u.zougen_suuryou <> 0
                            AND (u.hassei_nichiji >= $2::timestamptz OR u.touroku_nichiji >= $2::timestamptz)
                            AND u.hasseimoto_shubetsu_kbn NOT IN ('SHUKKA_TORIKESHI', 'UKEIRE_TORIKESHI', 'HAKKOU')
                            AND NOT (u.hasseimoto_shubetsu_kbn = 'LOT_HENKAN'
                                     AND (h.joutai_kbn = 'CANCELLED' OR h.torikeshi_taishou_lot_henkan_id IS NOT NULL
                                          OR h.lot_henkan_id = ANY($3::bigint[])))
                            AND NOT (u.hasseimoto_shubetsu_kbn = 'SHUKKA'
                                     AND (s.joutai_kbn = 'CANCELLED' OR s.shukka_id = ANY($4::bigint[])))
                            AND NOT (u.hasseimoto_shubetsu_kbn = 'UKEIRE' AND u.hasseimoto_id = ANY($5::bigint[]))
                          ORDER BY u.hassei_nichiji DESC, u.lot_ukeharai_id DESC LIMIT 1""",
                  p + [_ids(henkan_ids), _ids(shukka_ids), _ids(ukeire_ids)])
    if r:
        if r["kbn"] == "LOT_HENKAN":
            nani = label("HENKAN_SHUBETSU_KBN", r["henkan_shubetsu_kbn"])
            return {"nani": nani, "no": r["lot_henkan_no"], "tsugi": f"先に{nani} {r['lot_henkan_no']} を取り消してください。"}
        if r["kbn"] == "FUTEKIGOU":
            return {"nani": "不適合の処置", "no": r["futekigou_no"], "tsugi": "処置は取り消せないため、この取引も取り消せません。"}
        if r["kbn"] == "TANAOROSHI":
            return {"nani": "棚卸", "no": r["tanaoroshi_no"], "tsugi": "棚卸の調整は取り消せないため、この取引も取り消せません。"}
        return {"nani": label("HASSEIMOTO_SHUBETSU_KBN", r["kbn"]), "no": "", "tsugi": "後の取引から順に取り消してください。"}
    r = await one(db, """SELECT r.jishou_kbn FROM T_LOT_KOUTEI_RIREKI r
                           LEFT JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = r.koutei_jisseki_id
                          WHERE r.lot_id = $1 AND r.sakujo_flg = 0 AND r.jishou_kbn <> 'CANCEL'
                            AND (r.hassei_nichiji >= $2::timestamptz OR r.touroku_nichiji >= $2::timestamptz)
                            AND (j.koutei_jisseki_id IS NULL OR j.joutai_kbn <> 'CANCELLED')
                            AND NOT (r.lot_koutei_rireki_id = ANY($3::bigint[]))
                            AND r.touroku_shori NOT IN ('IDOU.TOUCHAKU')
                          ORDER BY r.hassei_nichiji DESC, r.lot_koutei_rireki_id DESC LIMIT 1""", p + [_ids(rireki_ids)])
    if r:
        nani = f"工程の移り（{label('JISHOU_KBN', r['jishou_kbn'])}）"
        return {"nani": nani, "no": "", "tsugi": "後の取引から順に取り消してください。"}
    r = await one(db, """SELECT t.tanaoroshi_no FROM T_TANAOROSHI_MEISAI m JOIN T_TANAOROSHI t ON t.tanaoroshi_id = m.tanaoroshi_id
                          WHERE m.lot_id = $1 AND m.sakujo_flg = 0 AND t.sakujo_flg = 0
                            AND (t.touroku_nichiji >= $2::timestamptz OR m.touroku_nichiji >= $2::timestamptz)
                          ORDER BY t.touroku_nichiji DESC LIMIT 1""", p)
    if r:
        return {"nani": "棚卸", "no": r["tanaoroshi_no"], "tsugi": "棚卸に入れたロットの取引は取り消せません（棚卸を確定した後も同じ）。"}
    return None


async def tomeru(db: Database, lot: dict, since, torihiki: str, **jibun) -> None:
    """ato_shiyou で使われていれば TORIKESHI_ATO_SHIYOU で止める（torihiki＝取り消す取引の名前。例「出荷」）。"""
    u = await ato_shiyou(db, lot["lot_id"], since, **jibun)
    if u:
        raise GyoumuError("TORIKESHI_ATO_SHIYOU", genpinhyo_no=lot["genpinhyo_no"], torihiki=torihiki, **u)


async def futekigou_kakunin(db: Database, lot_ids) -> list[dict]:
    """無効にするロットの不適合。処置前（起票だけ）なら戻り値に入れ（呼び出し側が mukou_katazuke で論理削除する）、処置が
    決まったものがあれば TORIKESHI_SHOCHI_ZUMI で止める（DESIGN_NOTES 198 と同じ）。"""
    if not lot_ids:
        return []
    rows = await db.query("""SELECT f.futekigou_id, f.futekigou_no, f.joutai_kbn, f.shochi_kbn, l.genpinhyo_no
                               FROM T_FUTEKIGOU f JOIN T_LOT l ON l.lot_id = f.lot_id
                              WHERE f.sakujo_flg = 0 AND f.lot_id = ANY($1::bigint[]) ORDER BY f.futekigou_id""",
                          [_ids(lot_ids)])
    for f in rows:
        if f["joutai_kbn"] != "OPEN":
            raise GyoumuError("TORIKESHI_SHOCHI_ZUMI", genpinhyo_no=f["genpinhyo_no"], futekigou_no=f["futekigou_no"],
                              shochi=label("SHOCHI_KBN", f["shochi_kbn"]))
    return rows


async def mukou_katazuke(db: Database, user: str, shori: str, lot_ids, now: datetime) -> None:
    """無効にした（数量0・論理削除した）ロットを指す記録を片付ける（完了の取消と同じ。DESIGN_NOTES 198・201）：
    処置前の不適合は論理削除、保留は解除、検査結果と明細・使用期限の変更履歴・棚卸の明細は論理削除。"""
    if not lot_ids:
        return
    arr = _ids(lot_ids)
    for f in await futekigou_kakunin(db, lot_ids):
        await update(db, "T_FUTEKIGOU", f["futekigou_id"], {"sakujo_flg": 1}, user, shori)
    await db.execute("UPDATE T_LOT_HORYUU SET kaijo_nichiji = $1, kaijosha = $2, koushinsha = $2, koushin_nichiji = $1, "
                     "koushin_shori = $3 WHERE lot_id = ANY($4::bigint[]) AND kaijo_nichiji IS NULL AND sakujo_flg = 0",
                     [now, user, shori, arr])
    for r in await db.query("SELECT * FROM T_LOT WHERE lot_id = ANY($1::bigint[]) AND horyuu_flg = 1 ORDER BY lot_id", [arr]):
        await lot_koushin(db, user, shori, r["lot_id"], {"horyuu_flg": 0}, ima=r)
    await db.execute("UPDATE T_KENSA_KEKKA_MEISAI SET sakujo_flg = 1, koushinsha = $1, koushin_nichiji = $2, "
                     "koushin_shori = $3 WHERE sakujo_flg = 0 AND kensa_kekka_id IN (SELECT kensa_kekka_id FROM "
                     "T_KENSA_KEKKA WHERE lot_id = ANY($4::bigint[]) AND sakujo_flg = 0)", [user, now, shori, arr])
    for tbl in ("T_KENSA_KEKKA", "T_LOT_KIGEN_RIREKI", "T_TANAOROSHI_MEISAI"):
        await db.execute(f"UPDATE {tbl} SET sakujo_flg = 1, koushinsha = $1, koushin_nichiji = $2, koushin_shori = $3 "
                         "WHERE lot_id = ANY($4::bigint[]) AND sakujo_flg = 0", [user, now, shori, arr])


async def shime_kakunin(db: Database, houjin_id: int, hassei, touroku, tz: str | None, torihiki: str, no: str) -> None:
    """取引（hassei＝発生日時、touroku＝登録日時）が月次締めに入っていれば TORIKESHI_SHIME_ZUMI で止める。"""
    from . import genka   # genka は idou から読むので、ここでは使うときに読む
    s = await genka.shime_zumi(db, houjin_id, genka.nengetsu(hassei, tz), touroku)
    if s:
        raise GyoumuError("TORIKESHI_SHIME_ZUMI", torihiki=torihiki, no=no, nengetsu=s["shime_nengetsu"])


class _Modosu(Exception):
    """kakunin で試した取消を戻すための例外。"""


async def kakunin(db: Database, fn) -> dict:
    """取消（fn＝引数なしの async 関数）を試し、何も残さずに戻す（トランザクションを戻す）。
    戻り値: {'kanou': bool, 'error': None | GyoumuError.to_dict(), 'kekka': 取消の戻り値 | None}"""
    box: dict = {}
    try:
        async with db.transaction():
            box["kekka"] = await fn()
            raise _Modosu()
    except _Modosu:
        return {"kanou": True, "error": None, "kekka": box.get("kekka")}
    except GyoumuError as e:
        return {"kanou": False, "error": e.to_dict(), "kekka": None}
