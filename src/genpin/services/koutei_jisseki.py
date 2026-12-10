"""工程実績：作業リスト、ロットの読込、着手時の検証、開始、作業者追加、部材照合、中断・再開、不良、保留、完了、
行き先の決定、次の製品BOPへの引継ぎ、着手の取消、完了の取消、リワーク指示、検査結果。

画面との対応は工程実績入力画面 第3版（03〜06章）。
人・装置・時間は T_KOUTEI_JISSEKI 系に、物の変化（系譜と数量）は T_LOT_HENKAN と T_LOT_UKEHARAI に記録する。
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from genpin.db.base import D, Database, insert, norm, one, parse_ts, q2, to_local, update, utcnow
from genpin.schema.codes import CODES, label
from ._common import (LOT_SELECT, add_rireki, add_ukeharai, buzai_shiyou_chuu, create_lot, get_kyoten, get_lot, get_sagyouku,
                      get_sagyousha, group_next_steps, hinmoku_hyouji, hold_basho_id, ikisaki_kouho, ikisaki_result,
                      int_array, kansan_keisuu, kigen_gire, lot_summary, next_doc_no, q4, seizou_kigen_matome,
                      souchi_katashiki_of_koutei, step_info, step_info_many, usage_of_step, wariate)
from .errors import GyoumuError, juuyou_jun
from ._lot_joutai import lot_koushin
from . import _hikiate as H
from .lot_henkan import add_input, add_output, bunkatsu_core, create_henkan
from . import seizou_shiji, souchi

S_KAISHI = "KOUTEI_JISSEKI.KAISHI"
S_SAGYOUSHA = "KOUTEI_JISSEKI.SAGYOUSHA_TSUIKA"
S_BUZAI = "KOUTEI_JISSEKI.BUZAI_SCAN"
S_CHUUDAN = "KOUTEI_JISSEKI.CHUUDAN"
S_SAIKAI = "KOUTEI_JISSEKI.SAIKAI"
S_FURYOU = "KOUTEI_JISSEKI.FURYOU"
S_HORYUU = "KOUTEI_JISSEKI.HORYUU"
S_HORYUU_KAIJO = "KOUTEI_JISSEKI.HORYUU_KAIJO"
S_KANRYOU = "KOUTEI_JISSEKI.KANRYOU"
S_IKISAKI = "KOUTEI_JISSEKI.IKISAKI"
S_CHAKUSHU_TORIKESHI = "KOUTEI_JISSEKI.CHAKUSHU_TORIKESHI"
S_KANRYOU_TORIKESHI = "KOUTEI_JISSEKI.KANRYOU_TORIKESHI"
S_REWORK = "KOUTEI_JISSEKI.REWORK"
S_KENSA = "KOUTEI_JISSEKI.KENSA"
S_TAISHOU = "KOUTEI_JISSEKI.TAISHOU_TSUIKA"
S_HIKITSUGI = "KOUTEI_JISSEKI.HIKITSUGI"
S_HIKITSUGI_TORIKESHI = "KOUTEI_JISSEKI.HIKITSUGI_TORIKESHI"

ACTIVE = ("STARTED", "PAUSED")


# ---------------------------------------------------------------------------
# 内部の部品
# ---------------------------------------------------------------------------
def _minutes(a: str | datetime, b: str | datetime) -> Decimal:
    da, dbb = parse_ts(a), parse_ts(b)
    return Decimal(int((dbb - da).total_seconds())) / Decimal(60)


async def _jisseki(db: Database, jid: int) -> dict:
    j = await one(db, "SELECT * FROM T_KOUTEI_JISSEKI WHERE koutei_jisseki_id = $1 AND sakujo_flg = 0", [jid])
    if not j:
        raise GyoumuError("JISSEKI_NASHI")
    return j


def _require(j: dict, allowed: tuple):
    if j["joutai_kbn"] not in allowed:
        if j["joutai_kbn"] == "DONE" and "DONE" not in allowed:
            raise GyoumuError("JISSEKI_JOUTAI", joutai="完了済み")
        raise GyoumuError("JISSEKI_JOUTAI", joutai=label("T_KOUTEI_JISSEKI.JOUTAI_KBN", j["joutai_kbn"]))


async def _active_jisseki(db: Database, lot_id: int) -> dict | None:
    """ロットが対象（最初の対象、または一緒に加工する対象）になっている着手中・中断中の工程実績。"""
    return await one(db, """SELECT j.* FROM T_KOUTEI_JISSEKI j
                             WHERE j.joutai_kbn IN ('STARTED','PAUSED') AND j.sakujo_flg = 0
                               AND (j.lot_id = $1 OR EXISTS (SELECT 1 FROM T_KOUTEI_JISSEKI_LOT x
                                     WHERE x.koutei_jisseki_id = j.koutei_jisseki_id AND x.lot_id = $1
                                       AND x.yakuwari_kbn = 'TARGET' AND x.sakujo_flg = 0))
                             ORDER BY j.koutei_jisseki_id DESC LIMIT 1""", [lot_id])


async def _targets(db: Database, jid: int) -> list[dict]:
    """工程実績の対象ロット（最初の対象が先頭）と対象数量。"""
    return await db.query("""SELECT x.lot_id, x.suuryou, l.genpinhyo_no FROM T_KOUTEI_JISSEKI_LOT x
                               JOIN T_LOT l ON l.lot_id = x.lot_id
                              WHERE x.koutei_jisseki_id = $1 AND x.yakuwari_kbn = 'TARGET' AND x.sakujo_flg = 0
                              ORDER BY x.koutei_jisseki_lot_id""", [jid])


def _taishou_error(code: str, lot: dict, **detail) -> GyoumuError:
    """対象ロットの検証エラー。どのロットか分かるよう、文言の頭に現品票番号を付ける（一緒に加工する対象が複数あるため）。"""
    e = GyoumuError(code, genpinhyo_no=lot["genpinhyo_no"], **detail)
    return GyoumuError(code, f"対象ロット {lot['genpinhyo_no']}：{e.message}", genpinhyo_no=lot["genpinhyo_no"], **detail)


async def _taishou_horyuu_kenshou(db: Database, jid: int) -> None:
    """対象ロット（最初の対象と一緒に加工する対象のすべて）のどれかが保留中なら HORYUU_CHUU（再開の検証。DESIGN_NOTES 152）、
    使用期限が切れていれば KIGEN_GIRE（DESIGN_NOTES 172）。"""
    for t in await _targets(db, jid):
        tl = await get_lot(db, lot_id=t["lot_id"])
        if tl["horyuu_flg"]:
            raise _taishou_error("HORYUU_CHUU", tl, riyuu=await _open_hold_reason(db, tl["lot_id"]))
        if e := kigen_gire(tl):
            raise _taishou_error("KIGEN_GIRE", tl, kigen=e.detail["kigen"])


async def _taishou_kanryou_kenshou(db: Database, jid: int) -> None:
    """完了の前に、対象ロットのすべて（最初の対象を含む）がまだ使えるかを確かめる（何も記録しない。DESIGN_NOTES 152）。

    保留中なら HORYUU_CHUU、品質＝不合格なら FUGOUKAKU、物理状態が仕掛中・在庫でない・数量が着手時より減った（0 を含む）
    なら LOT_SHIYOU_FUKA（論理削除されていれば LOT_NASHI）。トレースの一括保留のように工程実績を中断にしない保留もここで止める。
    """
    for t in await _targets(db, jid):
        tl = await get_lot(db, lot_id=t["lot_id"])
        if tl["horyuu_flg"]:
            raise _taishou_error("HORYUU_CHUU", tl, riyuu=await _open_hold_reason(db, tl["lot_id"]))
        if tl["hinshitsu_joutai_kbn"] == "FAIL":
            raise _taishou_error("FUGOUKAKU", tl)
        if e := kigen_gire(tl):   # 作業中に期限が切れた（DESIGN_NOTES 172）
            raise _taishou_error("KIGEN_GIRE", tl, kigen=e.detail["kigen"])
        if tl["butsuri_joutai_kbn"] not in ("WIP", "STOCK"):
            raise _taishou_error("LOT_SHIYOU_FUKA", tl, joutai=label("BUTSURI_JOUTAI_KBN", tl["butsuri_joutai_kbn"]))
        if D(tl["genzai_suuryou"]) <= 0 or D(tl["genzai_suuryou"]) < D(t["suuryou"]):
            raise _taishou_error("LOT_SHIYOU_FUKA", tl, joutai=f"残り {norm(D(tl['genzai_suuryou']))} {tl['tani']}"
                                                             f"（着手時 {norm(D(t['suuryou']))}）")


async def _kanryou_tani(db: Database, lot: dict, w: dict) -> dict:
    """完了入力の単位と、投入（対象ロットの単位）1単位あたりの換算係数。

    品目が変わる工程（産出品目が2つ以上、または1つで対象と違う）は産出品目の基準単位で数える。産出品目の単位が
    そろっていなければ TANI_FUITCHI、換算が無ければ TANI_KANSAN_NASHI。品目が変わらない工程は対象の単位・係数1。
    戻り値: {'henka': bool, 'tani': 単位, 'keisuu': Decimal, 'moto_tani': 対象の単位}
    """
    outs = w["OUT"]
    henka = len(outs) > 1 or (len(outs) == 1 and outs[0]["hinmoku_id"] != lot["hinmoku_id"])
    if not henka:
        return {"henka": False, "tani": lot["tani"], "keisuu": Decimal(1), "moto_tani": lot["tani"]}
    tanis = {o["kijun_tani"] for o in outs}
    if len(tanis) > 1:
        raise GyoumuError("TANI_FUITCHI", tani="・".join(sorted(tanis)))
    tani = outs[0]["kijun_tani"]
    f = await kansan_keisuu(db, lot["hinmoku_id"], lot["tani"], outs[0]["hinmoku_id"], tani)
    if f is None:
        raise GyoumuError("TANI_KANSAN_NASHI", moto_tani=lot["tani"], saki_tani=tani, itm_cd=outs[0]["itm_cd"])
    return {"henka": True, "tani": tani, "keisuu": f, "moto_tani": lot["tani"]}


async def _jisseki_workers(db: Database, jid: int) -> list[dict]:
    return await db.query("""SELECT w.sagyousha_id, w.sagyousha_cd, w.sagyousha_mei, x.tsuika_nichiji, x.kousuu_fun
                               FROM T_KOUTEI_JISSEKI_SAGYOUSHA x JOIN M_SAGYOUSHA w ON w.sagyousha_id = x.sagyousha_id
                              WHERE x.koutei_jisseki_id = $1 AND x.sakujo_flg = 0
                              ORDER BY x.tsuika_nichiji, x.koutei_jisseki_sagyousha_id""", [jid])


async def _jisseki_devices(db: Database, jid: int) -> list[dict]:
    return await db.query("""SELECT s.souchi_id, s.souchi_cd, s.souchi_mei, s.kadou_joutai_kbn, x.kadou_jikan_fun
                               FROM T_KOUTEI_JISSEKI_SOUCHI x JOIN M_SOUCHI s ON s.souchi_id = x.souchi_id
                              WHERE x.koutei_jisseki_id = $1 AND x.sakujo_flg = 0 ORDER BY s.souchi_cd""", [jid])


async def _sanka_kenshou(db: Database, j: dict, sagyousha_cd: str | None) -> None:
    """端末で操作する作業者（sagyousha_cd）が、この工程実績の作業者に入っているかを確かめる（DESIGN_NOTES 231）。
    入っていなければ SAGYOU_MI_SANKA（先に「作業に加わる」＝sagyousha_tsuika）。sagyousha_cd を渡さない呼び出し
    （作業者に結び付かない利用者＝班長の代行、サンプルの作成、テスト）は確かめない。保留・一括保留による中断
    （horyuu_chuudan）・完了の取消・作業者の追加（＝作業に加わる）はこの関数を通らない。着手の取消・一緒に加工の追加は
    作業者を渡されたときだけ通る（DESIGN_NOTES 257・258）。"""
    if not sagyousha_cd:
        return
    ws = await _jisseki_workers(db, j["koutei_jisseki_id"])
    if ws and sagyousha_cd not in [w["sagyousha_cd"] for w in ws]:
        raise GyoumuError("SAGYOU_MI_SANKA", sagyousha_mei=ws[0]["sagyousha_mei"], sagyousha_cd=sagyousha_cd)


def _chakushu_jikoku(ts, tz: str | None) -> str:
    """着手の時刻の表示（拠点の時刻）。今日なら HH:MM、今日でなければ MM/DD HH:MM（TACHAKUSHU の文言。DESIGN_NOTES 232）。"""
    t = to_local(parse_ts(ts), tz)
    return t.strftime("%H:%M") if t.date() == to_local(utcnow(), tz).date() else t.strftime("%m/%d %H:%M")


async def _target_qty(db: Database, jid: int) -> Decimal:
    """対象数量の合計（一緒に加工する対象を含む。対象ロットの単位）。"""
    r = await one(db, "SELECT COALESCE(sum(suuryou), 0) AS s FROM T_KOUTEI_JISSEKI_LOT WHERE koutei_jisseki_id = $1 "
                      "AND yakuwari_kbn = 'TARGET' AND sakujo_flg = 0", [jid])
    return D(r["s"]) if r else Decimal(0)


async def _furyou_rows(db: Database, jid: int) -> dict:
    rows = await db.query("SELECT furyou_riyuu_cd, furyou_suu FROM T_KOUTEI_JISSEKI_FURYOU WHERE koutei_jisseki_id = $1 "
                          "AND sakujo_flg = 0 ORDER BY koutei_jisseki_furyou_id", [jid])
    return {r["furyou_riyuu_cd"]: D(r["furyou_suu"]) for r in rows}


def furyou_riyuu_list(koutei_cd: str) -> list[dict]:
    """工程ごとの不良理由（コードマスタ。工程別の一覧が無ければ共通の一覧）。[{'code','mei'}]"""
    items = CODES.get(f"FURYOU_RIYUU_CD:{koutei_cd}") or CODES["FURYOU_RIYUU_CD"]
    return [{"code": c, "mei": ja} for c, ja, _en in items]


async def _buzai_list(db: Database, lot: dict, usage_id: int, step_id: int, target_qty: Decimal,
                      jid: int | None) -> list[dict]:
    """部材の行（対象ロットの品目は除く）。hitsuyou＝構成数量×対象数量（数量と同じ小数4桁で四捨五入）。
    4桁でも 0 になる行は不要（'fuyou': True）として済み（SUMI）にし、スキャンを求めない（DESIGN_NOTES 216）。"""
    w = await wariate(db, usage_id, step_id)
    scanned = []
    if jid:
        scanned = await db.query("""SELECT x.lot_id, x.suuryou, l.genpinhyo_no, l.hinmoku_id
                                      FROM T_KOUTEI_JISSEKI_LOT x JOIN T_LOT l ON l.lot_id = x.lot_id
                                     WHERE x.koutei_jisseki_id = $1 AND x.yakuwari_kbn = 'MATERIAL' AND x.sakujo_flg = 0
                                     ORDER BY x.koutei_jisseki_lot_id""", [jid])
    rows = []
    for m in w["IN"]:
        # 対象ロットの品目（とランク違いなど同じ品目コードの品目）は部材の行に入れない
        if m["hinmoku_id"] == lot["hinmoku_id"] or m["itm_cd"] == lot["itm_cd"]:
            continue
        hitsuyou = q4(D(m["kousei_suuryou"]) * target_qty)
        fuyou = hitsuyou == 0   # 4桁でも 0：この数量では使わない（DESIGN_NOTES 216）
        mine = [s for s in scanned if s["hinmoku_id"] == m["hinmoku_id"]]
        jis = sum((D(s["suuryou"]) for s in mine), Decimal(0))
        fusoku = max(hitsuyou - jis, Decimal(0))
        rows.append({"hinmoku_id": m["hinmoku_id"], "itm_cd": m["itm_cd"], "sub1": m["sub1"],
                     "hinmoku_mei": m["hinmoku_mei"], "tani": m["kijun_tani"], "kousei_suuryou": D(m["kousei_suuryou"]),
                     "hitsuyou": hitsuyou, "jisseki": norm(jis) if mine else None, "fusoku": fusoku, "fuyou": fuyou,
                     "joutai": "SUMI" if fuyou or (mine and fusoku == 0) else ("FUSOKU" if mine else "MI"),
                     "lots": [{"lot_id": s["lot_id"], "genpinhyo_no": s["genpinhyo_no"], "suuryou": D(s["suuryou"])}
                              for s in mine]})
    return rows


async def _open_hold_reason(db: Database, lot_id: int) -> str:
    r = await one(db, "SELECT horyuu_riyuu_kbn, bikou FROM T_LOT_HORYUU WHERE lot_id = $1 AND kaijo_nichiji IS NULL "
                      "AND sakujo_flg = 0 ORDER BY horyuu_nichiji DESC LIMIT 1", [lot_id])
    if not r:
        return "保留"
    return r["bikou"] or label("HORYUU_RIYUU_KBN", r["horyuu_riyuu_kbn"])


async def _kenshou(db: Database, lot: dict, kyoten: dict, step: dict) -> list[GyoumuError]:
    """着手時の検証（装置以外）。NG を GyoumuError の list で返す（空なら OK）。

    1) 次ステップとして正しいか  2) 実施拠点（と所在）  3) 保留  4) 不合格
    5) 法人間移動のステップ（INTERCO）は法人間の出荷で終えるので着手しない（HOUJINKAN_STEP。DESIGN_NOTES 67）
    """
    errs: list[GyoumuError] = []
    b = lot["butsuri_joutai_kbn"]
    if b == "TRANSIT":
        errs.append(GyoumuError("YUSOU_CHUU", kyoten_mei=lot["shozai_kyoten_mei"]))
    elif b not in ("WIP", "STOCK"):
        errs.append(GyoumuError("LOT_SHIYOU_FUKA", joutai=label("BUTSURI_JOUTAI_KBN", b)))
    cur_u, cur_s = lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"]
    if cur_s is None:
        errs.append(GyoumuError("KOUTEI_SUBETE_KANRYOU"))
    elif (cur_u, cur_s) != (step["bop_shiyou_kasho_id"], step["koutei_group_step_id"]):
        cur = await step_info(db, cur_u, cur_s)
        behind = (step["shiyou_jun"], step["step_no"]) < (cur["shiyou_jun"], cur["step_no"])
        if behind and lot["koutei_joutai_kbn"] != "RUN":
            errs.append(GyoumuError("KOUTEI_MIKANRYOU",
                                    message=f"この工程は終わっています。このロットの次の工程は「{cur['step_no']} {cur['koutei_mei']}」です。"
                                            "作業リストに戻ってください。", msg_no=1, step_no=cur["step_no"],
                                    koutei_mei=cur["koutei_mei"]))
        else:
            errs.append(GyoumuError("KOUTEI_MIKANRYOU", step_no=cur["step_no"], koutei_mei=cur["koutei_mei"],
                                    joutai="作業中" if lot["koutei_joutai_kbn"] == "RUN" else "開始待ち"))
    elif lot["koutei_joutai_kbn"] == "DONE":
        errs.append(GyoumuError("KOUTEI_SUBETE_KANRYOU"))
    if step["jisshi_kyoten_id"] != kyoten["kyoten_id"]:
        errs.append(GyoumuError("JISSHI_KYOTEN_CHIGAI", koutei_mei=step["koutei_mei"],
                                kyoten_mei=step["jisshi_kyoten_mei"]))
    elif b != "TRANSIT" and lot["shozai_kyoten_id"] != kyoten["kyoten_id"]:
        errs.append(GyoumuError("SHOZAI_CHIGAI", kyoten_mei=lot["shozai_kyoten_mei"]))
    if step.get("step_shubetsu_kbn") == "INTERCO" and cur_s == step["koutei_group_step_id"]:
        errs.append(GyoumuError("HOUJINKAN_STEP", koutei_mei=step["koutei_mei"]))
    if lot["horyuu_flg"]:
        errs.append(GyoumuError("HORYUU_CHUU", riyuu=await _open_hold_reason(db, lot["lot_id"])))
    if lot["hinshitsu_joutai_kbn"] == "FAIL":
        errs.append(GyoumuError("FUGOUKAKU"))
    if e := kigen_gire(lot):   # 使用期限切れ（拠点の今日 > 期限。DESIGN_NOTES 172）
        errs.append(e)
    if e := buzai_shiyou_chuu(lot):
        errs.append(e)
    try:   # 受注に引き当てた在庫は工程に入れない（先に引当を外す。DESIGN_NOTES 124）
        await H.check_nashi(db, lot)
    except GyoumuError as e:
        errs.append(e)
    return errs


async def _kenshou_souchi(db: Database, souchi_cd: str, kyoten: dict, step: dict) -> dict:
    """装置の検証（型式が工程装置型式にあること、稼働状態＝稼働）。OK なら装置の行を返す。"""
    s = await one(db, """SELECT s.*, t.souchi_katashiki_cd, t.souchi_katashiki_mei FROM M_SOUCHI s
                           JOIN M_SOUCHI_KATASHIKI t ON t.souchi_katashiki_id = s.souchi_katashiki_id
                          WHERE s.kyoten_id = $1 AND s.souchi_cd = $2 AND s.sakujo_flg = 0""",
                  [kyoten["kyoten_id"], souchi_cd])
    if not s:
        raise GyoumuError("SOUCHI_NASHI", souchi_cd=souchi_cd)
    types = await souchi_katashiki_of_koutei(db, step["koutei_id"])
    if s["souchi_katashiki_id"] not in [t["souchi_katashiki_id"] for t in types]:
        raise GyoumuError("SOUCHI_KATASHIKI_CHIGAI", souchi_cd=s["souchi_cd"], katashiki_cd=s["souchi_katashiki_cd"],
                          hitsuyou_katashiki="・".join(t["souchi_katashiki_cd"] for t in types) or "（なし）")
    if s["kadou_joutai_kbn"] != "RUN":
        raise GyoumuError("SOUCHI_KADOU_FUKA", souchi_cd=s["souchi_cd"],
                          kadou_joutai=label("KADOU_JOUTAI_KBN", s["kadou_joutai_kbn"]))
    return s


async def _resolve_step(db: Database, lot: dict, koutei_group_step_id: int | None) -> dict:
    if koutei_group_step_id is None or koutei_group_step_id == lot["genzai_koutei_group_step_id"]:
        if lot["genzai_koutei_group_step_id"] is None:
            raise GyoumuError("KOUTEI_SUBETE_KANRYOU")
        return await step_info(db, lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])
    u = await usage_of_step(db, lot["seihin_bop_id"], koutei_group_step_id)
    if u is None:
        raise GyoumuError("MASTER_NASHI", taishou="ステップ", cd=koutei_group_step_id)
    return await step_info(db, u, koutei_group_step_id)


def _step_dict(si: dict) -> dict:
    return {k: si[k] for k in ("bop_shiyou_kasho_id", "koutei_group_step_id", "step_no", "koutei_cd", "koutei_mei",
                               "koutei_kbn", "koutei_group_mei", "step_shubetsu_kbn", "shikyuu_keitai_kbn",
                               "jisshi_kyoten_id", "jisshi_kyoten_cd", "jisshi_kyoten_mei")}


async def _close_kukan(db, user, shori, jid, now, riyuu=None):
    r = await one(db, "SELECT koutei_jisseki_kukan_id FROM T_KOUTEI_JISSEKI_KUKAN WHERE koutei_jisseki_id = $1 "
                      "AND shuuryou_nichiji IS NULL AND sakujo_flg = 0 ORDER BY kaishi_nichiji DESC LIMIT 1", [jid])
    if r:
        await update(db, "T_KOUTEI_JISSEKI_KUKAN", r["koutei_jisseki_kukan_id"],
                     {"shuuryou_nichiji": now, "chuudan_riyuu_cd": riyuu}, user, shori)


async def _koushin_kousuu(db, user, shori, jid):
    """区間の合計から工数（作業者は追加日時から）・稼働時間を計算して書く。"""
    kukan = await db.query("SELECT kaishi_nichiji, shuuryou_nichiji FROM T_KOUTEI_JISSEKI_KUKAN WHERE koutei_jisseki_id = $1 "
                           "AND sakujo_flg = 0 AND shuuryou_nichiji IS NOT NULL", [jid])
    total = sum((_minutes(k["kaishi_nichiji"], k["shuuryou_nichiji"]) for k in kukan), Decimal(0))
    for w in await db.query("SELECT koutei_jisseki_sagyousha_id, tsuika_nichiji FROM T_KOUTEI_JISSEKI_SAGYOUSHA "
                            "WHERE koutei_jisseki_id = $1 AND sakujo_flg = 0", [jid]):
        t0 = parse_ts(w["tsuika_nichiji"])
        m = Decimal(0)
        for k in kukan:
            a, b = max(parse_ts(k["kaishi_nichiji"]), t0), parse_ts(k["shuuryou_nichiji"])
            if b > a:
                m += _minutes(a, b)
        await update(db, "T_KOUTEI_JISSEKI_SAGYOUSHA", w["koutei_jisseki_sagyousha_id"], {"kousuu_fun": q2(m)},
                     user, shori)
    for s in await db.query("SELECT koutei_jisseki_souchi_id FROM T_KOUTEI_JISSEKI_SOUCHI WHERE koutei_jisseki_id = $1 "
                            "AND sakujo_flg = 0", [jid]):
        await update(db, "T_KOUTEI_JISSEKI_SOUCHI", s["koutei_jisseki_souchi_id"], {"kadou_jikan_fun": q2(total)},
                     user, shori)
    return q2(total)


async def _jisseki_view(db: Database, j: dict) -> dict:
    now = utcnow()
    kukan = await db.query("SELECT kaishi_nichiji, shuuryou_nichiji, chuudan_riyuu_cd FROM T_KOUTEI_JISSEKI_KUKAN "
                           "WHERE koutei_jisseki_id = $1 AND sakujo_flg = 0 ORDER BY kaishi_nichiji", [j["koutei_jisseki_id"]])
    keika = sum((_minutes(k["kaishi_nichiji"], k["shuuryou_nichiji"] or now) for k in kukan), Decimal(0))
    return {"koutei_jisseki_id": j["koutei_jisseki_id"], "koutei_jisseki_no": j["koutei_jisseki_no"],
            "joutai_kbn": j["joutai_kbn"], "chakushu_nichiji": j["chakushu_nichiji"], "kanryou_nichiji": j["kanryou_nichiji"],
            "ryouhin_suu": j["ryouhin_suu"], "furyou_suu": j["furyou_suu"],
            "sagyousha": [{"sagyousha_cd": w["sagyousha_cd"], "sagyousha_mei": w["sagyousha_mei"],
                           "tsuika_nichiji": w["tsuika_nichiji"], "kousuu_fun": w["kousuu_fun"]}
                          for w in await _jisseki_workers(db, j["koutei_jisseki_id"])],
            "souchi": [{"souchi_cd": s["souchi_cd"], "souchi_mei": s["souchi_mei"], "kadou_jikan_fun": s["kadou_jikan_fun"],
                        "kadou_joutai_kbn": s["kadou_joutai_kbn"]}
                       for s in await _jisseki_devices(db, j["koutei_jisseki_id"])],
            "kukan": kukan, "keika_fun": int(keika)}


# ---------------------------------------------------------------------------
# 作業リスト
# ---------------------------------------------------------------------------
async def sagyou_list(db: Database, kyoten_cd: str, koutei_cds: list[str] | None = None) -> dict:
    """作業リスト（タブ「着手できる」「作業中」）。

    引数: kyoten_cd＝端末の拠点、koutei_cds＝この作業区で扱う工程コード（省略時は拠点の全工程）
    着手できる: 所在＝この拠点、仕掛中、工程状態＝待ち、保留なし、不合格でない、現在ステップの実施拠点＝この拠点、
              法人間移動のステップ（INTERCO）でない（法人間の出荷で終える）
    並び: 製造指示の優先度（急ぎ → 通常と指示なし → 低）、納期の早い順（納期なしは後）、現品票番号（DESIGN_NOTES 166）。
          在庫切れのかんばんの対象品目を作るロットは急ぎと同じ順位にする（DESIGN_NOTES 194）
    戻り値: {'chakushu_dekiru': [行], 'sagyouchuu': [行]}
      行 = {'lot_id','genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','step_no','koutei_cd','koutei_mei',
            'joutai'（'開始待ち'/'リワーク'/'作業中'/'中断'）,'machi_fun'（現在ステップに着いてからの分）,
            'hyoujun_chouka': bool（使用箇所に入ってからの稼働日数が標準LTを超えた）, 'koutei_jisseki_id'（作業中のみ）,
            'seizou_shiji_no','nouki_bi'（製造指示の納期 'YYYY-MM-DD'。指示なしは None）,'yuusendo_kbn'（指示なしは None）,
            'nouki_okure': bool（拠点の今日が納期の後）,'zaiko_kire': bool（この拠点の在庫切れのかんばんの対象品目を作るロット）,
            'sagyousha': [作業者名]・'chakushu_nichiji'（作業中のみ。誰がいつ始めたか。DESIGN_NOTES 233）}
    工程の絞り込みの選択肢は kyoten_koutei_list（作業リストの画面が作業区ごとに覚える。DESIGN_NOTES 233）。
    """
    from .kanban import kire_bop_ids  # 循環 import を避ける
    from .zaiko import tairyuu_info_many
    from ._common import step_info_many
    k = await get_kyoten(db, kyoten_cd)
    lots = await db.query(LOT_SELECT + " AND l.shozai_kyoten_id = $1 AND l.butsuri_joutai_kbn = 'WIP' "
                                       "AND l.genzai_koutei_group_step_id IS NOT NULL ORDER BY l.genpinhyo_no",
                          [k["kyoten_id"]])
    now = utcnow()
    kyou = to_local(now, k.get("timezone")).date().isoformat()
    dekiru, chuu = [], []
    # 照会はロット数によらずまとめて行う（ステップ・滞留・作業中の工程実績）。結果は1ロットずつ引いたときと同じ。
    sis = await step_info_many(db, [(lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"]) for lot in lots])
    targets = []
    for lot in lots:
        si = sis[(lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])]
        if si["jisshi_kyoten_id"] != k["kyoten_id"]:
            continue
        if koutei_cds and si["koutei_cd"] not in koutei_cds:
            continue
        if si["step_shubetsu_kbn"] == "INTERCO":   # 法人間の出荷で終えるステップ（DESIGN_NOTES 67）
            continue
        targets.append((lot, si))
    infos = await tairyuu_info_many(db, targets, now)
    kire = await kire_bop_ids(db, k["kyoten_id"], kyou)
    run_ids = [lot["lot_id"] for lot, _ in targets if lot["koutei_joutai_kbn"] == "RUN"]
    active = {}
    if run_ids:
        for j in await db.query("SELECT DISTINCT ON (lot_id) * FROM T_KOUTEI_JISSEKI WHERE lot_id = ANY($1::bigint[]) "
                                "AND joutai_kbn IN ('STARTED','PAUSED') AND sakujo_flg = 0 "
                                "ORDER BY lot_id, koutei_jisseki_id DESC", [int_array(run_ids)]):
            active[j["lot_id"]] = j
    names: dict = {}
    if active:
        for w in await db.query("""SELECT x.koutei_jisseki_id, w.sagyousha_mei FROM T_KOUTEI_JISSEKI_SAGYOUSHA x
                                     JOIN M_SAGYOUSHA w ON w.sagyousha_id = x.sagyousha_id
                                    WHERE x.koutei_jisseki_id = ANY($1::bigint[]) AND x.sakujo_flg = 0
                                    ORDER BY x.tsuika_nichiji, x.koutei_jisseki_sagyousha_id""",
                                 [int_array(j["koutei_jisseki_id"] for j in active.values())]):
            names.setdefault(w["koutei_jisseki_id"], []).append(w["sagyousha_mei"])
    for (lot, si), info in zip(targets, infos):
        row = {"lot_id": lot["lot_id"], "genpinhyo_no": lot["genpinhyo_no"], "itm_cd": lot["itm_cd"], "sub1": lot["sub1"],
               "hinmoku_mei": lot["hinmoku_mei"], "suuryou": lot["genzai_suuryou"], "tani": lot["tani"],
               "step_no": si["step_no"], "koutei_cd": si["koutei_cd"], "koutei_mei": si["koutei_mei"],
               "machi_fun": info["machi_fun"], "hyoujun_chouka": info["chouka"], "koutei_jisseki_id": None,
               "seizou_shiji_no": lot["seizou_shiji_no"],
               "nouki_bi": str(lot["seizou_nouki_bi"])[:10] if lot["seizou_nouki_bi"] else None,
               "yuusendo_kbn": lot["seizou_yuusendo_kbn"], "zaiko_kire": lot["seihin_bop_id"] in kire}
        row["nouki_okure"] = bool(row["nouki_bi"] and row["nouki_bi"] < kyou)
        if lot["koutei_joutai_kbn"] == "WAIT":
            if lot["horyuu_flg"] or lot["hinshitsu_joutai_kbn"] == "FAIL":
                continue
            row["joutai"] = "リワーク" if lot["modorisaki_koutei_group_step_id"] else "開始待ち"
            dekiru.append(row)
        elif lot["koutei_joutai_kbn"] == "RUN":
            j = active.get(lot["lot_id"])
            if not j:
                continue
            row["joutai"] = "中断" if j["joutai_kbn"] == "PAUSED" else "作業中"
            row["koutei_jisseki_id"] = j["koutei_jisseki_id"]
            row["machi_fun"] = int(_minutes(j["chakushu_nichiji"], now))
            row["sagyousha"] = names.get(j["koutei_jisseki_id"], [])
            row["chakushu_nichiji"] = j["chakushu_nichiji"]
            chuu.append(row)
    dekiru.sort(key=sagyou_jun)
    chuu.sort(key=sagyou_jun)
    return {"chakushu_dekiru": dekiru, "sagyouchuu": chuu}


async def kyoten_koutei_list(db: Database, kyoten_cd: str) -> list[dict]:
    """作業リストの工程の絞り込みの選択肢：この拠点で行う工程（製品BOP のステップの実施拠点＝この拠点。法人間移動の
    ステップは除く）。作業区と工程の対応はマスタに無いので、作業リストの画面が選んだ工程を作業区ごとに覚え、
    sagyou_list の koutei_cds に渡す（DESIGN_NOTES 28・233）。
    使われる工程だけにする（DESIGN_NOTES 262）：拠点と同じ法人の、論理削除していない製品BOP・工程・工程グループの
    ステップで、製品BOP が承認済の版か、廃止の版でもその版のロットが仕掛にある（作成中の版の工程は出さない）。
    並びは工程の流れの順（その工程が製品BOP の中で最初に出てくる位置〈工程グループの使用順・ステップ番号〉の早い順。
    同じなら工程名の順）。
    戻り値: [{'koutei_cd','koutei_mei'}]"""
    from ._common import STEP_SELECT
    k = await get_kyoten(db, kyoten_cd)
    rows = await db.query(
        "SELECT x.koutei_cd, x.koutei_mei, min(x.shiyou_jun * 100000 + x.step_no) AS jun FROM (" + STEP_SELECT + ") x "
        "JOIN M_SEIHIN_BOP b ON b.seihin_bop_id = x.seihin_bop_id AND b.sakujo_flg = 0 "
        "JOIN M_KOUTEI p ON p.koutei_id = x.koutei_id AND p.sakujo_flg = 0 "
        "JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = x.koutei_group_id AND g.sakujo_flg = 0 "
        "WHERE x.jisshi_kyoten_id = $1 AND x.step_shubetsu_kbn IS DISTINCT FROM 'INTERCO' AND b.houjin_id = $2 "
        "  AND (b.joutai_kbn = 'APPROVED' OR (b.joutai_kbn = 'OBSOLETE' AND EXISTS ("
        "       SELECT 1 FROM T_LOT l WHERE l.seihin_bop_id = b.seihin_bop_id AND l.sakujo_flg = 0 "
        "          AND l.butsuri_joutai_kbn = 'WIP' AND l.genzai_suuryou > 0))) "
        "GROUP BY x.koutei_cd, x.koutei_mei ORDER BY jun, x.koutei_mei, x.koutei_cd",
        [k["kyoten_id"], k["houjin_id"]])
    return [{"koutei_cd": r["koutei_cd"], "koutei_mei": r["koutei_mei"]} for r in rows]


def sagyou_jun(row: dict) -> tuple:
    """作業リストの並びのキー：優先度（急ぎ・かんばんの在庫切れ 0／通常・指示なし 1／低 2）、納期（なしは後）、現品票番号。"""
    jun = 0 if row.get("zaiko_kire") else {"HIGH": 0, "LOW": 2}.get(row.get("yuusendo_kbn") or "", 1)
    return (jun, row.get("nouki_bi") or "9999-12-31", row["genpinhyo_no"])


# ---------------------------------------------------------------------------
# 読込（現品票スキャン）
# ---------------------------------------------------------------------------
async def lot_yomikomi(db: Database, genpinhyo_no: str, kyoten_cd: str, *, koutei_group_step_id: int | None = None,
                       sagyousha_cd: str | None = None) -> dict:
    """スキャンしたロットを読み、作業画面の左パネル・部材の行・検証結果を返す。何も記録しない。

    引数: koutei_group_step_id＝端末で選んだステップ（省略時はロットの現在ステップ）、sagyousha_cd＝ログイン中の作業者
    戻り値:
      {'lot': lot_summary＋{'seihin_bop_id','gaibu_shiji_no','seizou_shiji_no','seizou_nouki_bi','seizou_yuusendo_kbn',
               'seizou_nouki_okure': bool（拠点の今日が製造指示の納期の後）,'zaiko_kire': bool（この拠点の在庫切れの
               かんばんの対象品目を作るロット。sagyou_list と同じ）},
       'koutei': {'bop_shiyou_kasho_id','koutei_group_step_id','step_no','koutei_cd','koutei_mei','koutei_kbn',
                  'koutei_group_mei','step_shubetsu_kbn','jisshi_kyoten_cd','jisshi_kyoten_mei', ...},
       'joutai': 'KAISHI_MACHI'（開始待ち）| 'SAGYOU_CHUU' | 'CHUUDAN' | 'CHAKUSHU_FUKA',
       'errors': [GyoumuError.to_dict()]（検証NG。空なら「開始」できる。作業中・中断中の工程実績があるロットは、保留などの
                 検証NGがあっても joutai は SAGYOU_CHUU／CHUUDAN のまま〈再開・完了は止まる。着手の取消はできる〉）,
       'chuui': [..]（注意：他の作業者が作業中 TACHAKUSHU・中断中 TACHUUDAN など）,
       'souchi_hitsuyou': bool, 'souchi_katashiki': [{'souchi_katashiki_cd','souchi_katashiki_mei'}],
       'jisseki': None | {koutei_jisseki_id, koutei_jisseki_no, joutai_kbn, chakushu_nichiji, sagyousha:[..], souchi:[..], keika_fun},
       'shinchoku': {'tounyuu','ryouhin','furyou','nokori'}（Decimal。完了入力の単位＝'tani'。品目が変わる工程で単位が
                    変わるときは投入を単位換算マスタで換算した値。'tounyuu_moto'・'moto_tani'＝対象ロットの単位での投入、'keisuu'）,
       'kansan_error': None | 換算が無いときの GyoumuError.to_dict()（TANI_KANSAN_NASHI・TANI_FUITCHI。完了できない）,
       'taishou': [{'genpinhyo_no','suuryou'}]（対象ロット。一緒に加工する対象を含む）,
       'taishou_tsuika_dekiru': bool（作業中で、品目が変わる工程＝対象を追加できる）,
       'buzai': [{'hinmoku_id','itm_cd','hinmoku_mei','tani','hitsuyou'（小数4桁）,'jisseki'(None=未スキャン),'fusoku',
                  'fuyou'（必要量が 0＝不要。済みの扱い。DESIGN_NOTES 216）,'joutai'（'MI'/'SUMI'/'FUSOKU'）,'lots':[{genpinhyo_no,suuryou}]}], 'buzai_nokori_tensuu': int,
       'kanryou_nyuuryoku': {'mode': 'RYOUHIN'|'RANK', 'ranks': [{'rank_cd','hinmoku_id','itm_cd','sub1','hinmoku_mei'}],
                             'furyou_riyuu': [{'code','mei'}], 'furyou_touroku': {理由コード: 数}},
       'hikitsugi': None | {'joutai': 'MACHI'|'SUMI','kouho','errors','torikeshi_dekiru'}（次の製品の候補。
                    hikitsugi_kouho と同じ。製品BOP の工程がすべて終わったロットと、引き継いだ直後のロットだけ）}
    例外: LOT_NASHI、KOUTEI_SUBETE_KANRYOU（工程がもう無い）
    """
    k = await get_kyoten(db, kyoten_cd)
    lot = await get_lot(db, genpinhyo_no)
    si = await _resolve_step(db, lot, koutei_group_step_id)
    errs = await _kenshou(db, lot, k, si)
    chuui = []
    j = await _active_jisseki(db, lot["lot_id"])
    joutai = "KAISHI_MACHI"
    if j and (j["bop_shiyou_kasho_id"], j["koutei_group_step_id"]) == (si["bop_shiyou_kasho_id"], si["koutei_group_step_id"]):
        errs = [e for e in errs if e.code not in ("KOUTEI_MIKANRYOU",)]
        joutai = "CHUUDAN" if j["joutai_kbn"] == "PAUSED" else "SAGYOU_CHUU"
        if sagyousha_cd:
            workers = await _jisseki_workers(db, j["koutei_jisseki_id"])
            if sagyousha_cd not in [w["sagyousha_cd"] for w in workers] and workers:
                t = _chakushu_jikoku(j["chakushu_nichiji"], k["timezone"])
                # 中断中なら「中断中」の文言（小札の「〇〇さんが中断中」と食い違わない。DESIGN_NOTES 260）
                chuui.append(GyoumuError("TACHUUDAN" if joutai == "CHUUDAN" else "TACHAKUSHU",
                                         sagyousha_mei=workers[0]["sagyousha_mei"], chakushu_jikoku=t).to_dict())
    else:
        j = None
    if errs and not j:
        # 作業中・中断中の工程実績があるロットは、保留・不合格になっても作業中・中断のまま見せる（errors は返す）。
        # 再開・完了は検証で止まり、着手の取消で抜けられる（着手不可にすると取消もできず行き詰まる。DESIGN_NOTES 160）
        joutai = "CHAKUSHU_FUKA"
    types = await souchi_katashiki_of_koutei(db, si["koutei_id"])
    tq = await _target_qty(db, j["koutei_jisseki_id"]) if j else D(lot["genzai_suuryou"])
    buzai = await _buzai_list(db, lot, si["bop_shiyou_kasho_id"], si["koutei_group_step_id"], tq,
                              j["koutei_jisseki_id"] if j else None)
    w = await wariate(db, si["bop_shiyou_kasho_id"], si["koutei_group_step_id"])
    outs = w["OUT"]
    ranks = []
    if len(outs) > 1:
        ranks = [{"rank_cd": o["sub1"] or o["itm_cd"], "hinmoku_id": o["hinmoku_id"], "itm_cd": o["itm_cd"],
                  "sub1": o["sub1"], "hinmoku_mei": o["hinmoku_mei"]} for o in outs]
    furyou = await _furyou_rows(db, j["koutei_jisseki_id"]) if j else {}
    fsum = sum(furyou.values(), Decimal(0))
    try:
        kt = await _kanryou_tani(db, lot, w)
        kt_err = None
    except GyoumuError as ge:   # 換算が無い：完了はできないが、読込と着手はできる（完了の前に知らせる）
        kt = {"henka": True, "tani": lot["tani"], "keisuu": Decimal(1), "moto_tani": lot["tani"]}
        kt_err = ge.to_dict()
    tq_c = q4(tq * kt["keisuu"])
    taishou = await _targets(db, j["koutei_jisseki_id"]) if j else [
        {"lot_id": lot["lot_id"], "suuryou": D(lot["genzai_suuryou"]), "genpinhyo_no": lot["genpinhyo_no"]}]
    res_lot = lot_summary(lot)
    kyou = to_local(utcnow(), k.get("timezone")).date().isoformat()
    nouki = str(lot["seizou_nouki_bi"])[:10] if lot["seizou_nouki_bi"] else None
    from .kanban import kire_bop_ids  # 循環 import を避ける
    kire = bool(lot["seihin_bop_id"]) and lot["seihin_bop_id"] in await kire_bop_ids(db, k["kyoten_id"], kyou)
    res_lot.update({"seihin_bop_id": lot["seihin_bop_id"], "gaibu_shiji_no": lot["gaibu_shiji_no"],
                    "seizou_shiji_no": lot["seizou_shiji_no"], "seizou_nouki_bi": nouki,
                    "seizou_yuusendo_kbn": lot["seizou_yuusendo_kbn"],
                    # 作業リストの行と同じ判定（sagyou_list の nouki_okure・zaiko_kire）
                    "seizou_nouki_okure": bool(nouki and nouki < kyou), "zaiko_kire": kire})
    return {
        "lot": res_lot, "koutei": _step_dict(si), "joutai": joutai, "errors": [e.to_dict() for e in juuyou_jun(errs)],
        "chuui": chuui, "souchi_hitsuyou": bool(types),
        "souchi_katashiki": [{"souchi_katashiki_cd": t["souchi_katashiki_cd"],
                              "souchi_katashiki_mei": t["souchi_katashiki_mei"]} for t in types],
        "jisseki": await _jisseki_view(db, j) if j else None,
        "shinchoku": {"tounyuu": tq_c, "ryouhin": Decimal(0), "furyou": fsum, "nokori": tq_c - fsum,
                      "tani": kt["tani"], "tounyuu_moto": tq, "moto_tani": kt["moto_tani"], "keisuu": kt["keisuu"]},
        "kansan_error": kt_err,
        "taishou": [{"genpinhyo_no": t["genpinhyo_no"], "suuryou": D(t["suuryou"])} for t in taishou],
        "taishou_tsuika_dekiru": bool(j) and kt["henka"],
        "buzai": buzai, "buzai_nokori_tensuu": sum(1 for b in buzai if b["joutai"] != "SUMI"),
        "kanryou_nyuuryoku": {"mode": "RANK" if ranks else "RYOUHIN", "ranks": ranks,
                              "furyou_riyuu": furyou_riyuu_list(si["koutei_cd"]), "furyou_touroku": furyou},
        "hikitsugi": await _hikitsugi_view(db, lot),
    }


async def souchi_scan(db: Database, genpinhyo_no: str, souchi_cd: str, kyoten_cd: str,
                      koutei_group_step_id: int | None = None) -> dict:
    """装置をスキャンしたときの検証（型式・稼働状態）。何も記録しない（端末の画面に保持する）。

    戻り値: {'souchi_cd','souchi_mei','souchi_katashiki_cd','kadou_joutai_kbn'}
    例外: SOUCHI_NASHI、SOUCHI_KATASHIKI_CHIGAI（06章 No5）、SOUCHI_KADOU_FUKA（No6）
    """
    k = await get_kyoten(db, kyoten_cd)
    lot = await get_lot(db, genpinhyo_no)
    si = await _resolve_step(db, lot, koutei_group_step_id)
    s = await _kenshou_souchi(db, souchi_cd, k, si)
    return {"souchi_cd": s["souchi_cd"], "souchi_mei": s["souchi_mei"], "souchi_katashiki_cd": s["souchi_katashiki_cd"],
            "kadou_joutai_kbn": s["kadou_joutai_kbn"]}


# ---------------------------------------------------------------------------
# 開始・作業者追加
# ---------------------------------------------------------------------------
async def kaishi(db: Database, user: str, *, genpinhyo_no: str, kyoten_cd: str, sagyousha_cd: str,
                 sagyouku_cd: str | None = None, souchi_cd: str | None = None, koutei_group_step_id: int | None = None,
                 tanmatsu_torihiki_id: str | None = None, nyuuryoku_houshiki: str = "SCAN") -> dict:
    """「開始」：検証4点と装置をもう一度確かめ、工程実績を着手で作る。

    記録: T_KOUTEI_JISSEKI（着手、着手日時、端末側取引ID）、T_KOUTEI_JISSEKI_SAGYOUSHA（本人）、
          T_KOUTEI_JISSEKI_SOUCHI、T_KOUTEI_JISSEKI_LOT（対象）、T_KOUTEI_JISSEKI_KUKAN（区間の開始）、
          T_LOT_KOUTEI_RIREKI（着手）。T_LOT.KOUTEI_JOUTAI_KBN＝着手中。
    同じ tanmatsu_torihiki_id で2回呼ばれたら（オフライン再送）、作り直さず最初の結果を返す。
    戻り値: _jisseki_view の dict（koutei_jisseki_id, koutei_jisseki_no, joutai_kbn, chakushu_nichiji, sagyousha, souchi, keika_fun）
            ＋ 'saisou': bool（再送で既存を返したとき True）＋ 'chakushu_jikoku'（拠点の時刻 HH:MM。画面の「開始しました」）
    例外: 検証NGの GyoumuError（KOUTEI_MIKANRYOU, JISSHI_KYOTEN_CHIGAI, SHOZAI_CHIGAI, YUSOU_CHUU, HORYUU_CHUU, FUGOUKAKU, KIGEN_GIRE）、
          TACHAKUSHU（他の作業者が作業中）、SOUCHI_MI_SCAN, SOUCHI_KATASHIKI_CHIGAI, SOUCHI_KADOU_FUKA, SAGYOUSHA_NASHI
    """
    async with db.transaction():
        if tanmatsu_torihiki_id:
            ex = await one(db, "SELECT * FROM T_KOUTEI_JISSEKI WHERE tanmatsu_torihiki_id = $1 AND sakujo_flg = 0",
                           [tanmatsu_torihiki_id])
            if ex:
                v = await _jisseki_view(db, ex)
                v["saisou"] = True
                return v
        k = await get_kyoten(db, kyoten_cd)
        lot = await get_lot(db, genpinhyo_no)
        si = await _resolve_step(db, lot, koutei_group_step_id)
        if lot["koutei_joutai_kbn"] == "RUN" and (lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"]) == (
                si["bop_shiyou_kasho_id"], si["koutei_group_step_id"]):
            j = await _active_jisseki(db, lot["lot_id"])
            ws = await _jisseki_workers(db, j["koutei_jisseki_id"]) if j else []
            t = _chakushu_jikoku(j["chakushu_nichiji"], k["timezone"]) if j else ""
            raise GyoumuError("TACHAKUSHU", sagyousha_mei=ws[0]["sagyousha_mei"] if ws else "", chakushu_jikoku=t,
                              koutei_jisseki_id=j["koutei_jisseki_id"] if j else None)
        errs = await _kenshou(db, lot, k, si)
        if errs:
            raise juuyou_jun(errs)[0]   # 画面と同じ「最も重要な1つ」
        types = await souchi_katashiki_of_koutei(db, si["koutei_id"])
        dev = None
        if types:
            if not souchi_cd:
                raise GyoumuError("SOUCHI_MI_SCAN", hitsuyou_katashiki="・".join(t["souchi_katashiki_cd"] for t in types))
            dev = await _kenshou_souchi(db, souchi_cd, k, si)
        elif souchi_cd:
            dev = await _kenshou_souchi(db, souchi_cd, k, si)
        w = await get_sagyousha(db, sagyousha_cd, lot["shoyuu_houjin_id"])
        ku = await get_sagyouku(db, k["kyoten_id"], sagyouku_cd)
        now = utcnow()
        no = await next_doc_no(db, "T_KOUTEI_JISSEKI", "koutei_jisseki_no", "WR", k, now)
        jid = await insert(db, "T_KOUTEI_JISSEKI", {
            "houjin_id": lot["shoyuu_houjin_id"], "koutei_jisseki_no": no, "lot_id": lot["lot_id"],
            "bop_shiyou_kasho_id": si["bop_shiyou_kasho_id"], "koutei_group_step_id": si["koutei_group_step_id"],
            "jisshi_kyoten_id": k["kyoten_id"], "sagyouku_id": ku["sagyouku_id"] if ku else None,
            "chakushu_nichiji": now, "joutai_kbn": "STARTED", "nyuuryoku_houshiki_kbn": nyuuryoku_houshiki,
            "tanmatsu_torihiki_id": tanmatsu_torihiki_id}, user, S_KAISHI)
        await insert(db, "T_KOUTEI_JISSEKI_SAGYOUSHA", {"koutei_jisseki_id": jid, "sagyousha_id": w["sagyousha_id"],
                                                        "tsuika_nichiji": now}, user, S_KAISHI)
        if dev:
            await insert(db, "T_KOUTEI_JISSEKI_SOUCHI", {"koutei_jisseki_id": jid, "souchi_id": dev["souchi_id"]},
                         user, S_KAISHI)
        await insert(db, "T_KOUTEI_JISSEKI_LOT", {"koutei_jisseki_id": jid, "lot_id": lot["lot_id"],
                                                  "yakuwari_kbn": "TARGET", "suuryou": D(lot["genzai_suuryou"])},
                     user, S_KAISHI)
        await insert(db, "T_KOUTEI_JISSEKI_KUKAN", {"koutei_jisseki_id": jid, "kaishi_nichiji": now}, user, S_KAISHI)
        await add_rireki(db, user, S_KAISHI, lot=lot, usage_id=si["bop_shiyou_kasho_id"],
                         step_id=si["koutei_group_step_id"], jishou="START", kyoten_id=k["kyoten_id"], jisseki_id=jid,
                         now=now)
        await lot_koushin(db, user, S_KAISHI, lot["lot_id"], {"koutei_joutai_kbn": "RUN"})
        v = await _jisseki_view(db, await _jisseki(db, jid))
        v["chakushu_jikoku"] = to_local(parse_ts(now), k.get("timezone")).strftime("%H:%M")
    v["saisou"] = False
    return v


async def _taishou_kenshou(db: Database, j: dict, genpinhyo_no: str) -> tuple[dict, dict]:
    """一緒に加工する対象として追加できるかを確かめる。OK なら (ロット, ステップ) を返す。"""
    _require(j, ACTIVE)
    first = await get_lot(db, lot_id=j["lot_id"])
    lot = await get_lot(db, genpinhyo_no)
    si = await step_info(db, j["bop_shiyou_kasho_id"], j["koutei_group_step_id"])
    w = await wariate(db, j["bop_shiyou_kasho_id"], j["koutei_group_step_id"])
    if lot["hinmoku_id"] != first["hinmoku_id"]:
        raise GyoumuError("TAISHOU_HINMOKU_CHIGAI", genpinhyo_no=lot["genpinhyo_no"], itm_cd=hinmoku_hyouji(lot),
                          hitsuyou_itm_cd=hinmoku_hyouji(first))
    if any(t["lot_id"] == lot["lot_id"] for t in await _targets(db, j["koutei_jisseki_id"])):
        raise GyoumuError("TAISHOU_TSUIKA_ZUMI", genpinhyo_no=lot["genpinhyo_no"])
    if lot["seihin_bop_id"] != first["seihin_bop_id"]:
        raise GyoumuError("TAISHOU_TSUIKA_FUKA", genpinhyo_no=lot["genpinhyo_no"], riyuu="製品BOP（版）が違います")
    if lot["fukkisaki_koutei_group_step_id"] or first["fukkisaki_koutei_group_step_id"]:
        raise GyoumuError("TAISHOU_TSUIKA_FUKA", genpinhyo_no=lot["genpinhyo_no"],
                          riyuu="リワーク中のロットは1ロットずつ加工します")
    if not (await _kanryou_tani(db, first, w))["henka"]:
        raise GyoumuError("TAISHOU_TSUIKA_FUKA", genpinhyo_no=lot["genpinhyo_no"],
                          riyuu="品目が変わらない工程は1ロットずつ着手します")
    if await _active_jisseki(db, lot["lot_id"]):
        raise GyoumuError("TAISHOU_TSUIKA_FUKA", genpinhyo_no=lot["genpinhyo_no"], riyuu="ほかの作業で着手中です")
    k = await get_kyoten(db, kyoten_id=j["jisshi_kyoten_id"])
    errs = await _kenshou(db, lot, k, si)
    if errs:
        raise juuyou_jun(errs)[0]
    return lot, si


async def taishou_kakunin(db: Database, koutei_jisseki_id: int, genpinhyo_no: str) -> dict:
    """スキャンしたロットを、作業中の工程実績で一緒に加工できるか確かめる（何も記録しない。画面の確認ダイアログ用）。

    条件: 作業中（着手・中断）、品目が変わる工程（加工・組立・選別）、最初の対象と同じ品目・同じ製品BOP（版）、
          リワーク中でない（どちらも）、同じステップの開始待ち
          （着手時の検証と同じ：保留・不合格・拠点違いなどは不可）、ほかの作業で着手中でない。
    戻り値: {'lot': lot_summary}
    例外: TAISHOU_HINMOKU_CHIGAI（品目が違う。画面は部材のスキャンとして扱う）、TAISHOU_TSUIKA_FUKA、TAISHOU_TSUIKA_ZUMI、
          着手時の検証の GyoumuError
    """
    j = await _jisseki(db, koutei_jisseki_id)
    lot, _si = await _taishou_kenshou(db, j, genpinhyo_no)
    return {"lot": lot_summary(lot)}


async def taishou_tsuika(db: Database, user: str, koutei_jisseki_id: int, genpinhyo_no: str, *,
                        sagyousha_cd: str | None = None) -> dict:
    """同じ品目のロットを、作業中の工程実績の対象に加える（一緒に加工する。完了で全部を変換の入力にする）。

    引数: sagyousha_cd＝端末で操作する作業者。渡すと、この作業に加わっていなければ SAGYOU_MI_SANKA（DESIGN_NOTES 258）
    記録: T_KOUTEI_JISSEKI_LOT（対象、ロットの現在数量）、T_LOT_KOUTEI_RIREKI（着手）、T_LOT.KOUTEI_JOUTAI_KBN＝着手中
    戻り値: {'lot': lot_summary, 'taishou': [{'genpinhyo_no','suuryou'}], 'tounyuu': 対象数量の合計（対象の単位）}
    例外: taishou_kakunin と同じ、SAGYOU_MI_SANKA
    """
    async with db.transaction():
        j = await _jisseki(db, koutei_jisseki_id)
        await _sanka_kenshou(db, j, sagyousha_cd)
        lot, si = await _taishou_kenshou(db, j, genpinhyo_no)
        now = utcnow()
        await insert(db, "T_KOUTEI_JISSEKI_LOT", {"koutei_jisseki_id": koutei_jisseki_id, "lot_id": lot["lot_id"],
                                                  "yakuwari_kbn": "TARGET", "suuryou": D(lot["genzai_suuryou"])},
                     user, S_TAISHOU)
        await add_rireki(db, user, S_TAISHOU, lot=lot, usage_id=si["bop_shiyou_kasho_id"],
                         step_id=si["koutei_group_step_id"], jishou="START", kyoten_id=j["jisshi_kyoten_id"],
                         jisseki_id=koutei_jisseki_id, now=now)
        await lot_koushin(db, user, S_TAISHOU, lot["lot_id"], {"koutei_joutai_kbn": "RUN"})
        ts = await _targets(db, koutei_jisseki_id)
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"lot": lot_summary(lot), "taishou": [{"genpinhyo_no": t["genpinhyo_no"], "suuryou": D(t["suuryou"])} for t in ts],
            "tounyuu": sum((D(t["suuryou"]) for t in ts), Decimal(0))}


async def taishou_kouho(db: Database, koutei_jisseki_id: int) -> list[dict]:
    """一緒に加工できそうなロット（同じ品目・同じステップの開始待ち・同じ拠点・保留でも不合格でもない）。画面の「候補」用。

    戻り値: [{'genpinhyo_no','suuryou','tani'}]（現品票番号順）
    """
    j = await _jisseki(db, koutei_jisseki_id)
    first = await get_lot(db, lot_id=j["lot_id"])
    return await db.query("""SELECT l.genpinhyo_no, l.genzai_suuryou AS suuryou, l.tani FROM T_LOT l
                              WHERE l.sakujo_flg = 0 AND l.hinmoku_id = $1 AND l.genzai_bop_shiyou_kasho_id = $2
                                AND l.genzai_koutei_group_step_id = $3 AND l.koutei_joutai_kbn = 'WAIT'
                                AND l.shozai_kyoten_id = $4 AND l.horyuu_flg = 0 AND l.hinshitsu_joutai_kbn <> 'FAIL'
                                AND l.butsuri_joutai_kbn = 'WIP' AND l.genzai_suuryou > 0 AND l.lot_id <> $5
                              ORDER BY l.genpinhyo_no""",
                          [first["hinmoku_id"], j["bop_shiyou_kasho_id"], j["koutei_group_step_id"], j["jisshi_kyoten_id"],
                           first["lot_id"]])


async def scan_hantei(db: Database, koutei_jisseki_id: int, genpinhyo_no: str) -> dict:
    """作業中に読んだ現品票が、この作業の何にあたるかを判定する（何も記録しない。作業画面のスキャンの振り分け。
    DESIGN_NOTES 234）。

    'TAISHOU' … 最初の対象と同じ品目のロット（先に判定する。流す品目が原材料〈RAW〉の工程でも部材にしない。
                DESIGN_NOTES 261）。品目が変わる工程なら一緒に加工の確認（taishou_kakunin）に回す
    'BUZAI'   … この作業の部材の品目、または原材料（品目区分 RAW）のロット。部材の照合（buzai_scan）に回す
                （部材の品目でなければ buzai_scan が BUZAI_HINMOKU_CHIGAI を返す）
    'BETSU'   … それ以外（別の仕掛・在庫のロット）。部材の誤りとして扱わず、画面はそのロットを開くかを聞く
    戻り値: {'kind', 'lot': lot_summary＋{'step_no','koutei_mei'}（今のステップ。工程がすべて終わったロットは None）}
    例外: LOT_NASHI、JISSEKI_NASHI
    """
    j = await _jisseki(db, koutei_jisseki_id)
    first = await get_lot(db, lot_id=j["lot_id"])
    lot = await get_lot(db, genpinhyo_no)
    si = None
    if lot["genzai_koutei_group_step_id"] is not None:
        si = (await step_info_many(db, [(lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"])])).get(
            (lot["genzai_bop_shiyou_kasho_id"], lot["genzai_koutei_group_step_id"]))
    buzai = await _buzai_list(db, first, j["bop_shiyou_kasho_id"], j["koutei_group_step_id"], Decimal(0), None)
    if lot["hinmoku_id"] == first["hinmoku_id"]:
        # 流す品目そのもの（最初の対象と同じ品目）は、原材料（RAW）の品目でも部材にしない（DESIGN_NOTES 261）
        kind = "TAISHOU"
    elif lot["hinmoku_id"] in {b["hinmoku_id"] for b in buzai} or lot["hinmoku_kbn"] == "RAW":
        kind = "BUZAI"
    else:
        kind = "BETSU"
    out = lot_summary(lot)
    out.update({"step_no": si["step_no"] if si else None, "koutei_mei": si["koutei_mei"] if si else None})
    return {"kind": kind, "lot": out}


async def sagyousha_tsuika(db: Database, user: str, koutei_jisseki_id: int, sagyousha_cd: str) -> dict:
    """作業者を追加する（「その他」→作業者を追加、または「作業に加わる」）。

    記録: T_KOUTEI_JISSEKI_SAGYOUSHA 1行（追加日時つき。工数は追加日時から数える）
    戻り値: {'sagyousha': [{'sagyousha_cd','sagyousha_mei','tsuika_nichiji','kousuu_fun'}]}
    例外: SAGYOUSHA_JUUFUKU（同じ作業者を重ねて追加）、JISSEKI_JOUTAI
    """
    async with db.transaction():
        j = await _jisseki(db, koutei_jisseki_id)
        _require(j, ACTIVE)
        w = await get_sagyousha(db, sagyousha_cd, j["houjin_id"])
        ex = await one(db, "SELECT 1 AS x FROM T_KOUTEI_JISSEKI_SAGYOUSHA WHERE koutei_jisseki_id = $1 AND sagyousha_id = $2 "
                           "AND sakujo_flg = 0", [koutei_jisseki_id, w["sagyousha_id"]])
        if ex:
            raise GyoumuError("SAGYOUSHA_JUUFUKU", sagyousha_mei=w["sagyousha_mei"])
        await insert(db, "T_KOUTEI_JISSEKI_SAGYOUSHA", {"koutei_jisseki_id": koutei_jisseki_id,
                                                        "sagyousha_id": w["sagyousha_id"], "tsuika_nichiji": utcnow()},
                     user, S_SAGYOUSHA)
        ws = await _jisseki_workers(db, koutei_jisseki_id)
    return {"sagyousha": [{"sagyousha_cd": x["sagyousha_cd"], "sagyousha_mei": x["sagyousha_mei"],
                           "tsuika_nichiji": x["tsuika_nichiji"], "kousuu_fun": x["kousuu_fun"]} for x in ws]}


# ---------------------------------------------------------------------------
# 部材スキャン
# ---------------------------------------------------------------------------
async def buzai_scan(db: Database, user: str, koutei_jisseki_id: int, genpinhyo_no: str, suuryou=None, *,
                     sagyousha_cd: str | None = None) -> dict:
    """部材の現品票を照合する。照合OKの行だけを T_KOUTEI_JISSEKI_LOT（区分＝投入部材）に保存する。

    使用量の既定＝min(その品目の不足量, 部材ロットの使える数量)。suuryou を渡せばその値（不足量を上限）。
    使える数量＝現在数量 − ほかの作業中（着手・中断）の工程実績がすでに読み込んだ数量（DESIGN_NOTES 95）。
    部材の数量はまだ減らさない（完了時のロット変換で減らす）。読み込んだ部材ロットは、完了か着手の取消まで
    移動・出荷・分割・統合・配分・処置・着手ができない（BUZAI_SHIYOU_CHUU）。
    戻り値: {'status': 'OK'|'FUSOKU', 'genpinhyo_no', 'suuryou'（今回の使用量）, 'buzai': 該当品目の行（_buzai_list の形）,
             'message': None | BUZAI_FUSOKU の to_dict（06章 No8「あと 0.39 L。もう1本スキャンしてください」）,
             'buzai_list': 全部材の行, 'nokori_tensuu': 未完了の品目数}
    例外: BUZAI_HINMOKU_CHIGAI（No7。記録しない）、BUZAI_SHIYOU_FUKA（保留中・不合格・消費済・着手中・
          ほかの作業で使い切り など。No7）、SAGYOU_MI_SANKA（sagyousha_cd を渡し、その作業者がこの作業に加わっていない。
          DESIGN_NOTES 231）、KIGEN_GIRE（使用期限切れ）、HAIBUN_ZUMI（出荷の準備に配分済み）、HIKIATE_ZUMI（受注の引当を割る）、BUZAI_JUUFUKU、BUZAI_SUMI、BUZAI_FUYOU（必要量が 0。DESIGN_NOTES 216）、BUZAI_HITSUYOU_NASHI、JISSEKI_JOUTAI、LOT_NASHI
    """
    async with db.transaction():
        j = await _jisseki(db, koutei_jisseki_id)
        _require(j, ("STARTED",))
        await _sanka_kenshou(db, j, sagyousha_cd)
        target = await get_lot(db, lot_id=j["lot_id"])
        tq = await _target_qty(db, koutei_jisseki_id)
        rows = await _buzai_list(db, target, j["bop_shiyou_kasho_id"], j["koutei_group_step_id"], tq, koutei_jisseki_id)
        if not rows:
            raise GyoumuError("BUZAI_HITSUYOU_NASHI")
        lot = await get_lot(db, genpinhyo_no)
        row = next((r for r in rows if r["hinmoku_id"] == lot["hinmoku_id"]), None)
        if row is None:
            need = next((r for r in rows if r["joutai"] == "MI"), None) or \
                next((r for r in rows if r["joutai"] != "SUMI"), rows[0])
            raise GyoumuError("BUZAI_HINMOKU_CHIGAI", yonda_itm_cd=hinmoku_hyouji(lot), hitsuyou_mei=need["hinmoku_mei"],
                              hitsuyou_itm_cd=hinmoku_hyouji(need), hinmoku_id=need["hinmoku_id"])
        if row["fuyou"]:   # 必要量が 4桁でも 0：スキャンは要らない（DESIGN_NOTES 216）
            raise GyoumuError("BUZAI_FUYOU", hitsuyou_mei=row["hinmoku_mei"], hitsuyou_itm_cd=hinmoku_hyouji(row))
        riyuu = None
        if lot["horyuu_flg"]:
            riyuu = "保留中"
        elif lot["hinshitsu_joutai_kbn"] == "FAIL":
            riyuu = "不合格"
        elif lot["butsuri_joutai_kbn"] not in ("STOCK", "WIP") or D(lot["genzai_suuryou"]) <= 0:
            riyuu = label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"]) if D(lot["genzai_suuryou"]) > 0 else "残数なし"
        elif lot["shozai_kyoten_id"] != j["jisshi_kyoten_id"]:
            riyuu = f"{lot['shozai_kyoten_mei']}にある部材"
        elif lot["koutei_joutai_kbn"] == "RUN":
            riyuu = "着手中"
        if riyuu:
            raise GyoumuError("BUZAI_SHIYOU_FUKA", genpinhyo_no=lot["genpinhyo_no"], riyuu=riyuu,
                              hinmoku_id=lot["hinmoku_id"])
        if e := kigen_gire(lot):   # 使用期限切れの部材は投入しない（DESIGN_NOTES 172）
            raise e
        from .idou import haibun_zumi_check
        await haibun_zumi_check(db, lot)
        if any(x["genpinhyo_no"] == lot["genpinhyo_no"] for x in row["lots"]):
            raise GyoumuError("BUZAI_JUUFUKU", genpinhyo_no=lot["genpinhyo_no"])
        if row["fusoku"] <= 0:
            raise GyoumuError("BUZAI_SUMI", hitsuyou_mei=row["hinmoku_mei"], hitsuyou_itm_cd=hinmoku_hyouji(row))
        yoyaku = await _buzai_yoyaku(db, lot["lot_id"], koutei_jisseki_id)
        avail = D(lot["genzai_suuryou"]) - yoyaku
        # 受注の引当中は使わない（使えるのは 現在数量−読み込み済み−引当中。それを超える指定・空きが無いときは止める）
        jk = await H.joukyou(db, lot["lot_id"])
        if jk["hikiate"] > 0:
            if avail - jk["hikiate"] <= 0 or (suuryou is not None and D(suuryou) > avail - jk["hikiate"]):
                await H.check_aki(db, lot, D(suuryou) if suuryou is not None else avail, yoyaku=yoyaku)
            avail -= jk["hikiate"]
        if avail <= 0:
            raise GyoumuError("BUZAI_SHIYOU_FUKA", genpinhyo_no=lot["genpinhyo_no"],
                              riyuu=f"ほかの作業（{lot['buzai_shiyou_jisseki_no']}）で使い切る予定", hinmoku_id=lot["hinmoku_id"])
        q = min(row["fusoku"], avail) if suuryou is None else min(D(suuryou), row["fusoku"], avail)
        if q <= 0:
            raise GyoumuError("SUURYOU_FUSEI", suuryou=suuryou)
        await insert(db, "T_KOUTEI_JISSEKI_LOT", {"koutei_jisseki_id": koutei_jisseki_id, "lot_id": lot["lot_id"],
                                                  "yakuwari_kbn": "MATERIAL", "suuryou": q}, user, S_BUZAI)
        rows = await _buzai_list(db, target, j["bop_shiyou_kasho_id"], j["koutei_group_step_id"], tq, koutei_jisseki_id)
    row = next(r for r in rows if r["hinmoku_id"] == lot["hinmoku_id"])
    msg = None
    if row["fusoku"] > 0:
        msg = GyoumuError("BUZAI_FUSOKU", fusoku=norm(row["fusoku"]), tani=row["tani"]).to_dict()
    return {"status": "FUSOKU" if row["fusoku"] > 0 else "OK", "genpinhyo_no": lot["genpinhyo_no"], "suuryou": q,
            "buzai": row, "message": msg, "buzai_list": rows,
            "nokori_tensuu": sum(1 for r in rows if r["joutai"] != "SUMI")}


# ---------------------------------------------------------------------------
# 中断・再開・不良
# ---------------------------------------------------------------------------
async def _buzai_yoyaku(db: Database, lot_id: int, jogai_jisseki_id: int | None = None) -> Decimal:
    """作業中（着手・中断）の工程実績が投入部材として読み込んだ数量の合計（jogai_jisseki_id の分は除く）。"""
    r = await one(db, """SELECT COALESCE(sum(x.suuryou), 0) AS q FROM T_KOUTEI_JISSEKI_LOT x
                          JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = x.koutei_jisseki_id
                         WHERE x.lot_id = $1 AND x.yakuwari_kbn = 'MATERIAL' AND x.sakujo_flg = 0 AND j.sakujo_flg = 0
                           AND j.joutai_kbn IN ('STARTED','PAUSED') AND j.koutei_jisseki_id <> $2""",
                  [lot_id, jogai_jisseki_id or 0])
    return D(r["q"])


async def _buzai_kanryou_kenshou(db: Database, j: dict) -> None:
    """完了の前に、読み込んだ部材ロットがまだ使えるか（保留・不合格・状態・所在・数量）を確かめる。
    使えなければ BUZAI_KANRYOU_FUKA（何も記録しない）。"""
    rows = await db.query("""SELECT x.lot_id, sum(x.suuryou) AS suuryou FROM T_KOUTEI_JISSEKI_LOT x
                              WHERE x.koutei_jisseki_id = $1 AND x.yakuwari_kbn = 'MATERIAL' AND x.sakujo_flg = 0
                              GROUP BY x.lot_id ORDER BY min(x.koutei_jisseki_lot_id)""", [j["koutei_jisseki_id"]])
    for m in rows:
        ml = await get_lot(db, lot_id=m["lot_id"])
        if ml["horyuu_flg"]:
            riyuu = "保留中"
        elif ml["hinshitsu_joutai_kbn"] == "FAIL":
            riyuu = "不合格"
        elif ml["butsuri_joutai_kbn"] not in ("STOCK", "WIP"):
            riyuu = label("BUTSURI_JOUTAI_KBN", ml["butsuri_joutai_kbn"])
        elif e := kigen_gire(ml):   # 読み込んだ後で期限が切れた（DESIGN_NOTES 172）
            riyuu = f"使用期限（{e.detail['kigen']}）切れ"
        elif ml["shozai_kyoten_id"] != j["jisshi_kyoten_id"]:
            riyuu = f"{ml['shozai_kyoten_mei']}にある"
        elif D(ml["genzai_suuryou"]) < D(m["suuryou"]):
            riyuu = f"残り {norm(D(ml['genzai_suuryou']))} {ml['tani']}（使う数量 {norm(D(m['suuryou']))}）"
        elif D(ml["genzai_suuryou"]) - (hk := (await H.joukyou(db, m["lot_id"]))["hikiate"]) < D(m["suuryou"]):
            riyuu = f"受注の引当 {norm(hk)} {ml['tani']} があります（使う数量 {norm(D(m['suuryou']))}）"
        else:
            continue
        raise GyoumuError("BUZAI_KANRYOU_FUKA", genpinhyo_no=ml["genpinhyo_no"], riyuu=riyuu)


async def chuudan(db: Database, user: str, koutei_jisseki_id: int, chuudan_riyuu_cd: str, *,
                  sagyousha_cd: str | None = None) -> dict:
    """中断：作業中の区間を中断理由つきで閉じ、工程実績を中断にする（ロットは着手中のまま）。
    理由が装置異常なら、使っている装置（稼働のもの）を停止（理由＝故障）にし、装置状態履歴にこの工程実績を結ぶ。同じ装置で作業中の
    ほかの工程実績も中断になる（souchi.chuudan_teishi。DESIGN_NOTES 179）。

    戻り値: _jisseki_view の dict ＋ 'souchi_teishi': [停止にした装置コード]
    引数: sagyousha_cd＝端末で操作する作業者。渡すと、この作業に加わっていなければ SAGYOU_MI_SANKA（DESIGN_NOTES 231）
    例外: CHUUDAN_RIYUU_HITSUYOU、JISSEKI_JOUTAI、SAGYOU_MI_SANKA
    """
    if not chuudan_riyuu_cd or chuudan_riyuu_cd not in [c for c, _j, _e in CODES["CHUUDAN_RIYUU_CD"]]:
        raise GyoumuError("CHUUDAN_RIYUU_HITSUYOU")
    async with db.transaction():
        j = await _jisseki(db, koutei_jisseki_id)
        _require(j, ("STARTED",))
        await _sanka_kenshou(db, j, sagyousha_cd)
        now = utcnow()
        await _close_kukan(db, user, S_CHUUDAN, koutei_jisseki_id, now, chuudan_riyuu_cd)
        await update(db, "T_KOUTEI_JISSEKI", koutei_jisseki_id, {"joutai_kbn": "PAUSED"}, user, S_CHUUDAN)
        teishi = await souchi.chuudan_teishi(db, user, S_CHUUDAN, koutei_jisseki_id, chuudan_riyuu_cd, now)
        return {**await _jisseki_view(db, await _jisseki(db, koutei_jisseki_id)), "souchi_teishi": teishi}


async def saikai(db: Database, user: str, koutei_jisseki_id: int, *, sagyousha_cd: str | None = None) -> dict:
    """再開：保留（対象ロットのすべて。一緒に加工する対象を含む）と装置（稼働状態）を再検証し、新しい区間を始めて
    工程実績を着手に戻す。装置がこの工程実績の中断（装置異常）で止めた停止のままなら、稼働に戻してから再開する。別の停止・
    保全中・廃止なら SOUCHI_KADOU_FUKA（souchi.saikai_fukki。DESIGN_NOTES 179）。

    戻り値: _jisseki_view の dict ＋ 'souchi_fukki': [稼働に戻した装置コード]
    引数: sagyousha_cd＝端末で操作する作業者。渡すと、この作業に加わっていなければ SAGYOU_MI_SANKA（DESIGN_NOTES 231）
    例外: HORYUU_CHUU・KIGEN_GIRE（文言の頭に対象ロットの現品票番号）、SOUCHI_KADOU_FUKA、JISSEKI_JOUTAI、SAGYOU_MI_SANKA
    """
    async with db.transaction():
        j = await _jisseki(db, koutei_jisseki_id)
        _require(j, ("PAUSED",))
        await _sanka_kenshou(db, j, sagyousha_cd)
        await _taishou_horyuu_kenshou(db, koutei_jisseki_id)
        now = utcnow()
        fukki = await souchi.saikai_fukki(db, user, S_SAIKAI, koutei_jisseki_id, now)
        await insert(db, "T_KOUTEI_JISSEKI_KUKAN", {"koutei_jisseki_id": koutei_jisseki_id, "kaishi_nichiji": now},
                     user, S_SAIKAI)
        await update(db, "T_KOUTEI_JISSEKI", koutei_jisseki_id, {"joutai_kbn": "STARTED"}, user, S_SAIKAI)
        return {**await _jisseki_view(db, await _jisseki(db, koutei_jisseki_id)), "souchi_fukki": fukki}


async def furyou_touroku(db: Database, user: str, koutei_jisseki_id: int, furyou: dict, *,
                         sagyousha_cd: str | None = None) -> dict:
    """作業中の不良を理由ごとに数える（右の「不良」）。渡した理由の数で置き換える（0 の理由は行を消す）。

    引数: furyou＝{不良理由コード: 数}（例 {'DAKON': 3, 'IBUTSU': 1}）
    数量の受払はまだ動かさない（完了時に分割または変換の出力で切り出す）。
    戻り値: {'furyou': {理由コード: Decimal}, 'goukei': Decimal}
    sagyousha_cd＝端末で操作する作業者。渡すと、この作業に加わっていなければ SAGYOU_MI_SANKA（DESIGN_NOTES 231）
    例外: FURYOU_RIYUU_FUMEI、SUURYOU_FUSEI、JISSEKI_JOUTAI、SAGYOU_MI_SANKA
    """
    async with db.transaction():
        j = await _jisseki(db, koutei_jisseki_id)
        _require(j, ACTIVE)
        await _sanka_kenshou(db, j, sagyousha_cd)
        si = await step_info(db, j["bop_shiyou_kasho_id"], j["koutei_group_step_id"])
        await _save_furyou(db, user, S_FURYOU, j, si, furyou)
        f = await _furyou_rows(db, koutei_jisseki_id)
    return {"furyou": f, "goukei": sum(f.values(), Decimal(0))}


async def _save_furyou(db, user, shori, j, si, furyou: dict):
    valid = [x["code"] for x in furyou_riyuu_list(si["koutei_cd"])]
    cur = {r["furyou_riyuu_cd"]: r for r in await db.query(
        "SELECT koutei_jisseki_furyou_id, furyou_riyuu_cd, furyou_suu FROM T_KOUTEI_JISSEKI_FURYOU "
        "WHERE koutei_jisseki_id = $1 AND sakujo_flg = 0", [j["koutei_jisseki_id"]])}
    for cd, n in (furyou or {}).items():
        if cd not in valid:
            raise GyoumuError("FURYOU_RIYUU_FUMEI", riyuu_cd=cd)
        q = D(n)
        if q < 0:
            raise GyoumuError("SUURYOU_FUSEI", suuryou=n)
        if cd in cur:
            if q == 0:
                await update(db, "T_KOUTEI_JISSEKI_FURYOU", cur[cd]["koutei_jisseki_furyou_id"], {"sakujo_flg": 1},
                             user, shori)
            else:
                await update(db, "T_KOUTEI_JISSEKI_FURYOU", cur[cd]["koutei_jisseki_furyou_id"], {"furyou_suu": q},
                             user, shori)
        elif q > 0:
            await insert(db, "T_KOUTEI_JISSEKI_FURYOU", {"koutei_jisseki_id": j["koutei_jisseki_id"],
                                                         "furyou_riyuu_cd": cd, "furyou_suu": q}, user, shori)


# ---------------------------------------------------------------------------
# 保留
# ---------------------------------------------------------------------------
async def horyuu_chuudan(db: Database, user: str, shori: str, lot_id: int, now) -> int | None:
    """保留にしたロットを対象にした作業中（着手）の工程実績があれば、入力済みの内容で中断にする（区間を閉じる。作業時間に
    数えない）。保留（horyuu）とトレースの一括保留が使う（DESIGN_NOTES 159）。戻り値: 中断にした工程実績のID（無ければ None）"""
    j = await _active_jisseki(db, lot_id)
    if j and j["joutai_kbn"] == "STARTED":
        await _close_kukan(db, user, shori, j["koutei_jisseki_id"], now, None)
        await update(db, "T_KOUTEI_JISSEKI", j["koutei_jisseki_id"], {"joutai_kbn": "PAUSED"}, user, shori)
        return j["koutei_jisseki_id"]
    return None


async def horyuu(db: Database, user: str, genpinhyo_no: str, horyuu_riyuu_kbn: str, bikou: str | None = None,
                 futekigou_id: int | None = None) -> dict:
    """保留：T_LOT_HORYUU を登録し HORYUU_FLG＝1。作業中の工程実績があれば入力済みの内容で中断にする。
    受注に引き当てたロットなら、その引当（引当中）を自動で外す（止めない。DESIGN_NOTES 125）。

    引数: horyuu_riyuu_kbn＝QUALITY/CUSTOMER/INVEST/OTHER、bikou＝画面に出す説明（例「品質の調査」）
    戻り値: {'lot_horyuu_id', 'lot': lot_summary, 'chuudan_koutei_jisseki_id': int|None,
             'jidou_kaijo': [{'juchu_no','gyou_no','genpinhyo_no','suuryou','riyuu'}]（自動で外した引当）}
    """
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        now = utcnow()
        hid = await insert(db, "T_LOT_HORYUU", {"houjin_id": lot["shoyuu_houjin_id"], "lot_id": lot["lot_id"],
                                                "horyuu_riyuu_kbn": horyuu_riyuu_kbn, "futekigou_id": futekigou_id,
                                                "horyuu_nichiji": now, "bikou": bikou}, user, S_HORYUU)
        await lot_koushin(db, user, S_HORYUU, lot["lot_id"], {"horyuu_flg": 1})
        jid = await horyuu_chuudan(db, user, S_HORYUU, lot["lot_id"], now)
        kaijo = await H.seiri(db, user, S_HORYUU, [lot["lot_id"]], f"保留（{bikou or label('HORYUU_RIYUU_KBN', horyuu_riyuu_kbn)}）", now)
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"lot_horyuu_id": hid, "lot": lot_summary(lot), "chuudan_koutei_jisseki_id": jid, "jidou_kaijo": kaijo}


async def horyuu_kaijo(db: Database, user: str, genpinhyo_no: str) -> dict:
    """保留の解除：解除されていない保留をすべて解除し HORYUU_FLG＝0。戻り値: {'kaijo_kensuu', 'lot': lot_summary}"""
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        rows = await db.query("SELECT lot_horyuu_id FROM T_LOT_HORYUU WHERE lot_id = $1 AND kaijo_nichiji IS NULL "
                              "AND sakujo_flg = 0", [lot["lot_id"]])
        if not rows:
            raise GyoumuError("HORYUU_NASHI")
        now = utcnow()
        for r in rows:
            await update(db, "T_LOT_HORYUU", r["lot_horyuu_id"], {"kaijo_nichiji": now, "kaijosha": user}, user,
                         S_HORYUU_KAIJO)
        await lot_koushin(db, user, S_HORYUU_KAIJO, lot["lot_id"], {"horyuu_flg": 0})
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"kaijo_kensuu": len(rows), "lot": lot_summary(lot)}


# ---------------------------------------------------------------------------
# 完了
# ---------------------------------------------------------------------------
async def kanryou(db: Database, user: str, koutei_jisseki_id: int, *, ryouhin_suu=None, rank_suu: dict | None = None,
                  furyou: dict | None = None, sagyousha_cd: str | None = None) -> dict:
    """「完了を登録」。1トランザクションで工程実績の完了から受払・新ロット・発行履歴までを確定する。

    引数:
        ryouhin_suu … 良品数（品目が変わらない工程、または産出品目が1つの工程）
        rank_suu    … ランク別の数 {ランクコード: 数}（産出品目が複数＝ランク選別の工程。ランクコード＝産出品目の SUB1）
        furyou      … 不良の理由別の数 {理由コード: 数}。省略時は作業中に登録した数（furyou_touroku）を使う
        sagyousha_cd … 端末で操作する作業者。渡すと、この作業に加わっていなければ SAGYOU_MI_SANKA（DESIGN_NOTES 231）
    検証: 部材がすべて照合済み（BUZAI_MI_SCAN）、対象ロットのすべて（一緒に加工する対象を含む）がまだ使える
        （保留 HORYUU_CHUU・不合格 FUGOUKAKU・使用期限切れ KIGEN_GIRE・状態や数量 LOT_SHIYOU_FUKA。文言の頭に現品票番号。DESIGN_NOTES 152）、
        読み込んだ部材ロットがまだ使える（保留・不合格・状態・所在・数量。BUZAI_KANRYOU_FUKA）、良品（ランク計）＋不良＝投入数（超過 SUURYOU_CHOUKA＝06章 No9、不足 SUURYOU_FUSOKU）
    数量の単位: 品目が変わる工程は産出品目の基準単位で入れる。投入は単位換算マスタで換算する（例 3 フープ → 15000 個）。
        換算が無ければ TANI_KANSAN_NASHI。対象ロットが複数（taishou_tsuika）なら投入はその合計で、全部を変換の入力にする。
    品目が変わらないステップ: ロット変換を作らず、ロットの現在ステップを既定の行き先へ進める（工程状態＝待ち）。
        不良があれば分割（種別＝分割）で品質＝不合格の新ロットを切り出し、保留置場に置く。
        部材を使ったときは種別＝加工の変換で部材→対象ロットの投入を記録する（DESIGN_NOTES）。
    品目が変わる・ランク選別のステップ: T_LOT_HENKAN（加工・組立・選別）と入力（対象ロット全量＋部材）・出力（産出ロットごと）、
        新ロット（仕掛中、既定の行き先の待ち）と現品票（産出時発行）、受払（投入−・産出＋）を記録。対象ロットは消費済・数量0。
    リワークの復帰先（どちらの種類の工程でも）か良品が0なら対象ロットの戻り先・復帰先を空にしてリワークの不適合を完了にし、
        空にする前の戻り先・復帰先を工程実績の MAE_MODORISAKI_・MAE_FUKKISAKI_KOUTEI_GROUP_STEP_ID に残す（DESIGN_NOTES 203・204・207。
        産出は受け継がない）。リワークの途中の品目が変わる工程では良品の産出1ロットが戻り先・復帰先を受け継ぎ、不適合をそのロットへ
        付け替える（良品のランクが2つ以上なら REWORK_RANK_FUKUSUU）。切り出す不良はリワークを受け継がない（DESIGN_NOTES 206）。
    対象ロットと投入部材のロットの完了の前の物理状態を工程実績ロットの MAE_BUTSURI_JOUTAI_KBN に残す（DESIGN_NOTES 205・215）。
    戻り値:
      {'koutei_jisseki': _jisseki_view, 'lot_henkan_nos': [..], 'moto_lot': lot_summary,
       'kekka': {'tounyuu','ryouhin','furyou', 'rank': {ランク: 数}},
       'lots': [{'lot_id','genpinhyo_no','shutsuryoku_kbn'（GOOD/RANK/NG）,'rank_cd','itm_cd','sub1','hinmoku_mei',
                 'suuryou','shinki': bool（新しい現品票か）,'ikisaki': ikisaki_result（行き先が無い良品は 'hikitsugi'＝
                 次の製品の候補 {'joutai','kouho','errors','torikeshi_dekiru'}。候補が無い・対象外なら None）}],
       'label_maisuu': 新しく発行した現品票の枚数}
    """
    async with db.transaction():
        j = await _jisseki(db, koutei_jisseki_id)
        _require(j, ACTIVE)
        await _sanka_kenshou(db, j, sagyousha_cd)
        await _taishou_kanryou_kenshou(db, koutei_jisseki_id)
        lot = await get_lot(db, lot_id=j["lot_id"])
        si = await step_info(db, j["bop_shiyou_kasho_id"], j["koutei_group_step_id"])
        k = await get_kyoten(db, kyoten_id=j["jisshi_kyoten_id"])
        w = await wariate(db, j["bop_shiyou_kasho_id"], j["koutei_group_step_id"])
        tq = await _target_qty(db, koutei_jisseki_id)
        buzai = await _buzai_list(db, lot, j["bop_shiyou_kasho_id"], j["koutei_group_step_id"], tq, koutei_jisseki_id)
        mi = sum(1 for b in buzai if b["joutai"] != "SUMI")
        if mi:
            raise GyoumuError("BUZAI_MI_SCAN", nokori_tensuu=mi)
        await _buzai_kanryou_kenshou(db, j)
        if furyou is not None:
            await _save_furyou(db, user, S_KANRYOU, j, si, furyou)
        f = await _furyou_rows(db, koutei_jisseki_id)
        fsum = sum(f.values(), Decimal(0))
        outs = w["OUT"]
        kt = await _kanryou_tani(db, lot, w)
        henka, f_kansan = kt["henka"], kt["keisuu"]
        tq_c = q4(tq * f_kansan)            # 完了入力の単位での投入
        targets = await _targets(db, koutei_jisseki_id)
        if len(targets) > 1 and not henka:
            raise GyoumuError("TAISHOU_TSUIKA_FUKA", genpinhyo_no=targets[1]["genpinhyo_no"],
                              riyuu="品目が変わらない工程は1ロットずつ完了します")
        plan = []  # (hinmoku row, qty, kbn, rank_cd)
        if len(outs) > 1:
            rmap = {(o["sub1"] or o["itm_cd"]): o for o in outs}
            for rc in (rank_suu or {}):
                if rc not in rmap:
                    raise GyoumuError("RANK_FUMEI", rank_cd=rc)
            for rc, o in rmap.items():
                q = D((rank_suu or {}).get(rc, 0))
                if q < 0:
                    raise GyoumuError("SUURYOU_FUSEI", suuryou=q)
                plan.append((o, q, "RANK", rc))
        else:
            q = D(ryouhin_suu if ryouhin_suu is not None else 0)
            if q < 0:
                raise GyoumuError("SUURYOU_FUSEI", suuryou=ryouhin_suu)
            item = outs[0] if (henka and outs) else {"hinmoku_id": lot["hinmoku_id"], "itm_cd": lot["itm_cd"],
                                                     "sub1": lot["sub1"], "hinmoku_mei": lot["hinmoku_mei"],
                                                     "kijun_tani": lot["tani"]}
            plan.append((item, q, "GOOD", None))
        good = sum((p[1] for p in plan), Decimal(0))
        nokori = tq_c - good - fsum
        if nokori < 0:
            raise GyoumuError("SUURYOU_CHOUKA", nokori=norm(nokori))
        if nokori > 0:
            raise GyoumuError("SUURYOU_FUSOKU", nokori=norm(nokori))
        # リワーク（DESIGN_NOTES 206・207）：復帰先のステップか、良品が無い（全部が不良）ならこの完了でリワークを終える。
        # そうでなければリワークは続き、良品が受け継ぐ（品目が変わる工程では産出の良品1ロットへ。複数のランクには分けない）。
        # リワーク中のロットは一緒に加工しないので、見るのは最初の対象だけ
        fk = lot["fukkisaki_koutei_group_step_id"]
        rw_owari = bool(fk) and (fk == si["koutei_group_step_id"] or good == 0)
        rw_tsuzuku = bool(fk) and not rw_owari
        if rw_tsuzuku and henka:
            goods = [p for p in plan if p[1] > 0]
            if len(goods) > 1:
                raise GyoumuError("REWORK_RANK_FUKUSUU", rank="・".join(p[3] or hinmoku_hyouji(p[0]) for p in goods))
        now = utcnow()
        await _close_kukan(db, user, S_KANRYOU, koutei_jisseki_id, now)
        await _koushin_kousuu(db, user, S_KANRYOU, koutei_jisseki_id)
        # 対象ロットと投入部材のロットの完了の前の物理状態を残す（完了の取消で戻す。DESIGN_NOTES 205・215）
        await db.execute("""UPDATE T_KOUTEI_JISSEKI_LOT x SET mae_butsuri_joutai_kbn = l.butsuri_joutai_kbn,
                                   koushinsha = $2, koushin_nichiji = $3, koushin_shori = $4
                              FROM T_LOT l WHERE l.lot_id = x.lot_id AND x.koutei_jisseki_id = $1
                               AND x.yakuwari_kbn IN ('TARGET','MATERIAL') AND x.sakujo_flg = 0""",
                         [koutei_jisseki_id, user, now, S_KANRYOU])
        hold_basho = await hold_basho_id(db, lot["shozai_kyoten_id"])
        materials = await db.query("""SELECT x.lot_id, x.suuryou FROM T_KOUTEI_JISSEKI_LOT x
                                       WHERE x.koutei_jisseki_id = $1 AND x.yakuwari_kbn = 'MATERIAL' AND x.sakujo_flg = 0
                                       ORDER BY x.koutei_jisseki_lot_id""", [koutei_jisseki_id])
        result_lots = []
        henkan_nos = []
        tomeoki = lot["shozai_kyoten_mei"] + " 保留置場"

        async def consume_materials(h):
            for m in materials:
                ml = await get_lot(db, lot_id=m["lot_id"])
                q = D(m["suuryou"])
                await add_input(db, user, S_KANRYOU, h["lot_henkan_id"], ml, q)
                await add_ukeharai(db, user, S_KANRYOU, lot_id=ml["lot_id"], houjin_id=ml["shoyuu_houjin_id"],
                                   hinmoku_id=ml["hinmoku_id"], kyoten_id=ml["shozai_kyoten_id"], kbn="INPUT",
                                   suuryou=-q, src_kbn="LOT_HENKAN", src_id=h["lot_henkan_id"], now=now)
                rest = D(ml["genzai_suuryou"]) - q
                vals = {"genzai_suuryou": rest}
                if rest == 0:
                    vals["butsuri_joutai_kbn"] = "CONSUMED"
                await lot_koushin(db, user, S_KANRYOU, ml["lot_id"], vals)

        await add_rireki(db, user, S_KANRYOU, lot=lot, usage_id=si["bop_shiyou_kasho_id"],
                         step_id=si["koutei_group_step_id"], jishou="COMPLETE", kyoten_id=k["kyoten_id"],
                         jisseki_id=koutei_jisseki_id, now=now)
        jvals: dict = {}   # 工程実績に足して残す値（リワークの復帰前の戻り先）
        if henka:
            kind = "SORT" if len(outs) > 1 else ("ASSY" if si["koutei_kbn"] == "ASSY" else "PROC")
            h = await create_henkan(db, user, S_KANRYOU, houjin_id=lot["shoyuu_houjin_id"], kyoten=k, shubetsu=kind,
                                    jisseki_id=koutei_jisseki_id, now=now)
            henkan_nos.append(h["lot_henkan_no"])
            tlots = []
            for t in targets:   # 対象（一緒に加工する対象を含む）を全量投入
                tl = lot if t["lot_id"] == lot["lot_id"] else await get_lot(db, lot_id=t["lot_id"])
                tlots.append(tl)
                tq1 = D(t["suuryou"])
                await add_input(db, user, S_KANRYOU, h["lot_henkan_id"], tl, tq1)
                await add_ukeharai(db, user, S_KANRYOU, lot_id=tl["lot_id"], houjin_id=tl["shoyuu_houjin_id"],
                                   hinmoku_id=tl["hinmoku_id"], kyoten_id=tl["shozai_kyoten_id"], kbn="INPUT",
                                   suuryou=-tq1, src_kbn="LOT_HENKAN", src_id=h["lot_henkan_id"], now=now)
                tvals = {"genzai_suuryou": D(tl["genzai_suuryou"]) - tq1, "butsuri_joutai_kbn": "CONSUMED",
                         "koutei_joutai_kbn": "DONE"}
                if fk and tl["lot_id"] == lot["lot_id"]:
                    # 消費する対象ロットの戻り先・復帰先は空にし、完了の取消で戻せるよう工程実績に残す。ここでリワークを
                    # 終えるなら不適合を完了にし（産出は受け継がない。DESIGN_NOTES 204・207）、続くなら良品が受け継ぐ（206）
                    tvals.update({"modorisaki_koutei_group_step_id": None, "fukkisaki_koutei_group_step_id": None})
                    jvals.update(_rw_mae(lot))
                    if rw_owari:
                        await _rework_owari(db, user, tl["lot_id"], now)
                await lot_koushin(db, user, S_KANRYOU, tl["lot_id"], tvals)
                if tl["lot_id"] != lot["lot_id"]:
                    await add_rireki(db, user, S_KANRYOU, lot=tl, usage_id=si["bop_shiyou_kasho_id"],
                                     step_id=si["koutei_group_step_id"], jishou="COMPLETE", kyoten_id=k["kyoten_id"],
                                     jisseki_id=koutei_jisseki_id, now=now)
            await consume_materials(h)
            ng_item = outs[0] if len(outs) == 1 else {"hinmoku_id": lot["hinmoku_id"], "itm_cd": lot["itm_cd"],
                                                       "sub1": lot["sub1"], "hinmoku_mei": lot["hinmoku_mei"],
                                                       "kijun_tani": lot["tani"]}
            items = [p for p in plan if p[1] > 0]
            if fsum > 0:
                # 選別の不良は投入側の品目（対象の単位）。完了入力の単位と違えば換算で戻す
                ng_q = fsum if len(outs) == 1 or f_kansan == 1 else q4(fsum / f_kansan)
                items.append((ng_item, ng_q, "NG", None))
            for item, q, kbn, rc in items:
                o_jishou = "ARRIVE"
                if kbn == "NG":
                    kouho, usage_id, step_id, kj, butsuri, hinsh, basho = [], si["bop_shiyou_kasho_id"], \
                        si["koutei_group_step_id"], "DONE", "WIP", "FAIL", hold_basho
                else:
                    kouho = await ikisaki_kouho(db, item["hinmoku_id"], si["bop_shiyou_kasho_id"],
                                                si["koutei_group_step_id"], lot["shozai_kyoten_id"])
                    if rw_tsuzuku:   # リワークを受け継ぐ良品は復帰先へ向かう（DESIGN_NOTES 206）
                        kouho, o_jishou = await _fukki_kouho(db, lot, si, fk, kouho)
                    kitei = next((c for c in kouho if c["kitei"]), None)
                    if kitei:
                        usage_id, step_id, kj, butsuri = kitei["bop_shiyou_kasho_id"], kitei["koutei_group_step_id"], \
                            "WAIT", "WIP"
                    else:
                        usage_id, step_id, kj, butsuri = si["bop_shiyou_kasho_id"], si["koutei_group_step_id"], \
                            "DONE", "STOCK"
                    hinsh, basho = "PENDING", None
                rw = ({"modorisaki_step_id": lot["modorisaki_koutei_group_step_id"], "fukkisaki_step_id": fk}
                      if rw_tsuzuku and kbn != "NG" else {})
                # 製造日・使用期限：品目が変わる産出は今日を製造日に（部材・元の期限は引き継がない）。品目が同じ産出と
                # 選別（ランク分け）は対象ロットの製造日・期限を引き継ぐ（複数なら統合と同じまとめ方。DESIGN_NOTES 170）
                if kind == "SORT" or item["hinmoku_id"] == lot["hinmoku_id"]:
                    sb, kg = seizou_kigen_matome(tlots)
                    hiki = {"seizou_bi": sb, "shiyou_kigen_bi": kg}
                else:
                    hiki = {}
                nl = await create_lot(db, user, S_KANRYOU, houjin_id=lot["shoyuu_houjin_id"],
                                      hinmoku_id=item["hinmoku_id"], suuryou=q, tani=item.get("kijun_tani") or lot["tani"],
                                      kyoten=await get_kyoten(db, kyoten_id=lot["shozai_kyoten_id"]), hakkou_kbn="OUTPUT",
                                      butsuri=butsuri, hinshitsu=hinsh, seihin_bop_id=lot["seihin_bop_id"],
                                      usage_id=usage_id, step_id=step_id, koutei_joutai=kj, basho_id=basho,
                                      gaibu_shiji_no=lot["gaibu_shiji_no"], youto=lot["youto_kbn"],
                                      seizou_shiji_id=lot["seizou_shiji_id"], **hiki, **rw, now=now)
                await add_output(db, user, S_KANRYOU, h["lot_henkan_id"], nl, q, kbn, rc)
                if rw:   # リワークの不適合（処置決定）を受け継いだロットへ付け替える（取消で戻す。DESIGN_NOTES 206）
                    await db.execute("UPDATE T_FUTEKIGOU SET lot_id = $1, koushinsha = $2, koushin_nichiji = $3, "
                                     "koushin_shori = $4 WHERE lot_id = $5 AND shochi_kbn = 'REWORK' AND joutai_kbn = 'DECIDED' "
                                     "AND sakujo_flg = 0", [nl["lot_id"], user, now, S_KANRYOU, lot["lot_id"]])
                await add_ukeharai(db, user, S_KANRYOU, lot_id=nl["lot_id"], houjin_id=nl["shoyuu_houjin_id"],
                                   hinmoku_id=nl["hinmoku_id"], kyoten_id=nl["shozai_kyoten_id"], kbn="OUTPUT",
                                   suuryou=q, src_kbn="LOT_HENKAN", src_id=h["lot_henkan_id"], now=now)
                await add_rireki(db, user, S_KANRYOU, lot=nl, usage_id=usage_id, step_id=step_id,
                                 jishou=o_jishou if rw else "ARRIVE", kyoten_id=nl["shozai_kyoten_id"],
                                 jisseki_id=koutei_jisseki_id, now=now)
                result_lots.append({**_res_lot(nl, kbn, rc, q, True),
                                    "ikisaki": ikisaki_result(kouho, tomeoki if kbn == "NG" else None)})
        else:
            if materials:
                h = await create_henkan(db, user, S_KANRYOU, houjin_id=lot["shoyuu_houjin_id"], kyoten=k,
                                        shubetsu="PROC", jisseki_id=koutei_jisseki_id, now=now)
                henkan_nos.append(h["lot_henkan_no"])
                await consume_materials(h)
                await add_output(db, user, S_KANRYOU, h["lot_henkan_id"], lot, 0, "GOOD")
            ng_lot = None
            if fsum > 0:
                lot_now = await get_lot(db, lot_id=lot["lot_id"])
                h2, news = await bunkatsu_core(db, user, S_KANRYOU, lot_now, [fsum], jisseki_id=koutei_jisseki_id,
                                               hinshitsu="FAIL", basho_id=hold_basho, shutsuryoku_kbn="NG",
                                               koutei_joutai="DONE", now=now)
                henkan_nos.append(h2["lot_henkan_no"])
                ng_lot = news[0]   # 切り出した不良はリワークを受け継がない（新しい不合格のロット。DESIGN_NOTES 206）
            # 行き先（リワーク中なら復帰先へ）
            kouho = await ikisaki_kouho(db, lot["hinmoku_id"], si["bop_shiyou_kasho_id"], si["koutei_group_step_id"],
                                        lot["shozai_kyoten_id"])
            vals = {}
            jishou = "ARRIVE"
            if rw_owari:
                vals.update({"modorisaki_koutei_group_step_id": None, "fukkisaki_koutei_group_step_id": None})
                # 完了の取消で戻せるよう、戻り先・復帰先を工程実績に残す（DESIGN_NOTES 203・207）
                jvals.update(_rw_mae(lot))
                await _rework_owari(db, user, lot["lot_id"], now)
            elif rw_tsuzuku:
                kouho, jishou = await _fukki_kouho(db, lot, si, fk, kouho)
            kitei = next((c for c in kouho if c["kitei"]), None)
            if kitei:
                vals.update({"genzai_bop_shiyou_kasho_id": kitei["bop_shiyou_kasho_id"],
                             "genzai_koutei_group_step_id": kitei["koutei_group_step_id"], "koutei_joutai_kbn": "WAIT"})
            else:
                vals.update({"koutei_joutai_kbn": "DONE", "butsuri_joutai_kbn": "STOCK"})
            await lot_koushin(db, user, S_KANRYOU, lot["lot_id"], vals)
            lot2 = await get_lot(db, lot_id=lot["lot_id"])
            if kitei:
                await add_rireki(db, user, S_KANRYOU, lot=lot2, usage_id=kitei["bop_shiyou_kasho_id"],
                                 step_id=kitei["koutei_group_step_id"], jishou=jishou, kyoten_id=lot2["shozai_kyoten_id"],
                                 jisseki_id=koutei_jisseki_id, now=now)
            result_lots.append({**_res_lot(lot2, "GOOD", None, good, False), "ikisaki": ikisaki_result(kouho)})
            if ng_lot:
                result_lots.append({**_res_lot(ng_lot, "NG", None, fsum, True), "ikisaki": ikisaki_result([], tomeoki)})
        await update(db, "T_KOUTEI_JISSEKI", koutei_jisseki_id, {"joutai_kbn": "DONE", "kanryou_nichiji": now,
                                                                "ryouhin_suu": good, "furyou_suu": fsum, **jvals},
                     user, S_KANRYOU)
        # 製造指示の完了を見直す（対象・部材・産出のロットが紐づく指示。DESIGN_NOTES 164）
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[t["lot_id"] for t in targets] + [m["lot_id"] for m in materials]
                                           + [x["lot_id"] for x in result_lots])
        for x in result_lots:   # 製品BOP の最後を終えた良品は、次の製品の候補を添える（選ぶまで在庫。DESIGN_NOTES 93）
            if not x["ikisaki"]["kouho"] and x["shutsuryoku_kbn"] != "NG":
                x["ikisaki"]["hikitsugi"] = await _hikitsugi_view(db, await get_lot(db, lot_id=x["lot_id"]))
        jv = await _jisseki_view(db, await _jisseki(db, koutei_jisseki_id))
        moto = await get_lot(db, lot_id=lot["lot_id"])
    return {"koutei_jisseki": jv, "lot_henkan_nos": henkan_nos, "moto_lot": lot_summary(moto),
            "kekka": {"tounyuu": tq_c, "ryouhin": good, "furyou": fsum,
                      "rank": {p[3]: p[1] for p in plan if p[2] == "RANK"}, "tani": kt["tani"],
                      "tounyuu_moto": tq, "moto_tani": kt["moto_tani"], "taishou": [t["genpinhyo_no"] for t in targets]},
            "lots": result_lots, "label_maisuu": sum(1 for x in result_lots if x["shinki"])}


def _rw_mae(lot: dict) -> dict:
    """リワークを終える完了で工程実績に残す、終える前の戻り先・復帰先（完了の取消で戻す。DESIGN_NOTES 203・207）。"""
    return {"mae_modorisaki_koutei_group_step_id": lot["modorisaki_koutei_group_step_id"],
            "mae_fukkisaki_koutei_group_step_id": lot["fukkisaki_koutei_group_step_id"]}


async def _fukki_kouho(db: Database, lot: dict, si: dict, fk: int, kouho: list[dict]) -> tuple[list[dict], str]:
    """リワーク中の良品の行き先：工程グループの最後か、通常の候補に復帰先があれば復帰先へ（事象＝復帰）。
    そうでなければ通常の候補のまま（事象＝到着）。lot は製品BOP・所在拠点を見るリワーク中のロット。"""
    fu = await usage_of_step(db, lot["seihin_bop_id"], fk)
    if await group_next_steps(db, si["koutei_group_step_id"]) and not any(
            c["koutei_group_step_id"] == fk for c in kouho):
        return kouho, "ARRIVE"
    fsi = await step_info(db, fu, fk)
    return [{"bop_shiyou_kasho_id": fu, "koutei_group_step_id": fk, "step_no": fsi["step_no"],
             "koutei_cd": fsi["koutei_cd"], "koutei_mei": fsi["koutei_mei"],
             "koutei_group_mei": fsi["koutei_group_mei"], "step_shubetsu_kbn": fsi["step_shubetsu_kbn"],
             "seni_shubetsu_kbn": "RETURN", "jisshi_kyoten_id": fsi["jisshi_kyoten_id"],
             "jisshi_kyoten_cd": fsi["jisshi_kyoten_cd"], "jisshi_kyoten_mei": fsi["jisshi_kyoten_mei"],
             "idou_hitsuyou": fsi["jisshi_kyoten_id"] != lot["shozai_kyoten_id"], "kitei": True}], "RETURN"


async def _rework_owari(db: Database, user: str, lot_id: int, now) -> None:
    """復帰先を完了した＝リワークの処置が終わった。処置決定のリワークの不適合を完了にする（更新処理＝完了・更新日時＝完了の日時。
    完了の取消はこの2つで、この完了で閉じた不適合を見分ける。DESIGN_NOTES 203）。"""
    await db.execute("UPDATE T_FUTEKIGOU SET joutai_kbn = 'CLOSED', koushinsha = $1, koushin_nichiji = $2, "
                     "koushin_shori = $3 WHERE lot_id = $4 AND shochi_kbn = 'REWORK' "
                     "AND joutai_kbn = 'DECIDED' AND sakujo_flg = 0", [user, now, S_KANRYOU, lot_id])


def _res_lot(l: dict, kbn: str, rank_cd, q, shinki: bool) -> dict:
    return {"lot_id": l["lot_id"], "genpinhyo_no": l["genpinhyo_no"], "shutsuryoku_kbn": kbn, "rank_cd": rank_cd,
            "itm_cd": l["itm_cd"], "sub1": l["sub1"], "hinmoku_mei": l["hinmoku_mei"], "suuryou": D(q), "shinki": shinki}


# ---------------------------------------------------------------------------
# 行き先
# ---------------------------------------------------------------------------
async def _ikisaki_context(db: Database, lot: dict) -> dict | None:
    """ロットが最後に着いた（作られた）ときの工程実績の使用箇所・ステップ。
    次の製品BOP へ引き継いだ後は、引継ぎより前の完了を使わない（前の製品BOP の行き先を出さない。DESIGN_NOTES 93）。"""
    r = await one(db, """SELECT j.bop_shiyou_kasho_id, j.koutei_group_step_id, r.koutei_jisseki_id
                           FROM T_LOT_KOUTEI_RIREKI r JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = r.koutei_jisseki_id
                          WHERE r.lot_id = $1 AND r.jishou_kbn IN ('ARRIVE','RETURN') AND r.sakujo_flg = 0
                            AND NOT EXISTS (SELECT 1 FROM T_LOT_KOUTEI_RIREKI h
                                             WHERE h.lot_id = r.lot_id AND h.jishou_kbn = 'HIKITSUGI' AND h.sakujo_flg = 0
                                               AND (h.hassei_nichiji, h.lot_koutei_rireki_id)
                                                   > (r.hassei_nichiji, r.lot_koutei_rireki_id))
                          ORDER BY r.hassei_nichiji DESC, r.lot_koutei_rireki_id DESC LIMIT 1""", [lot["lot_id"]])
    return r


async def ikisaki_kouho_shutoku(db: Database, genpinhyo_no: str) -> dict:
    """ロットの行き先の候補（登録結果の画面で選び直すとき）。

    戻り値: ikisaki_result の dict（'kouho','kitei','fukusuu','idou_hitsuyou','message'）＋
            'genzai': {'bop_shiyou_kasho_id','koutei_group_step_id'}（今入っている行き先）
    """
    lot = await get_lot(db, genpinhyo_no)
    ctx = await _ikisaki_context(db, lot)
    kouho = []
    if ctx and lot["koutei_joutai_kbn"] == "WAIT" and lot["hinshitsu_joutai_kbn"] != "FAIL":
        kouho = await ikisaki_kouho(db, lot["hinmoku_id"], ctx["bop_shiyou_kasho_id"], ctx["koutei_group_step_id"],
                                    lot["shozai_kyoten_id"])
    res = ikisaki_result(kouho)
    res["genzai"] = {"bop_shiyou_kasho_id": lot["genzai_bop_shiyou_kasho_id"],
                     "koutei_group_step_id": lot["genzai_koutei_group_step_id"]}
    return res


async def ikisaki_sentaku(db: Database, user: str, genpinhyo_no: str, bop_shiyou_kasho_id: int,
                          koutei_group_step_id: int) -> dict:
    """行き先を選び直す（候補が複数のロットだけ）。記録: T_LOT の現在の使用箇所・ステップ、T_LOT_KOUTEI_RIREKI（到着）。

    戻り値: {'lot': lot_summary, 'ikisaki': 選んだ候補（idou_hitsuyou を含む）}
    例外: IKISAKI_FUMEI（候補に無い）、IKISAKI_HENKOU_FUKA（着手済み）
    """
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        if lot["koutei_joutai_kbn"] != "WAIT":
            raise GyoumuError("IKISAKI_HENKOU_FUKA")
        ctx = await _ikisaki_context(db, lot)
        if not ctx:
            raise GyoumuError("IKISAKI_FUMEI")
        kouho = await ikisaki_kouho(db, lot["hinmoku_id"], ctx["bop_shiyou_kasho_id"], ctx["koutei_group_step_id"],
                                    lot["shozai_kyoten_id"])
        c = next((x for x in kouho if x["bop_shiyou_kasho_id"] == bop_shiyou_kasho_id
                  and x["koutei_group_step_id"] == koutei_group_step_id), None)
        if not c:
            raise GyoumuError("IKISAKI_FUMEI")
        await lot_koushin(db, user, S_IKISAKI, lot["lot_id"], {"genzai_bop_shiyou_kasho_id": bop_shiyou_kasho_id,
                                                               "genzai_koutei_group_step_id": koutei_group_step_id})
        await add_rireki(db, user, S_IKISAKI, lot=lot, usage_id=bop_shiyou_kasho_id, step_id=koutei_group_step_id,
                         jishou="ARRIVE", kyoten_id=lot["shozai_kyoten_id"], jisseki_id=ctx["koutei_jisseki_id"])
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"lot": lot_summary(lot), "ikisaki": c}


# ---------------------------------------------------------------------------
# 次の製品BOPへの引継ぎ（DESIGN_NOTES 93）
# ---------------------------------------------------------------------------
# 製品BOP の最初の工程グループの最初のステップの投入品目（＝引き継いで流せる品目）。承認済の版と、未完了の製造指示が残る
# 廃止の版（その指示を選んだときだけ引き継げる。DESIGN_NOTES 219）。
_IRIGUCHI_SQL = """
SELECT b.seihin_bop_id, b.houjin_id, b.han, b.joutai_kbn, b.hinmoku_id AS taishou_hinmoku_id, ti.itm_cd, ti.sub1, ti.hinmoku_mei,
       ti.hinmoku_kbn, w.hinmoku_id AS tounyuu_hinmoku_id, u.bop_shiyou_kasho_id, w.koutei_group_step_id
  FROM M_SEIHIN_BOP b
  JOIN M_HINMOKU ti ON ti.hinmoku_id = b.hinmoku_id
  JOIN M_BOP_SHIYOU_KASHO u ON u.seihin_bop_id = b.seihin_bop_id AND u.sakujo_flg = 0
  JOIN M_BOP_HINMOKU_WARIATE w ON w.bop_shiyou_kasho_id = u.bop_shiyou_kasho_id AND w.tounyuu_sanshutsu_kbn = 'IN'
                              AND w.sakujo_flg = 0
 WHERE b.sakujo_flg = 0 AND w.hinmoku_id = ANY($1::bigint[])
   AND (b.joutai_kbn = 'APPROVED' OR (b.joutai_kbn = 'OBSOLETE' AND EXISTS (
        SELECT 1 FROM T_SEIZOU_SHIJI z WHERE z.seihin_bop_id = b.seihin_bop_id AND z.joutai_kbn = 'OPEN' AND z.sakujo_flg = 0)))
   AND u.shiyou_jun = (SELECT min(u2.shiyou_jun) FROM M_BOP_SHIYOU_KASHO u2
                        WHERE u2.seihin_bop_id = b.seihin_bop_id AND u2.sakujo_flg = 0)
   AND w.koutei_group_step_id = (
       SELECT s.koutei_group_step_id FROM M_KOUTEI_GROUP_STEP s
        WHERE s.koutei_group_id = u.koutei_group_id AND s.sakujo_flg = 0
          AND NOT EXISTS (SELECT 1 FROM M_KOUTEI_GROUP_SENI t WHERE t.seni_saki_koutei_group_step_id = s.koutei_group_step_id
                            AND t.sakujo_flg = 0)
        ORDER BY s.step_no LIMIT 1)
 ORDER BY ti.itm_cd, ti.sub1, b.han
"""


async def _hikitsugi_rireki(db: Database, lot_ids: list[int]) -> dict:
    """ロットごとの工程遷移履歴の新しい2行 {lot_id: [最新, その前]}。"""
    if not lot_ids:
        return {}
    rows = await db.query("""SELECT lot_id, bop_shiyou_kasho_id, koutei_group_step_id, jishou_kbn, koutei_jisseki_id FROM (
                               SELECT r.*, row_number() OVER (PARTITION BY r.lot_id
                                          ORDER BY r.hassei_nichiji DESC, r.lot_koutei_rireki_id DESC) AS n
                                 FROM T_LOT_KOUTEI_RIREKI r WHERE r.lot_id = ANY($1::bigint[]) AND r.sakujo_flg = 0) x
                              WHERE n <= 2 ORDER BY lot_id, n""", [int_array(lot_ids)])
    out: dict = {}
    for r in rows:
        out.setdefault(r["lot_id"], []).append(r)
    return out


def _hikitsugi_joutai(lot: dict, rireki: list[dict]) -> tuple[str | None, dict | None]:
    """引継ぎから見たロットの状態と、引き継ぐ元の位置（使用箇所・ステップ）。
    'MACHI'＝製品BOP の工程がすべて終わり在庫（次の製品が未定）。元の位置＝今の位置。
    'SUMI' ＝引き継いだ直後（次の製品の最初のステップの待ちで、まだ着手も移動もしていない）。選び直し・未定に戻すができる。
             元の位置＝引継ぎの行（事象＝引継ぎ）の位置。
    None   ＝どちらでもない（工程の途中・着手後・出荷済みなど）。"""
    if lot["seihin_bop_id"] is None or lot["genzai_koutei_group_step_id"] is None or D(lot["genzai_suuryou"]) <= 0:
        return None, None
    if lot["koutei_joutai_kbn"] == "DONE" and lot["butsuri_joutai_kbn"] == "STOCK":
        return "MACHI", {"bop_shiyou_kasho_id": lot["genzai_bop_shiyou_kasho_id"],
                         "koutei_group_step_id": lot["genzai_koutei_group_step_id"]}
    if (lot["koutei_joutai_kbn"] == "WAIT" and lot["butsuri_joutai_kbn"] == "WIP" and len(rireki) == 2
            and rireki[0]["jishou_kbn"] == "ARRIVE" and rireki[0]["koutei_jisseki_id"] is None
            and rireki[0]["bop_shiyou_kasho_id"] == lot["genzai_bop_shiyou_kasho_id"]
            and rireki[1]["jishou_kbn"] == "HIKITSUGI"):
        return "SUMI", {"bop_shiyou_kasho_id": rireki[1]["bop_shiyou_kasho_id"],
                        "koutei_group_step_id": rireki[1]["koutei_group_step_id"]}
    return None, None


async def _hikitsugi_info_many(db: Database, lots: list[dict], *, shiji: bool = True) -> dict:
    """ロットごとの引継ぎの情報 {lot_id: {'joutai','moto','moto_seihin_bop_id','kouho'}}（joutai が None のロットは入れない）。
    照会はロット数によらずまとめて行う。候補＝ロットの所有法人の承認済の製品BOP のうち、最初のステップの投入品目に
    ロットの品目があるもの。引き継ぐ元の製品BOP と同じ対象品目の製品BOP（同じ製品の別の版）は除く。
    shiji＝候補ごとに選べる製造指示（_shiji_kouho）を添える（DESIGN_NOTES 188）。"""
    rireki = await _hikitsugi_rireki(db, [lt["lot_id"] for lt in lots])
    st = {}
    for lt in lots:
        j, moto = _hikitsugi_joutai(lt, rireki.get(lt["lot_id"], []))
        if j:
            st[lt["lot_id"]] = (lt, j, moto)
    if not st:
        return {}
    usage_bop = {r["bop_shiyou_kasho_id"]: r for r in await db.query(
        """SELECT u.bop_shiyou_kasho_id, b.seihin_bop_id, b.hinmoku_id FROM M_BOP_SHIYOU_KASHO u
             JOIN M_SEIHIN_BOP b ON b.seihin_bop_id = u.seihin_bop_id WHERE u.bop_shiyou_kasho_id = ANY($1::bigint[])""",
        [int_array({m["bop_shiyou_kasho_id"] for _lt, _j, m in st.values()})])}
    saki = await db.query(_IRIGUCHI_SQL, [int_array({lt["hinmoku_id"] for lt, _j, _m in st.values()})])
    sis = await step_info_many(db, [(c["bop_shiyou_kasho_id"], c["koutei_group_step_id"]) for c in saki])
    out = {}
    for lid, (lt, j, moto) in st.items():
        mb = usage_bop.get(moto["bop_shiyou_kasho_id"]) or {}
        kouho, seen = [], set()
        for c in saki:
            if (c["tounyuu_hinmoku_id"] != lt["hinmoku_id"] or c["houjin_id"] != lt["shoyuu_houjin_id"]
                    or c["taishou_hinmoku_id"] == mb.get("hinmoku_id") or c["seihin_bop_id"] in seen):
                continue
            seen.add(c["seihin_bop_id"])
            si = sis[(c["bop_shiyou_kasho_id"], c["koutei_group_step_id"])]
            kouho.append({"seihin_bop_id": c["seihin_bop_id"], "han": c["han"], "itm_cd": c["itm_cd"], "sub1": c["sub1"],
                          "hinmoku_mei": c["hinmoku_mei"], "hinmoku_kbn": c["hinmoku_kbn"],
                          "bop_shiyou_kasho_id": c["bop_shiyou_kasho_id"], "koutei_group_step_id": c["koutei_group_step_id"],
                          "step_no": si["step_no"], "koutei_cd": si["koutei_cd"], "koutei_mei": si["koutei_mei"],
                          "koutei_group_mei": si["koutei_group_mei"], "step_shubetsu_kbn": si["step_shubetsu_kbn"],
                          "jisshi_kyoten_id": si["jisshi_kyoten_id"], "jisshi_kyoten_cd": si["jisshi_kyoten_cd"],
                          "jisshi_kyoten_mei": si["jisshi_kyoten_mei"],
                          "idou_hitsuyou": si["jisshi_kyoten_id"] != lt["shozai_kyoten_id"],
                          "genzai": j == "SUMI" and c["seihin_bop_id"] == lt["seihin_bop_id"],
                          "kyuuhan": c["joutai_kbn"] != "APPROVED"})
        out[lid] = {"joutai": j, "moto": moto, "moto_seihin_bop_id": mb.get("seihin_bop_id"), "kouho": kouho}
    if shiji:
        await _shiji_kouho(db, st, out)
        for v in out.values():   # 廃止の版は、選べる製造指示があるときだけ候補に残す（DESIGN_NOTES 219）
            v["kouho"] = [c for c in v["kouho"] if not c["kyuuhan"] or c["shiji"]]
    return out


async def _shiji_kouho(db: Database, st: dict, out: dict) -> None:
    """引継ぎの候補（out の 'kouho'）ごとに、選べる製造指示を添える：製品BOP が候補と同じ、指示の品目・単位がロットと同じ、
    製造拠点がロットの所在拠点と同じ未完了の指示（優先度→納期→番号）。'shiji_kitei'＝最初に選んでおく指示（残りが足りる先頭。
    引き継いだ直後のロットは今の指示）。引き継いだ直後のロットの今の指示は、そのロットの分を残りに戻して数える（DESIGN_NOTES 188）。
      'shiji': [{'seizou_shiji_no','nouki_bi','yuusendo_kbn','shiji_suuryou','chakushu_suu','nokori','tani','tariru','genzai'}]"""
    bops = {c["seihin_bop_id"] for v in out.values() for c in v["kouho"]}
    kyotens = {st[lid][0]["shozai_kyoten_id"] for lid in out}
    rows = await seizou_shiji.hikitsugi_shiji(db, bops, kyotens) if bops else []
    for lid, v in out.items():
        lt = st[lid][0]
        q = D(lt["genzai_suuryou"])
        for c in v["kouho"]:
            cands = []
            for r in rows:
                if (r["seihin_bop_id"], r["hinmoku_id"], r["kyoten_id"], r["tani"]) != \
                        (c["seihin_bop_id"], lt["hinmoku_id"], lt["shozai_kyoten_id"], lt["tani"]):
                    continue
                genzai = bool(c["genzai"] and lt.get("seizou_shiji_id") == r["seizou_shiji_id"])
                modosu = q if genzai else Decimal(0)
                cands.append({"seizou_shiji_no": r["seizou_shiji_no"], "nouki_bi": r["nouki_bi"],
                              "yuusendo_kbn": r["yuusendo_kbn"], "shiji_suuryou": r["shiji_suuryou"],
                              "chakushu_suu": r["chakushu_suu"] - modosu, "nokori": r["nokori"] + modosu,
                              "tani": r["tani"], "tariru": q <= r["nokori"] + modosu, "genzai": genzai})
            c["shiji"] = cands
            if c["genzai"]:
                c["shiji_kitei"] = next((x["seizou_shiji_no"] for x in cands if x["genzai"]), None)
            else:
                c["shiji_kitei"] = next((x["seizou_shiji_no"] for x in cands if x["tariru"]), None)


async def _hikitsugi_errors(db: Database, lot: dict) -> list[dict]:
    """引き継げない理由（候補は出すが選べない）：不合格・保留中・リワーク中（DESIGN_NOTES 206）。"""
    errs = []
    if lot["modorisaki_koutei_group_step_id"] or lot["fukkisaki_koutei_group_step_id"]:
        errs.append(GyoumuError("REWORK_CHUU", genpinhyo_no=lot["genpinhyo_no"], sousa="次の製品への引継ぎ").to_dict())
    if lot["hinshitsu_joutai_kbn"] == "FAIL":
        errs.append(GyoumuError("FUGOUKAKU").to_dict())
    if lot["horyuu_flg"]:
        errs.append(GyoumuError("HORYUU_CHUU", riyuu=await _open_hold_reason(db, lot["lot_id"])).to_dict())
    return errs


async def _hikitsugi_view(db: Database, lot: dict) -> dict | None:
    """ロット1つの引継ぎの情報（lot_yomikomi・完了の結果・hikitsugi_kouho）。対象でないか、候補が無ければ None
    （製品の在庫など、先に続く製品BOP の無いロット）。"""
    info = (await _hikitsugi_info_many(db, [lot])).get(lot["lot_id"])
    if not info or not info["kouho"]:
        return None
    return {"joutai": info["joutai"], "kouho": info["kouho"], "errors": await _hikitsugi_errors(db, lot),
            "torikeshi_dekiru": info["joutai"] == "SUMI"}


async def hikitsugi_kouho(db: Database, genpinhyo_no: str) -> dict:
    """次の製品（製品BOP）の候補。製品BOP の工程がすべて終わって在庫になったロット（次の製品が未定）と、
    引き継いだ直後のロット（選び直す・未定に戻すとき）が対象。自動では引き継がない（選ぶまで在庫のまま）。

    戻り値: {'lot': lot_summary, 'joutai': 'MACHI'（未定）|'SUMI'（引継ぎ直後）|None（対象外）,
             'kouho': [{'seihin_bop_id','han','itm_cd','sub1','hinmoku_mei','hinmoku_kbn'（次の製品）,
                        'bop_shiyou_kasho_id','koutei_group_step_id','step_no','koutei_cd','koutei_mei','koutei_group_mei',
                        'step_shubetsu_kbn','jisshi_kyoten_id','jisshi_kyoten_cd','jisshi_kyoten_mei'（最初の工程）,
                        'idou_hitsuyou'（実施拠点が今の所在と違う）,'genzai'（いま引き継いでいる製品）,
                        'kyuuhan'（廃止の版。その版の製造指示を選んだときだけ引き継げる。DESIGN_NOTES 219）,
                        'shiji': [{'seizou_shiji_no','nouki_bi','yuusendo_kbn','shiji_suuryou','chakushu_suu','nokori','tani',
                                   'tariru'（ロットの数量 ≤ 残り）,'genzai'（いま充てている指示）}]（選べる製造指示。優先度→納期）,
                        'shiji_kitei'（最初に選んでおく指示の番号。無ければ None）}],
             'seizou_shiji_no'（ロットのいまの製造指示）,
             'errors': [GyoumuError.to_dict()]（不合格・保留中＝候補は出すが選べない）, 'torikeshi_dekiru': bool}
    """
    lot = await get_lot(db, genpinhyo_no)
    v = await _hikitsugi_view(db, lot) or {"joutai": None, "kouho": [], "errors": [], "torikeshi_dekiru": False}
    return {"lot": lot_summary(lot), "seizou_shiji_no": lot["seizou_shiji_no"], **v}


async def hikitsugi(db: Database, user: str, genpinhyo_no: str, seihin_bop_id: int, *,
                    seizou_shiji_no: str | None = None) -> dict:
    """ロットを次の製品BOP に引き継ぐ（選び直しも同じ）。同じロット・同じ現品票番号のまま、製品BOP を付け替えて
    その最初のステップの待ちにする。

    製造指示（DESIGN_NOTES 186・188）：ロットは前の指示から外れる（前の指示は T_LOT.MAE_SEIZOU_SHIJI_ID に残し、取消で戻す）。
    seizou_shiji_no を指定すると、ロットをその指示に付け替え、ロットの数量を指示の着手分に数える（製造指示充当＝引継ぎ）。
    指示は候補の 'shiji' にあるもの（未完了・製品BOP・品目・製造拠点＝所在拠点・単位が同じ）で、着手分＋ロットの数量が
    指示数量以下であること。None は指示なしで引き継ぐ。引き継いだ直後のロットを同じ製品で呼ぶと指示だけを選び直す。
    記録: T_LOT（製品BOP・現在の使用箇所・ステップ、工程状態＝待ち、物理状態＝仕掛中、製造指示・引継ぎ前の製造指示）、
          T_LOT_KOUTEI_RIREKI（事象＝引継ぎ：引き継ぐ元の位置、続けて 到着：次の製品の最初のステップ）、
          T_SEIZOU_SHIJI_JUUTOU（引継ぎ。選び直しでは前の行を論理削除）
    戻り値: {'lot': lot_summary, 'hikitsugi': 選んだ候補（hikitsugi_kouho の 'kouho' の1つ）, 'seizou_shiji_no'}
    例外: HIKITSUGI_FUKA（対象外）、HIKITSUGI_SAKI_FUMEI（候補に無い）、FUGOUKAKU、HORYUU_CHUU、HIKIATE_ZUMI（受注の引当がある）、
          SEIZOU_SHIJI_JOUTAI、SEIZOU_SHIJI_FUICCHI、SEIZOU_HIKITSUGI_CHOUKA（製造指示を指定したとき）、REWORK_CHUU、
          BOP_MI_SHOUNIN（廃止の版へ指示なしで）
    """
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        info = (await _hikitsugi_info_many(db, [lot])).get(lot["lot_id"])
        if not info:
            raise GyoumuError("HIKITSUGI_FUKA", genpinhyo_no=genpinhyo_no)
        if lot["modorisaki_koutei_group_step_id"] or lot["fukkisaki_koutei_group_step_id"]:   # DESIGN_NOTES 206
            raise GyoumuError("REWORK_CHUU", genpinhyo_no=genpinhyo_no, sousa="次の製品への引継ぎ")
        if lot["hinshitsu_joutai_kbn"] == "FAIL":
            raise GyoumuError("FUGOUKAKU")
        if lot["horyuu_flg"]:
            raise GyoumuError("HORYUU_CHUU", riyuu=await _open_hold_reason(db, lot["lot_id"]))
        await H.check_nashi(db, lot)
        c = next((x for x in info["kouho"] if x["seihin_bop_id"] == int(seihin_bop_id)), None)
        if not c:
            raise GyoumuError("HIKITSUGI_SAKI_FUMEI")
        seizou_shiji_no = seizou_shiji_no or None
        if c["kyuuhan"] and not seizou_shiji_no:   # 廃止の版へは、その版の指示を選んだときだけ（DESIGN_NOTES 219）
            raise GyoumuError("BOP_MI_SHOUNIN", itm_cd=c["itm_cd"], han=c["han"])
        if c["genzai"] and seizou_shiji_no == lot["seizou_shiji_no"]:
            return {"lot": lot_summary(lot), "hikitsugi": c, "seizou_shiji_no": seizou_shiji_no}
        now = utcnow()
        ima = lot["seizou_shiji_id"]
        if info["joutai"] == "SUMI":
            # 選び直し：今の引継ぎの充当を外す（前の指示＝MAE_SEIZOU_SHIJI_ID はそのまま）
            await seizou_shiji.juutou_torikeshi(db, user, S_HIKITSUGI, lot_id=lot["lot_id"], seizou_shiji_id=ima)
            mae = lot["mae_seizou_shiji_id"]
        else:
            mae = ima   # 前の製品BOP の指示（中間品の指示）から外す
        shiji = None
        if seizou_shiji_no:
            shiji = await seizou_shiji.hikitsugi_kenshou(db, seizou_shiji_no, lot=lot, seihin_bop_id=c["seihin_bop_id"])
        vals = {"seizou_shiji_id": shiji["seizou_shiji_id"] if shiji else None, "mae_seizou_shiji_id": mae}
        if not c["genzai"]:
            moto = info["moto"]
            await add_rireki(db, user, S_HIKITSUGI, lot=lot, usage_id=moto["bop_shiyou_kasho_id"],
                             step_id=moto["koutei_group_step_id"], jishou="HIKITSUGI", kyoten_id=lot["shozai_kyoten_id"],
                             now=now)
            vals.update({"seihin_bop_id": c["seihin_bop_id"], "genzai_bop_shiyou_kasho_id": c["bop_shiyou_kasho_id"],
                         "genzai_koutei_group_step_id": c["koutei_group_step_id"], "koutei_joutai_kbn": "WAIT",
                         "butsuri_joutai_kbn": "WIP"})
        await lot_koushin(db, user, S_HIKITSUGI, lot["lot_id"], vals)
        if not c["genzai"]:
            await add_rireki(db, user, S_HIKITSUGI, lot=lot, usage_id=c["bop_shiyou_kasho_id"],
                             step_id=c["koutei_group_step_id"], jishou="ARRIVE", kyoten_id=lot["shozai_kyoten_id"], now=now)
        if shiji:
            await seizou_shiji.juutou(db, user, S_HIKITSUGI, shiji=shiji, lot=lot, kbn="HIKITSUGI",
                                      suuryou=lot["genzai_suuryou"], now=now)
        # 外した指示・付けた指示の完了を見直す（中間品の指示は在庫になった時点で完了のまま。DESIGN_NOTES 186）
        await seizou_shiji.joutai_minaoshi(db, user, seizou_shiji_ids=[ima, mae, shiji["seizou_shiji_id"] if shiji else None])
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"lot": lot_summary(lot), "hikitsugi": {**c, "genzai": True}, "seizou_shiji_no": lot["seizou_shiji_no"]}


async def hikitsugi_torikeshi(db: Database, user: str, genpinhyo_no: str) -> dict:
    """引き継いだ直後のロットを、次の製品が未定の状態（引き継ぐ元の製品BOP の最後のステップを終えた在庫）に戻す。
    製造指示は引継ぎ前の指示に戻し、引継ぎで充てた分（製造指示充当）を取り消す（DESIGN_NOTES 188）。

    記録: T_LOT（元の製品BOP・使用箇所・ステップ、工程状態＝完了、物理状態＝在庫、製造指示）、T_LOT_KOUTEI_RIREKI（取消による戻り）、
          T_SEIZOU_SHIJI_JUUTOU（論理削除）
    戻り値: {'lot': lot_summary}
    例外: HIKITSUGI_TORIKESHI_FUKA（着手・移動の後など、引き継いだ直後でない）
    """
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        info = (await _hikitsugi_info_many(db, [lot])).get(lot["lot_id"])
        if not info or info["joutai"] != "SUMI" or info["moto_seihin_bop_id"] is None:
            raise GyoumuError("HIKITSUGI_TORIKESHI_FUKA", genpinhyo_no=genpinhyo_no)
        moto = info["moto"]
        await seizou_shiji.juutou_torikeshi(db, user, S_HIKITSUGI_TORIKESHI, lot_id=lot["lot_id"],
                                            seizou_shiji_id=lot["seizou_shiji_id"])
        await lot_koushin(db, user, S_HIKITSUGI_TORIKESHI, lot["lot_id"], {
            "seihin_bop_id": info["moto_seihin_bop_id"], "genzai_bop_shiyou_kasho_id": moto["bop_shiyou_kasho_id"],
            "genzai_koutei_group_step_id": moto["koutei_group_step_id"], "koutei_joutai_kbn": "DONE",
            "butsuri_joutai_kbn": "STOCK", "seizou_shiji_id": lot["mae_seizou_shiji_id"], "mae_seizou_shiji_id": None})
        await add_rireki(db, user, S_HIKITSUGI_TORIKESHI, lot=lot, usage_id=moto["bop_shiyou_kasho_id"],
                         step_id=moto["koutei_group_step_id"], jishou="CANCEL", kyoten_id=lot["shozai_kyoten_id"])
        await seizou_shiji.joutai_minaoshi(db, user, seizou_shiji_ids=[lot["seizou_shiji_id"], lot["mae_seizou_shiji_id"]])
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"lot": lot_summary(lot)}


async def hikitsugi_machi(db: Database, kyoten_cd: str) -> list[dict]:
    """次の製品の選択待ち（作業リストのタブ「次の製品待ち」）：この拠点の在庫のうち、製品BOP の工程がすべて終わり、
    次の製品の候補があるロット。

    戻り値: [{'lot_id','genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','horyuu_flg','hinshitsu_joutai_kbn',
              'kouho': hikitsugi_kouho の 'kouho'（候補は1つ以上）}]（現品票番号の順）
    """
    k = await get_kyoten(db, kyoten_cd)
    lots = await db.query(LOT_SELECT + " AND l.shozai_kyoten_id = $1 AND l.butsuri_joutai_kbn = 'STOCK' "
                                       "AND l.koutei_joutai_kbn = 'DONE' AND l.seihin_bop_id IS NOT NULL "
                                       "AND l.genzai_suuryou > 0 ORDER BY l.genpinhyo_no", [k["kyoten_id"]])
    infos = await _hikitsugi_info_many(db, lots)
    out = []
    for lt in lots:
        info = infos.get(lt["lot_id"])
        if not info or not info["kouho"]:
            continue
        out.append({"lot_id": lt["lot_id"], "genpinhyo_no": lt["genpinhyo_no"], "itm_cd": lt["itm_cd"], "sub1": lt["sub1"],
                    "hinmoku_mei": lt["hinmoku_mei"], "suuryou": lt["genzai_suuryou"], "tani": lt["tani"],
                    "horyuu_flg": lt["horyuu_flg"], "hinshitsu_joutai_kbn": lt["hinshitsu_joutai_kbn"],
                    "kouho": info["kouho"]})
    return out


# ---------------------------------------------------------------------------
# 取消
# ---------------------------------------------------------------------------
async def chakushu_torikeshi(db: Database, user: str, koutei_jisseki_id: int, *, sagyousha_cd: str | None = None) -> dict:
    """着手を取り消す（完了前に限る）。工程実績＝取消、ロット＝待ち、照合済みの部材の行と工程実績不良は無効（論理削除）にする。

    引数: sagyousha_cd＝端末で操作する作業者。渡すと、この作業に加わっていなければ SAGYOU_MI_SANKA（他の人の作業と部材の
          照合を加わらずに消さない。DESIGN_NOTES 257）。渡さない呼び出し（班長の代行・品質・訂正・サンプル・テスト）は照合しない
    記録: T_LOT_KOUTEI_RIREKI（取消による戻り）
    戻り値: {'koutei_jisseki_id', 'joutai_kbn': 'CANCELLED', 'lot': lot_summary}
    例外: TORIKESHI_KANRYOU_ZUMI（06章 No14）、JISSEKI_JOUTAI、SAGYOU_MI_SANKA
    """
    async with db.transaction():
        j = await _jisseki(db, koutei_jisseki_id)
        if j["joutai_kbn"] == "DONE":
            raise GyoumuError("TORIKESHI_KANRYOU_ZUMI")
        _require(j, ACTIVE)
        await _sanka_kenshou(db, j, sagyousha_cd)
        now = utcnow()
        await _close_kukan(db, user, S_CHAKUSHU_TORIKESHI, koutei_jisseki_id, now)
        await update(db, "T_KOUTEI_JISSEKI", koutei_jisseki_id, {"joutai_kbn": "CANCELLED"}, user, S_CHAKUSHU_TORIKESHI)
        await db.execute("UPDATE T_KOUTEI_JISSEKI_LOT SET sakujo_flg = 1, koushinsha = $1, koushin_nichiji = $2, "
                         "koushin_shori = $3 WHERE koutei_jisseki_id = $4 AND yakuwari_kbn = 'MATERIAL' AND sakujo_flg = 0",
                         [user, now, S_CHAKUSHU_TORIKESHI, koutei_jisseki_id])
        await db.execute("UPDATE T_KOUTEI_JISSEKI_FURYOU SET sakujo_flg = 1, koushinsha = $1, koushin_nichiji = $2, "
                         "koushin_shori = $3 WHERE koutei_jisseki_id = $4 AND sakujo_flg = 0",
                         [user, now, S_CHAKUSHU_TORIKESHI, koutei_jisseki_id])
        for t in await _targets(db, koutei_jisseki_id):   # 一緒に加工する対象も待ちに戻す
            tl = await get_lot(db, lot_id=t["lot_id"])
            await lot_koushin(db, user, S_CHAKUSHU_TORIKESHI, tl["lot_id"], {"koutei_joutai_kbn": "WAIT"})
            await add_rireki(db, user, S_CHAKUSHU_TORIKESHI, lot=tl, usage_id=j["bop_shiyou_kasho_id"],
                             step_id=j["koutei_group_step_id"], jishou="CANCEL", kyoten_id=tl["shozai_kyoten_id"],
                             jisseki_id=koutei_jisseki_id, now=now)
        lot = await get_lot(db, lot_id=j["lot_id"])
    return {"koutei_jisseki_id": koutei_jisseki_id, "joutai_kbn": "CANCELLED", "lot": lot_summary(lot)}


async def _downstream_used(db: Database, lot_id: int, own_henkan_ids: list[int], since: str) -> bool:
    """ロットが後の取引（変換の入力・工程実績〈一緒に加工する対象を含む。DESIGN_NOTES 202〉・移動・出荷・ロット対応）で
    使われたか。"""
    r = await one(db, """SELECT 1 AS x WHERE
        EXISTS (SELECT 1 FROM T_LOT_HENKAN_NYUURYOKU i JOIN T_LOT_HENKAN h ON h.lot_henkan_id = i.lot_henkan_id
                 WHERE i.lot_id = $1 AND i.sakujo_flg = 0 AND h.sakujo_flg = 0 AND h.joutai_kbn = 'CONFIRMED'
                   AND h.torikeshi_taishou_lot_henkan_id IS NULL AND NOT (h.lot_henkan_id = ANY($2::bigint[]))
                   AND h.hassei_nichiji >= $3::timestamptz)
     OR EXISTS (SELECT 1 FROM T_KOUTEI_JISSEKI j WHERE j.lot_id = $1 AND j.sakujo_flg = 0 AND j.joutai_kbn <> 'CANCELLED'
                   AND j.chakushu_nichiji >= $3::timestamptz)
     OR EXISTS (SELECT 1 FROM T_KOUTEI_JISSEKI_LOT x JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = x.koutei_jisseki_id
                 WHERE x.lot_id = $1 AND x.yakuwari_kbn = 'TARGET' AND x.sakujo_flg = 0 AND j.sakujo_flg = 0
                   AND (j.joutai_kbn IN ('STARTED','PAUSED')
                        OR (j.joutai_kbn = 'DONE' AND x.touroku_nichiji >= $3::timestamptz)))
     OR EXISTS (SELECT 1 FROM T_KOUTEI_JISSEKI_LOT x JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = x.koutei_jisseki_id
                 WHERE x.lot_id = $1 AND x.yakuwari_kbn = 'MATERIAL' AND x.sakujo_flg = 0 AND j.joutai_kbn IN ('STARTED','PAUSED'))
     OR EXISTS (SELECT 1 FROM T_IDOU_DENPYOU d WHERE d.lot_id = $1 AND d.sakujo_flg = 0 AND d.joutai_kbn <> 'CANCELLED'
                   AND d.touroku_nichiji >= $3::timestamptz)
     OR EXISTS (SELECT 1 FROM T_SHUKKA_MEISAI m JOIN T_SHUKKA s ON s.shukka_id = m.shukka_id
                 WHERE m.lot_id = $1 AND m.sakujo_flg = 0 AND s.joutai_kbn <> 'CANCELLED')
     OR EXISTS (SELECT 1 FROM T_LOT_TAIOU t WHERE t.shukka_lot_id = $1 AND t.sakujo_flg = 0)""",
                  [lot_id, int_array(own_henkan_ids), since])
    return r is not None


async def _buzai_modoshi_kenshou(db: Database, j: dict, hids: list[int], tids: set[int]) -> dict:
    """完了の取消の前に、この完了で消費した部材ロットへ数量を戻せるかを確かめる（DESIGN_NOTES 215）。

    戻せない：ロットが無効、出荷済・輸送中・廃棄など（在庫・仕掛中・消費済のほか）、完了のときと違う拠点にある、
    消費済で、最後に消費したのがほかの作業の投入部材でない（統合・品目の変わる工程の対象など＝別のロットになった）、
    後の工程で対象として作業した（作業中を含む）。後の作業の投入部材として残りを消費されただけなら戻せる。
    保留中・不合格の部材へも戻す（保留・品質はロットの属性で、戻る数量もその部材）。
    戻り値: {部材の lot_id: 完了の前の物理状態（値の無い移行前の完了は None）}
    例外: BUZAI_MODOSHI_FUKA（何も記録しない）
    """
    if not hids:
        return {}
    rows = await db.query("""SELECT u.lot_id, u.kyoten_id, k.kyoten_mei, l.genpinhyo_no, l.sakujo_flg,
                                    l.butsuri_joutai_kbn, l.shozai_kyoten_id, lk.kyoten_mei AS shozai_kyoten_mei,
                                    (SELECT x.mae_butsuri_joutai_kbn FROM T_KOUTEI_JISSEKI_LOT x
                                      WHERE x.koutei_jisseki_id = $2 AND x.lot_id = u.lot_id AND x.yakuwari_kbn = 'MATERIAL'
                                        AND x.sakujo_flg = 0 LIMIT 1) AS mae_butsuri_joutai_kbn
                               FROM T_LOT_UKEHARAI u JOIN T_LOT l ON l.lot_id = u.lot_id
                               JOIN M_KYOTEN k ON k.kyoten_id = u.kyoten_id
                               JOIN M_KYOTEN lk ON lk.kyoten_id = l.shozai_kyoten_id
                              WHERE u.hasseimoto_shubetsu_kbn = 'LOT_HENKAN' AND u.hasseimoto_id = ANY($1::bigint[])
                                AND u.ukeharai_kbn = 'INPUT' AND u.sakujo_flg = 0 AND NOT (u.lot_id = ANY($3::bigint[]))
                              ORDER BY u.lot_ukeharai_id""", [int_array(hids), j["koutei_jisseki_id"], int_array(sorted(tids))])
    out: dict = {}
    for m in rows:
        riyuu = None
        bj = m["butsuri_joutai_kbn"]
        if m["sakujo_flg"]:
            riyuu = "無効になっている"
        elif bj not in ("STOCK", "WIP", "CONSUMED"):
            riyuu = f"{label('BUTSURI_JOUTAI_KBN', bj)}になっている"
        elif m["shozai_kyoten_id"] != m["kyoten_id"]:
            riyuu = f"{m['shozai_kyoten_mei']}にある（完了のときは{m['kyoten_mei']}）"
        else:
            if bj == "CONSUMED":
                # 最後に消費した変換（この完了の後のもの）が、ほかの作業の投入部材か
                h = await one(db, """SELECT h.lot_henkan_id, h.lot_henkan_no, h.henkan_shubetsu_kbn,
                                            EXISTS (SELECT 1 FROM T_KOUTEI_JISSEKI_LOT x
                                                     WHERE x.koutei_jisseki_id = h.koutei_jisseki_id AND x.lot_id = i.lot_id
                                                       AND x.yakuwari_kbn = 'MATERIAL' AND x.sakujo_flg = 0) AS buzai
                                       FROM T_LOT_HENKAN_NYUURYOKU i JOIN T_LOT_HENKAN h ON h.lot_henkan_id = i.lot_henkan_id
                                      WHERE i.lot_id = $1 AND i.sakujo_flg = 0 AND h.sakujo_flg = 0
                                        AND h.joutai_kbn = 'CONFIRMED' AND h.torikeshi_taishou_lot_henkan_id IS NULL
                                        AND h.lot_henkan_id > $2
                                      ORDER BY h.lot_henkan_id DESC LIMIT 1""", [m["lot_id"], max(hids)])
                if h and not h["buzai"]:
                    riyuu = f"{label('HENKAN_SHUBETSU_KBN', h['henkan_shubetsu_kbn'])}（{h['lot_henkan_no']}）で別のロットになった"
            if riyuu is None:
                w = await one(db, """SELECT j.koutei_jisseki_no FROM T_KOUTEI_JISSEKI j
                                      WHERE j.sakujo_flg = 0 AND j.joutai_kbn <> 'CANCELLED' AND j.koutei_jisseki_id <> $2
                                        AND ((j.lot_id = $1 AND j.chakushu_nichiji >= $3::timestamptz)
                                             OR EXISTS (SELECT 1 FROM T_KOUTEI_JISSEKI_LOT x
                                                         WHERE x.koutei_jisseki_id = j.koutei_jisseki_id AND x.lot_id = $1
                                                           AND x.yakuwari_kbn = 'TARGET' AND x.sakujo_flg = 0
                                                           AND x.touroku_nichiji >= $3::timestamptz))
                                      ORDER BY j.koutei_jisseki_id LIMIT 1""",
                              [m["lot_id"], j["koutei_jisseki_id"], j["kanryou_nichiji"]])
                if w:
                    riyuu = f"後の工程（{w['koutei_jisseki_no']}）で作業した"
        if riyuu:
            raise GyoumuError("BUZAI_MODOSHI_FUKA", genpinhyo_no=m["genpinhyo_no"], riyuu=riyuu)
        out[m["lot_id"]] = m["mae_butsuri_joutai_kbn"]
    return out


async def kanryou_torikeshi(db: Database, user: str, koutei_jisseki_id: int) -> dict:
    """完了の取消（班長の別画面）。下流で使用済みなら何もしない。

    記録: 取消のロット変換（TORIKESHI_TAISHOU_LOT_HENKAN_ID＝元の変換）、打ち消しの T_LOT_UKEHARAI、
          T_LOT_KOUTEI_RIREKI（取消による戻り）。元の変換＝取消、工程実績＝取消。
          ロットの数量・状態・現在ステップを着手前（待ち）に戻す（物理状態は完了の前の値。DESIGN_NOTES 205）。この完了で作ったロットは数量0・論理削除。
          投入部材のロットは数量を足して戻し、消費済なら完了の前の物理状態に戻す（値の無い移行前の完了は在庫。DESIGN_NOTES 215）。
          後の作業の投入部材として残りを消費された部材ロットも戻す。
    受注に引き当てたロット（この完了で作ったロット・戻した対象）が使えなくなれば、その引当を自動で外す。
    この完了で作ったロットの処置前（起票だけ）の不適合は論理削除する（DESIGN_NOTES 198）。そのロットを指す記録も片付ける：
    保留は解除、検査結果と明細・使用期限の変更履歴・棚卸の明細は論理削除（DESIGN_NOTES 201）。
    この完了で対象ロットの戻り先・復帰先を空にしていれば戻し、この完了で閉じたリワークの不適合を処置決定に戻す
    （工程実績の MAE_MODORISAKI_・MAE_FUKKISAKI_KOUTEI_GROUP_STEP_ID。DESIGN_NOTES 203・207）。産出ロットへ付け替えた
    リワークの不適合は対象ロットへ戻す（DESIGN_NOTES 206）。
    戻り値: {'koutei_jisseki_id', 'torikeshi_lot_henkan_nos': [..], 'lot': lot_summary（対象ロット）,
             'mukou_lots': [現品票番号]（無効にした新ロット）,'jidou_kaijo': [..]（自動で外した引当）}
    例外: KANRYOU_TORIKESHI_SHOCHI_ZUMI（この完了で作ったロットか、完了の後に起票した対象ロットの不適合の処置が決まっている）、
          KASHU_SHIYOU_ZUMI（下流で使用済み。後の作業の一緒に加工する対象を含む）、HIKITSUGI_ZUMI（次の製品BOP へ引き継いだ）、
          BUZAI_MODOSHI_FUKA（部材ロットが出荷済・輸送中・廃棄・別の拠点・統合などで別のロットになった・後の工程で作業した。
          DESIGN_NOTES 215）、JISSEKI_JOUTAI（完了でない）
    """
    async with db.transaction():
        j = await _jisseki(db, koutei_jisseki_id)
        _require(j, ("DONE",))
        hs = await db.query("SELECT * FROM T_LOT_HENKAN WHERE koutei_jisseki_id = $1 AND joutai_kbn = 'CONFIRMED' "
                            "AND torikeshi_taishou_lot_henkan_id IS NULL AND sakujo_flg = 0 ORDER BY lot_henkan_id",
                            [koutei_jisseki_id])
        hids = [h["lot_henkan_id"] for h in hs]
        target = await get_lot(db, lot_id=j["lot_id"])
        tgts = [target] + [await get_lot(db, lot_id=t["lot_id"]) for t in await _targets(db, koutei_jisseki_id)
                           if t["lot_id"] != target["lot_id"]]
        tids = {t["lot_id"] for t in tgts}
        outs = await db.query("SELECT o.*, l.genpinhyo_no FROM T_LOT_HENKAN_SHUTSURYOKU o JOIN T_LOT l ON l.lot_id = o.lot_id "
                              "WHERE o.lot_henkan_id = ANY($1::bigint[]) AND o.sakujo_flg = 0", [int_array(hids)])
        since = j["kanryou_nichiji"]
        # 処置の決まった不適合があれば止める（この完了で作ったロットのもの、と完了の後に対象ロットへ起票したもの。
        # 処置前のものは、この完了で作ったロットなら下で論理削除する。DESIGN_NOTES 198）
        shin_ids = [o["lot_id"] for o in outs if o["lot_id"] not in tids]
        # この完了で対象ロットから付け替えたリワークの不適合（処置決定）は止めずに、対象ロットへ戻す（DESIGN_NOTES 206）
        futs = await db.query("""SELECT f.futekigou_id, f.futekigou_no, f.lot_id, f.joutai_kbn, f.shochi_kbn, l.genpinhyo_no,
                                        (f.lot_id = ANY($1::bigint[]) AND f.shochi_kbn = 'REWORK' AND f.joutai_kbn = 'DECIDED'
                                         AND f.koushin_shori = $4 AND f.koushin_nichiji = $3::timestamptz) AS tsukekae
                                   FROM T_FUTEKIGOU f JOIN T_LOT l ON l.lot_id = f.lot_id
                                  WHERE f.sakujo_flg = 0 AND (f.lot_id = ANY($1::bigint[])
                                        OR (f.lot_id = ANY($2::bigint[]) AND f.touroku_nichiji >= $3::timestamptz))
                                  ORDER BY f.futekigou_id""", [int_array(shin_ids), int_array(tids), since, S_KANRYOU])
        tsukekae = [f for f in futs if f["tsukekae"]]
        futs = [f for f in futs if not f["tsukekae"]]
        for f in futs:
            if f["joutai_kbn"] != "OPEN":
                raise GyoumuError("KANRYOU_TORIKESHI_SHOCHI_ZUMI", genpinhyo_no=f["genpinhyo_no"],
                                  futekigou_no=f["futekigou_no"], shochi=label("SHOCHI_KBN", f["shochi_kbn"]))
        for o in outs:
            if o["lot_id"] in tids:
                continue
            ol = await get_lot(db, lot_id=o["lot_id"])
            if D(ol["genzai_suuryou"]) != D(o["sanshutsu_suuryou"]) or await _downstream_used(db, o["lot_id"], hids, since):
                raise GyoumuError("KASHU_SHIYOU_ZUMI", genpinhyo_no=o["genpinhyo_no"])
        for t in tgts:
            if await _downstream_used(db, t["lot_id"], hids, since):
                raise GyoumuError("KASHU_SHIYOU_ZUMI", genpinhyo_no=t["genpinhyo_no"])
        # 次の製品BOP へ引き継いだロットは、先に引継ぎを取り消す（製品BOP が違うまま戻さない。DESIGN_NOTES 93）
        jb = await one(db, "SELECT seihin_bop_id FROM M_BOP_SHIYOU_KASHO WHERE bop_shiyou_kasho_id = $1",
                       [j["bop_shiyou_kasho_id"]])
        for x in tgts + [await get_lot(db, lot_id=o["lot_id"]) for o in outs if o["lot_id"] not in tids]:
            if x["seihin_bop_id"] is not None and jb and x["seihin_bop_id"] != jb["seihin_bop_id"]:
                raise GyoumuError("HIKITSUGI_ZUMI", genpinhyo_no=x["genpinhyo_no"])
        # 部材ロットへ数量を戻せるか（出荷・移動・廃棄・別拠点・別のロットになったなら止める。DESIGN_NOTES 215）
        buzai_mae = await _buzai_modoshi_kenshou(db, j, hids, tids)
        now = utcnow()
        k = await get_kyoten(db, kyoten_id=j["jisshi_kyoten_id"])
        nos = []
        new_lot_ids = {o["lot_id"] for o in outs if o["lot_id"] not in tids}
        modoshi: list[int] = []   # 受払を打ち消したロット（部材を含む。製造指示の完了の見直しに使う）
        # 対象の完了の前の物理状態（値の無い移行前の完了は仕掛中。DESIGN_NOTES 205）
        mae_butsuri = {r["lot_id"]: r["mae_butsuri_joutai_kbn"] for r in await db.query(
            "SELECT lot_id, mae_butsuri_joutai_kbn FROM T_KOUTEI_JISSEKI_LOT WHERE koutei_jisseki_id = $1 "
            "AND yakuwari_kbn = 'TARGET' AND sakujo_flg = 0", [koutei_jisseki_id])}
        for h in hs:
            c = await create_henkan(db, user, S_KANRYOU_TORIKESHI, houjin_id=h["houjin_id"], kyoten=k,
                                    shubetsu=h["henkan_shubetsu_kbn"], jisseki_id=koutei_jisseki_id,
                                    torikeshi_taishou_id=h["lot_henkan_id"], now=now)
            nos.append(c["lot_henkan_no"])
            for u in await db.query("SELECT * FROM T_LOT_UKEHARAI WHERE hasseimoto_shubetsu_kbn = 'LOT_HENKAN' "
                                    "AND hasseimoto_id = $1 AND sakujo_flg = 0", [h["lot_henkan_id"]]):
                await add_ukeharai(db, user, S_KANRYOU_TORIKESHI, lot_id=u["lot_id"], houjin_id=u["shoyuu_houjin_id"],
                                   hinmoku_id=u["hinmoku_id"], kyoten_id=u["kyoten_id"], kbn=u["ukeharai_kbn"],
                                   suuryou=-D(u["zougen_suuryou"]), src_kbn="LOT_HENKAN", src_id=c["lot_henkan_id"],
                                   now=now)
                ul = await get_lot(db, lot_id=u["lot_id"])
                modoshi.append(u["lot_id"])
                vals = {"genzai_suuryou": D(ul["genzai_suuryou"]) - D(u["zougen_suuryou"])}
                if u["lot_id"] in new_lot_ids:
                    vals["sakujo_flg"] = 1
                elif ul["butsuri_joutai_kbn"] == "CONSUMED" and u["lot_id"] not in tids:
                    # 部材は消費の前の物理状態へ（値の無い移行前の完了は在庫。DESIGN_NOTES 215）
                    vals["butsuri_joutai_kbn"] = buzai_mae.get(u["lot_id"]) or "STOCK"
                elif ul["butsuri_joutai_kbn"] == "CONSUMED":
                    # 消費した対象も数量と一緒に完了の前の物理状態へ（下でも同じ値にする。消費済のまま数量を持たせない。
                    # DESIGN_NOTES 227）
                    vals["butsuri_joutai_kbn"] = mae_butsuri.get(u["lot_id"]) or "WIP"
                await lot_koushin(db, user, S_KANRYOU_TORIKESHI, u["lot_id"], vals)
            await update(db, "T_LOT_HENKAN", h["lot_henkan_id"], {"joutai_kbn": "CANCELLED"}, user, S_KANRYOU_TORIKESHI)
        # 対象（一緒に加工した対象を含む）を着手前の待ちに、完了の前の物理状態で戻す（DESIGN_NOTES 205。値の無い移行前の
        # 完了は仕掛中）
        for t in tgts:
            vals = {"butsuri_joutai_kbn": mae_butsuri.get(t["lot_id"]) or "WIP", "koutei_joutai_kbn": "WAIT",
                    "genzai_bop_shiyou_kasho_id": j["bop_shiyou_kasho_id"],
                    "genzai_koutei_group_step_id": j["koutei_group_step_id"]}
            if t["lot_id"] == target["lot_id"] and j["mae_modorisaki_koutei_group_step_id"]:
                # この完了でリワークを終えていた（復帰先の完了か、全数不良。DESIGN_NOTES 203・207）：戻り先・復帰先を戻し、
                # この完了で閉じた不適合を処置決定に戻す（移行前の完了は復帰先＝この工程）
                vals.update({"modorisaki_koutei_group_step_id": j["mae_modorisaki_koutei_group_step_id"],
                             "fukkisaki_koutei_group_step_id": j["mae_fukkisaki_koutei_group_step_id"]
                             or j["koutei_group_step_id"]})
                await db.execute("""UPDATE T_FUTEKIGOU SET joutai_kbn = 'DECIDED', koushinsha = $1, koushin_nichiji = $2,
                                           koushin_shori = $3
                                     WHERE lot_id = $4 AND shochi_kbn = 'REWORK' AND joutai_kbn = 'CLOSED' AND sakujo_flg = 0
                                       AND koushin_shori = $5 AND koushin_nichiji = (SELECT kanryou_nichiji FROM T_KOUTEI_JISSEKI
                                                                                     WHERE koutei_jisseki_id = $6)""",
                                 [user, now, S_KANRYOU_TORIKESHI, t["lot_id"], S_KANRYOU, koutei_jisseki_id])
            await lot_koushin(db, user, S_KANRYOU_TORIKESHI, t["lot_id"], vals)
            await add_rireki(db, user, S_KANRYOU_TORIKESHI, lot=t, usage_id=j["bop_shiyou_kasho_id"],
                             step_id=j["koutei_group_step_id"], jishou="CANCEL", kyoten_id=t["shozai_kyoten_id"],
                             jisseki_id=koutei_jisseki_id, now=now)
        for f in tsukekae:   # 出力ロットへ付け替えたリワークの不適合を対象ロットへ戻す（DESIGN_NOTES 206）
            await update(db, "T_FUTEKIGOU", f["futekigou_id"], {"lot_id": target["lot_id"]}, user, S_KANRYOU_TORIKESHI)
        # 無効にしたロットの処置前の不適合は論理削除する（DESIGN_NOTES 198）
        for f in futs:
            if f["lot_id"] in new_lot_ids:
                await update(db, "T_FUTEKIGOU", f["futekigou_id"], {"sakujo_flg": 1}, user, S_KANRYOU_TORIKESHI)
        # 無効にしたロットを指す記録をロットと一緒に片付ける：保留（不適合の有無を問わない）は解除、検査結果と明細・
        # 使用期限の変更履歴・棚卸の明細は論理削除（DESIGN_NOTES 201）
        if new_lot_ids:
            arr = int_array(sorted(new_lot_ids))
            await db.execute("UPDATE T_LOT_HORYUU SET kaijo_nichiji = $1, kaijosha = $2, koushinsha = $2, koushin_nichiji = $1, "
                             "koushin_shori = $3 WHERE lot_id = ANY($4::bigint[]) AND kaijo_nichiji IS NULL AND sakujo_flg = 0",
                             [now, user, S_KANRYOU_TORIKESHI, arr])
            for r in await db.query("SELECT * FROM T_LOT WHERE lot_id = ANY($1::bigint[]) AND horyuu_flg = 1 "
                                    "ORDER BY lot_id", [arr]):
                await lot_koushin(db, user, S_KANRYOU_TORIKESHI, r["lot_id"], {"horyuu_flg": 0}, ima=r)
            await db.execute("UPDATE T_KENSA_KEKKA_MEISAI SET sakujo_flg = 1, koushinsha = $1, koushin_nichiji = $2, "
                             "koushin_shori = $3 WHERE sakujo_flg = 0 AND kensa_kekka_id IN (SELECT kensa_kekka_id FROM "
                             "T_KENSA_KEKKA WHERE lot_id = ANY($4::bigint[]) AND sakujo_flg = 0)",
                             [user, now, S_KANRYOU_TORIKESHI, arr])
            for tbl in ("T_KENSA_KEKKA", "T_LOT_KIGEN_RIREKI", "T_TANAOROSHI_MEISAI"):
                await db.execute(f"UPDATE {tbl} SET sakujo_flg = 1, koushinsha = $1, koushin_nichiji = $2, koushin_shori = $3 "
                                 "WHERE lot_id = ANY($4::bigint[]) AND sakujo_flg = 0", [user, now, S_KANRYOU_TORIKESHI, arr])
        await update(db, "T_KOUTEI_JISSEKI", koutei_jisseki_id, {"joutai_kbn": "CANCELLED"}, user, S_KANRYOU_TORIKESHI)
        kaijo = await H.seiri(db, user, S_KANRYOU_TORIKESHI, list(tids) + [o["lot_id"] for o in outs],
                              f"完了の取消（{j['koutei_jisseki_no']}）", now)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=list(tids) + [o["lot_id"] for o in outs] + modoshi)
        lot = await get_lot(db, lot_id=target["lot_id"])
        mukou = [o["genpinhyo_no"] for o in outs if o["lot_id"] in new_lot_ids]
    return {"koutei_jisseki_id": koutei_jisseki_id, "torikeshi_lot_henkan_nos": nos, "lot": lot_summary(lot),
            "mukou_lots": mukou, "jidou_kaijo": kaijo}


# ---------------------------------------------------------------------------
# リワーク・検査
# ---------------------------------------------------------------------------
async def rework_shiji(db: Database, user: str, genpinhyo_no: str, bikou: str | None = None) -> dict:
    """不合格ロットのリワークを指示する（不適合の処置＝リワーク、承認者＝操作者）。

    製品BOPのリワークの遷移ルール（遷移元＝ロットの現在の使用箇所）の遷移先ステップを戻り先、ロットの現在ステップを復帰先にし、
    品質状態を未判定に戻して戻り先ステップの待ちにする。
    記録: T_FUTEKIGOU（処置＝リワーク、処置決定）、T_LOT（戻り先・復帰先・現在ステップ・品質）、T_LOT_KOUTEI_RIREKI（リワーク戻し）
    起票済み（処置前）の不適合があればそれを処置決定にし、無ければ新しく作る。保留が残っていれば解除する。
    戻り値: {'futekigou_no', 'lot': lot_summary, 'modorisaki': {'step_no','koutei_mei'}, 'fukkisaki': {'step_no','koutei_mei'},
             'jidou_kaijo': [..]（自動で外した受注の引当）}
    例外: REWORK_SENI_NASHI、REWORK_CHUU（もうリワーク中。DESIGN_NOTES 206）
    """
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        if lot["modorisaki_koutei_group_step_id"] or lot["fukkisaki_koutei_group_step_id"]:   # DESIGN_NOTES 206
            raise GyoumuError("REWORK_CHUU", genpinhyo_no=genpinhyo_no, sousa="リワークの指示")
        rule = await one(db, "SELECT * FROM M_BOP_SENI WHERE seni_moto_bop_shiyou_kasho_id = $1 AND seni_shubetsu_kbn = 'REWORK' "
                             "AND sakujo_flg = 0 ORDER BY bop_seni_id LIMIT 1", [lot["genzai_bop_shiyou_kasho_id"]])
        if not rule:
            raise GyoumuError("REWORK_SENI_NASHI")
        from ._common import first_step_id
        to_u = rule["seni_saki_bop_shiyou_kasho_id"]
        to_s = rule["seni_saki_koutei_group_step_id"] or await first_step_id(db, to_u)
        k = await get_kyoten(db, kyoten_id=lot["shozai_kyoten_id"])
        now = utcnow()
        open_f = await one(db, "SELECT futekigou_id, futekigou_no FROM T_FUTEKIGOU WHERE lot_id = $1 AND joutai_kbn = 'OPEN' "
                               "AND sakujo_flg = 0 ORDER BY futekigou_id DESC LIMIT 1", [lot["lot_id"]])
        if open_f:
            fno = open_f["futekigou_no"]
            await update(db, "T_FUTEKIGOU", open_f["futekigou_id"], {"shochi_kbn": "REWORK", "shouninsha": user,
                                                                     "joutai_kbn": "DECIDED"}, user, S_REWORK)
        else:
            fno = await next_doc_no(db, "T_FUTEKIGOU", "futekigou_no", "NC", k, now)
            await insert(db, "T_FUTEKIGOU", {"houjin_id": lot["shoyuu_houjin_id"], "futekigou_no": fno,
                                             "lot_id": lot["lot_id"], "futekigou_suuryou": D(lot["genzai_suuryou"]),
                                             "shochi_kbn": "REWORK", "shouninsha": user, "joutai_kbn": "DECIDED"},
                         user, S_REWORK)
        if lot["horyuu_flg"]:
            await db.execute("UPDATE T_LOT_HORYUU SET kaijo_nichiji = $1, kaijosha = $2, koushinsha = $2, "
                             "koushin_nichiji = $1, koushin_shori = $3 WHERE lot_id = $4 AND kaijo_nichiji IS NULL "
                             "AND sakujo_flg = 0", [now, user, S_REWORK, lot["lot_id"]])
            await lot_koushin(db, user, S_REWORK, lot["lot_id"], {"horyuu_flg": 0})
        fukki = lot["genzai_koutei_group_step_id"]
        await lot_koushin(db, user, S_REWORK, lot["lot_id"], {
            "modorisaki_koutei_group_step_id": to_s, "fukkisaki_koutei_group_step_id": fukki,
            "genzai_bop_shiyou_kasho_id": to_u, "genzai_koutei_group_step_id": to_s, "koutei_joutai_kbn": "WAIT",
            "hinshitsu_joutai_kbn": "PENDING", "shozai_hokan_basho_id": None})
        await add_rireki(db, user, S_REWORK, lot=lot, usage_id=to_u, step_id=to_s, jishou="REWORK",
                         kyoten_id=lot["shozai_kyoten_id"], now=now)
        kaijo = await H.seiri(db, user, S_REWORK, [lot["lot_id"]], "リワーク", now)
        await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[lot["lot_id"]])
        ms = await step_info(db, to_u, to_s)
        fs = await step_info(db, lot["genzai_bop_shiyou_kasho_id"], fukki)
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"futekigou_no": fno, "lot": lot_summary(lot),
            "modorisaki": {"step_no": ms["step_no"], "koutei_mei": ms["koutei_mei"]},
            "fukkisaki": {"step_no": fs["step_no"], "koutei_mei": fs["koutei_mei"]}, "jidou_kaijo": kaijo}


async def kensa_kekka_touroku(db: Database, user: str, genpinhyo_no: str, koutei_cd: str, hantei_kbn: str, *,
                              meisai: list[dict] | None = None, nukitori_suu=None) -> dict:
    """検査結果を登録し、判定でロットの品質状態を更新する。

    引数: hantei_kbn＝PASS/FAIL/COND、meisai＝[{'koumoku_no': int, 'sokuteichi': 数, 'hantei_kbn': 'OK'|'NG'}]
    検査規格はロットの品目×工程の承認済の版（無ければ KENSA_KIKAKU_NASHI。DESIGN_NOTES 220）。
    品質状態: 不合格の判定は FAIL にする。いま不合格（FAIL）のロットは、合格・条件付きの判定では品質状態を変えない
        （検査結果は記録する。不合格を戻すのは処置の特別採用・リワークだけ。DESIGN_NOTES 154）。
        品質状態を変えたら、ロットの製造指示の完了を数え直す（DESIGN_NOTES 218）。
    戻り値: {'kensa_kekka_no', 'kensa_kekka_id', 'lot': lot_summary, 'jidou_kaijo': [..]（不合格で自動で外した受注の引当）,
             'hinshitsu_sueoki': bool（不合格のため品質状態を据え置いた）}
    例外: KENSA_KIKAKU_NASHI、KENSA_HANTEI_FUSEI（項目に NG があるのに合格）
    """
    if hantei_kbn == "PASS" and any((m.get("hantei_kbn") or "OK") == "NG" for m in meisai or []):
        raise GyoumuError("KENSA_HANTEI_FUSEI", koumoku=", ".join(str(m["koumoku_no"]) for m in meisai or []
                                                                 if m.get("hantei_kbn") == "NG"))
    async with db.transaction():
        lot = await get_lot(db, genpinhyo_no)
        spec = await one(db, """SELECT s.*, p.koutei_cd FROM M_KENSA_KIKAKU s JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                                 WHERE s.hinmoku_id = $1 AND p.koutei_cd = $2 AND s.joutai_kbn = 'APPROVED'
                                   AND s.sakujo_flg = 0 ORDER BY s.han DESC LIMIT 1""", [lot["hinmoku_id"], koutei_cd])
        if not spec:
            raise GyoumuError("KENSA_KIKAKU_NASHI", itm_cd=lot["itm_cd"], koutei_cd=koutei_cd)
        k = await get_kyoten(db, kyoten_id=lot["shozai_kyoten_id"])
        now = utcnow()
        st = await one(db, """SELECT s.koutei_group_step_id FROM M_BOP_SHIYOU_KASHO u
                                JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_id = u.koutei_group_id AND s.sakujo_flg = 0
                               WHERE u.seihin_bop_id = $1 AND s.koutei_id = $2 AND u.sakujo_flg = 0
                               ORDER BY u.shiyou_jun, s.step_no LIMIT 1""", [lot["seihin_bop_id"], spec["koutei_id"]])
        step_id = st["koutei_group_step_id"] if st else lot["genzai_koutei_group_step_id"]
        no = await next_doc_no(db, "T_KENSA_KEKKA", "kensa_kekka_no", "QC", k, now)
        kid = await insert(db, "T_KENSA_KEKKA", {"houjin_id": lot["shoyuu_houjin_id"], "kensa_kekka_no": no,
                                                 "lot_id": lot["lot_id"], "kensa_kikaku_id": spec["kensa_kikaku_id"],
                                                 "koutei_group_step_id": step_id,
                                                 "hantei_kbn": hantei_kbn, "nukitori_suu": nukitori_suu,
                                                 "kensasha": user}, user, S_KENSA)
        for m in meisai or []:
            it = await one(db, "SELECT kensa_kikaku_koumoku_id FROM M_KENSA_KIKAKU_KOUMOKU WHERE kensa_kikaku_id = $1 "
                               "AND koumoku_no = $2 AND sakujo_flg = 0", [spec["kensa_kikaku_id"], int(m["koumoku_no"])])
            if it:
                await insert(db, "T_KENSA_KEKKA_MEISAI", {"kensa_kekka_id": kid,
                                                          "kensa_kikaku_koumoku_id": it["kensa_kikaku_koumoku_id"],
                                                          "sokuteichi": m.get("sokuteichi"),
                                                          "hantei_kbn": m.get("hantei_kbn", "OK")}, user, S_KENSA)
        sueoki = lot["hinshitsu_joutai_kbn"] == "FAIL" and hantei_kbn != "FAIL"
        if not sueoki:
            await lot_koushin(db, user, S_KENSA, lot["lot_id"], {"hinshitsu_joutai_kbn": hantei_kbn})
        kaijo = []
        if hantei_kbn == "FAIL":
            kaijo = await H.seiri(db, user, S_KENSA, [lot["lot_id"]], f"検査不合格（{no}）", now)
        if not sueoki:   # 品質状態が変わると製造指示の完了が変わる（完成した良品が不合格になれば未完了に戻る。DESIGN_NOTES 218）
            await seizou_shiji.joutai_minaoshi(db, user, lot_ids=[lot["lot_id"]])
        lot = await get_lot(db, lot_id=lot["lot_id"])
    return {"kensa_kekka_no": no, "kensa_kekka_id": kid, "lot": lot_summary(lot), "jidou_kaijo": kaijo,
            "hinshitsu_sueoki": sueoki}


async def jisseki_shousai(db: Database, koutei_jisseki_id: int) -> dict:
    """工程実績の詳細（作業者・装置・区間・不良・部材・関係するロット変換）。

    戻り値: _jisseki_view の dict ＋ {'genpinhyo_no','koutei': step,'furyou': {理由: 数},
             'buzai': [{'genpinhyo_no','itm_cd','hinmoku_mei','suuryou'}], 'lot_henkan': [{'lot_henkan_no','henkan_shubetsu_kbn','joutai_kbn'}]}
    """
    j = await _jisseki(db, koutei_jisseki_id)
    v = await _jisseki_view(db, j)
    lot = await get_lot(db, lot_id=j["lot_id"])
    si = await step_info(db, j["bop_shiyou_kasho_id"], j["koutei_group_step_id"])
    v.update({"genpinhyo_no": lot["genpinhyo_no"], "koutei": _step_dict(si),
              "furyou": await _furyou_rows(db, koutei_jisseki_id),
              "buzai": await db.query("""SELECT l.genpinhyo_no, i.itm_cd, i.hinmoku_mei, x.suuryou
                                           FROM T_KOUTEI_JISSEKI_LOT x JOIN T_LOT l ON l.lot_id = x.lot_id
                                           JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                                          WHERE x.koutei_jisseki_id = $1 AND x.yakuwari_kbn = 'MATERIAL' AND x.sakujo_flg = 0
                                          ORDER BY x.koutei_jisseki_lot_id""", [koutei_jisseki_id]),
              "lot_henkan": await db.query("SELECT lot_henkan_no, henkan_shubetsu_kbn, joutai_kbn FROM T_LOT_HENKAN "
                                           "WHERE koutei_jisseki_id = $1 AND sakujo_flg = 0 ORDER BY lot_henkan_id",
                                           [koutei_jisseki_id])})
    return v
