"""スキャン欄（components.ScanField）の読取の扱い（DESIGN_NOTES 259・269・274）：偽のページ・ctx で直接呼ぶ。

読み終えた前の値を次の値から外すこと、遅れて欄を空にすること、手で打ち直した値の頭を削らないこと、読取の列と hold
（ボタンの処理が例外で終わっても列が流れる・押した順に処理する）、同じ画面の今の欄への振り替え、隠れた場面・画面から
外れた欄の読取を捨てること、focus_scan_now のフォーカスの世代の判定、reuse を確かめる。工程実績入力では、ボタンの処理中に
読んだ値が完了入力の場面へ届かないことを確かめる。実際のリーダー・フォーカスはブラウザ（tools/check_web.py）で確かめる。
"""
import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("flet")

import flet as ft  # noqa: E402

from test_ui_koutei_jisseki import _screen  # noqa: E402


class E:
    def __init__(self, d):
        self.data = d


@pytest.fixture(autouse=True)
def _scan_state(monkeypatch):
    """読取の列・今のスキャン欄・フォーカスの世代はモジュールの共有の状態なので、テストごとに空にする。"""
    from genpin.ui import components as C
    from genpin.ui import theme as T

    C._scan_q.clear()
    C._scan_state.update(busy=False, hold=0)
    monkeypatch.setattr(C, "_scan_ref", None)
    monkeypatch.setattr(C, "_APP_CTX", None)
    monkeypatch.setattr(C, "_focus", {"gen": 0, "input": 0, "holder": None})
    monkeypatch.setattr(C.ScanField, "SCAN_QUIET_SEC", 0.0)   # 次の読取を待つ間（test_tsugi_no_yomitori_wo_matsu で確かめる）
    yield
    C._scan_q.clear()
    C._scan_state.update(busy=False, hold=0)
    T.apply("standard")


def _ctx(**kw):
    return SimpleNamespace(**({"demo_mode": False, "page": None, "shell": None} | kw))


class Owner:
    """画面の代わり：スキャン欄のハンドラの持ち主（同じ画面の欄の振り替えは持ち主で判定する）。"""

    def __init__(self):
        self.got = []

    def a(self, v):
        self.got.append(("a", v))

    def b(self, v):
        self.got.append(("b", v))


async def test_mae_no_atai_wo_hazusu():
    """前の読取が欄に残ったまま次の読取が続けて入っても、前の値を頭から外す（前 S9999・次 S99990）。"""
    from genpin.ui import components as C

    got = []
    sf = C.ScanField(_ctx(), "x", got.append, key="t1")
    await sf._submit(E("S9999"))
    sf.field.value = "S9999S99"           # 空にする前に次の読取が届き始めた
    await sf._submit(E("S9999S99990"))
    assert got == ["S9999", "S99990"]
    await sf._submit(E("ＪＰ１－０００１"))   # 全角は半角にそろえる（前の値で始まらないのでそのまま）
    assert got[-1] == "JP1-0001"


async def test_okurete_kesu(monkeypatch):
    """読んだ値は SCAN_CLEAR_SEC の後、欄が読んだときのままなら消す。次の打鍵が届いていれば消さない。"""
    from genpin.ui import components as C

    monkeypatch.setattr(C.ScanField, "SCAN_CLEAR_SEC", 0.01)
    got = []
    sf = C.ScanField(_ctx(), "x", got.append, key="t2")
    sf.field.value = "A1"
    await sf._submit(E("A1"))
    await asyncio.sleep(0.05)
    assert sf.field.value == "" and sf._consumed == ""
    sf.field.value = "B2"
    await sf._submit(E("B2"))
    sf.field.value = "B2C"                # 次の読取の途中
    await asyncio.sleep(0.05)
    assert sf.field.value == "B2C" and sf._consumed == "B2"   # 打っている途中は消さない・覚えは残す
    assert got == ["A1", "B2"]


async def test_te_nyuuryoku_no_atama_wo_kezuranai(monkeypatch):
    """前の値の覚えは、欄の値が前の値で始まり、前の Enter から SCAN_JOIN_SEC 以内のときだけ使う（269）。"""
    from genpin.ui import components as C

    monkeypatch.setattr(C.ScanField, "SCAN_CLEAR_SEC", 0.01)
    got = []
    sf = C.ScanField(_ctx(), "x", got.append, key="t3")
    await sf._submit(E("S9999"))
    await sf._submit(E("S99990"))         # すぐに続いた（読取とみなす）：前の値を外す
    assert got == ["S9999", "0"]
    sf._consumed_at -= C.ScanField.SCAN_JOIN_SEC + 1   # 時間がたってから足して Enter：全部を読む
    await sf._submit(E("S999901"))
    assert got[-1] == "S999901"
    await sf._submit(E("S1002"))          # 消して打ち直した（前の値で始まらない）
    assert got[-1] == "S1002"
    await sf._submit(E("S100"))           # 前の値より短い（頭を削らない）
    assert got[-1] == "S100"
    # 遅れて空にする処理：欄が前の値で始まらなくなっていたら、覚えを捨てる
    sf.field.value = "X"
    await asyncio.sleep(0.05)
    assert sf._consumed == "" and sf.field.value == "X"


async def test_hold_reigai_demo_nagareru():
    """ボタンの処理中に読んだ値は列に積み、処理が例外で終わっても後で処理する。hold は 0 に戻る。"""
    from genpin.ui import components as C

    got = []
    sf = C.ScanField(_ctx(), "x", got.append, key="t4")

    async def bad():
        await sf._submit(E("A1"))
        assert got == [] and C._scan_q        # 処理中は積むだけ
        raise RuntimeError("boom")

    await C._guarded(bad)(None)
    await asyncio.sleep(0.05)
    assert got == ["A1"] and C._scan_state["hold"] == 0 and not C._scan_q


async def test_osu_jun_to_shori_jun(monkeypatch):
    """フォーカスを戻す往復の間に届いた読取も、押したボタンの処理の後に処理する（押した順。269）。"""
    from genpin.ui import components as C

    order = []
    sf = C.ScanField(_ctx(), "x", lambda v: order.append(("scan", v)), key="t5")

    async def focus_now():
        await sf._submit(E("A1"))             # 往復を待つ間に読取が届いた

    monkeypatch.setattr(C, "focus_scan_now", focus_now)

    async def btn():
        order.append(("btn", None))

    await C._guarded(btn)(None)
    await asyncio.sleep(0.05)
    assert order == [("btn", None), ("scan", "A1")]


async def test_onaji_gamen_no_ima_no_ran_e():
    """処理中に読んだ値は、その間に同じ画面の別の欄が今の欄になれば、その欄のハンドラで処理する。"""
    from genpin.ui import components as C

    o = Owner()
    s1 = C.ScanField(_ctx(), "x", o.a, key="t6a")
    C._scan_state["hold"] += 1
    await s1._submit(E("A1"))
    C.ScanField(_ctx(), "y", o.b, key="t6b")   # 描き直しで別の欄（同じ画面）
    C._scan_state["hold"] -= 1
    await C._scan_drain()
    assert o.got == [("b", "A1")]


async def test_hazureta_ran_no_yomitori_wa_suteru(monkeypatch):
    """読んだ欄がもう画面に無く、今の欄も同じ画面のものでない（別の画面・場面）なら、どのハンドラにも渡さない。
    ダイアログが開いているときも渡さない（269）。"""
    from genpin.ui import components as C
    from genpin.ui import context as X

    logs = []
    monkeypatch.setattr(X, "log", lambda *a: logs.append(a))
    body = ft.Container()
    ctx = _ctx(shell=SimpleNamespace(body=ft.Container(content=body)))
    o1, o2 = Owner(), Owner()
    s1 = C.ScanField(ctx, "x", o1.a, key="t7a")
    body.content = s1.control
    C._scan_state["hold"] += 1
    await s1._submit(E("A1"))
    body.content = ft.Column([])                  # 場面が変わってスキャン欄が無くなった
    C._scan_state["hold"] -= 1
    await C._scan_drain()
    assert o1.got == [] and any(a[0] == "scan-drop" and a[1] == "A1" for a in logs)

    s2 = C.ScanField(ctx, "y", o2.b, key="t7b")    # 別の画面の欄（持ち主が違う）
    body.content = s2.control
    C._scan_state["hold"] += 1
    await s1._submit(E("B1"))
    C._scan_state["hold"] -= 1
    await C._scan_drain()
    assert o1.got == [] and o2.got == []          # 別の画面のハンドラにも渡さない

    body.content = s1.control                     # 読んだ欄が載っていても、ダイアログが開いていれば渡さない
    s1.activate()
    ctx.page = SimpleNamespace(_dialogs=SimpleNamespace(controls=[SimpleNamespace(open=True)]))
    C._scan_state["hold"] += 1
    await s1._submit(E("C1"))
    C._scan_state["hold"] -= 1
    await C._scan_drain()
    assert o1.got == []
    ctx.page = SimpleNamespace(_dialogs=SimpleNamespace(controls=[]))
    C._scan_state["hold"] += 1
    await s1._submit(E("D1"))
    C._scan_state["hold"] -= 1
    await C._scan_drain()
    assert o1.got == [("a", "D1")]


async def test_focus_scan_now_no_sedai(monkeypatch):
    """focus_scan_now：利用者が別の入力欄へ移ってまだ持っていたら奪わない（手放したら戻す。DESIGN_NOTES 280）。
    ダイアログが開いていたら何もしない。
    フォーカスを持っているとき・作ったばかりの欄にも何もしない。"""
    from genpin.ui import components as C

    ctx = _ctx(page=SimpleNamespace(_dialogs=SimpleNamespace(controls=[])))
    monkeypatch.setattr(C, "_APP_CTX", ctx)
    sf = C.ScanField(ctx, "x", lambda v: None, key="t8")
    calls = []

    async def focus():
        calls.append(1)

    sf.focus = focus
    await C.focus_scan_now()
    assert calls == []                            # 作ったばかり
    sf.born -= C.SCAN_NEW_SEC + 1
    sf._on_focus()
    await C.focus_scan_now()
    assert calls == []                            # フォーカスを持っている
    sf._on_blur()
    await C.focus_scan_now()
    assert calls == [1]                           # ボタンを押してフォーカスが外れた：戻す
    qty = SimpleNamespace(control=SimpleNamespace(_i=901))
    C._bump_focus(qty)                            # 利用者が数量の欄などを押した（まだ持っている）
    await C.focus_scan_now()
    assert calls == [1]
    C._input_blur(qty)                            # ボタンを押して数量の欄がフォーカスを手放した：戻す
    await C.focus_scan_now()
    assert calls == [1, 1]
    sf._on_focus()
    sf._on_blur()
    ctx.page._dialogs.controls.append(SimpleNamespace(open=True))   # ダイアログが開いている
    await C.focus_scan_now()
    assert calls == [1, 1]
    ctx.page._dialogs.controls.clear()
    await C.focus_scan_now()
    assert calls == [1, 1, 1]


async def test_yomitori_ga_utsushita_focus_wo_ubawanai(monkeypatch):
    """読取の処理が数量の欄などへフォーカスを移したら（text_input の on_focus）、処理の後にスキャン欄へ奪い返さない。
    移さなかったときは戻す（棚卸の実棚数量。DESIGN_NOTES 277）。"""
    from genpin.ui import components as C

    calls = []
    monkeypatch.setattr(C, "refocus_scan", lambda *a, **k: calls.append(1))

    def to_qty(v):
        C._bump_focus(SimpleNamespace(data=None))   # 数量の欄がフォーカスを得た
    sf = C.ScanField(_ctx(), "x", to_qty, key="t8b")
    await sf._submit(E("A1"))
    assert calls == []
    sf.on_scan = lambda v: None
    await sf._submit(E("B1"))
    assert calls == [1]


async def test_reuse():
    """reuse：文言とハンドラだけを替えて今の欄にする。文言が変わったときだけ hint_changed を立てる。"""
    from genpin.ui import components as C

    o = Owner()
    sf = C.ScanField(_ctx(), "はじめ", o.a, key="t9")
    other = C.ScanField(_ctx(), "ほか", o.b, key="t9b")
    assert C._scan_ref() is other
    assert sf.reuse("はじめ", o.b) is sf and C._scan_ref() is sf
    assert not getattr(sf, "hint_changed", False) and sf.on_scan == o.b
    sf.reuse("つぎ")
    assert sf.hint_changed and sf.field.hint_text == "つぎ" and sf.on_scan == o.b
    sf.update_hint()
    assert not sf.hint_changed


def test_scan_field_no_autofocus():
    """scan_field：使い続ける欄でも autofocus を場面に合わせる（棚卸の数量の入力中は数量の欄に譲る。DESIGN_NOTES 279）。"""
    from genpin.ui import components as C

    class Gamen:
        ctx = _ctx()

        def on_scan(self, v):
            pass

    g = Gamen()
    sf = C.scan_field(g, "tana", "スキャン", g.on_scan)
    assert sf.field.autofocus
    assert C.scan_field(g, "tana", "スキャン", g.on_scan, autofocus=False) is sf and not sf.field.autofocus
    assert C.scan_field(g, "tana", "スキャン", g.on_scan) is sf and sf.field.autofocus


async def test_kanryou_nyuuryoku_ni_todokanai(db):
    """工程実績入力：作業の場面でボタンの処理中に読んだ作業者カードは、その処理で完了入力に移ったら処理しない
    （見えないまま作業者を加えない。シェルが無くても場面の判定で止める）。作業の場面に戻ってからの読取は処理する。"""
    from genpin.ui import components as C

    s = await _screen(db)
    await s.open_lot("JP1-0004821785")
    await s.on_scan_work("PL-300-07")
    await s.kaishi()
    assert s.y["joutai"] == "SAGYOU_CHUU" and s.scene == "work"

    async def ninzuu():
        r = await s.db.query("SELECT count(*)::int AS n FROM T_KOUTEI_JISSEKI_SAGYOUSHA WHERE koutei_jisseki_id = $1 "
                             "AND sakujo_flg = 0", [s.jid()])
        return r[0]["n"]

    kazu = await ninzuu()
    sf = s._scans["scan_work"]
    assert C._in_tree(s.root, sf.field)

    async def btn():                       # 「完了入力」の処理中に読んだ
        await sf._submit(E("S1002"))
        s.to_kanryou()

    await C._guarded(btn)(None)
    await asyncio.sleep(0.05)
    assert s.scene == "kanryou" and await ninzuu() == kazu
    # シェルがあるとき（ブラウザ）は列の段階で捨てる
    s.ctx.shell = SimpleNamespace(body=ft.Container(content=s.root))

    async def btn2():
        await sf._submit(E("S1002"))

    await C._guarded(btn2)(None)
    await asyncio.sleep(0.05)
    assert await ninzuu() == kazu
    s.scene = "work"
    s.draw()
    await s.on_scan_work("S1002")
    assert await ninzuu() == kazu + 1


async def test_fuka_no_lot_de_buzai_wo_yomu(db):
    """着手できないロットの画面で材料（RAW）のロットを読んだ：「開始を押してから」とは言わない（274）。開始待ちなら言う。"""
    s = await _screen(db)
    raw = await s.db.query("SELECT l.genpinhyo_no FROM T_LOT l JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id "
                           "WHERE i.hinmoku_kbn = 'RAW' AND l.sakujo_flg = 0 ORDER BY l.genpinhyo_no LIMIT 1")
    no = raw[0]["genpinhyo_no"]
    ge = SimpleNamespace(code="X", to_dict=lambda: {"code": "X", "message": "m"})   # 開けなかった理由（何でもよい）
    s.y = {"joutai": "CHAKUSHU_FUKA", "buzai": [{"x": 1}]}
    d = await s.yonda_err(no, ge)
    assert d["code"] == "BUZAI_KAISHI_FUKA" and "開始の後" not in d["message"] and "開始できない" in d["message"], d
    s.y = {"joutai": "KAISHI_MACHI", "buzai": [{"x": 1}]}
    d = await s.yonda_err(no, ge)
    assert d["code"] == "BUZAI_KAISHI_MAE" and "開始の後に読みます" in d["message"]


@pytest.mark.parametrize("theme", ["standard", "smarthr", "fiori", "smartcraft"])
async def test_scan_ran_wa_gamen_no_ki_kara_tadoreru(db, theme, monkeypatch):
    """列の読取は「読んだ欄が画面に載っているか」を部品の木（content・controls）をたどって判定する（269）。どの画面・
    テーマでも、作ったスキャン欄が組み立てた画面からたどれること（たどれないと、処理中に読んだ値を捨ててしまう）。"""
    from test_ui_screens import CASES, FakePage

    from genpin.ui import components as C
    from genpin.ui import theme as T
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext

    made = []
    orig = C.ScanField.activate

    def activate(self):
        made.append(self)
        return orig(self)

    monkeypatch.setattr(C.ScanField, "activate", activate)
    ctx = AppContext(FakePage())
    ctx.db = db
    ctx.screens = load_screens()
    await ctx.set_user("takahashi", "PL1")
    by_route = {m.ROUTE: m for m in ctx.screens}
    T.apply(theme)
    ng, n = [], 0
    for route, params in CASES:
        made.clear()
        c = await by_route[route].build(ctx, dict(params))
        cur = C._scan_ref() if C._scan_ref else None
        if made and cur in made:
            n += 1
            if not C._in_tree(c, cur.field):
                ng.append(f"{route} {params} {cur.field.key}")
    assert n >= 5 and not ng, ng


def test_set_body_de_scan_ran_wo_okurinaosanai(monkeypatch):
    """描き直し（C.set_body）で、使い続けるスキャン欄を Flutter へ送り直さない（DESIGN_NOTES 275）。Container の content を
    直に替えると、key が同じでも中身をまるごと送り直し、欄が Python の少し前の値で作り直されて読取の途中の文字が欠けた。
    差分は Flet 1.1.4 の ObjectPatch で作り、送るときと同じに msgpack で符号化して前の状態を覚えさせる。"""
    import msgpack
    from flet.controls.base_control import BaseControl
    from flet.controls.object_patch import ObjectPatch
    from flet.messaging.protocol import configure_encode_object_for_msgpack

    from genpin.ui import components as C

    monkeypatch.setattr(C, "refocus_scan", lambda *a, **k: False)   # 非同期のループが無い（フォーカスは別のテスト）
    enc = configure_encode_object_for_msgpack(BaseControl)

    class Gamen:
        ctx = _ctx()

        def on_scan(self, v):
            pass

    hazusu = []   # 部品表から外された部品（Flet の session.patch_control は removed にあって added に無い部品を外す）

    def okuru(root):
        p, added, removed = ObjectPatch.from_diff(root, root, control_cls=BaseControl)
        msgpack.packb(p.to_message(), default=enc)
        hazusu[:] = [c for c in removed if c._i not in {a._i for a in added}]
        return p.patch

    def fukumu(ops, target):
        def walk(v):
            if v is target:
                return True
            if isinstance(v, (list, tuple)):
                return any(walk(x) for x in v)
            return any(walk(getattr(v, a, None)) for a in ("content", "controls") if getattr(v, a, None) is not None)
        return any(walk(op.get("value")) for op in ops)

    for naosu in (False, True):
        g = Gamen()
        root = ft.Container()

        texts, waku = [], []

        def draw(msg):
            sf = C.scan_field(g, "scan_t", "スキャン", g.on_scan)
            texts.append(ft.Text(msg))
            waku.append(ft.Container(sf.control))   # 1つの子として使い続ける（トレース照会の見出し）
            body = ft.Column([texts[-1], waku[-1], ft.Text("下")])
            if naosu:
                C.set_body(root, body, "bamen")
            else:
                root.content = ft.Container(body, key="bamen")
            return sf

        sf = draw("1")
        p, _, _ = ObjectPatch.from_diff(None, root, control_cls=BaseControl)
        msgpack.packb(p.to_message(), default=enc)
        draw("2")
        okuru(root)
        hazusu2 = list(hazusu)
        sf2 = draw("3")
        assert sf2 is sf   # 同じ欄を使い続ける（scan_field）
        ops = okuru(root)
        assert fukumu(ops, sf.field) is (not naosu)
        if naosu:   # 変わった文字だけを送る
            assert [op["path"][-1] for op in ops] == ["value"] and ops[0]["value"] == "3"
            # 使い続けている欄も「外した部品」に入る（Flet 1.1.4）→ update_body・after_body_update で部品表に戻す
            assert sf.field in hazusu2
            index = {}
            C._APP_CTX = SimpleNamespace(page=SimpleNamespace(session=SimpleNamespace(index=index)),
                                         shell=SimpleNamespace(body=SimpleNamespace(content=root)))
            # key で突き合わせた比較は新しい部品に _frozen の印を付ける（値を変えると Flet が例外にする）→ 外す
            assert hasattr(texts[-1], "_frozen")
            C.after_body_update(root)
            assert index[sf.field._i] is sf.field and index[sf.control._i] is sf.control
            assert not hasattr(texts[-1], "_frozen")
            assert sf.control._parent() is waku[-1]   # 親を今の枠に付け直す（欄の update() がページへたどれる）
            texts[-1].value = "4"   # 1分ごとの作業時間の更新など


def _flet_okuru():
    """Flet 1.1.4 の page.update() と同じ送り方：ObjectPatch で差分を作り、送るときと同じに msgpack で符号化し
    （前の状態の控えを作らせる）、session.patch_control と同じに部品表を直す（removed を抜き、added を入れる）。"""
    import msgpack
    from flet.controls.base_control import BaseControl
    from flet.controls.object_patch import ObjectPatch
    from flet.messaging.protocol import configure_encode_object_for_msgpack

    enc = configure_encode_object_for_msgpack(BaseControl)
    index: dict = {}

    def okuru(ctl, first=False):
        p, added, removed = ObjectPatch.from_diff(None if first else ctl, ctl, control_cls=BaseControl)
        msgpack.packb(p.to_message(), default=enc)
        for c in removed:
            index.pop(c._i, None)
        for c in added:
            index[c._i] = c
        return p.patch

    return okuru, index


def _fukumu(ops, target) -> bool:
    """差分の中に target（部品）が丸ごと入っているか。"""
    def walk(v):
        if v is target:
            return True
        if isinstance(v, (list, tuple)):
            return any(walk(x) for x in v)
        return any(walk(getattr(v, a, None)) for a in ("content", "controls") if getattr(v, a, None) is not None)
    return any(walk(op.get("value")) for op in ops)


@pytest.mark.parametrize("kaisuu", [1, 2])
def test_set_body_no_ato_mo_bubun_no_koushin_ga_todoku(kaisuu, monkeypatch):
    """同じ key で描き直した（C.set_body・after_body_update）後も、本文の部品をその場で変えた差分が届く（DESIGN_NOTES 278）。
    (1) 本文の中の部品の visible を変えて祖先（外枠より上。page.update() の代わり）から送ると届く（上部バーの「案内」）、
    (2) 作り直した Column の controls.append・付け替えが届く、(3) 使い続けるスキャン欄は差分に入らない、
    (4) 印（_frozen）が残らず、作り直した部品・使い続けている部品の親をたどると page に着き、使い続けている部品
    （スキャン欄・移動の便番号の欄のような入力欄）が部品表にある。"""
    from genpin.ui import components as C

    monkeypatch.setattr(C, "refocus_scan", lambda *a, **k: False)   # 非同期のループが無い（フォーカスは別のテスト）
    okuru, index = _flet_okuru()
    C._APP_CTX = SimpleNamespace(page=SimpleNamespace(session=SimpleNamespace(index=index)))

    class Gamen:
        ctx = _ctx()

        def on_scan(self, v):
            pass

    g = Gamen()
    aite = C.text_input("", key="aite")   # 画面が1回だけ作って描き直しのたびに使う入力欄（移動の便番号）
    page = ft.Column([])                    # page（シェル）の代わり
    root = ft.Container()
    page.controls.append(root)
    cur: dict = {}

    def draw(n):
        sf = C.scan_field(g, "scan_t", "スキャン", g.on_scan)
        cur["ns"] = ft.Row([ft.Text("次へ")], visible=False)   # C.next_step（案内が切）の代わり
        cur["lst"] = ft.Column([ft.Text(f"a{n}")], key="lst")
        cur["waku"] = ft.Container(sf.control)   # 1つの子として使い続ける（トレース照会の見出し）
        C.set_body(root, ft.Column([ft.Text(str(n)), cur["waku"], ft.Container(ft.Column([cur["ns"]])),
                                    ft.Row([ft.Column([aite])]), cur["lst"]]), "bamen")
        return sf

    sf = draw(0)
    okuru(page, first=True)
    for n in range(1, kaisuu + 1):
        assert draw(n) is sf
        ops = okuru(root)
        assert ops and not _fukumu(ops, sf.field) and not _fukumu(ops, aite)   # (3)
        C.after_body_update(root)

    # (4)
    def walk(c):
        yield c
        for a in ("content", "controls"):
            v = getattr(c, a, None)
            for x in (v if isinstance(v, list) else [v]):
                if isinstance(x, ft.Control):
                    yield from walk(x)
    assert not [c for c in walk(page) if "_frozen" in c.__dict__]
    for c in (cur["ns"], cur["lst"], sf.field, sf.control, aite):
        p = c
        while p is not page:
            p = p._parent()
            assert p is not None
    assert index[sf.field._i] is sf.field and index[sf.control._i] is sf.control and index[aite._i] is aite
    cur["ns"].visible = True   # 1分ごとの更新・部分の update の代わりに値を変えられる（Frozen で例外にならない）

    # (1) 祖先から送る（app.toggle_annai の page.update()）
    ops = okuru(page)
    assert [o["value"] for o in ops if o["path"][-1] == "visible"] == [True], ops
    # 次の同じ key の描き直しでも、送った値どうしで比べる（今は見えているので visible の差分は無い）
    draw(kaisuu + 1)
    assert cur["ns"].visible is False
    ops = okuru(root)
    assert [o["value"] for o in ops if o["path"][-1] == "visible"] == [False], ops
    C.after_body_update(root)

    # (2) 作り直した Column の append・付け替え
    lst = cur["lst"]
    lst.controls.append(ft.Text("NEW"))
    ops = okuru(lst)
    assert [o["op"] for o in ops] == ["add"] and ops[0]["value"].value == "NEW"
    lst.controls = [ft.Text("REPL")]
    ops = okuru(lst)
    assert ops and any(getattr(o.get("value"), "value", None) == "REPL" for o in ops), ops
    assert index[aite._i] is aite and index[sf.field._i] is sf.field


def _kieta_ran_no_gamen(monkeypatch):
    """スキャン欄と数量の欄（text_input）のある本文を Flet と同じ送り方で載せる（DESIGN_NOTES 280 のテスト）。
    draw(qty=True/False) で描き直して送り、after_body_update まで呼ぶ。スキャン欄へフォーカスを戻した回数を数える。"""
    from genpin.ui import components as C

    okuru, index = _flet_okuru()
    C._APP_CTX = SimpleNamespace(page=SimpleNamespace(session=SimpleNamespace(index=index),
                                                      _dialogs=SimpleNamespace(controls=[])), shell=None)

    class Gamen:
        ctx = _ctx()

        def on_scan(self, v):
            pass

    g = Gamen()
    page = ft.Column([])
    root = ft.Container()
    page.controls.append(root)
    cur: dict = {"focus": 0}

    def draw(qty: bool, first=False):
        sf = C.scan_field(g, "scan_t", "スキャン", g.on_scan)
        cur["qty"] = C.text_input("", key="qty") if qty else None
        C.set_body(root, ft.Column([sf.control] + ([cur["qty"]] if qty else []) + [ft.Text("下")]), "bamen")
        okuru(page if first else root, first=first)
        C.after_body_update(root)
        return sf

    sf = draw(True, first=True)
    sf.born -= C.SCAN_NEW_SEC + 1

    async def focus():
        cur["focus"] += 1
    sf.focus = focus
    return C, sf, draw, cur


def _on(ctl):
    return SimpleNamespace(control=ctl)   # Flet の on_focus・on_blur の e（e.control が欄）


async def test_kieta_nyuuryoku_ran_kara_scan_ran_e(monkeypatch):
    """(a) フォーカスを持っていた text_input が同じ key の描き直しで消えたら、スキャン欄へ戻す。Flutter は消えた欄の
    on_blur を送らないので、部品表に無いことで判定する（DESIGN_NOTES 280）。ボタンを押して欄がフォーカスを手放した
    （on_blur）ときも、描き直した後に戻す。"""
    C, sf, draw, cur = _kieta_ran_no_gamen(monkeypatch)
    C._bump_focus(_on(cur["qty"]))
    sf._on_blur()
    assert C._input_holds_focus()
    draw(False)                       # 実棚を登録（Enter）：数量の欄が消える
    await asyncio.sleep(0.05)
    assert cur["focus"] == 1 and not C._input_holds_focus()
    # ボタンを押して欄がフォーカスを手放した（欄は残る）
    draw(True)
    C._bump_focus(_on(cur["qty"]))
    await asyncio.sleep(0.05)
    C._input_blur(_on(cur["qty"]))
    draw(True)
    await asyncio.sleep(0.05)
    assert cur["focus"] == 2


async def test_nokotta_nyuuryoku_ran_kara_ubawanai(monkeypatch):
    """(b) 同じ key で作り直されて残る text_input（打っている途中に描き直しが挟まった欄）からは奪わない。作り直した欄は
    前の欄の _i を受け継ぐので、届く on_blur（新しい部品）でも手放したと分かる。"""
    C, _, draw, cur = _kieta_ran_no_gamen(monkeypatch)
    old = cur["qty"]
    C._bump_focus(_on(old))
    draw(True)
    await asyncio.sleep(0.05)
    assert cur["qty"] is not old and cur["qty"]._i == old._i
    assert C._input_holds_focus() and cur["focus"] == 0
    await asyncio.sleep(C.SCAN_NEW_SEC + 0.3)   # refocus_scan のあとの確かめ（delay）でも奪わない
    assert cur["focus"] == 0
    C._input_blur(_on(cur["qty"]))
    assert not C._input_holds_focus()


async def test_yomitori_ga_dashita_ran_kara_ubawanai(monkeypatch):
    """(c) 読取の処理で新しく出た数量の欄（autofocus・focus()。棚卸の実棚数量。DESIGN_NOTES 277）は、描き直しの時点では
    まだフォーカスを持っていない（on_focus は後から届く）が、届いた後にスキャン欄へ奪い返さない。"""
    C, sf, draw, cur = _kieta_ran_no_gamen(monkeypatch)
    draw(False)
    sf._on_focus()                    # スキャン欄で読んだ
    draw(True)                        # 読取の処理：数量の欄を出す
    await asyncio.sleep(0)
    sf._on_blur()
    C._bump_focus(_on(cur["qty"]))    # 数量の欄の autofocus が効いた
    await asyncio.sleep(0.8 + 0.3)    # refocus_scan の delay の後も
    assert cur["focus"] == 0 and C._input_holds_focus()


async def test_gamen_kara_hazureta_scan_ran_no_focus_no_shirushi(monkeypatch):
    """画面から外れていた（タブを移って本文ごと送り直した）スキャン欄は、戻ってきたときにフォーカスを持っていた印を外し、
    作ったばかりの欄として扱う（Flutter は欄を作り直し、前の欄の on_blur を送らない。DESIGN_NOTES 280）。部品表にある
    欄（同じ場面の描き直し）は印をそのままにする。"""
    from genpin.ui import components as C

    index: dict = {}
    C._APP_CTX = SimpleNamespace(page=SimpleNamespace(session=SimpleNamespace(index=index)))

    class Gamen:
        ctx = _ctx()

        def on_scan(self, v):
            pass

    g = Gamen()
    sf = C.scan_field(g, "tana", "スキャン", g.on_scan)
    sf.born -= 10
    index[sf.field._i] = sf.field
    sf._on_focus()
    assert C.scan_field(g, "tana", "スキャン", g.on_scan) is sf and sf.focused and sf.born < C._monotonic() - 5
    index.clear()                                   # タブを移って欄がページから外れた
    assert C.scan_field(g, "tana", "スキャン", g.on_scan) is sf
    assert not sf.focused and C._monotonic() - sf.born < C.SCAN_NEW_SEC


def test_flet_no_naibu_ni_tayoru_tokoro():
    """after_body_update が頼る Flet 1.1.4 の内部の動き（Flet を上げてここが落ちたら components._settle を見直す。
    DESIGN_NOTES 278）：key で突き合わせて作り直した部品には _frozen の印が付き、前の状態の控え（__prev_lists）が無く、
    使い続けている部品は「外した部品」に入る。符号化の関数は印の無い部品に控えを作る。"""
    from flet.controls.base_control import BaseControl
    from flet.controls.object_patch import ObjectPatch
    from flet.messaging.protocol import configure_encode_object_for_msgpack

    okuru, index = _flet_okuru()
    keep = ft.Text("keep")
    root = ft.Column([])

    def draw(n):
        root.controls = [ft.Container(ft.Column([ft.Text(str(n)), keep]), key="k")]
        return root.controls[0]

    draw(0)
    okuru(root, first=True)
    assert keep._i in index
    box = draw(1)
    _, added, removed = ObjectPatch.from_diff(root, root, control_cls=BaseControl)
    assert "_frozen" in box.__dict__ and "_frozen" in box.content.__dict__
    assert "__prev_lists" not in box.content.__dict__
    assert keep in removed and keep not in added
    enc = configure_encode_object_for_msgpack(BaseControl)
    del box.content._frozen
    enc(box.content)
    assert box.content.__dict__["__prev_lists"]["controls"] == box.content.controls


async def test_tsugi_no_yomitori_wo_matsu(monkeypatch):
    """Enter の後に次の読取が打たれている途中（欄の値が変わり続ける）なら、その Enter が届いてから順に処理する（277）。
    先に処理すると場面が変わり、次の読取が前の場面の欄と次の場面の欄に分かれて頭が欠けた（作業リスト → 作業）。"""
    from genpin.ui import components as C

    monkeypatch.setattr(C.ScanField, "SCAN_QUIET_SEC", 0.02)
    monkeypatch.setattr(C.ScanField, "SCAN_CLEAR_SEC", 5)
    o = Owner()
    sf = C.ScanField(_ctx(), "x", o.a, key="t9")

    async def utsu():   # 次の読取の打鍵（Flutter からの通知で欄の値が変わる）
        for i in (1, 2):
            await asyncio.sleep(0.01)
            sf.field.value = "L1" + "B2"[:i]
            if o.got:
                return "processed-early"
        await sf._submit(E("L1B2"))
        return "ok"

    sf.field.value = "L1"
    t = asyncio.ensure_future(utsu())
    await sf._submit(E("L1"))
    assert await t == "ok"
    assert o.got == [("a", "L1"), ("a", "B2")]
