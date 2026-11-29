"""DB access. The contract and shared helpers live in genpin.db.base.

    from genpin.db import Database, DatabaseError, open_database
    db = await open_database()   # browser: PGlite/IndexedDB in the Pyodide worker
                                 # CPython: PGlite on Node (tests, tools)
"""

from .base import BaseDatabase, Database, DatabaseError

__all__ = ["Database", "DatabaseError", "BaseDatabase", "open_database"]


async def open_database(data_dir: str = "idb://genpin") -> BaseDatabase:
    import sys

    if sys.platform == "emscripten":
        from .browser import BrowserDatabase

        return await BrowserDatabase.open(data_dir)
    from .node_bridge import NodeBridgeDatabase  # in-memory PGlite on Node

    return await NodeBridgeDatabase.start()
