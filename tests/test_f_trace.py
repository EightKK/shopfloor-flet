"""(f) 前方・後方トレースが法人をまたいでたどれる。ノードの詳細、影響ロットの一括保留。"""
from genpin.services import trace
from conftest import assert_balances, lot


async def test_koukou_houjin_oudan(db):
    """日本で受け入れた製品 FG-7310-A から、タイの組立・受入を経て日本の成形ロットと部材まで戻れる。"""
    r = await trace.koukou_trace(db, "JP1-0004821780")
    nodes = {n["genpinhyo_no"]: n for n in r["nodes"]}
    assert r["houjin_cds"] == ["A", "B"]
    for no in ("TH1-0007100003", "TH1-0007100002", "TH1-0007100000", "TH1-0007100001", "JP1-0004821777",
               "JP1-0004821770", "JP1-0004790300", "JP1-0004790350", "JP1-0004790450", "JP1-0004790250"):
        assert no in nodes, no
    assert nodes["JP1-0004821770"]["depth"] >= 5
    kinds = sorted(e["hen_kbn"] for e in r["edges"] if e["hen_kbn"] != "HENKAN")
    assert kinds == ["INTERCO", "INTERCO"]
    assert nodes["TH1-0007100003"]["houjin_cd"] == "B" and nodes["JP1-0004821780"]["houjin_cd"] == "A"


async def test_zenpou_houjin_oudan(db):
    r = await trace.zenpou_trace(db, "JP1-0004790300")      # 履歴で使っためっき材
    got = {n["genpinhyo_no"] for n in r["nodes"]}
    assert {"JP1-0004821777", "TH1-0007100000", "TH1-0007100003", "JP1-0004821780"} <= got
    assert r["houjin_cds"] == ["A", "B"]
    assert any(s["aite_houjin_cd"] == "B" for s in r["shukka"]) and any(s["aite_houjin_cd"] == "A" for s in r["shukka"])


async def test_node_shousai(db):
    d = await trace.node_shousai(db, "JP1-0004821777")
    assert d["kensa_kekka"][0]["hantei_kbn"] == "PASS" and len(d["kensa_kekka"][0]["meisai"]) == 2
    assert d["seisei_henkan"][0]["henkan_shubetsu_kbn"] == "SORT" and d["seisei_henkan"][0]["rank_cd"] == "A"
    procs = [j["koutei_mei"] for j in d["koutei_jisseki"]]
    assert procs == ["外観検査", "梱包", "リード加工"]
    d2 = await trace.node_shousai(db, "TH1-0007100002")
    asm = d2["koutei_jisseki"][0]
    assert asm["koutei_mei"] == "組立" and asm["sagyousha"] == ["Somchai"] and asm["souchi"] == ["AS-50-01"]
    assert asm["furyou"] == {"HENKEI": 2} or asm["furyou"] == {"HENKEI": __import__("decimal").Decimal(2)}
    assert [u["ukeharai_kbn"] for u in d2["ukeharai"]] == ["OUTPUT", "INPUT"]


async def test_eikyou_ikkatsu_horyuu(db):
    r = await trace.eikyou_ikkatsu_horyuu(db, "yamada", "JP1-0004790300", horyuu_riyuu_kbn="QUALITY", bikou="めっき材の成分異常")
    assert "TH1-0007100000" in r["horyuu"] and "JP1-0004821780" in r["horyuu"] and "JP1-0004790300" in r["horyuu"]
    assert "JP1-0004821777" in [x["genpinhyo_no"] for x in r["taishougai"]]    # 出荷済は対象外
    l = await lot(db, "TH1-0007100000")
    h = await db.query("SELECT houjin_id FROM T_LOT_HORYUU WHERE lot_id = $1", [l["lot_id"]])
    assert l["horyuu_flg"] == 1 and h[0]["houjin_id"] == l["shoyuu_houjin_id"]
    r2 = await trace.eikyou_ikkatsu_horyuu(db, "yamada", "JP1-0004790300")
    assert r2["horyuu"] == [] and "TH1-0007100000" in r2["sumi"]
    await assert_balances(db)


async def test_koukou_trace_de_shiiresaki_lot_made_tadoreru(db):
    """後方トレースの終点（仕入先から受け入れたロット）で、仕入先と仕入先ロット番号・受入番号まで分かる。"""
    u = (await db.query("""SELECT u.ukeire_no, u.shiiresaki_lot_no, l.genpinhyo_no, t.torihikisaki_cd, o.lot_id AS ko_lot_id
                             FROM T_UKEIRE u JOIN T_LOT l ON l.lot_id = u.lot_id
                             JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = u.torihikisaki_id
                             JOIN T_LOT_HENKAN_NYUURYOKU i ON i.lot_id = u.lot_id AND i.sakujo_flg = 0
                             JOIN T_LOT_HENKAN_SHUTSURYOKU o ON o.lot_henkan_id = i.lot_henkan_id AND o.sakujo_flg = 0
                            WHERE u.ukeiremoto_kbn = 'SUPPLIER' AND u.shiiresaki_lot_no IS NOT NULL AND u.sakujo_flg = 0
                            ORDER BY u.ukeire_id LIMIT 1"""))[0]
    ko = (await db.query("SELECT genpinhyo_no FROM T_LOT WHERE lot_id = $1", [u["ko_lot_id"]]))[0]["genpinhyo_no"]
    tr = await trace.koukou_trace(db, ko)
    n = next(x for x in tr["nodes"] if x["genpinhyo_no"] == u["genpinhyo_no"])
    assert (n["shiiresaki_lot_no"], n["ukeire_no"], n["shiiresaki_cd"]) == (u["shiiresaki_lot_no"], u["ukeire_no"],
                                                                           u["torihikisaki_cd"])
    assert next(x for x in tr["nodes"] if x["genpinhyo_no"] == ko)["ukeire_no"] is None
    d = await trace.node_shousai(db, u["genpinhyo_no"])
    assert d["ukeire"]["shiiresaki_lot_no"] == u["shiiresaki_lot_no"] and d["ukeire"]["torihikisaki_cd"] == u["torihikisaki_cd"]
    assert (await trace.node_shousai(db, ko))["ukeire"] is None
    z = await trace.keifu_zu(db, ko)
    assert next(x for x in z["nodes"] if x["genpinhyo_no"] == u["genpinhyo_no"])["shiiresaki_lot_no"] == u["shiiresaki_lot_no"]
