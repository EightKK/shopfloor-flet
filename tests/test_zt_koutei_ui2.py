"""工程実績入力の再レビュー（2026-12-09 の2回目）で足したサービスの規則（DESIGN_NOTES 257〜262）。

- 加わっていない作業者の着手の取消を止める（chakushu_torikeshi の sagyousha_cd。DESIGN_NOTES 257）
- 一緒に加工の追加も作業者を照合する（taishou_tsuika の sagyousha_cd。DESIGN_NOTES 258）
- 他の人が中断中の文言（TACHUUDAN。DESIGN_NOTES 260）
- 流す品目が原材料（RAW）の工程で、同じ品目の別のロットは一緒に加工（scan_hantei。DESIGN_NOTES 261）
- 工程の絞り込みの選択肢は使われる工程だけ・流れの順（kyoten_koutei_list。DESIGN_NOTES 262）
"""
import pytest

from genpin.db.base import set_clock
from genpin.services import genpinhyo, koutei_jisseki as kj
from genpin.services.errors import GyoumuError
from conftest import jst


async def _code(coro) -> str:
    with pytest.raises(GyoumuError) as e:
        await coro
    return e.value.code


async def _start_nakamura(db):
    j = await kj.kaishi(db, "nakamura", genpinhyo_no="JP1-0004821785", kyoten_cd="JP1", sagyousha_cd="S1003",
                        souchi_cd="PL-300-07")
    return j["koutei_jisseki_id"]


async def test_torikeshi_mi_sanka(db):
    jid = await _start_nakamura(db)
    await kj.buzai_scan(db, "nakamura", jid, "JP1-0004790301", sagyousha_cd="S1003")
    # 加わっていない高橋（S1001）は取り消せない（中村の作業と部材の照合が残る）
    assert await _code(kj.chakushu_torikeshi(db, "takahashi", jid, sagyousha_cd="S1001")) == "SAGYOU_MI_SANKA"
    y = await kj.lot_yomikomi(db, "JP1-0004821785", "JP1")
    assert y["jisseki"]["joutai_kbn"] == "STARTED" and any(b["jisseki"] for b in y["buzai"])
    # 加われば取り消せる
    await kj.sagyousha_tsuika(db, "takahashi", jid, "S1001")
    await kj.chakushu_torikeshi(db, "takahashi", jid, sagyousha_cd="S1001")
    assert (await kj.lot_yomikomi(db, "JP1-0004821785", "JP1"))["jisseki"] is None


async def test_torikeshi_honnin_to_sagyousha_nashi(db):
    """本人は取り消せる。作業者を渡さない呼び出し（班長の代行・品質・訂正）は今までどおり通す。"""
    jid = await _start_nakamura(db)
    await kj.chakushu_torikeshi(db, "nakamura", jid, sagyousha_cd="S1003")
    jid = await _start_nakamura(db)
    await kj.horyuu(db, "yamada", "JP1-0004821785", "QUALITY", "品質の調査")   # 止まった作業
    await kj.chakushu_torikeshi(db, "yamada", jid)
    assert (await kj.lot_yomikomi(db, "JP1-0004821785", "JP1"))["jisseki"] is None


async def _th_pin(db):
    """TH1 の組立（品目が変わる工程）を、原材料 TH-PIN-01 の仕掛のロット a でソムチャイ（S2001）が始める。
    同じ品目の待ちのロット b も作る。戻り値 (工程実績ID, a, b)。"""
    set_clock(jst(27, 8))
    th = (await db.query("SELECT seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                         "WHERE i.itm_cd = 'TH-7310' AND b.joutai_kbn = 'APPROVED'"))[0]["seihin_bop_id"]
    pin = (await db.query("SELECT hinmoku_id, hinmoku_kbn FROM M_HINMOKU WHERE itm_cd = 'TH-PIN-01'"))[0]
    assert pin["hinmoku_kbn"] == "RAW"
    a = (await genpinhyo.hakkou(db, "somchai", seihin_bop_id=th, hinmoku_id=pin["hinmoku_id"], suuryou=100,
                                kyoten_cd="TH1"))["genpinhyo_no"]
    b = (await genpinhyo.hakkou(db, "somchai", seihin_bop_id=th, hinmoku_id=pin["hinmoku_id"], suuryou=50,
                                kyoten_cd="TH1"))["genpinhyo_no"]
    j = await kj.kaishi(db, "somchai", genpinhyo_no=a, kyoten_cd="TH1", sagyousha_cd="S2001", sagyouku_cd="AS1",
                        souchi_cd="AS-50-01")
    return j["koutei_jisseki_id"], a, b


async def test_taishou_tsuika_mi_sanka(db):
    jid, a, b = await _th_pin(db)
    assert await _code(kj.taishou_tsuika(db, "takahashi", jid, b, sagyousha_cd="S1001")) == "SAGYOU_MI_SANKA"
    n = await db.query("SELECT count(*) AS n FROM T_KOUTEI_JISSEKI_LOT WHERE koutei_jisseki_id = $1 "
                       "AND yakuwari_kbn = 'TARGET'", [jid])
    assert n[0]["n"] == 1
    r = await kj.taishou_tsuika(db, "somchai", jid, b, sagyousha_cd="S2001")   # 本人は加えられる
    assert [t["genpinhyo_no"] for t in r["taishou"]] == [a, b]
    await kj.chakushu_torikeshi(db, "somchai", jid, sagyousha_cd="S2001")       # 後片付け（両方とも待ちへ）


async def test_tachuudan_bunmen(db):
    """他の人が中断中のロットは「中断しています」の文言（作業中の文言にしない）。"""
    set_clock(jst(27, 12))
    jid = await _start_nakamura(db)
    y = await kj.lot_yomikomi(db, "JP1-0004821785", "JP1", sagyousha_cd="S1001")
    assert [c["code"] for c in y["chuui"]] == ["TACHAKUSHU"]
    await kj.chuudan(db, "nakamura", jid, "KYUUKEI", sagyousha_cd="S1003")
    y = await kj.lot_yomikomi(db, "JP1-0004821785", "JP1", sagyousha_cd="S1001")
    c = y["chuui"][0]
    assert c["code"] == "TACHUUDAN" and c["level"] == "WARN"
    assert "中村さん" in c["message"] and "中断しています" in c["message"] and "から作業中" not in c["message"]


async def test_scan_hantei_raw_no_nagasu_hinmoku(db):
    """流す品目が原材料（RAW）の工程（TH1 の組立を TH-PIN-01 のロットで始める）で、同じ品目の別のロットを読むと
    部材ではなく一緒に加工（TAISHOU）。この工程の部材の品目は部材（BUZAI）のまま。"""
    jid, a, b = await _th_pin(db)
    assert (await kj.scan_hantei(db, jid, b))["kind"] == "TAISHOU"
    assert (await kj.taishou_kakunin(db, jid, b))["lot"]["genpinhyo_no"] == b   # 一緒に加工できる
    mid = await db.query("SELECT l.genpinhyo_no FROM T_LOT l JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id "
                         "WHERE i.itm_cd = 'TH-2040' AND l.sakujo_flg = 0 AND l.genzai_suuryou > 0 ORDER BY 1 LIMIT 1")
    assert mid
    assert (await kj.scan_hantei(db, jid, mid[0]["genpinhyo_no"]))["kind"] == "BUZAI"
    await kj.chakushu_torikeshi(db, "somchai", jid)


async def test_koutei_list_tsukawareru_dake(db):
    opts = await kj.kyoten_koutei_list(db, "JP1")
    cds = [o["koutei_cd"] for o in opts]
    assert set(opts[0]) == {"koutei_cd", "koutei_mei"}
    # 作成中の版にしか無い工程は出さない：作成中の版（SEMI-2040 の版）に新しい工程のステップがあっても出ない
    draft = await db.query("SELECT x.koutei_cd FROM M_SEIHIN_BOP b JOIN M_BOP_SHIYOU_KASHO u ON u.seihin_bop_id = b.seihin_bop_id "
                           "JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_id = u.koutei_group_id "
                           "JOIN M_KOUTEI x ON x.koutei_id = s.koutei_id WHERE b.joutai_kbn = 'DRAFT'")
    appr = await db.query("SELECT DISTINCT x.koutei_cd FROM M_SEIHIN_BOP b JOIN M_BOP_SHIYOU_KASHO u "
                          "ON u.seihin_bop_id = b.seihin_bop_id JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_id = u.koutei_group_id "
                          "JOIN M_KOUTEI x ON x.koutei_id = s.koutei_id WHERE b.joutai_kbn = 'APPROVED'")
    only_draft = {r["koutei_cd"] for r in draft} - {r["koutei_cd"] for r in appr}
    assert not (only_draft & set(cds))
    # 承認済の版を論理削除すると、その版だけの工程は消える（使われる工程だけ）
    b6 = (await db.query("SELECT b.seihin_bop_id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id "
                         "WHERE i.itm_cd = 'LF-PC'"))[0]["seihin_bop_id"]
    assert "UCHINUKI" in cds
    await db.execute("UPDATE M_SEIHIN_BOP SET sakujo_flg = 1 WHERE seihin_bop_id = $1", [b6])
    assert "UCHINUKI" not in [o["koutei_cd"] for o in await kj.kyoten_koutei_list(db, "JP1")]
    # 流れの順：成形（最初の工程）が後の工程（梱包）より前
    assert cds.index("SEIKEI") < cds.index("KONPOU")
