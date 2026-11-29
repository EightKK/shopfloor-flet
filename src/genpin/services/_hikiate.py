"""受注の引当の共通部品（services 内部用。UI からは使わない）。

受注（services/juchu.py）が作る引当（T_JUCHU_HIKIATE）を、ほかの処理から確かめる・付け替える・外すための部品。
juchu.py は souko.py を使い、souko・idou・lot_henkan・koutei_jisseki・hinshitsu・trace はこのモジュールを使う
（循環しないように、ここは他のサービスを読み込まない）。判断は docs/DESIGN_NOTES.md 120〜。

- 引当の状態：HIKIATE 引当中（ロットの空きから引く）／JUNBI 出荷準備中（出荷明細を指す。空きは出荷明細の数量で引く）／
  SHUKKA 出荷済／KAIJO 解除／JIDOU_KAIJO 自動解除（解除日時・理由つき。記録として残す）
- ロットの空き（引当できる数量）＝ 現在数量 − 引当中の合計 − 準備中の出荷（T_SHUKKA＝PREP）の出荷明細の合計
- 保護（check_*）：ほかの用途（工程への投入・統合・分割・配分・出荷・移動）が引当中の数量を割るときは HIKIATE_ZUMI で止める
- 自動解除（seiri）：保留・不合格・廃棄・棚卸・取消などでロットが使えなくなった／数量が引当を下回ったら、止めずに外して記録する
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from genpin.db.base import D, Database, insert, norm, one, update, utcnow
from ._common import int_array
from .errors import GyoumuError


async def joukyou(db: Database, lot_id: int) -> dict:
    """ロット1つの引当の状況。戻り値: {'hikiate': 引当中, 'junbi': 出荷準備中（受注の）, 'haibun': 準備中の出荷の出荷明細の合計
    （受注の出荷準備と受注なしの配分の両方）, 'juchu_no': 引当中・準備中の受注番号の1つ（無ければ None）}"""
    r = await one(db, """SELECT COALESCE(sum(h.hikiate_suuryou) FILTER (WHERE h.joutai_kbn = 'HIKIATE'), 0) AS hikiate,
                                COALESCE(sum(h.hikiate_suuryou) FILTER (WHERE h.joutai_kbn = 'JUNBI'), 0) AS junbi,
                                min(j.juchu_no) AS juchu_no
                           FROM T_JUCHU_HIKIATE h JOIN T_JUCHU_MEISAI m ON m.juchu_meisai_id = h.juchu_meisai_id
                           JOIN T_JUCHU j ON j.juchu_id = m.juchu_id
                          WHERE h.lot_id = $1 AND h.joutai_kbn IN ('HIKIATE', 'JUNBI') AND h.sakujo_flg = 0""", [lot_id])
    p = await one(db, """SELECT COALESCE(sum(x.suuryou), 0) AS q FROM T_SHUKKA_MEISAI x JOIN T_SHUKKA s ON s.shukka_id = x.shukka_id
                          WHERE x.lot_id = $1 AND x.sakujo_flg = 0 AND s.joutai_kbn = 'PREP' AND s.sakujo_flg = 0""", [lot_id])
    return {"hikiate": D(r["hikiate"]), "junbi": D(r["junbi"]), "haibun": D(p["q"]), "juchu_no": r["juchu_no"]}


async def hikiate_map(db: Database, lot_ids) -> dict[int, Decimal]:
    """ロットごとの引当中（HIKIATE）の合計。{lot_id: Decimal}（無いロットは入れない）。"""
    ids = [int(i) for i in lot_ids]
    if not ids:
        return {}
    return {r["lot_id"]: D(r["q"]) for r in await db.query(
        "SELECT lot_id, sum(hikiate_suuryou) AS q FROM T_JUCHU_HIKIATE WHERE lot_id = ANY($1::bigint[]) "
        "AND joutai_kbn = 'HIKIATE' AND sakujo_flg = 0 GROUP BY lot_id", [int_array(ids)])}


def _zumi(lot: dict, j: dict, aki: Decimal) -> GyoumuError:
    return GyoumuError("HIKIATE_ZUMI", genpinhyo_no=lot["genpinhyo_no"], juchu_no=j["juchu_no"],
                       hikiate=norm(j["hikiate"] + j["junbi"]), aki=norm(max(aki, Decimal(0))))


async def check_aki(db: Database, lot: dict, suuryou, *, yoyaku=0) -> None:
    """ロットを suuryou だけほかの用途（出荷・工程への投入）に使ってよいか。使える数量＝現在数量 − yoyaku（ほかの作業が
    読み込んだ部材の数量など）− 引当中 − 受注の出荷準備中。引当が無ければ何もしない。超えれば HIKIATE_ZUMI。"""
    j = await joukyou(db, lot["lot_id"])
    if j["hikiate"] + j["junbi"] <= 0:
        return
    aki = D(lot["genzai_suuryou"]) - D(yoyaku) - j["hikiate"] - j["junbi"]
    if D(suuryou) > aki:
        raise _zumi(lot, j, aki)


async def check_nokori(db: Database, lot: dict, nokori, *, shukka_meisai_id: int | None = None) -> None:
    """分割で元のロットに残る数量 nokori が、引当中＋受注の出荷準備中を下回らないか（引当は元のロットに残る）。
    shukka_meisai_id＝ピッキングで切り出す出荷明細（その明細の準備中の引当は切り出す側なので数えない）。"""
    j = await joukyou(db, lot["lot_id"])
    if j["hikiate"] + j["junbi"] <= 0:
        return
    mine = Decimal(0)
    if shukka_meisai_id:
        r = await one(db, "SELECT COALESCE(sum(hikiate_suuryou), 0) AS q FROM T_JUCHU_HIKIATE WHERE shukka_meisai_id = $1 "
                          "AND joutai_kbn = 'JUNBI' AND sakujo_flg = 0", [shukka_meisai_id])
        mine = D(r["q"])
    if D(nokori) < j["hikiate"] + j["junbi"] - mine:
        raise _zumi(lot, j, D(lot["genzai_suuryou"]) - (j["hikiate"] + j["junbi"] - mine))


async def check_nashi(db: Database, lot: dict, *, idou: bool = False) -> None:
    """ロットに引当中・受注の出荷準備中が1つでもあれば止める（統合・着手・引継ぎ＝ロット全量を使う。移動は idou=True で
    HIKIATE_ZUMI_IDOU）。"""
    j = await joukyou(db, lot["lot_id"])
    if j["hikiate"] + j["junbi"] <= 0:
        return
    if idou:
        raise GyoumuError("HIKIATE_ZUMI_IDOU", genpinhyo_no=lot["genpinhyo_no"], juchu_no=j["juchu_no"])
    raise _zumi(lot, j, D(lot["genzai_suuryou"]) - j["hikiate"] - j["junbi"])


# ---------------------------------------------------------------------------
# 自動解除
# ---------------------------------------------------------------------------
def lot_tsukaeru(lot: dict) -> bool:
    """引当の対象になる状態か（良品在庫：論理削除でない・物理状態＝在庫・保留でない・不合格でない・数量あり）。"""
    return (not lot.get("sakujo_flg") and lot["butsuri_joutai_kbn"] == "STOCK" and not lot["horyuu_flg"]
            and lot["hinshitsu_joutai_kbn"] != "FAIL" and D(lot["genzai_suuryou"]) > 0)


async def seiri(db: Database, user: str, shori: str, lot_ids, riyuu: str, now: datetime | None = None) -> list[dict]:
    """ロットが使えなくなった（保留・不合格・廃棄・在庫でない・論理削除）なら引当中をすべて、数量が（引当中＋準備中の出荷）を
    下回ったら足りない分だけ、引当を自動で外す（状態＝自動解除、解除日時・理由）。外す順は納期の遅い受注から。一部だけ外すときは
    元の行の数量を減らし、外した分を自動解除の行として足す。品質・棚卸などの操作は止めない。呼び出し側のトランザクション内で使う。
    戻り値: [{'juchu_no','gyou_no','genpinhyo_no','suuryou','riyuu'}]（外したもの）"""
    ids = list(dict.fromkeys(int(i) for i in lot_ids if i))
    if not ids:
        return []
    rows = await db.query("""SELECT h.juchu_hikiate_id, h.juchu_meisai_id, h.lot_id, h.hikiate_suuryou, j.juchu_no, m.gyou_no
                               FROM T_JUCHU_HIKIATE h JOIN T_JUCHU_MEISAI m ON m.juchu_meisai_id = h.juchu_meisai_id
                               JOIN T_JUCHU j ON j.juchu_id = m.juchu_id
                              WHERE h.lot_id = ANY($1::bigint[]) AND h.joutai_kbn = 'HIKIATE' AND h.sakujo_flg = 0
                              ORDER BY h.lot_id, m.nouki_bi DESC, j.juchu_no DESC, h.juchu_hikiate_id DESC""", [int_array(ids)])
    if not rows:
        return []
    now = now or utcnow()
    out = []
    by_lot: dict[int, list] = {}
    for r in rows:
        by_lot.setdefault(r["lot_id"], []).append(r)
    for lot_id, hs in by_lot.items():
        lot = await one(db, "SELECT lot_id, genpinhyo_no, genzai_suuryou, butsuri_joutai_kbn, horyuu_flg, hinshitsu_joutai_kbn, "
                            "sakujo_flg FROM T_LOT WHERE lot_id = $1", [lot_id])
        total = sum((D(h["hikiate_suuryou"]) for h in hs), Decimal(0))
        if not lot_tsukaeru(lot):
            over = total
        else:
            j = await joukyou(db, lot_id)
            over = total + j["haibun"] - D(lot["genzai_suuryou"])
        for h in hs:
            if over <= 0:
                break
            q = D(h["hikiate_suuryou"])
            x = min(q, over)
            kaijo = {"joutai_kbn": "JIDOU_KAIJO", "kaijo_nichiji": now, "kaijo_riyuu": riyuu}
            if x == q:
                await update(db, "T_JUCHU_HIKIATE", h["juchu_hikiate_id"], kaijo, user, shori)
            else:
                await update(db, "T_JUCHU_HIKIATE", h["juchu_hikiate_id"], {"hikiate_suuryou": q - x}, user, shori)
                await insert(db, "T_JUCHU_HIKIATE", {"juchu_meisai_id": h["juchu_meisai_id"], "lot_id": lot_id,
                                                     "hikiate_suuryou": x, **kaijo}, user, shori)
            over -= x
            out.append({"juchu_no": h["juchu_no"], "gyou_no": h["gyou_no"], "genpinhyo_no": lot["genpinhyo_no"],
                        "suuryou": x, "riyuu": riyuu})
    return out


# ---------------------------------------------------------------------------
# 倉庫の出荷（souko）とのつなぎ
# ---------------------------------------------------------------------------
async def tsukekae(db: Database, user: str, shori: str, shukka_meisai_id: int, lot_id: int) -> int:
    """ピッキングで切り出したとき、その出荷明細の準備中の引当を新しいロットへ付け替える。付け替えた行数を返す。"""
    n = 0
    for r in await db.query("SELECT juchu_hikiate_id FROM T_JUCHU_HIKIATE WHERE shukka_meisai_id = $1 AND joutai_kbn = 'JUNBI' "
                            "AND sakujo_flg = 0", [shukka_meisai_id]):
        await update(db, "T_JUCHU_HIKIATE", r["juchu_hikiate_id"], {"lot_id": lot_id}, user, shori)
        n += 1
    return n


async def _shukka_rows(db: Database, shukka_id: int) -> list[dict]:
    return await db.query("""SELECT h.juchu_hikiate_id, h.juchu_meisai_id, h.lot_id FROM T_JUCHU_HIKIATE h
                               JOIN T_SHUKKA_MEISAI x ON x.shukka_meisai_id = h.shukka_meisai_id
                              WHERE x.shukka_id = $1 AND h.joutai_kbn = 'JUNBI' AND h.sakujo_flg = 0
                              ORDER BY h.juchu_hikiate_id""", [shukka_id])


async def shukka_kakutei(db: Database, user: str, shori: str, shukka_id: int) -> list[int]:
    """出荷の確定：その出荷の準備中の引当を出荷済にし、受注明細の状態（残数0で完了）と受注の状態を更新する。
    戻り値: 更新した受注明細ID の list（受注から作った出荷でなければ空）"""
    rows = await _shukka_rows(db, shukka_id)
    for r in rows:
        await update(db, "T_JUCHU_HIKIATE", r["juchu_hikiate_id"], {"joutai_kbn": "SHUKKA"}, user, shori)
    ids = list(dict.fromkeys(r["juchu_meisai_id"] for r in rows))
    await joutai_koushin(db, user, shori, ids)
    return ids


async def junbi_torikeshi(db: Database, user: str, shori: str, shukka_id: int) -> list[dict]:
    """出荷準備の取消：その出荷の準備中の引当を引当中に戻す（出荷明細を外す）。戻したロットが使えなくなっていれば自動解除。
    戻り値: seiri の戻り値（自動で外したもの）"""
    rows = await _shukka_rows(db, shukka_id)
    for r in rows:
        await update(db, "T_JUCHU_HIKIATE", r["juchu_hikiate_id"], {"joutai_kbn": "HIKIATE", "shukka_meisai_id": None},
                     user, shori)
    return await seiri(db, user, shori, [r["lot_id"] for r in rows], "出荷準備の取消のときに使えないロット")


async def joutai_koushin(db: Database, user: str, shori: str, meisai_ids) -> None:
    """受注明細の状態（未完了・完了：出荷済数 ≥ 受注数で完了。打ち切り・取消は変えない）と、受注の状態（明細がすべて
    取消なら取消、すべて完了・打ち切り・取消なら完了、ほかは未完了）を数量から決め直す。"""
    ids = [int(i) for i in meisai_ids]
    if not ids:
        return
    rows = await db.query("""SELECT m.juchu_meisai_id, m.juchu_id, m.joutai_kbn, m.juchu_suuryou,
                                    COALESCE((SELECT sum(h.hikiate_suuryou) FROM T_JUCHU_HIKIATE h
                                               WHERE h.juchu_meisai_id = m.juchu_meisai_id AND h.joutai_kbn = 'SHUKKA'
                                                 AND h.sakujo_flg = 0), 0) AS shukka
                               FROM T_JUCHU_MEISAI m WHERE m.juchu_meisai_id = ANY($1::bigint[])""", [int_array(ids)])
    for r in rows:
        if r["joutai_kbn"] not in ("OPEN", "DONE"):
            continue
        new = "DONE" if D(r["shukka"]) >= D(r["juchu_suuryou"]) else "OPEN"
        if new != r["joutai_kbn"]:
            await update(db, "T_JUCHU_MEISAI", r["juchu_meisai_id"], {"joutai_kbn": new}, user, shori)
    for jid in dict.fromkeys(r["juchu_id"] for r in rows):
        ms = await db.query("SELECT joutai_kbn FROM T_JUCHU_MEISAI WHERE juchu_id = $1 AND sakujo_flg = 0", [jid])
        st = [m["joutai_kbn"] for m in ms]
        new = ("CANCELLED" if st and all(s == "CANCELLED" for s in st) else
               "DONE" if st and all(s in ("DONE", "CLOSED", "CANCELLED") for s in st) else "OPEN")
        j = await one(db, "SELECT joutai_kbn FROM T_JUCHU WHERE juchu_id = $1", [jid])
        if j["joutai_kbn"] != new:
            await update(db, "T_JUCHU", jid, {"joutai_kbn": new}, user, shori)
