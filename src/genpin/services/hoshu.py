"""マスタの保守（登録・変更・削除・複製・版・一括取込）。表ごとの画面を作らず、表定義（docs_data.tables：
schema.sql と設計の全テーブル定義から生成。列の日本語名・型・必須・参照先・区分値・一意キー）から汎用に扱う。

- 対象の表は GROUPS（M_CODE は codes.py が正本なので除く）。主キーと共通7列は入力しない。
- 参照（外部キー）の列は参照先の表の選択肢（hoshu_sentakushi）、区分の列はコード値、数値は Decimal、日付は YYYY-MM-DD。
- 版のある定義（製品BOP・工程グループ・検査規格・作業標準）は「作成中」だけ変更でき、子の表（使用箇所・品目割当・遷移、
  ステップ・遷移、検査項目、手順）も親の版が作成中のときだけ変更できる。新しい版は han_shinki（子ごとコピー。作成中）、
  承認は han_shounin（同じ対象の承認済を廃止に）。使われるのは承認済の版（承認したその場で切り替わる。DESIGN_NOTES 220・221）。
- 削除は論理削除。ほかの表（取引を含む）から参照されていれば断る（HOSHU_SANSHOU_ARI）。
- 一括取込（torikomi）は見出し＝列の日本語名か物理名。一意キーが一致する行は変更、無ければ登録。1行でも失敗したら全部戻す。
判断は docs/DESIGN_NOTES.md の「マスタの保守」。
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from genpin.db.base import D, Database, DatabaseError, insert, one, pk_column, update
from genpin.docs_data.tables import TABLES as _TABLES
from genpin.schema.codes import label
from . import genka, souchi
from ._common import int_array, kyoten_kyou
from .errors import GyoumuError
from .torikomi import write_csv

S_HOZON = "HOSHU.HOZON"
S_SAKUJO = "HOSHU.SAKUJO"
S_HAN = "HOSHU.HAN"
S_TORIKOMI = "HOSHU.TORIKOMI"

GROUPS: list[tuple[str, list[str]]] = [
    ("組織", ["M_HOUJIN", "M_KYOTEN", "M_SAGYOUKU", "M_HOKAN_BASHO", "M_TORIHIKISAKI", "M_SAGYOUSHA"]),
    ("装置", ["M_SOUCHI_KATASHIKI", "M_SOUCHI"]),
    ("品目", ["M_HINMOKU", "M_HINMOKU_TANI_KANSAN", "M_KYOUTSUU_HINMOKU", "M_HINMOKU_TAIOU"]),
    ("工程", ["M_KOUTEI", "M_KOUTEI_SOUCHI_KATASHIKI", "M_KOUTEI_GROUP", "M_KOUTEI_GROUP_STEP", "M_KOUTEI_GROUP_SENI"]),
    ("製品BOP", ["M_SEIHIN_BOP", "M_BOP_SHIYOU_KASHO", "M_BOP_STEP_KYOTEN", "M_BOP_HINMOKU_WARIATE", "M_BOP_SENI"]),
    ("検査規格", ["M_KENSA_KIKAKU", "M_KENSA_KIKAKU_KOUMOKU"]),
    ("作業標準", ["M_SAGYOU_HYOUJUN", "M_SAGYOU_HYOUJUN_TEJUN"]),
    ("共通", ["M_SAIBAN_HANI", "M_KYOTEN_CALENDAR", "T_HENKOU_IRAI", "M_USER", "M_ROLE", "M_USER_ROLE", "M_ROLE_KENGEN",
              "M_ALERT_RULE"]),
    ("原価", ["M_SHIIRE_TANKA", "M_CHINRITSU"]),
    ("販売", ["M_HANBAI_TANKA"]),
]
# 表のまとまりを保守するのに要る権限（どれか1つ。services/kengen.py）。無いまとまりはマスタの登録
GROUP_KENGEN: dict[str, list[tuple[str, str]]] = {"原価": [("GENKA", "WRITE")], "販売": [("JUCHU", "WRITE")]}
KIHON_KENGEN = [("MASTER", "WRITE")]
_T = {t["phys"]: t for t in _TABLES if t.get("kind") == "table"}
_COMMON = {"TOUROKUSHA", "TOUROKU_NICHIJI", "TOUROKU_SHORI", "KOUSHINSHA", "KOUSHIN_NICHIJI", "KOUSHIN_SHORI", "SAKUJO_FLG"}
HAN_TABLES = ("M_SEIHIN_BOP", "M_KOUTEI_GROUP", "M_KENSA_KIKAKU", "M_SAGYOU_HYOUJUN")   # 版を持つ親
SHOUNIN_TABLES = HAN_TABLES          # 版に状態（作成中・承認済・廃止）がある親（4つとも。DESIGN_NOTES 220）
TEKIYOU_TABLES = ("M_SEIHIN_BOP", "M_KOUTEI_GROUP")   # 適用開始日（有効になった日の記録）を持つ親（DESIGN_NOTES 221）
JOUTAI_MEI = {"DRAFT": "作成中", "APPROVED": "承認済", "OBSOLETE": "廃止"}
EIKYOU_TABLES = ("M_HINMOKU", "M_KOUTEI")                            # 影響確認（逆展開）ができる表

# 参照先の選択肢の表示（表ごとに読みやすい形。無い表は「コード 名称［法人］」の汎用）
_LABEL_SQL = {
    "M_SEIHIN_BOP": """SELECT b.seihin_bop_id AS value, i.itm_cd || CASE WHEN i.sub1 <> '' THEN ' ' || i.sub1 ELSE '' END
                              || ' 版' || b.han || '（' || b.joutai_kbn || '）' AS label, NULL AS cd
                         FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id WHERE b.sakujo_flg = 0""",
    "M_BOP_SHIYOU_KASHO": """SELECT u.bop_shiyou_kasho_id AS value, i.itm_cd || ' 版' || b.han || ' #' || u.shiyou_jun || ' '
                                    || g.koutei_group_cd || ' ' || COALESCE(g.koutei_group_mei, '') AS label, NULL AS cd
                               FROM M_BOP_SHIYOU_KASHO u JOIN M_SEIHIN_BOP b ON b.seihin_bop_id = u.seihin_bop_id
                               JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                               JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = u.koutei_group_id WHERE u.sakujo_flg = 0""",
    "M_KOUTEI_GROUP": """SELECT g.koutei_group_id AS value, g.koutei_group_cd || ' 版' || g.han || ' ' || COALESCE(g.koutei_group_mei, '')
                               || '（' || g.joutai_kbn || '）' AS label, g.koutei_group_cd AS cd
                          FROM M_KOUTEI_GROUP g WHERE g.sakujo_flg = 0""",
    "M_KOUTEI_GROUP_STEP": """SELECT s.koutei_group_step_id AS value, g.koutei_group_cd || ' 版' || g.han || ' ' || s.step_no || ' '
                                     || p.koutei_mei AS label, NULL AS cd
                                FROM M_KOUTEI_GROUP_STEP s JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = s.koutei_group_id
                                JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id WHERE s.sakujo_flg = 0""",
    "M_KENSA_KIKAKU": """SELECT s.kensa_kikaku_id AS value, i.itm_cd || CASE WHEN i.sub1 <> '' THEN ' ' || i.sub1 ELSE '' END
                               || ' ' || p.koutei_mei || ' 版' || s.han || '（' || s.joutai_kbn || '）' AS label, NULL AS cd
                          FROM M_KENSA_KIKAKU s JOIN M_HINMOKU i ON i.hinmoku_id = s.hinmoku_id
                          JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id WHERE s.sakujo_flg = 0""",
    "M_SAGYOU_HYOUJUN": """SELECT s.sagyou_hyoujun_id AS value, i.itm_cd || CASE WHEN i.sub1 <> '' THEN ' ' || i.sub1 ELSE '' END
                                 || ' ' || p.koutei_mei || ' 版' || s.han || '（' || s.joutai_kbn || '）' AS label, NULL AS cd
                            FROM M_SAGYOU_HYOUJUN s JOIN M_HINMOKU i ON i.hinmoku_id = s.hinmoku_id
                            JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id WHERE s.sakujo_flg = 0""",
    "M_HINMOKU": """SELECT x.hinmoku_id AS value, x.itm_cd || CASE WHEN x.sub1 <> '' THEN ' ' || x.sub1 ELSE '' END || ' '
                          || x.hinmoku_mei || ' ［' || h.houjin_cd || '］' AS label,
                          x.itm_cd || CASE WHEN x.sub1 <> '' THEN ' ' || x.sub1 ELSE '' END AS cd
                     FROM M_HINMOKU x JOIN M_HOUJIN h ON h.houjin_id = x.houjin_id WHERE x.sakujo_flg = 0""",
    "M_HOKAN_BASHO": """SELECT x.hokan_basho_id AS value, k.kyoten_cd || ' ' || x.hokan_basho_cd || ' ' || COALESCE(x.hokan_basho_mei, '')
                              AS label, k.kyoten_cd || ' ' || x.hokan_basho_cd AS cd
                         FROM M_HOKAN_BASHO x JOIN M_KYOTEN k ON k.kyoten_id = x.kyoten_id WHERE x.sakujo_flg = 0""",
    "M_SAGYOUKU": """SELECT x.sagyouku_id AS value, k.kyoten_cd || ' ' || x.sagyouku_cd || ' ' || COALESCE(x.sagyouku_mei, '')
                           AS label, x.sagyouku_cd AS cd
                      FROM M_SAGYOUKU x JOIN M_KYOTEN k ON k.kyoten_id = x.kyoten_id WHERE x.sakujo_flg = 0""",
    "M_USER": """SELECT user_id AS value, login_id || ' ' || hyouji_mei AS label, login_id AS cd FROM M_USER WHERE sakujo_flg = 0""",
    "T_HENKOU_IRAI": """SELECT henkou_irai_id AS value, henkou_irai_no || '（' || joutai_kbn || '）' AS label, henkou_irai_no AS cd
                         FROM T_HENKOU_IRAI WHERE sakujo_flg = 0""",
}


# ---------------------------------------------------------------------------
# 表定義
# ---------------------------------------------------------------------------
def _tdef(table: str) -> dict:
    t = _T.get(table)
    if not t or not any(table in g for _, g in GROUPS):
        raise GyoumuError("HOSHU_TAISHOU_GAI", table=table)
    return t


def _kind(c: dict) -> str:
    if c["ref"]:
        return "ref"
    if c["codes"]:
        return "code"
    ty = c["type"].upper()
    if ty.startswith("NUMERIC"):
        return "num"
    if ty in ("INTEGER", "BIGINT", "SMALLINT"):
        return "int"
    if ty == "DATE":
        return "date"
    if ty.startswith("TIMESTAMP"):
        return "ts"
    return "text"


def _cols(table: str) -> list[dict]:
    return [c for c in _tdef(table)["columns"] if c["key"] != "PK" and c["phys"] not in _COMMON]


def _ref_table(c: dict) -> str:
    return c["ref"].split(".")[0]


def hoshu_tables() -> list[dict]:
    """保守できる表の一覧（画面の左）。戻り値: [{'group','kengen': [(機能コード, 強さ)],'tables': [{'table','jp','note','han','eikyou'}]}]"""
    return [{"group": g, "kengen": GROUP_KENGEN.get(g, KIHON_KENGEN), "tables": [{"table": t, "jp": _T[t]["jp"], "note": _T[t].get("note") or "",
                                     "han": t in HAN_TABLES, "eikyou": t in EIKYOU_TABLES} for t in ts]}
            for g, ts in GROUPS]


def hoshu_meta(table: str) -> dict:
    """表の入力項目。戻り値: {'table','jp','note','han','eikyou','pk','uniques',
    'columns': [{'col'（小文字）,'jp','kind'（text/int/num/date/ts/code/ref）,'required','ref_table','codes': [(code, 表示名)]}]}"""
    t = _tdef(table)
    cols = []
    for c in _cols(table):
        cols.append({"col": c["phys"].lower(), "jp": c["jp"], "kind": _kind(c),
                     "required": bool(c["not_null"]) and c.get("default") in (None, ""),
                     "ref_table": _ref_table(c) if c["ref"] else None,
                     "codes": [(k[0], k[1]) for k in c["codes"]]})
    return {"table": table, "jp": t["jp"], "note": t.get("note") or "", "han": table in HAN_TABLES,
            "eikyou": table in EIKYOU_TABLES, "pk": pk_column(table), "columns": cols,
            "uniques": [[u.lower() for u in us] for us in t.get("uniques") or []]}


def _label_sql(table: str) -> str:
    if table in _LABEL_SQL:
        return f"SELECT * FROM ({_LABEL_SQL[table]}) q"
    t = _T[table]
    pk = pk_column(table)
    names = [c["phys"] for c in t["columns"]]
    cd = next((n for n in names if n.endswith(("_CD", "_NO")) and n != pk.upper()
               and _kind(next(c for c in t["columns"] if c["phys"] == n)) == "text"), None)
    mei = next((n for n in names if n.endswith("_MEI")), None)
    parts = [f"x.{cd}" if cd else f"x.{pk}::text"]
    if mei:
        parts.append(f"COALESCE(' ' || x.{mei}, '')")
    join = ""
    if "HOUJIN_ID" in names and table != "M_HOUJIN":
        join = " LEFT JOIN M_HOUJIN h ON h.houjin_id = x.houjin_id"
        parts.append("COALESCE(' ［' || h.houjin_cd || '］', '')")
    return (f"SELECT * FROM (SELECT x.{pk} AS value, {' || '.join(parts)} AS label, "
            f"{('x.' + cd) if cd else 'NULL'} AS cd FROM {table} x{join} WHERE x.sakujo_flg = 0) q")


async def hoshu_sentakushi(db: Database, table: str) -> list[dict]:
    """参照先の表の選択肢。戻り値: [{'value': id, 'label', 'cd'}]（表示名順）"""
    if table not in _T:
        raise GyoumuError("HOSHU_TAISHOU_GAI", table=table)
    return await db.query(_label_sql(table) + " ORDER BY label")


async def _labels(db: Database, table: str, ids: set) -> dict:
    if not ids:
        return {}
    rows = await db.query(_label_sql(table) + " WHERE value = ANY($1::bigint[])",
                          ["{" + ",".join(str(int(i)) for i in ids) + "}"])
    return {r["value"]: r["label"] for r in rows}


# ---------------------------------------------------------------------------
# 一覧
# ---------------------------------------------------------------------------
async def hoshu_ichiran(db: Database, table: str, *, kensaku: str | None = None, shibori: dict | None = None,
                        limit: int = 300) -> dict:
    """表の行（論理削除していないもの）。参照の列には '<列>__label'（参照先の表示）を付ける。

    引数: kensaku＝文字の列の部分一致、shibori＝{列名: 値}（参照・区分の列で絞る）
    戻り値: {'rows': [{'id', 列…, '<列>__label'…}], 'kensuu': 件数（limit で切る前）}
    """
    meta = hoshu_meta(table)
    pk = meta["pk"]
    cols = {c["col"]: c for c in meta["columns"]}
    where, params = ["x.sakujo_flg = 0"], []
    for k, v in (shibori or {}).items():
        if k in cols and v not in (None, ""):
            params.append(_conv(cols[k], v))
            where.append(f"x.{k} = ${len(params)}")
    if kensaku:
        texts = [c for c in meta["columns"] if c["kind"] in ("text", "code")]
        if texts:
            params.append(f"%{kensaku}%")
            where.append("(" + " OR ".join(f"x.{c['col']} ILIKE ${len(params)}" for c in texts) + ")")
    w = " AND ".join(where)
    n = await one(db, f"SELECT count(*)::int AS n FROM {table} x WHERE {w}", params)
    rows = await db.query(f"SELECT x.* FROM {table} x WHERE {w} ORDER BY x.{pk} LIMIT {int(limit)}", params)
    for c in meta["columns"]:
        if c["kind"] == "ref":
            lab = await _labels(db, c["ref_table"], {r[c["col"]] for r in rows if r[c["col"]] is not None})
            for r in rows:
                r[c["col"] + "__label"] = lab.get(r[c["col"]])
    for r in rows:
        r["id"] = r[pk]
    return {"rows": rows, "kensuu": n["n"] if n else len(rows)}


async def hoshu_ichigyou(db: Database, table: str, row_id: int) -> dict:
    """1行（フォームの初期値）。参照の列には '<列>__label' を付ける。"""
    meta = hoshu_meta(table)
    r = await one(db, f"SELECT * FROM {table} WHERE {meta['pk']} = $1 AND sakujo_flg = 0", [int(row_id)])
    if not r:
        raise GyoumuError("MASTER_NASHI", taishou=meta["jp"], cd=row_id)
    for c in meta["columns"]:
        if c["kind"] == "ref" and r[c["col"]] is not None:
            r[c["col"] + "__label"] = (await _labels(db, c["ref_table"], {r[c["col"]]})).get(r[c["col"]])
    r["id"] = r[meta["pk"]]
    return r


# ---------------------------------------------------------------------------
# 値の変換・検証
# ---------------------------------------------------------------------------
def _conv(c: dict, v):
    """画面・ファイルの値を列の型にする（空は None）。"""
    if v is None or (isinstance(v, str) and v.strip() == ""):
        return None
    k = c["kind"]
    s = v.strip() if isinstance(v, str) else v
    try:
        if k in ("ref", "int"):
            return int(Decimal(str(s)))
        if k == "num":
            return D(str(s).replace(",", ""))
        if k == "date":
            if isinstance(s, (int, float)) or re.fullmatch(r"\d{5}(\.\d+)?", str(s)):   # Excel のシリアル値
                return date.fromordinal(date(1899, 12, 30).toordinal() + int(float(s))).isoformat()
            return date.fromisoformat(str(s).replace("/", "-")[:10]).isoformat()
        if k == "code":
            codes = dict(c["codes"])
            if s in codes:
                return s
            by_name = {ja: cd for cd, ja in c["codes"]}
            if s in by_name:
                return by_name[s]
            raise GyoumuError("HOSHU_ATAI_FUSEI", koumoku=c["jp"], atai=s,
                              riyuu="次のどれか：" + "・".join(f"{cd}（{ja}）" for cd, ja in c["codes"]))
        return str(s)
    except (InvalidOperation, ValueError) as ex:
        raise GyoumuError("HOSHU_ATAI_FUSEI", koumoku=c["jp"], atai=s,
                          riyuu={"ref": "番号", "int": "整数", "num": "数", "date": "日付（YYYY-MM-DD）"}.get(k, "値")) from ex


def _db_error(ex: DatabaseError, jp: str) -> GyoumuError:
    st = ex.sqlstate or ""
    if st == "23505":
        return GyoumuError("HOSHU_JUUFUKU", taishou=jp)
    if st == "23503":
        return GyoumuError("HOSHU_SANSHOU_NASHI", taishou=jp)
    if st == "23P01":
        return GyoumuError("HOSHU_KASANARI", taishou=jp)
    if st.startswith("23") or st.startswith("22"):
        return GyoumuError("HOSHU_CHECK", taishou=jp, riyuu=ex.message.split("\n")[0][:160])
    return GyoumuError("HOSHU_CHECK", taishou=jp, riyuu=f"{st} {ex.message.splitlines()[0][:160]}")


async def _han_oya(db: Database, table: str, vals: dict, row: dict | None) -> tuple[str, int] | None:
    """版の親（M_SEIHIN_BOP／M_KOUTEI_GROUP／M_KENSA_KIKAKU／M_SAGYOU_HYOUJUN）と ID。版と関係ない表は None。"""
    src = {**(row or {}), **{k: v for k, v in vals.items() if v is not None}}
    if table in HAN_TABLES:
        return (table, row[pk_column(table)]) if row else None
    if table in ("M_BOP_SHIYOU_KASHO", "M_BOP_SENI") and src.get("seihin_bop_id"):
        return "M_SEIHIN_BOP", src["seihin_bop_id"]
    if table in ("M_BOP_STEP_KYOTEN", "M_BOP_HINMOKU_WARIATE") and src.get("bop_shiyou_kasho_id"):
        u = await one(db, "SELECT seihin_bop_id FROM M_BOP_SHIYOU_KASHO WHERE bop_shiyou_kasho_id = $1",
                      [src["bop_shiyou_kasho_id"]])
        return ("M_SEIHIN_BOP", u["seihin_bop_id"]) if u else None
    if table in ("M_KOUTEI_GROUP_STEP", "M_KOUTEI_GROUP_SENI") and src.get("koutei_group_id"):
        return "M_KOUTEI_GROUP", src["koutei_group_id"]
    if table == "M_KENSA_KIKAKU_KOUMOKU" and src.get("kensa_kikaku_id"):
        return "M_KENSA_KIKAKU", src["kensa_kikaku_id"]
    if table == "M_SAGYOU_HYOUJUN_TEJUN" and src.get("sagyou_hyoujun_id"):
        return "M_SAGYOU_HYOUJUN", src["sagyou_hyoujun_id"]
    return None


async def _han_kenshou(db: Database, table: str, vals: dict, row: dict | None):
    """版の親が変更できる状態（作成中）か。4つの表とも同じ（DESIGN_NOTES 59・220）。"""
    oya = await _han_oya(db, table, vals, row)
    if not oya:
        return
    t, oid = oya
    p = await one(db, f"SELECT joutai_kbn FROM {t} WHERE {pk_column(t)} = $1", [oid])
    if p and p["joutai_kbn"] != "DRAFT":
        raise GyoumuError("HOSHU_HAN_KOTEI", taishou=_T[t]["jp"], joutai=JOUTAI_MEI.get(p["joutai_kbn"], p["joutai_kbn"]))


async def _genka_kenshou(db: Database, table: str, meta: dict, v: dict) -> None:
    """原価・販売のマスタの整合（DESIGN_NOTES 97・130）。仕入単価・販売単価：取引先・品目が行の法人のもの、単位は品目の
    基準単位か単位換算のある単位（販売単価の取引先は顧客かグループ会社）。賃率：拠点が行の法人のもの、作業区がその拠点のもの。"""
    if table not in ("M_SHIIRE_TANKA", "M_CHINRITSU", "M_HANBAI_TANKA") or not v.get("houjin_id"):
        return

    def ng(riyuu):
        return GyoumuError("HOSHU_CHECK", taishou=meta["jp"], riyuu=riyuu)

    if table in ("M_SHIIRE_TANKA", "M_HANBAI_TANKA"):
        t = await one(db, "SELECT houjin_id, torihikisaki_kbn FROM M_TORIHIKISAKI WHERE torihikisaki_id = $1",
                      [v.get("torihikisaki_id")])
        if t and t["houjin_id"] != v["houjin_id"]:
            raise ng("取引先がほかの法人のものです")
        if t and table == "M_HANBAI_TANKA" and t["torihikisaki_kbn"] not in ("CUSTOMER", "GROUP"):
            raise ng("販売単価の取引先は顧客かグループ会社です")
        i = await one(db, "SELECT houjin_id, kijun_tani FROM M_HINMOKU WHERE hinmoku_id = $1", [v.get("hinmoku_id")])
        if i and i["houjin_id"] != v["houjin_id"]:
            raise ng("品目がほかの法人のものです")
        if i and v.get("tani") and v["tani"] != i["kijun_tani"] and not await one(
                db, "SELECT 1 AS x FROM M_HINMOKU_TANI_KANSAN WHERE hinmoku_id = $1 AND tani = $2 AND sakujo_flg = 0",
                [v["hinmoku_id"], v["tani"]]):
            raise ng(f"単位 {v['tani']} は品目の基準単位（{i['kijun_tani']}）でも単位換算のある単位でもありません")
    else:
        k = await one(db, "SELECT houjin_id FROM M_KYOTEN WHERE kyoten_id = $1", [v.get("kyoten_id")])
        if k and k["houjin_id"] != v["houjin_id"]:
            raise ng("拠点がほかの法人のものです")
        ku = await one(db, "SELECT kyoten_id FROM M_SAGYOUKU WHERE sagyouku_id = $1", [v.get("sagyouku_id")])
        if ku and ku["kyoten_id"] != v.get("kyoten_id"):
            raise ng("作業区がその拠点のものではありません")


# ---------------------------------------------------------------------------
# 登録・変更・削除・複製
# ---------------------------------------------------------------------------
async def _hozon(db: Database, user: str, table: str, values: dict, row_id: int | None, shori: str,
                 out: dict | None = None) -> int:
    """1行を保存して ID を返す。out を渡すと、使用箇所の保存で移した行の数と移せずに残った行を
    out['tsukekae'] = {'utsushita','nokori'} に入れる。"""
    meta = hoshu_meta(table)
    cols = {c["col"]: c for c in meta["columns"]}
    row = None
    if row_id is not None:
        row = await one(db, f"SELECT * FROM {table} WHERE {meta['pk']} = $1 AND sakujo_flg = 0", [int(row_id)])
        if not row:
            raise GyoumuError("MASTER_NASHI", taishou=meta["jp"], cd=row_id)
    vals = {}
    for k, v in values.items():
        k = k.lower()
        if k in cols:
            vals[k] = _conv(cols[k], v)
    if table in SHOUNIN_TABLES:                       # 状態は承認（han_shounin）でだけ変える
        vals["joutai_kbn"] = row["joutai_kbn"] if row else "DRAFT"
    if table == "M_SOUCHI" and row is not None:       # 稼働状態は設備の画面でだけ変える（履歴と食い違わせない。DESIGN_NOTES 180）
        if vals.get("kadou_joutai_kbn") not in (None, row["kadou_joutai_kbn"]):
            raise GyoumuError("SOUCHI_JOUTAI_HOSHU_FUKA", souchi_cd=row["souchi_cd"],
                              joutai=label("KADOU_JOUTAI_KBN", row["kadou_joutai_kbn"]))
        vals["kadou_joutai_kbn"] = row["kadou_joutai_kbn"]
    merged = {**{c: (row or {}).get(c) for c in cols}, **vals}
    for c in meta["columns"]:
        if c["required"] and merged.get(c["col"]) is None:
            raise GyoumuError("HOSHU_HISSU", koumoku=c["jp"])
    await _han_kenshou(db, table, vals, row)
    if table in HAN_TABLES and (row is None or _han_taishou(table, merged)[1] != _han_taishou(table, row)[1]):
        # 新規（取込を含む）と対象を変える変更でも、作成中の版は対象ごとに1つ（DESIGN_NOTES 272）
        await _sakusei_chuu_nashi(db, table, merged, row[meta["pk"]] if row else None)
    await _genka_kenshou(db, table, meta, merged)
    await _step_kenshou(db, table, meta, merged)
    await _wariate_juufuku(db, table, merged, row)
    await genka.tanka_master_kakunin(db, table, row, merged)
    if row is not None:
        old = await _han_oya(db, table, {}, row)
        new = await _han_oya(db, table, vals, None)
        if new and new != old:
            await _han_kenshou(db, table, vals, None)
    keikaku = None
    if table == "M_BOP_SHIYOU_KASHO" and row is not None and merged.get("koutei_group_id"):
        # 工程グループを付け替えるときは、品目割当・拠点の上書き・入る工程を新しい版の同じ工程へ移す（DESIGN_NOTES 239）
        keikaku = await tsukekae_keikaku(db, row["bop_shiyou_kasho_id"], merged["koutei_group_id"])
        if keikaku["utsusenai"] and merged["koutei_group_id"] != row["koutei_group_id"]:
            g = await one(db, "SELECT koutei_group_cd, han FROM M_KOUTEI_GROUP WHERE koutei_group_id = $1",
                          [merged["koutei_group_id"]])
            shurui = utsusenai_shurui(keikaku["utsusenai_gyou"])
            raise GyoumuError("BOP_TSUKEKAE_FUKA", group=f"{g['koutei_group_cd']} 版{g['han']}" if g else "",
                              kensuu=sum(x["kensuu"] for x in keikaku["utsusenai"]),
                              koutei=utsusenai_bun(keikaku["utsusenai"]), shurui=shurui,
                              hazusu="その行" if "・" in shurui else shurui.replace("進み方の入る工程", "進み方の入る工程の指定"))
        if out is not None:
            out["tsukekae"] = {"utsushita": len(keikaku["utsusu"]), "nokori": keikaku["utsusenai"]}
    try:
        async with db.transaction():
            if row is None:
                rid = await insert(db, table, {k: v for k, v in vals.items() if v is not None}, user, shori)
                if table == "M_SOUCHI":                # 装置状態履歴の最初の行（DESIGN_NOTES 180）
                    await souchi.hajime(db, user, shori, rid)
                return rid
            await update(db, table, row[meta["pk"]], vals, user, shori)
            for t, rid, col, saki in (keikaku or {}).get("utsusu", []):
                await update(db, t, rid, {col: saki}, user, shori)
            return row[meta["pk"]]
    except DatabaseError as ex:
        raise _db_error(ex, meta["jp"]) from ex


async def _wariate_juufuku(db: Database, table: str, v: dict, row: dict | None) -> None:
    """品目割当：同じ工程に同じ品目（同じ投入・産出）がもうあれば、一意キーの重複の汎用の文ではなく、どの品目かと
    直し方を言う（BOP_WARIATE_JUUFUKU。DESIGN_NOTES 255）。"""
    if table != "M_BOP_HINMOKU_WARIATE" or not all(v.get(k) for k in ("bop_shiyou_kasho_id", "koutei_group_step_id",
                                                                        "tounyuu_sanshutsu_kbn", "hinmoku_id")):
        return
    x = await one(db, """SELECT w.bop_hinmoku_wariate_id, i.itm_cd, i.sub1 FROM M_BOP_HINMOKU_WARIATE w
                           JOIN M_HINMOKU i ON i.hinmoku_id = w.hinmoku_id
                          WHERE w.bop_shiyou_kasho_id = $1 AND w.koutei_group_step_id = $2 AND w.tounyuu_sanshutsu_kbn = $3
                            AND w.hinmoku_id = $4 AND w.sakujo_flg = 0 AND w.bop_hinmoku_wariate_id <> $5""",
                  [int(v["bop_shiyou_kasho_id"]), int(v["koutei_group_step_id"]), v["tounyuu_sanshutsu_kbn"],
                   int(v["hinmoku_id"]), int(row["bop_hinmoku_wariate_id"]) if row else 0])
    if x:
        raise GyoumuError("BOP_WARIATE_JUUFUKU", hinmoku=f"{x['itm_cd']}{(' ' + x['sub1']) if x['sub1'] else ''}",
                          kbn="投入・部材" if v["tounyuu_sanshutsu_kbn"] == "IN" else "産出")


async def _step_kenshou(db: Database, table: str, meta: dict, v: dict) -> None:
    """製品BOP の子が指す工程（ステップ）が、その使用箇所の工程グループの版のものか（品目割当・拠点の上書き・進み方の
    入る工程）。別の版のステップを指すと、木に出ないまま残る（DESIGN_NOTES 239）。"""
    if table in ("M_BOP_HINMOKU_WARIATE", "M_BOP_STEP_KYOTEN"):
        uid, sid = v.get("bop_shiyou_kasho_id"), v.get("koutei_group_step_id")
    elif table == "M_BOP_SENI":
        uid, sid = v.get("seni_saki_bop_shiyou_kasho_id"), v.get("seni_saki_koutei_group_step_id")
    else:
        return
    if not uid or not sid:
        return
    ok = await one(db, """SELECT 1 AS x FROM M_KOUTEI_GROUP_STEP s JOIN M_BOP_SHIYOU_KASHO u ON u.koutei_group_id = s.koutei_group_id
                           WHERE s.koutei_group_step_id = $1 AND u.bop_shiyou_kasho_id = $2 AND s.sakujo_flg = 0""",
                   [int(sid), int(uid)])
    if not ok:
        raise GyoumuError("HOSHU_CHECK", taishou=meta["jp"], riyuu="工程が、その工程グループの版の工程ではありません")


async def tsukekae_keikaku(db: Database, bop_shiyou_kasho_id: int, koutei_group_id: int) -> dict:
    """使用箇所（製品BOP の中の工程グループ）を工程グループ koutei_group_id（別の版など）に付け替えるとき、その使用箇所の
    品目割当・実施拠点の上書き・入ってくる進み方の「入る工程」を、どのステップへ移すかの見通し（DESIGN_NOTES 239）。

    移す先（1対1で、結果が一意に決まるものだけ。DESIGN_NOTES 248）：前の工程グループ（の版）ごと・工程（koutei_id）ごとに、
    前のステップと付け替え先のステップを組む。(1) ステップ番号が同じものを先に組む。(2) 残りは、個数が同じならステップ番号の
    順に組む。個数が違えば残りは組まない（移せない）。付け替え先のステップをすでに指している行はそのまま。
    ほかの前のステップと行き先が重なる（品目割当・拠点の上書きで、別の前のステップの行や、そのままの行と同じステップへ
    移ることになる）ものも移せない（黙って1つのステップにまとめない）。移す行が無い前のステップは組めなくても構わない。
    戻り値: {'wariate','kyoten','seni': 移す行の数, 'utsusu': [(表, 行の ID, 列, 移す先のステップ ID)],
             'utsusenai': [{'step_no','koutei_mei','riyuu','kensuu'}]（移せない工程と理由、行の数）,
             'utsusenai_gyou': [(表, 行の ID, 列, 今のステップ ID, 理由)]（移せない行）}
    """
    refs = []
    for t, col, cond in (("M_BOP_HINMOKU_WARIATE", "koutei_group_step_id", "bop_shiyou_kasho_id = $1"),
                         ("M_BOP_STEP_KYOTEN", "koutei_group_step_id", "bop_shiyou_kasho_id = $1"),
                         ("M_BOP_SENI", "seni_saki_koutei_group_step_id",
                          "seni_saki_bop_shiyou_kasho_id = $1 AND seni_saki_koutei_group_step_id IS NOT NULL")):
        for r in await db.query(f"SELECT {pk_column(t)} AS id, {col} AS sid FROM {t} WHERE {cond} AND sakujo_flg = 0 "
                                f"ORDER BY {pk_column(t)}", [int(bop_shiyou_kasho_id)]):
            refs.append((t, r["id"], col, r["sid"]))
    out = {"wariate": 0, "kyoten": 0, "seni": 0, "utsusu": [], "utsusenai": [], "utsusenai_gyou": []}
    if not refs:
        return out
    gid = int(koutei_group_id)
    ref_sids = int_array({r[3] for r in refs})
    # 付け替え先の版のステップ、指されているステップ、そのステップの工程グループ（前の版）の生きているステップ
    steps = await db.query("""SELECT s.koutei_group_step_id AS id, s.koutei_group_id AS gid, s.step_no, s.koutei_id, p.koutei_mei,
                                     s.sakujo_flg
                                FROM M_KOUTEI_GROUP_STEP s JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                               WHERE (s.sakujo_flg = 0 AND (s.koutei_group_id = $1 OR s.koutei_group_id IN (
                                         SELECT x.koutei_group_id FROM M_KOUTEI_GROUP_STEP x
                                          WHERE x.koutei_group_step_id = ANY($2::bigint[]))))
                                  OR s.koutei_group_step_id = ANY($2::bigint[])""", [gid, ref_sids])
    by_id = {s["id"]: s for s in steps}
    saki = sorted((s for s in steps if s["gid"] == gid and s["sakujo_flg"] == 0), key=lambda s: (s["step_no"], s["id"]))
    saki_ids = {s["id"] for s in saki}
    referenced = {r[3] for r in refs}
    # 前のステップ → (移す先のステップ ID か None, 理由)
    taiou: dict = {}
    for g in sorted({by_id[sid]["gid"] for sid in referenced if sid in by_id}):
        mae_all = [s for s in steps if s["gid"] == g and s["id"] not in saki_ids
                   and (s["sakujo_flg"] == 0 and g != gid or s["id"] in referenced)]
        for k in {s["koutei_id"] for s in mae_all}:
            mae = sorted((s for s in mae_all if s["koutei_id"] == k), key=lambda s: (s["step_no"], s["id"]))
            ato = [s for s in saki if s["koutei_id"] == k]
            if not ato:
                for s in mae:
                    taiou[s["id"]] = (None, RIYUU_NASHI)
                continue
            nokori_m, nokori_a = [], list(ato)
            for s in mae:          # (1) ステップ番号が同じもの（両方で1つずつのときだけ）
                a = [x for x in nokori_a if x["step_no"] == s["step_no"]]
                if len(a) == 1 and sum(1 for x in mae if x["step_no"] == s["step_no"]) == 1:
                    taiou[s["id"]] = (a[0]["id"], None)
                    nokori_a.remove(a[0])
                else:
                    nokori_m.append(s)
            if len(nokori_m) == len(nokori_a):     # (2) 残りは個数が同じなら順に
                for s, a in zip(nokori_m, nokori_a):
                    taiou[s["id"]] = (a["id"], None)
            else:
                for s in nokori_m:
                    taiou[s["id"]] = (None, RIYUU_AIMAI)
    # 行き先の重なり（品目割当・拠点の上書きはステップが行を区別するので、2つの前のステップを1つにまとめない）
    for t in ("M_BOP_HINMOKU_WARIATE", "M_BOP_STEP_KYOTEN"):
        mine = [r for r in refs if r[0] == t]
        saki_moto: dict = {}
        for _t, _rid, _col, sid in mine:
            if sid in saki_ids:
                saki_moto.setdefault(sid, set()).add(sid)
            elif taiou.get(sid, (None,))[0] is not None:
                saki_moto.setdefault(taiou[sid][0], set()).add(sid)
        for n, motos in saki_moto.items():
            if len(motos) > 1:
                for sid in motos - {n}:
                    taiou[(t, sid)] = (None, RIYUU_KASANARI)
    ng: dict = {}
    name = {"M_BOP_HINMOKU_WARIATE": "wariate", "M_BOP_STEP_KYOTEN": "kyoten", "M_BOP_SENI": "seni"}
    for t, rid, col, sid in refs:
        if sid in saki_ids:
            continue
        n, riyuu = taiou.get((t, sid)) or taiou.get(sid) or (None, RIYUU_NASHI)
        if n is not None:
            out["utsusu"].append((t, rid, col, n))
            out[name[t]] += 1
        else:
            moto = by_id.get(sid)
            k = (moto["step_no"], moto["koutei_mei"], riyuu) if moto else (0, "?", riyuu)
            ng[k] = ng.get(k, 0) + 1
            out["utsusenai_gyou"].append((t, rid, col, sid, riyuu))
    out["utsusenai"] = [{"step_no": k[0], "koutei_mei": k[1], "riyuu": k[2], "kensuu": n} for k, n in sorted(ng.items())]
    return out


RIYUU_NASHI = "同じ工程が無い"
RIYUU_AIMAI = "同じ工程が複数あり、対応が決まらない"
RIYUU_KASANARI = "移す先がほかの工程と重なる"


_UTSUSENAI_SHURUI = {"M_BOP_HINMOKU_WARIATE": "品目の割当", "M_BOP_STEP_KYOTEN": "実施拠点の上書き",
                     "M_BOP_SENI": "進み方の入る工程"}


def utsusenai_shurui(gyou: list) -> str:
    """移せない行の種類の文（「品目の割当」「実施拠点の上書き・進み方の入る工程」など。tsukekae_keikaku の utsusenai_gyou。
    DESIGN_NOTES 255）。"""
    ts = {g[0] for g in gyou}
    return "・".join(v for k, v in _UTSUSENAI_SHURUI.items() if k in ts) or "品目の割当"


def utsusenai_bun(utsusenai: list[dict]) -> str:
    """移せない工程の文（「40 メッキ・膜厚選別（同じ工程が無い）、…」）。"""
    return "、".join(f"{x['step_no']} {x['koutei_mei']}（{x['riyuu']}）" for x in utsusenai)


async def koritsu(db: Database, seihin_bop_id: int) -> list[dict]:
    """製品BOP の中で、使用箇所の工程グループの版に無いステップを指す行（品目割当・実施拠点の上書き・進み方の入る工程）。
    付け替えの前の不具合で残ったものを見つける（DESIGN_NOTES 239）。
    戻り値: [{'bop_shiyou_kasho_id','shiyou_jun','koutei_group_id','koutei_group_mei','kensuu'}]（使用順）"""
    return await db.query("""
        WITH x AS (
          SELECT w.bop_shiyou_kasho_id AS uid, w.koutei_group_step_id AS sid FROM M_BOP_HINMOKU_WARIATE w WHERE w.sakujo_flg = 0
          UNION ALL
          SELECT k.bop_shiyou_kasho_id, k.koutei_group_step_id FROM M_BOP_STEP_KYOTEN k WHERE k.sakujo_flg = 0
          UNION ALL
          SELECT r.seni_saki_bop_shiyou_kasho_id, r.seni_saki_koutei_group_step_id FROM M_BOP_SENI r
           WHERE r.sakujo_flg = 0 AND r.seni_saki_koutei_group_step_id IS NOT NULL)
        SELECT u.bop_shiyou_kasho_id, u.shiyou_jun, u.koutei_group_id, g.koutei_group_mei, count(*)::int AS kensuu
          FROM x JOIN M_BOP_SHIYOU_KASHO u ON u.bop_shiyou_kasho_id = x.uid
          JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = u.koutei_group_id
          LEFT JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_step_id = x.sid AND s.koutei_group_id = u.koutei_group_id
               AND s.sakujo_flg = 0
         WHERE u.seihin_bop_id = $1 AND u.sakujo_flg = 0 AND s.koutei_group_step_id IS NULL
         GROUP BY u.bop_shiyou_kasho_id, u.shiyou_jun, u.koutei_group_id, g.koutei_group_mei ORDER BY u.shiyou_jun""",
                          [int(seihin_bop_id)])


async def hoshu_hozon(db: Database, user: str, table: str, values: dict, row_id: int | None = None) -> dict:
    """1行を登録（row_id なし）または変更する。値は {列名（小文字）: 値}（画面の文字列でよい。型は列に合わせて変換）。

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
    """
    out: dict = {}
    async with db.transaction():
        rid = await _hozon(db, user, table, values, row_id, S_HOZON, out)
    return await hoshu_ichigyou(db, table, rid) | out


async def hoshu_sakujo(db: Database, user: str, table: str, row_id: int) -> dict:
    """1行を論理削除する。ほかの表から参照されていれば断る。戻り値: {'id'}
    例外: HOSHU_SANSHOU_ARI（参照されている。detail に {'sanshou': [(表の日本語名, 件数)]}）、HOSHU_HAN_KOTEI ほか"""
    meta = hoshu_meta(table)
    async with db.transaction():
        row = await one(db, f"SELECT * FROM {table} WHERE {meta['pk']} = $1 AND sakujo_flg = 0", [int(row_id)])
        if not row:
            raise GyoumuError("MASTER_NASHI", taishou=meta["jp"], cd=row_id)
        await _han_kenshou(db, table, {}, row)
        await genka.tanka_master_kakunin(db, table, row, None)
        ref = f"{table}.{meta['pk'].upper()}"
        found = []
        for t in _T.values():
            if t["phys"] == "T_SOUCHI_JOUTAI_RIREKI":   # 装置の状態履歴は装置と一緒に消す（DESIGN_NOTES 180）
                continue
            for c in t["columns"]:
                if c["ref"] == ref:
                    n = await one(db, f"SELECT count(*)::int AS n FROM {t['phys']} WHERE {c['phys']} = $1 AND sakujo_flg = 0",
                                  [int(row_id)])
                    if n and n["n"]:
                        found.append((t["jp"], n["n"]))
        if found:
            raise GyoumuError("HOSHU_SANSHOU_ARI", taishou=meta["jp"],
                              sanshou="、".join(f"{jp} {n}件" for jp, n in found[:5]))
        if table == "M_SOUCHI":
            for r in await db.query("SELECT souchi_joutai_rireki_id FROM T_SOUCHI_JOUTAI_RIREKI WHERE souchi_id = $1 "
                                    "AND sakujo_flg = 0", [int(row_id)]):
                await update(db, "T_SOUCHI_JOUTAI_RIREKI", r["souchi_joutai_rireki_id"], {"sakujo_flg": 1}, user, S_SAKUJO)
        await update(db, table, int(row_id), {"sakujo_flg": 1}, user, S_SAKUJO)
    return {"id": int(row_id)}


async def hoshu_fukusei(db: Database, table: str, row_id: int) -> dict:
    """複製の下書き：行の値から主キーを除いたもの（画面は新規のフォームに入れて、一意キーを直して登録する）。
    製品BOP・工程グループ・検査規格は子ごとの複製に han_shinki を使う。"""
    r = await hoshu_ichigyou(db, table, row_id)
    meta = hoshu_meta(table)
    out = {c["col"]: r.get(c["col"]) for c in meta["columns"]}
    for c in meta["columns"]:
        if c["kind"] == "ref":
            out[c["col"] + "__label"] = r.get(c["col"] + "__label")
    return out


# ---------------------------------------------------------------------------
# 版
# ---------------------------------------------------------------------------
def _han_taishou(table: str, v: dict) -> tuple[str, list]:
    """版の対象（製品BOP は品目、工程グループは法人＋コード、検査規格・作業標準は品目×工程）の条件と値。"""
    if table == "M_SEIHIN_BOP":
        return "hinmoku_id = $1", [v.get("hinmoku_id")]
    if table == "M_KOUTEI_GROUP":
        return "houjin_id = $1 AND koutei_group_cd = $2", [v.get("houjin_id"), v.get("koutei_group_cd")]
    return "hinmoku_id = $1 AND koutei_id = $2", [v.get("hinmoku_id"), v.get("koutei_id")]


async def _sakusei_chuu_nashi(db: Database, table: str, v: dict, jibun: int | None = None) -> None:
    """同じ対象に作成中の版（jibun の行を除く）があれば HOSHU_HAN_SAKUSEI_CHUU_ARI（作成中の版は対象ごとに1つ。
    han_shinki と、マスタ保守の新規・取込・対象を変える変更。DESIGN_NOTES 251・272）。"""
    key_sql, key = _han_taishou(table, v)
    if any(x is None for x in key):
        return
    d = await one(db, f"SELECT {pk_column(table)} AS id, han FROM {table} WHERE {key_sql} AND joutai_kbn = 'DRAFT' "
                      f"AND sakujo_flg = 0 AND {pk_column(table)} <> {int(jibun or 0)} ORDER BY han DESC LIMIT 1", key)
    if d:
        raise GyoumuError("HOSHU_HAN_SAKUSEI_CHUU_ARI", taishou=_T[table]["jp"], han=d["han"], draft_id=d["id"])


async def han_shinki(db: Database, user: str, table: str, row_id: int, *, tekiyou_kaishi_bi: str | None = None) -> dict:
    """新しい版を作る（今の版を子ごとコピーし、版＝同じ対象の最大＋1、状態＝作成中）。

    製品BOP：使用箇所・実施拠点の上書き・品目割当・遷移ルール。工程グループ：ステップ・グループ内遷移。検査規格：検査項目。
    作業標準：手順。作った版は承認するまで使われない（検査規格・作業標準も同じ。DESIGN_NOTES 220）。
    同じ対象（製品BOP は品目、工程グループは法人＋コード、検査規格・作業標準は品目×工程）に作成中の版があれば作らない
    （作成中の版は対象ごとに1つ。2つあると、片方を承認した後にもう片方を承認したとき、先に承認した変更が黙って消えるため。
    DESIGN_NOTES 251）。
    tekiyou_kaishi_bi を渡すと、新しい版の適用開始日をその日にする（製品BOP・工程グループ。新規の入力から「写して作る」とき。
    DESIGN_NOTES 254）。
    戻り値: {'id': 新しい版の ID, 'han'}
    例外: HOSHU_HAN_SAKUSEI_CHUU_ARI（作成中の版がある。detail に {'draft_id','han'}）
    """
    if table not in HAN_TABLES:
        raise GyoumuError("HOSHU_TAISHOU_GAI", table=table)
    async with db.transaction():
        src = await hoshu_ichigyou(db, table, row_id)
        cols = [c["col"] for c in hoshu_meta(table)["columns"]]
        base = {c: src[c] for c in cols}
        key_sql, key = _han_taishou(table, src)
        await _sakusei_chuu_nashi(db, table, src)
        m = await one(db, f"SELECT max(han) AS m FROM {table} WHERE {key_sql}", key)
        han = int(m["m"] or 0) + 1
        base["han"] = han
        base["joutai_kbn"] = "DRAFT"
        if tekiyou_kaishi_bi not in (None, "") and "tekiyou_kaishi_bi" in base:
            base["tekiyou_kaishi_bi"] = _conv(next(c for c in hoshu_meta(table)["columns"] if c["col"] == "tekiyou_kaishi_bi"),
                                              tekiyou_kaishi_bi)
        new_id = await insert(db, table, {k: v for k, v in base.items() if v is not None}, user, S_HAN)

        async def copy(child: str, fk: str, old: int, new: int, remap: dict | None = None) -> dict:
            mp = {}
            ccols = [c["col"] for c in hoshu_meta(child)["columns"]]
            for r in await db.query(f"SELECT * FROM {child} WHERE {fk} = $1 AND sakujo_flg = 0 ORDER BY {pk_column(child)}",
                                    [old]):
                v = {c: r[c] for c in ccols}
                v[fk] = new
                for col, m2 in (remap or {}).items():
                    if v.get(col) in m2:
                        v[col] = m2[v[col]]
                mp[r[pk_column(child)]] = await insert(db, child, {k: x for k, x in v.items() if x is not None}, user, S_HAN)
            return mp

        if table == "M_SEIHIN_BOP":
            um = await copy("M_BOP_SHIYOU_KASHO", "seihin_bop_id", row_id, new_id)
            for child in ("M_BOP_STEP_KYOTEN", "M_BOP_HINMOKU_WARIATE"):
                for old_u, new_u in um.items():
                    await copy(child, "bop_shiyou_kasho_id", old_u, new_u)
            await copy("M_BOP_SENI", "seihin_bop_id", row_id, new_id,
                       {"seni_moto_bop_shiyou_kasho_id": um, "seni_saki_bop_shiyou_kasho_id": um})
        elif table == "M_KOUTEI_GROUP":
            sm = await copy("M_KOUTEI_GROUP_STEP", "koutei_group_id", row_id, new_id)
            await copy("M_KOUTEI_GROUP_SENI", "koutei_group_id", row_id, new_id,
                       {"seni_moto_koutei_group_step_id": sm, "seni_saki_koutei_group_step_id": sm})
        elif table == "M_KENSA_KIKAKU":
            await copy("M_KENSA_KIKAKU_KOUMOKU", "kensa_kikaku_id", row_id, new_id)
        else:
            await copy("M_SAGYOU_HYOUJUN_TEJUN", "sagyou_hyoujun_id", row_id, new_id)
    return {"id": new_id, "han": han}


async def han_shounin(db: Database, user: str, table: str, row_id: int) -> dict:
    """作成中の版を承認する（製品BOP・工程グループ・検査規格・作業標準）。同じ対象（製品BOP は品目、工程グループは法人＋
    コード、検査規格・作業標準は品目×工程）の承認済の版は廃止にする。承認したその場で有効な版が切り替わる（DESIGN_NOTES 220・221）。

    検証: 製品BOPは使用箇所が1つ以上で、使う工程グループに作成中の版が無く、工程グループの版に無い工程を指す行（koritsu）が
    無いこと。工程グループはステップ、検査規格は検査項目が
    1つ以上。製品BOP・工程グループは適用開始日が法人の今日（法人の基準タイムゾーンの暦日）以前であること（空なら今日を入れる）。
    戻り値: {'id','haishi': [廃止にした版の ID],
             'kyuuhan_shiji': [廃止にした製品BOP の版で登録した未完了の製造指示の番号]（製品BOP のとき。旧版のまま作り切れる。
             DESIGN_NOTES 219）}
    例外: HOSHU_HAN_KOTEI（作成中でない）、HOSHU_HAN_MIKANSEI、HOSHU_HAN_TEKIYOU_MIRAI、HOSHU_HAN_GROUP_SAKUSEI_CHUU、
          HOSHU_HAN_KORITSU
    """
    if table not in SHOUNIN_TABLES:
        raise GyoumuError("HOSHU_TAISHOU_GAI", table=table)
    pk = pk_column(table)
    async with db.transaction():
        r = await hoshu_ichigyou(db, table, row_id)
        if r["joutai_kbn"] != "DRAFT":
            raise GyoumuError("HOSHU_HAN_KOTEI", taishou=_T[table]["jp"], joutai=JOUTAI_MEI.get(r["joutai_kbn"], r["joutai_kbn"]))
        if table == "M_SEIHIN_BOP":
            ko, key_sql, key = ("M_BOP_SHIYOU_KASHO", "seihin_bop_id", "工程グループ"), "hinmoku_id = $1", [r["hinmoku_id"]]
        elif table == "M_KOUTEI_GROUP":
            ko, key_sql, key = (("M_KOUTEI_GROUP_STEP", "koutei_group_id", "工程"),
                                "houjin_id = $1 AND koutei_group_cd = $2", [r["houjin_id"], r["koutei_group_cd"]])
        else:                                                  # 検査規格・作業標準：品目×工程
            ko = ("M_KENSA_KIKAKU_KOUMOKU", "kensa_kikaku_id", "検査項目") if table == "M_KENSA_KIKAKU" else None
            key_sql, key = "hinmoku_id = $1 AND koutei_id = $2", [r["hinmoku_id"], r["koutei_id"]]
        if ko:
            n = await one(db, f"SELECT count(*)::int AS n FROM {ko[0]} WHERE {ko[1]} = $1 AND sakujo_flg = 0", [row_id])
            if not n["n"]:
                raise GyoumuError("HOSHU_HAN_MIKANSEI", riyuu=f"{ko[2]}がありません")
        vals: dict = {"joutai_kbn": "APPROVED"}
        if table in TEKIYOU_TABLES:
            h = await one(db, "SELECT kijun_timezone FROM M_HOUJIN WHERE houjin_id = $1", [r["houjin_id"]])
            kyou = kyoten_kyou(h["kijun_timezone"] if h else None)
            bi = str(r["tekiyou_kaishi_bi"])[:10] if r["tekiyou_kaishi_bi"] else None
            if bi is None:
                vals["tekiyou_kaishi_bi"] = kyou          # 有効になった日の記録（DESIGN_NOTES 221）
            elif bi > kyou:
                raise GyoumuError("HOSHU_HAN_TEKIYOU_MIRAI", taishou=_T[table]["jp"], han=r["han"], tekiyou_kaishi_bi=bi,
                                  kyou=kyou)
        if table == "M_SEIHIN_BOP":
            gs = await db.query("""SELECT DISTINCT g.koutei_group_cd, g.han FROM M_BOP_SHIYOU_KASHO u
                                     JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = u.koutei_group_id
                                    WHERE u.seihin_bop_id = $1 AND u.sakujo_flg = 0 AND g.joutai_kbn = 'DRAFT'
                                    ORDER BY g.koutei_group_cd, g.han""", [row_id])
            if gs:
                i = await one(db, "SELECT itm_cd FROM M_HINMOKU WHERE hinmoku_id = $1", [r["hinmoku_id"]])
                raise GyoumuError("HOSHU_HAN_GROUP_SAKUSEI_CHUU", itm_cd=i["itm_cd"] if i else r["hinmoku_id"], han=r["han"],
                                  groups="、".join(f"{g['koutei_group_cd']} 版{g['han']}" for g in gs))
            ko_ = await koritsu(db, row_id)          # 工程グループの版に無い工程を指す行（DESIGN_NOTES 239）
            if ko_:
                utsuru = nokoru = 0
                for x in ko_:
                    k = await tsukekae_keikaku(db, x["bop_shiyou_kasho_id"], x["koutei_group_id"])
                    utsuru += len(k["utsusu"])
                    nokoru += len(k["utsusenai_gyou"])
                uchiwake = "・".join(([f"「直す」で保存し直すと移るもの {utsuru} 件"] if utsuru else [])
                                    + ([f"移せないもの {nokoru} 件（製品構成のその工程グループで外せます）"] if nokoru else []))
                raise GyoumuError("HOSHU_HAN_KORITSU", kensuu=sum(x["kensuu"] for x in ko_), uchiwake=uchiwake,
                                  basho="、".join(f"{x['shiyou_jun']} {x['koutei_group_mei']}" for x in ko_))
        others = await db.query(f"SELECT {pk} AS id FROM {table} WHERE {key_sql} AND joutai_kbn = 'APPROVED' "
                                f"AND sakujo_flg = 0 AND {pk} <> ${len(key) + 1}", key + [row_id])
        for o in others:
            await update(db, table, o["id"], {"joutai_kbn": "OBSOLETE"}, user, S_HAN)
        await update(db, table, row_id, vals, user, S_HAN)
        kyuuhan = []
        if table == "M_SEIHIN_BOP" and others:
            kyuuhan = [x["seizou_shiji_no"] for x in await db.query(
                """SELECT seizou_shiji_no FROM T_SEIZOU_SHIJI WHERE seihin_bop_id = ANY($1::bigint[]) AND joutai_kbn = 'OPEN'
                     AND sakujo_flg = 0 ORDER BY seizou_shiji_no""", [int_array({o["id"] for o in others})])]
    return {"id": row_id, "haishi": [o["id"] for o in others], "kyuuhan_shiji": kyuuhan}


# ---------------------------------------------------------------------------
# 一括取込・テンプレート
# ---------------------------------------------------------------------------
def _header_map(table: str, header: list[str]) -> tuple[dict[int, dict], list[str]]:
    meta = hoshu_meta(table)
    by = {}
    for c in meta["columns"]:
        by[c["jp"]] = c
        by[re.sub(r"（.*?）", "", c["jp"])] = c
        by[c["col"]] = c
        by[c["col"].upper()] = c
    mp, mushi = {}, []
    for i, h in enumerate(header):
        c = by.get((h or "").strip()) or by.get(re.sub(r"（.*?）", "", (h or "").strip()))
        if c:
            mp[i] = c
        elif h:
            mushi.append(h)
    return mp, mushi


async def _resolve_ref(db: Database, c: dict, v: str, cache: dict) -> int | None:
    if v in (None, ""):
        return None
    t = c["ref_table"]
    if t not in cache:
        cache[t] = await hoshu_sentakushi(db, t)
    hits = [r for r in cache[t] if r["cd"] == v] or [r for r in cache[t] if r["label"] == v]
    if len(hits) == 1:
        return hits[0]["value"]
    if not hits and re.fullmatch(r"\d+", str(v)):       # コードにもラベルにも当たらない数字だけの値は ID（DESIGN_NOTES 156）
        if any(int(r["value"]) == int(v) for r in cache[t]):
            return int(v)
        raise GyoumuError("HOSHU_ATAI_FUSEI", koumoku=c["jp"], atai=v, riyuu="見つかりません")
    raise GyoumuError("HOSHU_ATAI_FUSEI", koumoku=c["jp"], atai=v,
                      riyuu="同じコードが複数あります。ID か表示名で指定してください" if hits else "見つかりません")


async def torikomi(db: Database, user: str, table: str, header: list[str], rows: list[list[str]]) -> dict:
    """一括取込（Excel・CSV を torikomi.read_table で読んだもの）。見出し＝列の日本語名か物理名（知らない見出しは無視）。
    参照の列は ID・コード（拠点コードなど）・表示名のどれでもよい。区分はコードか表示名。
    一意キーの列がそろっていて既存の行と一致すれば変更、無ければ登録。1行でも失敗したら全部戻す。

    戻り値: {'touroku','koushin','mushi': [無視した見出し]}
    例外: HOSHU_TORIKOMI_ERR（detail の errors＝['3行目：…']。最初の10件）
    """
    meta = hoshu_meta(table)
    mp, mushi = _header_map(table, header)
    if not mp:
        raise GyoumuError("HOSHU_TORIKOMI_ERR", kensuu=0, ichiran="見出しが表の項目と合いません", errors=[])
    key = next((u for u in meta["uniques"] if all(any(c["col"] == k for c in mp.values()) for k in u)), None)
    cache: dict = {}
    errors: list[str] = []
    n_new = n_upd = 0
    async with db.transaction():
        for i, r in enumerate(rows):
            line = i + 2
            try:
                vals = {}
                for idx, c in mp.items():
                    v = r[idx] if idx < len(r) else ""
                    vals[c["col"]] = await _resolve_ref(db, c, v, cache) if c["kind"] == "ref" else v
                row_id = None
                if key:
                    conv = {k: _conv(next(c for c in meta["columns"] if c["col"] == k),
                                     vals[k] if not isinstance(vals[k], str) else vals[k]) for k in key}
                    if all(v is not None for v in conv.values()):
                        cond = " AND ".join(f"{k} = ${j + 1}" for j, k in enumerate(key))
                        ex = await one(db, f"SELECT {meta['pk']} AS id FROM {table} WHERE {cond} AND sakujo_flg = 0",
                                       list(conv.values()))
                        row_id = ex["id"] if ex else None
                await _hozon(db, user, table, vals, row_id, S_TORIKOMI)
                if row_id:
                    n_upd += 1
                else:
                    n_new += 1
            except GyoumuError as ge:
                errors.append(f"{line}行目：{ge.message}")
        if errors:
            raise GyoumuError("HOSHU_TORIKOMI_ERR", kensuu=len(errors), ichiran=" ／ ".join(errors[:3]), errors=errors[:10])
    return {"touroku": n_new, "koushin": n_upd, "mushi": mushi}


async def template_csv(db: Database, table: str, *, data: bool = True) -> tuple[str, bytes]:
    """取込用のテンプレート（見出し＝列の日本語名。data=True なら今の行も。参照はコードがあればコード、無ければ ID）。
    戻り値: (ファイル名, CSV のバイト列 UTF-8 BOM つき)"""
    meta = hoshu_meta(table)
    header = [c["jp"] for c in meta["columns"]]
    body = []
    if data:
        res = await hoshu_ichiran(db, table, limit=5000)
        cache: dict = {}
        for r in res["rows"]:
            line = []
            for c in meta["columns"]:
                v = r.get(c["col"])
                if c["kind"] == "ref" and v is not None:
                    t = c["ref_table"]
                    if t not in cache:
                        cache[t] = {x["value"]: x for x in await hoshu_sentakushi(db, t)}
                    x = cache[t].get(v)
                    cds = [y for y in cache[t].values() if x and y["cd"] == x["cd"]]
                    v = x["cd"] if x and x["cd"] and len(cds) == 1 else v
                line.append(v)
            body.append(line)
    return f"{table}.csv", write_csv(header, body)
