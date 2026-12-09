"""AppContext：画面が使う共通の状態と操作（docs/UI_GUIDELINES.md の取り決め）。

画面モジュールの build(ctx, params) が受け取る。

    ctx.page        … ft.Page
    ctx.db          … genpin.db の Database（services に渡す）
    ctx.user        … dict（user_cd, user_mei, houjin_id, houjin_cd, houjin_mei, kyoten_id, kyoten_cd, kyoten_mei,
                       sagyouku_id, sagyouku_cd, sagyouku_mei, sagyousha_cd, sagyousha_mei, roles）
    ctx.demo_mode   … True ならスキャン欄に「一覧」ボタンを出す（設定画面で切替）
    ctx.navigate("/koutei-jisseki", no="JP1-0004821802")   … ハッシュルートを変える（#/koutei-jisseki?no=...）
    ctx.notify("登録しました")                              … 画面下のスナックバー（level: info / warn / error）
    await ctx.set_user("sato", "PL1")                      … 利用者・作業区を切り替えて上部バーを更新
    ctx.log("...")                                          … ブラウザの開発者コンソールへ（[GENPIN] 付き）
    ctx.leave_guard = self.guard                            … 画面を離れる前に確かめること（入力の破棄の確認。下の説明）
"""
from __future__ import annotations

import json
import sys
from typing import Any, Awaitable, Callable

import flet as ft

from . import theme as T


def log(*parts: Any) -> None:
    """ブラウザのコンソールに出す（Pyodide 内の print は見えないため js.console.log を使う）。"""
    msg = "[GENPIN] " + " ".join(p if isinstance(p, str) else json.dumps(p, ensure_ascii=False, default=str)
                                 for p in parts)
    if sys.platform == "emscripten":
        import js  # type: ignore

        js.console.log(msg)
    else:
        print(msg)


class AppContext:
    def __init__(self, page: ft.Page):
        self.page = page
        self.db = None
        self.user: dict = {}
        self.demo_mode: bool = True
        self.kengen_mode: bool = False     # 権限で画面を出し分ける（設定画面で切替。既定は切＝要件確認で全画面を見せる）
        self.db_label = "idb://genpin"   # DB の保存先（PGlite の dataDir）
        self.versions: dict = {}           # flet・pyodide・pglite・postgres・python の版（設定画面で表示）
        self.screens: list = []            # 読み込めた画面モジュール（ホーム画面が入口を並べるのに使う）
        self.shell = None
        self.prefs = None                  # ft.SharedPreferences（見た目のテーマの保存。app.load_theme が用意する）
        # 画面を離れる前に確かめること：leave_guard(proceed, on_cancel=None)。入力が変わっていなければすぐ proceed() を呼び、
        # 変わっていれば破棄の確認を出して「破棄する」で proceed()、「入力に戻る」で on_cancel() を呼ぶ。シェルが左ナビ・上部バー・
        # 画面内のリンク（ctx.navigate）・利用者の切替・ブラウザの戻るの前に問い合わせる。画面の build で登録し、シェルが画面を
        # 作り直すたびに外す（ほかの画面に残らない）
        self.leave_guard: Callable[..., Any] | None = None
        self._navigate: Callable[[str, dict], None] | None = None
        self._on_user_changed: Callable[[], Awaitable[None]] | None = None
        self.log = log

    # ---- 権限 ----
    def can_open(self, module) -> bool:
        """画面モジュールを開けるか（権限で出し分けるときだけ確かめる。画面の KENGEN＝[(機能コード, 強さ)] のどれか）。"""
        if not self.kengen_mode:
            return True
        from genpin.services.kengen import kengen_ari

        return kengen_ari(self.user.get("kengen"), getattr(module, "KENGEN", None))

    # ---- 画面遷移 ----
    def navigate(self, route: str, **params: Any) -> None:
        """ハッシュルートを変える。params はクエリ文字列（?a=1&b=2）になり、build(ctx, params) に dict で渡る。
        _kiroku=True なら画面を作り直さず、URL（ブラウザの履歴）だけを変える（画面の中のタブ・対象の切替を、戻る・再読込・
        URL の受け渡しで再現できるようにする。build が同じ params から同じ状態を作れること）。"""
        if self._navigate:
            self._navigate(route, {k: v for k, v in params.items() if v is not None})

    # ---- 通知 ----
    def notify(self, message: str, level: str = "info") -> None:
        """画面下のスナックバー。level: info（黒地）/ warn（橙の文字）/ error（赤の文字）。"""
        color = {"warn": "#ffcf8a", "error": "#ffb4ab"}.get(level, "#ffffff")
        icon = {"warn": ft.Icons.WARNING_AMBER, "error": ft.Icons.ERROR_OUTLINE}.get(level, ft.Icons.CHECK_CIRCLE_OUTLINE)
        sb = ft.SnackBar(
            content=ft.Row([ft.Icon(icon, color=color, size=22),
                            ft.Text(message, color=color, size=T.FS_BODY, expand=True)], spacing=12),
            bgcolor=T.TEXT, duration=ft.Duration(milliseconds=4000 if level == "info" else 7000),
            behavior=ft.SnackBarBehavior.FLOATING, width=720 if T.LAYOUT != "smartcraft" else 600,
            show_close_icon=level != "info",
            # SmartCraft風は下中央の丸い短い帯
            shape=ft.RoundedRectangleBorder(radius=T.RADIUS_CARD - 2 if T.LAYOUT != "smartcraft" else 28),
        )
        try:
            self.page.show_dialog(sb)
        except Exception as ex:  # noqa: BLE001
            log("notify-failed", str(ex), message)
        log("notify", level, message)

    # ---- 利用者 ----
    async def set_user(self, login_id: str, sagyouku_cd: str | None = None) -> dict:
        """利用者・作業区を切り替える（services.master.riyousha_settei で解決）。"""
        from genpin.services import master

        from genpin.services import kengen

        self.user = await master.riyousha_settei(self.db, login_id, sagyouku_cd)
        self.user["kengen"] = await kengen.riyousha_kengen(self.db, login_id)
        from .i18n import set_lang

        set_lang(self.user.get("gengo"))   # 利用者の表示言語
        log("user", {k: self.user.get(k) for k in ("user_cd", "kyoten_cd", "sagyouku_cd", "sagyousha_cd")})
        if self._on_user_changed:
            await self._on_user_changed()
        return self.user
