"""設備：装置の稼働状態の変更と履歴（T_SOUCHI_JOUTAI_RIREKI）、装置の一覧・1台の履歴・期間の集計（DESIGN_NOTES 178〜）。

- 状態（稼働・停止・保全中・廃止）は装置状態履歴に追記で残す。状態を変えると今の行（終了日時が空）を閉じて新しい行を足し、
  M_SOUCHI.KADOU_JOUTAI_KBN（今の状態。着手・再開の検証に使う）を同じ値にする。書き換えるのはこのモジュールの `kirikae` だけ。
- 変える経路：設備の画面（joutai_henkou）、工程実績の中断（理由＝装置異常で、使っている装置を「故障」で止める）と再開（その中断で
  止めた停止のままなら稼働に戻す）。マスタ保守・取込は登録のときの最初の状態だけを決める（hajime）。
- 停止・保全中にすると、その装置を使って作業中（着手）の工程実績を中断にする（保留と同じ作り。理由は codes.TEISHI_TO_CHUUDAN）。
- 集計の時間は暦時間（直・シフト・稼働日のモデルは無い）。秒で足して、分は切り捨ての整数で返す。
判断は docs/DESIGN_NOTES.md 178〜。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from genpin.db.base import Database, insert, iso_utc, one, parse_ts, to_local, update, utcnow
from genpin.schema.codes import CHUUDAN_SOUCHI_IJOU, CODES, TEISHI_TO_CHUUDAN, label
from ._common import get_kyoten
from .errors import GyoumuError

# 他のサービスから使う内部部品（UI からは使わない。SERVICE_API.md に載せない）
_INTERNAL = ("kirikae", "hajime", "chuudan_teishi", "saikai_fukki", "teishi_nagai")

S_HENKOU = "SOUCHI.JOUTAI_HENKOU"
S_HAJIME = "SOUCHI.HAJIME"

TEISHI = ("STOP", "MAINT")          # 理由が要る状態（作業を止める状態は RUN 以外すべて）
JOUTAI = [c for c, _j, _e in CODES["KADOU_JOUTAI_KBN"]]
RIYUU = [c for c, _j, _e in CODES["TEISHI_RIYUU_KBN"]]
KOSHOU = "KOSHOU"                    # 工程実績の中断（装置異常）で止めるときの理由


# ---------------------------------------------------------------------------
# 内部の部品
# ---------------------------------------------------------------------------
def _sec(a, b) -> int:
    return max(0, int((parse_ts(b) - parse_ts(a)).total_seconds()))


def _fun(sec: int) -> int:
    return sec // 60


async def _souchi(db: Database, kyoten_cd: str, souchi_cd: str) -> dict:
    k = await get_kyoten(db, kyoten_cd)
    s = await one(db, "SELECT * FROM M_SOUCHI WHERE kyoten_id = $1 AND souchi_cd = $2 AND sakujo_flg = 0",
                  [k["kyoten_id"], souchi_cd])
    if not s:
        raise GyoumuError("SOUCHI_NASHI", souchi_cd=souchi_cd)
    return s


async def _genzai(db: Database, souchi_id: int) -> dict | None:
    return await one(db, "SELECT * FROM T_SOUCHI_JOUTAI_RIREKI WHERE souchi_id = $1 AND shuuryou_nichiji IS NULL "
                         "AND sakujo_flg = 0", [souchi_id])


async def kirikae(db: Database, user: str, shori: str, souchi: dict, tsugi: str, *, riyuu: str | None = None,
                  bikou: str | None = None, jisseki_id: int | None = None, now: datetime | None = None) -> int:
    """装置の状態を変える唯一の処理（内部用）：今の行を閉じ、新しい行を足し、M_SOUCHI の稼働状態を同じ値にする。
    検証（同じ状態・理由の要否）は呼ぶ側で済ませる。戻り値: 新しい行の ID"""
    now = now or utcnow()
    cur = await _genzai(db, souchi["souchi_id"])
    if cur:
        await update(db, "T_SOUCHI_JOUTAI_RIREKI", cur["souchi_joutai_rireki_id"], {"shuuryou_nichiji": now}, user, shori)
    rid = await insert(db, "T_SOUCHI_JOUTAI_RIREKI", {
        "houjin_id": souchi["houjin_id"], "souchi_id": souchi["souchi_id"], "kadou_joutai_kbn": tsugi, "kaishi_nichiji": now,
        "teishi_riyuu_kbn": riyuu if tsugi in TEISHI else None, "koutei_jisseki_id": jisseki_id, "bikou": bikou}, user, shori)
    if souchi["kadou_joutai_kbn"] != tsugi:
        await update(db, "M_SOUCHI", souchi["souchi_id"], {"kadou_joutai_kbn": tsugi}, user, shori)
    souchi["kadou_joutai_kbn"] = tsugi
    return rid


async def hajime(db: Database, user: str, shori: str, souchi_id: int, now: datetime | None = None) -> int | None:
    """登録した装置に最初の行（今の稼働状態・理由なし）を作る（内部用。マスタ保守の登録・取込、サンプル、移行）。
    今の行があれば何もしない。戻り値: 作った行の ID（作らなければ None）"""
    s = await one(db, "SELECT * FROM M_SOUCHI WHERE souchi_id = $1", [souchi_id])
    if not s or await _genzai(db, souchi_id):
        return None
    return await insert(db, "T_SOUCHI_JOUTAI_RIREKI", {
        "houjin_id": s["houjin_id"], "souchi_id": souchi_id, "kadou_joutai_kbn": s["kadou_joutai_kbn"],
        "kaishi_nichiji": now or utcnow()}, user, shori or S_HAJIME)


async def _sagyou_chuudan(db: Database, user: str, shori: str, souchi_id: int, chuudan_riyuu: str, now: datetime) -> list[str]:
    """装置を使って作業中（着手）の工程実績を中断にする（区間を理由つきで閉じる）。戻り値: 中断にした工程実績番号"""
    from .koutei_jisseki import _close_kukan
    rows = await db.query("""SELECT j.koutei_jisseki_id, j.koutei_jisseki_no FROM T_KOUTEI_JISSEKI j
                               JOIN T_KOUTEI_JISSEKI_SOUCHI x ON x.koutei_jisseki_id = j.koutei_jisseki_id AND x.sakujo_flg = 0
                              WHERE x.souchi_id = $1 AND j.joutai_kbn = 'STARTED' AND j.sakujo_flg = 0
                              ORDER BY j.koutei_jisseki_id""", [souchi_id])
    for r in rows:
        await _close_kukan(db, user, shori, r["koutei_jisseki_id"], now, chuudan_riyuu)
        await update(db, "T_KOUTEI_JISSEKI", r["koutei_jisseki_id"], {"joutai_kbn": "PAUSED"}, user, shori)
    return [r["koutei_jisseki_no"] for r in rows]


# ---------------------------------------------------------------------------
# 状態の変更
# ---------------------------------------------------------------------------
async def joutai_henkou(db: Database, user: str, kyoten_cd: str, souchi_cd: str, joutai_kbn: str,
                        riyuu_kbn: str | None = None, bikou: str | None = None) -> dict:
    """装置の稼働状態を変える（設備の画面）。今の行を閉じて新しい行を足す。

    引数: joutai_kbn＝RUN/STOP/MAINT/RETIRED、riyuu_kbn＝停止理由（停止・保全中のとき必須。codes.TEISHI_RIYUU_KBN）、bikou＝任意
    停止・保全中・廃止にすると、その装置を使って作業中（着手）の工程実績を中断にする（中断理由は停止理由から
    codes.TEISHI_TO_CHUUDAN、廃止は「その他」。再開は装置を稼働に戻してから）。中断中の工程実績はそのまま。
    戻り値: {'souchi': souchi_ichiran の1行, 'chuudan': [中断にした工程実績番号]}
    例外: SOUCHI_NASHI、SOUCHI_JOUTAI_FUSEI、SOUCHI_RIYUU_HITSUYOU、SOUCHI_JOUTAI_ONAJI（今と同じ状態）
    """
    if joutai_kbn not in JOUTAI:
        raise GyoumuError("SOUCHI_JOUTAI_FUSEI", joutai=joutai_kbn)
    if joutai_kbn in TEISHI:
        if not riyuu_kbn or riyuu_kbn not in RIYUU:
            raise GyoumuError("SOUCHI_RIYUU_HITSUYOU", joutai=label("KADOU_JOUTAI_KBN", joutai_kbn))
    else:
        riyuu_kbn = None
    bikou = (bikou or "").strip() or None
    async with db.transaction():
        s = await _souchi(db, kyoten_cd, souchi_cd)
        if s["kadou_joutai_kbn"] == joutai_kbn:
            raise GyoumuError("SOUCHI_JOUTAI_ONAJI", souchi_cd=souchi_cd, joutai=label("KADOU_JOUTAI_KBN", joutai_kbn))
        now = utcnow()
        await kirikae(db, user, S_HENKOU, s, joutai_kbn, riyuu=riyuu_kbn, bikou=bikou, now=now)
        chuudan: list[str] = []
        if joutai_kbn != "RUN":
            chuudan = await _sagyou_chuudan(db, user, S_HENKOU, s["souchi_id"],
                                            TEISHI_TO_CHUUDAN.get(riyuu_kbn or "", "SONOTA"), now)
        row = (await souchi_ichiran(db, kyoten_cd=kyoten_cd, souchi_cd=souchi_cd))[0]
    return {"souchi": row, "chuudan": chuudan}


async def chuudan_teishi(db: Database, user: str, shori: str, jisseki_id: int, chuudan_riyuu: str,
                         now: datetime | None = None) -> list[str]:
    """工程実績の中断のつながり（内部用。koutei_jisseki.chuudan が中断にした後で呼ぶ）。理由が装置異常なら、その工程実績が使う
    装置のうち稼働のものを「故障」で止め、履歴に工程実績を結ぶ。同じ装置で作業中のほかの工程実績も中断にする。
    すでに停止・保全中の装置は変えない。戻り値: 止めた装置コード"""
    if chuudan_riyuu != CHUUDAN_SOUCHI_IJOU:
        return []
    now = now or utcnow()
    out = []
    for s in await db.query("""SELECT s.* FROM T_KOUTEI_JISSEKI_SOUCHI x JOIN M_SOUCHI s ON s.souchi_id = x.souchi_id
                                WHERE x.koutei_jisseki_id = $1 AND x.sakujo_flg = 0 ORDER BY s.souchi_cd""", [jisseki_id]):
        if s["kadou_joutai_kbn"] != "RUN":
            continue
        await kirikae(db, user, shori, s, "STOP", riyuu=KOSHOU, jisseki_id=jisseki_id, now=now)
        await _sagyou_chuudan(db, user, shori, s["souchi_id"], CHUUDAN_SOUCHI_IJOU, now)
        out.append(s["souchi_cd"])
    return out


async def saikai_fukki(db: Database, user: str, shori: str, jisseki_id: int, now: datetime | None = None) -> list[str]:
    """工程実績の再開のつながり（内部用。koutei_jisseki.saikai が区間を始める前に呼ぶ）。工程実績が使う装置がすべて稼働か、
    この工程実績の中断で止めた停止のまま（今の行が停止でこの工程実績を持つ）なら、後者を稼働に戻す（行に工程実績を結ぶ）。
    ほかの状態（別の停止・保全中・廃止）が1つでもあれば何も変えずに SOUCHI_KADOU_FUKA。戻り値: 稼働に戻した装置コード"""
    now = now or utcnow()
    modosu = []
    for s in await db.query("""SELECT s.* FROM T_KOUTEI_JISSEKI_SOUCHI x JOIN M_SOUCHI s ON s.souchi_id = x.souchi_id
                                WHERE x.koutei_jisseki_id = $1 AND x.sakujo_flg = 0 ORDER BY s.souchi_cd""", [jisseki_id]):
        if s["kadou_joutai_kbn"] == "RUN":
            continue
        cur = await _genzai(db, s["souchi_id"])
        if s["kadou_joutai_kbn"] == "STOP" and cur and cur["koutei_jisseki_id"] == jisseki_id:
            modosu.append(s)
            continue
        raise GyoumuError("SOUCHI_KADOU_FUKA", souchi_cd=s["souchi_cd"],
                          kadou_joutai=label("KADOU_JOUTAI_KBN", s["kadou_joutai_kbn"]))
    for s in modosu:
        await kirikae(db, user, shori, s, "RUN", jisseki_id=jisseki_id, now=now)
    return [s["souchi_cd"] for s in modosu]


# ---------------------------------------------------------------------------
# 照会
# ---------------------------------------------------------------------------
async def souchi_ichiran(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None,
                         souchi_cd: str | None = None) -> list[dict]:
    """装置の一覧（拠点・装置コードの順）。今の状態と、その状態になってからの経過、今の理由、使用中の工程実績。

    引数: houjin_cd・kyoten_cd で絞る（souchi_cd は kyoten_cd と一緒に1台）
    戻り値: [{'souchi_id','souchi_cd','souchi_mei','kyoten_cd','kyoten_mei','timezone','sagyouku_cd','sagyouku_mei','souchi_katashiki_cd',
              'souchi_katashiki_mei','kadou_joutai_kbn','kaishi_nichiji'（今の状態になった日時。履歴が無ければ None）,
              'keika_fun'（int）,'teishi_riyuu_kbn','bikou','teishi_koutei_jisseki_no'（中断で止めた工程実績）,
              'shiyou_chuu': [{'koutei_jisseki_no','genpinhyo_no','joutai_kbn'（STARTED/PAUSED）}]}]
    """
    cond, params = [], []
    for col, v in (("h.houjin_cd", houjin_cd), ("k.kyoten_cd", kyoten_cd), ("s.souchi_cd", souchi_cd)):
        if v:
            params.append(v)
            cond.append(f"{col} = ${len(params)}")
    where = "".join(" AND " + c for c in cond)
    rows = await db.query(f"""SELECT s.souchi_id, s.souchi_cd, s.souchi_mei, s.kadou_joutai_kbn, k.kyoten_cd, k.kyoten_mei, k.timezone,
                                     a.sagyouku_cd, a.sagyouku_mei, t.souchi_katashiki_cd, t.souchi_katashiki_mei,
                                     r.kaishi_nichiji, r.teishi_riyuu_kbn, r.bikou, j.koutei_jisseki_no AS teishi_koutei_jisseki_no
                                FROM M_SOUCHI s JOIN M_KYOTEN k ON k.kyoten_id = s.kyoten_id
                                JOIN M_HOUJIN h ON h.houjin_id = s.houjin_id
                                LEFT JOIN M_SAGYOUKU a ON a.sagyouku_id = s.sagyouku_id
                                LEFT JOIN M_SOUCHI_KATASHIKI t ON t.souchi_katashiki_id = s.souchi_katashiki_id
                                LEFT JOIN T_SOUCHI_JOUTAI_RIREKI r ON r.souchi_id = s.souchi_id AND r.shuuryou_nichiji IS NULL
                                                                  AND r.sakujo_flg = 0
                                LEFT JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = r.koutei_jisseki_id
                               WHERE s.sakujo_flg = 0{where}
                               ORDER BY k.kyoten_cd, s.souchi_cd""", params)
    ids = [r["souchi_id"] for r in rows]
    chuu: dict[int, list] = {i: [] for i in ids}
    if ids:
        for x in await db.query("""SELECT x.souchi_id, j.koutei_jisseki_no, j.joutai_kbn, l.genpinhyo_no
                                     FROM T_KOUTEI_JISSEKI_SOUCHI x
                                     JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = x.koutei_jisseki_id
                                     JOIN T_LOT l ON l.lot_id = j.lot_id
                                    WHERE x.souchi_id = ANY($1::bigint[]) AND x.sakujo_flg = 0 AND j.sakujo_flg = 0
                                      AND j.joutai_kbn IN ('STARTED','PAUSED') ORDER BY j.koutei_jisseki_no""",
                                 ["{" + ",".join(str(int(i)) for i in ids) + "}"]):
            chuu[x["souchi_id"]].append({"koutei_jisseki_no": x["koutei_jisseki_no"], "genpinhyo_no": x["genpinhyo_no"],
                                         "joutai_kbn": x["joutai_kbn"]})
    now = utcnow()
    for r in rows:
        r["keika_fun"] = _fun(_sec(r["kaishi_nichiji"], now)) if r["kaishi_nichiji"] else 0
        r["shiyou_chuu"] = chuu[r["souchi_id"]]
    return rows


async def souchi_rireki(db: Database, kyoten_cd: str, souchi_cd: str, limit: int = 100) -> dict:
    """装置1台の状態の履歴（新しい順）。

    戻り値: {'souchi': souchi_ichiran の1行,
             'rireki': [{'kadou_joutai_kbn','kaishi_nichiji','shuuryou_nichiji'（今の行は None）,'jikan_fun'（今の行は今まで。int）,
                         'teishi_riyuu_kbn','bikou','koutei_jisseki_no','genpinhyo_no'（工程実績の中断・再開のとき）,'tourokusha'}]}
    例外: SOUCHI_NASHI
    """
    s = await _souchi(db, kyoten_cd, souchi_cd)
    rows = await db.query(f"""SELECT r.kadou_joutai_kbn, r.kaishi_nichiji, r.shuuryou_nichiji, r.teishi_riyuu_kbn, r.bikou,
                                     r.tourokusha, j.koutei_jisseki_no, l.genpinhyo_no
                                FROM T_SOUCHI_JOUTAI_RIREKI r
                                LEFT JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = r.koutei_jisseki_id
                                LEFT JOIN T_LOT l ON l.lot_id = j.lot_id
                               WHERE r.souchi_id = $1 AND r.sakujo_flg = 0
                               ORDER BY r.kaishi_nichiji DESC, r.souchi_joutai_rireki_id DESC LIMIT {int(limit)}""",
                          [s["souchi_id"]])
    now = utcnow()
    for r in rows:
        r["jikan_fun"] = _fun(_sec(r["kaishi_nichiji"], r["shuuryou_nichiji"] or now))
    return {"souchi": (await souchi_ichiran(db, kyoten_cd=kyoten_cd, souchi_cd=souchi_cd))[0], "rireki": rows}


def _kikan(kaishi, shuuryou, now: datetime) -> tuple[datetime, datetime]:
    a = parse_ts(kaishi) if kaishi is not None else None
    b = parse_ts(shuuryou) if shuuryou is not None else now
    if a is None or b is None:
        raise GyoumuError("SOUCHI_KIKAN_FUSEI")
    b = min(b, now)
    if a >= b:
        raise GyoumuError("SOUCHI_KIKAN_FUSEI")
    return a, b


KIKAN = [("KYOU", "今日"), ("7D", "7日"), ("30D", "30日")]


def kikan_kaishi(kikan: str, timezone: str | None = None) -> str:
    """集計の期間の始まり（UTC の ISO）。KYOU＝拠点のタイムゾーンの今日の0時、7D・30D＝今から7日・30日前。
    例外: SOUCHI_KIKAN_FUSEI（知らない期間）"""
    now = utcnow()
    if kikan == "KYOU":
        loc = to_local(now, timezone)
        return iso_utc(loc.replace(hour=0, minute=0, second=0, microsecond=0))
    if kikan in ("7D", "30D"):
        return iso_utc(now - timedelta(days=int(kikan[:-1])))
    raise GyoumuError("SOUCHI_KIKAN_FUSEI")


async def shuukei(db: Database, *, kaishi, shuuryou=None, houjin_cd: str | None = None, kyoten_cd: str | None = None,
                  souchi_cd: str | None = None) -> dict:
    """期間（kaishi 以上 shuuryou 未満。shuuryou 省略・未来は今まで）の装置ごとの集計。時間は暦時間で、分は切り捨ての整数。

      teishi_fun・hozen_fun＝期間に重なる停止・保全中の時間／teishi_kaisuu・hozen_kaisuu＝期間に始まった停止・保全中の行の数／
      heikin_fukkyuu_fun＝期間に始まって稼働などに戻った停止の、1回あたりの長さの平均（期間の外にはみ出た分も含む。無ければ None）／
      riyuu＝停止・保全中の理由別 [{'joutai_kbn','teishi_riyuu_kbn'（最初の行・移行の行は None）,'fun','kaisuu'}]（時間の長い順）／
      jissagyou_fun＝その装置を使った工程実績（取消を除く）の作業区間の合計（期間で切る。作業中の区間は今まで）／
      kiroku_fun＝記録のある暦時間（期間のうち、装置の最初の履歴より後で、廃止の間を除く）／
      koyomi_hiteishi_ritsu＝暦時間で止まっていなかった割合（%）＝ 1 −（停止＋保全中）÷ 記録のある暦時間。直・シフトを持たないので
      稼働率（OEE など）ではない（DESIGN_NOTES 181）。記録のある時間が無ければ None。
    戻り値: {'kaishi','shuuryou'（ISO。今で切ったもの）,'kikan_fun',
             'souchi': [souchi_ichiran の列のうち souchi_cd・souchi_mei・kyoten_cd・sagyouku_cd・kadou_joutai_kbn ＋ 上の項目]}
    例外: SOUCHI_KIKAN_FUSEI（開始が終了以後・開始が無い）
    """
    now = utcnow()
    a, b = _kikan(kaishi, shuuryou, now)
    devs = await souchi_ichiran(db, houjin_cd=houjin_cd, kyoten_cd=kyoten_cd, souchi_cd=souchi_cd)
    ids = "{" + ",".join(str(int(d["souchi_id"])) for d in devs) + "}"
    rireki: dict[int, list] = {d["souchi_id"]: [] for d in devs}
    first: dict[int, datetime] = {}
    jis: dict[int, int] = {d["souchi_id"]: 0 for d in devs}
    if devs:
        for r in await db.query("""SELECT souchi_id, min(kaishi_nichiji) AS m FROM T_SOUCHI_JOUTAI_RIREKI
                                    WHERE souchi_id = ANY($1::bigint[]) AND sakujo_flg = 0 GROUP BY souchi_id""", [ids]):
            first[r["souchi_id"]] = parse_ts(r["m"])
        for r in await db.query("""SELECT souchi_id, kadou_joutai_kbn, kaishi_nichiji, shuuryou_nichiji, teishi_riyuu_kbn
                                     FROM T_SOUCHI_JOUTAI_RIREKI
                                    WHERE souchi_id = ANY($1::bigint[]) AND sakujo_flg = 0 AND kaishi_nichiji < $3::timestamptz
                                      AND (shuuryou_nichiji IS NULL OR shuuryou_nichiji > $2::timestamptz)
                                    ORDER BY souchi_id, kaishi_nichiji""", [ids, a, b]):
            rireki[r["souchi_id"]].append(r)
        for k in await db.query("""SELECT x.souchi_id, k.kaishi_nichiji, k.shuuryou_nichiji
                                     FROM T_KOUTEI_JISSEKI_SOUCHI x
                                     JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = x.koutei_jisseki_id
                                     JOIN T_KOUTEI_JISSEKI_KUKAN k ON k.koutei_jisseki_id = j.koutei_jisseki_id AND k.sakujo_flg = 0
                                    WHERE x.souchi_id = ANY($1::bigint[]) AND x.sakujo_flg = 0 AND j.sakujo_flg = 0
                                      AND j.joutai_kbn <> 'CANCELLED' AND k.kaishi_nichiji < $3::timestamptz
                                      AND (k.shuuryou_nichiji IS NULL OR k.shuuryou_nichiji > $2::timestamptz)""",
                                [ids, a, b]):
            s0, s1 = max(parse_ts(k["kaishi_nichiji"]), a), min(parse_ts(k["shuuryou_nichiji"]) if k["shuuryou_nichiji"] else now, b)
            jis[k["souchi_id"]] += _sec(s0, s1)
    out = []
    for d in devs:
        sid = d["souchi_id"]
        sec = {"STOP": 0, "MAINT": 0, "RETIRED": 0}
        kai = {"STOP": 0, "MAINT": 0}
        fukkyuu: list[int] = []
        riyuu: dict[tuple, dict] = {}
        for r in rireki[sid]:
            st = r["kadou_joutai_kbn"]
            r0, r1 = parse_ts(r["kaishi_nichiji"]), parse_ts(r["shuuryou_nichiji"]) if r["shuuryou_nichiji"] else now
            clip = _sec(max(r0, a), min(r1, b))
            if st in sec:
                sec[st] += clip
            if st not in TEISHI:
                continue
            hajimatta = a <= r0 < b
            if hajimatta:
                kai[st] += 1
                if st == "STOP" and r["shuuryou_nichiji"]:
                    fukkyuu.append(_sec(r0, r1))
            g = riyuu.setdefault((st, r["teishi_riyuu_kbn"]), {"joutai_kbn": st, "teishi_riyuu_kbn": r["teishi_riyuu_kbn"],
                                                              "sec": 0, "kaisuu": 0})
            g["sec"] += clip
            g["kaisuu"] += 1 if hajimatta else 0
        f0 = first.get(sid)
        kiroku = _sec(max(a, f0), b) - sec["RETIRED"] if f0 and f0 < b else 0
        tomari = sec["STOP"] + sec["MAINT"]
        ritsu = None
        if kiroku > 0:
            ritsu = ((Decimal(1) - Decimal(tomari) / Decimal(kiroku)) * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)
        out.append({k: d[k] for k in ("souchi_cd", "souchi_mei", "kyoten_cd", "sagyouku_cd", "kadou_joutai_kbn")} | {
            "teishi_fun": _fun(sec["STOP"]), "hozen_fun": _fun(sec["MAINT"]),
            "teishi_kaisuu": kai["STOP"], "hozen_kaisuu": kai["MAINT"],
            "heikin_fukkyuu_fun": _fun(sum(fukkyuu) // len(fukkyuu)) if fukkyuu else None,
            "riyuu": [{"joutai_kbn": g["joutai_kbn"], "teishi_riyuu_kbn": g["teishi_riyuu_kbn"], "fun": _fun(g["sec"]),
                       "kaisuu": g["kaisuu"]} for g in sorted(riyuu.values(), key=lambda g: (-g["sec"], g["joutai_kbn"]))],
            "jissagyou_fun": _fun(jis[sid]), "kiroku_fun": _fun(max(kiroku, 0)), "koyomi_hiteishi_ritsu": ritsu})
    return {"kaishi": iso_utc(a), "shuuryou": iso_utc(b), "kikan_fun": _fun(_sec(a, b)), "souchi": out}


async def teishi_nagai(db: Database, houjin_cd: str, jikan) -> list[dict]:
    """停止（STOP）が jikan 時間を超えて続いている装置（内部用。アラート SOUCHI_TEISHI）。古い停止から。
    戻り値: [{'souchi_cd','souchi_mei','kyoten_cd','kaishi_nichiji','keika_fun','teishi_riyuu_kbn','bikou'}]"""
    now = utcnow()
    made = now - timedelta(hours=float(jikan))
    rows = [r for r in await souchi_ichiran(db, houjin_cd=houjin_cd)
            if r["kadou_joutai_kbn"] == "STOP" and r["kaishi_nichiji"] and parse_ts(r["kaishi_nichiji"]) < made]
    rows.sort(key=lambda r: parse_ts(r["kaishi_nichiji"]))
    return [{k: r[k] for k in ("souchi_cd", "souchi_mei", "kyoten_cd", "kaishi_nichiji", "keika_fun", "teishi_riyuu_kbn", "bikou")}
            for r in rows]
