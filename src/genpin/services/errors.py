"""業務例外。UI はコードで分岐し、message をそのまま画面に出す。

メッセージ文は工程実績入力画面 第3版（06章）の文言に合わせる。
msg_no は06章のメッセージ一覧の No（06章に無い、本実装で補ったメッセージは None）。
level は 'ERROR'（止める。赤）か 'WARN'（続けられる。橙）。
"""
from __future__ import annotations


class GyoumuError(Exception):
    """業務例外。

    属性:
        code    … 英大文字のエラーコード（下の MESSAGES のキー）
        message … 日本語のメッセージ（「何が起きたか」＋「次にすること」）
        msg_no  … 06章の No（無ければ None）
        level   … 'ERROR' / 'WARN'
        detail  … 補足の dict（画面で使う値。例 {'nokori': -4}）
    """

    def __init__(self, code: str, message: str | None = None, *, msg_no: int | None = None,
                 level: str | None = None, **detail):
        spec = MESSAGES.get(code, {})
        if message is None:
            message = spec.get("text", code)
            try:
                message = message.format(**detail)
            except (KeyError, IndexError):
                pass
        super().__init__(message)
        self.code = code
        self.message = message
        self.msg_no = msg_no if msg_no is not None else spec.get("no")
        self.level = level or spec.get("level", "ERROR")
        self.detail = detail

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "msg_no": self.msg_no, "level": self.level,
                "detail": self.detail}


# コード → 06章の No・強さ・文言（{name} は detail で置き換える）
MESSAGES: dict[str, dict] = {
    # ---- 06章 ----
    "KOUTEI_MIKANRYOU": {"no": 1, "level": "ERROR",
                         "text": "前の工程がまだ終わっていません。このロットは「{step_no} {koutei_mei}」が{joutai}のままです。"
                                 "{koutei_mei}の班長に、完了の登録を頼んでください。"},
    "JISSHI_KYOTEN_CHIGAI": {"no": 2, "level": "ERROR",
                             "text": "この拠点ではできない工程です。「{koutei_mei}」は{kyoten_mei}で行います。"
                                     "現物を戻し、班長に移動の予定を確かめてください。"},
    "HORYUU_CHUU": {"no": 3, "level": "ERROR",
                    "text": "このロットは保留中です（{riyuu}）。現物を保留置場に戻し、品質管理に連絡してください。"},
    "FUGOUKAKU": {"no": 4, "level": "ERROR",
                  "text": "このロットは不合格です。処置が決まるまで先の工程に進めません。保留置場に置いてください。"},
    "SOUCHI_KATASHIKI_CHIGAI": {"no": 5, "level": "ERROR",
                                "text": "この装置は使えません。{souchi_cd} は型式 {katashiki_cd} です。"
                                        "型式 {hitsuyou_katashiki} の装置をスキャンしてください。"},
    "SOUCHI_KADOU_FUKA": {"no": 6, "level": "ERROR",
                          "text": "{souchi_cd} は{kadou_joutai}です。別の装置をスキャンするか、班長に確かめてください。"},
    "BUZAI_HINMOKU_CHIGAI": {"no": 7, "level": "ERROR",
                             "text": "品目が違います。読んだのは {yonda_itm_cd}。必要なのは {hitsuyou_mei} {hitsuyou_itm_cd}。"
                                     "棚に戻してください。"},
    "BUZAI_SHIYOU_FUKA": {"no": 7, "level": "ERROR",
                          "text": "この部材は使えません。{genpinhyo_no} は{riyuu}です。棚に戻してください。"},
    "BUZAI_SHIYOU_CHUU": {"text": "ロット {genpinhyo_no} は作業中の工程実績 {koutei_jisseki_no} の部材として読み込まれています。"
                                  "その作業を完了するか、着手を取り消してから操作してください。"},
    "BUZAI_KANRYOU_FUKA": {"text": "部材 {genpinhyo_no} が{riyuu}のため、完了できません。"
                                   "着手を取り消してから部材を読み直してください。"},
    "BUZAI_FUSOKU": {"no": 8, "level": "WARN", "text": "あと {fusoku} {tani}。もう1本スキャンしてください"},
    "SUURYOU_CHOUKA": {"no": 9, "level": "ERROR",
                       "text": "残り {nokori}。入力済の合計が投入数を超えています。数え直して数量を直してください。"},
    "TACHAKUSHU": {"no": 10, "level": "WARN",
                   "text": "このロットは{sagyousha_mei}さんが {chakushu_jikoku} から作業中です。"
                           "一緒に作業するなら「作業に加わる」を押してください。"},
    # 他の人が中断中（TACHAKUSHU の中断中の言い方。DESIGN_NOTES 260。1文目が1行に収まるよう「このロットは」を付けない。276）
    "TACHUUDAN": {"no": 10, "level": "WARN",
                  "text": "{sagyousha_mei}さんが {chakushu_jikoku} に着手し、中断しています。"
                          "一緒に作業するなら「作業に加わる」を押してください。"},
    "IDOU_HITSUYOU": {"no": 12, "level": "WARN", "text": "{kyoten_mei}へ移動"},
    "HYOUJUN_CHOUKA": {"no": 13, "level": "WARN", "text": "標準超過"},
    "TORIKESHI_KANRYOU_ZUMI": {"no": 14, "level": "ERROR",
                               "text": "完了を登録したあとは、ここでは取り消せません。班長に訂正を頼んでください。"},
    # ---- 補ったもの（06章に無い） ----
    "LOT_NASHI": {"text": "現品票 {genpinhyo_no} が見つかりません。番号を確かめてください。"},
    "SHOZAI_CHIGAI": {"text": "このロットは{kyoten_mei}にあります。現物の所在を確かめ、移動の到着を登録してから着手してください。"},
    "YUSOU_CHUU": {"text": "このロットは輸送中です（{kyoten_mei}へ移動中）。到着を登録してから作業してください。"},
    "LOT_SHIYOU_FUKA": {"text": "このロットは{joutai}のため、この操作はできません。"},
    "KOUTEI_SUBETE_KANRYOU": {"text": "このロットは工程がすべて完了しています。"},
    "SOUCHI_NASHI": {"text": "装置 {souchi_cd} はこの拠点に登録されていません。装置の番号を確かめてください。"},
    "SOUCHI_MI_SCAN": {"text": "装置をスキャンしてください（型式 {hitsuyou_katashiki}）。"},
    "SAGYOUSHA_NASHI": {"text": "作業者 {sagyousha_cd} が見つかりません。作業者カードを確かめてください。"},
    "SAGYOUSHA_JUUFUKU": {"text": "{sagyousha_mei}さんはすでにこの作業に入っています。"},
    # 加わっていない作業者の完了・中断・再開・不良・部材の記録（DESIGN_NOTES 231）
    "SAGYOU_MI_SANKA": {"text": "この作業に加わっていません（{sagyousha_mei}さんが作業中）。"
                                "「作業に加わる」を押してから操作してください。"},
    "JISSEKI_NASHI": {"text": "工程実績が見つかりません。"},
    "JISSEKI_JOUTAI": {"text": "この工程実績は{joutai}のため、この操作はできません。"},
    "BUZAI_JUUFUKU": {"text": "この部材の現品票（{genpinhyo_no}）はすでに読みました。"},
    "BUZAI_HITSUYOU_NASHI": {"text": "この工程では部材を使いません。"},
    "BUZAI_SUMI": {"text": "{hitsuyou_mei} {hitsuyou_itm_cd} は必要量に達しています。"},
    "BUZAI_FUYOU": {"text": "{hitsuyou_mei} {hitsuyou_itm_cd} はこの数量では使いません（必要量 0）。スキャンしなくても完了できます。"},
    "BUZAI_MI_SCAN": {"text": "部材があと{nokori_tensuu}点あります。すべての部材をスキャンしてから完了を入力してください。"},
    "SUURYOU_FUSOKU": {"text": "残り {nokori}。入力済の合計が投入数と一致しません。残りの数量を入れてください。"},
    "FURYOU_RIYUU_FUMEI": {"text": "不良理由 {riyuu_cd} はこの工程では使えません。"},
    "SUURYOU_FUSEI": {"text": "数量が正しくありません（{suuryou}）。0以上の数を入れてください。"},
    "RANK_FUMEI": {"text": "ランク {rank_cd} はこの工程の産出品目にありません。"},
    "CHUUDAN_RIYUU_HITSUYOU": {"text": "中断の理由を選んでください。"},
    "HOUJINKAN_STEP": {"text": "「{koutei_mei}」は法人間の出荷で終えるステップです。工程実績入力では着手できません。"
                               "移動・出荷・受入で法人間の出荷を登録してください。"},
    "IKISAKI_FUMEI": {"text": "選んだ行き先はこのロットの行き先の候補にありません。"},
    "IKISAKI_HENKOU_FUKA": {"text": "このロットはすでに次の工程に着手しているため、行き先を変えられません。"},
    "KASHU_SHIYOU_ZUMI": {"text": "この完了で作ったロット {genpinhyo_no} は、すでに後の工程・移動・出荷で使われています。"
                                  "後の取引から順に取り消してください。"},
    "HIKITSUGI_FUKA": {"text": "ロット {genpinhyo_no} は工程の途中にあるため、次の製品を選べません。"
                               "製品BOP の工程がすべて終わり、在庫になったロットで選んでください。"},
    "HIKITSUGI_SAKI_FUMEI": {"text": "選んだ製品は、このロットの次の製品の候補にありません。"},
    "HIKITSUGI_TORIKESHI_FUKA": {"text": "ロット {genpinhyo_no} は次の製品の工程に着手したか移動したため、"
                                         "次の製品を未定に戻せません。"},
    "KANRYOU_TORIKESHI_SHOCHI_ZUMI": {"text": "ロット {genpinhyo_no} は不適合 {futekigou_no} で処置（{shochi}）が決まっているため、"
                                              "この完了を取り消せません（処置は取り消せません）。"},
    "BUZAI_MODOSHI_FUKA": {"text": "部材 {genpinhyo_no} は{riyuu}ため、この完了で使った数量を戻せません。"
                                   "後の取引から順に取り消してください。"},
    "LOT_JOUTAI_FUSEI": {"text": "ロット {genpinhyo_no} の状態の組み合わせが正しくありません（{riyuu}）。この操作は記録していません。"
                                 "ロットの状態を確かめ、直らなければシステム管理者に連絡してください。"},
    "HIKITSUGI_ZUMI": {"text": "ロット {genpinhyo_no} は次の製品に引き継いでいます。先に次の製品を未定に戻してください。"},
    "SAIBAN_HANI_NASHI": {"text": "拠点 {kyoten_cd} に使える現品票番号の範囲がありません。システム管理者に範囲の割り当てを頼んでください。"},
    "GENPINHYO_NO_FUSEI": {"text": "現品票番号 {genpinhyo_no} はこの拠点の番号範囲に無いか、すでに使われています。"},
    "BOP_MI_SHOUNIN": {"text": "製品BOP {itm_cd} 版{han} は承認済ではないため、仕掛を始められません。"},
    "BOP_HINMOKU_CHIGAI": {"text": "品目 {itm_cd} は製品BOPの最初のステップで扱わない品目です。"},
    "MASTER_NASHI": {"text": "{taishou} {cd} が見つかりません。"},
    "BUNKATSU_SUURYOU_FUSEI": {"text": "切り出す数量の合計（{goukei}）がロットの数量（{genzai}）以上です。残す数量が必要です。"},
    "KONSAI_FUKA": {"text": "混載できません：{riyuu}。"},
    "HENKAN_RIYUU_FUSEI": {"text": "{shubetsu}の理由を選んでください（{eraberu}）。"},
    "SUURYOU_FUICCHI": {"text": "入力の合計（{nyuuryoku}）と出力の合計（{shutsuryoku}）が一致しません。"},
    "HORYUU_LOT_SOUSA_FUKA": {"text": "保留中のロットはこの操作ができません。先に保留を解除してください。"},
    "HOUJIN_CHIGAI_IDOU": {"text": "法人が違う拠点へは移動伝票で動かせません。出荷と受入で登録してください。"},
    "IDOU_SAKI_ONAJI": {"text": "移動先が今の所在と同じです。"},
    "IDOU_JOUTAI": {"text": "移動伝票 {idou_denpyou_no} は{joutai}のため、この操作はできません。"},
    "SHUKKA_SUURYOU_CHOUKA": {"text": "出荷数量（{suuryou}）がロットの数量（{genzai}）を超えています。"},
    "SHUKKA_SAKI_FUMEI": {"text": "出荷先を指定してください（{shukkasaki_kbn}）。"},
    "UKEIRE_ZUMI": {"text": "この出荷明細はすでに受入済みです（受入 {ukeire_no}）。"},
    "UKEIRE_MOTO_FUSEI": {"text": "受入元の指定が正しくありません：{riyuu}。"},
    "HINMOKU_TAIOU_NASHI": {"text": "品目 {itm_cd} に対応する受入法人の品目がありません（グループ共通品目の対応を登録してください）。"},
    "REWORK_SENI_NASHI": {"text": "このロットの工程にはリワークの遷移ルールがありません。"},
    "REWORK_CHUU": {"text": "ロット {genpinhyo_no} はリワーク中のため{sousa}できません。復帰先の工程を終えてから行ってください"
                            "（リワークをやめるときは廃棄します）。"},
    "REWORK_RANK_FUKUSUU": {"text": "リワーク中のロットは復帰先まで1ロットで流すため、ランクを1つにまとめて完了してください"
                                    "（{rank} に分かれています）。"},
    "HORYUU_NASHI": {"text": "解除できる保留がありません。"},
    "KENSA_KIKAKU_NASHI": {"text": "品目 {itm_cd} の工程 {koutei_cd} の検査規格がありません。"},
    # ---- 形態の変化（換算・一緒に加工する対象） ----
    "TANI_KANSAN_NASHI": {"text": "{moto_tani} から {saki_tani} への換算がありません。品目 {itm_cd} の単位換算を登録してください。"},
    "TANI_FUITCHI": {"text": "この工程の産出品目の単位がそろっていません（{tani}）。製品BOPの品目割当を確かめてください。"},
    "TAISHOU_HINMOKU_CHIGAI": {"text": "{genpinhyo_no} は品目 {itm_cd} です。一緒に加工できるのは {hitsuyou_itm_cd} だけです。"},
    "TAISHOU_TSUIKA_FUKA": {"text": "{genpinhyo_no} は一緒に加工できません（{riyuu}）。"},
    "TAISHOU_TSUIKA_ZUMI": {"text": "{genpinhyo_no} はすでにこの作業の対象です。"},
    # ---- マスタの保守（services/hoshu.py）・取込（services/torikomi.py） ----
    "HOSHU_TAISHOU_GAI": {"text": "{table} は保守できる表ではありません。"},
    "HOSHU_HISSU": {"text": "「{koumoku}」を入れてください。"},
    "HOSHU_ATAI_FUSEI": {"text": "「{koumoku}」の値 {atai} が正しくありません（{riyuu}）。"},
    "HOSHU_JUUFUKU": {"text": "同じキーの{taishou}がすでにあります。コードなどを変えてください。"},
    "HOSHU_SANSHOU_NASHI": {"text": "{taishou}の参照先が見つかりません。"},
    "HOSHU_KASANARI": {"text": "{taishou}の範囲がほかの行と重なっています。"},
    "HOSHU_CHECK": {"text": "{taishou}を保存できません（{riyuu}）。"},
    "HOSHU_SANSHOU_ARI": {"text": "この{taishou}は使われているため削除できません（{sanshou}）。"},
    "HOSHU_HAN_KOTEI": {"text": "{taishou}の版が{joutai}のため変更できません。「新しい版」を作って変更してください。"},
    "HOSHU_HAN_MIKANSEI": {"text": "承認できません（{riyuu}）。"},
    "HOSHU_HAN_TEKIYOU_MIRAI": {"text": "{taishou}の版{han}は適用開始日 {tekiyou_kaishi_bi} が今日（{kyou}）より先のため、まだ承認できません。"
                                        "適用開始日が来てから承認するか、適用開始日を今日以前に直してください。"},
    "HOSHU_HAN_GROUP_SAKUSEI_CHUU": {"text": "製品BOP {itm_cd} 版{han} は作成中の工程グループ（{groups}）を使っているため承認できません。"
                                             "先に工程グループを承認してください。"},
    "HOSHU_HAN_KORITSU": {"text": "承認できません。{basho} に、今の工程グループの版に無い工程を指す品目の割当などが {kensuu} 件あります"
                                  "（{uchiwake}）。"},
    "BOP_TSUKEKAE_FUKA": {"text": "工程グループを {group} に変えられません。{koutei} の{shurui} {kensuu} 件の移す先の工程が"
                                  "決まりません。先に{hazusu}を外すか、同じ工程のある版を選んでください。"},
    "HOSHU_HAN_SAKUSEI_CHUU_ARI": {"text": "{taishou}には作成中の版{han}があります。新しい版は作らずに、その版を直すか、"
                                           "削除してから作ってください。"},
    "BOP_WARIATE_JUUFUKU": {"text": "この工程にはもう {hinmoku}（{kbn}）があります。数量などを変えるときは、その行を選んで"
                                    "「直す」を押してください。"},
    "HOSHU_TORIKOMI_ERR": {"text": "取込めませんでした（{kensuu}件のエラー。何も登録していません）：{ichiran}"},
    "TORIKOMI_FILE_FUSEI": {"text": "ファイルを読めません：{riyuu}"},
    # ---- 倉庫：出荷の配分・ピッキング、棚卸（services/souko.py） ----
    "HAIBUN_ZUMI": {"text": "{genpinhyo_no} は出荷準備 {shukka_no} に配分済みです。その出荷を確定するか、配分を取り消してください。"},
    "HAIBUN_ZAIKO_FUSOKU": {"text": "{itm_cd} の配分できる在庫が足りません（必要 {hitsuyou}、配分できる {kanou}）。"},
    "HAIBUN_GYOU_NASHI": {"text": "配分する品目と数量を入れてください。"},
    "SHUKKA_JOUTAI": {"text": "出荷 {shukka_no} は{joutai}のため、この操作はできません。"},
    "PICKING_TAISHOU_GAI": {"text": "{genpinhyo_no} はこの出荷に配分されていません。配分したロット（{kouho}）を取ってください。"},
    "PICKING_MI": {"text": "ピッキングが終わっていません（残り {nokori} ロット）。出荷場にそろえてから確定してください。"},
    "SHUKKABA_NASHI": {"text": "拠点 {kyoten_cd} に出荷場（保管場所の区分＝出荷場）がありません。"},
    "TANAOROSHI_JISSHI_CHUU": {"text": "拠点 {kyoten_cd} では棚卸 {tanaoroshi_no} を実施中です。先に確定してください。"},
    "TANAOROSHI_TAISHOU_GAI": {"text": "{genpinhyo_no} はこの棚卸の拠点（{kyoten_cd}）のロットではありません。"},
    # ---- 取消：出荷・受入・移動・分割統合（services/idou.py・souko.py・lot_henkan.py。DESIGN_NOTES 222〜226） ----
    "TORIKESHI_RIYUU_NASHI": {"text": "取消の理由を入れてください。"},
    "TORIKESHI_ATO_SHIYOU": {"text": "ロット {genpinhyo_no} はこの{torihiki}の後に{nani} {no} で使われているため、取り消せません。{tsugi}"},
    "TORIKESHI_AITE_UKEIRE_ZUMI": {"text": "出荷 {shukka_no} のロット {genpinhyo_no} は相手が受け入れています（受入 {ukeire_no}）。"
                                           "先に受入 {ukeire_no} を取り消してください。"},
    "TORIKESHI_SHIME_ZUMI": {"text": "{torihiki} {no} は締めた月（{nengetsu}）に入っているため、取り消せません。"},
    "TORIKESHI_SHOCHI_ZUMI": {"text": "ロット {genpinhyo_no} は不適合 {futekigou_no} で処置（{shochi}）が決まっているため、"
                                      "取り消せません（処置は取り消せません）。"},
    "TORIKESHI_FUKA": {"text": "{torihiki} {no} は取り消せません：{riyuu}。"},
    "UKEIRE_JOUTAI": {"text": "受入 {ukeire_no} は{joutai}のため、この操作はできません。"},
    # ---- 受注：登録・引当・出荷準備（services/juchu.py。DESIGN_NOTES 120〜） ----
    "HIKIATE_ZUMI": {"text": "{genpinhyo_no} は受注 {juchu_no} に引き当てられています（引当 {hikiate}、ほかに使える数量 {aki}）。"
                             "先に受注の引当を外すか、引き当てていない数量の範囲で使ってください。"},
    "HIKIATE_ZUMI_IDOU": {"text": "{genpinhyo_no} は受注 {juchu_no} に引き当てられています。移動はロット全量で動くため、"
                                  "先に受注の引当を外してください。"},
    "JUCHU_MEISAI_NASHI": {"text": "受注の明細（品目・数量・納期）を入れてください。"},
    "JUCHU_SAKI_FUMEI": {"text": "受注先が正しくありません（{riyuu}）。"},
    "JUCHU_HINMOKU_FUSEI": {"text": "品目 {itm_cd} は受注できません（{riyuu}）。"},
    "JUCHU_NOUKI_FUSEI": {"text": "日付が正しくありません（{hizuke}）。年-月-日で入れてください。"},
    "JUCHU_JOUTAI": {"text": "受注 {juchu_no} の行 {gyou_no} は{joutai}のため、この操作はできません。"},
    "JUCHU_SUURYOU_KAGEN": {"text": "受注数を {suuryou} にできません。出荷済 {shukka} と出荷準備中 {junbi} の合計 {kagen} より少なくできません。"},
    "JUCHU_TORIKESHI_FUKA": {"text": "受注 {juchu_no} の行 {gyou_no} は出荷済か出荷準備中の数量があるため取り消せません。"
                                     "残りは「打ち切り」で完了にしてください。"},
    "JUCHU_JUNBI_CHUU": {"text": "受注 {juchu_no} の行 {gyou_no} は出荷準備中（{shukka_no}）です。先に出荷を確定するか、"
                                 "出荷準備を取り消してください。"},
    "JUCHU_NIJUU": {"text": "顧客注文番号 {kokyaku_chuumon_no} の受注はすでにあります（{juchu_no}）。"},
    "HIKIATE_TAISHOU_GAI": {"text": "{genpinhyo_no} は引き当てられません（{riyuu}）。"},
    "HIKIATE_CHOUKA": {"text": "引当が多すぎます。行 {gyou_no} の引当待ちは {hitsuyou} です（指定 {goukei}）。"},
    "HIKIATE_AKI_FUSOKU": {"text": "{genpinhyo_no} の引当できる数量は {aki} です（指定 {suuryou}）。"},
    "HIKIATE_NASHI": {"text": "受注 {juchu_no} に出荷準備できる引当がありません。先にロットを引き当ててください。"},
    "JUCHU_TORIKOMI_ERR": {"text": "受注を取込めませんでした（{kensuu}件のエラー。何も登録していません）：{ichiran}"},
    # 受注一覧・詳細・アラートの警告（level は WARN）
    "JUCHU_NOUKI_OKURE": {"text": "納期 {nouki_bi} を過ぎています（残 {zan}）。", "level": "WARN"},
    "JUCHU_HIKIATE_FUSOKU": {"text": "納期 {nouki_bi}（{made}）で、引当が {fusoku} 足りません。", "level": "WARN"},
    "JUCHU_JIDOU_KAIJO": {"text": "{genpinhyo_no} の引当 {suuryou} を自動で外しました（{riyuu}）。再引当してください。",
                          "level": "WARN"},
    # ---- 製造指示（services/seizou_shiji.py。DESIGN_NOTES 161〜） ----
    "SEIZOU_SHIJI_JOUTAI": {"text": "製造指示 {seizou_shiji_no} は{joutai}のため、この操作はできません。"},
    "SEIZOU_SHIJI_CHOUKA": {"text": "製造指示 {seizou_shiji_no} の残り（指示数量 − 着手分）は {nokori} {tani} です（指定 {suuryou}）。"
                                    "数量を減らすか、指示数量を変えてください。"},
    "SEIZOU_SHIJI_FUICCHI": {"text": "製造指示 {seizou_shiji_no} と{koumoku}が違います（指示：{shiji}、指定：{shitei}）。"},
    "SEIZOU_HAN_HENKOU_FUKA": {"text": "製造指示 {seizou_shiji_no} は着手済み（{chakushu} {tani}）のため、製品BOP の版を変えられません。"},
    "SEIZOU_HAN_FUSEI": {"text": "製品BOP 版{han}（{itm_cd}）は製造指示 {seizou_shiji_no} の製品 {shiji_itm_cd} の版ではありません。"
                                 "同じ製品の承認済の版を選んでください。"},
    "SEIZOU_SUURYOU_KAGEN": {"text": "指示数量を {suuryou} にできません。着手分（発行・引継ぎ）の {chakushu} より少なくできません。"},
    "SEIZOU_TORIKESHI_FUKA": {"text": "製造指示 {seizou_shiji_no} はロットを充てた（発行・引継ぎ）ため取り消せません。残りを止めるときは打切りにしてください。"},
    # 引継ぎで製造指示を選ぶ（DESIGN_NOTES 188）
    "SEIZOU_HIKITSUGI_CHOUKA": {"text": "製造指示 {seizou_shiji_no} の残り（指示数量 − 着手分）は {nokori} {tani} で、{genpinhyo_no} の "
                                        "{suuryou} {tani} を充てると作りすぎになります。ロットを分割するか、指示数量を変えてください。"},
    "SEIZOU_RIYUU_NASHI": {"text": "打切りの理由を入れてください。"},
    "SEIZOU_HIZUKE_FUSEI": {"text": "日付が正しくありません（{hizuke}）。年-月-日で入れてください。"},
    "SEIZOU_KYOTEN_FUSEI": {"text": "拠点 {kyoten_cd} は製品BOPの法人の拠点ではないため、製造拠点にできません。"},
    "SEIZOU_JUCHU_FUSEI": {"text": "受注 {juchu_no} の行 {gyou_no} から製造指示を作れません（{riyuu}）。"},
    # 製造指示の一覧・詳細・アラートの警告（level は WARN）
    "SEIZOU_NOUKI_OKURE": {"text": "納期 {nouki_bi} を過ぎています（未完了 {zan}）。", "level": "WARN"},
    "SEIZOU_OKURE_MIKOMI": {"text": "{genpinhyo_no} は残りの工程の標準LTで {mikomi_bi} に終わる見込みで、納期 {nouki_bi} に遅れます。",
                            "level": "WARN"},
    "SEIZOU_HAKKOU_OKURE": {"text": "着手期限 {kigen_bi}（納期 {nouki_bi} − 標準LT {lt} 日）を過ぎて、未着手が {mi_chakushu} 残っています。",
                            "level": "WARN"},
    # 流し終えたのに良品が1つも出来ていない（DESIGN_NOTES 218）
    "SEIZOU_RYOUHIN_NASHI": {"text": "着手した {chakushu} を流し終えましたが、良品が出来ていません{ushinai}。"
                                     "作り直すときは新しい製造指示を登録し、この指示は理由を入れて打切りにしてください。",
                             "level": "WARN"},
    # ---- 設備：装置の状態（services/souchi.py。DESIGN_NOTES 178〜） ----
    "SOUCHI_JOUTAI_FUSEI": {"text": "装置の状態 {joutai} は選べません。"},
    "SOUCHI_RIYUU_HITSUYOU": {"text": "{joutai}にする理由を選んでください。"},
    "SOUCHI_JOUTAI_ONAJI": {"text": "{souchi_cd} はすでに{joutai}です。"},
    "SOUCHI_JOUTAI_HOSHU_FUKA": {"text": "{souchi_cd} の稼働状態はマスタ保守では変えられません（今は{joutai}）。設備の画面で変えてください。"},
    "SOUCHI_KIKAN_FUSEI": {"text": "集計の期間が正しくありません。開始を終了より前にしてください。"},
    # ---- 製造日・使用期限・出荷前検査（DESIGN_NOTES 169〜） ----
    "KIGEN_GIRE": {"text": "ロット {genpinhyo_no} は使用期限（{kigen}）を過ぎています。"
                           "品質管理に使用期限の見直しか処置（廃棄など）を頼んでください。"},
    "KIGEN_FUSEI": {"text": "使用期限（{kigen}）が製造日（{seizou_bi}）より前です。日付を見直してください。"},
    "KIGEN_RIYUU_NASHI": {"text": "使用期限を変える理由を入れてください。"},
    "KIGEN_ONAJI": {"text": "使用期限が今と同じです（{kigen}）。"},
    "KIGEN_HENKOU_FUKA": {"text": "ロット {genpinhyo_no} は{joutai}のため、使用期限を変えられません。"},
    "SHUKKA_KENSA_MI": {"text": "ロット {genpinhyo_no} は出荷前検査が済んでいません（品質：{hinshitsu}）。"
                                "品質・訂正で検査結果（合格・条件付き）を記録してから顧客へ出荷してください。"},
    "KOKYAKU_SHUKKA_ZAIKO_NOMI": {"text": "ロット {genpinhyo_no} は{joutai}です。顧客へは工程を終えた在庫だけを出荷できます。"},
    # ---- かんばん（services/kanban.py。DESIGN_NOTES 190〜） ----
    "KANBAN_HOJUU_NASHI": {"text": "{hin}（{kyoten_cd}）のかんばんに補充待ちがありません（枚数 {maisuu}、仕掛 {shikakari}、在庫 {zaiko}）。"},
    "KANBAN_FUICCHI": {"text": "{hin}（{kyoten_cd}）のかんばんと{koumoku}が違います（設定：{settei}、指定：{shitei}）。"},
    "KANBAN_SHIJI_DOUJI": {"text": "かんばんと製造指示は同時に指定できません。どちらか一方で発行してください。"},
    "KANBAN_BOP_NASHI": {"text": "{itm_cd} に今日使える承認済の製品BOP がありません。製品BOP を承認してください。"},
    "KANBAN_HAKKOU_HINMOKU": {"text": "{itm_cd} の製品BOP（版{han}）の最初のステップの品目から、発行する品目が決まりません。発行する品目を選んでください。"},
    "KANBAN_JUUFUKU": {"text": "拠点 {kyoten_cd} の {itm_cd} のかんばんはもう登録されています。登録済の設定を変えてください。"},
    "KANBAN_KYOTEN_FUSEI": {"text": "拠点 {kyoten_cd} は品目の法人の自社拠点ではないため、かんばんを置けません。"},
    "KANBAN_MAISUU_FUSEI": {"text": "枚数が正しくありません（{maisuu}）。1以上の整数を入れてください。"},
    "KANBAN_HAKKOU_SUURYOU_NASHI": {"text": "発行する品目が対象品目と違うため、発行数量を入れてください。"},
    # ---- 原価：単価・賃率・月次締め（services/genka.py） ----
    "TANKA_FUSEI": {"text": "単価が正しくありません（{tanka}）。0以上の数を入れてください。"},
    "TANKA_SHIME_ZUMI": {"text": "受入 {ukeire_no} は {nengetsu} の月次締めに入っているため、単価を直せません。"},
    "TANKA_MASTER_SHIME_ZUMI": {"text": "{taishou}の有効開始日 {tekiyou_kaishi_bi} は月次締めが済んだ {nengetsu} 以前のため、"
                                        "登録・変更・削除できません。有効開始日を {tsugi} 以後にした行を足してください。"},
    "NENGETSU_FUSEI": {"text": "月が正しくありません（{nengetsu}）。年-月（例 2026-11）で入れてください。"},
    "KINGAKU_KIKAN": {"text": "金額は1か月ごとに出します（{kaishi}〜{shuuryou}）。期間を月の初日から末日にしてください。"},
    "SHIME_ZUMI": {"text": "法人 {houjin_cd} の {nengetsu} は月次締めが済んでいます（締め戻しはできません）。"},
    "SHIME_JUNBAN": {"text": "{nengetsu} は締められません。先に {mae} を締めてください（古い月から順に締めます）。"},
    "SHIME_TOUGETSU": {"text": "{nengetsu} はまだ終わっていないため締められません（拠点 {kyoten_cd} の今日を含む月かその後）。"},
    "SHIME_KAKE": {"text": "{nengetsu} は単価・賃率が欠けているため締められません（{kensuu} 件：{naiyou}）。"
                           "受入の単価か賃率のマスタを入れてから締めてください。"},
    # 試算の警告（行に付ける。level は WARN。月次締めでは SHIME_KAKE で止める）
    "GENKA_TANKA_NASHI": {"text": "受入 {ukeire_no}（{genpinhyo_no}）の単価が入っていません。0円で試算しています。",
                          "level": "WARN"},
    "GENKA_CHINRITSU_NASHI": {"text": "工程実績 {koutei_jisseki_no} の賃率がありません（{kyoten_cd}・作業区 {sagyouku_cd}・"
                                      "{hizuke}）。加工費を0円で試算しています。", "level": "WARN"},
    "GENKA_TANKA_KIMARAZU": {"text": "受の数量が無いため平均単価が決まりません。払出・棚卸調整を0円で評価しています。",
                             "level": "WARN"},
    "GENKA_SHUUSOKU_SHINAI": {"text": "平均単価の計算が {kaisuu} 回で収束しませんでした。最後の値で試算しています。",
                              "level": "WARN"},
    # ---- 受払表（services/ukeharai.py） ----
    "KIKAN_FUSEI": {"text": "期間が正しくありません（{kaishi}〜{shuuryou}）。開始日と終了日を年-月-日で、開始日が終了日と同じか前になるように入れてください。"},
    "CSV_SHURUI_FUSEI": {"text": "CSV の種類が正しくありません（{shurui}）。集計表（SHUUKEI）か明細（MEISAI）を選んでください。"},
    # ---- 品質の後処理（services/hinshitsu.py） ----
    "FUTEKIGOU_KIHYOU_ZUMI": {"text": "このロットには処置が終わっていない不適合 {futekigou_no} があります。その不適合の処置を決めてください。"},
    "FUTEKIGOU_SHOCHI_ZUMI": {"text": "不適合 {futekigou_no} はすでに処置（{shochi}）が決まっています。"},
    "SAGYOU_CHUU_SHOCHI": {"text": "ロット {genpinhyo_no} は作業中です（工程実績 {koutei_jisseki_no}）。"
                                   "工程実績入力で着手を取り消してから処置してください。"},
    "LOT_SHOCHI_FUKA": {"text": "ロット {genpinhyo_no} は{joutai}のため、処置できません。"},
    "SHOCHI_FUSEI": {"text": "処置の区分が正しくありません（{shochi_kbn}）。"},
    "HORYUU_KAIJO_FUKA": {"text": "ロット {genpinhyo_no} は不合格か、処置前の不適合があるため、保留だけを解除できません。"
                                  "処置（特別採用・リワーク・廃棄）を決めてください。"},
    "KENSA_MI_NYUURYOKU": {"text": "判定していない検査項目があります（項目 {koumoku}）。測定値か OK・NG を入れてください。"},
    "KENSA_HANTEI_FUSEI": {"text": "NG の検査項目があるため、総合判定を合格にできません（項目 {koumoku}）。"
                                   "不合格か条件付きを選ぶか、測定値・判定を見直してください。"},
}


# 着手時の検証で NG が複数あるときの重要度（前ほど重要）。画面は先頭の1つだけを見せる（DESIGN_NOTES の判断 34）。
# ロットそのものの状態（不合格・保留＝現物を保留置場へ）→ 所在（輸送中・使えない状態）→ 場所（拠点違い）→ 工程の順番。
JUUYOUDO = ["FUGOUKAKU", "HORYUU_CHUU", "KIGEN_GIRE", "YUSOU_CHUU", "LOT_SHIYOU_FUKA", "BUZAI_SHIYOU_CHUU", "HIKIATE_ZUMI", "JISSHI_KYOTEN_CHIGAI", "SHOZAI_CHIGAI",
            "HOUJINKAN_STEP", "KOUTEI_MIKANRYOU", "KOUTEI_SUBETE_KANRYOU"]


def juuyou_jun(errors: list) -> list:
    """NG（GyoumuError か to_dict() の dict）の list を重要度の順に並べ替えた新しい list（同じ重要度は元の順）。"""
    def code(e):
        return e.get("code") if isinstance(e, dict) else getattr(e, "code", "")
    rank = {c: i for i, c in enumerate(JUUYOUDO)}
    return sorted(errors, key=lambda e: rank.get(code(e), len(JUUYOUDO)))
