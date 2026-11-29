#!/usr/bin/env python3
"""テーブル定義（設計閲覧画面の「ER図・テーブル定義」）のデータを生成する。手書きしない。

    python3 tools/gen_docs_data.py

入力
  - src/genpin/schema/schema.sql（実装済みのスキーマ。列・型・NOT NULL・既定値・PK・FK・一意インデックスの正本）
  - docs/DATA_MODEL.md（データモデル設計書。論理名・ドメイン・説明・補った列・共通列の説明・命名規約・設計規約・整合性の制約）
  - src/genpin/schema/codes.py（区分値と表示名）
出力
  - src/genpin/docs_data/tables.py

schema.sql と DATA_MODEL.md の列が食い違う（どちらかにしか無い列がある）と止まる。
"""
from __future__ import annotations

import html
import pprint
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).parent))
import design_doc  # noqa: E402
import gen_ddl  # noqa: E402
from genpin.schema import codes as C  # noqa: E402

SCHEMA = ROOT / "src" / "genpin" / "schema" / "schema.sql"
OUT = ROOT / "src" / "genpin" / "docs_data" / "tables.py"

DOMAINS = [("master", "マスタ"), ("exec", "実行"), ("stock", "在庫・系譜"), ("common", "共通")]

def strip(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s))


# ---------------------------------------------------------------- schema.sql
def parse_schema(sql: str):
    tables: dict[str, dict] = {}
    comment = ""
    cur = None
    for raw in sql.splitlines():
        line = raw.rstrip()
        if cur is None:
            if line.startswith("-- "):
                comment = line[3:]
            m = re.match(r"CREATE TABLE (\w+) \($", line)
            if m:
                cur = dict(name=m.group(1), comment=comment, columns=[], checks=[])
                tables[cur["name"]] = cur
            continue
        if line == ");":
            cur = None
            continue
        body = line.strip().rstrip(",")
        if body.startswith("CONSTRAINT"):
            m = re.match(r"CONSTRAINT \w+ CHECK \((.*)\)$", body)
            if m:
                cur["checks"].append(m.group(1))
            continue
        m = re.match(r"(\w+) (.+)$", body)
        name, rest = m.group(1), m.group(2)
        pk = "PRIMARY KEY" in rest
        typ = re.split(r" NOT NULL| DEFAULT| GENERATED| PRIMARY", rest)[0].strip()
        dm = re.search(r"DEFAULT (.+)$", rest)
        cur["columns"].append(dict(
            name=name, type=typ, pk=pk, identity="IDENTITY" in rest,
            not_null=pk or "NOT NULL" in rest,
            default=(dm.group(1) if dm and "IDENTITY" not in rest else None)))
    fks = {}
    for m in re.finditer(r"ALTER TABLE (\w+) ADD CONSTRAINT \w+ FOREIGN KEY \((\w+)\) REFERENCES (\w+) \((\w+)\);", sql):
        fks[(m.group(1), m.group(2))] = (m.group(3), m.group(4))
    uniques: dict[str, list[list[str]]] = {}
    for m in re.finditer(r"CREATE UNIQUE INDEX \w+ ON (\w+) \(([^)]*)\) WHERE SAKUJO_FLG = 0;", sql):
        uniques.setdefault(m.group(1), []).append([c.strip() for c in m.group(2).split(",")])
    views = {}
    for m in re.finditer(r"CREATE VIEW (\w+) AS\n(.*?);\n", sql, re.S):
        views[m.group(1)] = m.group(2)
    excl = re.findall(r"ALTER TABLE (\w+) ADD CONSTRAINT (\w+) EXCLUDE USING gist \((.*?)\) WHERE", sql)
    triggers = re.findall(r"CREATE TRIGGER \w+ BEFORE UPDATE OF SAKUJO_FLG ON (\w+)", sql)
    return tables, fks, uniques, views, excl, triggers


def view_columns(body: str) -> list[str]:
    """ビューの SELECT 句（最初の UNION 枝）から出力列名を取る。"""
    first = body.split("UNION ALL")[0]
    sel = re.search(r"SELECT(.*?)\n\s*FROM", first, re.S).group(1)
    cols = []
    for part in re.split(r",\s*\n", sel):
        part = part.strip()
        m = re.search(r"AS (\w+)$", part)
        cols.append(m.group(1) if m else part.split(".")[-1])
    return cols


# ---------------------------------------------------------------- build
def main():
    dm = design_doc.load()
    domain_of = {phys: e["domain"] for phys, e in dm.ALL.items()}
    sql = SCHEMA.read_text(encoding="utf-8")
    stables, fks, uniques, views, excl, triggers = parse_schema(sql)
    common_names = [c[0] for c in gen_ddl.COMMON_COLUMNS]
    errors = []
    out_tables = []
    for phys, e in dm.ALL.items():
        is_view = phys.startswith("V_")
        cols_dm, uks_dm = gen_ddl.parse_entity(e)
        jp_of = {c["name"]: c["jp"] for c in cols_dm}
        vals_dm = {c["name"]: c["values"] for c in cols_dm}
        extra = dict(dm.EXTRA_COLUMNS.get(phys, []))
        if is_view:
            if phys not in views:
                errors.append(f"view {phys} not in schema.sql")
                continue
            impl_cols = view_columns(views[phys])
            columns = []
            for n in impl_cols:
                sh = C.column_shubetsu(phys, n)
                columns.append(dict(
                    jp=jp_of.get(n) or {"HASSEIMOTO_ID": "発生元ID", "HASSEI_NICHIJI": "発生日時",
                                         "HINSHITSU_JOUTAI_KBN": "品質状態", "HORYUU_FLG": "保留フラグ",
                                         "LOT_SUU": "ロット数"}.get(n, n),
                    phys=n, type="", key="", not_null=False, default=None,
                    codes=[(c, ja) for c, ja, _en in C.CODES[sh]] if sh else [],
                    code_shubetsu=sh or "", ref="", desc="ビューの列", added=n not in jp_of))
            out_tables.append(dict(phys=phys, jp=e["jp"].replace("（ビュー）", ""), domain=domain_of[phys], kind="view",
                                   note=e["note"], columns=columns, uniques=[], sql="CREATE VIEW " + phys + " AS\n" + views[phys].strip() + ";",
                                   checks=[]))
            continue
        st = stables.get(phys)
        if st is None:
            errors.append(f"table {phys} not in schema.sql")
            continue
        impl = [c for c in st["columns"] if c["name"] not in common_names]
        impl_names = [c["name"] for c in impl]
        design_names = [c["name"] for c in cols_dm] + list(extra)
        if sorted(impl_names) != sorted(design_names):
            errors.append(f"{phys}: schema.sql {sorted(set(impl_names) - set(design_names))} / "
                          f"design {sorted(set(design_names) - set(impl_names))}")
        uk_members = {c for uk in uniques.get(phys, []) for c in uk}
        single_uk = {uk[0] for uk in uniques.get(phys, []) if len(uk) == 1}
        columns = []
        for c in impl:
            n = c["name"]
            marks = []
            if c["pk"]:
                marks.append("PK")
            if (phys, n) in fks:
                marks.append("FK")
            if n in uk_members:
                marks.append("UK")
            sh = C.column_shubetsu(phys, n)
            jp = jp_of.get(n) or extra.get(n) or ""
            if jp.startswith("（一意キー"):
                jp = ""
            desc = []
            if (phys, n) in fks:
                rt, rc = fks[(phys, n)]
                desc.append(f"参照先 {rt}.{rc}（{dm.ALL[rt]['jp']}）")
            if n in uk_members and n not in single_uk:
                desc.append("複合一意キーの構成列")
            if c["identity"]:
                desc.append("自動採番（IDENTITY）")
            if c["default"] and not c["identity"]:
                desc.append(f"既定値 {c['default']}")
            if n in extra:
                desc.append("実装で補った列（設計メモ参照）")
            supp = C.SUPPLEMENTED.get(sh or "", [])
            if supp:
                desc.append("実装で補った区分値：" + "、".join(supp))
            columns.append(dict(
                jp=jp, phys=n, type=c["type"], key="/".join(marks), not_null=c["not_null"],
                default=c["default"], codes=[(cd, ja) for cd, ja, _en in C.CODES[sh]] if sh else [],
                code_shubetsu=sh or "", ref=("{}.{}".format(*fks[(phys, n)]) if (phys, n) in fks else ""),
                desc="。".join(desc), added=n in extra))
            if not jp:
                errors.append(f"{phys}.{n}: 論理名が無い")
        checks = [ck for ck in st["checks"] if " IN (" not in ck]
        for t, cname, expr in excl:
            if t == phys:
                checks.append(f"排他制約 {cname}：{expr}")
        if phys in triggers:
            checks.append("論理削除のガード（トリガー FN_SAKUJO_GUARD）：取消取引を経ずに SAKUJO_FLG＝1 にできない")
        out_tables.append(dict(
            phys=phys, jp=e["jp"], domain=domain_of[phys], kind="table", note=e["note"] or st["comment"],
            columns=columns, uniques=uniques.get(phys, []), sql="", checks=checks))
    extra_tables = set(stables) - set(dm.ALL)
    if extra_tables:
        errors.append(f"schema.sql only: {sorted(extra_tables)}")
    if errors:
        for e in errors:
            print("ERROR", e)
        sys.exit(1)

    common = []
    for n, ddl, jp in gen_ddl.COMMON_COLUMNS:
        typ = re.split(r" NOT NULL| DEFAULT", ddl)[0]
        dflt = re.search(r"DEFAULT (.+)$", ddl)
        if n not in dm.COMMON_COLS:
            sys.exit(f"ERROR 共通列 {n} の説明が DATA_MODEL.md に無い")
        common.append(dict(jp=jp, phys=n, type=typ, not_null=True, default=dflt.group(1) if dflt else None,
                           desc=strip(dm.COMMON_COLS[n])))
    naming = [dict(item=a, rule=strip(b), example=strip(c)) for a, b, c in dm.NAMING]
    common_rules = [dict(item=a, rule=strip(b)) for a, b in dm.COMMON_RULES]
    conventions = [dict(item=a, rule=strip(b), example=strip(c)) for a, b, c in dm.CONV]
    constraints = [dict(item=a, rule=strip(b), how=strip(c)) for a, b, c in dm.CONS]

    n_tables = sum(1 for t in out_tables if t["kind"] == "table")
    n_views = sum(1 for t in out_tables if t["kind"] == "view")
    head = ('"""テーブル定義の画面用データ。tools/gen_docs_data.py が schema.sql・DATA_MODEL.md・codes.py から生成。'
            '手で直さないこと。"""\n\n')
    body = [
        f"DOMAINS = {DOMAINS!r}\n",
        f"TABLE_COUNT = {n_tables}\nVIEW_COUNT = {n_views}\n",
        f"COMMON_COLUMNS = {pprint.pformat(common, width=120, sort_dicts=False)}\n",
        f"NAMING = {pprint.pformat(naming, width=120, sort_dicts=False)}\n",
        f"COMMON_RULES = {pprint.pformat(common_rules, width=120, sort_dicts=False)}\n",
        f"CONVENTIONS = {pprint.pformat(conventions, width=120, sort_dicts=False)}\n",
        f"CONSTRAINTS = {pprint.pformat(constraints, width=120, sort_dicts=False)}\n",
        f"TABLES = {pprint.pformat(out_tables, width=120, sort_dicts=False)}\n",
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes((head + "\n".join(body)).encode("utf-8"))
    ncols = sum(len(t["columns"]) for t in out_tables if t["kind"] == "table")
    print(f"wrote {OUT.relative_to(ROOT)}: tables={n_tables} views={n_views} columns={ncols} (+ common 7 each)")


if __name__ == "__main__":
    main()
