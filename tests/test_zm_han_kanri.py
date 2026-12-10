"""(zm) 版管理の統一（DESIGN_NOTES 219〜221）：未完了の製造指示は登録した版のまま作り切る（廃止の版でも、その版の指示を
指定すれば発行・引継ぎできる）。未着手の指示は別の承認済の版へ付け替えられる。検査規格・作業標準も製品BOP・工程グループと
同じ状態（作成中→承認済→廃止）を持つ。有効な版は承認済の版で、承認したその場で切り替わる（適用開始日が先の版は承認できない）。
移行（状態の列が無い DB に足す）。"""
from decimal import Decimal as D

import pytest

from genpin.db.base import DatabaseError, set_clock
from genpin.services import genpinhyo, hinshitsu as hs, hoshu, koutei_jisseki as kj, seizou_shiji as ss
from genpin.services._common import first_step_id, first_usage
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst, lot

G = "MO-JP1-261122-0006"   # 製品111X（版1）。4790912 を引継ぎで充てた（着手済）
MACHI = "JP1-0004790911"   # 中間品111 の在庫 200（次の製品が未定）


async def _bop(db, itm_cd):
    return (await db.query("SELECT b.seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                           "WHERE i.itm_cd = $1 AND b.joutai_kbn = 'APPROVED'", [itm_cd]))[0]["seihin_bop_id"]


async def _hin(db, itm_cd):
    return (await db.query("SELECT hinmoku_id FROM M_HINMOKU WHERE itm_cd = $1 AND sub1 = '' AND houjin_id = 1",
                           [itm_cd]))[0]["hinmoku_id"]


async def _x_shiji(db, suuryou, bop=None):
    """製品111X の指示（中間品111 を発行する）を足す。"""
    r = await ss.touroku(db, "takahashi", seihin_bop_id=bop or await _bop(db, "FG-111X"), hinmoku_id=await _hin(db, "MID-111"),
                         suuryou=suuryou, nouki_bi="2026-12-20", kyoten_cd="JP1")
    return r["seizou_shiji_no"]


async def _shinhan(db, table, row_id):
    """新しい版（作成中）を作って承認する。戻り値 (新しい版の ID, han_shounin の戻り値)"""
    n = await hoshu.han_shinki(db, "admin", table, row_id)
    return n["id"], await hoshu.han_shounin(db, "admin", table, n["id"])


async def _joutai(db, table, row_id):
    pk = table.removeprefix("M_").lower() + "_id"
    return (await db.query(f"SELECT joutai_kbn FROM {table} WHERE {pk} = $1", [row_id]))[0]["joutai_kbn"]


async def _hakkou(db, bop, suuryou=50, shiji=None):
    return await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=bop, hinmoku_id=await _hin(db, "MID-111"), suuryou=suuryou,
                                  kyoten_cd="JP1", seizou_shiji_no=shiji)


async def test_kyuuhan_no_shiji_de_hakkou(db):
    """承認で廃止になった版の未完了の指示は、その指示を指定すれば旧版のまま発行できる。指示なしでは旧版で発行できない。
    承認の戻り値に旧版の未完了の指示を返す（DESIGN_NOTES 219）。"""
    set_clock(jst(27, 12))
    v1 = await _bop(db, "FG-111X")
    mo = await _x_shiji(db, 100)
    v2, r = await _shinhan(db, "M_SEIHIN_BOP", v1)
    assert r["haishi"] == [v1] and {mo, G} <= set(r["kyuuhan_shiji"])
    assert await _joutai(db, "M_SEIHIN_BOP", v1) == "OBSOLETE"
    with pytest.raises(GyoumuError) as e:                       # 指示なしは承認済の版だけ
        await _hakkou(db, v1)
    assert e.value.code == "BOP_MI_SHOUNIN"
    h = await _hakkou(db, v1, shiji=mo)                         # 旧版の指示を指定すれば旧版で作り切れる
    l = await lot(db, h["genpinhyo_no"])
    assert l["seihin_bop_id"] == v1
    s = await ss.shousai(db, mo)
    assert (s["seihin_bop_id"], s["chakushu_suu"]) == (v1, D(50))
    h2 = await _hakkou(db, v2)                                  # 新しい版は指示なしで発行できる
    assert (await lot(db, h2["genpinhyo_no"]))["seihin_bop_id"] == v2
    await assert_balances(db)


async def test_han_tsukekae(db):
    """未着手の指示は同じ製品の別の承認済の版へ付け替えられる。着手済・別の製品・未承認・発行する品目が最初のステップに
    無い版へは付け替えられない（DESIGN_NOTES 219）。"""
    set_clock(jst(27, 12))
    v1 = await _bop(db, "FG-111X")
    mo = await _x_shiji(db, 100)
    assert await ss.han_tsukekae_kouho(db, mo) == []            # 承認済の別の版が無い
    v2, _ = await _shinhan(db, "M_SEIHIN_BOP", v1)
    k = await ss.han_tsukekae_kouho(db, mo)
    assert [(x["seihin_bop_id"], x["han"]) for x in k] == [(v2, 2)]
    assert await ss.han_tsukekae_kouho(db, G) == []             # 着手済は付け替えられない
    with pytest.raises(GyoumuError) as e:
        await ss.henkou(db, "takahashi", G, seihin_bop_id=v2)
    assert e.value.code == "SEIZOU_HAN_HENKOU_FUKA"
    with pytest.raises(GyoumuError) as e:                       # 別の製品の版
        await ss.henkou(db, "takahashi", mo, seihin_bop_id=await _bop(db, "MID-111"))
    assert e.value.code == "SEIZOU_HAN_FUSEI"
    await ss.henkou(db, "takahashi", mo, seihin_bop_id=v2)
    assert (await ss.shousai(db, mo))["seihin_bop_id"] == v2
    with pytest.raises(GyoumuError) as e:                       # 廃止の版へは戻せない
        await ss.henkou(db, "takahashi", mo, seihin_bop_id=v1)
    assert e.value.code == "BOP_MI_SHOUNIN"
    with pytest.raises(GyoumuError) as e:                       # 付け替えた後は旧版では発行できない
        await _hakkou(db, v1, shiji=mo)
    h = await _hakkou(db, v2, shiji=mo)
    assert (await lot(db, h["genpinhyo_no"]))["seihin_bop_id"] == v2
    with pytest.raises(GyoumuError) as e:                       # 着手した
        await ss.henkou(db, "takahashi", mo, seihin_bop_id=v1)
    assert e.value.code == "SEIZOU_HAN_HENKOU_FUKA"
    # 版3：最初のステップの品目割当から中間品111 を外す → 版2 の未着手の指示を版3 へは付け替えられない
    mo2 = await _x_shiji(db, 80)
    n = await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", v2)
    v3 = n["id"]
    u = await first_usage(db, v3)
    st = await first_step_id(db, u)
    await db.execute("UPDATE M_BOP_HINMOKU_WARIATE SET sakujo_flg = 1 WHERE bop_shiyou_kasho_id = $1 AND koutei_group_step_id = $2",
                     [u, st])
    await db.execute("INSERT INTO M_BOP_HINMOKU_WARIATE (bop_shiyou_kasho_id, koutei_group_step_id, tounyuu_sanshutsu_kbn, "
                     "hinmoku_id, kousei_suuryou) VALUES ($1, $2, 'IN', $3, 1)", [u, st, await _hin(db, "FG-111Y")])
    await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", v3)
    assert await ss.han_tsukekae_kouho(db, mo2) == []
    with pytest.raises(GyoumuError) as e:
        await ss.henkou(db, "takahashi", mo2, seihin_bop_id=v3)
    assert e.value.code == "BOP_HINMOKU_CHIGAI"
    await assert_balances(db)


async def test_hikitsugi_kyuuhan(db):
    """次の製品への引継ぎも発行と同じ：廃止の版は、その版の未完了の指示を選んだときだけ引き継げる（DESIGN_NOTES 219）。"""
    set_clock(jst(27, 12))
    v1 = await _bop(db, "FG-111X")
    mo = await _x_shiji(db, 200)
    v2, _ = await _shinhan(db, "M_SEIHIN_BOP", v1)
    k = {x["seihin_bop_id"]: x for x in (await kj.hikitsugi_kouho(db, MACHI))["kouho"]}
    assert k[v1]["kyuuhan"] and mo in [s["seizou_shiji_no"] for s in k[v1]["shiji"]]
    assert not k[v2]["kyuuhan"]
    with pytest.raises(GyoumuError) as e:
        await kj.hikitsugi(db, "nakamura", MACHI, v1)
    assert e.value.code == "BOP_MI_SHOUNIN"
    await kj.hikitsugi(db, "nakamura", MACHI, v1, seizou_shiji_no=mo)
    l = await lot(db, MACHI)
    assert l["seihin_bop_id"] == v1
    assert (await ss.shousai(db, mo))["chakushu_suu"] == D(200)
    await kj.hikitsugi(db, "nakamura", MACHI, v2)                # 選び直し：新しい版は指示なしで引き継げる
    assert (await lot(db, MACHI))["seihin_bop_id"] == v2
    await assert_balances(db)


async def test_kensa_kikaku_han(db):
    """検査規格：新しい版は作成中で、承認するまで検査に使わない。承認済の版は直せない。承認で切り替わり、前の版は廃止。
    前の版で登録した検査結果はそのまま見える（DESIGN_NOTES 220）。"""
    set_clock(jst(27, 12))
    r = await db.query("""SELECT l.genpinhyo_no FROM T_LOT l JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id
                           WHERE i.itm_cd = 'SEMI-2040' AND i.sub1 = 'A' AND l.genzai_suuryou > 0 AND l.sakujo_flg = 0
                             AND l.butsuri_joutai_kbn IN ('WIP','STOCK') AND l.horyuu_flg = 0
                           ORDER BY l.genpinhyo_no LIMIT 1""")
    no = r[0]["genpinhyo_no"]

    async def gaikan():
        return next(s for s in (await hs.kensa_kikaku_kouho(db, no))["kikaku"] if s["koutei_cd"] == "GAIKAN")

    meisai = [{"koumoku_no": 1, "hantei_kbn": "OK"}, {"koumoku_no": 2, "sokuteichi": "4.2"}]
    k1 = await gaikan()
    kyuu = await hs.kensa_touroku(db, "yamada", no, "GAIKAN", nukitori_suu=5, meisai=meisai)
    n = await hoshu.han_shinki(db, "admin", "M_KENSA_KIKAKU", k1["kensa_kikaku_id"])
    assert await _joutai(db, "M_KENSA_KIKAKU", n["id"]) == "DRAFT"
    assert (await gaikan())["kensa_kikaku_id"] == k1["kensa_kikaku_id"]          # 作成中の版は使わない
    with pytest.raises(GyoumuError) as e:                                        # 承認済の版は直せない
        await hoshu.hoshu_hozon(db, "admin", "M_KENSA_KIKAKU", {"nukitori_houshiki_kbn": "ZENSUU"}, k1["kensa_kikaku_id"])
    assert e.value.code == "HOSHU_HAN_KOTEI"
    s = await hoshu.han_shounin(db, "admin", "M_KENSA_KIKAKU", n["id"])
    assert s["haishi"] == [k1["kensa_kikaku_id"]] and s["kyuuhan_shiji"] == []
    assert await _joutai(db, "M_KENSA_KIKAKU", k1["kensa_kikaku_id"]) == "OBSOLETE"
    assert (await gaikan())["kensa_kikaku_id"] == n["id"]                        # 承認したその場で切り替わる
    shin = await hs.kensa_touroku(db, "yamada", no, "GAIKAN", nukitori_suu=5, meisai=meisai)
    ks = {x["kensa_kekka_no"]: x["kensa_kikaku_id"] for x in await db.query(
        "SELECT kensa_kekka_no, kensa_kikaku_id FROM T_KENSA_KEKKA WHERE kensa_kekka_no = ANY($1::text[])",
        [f"{{{kyuu['kensa_kekka_no']},{shin['kensa_kekka_no']}}}"])}
    assert ks == {kyuu["kensa_kekka_no"]: k1["kensa_kikaku_id"], shin["kensa_kekka_no"]: n["id"]}
    rireki = {x["kensa_kekka_no"]: x["han"] for x in await hs.kensa_rireki(db, no)}
    assert (rireki[kyuu["kensa_kekka_no"]], rireki[shin["kensa_kekka_no"]]) == (k1["han"], n["han"])
    with pytest.raises(GyoumuError) as e:                                        # 承認は作成中の版だけ
        await hoshu.han_shounin(db, "admin", "M_KENSA_KIKAKU", k1["kensa_kikaku_id"])
    assert e.value.code == "HOSHU_HAN_KOTEI"


async def test_tekiyou_kaishi_bi_to_group(db):
    """適用開始日は記録：法人の今日より先の版は承認できない（空なら承認した日を入れる）。作成中の工程グループを使う製品BOP は
    承認できない（DESIGN_NOTES 221）。"""
    set_clock(jst(27, 12))
    v1 = await _bop(db, "MID-111")
    u1 = await first_usage(db, v1)
    g1 = (await db.query("SELECT koutei_group_id FROM M_BOP_SHIYOU_KASHO WHERE bop_shiyou_kasho_id = $1", [u1]))[0]["koutei_group_id"]
    g2 = (await hoshu.han_shinki(db, "admin", "M_KOUTEI_GROUP", g1))["id"]
    await hoshu.hoshu_hozon(db, "admin", "M_KOUTEI_GROUP", {"tekiyou_kaishi_bi": "2026-11-28"}, g2)
    with pytest.raises(GyoumuError) as e:
        await hoshu.han_shounin(db, "admin", "M_KOUTEI_GROUP", g2)
    assert e.value.code == "HOSHU_HAN_TEKIYOU_MIRAI"
    # 製品BOP の新しい版が作成中の工程グループを使う → 承認できない
    v2 = (await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", v1))["id"]
    # 付け替えは保存で行う（品目の割当も新しい版の同じ工程へ移る。DESIGN_NOTES 239）
    for u in await db.query("SELECT bop_shiyou_kasho_id FROM M_BOP_SHIYOU_KASHO WHERE seihin_bop_id = $1 AND koutei_group_id = $2"
                            " AND sakujo_flg = 0", [v2, g1]):
        await hoshu.hoshu_hozon(db, "admin", "M_BOP_SHIYOU_KASHO", {"koutei_group_id": g2}, u["bop_shiyou_kasho_id"])
    with pytest.raises(GyoumuError) as e:
        await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", v2)
    assert e.value.code == "HOSHU_HAN_GROUP_SAKUSEI_CHUU"
    assert await _joutai(db, "M_SEIHIN_BOP", v2) == "DRAFT"
    # 適用開始日が空なら、承認した日（法人の今日）を入れる
    await db.execute("UPDATE M_KOUTEI_GROUP SET tekiyou_kaishi_bi = NULL WHERE koutei_group_id = $1", [g2])
    await hoshu.han_shounin(db, "admin", "M_KOUTEI_GROUP", g2)
    g = (await db.query("SELECT tekiyou_kaishi_bi, joutai_kbn FROM M_KOUTEI_GROUP WHERE koutei_group_id = $1", [g2]))[0]
    assert (str(g["tekiyou_kaishi_bi"])[:10], g["joutai_kbn"]) == ("2026-11-27", "APPROVED")
    assert await _joutai(db, "M_KOUTEI_GROUP", g1) == "OBSOLETE"
    await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", v2)
    assert await _joutai(db, "M_SEIHIN_BOP", v1) == "OBSOLETE"
    # 今日の日付の版は承認できる（境界）
    v3 = (await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", v2))["id"]
    await hoshu.hoshu_hozon(db, "admin", "M_SEIHIN_BOP", {"tekiyou_kaishi_bi": "2026-11-27"}, v3)
    await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", v3)
    assert await _joutai(db, "M_SEIHIN_BOP", v3) == "APPROVED"


async def test_upgrade_han_joutai(db):
    """状態の列が無い版の DB に migrate.upgrade が検査規格・作業標準の状態を足す：品目×工程の最新の版を承認済、それより
    前を廃止にし、CHECK 制約も付く。もう一度流しても何もしない（DESIGN_NOTES 220）。"""
    from genpin.db import migrate
    from genpin.services import master
    set_clock(jst(27, 12))
    k1 = (await db.query("SELECT kensa_kikaku_id FROM M_KENSA_KIKAKU WHERE sakujo_flg = 0 ORDER BY kensa_kikaku_id LIMIT 1"))[0]
    k1 = k1["kensa_kikaku_id"]
    k2 = (await hoshu.han_shinki(db, "admin", "M_KENSA_KIKAKU", k1))["id"]       # 作成中の版2（移行では最新＝承認済）
    await db.exec_script("ALTER TABLE M_KENSA_KIKAKU DROP COLUMN JOUTAI_KBN; ALTER TABLE M_SAGYOU_HYOUJUN DROP COLUMN JOUTAI_KBN;"
                         "DELETE FROM M_CODE WHERE CODE_SHUBETSU = 'SEIZOU_SHINCHOKU' AND CODE = 'RYOUHIN_NASHI';")
    done = await migrate.upgrade(db)
    assert {"m_kensa_kikaku.joutai_kbn", "m_sagyou_hyoujun.joutai_kbn"} <= set(done)
    mei = await db.query("SELECT hyouji_mei_ja FROM M_CODE WHERE code_shubetsu = 'SEIZOU_SHINCHOKU' AND code = 'RYOUHIN_NASHI'")
    assert [m["hyouji_mei_ja"] for m in mei] == ["良品なし"]      # 同じ版で足した進み具合の区分も入る（DESIGN_NOTES 218）
    assert (await _joutai(db, "M_KENSA_KIKAKU", k1), await _joutai(db, "M_KENSA_KIKAKU", k2)) == ("OBSOLETE", "APPROVED")
    mae = [w for w in await master.sagyou_hyoujun_list(db) if w["itm_cd"] == "SEMI-2030" and w["koutei_cd"] == "MAESHORI"]
    assert [(w["han"], w["joutai_kbn"]) for w in mae] == [(2, "APPROVED"), (1, "OBSOLETE")]
    for t, pk in (("M_KENSA_KIKAKU", k1), ("M_SAGYOU_HYOUJUN", mae[0]["sagyou_hyoujun_id"])):
        with pytest.raises(DatabaseError):
            await db.execute(f"UPDATE {t} SET joutai_kbn = 'X' WHERE {t.removeprefix('M_').lower()}_id = $1", [pk])
        with pytest.raises(DatabaseError):
            await db.execute(f"UPDATE {t} SET joutai_kbn = NULL WHERE {t.removeprefix('M_').lower()}_id = $1", [pk])
    assert await migrate.upgrade(db) == []


async def test_henkou_dialog_han(db):
    """製造指示の「変更」：未着手の指示は製品BOP の版を選んで付け替えられる（承認済の別の版があるときだけ版の行を出す）。"""
    from genpin.ui import theme as T
    from genpin.ui.context import AppContext
    from genpin.ui.screens import seizou_shiji as SS
    from test_ui_screens import FakePage, _find_key, _texts

    set_clock(jst(27, 12))
    v1 = await _bop(db, "FG-111X")
    mo = await _x_shiji(db, 100)
    page = FakePage()
    shown = []
    page.show_dialog = lambda d, *a, **k: shown.append(d)
    ctx = AppContext(page)
    ctx.db = db
    await ctx.set_user("takahashi")
    try:
        T.apply("standard")
        s = SS.SeizouShiji(ctx, {})
        await s.load()
        await s.open(mo)
        await s.henkou_dialog()
        assert _find_key(shown[-1], "hk_han_1") is None                     # 別の版が無ければ出さない
        v2, _ = await _shinhan(db, "M_SEIHIN_BOP", v1)
        await s.open(mo)
        await s.henkou_dialog()
        dlg = shown[-1]
        assert "製品BOP の版" in _texts(dlg) and _find_key(dlg, "hk_han_1") is not None
        await _find_key(dlg, "hk_han_2").on_click(None)
        await _find_key(shown[-1], "dlg_ok").on_click(None)
        assert (await ss.shousai(db, mo))["seihin_bop_id"] == v2
    finally:
        T.apply("standard")
        set_clock(None)
