"""(zc) 製造指示と次の製品への引継ぎ（DESIGN_NOTES 186〜189）：引き継いだロットは前の指示（中間品）から外れ、前の指示は完了のまま。
引継ぎで指示を選ぶと着手分が増える（製造指示充当＝引継ぎ）。残りを超える指示は選べない。指示なしでも引き継げる。
取消で前の指示に戻る。選び直し。移行（前の版で引継ぎにより指示を受け継いだロットを外す）。"""
from decimal import Decimal as D

import pytest

from genpin.db.base import set_clock
from genpin.services import koutei_jisseki as kj, seizou_shiji as ss
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst, lot

A = "MO-JP1-261122-0001"   # 中間品111 200。4790911 を発行した（完了）
G = "MO-JP1-261122-0006"   # 製品111X。4790912 を引継ぎで充てた
MACHI = "JP1-0004790911"   # 中間品111 の在庫 200（次の製品が未定）
SUMI = "JP1-0004790912"    # 111X に引き継いだ直後（150。指示なしで発行し、引継ぎで指示 G を選んだ）


async def _bop(db, itm_cd):
    return (await db.query("SELECT b.seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                           "WHERE i.itm_cd = $1 AND b.joutai_kbn = 'APPROVED'", [itm_cd]))[0]["seihin_bop_id"]


async def _hin(db, itm_cd):
    return (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = $1 AND sub1 = '' AND houjin_id = 1",
                           [itm_cd]))[0]["hinmoku_id"]


async def _shiji_of(db, no):
    r = await db.query("""SELECT s.seizou_shiji_no, m.seizou_shiji_no AS mae FROM T_LOT l
                            LEFT JOIN T_SEIZOU_SHIJI s ON s.seizou_shiji_id = l.seizou_shiji_id
                            LEFT JOIN T_SEIZOU_SHIJI m ON m.seizou_shiji_id = l.mae_seizou_shiji_id
                           WHERE l.genpinhyo_no = $1""", [no])
    return r[0]["seizou_shiji_no"], r[0]["mae"]


async def _x_shiji(db, suuryou, nouki="2026-12-20", yuusendo="NORMAL"):
    """製品111X の指示（中間品111 を発行する）を足す。"""
    r = await ss.touroku(db, "takahashi", seihin_bop_id=await _bop(db, "FG-111X"), hinmoku_id=await _hin(db, "MID-111"),
                         suuryou=suuryou, nouki_bi=nouki, kyoten_cd="JP1", yuusendo=yuusendo)
    return r["seizou_shiji_no"]


async def _s(db, no):
    r = await ss.shousai(db, no)
    return r["shinchoku"], r["chakushu_suu"], r["hakkou_suu"], r["hikitsugi_suu"], r["mi_chakushu_suu"]


async def test_sample(db):
    """サンプル：A（中間品）は発行で完了。G は 4790912 を引継ぎで充てて仕掛中。4790911 は A に付いたまま在庫。"""
    set_clock(jst(27, 12))
    assert (await _s(db, A))[0] == "KANRYOU"
    assert await _s(db, G) == ("SHIKAKARI", D(150), D(0), D(150), D(0))
    assert await _shiji_of(db, SUMI) == (G, None)
    assert await _shiji_of(db, MACHI) == (A, None)
    g = await ss.shousai(db, G)
    assert [(x["genpinhyo_no"], x["juutou_kbn"], x["genzai"]) for x in g["lots"]] == [(SUMI, "HIKITSUGI", True)]


async def test_hikitsugi_shiji_nashi_naka_kanryou(db):
    """指示を選ばずに引き継ぐ：ロットは A から外れ（前の指示に残す）、A は完了のまま。指示を選ばなければ候補の既定も無い。"""
    set_clock(jst(27, 12))
    k = await kj.hikitsugi_kouho(db, MACHI)
    x = next(c for c in k["kouho"] if c["itm_cd"] == "FG-111X")
    # G の残りは 0 なので選べない（候補には出すが足りない）。既定の指示は無い
    assert [(s["seizou_shiji_no"], s["nokori"], s["tariru"]) for s in x["shiji"]] == [(G, D(0), False)]
    assert x["shiji_kitei"] is None
    r = await kj.hikitsugi(db, "nakamura", MACHI, x["seihin_bop_id"])
    assert r["seizou_shiji_no"] is None
    assert await _shiji_of(db, MACHI) == (None, A)
    assert (await _s(db, A))[:2] == ("KANRYOU", D(200))
    # A の詳細には引き継いで外れたロットも発行の記録として残る（いまは紐づいていない）
    a = await ss.shousai(db, A)
    assert [(x["genpinhyo_no"], x["juutou_kbn"], x["genzai"], x["mikanryou"]) for x in a["lots"]] == \
        [(MACHI, "HAKKOU", False, False)]
    assert (await _s(db, G))[1] == D(150)
    await assert_balances(db)


async def test_hikitsugi_shiji_wo_erabu(db):
    """指示を選んで引き継ぐと着手分（引継ぎ）が増え、ロットはその指示に付く。既定は足りる最初の指示（優先度→納期）。"""
    set_clock(jst(27, 12))
    n1 = await _x_shiji(db, 150, nouki="2026-12-15")          # 足りない（200 > 150）
    n2 = await _x_shiji(db, 300, nouki="2026-12-25")
    n3 = await _x_shiji(db, 500, nouki="2026-12-18", yuusendo="HIGH")
    k = await kj.hikitsugi_kouho(db, MACHI)
    x = next(c for c in k["kouho"] if c["itm_cd"] == "FG-111X")
    assert [(s["seizou_shiji_no"], s["tariru"]) for s in x["shiji"]] == [(n3, True), (G, False), (n1, False), (n2, True)]
    assert x["shiji_kitei"] == n3
    assert (await _s(db, n2))[0] == "MI_HAKKOU"
    r = await kj.hikitsugi(db, "nakamura", MACHI, x["seihin_bop_id"], seizou_shiji_no=n2)
    assert r["seizou_shiji_no"] == n2
    assert await _s(db, n2) == ("ICHIBU", D(200), D(0), D(200), D(100))
    assert await _shiji_of(db, MACHI) == (n2, A)
    assert (await _s(db, A))[0] == "KANRYOU"
    l = await lot(db, MACHI)
    assert (l["butsuri_joutai_kbn"], l["koutei_joutai_kbn"]) == ("WIP", "WAIT")
    j = await db.query("""SELECT juutou_kbn, suuryou, tani FROM T_SEIZOU_SHIJI_JUUTOU WHERE lot_id = $1 AND sakujo_flg = 0
                           ORDER BY seizou_shiji_juutou_id""", [l["lot_id"]])
    assert [(x["juutou_kbn"], x["suuryou"], x["tani"]) for x in j] == [("HAKKOU", D(200), "個"), ("HIKITSUGI", D(200), "個")]
    # 指示の詳細には引き継いだロットが出る
    d = await ss.shousai(db, n2)
    assert [(x["genpinhyo_no"], x["juutou_kbn"], x["mikanryou"]) for x in d["lots"]] == [(MACHI, "HIKITSUGI", True)]
    await assert_balances(db)


async def test_hikitsugi_chouka(db):
    """残り（指示数量 − 着手分）を超える指示は選べない（赤）。品目・製品BOP の違う指示も選べない。"""
    set_clock(jst(27, 12))
    n1 = await _x_shiji(db, 150)
    bop = await _bop(db, "FG-111X")
    with pytest.raises(GyoumuError) as e:
        await kj.hikitsugi(db, "nakamura", MACHI, bop, seizou_shiji_no=n1)
    assert e.value.code == "SEIZOU_HIKITSUGI_CHOUKA"
    assert "残り（指示数量 − 着手分）は 150 個" in e.value.message
    with pytest.raises(GyoumuError) as e:
        await kj.hikitsugi(db, "nakamura", MACHI, bop, seizou_shiji_no=G)   # 残り 0
    assert e.value.code == "SEIZOU_HIKITSUGI_CHOUKA"
    with pytest.raises(GyoumuError) as e:   # 製品111Y に引き継ぐのに 111X の指示
        await kj.hikitsugi(db, "nakamura", MACHI, await _bop(db, "FG-111Y"), seizou_shiji_no=n1)
    assert e.value.code == "SEIZOU_SHIJI_FUICCHI"
    # 止めたときは何も変わらない
    assert await _shiji_of(db, MACHI) == (A, None)
    l = await lot(db, MACHI)
    assert (l["butsuri_joutai_kbn"], l["koutei_joutai_kbn"]) == ("STOCK", "DONE")
    assert (await _s(db, n1))[1] == D(0)


async def test_torikeshi_de_mae_no_shiji_ni_modoru(db):
    """引継ぎの取消：ロットは前の指示に戻り、引継ぎで充てた分は取り消される（G は未着手に戻る）。"""
    set_clock(jst(27, 12))
    r = await kj.hikitsugi_torikeshi(db, "nakamura", SUMI)
    assert r["lot"]["genpinhyo_no"] == SUMI
    assert await _shiji_of(db, SUMI) == (None, None)   # 4790912 は指示なしで発行した
    l = await lot(db, SUMI)
    assert (l["itm_cd"], l["butsuri_joutai_kbn"], l["koutei_joutai_kbn"]) == ("MID-111", "STOCK", "DONE")
    assert await _s(db, G) == ("MI_HAKKOU", D(0), D(0), D(0), D(150))
    assert (await _s(db, A))[0] == "KANRYOU"
    # 戻したロットはもう一度 G に引き継げる
    x = next(c for c in (await kj.hikitsugi_kouho(db, SUMI))["kouho"] if c["itm_cd"] == "FG-111X")
    assert x["shiji_kitei"] == G
    await kj.hikitsugi(db, "nakamura", SUMI, x["seihin_bop_id"], seizou_shiji_no=G)
    assert await _s(db, G) == ("SHIKAKARI", D(150), D(0), D(150), D(0))
    assert await _shiji_of(db, SUMI) == (G, None)
    # A の指示のロット（4790911）も、引き継いで取り消せば A に戻る
    await kj.hikitsugi(db, "nakamura", MACHI, x["seihin_bop_id"])
    assert await _shiji_of(db, MACHI) == (None, A)
    await kj.hikitsugi_torikeshi(db, "nakamura", MACHI)
    assert await _shiji_of(db, MACHI) == (A, None)
    assert await _s(db, A) == ("KANRYOU", D(200), D(200), D(0), D(0))
    await assert_balances(db)


async def test_erabinaoshi(db):
    """引き継いだ直後に指示だけを選び直す・指示なしにする・製品を選び直す。前の指示（引継ぎ前の指示）はそのまま。"""
    set_clock(jst(27, 12))
    n1 = await _x_shiji(db, 300)
    x = await _bop(db, "FG-111X")
    await kj.hikitsugi(db, "nakamura", SUMI, x, seizou_shiji_no=n1)       # 同じ製品で指示だけ G → n1
    assert await _shiji_of(db, SUMI) == (n1, None)
    assert (await _s(db, G))[1] == D(0) and (await _s(db, n1))[1] == D(150)
    k = await kj.hikitsugi_kouho(db, SUMI)
    c = next(c for c in k["kouho"] if c["genzai"])
    assert [s["seizou_shiji_no"] for s in c["shiji"] if s["genzai"]] == [n1]
    await kj.hikitsugi(db, "nakamura", SUMI, x)                            # 指示なしに
    assert await _shiji_of(db, SUMI) == (None, None)
    assert (await _s(db, n1))[1] == D(0)
    await kj.hikitsugi(db, "nakamura", SUMI, await _bop(db, "FG-111Y"))   # 製品を 111Y に選び直す
    assert await _shiji_of(db, SUMI) == (None, None)
    assert (await lot(db, SUMI))["seihin_bop_id"] == await _bop(db, "FG-111Y")
    n = await db.query("""SELECT count(*)::int AS n FROM T_SEIZOU_SHIJI_JUUTOU j JOIN T_LOT l ON l.lot_id = j.lot_id
                           WHERE l.genpinhyo_no = $1 AND j.juutou_kbn = 'HIKITSUGI' AND j.sakujo_flg = 0""", [SUMI])
    assert n[0]["n"] == 0
    await kj.hikitsugi_torikeshi(db, "nakamura", SUMI)
    assert await _shiji_of(db, SUMI) == (None, None)
    assert (await lot(db, SUMI))["itm_cd"] == "MID-111"
    await assert_balances(db)


async def test_shousai_hikitsugi_dekiru(db):
    """未着手の残る指示の詳細には引き継げる在庫が出る（足りるかどうかの印つき）。"""
    set_clock(jst(27, 12))
    n1 = await _x_shiji(db, 300)
    d = await ss.shousai(db, n1)
    assert [(x["genpinhyo_no"], x["suuryou"], x["tariru"], x["erabenai"]) for x in d["hikitsugi_lots"]] == \
        [(MACHI, D(200), True, False)]
    n2 = await _x_shiji(db, 100)
    assert [(x["genpinhyo_no"], x["tariru"]) for x in (await ss.shousai(db, n2))["hikitsugi_lots"]] == [(MACHI, False)]
    # 着手の残らない指示（G）には出さない
    assert (await ss.shousai(db, G))["hikitsugi_lots"] == []


async def test_ikou(db):
    """移行：製造指示充当の無い版（引継ぎでロットが前の指示を受け継いだまま）の DB を upgrade で移す。
    発行の充当を作り、引き継いだロットは前の指示から外して前の指示に残す。"""
    from genpin.db import migrate
    set_clock(jst(27, 12))
    # 前の版：4790912 は A の指示で発行し、A の指示のまま 111X に引き継がれていた（前の版の A の発行済は 350）。充当の表・引継ぎ前の指示・かんばんは無い
    await db.execute("UPDATE T_LOT SET seizou_shiji_id = (SELECT seizou_shiji_id FROM T_SEIZOU_SHIJI WHERE seizou_shiji_no = $1) "
                     "WHERE genpinhyo_no = $2", [A, SUMI])
    await db.exec_script("""DROP TABLE T_SEIZOU_SHIJI_JUUTOU; DROP TABLE M_KANBAN; ALTER TABLE T_LOT DROP COLUMN MAE_SEIZOU_SHIJI_ID;
                            DELETE FROM M_ALERT_RULE WHERE taishou_kbn = 'KANBAN_KIRE';
                            DELETE FROM M_ROLE_KENGEN WHERE kinou_cd = 'KANBAN';
                            DELETE FROM M_CODE WHERE code_shubetsu = 'T_SEIZOU_SHIJI_JUUTOU.JUUTOU_KBN'
                               OR (code_shubetsu = 'M_ALERT_RULE.TAISHOU_KBN' AND code = 'KANBAN_KIRE');""")
    done = await migrate.upgrade(db)
    assert {"t_lot.mae_seizou_shiji_id", "t_seizou_shiji_juutou.seizou_shiji_juutou_id", "m_kanban.kanban_id"} <= set(done)
    assert await _shiji_of(db, SUMI) == (None, A)
    assert await _s(db, A) == ("KANRYOU", D(350), D(350), D(0), D(0))
    assert (await _s(db, G))[0] == "MI_HAKKOU"     # 前の版には引継ぎの充当が無い
    j = await db.query("""SELECT l.genpinhyo_no, j.juutou_kbn, j.suuryou FROM T_SEIZOU_SHIJI_JUUTOU j JOIN T_LOT l ON l.lot_id = j.lot_id
                           JOIN T_SEIZOU_SHIJI s ON s.seizou_shiji_id = j.seizou_shiji_id
                          WHERE s.seizou_shiji_no = $1 AND j.sakujo_flg = 0 ORDER BY 1""", [A])
    assert all(x["juutou_kbn"] == "HAKKOU" for x in j) and SUMI in [x["genpinhyo_no"] for x in j]
    # 発行の充当は全部の指示で前の数え方（発行した数量）と同じ
    assert (await _s(db, "MO-JP1-261122-0002"))[1:3] == (D(500), D(500))
    assert await migrate.upgrade(db) == []
    # 移した後も引き継げる（取消で A に戻る）
    await kj.hikitsugi_torikeshi(db, "nakamura", SUMI)
    assert await _shiji_of(db, SUMI) == (A, None)
    assert (await _s(db, A))[0] == "KANRYOU"
    await assert_balances(db)
