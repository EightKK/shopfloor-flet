"""表計算ファイルの読み書き（標準ライブラリだけ。Pyodide で動く）。マスタの一括取込（hoshu.torikomi）と受注の取込
（juchu_torikomi。形式は関数の説明と DESIGN_NOTES 131）に使う。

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


# ---------------------------------------------------------------------------
# 受注の取込（DESIGN_NOTES 131）
# ---------------------------------------------------------------------------
# 見出し（日本語名か英字のキー）→ キー。行は受注明細1行ずつで、見出しの項目（受注先・出荷拠点・受注日・顧客注文番号・備考）は
# 同じ受注の行に同じ値を繰り返す。
JUCHU_RETSU: list[tuple[str, str, bool]] = [   # (キー, 見出し, 必須)
    ("kokyaku_chuumon_no", "顧客注文番号", True),
    ("juchusaki_kbn", "受注先区分", True),
    ("torihikisaki_cd", "取引先コード", False),
    ("aite_houjin_cd", "相手法人コード", False),
    ("kyoten_cd", "出荷拠点", True),
    ("juchu_bi", "受注日", False),
    ("itm_cd", "品目コード", True),
    ("sub1", "SUB1", False),
    ("suuryou", "数量", True),
    ("nouki_bi", "納期", True),
    ("tanka", "販売単価", False),
    ("bikou", "備考", False),
]
_JUCHUSAKI_MEI = {"顧客": "CUSTOMER", "グループ法人": "GROUP", "グループ会社": "GROUP", "CUSTOMER": "CUSTOMER", "GROUP": "GROUP"}


def _hizuke_cell(v: str) -> str:
    """日付のセル（YYYY-MM-DD・YYYY/MM/DD・Excel のシリアル値）を 'YYYY-MM-DD' に。空は空。"""
    from datetime import date, timedelta
    v = (v or "").strip()
    if re.fullmatch(r"\d{4,6}(\.0+)?", v):
        return (date(1899, 12, 30) + timedelta(days=int(float(v)))).isoformat()
    return v.replace("/", "-")


def juchu_template() -> tuple[str, bytes]:
    """受注の取込の見本（見出し＋例2行。同じ顧客注文番号の行が1つの受注になる）。戻り値: (ファイル名, CSV のバイト列)"""
    rows = [["PO-0001", "顧客", "T-CUST01", "", "JP1", "2026-11-27", "FG-7310-A", "", "100", "2026-12-10", "", ""],
            ["PO-0001", "顧客", "T-CUST01", "", "JP1", "2026-11-27", "SEMI-2040", "B", "50", "2026-12-15", "", ""]]
    return "juchu_torikomi.csv", write_csv([h for _k, h, _r in JUCHU_RETSU], rows)


async def juchu_torikomi(db, user: str, name: str, data: bytes, *, hikiate: bool = False) -> dict:
    """受注の CSV（または .xlsx）を取り込む（juchu.juchu_touroku を受注ごとに呼ぶ）。

    形式: 1行目が見出し（JUCHU_RETSU の見出しか英字のキー。順不同。知らない見出しは無視して知らせる）、2行目からが受注明細1行ずつ。
          顧客注文番号・受注先区分（顧客／グループ法人、または CUSTOMER／GROUP）・出荷拠点（拠点コード）・品目コード・数量・納期は
          必須。取引先コード（顧客は必須。グループ法人は取引先コードか相手法人コード）・相手法人コード・受注日（空は拠点の今日）・
          SUB1・販売単価（空は販売単価マスタ）・備考は任意。日付は YYYY-MM-DD・YYYY/MM/DD・Excel のシリアル値。
          （出荷拠点・受注先・顧客注文番号）が同じ行を1つの受注にまとめ、行の順に行番号 1〜 を付ける（受注日・備考は最初の行）。
          同じ取引先・顧客注文番号の受注（取消を除く）がすでにあれば JUCHU_NIJUU（同じファイルを二度取り込まない）。
    1行でも失敗したら何も登録しない（受注ごとに SAVEPOINT で失敗を集め、最後に全体を戻す）。hikiate=True なら登録と同時に引き当てる
    （ファイルの行順でなく、取り込んだ受注の行を納期の早い順〈同じなら受注日・受注番号・行番号〉に。juchu.saihikiate。DESIGN_NOTES 200）。
    戻り値: {'juchu': [{'juchu_no','kokyaku_chuumon_no','gyou_suu'}], 'kensuu': 受注の数, 'mushi': [無視した見出し]}
    例外: TORIKOMI_FILE_FUSEI、JUCHU_TORIKOMI_ERR（detail['errors']＝[{'gyou': ファイルの行番号,'message'}]）
    """
    from genpin.db.base import one
    from . import juchu

    header, rows = read_table(name, data)
    keys = {h: k for k, h, _r in JUCHU_RETSU} | {k: k for k, _h, _r in JUCHU_RETSU} | \
           {k.upper(): k for k, _h, _r in JUCHU_RETSU}
    col: dict[int, str] = {}
    mushi = []
    for i, h in enumerate(header):
        k = keys.get(h.strip())
        if k:
            col[i] = k
        elif h.strip():
            mushi.append(h)
    nai = [h for k, h, req in JUCHU_RETSU if req and k not in col.values()]
    if nai:
        raise GyoumuError("TORIKOMI_FILE_FUSEI", riyuu=f"見出しが足りません（{'・'.join(nai)}）")
    groups: dict[tuple, dict] = {}
    errors: list[dict] = []
    for n, r in enumerate(rows, start=2):
        v = {k: (r[i] if i < len(r) else "").strip() for i, k in col.items()}
        miss = [h for k, h, req in JUCHU_RETSU if req and not v.get(k)]
        if miss:
            errors.append({"gyou": n, "message": f"{'・'.join(miss)}が空です"})
            continue
        kbn = _JUCHUSAKI_MEI.get(v["juchusaki_kbn"])
        if not kbn:
            errors.append({"gyou": n, "message": f"受注先区分 {v['juchusaki_kbn']}（顧客かグループ法人）"})
            continue
        key = (v["kyoten_cd"], kbn, v.get("torihikisaki_cd") or "", v.get("aite_houjin_cd") or "", v["kokyaku_chuumon_no"])
        g = groups.setdefault(key, {"head": v, "kbn": kbn, "gyou": [], "lines": []})
        g["gyou"].append({"itm_cd": v["itm_cd"], "sub1": v.get("sub1") or "", "suuryou": v["suuryou"],
                          "nouki_bi": _hizuke_cell(v["nouki_bi"]), "tanka": v.get("tanka") or None})
        g["lines"].append(n)
    out = []
    async with db.transaction():
        for (kyoten_cd, kbn, tori, aite, chuumon), g in groups.items():
            h = g["head"]
            try:
                async with db.transaction():
                    dup = await one(db, """SELECT j.juchu_no FROM T_JUCHU j JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = j.torihikisaki_id
                                           LEFT JOIN M_HOUJIN a ON a.houjin_id = j.aite_houjin_id
                                           JOIN M_KYOTEN k ON k.kyoten_id = j.kyoten_id
                                          WHERE j.kokyaku_chuumon_no = $1 AND j.joutai_kbn <> 'CANCELLED' AND j.sakujo_flg = 0
                                            AND k.kyoten_cd = $2 AND (t.torihikisaki_cd = $3 OR a.houjin_cd = $4) LIMIT 1""",
                                    [chuumon, kyoten_cd, tori or None, aite or None])
                    if dup:
                        raise GyoumuError("JUCHU_NIJUU", kokyaku_chuumon_no=chuumon, juchu_no=dup["juchu_no"])
                    r = await juchu.juchu_touroku(db, user, kyoten_cd=kyoten_cd, juchusaki_kbn=kbn,
                                                  torihikisaki_cd=tori or None, aite_houjin_cd=aite or None,
                                                  juchu_bi=_hizuke_cell(h.get("juchu_bi") or "") or None,
                                                  kokyaku_chuumon_no=chuumon, bikou=h.get("bikou") or None,
                                                  meisai=g["gyou"])
                out.append({"juchu_no": r["juchu_no"], "kokyaku_chuumon_no": chuumon, "gyou_suu": len(g["gyou"])})
            except GyoumuError as e:
                errors.append({"gyou": g["lines"][0], "message": f"{chuumon}：{e.message}"})
        if errors:
            errors.sort(key=lambda x: x["gyou"])
            raise GyoumuError("JUCHU_TORIKOMI_ERR", kensuu=len(errors),
                              ichiran="／".join(f"{x['gyou']}行目 {x['message']}" for x in errors[:5]), errors=errors)
        if hikiate and out:   # 取込の中の引当は納期の早い順（DESIGN_NOTES 200）。処理名は最初の引当＝JUCHU.HIKIATE（214）
            await juchu._nouki_jun_hikiate(db, user, juchu.S_HIKIATE, juchu_nos=[x["juchu_no"] for x in out])
    return {"juchu": out, "kensuu": len(out), "mushi": mushi}
