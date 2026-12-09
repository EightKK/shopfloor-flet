"""工程実績入力の UI/UX の見直し（2026-12-09）：画面の状態・理由・振り分け（ブラウザなし。test_ui_screens の偽のページ）。

案内が切（既定）でも、今の状態の小札・押せないボタンの理由・受け付けた一言・現物への指示が出ること（DESIGN_NOTES 235）、
他の人の作業では「作業に加わる」だけが主ボタンになること（231）、工程の絞り込みを作業区ごとに覚えること（233）、
作業中に読んだ別のロットを部材の誤りにしないこと（234）を確かめる。見た目はブラウザ（tools/check_web.py）で確かめる。
"""
import pytest

pytest.importorskip("flet")

import flet as ft  # noqa: E402

from conftest import jst  # noqa: E402
from test_ui_screens import FakePage, _find_key, _texts  # noqa: E402


class FakePrefs:
    """ft.SharedPreferences の代わり（覚えた値を辞書に置く）。"""

    def __init__(self):
        self.d = {}

    async def get(self, k):
        return self.d.get(k)

    async def set(self, k, v):
        self.d[k] = v
        return True


async def _screen(db, theme="standard", user="takahashi", ku="PL1", prefs=None):
    from genpin.db.base import set_clock
    from genpin.ui import components as C
    from genpin.ui import theme as T
    from genpin.ui.app import load_screens
    from genpin.ui.context import AppContext
    from genpin.ui.screens import koutei_jisseki as SJ

    set_clock(jst(27, 12))
    T.apply(theme)
    C.set_annai(False)
    ctx = AppContext(FakePage())
    ctx.db = db
    ctx.screens = load_screens()
    ctx.prefs = prefs
    await ctx.set_user(user, ku)
    s = SJ.Jisseki(ctx, {})
    await s.load_koutei_sel()
    await s.load_list()
    s.draw()
    return s


def _btn_text(c) -> list[str]:
    return _texts(c) if c is not None else []


@pytest.fixture(autouse=True)
def _standard_theme():
    yield
    from genpin.ui import theme as T

    T.apply("standard")


async def test_tanin_no_sagyou_kuwawaru(db):
    """中村さんが作業中のロットを高橋が開く：主ボタンは「作業に加わる」だけ。中断・不良は理由つきで押せない。加わると戻る。"""
    s = await _screen(db)
    await s.open_lot("JP1-0004821797")
    assert s.mi_sanka()
    assert _find_key(s.root, "btn_main") is None and "作業に加わる" in _btn_text(_find_key(s.root, "btn_join"))
    ch = _find_key(s.root, "btn_chuudan")
    assert ch.on_click is None and "作業に加わると押せます" in _texts(ch)
    assert _find_key(s.root, "btn_furyou").on_click is None
    assert "中村さんが作業中" in _texts(_find_key(s.root, "joutai_fuda"))
    await s.join()
    assert not s.mi_sanka() and "作業に加わりました" in _texts(s.root)
    assert _find_key(s.root, "btn_join") is None and "完了入力" in _texts(_find_key(s.root, "btn_main"))
    assert _texts(_find_key(s.root, "joutai_fuda")) == ["作業中"]


async def test_smartcraft_kuwawaru(db):
    """SmartCraft風でも斜めの大ボタンが「作業に加わる」になる（標準と同じ key）。"""
    s = await _screen(db, theme="smartcraft")
    await s.open_lot("JP1-0004821797")
    assert "作業に加わる" in _texts(_find_key(s.root, "btn_join")) and _find_key(s.root, "btn_main") is None
    assert _find_key(s.root, "btn_chuudan").on_click is None


async def test_joutai_to_riyuu_annai_nashi(db):
    """案内が切でも：開始待ちの小札、装置が要る「開始」の理由、開始の一言、作業中の小札。"""
    from genpin.ui import components as C

    assert not C.annai_on()
    s = await _screen(db)
    await s.open_lot("JP1-0004821785")          # メッキ（装置が要る）
    assert _texts(_find_key(s.root, "joutai_fuda")) == ["開始待ち"]
    main = _find_key(s.root, "btn_main")
    assert main.on_click is None and "装置をスキャン" in _texts(main)
    await s.on_scan_work("PL-300-07")
    assert _find_key(s.root, "btn_main").on_click is not None
    await s.on_scan_work("S1002")                # 開始の前に読んだ作業者は開始のときに加える
    assert "S1002" in s.mae_sagyousha and "作業者 佐藤 を開始のときに加えます" in _texts(s.root)
    await s.kaishi()
    texts = _texts(s.root)
    assert any(t.startswith("開始しました") for t in texts) and "作業者 佐藤 を加えました" in texts
    assert [w["sagyousha_cd"] for w in s.y["jisseki"]["sagyousha"]] == ["S1001", "S1002"]
    assert _texts(_find_key(s.root, "joutai_fuda")) == ["作業中"]
    # 部材が残っている：完了入力の下に理由
    assert any(t.startswith("部材 あと") for t in _texts(_find_key(s.root, "btn_main")))


async def test_betsu_lot_to_fumei(db):
    """作業中に別品目の仕掛を読む → 部材の誤りにせず「今の作業のロットではありません」。未登録のコードは赤の面。"""
    s = await _screen(db)
    await s.open_lot("JP1-0004821785")
    await s.on_scan_work("PL-300-07")
    await s.kaishi()
    mid = await s.db.query("SELECT l.genpinhyo_no FROM T_LOT l JOIN M_HINMOKU i ON i.hinmoku_id = l.hinmoku_id "
                           "WHERE i.itm_cd = 'MID-111' AND l.sakujo_flg = 0 AND l.genzai_suuryou > 0 "
                           "AND l.genzai_koutei_group_step_id IS NOT NULL ORDER BY l.genpinhyo_no LIMIT 1")
    no = mid[0]["genpinhyo_no"]
    await s.on_scan_work(no)
    assert s.betsu and s.betsu["no"] == no and s.ng_hinmoku is None and s.scan_err is None
    texts = _texts(s.root)
    assert "今の作業のロットではありません" in texts and "このロットを開く" in texts
    assert _find_key(s.root, "btn_betsu_open") is not None
    s.betsu_cancel()
    assert s.betsu is None and s.no == "JP1-0004821785"
    await s.on_scan_work("S9999")
    assert s.scan_err["code"] == "SCAN_FUMEI" and "S9999 は見つかりません" in s.scan_err["message"]
    await s.on_scan_work("CL-120-02")            # 作業中に装置（登録済みのコード）
    assert s.scan_err is None and "装置は開始の前にスキャンします" in _texts(s.root)


async def test_mi_sanka_betsu_wa_sugu_hiraku(db):
    """他人の作業を見ているだけ（加わっていない）なら、別のロットを読むとそのロットをすぐ開く。"""
    s = await _screen(db)
    await s.open_lot("JP1-0004821797")           # 中村さんが作業中
    assert s.mi_sanka()
    await s.on_scan_work("JP1-0004821802")
    assert s.betsu is None and s.no == "JP1-0004821802"


async def test_list_err_nokoru(db):
    """作業リストで見つからない番号を読む → 欄の下に赤の面で残り、次の読取で消える。"""
    s = await _screen(db)
    await s.on_scan_list("JP1-0000000001")
    assert s.scene == "list" and s.list_err and s.list_err["code"] == "LOT_NASHI"
    assert any("JP1-0000000001 が見つかりません" in t for t in _texts(s.root))
    await s.on_scan_list("JP1-0004821802")
    assert s.scene == "work" and s.list_err is None


async def test_koutei_shiborikomi_oboeru(db):
    """工程の絞り込み：選んだ工程だけが出て、作業区ごとに覚える（別の作業区では効かない）。"""
    prefs = FakePrefs()
    s = await _screen(db, prefs=prefs)
    zen = s.slist["chakushu_dekiru"]
    pick = zen[0]["koutei_cd"]
    s.koutei_sel = [pick]
    await s.save_koutei_sel()
    await s.load_list()
    s.draw()
    assert s.slist["chakushu_dekiru"] and all(r["koutei_cd"] == pick for r in s.slist["chakushu_dekiru"])
    assert any(t.startswith("工程：") and t != "工程：すべて" for t in _texts(_find_key(s.root, "btn_koutei")))
    s2 = await _screen(db, prefs=prefs)          # 同じ作業区で開き直すと覚えている
    assert s2.koutei_sel == [pick] and len(s2.slist["chakushu_dekiru"]) == len(s.slist["chakushu_dekiru"])
    s3 = await _screen(db, ku="SM1", prefs=prefs)   # 別の作業区は別に覚える
    assert s3.koutei_sel == [] and "工程：すべて" in _texts(_find_key(s3.root, "btn_koutei"))
    s4 = await _screen(db, theme="smartcraft", prefs=prefs)   # SmartCraft風の一覧にも効く
    assert s4.koutei_sel == [pick] and _find_key(s4.root, "btn_koutei") is not None


async def test_kekka_label_shiji_to_machigai(db):
    """登録結果：新しいラベルを付ける指示は案内が切でも出る。完了の取消（品質・訂正）への入口。"""
    s = await _screen(db)
    await s.open_lot("JP1-0004821802")          # 前処理（装置なし）
    await s.kaishi()
    s.to_kanryou()
    s.k["vals"]["GOOD"] = "490"
    s.k["furyou"][s.k["reasons"][0]["code"]] = 10
    await s.k_touroku()
    assert s.scene == "result"
    texts = _texts(s.root)
    if s.res["label_maisuu"]:
        assert _find_key(s.root, "label_shiji") is not None
        assert f"登録しました（新しいラベル {s.res['label_maisuu']}枚）" in texts
    assert _texts(_find_key(s.root, "joutai_fuda")) == ["完了しました"]
    assert "完了を取り消す" in _texts(_find_key(s.root, "btn_machigai"))


async def test_alive_selection_area(db):
    """シェルが本文を SelectionArea で包んでも、経過の定期更新（ticker）が止まらない（alive() が True）。"""
    import flet as ft
    from types import SimpleNamespace
    s = await _screen(db)
    s.ctx.shell = SimpleNamespace(body=ft.Container(content=ft.SelectionArea(content=s.root)))
    assert s.alive()
    s.ctx.shell.body.content = ft.SelectionArea(content=ft.Text("別の画面"))
    assert not s.alive()
