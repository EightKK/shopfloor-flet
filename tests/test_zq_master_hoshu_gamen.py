"""(zq) マスタ保守：エラーの枠が出ても入力欄は押し縮められず、入力欄と同じスクロールの中に収まる
（高さ 800px で、枠の分だけ入力欄の高さが削られて見えた）。"""
import pytest

pytest.importorskip("flet")

import flet as ft  # noqa: E402

from test_ui_screens import FakePage, _texts  # noqa: E402


async def test_master_hoshu_error_wa_scroll_no_naka(db):
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext
    from genpin.ui.screens import master_hoshu as MH

    ctx = AppContext(FakePage())
    ctx.db = db
    ctx.screens = load_screens()
    await ctx.set_user("admin", None)
    h = MH.Hoshu(ctx, {"table": "M_HINMOKU"})
    await h.load()
    await h.pick_row(h.res["rows"][0]["id"])
    h.err = {"message": "エラーの文です", "level": "ERROR"}
    col = h.right().content          # [題, 入力欄のスクロール, ボタン...]
    scroller = col.controls[1]
    assert scroller.scroll is not None and scroller.expand
    assert "エラーの文です" in _texts(scroller.controls[0])
    assert all("エラーの文です" not in _texts(c) for c in col.controls[2:])
