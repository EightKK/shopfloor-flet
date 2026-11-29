"""DB アクセスの契約（Protocol）と共通ヘルパ。

UI・サービス層はここの `Database` 契約だけに依存する。実装は2つ：
- ブラウザ用（genpin.db.browser.BrowserDatabase。Pyodide から PGlite の JS API を呼ぶ）
- テスト用（genpin.db.node_bridge.NodeBridgeDatabase。Node 上の PGlite を子プロセスで使う）

どちらの実装も `BaseDatabase` を継承し、`_raw_query` / `_raw_execute` / `_raw_exec_script` の3つだけを書けば、
トランザクション（asyncio.Lock による直列化、入れ子は SAVEPOINT）と型の変換はここで共通に扱える。
型の約束は docs/ARCHITECTURE.md §4 を参照。

このモジュールは標準ライブラリだけを使う（Pyodide で動かすため）。
"""
from __future__ import annotations

import asyncio
import contextvars
import re
import time
import datetime as _dt
from contextlib import asynccontextmanager, contextmanager
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, AsyncContextManager, AsyncIterator, Iterable, Protocol, runtime_checkable

UTC = _dt.timezone.utc


# ---------------------------------------------------------------------------
# 契約
# ---------------------------------------------------------------------------
@runtime_checkable
class Database(Protocol):
    async def query(self, sql: str, params: list | None = None) -> list[dict]: ...   # 行の dict（キーは小文字の列名）
    async def execute(self, sql: str, params: list | None = None) -> int: ...       # 影響行数
    async def exec_script(self, sql: str) -> None: ...                              # 複数文（DDL・初期データ）
    def transaction(self) -> AsyncContextManager: ...                               # BEGIN/COMMIT/ROLLBACK


class DatabaseError(Exception):
    """DB が返したエラー。sqlstate は PostgreSQL の SQLSTATE（例 23505＝一意制約違反）。"""

    def __init__(self, message: str, sqlstate: str | None = None):
        super().__init__(message)
        self.message = message
        self.sqlstate = sqlstate

    @property
    def is_unique_violation(self) -> bool:
        return self.sqlstate == "23505"


# ---------------------------------------------------------------------------
# 型の変換（実装間で共通。docs/ARCHITECTURE.md §4）
# ---------------------------------------------------------------------------
# PostgreSQL の型 OID
OID_BOOL, OID_INT8, OID_INT2, OID_INT4, OID_TEXT = 16, 20, 21, 23, 25
OID_FLOAT4, OID_FLOAT8, OID_NUMERIC = 700, 701, 1700
OID_DATE, OID_TIMESTAMP, OID_TIMESTAMPTZ = 1082, 1114, 1184
# PGlite の parsers でこれらの型は「文字列のまま」受け取る（JS の Number・Date に変えない）
RAW_TEXT_OIDS = (OID_INT8, OID_NUMERIC, OID_DATE, OID_TIMESTAMP, OID_TIMESTAMPTZ)
_INT_OIDS = (OID_INT8, OID_INT2, OID_INT4, 26)
_MAX_SAFE = 2 ** 53 - 1


def iso_utc(dt: _dt.datetime) -> str:
    """aware な datetime を 'YYYY-MM-DDTHH:MM:SS.ffffff+00:00' に揃える。"""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat(timespec="microseconds")


def parse_ts(value: str | _dt.datetime | None) -> _dt.datetime | None:
    """契約の ISO 8601 文字列（または PostgreSQL の文字表現）を aware datetime にする。"""
    if value is None or isinstance(value, _dt.datetime):
        return value
    s = value.strip().replace(" ", "T", 1)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # PostgreSQL は '+00' や '+05:30' を返す。fromisoformat が読める '+00:00' に直す
    if len(s) >= 3 and s[-3] in "+-" and s[-2:].isdigit():
        s = s + ":00"
    d = _dt.datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return d


def convert_value(oid: int, value: Any) -> Any:
    """DB から受け取った1値を契約の Python 型にする。

    BIGINT/INTEGER/SMALLINT → int、NUMERIC → Decimal、TIMESTAMPTZ → ISO 8601 文字列（UTC, '+00:00'）、
    DATE → 'YYYY-MM-DD'、BOOLEAN → bool、TEXT ほか → str、NULL → None。
    """
    if value is None:
        return None
    if oid in _INT_OIDS:
        return int(value)
    if oid == OID_NUMERIC:
        return Decimal(str(value))
    if oid in (OID_TIMESTAMPTZ, OID_TIMESTAMP):
        return iso_utc(parse_ts(str(value)))
    if oid == OID_DATE:
        return str(value)[:10]
    if oid == OID_BOOL:
        if isinstance(value, str):
            return value in ("t", "true", "1")
        return bool(value)
    if oid in (OID_FLOAT4, OID_FLOAT8):
        return float(value)
    return value


def convert_rows(fields: list[dict], rows: list[list]) -> list[dict]:
    """fields=[{'name':..,'dataTypeID':..}]、rows=値の配列の配列 → 契約の dict の list。"""
    names = [f["name"].lower() for f in fields]
    oids = [int(f.get("dataTypeID", OID_TEXT)) for f in fields]
    return [{n: convert_value(o, v) for n, o, v in zip(names, oids, r)} for r in rows]


def encode_param(v: Any) -> Any:
    """Python の値を JSON で渡せる形にする（実装間で共通）。"""
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return v if abs(v) <= _MAX_SAFE else str(v)
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, _dt.datetime):
        return iso_utc(v)
    if isinstance(v, _dt.date):
        return v.isoformat()
    raise TypeError(f"unsupported parameter type: {type(v).__name__}")


def encode_params(params: Iterable | None) -> list:
    return [encode_param(p) for p in (params or [])]


# ---------------------------------------------------------------------------
# トランザクションを共通に扱う基底クラス
# ---------------------------------------------------------------------------
_TX_OWNER: contextvars.ContextVar[object | None] = contextvars.ContextVar("genpin_tx_owner", default=None)
_WRITE_WORDS = re.compile(r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|ALTER|DROP|TRUNCATE|NEXTVAL|SETVAL)\b", re.I)


def _is_read_only(sql: str) -> bool:
    """書き込みを含まない文か（False ならトランザクション外で流した後に永続化を待つ）。迷うものは書き込み扱い。"""
    head = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ""
    return head in ("SELECT", "WITH", "SHOW", "VALUES", "EXPLAIN") and not _WRITE_WORDS.search(sql)


class BaseDatabase:
    """`Database` 契約の共通部分。

    - PGlite は単一接続なので、トランザクションは asyncio.Lock で直列化する。
    - トランザクション中の同じタスク（contextvars で判定）からの query/execute はロックを待たずに通す。
    - `transaction()` の入れ子は SAVEPOINT になる（内側の失敗は内側だけ戻す）。
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._tx_id: object | None = None
        self._sp_seq = 0
        self.stats = {"n": 0, "ms": 0.0}   # 計測用（クエリ回数と所要時間の累計。画面ログに出す）

    # 実装が書く3つ ---------------------------------------------------------
    async def _raw_query(self, sql: str, params: list) -> list[dict]:
        raise NotImplementedError

    async def _raw_execute(self, sql: str, params: list) -> int:
        raise NotImplementedError

    async def _raw_exec_script(self, sql: str) -> None:
        raise NotImplementedError

    async def _raw_flush(self) -> None:
        """書いた内容が永続化されるまで待つ（任意）。

        ブラウザ用は PGlite を relaxedDurability で開き、文ごとの IndexedDB 同期を待たない（1文 30〜50ms かかるため）。
        その代わり、トランザクションの COMMIT 後とトランザクション外の書き込みの後にここで同期を待つ。既定は何もしない。
        """

    # 契約 -------------------------------------------------------------------
    def _in_my_tx(self) -> bool:
        return self._tx_id is not None and _TX_OWNER.get() is self._tx_id

    async def _timed(self, coro):
        t0 = time.perf_counter()
        try:
            return await coro
        finally:
            self.stats["n"] += 1
            self.stats["ms"] += (time.perf_counter() - t0) * 1000

    async def query(self, sql: str, params: list | None = None) -> list[dict]:
        if self._in_my_tx():
            return await self._timed(self._raw_query(sql, list(params or [])))
        async with self._lock:
            rows = await self._timed(self._raw_query(sql, list(params or [])))
            if not _is_read_only(sql):   # INSERT ... RETURNING など
                await self._raw_flush()
            return rows

    async def execute(self, sql: str, params: list | None = None) -> int:
        if self._in_my_tx():
            return await self._timed(self._raw_execute(sql, list(params or [])))
        async with self._lock:
            n = await self._timed(self._raw_execute(sql, list(params or [])))
            if not _is_read_only(sql):
                await self._raw_flush()
            return n

    async def exec_script(self, sql: str) -> None:
        if self._in_my_tx():
            return await self._raw_exec_script(sql)
        async with self._lock:
            await self._raw_exec_script(sql)
            await self._raw_flush()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator["BaseDatabase"]:
        if self._in_my_tx():
            self._sp_seq += 1
            sp = f"SP_{self._sp_seq}"
            await self._raw_exec_script(f"SAVEPOINT {sp}")
            try:
                yield self
            except BaseException:
                await self._raw_exec_script(f"ROLLBACK TO SAVEPOINT {sp}; RELEASE SAVEPOINT {sp}")
                raise
            else:
                await self._raw_exec_script(f"RELEASE SAVEPOINT {sp}")
            return
        await self._lock.acquire()
        tx_id = object()
        token = _TX_OWNER.set(tx_id)
        self._tx_id = tx_id
        try:
            await self._raw_exec_script("BEGIN")
            try:
                yield self
            except BaseException:
                await self._raw_exec_script("ROLLBACK")
                raise
            else:
                await self._raw_exec_script("COMMIT")
                await self._raw_flush()
        finally:
            self._tx_id = None
            _TX_OWNER.reset(token)
            self._lock.release()


# ---------------------------------------------------------------------------
# 現在時刻（テスト・サンプルデータ作成用に差し替えられる）
# ---------------------------------------------------------------------------
_CLOCK: contextvars.ContextVar[_dt.datetime | None] = contextvars.ContextVar("genpin_clock", default=None)


def utcnow() -> _dt.datetime:
    """現在時刻（UTC, aware）。`fixed_clock` で固定されていればその時刻。"""
    fixed = _CLOCK.get()
    return fixed if fixed is not None else _dt.datetime.now(UTC)


@contextmanager
def fixed_clock(at: _dt.datetime):
    """with の中だけ utcnow() を固定する（サンプルデータで過去の履歴を作るのに使う）。"""
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    token = _CLOCK.set(at)
    try:
        yield
    finally:
        _CLOCK.reset(token)


def set_clock(at: _dt.datetime | None) -> None:
    """utcnow() の固定を設定・解除する（None で解除）。"""
    if at is not None and at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    _CLOCK.set(at)


# 拠点のタイムゾーン（Pyodide に tzdata が無くても動くよう、よく使うものは固定オフセットで持つ）
_TZ_OFFSETS = {"Asia/Tokyo": 9, "Asia/Bangkok": 7, "UTC": 0, "Asia/Shanghai": 8, "Asia/Singapore": 8,
               "Asia/Ho_Chi_Minh": 7, "Asia/Kuala_Lumpur": 8, "Asia/Manila": 8, "Asia/Jakarta": 7}


def to_local(dt: _dt.datetime, tz_name: str | None) -> _dt.datetime:
    """UTC の日時を拠点のタイムゾーンに直す。"""
    if tz_name in _TZ_OFFSETS or not tz_name:
        return dt.astimezone(_dt.timezone(_dt.timedelta(hours=_TZ_OFFSETS.get(tz_name or "UTC", 0))))
    try:  # pragma: no cover - tzdata がある環境だけ
        from zoneinfo import ZoneInfo
        return dt.astimezone(ZoneInfo(tz_name))
    except Exception:  # pragma: no cover
        return dt.astimezone(UTC)


# ---------------------------------------------------------------------------
# 共通列・行の操作
# ---------------------------------------------------------------------------
COMMON_COLUMNS = ("tourokusha", "touroku_nichiji", "touroku_shori", "koushinsha", "koushin_nichiji", "koushin_shori",
                  "sakujo_flg")


def common_insert_values(user: str, shori: str, now: _dt.datetime | None = None) -> dict:
    """登録時の共通列（登録＝更新）。"""
    now = now or utcnow()
    return {"tourokusha": user, "touroku_nichiji": now, "touroku_shori": shori,
            "koushinsha": user, "koushin_nichiji": now, "koushin_shori": shori, "sakujo_flg": 0}


def common_update_values(user: str, shori: str, now: _dt.datetime | None = None) -> dict:
    """更新時の共通列。"""
    return {"koushinsha": user, "koushin_nichiji": now or utcnow(), "koushin_shori": shori}


def pk_column(table: str) -> str:
    """命名規約：主キー＝テーブル名から接頭辞を除いたもの＋_ID。"""
    return table.split("_", 1)[1].lower() + "_id"


async def insert(db: Database, table: str, values: dict, user: str, shori: str) -> int:
    """1行を登録して主キーを返す。共通列は自動で埋める（values に同名があればそちらを優先）。"""
    vals = {**common_insert_values(user, shori), **{k.lower(): v for k, v in values.items()}}
    cols = list(vals)
    ph = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
    pk = pk_column(table)
    rows = await db.query(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({ph}) RETURNING {pk}",
                          [vals[c] for c in cols])
    return rows[0][pk]


async def update(db: Database, table: str, pk_value: int, values: dict, user: str, shori: str,
                 where_extra: str = "", where_params: list | None = None) -> int:
    """主キーで1行を更新して影響行数を返す。更新の共通列は自動で埋める。"""
    vals = {**{k.lower(): v for k, v in values.items()}, **common_update_values(user, shori)}
    cols = list(vals)
    sets = ", ".join(f"{c} = ${i}" for i, c in enumerate(cols, start=1))
    params = [vals[c] for c in cols] + [pk_value]
    sql = f"UPDATE {table} SET {sets} WHERE {pk_column(table)} = ${len(params)}"
    if where_extra:
        base = len(params)
        extra = where_extra
        for i in range(len(where_params or []), 0, -1):
            extra = extra.replace(f"${i}", f"${base + i}")
        sql += " AND " + extra
        params += list(where_params or [])
    return await db.execute(sql, params)


def row_to_dict(row: Any) -> dict:
    """行を dict にする（すでに dict ならキーを小文字にした写し）。"""
    if isinstance(row, dict):
        return {str(k).lower(): v for k, v in row.items()}
    return dict(row)


async def one(db: Database, sql: str, params: list | None = None) -> dict | None:
    """先頭の1行（無ければ None）。"""
    rows = await db.query(sql, params)
    return rows[0] if rows else None


# ---------------------------------------------------------------------------
# 数量
# ---------------------------------------------------------------------------
def D(x: Any) -> Decimal:
    """数量を Decimal にする（float は文字列経由で変換し、2進の誤差を持ち込まない）。"""
    if x is None:
        return Decimal(0)
    if isinstance(x, Decimal):
        return x
    if isinstance(x, float):
        return Decimal(repr(x))
    return Decimal(str(x))


def q2(x: Any) -> Decimal:
    """表示・必要量の丸め（小数2桁、四捨五入）。"""
    return D(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def norm(x: Any) -> Decimal:
    """末尾の 0 を落とした Decimal（比較・表示用。整数なら指数 0）。"""
    d = D(x)
    if d == d.to_integral_value():
        return d.quantize(Decimal(1))
    return d.normalize()
