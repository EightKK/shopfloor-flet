"""権限：利用者のロール（M_USER_ROLE）とロールの機能権限（M_ROLE_KENGEN）から、機能ごとの権限の強さを求める。

画面は「必要な権限」（機能コードと READ／WRITE／APPROVE）を宣言し、シェルが左ナビ・ホームの入口・画面を開く操作で確かめる
（設定画面の「権限で画面を出し分ける」が入のとき）。認証は無い（利用者は上部バーで切り替える）。
ロール ADMIN（システム管理者）はすべての機能を持つものとする（サンプルの権限表は MASTER だけなので補った。DESIGN_NOTES 62）。
機能 GENKA（原価）は仕入単価・賃率のマスタ保守、月次締め、金額の照会に使う（ロール「原価」。DESIGN_NOTES 101）。
機能 JUCHU（受注）は受注の登録・引当・出荷準備と販売単価のマスタ保守に使う（ロール「営業」。参照は IDOU でもよい：
JUCHU_SANSHOU・JUCHU_TOUROKU を画面の KENGEN に使う。DESIGN_NOTES 129）。
機能 SEIZOU_SHIJI（製造指示）は製造指示の登録・変更・打切り・取消に使う（班長が登録、作業者・営業が参照。DESIGN_NOTES 167）。
機能 SOUCHI（設備）は装置の稼働状態の変更に使う（班長が登録、作業者・品質が参照。DESIGN_NOTES 182）。
機能 KANBAN（かんばん）はかんばんの設定の登録・変更・廃止に使う（班長が登録、作業者が参照。DESIGN_NOTES 195）。
"""
from __future__ import annotations

from genpin.db.base import Database

LEVEL = {"READ": 1, "WRITE": 2, "APPROVE": 3}
LEVEL_MEI = {"READ": "参照", "WRITE": "登録", "APPROVE": "承認"}
KINOU = {
    "GENPINHYO": "現品票発行",
    "KOUTEI_JISSEKI": "工程実績（完了の取消は承認）",
    "LOT_HENKAN": "分割・統合",
    "HORYUU": "品質（保留・処置・検査）",
    "ZAIKO": "在庫照会",
    "IDOU": "移動・出荷・受入・倉庫",
    "TRACE": "トレース",
    "MASTER": "マスタ",
    "KANRI": "管理（監査ログ・連携・カレンダー・アラート）",
    "GENKA": "原価（単価・賃率・月次締め・金額照会）",
    "JUCHU": "受注（登録・引当・出荷準備・販売単価）",
    "SEIZOU_SHIJI": "製造指示（登録・変更・打切り・取消）",
    "SOUCHI": "設備（装置の状態の変更・停止の記録）",
    "KANBAN": "かんばん（設定の登録・変更・廃止）",
}
# 設備の画面で使う必要な権限（DESIGN_NOTES 182）。参照は設備の参照（作業者・品質）か工程実績の登録、状態の変更は設備の登録
# （班長と管理者）。工程実績の中断・再開で装置を止める・戻すのは工程実績の権限のまま。
SOUCHI_SANSHOU: list[tuple[str, str]] = [("SOUCHI", "READ"), ("KOUTEI_JISSEKI", "WRITE")]
SOUCHI_HENKOU: list[tuple[str, str]] = [("SOUCHI", "WRITE")]
# 製造指示の画面で使う必要な権限（DESIGN_NOTES 167）。参照は製造指示の参照（作業者・営業）、登録・変更・打切り・取消は
# 製造指示の登録（班長と管理者）。現品票発行の画面で指示を選ぶのは現品票発行の登録だけでよい。
SEIZOU_SHIJI_SANSHOU: list[tuple[str, str]] = [("SEIZOU_SHIJI", "READ")]
SEIZOU_SHIJI_TOUROKU: list[tuple[str, str]] = [("SEIZOU_SHIJI", "WRITE")]
# かんばんの画面で使う必要な権限（DESIGN_NOTES 195）。参照はかんばんの参照（作業者）、設定の登録・変更・廃止はかんばんの登録
# （班長と管理者）。かんばんで現品票を発行するのは現品票発行の登録だけでよい。
KANBAN_SANSHOU: list[tuple[str, str]] = [("KANBAN", "READ")]
KANBAN_TOUROKU: list[tuple[str, str]] = [("KANBAN", "WRITE")]
# 受注の画面で使う必要な権限（DESIGN_NOTES 129）。参照は受注の参照か、倉庫の人（移動・出荷・受入・倉庫の参照以上）。
# 登録・変更・引当・出荷準備・販売単価マスタの保守は受注の登録（ロール「営業」と管理者）。
JUCHU_SANSHOU: list[tuple[str, str]] = [("JUCHU", "READ"), ("IDOU", "READ")]
JUCHU_TOUROKU: list[tuple[str, str]] = [("JUCHU", "WRITE")]
ZENKEN_ROLES = ("ADMIN",)


async def riyousha_kengen(db: Database, login_id: str) -> dict:
    """利用者の権限。戻り値: {'roles': [ROLE_CD], 'role_mei': [ロール名（上部バー・利用者切替の表示用。ROLE_CD の順）],
    'kengen': {機能コード: 'READ'|'WRITE'|'APPROVE'}（ロールの中で最も強いもの）, 'zenken': bool（ADMIN＝すべての機能）}"""
    rows = await db.query("""SELECT r.role_cd, r.role_mei, k.kinou_cd, k.kengen_kbn FROM M_USER u
                               JOIN M_USER_ROLE x ON x.user_id = u.user_id AND x.sakujo_flg = 0
                               JOIN M_ROLE r ON r.role_id = x.role_id AND r.sakujo_flg = 0
                               LEFT JOIN M_ROLE_KENGEN k ON k.role_id = r.role_id AND k.sakujo_flg = 0
                              WHERE u.login_id = $1 AND u.sakujo_flg = 0""", [login_id])
    roles = sorted({r["role_cd"] for r in rows})
    kengen: dict[str, str] = {}
    for r in rows:
        if r["kinou_cd"] and LEVEL.get(r["kengen_kbn"], 0) > LEVEL.get(kengen.get(r["kinou_cd"]), 0):
            kengen[r["kinou_cd"]] = r["kengen_kbn"]
    mei = {r["role_cd"]: r["role_mei"] or r["role_cd"] for r in rows}
    return {"roles": roles, "role_mei": [mei[c] for c in roles], "kengen": kengen,
            "zenken": any(r in ZENKEN_ROLES for r in roles)}


def kengen_ari(k: dict | None, hitsuyou: list[tuple[str, str]] | None) -> bool:
    """必要な権限（[(機能コード, 強さ)] のどれか1つ）を持つか。hitsuyou が空なら誰でもよい。"""
    if not hitsuyou:
        return True
    if not k:
        return False
    if k.get("zenken"):
        return True
    have = k.get("kengen") or {}
    return any(LEVEL.get(have.get(kinou), 0) >= LEVEL[lv] for kinou, lv in hitsuyou)


def hitsuyou_mei(hitsuyou: list[tuple[str, str]]) -> str:
    """必要な権限の表示（例「現品票発行の登録」）。"""
    return "、または".join(f"{KINOU.get(k, k)}の{LEVEL_MEI.get(lv, lv)}" for k, lv in hitsuyou)


async def kengen_hyou(db: Database) -> dict:
    """ロール×機能の権限表（管理画面の表示用）。戻り値: {'roles': [{'role_cd','role_mei'}], 'kinou': [(コード, 名前)],
    'hyou': {(role_cd, kinou_cd): kengen_kbn}} を JSON にできる形（'hyou' は 'ROLE:KINOU' キー）"""
    roles = await db.query("SELECT role_cd, role_mei FROM M_ROLE WHERE sakujo_flg = 0 ORDER BY role_id")
    rows = await db.query("""SELECT r.role_cd, k.kinou_cd, k.kengen_kbn FROM M_ROLE_KENGEN k JOIN M_ROLE r ON r.role_id = k.role_id
                              WHERE k.sakujo_flg = 0 AND r.sakujo_flg = 0""")
    return {"roles": roles, "kinou": list(KINOU.items()),
            "hyou": {f"{r['role_cd']}:{r['kinou_cd']}": r["kengen_kbn"] for r in rows}}
