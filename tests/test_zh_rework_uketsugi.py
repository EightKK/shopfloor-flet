"""(zh) リワークの位置づけ（戻り先・復帰先）と不適合の受け継ぎ（DESIGN_NOTES 206〜）。

サンプルの製品BOP では、リワークの戻り先（前処理）と復帰先（メッキ・膜厚選別か前処理）の間に品目の変わる工程が無い。
途中に選別をはさむ形は、前処理でリワークを指示したロットの復帰先を外観検査（G-KK 10）に書き換えて作る
（戻り先＝前処理 → メッキ・膜厚選別〈選別〉→ 復帰先＝外観検査）。
"""
from decimal import Decimal as D

import pytest

from genpin.services import hinshitsu as hs, idou, koutei_jisseki as kj, lot_henkan
from genpin.services._common import get_lot
from genpin.services.errors import GyoumuError
from conftest import assert_balances, lot, step_id

NO = "JP1-0004821802"          # 前処理の開始待ち（500）
NG1 = "JP1-0004821803"         # 前処理の完了で切り出す不良
A_NO, B_NO = "JP1-0004821804", "JP1-0004821805"


async def _rework(db) -> dict:
    """NO をリワーク中（戻り先＝前処理、復帰先＝外観検査）にする。"""
    r = await hs.shochi_kettei(db, "yamada", NO, "REWORK")
    await db.execute("UPDATE T_LOT SET fukkisaki_koutei_group_step_id = $1 WHERE genpinhyo_no = $2",
                     [await step_id(db, "G-KK", 10), NO])
    return r


async def _futekigou(db, futekigou_no) -> dict:
    return (await db.query("SELECT f.joutai_kbn, f.shochi_kbn, l.genpinhyo_no FROM T_FUTEKIGOU f "
                           "JOIN T_LOT l ON l.lot_id = f.lot_id WHERE f.futekigou_no = $1 AND f.sakujo_flg = 0",
                           [futekigou_no]))[0]


async def _rw(db, no) -> tuple:
    x = await lot(db, no)
    return x["modorisaki_koutei_group_step_id"], x["fukkisaki_koutei_group_step_id"]


async def _maeshori(db, ryouhin=496, furyou=None) -> int:
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=NO, kyoten_cd="JP1", sagyousha_cd="S1001")
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=ryouhin,
                     furyou={"DAKON": 4} if furyou is None else furyou)
    return j["koutei_jisseki_id"]


async def _mekki_kaishi(db, no) -> int:
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="PL-300-07")
    jid = j["koutei_jisseki_id"]
    for b in ("JP1-0004790301", "JP1-0004790355", "JP1-0004790461", "JP1-0004790268", "JP1-0004790356"):
        if (await kj.buzai_scan(db, "takahashi", jid, b))["nokori_tensuu"] == 0:
            break
    return jid


# ---------------------------------------------------------------------------
# 途中の工程の産出
# ---------------------------------------------------------------------------
async def test_tochuu_furyou_uketsuganai(db):
    """リワークの途中（品目が変わらない工程）で切り出した不良は、新しい不合格のロットで、リワークを受け継がない。
    リワークは元のロットに残り、次の工程へ進む。"""
    r = await _rework(db)
    rw = await _rw(db, NO)
    await _maeshori(db)
    assert await _rw(db, NG1) == (None, None)
    assert (await lot(db, NG1))["hinshitsu_joutai_kbn"] == "FAIL"
    assert await _rw(db, NO) == rw
    assert (await lot(db, NO))["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 30)
    assert await _futekigou(db, r["futekigou_no"]) == {"joutai_kbn": "DECIDED", "shochi_kbn": "REWORK", "genpinhyo_no": NO}
    await assert_balances(db)


async def test_tochuu_senbetsu_1rank(db):
    """リワークの途中が選別：ランクを1つにまとめれば、その産出がリワーク（戻り先・復帰先と処置決定の不適合）を受け継ぎ、
    復帰先へ向かう。不良は受け継がない。取り消すと不適合は対象ロットに戻り、やり直せる。"""
    r = await _rework(db)
    rw = await _rw(db, NO)
    await _maeshori(db)
    jid = await _mekki_kaishi(db, NO)
    k = await kj.kanryou(db, "takahashi", jid, rank_suu={"A": 470, "B": 0}, furyou={"MURA": 26})
    a = next(x for x in k["lots"] if x["shutsuryoku_kbn"] == "RANK")
    ng = next(x for x in k["lots"] if x["shutsuryoku_kbn"] == "NG")
    assert a["genpinhyo_no"] == A_NO and await _rw(db, A_NO) == rw and await _rw(db, ng["genpinhyo_no"]) == (None, None)
    assert a["ikisaki"]["kitei"]["koutei_mei"] == "外観検査" and a["ikisaki"]["idou_hitsuyou"]
    x = await lot(db, A_NO)
    assert x["genzai_koutei_group_step_id"] == rw[1] and x["koutei_joutai_kbn"] == "WAIT"
    assert await _futekigou(db, r["futekigou_no"]) == {"joutai_kbn": "DECIDED", "shochi_kbn": "REWORK", "genpinhyo_no": A_NO}
    assert await _rw(db, NO) == (None, None)   # 消費した対象ロットはリワーク中でなくなる
    y = next(x for x in await hs.youshochi_ichiran(db) if x["genpinhyo_no"] == A_NO)
    assert y["futekigou"]["futekigou_no"] == r["futekigou_no"]
    # 取消：不適合は対象ロットへ戻り、対象ロットはリワーク中のまま選別の待ちに戻る
    await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert await _futekigou(db, r["futekigou_no"]) == {"joutai_kbn": "DECIDED", "shochi_kbn": "REWORK", "genpinhyo_no": NO}
    t = await lot(db, NO)
    assert (t["butsuri_joutai_kbn"], t["koutei_joutai_kbn"], t["genzai_suuryou"]) == ("WIP", "WAIT", D(496))
    assert await _rw(db, NO) == rw
    # やり直し
    jid = await _mekki_kaishi(db, NO)
    k = await kj.kanryou(db, "takahashi", jid, rank_suu={"B": 496})
    b = k["lots"][0]["genpinhyo_no"]
    assert await _rw(db, b) == rw
    assert (await _futekigou(db, r["futekigou_no"]))["genpinhyo_no"] == b
    await assert_balances(db)


async def test_tochuu_senbetsu_2rank_tomeru(db):
    """リワークの途中の選別で複数のランクに分けるのは止める（復帰先まで1ロットで流す）。"""
    await _rework(db)
    await _maeshori(db)
    jid = await _mekki_kaishi(db, NO)
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou(db, "takahashi", jid, rank_suu={"A": 300, "B": 170}, furyou={"MURA": 26})
    assert e.value.code == "REWORK_RANK_FUKUSUU"
    assert (await lot(db, NO))["koutei_joutai_kbn"] == "RUN"


async def test_tochuu_zenbu_furyou(db):
    """リワークの途中で全部が不良になったら、リワークはそこで終わる（不適合は完了、戻り先・復帰先は空。不良は新しい不合格の
    ロットで改めて処置する）。取り消すと戻り、要処置の一覧にリワーク中で戻る。"""
    r = await _rework(db)
    rw = await _rw(db, NO)
    jid = await _maeshori(db, ryouhin=0, furyou={"DAKON": 500})
    assert await _rw(db, NO) == (None, None) and await _rw(db, NG1) == (None, None)
    assert (await _futekigou(db, r["futekigou_no"]))["joutai_kbn"] == "CLOSED"
    assert NO not in {x["genpinhyo_no"] for x in await hs.youshochi_ichiran(db)}
    await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert await _rw(db, NO) == rw
    assert (await _futekigou(db, r["futekigou_no"]))["joutai_kbn"] == "DECIDED"
    y = next(x for x in await hs.youshochi_ichiran(db) if x["genpinhyo_no"] == NO)
    assert y["futekigou"]["joutai_kbn"] == "DECIDED"
    await assert_balances(db)


# ---------------------------------------------------------------------------
# リワーク中のロットに対する操作
# ---------------------------------------------------------------------------
async def test_rework_chuu_sousa_tomeru(db):
    """リワーク中のロットは、分割・リワークの指示し直し・出荷・次の製品への引継ぎを止める（復帰先まで1ロットで流す）。"""
    await _rework(db)
    with pytest.raises(GyoumuError) as e:
        await lot_henkan.bunkatsu(db, "nakamura", NO, [100], "JP1", henkan_riyuu_kbn="OTHER")
    assert e.value.code == "REWORK_CHUU" and "分割" in e.value.message
    with pytest.raises(GyoumuError) as e:
        await kj.rework_shiji(db, "yamada", NO)
    assert e.value.code == "REWORK_CHUU"
    l = await get_lot(db, NO)
    assert [x.code for x in idou.shukka_kenshou(l, "GROUP")] == ["REWORK_CHUU"]
    assert "REWORK_CHUU" in [x["code"] for x in await kj._hikitsugi_errors(db, l)]


async def test_rework_chuu_fugoukaku_haiki(db):
    """リワークの途中で検査に不合格になったロットは、リワークをやめて廃棄できる（不適合は廃棄で完了）。"""
    r = await _rework(db)
    await _maeshori(db)
    jid = await _mekki_kaishi(db, NO)
    await kj.kanryou(db, "takahashi", jid, rank_suu={"A": 496})
    ng = await hs.kensa_touroku(db, "yamada", A_NO, "GAIKAN", nukitori_suu=5,
                                meisai=[{"koumoku_no": 1, "hantei_kbn": "OK"}, {"koumoku_no": 2, "sokuteichi": "5.5"}])
    assert ng["futekigou_no"] == r["futekigou_no"] and (await lot(db, A_NO))["hinshitsu_joutai_kbn"] == "FAIL"
    for kbn in ("CONCESSION", "REWORK"):
        with pytest.raises(GyoumuError) as e:
            await hs.shochi_kettei(db, "yamada", A_NO, kbn)
        assert e.value.code == "FUTEKIGOU_SHOCHI_ZUMI"
    s = await hs.shochi_kettei(db, "yamada", A_NO, "SCRAP")
    assert s["futekigou_no"] == r["futekigou_no"]
    assert await _futekigou(db, r["futekigou_no"]) == {"joutai_kbn": "CLOSED", "shochi_kbn": "SCRAP", "genpinhyo_no": A_NO}
    x = await lot(db, A_NO)
    assert (x["butsuri_joutai_kbn"], x["genzai_suuryou"]) == ("SCRAPPED", D(0)) and await _rw(db, A_NO) == (None, None)
    assert A_NO not in {x["genpinhyo_no"] for x in await hs.youshochi_ichiran(db)}
    await assert_balances(db)
