"""データモデル設計書（docs/DATA_MODEL.md）を読む。gen_ddl.py・gen_docs_data.py が使う。

設計書の書き方は DATA_MODEL.md の冒頭にある。ここではそれを次の形に読み替える。

- ALL      … {物理名: {"phys", "jp", "note", "attrs", "domain"}}（表とビュー。書いた順）
- MASTER / EXEC / STOCK / COMMON … ドメインごとの同じ要素の list
- EXTRA_COLUMNS … {物理名: [(列, 論理名)]}（「補」の印の列。設計の後で実装に合わせて補った列）
- NAMING / COMMON_RULES / CONV / CONS … 規約の表（行のタプルの list）
- COMMON_COLS … {共通列の物理名: 説明}
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "docs" / "DATA_MODEL.md"

DOMAIN_KEYS = ("master", "exec", "stock", "common")
DOMAIN_RE = re.compile(r"^## .*（(master|exec|stock|common)）\s*$")
ENTITY_RE = re.compile(r"^### ([A-Z][A-Z0-9_]*)\s+(.+?)\s*$")
TABLE_SECTIONS = {"全テーブル共通の7列": "COMMON_COLS", "共通列の扱い": "COMMON_RULES", "命名規約": "NAMING",
                  "設計規約": "CONV", "整合性の制約": "CONS"}


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def load(path: Path | str = DEFAULT_PATH) -> SimpleNamespace:
    text = Path(path).read_text(encoding="utf-8")
    ns = SimpleNamespace(ALL={}, EXTRA_COLUMNS={}, NAMING=[], COMMON_COLS={}, COMMON_RULES=[], CONV=[], CONS=[],
                         **{k.upper(): [] for k in DOMAIN_KEYS})
    domain = None       # 今の表の章（ドメイン）
    table_sec = None    # 今の規約の表
    ent = None
    rows_started = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("## "):
            ent = None
            m = DOMAIN_RE.match(line)
            domain = m.group(1) if m else None
            table_sec = TABLE_SECTIONS.get(line[3:].strip())
            rows_started = False
            continue
        if table_sec:
            if line.startswith("|"):
                if re.match(r"^\|[\s\-:|]+\|$", line):
                    rows_started = True
                elif rows_started:
                    cells = _cells(line)
                    if table_sec == "COMMON_COLS":
                        ns.COMMON_COLS[cells[0]] = cells[2]
                    else:
                        getattr(ns, table_sec).append(tuple(cells))
            continue
        if domain is None:
            continue
        m = ENTITY_RE.match(line)
        if m:
            ent = dict(phys=m.group(1), jp=m.group(2), note="", attrs=[], domain=domain)
            if ent["phys"] in ns.ALL:
                raise SystemExit(f"DATA_MODEL.md: 表が2回あります: {ent['phys']}")
            ns.ALL[ent["phys"]] = ent
            getattr(ns, domain.upper()).append(ent)
            continue
        if ent is None or not line.strip():
            continue
        if line.startswith("- "):
            a = line[2:].strip()
            if a.startswith("補 "):
                name, _, jp = a[2:].strip().partition(" ")
                ns.EXTRA_COLUMNS.setdefault(ent["phys"], []).append((name, jp.strip()))
            else:
                ent["attrs"].append(a)
        elif not ent["attrs"] and not line.startswith(">"):
            ent["note"] = (ent["note"] + line.strip()) if ent["note"] else line.strip()
    return ns
