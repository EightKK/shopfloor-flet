"""管理：監査ログの照会、拠点カレンダー、連携（送信キューと再送・受信の一覧）、アラートの判定、ロットの状態の点検。

- 監査ログ：DB のトリガー（db/migrate.ensure_kansa）が全表の登録・変更・論理削除を T_KANSA_LOG に書く。ここは照会だけ。
- 連携：本番では会計・販売管理・購買へ送る（概要設計「データ提供」）。試作に外部システムは無いので、送信は模擬
  （宛先を「停止」にすると失敗し、再送で送れる）。送るデータは renkei_sakusei が取引から作る（DESIGN_NOTES 64）。
- アラート：M_ALERT_RULE（有効なもの）ごとに対象を数える。通知はアプリ内（ホーム・管理画面）だけ。
"""
from __future__ import annotations

import calendar as _cal
import json
import re
from datetime import date, timedelta
from decimal import Decimal

from genpin.db.base import D, Database, insert, norm, one, parse_ts, to_local, update, utcnow
from genpin.schema.codes import label
from ._common import get_kyoten
from .errors import GyoumuError
from . import _lot_joutai
from . import genka
from . import ukeharai

S_CAL = "KANRI.CALENDAR"
S_RENKEI = "KANRI.RENKEI"

ATESAKI = {"ACCOUNTING": "会計", "SALES": "販売管理", "PURCHASING": "購買"}
_TEISHI: set[str] = set()   # 止めている宛先（模擬の障害。ブラウザのセッションの間だけ）


# ---------------------------------------------------------------------------
# ロットの状態の点検（DESIGN_NOTES 227）
# ---------------------------------------------------------------------------
async def lot_joutai_tenken(db: Database) -> list[dict]:
    """全ロット（論理削除したものも）が、許される状態の組み合わせ（docs/DATA_MODEL.md の T_LOT「状態の組み合わせ」）を
    満たすかを点検する。新しい DB では CHECK 制約で守るので空になる。前の版の DB で、移行で確かめられなかった行が見つかる。

    戻り値: [{'lot_id','genpinhyo_no','sakujo_flg','ihan': [違反した条件の説明]}]（空＝違反なし）
    """
    return await _lot_joutai.tenken(db)


# ---------------------------------------------------------------------------
# 監査ログ
# ---------------------------------------------------------------------------
async def kansa_log_ichiran(db: Database, *, taishou_table: str | None = None, login_id: str | None = None,
                            sousa: str | None = None, limit: int = 200) -> list[dict]:
    """監査ログ（新しい順）。戻り値: [{'kansa_log_id','hassei_nichiji','login_id','hyouji_mei','sousa','taishou_table',
    'taishou_id','henkou_naiyou'（JSON の文字列）}]"""
    where, params = ["k.sakujo_flg = 0"], []
    if taishou_table:
        params.append(taishou_table.upper())
        where.append(f"k.taishou_table = ${len(params)}")
    if login_id:
        params.append(login_id)
        where.append(f"(u.login_id = ${len(params)} OR k.tourokusha = ${len(params)})")
    if sousa:
        params.append(f"{sousa}%")
        where.append(f"k.sousa LIKE ${len(params)}")
    return await db.query(f"""SELECT k.kansa_log_id, k.hassei_nichiji, COALESCE(u.login_id, k.tourokusha) AS login_id,
                                     u.hyouji_mei, k.sousa, k.taishou_table, k.taishou_id, k.henkou_naiyou
                                FROM T_KANSA_LOG k LEFT JOIN M_USER u ON u.user_id = k.user_id
                               WHERE {' AND '.join(where)} ORDER BY k.hassei_nichiji DESC, k.kansa_log_id DESC LIMIT {int(limit)}""", params)


# ---------------------------------------------------------------------------
# 拠点カレンダー
# ---------------------------------------------------------------------------
async def calendar_tsuki(db: Database, kyoten_cd: str, nen: int, tsuki: int) -> dict:
    """拠点の1か月のカレンダー。戻り値: {'kyoten_cd','nen','tsuki','hi': [{'hizuke','youbi'（0=月）,'kadoubi': 1|0|None（未登録）}],
    'kadoubi_suu','mitouroku_suu'}"""
    k = await get_kyoten(db, kyoten_cd)
    first = date(nen, tsuki, 1)
    last = date(nen, tsuki, _cal.monthrange(nen, tsuki)[1])
    rows = {str(r["hizuke"])[:10]: r["kadoubi_flg"] for r in await db.query(
        "SELECT hizuke, kadoubi_flg FROM M_KYOTEN_CALENDAR WHERE kyoten_id = $1 AND hizuke BETWEEN $2::date AND $3::date "
        "AND sakujo_flg = 0", [k["kyoten_id"], first.isoformat(), last.isoformat()])}
    hi = []
    d = first
    while d <= last:
        hi.append({"hizuke": d.isoformat(), "youbi": d.weekday(), "kadoubi": rows.get(d.isoformat())})
        d += timedelta(days=1)
    return {"kyoten_cd": kyoten_cd, "nen": nen, "tsuki": tsuki, "hi": hi,
            "kadoubi_suu": sum(1 for h in hi if h["kadoubi"] == 1),
            "mitouroku_suu": sum(1 for h in hi if h["kadoubi"] is None)}


async def calendar_settei(db: Database, user: str, kyoten_cd: str, hizuke: str, kadoubi: int) -> dict:
    """1日の稼働日・非稼働日を決める（無ければ登録）。戻り値: {'hizuke','kadoubi'}"""
    kadoubi = 1 if int(kadoubi) else 0
    async with db.transaction():
        k = await get_kyoten(db, kyoten_cd)
        h = date.fromisoformat(hizuke[:10]).isoformat()
        r = await one(db, "SELECT kyoten_calendar_id FROM M_KYOTEN_CALENDAR WHERE kyoten_id = $1 AND hizuke = $2::date "
                          "AND sakujo_flg = 0", [k["kyoten_id"], h])
        if r:
            await update(db, "M_KYOTEN_CALENDAR", r["kyoten_calendar_id"], {"kadoubi_flg": kadoubi}, user, S_CAL)
        else:
            await insert(db, "M_KYOTEN_CALENDAR", {"houjin_id": k["houjin_id"], "kyoten_id": k["kyoten_id"], "hizuke": h,
                                                   "kadoubi_flg": kadoubi}, user, S_CAL)
    return {"hizuke": h, "kadoubi": kadoubi}


async def calendar_tsuki_sakusei(db: Database, user: str, kyoten_cd: str, nen: int, tsuki: int) -> dict:
    """未登録の日を登録する（土日＝非稼働、ほか＝稼働）。戻り値: {'tsuika': 足した日数}"""
    c = await calendar_tsuki(db, kyoten_cd, nen, tsuki)
    n = 0
    async with db.transaction():
        for h in c["hi"]:
            if h["kadoubi"] is None:
                await calendar_settei(db, user, kyoten_cd, h["hizuke"], 0 if h["youbi"] >= 5 else 1)
                n += 1
    return {"tsuika": n}


# ---------------------------------------------------------------------------
# 連携
# ---------------------------------------------------------------------------
async def renkei_sakusei(db: Database, user: str) -> dict:
    """送るデータを取引から作り、送信キュー（T_RENKEI_SOUSHIN、送信待ち）に入れる。作ったことのあるものは作らない
    （メッセージIDで判定。会計だけは下の訂正版の決まりに従う）。
      販売管理 SAL-<出荷番号>：顧客への出荷（出荷済）とロット・数量。受注から出荷準備した出荷は、明細に受注番号・行番号・
               販売単価・金額（数量×単価を法人の機能通貨の桁で丸めたもの。単価が無ければ空）と通貨を足す（受注なしの出荷は今どおり）
      購買     PUR-<受入番号>：仕入先からの受入（取り消した受入は作らない）
      取消     作った後で出荷・受入を取り消したら SAL-<出荷番号>-C・PUR-<受入番号>-C（torikeshi＝true・moto_message_id＝元の
               メッセージID・取消理由）を作る。倉庫の出荷の確定の取消で準備中に戻した出荷は、新しい出荷番号で確定したときに
               SAL を作る（DESIGN_NOTES 222）
      品目     品目は ITM_CD＋SUB1〜SUB3 で1つ。PUR・ACC の hinmoku は ITM_CD で、sub1・sub2・sub3 を並べる。SAL の明細の
               hinmoku は表示用（ITM_CD と SUB1）のまま、itm_cd・sub1・sub2・sub3 を足す（DESIGN_NOTES 229）
      会計     ACC-<拠点>-<日付>：拠点・日ごとの受払の集計と工数。日は拠点のタイムゾーンの暦日で、拠点の前日までの日。
               受払は ukeharai[]＝{kbn, hinmoku, sub1, sub2, sub3, suuryou}（品目×区分の合計。増減で、払は負）。数え方は
               受払表と同じ（ukeharai.kyoten_hi_ukeharai）：kbn は受払区分、拠点間の移動は IDOU_DE（出発した拠点・出発の日）と
               IDOU_IRI（到着した拠点・到着の日）。工程間の振替・分割・統合は拠点の中で相殺するので出さない（DESIGN_NOTES 229）。
               過去日付の受払の登録などでその日の集計が変わったときは、その日の最後のメッセージと内容（teisei・moto_message_id
               を除く）を比べ、違えば訂正版 ACC-<拠点>-<日付>-R2、-R3…（差分でなくその日の全量。teisei＝版の番号、
               moto_message_id＝初回のID を足す）を作る。内容が同じなら作らない（DESIGN_NOTES 155）。送った日の受払が
               取消などですべて無くなったときは、空の全量（ukeharai＝[]）の訂正版を作る（DESIGN_NOTES 229）
    戻り値: {'sakusei': {宛先: 件数}}
    """
    out = {k: 0 for k in ATESAKI}
    async with db.transaction():
        have = {r["message_id"] for r in await db.query("SELECT message_id FROM T_RENKEI_SOUSHIN WHERE sakujo_flg = 0")}

        async def put(houjin_id, mid, atesaki, naiyou):
            if mid in have:
                return
            await insert(db, "T_RENKEI_SOUSHIN", {"houjin_id": houjin_id, "message_id": mid, "atesaki_shubetsu": atesaki,
                                                  "naiyou": json.dumps(naiyou, ensure_ascii=False, default=str),
                                                  "joutai_kbn": "PENDING", "saisou_kaisuu": 0}, user, S_RENKEI)
            have.add(mid)
            out[atesaki] += 1

        for s in await db.query("""SELECT s.shukka_id, s.shukka_no, s.houjin_id, s.gaibu_denpyou_no, s.shukka_nichiji,
                                          t.torihikisaki_cd, t.gaibu_cd
                                     FROM T_SHUKKA s LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = s.torihikisaki_id
                                    WHERE s.joutai_kbn = 'SHIPPED' AND s.shukkasaki_kbn = 'CUSTOMER' AND s.sakujo_flg = 0"""):
            m = await db.query("""SELECT l.genpinhyo_no, i.itm_cd, i.sub1, i.sub2, i.sub3, x.suuryou, j.juchu_no, jm.gyou_no, jm.hanbai_tanka,
                                         h.hikiate_suuryou, hj.kinou_tsuuka_cd AS tsuuka_cd
                                    FROM T_SHUKKA_MEISAI x
                                    JOIN T_LOT l ON l.lot_id = x.lot_id JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                                    LEFT JOIN T_JUCHU_HIKIATE h ON h.shukka_meisai_id = x.shukka_meisai_id AND h.sakujo_flg = 0
                                         AND h.joutai_kbn = 'SHUKKA'
                                    LEFT JOIN T_JUCHU_MEISAI jm ON jm.juchu_meisai_id = h.juchu_meisai_id
                                    LEFT JOIN T_JUCHU j ON j.juchu_id = jm.juchu_id
                                    LEFT JOIN M_HOUJIN hj ON hj.houjin_id = j.houjin_id
                                   WHERE x.shukka_id = $1 AND x.sakujo_flg = 0
                                   ORDER BY x.shukka_meisai_id, h.juchu_hikiate_id""", [s["shukka_id"]])
            meisai = []
            for x in m:
                row = {"lot": x["genpinhyo_no"], "hinmoku": f"{x['itm_cd']} {x['sub1']}".strip(), "itm_cd": x["itm_cd"],
                       "sub1": x["sub1"] or "", "sub2": x["sub2"] or "", "sub3": x["sub3"] or "",
                       "suuryou": str(norm(x["suuryou"] if x["juchu_no"] is None else x["hikiate_suuryou"]))}
                if x["juchu_no"]:   # 受注から出荷準備した出荷（DESIGN_NOTES 126）
                    tk = x["hanbai_tanka"]
                    kin = None if tk is None else genka.kingaku_marume(D(x["hikiate_suuryou"]) * D(tk),
                                                                       genka.tsuuka_keta(x["tsuuka_cd"]))
                    row.update({"juchu_no": x["juchu_no"], "gyou_no": x["gyou_no"],
                                "hanbai_tanka": None if tk is None else str(norm(tk)),
                                "kingaku": None if kin is None else str(norm(kin)), "tsuuka": x["tsuuka_cd"]})
                meisai.append(row)
            await put(s["houjin_id"], f"SAL-{s['shukka_no']}", "SALES",
                      {"shukka_no": s["shukka_no"], "shukka_nichiji": s["shukka_nichiji"], "kokyaku": s["gaibu_cd"],
                       "sanshou_no": s["gaibu_denpyou_no"], "meisai": meisai})
        for u in await db.query("""SELECT u.ukeire_no, u.houjin_id, u.ukeire_nichiji, u.suuryou, u.gaibu_denpyou_no,
                                          u.shiiresaki_lot_no, t.gaibu_cd, i.itm_cd, i.sub1, i.sub2, i.sub3, l.genpinhyo_no
                                     FROM T_UKEIRE u LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = u.torihikisaki_id
                                     JOIN T_LOT l ON l.lot_id = u.lot_id JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                                    WHERE u.ukeiremoto_kbn = 'SUPPLIER' AND u.joutai_kbn = 'DONE' AND u.sakujo_flg = 0"""):
            await put(u["houjin_id"], f"PUR-{u['ukeire_no']}", "PURCHASING",
                      {"ukeire_no": u["ukeire_no"], "ukeire_nichiji": u["ukeire_nichiji"], "shiiresaki": u["gaibu_cd"],
                       "nouhinsho_no": u["gaibu_denpyou_no"], "hinmoku": u["itm_cd"], "sub1": u["sub1"] or "",
                       "sub2": u["sub2"] or "", "sub3": u["sub3"] or "", "suuryou": str(norm(u["suuryou"])),
                       "lot": u["genpinhyo_no"], "shiiresaki_lot": u["shiiresaki_lot_no"]})
        # 取消（作ったメッセージの取消版。DESIGN_NOTES 222）
        for s in await db.query("""SELECT shukka_no, houjin_id, torikeshi_riyuu, koushin_nichiji FROM T_SHUKKA
                                    WHERE joutai_kbn = 'CANCELLED' AND shukkasaki_kbn = 'CUSTOMER' AND sakujo_flg = 0"""):
            moto = f"SAL-{s['shukka_no']}"
            if moto in have:
                await put(s["houjin_id"], f"{moto}-C", "SALES",
                          {"shukka_no": s["shukka_no"], "torikeshi": True, "moto_message_id": moto,
                           "torikeshi_nichiji": s["koushin_nichiji"], "torikeshi_riyuu": s["torikeshi_riyuu"]})
        for u in await db.query("""SELECT ukeire_no, houjin_id, torikeshi_riyuu, koushin_nichiji FROM T_UKEIRE
                                    WHERE joutai_kbn = 'CANCELLED' AND ukeiremoto_kbn = 'SUPPLIER' AND sakujo_flg = 0"""):
            moto = f"PUR-{u['ukeire_no']}"
            if moto in have:
                await put(u["houjin_id"], f"{moto}-C", "PURCHASING",
                          {"ukeire_no": u["ukeire_no"], "torikeshi": True, "moto_message_id": moto,
                           "torikeshi_nichiji": u["koushin_nichiji"], "torikeshi_riyuu": u["torikeshi_riyuu"]})
        # 会計：拠点・日ごと。日は拠点のタイムゾーンでの暦日（JST の 0:00〜9:00 も その日に入れる。DESIGN_NOTES 96）。
        # 送るのは拠点のその日が終わった日だけ（拠点の今日は除く）。
        kyoten = {r["kyoten_id"]: r for r in await db.query("SELECT kyoten_id, kyoten_cd, timezone FROM M_KYOTEN")}
        now = utcnow()
        kyou = {kid: to_local(now, r["timezone"]).date() for kid, r in kyoten.items()}

        def hi_of(kid, ts) -> date:
            return to_local(parse_ts(ts), kyoten[kid]["timezone"]).date()

        # 受払は受払表と同じイベントから（品目は ITM_CD・SUB1〜3、拠点間の移動の出・入りを含む。DESIGN_NOTES 229）
        hin = {r["hinmoku_id"]: r for r in await db.query("SELECT hinmoku_id, itm_cd, sub1, sub2, sub3 FROM M_HINMOKU")}
        acc: dict[tuple, dict] = {}
        for x in await ukeharai.kyoten_hi_ukeharai(db):
            hi = x["hizuke"]
            if hi >= kyou[x["kyoten_id"]]:
                continue
            i = hin[x["hinmoku_id"]]
            a = acc.setdefault((kyoten[x["kyoten_id"]]["kyoten_cd"], hi), {"kyoten_id": x["kyoten_id"], "houjin": set(), "ukeharai": {}})
            key = (x["kbn"], i["itm_cd"], i["sub1"] or "", i["sub2"] or "", i["sub3"] or "")
            a["houjin"].add((*key, x["houjin_id"]))
            a["ukeharai"][key] = a["ukeharai"].get(key, Decimal(0)) + D(x["suuryou"])
        fun: dict[tuple, Decimal] = {}
        for j in await db.query("""SELECT j.jisshi_kyoten_id, j.kanryou_nichiji, COALESCE(sum(w.kousuu_fun), 0) AS fun
                                     FROM T_KOUTEI_JISSEKI j
                                     JOIN T_KOUTEI_JISSEKI_SAGYOUSHA w ON w.koutei_jisseki_id = j.koutei_jisseki_id
                                    WHERE j.joutai_kbn = 'DONE'
                                    GROUP BY j.koutei_jisseki_id, j.jisshi_kyoten_id, j.kanryou_nichiji"""):
            key = (kyoten[j["jisshi_kyoten_id"]]["kyoten_cd"], hi_of(j["jisshi_kyoten_id"], j["kanryou_nichiji"]))
            fun[key] = fun.get(key, Decimal(0)) + D(j["fun"])
        # 日ごとの最後のメッセージ（版の番号がいちばん大きいもの）。論理削除は have と同じく見ない
        saigo: dict[str, tuple[int, dict]] = {}
        for r in await db.query("""SELECT message_id, houjin_id, naiyou FROM T_RENKEI_SOUSHIN
                                    WHERE atesaki_shubetsu = 'ACCOUNTING' AND sakujo_flg = 0 ORDER BY renkei_soushin_id"""):
            m = re.fullmatch(r"(ACC-.+-\d{8})(?:-R(\d+))?", r["message_id"])
            if not m:
                continue
            han = int(m.group(2) or 1)
            if m.group(1) not in saigo or han >= saigo[m.group(1)][0]:
                nai = r["naiyou"]
                saigo[m.group(1)] = (han, json.loads(nai) if isinstance(nai, str) else nai)
                # 送った日の受払がすべて無くなった（取消など）ときも、空の全量で訂正版を作る（DESIGN_NOTES 229）
                mae = saigo[m.group(1)][1]
                k = (mae["kyoten"], date.fromisoformat(mae["hi"]))
                if k not in acc or acc[k].get("okutta"):
                    acc[k] = {"okutta": True, "houjin": {(r["houjin_id"],)}, "ukeharai": {}}
        for (kyoten_cd, hi), a in sorted(acc.items()):
            moto = f"ACC-{kyoten_cd}-{hi.strftime('%Y%m%d')}"
            naiyou = {"kyoten": kyoten_cd, "hi": hi.isoformat(), "kousuu_fun": str(norm(fun.get((kyoten_cd, hi), 0))),
                      "ukeharai": [{"kbn": kbn, "hinmoku": itm, "sub1": s1, "sub2": s2, "sub3": s3, "suuryou": str(norm(q))}
                                   for (kbn, itm, s1, s2, s3), q in sorted(a["ukeharai"].items())]}
            mid = moto
            if moto in saigo:
                han, mae = saigo[moto]
                mae = {k: v for k, v in mae.items() if k not in ("teisei", "moto_message_id")}
                if mae == json.loads(json.dumps(naiyou, ensure_ascii=False, default=str)):
                    continue
                han += 1
                mid = f"{moto}-R{han}"
                naiyou = {**naiyou, "teisei": han, "moto_message_id": moto}
            await put(min(a["houjin"])[-1], mid, "ACCOUNTING", naiyou)
    return {"sakusei": out}


def renkei_teishi_settei(atesaki: str, teishi: bool) -> list[str]:
    """宛先を止める／戻す（模擬の障害）。止めている宛先の list を返す。"""
    if atesaki not in ATESAKI:
        raise GyoumuError("SHOCHI_FUSEI", shochi_kbn=atesaki)
    (_TEISHI.add if teishi else _TEISHI.discard)(atesaki)
    return sorted(_TEISHI)


def renkei_teishi() -> list[str]:
    return sorted(_TEISHI)


async def renkei_soushin(db: Database, user: str, *, saisou: bool = False, message_id: str | None = None) -> dict:
    """送信（模擬）。送信待ち（saisou=True なら失敗も、message_id を渡せばその1件）を送り、止めている宛先は失敗にする。
    再送のときは再送回数を1足す。戻り値: {'sent','failed'}"""
    where = ["sakujo_flg = 0"]
    params: list = []
    if message_id:
        params.append(message_id)
        where.append(f"message_id = ${len(params)}")
    else:
        where.append("joutai_kbn IN ('PENDING','FAILED')" if saisou else "joutai_kbn = 'PENDING'")
    sent = failed = 0
    async with db.transaction():
        for r in await db.query(f"SELECT * FROM T_RENKEI_SOUSHIN WHERE {' AND '.join(where)} ORDER BY renkei_soushin_id",
                                params):
            vals = {"joutai_kbn": "FAILED" if r["atesaki_shubetsu"] in _TEISHI else "SENT"}
            if r["joutai_kbn"] == "FAILED":
                vals["saisou_kaisuu"] = int(r["saisou_kaisuu"] or 0) + 1
            await update(db, "T_RENKEI_SOUSHIN", r["renkei_soushin_id"], vals, user, S_RENKEI)
            if vals["joutai_kbn"] == "SENT":
                sent += 1
            else:
                failed += 1
    return {"sent": sent, "failed": failed}


async def renkei_ichiran(db: Database, *, joutai: str | None = None, atesaki: str | None = None, limit: int = 200) -> dict:
    """送信キューと受信の一覧。戻り値: {'soushin': [{'message_id','atesaki_shubetsu','joutai_kbn','saisou_kaisuu',
    'naiyou','koushin_nichiji'}], 'kensuu': {状態: 件数}, 'jushin': [...], 'teishi': [宛先]}"""
    where, params = ["sakujo_flg = 0"], []
    if joutai:
        params.append(joutai)
        where.append(f"joutai_kbn = ${len(params)}")
    if atesaki:
        params.append(atesaki)
        where.append(f"atesaki_shubetsu = ${len(params)}")
    rows = await db.query(f"""SELECT message_id, atesaki_shubetsu, joutai_kbn, saisou_kaisuu, naiyou, koushin_nichiji
                                FROM T_RENKEI_SOUSHIN WHERE {' AND '.join(where)}
                               ORDER BY renkei_soushin_id DESC LIMIT {int(limit)}""", params)
    cnt = {r["joutai_kbn"]: r["n"] for r in await db.query(
        "SELECT joutai_kbn, count(*)::int AS n FROM T_RENKEI_SOUSHIN WHERE sakujo_flg = 0 GROUP BY 1")}
    jushin = await db.query("""SELECT message_id, soushinmoto_kbn, joutai_kbn, naiyou, touroku_nichiji FROM T_RENKEI_JUSHIN
                                WHERE sakujo_flg = 0 ORDER BY renkei_jushin_id DESC LIMIT 100""")
    return {"soushin": rows, "kensuu": cnt, "jushin": jushin, "teishi": renkei_teishi()}


# ---------------------------------------------------------------------------
# アラート
# ---------------------------------------------------------------------------
async def alert_hantei(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """有効なアラート条件ごとに、いま当てはまる対象を数える。
      STAGNATION 滞留（標準LT超過の仕掛。zaiko.tairyuu_ichiran）／LONG_HOLD 長い保留（条件 {"nissuu": N} 日を超えて解除されて
      いない保留）／STOCK_DIFF 棚卸差異（最後に確定した棚卸の差異）／INTEG_ERROR 連携エラー（送信の失敗）／
      NOUKI_OKURE 納期遅れ（納期を過ぎて残数のある受注の行）／HIKIATE_FUSOKU 引当不足（条件 {"nissuu": N}：納期まで N 日以内
      〈過ぎたものも〉で引当待ちのある行。既定 3）／HIKIATE_KAIJO 引当の自動解除（自動で外れた引当があり、まだ引当待ちのある行）。
      受注の3つは受注一覧の警告（juchu.juchu_ichiran）と同じ判定／SEIZOU_OKURE 製造指示の遅れ（未完了の製造指示のうち、
      納期遅れ・遅れ見込み・着手遅れ・良品なしのどれかがあるもの。seizou_shiji.ichiran の警告と同じ判定。DESIGN_NOTES 166・189・218）／
      KIGEN_GIRE 使用期限切れ（期限を過ぎて数量の残るロット）／KIGEN_MAJIKA 使用期限間近（条件 {"nissuu": N}：N 日以内に
      期限が来るロット。既定 30。どちらも zaiko.kigen_ichiran と同じ判定。DESIGN_NOTES 174）／
      SOUCHI_TEISHI 装置の長い停止（条件 {"jikan": N}：停止〈保全中は除く〉が N 時間を超えて続いている装置。既定 2。DESIGN_NOTES 183）／
      KANBAN_KIRE かんばんの在庫切れ（在庫の枚数が 0 のかんばん。kanban.ichiran と同じ数え方。DESIGN_NOTES 194）
    戻り値: [{'alert_rule_cd','taishou_kbn','taishou_mei','tsuuchisaki','houjin_cd','kensuu','items': [文字列]}]
    """
    from . import zaiko

    rules = await db.query("""SELECT r.*, h.houjin_cd FROM M_ALERT_RULE r JOIN M_HOUJIN h ON h.houjin_id = r.houjin_id
                               WHERE r.yuukou_flg = 1 AND r.sakujo_flg = 0 AND ($1::text IS NULL OR h.houjin_cd = $1)
                               ORDER BY r.alert_rule_cd""", [houjin_cd])
    now = utcnow()
    out = []
    for r in rules:
        try:
            jouken = json.loads(r["jouken"] or "{}")
        except ValueError:
            jouken = {}
        items: list[str] = []
        kbn = r["taishou_kbn"]
        if kbn == "STAGNATION":
            kyo = {k["kyoten_cd"] for k in await db.query(
                "SELECT k.kyoten_cd FROM M_KYOTEN k WHERE k.houjin_id = $1 AND k.sakujo_flg = 0", [r["houjin_id"]])}
            for t in await zaiko.tairyuu_ichiran(db):
                if t["kyoten_cd"] in kyo:
                    items.append(f"{t['genpinhyo_no']}　{t['koutei_mei']}　{t['keika_nissuu']}日／標準{t['hyoujun_lt']}日")
        elif kbn == "LONG_HOLD":
            n = int(jouken.get("nissuu", 3))
            for h in await db.query("""SELECT l.genpinhyo_no, h.horyuu_riyuu_kbn, h.bikou, h.horyuu_nichiji FROM T_LOT_HORYUU h
                                         JOIN T_LOT l ON l.lot_id = h.lot_id
                                        WHERE h.kaijo_nichiji IS NULL AND h.sakujo_flg = 0 AND l.shoyuu_houjin_id = $1
                                          AND h.horyuu_nichiji < $2::timestamptz ORDER BY h.horyuu_nichiji""",
                                    [r["houjin_id"], (now - timedelta(days=n)).isoformat()]):
                items.append(f"{h['genpinhyo_no']}　{h['bikou'] or label('HORYUU_RIYUU_KBN', h['horyuu_riyuu_kbn'])}"
                             f"　{str(h['horyuu_nichiji'])[:10]} から")
        elif kbn == "STOCK_DIFF":
            for m in await db.query("""SELECT t.tanaoroshi_no, l.genpinhyo_no, m.sai_suuryou FROM T_TANAOROSHI t
                                         JOIN T_TANAOROSHI_MEISAI m ON m.tanaoroshi_id = t.tanaoroshi_id AND m.sakujo_flg = 0
                                         JOIN T_LOT l ON l.lot_id = m.lot_id
                                        WHERE t.houjin_id = $1 AND t.joutai_kbn = 'CONFIRMED' AND m.sai_suuryou <> 0
                                          AND t.tanaoroshi_id IN (SELECT max(tanaoroshi_id) FROM T_TANAOROSHI
                                                                   WHERE joutai_kbn = 'CONFIRMED' GROUP BY kyoten_id)""",
                                    [r["houjin_id"]]):
                items.append(f"{m['tanaoroshi_no']}　{m['genpinhyo_no']}　差異 {norm(m['sai_suuryou'])}")
        elif kbn in ("NOUKI_OKURE", "HIKIATE_FUSOKU", "HIKIATE_KAIJO"):
            from . import juchu
            code = {"NOUKI_OKURE": "JUCHU_NOUKI_OKURE", "HIKIATE_FUSOKU": "JUCHU_HIKIATE_FUSOKU",
                    "HIKIATE_KAIJO": "JUCHU_JIDOU_KAIJO"}[kbn]
            for j in await juchu.juchu_ichiran(db, houjin_cd=r["houjin_cd"], joutai_kbn="OPEN", keikoku_nomi=True,
                                               fusoku_nissuu=int(jouken.get("nissuu", juchu.FUSOKU_NISSUU)), limit=None):
                for e in j["keikoku"]:
                    if e["code"] == code:
                        items.append(f"{j['juchu_no']}-{e['detail']['gyou_no']}　{j['saki_mei']}　{e['message']}")
        elif kbn == "SEIZOU_OKURE":
            from . import seizou_shiji
            mei = {"SEIZOU_NOUKI_OKURE": "納期遅れ", "SEIZOU_OKURE_MIKOMI": "遅れ見込み", "SEIZOU_HAKKOU_OKURE": "着手遅れ",
                   "SEIZOU_RYOUHIN_NASHI": "良品なし"}
            for x in await seizou_shiji.ichiran(db, houjin_cd=r["houjin_cd"], joutai_kbn="OPEN", keikoku_nomi=True, limit=None):
                hin = f"{x['itm_cd']} {x['sub1']}" if x["sub1"] else x["itm_cd"]
                items.append(f"{x['seizou_shiji_no']}　{hin}　納期 {x['nouki_bi']}　"
                             + "・".join(dict.fromkeys(mei.get(e["code"], e["code"]) for e in x["keikoku"])))
        elif kbn in ("KIGEN_GIRE", "KIGEN_MAJIKA"):
            n = int(jouken.get("nissuu", 30)) if kbn == "KIGEN_MAJIKA" else None
            for x in await zaiko.kigen_ichiran(db, houjin_cd=r["houjin_cd"], nissuu=n):
                hin = f"{x['itm_cd']} {x['sub1']}" if x["sub1"] else x["itm_cd"]
                nokori = f"{-x['nokori_nissuu']}日超過" if x["nokori_nissuu"] < 0 else f"あと{x['nokori_nissuu']}日"
                items.append(f"{x['genpinhyo_no']}　{hin}　{x['kyoten_cd']}　期限 {x['shiyou_kigen_bi']}（{nokori}）")
        elif kbn == "SOUCHI_TEISHI":
            from . import souchi
            for x in await souchi.teishi_nagai(db, r["houjin_cd"], jouken.get("jikan", 2)):
                riyuu = label("TEISHI_RIYUU_KBN", x["teishi_riyuu_kbn"]) if x["teishi_riyuu_kbn"] else "理由なし"
                items.append(f"{x['kyoten_cd']} {x['souchi_cd']}　{x['souchi_mei'] or ''}　{riyuu}"
                             f"　{x['keika_fun'] // 60}時間{x['keika_fun'] % 60}分停止")
        elif kbn == "KANBAN_KIRE":
            from . import kanban
            for x in await kanban.ichiran(db, houjin_cd=r["houjin_cd"]):
                if x["zaiko_kire"]:
                    hin = f"{x['itm_cd']} {x['sub1']}" if x["sub1"] else x["itm_cd"]
                    items.append(f"{hin}　{x['kyoten_cd']}　仕掛 {x['shikakari_maisuu']}／枚数 {x['maisuu']}　"
                                 f"補充待ち {x['hojuu_machi']}")
        elif kbn == "INTEG_ERROR":
            for m in await db.query("SELECT message_id, saisou_kaisuu FROM T_RENKEI_SOUSHIN WHERE joutai_kbn = 'FAILED' "
                                    "AND houjin_id = $1 AND sakujo_flg = 0 ORDER BY message_id", [r["houjin_id"]]):
                items.append(f"{m['message_id']}　再送 {m['saisou_kaisuu']} 回")
        out.append({"alert_rule_cd": r["alert_rule_cd"], "taishou_kbn": kbn, "taishou_mei": label("M_ALERT_RULE.TAISHOU_KBN", kbn),
                    "tsuuchisaki": r["tsuuchisaki"], "houjin_cd": r["houjin_cd"], "kensuu": len(items), "items": items})
    return out
