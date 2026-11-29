"""(o) 整備のレビューで直したもの：法人間移動のステップ、行き先の選び直し。"""
import pytest

from genpin.services import idou, koutei_jisseki as kj
from genpin.services.errors import GyoumuError
from conftest import assert_balances, lot

K = "JP1-0004821791"    # 外注先K社でリード加工の待ち（FG-7310-A v3。次はタイ移管＝法人間移動のステップ）


async def _k_kara_jp2(db):
    j = await kj.kaishi(db, "kimura", genpinhyo_no=K, kyoten_cd="KSHA", sagyousha_cd="S1005")
    r = await kj.kanryou(db, "kimura", j["koutei_jisseki_id"], ryouhin_suu=200)
    assert r["lots"][0]["ikisaki"]["kitei"]["step_shubetsu_kbn"] == "INTERCO"
    m = await idou.shuppatsu_touroku(db, "kimura", kyoten_cd="KSHA", kubun="HOUJINNAI", genpinhyo_nos=[K], ikisaki_cd="JP2")
    await idou.touchaku_ukeire(db, "ito", denpyou_no=m["denpyou_nos"][0], kyoten_cd="JP2")


async def test_houjinkan_step_wa_chakushu_shinai(db):
    await _k_kara_jp2(db)
    # 作業リストに出さない
    sl = await kj.sagyou_list(db, "JP2")
    assert K not in [x["genpinhyo_no"] for x in sl["chakushu_dekiru"]]
    # 読んでも着手できない（法人間の出荷へ案内）
    y = await kj.lot_yomikomi(db, K, "JP2")
    assert y["joutai"] == "CHAKUSHU_FUKA" and y["errors"][0]["code"] == "HOUJINKAN_STEP"
    with pytest.raises(GyoumuError) as e:
        await kj.kaishi(db, "tanaka", genpinhyo_no=K, kyoten_cd="JP2", sagyousha_cd="S1004")
    assert e.value.code == "HOUJINKAN_STEP"
    # 法人間の出荷で終える
    r = await idou.shuppatsu_touroku(db, "ito", kyoten_cd="JP2", kubun="HOUJINKAN", genpinhyo_nos=[K], ikisaki_cd="B")
    l = await lot(db, K)
    assert r["denpyou_nos"] and l["butsuri_joutai_kbn"] == "SHIPPED" and l["koutei_joutai_kbn"] == "DONE"
    await assert_balances(db)


async def test_ikisaki_wo_ato_kara_erabinaosu(db):
    # 1782（ランクB、JP1 で第二工場への移動待ち）：既定は外観検査、特別工程の追加膜厚測定も選べる
    no = "JP1-0004821782"
    r = await kj.ikisaki_kouho_shutoku(db, no)
    assert [c["koutei_mei"] for c in r["kouho"]] == ["外観検査", "追加膜厚測定"]
    sp = next(c for c in r["kouho"] if c["seni_shubetsu_kbn"] == "SPECIAL")
    await kj.ikisaki_sentaku(db, "takahashi", no, sp["bop_shiyou_kasho_id"], sp["koutei_group_step_id"])
    y = await kj.lot_yomikomi(db, no, "JP1")
    assert y["koutei"]["koutei_mei"] == "追加膜厚測定" and y["koutei"]["jisshi_kyoten_cd"] == "JP2"


async def test_idou_denpyou_no_suuryou_wa_shuppatsu_ji(db):
    # 1777（K社から第二工場へ戻した 300 個）はその後タイへ出荷して数量0。伝票は出発時の 300 を出す
    d = await idou.denpyou_shousai(db, "MV-KSHA-261123-0001")
    assert d["lots"][0]["genpinhyo_no"] == "JP1-0004821777" and d["lots"][0]["suuryou"] == 300


async def test_demo_data_ga_aru(db):
    """デモで空にならないためのサンプル（DESIGN_NOTES 69）。"""
    from genpin.services import kanri, souko
    rows = await idou.denpyou_ichiran(db)
    kubun = {(r["kubun"], r["joutai"]) for r in rows}
    assert ("KOKYAKU", "DONE") in kubun                       # 顧客への出荷（日本・タイ）
    assert ("YUUSHOU_SHIKYUU", "DONE") in kubun and ("YUUSHOU_SHIKYUU", "TRANSIT") in kubun   # 受入済と受入待ち
    assert len(await souko.shukka_junbi_ichiran(db, "JP1")) == 2   # 配分済み・ピッキング前（受注なし1件・受注の出荷準備1件）
    tl = await souko.tanaoroshi_ichiran(db, "JP1")
    assert tl and tl[0]["joutai_kbn"] == "CONFIRMED"
    al = {a["taishou_kbn"]: a["kensuu"] for a in await kanri.alert_hantei(db, "A")}
    assert all(al[k] >= 1 for k in ("STAGNATION", "LONG_HOLD", "STOCK_DIFF", "INTEG_ERROR"))
    log = await kanri.kansa_log_ichiran(db)
    assert log and {"ito", "admin"} <= {x["login_id"] for x in log}
    assert max(str(x["hassei_nichiji"]) for x in log) < "2026-11-28"   # 監査ログの日時は業務の時刻（サンプルは過去）


async def test_flow_no_tantou_ga_gamen_wo_hirakeru(db):
    """権限で出し分けるとき、業務フロー図の担当が自分の作業の画面を開ける（DESIGN_NOTES 70）。"""
    from genpin.services import kengen
    need = {   # 利用者: 画面の必要な権限（どれか1つ）の list
        "kimura": [[("KOUTEI_JISSEKI", "WRITE")], [("IDOU", "WRITE")]],            # K社：加工の入力、到着確認・返送
        "somchai": [[("IDOU", "WRITE")], [("KOUTEI_JISSEKI", "WRITE")]],           # タイ：受入、後工程、顧客への出荷
        "ito": [[("IDOU", "WRITE")], [("ZAIKO", "READ")]],                        # 日本の物流：移動・出荷・倉庫
        "nakamura": [[("ZAIKO", "READ")], [("HORYUU", "WRITE"), ("KOUTEI_JISSEKI", "APPROVE")]],   # 班長：仕掛・完了の取消
        "yamada": [[("HORYUU", "WRITE"), ("KOUTEI_JISSEKI", "APPROVE")], [("TRACE", "READ")]],    # 品質：処置・検査・トレース
    }
    for login, screens in need.items():
        k = await kengen.riyousha_kengen(db, login)
        for h in screens:
            assert kengen.kengen_ari(k, h), (login, h)
