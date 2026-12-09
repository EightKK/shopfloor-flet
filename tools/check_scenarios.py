"""tools/check_web.py のシナリオ。部品は表示されている文字（Flutter のセマンティクス）で探してクリックする。

e2e：初回起動（スキーマとサンプルデータ）→ 工程実績入力（JP1-0004821802：前処理→メッキ・膜厚選別→登録結果）
     → 在庫照会で新しいロット → 法人間出荷 → 利用者切替（法人B）→ 受入 → トレース照会で系譜
     → 分割1件（理由つき）→ 設計閲覧の7画面 → 設定でエクスポート→初期化→インポート。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from check_web import UI, open_app

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from genpin.schema import seed_zurashi  # noqa: E402  (標準ライブラリだけ)

# アプリは初回起動・初期化でサンプルの日付を今日に合わせて整数の週だけずらす（DESIGN_NOTES 208）。シナリオに書く伝票番号・
# 日付・月は seed.sql のもの（2026年11月）で書き、同じ変換（Z）でずらした後の値にして使う
SHUU = seed_zurashi.shuusuu(seed_zurashi.kyou_jst())


def Z(s: str) -> str:
    """seed.sql の伝票番号・日付・年月を、アプリが今日入れるサンプルの値にする。"""
    return seed_zurashi.zurasu(s, SHUU)


def tsuki(nengetsu: str) -> str:
    """seed.sql の年月 'YYYY-MM' を、ずらした後の「N月」にする。"""
    return f"{int(Z(nengetsu)[5:7])}月"

# ---------------------------------------------------------------------------
# 小道具
# ---------------------------------------------------------------------------


def tenkey(ui: UI, digits: str, wait: int = 250):
    """テンキー（1キー 96×62 前後）を文字で探して押す。"""
    for ch in digits:
        hits = [h for h in ui.find(ch, exact=True) if 70 <= h["w"] <= 120 and 45 <= h["h"] <= 75]
        if not hits:
            raise RuntimeError(f"tenkey {ch!r} not found")
        hits.sort(key=lambda h: (h["y"], h["x"]))
        h = hits[-1]
        ui.click(h["x"] + h["w"] / 2, h["y"] + h["h"] / 2, wait)


def plus(ui: UI, row: int, times: int, wait: int = 180):
    """理由の行（上から row 番目）の「＋」を times 回押す。"""
    hits = sorted(ui.find("＋", exact=True), key=lambda h: h["y"])
    h = hits[row]
    for _ in range(times):
        ui.click(h["x"] + h["w"] / 2, h["y"] + h["h"] / 2, wait)


def focus_scan(ui: UI):
    """スキャン欄にフォーカスを戻す（「一覧」ボタンの左隣の欄をクリック）。"""
    k = sorted(ui.find("一覧", exact=True), key=lambda h: h["y"])
    if not k:
        raise RuntimeError("scan field (一覧) not found")
    h = k[0]
    ui.click(h["x"] - 80, h["y"] + h["h"] / 2, 300)


def last_json(ui: UI, needle: str, start: int = 0):
    lines = ui.logs(needle, start)
    return UI.log_json(lines[-1]) if lines else None


def switch_user(ui: UI, login: str, area_cd: str):
    """上部バー右の利用者を押し、利用者と作業区を選んで切り替える。"""
    w = ui.page.viewport_size["width"]
    top = [h for h in ui.find("") if h["y"] < 50 and h["x"] > w * 0.55 and h["h"] < 56]
    top.sort(key=lambda h: -(h["w"] * h["h"]))
    h = top[0]
    ui.click(h["x"] + h["w"] / 2, h["y"] + h["h"] / 2, 1500)
    vh = ui.page.viewport_size["height"]
    for _ in range(4):   # 利用者が増えて一覧の下の端にかかる行は、押せる位置まで送る
        hits = ui.find(login)
        if not hits or hits[0]["y"] + hits[0]["h"] < vh - 200:
            break
        ui.page.mouse.move(hits[0]["x"] + hits[0]["w"] / 2, vh / 2)   # 利用者の一覧の列の上で送る
        ui.page.mouse.wheel(0, 160)
        ui.wait(500)
    ui.click_text(login)
    ui.click_text(area_cd)
    i = ui.mark()
    ui.click_text("切り替える" if ui.has("切り替える", exact=True) else "Switch", exact=True)   # 英語表示の利用者のとき Switch
    ui.wait_log("[GENPIN] screen", i)
    ui.wait(1200)
    ui.semantics()


# ---------------------------------------------------------------------------
# 工程実績入力の通し
# ---------------------------------------------------------------------------


def koutei_flow(ui: UI):
    ui.go("/koutei-jisseki", settle=1500)
    ui.shot("koutei_list")
    # ---- 前処理（良品496・不良4） ----
    ln = ui.scan("JP1-0004821802", "[GENPIN] lot")
    ui.shot("koutei_p_open")
    ui.act("[GENPIN] kaishi", lambda: ui.click_text("開始", exact=True, pick="right"))
    ui.click_text("不良", exact=True, pick="right", wait=1200)
    plus(ui, 0, 3)
    plus(ui, 1, 1)
    ui.shot("koutei_p_furyou_dialog")
    ui.act("[GENPIN] furyou", lambda: ui.click_text("登録", exact=True, pick="bottom"))
    ui.shot("koutei_p_working")
    ui.click_text("完了入力", pick="right", wait=1500)
    tenkey(ui, "496")
    ui.shot("koutei_p_kanryou")
    ln = ui.act("[GENPIN] kanryou", lambda: ui.click_text("完了を登録", exact=True), settle=1500)
    ui.facts["maeshori_kanryou"] = ln.split("[GENPIN] ", 1)[1][:300]
    ui.shot("koutei_p_result")
    # ---- メッキ・膜厚選別（装置・作業者・部材4点・中断と再開、ランクA 300・B 170・不良26） ----
    ui.scan("JP1-0004821802", "[GENPIN] lot")
    ui.shot("koutei_m_open")
    i = ui.mark()
    ui.type("CL-120-02", wait=1500)            # 型式違いの装置（赤）
    ui.facts["souchi_ng_shown"] = ui.has("この装置は使えません")
    ui.shot("koutei_m_souchi_ng")
    ui.scan("PL-300-07", "[GENPIN] souchi")
    ui.act("[GENPIN] kaishi", lambda: ui.click_text("開始", exact=True, pick="right"))
    ui.scan("S1002", "[GENPIN] sagyousha")
    for no in ["JP1-0004790301", "JP1-0004790355"]:
        ui.scan(no, "[GENPIN] buzai")
    ui.scan("JP1-0004790455", "[GENPIN] buzai-ng")
    ui.shot("koutei_m_buzai_ng")
    for no in ["JP1-0004790356", "JP1-0004790461", "JP1-0004790268"]:
        ui.scan(no, "[GENPIN] buzai")
    ui.shot("koutei_m_buzai_all")
    ui.click_text("中断", exact=True, pick="right", wait=1200)
    ui.act("[GENPIN] chuudan", lambda: ui.click_text("休憩", exact=True))
    ui.act("[GENPIN] saikai", lambda: ui.click_text("再開", exact=True, pick="right"))
    ui.click_text("完了入力", pick="right", wait=1500)
    tenkey(ui, "300")                           # 最初の項目（ランクA）
    ui.click_text("不良", within=(0, 100, 500, 800), wait=900)  # 左の欄（左ナビを開いていると右に寄る）
    plus(ui, 0, 20, 120)                        # 膜厚不足
    plus(ui, 1, 6, 120)                         # めっきムラ
    ui.shot("koutei_m_kanryou_furyou")
    ui.click_text("ランクB", within=(0, 100, 500, 800), wait=900)  # 左の欄（左ナビを開いていると右に寄る）
    ui.click_text("残り全部", wait=900)
    ui.shot("koutei_m_kanryou")
    ln = ui.act("[GENPIN] kanryou", lambda: ui.click_text("完了を登録", exact=True), settle=1800)
    ui.facts["mekki_kanryou"] = ln.split("[GENPIN] ", 1)[1][:400]
    ui.shot("koutei_m_result")
    ln = ui.act("[GENPIN] ikisaki", lambda: ui.click_text("追加膜厚測定"), timeout=30)
    ui.facts["ikisaki"] = ln.split("[GENPIN] ", 1)[1][:200]
    ui.shot("koutei_m_result_ikisaki")
    return ln


# ---------------------------------------------------------------------------
# 在庫照会 → 移動 → 受入 → トレース
# ---------------------------------------------------------------------------


def zaiko_step(ui: UI, no: str = "JP1-0004821804", itm: str = "SEMI-2040"):
    """在庫照会で品目を絞り、集計の行を選んでロット明細に新しいロットが出ること。明細から トレース照会 へ。"""
    ui.go(f"/zaiko?itm={itm}&kyoten=JP1", needle="[GENPIN] r2a-zaiko")
    ui.shot("zaiko_filtered")
    found = False
    rows = sorted([h for h in ui.find("仕掛中") if h["h"] < 80], key=lambda h: h["y"])
    for h in rows:
        i = ui.mark()
        ui.click(h["x"] + h["w"] / 2, h["y"] + h["h"] / 2, 300)
        ui.wait_log("[GENPIN] r2a-meisai", i, 30)
        ui.wait(900)
        if ui.has(no[-4:]):
            found = True
            break
    ui.facts["zaiko_new_lot_visible"] = found
    ui.shot("zaiko_meisai")
    if not found:
        raise RuntimeError(f"{no} not in zaiko meisai")
    ui.click_text(no, wait=900)
    ui.shot("zaiko_lot_selected")
    ln = ui.act("[GENPIN] trace-graph", lambda: ui.click_text("トレース照会", exact=True, pick="bottom"), timeout=60,
                settle=2000)
    t = last_json(ui, "[GENPIN] trace ")
    ui.facts["zaiko_to_trace"] = t
    ui.shot("zaiko_to_trace")


def idou_houjinnai(ui: UI, no: str = "JP1-0004821804"):
    """法人内移動 JP1 → JP2（新しいロット）→ JP2 の担当に切り替えて到着。"""
    ui.go("/idou", needle="[GENPIN] idou-list")
    ui.click_text("新規（出発を登録）")
    ui.click_text("法人内移動")
    ui.click_text("JP2　第二工場")
    ui.scan(no, "[GENPIN] idou-tsumi")
    ui.shot("idou_new_loaded")
    ln = ui.act("[GENPIN] idou-shuppatsu", lambda: ui.click_text("出発を登録", pick="bottom"), settle=1500)
    dno = UI.log_json(ln)["denpyou_nos"][0]
    ui.facts["idou_houjinnai_denpyou"] = dno
    ui.shot("idou_shuppatsu_result")
    switch_user(ui, "takahashi", "KK1")
    ui.go("/idou", needle="[GENPIN] idou-list")
    ui.click_text(dno)
    ui.shot("idou_detail_jp2")
    ui.click_text("到着を登録")
    ln = ui.act("[GENPIN] idou-receive", lambda: ui.click_text("到着を登録", exact=True, pick="bottom"), settle=1500)
    ui.facts["idou_houjinnai_touchaku"] = ln.split("[GENPIN] ", 1)[1][:300]
    ui.shot("idou_touchaku_result")


def idou_houjinkan(ui: UI, no: str = "JP1-0004821772"):
    """法人間出荷（JP2 → タイ法人B）→ 法人Bの担当に切り替えて受入 → トレース照会（法人をまたぐ系譜）。"""
    ui.go("/idou", needle="[GENPIN] idou-list")
    ui.click_text("新規（出発を登録）")
    ui.click_text("法人間出荷")
    ui.scan(no, "[GENPIN] idou-tsumi")
    hits = [h for h in ui.find("") if h["label"] == "" and 40 <= h["h"] <= 60 and h["w"] >= 250 and h["x"] < 620]
    if hits:   # 相手伝票番号（左の欄の入力）
        h = sorted(hits, key=lambda h: -h["y"])[0]
        ui.click(h["x"] + h["w"] / 2, h["y"] + h["h"] / 2, 400)
        ui.type("TH-PO-26-0999", enter=False)
    ui.shot("houjinkan_new_loaded")
    ln = ui.act("[GENPIN] idou-shuppatsu", lambda: ui.click_text("出発を登録", pick="bottom"), settle=1500)
    sno = UI.log_json(ln)["denpyou_nos"][0]
    ui.facts["houjinkan_shukka"] = sno
    ui.shot("houjinkan_shuppatsu_result")
    switch_user(ui, "somchai", "AS1")
    ui.go("/idou", needle="[GENPIN] idou-list")
    ui.click_text(sno)
    ui.shot("houjinkan_detail_B")
    # タイの利用者は英語表示（サンプルの表示言語。DESIGN_NOTES 65）。ボタンは英語名で探す
    btn = "Register receipt" if ui.has("Register receipt") else "受入を登録"
    ui.facts["houjinkan_lang_en"] = btn != "受入を登録"
    ui.click_text(btn)
    ui.shot("houjinkan_ukeire_dialog")
    ln = ui.act("[GENPIN] idou-receive", lambda: ui.click_text(btn, exact=True, pick="bottom"), settle=1500)
    r = UI.log_json(ln)
    ui.facts["houjinkan_ukeire"] = r
    ui.shot("houjinkan_ukeire_result")
    i = ui.mark()
    ui.click_text("トレース照会で見る" if ui.has("トレース照会で見る") else "Open in traceability", pick="bottom")   # 英語表示の利用者
    t = UI.log_json(ui.wait_log("[GENPIN] trace ", i, 60))
    ui.wait_log("[GENPIN] trace-graph", i, 60)
    ui.facts["houjinkan_trace"] = t
    ui.shot("houjinkan_trace", 2500)
    return r, t


# ---------------------------------------------------------------------------
# 分割（工程実績入力の「一部だけ処理」から）・在庫照会 → 分割
# ---------------------------------------------------------------------------


def bunkatsu_step(ui: UI, no: str = "JP1-0004821810", kiri: str = "100"):
    ui.go("/koutei-jisseki", settle=1200)
    ui.scan(no, "[GENPIN] lot")
    ui.click_text("その他", exact=True, pick="right", wait=1200)
    ln = ui.act("[GENPIN] r2a-moto", lambda: ui.click_text("一部だけ処理"), timeout=60, settle=1500)
    ui.facts["koutei_to_bunkatsu"] = ln.split("[GENPIN] ", 1)[1]
    ui.shot("bunkatsu_open_from_koutei")
    ui.click_text("サンプル抜き取り", exact=True, wait=700)
    tenkey(ui, kiri)
    ui.shot("bunkatsu_input")
    ln = ui.act("[GENPIN] r2a-bunkatsu", lambda: ui.click_text("分割して現品票を発行", exact=True), settle=1800)
    ui.facts["bunkatsu"] = ln.split("[GENPIN] ", 1)[1]
    ui.facts["bunkatsu_riyuu_shown"] = ui.has("サンプル抜き取り")
    ui.shot("bunkatsu_result")
    # 統合の画面（理由の選択つき）を開いて撮るだけ
    ui.click_text("統合", exact=True, pick="top", wait=1200)
    ui.shot("tougou_empty")


def zaiko_to_bunkatsu(ui: UI, itm: str = "SEMI-2030"):
    """在庫照会でロットを選び「分割・統合」→ 分割の画面がそのロットで開くこと。"""
    ui.go(f"/zaiko?itm={itm}&kyoten=JP1", needle="[GENPIN] r2a-zaiko")
    rows = sorted([h for h in ui.find("仕掛中") if h["h"] < 80], key=lambda h: h["y"])
    h = rows[0]
    i = ui.mark()
    ui.click(h["x"] + h["w"] / 2, h["y"] + h["h"] / 2, 300)
    ui.wait_log("[GENPIN] r2a-meisai", i, 30)
    ui.wait(900)
    lots = sorted([h for h in ui.find("JP1-") if h["h"] < 70 and h["label"].startswith("JP1-")], key=lambda h: h["y"])
    no = lots[0]["label"].split()[0]
    ui.click_text(no, wait=900)
    ln = ui.act("[GENPIN] r2a-moto", lambda: ui.click_text("分割・統合", exact=True, pick="bottom"), settle=1500)
    ui.facts["zaiko_to_bunkatsu"] = {"selected": no, "opened": ln.split("[GENPIN] ", 1)[1]}
    if no not in ln:
        raise RuntimeError(f"zaiko -> bunkatsu opened another lot: {ln}")
    ui.shot("bunkatsu_open_from_zaiko")


# ---------------------------------------------------------------------------
# 設計閲覧・設定
# ---------------------------------------------------------------------------

DOC_TABS = [("home", "入口"), ("overview", "システム概要"), ("functions", "機能一覧"), ("glossary", "用語集"),
            ("bpmn", "業務フロー"), ("concept", "概念データモデル"), ("er", "ER図・テーブル定義")]


def docs_step(ui: UI, shots: bool = True):
    opened = []
    for key, name in DOC_TABS:
        ln = ui.go(f"/sekkei?tab={key}", settle=2500)
        opened.append(key)
        if shots:
            ui.shot(f"sekkei_{key}", 1500)
    ui.facts["sekkei_tabs_opened"] = opened
    # 機能一覧 → 各画面（実装済みの画面へのリンク）
    ui.go("/sekkei?tab=functions", settle=2000)
    links = []
    for name in ["マスタ保守を開く", "現品票発行を開く", "工程実績入力を開く"]:   # マスタ系の機能はマスタ保守を指す
        ui.go("/sekkei?tab=functions", settle=2000)
        ui.scroll_to(name)
        ln = ui.act("[GENPIN] screen", lambda: ui.click_text(name), settle=1200)
        links.append([name, UI.log_json(ln)["route"]])
    ui.facts["functions_links"] = links


def settei_step(ui: UI, probe: str = "JP1-0004821804"):
    """エクスポート（ダウンロード）→ 初期化（probe のロットが無くなる）→ インポート（probe が戻る）。"""
    page = ui.page
    ui.go("/settei")
    ui.shot("settei")
    with page.expect_download(timeout=90000) as dl:
        ui.click_text("エクスポート", exact=True)
    d = dl.value
    path = ui.out / d.suggested_filename
    d.save_as(str(path))
    ui.facts["export"] = {"name": d.suggested_filename, "bytes": path.stat().st_size}
    ui.wait(1500)
    ui.click_text("初期化", exact=True, pick="largest", wait=1200)
    ln = ui.act("[GENPIN] reset-done", lambda: ui.click_text("初期化する", exact=True), timeout=240, settle=1500)
    ui.shot("settei_after_reset")
    ui.facts["after_reset_probe"] = probe_lot(ui, probe)
    ui.go("/settei")
    i = ui.mark()
    with page.expect_file_chooser(timeout=30000) as fc:
        ui.click_text("インポート", exact=True)
    fc.value.set_files(str(path))
    ui.wait_log("[GENPIN] import-picked", i, 60)
    ui.wait(1000)
    ui.click_text("置き換える", exact=True, wait=500)
    ln = ui.wait_log("[GENPIN] import-done", i, 240)
    ui.facts["import_done"] = ln.split("[GENPIN] ", 1)[1]
    ui.wait(1500)
    ui.shot("settei_after_import")
    ui.facts["after_import_probe"] = probe_lot(ui, probe)


def probe_lot(ui: UI, no: str) -> str:
    """工程実績入力でロットを読んでみる（'found' / 'not found'）。"""
    ui.go("/koutei-jisseki", settle=1000)
    i = ui.mark()
    ui.type(no, wait=100)
    t = time.time()
    while time.time() - t < 30:
        if ui.logs("[GENPIN] lot ", i):
            return "found"
        if any("見つかりません" in c for c in ui.logs("[GENPIN] notify", i)) or ui.has("見つかりません"):
            return "not found"
        ui.wait(300)
    return "unknown"


# ---------------------------------------------------------------------------
# 通し
# ---------------------------------------------------------------------------


def zurashi_check(ui: UI):
    """初回起動でサンプルの日付をずらした週数（起動ログ seed-zurashi）が、シナリオが見込む週数と同じこと。"""
    ln = ui.logs("[GENPIN] seed-zurashi")
    got = UI.log_json(ln[-1]) if ln else None
    ui.facts["seed_zurashi"] = {"expected_shuu": SHUU, "log": got}
    if not got or got.get("shuu") != SHUU:
        raise RuntimeError(f"seed-zurashi: expected {SHUU} weeks, log {got}")


def e2e(ui: UI):
    ui.facts["first_open"] = open_app(ui)
    zurashi_check(ui)
    ui.shot("home")
    koutei_flow(ui)
    zaiko_step(ui)
    idou_houjinnai(ui)
    idou_houjinkan(ui)
    switch_user(ui, "takahashi", "PL1")
    bunkatsu_step(ui)
    zaiko_to_bunkatsu(ui)
    docs_step(ui, shots=False)
    settei_step(ui)
    ui.facts["e2e"] = "completed"


# ---------------------------------------------------------------------------
# 例外の受け皿（#/_shindan）
# ---------------------------------------------------------------------------

SAFETY_BUTTONS = [("部品のボタンで例外", "unhandled"), ("部品のボタンで例外（async）", "unhandled"),
                  ("直接の on_click で例外", "unhandled"), ("別タスクで例外（spawn）", "unhandled"),
                  ("別タスクで例外（ensure_future）", "unhandled"), ("業務エラー", "gyoumu-error"),
                  ("大きさの通知で例外", "unhandled")]


def safety(ui: UI):
    open_app(ui)
    ui.go("/_shindan")
    ui.shot("shindan")
    res = []
    n_ok = 0
    for label, kind in SAFETY_BUTTONS:
        i = ui.mark()
        ui.click_text(label, exact=True, wait=300)
        try:
            ln = ui.wait_log(f"[GENPIN] {kind}", i, 20)
            notified = bool(ui.logs("[GENPIN] notify error", i) or ui.logs("[GENPIN] notify warn", i))
        except TimeoutError:
            ln, notified = None, False
        ui.wait(500)
        if label == "部品のボタンで例外":
            ui.shot("shindan_after_exception", 300)
        # まだ動いているか（ボタンが反応して数が増える）
        j = ui.mark()
        ui.click_text("生きている確認", exact=True, wait=200)
        try:
            ui.wait_log("[GENPIN] shindan-ok", j, 15)
            n_ok += 1
            alive = True
        except TimeoutError:
            alive = False
        crashed = ui.has("Error running app")   # flet がセッションを落としたときの画面（受け皿が無いとこうなる）
        alive = alive and not crashed
        res.append({"button": label, "caught": bool(ln), "notified": notified, "alive_after": alive,
                    "log": (ln or "").split("[GENPIN] ", 1)[-1][:120]})
        print(res[-1], flush=True)
    # on_change（入力欄に1文字）
    h = ui.find("直接の on_click で例外", exact=True)[0]     # 入力欄はその右隣（幅300）
    i = ui.mark()
    ui.click(h["x"] + h["w"] + 10 + 150, h["y"] + h["h"] / 2, 300)
    ui.type("a", enter=False, wait=300)
    try:
        ln = ui.wait_log("[GENPIN] unhandled", i, 20)
    except TimeoutError:
        ln = None
    j = ui.mark()
    ui.click_text("生きている確認", exact=True, wait=200)
    try:
        ui.wait_log("[GENPIN] shindan-ok", j, 15)
        alive = True
    except TimeoutError:
        alive = False
    res.append({"button": "on_change", "caught": bool(ln), "alive_after": alive,
                "log": (ln or "").split("[GENPIN] ", 1)[-1][:120]})
    ui.shot("shindan_end")
    # ほかの画面へ移れる（アプリ全体が止まっていない）
    ui.go("/koutei-jisseki")
    ui.facts["safety"] = res
    ui.facts["safety_all_ok"] = all(r["caught"] and r["alive_after"] for r in res)
    ui.facts["error_running_app_seen"] = any("Error running app" in c for c in ui.console)
    ui.shot("after_safety_koutei")


# ---------------------------------------------------------------------------
# 経過時間の自動更新（約75秒待つ）
# ---------------------------------------------------------------------------


def ticker(ui: UI, no: str = "JP1-0004821802"):
    open_app(ui)
    ui.go("/koutei-jisseki", settle=1200)
    ui.scan(no, "[GENPIN] lot")
    ui.act("[GENPIN] kaishi", lambda: ui.click_text("開始", exact=True, pick="right"))
    ui.shot("ticker_0")
    i = ui.mark()
    t0 = time.time()
    ln = ui.wait_log("[GENPIN] keika-tick", i, 100)
    ui.facts["ticker_first"] = {"after_s": round(time.time() - t0, 1), "log": ln.split("[GENPIN] ", 1)[1]}
    ui.shot("ticker_1", 300)
    i = ui.mark()
    ln = ui.wait_log("[GENPIN] keika-tick", i, 100)
    ui.facts["ticker_second"] = {"after_s": round(time.time() - t0, 1), "log": ln.split("[GENPIN] ", 1)[1]}
    # 画面を離れたら止まる（次の1分にログが出ない）
    ui.go("/zaiko")
    i = ui.mark()
    ui.wait(70000)
    ui.facts["ticker_after_leave"] = len(ui.logs("[GENPIN] keika-tick", i))


# ---------------------------------------------------------------------------
# スクリーンショット（主要な画面。docs/screenshots に置く）
# ---------------------------------------------------------------------------


def shots(ui: UI):
    """全部（前半＋後半）。"""
    shots_a(ui)
    shots_b(ui)


def shots_a(ui: UI):
    """初回起動から主要な画面を撮る（工程実績入力は通しの一部を操作して作業中・完了入力・登録結果も撮る）。"""
    ui.facts["first_open"] = open_app(ui)
    ui.shot("home")
    ui.go("/genpinhyo-hakkou")
    ui.shot("genpinhyo_hakkou")
    ui.go("/koutei-jisseki", settle=1500)
    ui.shot("koutei_jisseki_list")
    ui.scan("JP1-0004821802", "[GENPIN] lot")
    ui.shot("koutei_jisseki_open")
    ui.act("[GENPIN] kaishi", lambda: ui.click_text("開始", exact=True, pick="right"))
    ui.click_text("不良", exact=True, pick="right", wait=1200)
    plus(ui, 0, 3)
    plus(ui, 1, 1)
    ui.shot("koutei_jisseki_furyou")
    ui.act("[GENPIN] furyou", lambda: ui.click_text("登録", exact=True, pick="bottom"))
    ui.shot("koutei_jisseki_working")
    ui.click_text("完了入力", pick="right", wait=1500)
    tenkey(ui, "496")
    ui.shot("koutei_jisseki_kanryou")
    ui.act("[GENPIN] kanryou", lambda: ui.click_text("完了を登録", exact=True), settle=1500)
    ui.shot("koutei_jisseki_result")
    ui.go("/koutei-jisseki", settle=1200)
    ui.scan("JP1-0004821771", "[GENPIN] lot")      # 不良ロット：見せるのは最も重要な1つ（不合格）
    ui.shot("koutei_jisseki_furyou_lot")
    ui.go("/bunkatsu-tougou?no=JP1-0004821810", needle="[GENPIN] r2a-moto")
    ui.click_text("サンプル抜き取り", exact=True, wait=600)
    tenkey(ui, "100")
    ui.shot("bunkatsu")
    ui.go("/bunkatsu-tougou?mode=tougou")
    ui.scan("JP1-0004821814", "[GENPIN] r2a-tougou-add")
    ui.scan("JP1-0004821816", "[GENPIN] r2a-tougou-add")
    ui.click_text("出荷単位調整", exact=True, wait=600)
    ui.shot("tougou")
    for v, name in [(0, "zaiko_ichiran"), (1, "zaiko_koutei_betsu"), (4, "zaiko_keika_tairyuu"), (5, "zaiko_ukeharai")]:
        ui.go(f"/zaiko?view={v}", needle="[GENPIN] r2a-zaiko")
        ui.shot(name)
    ui.go("/idou", needle="[GENPIN] idou-list")
    ui.shot("idou_list")


def shots_b(ui: UI):
    """shots の後半（移動の新規から）。前半と同じプロファイルで続ける（--profile）。"""
    ui.go("/idou", needle="[GENPIN] idou-list")
    ui.click_text("新規（出発を登録）")
    ui.scan("JP1-0004821808", "[GENPIN] idou-tsumi")
    ui.shot("idou_new")
    ui.go("/trace?genpinhyo_no=JP1-0004821780", needle="[GENPIN] trace-graph", settle=2500)
    ui.shot("trace_koukou")
    ui.go("/master?tab=bop", needle="[GENPIN] screen", settle=1500)
    ui.shot("master_bop")
    ui.go("/master?tab=hinmoku", needle="[GENPIN] screen", settle=1500)
    ui.shot("master_hinmoku")
    kousei_step(ui)
    for key in ["functions", "bpmn", "er"]:
        ui.go(f"/sekkei?tab={key}", settle=3000)
        ui.shot(f"sekkei_{key}")
    ui.go("/settei")
    ui.shot("settei")
    switch_user_dialog_only(ui)
    ui.shot("user_dialog")


def kousei_step(ui: UI, shots: bool = True):
    """製品構成（BOM・BOP）：一覧 → 製品の構成（工程を選ぶ・部材表）→ 工程グループ → 作成中の版に工程グループを足す。"""
    shot = ui.shot if shots else (lambda *a, **k: None)
    ui.go("/kousei", needle="[GENPIN] kousei-load", settle=1500)
    shot("kousei_ichiran")
    ui.act("[GENPIN] kousei-view", lambda: ui.click_text("構成を開く", exact=True, pick="top"))
    ui.click_text("承認済", pick="top", wait=1200)                 # 製品の切替ボタン（版・状態つき）
    ui.act("[GENPIN] kousei-view", lambda: ui.click_text("FG-7310-A　製品"))   # 外注のリード加工を通る製品（タイ側 TH-7310 A の名前にも FG-7310-A が入るので品目コード＋全角空白＋名で絞る）
    ui.act("[GENPIN] kousei-pick", lambda: ui.click_text("リード加工", pick="bottom"))   # 既定の並び（逆順）は最後の工程が上
    shot("kousei_seihin")
    ui.click_text("部材表", exact=True, wait=1200)
    shot("kousei_buzai")
    ui.go("/kousei?view=group", needle="[GENPIN] kousei-load", settle=1500)
    shot("kousei_group")
    bops = last_json(ui, "[GENPIN] kousei-load")["bops"]
    ui.go("/kousei?view=seihin", needle="[GENPIN] kousei-load", settle=1200)
    ui.click_text("承認済", pick="top", wait=1200)                 # 製品の切替ボタン（版・状態つき）
    ui.act("[GENPIN] kousei-view", lambda: ui.click_text("版3 作成中"))   # 選ぶダイアログの副行「法人A　版3 作成中」（版と状態の間は半角空白）
    ui.act("[GENPIN] kousei-form", lambda: ui.click_text("工程グループを足す"))
    ui.click_text("選ぶ", exact=True, pick="top", wait=1200)
    ui.click_text("G-KK", wait=1200)
    shot("kousei_form")
    ui.act("[GENPIN] kousei-hozon", lambda: ui.click_text("保存", exact=True), settle=1500)
    shot("kousei_hozon")
    ui.facts["kousei"] = {"bops": bops, "tsuika": ui.has("この工程グループを外す")}


def switch_user_dialog_only(ui: UI):
    w = ui.page.viewport_size["width"]
    top = [h for h in ui.find("") if h["y"] < 50 and h["x"] > w * 0.55 and h["h"] < 56]
    top.sort(key=lambda h: -(h["w"] * h["h"]))
    h = top[0]
    ui.click(h["x"] + h["w"] / 2, h["y"] + h["h"] / 2, 1500)


def narrow(ui: UI):
    """狭い画面（--width 960 --height 768 など）で主な画面を撮る。"""
    open_app(ui)
    for route, name, needle in [("/", "home", "[GENPIN] screen"), ("/kousei", "kousei_ichiran", "[GENPIN] kousei-load"),
                                ("/kousei?view=seihin", "kousei_seihin", "[GENPIN] kousei-load"),
                                ("/koutei-jisseki", "koutei_list", "[GENPIN] screen")]:
        ui.go(route, needle=needle)
        ui.shot(name)
    ui.scan("JP1-0004821802", "[GENPIN] lot")
    ui.shot("koutei_open")
    ui.act("[GENPIN] kaishi", lambda: ui.click_text("開始", exact=True, pick="right"))
    ui.click_text("完了入力", pick="right", wait=1500)
    ui.shot("koutei_kanryou")
    ui.click_text("戻る", exact=True, wait=1200)
    ui.go("/bunkatsu-tougou?no=JP1-0004821810", needle="[GENPIN] r2a-moto")
    ui.shot("bunkatsu")
    ui.go("/bunkatsu-tougou?mode=tougou")
    ui.shot("tougou")
    ui.go("/genpinhyo-hakkou")
    ui.shot("hakkou")
    for v in (0, 4, 5):
        ui.go(f"/zaiko?view={v}", needle="[GENPIN] r2a-zaiko")
        ui.shot(f"zaiko_{v}")
    ui.go("/idou", needle="[GENPIN] idou-list")
    ui.shot("idou")
    ui.click_text("新規（出発を登録）")
    ui.shot("idou_new")
    ui.go("/trace?genpinhyo_no=JP1-0004821780", needle="[GENPIN] trace-graph", settle=2500)
    ui.shot("trace")
    ui.go("/master?tab=bop")
    ui.shot("master")
    ui.go("/sekkei?tab=functions", settle=2500)
    ui.shot("sekkei")
    ui.go("/settei")
    ui.shot("settei")


def yoko_okuri(ui: UI, name: str):
    """受払表の数の列を横に送って撮る（左の固定列「品目」「拠点・工程」が残り、右の列が見えること）。"""
    h = ui.find("期首残", exact=True)
    if not h:
        ui.facts[name] = {"error": "期首残 not found"}
        return
    x, y = h[0]["x"] + h[0]["w"] / 2, h[0]["y"] + 60
    before = h[0]["x"]
    ui.page.mouse.move(x, y)
    ui.page.mouse.wheel(1600, 0)
    ui.wait(900)
    h2 = ui.find("期首残", exact=True)
    hin = ui.find("品目", exact=True)
    ui.facts[name] = {"kishu_x_before": round(before), "kishu_x_after": round(h2[0]["x"]) if h2 else None,
                      "hinmoku_visible": bool(hin), "hinmoku_x": round(hin[0]["x"]) if hin else None,
                      "kimatsu_visible": ui.has("期末残")}
    ui.shot(name)
    ui.page.mouse.move(x, y)
    ui.page.mouse.wheel(-3200, 0)
    ui.wait(600)


def ukeharai(ui: UI):
    """在庫照会の受払：数量（作業者）→ 行の明細 → 原価の担当（鈴木）で金額・締めの帯 → 金額の明細 → SAP Fiori風。
    --width 960 --height 768 でも撮る（表は横に送れ、画面は崩れないこと）。"""
    open_app(ui, "/zaiko?view=5")
    ui.wait_log("[GENPIN] ukeharai", 0)
    ui.wait(1500)
    ui.semantics()
    ui.facts["ukeharai_suuryou"] = last_json(ui, "[GENPIN] ukeharai {")
    ui.facts["ukeharai_kingaku_toggle_operator"] = ui.has("金額", exact=True)
    ui.shot("ukeharai_suuryou")
    yoko_okuri(ui, "ukeharai_suuryou_yoko")
    ui.act("[GENPIN] ukeharai-meisai", lambda: ui.click_text("溶接", pick="top"))
    ui.shot("ukeharai_meisai")
    switch_user(ui, "suzuki", "PL1")
    ui.go("/zaiko?view=5", needle="[GENPIN] ukeharai")
    ui.act("[GENPIN] ukeharai {", lambda: ui.click_text("金額", exact=True, pick="top"), settle=1500)
    ui.facts["ukeharai_kingaku"] = last_json(ui, "[GENPIN] ukeharai {")
    ui.facts["ukeharai_shime_button"] = ui.has(f"{tsuki('2026-11')}を締める") or ui.has(f"{tsuki('2026-12')}を締める")
    ui.shot("ukeharai_kingaku")
    yoko_okuri(ui, "ukeharai_kingaku_yoko")
    ui.act("[GENPIN] ukeharai-meisai", lambda: ui.click_text("溶接", pick="top"))
    ui.shot("ukeharai_kingaku_meisai")
    ui.go("/settei")
    ui.act("[GENPIN] screen", lambda: ui.click_text("SAP Fiori風", exact=True), settle=2000)
    ui.go("/zaiko?view=5&uh=kingaku", needle="[GENPIN] ukeharai", settle=1500)
    ui.shot("ukeharai_fiori")
    yoko_okuri(ui, "ukeharai_fiori_yoko")
    ui.act("[GENPIN] ukeharai-meisai", lambda: ui.click_text("溶接", pick="top"))
    ui.shot("ukeharai_fiori_meisai")
    ui.go("/settei")
    ui.act("[GENPIN] screen", lambda: ui.click_text("SmartCraft風", exact=True), settle=2000)
    ui.go("/zaiko?view=5&uh=kingaku", needle="[GENPIN] ukeharai", settle=1500)
    ui.shot("ukeharai_smartcraft")
    yoko_okuri(ui, "ukeharai_smartcraft_yoko")


def juchu(ui: UI):
    """受注（DESIGN_NOTES 133〜）：営業（渡辺）で一覧（警告の札）→ 未引当の受注（タイ子会社 FG-7310-A 30）の詳細 → 行の
    「引当を選ぶ」→ 引き当てる → 出荷準備 → 倉庫でピッキング（管理者）→ 新しい受注 → 取込（テンプレートをそのまま）
    → 管理のアラート → 在庫照会の引当の列 → SAP Fiori風・SmartCraft風・SmartHR風。--width 960 --height 768 でも撮る。"""
    import tempfile
    from pathlib import Path

    open_app(ui, "/juchu")
    ui.wait_log("[GENPIN] juchu {", 0)
    switch_user(ui, "watanabe", "PL1")
    ui.go("/juchu", needle="[GENPIN] juchu {")
    ui.facts["juchu_list"] = last_json(ui, "[GENPIN] juchu {")
    ui.shot("juchu_list")
    no = Z("SO-JP1-261126-0003")   # TH-PO-26-0470（グループ法人、未引当）
    ui.facts["seed_zurashi"] = {"kyou": seed_zurashi.kyou_jst().isoformat(), "shuu": SHUU, "juchu_no": no}
    ui.act("[GENPIN] juchu-shousai", lambda: ui.click_text(no))
    ui.shot("juchu_detail")
    ui.act("[GENPIN] juchu-gyou", lambda: ui.click_text("1　FG-7310-A"))
    ui.act("[GENPIN] juchu-kouho", lambda: ui.click_text("引当を選ぶ", exact=True))
    ui.facts["juchu_kouho"] = last_json(ui, "[GENPIN] juchu-kouho")
    ui.scroll_to("引き当てる")
    ui.shot("juchu_hikiate_sentaku")
    ui.act("[GENPIN] juchu-hikiate", lambda: ui.click_text("引き当てる", exact=True, pick="bottom"))
    ui.facts["juchu_hikiate"] = last_json(ui, "[GENPIN] juchu-hikiate")
    ui.shot("juchu_hikiate_kekka")
    ui.page.mouse.move(760, 400)
    ui.page.mouse.wheel(0, -3000)
    ui.wait(500)
    ui.click_text("出荷準備", exact=True, pick="top")
    ui.shot("juchu_junbi_dialog")
    ui.act("[GENPIN] juchu-junbi", lambda: ui.click_text("出荷準備する", exact=True))
    ui.facts["juchu_junbi"] = last_json(ui, "[GENPIN] juchu-junbi")
    ui.shot("juchu_junbi_kekka")
    shukka_no = ui.facts["juchu_junbi"]["shukka_no"]
    # 倉庫の人（管理者）でピッキングへ
    switch_user(ui, "admin", "PL1")
    ui.go(f"/juchu?no={no}")
    ui.scroll_to("倉庫で開く")
    ui.act("[GENPIN] souko-junbi", lambda: ui.click_text("倉庫で開く", pick="bottom"), settle=1500)
    ui.facts["souko_juchu_no"] = ui.has(no)
    ui.shot("souko_juchu_junbi")
    # 新しい受注
    switch_user(ui, "watanabe", "PL1")
    ui.go("/juchu", needle="[GENPIN] juchu {")
    ui.act("[GENPIN] juchu-new", lambda: ui.click_text("新しい受注", exact=True))
    ui.click_text("受注先を選ぶ", wait=1500)
    ui.click_text("T-CUST01　サンプル電機")
    ui.click_text("品目を選ぶ", wait=1500)
    ui.click_text("FG-7310-A　製品")
    h = ui.find("FG-7310-A　製品")[0]        # 品目のボタンの右に 数量（120）・単位・納期（190）の欄
    y, right = h["y"] + h["h"] / 2, h["x"] + h["w"]
    ui.click(right + 60, y)
    ui.type("40", enter=False)
    ui.click(right + 260, y)
    ui.type(Z("2026-12-18"), enter=False)
    h = ui.find("顧客注文番号", exact=True)[0]   # ラベルの下の入力欄
    ui.click(h["x"] + 60, h["y"] + h["h"] + 26)
    ui.type("C5001-PO-7790", enter=False)
    ui.shot("juchu_new")
    ui.act("[GENPIN] juchu-touroku", lambda: ui.click_text("登録する", exact=True))
    ui.facts["juchu_touroku"] = last_json(ui, "[GENPIN] juchu-touroku")
    ui.shot("juchu_new_kekka")
    # 取込（テンプレートをそのまま取り込む）
    ui.go("/juchu?tab=1", needle="[GENPIN] juchu {")
    sys_path = Path(tempfile.mkdtemp()) / "juchu_torikomi.csv"
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from genpin.services import torikomi as TK   # 標準ライブラリだけ
    sys_path.write_bytes(TK.juchu_template()[1])
    try:
        with ui.page.expect_file_chooser(timeout=15000) as fc:
            ui.click_text("ファイルを選んで取り込む")
        fc.value.set_files(str(sys_path))
        ui.wait(2000)
        ui.act("[GENPIN] juchu-torikomi", lambda: ui.click_text("取り込む", exact=True))
        ui.facts["juchu_torikomi"] = last_json(ui, "[GENPIN] juchu-torikomi")
    except Exception as ex:  # noqa: BLE001  (ファイル選択が開けない環境では撮るだけ)
        ui.facts["juchu_torikomi"] = f"skipped: {type(ex).__name__}: {ex}"[:200]
    ui.shot("juchu_torikomi")
    # アラート・在庫照会
    ui.go("/kanri?tab=3")
    ui.facts["alert_nouki"] = ui.has("納期遅れ")
    ui.shot("kanri_alert")
    ui.go("/zaiko", needle="[GENPIN] r2a-zaiko")
    ui.facts["zaiko_hikiate_col"] = ui.has("引当可能")
    ui.shot("zaiko_hikiate")
    # テーマ
    for theme, name in (("SAP Fiori風", "fiori"), ("SmartCraft風", "smartcraft"), ("SmartHR風", "smarthr")):
        ui.go("/settei")
        ui.act("[GENPIN] screen", lambda t=theme: ui.click_text(t, exact=True), settle=2000)
        ui.go("/juchu", needle="[GENPIN] juchu {")
        ui.shot(f"juchu_{name}_list")
        ui.act("[GENPIN] juchu-shousai", lambda: ui.click_text(Z("SO-JP1-261126-0002")))
        ui.act("[GENPIN] juchu-gyou", lambda: ui.click_text("1　FG-9100"))
        ui.shot(f"juchu_{name}_detail")
    ui.go("/settei")
    ui.act("[GENPIN] screen", lambda: ui.click_text("標準", exact=True), settle=2000)


# ---------------------------------------------------------------------------
# 取引の取消（DESIGN_NOTES 222〜226）
# ---------------------------------------------------------------------------

TK_RIYUU = "出荷先の誤り"


def tk_dialog_ok(ui: UI, riyuu: str, name: str) -> dict:
    """取消の確認ダイアログ：理由が空なら「取り消す」を押しても取り消さない → 理由を入れて取り消す。"""
    lab = ui.find("取消の理由", exact=True)     # 欄の見出し。入力欄はその下（ヒントの文字はセマンティクスに出ない）
    if not lab:
        raise RuntimeError("torikeshi riyuu label not found")
    lb = lab[0]
    f = {"x": lb["x"], "y": lb["y"] + lb["h"] + 4, "w": 300, "h": 44}
    below = (0, f["y"] + f["h"], 99999, 99999)   # ダイアログの「取り消す」は理由の欄より下（画面の「取り消す」は対象外）
    i = ui.mark()
    ui.click_text("取り消す", exact=True, within=below, wait=1500)
    empty_ok = not ui.logs("[GENPIN] torikeshi-torihiki", i)
    ui.shot(f"{name}_dialog_empty", 300)
    ui.click(f["x"] + f["w"] / 2, f["y"] + f["h"] / 2, 400)
    ui.type(riyuu, enter=False, wait=800)
    ui.shot(f"{name}_dialog_riyuu", 300)
    ln = ui.act("[GENPIN] torikeshi-torihiki", lambda: ui.click_text("取り消す", exact=True, within=below), settle=1800)
    return {"empty_not_executed": empty_ok, "log": UI.log_json(ln)}


def torikeshi(ui: UI, lot_no: str = "JP1-0004790930", saki: str = "T-CUST01　サンプル電機"):
    """取消の入口：顧客出荷 → 伝票の詳細の「取消」→ 理由を入れて取り消す（空では取り消さない）→ 候補から消え「取り消した
    取引」に出る → ロットが出荷前に戻る（もう一度積める）。取り消せない候補は理由つきで押せない。分割 → 分割・統合の
    「取消」タブで取り消す → トレース照会で「取消」「無効」。倉庫の出荷準備・受入からの入口。SAP Fiori風・SmartCraft風。
    --width 960 --height 768 でも撮る。"""
    open_app(ui, "/idou")
    ui.wait_log("[GENPIN] idou-list", 0)
    # ---- 顧客出荷 ----
    ui.click_text("新規（出発を登録）")
    ui.click_text("顧客へ出す")
    ui.click_text(saki, wait=900)
    ui.scan(lot_no, "[GENPIN] idou-tsumi")
    ln = ui.act("[GENPIN] idou-shuppatsu", lambda: ui.click_text("出発を登録", pick="bottom"), settle=1500)
    sno = UI.log_json(ln)["denpyou_nos"][0]
    ui.facts["tk_shukka"] = sno
    ui.shot("tk_shukka_result")
    # ---- 伝票の詳細 → 取消（その伝票を選んだ状態で開く） ----
    ui.act("[GENPIN] idou-list", lambda: ui.click_text("一覧へ戻る", exact=True))
    # 一覧の行（右の詳細の見出しでなく）。960 幅では登録した伝票を選んだまま戻るので、押しても idou-select は出ない
    i = ui.mark()
    ui.click_text(sno, pick="left", wait=1200)
    ui.facts["tk_select_log"] = bool(ui.logs("[GENPIN] idou-select", i))
    if not ui.find("取消", exact=True):
        raise RuntimeError(f"{sno} の詳細（取消）が出ない")
    ui.shot("tk_detail")
    ln = ui.act("[GENPIN] torikeshi-kouho", lambda: ui.click_text("取消", exact=True, pick="bottom"), settle=1500)
    k0 = UI.log_json(ln)
    ui.facts["tk_kouho_before"] = k0
    ui.facts["tk_selected"] = ui.has(sno) and bool(ui.find("取り消す", exact=True))
    # 取り消せない候補（後の取引に使ったロット）は理由つき
    ng_no = Z("SH-JP1-261126-0001")
    ui.facts["tk_ng_reason_shown"] = ui.has("棚卸に入れたロットの取引は取り消せません")
    ui.shot("tk_kouho")
    if ui.has(ng_no):   # 押しても選べない（選んだままの伝票が確認に進む）
        ui.click_text(ng_no, wait=900, pick="left")
    ln = ui.act("[GENPIN] torikeshi-kakunin", lambda: ui.click_text("取り消す", exact=True, pick="right"))
    ui.facts["tk_ng_not_selectable"] = UI.log_json(ln)["no"] == sno
    if not ui.facts["tk_ng_not_selectable"]:
        raise RuntimeError(f"torikeshi kakunin for another slip: {ln}")
    ui.shot("tk_dialog")
    ui.facts["tk_jikkou"] = tk_dialog_ok(ui, TK_RIYUU, "tk")
    k1 = last_json(ui, "[GENPIN] torikeshi-kouho")
    ui.facts["tk_kouho_after"] = k1
    ui.facts["tk_rireki_shown"] = ui.has(f"理由：{TK_RIYUU}") and ui.has("取り消した取引")
    ui.shot("tk_after")
    if not (ui.facts["tk_jikkou"]["empty_not_executed"] and k1["kanou"] == k0["kanou"] - 1
            and k1["rireki"] == k0["rireki"] + 1 and ui.facts["tk_rireki_shown"]):
        raise RuntimeError(f"torikeshi: {k0} -> {k1}")
    # ロットは出荷の前に戻る（もう一度積める）
    ui.go("/idou", needle="[GENPIN] idou-list")
    ui.click_text("新規（出発を登録）")
    ui.click_text("顧客へ出す")
    ui.click_text(saki, wait=900)
    ui.scan(lot_no, "[GENPIN] idou-tsumi")
    ui.facts["tk_lot_modotta"] = ui.has(lot_no) and not ui.has("出荷済")
    ui.shot("tk_lot_modotta")
    ui.click_text("やめる", exact=True, wait=900)
    # ---- 分割 → 分割・統合の「取消」タブ → トレース照会 ----
    ui.go("/bunkatsu-tougou?no=JP1-0004821810", needle="[GENPIN] r2a-moto")
    ui.click_text("サンプル抜き取り", exact=True, wait=700)
    tenkey(ui, "100")
    ln = ui.act("[GENPIN] r2a-bunkatsu", lambda: ui.click_text("分割して現品票を発行", exact=True), settle=1800)
    # '[GENPIN] r2a-bunkatsu 変換番号 元の現品票 元の数量 [新しい現品票…] [数量…]'
    body = ln.split("[GENPIN] r2a-bunkatsu ", 1)[1]
    hno = body.split(" ", 1)[0]
    shin = json.loads(body[body.index("["):body.index("]") + 1])[0]
    ui.facts["tk_bunkatsu"] = {"henkan": hno, "shin": shin}
    ui.act("[GENPIN] torikeshi-kouho", lambda: ui.click_text("取消", exact=True, pick="top"), settle=1500)
    ui.facts["tk_henkan_kouho"] = last_json(ui, "[GENPIN] torikeshi-kouho")
    ui.shot("tk_henkan_tab")
    ui.click_text(hno, wait=900, pick="left")
    ui.act("[GENPIN] torikeshi-kakunin", lambda: ui.click_text("取り消す", exact=True, pick="right"))
    ui.facts["tk_henkan_jikkou"] = tk_dialog_ok(ui, TK_RIYUU, "tk_henkan")
    ui.facts["tk_henkan_rireki"] = ui.has(hno) and ui.has(f"理由：{TK_RIYUU}")
    ui.shot("tk_henkan_after")
    # 無効にした新しい現品票：トレース照会で「無効」と、作った分割の「取消」（理由つき）
    ui.go(f"/trace?genpinhyo_no={shin}", needle="[GENPIN] trace-graph", settle=2500)
    ui.shot("tk_trace_shin")
    ui.click_text("詳細", exact=True, wait=1200)    # 右の欄の「詳細」タブ（作った変換の取消と理由）
    ui.facts["tk_trace"] = {"mukou": ui.has("無効"), "torikeshi": ui.has("取消", exact=True),
                            "riyuu": ui.has(f"理由：{TK_RIYUU}")}
    ui.shot("tk_trace_shin_shousai")
    if not all(ui.facts["tk_trace"].values()):
        raise RuntimeError(f"trace of the invalidated lot: {ui.facts['tk_trace']}")
    # ---- 倉庫からの入口（出荷準備・受入の「取消」は種類で絞って開く） ----
    for route, sb in (("/souko", "SHUKKA"), ("/souko?tab=1", "UKEIRE")):
        ui.go(route, settle=1500)
        ln = ui.act("[GENPIN] idou-torikeshi", lambda: ui.click_text("取消", exact=True, pick="top"), settle=1500)
        ui.facts[f"tk_souko_{sb.lower()}"] = UI.log_json(ln)
        ui.shot(f"tk_souko_{sb.lower()}")
        if UI.log_json(ln).get("filt") != sb:
            raise RuntimeError(f"souko -> torikeshi: {ln}")
    # ---- テーマ ----
    for theme, name in (("SAP Fiori風", "fiori"), ("SmartCraft風", "smartcraft")):
        ui.go("/settei")
        ui.act("[GENPIN] screen", lambda t=theme: ui.click_text(t, exact=True), settle=2000)
        ui.go("/idou?torikeshi=1", needle="[GENPIN] torikeshi-kouho", settle=1500)
        ui.facts[f"tk_{name}_idou"] = ui.has("取り消した取引")
        ui.shot(f"tk_{name}_idou")
        ui.click_text(Z("MV-JP1-261127-0001"), wait=900)   # 移動の出発（取り消せる）
        ui.shot(f"tk_{name}_idou_sel")
        ui.go("/bunkatsu-tougou?mode=torikeshi", needle="[GENPIN] torikeshi-kouho", settle=1500)
        ui.facts[f"tk_{name}_henkan"] = ui.has("取り消した取引")
        ui.shot(f"tk_{name}_henkan")
    ui.go("/settei")
    ui.act("[GENPIN] screen", lambda: ui.click_text("標準", exact=True), settle=2000)
    ui.facts["torikeshi"] = "completed"


# ---------------------------------------------------------------------------
# 時間の計測
# ---------------------------------------------------------------------------

TIMED = [("/koutei-jisseki", "工程実績入力（作業リスト）"), ("/genpinhyo-hakkou", "現品票発行"),
         ("/bunkatsu-tougou", "分割・統合"), ("/zaiko", "在庫照会（一覧）"), ("/zaiko?view=1", "在庫照会（工程別仕掛）"),
         ("/zaiko?view=4", "在庫照会（経過期間別・滞留）"), ("/idou", "移動・出荷・受入"),
         ("/trace?genpinhyo_no=JP1-0004821780", "トレース照会（JP1-0004821780 後方）"), ("/master", "マスタ参照"),
         ("/sekkei?tab=er", "設計情報（ER図）"), ("/settei", "設定")]


def measure_screens(ui: UI) -> list:
    out = []
    for route, name in TIMED:
        t = time.time()
        ln = ui.go(route, settle=300)
        wall = time.time() - t - 0.3
        out.append({"screen": name, "route": route, "build_ms": UI.log_json(ln)["ms"], "wall_s": round(wall, 2)})
        print(out[-1], flush=True)
    # 工程実績入力でロットを読む（読込）
    ui.go("/koutei-jisseki", settle=500)
    t = time.time()
    ui.scan("JP1-0004821802", "[GENPIN] lot", settle=0)
    out.append({"screen": "工程実績入力：現品票を読む（JP1-0004821802）", "wall_s": round(time.time() - t, 2)})
    return out


def timing(ui: UI, p, ctx, profile, relaunch):
    """1回目（キャッシュも IndexedDB も空）→ 画面を開く時間 → ブラウザを閉じて同じプロファイルで2回目。"""
    ui.facts["open_1st"] = open_app(ui)
    ui.facts["screens_1st"] = measure_screens(ui)
    ctx.close()
    ctx2 = relaunch()
    page = ctx2.pages[0] if ctx2.pages else ctx2.new_page()
    ui2 = UI(page, ui.out, ui.base)
    ui2.facts = ui.facts
    ui.facts["open_2nd"] = open_app(ui2)
    ui.facts["screens_2nd"] = measure_screens(ui2)
    ui.console.extend(ui2.console)
    return ctx2
