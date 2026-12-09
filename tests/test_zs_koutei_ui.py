"""工程実績入力の UI/UX の見直し（2026-12-09）で足したサービスの規則と照会。

- 加わっていない作業者の完了・中断・再開・不良・部材の記録を止める（SAGYOU_MI_SANKA。DESIGN_NOTES 231）
- 他の人が作業中の文言の着手時刻に、今日でなければ日付を付ける（DESIGN_NOTES 232）
- 作業リストの工程の絞り込み（kyoten_koutei_list → sagyou_list の koutei_cds）と、作業中の行の作業者・着手（DESIGN_NOTES 233）
- 作業中に読んだ現品票の振り分け（scan_hantei。DESIGN_NOTES 234）
"""
import pytest

from genpin.db.base import set_clock
from genpin.services import koutei_jisseki as kj
from genpin.services.errors import GyoumuError
from conftest import jst


async def _start_nakamura(db):
    """中村（S1003）がメッキ・膜厚選別（部材あり）を始める。"""
    j = await kj.kaishi(db, "nakamura", genpinhyo_no="JP1-0004821785", kyoten_cd="JP1", sagyousha_cd="S1003",
                        souchi_cd="PL-300-07")
    return j["koutei_jisseki_id"]


async def _code(coro) -> str:
    with pytest.raises(GyoumuError) as e:
        await coro
    return e.value.code


async def test_mi_sanka_tomeru(db):
    jid = await _start_nakamura(db)
    # 高橋（S1001）は加わっていない：部材・不良・中断・完了は止まる（何も記録しない）
    assert await _code(kj.buzai_scan(db, "takahashi", jid, "JP1-0004790301", sagyousha_cd="S1001")) == "SAGYOU_MI_SANKA"
    assert await _code(kj.furyou_touroku(db, "takahashi", jid, {"MURA": 1}, sagyousha_cd="S1001")) == "SAGYOU_MI_SANKA"
    assert await _code(kj.chuudan(db, "takahashi", jid, "KYUUKEI", sagyousha_cd="S1001")) == "SAGYOU_MI_SANKA"
    assert await _code(kj.kanryou(db, "takahashi", jid, rank_suu={"A": 300}, sagyousha_cd="S1001")) == "SAGYOU_MI_SANKA"
    with pytest.raises(GyoumuError) as e:
        await kj.chuudan(db, "takahashi", jid, "KYUUKEI", sagyousha_cd="S1001")
    assert e.value.level == "ERROR" and "中村さんが作業中" in e.value.message and "作業に加わる" in e.value.message
    n = await db.query("SELECT count(*) AS n FROM T_KOUTEI_JISSEKI_LOT WHERE koutei_jisseki_id = $1 "
                       "AND yakuwari_kbn = 'MATERIAL'", [jid])
    assert n[0]["n"] == 0
    assert (await kj.lot_yomikomi(db, "JP1-0004821785", "JP1"))["jisseki"]["joutai_kbn"] == "STARTED"
    # 本人（中村）は記録できる。中断した後の再開も、加わっていない高橋には止まる
    await kj.chuudan(db, "nakamura", jid, "KYUUKEI", sagyousha_cd="S1003")
    assert await _code(kj.saikai(db, "takahashi", jid, sagyousha_cd="S1001")) == "SAGYOU_MI_SANKA"
    # 加われば（作業に加わる＝sagyousha_tsuika）高橋も再開・部材・不良を記録できる
    await kj.sagyousha_tsuika(db, "takahashi", jid, "S1001")
    await kj.saikai(db, "takahashi", jid, sagyousha_cd="S1001")
    r = await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790301", sagyousha_cd="S1001")
    assert r["status"] in ("OK", "FUSOKU")
    await kj.furyou_touroku(db, "takahashi", jid, {"MURA": 1}, sagyousha_cd="S1001")


async def test_mi_sanka_hoka_no_iriguchi(db):
    """作業者を渡さない呼び出し（班長の代行・サンプル・テスト）と、保留による中断・着手の取消は止めない。"""
    jid = await _start_nakamura(db)
    await kj.furyou_touroku(db, "yamada", jid, {"MURA": 2})            # 作業者を渡さない：照合しない
    r = await kj.horyuu(db, "yamada", "JP1-0004821785", "QUALITY", "品質の調査")   # 保留は作業を中断にする（判断 159）
    assert r["chuudan_koutei_jisseki_id"] == jid
    await kj.chakushu_torikeshi(db, "yamada", jid)                      # 着手の取消は誰でも（確認ダイアログあり）
    y = await kj.lot_yomikomi(db, "JP1-0004821785", "JP1")
    assert y["jisseki"] is None


async def test_tachakushu_jikoku_hizuke(db):
    """他の人が作業中の文言：今日の着手は時刻だけ、前の日の着手は日付つき。"""
    set_clock(jst(27, 12))
    y = await kj.lot_yomikomi(db, "JP1-0004821797", "JP1", sagyousha_cd="S1001")
    tc = next(c for c in y["chuui"] if c["code"] == "TACHAKUSHU")
    assert "07:00 から作業中" in tc["message"] and "11/27" not in tc["message"]
    set_clock(jst(29, 9))
    y = await kj.lot_yomikomi(db, "JP1-0004821797", "JP1", sagyousha_cd="S1001")
    tc = next(c for c in y["chuui"] if c["code"] == "TACHAKUSHU")
    assert "11/27 07:00 から作業中" in tc["message"]
    # 自分が作業者なら注意は出さない
    y = await kj.lot_yomikomi(db, "JP1-0004821797", "JP1", sagyousha_cd="S1003")
    assert not any(c["code"] == "TACHAKUSHU" for c in y["chuui"])


async def test_koutei_shiborikomi(db):
    set_clock(jst(27, 12))
    opts = await kj.kyoten_koutei_list(db, "JP1")
    cds = [o["koutei_cd"] for o in opts]
    assert len(cds) == len(set(cds)) and all(o["koutei_mei"] for o in opts)   # 並びは流れの順（DESIGN_NOTES 262）
    zen = await kj.sagyou_list(db, "JP1")
    rows = zen["chakushu_dekiru"] + zen["sagyouchuu"]
    assert {r["koutei_cd"] for r in rows} <= set(cds)     # 一覧に出る工程はすべて選べる
    pick = rows[0]["koutei_cd"]
    sel = await kj.sagyou_list(db, "JP1", koutei_cds=[pick])
    assert sel["chakushu_dekiru"] + sel["sagyouchuu"]
    assert all(r["koutei_cd"] == pick for r in sel["chakushu_dekiru"] + sel["sagyouchuu"])
    assert len(sel["chakushu_dekiru"]) == len([r for r in zen["chakushu_dekiru"] if r["koutei_cd"] == pick])
    # 作業中の行には誰がいつ始めたか
    chuu = {r["genpinhyo_no"]: r for r in zen["sagyouchuu"]}
    assert chuu["JP1-0004821797"]["sagyousha"] == ["中村"] and chuu["JP1-0004821797"]["chakushu_nichiji"]
    assert chuu["JP1-0004821812"]["sagyousha"] == ["佐藤"] and chuu["JP1-0004821812"]["joutai"] == "中断"


async def test_scan_hantei(db):
    jid = await _start_nakamura(db)
    assert (await kj.scan_hantei(db, jid, "JP1-0004790301"))["kind"] == "BUZAI"     # この作業の部材
    assert (await kj.scan_hantei(db, jid, "JP1-0004790455"))["kind"] == "BUZAI"     # 原材料（部材の品目違い）
    t = await kj.scan_hantei(db, jid, "JP1-0004821802")                              # 同じ品目の別のロット
    assert t["kind"] == "TAISHOU" and t["lot"]["genpinhyo_no"] == "JP1-0004821802"
    mid = await db.query("SELECT l.genpinhyo_no FROM T_LOT l JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id "
                         "WHERE i.itm_cd = 'MID-111' AND l.sakujo_flg = 0 AND l.genzai_suuryou > 0 "
                         "AND l.genzai_koutei_group_step_id IS NOT NULL ORDER BY l.genpinhyo_no LIMIT 1")
    b = await kj.scan_hantei(db, jid, mid[0]["genpinhyo_no"])                         # 別品目の仕掛
    assert b["kind"] == "BETSU" and b["lot"]["hinmoku_mei"] and b["lot"]["koutei_mei"]
    assert await _code(kj.scan_hantei(db, jid, "JP1-0000000001")) == "LOT_NASHI"
    # 何も記録しない
    n = await db.query("SELECT count(*) AS n FROM T_KOUTEI_JISSEKI_LOT WHERE koutei_jisseki_id = $1", [jid])
    assert n[0]["n"] == 1
