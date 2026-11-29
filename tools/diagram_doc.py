"""図の設計書（docs/DIAGRAMS.md）を読む。gen_docs_diagrams.py が使う。書き方は DIAGRAMS.md の冒頭にある。

load() の戻り値
- CONCEPT … [図]、ER … [図]。図＝{'id','title','domain','caption','grid': [[升]],'boxes': {ID: {'kind','lines'}},
  'edges': [{'a','b','ma','mb','op','label'}],'bands': [...], 'lead','gap': (列, 行),'no_edge': {(表, 列)},
  'ref_cols': {表: [列]}}
- POINTS … [(要点, 説明)]、GLOSSARY … [(概念, 説明, ドメイン)]、LEGEND … ER 図の凡例の文
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "docs" / "DIAGRAMS.md"

FIG_RE = re.compile(r"^### (\S+)\s+(.+?)(?:（(master|exec|stock|common)）)?\s*$")
OPS = ("..>", "->", "--", "..")
BOX_KINDS = {"master", "exec", "stock", "neutral", "ref", "lot", "henkan", "ng", "record", "note"}
BAND_KINDS = {"master", "exec", "stock", "neutral"}


class DocError(SystemExit):
    pass


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _range(s: str) -> tuple[int, int]:
    a, _, b = s.partition("-")
    return int(a), int(b or a)


def _edge(fig: dict, body: str, where: str) -> dict:
    toks = body.split()
    ops = [i for i, t in enumerate(toks) if t in OPS]
    if not ops:
        raise DocError(f"{where}: 線の種類（-- -> .. ..>）がありません: {body}")
    i = ops[0]
    left, right = toks[:i], toks[i + 1:]
    if not left or len(left) > 2 or not right:
        raise DocError(f"{where}: 線の書き方が違います: {body}")
    a, ma = left[0], (left[1] if len(left) == 2 else "")
    names = fig["names"]
    if right[0] in names or len(right) == 1:
        mb, b, rest = "", right[0], right[1:]
    else:
        mb, b, rest = right[0], right[1], right[2:]
    for n in (a, b):
        if n not in names:
            raise DocError(f"{where}: 格子に無い名前です: {n}")
    return {"a": a, "b": b, "ma": ma, "mb": mb, "op": toks[i],
            "label": [x.strip() for x in " ".join(rest).split("|")] if rest else []}


def _finish(fig: dict | None, out: SimpleNamespace):
    if fig is None:
        return
    where = fig["id"]
    if not fig["grid"]:
        raise DocError(f"{where}: 格子（```grid）がありません")
    if fig["section"] == "concept":
        for n in fig["names"]:
            if n not in fig["boxes"]:
                raise DocError(f"{where}: 箱の指定がありません: {n}")
        out.CONCEPT.append(fig)
    else:
        if not fig["domain"]:
            raise DocError(f"{where}: ER 図の題名の後ろに（ドメイン）がありません")
        out.ER.append(fig)
    for e in fig.pop("_edge_lines"):
        fig["edges"].append(_edge(fig, e, where))


def load(path: Path | str = DEFAULT_PATH) -> SimpleNamespace:
    out = SimpleNamespace(CONCEPT=[], ER=[], POINTS=[], GLOSSARY=[], LEGEND="")
    section = None          # concept / er / points / glossary
    fig = None
    in_grid = False
    in_legend = False
    rows_started = False
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        if in_grid:
            if line.startswith("```"):
                in_grid = False
                width = max(len(r) for r in fig["grid"])
                fig["grid"] = [r + ["."] * (width - len(r)) for r in fig["grid"]]
                fig["names"] = {c.rstrip("*") for r in fig["grid"] for c in r if c != "."}
            elif line.strip():
                fig["grid"].append(line.split())
            continue
        if line.startswith("## "):
            _finish(fig, out)
            fig = None
            in_legend = False
            h = line[3:].strip()
            section = {"概念データモデル図": "concept", "ER図": "er", "概念データモデルの読み解きの要点": "points",
                       "概念の用語": "glossary"}.get(h)
            rows_started = False
            continue
        if section in ("points", "glossary"):
            if line.startswith("|"):
                if re.match(r"^\|[\s\-:|]+\|$", line):
                    rows_started = True
                elif rows_started:
                    c = _cells(line)
                    (out.POINTS if section == "points" else out.GLOSSARY).append(tuple(c))
            continue
        if section not in ("concept", "er"):
            continue
        if line.startswith("### "):
            _finish(fig, out)
            fig = None
            if line[4:].strip() == "凡例":
                in_legend = True
                continue
            in_legend = False
            m = FIG_RE.match(line)
            if not m:
                raise DocError(f"図の見出しが読めません: {line}")
            fig = dict(id=m.group(1), title=m.group(2).strip(), domain=m.group(3) or "", caption="", grid=[],
                       names=set(), boxes={}, edges=[], bands=[], lead="", gap=None, no_edge=set(), yes_edge=set(), ref_cols={},
                       section=section, _edge_lines=[])
            continue
        if in_legend:
            if line.strip():
                out.LEGEND = (out.LEGEND + line.strip()) if out.LEGEND else line.strip()
            continue
        if fig is None or not line.strip():
            continue
        if line.startswith("```grid"):
            in_grid = True
            continue
        if not line.startswith("- "):
            if not fig["grid"]:
                fig["caption"] = (fig["caption"] + line.strip()) if fig["caption"] else line.strip()
            continue
        item = line[2:].strip()
        word, _, body = item.partition(" ")
        body = body.strip()
        where = f"{fig['id']}: {item}"
        if word == "箱":
            bid, kind, text = (body.split(None, 2) + ["", ""])[:3]
            if kind not in BOX_KINDS:
                raise DocError(f"{where}: 箱の種類が違います（{'／'.join(sorted(BOX_KINDS))}）")
            fig["boxes"][bid] = {"kind": kind, "lines": [x.strip() for x in text.split("|")]}
        elif word == "線":
            fig["_edge_lines"].append(body)
        elif word == "帯":
            kind, rr, cc, text = (body.split(None, 3) + [""])[:4]
            if kind not in BAND_KINDS:
                raise DocError(f"{where}: 帯の種類が違います")
            t = [x.strip() for x in text.split("|")]
            fig["bands"].append({"kind": kind, "rows": _range(rr), "cols": _range(cc), "title": t[0],
                                 "sub": t[1] if len(t) > 1 else ""})
        elif word == "前書き":
            fig["lead"] = body
        elif word == "間隔":
            m = re.match(r"列\s+(\d+)\s+行\s+(\d+)", body)
            if not m:
                raise DocError(f"{where}: 「間隔 列 数 行 数」で書いてください")
            fig["gap"] = (int(m.group(1)), int(m.group(2)))
        elif word in ("線を引かない", "線を引く"):
            t, _, c = body.partition(".")
            fig["no_edge" if word == "線を引かない" else "yes_edge"].add((t.strip(), c.strip()))
        elif word == "参照の列":
            t, _, cs = body.partition(":")
            fig["ref_cols"][t.strip()] = [c.strip() for c in cs.split(",") if c.strip()]
        else:
            raise DocError(f"{where}: 知らない指定です")
    _finish(fig, out)
    return out
