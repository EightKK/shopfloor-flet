#!/usr/bin/env python3
"""統合版の通し確認（ヘッドレス Chrome、外部通信なし）。dist/ を配信して実際に操作する。

    python3 tools/build_web.py
    python3 tools/check_web.py e2e                  # 通しシナリオ（初回起動から。tools/check_scenarios.py の e2e）
    python3 tools/check_web.py shots                # 全画面のスクリーンショット → docs/screenshots/（1280×800）
    python3 tools/check_web.py safety               # わざと例外を起こしてアプリが止まらないこと（#/_shindan）
    python3 tools/check_web.py narrow --width 960 --height 768    # 狭い画面のスクリーンショット
    python3 tools/check_web.py timing               # 起動（初回／2回目）と主な画面を開く時間
    python3 tools/check_web.py ticker               # 作業中の経過が1分ごとに進むこと（約75秒待つ）
    python3 tools/check_web.py ukeharai             # 在庫照会の受払（数量・明細・金額・締めの帯・SAP Fiori風）
    python3 tools/check_web.py juchu                # 受注（一覧→詳細→引当→出荷準備→倉庫・登録・取込・SAP Fiori風・SmartCraft風）
    python3 tools/check_web.py torikeshi            # 取引の取消（出荷→伝票の詳細から取消・理由必須・取り消せない候補・分割の取消・
                                                    # トレースの取消／無効・倉庫の入口・SAP Fiori風・SmartCraft風）
    python3 tools/check_web.py custom --script x.py # x.py の run(ui) を動かす

部品の探し方：Flutter のセマンティクス（読み上げ用の DOM）を有効にし、表示されている文字で部品の位置を探してクリックする
（ui.click_text）。座標を決め打ちしないので、画面の配置が変わっても壊れにくい。テンキーなど文字で探せるものも同じ。
入力はキーボード（スキャン欄は autofocus）。画面のログ "[GENPIN] ..."（genpin.ui.context.log）を待って次へ進む。
プロファイルは毎回新しい一時フォルダ（--profile で固定できる。timing は2回目の起動のため固定で使う）。
外部ホストは DNS で遮断し、外部へのリクエストがあれば summary.json に出す。
出力：--out（既定 build/check/<シナリオ>）に連番の PNG、console.log、summary.json。
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CHROME = shutil.which("google-chrome") or "/usr/bin/google-chrome"
if not Path(CHROME).exists():
    CHROME = None   # Windows など：playwright 同梱の Chromium を使う（playwright install chromium）


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".wasm": "application/wasm",
                      ".mjs": "text/javascript", ".js": "text/javascript", ".data": "application/octet-stream",
                      ".whl": "application/octet-stream", ".gz": "application/gzip", ".svg": "image/svg+xml",
                      ".json": "application/json", ".otf": "font/otf"}

    def log_message(self, *a):
        pass


def serve(root: Path, port: int):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Handler, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class UI:
    """ページ操作の小道具（セマンティクスの文字で探す方式）。"""

    def __init__(self, page, out: Path, base: str):
        self.page, self.out, self.base = page, out, base
        self.console: list[str] = []
        self.n = 0
        self.names: dict[str, Path] = {}
        self.facts: dict = {}           # シナリオが確かめたこと（summary.json に出す）
        page.on("console", lambda m: self.console.append(f"{m.type}: {m.text}"))
        page.on("pageerror", lambda e: self.console.append(f"pageerror: {e}"))

    # ---- 待つ ----
    def mark(self) -> int:
        return len(self.console)

    def wait(self, ms: int = 600):
        self.page.wait_for_timeout(ms)

    def wait_log(self, needle: str, start: int = 0, timeout: float = 120) -> str:
        t = time.time()
        while time.time() - t < timeout:
            for ln in self.console[start:]:
                if needle in ln:
                    return ln
            self.page.wait_for_timeout(150)
        raise TimeoutError(f"{needle!r} not seen; last: {self.console[-8:]}")

    def logs(self, needle: str = "[GENPIN]", start: int = 0) -> list[str]:
        return [c for c in self.console[start:] if needle in c]

    def act(self, needle: str, fn, timeout: float = 60, settle: int = 900) -> str:
        """操作 fn() をして、コンソールに needle が出るまで待つ。"""
        i = self.mark()
        fn()
        ln = self.wait_log(needle, i, timeout)
        self.wait(settle)
        return ln

    @staticmethod
    def log_json(line: str):
        """'[GENPIN] name {...}' の {...} を読む。"""
        body = line.split("[GENPIN] ", 1)[1].split(" ", 1)[1]
        return json.loads(body)

    # ---- 撮る ----
    def shot(self, name: str, wait: int = 900) -> Path:
        self.wait(wait)
        self.n += 1
        p = self.out / f"{self.n:02d}_{name}.png"
        self.page.screenshot(path=str(p))
        self.names[name] = p
        print("shot", p.name, flush=True)
        return p

    # ---- 移動 ----
    def go(self, route: str, needle: str = "[GENPIN] screen", settle: int = 1200, timeout: float = 90) -> str:
        cur = self.page.evaluate("() => window.location.hash") or "#/"
        if route == "/" and cur in ("#", "#/"):
            self.wait(settle)
            return ""
        if cur == "#" + route:
            # 同じルートでは hashchange が起きないので、いったんホームへ出てから入り直す
            j = self.mark()
            self.page.evaluate("() => { window.location.hash = '/'; }")
            self.wait_log("[GENPIN] screen", j, timeout)
        i = self.mark()
        self.page.evaluate(f"() => {{ window.location.hash = {json.dumps(route)}; }}")
        ln = self.wait_log(needle, i, timeout)
        self.wait(settle)
        self.semantics()
        return ln

    # ---- セマンティクス ----
    def semantics(self):
        """Flutter のセマンティクスを有効にする（一度有効にすれば以後の画面も DOM に載る）。"""
        self.page.evaluate("""() => { const p = document.querySelector('flt-semantics-placeholder');
                                      if (p) p.click(); }""")
        self.page.wait_for_timeout(300)

    def find(self, text: str, exact: bool = False) -> list[dict]:
        """文字を含むセマンティクスの節（画面に見えているもの）の矩形 [{x,y,w,h,label}]。小さい順。"""
        return self.page.evaluate("""([t, exact]) => {
            const out = [];
            for (const el of document.querySelectorAll('flt-semantics')) {
                const lab = ((el.getAttribute('aria-label') || '') + ' ' + (el.innerText || '')).trim();
                const hit = exact ? (lab === t || (el.getAttribute('aria-label') || '').trim() === t) : lab.includes(t);
                if (!hit) continue;
                const r = el.getBoundingClientRect();
                if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth) continue;
                if (r.width * r.height > innerWidth * innerHeight * 0.3) continue;
                out.push({x: r.x, y: r.y, w: r.width, h: r.height, label: lab.slice(0, 80)});
            }
            out.sort((a, b) => (a.w * a.h) - (b.w * b.h));
            return out; }""", [text, exact])

    def has(self, text: str, exact: bool = False) -> bool:
        return bool(self.find(text, exact))

    def click_text(self, text: str, wait: int = 900, exact: bool = False, index: int = 0, pick: str | None = None,
                   within: tuple | None = None) -> dict:
        """文字を含む部品をクリック。pick: None＝いちばん小さい節、"bottom"／"top"／"right"／"left"＝その端、
        "largest"＝いちばん大きい。within=(x0,y0,x1,y1) で中心がその範囲のものだけ。"""
        hits = None
        for _ in range(20):
            hits = self.find(text, exact)
            if within:
                x0, y0, x1, y1 = within
                hits = [h for h in hits if x0 <= h["x"] + h["w"] / 2 <= x1 and y0 <= h["y"] + h["h"] / 2 <= y1]
            if hits:
                break
            self.page.wait_for_timeout(250)
        if not hits:
            raise RuntimeError(f"not found on screen: {text!r}")
        key = {"bottom": lambda h: -(h["y"] + h["h"]), "top": lambda h: h["y"], "right": lambda h: -(h["x"] + h["w"]),
               "left": lambda h: h["x"], "largest": lambda h: -(h["w"] * h["h"])}.get(pick or "")
        if key:
            hits.sort(key=key)
        h = hits[index]
        self.page.mouse.click(h["x"] + h["w"] / 2, h["y"] + h["h"] / 2)
        print("click", repr(text), "->", h["label"][:50].replace("\n", " "), round(h["x"]), round(h["y"]), flush=True)
        self.page.wait_for_timeout(wait)
        return h

    def scroll_to(self, text: str, at: tuple = (760, 500), steps: int = 12, dy: int = 400) -> bool:
        """text が見えるまでホイールで下へ送る。見つかれば True。下の端にかかっているだけ（中心が下から 100px 以内）の
        ときはもう少し送る（端の部品は押しても当たらないことがある）。"""
        vh = self.page.viewport_size["height"] if self.page.viewport_size else 800
        for _ in range(steps):
            hits = self.find(text)
            if hits and any(h["y"] + h["h"] / 2 < vh - 100 for h in hits):
                return True
            self.page.mouse.move(*at)
            self.page.mouse.wheel(0, dy)
            self.page.wait_for_timeout(500)
        return bool(self.find(text))

    def click(self, x: float, y: float, wait: int = 600):
        self.page.mouse.click(x, y)
        self.page.wait_for_timeout(wait)

    def type(self, text: str, enter: bool = True, wait: int = 700):
        self.page.keyboard.type(text, delay=15)
        if enter:
            self.page.keyboard.press("Enter")
        self.page.wait_for_timeout(wait)

    def focus_scan(self) -> bool:
        """スキャン欄にフォーカスを置く（欄の右の「一覧」ボタンの左隣をクリック）。欄が無ければ False。"""
        k = sorted(self.find("一覧", exact=True), key=lambda h: h["y"])
        if not k:
            return False
        h = k[0]
        self.click(h["x"] - 80, h["y"] + h["h"] / 2, 300)
        return True

    def scan(self, text: str, needle: str, timeout: float = 60, settle: int = 900) -> str:
        """スキャン欄に打ち込んで Enter（バーコードリーダーと同じ）。needle のログを待つ。
        欄は autofocus だが、ダイアログの後などで外れていることがあるので、先に欄をクリックする。"""
        self.focus_scan()
        return self.act(needle, lambda: self.type(text, wait=100), timeout, settle)


def launch(p, profile: Path, w: int, h: int):
    profile.mkdir(parents=True, exist_ok=True)
    return p.chromium.launch_persistent_context(
        str(profile), executable_path=CHROME, headless=True, viewport={"width": w, "height": h}, accept_downloads=True,
        args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox",
              "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"])


def open_app(ui: UI, route: str = "", timeout: float = 300) -> dict:
    """ページを開いて ready まで待つ。起動の時間（秒）と startup のログを返す。"""
    i = ui.mark()
    t = time.time()
    ui.page.goto(ui.base + (("#" + route) if route else ""))
    st = ui.wait_log("[GENPIN] startup", i, timeout)
    t_startup = time.time() - t
    ui.wait_log("[GENPIN] ready", i, 120)
    t_ready = time.time() - t
    ui.wait(1000)
    ui.semantics()
    info = {"startup_s": round(t_startup, 1), "ready_s": round(t_ready, 1), "startup": UI.log_json(st)}
    print("open", info, flush=True)
    return info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["e2e", "shots", "safety", "narrow", "timing", "ticker", "ukeharai", "juchu", "torikeshi",
                                       "custom"])
    ap.add_argument("--site", default=str(ROOT / "dist"))
    ap.add_argument("--out")
    ap.add_argument("--port", type=int, default=8841)
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=800)
    ap.add_argument("--profile", help="固定のプロファイル（既定は毎回新しい一時フォルダ）")
    ap.add_argument("--script")
    a = ap.parse_args()
    out = Path(a.out) if a.out else ROOT / "build" / "check" / a.what
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    srv = serve(Path(a.site), a.port)
    base = f"http://127.0.0.1:{a.port}/"
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import check_scenarios as S  # noqa: E402

    external, failed = [], []
    ok = True
    with sync_playwright() as p:
        profile = Path(a.profile) if a.profile else Path(tempfile.mkdtemp(prefix="genpin_check_"))
        ctx = launch(p, profile, a.width, a.height)
        ctx.on("request", lambda r: external.append(r.url) if not r.url.startswith((base, "data:", "blob:")) else None)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.on("response", lambda r: failed.append(f"{r.status} {r.url}") if r.status >= 400 else None)
        ui = UI(page, out, base)
        ui.facts["viewport"] = [a.width, a.height]
        try:
            if a.what == "custom":
                ns: dict = {"S": S}
                exec(Path(a.script).read_text(encoding="utf-8"), ns)
                ns["run"](ui)
            elif a.what == "timing":
                ctx = S.timing(ui, p, ctx, profile, lambda: launch(p, profile, a.width, a.height))
            else:
                getattr(S, a.what)(ui)
        except Exception as ex:  # noqa: BLE001
            ok = False
            import traceback

            traceback.print_exc()
            ui.facts["failed"] = repr(ex)
            try:
                ui.shot("failed", 300)
            except Exception:  # noqa: BLE001
                pass
        (out / "console.log").write_text("\n".join(ui.console), encoding="utf-8")
        crashed = [c for c in ui.console if "Error running app" in c or "SESSION_CRASHED" in c.upper()]
        summary = {"ok": ok, "facts": ui.facts, "external_requests": external, "http_errors": failed,
                   "crash_lines": crashed,
                   "errors": [c for c in ui.console if ("[GENPIN] unhandled" in c or "[GENPIN] build-error" in c
                                                         or "pageerror" in c or "Traceback" in c)][-30:]}
        (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({k: v for k, v in summary.items() if k != "facts"}, ensure_ascii=False, indent=1)[:3000])
        print("facts:", json.dumps(ui.facts, ensure_ascii=False)[:4000])
        try:
            ctx.close()
        except Exception:  # noqa: BLE001
            pass
    srv.shutdown()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
