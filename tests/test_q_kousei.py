"""(q) 製品構成（BOM・BOP）：構成の照会（階層）、品目・単位の変化、部材表、子ごとの削除、使用箇所を足すときの進み方。"""
import pytest

from genpin.services import hoshu, kousei
from genpin.services.errors import GyoumuError

from conftest import D


def _bop(rows, itm, han, sub1=None):
    return next(b for b in rows if b["itm_cd"] == itm and b["han"] == han and (sub1 is None or b["sub1"] == sub1))


async def test_kousei_ichiran(db):
    rows = await kousei.kousei_ichiran(db)
    assert len(rows) == 9 and [b["houjin_cd"] for b in rows] == sorted(b["houjin_cd"] for b in rows)
    fg = _bop(rows, "FG-7310-A", 3)
    assert [(u["shiyou_jun"], u["koutei_group_cd"], u["kitei_jisshi_kyoten_cd"]) for u in fg["shiyou_kasho"]] == \
        [(10, "G-SM", "JP1"), (20, "G-KK", "JP2"), (30, "G-LD", "KSHA"), (40, "G-IK", "JP2")]
    assert fg["joutai_kbn"] == "APPROVED" and fg["henshuu_ka"] is False and fg["kakunin"] == []
    mekki = fg["shiyou_kasho"][0]["steps"][2]
    assert (mekki["step_no"], mekki["koutei_cd"]) == (30, "MEKKI")
    # 主材（流す品目）と部材、産出（ランク別）
    assert [(w["itm_cd"], w["shuzai"]) for w in mekki["tounyuu"]] == \
        [("SEMI-2030", True), ("PL-MAT-11", False), ("PL-MAT-14", False), ("PL-MAT-20", False), ("PL-MAT-31", False)]
    assert [(w["itm_cd"], w["sub1"], w["sanshutsu_hiritsu"]) for w in mekki["sanshutsu"]] == \
        [("SEMI-2040", "A", D("0.6")), ("SEMI-2040", "B", D("0.35"))]
    assert mekki["henka"] == {"hinmoku": True, "tani": False, "moto_tani": "個", "saki_tani": "個", "keisuu": D(1)}
    assert fg["shiyou_kasho"][0]["steps"][0]["henka"] is None            # 成形：品目も単位も変わらない
    # 装置型式（その型式の装置つき）と作業標準（最新の版。手順つき）
    kt = mekki["souchi_katashiki"]
    assert [k["souchi_katashiki_cd"] for k in kt] == ["PL-300"]
    assert [s["souchi_cd"] for s in kt[0]["souchi"]] == ["PL-300-07", "PL-300-08"]
    mae = fg["shiyou_kasho"][0]["steps"][1]
    hy = [h for h in mae["sagyou_hyoujun"] if h["itm_cd"] == "SEMI-2030"]
    assert len(hy) == 1 and hy[0]["han"] == 2 and hy[0]["tejun"] and hy[0]["tejun"][0]["tejun_no"] == 1
    # 作業標準・検査規格は、その工程を実際に流れる品目のものだけ（FG-7310-A の外観検査・梱包を流れるのはランクA だけ。
    # ランクB はメッキで産出されるが、この製品では外観検査へ進まない。梱包は投入の登録が無いので前の工程から引き継ぐ）
    gaikan, konpou = fg["shiyou_kasho"][1]["steps"]
    assert [(h["itm_cd"], h["sub1"]) for h in gaikan["sagyou_hyoujun"]] == [("SEMI-2040", "A")]
    assert [(h["itm_cd"], h["sub1"]) for h in konpou["sagyou_hyoujun"]] == [("SEMI-2040", "A")]
    assert [(h["itm_cd"], h["sub1"]) for h in gaikan["kensa_kikaku"]] == [("SEMI-2040", "A")]
    assert konpou["nagare_hinmoku_ids"] == gaikan["nagare_hinmoku_ids"] and len(gaikan["nagare_hinmoku_ids"]) == 1
    assert [h["itm_cd"] for h in mekki["sagyou_hyoujun"]] == ["SEMI-2030"]
    # 遷移（リワークは戻り先ステップつき）
    rw = next(r for r in fg["seni"] if r["seni_shubetsu_kbn"] == "REWORK")
    assert (rw["moto_shiyou_jun"], rw["saki_shiyou_jun"], rw["saki_step_no"]) == (10, 10, 20)
    # 実施拠点の上書き
    semi = _bop(rows, "SEMI-2040", 2)
    ma = semi["shiyou_kasho"][2]["steps"][0]
    assert ma["uwagaki"] and ma["jisshi_kyoten_cd"] == "JP2" and semi["shiyou_kasho"][2]["kitei_jisshi_kyoten_cd"] == "JP1"
    # 実際に流れる順：ランクB は 10 → 30（特別工程）→ 20 なので、30 追加膜厚測定が 20 外観検査・梱包より先
    assert [(u["shiyou_jun"], u["nagare_jun"]) for u in semi["shiyou_kasho"]] == [(10, 0), (20, 2), (30, 1)]
    assert [(t["shiyou_jun"], t["seni_shubetsu_kbn"]) for t in semi["shiyou_kasho"][0]["tsugi"]] == \
        [(20, "NORMAL"), (30, "SPECIAL")]                          # リワーク（10 → 10）は次に数えない
    assert semi["shiyou_kasho"][1]["tsugi"] == []
    assert [u["nagare_jun"] for u in fg["shiyou_kasho"]] == [0, 1, 2, 3]
    assert [s["nagare_jun"] for s in fg["shiyou_kasho"][0]["steps"]] == [0, 1, 2]
    assert kousei._nagare([1, 2, 3], [(1, 2), (2, 3), (3, 1)]) == {1: 0, 2: 1, 3: 2}   # 輪は番号順のまま
    assert kousei._nagare([1, 2, 3], []) == {1: 0, 2: 1, 3: 2}
    # SEMI-2040 A 版2 は外観検査にランクA・B の両方を投入するので、作業標準も2つ。追加膜厚測定はランクB だけ
    s_gaikan, s_konpou = semi["shiyou_kasho"][1]["steps"]
    assert [h["sub1"] for h in s_gaikan["sagyou_hyoujun"]] == ["A", "B"] == [h["sub1"] for h in s_konpou["sagyou_hyoujun"]]
    assert [h["sub1"] for h in ma["kensa_kikaku"]] == ["B"]
    # 法人で絞る
    assert {b["houjin_cd"] for b in await kousei.kousei_ichiran(db, "B")} == {"B"}


async def test_tani_no_henka_to_buzai_hyou(db):
    rows = await kousei.kousei_ichiran(db)
    lf = _bop(rows, "LF-PC", 1)
    un = lf["shiyou_kasho"][0]["steps"][0]
    assert un["henka"] == {"hinmoku": True, "tani": True, "moto_tani": "フープ", "saki_tani": "個", "keisuu": D(5000)}
    assert un["sanshutsu"][0]["tani_kansan"][0]["tani"] == "フープ"
    one = await kousei.bop_kousei(db, lf["seihin_bop_id"])
    assert one["shiyou_kasho"][0]["steps"][0]["henka"]["keisuu"] == D(5000)
    with pytest.raises(GyoumuError) as e:
        await kousei.bop_kousei(db, 999999)
    assert e.value.code == "MASTER_NASHI"
    # 部材表：部材 → 流す品目 → 出来る品目
    th = kousei.buzai_hyou(_bop(rows, "TH-7310", 1))
    assert [(x["itm_cd"], x["shurui"]) for x in th] == [("TH-PIN-01", "BUZAI"), ("TH-2040", "SHUZAI"), ("TH-7310", "SANSHUTSU")]
    assert th[0]["tounyuu"] == [{"basho": "10-10 組立", "kousei_suuryou": D(2), "nagare": 0}]
    assert th[0]["seihin_atari"] == D("2.020202") and th[1]["seihin_atari"] is None      # 製品1あたり（部材だけ）
    fg = kousei.buzai_hyou(_bop(rows, "FG-7310-A", 3))
    assert [x["itm_cd"] for x in fg if x["shurui"] == "BUZAI"] == ["PL-MAT-11", "PL-MAT-14", "PL-MAT-20", "PL-MAT-31"]
    semi = next(x for x in fg if x["itm_cd"] == "SEMI-2030")
    assert semi["shurui"] == "SHUZAI" and len(semi["tounyuu"]) == 3 and len(semi["sanshutsu"]) == 2
    # 換算が無いと見直す点に出る
    k = lf["shiyou_kasho"][0]["steps"][0]["sanshutsu"][0]["tani_kansan"][0]["hinmoku_tani_kansan_id"]
    await hoshu.hoshu_sakujo(db, "admin", "M_HINMOKU_TANI_KANSAN", k)
    lf2 = await kousei.bop_kousei(db, lf["seihin_bop_id"])
    assert lf2["shiyou_kasho"][0]["steps"][0]["henka"]["keisuu"] is None
    assert any("単位換算がありません" in x for x in lf2["kakunin"])


async def test_koutei_group_ichiran_to_sentakushi(db):
    gs = await kousei.koutei_group_ichiran(db)
    sm = next(g for g in gs if g["koutei_group_cd"] == "G-SM")
    assert [(s["step_no"], s["koutei_cd"]) for s in sm["steps"]] == [(10, "SEIKEI"), (20, "MAESHORI"), (30, "MEKKI")]
    assert [(e["moto_step_no"], e["saki_step_no"]) for e in sm["seni"]] == [(10, 20), (20, 30)]
    assert sm["steps"][0]["souchi_katashiki"][0]["souchi_katashiki_cd"] == "CL-120"
    assert {(p["itm_cd"], p["han"]) for p in sm["shiyou_seihin"]} >= {("FG-7310-A", 3), ("SEMI-2040", 2)}
    assert sm["henshuu_ka"] is False and [s["nagare_jun"] for s in sm["steps"]] == [0, 1, 2]
    assert {g["houjin_cd"] for g in await kousei.koutei_group_ichiran(db, "B")} == {"B"}
    a = sm["houjin_id"]
    hin = await kousei.sentakushi(db, "hinmoku", a)
    assert any(x["label"].startswith("SEMI-2040 A") for x in hin) and not any("TH-" in x["label"] for x in hin)
    assert len(await kousei.sentakushi(db, "kyoten", a)) == len(await kousei.sentakushi(db, "kyoten"))
    with pytest.raises(GyoumuError):
        await kousei.sentakushi(db, "nai")


async def test_shiyou_kasho_tsuika_to_sakujo(db):
    rows = await kousei.kousei_ichiran(db)
    v3 = _bop(rows, "SEMI-2040", 3)                      # 作成中の版（G-SM だけ）
    assert v3["henshuu_ka"] and len(v3["shiyou_kasho"]) == 1
    gs = await kousei.koutei_group_ichiran(db)
    kk = next(g for g in gs if g["koutei_group_cd"] == "G-KK")
    jp2 = next(x["value"] for x in await kousei.sentakushi(db, "kyoten") if x["label"].startswith("JP2"))
    r = await kousei.shiyou_kasho_tsuika(db, "admin", {"seihin_bop_id": v3["seihin_bop_id"], "shiyou_jun": "20",
                                                       "koutei_group_id": kk["koutei_group_id"],
                                                       "kitei_jisshi_kyoten_id": jp2, "hyoujun_lt": "2"})
    assert r["seni"] is not None                          # 前の使用箇所からの進み方（通常）も足した
    b = await kousei.bop_kousei(db, v3["seihin_bop_id"])
    assert [u["shiyou_jun"] for u in b["shiyou_kasho"]] == [10, 20] and b["kakunin"] == []
    assert [(s["moto_shiyou_jun"], s["saki_shiyou_jun"], s["seni_shubetsu_kbn"]) for s in b["seni"]] == [(10, 20, "NORMAL")]
    # もう1つ足す：20 からの通常の進み方が無いので足す。同じ使用順は重複
    r2 = await kousei.shiyou_kasho_tsuika(db, "admin", {"seihin_bop_id": v3["seihin_bop_id"], "shiyou_jun": 30,
                                                        "koutei_group_id": kk["koutei_group_id"],
                                                        "kitei_jisshi_kyoten_id": jp2})
    assert r2["seni"] is not None
    with pytest.raises(GyoumuError) as e:
        await kousei.shiyou_kasho_tsuika(db, "admin", {"seihin_bop_id": v3["seihin_bop_id"], "shiyou_jun": 30,
                                                       "koutei_group_id": kk["koutei_group_id"],
                                                       "kitei_jisshi_kyoten_id": jp2})
    assert e.value.code == "HOSHU_JUUFUKU"
    # 使用箇所を子ごと消す（品目割当・進み方）。hoshu の削除は子があると断る
    u10 = b["shiyou_kasho"][0]["bop_shiyou_kasho_id"]
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_sakujo(db, "admin", "M_BOP_SHIYOU_KASHO", u10)
    assert e.value.code == "HOSHU_SANSHOU_ARI"
    d = await kousei.sakujo(db, "admin", "M_BOP_SHIYOU_KASHO", u10)
    assert d["ko"] == 11 + 1                              # 品目割当 11 ＋ 進み方 1
    b = await kousei.bop_kousei(db, v3["seihin_bop_id"])
    assert [u["shiyou_jun"] for u in b["shiyou_kasho"]] == [20, 30] and len(b["seni"]) == 1
    # 承認済の版は子ごとでも消せない（何も消えない）
    fg = _bop(rows, "FG-7310-A", 3)
    with pytest.raises(GyoumuError) as e:
        await kousei.sakujo(db, "admin", "M_BOP_SHIYOU_KASHO", fg["shiyou_kasho"][0]["bop_shiyou_kasho_id"])
    assert e.value.code == "HOSHU_HAN_KOTEI"
    assert len((await kousei.bop_kousei(db, fg["seihin_bop_id"]))["shiyou_kasho"][0]["steps"][2]["tounyuu"]) == 5
    # 作成中の製品BOP を丸ごと消す
    await kousei.sakujo(db, "admin", "M_SEIHIN_BOP", v3["seihin_bop_id"])
    assert not [x for x in await kousei.kousei_ichiran(db) if x["seihin_bop_id"] == v3["seihin_bop_id"]]
    # 作業標準：承認済の版は消せない。新しい版（作成中）は手順ごと消せる（DESIGN_NOTES 220）
    hy = fg["shiyou_kasho"][0]["steps"][1]["sagyou_hyoujun"][0]
    with pytest.raises(GyoumuError) as e:
        await kousei.sakujo(db, "admin", "M_SAGYOU_HYOUJUN", hy["sagyou_hyoujun_id"])
    assert e.value.code == "HOSHU_HAN_KOTEI"
    n = await hoshu.han_shinki(db, "admin", "M_SAGYOU_HYOUJUN", hy["sagyou_hyoujun_id"])
    d = await kousei.sakujo(db, "admin", "M_SAGYOU_HYOUJUN", n["id"])
    assert d["ko"] == len(hy["tejun"])


async def test_gamen_no_kumitate(db):
    """画面（ui/screens/kousei.py）：3つのタブと、木のすべての行の右の欄・入力欄が組み立てられ、保存と業務エラーの表示が通る。"""
    import types

    ft = pytest.importorskip("flet")
    import inspect

    if "min_height" not in inspect.signature(ft.Container).parameters:
        pytest.skip("共通部品が使う Container.min_height が無い版の flet（アプリは flet 1.1.4）")
    from genpin.services import master
    from genpin.ui.screens import kousei as K

    ctx = types.SimpleNamespace(db=db, page=None, kengen_mode=False, demo_mode=True, log=lambda *a: None,
                                notify=lambda *a, **k: None, navigate=lambda *a, **k: None)
    ctx.user = await master.riyousha_settei(db, "admin")
    k = K.Kousei(ctx, {})
    await k.load()
    assert k.view == "ichiran" and k.bop["joutai_kbn"] == "APPROVED"
    k.draw()
    assert len(k.parts["ichiran"]["list"].controls) > 20          # 承認済の製品は開いた状態で出る
    k.view = "seihin"
    for b in k.bops:
        k.bop_id, k.sel = b["seihin_bop_id"], ("bop",)
        k.draw()
        for key in list(k.nodes):
            k.sel = key
            k.draw()
            assert k.parts["seihin"]["right"].content is not None
    lst = k.parts["seihin"]["list"]
    k.sub = "buzai"
    k.draw()
    assert k.parts["seihin"]["list"] is lst and len(lst.controls) == 1   # 枠は使い回す（送り位置を保つ）
    k.sub, k.view = "nagare", "group"
    for g in k.groups:
        k.group_id, k.gsel = g["koutei_group_id"], ("g",)
        k.draw()
        for key in list(k.nodes):
            k.gsel = key
            k.draw()
    # 作成中の版に工程グループを足す（入力欄 → 保存 → 足した行が選ばれる）
    d = next(b for b in k.bops if b["joutai_kbn"] == "DRAFT")
    k.open_bop(d["seihin_bop_id"])
    k.f_usage(k.bop)
    assert k.form["vals"]["shiyou_jun"] == "20"
    k.form["vals"]["koutei_group_id"] = str(next(g for g in k.groups if g["koutei_group_cd"] == "G-KK")["koutei_group_id"])
    await k.form_hozon()
    assert k.form is None and k.err is None and k.sel[0] == "u" and len(k.bop["shiyou_kasho"]) == 2
    assert len(k.bop["seni"]) == 1
    u = k.bop["shiyou_kasho"][1]
    k.f_wariate(k.bop, u, u["steps"][0], "IN")                    # 品目を入れずに保存 → 右の欄に業務エラー
    await k.form_hozon()
    assert k.form is not None and k.err.code == "HOSHU_HISSU"
    # 権限で出し分けるとき、マスタの登録を持たない利用者には操作を出さない
    ctx.kengen_mode = True
    ctx.user = {**await master.riyousha_settei(db, "takahashi"), "kengen": {"roles": [], "kengen": {}, "zenken": False}}
    k2 = K.Kousei(ctx, {"view": "seihin", "bop": str(d["seihin_bop_id"])})
    await k2.load()
    assert k2.can_edit is False and k2.view == "seihin" and k2.bop_id == d["seihin_bop_id"]
    k2.draw()


async def _mid111_atarashii_han(db):
    """G-111A の新しい版を作って承認し、MID-111 の新しい版（作成中）を作る（DESIGN_NOTES 59 の付け替えの手順）。"""
    gs = await kousei.koutei_group_ichiran(db)
    g1 = next(g for g in gs if g["koutei_group_cd"] == "G-111A" and g["joutai_kbn"] == "APPROVED")
    g2 = await hoshu.han_shinki(db, "admin", "M_KOUTEI_GROUP", g1["koutei_group_id"])
    rows = await kousei.kousei_ichiran(db)
    mid = next(b for b in rows if b["itm_cd"] == "MID-111" and b["joutai_kbn"] == "APPROVED")
    n = await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", mid["seihin_bop_id"])
    return g1, g2, await kousei.bop_kousei(db, n["id"])


async def test_tsukekae_de_wariate_ga_utsuru(db):
    """工程グループを別の版に付け替えると、品目割当・拠点の上書きが同じ工程の新しいステップへ移る（DESIGN_NOTES 239）。"""
    g1, g2, b = await _mid111_atarashii_han(db)
    m = await kousei.shounin_mitooshi(db, "M_KOUTEI_GROUP", g2["id"])
    assert m["mae"]["id"] == g1["koutei_group_id"] and m["sa"] == ["前の版と同じ内容です"]
    assert {p["itm_cd"] for p in m["eikyou_bop"]} == {"MID-111"}            # 前の版を使う製品BOP（作成中の新しい版も）
    await hoshu.han_shounin(db, "admin", "M_KOUTEI_GROUP", g2["id"])
    u = b["shiyou_kasho"][0]
    n_w = sum(len(s["tounyuu"]) + len(s["sanshutsu"]) for s in u["steps"])
    assert n_w >= 2 and u["koritsu"] == 0
    mi = await kousei.tsukekae_mitooshi(db, u["bop_shiyou_kasho_id"], g2["id"])
    assert mi["wariate"] == n_w and mi["utsusenai"] == []
    await hoshu.hoshu_hozon(db, "admin", "M_BOP_SHIYOU_KASHO", {"koutei_group_id": g2["id"]}, u["bop_shiyou_kasho_id"])
    b2 = await kousei.bop_kousei(db, b["seihin_bop_id"])
    u2 = b2["shiyou_kasho"][0]
    assert u2["koutei_group_id"] == g2["id"] and u2["koritsu"] == 0
    assert sum(len(s["tounyuu"]) + len(s["sanshutsu"]) for s in u2["steps"]) == n_w     # 木に残る
    assert [s["koutei_cd"] for s in u2["steps"]] == [s["koutei_cd"] for s in u["steps"]]
    r = await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", b["seihin_bop_id"])
    assert r["haishi"]
    # 承認の確認（製品BOP）：対象・廃止になる版・差
    gs = await kousei.koutei_group_ichiran(db)
    assert next(g for g in gs if g["koutei_group_id"] == g2["id"])["shiyou_seihin"]


async def test_tsukekae_utsusenai_to_tomaru(db):
    """移す先の工程が無いと付け替えを止め、件数と工程名を出す。直接の割当も別の版の工程は断る。"""
    g1, g2, b = await _mid111_atarashii_han(db)
    u = b["shiyou_kasho"][0]
    s0 = next(s for s in u["steps"] if s["tounyuu"] or s["sanshutsu"])
    g2b = next(g for g in await kousei.koutei_group_ichiran(db) if g["koutei_group_id"] == g2["id"])
    st = next(s for s in g2b["steps"] if s["koutei_id"] == s0["koutei_id"])
    await kousei.sakujo(db, "admin", "M_KOUTEI_GROUP_STEP", st["koutei_group_step_id"])
    mi = await kousei.tsukekae_mitooshi(db, u["bop_shiyou_kasho_id"], g2["id"])
    assert mi["utsusenai"] and mi["utsusenai"][0]["koutei_mei"] == s0["koutei_mei"]
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "admin", "M_BOP_SHIYOU_KASHO", {"koutei_group_id": g2["id"]}, u["bop_shiyou_kasho_id"])
    assert e.value.code == "BOP_TSUKEKAE_FUKA" and s0["koutei_mei"] in e.value.message
    assert (await kousei.bop_kousei(db, b["seihin_bop_id"]))["shiyou_kasho"][0]["koutei_group_id"] == g1["koutei_group_id"]
    # 別の版の工程を指す品目の割当は、マスタ保守の汎用の保存でも断る
    other = next(s for s in g2b["steps"] if s["koutei_group_step_id"] != st["koutei_group_step_id"])
    w = (s0["tounyuu"] + s0["sanshutsu"])[0]
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "admin", "M_BOP_HINMOKU_WARIATE", {"koutei_group_step_id": other["koutei_group_step_id"]},
                                w["bop_hinmoku_wariate_id"])
    assert e.value.code == "HOSHU_CHECK"


async def test_koritsu_shita_wariate_wa_shounin_dekinai(db):
    """付け替えの前の不具合で、工程グループの版に無い工程を指したまま残った割当は、見直す点に出て承認を止める。
    使用箇所を保存し直すと同じ工程へ移り、承認できる（DESIGN_NOTES 239）。"""
    from genpin.db.base import update

    g1, g2, b = await _mid111_atarashii_han(db)
    await hoshu.han_shounin(db, "admin", "M_KOUTEI_GROUP", g2["id"])
    u = b["shiyou_kasho"][0]
    await update(db, "M_BOP_SHIYOU_KASHO", u["bop_shiyou_kasho_id"], {"koutei_group_id": g2["id"]}, "admin", "TEST")  # 前の不具合
    b2 = await kousei.bop_kousei(db, b["seihin_bop_id"])
    n = b2["shiyou_kasho"][0]["koritsu"]
    assert n >= 2 and any("今の版に無い工程" in x for x in b2["kakunin"])
    assert next(x for x in b2["kakunin_ichi"] if "今の版に無い工程" in x["text"])["bop_shiyou_kasho_id"] == u["bop_shiyou_kasho_id"]
    assert (await hoshu.koritsu(db, b["seihin_bop_id"]))[0]["kensuu"] == n
    with pytest.raises(GyoumuError) as e:
        await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", b["seihin_bop_id"])
    assert e.value.code == "HOSHU_HAN_KORITSU"
    await hoshu.hoshu_hozon(db, "admin", "M_BOP_SHIYOU_KASHO", {"hyoujun_lt": "3"}, u["bop_shiyou_kasho_id"])
    assert (await kousei.bop_kousei(db, b["seihin_bop_id"]))["shiyou_kasho"][0]["koritsu"] == 0
    await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", b["seihin_bop_id"])


async def test_shounin_mitooshi_to_kyoutsuu(db):
    """承認の前の確認：製品BOP は前の承認済の版との差と未完了の製造指示。作業標準は手順の数。版の無い付帯情報が効く製品。"""
    rows = await kousei.kousei_ichiran(db)
    v3 = _bop(rows, "SEMI-2040", 3)
    m = await kousei.shounin_mitooshi(db, "M_SEIHIN_BOP", v3["seihin_bop_id"])
    assert m["taishou"].startswith("製品BOP SEMI-2040 A") and m["han"] == 3 and m["mae"]["han"] == 2
    assert sum(1 for x in m["sa"] if x.startswith("外す：工程グループ ")) == 2 and not m["onaji"], m["sa"]
    assert isinstance(m["kyuuhan_shiji"], list) and m["eikyou_bop"] == []
    fg = _bop(rows, "FG-7310-A", 3)
    hy = fg["shiyou_kasho"][0]["steps"][1]["sagyou_hyoujun"][0]
    n = await hoshu.han_shinki(db, "admin", "M_SAGYOU_HYOUJUN", hy["sagyou_hyoujun_id"])
    m = await kousei.shounin_mitooshi(db, "M_SAGYOU_HYOUJUN", n["id"])
    assert m["mae"]["id"] == hy["sagyou_hyoujun_id"] and m["sa"] == ["前の版と同じ内容です"] and m["onaji"]
    with pytest.raises(GyoumuError):
        await kousei.shounin_mitooshi(db, "M_HINMOKU", 1)
    mekki = fg["shiyou_kasho"][0]["steps"][2]
    assert {b["itm_cd"] for b in kousei.kyoutsuu_seihin(rows, koutei_id=mekki["koutei_id"])} == {"FG-7310-A", "SEMI-2040"}
    assert all(b["joutai_kbn"] != "OBSOLETE" for b in kousei.kyoutsuu_seihin(rows, koutei_id=mekki["koutei_id"]))
    pl = mekki["tounyuu"][1]["hinmoku_id"]
    assert len(kousei.kyoutsuu_seihin(rows, hinmoku_id=pl)) == 3


async def test_gamen_narabi_hakai_shounin(db, monkeypatch):
    """画面：作る順でも全行を組み立てられる／入力が変わっていれば切替の前に破棄の確認／承認の確認に対象・差が出る／
    工程グループの付け替えの前に割当を移す確認（DESIGN_NOTES 239・242・243・244）。"""
    import types

    ft = pytest.importorskip("flet")
    import inspect

    if "min_height" not in inspect.signature(ft.Container).parameters:
        pytest.skip("共通部品が使う Container.min_height が無い版の flet（アプリは flet 1.1.4）")
    from genpin.services import master
    from genpin.ui import components as C
    from genpin.ui.screens import kousei as K

    asked = []

    def fake_confirm(ctx, title, message, on_ok, **kw):
        asked.append({"title": title, "message": message, "on_ok": on_ok, **kw})

    monkeypatch.setattr(C, "confirm_dialog", fake_confirm)
    navs = []
    ctx = types.SimpleNamespace(db=db, page=None, kengen_mode=False, demo_mode=True, log=lambda *a: None, prefs=None,
                                notify=lambda *a, **k: None, navigate=lambda *a, **k: navs.append((a, k)))
    ctx.user = await master.riyousha_settei(db, "admin")
    k = K.Kousei(ctx, {})
    await k.load_narabi()
    await k.load()
    assert k.narabi == "gyaku"
    k.draw()
    k.narabi = "jun"
    k.draw()
    assert K.ichiran_cols("jun")[1][0] == "投入・部材" and K.ichiran_cols("gyaku")[1][0] == "産出・変化"
    k.view = "seihin"
    for b in k.bops:
        k.bop_id, k.sel = b["seihin_bop_id"], ("bop",)
        for sub in ("nagare", "buzai"):
            k.sub = sub
            k.draw()
            for key in list(k.nodes):
                k.sel = key
                k.draw()
    k.sub = "nagare"
    fg = next(b for b in k.bops if b["itm_cd"] == "FG-111X")
    k.open_bop(fg["seihin_bop_id"])
    assert navs and navs[-1][1] == {"_kiroku": True, "view": "seihin", "bop": fg["seihin_bop_id"]}   # URL に残す
    # 作る順の木：元の中間品（MID-111）が製品より上
    texts = [getattr(getattr(c, "key", None), "value", c.key) if hasattr(c, "key") else None for c in k.parts["seihin"]["list"].controls]
    assert texts.index("n_mb_" + str(next(b for b in k.bops if b["itm_cd"] == "MID-111")["seihin_bop_id"])) < texts.index("n_bop")
    # 入力が変わっていなければ確認なしで移り、変わっていれば破棄の確認
    d = next(b for b in k.bops if b["joutai_kbn"] == "DRAFT")
    k.open_bop(d["seihin_bop_id"])
    k.f_usage(k.bop)
    k.pick(("bop",))
    assert k.form is None and not asked
    k.f_usage(k.bop)
    k.form["vals"]["hyoujun_lt"] = "5"
    k.pick(("bop",))
    assert k.form is not None and asked[-1]["ok_text"] == "破棄する" and asked[-1]["cancel_text"] == "入力に戻る"
    await C.call(asked[-1]["on_ok"])
    assert k.form is None and k.sel == ("bop",)
    # 承認の確認：対象と版、廃止になる版、差
    await k.han_shounin("M_SEIHIN_BOP", d["seihin_bop_id"])
    msg = asked[-1]["message"]
    assert asked[-1]["title"] == "承認" and isinstance(msg, ft.Column)
    assert "SEMI-2040 A" in msg.controls[0].value and "版3" in msg.controls[0].value
    # 工程グループの付け替え：割当を移す確認を出してから保存する
    g1 = next(g for g in k.groups if g["koutei_group_cd"] == "G-111A" and g["joutai_kbn"] == "APPROVED")
    g2 = await hoshu.han_shinki(db, "admin", "M_KOUTEI_GROUP", g1["koutei_group_id"])
    await hoshu.han_shounin(db, "admin", "M_KOUTEI_GROUP", g2["id"])
    mid = next(b for b in k.bops if b["itm_cd"] == "MID-111")
    nb = await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", mid["seihin_bop_id"])
    await k.reload()
    k.open_bop(nb["id"])
    u = k.bop["shiyou_kasho"][0]
    k.f_usage(k.bop, u)
    k.form["vals"]["koutei_group_id"] = str(g2["id"])
    await k.form_hozon()
    assert asked[-1]["title"] == "工程グループの付け替え" and "品目の割当" in asked[-1]["message"]
    await C.call(asked[-1]["on_ok"])
    u2 = k.bop["shiyou_kasho"][0]
    assert u2["koutei_group_id"] == g2["id"] and sum(len(s["tounyuu"]) + len(s["sanshutsu"]) for s in u2["steps"]) >= 2
    # 工程グループの画面：ほかの版を使う製品
    k.open_group(g2["id"])
    assert any(n.get("gban") for n in k.nodes.values())


def _walk_ctrls(c):
    """部品の木を前から順にたどる（content・controls・actions）。"""
    import flet as ft

    yield c
    for attr in ("content", "controls", "actions"):
        v = getattr(c, attr, None)
        if isinstance(v, ft.Control):
            yield from _walk_ctrls(v)
        elif isinstance(v, list):
            for x in v:
                if isinstance(x, ft.Control):
                    yield from _walk_ctrls(x)


def _texts_in(c) -> list[str]:
    import flet as ft

    return [x.value for x in _walk_ctrls(c) if isinstance(x, ft.Text) and isinstance(x.value, str)]


def _keys_in(c) -> list[str]:
    return [str(getattr(x, "key", None)) for x in _walk_ctrls(c) if getattr(x, "key", None) is not None]


def _btn_kinds(c) -> list[str]:
    return [x.data["btn_kind"] for x in _walk_ctrls(c) if isinstance(getattr(x, "data", None), dict) and "btn_kind" in x.data]


async def test_gamen_fiori(db, monkeypatch):
    """SAP Fiori風の製品構成（UI/UX レビュー A-1・A-2・A-5〜A-7・A-9・A-12）：全行の Object page が組み立てられ、
    強調ボタンは1つまで、フッターは入力中（やめる／保存）だけ、業務エラーと承認の結果は見出しの直下、子を足す操作は
    セクションの右上、新規の入力中は左の列を空のページにする、工程グループは左に一覧の列。"""
    import types

    ft = pytest.importorskip("flet")
    import inspect

    if "min_height" not in inspect.signature(ft.Container).parameters:
        pytest.skip("共通部品が使う Container.min_height が無い版の flet（アプリは flet 1.1.4）")
    from genpin.services import master
    from genpin.ui import components as C
    from genpin.ui import theme as T
    from genpin.ui.screens import kousei as K

    asked = []
    monkeypatch.setattr(C, "confirm_dialog", lambda ctx, title, message, on_ok, **kw: asked.append((title, on_ok)))
    ctx = types.SimpleNamespace(db=db, page=None, kengen_mode=False, demo_mode=True, log=lambda *a: None, prefs=None,
                                notify=lambda *a, **k: None, navigate=lambda *a, **k: None)
    ctx.user = await master.riyousha_settei(db, "admin")
    assert K.FIORI_SURFACE is True
    T.apply("fiori")
    try:
        k = K.Kousei(ctx, {})
        await k.load()
        k.draw()
        right = k.parts["seihin"]["right"]
        k.view = "seihin"
        for b in k.bops:
            k.bop_id, k.sel = b["seihin_bop_id"], ("bop",)
            k.draw()
            for key in list(k.nodes):
                k.sel = key
                k.draw()
                page = right.content
                assert page is not None and _btn_kinds(page).count("primary") <= 1, (b["itm_cd"], key)
                assert len(page.controls) == 2, (b["itm_cd"], key)       # 見出しと本文だけ（フッターなし）
        # 作成中の版：見出しの右に承認（強調）・削除、子を足す操作はセクション、版の札と要点
        d = next(b for b in k.bops if b["joutai_kbn"] == "DRAFT")
        k.open_bop(d["seihin_bop_id"])
        page = right.content
        keys, texts = _keys_in(page), _texts_in(page)
        assert {"kb_shounin", "kb_sakujo", "kb_bi", "kb_usage", "kb_seni"} <= set(keys)
        assert f"版{d['han']}" in texts and "適用開始日" in texts and texts.index("工程グループを足す") > texts.index("詳細")
        # 子の行（工程）を選んでも親の製品の版・状態が見出しに出る。投入・産出を足すのはセクション
        u = d["shiyou_kasho"][0]
        k.pick(("s", u["bop_shiyou_kasho_id"], u["steps"][0]["koutei_group_step_id"]))
        texts = _texts_in(right.content)
        assert f"製品BOP 版{d['han']}" in texts and {"kb_in", "kb_out", "kb_kt", "kb_hy"} <= set(_keys_in(right.content))
        # 業務エラー（空の版の承認など）は見出しの直下（「詳細」より前）
        k.pick(("bop",))
        k.err = GyoumuError("HOSHU_HISSU", koumoku="適用開始日")
        k.draw()
        texts = _texts_in(right.content)
        head = C.split_message(k.err.message)[0]
        assert head in texts and texts.index(head) < texts.index("詳細")
        k.err = None
        # 入力中：フッターは「やめる／保存」だけ、見出しに対象の場所
        k.f_seni(k.bop)
        page = right.content
        assert len(page.controls) == 3 and set(_keys_in(page.controls[-1])) >= {"f_yameru", "f_hozon"}
        assert "f_sakujo" not in _keys_in(page.controls[-1]) and f"{K._hin(d)} 版{d['han']}" in _texts_in(page)
        k.form_yameru()
        # 投入・部材の数量の欄の右に単位
        w = next(x for s in u["steps"] for x in s["tounyuu"])
        s = next(s for s in u["steps"] if w in s["tounyuu"])
        k.f_wariate(k.bop, u, s, "IN", w)
        assert w["kijun_tani"] in _texts_in(right.content)
        k.form_yameru()
        # 新規の入力中は左の列を空のページ（別の製品の木を残さない）
        k.f_bop_shinki()
        assert "新しい製品BOP を作成中" in _texts_in(k.parts["seihin"]["empty"]) and not k.parts["seihin"]["tree"].visible
        k.form_yameru()
        assert k.parts["seihin"]["tree"].visible and not k.parts["seihin"]["empty"].visible
        # 工程グループ：左に一覧の列（版・状態の札つき）、中に木、右に中身
        k.view = "group"
        for g in k.groups:
            k.group_id, k.gsel = g["koutei_group_id"], ("g",)
            k.draw()
            for key in list(k.nodes):
                k.gsel = key
                k.draw()
                assert _btn_kinds(k.parts["group"]["right"].content).count("primary") <= 1, (g["koutei_group_cd"], key)
        lst = _texts_in(k.parts["group"]["glist"])
        assert all(f"{g['koutei_group_cd']}　{g['koutei_group_mei']}" in lst for g in k.groups) and "承認済" in lst
        # 一覧：フィルターバー（検索・法人・版の状態を1行）
        k.view = "ichiran"
        k.draw()
        assert {"f_houjin", "f_haishi", "f_clear", "ks_kensaku"} <= set(_keys_in(k.parts["ichiran"]["top"]))
    finally:
        T.apply("standard")


async def test_hiraku_saki_to_tani(db):
    """マスタ保守の行から製品構成で開く先（hiraku_saki）／品目の選択肢の基準単位（sentakushi の tani）／
    品目の使用箇所に製品BOP の ID（マスタ参照の「製品構成で開く」）。"""
    from genpin.services import master

    rows = await kousei.kousei_ichiran(db)
    b = next(x for x in rows if x["itm_cd"] == "FG-111X")
    u = b["shiyou_kasho"][0]
    s = u["steps"][0]
    w = (s["tounyuu"] + s["sanshutsu"])[0]
    assert await kousei.hiraku_saki(db, "M_SEIHIN_BOP", b["seihin_bop_id"]) == {"bop": b["seihin_bop_id"], "group": None}
    assert (await kousei.hiraku_saki(db, "M_BOP_SHIYOU_KASHO", u["bop_shiyou_kasho_id"]))["bop"] == b["seihin_bop_id"]
    assert await kousei.hiraku_saki(db, "M_BOP_HINMOKU_WARIATE", w["bop_hinmoku_wariate_id"]) == {
        "bop": b["seihin_bop_id"], "group": None, "sel": f"w.{w['bop_hinmoku_wariate_id']}"}       # その割当の行を選んで開く
    assert await kousei.hiraku_saki(db, "M_KOUTEI_GROUP_STEP", s["koutei_group_step_id"]) == {
        "bop": None, "group": u["koutei_group_id"], "sel": f"gs.{s['koutei_group_step_id']}"}
    assert await kousei.hiraku_saki(db, "M_HINMOKU", 1) == {"bop": None, "group": None}
    assert kousei.hiraku_taishou("M_BOP_SENI") and not kousei.hiraku_taishou("M_HINMOKU")
    items = await kousei.sentakushi(db, "hinmoku")
    assert all(i["tani"] for i in items) and all(i["tani"] is None for i in await kousei.sentakushi(db, "kyoten"))
    us = await master.hinmoku_shiyou_kasho(db, w["hinmoku_id"])
    assert any(x["seihin_bop_id"] == b["seihin_bop_id"] and x["joutai_kbn"] == "APPROVED" for x in us["wariate"])
