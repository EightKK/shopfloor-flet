"""表計算ファイルの読み書き（標準ライブラリだけ。Pyodide で動く）。マスタの一括取込（hoshu.torikomi）に使う。

- read_table(name, data) … .xlsx（最初のシート）か .csv（UTF-8〈BOM 可〉、だめなら CP932）を (見出し, 行の list) にする。
  .xlsx は zip の中の XML（sharedStrings・sheet1）を直接読む。数式は計算結果の値、日付はシリアル値のまま（列の型で変換する）。
- write_csv(header, rows) … UTF-8（BOM つき。Excel で文字化けしない）の CSV のバイト列。
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
import xml.etree.ElementTree as ET

from .errors import GyoumuError

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _read_xlsx(data: bytes) -> list[list[str]]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
        sheet = "xl/worksheets/sheet1.xml"
        if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
            wb = ET.fromstring(z.read("xl/workbook.xml"))
            first = wb.find("m:sheets/m:sheet", _NS)
            rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            if first is not None:
                rid = first.get(_REL_NS)
                for r in rels:
                    if r.get("Id") == rid:
                        target = r.get("Target").lstrip("/")
                        sheet = target if target.startswith("xl/") else "xl/" + target
        if sheet not in names:
            raise GyoumuError("TORIKOMI_FILE_FUSEI", riyuu="シートが見つかりません")
        root = ET.fromstring(z.read(sheet))
    rows: list[list[str]] = []
    for row in root.iter(f"{{{_NS['m']}}}row"):
        cells: dict[int, str] = {}
        for c in row.findall("m:c", _NS):
            idx = _col_index(c.get("r", "A1"))
            t = c.get("t")
            if t == "inlineStr":
                v = "".join(x.text or "" for x in c.iter(f"{{{_NS['m']}}}t"))
            else:
                ve = c.find("m:v", _NS)
                v = ve.text if ve is not None and ve.text is not None else ""
                if t == "s" and v != "":
                    v = shared[int(v)]
                elif t == "b":
                    v = "1" if v == "1" else "0"
                elif t is None and re.fullmatch(r"-?\d+\.0+", v or ""):
                    v = v.split(".")[0]
            cells[idx] = v
        if cells:
            width = max(cells) + 1
            rows.append([cells.get(i, "") for i in range(width)])
    return rows


def _read_csv(data: bytes) -> list[list[str]]:
    for enc in ("utf-8-sig", "cp932"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise GyoumuError("TORIKOMI_FILE_FUSEI", riyuu="文字コードが UTF-8 でも Shift_JIS でもありません")
    return [r for r in csv.reader(io.StringIO(text))]


def read_table(name: str, data: bytes) -> tuple[list[str], list[list[str]]]:
    """ファイル名の拡張子で .xlsx か .csv を読み、(見出し, データ行) を返す。空行は除く。"""
    low = (name or "").lower()
    try:
        if low.endswith(".xlsx") or data[:2] == b"PK":
            rows = _read_xlsx(data)
        elif low.endswith(".csv") or low.endswith(".txt"):
            rows = _read_csv(data)
        else:
            raise GyoumuError("TORIKOMI_FILE_FUSEI", riyuu="Excel（.xlsx）か CSV を選んでください")
    except (zipfile.BadZipFile, ET.ParseError) as ex:
        raise GyoumuError("TORIKOMI_FILE_FUSEI", riyuu=f"ファイルを読めません（{ex}）") from ex
    rows = [[(c or "").strip() for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        raise GyoumuError("TORIKOMI_FILE_FUSEI", riyuu="データがありません")
    return rows[0], rows[1:]


def write_csv(header: list[str], rows: list[list]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        w.writerow(["" if v is None else str(v) for v in r])
    return ("﻿" + buf.getvalue()).encode("utf-8")
