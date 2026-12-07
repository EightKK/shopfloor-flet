"""(za) 製造指示：登録・変更・取消・打切り、現品票発行の上限と確かめ、ロットの受け継ぎ、進み具合、完了の自動の付け外し、
3つの警告（納期遅れ・遅れ見込み・着手遅れ）、作業リストの並び、アラート、受注から作る、移行（DESIGN_NOTES 161〜168）。
着手分（発行・引継ぎ）への読み替え（DESIGN_NOTES 189）に合わせて、未発行は mi_chakushu_suu で見る。"""
from datetime import date
from decimal import Decimal as D

import pytest

from genpin.db.base import set_clock
from genpin.services import genpinhyo, idou, juchu, kanri, koutei_jisseki as kj, lot_henkan, seizou_shiji as ss
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst, lot

A, B, C, DD, E = (f"MO-JP1-261122-000{i}" for i in range(1, 6))
F = "MO-JP1-261126-0001"
G = "MO-JP1-261122-0006"   # 製品111X。4790912 を引継ぎで充てた（DESIGN_NOTES 196）
J7 = "SO-JP1-261126-0003"


async def _bop(db, itm_cd, han):
    return (await db.query("SELECT b.seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                           "WHERE i.itm_cd = $1 AND b.han = $2", [itm_cd, han]))[0]["seihin_bop_id"]


async def _hin(db, itm_cd):
    return (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = $1 AND sub1 = '' AND houjin_id = 1",
                           [itm_cd]))[0]["hinmoku_id"]


async def _kyoten_id(db, cd):
    return (await db.query("SELECT kyoten_id FROM M_KYOTEN WHERE kyoten_cd = $1", [cd]))[0]["kyoten_id"]


async def _shiji_of(db, genpinhyo_no):
    r = await db.query("SELECT s.seizou_shiji_no FROM T_LOT l LEFT JOIN T_SEIZOU_SHIJI s ON s.seizou_shiji_id = l.seizou_shiji_id "
                       "WHERE l.genpinhyo_no = $1", [genpinhyo_no])
    return r[0]["seizou_shiji_no"]


async def _hozon(db, no):
    return (await db.query("SELECT joutai_kbn FROM T_SEIZOU_SHIJI WHERE seizou_shiji_no = $1", [no]))[0]["joutai_kbn"]


async def _issue(db, shiji, qty, *, bop=("SEMI-2040", 2), itm="SEMI-2030", kyoten="JP1"):
    return await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=await _bop(db, *bop), hinmoku_id=await _hin(db, itm),
                                  suuryou=qty, kyoten_cd=kyoten, seizou_shiji_no=shiji)


def _codes(r):
    return [e["code"] for e in r["keikoku"]]


async def test_seed_seizou_shiji(db):
    """サンプル：完了・仕掛中・一部発行・納期遅れ・発行遅れ（急ぎ・未発行）・受注から作った未発行。"""
    set_clock(jst(27, 12))
    by = {r["seizou_shiji_no"]: r for r in await ss.ichiran(db, joutai_kbn=None)}
    assert {k: v["shinchoku"] for k, v in by.items()} == {
        A: "KANRYOU", B: "SHIKAKARI", C: "ICHIBU", DD: "SHIKAKARI", E: "MI_HAKKOU", F: "MI_HAKKOU", G: "SHIKAKARI"}
    assert {k: _codes(v) for k, v in by.items()} == {
        A: [], B: [], C: [], DD: ["SEIZOU_NOUKI_OKURE"], E: ["SEIZOU_HAKKOU_OKURE"], F: [], G: []}
    c = by[C]
    assert (c["hakkou_suu"], c["mi_chakushu_suu"], c["mikanryou_lot_suu"]) == (D(770), D(230), 2)
    assert c["uchiwake"]["SHIKAKARI"] == {"lot_suu": 2, "suuryou": [{"suuryou": D(770), "tani": "個"}]}
    assert by[A]["uchiwake"]["ZAIKO"]["lot_suu"] == 1 and by[A]["mi_chakushu_suu"] == 0
    assert (by[F]["juchu_no"], by[F]["gyou_no"]) == (J7, 1)
    assert (by[B]["yuusendo_kbn"], by[B]["gaibu_shiji_no"]) == ("HIGH", "PO-26-11-0120")
    # 既定は未完了だけ。並びは優先度 → 納期 → 番号
    assert [r["seizou_shiji_no"] for r in await ss.ichiran(db)] == [E, B, DD, G, F, C]
    assert [r["seizou_shiji_no"] for r in await ss.ichiran(db, joutai_kbn="DONE")] == [A]
    assert [r["seizou_shiji_no"] for r in await ss.ichiran(db, keikoku_nomi=True)] == [E, DD]
    assert [r["seizou_shiji_no"] for r in await ss.hakkou_kouho(db, "JP1")] == [E, F, C]
    assert await ss.hakkou_kouho(db, "JP2") == []
    assert await ss.mi_chakushu_kensuu(db, houjin_cd="A") == 3
    assert await ss.mi_chakushu_kensuu(db, houjin_cd="B") == 0
    d = await ss.shousai(db, C)
    assert [(x["genpinhyo_no"], x["suuryou"], x["step_no"], x["hakkou"], x["mikanryou"]) for x in d["lots"]] == [
        ("JP1-0004821808", D(450), 20, True, True), ("JP1-0004821814", D(320), 10, True, True)]
    assert [(x["step_no"], x["lot_suu"]) for x in d["koutei_betsu"]] == [(10, 1), (20, 1)]
    # 不良のロット（工程状態＝完了）は工程の残る仕掛に数えない
    d = await ss.shousai(db, DD)
    assert [(x["genpinhyo_no"], x["mikanryou"]) for x in d["lots"]] == [("JP1-0004821784", False), ("JP1-0004821817", True)]


async def test_touroku_henkou_torikeshi_uchikiri(db):
    set_clock(jst(27, 12))
    semi, fg = await _bop(db, "SEMI-2040", 2), await _bop(db, "FG-7310-A", 3)
    h = await _hin(db, "SEMI-2030")
    r = await ss.touroku(db, "takahashi", seihin_bop_id=semi, hinmoku_id=h, suuryou="120", nouki_bi="2026-12-20",
                         bikou=" 試作 ")
    assert r["seizou_shiji_no"] == "MO-JP1-261127-0001"
    assert (r["kyoten_cd"], r["shiji_suuryou"], r["tani"], r["yuusendo_kbn"], r["joutai_kbn"], r["shinchoku"], r["bikou"]) == \
        ("JP1", D(120), "個", "NORMAL", "OPEN", "MI_HAKKOU", "試作")
    assert r["lots"] == [] and r["juchu_no"] is None
    row = (await db.query("SELECT touroku_shori FROM T_SEIZOU_SHIJI WHERE seizou_shiji_no = $1", [r["seizou_shiji_no"]]))[0]
    assert row["touroku_shori"] == ss.S_TOUROKU
    no = r["seizou_shiji_no"]

    async def ng(code, **kw):
        args = {"seihin_bop_id": semi, "hinmoku_id": h, "suuryou": 10, "nouki_bi": "2026-12-20"} | kw
        with pytest.raises(GyoumuError) as e:
            await ss.touroku(db, "takahashi", **args)
        assert e.value.code == code, e.value.message

    await ng("BOP_MI_SHOUNIN", seihin_bop_id=await _bop(db, "SEMI-2040", 3))   # 下書き
    await ng("BOP_HINMOKU_CHIGAI", hinmoku_id=await _hin(db, "MID-111"))
    await ng("SEIZOU_KYOTEN_FUSEI", kyoten_cd="TH1")                          # 別の法人の拠点
    await ng("SUURYOU_FUSEI", suuryou=0)
    await ng("SEIZOU_HIZUKE_FUSEI", nouki_bi="12/20")
    await ng("MASTER_NASHI", yuusendo="URGENT")
    await ng("SEIZOU_JUCHU_FUSEI", seihin_bop_id=fg, juchu_no=J7, gyou_no=9)
    assert len(await db.query("SELECT 1 FROM T_SEIZOU_SHIJI WHERE seizou_shiji_no LIKE 'MO-JP1-261127-%'")) == 1

    # 変更（None は変えない。備考は None で空にする）
    r = await ss.henkou(db, "takahashi", no, suuryou=150, nouki_bi="2026-12-18", yuusendo="LOW")
    assert (r["shiji_suuryou"], r["nouki_bi"], r["yuusendo_kbn"], r["bikou"]) == (D(150), "2026-12-18", "LOW", "試作")
    r = await ss.henkou(db, "takahashi", no, bikou=None)
    assert (r["shiji_suuryou"], r["bikou"]) == (D(150), None)
    with pytest.raises(GyoumuError) as e:   # 発行済（770）より少なくできない
        await ss.henkou(db, "takahashi", C, suuryou=700)
    assert e.value.code == "SEIZOU_SUURYOU_KAGEN"
    assert (await ss.henkou(db, "takahashi", C, suuryou=770))["shinchoku"] == "SHIKAKARI"

    # 取消：ロットのある指示はできない（打切りにする）
    with pytest.raises(GyoumuError) as e:
        await ss.torikeshi(db, "takahashi", C)
    assert e.value.code == "SEIZOU_TORIKESHI_FUKA"
    r = await ss.torikeshi(db, "takahashi", no, riyuu="重複")
    assert (r["joutai_kbn"], r["shinchoku"], r["kanryou_riyuu"], r["mi_chakushu_suu"], r["keikoku"]) == \
        ("CANCELLED", "TORIKESHI", "重複", 0, [])
    for f in (ss.torikeshi(db, "takahashi", no), ss.henkou(db, "takahashi", no, suuryou=1),
              ss.uchikiri(db, "takahashi", no, riyuu="x")):
        with pytest.raises(GyoumuError) as e:
            await f
        assert e.value.code == "SEIZOU_SHIJI_JOUTAI"

    # 打切り：理由が必須。ロットはそのまま
    with pytest.raises(GyoumuError) as e:
        await ss.uchikiri(db, "takahashi", DD, riyuu=" ")
    assert e.value.code == "SEIZOU_RIYUU_NASHI"
    r = await ss.uchikiri(db, "takahashi", DD, riyuu="客先の数量変更")
    assert (r["joutai_kbn"], r["shinchoku"], r["keikoku"], r["mikanryou_lot_suu"]) == ("CLOSED", "UCHIKIRI", [], 1)
    assert await _shiji_of(db, "JP1-0004821817") == DD
    assert DD not in [x["seizou_shiji_no"] for x in await ss.ichiran(db)]
    assert [x["seizou_shiji_no"] for x in await ss.ichiran(db, joutai_kbn="CLOSED")] == [DD]
    assert [x["seizou_shiji_no"] for x in await ss.ichiran(db, joutai_kbn="CANCELLED")] == [no]
    with pytest.raises(GyoumuError) as e:
        await ss.ichiran(db, joutai_kbn="XX")
    assert e.value.code == "MASTER_NASHI"
    with pytest.raises(GyoumuError) as e:
        await ss.shousai(db, "MO-NONE")
    assert e.value.code == "MASTER_NASHI"


async def test_hakkou_jougen_to_kenshou(db):
    """発行できるのは未完了で、製品BOP・品目・発行拠点が同じで、発行済＋今回 ≤ 指示数量のとき。"""
    set_clock(jst(27, 12))

    async def ng(code, shiji, qty, **kw):
        with pytest.raises(GyoumuError) as e:
            await _issue(db, shiji, qty, **kw)
        assert e.value.code == code, e.value.message
        return e.value

    e = await ng("SEIZOU_SHIJI_CHOUKA", E, 301)
    assert "300" in e.message or "301" in e.message
    e = await ng("SEIZOU_SHIJI_FUICCHI", E, 10, bop=("FG-7310-A", 3))
    assert e.detail["koumoku"] == "製品BOP"
    await ng("SEIZOU_SHIJI_JOUTAI", A, 1, bop=("MID-111", 1), itm="MID-111")   # 完了
    await ng("MASTER_NASHI", "MO-JP1-000000-0001", 1)
    kw = {"seihin_bop_id": await _bop(db, "SEMI-2040", 2), "hinmoku_id": await _hin(db, "SEMI-2030"), "suuryou": D(1)}
    with pytest.raises(GyoumuError) as ex:
        await ss.hakkou_kenshou(db, E, **(kw | {"hinmoku_id": await _hin(db, "MID-111")}), kyoten_id=await _kyoten_id(db, "JP1"))
    assert (ex.value.code, ex.value.detail["koumoku"]) == ("SEIZOU_SHIJI_FUICCHI", "品目")
    with pytest.raises(GyoumuError) as ex:
        await ss.hakkou_kenshou(db, E, **kw, kyoten_id=await _kyoten_id(db, "JP2"))
    assert (ex.value.code, ex.value.detail["koumoku"]) == ("SEIZOU_SHIJI_FUICCHI", "発行拠点")
    assert not await db.query("SELECT 1 FROM T_LOT WHERE genpinhyo_no = 'JP1-0004821803'")   # 失敗は採番も戻る

    r1 = await _issue(db, E, 200)
    assert r1["genpinhyo_no"] == "JP1-0004821803" and await _shiji_of(db, "JP1-0004821803") == E
    s = await ss.shousai(db, E)
    assert (s["shinchoku"], s["hakkou_suu"], s["mi_chakushu_suu"], s["mikanryou_lot_suu"]) == ("ICHIBU", D(200), D(100), 1)
    await ng("SEIZOU_SHIJI_CHOUKA", E, 101)
    await _issue(db, E, 100)
    s = await ss.shousai(db, E)
    assert (s["shinchoku"], s["mi_chakushu_suu"], s["joutai_kbn"]) == ("SHIKAKARI", 0, "OPEN")
    assert E not in [x["seizou_shiji_no"] for x in await ss.hakkou_kouho(db, "JP1")]
    await ng("SEIZOU_SHIJI_CHOUKA", E, 1)
    # 指示なしの発行は今までどおり
    r = await _issue(db, None, 5)
    assert await _shiji_of(db, r["genpinhyo_no"]) is None
    # 発行後に分割・不良で数量が変わっても発行済は変わらない
    set_clock(jst(27, 13))
    await lot_henkan.bunkatsu(db, "takahashi", r1["genpinhyo_no"], [50], "JP1", henkan_riyuu_kbn="OTHER")
    assert (await ss.shousai(db, E))["hakkou_suu"] == D(300)
    await assert_balances(db)


async def test_keishou(db):
    """完了の産出・不良、分割は受け継ぐ。統合は全部同じ指示のときだけ。受入は受け継がない。"""
    no = "JP1-0004821802"
    set_clock(jst(27, 8, 35))
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1001", sagyouku_cd="PL1")
    set_clock(jst(27, 8, 50))
    await kj.furyou_touroku(db, "takahashi", j["koutei_jisseki_id"], {"DAKON": 4})
    r = await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=496)
    assert [x["genpinhyo_no"] for x in r["lots"]] == [no, "JP1-0004821803"]
    assert await _shiji_of(db, "JP1-0004821803") == B
    b = await ss.shousai(db, B)
    assert (b["hakkou_suu"], b["mikanryou_lot_suu"]) == (D(500), 1)       # 不良のロットは処置待ち（工程の残る仕掛でない）
    assert b["uchiwake"]["SHIKAKARI"] == {"lot_suu": 2, "suuryou": [{"suuryou": D(500), "tani": "個"}]}

    # 分割は元のロットの指示を受け継ぐ。同じ指示どうしの統合も受け継ぐ
    set_clock(jst(27, 10))
    sp = await lot_henkan.bunkatsu(db, "takahashi", "JP1-0004821808", [50], "JP1", henkan_riyuu_kbn="OTHER")
    piece = sp["shin_lots"][0]["genpinhyo_no"]
    assert await _shiji_of(db, piece) == C
    tg = await lot_henkan.tougou(db, "takahashi", ["JP1-0004821808", piece], "JP1", henkan_riyuu_kbn="OTHER")
    assert await _shiji_of(db, tg["shin_lot"]["genpinhyo_no"] if "shin_lot" in tg else tg["genpinhyo_no"]) == C
    c = await ss.shousai(db, C)
    assert (c["hakkou_suu"], c["mikanryou_lot_suu"]) == (D(770), 2)

    # 違う指示（または指示なし）との統合は指示なし。元の指示から見ると残りから消える（発行済は変わらない）
    x = await _issue(db, E, 100)
    tg = await lot_henkan.tougou(db, "takahashi", ["JP1-0004821814", x["genpinhyo_no"]], "JP1", henkan_riyuu_kbn="OTHER")
    new = tg["shin_lot"]["genpinhyo_no"] if "shin_lot" in tg else tg["genpinhyo_no"]
    assert await _shiji_of(db, new) is None
    c = await ss.shousai(db, C)
    assert (c["hakkou_suu"], c["mikanryou_lot_suu"], c["uchiwake"]["SHIKAKARI"]["lot_suu"]) == (D(770), 1, 1)
    assert (await ss.shousai(db, E))["hakkou_suu"] == D(100)

    # 受入で作るロットは指示を持たない
    set_clock(jst(27, 11))
    u = await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=await _hin(db, "FG-9100"),
                          suuryou=10, torihikisaki_cd="T-SUP01", hokan_basho_cd="SHELF")
    assert await _shiji_of(db, u["lot"]["genpinhyo_no"]) is None
    await assert_balances(db)


async def test_kanryou_jidou_to_modoshi(db):
    """完了は自動で付け外しする（数量の変更・発行・完了の取消）。表示はロットから数え直す。"""
    set_clock(jst(27, 12))
    assert await _hozon(db, A) == "DONE"
    r = await ss.henkou(db, "takahashi", A, suuryou=250)
    assert (r["joutai_kbn"], r["shinchoku"], r["mi_chakushu_suu"]) == ("OPEN", "ICHIBU", D(50))
    assert await _hozon(db, A) == "OPEN"
    r = await ss.henkou(db, "takahashi", A, suuryou=200)
    assert (r["joutai_kbn"], await _hozon(db, A)) == ("DONE", "DONE")
    # 完了の指示は発行できない。変更はできる
    assert (await ss.henkou(db, "takahashi", A, nouki_bi="2026-12-01"))["joutai_kbn"] == "DONE"

    # 最後の完了を取り消すとロットが仕掛に戻り、指示も未完了に戻る
    l = await lot(db, "JP1-0004790911")
    jid = (await db.query("SELECT koutei_jisseki_id FROM T_KOUTEI_JISSEKI WHERE lot_id = $1 AND joutai_kbn = 'DONE' "
                          "ORDER BY koutei_jisseki_id DESC LIMIT 1", [l["lot_id"]]))[0]["koutei_jisseki_id"]
    await kj.kanryou_torikeshi(db, "takahashi", jid)
    assert (await lot(db, "JP1-0004790911"))["koutei_joutai_kbn"] == "WAIT"
    assert await _hozon(db, A) == "OPEN"
    a = await ss.shousai(db, A)
    assert (a["joutai_kbn"], a["shinchoku"], a["mikanryou_lot_suu"]) == ("OPEN", "SHIKAKARI", 1)
    # 呼び忘れがあっても表示はロットから数え直す
    await db.execute("UPDATE T_SEIZOU_SHIJI SET joutai_kbn = 'DONE' WHERE seizou_shiji_no = $1", [A])
    assert (await ss.shousai(db, A))["joutai_kbn"] == "OPEN"
    assert await ss.joutai_minaoshi(db, "takahashi", seizou_shiji_ids=[a_id := (await db.query(
        "SELECT seizou_shiji_id FROM T_SEIZOU_SHIJI WHERE seizou_shiji_no = $1", [A]))[0]["seizou_shiji_id"]]) == [A]
    assert await ss.joutai_minaoshi(db, "takahashi", seizou_shiji_ids=[a_id]) == []
    await assert_balances(db)


async def test_keikoku(db):
    """3つの警告は製造拠点の暦日と稼働日で数え、未完了の指示だけに出す。納期遅れのときは遅れ見込みを重ねない。"""
    set_clock(jst(25, 12))
    by = {r["seizou_shiji_no"]: r for r in await ss.ichiran(db)}
    assert _codes(by[E]) == [] and by[E]["chakushu_kigen"] == "2026-11-26" and by[E]["kyou"] == "2026-11-25"
    set_clock(jst(27, 12))
    by = {r["seizou_shiji_no"]: r for r in await ss.ichiran(db)}
    e = by[E]["keikoku"][0]
    assert (e["code"], e["level"], e["detail"]["seizou_shiji_no"]) == ("SEIZOU_HAKKOU_OKURE", "WARN", E)
    assert e["detail"]["kigen_bi"] == "2026-11-26" and "300" in e["detail"]["mi_chakushu"]
    o = by[DD]["keikoku"][0]
    assert (o["code"], o["detail"]["nouki_bi"], o["detail"]["seizou_shiji_no"]) == ("SEIZOU_NOUKI_OKURE", "2026-11-26", DD)
    # 遅れ見込み：仕掛の仕上がり見込みが納期の後
    mikomi = by[B]["mikomi_bi"]
    assert mikomi and _codes(by[B]) == []
    await ss.henkou(db, "takahashi", B, nouki_bi=(date.fromisoformat(mikomi).replace(day=date.fromisoformat(mikomi).day - 1))
                    .isoformat())
    b = await ss.shousai(db, B)
    assert _codes(b) == ["SEIZOU_OKURE_MIKOMI"]
    assert (b["keikoku"][0]["detail"]["genpinhyo_no"], b["keikoku"][0]["detail"]["mikomi_bi"]) == ("JP1-0004821802", mikomi)
    # 納期を過ぎれば納期遅れだけ（遅れ見込みを重ねない）
    set_clock(jst(30, 12).replace(month=12, day=7))
    b = await ss.shousai(db, B)
    assert _codes(b) == ["SEIZOU_NOUKI_OKURE"]
    e = await ss.shousai(db, E)
    assert _codes(e) == ["SEIZOU_NOUKI_OKURE", "SEIZOU_HAKKOU_OKURE"]
    # 完了・打切りの指示には出さない（A の納期 11/30 は過ぎている）
    assert (await ss.shousai(db, A))["keikoku"] == []


def test_kadoubi():
    hol = {date(2026, 12, 5), date(2026, 12, 6)}
    assert ss.kadoubi_tasu(date(2026, 12, 4), 1, hol) == date(2026, 12, 7)
    assert ss.kadoubi_tasu(date(2026, 12, 4), 0, hol) == date(2026, 12, 4)
    assert ss.kadoubi_hiku(date(2026, 12, 7), 1, hol) == date(2026, 12, 4)
    assert ss.kadoubi_hiku(date(2026, 12, 9), 3, set()) == date(2026, 12, 6)


async def test_sagyou_list_jun(db):
    """作業リスト：急ぎ → 通常と指示なし → 低、納期の早い順（指示なしは後）、現品票番号。"""
    set_clock(jst(27, 12))

    async def jun():
        return [x["genpinhyo_no"][-4:] for x in (await kj.sagyou_list(db, "JP1"))["chakushu_dekiru"]]

    s = (await kj.sagyou_list(db, "JP1"))["chakushu_dekiru"]
    # 0901（リードフレーム個片のかんばんが在庫切れ）は急ぎと同じ順位で、納期なしなので急ぎの指示の後（DESIGN_NOTES 194）
    assert [(x["genpinhyo_no"][-4:], x["seizou_shiji_no"], x["nouki_bi"], x["yuusendo_kbn"], x["nouki_okure"], x["zaiko_kire"])
            for x in s[:5]] == [
        ("1802", B, "2026-12-25", "HIGH", False, False), ("0901", None, None, None, False, True),
        ("1817", DD, "2026-11-26", "NORMAL", True, False), ("0912", G, "2026-12-10", "NORMAL", False, False),
        ("1808", C, "2027-01-15", "NORMAL", False, False)]
    base = await jun()
    assert base[:6] == ["1802", "0901", "1817", "0912", "1808", "1814"] and base[6:] == sorted(base[6:])
    await ss.henkou(db, "takahashi", C, yuusendo="HIGH")
    await ss.henkou(db, "takahashi", DD, yuusendo="LOW")
    assert await jun() == ["1802", "1808", "1814", "0901", "0912"] + base[6:] + ["1817"]
    assert kj.sagyou_jun({"yuusendo_kbn": None, "nouki_bi": None, "genpinhyo_no": "X"}) == (1, "9999-12-31", "X")


async def test_lot_yomikomi_shiji_kire(db):
    """読込（工程実績入力の作業画面）の製造指示・納期遅れ・在庫切れは、作業リストの行と同じ（SmartCraft風の作業カードに出す）。"""
    set_clock(jst(27, 12))
    s = (await kj.sagyou_list(db, "JP1"))["chakushu_dekiru"]
    for x in s[:5]:   # 急ぎ・在庫切れ（指示なし）・納期遅れ・通常を含む
        lot_ = (await kj.lot_yomikomi(db, x["genpinhyo_no"], "JP1"))["lot"]
        assert (lot_["seizou_shiji_no"], lot_["seizou_nouki_bi"], lot_["seizou_yuusendo_kbn"], lot_["seizou_nouki_okure"],
                lot_["zaiko_kire"]) == (x["seizou_shiji_no"], x["nouki_bi"], x["yuusendo_kbn"], x["nouki_okure"],
                                        x["zaiko_kire"])
    assert {x["genpinhyo_no"][-4:] for x in s[:5] if x["zaiko_kire"]} == {"0901"}
    assert {x["genpinhyo_no"][-4:] for x in s[:5] if x["nouki_okure"]} == {"1817"}


async def test_alert_seizou_okure(db):
    set_clock(jst(27, 12))

    async def al():
        return next(a for a in await kanri.alert_hantei(db, "A") if a["taishou_kbn"] == "SEIZOU_OKURE")

    a = await al()
    assert (a["alert_rule_cd"], a["taishou_mei"], a["kensuu"]) == ("AL-SEIZOU", "製造指示の遅れ", 2)
    assert a["items"] == [f"{E}　SEMI-2030　納期 2026-12-03　着手遅れ", f"{DD}　SEMI-2030　納期 2026-11-26　納期遅れ"]
    await ss.uchikiri(db, "takahashi", DD, riyuu="客先の数量変更")
    await ss.henkou(db, "takahashi", E, nouki_bi="2027-03-31")
    assert (await al())["kensuu"] == 0
    assert not [a for a in await kanri.alert_hantei(db, "B") if a["taishou_kbn"] == "SEIZOU_OKURE"]


async def test_juchu_kara(db):
    """受注の行から作る：初期値と不足の目安、受注の詳細に作った指示（取消を含む）。"""
    set_clock(jst(27, 12))
    k = await ss.juchu_kara(db, J7, 1)
    assert (k["itm_cd"], k["kyoten_cd"], k["nouki_bi"], k["fusoku"]) == ("FG-7310-A", "JP1", "2026-12-15", D(0))
    assert [b["han"] for b in k["bop"]] == [3] and [x["seizou_shiji_no"] for x in k["shiji"]] == [F]
    await ss.torikeshi(db, "takahashi", F)
    k = await ss.juchu_kara(db, J7, 1)
    assert k["fusoku"] == D(30) and [x["joutai_kbn"] for x in k["shiji"]] == ["CANCELLED"]
    r = await ss.touroku(db, "takahashi", seihin_bop_id=k["bop"][0]["seihin_bop_id"], hinmoku_id=await _hin(db, "SEMI-2030"),
                         suuryou=20, nouki_bi="2026-12-10", juchu_no=J7, gyou_no=1)
    assert (r["juchu_no"], r["gyou_no"]) == (J7, 1)
    assert (await ss.juchu_kara(db, J7, 1))["fusoku"] == D(10)       # 未発行の 20 を引く（同じ単位）
    d = await juchu.juchu_shousai(db, J7)
    g = next(m for m in d["meisai"] if m["gyou_no"] == 1)
    assert [(x["seizou_shiji_no"], x["joutai_kbn"]) for x in g["seizou_shiji"]] == [(F, "CANCELLED"), (r["seizou_shiji_no"], "OPEN")]
    m = await ss.juchu_meisai_betsu(db, [])
    assert m == {}
    # 完了した受注の行からは作れない
    done = (await db.query("SELECT juchu_no FROM T_JUCHU WHERE kokyaku_chuumon_no = 'C5001-PO-7701'"))[0]["juchu_no"]
    for f in (ss.juchu_kara(db, done, 1),
              ss.touroku(db, "takahashi", seihin_bop_id=k["bop"][0]["seihin_bop_id"], hinmoku_id=await _hin(db, "SEMI-2030"),
                         suuryou=1, nouki_bi="2026-12-10", juchu_no=done, gyou_no=1)):
        with pytest.raises(GyoumuError) as e:
            await f
        assert e.value.code == "SEIZOU_JUCHU_FUSEI"


async def test_kengen_seizou_shiji(db):
    rows = await db.query("""SELECT r.role_cd, k.kengen_kbn FROM M_ROLE_KENGEN k JOIN M_ROLE r ON r.role_id = k.role_id
                              WHERE k.kinou_cd = 'SEIZOU_SHIJI' AND k.sakujo_flg = 0 ORDER BY 1""")
    assert [(x["role_cd"], x["kengen_kbn"]) for x in rows] == [("EIGYOU", "READ"), ("LEADER", "WRITE"), ("OPERATOR", "READ")]


async def test_upgrade_adds_seizou_shiji(db):
    """製造指示の無い版の DB に migrate.upgrade が表・列・区分・CHECK・権限・アラート条件を足す（schema.sql と同じ定義。
    T_LOT に足す列は末尾に付くので、列の位置だけは比べない）。"""
    from genpin.db import migrate
    sql = """SELECT table_name, column_name, data_type, numeric_precision, numeric_scale, is_nullable, column_default,
                    CASE WHEN table_name = 't_lot' THEN 0 ELSE ordinal_position END AS ordinal_position
               FROM information_schema.columns WHERE table_schema = 'public'
                AND (table_name = 't_seizou_shiji' OR (table_name = 't_lot' AND column_name = 'seizou_shiji_id'))
              ORDER BY table_name, column_name"""
    ck = """SELECT c.conname, pg_get_constraintdef(c.oid) AS d FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
             WHERE t.relname = 't_seizou_shiji' OR c.conname IN ('ck_m_alert_rule_1', 'fk_t_lot_seizou_shiji_id') ORDER BY 1"""
    ix = "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 't_seizou_shiji' OR indexname LIKE 'ix_t_lot_seizou%' ORDER BY 1"
    cd = """SELECT code_shubetsu, code FROM M_CODE WHERE code_shubetsu IN ('T_SEIZOU_SHIJI.JOUTAI_KBN', 'YUUSENDO_KBN',
              'SEIZOU_SHINCHOKU') OR (code_shubetsu = 'M_ALERT_RULE.TAISHOU_KBN' AND code = 'SEIZOU_OKURE') ORDER BY 1, 2"""
    kg = "SELECT role_id, kengen_kbn FROM M_ROLE_KENGEN WHERE kinou_cd = 'SEIZOU_SHIJI' AND sakujo_flg = 0 ORDER BY 1"
    before = [await db.query(q) for q in (sql, ck, ix, cd, kg)]
    assert all(before)
    rules = await db.query("SELECT alert_rule_cd, taishou_kbn, tsuuchisaki FROM M_ALERT_RULE WHERE taishou_kbn = 'SEIZOU_OKURE'")
    # 製造指示の無い版には、後から足した製造指示充当・引継ぎ前の製造指示・かんばんも無い（DESIGN_NOTES 187・191）
    await db.exec_script("""DROP TABLE T_SEIZOU_SHIJI_JUUTOU; DROP TABLE M_KANBAN; ALTER TABLE T_LOT DROP COLUMN MAE_SEIZOU_SHIJI_ID;
                            DELETE FROM M_ALERT_RULE WHERE taishou_kbn = 'KANBAN_KIRE';
                            DELETE FROM M_ROLE_KENGEN WHERE kinou_cd = 'KANBAN';
                            DELETE FROM M_CODE WHERE code_shubetsu = 'T_SEIZOU_SHIJI_JUUTOU.JUUTOU_KBN'
                               OR (code_shubetsu = 'M_ALERT_RULE.TAISHOU_KBN' AND code = 'KANBAN_KIRE');""")
    # 製造指示が無い版には使用期限の変更履歴・アラートの対象「使用期限」も、装置状態履歴・アラートの対象「装置の長い停止」も無い
    # （DESIGN_NOTES 177, 185）
    await db.exec_script("""DROP TABLE T_SOUCHI_JOUTAI_RIREKI;
                            DELETE FROM M_ALERT_RULE WHERE taishou_kbn = 'SOUCHI_TEISHI';""")
    await db.exec_script("""DROP TABLE T_LOT_KIGEN_RIREKI;
                            DELETE FROM M_ALERT_RULE WHERE taishou_kbn IN ('KIGEN_GIRE', 'KIGEN_MAJIKA');""")
    await db.exec_script("""ALTER TABLE T_LOT DROP COLUMN SEIZOU_SHIJI_ID; DROP TABLE T_SEIZOU_SHIJI;
                            DELETE FROM M_ROLE_KENGEN WHERE kinou_cd = 'SEIZOU_SHIJI';
                            DELETE FROM M_ALERT_RULE WHERE taishou_kbn = 'SEIZOU_OKURE';
                            ALTER TABLE M_ALERT_RULE DROP CONSTRAINT CK_M_ALERT_RULE_1;
                            ALTER TABLE M_ALERT_RULE ADD CONSTRAINT CK_M_ALERT_RULE_1 CHECK (TAISHOU_KBN IN
                              ('STAGNATION', 'LONG_HOLD', 'STOCK_DIFF', 'INTEG_ERROR', 'NOUKI_OKURE', 'HIKIATE_FUSOKU',
                               'HIKIATE_KAIJO'));
                            DELETE FROM M_CODE WHERE code_shubetsu IN ('T_SEIZOU_SHIJI.JOUTAI_KBN', 'YUUSENDO_KBN', 'SEIZOU_SHINCHOKU')
                               OR (code_shubetsu = 'M_ALERT_RULE.TAISHOU_KBN' AND code = 'SEIZOU_OKURE');""")
    done = await migrate.upgrade(db)
    assert {"ck_m_alert_rule_1:SEIZOU_OKURE", "t_seizou_shiji.seizou_shiji_id", "t_lot.seizou_shiji_id"} <= set(done)
    assert [await db.query(q) for q in (sql, ck, ix, cd, kg)] == before
    assert await db.query("SELECT alert_rule_cd, taishou_kbn, tsuuchisaki FROM M_ALERT_RULE "
                          "WHERE taishou_kbn = 'SEIZOU_OKURE'") == rules
    assert await migrate.upgrade(db) == []
    assert await ss.ichiran(db) == []
