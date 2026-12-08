"""(zo) ロットの状態の組み合わせと遷移の一元化（DESIGN_NOTES 227）：検証関数、入口（lot_koushin・lot_touroku）が止めること、
入口の外で T_LOT を書いていないこと、DB の CHECK 制約、定義（コード・DATA_MODEL.md・CHECK）の一致、移行、点検。"""
import itertools
import re
from decimal import Decimal as D

import pytest

from genpin.db import migrate
from genpin.db.base import DatabaseError
from genpin.schema.codes import CODES
from genpin.services import _lot_joutai as LJ, kanri
from genpin.services._lot_joutai import JOUKEN, SENI, gyou_kenshou, kenshou, lot_koushin
from genpin.services.errors import GyoumuError
from conftest import ROOT, assert_balances, lot

SHUKKA_ZUMI = "JP1-0004790960"   # サンプルの出荷済（工程の外）
ZAIKO = "JP1-0004790250"         # サンプルの在庫（工程の外）
SHIKAKE = "JP1-0004790901"       # サンプルの仕掛中（待ち）


def _gyou(**kw):
    """検証用のロットの行（工程の外の在庫）に kw を重ねる。"""
    r = {"lot_id": 1, "genpinhyo_no": "X-1", "genzai_suuryou": D(10), "butsuri_joutai_kbn": "STOCK",
         "hinshitsu_joutai_kbn": "PASS", "horyuu_flg": 0, "seihin_bop_id": None, "genzai_bop_shiyou_kasho_id": None,
         "genzai_koutei_group_step_id": None, "koutei_joutai_kbn": None, "modorisaki_koutei_group_step_id": None,
         "fukkisaki_koutei_group_step_id": None, "sakujo_flg": 0}
    r.update(kw)
    return r


def _koutei(**kw):
    """工程の中のロット（仕掛中・待ち）。"""
    return _gyou(**{"butsuri_joutai_kbn": "WIP", "seihin_bop_id": 1, "genzai_bop_shiyou_kasho_id": 2,
                    "genzai_koutei_group_step_id": 3, "koutei_joutai_kbn": "WAIT", **kw})


# ---------------------------------------------------------------------------
# 検証関数（単体）
# ---------------------------------------------------------------------------
def test_yurusareru_kumiawase():
    """一見おかしいが正しい組み合わせは通す。"""
    assert kenshou(None, _gyou()) == []
    assert kenshou(None, _koutei()) == []
    assert kenshou(None, _gyou(genzai_suuryou=D(0))) == []                                  # 棚卸で0の在庫（56）
    assert kenshou(None, _koutei(butsuri_joutai_kbn="STOCK", koutei_joutai_kbn="RUN")) == []  # 在庫のまま着手（205）
    assert gyou_kenshou(_koutei(butsuri_joutai_kbn="SHIPPED", koutei_joutai_kbn="DONE", genzai_suuryou=0)) == []
    assert gyou_kenshou(_koutei(butsuri_joutai_kbn="TRANSIT", koutei_joutai_kbn="DONE")) == []  # 外注先への出発
    assert gyou_kenshou(_gyou(butsuri_joutai_kbn="CONSUMED", genzai_suuryou=0, sakujo_flg=1)) == []
    assert kenshou(None, _koutei(modorisaki_koutei_group_step_id=4, fukkisaki_koutei_group_step_id=5)) == []
    assert kenshou(None, _gyou(horyuu_flg=1, hinshitsu_joutai_kbn="FAIL")) == []          # 保留・品質は縛らない


@pytest.mark.parametrize("gyou,key", [
    (_gyou(butsuri_joutai_kbn="SHIPPED"), "OWARI_SUURYOU"),
    (_gyou(butsuri_joutai_kbn="CONSUMED"), "OWARI_SUURYOU"),
    (_gyou(butsuri_joutai_kbn="SCRAPPED"), "OWARI_SUURYOU"),
    (_gyou(butsuri_joutai_kbn="WIP"), "SHIKAKE_STEP"),
    (_koutei(genzai_bop_shiyou_kasho_id=None), "SHIYOU_KASHO_STEP"),
    (_koutei(koutei_joutai_kbn=None), "KOUTEI_JOUTAI_STEP"),
    (_gyou(koutei_joutai_kbn="WAIT"), "KOUTEI_JOUTAI_STEP"),
    (_koutei(seihin_bop_id=None), "SHIYOU_KASHO_BOP"),
    (_koutei(butsuri_joutai_kbn="TRANSIT", koutei_joutai_kbn="RUN"), "CHAKUSHU_BUTSURI"),
    (_koutei(modorisaki_koutei_group_step_id=4), "REWORK_RYOUHOU"),
    (_gyou(modorisaki_koutei_group_step_id=4, fukkisaki_koutei_group_step_id=5), "REWORK_STEP"),
])
def test_gyou_no_ihan(gyou, key):
    setsumei = {k: s for k, s, _q, _f in JOUKEN}[key]
    assert setsumei in gyou_kenshou(gyou)


def test_butsuri_no_seni():
    shukka = _koutei(butsuri_joutai_kbn="SHIPPED", koutei_joutai_kbn="DONE", genzai_suuryou=D(0))
    modosu = {**shukka, "butsuri_joutai_kbn": "STOCK", "genzai_suuryou": D(5)}
    assert kenshou(shukka, modosu, "IDOU.SHUKKA_TORIKESHI") == []          # 取消で戻す
    assert kenshou(shukka, modosu, "SOUKO.SHUKKA_KAKUTEI_TORIKESHI") == []
    assert kenshou(shukka, modosu, "IDOU.SHUKKA") == ["出荷済から戻すのは取消だけ"]
    haiki = _gyou(butsuri_joutai_kbn="SCRAPPED", genzai_suuryou=D(0))
    assert kenshou(haiki, {**haiki, "butsuri_joutai_kbn": "STOCK"}, "X.TORIKESHI") == ["物理状態は廃棄から在庫へ動けない"]
    yusou = _gyou(butsuri_joutai_kbn="TRANSIT")
    assert kenshou(yusou, {**yusou, "butsuri_joutai_kbn": "SHIPPED", "genzai_suuryou": 0}, "IDOU.SHUKKA") == [
        "物理状態は輸送中から出荷済へ動けない"]
    assert kenshou(None, _gyou(butsuri_joutai_kbn="RESERVED")) == ["予約のロットは作れない"]
    assert kenshou(None, _gyou(butsuri_joutai_kbn="TRANSIT")) == ["輸送中のロットは作れない"]
    mukou = _gyou(sakujo_flg=1, genzai_suuryou=D(0))
    assert kenshou(mukou, {**mukou, "sakujo_flg": 0}, "TEST") == ["無効にしたロットは戻さない"]
    # 同じ状態のまま（場所だけ変える）はいつでもよい
    assert kenshou(haiki, {**haiki, "shozai_hokan_basho_id": 9}, "TEST") == []
    # 遷移の表は区分値をすべて持つ
    assert set(SENI) - {None} == {c for c, *_ in CODES["BUTSURI_JOUTAI_KBN"]}


def test_nokotta_ihan_wa_kakawaranai_kakikomi_wo_tomenai():
    """前の版の DB に残った違反の行でも、その違反に関わらない書き込みは止めない（新たに崩したものだけ止める）。"""
    warui = _gyou(butsuri_joutai_kbn="SHIPPED", genzai_suuryou=D(3))
    assert kenshou(warui, {**warui, "shiyou_kigen_bi": "2027-01-01"}, "HINSHITSU.KIGEN_HENKOU") == []
    assert kenshou(warui, {**warui, "modorisaki_koutei_group_step_id": 4}, "TEST") != []


async def test_sql_to_python_ga_itchi(db):
    """JOUKEN の SQL（CHECK）と Python の判定が、列の値の組み合わせすべてで同じ答えを出す。"""
    butsuri = [c for c, *_ in CODES["BUTSURI_JOUTAI_KBN"]]
    gyous = []
    for b, k, q, u, s, bop, m, f in itertools.product(butsuri, [None, "WAIT", "RUN", "DONE"], [D(0), D(5)],
                                                      *[[None, 1]] * 5):
        gyous.append({"butsuri_joutai_kbn": b, "koutei_joutai_kbn": k, "genzai_suuryou": q,
                      "genzai_bop_shiyou_kasho_id": u, "genzai_koutei_group_step_id": s, "seihin_bop_id": bop,
                      "modorisaki_koutei_group_step_id": m, "fukkisaki_koutei_group_step_id": f})
    cols = list(gyous[0])

    def lit(v):
        return "NULL" if v is None else (f"'{v}'" if isinstance(v, str) else str(v))

    values = ",\n".join("(" + ", ".join(lit(r[c]) for c in cols) + ")" for r in gyous)
    hyouka = ", ".join(f"COALESCE(({sql}), TRUE) AS {k}" for k, _s, sql, _f in JOUKEN)
    rows = await db.query(f"SELECT {hyouka} FROM (VALUES {values}) AS t ({', '.join(cols)})")
    assert len(rows) == len(gyous) == 1792
    for r, g in zip(rows, gyous):
        for k, _s, _sql, ok in JOUKEN:
            assert bool(r[k.lower()]) == ok(g), (k, g)


# ---------------------------------------------------------------------------
# 定義の一致（コード・DATA_MODEL.md・schema.sql）
# ---------------------------------------------------------------------------
def test_teigi_ga_bunsho_to_ddl_to_itchi():
    from genpin.schema.codes import label
    schema = (ROOT / "src/genpin/schema/schema.sql").read_text(encoding="utf-8")
    t_lot = re.search(r"^CREATE TABLE T_LOT \(.*?\n\);", schema, re.S | re.M).group(0)
    checks = re.findall(r"CONSTRAINT CK_T_LOT_(\d+) CHECK \((.*)\),?$", t_lot, re.M)
    assert [(int(n), c) for n, c in checks if int(n) >= 8] == [(8 + i, sql) for i, (_k, _s, sql, _f) in enumerate(JOUKEN)]
    assert migrate.ROW_CHECK_UPGRADES == [("T_LOT", [f"CK_T_LOT_{8 + i}" for i in range(len(JOUKEN))])]
    md = (ROOT / "docs/DATA_MODEL.md").read_text(encoding="utf-8")
    sec = md[md.index("### T_LOT ロット"):md.index("### T_LOT_HENKAN ")]
    rows = {c[0]: c[1:] for c in (
        [x.strip() for x in ln.strip().strip("|").split("|")] for ln in sec.splitlines() if ln.startswith("| "))}
    for k, setsumei, sql, _f in JOUKEN:
        assert rows[k] == [setsumei, f"`{sql}`"], k
    jun = ["WIP", "STOCK", "TRANSIT", "CONSUMED", "SHIPPED", "SCRAPPED", "RESERVED"]
    for mae in [None] + jun:
        key = "（新しいロット）" if mae is None else f"{label('BUTSURI_JOUTAI_KBN', mae)}（{mae}）"
        saki = "・".join(label("BUTSURI_JOUTAI_KBN", x) for x in jun if x in SENI[mae]) or "（動かない）"
        assert rows[key][0] == saki, key
        assert ("取消の処理だけ" in rows[key][1]) == (mae in LJ.TORIKESHI_NOMI), key


def test_iriguchi_no_soto_de_t_lot_wo_kakanai():
    """services のどこにも、入口（_lot_joutai.py）の外で T_LOT を書く所が無い。"""
    pats = [re.compile(r"\b(?:update|insert)\(\s*db\s*,\s*[\"']T_LOT[\"']", re.I),
            re.compile(r"\b(?:UPDATE|INSERT\s+INTO|DELETE\s+FROM)\s+T_LOT\b", re.I)]
    soto, uchi = [], 0
    for p in sorted((ROOT / "src/genpin/services").glob("*.py")):
        src = p.read_text(encoding="utf-8")
        n = sum(len(x.findall(src)) for x in pats)
        if p.name == "_lot_joutai.py":
            uchi = n
        elif n:
            soto.append(p.name)
    assert soto == []
    assert uchi == 2   # lot_touroku の insert と lot_koushin の update だけ


# ---------------------------------------------------------------------------
# 入口と DB が止める
# ---------------------------------------------------------------------------
async def test_iriguchi_ga_tomete_torihiki_goto_modosu(db):
    s = await lot(db, SHUKKA_ZUMI)
    z = await lot(db, ZAIKO)
    with pytest.raises(GyoumuError) as e:
        async with db.transaction():
            await lot_koushin(db, "admin", "TEST", z["lot_id"], {"shozai_hokan_basho_id": None})    # 先に書いた分も戻る
            await lot_koushin(db, "admin", "TEST", s["lot_id"], {"genzai_suuryou": D(5)})          # 出荷済に数量
    assert e.value.code == "LOT_JOUTAI_FUSEI" and e.value.level == "ERROR"
    assert SHUKKA_ZUMI in e.value.message and "消費済・出荷済・廃棄のロットは数量0" in e.value.message
    assert (await lot(db, ZAIKO))["shozai_hokan_basho_id"] == z["shozai_hokan_basho_id"]
    assert (await lot(db, SHUKKA_ZUMI))["genzai_suuryou"] == D(0)
    # 取消でない処理で出荷済から戻す・廃棄を戻すのも止める
    with pytest.raises(GyoumuError) as e:
        await lot_koushin(db, "admin", "IDOU.SHUKKA", s["lot_id"], {"butsuri_joutai_kbn": "STOCK"})
    assert "出荷済から戻すのは取消だけ" in e.value.message
    with pytest.raises(GyoumuError) as e:   # 仕掛中で工程の外
        await lot_koushin(db, "admin", "TEST", z["lot_id"], {"butsuri_joutai_kbn": "WIP"})
    assert "仕掛中のロットは現在のステップを持つ" in e.value.message
    # 状態に関わらない列も入口を通す（書けて、行が返る）
    r = await lot_koushin(db, "admin", "TEST", z["lot_id"], {"shiyou_kigen_bi": "2027-03-31"})
    assert r["butsuri_joutai_kbn"] == "STOCK" and str((await lot(db, ZAIKO))["shiyou_kigen_bi"]) == "2027-03-31"
    with pytest.raises(GyoumuError) as e:
        await lot_koushin(db, "admin", "TEST", 999999999, {"horyuu_flg": 0})
    assert e.value.code == "LOT_NASHI"
    await assert_balances(db)


async def test_touroku_mo_tomeru(db):
    from genpin.services._common import create_lot, get_kyoten
    k = await get_kyoten(db, "JP1")
    z = await lot(db, ZAIKO)
    n = (await db.query("SELECT count(*)::int AS n FROM T_LOT"))[0]["n"]
    with pytest.raises(GyoumuError) as e:   # 工程の外の仕掛中は作れない
        await create_lot(db, "admin", "TEST", houjin_id=z["shoyuu_houjin_id"], hinmoku_id=z["hinmoku_id"], suuryou=1,
                         tani=z["tani"], kyoten=k, hakkou_kbn="START")
    assert e.value.code == "LOT_JOUTAI_FUSEI"
    assert (await db.query("SELECT count(*)::int AS n FROM T_LOT"))[0]["n"] == n


async def test_db_no_check_mo_tomeru(db):
    """入口を通らない書き込みも、行の条件は DB の CHECK 制約が止める。"""
    s = await lot(db, SHUKKA_ZUMI)
    w = await lot(db, SHIKAKE)
    for sql, params in [
        ("UPDATE T_LOT SET genzai_suuryou = 5 WHERE lot_id = $1", [s["lot_id"]]),
        ("UPDATE T_LOT SET genzai_koutei_group_step_id = NULL WHERE lot_id = $1", [w["lot_id"]]),
        ("UPDATE T_LOT SET koutei_joutai_kbn = 'RUN', butsuri_joutai_kbn = 'TRANSIT' WHERE lot_id = $1", [w["lot_id"]]),
        ("UPDATE T_LOT SET modorisaki_koutei_group_step_id = genzai_koutei_group_step_id WHERE lot_id = $1", [w["lot_id"]]),
    ]:
        with pytest.raises(DatabaseError) as e:
            await db.execute(sql, params)
        assert e.value.sqlstate == "23514", sql
    assert await kanri.lot_joutai_tenken(db) == []


# ---------------------------------------------------------------------------
# 移行（前の版の DB）と点検
# ---------------------------------------------------------------------------
async def _check_nashi(db):
    """前の版の DB：組み合わせの CHECK 制約が無い。"""
    for name in migrate.ROW_CHECK_UPGRADES[0][1]:
        await db.exec_script(f"ALTER TABLE T_LOT DROP CONSTRAINT {name};")


async def _yuukou(db):
    """組み合わせの CHECK 制約 {制約名（小文字）: 確かめ済みか}。"""
    names = [n.lower() for n in migrate.ROW_CHECK_UPGRADES[0][1]]
    return {r["conname"]: r["convalidated"] for r in await db.query(
        "SELECT conname, convalidated FROM pg_constraint WHERE conname = ANY($1::text[])", ["{" + ",".join(names) + "}"])}


async def test_ikou_ihan_nashi(db):
    await _check_nashi(db)
    assert await migrate.upgrade(db) == [f"CK_T_LOT_{i}" for i in range(8, 16)]
    assert all((await _yuukou(db)).values()) and len(await _yuukou(db)) == 8
    assert await migrate.upgrade(db) == []          # 今の版では何もしない


async def test_ikou_ihan_ga_nokotte_mo_kidou_dekiru(db):
    """前の版の DB に条件を満たさない行が残っていても移行は止まらない。その制約は NOT VALID で足し（以後の書き込みには効く）、
    残った行は点検で見つかる。行を直せば次の起動で有効になる。"""
    await _check_nashi(db)
    s = await lot(db, SHUKKA_ZUMI)
    await db.execute("UPDATE T_LOT SET genzai_suuryou = 3 WHERE lot_id = $1", [s["lot_id"]])   # 出荷済に数量（前の版の不具合）
    done = await migrate.upgrade(db)
    assert done == ["CK_T_LOT_8(NOT VALID)"] + [f"CK_T_LOT_{i}" for i in range(9, 16)]
    assert (await _yuukou(db))["ck_t_lot_8"] is False
    bad = await kanri.lot_joutai_tenken(db)
    assert bad == [{"lot_id": s["lot_id"], "genpinhyo_no": SHUKKA_ZUMI, "sakujo_flg": 0,
                    "ihan": ["消費済・出荷済・廃棄のロットは数量0"]}]
    # NOT VALID でも、ほかのロットを崩す書き込みは DB が止める
    other = (await db.query("SELECT lot_id FROM T_LOT WHERE butsuri_joutai_kbn = 'SHIPPED' AND lot_id <> $1 LIMIT 1",
                            [s["lot_id"]]))[0]["lot_id"]
    with pytest.raises(DatabaseError):
        await db.execute("UPDATE T_LOT SET genzai_suuryou = 1 WHERE lot_id = $1", [other])
    # 残った違反に関わらない書き込みは入口も止めない（DB は NOT VALID の制約で、その行の更新を止める）
    assert kenshou(s, {**s, "shiyou_kigen_bi": "2027-01-01"}, "TEST") == []
    # 起動のたびに確かめ直す：直っていなければ NOT VALID のまま、直れば有効になる（足したものは無いので空）
    assert await migrate.upgrade(db) == []
    assert (await _yuukou(db))["ck_t_lot_8"] is False
    await db.execute("UPDATE T_LOT SET genzai_suuryou = 0 WHERE lot_id = $1", [s["lot_id"]])
    assert await migrate.upgrade(db) == []
    assert (await _yuukou(db))["ck_t_lot_8"] is True
    assert await kanri.lot_joutai_tenken(db) == []


async def test_tenken_wa_sample_de_kara(db):
    assert await kanri.lot_joutai_tenken(db) == []
    assert LJ.tenken_sql().count("CASE WHEN") == len(JOUKEN)
