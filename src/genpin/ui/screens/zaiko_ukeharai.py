"""在庫照会のタブ「受払」（受払表の数量・金額、行の明細、CSV、月次締め）。画面モジュールではない（zaiko_shoukai が使う）。

上＝絞り込み（法人・拠点・品目・期間。金額のときは期間の代わりに月）、表のツールバー（数量／金額の切替・CSV）、
金額のときは締めの帯（締めた月・試算・警告・「◯月を締める」）、中＝受払表（列は ukeharai.retsu_teigi() から作る。
左の2列＝品目・拠点と工程を固定し、数の列だけ横に送る。C.FrozenTable）、下＝選んだ行の明細（時系列。分割・統合の行も）。SAP Fiori風は一覧と明細の2列（C.fcl）。
金額・締め・CSV の金額は原価（GENKA）の権限がある利用者だけ（DESIGN_NOTES 118）。警告の「単価なし」からは受入単価の
訂正を開ける（GENKA の登録。ukeire_tanka_dialog は倉庫・移動・出荷・受入の画面も使う。DESIGN_NOTES 149〜）。
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import flet as ft

from genpin.db.base import to_local, utcnow
from genpin.services import genka, genka_keisan, ukeharai
from genpin.services.errors import GyoumuError
from genpin.services.kengen import kengen_ari

from .. import components as C
from .. import theme as T

KEY_W = (200, 170)    # 品目・拠点と工程の列の幅
NUM_W = 92            # 数の列の幅
TANKA_W = 120         # 平均単価の列の幅
SHELL_W = 300         # 画面の幅のうち表の外（左ナビ・余白）の見込み（右端の影を最初から出すかの見積もり）
KENGEN_SHOUKAI = [("GENKA", "READ")]    # 金額を見る
KENGEN_SHIME = [("GENKA", "WRITE")]     # 月次締め・受入単価の訂正


def genka_kengen(ctx, hitsuyou=None) -> bool:
    """原価の権限があるか（権限で画面を出し分ける設定に関わらず、利用者の権限で決める。DESIGN_NOTES 118）。"""
    return kengen_ari((ctx.user or {}).get("kengen"), hitsuyou or KENGEN_SHOUKAI)


def tanka_text(v) -> str:
    """単価の欄の値（桁区切りなし。無ければ空）。"""
    return C.fmt_qty(v, blank="").replace(",", "") if v is not None else ""


def ukeire_tanka_dialog(ctx, joho: dict, on_done=None) -> ft.AlertDialog | None:
    """受入単価の訂正のダイアログ（倉庫の最近の受入・受払表の警告・移動・出荷・受入の受入済みの行が使う。DESIGN_NOTES 99・119・149）。

    joho＝{'ukeire_no','genpinhyo_no','itm_cd','sub1','suuryou','tani','ukeire_tanka'[,'tsuuka_cd','shime_nengetsu']}
    （genka.ukeire_joho の戻り値か、一覧の行）。原価の登録（GENKA WRITE）が無ければ開かず None。shime_nengetsu が
    分かっていれば TANKA_SHIME_ZUMI を最初から赤で出して「単価を直す」を押せなくする（分からなければ押したときに赤）。
    直したら閉じて on_done(結果) を呼ぶ（呼び出し側が一覧・表を読み直す）。空で登録すると未入力に戻す。"""
    if not joho or not genka_kengen(ctx, KENGEN_SHIME):
        return None
    no = joho["ukeire_no"]
    v = {"tanka": tanka_text(joho.get("ukeire_tanka"))}
    shime = joho.get("shime_nengetsu")
    err = ft.Container(C.error_to_panel(GyoumuError("TANKA_SHIME_ZUMI", ukeire_no=no, nengetsu=shime)) if shime else None,
                       key="tanka_err")
    field = C.text_input(v["tanka"], hint="単価（空で未入力）", width=200, keyboard=ft.KeyboardType.NUMBER,
                         key="tanka_shuusei", on_change=lambda x: v.__setitem__("tanka", x))
    hin = f"{joho.get('itm_cd') or ''} {joho.get('sub1') or ''}".strip()

    async def ok():
        async def on_err(ge):
            err.content = C.error_to_panel(ge)
            try:
                err.update()
            except Exception:  # noqa: BLE001
                pass
            ctx.log("tanka-shuusei-error", ge.code)

        res = await C.run_guarded(ctx, lambda: genka.ukeire_tanka_shuusei(
            ctx.db, ctx.user["user_cd"], no, v["tanka"].strip() or None), on_error=on_err)
        if res:
            C.close_dialog(ctx)
            ctx.log("tanka-shuusei", {"ukeire_no": no, "tanka": str(res["ukeire_tanka"])})
            ctx.notify(f"受入 {no} の単価を {C.fmt_qty(res['ukeire_tanka'], blank='未入力')} にしました")
            if on_done:
                await C.call(on_done, res)

    tani = f"{joho.get('tsuuka_cd') or ''}/{joho.get('tani') or ''}" if joho.get("tsuuka_cd") else f"/{joho.get('tani') or ''}"
    content = ft.Column([
        C.txt(f"{no}　{joho.get('genpinhyo_no') or ''}　{hin}　{C.fmt_qty(joho.get('suuryou'))} {joho.get('tani') or ''}",
              T.FS_BODY),
        ft.Row([field, C.txt(tani, T.FS_BODY, color=T.SUB)], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        err], spacing=12, tight=True)
    dlg = ft.AlertDialog(
        modal=True, title=C.txt("受入単価の訂正", T.FS_H2, bold=True), content=ft.Container(content, width=560),
        actions=[C.outline_button("やめる", lambda: C.close_dialog(ctx), width=140, key="dlg_cancel"),
                 C.primary_button("単価を直す", ok, width=200, height=T.BTN_H, key="dlg_ok", disabled=bool(shime))],
        actions_alignment=ft.MainAxisAlignment.END, shape=ft.RoundedRectangleBorder(radius=T.RADIUS_CARD),
        bgcolor=T.SURFACE)
    ctx.page.show_dialog(dlg)
    return dlg


async def open_ukeire_tanka(ctx, ukeire_no: str, on_done=None) -> ft.AlertDialog | None:
    """受入番号から訂正のダイアログを開く（genka.ukeire_joho で今の単価と締めの状態を読んでから）。"""
    if not genka_kengen(ctx, KENGEN_SHIME):
        return None
    joho = await C.run_guarded(ctx, lambda: genka.ukeire_joho(ctx.db, ukeire_no))
    return ukeire_tanka_dialog(ctx, joho, on_done) if joho else None


def _zero(v) -> bool:
    return v is None or Decimal(str(v)) == 0


def _num(v, *, blank_zero: bool = True) -> str:
    if blank_zero and _zero(v):
        return ""
    return C.fmt_qty(v, blank="")


def _tsuki_mei(nengetsu: str | None) -> str:
    if not nengetsu:
        return ""
    y, m = nengetsu.split("-")
    return f"{int(m)}月"


def _tsuki_list(kyou: str, n: int = 12) -> list[str]:
    """今月から n か月さかのぼった月（新しい順）。"""
    y, m = int(kyou[:4]), int(kyou[5:7])
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out


def _hin(r: dict) -> str:
    return f"{r.get('itm_cd') or ''} {r.get('sub1') or ''}".strip()


def _koutei(r: dict) -> str:
    if not r.get("koutei_cd"):
        return "工程なし"
    return f"{r.get('koutei_group_mei') or r.get('koutei_group_cd')}／{r.get('koutei_mei') or r.get('koutei_cd')}"


class Ukeharai:
    def __init__(self, z, params: dict):
        self.z = z
        self.ctx = z.ctx
        self.db = z.db
        self.kyou = self._kyou()
        self.mode = "kingaku" if params.get("uh") == "kingaku" and self.kingaku_ok else "suuryou"
        self.kaishi = params.get("kaishi") or self.kyou[:8] + "01"
        self.shuuryou = params.get("shuuryou") or self.kyou
        self.nengetsu = params.get("nengetsu") or self.kyou[:7]
        self.hyou: dict | None = None
        self.sel: int | None = None
        self.meisai: dict | None = None
        self.joutai: list[dict] = []
        self.err = None          # 読み込みの業務エラー（期間の誤りなど）
        self.shime_err = None    # 締めの業務エラー（赤）
        self.shime_last: dict | None = None
        self.frozen: C.FrozenTable | None = None   # 最後に組んだ受払表（固定の列と横に送る列）

    # ---- 権限・前提 ----
    @property
    def kingaku_ok(self) -> bool:
        return genka_kengen(self.ctx)

    @property
    def shime_ok(self) -> bool:
        return genka_kengen(self.ctx, KENGEN_SHIME)

    @property
    def kingaku(self) -> bool:
        return self.mode == "kingaku" and self.kingaku_ok

    def _kyou(self) -> str:
        """利用者の拠点のタイムゾーンでの今日（拠点が無ければ日本）。"""
        tz = next((k.get("timezone") for k in getattr(self.z, "kyotens", []) or []
                   if k["kyoten_cd"] == (self.ctx.user or {}).get("kyoten_cd")), None)
        return to_local(utcnow(), tz or "Asia/Tokyo").date().isoformat()

    @property
    def shime_houjin(self) -> str | None:
        """締める法人：絞り込みの法人、無ければ利用者の法人。"""
        return self.z.f.get("houjin") or (self.ctx.user or {}).get("houjin_cd")

    def shime_of(self, houjin_cd: str | None) -> dict | None:
        return next((j for j in self.joutai if j["houjin_cd"] == houjin_cd), None)

    @property
    def rows(self) -> list[dict]:
        return (self.hyou or {}).get("rows") or []

    def kikan(self) -> tuple[str, str]:
        if self.kingaku:
            return genka_keisan.tsuki_kikan(self.nengetsu)
        return self.kaishi, self.shuuryou

    def jouken(self) -> dict:
        f = self.z.f
        a, b = self.kikan()
        return {"houjin_cd": f.get("houjin"), "kyoten_cd": f.get("kyoten"), "itm_cd": f.get("itm"), "kaishi": a,
                "shuuryou": b, "kingaku": self.kingaku}

    # ---- データ ----
    async def load(self):
        self.sel = None
        self.meisai = None
        self.err = None
        if self.kingaku:
            self.joutai = await genka_keisan.shime_joutai(self.db)

        async def on_err(ge):
            self.err = ge

        self.hyou = await C.run_guarded(self.ctx, lambda: ukeharai.ukeharai_hyou(self.db, **self.jouken()),
                                        on_error=on_err)
        self.ctx.log("ukeharai", {"mode": self.mode, "kikan": self.kikan(), "rows": len(self.rows),
                                  "shisan": (self.hyou or {}).get("shisan"),
                                  "keikoku": len((self.hyou or {}).get("keikoku") or [])})

    async def reload(self):
        await self.load()
        self.z.draw()

    async def set_mode(self, mode: str):
        if mode == "kingaku" and not self.kingaku_ok:
            return
        self.mode = mode
        self.shime_err = None
        await self.reload()

    async def open_row(self, i):
        self.sel = i
        r = self.rows[i]
        a, b = self.kikan()

        async def on_err(ge):
            self.err = ge

        self.meisai = await C.run_guarded(self.ctx, lambda: ukeharai.ukeharai_meisai(
            self.db, **r["key"], kaishi=a, shuuryou=b, kingaku=self.kingaku), on_error=on_err)
        if self.meisai is not None:
            self.ctx.log("ukeharai-meisai", {"row": _hin(r), "koutei": r["koutei_cd"], "n": len(self.meisai["meisai"])})
        self.z.draw()

    async def close_meisai(self):
        self.sel = None
        self.meisai = None
        self.z.draw()

    # ---- 期間・月 ----
    def kikan_label(self, short: bool = False) -> str:
        """期間の表示。short は絞り込みの欄（今年なら年と0を省く。同じ月は「11/1〜29」、月をまたぐと「11/25〜12/5」。
        960px の幅で切れないように短くする）。"""
        if self.kingaku:
            return self.nengetsu
        a, b = self.kaishi, self.shuuryou
        if short and a[:4] == b[:4] == self.kyou[:4] and len(a) == len(b) == 10:
            try:
                (am, ad), (bm, bd) = (int(a[5:7]), int(a[8:])), (int(b[5:7]), int(b[8:]))
            except ValueError:
                return f"{a} 〜 {b}"
            return f"{am}/{ad}〜{bd}" if am == bm else f"{am}/{ad}〜{bm}/{bd}"
        return f"{a} 〜 {b}"

    def pick_kikan(self):
        if self.kingaku:
            hj = self.shime_of(self.shime_houjin)
            zumi = {s["nengetsu"] for s in (hj or {}).get("shime") or []}
            items = [{"value": m, "label": m, "sub": "締め済み" if m in zumi else "試算"} for m in _tsuki_list(self.kyou)]

            async def chosen(v):
                if v:
                    self.nengetsu = v
                    await self.reload()

            C.choice_dialog(self.ctx, "月", items, chosen)
            return
        self.kikan_dialog()

    def kikan_dialog(self):
        """数量の期間（開始日〜終了日）。よく使う期間の候補と、日付の入力欄。"""
        v = {"a": self.kaishi, "b": self.shuuryou}
        kyou = date.fromisoformat(self.kyou)
        first = kyou.replace(day=1)
        prev_end = first - timedelta(days=1)
        presets = [("今月", first, kyou), ("先月", prev_end.replace(day=1), prev_end),
                   ("直近7日", kyou - timedelta(days=6), kyou)]
        fa = C.text_input(v["a"], hint="開始日 YYYY-MM-DD", width=200, key="uh_kaishi",
                          on_change=lambda s: v.__setitem__("a", s.strip()))
        fb = C.text_input(v["b"], hint="終了日 YYYY-MM-DD", width=200, key="uh_shuuryou",
                          on_change=lambda s: v.__setitem__("b", s.strip()))

        async def apply(a: str, b: str):
            C.close_dialog(self.ctx)
            self.kaishi, self.shuuryou = a, b
            await self.reload()

        content = ft.Column([
            ft.Row([C.button(n, (lambda a=a, b=b: apply(a.isoformat(), b.isoformat())), height=44, size=T.FS_SUB,
                             width=110, key=f"uh_preset_{i}") for i, (n, a, b) in enumerate(presets)], spacing=T.GAP),
            ft.Row([fa, C.txt("〜", T.FS_BODY), fb], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ], spacing=14, tight=True)
        dlg = ft.AlertDialog(
            modal=True, title=C.txt("期間", T.FS_H2, bold=True), content=ft.Container(content, width=480),
            actions=[C.outline_button("やめる", lambda: C.close_dialog(self.ctx), width=140, key="dlg_cancel"),
                     C.primary_button("この期間で出す", lambda: apply(v["a"], v["b"]), width=200, height=T.BTN_H,
                                      key="dlg_ok")],
            actions_alignment=ft.MainAxisAlignment.END, shape=ft.RoundedRectangleBorder(radius=T.RADIUS_CARD),
            bgcolor=T.SURFACE)
        self.ctx.page.show_dialog(dlg)

    # ---- CSV ----
    async def csv_data(self, shurui: str) -> tuple[str, bytes]:
        """CSV のファイル名と中身（金額は権限があるときだけ。jouken の kingaku が権限で決まる）。"""
        j = self.jouken()
        text = await ukeharai.ukeharai_csv(self.db, shurui=shurui, **j)
        kind = "shuukei" if shurui == "SHUUKEI" else "meisai"
        name = (f"ukeharai_{kind}_{self.nengetsu}_kingaku.csv" if j["kingaku"]
                else f"ukeharai_{kind}_{j['kaishi']}_{j['shuuryou']}.csv")
        return name, text.encode("utf-8")

    async def save_csv(self, shurui: str):
        res = await C.run_guarded(self.ctx, lambda: self.csv_data(shurui))
        if not res:
            return
        name, data = res
        page = self.ctx.page
        try:
            picker = next((s for s in page.services if isinstance(s, ft.FilePicker)), None)
            if picker is None:
                picker = ft.FilePicker()
                page.services.append(picker)
                page.update()
            await picker.save_file(file_name=name, src_bytes=data)
            self.ctx.log("ukeharai-csv", name, len(data))
            self.ctx.notify(f"{name} を保存しました")
        except Exception as ex:  # noqa: BLE001
            self.ctx.log("ukeharai-csv-error", repr(ex))
            self.ctx.notify(f"保存できませんでした：{ex}", "error")

    # ---- 月次締め ----
    def confirm_shime(self):
        j = self.shime_of(self.shime_houjin)
        if not (self.shime_ok and j and j["tsugi_kanou"]):
            return
        C.confirm_dialog(self.ctx, "月次締め",
                         f"法人{j['houjin_cd']}（{j['houjin_mei']}）の {j['tsugi_nengetsu']} を締めます。"
                         "締めた月は戻せません。",
                         lambda: self.shime(j["houjin_cd"], j["tsugi_nengetsu"]), ok_text="締める")

    async def shime(self, houjin_cd: str, nengetsu: str):
        async def on_err(ge):
            self.shime_err = ge
            self.ctx.log("shime-error", ge.code)
            self.z.draw()

        r = await C.run_guarded(self.ctx, lambda: genka_keisan.getsuji_shime(
            self.db, self.ctx.user["user_cd"], houjin_cd, nengetsu), on_error=on_err)
        if r:
            self.shime_err = None
            self.shime_last = r
            self.ctx.log("shime", {"houjin": houjin_cd, "nengetsu": nengetsu, "gyou": r["gyou_suu"]})
            self.ctx.notify(f"法人{houjin_cd} の {nengetsu} を締めました（{r['gyou_suu']}行）")
            self.nengetsu = nengetsu
            await self.reload()

    # ================================================================ 描画（共通の部品）
    def filter_field(self) -> dict:
        return {"key": "kikan", "label": "月" if self.kingaku else "期間", "value": self.kikan_label(short=True), "active": True,
                "on_click": self.pick_kikan}

    def mode_toggle(self) -> list[ft.Control]:
        if not self.kingaku_ok:
            return []
        h = T.BTN_H - 8
        return [C.button("数量", lambda: self.set_mode("suuryou"), selected=self.mode == "suuryou", width=88, height=h,
                         size=T.FS_SUB, key="uh_mode_suuryou"),
                C.button("金額", lambda: self.set_mode("kingaku"), selected=self.mode == "kingaku", width=88, height=h,
                         size=T.FS_SUB, key="uh_mode_kingaku")]

    def csv_buttons(self) -> list[ft.Control]:
        h = T.BTN_H - 8
        return [C.button("CSV 集計", lambda: self.save_csv("SHUUKEI"), kind="text", icon=ft.Icons.DOWNLOAD,
                         height=h, size=T.FS_SUB, disabled=self.hyou is None, key="uh_csv_shuukei"),
                C.button("CSV 明細", lambda: self.save_csv("MEISAI"), kind="text", icon=ft.Icons.DOWNLOAD,
                         height=h, size=T.FS_SUB, disabled=self.hyou is None, key="uh_csv_meisai")]

    def tags(self) -> list[ft.Control]:
        """金額のときの状態の札：試算／締め済み、通貨、数量の数え方（取引の月）。"""
        if not self.kingaku or not self.hyou:
            return []
        out: list[ft.Control] = []
        houjins = sorted({r["houjin_cd"] for r in self.rows}) or ([self.shime_houjin] if self.shime_houjin else [])
        for hj in houjins:
            j = self.shime_of(hj)
            zumi = next((s for s in (j or {}).get("shime") or [] if s["nengetsu"] == self.nengetsu), None)
            if zumi:
                out.append(C.badge(f"法人{hj} 締め済み {C.fmt_dt(zumi['shime_nichiji'], fmt='%m/%d')}", "ok"))
            else:
                out.append(C.badge(f"法人{hj} 試算", "primary"))
        cur = sorted({r["tsuuka_cd"] for r in self.rows if r.get("tsuuka_cd")})
        if cur:
            out.append(C.badge("・".join(cur), "neutral"))
        out.append(C.txt("上：金額　下：数量（取引の月）", T.FS_SMALL, color=T.SUB, key="uh_hanrei"))
        return out

    def keikoku_panel(self) -> ft.Control | None:
        """試算の警告（橙）。受入の単価なし（ukeire_no を持つ警告）は、原価の登録があれば「単価を入れる」で訂正を開く。"""
        ks = (self.hyou or {}).get("keikoku") or []
        if not (self.kingaku and ks):
            return None
        tanka_ok = self.shime_ok

        def tanka_btn(k: dict, i: int, close: bool = False) -> list[ft.Control]:
            if not (tanka_ok and k.get("ukeire_no") and k.get("code") == "GENKA_TANKA_NASHI"):
                return []

            async def go(no=k["ukeire_no"]):
                if close:
                    C.close_dialog(self.ctx)
                await self.open_tanka(no)

            return [C.button("単価を入れる", go, height=44, width=150, size=T.FS_SUB, key=f"uh_tanka_{i}")]

        def show():
            C.info_dialog(self.ctx, f"試算の警告（{len(ks)}件）",
                          ft.Column([ft.Row([ft.Container(C.status_line(k["message"], "warn", size=T.FS_SUB), expand=True)]
                                            + tanka_btn(k, i, close=True), spacing=8,
                                            vertical_alignment=ft.CrossAxisAlignment.CENTER)
                                     for i, k in enumerate(ks)], spacing=8, tight=True), width=760)

        return C.message_panel(ks[0]["message"], "WARN", title=f"試算の警告 {len(ks)}件",
                               actions=tanka_btn(ks[0], 0)
                               + [C.button("一覧", show, height=44, width=100, size=T.FS_SUB, key="uh_keikoku")])

    async def open_tanka(self, ukeire_no: str):
        """警告の受入の単価の訂正を開く。直したら受払表（今の月）を開き直す。"""
        self.ctx.log("ukeharai-tanka", ukeire_no)
        return await open_ukeire_tanka(self.ctx, ukeire_no, on_done=lambda _res: self.reload())

    def shime_parts(self) -> tuple[list[ft.Control], ft.Control | None]:
        """締めの帯：(左に置く状態の表示, 「◯月を締める」ボタン)。権限が無ければ ([], None)。"""
        if not (self.kingaku and self.shime_ok):
            return [], None
        j = self.shime_of(self.shime_houjin)
        if not j:
            return [], None
        lead: list[ft.Control] = [C.txt(f"法人{j['houjin_cd']}　締め済み：{j['saigo_nengetsu'] or 'なし'}", T.FS_SUB,
                                        bold=True, key="uh_shime_zumi")]
        if j["tsugi_nengetsu"] and not j["tsugi_kanou"] and j.get("tsugi_fuka_riyuu"):
            lead.append(C.txt(j["tsugi_fuka_riyuu"], T.FS_SMALL, color=T.SUB, max_lines=3,
                              key="uh_shime_riyuu"))
        if not j["tsugi_nengetsu"]:
            return lead, None
        btn = C.button(f"{_tsuki_mei(j['tsugi_nengetsu'])}を締める", self.confirm_shime, kind="primary",
                       disabled=not j["tsugi_kanou"], width=200, height=T.BTN_H, sub=j["tsugi_nengetsu"],
                       icon=ft.Icons.LOCK_OUTLINE, key="uh_shime")
        return lead, btn

    # ---- 表 ----
    def retsu(self) -> list[dict]:
        if not self.hyou:
            return ukeharai.retsu_teigi(kingaku=self.kingaku)
        return self.hyou["kingaku_retsu"] if self.kingaku else self.hyou["retsu"]

    def num_cell(self, r: dict, cd: str) -> ft.Control:
        zan = cd in ("KISHU", "KIMATSU")
        q = r["suuryou"].get(cd)
        if not self.kingaku:
            return C.txt(_num(q, blank_zero=not zan), T.FS_SUB, bold=zan, no_wrap=True)
        a = r["kingaku"].get(cd)
        lines = [C.txt(_num(a, blank_zero=not zan), T.FS_SUB, bold=zan, no_wrap=True)]
        if cd != "KAKOUHI" and not (_zero(q) and not zan):
            lines.append(C.txt(_num(q, blank_zero=False), T.FS_SMALL - 1, color=T.SUB, no_wrap=True))
        return ft.Column(lines, spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.END)

    def hin_cell(self, r: dict) -> ft.Control:
        return ft.Column([C.txt(_hin(r), T.FS_SUB, bold=True, max_lines=1),
                          C.txt(f"{r.get('hinmoku_mei') or ''}　{r.get('tani') or ''}", T.FS_SMALL, color=T.SUB,
                                max_lines=1)], spacing=0, tight=True)

    def basho_cell(self, r: dict) -> ft.Control:
        return ft.Column([C.txt(f"{r['kyoten_cd']} {r.get('kyoten_mei') or ''}", T.FS_SUB, max_lines=1),
                          C.txt(_koutei(r), T.FS_SMALL, color=T.SUB if r.get("koutei_cd") else T.FAINT, max_lines=1)],
                         spacing=0, tight=True)

    def table(self) -> ft.Control:
        """受払表。左の2列（品目・拠点と工程）を固定し、数の列だけを横に送る（C.FrozenTable。縦の送りは両側で1つ）。"""
        if self.err and self.hyou is None:
            return C.error_to_panel(self.err)
        retsu = self.retsu()
        fixed = [("品目", KEY_W[0]), ("拠点・工程", KEY_W[1])]
        cols = [(x["mei"], NUM_W, "right") for x in retsu]
        if self.kingaku:
            cols.append(("平均単価", TANKA_W, "right"))
        avail = max(0, (getattr(self.ctx.page, "width", None) or 1280) - SHELL_W - sum(w for _, w in fixed))
        t = C.FrozenTable(fixed, cols, self.open_row, key="uh", avail_w=avail)
        rows = []
        for r in self.rows:
            cells: list = [self.hin_cell(r), self.basho_cell(r)] + [self.num_cell(r, x["cd"]) for x in retsu]
            if self.kingaku:
                cells.append(self.tanka_cell(r))
            rows.append(cells)
        t.set_rows(rows, list(range(len(rows))), self.sel, empty_text="この条件の受払はありません")
        self.frozen = t
        return t.control

    def tanka_cell(self, r: dict) -> ft.Control:
        """平均単価（上）と通貨・警告（下）。行の高さをそろえるため2行に収める。"""
        p = r.get("heikin_tanka")
        below: list[ft.Control] = [C.txt(r.get("tsuuka_cd") or "", T.FS_SMALL - 1, color=T.SUB, no_wrap=True)]
        if r.get("keikoku"):
            below.append(C.txt("警告", T.FS_SMALL - 1, color=T.ORANGE, bold=True, no_wrap=True))
        return ft.Column([C.txt(C.fmt_qty(p, blank="—") if p is not None else "—", T.FS_SUB, no_wrap=True),
                          ft.Row(below, spacing=6, tight=True)],
                         spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.END)

    def compact_table(self) -> ft.Control:
        """明細を開いているときの左の列（SAP Fiori風）：品目・拠点と工程・期末残だけ。"""
        t = C.SelTable([("品目・拠点・工程", 3), ("期末残", 120, "right")], self.open_row, key="uh")
        rows = [[ft.Column([C.txt(_hin(r), T.FS_SUB, bold=True, max_lines=1),
                            C.txt(f"{r['kyoten_cd']}　{_koutei(r)}", T.FS_SMALL, color=T.SUB, max_lines=1)],
                           spacing=0, tight=True), self.num_cell(r, "KIMATSU")] for r in self.rows]
        t.set_rows(rows, list(range(len(rows))), self.sel)
        return t.control

    # ---- 明細 ----
    def meisai_title(self) -> str:
        if self.sel is None or self.sel >= len(self.rows):
            return ""
        r = self.rows[self.sel]
        return f"{_hin(r)} {r.get('hinmoku_mei') or ''}　{r['kyoten_cd']}　{_koutei(r)}　（{self.kikan_label()}）"

    def meisai_attrs(self) -> list[tuple[str, str]]:
        m = self.meisai or {}
        r = self.rows[self.sel] if self.sel is not None and self.sel < len(self.rows) else {}
        tani = r.get("tani") or ""
        out = [("期首残", f"{C.fmt_qty(m.get('kishu_zan'), blank='0')} {tani}"),
               ("期末残", f"{C.fmt_qty(m.get('kimatsu_zan'), blank='0')} {tani}")]
        if not _zero(m.get("yusouchuu")):
            out.append(("輸送中", f"{C.fmt_qty(m.get('yusouchuu'))} {tani}"))
        if self.kingaku:
            cur = m.get("tsuuka_cd") or ""
            out += [("期首金額", f"{C.fmt_qty(m.get('kishu_kingaku'), blank='0')} {cur}"),
                    ("期末金額", f"{C.fmt_qty(m.get('kimatsu_kingaku'), blank='0')} {cur}"),
                    ("平均単価", f"{C.fmt_qty(m.get('heikin_tanka'))} {cur}" if m.get("heikin_tanka") is not None else "—")]
            if m.get("shisan"):
                out.append(("", C.badge("試算", "primary")))
        return out

    def meisai_table(self, compact: bool = False) -> ft.Control:
        m = (self.meisai or {}).get("meisai") or []
        cols = [("日時", 116), ("区分", 112), ("発生元", 3), ("現品票番号", 160), ("増減", 104, "right"),
                ("残高", 104, "right")]
        if compact:
            cols = [("日時・区分", 3), ("発生元・現品票", 4), ("増減", 104, "right"), ("残高", 104, "right")]
        t = C.SelTable(cols, None, key="uhm")
        rows = []
        for x in m:
            kubun: list[ft.Control] = [C.txt(x["retsu_mei"], T.FS_SUB, bold=True, no_wrap=True,
                                             color=T.FAINT if x["bunkatsu_tougou"] else None)]
            if x["bunkatsu_tougou"]:
                kubun.append(C.txt("分割・統合", T.FS_SMALL - 1, color=T.SUB))
            if x["torikeshi"]:   # 打ち消し（分割・統合の取消も。DESIGN_NOTES 222）
                kubun.append(C.txt("取消", T.FS_SMALL - 1, color=T.ORANGE, bold=True))
            moto = ft.Column([C.txt(x["hasseimoto_mei"] + (f"　{x['aite_kyoten_cd']}" if x.get("aite_kyoten_cd") else ""),
                                    T.FS_SUB, max_lines=1),
                              C.txt(x["hasseimoto_no"] or "", T.FS_SMALL, color=T.SUB, max_lines=1)], spacing=0, tight=True)
            if self.kingaku:
                zg = ft.Column([C.txt(C.fmt_qty(x.get("kingaku"), blank=""), T.FS_SUB, no_wrap=True)]
                               + ([] if x.get("kingaku_nomi") else
                                  [C.txt(C.fmt_qty(x["zougen"]), T.FS_SMALL - 1, color=T.SUB, no_wrap=True)]),
                               spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.END)
                zan = ft.Column([C.txt(C.fmt_qty(x.get("kingaku_zandaka"), blank=""), T.FS_SUB, bold=True, no_wrap=True),
                                 C.txt(C.fmt_qty(x["zandaka"]), T.FS_SMALL - 1, color=T.SUB, no_wrap=True)],
                                spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.END)
            else:
                zg = C.txt(C.fmt_qty(x["zougen"]), T.FS_SUB, no_wrap=True,
                           color=T.FAINT if x["bunkatsu_tougou"] else None)
                zan = C.txt(C.fmt_qty(x["zandaka"]), T.FS_SUB, bold=True, no_wrap=True)
            nichiji = C.txt(x["nichiji"][5:], T.FS_SUB, no_wrap=True)
            no = C.txt(x["genpinhyo_no"] or "", T.FS_SUB, no_wrap=True)
            if compact:
                rows.append([ft.Column([nichiji, ft.Row(kubun, spacing=6, tight=True)], spacing=0, tight=True),
                             ft.Column([moto, no], spacing=0, tight=True), zg, zan])
            else:
                rows.append([nichiji, ft.Column(kubun, spacing=0, tight=True), moto, no, zg, zan])
        t.set_rows(rows, empty_text="この期間の受払はありません")
        return t.control

    # ================================================================ 標準・SmartHR風・SmartCraft風
    def toolbar(self) -> ft.Control:
        title = C.txt(f"受払表（{len(self.rows)}）", T.FS_BODY + 1, bold=True, no_wrap=True)
        left = ft.Row([title] + self.tags(), spacing=10, wrap=True, run_spacing=4, expand=True,
                      vertical_alignment=ft.CrossAxisAlignment.CENTER)
        parts: list[ft.Control] = [ft.Row([left] + self.mode_toggle() + self.csv_buttons(), spacing=8,
                                          vertical_alignment=ft.CrossAxisAlignment.CENTER)]
        lead, btn = self.shime_parts()
        if lead or btn:
            parts.append(ft.Container(
                ft.Row([ft.Column(lead, spacing=2, expand=True)] + ([btn] if btn else []), spacing=12,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding.symmetric(horizontal=12, vertical=6), bgcolor=T.PANEL_BG, border_radius=T.RADIUS))
        if self.shime_err:
            parts.append(C.error_to_panel(self.shime_err))
        if self.err and self.hyou is not None:
            parts.append(C.error_to_panel(self.err))
        k = self.keikoku_panel()
        if k:
            parts.append(k)
        return ft.Column(parts, spacing=6, tight=True)

    def detail(self) -> ft.Control:
        if self.meisai is None:
            return ft.Container(C.next_step("行を押すと、その行の受払の明細が出ます"), border=T.border_top(),
                                padding=ft.Padding.only(top=10, bottom=4))
        attrs = [ft.Row([C.txt(l, T.FS_SMALL, color=T.SUB), v if isinstance(v, ft.Control) else C.txt(v, T.FS_SUB, bold=True)],
                        spacing=6, tight=True) for l, v in self.meisai_attrs()]
        head = ft.Row([C.txt("受払明細", T.FS_H2 - 2, bold=True), C.txt(self.meisai_title(), T.FS_SUB, color=T.SUB,
                                                                    max_lines=1, expand=True),
                       C.button("閉じる", self.close_meisai, kind="text", icon=ft.Icons.CLOSE, height=40,
                                size=T.FS_SUB, key="uh_close")],
                      spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Container(ft.Column([head, ft.Row(attrs, spacing=20, wrap=True, run_spacing=4),
                                       ft.Container(self.meisai_table(), expand=True)], spacing=6, expand=True),
                            expand=3, border=T.border_top(), padding=ft.Padding.only(top=8))

    def body(self, filter_bar: ft.Control, tabs: ft.Control) -> ft.Control:
        return ft.Column([filter_bar, tabs, self.toolbar(),
                          ft.Container(self.table(), expand=3, padding=ft.Padding.only(top=4)),
                          self.detail()], spacing=8, expand=True)

    # ================================================================ SAP Fiori風
    def draw_fiori(self, head: ft.Control) -> ft.Control:
        """左の列＝表のツールバー（題・件数・切替・CSV）＋締めの状態＋受払表、フッターに「◯月を締める」。
        右の列＝選んだ行の明細（Object page）。狭い画面では明細を全幅で出す。"""
        has_mid = self.meisai is not None
        if has_mid and not C.fcl_wide(self.z.ctx):
            return C.fiori_page(C.fcl(self.meisai_page(full=True)), tabs=head, own_surface=True)
        # 明細を開いた狭い左の列では、題を切らないよう CSV を外す（明細を閉じれば出る）
        body: list[ft.Control] = [C.list_toolbar("受払表", len(self.rows),
                                                 actions=self.mode_toggle() + ([] if has_mid else self.csv_buttons()))]
        tags = self.tags()
        if tags:
            body.append(ft.Row(tags, spacing=8, wrap=True, run_spacing=4,
                               vertical_alignment=ft.CrossAxisAlignment.CENTER))
        if self.shime_err:
            body.append(C.error_to_panel(self.shime_err))
        if self.err and self.hyou is not None:
            body.append(C.error_to_panel(self.err))
        k = self.keikoku_panel()
        if k:
            body.append(k)
        body.append(ft.Container(self.compact_table() if has_mid else self.table(), expand=True))
        if not has_mid:
            body.append(C.next_step("行を押すと、その行の受払の明細が出ます"))
        lead, btn = self.shime_parts()
        footer = None
        if lead or btn:   # 明細を開いた狭い列では、状態の文とボタンを縦に積む（文を細く折り返さない）
            footer = C.footer_bar([btn] if btn else [], lead=[ft.Column(lead, spacing=2, expand=not has_mid)],
                                  layout="stack" if has_mid else "row")
        begin = C.column_page(ft.Column(body, spacing=8, expand=True), footer=footer, scroll=False)
        return C.fiori_page(C.fcl(begin, self.meisai_page(full=False) if has_mid else None, ratio=(4, 6)),
                            tabs=head, own_surface=True)

    def meisai_page(self, full: bool) -> ft.Control:
        header = C.object_header(
            "受払明細", sub=self.meisai_title(), attrs=self.meisai_attrs(),
            actions=[C.button("一覧へ戻る" if full else "閉じる", self.close_meisai, kind="text",
                              icon=ft.Icons.ARROW_BACK if full else ft.Icons.CLOSE, key="uh_close")])
        return C.column_page(ft.Container(self.meisai_table(compact=not full), expand=True), header=header, scroll=False)
