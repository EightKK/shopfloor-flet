# サービス API 一覧（画面から呼ぶ関数）

tools/gen_service_api.py が src/genpin/services/ の docstring から生成する。手で直さず、docstring を直して作り直すこと。

## 共通の約束
- すべて `async`。第1引数は `db`（`genpin.db.base.Database` の実装）。登録・更新をする関数は第2引数に `user`（ログイン中の利用者コード＝M_USER.LOGIN_ID）を取り、共通列の登録者・更新者に入れる。登録処理・更新処理には `KOUTEI_JISSEKI.KAISHI` のようなサービス関数の識別子が入る。
- 戻り値は dict または dict の list。キーは小文字の列名か、各関数の説明にある名前。値の型は docs/ARCHITECTURE.md §4（BIGINT→int、NUMERIC→Decimal、日時→ISO 8601 の UTC 文字列、日付→'YYYY-MM-DD'）。
- 数量の引数は Decimal・int・文字列のどれでもよい（内部で Decimal にする。float は使わない）。
- 業務エラーは `genpin.services.errors.GyoumuError`（属性 code・message・msg_no・level・detail、`to_dict()`）。message はそのまま画面に出せる日本語。msg_no は工程実績入力画面 第3版 06章のメッセージ一覧の No（06章に無いものは None）。level は 'ERROR'（赤・止める）か 'WARN'（橙・続けられる）。
- 区分値は英大文字コード。表示名は `genpin.schema.codes.label(コード種別, コード)`（DB を引かない）か `master.code_list(db, コード種別)`。列ごとのコード種別は `codes.COLUMN_CODES`。
- 複数表を更新する関数は内部で1トランザクション（`async with db.transaction()`）。失敗したら何も残らない。

## エラーコード一覧
| コード | 06章 No | 強さ | 文言（{ } は detail の値） |
|---|---|---|---|
| KOUTEI_MIKANRYOU | 1 | ERROR | 前の工程がまだ終わっていません。このロットは「{step_no} {koutei_mei}」が{joutai}のままです。{koutei_mei}の班長に、完了の登録を頼んでください。 |
| JISSHI_KYOTEN_CHIGAI | 2 | ERROR | この拠点ではできない工程です。「{koutei_mei}」は{kyoten_mei}で行います。現物を戻し、班長に移動の予定を確かめてください。 |
| HORYUU_CHUU | 3 | ERROR | このロットは保留中です（{riyuu}）。現物を保留置場に戻し、品質管理に連絡してください。 |
| FUGOUKAKU | 4 | ERROR | このロットは不合格です。処置が決まるまで先の工程に進めません。保留置場に置いてください。 |
| SOUCHI_KATASHIKI_CHIGAI | 5 | ERROR | この装置は使えません。{souchi_cd} は型式 {katashiki_cd} です。型式 {hitsuyou_katashiki} の装置をスキャンしてください。 |
| SOUCHI_KADOU_FUKA | 6 | ERROR | {souchi_cd} は{kadou_joutai}です。別の装置をスキャンするか、班長に確かめてください。 |
| BUZAI_HINMOKU_CHIGAI | 7 | ERROR | 品目が違います。読んだのは {yonda_itm_cd}。必要なのは {hitsuyou_mei} {hitsuyou_itm_cd}。棚に戻してください。 |
| BUZAI_SHIYOU_FUKA | 7 | ERROR | この部材は使えません。{genpinhyo_no} は{riyuu}です。棚に戻してください。 |
| BUZAI_SHIYOU_CHUU |  | ERROR | ロット {genpinhyo_no} は作業中の工程実績 {koutei_jisseki_no} の部材として読み込まれています。その作業を完了するか、着手を取り消してから操作してください。 |
| BUZAI_KANRYOU_FUKA |  | ERROR | 部材 {genpinhyo_no} が{riyuu}のため、完了できません。着手を取り消してから部材を読み直してください。 |
| BUZAI_FUSOKU | 8 | WARN | あと {fusoku} {tani}。もう1本スキャンしてください |
| SUURYOU_CHOUKA | 9 | ERROR | 残り {nokori}。入力済の合計が投入数を超えています。数え直して数量を直してください。 |
| TACHAKUSHU | 10 | WARN | このロットは{sagyousha_mei}さんが {chakushu_jikoku} から作業中です。一緒に作業するなら「作業に加わる」を押してください。 |
| TACHUUDAN | 10 | WARN | このロットは{sagyousha_mei}さんが {chakushu_jikoku} に着手し、中断しています。一緒に作業するなら「作業に加わる」を押してください。 |
| IDOU_HITSUYOU | 12 | WARN | {kyoten_mei}へ移動 |
| HYOUJUN_CHOUKA | 13 | WARN | 標準超過 |
| TORIKESHI_KANRYOU_ZUMI | 14 | ERROR | 完了を登録したあとは、ここでは取り消せません。班長に訂正を頼んでください。 |
| LOT_NASHI |  | ERROR | 現品票 {genpinhyo_no} が見つかりません。番号を確かめてください。 |
| SHOZAI_CHIGAI |  | ERROR | このロットは{kyoten_mei}にあります。現物の所在を確かめ、移動の到着を登録してから着手してください。 |
| YUSOU_CHUU |  | ERROR | このロットは輸送中です（{kyoten_mei}へ移動中）。到着を登録してから作業してください。 |
| LOT_SHIYOU_FUKA |  | ERROR | このロットは{joutai}のため、この操作はできません。 |
| KOUTEI_SUBETE_KANRYOU |  | ERROR | このロットは工程がすべて完了しています。 |
| SOUCHI_NASHI |  | ERROR | 装置 {souchi_cd} はこの拠点に登録されていません。装置の番号を確かめてください。 |
| SOUCHI_MI_SCAN |  | ERROR | 装置をスキャンしてください（型式 {hitsuyou_katashiki}）。 |
| SAGYOUSHA_NASHI |  | ERROR | 作業者 {sagyousha_cd} が見つかりません。作業者カードを確かめてください。 |
| SAGYOUSHA_JUUFUKU |  | ERROR | {sagyousha_mei}さんはすでにこの作業に入っています。 |
| SAGYOU_MI_SANKA |  | ERROR | この作業に加わっていません（{sagyousha_mei}さんが作業中）。「作業に加わる」を押してから操作してください。 |
| JISSEKI_NASHI |  | ERROR | 工程実績が見つかりません。 |
| JISSEKI_JOUTAI |  | ERROR | この工程実績は{joutai}のため、この操作はできません。 |
| BUZAI_JUUFUKU |  | ERROR | この部材の現品票（{genpinhyo_no}）はすでに読みました。 |
| BUZAI_HITSUYOU_NASHI |  | ERROR | この工程では部材を使いません。 |
| BUZAI_SUMI |  | ERROR | {hitsuyou_mei} {hitsuyou_itm_cd} は必要量に達しています。 |
| BUZAI_FUYOU |  | ERROR | {hitsuyou_mei} {hitsuyou_itm_cd} はこの数量では使いません（必要量 0）。スキャンしなくても完了できます。 |
| BUZAI_MI_SCAN |  | ERROR | 部材があと{nokori_tensuu}点あります。すべての部材をスキャンしてから完了を入力してください。 |
| SUURYOU_FUSOKU |  | ERROR | 残り {nokori}。入力済の合計が投入数と一致しません。残りの数量を入れてください。 |
| FURYOU_RIYUU_FUMEI |  | ERROR | 不良理由 {riyuu_cd} はこの工程では使えません。 |
| SUURYOU_FUSEI |  | ERROR | 数量が正しくありません（{suuryou}）。0以上の数を入れてください。 |
| RANK_FUMEI |  | ERROR | ランク {rank_cd} はこの工程の産出品目にありません。 |
| CHUUDAN_RIYUU_HITSUYOU |  | ERROR | 中断の理由を選んでください。 |
| HOUJINKAN_STEP |  | ERROR | 「{koutei_mei}」は法人間の出荷で終えるステップです。工程実績入力では着手できません。移動・出荷・受入で法人間の出荷を登録してください。 |
| IKISAKI_FUMEI |  | ERROR | 選んだ行き先はこのロットの行き先の候補にありません。 |
| IKISAKI_HENKOU_FUKA |  | ERROR | このロットはすでに次の工程に着手しているため、行き先を変えられません。 |
| KASHU_SHIYOU_ZUMI |  | ERROR | この完了で作ったロット {genpinhyo_no} は、すでに後の工程・移動・出荷で使われています。後の取引から順に取り消してください。 |
| HIKITSUGI_FUKA |  | ERROR | ロット {genpinhyo_no} は工程の途中にあるため、次の製品を選べません。製品BOP の工程がすべて終わり、在庫になったロットで選んでください。 |
| HIKITSUGI_SAKI_FUMEI |  | ERROR | 選んだ製品は、このロットの次の製品の候補にありません。 |
| HIKITSUGI_TORIKESHI_FUKA |  | ERROR | ロット {genpinhyo_no} は次の製品の工程に着手したか移動したため、次の製品を未定に戻せません。 |
| KANRYOU_TORIKESHI_SHOCHI_ZUMI |  | ERROR | ロット {genpinhyo_no} は不適合 {futekigou_no} で処置（{shochi}）が決まっているため、この完了を取り消せません（処置は取り消せません）。 |
| BUZAI_MODOSHI_FUKA |  | ERROR | 部材 {genpinhyo_no} は{riyuu}ため、この完了で使った数量を戻せません。後の取引から順に取り消してください。 |
| LOT_JOUTAI_FUSEI |  | ERROR | ロット {genpinhyo_no} の状態の組み合わせが正しくありません（{riyuu}）。この操作は記録していません。ロットの状態を確かめ、直らなければシステム管理者に連絡してください。 |
| HIKITSUGI_ZUMI |  | ERROR | ロット {genpinhyo_no} は次の製品に引き継いでいます。先に次の製品を未定に戻してください。 |
| SAIBAN_HANI_NASHI |  | ERROR | 拠点 {kyoten_cd} に使える現品票番号の範囲がありません。システム管理者に範囲の割り当てを頼んでください。 |
| GENPINHYO_NO_FUSEI |  | ERROR | 現品票番号 {genpinhyo_no} はこの拠点の番号範囲に無いか、すでに使われています。 |
| BOP_MI_SHOUNIN |  | ERROR | 製品BOP {itm_cd} 版{han} は承認済ではないため、仕掛を始められません。 |
| BOP_HINMOKU_CHIGAI |  | ERROR | 品目 {itm_cd} は製品BOPの最初のステップで扱わない品目です。 |
| MASTER_NASHI |  | ERROR | {taishou} {cd} が見つかりません。 |
| BUNKATSU_SUURYOU_FUSEI |  | ERROR | 切り出す数量の合計（{goukei}）がロットの数量（{genzai}）以上です。残す数量が必要です。 |
| KONSAI_FUKA |  | ERROR | 混載できません：{riyuu}。 |
| HENKAN_RIYUU_FUSEI |  | ERROR | {shubetsu}の理由を選んでください（{eraberu}）。 |
| SUURYOU_FUICCHI |  | ERROR | 入力の合計（{nyuuryoku}）と出力の合計（{shutsuryoku}）が一致しません。 |
| HORYUU_LOT_SOUSA_FUKA |  | ERROR | 保留中のロットはこの操作ができません。先に保留を解除してください。 |
| HOUJIN_CHIGAI_IDOU |  | ERROR | 法人が違う拠点へは移動伝票で動かせません。出荷と受入で登録してください。 |
| IDOU_SAKI_ONAJI |  | ERROR | 移動先が今の所在と同じです。 |
| IDOU_JOUTAI |  | ERROR | 移動伝票 {idou_denpyou_no} は{joutai}のため、この操作はできません。 |
| SHUKKA_SUURYOU_CHOUKA |  | ERROR | 出荷数量（{suuryou}）がロットの数量（{genzai}）を超えています。 |
| SHUKKA_SAKI_FUMEI |  | ERROR | 出荷先を指定してください（{shukkasaki_kbn}）。 |
| UKEIRE_ZUMI |  | ERROR | この出荷明細はすでに受入済みです（受入 {ukeire_no}）。 |
| UKEIRE_MOTO_FUSEI |  | ERROR | 受入元の指定が正しくありません：{riyuu}。 |
| HINMOKU_TAIOU_NASHI |  | ERROR | 品目 {itm_cd} に対応する受入法人の品目がありません（グループ共通品目の対応を登録してください）。 |
| REWORK_SENI_NASHI |  | ERROR | このロットの工程にはリワークの遷移ルールがありません。 |
| REWORK_CHUU |  | ERROR | ロット {genpinhyo_no} はリワーク中のため{sousa}できません。復帰先の工程を終えてから行ってください（リワークをやめるときは廃棄します）。 |
| REWORK_RANK_FUKUSUU |  | ERROR | リワーク中のロットは復帰先まで1ロットで流すため、ランクを1つにまとめて完了してください（{rank} に分かれています）。 |
| HORYUU_NASHI |  | ERROR | 解除できる保留がありません。 |
| KENSA_KIKAKU_NASHI |  | ERROR | 品目 {itm_cd} の工程 {koutei_cd} の検査規格がありません。 |
| TANI_KANSAN_NASHI |  | ERROR | {moto_tani} から {saki_tani} への換算がありません。品目 {itm_cd} の単位換算を登録してください。 |
| TANI_FUITCHI |  | ERROR | この工程の産出品目の単位がそろっていません（{tani}）。製品BOPの品目割当を確かめてください。 |
| TAISHOU_HINMOKU_CHIGAI |  | ERROR | {genpinhyo_no} は品目 {itm_cd} です。一緒に加工できるのは {hitsuyou_itm_cd} だけです。 |
| TAISHOU_TSUIKA_FUKA |  | ERROR | {genpinhyo_no} は一緒に加工できません（{riyuu}）。 |
| TAISHOU_TSUIKA_ZUMI |  | ERROR | {genpinhyo_no} はすでにこの作業の対象です。 |
| HOSHU_TAISHOU_GAI |  | ERROR | {table} は保守できる表ではありません。 |
| HOSHU_HISSU |  | ERROR | 「{koumoku}」を入れてください。 |
| HOSHU_ATAI_FUSEI |  | ERROR | 「{koumoku}」の値 {atai} が正しくありません（{riyuu}）。 |
| HOSHU_JUUFUKU |  | ERROR | 同じキーの{taishou}がすでにあります。コードなどを変えてください。 |
| HOSHU_SANSHOU_NASHI |  | ERROR | {taishou}の参照先が見つかりません。 |
| HOSHU_KASANARI |  | ERROR | {taishou}の範囲がほかの行と重なっています。 |
| HOSHU_CHECK |  | ERROR | {taishou}を保存できません（{riyuu}）。 |
| HOSHU_SANSHOU_ARI |  | ERROR | この{taishou}は使われているため削除できません（{sanshou}）。 |
| HOSHU_HAN_KOTEI |  | ERROR | {taishou}の版が{joutai}のため変更できません。「新しい版」を作って変更してください。 |
| HOSHU_HAN_MIKANSEI |  | ERROR | 承認できません（{riyuu}）。 |
| HOSHU_HAN_TEKIYOU_MIRAI |  | ERROR | {taishou}の版{han}は適用開始日 {tekiyou_kaishi_bi} が今日（{kyou}）より先のため、まだ承認できません。適用開始日が来てから承認するか、適用開始日を今日以前に直してください。 |
| HOSHU_HAN_GROUP_SAKUSEI_CHUU |  | ERROR | 製品BOP {itm_cd} 版{han} は作成中の工程グループ（{groups}）を使っているため承認できません。先に工程グループを承認してください。 |
| HOSHU_HAN_KORITSU |  | ERROR | 承認できません。{basho} に、今の工程グループの版に無い工程を指す品目の割当などが {kensuu} 件あります（{uchiwake}）。 |
| BOP_TSUKEKAE_FUKA |  | ERROR | 工程グループを {group} に変えられません。{koutei} の{shurui} {kensuu} 件の移す先の工程が決まりません。先に{hazusu}を外すか、同じ工程のある版を選んでください。 |
| HOSHU_HAN_SAKUSEI_CHUU_ARI |  | ERROR | {taishou}には作成中の版{han}があります。新しい版は作らずに、その版を直すか、削除してから作ってください。 |
| BOP_WARIATE_JUUFUKU |  | ERROR | この工程にはもう {hinmoku}（{kbn}）があります。数量などを変えるときは、その行を選んで「直す」を押してください。 |
| HOSHU_TORIKOMI_ERR |  | ERROR | 取込めませんでした（{kensuu}件のエラー。何も登録していません）：{ichiran} |
| TORIKOMI_FILE_FUSEI |  | ERROR | ファイルを読めません：{riyuu} |
| HAIBUN_ZUMI |  | ERROR | {genpinhyo_no} は出荷準備 {shukka_no} に配分済みです。その出荷を確定するか、配分を取り消してください。 |
| HAIBUN_ZAIKO_FUSOKU |  | ERROR | {itm_cd} の配分できる在庫が足りません（必要 {hitsuyou}、配分できる {kanou}）。 |
| HAIBUN_GYOU_NASHI |  | ERROR | 配分する品目と数量を入れてください。 |
| SHUKKA_JOUTAI |  | ERROR | 出荷 {shukka_no} は{joutai}のため、この操作はできません。 |
| PICKING_TAISHOU_GAI |  | ERROR | {genpinhyo_no} はこの出荷に配分されていません。配分したロット（{kouho}）を取ってください。 |
| PICKING_MI |  | ERROR | ピッキングが終わっていません（残り {nokori} ロット）。出荷場にそろえてから確定してください。 |
| SHUKKABA_NASHI |  | ERROR | 拠点 {kyoten_cd} に出荷場（保管場所の区分＝出荷場）がありません。 |
| TANAOROSHI_JISSHI_CHUU |  | ERROR | 拠点 {kyoten_cd} では棚卸 {tanaoroshi_no} を実施中です。先に確定してください。 |
| TANAOROSHI_TAISHOU_GAI |  | ERROR | {genpinhyo_no} はこの棚卸の拠点（{kyoten_cd}）のロットではありません。 |
| TORIKESHI_RIYUU_NASHI |  | ERROR | 取消の理由を入れてください。 |
| TORIKESHI_ATO_SHIYOU |  | ERROR | ロット {genpinhyo_no} はこの{torihiki}の後に{nani} {no} で使われているため、取り消せません。{tsugi} |
| TORIKESHI_AITE_UKEIRE_ZUMI |  | ERROR | 出荷 {shukka_no} のロット {genpinhyo_no} は相手が受け入れています（受入 {ukeire_no}）。先に受入 {ukeire_no} を取り消してください。 |
| TORIKESHI_SHIME_ZUMI |  | ERROR | {torihiki} {no} は締めた月（{nengetsu}）に入っているため、取り消せません。 |
| TORIKESHI_SHOCHI_ZUMI |  | ERROR | ロット {genpinhyo_no} は不適合 {futekigou_no} で処置（{shochi}）が決まっているため、取り消せません（処置は取り消せません）。 |
| TORIKESHI_FUKA |  | ERROR | {torihiki} {no} は取り消せません：{riyuu}。 |
| UKEIRE_JOUTAI |  | ERROR | 受入 {ukeire_no} は{joutai}のため、この操作はできません。 |
| HIKIATE_ZUMI |  | ERROR | {genpinhyo_no} は受注 {juchu_no} に引き当てられています（引当 {hikiate}、ほかに使える数量 {aki}）。先に受注の引当を外すか、引き当てていない数量の範囲で使ってください。 |
| HIKIATE_ZUMI_IDOU |  | ERROR | {genpinhyo_no} は受注 {juchu_no} に引き当てられています。移動はロット全量で動くため、先に受注の引当を外してください。 |
| JUCHU_MEISAI_NASHI |  | ERROR | 受注の明細（品目・数量・納期）を入れてください。 |
| JUCHU_SAKI_FUMEI |  | ERROR | 受注先が正しくありません（{riyuu}）。 |
| JUCHU_HINMOKU_FUSEI |  | ERROR | 品目 {itm_cd} は受注できません（{riyuu}）。 |
| JUCHU_NOUKI_FUSEI |  | ERROR | 日付が正しくありません（{hizuke}）。年-月-日で入れてください。 |
| JUCHU_JOUTAI |  | ERROR | 受注 {juchu_no} の行 {gyou_no} は{joutai}のため、この操作はできません。 |
| JUCHU_SUURYOU_KAGEN |  | ERROR | 受注数を {suuryou} にできません。出荷済 {shukka} と出荷準備中 {junbi} の合計 {kagen} より少なくできません。 |
| JUCHU_TORIKESHI_FUKA |  | ERROR | 受注 {juchu_no} の行 {gyou_no} は出荷済か出荷準備中の数量があるため取り消せません。残りは「打ち切り」で完了にしてください。 |
| JUCHU_JUNBI_CHUU |  | ERROR | 受注 {juchu_no} の行 {gyou_no} は出荷準備中（{shukka_no}）です。先に出荷を確定するか、出荷準備を取り消してください。 |
| JUCHU_NIJUU |  | ERROR | 顧客注文番号 {kokyaku_chuumon_no} の受注はすでにあります（{juchu_no}）。 |
| HIKIATE_TAISHOU_GAI |  | ERROR | {genpinhyo_no} は引き当てられません（{riyuu}）。 |
| HIKIATE_CHOUKA |  | ERROR | 引当が多すぎます。行 {gyou_no} の引当待ちは {hitsuyou} です（指定 {goukei}）。 |
| HIKIATE_AKI_FUSOKU |  | ERROR | {genpinhyo_no} の引当できる数量は {aki} です（指定 {suuryou}）。 |
| HIKIATE_NASHI |  | ERROR | 受注 {juchu_no} に出荷準備できる引当がありません。先にロットを引き当ててください。 |
| JUCHU_TORIKOMI_ERR |  | ERROR | 受注を取込めませんでした（{kensuu}件のエラー。何も登録していません）：{ichiran} |
| JUCHU_NOUKI_OKURE |  | WARN | 納期 {nouki_bi} を過ぎています（残 {zan}）。 |
| JUCHU_HIKIATE_FUSOKU |  | WARN | 納期 {nouki_bi}（{made}）で、引当が {fusoku} 足りません。 |
| JUCHU_JIDOU_KAIJO |  | WARN | {genpinhyo_no} の引当 {suuryou} を自動で外しました（{riyuu}）。再引当してください。 |
| SEIZOU_SHIJI_JOUTAI |  | ERROR | 製造指示 {seizou_shiji_no} は{joutai}のため、この操作はできません。 |
| SEIZOU_SHIJI_CHOUKA |  | ERROR | 製造指示 {seizou_shiji_no} の残り（指示数量 − 着手分）は {nokori} {tani} です（指定 {suuryou}）。数量を減らすか、指示数量を変えてください。 |
| SEIZOU_SHIJI_FUICCHI |  | ERROR | 製造指示 {seizou_shiji_no} と{koumoku}が違います（指示：{shiji}、指定：{shitei}）。 |
| SEIZOU_HAN_HENKOU_FUKA |  | ERROR | 製造指示 {seizou_shiji_no} は着手済み（{chakushu} {tani}）のため、製品BOP の版を変えられません。 |
| SEIZOU_HAN_FUSEI |  | ERROR | 製品BOP 版{han}（{itm_cd}）は製造指示 {seizou_shiji_no} の製品 {shiji_itm_cd} の版ではありません。同じ製品の承認済の版を選んでください。 |
| SEIZOU_SUURYOU_KAGEN |  | ERROR | 指示数量を {suuryou} にできません。着手分（発行・引継ぎ）の {chakushu} より少なくできません。 |
| SEIZOU_TORIKESHI_FUKA |  | ERROR | 製造指示 {seizou_shiji_no} はロットを充てた（発行・引継ぎ）ため取り消せません。残りを止めるときは打切りにしてください。 |
| SEIZOU_HIKITSUGI_CHOUKA |  | ERROR | 製造指示 {seizou_shiji_no} の残り（指示数量 − 着手分）は {nokori} {tani} で、{genpinhyo_no} の {suuryou} {tani} を充てると作りすぎになります。ロットを分割するか、指示数量を変えてください。 |
| SEIZOU_RIYUU_NASHI |  | ERROR | 打切りの理由を入れてください。 |
| SEIZOU_HIZUKE_FUSEI |  | ERROR | 日付が正しくありません（{hizuke}）。年-月-日で入れてください。 |
| SEIZOU_KYOTEN_FUSEI |  | ERROR | 拠点 {kyoten_cd} は製品BOPの法人の拠点ではないため、製造拠点にできません。 |
| SEIZOU_JUCHU_FUSEI |  | ERROR | 受注 {juchu_no} の行 {gyou_no} から製造指示を作れません（{riyuu}）。 |
| SEIZOU_NOUKI_OKURE |  | WARN | 納期 {nouki_bi} を過ぎています（未完了 {zan}）。 |
| SEIZOU_OKURE_MIKOMI |  | WARN | {genpinhyo_no} は残りの工程の標準LTで {mikomi_bi} に終わる見込みで、納期 {nouki_bi} に遅れます。 |
| SEIZOU_HAKKOU_OKURE |  | WARN | 着手期限 {kigen_bi}（納期 {nouki_bi} − 標準LT {lt} 日）を過ぎて、未着手が {mi_chakushu} 残っています。 |
| SEIZOU_RYOUHIN_NASHI |  | WARN | 着手した {chakushu} を流し終えましたが、良品が出来ていません{ushinai}。作り直すときは新しい製造指示を登録し、この指示は理由を入れて打切りにしてください。 |
| SOUCHI_JOUTAI_FUSEI |  | ERROR | 装置の状態 {joutai} は選べません。 |
| SOUCHI_RIYUU_HITSUYOU |  | ERROR | {joutai}にする理由を選んでください。 |
| SOUCHI_JOUTAI_ONAJI |  | ERROR | {souchi_cd} はすでに{joutai}です。 |
| SOUCHI_JOUTAI_HOSHU_FUKA |  | ERROR | {souchi_cd} の稼働状態はマスタ保守では変えられません（今は{joutai}）。設備の画面で変えてください。 |
| SOUCHI_KIKAN_FUSEI |  | ERROR | 集計の期間が正しくありません。開始を終了より前にしてください。 |
| KIGEN_GIRE |  | ERROR | ロット {genpinhyo_no} は使用期限（{kigen}）を過ぎています。品質管理に使用期限の見直しか処置（廃棄など）を頼んでください。 |
| KIGEN_FUSEI |  | ERROR | 使用期限（{kigen}）が製造日（{seizou_bi}）より前です。日付を見直してください。 |
| KIGEN_RIYUU_NASHI |  | ERROR | 使用期限を変える理由を入れてください。 |
| KIGEN_ONAJI |  | ERROR | 使用期限が今と同じです（{kigen}）。 |
| KIGEN_HENKOU_FUKA |  | ERROR | ロット {genpinhyo_no} は{joutai}のため、使用期限を変えられません。 |
| SHUKKA_KENSA_MI |  | ERROR | ロット {genpinhyo_no} は出荷前検査が済んでいません（品質：{hinshitsu}）。品質・訂正で検査結果（合格・条件付き）を記録してから顧客へ出荷してください。 |
| KOKYAKU_SHUKKA_ZAIKO_NOMI |  | ERROR | ロット {genpinhyo_no} は{joutai}です。顧客へは工程を終えた在庫だけを出荷できます。 |
| KANBAN_HOJUU_NASHI |  | ERROR | {hin}（{kyoten_cd}）のかんばんに補充待ちがありません（枚数 {maisuu}、仕掛 {shikakari}、在庫 {zaiko}）。 |
| KANBAN_FUICCHI |  | ERROR | {hin}（{kyoten_cd}）のかんばんと{koumoku}が違います（設定：{settei}、指定：{shitei}）。 |
| KANBAN_SHIJI_DOUJI |  | ERROR | かんばんと製造指示は同時に指定できません。どちらか一方で発行してください。 |
| KANBAN_BOP_NASHI |  | ERROR | {itm_cd} に今日使える承認済の製品BOP がありません。製品BOP を承認してください。 |
| KANBAN_HAKKOU_HINMOKU |  | ERROR | {itm_cd} の製品BOP（版{han}）の最初のステップの品目から、発行する品目が決まりません。発行する品目を選んでください。 |
| KANBAN_JUUFUKU |  | ERROR | 拠点 {kyoten_cd} の {itm_cd} のかんばんはもう登録されています。登録済の設定を変えてください。 |
| KANBAN_KYOTEN_FUSEI |  | ERROR | 拠点 {kyoten_cd} は品目の法人の自社拠点ではないため、かんばんを置けません。 |
| KANBAN_MAISUU_FUSEI |  | ERROR | 枚数が正しくありません（{maisuu}）。1以上の整数を入れてください。 |
| KANBAN_HAKKOU_SUURYOU_NASHI |  | ERROR | 発行する品目が対象品目と違うため、発行数量を入れてください。 |
| TANKA_FUSEI |  | ERROR | 単価が正しくありません（{tanka}）。0以上の数を入れてください。 |
| TANKA_SHIME_ZUMI |  | ERROR | 受入 {ukeire_no} は {nengetsu} の月次締めに入っているため、単価を直せません。 |
| TANKA_MASTER_SHIME_ZUMI |  | ERROR | {taishou}の有効開始日 {tekiyou_kaishi_bi} は月次締めが済んだ {nengetsu} 以前のため、登録・変更・削除できません。有効開始日を {tsugi} 以後にした行を足してください。 |
| NENGETSU_FUSEI |  | ERROR | 月が正しくありません（{nengetsu}）。年-月（例 2026-11）で入れてください。 |
| KINGAKU_KIKAN |  | ERROR | 金額は1か月ごとに出します（{kaishi}〜{shuuryou}）。期間を月の初日から末日にしてください。 |
| SHIME_ZUMI |  | ERROR | 法人 {houjin_cd} の {nengetsu} は月次締めが済んでいます（締め戻しはできません）。 |
| SHIME_JUNBAN |  | ERROR | {nengetsu} は締められません。先に {mae} を締めてください（古い月から順に締めます）。 |
| SHIME_TOUGETSU |  | ERROR | {nengetsu} はまだ終わっていないため締められません（拠点 {kyoten_cd} の今日を含む月かその後）。 |
| SHIME_KAKE |  | ERROR | {nengetsu} は単価・賃率が欠けているため締められません（{kensuu} 件：{naiyou}）。受入の単価か賃率のマスタを入れてから締めてください。 |
| GENKA_TANKA_NASHI |  | WARN | 受入 {ukeire_no}（{genpinhyo_no}）の単価が入っていません。0円で試算しています。 |
| GENKA_CHINRITSU_NASHI |  | WARN | 工程実績 {koutei_jisseki_no} の賃率がありません（{kyoten_cd}・作業区 {sagyouku_cd}・{hizuke}）。加工費を0円で試算しています。 |
| GENKA_TANKA_KIMARAZU |  | WARN | 受の数量が無いため平均単価が決まりません。払出・棚卸調整を0円で評価しています。 |
| GENKA_SHUUSOKU_SHINAI |  | WARN | 平均単価の計算が {kaisuu} 回で収束しませんでした。最後の値で試算しています。 |
| KIKAN_FUSEI |  | ERROR | 期間が正しくありません（{kaishi}〜{shuuryou}）。開始日と終了日を年-月-日で、開始日が終了日と同じか前になるように入れてください。 |
| CSV_SHURUI_FUSEI |  | ERROR | CSV の種類が正しくありません（{shurui}）。集計表（SHUUKEI）か明細（MEISAI）を選んでください。 |
| FUTEKIGOU_KIHYOU_ZUMI |  | ERROR | このロットには処置が終わっていない不適合 {futekigou_no} があります。その不適合の処置を決めてください。 |
| FUTEKIGOU_SHOCHI_ZUMI |  | ERROR | 不適合 {futekigou_no} はすでに処置（{shochi}）が決まっています。 |
| SAGYOU_CHUU_SHOCHI |  | ERROR | ロット {genpinhyo_no} は作業中です（工程実績 {koutei_jisseki_no}）。工程実績入力で着手を取り消してから処置してください。 |
| LOT_SHOCHI_FUKA |  | ERROR | ロット {genpinhyo_no} は{joutai}のため、処置できません。 |
| SHOCHI_FUSEI |  | ERROR | 処置の区分が正しくありません（{shochi_kbn}）。 |
| HORYUU_KAIJO_FUKA |  | ERROR | ロット {genpinhyo_no} は不合格か、処置前の不適合があるため、保留だけを解除できません。処置（特別採用・リワーク・廃棄）を決めてください。 |
| KENSA_MI_NYUURYOKU |  | ERROR | 判定していない検査項目があります（項目 {koumoku}）。測定値か OK・NG を入れてください。 |
| KENSA_HANTEI_FUSEI |  | ERROR | NG の検査項目があるため、総合判定を合格にできません（項目 {koumoku}）。不合格か条件付きを選ぶか、測定値・判定を見直してください。 |

## genpinhyo.py

現品票：採番・発行（仕掛開始）・再発行。

### `genpinhyo.hakkou(db: Database, user: str, *, seihin_bop_id: int, hinmoku_id: int, suuryou, kyoten_cd: str | None = None, gaibu_shiji_no: str | None = None, genpinhyo_no: str | None = None, youto: str = NORMAL, seizou_shiji_no: str | None = None, kanban_id: int | None = None) -> dict`

```text
現品票を発行して仕掛を始める（仕掛開始）。

引数:
    seihin_bop_id … 製品BOP（版）。承認済であること。廃止の版は、その版で登録した未完了の製造指示を seizou_shiji_no に
                    指定したときだけ使える（登録済みの指示は登録したときの版で作り切る。DESIGN_NOTES 219）
    hinmoku_id    … 品目。最初のステップの品目割当（投入または産出）にあること（割当が無ければ不問）
    suuryou       … 数量（基準単位。Decimal か文字列）
    kyoten_cd     … 発行拠点。省略時は最初のステップの実施拠点
    gaibu_shiji_no… 外部指示番号（参照のみ。検証・集計に使わない）
    genpinhyo_no  … 事前印刷のラベル番号を使うとき（拠点の範囲内で未使用であること）
    youto         … 用途 NORMAL/SAMPLE/EVAL
    seizou_shiji_no … 製造指示（任意）。未完了で、製品BOP・品目・発行拠点が指示と同じで、着手分＋この数量が指示数量以下で
                      あること（着手分＝発行・引継ぎ）。ロットを指示に紐づけ、充当（発行）を記録し、指示の完了を見直す
                      （DESIGN_NOTES 162・164・187）
    kanban_id     … かんばん（任意。製造指示と同時には指定できない）。製品BOP（今日使う版）・品目・発行拠点・数量が設定どおりで、
                      同じトランザクションで数え直した補充待ちが 1 以上であること（DESIGN_NOTES 193）
記録: T_LOT（仕掛中・未判定・最初のステップの待ち。製造指示）、T_GENPINHYO_HAKKOU_RIREKI（仕掛開始）、
      T_LOT_UKEHARAI（産出＋、発生元＝現品票発行）、T_LOT_KOUTEI_RIREKI（到着）、T_SEIZOU_SHIJI_JUUTOU（製造指示のとき）
戻り値: {'lot': lot_summary, 'genpinhyo_no', 'koutei': {'step_no','koutei_mei','jisshi_kyoten_cd','jisshi_kyoten_mei'},
         'genpinhyo_hakkou_rireki_id', 'seizou_shiji_no', 'kanban_id'}
例外: BOP_MI_SHOUNIN, BOP_HINMOKU_CHIGAI, SAIBAN_HANI_NASHI, GENPINHYO_NO_FUSEI,
      SEIZOU_SHIJI_JOUTAI, SEIZOU_SHIJI_FUICCHI, SEIZOU_SHIJI_CHOUKA（製造指示を指定したとき）、
      KANBAN_SHIJI_DOUJI, KANBAN_FUICCHI, KANBAN_HOJUU_NASHI, KANBAN_BOP_NASHI, KANBAN_HAKKOU_HINMOKU（かんばんを指定したとき）
```

### `genpinhyo.hakkou_rireki(db: Database, genpinhyo_no: str) -> list[dict]`

```text
現品票の発行履歴（古い順）。

戻り値: [{'genpinhyo_hakkou_rireki_id','hakkou_kbn','hakkou_nichiji','kyoten_cd','tourokusha'}]
```

### `genpinhyo.lot_shousai(db: Database, genpinhyo_no: str) -> dict`

```text
ロット（現品票）の要約を返す（画面の「ロット詳細」の見出し用）。戻り値: lot_summary＋品目区分（hinmoku_kbn）・BOP・
現在ステップ
```

### `genpinhyo.saiban(db: Database, user: str, kyoten_cd: str) -> dict`

```text
拠点の採番範囲（M_SAIBAN_HANI）から現品票番号を1つ取る（番号だけ予約したいとき）。

引数: user＝利用者コード、kyoten_cd＝拠点コード
戻り値: {'genpinhyo_no': 'JP1-0004821803', 'saiban_hani_id': int}
例外: SAIBAN_HANI_NASHI（使える範囲が無い）
```

### `genpinhyo.saihakkou(db: Database, user: str, genpinhyo_no: str, kyoten_cd: str) -> dict`

```text
現品票を再発行する（番号は変えない。発行履歴に再発行の行を足すだけ）。

戻り値: {'genpinhyo_no', 'genpinhyo_hakkou_rireki_id', 'hakkou_kaisuu'（この番号の発行回数）}
```

## koutei_jisseki.py

工程実績：作業リスト、ロットの読込、着手時の検証、開始、作業者追加、部材照合、中断・再開、不良、保留、完了、
行き先の決定、次の製品BOPへの引継ぎ、着手の取消、完了の取消、リワーク指示、検査結果。

画面との対応は工程実績入力画面 第3版（03〜06章）。
人・装置・時間は T_KOUTEI_JISSEKI 系に、物の変化（系譜と数量）は T_LOT_HENKAN と T_LOT_UKEHARAI に記録する。

### `koutei_jisseki.buzai_scan(db: Database, user: str, koutei_jisseki_id: int, genpinhyo_no: str, suuryou=None, *, sagyousha_cd: str | None = None) -> dict`

```text
部材の現品票を照合する。照合OKの行だけを T_KOUTEI_JISSEKI_LOT（区分＝投入部材）に保存する。

使用量の既定＝min(その品目の不足量, 部材ロットの使える数量)。suuryou を渡せばその値（不足量を上限）。
使える数量＝現在数量 − ほかの作業中（着手・中断）の工程実績がすでに読み込んだ数量（DESIGN_NOTES 95）。
部材の数量はまだ減らさない（完了時のロット変換で減らす）。読み込んだ部材ロットは、完了か着手の取消まで
移動・出荷・分割・統合・配分・処置・着手ができない（BUZAI_SHIYOU_CHUU）。
戻り値: {'status': 'OK'|'FUSOKU', 'genpinhyo_no', 'suuryou'（今回の使用量）, 'buzai': 該当品目の行（_buzai_list の形）,
         'message': None | BUZAI_FUSOKU の to_dict（06章 No8「あと 0.39 L。もう1本スキャンしてください」）,
         'buzai_list': 全部材の行, 'nokori_tensuu': 未完了の品目数}
例外: BUZAI_HINMOKU_CHIGAI（No7。記録しない）、BUZAI_SHIYOU_FUKA（保留中・不合格・消費済・着手中・
      ほかの作業で使い切り など。No7）、SAGYOU_MI_SANKA（sagyousha_cd を渡し、その作業者がこの作業に加わっていない。
      DESIGN_NOTES 231）、KIGEN_GIRE（使用期限切れ）、HAIBUN_ZUMI（出荷の準備に配分済み）、HIKIATE_ZUMI（受注の引当を割る）、BUZAI_JUUFUKU、BUZAI_SUMI、BUZAI_FUYOU（必要量が 0。DESIGN_NOTES 216）、BUZAI_HITSUYOU_NASHI、JISSEKI_JOUTAI、LOT_NASHI
```

### `koutei_jisseki.chakushu_torikeshi(db: Database, user: str, koutei_jisseki_id: int, *, sagyousha_cd: str | None = None) -> dict`

```text
着手を取り消す（完了前に限る）。工程実績＝取消、ロット＝待ち、照合済みの部材の行と工程実績不良は無効（論理削除）にする。

引数: sagyousha_cd＝端末で操作する作業者。渡すと、この作業に加わっていなければ SAGYOU_MI_SANKA（他の人の作業と部材の
      照合を加わらずに消さない。DESIGN_NOTES 257）。渡さない呼び出し（班長の代行・品質・訂正・サンプル・テスト）は照合しない
記録: T_LOT_KOUTEI_RIREKI（取消による戻り）
戻り値: {'koutei_jisseki_id', 'joutai_kbn': 'CANCELLED', 'lot': lot_summary}
例外: TORIKESHI_KANRYOU_ZUMI（06章 No14）、JISSEKI_JOUTAI、SAGYOU_MI_SANKA
```

### `koutei_jisseki.chuudan(db: Database, user: str, koutei_jisseki_id: int, chuudan_riyuu_cd: str, *, sagyousha_cd: str | None = None) -> dict`

```text
中断：作業中の区間を中断理由つきで閉じ、工程実績を中断にする（ロットは着手中のまま）。
理由が装置異常なら、使っている装置（稼働のもの）を停止（理由＝故障）にし、装置状態履歴にこの工程実績を結ぶ。同じ装置で作業中の
ほかの工程実績も中断になる（souchi.chuudan_teishi。DESIGN_NOTES 179）。

戻り値: _jisseki_view の dict ＋ 'souchi_teishi': [停止にした装置コード]
引数: sagyousha_cd＝端末で操作する作業者。渡すと、この作業に加わっていなければ SAGYOU_MI_SANKA（DESIGN_NOTES 231）
例外: CHUUDAN_RIYUU_HITSUYOU、JISSEKI_JOUTAI、SAGYOU_MI_SANKA
```

### `koutei_jisseki.furyou_touroku(db: Database, user: str, koutei_jisseki_id: int, furyou: dict, *, sagyousha_cd: str | None = None) -> dict`

```text
作業中の不良を理由ごとに数える（右の「不良」）。渡した理由の数で置き換える（0 の理由は行を消す）。

引数: furyou＝{不良理由コード: 数}（例 {'DAKON': 3, 'IBUTSU': 1}）
数量の受払はまだ動かさない（完了時に分割または変換の出力で切り出す）。
戻り値: {'furyou': {理由コード: Decimal}, 'goukei': Decimal}
sagyousha_cd＝端末で操作する作業者。渡すと、この作業に加わっていなければ SAGYOU_MI_SANKA（DESIGN_NOTES 231）
例外: FURYOU_RIYUU_FUMEI、SUURYOU_FUSEI、JISSEKI_JOUTAI、SAGYOU_MI_SANKA
```

### `koutei_jisseki.hikitsugi(db: Database, user: str, genpinhyo_no: str, seihin_bop_id: int, *, seizou_shiji_no: str | None = None) -> dict`

```text
ロットを次の製品BOP に引き継ぐ（選び直しも同じ）。同じロット・同じ現品票番号のまま、製品BOP を付け替えて
その最初のステップの待ちにする。

製造指示（DESIGN_NOTES 186・188）：ロットは前の指示から外れる（前の指示は T_LOT.MAE_SEIZOU_SHIJI_ID に残し、取消で戻す）。
seizou_shiji_no を指定すると、ロットをその指示に付け替え、ロットの数量を指示の着手分に数える（製造指示充当＝引継ぎ）。
指示は候補の 'shiji' にあるもの（未完了・製品BOP・品目・製造拠点＝所在拠点・単位が同じ）で、着手分＋ロットの数量が
指示数量以下であること。None は指示なしで引き継ぐ。引き継いだ直後のロットを同じ製品で呼ぶと指示だけを選び直す。
記録: T_LOT（製品BOP・現在の使用箇所・ステップ、工程状態＝待ち、物理状態＝仕掛中、製造指示・引継ぎ前の製造指示）、
      T_LOT_KOUTEI_RIREKI（事象＝引継ぎ：引き継ぐ元の位置、続けて 到着：次の製品の最初のステップ）、
      T_SEIZOU_SHIJI_JUUTOU（引継ぎ。選び直しでは前の行を論理削除）
戻り値: {'lot': lot_summary, 'hikitsugi': 選んだ候補（hikitsugi_kouho の 'kouho' の1つ）, 'seizou_shiji_no'}
例外: HIKITSUGI_FUKA（対象外）、HIKITSUGI_SAKI_FUMEI（候補に無い）、FUGOUKAKU、HORYUU_CHUU、HIKIATE_ZUMI（受注の引当がある）、
      SEIZOU_SHIJI_JOUTAI、SEIZOU_SHIJI_FUICCHI、SEIZOU_HIKITSUGI_CHOUKA（製造指示を指定したとき）、REWORK_CHUU、
      BOP_MI_SHOUNIN（廃止の版へ指示なしで）
```

### `koutei_jisseki.hikitsugi_kouho(db: Database, genpinhyo_no: str) -> dict`

```text
次の製品（製品BOP）の候補。製品BOP の工程がすべて終わって在庫になったロット（次の製品が未定）と、
引き継いだ直後のロット（選び直す・未定に戻すとき）が対象。自動では引き継がない（選ぶまで在庫のまま）。

戻り値: {'lot': lot_summary, 'joutai': 'MACHI'（未定）|'SUMI'（引継ぎ直後）|None（対象外）,
         'kouho': [{'seihin_bop_id','han','itm_cd','sub1','hinmoku_mei','hinmoku_kbn'（次の製品）,
                    'bop_shiyou_kasho_id','koutei_group_step_id','step_no','koutei_cd','koutei_mei','koutei_group_mei',
                    'step_shubetsu_kbn','jisshi_kyoten_id','jisshi_kyoten_cd','jisshi_kyoten_mei'（最初の工程）,
                    'idou_hitsuyou'（実施拠点が今の所在と違う）,'genzai'（いま引き継いでいる製品）,
                    'kyuuhan'（廃止の版。その版の製造指示を選んだときだけ引き継げる。DESIGN_NOTES 219）,
                    'shiji': [{'seizou_shiji_no','nouki_bi','yuusendo_kbn','shiji_suuryou','chakushu_suu','nokori','tani',
                               'tariru'（ロットの数量 ≤ 残り）,'genzai'（いま充てている指示）}]（選べる製造指示。優先度→納期）,
                    'shiji_kitei'（最初に選んでおく指示の番号。無ければ None）}],
         'seizou_shiji_no'（ロットのいまの製造指示）,
         'errors': [GyoumuError.to_dict()]（不合格・保留中＝候補は出すが選べない）, 'torikeshi_dekiru': bool}
```

### `koutei_jisseki.hikitsugi_machi(db: Database, kyoten_cd: str) -> list[dict]`

```text
次の製品の選択待ち（作業リストのタブ「次の製品待ち」）：この拠点の在庫のうち、製品BOP の工程がすべて終わり、
次の製品の候補があるロット。

戻り値: [{'lot_id','genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','horyuu_flg','hinshitsu_joutai_kbn',
          'kouho': hikitsugi_kouho の 'kouho'（候補は1つ以上）}]（現品票番号の順）
```

### `koutei_jisseki.hikitsugi_torikeshi(db: Database, user: str, genpinhyo_no: str) -> dict`

```text
引き継いだ直後のロットを、次の製品が未定の状態（引き継ぐ元の製品BOP の最後のステップを終えた在庫）に戻す。
製造指示は引継ぎ前の指示に戻し、引継ぎで充てた分（製造指示充当）を取り消す（DESIGN_NOTES 188）。

記録: T_LOT（元の製品BOP・使用箇所・ステップ、工程状態＝完了、物理状態＝在庫、製造指示）、T_LOT_KOUTEI_RIREKI（取消による戻り）、
      T_SEIZOU_SHIJI_JUUTOU（論理削除）
戻り値: {'lot': lot_summary}
例外: HIKITSUGI_TORIKESHI_FUKA（着手・移動の後など、引き継いだ直後でない）
```

### `koutei_jisseki.horyuu(db: Database, user: str, genpinhyo_no: str, horyuu_riyuu_kbn: str, bikou: str | None = None, futekigou_id: int | None = None) -> dict`

```text
保留：T_LOT_HORYUU を登録し HORYUU_FLG＝1。作業中の工程実績があれば入力済みの内容で中断にする。
受注に引き当てたロットなら、その引当（引当中）を自動で外す（止めない。DESIGN_NOTES 125）。

引数: horyuu_riyuu_kbn＝QUALITY/CUSTOMER/INVEST/OTHER、bikou＝画面に出す説明（例「品質の調査」）
戻り値: {'lot_horyuu_id', 'lot': lot_summary, 'chuudan_koutei_jisseki_id': int|None,
         'jidou_kaijo': [{'juchu_no','gyou_no','genpinhyo_no','suuryou','riyuu'}]（自動で外した引当）}
```

### `koutei_jisseki.horyuu_chuudan(db: Database, user: str, shori: str, lot_id: int, now) -> int | None`

```text
保留にしたロットを対象にした作業中（着手）の工程実績があれば、入力済みの内容で中断にする（区間を閉じる。作業時間に
数えない）。保留（horyuu）とトレースの一括保留が使う（DESIGN_NOTES 159）。戻り値: 中断にした工程実績のID（無ければ None）
```

### `koutei_jisseki.horyuu_kaijo(db: Database, user: str, genpinhyo_no: str) -> dict`

```text
保留の解除：解除されていない保留をすべて解除し HORYUU_FLG＝0。戻り値: {'kaijo_kensuu', 'lot': lot_summary}
```

### `koutei_jisseki.ikisaki_kouho_shutoku(db: Database, genpinhyo_no: str) -> dict`

```text
ロットの行き先の候補（登録結果の画面で選び直すとき）。

戻り値: ikisaki_result の dict（'kouho','kitei','fukusuu','idou_hitsuyou','message'）＋
        'genzai': {'bop_shiyou_kasho_id','koutei_group_step_id'}（今入っている行き先）
```

### `koutei_jisseki.ikisaki_sentaku(db: Database, user: str, genpinhyo_no: str, bop_shiyou_kasho_id: int, koutei_group_step_id: int) -> dict`

```text
行き先を選び直す（候補が複数のロットだけ）。記録: T_LOT の現在の使用箇所・ステップ、T_LOT_KOUTEI_RIREKI（到着）。

戻り値: {'lot': lot_summary, 'ikisaki': 選んだ候補（idou_hitsuyou を含む）}
例外: IKISAKI_FUMEI（候補に無い）、IKISAKI_HENKOU_FUKA（着手済み）
```

### `koutei_jisseki.jisseki_shousai(db: Database, koutei_jisseki_id: int) -> dict`

```text
工程実績の詳細（作業者・装置・区間・不良・部材・関係するロット変換）。

戻り値: _jisseki_view の dict ＋ {'genpinhyo_no','koutei': step,'furyou': {理由: 数},
         'buzai': [{'genpinhyo_no','itm_cd','hinmoku_mei','suuryou'}], 'lot_henkan': [{'lot_henkan_no','henkan_shubetsu_kbn','joutai_kbn'}]}
```

### `koutei_jisseki.kaishi(db: Database, user: str, *, genpinhyo_no: str, kyoten_cd: str, sagyousha_cd: str, sagyouku_cd: str | None = None, souchi_cd: str | None = None, koutei_group_step_id: int | None = None, tanmatsu_torihiki_id: str | None = None, nyuuryoku_houshiki: str = SCAN) -> dict`

```text
「開始」：検証4点と装置をもう一度確かめ、工程実績を着手で作る。

記録: T_KOUTEI_JISSEKI（着手、着手日時、端末側取引ID）、T_KOUTEI_JISSEKI_SAGYOUSHA（本人）、
      T_KOUTEI_JISSEKI_SOUCHI、T_KOUTEI_JISSEKI_LOT（対象）、T_KOUTEI_JISSEKI_KUKAN（区間の開始）、
      T_LOT_KOUTEI_RIREKI（着手）。T_LOT.KOUTEI_JOUTAI_KBN＝着手中。
同じ tanmatsu_torihiki_id で2回呼ばれたら（オフライン再送）、作り直さず最初の結果を返す。
戻り値: _jisseki_view の dict（koutei_jisseki_id, koutei_jisseki_no, joutai_kbn, chakushu_nichiji, sagyousha, souchi, keika_fun）
        ＋ 'saisou': bool（再送で既存を返したとき True）＋ 'chakushu_jikoku'（拠点の時刻 HH:MM。画面の「開始しました」）
例外: 検証NGの GyoumuError（KOUTEI_MIKANRYOU, JISSHI_KYOTEN_CHIGAI, SHOZAI_CHIGAI, YUSOU_CHUU, HORYUU_CHUU, FUGOUKAKU, KIGEN_GIRE）、
      TACHAKUSHU（他の作業者が作業中）、SOUCHI_MI_SCAN, SOUCHI_KATASHIKI_CHIGAI, SOUCHI_KADOU_FUKA, SAGYOUSHA_NASHI
```

### `koutei_jisseki.kanryou(db: Database, user: str, koutei_jisseki_id: int, *, ryouhin_suu=None, rank_suu: dict | None = None, furyou: dict | None = None, sagyousha_cd: str | None = None) -> dict`

```text
「完了を登録」。1トランザクションで工程実績の完了から受払・新ロット・発行履歴までを確定する。

引数:
    ryouhin_suu … 良品数（品目が変わらない工程、または産出品目が1つの工程）
    rank_suu    … ランク別の数 {ランクコード: 数}（産出品目が複数＝ランク選別の工程。ランクコード＝産出品目の SUB1）
    furyou      … 不良の理由別の数 {理由コード: 数}。省略時は作業中に登録した数（furyou_touroku）を使う
    sagyousha_cd … 端末で操作する作業者。渡すと、この作業に加わっていなければ SAGYOU_MI_SANKA（DESIGN_NOTES 231）
検証: 部材がすべて照合済み（BUZAI_MI_SCAN）、対象ロットのすべて（一緒に加工する対象を含む）がまだ使える
    （保留 HORYUU_CHUU・不合格 FUGOUKAKU・使用期限切れ KIGEN_GIRE・状態や数量 LOT_SHIYOU_FUKA。文言の頭に現品票番号。DESIGN_NOTES 152）、
    読み込んだ部材ロットがまだ使える（保留・不合格・状態・所在・数量。BUZAI_KANRYOU_FUKA）、良品（ランク計）＋不良＝投入数（超過 SUURYOU_CHOUKA＝06章 No9、不足 SUURYOU_FUSOKU）
数量の単位: 品目が変わる工程は産出品目の基準単位で入れる。投入は単位換算マスタで換算する（例 3 フープ → 15000 個）。
    換算が無ければ TANI_KANSAN_NASHI。対象ロットが複数（taishou_tsuika）なら投入はその合計で、全部を変換の入力にする。
品目が変わらないステップ: ロット変換を作らず、ロットの現在ステップを既定の行き先へ進める（工程状態＝待ち）。
    不良があれば分割（種別＝分割）で品質＝不合格の新ロットを切り出し、保留置場に置く。
    部材を使ったときは種別＝加工の変換で部材→対象ロットの投入を記録する（DESIGN_NOTES）。
品目が変わる・ランク選別のステップ: T_LOT_HENKAN（加工・組立・選別）と入力（対象ロット全量＋部材）・出力（産出ロットごと）、
    新ロット（仕掛中、既定の行き先の待ち）と現品票（産出時発行）、受払（投入−・産出＋）を記録。対象ロットは消費済・数量0。
リワークの復帰先（どちらの種類の工程でも）か良品が0なら対象ロットの戻り先・復帰先を空にしてリワークの不適合を完了にし、
    空にする前の戻り先・復帰先を工程実績の MAE_MODORISAKI_・MAE_FUKKISAKI_KOUTEI_GROUP_STEP_ID に残す（DESIGN_NOTES 203・204・207。
    産出は受け継がない）。リワークの途中の品目が変わる工程では良品の産出1ロットが戻り先・復帰先を受け継ぎ、不適合をそのロットへ
    付け替える（良品のランクが2つ以上なら REWORK_RANK_FUKUSUU）。切り出す不良はリワークを受け継がない（DESIGN_NOTES 206）。
対象ロットと投入部材のロットの完了の前の物理状態を工程実績ロットの MAE_BUTSURI_JOUTAI_KBN に残す（DESIGN_NOTES 205・215）。
戻り値:
  {'koutei_jisseki': _jisseki_view, 'lot_henkan_nos': [..], 'moto_lot': lot_summary,
   'kekka': {'tounyuu','ryouhin','furyou', 'rank': {ランク: 数}},
   'lots': [{'lot_id','genpinhyo_no','shutsuryoku_kbn'（GOOD/RANK/NG）,'rank_cd','itm_cd','sub1','hinmoku_mei',
             'suuryou','shinki': bool（新しい現品票か）,'ikisaki': ikisaki_result（行き先が無い良品は 'hikitsugi'＝
             次の製品の候補 {'joutai','kouho','errors','torikeshi_dekiru'}。候補が無い・対象外なら None）}],
   'label_maisuu': 新しく発行した現品票の枚数}
```

### `koutei_jisseki.kanryou_torikeshi(db: Database, user: str, koutei_jisseki_id: int) -> dict`

```text
完了の取消（班長の別画面）。下流で使用済みなら何もしない。

記録: 取消のロット変換（TORIKESHI_TAISHOU_LOT_HENKAN_ID＝元の変換）、打ち消しの T_LOT_UKEHARAI、
      T_LOT_KOUTEI_RIREKI（取消による戻り）。元の変換＝取消、工程実績＝取消。
      ロットの数量・状態・現在ステップを着手前（待ち）に戻す（物理状態は完了の前の値。DESIGN_NOTES 205）。この完了で作ったロットは数量0・論理削除。
      投入部材のロットは数量を足して戻し、消費済なら完了の前の物理状態に戻す（値の無い移行前の完了は在庫。DESIGN_NOTES 215）。
      後の作業の投入部材として残りを消費された部材ロットも戻す。
受注に引き当てたロット（この完了で作ったロット・戻した対象）が使えなくなれば、その引当を自動で外す。
この完了で作ったロットの処置前（起票だけ）の不適合は論理削除する（DESIGN_NOTES 198）。そのロットを指す記録も片付ける：
保留は解除、検査結果と明細・使用期限の変更履歴・棚卸の明細は論理削除（DESIGN_NOTES 201）。
この完了で対象ロットの戻り先・復帰先を空にしていれば戻し、この完了で閉じたリワークの不適合を処置決定に戻す
（工程実績の MAE_MODORISAKI_・MAE_FUKKISAKI_KOUTEI_GROUP_STEP_ID。DESIGN_NOTES 203・207）。産出ロットへ付け替えた
リワークの不適合は対象ロットへ戻す（DESIGN_NOTES 206）。
戻り値: {'koutei_jisseki_id', 'torikeshi_lot_henkan_nos': [..], 'lot': lot_summary（対象ロット）,
         'mukou_lots': [現品票番号]（無効にした新ロット）,'jidou_kaijo': [..]（自動で外した引当）}
例外: KANRYOU_TORIKESHI_SHOCHI_ZUMI（この完了で作ったロットか、完了の後に起票した対象ロットの不適合の処置が決まっている）、
      KASHU_SHIYOU_ZUMI（下流で使用済み。後の作業の一緒に加工する対象を含む）、HIKITSUGI_ZUMI（次の製品BOP へ引き継いだ）、
      BUZAI_MODOSHI_FUKA（部材ロットが出荷済・輸送中・廃棄・別の拠点・統合などで別のロットになった・後の工程で作業した。
      DESIGN_NOTES 215）、JISSEKI_JOUTAI（完了でない）
```

### `koutei_jisseki.kensa_kekka_touroku(db: Database, user: str, genpinhyo_no: str, koutei_cd: str, hantei_kbn: str, *, meisai: list[dict] | None = None, nukitori_suu=None) -> dict`

```text
検査結果を登録し、判定でロットの品質状態を更新する。

引数: hantei_kbn＝PASS/FAIL/COND、meisai＝[{'koumoku_no': int, 'sokuteichi': 数, 'hantei_kbn': 'OK'|'NG'}]
検査規格はロットの品目×工程の承認済の版（無ければ KENSA_KIKAKU_NASHI。DESIGN_NOTES 220）。
品質状態: 不合格の判定は FAIL にする。いま不合格（FAIL）のロットは、合格・条件付きの判定では品質状態を変えない
    （検査結果は記録する。不合格を戻すのは処置の特別採用・リワークだけ。DESIGN_NOTES 154）。
    品質状態を変えたら、ロットの製造指示の完了を数え直す（DESIGN_NOTES 218）。
戻り値: {'kensa_kekka_no', 'kensa_kekka_id', 'lot': lot_summary, 'jidou_kaijo': [..]（不合格で自動で外した受注の引当）,
         'hinshitsu_sueoki': bool（不合格のため品質状態を据え置いた）}
例外: KENSA_KIKAKU_NASHI、KENSA_HANTEI_FUSEI（項目に NG があるのに合格）
```

### `koutei_jisseki.kyoten_koutei_list(db: Database, kyoten_cd: str) -> list[dict]`

```text
作業リストの工程の絞り込みの選択肢：この拠点で行う工程（製品BOP のステップの実施拠点＝この拠点。法人間移動の
ステップは除く）。作業区と工程の対応はマスタに無いので、作業リストの画面が選んだ工程を作業区ごとに覚え、
sagyou_list の koutei_cds に渡す（DESIGN_NOTES 28・233）。
使われる工程だけにする（DESIGN_NOTES 262）：拠点と同じ法人の、論理削除していない製品BOP・工程・工程グループの
ステップで、製品BOP が承認済の版か、廃止の版でもその版のロットが仕掛にある（作成中の版の工程は出さない）。
並びは工程の流れの順（その工程が製品BOP の中で最初に出てくる位置〈工程グループの使用順・ステップ番号〉の早い順。
同じなら工程名の順）。
戻り値: [{'koutei_cd','koutei_mei'}]
```

### `koutei_jisseki.lot_yomikomi(db: Database, genpinhyo_no: str, kyoten_cd: str, *, koutei_group_step_id: int | None = None, sagyousha_cd: str | None = None) -> dict`

```text
スキャンしたロットを読み、作業画面の左パネル・部材の行・検証結果を返す。何も記録しない。

引数: koutei_group_step_id＝端末で選んだステップ（省略時はロットの現在ステップ）、sagyousha_cd＝ログイン中の作業者
戻り値:
  {'lot': lot_summary＋{'seihin_bop_id','gaibu_shiji_no','seizou_shiji_no','seizou_nouki_bi','seizou_yuusendo_kbn',
           'seizou_nouki_okure': bool（拠点の今日が製造指示の納期の後）,'zaiko_kire': bool（この拠点の在庫切れの
           かんばんの対象品目を作るロット。sagyou_list と同じ）},
   'koutei': {'bop_shiyou_kasho_id','koutei_group_step_id','step_no','koutei_cd','koutei_mei','koutei_kbn',
              'koutei_group_mei','step_shubetsu_kbn','jisshi_kyoten_cd','jisshi_kyoten_mei', ...},
   'joutai': 'KAISHI_MACHI'（開始待ち）| 'SAGYOU_CHUU' | 'CHUUDAN' | 'CHAKUSHU_FUKA',
   'errors': [GyoumuError.to_dict()]（検証NG。空なら「開始」できる。作業中・中断中の工程実績があるロットは、保留などの
             検証NGがあっても joutai は SAGYOU_CHUU／CHUUDAN のまま〈再開・完了は止まる。着手の取消はできる〉）,
   'chuui': [..]（注意：他の作業者が作業中 TACHAKUSHU・中断中 TACHUUDAN など）,
   'souchi_hitsuyou': bool, 'souchi_katashiki': [{'souchi_katashiki_cd','souchi_katashiki_mei'}],
   'jisseki': None | {koutei_jisseki_id, koutei_jisseki_no, joutai_kbn, chakushu_nichiji, sagyousha:[..], souchi:[..], keika_fun},
   'shinchoku': {'tounyuu','ryouhin','furyou','nokori'}（Decimal。完了入力の単位＝'tani'。品目が変わる工程で単位が
                変わるときは投入を単位換算マスタで換算した値。'tounyuu_moto'・'moto_tani'＝対象ロットの単位での投入、'keisuu'）,
   'kansan_error': None | 換算が無いときの GyoumuError.to_dict()（TANI_KANSAN_NASHI・TANI_FUITCHI。完了できない）,
   'taishou': [{'genpinhyo_no','suuryou'}]（対象ロット。一緒に加工する対象を含む）,
   'taishou_tsuika_dekiru': bool（作業中で、品目が変わる工程＝対象を追加できる）,
   'buzai': [{'hinmoku_id','itm_cd','hinmoku_mei','tani','hitsuyou'（小数4桁）,'jisseki'(None=未スキャン),'fusoku',
              'fuyou'（必要量が 0＝不要。済みの扱い。DESIGN_NOTES 216）,'joutai'（'MI'/'SUMI'/'FUSOKU'）,'lots':[{genpinhyo_no,suuryou}]}], 'buzai_nokori_tensuu': int,
   'kanryou_nyuuryoku': {'mode': 'RYOUHIN'|'RANK', 'ranks': [{'rank_cd','hinmoku_id','itm_cd','sub1','hinmoku_mei'}],
                         'furyou_riyuu': [{'code','mei'}], 'furyou_touroku': {理由コード: 数}},
   'hikitsugi': None | {'joutai': 'MACHI'|'SUMI','kouho','errors','torikeshi_dekiru'}（次の製品の候補。
                hikitsugi_kouho と同じ。製品BOP の工程がすべて終わったロットと、引き継いだ直後のロットだけ）}
例外: LOT_NASHI、KOUTEI_SUBETE_KANRYOU（工程がもう無い）
```

### `koutei_jisseki.rework_shiji(db: Database, user: str, genpinhyo_no: str, bikou: str | None = None) -> dict`

```text
不合格ロットのリワークを指示する（不適合の処置＝リワーク、承認者＝操作者）。

製品BOPのリワークの遷移ルール（遷移元＝ロットの現在の使用箇所）の遷移先ステップを戻り先、ロットの現在ステップを復帰先にし、
品質状態を未判定に戻して戻り先ステップの待ちにする。
記録: T_FUTEKIGOU（処置＝リワーク、処置決定）、T_LOT（戻り先・復帰先・現在ステップ・品質）、T_LOT_KOUTEI_RIREKI（リワーク戻し）
起票済み（処置前）の不適合があればそれを処置決定にし、無ければ新しく作る。保留が残っていれば解除する。
戻り値: {'futekigou_no', 'lot': lot_summary, 'modorisaki': {'step_no','koutei_mei'}, 'fukkisaki': {'step_no','koutei_mei'},
         'jidou_kaijo': [..]（自動で外した受注の引当）}
例外: REWORK_SENI_NASHI、REWORK_CHUU（もうリワーク中。DESIGN_NOTES 206）
```

### `koutei_jisseki.sagyou_list(db: Database, kyoten_cd: str, koutei_cds: list[str] | None = None) -> dict`

```text
作業リスト（タブ「着手できる」「作業中」）。

引数: kyoten_cd＝端末の拠点、koutei_cds＝この作業区で扱う工程コード（省略時は拠点の全工程）
着手できる: 所在＝この拠点、仕掛中、工程状態＝待ち、保留なし、不合格でない、現在ステップの実施拠点＝この拠点、
          法人間移動のステップ（INTERCO）でない（法人間の出荷で終える）
並び: 製造指示の優先度（急ぎ → 通常と指示なし → 低）、納期の早い順（納期なしは後）、現品票番号（DESIGN_NOTES 166）。
      在庫切れのかんばんの対象品目を作るロットは急ぎと同じ順位にする（DESIGN_NOTES 194）
戻り値: {'chakushu_dekiru': [行], 'sagyouchuu': [行]}
  行 = {'lot_id','genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','step_no','koutei_cd','koutei_mei',
        'joutai'（'開始待ち'/'リワーク'/'作業中'/'中断'）,'machi_fun'（現在ステップに着いてからの分）,
        'hyoujun_chouka': bool（使用箇所に入ってからの稼働日数が標準LTを超えた）, 'koutei_jisseki_id'（作業中のみ）,
        'seizou_shiji_no','nouki_bi'（製造指示の納期 'YYYY-MM-DD'。指示なしは None）,'yuusendo_kbn'（指示なしは None）,
        'nouki_okure': bool（拠点の今日が納期の後）,'zaiko_kire': bool（この拠点の在庫切れのかんばんの対象品目を作るロット）,
        'sagyousha': [作業者名]・'chakushu_nichiji'（作業中のみ。誰がいつ始めたか。DESIGN_NOTES 233）}
工程の絞り込みの選択肢は kyoten_koutei_list（作業リストの画面が作業区ごとに覚える。DESIGN_NOTES 233）。
```

### `koutei_jisseki.sagyousha_tsuika(db: Database, user: str, koutei_jisseki_id: int, sagyousha_cd: str) -> dict`

```text
作業者を追加する（「その他」→作業者を追加、または「作業に加わる」）。

記録: T_KOUTEI_JISSEKI_SAGYOUSHA 1行（追加日時つき。工数は追加日時から数える）
戻り値: {'sagyousha': [{'sagyousha_cd','sagyousha_mei','tsuika_nichiji','kousuu_fun'}]}
例外: SAGYOUSHA_JUUFUKU（同じ作業者を重ねて追加）、JISSEKI_JOUTAI
```

### `koutei_jisseki.saikai(db: Database, user: str, koutei_jisseki_id: int, *, sagyousha_cd: str | None = None) -> dict`

```text
再開：保留（対象ロットのすべて。一緒に加工する対象を含む）と装置（稼働状態）を再検証し、新しい区間を始めて
工程実績を着手に戻す。装置がこの工程実績の中断（装置異常）で止めた停止のままなら、稼働に戻してから再開する。別の停止・
保全中・廃止なら SOUCHI_KADOU_FUKA（souchi.saikai_fukki。DESIGN_NOTES 179）。

戻り値: _jisseki_view の dict ＋ 'souchi_fukki': [稼働に戻した装置コード]
引数: sagyousha_cd＝端末で操作する作業者。渡すと、この作業に加わっていなければ SAGYOU_MI_SANKA（DESIGN_NOTES 231）
例外: HORYUU_CHUU・KIGEN_GIRE（文言の頭に対象ロットの現品票番号）、SOUCHI_KADOU_FUKA、JISSEKI_JOUTAI、SAGYOU_MI_SANKA
```

### `koutei_jisseki.scan_hantei(db: Database, koutei_jisseki_id: int, genpinhyo_no: str) -> dict`

```text
作業中に読んだ現品票が、この作業の何にあたるかを判定する（何も記録しない。作業画面のスキャンの振り分け。
DESIGN_NOTES 234）。

'TAISHOU' … 最初の対象と同じ品目のロット（先に判定する。流す品目が原材料〈RAW〉の工程でも部材にしない。
            DESIGN_NOTES 261）。品目が変わる工程なら一緒に加工の確認（taishou_kakunin）に回す
'BUZAI'   … この作業の部材の品目、または原材料（品目区分 RAW）のロット。部材の照合（buzai_scan）に回す
            （部材の品目でなければ buzai_scan が BUZAI_HINMOKU_CHIGAI を返す）
'BETSU'   … それ以外（別の仕掛・在庫のロット）。部材の誤りとして扱わず、画面はそのロットを開くかを聞く
戻り値: {'kind', 'lot': lot_summary＋{'step_no','koutei_mei'}（今のステップ。工程がすべて終わったロットは None）}
例外: LOT_NASHI、JISSEKI_NASHI
```

### `koutei_jisseki.souchi_scan(db: Database, genpinhyo_no: str, souchi_cd: str, kyoten_cd: str, koutei_group_step_id: int | None = None) -> dict`

```text
装置をスキャンしたときの検証（型式・稼働状態）。何も記録しない（端末の画面に保持する）。

戻り値: {'souchi_cd','souchi_mei','souchi_katashiki_cd','kadou_joutai_kbn'}
例外: SOUCHI_NASHI、SOUCHI_KATASHIKI_CHIGAI（06章 No5）、SOUCHI_KADOU_FUKA（No6）
```

### `koutei_jisseki.taishou_kakunin(db: Database, koutei_jisseki_id: int, genpinhyo_no: str) -> dict`

```text
スキャンしたロットを、作業中の工程実績で一緒に加工できるか確かめる（何も記録しない。画面の確認ダイアログ用）。

条件: 作業中（着手・中断）、品目が変わる工程（加工・組立・選別）、最初の対象と同じ品目・同じ製品BOP（版）、
      リワーク中でない（どちらも）、同じステップの開始待ち
      （着手時の検証と同じ：保留・不合格・拠点違いなどは不可）、ほかの作業で着手中でない。
戻り値: {'lot': lot_summary}
例外: TAISHOU_HINMOKU_CHIGAI（品目が違う。画面は部材のスキャンとして扱う）、TAISHOU_TSUIKA_FUKA、TAISHOU_TSUIKA_ZUMI、
      着手時の検証の GyoumuError
```

### `koutei_jisseki.taishou_kouho(db: Database, koutei_jisseki_id: int) -> list[dict]`

```text
一緒に加工できそうなロット（同じ品目・同じステップの開始待ち・同じ拠点・保留でも不合格でもない）。画面の「候補」用。

戻り値: [{'genpinhyo_no','suuryou','tani'}]（現品票番号順）
```

### `koutei_jisseki.taishou_tsuika(db: Database, user: str, koutei_jisseki_id: int, genpinhyo_no: str, *, sagyousha_cd: str | None = None) -> dict`

```text
同じ品目のロットを、作業中の工程実績の対象に加える（一緒に加工する。完了で全部を変換の入力にする）。

引数: sagyousha_cd＝端末で操作する作業者。渡すと、この作業に加わっていなければ SAGYOU_MI_SANKA（DESIGN_NOTES 258）
記録: T_KOUTEI_JISSEKI_LOT（対象、ロットの現在数量）、T_LOT_KOUTEI_RIREKI（着手）、T_LOT.KOUTEI_JOUTAI_KBN＝着手中
戻り値: {'lot': lot_summary, 'taishou': [{'genpinhyo_no','suuryou'}], 'tounyuu': 対象数量の合計（対象の単位）}
例外: taishou_kakunin と同じ、SAGYOU_MI_SANKA
```

## hinshitsu.py

品質の後処理：保留・不合格のロットの一覧、不適合の起票、処置の決定（リワーク／特別採用／廃棄）、保留の解除、
検査記録（規格の候補・判定）、完了の取消の対象一覧。

業務フロー（flow3 例外）の「保留にして不適合を起票 → 処置を決める → 特別採用を承認・保留を解除／リワーク／廃棄の受払」と、
「班長に訂正を頼む → 完了の取消」に当たる。判断は docs/DESIGN_NOTES.md の「品質の後処理」。

### `hinshitsu.futekigou_kihyou(db: Database, user: str, genpinhyo_no: str, *, horyuu_riyuu_kbn: str = QUALITY, bikou: str | None = None, kensa_kekka_id: int | None = None) -> dict`

```text
不適合を起票し（処置前）、ロットを保留にする（保留中なら保留に不適合を結び付ける）。

数量はロットの現在数量（一部だけのときは先に分割する）。
記録: T_FUTEKIGOU（起票）、T_LOT_HORYUU（不適合つき）、T_LOT.HORYUU_FLG＝1（作業中なら中断）
戻り値: {'futekigou_no', 'futekigou_id', 'lot': lot_summary, 'jidou_kaijo': [..]（保留で自動で外した受注の引当）}
例外: FUTEKIGOU_KIHYOU_ZUMI（処置が終わっていない不適合がある）、LOT_SHOCHI_FUKA（消費済・出荷済・廃棄・数量0）
```

### `hinshitsu.horyuu_kaijo(db: Database, user: str, genpinhyo_no: str) -> dict`

```text
保留を解除する（不合格でなく、処置前の不適合も無いロット。調査の保留が晴れたときなど）。

不合格・処置前の不適合があるときは解除しない（処置で解除する：特別採用・リワーク・廃棄）。
戻り値: {'kaijo_kensuu', 'lot': lot_summary}
例外: HORYUU_NASHI、HORYUU_KAIJO_FUKA（不合格か、処置前の不適合がある）
```

### `hinshitsu.kanryou_ichiran(db: Database, genpinhyo_no: str) -> list[dict]`

```text
完了の取消の対象になる工程実績：ロットを対象にした完了と、ロットを産出した完了（新しい順）。

戻り値: [{'koutei_jisseki_id','koutei_jisseki_no','moto_genpinhyo_no'（対象ロット）,'step_no','koutei_mei',
          'koutei_group_mei','kanryou_nichiji','ryouhin_suu','furyou_suu','sanshutsu': [現品票番号]}]
```

### `hinshitsu.kensa_kikaku_kouho(db: Database, genpinhyo_no: str) -> dict`

```text
ロットの品目に使える検査規格（工程ごとの承認済の版。作成中・廃止の版は出さない。DESIGN_NOTES 220）と項目。
今の工程の規格を先頭にする。

戻り値: {'lot': lot_summary, 'kikaku': [{'kensa_kikaku_id','koutei_cd','koutei_mei','han','nukitori_houshiki_kbn',
          'genzai': bool（今の工程）, 'koumoku': [{'koumoku_no','kensa_koumoku_mei','kagen','jougen','hantei_houshiki_kbn'}]}]}
```

### `hinshitsu.kensa_kouho(db: Database, kyoten_cd: str | None = None, limit: int = 40) -> list[dict]`

```text
検査規格（承認済の版）のある品目のロット（仕掛中・在庫、数量あり）。所在拠点で絞れる。

戻り値: [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','shozai_kyoten_cd','hinshitsu_joutai_kbn'}]
```

### `hinshitsu.kensa_rireki(db: Database, genpinhyo_no: str) -> list[dict]`

```text
ロットの検査結果（新しい順）。戻り値: [{'kensa_kekka_no','hantei_kbn','koutei_mei','han','kensasha','touroku_nichiji'}]
```

### `hinshitsu.kensa_touroku(db: Database, user: str, genpinhyo_no: str, koutei_cd: str, *, meisai: list[dict], hantei_kbn: str | None = None, nukitori_suu=None) -> dict`

```text
検査結果を登録する（画面用）。項目の判定を規格から決め、総合判定を出し、不合格なら不適合を起票して保留にする。

meisai: [{'koumoku_no', 'sokuteichi'（計量）, 'hantei_kbn'（計数・目視の OK/NG）}]。計量は測定値から判定する。
hantei_kbn: 総合判定 PASS/FAIL/COND。省略時は項目に NG が1つでもあれば FAIL、無ければ PASS。
    項目に NG があるのに PASS は指定できない（KENSA_HANTEI_FUSEI。COND は指定できる）。
記録: koutei_jisseki.kensa_kekka_touroku（T_KENSA_KEKKA・明細、ロットの品質状態）、不合格なら futekigou_kihyou。
    いま不合格のロットは、合格・条件付きの判定では品質状態を変えない（処置で戻す。DESIGN_NOTES 154）。
戻り値: {'kensa_kekka_no', 'hantei_kbn', 'ng_koumoku': [koumoku_no], 'futekigou_no'|None, 'lot': lot_summary,
         'jidou_kaijo': [..]（不合格で自動で外した受注の引当）, 'hinshitsu_sueoki': bool（不合格のまま据え置いた）}
例外: KENSA_KIKAKU_NASHI、KENSA_MI_NYUURYOKU（判定できない項目がある）、KENSA_HANTEI_FUSEI
```

### `hinshitsu.kigen_henkou(db: Database, user: str, genpinhyo_no: str, shiyou_kigen_bi, riyuu: str) -> dict`

```text
ロットの使用期限を変える（再検査で延長・短縮など。期限切れのロットも変えられる）。理由は必須。
shiyou_kigen_bi＝新しい期限 'YYYY-MM-DD'（空・None で期限なし）。

記録: T_LOT_KIGEN_RIREKI（前の期限・後の期限・理由・日時）、T_LOT.SHIYOU_KIGEN_BI
戻り値: {'lot': lot_summary, 'mae_kigen_bi', 'ato_kigen_bi'}
例外: KIGEN_RIYUU_NASHI、SEIZOU_HIZUKE_FUSEI（日付の形）、KIGEN_FUSEI（製造日より前）、KIGEN_ONAJI、
      KIGEN_HENKOU_FUKA（消費済・出荷済・廃棄のロット）
```

### `hinshitsu.kigen_rireki(db: Database, genpinhyo_no: str) -> list[dict]`

```text
ロットの使用期限の変更履歴（新しい順）。
戻り値: [{'mae_kigen_bi','ato_kigen_bi','henkou_riyuu','henkou_nichiji','tourokusha'}]
```

### `hinshitsu.lot_hinshitsu(db: Database, genpinhyo_no: str) -> dict`

```text
1ロットの品質の状況（処置画面の右の欄）。

戻り値: {'lot': lot_summary, 'step': {'step_no','koutei_mei','koutei_group_mei'}|None,
         'horyuu': [{'horyuu_riyuu_kbn','bikou','horyuu_nichiji'}]（解除されていないもの）,
         'futekigou': 処置が終わっていない不適合|None, 'rework_dekiru': bool（リワークの遷移ルールがある）,
         'sagyou_chuu': bool（着手中・中断中の工程実績がある）,
         'kigen_joutai': 'GIRE'|'MAJIKA'|None（使用期限の状態）, 'kigen_rireki': kigen_rireki}
```

### `hinshitsu.shochi_kettei(db: Database, user: str, genpinhyo_no: str, shochi_kbn: str, *, bikou: str | None = None) -> dict`

```text
不適合の処置を決めて実行する（承認者＝操作者）。処置前の不適合が無ければ起票してから処置する。

shochi_kbn:
  REWORK     … リワーク（koutei_jisseki.rework_shiji と同じ。戻り先の待ちへ。不適合は処置決定、復帰先の完了で完了）
  CONCESSION … 特別採用。品質＝条件付き、保留を解除、不適合＝完了。工程を終えた不良ロット（そのステップで完了）なら
               既定の行き先の待ちへ進め（行き先が無ければ在庫）、保留置場から出す
  SCRAP      … 廃棄。受払（廃棄−、発生元＝不適合）、ロット＝廃棄・数量0、保留を解除、不適合＝完了。受注の引当は自動で外す
               処置決定のリワーク中のロットも廃棄できる（リワークをやめる。その不適合を廃棄で完了。DESIGN_NOTES 206）
戻り値: {'futekigou_no', 'shochi_kbn', 'lot': lot_summary, 'ikisaki': {'step_no','koutei_mei'}|None,
         'modorisaki'・'fukkisaki'（リワークのとき）, 'jidou_kaijo': [..]（起票の保留・廃棄で自動で外した受注の引当）}
例外: SHOCHI_FUSEI、SAGYOU_CHUU_SHOCHI（作業中の工程実績がある）、FUTEKIGOU_SHOCHI_ZUMI（処置決定済み。リワークの廃棄は除く）、
      REWORK_SENI_NASHI、LOT_SHOCHI_FUKA
```

### `hinshitsu.torikeshi_kouho(db: Database, kyoten_cd: str | None = None, limit: int = 30) -> list[dict]`

```text
最近の完了（取り消しを頼まれそうなもの）の対象ロット。実施拠点で絞れる。新しい順。

戻り値: [{'genpinhyo_no','koutei_jisseki_no','koutei_mei','kanryou_nichiji'}]
```

### `hinshitsu.youshochi_ichiran(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None) -> list[dict]`

```text
処置が必要なロット（保留中か不合格で、数量が残り、消費・出荷・廃棄されていないもの）と、
処置決定のまま復帰を待つリワークのロット。所有法人・所在拠点で絞れる。

戻り値: [{lot_summary の項目, 'horyuu': {'horyuu_riyuu_kbn','bikou','horyuu_nichiji'}|None,
          'futekigou': {'futekigou_no','joutai_kbn','shochi_kbn',...}|None,
          'step_no','koutei_mei','koutei_group_mei'（現在ステップ）, 'shozai_hokan_basho_mei'}]（現品票番号順）
```

## lot_henkan.py

ロット変換：分割・統合と数量一致の検証（作業と無関係に起きる分割・統合）。

分割は元ロットを残し、切り出し分だけ新しい現品票を作る（入力＝元ロット×切り出し合計、出力＝新ロット群）。
統合は入力ロットを全量消費して新しいロット1つを作る（混載規則：品目・BOP版・品質状態の一致）。

### `lot_henkan.bunkatsu(db: Database, user: str, genpinhyo_no: str, kiridashi_suuryou: list, kyoten_cd: str | None = None, *, henkan_riyuu_kbn: str, shukka_meisai_id: int | None = None) -> dict`

```text
ロットを分割する（元ロットを残し、切り出し分だけ新しい現品票を発行）。

引数: genpinhyo_no＝元ロット、kiridashi_suuryou＝切り出す数量の list（例 [100, 50]）、kyoten_cd＝操作した拠点、
      henkan_riyuu_kbn＝分割の理由（REWORK 一部リワーク／SAMPLE サンプル抜き取り／SHIP_UNIT 出荷単位調整／OTHER その他）。
      T_LOT_HENKAN.HENKAN_RIYUU_KBN に記録する。shukka_meisai_id＝倉庫のピッキングで切り出すときの出荷明細（souko.picking が
      渡す。その明細の受注の出荷準備中の引当は切り出す側として数える）
条件: 元ロットが仕掛中か在庫、着手中でない、保留中でない、リワーク中でない（REWORK_CHUU。DESIGN_NOTES 206）。切り出し合計 < 元の数量（元に残す数量が要る）。
      受注の引当は元のロットに残るので、元に残す数量は（引当中＋受注の出荷準備中）以上（HIKIATE_ZUMI）
記録: T_LOT_HENKAN（分割・確定）、入力1行（元ロット×合計）、出力（新ロットごと）、新しい T_LOT と発行履歴（産出時発行）、
      T_LOT_UKEHARAI（元ロット 投入−合計、新ロット 産出＋）、T_LOT_KOUTEI_RIREKI（新ロットの到着）。
      新しいロットは元ロットの製造日・使用期限を引き継ぐ（DESIGN_NOTES 170）。登録処理は LOT_HENKAN.BUNKATSU
      （ピッキングで切り出すとき＝shukka_meisai_id ありは SOUKO.PICKING。henkan_torikeshi の対象外。DESIGN_NOTES 226）
戻り値: {'lot_henkan_no', 'lot_henkan_id', 'moto_lot': lot_summary, 'shin_lots': [lot_summary]}
例外: HENKAN_RIYUU_FUSEI, SUURYOU_FUSEI, BUNKATSU_SUURYOU_FUSEI, HORYUU_LOT_SOUSA_FUKA, LOT_SHIYOU_FUKA, SHOZAI_CHIGAI,
      HIKIATE_ZUMI, REWORK_CHUU
```

### `lot_henkan.henkan_torikeshi(db: Database, user: str, lot_henkan_no: str, *, riyuu: str) -> dict`

```text
人が行った分割・統合（bunkatsu・tougou）を取り消す（DESIGN_NOTES 226）。

分割の取消：切り出したロットがどれも手付かず（数量＝切り出した数量・後の取引に使っていない・品質と保留が元のロットと同じ）
  で、元のロットも分割の後に使っていなければ、切り出した数量を元のロットに戻し、切り出したロットを無効（数量0・論理削除）にする。
統合の取消：統合したロットが手付かず（数量＝合計・後の取引に使っていない・保留でない）なら、入力の各ロットを統合の前の数量と
  物理状態に戻し、統合したロットを無効にする。
対象外（TORIKESHI_FUKA）：工程実績の中の分割（完了の取消で戻す）・倉庫のピッキングで切り出した分割（出荷準備の取消・出荷の
  取消で戻す）・取消の変換・取り消し済みの変換。月次締めは見ない（打ち消しは取消の日時。完了の取消と同じ）。
記録: 取消のロット変換（TORIKESHI_TAISHOU_LOT_HENKAN_ID＝元の変換、TORIKESHI_RIYUU＝理由）、打ち消しの T_LOT_UKEHARAI
      （発生元＝取消の変換）。元の変換＝取消（系譜・トレースから外れる）。無効にしたロットを指す処置前の不適合・保留・
      検査結果・使用期限の変更履歴・棚卸の明細は完了の取消と同じに片付ける（DESIGN_NOTES 201）。受注の引当は自動で外す。
戻り値: {'lot_henkan_no','torikeshi_lot_henkan_no','henkan_shubetsu_kbn','lots': [lot_summary]（戻したロット）,
         'mukou_lots': [現品票番号]（無効にしたロット）,'jidou_kaijo': [..]}
例外: TORIKESHI_RIYUU_NASHI, MASTER_NASHI, TORIKESHI_FUKA, TORIKESHI_ATO_SHIYOU, TORIKESHI_SHOCHI_ZUMI
```

### `lot_henkan.suuryou_icchi_kenshou(db: Database, lot_henkan_id: int) -> dict`

```text
ロット変換の数量一致を確かめる（分割・統合では 入力合計＝出力合計 かつ 品目が同じ であること）。

戻り値: {'ok': bool, 'henkan_shubetsu_kbn', 'nyuuryoku_goukei': Decimal, 'shutsuryoku_goukei': Decimal,
         'hinmoku_icchi': bool, 'taishou': bool（分割・統合なら True。他の種別は数量が変わってよいので ok=True）}
```

### `lot_henkan.tougou(db: Database, user: str, genpinhyo_nos: list[str], kyoten_cd: str | None = None, *, henkan_riyuu_kbn: str) -> dict`

```text
複数のロットを1つに統合する（入力ロットは全量消費、新しい現品票を1枚発行）。

引数: henkan_riyuu_kbn＝統合の理由（SHIP_UNIT 出荷単位調整／OTHER その他）。T_LOT_HENKAN.HENKAN_RIYUU_KBN に記録する

混載規則: 所有法人・品目・製品BOP（版）・品質状態・所在拠点・現在の使用箇所とステップ・物理状態・用途が一致すること。
         どれも保留中・着手中・リワーク中（戻り先・復帰先がある）でないこと。受注の引当（引当中・出荷準備中）が無いこと（入力ロットは全量消費するので、
         引当があれば HIKIATE_ZUMI。先に受注の引当を外す）。
記録: T_LOT_HENKAN（統合）、入力（各ロット全量）、出力（新ロット1）、受払（投入−／産出＋）、新ロットの到着。
      新しいロットの製造日は入力のうち最も古いもの、使用期限は最も早いもの（期限なしは数えない。DESIGN_NOTES 170）
戻り値: {'lot_henkan_no','lot_henkan_id','shin_lot': lot_summary,'moto_lots':[lot_summary]}
例外: HENKAN_RIYUU_FUSEI、KONSAI_FUKA（どの条件が違うかを riyuu に入れる）、HORYUU_LOT_SOUSA_FUKA、LOT_SHIYOU_FUKA、
      HIKIATE_ZUMI
```

### `lot_henkan.tougou_kenshou(db: Database, genpinhyo_nos: list[str], kyoten_cd: str | None = None) -> dict`

```text
統合の前に、スキャンした現品票の並びを tougou と同じ規則で確かめる（何も記録しない。統合画面で1枚読むたびに呼ぶ）。

1枚目を基準にし、各ロットについて「使えるか」（仕掛中か在庫・着手中でない・保留中でない・所在＝kyoten_cd）と
混載規則（所有法人・品目・製品BOP（版）・品質状態・所在拠点・現在の使用箇所とステップ・物理状態・用途が1枚目と一致、
リワーク中でない）を見る。
同じ現品票を2回読んだら、2回目の行の error を KONSAI_FUKA（同じ現品票をすでに読みました）にする。
戻り値: {'ok': bool（2枚以上で、どのロットにも error が無い）, 'goukei': Decimal（error の無いロットの合計）, 'tani',
         'lots': [lot_summary＋{'seihin_bop_id','bop_itm_cd','bop_han','step_no','koutei_mei','koutei_group_mei',
                                'error': None | GyoumuError.to_dict()}]}
例外: LOT_NASHI（読んだ番号のロットが無い）
```

## zaiko.py

在庫照会：在庫残高（所有法人×所在拠点×品目×状態）、工程別仕掛、外注先預け、輸送中、経過期間別、滞留判定。

### `zaiko.gaichuusaki_azuke(db: Database, *, houjin_cd: str | None = None) -> list[dict]`

```text
外注先の預け在庫（所在＝拠点区分が外注先の拠点。所有は自法人のまま）。輸送中で外注先へ向かうものも含む。

戻り値: [{'genpinhyo_no','houjin_cd','kyoten_cd','kyoten_mei','itm_cd','sub1','hinmoku_mei','suuryou','tani',
          'butsuri_joutai_kbn','koutei_joutai_kbn'}]
```

### `zaiko.keika_kikan_betsu(db: Database, *, kyoten_cd: str | None = None, kugiri: tuple = (7, 30, 90)) -> list[dict]`

```text
経過期間別の在庫（ロットの製造日からの経過日数で区切る。DESIGN_NOTES 171）。

引数: kugiri＝区切りの日数（既定 7・30・90 → 「0-7日」「8-30日」「31-90日」「91日超」）
戻り値: [{'kyoten_cd','itm_cd','sub1','hinmoku_mei','tani','kikan','lot_suu','suuryou'}]
```

### `zaiko.kigen_ichiran(db: Database, *, houjin_cd: str | None = None, nissuu: int | None = None) -> list[dict]`

```text
使用期限が切れた（nissuu 省略）・nissuu 日以内に切れる（期限切れは含まない）ロット。数量が0でない、出荷・消費・廃棄の済んで
いないもの（在庫・仕掛中・輸送中）。期限は所在拠点の今日で判定（期限当日は使える。DESIGN_NOTES 172・174）。

戻り値: [{'genpinhyo_no','houjin_cd','kyoten_cd','itm_cd','sub1','hinmoku_mei','suuryou','tani','butsuri_joutai_kbn',
          'shiyou_kigen_bi','nokori_nissuu': int（期限までの日数。切れていれば負）}]（期限の早い順）
```

### `zaiko.koutei_betsu_shikake(db: Database, *, kyoten_cd: str | None = None, houjin_cd: str | None = None) -> list[dict]`

```text
工程別の仕掛（物理状態＝仕掛中を 所在拠点×現在ステップ×品目 で集計）。

戻り値: [{'houjin_cd','kyoten_cd','kyoten_mei','koutei_group_mei','shiyou_jun','step_no','koutei_mei',
          'koutei_joutai_kbn','itm_cd','sub1','hinmoku_mei','tani','lot_suu','suuryou'}]
```

### `zaiko.lot_ichiran(db: Database, *, kyoten_cd: str | None = None, itm_cds: list[str] | None = None, hinmoku_kbn: str | None = None, butsuri_joutai_kbns: list[str] | None = None, zero_igai: bool = True, limit: int = 200) -> list[dict]`

```text
ロット（現品票）の一覧。画面の候補（デモ用のスキャン候補など）に使う。

引数: kyoten_cd＝所在拠点、itm_cds＝品目コードの list、hinmoku_kbn＝RAW/MID/FG、
      butsuri_joutai_kbns＝物理状態の list（例 ['WIP','STOCK']）、zero_igai＝数量0のロットを除く
戻り値: [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','hinmoku_kbn','suuryou','tani','butsuri_joutai_kbn',
          'hinshitsu_joutai_kbn','horyuu_flg','koutei_joutai_kbn','shozai_kyoten_cd','step_no','koutei_mei'}]（現品票番号順）
```

### `zaiko.tairyuu_ichiran(db: Database, *, kyoten_cd: str | None = None) -> list[dict]`

```text
滞留しているロット（使用箇所に入ってからの稼働日数が標準LTを超えた仕掛）。

戻り値: [{'genpinhyo_no','kyoten_cd','itm_cd','sub1','hinmoku_mei','suuryou','koutei_group_mei','step_no','koutei_mei',
          'keika_nissuu','hyoujun_lt','machi_fun'}]
```

### `zaiko.yusouchuu(db: Database, *, houjin_cd: str | None = None) -> list[dict]`

```text
輸送中の在庫（移動伝票が輸送中のロット）。

戻り値: [{'genpinhyo_no','houjin_cd','itm_cd','sub1','hinmoku_mei','suuryou','tani','idou_denpyou_no','bin_no',
          'idou_moto_kyoten_cd','idou_saki_kyoten_cd','idou_saki_kyoten_mei','shuppatsu_nichiji'}]
```

### `zaiko.zaiko_lot_meisai(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None, itm_cd: str | None = None, sub1: str | None = None, butsuri_joutai_kbn: str | None = None, hinshitsu_joutai_kbn: str | None = None, horyuu_flg: int | None = None, kugiri: tuple = (7, 30, 90), limit: int = 500) -> list[dict]`

```text
在庫照会の行を選んだときのロット（現品票）明細。数量が0でないロット（V_ZAIKO_ZANDAKA と同じ範囲）。

引数: 条件は zaiko_shoukai の1行の値をそのまま渡す（省略は条件なし）。sub1 は '' で「SUB1 なし」。
      kugiri＝経過期間の区切り（keika_kikan_betsu と同じ）
戻り値: [{'lot_id','genpinhyo_no','houjin_cd','kyoten_cd','kyoten_mei','kyoten_kbn','itm_cd','sub1','hinmoku_mei',
          'suuryou','tani','butsuri_joutai_kbn','hinshitsu_joutai_kbn','horyuu_flg','koutei_joutai_kbn',
          'koutei_group_mei','step_no','koutei_mei','touroku_nichiji',
          'seizou_bi','shiyou_kigen_bi'（無ければ None）,'kigen_joutai': 'GIRE'（期限切れ）|'MAJIKA'（30日以内）|None,
          'shukka_kensa_mi': bool（出荷前検査が要る品目で、品質が合格・条件付きでない）,
          'keika_nissuu_seizou': int（製造日からの日数）,'kikan': 経過期間の名前,
          'tairyuu': None | {'keika_nissuu','hyoujun_lt','chouka','machi_fun'}（現在ステップがある仕掛中・輸送中のみ。tairyuu_info）,
          'idou_denpyou_no','idou_moto_kyoten_cd','shuppatsu_nichiji'（輸送中の移動伝票。無ければ None）,
          'seizou_shiji_no'（製造指示。無ければ None）,
          'hikiate_zumi'（受注の引当中＋出荷準備中）,'hikiate_kanou'（良品在庫なら 数量−引当中−準備中の出荷、ほかは0）}]
          （現品票番号順）
```

### `zaiko.zaiko_shoukai(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None, itm_cd: str | None = None, butsuri_joutai_kbn: str | None = None) -> list[dict]`

```text
在庫残高（V_ZAIKO_ZANDAKA）を名前つきで返す。条件は省略可。

戻り値: [{'houjin_cd','kyoten_cd','kyoten_mei','kyoten_kbn','itm_cd','sub1','hinmoku_mei','tani',
          'butsuri_joutai_kbn','hinshitsu_joutai_kbn','horyuu_flg','suuryou': Decimal,'lot_suu': int,
          'hikiate_zumi': Decimal（受注の引当中＋出荷準備中）,'hikiate_kanou': Decimal（良品在庫の行だけ：数量−引当中−準備中の出荷。
          ほかの行は0）}]
受払表は変えない（引当は受払を作らない。DESIGN_NOTES 128）。
```

## ukeharai.py

受払表（数量）：拠点×工程グループ×工程×品目×単位ごとの 期首残・受（受入・産出・前工程から・移動入）・
払（投入・出荷・廃棄・次工程へ・移動出）・棚卸調整・期末残、と輸送中。行を選んだときの時系列の明細と CSV。

- 列は受払区分→列の対応表 RETSU の1か所で決める。集計・CSV・画面・月次締めはこの表を読んで列を作る
  （新しい区分は RETSU に1行足せば列が増える）。金額の評価規則（KINGAKU_KISOKU）は段階3（総平均）で使う。
- 受払は T_LOT_UKEHARAI、工程の割り当てと工程間の振替は T_LOT_KOUTEI_RIREKI、拠点間の移動は T_IDOU_DENPYOU から
  再現する（_ukeharai_events）。日は拠点のタイムゾーンの暦日。集計は Python で行う。
- 分割・統合は明細には出し、集計では相殺する（列 BUNKATSU は表示しない。正味は0）。数量0の受払は出さない。
- kingaku=True で金額（総平均。services/genka_keisan.py）も出す。期間は1か月（初日〜末日）だけ。
- 開始日より前に締めた月があれば、その締めのロットの状態（T_GETSUJI_SHIME_LOT）を起点にし、起点より後の受払・遷移・移動
  だけを読む（_kiten・_shori。結果は全期間から作ったものと同じ）。
判断は docs/DESIGN_NOTES.md 102〜107（金額は 108〜117、起点は 143〜147）。

### `ukeharai.kyoten_hi_ukeharai(db: Database) -> list[dict]`

```text
拠点・日・品目・受払区分ごとの数量の合計（会計向けの連携 ACC の中身。kanri.renkei_sakusei。DESIGN_NOTES 229）。
受払表と同じイベント（_shori。全期間から）を、受払表と同じ日（イベントの拠点のタイムゾーンの暦日）で足す。
  - 実の受払は受払区分（RECEIPT・OUTPUT・INPUT・SHIP・SCRAP・ADJUST）。数量は増減（払は負）。
  - 拠点間の移動（移動伝票。外注先への無償支給・戻りを含む）は IDOU_DE（出発した拠点・出発の日に −数量）と
    IDOU_IRI（到着した拠点・到着の日に ＋数量）。数量は出発のときのロットの数量。取り消した伝票・出発していない伝票は
    出さない。輸送中（出発の後、到着の前）はどの拠点の合計にも入らない（受払表の期末残と同じ）。
  - 工程間の振替（前工程から・次工程へ）と分割・統合は同じ拠点・同じ品目の中で相殺するので出さない（受払表も列に出さない）。
戻り値: [{'houjin_id'（ロットの所有法人）,'kyoten_id','hizuke': date,'hinmoku_id','kbn','suuryou': Decimal}]
        （法人・拠点・日・品目・区分でまとめたもの。合計が0の組も出す）
```

### `ukeharai.ukeharai_csv(db: Database, *, shurui: str = SHUUKEI, houjin_cd: str | None = None, kyoten_cd: str | None = None, itm_cd: str | None = None, kaishi: str, shuuryou: str, kingaku: bool = False) -> str`

```text
受払表の CSV（Excel で開けるよう先頭に BOM、改行 CRLF）。条件は ukeharai_hyou と同じ。

引数: shurui＝'SHUUKEI'（集計表：行のキーと名前＋retsu_teigi() の列）／
      'MEISAI'（明細：集計表の各行の期間内の受払を、行ごとに時系列で。行のキー＋日時・区分・発生元・番号・現品票番号・
      増減・残高。分割・統合も出す）
      kingaku=True（原価の権限がある利用者だけに出すこと）: 期間は1か月。集計表は数量の列の後に金額の列
      （retsu_teigi(kingaku=True) の各列「〇〇（金額）」）・平均単価・通貨・試算（○）、明細は 金額・金額の残高 を足す
      （数量も取引の月で数える。genka_keisan.kingaku_hyou）
戻り値: CSV の文字列
例外: KIKAN_FUSEI、MASTER_NASHI、CSV_SHURUI_FUSEI、KINGAKU_KIKAN
```

### `ukeharai.ukeharai_hyou(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None, itm_cd: str | None = None, kaishi: str, shuuryou: str, kingaku: bool = False) -> dict`

```text
数量の受払表（拠点×工程グループ×工程×品目×単位）。日は拠点のタイムゾーンの暦日。

引数: kaishi・shuuryou＝'YYYY-MM-DD'（両端を含む）。houjin_cd（ロットの所有法人）・kyoten_cd・itm_cd（SUB は問わない）で絞る
行: 期首残（開始日より前の累計）か期間内の受払か輸送中がある行（結果が0でも出す）。工程なし＝工程グループ・工程が ''。
    期首残＋受（受入・産出・前工程から・移動入）−払（投入・出荷・廃棄・次工程へ・移動出）±棚卸調整＝期末残。
    払の列は正の数（取消の打ち消しは同じ列から差し引く）。分割・統合は列に出さない（相殺）。
    輸送中＝終了日の終わりに移動中の数量（移動先の行に出し、期末残には入れない）。
戻り値: {'kaishi','shuuryou','retsu': retsu_teigi() の list,
         'rows': [{'key': {'houjin_cd','kyoten_cd','itm_cd','sub1','sub2','sub3','tani','koutei_group_cd','koutei_cd'}
                            （ukeharai_meisai にそのまま渡せる）,
                   'houjin_cd','kyoten_cd','kyoten_mei','itm_cd','sub1','sub2','sub3','hinmoku_mei','tani',
                   'koutei_group_cd','koutei_group_mei','koutei_cd','koutei_mei',
                   'suuryou': {列キー: Decimal}（RETSU の全列。表示しない BUNKATSU・KAKOUHI も入る）,
                   'kishu_zan','kimatsu_zan','yusouchuu': Decimal}]（法人・拠点・品目・工程なしを後に・工程の順）}
kingaku=True（金額も出す。原価の権限がある利用者だけに出すこと）: 期間は1か月（初日〜末日。違えば KINGAKU_KIKAN）。
  数量も金額も「取引の月」で数える（締めた月は月次締めの保存値、締めていない月は試算。genka_keisan.kingaku_hyou）。
  戻り値に 'kingaku': True,'nengetsu','kingaku_retsu': retsu_teigi(kingaku=True),'shisan': bool（どれかの法人が試算）,
  'keikoku': [警告] が付き、各行に 'kingaku': {列キー: Decimal},'kishu_kingaku','kimatsu_kingaku','yusouchuu_kingaku',
  'heikin_tanka','tsuuka_cd','shisan','keikoku' が付く（genka_keisan.kingaku_hyou の行と同じ）
例外: KIKAN_FUSEI（日付の形・開始＞終了）、MASTER_NASHI（法人）、KINGAKU_KIKAN
```

### `ukeharai.ukeharai_meisai(db: Database, *, kyoten_cd: str, itm_cd: str, sub1: str = , sub2: str = , sub3: str = , tani: str | None = None, koutei_group_cd: str = , koutei_cd: str = , houjin_cd: str | None = None, kaishi: str, shuuryou: str, kingaku: bool = False) -> dict`

```text
受払表の1行の明細（期間内の受払を時系列で。分割・統合も出す）。行のキーは ukeharai_hyou の rows[].key をそのまま渡す。

引数: houjin_cd 省略時は拠点の管理元法人（品目の法人）、tani 省略時は品目の基準単位、工程なしは koutei_group_cd・koutei_cd＝''
戻り値: {'key','kishu_zan','kimatsu_zan','yusouchuu': Decimal,
         'meisai': [{'hassei_nichiji'（UTC の ISO 文字列）,'nichiji'（拠点の時刻 'YYYY-MM-DD HH:MM'）,'hizuke',
                     'retsu_cd','retsu_mei','gawa','hasseimoto_shubetsu_kbn','hasseimoto_mei'（例「受入」「工程の移り（到着）」
                     「ロット変換の取消」）,'hasseimoto_no'（受入番号・出荷番号・変換番号・移動伝票番号・不適合番号・棚卸番号、
                     工程の移りは工程実績番号か事象名）,'koutei_jisseki_no','genpinhyo_no','zougen'（±）,
                     'zandaka'（期首残からの累計）,'bunkatsu_tougou','torikeshi','aite_kyoten_cd'（移動の相手）}],
         'yusou': [{'idou_denpyou_no','genpinhyo_no','suuryou','shuppatsu_nichiji'}]（終了日の終わりに輸送中のもの）}
kingaku=True: 期間は1か月（初日〜末日）。genka_keisan.kingaku_meisai の戻り値（取引の月の明細に金額・金額の残高）を返す
例外: KIKAN_FUSEI、MASTER_NASHI（拠点・法人・品目）、KINGAKU_KIKAN
```

## idou.py

移動・出荷・受入。

- 法人内の拠点間移動・外注先への無償支給（出発・到着）＝ T_IDOU_DENPYOU（受払は作らない。ロットはそのまま）
  出発でロットを輸送中・所在＝移動先拠点にし、到着で仕掛中（工程が残っていれば）か在庫に戻す。ロットは全量で動く。
- 出荷＝ T_SHUKKA／T_SHUKKA_MEISAI＋受払（出荷−）。出荷先は顧客／グループ法人／外注先（有償支給）。
- 受入＝ T_UKEIRE＋新しいロット＋受払（受入＋）。法人間・有償支給の戻りは T_LOT_TAIOU で出荷側ロットとつなぐ。
  法人間の品目はグループ共通品目（M_HINMOKU_TAIOU）で対応させる。

### `idou.denpyou_ichiran(db: Database, *, houjin_cd: str | None = None, kubun: str | None = None, joutai: str | None = None) -> list[dict]`

```text
移動伝票と出荷をまとめた一覧（画面「拠点間移動・出荷・受入」。新しい順）。

引数: houjin_cd＝この法人が出す側か受ける側の伝票だけ（省略時はすべて）、
      kubun＝HOUJINNAI/GAICHUU_SHIKYUU/GAICHUU_MODORI/YUUSHOU_SHIKYUU/HOUJINKAN/KOKYAKU、joutai＝PREP/TRANSIT/DONE
状態: 移動伝票は 準備→出発前、輸送中→輸送中、到着→到着・受入済。出荷は 法人間・有償支給なら全明細が受入済で
      到着・受入済（それまでは輸送中）、顧客出荷は出荷済＝到着・受入済。取消は出さない。
戻り値: [{'denpyou_no','shubetsu'（IDOU/SHUKKA）,'kubun','kubun_mei','joutai','joutai_mei',
          'moto_houjin_cd','moto_houjin_mei','moto_kyoten_cd','moto_kyoten_mei',
          'saki_houjin_cd','saki_houjin_mei'（受ける側の法人。顧客出荷は出す側の法人）,'saki_kyoten_cd'（移動先・受入拠点）,
          'saki_cd','saki_mei'（行き先の表示：拠点・法人・取引先）,'shuppatsu_nichiji','touchaku_nichiji'（到着・最後の受入）,
          'aite_denpyou_no'（出荷は外部伝票番号、移動伝票は便番号）,
          'lots': [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','butsuri_joutai_kbn','shukka_meisai_id',
                    'ukeire': None | {'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','ukeire_no',
                                      'ukeire_nichiji','houjin_cd','kyoten_cd','taiou_shubetsu_kbn',
                                      'ukeire_tanka'（Decimal。None＝未入力）,'tsuuka_cd'（受入法人の機能通貨）}}]}]
```

### `idou.denpyou_shousai(db: Database, denpyou_no: str) -> dict`

```text
伝票1件（移動伝票番号か出荷番号）。戻り値: denpyou_ichiran の1行。例外: MASTER_NASHI
```

### `idou.gaichuu_shikyuu(db: Database, user: str, genpinhyo_no: str, gaichuusaki_kyoten_cd: str, **kw) -> dict`

```text
外注先への無償支給の出発（idou_shuppatsu の別名。移動先は拠点区分＝外注先であること）。
```

### `idou.haibun_zumi_check(db: Database, lot: dict, shukka_id: int | None = None) -> None`

```text
ロットが準備中の出荷（配分済み）に入っていれば HAIBUN_ZUMI（その出荷自身＝shukka_id は除く）。
```

### `idou.idou_shuppatsu(db: Database, user: str, genpinhyo_no: str, idou_saki_kyoten_cd: str, *, bin_no: str | None = None, idou_saki_hokan_basho_cd: str | None = None) -> dict`

```text
移動の出発（法人内の拠点間移動、外注先への無償支給、外注先からの戻り）。

条件: 移動先拠点の管理元法人＝ロットの所有法人（違えば出荷と受入で登録する）。ロットは仕掛中か在庫で、着手中でない。
      受注の引当（引当中・出荷準備中）が1つでもあれば動かさない（移動はロット全量で動く。HIKIATE_ZUMI_IDOU）。
記録: T_IDOU_DENPYOU（輸送中、出発日時、出発前の物理状態・場所＝出発の取消で戻す値。DESIGN_NOTES 225）。
      T_LOT は物理状態＝輸送中、所在拠点＝移動先、所在場所＝移動先場所。
戻り値: {'idou_denpyou_no','idou_denpyou_id','kubun': 'HOUJINNAI'|'GAICHUU_SHIKYUU'|'GAICHUU_MODORI','lot': lot_summary}
例外: HOUJIN_CHIGAI_IDOU, IDOU_SAKI_ONAJI, LOT_SHIYOU_FUKA, HIKIATE_ZUMI_IDOU
```

### `idou.idou_touchaku(db: Database, user: str, idou_denpyou_no: str, *, hokan_basho_cd: str | None = None) -> dict`

```text
移動の到着。ロットを仕掛中（工程が残っていれば）か在庫に戻し、工程遷移履歴に到着を追記する。

戻り値: {'idou_denpyou_no','lot': lot_summary}
例外: IDOU_JOUTAI（輸送中でない）
```

### `idou.ikisaki_kouho(db: Database, kyoten_cd: str, kubun: str) -> list[dict]`

```text
出発の行き先の候補。

HOUJINNAI＝同じ法人の外注先以外の拠点（出す拠点を除く）、GAICHUU_SHIKYUU＝同じ法人の外注先拠点、
HOUJINKAN＝ほかのグループ法人、YUUSHOU_SHIKYUU＝外注先の取引先、KOKYAKU＝顧客の取引先。
戻り値: [{'cd','mei','sub'}]（cd は shuppatsu_touroku の ikisaki_cd に渡す値）
```

### `idou.mi_ukeire_shukka(db: Database, houjin_cd: str) -> list[dict]`

```text
この法人あてで、まだ受入していないグループ法人からの出荷明細（受入画面の候補）。

戻り値: [{'shukka_meisai_id','shukka_no','shukka_nichiji','shukka_houjin_cd','genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou'}]
```

### `idou.ship_lot(db: Database, user: str, shori: str, k: dict, sid: int, lot: dict, q, now, *, shukkasaki_kbn: str | None = None, meisai_id: int | None = None) -> None`

```text
1ロットの出荷（検証、受払の出荷−、ロットの数量・状態、法人間移動のステップの完了）。明細は呼び出し側。
shukkasaki_kbn＝出荷先区分（省略時は出荷 sid から引く）。期限切れ・顧客向けの出荷前検査・顧客へは在庫だけの門（shukka_kenshou）を
ここで最後に確かめる。meisai_id＝出荷明細（渡せば出荷前の物理状態・工程状態を明細に残す。出荷の取消で戻す。DESIGN_NOTES 223）。
```

### `idou.shukka(db: Database, user: str, *, kyoten_cd: str, shukkasaki_kbn: str, meisai: list[dict], torihikisaki_cd: str | None = None, aite_houjin_cd: str | None = None, gaibu_denpyou_no: str | None = None) -> dict`

```text
出荷（顧客／グループ法人／外注先＝有償支給）。

引数: meisai＝[{'genpinhyo_no': .., 'suuryou': ..（省略時は全量）}]
      shukkasaki_kbn＝CUSTOMER（torihikisaki_cd 必須）/ GROUP（aite_houjin_cd 必須）/ SUBCON（torihikisaki_cd 必須）
条件: 各ロットが出荷拠点にあり、仕掛中か在庫、保留中・不合格・着手中でない。数量はロットの現在数量以下で、
      受注の引当中を割らない（数量 ≤ ロットの数量 − 引当中。超えれば HIKIATE_ZUMI。受注の出荷は受注の出荷準備から）。
      使用期限が切れていない（KIGEN_GIRE）。顧客向けは在庫のロットだけで（KOKYAKU_SHUKKA_ZAIKO_NOMI）、出荷前検査が要る品目は
      品質が合格・条件付き（SHUKKA_KENSA_MI。DESIGN_NOTES 175・176）。
記録: T_SHUKKA（出荷済）、T_SHUKKA_MEISAI、T_LOT_UKEHARAI（出荷−、発生元＝出荷）。
      ロットの数量を減らし、0 になれば物理状態＝出荷済。現在ステップが法人間移動のステップなら工程遷移履歴に完了を追記。
戻り値: {'shukka_no','shukka_id','meisai': [{'shukka_meisai_id','genpinhyo_no','suuryou'}]}
例外: SHUKKA_SAKI_FUMEI, SHUKKA_SUURYOU_CHOUKA, HORYUU_LOT_SOUSA_FUKA, FUGOUKAKU, LOT_SHIYOU_FUKA, SHOZAI_CHIGAI,
      HIKIATE_ZUMI, KIGEN_GIRE, SHUKKA_KENSA_MI, KOKYAKU_SHUKKA_ZAIKO_NOMI, REWORK_CHUU（リワーク中。DESIGN_NOTES 206）
```

### `idou.shukka_torikeshi(db: Database, user: str, shukka_no: str, *, riyuu: str) -> dict`

```text
出荷済の出荷を取り消す（顧客・グループ法人・外注先〈有償支給〉。DESIGN_NOTES 223）。

直接の出荷（shukka・shuppatsu_touroku で作ったもの）は出荷を取消にし、ロットを出荷の前に戻す。
倉庫の出荷（souko.shukka_kakutei で確定したもの。受注の出荷準備を含む）は出荷を取消にし、同じ出荷先・同じ明細の準備中の
出荷（新しい出荷番号。MOTO_SHUKKA_ID＝元の出荷）を作る（ロットは出荷場のまま＝ピッキング済み）。受注の引当は出荷済から
出荷準備中に戻して新しい明細を指し、受注明細・受注の状態を数え直す。もう一度 souko.shukka_kakutei で確定でき、
souko.haibun_torikeshi で準備を取り消せる。
条件: 出荷済。相手（グループ法人・外注先の戻り）がまだ受け入れていない（TORIKESHI_AITE_UKEIRE_ZUMI）。出荷の後にロットを
      使っていない（TORIKESHI_ATO_SHIYOU）。受注の明細が打ち切り・取消でない（TORIKESHI_FUKA）。月次締めは見ない
      （打ち消しは取消の日時に入る。完了の取消と同じ）。
記録: T_LOT_UKEHARAI（出荷＋、発生元＝出荷の取消・出荷ID）、T_LOT（数量を戻し、出荷済になっていれば出荷前の物理状態・
      工程状態に戻す）、法人間移動のステップを出荷で終えていれば T_LOT_KOUTEI_RIREKI（取消による戻り。工程実績なし）、
      T_SHUKKA（取消・取消理由）。倉庫の出荷は新しい T_SHUKKA（準備）・T_SHUKKA_MEISAI・T_JUCHU_HIKIATE（出荷準備中）。
戻り値: {'shukka_no','joutai_kbn': 'CANCELLED','shin_shukka_no': str|None（倉庫の出荷で作った準備中の出荷）,
         'lots': [lot_summary],'juchu_nos': [受注番号],'jidou_kaijo': [..]}
例外: TORIKESHI_RIYUU_NASHI, MASTER_NASHI, SHUKKA_JOUTAI, TORIKESHI_AITE_UKEIRE_ZUMI, TORIKESHI_ATO_SHIYOU, TORIKESHI_FUKA
```

### `idou.shuppatsu_torikeshi(db: Database, user: str, idou_denpyou_no: str, *, riyuu: str) -> dict`

```text
移動の出発を取り消す（法人内の拠点間移動・外注先への無償支給〈gaichuu_shikyuu〉・外注先からの戻り。DESIGN_NOTES 225）。

条件: 移動伝票が輸送中で、ロットが輸送中のまま（出発の後に使っていない。TORIKESHI_ATO_SHIYOU）。出発が月次締めに入って
      いない（移動は受払を作らず、受払表は伝票の日時から作るため。TORIKESHI_SHIME_ZUMI）。
記録: T_IDOU_DENPYOU（取消・取消理由）。T_LOT は所在拠点＝移動元、所在場所・物理状態＝出発前の値（伝票に残した値。
      移行前の伝票は場所なし、物理状態は工程が残っていれば仕掛中・ほかは在庫）。受払・工程遷移履歴は作らない。
戻り値: {'idou_denpyou_no','joutai_kbn': 'CANCELLED','lot': lot_summary}
例外: TORIKESHI_RIYUU_NASHI, MASTER_NASHI, IDOU_JOUTAI, TORIKESHI_SHIME_ZUMI, TORIKESHI_ATO_SHIYOU, TORIKESHI_FUKA
```

### `idou.shuppatsu_touroku(db: Database, user: str, *, kyoten_cd: str, kubun: str, genpinhyo_nos: list[str], ikisaki_cd: str, aite_denpyou_no: str | None = None) -> dict`

```text
出発を登録する（積んだロットをまとめて。1トランザクション）。

引数: kubun＝HOUJINNAI/GAICHUU_SHIKYUU（移動伝票をロットごとに作る。ikisaki_cd＝拠点コード、aite_denpyou_no は便番号に入れる）
      HOUJINKAN（ikisaki_cd＝相手法人コード）/ YUUSHOU_SHIKYUU / KOKYAKU（ikisaki_cd＝取引先コード）＝出荷1件・明細はロットごと（全量）
条件: 各ロットが kyoten_cd にあること（SHOZAI_CHIGAI）。法人間は相手法人の品目にグループ共通品目で対応があること
      （HINMOKU_TAIOU_NASHI）。そのほかは idou_shuppatsu・shukka の条件。
戻り値: {'kubun','denpyou_nos': [..],'lots': [lot_summary]（出発後）}
例外: SHOZAI_CHIGAI, UKEIRE_MOTO_FUSEI（ロットが無い・区分が不正）ほか idou_shuppatsu・shukka の例外
```

### `idou.torikeshi(db: Database, user: str, shubetsu: str, no: str, *, riyuu: str) -> dict`

```text
種類を選んで取り消す（画面の「取消」ボタン用。shubetsu は torikeshi_kakunin と同じ）。
戻り値・例外: shukka_torikeshi・ukeire_torikeshi・shuppatsu_torikeshi・touchaku_torikeshi・lot_henkan.henkan_torikeshi のもの
```

### `idou.torikeshi_kakunin(db: Database, shubetsu: str, no: str) -> dict`

```text
取消できるかを確かめる（取消を試して戻す。何も記録しない）。

引数: shubetsu＝SHUKKA（出荷番号）/ UKEIRE（受入番号）/ SHUPPATSU・TOUCHAKU（移動伝票番号）/ HENKAN（ロット変換番号）
戻り値: {'kanou': bool,'error': None | GyoumuError.to_dict()（止める理由と次にすること）,'kekka': 取消した場合の戻り値 | None}
```

### `idou.torikeshi_kouho(db: Database, kyoten_cd: str, *, shubetsu: str | None = None, kensuu: int = 20, kakunin: bool = True) -> list[dict]`

```text
拠点の取り消せる候補の取引（新しい順。種類ごとに kensuu 件まで）。出荷＝出荷済（出荷拠点）、受入＝受入済（受入拠点）、
移動の出発＝輸送中（移動元）、移動の到着＝到着（移動先）、分割・統合＝人が分割・統合画面で行った確定の変換（入力ロットの
今の拠点）。

引数: shubetsu＝TORIKESHI_SHUBETSU のキーで絞る（省略時はすべて）、kakunin＝各行を torikeshi_kakunin で確かめる
戻り値: [{'shubetsu','shubetsu_mei','no','nichiji','naiyou'（行き先・相手など）,'genpinhyo_nos': [..],
          'kanou': bool|None（kakunin=False は None）,'error': None | dict}]（日時の新しい順）
```

### `idou.torikeshi_rireki(db: Database, kyoten_cd: str, *, shubetsu: list[str] | None = None, kensuu: int = 20) -> list[dict]`

```text
拠点で取り消した取引（画面の「取り消した取引」。何も記録しない）。種類ごとに kensuu 件まで。
拠点の決め方は torikeshi_kouho と同じ（出荷＝出荷拠点、受入＝受入拠点、出発の取消＝移動元、到着の取消＝移動先、
分割・統合＝入力ロットの今の拠点）。到着の取消は、伝票が取消のあと更新されていない（輸送中のまま）ものだけ。

引数: shubetsu＝TORIKESHI_SHUBETSU のキーの並びで絞る（省略時はすべて）
戻り値: [{'shubetsu','shubetsu_mei','no'（取り消した取引の番号）,'torikeshi_nichiji','riyuu'（取消の理由）,
          'torikeshisha'（取り消した利用者の表示名）,'naiyou'（行き先・相手など）,'genpinhyo_nos': [..]}]
        （取消の日時の新しい順）
```

### `idou.touchaku_torikeshi(db: Database, user: str, idou_denpyou_no: str, *, riyuu: str) -> dict`

```text
移動の到着を取り消す（輸送中に戻す。DESIGN_NOTES 225）。続けて shuppatsu_torikeshi で出発も取り消せる。

条件: 移動伝票が到着で、到着の後にロットを使っていない（TORIKESHI_ATO_SHIYOU。受注の引当中は数えず、自動で外す）。
      到着が月次締めに入っていない（TORIKESHI_SHIME_ZUMI）。
記録: T_IDOU_DENPYOU（輸送中・到着日時を空・取消理由）。T_LOT は物理状態＝輸送中、所在場所＝伝票の移動先場所。
      到着で足した工程遷移履歴（到着）は論理削除する（到着が無かったことにする。伝票の到着日時と同じ扱い）。
戻り値: {'idou_denpyou_no','joutai_kbn': 'TRANSIT','lot': lot_summary,'jidou_kaijo': [..]}
例外: TORIKESHI_RIYUU_NASHI, MASTER_NASHI, IDOU_JOUTAI, TORIKESHI_SHIME_ZUMI, TORIKESHI_ATO_SHIYOU, TORIKESHI_FUKA
```

### `idou.touchaku_ukeire(db: Database, user: str, *, denpyou_no: str, kyoten_cd: str, seihin_bop_id: int | None = None, hinmoku_id: int | None = None, suuryou=None, hokan_basho_cd: str | None = None, tanka=None, tanka_meisai: dict | None = None) -> dict`

```text
輸送中の伝票の到着（移動伝票）または受入（法人間出荷・有償支給。まだ受け入れていない明細をまとめて）。1トランザクション。

引数: kyoten_cd＝受ける拠点（端末の拠点）。移動伝票は移動先拠点、法人間は相手法人の拠点、有償支給は出した法人の拠点であること。
      seihin_bop_id＝法人間の受入ロットを受入法人の製品BOPの仕掛として始めるとき（省略時は在庫）
      hinmoku_id・suuryou＝有償支給の戻りの品目（自法人）と数量（省略時は出荷数量）。明細が複数でも同じ品目
      tanka＝受入単価（全明細に同じ値）、tanka_meisai＝{出荷明細ID: 受入単価}（こちらが優先）。省略時は ukeire と同じ
戻り値: {'denpyou_no','kubun','shubetsu',
         'taiou': [{'shukka_genpinhyo_no','shukka_itm_cd','shukka_sub1','shukka_suuryou','ukeire_genpinhyo_no','itm_cd','sub1',
                    'hinmoku_mei','suuryou','tani','houjin_cd','ukeire_no','ukeire_tanka','lot_taiou_id'}]（受入のとき）,
         'lots': [lot_summary]（到着のとき）, 'denpyou': denpyou_shousai の形（登録後）}
例外: IDOU_JOUTAI, UKEIRE_ZUMI, UKEIRE_MOTO_FUSEI（顧客出荷・受ける拠点が違う）, HINMOKU_TAIOU_NASHI ほか ukeire の例外
```

### `idou.tsumi_kakunin(db: Database, genpinhyo_no: str, kyoten_cd: str, kubun: str) -> dict`

```text
出発に積む現品票をスキャンしたときの確認（何も記録しない）。

引数: kyoten_cd＝出す拠点（端末の拠点）、kubun＝denpyou_ichiran の区分（出荷系は保留・不合格も確かめる）
戻り値: {'lot': lot_summary＋{'koutei_joutai_kbn'}, 'errors': [GyoumuError.to_dict()]（空なら積める）,
         'chuui': [文字列]（保留中の移動など。積めるが注意）}
例外: LOT_NASHI
```

### `idou.tsumi_kouho(db: Database, kyoten_cd: str, kubun: str) -> list[dict]`

```text
その拠点から出せるロットの候補（デモ用の「候補」ボタン）。戻り値: [lot_summary]（現品票番号順）
```

### `idou.ukeire(db: Database, user: str, *, kyoten_cd: str, ukeiremoto_kbn: str, suuryou=None, hinmoku_id: int | None = None, shukka_meisai_id: int | None = None, torihikisaki_cd: str | None = None, gaibu_denpyou_no: str | None = None, shiiresaki_lot_no: str | None = None, seihin_bop_id: int | None = None, genpinhyo_no: str | None = None, hinshitsu: str | None = None, hokan_basho_cd: str | None = None, tanka=None, seizou_bi: str | None = None, shiyou_kigen_bi: str | None = None) -> dict`

```text
受入（受入法人で新しいロットを作る）。

引数:
    ukeiremoto_kbn … SUPPLIER（仕入先。hinmoku_id・suuryou・torihikisaki_cd 必須）
                     GROUP（グループ法人。shukka_meisai_id 必須。品目はグループ共通品目で対応、数量は換算係数で換算）
                     SUBCON（外注先＝有償支給の戻り。shukka_meisai_id・hinmoku_id・suuryou 必須）
    seihin_bop_id  … 受入ロットを受入法人の製品BOPの仕掛として始めるとき（最初のステップの待ち）。省略時は在庫
    genpinhyo_no   … 事前印刷のラベル番号（拠点の範囲内）
    hinshitsu      … 品質状態（省略時：GROUP は出荷側ロットを引き継ぎ、ほかは PASS）
    tanka          … 受入単価（受入の単位＝品目の基準単位あたり・受入法人の機能通貨）。省略（None・空）時は受入元の取引先の
                     仕入単価マスタ（受入の日に有効なもの）、それも無ければ NULL（DESIGN_NOTES 98）
    seizou_bi・shiyou_kigen_bi … 製造日・使用期限（'YYYY-MM-DD'。SUPPLIER・SUBCON だけ。省略時は 製造日＝受入拠点の今日、
                     期限＝製造日＋品目の有効日数）。GROUP は出荷側ロットの製造日・期限を引き継ぐ（品目コードが変わっても。
                     渡しても使わない）。DESIGN_NOTES 170
記録: T_UKEIRE（受入単価を含む）、新しい T_LOT と発行履歴（受入時発行）、T_LOT_UKEHARAI（受入＋、発生元＝受入）。
      GROUP・SUBCON は T_LOT_TAIOU（法人間／有償支給。出荷明細と受入の両側を持つ）で系譜をつなぐ。
戻り値: {'ukeire_no','ukeire_id','ukeire_tanka': Decimal|None,'lot': lot_summary,'lot_taiou_id': int|None,
         'shukka_lot_genpinhyo_no': str|None}
例外: UKEIRE_MOTO_FUSEI, UKEIRE_ZUMI, HINMOKU_TAIOU_NASHI, TANKA_FUSEI, SEIZOU_HIZUKE_FUSEI（日付の形）,
      KIGEN_FUSEI（期限が製造日より前）
```

### `idou.ukeire_torikeshi(db: Database, user: str, ukeire_no: str, *, riyuu: str) -> dict`

```text
受入を取り消す（仕入先・グループ法人・外注先〈有償支給の戻り〉。DESIGN_NOTES 224）。

条件: 受入済。受け入れたロットに手を付けていない（数量＝受入数量で、受入の後の取引に使っていない。TORIKESHI_ATO_SHIYOU・
      TORIKESHI_FUKA）。ロットの処置の決まった不適合が無い（TORIKESHI_SHOCHI_ZUMI）。月次締めは見ない（打ち消しは取消の日時）。
記録: T_LOT_UKEHARAI（受入−、発生元＝受入の取消・受入ID）、T_LOT（数量0・論理削除）、T_UKEIRE（取消・取消理由）。
      法人間・有償支給は T_LOT_TAIOU を論理削除する（出荷側は未受入に戻り、もう一度受け入れられる）。
      ロットを指す処置前の不適合・保留・検査結果・使用期限の変更履歴・棚卸の明細は完了の取消と同じに片付ける（DESIGN_NOTES 201）。
      ロットの受注の引当は自動で外す。
戻り値: {'ukeire_no','joutai_kbn': 'CANCELLED','genpinhyo_no'（無効にしたロット）,'shukka_no': str|None（未受入に戻した出荷）,
         'jidou_kaijo': [..]}
例外: TORIKESHI_RIYUU_NASHI, MASTER_NASHI, UKEIRE_JOUTAI, TORIKESHI_ATO_SHIYOU, TORIKESHI_FUKA, TORIKESHI_SHOCHI_ZUMI
```

## souko.py

倉庫：出荷のロット配分とピッキング、棚卸。

出荷の配分（設計書に無い機能。DESIGN_NOTES 53〜56）：
  出荷予定（出荷先・品目・数量・参照番号）に在庫ロットを先入れ先出しで配分し、出荷を「準備」（T_SHUKKA.JOUTAI_KBN＝PREP）で
  作る。配分したロットと数量は出荷明細。ピッキング＝配分したロットをスキャンして拠点の出荷場（保管場所の区分＝SHIP）へ移す
  （一部の数量だけ配分したロットはその場で分割する。理由＝出荷単位調整）。全部が出荷場にそろったら出荷を確定する
  （idou.shukka と同じ受払・状態の更新。法人間なら相手法人で受入できる）。受注なしの配分の参照番号（相手伝票番号）は文字列だけで
  照合しない。受注（services/juchu.py）の出荷準備も同じ準備中の出荷を作り、ピッキング・確定・取消はここで行う（確定で受注の出荷済数、
  取消で引当中に戻す。DESIGN_NOTES 126）。受注の引当中の数量は配分しない（DESIGN_NOTES 123）。
棚卸：拠点の在庫・仕掛のロットを並べて始め、実棚数量を入れるたびにその時点のロットの数量を帳簿として取り直して
差異（実棚−帳簿）を残し、確定で差異を今の数量に加える受払（棚卸調整、発生元＝棚卸）にする（DESIGN_NOTES 56・217）。

### `souko.haibun(db: Database, user: str, *, kyoten_cd: str, shukkasaki_kbn: str, gyou: list[dict], torihikisaki_cd: str | None = None, aite_houjin_cd: str | None = None, gaibu_denpyou_no: str | None = None) -> dict`

```text
出荷予定にロットを配分し、出荷を準備（PREP）で作る。

引数: gyou＝[{'hinmoku_id', 'suuryou'}]（品目ごとの出荷数量）、shukkasaki_kbn＝CUSTOMER/GROUP/SUBCON（idou.shukka と同じ）、
      gaibu_denpyou_no＝参照番号（受注番号など。照合しない）
配分: 拠点の配分できる在庫（haibun_kanou_zaiko の条件。顧客向けは出荷前検査が済んだロットだけ）を、先入れ先出し
      （使用期限の早い順〈期限なしは最後〉→ 製造日の古い順 → 現品票番号。DESIGN_NOTES 171）に全量ずつ取り、
      最後のロットは必要な数量だけ（ピッキングで分割する）。受注の引当中の数量は使わない（ロットの数量−引当中まで）。
記録: T_SHUKKA（準備、出荷日時なし）、T_SHUKKA_MEISAI（配分したロットと数量）。受払・ロットはまだ動かさない。
戻り値: shukka_junbi_shousai と同じ形
例外: HAIBUN_GYOU_NASHI、HAIBUN_ZAIKO_FUSOKU、SUURYOU_FUSEI、SHUKKA_SAKI_FUMEI、MASTER_NASHI
```

### `souko.haibun_kanou_zaiko(db: Database, kyoten_cd: str, shukkasaki_kbn: str | None = None) -> list[dict]`

```text
拠点で配分できる在庫（在庫・数量あり・保留でも不合格でもない・使用期限が切れていない・ほかの出荷準備に配分されていない）を
品目ごとに。受注の引当中の数量は除く（数量＝ロットの数量−引当中。引当で空きの無いロットは数えない）。
shukkasaki_kbn＝'CUSTOMER'（顧客向け）なら、出荷前検査が要る品目で検査が済んでいない（品質が合格・条件付きでない）ロットも除き、
その数量を 'kensa_mi_suuryou' に出す（それしか無い品目も 数量0 の行で出す。DESIGN_NOTES 175）。

戻り値: [{'hinmoku_id','itm_cd','sub1','hinmoku_mei','tani','lot_suu','suuryou','kensa_mi_suuryou'}]（品目コード順）
```

### `souko.haibun_torikeshi(db: Database, user: str, shukka_no: str) -> dict`

```text
配分を取り消す（出荷＝取消）。出荷場へ移したロットは置き場所を空ける（棚へ戻すのは現物の運用）。
受注から作った出荷なら、出荷準備中の引当を引当中に戻す（そのロットが使えなくなっていれば自動で外す）。

戻り値: {'shukka_no','lots': [現品票番号],'jidou_kaijo': [{'juchu_no','gyou_no','genpinhyo_no','suuryou','riyuu'}]}
```

### `souko.jitsudana_nyuuryoku(db: Database, user: str, tanaoroshi_no: str, genpinhyo_no: str, suuryou) -> dict`

```text
実棚数量を入れる（数え直しは上書き）。明細に無いロットでも、その拠点のロットなら行を足す。
入れるたびに（数え直しも）、その時点のロットの数量を帳簿数量として取り直し、差異＝実棚−帳簿を残す
（開始から数えるまでに動いた分は差異に入れない。DESIGN_NOTES 217）。

記録: T_TANAOROSHI_MEISAI（帳簿数量・実棚数量・差異）
戻り値: {'genpinhyo_no','choubo_suuryou','jitsudana_suuryou','sai_suuryou','tsuika': bool}
例外: SHUKKA_JOUTAI に準じる TANAOROSHI 状態、TANAOROSHI_TAISHOU_GAI、SUURYOU_FUSEI
```

### `souko.picking(db: Database, user: str, shukka_no: str, genpinhyo_no: str) -> dict`

```text
ピッキング：配分したロットをスキャンして出荷場へ移す。一部の数量だけ配分したロットは配分の数量を切り出し
（分割、理由＝出荷単位調整）、切り出したロットを出荷場へ移して明細を付け替える。受注から作った出荷なら、その明細の
出荷準備中の引当も新しいロットへ付け替える（元のロットに残る数量はほかの受注の引当中を割れない）。

戻り値: {'genpinhyo_no'（出荷場へ移したロット。分割したら新しい現品票）,'bunkatsu_moto': 元の現品票|None,
         'suuryou','sumi': bool（すでにピッキング済みだった）,'shousai': shukka_junbi_shousai}
例外: SHUKKA_JOUTAI、PICKING_TAISHOU_GAI、SHUKKABA_NASHI、KIGEN_GIRE、SHUKKA_KENSA_MI（顧客向け）、分割の例外
```

### `souko.shiire_ukeire_ichiran(db: Database, kyoten_cd: str, limit: int = 30) -> list[dict]`

```text
拠点の仕入先からの受入（新しい順。取り消した受入は出さない。DESIGN_NOTES 224）。

戻り値: [{'ukeire_no','ukeire_nichiji','torihikisaki_mei','genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani',
          'shiiresaki_lot_no','gaibu_denpyou_no','ukeire_tanka'}]
```

### `souko.shukka_junbi_ichiran(db: Database, kyoten_cd: str | None = None) -> list[dict]`

```text
準備中の出荷（配分済み・未確定）。進み具合つき。新しい順。

戻り値: [{'shukka_no','shukkasaki_kbn','saki_mei','gaibu_denpyou_no','kyoten_cd','touroku_nichiji',
          'lot_suu','picking_zumi','hinmoku': '品目の要約',
          'juchu_nos': [受注番号]（受注から出荷準備した出荷。受注なしは空）}]
```

### `souko.shukka_junbi_shousai(db: Database, shukka_no: str) -> dict`

```text
出荷準備の明細（配分したロット・数量・置き場所・ピッキング済みか）。

戻り値: {'shukka_no','joutai_kbn','shukkasaki_kbn','saki_mei','gaibu_denpyou_no','kyoten_cd',
         'juchu_nos': [受注番号]（受注から出荷準備した出荷。受注なしは空）,
         'meisai': [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou'（配分）,'lot_suuryou'（ロットの現在数量）,'tani',
                     'hokan_basho_mei','picking_zumi': bool,'bunkatsu': bool（一部の配分でピッキング時に分割する）,
                     'kigen_gire': bool（準備中で使用期限が切れた）,
                     'shukka_kensa_mi': bool（準備中の顧客向けで出荷前検査が済んでいない。DESIGN_NOTES 175）}],
         'picking_zumi': int, 'lot_suu': int, 'goukei': [{'itm_cd','sub1','hinmoku_mei','suuryou','tani'}]}
```

### `souko.shukka_kakutei(db: Database, user: str, shukka_no: str) -> dict`

```text
出荷を確定する（全部のロットが出荷場にそろっていること）。idou.shukka と同じ受払（出荷−）・ロットの更新をし、
出荷を出荷済（出荷日時＝今）にする。法人間なら相手法人の拠点で受入できる。受注から作った出荷なら、その引当を出荷済にして
受注明細の出荷済数を増やす（残数0で明細が完了、全明細で受注が完了）。

戻り値: {'shukka_no','meisai': [{'genpinhyo_no','suuryou'}]}
例外: SHUKKA_JOUTAI、PICKING_MI、出荷の検証（保留・不合格など）
```

### `souko.shukka_kakutei_torikeshi(db: Database, user: str, shukka_no: str, *, riyuu: str) -> dict`

```text
確定した出荷を取り消し、確定の前（準備中・ピッキング済み）に戻す（DESIGN_NOTES 223）。中身は idou.shukka_torikeshi：
元の出荷は取消になり、同じ明細の準備中の出荷（新しい出荷番号）ができる。受注の引当は出荷準備中に戻る。
もう一度 shukka_kakutei で確定するか、haibun_torikeshi で準備を取り消す。
戻り値・例外: idou.shukka_torikeshi と同じ（'shin_shukka_no'＝準備中に戻した出荷）。倉庫で確定した出荷でなければ
TORIKESHI_FUKA（直接の出荷は idou.shukka_torikeshi で取り消す）
```

### `souko.tanaoroshi_ichiran(db: Database, kyoten_cd: str | None = None) -> list[dict]`

```text
棚卸の一覧（新しい順）。戻り値: [{'tanaoroshi_no','kyoten_cd','kijun_nichiji','joutai_kbn','lot_suu','nyuuryoku_zumi','sai_suu'}]
```

### `souko.tanaoroshi_kaishi(db: Database, user: str, kyoten_cd: str) -> dict`

```text
棚卸を始める：拠点の在庫・仕掛のロット（数量あり、着手中でない）を明細に並べる。拠点ごとに実施中は1つ。
明細の帳簿数量は開始時の数量を仮に入れ、実棚を入れたときにその時点の数量で取り直す（DESIGN_NOTES 217）。

記録: T_TANAOROSHI（実施中、基準日時＝今）、T_TANAOROSHI_MEISAI（帳簿数量＝開始時の数量）
戻り値: tanaoroshi_shousai と同じ形
例外: TANAOROSHI_JISSHI_CHUU
```

### `souko.tanaoroshi_kakutei(db: Database, user: str, tanaoroshi_no: str) -> dict`

```text
棚卸を確定する。実棚を入れた行は、入力時に残した差異（実棚−数えた時点の帳簿）をロットの今の数量に加え、
差異を受払（棚卸調整、発生元＝棚卸）にする（実棚の値で上書きしない。数えた後に分割・消費・出荷・移動で動いた分は
そのまま残る。DESIGN_NOTES 217）。差異 0 の行と実棚を入れていない行は調整しない。着手中・出荷済などになったロット、
部材として読み込み中のロット、今の数量＋差異が負になるロット（数えた後に、数えた数より多く出て行った）は調整せず、
理由つきで返す。減らしたロットの数量が受注の引当を下回れば、足りない分の引当を自動で外す。

記録: T_LOT_UKEHARAI（棚卸調整）、T_LOT（数量）、T_TANAOROSHI（確定）
戻り値: {'tanaoroshi_no','chousei': [{'genpinhyo_no','zougen'}],'mi_nyuuryoku': 件数,
         'tobashi': [{'genpinhyo_no','sai_suuryou','riyuu'}],
         'jidou_kaijo': [{'juchu_no','gyou_no','genpinhyo_no','suuryou','riyuu'}]}
```

### `souko.tanaoroshi_shousai(db: Database, tanaoroshi_no: str) -> dict`

```text
棚卸の明細。帳簿（choubo_suuryou）は、実棚を入れた行は入れた時点の数量、まだの行は実施中ならロットの今の数量
（入れたときにこの値が帳簿になる。確定後は明細に残した値）。genzai_suuryou はロットの今の数量（DESIGN_NOTES 217）。

戻り値: {'tanaoroshi_no','kyoten_cd','joutai_kbn','kijun_nichiji',
'meisai': [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','tani','hokan_basho_mei','butsuri_joutai_kbn',
            'choubo_suuryou','genzai_suuryou','jitsudana_suuryou'|None,'sai_suuryou'|None}], 'lot_suu','nyuuryoku_zumi','sai_suu'}
```

## juchu.py

受注：登録・変更・取消・打ち切り、ロットの引当（候補の提案・手で選ぶ・解除・再引当）、出荷準備、一覧・詳細、販売単価。

- 受注（T_JUCHU）＝見出し（受注先：顧客 CUSTOMER／グループ法人 GROUP、出荷拠点、受注日、顧客注文番号）、
  受注明細（T_JUCHU_MEISAI）＝行（品目・受注数〈品目の基準単位〉・納期・販売単価）、
  受注引当（T_JUCHU_HIKIATE）＝受注明細×ロット×引当数（引当中→出荷準備中→出荷済／解除・自動解除）。
- 登録と引当は別の操作（juchu_touroku の hikiate=True で登録と同時に引き当てることもできる）。
- 引当の対象：出荷拠点の良品在庫（物理状態＝在庫・保留でない・不合格でない・数量あり・作業中の部材でない）。
  引当できる数量＝ロット数量 −（全受注の引当中）−（準備中の出荷の出荷明細）。候補はロットの登録（発行・受入）の古い順。
  足りなければある分だけ引き当て、残りは引当待ち。saihikiate で納期の早い受注から引き当て直す（自動では動かさない）。
- 出荷準備（shukka_junbi）：引当中のロットで倉庫の出荷（T_SHUKKA＝準備、出荷明細）を作り、引当を出荷準備中にして出荷明細を指す。
  ピッキング・確定・取消は倉庫（services/souko.py）のまま。確定で出荷済数が増え、残数0で明細が完了、全明細で受注が完了。
- 数量・納期・単価はいつでも直せる。数量は（出荷済＋出荷準備中）を下回れず、減らした分の引当は外す。
  明細の取消は出荷も準備も無い明細だけ。残りを打ち切って完了にできる（引当は外す）。
- 金額＝数量×販売単価（法人の機能通貨。通貨の桁で丸める。消費税は扱わない）。原価（受払表・月次締め）には入れない。
判断は docs/DESIGN_NOTES.md 120〜。

### `juchu.hanbai_tanka(db: Database, *, torihikisaki_id: int, hinmoku_id: int, tani: str, hizuke: date | datetime | str | None = None, tz: str | None = None) -> dict | None`

```text
指定日に有効な販売単価（M_HANBAI_TANKA。取引先×品目×単位）。

同じ単位の行を優先し、無ければ品目単位換算（基準単位は係数1）で直せる別の単位の行から換算する
（単価 × 求める単位の係数 ÷ 行の単位の係数）。どちらも有効開始日 ≤ 指定日で最も新しい行（genka.shiire_tanka と同じ規則）。
引数: hizuke＝日付か日時（tz のタイムゾーンの暦日）。省略時は今日
戻り値: {'tanka': Decimal（求める単位あたり）,'tani','moto_tani','kansan': bool,'tekiyou_kaishi_bi','hanbai_tanka_id'} か None
```

### `juchu.hikiate(db: Database, user: str, juchu_no: str, gyou_no: int | None = None, *, lots: list[dict] | None = None) -> dict`

```text
ロットを引き当てる。

lots 省略：候補（hikiate_kouho）の古い順に引当待ちを埋める（gyou_no 省略で未完了の全行）。足りなければある分だけ引き当て、
           残りは引当待ちのまま（再引当 saihikiate で後から）。
lots＝[{'genpinhyo_no','suuryou'}]：画面で選び直したロットと数量（gyou_no 必須）。各ロットは候補の条件
           （出荷拠点・同じ品目・良品在庫・空きがある）を満たし、数量は空き以下、合計は引当待ち以下であること。
記録: T_JUCHU_HIKIATE（引当中。同じ行×ロットの引当中があれば数量を足す）。受払・ロットは動かさない
戻り値: {'juchu_no','hikiate': [{'gyou_no','genpinhyo_no','suuryou'}],'fusoku': [{'gyou_no','fusoku'}]（足りない行）,
         'shousai': juchu_shousai}
例外: HIKIATE_TAISHOU_GAI、HIKIATE_AKI_FUSOKU、HIKIATE_CHOUKA、SUURYOU_FUSEI、JUCHU_JOUTAI
```

### `juchu.hikiate_kaijo(db: Database, user: str, juchu_no: str, gyou_no: int | None = None, *, genpinhyo_no: str | None = None, suuryou=None) -> dict`

```text
引当を外す（状態＝解除、理由「手で解除」）。gyou_no 省略で全行、genpinhyo_no でそのロットだけ、suuryou でその数量だけ
（新しい引当から）。出荷準備中は外さない（倉庫で出荷準備を取り消すと引当に戻る）。
戻り値: {'kaijo': [{'gyou_no','genpinhyo_no','suuryou'}], 'shousai': juchu_shousai}
```

### `juchu.hikiate_kouho(db: Database, juchu_no: str, gyou_no: int) -> dict`

```text
行の引当の候補（倉庫の配分と同じ先入れ先出しの順＝使用期限の早い順〈期限なしは最後〉→ 製造日の古い順。
使用期限切れのロットは出さない）と提案の数量（引当待ちを候補の順に埋める）。

戻り値: {'juchu_no','gyou_no','itm_cd','sub1','hinmoku_mei','tani','hitsuyou'（引当待ち）,'aki_goukei'（候補の空きの合計）,
         'kouho': [{'genpinhyo_no','suuryou'（ロットの数量）,'aki'（引当できる数量）,'teian'（提案の数量。0もある）,
                    'touroku_nichiji','seizou_bi','shiyou_kigen_bi','hokan_basho_mei'}]}
```

### `juchu.juchu_henkou(db: Database, user: str, juchu_no: str, *, juchu_bi=None, kokyaku_chuumon_no=MISHITEI, bikou=MISHITEI) -> dict`

```text
受注の見出し（受注日・顧客注文番号・備考）を直す（省略＝MISHITEI の項目は変えない。None・空で消す）。
受注先・出荷拠点は変えられない（取り消して登録し直す）。単価は行ごと（meisai_henkou）。
戻り値: juchu_shousai
```

### `juchu.juchu_ichiran(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None, torihikisaki_cd: str | None = None, joutai_kbn: str | None = None, keikoku_nomi: bool = False, fusoku_nissuu: int = 3, limit: int | None = 200) -> list[dict]`

```text
受注の一覧（受注日の新しい順）。進み具合・金額・警告つき。

引数: joutai_kbn＝T_JUCHU.JOUTAI_KBN（OPEN 未完了／DONE 完了／CANCELLED 取消。省略は全部）、keikoku_nomi＝警告のある受注だけ、
      fusoku_nissuu＝「引当不足」を出す納期までの日数、
      limit＝返す件数（None は切らない）。keikoku_nomi=True のときは警告で絞ってから limit 件に切る
      （警告のある受注を新しい順に limit 件。SQL では切らない。DESIGN_NOTES 158）
戻り値: [{'juchu_no','juchusaki_kbn','saki_mei','torihikisaki_cd','aite_houjin_cd','kyoten_cd','juchu_bi','kokyaku_chuumon_no',
          'joutai_kbn','shinchoku'（JUCHU_SHINCHOKU のコード）,'nouki_bi'（未完了の行の最も早い納期。無ければ全行の最も早い納期）,
          'gyou_suu','hinmoku'（品目の要約）,'kingaku'（単価の無い行は数えない。全行に単価が無ければ None）,
          'tanka_nashi_suu'（金額から除いた単価の無い行の数。取消の行は数えない。DESIGN_NOTES 199）,'tsuuka_cd',
          'mi_hikiate_suu'（引当待ちの合計）,'keikoku': [GyoumuError.to_dict()（WARN。detail に gyou_no）]}]
```

### `juchu.juchu_shousai(db: Database, juchu_no: str, *, fusoku_nissuu: int = 3) -> dict`

```text
受注1件（見出し・行・引当・出荷）。

戻り値: {'juchu_no','houjin_cd','tsuuka_cd','juchusaki_kbn','torihikisaki_cd','saki_mei','gaibu_cd','aite_houjin_cd',
         'kyoten_cd','kyoten_mei','juchu_bi','kokyaku_chuumon_no','bikou','joutai_kbn','shinchoku',
         'kingaku','shukka_kingaku'（どちらも単価の無い行は数えない）,
         'tanka_nashi_suu'（金額から除いた単価の無い行の数。取消の行は数えない。DESIGN_NOTES 199）,'keikoku': [..],
         'meisai': [{'gyou_no','hinmoku_id','itm_cd','sub1','hinmoku_mei','tani','juchu_suuryou','nouki_bi','hanbai_tanka',
                     'joutai_kbn','kanryou_riyuu','hikiate_suu','junbi_suu','shukka_suu','zan_suu','mi_hikiate_suu',
                     'kingaku','shukka_kingaku','shinchoku','keikoku',
                     'hikiate': [{'genpinhyo_no','suuryou','joutai_kbn'（引当中・出荷準備中・出荷済）,'shukka_no','lot_suuryou',
                                  'hokan_basho_mei'}],
                     'kaijo': [{'genpinhyo_no','suuryou','joutai_kbn'（解除・自動解除）,'kaijo_nichiji','kaijo_riyuu'}],
                     'seizou_shiji': [この行から作った製造指示（seizou_shiji.juchu_meisai_betsu の形）]}],
         'shukka': [{'shukka_no','joutai_kbn','shukka_nichiji'}]}
```

### `juchu.juchu_touroku(db: Database, user: str, *, kyoten_cd: str, juchusaki_kbn: str, meisai: list[dict], torihikisaki_cd: str | None = None, aite_houjin_cd: str | None = None, juchu_bi=None, kokyaku_chuumon_no: str | None = None, bikou: str | None = None, hikiate: bool = False) -> dict`

```text
受注を登録する（引当は別の操作。hikiate=True なら登録と同時に全行を引き当てる）。

引数: kyoten_cd＝出荷拠点、juchusaki_kbn＝CUSTOMER（torihikisaki_cd＝顧客の取引先コード）／GROUP（aite_houjin_cd＝相手法人
      コード、または torihikisaki_cd＝グループ会社の取引先コード）、juchu_bi＝受注日（省略時は拠点の今日）、
      kokyaku_chuumon_no＝顧客注文番号（参照のみ）、
      meisai＝[{'hinmoku_id'（または 'itm_cd'・'sub1'）,'suuryou'（品目の基準単位）,'nouki_bi','tanka'（省略・空＝販売単価
                マスタの受注日に有効な値、それも無ければ未入力）,'tani'（省略可。基準単位でなければエラー）}]
記録: T_JUCHU（未完了。受注番号＝SO-拠点-YYMMDD-連番）、T_JUCHU_MEISAI（行番号 1〜、未完了）
戻り値: juchu_shousai と同じ形（hikiate=True なら 'hikiate_kekka'＝hikiate の戻り値も）
例外: JUCHU_MEISAI_NASHI、JUCHU_SAKI_FUMEI、JUCHU_HINMOKU_FUSEI、JUCHU_NOUKI_FUSEI、SUURYOU_FUSEI、TANKA_FUSEI、MASTER_NASHI
```

### `juchu.juchusaki_kouho(db: Database, kyoten_cd: str) -> list[dict]`

```text
受注先の候補（出荷拠点の法人の取引先のうち顧客とグループ会社）。

戻り値: [{'juchusaki_kbn','torihikisaki_id','torihikisaki_cd','torihikisaki_mei','aite_houjin_cd'|None,'gaibu_cd'}]
        （区分・コード順。torihikisaki_id は販売単価 hanbai_tanka の引数）
```

### `juchu.lot_hikiate(db: Database, genpinhyo_no: str) -> dict`

```text
ロットの引当（どの受注に引き当てられているか）。倉庫・在庫の画面と、保護のエラーの後の案内に使う。

戻り値: {'genpinhyo_no','suuryou','hikiate'（引当中の合計）,'junbi'（受注の出荷準備中）,'haibun'（準備中の出荷の合計）,
         'aki'（引当できる数量。良品在庫でなければ0）,
         'juchu': [{'juchu_no','gyou_no','saki_mei','nouki_bi','suuryou','joutai_kbn'}]（引当中・準備中。納期の順）}
```

### `juchu.meisai_henkou(db: Database, user: str, juchu_no: str, gyou_no: int, *, suuryou=None, nouki_bi=None, tanka=MISHITEI) -> dict`

```text
受注の行の数量・納期・単価を直す。

数量は（出荷済＋出荷準備中）を下回れない。（出荷済＋準備中＋引当中）を下回るときは、超える分の引当を新しいものから外す
（状態＝解除、理由「受注数の変更」）。数量が出荷済と同じになれば完了、完了の行を増やせば未完了に戻る。
tanka＝販売単価（None・空で未入力に戻す。省略で変えない）。打ち切り・取消の行は直せない。
戻り値: {'shousai': juchu_shousai, 'kaijo': [{'genpinhyo_no','suuryou'}]（外した引当）}
例外: JUCHU_JOUTAI、JUCHU_SUURYOU_KAGEN、SUURYOU_FUSEI、JUCHU_NOUKI_FUSEI、TANKA_FUSEI
```

### `juchu.meisai_torikeshi(db: Database, user: str, juchu_no: str, gyou_no: int | None = None, *, riyuu: str | None = None) -> dict`

```text
受注の行を取り消す（gyou_no 省略で未完了の全行＝受注の取消）。出荷済・出荷準備中の数量が無い行だけ。
引当中は外す（理由「受注の取消」）。全行が取消なら受注も取消。
戻り値: {'shousai': juchu_shousai, 'kaijo': [{'gyou_no','genpinhyo_no','suuryou'}]}
例外: JUCHU_TORIKESHI_FUKA（出荷か準備がある。打ち切りを使う）、JUCHU_JOUTAI
```

### `juchu.meisai_tsuika(db: Database, user: str, juchu_no: str, meisai: list[dict]) -> dict`

```text
受注に行を足す（行番号は続き。単価の初期値は juchu_touroku と同じ）。完了の受注は未完了に戻る。
戻り値: juchu_shousai。例外: JUCHU_JOUTAI（取消の受注）ほか juchu_touroku の明細の例外
```

### `juchu.saihikiate(db: Database, user: str, *, kyoten_cd: str | None = None, houjin_cd: str | None = None, juchu_nos: list[str] | None = None) -> dict`

```text
再引当：引当待ちのある未完了の行を、納期の早い順（同じ納期は受注日・受注番号・行番号の順）に候補の古い順で引き当てる。
自動では動かさない（画面の「再引当」から呼ぶ）。

戻り値: {'hikiate': [{'juchu_no','gyou_no','genpinhyo_no','suuryou'}],
         'fusoku': [{'juchu_no','gyou_no','nouki_bi','fusoku'}]（まだ足りない行。納期の早い順）}
```

### `juchu.shukka_junbi(db: Database, user: str, juchu_no: str, gyou_nos: list[int] | None = None) -> dict`

```text
出荷準備：受注（gyou_nos で行を選べる。省略は全行）の引当中のロットで、倉庫の配分と同じ準備中の出荷を作る。

記録: T_SHUKKA（準備・出荷日時なし。出荷先＝受注先：顧客なら取引先、グループ法人なら相手法人。相手伝票番号＝受注番号）、
      T_SHUKKA_MEISAI（ロットごと。数量＝そのロットの引当の合計）、T_JUCHU_HIKIATE（出荷準備中・出荷明細を指す）
この後のピッキング・確定・取消は倉庫（souko.picking・shukka_kakutei・haibun_torikeshi）。確定で出荷済、取消で引当中に戻る。
戻り値: souko.shukka_junbi_shousai と同じ形＋{'juchu_no'}
例外: HIKIATE_NASHI（引当中が無い）、HIKIATE_TAISHOU_GAI（引き当てたロットが使えない。再引当する）、JUCHU_JOUTAI
```

### `juchu.uchikiri(db: Database, user: str, juchu_no: str, gyou_no: int | None = None, *, riyuu: str | None = None) -> dict`

```text
残りを打ち切って行を完了にする（gyou_no 省略で未完了の全行）。出荷準備中の数量があるときは先に確定か取消をする。
引当中は外す（理由「打ち切り」）。状態＝打ち切り、完了理由＝riyuu。
戻り値: {'shousai': juchu_shousai, 'kaijo': [{'gyou_no','genpinhyo_no','suuryou'}]}
例外: JUCHU_JUNBI_CHUU、JUCHU_JOUTAI
```

## seizou_shiji.py

製造指示：登録・変更・取消・打切り、一覧・詳細（進み具合と警告）、現品票発行の候補、受注からの作成、完了の見直し。

- 製造指示（T_SEIZOU_SHIJI）＝何を（製品BOPの版と、現品票で発行する品目）・どこで（製造拠点＝発行拠点）・いつまでに（納期）・
  いくつ（指示数量。発行する品目の基準単位。完成品の数への換算はしない）作るか。優先度（急ぎ・通常・低）と、任意の受注明細・
  外部指示番号を持つ。生産計画・所要量計算・負荷計算・日程の自動計画は持たない。
- 現品票の発行（genpinhyo.hakkou の seizou_shiji_no）でロットが指示に紐づき（T_LOT.SEIZOU_SHIJI_ID）、工程の完了の産出・不良、
  分割、統合（入力がすべて同じ指示のとき）で受け継ぐ。次の製品への引継ぎ（koutei_jisseki.hikitsugi）では前の指示から外れ、
  引継ぎ先の製品BOP の指示を選べばそれに付け替わる（DESIGN_NOTES 186・188）。
- 指示に充てたロットは製造指示充当（T_SEIZOU_SHIJI_JUUTOU。区分＝発行・引継ぎ）に残す。着手分＝その数量の合計（ロットの紐づけが
  後で変わっても減らない）。着手分の合計は指示数量を超えられない（発行も引継ぎも）。
- 進み具合は毎回数える（表に持たない）：着手分（発行分＋引継ぎ分）、未着手＝指示数量−着手分、
  内訳＝今紐づいているロット（数量あり・論理削除でない）を仕掛中・輸送中・在庫に分けた数（DESIGN_NOTES 187・189）。
- 状態：未完了（OPEN）→ 完了（DONE。指示数量まで着手し、工程の残る仕掛＝仕掛中か輸送中で工程状態が待ち・着手中のロットも、
  処置待ちの不良＝数量のある不合格のロットも無く、良品が出来た）は joutai_minaoshi が自動で付け外しする（ロットの状態・数量・発行を
  変える処理がそれぞれ呼ぶ）。良品が出来ないまま流し終えた指示は未完了のまま「良品なし」にする。打切り（CLOSED）・取消（CANCELLED）は手で。
  一覧・詳細はいまのロットから完了かを数え直して返す（保存した状態に頼らない）。進み具合には良品の完成・処置待ちの不良・廃棄の数量も出す。
- 警告（未完了のもの。GyoumuError WARN の to_dict）：納期遅れ（製造拠点の今日が納期の後）、遅れ見込み（仕掛のロットの残りの
  標準LTを拠点カレンダーの稼働日で今日に足すと納期の後）、着手遅れ（未着手が残っていて、着手期限＝納期−製品BOPの標準LTの合計
  〈稼働日〉を過ぎた。コードは SEIZOU_HAKKOU_OKURE のまま）、良品なし（SEIZOU_RYOUHIN_NASHI）。
判断は docs/DESIGN_NOTES.md 161〜168・186〜189・218。

### `seizou_shiji.bop_kouho(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
登録の画面で選べる製品BOP（承認済）と、発行できる品目・既定の製造拠点。
戻り値: [{'seihin_bop_id','itm_cd','sub1','hinmoku_mei','han','kitei_kyoten_cd',
          'hinmoku': [{'hinmoku_id','itm_cd','sub1','hinmoku_mei','kijun_tani'}]}]
```

### `seizou_shiji.hakkou_kouho(db: Database, kyoten_cd: str) -> list[dict]`

```text
現品票発行の画面で選べる製造指示：この拠点の未完了で未着手が残るもの（優先度→納期→番号の順）。
戻り値: ichiran の行と同じ形
```

### `seizou_shiji.han_tsukekae_kouho(db: Database, seizou_shiji_no: str) -> list[dict]`

```text
製造指示の製品BOP の版を付け替えられる先（henkou の seihin_bop_id。DESIGN_NOTES 219）：同じ製品の承認済の版のうち、
今の版でなく、発行する品目が最初のステップの品目割当にあるもの（割当が無ければ不問）。指示が未完了で未着手（着手分 0）の
ときだけ。戻り値: [{'seihin_bop_id','han','tekiyou_kaishi_bi'}]（版の新しい順。付け替えられなければ空）
```

### `seizou_shiji.henkou(db: Database, user: str, seizou_shiji_no: str, *, suuryou=None, nouki_bi=None, yuusendo: str | None = None, bikou=MISHITEI, seihin_bop_id: int | None = None) -> dict`

```text
指示数量・納期・優先度・備考・製品BOP の版を変える（未完了・完了のとき。None は変えない。備考は None で空にする）。
数量は着手分（発行・引継ぎ）より少なくできない。数量を変えたら完了を見直す。
製品BOP の版（seihin_bop_id）は未着手（着手分 0）の未完了の指示だけ、同じ製品の別の承認済の版へ付け替えられる。発行する品目が
新しい版の最初のステップの品目割当に無ければ止める（DESIGN_NOTES 219。候補は han_tsukekae_kouho）。
戻り値: shousai と同じ形。例外: SEIZOU_SHIJI_JOUTAI, SEIZOU_SUURYOU_KAGEN, SUURYOU_FUSEI, SEIZOU_HIZUKE_FUSEI,
      SEIZOU_HAN_HENKOU_FUKA（着手済み）, SEIZOU_HAN_FUSEI（別の製品）, BOP_MI_SHOUNIN, BOP_HINMOKU_CHIGAI
```

### `seizou_shiji.hikitsugi_dekiru_lots(db: Database, r: dict) -> list[dict]`

```text
製造指示（_BASE_SQL の行＋進み具合）に引継ぎで充てられる在庫のロット：製造拠点にある、指示の品目・単位の在庫で、
前の製品BOP の工程がすべて終わり（次の製品が未定）、次の製品の候補に指示の製品BOP があるもの（DESIGN_NOTES 188）。
戻り値: [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','horyuu_flg','hinshitsu_joutai_kbn',
          'tariru'（数量 ≤ 未着手）,'erabenai'（不合格・保留中）}]（足りるものを先に、現品票番号順）
```

### `seizou_shiji.ichiran(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None, joutai_kbn: str | None = OPEN, keikoku_nomi: bool = False, limit: int | None = 200) -> list[dict]`

```text
製造指示の一覧（優先度 急ぎ→通常→低、納期の早い順、番号順）。進み具合・警告つき。

引数: joutai_kbn＝OPEN 未完了（既定）／DONE 完了／CLOSED 打切り／CANCELLED 取消／None 全部。未完了・完了はロットから
      数え直した状態で絞る。keikoku_nomi＝警告のあるものだけ。limit＝返す件数（None は切らない）。絞ってから切る（DESIGN_NOTES 158）
戻り値: [{'seizou_shiji_no','houjin_cd','kyoten_cd','kyoten_mei','seihin_bop_id','bop_itm_cd','bop_sub1','bop_hinmoku_mei','bop_han',
          'hinmoku_id','itm_cd','sub1','hinmoku_mei','shiji_suuryou','tani','nouki_bi','yuusendo_kbn',
          'joutai_kbn'（数え直した状態）,'hozon_joutai_kbn'（表の状態）,'shinchoku'（SEIZOU_SHINCHOKU のコード）,
          'chakushu_suu'（着手分＝発行分＋引継ぎ分）,'hakkou_suu'（発行分）,'hikitsugi_suu'（引継ぎ分）,
          'mi_chakushu_suu'（未着手。未完了のときだけ）,'mikanryou_lot_suu'（工程の残る仕掛のロット数）,
          'uchiwake': {'SHIKAKARI'|'YUSOU'|'ZAIKO': {'lot_suu','suuryou': [{'suuryou','tani'}]}},
          'kansei'（良品の完成。工程をすべて終えた良品と次の製品へ引き継いだ分。出荷・消費の後も減らない）: [{'suuryou','tani'}],
          'furyou'（処置待ちの不良＝不合格のロット）: {'lot_suu','suuryou': [{'suuryou','tani'}]},
          'haiki'（廃棄した数量）: [{'suuryou','tani'}],
          'kabusoku'（完成 − 指示数量。完成の単位が指示の単位だけのとき。ほかは None）,
          'juchu_no','gyou_no','gaibu_shiji_no','kanryou_riyuu','bikou','kyou'（製造拠点の今日）,'chakushu_kigen','mikomi_bi',
          'keikoku': [GyoumuError.to_dict()（WARN。detail に seizou_shiji_no）]}]
```

### `seizou_shiji.juchu_kara(db: Database, juchu_no: str, gyou_no: int) -> dict`

```text
受注明細から製造指示を作るときの初期値（画面が使う。決めるのは人）。

戻り値: {'juchu_no','gyou_no','houjin_cd','kyoten_cd'（受注の出荷拠点）,'hinmoku_id','itm_cd','sub1','hinmoku_mei','tani',
         'nouki_bi','fusoku'（引当待ち − この行から作った未完了の指示の未着手・工程の残る仕掛のロット数量〈不合格のロットは
                               除く〉。0以上。良品なしの指示・処置待ちの不良は見込まない。DESIGN_NOTES 218）,
         'bop': [{'seihin_bop_id','itm_cd','sub1','han'}]（受注の品目を作る承認済の製品BOP）,
         'shiji': [この行から作った製造指示（juchu_meisai_betsu の形）]}
例外: MASTER_NASHI, SEIZOU_JUCHU_FUSEI
```

### `seizou_shiji.juchu_meisai_betsu(db: Database, meisai_ids) -> dict[int, list[dict]]`

```text
受注明細ごとの、その行から作った製造指示（取消を含む。番号順）。
戻り値: {受注明細ID: [{'seizou_shiji_no','joutai_kbn','shinchoku','shiji_suuryou','tani','chakushu_suu','mi_chakushu_suu',
                       'mikanryou_suu'（工程の残る仕掛のロットの数量。指示と同じ単位の分。不合格のロットは除く）,
                       'kansei','furyou','haiki','kabusoku'（ichiran と同じ）,'nouki_bi'}]}
```

### `seizou_shiji.juutou_ikou(db: Database) -> None`

```text
製造指示充当の表が無かった版の DB を移す（migrate.UPGRADES。DESIGN_NOTES 187）。
①今の紐づけから発行の充当を作る（仕掛開始の発行履歴と、その発行の受払の数量。前の版の「発行済」と同じ数え方）。
②前の版で引継ぎにより指示を受け継いだロット（ロットの製品BOP が指示の製品BOP と違う）は指示から外し、前の指示に残す。
③未完了・完了の指示の完了を見直す。
```

### `seizou_shiji.mi_chakushu_kensuu(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None) -> int`

```text
未着手（発行・引継ぎのどちらもしていない分）が残る未完了の製造指示の件数（ホームの業務の流れの件数）。
```

### `seizou_shiji.shousai(db: Database, seizou_shiji_no: str) -> dict`

```text
製造指示1件（ichiran の1行と同じ項目＋紐づいたロット・充てたロットと工程別の仕掛、引き継げる在庫）。

戻り値: ichiran の行 ＋ {'lots': [{'genpinhyo_no','itm_cd','sub1','hinmoku_mei','suuryou','tani','butsuri_joutai_kbn',
          'hinshitsu_joutai_kbn','koutei_joutai_kbn','horyuu_flg','shozai_kyoten_cd','step_no','koutei_mei',
          'juutou_kbn'（この指示に充てた区分 HAKKOU 発行／HIKITSUGI 引継ぎ。受け継いだだけのロットは None）,
          'genzai'（いまこの指示に紐づいている。False＝次の製品へ引き継いで外れた）,
          'hakkou'（juutou_kbn が発行）,'mikanryou'（工程の残る仕掛）}]（今紐づくロットを先に、数量のあるロットを先に、現品票番号順）,
         'koutei_betsu': [{'koutei_cd','koutei_mei','step_no','lot_suu','suuryou': [{'suuryou','tani'}]}]（工程の残る仕掛の、いまの工程ごと）,
         'hikitsugi_lots': hikitsugi_dekiru_lots の戻り値（未完了で未着手が残るときだけ。ほかは []）}
```

### `seizou_shiji.torikeshi(db: Database, user: str, seizou_shiji_no: str, *, riyuu: str | None = None) -> dict`

```text
取消（ロットを1つも充てていない〈発行・引継ぎ〉・紐づいたロットも無い未完了の指示だけ）。戻り値: shousai と同じ形。
例外: SEIZOU_SHIJI_JOUTAI, SEIZOU_TORIKESHI_FUKA
```

### `seizou_shiji.touroku(db: Database, user: str, *, seihin_bop_id: int, hinmoku_id: int, suuryou, nouki_bi, kyoten_cd: str | None = None, yuusendo: str = NORMAL, juchu_no: str | None = None, gyou_no: int | None = None, gaibu_shiji_no: str | None = None, bikou: str | None = None) -> dict`

```text
製造指示を登録する（未完了）。

引数:
    seihin_bop_id … 製品BOP（版）。承認済であること
    hinmoku_id    … 現品票で発行する品目（genpinhyo.hakkou と同じく、最初のステップの品目割当にあること。割当が無ければ不問）
    suuryou       … 指示数量（品目の基準単位。完成品の数への換算はしない）
    nouki_bi      … 納期（YYYY-MM-DD）
    kyoten_cd     … 製造拠点（現品票を発行する拠点）。省略時は最初のステップの実施拠点。製品BOPの法人の拠点であること
    yuusendo      … 優先度 HIGH 急ぎ／NORMAL 通常／LOW 低
    juchu_no・gyou_no … 受注明細から作ったとき（同じ法人の未完了の行）。品目・数量・納期は受注に合わせなくてよい
    gaibu_shiji_no・bikou … 任意
記録: T_SEIZOU_SHIJI（番号 MO-<拠点>-<YYMMDD>-<連番>、状態＝未完了）
戻り値: shousai と同じ形
例外: BOP_MI_SHOUNIN, BOP_HINMOKU_CHIGAI, MASTER_NASHI, SUURYOU_FUSEI, SEIZOU_HIZUKE_FUSEI, SEIZOU_KYOTEN_FUSEI,
      SEIZOU_JUCHU_FUSEI
```

### `seizou_shiji.uchikiri(db: Database, user: str, seizou_shiji_no: str, *, riyuu: str) -> dict`

```text
打切り（未完了の指示の残りを止める。理由は必須）。紐づいたロットはそのまま（仕掛は作り続けられる）。
戻り値: shousai と同じ形。例外: SEIZOU_SHIJI_JOUTAI, SEIZOU_RIYUU_NASHI
```

## souchi.py

設備：装置の稼働状態の変更と履歴（T_SOUCHI_JOUTAI_RIREKI）、装置の一覧・1台の履歴・期間の集計（DESIGN_NOTES 178〜）。

- 状態（稼働・停止・保全中・廃止）は装置状態履歴に追記で残す。状態を変えると今の行（終了日時が空）を閉じて新しい行を足し、
  M_SOUCHI.KADOU_JOUTAI_KBN（今の状態。着手・再開の検証に使う）を同じ値にする。書き換えるのはこのモジュールの `kirikae` だけ。
- 変える経路：設備の画面（joutai_henkou）、工程実績の中断（理由＝装置異常で、使っている装置を「故障」で止める）と再開（その中断で
  止めた停止のままなら稼働に戻す）。マスタ保守・取込は登録のときの最初の状態だけを決める（hajime）。
- 停止・保全中にすると、その装置を使って作業中（着手）の工程実績を中断にする（保留と同じ作り。理由は codes.TEISHI_TO_CHUUDAN）。
- 集計の時間は暦時間（直・シフト・稼働日のモデルは無い）。秒で足して、分は切り捨ての整数で返す。
判断は docs/DESIGN_NOTES.md 178〜。

### `souchi.joutai_henkou(db: Database, user: str, kyoten_cd: str, souchi_cd: str, joutai_kbn: str, riyuu_kbn: str | None = None, bikou: str | None = None) -> dict`

```text
装置の稼働状態を変える（設備の画面）。今の行を閉じて新しい行を足す。

引数: joutai_kbn＝RUN/STOP/MAINT/RETIRED、riyuu_kbn＝停止理由（停止・保全中のとき必須。codes.TEISHI_RIYUU_KBN）、bikou＝任意
停止・保全中・廃止にすると、その装置を使って作業中（着手）の工程実績を中断にする（中断理由は停止理由から
codes.TEISHI_TO_CHUUDAN、廃止は「その他」。再開は装置を稼働に戻してから）。中断中の工程実績はそのまま。
戻り値: {'souchi': souchi_ichiran の1行, 'chuudan': [中断にした工程実績番号]}
例外: SOUCHI_NASHI、SOUCHI_JOUTAI_FUSEI、SOUCHI_RIYUU_HITSUYOU、SOUCHI_JOUTAI_ONAJI（今と同じ状態）
```

### `souchi.shuukei(db: Database, *, kaishi, shuuryou=None, houjin_cd: str | None = None, kyoten_cd: str | None = None, souchi_cd: str | None = None) -> dict`

```text
期間（kaishi 以上 shuuryou 未満。shuuryou 省略・未来は今まで）の装置ごとの集計。時間は暦時間で、分は切り捨ての整数。

  teishi_fun・hozen_fun＝期間に重なる停止・保全中の時間／teishi_kaisuu・hozen_kaisuu＝期間に始まった停止・保全中の行の数／
  heikin_fukkyuu_fun＝期間に始まって稼働などに戻った停止の、1回あたりの長さの平均（期間の外にはみ出た分も含む。無ければ None）／
  riyuu＝停止・保全中の理由別 [{'joutai_kbn','teishi_riyuu_kbn'（最初の行・移行の行は None）,'fun','kaisuu'}]（時間の長い順）／
  jissagyou_fun＝その装置を使った工程実績（取消を除く）の作業区間の合計（期間で切る。作業中の区間は今まで）／
  kiroku_fun＝記録のある暦時間（期間のうち、装置の最初の履歴より後で、廃止の間を除く）／
  koyomi_hiteishi_ritsu＝暦時間で止まっていなかった割合（%）＝ 1 −（停止＋保全中）÷ 記録のある暦時間。直・シフトを持たないので
  稼働率（OEE など）ではない（DESIGN_NOTES 181）。記録のある時間が無ければ None。
戻り値: {'kaishi','shuuryou'（ISO。今で切ったもの）,'kikan_fun',
         'souchi': [souchi_ichiran の列のうち souchi_cd・souchi_mei・kyoten_cd・sagyouku_cd・kadou_joutai_kbn ＋ 上の項目]}
例外: SOUCHI_KIKAN_FUSEI（開始が終了以後・開始が無い）
```

### `souchi.souchi_ichiran(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None, souchi_cd: str | None = None) -> list[dict]`

```text
装置の一覧（拠点・装置コードの順）。今の状態と、その状態になってからの経過、今の理由、使用中の工程実績。

引数: houjin_cd・kyoten_cd で絞る（souchi_cd は kyoten_cd と一緒に1台）
戻り値: [{'souchi_id','souchi_cd','souchi_mei','kyoten_cd','kyoten_mei','timezone','sagyouku_cd','sagyouku_mei','souchi_katashiki_cd',
          'souchi_katashiki_mei','kadou_joutai_kbn','kaishi_nichiji'（今の状態になった日時。履歴が無ければ None）,
          'keika_fun'（int）,'teishi_riyuu_kbn','bikou','teishi_koutei_jisseki_no'（中断で止めた工程実績）,
          'shiyou_chuu': [{'koutei_jisseki_no','genpinhyo_no','joutai_kbn'（STARTED/PAUSED）}]}]
```

### `souchi.souchi_rireki(db: Database, kyoten_cd: str, souchi_cd: str, limit: int = 100) -> dict`

```text
装置1台の状態の履歴（新しい順）。

戻り値: {'souchi': souchi_ichiran の1行,
         'rireki': [{'kadou_joutai_kbn','kaishi_nichiji','shuuryou_nichiji'（今の行は None）,'jikan_fun'（今の行は今まで。int）,
                     'teishi_riyuu_kbn','bikou','koutei_jisseki_no','genpinhyo_no'（工程実績の中断・再開のとき）,'tourokusha'}]}
例外: SOUCHI_NASHI
```

## kanban.py

かんばん（後補充）：設定の登録・変更・廃止、一覧・詳細（仕掛・在庫・補充待ちの枚数）、現品票発行の確かめ、在庫切れ。

- 生産指示かんばん（仕掛けかんばん）だけを扱う。現品票1枚＝かんばん1枚とみなす。工程間・拠点間の引取りかんばん、仕入先かんばんは
  範囲外。納期は持たない（DESIGN_NOTES 190）。
- 設定（M_KANBAN）＝拠点（作って置く拠点）×対象品目（作って置く品目＝製品BOP の対象品目）ごとの枚数・収容数（在庫1枚あたりの
  数量。対象品目の基準単位）・発行数量（1枚で現品票を発行する数量。発行する品目の基準単位）・発行する品目（最初のステップの
  品目が複数のとき）。製品BOP の版は持たず、発行の時点で対象品目の承認済の版を使う（有効な版＝承認済の版。承認したその場で
  切り替わり、適用開始日では選ばない。手での発行と同じ。DESIGN_NOTES 221）。廃止は論理削除（DESIGN_NOTES 191）。
- 数え方（表に持たず毎回ロットから。DESIGN_NOTES 192）：
  仕掛の枚数＝その拠点にある、対象品目の製品BOP（どの版でも）で工程の残るロット（仕掛中・輸送中、工程状態が待ち・着手中、
  数量 > 0、不合格でない）のロット数。かんばんで発行したかは問わない。
  在庫の枚数＝その拠点にある対象品目の在庫ロット（物理状態＝在庫、不合格でない、使用期限が切れていない、基準単位）の数量の
  合計 ÷ 収容数の切り上げ。期限切れは拠点の今日で判定する（使えない在庫なので補充の対象。DESIGN_NOTES 192）。
  補充待ち＝max(0, 枚数 −（仕掛＋在庫）)。在庫切れ＝在庫の枚数が 0。
- 発行（genpinhyo.hakkou の kanban_id）は、製品BOP・品目・拠点・数量が設定どおりで、同じトランザクションで数え直した
  補充待ちが 1 以上のときだけ通す（DESIGN_NOTES 193）。
判断は docs/DESIGN_NOTES.md 190〜。

### `kanban.haishi(db: Database, user: str, kanban_id: int) -> dict`

```text
設定を廃止する（論理削除）。回っているロットはそのまま。戻り値: {'kanban_id','itm_cd','sub1','kyoten_cd'}
例外: MASTER_NASHI
```

### `kanban.henkou(db: Database, user: str, kanban_id: int, *, maisuu=None, shuuyou_suu=None, hakkou_suuryou=None, hakkou_hinmoku_id=MISHITEI, bikou=MISHITEI) -> dict`

```text
枚数・収容数・発行数量・発行する品目・備考を変える（None は変えない。発行する品目・備考は None で空にする）。
枚数を減らして仕掛・在庫より少なくしてもよい（補充待ちが 0 になり、在庫が減るまで発行しない）。
戻り値: shousai と同じ形。例外: MASTER_NASHI, KANBAN_MAISUU_FUSEI, SUURYOU_FUSEI, KANBAN_HAKKOU_HINMOKU, KANBAN_BOP_NASHI
```

### `kanban.hinmoku_kouho(db: Database, hinmoku_id: int, kyoten_cd: str) -> dict`

```text
設定の画面で、対象品目を選んだときの発行に使う製品BOP（承認済の版）と発行する品目の候補。
戻り値: {'bop': {'seihin_bop_id','han','tekiyou_kaishi_bi'}|None, 'hinmoku_kouho': [...], 'hakkou_dekinai'}
```

### `kanban.hojuu_machi_maisuu(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None) -> int`

```text
補充待ちの枚数の合計（ホームの業務の流れの件数）。
```

### `kanban.ichiran(db: Database, *, houjin_cd: str | None = None, kyoten_cd: str | None = None) -> list[dict]`

```text
かんばんの一覧（有効な設定）。並びは 在庫切れ → 補充待ちの割合の大きい順 → 品目。

戻り値: [{'kanban_id','houjin_cd','kyoten_cd','kyoten_mei','hinmoku_id','itm_cd','sub1','hinmoku_mei','hinmoku_kbn',
          'tani'（対象品目の基準単位）,'maisuu','shuuyou_suu','hakkou_suuryou','hakkou_hinmoku_id'（設定の値。省略は None）,'bikou',
          'shikakari_maisuu','zaiko_maisuu','zaiko_suuryou','hojuu_machi'（補充待ちの枚数）,'zaiko_kire': bool,
          'bop': {'seihin_bop_id','han','tekiyou_kaishi_bi'}|None（発行に使う版）,
          'hakkou_hinmoku': {'hinmoku_id','itm_cd','sub1','hinmoku_mei','tani'}|None,'hakkou_tani',
          'hinmoku_kouho': [最初のステップの品目],'hakkou_dekinai': GyoumuError.to_dict()|None（発行できない理由）}]
```

### `kanban.shousai(db: Database, kanban_id: int) -> dict`

```text
かんばん1件（ichiran の1行＋回っているロット）。

戻り値: ichiran の行 ＋ {'lots': [{'genpinhyo_no','kubun'（SHIKAKARI 仕掛／ZAIKO 在庫）,'itm_cd','sub1','hinmoku_mei',
          'suuryou','tani','butsuri_joutai_kbn','koutei_joutai_kbn','horyuu_flg','step_no','koutei_mei','seizou_shiji_no','han'}]
          （仕掛を工程の順に、在庫を現品票番号順に）}
```

### `kanban.taishou_kouho(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
設定の画面で選べる対象品目：承認済の製品BOP の対象品目（法人の品目）。
戻り値: [{'hinmoku_id','houjin_cd','itm_cd','sub1','hinmoku_mei','kijun_tani','hinmoku_kbn'}]（品目コード順）
```

### `kanban.touroku(db: Database, user: str, *, kyoten_cd: str, hinmoku_id: int, maisuu, shuuyou_suu, hakkou_suuryou=None, hakkou_hinmoku_id: int | None = None, bikou: str | None = None) -> dict`

```text
かんばんの設定を登録する。

引数: kyoten_cd＝作って置く拠点（品目の法人の拠点。外注先は不可）、hinmoku_id＝対象品目（承認済の製品BOP がある品目）、
      maisuu＝枚数（1以上の整数）、shuuyou_suu＝収容数（対象品目の基準単位。正の数）、
      hakkou_suuryou＝発行数量（発行する品目の基準単位。正の数。省略は、発行する品目が対象品目と同じなら収容数）、
      hakkou_hinmoku_id＝発行する品目（製品BOP の最初のステップの品目。1つなら省略可）、bikou＝備考
記録: M_KANBAN
戻り値: shousai と同じ形
例外: MASTER_NASHI, KANBAN_KYOTEN_FUSEI, KANBAN_JUUFUKU, KANBAN_BOP_NASHI, KANBAN_HAKKOU_HINMOKU, KANBAN_MAISUU_FUSEI,
      KANBAN_HAKKOU_SUURYOU_NASHI, SUURYOU_FUSEI
```

## genka.py

原価：仕入単価・賃率（指定日に有効な値の引き当て）、受入単価の初期値と後からの訂正、締めの判定。

- 仕入単価（M_SHIIRE_TANKA）＝取引先×品目×単位×有効開始日 → 単位あたりの単価。賃率（M_CHINRITSU）＝拠点×作業区×有効開始日
  → 1時間あたりの金額。どちらも法人の機能通貨。指定日（拠点の暦日）以前で有効開始日が最も新しい行を使う。
- マスタの一覧・登録・変更・論理削除はマスタ保守（services/hoshu.py の表「原価」）で行う。
- 受入単価（T_UKEIRE.UKEIRE_TANKA）は受入のとき（idou.ukeire）に入れる。省略時は仕入単価マスタの値、それも無ければ NULL。
- 締めた月（T_GETSUJI_SHIME）に入った受入の単価は直せない。締めの表が空なら常に直せる。
- 仕入単価・賃率のマスタは、有効開始日がその法人の最後に締めた月の末日以前になる登録・変更・削除を止める
  （tanka_master_kakunin。マスタ保守の保存・削除・一括取込が呼ぶ）。
判断は docs/DESIGN_NOTES.md 97〜101・148。

### `genka.chinritsu(db: Database, *, sagyouku_id: int, kyoten_id: int | None = None, hizuke: date | datetime | str | None = None, tz: str | None = None) -> dict | None`

```text
指定日に有効な賃率（拠点×作業区。1時間あたり）。kyoten_id 省略時は作業区の拠点。

戻り値: {'chinritsu': Decimal（1時間あたり）,'tekiyou_kaishi_bi','chinritsu_id'} か None（無い）
```

### `genka.saigo_shime(db: Database, houjin_id: int) -> dict | None`

```text
法人の最後に締めた月。{'nengetsu','matsubi'（その月の末日 'YYYY-MM-DD'。拠点の暦）,'tsugi_shonichi'（次の月の1日）} か None。
```

### `genka.shiire_tanka(db: Database, *, torihikisaki_id: int, hinmoku_id: int, tani: str, hizuke: date | datetime | str | None = None, tz: str | None = None) -> dict | None`

```text
指定日に有効な仕入単価（取引先×品目×単位）。

同じ単位の行を優先する。無ければ品目単位換算（M_HINMOKU_TANI_KANSAN。基準単位は係数1）で直せる別の単位の行から
換算する（単価 × 求める単位の係数 ÷ 行の単位の係数）。どちらも有効開始日 ≤ 指定日で最も新しい行。
引数: hizuke＝日付（'YYYY-MM-DD'・date）か日時（tz のタイムゾーンの暦日にする）。省略時は今日
戻り値: {'tanka': Decimal（求める単位あたり）,'tani','moto_tani'（行の単位）,'kansan': bool,'tekiyou_kaishi_bi',
         'shiire_tanka_id'} か None（無い）
```

### `genka.shime_zumi(db: Database, houjin_id: int, hassei_nengetsu: str, touroku_nichiji: datetime | str) -> dict | None`

```text
その取引がもう月次締めに入ったか。入っていればその締め（{'shime_nengetsu','shime_nichiji'}）、まだなら None。

取引は属する月（hassei_nengetsu。拠点の暦月）の締めに入る。ただしその月の締め日時より後に登録された取引は、
次の締めていない月に入る（DESIGN_NOTES 100）。古い月から順に締めるので、「属する月以降の締めで、締め日時が登録日時
以後のもの」があれば、そのどれか（最も古いもの）に入っている。締めの表が空なら常に None。
```

### `genka.shokichi_by_id(db: Database, *, torihikisaki_id: int | None, hinmoku_id: int, tani: str, hizuke: date | datetime | str | None = None, tz: str | None = None) -> Decimal | None`

```text
受入単価の初期値（仕入単価マスタ。取引先が無い・単価が無いときは None）。idou.ukeire が使う。
```

### `genka.tanka_master_kakunin(db: Database, table: str, mae: dict | None, ato: dict | None) -> None`

```text
仕入単価（M_SHIIRE_TANKA）・賃率（M_CHINRITSU）の登録・変更・論理削除の前に呼ぶ。変更前の行（mae。登録は None）か
変更後の行（ato。削除は None）の有効開始日が、その行の法人の最後に締めた月の末日以前なら止める。締めた月の単価・賃率が
変わると、締めた月の明細（kingaku_meisai。保存した単価と今のマスタで作り直す）が保存値と合わなくなるため。
ほかの表は何もしない。
例外: TANKA_MASTER_SHIME_ZUMI（ERROR。有効開始日を次の月の1日以後にした行を足すよう案内する）
```

### `genka.ukeire_joho(db: Database, ukeire_no: str) -> dict`

```text
受入1件の単価の訂正に要る内容（受払表の警告「単価なし」から訂正のダイアログを開くとき）。

戻り値: {'ukeire_no','ukeiremoto_kbn','ukeire_nichiji','houjin_cd','kyoten_cd','torihikisaki_mei','genpinhyo_no',
         'itm_cd','sub1','hinmoku_mei','suuryou','tani','ukeire_tanka': Decimal|None,'tsuuka_cd'（受入法人の機能通貨）,
         'shime_nengetsu'（入っている月次締めの月。まだなら None）}
例外: MASTER_NASHI（受入が無い）
```

### `genka.ukeire_tanka_shokichi(db: Database, *, kyoten_cd: str, hinmoku_id: int, torihikisaki_cd: str | None = None, shukka_meisai_id: int | None = None, hizuke: date | datetime | str | None = None) -> dict`

```text
受入画面の単価の初期値（受入法人の仕入単価マスタ。受入の単位＝品目の基準単位）。

引数: 取引先は torihikisaki_cd（仕入先）か shukka_meisai_id（法人間＝相手法人の取引先、有償支給＝出荷先の取引先）。
      hizuke 省略時は拠点の今日
戻り値: {'tanka': Decimal|None,'tani','tsuuka_cd'（法人の機能通貨）,'torihikisaki_id'}
```

### `genka.ukeire_tanka_shuusei(db: Database, user: str, ukeire_no: str, tanka) -> dict`

```text
受入の単価を入れ直す（締めていない月の受入だけ）。tanka＝単価（受入の単位あたり・機能通貨。空・None で未入力に戻す）。

戻り値: {'ukeire_no','ukeire_tanka': Decimal|None,'mae_tanka': 直す前の値}
例外: MASTER_NASHI（受入が無い）、TANKA_FUSEI、TANKA_SHIME_ZUMI（締めた月に入っている）、
      UKEIRE_JOUTAI（取り消した受入）
```

## genka_keisan.py

原価計算（総平均）と月次締め：受払表の金額（締めた月は保存値、締めていない月は試算）、締めの状態、締めの実行。

- 平均単価は 法人×拠点×品目×単位×工程（受払表の行のキー）×月（拠点のタイムゾーンの暦月）。
  単価＝（期首金額＋受の金額）÷（期首数量＋受の数量）。受＝受入・産出・前工程から・移動入・加工費（数量0）。
  払（投入・出荷・廃棄・次工程へ・移動出）・棚卸調整・取消の打ち消しはその単価で評価する（単価の計算には入れない）。
- 受の金額：受入＝受入単価×数量、産出＝そのロット変換の投入の金額＋加工費を産出数量（基準単位）の比で配る、
  前工程から＝払い出した行の金額、移動入＝移動出の金額（元拠点の単価）、加工費＝工数（分）÷60×賃率。
- 前工程の単価が後工程の受の金額になり、リワークで循環しうるので、月ごとに単価を反復して収束させる。
- 金額は受払の1行ごとに通貨の桁（genka.tsuuka_keta）で丸め、期末＝期首＋受−払±調整。期末の数量が0になる行の端数は
  その月の払の1つに含めて期末金額を0にし、受けた先の行の受も同じ金額にする（払の無い行は期末に残る。DESIGN_NOTES 230）。
- 取引の月は genka.shime_zumi と同じ規則（締め日時より後に登録された取引は次の締めていない月）。
- 締めは古い月から順。締めた月の金額は T_GETSUJI_SHIME_MEISAI から読み、後の取引で変わらない。
- 締めのときにロットの状態（T_GETSUJI_SHIME_LOT）も保存し、締めより後の月はそれと締めの明細を起点に、起点より後の
  受払・遷移・移動だけを読んで計算する（結果は全期間から計算したものと同じ）。
判断は docs/DESIGN_NOTES.md 108〜117・143〜147・230。

### `genka_keisan.getsuji_shime(db: Database, user: str, houjin_cd: str, nengetsu: str) -> dict`

```text
月次締め（法人の全拠点をまとめて1か月）。総平均を計算して T_GETSUJI_SHIME と明細（行×区分の数量・金額・平均単価）、
月の終わり（起点の日時）のロットの状態（T_GETSUJI_SHIME_LOT。次の月からの計算の起点）を保存する。締め戻しは無い。
権限（原価 GENKA）は画面で確かめる。

明細の区分（RETSU_CD）は受払表の列（ukeharai.RETSU）：期首（KISHU）・期末（KIMATSU）は行ごとに必ず、ほかの列は
数量か金額が0でないものだけ。数量・金額は受払表の列の値（払も正の数）。平均単価は同じ行に同じ値（決まらなければ空）。
締め日時より前に登録された、その月までの取引（前の締めに入ったものを除く）が入る（DESIGN_NOTES 114）。
戻り値: {'houjin_cd','nengetsu','getsuji_shime_id','shime_nichiji'（ISO）,'tsuuka_cd','gyou_suu'（行の数）,
         'meisai_suu'（明細の行の数）,'lot_suu'（月次締めロットの行の数）,'kimatsu_kingaku'（期末金額の合計）,
         'keikoku'（止めない警告。平均単価が決まらない行）}
例外: NENGETSU_FUSEI、MASTER_NASHI、SHIME_ZUMI（締めてある）、SHIME_JUNBAN（前の月が締まっていない／最初の締めより前の
      月に取引がある）、SHIME_TOUGETSU（拠点の今日を含む月かその後）、SHIME_KAKE（単価・賃率の欠け、収束しない）
```

### `genka_keisan.kingaku_hyou(db: Database, *, houjin_cd: str, nengetsu: str, kyoten_cd: str | None = None, itm_cd: str | None = None) -> dict`

```text
月の受払表の金額（総平均）。締めた月は月次締めの保存値、締めていない月はその場の試算（shisan=True）と警告。

行は受払表（ukeharai.ukeharai_hyou）と同じキー。数量も「取引の月」（締め日時より後に登録された取引を次の締めて
いない月に入れたもの）で数えるので、日で数える受払表と違うことがある（DESIGN_NOTES 114）。
引数: nengetsu＝'YYYY-MM'（拠点のタイムゾーンでの暦月）。kyoten_cd・itm_cd で絞る
戻り値: {'houjin_cd','nengetsu','kaishi','shuuryou','tsuuka_cd'（締めた月は締めたときの通貨）,'keta'（金額の小数の桁）,
         'shisan': bool（締めていない月）,'shime_nichiji'（ISO・締めていなければ None）,'shimesha',
         'retsu': ukeharai.retsu_teigi(),'kingaku_retsu': ukeharai.retsu_teigi(kingaku=True),
         'rows': [{ukeharai_hyou の行の項目 ＋ 'kingaku': {列キー: Decimal}（払は正の数）,'kishu_kingaku','kimatsu_kingaku',
                   'yusouchuu_kingaku','heikin_tanka': Decimal|None（その月の総平均。決まらなければ None）,
                   'tsuuka_cd','shisan','keikoku': [警告]}],
         'keikoku': [{'code','level'='WARN','message','nengetsu','key'（行のキー or None）, 'ukeire_no' や
                      'koutei_jisseki_no' など}]（試算だけ。締めた月は空）}
  警告: GENKA_TANKA_NASHI（受入単価が無い→0円）、GENKA_CHINRITSU_NASHI（賃率が無い→加工費0円）、
        GENKA_TANKA_KIMARAZU（受の数量が無く平均単価が決まらない→0円）、GENKA_SHUUSOKU_SHINAI（反復が収束しない）
例外: NENGETSU_FUSEI、MASTER_NASHI（法人）
```

### `genka_keisan.kingaku_meisai(db: Database, *, kyoten_cd: str, itm_cd: str, sub1: str = , sub2: str = , sub3: str = , tani: str | None = None, koutei_group_cd: str = , koutei_cd: str = , houjin_cd: str | None = None, nengetsu: str) -> dict`

```text
受払表の1行の月の明細（数量と金額）。行のキーは kingaku_hyou の rows[].key をそのまま渡す。

取引の月（DESIGN_NOTES 114）で月 nengetsu に入る受払を時系列で出す。加工費（数量0・金額だけ）と、
部材だけを使った加工の産出（数量0・投入した部材の金額）も行として出す。
締めた月は保存した平均単価で1行ごとの金額を再現する（期首・期末・列の合計は保存値。締めた期間に効く単価・賃率は
変えられないので（genka.tanka_master_kakunin）、明細の和は保存値と一致する。SQL で直接マスタを直したときは除く）。
戻り値: {'key','nengetsu','shisan','tsuuka_cd','heikin_tanka','kishu_zan','kimatsu_zan','yusouchuu',
         'kishu_kingaku','kimatsu_kingaku','yusouchuu_kingaku','keikoku',
         'meisai': [ukeharai.ukeharai_meisai の meisai の項目 ＋ 'kingaku'（±）,'kingaku_zandaka','kingaku_nomi'（数量0の行）]}
例外: NENGETSU_FUSEI、MASTER_NASHI（拠点・法人・品目）
```

### `genka_keisan.shime_joutai(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
月次締めの状態（法人ごと）。

次に締められる月＝最後に締めた月の次。まだ締めていなければ、取引のある最も古い月（取引が無ければ拠点の今日の前の月）。
最初の締めは、取引のある最も古い月かそれより前の月から始められる（DESIGN_NOTES 115）。
戻り値: [{'houjin_cd','houjin_mei','tsuuka_cd','shime': [{'nengetsu','shime_nichiji'（ISO）,'shimesha'}]（古い順）,
          'saigo_nengetsu'（最後に締めた月 or None）,'tsugi_nengetsu','tsugi_kanou': bool,
          'tsugi_fuka_riyuu'（締められない理由。拠点の今日を含む月など）}]
```

### `genka_keisan.shime_lot_saisakusei(db: Database, user: str = SYSTEM) -> int`

```text
月次締めロット（起点のロットの状態）を、締めてある月ごとに全期間から作り直す。月次締めロットの表が無かった版で
締めた DB の移行（migrate.UPGRADES）に使う。今ある月次締めロットは論理削除して作り直す。入れた行数を返す。

作り直した状態はその時点のデータから作る。締め日時より後に登録・変更された、起点より前の日時の取引があるロットは、
使うときに全期間から再現されるので（DESIGN_NOTES 145）、結果は全期間から作ったものと同じ。
```

## hoshu.py

マスタの保守（登録・変更・削除・複製・版・一括取込）。表ごとの画面を作らず、表定義（docs_data.tables：
schema.sql と設計の全テーブル定義から生成。列の日本語名・型・必須・参照先・区分値・一意キー）から汎用に扱う。

- 対象の表は GROUPS（M_CODE は codes.py が正本なので除く）。主キーと共通7列は入力しない。
- 参照（外部キー）の列は参照先の表の選択肢（hoshu_sentakushi）、区分の列はコード値、数値は Decimal、日付は YYYY-MM-DD。
- 版のある定義（製品BOP・工程グループ・検査規格・作業標準）は「作成中」だけ変更でき、子の表（使用箇所・品目割当・遷移、
  ステップ・遷移、検査項目、手順）も親の版が作成中のときだけ変更できる。新しい版は han_shinki（子ごとコピー。作成中）、
  承認は han_shounin（同じ対象の承認済を廃止に）。使われるのは承認済の版（承認したその場で切り替わる。DESIGN_NOTES 220・221）。
- 削除は論理削除。ほかの表（取引を含む）から参照されていれば断る（HOSHU_SANSHOU_ARI）。
- 一括取込（torikomi）は見出し＝列の日本語名か物理名。一意キーが一致する行は変更、無ければ登録。1行でも失敗したら全部戻す。
判断は docs/DESIGN_NOTES.md の「マスタの保守」。

### `hoshu.han_shinki(db: Database, user: str, table: str, row_id: int, *, tekiyou_kaishi_bi: str | None = None) -> dict`

```text
新しい版を作る（今の版を子ごとコピーし、版＝同じ対象の最大＋1、状態＝作成中）。

製品BOP：使用箇所・実施拠点の上書き・品目割当・遷移ルール。工程グループ：ステップ・グループ内遷移。検査規格：検査項目。
作業標準：手順。作った版は承認するまで使われない（検査規格・作業標準も同じ。DESIGN_NOTES 220）。
同じ対象（製品BOP は品目、工程グループは法人＋コード、検査規格・作業標準は品目×工程）に作成中の版があれば作らない
（作成中の版は対象ごとに1つ。2つあると、片方を承認した後にもう片方を承認したとき、先に承認した変更が黙って消えるため。
DESIGN_NOTES 251）。
tekiyou_kaishi_bi を渡すと、新しい版の適用開始日をその日にする（製品BOP・工程グループ。新規の入力から「写して作る」とき。
DESIGN_NOTES 254）。
戻り値: {'id': 新しい版の ID, 'han'}
例外: HOSHU_HAN_SAKUSEI_CHUU_ARI（作成中の版がある。detail に {'draft_id','han'}）
```

### `hoshu.han_shounin(db: Database, user: str, table: str, row_id: int) -> dict`

```text
作成中の版を承認する（製品BOP・工程グループ・検査規格・作業標準）。同じ対象（製品BOP は品目、工程グループは法人＋
コード、検査規格・作業標準は品目×工程）の承認済の版は廃止にする。承認したその場で有効な版が切り替わる（DESIGN_NOTES 220・221）。

検証: 製品BOPは使用箇所が1つ以上で、使う工程グループに作成中の版が無く、工程グループの版に無い工程を指す行（koritsu）が
無いこと。工程グループはステップ、検査規格は検査項目が
1つ以上。製品BOP・工程グループは適用開始日が法人の今日（法人の基準タイムゾーンの暦日）以前であること（空なら今日を入れる）。
戻り値: {'id','haishi': [廃止にした版の ID],
         'kyuuhan_shiji': [廃止にした製品BOP の版で登録した未完了の製造指示の番号]（製品BOP のとき。旧版のまま作り切れる。
         DESIGN_NOTES 219）}
例外: HOSHU_HAN_KOTEI（作成中でない）、HOSHU_HAN_MIKANSEI、HOSHU_HAN_TEKIYOU_MIRAI、HOSHU_HAN_GROUP_SAKUSEI_CHUU、
      HOSHU_HAN_KORITSU
```

### `hoshu.hoshu_fukusei(db: Database, table: str, row_id: int) -> dict`

```text
複製の下書き：行の値から主キーを除いたもの（画面は新規のフォームに入れて、一意キーを直して登録する）。
製品BOP・工程グループ・検査規格は子ごとの複製に han_shinki を使う。
```

### `hoshu.hoshu_hozon(db: Database, user: str, table: str, values: dict, row_id: int | None = None) -> dict`

```text
1行を登録（row_id なし）または変更する。値は {列名（小文字）: 値}（画面の文字列でよい。型は列に合わせて変換）。

製品BOP・工程グループ・検査規格・作業標準の状態は登録時に作成中、変更では変えない（承認は han_shounin）。
使用箇所（M_BOP_SHIYOU_KASHO）の工程グループを変えると、品目割当・実施拠点の上書き・入る工程を、変えた先の同じ工程へ
移す（tsukekae_keikaku。移せない行があれば BOP_TSUKEKAE_FUKA で止める。DESIGN_NOTES 239）。品目割当・実施拠点の上書き・
進み方の入る工程は、その使用箇所の工程グループの版の工程でなければ断る（HOSHU_CHECK）。
同じ工程グループのまま保存し直したときも、移せるものは移し、移せないものは残す（件数は戻り値の 'tsukekae'）。
戻り値: hoshu_ichigyou と同じ形（保存後の行）。使用箇所の変更では 'tsukekae': {'utsushita': 移した行の数,
        'nokori': [{'step_no','koutei_mei','riyuu','kensuu'}]（移せずに残った行。DESIGN_NOTES 248・249）} も付く
例外: HOSHU_HISSU、HOSHU_ATAI_FUSEI、HOSHU_JUUFUKU（一意キーの重複）、HOSHU_SANSHOU_NASHI、HOSHU_KASANARI（採番範囲の重なり）、
      HOSHU_CHECK、HOSHU_HAN_KOTEI（承認済・廃止の版とその子）、BOP_TSUKEKAE_FUKA、
      HOSHU_HAN_SAKUSEI_CHUU_ARI（版を持つ表の新規で、同じ対象に作成中の版がある。DESIGN_NOTES 272）
```

### `hoshu.hoshu_ichigyou(db: Database, table: str, row_id: int) -> dict`

```text
1行（フォームの初期値）。参照の列には '<列>__label' を付ける。
```

### `hoshu.hoshu_ichiran(db: Database, table: str, *, kensaku: str | None = None, shibori: dict | None = None, limit: int = 300) -> dict`

```text
表の行（論理削除していないもの）。参照の列には '<列>__label'（参照先の表示）を付ける。

引数: kensaku＝文字の列の部分一致、shibori＝{列名: 値}（参照・区分の列で絞る）
戻り値: {'rows': [{'id', 列…, '<列>__label'…}], 'kensuu': 件数（limit で切る前）}
```

### `hoshu.hoshu_sakujo(db: Database, user: str, table: str, row_id: int) -> dict`

```text
1行を論理削除する。ほかの表から参照されていれば断る。戻り値: {'id'}
例外: HOSHU_SANSHOU_ARI（参照されている。detail に {'sanshou': [(表の日本語名, 件数)]}）、HOSHU_HAN_KOTEI ほか
```

### `hoshu.hoshu_sentakushi(db: Database, table: str) -> list[dict]`

```text
参照先の表の選択肢。戻り値: [{'value': id, 'label', 'cd'}]（表示名順）
```

### `hoshu.koritsu(db: Database, seihin_bop_id: int) -> list[dict]`

```text
製品BOP の中で、使用箇所の工程グループの版に無いステップを指す行（品目割当・実施拠点の上書き・進み方の入る工程）。
付け替えの前の不具合で残ったものを見つける（DESIGN_NOTES 239）。
戻り値: [{'bop_shiyou_kasho_id','shiyou_jun','koutei_group_id','koutei_group_mei','kensuu'}]（使用順）
```

### `hoshu.template_csv(db: Database, table: str, *, data: bool = True) -> tuple[str, bytes]`

```text
取込用のテンプレート（見出し＝列の日本語名。data=True なら今の行も。参照はコードがあればコード、無ければ ID）。
戻り値: (ファイル名, CSV のバイト列 UTF-8 BOM つき)
```

### `hoshu.torikomi(db: Database, user: str, table: str, header: list[str], rows: list[list[str]]) -> dict`

```text
一括取込（Excel・CSV を torikomi.read_table で読んだもの）。見出し＝列の日本語名か物理名（知らない見出しは無視）。
参照の列は ID・コード（拠点コードなど）・表示名のどれでもよい。区分はコードか表示名。
一意キーの列がそろっていて既存の行と一致すれば変更、無ければ登録。1行でも失敗したら全部戻す。

戻り値: {'touroku','koushin','mushi': [無視した見出し]}
例外: HOSHU_TORIKOMI_ERR（detail の errors＝['3行目：…']。最初の10件）
```

### `hoshu.tsukekae_keikaku(db: Database, bop_shiyou_kasho_id: int, koutei_group_id: int) -> dict`

```text
使用箇所（製品BOP の中の工程グループ）を工程グループ koutei_group_id（別の版など）に付け替えるとき、その使用箇所の
品目割当・実施拠点の上書き・入ってくる進み方の「入る工程」を、どのステップへ移すかの見通し（DESIGN_NOTES 239）。

移す先（1対1で、結果が一意に決まるものだけ。DESIGN_NOTES 248）：前の工程グループ（の版）ごと・工程（koutei_id）ごとに、
前のステップと付け替え先のステップを組む。(1) ステップ番号が同じものを先に組む。(2) 残りは、個数が同じならステップ番号の
順に組む。個数が違えば残りは組まない（移せない）。付け替え先のステップをすでに指している行はそのまま。
ほかの前のステップと行き先が重なる（品目割当・拠点の上書きで、別の前のステップの行や、そのままの行と同じステップへ
移ることになる）ものも移せない（黙って1つのステップにまとめない）。移す行が無い前のステップは組めなくても構わない。
戻り値: {'wariate','kyoten','seni': 移す行の数, 'utsusu': [(表, 行の ID, 列, 移す先のステップ ID)],
         'utsusenai': [{'step_no','koutei_mei','riyuu','kensuu'}]（移せない工程と理由、行の数）,
         'utsusenai_gyou': [(表, 行の ID, 列, 今のステップ ID, 理由)]（移せない行）}
```

## kousei.py

製品構成（BOM・BOP）：製品が出来上がるまでの「工程グループ → 工程（ステップ）→ 使う品目・出来る品目・装置・作業標準」を
ひとまとめに引く照会と、その画面（ui/screens/kousei.py）用の登録の補助。

- 照会は製品BOP の数によらず決まった回数の SQL で引き、Python で階層に組み立てる（ブラウザの PGlite で遅くならないように）。
- 1行ごとの登録・変更は hoshu.hoshu_hozon（表定義から作る汎用の保守。版の固定・必須・重複の検証つき）をそのまま使う。
  ここに足すのは、子ごとの削除（sakujo）と、使用箇所を足すときに前の使用箇所からの進み方も足す（shiyou_kasho_tsuika）だけ。
- 主材（工程を流れる品目）と部材の区別は実行時にはロットの品目で決まる（koutei_jisseki._buzai_list）。ここでは表示のために、
  投入品目のうち「原材料でない」「この製品BOP のどこかで産出される」「製品BOP の対象品目」のどれかに当たるものを主材とみなす。
判断は docs/DESIGN_NOTES.md の「製品構成の画面」。

### `kousei.bop_kousei(db: Database, seihin_bop_id: int) -> dict`

```text
製品BOP 1版の構成（行の ID つき。画面で選んでその場で直すため）。

戻り値: {'seihin_bop_id','houjin_id','houjin_cd','hinmoku_id','itm_cd','sub1','hinmoku_mei','hinmoku_kbn','kijun_tani','han',
         'joutai_kbn','tekiyou_kaishi_bi','henshuu_ka'（作成中＝直せる）,'kakunin': [見直す点の文],
         'kakunin_ichi': [{'text','bop_shiyou_kasho_id','koutei_group_step_id'}]（見直す点と、その場所。場所が無ければ None）,
         'shiyou_kasho': [{'bop_shiyou_kasho_id','shiyou_jun','nagare_jun'（進み方をたどった実際に流れる順。0 から。
             リワークの戻りは数えない。リストの並びは使用順のまま）,'tsugi': [{'shiyou_jun','koutei_group_mei',
             'seni_shubetsu_kbn'}]（次に進む工程グループ。無ければ最後）,'koutei_group_id','koutei_group_cd','koutei_group_mei',
             'koutei_group_han','koutei_group_joutai_kbn','kitei_jisshi_kyoten_id','kitei_jisshi_kyoten_cd',
             'kitei_jisshi_kyoten_mei','hyoujun_lt','koritsu'（工程グループの版に無い工程を指す品目割当・拠点の上書き・
             入る工程の数。DESIGN_NOTES 239）,'koritsu_utsuseru'（そのうち保存し直すと移るもの）,
             'koritsu_nokori'（そのうち移せないもの。koritsu_hazusu で外す。DESIGN_NOTES 249）,
             'steps': [{'koutei_group_step_id','step_no','nagare_jun'（グループ内遷移をたどった順）,'koutei_id','koutei_cd',
                 'koutei_mei','koutei_kbn','step_shubetsu_kbn','shikyuu_keitai_kbn','jisshi_kyoten_id','jisshi_kyoten_cd','jisshi_kyoten_mei','uwagaki','bop_step_kyoten_id',
                 'tounyuu': [{'bop_hinmoku_wariate_id','hinmoku_id','itm_cd','sub1','hinmoku_mei','hinmoku_kbn','kijun_tani',
                              'kousei_suuryou','shuzai'（主材とみなすか）,'tani_kansan': [{'hinmoku_tani_kansan_id','tani',
                              'kansan_keisuu'}]}],
                 'sanshutsu': [{…同じ列。'sanshutsu_hiritsu','hyoujun_budomari'}],
                 'henka': None | {'hinmoku','tani','moto_tani','saki_tani','keisuu'}（主材 → 産出の品目・単位の変化）,
                 'souchi_katashiki': [{'koutei_souchi_katashiki_id','souchi_katashiki_id','souchi_katashiki_cd',
                     'souchi_katashiki_mei','kataban','souchi': [{'souchi_cd','souchi_mei','kadou_joutai_kbn','kyoten_cd',
                     'sagyouku_cd'}]}],
                 'sagyou_hyoujun': [{'sagyou_hyoujun_id','hinmoku_id','itm_cd','sub1','hinmoku_mei','han','joutai_kbn',
                     'hyoujun_jikan_fun','chuui_jikou','bunsho_sanshou','tejun': [{'sagyou_hyoujun_tejun_id','tejun_no',
                     'tejun_naiyou','kanri_point'}]}]（その工程を実際に流れる品目 × その工程の承認済と作成中の版）,
                 'nagare_hinmoku_ids': [その工程を実際に流れる品目の ID。投入（主材）の登録があればその品目、無ければ
                     前の工程から来る品目。決まらなければ製品BOP に出てくる品目すべて],
                 'kensa_kikaku': [{'kensa_kikaku_id','hinmoku_id','itm_cd','sub1','han','joutai_kbn',
                     'nukitori_houshiki_kbn','koumoku_suu'}]（承認済と作成中の版）}]}],
         'seni': [{'bop_seni_id','moto_id','moto_shiyou_jun','moto_koutei_group_mei','saki_id','saki_shiyou_jun',
                   'saki_koutei_group_mei','saki_step_id','saki_step_no','saki_koutei_mei','seni_shubetsu_kbn'}],
         'iriguchi': [{'hinmoku_id','itm_cd','sub1','hinmoku_mei','hinmoku_kbn','kijun_tani','shiyou_jun','koutei_group_mei',
                       'step_no','koutei_mei'}]（入口の品目：最初の工程に投入する主材。次の製品BOP へ引き継げる品目）,
         'moto': moto_bop の戻り値（元になる中間品の製品BOP を遡ったもの。bop_kousei だけ。kousei_ichiran には無い）}
例外: MASTER_NASHI
```

### `kousei.hiraku_saki(db: Database, table: str, row_id: int) -> dict`

```text
マスタ保守の行から製品構成の画面（/kousei）を開くときの開く先。製品BOP 関連の表なら製品BOP、工程グループ関連の表
なら工程グループ。

引数: table＝マスタ保守の表（M_SEIHIN_BOP・M_BOP_SHIYOU_KASHO・M_BOP_SENI・M_BOP_HINMOKU_WARIATE・M_BOP_STEP_KYOTEN・
      M_KOUTEI_GROUP・M_KOUTEI_GROUP_STEP・M_KOUTEI_GROUP_SENI）、row_id＝その行の ID
戻り値: {'bop': 製品BOP の ID か None, 'group': 工程グループの ID か None}（対象外の表・見つからない行はどちらも None）。
        見つかった行が製品BOP・工程グループの中の行なら 'sel': 製品構成の木で選ぶ行（'w.<品目割当>'・'s.<使用箇所>.<ステップ>'・
        'u.<使用箇所>'・'seni.<進み方>'・'gs.<ステップ>'・'ge.<遷移>'。画面の URL の sel）も付く
```

### `kousei.koritsu_hazusu(db: Database, user: str, bop_shiyou_kasho_id: int) -> dict`

```text
使用箇所の、今の版に無い工程を指したまま移せない行（koritsu_meisai）を外す（DESIGN_NOTES 249）。
品目の割当・実施拠点の上書きは論理削除する。進み方は行を残し、入る工程だけを空にする（工程グループの最初の工程に入る）。
保存し直せば移る行は外さない。作成中の版だけ。

戻り値: {'wariate','kyoten','seni': 外した行の数}
例外: MASTER_NASHI、HOSHU_HAN_KOTEI（承認済・廃止の版）
```

### `kousei.koritsu_meisai(db: Database, bop_shiyou_kasho_id: int) -> list[dict]`

```text
使用箇所の、今の工程グループの版に無い工程を指したまま移せない行（孤立のうち、保存し直しても移らないもの。
hoshu.tsukekae_keikaku の utsusenai_gyou）。外す前の確認に出す（DESIGN_NOTES 249）。

戻り値: [{'table','id','shurui'（品目の割当／実施拠点の上書き／進み方の入る工程）,'step_no','koutei_mei'（指している前の工程）,
          'naiyou'（品目・拠点・進み方の元）,'riyuu'}]（表・工程の順）
```

### `kousei.kousei_ichiran(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
すべての製品BOP（全版）の構成。一覧（階層の表）用。戻り値: bop_kousei と同じ形のリスト（法人・品目・版の順）
```

### `kousei.koutei_group_ichiran(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
工程グループ（全版）の構成。

戻り値: [{'koutei_group_id','houjin_id','houjin_cd','koutei_group_cd','koutei_group_mei','han','joutai_kbn',
          'tekiyou_kaishi_bi','henshuu_ka',
          'steps': [{'koutei_group_step_id','step_no','nagare_jun'（グループ内遷移をたどった順。0 から）,'koutei_id',
                     'koutei_cd','koutei_mei','koutei_kbn','step_shubetsu_kbn','shikyuu_keitai_kbn',
                     'souchi_katashiki': [bop_kousei と同じ形]}],
          'seni': [{'koutei_group_seni_id','moto_step_id','moto_step_no','saki_step_id','saki_step_no','seni_shubetsu_kbn'}],
          'shiyou_seihin': [{'seihin_bop_id','itm_cd','sub1','han','joutai_kbn'}]（この工程グループを使う製品BOP）}]
```

### `kousei.sakujo(db: Database, user: str, table: str, row_id: int) -> dict`

```text
1行を、その中身（子の行）ごと論理削除する。子：使用箇所＝品目割当・実施拠点の上書き・その使用箇所の進み方、
製品BOP＝使用箇所とその子・進み方、工程グループのステップ＝そのステップのグループ内遷移、工程グループ＝ステップ・遷移、
作業標準＝手順。子を持たない表は hoshu.hoshu_sakujo と同じ。

版の決まり（承認済・廃止の版は直せない。作業標準も同じ）と、子以外からの参照（ロット・実績など）は hoshu と同じに断る。
戻り値: {'id', 'ko': 消した子の行数}
例外: HOSHU_HAN_KOTEI、HOSHU_SANSHOU_ARI、MASTER_NASHI
```

### `kousei.sentakushi(db: Database, shurui: str, houjin_id: int | None = None) -> list[dict]`

```text
入力欄の選択肢。shurui＝'hinmoku'／'koutei'／'koutei_group'（廃止の版は除く）／'souchi_katashiki'／'kyoten'／'houjin'。
houjin_id を渡すとその法人のものだけ（拠点・法人は絞らない。実施拠点は外注先・グループ工場も選べるため）。
戻り値: [{'value': id, 'label', 'sub': 補足（区分の表示名・単位・版など）, 'kbn': 区分のコード（品目区分・版の状態など。無ければ None）,
         'tani': 品目の基準単位（'hinmoku' のとき。ほかは None。入力欄の数量の単位に出す）}]
（表示名順）
```

### `kousei.shiyou_kasho_tsuika(db: Database, user: str, values: dict) -> dict`

```text
製品BOP（作成中の版）に工程グループを足す。前の使用箇所（使用順がすぐ前）があり、そこからの「通常」の進み方が
まだ無ければ、前 → 足した使用箇所 の進み方（通常）も足す（足し忘れると、前の工程グループを終えたロットの行き先が無い）。

引数: values＝M_BOP_SHIYOU_KASHO の列（seihin_bop_id・shiyou_jun・koutei_group_id・kitei_jisshi_kyoten_id・hyoujun_lt）
戻り値: {'id': 足した使用箇所の ID, 'seni': 足した進み方の ID（足さなければ None）}
例外: hoshu.hoshu_hozon と同じ（HOSHU_HAN_KOTEI・HOSHU_HISSU・HOSHU_JUUFUKU ほか）
```

### `kousei.shounin_mitooshi(db: Database, table: str, row_id: int) -> dict`

```text
版を承認する前の確認（製品BOP・工程グループ・作業標準・検査規格）。承認（hoshu.han_shounin）の前に、何が承認され、
どの版が廃止になり、前の承認済の版と何が違い、何に効くかを見せる（DESIGN_NOTES 242・252）。

戻り値: {'taishou': '製品BOP FG-111X 製品111X 版2' など（対象と版）, 'han',
         'mae': {'id','han'}（廃止になる承認済の版。無ければ None）,
         'sa': [前の承認済の版との差の1件ずつの文（「外す：工程 20 バリ取り（G-111A）」「順番を変更：G-SM 30→45」
                「数量を変更：PL-MAT-14（30 メッキ） 0.005→0.006」など。比べる項目は DESIGN_NOTES 252）]
               （前の版が無ければ []。どれも一致すれば ['前の版と同じ内容です']）,
         'onaji': 前の版とすべて一致するか（前の版が無ければ False）,
         'hoka_sakusei': [同じ対象のほかの作成中の版の版番号]（作成中の版は1つの決まりの前に作られたもの。DESIGN_NOTES 251）,
         'kyuuhan_shiji': [前の版で登録した未完了の製造指示の番号]（製品BOP。旧版のまま作り切る。DESIGN_NOTES 219）,
         'eikyou_bop': [{'seihin_bop_id','itm_cd','sub1','hinmoku_mei','han','joutai_kbn'}]（工程グループ：前の承認済の版を
             使う、廃止でない製品BOP。承認後は廃止の版を使うことになり、新しい版で付け替えが要る）,
         'tsukekae': [{'seihin_bop_id','itm_cd','sub1','hinmoku_mei','han','joutai_kbn','bop_shiyou_kasho_id','shiyou_jun',
                       'utsuseru': そのまま移せる行の数, 'utsusenai': [{'step_no','koutei_mei','riyuu','kensuu'}],
                       'utsusenai_kensuu', 'shurui': 移せない行の種類の文}]（工程グループ：eikyou_bop の使用箇所ごとに、
             この版へ付け替えたときの見通し。DESIGN_NOTES 253）,
         'kakunin': [見直す点の文]（製品BOP）}
例外: HOSHU_TAISHOU_GAI、MASTER_NASHI
```

### `kousei.step_tsuika(db: Database, user: str, values: dict) -> dict`

```text
工程グループ（作成中の版）にステップを足す。前のステップ（ステップ番号がすぐ前）があり、そこからの「通常」の
グループ内遷移がまだ無ければ、前 → 足したステップ の遷移（通常）も足す（無いと前の工程を終えたロットが次へ進めない）。

引数: values＝M_KOUTEI_GROUP_STEP の列（koutei_group_id・step_no・koutei_id・step_shubetsu_kbn・shikyuu_keitai_kbn）
戻り値: {'id': 足したステップの ID, 'seni': 足した遷移の ID（足さなければ None）}
例外: hoshu.hoshu_hozon と同じ
```

### `kousei.tsukekae_mitooshi(db: Database, bop_shiyou_kasho_id: int, koutei_group_id: int) -> dict`

```text
製品BOP の中の工程グループ（使用箇所）を別の工程グループ（別の版など）に変える前の見通し。保存（hoshu.hoshu_hozon）で
同じ工程の新しいステップへ移る行の数と、移す先の無い工程（あれば保存は BOP_TSUKEKAE_FUKA で止まる）。DESIGN_NOTES 239。
戻り値: {'wariate','kyoten','seni': 移る行の数, 'utsusenai': [{'step_no','koutei_mei','kensuu'}]}
```

## kanri.py

管理：監査ログの照会、拠点カレンダー、連携（送信キューと再送・受信の一覧）、アラートの判定、ロットの状態の点検。

- 監査ログ：DB のトリガー（db/migrate.ensure_kansa）が全表の登録・変更・論理削除を T_KANSA_LOG に書く。ここは照会だけ。
- 連携：本番では会計・販売管理・購買へ送る（概要設計「データ提供」）。試作に外部システムは無いので、送信は模擬
  （宛先を「停止」にすると失敗し、再送で送れる）。送るデータは renkei_sakusei が取引から作る（DESIGN_NOTES 64）。
- アラート：M_ALERT_RULE（有効なもの）ごとに対象を数える。通知はアプリ内（ホーム・管理画面）だけ。

### `kanri.alert_hantei(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
有効なアラート条件ごとに、いま当てはまる対象を数える。
  STAGNATION 滞留（標準LT超過の仕掛。zaiko.tairyuu_ichiran）／LONG_HOLD 長い保留（条件 {"nissuu": N} 日を超えて解除されて
  いない保留）／STOCK_DIFF 棚卸差異（最後に確定した棚卸の差異）／INTEG_ERROR 連携エラー（送信の失敗）／
  NOUKI_OKURE 納期遅れ（納期を過ぎて残数のある受注の行）／HIKIATE_FUSOKU 引当不足（条件 {"nissuu": N}：納期まで N 日以内
  〈過ぎたものも〉で引当待ちのある行。既定 3）／HIKIATE_KAIJO 引当の自動解除（自動で外れた引当があり、まだ引当待ちのある行）。
  受注の3つは受注一覧の警告（juchu.juchu_ichiran）と同じ判定／SEIZOU_OKURE 製造指示の遅れ（未完了の製造指示のうち、
  納期遅れ・遅れ見込み・着手遅れ・良品なしのどれかがあるもの。seizou_shiji.ichiran の警告と同じ判定。DESIGN_NOTES 166・189・218）／
  KIGEN_GIRE 使用期限切れ（期限を過ぎて数量の残るロット）／KIGEN_MAJIKA 使用期限間近（条件 {"nissuu": N}：N 日以内に
  期限が来るロット。既定 30。どちらも zaiko.kigen_ichiran と同じ判定。DESIGN_NOTES 174）／
  SOUCHI_TEISHI 装置の長い停止（条件 {"jikan": N}：停止〈保全中は除く〉が N 時間を超えて続いている装置。既定 2。DESIGN_NOTES 183）／
  KANBAN_KIRE かんばんの在庫切れ（在庫の枚数が 0 のかんばん。kanban.ichiran と同じ数え方。DESIGN_NOTES 194）
戻り値: [{'alert_rule_cd','taishou_kbn','taishou_mei','tsuuchisaki','houjin_cd','kensuu','items': [文字列]}]
```

### `kanri.calendar_settei(db: Database, user: str, kyoten_cd: str, hizuke: str, kadoubi: int) -> dict`

```text
1日の稼働日・非稼働日を決める（無ければ登録）。戻り値: {'hizuke','kadoubi'}
```

### `kanri.calendar_tsuki(db: Database, kyoten_cd: str, nen: int, tsuki: int) -> dict`

```text
拠点の1か月のカレンダー。戻り値: {'kyoten_cd','nen','tsuki','hi': [{'hizuke','youbi'（0=月）,'kadoubi': 1|0|None（未登録）}],
'kadoubi_suu','mitouroku_suu'}
```

### `kanri.calendar_tsuki_sakusei(db: Database, user: str, kyoten_cd: str, nen: int, tsuki: int) -> dict`

```text
未登録の日を登録する（土日＝非稼働、ほか＝稼働）。戻り値: {'tsuika': 足した日数}
```

### `kanri.kansa_log_ichiran(db: Database, *, taishou_table: str | None = None, login_id: str | None = None, sousa: str | None = None, limit: int = 200) -> list[dict]`

```text
監査ログ（新しい順）。戻り値: [{'kansa_log_id','hassei_nichiji','login_id','hyouji_mei','sousa','taishou_table',
'taishou_id','henkou_naiyou'（JSON の文字列）}]
```

### `kanri.lot_joutai_tenken(db: Database) -> list[dict]`

```text
全ロット（論理削除したものも）が、許される状態の組み合わせ（docs/DATA_MODEL.md の T_LOT「状態の組み合わせ」）を
満たすかを点検する。新しい DB では CHECK 制約で守るので空になる。前の版の DB で、移行で確かめられなかった行が見つかる。

戻り値: [{'lot_id','genpinhyo_no','sakujo_flg','ihan': [違反した条件の説明]}]（空＝違反なし）
```

### `kanri.renkei_ichiran(db: Database, *, joutai: str | None = None, atesaki: str | None = None, limit: int = 200) -> dict`

```text
送信キューと受信の一覧。戻り値: {'soushin': [{'message_id','atesaki_shubetsu','joutai_kbn','saisou_kaisuu',
'naiyou','koushin_nichiji'}], 'kensuu': {状態: 件数}, 'jushin': [...], 'teishi': [宛先]}
```

### `kanri.renkei_sakusei(db: Database, user: str) -> dict`

```text
送るデータを取引から作り、送信キュー（T_RENKEI_SOUSHIN、送信待ち）に入れる。作ったことのあるものは作らない
（メッセージIDで判定。会計だけは下の訂正版の決まりに従う）。
  販売管理 SAL-<出荷番号>：顧客への出荷（出荷済）とロット・数量。受注から出荷準備した出荷は、明細に受注番号・行番号・
           販売単価・金額（数量×単価を法人の機能通貨の桁で丸めたもの。単価が無ければ空）と通貨を足す（受注なしの出荷は今どおり）
  購買     PUR-<受入番号>：仕入先からの受入（取り消した受入は作らない）
  取消     作った後で出荷・受入を取り消したら SAL-<出荷番号>-C・PUR-<受入番号>-C（torikeshi＝true・moto_message_id＝元の
           メッセージID・取消理由）を作る。倉庫の出荷の確定の取消で準備中に戻した出荷は、新しい出荷番号で確定したときに
           SAL を作る（DESIGN_NOTES 222）
  品目     品目は ITM_CD＋SUB1〜SUB3 で1つ。PUR・ACC の hinmoku は ITM_CD で、sub1・sub2・sub3 を並べる。SAL の明細の
           hinmoku は表示用（ITM_CD と SUB1）のまま、itm_cd・sub1・sub2・sub3 を足す（DESIGN_NOTES 229）
  会計     ACC-<拠点>-<日付>：拠点・日ごとの受払の集計と工数。日は拠点のタイムゾーンの暦日で、拠点の前日までの日。
           受払は ukeharai[]＝{kbn, hinmoku, sub1, sub2, sub3, suuryou}（品目×区分の合計。増減で、払は負）。数え方は
           受払表と同じ（ukeharai.kyoten_hi_ukeharai）：kbn は受払区分、拠点間の移動は IDOU_DE（出発した拠点・出発の日）と
           IDOU_IRI（到着した拠点・到着の日）。工程間の振替・分割・統合は拠点の中で相殺するので出さない（DESIGN_NOTES 229）。
           過去日付の受払の登録などでその日の集計が変わったときは、その日の最後のメッセージと内容（teisei・moto_message_id
           を除く）を比べ、違えば訂正版 ACC-<拠点>-<日付>-R2、-R3…（差分でなくその日の全量。teisei＝版の番号、
           moto_message_id＝初回のID を足す）を作る。内容が同じなら作らない（DESIGN_NOTES 155）。送った日の受払が
           取消などですべて無くなったときは、空の全量（ukeharai＝[]）の訂正版を作る（DESIGN_NOTES 229）
戻り値: {'sakusei': {宛先: 件数}}
```

### `kanri.renkei_soushin(db: Database, user: str, *, saisou: bool = False, message_id: str | None = None) -> dict`

```text
送信（模擬）。送信待ち（saisou=True なら失敗も、message_id を渡せばその1件）を送り、止めている宛先は失敗にする。
再送のときは再送回数を1足す。戻り値: {'sent','failed'}
```

## kengen.py

権限：利用者のロール（M_USER_ROLE）とロールの機能権限（M_ROLE_KENGEN）から、機能ごとの権限の強さを求める。

画面は「必要な権限」（機能コードと READ／WRITE／APPROVE）を宣言し、シェルが左ナビ・ホームの入口・画面を開く操作で確かめる
（設定画面の「権限で画面を出し分ける」が入のとき）。認証は無い（利用者は上部バーで切り替える）。
ロール ADMIN（システム管理者）はすべての機能を持つものとする（サンプルの権限表は MASTER だけなので補った。DESIGN_NOTES 62）。
機能 GENKA（原価）は仕入単価・賃率のマスタ保守、月次締め、金額の照会に使う（ロール「原価」。DESIGN_NOTES 101）。
機能 JUCHU（受注）は受注の登録・引当・出荷準備と販売単価のマスタ保守に使う（ロール「営業」。参照は IDOU でもよい：
JUCHU_SANSHOU・JUCHU_TOUROKU を画面の KENGEN に使う。DESIGN_NOTES 129）。
機能 SEIZOU_SHIJI（製造指示）は製造指示の登録・変更・打切り・取消に使う（班長が登録、作業者・営業が参照。DESIGN_NOTES 167）。
機能 SOUCHI（設備）は装置の稼働状態の変更に使う（班長が登録、作業者・品質が参照。DESIGN_NOTES 182）。
機能 KANBAN（かんばん）はかんばんの設定の登録・変更・廃止に使う（班長が登録、作業者が参照。DESIGN_NOTES 195）。

### `kengen.kengen_hyou(db: Database) -> dict`

```text
ロール×機能の権限表（管理画面の表示用）。戻り値: {'roles': [{'role_cd','role_mei'}], 'kinou': [(コード, 名前)],
'hyou': {(role_cd, kinou_cd): kengen_kbn}} を JSON にできる形（'hyou' は 'ROLE:KINOU' キー）
```

### `kengen.riyousha_kengen(db: Database, login_id: str) -> dict`

```text
利用者の権限。戻り値: {'roles': [ROLE_CD], 'role_mei': [ロール名（上部バー・利用者切替の表示用。ROLE_CD の順）],
'kengen': {機能コード: 'READ'|'WRITE'|'APPROVE'}（ロールの中で最も強いもの）, 'zenken': bool（ADMIN＝すべての機能）}
```

## trace.py

トレース：前方・後方（V_LOT_KEIFU の再帰CTE。法人間ロット対応も同じビューにあるので法人をまたいで続く）、
ノードの詳細、影響ロットの一括保留。

### `trace.eikyou_ikkatsu_horyuu(db: Database, user: str, genpinhyo_no: str, *, houkou: str = ZENPOU, horyuu_riyuu_kbn: str = QUALITY, bikou: str | None = None) -> dict`

```text
影響ロットの一括保留。起点からトレースした範囲（houkou＝'ZENPOU' 前方／'KOUKOU' 後方）のうち、
数量が残っていて出荷済・消費済・廃棄でないロットを保留にする（すでに保留中のロットは飛ばす）。

記録: ロットごとに T_LOT_HORYUU を1行（ロットの所有法人の HOUJIN_ID）と T_LOT.HORYUU_FLG＝1。1トランザクション。
      保留にしたロットが作業中（着手）なら、その工程実績を中断にする（保留〈koutei_jisseki.horyuu〉と同じ。DESIGN_NOTES 159）。
戻り値: {'horyuu': [現品票番号], 'sumi': [すでに保留中], 'taishougai': [{'genpinhyo_no','butsuri_joutai_kbn'}],
         'shukka': 前方のときの出荷先（顧客への連絡用。zenpou_trace の 'shukka'）,
         'jidou_kaijo': [..]（保留にしたロットの受注の引当を自動で外したもの）,
         'chuudan_koutei_jisseki_ids': [中断にした工程実績のID]}
```

### `trace.genpinhyo_no_of(db: Database, lot_id: int) -> str`

```text
ロットID → 現品票番号（画面を lot_id で開いたとき）。例外: LOT_NASHI
```

### `trace.keifu_zu(db: Database, genpinhyo_no: str, houkou: str = KOUKOU, max_depth: int = 50) -> dict`

```text
系譜の図（トレース照会画面）。koukou_trace／zenpou_trace の結果に、図を描くための情報を足す。

引数: houkou＝'KOUKOU'（後方：どこから来たか）／'ZENPOU'（前方：どこへ行ったか）
戻り値: {'kiten','houkou',
         'nodes': [koukou_trace のノード＋{'houjin_mei','shozai_kyoten_mei',
                    'sedai'（起点からの最長の段数。図の列）,'horyuu_taishou': bool（一括保留で保留になるか）}],
         'edges': [koukou_trace の辺＋{'shubetsu'（PROC/ASSY/SORT/SPLIT/MERGE/INTERCO/PAID_SUPPLY）,'shubetsu_mei',
                    'koutei_mei'（変換を作った工程。無ければ None）,'denpyou_no'（ロット変換番号／出荷番号→受入番号）}],
         'houjin': [{'houjin_cd','houjin_mei'}]（系譜に現れた法人。法人コード順）,
         'horyuu_taishou_suu': int, 'shukka': 前方のときの出荷先（zenpou_trace の 'shukka'。後方は []）}
例外: LOT_NASHI
```

### `trace.kiten_kouho(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
トレースの起点の候補（デモ用の「候補」ボタン）：系譜に辺を持つロット（受入・変換の産出・出荷したロット）。

戻り値: [{'genpinhyo_no','houjin_cd','itm_cd','sub1','hinmoku_mei','genzai_suuryou','tani','butsuri_joutai_kbn'}]（新しい順）
```

### `trace.koukou_trace(db: Database, genpinhyo_no: str, max_depth: int = 50) -> dict`

```text
後方トレース（子→親。製品ロットから原材料ロットへ）。

戻り値: {'kiten': 起点の現品票番号,
         'nodes': [{'lot_id','genpinhyo_no','houjin_cd','itm_cd','sub1','hinmoku_mei','hinmoku_kbn','genzai_suuryou','tani',
                    'butsuri_joutai_kbn','hinshitsu_joutai_kbn','horyuu_flg','shozai_kyoten_cd','depth',
                    'shiiresaki_lot_no','ukeire_no','shiiresaki_cd','shiiresaki_mei'（仕入先から受け入れたロットのとき。
                    後方トレースの終点で仕入先とそのロット番号まで辿れる。ほかは None）}],
         'edges': [{'oya_lot_id','ko_lot_id','hen_kbn'（HENKAN/INTERCO/PAID_SUPPLY）,'suuryou','hasseimoto_id','hassei_nichiji','depth'}],
         'houjin_cds': 系譜に現れた法人コードの list}
```

### `trace.node_shousai(db: Database, genpinhyo_no: str) -> dict`

```text
トレースのノード（ロット）の詳細：ロット、それを作ったロット変換、対象ロットとしての工程実績（作業者・装置・不良）、
投入部材として使われた工程実績、検査結果、保留、受払、発行履歴、工程遷移履歴、受け入れたロットなら受入（仕入先・仕入先ロット番号）。

戻り値: {'lot': {...}, 'seisei_henkan': [{'lot_henkan_no','henkan_shubetsu_kbn','joutai_kbn'（CANCELLED＝取り消した変換）,
          'hassei_nichiji','koutei_jisseki_no','shutsuryoku_kbn','rank_cd','sanshutsu_suuryou',
          'torikeshi_riyuu'（分割・統合の取消の理由。DESIGN_NOTES 226。無ければ None）}],
         'koutei_jisseki': [{'koutei_jisseki_no','joutai_kbn','chakushu_nichiji','kanryou_nichiji','ryouhin_suu','furyou_suu',
                             'step_no','koutei_mei','kyoten_cd','sagyousha': [名前],'souchi': [装置コード],'furyou': {理由: 数}}],
         'kensa_kekka': [{'kensa_kekka_no','hantei_kbn','kensasha','touroku_nichiji','meisai': [...] }],
         'horyuu': [...], 'ukeharai': [...], 'hakkou_rireki': [...], 'koutei_rireki': [...],
         'ukeire': None | {'ukeire_no','ukeire_nichiji','ukeiremoto_kbn','torihikisaki_cd','torihikisaki_mei',
                           'aite_houjin_cd','gaibu_denpyou_no'（納品書番号など）,'shiiresaki_lot_no','suuryou',
                           'joutai_kbn'（DONE／CANCELLED＝取り消した受入。DESIGN_NOTES 224）,'torikeshi_riyuu'}}
```

### `trace.zenpou_trace(db: Database, genpinhyo_no: str, max_depth: int = 50) -> dict`

```text
前方トレース（親→子。原材料・中間品のロットから、それを使ったロットと出荷先へ）。

戻り値: koukou_trace と同じ形 ＋ 'shukka': [{'genpinhyo_no','shukka_no','shukka_nichiji','shukkasaki_kbn',
         'torihikisaki_cd','torihikisaki_mei','aite_houjin_cd','gaibu_denpyou_no','suuryou'}]（行き着いたロットの出荷）
```

## master.py

マスタ参照（UI のマスタ参照画面・選択肢用）。すべて SAKUJO_FLG = 0 の行だけを返す。

### `master.code_list(db: Database, code_shubetsu: str) -> list[dict]`

```text
コードマスタ（M_CODE）。戻り値: [{'code','hyouji_mei_ja','hyouji_mei_en'}]（表示順）
```

### `master.code_shubetsu_list(db: Database) -> list[dict]`

```text
コードマスタ（M_CODE）にあるコード種別と件数（マスタ参照画面の「コード」タブ用）。

戻り値: [{'code_shubetsu','kensuu'}]（コード種別の名前順）
```

### `master.hinmoku_list(db: Database, *, houjin_cd: str | None = None, hinmoku_kbn: str | None = None, kensaku: str | None = None) -> list[dict]`

```text
品目（グループ共通品目の対応つき）。kensaku は品目コード・品目名の部分一致。

戻り値: [{'hinmoku_id','houjin_cd','itm_cd','sub1','sub2','sub3','hinmoku_mei','hinmoku_kbn','kijun_tani',
          'lot_kanri_kbn','zumen_sanshou','yuukou_nissuu'（有効日数。無ければ None）,'shukka_kensa_flg',
          'kyoutsuu_hinmoku_cd','kyoutsuu_hinmoku_mei','kansan_keisuu'}]
```

### `master.hinmoku_shiyou_kasho(db: Database, hinmoku_id: int) -> dict`

```text
品目の使用箇所（どの製品BOPのどのステップで投入・産出されるか）と、その品目を使う仕掛・在庫のロット（変更の影響確認用）。

戻り値: {'wariate': [{'seihin_bop_id','itm_cd'(製品),'han','joutai_kbn'(製品BOP の版の状態),'shiyou_jun','koutei_group_mei',
                      'step_no','koutei_mei','tounyuu_sanshutsu_kbn'}],
         'lots': [{'genpinhyo_no','butsuri_joutai_kbn','genzai_suuryou','kyoten_cd'}]}
```

### `master.houjin_list(db: Database) -> list[dict]`

```text
法人。戻り値: [{'houjin_id','houjin_cd','houjin_mei','kuni_cd','kinou_tsuuka_cd','kijun_timezone'}]
```

### `master.kensa_kikaku_list(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
検査規格（全版。項目つき）。戻り値: [{'kensa_kikaku_id','houjin_cd','itm_cd','sub1','koutei_cd','koutei_mei','han',
'joutai_kbn'（版の状態。検査に使うのは承認済。DESIGN_NOTES 220）,'nukitori_houshiki_kbn',
'koumoku': [{'koumoku_no','kensa_koumoku_mei','kagen','jougen','hantei_houshiki_kbn'}]}]
```

### `master.koutei_group_list(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
工程グループ（ステップとグループ内遷移つき）。

戻り値: [{'koutei_group_id','houjin_cd','koutei_group_cd','koutei_group_mei','han','joutai_kbn','tekiyou_kaishi_bi',
          'steps': [{'koutei_group_step_id','step_no','koutei_cd','koutei_mei','step_shubetsu_kbn','shikyuu_keitai_kbn'}],
          'seni': [{'moto_step_no','saki_step_no','seni_shubetsu_kbn'}],
          'shiyou_seihin': [{'itm_cd','han'}]（この工程グループを使う製品BOP）}]
```

### `master.koutei_list(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
工程（使える装置型式つき）。戻り値: [{'koutei_id','houjin_cd','koutei_cd','koutei_mei','koutei_kbn','souchi_katashiki': [cd]}]
```

### `master.koutei_shiyou_kasho(db: Database, koutei_id: int) -> dict`

```text
工程の使用箇所（変更の影響確認）：その工程を持つ工程グループのステップ、そのグループを使う製品BOP、
そのステップにいる仕掛のロット。

戻り値: {'steps': [{'koutei_group_cd','han','joutai_kbn','step_no'}],
         'bops': [{'itm_cd','sub1','han','joutai_kbn','koutei_group_cd'}],
         'lots': [{'genpinhyo_no','koutei_joutai_kbn','genzai_suuryou','tani','kyoten_cd'}]}
```

### `master.kyoten_list(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
拠点。戻り値: [{'kyoten_id','kyoten_cd','kyoten_mei','kyoten_kbn','timezone','houjin_cd','torihikisaki_cd'}]
```

### `master.kyoutsuu_hinmoku_list(db: Database) -> list[dict]`

```text
グループ共通品目と各法人の対応品目。戻り値: [{'kyoutsuu_hinmoku_cd','kyoutsuu_hinmoku_mei','kijun_tani',
'taiou': [{'houjin_cd','itm_cd','sub1','hinmoku_mei','kansan_keisuu'}]}]
```

### `master.riyousha_settei(db: Database, login_id: str, sagyouku_cd: str | None = None) -> dict`

```text
画面の「利用者・作業区」を組み立てる（起動時の既定と、切替ダイアログで使う）。

引数: login_id＝M_USER.LOGIN_ID、sagyouku_cd＝作業区（省略時は利用者に結び付いた作業者の作業区。
      作業者が無ければ利用者の法人の最初の拠点の最初の作業区）
戻り値: {'user_cd','user_mei','houjin_id','houjin_cd','houjin_mei','kyoten_id','kyoten_cd','kyoten_mei',
         'sagyouku_id','sagyouku_cd','sagyouku_mei','sagyousha_cd'（利用者に結び付いた作業者。無ければ None）,
         'sagyousha_mei','roles': [ROLE_CD], 'gengo': 表示言語（M_USER.HYOUJI_GENGO_CD。'ja'／'en'）}
例外: MASTER_NASHI（利用者・作業区が無い）
```

### `master.sagyou_hyoujun(db: Database, hinmoku_id: int, koutei_cd: str) -> dict | None`

```text
品目×工程の作業標準（承認済の版。工程実績入力の「作業標準」用）。承認済の版が無ければ None（作成中の版は承認する
まで出さない。DESIGN_NOTES 220）。戻り値: sagyou_hyoujun_list の1件と同じ形
```

### `master.sagyou_hyoujun_list(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
作業標準（全版。手順つき）。戻り値: [{'sagyou_hyoujun_id','houjin_cd','itm_cd','sub1','hinmoku_mei','koutei_cd',
'koutei_mei','han','joutai_kbn'（版の状態。工程実績入力に出すのは承認済。DESIGN_NOTES 220）,'hyoujun_jikan_fun','chuui_jikou',
'bunsho_sanshou','tejun': [{'tejun_no','tejun_naiyou','kanri_point'}]}]（品目×工程ごとに新しい版から）
```

### `master.sagyouku_list(db: Database, kyoten_cd: str | None = None) -> list[dict]`

```text
作業区。戻り値: [{'sagyouku_id','sagyouku_cd','sagyouku_mei','kyoten_cd'}]
```

### `master.sagyousha_list(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
作業者。戻り値: [{'sagyousha_id','sagyousha_cd','sagyousha_mei','houjin_cd','sagyouku_cd','login_id','yuukou_flg'}]
```

### `master.seihin_bop_list(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
製品BOP の版の一覧。戻り値: [{'seihin_bop_id','houjin_cd','itm_cd','sub1','hinmoku_mei','han','joutai_kbn','tekiyou_kaishi_bi'}]
```

### `master.seihin_bop_shousai(db: Database, seihin_bop_id: int) -> dict`

```text
製品BOP の詳細：使用箇所（工程グループ・既定の実施拠点・標準LT）、各ステップ（拠点上書き・品目割当）、遷移ルール。

戻り値: {'seihin_bop_id','houjin_cd','itm_cd','sub1','hinmoku_mei','han','joutai_kbn',
         'shiyou_kasho': [{'bop_shiyou_kasho_id','shiyou_jun','koutei_group_cd','koutei_group_mei','kitei_jisshi_kyoten_cd',
                           'hyoujun_lt','steps': [{'koutei_group_step_id','step_no','koutei_cd','koutei_mei','step_shubetsu_kbn',
                               'shikyuu_keitai_kbn','jisshi_kyoten_cd','jisshi_kyoten_mei','uwagaki': bool,
                               'tounyuu': [{'itm_cd','sub1','hinmoku_mei','kousei_suuryou','kijun_tani'}],
                               'sanshutsu': [{'itm_cd','sub1','hinmoku_mei','sanshutsu_hiritsu','hyoujun_budomari'}]}]}],
         'seni': [{'moto_shiyou_jun','moto_koutei_group_mei','saki_shiyou_jun','saki_koutei_group_mei','saki_step_no',
                   'seni_shubetsu_kbn'}]}
```

### `master.souchi_list(db: Database, kyoten_cd: str | None = None) -> list[dict]`

```text
装置（型式つき）。戻り値: [{'souchi_id','souchi_cd','souchi_mei','kadou_joutai_kbn','souchi_katashiki_cd',
'souchi_katashiki_mei','kyoten_cd','sagyouku_cd'}]
```

### `master.torihikisaki_list(db: Database, houjin_cd: str | None = None) -> list[dict]`

```text
取引先。戻り値: [{'torihikisaki_id','torihikisaki_cd','torihikisaki_mei','torihikisaki_kbn','houjin_cd','aite_houjin_cd','gaibu_cd'}]
```

### `master.user_list(db: Database) -> list[dict]`

```text
利用者（ログイン画面用）。戻り値: [{'user_id','login_id','hyouji_mei','houjin_cd','joutai_kbn','roles': [ROLE_CD]}]
```

## torikomi.py

表計算ファイルの読み書き（標準ライブラリだけ。Pyodide で動く）。マスタの一括取込（hoshu.torikomi）と受注の取込
（juchu_torikomi。形式は関数の説明と DESIGN_NOTES 131）に使う。

- read_table(name, data) … .xlsx（最初のシート）か .csv（UTF-8〈BOM 可〉、だめなら CP932）を (見出し, 行の list) にする。
  .xlsx は zip の中の XML（sharedStrings・sheet1）を直接読む。数式は計算結果の値、日付はシリアル値のまま（列の型で変換する）。
- write_csv(header, rows) … UTF-8（BOM つき。Excel で文字化けしない）の CSV のバイト列。

### `torikomi.juchu_torikomi(db, user: str, name: str, data: bytes, *, hikiate: bool = False) -> dict`

```text
受注の CSV（または .xlsx）を取り込む（juchu.juchu_touroku を受注ごとに呼ぶ）。

形式: 1行目が見出し（JUCHU_RETSU の見出しか英字のキー。順不同。知らない見出しは無視して知らせる）、2行目からが受注明細1行ずつ。
      顧客注文番号・受注先区分（顧客／グループ法人、または CUSTOMER／GROUP）・出荷拠点（拠点コード）・品目コード・数量・納期は
      必須。取引先コード（顧客は必須。グループ法人は取引先コードか相手法人コード）・相手法人コード・受注日（空は拠点の今日）・
      SUB1・販売単価（空は販売単価マスタ）・備考は任意。日付は YYYY-MM-DD・YYYY/MM/DD・Excel のシリアル値。
      （出荷拠点・受注先・顧客注文番号）が同じ行を1つの受注にまとめ、行の順に行番号 1〜 を付ける（受注日・備考は最初の行）。
      同じ取引先・顧客注文番号の受注（取消を除く）がすでにあれば JUCHU_NIJUU（同じファイルを二度取り込まない）。
1行でも失敗したら何も登録しない（受注ごとに SAVEPOINT で失敗を集め、最後に全体を戻す）。hikiate=True なら登録と同時に引き当てる
（ファイルの行順でなく、取り込んだ受注の行を納期の早い順〈同じなら受注日・受注番号・行番号〉に。juchu.saihikiate。DESIGN_NOTES 200）。
戻り値: {'juchu': [{'juchu_no','kokyaku_chuumon_no','gyou_suu'}], 'kensuu': 受注の数, 'mushi': [無視した見出し]}
例外: TORIKOMI_FILE_FUSEI、JUCHU_TORIKOMI_ERR（detail['errors']＝[{'gyou': ファイルの行番号,'message'}]）
```
