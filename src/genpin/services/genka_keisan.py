"""原価計算（総平均）と月次締め：受払表の金額（締めた月は保存値、締めていない月は試算）、締めの状態、締めの実行。

- 平均単価は 法人×拠点×品目×単位×工程（受払表の行のキー）×月（拠点のタイムゾーンの暦月）。
  単価＝（期首金額＋受の金額）÷（期首数量＋受の数量）。受＝受入・産出・前工程から・移動入・加工費（数量0）。
  払（投入・出荷・廃棄・次工程へ・移動出）・棚卸調整・取消の打ち消しはその単価で評価する（単価の計算には入れない）。
- 受の金額：受入＝受入単価×数量、産出＝そのロット変換の投入の金額＋加工費を産出数量（基準単位）の比で配る、
  前工程から＝払い出した行の金額、移動入＝移動出の金額（元拠点の単価）、加工費＝工数（分）÷60×賃率。
- 前工程の単価が後工程の受の金額になり、リワークで循環しうるので、月ごとに単価を反復して収束させる。
- 金額は受払の1行ごとに通貨の桁（genka.tsuuka_keta）で丸め、期末＝期首＋受−払±調整。期末の数量が0になる行の端数は
  その月の払の1つに含めて期末金額を0にし、受けた先の行の受も同じ金額にする（払の無い行は期末に残る。DESIGN_NOTES 230）。
- 取引の月は genka.shime_zumi と同じ規則（締め日時より後に登録された取引は次の締めていない月）。
- 締めは古い月から順。締めた月の金額は T_GETSUJI_SHIME_MEISAI から読み、後の取引で変わらない。
- 締めのときにロットの状態（T_GETSUJI_SHIME_LOT）も保存し、締めより後の月はそれと締めの明細を起点に、起点より後の
  受払・遷移・移動だけを読んで計算する（結果は全期間から計算したものと同じ）。
判断は docs/DESIGN_NOTES.md 108〜117・143〜147・230。
"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

from genpin.db.base import D, Database, common_insert_values, insert, iso_utc, one, parse_ts, to_local, utcnow
from . import genka
from . import ukeharai as U
from .errors import MESSAGES, GyoumuError

S_SHIME = "GENKA.GETSUJI_SHIME"
HANPUKU_JOUGEN = 200        # 単価の反復の上限（DESIGN_NOTES 111）
_KYOYOU = Decimal("1e-12")   # 収束の判定（単価の相対の差）
# 締めを止める警告（単価・賃率の欠け、収束しない）。平均単価が決まらない（TANKA_KIMARAZU）は止めない
SHIME_TOMERU = ("GENKA_TANKA_NASHI", "GENKA_CHINRITSU_NASHI", "GENKA_SHUUSOKU_SHINAI")
_UKE = ("fixed", "pair", "pool")
Z = Decimal(0)


# ---------------------------------------------------------------------------
# 月
# ---------------------------------------------------------------------------
def _tsugi(m: str) -> str:
    y, mo = int(m[:4]), int(m[5:7]) + 1
    return f"{y + (mo > 12):04d}-{(mo - 1) % 12 + 1:02d}"


def _mae(m: str) -> str:
    y, mo = int(m[:4]), int(m[5:7]) - 1
    return f"{y - (mo < 1):04d}-{(mo - 1) % 12 + 1:02d}"


def _nengetsu_check(nengetsu: str) -> str:
    if not isinstance(nengetsu, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", nengetsu):
        raise GyoumuError("NENGETSU_FUSEI", nengetsu=nengetsu)
    return nengetsu


def tsuki_kikan(nengetsu: str) -> tuple[str, str]:
    """月（'YYYY-MM'）の初日と末日（'YYYY-MM-DD'）。"""
    _nengetsu_check(nengetsu)
    y, m = int(nengetsu[:4]), int(nengetsu[5:7])
    last = [31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return f"{nengetsu}-01", f"{nengetsu}-{last:02d}"


def kikan_nengetsu(kaishi, shuuryou) -> str:
    """期間が1か月ちょうど（初日〜末日）ならその月。違えば KINGAKU_KIKAN（金額は月単位で出す）。"""
    a, b = U._kikan(kaishi, shuuryou)
    m = a[:7]
    if (a, b) != tsuki_kikan(m):
        raise GyoumuError("KINGAKU_KIKAN", kaishi=a, shuuryou=b)
    return m


def _keikoku(code: str, nengetsu: str, key: tuple | None, **detail) -> dict:
    text = MESSAGES.get(code, {}).get("text", code)
    try:
        text = text.format(**detail)
    except (KeyError, IndexError):
        pass
    return {"code": code, "level": "WARN", "message": text, "nengetsu": nengetsu, "_key": key, **detail}


# ---------------------------------------------------------------------------
# 読み込み（法人ごと）
# ---------------------------------------------------------------------------
class _Ctx:
    """法人1つ分の計算の材料。"""

    def __init__(self):
        self.houjin: dict = {}
        self.keta = 0
        self.events: list[dict] = []
        self.by_seq: dict[int, dict] = {}
        self.tz: dict = {}
        self.kyoten_cd: dict = {}
        self.closes: list[dict] = []          # 締め（古い順）
        self.wariate: list[tuple] = []         # 取引の月の判定に使う締め (月, 締め日時)。締めの実行中は仮の締めを足す
        self.month: dict[int, str] = {}        # seq → 取引の月
        self.by_month: dict[str, list] = {}
        self.ukeire: dict = {}
        self.kakouhi: dict = {}                # 工程実績ID → {'kingaku','keikoku'}
        self.henka_j: dict = {}                # 工程実績ID → 品目が変わったロット変換ID（加工費を産出に乗せる）
        self.idou_de: dict = {}                # 移動伝票ID → 移動出のイベント
        self.stored: dict[str, dict] = {}      # 締めた月 → {key: {'q': {cd}, 'a': {cd}, 'p'}}
        self.prices: dict[str, dict] = {}      # 月 → {key: 平均単価}（締めた月は保存値、試算した月は計算値）


def _base(key: tuple, retsu: str, q: Decimal, t: datetime, touroku: datetime, lot_id, lots: dict, seq: int,
          **kw) -> dict:
    """金額の計算で足す擬似のイベント（加工費、数量0の産出）。_ukeharai_events のイベントと同じ項目を持つ。"""
    lot = lots.get(lot_id) or {}
    e = {"key": key, "houjin_id": key[0], "kyoten_id": key[1], "hinmoku_id": key[2], "tani": key[3],
         "koutei_group_cd": key[4], "koutei_cd": key[5], "koutei_group_step_id": None, "retsu_cd": retsu,
         "suuryou": q, "hassei_nichiji": t, "touroku_nichiji": touroku, "lot_id": lot_id,
         "genpinhyo_no": lot.get("genpinhyo_no"), "hasseimoto_shubetsu_kbn": None, "hasseimoto_id": None,
         "hasseimoto_no": None, "ukeharai_kbn": None, "lot_ukeharai_id": None, "lot_henkan_id": None,
         "henkan_shubetsu_kbn": None, "torikeshi": False, "koutei_jisseki_id": None, "koutei_jisseki_no": None,
         "jishou_kbn": None, "idou_denpyou_id": None, "aite_kyoten_id": None, "shuppatsu_nichiji": None,
         "touchaku_nichiji": None, "saki_key": None, "bunkatsu_tougou": False, "seq": seq,
         "kingaku_nomi": True, "kotei_kingaku": None, "keikoku": None}
    e.update(kw)
    return e


def _wariate_month(ctx: _Ctx, e: dict) -> str:
    """取引の月（DESIGN_NOTES 100・114）：属する月（拠点の暦月）以降の締めで締め日時 ≥ 登録日時の最も古いもの。
    無ければ、属する月が締めてあれば次の締めていない月、締めていなければ属する月。"""
    m0 = genka.nengetsu(e["hassei_nichiji"], ctx.tz.get(e["kyoten_id"]))
    t = e["touroku_nichiji"] or e["hassei_nichiji"]
    for m, st in ctx.wariate:
        if m >= m0 and st >= t:
            return m
    if ctx.wariate and m0 <= ctx.wariate[-1][0]:
        return _tsugi(ctx.wariate[-1][0])
    return m0


async def _ctx(db: Database, houjin_id: int, kari_shime: tuple | None = None, nengetsu: str | None = None,
               toraeru: tuple | list = ()) -> _Ctx:
    """kari_shime＝(月, 締め日時)：締めの実行中に、その締めがあるものとして取引の月を決める。
    nengetsu＝求める月：その前の月までに締めがあれば、最も新しい締めの起点（月次締めロット）から、それより後の受払・
    遷移・移動だけを読んで作る（DESIGN_NOTES 144。nengetsu の月と、その後の月の結果は全期間から作ったものと同じ）。
    toraeru＝[日時]：その日時のロットの状態も取る（ctx.toraeta。月次締めで保存する）。"""
    c = _Ctx()
    c.houjin = await one(db, "SELECT houjin_id, houjin_cd, houjin_mei, kinou_tsuuka_cd FROM M_HOUJIN WHERE houjin_id = $1",
                         [houjin_id])
    c.keta = genka.tsuuka_keta(c.houjin["kinou_tsuuka_cd"])
    for r in await db.query("SELECT kyoten_id, kyoten_cd, timezone FROM M_KYOTEN"):
        c.tz[r["kyoten_id"]] = r["timezone"]
        c.kyoten_cd[r["kyoten_id"]] = r["kyoten_cd"]
    c.closes = await db.query("""SELECT getsuji_shime_id, shime_nengetsu, tsuuka_cd, shime_nichiji, shimesha
                                   FROM T_GETSUJI_SHIME WHERE houjin_id = $1 AND sakujo_flg = 0
                                  ORDER BY shime_nengetsu""", [houjin_id])
    for x in c.closes:
        x["shime_nichiji"] = parse_ts(x["shime_nichiji"])
    c.wariate = [(x["shime_nengetsu"], x["shime_nichiji"]) for x in c.closes]
    if kari_shime:
        c.wariate.append(kari_shime)
    mae = [x["shime_nengetsu"] for x in c.closes if nengetsu and x["shime_nengetsu"] < nengetsu]
    kiten = await U._kiten(db, houjin_id, mae[-1]) if mae else None
    c.kiten = kiten
    sh = await U._shori(db, houjin_id=houjin_id, kiten=kiten, toraeru=toraeru)
    events = sh["events"]
    c.toraeta = sh["toraeta"]
    lots = {r["lot_id"]: r for r in await db.query(
        "SELECT lot_id, hinmoku_id, tani, genpinhyo_no, shoyuu_houjin_id FROM T_LOT WHERE shoyuu_houjin_id = $1", [houjin_id])}
    steps = {r["koutei_group_step_id"]: r for r in await db.query(
        """SELECT s.koutei_group_step_id, g.koutei_group_cd, p.koutei_cd FROM M_KOUTEI_GROUP_STEP s
             JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = s.koutei_group_id JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id""")}
    c.ukeire = {r["ukeire_id"]: r for r in await db.query(
        "SELECT ukeire_id, ukeire_no, ukeire_tanka FROM T_UKEIRE WHERE houjin_id = $1", [houjin_id])}
    keisuu: dict[tuple, Decimal] = {}
    for r in await db.query("SELECT hinmoku_id, kijun_tani FROM M_HINMOKU WHERE houjin_id = $1", [houjin_id]):
        keisuu[(r["hinmoku_id"], r["kijun_tani"])] = Decimal(1)
    for r in await db.query("""SELECT k.hinmoku_id, k.tani, k.kansan_keisuu FROM M_HINMOKU_TANI_KANSAN k
                                 JOIN M_HINMOKU i ON i.hinmoku_id = k.hinmoku_id
                                WHERE i.houjin_id = $1 AND k.sakujo_flg = 0""", [houjin_id]):
        keisuu.setdefault((r["hinmoku_id"], r["tani"]), D(r["kansan_keisuu"]))
    c.keisuu = keisuu
    seq = len(events)

    # 品目が変わった工程実績（加工・組立・選別の変換に産出がある）＝加工費を産出に乗せる。無い変換は数量0の産出を足す
    groups: dict[int, list] = {}
    for e in events:
        if e["lot_henkan_id"] and e["retsu_cd"] in ("TOUNYUU", "SANSHUTSU", "BUNKATSU"):
            groups.setdefault(e["lot_henkan_id"], []).append(e)
    # 工程実績（加工費）。起点から作るときは、起点より後に完了・取消したもの、締めの後に登録・変更したもの、イベントに出るもの
    ev_j = U.int_array(sorted({e["koutei_jisseki_id"] for e in events if e["koutei_jisseki_id"]}))
    shibori = "" if kiten is None else """
              AND (j.kanryou_nichiji >= $2 OR GREATEST(j.touroku_nichiji, j.koushin_nichiji) > $3
                   OR j.koutei_jisseki_id = ANY($4::bigint[])
                   OR EXISTS (SELECT 1 FROM T_LOT_KOUTEI_RIREKI r WHERE r.koutei_jisseki_id = j.koutei_jisseki_id
                                 AND r.jishou_kbn IN ('COMPLETE', 'CANCEL') AND r.sakujo_flg = 0
                                 AND (r.hassei_nichiji >= $2 OR GREATEST(r.touroku_nichiji, r.koushin_nichiji) > $3)))"""
    jisseki = {r["koutei_jisseki_id"]: r for r in await db.query(
        """SELECT j.koutei_jisseki_id, j.koutei_jisseki_no, j.lot_id, j.koutei_group_step_id, j.jisshi_kyoten_id,
                  j.sagyouku_id, s.sagyouku_cd, j.kanryou_nichiji, j.joutai_kbn, j.koushin_nichiji,
                  COALESCE((SELECT sum(w.kousuu_fun) FROM T_KOUTEI_JISSEKI_SAGYOUSHA w
                             WHERE w.koutei_jisseki_id = j.koutei_jisseki_id AND w.sakujo_flg = 0), 0) AS fun
             FROM T_KOUTEI_JISSEKI j LEFT JOIN M_SAGYOUKU s ON s.sagyouku_id = j.sagyouku_id
            WHERE j.houjin_id = $1 AND j.kanryou_nichiji IS NOT NULL AND j.joutai_kbn IN ('DONE', 'CANCELLED')
              AND j.sakujo_flg = 0""" + shibori + " ORDER BY j.kanryou_nichiji, j.koutei_jisseki_id",
        [houjin_id] + ([] if kiten is None else [kiten["t"], kiten["snap"], ev_j]))}
    jids = U.int_array(sorted(jisseki))
    targets: dict[int, list] = {}
    for r in await db.query("""SELECT x.koutei_jisseki_id, x.lot_id, x.suuryou FROM T_KOUTEI_JISSEKI_LOT x
                                WHERE x.koutei_jisseki_id = ANY($1::bigint[]) AND x.yakuwari_kbn = 'TARGET'
                                  AND x.sakujo_flg = 0
                                ORDER BY x.koutei_jisseki_lot_id""", [jids]):
        targets.setdefault(r["koutei_jisseki_id"], []).append(r)
    rireki: dict[tuple, dict] = {}
    for r in await db.query("""SELECT koutei_jisseki_id, jishou_kbn, max(hassei_nichiji) AS t, max(touroku_nichiji) AS tr
                                 FROM T_LOT_KOUTEI_RIREKI WHERE koutei_jisseki_id = ANY($1::bigint[])
                                  AND jishou_kbn IN ('COMPLETE', 'CANCEL') AND sakujo_flg = 0
                                GROUP BY koutei_jisseki_id, jishou_kbn""", [jids]):
        rireki[(r["koutei_jisseki_id"], r["jishou_kbn"])] = r
    if kiten is not None:
        # 品目が変わった工程実績は、起点より前の変換（イベントに無い）も見る（全期間から作ったときと同じ判定。最初の変換）
        for r in await db.query("""SELECT h.koutei_jisseki_id, h.lot_henkan_id FROM T_LOT_HENKAN h
                                     JOIN T_LOT_UKEHARAI u ON u.hasseimoto_shubetsu_kbn = 'LOT_HENKAN'
                                      AND u.hasseimoto_id = h.lot_henkan_id AND u.sakujo_flg = 0
                                    WHERE h.koutei_jisseki_id = ANY($1::bigint[]) AND u.shoyuu_houjin_id = $2
                                      AND h.henkan_shubetsu_kbn NOT IN ('SPLIT', 'MERGE')
                                      AND h.torikeshi_taishou_lot_henkan_id IS NULL
                                      AND u.ukeharai_kbn = 'OUTPUT' AND u.zougen_suuryou <> 0
                                    GROUP BY h.koutei_jisseki_id, h.lot_henkan_id
                                    ORDER BY min(u.hassei_nichiji), min(u.lot_ukeharai_id)""",
                                 [U.int_array(sorted(set(jisseki) | {e["koutei_jisseki_id"] for e in events
                                                                     if e["koutei_jisseki_id"]})), houjin_id]):
            c.henka_j.setdefault(r["koutei_jisseki_id"], r["lot_henkan_id"])

    def step_key(j: dict, lot_id: int) -> tuple:
        lot = lots.get(lot_id) or {}
        g = steps.get(j["koutei_group_step_id"]) or {}
        return (houjin_id, j["jisshi_kyoten_id"], lot.get("hinmoku_id"), lot.get("tani"), g.get("koutei_group_cd", ""),
                g.get("koutei_cd", ""))

    gen: list[dict] = []
    for h, g in groups.items():
        if g[0]["henkan_shubetsu_kbn"] in ("SPLIT", "MERGE"):
            continue
        if any(e["retsu_cd"] == "SANSHUTSU" for e in g):
            if not g[0]["torikeshi"] and g[0]["koutei_jisseki_id"]:
                c.henka_j.setdefault(g[0]["koutei_jisseki_id"], h)
            continue
        j = jisseki.get(g[0]["koutei_jisseki_id"])
        lot_id = j["lot_id"] if j else g[0]["lot_id"]
        key = step_key(j, lot_id) if j else g[0]["key"]
        f = g[0]
        gen.append(_base(key, "SANSHUTSU", Z, f["hassei_nichiji"], f["touroku_nichiji"], lot_id, lots, seq,
                         hasseimoto_shubetsu_kbn="LOT_HENKAN", hasseimoto_id=h, hasseimoto_no=f["hasseimoto_no"],
                         lot_henkan_id=h, henkan_shubetsu_kbn=f["henkan_shubetsu_kbn"], torikeshi=f["torikeshi"],
                         koutei_jisseki_id=f["koutei_jisseki_id"], koutei_jisseki_no=f["koutei_jisseki_no"],
                         koutei_group_step_id=j["koutei_group_step_id"] if j else None))
        seq += 1

    # 加工費（工数（分）÷60×賃率。賃率は実施拠点×作業区×完了日（拠点の暦日）に有効なもの）
    cache: dict[tuple, dict | None] = {}
    for jid, j in jisseki.items():
        fun = D(j["fun"])
        tz = c.tz.get(j["jisshi_kyoten_id"])
        t1 = parse_ts(j["kanryou_nichiji"])
        hi = to_local(t1, tz).date().isoformat()
        kake = None
        kingaku = Z
        if fun > 0:
            cr = None
            if j["sagyouku_id"]:
                ck = (j["jisshi_kyoten_id"], j["sagyouku_id"], hi)
                if ck not in cache:
                    cache[ck] = await genka.chinritsu(db, sagyouku_id=j["sagyouku_id"], kyoten_id=j["jisshi_kyoten_id"],
                                                      hizuke=hi)
                cr = cache[ck]
            if cr is None:
                kake = {"koutei_jisseki_no": j["koutei_jisseki_no"], "kyoten_cd": c.kyoten_cd.get(j["jisshi_kyoten_id"]),
                        "sagyouku_cd": j["sagyouku_cd"] or "（なし）", "hizuke": hi}
            else:
                kingaku = genka.kingaku_marume(genka.kakouhi(fun, cr["chinritsu"]), c.keta)
        c.kakouhi[jid] = {"kingaku": kingaku, "keikoku": kake}
        if jid in c.henka_j or (kingaku == 0 and not kake):
            continue
        # 品目が変わらない工程：その工程の行の受に「加工費」（対象が複数なら対象数量の比で配る）
        tg = targets.get(jid) or [{"lot_id": j["lot_id"], "suuryou": Decimal(1)}]
        w = [max(D(x["suuryou"]), Z) for x in tg]
        tot = sum(w, Z)
        parts, rest = [], kingaku
        for i, x in enumerate(tg):
            a = rest if i == len(tg) - 1 else (genka.kingaku_marume(kingaku * w[i] / tot, c.keta) if tot else Z)
            rest -= a
            parts.append((x["lot_id"], a))
        comp = rireki.get((jid, "COMPLETE"))
        touroku = parse_ts(comp["tr"]) if comp else parse_ts(j["koushin_nichiji"])
        src = {"hasseimoto_shubetsu_kbn": "KOUTEI_JISSEKI", "hasseimoto_id": jid, "hasseimoto_no": j["koutei_jisseki_no"],
               "koutei_jisseki_id": jid, "koutei_jisseki_no": j["koutei_jisseki_no"],
               "koutei_group_step_id": j["koutei_group_step_id"]}
        for i, (lid, a) in enumerate(parts):
            gen.append(_base(step_key(j, lid), "KAKOUHI", Z, t1, touroku, lid, lots, seq, kotei_kingaku=a,
                             keikoku=kake if i == 0 else None, **src))
            seq += 1
        cn = rireki.get((jid, "CANCEL"))
        if j["joutai_kbn"] == "CANCELLED" and cn:
            for lid, a in parts:   # 完了の取消：同じ行から加工費を戻す
                gen.append(_base(step_key(j, lid), "KAKOUHI", Z, parse_ts(cn["t"]), parse_ts(cn["tr"]), lid, lots, seq,
                                 kotei_kingaku=-a, torikeshi=True, **src))
                seq += 1
    for e in events:
        e.setdefault("kingaku_nomi", False)
        e.setdefault("kotei_kingaku", None)
        e.setdefault("keikoku", None)
    c.events = sorted(events + gen, key=lambda e: (e["hassei_nichiji"], e["seq"]))
    c.by_seq = {e["seq"]: e for e in c.events}
    for e in sh["kiten_de"]:     # 起点で輸送中のロットの移動出（取引の月は締めたときに決めた月）
        c.idou_de[e["idou_denpyou_id"]] = e
        c.month[e["seq"]] = e["yusou_nengetsu"] or _wariate_month(c, e)
    for e in c.events:
        if e["retsu_cd"] == "IDOU_DE":
            c.idou_de[e["idou_denpyou_id"]] = e
        m = _wariate_month(c, e)
        c.month[e["seq"]] = m
        c.by_month.setdefault(m, []).append(e)
    # 締めた月の保存値
    if c.closes:
        ids = {x["getsuji_shime_id"]: x["shime_nengetsu"] for x in c.closes}
        for r in await db.query("""SELECT getsuji_shime_id, kyoten_id, hinmoku_id, tani, koutei_group_cd, koutei_cd, retsu_cd,
                                          suuryou, kingaku, heikin_tanka FROM T_GETSUJI_SHIME_MEISAI
                                    WHERE getsuji_shime_id = ANY($1::bigint[]) AND sakujo_flg = 0
                                    ORDER BY getsuji_shime_meisai_id""",
                                 ["{" + ",".join(str(i) for i in ids) + "}"]):
            m = ids[r["getsuji_shime_id"]]
            key = (houjin_id, r["kyoten_id"], r["hinmoku_id"], r["tani"], r["koutei_group_cd"], r["koutei_cd"])
            row = c.stored.setdefault(m, {}).setdefault(key, _empty_row())
            row["q"][r["retsu_cd"]] = D(r["suuryou"])
            row["a"][r["retsu_cd"]] = D(r["kingaku"])
            if r["heikin_tanka"] is not None:
                row["p"] = D(r["heikin_tanka"])
        for m, rows in c.stored.items():
            c.prices[m] = {k: v["p"] for k, v in rows.items() if v["p"] is not None}
    return c


def _empty_row() -> dict:
    return {"q": {cd: Z for cd in U.RETSU_BY_CD}, "a": {cd: Z for cd in U.RETSU_BY_CD}, "p": None, "ugoki": False,
            "keikoku": []}


# ---------------------------------------------------------------------------
# 1か月の計算
# ---------------------------------------------------------------------------
def _kako_tanka(ctx: _Ctx, m: str, key: tuple) -> Decimal | None:
    """m より前の月で、その行の最も新しい平均単価（締めた月の保存値か試算した値）。"""
    for mm in sorted((x for x in ctx.prices if x < m), reverse=True):
        p = ctx.prices[mm].get(key)
        if p is not None:
            return p
    return None


def _hasuu_yose(evs: list, kind: dict, amt: dict, kishu: dict, keys: list, tsui_harai: set,
             nozoku: set, uke_kingaku) -> None:
    """期末の数量が0になる行に残った金額（払を1行ずつ丸めた端数）を、その月の払の1つに含めて期末金額を0にする
    （DESIGN_NOTES 230）。含める払＝その行の、平均単価で評価した払の列（投入・出荷・廃棄・次工程へ・移動出）で数量が負の
    受払のうち、金額の絶対値が最も大きいもの（同じなら時系列で先のもの）。次工程へ・移動出は、受ける側（前工程から・移動入）が
    同じ月にあるもの（tsui_harai）だけ（月をまたぐ移動は翌月に元の行の単価で評価するため）。含めた後に受（振替・移動・産出）を
    作り直し、受けた先の行も数量0なら同じ規則で寄せる（反復。循環して収まらなければ上限で止め、残りは期末に残す）。
    払の無い行・nozoku の行（締めた月の再現で、保存した期末金額が0でない行）は寄せない。数量・平均単価は変えない。"""
    harai_retsu = {cd for cd, r in U.RETSU_BY_CD.items() if r["gawa"] == "HARAI"}
    by_key: dict[tuple, list] = {}
    for e in evs:
        by_key.setdefault(e["key"], []).append(e)
    kouho: dict[tuple, list] = {}
    for k, es in by_key.items():
        kouho[k] = [e for e in es if kind[e["seq"]] == "heikin" and e["retsu_cd"] in harai_retsu and e["suuryou"] < 0
                    and (e["retsu_cd"] not in ("KOUTEI_E", "IDOU_DE") or e["seq"] in tsui_harai)]
    zan_q = {k: kishu.get(k, (Z, Z))[0] + sum((e["suuryou"] for e in by_key.get(k, [])), Z) for k in keys}
    for _it in range(HANPUKU_JOUGEN):
        yoseta = False
        for k in keys:
            if zan_q[k] != 0 or k in nozoku or not kouho.get(k):
                continue
            zan = kishu.get(k, (Z, Z))[1] + sum((amt[e["seq"]] for e in by_key.get(k, [])), Z)
            if zan == 0:
                continue
            e = max(kouho[k], key=lambda x: abs(amt[x["seq"]]))   # max は同じ値なら先のもの（evs は時系列）
            amt[e["seq"]] -= zan
            yoseta = True
        if not yoseta:
            return
        uke_kingaku()


def _tsuki(ctx: _Ctx, M: str, kishu: dict, kotei_tanka: dict | None = None, hasuu_nozoku: set | frozenset = frozenset()
           ) -> dict:
    """月 M の総平均。kishu＝{key: (数量, 金額)}。kotei_tanka を渡すとその単価で評価する（締めた月の明細の再現）。
    期末の数量が0になる行の端数はその月の払に含める（_hasuu_yose。hasuu_nozoku の行は除く）。

    戻り値: {'rows': {key: 行}, 'kingaku': {seq: 金額}, 'evs': [イベント], 'tanka': {key: 単価},
             'keikoku': [..], 'shuusoku': bool}
    """
    keta = ctx.keta
    rnd = lambda x: genka.kingaku_marume(x, keta)  # noqa: E731
    evs = ctx.by_month.get(M, [])
    kind: dict[int, str] = {}
    fixed: dict[int, Decimal] = {}
    pair_src: dict[int, dict] = {}
    pool_of: dict[int, int] = {}
    pool_in: dict[int, list] = {}
    pool_out: dict[int, list] = {}
    pool_fix: dict[int, Decimal] = {}
    warn: list[dict] = []

    groups: dict[int, list] = {}
    for e in evs:
        if e["lot_henkan_id"] and e["retsu_cd"] in ("TOUNYUU", "SANSHUTSU", "BUNKATSU"):
            groups.setdefault(e["lot_henkan_id"], []).append(e)
    for h, g in groups.items():
        real = [e for e in g if not e["kingaku_nomi"]]
        tk = g[0]["torikeshi"]
        if g[0]["henkan_shubetsu_kbn"] in ("SPLIT", "MERGE"):
            if len({e["key"] for e in real}) <= 1:      # 同じ行の分割・統合＝相殺（金額0）
                for e in g:
                    kind[e["seq"]] = "sousai"
                continue
            for e in g:
                if tk or e["suuryou"] < 0:
                    kind[e["seq"]] = "heikin"
                    if not tk:
                        pool_in.setdefault(h, []).append(e)
                else:
                    kind[e["seq"]] = "pool"
                    pool_of[e["seq"]] = h
                    pool_out.setdefault(h, []).append(e)
            continue
        outs = [e for e in real if e["retsu_cd"] == "SANSHUTSU"]
        if outs and tk:            # 産出のある変換の取消：打ち消しはすべて平均単価
            for e in g:
                kind[e["seq"]] = "heikin"
            continue
        for e in g:
            if e["retsu_cd"] == "SANSHUTSU":
                kind[e["seq"]] = "pool"
                pool_of[e["seq"]] = h
                pool_out.setdefault(h, []).append(e)
            else:
                kind[e["seq"]] = "heikin"
                pool_in.setdefault(h, []).append(e)
        jid = g[0]["koutei_jisseki_id"]
        if outs and jid and ctx.henka_j.get(jid) == h:
            k = ctx.kakouhi.get(jid) or {}
            pool_fix[h] = k.get("kingaku", Z)
            if k.get("keikoku"):
                warn.append(_keikoku("GENKA_CHINRITSU_NASHI", M, outs[0]["key"], **k["keikoku"]))
    for e in evs:
        s = e["seq"]
        if s in kind:
            continue
        r = e["retsu_cd"]
        if r == "UKEIRE":
            kind[s] = "fixed"
            u = ctx.ukeire.get(e["hasseimoto_id"]) if e["hasseimoto_shubetsu_kbn"] in ("UKEIRE", "UKEIRE_TORIKESHI") else None
            if u and u["ukeire_tanka"] is not None:
                fixed[s] = rnd(D(u["ukeire_tanka"]) * e["suuryou"])
            elif e["hasseimoto_shubetsu_kbn"] == "UKEIRE_TORIKESHI":
                fixed[s] = Z   # 受入の取消は受入と同じ単価で打ち消す。単価が無ければ0円（警告は受入の行に出る。DESIGN_NOTES 224）
            else:
                fixed[s] = Z
                warn.append(_keikoku("GENKA_TANKA_NASHI", M, e["key"], ukeire_no=(u or {}).get("ukeire_no") or e["hasseimoto_no"],
                                     genpinhyo_no=e["genpinhyo_no"]))
        elif r == "KAKOUHI":
            kind[s] = "fixed"
            fixed[s] = e["kotei_kingaku"] or Z
            if e["keikoku"]:
                warn.append(_keikoku("GENKA_CHINRITSU_NASHI", M, e["key"], **e["keikoku"]))
        elif r == "SANSHUTSU":   # 現品票の発行（仕掛開始）の産出＝0円（DESIGN_NOTES 109）
            kind[s] = "fixed"
            fixed[s] = Z
        elif r in ("KOUTEI_KARA", "IDOU_IRI"):
            src = ctx.by_seq.get(s - 1) if r == "KOUTEI_KARA" else ctx.idou_de.get(e["idou_denpyou_id"])
            if r == "KOUTEI_KARA" and (src is None or src["retsu_cd"] != "KOUTEI_E" or src["lot_id"] != e["lot_id"]):
                src = None
            kind[s] = "pair"
            if src is not None and ctx.month.get(src["seq"]) == M:
                pair_src[s] = src
            else:   # 前の月に払い出したもの（月をまたぐ輸送）＝その月の元の行の単価
                p = ctx.prices.get(ctx.month.get(src["seq"]) if src else None, {}).get(src["key"]) if src else None
                fixed[s] = rnd((p or Z) * e["suuryou"])
        elif r == "BUNKATSU":
            kind[s] = "sousai"
        else:
            kind[s] = "heikin"

    keys: list[tuple] = []
    seen = set()
    for e in evs:
        if e["key"] not in seen:
            seen.add(e["key"])
            keys.append(e["key"])
    for k in kishu:
        if k not in seen:
            seen.add(k)
            keys.append(k)
    recv: dict[tuple, list] = {}
    for e in evs:
        if kind[e["seq"]] in _UKE:
            recv.setdefault(e["key"], []).append(e)
    base_w = {}
    for h, outs in pool_out.items():
        for e in outs:
            base_w[e["seq"]] = e["suuryou"] * ctx.keisuu.get((e["hinmoku_id"], e["tani"]), Decimal(1))
    W = {h: sum((base_w[e["seq"]] for e in outs), Z) for h, outs in pool_out.items()}

    shuusoku = True
    if kotei_tanka is not None:
        p = {k: kotei_tanka.get(k) for k in keys}
    else:
        fb = {k: _kako_tanka(ctx, M, k) for k in keys}
        p = {k: fb[k] if fb[k] is not None else Z for k in keys}

        def pool_val(h):
            return pool_fix.get(h, Z) + sum(((-i["suuryou"]) * (p.get(i["key"]) or Z) for i in pool_in.get(h, [])), Z)

        def lin(e):
            s = e["seq"]
            if s in fixed:
                return fixed[s]
            if s in pair_src:
                src = pair_src[s]
                return -src["suuryou"] * (p.get(src["key"]) or Z)
            h = pool_of[s]
            v = pool_val(h)
            return v * base_w[s] / W[h] if W.get(h) else v

        shuusoku = False
        for _it in range(HANPUKU_JOUGEN):
            changed = False
            for k in keys:
                num, den = kishu.get(k, (Z, Z))[1], kishu.get(k, (Z, Z))[0]
                for e in recv.get(k, []):
                    den += e["suuryou"]
                    num += lin(e)
                new = num / den if den > 0 else fb[k]
                old = p.get(k)
                if new != old and (new is None or old is None or abs(new - old) > _KYOYOU * max(Decimal(1), abs(new))):
                    changed = True
                p[k] = new
            if not changed:
                shuusoku = True
                break
        if not shuusoku:
            warn.append(_keikoku("GENKA_SHUUSOKU_SHINAI", M, None, kaisuu=HANPUKU_JOUGEN))
    tanka = {k: (genka.tanka_marume(v) if v is not None else None) for k, v in p.items()}

    # 1行ごとの金額（払＝単価×数量を丸める → 受は払った金額・投入の合計を配る）
    amt: dict[int, Decimal] = {}
    kimaranai = set()
    for e in evs:
        s, kd = e["seq"], kind[e["seq"]]
        if kd == "heikin":
            t = tanka.get(e["key"])
            if t is None:
                kimaranai.add(e["key"])
            amt[s] = rnd((t or Z) * e["suuryou"])
        elif kd == "sousai":
            amt[s] = Z
        elif s in fixed:
            amt[s] = fixed[s]

    def uke_kingaku():
        """受（振替・移動の対、産出）の金額を、払った行の金額・投入の合計から作る（何度呼んでも同じ）。"""
        for e in evs:
            s = e["seq"]
            if s in pair_src:
                amt[s] = -amt[pair_src[s]["seq"]]
        for h, outs in pool_out.items():
            pv = pool_fix.get(h, Z) + sum((-amt[i["seq"]] for i in pool_in.get(h, [])), Z)
            rest = pv
            for i, e in enumerate(outs):
                if i == len(outs) - 1:
                    a = rest
                else:
                    a = rnd(pv * base_w[e["seq"]] / W[h]) if W[h] else Z
                rest -= a
                amt[e["seq"]] = a

    uke_kingaku()
    _hasuu_yose(evs, kind, amt, kishu, keys, {v["seq"] for v in pair_src.values()}, hasuu_nozoku, uke_kingaku)
    for k in kimaranai:
        warn.append(_keikoku("GENKA_TANKA_KIMARAZU", M, k))

    rows: dict[tuple, dict] = {}
    for k in keys:
        r = rows[k] = _empty_row()
        q0, a0 = kishu.get(k, (Z, Z))
        r["q"]["KISHU"], r["a"]["KISHU"] = q0, a0
        r["p"] = tanka.get(k)
    for e in evs:
        r = rows[e["key"]]
        f = U.RETSU_BY_CD[e["retsu_cd"]]["fugou"]
        r["q"][e["retsu_cd"]] += f * e["suuryou"]
        r["a"][e["retsu_cd"]] += f * amt[e["seq"]]
        r["ugoki"] = True
    # 輸送中（月末に移動中のもの。移動出の金額＝元拠点の単価で）
    for de in ctx.idou_de.values():
        md = ctx.month.get(de["seq"])
        if md is None or md > M:
            continue
        tgt = _iri_month(ctx, de)
        if tgt is not None and tgt <= M:
            continue
        if md == M:
            a = -amt[de["seq"]]
        else:
            a = -rnd((ctx.prices.get(md, {}).get(de["key"]) or Z) * de["suuryou"])
        r = rows.get(de["saki_key"])
        if r is None:
            r = rows[de["saki_key"]] = _empty_row()
            r["p"] = tanka.get(de["saki_key"])
        r["q"]["YUSOUCHUU"] += -de["suuryou"]
        r["a"]["YUSOUCHUU"] += a
    for r in rows.values():
        r["q"]["KIMATSU"] = U.kimatsu_keisan(r["q"]["KISHU"], r["q"])
        r["a"]["KIMATSU"] = U.kimatsu_keisan(r["a"]["KISHU"], r["a"])
    for w in warn:
        if w["_key"] in rows:
            rows[w["_key"]]["keikoku"].append(w)
    return {"rows": rows, "kingaku": amt, "evs": evs, "tanka": tanka, "keikoku": warn, "shuusoku": shuusoku}


def _iri_month(ctx: _Ctx, de: dict) -> str | None:
    """移動出に対になる移動入の取引の月（まだ着いていなければ None）。"""
    if not hasattr(ctx, "_iri"):
        ctx._iri = {e["idou_denpyou_id"]: ctx.month[e["seq"]] for e in ctx.events if e["retsu_cd"] == "IDOU_IRI"}
    return ctx._iri.get(de["idou_denpyou_id"])


def _kimatsu(rows: dict) -> dict:
    return {k: (r["q"]["KIMATSU"], r["a"]["KIMATSU"]) for k, r in rows.items()
            if r["q"]["KIMATSU"] != 0 or r["a"]["KIMATSU"] != 0}


def _saisho(ctx: _Ctx) -> str | None:
    return min(ctx.month.values()) if ctx.month else None


def _kekka(ctx: _Ctx, M: str) -> dict:
    """月 M の結果。締めた月は保存値（明細は保存した単価で再現）、締めていない月は前の締めから試算でつなぐ。

    戻り値: _tsuki の戻り値 ＋ {'shisan': bool, 'shime': 締めの行 or None}
    """
    closed = {x["shime_nengetsu"]: x for x in ctx.closes}
    if M in closed:
        prev = _mae(M)
        kishu = {k: (r["q"]["KIMATSU"], r["a"]["KIMATSU"]) for k, r in ctx.stored.get(prev, {}).items()}
        # 端数を寄せる規則（DESIGN_NOTES 230）より前に締めた月は、期末に端数が残っている。その行は寄せずに再現する
        nozoku = {k for k, v in ctx.stored.get(M, {}).items() if v["a"]["KIMATSU"] != 0}
        res = _tsuki(ctx, M, kishu, kotei_tanka=ctx.prices.get(M, {}), hasuu_nozoku=nozoku)
        rows = {}
        for k, v in ctx.stored.get(M, {}).items():
            r = _empty_row()
            r["q"].update(v["q"])
            r["a"].update(v["a"])
            r["p"] = v["p"]
            r["ugoki"] = any(v["q"].get(cd) or v["a"].get(cd) for cd in U.DOUKI_RETSU)
            rows[k] = r
        res.update({"rows": rows, "keikoku": [], "shuusoku": True, "shisan": False, "shime": closed[M]})
        return res
    if ctx.closes:
        S = _tsugi(ctx.closes[-1]["shime_nengetsu"])
        last = ctx.closes[-1]["shime_nengetsu"]
        kishu = {k: (r["q"]["KIMATSU"], r["a"]["KIMATSU"]) for k, r in ctx.stored.get(last, {}).items()
                 if r["q"]["KIMATSU"] != 0 or r["a"]["KIMATSU"] != 0}
    else:
        S = _saisho(ctx) or M
        kishu = {}
    if M < S:   # 取引より前で締めていない月
        res = _tsuki(ctx, M, {}, kotei_tanka={})
        res.update({"shisan": True, "shime": None})
        return res
    m = S
    while True:
        res = _tsuki(ctx, m, kishu)
        ctx.prices[m] = {k: v for k, v in res["tanka"].items() if v is not None}
        if m == M:
            break
        kishu = _kimatsu(res["rows"])
        m = _tsugi(m)
    res.update({"shisan": True, "shime": None})
    return res


# ---------------------------------------------------------------------------
# 公開
# ---------------------------------------------------------------------------
async def _houjin(db: Database, houjin_cd: str) -> dict:
    h = await one(db, "SELECT houjin_id, houjin_cd, houjin_mei, kinou_tsuuka_cd FROM M_HOUJIN WHERE houjin_cd = $1 "
                      "AND sakujo_flg = 0", [houjin_cd])
    if not h:
        raise GyoumuError("MASTER_NASHI", taishou="法人", cd=houjin_cd)
    return h


def _out_keikoku(w: dict, m: dict) -> dict:
    out = {k: v for k, v in w.items() if k != "_key"}
    out["key"] = {c: v for c, v in U._gyou_namae(w["_key"], m).items() if c in U._KEY_COLS} if w["_key"] else None
    return out


def _gyou(key: tuple, r: dict, m: dict, tsuuka: str, shisan: bool) -> dict:
    n = U._gyou_namae(key, m)
    return {"_key": key, "key": {c: n[c] for c in U._KEY_COLS}, **n,
            "suuryou": dict(r["q"]), "kingaku": dict(r["a"]),
            "kishu_zan": r["q"]["KISHU"], "kimatsu_zan": r["q"]["KIMATSU"], "yusouchuu": r["q"]["YUSOUCHUU"],
            "kishu_kingaku": r["a"]["KISHU"], "kimatsu_kingaku": r["a"]["KIMATSU"],
            "yusouchuu_kingaku": r["a"]["YUSOUCHUU"], "heikin_tanka": r["p"], "tsuuka_cd": tsuuka, "shisan": shisan,
            "keikoku": [_out_keikoku(w, m) for w in r["keikoku"]]}


async def _kingaku(db: Database, houjin_id: int, nengetsu: str, m: dict | None = None) -> dict:
    """kingaku_hyou・ukeharai の金額の共通部分。rows（内部の行のキー '_key' つき、全行）と res（_kekka）を返す。"""
    ctx = await _ctx(db, houjin_id, nengetsu=nengetsu)
    res = _kekka(ctx, nengetsu)
    m = m or await U._meishou(db)
    tsuuka = res["shime"]["tsuuka_cd"] if res["shime"] else ctx.houjin["kinou_tsuuka_cd"]
    rows = []
    for key, r in res["rows"].items():
        if not (r["ugoki"] or any(r["q"][c] or r["a"][c] for c in ("KISHU", "KIMATSU", "YUSOUCHUU"))):
            continue
        rows.append(_gyou(key, r, m, tsuuka, res["shisan"]))
    rows.sort(key=U._sort_key)
    return {"ctx": ctx, "res": res, "rows": rows, "m": m, "tsuuka_cd": tsuuka}


async def kingaku_hyou(db: Database, *, houjin_cd: str, nengetsu: str, kyoten_cd: str | None = None,
                       itm_cd: str | None = None) -> dict:
    """月の受払表の金額（総平均）。締めた月は月次締めの保存値、締めていない月はその場の試算（shisan=True）と警告。

    行は受払表（ukeharai.ukeharai_hyou）と同じキー。数量も「取引の月」（締め日時より後に登録された取引を次の締めて
    いない月に入れたもの）で数えるので、日で数える受払表と違うことがある（DESIGN_NOTES 114）。
    引数: nengetsu＝'YYYY-MM'（拠点のタイムゾーンでの暦月）。kyoten_cd・itm_cd で絞る
    戻り値: {'houjin_cd','nengetsu','kaishi','shuuryou','tsuuka_cd'（締めた月は締めたときの通貨）,'keta'（金額の小数の桁）,
             'shisan': bool（締めていない月）,'shime_nichiji'（ISO・締めていなければ None）,'shimesha',
             'retsu': ukeharai.retsu_teigi(),'kingaku_retsu': ukeharai.retsu_teigi(kingaku=True),
             'rows': [{ukeharai_hyou の行の項目 ＋ 'kingaku': {列キー: Decimal}（払は正の数）,'kishu_kingaku','kimatsu_kingaku',
                       'yusouchuu_kingaku','heikin_tanka': Decimal|None（その月の総平均。決まらなければ None）,
                       'tsuuka_cd','shisan','keikoku': [警告]}],
             'keikoku': [{'code','level'='WARN','message','nengetsu','key'（行のキー or None）, 'ukeire_no' や
                          'koutei_jisseki_no' など}]（試算だけ。締めた月は空）}
      警告: GENKA_TANKA_NASHI（受入単価が無い→0円）、GENKA_CHINRITSU_NASHI（賃率が無い→加工費0円）、
            GENKA_TANKA_KIMARAZU（受の数量が無く平均単価が決まらない→0円）、GENKA_SHUUSOKU_SHINAI（反復が収束しない）
    例外: NENGETSU_FUSEI、MASTER_NASHI（法人）
    """
    _nengetsu_check(nengetsu)
    h = await _houjin(db, houjin_cd)
    k = await _kingaku(db, h["houjin_id"], nengetsu)
    res, m = k["res"], k["m"]
    rows = [r for r in k["rows"] if (not kyoten_cd or r["kyoten_cd"] == kyoten_cd) and (not itm_cd or r["itm_cd"] == itm_cd)]
    a, b = tsuki_kikan(nengetsu)
    s = res["shime"]
    return {"houjin_cd": houjin_cd, "nengetsu": nengetsu, "kaishi": a, "shuuryou": b, "tsuuka_cd": k["tsuuka_cd"],
            "keta": genka.tsuuka_keta(k["tsuuka_cd"]), "shisan": res["shisan"],
            "shime_nichiji": iso_utc(s["shime_nichiji"]) if s else None, "shimesha": s["shimesha"] if s else None,
            "retsu": U.retsu_teigi(), "kingaku_retsu": U.retsu_teigi(kingaku=True),
            "rows": [{x: v for x, v in r.items() if x != "_key"} for r in rows],
            "keikoku": [_out_keikoku(w, m) for w in res["keikoku"]]}


async def _hyou_kingaku(db: Database, *, houjin_cd: str | None, kyoten_cd: str | None, itm_cd: str | None,
                        nengetsu: str) -> dict:
    """ukeharai_hyou・ukeharai_csv の kingaku=True。法人を省けば全法人（行の通貨は法人ごと）。rows は '_key' つき。"""
    _nengetsu_check(nengetsu)
    if houjin_cd:
        hs = [(await _houjin(db, houjin_cd))["houjin_id"]]
    else:
        hs = [r["houjin_id"] for r in await db.query("SELECT houjin_id FROM M_HOUJIN WHERE sakujo_flg = 0 ORDER BY houjin_cd")]
    m = await U._meishou(db)
    rows, keikoku, res_by, shisan = [], [], {}, False
    for hid in hs:
        k = await _kingaku(db, hid, nengetsu, m)
        res_by[hid] = k["res"]
        shisan = shisan or k["res"]["shisan"]
        rows += [r for r in k["rows"] if (not kyoten_cd or r["kyoten_cd"] == kyoten_cd) and (not itm_cd or r["itm_cd"] == itm_cd)]
        keikoku += [_out_keikoku(w, m) for w in k["res"]["keikoku"]]
    rows.sort(key=U._sort_key)
    a, b = tsuki_kikan(nengetsu)
    return {"kaishi": a, "shuuryou": b, "nengetsu": nengetsu, "retsu": U.retsu_teigi(),
            "kingaku_retsu": U.retsu_teigi(kingaku=True), "rows": rows, "shisan": shisan, "keikoku": keikoku,
            "res": res_by, "m": m}


def _meisai_kingaku(res: dict, key: tuple, kishu_kingaku: Decimal) -> list[tuple[dict, Decimal, Decimal]]:
    """行の月の明細（イベント, 金額, 金額の残高）。時系列。"""
    out = []
    zan = kishu_kingaku
    for e in sorted((x for x in res["evs"] if x["key"] == key), key=lambda x: (x["hassei_nichiji"], x["seq"])):
        a = res["kingaku"].get(e["seq"], Z)
        zan += a
        out.append((e, a, zan))
    return out


async def kingaku_meisai(db: Database, *, kyoten_cd: str, itm_cd: str, sub1: str = "", sub2: str = "", sub3: str = "",
                         tani: str | None = None, koutei_group_cd: str = "", koutei_cd: str = "",
                         houjin_cd: str | None = None, nengetsu: str) -> dict:
    """受払表の1行の月の明細（数量と金額）。行のキーは kingaku_hyou の rows[].key をそのまま渡す。

    取引の月（DESIGN_NOTES 114）で月 nengetsu に入る受払を時系列で出す。加工費（数量0・金額だけ）と、
    部材だけを使った加工の産出（数量0・投入した部材の金額）も行として出す。
    締めた月は保存した平均単価で1行ごとの金額を再現する（期首・期末・列の合計は保存値。締めた期間に効く単価・賃率は
    変えられないので（genka.tanka_master_kakunin）、明細の和は保存値と一致する。SQL で直接マスタを直したときは除く）。
    戻り値: {'key','nengetsu','shisan','tsuuka_cd','heikin_tanka','kishu_zan','kimatsu_zan','yusouchuu',
             'kishu_kingaku','kimatsu_kingaku','yusouchuu_kingaku','keikoku',
             'meisai': [ukeharai.ukeharai_meisai の meisai の項目 ＋ 'kingaku'（±）,'kingaku_zandaka','kingaku_nomi'（数量0の行）]}
    例外: NENGETSU_FUSEI、MASTER_NASHI（拠点・法人・品目）
    """
    _nengetsu_check(nengetsu)
    key, k = await U._meisai_key(db, kyoten_cd=kyoten_cd, itm_cd=itm_cd, sub1=sub1, sub2=sub2, sub3=sub3, tani=tani,
                                 koutei_group_cd=koutei_group_cd, koutei_cd=koutei_cd, houjin_cd=houjin_cd)
    kk = await _kingaku(db, key[0], nengetsu)
    res, m = kk["res"], kk["m"]
    r = res["rows"].get(key) or _empty_row()
    g = _gyou(key, r, m, kk["tsuuka_cd"], res["shisan"])
    zan = r["q"]["KISHU"]
    meisai = []
    for e, a, za in _meisai_kingaku(res, key, r["a"]["KISHU"]):
        zan += e["suuryou"]
        x = U._meisai_row(e, zan, m, k["timezone"])
        x.update({"kingaku": a, "kingaku_zandaka": za, "kingaku_nomi": bool(e.get("kingaku_nomi"))})
        meisai.append(x)
    return {"key": g["key"], "nengetsu": nengetsu, "shisan": res["shisan"], "tsuuka_cd": kk["tsuuka_cd"],
            "heikin_tanka": g["heikin_tanka"], "kishu_zan": g["kishu_zan"], "kimatsu_zan": g["kimatsu_zan"],
            "yusouchuu": g["yusouchuu"], "kishu_kingaku": g["kishu_kingaku"], "kimatsu_kingaku": g["kimatsu_kingaku"],
            "yusouchuu_kingaku": g["yusouchuu_kingaku"], "keikoku": g["keikoku"], "meisai": meisai}


async def _saisho_nengetsu(db: Database, houjin_id: int) -> str | None:
    """法人の取引（受払・遷移履歴・移動）がある最も古い月（拠点の暦月）。"""
    rows = await db.query("""SELECT kyoten_id, min(t) AS t FROM (
                               SELECT kyoten_id, hassei_nichiji AS t FROM T_LOT_UKEHARAI WHERE shoyuu_houjin_id = $1 AND sakujo_flg = 0
                               UNION ALL SELECT kyoten_id, hassei_nichiji FROM T_LOT_KOUTEI_RIREKI WHERE houjin_id = $1 AND sakujo_flg = 0
                               UNION ALL SELECT idou_moto_kyoten_id, shuppatsu_nichiji FROM T_IDOU_DENPYOU
                                WHERE houjin_id = $1 AND sakujo_flg = 0 AND shuppatsu_nichiji IS NOT NULL) x
                              GROUP BY kyoten_id""", [houjin_id])
    tz = {r["kyoten_id"]: r["timezone"] for r in await db.query("SELECT kyoten_id, timezone FROM M_KYOTEN")}
    ms = [genka.nengetsu(parse_ts(r["t"]), tz.get(r["kyoten_id"])) for r in rows if r["t"]]
    return min(ms) if ms else None


async def _kyou_nengetsu(db: Database, houjin_id: int) -> list[tuple[str, str]]:
    """法人の拠点ごとの今日の月 [(拠点コード, 'YYYY-MM')]。"""
    now = utcnow()
    return [(r["kyoten_cd"], genka.nengetsu(now, r["timezone"])) for r in await db.query(
        "SELECT kyoten_cd, timezone FROM M_KYOTEN WHERE houjin_id = $1 AND sakujo_flg = 0 ORDER BY kyoten_cd", [houjin_id])]


def _fuka_riyuu(nengetsu: str, kyou: list[tuple[str, str]]) -> str | None:
    for kcd, km in kyou:
        if nengetsu >= km:
            return MESSAGES["SHIME_TOUGETSU"]["text"].format(nengetsu=nengetsu, kyoten_cd=kcd)
    return None


async def shime_joutai(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """月次締めの状態（法人ごと）。

    次に締められる月＝最後に締めた月の次。まだ締めていなければ、取引のある最も古い月（取引が無ければ拠点の今日の前の月）。
    最初の締めは、取引のある最も古い月かそれより前の月から始められる（DESIGN_NOTES 115）。
    戻り値: [{'houjin_cd','houjin_mei','tsuuka_cd','shime': [{'nengetsu','shime_nichiji'（ISO）,'shimesha'}]（古い順）,
              'saigo_nengetsu'（最後に締めた月 or None）,'tsugi_nengetsu','tsugi_kanou': bool,
              'tsugi_fuka_riyuu'（締められない理由。拠点の今日を含む月など）}]
    """
    sql = "SELECT houjin_id, houjin_cd, houjin_mei, kinou_tsuuka_cd FROM M_HOUJIN WHERE sakujo_flg = 0"
    hs = await db.query(sql + (" AND houjin_cd = $1" if houjin_cd else "") + " ORDER BY houjin_cd",
                        [houjin_cd] if houjin_cd else [])
    if houjin_cd and not hs:
        raise GyoumuError("MASTER_NASHI", taishou="法人", cd=houjin_cd)
    out = []
    for h in hs:
        closes = await db.query("""SELECT shime_nengetsu, shime_nichiji, shimesha FROM T_GETSUJI_SHIME
                                    WHERE houjin_id = $1 AND sakujo_flg = 0 ORDER BY shime_nengetsu""", [h["houjin_id"]])
        kyou = await _kyou_nengetsu(db, h["houjin_id"])
        if closes:
            tsugi = _tsugi(closes[-1]["shime_nengetsu"])
        else:
            tsugi = await _saisho_nengetsu(db, h["houjin_id"]) or (_mae(min(m for _k, m in kyou)) if kyou else None)
        riyuu = _fuka_riyuu(tsugi, kyou) if tsugi else None
        out.append({"houjin_cd": h["houjin_cd"], "houjin_mei": h["houjin_mei"], "tsuuka_cd": h["kinou_tsuuka_cd"],
                    "shime": [{"nengetsu": c["shime_nengetsu"], "shime_nichiji": iso_utc(parse_ts(c["shime_nichiji"])),
                               "shimesha": c["shimesha"]} for c in closes],
                    "saigo_nengetsu": closes[-1]["shime_nengetsu"] if closes else None,
                    "tsugi_nengetsu": tsugi, "tsugi_kanou": bool(tsugi) and riyuu is None, "tsugi_fuka_riyuu": riyuu})
    return out


async def getsuji_shime(db: Database, user: str, houjin_cd: str, nengetsu: str) -> dict:
    """月次締め（法人の全拠点をまとめて1か月）。総平均を計算して T_GETSUJI_SHIME と明細（行×区分の数量・金額・平均単価）、
    月の終わり（起点の日時）のロットの状態（T_GETSUJI_SHIME_LOT。次の月からの計算の起点）を保存する。締め戻しは無い。
    権限（原価 GENKA）は画面で確かめる。

    明細の区分（RETSU_CD）は受払表の列（ukeharai.RETSU）：期首（KISHU）・期末（KIMATSU）は行ごとに必ず、ほかの列は
    数量か金額が0でないものだけ。数量・金額は受払表の列の値（払も正の数）。平均単価は同じ行に同じ値（決まらなければ空）。
    締め日時より前に登録された、その月までの取引（前の締めに入ったものを除く）が入る（DESIGN_NOTES 114）。
    戻り値: {'houjin_cd','nengetsu','getsuji_shime_id','shime_nichiji'（ISO）,'tsuuka_cd','gyou_suu'（行の数）,
             'meisai_suu'（明細の行の数）,'lot_suu'（月次締めロットの行の数）,'kimatsu_kingaku'（期末金額の合計）,
             'keikoku'（止めない警告。平均単価が決まらない行）}
    例外: NENGETSU_FUSEI、MASTER_NASHI、SHIME_ZUMI（締めてある）、SHIME_JUNBAN（前の月が締まっていない／最初の締めより前の
          月に取引がある）、SHIME_TOUGETSU（拠点の今日を含む月かその後）、SHIME_KAKE（単価・賃率の欠け、収束しない）
    """
    _nengetsu_check(nengetsu)
    async with db.transaction():
        h = await _houjin(db, houjin_cd)
        hid = h["houjin_id"]
        closes = await db.query("SELECT shime_nengetsu FROM T_GETSUJI_SHIME WHERE houjin_id = $1 AND sakujo_flg = 0 "
                                "ORDER BY shime_nengetsu", [hid])
        done = [c["shime_nengetsu"] for c in closes]
        if nengetsu in done or (done and nengetsu < done[-1]):
            raise GyoumuError("SHIME_ZUMI", houjin_cd=houjin_cd, nengetsu=nengetsu)
        if done and nengetsu != _tsugi(done[-1]):
            raise GyoumuError("SHIME_JUNBAN", nengetsu=nengetsu, mae=_tsugi(done[-1]))
        if not done:
            first = await _saisho_nengetsu(db, hid)
            if first and nengetsu > first:
                raise GyoumuError("SHIME_JUNBAN", nengetsu=nengetsu, mae=first)
        riyuu = _fuka_riyuu(nengetsu, await _kyou_nengetsu(db, hid))
        if riyuu:
            kcd = next(k for k, m in await _kyou_nengetsu(db, hid) if nengetsu >= m)
            raise GyoumuError("SHIME_TOUGETSU", nengetsu=nengetsu, kyoten_cd=kcd)
        now = utcnow()
        T = U.kiten_nichiji(nengetsu)
        ctx = await _ctx(db, hid, kari_shime=(nengetsu, now), nengetsu=nengetsu, toraeru=[T])
        res = _kekka(ctx, nengetsu)
        tomeru = [w for w in res["keikoku"] if w["code"] in SHIME_TOMERU]
        if tomeru:
            naiyou = "、".join(dict.fromkeys(_kake_mei(w) for w in tomeru))
            raise GyoumuError("SHIME_KAKE", nengetsu=nengetsu, kensuu=len(tomeru), naiyou=naiyou[:300],
                              keikoku=[{k: v for k, v in w.items() if k != "_key"} for w in tomeru])
        sid = await insert(db, "T_GETSUJI_SHIME", {"houjin_id": hid, "shime_nengetsu": nengetsu,
                                                   "tsuuka_cd": h["kinou_tsuuka_cd"], "shime_nichiji": now,
                                                   "shimesha": user}, user, S_SHIME)
        vals = []
        gyou = 0
        total = Z
        for key, r in res["rows"].items():
            if not (r["ugoki"] or any(r["q"][c] or r["a"][c] for c in ("KISHU", "KIMATSU", "YUSOUCHUU"))):
                continue
            gyou += 1
            total += r["a"]["KIMATSU"]
            for cd in U.RETSU_BY_CD:
                if cd in ("KISHU", "KIMATSU") or r["q"][cd] != 0 or r["a"][cd] != 0:
                    vals.append([sid, key[1], key[2], key[3], key[4], key[5], cd, r["q"][cd], r["a"][cd], r["p"]])
        cols = ["getsuji_shime_id", "kyoten_id", "hinmoku_id", "tani", "koutei_group_cd", "koutei_cd", "retsu_cd",
                "suuryou", "kingaku", "heikin_tanka"]
        await _matome_insert(db, "T_GETSUJI_SHIME_MEISAI", cols, vals, user, S_SHIME, now)
        lot_suu = await _shime_lot_hozon(db, ctx, sid, ctx.toraeta[T], user, S_SHIME, now)
    m = await U._meishou(db)
    return {"houjin_cd": houjin_cd, "nengetsu": nengetsu, "getsuji_shime_id": sid, "shime_nichiji": iso_utc(now),
            "tsuuka_cd": h["kinou_tsuuka_cd"], "gyou_suu": gyou, "meisai_suu": len(vals), "lot_suu": lot_suu,
            "kimatsu_kingaku": total, "keikoku": [_out_keikoku(w, m) for w in res["keikoku"]]}


async def _matome_insert(db: Database, table: str, cols: list[str], vals: list[list], user: str, shori: str,
                         now: datetime) -> None:
    """100行ずつまとめて INSERT する（共通列は同じ値）。"""
    com = common_insert_values(user, shori, now)
    cols = cols + list(com)
    for i in range(0, len(vals), 100):
        ph, params = [], []
        for v in vals[i:i + 100]:
            row = v + list(com.values())
            ph.append("(" + ", ".join(f"${len(params) + j + 1}" for j in range(len(row))) + ")")
            params += row
        await db.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES {', '.join(ph)}", params)


async def _shime_lot_hozon(db: Database, ctx: _Ctx, sid: int, joutai: dict, user: str, shori: str,
                           now: datetime) -> int:
    """締めの起点のロットの状態（ukeharai._shori の toraeta の1つ）を T_GETSUJI_SHIME_LOT に入れる。行の数を返す。
    輸送中のロットは移動出の行のキー（移動元の拠点・工程）と取引の月（輸送中の金額の評価に使う）も持つ。"""
    cols = ["getsuji_shime_id", "houjin_id", "lot_id", "kyoten_id", "hinmoku_id", "tani", "koutei_group_cd", "koutei_cd",
            "koutei_group_step_id", "koutei_shuuryou_flg", "ukeharai_ari_flg", "suuryou", "yusou_suuryou",
            "idou_denpyou_id", "idou_moto_kyoten_id", "idou_moto_koutei_group_cd", "idou_moto_koutei_cd", "yusou_nengetsu",
            "zenkikan_flg"]
    vals = []
    for lid, x in joutai.items():
        de = x["de"]
        zen = x["zenkikan"] or x["hinmoku_id"] is None
        dm = None
        if de is not None:
            dm = de.get("yusou_nengetsu") if de.get("kiten") else ctx.month.get(de["seq"])
            zen = zen or dm is None
        vals.append([sid, x["houjin_id"] or ctx.houjin["houjin_id"], lid, x["kyoten_id"], x["hinmoku_id"], x["tani"] or "",
                     x["koutei_group_cd"], x["koutei_cd"], x["koutei_group_step_id"], int(x["done"]), int(x["born"]),
                     x["bal"], x["transit"], de["idou_denpyou_id"] if de else None, de["kyoten_id"] if de else None,
                     de["koutei_group_cd"] if de else None, de["koutei_cd"] if de else None, dm, int(zen)])
    if any(v[4] is None for v in vals):     # 品目の分からないロットは状態を持たない（全期間から再現される）
        vals = [v for v in vals if v[4] is not None]
    await _matome_insert(db, "T_GETSUJI_SHIME_LOT", cols, vals, user, shori, now)
    return len(vals)


S_SHIME_LOT = "MIGRATE.GETSUJI_SHIME_LOT"


async def shime_lot_saisakusei(db: Database, user: str = "SYSTEM") -> int:
    """月次締めロット（起点のロットの状態）を、締めてある月ごとに全期間から作り直す。月次締めロットの表が無かった版で
    締めた DB の移行（migrate.UPGRADES）に使う。今ある月次締めロットは論理削除して作り直す。入れた行数を返す。

    作り直した状態はその時点のデータから作る。締め日時より後に登録・変更された、起点より前の日時の取引があるロットは、
    使うときに全期間から再現されるので（DESIGN_NOTES 145）、結果は全期間から作ったものと同じ。"""
    n = 0
    now = utcnow()
    for h in await db.query("SELECT DISTINCT houjin_id FROM T_GETSUJI_SHIME WHERE sakujo_flg = 0 ORDER BY houjin_id"):
        hid = h["houjin_id"]
        closes = await db.query("SELECT getsuji_shime_id, shime_nengetsu FROM T_GETSUJI_SHIME WHERE houjin_id = $1 "
                                "AND sakujo_flg = 0 ORDER BY shime_nengetsu", [hid])
        ts = {c["getsuji_shime_id"]: U.kiten_nichiji(c["shime_nengetsu"]) for c in closes}
        ctx = await _ctx(db, hid, toraeru=list(ts.values()))
        for sid, t in ts.items():
            await db.execute("UPDATE T_GETSUJI_SHIME_LOT SET sakujo_flg = 1, koushinsha = $2, koushin_shori = $3, "
                             "koushin_nichiji = $4 WHERE getsuji_shime_id = $1 AND sakujo_flg = 0",
                             [sid, user, S_SHIME_LOT, now])
            n += await _shime_lot_hozon(db, ctx, sid, ctx.toraeta[t], user, S_SHIME_LOT, now)
    return n


def _kake_mei(w: dict) -> str:
    if w["code"] == "GENKA_TANKA_NASHI":
        return f"受入 {w.get('ukeire_no')} の単価"
    if w["code"] == "GENKA_CHINRITSU_NASHI":
        return f"工程実績 {w.get('koutei_jisseki_no')} の賃率（{w.get('kyoten_cd')}・{w.get('sagyouku_cd')}）"
    return w["message"]
