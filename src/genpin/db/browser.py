"""Browser Database: PGlite in the same Web Worker as Pyodide (Flet static web).

How it works (verified in headless Chrome, see docs/ARCHITECTURE.md §9):
    * `flet publish` runs the Python app in a module Web Worker
      (python-worker.js, Pyodide 314.0.7 / Python 3.14).
    * open() dynamic-imports <site>/genpin_db/pglite_bridge.mjs *in that
      worker* with pyodide.code.run_js("import(url)"). The bridge imports
      <site>/genpin_db/pglite/index.js (PGlite), which fetches pglite.wasm,
      pglite.data and initdb.wasm next to itself. No postMessage hop, no
      main-thread code.
    * Only strings cross the JS/Python boundary (JSON). Params are encoded and
      rows converted by genpin.db.base (encode_params / convert_rows), the same
      code the Node test implementation uses, and the bridge uses the same
      PGlite parser settings as tools/pglite_bridge.mjs -> identical values.
    * Persistence: dataDir "idb://<name>" -> IndexedDB database "/pglite/<name>".
      PGlite is opened with relaxedDurability: the IndexedDB sync after each
      statement still starts at once but is not awaited (awaiting it cost
      30-50 ms per statement, even for SELECT). BaseDatabase calls
      _raw_flush() (bridge flush()) after COMMIT and after writes outside a
      transaction, which waits until the changes are in IndexedDB.

    db = await BrowserDatabase.open("idb://genpin")
    rows = await db.query("SELECT * FROM M_HINMOKU WHERE hinmoku_id = $1", [1])
    data = await db.export_bytes()   # .tar.gz of the data dir (dumpDataDir)
    await db.import_bytes(data)      # replace everything (loadDataDir)
    await db.reset()                 # empty database
"""

from __future__ import annotations

import json
import sys

from .base import BaseDatabase, DatabaseError, convert_rows, encode_params

BRIDGE_PATH = "genpin_db/pglite_bridge.mjs"  # relative to the site root


def in_browser() -> bool:
    return sys.platform == "emscripten"


def _check(raw: str) -> dict:
    obj = json.loads(raw)
    err = obj.get("error") if isinstance(obj, dict) else None
    if err:
        raise DatabaseError(err.get("message") or "database error", err.get("code"))
    return obj


class BrowserDatabase(BaseDatabase):
    def __init__(self, module, info: dict):
        super().__init__()
        self._m = module  # JsProxy of the bridge ES module
        self.info = info  # {"ok", "ms", "version"}

    @classmethod
    async def open(cls, data_dir: str = "idb://genpin", bridge_url: str | None = None) -> "BrowserDatabase":
        import js  # type: ignore
        from pyodide.code import run_js  # type: ignore

        if bridge_url is None:
            # In the worker, location = <site>/python-worker.js, so this also
            # works when the site is served from a sub-path (S3 prefix).
            bridge_url = js.URL.new(BRIDGE_PATH, js.location.href).href
        module = await run_js(f"import({json.dumps(bridge_url)})")
        info = _check(await module.open(data_dir, None))
        return cls(module, info)

    # -- the three primitives used by BaseDatabase ------------------------
    async def _raw_query(self, sql: str, params: list) -> list[dict]:
        r = _check(await self._m.query(sql, json.dumps(encode_params(params), ensure_ascii=False)))
        return convert_rows(r["fields"], r["rows"])

    async def _raw_execute(self, sql: str, params: list) -> int:
        r = _check(await self._m.query(sql, json.dumps(encode_params(params), ensure_ascii=False)))
        return int(r.get("affected") or 0)

    async def _raw_exec_script(self, sql: str) -> None:
        _check(await self._m.exec(sql))

    async def _raw_flush(self) -> None:
        _check(await self._m.flush())

    # -- whole-database operations (outside the contract) -----------------
    async def export_bytes(self) -> bytes:
        """Gzipped tarball of the PostgreSQL data directory (PGlite dumpDataDir)."""
        async with self._lock:
            u8 = await self._m.dump()
            return u8.to_bytes()

    async def import_bytes(self, data: bytes) -> None:
        """Replace the whole database with a tarball made by export_bytes()."""
        import js  # type: ignore

        u8 = js.Uint8Array.new(len(data))
        u8.assign(data)
        async with self._lock:
            _check(await self._m.load(u8))

    async def reset(self) -> None:
        """Delete everything: drops the IndexedDB store and runs initdb again."""
        async with self._lock:
            _check(await self._m.reset())

    async def idb_databases(self) -> list[str]:
        return json.loads(await self._m.idbDatabases())


async def open_browser_database(data_dir: str = "idb://genpin") -> BrowserDatabase:
    return await BrowserDatabase.open(data_dir)
