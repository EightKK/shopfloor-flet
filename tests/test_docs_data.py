"""設計閲覧画面の内容データの整合（実装済みスキーマ・資産ファイルとの突き合わせ）。"""
import re
from pathlib import Path

from genpin.docs_data import bpmn_data, diagrams, functions, glossary, overview, tables

ROOT = Path(__file__).resolve().parents[1]
TBL = {t["phys"]: t for t in tables.TABLES}


def test_table_count_matches_schema():
    sql = (ROOT / "src/genpin/schema/schema.sql").read_text(encoding="utf-8")
    assert tables.TABLE_COUNT == len(re.findall(r"^CREATE TABLE ", sql, re.M)) == 74   # 製造指示充当・かんばん設定を足した（DESIGN_NOTES 182・186）
    assert tables.VIEW_COUNT == len(re.findall(r"^CREATE VIEW ", sql, re.M)) == 2


def test_columns_match_schema():
    sql = (ROOT / "src/genpin/schema/schema.sql").read_text(encoding="utf-8")
    common = {c["phys"] for c in tables.COMMON_COLUMNS}
    for m in re.finditer(r"CREATE TABLE (\w+) \((.*?)\n\);", sql, re.S):
        cols = [ln.strip().split()[0] for ln in m.group(2).splitlines()
                if ln.strip() and not ln.strip().startswith("CONSTRAINT")]
        assert [c for c in cols if c not in common] == [c["phys"] for c in TBL[m.group(1)]["columns"]], m.group(1)
        assert all(c["jp"] for c in TBL[m.group(1)]["columns"])


def test_glossary_refs_exist():
    for t in glossary.TERMS:
        for p in t["tables"]:
            assert p in TBL, (t["term"], p)
        for p, c in t["columns"]:
            assert c in {x["phys"] for x in TBL[p]["columns"]}, (t["term"], p, c)


def test_functions_screens():
    """機能一覧の各機能は、このアプリにある画面を指す。"""
    import importlib

    for f in functions.FUNCTIONS:
        assert f["domain"] in dict(tables.DOMAINS)
        assert f["screen"] in functions.SCREENS, f["name"]
    for mod in functions.SCREENS:
        assert importlib.util.find_spec(f"genpin.ui.screens.{mod}") is not None, mod


def test_docs_only_about_this_app():
    """設計情報（手書きの概要・機能一覧・用語集）には、このアプリに無い構成や元の設計書の話を書かない。"""
    import inspect

    ng = re.compile(r"Jigworks|Nuxt|Snowflake|Aurora|段階[1-3１-３]|段階導入|設計書|受入基準|本番|PLM|回線断")
    for mod in (overview, functions, glossary, tables):   # tables は docs/DATA_MODEL.md から生成
        hits = ng.findall(inspect.getsource(mod))
        assert not hits, (mod.__name__, hits)


def test_assets_exist():
    for f in bpmn_data.FLOWS:
        assert (ROOT / "assets" / f["svg"]).exists()
        assert (ROOT / "assets" / f["asset"]).read_text(encoding="utf-8") == f["xml"]
    for f in diagrams.CONCEPT_FIGURES + diagrams.ER_FIGURES:
        svg = (ROOT / "assets" / f["svg"]).read_text(encoding="utf-8")
        assert "<marker" not in svg and "var(" not in svg
        assert all(ff == "NotoSansJP" for ff in re.findall(r'font-family="([^"]+)"', svg))
    assert len(overview.SECTIONS) >= 6


def test_diagrams_generated_from_design_doc():
    """図（SVG と diagrams.py）は docs/DIAGRAMS.md から gen_docs_diagrams.py で作ったものと一致する（作り直し忘れが無い）。"""
    import sys
    sys.path.insert(0, str(ROOT / "tools"))
    import gen_docs_diagrams
    for path, text in gen_docs_diagrams.generate().items():
        assert path.read_text(encoding="utf-8") == text, path.name


def test_every_table_on_an_er_figure():
    """すべての表・ビューが、どれかの ER 図に載っている（設計閲覧で表から図へたどれる）。"""
    on_fig = {t for f in diagrams.ER_FIGURES for t in f["tables"]}
    assert set(TBL) <= on_fig, sorted(set(TBL) - on_fig)
    assert "M_SAGYOU_HYOUJUN" in next(f for f in diagrams.ER_FIGURES if f["id"] == "dm_er_m2")["tables"]
