"""ホーム：今の作業区の状況（件数・滞留のロット・作業中）、業務の流れ（段階ごとの入口と待ちの件数）、各画面への入口。

業務の流れと入口の1行は ui/guide.py（FLOW・GUIDE）。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import flet as ft

from .. import components as C
from .. import guide as G
from .. import theme as T
from . import GROUPS, STAGES

ROUTE = "/"
TITLE = "ホーム"
GROUP = None
ORDER = 0
ICON = ft.Icons.HOME_OUTLINED
CARD = False          # 自分でカードを並べる（シェルのカードに載せない）

YOUBI = "月火水木金土日"
LIST_MAX = 5


def _no(no: str, size: float = T.FS_BODY + 1) -> ft.Control:
    return C.genpin_no(no, size)


def _kpi(label: str, value, icon, *, tone: str = "primary", on_click=None, key: str | None = None) -> ft.Control:
    fg, bg = {"warn": (T.ORANGE, T.ORANGE_BG), "neutral": (T.SUB, T.DISABLED_BG)}.get(tone, (T.PRIMARY, T.PRIMARY_SOFT))
    return C.card(ft.Row([
        ft.Container(ft.Icon(icon, size=22, color=fg), width=40, height=40, border_radius=10, bgcolor=bg,
                     alignment=ft.Alignment.CENTER),
        ft.Column([C.txt(label, T.FS_SUB, color=T.SUB, no_wrap=True),
                   C.txt("—" if value is None else f"{value:,}", T.FS_KPI, bold=True,
                         color=T.ORANGE if tone == "warn" else T.TEXT)], spacing=0, tight=True, expand=True),
        ft.Icon(ft.Icons.CHEVRON_RIGHT, size=18, color=T.FAINT) if on_click else ft.Container(),
    ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),   # 960px で5枚並べても見出し（5文字）が切れない幅
        padding=ft.Padding.symmetric(horizontal=12, vertical=14), expand=True, on_click=on_click, key=key)


def _panel(title: str, count, body: list[ft.Control], *, action=None, key: str | None = None) -> ft.Control:
    head = [C.txt(title, T.FS_BODY + 1, bold=True)]
    if count is not None:
        head.append(C.badge(str(count), "neutral"))
    head.append(ft.Container(expand=True))
    if action:
        head.append(action)
    return C.card(ft.Column([ft.Row(head, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                             ft.Column(body, spacing=0)], spacing=10, tight=True),
                  padding=ft.Padding.only(left=18, right=18, top=14, bottom=8), expand=True, key=key)


def _lot_row(ctx, r: dict, right: ft.Control) -> ft.Control:
    return C.list_row(
        _no(r["genpinhyo_no"]),
        subtitle=f"{r.get('hinmoku_mei', '')}　{r.get('step_no', '')} {r.get('koutei_mei', '')}",
        trailing=right, on_click=lambda no=r["genpinhyo_no"]: ctx.navigate("/koutei-jisseki", no=no),
        key=f"home_lot_{r['genpinhyo_no']}")


def _flow(ctx, counts: dict) -> ft.Control:
    """業務の流れ：物が流れる順に段階を並べ、今そこで待っている件数を小札で出す。押すとその画面へ。
    段階が8つあり1行では狭いので、4つずつ2行に折り返す（順は番号で示す。960px 幅でも名前が切れない）。"""
    by_route = {m.ROUTE: m for m in ctx.screens}
    cells: list[ft.Control] = []
    for i, f in enumerate(G.FLOW):
        m = by_route.get(f["route"])
        ok = m is not None and ctx.can_open(m)
        label, n = counts.get(f["key"]) or (None, None)
        foot = (C.badge(f"{label} {n}", "primary" if n else "neutral") if label is not None and n is not None
                else ft.Container(height=22))
        fg = T.TEXT if ok else T.FAINT
        cell = C.card(ft.Column([
            ft.Row([ft.Container(C.txt(str(i + 1), T.FS_SMALL, bold=True, color="#ffffff"), width=22, height=22,
                                 border_radius=11, bgcolor=T.PRIMARY if ok else T.FAINT, alignment=ft.Alignment.CENTER),
                    C.txt(f["title"], T.FS_SUB + 1, bold=True, color=fg, no_wrap=True)], spacing=8,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            C.annai(ft.Container(C.txt(f["nani"], T.FS_SMALL, color=T.SUB if ok else T.FAINT, max_lines=2), height=38)),
            ft.Row([foot]),
        ], spacing=6, tight=True), padding=ft.Padding.symmetric(horizontal=12, vertical=12),
            on_click=(lambda ff=f: ctx.navigate(ff["route"], **ff["params"])) if ok else None, key=f"home_flow_{f['key']}")
        cell.col = {"xs": 6, "md": 3}
        cells.append(cell)
    return ft.ResponsiveRow(cells, spacing=10, run_spacing=10, vertical_alignment=ft.CrossAxisAlignment.START)


def _link(text: str, on_click) -> ft.Control:
    return C.button(text, on_click, kind="text", height=44, size=T.FS_SUB)   # 指で押せる高さ（44 以上）


# ---------------------------------------------------------------------------
# SAP Fiori風（theme.LAYOUT == "fiori"）：ランチパッドのホーム。
# 上から「状況」（数字のタイル）、「業務の流れ」（段階のタイル）、注意のカード（一覧のカード）、見出しごとのアプリのタイル。
# タイルは Fiori の 1×1 タイル（176px 四方・角丸 TILE_RADIUS・影 Shadow0）：左上に表題、下に記号と数字。
# 参考は docs/ui-patterns/styles/S2_fiori.md。
# ---------------------------------------------------------------------------
TILE = 176


def _tile(title: str, *, icon=None, value=None, unit: str = "", footer: str = "", sub: ft.Control | None = None,
          tone: str = "neutral", on_click=None, key: str | None = None, lead: ft.Control | None = None) -> ft.Control:
    color = {"warn": T.ORANGE, "error": T.RED, "ok": T.GREEN}.get(tone, T.TEXT)
    head: list[ft.Control] = [ft.Row(([lead] if lead else []) + [C.txt(title, T.FS_BODY, bold=True, max_lines=2,
                                                                        expand=True)],
                                     spacing=8, vertical_alignment=ft.CrossAxisAlignment.START)]
    if sub is not None:
        head.append(sub)
    bottom: list[ft.Control] = []
    if icon:
        bottom.append(ft.Icon(icon, size=30 if value is None else 26, color=T.PRIMARY_DARK if tone == "neutral" else color))
    bottom.append(ft.Container(expand=True))
    if value is not None:
        bottom.append(C.txt("—" if value == "" else f"{value:,}" if isinstance(value, int) else value, T.FS_KPI,
                            bold=True, color=color, no_wrap=True))
        if unit:
            bottom.append(C.txt(unit, T.FS_SMALL, color=T.SUB))
    body = [ft.Column(head, spacing=2, tight=True), ft.Container(expand=True),
            ft.Row(bottom, spacing=6, vertical_alignment=ft.CrossAxisAlignment.END)]
    if footer:
        body.append(C.txt(footer, T.FS_SMALL, color=T.SUB, max_lines=1))
    return ft.Container(ft.Column(body, spacing=4, expand=True), width=TILE, height=TILE, bgcolor=T.SURFACE,
                        border_radius=T.TILE_RADIUS, shadow=T.SHADOW_CARD, padding=16,
                        on_click=(lambda e: C.spawn(on_click)) if on_click else None, ink=on_click is not None, key=key)


def _section(title: str, tiles: list[ft.Control], *, key: str | None = None) -> ft.Control:
    return ft.Column([C.txt(title, T.FS_H2 - 2, bold=True),
                      ft.Row(tiles, spacing=16, run_spacing=16, wrap=True)], spacing=12, key=key)


def _launchpad(ctx, dekiru: list, chuu: list, chouka: list, yusou, alert_n, counts: dict) -> ft.Control:
    u = ctx.user
    now = datetime.now(timezone(timedelta(hours=9)))
    head = ft.Row([
        ft.Column([C.txt("ホーム", T.FS_H1, bold=True),
                   C.txt(f"{u.get('houjin_mei', '')}　{u.get('kyoten_cd', '')} {u.get('kyoten_mei', '')}　"
                         f"{u.get('sagyouku_cd', '')} {u.get('sagyouku_mei', '')}　{now:%Y年%m月%d日}（{YOUBI[now.weekday()]}）",
                         T.FS_SUB, color=T.SUB)], spacing=2, tight=True, expand=True),
        C.primary_button("工程実績入力", lambda: ctx.navigate("/koutei-jisseki"), icon=ft.Icons.PLAY_ARROW_ROUNDED,
                         width=220, height=T.BTN_H, size=T.FS_BODY + 1, key="home_start"),
    ], spacing=16, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def go(route, **p):
        return lambda: ctx.navigate(route, **p)

    joukyou = [
        _tile("着手できる", icon=ft.Icons.PENDING_ACTIONS, value=len(dekiru), unit="件", footer="工程実績入力",
              on_click=go("/koutei-jisseki"), key="home_kpi_dekiru"),
        _tile("作業中", icon=ft.Icons.PRECISION_MANUFACTURING, value=len(chuu), unit="件", footer="工程実績入力",
              on_click=go("/koutei-jisseki", tab=1), key="home_kpi_chuu"),
        _tile("滞留", icon=ft.Icons.WARNING_AMBER_ROUNDED, value=len(chouka), unit="件", footer="標準LT超過",
              tone="warn" if chouka else "neutral", on_click=go("/zaiko", view=4), key="home_kpi_chouka"),
        _tile("輸送中", icon=ft.Icons.LOCAL_SHIPPING_OUTLINED, value="" if yusou is None else yusou, unit="件",
              footer="在庫照会", on_click=go("/zaiko", view=3), key="home_kpi_yusou"),
        _tile("アラート", icon=ft.Icons.NOTIFICATIONS_ACTIVE_OUTLINED, value="" if alert_n is None else alert_n, unit="件",
              footer="管理", tone="warn" if alert_n else "neutral", on_click=go("/kanri", tab=3), key="home_kpi_alert"),
    ]

    by_route = {m.ROUTE: m for m in ctx.screens}
    flow: list[ft.Control] = []
    for i, f in enumerate(G.FLOW):
        m = by_route.get(f["route"])
        ok = m is not None and ctx.can_open(m)
        label, n = counts.get(f["key"]) or (None, None)
        num = ft.Container(C.txt(str(i + 1), T.FS_SMALL, bold=True, color="#ffffff"), width=22, height=22,
                           border_radius=11, bgcolor=T.PRIMARY if ok else T.FAINT, alignment=ft.Alignment.CENTER)
        flow.append(_tile(f["title"], icon=f.get("icon"), value=n, footer=label or "", lead=num,
                          sub=C.annai(C.txt(f["nani"], T.FS_SMALL, color=T.SUB, max_lines=2)),
                          on_click=go(f["route"], **f["params"]) if ok else None, key=f"home_flow_{f['key']}"))

    chouka_rows = [_lot_row(ctx, r, ft.Row([C.badge("滞留", "warn"), C.txt(f"待ち {C.fmt_fun(r.get('machi_fun'))}", T.FS_SUB)],
                                            spacing=8, tight=True)) for r in chouka[:LIST_MAX]]
    chuu_rows = [_lot_row(ctx, r, ft.Row([C.badge(r.get("joutai", ""), "primary" if r.get("joutai") == "作業中" else "warn"),
                                          C.txt(f"{C.fmt_qty(r.get('suuryou'))} {r.get('tani') or ''}", T.FS_SUB)],
                                         spacing=8, tight=True)) for r in chuu[:LIST_MAX]]
    cards = ft.Row([
        _panel("滞留のロット（標準LT超過）", len(chouka), chouka_rows or [C.empty_state("ありません")],
               action=_link("すべて表示", go("/zaiko", view=4)) if chouka else None, key="home_chouka"),
        _panel("作業中", len(chuu), chuu_rows or [C.empty_state("ありません")],
               action=_link("すべて表示", go("/koutei-jisseki", tab=1)), key="home_chuu"),
    ], spacing=16, vertical_alignment=ft.CrossAxisAlignment.START)

    mods = [m for m in ctx.screens if getattr(m, "GROUP", None) and ctx.can_open(m)]
    apps: list[ft.Control] = []
    for g in GROUPS + sorted({m.GROUP for m in mods} - set(GROUPS)):
        ms = sorted([m for m in mods if m.GROUP == g], key=lambda m: getattr(m, "ORDER", 100))
        if ms:
            apps.append(_section(g, [_tile(m.TITLE, icon=getattr(m, "ICON", ft.Icons.CIRCLE_OUTLINED),
                                           sub=C.annai(C.txt(G.nani(m.ROUTE), T.FS_SMALL, color=T.SUB, max_lines=3)),
                                           on_click=go(m.ROUTE), key=f"home_{m.__name__.rsplit('.', 1)[-1]}")
                                     for m in ms]))

    return ft.Container(ft.Column([
        head,
        _section("状況", joukyou),
        _section("業務の流れ", flow),
        cards,
        *apps,
        ft.Container(height=8),
    ], spacing=28, scroll=ft.ScrollMode.AUTO, expand=True), padding=ft.Padding.symmetric(horizontal=8, vertical=4),
        expand=True)


# ---------------------------------------------------------------------------
# SmartCraft風（theme.LAYOUT == "smartcraft"）：現場ボードのホーム。
# 上から、状況（色付きの見出し帯の小さなカード）、業務の段階（1 指示／2 実績／3 進捗／4 分析 のカードに画面の入口と待ちの件数）、
# 作業中・滞留のロット（状態カード：作業中＝緑、中断中＝黄、滞留＝オレンジ赤）。参考は docs/ui-patterns/styles/S6_smartcraft.md。
# ---------------------------------------------------------------------------
SC_LOT_MAX = 9


def _sc_stat(label: str, value, unit: str, *, tone: str, state: str, on_click, key: str) -> ft.Control:
    return C.state_card(label, ft.Row([
        C.txt("—" if value is None else f"{value:,}", T.FS_KPI, bold=True,
              color=T.BAND_STOP if tone == "stop" else T.TEXT),
        C.txt(unit, T.FS_SUB, color=T.SUB),
        ft.Container(expand=True),
        ft.Icon(ft.Icons.CHEVRON_RIGHT, size=22, color=T.FAINT),
    ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.END), tone=tone, state=state, on_click=on_click,
        expand=True, key=key, padding=12)


def _sc_lot_card(ctx, r: dict) -> ft.Control:
    joutai = r.get("joutai") or ""
    if r.get("hyoujun_chouka"):
        tone, state = "stop", f"滞留（{C.fmt_fun(r.get('machi_fun'))}）"
    elif joutai == "作業中":
        tone, state = "run", "作業中"
    elif joutai:
        tone, state = "pause", joutai
    else:
        tone, state = "info", "未開始"
    body = [
        C.kv_row("品名", C.txt(r.get("hinmoku_mei", ""), T.FS_BODY, bold=True, max_lines=1)),
        C.kv_row("工程", f"{r.get('step_no', '')} {r.get('koutei_mei', '')}"),
        C.kv_row("数量", C.fmt_qty(r.get("suuryou")), unit=r.get("tani") or ""),
        C.kv_row("待ち", C.fmt_fun(r.get("machi_fun")) or "—",
                 color=T.BAND_STOP if r.get("hyoujun_chouka") else None),
    ]
    return C.state_card(C.genpin_no(r["genpinhyo_no"], T.FS_BODY, color=C.band_colors(tone)[1]), body, tone=tone,
                        state=state, width=318,
                        on_click=lambda no=r["genpinhyo_no"]: ctx.navigate("/koutei-jisseki", no=no),
                        key=f"home_lot_{r['genpinhyo_no']}")


def _sc_home(ctx, dekiru: list, chuu: list, chouka: list, yusou, alert_n, counts: dict) -> ft.Control:
    u = ctx.user
    now = datetime.now(timezone(timedelta(hours=9)))

    def go(route, **p):
        return lambda: ctx.navigate(route, **p)

    head = ft.Row([
        ft.Column([C.txt(f"{now:%Y年%m月%d日}（{YOUBI[now.weekday()]}）", T.FS_H2, bold=True),
                   C.txt(f"{u.get('houjin_mei', '')}　{u.get('kyoten_cd', '')} {u.get('kyoten_mei', '')}　"
                         f"{u.get('sagyouku_cd', '')} {u.get('sagyouku_mei', '')}", T.FS_SUB, color=T.SUB)],
                  spacing=0, tight=True, expand=True),
        C.primary_button("工程実績入力", go("/koutei-jisseki"), icon=ft.Icons.PLAY_ARROW_ROUNDED, width=240,
                         height=56, size=T.FS_BODY + 1, key="home_start"),
    ], spacing=16, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    stats = ft.Row([
        _sc_stat("着手できる", len(dekiru), "件", tone="info", state="未開始", on_click=go("/koutei-jisseki"),
                 key="home_kpi_dekiru"),
        _sc_stat("作業中", len(chuu), "件", tone="run", state="作業中", on_click=go("/koutei-jisseki", tab=1),
                 key="home_kpi_chuu"),
        _sc_stat("滞留", len(chouka), "件", tone="stop" if chouka else "neutral", state="標準LT超過" if chouka else "なし",
                 on_click=go("/zaiko", view=4), key="home_kpi_chouka"),
        _sc_stat("輸送中", yusou, "件", tone="info", state="在庫照会", on_click=go("/zaiko", view=3),
                 key="home_kpi_yusou"),
        _sc_stat("アラート", alert_n, "件", tone="pause" if alert_n else "neutral", state="要確認" if alert_n else "なし",
                 on_click=go("/kanri", tab=3), key="home_kpi_alert"),
    ], spacing=14)

    # 段階のカード：画面の入口（丸い行）と、業務の流れ（guide.FLOW）にある待ちの件数
    by_route = {m.ROUTE: m for m in ctx.screens}
    waiting = {f["route"]: counts.get(f["key"]) for f in G.FLOW if counts.get(f["key"])}
    if counts.get("hakkou"):   # かんばんの補充待ちは、かんばんの行にも出す（DESIGN_NOTES 194）
        waiting["/kanban"] = ("補充待ち", counts["hakkou"][1])
    stages: list[ft.Control] = []
    for i, (stage, sub, routes) in enumerate(STAGES):
        rows: list[ft.Control] = []
        for r in routes:
            m = by_route.get(r)
            if m is None or not ctx.can_open(m):
                continue
            label, n = waiting.get(r) or (None, None)
            # 画面名を待ちの件数の小札に押し出させない：小札は名前の下の2行目に置き、名前は2行まで折り返す
            # （960 幅で4段のカードが細くなっても「工程実…」「移…」と欠けないように）
            name: list[ft.Control] = [C.txt(m.TITLE, T.FS_BODY, bold=True, max_lines=2)]
            if label is not None and n is not None:
                name.append(ft.Row([C.badge(f"{label} {n}", "primary" if n else "neutral")], tight=True))
            rows.append(ft.Container(
                ft.Row([ft.Icon(getattr(m, "ICON", ft.Icons.CIRCLE_OUTLINED), size=20, color=T.PRIMARY),
                        ft.Column(name, spacing=2, tight=True, expand=True),
                        ft.Icon(ft.Icons.CHEVRON_RIGHT, size=20, color=T.FAINT)],
                       spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                min_height=48, padding=ft.Padding.only(left=12, right=8, top=6, bottom=6),
                border_radius=24, bgcolor=T.PANEL_BG,
                on_click=lambda e, rr=r: ctx.navigate(rr), ink=True, key=f"home_{m.__name__.rsplit('.', 1)[-1]}"))
        if not rows:
            continue
        num = ft.Container(C.txt(str(i + 1), T.FS_SUB, bold=True, color="#ffffff"), width=28, height=28,
                           border_radius=14, bgcolor=T.PRIMARY, alignment=ft.Alignment.CENTER)
        stages.append(C.card(ft.Column([
            ft.Row([num, C.txt(stage, T.FS_H2, bold=True, color=T.PRIMARY_DARK)], spacing=10,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            C.annai(C.txt(sub, T.FS_SMALL, color=T.SUB)),
            ft.Column(rows, spacing=6, tight=True),
        ], spacing=10, tight=True), padding=16, expand=True, key=f"home_stage_{i + 1}"))

    lots = sorted(chuu, key=lambda r: (not r.get("hyoujun_chouka"), -(r.get("machi_fun") or 0)))
    lots += [r for r in chouka if r not in lots]
    cards = [_sc_lot_card(ctx, r) for r in lots[:SC_LOT_MAX]]
    more = len(lots) - len(cards)
    lot_head = C.section_title("作業中・滞留のロット", trailing=C.button(
        "作業リスト" + (f"（ほか {more} 件）" if more > 0 else ""), go("/koutei-jisseki"), kind="text", height=44,
        size=T.FS_SUB))

    return ft.Column([
        head,
        stats,
        ft.Row(stages, spacing=14, vertical_alignment=ft.CrossAxisAlignment.START),
        ft.Column([lot_head, ft.Row(cards, spacing=14, run_spacing=14, wrap=True) if cards else
                   C.card(C.empty_state("作業中・滞留のロットはありません"), padding=12)], spacing=10,
                  key="home_chuu"),
        ft.Container(height=8),
    ], spacing=20, scroll=ft.ScrollMode.AUTO, expand=True)


async def build(ctx, params: dict) -> ft.Control:
    from genpin.services import koutei_jisseki as kj, zaiko

    u = ctx.user
    sl = {"chakushu_dekiru": [], "sagyouchuu": []}
    yusou = None
    try:
        sl = await kj.sagyou_list(ctx.db, u["kyoten_cd"])
    except Exception as ex:  # noqa: BLE001  (ホームは件数が出せなくても入口は出す)
        ctx.log("home-error", "sagyou_list", str(ex))
    try:
        yusou = len(await zaiko.yusouchuu(ctx.db, houjin_cd=u.get("houjin_cd")))
    except Exception as ex:  # noqa: BLE001
        ctx.log("home-error", "yusouchuu", str(ex))
    alert_n = None
    try:
        from genpin.services import kanri

        alert_n = sum(a["kensuu"] for a in await kanri.alert_hantei(ctx.db, u.get("houjin_cd")))
    except Exception as ex:  # noqa: BLE001
        ctx.log("home-error", "alert", str(ex))
    dekiru, chuu = sl.get("chakushu_dekiru", []), sl.get("sagyouchuu", [])
    counts: dict = {"jisseki": ("着手できる", len(dekiru)), "idou": ("輸送中", yusou)}
    try:
        from genpin.services import hinshitsu as hs, souko

        counts["hinshitsu"] = ("処置待ち", len(await hs.youshochi_ichiran(ctx.db, kyoten_cd=u.get("kyoten_cd"))))
        counts["shukka"] = ("準備中", len(await souko.shukka_junbi_ichiran(ctx.db, u.get("kyoten_cd"))))
        from genpin.services import juchu

        counts["juchu"] = ("引当待ち", sum(1 for r in await juchu.juchu_ichiran(ctx.db, houjin_cd=u.get("houjin_cd"),
                                                                              joutai_kbn="OPEN", limit=None)
                                          if r["mi_hikiate_suu"] > 0))   # 件数を切らずに数える（DESIGN_NOTES 158）
        from genpin.services import seizou_shiji

        # 未着手が残る未完了の製造指示（法人の全拠点。DESIGN_NOTES 166・189）
        counts["seizou"] = ("未着手", await seizou_shiji.mi_chakushu_kensuu(ctx.db, houjin_cd=u.get("houjin_cd")))
        from genpin.services import kanban

        # かんばんの補充待ちの枚数（この拠点。現品票発行の段階に出す。DESIGN_NOTES 194）
        counts["hakkou"] = ("かんばん補充待ち", await kanban.hojuu_machi_maisuu(ctx.db, kyoten_cd=u.get("kyoten_cd")))
    except Exception as ex:  # noqa: BLE001
        ctx.log("home-error", "flow", str(ex))
    chouka = sorted([r for r in dekiru + chuu if r.get("hyoujun_chouka")], key=lambda r: -(r.get("machi_fun") or 0))
    if T.LAYOUT == "fiori":
        return _launchpad(ctx, dekiru, chuu, chouka, yusou, alert_n, counts)
    if C.is_smartcraft():
        return _sc_home(ctx, dekiru, chuu, chouka, yusou, alert_n, counts)

    now = datetime.now(timezone(timedelta(hours=9)))
    header = ft.Row([
        ft.Row([ft.Icon(ft.Icons.PLACE_OUTLINED, size=18, color=T.SUB),
                C.txt(f"{u.get('houjin_mei', '')}　{u.get('kyoten_cd', '')} {u.get('kyoten_mei', '')}　"
                      f"{u.get('sagyouku_cd', '')} {u.get('sagyouku_mei', '')}", T.FS_BODY, color=T.SUB),
                ft.Container(width=8),
                ft.Icon(ft.Icons.CALENDAR_TODAY_OUTLINED, size=16, color=T.SUB),
                C.txt(f"{now:%Y年%m月%d日}（{YOUBI[now.weekday()]}）", T.FS_BODY, color=T.SUB)],
               spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER, wrap=True, expand=True),
        C.primary_button("工程実績入力", lambda: ctx.navigate("/koutei-jisseki"), icon=ft.Icons.PLAY_ARROW_ROUNDED,
                         width=240, height=56, size=T.FS_BODY + 1, key="home_start"),
    ], spacing=16, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    kpis = ft.Row([
        _kpi("着手できる", len(dekiru), ft.Icons.PENDING_ACTIONS, on_click=lambda: ctx.navigate("/koutei-jisseki"),
             key="home_kpi_dekiru"),
        _kpi("作業中", len(chuu), ft.Icons.PRECISION_MANUFACTURING,
             on_click=lambda: ctx.navigate("/koutei-jisseki", tab=1),
             key="home_kpi_chuu"),
        _kpi("滞留", len(chouka), ft.Icons.WARNING_AMBER_ROUNDED, tone="warn" if chouka else "neutral",
             on_click=lambda: ctx.navigate("/zaiko", view=4), key="home_kpi_chouka"),
        _kpi("輸送中", yusou, ft.Icons.LOCAL_SHIPPING_OUTLINED, tone="neutral",
             on_click=lambda: ctx.navigate("/zaiko", view=3), key="home_kpi_yusou"),
        _kpi("アラート", alert_n, ft.Icons.NOTIFICATIONS_ACTIVE_OUTLINED, tone="warn" if alert_n else "neutral",
             on_click=lambda: ctx.navigate("/kanri", tab=3), key="home_kpi_alert"),
    ], spacing=14)

    chouka_rows = [_lot_row(ctx, r, ft.Row([C.badge("滞留", "warn"), C.txt(f"待ち {C.fmt_fun(r.get('machi_fun'))}", T.FS_SUB)],
                                            spacing=8, tight=True)) for r in chouka[:LIST_MAX]]
    chuu_rows = [_lot_row(ctx, r, ft.Row([C.badge(r.get("joutai", ""), "primary" if r.get("joutai") == "作業中"
                                                  else "warn"),
                                          C.txt(f"{C.fmt_qty(r.get('suuryou'))} {r.get('tani') or ''}", T.FS_SUB)],
                                         spacing=8, tight=True)) for r in chuu[:LIST_MAX]]
    lists = ft.Row([
        _panel("滞留のロット（標準LT超過）", len(chouka), chouka_rows or [C.empty_state("ありません")],
               action=_link("在庫照会", lambda: ctx.navigate("/zaiko", view=4)) if chouka else None,
               key="home_chouka"),
        _panel("作業中", len(chuu), chuu_rows or [C.empty_state("ありません")],
               action=_link("作業リスト", lambda: ctx.navigate("/koutei-jisseki", tab=1)), key="home_chuu"),
    ], spacing=14, vertical_alignment=ft.CrossAxisAlignment.START)

    mods = [m for m in ctx.screens if getattr(m, "GROUP", None) and ctx.can_open(m)]
    groups = GROUPS + sorted({m.GROUP for m in mods} - set(GROUPS))
    tiles: list[ft.Control] = []
    for g in groups:
        for m in sorted([m for m in mods if m.GROUP == g], key=lambda m: getattr(m, "ORDER", 100)):
            tiles.append(C.card(ft.Row([
                ft.Container(ft.Icon(getattr(m, "ICON", ft.Icons.CIRCLE_OUTLINED), size=22, color=T.PRIMARY),
                             width=42, height=42, border_radius=10, bgcolor=T.PRIMARY_SOFT,
                             alignment=ft.Alignment.CENTER),
                ft.Column([C.txt(m.TITLE, T.FS_BODY, bold=True, max_lines=1),
                           C.annai(C.txt(G.nani(m.ROUTE) or g, T.FS_SMALL - 1, color=T.SUB, max_lines=2))],
                          spacing=0, tight=True, expand=True),
                ft.Icon(ft.Icons.CHEVRON_RIGHT, size=20, color=T.FAINT),
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                width=328, height=76, padding=ft.Padding.symmetric(horizontal=14, vertical=10),
                on_click=lambda r=m.ROUTE: ctx.navigate(r), key=f"home_{m.__name__.rsplit('.', 1)[-1]}"))

    return ft.Column([
        header,
        kpis,
        ft.Container(C.txt("業務の流れ", T.FS_BODY, bold=True, color=T.SUB), padding=ft.Padding.only(top=4)),
        _flow(ctx, counts),
        lists,
        ft.Container(C.txt("機能", T.FS_BODY, bold=True, color=T.SUB), padding=ft.Padding.only(top=4)),
        ft.Row(tiles, spacing=12, run_spacing=12, wrap=True),
        ft.Container(height=8),
    ], spacing=16, scroll=ft.ScrollMode.AUTO, expand=True)
