"""診断（開発用。ナビ・ホームには出さない）：#/_shindan

イベントハンドラの未処理例外でアプリが止まらないこと（components.install_safety_net）を、ブラウザで確かめるための画面。
各ボタンはわざと例外を起こす。どれを押しても赤（業務エラーは橙／赤）の通知が出て、コンソールに
"[GENPIN] unhandled ..."（業務エラーは "[GENPIN] gyoumu-error ..."）が記録され、そのあとも「生きている確認」が押せればよい。
tools/check_web.py の safety シナリオが使う。
"""
from __future__ import annotations

import asyncio

import flet as ft

from genpin.services.errors import GyoumuError

from .. import components as C
from .. import theme as T

ROUTE = "/_shindan"
TITLE = "診断"
GROUP = None
ORDER = 999
ICON = ft.Icons.BUG_REPORT_OUTLINED


class _Boom(RuntimeError):
    pass


async def build(ctx, params: dict) -> ft.Control:
    count = {"n": 0}
    alive = C.txt("0", T.FS_H2, bold=True, key="shindan_count")

    def raise_sync():
        raise _Boom("診断：部品のボタン（同期）")

    async def raise_async():
        await asyncio.sleep(0)
        raise _Boom("診断：部品のボタン（async）")

    def raise_raw(e):
        raise _Boom("診断：画面が直接付けた on_click")

    def raise_change(e):
        raise _Boom("診断：on_change")

    def raise_spawn():
        async def boom():
            await asyncio.sleep(0)
            raise _Boom("診断：C.spawn のタスク")
        C.spawn(boom)

    def raise_task():
        async def boom():
            await asyncio.sleep(0)
            raise _Boom("診断：asyncio.ensure_future のタスク")
        fut = asyncio.ensure_future(boom())
        del fut   # 誰も結果を見ない（ループの例外ハンドラに届く）

    def raise_gyoumu():
        raise GyoumuError("LOT_NASHI", genpinhyo_no="XX-0000000000")

    size_state = {"armed": False}

    def raise_size(e):
        if size_state["armed"]:
            size_state["armed"] = False
            raise _Boom("診断：on_size_change")

    sized = ft.Container(C.txt("大きさの通知", T.FS_SUB, color=T.SUB), height=60, expand=True,
                         border=T.border_all(), on_size_change=raise_size, key="shindan_sized")

    def arm_size():
        size_state["armed"] = True
        sized.height = 80 if sized.height == 60 else 60
        sized.update()

    def ok():
        count["n"] += 1
        alive.value = str(count["n"])
        alive.update()
        ctx.log("shindan-ok", count["n"])

    raw = ft.Container(C.txt("直接の on_click で例外", T.FS_BODY + 1, bold=True), height=T.BTN_H, width=300,
                       alignment=ft.Alignment.CENTER, border=T.border_all(T.LINE_STRONG), border_radius=T.RADIUS,
                       on_click=raise_raw, ink=True, key="shindan_raw")
    field = ft.TextField(hint_text="1文字入れると on_change で例外", on_change=raise_change, width=300,
                         key="shindan_change")
    return ft.Column([
        C.section_title("診断（例外の受け皿）"),
        ft.Row([C.outline_button("部品のボタンで例外", raise_sync, width=300, key="shindan_sync"),
                C.outline_button("部品のボタンで例外（async）", raise_async, width=300, key="shindan_async")],
               spacing=T.GAP),
        ft.Row([raw, field], spacing=T.GAP),
        ft.Row([C.outline_button("別タスクで例外（spawn）", raise_spawn, width=300, key="shindan_spawn"),
                C.outline_button("別タスクで例外（ensure_future）", raise_task, width=300, key="shindan_task")],
               spacing=T.GAP),
        ft.Row([C.outline_button("業務エラー", raise_gyoumu, width=300, key="shindan_gyoumu"),
                C.outline_button("大きさの通知で例外", arm_size, width=300, key="shindan_size")], spacing=T.GAP),
        sized,
        ft.Row([C.primary_button("生きている確認", ok, width=300, key="shindan_ok"), alive], spacing=T.GAP),
    ], spacing=16, scroll=ft.ScrollMode.AUTO, expand=True)
