"""共通部品（各画面で使い回す）。見た目は theme.py、取り決めは docs/UI_GUIDELINES.md。

ハンドラの約束：部品に渡す on_click などは「引数なし」の関数か async 関数（例 `on_click=lambda: ctx.navigate("/")`、
`on_click=self.kaishi`）。部品の中で await し、処理中は同じボタンの2度押しを無視する（二重登録の防止）。

一覧（詳しくは各関数の docstring）
- 書式: fmt_qty, fmt_fun, fmt_hm, fmt_dt, no_parts
- 文字: genpin_no（現品票番号）, txt, label_value, qty_line, section_title
- ボタン: button, primary_button, outline_button, icon_button
- 入力: ScanField（スキャン欄。demo_mode の「一覧」つき）, Tenkey（テンキー）, text_input
- 一覧: list_row, Table（表）, SelTable（選択の印つきの表）, FrozenTable（左の列を固定して右を横に送る表）, tabs（タブ）,
        view_switch（見方の切替）, filter_bar（絞り込みの帯。テーマで形が変わる）
- 状態: message_panel（赤・橙の面）, status_line（緑・赤・橙の1行）, next_step（次にすることの1行）, step_strip（工程の順路）,
        badge（状態の小札）, loading, loading_center, empty_state
- 面: card（白いカード）
- SAP Fiori の型（is_fiori() のとき）: fiori_page, fcl, fcl_wide, list_column, select_list, column_page, object_page,
        object_header, obj_section, list_toolbar, footer_bar, empty_page, filter_field
- SmartCraft の型（is_smartcraft() のとき）: sc_band（要点の帯）, slant_button（斜めの大ボタン）, state_card（色付きの
        見出し帯のカード）, shiji_card（指示のカード。左端の色帯が状態）, kv_row（ラベル左・値右の行）, guide_band（緑の案内帯）,
        float_field（枠線にラベルが浮く欄）
- ダイアログ: confirm_dialog, choice_dialog（多いときは検索・区分の絞り込みつき）, info_dialog, close_dialog
- エラー表示: error_to_panel, run_guarded（GyoumuError を通知に変える）, report_exception, spawn, install_safety_net
"""
from __future__ import annotations

import asyncio
import inspect
import re
import unicodedata
import weakref
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Awaitable, Callable, Iterable, Optional, Sequence

import flet as ft

from . import theme as T

Handler = Optional[Callable[[], Any]]


# ---------------------------------------------------------------------------
# 書式
# ---------------------------------------------------------------------------
def fmt_qty(v: Any, *, blank: str = "—") -> str:
    """数量の表示。整数なら桁区切り（1,200）、小数は2桁以上（0.60、2.48、0.125）。None は blank。"""
    if v is None or v == "":
        return blank
    try:
        d = Decimal(str(v))
    except InvalidOperation:
        return str(v)
    if d == d.to_integral_value():
        return f"{int(d):,}"
    s = format(d.normalize(), "f")
    frac = s.split(".")[1] if "." in s else ""
    return f"{d:,.{max(2, len(frac))}f}"


def fmt_fun(minutes: Any) -> str:
    """経過分を「1日 3時間」「14時間 25分」「25分」に。"""
    if minutes is None:
        return ""
    m = int(minutes)
    d, rem = divmod(m, 1440)
    h, mm = divmod(rem, 60)
    if d:
        return f"{d}日 {h}時間"
    if h:
        return f"{h}時間 {mm}分"
    return f"{mm}分"


def fmt_hm(minutes: Any) -> str:
    """経過分を「1:30」（時:分）に（作業中の経過）。24時間を超えたら日を分けて「5日 13:26」（「133:26」では時:分か
    分:秒か読めない）。"""
    if minutes is None:
        return ""
    d, rem = divmod(int(minutes), 1440)
    h, m = divmod(rem, 60)
    return f"{d}日 {h}:{m:02d}" if d else f"{h}:{m:02d}"


def fmt_dt(iso: str | None, tz_hours: int = 9, fmt: str = "%Y-%m-%d %H:%M") -> str:
    """UTC の ISO 文字列を現地時刻（既定 JST）の文字列に。"""
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone(timedelta(hours=tz_hours))).strftime(fmt)


def no_parts(genpinhyo_no: str) -> tuple[str, str]:
    """現品票番号を（前半, 下4桁）に分ける。表示には使わない（番号は genpin_no で全体を同じ大きさに出す）。"""
    return (genpinhyo_no[:-4], genpinhyo_no[-4:]) if genpinhyo_no and len(genpinhyo_no) > 4 else ("", genpinhyo_no or "")


# ---------------------------------------------------------------------------
# ハンドラの呼び出し
# ---------------------------------------------------------------------------
async def call(handler: Handler, *args: Any) -> Any:
    """引数なし（または args 付き）のハンドラを呼び、coroutine なら await する。"""
    if handler is None:
        return None
    r = handler(*args)
    if inspect.isawaitable(r):
        r = await r
    return r


# 例外の受け皿。flet 1.1.4 はイベントハンドラから例外が漏れるとセッションを落とし（SESSION_CRASHED）、
# ブラウザに「Error running app」を出して以後の操作を受け付けない。そこで
#   1) 部品のハンドラ（_guarded）・Tenkey・ScanField・spawn は自分で例外を拾う
#   2) install_safety_net() が Flet の BaseControl._trigger_event を包み、画面が直接 on_click などに
#      渡したハンドラ（部品を通らないもの）の例外も拾う
#   3) asyncio のループの例外ハンドラで、拾われなかったタスクの例外を記録する
# どの経路でも report_exception() で「赤の通知＋コンソール記録（[GENPIN] unhandled ...）」にする。
_APP_CTX: Any = None


def report_exception(ex: BaseException, where: str = "") -> None:
    """未処理の例外を利用者に見せて記録する。GyoumuError は文言をそのまま（橙／赤）、それ以外は赤の通知。"""
    import traceback

    from .context import log

    try:
        from genpin.services.errors import GyoumuError
    except Exception:  # noqa: BLE001
        GyoumuError = ()  # type: ignore
    ctx = _APP_CTX
    if GyoumuError and isinstance(ex, GyoumuError):
        log("gyoumu-error", where, getattr(ex, "code", ""), getattr(ex, "message", str(ex)))
        if ctx is not None:
            ctx.notify(ex.message, "warn" if getattr(ex, "level", "") == "WARN" else "error")
        return
    log("unhandled", where, "".join(traceback.format_exception(type(ex), ex, ex.__traceback__)))
    if ctx is not None:
        try:
            ctx.notify(f"処理できませんでした：{type(ex).__name__}: {ex}", "error")
            ctx.page.update()
        except Exception:  # noqa: BLE001  (通知自体が出せないときも止めない)
            pass


def install_safety_net(ctx) -> None:
    """起動時に1回呼ぶ（genpin.ui.app.main）。上の 2) と 3) を設定する。"""
    global _APP_CTX
    _APP_CTX = ctx
    from flet.controls.base_control import BaseControl

    if not getattr(BaseControl._trigger_event, "_genpin_safe", False):
        orig = BaseControl._trigger_event

        async def _safe_trigger_event(self, event_name, event_data, e=None):
            try:
                return await orig(self, event_name, event_data, e)
            except Exception as ex:  # noqa: BLE001
                report_exception(ex, f"on_{event_name}:{type(self).__name__}")
                return None

        _safe_trigger_event._genpin_safe = True  # type: ignore[attr-defined]
        BaseControl._trigger_event = _safe_trigger_event

    try:
        loop = asyncio.get_running_loop()

        def _loop_handler(lp, context):
            ex = context.get("exception")
            if ex is not None and not isinstance(ex, asyncio.CancelledError):
                report_exception(ex, "task:" + str(context.get("message", "")))
            else:
                lp.default_exception_handler(context)

        loop.set_exception_handler(_loop_handler)
    except RuntimeError:
        pass


def spawn(handler: Handler, *args: Any) -> None:
    """ハンドラ（同期・async どちらも）を別タスクで動かす。例外は report_exception に回す。
    asyncio.ensure_future(...) や page.run_task(...) の代わりに使う（そのままだと例外が誰にも拾われない）。"""
    async def _run():
        try:
            await call(handler, *args)
        except Exception as ex:  # noqa: BLE001
            report_exception(ex, "spawn")

    asyncio.ensure_future(_run())


def _guarded(handler: Handler) -> Callable[[Any], Awaitable[None]]:
    """部品のハンドラの包み：処理中の2度押しを無視し、例外は report_exception（赤の通知＋記録）にする。"""
    state = {"busy": False}

    async def on_event(e=None):
        if state["busy"]:
            return
        state["busy"] = True
        # この処理中に読んだ値は、処理が終わってから処理する（列に積む）。フォーカスを戻す往復（下の focus_scan_now）の
        # 間に届いた読取もボタンの処理の後にする（押した順と処理の順を逆にしない。DESIGN_NOTES 269）
        _scan_state["hold"] += 1
        try:
            # 押したボタンにフォーカスを残さない：処理（DB）の前にスキャン欄へ戻す。押した直後の読取を落とさず、ボタンが
            # 開いたダイアログを閉じたときは Flutter が前のフォーカス（スキャン欄）に戻す（Esc で閉じた直後の読取も入る）。
            # ダイアログが開いているとき・画面にスキャン欄が無いときは何もしない（DESIGN_NOTES 259）
            await focus_scan_now()
            await call(handler)
        except Exception as ex:  # noqa: BLE001
            report_exception(ex, getattr(handler, "__qualname__", "handler"))
        finally:
            state["busy"] = False
            _scan_state["hold"] = max(0, _scan_state["hold"] - 1)
            if _scan_q and not _scan_state["hold"]:
                spawn(_scan_drain)

    return on_event


# ---------------------------------------------------------------------------
# 文字
# ---------------------------------------------------------------------------
def _tr(s):
    from .i18n import tr

    return tr(s)


_NOBR_RE = re.compile(r"(?<=[A-Za-z0-9])-(?=[A-Za-z0-9])")


def nobr_hyphen(s: str) -> str:
    """英数字に挟まれたハイフンを改行しないハイフン（U+2011）にする（表示だけ。文の中の品目コード「PL-MAT-14」が
    「PL-／MAT-14」と折れないように）。同梱の Noto Sans JP は U+2011 を「-」と同じ字形で持つ。読取の値には使わない
    （ScanField は U+2011 を「-」に戻す）。"""
    return _NOBR_RE.sub("\u2011", s) if "-" in s else s


def txt(value: Any, size: float = T.FS_BODY, *, color: str | None = None, bold: bool = False, weight=None,
        align: ft.TextAlign | None = None, expand: bool | int | None = None, max_lines: int | None = None,
        selectable: bool = False, no_wrap: bool = False, key: str | None = None, nobr: bool = False) -> ft.Text:
    """文字。`txt("投入", T.FS_SUB, color=T.SUB)`、`txt(no, T.FS_NO, bold=True)`。color を省くと T.TEXT。
    nobr=True はコードの中のハイフンで折り返さない（nobr_hyphen。訳を引いた後に置き換える）。

    色の既定引数は None にして呼んだ時点の T を読む（テーマの切り替え。theme.py の冒頭）。"""
    from .i18n import tr

    s = "" if value is None else tr(str(value))
    if nobr:
        s = nobr_hyphen(s)
    return ft.Text(s, size=size, color=color or T.TEXT,
                   weight=weight or (ft.FontWeight.BOLD if bold else None), text_align=align or ft.TextAlign.START,
                   expand=expand, max_lines=max_lines, overflow=ft.TextOverflow.ELLIPSIS if max_lines else None,
                   selectable=selectable, no_wrap=no_wrap, key=key)


def genpin_no(no: str, size: float = T.FS_BODY + 1, *, bold: bool = True, color: str | None = None,
              key: str | None = None) -> ft.Text:
    """現品票番号（全体を同じ大きさ・太さで1つの文字列として出す。下4桁だけ大きくしない）。"""
    return txt(no, size, bold=bold, color=color, key=key, no_wrap=True)


def label_value(label: str, value: Any, *, size: float = T.FS_BODY, bold: bool = False, sub: str | None = None,
                value_color: str | None = None, spacing: int = 0) -> ft.Column:
    """ラベル＋値の縦並び（作業画面の左の欄）。`label_value("品名", "成形品", sub="SEMI-2030")`。

    value に Control を渡すとそのまま値の位置に置く。sub は値の下の補助（品目コードなど）。
    """
    ctrls: list[ft.Control] = [txt(label, T.FS_SMALL, color=T.SUB)]
    ctrls.append(value if isinstance(value, ft.Control) else txt(value, size, bold=bold, color=value_color))
    if sub:
        ctrls.append(txt(sub, T.FS_SMALL, color=T.SUB))
    return ft.Column(ctrls, spacing=spacing, tight=True)


def qty_line(label: str, value: Any, unit: str = "", *, big: bool = False, color: str | None = None) -> ft.Row:
    """「投入   496 個」の横1行（左にラベル、右寄せで数と単位）。big で残りなどを大きく。"""
    return ft.Row([
        txt(label, T.FS_SUB, color=T.SUB, expand=True),
        txt(value if isinstance(value, str) else fmt_qty(value), 26 if big else 18, bold=big, color=color),
        txt(unit, T.FS_SMALL, color=T.SUB),
    ], spacing=4, vertical_alignment=ft.CrossAxisAlignment.END)


def section_title(text: str, *, size: float = T.FS_H2, trailing: ft.Control | None = None) -> ft.Control:
    """見出し（左に主操作色の細い棒。テーマの SECTION_BAR が False なら棒なし）。trailing に右端の部品を置ける。"""
    row = ([ft.Container(width=4, height=size + 2, bgcolor=T.PRIMARY, border_radius=2)] if T.SECTION_BAR else []) \
        + [txt(text, size, bold=True, expand=True, color=T.PRIMARY_DARK if is_smartcraft() else None)]
    if trailing:
        row.append(trailing)
    return ft.Row(row, spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)


# ---------------------------------------------------------------------------
# ボタン
# ---------------------------------------------------------------------------
def button(text: str, on_click: Handler = None, *, kind: str = "outline", disabled: bool = False,
           height: float = T.BTN_H, width: float | None = None, expand: bool | int | None = None,
           sub: str | None = None, icon: str | None = None, size: float | None = None,
           selected: bool = False, key: str | None = None, tooltip: str | None = None,
           action: Any = None, destructive: bool = False) -> ft.Container:
    """ボタン。kind: "primary"（主操作色の塗り）/ "outline"（白地に枠）/ "text"（枠なし）/ "danger"（赤の枠。テーマの DANGER_FILLED なら赤の塗り）。

    - 主ボタンは高さ 60（primary_button）、その他は 52 以上。
    - disabled=True で灰色の面になり押せない。sub は2行目の小さな補足（例「部材 あと2点」）。
    - selected=True の outline は主操作色の太い枠と淡い地（選択中の候補）。
    - on_click は引数なしの関数か async 関数。処理中の2度押しは無視する。
    - action に ft.PickFiles(...) などの ClientAction を渡すと、押した操作の中でブラウザ側が実行する
      （ファイル選択はユーザー操作の中でしか開けないため。設定画面のインポートで使用）。
    - destructive=True は見た目を変えずに「壊す操作」（廃止など）として扱う（footer_bar で主操作から離して左に置く）。
    """
    if action is not None and on_click is None and not disabled:
        on_click = lambda: None  # noqa: E731  (押せる見た目にするため)
    shadow = None
    if disabled:
        bg, fg, border = T.DISABLED_BG, T.FAINT, None
    elif kind == "primary":
        bg, fg, border = T.PRIMARY, "#ffffff", None
        shadow = T.SHADOW_BTN
    elif kind == "danger" and T.DANGER_FILLED:
        bg, fg, border = T.RED, "#ffffff", None
    elif kind == "danger" and T.DANGER_TINT:
        bg, fg, border = T.RED_BG, T.RED, T.border_all(f"{T.RED},0.25")
    elif kind == "danger":
        bg, fg, border = T.SURFACE, T.RED, T.border_all(T.RED, 1.5)
    elif kind == "text":
        bg, fg, border = None, T.PRIMARY, None
    elif selected:
        bg, fg, border = T.SELECTED_BG, T.PRIMARY_DARK, T.border_all(T.PRIMARY, 2.5)
    else:
        bg, fg, border = T.SURFACE, T.BTN_FG or T.TEXT, T.border_all(T.LINE_STRONG, 1)
    fs = size or (T.FS_H2 if kind == "primary" and height >= T.BTN_H_MAIN else T.FS_BODY + 1)
    label: list[ft.Control] = []
    if icon:
        label.append(ft.Icon(icon, color=fg, size=fs + 4))
    lines: list[ft.Control] = [txt(text, fs, color=fg, bold=True, align=ft.TextAlign.CENTER)]
    if sub:   # 押せない理由は読める濃さに（テーマの DISABLED_SUB。None はボタンの文字と同じ色）
        lines.append(txt(sub, T.FS_SMALL - 1, color=(T.DISABLED_SUB or fg) if disabled else fg,
                         align=ft.TextAlign.CENTER))
    label.append(ft.Column(lines, spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER))
    return ft.Container(
        content=ft.Row(label, spacing=8, alignment=ft.MainAxisAlignment.CENTER, tight=True),
        height=height, width=width, expand=expand, bgcolor=bg, border=border, border_radius=T.BTN_RADIUS or T.RADIUS,
        alignment=ft.Alignment.CENTER, padding=ft.Padding.symmetric(horizontal=14), shadow=shadow,
        on_click=None if disabled or on_click is None else _guarded(on_click),
        ink=not disabled and on_click is not None, key=key, tooltip=tooltip,
        action=None if disabled else action,
        data={"btn_kind": "danger" if destructive else kind},   # footer_bar が並びを決めるのに使う（主操作は右端、壊す操作は左へ離す）
    )


def primary_button(text: str, on_click: Handler = None, **kw) -> ft.Container:
    """主ボタン（主操作色の塗り、高さ 60）。`primary_button("開始", self.kaishi, disabled=not ok)`。"""
    kw.setdefault("height", T.BTN_H_MAIN)
    return button(text, on_click, kind="primary", **kw)


def outline_button(text: str, on_click: Handler = None, **kw) -> ft.Container:
    """枠ボタン（白地に1pxの枠、高さ 52）。`outline_button("中断", self.chuudan)`。"""
    return button(text, on_click, kind="outline", **kw)


def icon_button(icon: str, on_click: Handler = None, *, tooltip: str | None = None, size: float = 24,
                color: str | None = None, box: float = 44, key: str | None = None) -> ft.Container:
    """記号だけの小さなボタン（上部バーの折りたたみ等）。"""
    return ft.Container(ft.Icon(icon, size=size, color=color or T.TEXT), width=box, height=box, alignment=ft.Alignment.CENTER,
                        border_radius=T.RADIUS, on_click=None if on_click is None else _guarded(on_click), ink=True,
                        tooltip=tooltip, key=key)


# ---------------------------------------------------------------------------
# 入力
# ---------------------------------------------------------------------------
def text_input(value: str = "", *, hint: str = "", on_change: Callable[[str], Any] | None = None,
               on_submit: Callable[[str], Any] | None = None, width: float | None = None,
               expand: bool | int | None = None, size: float = T.FS_BODY + 2, autofocus: bool = False,
               keyboard: ft.KeyboardType = ft.KeyboardType.TEXT, key: str | None = None) -> ft.TextField:
    """1行の入力欄（枠つき、高さ 52 前後）。on_change / on_submit は入力値（str）を受ける。"""
    tf = ft.TextField(
        value=value, hint_text=_tr(hint), text_size=size, width=width, expand=expand, autofocus=autofocus,
        keyboard_type=keyboard, border_color=T.FIELD_LINE or T.LINE_STRONG, focused_border_color=T.PRIMARY,
        focused_border_width=2,
        border_radius=T.FIELD_RADIUS or T.RADIUS, content_padding=ft.Padding.symmetric(horizontal=14, vertical=14),
        key=key,
        bgcolor=T.SURFACE, cursor_color=T.PRIMARY,
        on_focus=_bump_focus,   # 利用者が移したフォーカスをスキャン欄が奪い返さない（refocus_scan の世代）
        on_blur=_input_blur,    # 欄がフォーカスを手放した（ボタンを押した・欄が消えた）ら、スキャン欄へ戻してよい
    )
    if on_change:
        async def _ch(e):
            try:
                await call(on_change, tf.value or "")
            except Exception as ex:  # noqa: BLE001
                report_exception(ex, "text_input.on_change")
        tf.on_change = _ch
    if on_submit:
        async def _sb(e):
            try:
                await call(on_submit, tf.value or "")
            except Exception as ex:  # noqa: BLE001
                report_exception(ex, "text_input.on_submit")
        tf.on_submit = _sb
    return tf


class ScanField:
    """スキャン欄（見える入力欄。Enter で確定）。バーコードリーダーはキーボード入力として届く前提。

        self.scan = ScanField(ctx, "部材の現品票をスキャン", on_scan=self.on_scan, candidates=self.kouho)
        layout.controls.append(self.scan.control)
        await self.scan.focus()

    - on_scan(value: str) は引数1つの関数か async 関数。確定すると欄を空にしてフォーカスを戻す。
    - candidates は async 関数で、[{'value','label','sub'}] を返す。ctx.demo_mode が True のときだけ
      欄の右に「一覧」ボタンを出し、押すと一覧から選べる（選んだ値で on_scan を呼ぶ）。
    - 作ったスキャン欄は「今のスキャン欄」として覚え、ダイアログを閉じた後（_dialog の on_dismiss）・ボタンを押した
      とき（_guarded）・上部バーの「案内」の後・画面を描き直した後（工程実績入力の draw）に refocus_scan() で
      フォーカスを戻す（リーダーの読取が押したボタンに入り、末尾の Enter でそのボタンがもう一度押されるのを防ぐ）。
    - 描き直しても同じ欄を使い続けられる（reuse で文言とハンドラだけ替える。読取の途中で欄を作り直すと、それまでに
      入った文字が消える。DESIGN_NOTES 259）。
    - 処理中に届いた読取は捨てずに順に処理する（列に積む。同じ画面の今のスキャン欄のハンドラで処理する）。読んだ欄が
      画面から外れていて同じ画面の今の欄も無いとき・ダイアログが開いているときは捨てる（DESIGN_NOTES 269）。
    - 半角英数の入力にする（keyboard_type=URL：日本語入力に切り替わらない。読取の値を化けさせない）。
    """

    def __init__(self, ctx, hint: str, on_scan: Callable[[str], Any], *,
                 candidates: Callable[[], Awaitable[list[dict]]] | None = None, autofocus: bool = True,
                 key: str = "scan"):
        self.ctx = ctx
        self.on_scan = on_scan
        self.candidates = candidates
        self.hint = hint
        self.born = _monotonic()
        self._consumed = ""   # 欄に残っている読取済みの値（_submit・_clear_later）
        self._consumed_at = 0.0   # その Enter の時刻（monotonic）
        self.field = ft.TextField(
            hint_text=_tr(hint), text_size=T.FS_BODY + 2, expand=True, autofocus=autofocus, key=key,
            prefix_icon=ft.Icons.QR_CODE_SCANNER, border_color=T.PRIMARY, focused_border_color=T.PRIMARY,
            border_width=1.5, focused_border_width=2.5, border_radius=T.FIELD_RADIUS or T.RADIUS, bgcolor=T.SURFACE,
            content_padding=ft.Padding.symmetric(horizontal=12, vertical=16), cursor_color=T.PRIMARY,
            on_submit=self._submit, hint_style=ft.TextStyle(color=T.SUB), keyboard_type=ft.KeyboardType.URL,
            on_focus=self._on_focus, on_blur=self._on_blur,
            # 欄の外を押してもフォーカスを外さない：Flet 1.1.4 の TextField は on_tap_outside を渡すと Flutter の既定
            # （デスクトップ・Web では外を押すとフォーカスを外す）の代わりにこれを呼ぶ。ボタンを押してもリーダーの読取が
            # この欄に入り続ける（押した直後の読取を落とさない。ダイアログを閉じると Flutter がこの欄に戻す。DESIGN_NOTES 259）
            on_tap_outside=self._on_tap_outside,
            # Enter で確定してもフォーカスを外さない（既定の DONE は確定のたびにフォーカスを外し、前の読取の処理中に届いた
            # 次の読取が欄に入らなかった）
            text_input_action=ft.TextInputAction.CONTINUE_ACTION,
        )
        # Flutter 側でフォーカスを持っているか（refocus_scan は持っていないときだけ戻す）。描き直しで同じ key の欄を
        # 作り直したときは、Flutter が同じ欄を使い続けて on_focus が来ないことがあるので、前の欄の状態を引き継ぐ
        prev = _scan_ref() if _scan_ref else None
        self.focused = bool(prev is not None and prev.field.key == key and prev.focused)
        self.activate()
        row: list[ft.Control] = [self.field]
        if ctx.demo_mode and candidates is not None:
            row.append(button("一覧", self._open_candidates, width=104, height=56, key=f"{key}_kouho",
                              icon=ft.Icons.FORMAT_LIST_BULLETED))
        # key を付ける：描き直しの差分（set_body）で、使い続けるこの行が位置ではなく key で前の行と突き合わされる
        self.control = ft.Row(row, spacing=T.GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER, key=f"{key}_row")

    def activate(self) -> "ScanField":
        """この欄を「今のスキャン欄」にする（refocus_scan・読取の列の行き先）。"""
        global _scan_ref
        _scan_ref = weakref.ref(self)
        return self

    def reuse(self, hint: str, on_scan: Callable[[str], Any] | None = None,
              candidates: Callable[[], Awaitable[list[dict]]] | None = None) -> "ScanField":
        """描き直しで同じ欄を使い続ける：文言とハンドラだけを替え、今のスキャン欄にする。文言が変わったら
        hint_changed を立てる（描き直しの後に update_hint() で欄だけを更新する）。"""
        if on_scan is not None:
            self.on_scan = on_scan
        if candidates is not None:
            self.candidates = candidates
        if hint != self.hint:
            self.hint = hint
            self.field.hint_text = _tr(hint)
            self.hint_changed = True
        return self.activate()

    def update_hint(self) -> None:
        if getattr(self, "hint_changed", False):
            self.hint_changed = False
            try:
                self.field.update()
            except Exception:  # noqa: BLE001  (画面から外れた後など)
                pass

    def _owner(self):
        return getattr(self.on_scan, "__self__", None)

    async def _submit(self, e=None):
        # Enter を押した時点の欄の文字（Flet 1.1.4 の TextField は submit の data に入れて送る）。self.field.value は
        # 後から届いた次の読取の打鍵を含んでいることがある（続けて読んだ2つが1つにつながった）
        data = getattr(e, "data", None)
        raw = data if isinstance(data, str) else (self.field.value or "")
        # 前の読取の後に欄を空にする前に次の読取が入ったとき（Python から欄を空にする指示は Flutter に遅れて届く）は、
        # 欄に前の値が残ったまま続けて入る。消していない前の値（_consumed）を頭から外して、今の読取だけを取り出す。
        # 外すのは、欄の値が前の値で始まり、前の Enter から SCAN_JOIN_SEC 以内のときだけ（欄を消して手で打ち直した値・
        # 時間がたってから足した値の頭を削らない。DESIGN_NOTES 269）
        now = _monotonic()
        join = (self._consumed and raw.startswith(self._consumed) and len(raw) > len(self._consumed)
                and now - self._consumed_at <= self.SCAN_JOIN_SEC)
        part = raw[len(self._consumed):] if join else raw
        self._consumed, self._consumed_at = raw, now
        # 全角で入った英数字・記号（日本語入力のまま読んだとき）は半角にそろえる
        # 画面の文から写した値の改行しないハイフン（nobr_hyphen）も「-」に戻す
        v = unicodedata.normalize("NFKC", part.replace("\u2011", "-")).strip()
        if v:
            _scan_q.append((self, v))
        spawn(self._clear_later)
        # 続けて次の読取が打たれている途中なら、その Enter が届くまで処理を待つ（DESIGN_NOTES 277）。先に処理して場面が
        # 変わる（作業リスト → 作業）と、次の読取の頭がこの欄に、残りが次の場面の欄に分かれて入り、頭が欠けた
        await self._wait_quiet()
        await _scan_drain()

    SCAN_CLEAR_SEC = 0.5   # 読取の後、欄が静かになってから空にするまでの秒数
    SCAN_JOIN_SEC = 3.0    # 前の Enter からこの秒数以内の読取だけ、欄に残った前の値を頭から外す
    SCAN_QUIET_SEC = 0.05  # Enter の後、欄の値がこの間変わらなければ次の読取は打たれていないとみなす
    SCAN_QUIET_MAX = 1.0   # 待つのはここまで（手で打ち続けているときなど）

    async def _wait_quiet(self):
        """Enter の後、欄の値（Flutter からの通知で変わる）が SCAN_QUIET_SEC の間変わらなくなるまで待つ。"""
        t0 = _monotonic()
        v = self.field.value
        while _monotonic() - t0 < self.SCAN_QUIET_MAX:
            await asyncio.sleep(self.SCAN_QUIET_SEC)
            nv = self.field.value
            if nv == v:
                return
            v = nv

    async def _clear_later(self):
        """読み終えた値を欄から消す。次の打鍵が届いていない（欄の値が読んだときのまま）ときだけ消す（打っている途中の
        次の読取を消さない）。欄の値が前の値で始まらなくなっていたら（利用者が消した・打ち直した）、前の値の覚えを捨てる。
        Python が見る欄の値は Flutter からの通知の分だけ遅れるので、空にする指示とすれ違った次の読取の頭の数文字は
        消えることがある（残る制約。DESIGN_NOTES 269）。"""
        await asyncio.sleep(self.SCAN_CLEAR_SEC)
        cur = self.field.value or ""
        if self._consumed and not cur.startswith(self._consumed):
            self._consumed = ""
            return
        if not self._consumed or cur != self._consumed:
            return
        self._consumed = ""
        self.field.value = ""
        try:
            self.field.update()
        except Exception:  # noqa: BLE001  (画面から外れた欄：次に載るときは空で出る)
            pass

    def _on_focus(self, e=None):
        self.focused = True
        _bump_focus()

    def _on_tap_outside(self, e=None):
        return None

    def _on_blur(self, e=None):
        self.focused = False

    async def focus(self):
        """欄にフォーカスを戻す（ダイアログを閉じた後など）。"""
        try:
            await self.field.focus()
        except Exception:  # noqa: BLE001  (画面から外れた後など)
            pass

    async def _open_candidates(self):
        try:
            items = await self.candidates() if self.candidates else []
        except Exception as ex:  # noqa: BLE001
            self.ctx.notify(f"一覧を取得できません：{ex}", "error")
            return

        async def chosen(v):
            await call(self.on_scan, v)
            await self.focus()

        choice_dialog(self.ctx, "一覧から選ぶ（スキャンの代わり）", items, chosen,
                      empty_text="この場面で読めるものはありません")


def scan_field(holder: Any, key: str, hint: str, on_scan: Callable[[str], Any], *,
               candidates: Callable[[], Awaitable[list[dict]]] | None = None, autofocus: bool = True) -> ScanField:
    """画面（holder）ごと・key ごとに1つのスキャン欄を作り、描き直しでは同じ欄を使い続ける（reuse）。

        self.scan = C.scan_field(self, "tsumi_scan", "積む現品票をスキャン", self.on_scan, candidates=self.kouho)

    描き直しのたびに ScanField を作り直すと、Flutter 側でも欄が作り直され、その間に打たれた読取の文字が消える。
    使い続ける欄を Flutter へ送り直さないよう、画面の本文は set_body で載せる（DESIGN_NOTES 275）。文言が変わったときは描き直しの後に
    update_scan_hints(holder) を呼ぶ。autofocus=False は、ほかの欄がフォーカスを取る場面（棚卸の数量の入力中）に使う
    （autofocus は Flutter が欄を作るとき＝別の場面・タブから戻って本文を丸ごと送ったときに効く）。"""
    scans = holder.__dict__.setdefault("_scan_fields", {})
    sf = scans.get(key)
    if sf is None:
        sf = scans[key] = ScanField(holder.ctx, hint, on_scan, candidates=candidates, key=key, autofocus=autofocus)
    else:
        sf.reuse(hint, on_scan, candidates)
        if bool(sf.field.autofocus) != autofocus:
            sf.field.autofocus = autofocus
        # 画面から外れていた欄（タブ・場面を移って本文ごと送り直した）は、Flutter が欄を作り直す（前の欄は捨てて on_blur を
        # 送らない）。フォーカスを持っていたままの印を外し（残ると refocus_scan が「持っている」とみなして戻さない）、
        # 作ったばかりの欄として扱う（autofocus の欄＝数量の欄・この欄がフォーカスを取る前に refocus_scan が奪わない）。
        # DESIGN_NOTES 280
        try:
            index = _APP_CTX.page.session.index
        except Exception:  # noqa: BLE001  (テストの偽のページ)
            index = None
        if index is not None and index.get(sf.field._i) is not sf.field:
            sf.focused = False
            sf.born = _monotonic()
    return sf


def set_body(root: ft.Container, body: ft.Control, key: str, *, expand: bool = True) -> None:
    """画面の本文を差し替える（描き直し。root は画面の外枠の Container。この後に root.update()）。

    Flet 1.1.4 は Container の content（1つの子）を別の部品に替えると、key が同じでも中身をまるごと送り直す
    （object_patch.py の _compare_values：非 frozen で別の物なら replace）。送り直すと、使い続けている
    スキャン欄（scan_field）も Python が持っている少し前の値で作り直され、その間に打たれた文字が消える・
    フォーカスが外れる。リストの子なら同じ key どうしを突き合わせて差分だけを送る（_compare_lists の
    「rebuilt object scenario」）ので、本文は外枠の中の1列のリストに key つきで載せる（場面ごとに key を変える）。
    使い続けている部品は差分に含まれない（DESIGN_NOTES 275）。expand=False は高さを中身に合わせる（見出しの帯など）。"""
    slot = root.content
    if not (isinstance(slot, ft.Column) and getattr(slot, "data", None) == "_genpin_body_slot"):
        slot = ft.Column([], expand=expand, tight=not expand, spacing=0,
                         horizontal_alignment=ft.CrossAxisAlignment.STRETCH, data="_genpin_body_slot")
        root.content = slot
    slot.controls = [ft.Container(body, expand=expand, key=key)]


def update_body(root: ft.Control) -> None:
    """set_body の後の描き直し：root.update() の後、作り直した部品と使い続けている部品を、ふつうに送った部品と同じ
    状態に戻す（after_body_update。DESIGN_NOTES 275・278）。"""
    try:
        root.update()
    except Exception:  # noqa: BLE001  (まだページに載っていない)
        return
    after_body_update(root)


def after_body_update(root: ft.Control) -> None:
    """set_body で載せた本文を送った後の後始末（update_body。root.update 以外で送ったときはこれを呼ぶ）。

    同じ key の本文は前の本文と key で突き合わせて差分だけを送る（frozen の比較）。Flet 1.1.4 はそのとき、
    (1) 作り直した部品（と差分で足した部品）に _frozen の印を付け（以後その部品の update() は「Frozen control cannot
    be updated」）、(2) 前の状態の控え（__prev_lists・__prev_dicts・__prev_classes。部品を送るときの msgpack の
    符号化でしか作らず、_frozen の部品には作らない）を作らない。控えの無い部品は、祖先から update() しても下へ降りず、
    controls の append・付け替えの差分も空になる（例外も出ずに届かない。上部バーの「案内」が出なかった）。
    (3) 使い続けている部品（スキャン欄・移動の便番号の欄など。作り直した親の子として前の木にあったもの）を「外した
    部品」として部品表（page.session.index）から抜き、(4) 1つの子（Container の content）として使い続けた部品の親を
    付け直さない（その部品の update() が「Control must be added to the page first」）。

    ここで、印の付いた部品の印を外して Flet 自身の符号化の関数で控えを作り（送った直後の「ふつうに送った部品」と
    同じ状態。_dirty も送り済みなので空にする）、その下の使い続けている部品の親を付け直して部品表に戻す（DESIGN_NOTES
    278）。印の無い本文（場面が変わって新しい key で丸ごと送った本文）はふつうに送られているので何もしない。"""
    try:
        index = _APP_CTX.page.session.index
    except Exception:  # noqa: BLE001  (テストの偽のページ)
        index = None
    slot = getattr(root, "content", None)
    if isinstance(slot, ft.Column) and getattr(slot, "data", None) == "_genpin_body_slot":
        for box in slot.controls:
            if "_frozen" in box.__dict__:   # 同じ key で突き合わせた本文だけ
                _settle(box, slot, index)
    else:
        _settle(root, None, index)
    # フォーカスを持っていた入力欄が消えた・ボタンを押して手放した後は、スキャン欄へ戻す（DESIGN_NOTES 280）
    if not _input_holds_focus(index):
        refocus_scan()


_flet_enc = None   # Flet の msgpack の符号化の関数（_settle で控えを作るのに使う。出力は捨てる）


def _settle(top: Any, top_parent: Any, index: Any) -> None:
    """top 以下で、Flet が key で突き合わせた差分で印（_frozen）を付けた部品を「ふつうに送った部品」に戻し、その下で
    使い続けている部品の親を付け直して部品表に戻す（after_body_update。木は1回だけたどる）。

    Flet 1.1.4 の内部に頼るところ（Flet を上げたら tests/test_zt_scan_field.py の test_set_body_* で確かめる）：
    - 属性 _frozen（object_patch.DiffBuilder._dataclass_added が付ける）・_dirty・_parent・_i
    - 控えの属性名 __prev_lists・__prev_dicts・__prev_classes（object_patch._compare_dataclasses の非 frozen の比較が読む）
    - 控えを作るのは flet.messaging.protocol.configure_encode_object_for_msgpack の関数（部品1つを辞書にし、_frozen が
      無ければ控えを付ける。読むだけで before_update・_i の採番・did_mount などは起きない）。控えの作り方を写さず、
      Flet 自身の関数を部品ごとに呼ぶ（msgpack.packb で木ごと符号化すると、使い続けている部品の控えまで今の値で
      上書きし、まだ送っていない変更が失われる）。"""
    global _flet_enc
    import dataclasses

    from flet.controls.base_control import BaseControl

    if _flet_enc is None:
        from flet.messaging.protocol import configure_encode_object_for_msgpack

        _flet_enc = configure_encode_object_for_msgpack(BaseControl)
    enc = _flet_enc
    seen: set[int] = set()
    stack: list[tuple[Any, Any]] = [(top, top_parent)]   # (部品, いちばん近い親の部品)
    while stack:
        v, parent = stack.pop()
        if id(v) in seen:
            continue
        seen.add(id(v))
        d = v.__dict__
        if "_frozen" in d:   # 作り直した・足した部品：今の値が Flutter に届いている
            object.__delattr__(v, "_frozen")
            enc(v)   # 控え（__prev_*）を作る
            dirty = d.get("_dirty")
            if dirty:
                dirty.clear()
        # 印が無い部品＝使い続けている部品とその子孫（差分は送られていない。控え・_dirty は触らない）
        if isinstance(v, BaseControl):
            if parent is not None and parent is not v:
                pr = d.get("_parent")
                if pr is None or pr() is not parent:
                    v._parent = weakref.ref(parent)
            if index is not None and index.get(v._i) is not v:
                index[v._i] = v   # 使い続けている部品は Flet が部品表から抜いている（will_unmount は既定で何もしない）
            parent = v
        # 子：控え（Flutter が持っている子）をたどる。控えが無いときだけ dataclass の項目を見る
        pl, pd, pc = d.get("__prev_lists"), d.get("__prev_dicts"), d.get("__prev_classes")
        if pl is not None or pd is not None or pc is not None:
            kids: list = []
            for lst in (pl or {}).values():
                kids.extend(lst)
            for dct in (pd or {}).values():
                kids.extend(dct.values())
            kids.extend((pc or {}).values())
        else:
            kids = []
            for f in dataclasses.fields(v):
                if f.name.startswith("_") or f.metadata.get("skip", False):
                    continue
                x = getattr(v, f.name, None)
                if isinstance(x, (list, tuple)):
                    kids.extend(x)
                elif isinstance(x, dict):
                    kids.extend(x.values())
                elif x is not None:
                    kids.append(x)
        for x in kids:
            # 部品は全部たどる。部品でない値（Padding・Border など）は印の付いたものだけ（印の無い値は差分に関わって
            # おらず、Flet も外した部品を探すときにその中へ降りない）
            if isinstance(x, BaseControl) or ("_frozen" in getattr(x, "__dict__", ()) and dataclasses.is_dataclass(x)):
                stack.append((x, parent))


def update_scan_hints(holder: Any) -> None:
    """scan_field で使い続けている欄の文言の変更を送る（描き直しの差分には使い続けている部品の変更が入らない）。"""
    for sf in (holder.__dict__.get("_scan_fields") or {}).values():
        sf.update_hint()


_scan_ref = None   # 今のスキャン欄（ScanField の弱参照。いちばん新しく作ったか reuse したもの）
_scan_q: list = []   # 処理を待つ読取 [(ScanField, 値)]（前の読取の処理中に届いたもの）
_scan_state = {"busy": False, "hold": 0}   # busy＝読取の処理中、hold＝ボタンの処理中の数
_focus = {"gen": 0, "input": 0, "holder": None}   # 入力欄（ScanField・text_input）がフォーカスを得た回数（refocus_scan が
# 奪い返さない判定）と、今フォーカスを持っている text_input の部品の番号（_i。_input_holds_focus）


async def _scan_drain() -> None:
    """列に積んだ読取を順に処理する。前の読取の処理中・ボタンの処理中（_guarded。開始の登録の途中に読んだ部材を、
    開始前の状態で処理しない）は何もしない（それが終わったときにもう一度呼ぶ）。"""
    if _scan_state["busy"] or _scan_state["hold"]:
        return
    _scan_state["busy"] = True
    gen0 = _focus["gen"]
    try:
        while _scan_q and not _scan_state["hold"]:
            sf, val = _scan_q.pop(0)
            tgt = _scan_target(sf)
            if tgt is None:
                # 読んだ欄がもう画面に無い・ダイアログが開いている（ボタンの処理で場面が変わった・別の画面へ移った）：
                # 見えない場面のハンドラに渡さず捨てる（DESIGN_NOTES 269）
                from .context import log

                log("scan-drop", val, getattr(sf.field, "key", ""))
                continue
            try:
                await call(tgt.on_scan, val)
            except Exception as ex:  # noqa: BLE001
                report_exception(ex, "ScanField.on_scan")
    finally:
        _scan_state["busy"] = False
    # 読取の処理が数量の欄などへフォーカスを移したとき（棚卸の実棚数量）は奪い返さない。描き直しても同じスキャン欄を
    # 使い続けるので「作ったばかりの欄」の扱いでは防げない（DESIGN_NOTES 277）
    if _focus["input"] <= gen0:
        refocus_scan(delay=0, now=True)


def _scan_target(sf) -> "ScanField | None":
    """列から取り出した読取を渡す欄。前の読取で描き直した後は、同じ画面（ハンドラの持ち主が同じ）の今のスキャン欄で
    処理する（作業リストで開いたロットの作業画面で、続けて読んだ部材を処理するなど）。それ以外は読んだ欄がいま画面に
    載っていて使える（ダイアログが開いていない）ときだけその欄。どちらでもなければ None（捨てる。DESIGN_NOTES 269）。"""
    cur = _scan_ref() if _scan_ref else None
    if cur is not None and cur is not sf:
        owner = sf._owner()
        if owner is not None and cur._owner() is owner and _scan_usable(cur.ctx, cur):
            return cur
    return sf if _scan_usable(sf.ctx, sf) else None


def _bump_focus(e=None) -> None:
    _focus["gen"] += 1
    if e is not None:   # text_input の on_focus（ScanField は e なしで呼ぶ）
        _focus["input"] = _focus["gen"]
        _focus["holder"] = getattr(getattr(e, "control", None), "_i", None)
    else:
        _focus["holder"] = None


def _input_blur(e=None) -> None:
    """text_input がフォーカスを手放した（on_blur）。Flutter の TextField は欄の外を押すと（ボタン・行を押したとき）
    フォーカスを外す。部品の番号（_i）で比べる：同じ key で作り直した欄は前の欄の _i を受け継ぎ、届く on_blur は
    新しい部品のもの。"""
    i = getattr(getattr(e, "control", None), "_i", None)
    if i is not None and _focus["holder"] == i:
        _focus["holder"] = None


def _input_holds_focus(index: Any = "?") -> bool:
    """text_input が今フォーカスを持っているか（スキャン欄が奪わない）。最後にフォーカスを得た text_input が手放して
    おらず（on_blur が来ていない）、まだページにある（部品表に同じ _i がある。同じ key で作り直した欄は _i を受け継ぐ
    ので「ある」）とき。フォーカスを持ったまま欄が消えたとき、Flutter は on_blur を送らない（欄ごと捨てる）ので
    部品表で見る。部品表が読めないとき（テストの偽のページ）は on_blur だけで判定する（DESIGN_NOTES 280）。"""
    h = _focus["holder"]
    if h is None:
        return False
    if index == "?":
        try:
            index = _APP_CTX.page.session.index
        except Exception:  # noqa: BLE001
            index = None
    if index is None:
        return True
    if h in index:
        return True
    _focus["holder"] = None   # 消えた欄（もう on_blur も来ない）
    return False


def _monotonic() -> float:
    import time

    return time.monotonic()


def _in_tree(root: Any, target: Any, depth: int = 0) -> bool:
    if root is target:
        return True
    if depth > 60 or root is None:
        return False
    for attr in ("content", "controls"):
        v = getattr(root, attr, None)
        for x in (v if isinstance(v, list) else [v]):
            if isinstance(x, ft.Control) and _in_tree(x, target, depth + 1):
                return True
    return False


def _scan_usable(ctx, sf) -> bool:
    """スキャン欄にフォーカスを戻してよいか：ダイアログが開いていない、欄が今の画面にある。"""
    try:
        if _open_dialogs(ctx.page):
            return False
        sh = getattr(ctx, "shell", None)
        body = getattr(getattr(sh, "body", None), "content", None)
        return sh is None or _in_tree(body, sf.field)
    except Exception:  # noqa: BLE001
        return False


async def focus_scan_now() -> None:
    """今のスキャン欄に、待たずにフォーカスを戻す（ボタンを押したとき。_guarded）。持っているとき・作ったばかりの欄・
    ダイアログが開いているとき・欄が画面に無いときは何もしない。"""
    sf = _scan_ref() if _scan_ref else None
    ctx = _APP_CTX
    if sf is None or ctx is None or sf.focused or _monotonic() - sf.born < SCAN_NEW_SEC:
        return
    if _input_holds_focus():
        return   # 利用者が別の入力欄（数量の欄など）を押して、まだ持っている：そちらのフォーカスを奪わない。押した
        # ボタンへ移る前に Flutter が欄のフォーカスを外した（on_blur が届いた）・欄が消えたときは戻す（DESIGN_NOTES 280）
    if _scan_usable(ctx, sf):
        await sf.focus()


SCAN_NEW_SEC = 0.6   # 作ったばかりの欄（autofocus が効く前・on_focus が届く前）とみなす秒数


def refocus_scan(delay: float = 0.8, *, now: bool = True) -> bool:
    """今のスキャン欄にフォーカスを戻す（ボタンを押したとき・ダイアログを閉じた後・描き直した後・上部バーの操作の後。
    ダイアログが開いているあいだと、スキャン欄が今の画面に無いときは何もしない）。戻しにいったら True。

    - now=True：すぐに（今の処理の区切りで）戻す。描き直しても同じ欄を使い続けるので、押したボタンの処理の後を待たなくて
      よい（待つと、その間に読んだ値が入らない。DESIGN_NOTES 259）。作ったばかりの欄（SCAN_NEW_SEC 以内）にはすぐには
      戻さない（autofocus が効く前に focus() を重ねると、セマンティクスを有効にしたブラウザで入力が入らなくなる）。
    - delay 秒後にもう一度確かめ、まだ持っていなければ戻す（ダイアログが閉じ終わる前・作ったばかりの欄の保険）。
    - 欄がもうフォーカスを持っているとき（読取の Enter の後・autofocus が効いたとき）は何もしない。
    - 予約した後に利用者が別の入力欄（ScanField・text_input）を押してフォーカスを移していたら奪い返さない（世代で判定）。"""
    sf = _scan_ref() if _scan_ref else None
    ctx = _APP_CTX
    if sf is None or ctx is None:
        return False

    def ok() -> bool:
        return _scan_usable(ctx, sf)

    if not ok():
        return False
    gen = _focus["gen"]

    def need() -> bool:
        return ok() and not sf.focused and _focus["gen"] == gen and (_scan_ref() if _scan_ref else None) is sf

    async def _later():
        if now:
            await asyncio.sleep(0)
            if need() and _monotonic() - sf.born >= SCAN_NEW_SEC:
                await sf.focus()
        if delay:
            await asyncio.sleep(delay)
            if need():
                await sf.focus()

    spawn(_later)
    return True


class Tenkey:
    """テンキー（7 8 9 / 4 5 6 / 1 2 3 / クリア 0 ⌫）。数量の入力値 28〜40px の表示欄と組で使う。

        self.tk = Tenkey(on_key=self.key)       # key は "0".."9" / "C"（クリア）/ "BS"（1字消す）/ "."
        col.controls.append(self.tk.control)

    小数を使う品目なら decimal=True で「クリア」の代わりに「.」を出し、クリアは下段の外に置く。
    """

    def __init__(self, on_key: Callable[[str], Any], *, key_w: float = 96, key_h: float = 62, decimal: bool = False):
        def k(label: str, code: str, icon: str | None = None):
            content = ft.Icon(icon, size=28, color=T.TEXT) if icon else txt(label, T.FS_KEY if len(label) == 1 else 18,
                                                                          bold=True, align=ft.TextAlign.CENTER)
            return ft.Container(content, width=key_w, height=key_h, alignment=ft.Alignment.CENTER,
                                border=T.border_all(T.LINE_STRONG), border_radius=T.RADIUS + 2, bgcolor=T.SURFACE,
                                shadow=T.SHADOW_BAR, on_click=lambda e, c=code: _fire(c), ink=True, key=f"tk_{code}")

        def _fire(c):
            spawn(on_key, c)

        last = [k(".", ".") if decimal else k("クリア", "C"), k("0", "0"), k("", "BS", ft.Icons.BACKSPACE_OUTLINED)]
        rows = [[k(str(n), str(n)) for n in r] for r in ((7, 8, 9), (4, 5, 6), (1, 2, 3))] + [last]
        self.control = ft.Container(ft.Column([ft.Row(r, spacing=T.GAP) for r in rows], spacing=T.GAP, tight=True),
                                    width=3 * key_w + 2 * T.GAP)

    @staticmethod
    def apply(current: str, key: str, max_len: int = 9) -> str:
        """キーを入力中の文字列に適用した結果を返す（"" は空欄）。"""
        if key == "C":
            return ""
        if key == "BS":
            return current[:-1]
        if key == "." and ("." in current):
            return current
        if len(current) >= max_len:
            return current
        if current == "0" and key != ".":
            return key
        return current + key


# ---------------------------------------------------------------------------
# 一覧
# ---------------------------------------------------------------------------
def list_row(title: Any, *, leading: ft.Control | None = None, subtitle: str | None = None,
             trailing: Any = None, on_click: Handler = None, selected: bool = False, height: float = T.ROW_H,
             below: ft.Control | None = None, key: str | None = None, padding_h: float = 4) -> ft.Container:
    """行リストの1行（下に1pxの罫線、高さ 52 以上）。

    `list_row("めっき材", leading=ok_icon, subtitle="PL-MAT-11", trailing="2.48 / 2.48 kg")`
    selected=True で左に主操作色の棒と薄い地。below に行の下の補足（橙の文言など）を置ける。
    """
    main: list[ft.Control] = [title if isinstance(title, ft.Control) else txt(title, T.FS_BODY)]
    if subtitle:
        main.append(txt(subtitle, T.FS_SMALL, color=T.SUB))
    if below is not None:
        main.append(below)
    row: list[ft.Control] = []
    if leading is not None:
        row.append(leading)
    row.append(ft.Column(main, spacing=0, expand=True, tight=True))
    if trailing is not None:
        row.append(trailing if isinstance(trailing, ft.Control) else txt(trailing, T.FS_BODY))
    return ft.Container(
        ft.Row(row, spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        padding=ft.Padding.only(left=padding_h + (8 if selected else 0), right=padding_h, top=6, bottom=6),
        border=ft.Border.only(bottom=ft.BorderSide(1, T.LINE),
                              left=ft.BorderSide(4, T.PRIMARY) if selected else None),
        bgcolor=T.SELECTED_BG if selected else None, height=None, key=key,
        min_height=height,
        on_click=None if on_click is None else _guarded(on_click), ink=on_click is not None,
    )


def _table_head(row: ft.Row) -> ft.Container:
    """表の見出し行。テーマの HEAD_LINE があれば下に罫線（そのとき角丸は付けない：片側の枠と角丸は同じ Container に置けない）。"""
    line = T.HEAD_LINE
    return ft.Container(row, padding=ft.Padding.symmetric(horizontal=8, vertical=10), bgcolor=T.HEAD_BG,
                        border=T.border_bottom(line) if line else None,
                        border_radius=None if line else T.HEAD_RADIUS)


class Table:
    """表（見出し行＋データ行。行の高さ 52 以上、区切りは1pxの罫線）。

        t = Table([("現品票番号", 200), ("品名", 2), ("数量", 80, "right")], on_row_click=self.open_row)
        t.set_rows([[no_ctrl, "成形品", "500"], ...], keys=["JP1-...", ...])
        col.controls.append(t.control)

    列：(見出し, 幅) — 幅が 10 未満の整数なら expand の比率、それ以外は px。3つ目に "right" / "center"。
    セルは str か Control。on_row_click(key) は行の key（set_rows の keys。省略時は行番号）を受ける。
    """

    def __init__(self, columns: Sequence[tuple], *, on_row_click: Callable[[Any], Any] | None = None,
                 row_height: float = T.ROW_H, header_size: float = T.FS_SMALL, scroll: bool = True):
        self.columns = columns
        self.on_row_click = on_row_click
        self.row_height = row_height
        self.body = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO if scroll else None, expand=scroll)
        header = _table_head(ft.Row([self._cell(txt(c[0], header_size, color=T.SUB, bold=True), c) for c in columns],
                                    spacing=12))
        self.control = ft.Column([header, self.body], spacing=0, expand=scroll)

    @staticmethod
    def _cell(ctrl: ft.Control, col: tuple) -> ft.Control:
        w = col[1] if len(col) > 1 else 1
        align = col[2] if len(col) > 2 else "left"
        a = {"right": ft.Alignment.CENTER_RIGHT, "center": ft.Alignment.CENTER}.get(align, ft.Alignment.CENTER_LEFT)
        if isinstance(w, int) and w < 10:
            return ft.Container(ctrl, expand=w, alignment=a)
        return ft.Container(ctrl, width=w, alignment=a)

    def set_rows(self, rows: Iterable[Sequence[Any]], keys: Sequence[Any] | None = None,
                 empty_text: str = "ありません") -> None:
        """行を入れ替える（update は呼び出し側で）。"""
        rows = list(rows)
        self.body.controls.clear()
        if not rows:
            self.body.controls.append(ft.Container(txt(empty_text, T.FS_BODY, color=T.SUB),
                                                   padding=ft.Padding.symmetric(horizontal=8, vertical=18)))
        for i, r in enumerate(rows):
            k = keys[i] if keys else i
            cells = [self._cell(c if isinstance(c, ft.Control) else txt(c, T.FS_BODY), col)
                     for c, col in zip(r, self.columns)]
            handler = None
            if self.on_row_click:
                handler = _guarded(lambda kk=k: self.on_row_click(kk))
            self.body.controls.append(ft.Container(
                ft.Row(cells, spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding.symmetric(horizontal=8, vertical=4), border=T.border_bottom(),
                min_height=self.row_height, on_click=handler,
                ink=handler is not None, key=f"row_{k}"))


class SelTable:
    """選択中の行に印を付ける表（Table と同じ見た目に、選択の印＝左の主操作色の棒と薄い地を足したもの）。
    在庫照会・マスタ参照で使う。

        t = SelTable([("現品票番号", 200), ("品名", 2), ("数量", 80, "right")], on_click=self.pick, key="lot")
        t.set_rows(rows, keys=[...], selected=self.sel, foot=[...])   # foot は合計行（任意）

    列：(見出し, 幅[, "right"/"center"]) — 幅が 10 未満の整数なら expand の比率、それ以外は px。
    on_click(key) は行の key（keys 省略時は行番号）を受ける。例外は report_exception に回す。
    """

    def __init__(self, columns: Sequence[tuple], on_click: Callable[[Any], Any] | None = None, *,
                 scroll: bool = True, key: str = "t"):
        self.columns = columns
        self.on_click = on_click
        self.key = key
        self.body = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO if scroll else None, expand=scroll)
        head = _table_head(ft.Row([self._cell(txt(c[0], T.FS_SMALL, color=T.SUB, bold=True), c) for c in columns],
                                  spacing=12))
        self.control = ft.Column([head, self.body], spacing=0, expand=scroll)

    @staticmethod
    def _cell(ctrl, col):
        w = col[1] if len(col) > 1 else 1
        a = {"right": ft.Alignment.CENTER_RIGHT, "center": ft.Alignment.CENTER}.get(col[2] if len(col) > 2 else "",
                                                                                   ft.Alignment.CENTER_LEFT)
        if isinstance(w, int) and w < 10:
            return ft.Container(ctrl, expand=w, alignment=a)
        return ft.Container(ctrl, width=w, alignment=a)

    def set_rows(self, rows, keys=None, selected=None, empty_text="ありません", foot: Sequence | None = None):
        """行を入れ替える（update は呼び出し側で）。selected の key の行に印を付ける。"""
        rows = list(rows)
        keys = list(keys) if keys is not None else list(range(len(rows)))
        self.body.controls.clear()
        if not rows:
            self.body.controls.append(ft.Container(txt(empty_text, T.FS_BODY, color=T.SUB),
                                                   padding=ft.Padding.symmetric(horizontal=8, vertical=18)))
        for i, (r, k) in enumerate(zip(rows, keys)):
            sel = selected is not None and k == selected
            cells = [self._cell(c if isinstance(c, ft.Control) else txt(c, T.FS_BODY), col)
                     for c, col in zip(r, self.columns)]
            self.body.controls.append(ft.Container(
                ft.Row(cells, spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding.only(left=4 if sel else 8, right=8, top=4, bottom=4),
                border=ft.Border.only(bottom=ft.BorderSide(1, T.LINE),
                                      left=ft.BorderSide(4, T.PRIMARY) if sel else None),
                bgcolor=T.SELECTED_BG if sel else None, min_height=T.ROW_H,
                on_click=(lambda e, kk=k: spawn(self.on_click, kk)) if self.on_click else None,
                ink=self.on_click is not None, key=f"{self.key}_{i}"))
        if foot:
            cells = [self._cell(c if isinstance(c, ft.Control) else txt(c, T.FS_BODY, bold=True), col)
                     for c, col in zip(foot, self.columns)]
            self.body.controls.append(ft.Container(ft.Row(cells, spacing=12), border=T.border_top(T.LINE_STRONG),
                                                   padding=ft.Padding.symmetric(horizontal=8, vertical=12)))
        return self


class FrozenTable:
    """左の列を固定し、右の列だけを横に送る表（列の多い受払表）。選択の印は SelTable と同じ。

        t = FrozenTable([("品目", 200), ("拠点・工程", 170)], [("期首残", 92, "right"), ...], on_click=self.pick, key="uh")
        t.set_rows(rows, keys=[...], selected=self.sel)   # rows の各行＝固定側の列＋送る側の列を続けて並べたもの

    固定側（fixed）と送る側（scroll。横に送る Row）は同じ縦の送り（control の Column）に入り、行・見出しの高さを
    row_h・HEAD_H にそろえるので、縦に送っても行がずれない（セルは1〜2行に収める）。送る側の右端には続きがあることを
    示す影と「›」を重ね（押すと右へ送る）、右端まで送ると消す。列の幅は px だけ（比率は使えない）。
    部品の key：f"{key}_{i}"（固定側の行）、f"{key}_s_{i}"（送る側の行）、f"{key}_fixed"・f"{key}_scroll"（両側）、
    f"{key}_shade"（右端の影）。
    """
    HEAD_H = 40
    PAD = 8
    GAP = 12

    def __init__(self, fixed: Sequence[tuple], scroll: Sequence[tuple], on_click: Callable[[Any], Any] | None = None, *,
                 row_h: int | None = None, key: str = "t", avail_w: float | None = None):
        self.fixed, self.scroll_cols = list(fixed), list(scroll)
        self.on_click = on_click
        self.key = key
        self.row_h = row_h or T.ROW_H
        self.fixed_w = self._width(self.fixed)
        self.scroll_w = self._width(self.scroll_cols)
        self.left = ft.Column(spacing=0, width=self.fixed_w)
        self.right = ft.Column(spacing=0, width=self.scroll_w)
        self.empty = ft.Container()
        # 横に送る側。avail_w（送る側に使える幅の見込み）が送る側の幅より狭ければ、最初から影を出す（大きさ・送りの
        # 通知で正しい状態に直す）
        self.viewport_w = avail_w
        self.at_end = False
        self.hrow = ft.Row([self.right], scroll=ft.ScrollMode.AUTO, spacing=0, scroll_interval=120,
                           on_scroll=self._on_scroll, key=f"{key}_scroll",
                           vertical_alignment=ft.CrossAxisAlignment.START)
        self.shade = ft.Container(
            ft.Container(ft.Icon(ft.Icons.CHEVRON_RIGHT, size=20, color=T.PRIMARY_DARK), height=self.HEAD_H,
                         alignment=ft.Alignment.CENTER),
            width=22, alignment=ft.Alignment.TOP_CENTER, right=0, top=0, bottom=0,
            gradient=ft.LinearGradient(colors=["#ffffff,0.0", T.SCROLL_SHADE], begin=ft.Alignment.CENTER_LEFT,
                                       end=ft.Alignment.CENTER_RIGHT),
            on_click=lambda e: spawn(self.page_right), tooltip="右へ送る", key=f"{key}_shade",
            visible=self._overflow())
        scroll_side = ft.Container(ft.Stack([self.hrow, self.shade]), expand=True, on_size_change=self._on_size,
                                   key=f"{key}_scroll_side")
        fixed_side = ft.Container(self.left, border=ft.Border.only(right=ft.BorderSide(1, T.LINE_STRONG)),
                                  key=f"{key}_fixed")
        self.control = ft.Column([ft.Row([fixed_side, scroll_side], spacing=0,
                                         vertical_alignment=ft.CrossAxisAlignment.START),
                                  self.empty], spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)

    def _width(self, cols) -> float:
        return sum(c[1] for c in cols) + self.GAP * max(0, len(cols) - 1) + 2 * self.PAD

    def _overflow(self) -> bool:
        return bool(self.viewport_w is not None and self.viewport_w + 1 < self.scroll_w and not self.at_end)

    def _set_shade(self):
        v = self._overflow()
        if self.shade.visible != v:
            self.shade.visible = v
            try:
                self.shade.update()
            except Exception:  # noqa: BLE001  (まだ画面に載っていない)
                pass

    def _on_size(self, e):
        if getattr(e, "width", None):
            self.viewport_w = e.width
            self._set_shade()

    def _on_scroll(self, e):
        mx = getattr(e, "max_scroll_extent", None)
        px = getattr(e, "pixels", None)
        if mx is None or px is None:
            return
        self.at_end = px >= mx - 2
        self._set_shade()

    async def page_right(self):
        """右へ送る（送る側の見える幅の 3/4。影の「›」を押したとき）。"""
        await self.hrow.scroll_to(delta=max(200, (self.viewport_w or 600) * 0.75), duration=250)

    def _head(self, cols, side: str) -> ft.Control:
        line = T.HEAD_LINE
        r = T.HEAD_RADIUS if not line else 0
        radius = (ft.BorderRadius.only(top_left=r, bottom_left=r) if side == "fixed"
                  else ft.BorderRadius.only(top_right=r, bottom_right=r)) if r else None
        return ft.Container(ft.Row([SelTable._cell(txt(c[0], T.FS_SMALL, color=T.SUB, bold=True, no_wrap=True), c)
                                    for c in cols], spacing=self.GAP),
                            height=self.HEAD_H, padding=ft.Padding.symmetric(horizontal=self.PAD), bgcolor=T.HEAD_BG,
                            border=T.border_bottom(line) if line else None, border_radius=radius)

    def _row(self, cells, cols, k, i: int, sel: bool, side: str) -> ft.Control:
        fixed = side == "fixed"
        return ft.Container(
            ft.Row([SelTable._cell(c if isinstance(c, ft.Control) else txt(c, T.FS_SUB, no_wrap=True), col)
                    for c, col in zip(cells, cols)], spacing=self.GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            height=self.row_h, padding=ft.Padding.only(left=(4 if sel else self.PAD) if fixed else self.PAD,
                                                       right=self.PAD),
            border=ft.Border.only(bottom=ft.BorderSide(1, T.LINE),
                                  left=ft.BorderSide(4, T.PRIMARY) if (sel and fixed) else None),
            bgcolor=T.SELECTED_BG if sel else None,
            on_click=(lambda e, kk=k: spawn(self.on_click, kk)) if self.on_click else None,
            ink=self.on_click is not None, key=f"{self.key}_{i}" if fixed else f"{self.key}_s_{i}")

    def set_rows(self, rows, keys=None, selected=None, empty_text="ありません"):
        """行を入れ替える（update は呼び出し側で）。各行は固定側の列＋送る側の列。"""
        rows = list(rows)
        keys = list(keys) if keys is not None else list(range(len(rows)))
        nf = len(self.fixed)
        self.left.controls = [self._head(self.fixed, "fixed")]
        self.right.controls = [self._head(self.scroll_cols, "scroll")]
        for i, (r, k) in enumerate(zip(rows, keys)):
            sel = selected is not None and k == selected
            self.left.controls.append(self._row(r[:nf], self.fixed, k, i, sel, "fixed"))
            self.right.controls.append(self._row(r[nf:], self.scroll_cols, k, i, sel, "scroll"))
        self.empty.content = (ft.Container(txt(empty_text, T.FS_BODY, color=T.SUB),
                                           padding=ft.Padding.symmetric(horizontal=8, vertical=18)) if not rows else None)
        return self


def tabs(items: Sequence[tuple[str, Any]], selected: int, on_select: Callable[[int], Any]) -> ft.Control:
    """タブ（文字＋件数の小札。選択中は主操作色の文字と下に3pxの棒）。items=[("着手できる", 4), ("作業中", 1)]。
    LAYOUT="smartcraft" では丸い切替（淡い地の上に並べ、選択中は白い丸が浮く）。押せる部品の key はどちらも tab_<i>。"""
    if is_smartcraft():
        pills = []
        for i, (label, count) in enumerate(items):
            sel = i == selected
            row = [txt(label, T.FS_BODY, bold=True, color=T.PRIMARY_DARK if sel else T.SUB, no_wrap=True)]
            if count is not None and count != "":
                row.append(ft.Container(txt(count, T.FS_SMALL, bold=True, color="#ffffff" if sel else T.SUB),
                                        bgcolor=T.PRIMARY if sel else T.DISABLED_BG, border_radius=999,
                                        padding=ft.Padding.symmetric(horizontal=8, vertical=1)))
            pills.append(ft.Container(
                ft.Row(row, spacing=8, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                height=42, padding=ft.Padding.symmetric(horizontal=18), border_radius=999,
                bgcolor=T.SURFACE if sel else None, shadow=T.SHADOW_BAR if sel else None,
                on_click=_guarded(lambda ii=i: on_select(ii)), ink=True, key=f"tab_{i}"))
        return ft.Row([ft.Container(ft.Row(pills, spacing=4, tight=True), bgcolor=T.PANEL_BG, border_radius=999,
                                    border=T.border_all(), padding=4)])
    ctrls = []
    for i, (label, count) in enumerate(items):
        sel = i == selected
        row: list[ft.Control] = [txt(label, T.FS_BODY + 1, bold=sel, color=T.TAB_SEL_TEXT if sel else T.SUB)]
        if count is not None and count != "":
            row.append(ft.Container(txt(count, T.FS_SMALL, bold=True, color="#ffffff" if sel else T.SUB),
                                    bgcolor=T.PRIMARY if sel else T.DISABLED_BG, border_radius=10,
                                    padding=ft.Padding.symmetric(horizontal=8, vertical=1)))
        ctrls.append(ft.Container(
            ft.Row(row, spacing=8, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding.symmetric(horizontal=18, vertical=12),
            border=ft.Border.only(bottom=ft.BorderSide(3, T.PRIMARY if sel else "#00000000")),
            on_click=_guarded(lambda ii=i: on_select(ii)), ink=True, key=f"tab_{i}"))
    return ft.Container(ft.Row(ctrls, spacing=0), border=T.border_bottom())


def view_switch(items: Sequence[str], selected: int, on_select: Callable[[int], Any], *,
                keys: Sequence[str] | None = None) -> ft.Control:
    """見方の切替（例：工程の流れ／部材表、並び順）。タブより一段小さい、つながった枠のボタン（選択中は淡い地と主操作色の
    太字）。LAYOUT="smartcraft" では丸い切替のタブと見分けられるよう、文字＋下線の小さいタブにする。
    on_select(i)。押せる部品の key は keys[i]（無ければ vs_<i>）。"""
    keys = list(keys or [f"vs_{i}" for i in range(len(items))])
    if is_smartcraft():
        segs = []
        for i, t in enumerate(items):
            sel = i == selected
            segs.append(ft.Container(
                txt(t, T.FS_SUB, bold=sel, color=T.PRIMARY_DARK if sel else T.SUB, no_wrap=True),
                height=T.BTN_H - 8, padding=ft.Padding.symmetric(horizontal=12), alignment=ft.Alignment.CENTER,
                border=ft.Border.only(bottom=ft.BorderSide(2, T.PRIMARY if sel else "#00000000")),
                on_click=_guarded(lambda ii=i: on_select(ii)), ink=True, key=keys[i]))
        return ft.Row(segs, spacing=2, tight=True)
    segs = []
    for i, t in enumerate(items):
        sel = i == selected
        segs.append(ft.Container(
            txt(t, T.FS_SUB, bold=sel, color=T.PRIMARY_DARK if sel else T.TEXT, no_wrap=True),
            height=T.BTN_H - 8, padding=ft.Padding.symmetric(horizontal=12), alignment=ft.Alignment.CENTER,
            bgcolor=T.SELECTED_BG if sel else T.SURFACE,
            border=ft.Border.only(left=ft.BorderSide(1, T.LINE_STRONG)) if i else None,
            on_click=_guarded(lambda ii=i: on_select(ii)), ink=True, key=keys[i]))
    return ft.Container(ft.Row(segs, spacing=0, tight=True), border=T.border_all(T.LINE_STRONG),
                        border_radius=T.BTN_RADIUS or T.RADIUS, clip_behavior=ft.ClipBehavior.HARD_EDGE)


def filter_bar(fields: Sequence[dict], *, on_clear: Handler = None, clear_disabled: bool = False,
               lead: Sequence[ft.Control] | None = None) -> ft.Control:
    """絞り込みの帯。fields=[{"key", "label", "value"（今の値の表示。未指定は「すべて」）, "active", "on_click"}]。
    lead は項目の前に置くもの（検索欄など。SAP Fiori風では filter_field で包んだ欄を渡すとラベルの高さがそろう）。

    標準・SmartHR風：「所有法人：すべて」の形のボタンを横に並べる（選んでいる条件は選択中の枠）。
    LAYOUT="fiori"：SAP Fiori のフィルターバー（ラベルを上に置いた値の欄＋値の候補の記号。条件は選ぶとすぐ効く）。
    LAYOUT="smartcraft"：枠線の上にラベルが浮く欄を横に並べる（選ぶとすぐ効く。検索ボタンなし）。
    どれも押せる部品の key は f_<key>、クリアは f_clear。"""
    if is_smartcraft():
        cells: list[ft.Control] = list(lead or [])
        for f in fields:
            cells.append(float_field(f["label"], f.get("value") or "すべて", f["on_click"], active=bool(f.get("active")),
                                     key=f"f_{f['key']}", expand=1))
        cells.append(button("条件をクリア", on_clear, kind="text", disabled=clear_disabled, width=140,
                            height=T.BTN_H - 6, key="f_clear"))
        return ft.Row(cells, spacing=14, vertical_alignment=ft.CrossAxisAlignment.END)
    fiori = T.LAYOUT == "fiori"
    ctrls: list[ft.Control] = list(lead or [])
    for f in fields:
        shown = f.get("value") or "すべて"
        if not fiori:
            ctrls.append(button(f"{f['label']}：{shown}", f["on_click"], selected=bool(f.get("active")),
                                icon=ft.Icons.FILTER_LIST, size=T.FS_BODY, expand=1, key=f"f_{f['key']}"))
            continue
        on = bool(f.get("active"))
        field = ft.Container(
            ft.Row([txt(shown, T.FS_BODY, color=T.TEXT if on else T.SUB, bold=on, max_lines=1, expand=True),
                    ft.Icon(ft.Icons.EXPAND_MORE, size=22, color=T.PRIMARY_DARK)],
                   spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            height=T.BTN_H - 8, bgcolor=T.SURFACE, border=T.border_all(T.FIELD_LINE or T.LINE_STRONG),
            border_radius=4, padding=ft.Padding.only(left=12, right=8),
            on_click=_guarded(f["on_click"]), ink=True, key=f"f_{f['key']}")
        ctrls.append(filter_field(f["label"], field, expand=1))
    clear = button("条件をクリア" if not fiori else "クリア", on_clear, kind="text", disabled=clear_disabled,
                   width=130 if not fiori else 100, height=T.BTN_H if not fiori else T.BTN_H - 8, key="f_clear")
    if not fiori:
        return ft.Row(ctrls + [clear], spacing=T.GAP)
    return ft.Container(ft.Row(ctrls + [clear], spacing=16, vertical_alignment=ft.CrossAxisAlignment.END),
                        padding=ft.Padding.only(bottom=6))


# ---------------------------------------------------------------------------
# SAP Fiori の型（T.LAYOUT == "fiori" のときに画面が使う。docs/ui-patterns/styles/S2_fiori.md）
#
# 画面は `if C.is_fiori():` で組み方を分け、Fiori 側はここの部品だけで組む（標準・SmartHR風の組み方には触らない）。
# 一覧＋詳細の画面は fcl（Flexible Column Layout）：左の列＝list_toolbar＋表、右の列＝column_page(header=object_header,
# body=obj_section の並び, footer=footer_bar)。fcl を返す画面はモジュールに FIORI_SURFACE = True を置く
# （シェルが白いカードに載せない。列がそれぞれ白い面になる）。
# ---------------------------------------------------------------------------
def is_fiori() -> bool:
    """今のテーマが SAP Fiori風の組み方か。"""
    return T.LAYOUT == "fiori"


def column_page(body: ft.Control, *, header: ft.Control | None = None, footer: ft.Control | None = None,
                scroll: bool = True, padding: float = 16, key: str | None = None) -> ft.Control:
    """1つの列（または1枚のページ）：上に見出し（object_header など）、中身（縦に送れる）、下にフッター（footer_bar）。"""
    parts: list[ft.Control] = []
    if header is not None:
        parts.append(header)
    inner = body if not scroll else ft.Column([body], scroll=ft.ScrollMode.AUTO, expand=True,
                                               horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    parts.append(ft.Container(inner, expand=True, padding=padding))
    if footer is not None:
        parts.append(footer)
    return ft.Column(parts, spacing=0, expand=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, key=key)


FCL_2COL_MIN_W = 1280   # これより狭い画面では、一覧と詳細の2列をやめて詳細を全幅にする（Fiori の FCL：tablet では列を減らす）
FCL_3COL_MIN_W = 1440   # これより狭い画面では、3列を2列にする（いちばん左の列を畳む）


def fcl_wide(ctx, min_w: int = FCL_2COL_MIN_W) -> bool:
    """今の画面の幅で、その数の列を並べられるか（描くときの幅で決める。幅を変えたら次に描き直すときに効く）。"""
    return (getattr(ctx.page, "width", None) or 1280) >= min_w


def fcl(begin: ft.Control, mid: ft.Control | None = None, *, end: ft.Control | None = None,
        ratio: Sequence[int] = (4, 6)) -> ft.Control:
    """Flexible Column Layout：列をそれぞれ白い面にして横に並べる（begin＝一覧、mid＝詳細、end＝さらに詳細）。
    mid を省くと begin だけを全幅に。ratio は expand の比（列の数に合わせて2つか3つ）。
    戻り値には data={"fcl": True} の印が付く（fiori_page が自分で面を持つ中身として扱う）。"""
    cols = [c for c in (begin, mid, end) if c is not None]
    ratio = list(ratio) + [ratio[-1]] * (len(cols) - len(ratio))
    return ft.Row([ft.Container(c, expand=r, bgcolor=T.SURFACE, border_radius=T.RADIUS_CARD, shadow=T.SHADOW_CARD,
                                clip_behavior=ft.ClipBehavior.HARD_EDGE)
                   for c, r in zip(cols, ratio)],
                  spacing=12, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH, data={"fcl": True})


def list_column(title: str, count: Any, body: ft.Control, *, filt: ft.Control | None = None,
                head: Sequence[ft.Control] | None = None, actions: Sequence[ft.Control] | None = None,
                footer: ft.Control | None = None) -> ft.Control:
    """一覧の列（fcl の begin）：絞り込み（filt）＋表のツールバー「題（件数）」と操作＋head（スキャン欄など）＋一覧（伸びる）。
    footer を渡すと列の下にフッター（選んだ行への操作など）。"""
    parts: list[ft.Control] = ([filt] if filt is not None else []) + [list_toolbar(title, count, actions=actions)]
    parts += list(head or [])
    parts.append(ft.Container(body, expand=True))
    inner = ft.Container(ft.Column(parts, spacing=10, expand=True), padding=16, expand=True)
    if footer is None:
        return inner
    return ft.Column([inner, footer], spacing=0, expand=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)


def select_list(items: Sequence[dict], selected: Any, on_select: Callable[[Any], Any], *, key: str) -> ft.Control:
    """列いっぱいの選択リスト（一覧の列で、選ぶと右の列に詳細を出すもの）。
    items=[{"value", "label", "sub"?, "color"?, "tags"?}]。tags（状態の小札などの部品）は表示名の下に横に並べる。
    行の key は f"{key}_{i}"。"""
    rows = [list_row(txt(it["label"], T.FS_BODY, bold=it["value"] == selected, color=it.get("color")),
                     subtitle=it.get("sub"), selected=it["value"] == selected,
                     below=ft.Row(list(it["tags"]), spacing=6, run_spacing=4, wrap=True) if it.get("tags") else None,
                     on_click=lambda v=it["value"]: on_select(v), key=f"{key}_{i}")
            for i, it in enumerate(items)]
    return ft.Column(rows or [empty_state("ありません")], spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)


def object_page(header: ft.Control, sections: Sequence[ft.Control], *, footer: ft.Control | None = None,
                top: Sequence[ft.Control] | None = None) -> ft.Control:
    """詳細の列（Object page）：見出し（object_header）、セクション（obj_section）の並び、フッター（footer_bar）。
    top はセクションの前に置くもの（次にすること・エラーの面など）。
    見出しが object_header なら Fiori の Dynamic page の形にする：表題（と表題の右の操作）は列の上に残し、札・要点の項目は
    セクションと一緒に送る（送ると見出しが畳まれる）。見出しとフッターで列の高さを使い切り、セクションが見えなくならないように。"""
    secs = ft.Column(list(top or []) + list(sections), spacing=24, tight=True)
    parts = header.data.get("obj_header") if isinstance(getattr(header, "data", None), dict) else None
    if not parts or parts["content"] is None:
        return column_page(secs, header=header, footer=footer)
    return column_page(ft.Column([parts["content"], ft.Container(secs, padding=16)], spacing=0, tight=True,
                                 horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                       header=parts["title"], footer=footer, padding=0)


def empty_page(text: str, *, hint: str | None = None) -> ft.Control:
    """何も選んでいない詳細の列：空の表示（text）と、次にすること（hint。案内が入のときだけ見える）。"""
    return column_page(ft.Column([empty_state(text)] + ([next_step(hint)] if hint else []), tight=True))


def filter_field(label: str, control: ft.Control, *, expand: bool | int | None = None) -> ft.Control:
    """ラベルを上に置いた絞り込み・入力の欄（フィルターバーの1項目。文字の入力欄などを入れる）。"""
    return ft.Column([txt(label, T.FS_SMALL, color=T.SUB), control], spacing=4, tight=True, expand=expand)


def fiori_page(body: ft.Control, *, tabs: ft.Control | None = None, own_surface: bool | None = None) -> ft.Control:
    """FIORI_SURFACE の画面の外枠：上に白い帯（tabs。icon tab bar のほか、絞り込みや起点の見出しを載せてもよい）、
    下に中身。中身が fcl なら列がそれぞれ白い面なのでそのまま、それ以外は白い面に載せる（own_surface で上書きできる）。"""
    if own_surface is None:
        own_surface = isinstance(getattr(body, "data", None), dict) and bool(body.data.get("fcl"))
    parts: list[ft.Control] = []
    if tabs is not None:
        parts.append(ft.Container(tabs, bgcolor=T.SURFACE, border_radius=T.RADIUS_CARD, shadow=T.SHADOW_CARD,
                                  padding=ft.Padding.only(left=12, right=12, top=4)))
    parts.append(body if own_surface else ft.Container(body, expand=True, **T.card_style(padding=ft.Padding.all(18))))
    return ft.Column(parts, spacing=12, expand=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)


def _attr(label: str, value: Any) -> ft.Control:
    v = value if isinstance(value, ft.Control) else txt("—" if value in (None, "") else value, T.FS_BODY, bold=True)
    return ft.Column([txt(label, T.FS_SMALL, color=T.SUB), v], spacing=2, tight=True)


def object_header(title: Any, *, sub: str | None = None, tags: Sequence[ft.Control] | None = None,
                  attrs: Sequence[tuple[str, Any]] | None = None, actions: Sequence[ft.Control] | None = None,
                  key: str | None = None) -> ft.Control:
    """Object page の見出し：大きな表題（現品票番号・コードなど。Control も可）、その下に補足、状態の札（tags）、
    要点の項目（attrs＝[(ラベル, 値)]。横に並べ、幅が足りなければ折り返す）。actions は表題の右（見出しのツールバー）。"""
    t = title if isinstance(title, ft.Control) else txt(title, T.FS_H1, bold=True, key=key)
    top: list[ft.Control] = [ft.Column([t] + ([txt(sub, T.FS_SUB, color=T.SUB)] if sub else []), spacing=0, tight=True)]
    if actions:
        # 操作が多くて列に入らなければ、操作どうしも折り返す（はみ出さない）。
        # 折り返す行の中では alignment のある Container が横いっぱいに広がるので、ボタンは文字の幅にする
        for a in actions:
            if isinstance(a, ft.Container) and _btn_kind(a) and not a.width and not a.expand:
                a.alignment = None
        top.append(ft.Row(list(actions), spacing=8, run_spacing=6, tight=True, wrap=True))
    # 狭い列では操作を表題の下へ折り返す（表題を切らない）
    title_row = ft.Row(top, spacing=12, run_spacing=6, wrap=True, alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                       vertical_alignment=ft.CrossAxisAlignment.START)
    rows: list[ft.Control] = []
    if tags:
        rows.append(ft.Row(list(tags), spacing=6, wrap=True))
    if attrs:
        rows.append(ft.Row([_attr(l, v) for l, v in attrs], spacing=32, run_spacing=10, wrap=True,
                           vertical_alignment=ft.CrossAxisAlignment.START))
    # object_page は表題と残り（札・要点）を分けて使う（data の obj_header）。それ以外ではこの1枚の見出しのまま
    split = {"title": ft.Container(title_row, bgcolor=T.SURFACE, border=None if rows else T.border_bottom(),
                                   padding=ft.Padding.only(left=20, right=16, top=16, bottom=10 if rows else 14)),
             "content": ft.Container(ft.Column(rows, spacing=10, tight=True), bgcolor=T.SURFACE, border=T.border_bottom(),
                                     padding=ft.Padding.only(left=20, right=16, bottom=14)) if rows else None}
    return ft.Container(ft.Column([title_row] + rows, spacing=10, tight=True), bgcolor=T.SURFACE, border=T.border_bottom(),
                        padding=ft.Padding.only(left=20, right=16, top=16, bottom=14), data={"obj_header": split})


def obj_section(title: str, content: ft.Control | Sequence[ft.Control], *, count: Any = None,
                actions: Sequence[ft.Control] | None = None, key: str | None = None,
                expand: bool | int | None = None) -> ft.Control:
    """Object page のセクション（題＋中身）。count を渡すと「題（件数）」（題の右に件数の札を別に置くときは count を省く）。
    expand=True で縦に伸び、最後の中身（表など）が残りの高さを使う（column_page(scroll=False) の中で使う）。"""
    head: list[ft.Control] = [txt(f"{_tr(title)}（{count}）" if count is not None else title, T.FS_BODY + 1, bold=True,
                                  expand=True)]
    if actions:
        head.extend(actions)
    body = list(content) if isinstance(content, (list, tuple)) else [content]
    if expand and body:
        body[-1] = ft.Container(body[-1], expand=True)
    return ft.Column([ft.Row(head, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER), *body], spacing=10,
                     tight=not expand, expand=expand, key=key)


def list_toolbar(title: str, count: Any = None, *, actions: Sequence[ft.Control] | None = None) -> ft.Control:
    """表のツールバー：左に「題（件数）」、右に表に効く操作（新規・絞り込みの切替など）。"""
    row: list[ft.Control] = [txt(f"{_tr(title)}（{count}）" if count is not None else title, T.FS_BODY + 1, bold=True,
                                 expand=True, max_lines=1)]
    if actions:
        row.extend(actions)
    return ft.Container(ft.Row(row, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                        padding=ft.Padding.only(bottom=4))


def footer_bar(actions: Sequence[ft.Control], *, lead: Sequence[ft.Control] | None = None,
               layout: str = "row") -> ft.Control:
    """フッターツールバー：終える操作（登録・確定・保存など）を右寄せで並べる。強調ボタン（primary）は右端に1つ。
    lead は左に置くもの（選んでいる対象の表示など）。layout：
      "row"＝1行（既定）／"wrap"＝狭い列でボタンが多いとき（ボタンを文字の幅に詰め、それでも入らなければ右寄せのまま折り返す）／"stack"＝縦に積む（行の操作が多い Object page）。
    並び（row・wrap）は渡した順によらず部品の側で決める：取消・削除など壊す操作（kind="danger"）は左へ離し、
    強調ボタン（kind="primary"）は右端。そのほかは渡した順のまま間に置く。"""
    if layout != "stack":
        actions = _footer_order(actions)
    if layout == "stack":
        inner: ft.Control = ft.Column(list(lead or []) + list(actions), spacing=8, tight=True)
    elif layout == "wrap":
        # Fiori のフッターのボタンは文字の幅（決め打ちの幅のままだと、狭い列で2段に折り返してセクションの高さを奪う）
        for a in actions:
            if isinstance(a, ft.Container) and a.width and not a.expand:
                # alignment があると Flutter の Container は横に広がるので外す（高さは決めてあり、中の Row が縦の中央にそろえる）
                a.width, a.alignment = None, None
                a.padding = ft.Padding.symmetric(horizontal=18)
        danger = [a for a in actions if _btn_kind(a) == "danger"]
        rest = [a for a in actions if _btn_kind(a) != "danger"]
        gap = [ft.Container(width=16)] if danger and rest else []   # 壊す操作と、ほかの操作の間を空ける
        inner = ft.Row(list(lead or []) + danger + gap + rest, spacing=8, run_spacing=8, wrap=True,
                       alignment=ft.MainAxisAlignment.END, vertical_alignment=ft.CrossAxisAlignment.CENTER)
    else:
        danger = [a for a in actions if _btn_kind(a) == "danger"]
        rest = [a for a in actions if _btn_kind(a) != "danger"]
        inner = ft.Row(list(lead or []) + danger + [ft.Container(expand=True)] + rest, spacing=T.GAP,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER)
    return ft.Container(inner, bgcolor=T.SURFACE, border=T.border_top(),
                        padding=ft.Padding.symmetric(horizontal=16, vertical=10))


def _btn_kind(c: ft.Control) -> str | None:
    """button() で作ったボタンの kind（ほかの部品は None）。"""
    d = getattr(c, "data", None)
    return d.get("btn_kind") if isinstance(d, dict) else None


def _footer_order(actions: Sequence[ft.Control]) -> list[ft.Control]:
    """フッターの並び：壊す操作 → そのほか（渡した順）→ 強調ボタン（右端）。"""
    acts = list(actions)
    return ([a for a in acts if _btn_kind(a) == "danger"]
            + [a for a in acts if _btn_kind(a) not in ("danger", "primary")]
            + [a for a in acts if _btn_kind(a) == "primary"])


# ---------------------------------------------------------------------------
# SmartCraft の型（T.LAYOUT == "smartcraft" のときに画面が使う。docs/ui-patterns/styles/S6_smartcraft.md）
#
# 現場の作業を主役にし、状態を色付きの帯で、次に押すものを斜めの大ボタン1つで示す。画面は `if C.is_smartcraft():` で
# 組み方を分け、SmartCraft 側はここの部品だけで組む（標準の組み方には触らない）。帯の色には必ず文字を添える。
# ---------------------------------------------------------------------------
def is_smartcraft() -> bool:
    """今のテーマが SmartCraft風の組み方か。"""
    return T.LAYOUT == "smartcraft"


SLANT = 26   # 斜めの大ボタンの左辺の傾き（px）


def slant_button(text: str, on_click: Handler = None, *, kind: str = "start", disabled: bool = False,
                 width: float = 248, height: float = 64, sub: str | None = None, key: str | None = None) -> ft.Control:
    """斜めの大ボタン（左辺が斜めの平行四辺形、24px の太字）。今いちばん押すものを1つだけ示す。
    kind："start"（開始する・再開する。水色）／"finish"（終了する。濃紺）／"light"（白地に青の文字）。
    disabled=True は灰色で押せない（理由は sub に1行で書く。理由は読める濃さ＝T.DISABLED_SUB・13px）。"""
    import flet.canvas as cv

    if disabled:
        bg, fg = T.DISABLED_BG, T.FAINT
    elif kind == "finish":
        bg, fg = T.FINISH_BG, "#ffffff"
    elif kind == "light":
        bg, fg = T.SURFACE, T.PRIMARY_DARK
    else:
        bg, fg = T.START_BG, "#ffffff"
    shape = cv.Path([cv.Path.MoveTo(SLANT, 0), cv.Path.LineTo(width, 0), cv.Path.LineTo(width, height),
                     cv.Path.LineTo(0, height), cv.Path.Close()],
                    paint=ft.Paint(color=bg, style=ft.PaintingStyle.FILL))
    lines: list[ft.Control] = [txt(text, 24, bold=True, color=fg, align=ft.TextAlign.CENTER, no_wrap=True)]
    if sub:   # 押せないときは大ボタンの中の唯一の手がかりなので、灰色の地でも読める濃さにする
        lines.append(txt(sub, T.FS_SMALL, color=(T.DISABLED_SUB or T.SUB) if disabled else fg,
                         bold=disabled, align=ft.TextAlign.CENTER, no_wrap=True))
    label = ft.Container(ft.Column(lines, spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
                         alignment=ft.Alignment.CENTER, padding=ft.Padding.only(left=SLANT // 2), width=width,
                         height=height)
    # ink=True：押せる部品として扱われ、文字の上でもクリックの形のカーソルになる（ink なしだと、シェルの SelectionArea の
    # 中で文字の上だけ文字選択のカーソルになる）。波紋は透明にして、平行四辺形の外に四角い波紋を出さない。
    live = not disabled and on_click is not None
    return ft.Container(cv.Canvas(shapes=[shape], content=label, width=width, height=height), width=width,
                        height=height, key=key, ink=live, ink_color="#00000000" if live else None,
                        on_click=_guarded(on_click) if live else None)


def sc_band(items: Sequence[tuple[str, Any]], *, action: ft.Control | None = None, height: float = 64,
            grow: dict[str, int] | None = None, key: str | None = None) -> ft.Control:
    """要点の帯（主操作色の地に「小さなラベル＋太字の値」を横に並べ、右端に action＝斜めの大ボタンを帯の高さいっぱいに置く）。
    items=[(ラベル, 値)]。値は str か Control（Control は T.SHELL_TEXT の文字で作って渡す）。
    grow={ラベル: 重み} の欄は、入るときは値の幅のまま、入らないときだけ重みで縮めて「…」で切る（expand_loose。品名・装置・
    作業者が長くても帯が横に送られて右端の値が隠れないように）。grow を省くと幅に入らないときは横に送る。"""
    cells: list[ft.Control] = []
    for label, value in items:
        w = (grow or {}).get(label)
        v = value if isinstance(value, ft.Control) else txt("—" if value in (None, "") else value, T.FS_BODY + 1,
                                                             bold=True, color=T.SHELL_TEXT, max_lines=1,
                                                             no_wrap=not w)
        cells.append(ft.Column([txt(label, T.FS_SMALL - 1, color=f"{T.SHELL_TEXT},0.82", no_wrap=True), v],
                               spacing=0, tight=True, expand=w, expand_loose=bool(w)))
    row: list[ft.Control] = [ft.Container(ft.Row(cells, spacing=28, scroll=None if grow else ft.ScrollMode.AUTO,
                                                 vertical_alignment=ft.CrossAxisAlignment.CENTER),
                                          expand=True, padding=ft.Padding.only(left=20, right=12))]
    if action is not None:
        row.append(action)
    return ft.Container(ft.Row(row, spacing=0, vertical_alignment=ft.CrossAxisAlignment.CENTER), height=height,
                        bgcolor=T.TOPBAR_BG, key=key)


def shiji_card(lines: Sequence[ft.Control], *, state: str, tone: str = "info", tint: bool = False,
               on_click: Handler = None, width: float = 372, height: float = 124,
               key: str | None = None) -> ft.Container:
    """指示のカード（作業リストの1件）：左端の色帯が状態（tone は state_card と同じ）、中に lines を縦に、右に状態の文字と「＞」。
    tint=True は本体を淡いオレンジ赤（滞留など、長く止まっているもの）。帯の色には必ず state の文字を添える。"""
    color = band_colors(tone)[0]
    fg = {"run": T.BAND_RUN, "pause": T.ORANGE, "stop": T.BAND_STOP}.get(tone, T.PRIMARY_DARK)
    side = ft.Row([txt(state, T.FS_SUB, bold=True, color=fg, no_wrap=True),
                   ft.Icon(ft.Icons.CHEVRON_RIGHT, size=22, color=T.FAINT)], spacing=2, tight=True)
    info = ft.Column(list(lines), spacing=2, tight=True, expand=True)
    return ft.Container(
        ft.Row([ft.Container(width=6, bgcolor=color),
                ft.Container(ft.Row([info, side], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                             expand=True, padding=ft.Padding.only(left=12, right=8, top=8, bottom=8))],
               spacing=0, vertical_alignment=ft.CrossAxisAlignment.STRETCH),
        width=width, height=height, bgcolor=T.STOP_TINT if tint else T.SURFACE, border_radius=T.RADIUS_CARD,
        shadow=T.SHADOW_CARD, clip_behavior=ft.ClipBehavior.ANTI_ALIAS, key=key,
        on_click=None if on_click is None else _guarded(on_click), ink=on_click is not None)


def band_colors(tone: str) -> tuple[str, str]:
    """状態の帯の（地, 文字）。tone は state_card と同じ。"""
    return {"run": (T.BAND_RUN, "#ffffff"), "pause": (T.BAND_PAUSE, T.BAND_PAUSE_TEXT),
            "stop": (T.BAND_STOP, "#ffffff"), "info": (T.BAND_INFO, "#ffffff")}.get(tone, (T.SUB, "#ffffff"))


def state_card(title: Any, body: ft.Control | Sequence[ft.Control], *, tone: str = "info", state: str | None = None,
               on_click: Handler = None, width: float | None = None, height: float | None = None,
               expand: bool | int | None = None, key: str | None = None, padding: float = 14) -> ft.Container:
    """色付きの見出し帯のカード。帯の色が状態（tone："run" 稼働・作業中＝緑／"pause" 短い停止・中断＝黄／"stop" 長い停止・
    滞留＝オレンジ赤（本体も淡く色づく）／"info" 情報＝青／"neutral" 灰）。state は帯の右の「● 作業中」の文字
    （色だけで状態を示さないため、状態を表す tone には必ず添える）。"""
    bg, fg = band_colors(tone)
    head: list[ft.Control] = [title if isinstance(title, ft.Control) else
                              txt(title, T.FS_BODY, bold=True, color=fg, expand=True, max_lines=1)]
    if state:
        head.append(ft.Row([ft.Icon(ft.Icons.CIRCLE, size=10, color=fg),
                            txt(state, T.FS_SMALL, bold=True, color=fg, no_wrap=True)],
                           spacing=4, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER))
    content = ft.Column(list(body), spacing=6, tight=True) if isinstance(body, (list, tuple)) else body
    grow = height is not None   # 高さを決めたときだけ本体を伸ばす（スクロールの中の行に置くと高さが決まらないため）
    return ft.Container(
        ft.Column([ft.Container(ft.Row(head, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER), height=40,
                                bgcolor=bg, padding=ft.Padding.symmetric(horizontal=14)),
                   ft.Container(content, padding=padding, bgcolor=T.STOP_TINT if tone == "stop" else T.SURFACE,
                                expand=grow)],
                  spacing=0, tight=not grow, expand=grow),
        width=width, height=height, expand=expand, bgcolor=T.SURFACE, border_radius=T.RADIUS_CARD,
        shadow=T.SHADOW_CARD, clip_behavior=ft.ClipBehavior.ANTI_ALIAS, key=key,
        on_click=None if on_click is None else _guarded(on_click), ink=on_click is not None)


def kv_row(label: str, value: Any, *, color: str | None = None, size: float = T.FS_BODY, bold: bool = True,
           unit: str = "") -> ft.Row:
    """ラベル左・値右の1行（状態カードの本体）。value は str・数・Control。"""
    v = (ft.Container(value, expand=True, alignment=ft.Alignment.CENTER_RIGHT) if isinstance(value, ft.Control) else
         txt(value if isinstance(value, str) else fmt_qty(value), size, bold=bold, color=color, max_lines=1,
             expand=True, align=ft.TextAlign.END))
    row: list[ft.Control] = [txt(label, T.FS_SUB, color=T.SUB, no_wrap=True), v]
    if unit:
        row.append(txt(unit, T.FS_SMALL, color=T.SUB))
    return ft.Row(row, spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER)


def guide_band(text: str, *, key: str | None = None) -> ft.Control:
    """緑の案内帯（「現品票をスキャンしてください。」）。スキャン欄の上に置く。"""
    return ft.Container(ft.Row([ft.Icon(ft.Icons.QR_CODE_SCANNER, size=20, color="#ffffff"),
                                txt(text, T.FS_BODY, bold=True, color="#ffffff", expand=True)],
                               spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                        bgcolor=T.BAND_RUN, border_radius=T.RADIUS, key=key,
                        padding=ft.Padding.symmetric(horizontal=14, vertical=10))


def float_field(label: str, value: str, on_click: Handler, *, active: bool = False, key: str | None = None,
                expand: bool | int | None = None, width: float | None = None) -> ft.Control:
    """枠線の上にラベルが浮く選択の欄（ラベルが枠を切る形）。押すと on_click（候補を選ぶダイアログなど）。"""
    box = ft.Container(
        ft.Row([txt(value, T.FS_BODY, color=T.TEXT if active else T.SUB, bold=active, max_lines=1, expand=True),
                ft.Icon(ft.Icons.ARROW_DROP_DOWN, size=26, color=T.PRIMARY_DARK if active else T.SUB)],
               spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        height=T.BTN_H - 6, bgcolor=T.SELECTED_BG if active else T.SURFACE, margin=ft.Margin.only(top=9),
        border=T.border_all(T.PRIMARY if active else (T.FIELD_LINE or T.LINE_STRONG), 2 if active else 1),
        border_radius=T.FIELD_RADIUS or T.RADIUS, padding=ft.Padding.only(left=14, right=8),
        on_click=_guarded(on_click), ink=True, key=key)
    tag = ft.Container(txt(label, T.FS_SMALL - 1, color=T.PRIMARY_DARK if active else T.SUB, bold=True, no_wrap=True),
                       bgcolor=T.SURFACE, padding=ft.Padding.symmetric(horizontal=4), left=10, top=0)
    return ft.Stack([box, tag], expand=expand, width=width)


# ---------------------------------------------------------------------------
# 状態の表示
# ---------------------------------------------------------------------------
def split_message(message: str) -> tuple[str, str]:
    """「何が起きたか。次にすること。」を（見出し, 本文）に分ける（最初の「。」まで）。"""
    if "。" in message:
        head, rest = message.split("。", 1)
        return head, rest.strip()
    return message, ""


def message_panel(message: str, level: str = "ERROR", *, title: str | None = None,
                  actions: Sequence[ft.Control] | None = None, big: bool = False, compact: bool = False) -> ft.Container:
    """メッセージ面（色の付いた面はこれだけ）。level: "ERROR"（赤・止める）/ "WARN"（橙・続けられる）。

    title を省くと message の最初の文を見出しにする。actions にボタンを並べられる（右寄せ）。
    big=True は「着手できないとき」のように中央を置き換える大きさ。
    compact=True は狭い区画で下の行（部材など）を押し出さないよう、本文を小さくしてボタンを文の右に縦に並べる
    （SmartCraft風の作業画面。DESIGN_NOTES 268）。
    """
    err = (level or "ERROR").upper() != "WARN"
    color, bg = (T.RED, T.RED_BG) if err else (T.ORANGE, T.ORANGE_BG)
    head, body = (title, message) if title else split_message(message)
    if compact:
        texts: list[ft.Control] = [txt(head, T.FS_BODY, bold=True, color=color, nobr=True)]
        if body:
            texts.append(txt(body, T.FS_SUB, color=T.TEXT, nobr=True))
        row: list[ft.Control] = [ft.Icon(ft.Icons.ERROR if err else ft.Icons.WARNING_AMBER, color=color, size=22),
                                 ft.Column(texts, spacing=2, tight=True, expand=True)]
        if actions:
            row.append(ft.Column(list(actions), spacing=8, tight=True))
        return ft.Container(ft.Row(row, spacing=10, vertical_alignment=ft.CrossAxisAlignment.START), bgcolor=bg,
                            border_radius=T.RADIUS, border=T.border_all(f"{color},0.28"),
                            padding=ft.Padding.symmetric(horizontal=12, vertical=8))
    ctrls: list[ft.Control] = [ft.Row([ft.Icon(ft.Icons.ERROR if err else ft.Icons.WARNING_AMBER, color=color,
                                               size=30 if big else 24),
                                       txt(head, T.FS_H2 + (2 if big else 0) if big else T.FS_BODY + 1, bold=True,
                                           color=color, expand=True, nobr=True)],
                                      spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)]
    if body:
        ctrls.append(ft.Container(txt(body, T.FS_BODY + (1 if big else 0), color=T.TEXT, nobr=True),
                                  padding=ft.Padding.only(left=40 if big else 34)))
    if actions:
        ctrls.append(ft.Container(ft.Row(list(actions), spacing=T.GAP, alignment=ft.MainAxisAlignment.END),
                                  padding=ft.Padding.only(top=8)))
    return ft.Container(ft.Column(ctrls, spacing=8 if big else 4, tight=True), bgcolor=bg, border_radius=T.RADIUS,
                        border=T.border_all(f"{color},0.28"),
                        padding=ft.Padding.symmetric(horizontal=20 if big else 14, vertical=18 if big else 10))


def status_line(text: str, kind: str = "ok", *, sub: str | None = None, size: float | None = None,
                wrap: bool = False, key: str | None = None) -> ft.Row:
    """記号つきの1行。kind: "ok"（緑のチェック）/ "error"（赤）/ "warn"（橙の三角）/ "info"（記号なし）。
    wrap=True で文を欄の幅で折り返す（狭い右の欄で長い文が切れないように。記号は1行目にそろえる。幅の決まった区画に
    置くとき用で、横幅が決まらない Row の中では使わない）。size を省くと呼んだ時点の T.FS_BODY。"""
    size = size or T.FS_BODY
    icon, color = {"ok": (ft.Icons.CHECK_CIRCLE_OUTLINE, T.GREEN), "error": (ft.Icons.ERROR, T.RED),
                   "warn": (ft.Icons.WARNING_AMBER, T.ORANGE)}.get(kind, (None, T.TEXT))
    row: list[ft.Control] = []
    if icon:
        row.append(ft.Icon(icon, color=color, size=size + 6))
    row.append(txt(text, size, color=T.TEXT if kind in ("ok", "info") else color, bold=kind != "info",
                   expand=True if wrap else None, key=key))
    if sub:
        row.append(txt(sub, T.FS_SMALL, color=T.SUB))
    return ft.Row(row, spacing=8, vertical_alignment=ft.CrossAxisAlignment.START if wrap else ft.CrossAxisAlignment.CENTER)


_annai_on = False                 # 画面内の案内を出しているか（上部バーの「案内」で切替。既定は出さない）
_annai_refs: list = []            # 案内として登録した部品（弱参照。切替のときに表示・非表示をそろえる）


def annai_on() -> bool:
    return _annai_on


def annai(control: ft.Control) -> ft.Control:
    """部品を「案内」として登録する。案内が切のあいだは表示せず、上部バーの「案内」を入れるとその場で出る。"""
    control.visible = _annai_on
    _annai_refs[:] = [r for r in _annai_refs if r() is not None]
    _annai_refs.append(weakref.ref(control))
    return control


def set_annai(on: bool) -> None:
    """案内の表示を切り替える（登録済みの部品の visible を変える。呼んだ側で page.update() する）。"""
    global _annai_on
    _annai_on = bool(on)
    for r in _annai_refs:
        c = r()
        if c is not None:
            c.visible = _annai_on


def next_step(text: str, *, key: str | None = None) -> ft.Row:
    """「次にすること」の1行（主操作色の矢印＋太字）。作業の画面で、今の状態から次の操作を1つだけ示す。
    案内（C.annai）なので、上部バーの「案内」が入のときだけ見える。"""
    return annai(ft.Row([ft.Icon(ft.Icons.ARROW_CIRCLE_RIGHT_OUTLINED, color=T.PRIMARY, size=24),
                         txt(text, T.FS_BODY + 1, bold=True, color=T.PRIMARY_DARK, expand=True, key=key)],
                        spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))


def step_strip(steps: Sequence[dict]) -> ft.Control:
    """工程の順路（横1行。左から右へ）。steps=[{'label', 'state': 'done'|'now'|'next'|'far', 'sub'?}]。
    done＝済（灰の地にチェック）、now＝今（主操作色の塗り）、next／far＝これから（白地に枠）。幅に収まらなければ横に送れる。"""
    cells: list[ft.Control] = []
    for i, s in enumerate(steps):
        st = s.get("state")
        if st == "now":
            bg, fg, border = T.PRIMARY, "#ffffff", None
        elif st == "done":
            bg, fg, border = T.DISABLED_BG, T.SUB, None
        else:
            bg, fg, border = T.SURFACE, T.TEXT if st == "next" else T.SUB, T.border_all(T.LINE_STRONG)
        row: list[ft.Control] = []
        if st == "done":
            row.append(ft.Icon(ft.Icons.CHECK, size=14, color=fg))
        row.append(txt(s["label"], T.FS_SMALL, bold=st == "now", color=fg, no_wrap=True))
        if s.get("sub"):
            row.append(txt(s["sub"], T.FS_SMALL - 2, color=fg, no_wrap=True))
        cells.append(ft.Container(ft.Row(row, spacing=4, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                                  bgcolor=bg, border=border, border_radius=14,
                                  padding=ft.Padding.symmetric(horizontal=10, vertical=4)))
        if i < len(steps) - 1:
            cells.append(ft.Icon(ft.Icons.CHEVRON_RIGHT, size=16, color=T.FAINT))
    return ft.Row(cells, spacing=2, scroll=ft.ScrollMode.AUTO, vertical_alignment=ft.CrossAxisAlignment.CENTER)


def state_icon(kind: str, size: float = 26) -> ft.Icon:
    """行頭の状態の記号。"ok" 緑のチェック / "mi" 空丸 / "ng" 赤の禁止 / "warn" 橙の三角。"""
    icon, color = {"ok": (ft.Icons.CHECK_CIRCLE_OUTLINE, T.GREEN), "ng": (ft.Icons.BLOCK, T.RED),
                   "warn": (ft.Icons.WARNING_AMBER, T.ORANGE)}.get(kind, (ft.Icons.RADIO_BUTTON_UNCHECKED, T.SUB))
    return ft.Icon(icon, color=color, size=size)


def badge(text: str, kind: str = "neutral", *, size: float = T.FS_SMALL) -> ft.Container:
    """状態の小札（角丸の小さな面＋文字）。kind: "ok"（緑）/ "error"（赤）/ "warn"（橙）/ "primary" / "neutral"。

    テーマの BADGE_OUTLINE が True なら白地に色の枠と文字（SmartHR の StatusLabel。注意だけ淡い黄の地）。"""
    fg, bg = {"ok": (T.GREEN, T.GREEN_BG), "error": (T.RED, T.RED_BG), "warn": (T.ORANGE, T.ORANGE_BG),
              "primary": (T.PRIMARY_DARK, T.PRIMARY_SOFT)}.get(kind, (T.SUB, T.DISABLED_BG))
    border = None
    if T.BADGE_OUTLINE:
        border = T.border_all(T.LINE if kind not in ("ok", "error", "warn", "primary") else fg)
        bg = T.ORANGE_BG if kind == "warn" else T.SURFACE
    elif T.BADGE_LINE:   # SAP Fiori の Tag：淡い面＋色の枠
        border = T.border_all(f"{fg},0.45")
    return ft.Container(txt(text, size, bold=True, color=fg, no_wrap=True), bgcolor=bg, border=border,
                        border_radius=T.BADGE_RADIUS, padding=ft.Padding.symmetric(horizontal=8, vertical=2))


def card(content: ft.Control, *, padding: float | ft.Padding | None = 20, expand: bool | int | None = None,
         width: float | None = None, height: float | None = None, on_click: Handler = None,
         key: str | None = None) -> ft.Container:
    """白いカード（1pxの罫線・角丸 12・弱い影）。on_click を渡すと押せるカードになる。"""
    return ft.Container(content, expand=expand, width=width, height=height, key=key,
                        on_click=None if on_click is None else _guarded(on_click), ink=on_click is not None,
                        **T.card_style(padding=padding))


def loading(text: str = "読み込んでいます", *, size: float = T.FS_BODY) -> ft.Control:
    """読み込み表示（回る輪＋文言）。"""
    return ft.Row([ft.ProgressRing(width=22, height=22, stroke_width=3, color=T.PRIMARY), txt(text, size, color=T.SUB)],
                  spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)


def loading_center(text: str = "読み込んでいます") -> ft.Control:
    """領域いっぱいの読み込み表示（中央に回る輪、その下に文言）。画面の切り替えや一覧の読み込み中に使う。"""
    return ft.Container(
        ft.Column([ft.ProgressRing(width=32, height=32, stroke_width=3, color=T.PRIMARY),
                   txt(text, T.FS_SUB, color=T.SUB, align=ft.TextAlign.CENTER)],
                  spacing=14, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        alignment=ft.Alignment.CENTER, expand=True)


def empty_state(text: str) -> ft.Control:
    """何も無いときの1行（補助色）。"""
    return ft.Container(ft.Row([ft.Icon(ft.Icons.INBOX_OUTLINED, size=22, color=T.FAINT),
                                txt(text, T.FS_BODY, color=T.SUB)],
                               spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                        padding=ft.Padding.symmetric(vertical=18, horizontal=4))


# ---------------------------------------------------------------------------
# ダイアログ
# ---------------------------------------------------------------------------
def _dialog(ctx, title: str, content: ft.Control, actions: list[ft.Control], width: float = 520,
            modal: bool = True, scrollable: bool = False) -> ft.AlertDialog:
    """scrollable=True はダイアログ自身が中身を送る（中身の高さに合わせ、画面より高いときだけ送る。中身を送れる Column で
    包むと、ダイアログが画面の高さいっぱいに伸びて下に空きができるため）。"""
    dlg = ft.AlertDialog(
        modal=modal, title=txt(title, T.FS_H2, bold=True),
        content=ft.Container(content, width=width), actions=actions,
        actions_alignment=ft.MainAxisAlignment.END, shape=ft.RoundedRectangleBorder(radius=T.RADIUS_CARD),
        bgcolor=T.SURFACE, scrollable=scrollable,
        # 閉じたら（やめる・閉じる・外側を押した・選んだ）今のスキャン欄にフォーカスを戻す（ScanField の説明）
        on_dismiss=lambda e: refocus_scan(),
    )
    ctx.page.show_dialog(dlg)
    return dlg


def _open_dialogs(page) -> list | None:
    """開いているダイアログ（page.show_dialog で出したもの。スナックバーは除く）を下から順に。ダイアログの束
    （Flet 1.1.4 の内部 Page._dialogs）が無いページでは None。"""
    stack = getattr(page, "_dialogs", None)
    if stack is None:
        return None
    return [d for d in list(getattr(stack, "controls", None) or [])
            if getattr(d, "open", False) and not isinstance(d, ft.SnackBar)]


def _close(dlg) -> bool:
    """Page.pop_dialog と同じ閉じ方（open=False にして update。閉じ終えたら Flet が束から外す）。"""
    try:
        dlg.open = False
        dlg.update()
        return True
    except Exception:  # noqa: BLE001  (閉じ終えて外れたものなど)
        return False


def close_dialog(ctx) -> None:
    """いちばん上のダイアログを閉じる。通知のスナックバーは対象にしない（Flet の pop_dialog は開いているものの
    いちばん上を閉じるので、ダイアログの後に出た通知が先に閉じ、ダイアログが残ることがある）。"""
    try:
        dlgs = _open_dialogs(ctx.page)
        if dlgs is None:   # ダイアログの束が無いページ（テストの代わりのページなど）
            ctx.page.pop_dialog()
        elif dlgs:
            _close(dlgs[-1])
    except Exception:  # noqa: BLE001
        pass


def close_all_dialogs(page) -> int:
    """開いているダイアログ（page.show_dialog で出した AlertDialog・下部シート・日付選択など）をすべて閉じる。
    画面を移るとき（シェルのルート処理）に呼ぶ。スナックバー（ctx.notify）は閉じない（遷移の直前・直後の通知を残す）。
    閉じ方は Flet 1.1.4 の Page.pop_dialog と同じ（open=False にして update。Flutter が閉じ終えたら Flet が
    ダイアログの束から外す）。すでに閉じたもの（open=False）には触らないので、ダイアログの中から遷移したあとで
    close_dialog を呼んでも二重には閉じない。ダイアログの束は Flet の内部（Page._dialogs）。閉じた数を返す。"""
    return sum(1 for dlg in reversed(_open_dialogs(page) or []) if _close(dlg))


def close_notices(page) -> int:
    """出ている通知（ctx.notify のスナックバー）を閉じる。別のロットを開いたときなど、前の通知が次の画面に重なって
    残り、新しい対象のことと読み違えないようにする。閉じた数を返す。"""
    stack = getattr(page, "_dialogs", None)
    return sum(1 for d in list(getattr(stack, "controls", None) or [])
               if isinstance(d, ft.SnackBar) and getattr(d, "open", False) and _close(d))


def confirm_dialog(ctx, title: str, message: str | ft.Control, on_ok: Handler, *, ok_text: str = "実行する",
                   cancel_text: str = "やめる", danger: bool = False, on_cancel: Handler = None) -> ft.AlertDialog:
    """確認ダイアログ。「やめる」と「実行する」（danger=True なら赤の枠）。on_ok は閉じた後に呼ぶ。
    message は文か部品（承認の確認のように、対象・影響を何行かに分けて見せるとき。ダイアログは中身の高さに合わせ、
    画面より長ければ送れる）。on_cancel は「やめる」で閉じた後に呼ぶ（ブラウザの戻るを取り消して URL を戻すときなど）。"""
    async def ok():
        close_dialog(ctx)
        await call(on_ok)

    async def cancel():
        close_dialog(ctx)
        if on_cancel is not None:
            await call(on_cancel)

    body = message if isinstance(message, ft.Control) else txt(message, T.FS_BODY)
    return _dialog(ctx, title, body, [
        outline_button(cancel_text, cancel, width=140, key="dlg_cancel"),
        button(ok_text, ok, kind="danger" if danger else "primary", width=180, height=T.BTN_H, key="dlg_ok"),
    ], scrollable=isinstance(message, ft.Control))


def info_dialog(ctx, title: str, content: ft.Control | str, *, width: float = 560,
                close_text: str = "閉じる") -> ft.AlertDialog:
    """内容を見せるだけのダイアログ（ロット詳細など）。"""
    body = content if isinstance(content, ft.Control) else txt(content)
    return _dialog(ctx, title, ft.Column([body], scroll=ft.ScrollMode.AUTO, tight=True), [
        outline_button(close_text, lambda: close_dialog(ctx), width=140, key="dlg_close")], width=width, modal=False)


CHOICE_SEARCH_MIN = 15   # choice_dialog が既定で検索欄を出す候補の数


def choice_dialog(ctx, title: str, items: Sequence[dict], on_select: Callable[[Any], Any], *,
                  empty_text: str = "選べるものがありません", width: float = 560, height: float | None = None,
                  cancel_text: str = "やめる", search: bool | None = None,
                  kubun: Sequence[tuple[str, Any]] | None = None,
                  kakusu: tuple[str, Callable[[dict], bool]] | None = None) -> ft.AlertDialog:
    """一覧から1つ選ぶダイアログ。items=[{'value','label','sub'?,'trailing'?,'disabled'?,'danger'?,'kbn'?}]。

    選ぶとダイアログを閉じてから on_select(value) を呼ぶ。理由の選択（中断・保留）や候補の表示に使う。
    押せない項目は sub に理由を書く。danger=True の項目（取消など壊す操作）は区切りの下に赤い文字で置く。
    - search：上に検索欄（表示名・補足の部分一致。大文字・小文字は区別しない）と件数。None（既定）なら候補が
      CHOICE_SEARCH_MIN 件以上のときだけ出す（少ない候補の選び方は今までどおり）。
    - kubun：区分の絞り込み [(表示名, 値)]。値 None は「すべて」。候補の 'kbn' と比べる（例：品目区分）。
    - kakusu：(切替の文言, 判定)。判定が真の候補は既定で隠し、切替を押すと出す（例：("廃止の版も出す", 廃止か)）。
    押せる候補の key は choice_<元の並びの番号>（絞っても変わらない）。
    """
    async def pick(v):
        close_dialog(ctx)
        await call(on_select, v)

    items = list(items)
    use_search = search if search is not None else len(items) >= CHOICE_SEARCH_MIN
    st = {"q": "", "kbn": None, "show": False}
    lst = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO)
    count = txt("", T.FS_SMALL, color=T.SUB)
    chips = ft.Row(spacing=6, run_spacing=6, wrap=True)

    def shown() -> list[tuple[int, dict]]:
        q = st["q"].strip().lower()
        out = []
        for i, it in enumerate(items):
            if kakusu and not st["show"] and kakusu[1](it):
                continue
            if st["kbn"] is not None and it.get("kbn") != st["kbn"]:
                continue
            if q and q not in f"{it.get('label', it.get('value'))} {it.get('sub') or ''}".lower():
                continue
            out.append((i, it))
        return out

    def fill():
        rows: list[ft.Control] = []
        hits = shown()
        for i, it in hits:
            dis = it.get("disabled")
            if it.get("danger") and rows:
                rows.append(ft.Container(height=14))
            rows.append(list_row(txt(it.get("label", it.get("value")), T.FS_BODY, bold=bool(it.get("danger")) and not dis,
                                     color=T.FAINT if dis else (T.RED if it.get("danger") else T.TEXT)),
                                 subtitle=it.get("sub"), trailing=it.get("trailing"),
                                 on_click=None if dis else (lambda v=it["value"]: pick(v)), key=f"choice_{i}"))
        count.value = f"{len(hits)} 件"
        if not rows:
            rows.append(empty_state("当てはまるものがありません" if items else empty_text))
        lst.controls = rows
        # 区分は文字の幅の小さいボタンを横に並べ（折り返す）、隠す切替も同じ行に置く（縦に積むと一覧の場所を取る）
        bs = ([button(n, (lambda v=v: set_kbn(v)), selected=st["kbn"] == v, height=40, size=T.FS_SUB,
                      key=f"choice_kbn_{j}") for j, (n, v) in enumerate(kubun or [])]
              + ([button(kakusu[0], toggle, selected=st["show"], height=40, size=T.FS_SUB, key="choice_kakusu",
                         icon=ft.Icons.CHECK_BOX if st["show"] else ft.Icons.CHECK_BOX_OUTLINE_BLANK)] if kakusu else []))
        for b in bs:      # 折り返す行の中では alignment のあるボタンが横いっぱいに広がるので外す
            b.alignment = None
            b.padding = ft.Padding.symmetric(horizontal=12, vertical=8)
        chips.controls = bs

    def refresh():
        fill()
        for c in (lst, count, chips):
            try:
                c.update()
            except Exception:  # noqa: BLE001  (まだ画面に出ていない)
                pass

    def on_q(v):
        st["q"] = v
        refresh()

    def set_kbn(v):
        st["kbn"] = v
        refresh()

    def toggle():
        st["show"] = not st["show"]
        refresh()

    fill()
    n0 = len(lst.controls)
    h = height or min(480, max(T.ROW_H + 8, n0 * 62))
    # 一覧の高さは画面の高さに収める（見出し・検索欄・区分・下の「やめる」の分を引く。一覧が「やめる」の陰に入らないように）
    ph = getattr(ctx.page, "height", None)
    if isinstance(ph, (int, float)) and ph > 0:
        reserved = 250 + (64 if use_search else 0) + (56 if (kubun or kakusu) else 0)
        h = max(T.ROW_H + 8, min(h, ph - reserved))
    head: list[ft.Control] = []
    if use_search:
        head.append(ft.Row([text_input("", hint="検索（コード・名称など）", on_change=on_q, expand=True, autofocus=True,
                                       size=T.FS_BODY, key="choice_kensaku"), count],
                           spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER))
    if kubun or kakusu:
        head.append(chips)
    body: ft.Control = ft.Container(lst, height=h)
    if head:
        body = ft.Column(head + [body], spacing=8, tight=True)
    return _dialog(ctx, title, body,
                   [outline_button(cancel_text, lambda: close_dialog(ctx), width=140, key="dlg_cancel")], width=width,
                   modal=False)


def multi_choice_dialog(ctx, title: str, items: Sequence[dict], selected: Iterable[Any],
                        on_apply: Callable[[list], Any], *, apply_text: str = "絞り込む", clear_text: str = "選択を外す",
                        cancel_text: str = "やめる", empty_text: str = "選べるものがありません",
                        width: float = 560) -> ft.AlertDialog:
    """一覧から複数を選ぶダイアログ（行を押すと入／切。左に四角の印）。items=[{'value','label','sub'?}]。
    「選択を外す」はダイアログの中の印を全部外すだけで閉じない（そのまま apply_text を押すと絞り込みなし＝すべて）。
    apply_text のボタンは選んだ値の list（items の順）で on_apply を呼ぶ。「やめる」は何も変えずに閉じる。"""
    sel = set(selected or [])
    rows: list[ft.Control] = []
    marks: dict[Any, ft.Icon] = {}

    def paint(v):
        ic = marks[v]
        ic.icon = ft.Icons.CHECK_BOX if v in sel else ft.Icons.CHECK_BOX_OUTLINE_BLANK
        ic.color = T.PRIMARY if v in sel else T.SUB
        try:
            ic.update()
        except Exception:  # noqa: BLE001
            pass

    def toggle(v):
        if v in sel:
            sel.discard(v)
        else:
            sel.add(v)
        paint(v)

    for i, it in enumerate(items):
        v = it["value"]
        marks[v] = ft.Icon(ft.Icons.CHECK_BOX if v in sel else ft.Icons.CHECK_BOX_OUTLINE_BLANK,
                           color=T.PRIMARY if v in sel else T.SUB, size=28)
        rows.append(list_row(txt(it.get("label", v), T.FS_BODY), leading=marks[v], subtitle=it.get("sub"),
                             on_click=lambda v=v: toggle(v), key=f"mchoice_{i}"))
    if not rows:
        rows.append(empty_state(empty_text))

    async def apply():
        close_dialog(ctx)
        await call(on_apply, [it["value"] for it in items if it["value"] in sel])

    def clear():
        for v in list(sel):
            sel.discard(v)
            paint(v)

    h = min(480, max(T.ROW_H + 8, len(rows) * 62))
    return _dialog(ctx, title, ft.Container(ft.Column(rows, spacing=0, scroll=ft.ScrollMode.AUTO), height=h), [
        outline_button(cancel_text, lambda: close_dialog(ctx), width=120, key="dlg_cancel"),
        outline_button(clear_text, clear, width=140, key="dlg_clear"),
        button(apply_text, apply, kind="primary", width=160, height=T.BTN_H, key="dlg_ok")], width=width, modal=False)


# ---------------------------------------------------------------------------
# 業務エラーの扱い
# ---------------------------------------------------------------------------
def error_to_panel(err: Any, **kw) -> ft.Container:
    """GyoumuError（または to_dict() の dict）をメッセージ面にする。level で赤・橙を選ぶ。"""
    if isinstance(err, dict):
        return message_panel(err.get("message", ""), err.get("level", "ERROR"), **kw)
    return message_panel(getattr(err, "message", str(err)), getattr(err, "level", "ERROR"), **kw)


def jidou_kaijo_bun(kaijo: Sequence[dict] | None) -> str:
    """各サービスの戻り値の 'jidou_kaijo'（自動で外した受注の引当）を知らせる文。無ければ空（DESIGN_NOTES 125・136）。
    画面は通知の文の後ろに足し、橙（warn）で出す：`ctx.notify(msg + C.jidou_kaijo_bun(r.get("jidou_kaijo")), "warn")`。"""
    if not kaijo:
        return ""
    parts = [f"{k['juchu_no']}-{k['gyou_no']} {k['genpinhyo_no']} {fmt_qty(k['suuryou'])}" for k in list(kaijo)[:3]]
    more = f" ほか {len(kaijo) - 3} 件" if len(kaijo) > 3 else ""
    return f"。受注の引当を自動で外しました（{'、'.join(parts)}{more}）。受注の画面で再引当してください"


async def run_guarded(ctx, coro_fn: Callable[[], Awaitable[Any]], *, on_error: Callable[[Any], Any] | None = None):
    """coro_fn() を実行し、GyoumuError は on_error（無ければ通知）に渡す。その他の例外は赤の通知にして記録する。

    戻り値：成功時は coro_fn の戻り値、失敗時は None。
    """
    from genpin.services.errors import GyoumuError

    try:
        return await coro_fn()
    except GyoumuError as ge:
        if on_error:
            await call(on_error, ge)
        else:
            ctx.notify(ge.message, "warn" if ge.level == "WARN" else "error")
    except Exception as ex:  # noqa: BLE001
        import traceback

        ctx.log("error", traceback.format_exc())
        ctx.notify(f"処理できませんでした：{type(ex).__name__}: {ex}", "error")
    return None
