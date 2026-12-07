"""seed.py（サンプルデータの正本）を Node 上の PGlite で流し、その結果を INSERT 文に書き出して
src/genpin/schema/seed.sql を作る。ブラウザでは seed.sql を1回の exec_script で流すだけで済む（速い）。
マスタも履歴も固定の時刻で入れるので、同じ元からは同じ seed.sql になる（決定的）。ブラウザでは流す直前に日付を今日に合わせて
整数の週だけずらす（schema/seed_zurashi.py。DESIGN_NOTES 208〜）。

使い方: python3 tools/gen_seed_sql.py
"""
from __future__ import annotations

import asyncio
import re
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from genpin.db.migrate import schema_sql  # noqa: E402
from genpin.db.node_bridge import NodeBridgeDatabase  # noqa: E402
from genpin.schema.seed import load_seed  # noqa: E402

OUT = ROOT / "src/genpin/schema/seed.sql"
SKIP = {"M_CODE"}  # schema.sql が投入する


def table_order(sql: str) -> list[str]:
    tables = re.findall(r"^CREATE TABLE (\w+) \(", sql, re.M)
    deps = {t: set() for t in tables}
    for t, ref in re.findall(r"^ALTER TABLE (\w+) ADD CONSTRAINT \w+ FOREIGN KEY \(\w+\) REFERENCES (\w+)", sql, re.M):
        if t != ref:
            deps[t].add(ref)
    order, done = [], set()

    def visit(t):
        if t in done:
            return
        done.add(t)
        for d in sorted(deps[t]):
            visit(d)
        order.append(t)

    for t in tables:
        visit(t)
    return order


def lit(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, Decimal)):
        return str(v)
    if isinstance(v, (list, dict)):
        v = str(v)
    return "'" + str(v).replace("'", "''") + "'"


async def render(db) -> str:
    """空の DB にスキーマと seed.py を流し、seed.sql の中身を返す。マスタも履歴も固定の時刻で入れるので、同じ元からは
    同じ中身になる（決定的。tests/test_zi_seed_zurashi.py が今の seed.sql と同じことを確かめる）。"""
    sql = schema_sql()
    await db.exec_script(sql)
    await load_seed(db)
    out = ["-- サンプルデータ。tools/gen_seed_sql.py が src/genpin/schema/seed.py を流した結果から生成。手で直さないこと。",
           "SET TIME ZONE 'UTC';"]
    for t in table_order(sql):
        if t in SKIP:
            continue
        pk = t.split("_", 1)[1].lower() + "_id"
        rows = await db.query(f"SELECT * FROM {t} ORDER BY {pk}")
        if not rows:
            continue
        cols = list(rows[0].keys())
        out.append(f"-- {t}（{len(rows)}行）")
        for i in range(0, len(rows), 200):
            chunk = rows[i:i + 200]
            vals = ",\n".join("(" + ", ".join(lit(r[c]) for c in cols) + ")" for r in chunk)
            out.append(f"INSERT INTO {t} ({', '.join(cols)}) VALUES\n{vals};")
        out.append(f"SELECT setval(pg_get_serial_sequence('{t.lower()}', '{pk}'), (SELECT max({pk}) FROM {t}));")
    return "\n".join(out) + "\n"


async def main():
    db = await NodeBridgeDatabase.start()
    try:
        OUT.write_text(await render(db), encoding="utf-8")
        print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
