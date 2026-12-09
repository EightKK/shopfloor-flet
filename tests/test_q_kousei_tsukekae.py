"""(q) 製品構成：工程グループの付け替えで品目割当・実施拠点の上書き・進み方の入る工程を移す対応づけ（1対1。DESIGN_NOTES 248）、
移せない孤立行の扱い（DESIGN_NOTES 249）、部材表の製品1あたり（DESIGN_NOTES 250）、論理削除・存在しない行。"""
import pytest

from genpin.db.base import insert, update
from genpin.services import hoshu, kousei
from genpin.services.errors import GyoumuError

from conftest import D

KASHO = "M_BOP_SHIYOU_KASHO"


async def _sm(db):
    """G-SM 版1（承認済。10 成形・20 前処理・30 メッキ）、SEMI-2040 版3（作成中。G-SM 版1 を1回使う）の使用箇所。"""
    gs = await kousei.koutei_group_ichiran(db)
    g1 = next(g for g in gs if g["koutei_group_cd"] == "G-SM" and g["joutai_kbn"] == "APPROVED")
    b = next(x for x in await kousei.kousei_ichiran(db) if x["itm_cd"] == "SEMI-2040" and x["han"] == 3)
    u = b["shiyou_kasho"][0]
    assert u["koutei_group_id"] == g1["koutei_group_id"]
    return g1["koutei_group_id"], b, u["bop_shiyou_kasho_id"]


async def _han(db, gid) -> int:
    """gid から工程グループの新しい版（作成中）を作る。作成中の版は対象ごとに1つ（DESIGN_NOTES 251）なので、同じコードの
    作成中の版は先に廃止にしておく（ここで確かめたいのは版どうしの工程の対応づけで、版の状態ではない）。"""
    await db.execute("""UPDATE M_KOUTEI_GROUP SET joutai_kbn = 'OBSOLETE' WHERE joutai_kbn = 'DRAFT' AND (houjin_id, koutei_group_cd) =
                          (SELECT houjin_id, koutei_group_cd FROM M_KOUTEI_GROUP WHERE koutei_group_id = $1)""", [gid])
    return (await hoshu.han_shinki(db, "admin", "M_KOUTEI_GROUP", gid))["id"]


async def _steps(db, gid) -> dict:
    """{ステップ番号: {'id','koutei_id','koutei_cd'}}"""
    return {r["step_no"]: r for r in await db.query(
        """SELECT s.koutei_group_step_id AS id, s.step_no, s.koutei_id, p.koutei_cd FROM M_KOUTEI_GROUP_STEP s
             JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id WHERE s.koutei_group_id = $1 AND s.sakujo_flg = 0""", [gid])}


async def _tasu_step(db, gid, no, koutei_cd):
    k = await db.query("SELECT koutei_id FROM M_KOUTEI WHERE koutei_cd = $1 AND sakujo_flg = 0", [koutei_cd])
    await hoshu.hoshu_hozon(db, "admin", "M_KOUTEI_GROUP_STEP", {"koutei_group_id": gid, "step_no": no,
                                                                 "koutei_id": k[0]["koutei_id"], "step_shubetsu_kbn": "INHOUSE"})


async def _bangou(db, gid, mae, ato):
    await hoshu.hoshu_hozon(db, "admin", "M_KOUTEI_GROUP_STEP", {"step_no": ato}, (await _steps(db, gid))[mae]["id"])


async def _kyoten(db, cd="JP2") -> int:
    return (await db.query("SELECT kyoten_id FROM M_KYOTEN WHERE kyoten_cd = $1", [cd]))[0]["kyoten_id"]


async def _uwagaki(db, uid, sid):
    return (await hoshu.hoshu_hozon(db, "admin", "M_BOP_STEP_KYOTEN", {"bop_shiyou_kasho_id": uid, "koutei_group_step_id": sid,
                                                                      "jisshi_kyoten_id": await _kyoten(db)}))["id"]


async def _rework(db, b, uid, sid):
    return (await hoshu.hoshu_hozon(db, "admin", "M_BOP_SENI", {
        "seihin_bop_id": b["seihin_bop_id"], "seni_moto_bop_shiyou_kasho_id": uid, "seni_saki_bop_shiyou_kasho_id": uid,
        "seni_saki_koutei_group_step_id": sid, "seni_shubetsu_kbn": "REWORK"}))["id"]


async def _sasu(db, uid) -> list[tuple]:
    """使用箇所の行が指すステップ：[(表, 工程グループ ID, ステップ番号, 工程コード)]（並べたもの）"""
    rows = await db.query("""
        WITH x AS (SELECT 'W' AS t, koutei_group_step_id AS sid FROM M_BOP_HINMOKU_WARIATE WHERE bop_shiyou_kasho_id = $1
                     AND sakujo_flg = 0
                   UNION ALL SELECT 'K', koutei_group_step_id FROM M_BOP_STEP_KYOTEN WHERE bop_shiyou_kasho_id = $1 AND sakujo_flg = 0
                   UNION ALL SELECT 'S', seni_saki_koutei_group_step_id FROM M_BOP_SENI WHERE seni_saki_bop_shiyou_kasho_id = $1
                     AND sakujo_flg = 0 AND seni_saki_koutei_group_step_id IS NOT NULL)
        SELECT x.t, s.koutei_group_id AS gid, s.step_no, p.koutei_cd FROM x
          JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_step_id = x.sid JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id""", [uid])
    return sorted((r["t"], r["gid"], r["step_no"], r["koutei_cd"]) for r in rows)


async def _kaeru(db, uid, gid):
    """見通し（kousei.tsukekae_mitooshi）と保存（hoshu.hoshu_hozon）を両方行い、食い違わないことを確かめる。
    戻り値: (見通し, 保存の結果 または 業務エラー)"""
    mi = await kousei.tsukekae_mitooshi(db, uid, gid)
    try:
        r = await hoshu.hoshu_hozon(db, "admin", KASHO, {"koutei_group_id": gid}, uid)
    except GyoumuError as e:
        assert e.code == "BOP_TSUKEKAE_FUKA" and mi["utsusenai"], (e.message, mi)
        assert f"{sum(x['kensuu'] for x in mi['utsusenai'])} 件" in e.message
        for x in mi["utsusenai"]:
            assert f"{x['step_no']} {x['koutei_mei']}（{x['riyuu']}）" in e.message
        return mi, e
    assert not mi["utsusenai"], mi
    assert r["koutei_group_id"] == gid
    assert r["tsukekae"] == {"utsushita": mi["wariate"] + mi["kyoten"] + mi["seni"], "nokori": []}
    return mi, r


async def test_bangou_ga_kawaru_steps_ga_fueru(db):
    """工程は同じでステップ番号だけ変わった・ステップが増えた版へ付け替えると、品目割当・実施拠点の上書き・進み方の入る工程が
    同じ工程のステップへ移る。"""
    g1, b, uid = await _sm(db)
    s1 = await _steps(db, g1)
    await _uwagaki(db, uid, s1[30]["id"])
    await _rework(db, b, uid, s1[20]["id"])
    g2 = await _han(db, g1)
    await _bangou(db, g2, 30, 35)
    await _bangou(db, g2, 20, 25)
    await _tasu_step(db, g2, 40, "MAKUATSU")                 # 増えたステップ（移す行は無い）
    mi, r = await _kaeru(db, uid, g2)
    assert (mi["wariate"], mi["kyoten"], mi["seni"]) == (11, 1, 1)
    sasu = await _sasu(db, uid)
    assert {x[1] for x in sasu} == {g2}
    assert ("K", g2, 35, "MEKKI") in sasu and ("S", g2, 25, "MAESHORI") in sasu
    assert [x for x in sasu if x[0] == "W" and x[3] == "MEKKI"] == [("W", g2, 35, "MEKKI")] * 7
    assert (await kousei.bop_kousei(db, b["seihin_bop_id"]))["shiyou_kasho"][0]["koritsu"] == 0


async def test_steps_ga_heru_to_tomaru(db):
    """前の版の工程が新しい版に無いと（ステップが減った）、移せない行と理由を見通しに出し、保存は止まる（何も変えない）。"""
    g1, b, uid = await _sm(db)
    await _rework(db, b, uid, (await _steps(db, g1))[20]["id"])
    g2 = await _han(db, g1)
    await kousei.sakujo(db, "admin", "M_KOUTEI_GROUP_STEP", (await _steps(db, g2))[20]["id"])
    mae = await _sasu(db, uid)
    mi, e = await _kaeru(db, uid, g2)
    assert mi["utsusenai"] == [{"step_no": 20, "koutei_mei": "前処理", "riyuu": hoshu.RIYUU_NASHI, "kensuu": 3}]
    assert isinstance(e, GyoumuError) and await _sasu(db, uid) == mae


async def test_onaji_koutei_ga_fukusuu(db):
    """同じ工程が複数あるとき：前1→新2（番号が合えば移る。合わなければ止まる）、前2→新1（行のある前のステップが余れば止まる。
    行が無ければ止めない）、前2→新2（番号が合うもの・残りは順に1対1）。2つを1つのステップにまとめない。"""
    g1, b, uid = await _sm(db)
    s1 = await _steps(db, g1)
    await _uwagaki(db, uid, s1[30]["id"])
    # 前1→新2 で番号が合わない（30 → 35・45）：どちらか決まらないので止まる
    g3 = await _han(db, g1)
    await _bangou(db, g3, 30, 35)
    await _tasu_step(db, g3, 45, "MEKKI")
    mi, e = await _kaeru(db, uid, g3)
    assert isinstance(e, GyoumuError)
    assert {(x["step_no"], x["riyuu"]) for x in mi["utsusenai"]} == {(30, hoshu.RIYUU_AIMAI)}
    # 前1→新2：30 メッキ → 30・40 メッキ。番号が同じ 30 へ
    g2 = await _han(db, g1)
    await _tasu_step(db, g2, 40, "MEKKI")
    mi, r = await _kaeru(db, uid, g2)
    assert not isinstance(r, GyoumuError) and mi["kyoten"] == 1
    assert ("K", g2, 30, "MEKKI") in await _sasu(db, uid)
    # 前2→新1：G-SM 版2（30・40 メッキ）の 30・40 に拠点の上書き → 版1（30 だけ）へは、40 の行の行き先が無いので止まる
    s2 = await _steps(db, g2)
    k40 = await _uwagaki(db, uid, s2[40]["id"])
    mi, e = await _kaeru(db, uid, g1)
    assert isinstance(e, GyoumuError) and "同じキー" not in e.message
    assert mi["utsusenai"] == [{"step_no": 40, "koutei_mei": "メッキ・膜厚選別", "riyuu": hoshu.RIYUU_AIMAI, "kensuu": 1}]
    # 前2→新2：版2（30・40）→ 版4（30・50）。30 は 30 へ、残りの 40 は 50 へ（1対1）
    g4 = await _han(db, g2)
    await _bangou(db, g4, 40, 50)
    mi, r = await _kaeru(db, uid, g4)
    assert not isinstance(r, GyoumuError) and mi["kyoten"] == 2
    sasu = await _sasu(db, uid)
    assert ("K", g4, 30, "MEKKI") in sasu and ("K", g4, 50, "MEKKI") in sasu
    # 前2→新1 でも、余る前のステップ（50）に行が無ければ止めない
    s50 = (await _steps(db, g4))[50]["id"]
    ks = await db.query("SELECT bop_step_kyoten_id AS id FROM M_BOP_STEP_KYOTEN WHERE bop_shiyou_kasho_id = $1 "
                        "AND koutei_group_step_id = $2 AND sakujo_flg = 0", [uid, s50])
    await hoshu.hoshu_sakujo(db, "admin", "M_BOP_STEP_KYOTEN", ks[0]["id"])
    mi, r = await _kaeru(db, uid, g1)
    assert not isinstance(r, GyoumuError) and mi["utsusenai"] == []
    assert [x for x in await _sasu(db, uid) if x[0] == "K"] == [("K", g1, 30, "MEKKI")]
    assert k40


async def test_ikisaki_ga_kasanaru_to_utsusanai(db):
    """前の不具合で古い版のステップを指したまま残った拠点の上書きは、同じ使用箇所が今の版の同じステップにもう上書きを
    持っていれば、保存し直しても移さない（1つのステップにまとめない）。移せない件数を保存の結果に出す。"""
    g1, b, uid = await _sm(db)
    g2 = await _han(db, g1)
    await _kaeru(db, uid, g2)
    s1, s2 = await _steps(db, g1), await _steps(db, g2)
    await _uwagaki(db, uid, s2[30]["id"])
    await insert(db, "M_BOP_STEP_KYOTEN", {"bop_shiyou_kasho_id": uid, "koutei_group_step_id": s1[30]["id"],
                                           "jisshi_kyoten_id": await _kyoten(db, "JP1")}, "admin", "TEST")   # 前の不具合の形
    mi = await kousei.tsukekae_mitooshi(db, uid, g2)
    assert mi["utsusenai"] == [{"step_no": 30, "koutei_mei": "メッキ・膜厚選別", "riyuu": hoshu.RIYUU_KASANARI, "kensuu": 1}]
    r = await hoshu.hoshu_hozon(db, "admin", KASHO, {"hyoujun_lt": "3"}, uid)
    assert r["tsukekae"] == {"utsushita": 0, "nokori": mi["utsusenai"]}


async def _koritsu_tsukuru(db):
    """前の不具合で残った孤立を作る：SEMI-2040 版3 の使用箇所（G-SM 版1）に、30 メッキへの拠点の上書きとリワーク（自分へ戻る）を
    足してから、メッキを外した G-SM 版2（承認済）を、割当を移さずに指させる。
    保存し直すと 10 成形・20 前処理の分（割当 4）は移り、30 メッキの分（割当 7・拠点 1・リワーク 1）は移せない。"""
    g1, b, uid = await _sm(db)
    s1 = await _steps(db, g1)
    await _uwagaki(db, uid, s1[30]["id"])
    await _rework(db, b, uid, s1[30]["id"])
    g2 = await _han(db, g1)
    await kousei.sakujo(db, "admin", "M_KOUTEI_GROUP_STEP", (await _steps(db, g2))[30]["id"])
    await hoshu.han_shounin(db, "admin", "M_KOUTEI_GROUP", g2)
    await update(db, KASHO, uid, {"koutei_group_id": g2}, "admin", "TEST")        # 前の不具合の形（割当を移さない）
    return g1, g2, b, uid


async def test_koritsu_hozon_shinaoshi_to_hazusu(db):
    """孤立：見直す点は「保存し直すと移るもの」と「移せないもの」を分けて出す。保存し直すと移せるものだけ移り、残った件数が
    結果に出る。移せないものは koritsu_hazusu で外せ（割当・拠点は論理削除、進み方は入る工程を空に）、外すと承認できる。"""
    g1, g2, b, uid = await _koritsu_tsukuru(db)
    bk = await kousei.bop_kousei(db, b["seihin_bop_id"])
    u = bk["shiyou_kasho"][0]
    assert (u["koritsu"], u["koritsu_utsuseru"], u["koritsu_nokori"]) == (13, 4, 9)
    kak = [x for x in bk["kakunin"] if "今の版に無い工程" in x]
    assert len(kak) == 2 and "4 件（「直す」で保存し直すと同じ工程へ移ります）" in kak[0] and "9 件は移せません" in kak[1]
    with pytest.raises(GyoumuError) as e:
        await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", b["seihin_bop_id"])
    assert e.value.code == "HOSHU_HAN_KORITSU" and "移るもの 4 件" in e.value.message and "移せないもの 9 件" in e.value.message
    # 同じ工程グループのまま保存し直す：移せるものは移し、残りの件数を返す
    r = await hoshu.hoshu_hozon(db, "admin", KASHO, {"hyoujun_lt": "3"}, uid)
    assert r["tsukekae"]["utsushita"] == 4
    assert r["tsukekae"]["nokori"] == [{"step_no": 30, "koutei_mei": "メッキ・膜厚選別", "riyuu": hoshu.RIYUU_NASHI, "kensuu": 9}]
    u = (await kousei.bop_kousei(db, b["seihin_bop_id"]))["shiyou_kasho"][0]
    assert (u["koritsu"], u["koritsu_utsuseru"], u["koritsu_nokori"]) == (9, 0, 9)
    # 外す前の明細（品目・工程・理由）
    m = await kousei.koritsu_meisai(db, uid)
    assert [x["shurui"] for x in m] == ["品目の割当"] * 7 + ["実施拠点の上書き", "進み方の入る工程"]
    assert {x["step_no"] for x in m} == {30} and any("PL-MAT-11" in x["naiyou"] for x in m)
    assert m[-1]["naiyou"] == "10 成形・メッキ から（リワーク）" and m[-2]["naiyou"].startswith("拠点 JP2")
    seni_id = m[-1]["id"]
    # 承認済の版では外せない
    v2 = next(x for x in await kousei.kousei_ichiran(db) if x["itm_cd"] == "SEMI-2040" and x["han"] == 2)
    with pytest.raises(GyoumuError) as e:
        await kousei.koritsu_hazusu(db, "admin", v2["shiyou_kasho"][0]["bop_shiyou_kasho_id"])
    assert e.value.code == "HOSHU_HAN_KOTEI"
    assert await kousei.koritsu_hazusu(db, "admin", uid) == {"wariate": 7, "kyoten": 1, "seni": 1}
    assert await hoshu.koritsu(db, b["seihin_bop_id"]) == [] and await kousei.koritsu_meisai(db, uid) == []
    s = (await db.query("SELECT seni_saki_koutei_group_step_id AS sid, sakujo_flg, koushin_shori FROM M_BOP_SENI "
                        "WHERE bop_seni_id = $1", [seni_id]))[0]
    assert (s["sid"], s["sakujo_flg"], s["koushin_shori"]) == (None, 0, "KOUSEI.KORITSU_HAZUSU")   # 進み方は残す
    w = await db.query("SELECT DISTINCT koushin_shori FROM M_BOP_HINMOKU_WARIATE WHERE bop_shiyou_kasho_id = $1 "
                       "AND sakujo_flg = 1", [uid])
    assert [x["koushin_shori"] for x in w] == ["KOUSEI.KORITSU_HAZUSU"]
    bk = await kousei.bop_kousei(db, b["seihin_bop_id"])
    assert not [x for x in bk["kakunin"] if "今の版に無い工程" in x]
    await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", b["seihin_bop_id"])


def _koutei(no, ins, outs, nagare=None):
    """部材表の計算用の工程（buzai_hyou が見る列だけ）。ins＝[(品目 ID, 単位, 構成数量, 主材か, 換算)]、
    outs＝[(品目 ID, 単位, 比率, 歩留, 換算)]。換算＝[(単位, 係数)]。"""
    def w(h, tani, kbn, q, shu, r, y, kan):
        return {"hinmoku_id": h, "itm_cd": f"I{h}", "sub1": "", "hinmoku_mei": "", "hinmoku_kbn": "MID", "kijun_tani": tani,
                "tounyuu_sanshutsu_kbn": kbn, "kousei_suuryou": q, "shuzai": shu, "sanshutsu_hiritsu": r, "hyoujun_budomari": y,
                "tani_kansan": [{"tani": t, "kansan_keisuu": D(k)} for t, k in kan]}
    return {"koutei_group_step_id": no, "step_no": no, "koutei_mei": f"K{no}", "nagare_jun": no,
            "tounyuu": [w(h, t, "IN", D(q), shu, None, None, kan) for h, t, q, shu, kan in ins],
            "sanshutsu": [w(h, t, "OUT", None, False, D(r), D(y), kan) for h, t, r, y, kan in outs],
            "nagare_hinmoku_ids": nagare}


def _atari(steps, seihin=99):
    bop = {"hinmoku_id": seihin, "shiyou_kasho": [{"bop_shiyou_kasho_id": 1, "shiyou_jun": 10, "nagare_jun": 0, "steps": steps}]}
    return {x["hinmoku_id"]: x["seihin_atari"] for x in kousei.buzai_hyou(bop) if x["shurui"] == "BUZAI"}


async def test_buzai_seihin_atari(db):
    """部材表の製品1あたり：後へ流れる産出（後の工程の主材・製品の品目）の比率の合計を使う（DESIGN_NOTES 250）。"""
    rows = await kousei.kousei_ichiran(db)
    # SEMI-2040 版2：メッキの産出 A 0.6・B 0.35（歩留 0.95）はどちらも後へ流れる → 0.005 ÷ (0.95 × 0.95) = 0.005540
    semi = next(b for b in rows if b["itm_cd"] == "SEMI-2040" and b["han"] == 2)
    a = {x["itm_cd"]: x["seihin_atari"] for x in kousei.buzai_hyou(semi) if x["shurui"] == "BUZAI"}
    assert a == {"PL-MAT-11": D("0.00554"), "PL-MAT-14": D("0.002216"), "PL-MAT-20": D("0.001108"), "PL-MAT-31": D("0.01108")}
    # FG-7310-A 版3：後へ流れるのは A だけ → 0.005 ÷ (0.6 × 0.95) = 0.008772（前と同じ）
    fg = next(b for b in rows if b["itm_cd"] == "FG-7310-A" and b["han"] == 3)
    assert {x["itm_cd"]: x["seihin_atari"] for x in kousei.buzai_hyou(fg) if x["shurui"] == "BUZAI"}["PL-MAT-11"] == D("0.008772")
    # 先頭でない産出が流れる：選別で 1（0.3）・2（0.6）、次の工程の主材は 2 → 部材 0.5 ÷ 0.6
    sen = _koutei(1, [(10, "個", 1, True, []), (50, "g", "0.5", False, [])], [(1, "個", "0.3", 1, []), (2, "個", "0.6", 1, [])])
    tsugi = _koutei(2, [(2, "個", 1, True, [])], [(99, "個", 1, 1, [])])
    assert _atari([sen, tsugi])[50] == D("0.833333")
    # 後へ流れる産出が無い（製品にも次の主材にもならない）→ 求めない
    assert _atari([_koutei(1, [(10, "個", 1, True, []), (50, "g", 1, False, [])], [(1, "個", "0.5", 1, [])])])[50] is None
    # 主材の登録が無く単位が変わる（前の工程から kg で来て、個で出る）：換算が無いので求めない
    mae = _koutei(1, [(10, "kg", 1, True, [])], [(11, "kg", 1, 1, [])])
    kawaru = _koutei(2, [(50, "g", 2, False, [])], [(99, "個", 1, 1, [])], nagare=[11])
    assert _atari([mae, kawaru])[50] is None
    # 単位が変わらなければ 1 のまま
    onaji = _koutei(2, [(50, "g", 2, False, [])], [(99, "kg", "0.5", 1, [])], nagare=[11])
    assert _atari([mae, onaji])[50] == D(4)
    # 主材があり単位が変わる：産出の換算（1 kg ＝ 4 個）を使う
    henka = _koutei(1, [(10, "kg", 1, True, []), (50, "g", 2, False, [])], [(99, "個", 1, 1, [("kg", 4)])])
    assert _atari([henka])[50] == D("0.5")


async def test_ronri_sakujo_to_nai_gyou(db):
    """承認の確認・開く先は削除済みの行を見ない（MASTER_NASHI／開く先なし）。同じ工程グループを2回使うと版の差に出る。"""
    g1, b, uid = await _sm(db)
    g = await _han(db, g1)
    st = (await _steps(db, g))[10]["id"]
    await kousei.sakujo(db, "admin", "M_KOUTEI_GROUP", g)
    for rid in (g, 999999):
        with pytest.raises(GyoumuError) as e:
            await kousei.shounin_mitooshi(db, "M_KOUTEI_GROUP", rid)
        assert e.value.code == "MASTER_NASHI"
    assert await kousei.hiraku_saki(db, "M_KOUTEI_GROUP", g) == {"bop": None, "group": None}
    assert await kousei.hiraku_saki(db, "M_KOUTEI_GROUP_STEP", st) == {"bop": None, "group": None}
    w = (await db.query("SELECT bop_hinmoku_wariate_id AS id FROM M_BOP_HINMOKU_WARIATE WHERE bop_shiyou_kasho_id = $1 "
                        "AND sakujo_flg = 0 LIMIT 1", [uid]))[0]["id"]
    assert (await kousei.hiraku_saki(db, "M_BOP_HINMOKU_WARIATE", w))["bop"] == b["seihin_bop_id"]
    await kousei.sakujo(db, "admin", "M_SEIHIN_BOP", b["seihin_bop_id"])
    assert await kousei.hiraku_saki(db, "M_BOP_HINMOKU_WARIATE", w) == {"bop": None, "group": None}
    assert await kousei.hiraku_saki(db, "M_BOP_SHIYOU_KASHO", uid) == {"bop": None, "group": None}
    assert await kousei.hiraku_saki(db, "M_SEIHIN_BOP", b["seihin_bop_id"]) == {"bop": None, "group": None}


async def test_shounin_mitooshi_onaji_group_2kai(db):
    """同じ工程グループを2回使うと、版の差に「2回目」として出る（コードだけで畳まない）。"""
    g1, b, uid = await _sm(db)
    kyoten = await _kyoten(db, "JP1")
    await kousei.shiyou_kasho_tsuika(db, "admin", {"seihin_bop_id": b["seihin_bop_id"], "shiyou_jun": 20, "koutei_group_id": g1,
                                                  "kitei_jisshi_kyoten_id": kyoten})
    m = await kousei.shounin_mitooshi(db, "M_SEIHIN_BOP", b["seihin_bop_id"])
    assert any(x.startswith("足す：工程グループ G-SM（2回目）") for x in m["sa"]), m["sa"]
    assert any(x.startswith("足す：進み方 G-SM → G-SM（2回目）") for x in m["sa"]), m["sa"]
