"""テストの共通部品：Node 上の PGlite（tools/pglite_bridge.mjs）に schema.sql と seed.sql を流し、
テストごとにその状態へ戻す（PGlite の dumpDataDir／loadDataDir）。"""
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest_asyncio

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from genpin.db.base import DatabaseError, set_clock  # noqa: E402
from genpin.db.migrate import apply_schema  # noqa: E402
from genpin.db.node_bridge import NodeBridgeDatabase  # noqa: E402
from genpin.services import _lot_joutai  # noqa: E402

JST = timezone(timedelta(hours=9))


def jst(day, hh, mm=0):
    return datetime(2026, 11, day, hh, mm, tzinfo=JST)


@pytest_asyncio.fixture(scope="session")
async def bridge():
    db = await NodeBridgeDatabase.start()
    await apply_schema(db)
    await db.snapshot("base")
    yield db
    await db.close()


@pytest_asyncio.fixture
async def db(bridge):
    await bridge.restore("base")
    set_clock(None)
    yield bridge
    set_clock(None)
    # どのテストも、終わったときにロットの状態の組み合わせが崩れていないこと（DESIGN_NOTES 227）。
    # スキーマを作り直したテストなどで T_LOT が読めなければ点検しない
    try:
        bad = await _lot_joutai.tenken(bridge)
    except DatabaseError:
        bad = []
    assert bad == [], bad


async def lot(db, no):
    rows = await db.query("SELECT l.*, i.itm_cd, i.sub1, k.kyoten_cd FROM T_LOT l JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id "
                          "JOIN M_KYOTEN k ON k.kyoten_id = l.shozai_kyoten_id WHERE l.genpinhyo_no = $1", [no])
    return rows[0] if rows else None


async def step_id(db, group_cd, step_no):
    r = await db.query("SELECT s.koutei_group_step_id FROM M_KOUTEI_GROUP_STEP s JOIN M_KOUTEI_GROUP g "
                       "ON g.koutei_group_id = s.koutei_group_id WHERE g.koutei_group_cd = $1 AND s.step_no = $2",
                       [group_cd, step_no])
    return r[0]["koutei_group_step_id"]


async def seed_haibun_torikeshi(db):
    """サンプルの出荷準備（JP1 の製品 1780 を 60 個配分済み）を取り消す。1780 を自由に使うテスト用。"""
    from genpin.services import souko
    for s in await souko.shukka_junbi_ichiran(db, "JP1"):
        await souko.haibun_torikeshi(db, "ito", s["shukka_no"])


async def assert_balances(db):
    """全ロットで 受払の累計＝現在数量（論理削除していない受払）。保留フラグと保留の一致、ロットの状態の組み合わせも確かめる。"""
    bad = await db.query("""SELECT l.genpinhyo_no, l.genzai_suuryou, COALESCE(s.s, 0) AS s FROM T_LOT l
                              LEFT JOIN (SELECT lot_id, sum(zougen_suuryou) AS s FROM T_LOT_UKEHARAI WHERE sakujo_flg = 0
                                         GROUP BY lot_id) s ON s.lot_id = l.lot_id
                             WHERE l.genzai_suuryou <> COALESCE(s.s, 0)""")
    assert bad == [], bad
    # 保留フラグと保留の一致
    bad = await db.query("""SELECT l.genpinhyo_no FROM T_LOT l WHERE l.sakujo_flg = 0 AND l.horyuu_flg <>
                              (CASE WHEN EXISTS (SELECT 1 FROM T_LOT_HORYUU h WHERE h.lot_id = l.lot_id AND h.sakujo_flg = 0
                                                 AND h.kaijo_nichiji IS NULL) THEN 1 ELSE 0 END)""")
    assert bad == [], bad
    # ロットの状態の組み合わせ（docs/DATA_MODEL.md の T_LOT「状態の組み合わせ」。DESIGN_NOTES 227）
    bad = await _lot_joutai.tenken(db)
    assert bad == [], bad


D = Decimal
