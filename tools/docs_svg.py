"""設計閲覧画面用 SVG の共通部品（tools/gen_docs_bpmn.py・gen_docs_diagrams.py が使う）。

Flet（flutter_svg）で表示するための決めごと（docs/ARCHITECTURE.md §9）:
- 文字は必ず font-family="NotoSansJP"（ビルドで FontManifest に同梱した名前）。
- <marker> は描画されないので、矢印の先端は polygon で描く。
- CSS 変数は使えないので具体的な色を書く。ライト配色・白地。
"""
from __future__ import annotations

import html
import math

FONT = "NotoSansJP"

# 具体色（ライト配色）。site_lite の CSS 変数名 → 色
COLORS = {
    "bg": "#ffffff",
    "surface": "#ffffff",
    "surface-2": "#f3f4f6",
    "ink": "#1f2328",
    "ink-2": "#5b6470",
    "line": "#c9d0d8",
    "accent": "#0b6b73",
    "accent-soft": "#e3f1f2",
    "mark": "#6b4fa0",
    "mark-soft": "#efeaf7",
    "warn": "#a86200",
    "warn-soft": "#fbf0e1",
    "good": "#2e7d4f",
    "good-soft": "#e6f3ea",
    "crit": "#b42318",
    "crit-soft": "#fbe9e7",
}
INK = COLORS["ink"]
INK2 = COLORS["ink-2"]
LINE = COLORS["line"]


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def tw(s: str, size: float) -> float:
    """NotoSansJP での文字幅の概算（全角≒size、英数字は大文字寄りに 0.64）。"""
    w = 0.0
    for ch in str(s):
        o = ord(ch)
        if o > 0x2E80 or ch in "（）／：・＋⇔→←「」、。":
            w += size
        elif ch in "il.,:;|!'()[] ":
            w += size * 0.32
        elif ch.isupper() or ch.isdigit() or ch in "_-=":
            w += size * 0.64
        else:
            w += size * 0.56
    return w


def wrap(text: str, size: float, width: float) -> list[str]:
    """明示の改行（\\n）を優先し、はみ出す行は文字単位で折り返す。"""
    out: list[str] = []
    for para in str(text).split("\n"):
        line = ""
        for ch in para:
            if line and tw(line + ch, size) > width:
                out.append(line)
                line = ch
            else:
                line += ch
        out.append(line)
    return out


def arrow_head(p0, p1, size=10.0, width=7.0):
    """p0→p1 の線の終点 p1 に置く三角形の3頂点。"""
    (x0, y0), (x1, y1) = p0, p1
    ang = math.atan2(y1 - y0, x1 - x0)
    bx, by = x1 - size * math.cos(ang), y1 - size * math.sin(ang)
    nx, ny = -math.sin(ang) * width / 2, math.cos(ang) * width / 2
    return [(x1, y1), (bx + nx, by + ny), (bx - nx, by - ny)]


def shorten(pts, d):
    """終点を d だけ手前にずらす（矢印の先端と線が重ならないように）。"""
    (x0, y0), (x1, y1) = pts[-2], pts[-1]
    L = math.hypot(x1 - x0, y1 - y0) or 1
    return pts[:-1] + [(x1 - (x1 - x0) / L * d, y1 - (y1 - y0) / L * d)]


def fmt(v: float) -> str:
    s = f"{v:.1f}"
    return s[:-2] if s.endswith(".0") else s


class Svg:
    """最小限の SVG 組み立て。"""

    def __init__(self, w: float, h: float, label: str = ""):
        self.w, self.h, self.label = w, h, label
        self.parts: list[str] = []

    def add(self, s: str):
        self.parts.append(s)

    def rect(self, x, y, w, h, fill="#ffffff", stroke=INK2, sw=1.2, rx=0, dash=None):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        st = f' stroke="{stroke}" stroke-width="{sw}"' if stroke else ""
        self.add(f'<rect x="{fmt(x)}" y="{fmt(y)}" width="{fmt(w)}" height="{fmt(h)}" rx="{rx}" fill="{fill}"{st}{d}/>')

    def circle(self, cx, cy, r, fill="#ffffff", stroke=INK, sw=1.5):
        self.add(f'<circle cx="{fmt(cx)}" cy="{fmt(cy)}" r="{fmt(r)}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')

    def polygon(self, pts, fill=INK, stroke=None, sw=1.2):
        st = f' stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"' if stroke else ""
        self.add(f'<polygon points="{" ".join(f"{fmt(x)},{fmt(y)}" for x, y in pts)}" fill="{fill}"{st}/>')

    def line(self, pts, stroke=INK, sw=1.4, dash=None):
        d = "M" + " L".join(f"{fmt(x)} {fmt(y)}" for x, y in pts)
        da = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<path d="{d}" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"{da}/>')

    def arrow(self, pts, stroke=INK, sw=1.4, dash=None, head="filled", size=10.0):
        """折れ線＋先端の三角形（marker を使わない）。head: filled / open。"""
        self.line(shorten(pts, size - 1), stroke=stroke, sw=sw, dash=dash)
        tri = arrow_head(pts[-2], pts[-1], size, size * 0.75)
        if head == "open":
            self.polygon(tri, fill="#ffffff", stroke=stroke, sw=1.2)
        else:
            self.polygon(tri, fill=stroke)

    def text(self, x, y, s, size=14, fill=INK, anchor="start", weight=None):
        wt = f' font-weight="{weight}"' if weight else ""
        self.add(f'<text x="{fmt(x)}" y="{fmt(y)}" font-family="{FONT}" font-size="{size}" fill="{fill}" '
                 f'text-anchor="{anchor}"{wt}>{esc(s)}</text>')

    def text_lines(self, cx, cy, lines, size=14, fill=INK, lh=None, anchor="middle"):
        """行の束を (cx, cy) を中心に縦に並べる。"""
        lh = lh or size * 1.3
        y0 = cy - (len(lines) - 1) * lh / 2 + size * 0.36
        for i, ln in enumerate(lines):
            self.text(cx, y0 + i * lh, ln, size, fill, anchor)

    def vtext(self, cx, cy, s, size=14, fill=INK, weight=None):
        """縦書き（1文字ずつ縦に積む）。回転を使わない。"""
        chars = list(s)
        lh = size * 1.12
        y0 = cy - (len(chars) - 1) * lh / 2 + size * 0.36
        for i, ch in enumerate(chars):
            if ch == " ":
                continue
            self.text(cx, y0 + i * lh, ch, size, fill, "middle", weight)

    def render(self) -> str:
        body = "\n".join(self.parts)
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{fmt(self.w)}" height="{fmt(self.h)}" '
                f'viewBox="0 0 {fmt(self.w)} {fmt(self.h)}" font-family="{FONT}">\n'
                f'<rect x="0" y="0" width="{fmt(self.w)}" height="{fmt(self.h)}" fill="#ffffff"/>\n'
                f'{body}\n</svg>\n')
