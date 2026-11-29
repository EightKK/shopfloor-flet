// 生成した BPMN 2.0 ファイルを bpmn-moddle で読み込み、警告・エラーが無いことを確かめる。
//   npm install --no-save bpmn-moddle   （初回のみ。package.json は変えない）
//   node tools/check_bpmn.mjs [file.bpmn ...]   既定: assets/docs/bpmn/*.bpmn
// 確認内容: XML として読めること / 警告（未知の要素・属性、未解決の参照）が 0 件 /
//   collaboration・participant・process・laneSet・BPMNDiagram があること /
//   sequenceFlow の両端が同じ process、messageFlow の両端が別の participant /
//   全ての flow 要素に BPMNShape／BPMNEdge があること。
import { readFileSync, readdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import * as bm from "bpmn-moddle";
const BpmnModdle = bm.default || bm.BpmnModdle;

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const dir = join(root, "assets/docs/bpmn");
const files = process.argv.slice(2).length
  ? process.argv.slice(2)
  : readdirSync(dir).filter((f) => f.endsWith(".bpmn")).map((f) => join(dir, f));

let failed = 0;
for (const f of files) {
  const xml = readFileSync(f, "utf8");
  const moddle = new BpmnModdle();
  const problems = [];
  let res;
  try {
    res = await moddle.fromXML(xml, "bpmn:Definitions");
  } catch (e) {
    console.log(`NG  ${f}: ${e.message}`);
    failed++;
    continue;
  }
  for (const w of res.warnings) problems.push(`warning: ${w.message}`);
  const defs = res.rootElement;
  const collab = defs.rootElements.find((e) => e.$type === "bpmn:Collaboration");
  const procs = defs.rootElements.filter((e) => e.$type === "bpmn:Process");
  if (!collab) problems.push("collaboration がない");
  if (!procs.length) problems.push("process がない");
  if (!defs.diagrams?.length) problems.push("BPMNDiagram がない");
  const procOf = new Map();
  const counts = {};
  for (const p of procs) {
    for (const el of p.flowElements || []) {
      procOf.set(el.id, p.id);
      counts[el.$type] = (counts[el.$type] || 0) + 1;
    }
    for (const ls of p.laneSets || []) counts["bpmn:Lane"] = (counts["bpmn:Lane"] || 0) + ls.lanes.length;
  }
  for (const p of procs) {
    for (const el of p.flowElements || []) {
      if (el.$type === "bpmn:SequenceFlow") {
        if (!el.sourceRef || !el.targetRef) problems.push(`${el.id}: 端が未解決`);
        else if (procOf.get(el.sourceRef.id) !== procOf.get(el.targetRef.id)) problems.push(`${el.id}: 別 process をまたぐ`);
      }
    }
  }
  const parts = collab?.participants || [];
  counts["bpmn:Participant"] = parts.length;
  const partOfProc = new Map(parts.map((pt) => [pt.processRef?.id, pt.id]));
  for (const pt of parts) if (!pt.processRef) problems.push(`${pt.id}: processRef なし`);
  for (const m of collab?.messageFlows || []) {
    counts["bpmn:MessageFlow"] = (counts["bpmn:MessageFlow"] || 0) + 1;
    const a = partOfProc.get(procOf.get(m.sourceRef?.id));
    const b = partOfProc.get(procOf.get(m.targetRef?.id));
    if (!a || !b) problems.push(`${m.id}: 端が未解決`);
    else if (a === b) problems.push(`${m.id}: 同じ participant の中`);
  }
  // DI
  const plane = defs.diagrams[0].plane;
  const diOf = new Set((plane.planeElement || []).map((d) => d.bpmnElement?.id));
  const need = [...parts.map((p) => p.id), ...(collab?.messageFlows || []).map((m) => m.id)];
  for (const p of procs) {
    for (const el of p.flowElements || []) need.push(el.id);
    for (const ls of p.laneSets || []) for (const l of ls.lanes) need.push(l.id);
  }
  for (const id of need) if (!diOf.has(id)) problems.push(`${id}: BPMNShape/BPMNEdge が無い`);
  // 書き戻せること（moddle のモデルとして正しいこと）
  try { await moddle.toXML(defs, { format: true }); } catch (e) { problems.push(`toXML: ${e.message}`); }

  const summary = Object.entries(counts).map(([k, v]) => `${k.replace("bpmn:", "")}=${v}`).join(" ");
  if (problems.length) {
    failed++;
    console.log(`NG  ${f}\n    ${problems.join("\n    ")}`);
  } else {
    console.log(`OK  ${f.replace(root + "/", "")}  warnings=0  ${summary}`);
  }
}
process.exit(failed ? 1 : 0);
