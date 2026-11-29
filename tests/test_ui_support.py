"""画面用に足した照会（master.riyousha_settei、zaiko.lot_ichiran）。"""
import pytest

from genpin.services import master, zaiko
from genpin.services.errors import GyoumuError


async def test_riyousha_settei(db):
    u = await master.riyousha_settei(db, "takahashi")
    assert (u["user_mei"], u["houjin_cd"], u["kyoten_cd"], u["sagyouku_cd"], u["sagyousha_cd"]) == \
        ("高橋", "A", "JP1", "PL1", "S1001")
    assert u["sagyouku_mei"] == "めっきライン1" and u["kyoten_mei"] == "日本マザー工場"
    u2 = await master.riyousha_settei(db, "takahashi", "KK1")
    assert (u2["kyoten_cd"], u2["sagyouku_cd"]) == ("JP2", "KK1")
    a = await master.riyousha_settei(db, "admin")
    assert a["sagyousha_cd"] is None and a["kyoten_cd"] == "JP1"
    with pytest.raises(GyoumuError) as e:
        await master.riyousha_settei(db, "nobody")
    assert e.value.code == "MASTER_NASHI"


async def test_lot_ichiran(db):
    rows = await zaiko.lot_ichiran(db, kyoten_cd="JP1", itm_cds=["PL-MAT-14", "PL-MAT-20"])
    nos = [r["genpinhyo_no"] for r in rows]
    assert "JP1-0004790355" in nos and "JP1-0004790461" in nos
    assert {r["itm_cd"] for r in rows} == {"PL-MAT-14", "PL-MAT-20"}
    wip = await zaiko.lot_ichiran(db, kyoten_cd="JP1", butsuri_joutai_kbns=["WIP"])
    r = next(x for x in wip if x["genpinhyo_no"] == "JP1-0004821802")
    assert (r["step_no"], r["koutei_mei"]) == (20, "前処理")
    assert all(x["butsuri_joutai_kbn"] == "WIP" for x in wip)


def test_guide_ga_sorotte_iru():
    """使い方の案内（ui/guide.py）：左ナビに出る画面とホームのすべてに案内があり、業務の流れ・関連する画面の行き先が実在する。"""
    import importlib

    import pytest

    pytest.importorskip("flet")
    from genpin.ui import guide
    from genpin.ui.screens import SCREEN_MODULES

    mods = [importlib.import_module(f"genpin.ui.screens.{n}") for n in SCREEN_MODULES]
    routes = {m.ROUTE for m in mods}
    for m in mods:
        if m.ROUTE == "/" or getattr(m, "GROUP", None):
            g = guide.of(m.ROUTE)
            assert g and g["nani"] and g["dare"] and g["tejun"], m.ROUTE
    for f in guide.FLOW:
        assert f["route"] in routes, f
    for r, g in guide.GUIDE.items():
        for _lbl, to in g["kanren"]:
            assert to.split("?")[0] in routes, (r, to)


def test_annai_wa_kirikaeru_made_denai():
    """画面の中の案内（C.annai・C.next_step）：既定では出さず、入れると登録済みの部品がその場で出て、切ると隠れる。"""
    import pytest

    pytest.importorskip("flet")
    from genpin.ui import components as C

    assert C.annai_on() is False
    a = C.next_step("「開始」を押して着手します")
    assert a.visible is False
    try:
        C.set_annai(True)
        assert a.visible is True and C.next_step("x").visible is True
    finally:
        C.set_annai(False)
    assert a.visible is False and C.annai_on() is False


def test_theme_wo_kirikaeru():
    """見た目のテーマ（ui/theme.py）：SmartHR風に切り替えると部品が新しい色・形で作られ、標準に戻すと元に戻る。
    SMARTHR のキーはすべて標準にもある（片方だけの定数を作らない）。"""
    import pytest

    pytest.importorskip("flet")
    from genpin.ui import components as C
    from genpin.ui import theme as T

    assert set(T.SMARTHR) <= set(T.STANDARD) and set(T.THEMES) == set(T.THEME_NAMES)
    assert T.current == "standard"
    std_primary = T.PRIMARY
    try:
        assert T.apply("smarthr") == "smarthr"
        assert T.PRIMARY == "#0077c7" and T.current == "smarthr"
        assert C.txt("x").color == T.TEXT == "#23221e"            # 既定の色は呼んだ時点のテーマ
        assert C.primary_button("開始").bgcolor == "#0077c7"
        assert C.primary_button("開始").shadow is None
        assert C.button("初期化", kind="danger").bgcolor == T.RED  # 危険なボタンは赤の塗り
        assert C.card(C.txt("x")).border is None
        assert C.badge("合格", "ok").border is not None           # 白地に枠の小札
        assert len(C.section_title("見出し").controls) == 1       # 左の棒なし
        assert T.border_all().top.color == "#d6d3d0"
    finally:
        assert T.apply("standard") == "standard"
    assert T.PRIMARY == std_primary and C.txt("x").color == T.TEXT
    assert C.card(C.txt("x")).border is not None and C.badge("合格", "ok").border is None
    assert T.apply("nai") == "standard"                             # 知らない名前は標準


def test_fiori_theme():
    """SAP Fiori風（theme.FIORI）：Horizon の色に変わり、LAYOUT="fiori" で部品の形（枠ボタンの青い文字・淡い赤の危険ボタン・
    見出し行の下罫線・ラベル付きのフィルターバー）が変わる。標準に戻すと形も戻る。"""
    import pytest

    pytest.importorskip("flet")
    from genpin.ui import components as C
    from genpin.ui import theme as T

    assert set(T.FIORI) <= set(T.STANDARD) and T.LAYOUT == "standard"
    fields = [{"key": "itm", "label": "品目", "value": None, "active": False, "on_click": lambda: None}]
    std_bar = C.filter_bar(fields)
    assert std_bar.controls[0].key == "f_itm"                       # 標準は「品目：すべて」のボタン
    try:
        assert T.apply("fiori") == "fiori"
        assert T.LAYOUT == "fiori" and T.PRIMARY == "#0070f2" and T.TEXT == "#131e29"
        assert C.primary_button("開始").bgcolor == "#0070f2" and C.primary_button("開始").shadow is None
        assert C.outline_button("中断").content.controls[0].controls[0].color == "#0064d9"
        assert C.button("初期化", kind="danger").bgcolor == T.RED_BG
        assert C.card(C.txt("x")).border is None
        assert C.badge("合格", "ok").border is not None and C.badge("合格", "ok").bgcolor == T.GREEN_BG
        head = C.Table([("品目", 1)]).control.controls[0]
        assert head.border is not None and head.border_radius is None   # 下罫線のときは角丸なし（Flutter の制約）
        bar = C.filter_bar(fields).content
        col = bar.controls[0]
        assert col.controls[0].value == "品目" and col.controls[1].key == "f_itm"
        assert bar.controls[-1].key == "f_clear"
    finally:
        assert T.apply("standard") == "standard"
    assert T.LAYOUT == "standard" and T.BTN_FG is None and C.Table([("品目", 1)]).control.controls[0].border is None


def test_smartcraft_theme():
    """SmartCraft風（theme.SMARTCRAFT）：青い主操作色と淡い青灰の地、丸型のボタン、浮くラベルの絞り込み、丸い切替のタブ、
    青い太字の見出し。SmartCraft の型の部品（斜めの大ボタン・要点の帯・状態カード）。標準に戻すと形も戻る。"""
    import pytest

    pytest.importorskip("flet")
    import flet as ft
    import flet.canvas as cv

    from genpin.ui import components as C
    from genpin.ui import theme as T

    assert set(T.SMARTCRAFT) <= set(T.STANDARD) and T.LAYOUT == "standard"
    fields = [{"key": "itm", "label": "品目", "value": None, "active": False, "on_click": lambda: None}]
    try:
        assert T.apply("smartcraft") == "smartcraft"
        assert T.LAYOUT == "smartcraft" and C.is_smartcraft() and not C.is_fiori()
        assert T.PRIMARY == "#0d72d2" and T.BG == "#eef2f7"
        assert C.primary_button("開始").border_radius == 999                    # 丸型
        assert C.button("中断する", kind="danger").bgcolor == T.RED_BG          # 淡いオレンジ地にオレンジ赤
        assert C.section_title("実績").controls[0].color == T.PRIMARY_DARK       # 青の太字の見出し
        bar = C.filter_bar(fields)
        stack = bar.controls[0]
        assert isinstance(stack, ft.Stack) and stack.controls[0].key == "f_itm"  # 枠の上にラベルが浮く欄
        assert stack.controls[1].content.value == "品目" and bar.controls[-1].key == "f_clear"
        tabs = C.tabs([("着手できる", 3), ("作業中", 1)], 0, lambda i: None)
        pills = tabs.controls[0].content.controls
        assert [p.key for p in pills] == ["tab_0", "tab_1"] and pills[0].border_radius == 999
        # 斜めの大ボタン：平行四辺形（左辺が斜め）。押せないときは灰色で on_click なし
        sb = C.slant_button("開始する", lambda: None, key="btn_main")
        path = sb.content.shapes[0]
        assert isinstance(sb.content, cv.Canvas) and path.elements[0].x == C.SLANT and path.paint.color == T.START_BG
        assert sb.ink is True and sb.on_click is not None    # 波紋つき＝文字の上でもクリックのカーソル（波紋は透明）
        off = C.slant_button("終了する", lambda: None, kind="finish", disabled=True)
        assert off.on_click is None and not off.ink and off.content.shapes[0].paint.color == T.DISABLED_BG
        assert C.slant_button("終了する", lambda: None, kind="finish").content.shapes[0].paint.color == T.FINISH_BG
        # 要点の帯と状態カード（帯の色＋文字。長い停止は本体も色づく）
        band = C.sc_band([("現品票", "JP1-0000000001")], action=sb)
        assert band.bgcolor == T.TOPBAR_BG and band.content.controls[-1] is sb
        card = C.state_card("設備", [C.kv_row("出来高", 470)], tone="stop", state="停止中")
        head, body = card.content.controls
        assert head.bgcolor == T.BAND_STOP and body.bgcolor == T.STOP_TINT
        assert C.state_card("x", C.txt("y"), tone="pause", state="中断中").content.controls[0].bgcolor == T.BAND_PAUSE
    finally:
        assert T.apply("standard") == "standard"
    assert T.LAYOUT == "standard" and T.BTN_RADIUS is None and C.primary_button("開始").border_radius == T.RADIUS
    assert not isinstance(C.filter_bar(fields).controls[0], ft.Stack)


def test_fiori_parts():
    """SAP Fiori の型の部品（components の「SAP Fiori の型」）：列・詳細のページ・フッターの並べ方・空の列。"""
    import pytest

    pytest.importorskip("flet")
    import flet as ft

    from genpin.ui import components as C

    # fcl は印を持ち、fiori_page はそれを見て白い面に載せない（fcl でない中身は白い面に載せる）
    cols = C.fcl(C.txt("一覧"), C.txt("詳細"))
    assert cols.data == {"fcl": True} and len(cols.controls) == 2
    assert C.fiori_page(cols).controls[-1] is cols
    plain = C.txt("中身")
    assert C.fiori_page(plain).controls[-1].content is plain
    # フッター：1行（右寄せの空き）／折り返し／縦積み
    b = [C.outline_button("複製"), C.primary_button("保存")]
    assert isinstance(C.footer_bar(b).content, ft.Row) and C.footer_bar(b).content.wrap is False
    assert C.footer_bar(b, layout="wrap").content.wrap is True
    assert isinstance(C.footer_bar(b, layout="stack").content, ft.Column)
    # 一覧の列・選択リスト・詳細のページ・空の列・ラベル付きの欄
    sl = C.select_list([{"value": 1, "label": "A"}, {"value": 2, "label": "B"}], 2, lambda v: None, key="x")
    assert [r.key for r in sl.controls] == ["x_0", "x_1"] and sl.controls[1].bgcolor is not None
    assert len(C.select_list([], None, lambda v: None, key="x").controls) == 1          # 空の表示
    lc = C.list_column("品目", 3, sl, filt=C.txt("絞り込み"), footer=C.footer_bar(b))
    assert isinstance(lc, ft.Column) and len(lc.controls) == 2
    op = C.object_page(C.object_header("X"), [C.obj_section("ステップ", C.txt("s"), count=1)], top=[C.txt("注意")])
    assert isinstance(op, ft.Column)
    assert isinstance(C.empty_page("選ばれていません", hint="選んでください"), ft.Column)
    assert C.filter_field("表", C.text_input(), expand=1).expand == 1
    sec = C.obj_section("完了", C.txt("表"), count=2, expand=True)
    assert sec.expand is True and sec.controls[-1].expand is True
