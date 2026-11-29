"""(c) 部材の照合：品目違い・保留中・数量不足・重複・未スキャンでの完了。"""
from decimal import Decimal as D

import pytest

from genpin.services import koutei_jisseki as kj
from genpin.services.errors import GyoumuError
from conftest import lot


async def _start(db):
    j = await kj.kaishi(db, "takahashi", genpinhyo_no="JP1-0004821785", kyoten_cd="JP1", sagyousha_cd="S1001",
                        souchi_cd="PL-300-07")
    return j["koutei_jisseki_id"]


async def test_hinmoku_chigai_to_horyuu(db):
    jid = await _start(db)
    await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790301")            # めっき材 OK
    await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790268")            # マスキング材 OK
    await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790355")            # 添加剤 一部
    with pytest.raises(GyoumuError) as e:
        await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790455")        # PL-MAT-12 は割当に無い
    assert e.value.code == "BUZAI_HINMOKU_CHIGAI" and e.value.msg_no == 7
    assert e.value.message == "品目が違います。読んだのは PL-MAT-12。必要なのは 光沢剤 PL-MAT-20。棚に戻してください。"
    with pytest.raises(GyoumuError) as e:
        await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790470")        # 保留中の光沢剤
    assert e.value.code == "BUZAI_SHIYOU_FUKA" and "保留中" in e.value.message
    n = await db.query("SELECT count(*) AS n FROM T_KOUTEI_JISSEKI_LOT WHERE koutei_jisseki_id = $1 AND yakuwari_kbn = 'MATERIAL'",
                       [jid])
    assert n[0]["n"] == 3   # 品目違い・保留中は記録しない


async def test_suuryou_fusoku_and_juufuku(db):
    jid = await _start(db)
    r = await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790355")        # 0.60 L しかない（必要 0.96）
    assert r["status"] == "FUSOKU" and r["buzai"]["hitsuyou"] == D("0.96") and r["buzai"]["jisseki"] == D("0.6")
    assert r["message"]["message"] == "あと 0.36 L。もう1本スキャンしてください" and r["message"]["level"] == "WARN"
    with pytest.raises(GyoumuError) as e:
        await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790355")
    assert e.value.code == "BUZAI_JUUFUKU"
    r = await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790356")
    assert r["status"] == "OK" and r["suuryou"] == D("0.36")
    with pytest.raises(GyoumuError) as e:
        await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790350")        # もう足りている
    assert e.value.code == "BUZAI_SUMI"
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou(db, "takahashi", jid, rank_suu={"A": 300, "B": 170}, furyou={"MURA": 10})
    assert e.value.code == "BUZAI_MI_SCAN" and "3点" in e.value.message
    y = await kj.lot_yomikomi(db, "JP1-0004821785", "JP1")
    assert y["joutai"] == "SAGYOU_CHUU" and y["buzai_nokori_tensuu"] == 3
    # 部材の数量は完了までは減らさない
    assert (await lot(db, "JP1-0004790355"))["genzai_suuryou"] == D("0.60")


async def test_buzai_shiyouryou_shitei(db):
    jid = await _start(db)
    r = await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790301", suuryou="1.00")
    assert r["status"] == "FUSOKU" and r["buzai"]["fusoku"] == D("1.40")


async def _start2(db):
    """同じステップで待っているもう1ロットの作業（部材の取り合いを見る）。"""
    j = await kj.kaishi(db, "sato", genpinhyo_no="JP1-0004821779", kyoten_cd="JP1", sagyousha_cd="S1002",
                        souchi_cd="PL-300-07")
    return j["koutei_jisseki_id"]


async def test_buzai_hoka_sagyou_no_yomikomi_bun(db):
    """部材は完了まで減らないが、ほかの作業中の工程実績が読み込んだ数量は使えない（DESIGN_NOTES 95）。"""
    j1 = await _start(db)
    j2 = await _start2(db)
    await kj.buzai_scan(db, "takahashi", j1, "JP1-0004790355")             # 0.60 L を全部
    with pytest.raises(GyoumuError) as e:
        await kj.buzai_scan(db, "sato", j2, "JP1-0004790355")
    assert e.value.code == "BUZAI_SHIYOU_FUKA" and "ほかの作業" in e.value.message
    genzai = (await lot(db, "JP1-0004790301"))["genzai_suuryou"]
    await kj.buzai_scan(db, "takahashi", j1, "JP1-0004790301", suuryou="1.00")
    r = await kj.buzai_scan(db, "sato", j2, "JP1-0004790301")             # 残りだけ使える
    assert r["suuryou"] == min(D(genzai) - D("1.00"), r["buzai"]["hitsuyou"])
    # 着手を取り消せば、読み込んだ分は戻る
    await kj.chakushu_torikeshi(db, "takahashi", j1)
    r = await kj.buzai_scan(db, "sato", j2, "JP1-0004790355")
    assert r["suuryou"] == min(D("0.60"), r["buzai"]["hitsuyou"]) and r["status"] == "OK"


async def test_buzai_yomikomi_chuu_wa_ugokasenai(db):
    """読み込んだ部材ロットは、完了か着手の取消まで移動・分割・処置・着手ができない（BUZAI_SHIYOU_CHUU）。"""
    from genpin.services import hinshitsu, idou, lot_henkan
    jid = await _start(db)
    await kj.buzai_scan(db, "takahashi", jid, "JP1-0004790301", suuryou="1.00")
    no = (await db.query("SELECT koutei_jisseki_no FROM T_KOUTEI_JISSEKI WHERE koutei_jisseki_id = $1", [jid]))[0]["koutei_jisseki_no"]
    tasaki = (await db.query("SELECT kyoten_cd FROM M_KYOTEN WHERE houjin_id = (SELECT houjin_id FROM M_KYOTEN WHERE kyoten_cd = 'JP1') "
                             "AND kyoten_cd <> 'JP1' AND sakujo_flg = 0 ORDER BY kyoten_cd LIMIT 1"))[0]["kyoten_cd"]
    calls = [lambda: idou.idou_shuppatsu(db, "nakamura", "JP1-0004790301", tasaki),
             lambda: lot_henkan.bunkatsu(db, "nakamura", "JP1-0004790301", ["0.5"], "JP1", henkan_riyuu_kbn="OTHER"),
             lambda: hinshitsu.shochi_kettei(db, "nakamura", "JP1-0004790301", "SCRAP")]
    for c in calls:
        with pytest.raises(GyoumuError) as e:
            await c()
        assert e.value.code == "BUZAI_SHIYOU_CHUU" and no in e.value.message
    k = await idou.tsumi_kakunin(db, "JP1-0004790301", "JP1", "HOUJINNAI")
    assert "BUZAI_SHIYOU_CHUU" in [x["code"] for x in k["errors"]]
    await kj.chakushu_torikeshi(db, "takahashi", jid)
    r = await lot_henkan.bunkatsu(db, "nakamura", "JP1-0004790301", ["0.5"], "JP1", henkan_riyuu_kbn="OTHER")
    assert r["shin_lots"]


async def test_kanryou_de_buzai_wo_kakuninsuru(db):
    """読み込んだあとに部材ロットが使えなくなったら、完了は業務エラーで止まり、何も記録しない。"""
    jid = await _start(db)
    for n in ("JP1-0004790301", "JP1-0004790355", "JP1-0004790356", "JP1-0004790461", "JP1-0004790268"):
        await kj.buzai_scan(db, "takahashi", jid, n)
    await kj.horyuu(db, "nakamura", "JP1-0004790461", "QUALITY")        # 読み込んだあとで保留になった
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou(db, "takahashi", jid, rank_suu={"A": 300, "B": 170}, furyou={"MURA": 26})
    assert e.value.code == "BUZAI_KANRYOU_FUKA" and "JP1-0004790461" in e.value.message and "保留中" in e.value.message
    j = await db.query("SELECT joutai_kbn FROM T_KOUTEI_JISSEKI WHERE koutei_jisseki_id = $1", [jid])
    assert j[0]["joutai_kbn"] == "STARTED"
    assert (await lot(db, "JP1-0004790301"))["genzai_suuryou"] > 0
