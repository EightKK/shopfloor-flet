// テスト用ブリッジ：Node 上で PGlite（メモリDB）を起動し、標準入出力の JSON 行で SQL を受ける。
// 要求  : {"id":1,"op":"query"|"execute"|"exec"|"snapshot"|"restore"|"close","sql":"...","params":[...],"name":"..."}
// 応答  : {"id":1,"ok":true,"fields":[{"name":..,"dataTypeID":..}],"rows":[[..]],"affected":n}
//         {"id":1,"ok":false,"error":"...","code":"23505"}
// 型    : BIGINT・NUMERIC・DATE・TIMESTAMP(TZ) は文字列のまま返す（Python 側 genpin.db.base.convert_rows で変換）。
import { PGlite } from '@electric-sql/pglite';
import readline from 'node:readline';

const ident = (x) => x;
// 20=int8, 1700=numeric, 1082=date, 1114=timestamp, 1184=timestamptz
const parsers = { 20: ident, 1700: ident, 1082: ident, 1114: ident, 1184: ident };

async function open(loadDataDir) {
  const opts = { parsers };
  if (loadDataDir) opts.loadDataDir = loadDataDir;
  const d = await PGlite.create(opts);
  await d.exec("SET TIME ZONE 'UTC'");
  return d;
}

let db = await open();
const snapshots = new Map();

function out(obj) {
  process.stdout.write(JSON.stringify(obj) + '\n');
}

async function handle(req) {
  const { id, op } = req;
  try {
    if (op === 'query' || op === 'execute') {
      const r = await db.query(req.sql, req.params || [], { rowMode: 'array' });
      out({ id, ok: true, fields: (r.fields || []).map((f) => ({ name: f.name, dataTypeID: f.dataTypeID })),
            rows: r.rows || [], affected: r.affectedRows ?? 0 });
    } else if (op === 'exec') {
      await db.exec(req.sql);
      out({ id, ok: true });
    } else if (op === 'snapshot') {
      snapshots.set(req.name, await db.dumpDataDir('none'));
      out({ id, ok: true });
    } else if (op === 'restore') {
      const blob = snapshots.get(req.name);
      if (!blob) throw new Error(`no snapshot: ${req.name}`);
      await db.close();
      db = await open(blob);
      out({ id, ok: true });
    } else if (op === 'close') {
      await db.close();
      out({ id, ok: true });
      process.exit(0);
    } else {
      throw new Error(`unknown op: ${op}`);
    }
  } catch (e) {
    out({ id, ok: false, error: String(e && e.message ? e.message : e), code: e && e.code ? String(e.code) : null });
  }
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
// 1行ずつ順に処理する（PGlite は単一接続）
let chain = Promise.resolve();
rl.on('line', (line) => {
  if (!line.trim()) return;
  const req = JSON.parse(line);
  chain = chain.then(() => handle(req));
});
rl.on('close', () => { chain.then(() => process.exit(0)); });
out({ id: 0, ok: true, ready: true });
