"""設定：DB のエクスポート・インポート・初期化、デモ用の候補表示、表示言語、見た目のテーマ、権限、版情報。

エクスポート／インポートは docs/ARCHITECTURE.md §9 で確かめた方法（FilePicker.save_file、PickFiles(with_data=True)、
BrowserDatabase.export_bytes／import_bytes）。初期化は migrate.reset_all（スキーマを作り直してサンプルデータを流す。
日付は今日に合わせて整数の週だけずらす。DESIGN_NOTES 208）。
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone

import flet as ft

from .. import components as C
from .. import theme as T

ROUTE = "/settei"
TITLE = "設定"
GROUP = "設定"
ORDER = 10
ICON = ft.Icons.SETTINGS_OUTLINED


def _picker(ctx, on_result=None) -> ft.FilePicker:
    """画面を開くたびに FilePicker を作り直す（前の物はページの services から外す）。

    同じ FilePicker を2回目の表示で使い回すと、PickFiles（インポート）でファイル選択が開かなかったため。
    """
    old = getattr(ctx, "_file_picker", None)
    if old is not None and old in ctx.page.services:
        ctx.page.services.remove(old)
    p = ft.FilePicker(on_result=on_result)
    ctx.page.services.append(p)
    ctx._file_picker = p
    ctx.page.update()
    return p


class Settei:
    def __init__(self, ctx):
        self.ctx = ctx
        self.busy_text = ft.Container()
        self.root = ft.Column(spacing=28, scroll=ft.ScrollMode.AUTO, expand=True)
        self.picker = _picker(ctx, self.on_pick)

    def is_browser(self) -> bool:
        return sys.platform == "emscripten" and hasattr(self.ctx.db, "export_bytes")

    def draw(self):
        ctx = self.ctx
        v = ctx.versions or {}
        browser = self.is_browser()
        demo_sw = ft.Switch(value=ctx.demo_mode, on_change=self.on_demo, active_color=T.PRIMARY, key="demo_switch")
        rows_db = ft.Column([
            ft.Row([C.outline_button("エクスポート", self.export, width=200, disabled=not browser, key="btn_export",
                                     icon=ft.Icons.DOWNLOAD),
                    C.txt("今のデータをファイル（.tar.gz）に保存します（別の端末へ持っていくとき）", T.FS_SUB, color=T.SUB)],
                   spacing=16),
            ft.Row([C.outline_button("インポート", None, width=200, disabled=not browser, key="btn_import",
                                     icon=ft.Icons.UPLOAD,
                                     action=ft.PickFiles(self.picker, with_data=True,
                                                         file_type=ft.FilePickerFileType.ANY)),
                    C.txt("保存したファイルで今のデータを置き換えます", T.FS_SUB, color=T.SUB)], spacing=16),
            ft.Row([C.button("初期化", self.reset, kind="danger", width=200, key="btn_reset", icon=ft.Icons.RESTART_ALT),
                    C.txt("サンプルデータの状態に戻します（入力したデータは消えます）", T.FS_SUB, color=T.SUB)],
                   spacing=16),
            self.busy_text,
        ], spacing=T.GAP + 2)
        vers = [("flet", v.get("flet")), ("PGlite", v.get("pglite")), ("PostgreSQL", v.get("postgres")),
                ("Pyodide", v.get("pyodide")), ("Python", v.get("python")),
                ("DBの保存先", f"{ctx.db_label}（IndexedDB：/pglite/{ctx.db_label.split('://')[-1]}）"
                 if ctx.db_label.startswith("idb://") else ctx.db_label)]
        t = C.Table([("項目", 160), ("値", 3)], scroll=False, row_height=44)
        t.set_rows([[k, C.txt(val or "-", T.FS_BODY, selectable=True)] for k, val in vers])
        self.root.controls = [
            ft.Column([C.section_title("データ（このブラウザの中に保存しています）"), rows_db], spacing=14),
            ft.Column([C.section_title("デモ"), ft.Row([
                demo_sw, C.txt("スキャン欄に「一覧」ボタンを出す（バーコードリーダーが無くても、一覧から選んで進められる）", T.FS_BODY)],
                spacing=12)], spacing=14),
            ft.Column([C.section_title("表示言語"), ft.Row([
                C.button("日本語", lambda: self.on_lang("ja"), selected=self.lang() == "ja", width=140, key="lang_ja"),
                C.button("English", lambda: self.on_lang("en"), selected=self.lang() == "en", width=140, key="lang_en"),
                C.txt("画面の文言と区分の表示名（利用者を切り替えると、その利用者の表示言語になる）", T.FS_SUB, color=T.SUB)],
                spacing=12)], spacing=14),
            ft.Column([C.section_title("見た目"), ft.Row([
                *[C.button(T.THEME_NAMES[n], lambda n=n: self.on_theme(n), selected=T.current == n, width=160,
                           key=f"theme_{n}") for n in T.THEMES],
                C.txt("色・形（SAP Fiori風・SmartCraft風は画面の組み方も変わる。このブラウザに保存）", T.FS_SUB, color=T.SUB,
                      expand=True)],
                spacing=12)], spacing=14),
            ft.Column([C.section_title("権限"), ft.Row([
                ft.Switch(value=ctx.kengen_mode, on_change=self.on_kengen, active_color=T.PRIMARY, key="kengen_switch"),
                C.txt("権限で画面を出し分ける（利用者のロールの権限が無い画面は左メニューに出さず、開けない）", T.FS_BODY)],
                spacing=12), self.kengen_view()], spacing=14),
            ft.Column([C.section_title("版情報"), ft.Container(t.control, width=760)], spacing=14),
        ]
        if C.is_fiori():
            # Object page 風：各ブロックをセクション（題＋中身）に。中身は標準と同じもの
            titles = ["データ（このブラウザの中に保存しています）", "デモ", "表示言語", "見た目", "権限", "版情報"]
            self.root.controls = [C.obj_section(tt, col.controls[1:]) for tt, col in zip(titles, self.root.controls)]
            self.root.spacing = 32

    # ---- 表示言語 ----
    @staticmethod
    def lang() -> str:
        from ..i18n import lang

        return lang()

    async def on_lang(self, l: str):
        from ..i18n import set_lang

        set_lang(l)
        self.ctx.log("lang", l)
        if self.ctx.shell:
            await self.ctx.shell.render()

    # ---- 見た目 ----
    async def on_theme(self, name: str):
        if name == T.current:
            return
        from ..app import switch_theme

        await switch_theme(self.ctx, name)   # シェルごと作り直し、この画面も出し直す
        self.ctx.notify(f"見た目を「{T.THEME_NAMES[T.current]}」にしました")

    # ---- 権限 ----
    def kengen_view(self) -> ft.Control:
        from genpin.services.kengen import KINOU, LEVEL_MEI

        k = self.ctx.user.get("kengen") or {}
        roles = "、".join(k.get("role_mei") or k.get("roles") or []) or "なし"
        if k.get("zenken"):
            have = "すべての機能（システム管理者）"
        else:
            have = "、".join(f"{KINOU.get(c, c)}：{LEVEL_MEI.get(v, v)}" for c, v in (k.get("kengen") or {}).items()) or "なし"
        return C.txt(f"{self.ctx.user.get('user_mei') or ''}（{self.ctx.user.get('user_cd') or ''}）のロール：{roles}　権限：{have}",
                     T.FS_SUB, color=T.SUB)

    async def on_kengen(self, e):
        self.ctx.kengen_mode = bool(e.control.value)
        self.ctx.log("kengen-mode", self.ctx.kengen_mode)
        self.ctx.notify("権限で画面を出し分けます" if self.ctx.kengen_mode else "すべての画面を出します")
        if self.ctx.shell:
            self.ctx.shell.build_nav()
            self.ctx.page.update()

    # ---- デモ ----
    def on_demo(self, e):
        self.ctx.demo_mode = bool(e.control.value)
        self.ctx.notify("一覧ボタンを表示します" if self.ctx.demo_mode else "一覧ボタンを隠します")

    # ---- 進行表示 ----
    def busy(self, text: str | None):
        self.busy_text.content = C.loading(text) if text else None
        self.ctx.page.update()

    # ---- エクスポート ----
    async def export(self):
        self.busy("エクスポートしています")
        try:
            data = await self.ctx.db.export_bytes()
            name = f"genpin_db_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}.tar.gz"
            await self.picker.save_file(file_name=name, src_bytes=data)
            self.ctx.log("export", len(data), name)
            self.ctx.notify(f"エクスポートしました（{name}、{len(data) / 1e6:.1f} MB）")
        except Exception as ex:  # noqa: BLE001
            self.ctx.log("export-error", str(ex))
            self.ctx.notify(f"エクスポートできません：{ex}", "error")
        finally:
            self.busy(None)

    # ---- インポート ----
    async def on_pick(self, e):
        if not e.files:
            return
        f = e.files[0]
        data = f.bytes
        self.ctx.log("import-picked", f.name, f.size, None if data is None else len(data))
        if not data:
            self.ctx.notify("ファイルを読めませんでした", "error")
            return

        async def go():
            await self.do_import(f.name, data)

        C.confirm_dialog(self.ctx, "インポート", f"「{f.name}」で今のデータベースを置き換えます。今のデータは消えます。",
                         go, ok_text="置き換える", danger=True)

    async def do_import(self, name: str, data: bytes):
        from genpin.db import migrate

        self.busy("インポートしています")
        try:
            await self.ctx.db.import_bytes(data)
            if not await migrate.is_applied(self.ctx.db):
                from genpin.schema import seed_zurashi
                await migrate.ensure_schema(self.ctx.db, kyou=seed_zurashi.kyou_jst())
                self.ctx.log("seed-zurashi", {"shuu": await migrate.zurashi_shuusuu(self.ctx.db)})
                self.ctx.notify("このファイルにはアプリのデータが無かったため、サンプルデータを入れました", "warn")
            else:
                up = await migrate.upgrade(self.ctx.db)   # 前の版でエクスポートしたファイル
                if up:
                    self.ctx.log("schema-upgrade", up)
            await self._restore_user()
            n = await self.ctx.db.query("SELECT count(*) AS n FROM T_LOT WHERE sakujo_flg = 0")
            self.ctx.log("import-done", name, n[0]["n"])
            self.ctx.notify(f"インポートしました（{name}、ロット {n[0]['n']} 件）")
        except Exception as ex:  # noqa: BLE001
            self.ctx.log("import-error", str(ex))
            self.ctx.notify(f"インポートできません：{ex}", "error")
        finally:
            self.busy(None)

    async def _restore_user(self):
        u = self.ctx.user or {}
        try:
            await self.ctx.set_user(u.get("user_cd") or "takahashi", u.get("sagyouku_cd"))
        except Exception:  # noqa: BLE001
            await self.ctx.set_user("takahashi", "PL1")

    # ---- 初期化 ----
    def reset(self):
        C.confirm_dialog(self.ctx, "初期化", "データベースをサンプルデータの状態に戻します。入力したデータはすべて消えます。",
                         self.do_reset, ok_text="初期化する", danger=True)

    async def do_reset(self):
        from genpin.db import migrate

        self.busy("初期データを準備しています")
        try:
            from genpin.schema import seed_zurashi
            kyou = seed_zurashi.kyou_jst()   # サンプルの日付を今日に合わせてずらす（DESIGN_NOTES 208）
            shuu = await migrate.reset_all(self.ctx.db, kyou=kyou)
            await self._restore_user()
            self.ctx.log("seed-zurashi", {"kyou": kyou.isoformat(), "shuu": shuu})
            self.ctx.log("reset-done")
            self.ctx.notify("サンプルデータの状態に戻しました")
        except Exception as ex:  # noqa: BLE001
            self.ctx.log("reset-error", str(ex))
            self.ctx.notify(f"初期化できません：{ex}", "error")
        finally:
            self.busy(None)


async def build(ctx, params: dict) -> ft.Control:
    s = Settei(ctx)
    s.draw()
    return s.root
