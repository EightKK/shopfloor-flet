"""BaseDatabase が永続化（_raw_flush）を待つ時機：COMMIT の後とトランザクション外の書き込みの後だけ。
読み取りやトランザクションの途中では待たない（ブラウザでは1回 30〜50ms かかるため）。"""
import pytest

from genpin.db.base import BaseDatabase, _is_read_only


class FakeDb(BaseDatabase):
    def __init__(self):
        super().__init__()
        self.log = []

    async def _raw_query(self, sql, params):
        self.log.append(sql)
        return []

    async def _raw_execute(self, sql, params):
        self.log.append(sql)
        return 0

    async def _raw_exec_script(self, sql):
        self.log.append(sql)

    async def _raw_flush(self):
        self.log.append("FLUSH")


@pytest.mark.parametrize("sql,ro", [
    ("SELECT 1", True), ("  with x as (select 1) select * from x", True),
    ("INSERT INTO T_LOT (a) VALUES ($1) RETURNING lot_id", False), ("UPDATE T_LOT SET a = 1", False),
    ("WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d", False), ("SELECT nextval('s')", False),
    ("", False),
])
def test_is_read_only(sql, ro):
    assert _is_read_only(sql) is ro


async def test_flush_timing():
    db = FakeDb()
    await db.query("SELECT 1")
    assert "FLUSH" not in db.log
    await db.query("INSERT INTO t VALUES (1) RETURNING id")
    assert db.log[-1] == "FLUSH"
    db.log.clear()
    async with db.transaction():
        await db.execute("UPDATE t SET a = 1")
        async with db.transaction():
            await db.execute("UPDATE t SET a = 2")
        assert "FLUSH" not in db.log
    assert db.log[-2:] == ["COMMIT", "FLUSH"]
    db.log.clear()
    with pytest.raises(RuntimeError):
        async with db.transaction():
            await db.execute("UPDATE t SET a = 1")
            raise RuntimeError
    assert db.log[-1] == "ROLLBACK" and "FLUSH" not in db.log
