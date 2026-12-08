"""(zn) 取消の網羅：出荷（直接・倉庫・受注）・受入（仕入先・法人間・有償支給）・移動（出発・到着・無償支給）・分割統合の取消
（DESIGN_NOTES 222〜226）。取消の後にロットの数量・状態が取引の前と同じ、受払の累計＝数量、伝票・変換は取消、系譜に残らない、
後の取引に使ったロットは止めて何も変えない、受注の引当と状態が戻って確定し直せる、法人間の出荷と受入の順、受払表と原価が
同じ月で相殺、締めをまたぐ取消、在庫・製造指示・かんばん・アラートの数、移行。"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from genpin.db.base import set_clock
from genpin.services import (genka, genka_keisan as GK, idou, juchu, kanban, kanri, koutei_jisseki as kj, lot_henkan,
                             seizou_shiji, souko, trace, ukeharai as U, zaiko)
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst, seed_haibun_torikeshi

JST = timezone(timedelta(hours=9))
RIYUU = "入力の誤り"


def at(y, mo, d, hh, mm=0):
    return datetime(y, mo, d, hh, mm, tzinfo=JST)


async def _lot(db, no):
    """ロットの状態（論理削除も見る）。取消の前後で比べる列だけ。"""
    r = await db.query("""SELECT genzai_suuryou, butsuri_joutai_kbn, koutei_joutai_kbn, hinshitsu_joutai_kbn, horyuu_flg,
                                 shozai_kyoten_id, shozai_hokan_basho_id, genzai_bop_shiyou_kasho_id,
                                 genzai_koutei_group_step_id, sakujo_flg
                            FROM T_LOT WHERE genpinhyo_no = $1""", [no])
    return r[0] if r else None


async def _kensuu(db):
    """表ごとの行数（止めたときに何も変わらないことを見る）。"""
    out = {}
    for t in ("T_LOT", "T_LOT_UKEHARAI", "T_LOT_HENKAN", "T_LOT_KOUTEI_RIREKI", "T_SHUKKA", "T_SHUKKA_MEISAI", "T_UKEIRE",
              "T_IDOU_DENPYOU", "T_LOT_TAIOU", "T_JUCHU_HIKIATE"):
        out[t] = (await db.query(f"SELECT count(*)::int AS n, max(koushin_nichiji) AS k FROM {t}"))[0]
    return out


async def _tomaru(db, coro, code="TORIKESHI_ATO_SHIYOU"):
    """取消が code で止まり、何も変わらないこと。止めた例外を返す。"""
    mae = await _kensuu(db)
    with pytest.raises(GyoumuError) as e:
        await coro
    assert e.value.code == code, e.value.message
    assert await _kensuu(db) == mae
    return e.value


async def _hyou(db, kaishi="2026-11-01", shuuryou="2026-11-30"):
    """数量の受払表（全法人）の行 → 0 でない値だけ。"""
    out = {}
    for r in (await U.ukeharai_hyou(db, kaishi=kaishi, shuuryou=shuuryou))["rows"]:
        v = {c: q for c, q in r["suuryou"].items() if q != 0}
        v.update({k: r[k] for k in ("kishu_zan", "kimatsu_zan", "yusouchuu") if r[k] != 0})
        if v:
            out[tuple(r["key"].values())] = v
    return out


async def _kingaku(db, houjin_cd="A", nengetsu="2026-11"):
    """金額の受払表の行 → 0 でない数量・金額だけ。"""
    out = {}
    for r in (await GK.kingaku_hyou(db, houjin_cd=houjin_cd, nengetsu=nengetsu))["rows"]:
        v = {("q", c): q for c, q in r["suuryou"].items() if q != 0}
        v.update({("a", c): a for c, a in r["kingaku"].items() if a != 0})
        v.update({k: r[k] for k in ("kishu_kingaku", "kimatsu_kingaku", "kishu_zan", "kimatsu_zan") if r[k]})
        if v:
            out[tuple(r["key"].values())] = v
    return out


async def _keifu(db, lot_ids):
    return await db.query("SELECT * FROM V_LOT_KEIFU WHERE oya_lot_id = ANY($1::bigint[]) OR ko_lot_id = ANY($1::bigint[])",
                          ["{" + ",".join(str(i) for i in lot_ids) + "}"])


async def _lot_id(db, no):
    return (await db.query("SELECT lot_id FROM T_LOT WHERE genpinhyo_no = $1", [no]))[0]["lot_id"]


async def _hin(db, itm_cd, sub1=""):
    return (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = $1 AND sub1 = $2 AND houjin_id = 1",
                           [itm_cd, sub1]))[0]["hinmoku_id"]


async def _sonota(db):
    """取消で変わってはいけない周りの数（在庫照会・製造指示・かんばん・アラート）。"""
    z = sorted((r["itm_cd"], r["sub1"], r["kyoten_cd"], r.get("suuryou")) for r in await zaiko.zaiko_shoukai(db, kyoten_cd="JP1"))
    s = sorted((r["seizou_shiji_no"], r["joutai_kbn"]) for r in await seizou_shiji.ichiran(db))
    k = sorted((r["kanban_id"], r.get("zaiko_suuryou"), r.get("hojuu_machi")) for r in await kanban.ichiran(db))
    a = sorted(str(sorted(r.items())) for r in await kanri.alert_hantei(db))
    return z, s, k, a


# ---------------------------------------------------------------------------
# 出荷の取消（DESIGN_NOTES 223）
# ---------------------------------------------------------------------------
async def test_kokyaku_shukka_torikeshi(db):
    """顧客への直接の出荷（一部の数量）を取り消すと、ロット・受払表・原価・周りの数が出荷の前と同じになる。連携は取消版を作る。"""
    await seed_haibun_torikeshi(db)
    no = "JP1-0004821780"
    set_clock(jst(28, 9))
    mae, hyou, kin, sonota = await _lot(db, no), await _hyou(db), await _kingaku(db), await _sonota(db)
    set_clock(jst(28, 10))
    sh = await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                           meisai=[{"genpinhyo_no": no, "suuryou": 40}], gaibu_denpyou_no="SO-1")
    await kanri.renkei_sakusei(db, "admin")
    set_clock(jst(28, 11))
    with pytest.raises(GyoumuError) as e:
        await idou.shukka_torikeshi(db, "ito", sh["shukka_no"], riyuu=" ")
    assert e.value.code == "TORIKESHI_RIYUU_NASHI"
    with pytest.raises(GyoumuError) as e:      # 直接の出荷は倉庫の確定の取消では取り消さない
        await souko.shukka_kakutei_torikeshi(db, "ito", sh["shukka_no"], riyuu=RIYUU)
    assert e.value.code == "TORIKESHI_FUKA"
    r = await idou.shukka_torikeshi(db, "ito", sh["shukka_no"], riyuu=RIYUU)
    assert r["joutai_kbn"] == "CANCELLED" and r["shin_shukka_no"] is None
    assert await _lot(db, no) == mae
    s = (await db.query("SELECT joutai_kbn, torikeshi_riyuu FROM T_SHUKKA WHERE shukka_no = $1", [sh["shukka_no"]]))[0]
    assert (s["joutai_kbn"], s["torikeshi_riyuu"]) == ("CANCELLED", RIYUU)
    u = await db.query("SELECT ukeharai_kbn, zougen_suuryou FROM T_LOT_UKEHARAI WHERE hasseimoto_shubetsu_kbn = 'SHUKKA_TORIKESHI'")
    assert [(x["ukeharai_kbn"], x["zougen_suuryou"]) for x in u] == [("SHIP", D(40))]
    with pytest.raises(GyoumuError) as e:
        await idou.shukka_torikeshi(db, "ito", sh["shukka_no"], riyuu=RIYUU)
    assert e.value.code == "SHUKKA_JOUTAI"
    assert sh["shukka_no"] not in {d["denpyou_no"] for d in await idou.denpyou_ichiran(db)}
    # 受払表・原価（同じ月）は出荷の前と同じ。明細には出荷と打ち消し（取消）が並ぶ
    assert await _hyou(db) == hyou
    assert await _kingaku(db) == kin
    m = await U.ukeharai_meisai(db, kyoten_cd="JP1", itm_cd="FG-7310-A", sub1="", kaishi="2026-11-28", shuuryou="2026-11-28")
    assert [(x["retsu_cd"], x["zougen"], x["torikeshi"]) for x in m["meisai"] if x["genpinhyo_no"] == no][-2:] == [
        ("SHUKKA", D(-40), False), ("SHUKKA", D(40), True)]
    set_clock(jst(28, 9))      # アラートは今の日時で決まるので同じ日時で比べる
    assert await _sonota(db) == sonota
    set_clock(jst(28, 11))
    # 連携：送った販売のメッセージの取消版
    await kanri.renkei_sakusei(db, "admin")
    c = await db.query("SELECT naiyou FROM T_RENKEI_SOUSHIN WHERE message_id = $1", [f"SAL-{sh['shukka_no']}-C"])
    assert c and '"torikeshi": true' in c[0]["naiyou"] and RIYUU in c[0]["naiyou"]
    await assert_balances(db)


async def test_shukka_torikeshi_ato_shiyou(db):
    """出荷の後に残りのロットを動かした・分割した出荷は取り消せない（先にすることを示し、何も変えない）。"""
    await seed_haibun_torikeshi(db)
    no = "JP1-0004821780"
    set_clock(jst(28, 10))
    sh = await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                           meisai=[{"genpinhyo_no": no, "suuryou": 40}])
    set_clock(jst(28, 11))
    b = await lot_henkan.bunkatsu(db, "nakamura", no, [10], "JP1", henkan_riyuu_kbn="OTHER")
    set_clock(jst(28, 12))
    e = await _tomaru(db, idou.shukka_torikeshi(db, "ito", sh["shukka_no"], riyuu=RIYUU))
    assert e.detail["no"] == b["lot_henkan_no"] and b["lot_henkan_no"] in e.message
    # 分割を取り消せば出荷も取り消せる（後の取引から順に）
    await lot_henkan.henkan_torikeshi(db, "nakamura", b["lot_henkan_no"], riyuu=RIYUU)
    set_clock(jst(28, 13))
    mv = await idou.idou_shuppatsu(db, "ito", no, "JP2")
    e = await _tomaru(db, idou.shukka_torikeshi(db, "ito", sh["shukka_no"], riyuu=RIYUU))
    assert e.detail["nani"] == "移動" and e.detail["no"] == mv["idou_denpyou_no"]
    await idou.shuppatsu_torikeshi(db, "ito", mv["idou_denpyou_no"], riyuu=RIYUU)
    await idou.shukka_torikeshi(db, "ito", sh["shukka_no"], riyuu=RIYUU)
    assert (await _lot(db, no))["genzai_suuryou"] == D(100)
    await assert_balances(db)


async def _houjinkan(db):
    """1791 を外注先で加工 → 第二工場へ戻す → 法人B へ出荷（法人間移動のステップを出荷で終える）。(出荷, 出荷前の状態)"""
    set_clock(jst(28, 8))
    j = await kj.kaishi(db, "kimura", genpinhyo_no="JP1-0004821791", kyoten_cd="KSHA", sagyousha_cd="S1005")
    await kj.kanryou(db, "kimura", j["koutei_jisseki_id"], ryouhin_suu=200)
    mv = await idou.idou_shuppatsu(db, "ito", "JP1-0004821791", "JP2")
    await idou.idou_touchaku(db, "ito", mv["idou_denpyou_no"])
    mae = await _lot(db, "JP1-0004821791")
    set_clock(jst(28, 10))
    sh = await idou.shukka(db, "ito", kyoten_cd="JP2", shukkasaki_kbn="GROUP", aite_houjin_cd="B",
                           meisai=[{"genpinhyo_no": "JP1-0004821791"}])
    return sh, mae


async def test_houjinkan_shukka_ukeire_torikeshi(db):
    """法人間：相手が受け入れた出荷は取り消せない。受入を取り消すと未受入に戻り、受け入れ直せる。出荷を取り消すと
    法人間移動のステップの途中（待ち・仕掛中）に戻り、受払表は相殺する。"""
    set_clock(jst(28, 7))
    hyou = await _hyou(db)
    sh, mae = await _houjinkan(db)
    l = await _lot(db, "JP1-0004821791")
    assert (l["butsuri_joutai_kbn"], l["koutei_joutai_kbn"], mae["butsuri_joutai_kbn"], mae["koutei_joutai_kbn"]) == \
        ("SHIPPED", "DONE", "WIP", "WAIT")
    smid = sh["meisai"][0]["shukka_meisai_id"]
    set_clock(jst(28, 11))
    rc = await idou.ukeire(db, "somchai", kyoten_cd="TH1", ukeiremoto_kbn="GROUP", shukka_meisai_id=smid)
    set_clock(jst(28, 12))
    e = await _tomaru(db, idou.shukka_torikeshi(db, "ito", sh["shukka_no"], riyuu=RIYUU), "TORIKESHI_AITE_UKEIRE_ZUMI")
    assert rc["ukeire_no"] in e.message
    # 受入の取消：ロットは数量0・論理削除、ロット対応も外れ、未受入に戻る（系譜にも残らない）
    ul = rc["lot"]["lot_id"]
    r = await idou.ukeire_torikeshi(db, "somchai", rc["ukeire_no"], riyuu=RIYUU)
    assert r["shukka_no"] == sh["shukka_no"]
    x = (await db.query("SELECT genzai_suuryou, sakujo_flg FROM T_LOT WHERE lot_id = $1", [ul]))[0]
    assert (x["genzai_suuryou"], x["sakujo_flg"]) == (D(0), 1)
    assert await db.query("SELECT 1 FROM T_LOT_TAIOU WHERE ukeire_id = $1 AND sakujo_flg = 0", [rc["ukeire_id"]]) == []
    assert await _keifu(db, [ul]) == []
    assert [x["genpinhyo_no"] for x in await idou.mi_ukeire_shukka(db, "B")] == ["JP1-0004821791"]
    with pytest.raises(GyoumuError) as e:
        await idou.ukeire_torikeshi(db, "somchai", rc["ukeire_no"], riyuu=RIYUU)
    assert e.value.code == "UKEIRE_JOUTAI"
    with pytest.raises(GyoumuError) as e:     # 取り消したロットは使えない
        await kj.lot_yomikomi(db, rc["lot"]["genpinhyo_no"], "TH1")
    # 受け入れ直せる → また取り消して出荷を取り消す
    set_clock(jst(28, 13))
    rc2 = await idou.ukeire(db, "somchai", kyoten_cd="TH1", ukeiremoto_kbn="GROUP", shukka_meisai_id=smid)
    assert rc2["lot"]["suuryou"] == D(200)
    await idou.ukeire_torikeshi(db, "somchai", rc2["ukeire_no"], riyuu=RIYUU)
    set_clock(jst(28, 14))
    await idou.shukka_torikeshi(db, "ito", sh["shukka_no"], riyuu=RIYUU)
    assert await _lot(db, "JP1-0004821791") == mae
    assert await idou.mi_ukeire_shukka(db, "B") == []
    rr = await db.query("""SELECT jishou_kbn, koutei_jisseki_id, touroku_shori FROM T_LOT_KOUTEI_RIREKI
                            WHERE lot_id = $1 ORDER BY lot_koutei_rireki_id DESC LIMIT 1""",
                        [await _lot_id(db, "JP1-0004821791")])
    assert (rr[0]["jishou_kbn"], rr[0]["koutei_jisseki_id"], rr[0]["touroku_shori"]) == ("CANCEL", None, idou.S_SHUKKA_TORIKESHI)
    y = await kj.lot_yomikomi(db, "JP1-0004821791", "JP2")        # 法人間移動のステップで、もう一度出荷を待つ
    assert y["koutei"]["koutei_mei"] == "タイ移管"
    # 受払表：出荷と打ち消しは法人間移動のステップの行で相殺し、受入と取消も相殺する（工程の移り・移動だけが残る）
    h = await _hyou(db)
    for key in set(h) | set(hyou):
        for c in ("SHUKKA", "UKEIRE"):
            assert h.get(key, {}).get(c, 0) == hyou.get(key, {}).get(c, 0), (key, c)
    assert not any(k[0] == "B" for k in set(h) - set(hyou))
    await assert_balances(db)


async def test_juchu_shukka_kakutei_torikeshi(db):
    """受注から出荷準備→ピッキング→確定した出荷の確定を取り消す：準備中（ピッキング済み）の出荷ができ、引当は出荷準備中、
    受注明細・受注は未完了に戻る。もう一度確定できる。ピッキングの分割は分割の取消の対象外。"""
    no = (await db.query("SELECT juchu_no FROM T_JUCHU WHERE kokyaku_chuumon_no = 'C5001-PO-7715'"))[0]["juchu_no"]
    set_clock(jst(27, 13))
    d = await juchu.shukka_junbi(db, "watanabe", no)
    for m in d["meisai"]:
        await souko.picking(db, "ito", d["shukka_no"], m["genpinhyo_no"])
    mae = {m["genpinhyo_no"]: await _lot(db, m["genpinhyo_no"]) for m in (await souko.shukka_junbi_shousai(db, d["shukka_no"]))["meisai"]}
    js0 = await juchu.juchu_shousai(db, no)
    set_clock(jst(27, 14))
    await souko.shukka_kakutei(db, "ito", d["shukka_no"])
    assert (await juchu.juchu_shousai(db, no))["joutai_kbn"] == "DONE"
    pk = (await db.query("SELECT lot_henkan_no FROM T_LOT_HENKAN WHERE touroku_shori = 'SOUKO.PICKING'"))[0]["lot_henkan_no"]
    set_clock(jst(27, 15))
    r = await souko.shukka_kakutei_torikeshi(db, "ito", d["shukka_no"], riyuu=RIYUU)
    assert r["juchu_nos"] == [no] and r["shin_shukka_no"] and r["shin_shukka_no"] != d["shukka_no"]
    for n, v in mae.items():
        assert await _lot(db, n) == v
    js = await juchu.juchu_shousai(db, no)
    assert js["joutai_kbn"] == js0["joutai_kbn"] == "OPEN"
    assert [(g["joutai_kbn"], g["shukka_suu"], g["junbi_suu"]) for g in js["meisai"]] == \
        [(g["joutai_kbn"], g["shukka_suu"], g["junbi_suu"]) for g in js0["meisai"]]
    p = await souko.shukka_junbi_shousai(db, r["shin_shukka_no"])
    assert p["joutai_kbn"] == "PREP" and p["picking_zumi"] == p["lot_suu"] == len(mae) and p["juchu_nos"] == [no]
    moto = (await db.query("SELECT moto_shukka_id FROM T_SHUKKA WHERE shukka_no = $1", [r["shin_shukka_no"]]))[0]
    assert moto["moto_shukka_id"] == (await db.query("SELECT shukka_id FROM T_SHUKKA WHERE shukka_no = $1",
                                                     [d["shukka_no"]]))[0]["shukka_id"]
    # ピッキングの分割は分割の取消では取り消さない
    e = await _tomaru(db, lot_henkan.henkan_torikeshi(db, "ito", pk, riyuu=RIYUU), "TORIKESHI_FUKA")
    assert "ピッキング" in e.message
    # もう一度確定できる（受注は完了に戻る）
    set_clock(jst(27, 16))
    await souko.shukka_kakutei(db, "ito", r["shin_shukka_no"])
    assert (await juchu.juchu_shousai(db, no))["joutai_kbn"] == "DONE"
    await assert_balances(db)


async def test_yuushou_shikyuu_torikeshi(db):
    """有償支給：戻りの受入を取り消してから支給の出荷を取り消す。戻りのロットを使った後は受入を取り消せない。"""
    no = "JP1-0004821792"
    set_clock(jst(28, 9))
    mae, hyou = await _lot(db, no), await _hyou(db)
    set_clock(jst(28, 10))
    sh = await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="SUBCON", torihikisaki_cd="T-KSHA",
                           meisai=[{"genpinhyo_no": no, "suuryou": 40}])
    fg = await _hin(db, "FG-7310-A")
    rc = await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUBCON",
                           shukka_meisai_id=sh["meisai"][0]["shukka_meisai_id"], hinmoku_id=fg, suuryou=40)
    nl = rc["lot"]["genpinhyo_no"]
    # 戻りのロットを分割した → 受入は取り消せない
    set_clock(jst(28, 11))
    b = await lot_henkan.bunkatsu(db, "nakamura", nl, [5], "JP1", henkan_riyuu_kbn="SAMPLE")
    e = await _tomaru(db, idou.ukeire_torikeshi(db, "ito", rc["ukeire_no"], riyuu=RIYUU))
    assert e.detail["no"] == b["lot_henkan_no"]
    await lot_henkan.henkan_torikeshi(db, "nakamura", b["lot_henkan_no"], riyuu=RIYUU)
    # 戻りのロットを移動した → 止める
    set_clock(jst(28, 12))
    mv = await idou.idou_shuppatsu(db, "ito", nl, "JP2")
    await _tomaru(db, idou.ukeire_torikeshi(db, "ito", rc["ukeire_no"], riyuu=RIYUU))
    await _tomaru(db, idou.shukka_torikeshi(db, "ito", sh["shukka_no"], riyuu=RIYUU), "TORIKESHI_AITE_UKEIRE_ZUMI")
    await idou.shuppatsu_torikeshi(db, "ito", mv["idou_denpyou_no"], riyuu=RIYUU)
    set_clock(jst(28, 13))
    await idou.ukeire_torikeshi(db, "ito", rc["ukeire_no"], riyuu=RIYUU)
    await idou.shukka_torikeshi(db, "ito", sh["shukka_no"], riyuu=RIYUU)
    assert await _lot(db, no) == mae
    assert await _keifu(db, [rc["lot"]["lot_id"]]) == []
    assert await _hyou(db) == hyou
    await assert_balances(db)


# ---------------------------------------------------------------------------
# 受入の取消（DESIGN_NOTES 224）
# ---------------------------------------------------------------------------
async def _shiire(db, q, t, *, tanka=None):
    set_clock(t)
    return await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=await _hin(db, "PL-MAT-11"),
                             suuryou=q, torihikisaki_cd="T-SUP01", hokan_basho_cd="SHELF", tanka=tanka)


async def test_shiire_ukeire_torikeshi(db):
    """仕入先からの受入の取消：同じ月の受払表・原価は相殺、受入の一覧・連携から外れ（送ったものは取消版）、単価は直せない。
    保留・検査結果は片付け、処置前の不適合は消し、使ったロット・処置の決まったロットは止める。"""
    set_clock(jst(28, 9))
    hyou, kin = await _hyou(db), await _kingaku(db)
    rc = await _shiire(db, 10, jst(28, 10), tanka="250")
    await kanri.renkei_sakusei(db, "admin")
    nl = rc["lot"]["genpinhyo_no"]
    set_clock(jst(28, 11))
    await kj.horyuu(db, "yamada", nl, "QUALITY", "調査")
    r = await idou.ukeire_torikeshi(db, "ito", rc["ukeire_no"], riyuu=RIYUU)
    assert r["genpinhyo_no"] == nl and r["shukka_no"] is None
    x = await _lot(db, nl)
    assert (x["genzai_suuryou"], x["sakujo_flg"], x["horyuu_flg"]) == (D(0), 1, 0)
    assert await db.query("SELECT 1 FROM T_LOT_HORYUU WHERE lot_id = $1 AND kaijo_nichiji IS NULL",
                          [await _lot_id(db, nl)]) == []
    u = (await db.query("SELECT joutai_kbn, torikeshi_riyuu FROM T_UKEIRE WHERE ukeire_no = $1", [rc["ukeire_no"]]))[0]
    assert (u["joutai_kbn"], u["torikeshi_riyuu"]) == ("CANCELLED", RIYUU)
    assert rc["ukeire_no"] not in {x["ukeire_no"] for x in await souko.shiire_ukeire_ichiran(db, "JP1")}
    assert await _hyou(db) == hyou
    assert await _kingaku(db) == kin
    with pytest.raises(GyoumuError) as e:
        await genka.ukeire_tanka_shuusei(db, "suzuki", rc["ukeire_no"], "260")
    assert e.value.code == "UKEIRE_JOUTAI"
    await kanri.renkei_sakusei(db, "admin")
    assert await db.query("SELECT 1 FROM T_RENKEI_SOUSHIN WHERE message_id = $1", [f"PUR-{rc['ukeire_no']}-C"])
    tr = await trace.node_shousai(db, nl)
    assert tr["ukeire"]["joutai_kbn"] == "CANCELLED"
    # 受け入れたロットを工程で使った（着手）→ 止める
    rc2 = await _shiire(db, 6, jst(28, 12))
    set_clock(jst(28, 13))
    await idou.idou_shuppatsu(db, "ito", rc2["lot"]["genpinhyo_no"], "JP2")
    e = await _tomaru(db, idou.ukeire_torikeshi(db, "ito", rc2["ukeire_no"], riyuu=RIYUU))
    assert e.detail["nani"] == "移動"
    # 処置の決まった不適合のあるロット → 止める
    rc3 = await _shiire(db, 4, jst(28, 14))
    set_clock(jst(28, 15))
    from genpin.services import hinshitsu as hs
    await hs.shochi_kettei(db, "yamada", rc3["lot"]["genpinhyo_no"], "CONCESSION", bikou="異物")
    await _tomaru(db, idou.ukeire_torikeshi(db, "ito", rc3["ukeire_no"], riyuu=RIYUU), "TORIKESHI_SHOCHI_ZUMI")
    await assert_balances(db)


async def test_ukeire_torikeshi_tsuki_matagi(db, monkeypatch):
    """締めた月（11月）の受入を12月に取り消す：11月は締めた値のまま、12月に受入の打ち消し（受入の単価で負の金額）が入る。
    起点から作った12月の結果は全期間から作った結果と同じ。移動の取消は締めた月の出発を止める。"""
    rc = await _shiire(db, 10, at(2026, 11, 28, 10), tanka="250")
    set_clock(at(2026, 11, 28, 11))
    mv = await idou.idou_shuppatsu(db, "ito", "JP1-0004821782", "JP2")
    set_clock(at(2026, 12, 1, 10))
    await GK.getsuji_shime(db, "suzuki", "A", "2026-11")
    await GK.getsuji_shime(db, "admin", "B", "2026-11")
    nov = await _kingaku(db, nengetsu="2026-11")
    set_clock(at(2026, 12, 2, 10))
    await idou.ukeire_torikeshi(db, "ito", rc["ukeire_no"], riyuu=RIYUU)
    e = await _tomaru(db, idou.shuppatsu_torikeshi(db, "ito", mv["idou_denpyou_no"], riyuu=RIYUU), "TORIKESHI_SHIME_ZUMI")
    assert "2026-11" in e.message
    assert await _kingaku(db, nengetsu="2026-11") == nov
    dec = (await GK.kingaku_hyou(db, houjin_cd="A", nengetsu="2026-12"))["rows"]
    row = next(r for r in dec if r["itm_cd"] == "PL-MAT-11" and r["kyoten_cd"] == "JP1")
    assert (row["suuryou"]["UKEIRE"], row["kingaku"]["UKEIRE"]) == (D(-10), D(-2500))
    a = await U.ukeharai_hyou(db, kaishi="2026-12-01", shuuryou="2026-12-31")
    monkeypatch.setattr(U, "_KITEN", False)
    b = await U.ukeharai_hyou(db, kaishi="2026-12-01", shuuryou="2026-12-31")
    monkeypatch.setattr(U, "_KITEN", True)
    assert a == b
    await assert_balances(db)


async def test_shukka_torikeshi_tsuki_matagi(db, monkeypatch):
    """締めた月（11月）の法人間の出荷を12月に取り消す：11月は締めた値のまま、12月の法人間移動のステップの行に打ち消しが入り、
    起点から作った結果と全期間から作った結果が同じ。"""
    sh, mae = await _houjinkan(db)
    set_clock(at(2026, 12, 1, 10))
    await GK.getsuji_shime(db, "suzuki", "A", "2026-11")
    await GK.getsuji_shime(db, "admin", "B", "2026-11")
    nov = await _kingaku(db, nengetsu="2026-11")
    set_clock(at(2026, 12, 2, 10))
    await idou.shukka_torikeshi(db, "ito", sh["shukka_no"], riyuu=RIYUU)
    assert await _lot(db, "JP1-0004821791") == mae
    assert await _kingaku(db, nengetsu="2026-11") == nov
    h = await U.ukeharai_hyou(db, houjin_cd="A", kaishi="2026-12-01", shuuryou="2026-12-31")
    row = next(r for r in h["rows"] if r["kyoten_cd"] == "JP2" and r["suuryou"]["SHUKKA"])
    assert row["suuryou"]["SHUKKA"] == D(-200) and row["kimatsu_zan"] == D(200) and row["koutei_cd"]
    monkeypatch.setattr(U, "_KITEN", False)
    h2 = await U.ukeharai_hyou(db, houjin_cd="A", kaishi="2026-12-01", shuuryou="2026-12-31")
    k2 = await _kingaku(db, nengetsu="2026-12")
    monkeypatch.setattr(U, "_KITEN", True)
    assert h == h2 and await _kingaku(db, nengetsu="2026-12") == k2
    await assert_balances(db)


# ---------------------------------------------------------------------------
# 移動の取消（DESIGN_NOTES 225）
# ---------------------------------------------------------------------------
async def test_idou_touchaku_shuppatsu_torikeshi(db):
    """到着の取消で輸送中に戻り（到着の履歴は消す）、出発の取消で出発の前の拠点・場所・状態に戻る。受払表は変わらない。"""
    no = "JP1-0004821782"
    set_clock(jst(28, 9))
    mae, hyou = await _lot(db, no), await _hyou(db)
    set_clock(jst(28, 10))
    mv = await idou.idou_shuppatsu(db, "ito", no, "JP2")
    yusou = await _lot(db, no)
    with pytest.raises(GyoumuError) as e:
        await idou.touchaku_torikeshi(db, "ito", mv["idou_denpyou_no"], riyuu=RIYUU)
    assert e.value.code == "IDOU_JOUTAI"
    set_clock(jst(28, 11))
    await idou.idou_touchaku(db, "tanaka", mv["idou_denpyou_no"])
    with pytest.raises(GyoumuError) as e:
        await idou.shuppatsu_torikeshi(db, "ito", mv["idou_denpyou_no"], riyuu=RIYUU)
    assert e.value.code == "IDOU_JOUTAI"
    set_clock(jst(28, 12))
    r = await idou.touchaku_torikeshi(db, "tanaka", mv["idou_denpyou_no"], riyuu=RIYUU)
    assert r["joutai_kbn"] == "TRANSIT" and await _lot(db, no) == yusou
    d = (await db.query("SELECT joutai_kbn, touchaku_nichiji FROM T_IDOU_DENPYOU WHERE idou_denpyou_no = $1",
                        [mv["idou_denpyou_no"]]))[0]
    assert (d["joutai_kbn"], d["touchaku_nichiji"]) == ("TRANSIT", None)
    assert await db.query("SELECT 1 FROM T_LOT_KOUTEI_RIREKI WHERE lot_id = $1 AND touroku_shori = 'IDOU.TOUCHAKU' "
                          "AND sakujo_flg = 0 AND hassei_nichiji >= $2", [await _lot_id(db, no), jst(28, 10)]) == []
    assert no in {x["genpinhyo_no"] for x in await zaiko.yusouchuu(db)}
    r = await idou.shuppatsu_torikeshi(db, "ito", mv["idou_denpyou_no"], riyuu=RIYUU)
    assert r["joutai_kbn"] == "CANCELLED" and await _lot(db, no) == mae
    assert mv["idou_denpyou_no"] not in {d["denpyou_no"] for d in await idou.denpyou_ichiran(db)}
    assert await _hyou(db) == hyou
    # もう一度出発できる
    set_clock(jst(28, 13))
    await idou.idou_shuppatsu(db, "ito", no, "JP2")
    await assert_balances(db)


async def test_idou_torikeshi_ato_shiyou(db):
    """到着の後に着手・分割したロットは到着を取り消せない。外注先への無償支給の出発も取り消せる。"""
    no = "JP1-0004821782"
    set_clock(jst(28, 10))
    mv = await idou.idou_shuppatsu(db, "ito", no, "JP2")
    await idou.idou_touchaku(db, "tanaka", mv["idou_denpyou_no"])
    set_clock(jst(28, 11))
    j = await kj.kaishi(db, "tanaka", genpinhyo_no=no, kyoten_cd="JP2", sagyousha_cd="S1003")
    e = await _tomaru(db, idou.touchaku_torikeshi(db, "tanaka", mv["idou_denpyou_no"], riyuu=RIYUU))
    assert e.detail["nani"] == "工程実績" and "着手を取り消して" in e.message
    await kj.chakushu_torikeshi(db, "tanaka", j["koutei_jisseki_id"])
    set_clock(jst(28, 12))
    b = await lot_henkan.bunkatsu(db, "nakamura", no, [10], "JP2", henkan_riyuu_kbn="OTHER")
    e = await _tomaru(db, idou.touchaku_torikeshi(db, "tanaka", mv["idou_denpyou_no"], riyuu=RIYUU))
    assert e.detail["no"] == b["lot_henkan_no"]
    # 無償支給（外注先への出発）の取消
    s = "JP1-0004821778"
    mae = await _lot(db, s)
    g = await idou.gaichuu_shikyuu(db, "ito", s, "KSHA")
    await idou.shuppatsu_torikeshi(db, "ito", g["idou_denpyou_no"], riyuu=RIYUU)
    assert await _lot(db, s) == mae
    assert s not in {x["genpinhyo_no"] for x in await zaiko.gaichuusaki_azuke(db)}
    await assert_balances(db)


# ---------------------------------------------------------------------------
# 分割・統合の取消（DESIGN_NOTES 226）
# ---------------------------------------------------------------------------
async def test_bunkatsu_tougou_torikeshi(db):
    """分割・統合の取消：元のロットの数量・状態に戻り、作ったロットは無効、変換は取消、系譜・トレースに残らない、受払表は同じ。"""
    a, b = "JP1-0004821808", "JP1-0004821802"
    set_clock(jst(28, 9))
    ma, mb, hyou = await _lot(db, a), await _lot(db, b), await _hyou(db)
    set_clock(jst(28, 10))
    s = await lot_henkan.bunkatsu(db, "nakamura", a, [10, 5], "JP1", henkan_riyuu_kbn="OTHER")
    new = [x["genpinhyo_no"] for x in s["shin_lots"]]
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.henkan_torikeshi(db, "nakamura", s["lot_henkan_no"], riyuu="")
    assert e.value.code == "TORIKESHI_RIYUU_NASHI"
    set_clock(jst(28, 11))
    r = await lot_henkan.henkan_torikeshi(db, "nakamura", s["lot_henkan_no"], riyuu=RIYUU)
    assert sorted(r["mukou_lots"]) == sorted(new) and r["henkan_shubetsu_kbn"] == "SPLIT"
    assert await _lot(db, a) == ma
    for n in new:
        x = await _lot(db, n)
        assert (x["genzai_suuryou"], x["sakujo_flg"]) == (D(0), 1)
    h = (await db.query("SELECT joutai_kbn FROM T_LOT_HENKAN WHERE lot_henkan_no = $1", [s["lot_henkan_no"]]))[0]
    c = (await db.query("SELECT torikeshi_riyuu FROM T_LOT_HENKAN WHERE lot_henkan_no = $1", [r["torikeshi_lot_henkan_no"]]))[0]
    assert (h["joutai_kbn"], c["torikeshi_riyuu"]) == ("CANCELLED", RIYUU)
    assert await _keifu(db, [await _lot_id(db, n) for n in new]) == []
    assert not ({n for n in new} & {x["genpinhyo_no"] for x in (await trace.zenpou_trace(db, a))["nodes"]})
    e = await _tomaru(db, lot_henkan.henkan_torikeshi(db, "nakamura", s["lot_henkan_no"], riyuu=RIYUU), "TORIKESHI_FUKA")
    assert "取消" in e.message
    await _tomaru(db, lot_henkan.henkan_torikeshi(db, "nakamura", r["torikeshi_lot_henkan_no"], riyuu=RIYUU), "TORIKESHI_FUKA")
    # 統合 → 取消
    set_clock(jst(28, 12))
    t = await lot_henkan.tougou(db, "nakamura", [a, b], "JP1", henkan_riyuu_kbn="SHIP_UNIT")
    m = t["shin_lot"]["genpinhyo_no"]
    set_clock(jst(28, 13))
    r = await lot_henkan.henkan_torikeshi(db, "nakamura", t["lot_henkan_no"], riyuu=RIYUU)
    assert r["mukou_lots"] == [m] and r["henkan_shubetsu_kbn"] == "MERGE"
    assert (await _lot(db, a), await _lot(db, b)) == (ma, mb)
    assert (await _lot(db, m))["sakujo_flg"] == 1 and await _keifu(db, [await _lot_id(db, m)]) == []
    assert await _hyou(db) == hyou
    await assert_balances(db)


async def test_bunkatsu_tougou_torikeshi_ato_shiyou(db):
    """切り出したロット・統合したロットを後で使った（移動・分割・着手）、保留した・品質が変わったら取り消さない。"""
    a, b = "JP1-0004821808", "JP1-0004821802"
    set_clock(jst(28, 10))
    s = await lot_henkan.bunkatsu(db, "nakamura", a, [10], "JP1", henkan_riyuu_kbn="OTHER")
    new = s["shin_lots"][0]["genpinhyo_no"]
    set_clock(jst(28, 11))
    mv = await idou.idou_shuppatsu(db, "ito", new, "JP2")
    e = await _tomaru(db, lot_henkan.henkan_torikeshi(db, "nakamura", s["lot_henkan_no"], riyuu=RIYUU))
    assert e.detail["no"] == mv["idou_denpyou_no"] and new in e.message
    await idou.shuppatsu_torikeshi(db, "ito", mv["idou_denpyou_no"], riyuu=RIYUU)
    set_clock(jst(28, 12))
    s2 = await lot_henkan.bunkatsu(db, "nakamura", a, [3], "JP1", henkan_riyuu_kbn="OTHER")     # 元のロットを後で分割
    e = await _tomaru(db, lot_henkan.henkan_torikeshi(db, "nakamura", s["lot_henkan_no"], riyuu=RIYUU))
    assert e.detail["no"] == s2["lot_henkan_no"] and a in e.message
    await lot_henkan.henkan_torikeshi(db, "nakamura", s2["lot_henkan_no"], riyuu=RIYUU)
    set_clock(jst(28, 13))
    await kj.horyuu(db, "yamada", new, "QUALITY", "調査")
    e = await _tomaru(db, lot_henkan.henkan_torikeshi(db, "nakamura", s["lot_henkan_no"], riyuu=RIYUU), "TORIKESHI_FUKA")
    assert "保留" in e.message
    await kj.horyuu_kaijo(db, "yamada", new)
    await lot_henkan.henkan_torikeshi(db, "nakamura", s["lot_henkan_no"], riyuu=RIYUU)
    # 統合したロットを着手した → 止める
    set_clock(jst(28, 14))
    t = await lot_henkan.tougou(db, "nakamura", [a, b], "JP1", henkan_riyuu_kbn="SHIP_UNIT")
    m = t["shin_lot"]["genpinhyo_no"]
    set_clock(jst(28, 15))
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=m, kyoten_cd="JP1", sagyousha_cd="S1001")
    e = await _tomaru(db, lot_henkan.henkan_torikeshi(db, "nakamura", t["lot_henkan_no"], riyuu=RIYUU))
    assert e.detail["nani"] == "工程実績" and e.detail["no"] == j["koutei_jisseki_no"]
    await assert_balances(db)


async def test_kanryou_naka_bunkatsu_taishougai(db):
    """工程実績の中の分割（完了で切り出す不良）は分割の取消の対象外（完了の取消で戻す）。"""
    set_clock(jst(28, 10))
    j = await kj.kaishi(db, "takahashi", genpinhyo_no="JP1-0004821802", kyoten_cd="JP1", sagyousha_cd="S1001")
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=496, furyou={"DAKON": 3, "IBUTSU": 1})
    h = await db.query("SELECT lot_henkan_no FROM T_LOT_HENKAN WHERE koutei_jisseki_id = $1 AND henkan_shubetsu_kbn = 'SPLIT'",
                       [j["koutei_jisseki_id"]])
    e = await _tomaru(db, lot_henkan.henkan_torikeshi(db, "nakamura", h[0]["lot_henkan_no"], riyuu=RIYUU), "TORIKESHI_FUKA")
    assert "工程実績" in e.message


# ---------------------------------------------------------------------------
# 画面向け：候補と確認（何も記録しない）、移行
# ---------------------------------------------------------------------------
async def test_torikeshi_kouho_kakunin(db):
    """候補の一覧に取消できるか（できなければ理由）が付き、確認は何も記録しない。"""
    await seed_haibun_torikeshi(db)
    set_clock(jst(28, 10))
    sh = await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                           meisai=[{"genpinhyo_no": "JP1-0004821780", "suuryou": 40}])
    set_clock(jst(28, 11))
    b = await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004821780", [10], "JP1", henkan_riyuu_kbn="OTHER")
    mae = await _kensuu(db)
    k = {(r["shubetsu"], r["no"]): r for r in await idou.torikeshi_kouho(db, "JP1")}
    assert await _kensuu(db) == mae
    assert k[("SHUKKA", sh["shukka_no"])]["kanou"] is False
    assert k[("SHUKKA", sh["shukka_no"])]["error"]["code"] == "TORIKESHI_ATO_SHIYOU"
    assert k[("HENKAN", b["lot_henkan_no"])]["kanou"] is True, k[("HENKAN", b["lot_henkan_no"])]["error"]
    c = await idou.torikeshi_kakunin(db, "HENKAN", b["lot_henkan_no"])
    assert c["kanou"] and c["kekka"]["mukou_lots"]
    assert await _kensuu(db) == mae
    r = await idou.torikeshi(db, "nakamura", "HENKAN", b["lot_henkan_no"], riyuu=RIYUU)
    assert r["henkan_shubetsu_kbn"] == "SPLIT"
    assert (await idou.torikeshi_kakunin(db, "SHUKKA", sh["shukka_no"]))["kanou"] is True
    assert {r["shubetsu"] for r in await idou.torikeshi_kouho(db, "JP1", kakunin=False)} >= {"SHUKKA", "UKEIRE"}


async def test_migrate_torikeshi_retsu(db):
    """前の版の DB（取消の列・受入の状態・発生元の値が無い）に upgrade で足し、受入の取消ができる。"""
    from genpin.db import migrate
    assert await migrate.upgrade(db) == []
    await db.exec_script("""
ALTER TABLE T_UKEIRE DROP COLUMN JOUTAI_KBN CASCADE;
ALTER TABLE T_UKEIRE DROP COLUMN TORIKESHI_RIYUU CASCADE;
ALTER TABLE T_SHUKKA DROP COLUMN TORIKESHI_RIYUU CASCADE;
ALTER TABLE T_SHUKKA DROP COLUMN MOTO_SHUKKA_ID CASCADE;
ALTER TABLE T_SHUKKA_MEISAI DROP COLUMN MAE_BUTSURI_JOUTAI_KBN CASCADE;
ALTER TABLE T_SHUKKA_MEISAI DROP COLUMN MAE_KOUTEI_JOUTAI_KBN CASCADE;
ALTER TABLE T_IDOU_DENPYOU DROP COLUMN MAE_BUTSURI_JOUTAI_KBN CASCADE;
ALTER TABLE T_IDOU_DENPYOU DROP COLUMN MAE_HOKAN_BASHO_ID CASCADE;
ALTER TABLE T_IDOU_DENPYOU DROP COLUMN TORIKESHI_RIYUU CASCADE;
ALTER TABLE T_LOT_HENKAN DROP COLUMN TORIKESHI_RIYUU CASCADE;
ALTER TABLE T_LOT_UKEHARAI DROP CONSTRAINT CK_T_LOT_UKEHARAI_2;
ALTER TABLE T_LOT_UKEHARAI ADD CONSTRAINT CK_T_LOT_UKEHARAI_2 CHECK (HASSEIMOTO_SHUBETSU_KBN IN ('LOT_HENKAN', 'UKEIRE', 'SHUKKA', 'FUTEKIGOU', 'TANAOROSHI', 'HAKKOU'));
DELETE FROM M_CODE WHERE CODE_SHUBETSU = 'T_UKEIRE.JOUTAI_KBN' OR CODE IN ('SHUKKA_TORIKESHI', 'UKEIRE_TORIKESHI');""")
    got = await migrate.upgrade(db)
    assert {"t_ukeire.joutai_kbn", "t_shukka.torikeshi_riyuu", "t_shukka_meisai.mae_butsuri_joutai_kbn",
            "t_idou_denpyou.mae_butsuri_joutai_kbn", "t_lot_henkan.torikeshi_riyuu",
            "ck_t_lot_ukeharai_2:UKEIRE_TORIKESHI"} <= set(got)
    assert await migrate.upgrade(db) == []
    assert (await db.query("SELECT count(*)::int AS n FROM T_UKEIRE WHERE joutai_kbn <> 'DONE'"))[0]["n"] == 0
    # 移行前の出荷（前の状態の値が無い）も取り消せる（工程の位置から決める）
    no = "JP1-0004821780"
    await seed_haibun_torikeshi(db)
    set_clock(jst(28, 10))
    sh = await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                           meisai=[{"genpinhyo_no": no}])
    await db.execute("UPDATE T_SHUKKA_MEISAI SET mae_butsuri_joutai_kbn = NULL, mae_koutei_joutai_kbn = NULL")
    await idou.shukka_torikeshi(db, "ito", sh["shukka_no"], riyuu=RIYUU)
    x = await _lot(db, no)
    assert (x["genzai_suuryou"], x["butsuri_joutai_kbn"]) == (D(100), "STOCK")
    rc = await _shiire(db, 3, jst(28, 11))
    await idou.ukeire_torikeshi(db, "ito", rc["ukeire_no"], riyuu=RIYUU)
    with pytest.raises(Exception):     # 受入が取消でないロット対応は論理削除できない（ガードを作り直した）
        await db.execute("UPDATE T_LOT_TAIOU SET sakujo_flg = 1")
    await assert_balances(db)
