"""工程実績入力（現場端末：着手・完了）。工程実績入力画面 第3版（03章の10場面）を実際に動く画面にしたもの。

場面（self.scene）
- "list"    作業リスト：スキャン欄、タブ「着手できる／作業中／次の製品待ち」、表（行を押しても開く）
- "work"    作業画面：左＝対象の情報と数量の進捗、中央＝スキャン欄と部材の行（実績／必要）、右＝常設ボタン
            （開始→完了入力、中断、不良、保留、作業標準、その他）。開始待ち→装置スキャン→開始、部材の照合、
            着手できないときのメッセージ、作業者の追加、中断・再開、作業中の不良、保留
- "kanryou" 完了入力：左＝入力項目（良品・不良 または ランク・不良）、中央＝テンキーか不良理由の −／＋、右＝進捗と「完了を登録」
- "result"  登録結果と行き先：新しい現品票ごとの行き先、移動が必要の表示、候補が複数なら選択
            製品BOP の工程がすべて終わったロットは、次に作る製品（次の製品BOP）を選ぶ（選ぶまで在庫。DESIGN_NOTES 93）。
            候補ごとに充てる製造指示を選べる（既定は優先度→納期で残りが足りる先頭。「指示なし」にもできる。パラメータ
            shiji で開くとその指示を選んでおく。DESIGN_NOTES 188）

作業リストでは、在庫切れのかんばんの対象品目を作るロットを急ぎと同じ順位にし、「在庫切れ」の小札を付ける（DESIGN_NOTES 194）。

スキャン欄に読んだ値の振り分け：現品票番号の形（英数字-10桁）ならロットか部材（作業中は kj.scan_hantei で部材・一緒に加工・
別のロットに分け、別のロットは開くかを聞く。DESIGN_NOTES 234）、作業者コードなら作業者の追加（開始前は開始のときに加える）、
装置コードなら装置、どれでもなければ赤の面。

案内の線引き（DESIGN_NOTES 235、UI_GUIDELINES §3）：今の状態（左の欄の上の小札）、押せないボタンの理由（ボタンの下の1行）、
操作を受け付けた一言（「開始しました」など）、現物に対する指示（新しいラベルを付ける）は案内が切でも出す。C.next_step は手順の補足。

他の人が作業中のロットは、加わるまで主ボタンを「作業に加わる」にし、完了入力・中断・不良・着手の取消・一緒に加工を
止める（サービスも sagyousha_cd で照合する。DESIGN_NOTES 231・257・258）。作業リストは工程で絞り込め、選んだ工程を作業区ごとに覚える（DESIGN_NOTES 233）。
"""
from __future__ import annotations

import asyncio
import re
import time
import uuid
from decimal import Decimal, InvalidOperation

import flet as ft

from genpin.schema.codes import CODES, label
from genpin.services import genpinhyo, koutei_jisseki as kj, master, trace, zaiko
from genpin.services.errors import GyoumuError

from .. import components as C
from .. import theme as T

ROUTE = "/koutei-jisseki"
TITLE = "工程実績入力"
GROUP = "実行"
ORDER = 20
ICON = ft.Icons.PRECISION_MANUFACTURING_OUTLINED
KENGEN = [("KOUTEI_JISSEKI", "WRITE")]   # 権限で出し分けるときに必要な権限（どれか1つ。services/kengen.py）
TERMINAL = True

LOT_NO = re.compile(r"^[A-Z0-9]+-\d{10}$")
KOUTEI_PREF_KEY = "genpin_kj_koutei"   # 作業リストの工程の絞り込み（SharedPreferences。作業区ごと。DESIGN_NOTES 233）
ACTIVE = ("SAGYOU_CHUU", "CHUUDAN")
KEIKA_TICK_SEC = 15   # 経過の確認間隔（表示は分単位なので、変わるのは1分に1回）
LEFT_W = 250
RIGHT_W = 210
SC_RIGHT_W = 320                              # SmartCraft風の右の列（作業カード・斜めの大ボタン・操作）
SC_MAIN_SIZE = {"width": SC_RIGHT_W, "height": 72}
D0 = Decimal(0)


def _d(v) -> Decimal:
    try:
        return Decimal(str(v)) if v not in (None, "") else D0
    except InvalidOperation:
        return D0


def _hin(row: dict) -> str:
    return f"{row.get('itm_cd') or ''} {row.get('sub1') or ''}".strip()


def _souchi_hyouji(souchi: list[dict]) -> str:
    """使う装置の表示。稼働以外は状態を添える（中断（装置異常）で止めた装置など。DESIGN_NOTES 179）。"""
    return "、".join(s["souchi_cd"] + (f"（{label('KADOU_JOUTAI_KBN', s['kadou_joutai_kbn'])}）"
                                      if s.get("kadou_joutai_kbn") not in (None, "RUN") else "") for s in souchi)


def _isogi_badges(r: dict) -> list[ft.Control]:
    """急ぎ（製造指示の優先度）と在庫切れ（かんばん。橙）の小札（DESIGN_NOTES 166・194）。"""
    return (([C.badge("急ぎ", "primary")] if r.get("yuusendo_kbn") == "HIGH" else [])
            + ([C.badge("在庫切れ", "warn")] if r.get("zaiko_kire") else []))


def _joutai_cell(r: dict) -> ft.Control:
    """作業リストの「状態・納期」：状態の下に製造指示の納期（過ぎていれば橙の太字）と「急ぎ」・「在庫切れ」の小札
    （DESIGN_NOTES 166・194）。指示もかんばんもなければ状態だけ（960px 幅でも工程名を詰めないよう、納期は別の列にしない）。"""
    st = C.txt(r["joutai"], T.FS_BODY)
    if not r.get("nouki_bi") and not r.get("zaiko_kire"):
        return st
    okure = r.get("nouki_okure")
    d = [C.txt("納期 " + r["nouki_bi"][5:].replace("-", "/"), T.FS_SMALL, bold=okure, color=T.ORANGE if okure else T.SUB,
               no_wrap=True)] if r.get("nouki_bi") else []
    return ft.Column([st, ft.Row(_isogi_badges(r) + d, spacing=6, tight=True,
                                 vertical_alignment=ft.CrossAxisAlignment.CENTER)], spacing=2, tight=True)


class Jisseki:
    def __init__(self, ctx, params: dict):
        self.ctx = ctx
        self.db = ctx.db
        self.root = ft.Container(expand=True)
        self.scene = "list"
        try:   # ホームの「作業中 n件」からは作業中のタブで開く（tab=1）
            self.tab = max(0, min(2, int(params.get("tab") or 0)))
        except (TypeError, ValueError):
            self.tab = 0
        self.slist: dict = {"chakushu_dekiru": [], "sagyouchuu": [], "hikitsugi_machi": []}
        self.no: str | None = None
        self.y: dict | None = None          # lot_yomikomi の結果
        self.souchi: dict | None = None     # 開始前にスキャンした装置
        self.last: dict | None = None       # 欄の下の1行 {'kind','text','sub'}
        self.scan_err: dict | None = None   # 欄の下の赤・橙のメッセージ（GyoumuError.to_dict）
        self.ng_hinmoku: int | None = None  # 品目違いで禁止の記号を付ける部材の品目ID
        self.k: dict = {}                   # 完了入力の状態
        self.k_err: dict | None = None
        self.res: dict | None = None        # 完了の戻り値
        self.res_y: dict | None = None      # 完了前の読込（登録結果の左に出す）
        self.ikisaki: dict[str, int] = {}   # 現品票番号 → 選んだ行き先のステップID
        self.hikitsugi_sel: dict[str, int] = {}   # 現品票番号 → 選んだ次の製品BOP（登録結果）
        self.hk_shiji: dict[tuple[str, int], str] = {}   # (現品票番号, 次の製品BOP) → 充てる製造指示（"" は指示なし）
        self.shiji_param: str | None = params.get("shiji") or None   # 製造指示の詳細の「引き継ぐ」から開いたときの指示
        self._sagyousha: list[dict] | None = None
        self._souchi_cds: set[str] | None = None
        self.start_no = params.get("no") or params.get("genpinhyo_no")
        self.list_loading = False
        self.keika_base = None              # (読込時の経過分, 読込時刻 monotonic, 進めるか)
        self.keika_text: ft.Text | None = None
        self.teishi_base = None             # (読込時の止まっている分, 読込時刻 monotonic)。SmartCraft風の中断中だけ
        self.teishi_text: ft.Text | None = None
        self._bop: dict[int, dict] = {}     # 製品BOP の詳細（工程の順路の表示用。読んだものを覚えておく）
        self.route: list[dict] = []         # 工程の順路（C.step_strip の steps）
        self.list_err: dict | None = None   # 作業リスト・登録結果のスキャン欄の下の赤い面（次の読取で消す）
        self.betsu: dict | None = None      # 作業中に読んだ別のロット {'no','lot'}（開くかを聞く面）
        self.mae_sagyousha: dict[str, str] = {}   # 開始の前に読んだ作業者カード（コード → 名前。開始のときに加える）
        self.koutei_opts: list[dict] = []   # 工程の絞り込みの選択肢（kj.kyoten_koutei_list）
        self.koutei_sel: list[str] = []     # 選んだ工程コード（空＝すべて）
        self.slist_zen: dict | None = None  # 工程で絞る前の作業リスト（タブの「3／全12」。DESIGN_NOTES 263）
        self._scans: dict[str, C.ScanField] = {}   # key → スキャン欄（描き直しでも同じ欄を使い続ける。DESIGN_NOTES 259）
        self._cur_scan: C.ScanField | None = None

    # ------------------------------------------------------------------
    # 共通
    # ------------------------------------------------------------------
    @property
    def u(self) -> dict:
        return self.ctx.user

    async def guarded(self, fn, on_error=None):
        return await C.run_guarded(self.ctx, fn, on_error=on_error)

    def scan_field(self, key: str, hint: str, on_scan, candidates) -> C.ScanField:
        """スキャン欄（key ごとに1つを作り、描き直しでは同じ欄を使い続ける。読取の途中で描き直しても、それまでに入った
        文字とフォーカスが消えない。DESIGN_NOTES 259）。"""
        sf = self._scans.get(key)
        if sf is None:
            sf = self._scans[key] = C.ScanField(self.ctx, hint, on_scan, candidates=candidates, key=key)
        else:
            sf.reuse(hint, on_scan, candidates)
        self._cur_scan = sf
        return sf

    def draw(self):
        self._cur_scan = None
        # 作業時間の文字は描くたびに作り直す（keika_ctrl）。描いた画面に無ければ ticker が前の（外れた）文字を更新しない
        self.keika_base = self.keika_text = None
        body = {"list": self.draw_list, "work": self.draw_work, "kanryou": self.draw_kanryou,
                "result": self.draw_result}[self.scene]()
        # 場面ごとの key で載せる：同じ key の本文は前の本文と突き合わせて差分だけを送る。Container の content を
        # 直に替えると中身をまるごと送り直し、使い続けているスキャン欄が Python の少し前の値で作り直されて、読取の途中の
        # 文字が欠けていた（C.set_body。DESIGN_NOTES 259・275）
        C.set_body(self.root, body, f"kj_{self.scene}")
        self.root.bgcolor = T.BG if C.is_smartcraft() else None
        C.update_body(self.root)   # 送った後、作り直した部品・使い続ける部品を整える（DESIGN_NOTES 275・278）
        if self._cur_scan is not None:
            self._cur_scan.update_hint()
        # 押したボタンにフォーカスを残さない（次の読取がスキャン欄に入り、末尾の Enter でボタンがもう一度押されないように）
        C.refocus_scan()

    # ---- 経過時間の自動更新（作業中のとき1分ごと） ----
    def keika_value(self, plain: bool = True) -> str:
        """作業時間（時:分。24時間を超えたら「n日 h:mm」）。中断中であることは状態の小札だけに出す（時間に「中断中」を
        重ねない。DESIGN_NOTES 260）。"""
        base, t0, running = self.keika_base or (0, time.monotonic(), False)
        add = int((time.monotonic() - t0) // 60) if running else 0
        return C.fmt_hm(base + add)

    def teishi_value(self) -> str:
        base, t0 = self.teishi_base or (0, time.monotonic())
        return C.fmt_hm(base + int((time.monotonic() - t0) // 60))

    def alive(self) -> bool:
        sh = getattr(self.ctx, "shell", None)
        if sh is None:
            return True
        c = sh.body.content   # シェルは本文を SelectionArea で包む（文字を選んでコピーできるように）
        return c is self.root or getattr(c, "content", None) is self.root

    async def ticker(self):
        """asyncio.sleep で回す定期更新（Pyodide の WebLoop＝setTimeout。Flet 1.1.4 の静的Webで確認済み）。
        この画面から離れたら止まる。表示を変えるのは経過の文字だけ（DB は引かない）。"""
        tick = 0
        while self.alive():
            await asyncio.sleep(KEIKA_TICK_SEC)
            if not self.alive():
                break
            if self.scene != "work":
                continue
            tt = getattr(self, "teishi_text", None)   # SmartCraft風の中断中：止まっている時間
            if tt is not None and self.teishi_base and tt.value != self.teishi_value():
                tt.value = self.teishi_value()
                try:
                    tt.update()
                except Exception:  # noqa: BLE001
                    pass
            t = getattr(self, "keika_text", None)
            if t is None or not (self.keika_base or (0, 0, False))[2]:
                continue
            v = self.keika_value()
            if v != t.value:
                t.value = v
                try:
                    t.update()
                except Exception:  # noqa: BLE001  (描き直しで外れた部品)
                    continue
                tick += 1
                self.ctx.log("keika-tick", {"no": self.no, "keika": v, "n": tick})

    async def sagyousha_all(self) -> list[dict]:
        if self._sagyousha is None:
            self._sagyousha = [w for w in await master.sagyousha_list(self.db, self.u.get("houjin_cd")) if w["yuukou_flg"]]
        return self._sagyousha

    async def souchi_cds(self) -> set[str]:
        if self._souchi_cds is None:
            self._souchi_cds = {s["souchi_cd"] for s in await master.souchi_list(self.db)}
        return self._souchi_cds

    async def load_route(self, y: dict) -> list[dict]:
        """工程の順路：ロットの製品BOP の工程グループを順に並べ、今の工程グループはステップまで開く。
        今より前は済、今のステップは今、それより後はこれから。製品BOP の無いロット（部材など）は空。"""
        bop_id = (y.get("lot") or {}).get("seihin_bop_id")
        kt = y.get("koutei") or {}
        if not bop_id:
            return []
        if bop_id not in self._bop:
            b = await self.guarded(lambda: master.seihin_bop_shousai(self.db, bop_id))
            if not b:
                return []
            self._bop[bop_id] = b
        out: list[dict] = []
        passed = False     # 今のステップを過ぎたか
        home = self.u.get("kyoten_cd")

        def state_of(now: bool) -> str:
            if now:
                return "now"
            if not passed:
                return "done"
            return "far" if any(o["state"] == "next" for o in out) else "next"

        for us in self._bop[bop_id]["shiyou_kasho"]:
            steps = sorted(us["steps"], key=lambda x: x["step_no"])
            if us["bop_shiyou_kasho_id"] == kt.get("bop_shiyou_kasho_id"):
                for st in steps:
                    now = st["koutei_group_step_id"] == kt.get("koutei_group_step_id")
                    out.append({"label": f"{st['step_no']} {st['koutei_mei']}", "state": state_of(now),
                                "sub": st["jisshi_kyoten_cd"] if st["jisshi_kyoten_cd"] != home else None})
                    passed = passed or now
            else:
                kyotens = {st["jisshi_kyoten_cd"] for st in steps} or {us["kitei_jisshi_kyoten_cd"]}
                out.append({"label": us["koutei_group_mei"], "state": state_of(False),
                            "sub": "・".join(sorted(k for k in kyotens if k != home)) or None})
        return out if any(o["state"] == "now" for o in out) else []

    def subbar(self, back: bool = True) -> ft.Control:
        left: list[ft.Control] = []
        if back:
            left.append(C.button("作業リスト", self.to_list, icon=ft.Icons.CHEVRON_LEFT, height=T.BTN_H, width=160,
                                 key="btn_back_list", size=T.FS_BODY))
        if self.route and self.scene == "work":
            left.append(ft.Container(C.step_strip(self.route), expand=True, key="route_strip"))
            return ft.Container(ft.Row(left, spacing=14, vertical_alignment=ft.CrossAxisAlignment.CENTER), height=64,
                                padding=ft.Padding.symmetric(horizontal=12), border=T.border_bottom())
        left.append(ft.Container(expand=True))
        return ft.Container(ft.Row(left, spacing=14, vertical_alignment=ft.CrossAxisAlignment.CENTER), height=64,
                            padding=ft.Padding.symmetric(horizontal=12), border=T.border_bottom())

    # ------------------------------------------------------------------
    # 作業リスト
    # ------------------------------------------------------------------
    async def load_list(self):
        self.koutei_opts = await kj.kyoten_koutei_list(self.db, self.u["kyoten_cd"])
        cds = {o["koutei_cd"] for o in self.koutei_opts}
        self.koutei_sel = [c for c in self.koutei_sel if c in cds]
        # 絞る前の一覧を1回だけ引き、選んだ工程の行に絞る（タブに「3／全12」と出すため。DESIGN_NOTES 263）
        zen = await kj.sagyou_list(self.db, self.u["kyoten_cd"])
        sel = set(self.koutei_sel)
        self.slist_zen = zen if sel else None
        self.slist = ({k: [r for r in v if r.get("koutei_cd") in sel] for k, v in zen.items()} if sel else dict(zen))
        self.slist["hikitsugi_machi"] = await kj.hikitsugi_machi(self.db, self.u["kyoten_cd"])

    # ---- 工程の絞り込み（作業区ごとに SharedPreferences に覚える。DESIGN_NOTES 233） ----
    def pref_key(self) -> str:
        return f"{KOUTEI_PREF_KEY}:{self.u.get('kyoten_cd') or ''}:{self.u.get('sagyouku_cd') or '-'}"

    async def load_koutei_sel(self):
        prefs = getattr(self.ctx, "prefs", None)
        if prefs is None:
            return
        try:
            v = await asyncio.wait_for(prefs.get(self.pref_key()), 3)
        except Exception as ex:  # noqa: BLE001  (保存先が使えないときは絞り込まない)
            self.ctx.log("koutei-pref-failed", f"{type(ex).__name__}: {ex}")
            return
        if isinstance(v, str):
            self.koutei_sel = [c for c in v.split(",") if c]

    async def save_koutei_sel(self):
        prefs = getattr(self.ctx, "prefs", None)
        if prefs is None:
            return
        try:
            await prefs.set(self.pref_key(), ",".join(self.koutei_sel))
        except Exception as ex:  # noqa: BLE001
            self.ctx.log("koutei-pref-failed", f"{type(ex).__name__}: {ex}")

    def koutei_label(self) -> str:
        names = [o["koutei_mei"] for o in self.koutei_opts if o["koutei_cd"] in self.koutei_sel]
        if not names:
            return "工程：すべて"
        first = names[0] if len(names[0]) <= 8 else names[0][:7] + "…"
        return f"工程：{first}" + (f" ほか{len(names) - 1}" if len(names) > 1 else "")

    def koutei_button(self) -> ft.Control:
        on = bool(self.koutei_sel)
        return C.button(self.koutei_label(), self.pick_koutei, icon=ft.Icons.FILTER_LIST, height=T.BTN_H,
                        selected=on, size=T.FS_BODY, key="btn_koutei")

    def pick_koutei(self):
        items = [{"value": o["koutei_cd"], "label": o["koutei_mei"], "sub": o["koutei_cd"]} for o in self.koutei_opts]

        async def apply(sel: list):
            self.koutei_sel = list(sel)
            await self.save_koutei_sel()
            self.ctx.log("koutei-filter", {"sagyouku": self.u.get("sagyouku_cd"), "koutei": self.koutei_sel})
            await self.to_list()

        # 並びは工程の流れの順（kj.kyoten_koutei_list）。「選択を外す」は印を外すだけで、「絞り込む」を押すまで覚えた
        # 選択は変えない（印が無いまま絞り込むと、すべての工程を出す）。「やめる」は何も変えない（DESIGN_NOTES 262）
        C.multi_choice_dialog(self.ctx, "表示する工程", items, self.koutei_sel, apply,
                              empty_text="この拠点で行う工程がありません")

    async def clear_koutei(self):
        """0件の行の「工程の絞り込みを外す」（覚えた選択も消す）。"""
        self.koutei_sel = []
        await self.save_koutei_sel()
        self.ctx.log("koutei-filter", {"sagyouku": self.u.get("sagyouku_cd"), "koutei": []})
        await self.to_list()

    async def to_list(self):
        self.scene = "list"
        self.no = self.y = self.souchi = self.last = self.scan_err = self.list_err = self.betsu = None
        self.mae_sagyousha = {}
        self.list_loading = True
        self.draw()
        try:
            await self.guarded(self.load_list)
        finally:
            self.list_loading = False
        if self.scene == "list":
            self.draw()

    def set_tab(self, i: int):
        self.tab = i
        self.draw()

    async def kouho_lots(self) -> list[dict]:
        rows = await zaiko.lot_ichiran(self.db, kyoten_cd=self.u["kyoten_cd"], butsuri_joutai_kbns=["WIP"])
        return [{"value": r["genpinhyo_no"], "label": f"{r['genpinhyo_no']}　{r['hinmoku_mei']}",
                 "sub": f"{_hin(r)}　{C.fmt_qty(r['suuryou'])} {r['tani']}　"
                        f"{(str(r['step_no']) + ' ' + r['koutei_mei']) if r['step_no'] else ''}"
                        f"{'　保留中' if r['horyuu_flg'] else ''}"} for r in rows]

    def machi_table(self) -> ft.Control:
        """タブ「次の製品待ち」：製品BOP の工程がすべて終わり、次に作る製品を選ぶ在庫（行を押すと選ぶ画面）。"""
        rows = self.slist.get("hikitsugi_machi") or []
        table = C.Table([("現品票番号", 220), ("品名", 3), ("数量", 100, "right"), ("", 20), ("次の製品の候補", 4),
                         ("状態", 110)], on_row_click=self.open_lot)
        cells = []
        for r in rows:
            name = ft.Column([C.txt(r["hinmoku_mei"], T.FS_BODY), C.txt(_hin(r), T.FS_SMALL, color=T.SUB)], spacing=0,
                             tight=True)
            qty = ft.Row([C.txt(C.fmt_qty(r["suuryou"]), T.FS_BODY + 1, bold=True),
                          C.txt(r.get("tani") or "", T.FS_SMALL, color=T.SUB)], spacing=4, tight=True,
                         vertical_alignment=ft.CrossAxisAlignment.END)
            kouho = ft.Column([C.txt(c["hinmoku_mei"], T.FS_SUB) for c in r["kouho"]], spacing=0, tight=True)
            st = "保留中" if r["horyuu_flg"] else ("不合格" if r["hinshitsu_joutai_kbn"] == "FAIL" else "在庫")
            cells.append([C.genpin_no(r["genpinhyo_no"], T.FS_BODY + 1), name, qty, "", kouho, st])
        table.set_rows(cells, keys=[r["genpinhyo_no"] for r in rows], empty_text="次の製品を待つロットはありません")
        return table.control

    SC_LIST_JOUTAI = {"開始待ち": ("未開始", "info"), "リワーク": ("リワーク", "info"), "作業中": ("作業中", "run"),
                      "中断": ("中断中", "pause")}

    def sc_list_card(self, r: dict) -> ft.Control:
        """作業リストの指示のカード：状態（未開始・リワーク・作業中・中断中）は帯の色と右の文字。滞留は状態を消さずに小札を
        添え、本体を淡く色づける。作業中のタブは待ちの代わりに作業者と着手の日時（標準の作業中タブと同じ）。"""
        state, tone = self.SC_LIST_JOUTAI.get(r.get("joutai") or "", (r.get("joutai") or "未開始", "info"))
        chouka = bool(r.get("hyoujun_chouka"))
        badges = ([C.badge("滞留", "warn")] if chouka else []) + _isogi_badges(r)
        if self.tab == 1:
            last = C.txt(f"{'、'.join(r.get('sagyousha') or []) or '—'}　"
                         f"{C.fmt_dt(r.get('chakushu_nichiji'), fmt='%m/%d %H:%M')} 着手", T.FS_SMALL, color=T.SUB,
                         max_lines=1)
        else:
            last = ft.Row([C.txt(f"{C.fmt_qty(r['suuryou'])} {r.get('tani') or ''}　待ち {C.fmt_fun(r['machi_fun'])}",
                                 T.FS_SMALL, bold=chouka, color=T.BAND_STOP if chouka else T.SUB, max_lines=1, expand=True)]
                          + ([C.txt(f"納期 {r['nouki_bi'][5:].replace('-', '/')}", T.FS_SMALL,
                                    bold=bool(r.get("nouki_okure")), color=T.ORANGE if r.get("nouki_okure") else T.SUB,
                                    no_wrap=True)] if r.get("nouki_bi") else []), spacing=8)
        lines = [
            C.genpin_no(r["genpinhyo_no"], T.FS_BODY + 1),
            ft.Row([C.txt(r["hinmoku_mei"], T.FS_BODY, max_lines=1),
                    C.txt(_hin(r), T.FS_SMALL, color=T.SUB, max_lines=1, expand=True)], spacing=8,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Row([C.badge(str(r["step_no"]), "primary"), C.txt(r["koutei_mei"], T.FS_SUB, max_lines=1, expand=True)]
                   + badges, spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            last,
        ]
        return C.shiji_card(lines, state=state, tone=tone, tint=chouka,
                            on_click=lambda no=r["genpinhyo_no"]: self.open_lot(no), key=f"row_{r['genpinhyo_no']}")

    def sc_machi_card(self, r: dict) -> ft.Control:
        """次の製品待ちのカード（他の2つのタブと同じ形。下に次の製品の候補の品名。高さは候補の数で伸びる）。"""
        if r["horyuu_flg"]:
            state, tone = "保留中", "stop"
        elif r["hinshitsu_joutai_kbn"] == "FAIL":
            state, tone = "不合格", "stop"
        else:
            state, tone = "次の製品待ち", "info"
        lines = [
            C.genpin_no(r["genpinhyo_no"], T.FS_BODY + 1),
            ft.Row([C.txt(r["hinmoku_mei"], T.FS_BODY, max_lines=1),
                    C.txt(_hin(r), T.FS_SMALL, color=T.SUB, max_lines=1, expand=True)], spacing=8,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            C.txt(f"{C.fmt_qty(r['suuryou'])} {r.get('tani') or ''}", T.FS_SUB, bold=True),
            C.txt("次の製品の候補", T.FS_SMALL, color=T.SUB),
        ] + [C.txt(c["hinmoku_mei"], T.FS_SMALL, max_lines=1) for c in r["kouho"]]
        # 行の高さを決める（折り返す並びの中で左端の色帯を上下いっぱいに伸ばすため。候補1件で他のタブと同じ 124）
        return C.shiji_card(lines, state=state, tone=tone, height=106 + 20 * max(1, len(r["kouho"])),
                            on_click=lambda no=r["genpinhyo_no"]: self.open_lot(no), key=f"row_{r['genpinhyo_no']}")

    def sc_koutei_field(self) -> ft.Control:
        """工程の絞り込み（枠線にラベルが浮く欄。押すと標準と同じ複数選択。key も同じ）。"""
        names = [o["koutei_mei"] for o in self.koutei_opts if o["koutei_cd"] in self.koutei_sel]
        v = "すべて" if not names else names[0] + (f" ほか{len(names) - 1}" if len(names) > 1 else "")
        return C.float_field("工程", v, self.pick_koutei, active=bool(names), key="btn_koutei", width=240)

    def sc_list(self, scan: ft.Control, tabs: ft.Control, err: ft.Control | None = None) -> ft.Control:
        """SmartCraft風の作業リスト：緑の案内帯とスキャン欄のカード（読めなかった番号は欄の下の赤い面）、丸い切替と工程の
        絞り込み、指示のカード（3つのタブとも同じ形）。"""
        if self.tab == 2:
            rows, card, empty = self.slist.get("hikitsugi_machi") or [], self.sc_machi_card, "次の製品を待つロットはありません"
        else:
            rows = self.slist["chakushu_dekiru"] if self.tab == 0 else self.slist["sagyouchuu"]
            card, empty = self.sc_list_card, self.empty_text()
        if self.list_loading:
            body: ft.Control = C.loading_center("作業リストを読み込んでいます")
        elif not rows:
            body = C.card(self.empty_control() if self.tab != 2 else C.empty_state(empty), padding=12)
        else:
            body = ft.Column([ft.Row([card(r) for r in rows], spacing=14, run_spacing=14, wrap=True)],
                             scroll=ft.ScrollMode.AUTO, expand=True)
        head = C.card(ft.Column([C.guide_band("現品票をスキャンしてください。"), scan] + ([err] if err else []), spacing=10,
                                tight=True), padding=14)
        return ft.Container(ft.Column([head, tabs, body], spacing=14, expand=True), expand=True,
                            padding=ft.Padding.only(left=20, right=20, top=16))

    def empty_text(self) -> str:
        what = "着手できるロット" if self.tab == 0 else "作業中のロット"
        return f"選んだ工程の{what}はありません" if self.koutei_sel else f"{what}はありません"

    def empty_control(self) -> ft.Control:
        """0件の行。工程で絞り込んでいれば、絞り込みを外すボタンを添える（ほかの工程にロットがあることがある）。"""
        msg = C.empty_state(self.empty_text())
        if not self.koutei_sel:
            return msg
        n = len((self.slist_zen or {}).get("chakushu_dekiru" if self.tab == 0 else "sagyouchuu") or [])
        return ft.Row([msg, C.outline_button("工程の絞り込みを外す", self.clear_koutei, icon=ft.Icons.FILTER_LIST_OFF,
                                              sub=f"全 {n} 件" if n else None, width=280, key="btn_koutei_clear")],
                      spacing=16, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def tab_count(self, key: str):
        """タブの件数。工程で絞り込んでいれば「3／全12」（DESIGN_NOTES 263）。"""
        if self.list_loading:
            return None
        n = len(self.slist.get(key) or [])
        if self.slist_zen is None or key == "hikitsugi_machi":
            return n
        return f"{n}／全{len(self.slist_zen.get(key) or [])}"

    def draw_list(self) -> ft.Control:
        dekiru, chuu = self.slist["chakushu_dekiru"], self.slist["sagyouchuu"]
        machi = self.slist.get("hikitsugi_machi") or []
        rows = dekiru if self.tab == 0 else chuu
        scan = self.scan_field("scan_list", "現品票をスキャン", self.on_scan_list, self.kouho_lots)
        err = C.error_to_panel(self.list_err) if self.list_err else None
        if self.tab == 1:   # 作業中：誰がいつ始めたか（引継ぎ先を探す。DESIGN_NOTES 233）
            # 作業者・着手は幅を決め、値は「11/27 07:00」だけ（見出しに「着手」があるので値に重ねない。折り返さない）
            # 960px でも工程名が折れにくいよう、番号と状態の列は詰める
            table = C.Table([("現品票番号", 180), ("品名", 3), ("数量", 100, "right"), ("", 16), ("工程", 3),
                             ("状態", 80), ("作業者・着手", 150), ("着手から", 100, "right")], on_row_click=self.open_lot)
        else:
            # 数量（右寄せ）と工程（左寄せ）が接して読み違えないよう、間に空きの列を置き、工程番号は小札にする
            table = C.Table([("現品票番号", 200), ("品名", 3), ("数量", 100, "right"), ("", 20), ("工程", 3),
                             ("状態・納期", 130), ("待ち", 130, "right")], on_row_click=self.open_lot)
        cells = []
        for r in rows:
            no = C.genpin_no(r["genpinhyo_no"], T.FS_BODY + 1)
            name = ft.Column([C.txt(r["hinmoku_mei"], T.FS_BODY), C.txt(_hin(r), T.FS_SMALL, color=T.SUB)], spacing=0,
                             tight=True)
            wait = [C.txt(C.fmt_fun(r["machi_fun"]), T.FS_BODY)]
            if r.get("hyoujun_chouka"):
                wait.insert(0, ft.Row([ft.Icon(ft.Icons.WARNING_AMBER, color=T.ORANGE, size=20),
                                       C.txt("滞留", T.FS_SUB, color=T.ORANGE, bold=True)], spacing=2, tight=True,
                                      tooltip="標準の日数（標準LT）を超えて、この工程グループにとどまっています"))
            qty = ft.Row([C.txt(C.fmt_qty(r["suuryou"]), T.FS_BODY + 1, bold=True),
                          C.txt(r.get("tani") or "", T.FS_SMALL, color=T.SUB)], spacing=4, tight=True,
                         vertical_alignment=ft.CrossAxisAlignment.END)
            koutei = ft.Row([C.badge(str(r["step_no"]), "neutral"), C.txt(r["koutei_mei"], T.FS_BODY, expand=True)],
                            spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
            if self.tab == 1:
                who = ft.Column([C.txt("、".join(r.get("sagyousha") or []) or "—", T.FS_BODY, max_lines=1),
                                 C.txt(C.fmt_dt(r.get("chakushu_nichiji"), fmt="%m/%d %H:%M"), T.FS_SMALL,
                                       color=T.SUB, no_wrap=True)], spacing=0, tight=True)
                cells.append([no, name, qty, "", koutei,
                              C.badge(r["joutai"], "warn" if r["joutai"] == "中断" else "ok"), who,
                              C.txt(C.fmt_fun(r["machi_fun"]), T.FS_BODY)])
                continue
            cells.append([no, name, qty, "", koutei, _joutai_cell(r),
                          ft.Row(wait, spacing=8, alignment=ft.MainAxisAlignment.END, tight=True)])
        table.set_rows(cells, keys=[r["genpinhyo_no"] for r in rows], empty_text=self.empty_text())
        if not rows and self.koutei_sel and not self.list_loading:
            table = None   # 0件：絞り込みを外すボタンを添えた行にする
        tabs = C.tabs([("着手できる", self.tab_count("chakushu_dekiru")), ("作業中", self.tab_count("sagyouchuu")),
                       ("次の製品待ち", self.tab_count("hikitsugi_machi"))], self.tab, self.set_tab)
        # 工程の絞り込み（タブの右。次の製品待ちは工程の前なので出さない）
        sc = C.is_smartcraft()
        tabs = ft.Row([ft.Container(tabs, expand=True)]
                      + ([self.sc_koutei_field() if sc else self.koutei_button()] if self.tab != 2 else []),
                      spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        if sc:
            return self.sc_list(scan.control, tabs, err)
        body = ft.Column([scan.control] + ([err] if err else []) + [
            tabs,
            C.loading_center("作業リストを読み込んでいます") if self.list_loading else (
                self.machi_table() if self.tab == 2 else (table.control if table is not None else
                                                          ft.Container(self.empty_control(), padding=12))),
        ], spacing=12, expand=True)
        return ft.Container(body, expand=True, padding=ft.Padding.only(left=24, right=24, top=16))

    async def on_scan_list(self, v: str):
        if self.scene not in ("list", "result"):   # 読んだ後に場面が変わった（列に積まれていた読取。DESIGN_NOTES 269）
            self.ctx.log("scan-skip", self.scene, v)
            return
        self.list_err = None
        await self.open_lot(v.strip().upper())

    # ------------------------------------------------------------------
    # 作業画面
    # ------------------------------------------------------------------
    async def open_lot(self, no: str):
        async def run():
            return await kj.lot_yomikomi(self.db, no, self.u["kyoten_cd"], sagyousha_cd=self.u.get("sagyousha_cd"))

        async def on_err(ge):
            # 読めなかった理由は欄の下の面に残す（トーストは消えて見落とし、次の画面に重なる。次の読取で消す）
            if self.scene == "work":
                # 作業画面で読んだ別の現品票：今のロットのことに見えないよう、読んだ番号を頭に付ける（DESIGN_NOTES 264）
                self.scan_err, self.betsu = await self.yonda_err(no, ge), None
            else:
                self.list_err = ge.to_dict()
            self.ctx.log("lot-ng", ge.code, no)
            self.draw()

        y = await self.guarded(run, on_error=on_err)
        if not y:
            return
        C.close_notices(self.ctx.page)   # 前のロットの通知を新しいロットの画面に残さない
        self.no, self.y = no, y
        self.route = await self.load_route(y)
        self.scene = "work"
        self.souchi = None
        self.last = self.scan_err = self.list_err = self.betsu = None
        self.mae_sagyousha = {}
        self.ng_hinmoku = None
        self.draw()
        self.ctx.log("lot", {"no": no, "joutai": y["joutai"], "step": y["koutei"]["step_no"],
                             "errors": [e["code"] for e in y["errors"]]})

    async def yonda_err(self, no: str, ge) -> dict:
        """作業画面で読んだ別の現品票を開けなかった理由：頭に「読んだ現品票 {no}：」を付ける。材料（RAW）のロットなら
        部材の文言にする（開始の前・部材の無い工程で材料を読んだ。DESIGN_NOTES 264）。"""
        d = ge.to_dict()
        lot = None
        if ge.code != "LOT_NASHI":
            try:
                lot = await genpinhyo.lot_shousai(self.db, no)
            except GyoumuError:
                lot = None
        if lot and lot.get("hinmoku_kbn") == "RAW":
            y = self.y or {}
            what = f"読んだ現品票 {no}（{lot.get('hinmoku_mei') or ''}）は部材です。"
            if not y.get("buzai"):
                return {"code": "BUZAI_HITSUYOU_NASHI", "level": "WARN",
                        "message": "この工程では部材を使いません。" + what}
            if y.get("joutai") != "KAISHI_MACHI":   # 着手できないロット：「開始を押してから」とは言わない（DESIGN_NOTES 274）
                return {"code": "BUZAI_KAISHI_FUKA", "level": "WARN",
                        "message": f"{what}このロットは開始できないので、部材を読めません。"}
            return {"code": "BUZAI_KAISHI_MAE", "level": "WARN",
                    "message": f"部材は開始の後に読みます。{what}「{self.bn('kaishi')}」を押してから読み直してください。"}
        if no not in d["message"]:
            d["message"] = f"読んだ現品票 {no}：{d['message']}"
        return d

    async def reload(self):
        y = await self.guarded(lambda: kj.lot_yomikomi(self.db, self.no, self.u["kyoten_cd"],
                                                         sagyousha_cd=self.u.get("sagyousha_cd")))
        if y:
            self.y = y

    def ukeru(self, text: str, kind: str = "ok", sub: str | None = None):
        """操作を受け付けた一言（案内が切でも出す）。前の読取の面（別のロット・誤り）は消す（古い面が残って一言が
        隠れないように。DESIGN_NOTES 265）。"""
        self.last = {"kind": kind, "text": text}
        if sub:
            self.last["sub"] = sub
        self.betsu = self.scan_err = None
        self.ng_hinmoku = None

    def jid(self) -> int | None:
        j = (self.y or {}).get("jisseki")
        return j["koutei_jisseki_id"] if j else None

    # ---- 状態・押せない理由・加わる判定（標準と SmartCraft風で共有する） ----
    def mi_sanka(self) -> bool:
        """他の人が作業中・中断中のロットで、ログイン中の作業者がまだ加わっていない（DESIGN_NOTES 231）。
        作業者に結び付かない利用者（班長の代行など）は対象外。"""
        j = (self.y or {}).get("jisseki")
        me = self.u.get("sagyousha_cd")
        return bool(j and me and j.get("sagyousha") and me not in [w["sagyousha_cd"] for w in j["sagyousha"]])

    def joutai_fuda(self) -> tuple[str, str]:
        """今の状態の小札（文字, 色の種類）。案内が切でも左の欄の上に出す（DESIGN_NOTES 235）。"""
        y = self.y
        st = y["joutai"]
        if self.scene == "result":
            return "完了しました", "ok"
        if st == "CHAKUSHU_FUKA":
            errs = y["errors"][:1]
            if y.get("hikitsugi") and errs and errs[0]["code"] == "KOUTEI_SUBETE_KANRYOU":
                return "次の製品待ち", "primary"
            return "着手できません", "error"
        if st == "KAISHI_MACHI":
            return "開始待ち", "neutral"
        if y["errors"]:   # 作業中に保留などになった（DESIGN_NOTES 160）。加わっていない人が見ても止まっている方を出す
            return ("作業中（止まっています）" if st == "SAGYOU_CHUU" else "中断中（止まっています）"), "error"
        if self.mi_sanka():
            name = (y["jisseki"]["sagyousha"] or [{}])[0].get("sagyousha_mei") or ""
            return (f"{name}さんが作業中" if st == "SAGYOU_CHUU" else f"{name}さんが中断中"), "warn"
        return ("作業中", "ok") if st == "SAGYOU_CHUU" else ("中断中", "warn")

    def kaishi_riyuu(self) -> str | None:
        """「開始」を押せない理由（ボタンの下の1行。押せるなら None）。"""
        y = self.y
        if y["joutai"] != "KAISHI_MACHI" or y["errors"]:
            return "着手できません"
        if not self.u.get("sagyousha_cd"):
            return "作業者が未登録"
        if y["souchi_hitsuyou"] and not self.souchi:
            return "装置をスキャン"
        return None

    def kanryou_riyuu(self) -> str | None:
        """「完了入力」を押せない理由（作業中のとき）。"""
        y = self.y
        if self.mi_sanka():
            return "作業に加わると押せます"
        n = y["buzai_nokori_tensuu"]
        if n:
            return f"部材 あと{n}点"
        if y.get("kansan_error"):
            return "単位の換算がありません"
        return None

    def sousa_riyuu(self, what: str) -> str | None:
        """中断・不良を押せない理由（押せるなら None）。what＝"chuudan"／"furyou"。"""
        st = self.y["joutai"]
        if st not in ACTIVE:
            return None if st == "CHAKUSHU_FUKA" else "開始の後に押せます"
        if self.mi_sanka():
            return "作業に加わると押せます"
        if what == "chuudan" and st == "CHUUDAN":
            return "中断中です"
        return None

    async def join(self):
        """「作業に加わる」：ログイン中の作業者をこの作業に加える（kj.sagyousha_tsuika）。"""
        cd = self.u.get("sagyousha_cd")
        if cd:
            await self.add_worker(cd, join=True)

    def draw_left(self, y: dict, *, kekka: dict | None = None) -> ft.Control:
        lot, kt, j = y["lot"], y["koutei"], y.get("jisseki")
        fuda, kind = self.joutai_fuda()
        fuka = kekka is None and y["joutai"] == "CHAKUSHU_FUKA"
        items: list[ft.Control] = [
            ft.Row([C.badge(fuda, kind, size=T.FS_BODY)], key="joutai_fuda"),   # 今の状態（案内が切でも出す）
            C.label_value("現品票", C.txt(lot["genpinhyo_no"], T.FS_NO - 2, bold=True, key="left_no")),
            C.label_value("品名", lot["hinmoku_mei"], sub=_hin(lot)),
            C.label_value("工程", f"{kt['step_no']} {kt['koutei_mei']}"),
        ]
        if lot.get("seizou_shiji_no"):   # 製造指示（納期・急ぎ・在庫切れの小札は作業リストと同じ。DESIGN_NOTES 166・194）
            okure = bool(lot.get("seizou_nouki_okure"))
            items.append(C.label_value("製造指示", ft.Column([
                C.txt(lot["seizou_shiji_no"], T.FS_SUB),
                ft.Row(_isogi_badges({"yuusendo_kbn": lot.get("seizou_yuusendo_kbn"), "zaiko_kire": lot.get("zaiko_kire")})
                       + [C.txt(f"納期 {lot.get('seizou_nouki_bi') or '—'}", T.FS_SMALL, bold=okure,
                                color=T.ORANGE if okure else T.SUB, no_wrap=True)],
                       spacing=6, wrap=True, run_spacing=2, vertical_alignment=ft.CrossAxisAlignment.CENTER)],
                spacing=2, tight=True)))
        if fuka:
            pass   # 着手できないロットでは装置・作業時間の行を出さない（すべきことがあるように見せない）
        elif y.get("souchi_hitsuyou") or (j and j.get("souchi")):
            if j and j.get("souchi"):
                sv = _souchi_hyouji(j["souchi"])
            elif self.souchi:
                sv = self.souchi["souchi_cd"]
            else:
                sv = "未スキャン"
            items.append(C.label_value("装置", sv, value_color=T.TEXT if sv != "未スキャン" else T.SUB))
        if kekka is not None and self.res:
            j = self.res["koutei_jisseki"]
        names = "、".join(w["sagyousha_mei"] for w in j["sagyousha"]) if j else (self.u.get("sagyousha_mei") or "")
        mae = "、".join(self.mae_sagyousha.values()) if not j and kekka is None else ""
        items.append(C.label_value("作業者", names, sub=f"＋ {mae}（開始のときに加える）" if mae else None))
        if fuka:
            pass
        elif kekka is not None and self.res:
            items.append(C.label_value("作業時間（時:分）", C.fmt_hm(self.res["koutei_jisseki"].get("keika_fun") or 0),
                                       size=T.FS_H2, bold=True))
        elif j:
            items.append(C.label_value("作業時間（時:分）", self.keika_ctrl(j, T.FS_H2)))
        else:
            items.append(C.label_value("作業時間", "開始待ち", value_color=T.SUB))
        sc = y["shinchoku"]
        tani = sc.get("tani") or lot.get("tani") or ""
        taishou = y.get("taishou") or []
        if len(taishou) > 1:   # 一緒に加工しているロット
            items.append(C.label_value("一緒に加工", ft.Column(
                [C.txt(f"{t['genpinhyo_no']}　{C.fmt_qty(t['suuryou'])}", T.FS_SUB) for t in taishou],
                spacing=0, tight=True)))
        if kekka is None:
            qty = [C.qty_line("投入", sc["tounyuu"], tani)]
            if sc.get("keisuu") not in (None, 1) and sc.get("moto_tani") != tani:
                qty.append(C.txt(f"（{C.fmt_qty(sc['tounyuu_moto'])} {sc['moto_tani']} を換算）", T.FS_SMALL, color=T.SUB))
            qty += [C.qty_line("良品", sc["ryouhin"], tani),
                    C.qty_line("不良", sc["furyou"], tani), C.qty_line("残り", sc["nokori"], tani, big=True)]
        else:
            tani = kekka.get("tani") or tani
            qty = [C.qty_line("投入", kekka["tounyuu"], tani)]
            if kekka.get("rank"):
                qty += [C.qty_line(f"ランク{rk}", q, tani) for rk, q in kekka["rank"].items()]
            else:
                qty.append(C.qty_line("良品", kekka["ryouhin"], tani))
            qty.append(C.qty_line("不良", kekka["furyou"], tani))
        return ft.Container(ft.Column([
            ft.Column(items, spacing=10),
            ft.Container(border=T.border_top(), padding=ft.Padding.only(top=10),
                         content=ft.Column(qty, spacing=6)),
        ], spacing=12, scroll=ft.ScrollMode.AUTO), width=LEFT_W, padding=ft.Padding.all(16), border=T.border_right(), bgcolor=T.PANEL_BG)

    def keika_ctrl(self, j: dict, size: float, plain: bool = True) -> ft.Text:
        """作業時間の文字。作業中（区間が開いている）なら ticker が1分ごとに進める（読込時の値＋読込からの経過）。"""
        self.keika_base = (j["keika_fun"], time.monotonic(), j["joutai_kbn"] == "STARTED"
                           and any(k.get("shuuryou_nichiji") is None for k in j.get("kukan") or []))
        self.keika_text = C.txt(self.keika_value(plain), size, bold=True, key="keika", no_wrap=True)
        return self.keika_text

    def buzai_rows(self, y: dict) -> list[ft.Control]:
        rows: list[ft.Control] = []
        if not y["buzai"]:
            return rows
        rows.append(ft.Container(ft.Row([C.txt("部材", T.FS_SMALL, color=T.SUB, expand=True),
                                         C.txt("実績 / 必要", T.FS_SMALL, color=T.SUB)]),
                                 padding=ft.Padding.only(left=38, right=4, bottom=4), border=T.border_bottom()))
        for b in y["buzai"]:
            ng = self.ng_hinmoku == b["hinmoku_id"] and b["joutai"] != "SUMI"
            kind = "ng" if ng else {"SUMI": "ok", "FUSOKU": "warn"}.get(b["joutai"], "mi")
            below = None
            if b["joutai"] == "FUSOKU" and not ng:
                below = C.txt(f"あと {C.fmt_qty(b['fusoku'])} {b['tani']}。もう1本スキャンしてください", T.FS_SUB,
                              color=T.ORANGE, bold=True)
            # 必要量が 4桁でも 0 の行は「不要」（済みの扱い。DESIGN_NOTES 216）
            jis = C.fmt_qty(b["jisseki"]) if b["jisseki"] is not None else ("不要" if b.get("fuyou") else "—")
            trailing = ft.Row([C.txt(jis, T.FS_BODY + 1, color=T.TEXT if b["jisseki"] is not None else T.SUB),
                               C.txt("/", T.FS_BODY, color=T.FAINT), C.txt(C.fmt_qty(b["hitsuyou"]), T.FS_BODY + 1,
                                                                         color=T.SUB),
                               C.txt(b["tani"], T.FS_SUB)], spacing=6, tight=True)
            rows.append(C.list_row(C.txt(b["hinmoku_mei"], T.FS_BODY), leading=C.state_icon(kind), subtitle=_hin(b),
                                   trailing=trailing, below=below, height=60, key=f"buzai_{b['itm_cd']}"))
        return rows

    def bn(self, what: str) -> str:
        """主なボタンの名前（テーマで違う。案内・使い方の文言もこれに合わせる。SmartCraft風は S6 の言葉）。"""
        sc = C.is_smartcraft()
        return {"kaishi": ("開始する", "開始"), "kanryou": ("終了する", "完了入力"), "saikai": ("再開する", "再開"),
                "touroku": ("終了して登録", "完了を登録")}[what][0 if sc else 1]

    def tsugi(self) -> str | None:
        """次にすること（今の状態から1つだけ）。着手できないときは赤の面が出るので None。ボタンの名前は bn()。"""
        y = self.y
        st = y["joutai"]
        if st in ACTIVE and y["errors"] and self.mi_sanka():
            return "解除を待つか、作業に加わってから「その他」で着手を取り消します"
        if self.mi_sanka():
            return "一緒に作業するなら「作業に加わる」を押します"
        if st == "KAISHI_MACHI":
            if y["errors"]:
                return None
            if y["souchi_hitsuyou"] and not self.souchi:
                return "使う装置をスキャンしてください"
            return f"「{self.bn('kaishi')}」を押して着手します"
        if st in ("SAGYOU_CHUU", "CHUUDAN") and y["errors"]:   # 作業中に保留などになった（DESIGN_NOTES 160）
            return "解除を待つか、「その他」から着手を取り消します"
        if st == "SAGYOU_CHUU":
            if y.get("kansan_error"):
                return None
            n = y["buzai_nokori_tensuu"]
            if n:
                return f"使う部材の現品票をスキャンしてください（あと {n} 点）"
            return f"作業が終わったら「{self.bn('kanryou')}」を押します"
        if st == "CHUUDAN":
            return f"「{self.bn('saikai')}」を押すと作業に戻ります"
        return None

    def scan_hint(self) -> str:
        y = self.y
        if y["joutai"] == "KAISHI_MACHI":
            if y["souchi_hitsuyou"] and not self.souchi:
                return "装置をスキャン"
            if C.is_smartcraft() and not y["errors"]:   # 読むものがあるように見せない（主操作は斜めの大ボタン）
                return "開始する を押す（作業者カードも読めます）"
            return "作業者カード・現品票をスキャン"
        if y["joutai"] in ("SAGYOU_CHUU", "CHUUDAN"):
            return "部材の現品票をスキャン" if y["buzai"] else "現品票・作業者カードをスキャン"
        return "現品票をスキャン"

    async def kouho_work(self) -> list[dict]:
        y = self.y
        out: list[dict] = []
        if y["joutai"] == "KAISHI_MACHI" and y["souchi_hitsuyou"]:
            for s in await master.souchi_list(self.db, self.u["kyoten_cd"]):
                out.append({"value": s["souchi_cd"], "label": f"{s['souchi_cd']}　{s['souchi_mei']}",
                            "sub": f"装置　型式 {s['souchi_katashiki_cd']}　{label('KADOU_JOUTAI_KBN', s['kadou_joutai_kbn'])}"})
        if y["joutai"] in ("SAGYOU_CHUU", "CHUUDAN") and y.get("taishou_tsuika_dekiru"):
            for r in await kj.taishou_kouho(self.db, self.jid()):
                out.append({"value": r["genpinhyo_no"], "label": r["genpinhyo_no"],
                            "sub": f"一緒に加工　{_hin(y['lot'])}　{C.fmt_qty(r['suuryou'])} {r['tani']}"})
        if y["joutai"] in ("SAGYOU_CHUU", "CHUUDAN") and y["buzai"]:
            for r in await zaiko.lot_ichiran(self.db, kyoten_cd=self.u["kyoten_cd"], hinmoku_kbn="RAW"):
                out.append({"value": r["genpinhyo_no"], "label": f"{r['genpinhyo_no']}　{r['hinmoku_mei']}",
                            "sub": f"部材　{_hin(r)}　残 {C.fmt_qty(r['suuryou'])} {r['tani']}"
                                   f"{'　保留中' if r['horyuu_flg'] else ''}"})
        if y["joutai"] in ("SAGYOU_CHUU", "CHUUDAN", "KAISHI_MACHI"):
            names = {w["sagyousha_cd"] for w in (y.get("jisseki") or {}).get("sagyousha", [])}
            names |= set(self.mae_sagyousha) | ({self.u.get("sagyousha_cd")} if y["joutai"] == "KAISHI_MACHI" else set())
            for w in await self.sagyousha_all():
                if w["sagyousha_cd"] not in names:
                    out.append({"value": w["sagyousha_cd"], "label": f"{w['sagyousha_cd']}　{w['sagyousha_mei']}",
                                "sub": "作業者カード"})
        if not out or y["joutai"] in ("KAISHI_MACHI", "CHAKUSHU_FUKA"):
            out += await self.kouho_lots()
        return out

    def draw_work(self) -> ft.Control:
        if C.is_smartcraft():
            return self.sc_work()
        y = self.y
        center = self.work_center()
        right = self.draw_buttons()
        return ft.Column([
            self.subbar(),
            ft.Row([
                self.draw_left(y),
                ft.Container(ft.Column(center, spacing=10, expand=True), expand=True, padding=ft.Padding.all(16)),
                right,
            ], spacing=0, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH),
        ], spacing=0, expand=True)

    def work_center(self) -> list[ft.Control]:
        """作業画面の中央：スキャン欄、次にすること、注意・エラー、直前の結果、部材の行（どのテーマでも同じ中身）。"""
        y = self.y
        st = y["joutai"]
        center: list[ft.Control] = []
        if st == "CHAKUSHU_FUKA":
            center.append(self.scan_field("scan_work", "現品票をスキャン", self.on_scan_work, self.kouho_work).control)
            errs = y["errors"][:1]   # 重要度の順（services.errors.JUUYOUDO）に並んでいる。見せるのは最も重要な1つ
            hk = y.get("hikitsugi")
            if hk and errs and errs[0]["code"] == "KOUTEI_SUBETE_KANRYOU":
                # 製品BOP の工程がすべて終わった在庫：次に作る製品を選ぶ（選ぶまで在庫のまま。DESIGN_NOTES 93）
                center.append(C.status_line("工程がすべて終わりました", "ok", size=T.FS_H2 - 2))
                center.append(C.next_step("次に作る製品が決まったら選んでください", key="tsugi"))
                center += self.hikitsugi_block(self.no, hk, None, "w")
                errs = []
            for i, e in enumerate(errs):
                acts = []
                if i == len(errs) - 1:
                    # 「班長を呼ぶ」は知らせる仕組みが無いので出さない（押しても誰にも届かない）
                    acts = [C.primary_button("作業リストに戻る", self.to_list, height=T.BTN_H, width=200,
                                             key="btn_err_back")]
                center.append(C.error_to_panel(e, big=True, actions=acts))
            if self.scan_err:
                center.append(C.error_to_panel(self.scan_err))
        else:
            scan = self.scan_field("scan_work", self.scan_hint(), self.on_scan_work, self.kouho_work)
            center.append(scan.control)
            tsugi = self.tsugi()
            if tsugi:
                center.append(C.next_step(tsugi, key="tsugi"))
            for c in y.get("chuui") or []:
                # 他の人が作業中（TACHAKUSHU）：「作業に加わる」は右の主ボタン（主ボタンを2つにしない）
                center.append(C.error_to_panel(c))
            if st in ("SAGYOU_CHUU", "CHUUDAN"):
                for e in y["errors"][:1]:   # 作業中に保留・不合格になった。再開・完了は止まる（DESIGN_NOTES 160）
                    center.append(C.error_to_panel(e))
            if self.betsu:
                center.append(self.betsu_panel())
            elif self.scan_err:
                # SmartCraft風は左のカードが狭いので、詰めた面にして部材の行を押し出さない（DESIGN_NOTES 268）
                center.append(C.error_to_panel(self.scan_err, actions=self.scan_err_actions(),
                                               compact=C.is_smartcraft()))
            elif self.last:
                center.append(C.status_line(self.last["text"], self.last.get("kind", "ok"), sub=self.last.get("sub")))
            if st == "KAISHI_MACHI" and y["souchi_hitsuyou"] and not self.souchi:
                kt = "、".join(f"{t['souchi_katashiki_cd']} {t['souchi_katashiki_mei']}" for t in y["souchi_katashiki"])
                center.append(C.txt(f"装置の型式：{kt}", T.FS_SUB, color=T.SUB))
            if y.get("kansan_error"):
                center.append(C.error_to_panel(y["kansan_error"]))
            center.append(ft.Column(self.buzai_rows(y), spacing=0, scroll=ft.ScrollMode.AUTO, expand=True))
        return center

    def betsu_panel(self) -> ft.Control:
        """作業中に読んだ別のロット：今のロットの誤りや部材の誤りとしては出さず、開くか・今の作業を続けるかを聞く。"""
        b = self.betsu
        lot = b["lot"]
        where = f"　{lot['step_no']} {lot['koutei_mei']}" if lot.get("step_no") else ""
        sc = C.is_smartcraft()   # SmartCraft風は詰めた面（ボタンを文の右に縦に並べる。DESIGN_NOTES 268）
        w = 170 if sc else 190
        return C.message_panel(f"{b['no']}　{lot['hinmoku_mei']}（{_hin(lot)}）{where}", "WARN",
                               title="今の作業のロットではありません", compact=sc, actions=[
                                   C.outline_button("今の作業を続ける", self.betsu_cancel, width=w, key="btn_betsu_keep"),
                                   C.outline_button("このロットを開く", lambda no=b["no"]: self.open_lot(no), width=w,
                                                    key="btn_betsu_open")])

    def scan_err_actions(self) -> list[ft.Control]:
        """読んだ別のロットの誤り（一緒に加工できない など）には「このロットを開く」を添える。"""
        no = (self.scan_err or {}).get("open_no")
        if not no:
            return []
        return [C.outline_button("このロットを開く", lambda: self.open_lot(no), width=170 if C.is_smartcraft() else 190,
                                 key="btn_betsu_open")]

    def betsu_cancel(self):
        self.betsu = None
        self.draw()

    # ---- SmartCraft風の作業画面（docs/ui-patterns/styles/S6_smartcraft.md の「現場端末」。DESIGN_NOTES 236） ----
    def sc_state(self) -> tuple[str, str]:
        """作業カードの大きな状態（文字, tone）。判定は標準の小札（joutai_fuda）と同じで、S6 の言葉にする：未開始・作業中・
        中断中（理由）・〇〇さんが作業中・保留中・工程完了・着手できません・終了。"""
        y = self.y
        st = y["joutai"]
        if self.scene == "result":
            return "終了", "neutral"
        code = (y["errors"][:1] or [{}])[0].get("code")
        if st == "CHAKUSHU_FUKA":
            if code == "KOUTEI_SUBETE_KANRYOU":
                return "工程完了", "info"
            return ("保留中" if code == "HORYUU_CHUU" else "着手できません"), "stop"
        if st == "KAISHI_MACHI":
            return "未開始", "info"
        if y["errors"]:   # 作業中に保留・不合格になった（DESIGN_NOTES 160）。加わっていない人にも止まっている方を出す
            return ("保留中" if code == "HORYUU_CHUU" else self.joutai_fuda()[0]), "stop"
        if self.mi_sanka():
            return self.joutai_fuda()[0], ("run" if st == "SAGYOU_CHUU" else "pause")
        if st == "CHUUDAN":
            r = self.chuudan_riyuu()
            return (f"中断中（{r}）" if r else "中断中"), "pause"
        return "作業中", "run"

    def chuudan_riyuu(self) -> str | None:
        """中断中の理由（最後に閉じた区間の中断理由）。"""
        kukan = ((self.y or {}).get("jisseki") or {}).get("kukan") or []
        last = next((k for k in reversed(kukan) if k.get("shuuryou_nichiji")), None)
        cd = (last or {}).get("chuudan_riyuu_cd")
        return label("CHUUDAN_RIYUU_CD", cd) if cd else None

    def teishi_fun(self) -> int:
        """中断してからの分（最後に閉じた区間の終わりから今まで）。"""
        from datetime import datetime

        from genpin.db.base import utcnow

        kukan = ((self.y or {}).get("jisseki") or {}).get("kukan") or []
        last = next((k["shuuryou_nichiji"] for k in reversed(kukan) if k.get("shuuryou_nichiji")), None)
        if not last:
            return 0
        try:
            t = last if isinstance(last, datetime) else datetime.fromisoformat(str(last).replace("Z", "+00:00"))
        except ValueError:
            return 0
        return max(0, int((utcnow() - t).total_seconds() // 60))

    def sc_main(self) -> ft.Control | None:
        """斜めの大ボタン（作業カードのすぐ下）：未開始「開始する」→ 作業中「終了する」（完了入力へ）→ 中断中「再開する」。
        上部バーの右上の記号（使い方など）と取り違えないよう、要点の帯の右端には置かない。"""
        y = self.y
        st = y["joutai"]
        if st == "CHAKUSHU_FUKA":   # 灰色の「開始する／着手できません」を残さない（DESIGN_NOTES 266）
            return None
        if self.mi_sanka():   # 他の人が作業中：加わるまでは「作業に加わる」（標準と同じ判定・key。DESIGN_NOTES 231）
            return C.slant_button("作業に加わる", self.join, kind="start", key="btn_join", **SC_MAIN_SIZE)
        if st == "SAGYOU_CHUU":
            why = self.kanryou_riyuu()
            return C.slant_button(self.bn("kanryou"), self.to_kanryou, kind="finish", disabled=bool(why),
                                  sub=why or "出来高を入力", key="btn_main", **SC_MAIN_SIZE)
        if st == "CHUUDAN":
            return C.slant_button(self.bn("saikai"), self.saikai, kind="start", key="btn_main", **SC_MAIN_SIZE)
        why = self.kaishi_riyuu()
        return C.slant_button(self.bn("kaishi"), self.kaishi, kind="start", disabled=bool(why), sub=why, key="btn_main",
                              **SC_MAIN_SIZE)

    def sc_band(self) -> ft.Control:
        """要点の帯：現品票・品名・工程・装置・作業者。品名・装置・作業者は残りの幅を分け、長ければ「…」で切る（960 幅でも
        右端の作業者が帯の外に出ない）。"""
        y = self.y
        lot, kt, j = y["lot"], y["koutei"], y.get("jisseki")
        if self.scene == "result" and self.res:
            j = self.res["koutei_jisseki"]
        fg = T.SHELL_TEXT
        items: list[tuple[str, object]] = [
            ("現品票", C.txt(lot["genpinhyo_no"], T.FS_BODY + 3, bold=True, color=fg, key="left_no", no_wrap=True)),
            ("品名", f"{lot['hinmoku_mei']}（{_hin(lot)}）"),
            ("工程", f"{kt['step_no']} {kt['koutei_mei']}"),
        ]
        fuka = self.scene != "result" and y["joutai"] == "CHAKUSHU_FUKA"
        if fuka:
            pass   # 着手できないロットでは装置の項目を出さない（「未スキャン」で読むべきものがあるように見せない。標準と同じ）
        elif y.get("souchi_hitsuyou") or (j and j.get("souchi")):
            if j and j.get("souchi"):
                sv = _souchi_hyouji(j["souchi"])
            else:
                sv = self.souchi["souchi_cd"] if self.souchi else "未スキャン"
            items.append(("装置", sv))
        names = "、".join(w["sagyousha_mei"] for w in j["sagyousha"]) if j else (self.u.get("sagyousha_mei") or "")
        if self.mae_sagyousha and not j:
            names += "＋" + "、".join(self.mae_sagyousha.values())
        items.append(("作業者", names))
        return C.sc_band(items, grow={"品名": 3, "装置": 1, "作業者": 1})

    def sc_time_rows(self, j: dict | None) -> list[ft.Control]:
        """作業カードの時間：作業中は作業時間（時:分。1分ごとに進む）、中断中は作業時間（止まっている）と止まっている時間、
        未開始は「開始待ち」、着手できない・工程完了は出さない。"""
        st = self.y["joutai"]
        self.teishi_text = self.teishi_base = None
        lab = C.txt("作業時間（時:分）", T.FS_SUB, color=T.SUB)
        if j and st == "CHUUDAN":
            self.teishi_base = (self.teishi_fun(), time.monotonic())
            self.teishi_text = C.txt(self.teishi_value(), 26, bold=True, color=T.ORANGE, key="teishi", no_wrap=True)
            return [ft.Row([lab, ft.Container(self.keika_ctrl(j, 26, plain=True), expand=True,
                                               alignment=ft.Alignment.CENTER_RIGHT)],
                           vertical_alignment=ft.CrossAxisAlignment.END),
                    ft.Row([C.txt("止まっている時間", T.FS_SUB, color=T.ORANGE, bold=True),
                            ft.Container(self.teishi_text, expand=True, alignment=ft.Alignment.CENTER_RIGHT)],
                           vertical_alignment=ft.CrossAxisAlignment.END)]
        if j:
            return [ft.Row([lab, ft.Container(self.keika_ctrl(j, 34, plain=True), expand=True,
                                               alignment=ft.Alignment.CENTER_RIGHT)],
                           vertical_alignment=ft.CrossAxisAlignment.END)]
        if st == "KAISHI_MACHI":
            return [ft.Row([C.txt("作業時間", T.FS_SUB, color=T.SUB),
                            ft.Container(C.txt("開始待ち", 22, bold=True, color=T.SUB), expand=True,
                                         alignment=ft.Alignment.CENTER_RIGHT)],
                           vertical_alignment=ft.CrossAxisAlignment.END)]
        return []

    def sc_work_card(self) -> ft.Control:
        """右の「作業」カード：大きな状態と作業時間、製造指示、出来高（投入・良品・不良・残り）、一緒に加工しているロット。"""
        y = self.y
        j = y.get("jisseki")
        name, tone = self.sc_state()
        big_color = {"run": T.BAND_RUN, "pause": T.ORANGE, "stop": T.BAND_STOP}.get(tone, T.PRIMARY_DARK)
        sc = y["shinchoku"]
        tani = sc.get("tani") or y["lot"].get("tani") or ""
        body: list[ft.Control] = [
            C.txt(name, 30 if len(name) <= 8 else 24, bold=True, color=big_color, key="sc_joutai"),
            *self.sc_time_rows(j),
            *self.sc_shiji_rows(),
            ft.Container(height=1, bgcolor=T.LINE, margin=ft.Margin.symmetric(vertical=4)),
            C.kv_row("投入", sc["tounyuu"], unit=tani),
        ]
        if sc.get("keisuu") not in (None, 1) and sc.get("moto_tani") != tani:
            body.append(C.txt(f"（{C.fmt_qty(sc['tounyuu_moto'])} {sc['moto_tani']} を換算）", T.FS_SMALL, color=T.SUB))
        # 良品と不良は1行に並べる（960×768 でも、カードの下の操作を送らずに見せるため）
        body += [ft.Row([ft.Container(C.kv_row("良品", sc["ryouhin"], unit=tani), expand=1),
                         ft.Container(C.kv_row("不良", sc["furyou"], unit=tani, color=T.RED if sc["furyou"] else None),
                                      expand=1)], spacing=20),
                 C.kv_row("残り", sc["nokori"], unit=tani, size=26)]
        taishou = y.get("taishou") or []
        if len(taishou) > 1:
            body.append(C.txt("一緒に加工", T.FS_SMALL, color=T.SUB))
            body += [C.txt(f"{t['genpinhyo_no']}　{C.fmt_qty(t['suuryou'])}", T.FS_SUB) for t in taishou]
        # 状態はカードの大きな文字で出す（帯の右に同じ言葉を重ねない。DESIGN_NOTES 260）
        return C.state_card("作業", body, tone=tone, key="sc_work_card")

    def sc_shiji_rows(self) -> list[ft.Control]:
        """作業カードの製造指示の1行（作業時間の下）：番号と「急ぎ」・「在庫切れ」の小札、右に納期（過ぎていれば橙）。
        標準の左の情報欄・作業リストと同じ内容（DESIGN_NOTES 166・194）。指示の無いかんばんのロットは「かんばん」と
        在庫切れの小札だけ。指示もかんばんの在庫切れも無いロットでは何も足さない。右の列は 320px なので1行に詰め、
        入らないとき（急ぎと在庫切れが両方付くなど）だけ折り返す。"""
        lot = self.y["lot"]
        sn = lot.get("seizou_shiji_no")
        badges = _isogi_badges({"yuusendo_kbn": lot.get("seizou_yuusendo_kbn"), "zaiko_kire": lot.get("zaiko_kire")})
        if not sn and not badges:
            return []
        if sn:
            okure = bool(lot.get("seizou_nouki_okure"))
            left = ft.Row([C.txt(sn, T.FS_SMALL, bold=True, no_wrap=True)] + badges, spacing=6, tight=True,
                          vertical_alignment=ft.CrossAxisAlignment.CENTER)
            parts = [left, C.txt(f"納期 {lot.get('seizou_nouki_bi') or '—'}", T.FS_SMALL, bold=True, no_wrap=True,
                                 color=T.ORANGE if okure else T.TEXT)]
        else:
            parts = [C.txt("かんばん", T.FS_SMALL, color=T.SUB), ft.Row(badges, spacing=6, tight=True)]
        return [ft.Row(parts, spacing=6, run_spacing=4, wrap=True, alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER, key="sc_shiji")]

    def sc_buttons(self) -> ft.Control | None:
        """大ボタンのすぐ下の丸ボタン1行：「中断する」（淡いオレンジ地）と「不良を記録」。押せない理由はボタンの中の2行目。
        中断中は「中断する」を出さない（再開は大ボタン。S6）。着手できないロットでは出さない（押すものが無い）。"""
        st = self.y["joutai"]
        if st == "CHAKUSHU_FUKA":
            return None
        w_ch, w_fr = self.sousa_riyuu("chuudan"), self.sousa_riyuu("furyou")
        row: list[ft.Control] = []
        if st != "CHUUDAN":
            row.append(C.button("中断する", self.chuudan, kind="danger", disabled=st != "SAGYOU_CHUU" or bool(w_ch),
                                sub=w_ch, expand=1, key="btn_chuudan"))
        row.append(C.button("不良を記録", self.furyou, disabled=st not in ACTIVE or bool(w_fr), sub=w_fr, expand=1,
                            icon=None if st != "CHUUDAN" else ft.Icons.REPORT_GMAILERRORRED, key="btn_furyou"))
        return ft.Row(row, spacing=T.GAP)

    def sc_tools(self) -> ft.Control:
        """左のカードの下の行：作業標準・その他（右の列から移し、960×768 でも全部の状態で見えるように）と、離して右端に
        「保留する」（作業者が戻せない操作。大ボタンのすぐ下に置かない）。"""
        horyuu = bool(self.y["lot"]["horyuu_flg"])
        return ft.Container(ft.Row([
            C.outline_button("作業標準", self.sagyou_hyoujun, icon=ft.Icons.MENU_BOOK_OUTLINED, width=150,
                             key="btn_hyoujun"),
            C.outline_button("その他", self.sonota, icon=ft.Icons.MORE_HORIZ, width=130, key="btn_sonota"),
            ft.Container(expand=True),
            C.button("保留する", self.horyuu, kind="danger", disabled=horyuu, sub="保留中です" if horyuu else None,
                     width=150, key="btn_horyuu"),
        ], spacing=T.GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER), border=T.border_top(),
            padding=ft.Padding.only(top=12))

    def sc_strip(self, left: list[ft.Control]) -> ft.Control:
        """要点の帯の下の白い行（戻る・工程の順路・見出し）。"""
        return ft.Container(ft.Row(left, spacing=14, vertical_alignment=ft.CrossAxisAlignment.CENTER), height=60,
                            bgcolor=T.SURFACE, padding=ft.Padding.symmetric(horizontal=12), border=T.border_bottom())

    def sc_back(self, text: str = "作業リスト", fn=None, key: str = "btn_back_list") -> ft.Control:
        return C.button(text, fn or self.to_list, kind="text", icon=ft.Icons.CHEVRON_LEFT, height=T.BTN_H,
                        width=40 + 17 * len(text) + 30, key=key, size=T.FS_BODY)

    def sc_layout(self, strip: list[ft.Control], left: ft.Control, right: list[ft.Control | None],
                  mid: ft.Control | None = None) -> ft.Control:
        """要点の帯 → 白い行 → 左の白いカード（＋中のカード）と右の列（幅 320。入らないときは送れる）。"""
        cols = [left] + ([mid] if mid is not None else []) + [
            ft.Container(ft.Column([c for c in right if c is not None], spacing=14, scroll=ft.ScrollMode.AUTO),
                         width=SC_RIGHT_W)]
        return ft.Column([
            self.sc_band(),
            self.sc_strip(strip),
            ft.Container(ft.Row(cols, spacing=16, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH),
                         expand=True, padding=16),
        ], spacing=0, expand=True)

    def sc_work(self) -> ft.Control:
        """要点の帯 → 白い行（作業リストへ戻る・工程の順路）→ 左：スキャンと部材のカード（下に作業標準・その他・保留する）、
        右：作業カード・斜めの大ボタン・中断する／不良を記録。"""
        strip: list[ft.Control] = [self.sc_back()]
        if self.route:
            strip.append(ft.Container(C.step_strip(self.route), expand=True, key="route_strip"))
        fuka = self.y["joutai"] == "CHAKUSHU_FUKA"
        # 着手できないロットの中身（次の製品の選択など）は長くなるので送れるようにする。それ以外は部材の行が送れる
        body = ft.Column(self.work_center(), spacing=10, expand=True, scroll=ft.ScrollMode.AUTO if fuka else None)
        left = ft.Container(ft.Column([body, self.sc_tools()], spacing=12, expand=True), expand=True,
                            **T.card_style(padding=ft.Padding.all(16)))
        return self.sc_layout(strip, left, [self.sc_work_card(), self.sc_main(), self.sc_buttons()])

    def draw_buttons(self) -> ft.Control:
        """右の列：主ボタン（開始 → 完了入力 → 再開。他の人の作業なら「作業に加わる」）、中断・不良、作業標準・その他、
        下に離して保留（作業者が戻せない操作。壊す操作の見た目）。押せないボタンはボタンの下に理由を出す。"""
        y = self.y
        st = y["joutai"]
        if st == "CHAKUSHU_FUKA":
            # 着手できない・工程完了のロットでは灰色の「開始」を残さない（次に押すものと取り違える）。中断・不良も出さない。
            # すること（作業リストに戻る・次の製品を選ぶ）は中央に出す（DESIGN_NOTES 266）
            main = None
        elif self.mi_sanka():   # 他の人が作業中：加わるまでは「作業に加わる」だけを主ボタンにする（DESIGN_NOTES 231）
            main = C.primary_button("作業に加わる", self.join, key="btn_join")
        elif st == "SAGYOU_CHUU":
            why = self.kanryou_riyuu()
            main = C.primary_button("完了入力", self.to_kanryou, disabled=bool(why), sub=why, key="btn_main")
        elif st == "CHUUDAN":
            main = C.primary_button("再開", self.saikai, key="btn_main")
        else:
            why = self.kaishi_riyuu()
            main = C.primary_button("開始", self.kaishi, disabled=bool(why), sub=why, key="btn_main")
        w_ch, w_fr = self.sousa_riyuu("chuudan"), self.sousa_riyuu("furyou")
        horyuu = bool(y["lot"]["horyuu_flg"])
        btns = [] if main is None else [
            main,
            C.outline_button("中断", self.chuudan, disabled=st != "SAGYOU_CHUU" or bool(w_ch), sub=w_ch,
                             key="btn_chuudan"),
            C.outline_button("不良", self.furyou, disabled=st not in ACTIVE or bool(w_fr), sub=w_fr, key="btn_furyou")]
        btns += [
            C.outline_button("作業標準", self.sagyou_hyoujun, key="btn_hyoujun"),
            C.outline_button("その他", self.sonota, key="btn_sonota"),
            ft.Container(expand=True),
            C.button("保留", self.horyuu, kind="danger", disabled=horyuu, sub="保留中です" if horyuu else None,
                     key="btn_horyuu"),
        ]
        return ft.Container(ft.Column(btns, spacing=T.GAP), width=RIGHT_W,
                            padding=ft.Padding.only(left=12, right=12, top=12, bottom=20), border=T.border_left())

    # ---- スキャン（作業画面） ----
    MI_SANKA_ERR = {"code": "SAGYOU_MI_SANKA", "level": "ERROR",
                    "message": "この作業に加わっていません。「作業に加わる」を押してから読んでください。"}

    async def on_scan_work(self, v: str):
        if self.scene != "work":   # 読んだ後に場面が変わった（完了入力など。見えない場面で記録しない。DESIGN_NOTES 269）
            self.ctx.log("scan-skip", self.scene, v)
            return
        v = v.strip()
        vu = v.upper()
        y = self.y
        self.scan_err = None
        self.betsu = None
        self.ng_hinmoku = None
        if LOT_NO.match(vu):
            if vu == self.no:
                self.last = {"kind": "info", "text": f"現品票 {vu} は表示中のロットです"}
            elif y["joutai"] in ACTIVE and self.jid():
                # 部材・一緒に加工・別のロットに分ける（別のロットを部材の誤りや今のロットの誤りとして出さない。DESIGN_NOTES 234）
                async def on_err(ge):
                    self.scan_err = ge.to_dict()

                h = await self.guarded(lambda: kj.scan_hantei(self.db, self.jid(), vu), on_error=on_err)
                kind = h["kind"] if h else None
                # 種類ごとに、この作業で受け付けるかを分ける（部材の無い工程で読んだ材料を、一緒に加工できる工程だからと
                # 「作業に加わっていません」にしない）
                taishou_ok = kind == "TAISHOU" and bool(y.get("taishou_tsuika_dekiru"))
                buzai_ok = kind == "BUZAI" and bool(y["buzai"])
                if (taishou_ok or buzai_ok) and self.mi_sanka():
                    self.scan_err = dict(self.MI_SANKA_ERR)
                elif taishou_ok:
                    await self.try_taishou(vu)
                    return
                elif buzai_ok:
                    await self.scan_buzai(vu)
                    return
                elif kind == "BUZAI":   # 部材の無い工程で材料（部材）を読んだ：開けないロットなので開くボタンは出さない
                    self.scan_err = {"code": "BUZAI_HITSUYOU_NASHI", "level": "WARN",
                                     "message": f"この工程では部材を使いません。読んだ現品票 {vu}"
                                                f"（{h['lot'].get('hinmoku_mei') or ''}）は部材です。"}
                    self.ctx.log("buzai-fuyou", vu)
                elif h and self.mi_sanka():   # 加わっていない人の作業を見ているだけなら、そのロットをすぐ開く
                    await self.open_lot(vu)
                    return
                elif h:
                    self.betsu = {"no": vu, "lot": h["lot"]}
                    self.ctx.log("betsu-lot", vu)
            else:
                await self.open_lot(vu)
                return
        elif any(w["sagyousha_cd"] == vu for w in await self.sagyousha_all()):
            name = next(w["sagyousha_mei"] for w in await self.sagyousha_all() if w["sagyousha_cd"] == vu)
            if self.jid():
                await self.add_worker(vu, join=vu == self.u.get("sagyousha_cd"))
                return
            if y["joutai"] != "KAISHI_MACHI":
                self.last = {"kind": "warn", "text": "着手できないロットには作業者を加えられません"}
            elif vu == self.u.get("sagyousha_cd"):
                self.last = {"kind": "info", "text": f"{name}さんは開始のときに作業者になります"}
            else:   # 開始の前に読んだ作業者は覚えておき、開始のときに加える
                self.mae_sagyousha[vu] = name
                self.last = {"kind": "ok", "text": f"作業者 {name} を開始のときに加えます"}
                self.ctx.log("sagyousha-mae", vu)
        elif vu in await self.souchi_cds():
            await self.scan_souchi(vu)
            return
        else:
            self.scan_err = {"code": "SCAN_FUMEI", "level": "ERROR",
                             "message": f"{vu} は見つかりません。現品票・作業者カード・装置のどれでもありません。"
                                        "番号を確かめて読み直してください。"}
            self.ctx.log("scan-fumei", vu)
        self.draw()

    async def try_taishou(self, no: str) -> bool:
        """作業中に同じ品目のロットを読んだら、一緒に加工するかを確かめる。品目が違えば False（部材などとして続ける）。"""
        from genpin.services.errors import GyoumuError

        try:
            r = await kj.taishou_kakunin(self.db, self.jid(), no)
        except GyoumuError as ge:
            if ge.code == "TAISHOU_HINMOKU_CHIGAI":
                return False
            # 読んだロットの誤りとわかるよう、頭に読んだ現品票番号を付け、そのロットを開けるようにする
            self.scan_err = ge.to_dict()
            if no not in self.scan_err["message"]:
                self.scan_err["message"] = f"読んだ現品票 {no}：{self.scan_err['message']}"
            self.scan_err["open_no"] = no
            self.ctx.log("taishou-ng", ge.code, no)
            self.draw()
            return True
        lot = r["lot"]

        async def go():
            async def on_err(ge):
                self.scan_err = ge.to_dict()

            t = await self.guarded(lambda: kj.taishou_tsuika(self.db, self.u["user_cd"], self.jid(), no,
                                                             sagyousha_cd=self.u.get("sagyousha_cd")), on_error=on_err)
            if t:
                self.ukeru(f"{no} を一緒に加工します",
                           sub=f"対象 {len(t['taishou'])} ロット　投入 {C.fmt_qty(t['tounyuu'])} {lot['tani']}")
                await self.reload()
                self.ctx.log("taishou", {"no": no, "taishou": [x["genpinhyo_no"] for x in t["taishou"]]})
            self.draw()

        C.confirm_dialog(self.ctx, "一緒に加工する",
                         f"{no}（{_hin(lot)}　{C.fmt_qty(lot['suuryou'])} {lot['tani']}）をこの作業の対象に加えます。",
                         go, ok_text="加える")
        return True

    async def scan_souchi(self, cd: str):
        y = self.y
        if y["joutai"] != "KAISHI_MACHI":
            self.last = {"kind": "warn", "text": "装置は開始の前にスキャンします"}
            self.draw()
            return

        async def on_err(ge):
            self.scan_err = ge.to_dict()
            self.souchi = None

        r = await self.guarded(lambda: kj.souchi_scan(self.db, self.no, cd, self.u["kyoten_cd"],
                                                        y["koutei"]["koutei_group_step_id"]), on_error=on_err)
        if r:
            self.souchi = r
            self.ukeru(f"装置 {r['souchi_cd']}", sub=r["souchi_mei"])
        self.draw()
        if r:
            self.ctx.log("souchi", r["souchi_cd"])

    async def scan_buzai(self, no: str):
        async def on_err(ge):
            self.scan_err = ge.to_dict()
            if ge.code == "BUZAI_HINMOKU_CHIGAI":
                self.ng_hinmoku = ge.detail.get("hinmoku_id")
            self.ctx.log("buzai-ng", ge.code, no)

        r = await self.guarded(lambda: kj.buzai_scan(self.db, self.u["user_cd"], self.jid(), no,
                                                     sagyousha_cd=self.u.get("sagyousha_cd")), on_error=on_err)
        if r:
            b = r["buzai"]
            self.ukeru(f"{b['hinmoku_mei']} {_hin(b)}", sub=no)
            await self.reload()
        self.draw()
        if r:
            self.ctx.log("buzai", {"no": no, "status": r["status"], "suuryou": str(r["suuryou"]),
                                   "nokori_tensuu": r["nokori_tensuu"]})

    # ---- 操作 ----
    async def kaishi(self):
        if not self.u.get("sagyousha_cd"):
            self.ctx.notify("この利用者には作業者が登録されていません。利用者を切り替えてください", "error")
            return
        y = self.y

        async def on_err(ge):
            self.scan_err = ge.to_dict()
            self.draw()

        r = await self.guarded(lambda: kj.kaishi(
            self.db, self.u["user_cd"], genpinhyo_no=self.no, kyoten_cd=self.u["kyoten_cd"],
            sagyousha_cd=self.u["sagyousha_cd"], sagyouku_cd=self.u.get("sagyouku_cd"),
            souchi_cd=self.souchi["souchi_cd"] if self.souchi else None,
            koutei_group_step_id=y["koutei"]["koutei_group_step_id"], tanmatsu_torihiki_id=str(uuid.uuid4())),
            on_error=on_err)
        if r:
            self.souchi = None
            self.ukeru(f"開始しました（{r.get('chakushu_jikoku') or ''}）".replace("（）", ""))
            added = []
            for cd, name in list(self.mae_sagyousha.items()):   # 開始の前に読んだ作業者を加える
                if await self.guarded(lambda cd=cd: kj.sagyousha_tsuika(self.db, self.u["user_cd"],
                                                                        r["koutei_jisseki_id"], cd)):
                    added.append(name)
            self.mae_sagyousha = {}
            if added:
                self.last["sub"] = f"作業者 {'、'.join(added)} を加えました"
            await self.reload()
            self.draw()
            self.ctx.log("kaishi", {"no": self.no, "jisseki": r["koutei_jisseki_no"], "tsuika": added})

    async def add_worker(self, cd: str, join: bool = False):
        jid = self.jid()
        if not jid:
            return

        async def on_err(ge):
            self.scan_err = ge.to_dict()

        r = await self.guarded(lambda: kj.sagyousha_tsuika(self.db, self.u["user_cd"], jid, cd), on_error=on_err)
        if r:
            name = next((w["sagyousha_mei"] for w in r["sagyousha"] if w["sagyousha_cd"] == cd), cd)
            self.ukeru("作業に加わりました" if join else f"作業者 {name} を追加しました")
            await self.reload()
        self.draw()
        if r:
            self.ctx.log("sagyousha", cd)

    def chuudan(self):
        items = [{"value": c, "label": ja} for c, ja, _en in CODES["CHUUDAN_RIYUU_CD"]]

        async def go(code):
            r = await self.guarded(lambda: kj.chuudan(self.db, self.u["user_cd"], self.jid(), code,
                                                      sagyousha_cd=self.u.get("sagyousha_cd")))
            if r:
                teishi = r.get("souchi_teishi")   # 装置異常なら装置も停止にした（DESIGN_NOTES 179）
                self.ukeru(f"中断しました（{label('CHUUDAN_RIYUU_CD', code)}）"
                           + (f"　装置 {'、'.join(teishi)} を停止にしました" if teishi else ""), "warn")
                await self.reload()
                self.draw()
                self.ctx.log("chuudan", code)

        C.choice_dialog(self.ctx, "中断の理由", items, go)

    async def saikai(self):
        r = await self.guarded(lambda: kj.saikai(self.db, self.u["user_cd"], self.jid(),
                                                 sagyousha_cd=self.u.get("sagyousha_cd")))
        if r:
            fukki = r.get("souchi_fukki")
            self.ukeru("再開しました" + (f"　装置 {'、'.join(fukki)} を稼働に戻しました" if fukki else ""))
            await self.reload()
            self.draw()
            self.ctx.log("saikai")

    def horyuu(self):
        items = [{"value": c, "label": ja} for c, ja, _en in CODES["HORYUU_RIYUU_KBN"]]

        async def go(code):
            r = await self.guarded(lambda: kj.horyuu(self.db, self.u["user_cd"], self.no, code,
                                                     label("HORYUU_RIYUU_KBN", code)))
            if r:
                kaijo = C.jidou_kaijo_bun(r.get("jidou_kaijo"))
                if kaijo:
                    self.ctx.notify(f"現品票 {self.no} を保留にしました" + kaijo, "warn")
                    self.ctx.log("jidou-kaijo", {"no": self.no, "kaijo": len(r["jidou_kaijo"])})
                await self.reload()
                self.ukeru(f"保留にしました（{label('HORYUU_RIYUU_KBN', code)}）", "warn")
                self.draw()
                self.ctx.log("horyuu", code)

        def chosen(code):
            # 作業者は戻せない（解除は品質・訂正で班長が行う）ので、選んだ後に確かめる
            C.confirm_dialog(self.ctx, "保留にする",
                             f"現品票 {self.no} を保留にします（{label('HORYUU_RIYUU_KBN', code)}）。"
                             "保留にすると作業を続けられません。解除は「品質・訂正」で班長が行います。",
                             lambda: go(code), ok_text="保留にする", danger=True)

        C.choice_dialog(self.ctx, "保留の理由", items, chosen)

    async def sagyou_hyoujun(self):
        """ロットの品目×今の工程の作業標準（承認済の版）。手順を番号順に、管理のポイントを手順の下に出す。"""
        kt, lot = self.y["koutei"], self.y["lot"]
        title = f"作業標準　{kt['step_no']} {kt['koutei_mei']}"
        sh = await C.run_guarded(self.ctx, lambda: master.sagyou_hyoujun(self.db, lot["hinmoku_id"], kt["koutei_cd"]))
        if not sh:
            C.info_dialog(self.ctx, title, C.txt("この工程の作業標準は登録されていません", T.FS_BODY, color=T.SUB))
            return
        head = [ft.Row([C.txt(f"{sh['itm_cd']} {sh['sub1'] or ''}".strip() + f"　{sh['hinmoku_mei']}", T.FS_BODY, bold=True),
                        C.txt(f"版{sh['han']}", T.FS_SUB, color=T.SUB)]
                       + ([C.txt(f"標準 {C.fmt_qty(sh['hyoujun_jikan_fun'])} 分", T.FS_SUB, color=T.SUB)]
                          if sh["hyoujun_jikan_fun"] is not None else []),
                       spacing=14, wrap=True, vertical_alignment=ft.CrossAxisAlignment.END)]
        if sh["chuui_jikou"]:
            head.append(C.message_panel(sh["chuui_jikou"], "WARN"))
        rows = []
        for t in sh["tejun"]:
            body = [C.txt(t["tejun_naiyou"], T.FS_BODY)]
            if t["kanri_point"]:
                body.append(C.txt(t["kanri_point"], T.FS_SUB, color=T.SUB))
            rows.append(ft.Container(
                ft.Row([ft.Container(C.txt(str(t["tejun_no"]), T.FS_SUB, bold=True, color="#ffffff"), width=30, height=30,
                                     border_radius=15, bgcolor=T.PRIMARY, alignment=ft.Alignment.CENTER),
                        ft.Column(body, spacing=2, tight=True, expand=True)],
                       spacing=12, vertical_alignment=ft.CrossAxisAlignment.START),
                padding=ft.Padding.symmetric(vertical=8), border=T.border_bottom(), key=f"tejun_{t['tejun_no']}"))
        foot = [C.txt(f"作業標準書：{sh['bunsho_sanshou']}", T.FS_SMALL, color=T.SUB)] if sh["bunsho_sanshou"] else []
        C.info_dialog(self.ctx, title, ft.Column(head + [ft.Column(rows, spacing=0, tight=True)] + foot,
                                                 spacing=10, tight=True), width=640)
        self.ctx.log("sagyou_hyoujun", sh["itm_cd"], sh["koutei_cd"], sh["han"])

    def furyou(self):
        """作業中の不良（理由ごとに −／＋）。登録すると furyou_touroku で置き換える。"""
        y = self.y
        reasons = y["kanryou_nyuuryoku"]["furyou_riyuu"]
        counts = {r["code"]: int(_d(y["kanryou_nyuuryoku"]["furyou_touroku"].get(r["code"]))) for r in reasons}
        col = ft.Column(spacing=0, tight=True)
        total = C.txt("", T.FS_BODY, bold=True)

        def upd_total():
            total.value = f"合計 {sum(counts.values())}"
            try:
                total.update()
            except Exception:  # noqa: BLE001
                pass

        def redraw():
            col.controls = self.reason_rows(reasons, counts, on_change=upd_total, key="dlg")
            total.value = f"合計 {sum(counts.values())}"

        async def save():
            C.close_dialog(self.ctx)
            r = await self.guarded(lambda: kj.furyou_touroku(self.db, self.u["user_cd"], self.jid(), counts,
                                                             sagyousha_cd=self.u.get("sagyousha_cd")))
            if r:
                self.ukeru(f"不良を登録しました（合計 {C.fmt_qty(r['goukei'])}）")
                await self.reload()
                self.draw()
                self.ctx.log("furyou", {k: str(v) for k, v in r["furyou"].items()})

        redraw()
        dlg = ft.AlertDialog(
            modal=True, title=ft.Row([C.txt("不良の理由", T.FS_H2, bold=True, expand=True), total]),
            content=ft.Container(col, width=520),
            actions=[C.outline_button("やめる", lambda: C.close_dialog(self.ctx), width=140, key="dlg_cancel"),
                     C.primary_button("登録", save, width=160, height=T.BTN_H, key="dlg_ok")],
            shape=ft.RoundedRectangleBorder(radius=T.RADIUS), bgcolor=T.SURFACE,
            on_dismiss=lambda e: C.refocus_scan())   # 閉じたらスキャン欄にフォーカスを戻す
        self.ctx.page.show_dialog(dlg)

    def reason_rows(self, reasons: list[dict], counts: dict, *, on_change, key: str = "fr") -> list[ft.Control]:
        """不良理由の行（理由名、−、数、＋）。押すと数の文字だけを書き換え、on_change() を呼ぶ（行は作り直さない）。"""
        rows = []
        texts: dict[str, ft.Text] = {}

        def step(code, d):
            counts[code] = max(0, counts.get(code, 0) + d)
            n = counts[code]
            t = texts[code]
            t.value = str(n)
            t.color = T.TEXT if n else T.FAINT
            t.weight = ft.FontWeight.BOLD if n else None
            try:
                t.update()
            except Exception:  # noqa: BLE001
                pass
            on_change()

        for r in reasons:
            n = counts.get(r["code"], 0)
            texts[r["code"]] = C.txt(n, 28, bold=n > 0, color=T.TEXT if n else T.FAINT, align=ft.TextAlign.CENTER,
                                     key=f"{key}_n_{r['code']}")
            rows.append(ft.Container(ft.Row([
                C.txt(r["mei"], T.FS_BODY, expand=True),
                C.button("−", lambda c=r["code"]: step(c, -1), width=64, height=54, size=26, key=f"{key}_m_{r['code']}"),
                ft.Container(texts[r["code"]], width=56, alignment=ft.Alignment.CENTER),
                C.button("＋", lambda c=r["code"]: step(c, 1), width=64, height=54, size=24, key=f"{key}_p_{r['code']}"),
            ], spacing=14, vertical_alignment=ft.CrossAxisAlignment.CENTER), border=T.border_bottom(),
                padding=ft.Padding.symmetric(vertical=6)))
        return rows

    def sonota(self):
        """その他の操作。押せない項目には理由を2行目に出し、壊す操作（着手を取り消す）は区切って赤で最後に置く。"""
        st = self.y["joutai"]
        lot = self.y["lot"]
        active = st in ACTIVE
        butsuri = lot["butsuri_joutai_kbn"]
        idou_ng = butsuri not in ("WIP", "STOCK") or active

        def item(value, text, why=None, **kw):
            return {"value": value, "label": text, "disabled": bool(why), "sub": why, **kw}

        items = [
            item("worker", "作業者を追加", None if active else "開始の後にできます"),
            item("split", "一部だけ処理（分割）"),
            item("detail", "ロット詳細"),
            item("ikisaki", "行き先を変える", None if lot["koutei_joutai_kbn"] == "WAIT" else
                 ("作業中は変えられません" if active else "開始待ちのときだけ変えられます")),
            item("hikitsugi", "次の製品を変える", None if (self.y.get("hikitsugi") or {}).get("joutai") == "SUMI" else
                 "次の製品を選んで、まだ着手していないときだけ"),
            item("idou", "移動を登録", None if not idou_ng else
                 ("作業中は移動できません" if active else f"{label('BUTSURI_JOUTAI_KBN', butsuri)}のロットです")),
            # 加わっていない人は取り消せない（他の人の作業と部材の照合が消える。加われば取り消せる。DESIGN_NOTES 257）
            item("cancel", "着手を取り消す", ("作業に加わると押せます" if self.mi_sanka() else None) if active
                 else "作業中・中断中のときだけ", danger=True),
        ]
        C.choice_dialog(self.ctx, "その他", items, self.on_sonota)

    async def on_sonota(self, v):
        if v == "worker":
            names = {w["sagyousha_cd"] for w in (self.y.get("jisseki") or {}).get("sagyousha", [])}
            ws = [{"value": w["sagyousha_cd"], "label": w["sagyousha_mei"], "sub": f"{w['sagyousha_cd']}　{w['sagyouku_cd'] or ''}"}
                  for w in await self.sagyousha_all() if w["sagyousha_cd"] not in names]
            C.choice_dialog(self.ctx, "作業者を追加", ws, self.add_worker)
        elif v == "split":
            target = next((m for m in self.ctx.screens if getattr(m, "ROUTE", "") in ("/bunkatsu", "/bunkatsu-tougou",
                                                                                       "/lot-henkan")), None)
            if target:
                self.ctx.navigate(target.ROUTE, no=self.no)
            else:
                self.ctx.notify("分割・統合の画面はまだありません", "warn")
        elif v == "detail":
            await self.lot_detail(self.no)
        elif v == "ikisaki":
            await self.change_ikisaki()
        elif v == "hikitsugi":
            await self.change_hikitsugi()
        elif v == "idou":
            ko = self.y.get("koutei") or {}
            saki = ko.get("jisshi_kyoten_cd")
            if saki == self.y["lot"].get("shozai_kyoten_cd") and ko.get("step_shubetsu_kbn") == "INTERCO":
                self.to_idou(self.no, None, "HOUJINKAN")   # 法人間移動のステップは法人間の出荷で終える
            else:
                self.to_idou(self.no, saki if saki != self.y["lot"].get("shozai_kyoten_cd") else None)
        elif v == "cancel":
            me = self.u.get("sagyousha_cd")
            hoka = [w["sagyousha_mei"] for w in (self.y.get("jisseki") or {}).get("sagyousha", [])
                    if w["sagyousha_cd"] != me]
            msg = f"現品票 {self.no} の着手を取り消します。照合済みの部材と不良の数も無効になります。"
            if hoka:   # 一緒に作業している人の作業も消える（DESIGN_NOTES 257）
                msg += f"{'さん、'.join(hoka)}さんの作業も取り消されます。"
            C.confirm_dialog(self.ctx, "着手を取り消す", msg, self.torikeshi, ok_text="取り消す", danger=True)

    def to_idou(self, no: str, saki: str | None, kubun: str | None = None):
        """移動・出荷・受入の新規（出発を登録）を、このロットを積み、行き先を選んだ状態で開く。"""
        target = next((m for m in self.ctx.screens if getattr(m, "ROUTE", "") == "/idou"), None)
        if not target:
            self.ctx.notify("移動の画面がありません", "warn")
            return
        kw = {"tsumu": no}
        if saki:
            kw["saki"] = saki
        if kubun:
            kw["kubun_new"] = kubun
        self.ctx.navigate(target.ROUTE, **kw)

    async def change_ikisaki(self):
        """行き先を選び直す（待ちのロット。候補が複数あるときだけ。kj.ikisaki_kouho_shutoku → ikisaki_sentaku）。"""
        r = await self.guarded(lambda: kj.ikisaki_kouho_shutoku(self.db, self.no))
        if not r:
            return
        kouho = r["kouho"]
        if len(kouho) < 2:
            self.ctx.notify("ほかに選べる行き先はありません", "warn")
            return
        cur = r["genzai"]["koutei_group_step_id"]
        items = [{"value": str(i), "label": f"{c['step_no']} {c['koutei_mei']}",
                  "sub": f"{c['koutei_group_mei']}　{c['jisshi_kyoten_mei']}"
                         + ("　特別工程" if c["seni_shubetsu_kbn"] == "SPECIAL" else ""),
                  "trailing": "いま" if c["koutei_group_step_id"] == cur else None,
                  "disabled": c["koutei_group_step_id"] == cur} for i, c in enumerate(kouho)]

        async def chosen(v):
            c = kouho[int(v)]
            r2 = await self.guarded(lambda: kj.ikisaki_sentaku(self.db, self.u["user_cd"], self.no,
                                                               c["bop_shiyou_kasho_id"], c["koutei_group_step_id"]))
            if r2:
                self.ctx.log("ikisaki", {"no": self.no, "koutei": c["koutei_mei"]})
                self.ctx.notify(f"{self.no} の行き先を「{c['koutei_mei']}」にしました")
                self.last = None
                await self.reload()
                self.draw()

        C.choice_dialog(self.ctx, "行き先を変える", items, chosen)

    async def change_hikitsugi(self):
        """次の製品を選び直す・未定に戻す（引き継いだ直後で、まだ着手も移動もしていないロット。kj.hikitsugi・
        kj.hikitsugi_torikeshi）。"""
        r = await self.guarded(lambda: kj.hikitsugi_kouho(self.db, self.no))
        if not r or r["joutai"] != "SUMI":
            self.ctx.notify("次の製品を変えられるのは、引き継いでまだ着手していないロットだけです", "warn")
            return
        kouho = r["kouho"]
        for c in kouho:   # いまの製品の指示はいま充てている指示（選び直しの既定）
            if c["genzai"]:
                self.hk_shiji[(self.no, c["seihin_bop_id"])] = r.get("seizou_shiji_no") or ""

        def shiji_sub(c):
            if not c.get("shiji"):
                return ""
            sn = self.shiji_of(self.no, c)
            return f"　製造指示 {sn}" if sn else "　製造指示なし"

        # いまの製品は、充てる製造指示を選び直すときだけ選べる（指示の候補があるとき）
        items = [{"value": str(i), "label": c["hinmoku_mei"] + ("（製造指示を変える）" if c["genzai"] and c.get("shiji") else ""),
                  "sub": f"{_hin(c)}　最初の工程 {c['step_no']} {c['koutei_mei']}　{c['jisshi_kyoten_mei']}" + shiji_sub(c),
                  "trailing": "いま" if c["genzai"] else None, "disabled": c["genzai"] and not c.get("shiji")}
                 for i, c in enumerate(kouho)]
        items.append({"value": "mitei", "label": "未定に戻す", "sub": "在庫に戻し、次の製品待ちにします"})

        async def chosen(v):
            if v != "mitei":
                c = kouho[int(v)]
                if c["genzai"]:
                    self.pick_hk_shiji(self.no, c, c["seihin_bop_id"])
                else:
                    await self.select_hikitsugi(self.no, c)
                return
            r2 = await self.guarded(lambda: kj.hikitsugi_torikeshi(self.db, self.u["user_cd"], self.no))
            if r2:
                self.ctx.log("hikitsugi", {"no": self.no, "seihin": None})
                self.ctx.notify(f"{self.no} の次の製品を未定に戻しました")
                self.last = None
                await self.reload()
                self.draw()

        C.choice_dialog(self.ctx, "次の製品を変える", items, chosen)

    def shiji_of(self, no: str, c: dict) -> str:
        """候補 c に充てる製造指示の番号（"" は指示なし）。選び直したもの → 開いたときの指示 → 既定（残りが足りる先頭）。"""
        k = (no, c["seihin_bop_id"])
        if k in self.hk_shiji:
            return self.hk_shiji[k]
        p = self.shiji_param
        if p and any(s["seizou_shiji_no"] == p and (s["tariru"] or s["genzai"]) for s in c.get("shiji") or []):
            return p
        return c.get("shiji_kitei") or ""

    def pick_hk_shiji(self, no: str, c: dict, chosen: int | None):
        """候補に充てる製造指示を選ぶ（優先度→納期の順。残りが足りないものは選べない）。選んだ製品ならすぐ引き継ぎ直す。"""
        cur = self.shiji_of(no, c)
        items = [{"value": s["seizou_shiji_no"], "label": s["seizou_shiji_no"],
                  "sub": f"納期 {s['nouki_bi']}　残り {C.fmt_qty(s['nokori'])} {s['tani']}"
                         + ("　急ぎ" if s["yuusendo_kbn"] == "HIGH" else "") + ("" if s["tariru"] else "　足りません"),
                  "trailing": "いま" if s["seizou_shiji_no"] == cur else None,
                  "disabled": not s["tariru"]} for s in c.get("shiji") or []]
        items.append({"value": "", "label": "指示なし", "trailing": "いま" if not cur else None})

        async def picked(v):
            self.hk_shiji[(no, c["seihin_bop_id"])] = v or ""
            self.ctx.log("hikitsugi-shiji", {"no": no, "seihin": c["itm_cd"], "shiji": v or None})
            if c["seihin_bop_id"] == chosen or (self.scene == "work" and c.get("genzai")):
                await self.select_hikitsugi(no, c, force=True)
            else:
                self.draw()

        C.choice_dialog(self.ctx, f"{c['hinmoku_mei']} に充てる製造指示", items, picked)

    def hikitsugi_block(self, no: str, hk: dict, chosen: int | None, key: str) -> list[ft.Control]:
        """次の製品の選択ボタン（2つずつの行）と、その下の充てる製造指示（候補に指示があるとき）。不合格・保留中なら選べず、
        理由を出す。"""
        ok = not hk.get("errors")
        out: list[ft.Control] = [C.txt("次の製品を選んでください（決まるまで在庫に置きます）", T.FS_SMALL, color=T.SUB,
                                       bold=True)]
        btns = []
        for c in hk["kouho"]:
            b = C.button(c["hinmoku_mei"], (lambda c=c: self.select_hikitsugi(no, c)), disabled=not ok,
                         selected=c["seihin_bop_id"] == chosen, expand=True, height=T.BTN_H_MAIN,
                         sub=f"{_hin(c)}　最初の工程 {c['step_no']} {c['koutei_mei']}"
                             + (f"（{c['jisshi_kyoten_mei']}）" if c["idou_hitsuyou"] else ""),
                         key=f"hk_{key}_{c['seihin_bop_id']}")
            if c.get("shiji"):
                sn = self.shiji_of(no, c)
                s = next((x for x in c["shiji"] if x["seizou_shiji_no"] == sn), None)
                b = ft.Column([b, C.button(f"製造指示 {sn}　納期 {s['nouki_bi'][5:].replace('-', '/')}" if s else "製造指示なし",
                                           (lambda c=c: self.pick_hk_shiji(no, c, chosen)), kind="text", height=44,
                                           size=T.FS_SUB, icon=ft.Icons.ASSIGNMENT_OUTLINED, disabled=not ok,
                                           key=f"hks_{key}_{c['seihin_bop_id']}")],
                              spacing=2, tight=True, expand=True)
            btns.append(b)
        for i in range(0, len(btns), 2):
            row: list[ft.Control] = btns[i:i + 2]
            if len(row) == 1 and len(btns) > 1:
                row.append(ft.Container(expand=True))
            # 片方だけに製造指示の行が付くと高さが変わるので、上端をそろえる
            out.append(ft.Row(row, spacing=T.GAP, vertical_alignment=ft.CrossAxisAlignment.START))
        if not ok:
            out.append(C.error_to_panel(hk["errors"][0]))
        return out

    async def select_hikitsugi(self, no: str, c: dict, force: bool = False):
        """次の製品を選ぶ（kj.hikitsugi。充てる製造指示も渡す）。作業画面なら読み直して、その製品の最初の工程の開始待ちを出す。"""
        if self.scene == "result" and self.hikitsugi_sel.get(no) == c["seihin_bop_id"] and not force:
            return
        sn = self.shiji_of(no, c) if c.get("shiji") else ""
        r = await self.guarded(lambda: kj.hikitsugi(self.db, self.u["user_cd"], no, c["seihin_bop_id"],
                                                    seizou_shiji_no=sn or None))
        if not r:
            return
        self.hikitsugi_sel[no] = c["seihin_bop_id"]
        self.hk_shiji[(no, c["seihin_bop_id"])] = sn
        self.ctx.log("hikitsugi", {"no": no, "seihin": c["itm_cd"], "koutei": c["koutei_mei"], "shiji": sn or None})
        self.ctx.notify(f"{no} の次の製品を「{c['hinmoku_mei']}」にしました" + (f"（製造指示 {sn}）" if sn else ""))
        if self.scene == "result":
            # 充てた指示の残りが変わるので、結果の候補を読み直す（同じ製品の他のロットの「足りる」を正しくする）
            await self.refresh_result_hikitsugi()
        if self.scene == "work" and no == self.no:
            self.last = None
            await self.reload()
            self.route = await self.load_route(self.y)
        self.draw()

    async def torikeshi(self):
        async def on_err(ge):
            self.scan_err, self.betsu = ge.to_dict(), None
            self.draw()

        r = await self.guarded(lambda: kj.chakushu_torikeshi(self.db, self.u["user_cd"], self.jid(),
                                                             sagyousha_cd=self.u.get("sagyousha_cd")), on_error=on_err)
        if r:
            self.ukeru("着手を取り消しました")
            await self.reload()
            self.draw()
            self.ctx.log("torikeshi", self.no)

    async def lot_detail(self, no: str):
        """ロット詳細（trace.node_shousai）：ロットの状態、受払、工程実績。内容はコンソールにも出す（動作確認用）。"""
        d = await self.guarded(lambda: trace.node_shousai(self.db, no))
        if not d:
            return
        lot = d["lot"]
        pairs = [("現品票", lot["genpinhyo_no"]), ("品目", f"{lot['hinmoku_mei']}　{_hin(lot)}"),
                 ("数量", f"{C.fmt_qty(lot['genzai_suuryou'])} {lot['tani']}"),
                 ("物理状態", label("BUTSURI_JOUTAI_KBN", lot["butsuri_joutai_kbn"])),
                 ("品質", label("HINSHITSU_JOUTAI_KBN", lot["hinshitsu_joutai_kbn"])),
                 ("保留", "保留中" if lot["horyuu_flg"] else "なし"),
                 ("所在", f"{lot['shozai_kyoten_cd']} {lot['shozai_kyoten_mei']}"
                          f"{('　' + lot['shozai_hokan_basho_mei']) if lot.get('shozai_hokan_basho_mei') else ''}")]
        if lot.get("seizou_shiji_no"):
            pairs.append(("製造指示", f"{lot['seizou_shiji_no']}　納期 {str(lot['seizou_nouki_bi'])[:10]}"))
        if lot.get("gaibu_shiji_no"):
            pairs.append(("外部指示番号", lot["gaibu_shiji_no"]))
        t = C.Table([("項目", 120), ("値", 3)], scroll=False, row_height=40)
        t.set_rows([[k, v or "-"] for k, v in pairs])
        uk = C.Table([("日時", 150), ("区分", 1), ("増減", 90, "right"), ("発生元", 2)], scroll=False, row_height=40)
        uk.set_rows([[C.fmt_dt(u["hassei_nichiji"], fmt="%m-%d %H:%M"), label("UKEHARAI_KBN", u["ukeharai_kbn"]),
                      C.fmt_qty(u["zougen_suuryou"]), label("HASSEIMOTO_SHUBETSU_KBN", u["hasseimoto_shubetsu_kbn"])]
                     for u in d["ukeharai"]], empty_text="受払はありません")
        js = C.Table([("工程実績", 190), ("工程", 2), ("状態", 70), ("良品", 70, "right"), ("不良", 60, "right"),
                      ("作業者", 2)], scroll=False, row_height=40)
        js.set_rows([[j["koutei_jisseki_no"], f"{j['step_no']} {j['koutei_mei']}"
                      + ("（部材）" if j["yakuwari_kbn"] == "MATERIAL" else ""),
                      label("T_KOUTEI_JISSEKI.JOUTAI_KBN", j["joutai_kbn"]), C.fmt_qty(j["ryouhin_suu"], blank=""),
                      C.fmt_qty(j["furyou_suu"], blank=""), "、".join(j["sagyousha"])] for j in d["koutei_jisseki"]],
                    empty_text="工程実績はありません")
        self.ctx.log("lot-detail", {"no": no, "suuryou": str(lot["genzai_suuryou"]), "butsuri": lot["butsuri_joutai_kbn"],
                                    "hinshitsu": lot["hinshitsu_joutai_kbn"],
                                    "ukeharai": [[u["ukeharai_kbn"], str(u["zougen_suuryou"]), u["hasseimoto_shubetsu_kbn"]]
                                                 for u in d["ukeharai"]],
                                    "ukeharai_goukei": str(sum((_d(u["zougen_suuryou"]) for u in d["ukeharai"]), D0)),
                                    "jisseki": [[j["koutei_jisseki_no"], j["koutei_mei"], j["joutai_kbn"],
                                                 str(j["ryouhin_suu"]), str(j["furyou_suu"]), j["sagyousha"],
                                                 {k: str(v) for k, v in j["furyou"].items()}] for j in d["koutei_jisseki"]]})
        C.info_dialog(self.ctx, f"ロット詳細　{no}", ft.Column([
            t.control, C.txt("受払", T.FS_SUB, color=T.SUB, bold=True), uk.control,
            C.txt("工程実績", T.FS_SUB, color=T.SUB, bold=True), js.control], spacing=10, tight=True), width=760)

    # ------------------------------------------------------------------
    # 完了入力
    # ------------------------------------------------------------------
    def to_kanryou(self):
        kn = self.y["kanryou_nyuuryoku"]
        keys = [f"R:{r['rank_cd']}" for r in kn["ranks"]] if kn["mode"] == "RANK" else ["GOOD"]
        self.k = {"mode": kn["mode"], "keys": keys, "sel": keys[0], "vals": {k: "" for k in keys},
                  "reasons": kn["furyou_riyuu"],
                  "furyou": {r["code"]: int(_d(kn["furyou_touroku"].get(r["code"]))) for r in kn["furyou_riyuu"]}}
        self.k_err = None
        self.scene = "kanryou"
        self.draw()

    def k_label(self, key: str) -> str:
        return "良品" if key == "GOOD" else ("不良" if key == "NG" else f"ランク{key[2:]}")

    def k_sum(self) -> tuple[Decimal, Decimal, Decimal]:
        tounyuu = _d(self.y["shinchoku"]["tounyuu"])
        good = sum((_d(self.k["vals"][k]) for k in self.k["keys"]), D0)
        ng = Decimal(sum(self.k["furyou"].values()))
        return tounyuu, good + ng, tounyuu - good - ng

    def k_select(self, key: str):
        self.k["sel"] = key
        self.k_refresh(center=True)

    def k_key(self, code: str):
        sel = self.k["sel"]
        if sel == "NG":
            return
        self.k["vals"][sel] = C.Tenkey.apply(self.k["vals"][sel], code, 7)
        self.k_err = None
        self.k_value_update()
        self.k_refresh()

    def k_fill(self):
        sel = self.k["sel"]
        tounyuu, total, nokori = self.k_sum()
        cur = _d(self.k["vals"][sel])
        rest = nokori + cur
        if rest >= 0:
            self.k["vals"][sel] = format(rest.normalize(), "f") if rest != rest.to_integral_value() else str(int(rest))
        self.k_value_update()
        self.k_refresh()

    def k_value_update(self):
        t = self.k.get("value_text")
        if t is not None:
            v = self.k["vals"].get(self.k["sel"], "")
            t.value = C.fmt_qty(v) if v else ""
            try:
                t.update()
            except Exception:  # noqa: BLE001
                pass

    def k_refresh(self, center: bool = False):
        """完了入力の部分だけを描き直す（テンキーや −／＋ の部品は作り直さないので、続けて押しても取りこぼさない）。"""
        parts = [("left", self.k_left_content), ("right", self.k_right_content)]
        if center:
            parts.append(("center", self.k_center_content))
        for name, fn in parts:
            box = self.k.get(f"box_{name}")
            if box is None:
                continue
            box.content = fn()
            try:
                box.update()
            except Exception:  # noqa: BLE001
                pass

    def k_left_content(self) -> ft.Control:
        k = self.k
        items = []
        for key in k["keys"] + ["NG"]:
            v = str(sum(k["furyou"].values())) if key == "NG" else k["vals"][key]
            items.append(C.list_row(C.txt(self.k_label(key), T.FS_BODY + 1),
                                    subtitle="理由ごとに入れる" if key == "NG" else None,
                                    trailing=C.txt(C.fmt_qty(v) if v != "" else "—", 30 if v != "" else 24,
                                                   bold=v != "", color=T.TEXT if v != "" else T.SUB),
                                    selected=k["sel"] == key, on_click=lambda kk=key: self.k_select(kk), height=76,
                                    key=f"k_item_{key}", padding_h=16))
        return ft.Column(items, spacing=0)

    def k_center_content(self) -> ft.Control:
        k = self.k
        lot = self.y["lot"]
        tounyuu, total, nokori = self.k_sum()
        if k["sel"] == "NG":
            ng_total = C.txt(f"合計 {sum(k['furyou'].values())}", T.FS_BODY + 1, bold=True)

            def changed():
                ng_total.value = f"合計 {sum(k['furyou'].values())}"
                try:
                    ng_total.update()
                except Exception:  # noqa: BLE001
                    pass
                self.k_err = None
                self.k_refresh()

            body = ft.Column([
                ft.Row([C.txt("不良の理由", T.FS_BODY, bold=True, expand=True), ng_total]),
                ft.Column(self.reason_rows(k["reasons"], k["furyou"], on_change=changed, key="kr"), spacing=0),
            ], spacing=8, width=520, tight=True)
            k["value_text"] = None
        else:
            sel = k["sel"]
            rest = nokori + _d(k["vals"][sel])
            val = k["vals"][sel]
            k["value_text"] = C.txt(C.fmt_qty(val) if val else "", 40, bold=True, align=ft.TextAlign.RIGHT, expand=True,
                                    key="k_value")
            box = ft.Container(
                ft.Row([k["value_text"], ft.Container(width=2, height=40, bgcolor=T.TEXT),
                        C.txt(self.y["shinchoku"].get("tani") or lot.get("tani") or "", T.FS_SUB, color=T.SUB)],
                       spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                width=308, height=74, border=T.border_all(T.PRIMARY, 2), border_radius=T.RADIUS,
                padding=ft.Padding.symmetric(horizontal=14))
            body = ft.Column([
                C.outline_button(f"残り全部（{C.fmt_qty(max(rest, D0))}）を入れる", self.k_fill, width=308,
                                 disabled=rest <= 0, key="btn_fill"),
                ft.Column([C.txt(f"{self.k_label(sel)}の数", T.FS_BODY, bold=True, color=T.PRIMARY_DARK, key="k_value_label"),
                           box], spacing=4, tight=True),
                C.Tenkey(self.k_key).control,
            ], spacing=12, horizontal_alignment=ft.CrossAxisAlignment.CENTER, tight=True)
        items: list[ft.Control] = [body]
        if self.k_err:
            items.insert(0, C.error_to_panel(self.k_err))
        return ft.Column(items, spacing=12, horizontal_alignment=ft.CrossAxisAlignment.CENTER, scroll=ft.ScrollMode.AUTO)

    def k_right_content(self) -> ft.Control:
        tounyuu, total, nokori = self.k_sum()
        tani = self.y["shinchoku"].get("tani") or self.y["lot"].get("tani") or ""
        over = nokori < 0
        if C.is_smartcraft():
            return self.sc_k_right(tounyuu, total, nokori, tani)
        note: list[ft.Control] = []
        if over:
            note.append(C.txt("投入数を超えています", T.FS_SUB, color=T.RED, bold=True))
        elif nokori > 0:   # 押せない理由（残りを 0 にすると登録できる）
            note.append(C.txt(f"あと {C.fmt_qty(nokori)} を良品か不良に入れると登録できます", T.FS_SUB, color=T.SUB))
        return ft.Column([
            ft.Column([
                C.qty_line("投入", tounyuu, tani),
                C.qty_line("良品＋不良", total, tani),
                C.qty_line("残り", nokori, tani, big=True, color=T.RED if over else T.TEXT),
            ] + note, spacing=12),
            ft.Container(expand=True),
            C.outline_button("戻る", self.k_back, key="btn_k_back"),
            C.primary_button("完了を登録", self.k_touroku, disabled=nokori != 0, key="btn_touroku"),
        ], spacing=T.GAP)

    def sc_k_right(self, tounyuu, total, nokori, tani) -> ft.Control:
        """SmartCraft風の完了入力の右の列：出来高のカード、斜めの大ボタン「終了して登録」（押せない理由は中の2行目）、
        登録した後の訂正の先（この端末では取り消せない。S6 の終了前の確認）。"""
        over = nokori < 0
        why = "投入数を超えています" if over else (f"あと {C.fmt_qty(nokori)} を良品か不良に" if nokori > 0 else None)
        card = C.state_card("出来高", [
            C.kv_row("投入", tounyuu, unit=tani),
            C.kv_row("良品＋不良", total, unit=tani),
            C.kv_row("残り", nokori, unit=tani, size=26, color=T.RED if over else None),
        ], tone="run", state="作業中", key="sc_k_card")
        return ft.Column([
            card,
            C.slant_button(self.bn("touroku"), self.k_touroku, kind="finish", disabled=nokori != 0, sub=why,
                           key="btn_touroku", **SC_MAIN_SIZE),
            C.txt("登録した後の訂正は班長（品質・訂正）", T.FS_SMALL, color=T.SUB, key="k_teisei"),
        ], spacing=14, scroll=ft.ScrollMode.AUTO)

    def sc_kanryou(self) -> ft.Control:
        """SmartCraft風の完了入力（大ボタン「終了する」の先）：要点の帯を残し、左に入れる項目のカード、中にテンキー、
        右に出来高と「終了して登録」。テンキー・項目の key は標準と同じ。"""
        k = self.k
        k["box_left"] = ft.Container(self.k_left_content(), width=230, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                                     **T.card_style(padding=0))
        k["box_center"] = ft.Container(self.k_center_content(), expand=True, alignment=ft.Alignment.TOP_CENTER,
                                       **T.card_style(padding=ft.Padding.all(16)))
        k["box_right"] = ft.Container(self.k_right_content(), width=SC_RIGHT_W)
        strip = [self.sc_back("戻る", self.k_back, key="btn_k_back"),
                 C.txt("出来高を入れて終了", T.FS_H2, bold=True, color=T.PRIMARY_DARK, key="k_title")]
        return ft.Column([
            self.sc_band(),
            self.sc_strip(strip),
            ft.Container(ft.Row([k["box_left"], k["box_center"], k["box_right"]], spacing=16, expand=True,
                                vertical_alignment=ft.CrossAxisAlignment.STRETCH), expand=True, padding=16),
        ], spacing=0, expand=True)

    def draw_kanryou(self) -> ft.Control:
        if C.is_smartcraft():
            return self.sc_kanryou()
        y, k = self.y, self.k
        lot, kt = y["lot"], y["koutei"]
        head = ft.Container(ft.Row([
            C.txt(lot["genpinhyo_no"], T.FS_NO - 2, bold=True),
            C.txt(lot["hinmoku_mei"], T.FS_BODY), C.txt(_hin(lot), T.FS_SMALL, color=T.SUB),
            C.txt(f"{kt['step_no']} {kt['koutei_mei']}", T.FS_BODY),
        ], spacing=16, vertical_alignment=ft.CrossAxisAlignment.CENTER), height=60,
            padding=ft.Padding.symmetric(horizontal=20), border=T.border_bottom())
        k["box_left"] = ft.Container(self.k_left_content(), width=LEFT_W, border=T.border_right(), bgcolor=T.PANEL_BG)
        k["box_center"] = ft.Container(self.k_center_content(), expand=True, padding=ft.Padding.all(18),
                                       alignment=ft.Alignment.TOP_CENTER)
        k["box_right"] = ft.Container(self.k_right_content(), width=RIGHT_W,   # 下端から 20 空ける（画面の端に付けない）
                                      padding=ft.Padding.only(left=14, right=14, top=14, bottom=20),
                                      border=T.border_left())
        return ft.Column([head,
                          ft.Row([k["box_left"], k["box_center"], k["box_right"]], spacing=0, expand=True,
                                 vertical_alignment=ft.CrossAxisAlignment.STRETCH)], spacing=0, expand=True)

    async def k_back(self):
        await self.reload()
        self.scene = "work"
        self.draw()

    async def k_touroku(self):
        k = self.k
        furyou = {c: n for c, n in k["furyou"].items() if n}
        kw: dict = {"furyou": furyou}
        if k["mode"] == "RANK":
            kw["rank_suu"] = {key[2:]: str(_d(k["vals"][key])) for key in k["keys"]}
        else:
            kw["ryouhin_suu"] = str(_d(k["vals"]["GOOD"]))

        async def on_err(ge):
            self.k_err = ge.to_dict()
            self.k_refresh(center=True)

        before = self.y
        r = await self.guarded(lambda: kj.kanryou(self.db, self.u["user_cd"], self.jid(), **kw,
                                                  sagyousha_cd=self.u.get("sagyousha_cd")), on_error=on_err)
        if r:
            self.res, self.res_y = r, before
            self.ikisaki = {x["genpinhyo_no"]: x["ikisaki"]["kitei"]["koutei_group_step_id"]
                            for x in r["lots"] if x.get("ikisaki") and x["ikisaki"].get("kitei")}
            self.hikitsugi_sel = {}
            self.scene = "result"
            self.draw()
            self.ctx.log("kanryou", {"jisseki": r["koutei_jisseki"]["koutei_jisseki_no"],
                                     "kekka": {kk: (str(v) if not isinstance(v, dict) else {a: str(b) for a, b in v.items()})
                                               for kk, v in r["kekka"].items()},
                                     "lots": [[x["genpinhyo_no"], x["shutsuryoku_kbn"], x.get("rank_cd"), str(x["suuryou"])]
                                              for x in r["lots"]],
                                     "henkan": r["lot_henkan_nos"], "label": r["label_maisuu"]})

    # ------------------------------------------------------------------
    # 登録結果と行き先
    # ------------------------------------------------------------------
    def draw_result(self) -> ft.Control:
        r, y = self.res, self.res_y
        n = r.get("label_maisuu") or 0
        center: list[ft.Control] = [
            self.scan_field("scan_result", "次の現品票をスキャン", self.on_scan_list, self.kouho_lots).control,
        ]
        if self.list_err:
            center.append(C.error_to_panel(self.list_err))
        done = "終了しました" if C.is_smartcraft() else "登録しました"   # SmartCraft風は大ボタンの言葉（終了する）にそろえる
        center.append(C.status_line(f"{done}（新しいラベル {n}枚）" if n else done, "ok", size=T.FS_H2 - 2, wrap=True))
        if n:   # 現物に対する指示は案内が切でも出す（DESIGN_NOTES 235）
            center.append(C.status_line("「新」の付いたラベルを、分けた現物に付けてください", "warn", wrap=True,
                                        key="label_shiji"))
        # 見出し（この完了でできたロットと、それぞれの次の工程）
        center.append(ft.Container(ft.Row([
            ft.Container(C.txt("現品票と次の工程", T.FS_SMALL, color=T.SUB, bold=True), expand=True),
            ft.Container(C.txt("区分", T.FS_SMALL, color=T.SUB, bold=True), width=120),
            ft.Container(C.txt("数量", T.FS_SMALL, color=T.SUB, bold=True), width=90, alignment=ft.Alignment.CENTER_RIGHT),
        ]), bgcolor=T.HEAD_BG, border_radius=T.RADIUS, padding=ft.Padding.symmetric(horizontal=8, vertical=8)))
        rows: list[ft.Control] = []

        def saki(label: str, value: str) -> ft.Control:
            return ft.Row([C.badge(label, "neutral"), C.txt(value, T.FS_BODY, expand=True)], spacing=8,
                          vertical_alignment=ft.CrossAxisAlignment.CENTER)

        for x in r["lots"]:
            kind = {"GOOD": "良品", "NG": "不良"}.get(x["shutsuryoku_kbn"], f"ランク{x.get('rank_cd') or ''}")
            top = ft.Row([
                ft.Container(ft.Row([C.genpin_no(x["genpinhyo_no"], T.FS_BODY + 2)]
                                    + ([C.badge("新", "primary")] if x.get("shinki") else []), spacing=8,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER), expand=True),
                ft.Container(C.txt(kind, T.FS_BODY), width=120),
                ft.Container(C.txt(C.fmt_qty(x["suuryou"]), T.FS_BODY + 2), width=90, alignment=ft.Alignment.CENTER_RIGHT),
            ], vertical_alignment=ft.CrossAxisAlignment.CENTER)
            body: list[ft.Control] = [top]
            ik = x.get("ikisaki") or {}
            kouho = ik.get("kouho") or []
            chosen = self.ikisaki.get(x["genpinhyo_no"])
            cur = next((c for c in kouho if c["koutei_group_step_id"] == chosen), ik.get("kitei"))
            hk = ik.get("hikitsugi")
            if not kouho and hk and hk.get("kouho"):
                # 製品BOP の最後を終えた：次に作る製品を選ぶ（選ぶまで在庫。自動では進めない）
                sel = self.hikitsugi_sel.get(x["genpinhyo_no"])
                body += self.hikitsugi_block(x["genpinhyo_no"], hk, sel, x["genpinhyo_no"][-4:])
                cur = next((c for c in hk["kouho"] if c["seihin_bop_id"] == sel), None)
                if cur:
                    line = [ft.Container(saki("次の工程", f"{cur['step_no']} {cur['koutei_mei']}"), expand=True)]
                    if not cur.get("idou_hitsuyou"):
                        line.append(C.button("続けて着手", lambda no=x["genpinhyo_no"]: self.open_lot(no), width=150,
                                             height=T.BTN_H, icon=ft.Icons.PLAY_ARROW_ROUNDED,
                                             key=f"tsuzuki_{x['genpinhyo_no'][-4:]}"))
                    body.append(ft.Row(line, vertical_alignment=ft.CrossAxisAlignment.CENTER))
            elif kouho and len(kouho) > 1:
                body.append(C.txt("次の工程を選んでください", T.FS_SMALL, color=T.SUB, bold=True))
                btns = [C.button(c["koutei_mei"],
                                 lambda c=c, no=x["genpinhyo_no"]: self.select_ikisaki(no, c),
                                 selected=c["koutei_group_step_id"] == chosen, expand=True, height=50,
                                 key=f"ik_{x['genpinhyo_no'][-4:]}_{c['koutei_group_step_id']}") for c in kouho]
                body.append(ft.Row(btns, spacing=T.GAP))
            elif cur:
                line: list[ft.Control] = [ft.Container(saki("次の工程", f"{cur['step_no']} {cur['koutei_mei']}"), expand=True)]
                if not cur.get("idou_hitsuyou") and cur.get("step_shubetsu_kbn") != "INTERCO":
                    # 同じ拠点で続けて着手できる（スキャンし直さなくてよい）
                    line.append(C.button("続けて着手", lambda no=x["genpinhyo_no"]: self.open_lot(no), width=150, height=T.BTN_H,
                                         icon=ft.Icons.PLAY_ARROW_ROUNDED, key=f"tsuzuki_{x['genpinhyo_no'][-4:]}"))
                body.append(ft.Row(line, vertical_alignment=ft.CrossAxisAlignment.CENTER))
            elif ik.get("tomeoki"):
                body.append(saki("置き場所", f"{ik['tomeoki']}（処置は「品質・訂正」で決めます）"))
            elif not kouho:
                body.append(saki("次の工程", "なし（工程がすべて終わり、在庫になりました）"))
            if cur and cur.get("idou_hitsuyou"):
                body.append(ft.Row([
                    ft.Container(C.status_line(f"{cur['jisshi_kyoten_mei']}へ移動", "warn", size=T.FS_SUB + 1), expand=True),
                    C.button("移動を登録", lambda no=x["genpinhyo_no"], k=cur["jisshi_kyoten_cd"]: self.to_idou(no, k),
                             width=150, height=T.BTN_H, key=f"idou_{x['genpinhyo_no'][-4:]}"),
                ], vertical_alignment=ft.CrossAxisAlignment.CENTER))
            rows.append(ft.Container(ft.Column(body, spacing=6), border=T.border_bottom(),
                                     padding=ft.Padding.symmetric(vertical=10), key=f"res_{x['genpinhyo_no'][-4:]}"))
        center.append(ft.Column(rows, spacing=0, scroll=ft.ScrollMode.AUTO, expand=True))
        if C.is_smartcraft():
            return self.sc_result(center, n)
        right = ft.Container(ft.Column([
            C.primary_button("作業リストへ", self.to_list, key="btn_to_list"),
            C.outline_button("ラベル再印刷", self.reprint, disabled=not n, sub=None if n else "新しいラベルなし",
                             key="btn_reprint"),
            C.outline_button("ロット詳細", self.result_detail, key="btn_detail"),
            ft.Container(expand=True),
            self.machigai_control(),
        ], spacing=T.GAP), width=RIGHT_W, padding=ft.Padding.only(left=12, right=12, top=12, bottom=20),
            border=T.border_left(), bgcolor=T.PANEL_BG)
        return ft.Column([
            self.subbar(),
            ft.Row([self.draw_left(y, kekka=r["kekka"]),
                    ft.Container(ft.Column(center, spacing=12, expand=True), expand=True, padding=ft.Padding.all(16)),
                    right], spacing=0, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH),
        ], spacing=0, expand=True)

    def sc_result(self, center: list[ft.Control], n: int) -> ft.Control:
        """SmartCraft風の登録結果：要点の帯と「終了」の灰色の作業カードを残す。作業リストへ戻るのは左上の1つだけ
        （右の主ボタンと二重にしない）。右の列に再印刷・ロット詳細・完了の取消（まちがえたとき）。"""
        r = self.res
        kekka = r["kekka"]
        jj = r["koutei_jisseki"]
        tani = kekka.get("tani") or self.res_y["shinchoku"].get("tani") or self.res_y["lot"].get("tani") or ""
        body: list[ft.Control] = [
            C.txt("終了", 30, bold=True, color=T.SUB, key="sc_joutai"),
            ft.Row([C.txt("作業時間（時:分）", T.FS_SUB, color=T.SUB),
                    ft.Container(C.txt(C.fmt_hm(jj.get("keika_fun") or 0), 26, bold=True, no_wrap=True), expand=True,
                                 alignment=ft.Alignment.CENTER_RIGHT)], vertical_alignment=ft.CrossAxisAlignment.END),
            ft.Container(height=1, bgcolor=T.LINE, margin=ft.Margin.symmetric(vertical=4)),
            C.kv_row("投入", kekka["tounyuu"], unit=tani),
        ]
        if kekka.get("rank"):
            body += [C.kv_row(f"ランク{rk}", q, unit=tani) for rk, q in kekka["rank"].items()]
        else:
            body.append(C.kv_row("良品", kekka["ryouhin"], unit=tani))
        body.append(C.kv_row("不良", kekka["furyou"], unit=tani, color=T.RED if _d(kekka["furyou"]) else None))
        left = ft.Container(ft.Column(center, spacing=12, expand=True), expand=True,
                            **T.card_style(padding=ft.Padding.all(16)))
        return self.sc_layout([self.sc_back()], left, [
            C.state_card("作業", body, tone="neutral", state="終了", key="sc_work_card"),
            C.outline_button("ラベル再印刷", self.reprint, disabled=not n, sub=None if n else "新しいラベルなし",
                             icon=ft.Icons.PRINT_OUTLINED, key="btn_reprint"),
            C.outline_button("ロット詳細", self.result_detail, key="btn_detail"),
            self.machigai_control(),
        ])

    def machigai_control(self) -> ft.Control:
        """数を入れ間違えて登録したとき：品質・訂正の「完了の取消」をこのロットで開く。開けない利用者には頼む先を出す。"""
        hs = next((m for m in self.ctx.screens if getattr(m, "ROUTE", "") == "/hinshitsu"), None)
        if hs is None or not self.ctx.can_open(hs):
            return C.txt("まちがえたときは班長に訂正を頼んでください", T.FS_SMALL, color=T.SUB, key="machigai_txt")
        no = self.res["moto_lot"]["genpinhyo_no"]
        return C.outline_button("完了を取り消す", lambda: self.ctx.navigate(hs.ROUTE, tab=2, no=no),
                                sub="まちがえたとき（班長）", key="btn_machigai")

    async def refresh_result_hikitsugi(self):
        """登録結果のロットの次の製品の候補（製造指示の残り）を読み直す。"""
        for x in self.res["lots"]:
            ik = x.get("ikisaki") or {}
            if ik.get("hikitsugi"):
                r = await self.guarded(lambda no=x["genpinhyo_no"]: kj.hikitsugi_kouho(self.db, no))
                if r and r["kouho"]:
                    ik["hikitsugi"] = {k: r[k] for k in ("joutai", "kouho", "errors", "torikeshi_dekiru")}

    def result_detail(self):
        nos = [self.res["moto_lot"]["genpinhyo_no"]] + [x["genpinhyo_no"] for x in self.res["lots"]]
        seen = []
        for n in nos:
            if n not in seen:
                seen.append(n)
        C.choice_dialog(self.ctx, "ロット詳細", [{"value": n, "label": n} for n in seen], self.lot_detail)

    async def select_ikisaki(self, no: str, c: dict):
        if self.ikisaki.get(no) == c["koutei_group_step_id"]:
            return
        r = await self.guarded(lambda: kj.ikisaki_sentaku(self.db, self.u["user_cd"], no, c["bop_shiyou_kasho_id"],
                                                          c["koutei_group_step_id"]))
        if r:
            self.ikisaki[no] = c["koutei_group_step_id"]
            self.ctx.log("ikisaki", {"no": no, "koutei": r["ikisaki"]["koutei_mei"]})
            self.ctx.notify(f"{no} の行き先を「{r['ikisaki']['koutei_mei']}」にしました")
            self.draw()

    async def reprint(self):
        """新しいラベルを印刷し直す。印刷できた枚数だけを数え、できなかったものは欄の下の赤い面に出す（DESIGN_NOTES 267）。"""
        nos = [x["genpinhyo_no"] for x in self.res["lots"] if x.get("shinki")]
        ok, ng = [], []
        for no in nos:
            try:
                await genpinhyo.saihakkou(self.db, self.u["user_cd"], no, self.u["kyoten_cd"])
                ok.append(no)
            except GyoumuError as ge:
                ng.append((no, ge.message))
            except Exception as ex:  # noqa: BLE001
                self.ctx.log("error", f"saihakkou {no}: {type(ex).__name__}: {ex}")
                ng.append((no, f"{type(ex).__name__}: {ex}"))
        if ng:
            self.list_err = {"code": "SAIHAKKOU_NG", "level": "ERROR",
                             "message": f"ラベルを印刷できませんでした（{len(ng)}枚）。"
                                        + "　".join(f"{no}：{m}" for no, m in ng)}
        else:
            self.list_err = None
        if ok:
            self.ctx.notify(f"ラベルを{len(ok)}枚印刷しました")
        self.draw()
        self.ctx.log("reprint", {"ok": ok, "ng": [no for no, _m in ng]})


async def build(ctx, params: dict) -> ft.Control:
    s = Jisseki(ctx, params)
    # 経過の定期更新は、シェルが本文に載せた後（on_mount）に始める（載る前は alive() が False で止まる）
    s.root.data = {"on_mount": lambda: C.spawn(s.ticker)}
    await s.load_koutei_sel()   # 作業区ごとに覚えた工程の絞り込み（DESIGN_NOTES 233）
    await s.guarded(s.load_list)
    if s.start_no:
        await s.open_lot(s.start_no)
    s.draw()
    return s.root
