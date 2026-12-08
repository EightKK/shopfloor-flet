"""(y) 設計レビューで見つかった不具合の修正：実行・品質（DESIGN_NOTES 152〜154）。

152 一緒に加工した2本目以降の対象ロットの保留・不合格を、再開・完了で確かめる（トレースの一括保留の経路も）。
153 作業中の判定を、最初の対象だけでなく一緒に加工する対象（T_KOUTEI_JISSEKI_LOT の TARGET）でも行う（処置など）。
154 いま不合格のロットは、合格・条件付きの検査で品質状態を変えない。項目に NG があるのに総合判定＝合格は業務エラー。
"""
from decimal import Decimal as D

import pytest

from genpin.services import hinshitsu as hs, idou, koutei_jisseki as kj, lot_henkan, trace
from genpin.services.errors import GyoumuError
from conftest import assert_balances, lot, step_id

A, B = "JP1-0004821802", "JP1-0004821814"     # メッキ・膜厚選別（品目が変わる）で一緒に加工する2本
MATS = ["JP1-0004790301", "JP1-0004790355", "JP1-0004790356", "JP1-0004790461", "JP1-0004790268"]
NG_NO = "JP1-0004821803"                        # 前処理の完了で切り出す不良ロット（品質＝不合格）


async def _to_mekki(db, no):
    l = await lot(db, no)
    while l["genzai_koutei_group_step_id"] != await step_id(db, "G-SM", 30):
        j = await kj.kaishi(db, "takahashi", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1001",
                            souchi_cd="CL-120-01" if l["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 10) else None)
        await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=l["genzai_suuryou"])
        l = await lot(db, no)


async def _issho(db) -> int:
    """A を着手し、B を一緒に加工する対象に加え、部材を読み込んだ工程実績の ID。"""
    await _to_mekki(db, A)
    await _to_mekki(db, B)
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=A, kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="PL-300-07")
    jid = j["koutei_jisseki_id"]
    await kj.taishou_tsuika(db, "takahashi", jid, B)
    for m in MATS:
        await kj.buzai_scan(db, "takahashi", jid, m)
    return jid


async def _kanryou(db, jid):
    total = D((await lot(db, A))["genzai_suuryou"]) + D((await lot(db, B))["genzai_suuryou"])
    return await kj.kanryou(db, "takahashi", jid, rank_suu={"A": total - 100, "B": 90}, furyou={"MURA": 10})


# ---------------------------------------------------------------------------
# 152 再開・完了で対象ロットのすべてを確かめる
# ---------------------------------------------------------------------------
async def test_saikai_kanryou_2honme_horyuu(db):
    jid = await _issho(db)
    h = await kj.horyuu(db, "yamada", B, "QUALITY", "品質の調査")      # 2本目の保留でも作業は中断になる
    assert h["chuudan_koutei_jisseki_id"] == jid
    with pytest.raises(GyoumuError) as e:
        await kj.saikai(db, "takahashi", jid)
    assert e.value.code == "HORYUU_CHUU" and B in e.value.message and "品質の調査" in e.value.message
    with pytest.raises(GyoumuError) as e:                             # 中断のままの完了も止める
        await _kanryou(db, jid)
    assert e.value.code == "HORYUU_CHUU" and B in e.value.message
    b = await lot(db, B)
    assert (b["butsuri_joutai_kbn"], b["horyuu_flg"]) == ("WIP", 1)   # 消費されていない
    # 保留が晴れれば再開・完了できる
    await kj.horyuu_kaijo(db, "yamada", B)
    assert (await kj.saikai(db, "takahashi", jid))["joutai_kbn"] == "STARTED"
    r = await _kanryou(db, jid)
    assert r["kekka"]["taishou"] == [A, B]
    await assert_balances(db)


async def test_kanryou_2honme_fugoukaku(db):
    jid = await _issho(db)
    await db.execute("UPDATE T_LOT SET hinshitsu_joutai_kbn = 'FAIL' WHERE genpinhyo_no = $1", [B])
    with pytest.raises(GyoumuError) as e:
        await _kanryou(db, jid)
    assert e.value.code == "FUGOUKAKU" and B in e.value.message
    assert (await lot(db, B))["butsuri_joutai_kbn"] == "WIP"


async def test_kanryou_ikkatsu_horyuu(db):
    """トレースの一括保留は、保留（kj.horyuu）と同じく作業中の工程実績を中断にする（DESIGN_NOTES 159）。
    保留中の対象ロットは完了できない（最初の対象も、2本目も）。"""
    for no in (B, A):
        await db.restore("base")
        jid = await _issho(db)
        r = await trace.eikyou_ikkatsu_horyuu(db, "yamada", no, houkou="KOUKOU", bikou="成分異常")
        assert no in r["horyuu"]
        assert r["chuudan_koutei_jisseki_ids"] == [jid]
        assert (await kj.jisseki_shousai(db, jid))["joutai_kbn"] == "PAUSED"    # 中断になり、作業時間に数えない
        kukan = await db.query("SELECT shuuryou_nichiji FROM T_KOUTEI_JISSEKI_KUKAN WHERE koutei_jisseki_id = $1 "
                               "AND sakujo_flg = 0", [jid])
        assert kukan and all(k["shuuryou_nichiji"] is not None for k in kukan)
        with pytest.raises(GyoumuError) as e:
            await _kanryou(db, jid)
        assert e.value.code == "HORYUU_CHUU" and no in e.value.message
        out = await db.query("SELECT 1 AS x FROM T_LOT_HENKAN WHERE koutei_jisseki_id = $1", [jid])
        assert out == []                                                         # 何も記録しない
        await assert_balances(db)


async def test_kanryou_saisho_no_taishou_horyuu(db):
    """品目が変わらない工程でも、保留で中断した工程実績は保留のままでは完了できない。"""
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=A, kyoten_cd="JP1", sagyousha_cd="S1001")
    await kj.horyuu(db, "yamada", A, "INVEST", "調査")
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=(await lot(db, A))["genzai_suuryou"])
    assert e.value.code == "HORYUU_CHUU" and A in e.value.message


async def test_kanryou_2honme_shiyou_fuka(db):
    """2本目の数量が着手時より減っている（使えない状態）なら LOT_SHIYOU_FUKA（CHECK 違反にしない）。"""
    jid = await _issho(db)
    await db.execute("UPDATE T_LOT SET genzai_suuryou = 0 WHERE genpinhyo_no = $1", [B])
    with pytest.raises(GyoumuError) as e:
        await _kanryou(db, jid)
    assert e.value.code == "LOT_SHIYOU_FUKA" and B in e.value.message


# ---------------------------------------------------------------------------
# 153 2本目以降の対象ロットも作業中として扱う
# ---------------------------------------------------------------------------
async def test_2honme_wa_shochi_dekinai(db):
    jid = await _issho(db)
    for kbn in ("SCRAP", "CONCESSION", "REWORK"):
        with pytest.raises(GyoumuError) as e:
            await hs.shochi_kettei(db, "yamada", B, kbn)
        assert e.value.code == "SAGYOU_CHUU_SHOCHI" and B in e.value.message
    info = await hs.lot_hinshitsu(db, B)
    assert info["sagyou_chuu"]
    b = await lot(db, B)
    assert (b["butsuri_joutai_kbn"], b["koutei_joutai_kbn"]) == ("WIP", "RUN")
    # 分割・移動も着手中として止まる（2本目にも工程状態＝着手中が立つ）
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.bunkatsu(db, "takahashi", B, [1], "JP1", henkan_riyuu_kbn="SAMPLE")
    assert e.value.code == "LOT_SHIYOU_FUKA"
    with pytest.raises(GyoumuError) as e:
        await idou.idou_shuppatsu(db, "takahashi", B, "JP2")
    assert e.value.code == "LOT_SHIYOU_FUKA"
    # 完了すれば数量は正しく減る（廃棄していないので CHECK 違反にならない）
    await _kanryou(db, jid)
    assert (await lot(db, B))["genzai_suuryou"] == D(0)
    assert not (await hs.lot_hinshitsu(db, B))["sagyou_chuu"]
    await assert_balances(db)


# ---------------------------------------------------------------------------
# 154 検査記録で不合格を戻さない・NG があるのに合格にしない
# ---------------------------------------------------------------------------
async def _ng_lot(db):
    """前処理の完了で不良ロット（品質＝不合格、保留・不適合なし）を切り出す。サンプルの外観検査の規格（SEMI-2040 A）を
    この品目（SEMI-2030）にも写して、検査を登録できるようにする。"""
    src = (await db.query("""SELECT s.kensa_kikaku_id, s.houjin_id, s.koutei_id FROM M_KENSA_KIKAKU s
                              JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id JOIN M_HINMOKU i ON i.hinmoku_id = s.hinmoku_id
                             WHERE p.koutei_cd = 'GAIKAN' AND i.itm_cd = 'SEMI-2040' AND i.sub1 = 'A'
                             ORDER BY s.han DESC LIMIT 1"""))[0]
    hid = (await lot(db, A))["hinmoku_id"]
    await db.execute("INSERT INTO M_KENSA_KIKAKU (houjin_id, hinmoku_id, koutei_id, han, joutai_kbn) VALUES ($1, $2, $3, 1, 'APPROVED')",
                     [src["houjin_id"], hid, src["koutei_id"]])
    nid = (await db.query("SELECT kensa_kikaku_id FROM M_KENSA_KIKAKU WHERE hinmoku_id = $1 AND koutei_id = $2",
                          [hid, src["koutei_id"]]))[0]["kensa_kikaku_id"]
    await db.execute("""INSERT INTO M_KENSA_KIKAKU_KOUMOKU (kensa_kikaku_id, koumoku_no, kensa_koumoku_mei, kagen, jougen,
                                                            hantei_houshiki_kbn)
                        SELECT $1, koumoku_no, kensa_koumoku_mei, kagen, jougen, hantei_houshiki_kbn
                          FROM M_KENSA_KIKAKU_KOUMOKU WHERE kensa_kikaku_id = $2 AND sakujo_flg = 0""",
                     [nid, src["kensa_kikaku_id"]])
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=A, kyoten_cd="JP1", sagyousha_cd="S1001")
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=496, furyou={"DAKON": 3, "IBUTSU": 1})
    n = await lot(db, NG_NO)
    assert (n["hinshitsu_joutai_kbn"], n["horyuu_flg"]) == ("FAIL", 0)


OK_MEISAI = [{"koumoku_no": 1, "hantei_kbn": "OK"}, {"koumoku_no": 2, "sokuteichi": "4.2"}]
NG_MEISAI = [{"koumoku_no": 1, "hantei_kbn": "OK"}, {"koumoku_no": 2, "sokuteichi": "5.5"}]


async def test_kensa_goukaku_demo_fugoukaku_no_mama(db):
    await _ng_lot(db)
    r = await hs.kensa_touroku(db, "yamada", NG_NO, "GAIKAN", meisai=OK_MEISAI, nukitori_suu=5)
    assert (r["hantei_kbn"], r["hinshitsu_sueoki"], r["futekigou_no"]) == ("PASS", True, None)
    assert r["lot"]["hinshitsu_joutai_kbn"] == "FAIL"
    k = await db.query("SELECT hantei_kbn FROM T_KENSA_KEKKA WHERE kensa_kekka_no = $1", [r["kensa_kekka_no"]])
    assert k[0]["hantei_kbn"] == "PASS"                                # 検査結果は記録する
    assert NG_NO in {x["genpinhyo_no"] for x in await hs.youshochi_ichiran(db)}
    # 条件付きでも同じ
    c = await hs.kensa_touroku(db, "yamada", NG_NO, "GAIKAN", meisai=OK_MEISAI, hantei_kbn="COND")
    assert c["hinshitsu_sueoki"] and c["lot"]["hinshitsu_joutai_kbn"] == "FAIL"
    # 処置（特別採用）で戻す
    s = await hs.shochi_kettei(db, "yamada", NG_NO, "CONCESSION")
    assert s["lot"]["hinshitsu_joutai_kbn"] == "COND"
    # 不合格でなくなったロットは、検査の判定のとおりになる
    p = await hs.kensa_touroku(db, "yamada", NG_NO, "GAIKAN", meisai=OK_MEISAI)
    assert (p["hinshitsu_sueoki"], p["lot"]["hinshitsu_joutai_kbn"]) == (False, "PASS")
    await assert_balances(db)


async def test_kensa_fugoukaku_wa_ima_doori(db):
    await _ng_lot(db)
    r = await hs.kensa_touroku(db, "yamada", NG_NO, "GAIKAN", meisai=NG_MEISAI)
    assert (r["hantei_kbn"], r["hinshitsu_sueoki"], r["lot"]["hinshitsu_joutai_kbn"]) == ("FAIL", False, "FAIL")
    assert r["futekigou_no"].startswith("NC-") and r["lot"]["horyuu_flg"] == 1
    await assert_balances(db)


async def test_kensa_ng_ga_aru_noni_goukaku(db):
    await _ng_lot(db)
    no = A                                                             # 前処理を終えた良品（未判定）
    with pytest.raises(GyoumuError) as e:
        await hs.kensa_touroku(db, "yamada", no, "GAIKAN", meisai=NG_MEISAI, hantei_kbn="PASS")
    assert e.value.code == "KENSA_HANTEI_FUSEI" and "2" in e.value.message
    assert await hs.kensa_rireki(db, no) == []                         # 何も記録しない
    with pytest.raises(GyoumuError) as e:                              # 下の関数でも同じ
        await kj.kensa_kekka_touroku(db, "yamada", no, "GAIKAN", "PASS",
                                     meisai=[{"koumoku_no": 1, "hantei_kbn": "NG"}, {"koumoku_no": 2, "sokuteichi": "4.2",
                                                                                   "hantei_kbn": "OK"}])
    assert e.value.code == "KENSA_HANTEI_FUSEI"
    # 条件付きは指定できる
    c = await hs.kensa_touroku(db, "yamada", no, "GAIKAN", meisai=NG_MEISAI, hantei_kbn="COND")
    assert (c["hantei_kbn"], c["lot"]["hinshitsu_joutai_kbn"], c["futekigou_no"]) == ("COND", "COND", None)


async def test_sagyouchuu_horyuu_wa_torikeshi_de_nukeru(db):
    """作業中に保留・不適合の起票をされたロットは、作業画面で中断中のまま見え（着手不可にしない）、着手を取り消してから
    処置できる（DESIGN_NOTES 160。以前は着手不可になって取消のボタンが出ず、処置も保留の解除もできなかった）。"""
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=A, kyoten_cd="JP1", sagyousha_cd="S1001")
    jid = j["koutei_jisseki_id"]
    await kj.horyuu(db, "yamada", A, "QUALITY", "外観の異常")
    await hs.futekigou_kihyou(db, "yamada", A, bikou="外観の異常")
    y = await kj.lot_yomikomi(db, A, "JP1")
    assert y["joutai"] == "CHUUDAN" and y["jisseki"]["koutei_jisseki_id"] == jid
    assert [e["code"] for e in y["errors"]] == ["HORYUU_CHUU"]
    for call in (lambda: kj.saikai(db, "takahashi", jid),
                 lambda: hs.shochi_kettei(db, "yamada", A, "SCRAP")):
        with pytest.raises(GyoumuError):                       # 再開も処置も止まる
            await call()
    await kj.chakushu_torikeshi(db, "takahashi", jid)          # 着手の取消で抜ける
    y = await kj.lot_yomikomi(db, A, "JP1")
    assert y["joutai"] == "CHAKUSHU_FUKA" and y["jisseki"] is None
    r = await hs.shochi_kettei(db, "yamada", A, "SCRAP")       # 取り消したので処置できる
    assert (await lot(db, A))["butsuri_joutai_kbn"] == "SCRAPPED" and r
    await assert_balances(db)
