"""(zg) 完了の取消に残っていた不整合（DESIGN_NOTES 201〜）。

201 完了の取消で無効にするロットを指す記録（普通の保留・検査結果・使用期限の変更履歴・棚卸の明細）を一緒に片付ける。
202 後の作業で一緒に加工する対象に加えたロットの完了は取り消さない。
203 リワークの復帰先の完了を取り消すと、戻り先・復帰先とリワークの不適合（処置決定）を完了の前に戻す。
204 品目の変わる工程が復帰先でも、完了でリワークを終える（産出は受け継がない）。取消で戻る。
205 完了の取消は対象ロットを完了の前の物理状態（在庫など）に戻す。
"""
from datetime import timedelta
from decimal import Decimal as D

import pytest

from genpin.db.base import fixed_clock, utcnow
from genpin.services import hinshitsu as hs, kanri, koutei_jisseki as kj, souko
from genpin.services.errors import GyoumuError
from conftest import assert_balances, lot, step_id

NO = "JP1-0004821802"         # 前処理の開始待ち（500）
NG_NO = "JP1-0004821803"      # 前処理の完了で切り出す不良ロット（4）
A_NO, B_NO, NG2_NO = "JP1-0004821804", "JP1-0004821805", "JP1-0004821806"   # メッキ・膜厚選別の産出
RW_NO = "JP1-0004821779"      # サンプルのリワーク中（前処理を終えて復帰先＝メッキ・膜厚選別の待ち）
S = kj.S_KANRYOU_TORIKESHI


async def _maeshori(db, *, furyou=None) -> int:
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=NO, kyoten_cd="JP1", sagyousha_cd="S1001")
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=496,
                     furyou=furyou or {"DAKON": 3, "IBUTSU": 1})
    return j["koutei_jisseki_id"]


async def _mekki(db) -> int:
    """NO を前処理 → メッキ・膜厚選別（部材4点。A 300・B 170・不良 26）まで進める。メッキの工程実績IDを返す。"""
    await _maeshori(db)
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=NO, kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="PL-300-07")
    jid = j["koutei_jisseki_id"]
    for no in ("JP1-0004790301", "JP1-0004790355", "JP1-0004790356", "JP1-0004790461", "JP1-0004790268"):
        await kj.buzai_scan(db, "takahashi", jid, no)
    r = await kj.kanryou(db, "takahashi", jid, rank_suu={"A": 300, "B": 170}, furyou={"MAKUATSU": 20, "MURA": 6})
    assert [x["genpinhyo_no"] for x in r["lots"]] == [A_NO, B_NO, NG2_NO]
    return jid


async def _zangai(db, nos: list[str]) -> dict:
    """ロットを指して有効なまま残っている記録の件数（表ごと。0 件の表は出さない）。"""
    ids = [r["lot_id"] for r in await db.query("SELECT lot_id FROM T_LOT WHERE genpinhyo_no = ANY($1::text[])",
                                                ["{" + ",".join(nos) + "}"])]
    arr = "{" + ",".join(str(i) for i in ids) + "}"
    sqls = {
        "保留": "SELECT count(*) AS n FROM T_LOT_HORYUU WHERE lot_id = ANY($1::bigint[]) AND kaijo_nichiji IS NULL "
                "AND sakujo_flg = 0",
        "検査結果": "SELECT count(*) AS n FROM T_KENSA_KEKKA WHERE lot_id = ANY($1::bigint[]) AND sakujo_flg = 0",
        "検査明細": "SELECT count(*) AS n FROM T_KENSA_KEKKA_MEISAI m JOIN T_KENSA_KEKKA k ON k.kensa_kekka_id = m.kensa_kekka_id "
                    "WHERE k.lot_id = ANY($1::bigint[]) AND m.sakujo_flg = 0",
        "不適合": "SELECT count(*) AS n FROM T_FUTEKIGOU WHERE lot_id = ANY($1::bigint[]) AND sakujo_flg = 0",
        "期限の変更": "SELECT count(*) AS n FROM T_LOT_KIGEN_RIREKI WHERE lot_id = ANY($1::bigint[]) AND sakujo_flg = 0",
        "棚卸": "SELECT count(*) AS n FROM T_TANAOROSHI_MEISAI WHERE lot_id = ANY($1::bigint[]) AND sakujo_flg = 0",
        "引当": "SELECT count(*) AS n FROM T_JUCHU_HIKIATE WHERE lot_id = ANY($1::bigint[]) AND joutai_kbn = 'HIKIATE' "
                "AND sakujo_flg = 0",
        "充当": "SELECT count(*) AS n FROM T_SEIZOU_SHIJI_JUUTOU WHERE lot_id = ANY($1::bigint[]) AND sakujo_flg = 0",
        "作業中": "SELECT count(*) AS n FROM T_KOUTEI_JISSEKI_LOT x JOIN T_KOUTEI_JISSEKI j ON j.koutei_jisseki_id = x.koutei_jisseki_id "
                  "WHERE x.lot_id = ANY($1::bigint[]) AND x.sakujo_flg = 0 AND j.joutai_kbn IN ('STARTED','PAUSED')",
    }
    out = {}
    for k, sql in sqls.items():
        n = int((await db.query(sql, [arr]))[0]["n"])
        if n:
            out[k] = n
    return out


# ---------------------------------------------------------------------------
# 201 無効にするロットを指す記録を片付ける
# ---------------------------------------------------------------------------
async def test_futsuu_horyuu_to_kigen(db):
    """不適合の無い普通の保留と使用期限の変更がある不良ロットの完了を取り消すと、保留は解除・期限の変更履歴は論理削除。"""
    jid = await _maeshori(db)
    await kj.horyuu(db, "yamada", NG_NO, "INVEST", "原因の調査")
    await hs.kigen_henkou(db, "yamada", NG_NO, "2027-12-31", "再検査で延長")
    assert await _zangai(db, [NG_NO]) == {"保留": 1, "期限の変更": 1}
    r = await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert r["mukou_lots"] == [NG_NO]
    assert await _zangai(db, [NG_NO]) == {}
    h = await db.query("SELECT h.kaijo_nichiji, h.kaijosha, h.koushin_shori FROM T_LOT_HORYUU h JOIN T_LOT l ON l.lot_id = h.lot_id "
                       "WHERE l.genpinhyo_no = $1", [NG_NO])
    assert [(x["kaijosha"], x["koushin_shori"]) for x in h] == [("suzuki", S)] and h[0]["kaijo_nichiji"]
    k = await db.query("SELECT r.sakujo_flg, r.koushin_shori FROM T_LOT_KIGEN_RIREKI r JOIN T_LOT l ON l.lot_id = r.lot_id "
                       "WHERE l.genpinhyo_no = $1", [NG_NO])
    assert [(x["sakujo_flg"], x["koushin_shori"]) for x in k] == [(1, S)]
    assert NG_NO not in {x["genpinhyo_no"] for x in await hs.youshochi_ichiran(db)}
    t = await lot(db, NO)
    assert (t["koutei_joutai_kbn"], t["genzai_suuryou"], t["horyuu_flg"]) == ("WAIT", D(500), 0)
    await assert_balances(db)


async def test_kensa_horyuu_tanaoroshi(db):
    """選別で作ったロットに検査結果（合格・不合格と不適合の起票）・普通の保留・棚卸の明細があっても、完了を取り消すと
    どれも片付き、要処置・保留・検査の一覧や長い保留のアラートに出ず、棚卸は確定できる。"""
    jid = await _mekki(db)
    meisai_ok = [{"koumoku_no": 1, "hantei_kbn": "OK"}, {"koumoku_no": 2, "sokuteichi": "4.2"}]
    meisai_ng = [{"koumoku_no": 1, "hantei_kbn": "OK"}, {"koumoku_no": 2, "sokuteichi": "5.5"}]
    ok = await hs.kensa_touroku(db, "yamada", A_NO, "GAIKAN", nukitori_suu=5, meisai=meisai_ok)
    ng = await hs.kensa_touroku(db, "yamada", A_NO, "GAIKAN", nukitori_suu=5, meisai=meisai_ng)
    assert ng["futekigou_no"]
    await kj.horyuu(db, "yamada", B_NO, "CUSTOMER", "客先の確認待ち")
    t = await souko.tanaoroshi_kaishi(db, "nakamura", "JP1")
    meisai = {m["genpinhyo_no"]: m for m in t["meisai"]}
    assert {A_NO, B_NO, NG2_NO} <= set(meisai)
    await souko.jitsudana_nyuuryoku(db, "nakamura", t["tanaoroshi_no"], B_NO, D(170))
    assert await _zangai(db, [A_NO, B_NO, NG2_NO]) == {"保留": 2, "検査結果": 2, "検査明細": 4, "不適合": 1, "棚卸": 3}

    r = await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert sorted(r["mukou_lots"]) == [A_NO, B_NO, NG2_NO]
    assert await _zangai(db, [A_NO, B_NO, NG2_NO]) == {}
    k = await db.query("SELECT kensa_kekka_no, sakujo_flg, koushin_shori FROM T_KENSA_KEKKA WHERE kensa_kekka_no = ANY($1::text[]) "
                       "ORDER BY kensa_kekka_no", ["{" + ok["kensa_kekka_no"] + "," + ng["kensa_kekka_no"] + "}"])
    assert [(x["sakujo_flg"], x["koushin_shori"]) for x in k] == [(1, S), (1, S)]
    # 一覧・アラートに消えたロットが出ない
    nos = {A_NO, B_NO, NG2_NO}
    assert not nos & {x["genpinhyo_no"] for x in await hs.youshochi_ichiran(db)}
    assert not nos & {x["genpinhyo_no"] for x in await hs.kensa_kouho(db, "JP1", limit=500)}
    with fixed_clock(utcnow() + timedelta(days=30)):   # 長い保留（3日超）に当たる時刻で見る
        alerts = await kanri.alert_hantei(db, "A")
    assert any(a["taishou_kbn"] == "LONG_HOLD" for a in alerts)
    assert not any(n in item for a in alerts for item in a["items"] for n in nos)
    # 棚卸は消えたロットの行を除いて確定できる
    s = await souko.tanaoroshi_shousai(db, t["tanaoroshi_no"])
    assert not nos & {m["genpinhyo_no"] for m in s["meisai"]}
    kk = await souko.tanaoroshi_kakutei(db, "nakamura", t["tanaoroshi_no"])
    assert kk["chousei"] == []
    x = await lot(db, NO)
    assert (x["butsuri_joutai_kbn"], x["koutei_joutai_kbn"], x["genzai_suuryou"]) == ("WIP", "WAIT", D(496))
    await assert_balances(db)


async def test_taishou_tsuika_zumi(db):
    """この完了で作ったロットを、後の作業の一緒に加工する対象にしていたら、取り消さない（KASHU_SHIYOU_ZUMI）。"""
    jid = await _maeshori(db)
    w = await db.query("SELECT j.koutei_jisseki_id FROM T_KOUTEI_JISSEKI j JOIN T_LOT l ON l.lot_id = j.lot_id "
                       "WHERE l.genpinhyo_no = 'JP1-0004821797' AND j.joutai_kbn = 'STARTED'")
    n = await lot(db, NG_NO)
    await db.execute("INSERT INTO T_KOUTEI_JISSEKI_LOT (koutei_jisseki_id, lot_id, yakuwari_kbn, suuryou, tourokusha, "
                     "touroku_shori, koushinsha, koushin_shori) VALUES ($1, $2, 'TARGET', 4, 'test', 'TEST', 'test', 'TEST')",
                     [w[0]["koutei_jisseki_id"], n["lot_id"]])
    with pytest.raises(GyoumuError) as e:
        await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert e.value.code == "KASHU_SHIYOU_ZUMI" and NG_NO in e.value.message


# ---------------------------------------------------------------------------
# 203 リワーク：途中の完了と復帰先の完了の取消
# ---------------------------------------------------------------------------
_KEYS = ("genzai_bop_shiyou_kasho_id", "genzai_koutei_group_step_id", "koutei_joutai_kbn", "butsuri_joutai_kbn",
         "hinshitsu_joutai_kbn", "modorisaki_koutei_group_step_id", "fukkisaki_koutei_group_step_id", "horyuu_flg",
         "genzai_suuryou", "shozai_hokan_basho_id")


async def _joutai(db, no) -> dict:
    x = await lot(db, no)
    f = await db.query("SELECT f.futekigou_no, f.shochi_kbn, f.joutai_kbn FROM T_FUTEKIGOU f JOIN T_LOT l ON l.lot_id = f.lot_id "
                       "WHERE l.genpinhyo_no = $1 AND f.sakujo_flg = 0 ORDER BY f.futekigou_id", [no])
    h = await db.query("SELECT h.lot_horyuu_id FROM T_LOT_HORYUU h JOIN T_LOT l ON l.lot_id = h.lot_id "
                       "WHERE l.genpinhyo_no = $1 AND h.kaijo_nichiji IS NULL AND h.sakujo_flg = 0", [no])
    return {**{k: x[k] for k in _KEYS}, "futekigou": [tuple(r.values()) for r in f], "horyuu": len(h)}


async def _kanryou(db, no, ryouhin, furyou=None) -> int:
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1001")
    await kj.kanryou(db, "takahashi", j["koutei_jisseki_id"], ryouhin_suu=ryouhin, furyou=furyou or {})
    return j["koutei_jisseki_id"]


async def test_rework_tochuu_torikeshi(db):
    """リワークの途中（戻り先の前処理）の完了を取り消すと、ロットは前処理の待ちに戻り、戻り先・復帰先・不適合はそのまま。
    もう一度完了すると復帰先（メッキ・膜厚選別）へ戻る。"""
    ato = await _joutai(db, RW_NO)
    assert ato["fukkisaki_koutei_group_step_id"] == await step_id(db, "G-SM", 30)
    assert ato["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 30)
    j = await db.query("SELECT j.koutei_jisseki_id FROM T_KOUTEI_JISSEKI j JOIN T_LOT l ON l.lot_id = j.lot_id "
                       "WHERE l.genpinhyo_no = $1 AND j.joutai_kbn = 'DONE' ORDER BY j.koutei_jisseki_id DESC LIMIT 1", [RW_NO])
    await kj.kanryou_torikeshi(db, "suzuki", j[0]["koutei_jisseki_id"])
    mae = await _joutai(db, RW_NO)
    assert mae == {**ato, "genzai_koutei_group_step_id": await step_id(db, "G-SM", 20)}
    assert mae["modorisaki_koutei_group_step_id"] == await step_id(db, "G-SM", 20)
    assert [x[1:] for x in mae["futekigou"]] == [("REWORK", "DECIDED")]
    l = await kj.sagyou_list(db, "JP1")
    row = next(r for r in l["chakushu_dekiru"] if r["genpinhyo_no"] == RW_NO)
    assert row["joutai"] == "リワーク"
    await _kanryou(db, RW_NO, D(120))
    assert await _joutai(db, RW_NO) == ato
    await assert_balances(db)


async def test_rework_fukkisaki_torikeshi(db):
    """復帰先の完了を取り消すと、戻り先・復帰先とリワークの不適合（処置決定）が完了の前に戻り、要処置の一覧に「リワーク中」で
    戻る。もう一度完了すると、リワークは終わり不適合は完了になる。"""
    await _maeshori(db)
    await hs.shochi_kettei(db, "yamada", NG_NO, "REWORK")
    mae = await _joutai(db, NG_NO)
    assert mae["fukkisaki_koutei_group_step_id"] == mae["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 20)
    assert [x[1:] for x in mae["futekigou"]] == [("REWORK", "DECIDED")]
    jid = await _kanryou(db, NG_NO, D(3), {"DAKON": 1})       # 復帰先の完了（不良1を切り出す）
    ato = await _joutai(db, NG_NO)
    assert (ato["fukkisaki_koutei_group_step_id"], ato["modorisaki_koutei_group_step_id"]) == (None, None)
    assert [x[1:] for x in ato["futekigou"]] == [("REWORK", "CLOSED")]
    ng = await db.query("SELECT l.modorisaki_koutei_group_step_id AS m, l.fukkisaki_koutei_group_step_id AS f FROM T_LOT_HENKAN h "
                        "JOIN T_LOT_HENKAN_SHUTSURYOKU o ON o.lot_henkan_id = h.lot_henkan_id JOIN T_LOT l ON l.lot_id = o.lot_id "
                        "WHERE h.koutei_jisseki_id = $1 AND o.shutsuryoku_kbn = 'NG'", [jid])
    assert [(x["m"], x["f"]) for x in ng] == [(None, None)]     # 切り出した不良はリワークを受け継がない（204）
    r = await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert len(r["mukou_lots"]) == 1
    assert await _joutai(db, NG_NO) == mae
    f = await db.query("SELECT f.koushin_shori FROM T_FUTEKIGOU f JOIN T_LOT l ON l.lot_id = f.lot_id WHERE l.genpinhyo_no = $1",
                       [NG_NO])
    assert [x["koushin_shori"] for x in f] == [S]
    y = next(x for x in await hs.youshochi_ichiran(db) if x["genpinhyo_no"] == NG_NO)
    assert (y["futekigou"]["shochi_kbn"], y["futekigou"]["joutai_kbn"]) == ("REWORK", "DECIDED")
    assert await _zangai(db, r["mukou_lots"]) == {}
    # もう一度完了すると、リワークが終わる
    await _kanryou(db, NG_NO, D(4))
    x = await _joutai(db, NG_NO)
    assert (x["fukkisaki_koutei_group_step_id"], x["modorisaki_koutei_group_step_id"]) == (None, None)
    assert x["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 30)
    assert [f[1:] for f in x["futekigou"]] == [("REWORK", "CLOSED")]
    assert NG_NO not in {x["genpinhyo_no"] for x in await hs.youshochi_ichiran(db)}
    await assert_balances(db)


async def test_rework_bunkatsu_fukkisaki_torikeshi(db):
    """リワーク中のロットを分けたロット（不適合を持たない）の復帰先の完了を取り消しても、戻り先・復帰先が戻る。"""
    from genpin.services import lot_henkan
    await _maeshori(db)
    await hs.shochi_kettei(db, "yamada", NG_NO, "REWORK")
    b = await lot_henkan.bunkatsu(db, "nakamura", NG_NO, [2], "JP1", henkan_riyuu_kbn="REWORK")
    bn = b["shin_lots"][0]["genpinhyo_no"]
    mae = await _joutai(db, bn)
    assert mae["fukkisaki_koutei_group_step_id"] and mae["futekigou"] == []
    jid = await _kanryou(db, bn, D(2))
    assert (await lot(db, bn))["fukkisaki_koutei_group_step_id"] is None
    await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert await _joutai(db, bn) == mae
    assert [x[1:] for x in (await _joutai(db, NG_NO))["futekigou"]] == [("REWORK", "DECIDED")]   # 元のロットの不適合は触らない
    await assert_balances(db)


# ---------------------------------------------------------------------------
# 204 品目の変わる工程が復帰先のリワーク
# ---------------------------------------------------------------------------
async def _mekki_kaishi(db, no) -> int:
    j = await kj.kaishi(db, "takahashi", genpinhyo_no=no, kyoten_cd="JP1", sagyousha_cd="S1001", souchi_cd="PL-300-07")
    jid = j["koutei_jisseki_id"]
    for b in ("JP1-0004790301", "JP1-0004790355", "JP1-0004790461", "JP1-0004790268", "JP1-0004790356"):
        if (await kj.buzai_scan(db, "takahashi", jid, b))["nokori_tensuu"] == 0:
            break
    return jid


async def test_rework_fukkisaki_henka(db):
    """復帰先が選別（品目が変わる）でも、完了でリワークの不適合は完了になり、産出はリワークを受け継がない。
    取り消すと対象ロットは戻り先・復帰先と処置決定の不適合ごと復帰先の待ちに戻り、もう一度完了すると閉じる。"""
    mae = await _joutai(db, RW_NO)
    assert mae["fukkisaki_koutei_group_step_id"] == mae["genzai_koutei_group_step_id"] == await step_id(db, "G-SM", 30)
    assert [x[1:] for x in mae["futekigou"]] == [("REWORK", "DECIDED")]
    jid = await _mekki_kaishi(db, RW_NO)
    r = await kj.kanryou(db, "takahashi", jid, rank_suu={"A": 70, "B": 45}, furyou={"MURA": 5})
    for x in r["lots"]:
        n = await lot(db, x["genpinhyo_no"])
        assert (n["modorisaki_koutei_group_step_id"], n["fukkisaki_koutei_group_step_id"]) == (None, None)
    ato = await _joutai(db, RW_NO)
    assert (ato["butsuri_joutai_kbn"], ato["modorisaki_koutei_group_step_id"], ato["fukkisaki_koutei_group_step_id"]) \
        == ("CONSUMED", None, None)
    assert [x[1:] for x in ato["futekigou"]] == [("REWORK", "CLOSED")]
    # 取消：リワークの位置づけと不適合が戻る
    await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert await _joutai(db, RW_NO) == mae
    y = next(x for x in await hs.youshochi_ichiran(db) if x["genpinhyo_no"] == RW_NO)
    assert (y["futekigou"]["shochi_kbn"], y["futekigou"]["joutai_kbn"]) == ("REWORK", "DECIDED")
    # もう一度完了すると閉じ、要処置の一覧に残らない
    jid = await _mekki_kaishi(db, RW_NO)
    await kj.kanryou(db, "takahashi", jid, rank_suu={"A": 70, "B": 50})
    assert [x[1:] for x in (await _joutai(db, RW_NO))["futekigou"]] == [("REWORK", "CLOSED")]
    assert not any(x["futekigou"] and x["futekigou"]["futekigou_no"] == mae["futekigou"][0][0]
                   for x in await hs.youshochi_ichiran(db))
    await assert_balances(db)


# ---------------------------------------------------------------------------
# 205 完了の取消は対象ロットを完了の前の物理状態に戻す
# ---------------------------------------------------------------------------
async def _uchiwake(db, no) -> dict:
    from genpin.services import seizou_shiji
    s = await db.query("SELECT s.seizou_shiji_no FROM T_SEIZOU_SHIJI s JOIN T_LOT l ON l.seizou_shiji_id = s.seizou_shiji_id "
                       "WHERE l.genpinhyo_no = $1", [no])
    d = await seizou_shiji.shousai(db, s[0]["seizou_shiji_no"])
    return {k: v["lot_suu"] for k, v in d["uchiwake"].items()} | {"mikanryou": d["mikanryou_lot_suu"]}


async def _zaiko(db) -> list:
    from genpin.services import zaiko
    return [(x["itm_cd"], x["sub1"], x["butsuri_joutai_kbn"], x["suuryou"])
            for x in await zaiko.zaiko_shoukai(db, kyoten_cd="JP1")]


@pytest.mark.parametrize("henka", [False, True])
async def test_torikeshi_zaiko_no_mama(db, henka):
    """在庫（STOCK）のまま着手したロットの完了を取り消すと、在庫に戻る（品目が変わらない工程・選別のどちらも）。
    在庫照会・製造指示の内訳も完了の前と同じになる。"""
    if henka:
        await _maeshori(db)
    await db.execute("UPDATE T_LOT SET butsuri_joutai_kbn = 'STOCK' WHERE genpinhyo_no = $1", [NO])
    mae = await _joutai(db, NO)
    uchi = await _uchiwake(db, NO)
    zaiko = await _zaiko(db)
    if henka:
        jid = await _mekki_kaishi(db, NO)
        await kj.kanryou(db, "takahashi", jid, rank_suu={"A": 300, "B": 170}, furyou={"MURA": 26})
    else:
        jid = (await kj.kaishi(db, "takahashi", genpinhyo_no=NO, kyoten_cd="JP1", sagyousha_cd="S1001"))["koutei_jisseki_id"]
        await kj.kanryou(db, "takahashi", jid, ryouhin_suu=496, furyou={"DAKON": 4})
    await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert mae["butsuri_joutai_kbn"] == "STOCK"
    assert await _joutai(db, NO) == mae
    assert await _uchiwake(db, NO) == uchi
    assert await _zaiko(db) == zaiko
    await assert_balances(db)


async def test_ikou_mae_no_kanryou(db):
    """既存の DB に列を足す（migrate.UPGRADES）。足す前の完了（値なし）の取消は、今までどおり仕掛中で戻す。"""
    from genpin.db.migrate import upgrade
    jid = (await kj.kaishi(db, "takahashi", genpinhyo_no=NO, kyoten_cd="JP1", sagyousha_cd="S1001"))["koutei_jisseki_id"]
    await db.exec_script("ALTER TABLE T_KOUTEI_JISSEKI_LOT DROP COLUMN MAE_BUTSURI_JOUTAI_KBN;\n"
                         "ALTER TABLE T_KOUTEI_JISSEKI DROP COLUMN MAE_MODORISAKI_KOUTEI_GROUP_STEP_ID;")
    await db.execute("UPDATE T_LOT SET butsuri_joutai_kbn = 'STOCK' WHERE genpinhyo_no = $1", [NO])
    done = await upgrade(db)
    assert {"t_koutei_jisseki_lot.mae_butsuri_joutai_kbn", "t_koutei_jisseki.mae_modorisaki_koutei_group_step_id"} <= set(done)
    with pytest.raises(Exception):   # 区分の CHECK も足している
        await db.execute("UPDATE T_KOUTEI_JISSEKI_LOT SET mae_butsuri_joutai_kbn = 'XXX' WHERE koutei_jisseki_id = $1", [jid])
    await db.execute("UPDATE T_KOUTEI_JISSEKI_LOT SET mae_butsuri_joutai_kbn = NULL WHERE koutei_jisseki_id = $1", [jid])
    await kj.kanryou(db, "takahashi", jid, ryouhin_suu=500)
    await db.execute("UPDATE T_KOUTEI_JISSEKI_LOT SET mae_butsuri_joutai_kbn = NULL WHERE koutei_jisseki_id = $1", [jid])
    await kj.kanryou_torikeshi(db, "suzuki", jid)
    assert (await lot(db, NO))["butsuri_joutai_kbn"] == "WIP"
    await assert_balances(db)
