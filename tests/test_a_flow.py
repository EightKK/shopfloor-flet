"""(a) JP1-0004821802 を 前処理（良品496・不良4）→ メッキ・膜厚選別（部材4点、ランクA 300・B 170・不良26）→ 行き先 まで通す。"""
from decimal import Decimal as D

import pytest

from genpin.db.base import fixed_clock
from genpin.services import koutei_jisseki as kj, trace
from genpin.services.errors import GyoumuError
from conftest import assert_balances, jst, lot, step_id

NO = "JP1-0004821802"


async def test_full_flow_1802(db):
    # ---- 読込（前処理の開始待ち） ----
    with fixed_clock(jst(27, 8, 30)):
        y = await kj.lot_yomikomi(db, NO, "JP1", sagyousha_cd="S1001")
    assert y["errors"] == [] and y["joutai"] == "KAISHI_MACHI"
    assert (y["koutei"]["step_no"], y["koutei"]["koutei_mei"]) == (20, "前処理")
    assert y["lot"]["hinmoku_mei"] == "成形品" and y["lot"]["itm_cd"] == "SEMI-2030"
    assert y["shinchoku"]["tounyuu"] == D(500) and y["buzai"] == [] and not y["souchi_hitsuyou"]
    assert y["kanryou_nyuuryoku"]["mode"] == "RYOUHIN"
    assert [r["mei"] for r in y["kanryou_nyuuryoku"]["furyou_riyuu"]] == ["打痕", "異物付着", "変形", "寸法不良", "その他"]

    # ---- 開始・不良の登録・完了（品目が変わらない） ----
    with fixed_clock(jst(27, 8, 35)):
        j1 = await kj.kaishi(db, "takahashi", genpinhyo_no=NO, kyoten_cd="JP1", sagyousha_cd="S1001", sagyouku_cd="PL1")
    assert j1["koutei_jisseki_no"].startswith("WR-JP1-261127-") and j1["joutai_kbn"] == "STARTED"
    assert (await lot(db, NO))["koutei_joutai_kbn"] == "RUN"
    with fixed_clock(jst(27, 8, 45)):
        f = await kj.furyou_touroku(db, "takahashi", j1["koutei_jisseki_id"], {"DAKON": 3, "IBUTSU": 1})
    assert f["goukei"] == D(4)
    with fixed_clock(jst(27, 8, 50)):
        with pytest.raises(GyoumuError) as e:   # 超過は登録できない（06章 No9）
            await kj.kanryou(db, "takahashi", j1["koutei_jisseki_id"], ryouhin_suu=500)
        assert e.value.code == "SUURYOU_CHOUKA" and e.value.msg_no == 9 and "残り -4" in e.value.message
        with pytest.raises(GyoumuError) as e:
            await kj.kanryou(db, "takahashi", j1["koutei_jisseki_id"], ryouhin_suu=490)
        assert e.value.code == "SUURYOU_FUSOKU"
        assert (await lot(db, NO))["koutei_joutai_kbn"] == "RUN"   # 失敗は全部戻る
        r1 = await kj.kanryou(db, "takahashi", j1["koutei_jisseki_id"], ryouhin_suu=496)
    assert {k: r1["kekka"][k] for k in ("tounyuu", "ryouhin", "furyou", "rank")} ==         {"tounyuu": D(500), "ryouhin": D(496), "furyou": D(4), "rank": {}}
    assert (r1["kekka"]["tani"], r1["kekka"]["taishou"]) == ("個", [NO])
    good, ng = r1["lots"]
    assert (good["genpinhyo_no"], good["suuryou"], good["shinki"]) == (NO, D(496), False)
    assert good["ikisaki"]["kitei"]["step_no"] == 30 and not good["ikisaki"]["idou_hitsuyou"]
    assert (ng["genpinhyo_no"], ng["suuryou"], ng["shutsuryoku_kbn"]) == ("JP1-0004821803", D(4), "NG")
    assert r1["label_maisuu"] == 1
    l = await lot(db, NO)
    assert (l["genzai_suuryou"], l["koutei_joutai_kbn"], l["butsuri_joutai_kbn"]) == (D(496), "WAIT", "WIP")
    assert l["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 30)
    n = await lot(db, "JP1-0004821803")
    assert (n["hinshitsu_joutai_kbn"], n["genzai_suuryou"], n["koutei_joutai_kbn"]) == ("FAIL", D(4), "DONE")
    jr = (await db.query("SELECT * FROM T_KOUTEI_JISSEKI WHERE koutei_jisseki_id = $1", [j1["koutei_jisseki_id"]]))[0]
    assert (jr["joutai_kbn"], jr["ryouhin_suu"], jr["furyou_suu"]) == ("DONE", D(496), D(4))
    hs = await db.query("SELECT * FROM T_LOT_HENKAN WHERE koutei_jisseki_id = $1", [j1["koutei_jisseki_id"]])
    assert [h["henkan_shubetsu_kbn"] for h in hs] == ["SPLIT"]      # 良品側は変換を作らず、不良の切り出しだけ分割
    fr = await db.query("SELECT furyou_riyuu_cd, furyou_suu FROM T_KOUTEI_JISSEKI_FURYOU WHERE koutei_jisseki_id = $1 "
                        "AND sakujo_flg = 0 ORDER BY furyou_riyuu_cd", [j1["koutei_jisseki_id"]])
    assert [(x["furyou_riyuu_cd"], x["furyou_suu"]) for x in fr] == [("DAKON", D(3)), ("IBUTSU", D(1))]

    # ---- メッキ・膜厚選別：読込 → 装置 → 開始 → 部材4点 ----
    with fixed_clock(jst(27, 9, 8)):
        y2 = await kj.lot_yomikomi(db, NO, "JP1")
    assert y2["errors"] == [] and y2["koutei"]["step_no"] == 30 and y2["souchi_hitsuyou"]
    # 必要量は小数4桁で四捨五入（DESIGN_NOTES 216。画面4の例の 0.99 L・あと 0.39 L は 2桁の丸めだった）
    assert [(b["itm_cd"], b["hitsuyou"], b["tani"]) for b in y2["buzai"]] == [
        ("PL-MAT-11", D("2.48"), "kg"), ("PL-MAT-14", D("0.992"), "L"), ("PL-MAT-20", D("0.496"), "L"),
        ("PL-MAT-31", D("4.96"), "m")]
    assert y2["kanryou_nyuuryoku"]["mode"] == "RANK"
    assert [r["rank_cd"] for r in y2["kanryou_nyuuryoku"]["ranks"]] == ["A", "B"]
    with pytest.raises(GyoumuError) as e:
        await kj.souchi_scan(db, NO, "CL-120-02", "JP1")
    assert e.value.message == "この装置は使えません。CL-120-02 は型式 CL-120 です。型式 PL-300 の装置をスキャンしてください。"
    assert (await kj.souchi_scan(db, NO, "PL-300-07", "JP1"))["souchi_katashiki_cd"] == "PL-300"
    with fixed_clock(jst(27, 9, 10)):
        j2 = await kj.kaishi(db, "takahashi", genpinhyo_no=NO, kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="PL-300-07",
                             sagyouku_cd="PL1")
    with fixed_clock(jst(27, 9, 22)):
        await kj.sagyousha_tsuika(db, "sato", j2["koutei_jisseki_id"], "S1002")
        s1 = await kj.buzai_scan(db, "takahashi", j2["koutei_jisseki_id"], "JP1-0004790301")
        assert s1["status"] == "OK" and s1["suuryou"] == D("2.48") and s1["nokori_tensuu"] == 3
        s2 = await kj.buzai_scan(db, "takahashi", j2["koutei_jisseki_id"], "JP1-0004790355")
        assert s2["status"] == "FUSOKU" and s2["buzai"]["fusoku"] == D("0.392")
        assert s2["message"]["message"] == "あと 0.392 L。もう1本スキャンしてください" and s2["message"]["msg_no"] == 8
        with pytest.raises(GyoumuError) as e:
            await kj.kanryou(db, "takahashi", j2["koutei_jisseki_id"], rank_suu={"A": 300, "B": 170}, furyou={"MURA": 26})
        assert e.value.code == "BUZAI_MI_SCAN"
        s3 = await kj.buzai_scan(db, "takahashi", j2["koutei_jisseki_id"], "JP1-0004790356")
        assert s3["status"] == "OK" and s3["suuryou"] == D("0.392")
        await kj.buzai_scan(db, "takahashi", j2["koutei_jisseki_id"], "JP1-0004790461")
        s5 = await kj.buzai_scan(db, "takahashi", j2["koutei_jisseki_id"], "JP1-0004790268")
    assert s5["nokori_tensuu"] == 0 and all(b["joutai"] == "SUMI" for b in s5["buzai_list"])

    # ---- 完了（ランク選別）：1トランザクションで変換・新ロット・受払 ----
    with fixed_clock(jst(27, 10, 40)):
        r2 = await kj.kanryou(db, "takahashi", j2["koutei_jisseki_id"], rank_suu={"A": 300, "B": 170},
                              furyou={"MAKUATSU": 20, "MURA": 6})
    assert r2["kekka"]["rank"] == {"A": D(300), "B": D(170)} and r2["kekka"]["furyou"] == D(26)
    nos = [(x["genpinhyo_no"], x["shutsuryoku_kbn"], x["rank_cd"], x["suuryou"]) for x in r2["lots"]]
    assert nos == [("JP1-0004821804", "RANK", "A", D(300)), ("JP1-0004821805", "RANK", "B", D(170)),
                   ("JP1-0004821806", "NG", None, D(26))]
    assert r2["label_maisuu"] == 3
    a, b, c = r2["lots"]
    assert len(a["ikisaki"]["kouho"]) == 1 and a["ikisaki"]["idou_hitsuyou"]
    assert a["ikisaki"]["message"]["message"] == "第二工場へ移動" and a["ikisaki"]["message"]["msg_no"] == 12
    assert b["ikisaki"]["fukusuu"] and [k["seni_shubetsu_kbn"] for k in b["ikisaki"]["kouho"]] == ["NORMAL", "SPECIAL"]
    assert b["ikisaki"]["kitei"]["koutei_mei"] == "外観検査"
    assert c["ikisaki"]["kouho"] == [] and "保留置場" in c["ikisaki"]["tomeoki"]
    jv = r2["koutei_jisseki"]
    assert jv["joutai_kbn"] == "DONE" and (jv["ryouhin_suu"], jv["furyou_suu"]) == (D(470), D(26))
    assert {w["sagyousha_mei"]: w["kousuu_fun"] for w in jv["sagyousha"]} == {"高橋": D(90), "佐藤": D(78)}
    assert jv["souchi"][0]["kadou_jikan_fun"] == D(90)

    h = (await db.query("SELECT * FROM T_LOT_HENKAN WHERE koutei_jisseki_id = $1", [j2["koutei_jisseki_id"]]))[0]
    assert h["henkan_shubetsu_kbn"] == "SORT" and h["joutai_kbn"] == "CONFIRMED"
    assert h["lot_henkan_no"].startswith("LT-JP1-261127-")
    ins = await db.query("SELECT l.genpinhyo_no, i.tounyuu_suuryou FROM T_LOT_HENKAN_NYUURYOKU i JOIN T_LOT l "
                         "ON l.lot_id = i.lot_id WHERE i.lot_henkan_id = $1 ORDER BY i.lot_henkan_nyuuryoku_id",
                         [h["lot_henkan_id"]])
    assert [(x["genpinhyo_no"], x["tounyuu_suuryou"]) for x in ins] == [
        (NO, D(496)), ("JP1-0004790301", D("2.48")), ("JP1-0004790355", D("0.60")), ("JP1-0004790356", D("0.392")),
        ("JP1-0004790461", D("0.496")), ("JP1-0004790268", D("4.96"))]
    outs = await db.query("SELECT sum(sanshutsu_suuryou) AS s, count(*) AS n FROM T_LOT_HENKAN_SHUTSURYOKU WHERE lot_henkan_id = $1",
                          [h["lot_henkan_id"]])
    assert (outs[0]["s"], outs[0]["n"]) == (D(496), 3)       # 数量収支：投入 496 = 300 + 170 + 26
    uk = await db.query("SELECT ukeharai_kbn, count(*) AS n FROM T_LOT_UKEHARAI WHERE hasseimoto_shubetsu_kbn = 'LOT_HENKAN' "
                        "AND hasseimoto_id = $1 GROUP BY ukeharai_kbn ORDER BY ukeharai_kbn", [h["lot_henkan_id"]])
    assert [(x["ukeharai_kbn"], x["n"]) for x in uk] == [("INPUT", 6), ("OUTPUT", 3)]
    hk = await db.query("SELECT hakkou_kbn, count(*) AS n FROM T_GENPINHYO_HAKKOU_RIREKI r JOIN T_LOT l ON l.lot_id = r.lot_id "
                        "WHERE l.genpinhyo_no IN ('JP1-0004821804','JP1-0004821805','JP1-0004821806') GROUP BY hakkou_kbn", [])
    assert [(x["hakkou_kbn"], x["n"]) for x in hk] == [("OUTPUT", 3)]
    rk = await db.query("SELECT count(*) AS n FROM T_LOT_KOUTEI_RIREKI WHERE koutei_jisseki_id = $1 AND jishou_kbn IN "
                        "('COMPLETE','ARRIVE')", [j2["koutei_jisseki_id"]])
    assert rk[0]["n"] == 4
    l = await lot(db, NO)
    assert (l["genzai_suuryou"], l["butsuri_joutai_kbn"]) == (D(0), "CONSUMED")
    assert (await lot(db, "JP1-0004790355"))["butsuri_joutai_kbn"] == "CONSUMED"
    assert (await lot(db, "JP1-0004790301"))["genzai_suuryou"] == D("22.52")
    assert (await lot(db, "JP1-0004790356"))["genzai_suuryou"] == D("4.608")
    la = await lot(db, "JP1-0004821804")
    assert (la["itm_cd"], la["sub1"], la["butsuri_joutai_kbn"], la["koutei_joutai_kbn"]) == ("SEMI-2040", "A", "WIP", "WAIT")

    # ---- 行き先を選び直す（ランクB → 追加膜厚測定） ----
    sp = next(k for k in b["ikisaki"]["kouho"] if k["seni_shubetsu_kbn"] == "SPECIAL")
    r3 = await kj.ikisaki_sentaku(db, "takahashi", "JP1-0004821805", sp["bop_shiyou_kasho_id"], sp["koutei_group_step_id"])
    assert r3["ikisaki"]["koutei_mei"] == "追加膜厚測定" and r3["ikisaki"]["jisshi_kyoten_cd"] == "JP2"
    assert (await lot(db, "JP1-0004821805"))["genzai_koutei_group_step_id"] == await step_id(db, "G-MA", 10)
    with pytest.raises(GyoumuError) as e:
        await kj.ikisaki_sentaku(db, "takahashi", "JP1-0004821804", sp["bop_shiyou_kasho_id"], sp["koutei_group_step_id"])
    assert e.value.code == "IKISAKI_FUMEI"     # ランクAは特別工程の投入品目に無い

    # ---- 系譜 ----
    back = await trace.koukou_trace(db, "JP1-0004821804")
    got = {n["genpinhyo_no"] for n in back["nodes"]}
    assert {NO, "JP1-0004790301", "JP1-0004790355", "JP1-0004790356", "JP1-0004790461", "JP1-0004790268"} <= got
    fwd = await trace.zenpou_trace(db, NO)
    assert {"JP1-0004821803", "JP1-0004821804", "JP1-0004821805", "JP1-0004821806"} <= {n["genpinhyo_no"] for n in fwd["nodes"]}
    await assert_balances(db)
