"""原価：仕入単価・賃率（指定日に有効な値の引き当て）、受入単価の初期値と後からの訂正、締めの判定。

- 仕入単価（M_SHIIRE_TANKA）＝取引先×品目×単位×有効開始日 → 単位あたりの単価。賃率（M_CHINRITSU）＝拠点×作業区×有効開始日
  → 1時間あたりの金額。どちらも法人の機能通貨。指定日（拠点の暦日）以前で有効開始日が最も新しい行を使う。
- マスタの一覧・登録・変更・論理削除はマスタ保守（services/hoshu.py の表「原価」）で行う。
- 受入単価（T_UKEIRE.UKEIRE_TANKA）は受入のとき（idou.ukeire）に入れる。省略時は仕入単価マスタの値、それも無ければ NULL。
- 締めた月（T_GETSUJI_SHIME）に入った受入の単価は直せない。締めの表が空なら常に直せる。
- 仕入単価・賃率のマスタは、有効開始日がその法人の最後に締めた月の末日以前になる登録・変更・削除を止める
  （tanka_master_kakunin。マスタ保守の保存・削除・一括取込が呼ぶ）。
判断は docs/DESIGN_NOTES.md 97〜101・148。
"""
from __future__ import annotations

import calendar
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from genpin.db.base import D, Database, one, to_local, update, utcnow
from ._common import get_kyoten
from .errors import GyoumuError

S_UKEIRE_TANKA = "GENKA.UKEIRE_TANKA"

# 通貨 → 金額の小数の桁（受払の1行ごとにこの桁で ROUND_HALF_UP。DESIGN_NOTES 110）。表に無い通貨は KETA_KITEI 桁
TSUUKA_KETA = {"JPY": 0, "KRW": 0, "VND": 0, "IDR": 0}
KETA_KITEI = 2
# 平均単価の桁（NUMERIC(18,6)。計算に使う単価もこの桁に丸める）
TANKA_KETA = 6


def tsuuka_keta(tsuuka_cd: str | None) -> int:
    """通貨の金額の桁（JPY 0、THB・USD など 2）。"""
    return TSUUKA_KETA.get((tsuuka_cd or "").upper(), KETA_KITEI)


def kingaku_marume(x, keta: int) -> Decimal:
    """金額を通貨の桁で四捨五入する（ROUND_HALF_UP。負の数は絶対値で丸める）。"""
    return D(x).quantize(Decimal(1).scaleb(-keta), rounding=ROUND_HALF_UP)


def tanka_marume(x) -> Decimal:
    """平均単価を小数6桁で四捨五入する（ROUND_HALF_UP）。"""
    return D(x).quantize(Decimal(1).scaleb(-TANKA_KETA), rounding=ROUND_HALF_UP)


def _hizuke(v: date | datetime | str | None, tz: str | None) -> str:
    """指定日を 'YYYY-MM-DD' に（日時は拠点のタイムゾーンの暦日。None は今日）。"""
    if v is None:
        v = utcnow()
    if isinstance(v, datetime):
        return to_local(v, tz).date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v)[:10]


def tanka_ni(v) -> Decimal | None:
    """画面・引数の単価を Decimal にする（空・None は None）。負・数でないものは TANKA_FUSEI。"""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        d = D(v.replace(",", "").strip() if isinstance(v, str) else v)
    except (InvalidOperation, ValueError) as ex:
        raise GyoumuError("TANKA_FUSEI", tanka=v) from ex
    if not d.is_finite() or d < 0:
        raise GyoumuError("TANKA_FUSEI", tanka=v)
    return d


# ---------------------------------------------------------------------------
# 指定日に有効な仕入単価・賃率
# ---------------------------------------------------------------------------
async def shiire_tanka(db: Database, *, torihikisaki_id: int, hinmoku_id: int, tani: str,
                       hizuke: date | datetime | str | None = None, tz: str | None = None) -> dict | None:
    """指定日に有効な仕入単価（取引先×品目×単位）。

    同じ単位の行を優先する。無ければ品目単位換算（M_HINMOKU_TANI_KANSAN。基準単位は係数1）で直せる別の単位の行から
    換算する（単価 × 求める単位の係数 ÷ 行の単位の係数）。どちらも有効開始日 ≤ 指定日で最も新しい行。
    引数: hizuke＝日付（'YYYY-MM-DD'・date）か日時（tz のタイムゾーンの暦日にする）。省略時は今日
    戻り値: {'tanka': Decimal（求める単位あたり）,'tani','moto_tani'（行の単位）,'kansan': bool,'tekiyou_kaishi_bi',
             'shiire_tanka_id'} か None（無い）
    """
    hi = _hizuke(hizuke, tz)
    rows = await db.query("""SELECT shiire_tanka_id, tani, tekiyou_kaishi_bi, tanka FROM M_SHIIRE_TANKA
                              WHERE torihikisaki_id = $1 AND hinmoku_id = $2 AND tekiyou_kaishi_bi <= $3::date
                                AND sakujo_flg = 0
                              ORDER BY tekiyou_kaishi_bi DESC, shiire_tanka_id DESC""", [torihikisaki_id, hinmoku_id, hi])
    if not rows:
        return None
    same = next((r for r in rows if r["tani"] == tani), None)
    if same:
        return {"tanka": D(same["tanka"]), "tani": tani, "moto_tani": tani, "kansan": False,
                "tekiyou_kaishi_bi": same["tekiyou_kaishi_bi"], "shiire_tanka_id": same["shiire_tanka_id"]}
    item = await one(db, "SELECT kijun_tani FROM M_HINMOKU WHERE hinmoku_id = $1", [hinmoku_id])
    keisuu = {r["tani"]: D(r["kansan_keisuu"]) for r in await db.query(
        "SELECT tani, kansan_keisuu FROM M_HINMOKU_TANI_KANSAN WHERE hinmoku_id = $1 AND sakujo_flg = 0", [hinmoku_id])}
    if item:
        keisuu[item["kijun_tani"]] = Decimal(1)
    if tani not in keisuu:
        return None
    for r in rows:   # 有効開始日の新しい順
        if r["tani"] in keisuu and keisuu[r["tani"]] > 0:
            return {"tanka": D(r["tanka"]) * keisuu[tani] / keisuu[r["tani"]], "tani": tani, "moto_tani": r["tani"],
                    "kansan": True, "tekiyou_kaishi_bi": r["tekiyou_kaishi_bi"], "shiire_tanka_id": r["shiire_tanka_id"]}
    return None


async def chinritsu(db: Database, *, sagyouku_id: int, kyoten_id: int | None = None,
                    hizuke: date | datetime | str | None = None, tz: str | None = None) -> dict | None:
    """指定日に有効な賃率（拠点×作業区。1時間あたり）。kyoten_id 省略時は作業区の拠点。

    戻り値: {'chinritsu': Decimal（1時間あたり）,'tekiyou_kaishi_bi','chinritsu_id'} か None（無い）
    """
    if kyoten_id is None:
        ku = await one(db, "SELECT kyoten_id FROM M_SAGYOUKU WHERE sagyouku_id = $1", [sagyouku_id])
        if not ku:
            return None
        kyoten_id = ku["kyoten_id"]
    r = await one(db, """SELECT chinritsu_id, tekiyou_kaishi_bi, chinritsu FROM M_CHINRITSU
                          WHERE kyoten_id = $1 AND sagyouku_id = $2 AND tekiyou_kaishi_bi <= $3::date AND sakujo_flg = 0
                          ORDER BY tekiyou_kaishi_bi DESC, chinritsu_id DESC LIMIT 1""",
                  [kyoten_id, sagyouku_id, _hizuke(hizuke, tz)])
    if not r:
        return None
    return {"chinritsu": D(r["chinritsu"]), "tekiyou_kaishi_bi": r["tekiyou_kaishi_bi"], "chinritsu_id": r["chinritsu_id"]}


def kakouhi(kousuu_fun, chinritsu_jikan) -> Decimal:
    """加工費（丸める前）＝工数（分）÷ 60 × 賃率（1時間あたり）。"""
    return D(kousuu_fun) * D(chinritsu_jikan) / Decimal(60)


# ---------------------------------------------------------------------------
# 受入単価
# ---------------------------------------------------------------------------
async def _ukeire_torihikisaki(db: Database, houjin_id: int, shukka_meisai_id: int) -> int | None:
    """出荷明細から受入の取引先（法人間＝相手法人の取引先、有償支給の戻り＝出荷先の取引先）。idou.ukeire と同じ決め方。"""
    s = await one(db, """SELECT s.houjin_id, s.shukkasaki_kbn, s.torihikisaki_id FROM T_SHUKKA_MEISAI m
                           JOIN T_SHUKKA s ON s.shukka_id = m.shukka_id WHERE m.shukka_meisai_id = $1""", [shukka_meisai_id])
    if not s:
        return None
    if s["shukkasaki_kbn"] == "GROUP":
        t = await one(db, "SELECT torihikisaki_id FROM M_TORIHIKISAKI WHERE houjin_id = $1 AND aite_houjin_id = $2 "
                          "AND sakujo_flg = 0 LIMIT 1", [houjin_id, s["houjin_id"]])
        return t["torihikisaki_id"] if t else None
    return s["torihikisaki_id"]


async def shokichi_by_id(db: Database, *, torihikisaki_id: int | None, hinmoku_id: int, tani: str,
                         hizuke: date | datetime | str | None = None, tz: str | None = None) -> Decimal | None:
    """受入単価の初期値（仕入単価マスタ。取引先が無い・単価が無いときは None）。idou.ukeire が使う。"""
    if not torihikisaki_id:
        return None
    r = await shiire_tanka(db, torihikisaki_id=torihikisaki_id, hinmoku_id=hinmoku_id, tani=tani, hizuke=hizuke, tz=tz)
    return r["tanka"] if r else None


async def ukeire_tanka_shokichi(db: Database, *, kyoten_cd: str, hinmoku_id: int, torihikisaki_cd: str | None = None,
                                shukka_meisai_id: int | None = None, hizuke: date | datetime | str | None = None) -> dict:
    """受入画面の単価の初期値（受入法人の仕入単価マスタ。受入の単位＝品目の基準単位）。

    引数: 取引先は torihikisaki_cd（仕入先）か shukka_meisai_id（法人間＝相手法人の取引先、有償支給＝出荷先の取引先）。
          hizuke 省略時は拠点の今日
    戻り値: {'tanka': Decimal|None,'tani','tsuuka_cd'（法人の機能通貨）,'torihikisaki_id'}
    """
    k = await get_kyoten(db, kyoten_cd)
    item = await one(db, "SELECT kijun_tani FROM M_HINMOKU WHERE hinmoku_id = $1", [hinmoku_id])
    h = await one(db, "SELECT kinou_tsuuka_cd FROM M_HOUJIN WHERE houjin_id = $1", [k["houjin_id"]])
    tori = None
    if torihikisaki_cd:
        t = await one(db, "SELECT torihikisaki_id FROM M_TORIHIKISAKI WHERE houjin_id = $1 AND torihikisaki_cd = $2 "
                          "AND sakujo_flg = 0", [k["houjin_id"], torihikisaki_cd])
        tori = t["torihikisaki_id"] if t else None
    elif shukka_meisai_id:
        tori = await _ukeire_torihikisaki(db, k["houjin_id"], shukka_meisai_id)
    tani = item["kijun_tani"] if item else ""
    tanka = await shokichi_by_id(db, torihikisaki_id=tori, hinmoku_id=hinmoku_id, tani=tani, hizuke=hizuke,
                                 tz=k["timezone"]) if item else None
    return {"tanka": tanka, "tani": tani, "tsuuka_cd": h["kinou_tsuuka_cd"] if h else None, "torihikisaki_id": tori}


def nengetsu(dt: datetime | str, tz: str | None) -> str:
    """日時の拠点の暦月（'YYYY-MM'）。"""
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt)
    return to_local(dt, tz).strftime("%Y-%m")


async def shime_zumi(db: Database, houjin_id: int, hassei_nengetsu: str, touroku_nichiji: datetime | str) -> dict | None:
    """その取引がもう月次締めに入ったか。入っていればその締め（{'shime_nengetsu','shime_nichiji'}）、まだなら None。

    取引は属する月（hassei_nengetsu。拠点の暦月）の締めに入る。ただしその月の締め日時より後に登録された取引は、
    次の締めていない月に入る（DESIGN_NOTES 100）。古い月から順に締めるので、「属する月以降の締めで、締め日時が登録日時
    以後のもの」があれば、そのどれか（最も古いもの）に入っている。締めの表が空なら常に None。
    """
    return await one(db, """SELECT shime_nengetsu, shime_nichiji FROM T_GETSUJI_SHIME
                             WHERE houjin_id = $1 AND shime_nengetsu >= $2 AND shime_nichiji >= $3::timestamptz
                               AND sakujo_flg = 0 ORDER BY shime_nengetsu LIMIT 1""", [houjin_id, hassei_nengetsu, touroku_nichiji])


async def ukeire_joho(db: Database, ukeire_no: str) -> dict:
    """受入1件の単価の訂正に要る内容（受払表の警告「単価なし」から訂正のダイアログを開くとき）。

    戻り値: {'ukeire_no','ukeiremoto_kbn','ukeire_nichiji','houjin_cd','kyoten_cd','torihikisaki_mei','genpinhyo_no',
             'itm_cd','sub1','hinmoku_mei','suuryou','tani','ukeire_tanka': Decimal|None,'tsuuka_cd'（受入法人の機能通貨）,
             'shime_nengetsu'（入っている月次締めの月。まだなら None）}
    例外: MASTER_NASHI（受入が無い）
    """
    u = await one(db, """SELECT u.ukeire_no, u.ukeiremoto_kbn, u.ukeire_nichiji, u.touroku_nichiji, u.houjin_id,
                                h.houjin_cd, h.kinou_tsuuka_cd AS tsuuka_cd, k.kyoten_cd, k.timezone, t.torihikisaki_mei,
                                l.genpinhyo_no, i.itm_cd, i.sub1, i.hinmoku_mei, u.suuryou, l.tani, u.ukeire_tanka
                           FROM T_UKEIRE u JOIN M_HOUJIN h ON h.houjin_id = u.houjin_id
                           JOIN M_KYOTEN k ON k.kyoten_id = u.kyoten_id
                           JOIN T_LOT l ON l.lot_id = u.lot_id JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                           LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = u.torihikisaki_id
                          WHERE u.ukeire_no = $1 AND u.sakujo_flg = 0""", [ukeire_no])
    if not u:
        raise GyoumuError("MASTER_NASHI", taishou="受入", cd=ukeire_no)
    s = await shime_zumi(db, u["houjin_id"], nengetsu(u["ukeire_nichiji"] or u["touroku_nichiji"], u["timezone"]),
                         u["touroku_nichiji"])
    out = {k: v for k, v in u.items() if k not in ("houjin_id", "timezone", "touroku_nichiji")}
    out["shime_nengetsu"] = s["shime_nengetsu"] if s else None
    return out


async def ukeire_tanka_shuusei(db: Database, user: str, ukeire_no: str, tanka) -> dict:
    """受入の単価を入れ直す（締めていない月の受入だけ）。tanka＝単価（受入の単位あたり・機能通貨。空・None で未入力に戻す）。

    戻り値: {'ukeire_no','ukeire_tanka': Decimal|None,'mae_tanka': 直す前の値}
    例外: MASTER_NASHI（受入が無い）、TANKA_FUSEI、TANKA_SHIME_ZUMI（締めた月に入っている）、
          UKEIRE_JOUTAI（取り消した受入）
    """
    t = tanka_ni(tanka)
    async with db.transaction():
        u = await one(db, """SELECT u.ukeire_id, u.ukeire_no, u.houjin_id, u.ukeire_tanka, u.ukeire_nichiji, u.touroku_nichiji,
                                    u.joutai_kbn, k.timezone
                               FROM T_UKEIRE u JOIN M_KYOTEN k ON k.kyoten_id = u.kyoten_id
                              WHERE u.ukeire_no = $1 AND u.sakujo_flg = 0""", [ukeire_no])
        if not u:
            raise GyoumuError("MASTER_NASHI", taishou="受入", cd=ukeire_no)
        if u["joutai_kbn"] == "CANCELLED":   # 打ち消しが同じ単価で入っているので変えない（DESIGN_NOTES 224）
            raise GyoumuError("UKEIRE_JOUTAI", ukeire_no=ukeire_no, joutai="取消")
        s = await shime_zumi(db, u["houjin_id"], nengetsu(u["ukeire_nichiji"] or u["touroku_nichiji"], u["timezone"]),
                             u["touroku_nichiji"])
        if s:
            raise GyoumuError("TANKA_SHIME_ZUMI", ukeire_no=ukeire_no, nengetsu=s["shime_nengetsu"])
        await update(db, "T_UKEIRE", u["ukeire_id"], {"ukeire_tanka": t}, user, S_UKEIRE_TANKA)
    return {"ukeire_no": ukeire_no, "ukeire_tanka": t, "mae_tanka": u["ukeire_tanka"]}


# ---------------------------------------------------------------------------
# 締めた期間に効くマスタの変更を止める（DESIGN_NOTES 148）
# ---------------------------------------------------------------------------
TANKA_MASTER = {"M_SHIIRE_TANKA": "仕入単価", "M_CHINRITSU": "賃率"}


async def saigo_shime(db: Database, houjin_id: int) -> dict | None:
    """法人の最後に締めた月。{'nengetsu','matsubi'（その月の末日 'YYYY-MM-DD'。拠点の暦）,'tsugi_shonichi'（次の月の1日）} か None。"""
    r = await one(db, """SELECT shime_nengetsu FROM T_GETSUJI_SHIME WHERE houjin_id = $1 AND sakujo_flg = 0
                          ORDER BY shime_nengetsu DESC LIMIT 1""", [houjin_id])
    if not r:
        return None
    m = r["shime_nengetsu"]
    y, mo = int(m[:4]), int(m[5:7])
    ny, nm = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return {"nengetsu": m, "matsubi": f"{m}-{calendar.monthrange(y, mo)[1]:02d}", "tsugi_shonichi": f"{ny:04d}-{nm:02d}-01"}


async def tanka_master_kakunin(db: Database, table: str, mae: dict | None, ato: dict | None) -> None:
    """仕入単価（M_SHIIRE_TANKA）・賃率（M_CHINRITSU）の登録・変更・論理削除の前に呼ぶ。変更前の行（mae。登録は None）か
    変更後の行（ato。削除は None）の有効開始日が、その行の法人の最後に締めた月の末日以前なら止める。締めた月の単価・賃率が
    変わると、締めた月の明細（kingaku_meisai。保存した単価と今のマスタで作り直す）が保存値と合わなくなるため。
    ほかの表は何もしない。
    例外: TANKA_MASTER_SHIME_ZUMI（ERROR。有効開始日を次の月の1日以後にした行を足すよう案内する）
    """
    if table not in TANKA_MASTER:
        return
    for v in (mae, ato):
        if not v or not v.get("houjin_id") or v.get("tekiyou_kaishi_bi") in (None, ""):
            continue
        s = await saigo_shime(db, int(v["houjin_id"]))
        bi = _hizuke(v["tekiyou_kaishi_bi"], None)
        if s and bi <= s["matsubi"]:
            raise GyoumuError("TANKA_MASTER_SHIME_ZUMI", taishou=TANKA_MASTER[table], tekiyou_kaishi_bi=bi,
                              nengetsu=s["nengetsu"], tsugi=s["tsugi_shonichi"])
