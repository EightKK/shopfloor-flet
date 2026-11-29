"""The browser self-check (genpin.db.selfcheck) on the Node test implementation.

The same run_selfcheck() passed on BrowserDatabase in headless Chrome during
the technical spike, so both implementations are held to identical results.
Run: python -m pytest -q tests/test_db_contract.py
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from genpin.db.node_bridge import NodeBridgeDatabase  # noqa: E402
from genpin.db.selfcheck import run_selfcheck  # noqa: E402


def test_selfcheck_node():
    async def run():
        db = await NodeBridgeDatabase.start()
        try:
            return await run_selfcheck(db)
        finally:
            await db.close()

    res = asyncio.run(run())
    failed = [r for r in res if not r[1]]
    assert not failed, failed
    assert len(res) == 15
