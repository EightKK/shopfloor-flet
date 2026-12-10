"""工程実績入力の UI/UX の見直し（2回目。DESIGN_NOTES 257〜268）：画面の振る舞い（ブラウザなし。偽のページ）。

着手の取消を加わっていない人に押させないこと（257）、受け付けた一言で前の面を消すこと（265）、着手できないときに
灰色の主ボタンを出さないこと（266）、絞り込み中の件数と0件の行（263）、読んだ現品票の前置き（264）、再印刷の件数（267）、
工程の選択ダイアログ（262）、SmartCraft風の詰めた面（268）を確かめる。見た目はブラウザ（tools/check_web.py）で確かめる。
"""
import pytest

pytest.importorskip("flet")

from test_ui_koutei_jisseki import _screen  # noqa: E402
from test_ui_screens import _find_key, _texts  # noqa: E402


@pytest.fixture(autouse=True)
def _standard_theme():
    yield
    from genpin.ui import theme as T

    T.apply("standard")


def _capture(monkeypatch, name):
    """C.<name> のダイアログを開かずに、渡された引数を受け取る。"""
    from genpin.ui import components as C

    got = {}

    def fake(ctx, title, items, *a, **kw):
        got.update(title=title, items=items, args=a, kw=kw)

    monkeypatch.setattr(C, name, fake)
    return got


async def test_torikeshi_mi_sanka_osenai(db, monkeypatch):
    """加わっていない人の「その他」：着手を取り消すは押せず、理由は「作業に加わると押せます」。加わると押せる（257）。"""
    s = await _screen(db)
    await s.open_lot("JP1-0004821797")           # 中村さんが作業中
    got = _capture(monkeypatch, "choice_dialog")
    s.sonota()
    cancel = next(i for i in got["items"] if i["value"] == "cancel")
    assert cancel["disabled"] and cancel["sub"] == "作業に加わると押せます"
    await s.join()
    s.sonota()
    cancel = next(i for i in got["items"] if i["value"] == "cancel")
    assert not cancel["disabled"]
    conf = _capture(monkeypatch, "confirm_dialog")
    await s.on_sonota("cancel")
    assert "中村さんの作業も取り消されます" in conf["items"]   # confirm_dialog(ctx, title, msg, ...) の msg


async def test_ukeru_de_betsu_wo_kesu(db):
    """別のロットの面が出ている間に中断を受け付けると、面を消して受け付けの一言を出す（265）。"""
    s = await _screen(db)
    await s.open_lot("JP1-0004821785")
    await s.on_scan_work("PL-300-07")
    await s.kaishi()
    mid = await s.db.query("SELECT l.genpinhyo_no FROM T_LOT l JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id "
                           "WHERE i.itm_cd = 'MID-111' AND l.sakujo_flg = 0 AND l.genzai_suuryou > 0 "
                           "AND l.genzai_koutei_group_step_id IS NOT NULL ORDER BY l.genpinhyo_no LIMIT 1")
    await s.on_scan_work(mid[0]["genpinhyo_no"])
    assert s.betsu
    await s.on_scan_work("S9999")
    assert s.scan_err and s.betsu is None
    await s.add_worker("S1002")
    texts = _texts(s.root)
    assert s.scan_err is None and s.betsu is None and "作業者 佐藤 を追加しました" in texts
    assert "今の作業のロットではありません" not in texts


async def test_fuka_ni_shu_botan_nashi(db):
    """保留中のロット（着手できない）：赤の面だけで、灰色の主ボタン・中断・不良は出さない（266）。標準・SmartCraft風。"""
    from genpin.services import koutei_jisseki as kj

    await kj.horyuu(db, "takahashi", "JP1-0004821802", "QUALITY")
    for theme in ("standard", "smartcraft"):
        s = await _screen(db, theme=theme)
        await s.open_lot("JP1-0004821802")
        assert s.y["errors"], theme
        assert _find_key(s.root, "btn_main") is None, theme
        assert _find_key(s.root, "btn_chuudan") is None and _find_key(s.root, "btn_furyou") is None, theme
        assert _texts(s.root).count("着手できません") <= 1, theme   # 赤の面の見出しだけ（灰色のボタンは出さない）


async def test_shiborikomi_kensuu_to_zero(db):
    """工程で絞り込むとタブは「n／全m」。該当0件なら「工程の絞り込みを外す」で戻る（263）。"""
    s = await _screen(db)
    zen = len(s.slist["chakushu_dekiru"])
    assert s.tab_count("chakushu_dekiru") == zen
    pick = s.slist["chakushu_dekiru"][0]["koutei_cd"]
    s.koutei_sel = [pick]
    await s.load_list()
    n = len(s.slist["chakushu_dekiru"])
    assert 0 < n < zen and s.tab_count("chakushu_dekiru") == f"{n}／全{zen}"
    aru = {r["koutei_cd"] for r in s.slist_zen["chakushu_dekiru"]}
    nai = next(o["koutei_cd"] for o in s.koutei_opts if o["koutei_cd"] not in aru)
    s.koutei_sel = [nai]
    await s.load_list()
    assert s.slist["chakushu_dekiru"] == []
    s.tab = 0
    s.draw()
    assert _find_key(s.root, "btn_koutei_clear") is not None and "工程の絞り込みを外す" in _texts(s.root)
    await s.clear_koutei()
    assert s.koutei_sel == [] and len(s.slist["chakushu_dekiru"]) == zen and s.tab_count("chakushu_dekiru") == zen


async def test_yonda_genpinhyo_no_maeoki(db):
    """作業の場面で読んだ現品票を開けない：理由の前に「読んだ現品票 …：」を付け、今のロットの話と分ける（264）。"""
    s = await _screen(db)
    owari = await s.db.query("SELECT l.genpinhyo_no FROM T_LOT l JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id "
                             "WHERE l.sakujo_flg = 0 AND l.genzai_suuryou > 0 AND l.genzai_koutei_group_step_id IS NULL "
                             "AND i.hinmoku_kbn <> 'RAW' ORDER BY l.genpinhyo_no LIMIT 1")
    no = owari[0]["genpinhyo_no"]
    await s.open_lot("JP1-0004821802")
    await s.on_scan_work(no)
    assert s.no == "JP1-0004821802" and s.scan_err
    assert s.scan_err["message"] == f"読んだ現品票 {no}：このロットは工程がすべて完了しています。"
    await s.on_scan_work("JP1-0000000001")      # 番号が文にあるものはそのまま
    assert s.scan_err["message"].startswith("現品票 JP1-0000000001 が見つかりません")


async def test_saihakkou_kensuu(db, monkeypatch):
    """再印刷：できた枚数だけ知らせ、できなかったものは赤い面に出す（267）。"""
    from genpin.services.errors import GyoumuError
    from genpin.ui.screens import koutei_jisseki as SJ

    s = await _screen(db)

    async def fake(db_, user, no, kyoten):
        if no == "B":
            raise GyoumuError("LOT_NASHI", "B が見つかりません")
        return {}

    monkeypatch.setattr(SJ.genpinhyo, "saihakkou", fake)
    notes = []
    s.ctx.notify = lambda m, kind="ok": notes.append((m, kind))
    s.res = {"lots": [{"genpinhyo_no": "A", "shinki": True}, {"genpinhyo_no": "B", "shinki": True},
                      {"genpinhyo_no": "C", "shinki": False}]}
    await s.reprint()
    assert notes == [("ラベルを1枚印刷しました", "ok")]
    assert s.list_err and "1枚" in s.list_err["message"] and "B：B が見つかりません" in s.list_err["message"]


async def test_koutei_dialog(db, monkeypatch):
    """工程の選択：「やめる」「選択を外す」「絞り込む」。選択を外すは印を外すだけで閉じず、絞り込むで全部に戻る（262）。"""
    from genpin.ui import components as C

    s = await _screen(db)
    pick = s.koutei_opts[0]["koutei_cd"]
    s.koutei_sel = [pick]
    shown = {}
    monkeypatch.setattr(C, "_dialog", lambda ctx, title, content, actions, **kw: shown.update(
        title=title, content=content, actions=actions))
    applied = []
    monkeypatch.setattr(C, "close_dialog", lambda ctx: applied.append("close"))
    s.pick_koutei()
    keys = [a.key for a in shown["actions"]]
    assert keys == ["dlg_cancel", "dlg_clear", "dlg_ok"]
    assert [_texts(a) for a in shown["actions"]][:2] == [["やめる"], ["選択を外す"]]
    import flet as ft

    row = _find_key(shown["content"], "mchoice_0")
    marks = [c for c in _walk(row) if isinstance(c, ft.Icon) and c.icon in (ft.Icons.CHECK_BOX,
                                                                            ft.Icons.CHECK_BOX_OUTLINE_BLANK)]
    assert marks and marks[0].icon == ft.Icons.CHECK_BOX
    await shown["actions"][1].on_click(None)     # 選択を外す
    assert marks[0].icon == ft.Icons.CHECK_BOX_OUTLINE_BLANK
    assert applied == [] and s.koutei_sel == [pick]   # 閉じない・覚えた選択は「絞り込む」まで変えない
    await shown["actions"][2].on_click(None)     # 絞り込む（印なし＝すべて）
    assert applied == ["close"] and s.koutei_sel == []


def _walk(c):
    yield c
    for attr in ("content", "controls", "leading", "trailing", "title"):
        v = getattr(c, attr, None)
        if isinstance(v, list):
            for x in v:
                yield from _walk(x)
        elif v is not None and hasattr(v, "__dict__") and not isinstance(v, str):
            yield from _walk(v)


async def test_smartcraft_tsumeta_men(db):
    """SmartCraft風の作業画面の読取エラーは詰めた面（ボタンが文の右）。標準は今までどおり（268）。"""
    import flet as ft

    s = await _screen(db, theme="smartcraft")
    await s.open_lot("JP1-0004821802")
    await s.on_scan_work("S9999")
    assert s.scan_err
    from genpin.ui import components as C

    p = C.error_to_panel(s.scan_err, actions=[ft.Text("x")], compact=True)
    assert isinstance(p.content, ft.Row) and isinstance(p.content.controls[-1], ft.Column)
    std = C.error_to_panel(s.scan_err, actions=[ft.Text("x")])
    assert not isinstance(std.content, ft.Row)
