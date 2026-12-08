"""(zq) 会計向けの受払の合計（ACC-<拠点>-<日付>）と受払表のつじつま（DESIGN_NOTES 229）：品目は ITM_CD＋SUB1〜3 で分ける、
法人内の拠点間の移動（移動伝票）を出発した拠点・出発の日（IDOU_DE）と到着した拠点・到着の日（IDOU_IRI）に入れる、
移動の取消で過去の日が変われば訂正版（-R2。DESIGN_NOTES 155・225）、購買・販売管理の品目も SUB まで持つ。"""
import json
import re
from decimal import Decimal as D

from genpin.db.base import set_clock
from genpin.services import idou, kanri, ukeharai as U
from conftest import assert_balances, jst, lot

ZAI = "JP1-0004790301"      # JP1 の在庫の部材ロット（移動に使う）
RIYUU = "入力の誤り"


async def _acc(db) -> dict:
    """会計のメッセージを、拠点・日ごとの最後の版で。{(拠点, 'YYYYMMDD'): (版の番号, 内容)}"""
    out = {}
    for r in await db.query("SELECT message_id, naiyou FROM T_RENKEI_SOUSHIN WHERE atesaki_shubetsu = 'ACCOUNTING' "
                            "AND sakujo_flg = 0 ORDER BY renkei_soushin_id"):
        m = re.fullmatch(r"ACC-(.+)-(\d{8})(?:-R(\d+))?", r["message_id"])
        han = int(m.group(3) or 1)
        k = (m.group(1), m.group(2))
        if k not in out or han >= out[k][0]:
            out[k] = (han, json.loads(r["naiyou"]))
    return out


def _acc_goukei(naiyou: dict) -> dict:
    """ACC の受払 → {(区分, (ITM_CD, SUB1, SUB2, SUB3)): 数量}（0 は除く）"""
    out = {}
    for x in naiyou["ukeharai"]:
        k = (x["kbn"], (x["hinmoku"], x["sub1"], x["sub2"], x["sub3"]))
        out[k] = out.get(k, D(0)) + D(x["suuryou"])
    return {k: v for k, v in out.items() if v != 0}


async def _hyou_goukei(db, kyoten_cd: str, hi: str) -> dict:
    """受払表の拠点・日（工程の行を品目でまとめる）→ {(区分, 品目): 増減}。実の受払の列は受払区分、移動の列は列キー。
    工程間の振替と分割・統合は品目ごとに相殺して0になることも確かめる。"""
    h = await U.ukeharai_hyou(db, kyoten_cd=kyoten_cd, kaishi=hi, shuuryou=hi)
    out, sousai = {}, {}
    for r in h["rows"]:
        hin = (r["itm_cd"], r["sub1"], r["sub2"], r["sub3"])
        for cd, v in r["suuryou"].items():
            sp = U.RETSU_BY_CD[cd]
            if not sp["fugou"] or cd == "KAKOUHI":
                continue
            q = sp["fugou"] * v
            if cd in ("KOUTEI_KARA", "KOUTEI_E", "BUNKATSU"):
                sousai[hin] = sousai.get(hin, D(0)) + q
                continue
            k = (sp["kbn"] or cd, hin)
            out[k] = out.get(k, D(0)) + q
    assert all(v == 0 for v in sousai.values()), (kyoten_cd, hi, sousai)
    return {k: v for k, v in out.items() if v != 0}


async def test_acc_to_ukeharai_hyou_ga_icchi(db):
    """作った会計のメッセージ（拠点・日の最後の版）が、どの拠点・日も受払表の同じ拠点・日と一致する。SUB 違いは別の行。
    移動の出発・到着の日は、移動元・移動先の拠点の合計に入る。"""
    set_clock(jst(30, 9))
    try:
        await kanri.renkei_sakusei(db, "admin")
        acc = await _acc(db)
        assert len(acc) >= 20
        for (kyoten_cd, ymd), (_han, naiyou) in sorted(acc.items()):
            hi = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}"
            assert naiyou["hi"] == hi
            assert _acc_goukei(naiyou) == await _hyou_goukei(db, kyoten_cd, hi), (kyoten_cd, hi)
        # サンプルの 11/19：JP1 でメッキ品のランク A・B を産出し、A を JP2 へ出発。JP2 には同じ日に到着
        jp1 = _acc_goukei(acc[("JP1", "20261119")][1])
        assert jp1[("OUTPUT", ("SEMI-2040", "A", "", ""))] == 300 and jp1[("OUTPUT", ("SEMI-2040", "B", "", ""))] == 170
        assert jp1[("IDOU_DE", ("SEMI-2040", "A", "", ""))] == -300
        assert _acc_goukei(acc[("JP2", "20261119")][1]) == {("IDOU_IRI", ("SEMI-2040", "A", "", "")): 300}
        # 外注先（無償支給）の拠点にも出る
        assert ("KSHA", "20261120") in acc
    finally:
        set_clock(None)


async def test_idou_no_shuppatsu_touchaku_to_yusouchuu(db):
    """出発の日は移動元に −、到着の日は移動先に ＋。輸送中の日（間の日）はどちらの合計にも入らない。"""
    l = await lot(db, ZAI)
    hin = (l["itm_cd"], l["sub1"], "", "")
    q = D(l["genzai_suuryou"])
    try:
        set_clock(jst(27, 10))
        d = await idou.idou_shuppatsu(db, "ito", ZAI, "JP2")
        set_clock(jst(29, 10))
        await idou.idou_touchaku(db, "tanaka", d["idou_denpyou_no"])
        set_clock(jst(30, 9))
        await kanri.renkei_sakusei(db, "admin")
        acc = await _acc(db)
        assert _acc_goukei(acc[("JP1", "20261127")][1])[("IDOU_DE", hin)] == -q
        assert ("IDOU_IRI", hin) not in _acc_goukei(acc.get(("JP2", "20261128"), (1, {"ukeharai": []}))[1])
        assert _acc_goukei(acc[("JP2", "20261129")][1])[("IDOU_IRI", hin)] == q
        for k in (("JP1", "2026-11-27"), ("JP2", "2026-11-29")):
            assert _acc_goukei(acc[(k[0], k[1].replace("-", ""))][1]) == await _hyou_goukei(db, *k)
        await assert_balances(db)
    finally:
        set_clock(None)


async def test_idou_no_torikeshi_de_teiseiban(db):
    """送った日の移動を取り消すと、その日の合計が変わって訂正版（-R2、その日の全量）ができる。変わらない日は作らない。"""
    l = await lot(db, ZAI)
    hin = (l["itm_cd"], l["sub1"], "", "")
    q = D(l["genzai_suuryou"])
    try:
        set_clock(jst(27, 10))
        d = await idou.idou_shuppatsu(db, "ito", ZAI, "JP2")
        set_clock(jst(27, 15))
        await idou.idou_touchaku(db, "tanaka", d["idou_denpyou_no"])
        set_clock(jst(28, 9))
        await kanri.renkei_sakusei(db, "admin")
        acc = await _acc(db)
        assert acc[("JP1", "20261127")][0] == 1 and _acc_goukei(acc[("JP1", "20261127")][1])[("IDOU_DE", hin)] == -q
        assert acc[("JP2", "20261127")][0] == 1 and _acc_goukei(acc[("JP2", "20261127")][1])[("IDOU_IRI", hin)] == q

        set_clock(jst(28, 10))
        await idou.touchaku_torikeshi(db, "tanaka", d["idou_denpyou_no"], riyuu=RIYUU)     # 輸送中に戻る
        set_clock(jst(28, 11))
        assert (await kanri.renkei_sakusei(db, "admin"))["sakusei"]["ACCOUNTING"] == 1
        acc = await _acc(db)
        han, r2 = acc[("JP2", "20261127")]
        assert han == 2 and (r2["teisei"], r2["moto_message_id"]) == (2, "ACC-JP2-20261127")
        assert ("IDOU_IRI", hin) not in _acc_goukei(r2)
        assert acc[("JP1", "20261127")][0] == 1          # 出発はそのまま（輸送中）

        set_clock(jst(28, 12))
        await idou.shuppatsu_torikeshi(db, "ito", d["idou_denpyou_no"], riyuu=RIYUU)
        set_clock(jst(29, 9))
        await kanri.renkei_sakusei(db, "admin")
        acc = await _acc(db)
        han, r2 = acc[("JP1", "20261127")]
        assert han == 2 and r2["moto_message_id"] == "ACC-JP1-20261127" and ("IDOU_DE", hin) not in _acc_goukei(r2)
        assert acc[("JP2", "20261127")][0] == 2          # 同じ内容なので -R3 は作らない
        for k in (("JP1", "2026-11-27"), ("JP2", "2026-11-27")):
            assert _acc_goukei(acc[(k[0], k[1].replace("-", ""))][1]) == await _hyou_goukei(db, *k)
        assert (await kanri.renkei_sakusei(db, "admin"))["sakusei"]["ACCOUNTING"] == 0
        await assert_balances(db)
    finally:
        set_clock(None)


async def test_pur_sal_no_hinmoku_wa_sub_made(db):
    """購買・販売管理の送るデータも品目の SUB1〜3 を持つ（購買は hinmoku＝ITM_CD、販売管理は itm_cd を足す）。"""
    msgs = {r["message_id"]: json.loads(r["naiyou"]) for r in await db.query(
        "SELECT message_id, naiyou FROM T_RENKEI_SOUSHIN WHERE atesaki_shubetsu IN ('PURCHASING', 'SALES') AND sakujo_flg = 0")}
    pur = [v for k, v in msgs.items() if k.startswith("PUR-") and not k.endswith("-C")]
    sal = [v for k, v in msgs.items() if k.startswith("SAL-") and not k.endswith("-C")]
    assert pur and sal
    assert all({"hinmoku", "sub1", "sub2", "sub3"} <= set(v) for v in pur)
    for v in sal:
        for x in v["meisai"]:
            assert {"itm_cd", "sub1", "sub2", "sub3"} <= set(x)
            assert x["hinmoku"] == f"{x['itm_cd']} {x['sub1']}".strip()
