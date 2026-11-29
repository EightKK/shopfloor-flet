// PGlite bridge for the Pyodide worker (Flet static web build).
//
// Loaded from Python (src/genpin/db/browser.py) with a dynamic import() inside
// the same Web Worker that runs Pyodide, so PGlite lives next to Python and no
// postMessage hop is needed. Everything that crosses the JS/Python boundary is
// a JSON string (or a Uint8Array for dumps), which keeps the type conversion
// in one place (codec.py) and avoids BigInt/Date/JsProxy pitfalls:
//   * params: JSON array of strings / null (Python encodes every value as text,
//     PostgreSQL infers the parameter type from the statement).
//   * results: {"fields":[{"name","dataTypeID"}], "rows":[[..]], "affected":n}.
//     The types in RAW_OIDS are returned as PostgreSQL *text* (PGlite parser
//     replaced with the identity) so no JS BigInt / Date is ever produced;
//     Python converts them by OID (genpin.db.base.convert_rows). Default
//     RAW_OIDS = int8, numeric, date, timestamp, timestamptz: exactly the same
//     as the Node test bridge (tools/pglite_bridge.mjs), so browser and tests
//     return identical Python values. open(dir, '{"rawOids":"all"}') returns
//     every type as text.
//   * errors are returned (not thrown) as {"error": {...}} so Python can raise
//     its own DatabaseError with the SQLSTATE code.
//
// The PGlite ES module is resolved relative to this file: <site>/pglite/index.js.

// globalThis.GENPIN_PGLITE_URL can point elsewhere (e.g. node_modules on Node).
const PGLITE_URL =
  globalThis.GENPIN_PGLITE_URL || new URL("./pglite/index.js", import.meta.url).href;

let mod = null;          // PGlite module namespace
let db = null;           // current PGlite instance
let dataDir = null;      // e.g. "idb://genpin" or "memory://"
let rawParsers = null;   // OID -> identity
// 20=int8, 1700=numeric, 1082=date, 1114=timestamp, 1184=timestamptz
const DEFAULT_RAW_OIDS = [20, 1700, 1082, 1114, 1184];

async function loadModule() {
  if (!mod) mod = await import(PGLITE_URL);
  return mod;
}

function makeParsers(rawOids) {
  const oids = rawOids === "all" ? Object.keys(mod.types.parsers) : rawOids || DEFAULT_RAW_OIDS;
  const p = {};
  for (const oid of oids) p[oid] = (x) => x;
  return p;
}

function errorJson(e) {
  return JSON.stringify({
    error: {
      message: String(e && e.message ? e.message : e),
      code: e && e.code ? e.code : null,
      detail: e && e.detail ? e.detail : null,
      hint: e && e.hint ? e.hint : null,
      position: e && e.position ? e.position : null,
      constraint: e && e.constraint ? e.constraint : null,
      table: e && e.table ? e.table : null,
      column: e && e.column ? e.column : null,
    },
  });
}

function resultObj(r) {
  return {
    fields: (r.fields || []).map((f) => ({ name: f.name, dataTypeID: f.dataTypeID })),
    rows: r.rows || [],
    affected: r.affectedRows ?? 0,
    command: r.command ?? null,
  };
}

async function idbExists(dir) {
  const name = idbName(dir);
  if (!name || !globalThis.indexedDB || !indexedDB.databases) return false;
  const list = await indexedDB.databases();
  return list.some((d) => d.name === name);
}

async function create(dir, blob) {
  const { PGlite } = await loadModule();
  const base = { dataDir: dir, parsers: rawParsers };
  // A new IndexedDB store (first start, reset) or a loaded dump: build it with
  // the normal, awaited syncs and close it. Under relaxedDurability the
  // background sync during initdb / loadDataDir raised an unhandled ENOENT
  // (ErrnoError 44) in PGlite 0.6.0 (the data was fine, but it is noise).
  // (memory:// keeps nothing after close, so it loads the dump directly.)
  const persistent = !!idbName(dir);
  if (persistent && (blob || !(await idbExists(dir)))) {
    const init = await PGlite.create(blob ? { ...base, loadDataDir: blob } : base);
    await init.close();
  }
  // relaxedDurability: do not await the IndexedDB sync after every statement
  // (it cost 30-50 ms each, even for SELECT). Writes are made durable by
  // flush(), which Python calls after COMMIT / writes outside a transaction.
  const opts = { ...base, relaxedDurability: true };
  if (blob && !persistent) opts.loadDataDir = blob;
  const inst = await PGlite.create(opts);
  // Pin the session time zone so timestamptz text is always "+00".
  await inst.exec("SET TIME ZONE 'UTC'");
  return inst;
}

/** Open (or create) the database. dir: "idb://<name>" or "memory://".
 *  optionsJson: '{"rawOids": [..] | "all"}' (optional). */
export async function open(dir, optionsJson) {
  try {
    const o = optionsJson ? JSON.parse(optionsJson) : {};
    await loadModule();
    rawParsers = makeParsers(o.rawOids);
    if (db) await db.close();
    const t0 = performance.now();
    db = await create(dir, null);
    dataDir = dir;
    const v = await db.query("select version() as v");
    return JSON.stringify({
      ok: true,
      ms: Math.round(performance.now() - t0),
      version: v.rows[0].v,
    });
  } catch (e) {
    return errorJson(e);
  }
}

/** One statement (extended protocol, $1.. params). Returns JSON. */
export async function query(sql, paramsJson) {
  try {
    const params = paramsJson ? JSON.parse(paramsJson) : [];
    const r = await db.query(sql, params, { rowMode: "array" });
    return JSON.stringify(resultObj(r));
  } catch (e) {
    return errorJson(e);
  }
}

/** Several statements, no params (simple protocol). Results are not
 *  returned (PGlite's per-statement affectedRows from exec() is cumulative). */
export async function exec(sql) {
  try {
    await db.exec(sql);
    return JSON.stringify({ ok: true });
  } catch (e) {
    return errorJson(e);
  }
}

/** Wait until every change so far is written to the file system backend
 *  (IndexedDB). PGlite's own syncToFs() does not wait under relaxedDurability,
 *  so call the fs directly with relaxed=false. Nothing to do -> returns at once. */
export async function flush() {
  try {
    if (db && db.fs && typeof db.fs.syncToFs === "function") await db.fs.syncToFs(false);
    return JSON.stringify({ ok: true });
  } catch (e) {
    return errorJson(e);
  }
}

/** Dump the whole data directory as a gzipped tarball (Uint8Array). */
export async function dump() {
  const blob = await db.dumpDataDir("gzip");
  return new Uint8Array(await blob.arrayBuffer());
}

function deleteIdb(name) {
  return new Promise((resolve, reject) => {
    const req = indexedDB.deleteDatabase(name);
    req.onsuccess = () => resolve(true);
    req.onerror = () => reject(req.error);
    req.onblocked = () => resolve(false);
  });
}

function idbName(dir) {
  // PGlite's IdbFs mounts Emscripten IDBFS at "/pglite/<name>", and IDBFS
  // uses the mount point as the IndexedDB database name.
  return dir.startsWith("idb://") ? "/pglite/" + dir.slice("idb://".length) : null;
}

/** Replace the database with a dump produced by dump(). */
export async function load(bytes) {
  try {
    const dir = dataDir;
    if (db) { await db.close(); db = null; }
    const name = idbName(dir);
    if (name && globalThis.indexedDB) await deleteIdb(name);
    const blob = new Blob([bytes], { type: "application/x-gzip" });
    db = await create(dir, blob);
    return JSON.stringify({ ok: true });
  } catch (e) {
    return errorJson(e);
  }
}

/** Drop everything and start with an empty database. */
export async function reset() {
  try {
    const dir = dataDir;
    if (db) { await db.close(); db = null; }
    const name = idbName(dir);
    if (name && globalThis.indexedDB) await deleteIdb(name);
    db = await create(dir, null);
    return JSON.stringify({ ok: true });
  } catch (e) {
    return errorJson(e);
  }
}

export async function close() {
  if (db) { await db.close(); db = null; }
}

/** Diagnostics: IndexedDB database names visible to this origin. */
export async function idbDatabases() {
  const list = indexedDB.databases ? await indexedDB.databases() : [];
  return JSON.stringify(list.map((d) => d.name));
}
