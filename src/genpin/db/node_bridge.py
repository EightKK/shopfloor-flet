"""テスト用の Database 実装：Node 上の PGlite（tools/pglite_bridge.mjs）を子プロセスで使う。

    db = await NodeBridgeDatabase.start()
    rows = await db.query("SELECT 1 AS a")
    await db.close()

型の約束は docs/ARCHITECTURE.md §4（ブラウザ用実装と同じ）。
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from .base import BaseDatabase, DatabaseError, convert_rows, encode_params

APP_ROOT = Path(__file__).resolve().parents[3]
BRIDGE = APP_ROOT / "tools" / "pglite_bridge.mjs"


class NodeBridgeDatabase(BaseDatabase):
    def __init__(self, proc: asyncio.subprocess.Process):
        super().__init__()
        self._proc = proc
        self._seq = 0
        self._pipe_lock = asyncio.Lock()

    @classmethod
    async def start(cls, node: str = "node") -> "NodeBridgeDatabase":
        proc = await asyncio.create_subprocess_exec(
            node, str(BRIDGE), cwd=str(APP_ROOT),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=None,
            limit=256 * 1024 * 1024, env={**os.environ},
        )
        self = cls(proc)
        line = await proc.stdout.readline()
        if not line:
            raise DatabaseError("pglite bridge failed to start")
        msg = json.loads(line)
        if not msg.get("ready"):
            raise DatabaseError(f"pglite bridge: unexpected {msg}")
        return self

    async def _call(self, op: str, **kw) -> dict:
        async with self._pipe_lock:
            self._seq += 1
            req = {"id": self._seq, "op": op, **kw}
            self._proc.stdin.write((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
            await self._proc.stdin.drain()
            line = await self._proc.stdout.readline()
            if not line:
                raise DatabaseError("pglite bridge closed")
            res = json.loads(line)
        if not res.get("ok"):
            raise DatabaseError(res.get("error") or "error", res.get("code"))
        return res

    async def _raw_query(self, sql: str, params: list) -> list[dict]:
        res = await self._call("query", sql=sql, params=encode_params(params))
        return convert_rows(res.get("fields", []), res.get("rows", []))

    async def _raw_execute(self, sql: str, params: list) -> int:
        res = await self._call("execute", sql=sql, params=encode_params(params))
        return int(res.get("affected") or 0)

    async def _raw_exec_script(self, sql: str) -> None:
        await self._call("exec", sql=sql)

    # テスト用の追加操作（契約の外）----------------------------------------------
    async def snapshot(self, name: str) -> None:
        """DB の中身を名前を付けて保存する（PGlite の dumpDataDir）。"""
        async with self._lock:
            await self._call("snapshot", name=name)

    async def restore(self, name: str) -> None:
        """snapshot で保存した中身に戻す。"""
        async with self._lock:
            await self._call("restore", name=name)

    async def close(self) -> None:
        try:
            await self._call("close")
        except Exception:
            pass
        try:
            await asyncio.wait_for(self._proc.wait(), 5)
        except Exception:
            self._proc.kill()
