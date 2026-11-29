"""Contract self-check: runs the same checks on any Database implementation.

Written for the browser implementation (BrowserDatabase) during the technical
spike and run by the tests on NodeBridgeDatabase, so both implementations are
held to the same results.
Types follow genpin.db.base.convert_value: BIGINT -> int, NUMERIC -> Decimal,
TIMESTAMPTZ -> ISO 8601 str in UTC ('...+00:00'), DATE -> 'YYYY-MM-DD'.
Returns a list of (name, ok, detail) tuples; never raises.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .base import DatabaseError

DDL = """
DROP TABLE IF EXISTS sc_hinmoku CASCADE;
DROP TABLE IF EXISTS sc_bom CASCADE;
CREATE TABLE sc_hinmoku (
  hinmoku_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  hinmoku_cd VARCHAR(20) NOT NULL,
  hinmoku_mei VARCHAR(100) NOT NULL,
  tanka NUMERIC(12,2),
  touroku_nichiji TIMESTAMPTZ NOT NULL DEFAULT now(),
  sakujo_flg SMALLINT NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX sc_hinmoku_uk ON sc_hinmoku (hinmoku_cd) WHERE sakujo_flg = 0;
CREATE TABLE sc_bom (
  oya_id BIGINT NOT NULL,
  ko_id BIGINT NOT NULL,
  suryo INTEGER NOT NULL
);
"""


async def run_selfcheck(db) -> list[tuple[str, bool, str]]:
    results: list[tuple[str, bool, str]] = []

    async def check(name, coro):
        try:
            detail = await coro
            results.append((name, True, str(detail)))
        except Exception as e:  # noqa: BLE001
            results.append((name, False, f"{type(e).__name__}: {e}"))

    async def c_script():
        await db.exec_script(DDL)
        return "DDL 2 tables + partial unique index"

    async def c_identity():
        rows = []
        for cd, mei in [("A001", "基板ユニット"), ("A002", "電源モジュール"), ("B001", "ねじ M3×8")]:
            r = await db.query(
                "INSERT INTO sc_hinmoku (hinmoku_cd, hinmoku_mei, tanka) VALUES ($1, $2, $3) "
                "RETURNING hinmoku_id",
                [cd, mei, Decimal("1234.50")],
            )
            rows.append(r[0]["hinmoku_id"])
        assert all(type(x) is int for x in rows), rows
        assert rows == sorted(rows) and len(set(rows)) == 3, rows
        return f"ids={rows} type={type(rows[0]).__name__}"

    async def c_params_jp():
        r = await db.query(
            "SELECT hinmoku_cd, hinmoku_mei, tanka FROM sc_hinmoku WHERE hinmoku_mei LIKE $1",
            ["%モジュール%"],
        )
        assert len(r) == 1 and r[0]["hinmoku_mei"] == "電源モジュール", r
        assert r[0]["tanka"] == Decimal("1234.50"), r
        return r[0]

    async def c_execute_count():
        n = await db.execute("UPDATE sc_hinmoku SET tanka = tanka + 1 WHERE hinmoku_cd LIKE $1", ["A%"])
        assert n == 2, n
        return f"affected={n}"

    async def c_bigint_big():
        big = 2**62 + 3
        r = await db.query("SELECT $1::bigint AS v, $1::bigint + 1 AS w", [big])
        assert r[0]["v"] == big and r[0]["w"] == big + 1, r
        return r[0]

    async def c_timestamptz():
        ts = datetime(2026, 11, 27, 3, 4, 5, 123456, tzinfo=timezone.utc)
        jst = ts.astimezone(timezone(timedelta(hours=9)))
        r = await db.query(
            "SELECT $1::timestamptz AS a, $2::timestamptz AS b, now() AS n, "
            "'2026-01-02'::date AS d, NULL::text AS z",
            [ts, jst],
        )
        a, b = r[0]["a"], r[0]["b"]
        assert a == "2026-11-27T03:04:05.123456+00:00" and b == a, r
        assert r[0]["d"] == "2026-01-02" and r[0]["z"] is None, r
        assert datetime.fromisoformat(r[0]["n"]).tzinfo is not None, r
        return f"a={a} now={r[0]['n']} d={r[0]['d']!r}"

    async def c_tx_commit():
        async with db.transaction():
            await db.execute(
                "INSERT INTO sc_hinmoku (hinmoku_cd, hinmoku_mei) VALUES ($1, $2)", ["C001", "トランザクション確定"]
            )
        r = await db.query("SELECT count(*) AS c FROM sc_hinmoku WHERE hinmoku_cd = 'C001'")
        assert r[0]["c"] == 1, r
        return "committed"

    async def c_tx_rollback():
        try:
            async with db.transaction():
                await db.execute(
                    "INSERT INTO sc_hinmoku (hinmoku_cd, hinmoku_mei) VALUES ($1, $2)", ["C002", "取り消される行"]
                )
                raise RuntimeError("abort on purpose")
        except RuntimeError:
            pass
        r = await db.query("SELECT count(*) AS c FROM sc_hinmoku WHERE hinmoku_cd = 'C002'")
        assert r[0]["c"] == 0, r
        return "rolled back"

    async def c_unique_violation_rollback():
        try:
            async with db.transaction():
                await db.execute("INSERT INTO sc_hinmoku (hinmoku_cd, hinmoku_mei) VALUES ('D001', 'x')")
                await db.execute("INSERT INTO sc_hinmoku (hinmoku_cd, hinmoku_mei) VALUES ('A001', 'dup')")
            raise AssertionError("no error")
        except DatabaseError as e:
            assert e.sqlstate == "23505", e
            code = e.sqlstate
        r = await db.query("SELECT count(*) AS c FROM sc_hinmoku WHERE hinmoku_cd = 'D001'")
        assert r[0]["c"] == 0, r
        # soft-deleted rows don't count for the partial unique index
        await db.execute("UPDATE sc_hinmoku SET sakujo_flg = 1 WHERE hinmoku_cd = 'B001'")
        await db.execute("INSERT INTO sc_hinmoku (hinmoku_cd, hinmoku_mei) VALUES ('B001', '再登録')")
        return f"sqlstate={code}, partial unique OK"

    async def c_nested_savepoint():
        async with db.transaction():
            await db.execute("INSERT INTO sc_hinmoku (hinmoku_cd, hinmoku_mei) VALUES ('E001', '外側')")
            try:
                async with db.transaction():
                    await db.execute("INSERT INTO sc_hinmoku (hinmoku_cd, hinmoku_mei) VALUES ('E002', '内側')")
                    raise RuntimeError("inner abort")
            except RuntimeError:
                pass
        r = await db.query("SELECT hinmoku_cd FROM sc_hinmoku WHERE hinmoku_cd LIKE 'E%' ORDER BY 1")
        assert [x["hinmoku_cd"] for x in r] == ["E001"], r
        return "outer kept, inner rolled back"

    async def c_serialized():
        # A task that is not part of the transaction must wait for COMMIT.
        # (Tasks created *inside* `async with db.transaction()` inherit the
        # context and run as part of the transaction, e.g. asyncio.gather.)
        order = []
        started = asyncio.Event()

        async def other():
            await started.wait()
            await db.query("SELECT 1")
            order.append("other")

        t = asyncio.ensure_future(other())  # created outside the transaction
        async with db.transaction():
            started.set()
            await asyncio.sleep(0.05)
            await db.query("SELECT 2")
            order.append("tx")
        await t
        assert order == ["tx", "other"], order
        return order

    async def c_recursive():
        await db.exec_script(
            "INSERT INTO sc_bom VALUES (1,2,2),(1,3,4),(2,4,1),(4,5,3),(3,5,10);"
        )
        r = await db.query(
            """
            WITH RECURSIVE t(id, depth, qty, path) AS (
              SELECT $1::bigint, 0, 1, ARRAY[$1::bigint]
              UNION ALL
              SELECT b.ko_id, t.depth + 1, t.qty * b.suryo, t.path || b.ko_id
              FROM sc_bom b JOIN t ON b.oya_id = t.id
            )
            SELECT id, depth, qty, path FROM t ORDER BY depth, id
            """,
            [1],
        )
        got = [(x["id"], x["depth"], x["qty"]) for x in r]
        assert got == [(1, 0, 1), (2, 1, 2), (3, 1, 4), (4, 2, 2), (5, 2, 40), (5, 3, 6)], got
        return f"{len(r)} rows, path[-1]={r[-1]['path']!r}"

    async def c_error():
        try:
            await db.query("SELECT * FROM no_such_table")
        except DatabaseError as e:
            assert e.sqlstate == "42P01", e
            return str(e)
        raise AssertionError("no error")

    async def c_naive_dt():
        r = await db.query("SELECT $1::timestamptz AS t", [datetime(2026, 1, 1, 9, 0)])
        assert r[0]["t"] == "2026-01-01T09:00:00.000000+00:00", r
        return f"naive treated as UTC: {r[0]['t']}"

    async def c_types():
        r = await db.query(
            "SELECT 1::int4 AS i, true AS b, 1.5::float8 AS f, $1::text AS s, "
            "'{\"k\": \"値\"}'::jsonb AS j, count(*) AS c FROM sc_hinmoku",
            ["テキスト"],
        )
        x = r[0]
        assert x["i"] == 1 and x["b"] is True and x["f"] == 1.5 and x["s"] == "テキスト", x
        assert x["j"] == {"k": "値"} and type(x["c"]) is int, x
        return x

    for name, fn in [
        ("exec_script (DDL)", c_script),
        ("BIGINT IDENTITY + RETURNING", c_identity),
        ("params + 日本語 + numeric", c_params_jp),
        ("execute affected rows", c_execute_count),
        ("bigint > 2^53", c_bigint_big),
        ("timestamptz / date / null", c_timestamptz),
        ("transaction COMMIT", c_tx_commit),
        ("transaction ROLLBACK (exception)", c_tx_rollback),
        ("unique violation -> ROLLBACK", c_unique_violation_rollback),
        ("nested transaction = SAVEPOINT", c_nested_savepoint),
        ("lock serializes other tasks", c_serialized),
        ("recursive CTE", c_recursive),
        ("SQL error -> DatabaseError", c_error),
        ("naive datetime = UTC", c_naive_dt),
        ("int4/bool/float/text/jsonb/count", c_types),
    ]:
        await check(name, fn())
    return results
