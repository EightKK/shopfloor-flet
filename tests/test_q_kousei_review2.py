"""(q) マージ前の点検の指摘：部材表の「製品1あたり」で主材の登録が無い工程の手前（DESIGN_NOTES 270）、画面を離れる前の
確認を重ねない・2回問い合わせない（271）、マスタ保守の新規でも作成中の版は対象ごとに1つ（272）、承認の確認の差で
後ろだけ変えた長い文字の列（273）。"""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from genpin.db.base import update
from genpin.services import hoshu, kousei
from genpin.services.errors import GyoumuError


def _w(hid, cd, kbn, *, shuzai=False, q=None, tani="個", hiritsu=None, budomari=None):
    return {"hinmoku_id": hid, "itm_cd": cd, "sub1": None, "hinmoku_mei": cd, "hinmoku_kbn": "RAW" if kbn == "IN" else "MID",
            "kijun_tani": tani, "tounyuu_sanshutsu_kbn": kbn, "kousei_suuryou": None if q is None else Decimal(q),
            "shuzai": shuzai, "tani_kansan": [], "sanshutsu_hiritsu": None if hiritsu is None else Decimal(hiritsu),
            "hyoujun_budomari": None if budomari is None else Decimal(budomari)}


def _step(sid, no, nj, tounyuu, sanshutsu):
    return {"koutei_group_step_id": sid, "step_no": no, "nagare_jun": nj, "koutei_mei": f"工程{no}", "tounyuu": tounyuu,
            "sanshutsu": sanshutsu, "sagyou_hyoujun": [], "kensa_kikaku": []}


def test_shuzai_nashi_no_koutei_no_temae():
    """主材の登録が無く産出のある工程の手前でも「製品1あたり」を求める：その工程へ前の工程から来る品目（前の工程の産出）
    を後へ流れる品目として数える（270）。"""
    a = _step(11, 10, 0, [_w(1, "X", "IN", shuzai=True, q="1"), _w(2, "P1", "IN", q="2")],
              [_w(3, "Y", "OUT", hiritsu="1", budomari="1")])
    b = _step(12, 20, 1, [_w(4, "P2", "IN", q="3")], [_w(5, "Z", "OUT", hiritsu="1", budomari="0.9")])
    us = [{"bop_shiyou_kasho_id": 1, "shiyou_jun": 10, "nagare_jun": 0, "steps": [a, b]}]
    kousei._nagare_hinmoku(us, [], {1, 2, 3, 4, 5})
    assert b["nagare_hinmoku_ids"] == [3]                 # 主材の登録が無い：前の工程の産出 Y が流れてくる
    at = {x["itm_cd"]: x["seihin_atari"] for x in kousei.buzai_hyou({"hinmoku_id": 5, "shiyou_kasho": us})
          if x["shurui"] == "BUZAI"}
    assert at == {"P2": Decimal("3.333333"), "P1": Decimal("2.222222")}, at   # 1 ÷ 0.9 を手前の工程にも掛ける
    # 前の工程から来る品目の単位が変わるのに換算が無ければ、今までどおり求めない（推測しない。250）
    a["sanshutsu"][0]["kijun_tani"] = "kg"
    b["tounyuu"].append(_w(6, "Q", "IN", q="1", tani="m"))
    b["nagare_hinmoku_ids"] = [3, 6]
    at = {x["itm_cd"]: x["seihin_atari"] for x in kousei.buzai_hyou({"hinmoku_id": 5, "shiyou_kasho": us})
          if x["shurui"] == "BUZAI"}
    assert at["P1"] is None and at["P2"] is None


async def test_shinki_demo_sakusei_chuu_wa_hitotsu(db):
    """マスタ保守の新規（取込も同じ _hozon）でも、同じ対象に作成中の版があれば登録しない（272）。削除すれば登録できる。"""
    x = next(b for b in await kousei.kousei_ichiran(db) if b["itm_cd"] == "FG-111X" and b["joutai_kbn"] == "APPROVED")
    v2 = await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", x["seihin_bop_id"])
    f = await hoshu.hoshu_fukusei(db, "M_SEIHIN_BOP", x["seihin_bop_id"])
    f["han"] = str(v2["han"] + 1)
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "admin", "M_SEIHIN_BOP", f)
    assert e.value.code == "HOSHU_HAN_SAKUSEI_CHUU_ARI" and e.value.detail["draft_id"] == v2["id"]
    # 取込でも同じ（新しい版の行は登録として止まる）
    meta = hoshu.hoshu_meta("M_SEIHIN_BOP")
    cols = [c for c in meta["columns"] if f.get(c["col"]) is not None]
    with pytest.raises(GyoumuError) as e:
        await hoshu.torikomi(db, "admin", "M_SEIHIN_BOP", [c["col"] for c in cols], [[str(f[c["col"]]) for c in cols]])
    assert e.value.code == "HOSHU_TORIKOMI_ERR" and "作成中の版" in e.value.detail["errors"][0]
    # 作成中の版そのものを直すのは今までどおり
    await hoshu.hoshu_hozon(db, "admin", "M_SEIHIN_BOP", {"tekiyou_kaishi_bi": "2026-11-20"}, v2["id"])
    await kousei.sakujo(db, "admin", "M_SEIHIN_BOP", v2["id"])
    r = await hoshu.hoshu_hozon(db, "admin", "M_SEIHIN_BOP", f)
    assert r["joutai_kbn"] == "DRAFT" and r["han"] == v2["han"] + 1


async def test_futai_no_sa_kouhan(db):
    """承認の確認の差：先頭 20 文字が同じ長い文字の列は、違い始める少し前から出す（A→A に見せない。273）。"""
    fg = next(b for b in await kousei.kousei_ichiran(db) if b["itm_cd"] == "FG-7310-A" and b["joutai_kbn"] == "APPROVED")
    hy = fg["shiyou_kasho"][0]["steps"][1]["sagyou_hyoujun"][0]
    t = (await db.query("SELECT sagyou_hyoujun_tejun_id AS id, tejun_no FROM M_SAGYOU_HYOUJUN_TEJUN WHERE sagyou_hyoujun_id = $1 "
                        "AND sakujo_flg = 0 ORDER BY tejun_no LIMIT 1", [hy["sagyou_hyoujun_id"]]))[0]
    head = "治具を取り付けてからクランプを確かめ、ボルトを"
    await update(db, "M_SAGYOU_HYOUJUN_TEJUN", t["id"], {"tejun_naiyou": head + "2本締める"}, "admin", "TEST")
    n = await hoshu.han_shinki(db, "admin", "M_SAGYOU_HYOUJUN", hy["sagyou_hyoujun_id"])
    t2 = (await db.query("SELECT sagyou_hyoujun_tejun_id AS id FROM M_SAGYOU_HYOUJUN_TEJUN WHERE sagyou_hyoujun_id = $1 "
                         "AND tejun_no = $2 AND sakujo_flg = 0", [n["id"], t["tejun_no"]]))[0]
    await hoshu.hoshu_hozon(db, "admin", "M_SAGYOU_HYOUJUN_TEJUN", {"tejun_naiyou": head + "4本締める"}, t2["id"])
    m = await kousei.shounin_mitooshi(db, "M_SAGYOU_HYOUJUN", n["id"])
    s = m["sa"][0]
    mae, ima = s.split(" ", 2)[2].split("→")
    assert mae != ima and "2本" in mae and "4本" in ima, s
    # 短い文字の列・先頭で違うものは今までどおり
    await hoshu.hoshu_hozon(db, "admin", "M_SAGYOU_HYOUJUN_TEJUN", {"tejun_naiyou": "あたらしい手順"}, t2["id"])
    m = await kousei.shounin_mitooshi(db, "M_SAGYOU_HYOUJUN", n["id"])
    assert m["sa"][0].endswith(f"{head[:20]}…→あたらしい手順"), m["sa"]


def _shell():
    from test_ui_screens import FakePage

    from genpin.ui import components as C
    from genpin.ui.app import Shell
    from genpin.ui.context import AppContext

    page = FakePage()
    page.route = "/kousei"
    ctx = AppContext(page)
    sh = Shell(page, ctx)
    renders, pushed, asked = [], [], []

    async def render(route=None):
        renders.append(route)
        sh.shown_route = route
        sh.leave_q = None
        ctx.leave_guard = None

    sh.render = render
    sh.shown_route = "/kousei?view=seihin&bop=2"

    def guard(proceed, on_cancel=None):
        asked.append((proceed, on_cancel))

    ctx.leave_guard = guard
    return SimpleNamespace(C=C, page=page, ctx=ctx, sh=sh, renders=renders, pushed=pushed, asked=asked, guard=guard)


async def test_hakai_kakunin_wo_kasanenai():
    """破棄の確認を出している間にブラウザの戻るをもう一度押しても、確認を重ねない。「破棄する」は最後に来たルート（今の URL）
    を開き、「入力に戻る」は元の URL を積み直す（271）。確認が押されずに閉じていたら、次の戻るでまた問い合わせる。"""
    x = _shell()
    orig = x.C.spawn
    try:
        def spawn(fn, *a):
            x.pushed.append((getattr(fn, "__name__", ""), a))
            if getattr(fn, "__name__", "") == "render":
                import asyncio
                asyncio.ensure_future(fn(*a))

        x.C.spawn = spawn
        await x.sh.on_route_change(SimpleNamespace(route="/kousei?view=ichiran"))   # 戻る
        await x.sh.on_route_change(SimpleNamespace(route="/zaiko"))                 # 確認の間にもう一度戻る
        assert len(x.asked) == 1 and x.renders == []
        x.asked[0][0]()                                                            # 破棄する
        import asyncio
        await asyncio.sleep(0)
        assert x.renders == ["/zaiko"]
        # 入力に戻る：元の URL を積み直す（2回戻っていても元の URL へ）
        x.ctx.leave_guard = x.guard
        x.sh.shown_route = "/kousei?view=seihin&bop=2"
        await x.sh.on_route_change(SimpleNamespace(route="/kousei?view=ichiran"))
        await x.sh.on_route_change(SimpleNamespace(route="/"))
        assert len(x.asked) == 2
        x.pushed.clear()
        x.asked[1][1]()
        assert x.pushed == [("push_route", ("/kousei?view=seihin&bop=2",))]
        await x.sh.on_route_change(SimpleNamespace(route="/kousei?view=seihin&bop=2"))   # 積み直した通知：作り直さない
        assert x.renders == ["/zaiko"] and x.sh.leave_q is None
        # 確認の間に進むで元の URL に戻った：入力に戻るでは積み直さない（URL はもう元のまま）
        await x.sh.on_route_change(SimpleNamespace(route="/kousei?view=ichiran"))
        await x.sh.on_route_change(SimpleNamespace(route="/kousei?view=seihin&bop=2"))
        x.pushed.clear()
        x.asked[2][1]()
        assert x.pushed == [] and len(x.asked) == 3
        # 確認がどちらも押されずに閉じた（ダイアログの束に開いているものが無い）：次の戻るでまた問い合わせる
        await x.sh.on_route_change(SimpleNamespace(route="/kousei?view=ichiran"))
        assert len(x.asked) == 4
        x.page._dialogs = SimpleNamespace(controls=[])
        await x.sh.on_route_change(SimpleNamespace(route="/zaiko"))
        assert len(x.asked) == 5
    finally:
        x.C.spawn = orig


async def test_leave_guard_wa_ikkai():
    """画面の中のリンク・左ナビから移る：確かめ済みの移動は push_route の通知で問い合わせ直さない（271）。"""
    x = _shell()
    orig = x.C.spawn
    try:
        x.C.spawn = lambda fn, *a: x.pushed.append((getattr(fn, "__name__", ""), a))
        x.ctx.navigate("/zaiko")
        assert len(x.asked) == 1
        x.asked[0][0]()                                                            # 破棄する
        assert x.pushed[-1] == ("push_route", ("/zaiko",))
        await x.sh.on_route_change(SimpleNamespace(route="/zaiko"))
        assert len(x.asked) == 1 and x.renders == ["/zaiko"]
        # 確かめ済みのルートと違う通知（その間の戻るなど）は今までどおり問い合わせる
        x.ctx.leave_guard = x.guard
        x.ctx.navigate("/genpinhyo-hakkou")
        x.asked[1][0]()
        await x.sh.on_route_change(SimpleNamespace(route="/juchu"))
        assert len(x.asked) == 3
    finally:
        x.C.spawn = orig
