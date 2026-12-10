"""サンプルデータ（画面設計 第3版と整合させた架空データ）。

`await load_seed(db)` で投入する。マスタは INSERT で入れ、仕掛・在庫・系譜の履歴はサービス関数を過去の時刻に固定して
実際に流して作る（受払の累計＝ロットの現在数量、系譜、工程実績が必ず整合する）。

主なロット（現品票）
- JP1-0004821802  成形品 SEMI-2030 500個。ステップ20 前処理の開始待ち（画面設計の通しの例）
- JP1-0004821797  ステップ10 成形が作業中（前工程未完了の例）
- JP1-0004821785  ステップ30 メッキ・膜厚選別の待ち（標準LT超過）
- JP1-0004821779  不良ロットをリワークした後、ステップ30の待ち（リワーク中）
- JP1-0004821811  保留中（品質の調査）
- JP1-0004821781  第二工場へ輸送中、JP1-0004821791 外注先K社に預け、法人B（タイ）で受入済みの TH1- ロット
デモで画面が空にならないための履歴（_demo_souko_renkei）
- 顧客への出荷（JP1 ランクB 70 個・TH1 製品 50 個）、有償支給（1792 から K社へ。受入済み1件・受入待ち1件）
- 出荷準備（JP1 の製品 1780 から 60 個を配分済み・ピッキング前）、JP1 の棚卸（確定済み。マスキング材の差異）
- 連携の送信（販売管理の分は失敗）と受信の例、アラート条件（滞留・保留・棚卸差異・連携エラー）、ここからの監査ログ
原価（seed_genka）
- 仕入単価（仕入先・グループ法人・外注先×品目×単位）、全作業区の賃率（1時間あたり）、ロール「原価」と利用者 鈴木（suzuki）
- 受入は単価を省いて流し、仕入単価マスタの値が入る（光沢剤（旧仕様）だけ手入力の例）
- 月次締め：法人A・B とも 2026-10 まで締めた（10月は取引が無い）。11月は試算（12月になれば締められる）
製造日・使用期限・出荷前検査（DESIGN_NOTES 169〜）
- 有効日数のある品目：光沢剤（旧仕様）180日・添加剤／光沢剤 365日・製品111X 730日。光沢剤（旧仕様）の JP1-0004790455 は
  製造日 2026-05-20・期限 2026-11-20 で受け入れた期限切れの例（アラート「使用期限切れ」に出る）。同じ品目の JP1-0004790456 は
  期限＝基準日の10日後（2026-12-07）の期限間近の例（アラート「使用期限間近」に出る。DESIGN_NOTES 211）
日付（DESIGN_NOTES 208〜）
- 履歴は 2026-11-16〜11-27、基準日（サンプルの「今日」）は KIJUN_BI＝2026-11-27。マスタは MASTER_NICHIJI に固定の時刻で登録する。
  ブラウザで入れるときは seed.sql の日付を今日に合わせて整数の週だけずらす（schema/seed_zurashi.py）
- 出荷前検査の要る品目：タイの製品 TH-7310 A。顧客へ出した TH1-0007100003 は出荷前に最終検査（合格）を記録した
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from genpin.db.base import Database, insert, one, set_clock, update

SEED = "SEED"
JST = timezone(timedelta(hours=9))
ICT = timezone(timedelta(hours=7))

# 基準日：サンプルが想定している「今日」（法人A の暦日。最後の履歴＝11/27 9:30 の出荷準備・連携の送信の日。テストの多くも
# この日の昼〜翌朝に時計を固定する）。ブラウザで最初に入れるときは、seed.sql の日付を「今日 − 基準日」の整数の週だけ
# 後ろへずらす（schema/seed_zurashi.py。DESIGN_NOTES 208〜）
KIJUN_BI = date(2026, 11, 27)
# 履歴の最初の日（最初の受払＝部材の受入。月次締めの付け替えの基準：締めた月＝この日の月の前月。DESIGN_NOTES 210）
RIREKI_SAISHO_BI = date(2026, 11, 16)
# マスタの登録日時（固定。seed.sql を同じ元から同じ中身で作るため。履歴より前）
MASTER_NICHIJI = datetime(2026, 11, 1, 7, 0, tzinfo=JST)


def jst(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 11, day, hh, mm, tzinfo=JST)


def ict(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 11, day, hh, mm, tzinfo=ICT)


class _Ids(dict):
    pass


# 有効日数（日）のある品目：(法人, 品目コード, SUB1) → 日数。薬品・接着剤の類と製品1つ（DESIGN_NOTES 169）
YUUKOU_NISSUU = {("A", "PL-MAT-12", ""): 180, ("A", "PL-MAT-14", ""): 365, ("A", "PL-MAT-20", ""): 365,
                 ("A", "FG-111X", ""): 730}
# 出荷前検査の要る品目（DESIGN_NOTES 175）
SHUKKA_KENSA = {("B", "TH-7310", "A")}


async def _masters(db: Database) -> _Ids:
    I = _Ids()
    ins = lambda t, v, user=SEED: insert(db, t, v, user, SEED)  # noqa: E731

    # 法人
    I["A"] = await ins("M_HOUJIN", {"houjin_cd": "A", "houjin_mei": "日本本社", "kuni_cd": "JP", "kinou_tsuuka_cd": "JPY",
                                    "kijun_timezone": "Asia/Tokyo"})
    I["B"] = await ins("M_HOUJIN", {"houjin_cd": "B", "houjin_mei": "タイ子会社", "kuni_cd": "TH", "kinou_tsuuka_cd": "THB",
                                    "kijun_timezone": "Asia/Bangkok"})
    # 取引先
    for hj, cd, mei, kbn, aite, gaibu in [
        ("A", "T-B", "タイ子会社", "GROUP", "B", "G0002"), ("A", "T-KSHA", "協力会社K社", "SUBCON", None, "S0310"),
        ("A", "T-SUP01", "めっき材料商事", "SUPPLIER", None, "V1201"), ("A", "T-CUST01", "サンプル電機", "CUSTOMER", None, "C5001"),
        ("B", "T-A", "日本本社", "GROUP", "A", "G0001"), ("B", "T-THSUP", "Siam Parts", "SUPPLIER", None, "TV001"),
        ("B", "T-THCUST", "Bangkok Electronics", "CUSTOMER", None, "TC001")]:
        I["tori:" + cd] = await ins("M_TORIHIKISAKI", {"houjin_id": I[hj], "torihikisaki_cd": cd, "torihikisaki_mei": mei,
                                                       "torihikisaki_kbn": kbn, "aite_houjin_id": I[aite] if aite else None,
                                                       "gaibu_cd": gaibu})
    # 拠点（協力会社K社は外注先拠点。管理元は法人A）
    for cd, mei, hj, kbn, tz, tori in [("JP1", "日本マザー工場", "A", "OWN", "Asia/Tokyo", None),
                                       ("JP2", "第二工場", "A", "OWN", "Asia/Tokyo", None),
                                       ("TH1", "タイ工場", "B", "OWN", "Asia/Bangkok", None),
                                       ("KSHA", "協力会社K社", "A", "SUBCON", "Asia/Tokyo", "T-KSHA")]:
        I["k:" + cd] = await ins("M_KYOTEN", {"kyoten_cd": cd, "kyoten_mei": mei, "houjin_id": I[hj], "kyoten_kbn": kbn,
                                              "timezone": tz, "torihikisaki_id": I["tori:" + tori] if tori else None})
    # 作業区
    for k, cd, mei in [("JP1", "SM1", "成形ライン1"), ("JP1", "PL1", "めっきライン1"), ("JP1", "PL2", "めっきライン2"),
                       ("JP2", "KK1", "検査・梱包ライン"), ("TH1", "AS1", "組立ライン1"), ("KSHA", "LD1", "リード加工")]:
        hj = "B" if k == "TH1" else "A"
        I[f"ku:{k}:{cd}"] = await ins("M_SAGYOUKU", {"houjin_id": I[hj], "kyoten_id": I["k:" + k], "sagyouku_cd": cd,
                                                     "sagyouku_mei": mei})
    # 場所
    for k in ("JP1", "JP2", "TH1", "KSHA"):
        hj = "B" if k == "TH1" else "A"
        for cd, mei, kbn in [("WIP", "仕掛置場", "WIP"), ("HOLD", "保留置場", "HOLD"), ("SHELF", "部材棚", "SHELF"),
                             ("RECV", "受入場", "RECV"), ("SHIP", "出荷場", "SHIP")]:
            I[f"b:{k}:{cd}"] = await ins("M_HOKAN_BASHO", {"houjin_id": I[hj], "kyoten_id": I["k:" + k],
                                                           "hokan_basho_cd": cd, "hokan_basho_mei": mei,
                                                           "hokan_basho_kbn": kbn})
    # 利用者・ロール（業務フロー図の担当が自分の作業の画面を開けるように：外注先の木村は到着確認・返送、タイの Somchai は
    # 受入・出荷もするので物流を持つ。班長は工程別仕掛を見るので在庫照会の参照を持つ。DESIGN_NOTES 70）
    for cd, mei in [("OPERATOR", "作業者"), ("LEADER", "班長"), ("QC", "品質管理"), ("LOGISTICS", "物流"), ("ADMIN", "システム管理者")]:
        I["role:" + cd] = await ins("M_ROLE", {"role_cd": cd, "role_mei": mei})
    for role, kinou, kg in [("OPERATOR", "KOUTEI_JISSEKI", "WRITE"), ("OPERATOR", "TRACE", "READ"),
                            ("LEADER", "KOUTEI_JISSEKI", "APPROVE"), ("LEADER", "LOT_HENKAN", "WRITE"),
                            ("LEADER", "GENPINHYO", "WRITE"), ("LEADER", "ZAIKO", "READ"), ("QC", "HORYUU", "APPROVE"), ("QC", "TRACE", "WRITE"),
                            ("LOGISTICS", "IDOU", "WRITE"), ("LOGISTICS", "ZAIKO", "READ"), ("ADMIN", "MASTER", "APPROVE")]:
        await ins("M_ROLE_KENGEN", {"role_id": I["role:" + role], "kinou_cd": kinou, "kengen_kbn": kg})
    for login, mei, hj, roles, kyoten in [
        ("takahashi", "高橋", "A", ["OPERATOR"], "JP1"), ("sato", "佐藤", "A", ["OPERATOR"], "JP1"),
        ("nakamura", "中村", "A", ["OPERATOR", "LEADER"], "JP1"), ("tanaka", "田中", "A", ["OPERATOR"], "JP2"),
        ("yamada", "山田", "A", ["QC"], None), ("kimura", "木村", "A", ["OPERATOR", "LOGISTICS"], "KSHA"),
        ("ito", "伊藤", "A", ["LOGISTICS"], None), ("somchai", "Somchai", "B", ["OPERATOR", "LEADER", "LOGISTICS"], "TH1"),
        ("admin", "システム管理者", "A", ["ADMIN"], None)]:
        uid = await ins("M_USER", {"login_id": login, "hyouji_mei": mei, "houjin_id": I[hj],
                                   "hyouji_gengo_cd": "en" if hj == "B" else "ja",   # タイ拠点の利用者は英語で表示
                                   "joutai_kbn": "ACTIVE"})
        I["u:" + login] = uid
        for r in roles:
            await ins("M_USER_ROLE", {"user_id": uid, "role_id": I["role:" + r], "houjin_id": I[hj],
                                      "kyoten_id": I["k:" + kyoten] if kyoten else None})
    # 作業者
    for cd, mei, hj, ku, login in [("S1001", "高橋", "A", "JP1:PL1", "takahashi"), ("S1002", "佐藤", "A", "JP1:PL1", "sato"),
                                   ("S1003", "中村", "A", "JP1:SM1", "nakamura"), ("S1004", "田中", "A", "JP2:KK1", "tanaka"),
                                   ("S1005", "木村", "A", "KSHA:LD1", "kimura"), ("S1006", "小林", "A", "JP1:SM1", None),
                                   ("S2001", "Somchai", "B", "TH1:AS1", "somchai"), ("S2002", "Nida", "B", "TH1:AS1", None)]:
        I["w:" + cd] = await ins("M_SAGYOUSHA", {"houjin_id": I[hj], "sagyouku_id": I["ku:" + ku], "sagyousha_cd": cd,
                                                 "sagyousha_mei": mei, "user_id": I["u:" + login] if login else None,
                                                 "yuukou_flg": 1})
    # 装置型式・装置
    for hj, cd, mei, kataban in [("A", "CL-120", "成形機", "CL-120S"), ("A", "PL-300", "めっき槽", "PL-300W"),
                                 ("A", "MT-10", "膜厚計", "MT-10X"), ("B", "AS-50", "組立機", "AS-50T")]:
        I["kt:" + cd] = await ins("M_SOUCHI_KATASHIKI", {"houjin_id": I[hj], "souchi_katashiki_cd": cd,
                                                         "souchi_katashiki_mei": mei, "kataban": kataban})
    for hj, cd, mei, kt, k, ku, st in [("A", "CL-120-01", "成形機1号", "CL-120", "JP1", "SM1", "RUN"),
                                       ("A", "CL-120-02", "成形機2号", "CL-120", "JP1", "SM1", "RUN"),
                                       ("A", "PL-300-07", "めっき槽", "PL-300", "JP1", "PL1", "RUN"),
                                       ("A", "PL-300-08", "めっき槽", "PL-300", "JP1", "PL1", "RUN"),   # 11/24 から保全中（_demo_souchi）
                                       ("A", "MT-10-01", "膜厚計", "MT-10", "JP2", "KK1", "RUN"),
                                       ("B", "AS-50-01", "組立機1号", "AS-50", "TH1", "AS1", "RUN")]:
        I["s:" + cd] = await ins("M_SOUCHI", {"houjin_id": I[hj], "souchi_katashiki_id": I["kt:" + kt],
                                              "kyoten_id": I["k:" + k], "sagyouku_id": I[f"ku:{k}:{ku}"], "souchi_cd": cd,
                                              "souchi_mei": mei, "kadou_joutai_kbn": st})
    # 品目
    for hj, cd, s1, mei, kbn, tani in [
        ("A", "SEMI-2030", "", "成形品", "MID", "個"), ("A", "SEMI-2040", "A", "メッキ品 ランクA", "MID", "個"),
        ("A", "SEMI-2040", "B", "メッキ品 ランクB", "MID", "個"), ("A", "FG-7310-A", "", "製品", "FG", "個"),
        ("A", "PL-MAT-11", "", "めっき材", "RAW", "kg"), ("A", "PL-MAT-12", "", "光沢剤（旧仕様）", "RAW", "L"),
        ("A", "PL-MAT-14", "", "添加剤", "RAW", "L"), ("A", "PL-MAT-20", "", "光沢剤", "RAW", "L"),
        ("A", "PL-MAT-31", "", "マスキング材", "RAW", "m"),
        ("B", "TH-2040", "A", "メッキ品 ランクA（タイ側コード）", "MID", "個"),
        ("B", "TH-7310", "A", "製品 FG-7310-A（タイ側コード）", "FG", "個"), ("B", "TH-PIN-01", "", "リードピン", "RAW", "個"),
        # 工程で単位が変わる例（打抜き：1 フープ ＝ 5000 個。DESIGN_NOTES 50）
        ("A", "LF-HOOP", "", "リードフレーム（フープ）", "MID", "フープ"), ("A", "LF-PC", "", "リードフレーム（個片）", "MID", "個"),
        # 発行の時点では最終製品が決まらない例（中間品111 → 塗装仕上げなら 111X、溶接組立なら 111Y。DESIGN_NOTES 93）
        ("A", "MID-111", "", "中間品111（プレス品）", "MID", "個"), ("A", "FG-111X", "", "製品111X（塗装仕上げ）", "FG", "個"),
        ("A", "FG-111Y", "", "製品111Y（溶接組立）", "FG", "個"),
        # 受注のサンプル用の仕入品（仕入先から受け入れて顧客へ売る。受注・引当・分納の例を、ほかのサンプルの在庫に触れずに作る）
        ("A", "FG-9100", "", "補修用端子（仕入品）", "FG", "個")]:
        I[f"i:{hj}:{cd}:{s1}"] = await ins("M_HINMOKU", {"houjin_id": I[hj], "itm_cd": cd, "sub1": s1, "sub2": "", "sub3": "",
                                                         "hinmoku_mei": mei, "hinmoku_kbn": kbn, "kijun_tani": tani,
                                                         "lot_kanri_kbn": "REQ",
                                                         "zumen_sanshou": f"\\\\fs01\\drawings\\{cd}" if kbn != "RAW" else None,
                                                         "yuukou_nissuu": YUUKOU_NISSUU.get((hj, cd, s1)),
                                                         "shukka_kensa_flg": 1 if (hj, cd, s1) in SHUKKA_KENSA else 0})
    await ins("M_HINMOKU_TANI_KANSAN", {"houjin_id": I["A"], "hinmoku_id": I["i:A:PL-MAT-31:"], "tani": "巻",
                                        "kansan_keisuu": 100})
    await ins("M_HINMOKU_TANI_KANSAN", {"houjin_id": I["A"], "hinmoku_id": I["i:A:SEMI-2030:"], "tani": "トレイ",
                                        "kansan_keisuu": 100})
    await ins("M_HINMOKU_TANI_KANSAN", {"houjin_id": I["A"], "hinmoku_id": I["i:A:LF-PC:"], "tani": "フープ",
                                        "kansan_keisuu": 5000})
    # グループ共通品目と品目対応
    for cd, mei in [("GC-2040-A", "メッキ品 ランクA"), ("GC-2040-B", "メッキ品 ランクB"), ("GC-7310-A", "製品 FG-7310-A")]:
        I["gc:" + cd] = await ins("M_KYOUTSUU_HINMOKU", {"kyoutsuu_hinmoku_cd": cd, "kyoutsuu_hinmoku_mei": mei,
                                                         "kijun_tani": "個"})
    for hj, item, gc in [("A", "i:A:SEMI-2040:A", "GC-2040-A"), ("A", "i:A:SEMI-2040:B", "GC-2040-B"),
                         ("A", "i:A:FG-7310-A:", "GC-7310-A"), ("B", "i:B:TH-2040:A", "GC-2040-A"),
                         ("B", "i:B:TH-7310:A", "GC-7310-A")]:
        await ins("M_HINMOKU_TAIOU", {"houjin_id": I[hj], "hinmoku_id": I[item], "kyoutsuu_hinmoku_id": I["gc:" + gc],
                                      "kansan_keisuu": 1})
    # 工程
    for hj, cd, mei, kbn in [("A", "SEIKEI", "成形", "PROC"), ("A", "MAESHORI", "前処理", "PROC"),
                             ("A", "MEKKI", "メッキ・膜厚選別", "SORT"), ("A", "MAKUATSU", "追加膜厚測定", "INSP"),
                             ("A", "GAIKAN", "外観検査", "INSP"), ("A", "KONPOU", "梱包", "PACK"),
                             ("A", "LEAD", "リード加工", "PROC"), ("A", "IKAN", "タイ移管", "MOVE"),
                             ("B", "KUMITATE", "組立", "ASSY"), ("B", "SAISHU", "最終検査", "INSP"),
                             ("B", "KONPOU", "梱包", "PACK"), ("A", "UCHINUKI", "打抜き", "PROC"),
                             ("A", "PRESS", "プレス", "PROC"), ("A", "BARITORI", "バリ取り", "PROC"),
                             ("A", "TOSOU", "塗装", "PROC"), ("A", "YOUSETSU", "溶接", "ASSY")]:
        I[f"p:{hj}:{cd}"] = await ins("M_KOUTEI", {"houjin_id": I[hj], "koutei_cd": cd, "koutei_mei": mei, "koutei_kbn": kbn})
    for hj, p, kt in [("A", "SEIKEI", "CL-120"), ("A", "MEKKI", "PL-300"), ("A", "MAKUATSU", "MT-10"), ("B", "KUMITATE", "AS-50")]:
        await ins("M_KOUTEI_SOUCHI_KATASHIKI", {"houjin_id": I[hj], "koutei_id": I[f"p:{hj}:{p}"],
                                                "souchi_katashiki_id": I["kt:" + kt]})
    # 工程グループ（ステップ・グループ内遷移）
    groups = [("A", "G-SM", "成形・メッキ", [(10, "SEIKEI", "INHOUSE", None), (20, "MAESHORI", "INHOUSE", None),
                                             (30, "MEKKI", "INHOUSE", None)]),
              ("A", "G-KK", "外観検査・梱包", [(10, "GAIKAN", "INHOUSE", None), (20, "KONPOU", "INHOUSE", None)]),
              ("A", "G-MA", "追加膜厚測定", [(10, "MAKUATSU", "INHOUSE", None)]),
              ("A", "G-LD", "外注リード加工", [(10, "LEAD", "SUBCON", "FREE")]),
              ("A", "G-IK", "タイ移管", [(10, "IKAN", "INTERCO", None)]),
              ("B", "G-AS", "組立・最終検査", [(10, "KUMITATE", "INHOUSE", None), (20, "SAISHU", "INHOUSE", None),
                                              (30, "KONPOU", "INHOUSE", None)]),
              ("A", "G-UN", "打抜き", [(10, "UCHINUKI", "INHOUSE", None)]),
              ("A", "G-111A", "中間品111 加工", [(10, "PRESS", "INHOUSE", None), (20, "BARITORI", "INHOUSE", None)]),
              ("A", "G-111B", "塗装仕上げ", [(10, "TOSOU", "INHOUSE", None), (20, "KONPOU", "INHOUSE", None)]),
              ("A", "G-111C", "溶接組立", [(10, "YOUSETSU", "INHOUSE", None), (20, "KONPOU", "INHOUSE", None)])]
    for hj, cd, mei, steps in groups:
        gid = await ins("M_KOUTEI_GROUP", {"houjin_id": I[hj], "koutei_group_cd": cd, "koutei_group_mei": mei, "han": 1,
                                           "tekiyou_kaishi_bi": "2026-04-01", "joutai_kbn": "APPROVED"})
        I["g:" + cd] = gid
        prev = None
        for no, p, sh, kei in steps:
            sid = await ins("M_KOUTEI_GROUP_STEP", {"koutei_group_id": gid, "step_no": no, "koutei_id": I[f"p:{hj}:{p}"],
                                                    "step_shubetsu_kbn": sh, "shikyuu_keitai_kbn": kei})
            I[f"st:{cd}:{no}"] = sid
            if prev:
                await ins("M_KOUTEI_GROUP_SENI", {"koutei_group_id": gid, "seni_moto_koutei_group_step_id": prev,
                                                  "seni_saki_koutei_group_step_id": sid, "seni_shubetsu_kbn": "NORMAL"})
            prev = sid
    # 変更依頼
    I["hi:1"] = await ins("T_HENKOU_IRAI", {"houjin_id": I["A"], "henkou_irai_no": "CR-2026-0012", "taishou_kbn": "BOP",
                                            "taishou_id": None, "joutai_kbn": "DRAFT", "shouninsha": None})

    # 製品BOP
    async def bop(hj, item, han, joutai, usages, seni, wari, overrides=()):
        bid = await ins("M_SEIHIN_BOP", {"houjin_id": I[hj], "hinmoku_id": I[item], "han": han,
                                         "tekiyou_kaishi_bi": "2026-10-01", "joutai_kbn": joutai,
                                         "henkou_irai_id": I["hi:1"] if joutai == "DRAFT" else None})
        u_ids = {}
        for jun, g, kyoten, lt in usages:
            u_ids[jun] = await ins("M_BOP_SHIYOU_KASHO", {"seihin_bop_id": bid, "shiyou_jun": jun, "koutei_group_id": I["g:" + g],
                                                         "kitei_jisshi_kyoten_id": I["k:" + kyoten], "hyoujun_lt": lt})
        for moto, saki, kbn, step in seni:
            await ins("M_BOP_SENI", {"seihin_bop_id": bid, "seni_moto_bop_shiyou_kasho_id": u_ids[moto],
                                     "seni_saki_bop_shiyou_kasho_id": u_ids[saki],
                                     "seni_saki_koutei_group_step_id": I[step] if step else None, "seni_shubetsu_kbn": kbn})
        for jun, step, io, item_key, kousei, hiritsu, budomari in wari:
            await ins("M_BOP_HINMOKU_WARIATE", {"bop_shiyou_kasho_id": u_ids[jun], "koutei_group_step_id": I[step],
                                                "tounyuu_sanshutsu_kbn": io, "hinmoku_id": I[item_key],
                                                "kousei_suuryou": kousei, "sanshutsu_hiritsu": hiritsu,
                                                "hyoujun_budomari": budomari})
        for jun, step, kyoten in overrides:
            await ins("M_BOP_STEP_KYOTEN", {"bop_shiyou_kasho_id": u_ids[jun], "koutei_group_step_id": I[step],
                                            "jisshi_kyoten_id": I["k:" + kyoten]})
        return bid, u_ids

    sm_wari = lambda jun: [  # noqa: E731
        (jun, "st:G-SM:10", "IN", "i:A:SEMI-2030:", 1, None, None), (jun, "st:G-SM:10", "OUT", "i:A:SEMI-2030:", None, 1, 0.99),
        (jun, "st:G-SM:20", "IN", "i:A:SEMI-2030:", 1, None, None), (jun, "st:G-SM:20", "OUT", "i:A:SEMI-2030:", None, 1, 0.99),
        (jun, "st:G-SM:30", "IN", "i:A:SEMI-2030:", 1, None, None),
        (jun, "st:G-SM:30", "IN", "i:A:PL-MAT-11:", 0.005, None, None),
        (jun, "st:G-SM:30", "IN", "i:A:PL-MAT-14:", 0.002, None, None),
        (jun, "st:G-SM:30", "IN", "i:A:PL-MAT-20:", 0.001, None, None),
        (jun, "st:G-SM:30", "IN", "i:A:PL-MAT-31:", 0.01, None, None),
        (jun, "st:G-SM:30", "OUT", "i:A:SEMI-2040:A", None, 0.6, 0.95),
        (jun, "st:G-SM:30", "OUT", "i:A:SEMI-2040:B", None, 0.35, 0.95)]
    I["bop:SEMI-2040:v2"], I["u:SEMI:v2"] = await bop(
        "A", "i:A:SEMI-2040:A", 2, "APPROVED",
        [(10, "G-SM", "JP1", 2), (20, "G-KK", "JP2", 2), (30, "G-MA", "JP1", 1)],
        [(10, 20, "NORMAL", None), (10, 30, "SPECIAL", None), (30, 20, "NORMAL", None), (10, 10, "REWORK", "st:G-SM:20")],
        sm_wari(10) + [(20, "st:G-KK:10", "IN", "i:A:SEMI-2040:A", 1, None, None),
                       (20, "st:G-KK:10", "IN", "i:A:SEMI-2040:B", 1, None, None),
                       (30, "st:G-MA:10", "IN", "i:A:SEMI-2040:B", 1, None, None)],
        overrides=[(30, "st:G-MA:10", "JP2")])
    I["bop:FG-7310-A:v3"], I["u:FG:v3"] = await bop(
        "A", "i:A:FG-7310-A:", 3, "APPROVED",
        [(10, "G-SM", "JP1", 2), (20, "G-KK", "JP2", 2), (30, "G-LD", "KSHA", 5), (40, "G-IK", "JP2", 1)],
        [(10, 20, "NORMAL", None), (10, 10, "REWORK", "st:G-SM:20"), (20, 30, "NORMAL", None), (30, 40, "NORMAL", None)],
        sm_wari(10) + [(20, "st:G-KK:10", "IN", "i:A:SEMI-2040:A", 1, None, None),
                       (30, "st:G-LD:10", "IN", "i:A:SEMI-2040:A", 1, None, None)])
    I["bop:FG-7310-A:v2"], _ = await bop("A", "i:A:FG-7310-A:", 2, "OBSOLETE", [(10, "G-SM", "JP1", 2)], [], sm_wari(10))
    I["bop:SEMI-2040:v3"], _ = await bop("A", "i:A:SEMI-2040:A", 3, "DRAFT", [(10, "G-SM", "JP1", 2)], [], sm_wari(10))
    I["bop:TH-7310:v1"], I["u:TH:v1"] = await bop(
        "B", "i:B:TH-7310:A", 1, "APPROVED", [(10, "G-AS", "TH1", 3)], [],
        [(10, "st:G-AS:10", "IN", "i:B:TH-2040:A", 1, None, None), (10, "st:G-AS:10", "IN", "i:B:TH-PIN-01:", 2, None, None),
         (10, "st:G-AS:10", "OUT", "i:B:TH-7310:A", None, 1, 0.99)])
    I["bop:LF-PC:v1"], _ = await bop(
        "A", "i:A:LF-PC:", 1, "APPROVED", [(10, "G-UN", "JP1", 1)], [],
        [(10, "st:G-UN:10", "IN", "i:A:LF-HOOP:", 1, None, None), (10, "st:G-UN:10", "OUT", "i:A:LF-PC:", None, 1, 0.98)])
    # 中間品111 の製品BOP（工程グループA まで）と、そこから引き継ぐ2つの製品（B 経由で 111X、C 経由で 111Y）。
    # 現品票は中間品111 の製品BOP で発行し、A を終えて在庫になったロットで次の製品を選ぶ（DESIGN_NOTES 93）
    tooshi = lambda g, item: [(10, f"st:{g}:10", "IN", item, 1, None, None), (10, f"st:{g}:10", "OUT", item, None, 1, 0.99),  # noqa: E731
                              (10, f"st:{g}:20", "IN", item, 1, None, None), (10, f"st:{g}:20", "OUT", item, None, 1, 0.99)]
    I["bop:MID-111:v1"], _ = await bop("A", "i:A:MID-111:", 1, "APPROVED", [(10, "G-111A", "JP1", 2)], [],
                                       tooshi("G-111A", "i:A:MID-111:"))
    for g, item in (("G-111B", "i:A:FG-111X:"), ("G-111C", "i:A:FG-111Y:")):
        I["bop:" + item.split(":")[2] + ":v1"], _ = await bop(
            "A", item, 1, "APPROVED", [(10, g, "JP1", 2)], [],
            [(10, f"st:{g}:10", "IN", "i:A:MID-111:", 1, None, None), (10, f"st:{g}:10", "OUT", item, None, 1, 0.98),
             (10, f"st:{g}:20", "IN", item, 1, None, None), (10, f"st:{g}:20", "OUT", item, None, 1, 1)])
    # 検査規格
    for hj, item, p, items in [("A", "i:A:SEMI-2040:A", "GAIKAN", [(1, "外観（キズ・打痕）", None, None, "VISUAL"),
                                                                   (2, "膜厚（µm）", 3.0, 5.0, "VAR")]),
                               ("A", "i:A:SEMI-2040:B", "MAKUATSU", [(1, "膜厚（µm）", 2.5, 5.0, "VAR")]),
                               ("B", "i:B:TH-7310:A", "SAISHU", [(1, "導通", None, None, "ATTR"), (2, "外観", None, None, "VISUAL")])]:
        kid = await ins("M_KENSA_KIKAKU", {"houjin_id": I[hj], "hinmoku_id": I[item], "koutei_id": I[f"p:{hj}:{p}"],
                                           "han": 1, "joutai_kbn": "APPROVED", "nukitori_houshiki_kbn": "n=5 抜取"})
        for no, mei, lo, hi, hh in items:
            await ins("M_KENSA_KIKAKU_KOUMOKU", {"kensa_kikaku_id": kid, "koumoku_no": no, "kensa_koumoku_mei": mei,
                                                 "kagen": lo, "jougen": hi, "hantei_houshiki_kbn": hh})
    # 作業標準（デモで工程実績入力に出てくる品目×工程。前処理だけ版を2つ持つ）
    await seed_sagyou_hyoujun(db)
    # 採番範囲（拠点ごとに前もって割り当て。全社で重ならない）
    for k, hj, pre, a, b in [("JP1", "A", "JP1-", 4790000, 4899999), ("JP2", "A", "JP2-", 5100000, 5199999),
                             ("TH1", "B", "TH1-", 7100000, 7199999), ("KSHA", "A", "KS1-", 8100000, 8109999)]:
        I["sh:" + k] = await ins("M_SAIBAN_HANI", {"houjin_id": I[hj], "kyoten_id": I["k:" + k], "settoubu": pre,
                                                   "kaishi_no": a, "shuuryou_no": b, "tsugi_no": a, "joutai_kbn": "ACTIVE"})
    # 拠点カレンダー（2026-11〜12。土日は非稼働）
    rows = []
    for k, hj in (("JP1", "A"), ("JP2", "A"), ("TH1", "B"), ("KSHA", "A")):
        d = datetime(2026, 11, 1)
        while d < datetime(2027, 1, 1):
            rows.append((I[hj], I["k:" + k], d.date().isoformat(), 0 if d.weekday() >= 5 else 1))
            d += timedelta(days=1)
    t = MASTER_NICHIJI.astimezone(timezone.utc).isoformat()   # 登録日時も固定（DB の now() にしない）
    vals = ", ".join(f"({h}, {k}, DATE '{dd}', {f}, '{SEED}', '{t}', '{SEED}', '{SEED}', '{t}', '{SEED}')"
                     for h, k, dd, f in rows)
    await db.execute("INSERT INTO M_KYOTEN_CALENDAR (houjin_id, kyoten_id, hizuke, kadoubi_flg, tourokusha, touroku_nichiji, "
                     "touroku_shori, koushinsha, koushin_nichiji, koushin_shori) VALUES " + vals)
    # アラートルール
    await ins("M_ALERT_RULE", {"houjin_id": I["A"], "alert_rule_cd": "AL-TAIRYUU", "taishou_kbn": "STAGNATION",
                               "jouken": '{"hikaku": "HYOUJUN_LT"}', "tsuuchisaki": "leader-jp1", "yuukou_flg": 1})
    await ins("M_ALERT_RULE", {"houjin_id": I["A"], "alert_rule_cd": "AL-HORYUU", "taishou_kbn": "LONG_HOLD",
                               "jouken": '{"nissuu": 3}', "tsuuchisaki": "qc-jp", "yuukou_flg": 1})
    await ins("M_ALERT_RULE", {"houjin_id": I["A"], "alert_rule_cd": "AL-TANA", "taishou_kbn": "STOCK_DIFF",
                               "jouken": '{}', "tsuuchisaki": "logistics-jp", "yuukou_flg": 1})
    await ins("M_ALERT_RULE", {"houjin_id": I["A"], "alert_rule_cd": "AL-RENKEI", "taishou_kbn": "INTEG_ERROR",
                               "jouken": '{}', "tsuuchisaki": "admin-jp", "yuukou_flg": 1})
    await ins("M_ALERT_RULE", {"houjin_id": I["B"], "alert_rule_cd": "AL-TAIRYUU-TH", "taishou_kbn": "STAGNATION",
                               "jouken": '{"hikaku": "HYOUJUN_LT"}', "tsuuchisaki": "leader-th1", "yuukou_flg": 1})
    await seed_genka(db)
    await seed_juchu_master(db)
    await seed_seizou_shiji_master(db)
    await seed_kigen_master(db)
    await seed_souchi_master(db)
    await seed_kanban_master(db)
    return I


# 原価（DESIGN_NOTES 97・101）
# 仕入単価：(法人, 取引先コード, 品目コード, SUB1, 単位, 有効開始日, 単価（その単位あたり・法人の機能通貨）)
SHIIRE_TANKA = [
    ("A", "T-SUP01", "PL-MAT-11", "", "kg", "2026-04-01", "1200"),
    ("A", "T-SUP01", "PL-MAT-11", "", "kg", "2026-11-20", "1250"),     # 単価の改定（11/20 以後の受入から）
    ("A", "T-SUP01", "PL-MAT-12", "", "L", "2026-04-01", "2600"),
    ("A", "T-SUP01", "PL-MAT-14", "", "L", "2026-04-01", "1800"),
    ("A", "T-SUP01", "PL-MAT-20", "", "L", "2026-04-01", "3200"),
    ("A", "T-SUP01", "PL-MAT-31", "", "m", "2026-04-01", "45"),
    ("A", "T-SUP01", "PL-MAT-31", "", "巻", "2026-04-01", "4200"),     # 別の単位の単価（1巻＝100m）
    ("A", "T-SUP01", "FG-9100", "", "個", "2026-04-01", "300"),        # 受注のサンプル用の仕入品
    ("A", "T-B", "FG-7310-A", "", "個", "2026-04-01", "820"),          # グループ法人（タイ）からの製品
    ("A", "T-KSHA", "SEMI-2040", "B", "個", "2026-04-01", "95"),       # 外注先（有償支給の戻り）
    ("B", "T-THSUP", "TH-PIN-01", "", "個", "2026-04-01", "0.85"),
    ("B", "T-A", "TH-2040", "A", "個", "2026-04-01", "28.50"),         # グループ法人（日本）からのメッキ品
]
# 賃率：(拠点, 作業区, 有効開始日, 賃率（1時間あたり・法人の機能通貨）)。サンプルのすべての作業区
CHINRITSU = [
    ("JP1", "SM1", "2026-04-01", "3600"), ("JP1", "PL1", "2026-04-01", "4200"), ("JP1", "PL1", "2026-11-21", "4500"),
    ("JP1", "PL2", "2026-04-01", "4200"), ("JP2", "KK1", "2026-04-01", "3000"), ("KSHA", "LD1", "2026-04-01", "3300"),
    ("TH1", "AS1", "2026-04-01", "220"),
]
# 月次締め：(法人, 締めた利用者, 締めた日時)。どちらも 2026-10 を、履歴の最初の日（11/16）の朝、最初の受払より前に締めた。
# 日付をずらすと締めた月は「ずらした後の最初の受払の月の前月」に付け替わり、締めた日時はその月の初日より後になる（DESIGN_NOTES 210）
SHIME = [("A", "suzuki", jst(16, 7)), ("B", "admin", ict(16, 7))]
# ロール「原価」と権限、原価の担当（法人A）
GENKA_ROLE = ("GENKA", "原価")
GENKA_KENGEN = [("GENKA", "APPROVE"), ("ZAIKO", "READ"), ("TRACE", "READ")]
GENKA_USERS = [("suzuki", "鈴木", "A")]


async def seed_genka(db: Database, user: str = SEED) -> int:
    """原価のサンプル（仕入単価・賃率・ロール「原価」と担当の利用者）を入れる。コードで引き、無いもの・登録済みのものは飛ばす。
    サンプルの投入と、原価の表が無かった版の DB を移行するとき（migrate.UPGRADES）に使う。入れた行数を返す。"""
    n = 0

    async def ins(t, v):
        nonlocal n
        n += 1
        return await insert(db, t, v, user, SEED)

    for hj, tori, itm, s1, tani, bi, tanka in SHIIRE_TANKA:
        r = await one(db, """SELECT h.houjin_id, t.torihikisaki_id, i.hinmoku_id FROM M_HOUJIN h
                               JOIN M_TORIHIKISAKI t ON t.houjin_id = h.houjin_id AND t.torihikisaki_cd = $2 AND t.sakujo_flg = 0
                               JOIN M_HINMOKU i ON i.houjin_id = h.houjin_id AND i.itm_cd = $3 AND i.sub1 = $4 AND i.sub2 = ''
                                AND i.sub3 = '' AND i.sakujo_flg = 0
                              WHERE h.houjin_cd = $1""", [hj, tori, itm, s1])
        if not r or await one(db, "SELECT 1 AS x FROM M_SHIIRE_TANKA WHERE torihikisaki_id = $1 AND hinmoku_id = $2 AND tani = $3 "
                                  "AND tekiyou_kaishi_bi = $4::date AND sakujo_flg = 0",
                              [r["torihikisaki_id"], r["hinmoku_id"], tani, bi]):
            continue
        await ins("M_SHIIRE_TANKA", {"houjin_id": r["houjin_id"], "torihikisaki_id": r["torihikisaki_id"],
                                     "hinmoku_id": r["hinmoku_id"], "tani": tani, "tekiyou_kaishi_bi": bi, "tanka": tanka})
    for kyoten, ku, bi, cr in CHINRITSU:
        r = await one(db, """SELECT k.houjin_id, k.kyoten_id, s.sagyouku_id FROM M_KYOTEN k
                               JOIN M_SAGYOUKU s ON s.kyoten_id = k.kyoten_id AND s.sagyouku_cd = $2 AND s.sakujo_flg = 0
                              WHERE k.kyoten_cd = $1 AND k.sakujo_flg = 0""", [kyoten, ku])
        if not r or await one(db, "SELECT 1 AS x FROM M_CHINRITSU WHERE kyoten_id = $1 AND sagyouku_id = $2 "
                                  "AND tekiyou_kaishi_bi = $3::date AND sakujo_flg = 0", [r["kyoten_id"], r["sagyouku_id"], bi]):
            continue
        await ins("M_CHINRITSU", {"houjin_id": r["houjin_id"], "kyoten_id": r["kyoten_id"], "sagyouku_id": r["sagyouku_id"],
                                  "tekiyou_kaishi_bi": bi, "chinritsu": cr})
    if not await one(db, "SELECT 1 AS x FROM M_HOUJIN WHERE sakujo_flg = 0"):
        return n
    role = await one(db, "SELECT role_id FROM M_ROLE WHERE role_cd = $1 AND sakujo_flg = 0", [GENKA_ROLE[0]])
    role_id = role["role_id"] if role else await ins("M_ROLE", {"role_cd": GENKA_ROLE[0], "role_mei": GENKA_ROLE[1]})
    for kinou, kg in GENKA_KENGEN:
        if not await one(db, "SELECT 1 AS x FROM M_ROLE_KENGEN WHERE role_id = $1 AND kinou_cd = $2 AND sakujo_flg = 0",
                         [role_id, kinou]):
            await ins("M_ROLE_KENGEN", {"role_id": role_id, "kinou_cd": kinou, "kengen_kbn": kg})
    for login, mei, hj in GENKA_USERS:
        h = await one(db, "SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = $1 AND sakujo_flg = 0", [hj])
        if not h or await one(db, "SELECT 1 AS x FROM M_USER WHERE login_id = $1 AND sakujo_flg = 0", [login]):
            continue
        uid = await ins("M_USER", {"login_id": login, "hyouji_mei": mei, "houjin_id": h["houjin_id"],
                                   "hyouji_gengo_cd": "ja", "joutai_kbn": "ACTIVE"})
        await ins("M_USER_ROLE", {"user_id": uid, "role_id": role_id, "houjin_id": h["houjin_id"], "kyoten_id": None})
    return n


# 受注（DESIGN_NOTES 120〜）
# 販売単価：(法人, 取引先コード, 品目コード, SUB1, 単位, 有効開始日, 単価（その単位あたり・法人の機能通貨）)
HANBAI_TANKA = [
    ("A", "T-CUST01", "FG-9100", "", "個", "2026-04-01", "450"),
    ("A", "T-CUST01", "FG-9100", "", "個", "2026-12-01", "480"),       # 単価の改定（12/1 以後の受注から）
    ("A", "T-CUST01", "FG-7310-A", "", "個", "2026-04-01", "1500"),
    ("A", "T-CUST01", "SEMI-2040", "B", "個", "2026-04-01", "120"),
    ("A", "T-B", "FG-7310-A", "", "個", "2026-04-01", "1100"),          # グループ法人（タイ）向け
    ("B", "T-THCUST", "TH-7310", "A", "個", "2026-04-01", "45.00"),
]
# ロール「営業」と権限、営業の担当（法人A）
EIGYOU_ROLE = ("EIGYOU", "営業")
EIGYOU_KENGEN = [("JUCHU", "WRITE"), ("ZAIKO", "READ"), ("TRACE", "READ")]
EIGYOU_USERS = [("watanabe", "渡辺", "A")]
# 受注のアラート条件：(法人, ルールコード, 対象, 条件, 通知先)
JUCHU_ALERT = [("A", "AL-NOUKI", "NOUKI_OKURE", "{}", "eigyou-jp"),
               ("A", "AL-HIKIATE", "HIKIATE_FUSOKU", '{"nissuu": 3}', "eigyou-jp"),
               ("A", "AL-HIKIATE-KAIJO", "HIKIATE_KAIJO", "{}", "eigyou-jp")]


async def seed_juchu_master(db: Database, user: str = SEED) -> int:
    """受注のマスタのサンプル（販売単価・ロール「営業」と担当・受注のアラート条件）を入れる。コードで引き、無いもの・登録済みの
    ものは飛ばす。サンプルの投入と、受注の表が無かった版の DB を移行するとき（migrate.UPGRADES）に使う。入れた行数を返す。"""
    n = 0

    async def ins(t, v):
        nonlocal n
        n += 1
        return await insert(db, t, v, user, SEED)

    for hj, tori, itm, s1, tani, bi, tanka in HANBAI_TANKA:
        r = await one(db, """SELECT h.houjin_id, t.torihikisaki_id, i.hinmoku_id FROM M_HOUJIN h
                               JOIN M_TORIHIKISAKI t ON t.houjin_id = h.houjin_id AND t.torihikisaki_cd = $2 AND t.sakujo_flg = 0
                               JOIN M_HINMOKU i ON i.houjin_id = h.houjin_id AND i.itm_cd = $3 AND i.sub1 = $4 AND i.sub2 = ''
                                AND i.sub3 = '' AND i.sakujo_flg = 0
                              WHERE h.houjin_cd = $1""", [hj, tori, itm, s1])
        if not r or await one(db, "SELECT 1 AS x FROM M_HANBAI_TANKA WHERE torihikisaki_id = $1 AND hinmoku_id = $2 AND tani = $3 "
                                  "AND tekiyou_kaishi_bi = $4::date AND sakujo_flg = 0",
                              [r["torihikisaki_id"], r["hinmoku_id"], tani, bi]):
            continue
        await ins("M_HANBAI_TANKA", {"houjin_id": r["houjin_id"], "torihikisaki_id": r["torihikisaki_id"],
                                     "hinmoku_id": r["hinmoku_id"], "tani": tani, "tekiyou_kaishi_bi": bi, "tanka": tanka})
    if not await one(db, "SELECT 1 AS x FROM M_HOUJIN WHERE sakujo_flg = 0"):
        return n
    role = await one(db, "SELECT role_id FROM M_ROLE WHERE role_cd = $1 AND sakujo_flg = 0", [EIGYOU_ROLE[0]])
    role_id = role["role_id"] if role else await ins("M_ROLE", {"role_cd": EIGYOU_ROLE[0], "role_mei": EIGYOU_ROLE[1]})
    for kinou, kg in EIGYOU_KENGEN:
        if not await one(db, "SELECT 1 AS x FROM M_ROLE_KENGEN WHERE role_id = $1 AND kinou_cd = $2 AND sakujo_flg = 0",
                         [role_id, kinou]):
            await ins("M_ROLE_KENGEN", {"role_id": role_id, "kinou_cd": kinou, "kengen_kbn": kg})
    for login, mei, hj in EIGYOU_USERS:
        h = await one(db, "SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = $1 AND sakujo_flg = 0", [hj])
        if not h or await one(db, "SELECT 1 AS x FROM M_USER WHERE login_id = $1 AND sakujo_flg = 0", [login]):
            continue
        uid = await ins("M_USER", {"login_id": login, "hyouji_mei": mei, "houjin_id": h["houjin_id"],
                                   "hyouji_gengo_cd": "ja", "joutai_kbn": "ACTIVE"})
        await ins("M_USER_ROLE", {"user_id": uid, "role_id": role_id, "houjin_id": h["houjin_id"], "kyoten_id": None})
    for hj, cd, kbn, jouken, saki in JUCHU_ALERT:
        h = await one(db, "SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = $1 AND sakujo_flg = 0", [hj])
        if not h or await one(db, "SELECT 1 AS x FROM M_ALERT_RULE WHERE alert_rule_cd = $1 AND sakujo_flg = 0", [cd]):
            continue
        await ins("M_ALERT_RULE", {"houjin_id": h["houjin_id"], "alert_rule_cd": cd, "taishou_kbn": kbn, "jouken": jouken,
                                   "tsuuchisaki": saki, "yuukou_flg": 1})
    return n


# 製造指示（DESIGN_NOTES 161〜）。機能 SEIZOU_SHIJI の権限：(ロール, 強さ)。班長が登録、作業者・営業は参照（DESIGN_NOTES 167）
SEIZOU_KENGEN = [("LEADER", "WRITE"), ("OPERATOR", "READ"), ("EIGYOU", "READ")]
# 製造指示のアラート条件：(法人, ルールコード, 対象, 条件, 通知先)
SEIZOU_ALERT = [("A", "AL-SEIZOU", "SEIZOU_OKURE", "{}", "leader-jp1")]


async def seed_seizou_shiji_master(db: Database, user: str = SEED) -> int:
    """製造指示の権限（M_ROLE_KENGEN）とアラート条件を入れる。コードで引き、無いもの・登録済みのものは飛ばす。
    サンプルの投入と、製造指示の表が無かった版の DB を移行するとき（migrate.UPGRADES）に使う。入れた行数を返す。"""
    n = 0
    for role_cd, kg in SEIZOU_KENGEN:
        r = await one(db, "SELECT role_id FROM M_ROLE WHERE role_cd = $1 AND sakujo_flg = 0", [role_cd])
        if not r or await one(db, "SELECT 1 AS x FROM M_ROLE_KENGEN WHERE role_id = $1 AND kinou_cd = 'SEIZOU_SHIJI' "
                                  "AND sakujo_flg = 0", [r["role_id"]]):
            continue
        await insert(db, "M_ROLE_KENGEN", {"role_id": r["role_id"], "kinou_cd": "SEIZOU_SHIJI", "kengen_kbn": kg}, user, SEED)
        n += 1
    for hj, cd, kbn, jouken, saki in SEIZOU_ALERT:
        h = await one(db, "SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = $1 AND sakujo_flg = 0", [hj])
        if not h or await one(db, "SELECT 1 AS x FROM M_ALERT_RULE WHERE alert_rule_cd = $1 AND sakujo_flg = 0", [cd]):
            continue
        await insert(db, "M_ALERT_RULE", {"houjin_id": h["houjin_id"], "alert_rule_cd": cd, "taishou_kbn": kbn,
                                          "jouken": jouken, "tsuuchisaki": saki, "yuukou_flg": 1}, user, SEED)
        n += 1
    return n


# 使用期限のアラート条件：(法人, ルールコード, 対象, 条件, 通知先)（DESIGN_NOTES 174）
KIGEN_ALERT = [("A", "AL-KIGEN-GIRE", "KIGEN_GIRE", "{}", "qc-jp"),
               ("A", "AL-KIGEN-MAJIKA", "KIGEN_MAJIKA", '{"nissuu": 30}', "qc-jp")]


async def seed_kigen_master(db: Database, user: str = SEED) -> int:
    """使用期限のアラート条件を入れる。登録済み・法人の無いものは飛ばす。サンプルの投入と、使用期限の履歴の表が無かった版の
    DB を移行するとき（migrate.UPGRADES）に使う。入れた行数を返す。"""
    n = 0
    for hj, cd, kbn, jouken, saki in KIGEN_ALERT:
        h = await one(db, "SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = $1 AND sakujo_flg = 0", [hj])
        if not h or await one(db, "SELECT 1 AS x FROM M_ALERT_RULE WHERE alert_rule_cd = $1 AND sakujo_flg = 0", [cd]):
            continue
        await insert(db, "M_ALERT_RULE", {"houjin_id": h["houjin_id"], "alert_rule_cd": cd, "taishou_kbn": kbn,
                                          "jouken": jouken, "tsuuchisaki": saki, "yuukou_flg": 1}, user, SEED)
        n += 1
    return n


# 設備（DESIGN_NOTES 178〜）。機能 SOUCHI の権限：(ロール, 強さ)。班長が状態を変え、作業者・品質は参照（DESIGN_NOTES 182）
SOUCHI_KENGEN = [("LEADER", "WRITE"), ("OPERATOR", "READ"), ("QC", "READ")]
# 装置の長い停止のアラート条件：(法人, ルールコード, 対象, 条件, 通知先)（DESIGN_NOTES 183）
SOUCHI_ALERT = [("A", "AL-SOUCHI", "SOUCHI_TEISHI", '{"jikan": 2}', "leader-jp1")]


async def seed_souchi_master(db: Database, user: str = SEED) -> int:
    """設備の権限（M_ROLE_KENGEN）と装置の長い停止のアラート条件を入れる。コードで引き、無いもの・登録済みのものは飛ばす。
    サンプルの投入と、装置状態履歴の表が無かった版の DB を移行するとき（migrate.UPGRADES）に使う。入れた行数を返す。"""
    n = 0
    for role_cd, kg in SOUCHI_KENGEN:
        r = await one(db, "SELECT role_id FROM M_ROLE WHERE role_cd = $1 AND sakujo_flg = 0", [role_cd])
        if not r or await one(db, "SELECT 1 AS x FROM M_ROLE_KENGEN WHERE role_id = $1 AND kinou_cd = 'SOUCHI' "
                                  "AND sakujo_flg = 0", [r["role_id"]]):
            continue
        await insert(db, "M_ROLE_KENGEN", {"role_id": r["role_id"], "kinou_cd": "SOUCHI", "kengen_kbn": kg}, user, SEED)
        n += 1
    for hj, cd, kbn, jouken, saki in SOUCHI_ALERT:
        h = await one(db, "SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = $1 AND sakujo_flg = 0", [hj])
        if not h or await one(db, "SELECT 1 AS x FROM M_ALERT_RULE WHERE alert_rule_cd = $1 AND sakujo_flg = 0", [cd]):
            continue
        await insert(db, "M_ALERT_RULE", {"houjin_id": h["houjin_id"], "alert_rule_cd": cd, "taishou_kbn": kbn,
                                          "jouken": jouken, "tsuuchisaki": saki, "yuukou_flg": 1}, user, SEED)
        n += 1
    return n


# かんばん（DESIGN_NOTES 190〜）。機能 KANBAN の権限：(ロール, 強さ)。班長が設定、作業者は参照（DESIGN_NOTES 195）
KANBAN_KENGEN = [("LEADER", "WRITE"), ("OPERATOR", "READ")]
# かんばんのアラート条件：(法人, ルールコード, 対象, 条件, 通知先)
KANBAN_ALERT = [("A", "AL-KANBAN", "KANBAN_KIRE", "{}", "leader-jp1")]
# かんばんの設定（DESIGN_NOTES 196）：(拠点, 対象品目, 枚数, 収容数, 発行数量, 発行する品目, 備考)
KANBAN = [("JP1", "i:A:MID-111:", 5, 100, 100, None, "プレス後の置き場"),
          ("JP1", "i:A:LF-PC:", 2, 5000, 1, "i:A:LF-HOOP:", "打抜き後の置き場。フープ1本で約5000個"),
          ("JP1", "i:A:FG-111Y:", 1, 120, 120, "i:A:MID-111:", None)]


async def seed_kanban_master(db: Database, user: str = SEED) -> int:
    """かんばんの権限（M_ROLE_KENGEN）とアラート条件を入れる。コードで引き、無いもの・登録済みのものは飛ばす。
    サンプルの投入と、かんばんの表が無かった版の DB を移行するとき（migrate.UPGRADES）に使う。かんばんの設定は入れない
    （サンプルは _demo_kanban で入れる）。入れた行数を返す。"""
    n = 0
    for role_cd, kg in KANBAN_KENGEN:
        r = await one(db, "SELECT role_id FROM M_ROLE WHERE role_cd = $1 AND sakujo_flg = 0", [role_cd])
        if not r or await one(db, "SELECT 1 AS x FROM M_ROLE_KENGEN WHERE role_id = $1 AND kinou_cd = 'KANBAN' "
                                  "AND sakujo_flg = 0", [r["role_id"]]):
            continue
        await insert(db, "M_ROLE_KENGEN", {"role_id": r["role_id"], "kinou_cd": "KANBAN", "kengen_kbn": kg}, user, SEED)
        n += 1
    for hj, cd, kbn, jouken, saki in KANBAN_ALERT:
        h = await one(db, "SELECT houjin_id FROM M_HOUJIN WHERE houjin_cd = $1 AND sakujo_flg = 0", [hj])
        if not h or await one(db, "SELECT 1 AS x FROM M_ALERT_RULE WHERE alert_rule_cd = $1 AND sakujo_flg = 0", [cd]):
            continue
        await insert(db, "M_ALERT_RULE", {"houjin_id": h["houjin_id"], "alert_rule_cd": cd, "taishou_kbn": kbn,
                                          "jouken": jouken, "tsuuchisaki": saki, "yuukou_flg": 1}, user, SEED)
        n += 1
    return n


async def _demo_souchi(db: Database, at) -> None:
    """装置の状態の履歴のサンプル（DESIGN_NOTES 184）。全装置は 11/1 から稼働の記録で始め、停止・復旧を理由の違う形で入れる。
    今止まっているのは JP2 の膜厚計 MT-10-01（故障）と、保全中のめっき槽 PL-300-08（定期保全）。テスト・画面の確認が着手に使う
    装置（CL-120-01・02、PL-300-07、AS-50-01）は今は稼働。サンプルの作業の時間とは重ねない（作業中の中断を起こさない）。"""
    from genpin.services import souchi
    await at(jst(1, 8))
    for r in await db.query("SELECT souchi_id FROM M_SOUCHI WHERE sakujo_flg = 0 ORDER BY souchi_id"):
        await souchi.hajime(db, SEED, SEED, r["souchi_id"])
    for kyoten, cd, t, joutai, riyuu, bikou, user in [
            ("JP1", "CL-120-01", jst(18, 15), "STOP", "KOSHOU", "金型の温度が上がらない（ヒーターの断線）", "nakamura"),
            ("JP1", "CL-120-01", jst(18, 15, 45), "RUN", None, "ヒーターを交換", "nakamura"),
            ("JP1", "CL-120-01", jst(20, 16), "MAINT", "TEIKI_HOZEN", "月次点検", "nakamura"),
            ("JP1", "CL-120-01", jst(20, 17, 30), "RUN", None, None, "nakamura"),
            ("JP1", "CL-120-02", jst(21, 10), "STOP", "DANDORI", "金型の交換", "nakamura"),
            ("JP1", "CL-120-02", jst(21, 10, 30), "RUN", None, None, "nakamura"),
            ("JP1", "CL-120-02", jst(25, 14), "STOP", "ZAIRYOU_MACHI", "樹脂の補充待ち", "nakamura"),
            ("JP1", "CL-120-02", jst(25, 15, 10), "RUN", None, None, "nakamura"),
            ("JP1", "PL-300-07", jst(22, 10), "STOP", "KOSHOU", "ヒーターの警報", "nakamura"),
            ("JP1", "PL-300-07", jst(22, 11, 20), "RUN", None, "警報の原因（センサーの汚れ）を清掃", "nakamura"),
            ("JP1", "PL-300-07", jst(26, 13), "STOP", "HINSHITSU", "めっき液の濃度の確認", "nakamura"),
            ("JP1", "PL-300-07", jst(26, 13, 40), "RUN", None, None, "nakamura"),
            ("JP1", "PL-300-08", jst(24, 17), "MAINT", "TEIKI_HOZEN", "めっき液の入れ替えと槽の点検", "nakamura"),
            ("TH1", "AS-50-01", ict(21, 14), "STOP", "SONOTA", "構内の電気設備の点検で停電", "somchai"),
            ("TH1", "AS-50-01", ict(21, 14, 25), "RUN", None, None, "somchai"),
            ("JP2", "MT-10-01", jst(27, 8, 10), "STOP", "KOSHOU", "表示が出ない。メーカーに修理を依頼", "nakamura")]:
        await at(t)
        await souchi.joutai_henkou(db, user, kyoten, cd, joutai, riyuu, bikou)


# 作業標準：(法人, 品目コード, SUB1, 工程コード, 版, 標準作業時間（分）, 注意事項, [(手順番号, 手順の内容, 管理のポイント)])
SAGYOU_HYOUJUN = [
    ("A", "SEMI-2030", "", "SEIKEI", 1, 45, "金型を替えた直後は、初品の確認が済むまで量産に入らない", [
        (1, "成形条件（射出圧・保圧時間・金型温度）を条件表と照合する", "条件表の版が最新であること"),
        (2, "初品3個の外観と寸法を確認する", "バリ・ショート・ヒケが無いこと"),
        (3, "成形品をトレイに並べて収める", "1トレイ100個。数量はトレイ数で確かめる")]),
    ("A", "SEMI-2030", "", "MAESHORI", 1, 25, "酸洗槽の濃度は始業時に記録する", [
        (1, "脱脂槽に5分浸ける", None),
        (2, "酸洗槽に2分浸ける", None),
        (3, "水洗して乾燥する", None)]),
    ("A", "SEMI-2030", "", "MAESHORI", 2, 30, "酸洗槽の濃度は始業時に記録する。保護具（ゴーグル・手袋）を着ける", [
        (1, "脱脂槽に6分浸ける", "液温 50±5℃"),
        (2, "2段で水洗する", "2段目の導電率が規定以下"),
        (3, "酸洗槽に2分浸ける", "浸け過ぎると表面が荒れる"),
        (4, "水洗して乾燥する", "水滴が残っていないこと")]),
    ("A", "SEMI-2030", "", "MEKKI", 1, 90, "光沢剤は PL-MAT-20 を使う（旧仕様の PL-MAT-12 は使わない）", [
        (1, "めっき材・光沢剤・添加剤・マスキング材の現品票をスキャンする", "不足が出たら補充してから開始"),
        (2, "治具に掛ける", "1治具50個。接点に汚れが無いこと"),
        (3, "電流密度と時間を設定してめっきする", "膜厚の狙い 4.0µm"),
        (4, "水洗・乾燥の後、膜厚を5点測ってランクに分ける", "3.0〜5.0µm＝A、2.5〜3.0µm＝B、2.5µm未満＝不良")]),
    ("A", "SEMI-2040", "A", "GAIKAN", 1, 30, "限度見本は検査台の見本棚の最新のものを使う", [
        (1, "拡大鏡でキズ・打痕・変色を見る", "限度見本と比べる"),
        (2, "n=5 を抜き取って膜厚を測り、検査結果に入れる", "3.0〜5.0µm"),
        (3, "不良は理由ごとに分けて不良品箱に入れる", "理由ごとの数を不良に入れる")]),
    ("A", "SEMI-2040", "B", "GAIKAN", 1, 30, "限度見本は検査台の見本棚の最新のものを使う", [
        (1, "拡大鏡でキズ・打痕・変色を見る", "限度見本と比べる"),
        (2, "不良は理由ごとに分けて不良品箱に入れる", "理由ごとの数を不良に入れる")]),
    ("A", "SEMI-2040", "B", "MAKUATSU", 1, 20, None, [
        (1, "蛍光X線膜厚計を校正片で確かめる", "校正値との差 ±0.1µm 以内"),
        (2, "1ロットにつき10点を測る", "2.5µm 未満は不良")]),
    ("A", "SEMI-2040", "A", "KONPOU", 1, 20, None, [
        (1, "100個ずつ帯電防止袋に入れる", "計数器で数を確かめる"),
        (2, "箱に詰め、現品票を貼る", "現品票の番号と箱ラベルが一致すること")]),
    ("A", "SEMI-2040", "B", "KONPOU", 1, 20, "ランクBの箱には黄色のラベルを貼る", [
        (1, "100個ずつ帯電防止袋に入れる", "計数器で数を確かめる"),
        (2, "箱に詰め、現品票と黄色のラベルを貼る", "現品票の番号と箱ラベルが一致すること")]),
    ("A", "SEMI-2040", "A", "LEAD", 1, 60, "支給品なので、加工数と不良数は返送のときに必ず書く", [
        (1, "支給品の数と現品票を照合する", "違うときは受け取らずに連絡する"),
        (2, "リードを曲げる", "曲げ角度 90±1°"),
        (3, "曲げた後のリードを抜き取りで測る", "n=5")]),
    ("A", "LF-HOOP", "", "UCHINUKI", 1, 40, "金型の刃先は 50 フープごとに点検する", [
        (1, "フープを送り装置に掛ける", "送りピッチを確かめる"),
        (2, "打ち抜いて個片にする", "1フープ＝5000個"),
        (3, "個片の端のバリを見る", "バリ 0.05mm 以下")]),
    ("B", "TH-2040", "A", "KUMITATE", 1, 50, "リードピンは TH-PIN-01 を1個あたり2本使う", [
        (1, "リードピンの現品票をスキャンする", "必要数が足りていること"),
        (2, "リードピンを圧入する", "圧入荷重を記録する"),
        (3, "組み立てた後の外観を見る", "ピンの曲がり・浮きが無いこと")]),
    ("B", "TH-7310", "A", "SAISHU", 1, 25, None, [
        (1, "導通を検査する", "全数"),
        (2, "外観を見る", "限度見本と比べる")]),
    ("B", "TH-7310", "A", "KONPOU", 1, 20, None, [
        (1, "50個ずつトレイに並べる", "向きを揃える"),
        (2, "箱に詰め、現品票を貼る", "現品票の番号と箱ラベルが一致すること")]),
]


async def seed_sagyou_hyoujun(db: Database, user: str = SEED) -> int:
    """SAGYOU_HYOUJUN を M_SAGYOU_HYOUJUN（と手順）に入れる。品目・工程はコードで引き、無いもの・登録済みの版は飛ばす。
    サンプルの投入と、作業標準の表が無かった版の DB を移行するとき（migrate.UPGRADES）に使う。入れた件数を返す。
    状態は品目×工程の最新の版を承認済、それより古い版を廃止にする（DESIGN_NOTES 220）。"""
    n = 0
    saishin: dict = {}
    for hj, itm, s1, kcd, han, *_ in SAGYOU_HYOUJUN:
        saishin[(hj, itm, s1, kcd)] = max(han, saishin.get((hj, itm, s1, kcd), 0))
    for hj, itm, s1, kcd, han, fun, chuui, tejun in SAGYOU_HYOUJUN:
        r = await one(db, """SELECT i.houjin_id, i.hinmoku_id, p.koutei_id FROM M_HINMOKU i
                               JOIN M_HOUJIN h ON h.houjin_id = i.houjin_id
                               JOIN M_KOUTEI p ON p.houjin_id = i.houjin_id AND p.koutei_cd = $4 AND p.sakujo_flg = 0
                              WHERE h.houjin_cd = $1 AND i.itm_cd = $2 AND i.sub1 = $3 AND i.sub2 = '' AND i.sub3 = ''
                                AND i.sakujo_flg = 0""", [hj, itm, s1, kcd])
        if not r or await one(db, "SELECT 1 AS x FROM M_SAGYOU_HYOUJUN WHERE hinmoku_id = $1 AND koutei_id = $2 AND han = $3 "
                                  "AND sakujo_flg = 0", [r["hinmoku_id"], r["koutei_id"], han]):
            continue
        sid = await insert(db, "M_SAGYOU_HYOUJUN", {
            "houjin_id": r["houjin_id"], "hinmoku_id": r["hinmoku_id"], "koutei_id": r["koutei_id"], "han": han,
            "joutai_kbn": "APPROVED" if han == saishin[(hj, itm, s1, kcd)] else "OBSOLETE", "hyoujun_jikan_fun": fun, "chuui_jikou": chuui,
            "bunsho_sanshou": f"\\\\fs01\\standards\\WS-{itm}{('-' + s1) if s1 else ''}-{kcd}-{han}"}, user, SEED)
        for no, naiyou, point in tejun:
            await insert(db, "M_SAGYOU_HYOUJUN_TEJUN", {"sagyou_hyoujun_id": sid, "tejun_no": no, "tejun_naiyou": naiyou,
                                                        "kanri_point": point}, user, SEED)
        n += 1
    return n


async def _set_tsugi(db: Database, I: _Ids, kyoten: str, n: int) -> None:
    await update(db, "M_SAIBAN_HANI", I["sh:" + kyoten], {"tsugi_no": n}, SEED, SEED)


async def _history(db: Database, I: _Ids) -> None:
    from genpin.services import genpinhyo, idou, koutei_jisseki as kj, lot_henkan

    async def at(t):
        set_clock(t)

    # ---- 月次締め：サンプルの時計の前月（2026-10）まで締めた状態にする（10月は取引が無いので空の締め。DESIGN_NOTES 117） ----
    from genpin.services import genka_keisan
    for hj, user, t in SHIME:
        await at(t)
        await genka_keisan.getsuji_shime(db, user, hj, "2026-10")

    # ---- 部材の受入（仕入先から） ----
    async def recv(no, item, qty, t, kyoten="JP1", lotno=None, sup="T-SUP01", tanka=None, seizou_bi=None, kigen=None):
        await at(t)
        return await idou.ukeire(db, "ito", kyoten_cd=kyoten, ukeiremoto_kbn="SUPPLIER", hinmoku_id=I[item], suuryou=qty,
                                 torihikisaki_cd=sup, shiiresaki_lot_no=lotno, genpinhyo_no=no, hokan_basho_cd="SHELF",
                                 tanka=tanka, seizou_bi=seizou_bi, shiyou_kigen_bi=kigen)

    for no, item, qty, sl in [("JP1-0004790300", "i:A:PL-MAT-11:", 50, "MK-2611-001"),
                              ("JP1-0004790350", "i:A:PL-MAT-14:", 20, "TK-2611-014"),
                              ("JP1-0004790450", "i:A:PL-MAT-20:", 10, "KZ-2611-020"),
                              ("JP1-0004790250", "i:A:PL-MAT-31:", 500, "MS-2611-031"),
                              ("JP1-0004790301", "i:A:PL-MAT-11:", 25, "MK-2611-002"),
                              ("JP1-0004790355", "i:A:PL-MAT-14:", "0.60", "TK-2610-998"),
                              ("JP1-0004790356", "i:A:PL-MAT-14:", 5, "TK-2611-015"),
                              ("JP1-0004790461", "i:A:PL-MAT-20:", 2, "KZ-2611-021"),
                              ("JP1-0004790268", "i:A:PL-MAT-31:", 100, "MS-2611-032"),
                              ("JP1-0004790455", "i:A:PL-MAT-12:", 2, "KZ-2609-112"),
                              ("JP1-0004790470", "i:A:PL-MAT-20:", 2, "KZ-2611-022")]:
        # 光沢剤（旧仕様）だけは受入で単価を入れた例（マスタの 2600 ではなく 2650）。製造日・使用期限も仕入先の表示を入れた
        # 例で、期限 2026-11-20 を過ぎた期限切れのロットになる（DESIGN_NOTES 170）
        old = no == "JP1-0004790455"
        await recv(no, item, qty, jst(16, 9), lotno=sl, tanka="2650" if old else None,
                   seizou_bi="2026-05-20" if old else None, kigen="2026-11-20" if old else None)
    # 使用期限間近の例：光沢剤（旧仕様）をもう1ロット。期限＝基準日の10日後（基準日の時点で「期限間近」〈既定 30 日以内〉。
    # 日付をずらしても、最初に開いた日から 4〜10 日先になる。工程では使わない品目なので、ほかのサンプル・テストに触れない。
    # DESIGN_NOTES 211）
    kigen = KIJUN_BI + timedelta(days=10)
    await recv("JP1-0004790456", "i:A:PL-MAT-12:", 3, jst(16, 9), lotno="KZ-2606-113",
               seizou_bi=(kigen - timedelta(days=YUUKOU_NISSUU[("A", "PL-MAT-12", "")])).isoformat(), kigen=kigen.isoformat())
    await recv("TH1-0007100001", "i:B:TH-PIN-01:", 5000, ict(16, 9), kyoten="TH1", sup="T-THSUP")
    await at(jst(16, 10))
    await kj.horyuu(db, "yamada", "JP1-0004790470", "INVEST", "成分の確認")

    hist_mat = ["JP1-0004790300", "JP1-0004790350", "JP1-0004790450", "JP1-0004790250"]

    async def step(no, kyoten, worker, t0, t1, *, souchi=None, ryouhin=None, rank=None, furyou=None, sagyouku=None,
                   user="nakamura", mats=None):
        await at(t0)
        j = await kj.kaishi(db, user, genpinhyo_no=no, kyoten_cd=kyoten, sagyousha_cd=worker, souchi_cd=souchi,
                            sagyouku_cd=sagyouku)
        y = await kj.lot_yomikomi(db, no, kyoten)
        for b in y["buzai"]:
            for m in (mats or hist_mat):
                ml = await one(db, "SELECT hinmoku_id FROM T_LOT WHERE genpinhyo_no = $1", [m])
                if ml["hinmoku_id"] == b["hinmoku_id"]:
                    await kj.buzai_scan(db, user, j["koutei_jisseki_id"], m, sagyousha_cd=worker)
        await at(t1)
        # 作業した本人として記録する（加わっていない作業者の記録は止まる。DESIGN_NOTES 231）
        return await kj.kanryou(db, user, j["koutei_jisseki_id"], ryouhin_suu=ryouhin, rank_suu=rank, furyou=furyou,
                                sagyousha_cd=worker)

    async def issue(no, bop, qty, t, gaibu=None, shiji=None):
        await at(t)
        return await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=I[bop], hinmoku_id=I["i:A:SEMI-2030:"], suuryou=qty,
                                      kyoten_cd="JP1", genpinhyo_no=no, gaibu_shiji_no=gaibu,
                                      seizou_shiji_no=MO.get(shiji) if shiji else None)

    async def move(no, saki, t0, t1=None, user="ito", bin_no=None):
        await at(t0)
        r = await idou.idou_shuppatsu(db, user, no, saki, bin_no=bin_no, idou_saki_hokan_basho_cd="WIP")
        if t1:
            await at(t1)
            await idou.idou_touchaku(db, user, r["idou_denpyou_no"])
        return r

    FG, SEMI = "bop:FG-7310-A:v3", "bop:SEMI-2040:v2"
    # ---- 製造指示（DESIGN_NOTES 168）。発行より前に登録し、発行で紐づける ----
    MO = await _demo_seizou_shiji(db, I, at)
    # ---- 装置の状態の履歴（DESIGN_NOTES 184）。作業を着手する前に入れる（止めても中断にする作業が無いように） ----
    await _demo_souchi(db, at)
    # ---- H1：1770（FG v3, 600）→ ランクA 1777 はK社でリード加工 → タイへ出荷 → タイで組立 → 製品を日本へ ----
    await issue("JP1-0004821770", FG, 600, jst(17, 8), gaibu="PO-26-11-0101")
    await step("JP1-0004821770", "JP1", "S1003", jst(17, 8, 30), jst(17, 10, 30), souchi="CL-120-01", ryouhin=600,
               sagyouku="SM1")
    await _set_tsugi(db, I, "JP1", 4821771)
    await step("JP1-0004821770", "JP1", "S1001", jst(18, 9), jst(18, 10), ryouhin=590, furyou={"DAKON": 10}, sagyouku="PL1",
               user="takahashi")
    await _set_tsugi(db, I, "JP1", 4821777)
    await step("JP1-0004821770", "JP1", "S1001", jst(19, 9), jst(19, 11), souchi="PL-300-07",
               rank={"A": 300, "B": 170}, furyou={"MAKUATSU": 80, "MURA": 40}, sagyouku="PL1", user="takahashi")
    # 1777 A 300：第二工場 → 外観検査・梱包 → K社（無償支給）→ リード加工 → 第二工場へ戻り → タイへ出荷
    await move("JP1-0004821777", "JP2", jst(19, 13), jst(19, 15), bin_no="B-1119-2")
    await step("JP1-0004821777", "JP2", "S1004", jst(20, 9), jst(20, 10), ryouhin=300, user="tanaka", sagyouku="KK1")
    await at(jst(20, 10, 5))
    await kj.kensa_kekka_touroku(db, "yamada", "JP1-0004821777", "GAIKAN", "PASS", nukitori_suu=5,
                                 meisai=[{"koumoku_no": 1, "hantei_kbn": "OK"},
                                         {"koumoku_no": 2, "sokuteichi": "3.8", "hantei_kbn": "OK"}])
    await step("JP1-0004821777", "JP2", "S1004", jst(20, 10, 30), jst(20, 11), ryouhin=300, user="tanaka", sagyouku="KK1")
    await move("JP1-0004821777", "KSHA", jst(20, 13), jst(20, 16), bin_no="K-1120-1")
    await step("JP1-0004821777", "KSHA", "S1005", jst(21, 9), jst(21, 12), ryouhin=300, user="kimura", sagyouku="LD1")
    await move("JP1-0004821777", "JP2", jst(23, 9), jst(23, 12), bin_no="K-1123-1")
    await at(jst(24, 10))
    sh = await idou.shukka(db, "ito", kyoten_cd="JP2", shukkasaki_kbn="GROUP", aite_houjin_cd="B",
                           meisai=[{"genpinhyo_no": "JP1-0004821777"}], gaibu_denpyou_no="TH-PO-26-0456")
    await at(ict(25, 9))
    rc = await idou.ukeire(db, "somchai", kyoten_cd="TH1", ukeiremoto_kbn="GROUP",
                           shukka_meisai_id=sh["meisai"][0]["shukka_meisai_id"], seihin_bop_id=I["bop:TH-7310:v1"],
                           gaibu_denpyou_no="JP-SO-26-1188", hokan_basho_cd="WIP")
    th_x = rc["lot"]["genpinhyo_no"]  # TH1-0007100002（受入済み、300）
    await at(ict(25, 9, 30))
    sp = await lot_henkan.bunkatsu(db, "somchai", th_x, [200], "TH1", henkan_riyuu_kbn="SHIP_UNIT")
    th_y = sp["shin_lots"][0]["genpinhyo_no"]
    r = await step(th_y, "TH1", "S2001", ict(25, 10), ict(25, 14), souchi="AS-50-01", ryouhin=198,
                   furyou={"HENKEI": 2}, user="somchai", sagyouku="AS1", mats=["TH1-0007100001"])
    fg_b = next(x["genpinhyo_no"] for x in r["lots"] if x["shutsuryoku_kbn"] == "GOOD")
    await step(fg_b, "TH1", "S2001", ict(25, 15), ict(25, 16), ryouhin=198, user="somchai", sagyouku="AS1")
    await step(fg_b, "TH1", "S2002", ict(25, 16), ict(25, 16, 30), ryouhin=198, user="somchai", sagyouku="AS1")
    # 出荷前検査の要る品目（TH-7310 A）：顧客へ出す前に最終検査の合格を記録（DESIGN_NOTES 175）
    await at(ict(25, 16, 40))
    await kj.kensa_kekka_touroku(db, "somchai", fg_b, "SAISHU", "PASS", nukitori_suu=5,
                                 meisai=[{"koumoku_no": 1, "hantei_kbn": "OK"}, {"koumoku_no": 2, "hantei_kbn": "OK"}])
    await at(ict(26, 10))
    sh2 = await idou.shukka(db, "somchai", kyoten_cd="TH1", shukkasaki_kbn="GROUP", aite_houjin_cd="A",
                            meisai=[{"genpinhyo_no": fg_b, "suuryou": 100}], gaibu_denpyou_no="JP-PO-26-0777")
    await at(jst(27, 7, 30))
    await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="GROUP",
                      shukka_meisai_id=sh2["meisai"][0]["shukka_meisai_id"], gaibu_denpyou_no="TH-SO-26-0321",
                      hokan_basho_cd="RECV")
    # 1779 不良 120：リワーク（前処理からやり直し）→ メッキ・膜厚選別の待ち（リワーク中）
    await at(jst(25, 13))
    await kj.rework_shiji(db, "yamada", "JP1-0004821779", "膜厚不足のため再前処理")
    await step("JP1-0004821779", "JP1", "S1002", jst(26, 9), jst(26, 10), ryouhin=120, user="sato", sagyouku="PL1")

    # ---- H2：1790（FG v3, 350）→ ランクA 1791 は外注先K社に預け（リード加工の待ち） ----
    await issue("JP1-0004821790", FG, 350, jst(18, 8), gaibu="PO-26-11-0102")
    await step("JP1-0004821790", "JP1", "S1006", jst(18, 13), jst(18, 15), souchi="CL-120-02", ryouhin=350, sagyouku="SM1")
    await step("JP1-0004821790", "JP1", "S1001", jst(19, 13), jst(19, 14), ryouhin=350, user="takahashi", sagyouku="PL1")
    await _set_tsugi(db, I, "JP1", 4821791)
    await step("JP1-0004821790", "JP1", "S1002", jst(20, 9), jst(20, 11), souchi="PL-300-07", rank={"A": 200, "B": 140},
               furyou={"MURA": 10}, user="sato", sagyouku="PL1")
    await move("JP1-0004821791", "JP2", jst(21, 9), jst(21, 11))
    await step("JP1-0004821791", "JP2", "S1004", jst(24, 9), jst(24, 10), ryouhin=200, user="tanaka", sagyouku="KK1")
    await step("JP1-0004821791", "JP2", "S1004", jst(24, 10), jst(24, 10, 40), ryouhin=200, user="tanaka", sagyouku="KK1")
    await move("JP1-0004821791", "KSHA", jst(25, 13), jst(25, 16), bin_no="K-1125-1")

    # ---- H3：1775（SEMI v2, 260）→ A 1772 は第二工場で梱包の待ち、B 1773 は追加膜厚測定（特別工程）の待ち ----
    await issue("JP1-0004821775", SEMI, 260, jst(20, 8))
    await step("JP1-0004821775", "JP1", "S1003", jst(20, 13), jst(20, 14), souchi="CL-120-01", ryouhin=260, sagyouku="SM1")
    await step("JP1-0004821775", "JP1", "S1002", jst(23, 9), jst(23, 10), ryouhin=260, user="sato", sagyouku="PL1")
    await _set_tsugi(db, I, "JP1", 4821772)
    await step("JP1-0004821775", "JP1", "S1001", jst(23, 13), jst(23, 15), souchi="PL-300-07", rank={"A": 150, "B": 100},
               furyou={"MAKUATSU": 6, "DAKON": 4}, user="takahashi", sagyouku="PL1")
    await move("JP1-0004821772", "JP2", jst(24, 9), jst(24, 11))
    await step("JP1-0004821772", "JP2", "S1004", jst(26, 9), jst(26, 10), ryouhin=150, user="tanaka", sagyouku="KK1")
    await at(jst(23, 15, 10))
    k3 = await kj.ikisaki_kouho_shutoku(db, "JP1-0004821773")
    sp_c = next(c for c in k3["kouho"] if c["seni_shubetsu_kbn"] == "SPECIAL")
    await kj.ikisaki_sentaku(db, "takahashi", "JP1-0004821773", sp_c["bop_shiyou_kasho_id"], sp_c["koutei_group_step_id"])
    await move("JP1-0004821773", "JP2", jst(24, 9), jst(24, 11))

    # ---- H4：1795（SEMI v2, 300）→ A 1781 は第二工場へ輸送中、B 1782 は JP1 で行き先（第二工場）の待ち ----
    await issue("JP1-0004821795", SEMI, 300, jst(19, 8))
    await step("JP1-0004821795", "JP1", "S1006", jst(19, 9), jst(19, 11), souchi="CL-120-02", ryouhin=300, sagyouku="SM1")
    await step("JP1-0004821795", "JP1", "S1002", jst(20, 13), jst(20, 14), ryouhin=300, user="sato", sagyouku="PL1")
    await _set_tsugi(db, I, "JP1", 4821781)
    await step("JP1-0004821795", "JP1", "S1001", jst(24, 13), jst(24, 15), souchi="PL-300-07", rank={"A": 180, "B": 110},
               furyou={"MURA": 10}, user="takahashi", sagyouku="PL1")
    await move("JP1-0004821781", "JP2", jst(27, 7, 30), bin_no="B-1127-1")

    # ---- 工程の途中のロット（JP1） ----
    await issue("JP1-0004821785", SEMI, 480, jst(23, 8))
    await step("JP1-0004821785", "JP1", "S1003", jst(23, 9), jst(23, 11), souchi="CL-120-01", ryouhin=480, sagyouku="SM1")
    await step("JP1-0004821785", "JP1", "S1002", jst(24, 9), jst(24, 10), ryouhin=480, user="sato", sagyouku="PL1")
    await issue("JP1-0004821802", SEMI, 500, jst(25, 16), shiji="B")
    await step("JP1-0004821802", "JP1", "S1003", jst(26, 8), jst(26, 10), souchi="CL-120-01", ryouhin=500, sagyouku="SM1")
    await issue("JP1-0004821808", SEMI, 450, jst(26, 9), shiji="C")
    await step("JP1-0004821808", "JP1", "S1006", jst(26, 14), jst(26, 16), souchi="CL-120-02", ryouhin=450, sagyouku="SM1")
    await issue("JP1-0004821797", SEMI, 400, jst(26, 10))
    await at(jst(27, 7))
    await kj.kaishi(db, "nakamura", genpinhyo_no="JP1-0004821797", kyoten_cd="JP1", sagyousha_cd="S1003",
                    souchi_cd="CL-120-02", sagyouku_cd="SM1")
    await issue("JP1-0004821811", SEMI, 200, jst(26, 11))
    await at(jst(26, 15))
    await kj.horyuu(db, "yamada", "JP1-0004821811", "QUALITY", "品質の調査")
    await issue("JP1-0004821810", SEMI, 300, jst(27, 7), gaibu="PO-26-11-0130")
    await issue("JP1-0004821812", FG, 250, jst(26, 7))
    await step("JP1-0004821812", "JP1", "S1003", jst(26, 11), jst(26, 13), souchi="CL-120-01", ryouhin=250, sagyouku="SM1")
    await at(jst(27, 7, 30))
    j = await kj.kaishi(db, "sato", genpinhyo_no="JP1-0004821812", kyoten_cd="JP1", sagyousha_cd="S1002", sagyouku_cd="PL1")
    await at(jst(27, 7, 45))
    await kj.chuudan(db, "sato", j["koutei_jisseki_id"], "DANDORI", sagyousha_cd="S1002")
    await issue("JP1-0004821814", SEMI, 320, jst(27, 7, 10), shiji="C")
    await issue("JP1-0004821815", FG, 280, jst(25, 8))
    await step("JP1-0004821815", "JP1", "S1006", jst(25, 9), jst(25, 11), souchi="CL-120-02", ryouhin=280, sagyouku="SM1")
    await issue("JP1-0004821816", SEMI, 150, jst(27, 7, 20), gaibu="PO-26-11-0131")
    await issue("JP1-0004821817", FG, 360, jst(24, 8), shiji="D")
    await step("JP1-0004821817", "JP1", "S1003", jst(24, 9), jst(24, 11), souchi="CL-120-01", ryouhin=360, sagyouku="SM1")
    await step("JP1-0004821817", "JP1", "S1002", jst(25, 13), jst(25, 14), ryouhin=358, furyou={"IBUTSU": 2},
               user="sato", sagyouku="PL1")
    await _demo_hikitsugi(db, I, at, step, MO)
    await _demo_souko_renkei(db, I, at)
    # 工程で単位が変わる例：フープ3本（打抜きで 15000 個になる）。事前発行の番号を使い、採番の続きに影響させない
    await at(jst(27, 8))
    await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=I["bop:LF-PC:v1"], hinmoku_id=I["i:A:LF-HOOP:"], suuryou=3,
                           kyoten_cd="JP1", genpinhyo_no="JP1-0004790901")
    await _demo_kanban(db, I, at)
    # 画面設計の通しの例に合わせ、次に採番する番号を JP1-0004821803 にしておく（1804〜1806 が選別の産出になる）
    await _set_tsugi(db, I, "JP1", 4821803)


async def _demo_hikitsugi(db: Database, I: _Ids, at, step, MO: dict) -> None:
    """発行の時点では最終製品が決まらない例（DESIGN_NOTES 93）。中間品111 を工程グループA（プレス・バリ取り）まで流し、
    在庫になったところで次の製品（塗装仕上げ＝111X／溶接組立＝111Y）を選ぶ。すべて JP1。現品票は事前発行の番号を使い、
    品目が変わる工程で作る現品票は 4790930 から採番する（画面設計の通しの例の番号に影響させない）。
    - 4790911：A を終えて在庫（次の製品が未定。作業リストの「次の製品待ち」に出る）
    - 4790912：A を終えて 111X に引き継いだ直後（塗装の開始待ち。選び直し・未定に戻すができる）
    - 4790913：A を終えて 111Y に引き継ぎ、溶接・梱包まで終えた（溶接で 111Y の現品票ができる）
    - 4790914：発行しただけ（プレスの開始待ち）
    4790911 は製造指示 A（200）で発行する（A を終えて在庫になるので指示は完了。DESIGN_NOTES 168）。
    4790912 は引継ぎで製造指示 G（111X 150）を選ぶ（引継ぎの着手分の例。DESIGN_NOTES 196）。
    """
    from genpin.services import genpinhyo, koutei_jisseki as kj
    mae = (await one(db, "SELECT tsugi_no FROM M_SAIBAN_HANI WHERE saiban_hani_id = $1", [I["sh:JP1"]]))["tsugi_no"]
    await _set_tsugi(db, I, "JP1", 4790930)
    for no, qty, d in [("JP1-0004790911", 200, 24), ("JP1-0004790912", 150, 24), ("JP1-0004790913", 120, 23),
                       ("JP1-0004790914", 180, 26)]:
        await at(jst(d, 8))
        await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=I["bop:MID-111:v1"], hinmoku_id=I["i:A:MID-111:"], suuryou=qty,
                               kyoten_cd="JP1", genpinhyo_no=no,
                               seizou_shiji_no=MO["A"] if no == "JP1-0004790911" else None)
    for no, qty, d, h in [("JP1-0004790913", 120, 23, 9), ("JP1-0004790911", 200, 24, 9), ("JP1-0004790912", 150, 24, 10)]:
        await step(no, "JP1", "S1006", jst(d, h), jst(d, h, 50), ryouhin=qty, sagyouku="SM1")
        await step(no, "JP1", "S1006", jst(d, h + 4), jst(d, h + 4, 50), ryouhin=qty, sagyouku="SM1")
        if no == "JP1-0004790913":
            await at(jst(23, 15))
            await kj.hikitsugi(db, "nakamura", no, I["bop:FG-111Y:v1"])
            r = await step(no, "JP1", "S1003", jst(23, 16), jst(23, 17), ryouhin=118, furyou={"SONOTA": 2},
                           sagyouku="SM1")
            y = next(x["genpinhyo_no"] for x in r["lots"] if x["shutsuryoku_kbn"] == "GOOD")
            await step(y, "JP1", "S1003", jst(23, 17, 30), jst(23, 18, 30), ryouhin=118, sagyouku="SM1")
    await at(jst(25, 9))
    await kj.hikitsugi(db, "nakamura", "JP1-0004790912", I["bop:FG-111X:v1"], seizou_shiji_no=MO["G"])
    await _set_tsugi(db, I, "JP1", mae)


async def _demo_kanban(db: Database, I: _Ids, at) -> None:
    """かんばんのサンプル（DESIGN_NOTES 196）。JP1 の中間品・製品に3枚の設定を入れる（数え方は毎回ロットから）。
      中間品111（5枚・100個）：仕掛 4790914、在庫 4790911（200）＝2枚 → 補充待ち 2／
      リードフレーム個片（2枚・5000個。フープ1本で発行）：仕掛 4790901、在庫なし → 在庫切れ・補充待ち 1／
      製品111Y（1枚・120個。中間品111を120個で発行）：在庫 118 ＝1枚 → 満杯"""
    from genpin.services import kanban
    await at(jst(27, 8, 10))
    for kyoten, item, mai, shuuyou, hq, hh, bikou in KANBAN:
        await kanban.touroku(db, "nakamura", kyoten_cd=kyoten, hinmoku_id=I[item], maisuu=mai, shuuyou_suu=shuuyou,
                             hakkou_suuryou=hq, hakkou_hinmoku_id=I[hh] if hh else None, bikou=bikou)


async def _demo_seizou_shiji(db: Database, I: _Ids, at) -> dict[str, str]:
    """製造指示のサンプル（DESIGN_NOTES 168）。すべて JP1（法人A）。11/22 に登録し、発行で紐づける。戻り値 {記号: 製造指示番号}。
      A 中間品111（200。4790911 を発行 → 工程グループAを終えて在庫＝完了）／
      B SEMI-2040 v2（500。急ぎ。1802 を発行＝仕掛中）／
      C SEMI-2040 v2（1000。1808・1814 を発行＝一部発行）／
      D FG-7310-A v3（360。11/26 納期。1817 を発行＝納期遅れ）／
      E SEMI-2040 v2（300。急ぎ。12/3 納期で未発行＝着手遅れ）／
      G 製品111X（150。中間品111 を引き継いで充てる。4790912 を引継ぎで充当＝着手済。DESIGN_NOTES 196）
    受注 J7 から作る指示（F）は _demo_seizou_juchu で作る。"""
    from genpin.services import seizou_shiji
    await at(jst(22, 9))
    out = {}
    for key, bop, item, qty, nouki, yuusendo, gaibu in [
            ("A", "bop:MID-111:v1", "i:A:MID-111:", 200, "2026-11-30", "NORMAL", None),
            ("B", "bop:SEMI-2040:v2", "i:A:SEMI-2030:", 500, "2026-12-25", "HIGH", "PO-26-11-0120"),
            ("C", "bop:SEMI-2040:v2", "i:A:SEMI-2030:", 1000, "2027-01-15", "NORMAL", None),
            ("D", "bop:FG-7310-A:v3", "i:A:SEMI-2030:", 360, "2026-11-26", "NORMAL", None),
            ("E", "bop:SEMI-2040:v2", "i:A:SEMI-2030:", 300, "2026-12-03", "HIGH", None),
            ("G", "bop:FG-111X:v1", "i:A:MID-111:", 150, "2026-12-10", "NORMAL", None)]:
        r = await seizou_shiji.touroku(db, "nakamura", seihin_bop_id=I[bop], hinmoku_id=I[item], suuryou=qty, nouki_bi=nouki,
                                       kyoten_cd="JP1", yuusendo=yuusendo, gaibu_shiji_no=gaibu)
        out[key] = r["seizou_shiji_no"]
    return out


async def _demo_souko_renkei(db: Database, I: _Ids, at) -> None:
    """出荷・有償支給・棚卸・連携のデモ用の履歴（整備のレビューで補った。DESIGN_NOTES 69）。
    ここからの操作は監査ログに残す（それより前のサンプルの投入は記録しない）。新しい現品票は事前発行の番号を使う。"""
    from genpin.db.migrate import ensure_kansa
    from genpin.services import idou, kanri, souko

    await ensure_kansa(db)
    # 有償支給：ランクB 1792 から 20 個を K社へ（有償）→ 加工済みを買い戻して受入（系譜は有償支給でつながる）
    await at(jst(25, 10))
    p1 = await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="SUBCON", torihikisaki_cd="T-KSHA",
                           meisai=[{"genpinhyo_no": "JP1-0004821792", "suuryou": 20}], gaibu_denpyou_no="KS-PO-26-0088")
    await at(jst(26, 15))
    await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUBCON", shukka_meisai_id=p1["meisai"][0]["shukka_meisai_id"],
                      hinmoku_id=I["i:A:SEMI-2040:B"], suuryou=20, gaibu_denpyou_no="KS-DN-1126",
                      genpinhyo_no="JP1-0004790902", hokan_basho_cd="SHELF")
    # 顧客への出荷（日本）：ランクB 1778 から 70 個をサンプル電機へ
    await at(jst(26, 16))
    await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                      meisai=[{"genpinhyo_no": "JP1-0004821778", "suuryou": 70}], gaibu_denpyou_no="SO-26-1140")
    # 棚卸（JP1、確定済み）：マスキング材が 5 m 少なかった
    await at(jst(27, 7, 50))
    t = await souko.tanaoroshi_kaishi(db, "ito", "JP1")
    await at(jst(27, 8, 20))
    for no, q in [("JP1-0004790250", 480), ("JP1-0004790350", 17), ("JP1-0004790300", "42.5")]:
        await souko.jitsudana_nyuuryoku(db, "ito", t["tanaoroshi_no"], no, q)
    await souko.tanaoroshi_kakutei(db, "ito", t["tanaoroshi_no"])
    # 有償支給（受入の待ち）：1792 からもう 20 個
    await at(jst(27, 8, 40))
    await idou.shukka(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="SUBCON", torihikisaki_cd="T-KSHA",
                      meisai=[{"genpinhyo_no": "JP1-0004821792", "suuryou": 20}], gaibu_denpyou_no="KS-PO-26-0091")
    # 出荷準備（配分済み・ピッキング前）：製品 60 個をサンプル電機へ（タイから受け入れた 1780 から）
    await at(jst(27, 9))
    await souko.haibun(db, "ito", kyoten_cd="JP1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-CUST01",
                       gyou=[{"hinmoku_id": I["i:A:FG-7310-A:"], "suuryou": 60}], gaibu_denpyou_no="SO-26-1152")
    # 顧客への出荷（タイ）：製品 50 個を Bangkok Electronics へ
    await at(ict(27, 9))
    await idou.shukka(db, "somchai", kyoten_cd="TH1", shukkasaki_kbn="CUSTOMER", torihikisaki_cd="T-THCUST",
                      meisai=[{"genpinhyo_no": "TH1-0007100003", "suuryou": 50}], gaibu_denpyou_no="TC-SO-0457")
    # 受注：状態の違う受注（分納・出荷準備・引当・自動解除・納期遅れ。DESIGN_NOTES 132）。出荷の確定は連携の前に済ませる
    await _demo_juchu(db, I, at)
    # 製造指示：受注 J7（グループ法人向けの製品）の行から作った指示（未発行。DESIGN_NOTES 168）
    await _demo_seizou_juchu(db, I, at)
    # 連携：送るデータを作って送信（販売管理を止めておき、失敗→再送を試せるようにする）
    await at(jst(27, 9, 30))
    await kanri.renkei_sakusei(db, "admin")
    kanri.renkei_teishi_settei("SALES", True)
    try:
        await kanri.renkei_soushin(db, "admin")
    finally:
        kanri.renkei_teishi_settei("SALES", False)
    # 連携の受信（外部から届いたもの。受信の処理は試作の範囲外なので、一覧に出す例だけ入れる）
    for hj, mid, moto, naiyou, st in [
        ("A", "SAL-ORD-SO-26-1152", "SALES", '{"juchuu_no": "SO-26-1152", "kokyaku": "C5001", "itm_cd": "FG-7310-A", '
                                              '"suuryou": 60, "shukka_yotei": "2026-11-28"}', "PROCESSED"),
        ("A", "PUR-ASN-V1201-1130", "PURCHASING", '{"shiiresaki": "V1201", "itm_cd": "PL-MAT-11", "suuryou": 50, '
                                                    '"tani": "kg", "nyuuka_yotei": "2026-11-30"}', "RECEIVED"),
        ("A", "OVS-TH1-1127-03", "OVERSEAS", '{"kyoten": "TH1", "shukka_yotei": "2026-11-29", "itm_cd": null}', "ERROR"),
        ("B", "TRM-TH1-AS1-0412", "TERMINAL", '{"kyoten": "TH1", "sagyouku": "AS1", "event": "souchi_teishi", '
                                                '"souchi": "AS-50-01"}', "PROCESSED")]:
        await insert(db, "T_RENKEI_JUSHIN", {"houjin_id": I[hj], "message_id": mid, "soushinmoto_kbn": moto,
                                             "naiyou": naiyou, "joutai_kbn": st}, "admin", "KANRI.RENKEI_JUSHIN")


async def _demo_seizou_juchu(db: Database, I: _Ids, at) -> None:
    """受注 J7（TH-PO-26-0470。製品 FG-7310-A 30 個、12/15 納期）の行から製造指示（F）を作る（未発行）。"""
    from genpin.services import seizou_shiji
    j = await one(db, "SELECT juchu_no FROM T_JUCHU WHERE kokyaku_chuumon_no = 'TH-PO-26-0470' AND sakujo_flg = 0")
    await at(jst(26, 13, 30))
    await seizou_shiji.touroku(db, "nakamura", seihin_bop_id=I["bop:FG-7310-A:v3"], hinmoku_id=I["i:A:SEMI-2030:"],
                               suuryou=30, nouki_bi="2026-12-11", kyoten_cd="JP1", juchu_no=j["juchu_no"], gyou_no=1)


async def _demo_juchu(db: Database, I: _Ids, at) -> None:
    """受注のサンプル（DESIGN_NOTES 132）。仕入品 FG-9100 を JP1 に5ロット受け入れ（4790951〜4790955）、サンプル電機などの
    受注を状態の違う形で作る。ほかのサンプルの在庫（1780・ランクB など）には引き当てない（既存の例・テストを変えないため）。
    ピッキングの切り出しで作る現品票は 4790960 から採番する（画面設計の通しの例の番号に影響させない）。
      J1 完了（100。11/20 出荷）／J2 分納中（250 のうち 150 出荷、残り 100 を引当済）／J3 出荷準備中（120。ピッキング前）／
      J4 引当済（100）／J5 一部引当（300 のうち 200）／J6 引当の自動解除（手で選んだ 4790955 が保留になり外れた）／
      J7 未引当（グループ法人＝タイ子会社。FG-7310-A）／J8 納期遅れ（11/25 納期。未引当）
    """
    from genpin.services import idou, juchu, koutei_jisseki as kj, souko
    mae = (await one(db, "SELECT tsugi_no FROM M_SAIBAN_HANI WHERE saiban_hani_id = $1", [I["sh:JP1"]]))["tsugi_no"]
    await _set_tsugi(db, I, "JP1", 4790960)
    L = ["JP1-0004790951", "JP1-0004790952", "JP1-0004790953", "JP1-0004790954", "JP1-0004790955"]
    for no, q, d in zip(L, (300, 200, 150, 120, 80), (18, 20, 22, 24, 25)):
        await at(jst(d, 9))
        await idou.ukeire(db, "ito", kyoten_cd="JP1", ukeiremoto_kbn="SUPPLIER", hinmoku_id=I["i:A:FG-9100:"], suuryou=q,
                          torihikisaki_cd="T-SUP01", shiiresaki_lot_no=f"HT-2611-{no[-2:]}", genpinhyo_no=no,
                          hokan_basho_cd="SHELF", gaibu_denpyou_no=f"DN-HT-11{d}")

    async def touroku(t, chuumon, q, nouki, *, itm="FG-9100", kbn="CUSTOMER", hikiate=False):
        await at(t)
        r = await juchu.juchu_touroku(db, "watanabe", kyoten_cd="JP1", juchusaki_kbn=kbn,
                                      torihikisaki_cd="T-CUST01" if kbn == "CUSTOMER" else None,
                                      aite_houjin_cd="B" if kbn == "GROUP" else None, kokyaku_chuumon_no=chuumon,
                                      meisai=[{"itm_cd": itm, "suuryou": q, "nouki_bi": nouki}], hikiate=hikiate)
        return r["juchu_no"]

    async def junbi_shukka(no, t0, t1, t2, *, kakutei=True):
        await at(t0)
        d = await juchu.shukka_junbi(db, "watanabe", no)
        if not kakutei:
            return d
        await at(t1)
        for m in d["meisai"]:
            await souko.picking(db, "ito", d["shukka_no"], m["genpinhyo_no"])
        await at(t2)
        return await souko.shukka_kakutei(db, "ito", d["shukka_no"])

    j1 = await touroku(jst(18, 10), "C5001-PO-7701", 100, "2026-11-21", hikiate=True)
    j2 = await touroku(jst(19, 10), "C5001-PO-7715", 250, "2026-12-01")
    await at(jst(19, 11))
    await juchu.hikiate(db, "watanabe", j2, 1, lots=[{"genpinhyo_no": L[0], "suuryou": 150}])   # 手で選んだロットと数量
    await junbi_shukka(j1, jst(20, 10), jst(20, 13), jst(20, 14))
    await touroku(jst(20, 15), "C5001-PO-7720", 20, "2026-11-25", itm="FG-7310-A")             # J8 納期遅れ（未引当）
    await junbi_shukka(j2, jst(21, 9), jst(21, 10), jst(21, 11))                                # 150 を先に出荷（分納）
    await at(jst(21, 13))
    await juchu.hikiate(db, "watanabe", j2)                                                     # 残り 100 を引当
    j3 = await touroku(jst(24, 10), "C5001-PO-7730", 120, "2026-11-30", hikiate=True)
    await touroku(jst(25, 10), "C5001-PO-7741", 100, "2026-12-04", hikiate=True)                # J4 引当済
    j6 = await touroku(jst(26, 10), "C5001-PO-7748", 80, "2026-12-03")
    await at(jst(26, 10, 10))
    await juchu.hikiate(db, "watanabe", j6, 1, lots=[{"genpinhyo_no": L[4], "suuryou": 80}])
    await touroku(jst(26, 11), "C5001-PO-7750", 300, "2026-12-10", hikiate=True)                # J5 一部引当（200）
    await touroku(jst(26, 13), "TH-PO-26-0470", 30, "2026-12-15", itm="FG-7310-A", kbn="GROUP")  # J7 未引当（グループ法人）
    await at(jst(26, 14))
    await kj.horyuu(db, "yamada", L[4], "QUALITY", "外観の確認（顧客の指摘）")                  # J6 の引当が自動で外れる
    await junbi_shukka(j3, jst(26, 16), None, None, kakutei=False)                              # J3 出荷準備中（ピッキング前）
    await _set_tsugi(db, I, "JP1", mae)


async def load_seed(db: Database) -> None:
    """サンプルデータを投入する（スキーマ適用直後の空の DB に対して1回）。"""
    try:
        set_clock(MASTER_NICHIJI)   # マスタの登録日時を固定する（同じ元から同じ seed.sql を作る）
        I = await _masters(db)
        await _history(db, I)
        # 監査ログの行の登録日時は DB の now()（流した時刻）になるので、発生日時（業務の時刻）にそろえる
        await db.execute("UPDATE T_KANSA_LOG SET touroku_nichiji = hassei_nichiji, koushin_nichiji = hassei_nichiji")
    finally:
        set_clock(None)
