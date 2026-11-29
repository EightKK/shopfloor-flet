#!/usr/bin/env python3
"""生成した .bpmn を bpmn-js（Viewer）でヘッドレス Chrome に読み込めるか確かめる。

    npm install --no-save bpmn-js     （初回のみ）
    python3 tools/check_bpmn_js.py [--shots DIR]

importXML の warnings が 0 件で、描画された図形の数が XML の要素数と合うことを確かめる。
--shots を付けると bpmn-js が描いた図のスクリーンショットを保存する（SVG 版との見比べ用）。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
VIEWER = ROOT / "node_modules" / "bpmn-js" / "dist" / "bpmn-viewer.production.min.js"
CSS = [ROOT / "node_modules" / "bpmn-js" / "dist" / "assets" / n for n in ("diagram-js.css", "bpmn-js.css")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--shots", default=None)
    a = ap.parse_args()
    files = [Path(f) for f in a.files] or sorted((ROOT / "assets" / "docs" / "bpmn").glob("*.bpmn"))
    if not VIEWER.exists():
        sys.exit("bpmn-js がありません: npm install --no-save bpmn-js")
    ver = json.loads((ROOT / "node_modules" / "bpmn-js" / "package.json").read_text())["version"]
    shots = Path(a.shots) if a.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    ng = 0
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=shutil.which("google-chrome"), headless=True,
                              args=["--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        page = b.new_page(viewport={"width": 2800, "height": 1400})
        page.set_content('<html><body style="margin:0"><div id="c" style="width:2800px;height:1400px"></div></body></html>')
        for c in CSS:
            if c.exists():
                page.add_style_tag(path=str(c))
        page.add_script_tag(path=str(VIEWER))
        for f in files:
            xml = f.read_text(encoding="utf-8")
            r = page.evaluate("""async (xml) => {
                if (window.viewer) window.viewer.destroy();
                window.viewer = new BpmnJS({ container: '#c' });
                try {
                  const res = await window.viewer.importXML(xml);
                  const reg = window.viewer.get('elementRegistry');
                  const all = reg.getAll();
                  const types = {};
                  for (const e of all) types[e.type] = (types[e.type] || 0) + 1;
                  window.viewer.get('canvas').zoom('fit-viewport');
                  return { ok: true, warnings: res.warnings.map(w => w.message), types };
                } catch (e) {
                  return { ok: false, error: String(e), warnings: (e.warnings || []).map(w => w.message) };
                }
            }""", xml)
            nel = xml.count("<bpmndi:BPMNShape") + xml.count("<bpmndi:BPMNEdge")
            shapes = sum(v for k, v in r.get("types", {}).items() if k.startswith("bpmn:") and k not in ("bpmn:Collaboration",))
            labels = r.get("types", {}).get("label", 0)
            good = r["ok"] and not r["warnings"] and shapes == nel
            ng += 0 if good else 1
            print(("OK " if good else "NG ") + f"{f.name}: bpmn-js {ver} importXML warnings={len(r['warnings'])} "
                  f"rendered={shapes} (DI={nel}) labels={labels}" + ("" if r["ok"] else f" error={r['error']}"))
            for w in r["warnings"]:
                print("    ", w)
            if shots:
                page.screenshot(path=str(shots / (f.stem + "_bpmnjs.png")))
        b.close()
    sys.exit(1 if ng else 0)


if __name__ == "__main__":
    main()
