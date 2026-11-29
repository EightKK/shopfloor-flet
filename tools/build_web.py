#!/usr/bin/env python3
"""Build the self-contained static site (Flet + Pyodide + PGlite) into dist/.

    python3 tools/build_web.py                       # app = src/main.py -> dist/
    python3 tools/build_web.py --base-url /genpin/   # served from a sub-path

Nothing is fetched at run time from a CDN. Build-time inputs (all local):
    * pip:  flet / flet-cli / flet-web == FLET_VERSION (flet-web ships the Flutter
            web client, CanvasKit and the Pyodide core runtime)
    * vendor/wheels/*.whl     flet, repath, six (pure Python; unpacked into
                              __pypackages__ of app.tar.gz -> no micropip/PyPI)
    * vendor/pyodide/*.whl    msgpack (Pyodide-built; loaded with loadPackage
                              from the local pyodide/ dir)
    * vendor/fonts/*.otf      Noto Sans JP (SIL OFL)
    * vendor/flet/manifest-*.json  python-build manifest (so `flet publish`
                              does not need GitHub to resolve the Python version)
    * node_modules/@electric-sql/pglite  (npm install)
Run tools/fetch_vendor.sh once to (re)create vendor/ and node_modules/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLET_VERSION = "1.1.4"
PYODIDE_VERSION = "314.0.7"  # bundled by flet-web 1.1.4 (Python 3.14)
VENDOR = ROOT / "vendor"
PGLITE_DIST = ROOT / "node_modules" / "@electric-sql" / "pglite" / "dist"

# PGlite files needed in the browser (everything else is Node-only, typings,
# source maps or optional extensions).
PGLITE_SKIP_SUFFIXES = (".map", ".cjs", ".d.ts", ".d.cts")
# Files of the Flet web client that are not used by a canvaskit/Pyodide build.
PRUNE = [
    "flutter.js.map",
    "pyodide/python", "pyodide/python.bat", "pyodide/python.exe",
    "pyodide/python_cli_entry.mjs", "pyodide/ffi.d.ts", "pyodide/pyodide.d.ts",
    "pyodide/pyodide.js",          # classic-script variant; worker uses pyodide.mjs
    "pyodide/micropip-0.11.1-py3-none-any.whl",  # no requirements -> no micropip
    "pyodide/packaging-26.1-py3-none-any.whl",
    # renderer is fixed to canvaskit: the dart2wasm/skwasm build and its
    # renderers are never requested (flutter_bootstrap.js picks canvaskit,
    # chromium/canvaskit.wasm on Chromium, canvaskit.wasm elsewhere)
    "main.dart.wasm", "main.dart.mjs",
    "canvaskit/skwasm.js", "canvaskit/skwasm.wasm",
    "canvaskit/skwasm_heavy.js", "canvaskit/skwasm_heavy.wasm",
    "canvaskit/wimp.js", "canvaskit/wimp.wasm",
    "canvaskit/webparagraph",       # only with preferWebParagraph
    "canvaskit/**/*.symbols",       # debug symbols
]


# 起動直後のローダー（index.html の <div id="loading"> と置き換える）。id を変えてあるので Flutter の最初の描画では
# 消えない。Python ワーカーから最初のメッセージが届いたら（＝アプリの起動画面が出たら）少し待ってフェードで消す。
# 見た目は genpin.ui.app.main の起動画面と合わせる（中央にマーク・アプリ名・進行バー・状態）。
# 色は見た目のテーマ（genpin.ui.theme）に合わせる。設定画面で SmartHR風を選ぶと SharedPreferences（localStorage の
# "flutter.genpin_ui_theme"。値は JSON 文字列）に残るので、それを読んで .t-smarthr の色にする（SAP Fiori風は .t-fiori、
# SmartCraft風は .t-smartcraft）。
PRELOAD_FONT = '  <link rel="preload" href="assets/fonts/NotoSansJP-Regular.otf" as="font" type="font/otf" crossorigin>\n'
LOADER_HTML = r"""
<div id="genpin-loading" role="status" aria-label="起動しています">
    <style>
      @font-face { font-family: "NotoSansJP"; src: url("assets/fonts/NotoSansJP-Regular.otf") format("opentype");
                   font-display: swap; }
      #genpin-loading { position: fixed; inset: 0; z-index: 2147483647; display: flex; align-items: center;
        justify-content: center; background: #f1f4f6; transition: opacity .35s ease;
        font-family: "NotoSansJP", "Hiragino Sans", "Yu Gothic UI", "Meiryo", sans-serif; color: #15232b; }
      #genpin-loading.done { opacity: 0; pointer-events: none; }
      #genpin-loading .box { display: flex; flex-direction: column; align-items: center; }
      #genpin-loading .mark { width: 64px; height: 64px; border-radius: 16px; display: flex; align-items: center;
        justify-content: center; background: linear-gradient(135deg, #12858e, #08545a); }
      #genpin-loading .name { margin-top: 26px; font-size: 26px; font-weight: 700; letter-spacing: .02em; }
      #genpin-loading .bar { margin-top: 34px; width: 220px; height: 4px; border-radius: 2px; background: #e1e6ea;
        overflow: hidden; position: relative; }
      #genpin-loading .bar::after { content: ""; position: absolute; top: 0; bottom: 0; left: -40%; width: 40%;
        border-radius: 2px; background: #0b6b73; animation: genpin-bar 1.2s ease-in-out infinite; }
      #genpin-loading .status { margin-top: 12px; font-size: 14px; color: #5a6a74; }
      @keyframes genpin-bar { 0% { left: -40%; } 100% { left: 100%; } }
      #genpin-loading.t-smarthr { background: #f8f7f6; color: #23221e; }
      #genpin-loading.t-smarthr .mark { background: #00c4cc; }
      #genpin-loading.t-smarthr .bar { background: #d6d3d0; }
      #genpin-loading.t-smarthr .bar::after { background: #0077c7; }
      #genpin-loading.t-smarthr .status { color: #706d65; }
      #genpin-loading.t-fiori { background: #f5f6f7; color: #131e29; }
      #genpin-loading.t-fiori .mark { background: linear-gradient(135deg, #0070f2, #0064d9); }
      #genpin-loading.t-fiori .bar { background: #e5e5e5; }
      #genpin-loading.t-fiori .bar::after { background: #0070f2; }
      #genpin-loading.t-fiori .status { color: #556b82; }
      #genpin-loading.t-smartcraft { background: #eef2f7; color: #1f2933; }
      #genpin-loading.t-smartcraft .mark { background: #0d72d2; }
      #genpin-loading.t-smartcraft .bar { background: #d5dce5; }
      #genpin-loading.t-smartcraft .bar::after { background: #0d72d2; }
      #genpin-loading.t-smartcraft .status { color: #5a6675; }
    </style>
    <div class="box">
      <div class="mark"><svg width="36" height="36" viewBox="0 0 24 24" fill="#ffffff" aria-hidden="true">
        <path d="M22 22H2V10l7-3v2l5-2v3h3l1-8h3l1 8v12zM11 18h2v-4h-2v4zm-4 0h2v-4H7v4zm10-4h-2v4h2v-4z"/></svg></div>
      <div class="name">shopfloor-flet</div>
      <div class="bar"></div>
      <div class="status">起動しています</div>
    </div>
    <script>
      (function () {
        var el = document.getElementById("genpin-loading");
        try {   // 見た目のテーマ（genpin.ui.app.THEME_PREF_KEY）
          var th = localStorage.getItem("flutter.genpin_ui_theme") || "";
          if (/smarthr/.test(th)) el.classList.add("t-smarthr");
          else if (/fiori/.test(th)) el.classList.add("t-fiori");
          else if (/smartcraft/.test(th)) el.classList.add("t-smartcraft");
        } catch (e) { /* localStorage が使えないときは標準の色 */ }
        var hidden = false;
        function hide(delay) {
          if (hidden) return;
          hidden = true;
          setTimeout(function () {
            el.classList.add("done");
            setTimeout(function () { el.remove(); }, 400);
          }, delay);
        }
        // Python ワーカーの最初のメッセージ＝アプリの起動画面。python.js の jsConnect を包んで受け取る。
        var orig = globalThis.jsConnect;
        if (typeof orig === "function") {
          globalThis.jsConnect = function (appId, args, onMessage) {
            var p = orig(appId, args, function (data) { hide(900); return onMessage(data); });
            Promise.resolve(p).catch(function () { hide(0); });   // Python が起動できないときはエラー表示を見せる
            return p;
          };
        } else {
          window.addEventListener("flutter-first-frame", function () { hide(1500); }, { once: true });
        }
        setTimeout(function () { hide(0); }, 120000);   // 何があっても最後には消す（起動エラーを隠さない）
      })();
    </script>
</div>
"""


def sh(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def check_inputs():
    import importlib.metadata as md

    for pkg in ("flet", "flet-cli", "flet-web"):
        v = md.version(pkg)
        if v != FLET_VERSION:
            sys.exit(f"{pkg}=={v} installed, expected {FLET_VERSION} "
                     f"(pip install --break-system-packages 'flet[all]=={FLET_VERSION}')")
    for p in [VENDOR / "wheels", VENDOR / "pyodide", VENDOR / "fonts", PGLITE_DIST]:
        if not p.exists():
            sys.exit(f"missing {p} - run tools/fetch_vendor.sh")


def stage_app(app: Path, stage: Path):
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    shutil.copy2(app, stage / "main.py")
    ign = shutil.ignore_patterns("__pycache__", "*.pyc", "*.mjs", "node_bridge.py")
    shutil.copytree(ROOT / "src" / "genpin", stage / "genpin", ignore=ign)
    # app-local python modules next to main.py (e.g. src/main.py's siblings)
    pk = stage / "__pypackages__"
    pk.mkdir()
    for whl in sorted((VENDOR / "wheels").glob("*.whl")):
        with zipfile.ZipFile(whl) as z:
            z.extractall(pk)
    # keep it lean: drop flet modules that only run on desktop/server
    for sub in ("fastapi", "testing", "pytest_plugin.py", "cli.py"):
        p = pk / "flet" / sub
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()


def make_app_tar(stage: Path, out_tar: Path):
    def filt(ti: tarfile.TarInfo):
        name = ti.name.lstrip("./")
        if "__pycache__" in name or name.endswith(".pyc"):
            return None
        ti.uid = ti.gid = 0
        ti.uname = ti.gname = "root"
        ti.mtime = 0
        return ti

    with tarfile.open(out_tar, "w:gz", format=tarfile.GNU_FORMAT) as tar:
        for p in sorted(stage.iterdir()):
            tar.add(p, arcname=p.name, filter=filt)


def copy_tree(src: Path, dst: Path, skip_suffixes=()):
    for p in src.rglob("*"):
        if p.is_dir() or p.name.endswith(skip_suffixes):
            continue
        t = dst / p.relative_to(src)
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, t)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", default=str(ROOT / "src" / "main.py"))
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--assets", action="append", default=[],
                    help="extra asset dirs copied to the site root (default: <app dir>/assets, ROOT/assets)")
    ap.add_argument("--name", default="shopfloor-flet")
    ap.add_argument("--short-name", default="shopfloor-flet")
    ap.add_argument("--base-url", default="/",
                    help="URL path the site is served from, e.g. /genpin/ for an S3 prefix")
    ap.add_argument("--route-url-strategy", default="hash", choices=["hash", "path"],
                    help="hash (default) works on plain S3 website hosting without rewrite rules")
    ap.add_argument("--font-bold", action="store_true", help="bundle NotoSansJP-Bold too")
    ap.add_argument("--with-pglite-extensions", action="store_true",
                    help="also copy PGlite contrib extension tarballs (~1.5 MB)")
    a = ap.parse_args()

    check_inputs()
    app = Path(a.app).resolve()
    out = Path(a.out).resolve()
    build = ROOT / "build"
    stage = build / "stage"

    stage_app(app, stage)

    env = dict(os.environ)
    manifests = sorted((VENDOR / "flet").glob("manifest-*.json"))
    if manifests:
        env["FLET_PYTHON_BUILD_MANIFEST"] = str(manifests[-1])
    sh([sys.executable, "-m", "flet_cli.cli", "publish", stage / "main.py",
        "--no-cdn", "--distpath", out,
        "--python-version", "3.14",
        "--app-name", a.name, "--app-short-name", a.short_name,
        "--base-url", a.base_url, "--route-url-strategy", a.route_url_strategy,
        "--web-renderer", "canvaskit"], env=env, cwd=stage)

    # 1) replace app.tar.gz: our staging dir + __pypackages__, *no* requirements.txt
    #    (flet publish always writes requirements.txt with flet==X, which would
    #    make the worker micropip-install flet from PyPI at run time)
    make_app_tar(stage, out / "app.tar.gz")

    # 1b) flet-web 1.1.4 bug (--no-cdn): index.html sets
    #     flet.pyodideUrl="pyodide/pyodide.mjs" and python-worker.js (a module
    #     worker) does import(pyodideUrl) -> "Failed to resolve module specifier"
    #     because a bare relative specifier is not a URL. Make it absolute
    #     against document.baseURI (also correct under a sub-path <base href>).
    idx = out / "index.html"
    html = idx.read_text(encoding="utf-8")
    bad = 'flet.pyodideUrl="pyodide/pyodide.mjs";'
    if bad in html:
        html = html.replace(
            bad, 'flet.pyodideUrl=new URL("pyodide/pyodide.mjs", document.baseURI).href;')
        print("patched index.html: absolute pyodideUrl")

    # 1c) 起動直後のローダーを差し替える（既定は Flet のロゴ画像で、Flutter の最初の描画で消える）。
    #     アプリの起動画面（genpin.ui.app.main のスプラッシュ）と同じ配置の HTML を出し、Python が最初の画面を
    #     送ってきてから少し待って消す（それまでの間に出る Flutter の空白や、日本語フォント読込前の豆腐を隠す）。
    html, n = re.subn(r'<div id="loading".*?</div>', LOADER_HTML.strip(), html, count=1, flags=re.S)
    if n:
        html = html.replace("</head>", PRELOAD_FONT + "</head>", 1)
        print("patched index.html: branded loader")
    else:
        print("WARNING: index.html loader not found (flet-web changed?)")
    idx.write_text(html, encoding="utf-8")

    # 2) prune unused runtime files
    for rel in PRUNE:
        for p in list(out.glob(rel)):
            if p.is_dir():
                shutil.rmtree(p)
            elif p.exists():
                p.unlink()

    # 3) Pyodide extra packages (msgpack) next to pyodide-lock.json
    for whl in (VENDOR / "pyodide").glob("*.whl"):
        shutil.copy2(whl, out / "pyodide" / whl.name)

    # 4) PGlite + bridge
    dbdir = out / "genpin_db"
    skip = PGLITE_SKIP_SUFFIXES
    copy_tree(PGLITE_DIST, dbdir / "pglite", skip)
    if not a.with_pglite_extensions:
        for p in list((dbdir / "pglite").glob("*.tar.gz")) + [dbdir / "pglite" / "contrib"]:
            if p.is_dir():
                shutil.rmtree(p)
            elif p.exists():
                p.unlink()
        for sub in ("node-postgres",):
            shutil.rmtree(dbdir / "pglite" / sub, ignore_errors=True)
    shutil.copy2(ROOT / "src" / "genpin" / "db" / "pglite_bridge.mjs", dbdir / "pglite_bridge.mjs")

    # 5) Japanese font as a *bundled Flutter font* (FontManifest.json), so it is
    #    loaded at engine start-up and can be referenced by family name from
    #    the theme (ft.Theme(font_family="NotoSansJP")) and from SVG <text
    #    font-family="NotoSansJP">. Fonts added later with page.fonts are not
    #    visible to SVG text (verified: tofu). Only Regular is bundled (4.5 MB);
    #    bold is synthesized. Use --font-bold to add the 4.6 MB Bold face.
    fdir = out / "assets" / "fonts"
    fdir.mkdir(parents=True, exist_ok=True)
    faces = [("NotoSansJP-Regular.otf", None)]
    if a.font_bold:
        faces.append(("NotoSansJP-Bold.otf", 700))
    for name, _ in faces:
        shutil.copy2(VENDOR / "fonts" / name, fdir / name)
    shutil.copy2(VENDOR / "fonts" / "LICENSE", fdir / "NotoSansJP-LICENSE.txt")
    fm_path = out / "assets" / "FontManifest.json"
    fm = json.loads(fm_path.read_text(encoding="utf-8"))
    fm = [f for f in fm if f.get("family") != "NotoSansJP"]
    fm.append({"family": "NotoSansJP", "fonts": [
        {"asset": f"fonts/{n}", **({"weight": w} if w else {})} for n, w in faces]})
    fm_path.write_text(json.dumps(fm, indent=2), encoding="utf-8")

    # 6) app assets
    asset_dirs = [Path(x).resolve() for x in a.assets] or [app.parent / "assets", ROOT / "assets"]
    for d in asset_dirs:
        if d.exists():
            copy_tree(d, out)

    # 6b) third-party license texts that ship with the packages (THIRD_PARTY_NOTICES.md lists them)
    lic = out / "licenses"
    lic.mkdir(exist_ok=True)
    pglite_lic = PGLITE_DIST.parent / "LICENSE"
    if pglite_lic.exists():
        shutil.copy2(pglite_lic, lic / "pglite-LICENSE-Apache-2.0.txt")
    for whl, member, name in [("wheels/repath-*.whl", "LICENSE", "repath-LICENSE.txt"),
                              ("wheels/six-*.whl", "LICENSE", "six-LICENSE.txt"),
                              ("pyodide/msgpack-*.whl", "COPYING", "msgpack-COPYING.txt")]:
        for w in VENDOR.glob(whl):
            with zipfile.ZipFile(w) as z:
                for n in z.namelist():
                    if n.endswith("/" + member):
                        (lic / name).write_bytes(z.read(n))
    shutil.copy2(VENDOR / "fonts" / "LICENSE", lic / "NotoSansJP-OFL-1.1.txt")
    # 同梱物に本文が無いもの（Pyodide の MPL-2.0、PostgreSQL License、CPython の PSF License）は licenses/ に置いてある
    for p in sorted((ROOT / "licenses").glob("*.txt")):
        shutil.copy2(p, lic / p.name)
    if (ROOT / "LICENSE").exists():
        shutil.copy2(ROOT / "LICENSE", lic / "LICENSE-this-app-MIT.txt")
    if (ROOT / "THIRD_PARTY_NOTICES.md").exists():
        shutil.copy2(ROOT / "THIRD_PARTY_NOTICES.md", lic / "THIRD_PARTY_NOTICES.txt")

    # 7) report
    files = [p for p in out.rglob("*") if p.is_file()]
    total = sum(p.stat().st_size for p in files)
    by_top: dict[str, int] = {}
    for p in files:
        top = p.relative_to(out).parts[0]
        by_top[top] = by_top.get(top, 0) + p.stat().st_size
    info = {
        "flet": FLET_VERSION,
        "pyodide": PYODIDE_VERSION,
        "pglite": json.loads((PGLITE_DIST.parent / "package.json").read_text())["version"],
        "files": len(files),
        "total_bytes": total,
        "by_top": dict(sorted(by_top.items(), key=lambda kv: -kv[1])),
        "gzip_total_bytes": sum(len(__import__("gzip").compress(p.read_bytes(), 6)) for p in files),
        "app_tar_sha256": hashlib.sha256((out / "app.tar.gz").read_bytes()).hexdigest(),
    }
    (out / "build-info.json").write_text(json.dumps(info, indent=2, ensure_ascii=False))
    print(json.dumps(info, indent=2, ensure_ascii=False))
    print(f"\nOK: {out}  ({total / 1e6:.1f} MB, {len(files)} files)")


if __name__ == "__main__":
    main()
