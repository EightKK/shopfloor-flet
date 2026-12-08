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
        summary="現品票の発行（製造指示・かんばんを選べる）から、着手時の検証（保留・装置の状態・使用期限を含む）、部材照合、完了、ロット変換、"
                "検査・保留の分岐、次の行き先までを、作業者・システム・班長／品質の3レーンで示す。製造指示とかんばんは flow6、"
                "使用期限・出荷前検査・装置の停止は flow7。",
        pools=[dict(id="P1", name="法人A 日本 マザー工場 JP1",
                    lanes=[("L1_W", "作業者", 150), ("L1_S", "システム", 160), ("L1_Q", "班長・品質", 150)])],
        nodes=[
            ("S1", "start", "仕掛を始める", "P1", "L1_W", 0, {}),
            ("T_hakkou", "user", "現品票を発行する\n（製品BOP・指示\n・かんばん）", "P1", "L1_W", 1, {}),
            ("T_scan", "user", "現品票・作業者・\n装置をスキャン", "P1", "L1_W", 2, {}),
            ("T_kenshou", "service", "着手時の検証\n（工程・装置・\n保留・使用期限）", "P1", "L1_S", 3, {}),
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
        summary="法人A（日本）から外注先K社への無償支給（移動伝票。所有は法人Aのまま）と返送、グループ法人（法人B）の注文を"
                "受注にして引当・出荷準備・倉庫のピッキングを経る出荷、法人Aの出荷確定から法人B（タイ）の受入（受入単価の入力）、"
                "新しいロットと法人間ロット対応、後工程、出荷までを、3つのプールとメッセージフローで示す。",
        pools=[
            dict(id="PK", name="外注先 協力会社K社", lanes=[("LK", "外注先担当者", 190)]),
            dict(id="PA", name="法人A 日本", lanes=[("LA", "物流・倉庫", 220), ("LA_E", "営業", 150)]),
            dict(id="PB", name="法人B タイ TH1", lanes=[("LB_L", "物流・倉庫", 150), ("LB_M", "製造", 150)]),
        ],
        nodes=[
            ("A_start", "start", "前工程の完了\n（JP2 梱包）", "PA", "LA", 0, {}),
            ("A_idou", "user", "移動伝票を作る\n（移動先＝K社）", "PA", "LA", 1, {}),
            ("A_shuppatsu", "user", "出発を記録\n（輸送中・\n所在＝K社）", "PA", "LA", 2, {}),
            ("A_henso", "catch", "返送品が届く", "PA", "LA", 7, {"ev": "message"}),
            ("A_touchaku", "user", "到着を記録\n（所在＝JP2）", "PA", "LA", 8, {}),
            ("A_join", "xor", "", "PA", "LA", 9, {}),
            ("A_shukka", "user", "出荷を確定\n（出荷先＝法人B\n・輸送中）", "PA", "LA", 10, {}),
            ("A_end", "end", "出荷済み", "PA", "LA", 11, {}),
            ("E_start", "start", "法人Bから\n注文が届く", "PA", "LA_E", 3, {"ev": "message"}),
            ("E_juchu", "user", "受注を登録\n（受注先＝\nグループ法人B）", "PA", "LA_E", 4, {}),
            ("E_junbi", "user", "引当・\n出荷準備", "PA", "LA_E", 5, {}),
            ("A_picking", "user", "ピッキング\n（倉庫＞\n出荷準備）", "PA", "LA", 6, {"dy": 62}),
            ("K_start", "start", "支給品が届く", "PK", "LK", 3, {"ev": "message", "lab": "above"}),
            ("K_touchaku", "user", "到着を確認\n（預け在庫）", "PK", "LK", 4, {}),
            ("K_kakou", "user", "リード加工の\n着手・完了を入力", "PK", "LK", 5, {}),
            ("K_henso", "user", "法人Aへ返送\n（移動伝票）", "PK", "LK", 6, {}),
            ("K_end", "end", "返送済み", "PK", "LK", 7, {}),
            ("B_start", "start", "現品が届く", "PB", "LB_L", 11, {"ev": "message", "lab": "below"}),
            ("B_ukeire", "user", "受入を記録\n（相手伝票番号・\n受入単価）", "PB", "LB_L", 12, {}),
            ("B_lot", "service", "新しいロットと\n現品票・法人間\nロット対応", "PB", "LB_L", 13, {}),
            ("B_atokoutei", "user", "後工程\n（組立・最終検査\n・梱包）", "PB", "LB_M", 14, {}),
            ("B_shukka", "user", "出荷を記録\n（顧客へ）", "PB", "LB_L", 15, {}),
            ("B_end", "end", "出荷済み", "PB", "LB_L", 16, {}),
        ],
        flows=[
            ("A_start", "A_idou", "", {}),
            ("A_idou", "A_shuppatsu", "", {}),
            ("A_shuppatsu", "A_henso", "", {}),
            ("A_henso", "A_touchaku", "", {}),
            ("A_touchaku", "A_join", "", {}),
            ("A_join", "A_shukka", "", {}),
            ("A_shukka", "A_end", "", {}),
            ("E_start", "E_juchu", "", {}),
            ("E_juchu", "E_junbi", "", {}),
            ("E_junbi", "A_picking", "", {}),
            ("A_picking", "A_join", "受注の出荷", {"r": "u", "y": 70, "loff": (60, 0)}),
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
        summary="一部だけ処理するときの分割、保留から処置（リワーク・廃棄・特別採用）まで、完了の取消の3つを、それぞれのプールで示す。"
                "作業中に保留になったロットは作業を中断にし、処置の前に着手を取り消す。検査で不合格のロットは合格の検査で戻らず、処置だけが戻す。"
                "完了の取消は、後続で使われたロットや処置を決めた不良ロットがあると止まる。",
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
            ("X2_kiroku", "service", "保留を記録\n（着手を止め、作業\n中なら中断に）", "PX2", "X2_S", 2, {}),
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
            ("X3_kenshou", "service", "取り消せるか検証\n（後続での使用・\n処置・数量）", "PX3", "X3_S", 3, {}),
            ("X3_kahi", "xor", "取り消せるか", "PX3", "X3_S", 4, {}),
            ("X3_fuka_end", "end", "取り消せない\n（後続で使用・\n処置済み）", "PX3", "X3_Q", 5, {}),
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
    dict(
        id="flow4",
        file="genpin_flow4_juchu.bpmn",
        title="受注から出荷までのフロー",
        summary="受注の登録から、出荷拠点の良品在庫のロット引当（使用期限の早い順。期限切れは候補にしない。足りなければ引当待ち→再引当。"
                "引当待ちの行からは製造指示を作れる〈flow6〉）、出荷準備、倉庫のピッキングと出荷確定（期限切れ・出荷前検査の未了は止まる〈flow7〉）、"
                "販売管理への連携、分納の繰り返しまでを営業・システム・倉庫の3レーンで示す。例外として、引当てたロットが保留・不合格・"
                "棚卸の減少などで使えなくなったときの自動解除と、引当てたロットをほかの用途に使おうとしたときの保護を示す。"
                "引当は受払を作らず、再引当は自動では動かない。",
        pools=[
            dict(id="PC", name="受注先", height=140),
            dict(id="PS", name="法人A 日本 JP1",
                 lanes=[("LS_E", "営業", 170), ("LS_S", "システム", 160), ("LS_W", "倉庫", 150)]),
            dict(id="PJ1", name="例外1 引当の自動解除",
                 lanes=[("J1_Q", "班長・品質", 150), ("J1_S", "システム", 150), ("J1_W", "倉庫", 150), ("J1_E", "営業", 150)]),
            dict(id="PJ2", name="例外2 引当の保護", lanes=[("J2_W", "作業者・倉庫", 150), ("J2_S", "システム", 150)]),
        ],
        nodes=[
            ("C_start", "start", "注文する", "PC", None, 0, {"lab": "above"}),
            ("C_genpin", "catch", "現品が届く", "PC", None, 9, {"ev": "message", "lab": "above"}),
            ("C_end", "end", "受け取り", "PC", None, 10, {}),

            ("S_start", "start", "注文が届く", "PS", "LS_E", 0, {"ev": "message"}),
            ("S_touroku", "user", "受注を登録\n（画面・CSV\n取込）", "PS", "LS_E", 1, {}),
            ("S_hikiate", "user", "引当を押す\n（ロットを選び\n直せる）", "PS", "LS_E", 2, {}),
            ("S_kouho", "service", "出荷拠点の良品\n在庫を期限の\n早い順に引当", "PS", "LS_S", 3, {}),
            ("S_tariru", "xor", "足りるか", "PS", "LS_S", 4, {"lab": "below"}),
            ("S_saihikiate", "user", "引当待ちの分は\n受入・完成の後\nに再引当", "PS", "LS_E", 4, {}),
            ("S_junbi", "user", "出荷準備を押す\n（行を選ぶ）", "PS", "LS_E", 5, {}),
            ("S_junbi_s", "service", "準備中の出荷と\n出荷明細を作る", "PS", "LS_S", 6, {}),
            ("S_picking", "user", "ピッキング\n（スキャン・一部\nは切り出す）", "PS", "LS_W", 7, {}),
            ("S_kakutei", "user", "出荷を確定\n（期限・出荷前\n検査を確かめる）", "PS", "LS_W", 8, {}),
            ("S_kakutei_s", "service", "出荷の受払と\n出荷済数を記録", "PS", "LS_S", 9, {}),
            ("S_renkei", "service", "販売管理へ連携\n（受注番号・\n単価・金額）", "PS", "LS_S", 10, {}),
            ("S_zan", "xor", "残数", "PS", "LS_S", 11, {"lab": "below"}),
            ("S_end", "end", "受注の完了", "PS", "LS_S", 12, {}),

            ("J1_start", "start", "引当ロットが\n使えなくなる", "PJ1", "J1_Q", 0, {}),
            ("J1_sousa", "user", "保留・不適合・\n検査・棚卸を\n登録（止めない）", "PJ1", "J1_Q", 1, {}),
            ("J1_junbi", "xor", "出荷準備中か", "PJ1", "J1_S", 2, {}),
            ("J1_torikeshi", "user", "出荷準備を\n取り消す", "PJ1", "J1_W", 3, {}),
            ("J1_kaijo", "service", "引当を自動で外す\n（足りない分・\n納期の遅い順）", "PJ1", "J1_S", 3, {}),
            ("J1_alert", "service", "引当待ちに戻し\nアラート・橙の\n知らせ", "PJ1", "J1_S", 4, {}),
            ("J1_saihikiate", "user", "受注の画面で\n再引当", "PJ1", "J1_E", 5, {}),
            ("J1_end", "end", "引当済に戻る", "PJ1", "J1_E", 6, {}),

            ("J2_start", "start", "引当ロットを\n使おうとする", "PJ2", "J2_W", 0, {}),
            ("J2_sousa", "user", "投入・統合・\n移動・受注なし\nの出荷", "PJ2", "J2_W", 1, {}),
            ("J2_kenshou", "service", "空き（数量−\n引当）を超えるか\n確かめる", "PJ2", "J2_S", 2, {}),
            ("J2_koeru", "xor", "空きを超えるか", "PJ2", "J2_S", 3, {"lab": "below"}),
            ("J2_stop", "end", "赤で止める\n（先に引当を外す）", "PJ2", "J2_S", 4, {}),
            ("J2_ok", "end", "空きの範囲で使う", "PJ2", "J2_W", 4, {}),
        ],
        flows=[
            ("C_start", "C_genpin", "", {}),
            ("C_genpin", "C_end", "", {}),

            ("S_start", "S_touroku", "", {}),
            ("S_touroku", "S_hikiate", "", {}),
            ("S_hikiate", "S_kouho", "", {}),
            ("S_kouho", "S_tariru", "", {}),
            ("S_tariru", "S_saihikiate", "足りない", {"loff": (-70, 0)}),
            ("S_saihikiate", "S_kouho", "", {"r": "hv"}),
            ("S_tariru", "S_junbi", "足りる", {"r": "hv"}),
            ("S_junbi", "S_junbi_s", "", {}),
            ("S_junbi_s", "S_picking", "", {}),
            ("S_picking", "S_kakutei", "", {}),
            ("S_kakutei", "S_kakutei_s", "", {}),
            ("S_kakutei_s", "S_renkei", "", {}),
            ("S_renkei", "S_zan", "", {}),
            ("S_zan", "S_end", "0（完了）", {}),
            ("S_zan", "S_hikiate", "残りあり（分納）", {"r": "n", "y": 230}),

            ("J1_start", "J1_sousa", "", {}),
            ("J1_sousa", "J1_junbi", "", {}),
            ("J1_junbi", "J1_kaijo", "いいえ", {}),
            ("J1_junbi", "J1_torikeshi", "はい", {}),
            ("J1_torikeshi", "J1_kaijo", "引当中に戻る", {}),
            ("J1_kaijo", "J1_alert", "", {}),
            ("J1_alert", "J1_saihikiate", "", {}),
            ("J1_saihikiate", "J1_end", "", {}),

            ("J2_start", "J2_sousa", "", {}),
            ("J2_sousa", "J2_kenshou", "", {}),
            ("J2_kenshou", "J2_koeru", "", {}),
            ("J2_koeru", "J2_stop", "超える", {}),
            ("J2_koeru", "J2_ok", "超えない", {}),
        ],
        messages=[
            ("C_start", "S_start", "注文（顧客注文番号）", {}),
            ("S_kakutei", "C_genpin", "現品・出荷情報", {}),
        ],
    ),
    dict(
        id="flow5",
        file="genpin_flow5_genka.bpmn",
        title="受払表・原価・月次締めのフロー",
        summary="仕入先からの受入（受入単価）と、工程実績の作業者の工数（加工費＝工数×賃率）が受払と一緒に記録され、原価の担当が受払表で"
                "数量と金額（総平均の試算）を見て、単価・賃率の欠けを直してから月を締めるまでを示す。締めは法人ごとに古い月から順で、"
                "締めた月は変わらず翌月の期首になる。販売単価は原価に入れない。",
        pools=[
            dict(id="PG", name="法人A 日本",
                 lanes=[("G_W", "倉庫", 150), ("G_M", "作業者", 150), ("G_S", "システム", 260), ("G_G", "原価", 160)]),
        ],
        nodes=[
            ("G_w_start", "start", "仕入品が届く", "PG", "G_W", 0, {}),
            ("G_ukeire", "user", "受入を登録\n（単価はマスタ\nの値・直せる）", "PG", "G_W", 1, {}),
            ("G_m_start", "start", "工程の作業", "PG", "G_M", 0, {}),
            ("G_jisseki", "user", "着手・完了を入力\n（作業者の工数）", "PG", "G_M", 1, {}),
            ("G_ukeire_s", "service", "受入の受払を記録\n（数量×受入単価）", "PG", "G_S", 2, {"dy": -60}),
            ("G_jisseki_s", "service", "ロット変換・受払\nと工数を記録", "PG", "G_S", 2, {"dy": 60}),
            ("G_join", "xor", "", "PG", "G_S", 3, {}),
            ("G_shoukai", "user", "受払表を見る\n（数量・金額）", "PG", "G_G", 4, {}),
            ("G_shisan", "service", "総平均で試算\n（加工費＝工数\n×賃率）", "PG", "G_S", 5, {}),
            ("G_kake", "xor", "単価・賃率の欠け", "PG", "G_S", 6, {}),
            ("G_hosei", "user", "単価・賃率を\n登録、受入単価\nを訂正", "PG", "G_G", 6, {}),
            ("G_shime", "user", "月を締める\n（古い月から順）", "PG", "G_G", 7, {}),
            ("G_kahi", "xor", "締められるか", "PG", "G_S", 8, {}),
            ("G_fuka_end", "end", "赤で止める\n（前月の未締め、\n当月、欠け）", "PG", "G_G", 9, {}),
            ("G_hozon", "service", "平均単価と期末の\n数量・金額を保存", "PG", "G_S", 9, {}),
            ("G_end", "end", "締め済み\n（翌月の期首）", "PG", "G_S", 10, {}),
        ],
        flows=[
            ("G_w_start", "G_ukeire", "", {}),
            ("G_ukeire", "G_ukeire_s", "", {}),
            ("G_m_start", "G_jisseki", "", {}),
            ("G_jisseki", "G_jisseki_s", "", {"r": "vh"}),
            ("G_ukeire_s", "G_join", "", {"r": "hv"}),
            ("G_jisseki_s", "G_join", "", {"r": "hv"}),
            ("G_join", "G_shoukai", "月末・必要なとき", {"r": "hv"}),
            ("G_shoukai", "G_shisan", "", {}),
            ("G_shisan", "G_kake", "", {}),
            ("G_kake", "G_hosei", "ある（橙の警告）", {}),
            ("G_hosei", "G_shisan", "", {"r": "hv"}),
            ("G_kake", "G_shime", "ない", {"r": "hv"}),
            ("G_shime", "G_kahi", "", {}),
            ("G_kahi", "G_hozon", "はい", {}),
            ("G_kahi", "G_fuka_end", "いいえ", {"r": "vh"}),
            ("G_hozon", "G_end", "", {}),
        ],
        messages=[],
    ),
    dict(
        id="flow6",
        file="genpin_flow6_shiji_kanban.bpmn",
        title="製造指示とかんばんのフロー",
        summary="製造指示（何を・どこで・いつまでに・いくつ作るか）を受注の引当待ちの行か見込みで登録し、現品票の発行か在庫の中間品の"
                "引継ぎで着手し（どちらも指示を選び、指示数量の残りまで）、工程を進めて、指示数量まで着手し工程の残る仕掛が無くなると"
                "完了になるまでを示す。進み具合と完了は毎回ロットと着手分（製造指示充当）から数え直し、遅れは警告で出す。"
                "下のプールは生産指示かんばん（現品票1枚＝かんばん1枚）：在庫が減ると補充待ち（枚数−仕掛−在庫）が生まれ、"
                "班長がかんばんから1枚ずつ発行する。在庫切れは作業リストで急ぎと同じ順位になる。かんばんと製造指示は同時に選べない。"
                "所要量計算・日程の自動計画、引取り・仕入先かんばんは範囲外。",
        pools=[
            dict(id="PM", name="法人A 日本 JP1 製造指示",
                 lanes=[("M_E", "営業", 140), ("M_L", "班長", 170), ("M_S", "システム", 170), ("M_W", "作業者", 240)]),
            dict(id="PKB", name="かんばん（生産指示）",
                 lanes=[("K_W", "作業者・倉庫", 150), ("K_S", "システム", 170), ("K_L", "班長", 150)]),
        ],
        nodes=[
            ("M_e_start", "start", "受注の行に\n引当待ちが残る", "PM", "M_E", 0, {}),
            ("M_l_start", "start", "見込みで作る\n物を決める", "PM", "M_L", 0, {}),
            ("M_touroku", "user", "製造指示を登録\n（製品BOP・数量\n・納期・優先度）", "PM", "M_L", 1, {}),
            ("M_houhou", "xor", "", "PM", "M_S", 2, {}),
            ("M_hakkou", "user", "現品票を発行\n（指示を選ぶ・\n残りまで）", "PM", "M_W", 3, {"dy": -52}),
            ("M_hikitsugi", "user", "在庫の中間品を\n引き継ぐ\n（指示を選ぶ）", "PM", "M_W", 3, {"dy": 52}),
            ("M_join", "xor", "", "PM", "M_W", 4, {}),
            ("M_juutou", "service", "着手分を記録\n（製造指示充当）", "PM", "M_S", 5, {}),
            ("M_jisseki", "user", "工程の着手・完了\n（法人内の実行\nフローへ）", "PM", "M_W", 6, {}),
            ("M_minaoshi", "service", "進み具合と完了を\nロットから\n数え直す", "PM", "M_S", 7, {}),
            ("M_kanryou", "xor", "指示数量まで着手\n仕掛が残らない", "PM", "M_S", 8, {"lab": "below"}),
            ("M_done", "end", "完了", "PM", "M_S", 9, {}),
            ("M_okure", "user", "遅れの警告を見る\n（納期遅れ・見込\nみ・着手遅れ）", "PM", "M_L", 9, {}),
            ("M_dou", "xor", "残り", "PM", "M_L", 10, {"lab": "below"}),
            ("M_uchikiri", "end", "打切り\n（理由つき）", "PM", "M_L", 11, {}),

            ("K_start", "start", "在庫が減る\n（出荷・消費・\n引継ぎなど）", "PKB", "K_W", 0, {}),
            ("K_kazoe", "service", "補充待ちを数える\n（枚数−仕掛\n−在庫）", "PKB", "K_S", 1, {}),
            ("K_ari", "xor", "補充待ち", "PKB", "K_S", 2, {"lab": "below"}),
            ("K_nashi", "end", "補充しない", "PKB", "K_W", 3, {}),
            ("K_kire", "service", "在庫切れは急ぎ\nと同じ順位に\n（アラート）", "PKB", "K_S", 3, {}),
            ("K_hakkou", "user", "かんばんから\n現品票を発行\n（1回で1枚）", "PKB", "K_L", 4, {}),
            ("K_kenshou", "service", "補充待ちを数え\n直して確かめる", "PKB", "K_S", 5, {}),
            ("K_kahi", "xor", "1枚以上あるか", "PKB", "K_S", 6, {"lab": "below"}),
            ("K_stop", "end", "赤で止める\n（補充待ちなし）", "PKB", "K_S", 7, {}),
            ("K_shikake", "user", "仕掛として流す\n（工程実績入力）", "PKB", "K_W", 7, {}),
            ("K_end", "end", "在庫に戻る", "PKB", "K_W", 8, {}),
        ],
        flows=[
            ("M_e_start", "M_touroku", "受注から作る", {"r": "hv"}),
            ("M_l_start", "M_touroku", "", {}),
            ("M_touroku", "M_houhou", "", {}),
            ("M_houhou", "M_hakkou", "新しく作る", {"r": "vh"}),
            ("M_houhou", "M_hikitsugi", "在庫の中間品", {"r": "vh"}),
            ("M_hakkou", "M_join", "", {"r": "hv"}),
            ("M_hikitsugi", "M_join", "", {"r": "hv"}),
            ("M_join", "M_juutou", "", {"r": "hvh"}),
            ("M_juutou", "M_jisseki", "", {}),
            ("M_jisseki", "M_minaoshi", "", {}),
            ("M_minaoshi", "M_kanryou", "", {}),
            ("M_kanryou", "M_done", "はい", {}),
            ("M_kanryou", "M_okure", "いいえ", {"r": "vh"}),
            ("M_okure", "M_dou", "", {}),
            ("M_dou", "M_uchikiri", "打ち切る", {}),
            ("M_dou", "M_houhou", "続けて着手する", {"r": "n", "y": 115}),

            ("K_start", "K_kazoe", "", {}),
            ("K_kazoe", "K_ari", "", {}),
            ("K_ari", "K_nashi", "0（満杯）", {"r": "vh"}),
            ("K_ari", "K_kire", "1枚以上", {}),
            ("K_kire", "K_hakkou", "", {}),
            ("K_hakkou", "K_kenshou", "", {}),
            ("K_kenshou", "K_kahi", "", {}),
            ("K_kahi", "K_stop", "いいえ", {}),
            ("K_kahi", "K_shikake", "はい", {"r": "vh"}),
            ("K_shikake", "K_end", "", {}),
        ],
        messages=[],
    ),
    dict(
        id="flow7",
        file="genpin_flow7_kigen_souchi.bpmn",
        title="使用期限・出荷前検査・装置の停止のフロー",
        summary="主の流れ（flow1・flow4）の途中で止まる3つの門を、それぞれのプールで示す。①使用期限：ロットは製造日と使用期限を持ち"
                "（期限＝製造日＋品目の有効日数）、着手・投入・引当・出荷・ピッキングのときに所在拠点の今日で確かめ、切れていれば赤で止まる。"
                "品質が再検査して理由つきで期限を変えられる（履歴を残す）。移動・分割・保留・処置・棚卸は止めない。"
                "②出荷前検査：出荷前検査の対象の品目は、顧客への出荷で合格・条件付きのロットだけを出す（法人間・外注への出荷と受注の"
                "引当は止めない）。③装置の停止：中断の理由が装置異常なら装置を停止（故障）にし、同じ装置の作業も中断にする。"
                "設備の画面で停止・保全中にしても、その装置の作業は中断になる。再開は装置がその中断で止めた停止のままなら稼働に戻して"
                "続け、設備の画面で状態を変えていたら、稼働に戻すまで再開できない。",
        pools=[
            dict(id="PE1", name="例外1 使用期限",
                 lanes=[("E1_W", "作業者・倉庫", 150), ("E1_S", "システム", 150), ("E1_Q", "品質", 150)]),
            dict(id="PE2", name="例外2 出荷前検査",
                 lanes=[("E2_W", "倉庫", 150), ("E2_S", "システム", 150), ("E2_Q", "品質", 150)]),
            dict(id="PE3", name="例外3 装置の停止",
                 lanes=[("E3_W", "作業者", 150), ("E3_L", "班長", 160), ("E3_S", "システム", 220)]),
        ],
        nodes=[
            ("E1_start", "start", "ロットを使う\n（着手・投入・\n引当・出荷）", "PE1", "E1_W", 0, {}),
            ("E1_kakunin", "service", "所在拠点の今日\nで使用期限を\n確かめる", "PE1", "E1_S", 1, {}),
            ("E1_kire", "xor", "期限切れか", "PE1", "E1_S", 2, {}),
            ("E1_ok", "end", "使える\n（期限の早い順\nに使う）", "PE1", "E1_S", 3, {}),
            ("E1_henkou", "user", "赤で止まる。\n再検査して期限\nを変える（理由）", "PE1", "E1_Q", 3, {}),
            ("E1_end", "end", "延ばせなければ\n処置へ（flow3）", "PE1", "E1_Q", 4, {}),

            ("E2_start", "start", "顧客へ出す\n（ピッキング・\n出荷確定）", "PE2", "E2_W", 0, {}),
            ("E2_kakunin", "service", "出荷前検査の品目\nならロットの品質\nを確かめる", "PE2", "E2_S", 1, {}),
            ("E2_gou", "xor", "合格・条件付き\nか（対象外の品\n目は通す）", "PE2", "E2_S", 2, {}),
            ("E2_ok", "end", "出荷できる", "PE2", "E2_S", 3, {}),
            ("E2_kensa", "user", "在庫のロットを\n検査して記録", "PE2", "E2_Q", 3, {}),

            ("E3_w_start", "start", "装置の異常\nに気づく", "PE3", "E3_W", 0, {}),
            ("E3_chuudan", "user", "作業を中断\n（理由＝装置\n異常）", "PE3", "E3_W", 1, {}),
            ("E3_l_start", "start", "停止・保全を\n決める", "PE3", "E3_L", 0, {}),
            ("E3_henkou", "user", "設備の画面で停止\n・保全中にする\n（理由は必須）", "PE3", "E3_L", 1, {}),
            ("E3_s_chuudan", "service", "その装置の作業\n中の工程実績を\n中断にする", "PE3", "E3_S", 2, {"dy": 52}),
            ("E3_teishi", "service", "装置を停止（故障）\n同じ装置の作業\nも中断にする", "PE3", "E3_S", 3, {"dy": -52}),
            ("E3_join", "xor", "", "PE3", "E3_S", 4, {}),
            ("E3_saikai", "user", "直ったら作業を\n再開する", "PE3", "E3_W", 5, {}),
            ("E3_mama", "xor", "中断で止めた\n停止のままか", "PE3", "E3_S", 6, {"lab": "below"}),
            ("E3_modosu", "service", "装置を稼働に\n戻して再開を\n記録", "PE3", "E3_S", 7, {}),
            ("E3_end", "end", "作業を続ける", "PE3", "E3_W", 8, {}),
            ("E3_kadou", "user", "設備の画面で\n稼働に戻す", "PE3", "E3_L", 7, {}),
        ],
        flows=[
            ("E1_start", "E1_kakunin", "", {}),
            ("E1_kakunin", "E1_kire", "", {}),
            ("E1_kire", "E1_ok", "切れていない", {}),
            ("E1_kire", "E1_henkou", "切れている", {"r": "vh"}),
            ("E1_henkou", "E1_kakunin", "延ばした", {"r": "u", "y": 62}),
            ("E1_henkou", "E1_end", "", {}),

            ("E2_start", "E2_kakunin", "", {}),
            ("E2_kakunin", "E2_gou", "", {}),
            ("E2_gou", "E2_ok", "はい", {}),
            ("E2_gou", "E2_kensa", "未判定", {"r": "vh"}),
            ("E2_kensa", "E2_kakunin", "合格・条件付き", {"r": "u", "y": 62}),

            ("E3_w_start", "E3_chuudan", "", {}),
            ("E3_chuudan", "E3_teishi", "", {"r": "hv"}),
            ("E3_l_start", "E3_henkou", "", {}),
            ("E3_henkou", "E3_s_chuudan", "", {"r": "hv"}),
            ("E3_teishi", "E3_join", "", {"r": "hv"}),
            ("E3_s_chuudan", "E3_join", "", {"r": "hv"}),
            ("E3_join", "E3_saikai", "", {"r": "hvh"}),
            ("E3_saikai", "E3_mama", "", {}),
            ("E3_mama", "E3_modosu", "はい", {}),
            ("E3_mama", "E3_kadou", "いいえ", {"r": "vh"}),
            ("E3_modosu", "E3_end", "", {}),
            ("E3_kadou", "E3_saikai", "再開し直す", {"r": "u", "y": 62}),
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
