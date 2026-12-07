"""受注：登録・変更・取消・打ち切り、ロットの引当（候補の提案・手で選ぶ・解除・再引当）、出荷準備、一覧・詳細、販売単価。

- 受注（T_JUCHU）＝見出し（受注先：顧客 CUSTOMER／グループ法人 GROUP、出荷拠点、受注日、顧客注文番号）、
  受注明細（T_JUCHU_MEISAI）＝行（品目・受注数〈品目の基準単位〉・納期・販売単価）、
  受注引当（T_JUCHU_HIKIATE）＝受注明細×ロット×引当数（引当中→出荷準備中→出荷済／解除・自動解除）。
- 登録と引当は別の操作（juchu_touroku の hikiate=True で登録と同時に引き当てることもできる）。
- 引当の対象：出荷拠点の良品在庫（物理状態＝在庫・保留でない・不合格でない・数量あり・作業中の部材でない）。
  引当できる数量＝ロット数量 −（全受注の引当中）−（準備中の出荷の出荷明細）。候補はロットの登録（発行・受入）の古い順。
  足りなければある分だけ引き当て、残りは引当待ち。saihikiate で納期の早い受注から引き当て直す（自動では動かさない）。
- 出荷準備（shukka_junbi）：引当中のロットで倉庫の出荷（T_SHUKKA＝準備、出荷明細）を作り、引当を出荷準備中にして出荷明細を指す。
  ピッキング・確定・取消は倉庫（services/souko.py）のまま。確定で出荷済数が増え、残数0で明細が完了、全明細で受注が完了。
- 数量・納期・単価はいつでも直せる。数量は（出荷済＋出荷準備中）を下回れず、減らした分の引当は外す。
  明細の取消は出荷も準備も無い明細だけ。残りを打ち切って完了にできる（引当は外す）。
- 金額＝数量×販売単価（法人の機能通貨。通貨の桁で丸める。消費税は扱わない）。原価（受払表・月次締め）には入れない。
判断は docs/DESIGN_NOTES.md 120〜。
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from genpin.db.base import D, Database, insert, norm, one, to_local, update, utcnow
from genpin.schema.codes import label
from ._common import BUZAI_SHIYOU_CHUU_SQL, FIFO_ORDER, get_houjin, get_kyoten, get_lot, int_array, kigen_gire, next_doc_no
from . import _hikiate as H
from . import genka
from .errors import GyoumuError

S_TOUROKU = "JUCHU.TOUROKU"
S_HENKOU = "JUCHU.HENKOU"
S_TORIKESHI = "JUCHU.TORIKESHI"
S_UCHIKIRI = "JUCHU.UCHIKIRI"
S_HIKIATE = "JUCHU.HIKIATE"
S_KAIJO = "JUCHU.HIKIATE_KAIJO"
S_SAIHIKIATE = "JUCHU.SAIHIKIATE"
S_JUNBI = "JUCHU.SHUKKA_JUNBI"

JUCHUSAKI = {"CUSTOMER": "顧客", "GROUP": "グループ法人"}
# 「引当不足」の警告を出す、納期までの日数（受注一覧・詳細の既定。アラート条件は条件の {"nissuu": N}）
FUSOKU_NISSUU = 3
class _Mishitei:
    """「省略（変えない）」の印。None（空にする）と区別する。"""
    def __repr__(self) -> str:
        return "MISHITEI"


_MISHITEI = _Mishitei()


# ---------------------------------------------------------------------------
# 内部の部品
# ---------------------------------------------------------------------------
def _hizuke(v, *, kitei: str | None = None) -> str:
    if v is None or (isinstance(v, str) and not v.strip()):
        if kitei is None:
            raise GyoumuError("JUCHU_NOUKI_FUSEI", hizuke="（空）")
        return kitei
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    try:
        return date.fromisoformat(str(v).strip()[:10].replace("/", "-")).isoformat()
    except ValueError as ex:
        raise GyoumuError("JUCHU_NOUKI_FUSEI", hizuke=v) from ex


def _suuryou(v) -> Decimal:
    try:
        q = D(v.replace(",", "").strip() if isinstance(v, str) else v)
    except Exception as ex:   # noqa: BLE001
        raise GyoumuError("SUURYOU_FUSEI", suuryou=v) from ex
    if not q.is_finite() or q <= 0:
        raise GyoumuError("SUURYOU_FUSEI", suuryou=v)
    return q


def _kyou(k: dict) -> date:
    """拠点の今日（拠点のタイムゾーンの暦日）。"""
    return to_local(utcnow(), k.get("timezone")).date()


async def _juchu(db: Database, juchu_no: str) -> dict:
    j = await one(db, """SELECT j.*, k.kyoten_cd, k.kyoten_mei, k.timezone, h.houjin_cd, h.kinou_tsuuka_cd AS tsuuka_cd,
                                t.torihikisaki_cd, t.torihikisaki_mei, t.gaibu_cd, a.houjin_cd AS aite_houjin_cd,
                                a.houjin_mei AS aite_houjin_mei
                           FROM T_JUCHU j JOIN M_KYOTEN k ON k.kyoten_id = j.kyoten_id
                           JOIN M_HOUJIN h ON h.houjin_id = j.houjin_id
                           JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = j.torihikisaki_id
                           LEFT JOIN M_HOUJIN a ON a.houjin_id = j.aite_houjin_id
                          WHERE j.juchu_no = $1 AND j.sakujo_flg = 0""", [juchu_no])
    if not j:
        raise GyoumuError("MASTER_NASHI", taishou="受注", cd=juchu_no)
    return j


async def _meisai_rows(db: Database, juchu_id: int, gyou_no: int | None = None) -> list[dict]:
    rows = await db.query("""SELECT m.*, i.itm_cd, i.sub1, i.hinmoku_mei FROM T_JUCHU_MEISAI m
                               JOIN M_HINMOKU i ON i.hinmoku_id = m.hinmoku_id
                              WHERE m.juchu_id = $1 AND m.sakujo_flg = 0 AND ($2::int IS NULL OR m.gyou_no = $2)
                              ORDER BY m.gyou_no""", [juchu_id, gyou_no])
    if gyou_no is not None and not rows:
        raise GyoumuError("MASTER_NASHI", taishou="受注の行", cd=gyou_no)
    return rows


async def _suu_map(db: Database, meisai_ids) -> dict[int, dict]:
    """受注明細ごとの引当中・出荷準備中・出荷済の合計。"""
    ids = [int(i) for i in meisai_ids]
    out = {i: {"HIKIATE": Decimal(0), "JUNBI": Decimal(0), "SHUKKA": Decimal(0)} for i in ids}
    if ids:
        for r in await db.query("""SELECT juchu_meisai_id, joutai_kbn, sum(hikiate_suuryou) AS q FROM T_JUCHU_HIKIATE
                                    WHERE juchu_meisai_id = ANY($1::bigint[]) AND sakujo_flg = 0
                                      AND joutai_kbn IN ('HIKIATE', 'JUNBI', 'SHUKKA')
                                    GROUP BY juchu_meisai_id, joutai_kbn""", [int_array(ids)]):
            out[r["juchu_meisai_id"]][r["joutai_kbn"]] = D(r["q"])
    return out


def _zan(m: dict, s: dict) -> tuple[Decimal, Decimal]:
    """(残数, 引当待ち)。残数＝受注数−出荷済（未完了の行だけ。完了・打ち切り・取消は0）、引当待ち＝残数−準備中−引当中。"""
    if m["joutai_kbn"] != "OPEN":
        return Decimal(0), Decimal(0)
    zan = max(D(m["juchu_suuryou"]) - s["SHUKKA"], Decimal(0))
    return zan, max(zan - s["JUNBI"] - s["HIKIATE"], Decimal(0))


async def _kaijo(db: Database, user: str, shori: str, meisai_id: int, ryou: Decimal | None, riyuu: str, *,
                 lot_id: int | None = None, joutai: str = "KAIJO") -> list[dict]:
    """受注明細の引当中を外す（新しい引当から）。ryou＝外す数量（None は全部）。外したものの list。"""
    rows = await db.query("""SELECT h.juchu_hikiate_id, h.lot_id, h.hikiate_suuryou, l.genpinhyo_no FROM T_JUCHU_HIKIATE h
                               JOIN T_LOT l ON l.lot_id = h.lot_id
                              WHERE h.juchu_meisai_id = $1 AND h.joutai_kbn = 'HIKIATE' AND h.sakujo_flg = 0
                                AND ($2::bigint IS NULL OR h.lot_id = $2)
                              ORDER BY h.juchu_hikiate_id DESC""", [meisai_id, lot_id])
    now = utcnow()
    rest = ryou
    out = []
    for r in rows:
        if rest is not None and rest <= 0:
            break
        q = D(r["hikiate_suuryou"])
        x = q if rest is None else min(q, rest)
        vals = {"joutai_kbn": joutai, "kaijo_nichiji": now, "kaijo_riyuu": riyuu}
        if x == q:
            await update(db, "T_JUCHU_HIKIATE", r["juchu_hikiate_id"], vals, user, shori)
        else:
            await update(db, "T_JUCHU_HIKIATE", r["juchu_hikiate_id"], {"hikiate_suuryou": q - x}, user, shori)
            await insert(db, "T_JUCHU_HIKIATE", {"juchu_meisai_id": meisai_id, "lot_id": r["lot_id"], "hikiate_suuryou": x,
                                                 **vals}, user, shori)
        if rest is not None:
            rest -= x
        out.append({"genpinhyo_no": r["genpinhyo_no"], "suuryou": x})
    return out


async def _kingaku_keta(db: Database, houjin_id: int) -> tuple[str, int]:
    h = await one(db, "SELECT kinou_tsuuka_cd FROM M_HOUJIN WHERE houjin_id = $1", [houjin_id])
    cd = h["kinou_tsuuka_cd"] if h else None
    return cd, genka.tsuuka_keta(cd)


def _kin(q, tanka, keta: int) -> Decimal | None:
    return None if tanka is None else genka.kingaku_marume(D(q) * D(tanka), keta)


# ---------------------------------------------------------------------------
# 販売単価
# ---------------------------------------------------------------------------
async def hanbai_tanka(db: Database, *, torihikisaki_id: int, hinmoku_id: int, tani: str,
                       hizuke: date | datetime | str | None = None, tz: str | None = None) -> dict | None:
    """指定日に有効な販売単価（M_HANBAI_TANKA。取引先×品目×単位）。

    同じ単位の行を優先し、無ければ品目単位換算（基準単位は係数1）で直せる別の単位の行から換算する
    （単価 × 求める単位の係数 ÷ 行の単位の係数）。どちらも有効開始日 ≤ 指定日で最も新しい行（genka.shiire_tanka と同じ規則）。
    引数: hizuke＝日付か日時（tz のタイムゾーンの暦日）。省略時は今日
    戻り値: {'tanka': Decimal（求める単位あたり）,'tani','moto_tani','kansan': bool,'tekiyou_kaishi_bi','hanbai_tanka_id'} か None
    """
    hi = genka._hizuke(hizuke, tz)
    rows = await db.query("""SELECT hanbai_tanka_id, tani, tekiyou_kaishi_bi, tanka FROM M_HANBAI_TANKA
                              WHERE torihikisaki_id = $1 AND hinmoku_id = $2 AND tekiyou_kaishi_bi <= $3::date
                                AND sakujo_flg = 0
                              ORDER BY tekiyou_kaishi_bi DESC, hanbai_tanka_id DESC""", [torihikisaki_id, hinmoku_id, hi])
    if not rows:
        return None
    same = next((r for r in rows if r["tani"] == tani), None)
    if same:
        return {"tanka": D(same["tanka"]), "tani": tani, "moto_tani": tani, "kansan": False,
                "tekiyou_kaishi_bi": same["tekiyou_kaishi_bi"], "hanbai_tanka_id": same["hanbai_tanka_id"]}
    item = await one(db, "SELECT kijun_tani FROM M_HINMOKU WHERE hinmoku_id = $1", [hinmoku_id])
    keisuu = {r["tani"]: D(r["kansan_keisuu"]) for r in await db.query(
        "SELECT tani, kansan_keisuu FROM M_HINMOKU_TANI_KANSAN WHERE hinmoku_id = $1 AND sakujo_flg = 0", [hinmoku_id])}
    if item:
        keisuu[item["kijun_tani"]] = Decimal(1)
    if tani not in keisuu:
        return None
    for r in rows:
        if r["tani"] in keisuu and keisuu[r["tani"]] > 0:
            return {"tanka": D(r["tanka"]) * keisuu[tani] / keisuu[r["tani"]], "tani": tani, "moto_tani": r["tani"],
                    "kansan": True, "tekiyou_kaishi_bi": r["tekiyou_kaishi_bi"], "hanbai_tanka_id": r["hanbai_tanka_id"]}
    return None


async def juchusaki_kouho(db: Database, kyoten_cd: str) -> list[dict]:
    """受注先の候補（出荷拠点の法人の取引先のうち顧客とグループ会社）。

    戻り値: [{'juchusaki_kbn','torihikisaki_id','torihikisaki_cd','torihikisaki_mei','aite_houjin_cd'|None,'gaibu_cd'}]
            （区分・コード順。torihikisaki_id は販売単価 hanbai_tanka の引数）
    """
    k = await get_kyoten(db, kyoten_cd)
    rows = await db.query("""SELECT t.torihikisaki_id, t.torihikisaki_cd, t.torihikisaki_mei, t.torihikisaki_kbn, t.gaibu_cd,
                                    a.houjin_cd
                               FROM M_TORIHIKISAKI t LEFT JOIN M_HOUJIN a ON a.houjin_id = t.aite_houjin_id
                              WHERE t.houjin_id = $1 AND t.torihikisaki_kbn IN ('CUSTOMER', 'GROUP') AND t.sakujo_flg = 0
                              ORDER BY CASE t.torihikisaki_kbn WHEN 'CUSTOMER' THEN 0 ELSE 1 END, t.torihikisaki_cd""",
                          [k["houjin_id"]])
    return [{"juchusaki_kbn": "CUSTOMER" if r["torihikisaki_kbn"] == "CUSTOMER" else "GROUP",
             "torihikisaki_id": r["torihikisaki_id"], "torihikisaki_cd": r["torihikisaki_cd"],
             "torihikisaki_mei": r["torihikisaki_mei"],
             "aite_houjin_cd": r["houjin_cd"], "gaibu_cd": r["gaibu_cd"]} for r in rows]


# ---------------------------------------------------------------------------
# 登録・変更・取消・打ち切り
# ---------------------------------------------------------------------------
async def _juchusaki(db: Database, k: dict, kbn: str, torihikisaki_cd: str | None,
                     aite_houjin_cd: str | None) -> tuple[int, int | None]:
    if kbn == "CUSTOMER":
        if not torihikisaki_cd:
            raise GyoumuError("JUCHU_SAKI_FUMEI", riyuu="顧客の取引先を選んでください")
        t = await one(db, "SELECT torihikisaki_id, torihikisaki_kbn FROM M_TORIHIKISAKI WHERE houjin_id = $1 "
                          "AND torihikisaki_cd = $2 AND sakujo_flg = 0", [k["houjin_id"], torihikisaki_cd])
        if not t:
            raise GyoumuError("MASTER_NASHI", taishou="取引先", cd=torihikisaki_cd)
        if t["torihikisaki_kbn"] != "CUSTOMER":
            raise GyoumuError("JUCHU_SAKI_FUMEI", riyuu=f"{torihikisaki_cd} は顧客ではありません")
        return t["torihikisaki_id"], None
    if kbn == "GROUP":
        if aite_houjin_cd:
            a = await get_houjin(db, aite_houjin_cd)
            t = await one(db, "SELECT torihikisaki_id, aite_houjin_id FROM M_TORIHIKISAKI WHERE houjin_id = $1 "
                              "AND aite_houjin_id = $2 AND sakujo_flg = 0 ORDER BY torihikisaki_id LIMIT 1",
                          [k["houjin_id"], a["houjin_id"]])
        elif torihikisaki_cd:
            t = await one(db, "SELECT torihikisaki_id, aite_houjin_id FROM M_TORIHIKISAKI WHERE houjin_id = $1 "
                              "AND torihikisaki_cd = $2 AND sakujo_flg = 0", [k["houjin_id"], torihikisaki_cd])
        else:
            raise GyoumuError("JUCHU_SAKI_FUMEI", riyuu="相手法人を選んでください")
        if not t or not t["aite_houjin_id"]:
            raise GyoumuError("JUCHU_SAKI_FUMEI", riyuu="グループ会社の取引先（相手法人つき）がありません")
        if t["aite_houjin_id"] == k["houjin_id"]:
            raise GyoumuError("JUCHU_SAKI_FUMEI", riyuu="自分の法人には受注できません")
        return t["torihikisaki_id"], t["aite_houjin_id"]
    raise GyoumuError("JUCHU_SAKI_FUMEI", riyuu=f"受注先区分 {kbn}（顧客 CUSTOMER かグループ法人 GROUP）")


async def _hinmoku(db: Database, houjin_id: int, g: dict) -> dict:
    if g.get("hinmoku_id"):
        i = await one(db, "SELECT * FROM M_HINMOKU WHERE hinmoku_id = $1 AND sakujo_flg = 0", [int(g["hinmoku_id"])])
    else:
        i = await one(db, "SELECT * FROM M_HINMOKU WHERE houjin_id = $1 AND itm_cd = $2 AND sub1 = $3 AND sub2 = '' "
                          "AND sub3 = '' AND sakujo_flg = 0", [houjin_id, g.get("itm_cd") or "", g.get("sub1") or ""])
    cd = f"{g.get('itm_cd') or g.get('hinmoku_id') or ''} {g.get('sub1') or ''}".strip()
    if not i:
        raise GyoumuError("MASTER_NASHI", taishou="品目", cd=cd)
    if i["houjin_id"] != houjin_id:
        raise GyoumuError("JUCHU_HINMOKU_FUSEI", itm_cd=cd, riyuu="出荷拠点の法人の品目ではありません")
    if g.get("tani") and g["tani"] != i["kijun_tani"]:
        raise GyoumuError("JUCHU_HINMOKU_FUSEI", itm_cd=cd, riyuu=f"受注は基準単位（{i['kijun_tani']}）で入れてください")
    return i


async def _gyou_tsuika(db: Database, user: str, shori: str, j: dict, gyou: list[dict], start_no: int) -> list[int]:
    ids = []
    for n, g in enumerate(gyou):
        i = await _hinmoku(db, j["houjin_id"], g)
        q = _suuryou(g.get("suuryou"))
        nouki = _hizuke(g.get("nouki_bi"))
        tk = genka.tanka_ni(g.get("tanka"))
        if tk is None and not g.get("tanka_nashi"):
            m = await hanbai_tanka(db, torihikisaki_id=j["torihikisaki_id"], hinmoku_id=i["hinmoku_id"],
                                   tani=i["kijun_tani"], hizuke=str(j["juchu_bi"])[:10])
            tk = m["tanka"] if m else None
        ids.append(await insert(db, "T_JUCHU_MEISAI", {
            "juchu_id": j["juchu_id"], "gyou_no": start_no + n, "hinmoku_id": i["hinmoku_id"], "juchu_suuryou": q,
            "tani": i["kijun_tani"], "nouki_bi": nouki, "hanbai_tanka": tk, "joutai_kbn": "OPEN"}, user, shori))
    return ids


async def juchu_touroku(db: Database, user: str, *, kyoten_cd: str, juchusaki_kbn: str, meisai: list[dict],
                        torihikisaki_cd: str | None = None, aite_houjin_cd: str | None = None, juchu_bi=None,
                        kokyaku_chuumon_no: str | None = None, bikou: str | None = None, hikiate: bool = False) -> dict:
    """受注を登録する（引当は別の操作。hikiate=True なら登録と同時に全行を引き当てる）。

    引数: kyoten_cd＝出荷拠点、juchusaki_kbn＝CUSTOMER（torihikisaki_cd＝顧客の取引先コード）／GROUP（aite_houjin_cd＝相手法人
          コード、または torihikisaki_cd＝グループ会社の取引先コード）、juchu_bi＝受注日（省略時は拠点の今日）、
          kokyaku_chuumon_no＝顧客注文番号（参照のみ）、
          meisai＝[{'hinmoku_id'（または 'itm_cd'・'sub1'）,'suuryou'（品目の基準単位）,'nouki_bi','tanka'（省略・空＝販売単価
                    マスタの受注日に有効な値、それも無ければ未入力）,'tani'（省略可。基準単位でなければエラー）}]
    記録: T_JUCHU（未完了。受注番号＝SO-拠点-YYMMDD-連番）、T_JUCHU_MEISAI（行番号 1〜、未完了）
    戻り値: juchu_shousai と同じ形（hikiate=True なら 'hikiate_kekka'＝hikiate の戻り値も）
    例外: JUCHU_MEISAI_NASHI、JUCHU_SAKI_FUMEI、JUCHU_HINMOKU_FUSEI、JUCHU_NOUKI_FUSEI、SUURYOU_FUSEI、TANKA_FUSEI、MASTER_NASHI
    """
    gyou = [g for g in meisai or [] if g and (g.get("hinmoku_id") or g.get("itm_cd"))]
    if not gyou:
        raise GyoumuError("JUCHU_MEISAI_NASHI")
    async with db.transaction():
        k = await get_kyoten(db, kyoten_cd)
        tori_id, aite_id = await _juchusaki(db, k, juchusaki_kbn, torihikisaki_cd, aite_houjin_cd)
        now = utcnow()
        bi = _hizuke(juchu_bi, kitei=_kyou(k).isoformat())
        no = await next_doc_no(db, "T_JUCHU", "juchu_no", "SO", k, now)
        jid = await insert(db, "T_JUCHU", {"houjin_id": k["houjin_id"], "juchu_no": no, "juchusaki_kbn": juchusaki_kbn,
                                           "torihikisaki_id": tori_id, "aite_houjin_id": aite_id, "kyoten_id": k["kyoten_id"],
                                           "juchu_bi": bi, "kokyaku_chuumon_no": kokyaku_chuumon_no or None,
                                           "bikou": bikou or None, "joutai_kbn": "OPEN"}, user, S_TOUROKU)
        j = {"juchu_id": jid, "houjin_id": k["houjin_id"], "torihikisaki_id": tori_id, "juchu_bi": bi}
        await _gyou_tsuika(db, user, S_TOUROKU, j, gyou, 1)
        kekka = await _hikiate_zenbu(db, user, no) if hikiate else None
    out = await juchu_shousai(db, no)
    if kekka is not None:
        out["hikiate_kekka"] = {k_: v for k_, v in kekka.items() if k_ != "shousai"}
    return out


async def juchu_henkou(db: Database, user: str, juchu_no: str, *, juchu_bi=None, kokyaku_chuumon_no=_MISHITEI,
                       bikou=_MISHITEI) -> dict:
    """受注の見出し（受注日・顧客注文番号・備考）を直す（省略＝MISHITEI の項目は変えない。None・空で消す）。
    受注先・出荷拠点は変えられない（取り消して登録し直す）。単価は行ごと（meisai_henkou）。
    戻り値: juchu_shousai"""
    async with db.transaction():
        j = await _juchu(db, juchu_no)
        vals: dict = {}
        if juchu_bi is not None:
            vals["juchu_bi"] = _hizuke(juchu_bi)
        if kokyaku_chuumon_no is not _MISHITEI:
            vals["kokyaku_chuumon_no"] = kokyaku_chuumon_no or None
        if bikou is not _MISHITEI:
            vals["bikou"] = bikou or None
        if vals:
            await update(db, "T_JUCHU", j["juchu_id"], vals, user, S_HENKOU)
    return await juchu_shousai(db, juchu_no)


async def meisai_tsuika(db: Database, user: str, juchu_no: str, meisai: list[dict]) -> dict:
    """受注に行を足す（行番号は続き。単価の初期値は juchu_touroku と同じ）。完了の受注は未完了に戻る。
    戻り値: juchu_shousai。例外: JUCHU_JOUTAI（取消の受注）ほか juchu_touroku の明細の例外"""
    gyou = [g for g in meisai or [] if g and (g.get("hinmoku_id") or g.get("itm_cd"))]
    if not gyou:
        raise GyoumuError("JUCHU_MEISAI_NASHI")
    async with db.transaction():
        j = await _juchu(db, juchu_no)
        if j["joutai_kbn"] == "CANCELLED":
            raise GyoumuError("JUCHU_JOUTAI", juchu_no=juchu_no, gyou_no="-", joutai=label("T_JUCHU.JOUTAI_KBN", "CANCELLED"))
        r = await one(db, "SELECT COALESCE(max(gyou_no), 0) AS n FROM T_JUCHU_MEISAI WHERE juchu_id = $1 AND sakujo_flg = 0",
                      [j["juchu_id"]])
        ids = await _gyou_tsuika(db, user, S_HENKOU, j, gyou, int(r["n"]) + 1)
        await H.joutai_koushin(db, user, S_HENKOU, ids)
    return await juchu_shousai(db, juchu_no)


async def meisai_henkou(db: Database, user: str, juchu_no: str, gyou_no: int, *, suuryou=None, nouki_bi=None,
                        tanka=_MISHITEI) -> dict:
    """受注の行の数量・納期・単価を直す。

    数量は（出荷済＋出荷準備中）を下回れない。（出荷済＋準備中＋引当中）を下回るときは、超える分の引当を新しいものから外す
    （状態＝解除、理由「受注数の変更」）。数量が出荷済と同じになれば完了、完了の行を増やせば未完了に戻る。
    tanka＝販売単価（None・空で未入力に戻す。省略で変えない）。打ち切り・取消の行は直せない。
    戻り値: {'shousai': juchu_shousai, 'kaijo': [{'genpinhyo_no','suuryou'}]（外した引当）}
    例外: JUCHU_JOUTAI、JUCHU_SUURYOU_KAGEN、SUURYOU_FUSEI、JUCHU_NOUKI_FUSEI、TANKA_FUSEI
    """
    async with db.transaction():
        j = await _juchu(db, juchu_no)
        m = (await _meisai_rows(db, j["juchu_id"], int(gyou_no)))[0]
        if m["joutai_kbn"] not in ("OPEN", "DONE"):
            raise GyoumuError("JUCHU_JOUTAI", juchu_no=juchu_no, gyou_no=gyou_no,
                              joutai=label("T_JUCHU_MEISAI.JOUTAI_KBN", m["joutai_kbn"]))
        vals: dict = {}
        kaijo = []
        if suuryou is not None:
            q = _suuryou(suuryou)
            s = (await _suu_map(db, [m["juchu_meisai_id"]]))[m["juchu_meisai_id"]]
            kagen = s["SHUKKA"] + s["JUNBI"]
            if q < kagen:
                raise GyoumuError("JUCHU_SUURYOU_KAGEN", suuryou=norm(q), shukka=norm(s["SHUKKA"]), junbi=norm(s["JUNBI"]),
                                  kagen=norm(kagen))
            over = kagen + s["HIKIATE"] - q
            if over > 0:
                kaijo = await _kaijo(db, user, S_HENKOU, m["juchu_meisai_id"], over, "受注数の変更")
            vals["juchu_suuryou"] = q
        if nouki_bi is not None:
            vals["nouki_bi"] = _hizuke(nouki_bi)
        if tanka is not _MISHITEI:
            vals["hanbai_tanka"] = genka.tanka_ni(tanka)
        if vals:
            await update(db, "T_JUCHU_MEISAI", m["juchu_meisai_id"], vals, user, S_HENKOU)
        await H.joutai_koushin(db, user, S_HENKOU, [m["juchu_meisai_id"]])
    return {"shousai": await juchu_shousai(db, juchu_no), "kaijo": kaijo}


async def _taishou_gyou(db: Database, j: dict, gyou_no) -> list[dict]:
    rows = await _meisai_rows(db, j["juchu_id"], int(gyou_no) if gyou_no is not None else None)
    if gyou_no is None:
        return [m for m in rows if m["joutai_kbn"] == "OPEN"]
    if rows[0]["joutai_kbn"] != "OPEN":
        raise GyoumuError("JUCHU_JOUTAI", juchu_no=j["juchu_no"], gyou_no=gyou_no,
                          joutai=label("T_JUCHU_MEISAI.JOUTAI_KBN", rows[0]["joutai_kbn"]))
    return rows


async def meisai_torikeshi(db: Database, user: str, juchu_no: str, gyou_no: int | None = None, *,
                           riyuu: str | None = None) -> dict:
    """受注の行を取り消す（gyou_no 省略で未完了の全行＝受注の取消）。出荷済・出荷準備中の数量が無い行だけ。
    引当中は外す（理由「受注の取消」）。全行が取消なら受注も取消。
    戻り値: {'shousai': juchu_shousai, 'kaijo': [{'gyou_no','genpinhyo_no','suuryou'}]}
    例外: JUCHU_TORIKESHI_FUKA（出荷か準備がある。打ち切りを使う）、JUCHU_JOUTAI"""
    async with db.transaction():
        j = await _juchu(db, juchu_no)
        rows = await _taishou_gyou(db, j, gyou_no)
        sm = await _suu_map(db, [m["juchu_meisai_id"] for m in rows])
        for m in rows:
            s = sm[m["juchu_meisai_id"]]
            if s["SHUKKA"] > 0 or s["JUNBI"] > 0:
                raise GyoumuError("JUCHU_TORIKESHI_FUKA", juchu_no=juchu_no, gyou_no=m["gyou_no"])
        kaijo = []
        for m in rows:
            for x in await _kaijo(db, user, S_TORIKESHI, m["juchu_meisai_id"], None, "受注の取消"):
                kaijo.append({"gyou_no": m["gyou_no"], **x})
            await update(db, "T_JUCHU_MEISAI", m["juchu_meisai_id"], {"joutai_kbn": "CANCELLED",
                                                                       "kanryou_riyuu": riyuu or "取消"}, user, S_TORIKESHI)
        await H.joutai_koushin(db, user, S_TORIKESHI, [m["juchu_meisai_id"] for m in rows])
    return {"shousai": await juchu_shousai(db, juchu_no), "kaijo": kaijo}


async def uchikiri(db: Database, user: str, juchu_no: str, gyou_no: int | None = None, *, riyuu: str | None = None) -> dict:
    """残りを打ち切って行を完了にする（gyou_no 省略で未完了の全行）。出荷準備中の数量があるときは先に確定か取消をする。
    引当中は外す（理由「打ち切り」）。状態＝打ち切り、完了理由＝riyuu。
    戻り値: {'shousai': juchu_shousai, 'kaijo': [{'gyou_no','genpinhyo_no','suuryou'}]}
    例外: JUCHU_JUNBI_CHUU、JUCHU_JOUTAI"""
    async with db.transaction():
        j = await _juchu(db, juchu_no)
        rows = await _taishou_gyou(db, j, gyou_no)
        for m in rows:
            p = await one(db, """SELECT s.shukka_no FROM T_JUCHU_HIKIATE h JOIN T_SHUKKA_MEISAI x
                                   ON x.shukka_meisai_id = h.shukka_meisai_id JOIN T_SHUKKA s ON s.shukka_id = x.shukka_id
                                  WHERE h.juchu_meisai_id = $1 AND h.joutai_kbn = 'JUNBI' AND h.sakujo_flg = 0 LIMIT 1""",
                          [m["juchu_meisai_id"]])
            if p:
                raise GyoumuError("JUCHU_JUNBI_CHUU", juchu_no=juchu_no, gyou_no=m["gyou_no"], shukka_no=p["shukka_no"])
        kaijo = []
        for m in rows:
            for x in await _kaijo(db, user, S_UCHIKIRI, m["juchu_meisai_id"], None, "打ち切り"):
                kaijo.append({"gyou_no": m["gyou_no"], **x})
            await update(db, "T_JUCHU_MEISAI", m["juchu_meisai_id"], {"joutai_kbn": "CLOSED",
                                                                       "kanryou_riyuu": riyuu or "打ち切り"}, user, S_UCHIKIRI)
        await H.joutai_koushin(db, user, S_UCHIKIRI, [m["juchu_meisai_id"] for m in rows])
    return {"shousai": await juchu_shousai(db, juchu_no), "kaijo": kaijo}


# ---------------------------------------------------------------------------
# 引当
# ---------------------------------------------------------------------------
_KOUHO_SQL = """
SELECT l.lot_id, l.genpinhyo_no, l.genzai_suuryou, l.tani, l.touroku_nichiji, l.seizou_bi, l.shiyou_kigen_bi, b.hokan_basho_mei,
       l.genzai_suuryou
         - COALESCE((SELECT sum(h.hikiate_suuryou) FROM T_JUCHU_HIKIATE h
                      WHERE h.lot_id = l.lot_id AND h.joutai_kbn = 'HIKIATE' AND h.sakujo_flg = 0), 0)
         - COALESCE((SELECT sum(x.suuryou) FROM T_SHUKKA_MEISAI x JOIN T_SHUKKA s ON s.shukka_id = x.shukka_id
                      WHERE x.lot_id = l.lot_id AND x.sakujo_flg = 0 AND s.joutai_kbn = 'PREP' AND s.sakujo_flg = 0), 0)
         AS aki
  FROM T_LOT l LEFT JOIN M_HOKAN_BASHO b ON b.hokan_basho_id = l.shozai_hokan_basho_id
 WHERE l.sakujo_flg = 0 AND l.shozai_kyoten_id = $1 AND l.hinmoku_id = $2 AND l.shoyuu_houjin_id = $3
   AND l.butsuri_joutai_kbn = 'STOCK' AND l.genzai_suuryou > 0 AND l.horyuu_flg = 0 AND l.hinshitsu_joutai_kbn <> 'FAIL'
   AND (l.shiyou_kigen_bi IS NULL OR l.shiyou_kigen_bi >= $4::date)
   AND NOT EXISTS (""" + BUZAI_SHIYOU_CHUU_SQL.replace("SELECT min(bj.koutei_jisseki_no)", "SELECT 1") + """)
"""


async def _kouho(db: Database, j: dict, m: dict) -> list[dict]:
    """引当の候補のロット（空きのあるもの・使用期限が切れていないもの。先入れ先出しの順＝使用期限の早い順〈期限なしは最後〉
    → 製造日の古い順 → 現品票番号。DESIGN_NOTES 171・172）。"""
    rows = await db.query(_KOUHO_SQL + " ORDER BY " + FIFO_ORDER,
                          [j["kyoten_id"], m["hinmoku_id"], j["houjin_id"], _kyou(j).isoformat()])
    return [r for r in rows if D(r["aki"]) > 0]


async def hikiate_kouho(db: Database, juchu_no: str, gyou_no: int) -> dict:
    """行の引当の候補（倉庫の配分と同じ先入れ先出しの順＝使用期限の早い順〈期限なしは最後〉→ 製造日の古い順。
    使用期限切れのロットは出さない）と提案の数量（引当待ちを候補の順に埋める）。

    戻り値: {'juchu_no','gyou_no','itm_cd','sub1','hinmoku_mei','tani','hitsuyou'（引当待ち）,'aki_goukei'（候補の空きの合計）,
             'kouho': [{'genpinhyo_no','suuryou'（ロットの数量）,'aki'（引当できる数量）,'teian'（提案の数量。0もある）,
                        'touroku_nichiji','seizou_bi','shiyou_kigen_bi','hokan_basho_mei'}]}
    """
    j = await _juchu(db, juchu_no)
    m = (await _meisai_rows(db, j["juchu_id"], int(gyou_no)))[0]
    s = (await _suu_map(db, [m["juchu_meisai_id"]]))[m["juchu_meisai_id"]]
    _zan_, need = _zan(m, s)
    rest = need
    kouho = []
    for r in await _kouho(db, j, m):
        aki = D(r["aki"])
        t = min(aki, rest) if rest > 0 else Decimal(0)
        rest -= t
        kouho.append({"genpinhyo_no": r["genpinhyo_no"], "suuryou": D(r["genzai_suuryou"]), "aki": aki, "teian": t,
                      "touroku_nichiji": r["touroku_nichiji"], "seizou_bi": r["seizou_bi"],
                      "shiyou_kigen_bi": r["shiyou_kigen_bi"], "hokan_basho_mei": r["hokan_basho_mei"]})
    return {"juchu_no": juchu_no, "gyou_no": m["gyou_no"], "itm_cd": m["itm_cd"], "sub1": m["sub1"],
            "hinmoku_mei": m["hinmoku_mei"], "tani": m["tani"], "hitsuyou": need,
            "aki_goukei": sum((x["aki"] for x in kouho), Decimal(0)), "kouho": kouho}


async def _hikiate_ins(db: Database, user: str, shori: str, meisai_id: int, lot_id: int, q: Decimal) -> None:
    r = await one(db, "SELECT juchu_hikiate_id, hikiate_suuryou FROM T_JUCHU_HIKIATE WHERE juchu_meisai_id = $1 AND lot_id = $2 "
                      "AND joutai_kbn = 'HIKIATE' AND sakujo_flg = 0 ORDER BY juchu_hikiate_id LIMIT 1", [meisai_id, lot_id])
    if r:
        await update(db, "T_JUCHU_HIKIATE", r["juchu_hikiate_id"], {"hikiate_suuryou": D(r["hikiate_suuryou"]) + q}, user, shori)
    else:
        await insert(db, "T_JUCHU_HIKIATE", {"juchu_meisai_id": meisai_id, "lot_id": lot_id, "hikiate_suuryou": q,
                                             "joutai_kbn": "HIKIATE"}, user, shori)


async def _jidou(db: Database, user: str, shori: str, j: dict, m: dict) -> tuple[list[dict], Decimal]:
    """1行を候補の古い順に引き当てる（足りなければある分だけ）。戻り値: (引き当てたもの, まだ足りない数量)"""
    s = (await _suu_map(db, [m["juchu_meisai_id"]]))[m["juchu_meisai_id"]]
    _z, need = _zan(m, s)
    out = []
    if need <= 0:
        return out, Decimal(0)
    for r in await _kouho(db, j, m):
        if need <= 0:
            break
        q = min(D(r["aki"]), need)
        await _hikiate_ins(db, user, shori, m["juchu_meisai_id"], r["lot_id"], q)
        need -= q
        out.append({"gyou_no": m["gyou_no"], "genpinhyo_no": r["genpinhyo_no"], "suuryou": q})
    return out, need


async def hikiate(db: Database, user: str, juchu_no: str, gyou_no: int | None = None, *,
                  lots: list[dict] | None = None) -> dict:
    """ロットを引き当てる。

    lots 省略：候補（hikiate_kouho）の古い順に引当待ちを埋める（gyou_no 省略で未完了の全行）。足りなければある分だけ引き当て、
               残りは引当待ちのまま（再引当 saihikiate で後から）。
    lots＝[{'genpinhyo_no','suuryou'}]：画面で選び直したロットと数量（gyou_no 必須）。各ロットは候補の条件
               （出荷拠点・同じ品目・良品在庫・空きがある）を満たし、数量は空き以下、合計は引当待ち以下であること。
    記録: T_JUCHU_HIKIATE（引当中。同じ行×ロットの引当中があれば数量を足す）。受払・ロットは動かさない
    戻り値: {'juchu_no','hikiate': [{'gyou_no','genpinhyo_no','suuryou'}],'fusoku': [{'gyou_no','fusoku'}]（足りない行）,
             'shousai': juchu_shousai}
    例外: HIKIATE_TAISHOU_GAI、HIKIATE_AKI_FUSOKU、HIKIATE_CHOUKA、SUURYOU_FUSEI、JUCHU_JOUTAI
    """
    async with db.transaction():
        j = await _juchu(db, juchu_no)
        out, fusoku = [], []
        if lots is None:
            for m in await _taishou_gyou(db, j, gyou_no):
                done, need = await _jidou(db, user, S_HIKIATE, j, m)
                out += done
                if need > 0:
                    fusoku.append({"gyou_no": m["gyou_no"], "fusoku": need})
        else:
            if gyou_no is None:
                raise GyoumuError("MASTER_NASHI", taishou="受注の行", cd="（未指定）")
            m = (await _taishou_gyou(db, j, gyou_no))[0]
            s = (await _suu_map(db, [m["juchu_meisai_id"]]))[m["juchu_meisai_id"]]
            _z, need = _zan(m, s)
            kouho = {r["genpinhyo_no"]: r for r in await db.query(
                _KOUHO_SQL + " ORDER BY " + FIFO_ORDER, [j["kyoten_id"], m["hinmoku_id"], j["houjin_id"], _kyou(j).isoformat()])}
            goukei = Decimal(0)
            plan = []
            for x in lots:
                if not x or not x.get("genpinhyo_no"):
                    continue
                q = _suuryou(x.get("suuryou"))
                r = kouho.get(x["genpinhyo_no"])
                if r is None:
                    lot = await get_lot(db, x["genpinhyo_no"])
                    raise GyoumuError("HIKIATE_TAISHOU_GAI", genpinhyo_no=x["genpinhyo_no"], riyuu=_taishou_gai(lot, j, m))
                if q > D(r["aki"]):
                    raise GyoumuError("HIKIATE_AKI_FUSOKU", genpinhyo_no=x["genpinhyo_no"], aki=norm(max(D(r["aki"]), 0)),
                                      suuryou=norm(q))
                r["aki"] = D(r["aki"]) - q
                goukei += q
                plan.append((r, q))
            if goukei > need:
                raise GyoumuError("HIKIATE_CHOUKA", gyou_no=m["gyou_no"], hitsuyou=norm(need), goukei=norm(goukei))
            for r, q in plan:
                await _hikiate_ins(db, user, S_HIKIATE, m["juchu_meisai_id"], r["lot_id"], q)
                out.append({"gyou_no": m["gyou_no"], "genpinhyo_no": r["genpinhyo_no"], "suuryou": q})
            if need - goukei > 0:
                fusoku.append({"gyou_no": m["gyou_no"], "fusoku": need - goukei})
    return {"juchu_no": juchu_no, "hikiate": out, "fusoku": fusoku, "shousai": await juchu_shousai(db, juchu_no)}


async def _hikiate_zenbu(db: Database, user: str, juchu_no: str) -> dict:
    """juchu_touroku（引数 hikiate が関数名を隠す）から全行の自動引当を呼ぶ。"""
    return await hikiate(db, user, juchu_no)


def _taishou_gai(lot: dict, j: dict, m: dict) -> str:
    if lot["hinmoku_id"] != m["hinmoku_id"]:
        return "品目が違います"
    if lot["shozai_kyoten_id"] != j["kyoten_id"]:
        return f"{lot['shozai_kyoten_mei']}にあるロットです（出荷拠点の在庫だけ）"
    if lot["horyuu_flg"]:
        return "保留中です"
    if lot["hinshitsu_joutai_kbn"] == "FAIL":
        return "不合格です"
    if lot["butsuri_joutai_kbn"] != "STOCK" or D(lot["genzai_suuryou"]) <= 0:
        return f"{label('BUTSURI_JOUTAI_KBN', lot['butsuri_joutai_kbn'])}です（在庫だけ）"
    if lot.get("buzai_shiyou_jisseki_no"):
        return f"作業中の工程実績 {lot['buzai_shiyou_jisseki_no']} の部材です"
    if kigen_gire(lot, _kyou(j).isoformat()):
        return f"使用期限（{lot['shiyou_kigen_bi']}）が切れています"
    return "引き当てられる数量がありません"


async def hikiate_kaijo(db: Database, user: str, juchu_no: str, gyou_no: int | None = None, *,
                        genpinhyo_no: str | None = None, suuryou=None) -> dict:
    """引当を外す（状態＝解除、理由「手で解除」）。gyou_no 省略で全行、genpinhyo_no でそのロットだけ、suuryou でその数量だけ
    （新しい引当から）。出荷準備中は外さない（倉庫で出荷準備を取り消すと引当に戻る）。
    戻り値: {'kaijo': [{'gyou_no','genpinhyo_no','suuryou'}], 'shousai': juchu_shousai}"""
    async with db.transaction():
        j = await _juchu(db, juchu_no)
        lot_id = (await get_lot(db, genpinhyo_no))["lot_id"] if genpinhyo_no else None
        ryou = _suuryou(suuryou) if suuryou is not None else None
        out = []
        for m in await _meisai_rows(db, j["juchu_id"], int(gyou_no) if gyou_no is not None else None):
            for x in await _kaijo(db, user, S_KAIJO, m["juchu_meisai_id"], ryou, "手で解除", lot_id=lot_id):
                out.append({"gyou_no": m["gyou_no"], **x})
                if ryou is not None:
                    ryou -= x["suuryou"]
            if ryou is not None and ryou <= 0:
                break
    return {"kaijo": out, "shousai": await juchu_shousai(db, juchu_no)}


async def saihikiate(db: Database, user: str, *, kyoten_cd: str | None = None, houjin_cd: str | None = None,
                     juchu_nos: list[str] | None = None) -> dict:
    """再引当：引当待ちのある未完了の行を、納期の早い順（同じ納期は受注日・受注番号・行番号の順）に候補の古い順で引き当てる。
    自動では動かさない（画面の「再引当」から呼ぶ）。

    戻り値: {'hikiate': [{'juchu_no','gyou_no','genpinhyo_no','suuryou'}],
             'fusoku': [{'juchu_no','gyou_no','nouki_bi','fusoku'}]（まだ足りない行。納期の早い順）}
    """
    return await _nouki_jun_hikiate(db, user, S_SAIHIKIATE, kyoten_cd=kyoten_cd, houjin_cd=houjin_cd, juchu_nos=juchu_nos)


async def _nouki_jun_hikiate(db: Database, user: str, shori: str, *, kyoten_cd: str | None = None,
                             houjin_cd: str | None = None, juchu_nos: list[str] | None = None) -> dict:
    """納期の早い順の自動引当の本体。shori＝引当の行に残す処理名（画面の「再引当」は JUCHU.SAIHIKIATE、
    受注の取込の中の引当は最初の引当なので JUCHU.HIKIATE。DESIGN_NOTES 214）。戻り値は saihikiate と同じ。"""
    async with db.transaction():
        rows = await db.query("""SELECT j.juchu_no, m.gyou_no FROM T_JUCHU_MEISAI m JOIN T_JUCHU j ON j.juchu_id = m.juchu_id
                                   JOIN M_KYOTEN k ON k.kyoten_id = j.kyoten_id JOIN M_HOUJIN h ON h.houjin_id = j.houjin_id
                                  WHERE m.joutai_kbn = 'OPEN' AND j.joutai_kbn = 'OPEN' AND m.sakujo_flg = 0 AND j.sakujo_flg = 0
                                    AND ($1::text IS NULL OR k.kyoten_cd = $1) AND ($2::text IS NULL OR h.houjin_cd = $2)
                                    AND ($3::text IS NULL OR j.juchu_no = ANY(string_to_array($3, E'\\t')))
                                  ORDER BY m.nouki_bi, j.juchu_bi, j.juchu_no, m.gyou_no""",
                              [kyoten_cd, houjin_cd, "\t".join(juchu_nos) if juchu_nos else None])
        out, fusoku = [], []
        cache: dict[str, dict] = {}
        for r in rows:
            j = cache.get(r["juchu_no"]) or await _juchu(db, r["juchu_no"])
            cache[r["juchu_no"]] = j
            m = (await _meisai_rows(db, j["juchu_id"], r["gyou_no"]))[0]
            done, need = await _jidou(db, user, shori, j, m)
            out += [{"juchu_no": r["juchu_no"], **x} for x in done]
            if need > 0:
                fusoku.append({"juchu_no": r["juchu_no"], "gyou_no": r["gyou_no"], "nouki_bi": m["nouki_bi"], "fusoku": need})
    return {"hikiate": out, "fusoku": fusoku}


async def lot_hikiate(db: Database, genpinhyo_no: str) -> dict:
    """ロットの引当（どの受注に引き当てられているか）。倉庫・在庫の画面と、保護のエラーの後の案内に使う。

    戻り値: {'genpinhyo_no','suuryou','hikiate'（引当中の合計）,'junbi'（受注の出荷準備中）,'haibun'（準備中の出荷の合計）,
             'aki'（引当できる数量。良品在庫でなければ0）,
             'juchu': [{'juchu_no','gyou_no','saki_mei','nouki_bi','suuryou','joutai_kbn'}]（引当中・準備中。納期の順）}
    """
    lot = await get_lot(db, genpinhyo_no)
    jk = await H.joukyou(db, lot["lot_id"])
    rows = await db.query("""SELECT j.juchu_no, m.gyou_no, t.torihikisaki_mei AS saki_mei, m.nouki_bi, h.hikiate_suuryou AS suuryou,
                                    h.joutai_kbn
                               FROM T_JUCHU_HIKIATE h JOIN T_JUCHU_MEISAI m ON m.juchu_meisai_id = h.juchu_meisai_id
                               JOIN T_JUCHU j ON j.juchu_id = m.juchu_id JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = j.torihikisaki_id
                              WHERE h.lot_id = $1 AND h.joutai_kbn IN ('HIKIATE', 'JUNBI') AND h.sakujo_flg = 0
                              ORDER BY m.nouki_bi, j.juchu_no, m.gyou_no""", [lot["lot_id"]])
    aki = D(lot["genzai_suuryou"]) - jk["hikiate"] - jk["haibun"] if H.lot_tsukaeru(lot) else Decimal(0)
    return {"genpinhyo_no": lot["genpinhyo_no"], "suuryou": D(lot["genzai_suuryou"]), "hikiate": jk["hikiate"],
            "junbi": jk["junbi"], "haibun": jk["haibun"], "aki": max(aki, Decimal(0)), "juchu": rows}


# ---------------------------------------------------------------------------
# 出荷準備
# ---------------------------------------------------------------------------
async def shukka_junbi(db: Database, user: str, juchu_no: str, gyou_nos: list[int] | None = None) -> dict:
    """出荷準備：受注（gyou_nos で行を選べる。省略は全行）の引当中のロットで、倉庫の配分と同じ準備中の出荷を作る。

    記録: T_SHUKKA（準備・出荷日時なし。出荷先＝受注先：顧客なら取引先、グループ法人なら相手法人。相手伝票番号＝受注番号）、
          T_SHUKKA_MEISAI（ロットごと。数量＝そのロットの引当の合計）、T_JUCHU_HIKIATE（出荷準備中・出荷明細を指す）
    この後のピッキング・確定・取消は倉庫（souko.picking・shukka_kakutei・haibun_torikeshi）。確定で出荷済、取消で引当中に戻る。
    戻り値: souko.shukka_junbi_shousai と同じ形＋{'juchu_no'}
    例外: HIKIATE_NASHI（引当中が無い）、HIKIATE_TAISHOU_GAI（引き当てたロットが使えない。再引当する）、JUCHU_JOUTAI
    """
    from . import souko
    async with db.transaction():
        j = await _juchu(db, juchu_no)
        if j["joutai_kbn"] != "OPEN":
            raise GyoumuError("JUCHU_JOUTAI", juchu_no=juchu_no, gyou_no="-", joutai=label("T_JUCHU.JOUTAI_KBN", j["joutai_kbn"]))
        ms = [m for m in await _meisai_rows(db, j["juchu_id"]) if m["joutai_kbn"] == "OPEN"
              and (not gyou_nos or m["gyou_no"] in {int(g) for g in gyou_nos})]
        rows = await db.query("""SELECT h.juchu_hikiate_id, h.lot_id, h.hikiate_suuryou FROM T_JUCHU_HIKIATE h
                                  WHERE h.juchu_meisai_id = ANY($1::bigint[]) AND h.joutai_kbn = 'HIKIATE' AND h.sakujo_flg = 0
                                  ORDER BY h.juchu_hikiate_id""", [int_array(m["juchu_meisai_id"] for m in ms)])
        if not rows:
            raise GyoumuError("HIKIATE_NASHI", juchu_no=juchu_no)
        by_lot: dict[int, list] = {}
        for r in rows:
            by_lot.setdefault(r["lot_id"], []).append(r)
        for lot_id in by_lot:
            lot = await get_lot(db, lot_id=lot_id)
            if (not H.lot_tsukaeru(lot) or lot["shozai_kyoten_id"] != j["kyoten_id"] or lot["buzai_shiyou_jisseki_no"]
                    or kigen_gire(lot, _kyou(j).isoformat())):
                raise GyoumuError("HIKIATE_TAISHOU_GAI", genpinhyo_no=lot["genpinhyo_no"],
                                  riyuu=_taishou_gai(lot, j, {"hinmoku_id": lot["hinmoku_id"]}) + "。引当を外して再引当してください")
        now = utcnow()
        k = await get_kyoten(db, kyoten_id=j["kyoten_id"])
        no = await next_doc_no(db, "T_SHUKKA", "shukka_no", "SH", k, now)
        sid = await insert(db, "T_SHUKKA", {"houjin_id": j["houjin_id"], "shukka_no": no, "shukkasaki_kbn": j["juchusaki_kbn"],
                                            "kyoten_id": j["kyoten_id"], "torihikisaki_id": j["torihikisaki_id"],
                                            "aite_houjin_id": j["aite_houjin_id"], "gaibu_denpyou_no": juchu_no,
                                            "shukka_nichiji": None, "joutai_kbn": "PREP"}, user, S_JUNBI)
        for lot_id, hs in by_lot.items():
            q = sum((D(h["hikiate_suuryou"]) for h in hs), Decimal(0))
            mid = await insert(db, "T_SHUKKA_MEISAI", {"shukka_id": sid, "lot_id": lot_id, "suuryou": q}, user, S_JUNBI)
            for h in hs:
                await update(db, "T_JUCHU_HIKIATE", h["juchu_hikiate_id"], {"joutai_kbn": "JUNBI", "shukka_meisai_id": mid},
                             user, S_JUNBI)
    out = await souko.shukka_junbi_shousai(db, no)
    out["juchu_no"] = juchu_no
    return out


# ---------------------------------------------------------------------------
# 一覧・詳細
# ---------------------------------------------------------------------------
def _shinchoku(m: dict, s: dict, zan: Decimal, mi: Decimal) -> str:
    st = m["joutai_kbn"]
    if st == "DONE":
        return "KANRYOU"
    if st == "CLOSED":
        return "UCHIKIRI"
    if st == "CANCELLED":
        return "TORIKESHI"
    if s["JUNBI"] > 0:
        return "JUNBI"
    if s["SHUKKA"] > 0:
        return "BUNNOU"
    if mi <= 0:
        return "HIKIATE_ZUMI"
    if s["HIKIATE"] > 0:
        return "ICHIBU"
    return "MI_HIKIATE"


def _keikoku(m: dict, zan: Decimal, mi: Decimal, kyou: date, nissuu: int, jidou: dict | None) -> list[dict]:
    out = []
    if m["joutai_kbn"] != "OPEN" or zan <= 0:
        return out
    nouki = date.fromisoformat(str(m["nouki_bi"])[:10])
    if nouki < kyou:
        out.append(GyoumuError("JUCHU_NOUKI_OKURE", nouki_bi=nouki.isoformat(), zan=norm(zan)).to_dict())
    if mi > 0 and (nouki - kyou).days <= nissuu:
        n = (nouki - kyou).days
        made = f"あと {n} 日" if n > 0 else ("今日" if n == 0 else "過ぎています")
        out.append(GyoumuError("JUCHU_HIKIATE_FUSOKU", nouki_bi=nouki.isoformat(), nissuu=n, made=made,
                               fusoku=norm(mi)).to_dict())
    if mi > 0 and jidou:
        out.append(GyoumuError("JUCHU_JIDOU_KAIJO", genpinhyo_no=jidou["genpinhyo_no"], suuryou=norm(jidou["suuryou"]),
                               riyuu=jidou["kaijo_riyuu"] or "", kaijo_nichiji=jidou["kaijo_nichiji"]).to_dict())
    for e in out:
        e["detail"]["gyou_no"] = m["gyou_no"]
    return out


async def _jidou_map(db: Database, meisai_ids) -> dict[int, dict]:
    """受注明細ごとの最新の自動解除。"""
    ids = [int(i) for i in meisai_ids]
    if not ids:
        return {}
    return {r["juchu_meisai_id"]: r for r in await db.query(
        """SELECT DISTINCT ON (h.juchu_meisai_id) h.juchu_meisai_id, l.genpinhyo_no, h.hikiate_suuryou AS suuryou,
                  h.kaijo_riyuu, h.kaijo_nichiji
             FROM T_JUCHU_HIKIATE h JOIN T_LOT l ON l.lot_id = h.lot_id
            WHERE h.juchu_meisai_id = ANY($1::bigint[]) AND h.joutai_kbn = 'JIDOU_KAIJO' AND h.sakujo_flg = 0
            ORDER BY h.juchu_meisai_id, h.kaijo_nichiji DESC, h.juchu_hikiate_id DESC""", [int_array(ids)])}


def _gyou_view(m: dict, s: dict, keta: int, kyou: date, nissuu: int, jidou: dict | None) -> dict:
    zan, mi = _zan(m, s)
    tk = m["hanbai_tanka"]
    if m["joutai_kbn"] == "CANCELLED":
        kin = Decimal(0) if tk is not None else None
    elif m["joutai_kbn"] == "CLOSED":
        kin = _kin(s["SHUKKA"], tk, keta)
    else:
        kin = _kin(m["juchu_suuryou"], tk, keta)
    return {"gyou_no": m["gyou_no"], "hinmoku_id": m["hinmoku_id"], "itm_cd": m["itm_cd"], "sub1": m["sub1"],
            "hinmoku_mei": m["hinmoku_mei"], "tani": m["tani"], "juchu_suuryou": D(m["juchu_suuryou"]),
            "nouki_bi": m["nouki_bi"], "hanbai_tanka": D(tk) if tk is not None else None, "joutai_kbn": m["joutai_kbn"],
            "kanryou_riyuu": m["kanryou_riyuu"], "hikiate_suu": s["HIKIATE"], "junbi_suu": s["JUNBI"],
            "shukka_suu": s["SHUKKA"], "zan_suu": zan, "mi_hikiate_suu": mi, "kingaku": kin,
            "shukka_kingaku": _kin(s["SHUKKA"], tk, keta), "shinchoku": _shinchoku(m, s, zan, mi),
            "keikoku": _keikoku(m, zan, mi, kyou, nissuu, jidou)}


def _tanka_nashi_suu(gyou: list[dict]) -> int:
    """受注の金額の合計から除いた（単価の無い）行の数。取消の行は金額に入らないので数えない（DESIGN_NOTES 199）。"""
    return sum(1 for g in gyou if g["hanbai_tanka"] is None and g["joutai_kbn"] != "CANCELLED")


_SHINCHOKU_JUN = ["JUNBI", "BUNNOU", "ICHIBU", "MI_HIKIATE", "HIKIATE_ZUMI"]


def _juchu_shinchoku(gyou: list[dict]) -> str:
    st = [g["shinchoku"] for g in gyou if g["shinchoku"] != "TORIKESHI"]
    if not st:
        return "TORIKESHI"
    if all(x in ("KANRYOU", "UCHIKIRI") for x in st):
        return "UCHIKIRI" if all(x == "UCHIKIRI" for x in st) else "KANRYOU"
    if "JUNBI" in st:
        return "JUNBI"
    if "BUNNOU" in st or any(g["shukka_suu"] > 0 for g in gyou if g["shinchoku"] not in ("TORIKESHI",)):
        return "BUNNOU"
    act = [x for x in st if x not in ("KANRYOU", "UCHIKIRI")]
    if all(x == "HIKIATE_ZUMI" for x in act):
        return "HIKIATE_ZUMI"
    if all(x == "MI_HIKIATE" for x in act):
        return "MI_HIKIATE"
    return "ICHIBU"


async def juchu_ichiran(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None,
                        torihikisaki_cd: str | None = None, joutai_kbn: str | None = None, keikoku_nomi: bool = False,
                        fusoku_nissuu: int = FUSOKU_NISSUU, limit: int | None = 200) -> list[dict]:
    """受注の一覧（受注日の新しい順）。進み具合・金額・警告つき。

    引数: joutai_kbn＝T_JUCHU.JOUTAI_KBN（OPEN 未完了／DONE 完了／CANCELLED 取消。省略は全部）、keikoku_nomi＝警告のある受注だけ、
          fusoku_nissuu＝「引当不足」を出す納期までの日数、
          limit＝返す件数（None は切らない）。keikoku_nomi=True のときは警告で絞ってから limit 件に切る
          （警告のある受注を新しい順に limit 件。SQL では切らない。DESIGN_NOTES 158）
    戻り値: [{'juchu_no','juchusaki_kbn','saki_mei','torihikisaki_cd','aite_houjin_cd','kyoten_cd','juchu_bi','kokyaku_chuumon_no',
              'joutai_kbn','shinchoku'（JUCHU_SHINCHOKU のコード）,'nouki_bi'（未完了の行の最も早い納期。無ければ全行の最も早い納期）,
              'gyou_suu','hinmoku'（品目の要約）,'kingaku'（単価の無い行は数えない。全行に単価が無ければ None）,
              'tanka_nashi_suu'（金額から除いた単価の無い行の数。取消の行は数えない。DESIGN_NOTES 199）,'tsuuka_cd',
              'mi_hikiate_suu'（引当待ちの合計）,'keikoku': [GyoumuError.to_dict()（WARN。detail に gyou_no）]}]
    """
    sql_limit = f" LIMIT {int(limit)}" if limit is not None and not keikoku_nomi else ""
    rows = await db.query(f"""SELECT j.juchu_id, j.juchu_no, j.juchusaki_kbn, j.juchu_bi, j.kokyaku_chuumon_no, j.joutai_kbn,
                                     j.houjin_id, t.torihikisaki_cd, t.torihikisaki_mei AS saki_mei, a.houjin_cd AS aite_houjin_cd,
                                     k.kyoten_cd, k.timezone, h.kinou_tsuuka_cd AS tsuuka_cd
                                FROM T_JUCHU j JOIN M_KYOTEN k ON k.kyoten_id = j.kyoten_id
                                JOIN M_HOUJIN h ON h.houjin_id = j.houjin_id
                                JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = j.torihikisaki_id
                                LEFT JOIN M_HOUJIN a ON a.houjin_id = j.aite_houjin_id
                               WHERE j.sakujo_flg = 0 AND ($1::text IS NULL OR h.houjin_cd = $1)
                                 AND ($2::text IS NULL OR k.kyoten_cd = $2) AND ($3::text IS NULL OR t.torihikisaki_cd = $3)
                                 AND ($4::text IS NULL OR j.joutai_kbn = $4)
                               ORDER BY j.juchu_bi DESC, j.juchu_no DESC{sql_limit}""",
                          [houjin_cd, kyoten_cd, torihikisaki_cd, joutai_kbn])
    if not rows:
        return []
    ms = await db.query("""SELECT m.*, i.itm_cd, i.sub1, i.hinmoku_mei FROM T_JUCHU_MEISAI m
                             JOIN M_HINMOKU i ON i.hinmoku_id = m.hinmoku_id
                            WHERE m.juchu_id = ANY($1::bigint[]) AND m.sakujo_flg = 0 ORDER BY m.juchu_id, m.gyou_no""",
                        [int_array(r["juchu_id"] for r in rows)])
    sm = await _suu_map(db, [m["juchu_meisai_id"] for m in ms])
    jm = await _jidou_map(db, [m["juchu_meisai_id"] for m in ms])
    by: dict[int, list] = {}
    for m in ms:
        by.setdefault(m["juchu_id"], []).append(m)
    out = []
    for r in rows:
        keta = genka.tsuuka_keta(r["tsuuka_cd"])
        kyou = _kyou(r)
        gyou = [_gyou_view(m, sm[m["juchu_meisai_id"]], keta, kyou, fusoku_nissuu, jm.get(m["juchu_meisai_id"]))
                for m in by.get(r["juchu_id"], [])]
        kei = [e for g in gyou for e in g["keikoku"]]
        if keikoku_nomi and not kei:
            continue
        if keikoku_nomi and limit is not None and len(out) >= limit:
            break
        open_nouki = [g["nouki_bi"] for g in gyou if g["joutai_kbn"] == "OPEN"] or [g["nouki_bi"] for g in gyou]
        hin = list(dict.fromkeys(f"{g['itm_cd']}{' ' + g['sub1'] if g['sub1'] else ''}" for g in gyou))
        kin = [g["kingaku"] for g in gyou if g["kingaku"] is not None]
        out.append({"juchu_no": r["juchu_no"], "juchusaki_kbn": r["juchusaki_kbn"], "saki_mei": r["saki_mei"],
                    "torihikisaki_cd": r["torihikisaki_cd"], "aite_houjin_cd": r["aite_houjin_cd"], "kyoten_cd": r["kyoten_cd"],
                    "juchu_bi": r["juchu_bi"], "kokyaku_chuumon_no": r["kokyaku_chuumon_no"], "joutai_kbn": r["joutai_kbn"],
                    "shinchoku": _juchu_shinchoku(gyou), "nouki_bi": min(open_nouki) if open_nouki else None,
                    "gyou_suu": len(gyou), "hinmoku": "・".join(hin), "kingaku": sum(kin, Decimal(0)) if kin else None,
                    "tanka_nashi_suu": _tanka_nashi_suu(gyou),
                    "tsuuka_cd": r["tsuuka_cd"], "mi_hikiate_suu": sum((g["mi_hikiate_suu"] for g in gyou), Decimal(0)),
                    "keikoku": kei})
    return out


async def juchu_shousai(db: Database, juchu_no: str, *, fusoku_nissuu: int = FUSOKU_NISSUU) -> dict:
    """受注1件（見出し・行・引当・出荷）。

    戻り値: {'juchu_no','houjin_cd','tsuuka_cd','juchusaki_kbn','torihikisaki_cd','saki_mei','gaibu_cd','aite_houjin_cd',
             'kyoten_cd','kyoten_mei','juchu_bi','kokyaku_chuumon_no','bikou','joutai_kbn','shinchoku',
             'kingaku','shukka_kingaku'（どちらも単価の無い行は数えない）,
             'tanka_nashi_suu'（金額から除いた単価の無い行の数。取消の行は数えない。DESIGN_NOTES 199）,'keikoku': [..],
             'meisai': [{'gyou_no','hinmoku_id','itm_cd','sub1','hinmoku_mei','tani','juchu_suuryou','nouki_bi','hanbai_tanka',
                         'joutai_kbn','kanryou_riyuu','hikiate_suu','junbi_suu','shukka_suu','zan_suu','mi_hikiate_suu',
                         'kingaku','shukka_kingaku','shinchoku','keikoku',
                         'hikiate': [{'genpinhyo_no','suuryou','joutai_kbn'（引当中・出荷準備中・出荷済）,'shukka_no','lot_suuryou',
                                      'hokan_basho_mei'}],
                         'kaijo': [{'genpinhyo_no','suuryou','joutai_kbn'（解除・自動解除）,'kaijo_nichiji','kaijo_riyuu'}],
                         'seizou_shiji': [この行から作った製造指示（seizou_shiji.juchu_meisai_betsu の形）]}],
             'shukka': [{'shukka_no','joutai_kbn','shukka_nichiji'}]}
    """
    j = await _juchu(db, juchu_no)
    ms = await _meisai_rows(db, j["juchu_id"])
    ids = [m["juchu_meisai_id"] for m in ms]
    sm = await _suu_map(db, ids)
    jm = await _jidou_map(db, ids)
    keta = genka.tsuuka_keta(j["tsuuka_cd"])
    kyou = _kyou(j)
    hs = await db.query("""SELECT h.juchu_meisai_id, l.genpinhyo_no, h.hikiate_suuryou AS suuryou, h.joutai_kbn, s.shukka_no,
                                  l.genzai_suuryou AS lot_suuryou, b.hokan_basho_mei, h.kaijo_nichiji, h.kaijo_riyuu
                             FROM T_JUCHU_HIKIATE h JOIN T_LOT l ON l.lot_id = h.lot_id
                             LEFT JOIN M_HOKAN_BASHO b ON b.hokan_basho_id = l.shozai_hokan_basho_id
                             LEFT JOIN T_SHUKKA_MEISAI x ON x.shukka_meisai_id = h.shukka_meisai_id
                             LEFT JOIN T_SHUKKA s ON s.shukka_id = x.shukka_id
                            WHERE h.juchu_meisai_id = ANY($1::bigint[]) AND h.sakujo_flg = 0
                            ORDER BY h.juchu_hikiate_id""", [int_array(ids)])
    from . import seizou_shiji   # 循環 import を避ける
    shiji = await seizou_shiji.juchu_meisai_betsu(db, ids)
    meisai = []
    for m in ms:
        g = _gyou_view(m, sm[m["juchu_meisai_id"]], keta, kyou, fusoku_nissuu, jm.get(m["juchu_meisai_id"]))
        g["seizou_shiji"] = shiji.get(m["juchu_meisai_id"], [])
        mine = [h for h in hs if h["juchu_meisai_id"] == m["juchu_meisai_id"]]
        g["hikiate"] = [{"genpinhyo_no": h["genpinhyo_no"], "suuryou": D(h["suuryou"]), "joutai_kbn": h["joutai_kbn"],
                         "shukka_no": h["shukka_no"], "lot_suuryou": D(h["lot_suuryou"]), "hokan_basho_mei": h["hokan_basho_mei"]}
                        for h in mine if h["joutai_kbn"] in ("HIKIATE", "JUNBI", "SHUKKA")]
        g["kaijo"] = [{"genpinhyo_no": h["genpinhyo_no"], "suuryou": D(h["suuryou"]), "joutai_kbn": h["joutai_kbn"],
                       "kaijo_nichiji": h["kaijo_nichiji"], "kaijo_riyuu": h["kaijo_riyuu"]}
                      for h in mine if h["joutai_kbn"] in ("KAIJO", "JIDOU_KAIJO")]
        meisai.append(g)
    shukka = await db.query("""SELECT DISTINCT s.shukka_no, s.joutai_kbn, s.shukka_nichiji, s.touroku_nichiji
                                 FROM T_SHUKKA s JOIN T_SHUKKA_MEISAI x ON x.shukka_id = s.shukka_id AND x.sakujo_flg = 0
                                 JOIN T_JUCHU_HIKIATE h ON h.shukka_meisai_id = x.shukka_meisai_id AND h.sakujo_flg = 0
                                WHERE h.juchu_meisai_id = ANY($1::bigint[]) AND s.sakujo_flg = 0
                                ORDER BY s.touroku_nichiji, s.shukka_no""", [int_array(ids)])
    # 準備を取り消した出荷は引当が出荷明細を指さなくなるので、受注番号（相手伝票番号）でも拾う
    for s in await db.query("""SELECT shukka_no, joutai_kbn, shukka_nichiji, touroku_nichiji FROM T_SHUKKA
                                WHERE gaibu_denpyou_no = $1 AND houjin_id = $2 AND joutai_kbn = 'CANCELLED' AND sakujo_flg = 0
                                ORDER BY touroku_nichiji""", [juchu_no, j["houjin_id"]]):
        if s["shukka_no"] not in {x["shukka_no"] for x in shukka}:
            shukka.append(s)
    kin = [g["kingaku"] for g in meisai if g["kingaku"] is not None]
    skin = [g["shukka_kingaku"] for g in meisai if g["shukka_kingaku"] is not None]
    return {"juchu_no": j["juchu_no"], "houjin_cd": j["houjin_cd"], "tsuuka_cd": j["tsuuka_cd"],
            "juchusaki_kbn": j["juchusaki_kbn"], "torihikisaki_cd": j["torihikisaki_cd"], "saki_mei": j["torihikisaki_mei"],
            "gaibu_cd": j["gaibu_cd"], "aite_houjin_cd": j["aite_houjin_cd"], "kyoten_cd": j["kyoten_cd"],
            "kyoten_mei": j["kyoten_mei"], "juchu_bi": j["juchu_bi"], "kokyaku_chuumon_no": j["kokyaku_chuumon_no"],
            "bikou": j["bikou"], "joutai_kbn": j["joutai_kbn"], "shinchoku": _juchu_shinchoku(meisai),
            "kingaku": sum(kin, Decimal(0)) if kin else None, "shukka_kingaku": sum(skin, Decimal(0)) if skin else None,
            "tanka_nashi_suu": _tanka_nashi_suu(meisai),
            "keikoku": [e for g in meisai for e in g["keikoku"]], "meisai": meisai,
            "shukka": [{"shukka_no": s["shukka_no"], "joutai_kbn": s["joutai_kbn"], "shukka_nichiji": s["shukka_nichiji"]}
                       for s in shukka]}
