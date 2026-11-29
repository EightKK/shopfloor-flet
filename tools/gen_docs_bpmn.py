#!/usr/bin/env python3
"""業務フロー図（BPMN 2.0）を1つの定義から生成する。

    python3 tools/gen_docs_bpmn.py

出力（同じ座標で）:
  assets/docs/bpmn/<file>.bpmn          BPMN 2.0 XML（collaboration・process・laneSet・BPMNDiagram）
  assets/docs/bpmn/<id>.svg             アプリ表示用の SVG（NotoSansJP、marker なし、具体色）
  src/genpin/docs_data/bpmn_data.py     画面用のデータ（題名・説明・SVG のパスと大きさ・XML 本文）

検証: node tools/check_bpmn.mjs（bpmn-moddle で読み込み、警告・エラーが無いこと）
定義（FLOWS）の書き方:
  pools:    [dict(id, name, lanes=[(id, 名前, 高さ)] または None, height=レーン無しの高さ)]
  nodes:    [(id, 種類, 名前, プールid, レーンid または None, 列, 追加)]
            種類 = start / end / catch（中間・捕捉）/ user / service / xor
            追加 = dict(dy=縦のずれ, ev='message', lab='above'|'below'|'right')
  flows:    [(元, 先, ラベル, 追加)]  追加 = dict(r=経路, y=通り道の y, loff=(dx, dy))
            経路: auto / hv（横→縦）/ vh（縦→横）/ hvh（横→縦→横）/ u（下を回る。y 必須）/ n（上を回る。y 必須）
  messages: [(元, 先, ラベル, 追加)]  プール間の破線
"""
from __future__ import annotations

import json
import pprint
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))
from docs_svg import COLORS, INK, INK2, LINE, Svg, esc, tw, wrap  # noqa: E402

OUT_DIR = ROOT / "assets" / "docs" / "bpmn"
DATA_PY = ROOT / "src" / "genpin" / "docs_data" / "bpmn_data.py"

POOL_HEAD, LANE_HEAD = 34, 32
COL_W = 158
TASK_W, TASK_H = 136, 84
EV_R = 18
GW = 25            # ひし形の半分
POOL_GAP = 84
LEFT, TOP = 20, 20
X0 = LEFT + POOL_HEAD + LANE_HEAD + 14
TASK_FS, LABEL_FS, LANE_FS, POOL_FS = 14, 13, 14, 15
WARN: list[str] = []

# ---------------------------------------------------------------- 定義
FLOWS = [
    dict(
        id="flow1",
        file="genpin_flow1_houjinnai.bpmn",
        title="法人内の実行フロー",
        summary="現品票の発行から、着手時の検証、部材照合、完了、ロット変換、検査・保留の分岐、次の行き先までを、作業者・システム・班長／品質の3レーンで示す。",
        pools=[dict(id="P1", name="法人A 日本 マザー工場 JP1",
                    lanes=[("L1_W", "作業者", 150), ("L1_S", "システム", 160), ("L1_Q", "班長・品質", 150)])],
        nodes=[
            ("S1", "start", "仕掛を始める", "P1", "L1_W", 0, {}),
            ("T_hakkou", "user", "現品票を発行する\n（品目・製品BOP\nを指定）", "P1", "L1_W", 1, {}),
            ("T_scan", "user", "現品票・作業者・\n装置をスキャン", "P1", "L1_W", 2, {}),
            ("T_kenshou", "service", "着手時の検証\n（ステップ・拠点\n・装置・保留）", "P1", "L1_S", 3, {}),
            ("G_kenshou", "xor", "検証の結果", "P1", "L1_S", 4, {}),
            ("T_taisho", "user", "原因を確かめて\n対処する", "P1", "L1_Q", 4, {}),
            ("T_kaishi", "service", "着手を記録\n（工程実績を開始）", "P1", "L1_S", 5, {}),
            ("T_buzai", "user", "部材の現品票を\nスキャン", "P1", "L1_W", 6, {}),
            ("T_shougou", "service", "品目割当と照合\n（品目・数量）", "P1", "L1_S", 7, {}),
            ("T_kanryou", "user", "完了を入力\n（良品数・不良数）", "P1", "L1_W", 8, {}),
            ("G_hinmoku", "xor", "品目が変わるか", "P1", "L1_S", 9, {}),
            ("T_henkan", "service", "ロット変換を記録\n新しい現品票を発行", "P1", "L1_S", 10, {}),
            ("G_join", "xor", "", "P1", "L1_S", 11, {}),
            ("G_kensa", "xor", "検査の判定", "P1", "L1_Q", 12, {"lab": "below"}),
            ("T_horyuu", "user", "保留にして\n不適合を起票", "P1", "L1_Q", 13, {}),
            ("E_horyuu", "end", "保留\n（例外フローへ）", "P1", "L1_Q", 14, {}),
            ("G_ikisaki", "xor", "次の行き先", "P1", "L1_S", 13, {"lab": "below"}),
            ("T_tsugi", "service", "次ステップの\n待ちに入れる", "P1", "L1_S", 14, {}),
            ("E_tsugi", "end", "次の工程へ", "P1", "L1_S", 15, {}),
            ("T_idou", "user", "移動伝票を作り\n現物を運ぶ", "P1", "L1_W", 14, {}),
            ("E_idou", "end", "移動\n（拠点またぎへ）", "P1", "L1_W", 15, {}),
        ],
        flows=[
            ("S1", "T_hakkou", "", {}),
            ("T_hakkou", "T_scan", "", {}),
            ("T_scan", "T_kenshou", "", {}),
            ("T_kenshou", "G_kenshou", "", {}),
            ("G_kenshou", "T_kaishi", "OK", {}),
            ("G_kenshou", "T_taisho", "NG（班長へ）", {"loff": (6, 26)}),
            ("T_taisho", "T_scan", "スキャンし直す", {"r": "hv"}),
            ("T_kaishi", "T_buzai", "", {}),
            ("T_buzai", "T_shougou", "", {}),
            ("T_shougou", "T_kanryou", "", {}),
            ("T_kanryou", "G_hinmoku", "", {}),
            ("G_hinmoku", "T_henkan", "変わる", {}),
            ("G_hinmoku", "G_join", "変わらない", {"r": "u", "y": 60, "loff": (34, 0)}),
            ("T_henkan", "G_join", "", {}),
            ("G_join", "G_kensa", "", {"r": "vh"}),
            ("G_kensa", "T_horyuu", "不合格", {}),
            ("G_kensa", "G_ikisaki", "合格", {"r": "vh"}),
            ("T_horyuu", "E_horyuu", "", {}),
            ("G_ikisaki", "T_tsugi", "同じ拠点", {}),
            ("G_ikisaki", "T_idou", "移動が必要", {"r": "vh"}),
            ("T_tsugi", "E_tsugi", "", {}),
            ("T_idou", "E_idou", "", {}),
        ],
        messages=[],
    ),
    dict(
        id="flow2",
        file="genpin_flow2_kyoten_houjin.bpmn",
        title="拠点・法人をまたぐフロー",
        summary="法人A（日本）から外注先K社への無償支給（移動伝票。所有は法人Aのまま）と返送、法人Aの出荷から法人B（タイ）の受入、新しいロットと法人間ロット対応、後工程、出荷までを、3つのプールとメッセージフローで示す。",
        pools=[
            dict(id="PK", name="外注先 協力会社K社", lanes=[("LK", "外注先担当者", 190)]),
            dict(id="PA", name="法人A 日本", lanes=[("LA", "物流・倉庫", 150)]),
            dict(id="PB", name="法人B タイ TH1", lanes=[("LB_L", "物流・倉庫", 150), ("LB_M", "製造", 150)]),
        ],
        nodes=[
            ("A_start", "start", "前工程の完了\n（JP2 梱包）", "PA", "LA", 0, {}),
            ("A_idou", "user", "移動伝票を作る\n（移動先＝K社）", "PA", "LA", 1, {}),
            ("A_shuppatsu", "user", "出発を記録\n（輸送中・\n所在＝K社）", "PA", "LA", 2, {}),
            ("A_henso", "catch", "返送品が届く", "PA", "LA", 7, {"ev": "message"}),
            ("A_touchaku", "user", "到着を記録\n（所在＝JP2）", "PA", "LA", 8, {}),
            ("A_shukka", "user", "出荷を記録\n（出荷先＝法人B\n・輸送中）", "PA", "LA", 9, {}),
            ("A_end", "end", "出荷済み", "PA", "LA", 10, {}),
            ("K_start", "start", "支給品が届く", "PK", "LK", 3, {"ev": "message", "lab": "above"}),
            ("K_touchaku", "user", "到着を確認\n（預け在庫）", "PK", "LK", 4, {}),
            ("K_kakou", "user", "リード加工の\n着手・完了を入力", "PK", "LK", 5, {}),
            ("K_henso", "user", "法人Aへ返送\n（移動伝票）", "PK", "LK", 6, {}),
            ("K_end", "end", "返送済み", "PK", "LK", 7, {}),
            ("B_start", "start", "現品が届く", "PB", "LB_L", 10, {"ev": "message", "lab": "below"}),
            ("B_ukeire", "user", "受入を記録\n（相手伝票番号）", "PB", "LB_L", 11, {}),
            ("B_lot", "service", "新しいロットと\n現品票・法人間\nロット対応", "PB", "LB_L", 12, {}),
            ("B_atokoutei", "user", "後工程\n（組立・最終検査\n・梱包）", "PB", "LB_M", 13, {}),
            ("B_shukka", "user", "出荷を記録\n（顧客へ）", "PB", "LB_L", 14, {}),
            ("B_end", "end", "出荷済み", "PB", "LB_L", 15, {}),
        ],
        flows=[
            ("A_start", "A_idou", "", {}),
            ("A_idou", "A_shuppatsu", "", {}),
            ("A_shuppatsu", "A_henso", "", {}),
            ("A_henso", "A_touchaku", "", {}),
            ("A_touchaku", "A_shukka", "", {}),
            ("A_shukka", "A_end", "", {}),
            ("K_start", "K_touchaku", "", {}),
            ("K_touchaku", "K_kakou", "", {}),
            ("K_kakou", "K_henso", "", {}),
            ("K_henso", "K_end", "", {}),
            ("B_start", "B_ukeire", "", {}),
            ("B_ukeire", "B_lot", "", {}),
            ("B_lot", "B_atokoutei", "", {}),
            ("B_atokoutei", "B_shukka", "", {}),
            ("B_shukka", "B_end", "", {}),
        ],
        messages=[
            ("A_shuppatsu", "K_start", "現品（無償支給・所有は法人A）", {}),
            ("K_henso", "A_henso", "加工済みの現品", {}),
            ("A_shukka", "B_start", "現品・出荷情報（法人間）", {}),
        ],
    ),
    dict(
        id="flow3",
        file="genpin_flow3_reigai.bpmn",
        title="例外のフロー",
        summary="一部だけ処理するときの分割、保留から処置（リワーク・廃棄・特別採用）まで、完了の取消の3つを、それぞれのプールで示す。",
        pools=[
            dict(id="PX1", name="例外1 一部だけ処理する", lanes=[("X1_W", "作業者", 140), ("X1_S", "システム", 140)]),
            dict(id="PX2", name="例外2 保留と処置", lanes=[("X2_Q", "班長・品質", 150), ("X2_S", "システム", 230)]),
            dict(id="PX3", name="例外3 完了の取消", lanes=[("X3_W", "作業者", 140), ("X3_S", "システム", 150), ("X3_Q", "班長・品質", 150)]),
        ],
        nodes=[
            ("X1_start", "start", "一部だけ\n処理する", "PX1", "X1_W", 0, {}),
            ("X1_nyuuryoku", "user", "現品票をスキャン\n切り出す数量を\n入力", "PX1", "X1_W", 1, {}),
            ("X1_bunkatsu", "service", "分割を記録\n（元ロットは\n残量で継続）", "PX1", "X1_S", 2, {}),
            ("X1_hakkou", "service", "切り出し分の\n新しい現品票を\n発行", "PX1", "X1_S", 3, {}),
            ("X1_chakushu", "user", "新しい現品票を\n貼り、切り出し\n分で着手", "PX1", "X1_W", 4, {}),
            ("X1_end", "end", "工程実績入力へ", "PX1", "X1_W", 5, {}),

            ("X2_start", "start", "不合格・異常\nの発見", "PX2", "X2_Q", 0, {}),
            ("X2_horyuu", "user", "ロットを保留に\nする\n（保留置場へ）", "PX2", "X2_Q", 1, {}),
            ("X2_kiroku", "service", "保留を記録\n（着手を止める）", "PX2", "X2_S", 2, {}),
            ("X2_futekigou", "user", "不適合を起票し\n処置を決める", "PX2", "X2_Q", 3, {}),
            ("X2_shochi", "xor", "処置", "PX2", "X2_Q", 4, {}),
            ("X2_tokusai", "user", "特別採用を承認\n保留を解除", "PX2", "X2_Q", 5, {}),
            ("X2_tokusai_end", "end", "次の工程へ", "PX2", "X2_Q", 6, {}),
            ("X2_rework", "service", "戻り先・復帰先を\n設定、品質を\n未判定に戻す", "PX2", "X2_S", 5, {"dy": -52}),
            ("X2_rework_end", "end", "戻り先の工程へ", "PX2", "X2_S", 6, {"dy": -52}),
            ("X2_haiki", "service", "廃棄の受払を記録\n（ロットは廃棄）", "PX2", "X2_S", 5, {"dy": 56}),
            ("X2_haiki_end", "end", "廃棄済み", "PX2", "X2_S", 6, {"dy": 56}),

            ("X3_start", "start", "完了の入力を\n誤った", "PX3", "X3_W", 0, {}),
            ("X3_irai", "user", "班長に訂正を\n頼む", "PX3", "X3_W", 1, {}),
            ("X3_shiji", "user", "完了の取消を\n指示する", "PX3", "X3_Q", 2, {}),
            ("X3_kenshou", "service", "取り消せるか検証\n（後続での使用・\n数量の変化）", "PX3", "X3_S", 3, {}),
            ("X3_kahi", "xor", "取り消せるか", "PX3", "X3_S", 4, {}),
            ("X3_fuka_end", "end", "取り消せない\n（後続で使用済み）", "PX3", "X3_Q", 5, {}),
            ("X3_torikeshi", "service", "取消の変換と\n打ち消しの受払\nを記録", "PX3", "X3_S", 5, {}),
            ("X3_modosu", "service", "ロットを着手前\nの待ちに戻す", "PX3", "X3_S", 6, {}),
            ("X3_sainyuuryoku", "user", "正しい内容で\n完了を入力し直す", "PX3", "X3_W", 7, {}),
            ("X3_end", "end", "訂正済み", "PX3", "X3_W", 8, {}),
        ],
        flows=[
            ("X1_start", "X1_nyuuryoku", "", {}),
            ("X1_nyuuryoku", "X1_bunkatsu", "", {}),
            ("X1_bunkatsu", "X1_hakkou", "", {}),
            ("X1_hakkou", "X1_chakushu", "", {}),
            ("X1_chakushu", "X1_end", "", {}),

            ("X2_start", "X2_horyuu", "", {}),
            ("X2_horyuu", "X2_kiroku", "", {}),
            ("X2_kiroku", "X2_futekigou", "", {}),
            ("X2_futekigou", "X2_shochi", "", {}),
            ("X2_shochi", "X2_tokusai", "特別採用", {}),
            ("X2_shochi", "X2_rework", "リワーク", {"r": "vh"}),
            ("X2_shochi", "X2_haiki", "廃棄", {"r": "vh"}),
            ("X2_tokusai", "X2_tokusai_end", "", {}),
            ("X2_rework", "X2_rework_end", "", {}),
            ("X2_haiki", "X2_haiki_end", "", {}),

            ("X3_start", "X3_irai", "", {}),
            ("X3_irai", "X3_shiji", "", {}),
            ("X3_shiji", "X3_kenshou", "", {}),
            ("X3_kenshou", "X3_kahi", "", {}),
            ("X3_kahi", "X3_torikeshi", "はい", {}),
            ("X3_kahi", "X3_fuka_end", "いいえ", {"r": "vh"}),
            ("X3_torikeshi", "X3_modosu", "", {}),
            ("X3_modosu", "X3_sainyuuryoku", "", {}),
            ("X3_sainyuuryoku", "X3_end", "", {}),
        ],
        messages=[],
    ),
]

TAG = {"start": "startEvent", "end": "endEvent", "catch": "intermediateCatchEvent",
       "user": "userTask", "service": "serviceTask", "task": "task", "xor": "exclusiveGateway"}

# BPMN の記法の凡例（画面に表で出す）
NOTATION = [
    ("開始イベント", "細い線の円。フローの始まり。封筒の印はメッセージで始まることを示す。"),
    ("終了イベント", "太い線の円。フローの終わり。"),
    ("中間イベント（捕捉）", "二重の円。途中で届くのを待つ。封筒の印はメッセージ。"),
    ("タスク", "角丸の四角。人の印はユーザータスク（画面で行う作業）、歯車の印はサービスタスク（システムの処理）。"),
    ("排他ゲートウェイ", "ひし形に×。条件で道が1つに分かれる。合流にも使う。"),
    ("プール・レーン", "プールは参加者（法人・外注先など）、レーンはその中の担当。"),
    ("シーケンスフロー", "実線の矢印。プールの中の順序。"),
    ("メッセージフロー", "破線の矢印。プールの間の物や情報の受け渡し。"),
]


# ---------------------------------------------------------------- 配置
class N:
    def __init__(self, nid, kind, name, pool, lane, col, opt):
        self.id, self.kind, self.name, self.pool, self.lane, self.col, self.opt = nid, kind, name, pool, lane, col, opt
        self.cx = self.cy = 0.0

    @property
    def hw(self):
        return TASK_W / 2 if self.kind in ("user", "service", "task") else (GW if self.kind == "xor" else EV_R)

    @property
    def hh(self):
        return TASK_H / 2 if self.kind in ("user", "service", "task") else (GW if self.kind == "xor" else EV_R)

    @property
    def bounds(self):
        return (self.cx - self.hw, self.cy - self.hh, 2 * self.hw, 2 * self.hh)

    def left(self):
        return (self.cx - self.hw, self.cy)

    def right(self):
        return (self.cx + self.hw, self.cy)

    def top(self):
        return (self.cx, self.cy - self.hh)

    def bottom(self):
        return (self.cx, self.cy + self.hh)


def layout(flow):
    ncols = max(n[5] for n in flow["nodes"]) + 1
    width = (X0 - LEFT) + ncols * COL_W + 16
    pools, lanes = {}, {}
    y = TOP
    for p in flow["pools"]:
        h = sum(l[2] for l in p["lanes"]) if p.get("lanes") else p.get("height", 150)
        pools[p["id"]] = dict(p, x=LEFT, y=y, w=width, h=h)
        ly = y
        for lid, lname, lh in p.get("lanes") or []:
            lanes[lid] = dict(id=lid, name=lname, pool=p["id"], x=LEFT + POOL_HEAD, y=ly, w=width - POOL_HEAD, h=lh)
            ly += lh
        y += h + POOL_GAP
    total_h = y - POOL_GAP + TOP
    nodes = {}
    for t in flow["nodes"]:
        n = N(*t)
        n.cx = X0 + n.col * COL_W + COL_W / 2
        if n.lane:
            L = lanes[n.lane]
            n.cy = L["y"] + L["h"] / 2 + n.opt.get("dy", 0)
        else:
            P = pools[n.pool]
            n.cy = P["y"] + P["h"] / 2 + n.opt.get("dy", 0)
        nodes[n.id] = n
    return pools, lanes, nodes, LEFT + width + 20, total_h


def route(s: N, t: N, opt, lanes):
    r = opt.get("r", "auto")
    if r == "auto":
        if abs(s.cy - t.cy) < 0.5:
            r = "h"
        elif s.kind == "xor":
            r = "vh"
        elif abs(s.cx - t.cx) < 0.5:
            r = "v"
        else:
            r = "hvh"
    if r == "h":
        return [s.right(), t.left()] if t.cx > s.cx else [s.left(), t.right()]
    if r == "v":
        return [s.bottom(), t.top()] if t.cy > s.cy else [s.top(), t.bottom()]
    if r == "vh":
        p0 = s.bottom() if t.cy > s.cy else s.top()
        p2 = t.left() if t.cx > s.cx else t.right()
        if abs(s.cx - t.cx) < 0.5:
            return [p0, t.top() if t.cy > s.cy else t.bottom()]
        return [p0, (s.cx, t.cy), p2]
    if r == "hv":
        p0 = s.right() if t.cx > s.cx else s.left()
        p2 = t.top() if t.cy > s.cy else t.bottom()
        return [p0, (t.cx, s.cy), p2]
    if r == "hvh":
        p0, p3 = s.right(), t.left()
        mx = (p0[0] + p3[0]) / 2
        return [p0, (mx, s.cy), (mx, t.cy), p3]
    if r in ("u", "n"):
        dy = opt["y"] if r == "u" else -opt["y"]
        p0 = s.bottom() if r == "u" else s.top()
        p3 = t.bottom() if r == "u" else t.top()
        yy = s.cy + dy
        return [p0, (s.cx, yy), (t.cx, yy), p3]
    raise ValueError(r)


def msg_route(s: N, t: N, pools):
    ps, pt = pools[s.pool], pools[t.pool]
    if pt["y"] > ps["y"]:
        gy = (ps["y"] + ps["h"] + pt["y"]) / 2
        p0, p3 = s.bottom(), t.top()
    else:
        gy = (pt["y"] + pt["h"] + ps["y"]) / 2
        p0, p3 = s.top(), t.bottom()
    if abs(s.cx - t.cx) < 0.5:
        return [p0, p3], gy
    return [p0, (s.cx, gy), (t.cx, gy), p3], gy


def flow_label_pos(pts, s: N, label, opt):
    """ラベルの左下（text の基準点）。最初の線分の脇に置く。"""
    (x0, y0), (x1, y1) = pts[0], pts[1]
    if len(pts) == 3 and abs(pts[1][1] - pts[2][1]) < 0.5 and abs(x0 - x1) < 0.5:
        # 縦→横：横の線分（行き先側）の脇に置く
        (x0, y0), (x1, y1) = pts[1], pts[2]
    if abs(y0 - y1) < 0.5:          # 横
        x = min(x0, x1) + 8 if x1 > x0 else x1 + 8
        y = y0 - 7
    else:                           # 縦
        x = x0 + 7
        y = (y0 + 20) if y1 > y0 else (y0 - 8)
    dx, dy = opt.get("loff", (0, 0))
    return x + dx, y + dy


# ---------------------------------------------------------------- SVG
def draw_icon(s: Svg, n: N):
    x, y = n.cx - n.hw, n.cy - n.hh
    if n.kind == "user":
        s.circle(x + 14, y + 12, 3.6, fill="#ffffff", stroke=INK2, sw=1.2)
        s.add(f'<path d="M{x + 8:.1f} {y + 24:.1f} L{x + 8:.1f} {y + 21:.1f} Q{x + 8:.1f} {y + 17:.1f} {x + 14:.1f} {y + 17:.1f} '
              f'Q{x + 20:.1f} {y + 17:.1f} {x + 20:.1f} {y + 21:.1f} L{x + 20:.1f} {y + 24:.1f} Z" fill="#ffffff" stroke="{INK2}" stroke-width="1.2"/>')
    elif n.kind == "service":
        import math
        cx, cy = x + 14, y + 15
        for i in range(8):
            a = i * math.pi / 4
            s.line([(cx + 4.5 * math.cos(a), cy + 4.5 * math.sin(a)), (cx + 8 * math.cos(a), cy + 8 * math.sin(a))], stroke=INK2, sw=2.2)
        s.circle(cx, cy, 5.5, fill="#ffffff", stroke=INK2, sw=1.3)
        s.circle(cx, cy, 2.2, fill="#ffffff", stroke=INK2, sw=1.1)


def draw_envelope(s: Svg, cx, cy):
    s.rect(cx - 8, cy - 5.5, 16, 11, fill="#ffffff", stroke=INK, sw=1.2)
    s.line([(cx - 8, cy - 5.5), (cx, cy + 1), (cx + 8, cy - 5.5)], stroke=INK, sw=1.2)


def text_lines_fit(lines, size, avail, where):
    for ln in lines:
        if tw(ln, size) > avail:
            WARN.append(f"overflow {where}: {ln!r} {tw(ln, size):.0f}>{avail:.0f}")


def render_svg(flow, pools, lanes, nodes, W, H):
    s = Svg(W, H, flow["title"])
    # プール・レーン
    for p in pools.values():
        s.rect(p["x"], p["y"], p["w"], p["h"], fill="#ffffff", stroke=INK2, sw=1.4)
        s.rect(p["x"], p["y"], POOL_HEAD, p["h"], fill=COLORS["surface-2"], stroke=INK2, sw=1.4)
        s.vtext(p["x"] + POOL_HEAD / 2, p["y"] + p["h"] / 2, p["name"], POOL_FS, INK)
        if len(p["name"]) * POOL_FS * 1.12 > p["h"] - 8:
            WARN.append(f"pool name too long: {p['name']}")
    for L in lanes.values():
        s.rect(L["x"], L["y"], L["w"], L["h"], fill="none", stroke=LINE, sw=1.0)
        s.rect(L["x"], L["y"], LANE_HEAD, L["h"], fill="#fafbfc", stroke=LINE, sw=1.0)
        s.vtext(L["x"] + LANE_HEAD / 2, L["y"] + L["h"] / 2, L["name"], LANE_FS, INK2)
    # 線
    labels = []
    edges = []
    for i, (a, b, label, opt) in enumerate(flow["flows"]):
        pts = route(nodes[a], nodes[b], opt, lanes)
        s.arrow(pts, stroke=INK, sw=1.4, size=10)
        lp = flow_label_pos(pts, nodes[a], label, opt) if label else None
        if label:
            labels.append((lp, label))
        edges.append(("seq", f"Flow_{flow['id']}_{i + 1}", a, b, label, pts, lp))
    for i, (a, b, label, opt) in enumerate(flow["messages"]):
        pts, gy = msg_route(nodes[a], nodes[b], pools)
        s.circle(pts[0][0], pts[0][1] + (4 if pts[1][1] > pts[0][1] else -4), 4, fill="#ffffff", stroke=INK2, sw=1.2)
        p0 = (pts[0][0], pts[0][1] + (8 if pts[1][1] > pts[0][1] else -8))
        s.arrow([p0] + pts[1:], stroke=INK2, sw=1.3, dash="6 4", head="open", size=11)
        if len(pts) == 4:
            x0, x1 = pts[1][0], pts[2][0]
            lx = min(x0, x1) + 10
            lp = (lx, gy - 7)
        else:
            lp = (pts[0][0] + 8, (pts[0][1] + pts[1][1]) / 2)
        lp = (lp[0] + opt.get("loff", (0, 0))[0], lp[1] + opt.get("loff", (0, 0))[1])
        labels.append((lp, label))
        edges.append(("msg", f"MsgFlow_{flow['id']}_{i + 1}", a, b, label, pts, lp))
    # ノード
    for n in nodes.values():
        x, y, w, h = n.bounds
        if n.kind in ("user", "service", "task"):
            s.rect(x, y, w, h, fill="#ffffff", stroke=INK, sw=1.5, rx=9)
            draw_icon(s, n)
            lines = wrap(n.name, TASK_FS, w - 8)
            text_lines_fit(lines, TASK_FS, w - 8, n.id)
            if len(lines) > 3:
                WARN.append(f"too many lines {n.id}: {lines}")
            s.text_lines(n.cx, n.cy + 8, lines, TASK_FS, INK, lh=TASK_FS * 1.28)
        elif n.kind == "xor":
            s.polygon([(n.cx, n.cy - GW), (n.cx + GW, n.cy), (n.cx, n.cy + GW), (n.cx - GW, n.cy)],
                      fill="#ffffff", stroke=INK, sw=1.5)
            s.line([(n.cx - 8, n.cy - 8), (n.cx + 8, n.cy + 8)], stroke=INK, sw=2.6)
            s.line([(n.cx - 8, n.cy + 8), (n.cx + 8, n.cy - 8)], stroke=INK, sw=2.6)
            if n.name:
                lines = wrap(n.name, LABEL_FS, 120)
                if n.opt.get("lab") == "below":
                    s.text_lines(n.cx, n.cy + GW + 8 + LABEL_FS * 0.5 + (len(lines) - 1) * LABEL_FS * 0.65, lines, LABEL_FS, INK)
                else:
                    s.text_lines(n.cx, n.cy - GW - 10 - (len(lines) - 1) * LABEL_FS * 0.65, lines, LABEL_FS, INK)
        else:
            sw = {"start": 1.6, "end": 3.6, "catch": 1.4}[n.kind]
            s.circle(n.cx, n.cy, EV_R, fill="#ffffff", stroke=INK, sw=sw)
            if n.kind == "catch":
                s.circle(n.cx, n.cy, EV_R - 3.5, fill="#ffffff", stroke=INK, sw=1.4)
            if n.opt.get("ev") == "message":
                draw_envelope(s, n.cx, n.cy)
            lines = wrap(n.name, LABEL_FS, 128)
            text_lines_fit(lines, LABEL_FS, 140, n.id)
            if n.opt.get("lab") == "above":
                s.text_lines(n.cx, n.cy - EV_R - 10 - (len(lines) - 1) * LABEL_FS * 0.65, lines, LABEL_FS, INK)
            else:
                s.text_lines(n.cx, n.cy + EV_R + 8 + LABEL_FS * 0.5 + (len(lines) - 1) * LABEL_FS * 0.65, lines, LABEL_FS, INK)
    # ラベル（白い下地つき）
    for (x, y), label in labels:
        w = tw(label, LABEL_FS)
        s.rect(x - 3, y - LABEL_FS + 1, w + 6, LABEL_FS + 5, fill="#ffffff", stroke=None)
        s.text(x, y, label, LABEL_FS, INK)
    return s.render(), edges


# ---------------------------------------------------------------- BPMN XML
def label_bounds_for_node(n: N):
    lines = wrap(n.name, LABEL_FS, 128)
    w = max(tw(l, LABEL_FS) for l in lines) if lines else 0
    h = len(lines) * LABEL_FS * 1.3
    if n.kind == "xor":
        if n.opt.get("lab") == "below":
            return (n.cx - w / 2, n.cy + GW + 6, w, h)
        return (n.cx - w / 2, n.cy - GW - 8 - h, w, h)
    if n.opt.get("lab") == "above":
        return (n.cx - w / 2, n.cy - EV_R - 6 - h, w, h)
    return (n.cx - w / 2, n.cy + EV_R + 6, w, h)


def B(x, y, w, h):
    return f'<dc:Bounds x="{round(x)}" y="{round(y)}" width="{round(w)}" height="{round(h)}" />'


def plain(name: str) -> str:
    return name.replace("\n", "")


def render_bpmn(flow, pools, lanes, nodes, edges) -> str:
    fid = flow["id"]
    collab = f"Collaboration_{fid}"
    inc = {n: [] for n in nodes}
    out = {n: [] for n in nodes}
    for kind, eid, a, b, *_ in edges:
        if kind == "seq":
            out[a].append(eid)
            inc[b].append(eid)
    X = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" '
         'xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" '
         'xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" '
         'xmlns:di="http://www.omg.org/spec/DD/20100524/DI" '
         'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
         f'id="Definitions_{fid}" targetNamespace="http://bpmn.io/schema/bpmn" '
         'exporter="genpin tools/gen_docs_bpmn.py" exporterVersion="1.0">']
    X.append(f'  <bpmn:collaboration id="{collab}">')
    for p in flow["pools"]:
        X.append(f'    <bpmn:participant id="Participant_{p["id"]}" name="{esc(p["name"])}" processRef="Process_{p["id"]}" />')
    for kind, eid, a, b, label, pts, lp in edges:
        if kind == "msg":
            nm = f' name="{esc(label)}"' if label else ""
            X.append(f'    <bpmn:messageFlow id="{eid}"{nm} sourceRef="{a}" targetRef="{b}" />')
    X.append("  </bpmn:collaboration>")
    for p in flow["pools"]:
        pid = p["id"]
        X.append(f'  <bpmn:process id="Process_{pid}" name="{esc(p["name"])}" isExecutable="false">')
        if p.get("lanes"):
            X.append(f'    <bpmn:laneSet id="LaneSet_{pid}">')
            for lid, lname, _h in p["lanes"]:
                X.append(f'      <bpmn:lane id="Lane_{lid}" name="{esc(lname)}">')
                for n in nodes.values():
                    if n.lane == lid:
                        X.append(f"        <bpmn:flowNodeRef>{n.id}</bpmn:flowNodeRef>")
                X.append("      </bpmn:lane>")
            X.append("    </bpmn:laneSet>")
        for n in nodes.values():
            if n.pool != pid:
                continue
            tag = TAG[n.kind]
            nm = f' name="{esc(plain(n.name))}"' if n.name else ""
            X.append(f'    <bpmn:{tag} id="{n.id}"{nm}>')
            for e in inc[n.id]:
                X.append(f"      <bpmn:incoming>{e}</bpmn:incoming>")
            for e in out[n.id]:
                X.append(f"      <bpmn:outgoing>{e}</bpmn:outgoing>")
            if n.opt.get("ev") == "message":
                X.append(f'      <bpmn:messageEventDefinition id="MessageEventDefinition_{n.id}" />')
            X.append(f"    </bpmn:{tag}>")
        for kind, eid, a, b, label, pts, lp in edges:
            if kind == "seq" and nodes[a].pool == pid:
                nm = f' name="{esc(label)}"' if label else ""
                X.append(f'    <bpmn:sequenceFlow id="{eid}"{nm} sourceRef="{a}" targetRef="{b}" />')
        X.append("  </bpmn:process>")
    # 図
    X.append(f'  <bpmndi:BPMNDiagram id="BPMNDiagram_{fid}" name="{esc(flow["title"])}">')
    X.append(f'    <bpmndi:BPMNPlane id="BPMNPlane_{fid}" bpmnElement="{collab}">')
    for p in pools.values():
        X.append(f'      <bpmndi:BPMNShape id="Participant_{p["id"]}_di" bpmnElement="Participant_{p["id"]}" isHorizontal="true">')
        X.append(f'        {B(p["x"], p["y"], p["w"], p["h"])}')
        X.append("      </bpmndi:BPMNShape>")
    for L in lanes.values():
        X.append(f'      <bpmndi:BPMNShape id="Lane_{L["id"]}_di" bpmnElement="Lane_{L["id"]}" isHorizontal="true">')
        X.append(f'        {B(L["x"], L["y"], L["w"], L["h"])}')
        X.append("      </bpmndi:BPMNShape>")
    for n in nodes.values():
        extra = ' isMarkerVisible="true"' if n.kind == "xor" else ""
        X.append(f'      <bpmndi:BPMNShape id="{n.id}_di" bpmnElement="{n.id}"{extra}>')
        X.append(f"        {B(*n.bounds)}")
        if n.kind not in ("user", "service", "task") and n.name:
            X.append(f"        <bpmndi:BPMNLabel>{B(*label_bounds_for_node(n))}</bpmndi:BPMNLabel>")
        X.append("      </bpmndi:BPMNShape>")
    for kind, eid, a, b, label, pts, lp in edges:
        X.append(f'      <bpmndi:BPMNEdge id="{eid}_di" bpmnElement="{eid}">')
        for x, y in pts:
            X.append(f'        <di:waypoint x="{round(x)}" y="{round(y)}" />')
        if label:
            X.append(f"        <bpmndi:BPMNLabel>{B(lp[0], lp[1] - LABEL_FS, tw(label, LABEL_FS), LABEL_FS + 4)}</bpmndi:BPMNLabel>")
        X.append("      </bpmndi:BPMNEdge>")
    X.append("    </bpmndi:BPMNPlane>")
    X.append("  </bpmndi:BPMNDiagram>")
    X.append("</bpmn:definitions>")
    return "\n".join(X) + "\n"


def check_overlaps(flow, nodes):
    """ノード同士の重なりと、線がノードの中を通っていないかを簡易に確かめる。"""
    ns = list(nodes.values())
    for i, a in enumerate(ns):
        for b in ns[i + 1:]:
            ax, ay, aw, ah = a.bounds
            bx, by, bw, bh = b.bounds
            if ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah:
                WARN.append(f"{flow['id']}: overlap {a.id} {b.id}")


def check_edges(flow, nodes, edges):
    for kind, eid, a, b, label, pts, lp in edges:
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            for n in nodes.values():
                if n.id in (a, b):
                    continue
                x, y, w, h = n.bounds
                if abs(y0 - y1) < 0.5:   # horizontal
                    if y < y0 < y + h and min(x0, x1) < x + w and max(x0, x1) > x:
                        WARN.append(f"{flow['id']}: {eid} ({a}->{b}) crosses {n.id}")
                else:
                    if x < x0 < x + w and min(y0, y1) < y + h and max(y0, y1) > y:
                        WARN.append(f"{flow['id']}: {eid} ({a}->{b}) crosses {n.id}")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    data = []
    for flow in FLOWS:
        pools, lanes, nodes, W, H = layout(flow)
        check_overlaps(flow, nodes)
        svg, edges = render_svg(flow, pools, lanes, nodes, W, H)
        check_edges(flow, nodes, edges)
        xml = render_bpmn(flow, pools, lanes, nodes, edges)
        svg_name = f"{flow['id']}.svg"
        (OUT_DIR / svg_name).write_text(svg, encoding="utf-8")
        (OUT_DIR / flow["file"]).write_text(xml, encoding="utf-8")
        counts = {k: sum(1 for n in nodes.values() if n.kind == k) for k in TAG}
        data.append(dict(
            id=flow["id"], title=flow["title"], summary=flow["summary"],
            svg=f"docs/bpmn/{svg_name}", width=round(W), height=round(H),
            file_name=flow["file"], asset=f"docs/bpmn/{flow['file']}",
            pools=[p["name"] for p in flow["pools"]],
            lanes=[[l[1] for l in (p.get("lanes") or [])] for p in flow["pools"]],
            counts={k: v for k, v in counts.items() if v},
            sequence_flows=len(flow["flows"]), message_flows=len(flow["messages"]),
            xml=xml,
        ))
        print(f"wrote {flow['file']} / {svg_name}  {round(W)}x{round(H)}")
    DATA_PY.parent.mkdir(parents=True, exist_ok=True)
    DATA_PY.write_text(
        '"""業務フロー（BPMN 2.0）の画面用データ。tools/gen_docs_bpmn.py が生成。手で直さないこと。"""\n\n'
        f"NOTATION = {pprint.pformat(NOTATION, width=110)}\n\n"
        f"FLOWS = {pprint.pformat(data, width=110, sort_dicts=False)}\n",
        encoding="utf-8")
    print("wrote", DATA_PY.relative_to(ROOT))
    for w in WARN:
        print("WARN", w)
    if WARN:
        sys.exit(1)


if __name__ == "__main__":
    main()
