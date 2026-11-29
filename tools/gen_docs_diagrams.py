#!/usr/bin/env python3
"""概念データモデル図と ER 図の SVG を、図の設計書 docs/DIAGRAMS.md から作る。手で描かない。

    python3 tools/gen_docs_diagrams.py

- 箱は設計書の格子（行×列）に置く。列の幅・行の高さは中身から決め、線は箱を避けて直角に折れる経路を自動で選ぶ
  （まっすぐ／L字／行や列の間の通り道を使うコの字・Z字のうち、ほかの箱に重ならず、曲がりが少なく短いもの）。
- ER 図の箱の列と表どうしの線は schema.sql から作る（外部キー。多重度は一意キーと NULL の可否から）。
- データモデル設計書（docs/DATA_MODEL.md）のすべての表が、どれかの ER 図に本ドメインの箱として載っているかを確かめる。
- SVG は Flet（flutter_svg）向けの決めごとに従う（tools/docs_svg.py：NotoSansJP、marker を使わない、具体色）。

出力: assets/docs/dm/*.svg、src/genpin/docs_data/diagrams.py
"""
from __future__ import annotations

import pprint
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(ROOT / "src"))

import design_doc  # noqa: E402
import diagram_doc  # noqa: E402
import gen_ddl  # noqa: E402
import gen_docs_data  # noqa: E402
from docs_svg import COLORS, Svg, tw, wrap  # noqa: E402

OUT_DIR = ROOT / "assets" / "docs" / "dm"
DATA_PY = ROOT / "src" / "genpin" / "docs_data" / "diagrams.py"

C = COLORS
LINE_C = C["ink-2"]
BOX_STROKE = {"master": C["accent"], "exec": C["mark"], "stock": C["good"], "neutral": C["ink-2"], "ref": C["ink-2"],
              "lot": C["good"], "henkan": C["mark"], "ng": C["crit"], "record": C["ink-2"]}
BOX_FILL = {"henkan": C["mark-soft"]}
BAND_FILL = {"master": C["accent-soft"], "exec": C["mark-soft"], "stock": C["good-soft"], "neutral": C["surface-2"]}
BAND_INK = {"master": C["accent"], "exec": C["mark"], "stock": C["good"], "neutral": C["ink"]}
MARK_C = {"PK": C["accent"], "FK": C["mark"], "UK": C["warn"]}

MARGIN = 16
OWNER_COLS = {"HOUJIN_ID", "SHOYUU_HOUJIN_ID"}
BAND_PAD = 14


class Node:
    def __init__(self, key, name, r, c, span):
        self.key, self.name, self.r, self.c, self.span = key, name, r, c, span
        self.w = self.h = 0.0
        self.x = self.y = 0.0
        self.kind = ""
        self.fill_col = True

    @property
    def right(self):
        return self.x + self.w

    @property
    def bottom(self):
        return self.y + self.h

    @property
    def cx(self):
        return self.x + self.w / 2

    @property
    def cy(self):
        return self.y + self.h / 2


# ---------------------------------------------------------------- 箱の中身と大きさ
class ErBox:
    HEAD = 52
    ROW = 20

    def __init__(self, node, title, phys, cols, kind):
        self.node, self.title, self.phys, self.cols, self.kind = node, title, phys, cols, kind
        marks = [m for m, _ in cols]
        self.mark_w = 58 if any("/" in m for m in marks) else (32 if any(marks) else 0)
        node.w = max(220.0, 30 + max([tw(title, 14), tw(phys, 12)] + [self.mark_w + tw(n, 13) for _, n in cols]))
        node.h = self.HEAD + 10 + self.ROW * len(cols)
        node.kind = kind

    def side_y(self, i):
        return self.node.y + 26 + i * 16

    def draw(self, s: Svg):
        n = self.node
        dash = {"ref": "5 4", "view": "2 3"}.get(self.kind)
        stroke = C["accent"] if self.kind == "table" else C["ink-2"]
        head = C["accent-soft"] if self.kind == "table" else C["surface-2"]
        s.rect(n.x, n.y, n.w, n.h, fill="#ffffff", stroke=stroke, sw=1.3, rx=5, dash=dash)
        s.rect(n.x + 0.7, n.y + 0.7, n.w - 1.4, self.HEAD - 0.7, fill=head, stroke=None, rx=4)
        s.line([(n.x, n.y + self.HEAD), (n.right, n.y + self.HEAD)], stroke=C["line"], sw=1)
        s.text(n.x + 10, n.y + 21, self.title, 14, C["ink"], weight="bold")
        s.text(n.x + 10, n.y + 41, self.phys, 12, C["ink-2"])
        for i, (m, col) in enumerate(self.cols):
            y = n.y + self.HEAD + 18 + i * self.ROW
            if m:
                s.text(n.x + 10, y, m, 12.5, MARK_C[m.split("/")[0]], weight="bold")
            s.text(n.x + 10 + self.mark_w, y, col, 13, C["ink"])


class ConceptBox:
    def __init__(self, node, kind, lines):
        self.node, self.kind = node, kind
        node.kind = kind
        if kind == "note":
            self.lines = [ln for t in lines for ln in wrap(t, 13, 236)]
            node.w = 250.0
            node.h = 21.0 * len(self.lines) + 8
            node.fill_col = False
        else:
            self.lines = lines
            node.w = max(150.0, 32 + max([tw(lines[0], 15)] + [tw(t, 12.5) for t in lines[1:]]))
            node.h = max(56.0, 30 + 20 + 18 * (len(lines) - 1))

    def side_y(self, i):
        return None

    def draw(self, s: Svg):
        n = self.node
        if self.kind == "note":
            for i, t in enumerate(self.lines):
                s.text(n.x + 4, n.y + 18 + i * 21, t, 13, C["ink"])
            return
        s.rect(n.x, n.y, n.w, n.h, fill=BOX_FILL.get(self.kind, "#ffffff"), stroke=BOX_STROKE[self.kind], sw=1.5, rx=6,
               dash="5 4" if self.kind == "ref" else None)
        total = 20 + 18 * (len(self.lines) - 1)
        y0 = n.cy - total / 2 + 14
        s.text(n.cx, y0, self.lines[0], 15, C["ink"], anchor="middle", weight="bold")
        for i, t in enumerate(self.lines[1:]):
            s.text(n.cx, y0 + 20 + i * 18, t, 12.5, C["ink-2"], anchor="middle")


# ---------------------------------------------------------------- 格子の配置
def layout(nodes: list[Node], nrows: int, ncols: int, gap: tuple[int, int], bands: list[dict], top: float):
    cg, rg = gap
    col_w = [0.0] * ncols
    for n in nodes:
        if n.span == 1:
            col_w[n.c] = max(col_w[n.c], n.w)
    col_w = [w or 80.0 for w in col_w]
    for n in nodes:
        if n.span > 1:
            have = sum(col_w[n.c:n.c + n.span]) + cg * (n.span - 1)
            if n.w > have:
                col_w[n.c + n.span - 1] += n.w - have
    row_h = [0.0] * nrows
    for n in nodes:
        row_h[n.r] = max(row_h[n.r], n.h)
    row_h = [h or 40.0 for h in row_h]

    def lbl_h(b):
        return 46 if b["sub"] else 32
    top_x = [0.0] * nrows
    bot_x = [0.0] * nrows
    left_x = [0.0] * ncols
    right_x = [0.0] * ncols
    for b in bands:
        r1, r2 = b["rows"][0] - 1, b["rows"][1] - 1
        c1, c2 = b["cols"][0] - 1, b["cols"][1] - 1
        top_x[r1] = max(top_x[r1], BAND_PAD + lbl_h(b))
        bot_x[r2] = max(bot_x[r2], BAND_PAD)
        left_x[c1] = max(left_x[c1], BAND_PAD)
        right_x[c2] = max(right_x[c2], BAND_PAD)
    col_x, x = [], MARGIN
    for c in range(ncols):
        x += left_x[c]
        col_x.append(x)
        x += col_w[c] + right_x[c] + (cg if c < ncols - 1 else 0)
    width = x + MARGIN
    row_y, y = [], top
    for r in range(nrows):
        y += top_x[r]
        row_y.append(y)
        y += row_h[r] + bot_x[r] + (rg if r < nrows - 1 else 0)
    height = y + MARGIN
    for n in nodes:
        n.y = row_y[n.r]
        if n.fill_col:
            n.x = col_x[n.c]
            n.w = col_x[n.c + n.span - 1] + col_w[n.c + n.span - 1] - n.x
        else:
            n.x = col_x[n.c] + (col_w[n.c] - n.w) / 2
    for b in bands:
        r1, r2 = b["rows"][0] - 1, b["rows"][1] - 1
        c1, c2 = b["cols"][0] - 1, b["cols"][1] - 1
        b["rect"] = (col_x[c1] - BAND_PAD, row_y[r1] - top_x[r1], col_x[c2] + col_w[c2] + BAND_PAD - (col_x[c1] - BAND_PAD),
                     row_y[r2] + row_h[r2] + BAND_PAD - (row_y[r1] - top_x[r1]))
    hch = [(row_y[r] + row_h[r] + bot_x[r] + row_y[r + 1] - top_x[r + 1]) / 2 for r in range(nrows - 1)]
    vch = [(col_x[c] + col_w[c] + right_x[c] + col_x[c + 1] - left_x[c + 1]) / 2 for c in range(ncols - 1)]
    for n in nodes:   # 升をまたぐ箱は、またいだ列の中央と列の間からも線を出せる
        n.xs = [n.cx] + ([col_x[c] + col_w[c] / 2 for c in range(n.c, n.c + n.span)]
                         + vch[n.c:n.c + n.span - 1] if n.span > 1 else [])
    return width, height, hch, vch


# ---------------------------------------------------------------- 線の経路
def _hits(seg, rect, pad=3.0):
    (x1, y1), (x2, y2) = seg
    rx, ry, rw, rh = rect
    lo_x, hi_x = min(x1, x2), max(x1, x2)
    lo_y, hi_y = min(y1, y2), max(y1, y2)
    return lo_x < rx + rw + pad and hi_x > rx - pad and lo_y < ry + rh + pad and hi_y > ry - pad


def _side_v(n: Node, y):
    """y に向かって上下どちらから出るか。"""
    if y >= n.bottom:
        return "bottom"
    if y <= n.y:
        return "top"
    return None


def _side_h(n: Node, x):
    if x >= n.right:
        return "right"
    if x <= n.x:
        return "left"
    return None


def _yof(n: Node, side):
    return n.bottom if side == "bottom" else n.y


def _xof(n: Node, side):
    return n.right if side == "right" else n.x


def _hy(n: Node, box):
    y = box.side_y(0)
    return n.cy if y is None else y


def candidates(a: Node, b: Node, ba, bb, hch, vch):
    """(経路, 点列) の候補。経路＝{'t','sa','sb','ch','da','db'}（da・db は辺の上で線をつなぎたい位置）。"""
    out = []
    ay, by = _hy(a, ba), _hy(b, bb)
    # まっすぐ（横）
    lo, hi = max(a.y, b.y), min(a.bottom, b.bottom)
    if hi - lo >= 24:
        y = max(a.y, b.y) + 26 if isinstance(ba, ErBox) else (lo + hi) / 2
        if b.x >= a.right:
            out.append(({"t": "H", "sa": "right", "sb": "left", "da": y, "db": y}, [(a.right, y), (b.x, y)]))
        elif a.x >= b.right:
            out.append(({"t": "H", "sa": "left", "sb": "right", "da": y, "db": y}, [(a.x, y), (b.right, y)]))
    # まっすぐ（縦）
    lo, hi = max(a.x, b.x), min(a.right, b.right)
    if hi - lo >= 24:
        for x in {(lo + hi) / 2, *[v for v in a.xs + b.xs if lo + 10 <= v <= hi - 10]}:
            if b.y >= a.bottom:
                out.append(({"t": "V", "sa": "bottom", "sb": "top", "da": x, "db": x}, [(x, a.bottom), (x, b.y)]))
            elif a.y >= b.bottom:
                out.append(({"t": "V", "sa": "top", "sb": "bottom", "da": x, "db": x}, [(x, a.y), (x, b.bottom)]))
    # 行の間の通り道（縦→横→縦）
    for i, chy in enumerate(hch):
        sa, sb = _side_v(a, chy), _side_v(b, chy)
        if sa and sb:
            for xa in a.xs:
                for xb in b.xs:
                    out.append(({"t": "VHV", "sa": sa, "sb": sb, "ch": ("h", i), "da": xa, "db": xb},
                                [(xa, _yof(a, sa)), (xa, chy), (xb, chy), (xb, _yof(b, sb))]))
    # 列の間の通り道（横→縦→横）
    for i, chx in enumerate(vch):
        sa, sb = _side_h(a, chx), _side_h(b, chx)
        if sa and sb:
            out.append(({"t": "HVH", "sa": sa, "sb": sb, "ch": ("v", i), "da": ay, "db": by},
                        [(_xof(a, sa), ay), (chx, ay), (chx, by), (_xof(b, sb), by)]))
    # L字
    for xb in b.xs:
        sa, sb = _side_h(a, xb), _side_v(b, ay)
        if sa and sb:
            out.append(({"t": "HV", "sa": sa, "sb": sb, "da": ay, "db": xb}, [(_xof(a, sa), ay), (xb, ay), (xb, _yof(b, sb))]))
    for xa in a.xs:
        sa, sb = _side_v(a, by), _side_h(b, xa)
        if sa and sb:
            out.append(({"t": "VH", "sa": sa, "sb": sb, "da": xa, "db": by}, [(xa, _yof(a, sa)), (xa, by), (_xof(b, sb), by)]))
    return out


def choose(a, b, ba, bb, hch, vch, obstacles):
    best = None
    for route, pts in candidates(a, b, ba, bb, hch, vch):
        hits = sum(1 for o in obstacles if o is not a and o is not b
                   for seg in zip(pts, pts[1:]) if _hits(seg, (o.x, o.y, o.w, o.h)))
        length = sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) for p, q in zip(pts, pts[1:]))
        cost = hits * 1e6 + (len(pts) - 2) * 160 + length
        if best is None or cost < best[0]:
            best = (cost, route)
    if best is None:
        raise SystemExit(f"線を引けません: {a.key} → {b.key}")
    if best[0] >= 1e6:
        print(f"WARN 線が箱に重なる: {a.key} → {b.key}")
    return best[1]


def assign_ports(edges, boxes):
    """箱の辺ごとに、つながる線の端の位置を決める。望む位置（まっすぐ引ける位置など）を保ち、近すぎる端だけを離す。"""
    by_side: dict = {}
    for e in edges:
        r = e["route"]
        by_side.setdefault((e["A"].key, r["sa"]), []).append((e, "a"))
        by_side.setdefault((e["B"].key, r["sb"]), []).append((e, "b"))
    for (key, side), ends in by_side.items():
        horiz = side in ("top", "bottom")
        node = ends[0][0]["A"] if ends[0][1] == "a" else ends[0][0]["B"]
        stack = not horiz and boxes[key].side_y(0) is not None     # ER の箱の左右：見出しの高さから下へ積む

        def want(item):
            e, end = item
            return e["route"]["d" + end]

        def other(item):
            e, end = item
            o = e["B"] if end == "a" else e["A"]
            return o.cx if horiz else o.cy
        ends.sort(key=lambda it: (want(it), other(it)))
        gap = 24.0 if horiz else (16.0 if stack else 14.0)
        lo, hi = (node.x + 10, node.right - 10) if horiz else (node.y + 10, node.bottom - 8)
        pos = [want(it) for it in ends]
        i = 0
        while i < len(pos):        # 同じ位置を望む端：まっすぐの線をその位置に残し、ほかを両脇へ（ER の左右は下へ）
            j = i
            while j + 1 < len(pos) and abs(pos[j + 1] - pos[i]) < 0.5:
                j += 1
            run = ends[i:j + 1]
            run.sort(key=lambda it: (it[0]["route"]["t"] not in ("H", "V"), other(it)))
            offs = [k if stack else ((k + 1) // 2) * (1 if k % 2 else -1) for k in range(len(run))]
            placed = sorted(zip(offs, run), key=lambda x: x[0])
            for k, (off, it) in enumerate(placed):
                ends[i + k] = it
                pos[i + k] = pos[i] + off * gap
            i = j + 1
        for i in range(1, len(pos)):
            pos[i] = max(pos[i], pos[i - 1] + gap)
        if pos and pos[-1] > hi:
            pos[-1] = hi
            for i in range(len(pos) - 2, -1, -1):
                pos[i] = min(pos[i], pos[i + 1] - gap)
        pos = [min(max(p, lo), hi) for p in pos]
        for (e, end), p in zip(ends, pos):
            e["p" + end] = p


def points(e, hch, vch, lane):
    r, A, B = e["route"], e["A"], e["B"]
    pa, pb = e["pa"], e["pb"]
    t = r["t"]
    if t == "H":
        xa, xb = _xof(A, r["sa"]), _xof(B, r["sb"])
        if abs(pa - pb) < 0.5:
            return [(xa, pa), (xb, pb)]
        mx = (xa + xb) / 2 + lane.get(id(e), 0)
        return [(xa, pa), (mx, pa), (mx, pb), (xb, pb)]
    if t == "V":
        ya, yb = _yof(A, r["sa"]), _yof(B, r["sb"])
        if abs(pa - pb) < 0.5:
            return [(pa, ya), (pb, yb)]
        my = (ya + yb) / 2 + lane.get(id(e), 0)
        return [(pa, ya), (pa, my), (pb, my), (pb, yb)]
    if t == "VHV":
        y = hch[r["ch"][1]] + lane.get(id(e), 0)
        return [(pa, _yof(A, r["sa"])), (pa, y), (pb, y), (pb, _yof(B, r["sb"]))]
    if t == "HVH":
        x = vch[r["ch"][1]] + lane.get(id(e), 0)
        return [(_xof(A, r["sa"]), pa), (x, pa), (x, pb), (_xof(B, r["sb"]), pb)]
    if t == "HV":
        return [(_xof(A, r["sa"]), pa), (pb, pa), (pb, _yof(B, r["sb"]))]
    return [(pa, _yof(A, r["sa"])), (pa, pb), (_xof(B, r["sb"]), pb)]


def lanes(edges):
    """同じ通り道を通る線を少しずつずらす。"""
    groups: dict = {}
    for e in edges:
        r = e["route"]
        if r["t"] in ("VHV", "HVH"):
            k = r["ch"]
        elif r["t"] in ("H", "V") and abs(e["pa"] - e["pb"]) >= 0.5:
            k = (r["t"], round(_xof(e["A"], r["sa"]) if r["t"] == "H" else _yof(e["A"], r["sa"])))
        else:
            continue
        groups.setdefault(k, []).append(e)
    lane = {}
    for k, es in groups.items():
        horiz_ch = k[0] in ("h", "V")
        es.sort(key=lambda e: min(e["pa"], e["pb"]) if horiz_ch else min(e["pa"], e["pb"]))
        n = len(es)
        for i, e in enumerate(es):
            lane[id(e)] = (i - (n - 1) / 2) * 14
    return lane


def draw_edges(s: Svg, edges, hch, vch):
    lane = lanes(edges)
    labels = []
    for e in edges:
        pts = points(e, hch, vch, lane)
        dash = "5 4" if e["op"] in ("..", "..>") else None
        if e["op"] in ("->", "..>"):
            s.arrow(pts, stroke=LINE_C, sw=1.4, dash=dash, size=10)
        else:
            s.line(pts, stroke=LINE_C, sw=1.4, dash=dash)
        for end, m, side in (("a", e["ma"], e["route"]["sa"]), ("b", e["mb"], e["route"]["sb"])):
            if not m:
                continue
            x, y = pts[0] if end == "a" else pts[-1]
            if side == "top":
                labels.append((x + 5, y - 6, m, "start"))
            elif side == "bottom":
                labels.append((x + 5, y + 15, m, "start"))
            elif side == "left":
                labels.append((x - 5, y - 5, m, "end"))
            else:
                labels.append((x + 5, y - 5, m, "start"))
        if e["label"]:
            segs = list(zip(pts, pts[1:]))
            (p, q) = max(segs, key=lambda sq: abs(sq[0][0] - sq[1][0]) + abs(sq[0][1] - sq[1][1]))
            if abs(p[0] - q[0]) < 0.5:     # 縦の線：右に添える
                y0 = (p[1] + q[1]) / 2 - (len(e["label"]) - 1) * 9 + 5
                for i, t in enumerate(e["label"]):
                    s.text(p[0] + 8, y0 + i * 18, t, 13, C["ink"])
            else:                           # 横の線：多重度があれば下に、無ければ1行目を上・2行目から下に添える
                mx = (p[0] + q[0]) / 2
                below = bool(e["ma"] or e["mb"])
                first_y = p[1] + 18 if below else p[1] - 7
                s.text(mx, first_y, e["label"][0], 13, C["ink"], anchor="middle")
                for i, t in enumerate(e["label"][1:]):
                    s.text(mx, (first_y if below else p[1]) + 19 + i * 18, t, 12.5, C["ink-2"], anchor="middle")
    for x, y, m, anc in labels:
        s.text(x, y, m, 12, C["ink-2"], anchor=anc)


# ---------------------------------------------------------------- 図
def build(fig: dict, make_box, edge_list) -> tuple[str, int, int, dict]:
    grid = fig["grid"]
    nrows, ncols = len(grid), len(grid[0])
    nodes, boxes, seen = [], {}, set()
    for r, row in enumerate(grid):
        c = 0
        while c < ncols:
            name = row[c]
            if name == "." or (r, c) in seen:
                c += 1
                continue
            span = 1
            while c + span < ncols and row[c + span] == name:
                span += 1
            n = Node(f"{name}@{r},{c}", name, r, c, span)
            boxes[n.key] = make_box(n)
            nodes.append(n)
            for k in range(span):
                seen.add((r, c + k))
            c += span
    top = MARGIN + (30 if fig.get("lead") else 0)
    width, height, hch, vch = layout(nodes, nrows, ncols, fig.get("gap") or fig["_gap"], fig["bands"], top)
    edges = edge_list(nodes)
    for e in edges:
        e["route"] = choose(e["A"], e["B"], boxes[e["A"].key], boxes[e["B"].key], hch, vch, nodes)
    assign_ports(edges, boxes)
    s = Svg(width, height, fig["title"])
    if fig.get("lead"):
        s.text(MARGIN, MARGIN + 14, fig["lead"], 13, C["ink-2"])
    for b in fig["bands"]:
        x, y, w, h = b["rect"]
        s.rect(x, y, w, h, fill=BAND_FILL[b["kind"]], stroke=None, rx=10)
        s.text(x + 16, y + 26, b["title"], 15, BAND_INK[b["kind"]], weight="bold")
        if b["sub"]:
            s.text(x + 16, y + 45, b["sub"], 12.5, C["ink-2"])
    draw_edges(s, edges, hch, vch)
    for n in nodes:
        boxes[n.key].draw(s)
    return s.render(), round(width), round(height), {n.name for n in nodes}


def concept_figure(fig):
    fig["_gap"] = (64, 70)

    def make_box(n):
        b = fig["boxes"][n.name]
        return ConceptBox(n, b["kind"], b["lines"])

    def edge_list(nodes):
        by = {n.name: n for n in nodes}
        return [{"A": by[e["a"]], "B": by[e["b"]], "ma": e["ma"], "mb": e["mb"], "op": e["op"], "label": e["label"]}
                for e in fig["edges"]]
    return build(fig, make_box, edge_list)


def er_figure(fig, sch, jp_of):
    tables, fks, uniques, views = sch
    fig["_gap"] = (56, 84)
    common = {c[0] for c in gen_ddl.COMMON_COLUMNS}

    def cols_of(t):
        if t in views:
            return [("", n) for n in gen_docs_data.view_columns(views[t])]
        uk = {c for u in uniques.get(t, []) for c in u}
        return [("/".join((["PK"] if c["pk"] else []) + (["FK"] if (t, c["name"]) in fks else [])
                          + (["UK"] if c["name"] in uk else [])), c["name"])
                for c in tables[t]["columns"] if c["name"] not in common]

    def make_box(n):
        ref = n.name.endswith("*")
        t = n.name.rstrip("*")
        n.name = t
        if t not in tables and t not in views:
            raise SystemExit(f"{fig['id']}: schema.sql に無い表です: {t}")
        cols = cols_of(t)
        kind = "view" if t.startswith("V_") else ("ref" if ref else "table")
        title = jp_of[t] + {"view": "（ビュー）", "ref": "（参照）", "table": ""}[kind]
        if ref:
            want = fig["ref_cols"].get(t)
            uk = {c for u in uniques.get(t, []) for c in u}
            cols = [(m, c) for m, c in cols if (c in want if want else ("PK" in m or (c in uk and "FK" not in m)))]
            if want and len(cols) != len(want):
                raise SystemExit(f"{fig['id']}: 参照の列が {t} に無い: {want}")
        return ErBox(n, title, t, cols, kind)

    def nearest(nodes, src, name):
        cand = [n for n in nodes if n.name == name]
        return min(cand, key=lambda n: (abs(n.r - src.r) + abs(n.c - src.c), n.r, n.c)) if cand else None

    def edge_list(nodes):
        out = []
        names = {n.name for n in nodes}
        for t in sorted(names):
            mains = [n for n in nodes if n.name == t and n.kind != "ref"]   # 参照の箱からは線を出さない
            for (ct, col), (rt, _rc) in sorted(fks.items()):
                if ct != t or rt == t or rt not in names or (ct, col) in fig["no_edge"]:
                    continue
                if col in OWNER_COLS and (ct, col) not in fig["yes_edge"]:   # 法人の列は全表が持つので、既定では引かない
                    continue
                c = next(x for x in tables[ct]["columns"] if x["name"] == col)
                single_uk = [col] in uniques.get(ct, [])
                for child in mains:
                    parent = nearest(nodes, child, rt)
                    out.append({"A": child, "B": parent, "ma": "0..1" if single_uk else "N",
                                "mb": "1" if c["not_null"] else "0..1", "op": "--", "label": []})
        for e in fig["edges"]:
            a = next(n for n in nodes if n.name == e["a"])
            out.append({"A": a, "B": nearest(nodes, a, e["b"]), "ma": e["ma"], "mb": e["mb"], "op": e["op"],
                        "label": e["label"]})
        return out
    return build(fig, make_box, edge_list)


def generate() -> dict[Path, str]:
    """すべての図を作り、{出力先: 中身}（SVG と diagrams.py）を返す。ファイルには書かない（テストが突き合わせに使う）。"""
    doc = diagram_doc.load()
    dm = design_doc.load()
    sql = (ROOT / "src" / "genpin" / "schema" / "schema.sql").read_text(encoding="utf-8")
    tables, fks, uniques, views, _e, _t = gen_docs_data.parse_schema(sql)
    jp_of = {p: e["jp"].replace("（ビュー）", "") for p, e in dm.ALL.items()}
    files: dict[Path, str] = {}
    out_c, out_er, mains = [], [], set()
    for fig in doc.CONCEPT:
        svg, w, h, _ = concept_figure(fig)
        files[OUT_DIR / f"{fig['id']}.svg"] = svg
        out_c.append(dict(id=fig["id"], title=fig["title"], svg=f"docs/dm/{fig['id']}.svg", width=w, height=h,
                          caption=fig["caption"]))
    for fig in doc.ER:
        mains |= {c for r in fig["grid"] for c in r if c != "." and not c.endswith("*")}
        svg, w, h, names = er_figure(fig, (tables, fks, uniques, views), jp_of)
        files[OUT_DIR / f"{fig['id']}.svg"] = svg
        out_er.append(dict(id=fig["id"], domain=fig["domain"], title=fig["title"], svg=f"docs/dm/{fig['id']}.svg",
                           width=w, height=h, caption=fig["caption"] + doc.LEGEND, tables=sorted(names)))
    missing = sorted(set(dm.ALL) - mains)
    if missing:
        raise SystemExit(f"ER 図に本ドメインの箱として載っていない表があります（docs/DIAGRAMS.md に置く）: {missing}")
    files[DATA_PY] = (
        '"""概念データモデル図・ER図の画面用データ。tools/gen_docs_diagrams.py が docs/DIAGRAMS.md から生成。手で直さないこと。"""\n\n'
        f"CONCEPT_FIGURES = {pprint.pformat(out_c, width=120, sort_dicts=False)}\n\n"
        f"CONCEPT_POINTS = {pprint.pformat(doc.POINTS, width=120)}\n\n"
        f"CONCEPT_GLOSSARY = {pprint.pformat(doc.GLOSSARY, width=120)}\n\n"
        f"ER_FIGURES = {pprint.pformat(out_er, width=120, sort_dicts=False)}\n")
    return files


def main():
    files = generate()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name in sorted(p.name for p in OUT_DIR.glob("*.svg") if OUT_DIR / p.name not in files):
        (OUT_DIR / name).unlink()
        print("removed", name)
    for path, text in files.items():
        path.write_bytes(text.encode("utf-8"))
        print("wrote", path.relative_to(ROOT))


if __name__ == "__main__":
    main()
