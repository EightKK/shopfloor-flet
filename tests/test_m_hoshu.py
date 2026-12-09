"""(m) マスタの保守：汎用の登録・変更・削除、版（固定・新しい版・承認）、一括取込（CSV・Excel）、工程の影響確認。"""
import io
import zipfile

import pytest

from genpin.services import genpinhyo, hoshu, master, torikomi
from genpin.services.errors import GyoumuError


async def _id(db, sql, params=None):
    return (await db.query(sql, params or []))[0]["id"]


async def test_meta_and_crud(db):
    groups = {g["group"]: [t["table"] for t in g["tables"]] for g in hoshu.hoshu_tables()}
    assert "M_HINMOKU" in groups["品目"] and "M_CODE" not in sum(groups.values(), [])
    m = hoshu.hoshu_meta("M_KOUTEI")
    cols = {c["col"]: c for c in m["columns"]}
    assert cols["houjin_id"]["kind"] == "ref" and cols["houjin_id"]["ref_table"] == "M_HOUJIN"
    assert cols["koutei_kbn"]["kind"] == "code" and cols["koutei_cd"]["required"]
    houjin_a = next(x["value"] for x in await hoshu.hoshu_sentakushi(db, "M_HOUJIN") if x["cd"] == "A")
    r = await hoshu.hoshu_hozon(db, "admin", "M_KOUTEI", {"houjin_id": str(houjin_a), "koutei_cd": "TEST1",
                                                          "koutei_mei": "試験工程", "koutei_kbn": "PROC"})
    assert r["koutei_cd"] == "TEST1" and r["houjin_id__label"].startswith("A")
    assert (await hoshu.hoshu_ichiran(db, "M_KOUTEI", kensaku="TEST"))["kensuu"] == 1
    r2 = await hoshu.hoshu_hozon(db, "admin", "M_KOUTEI", {"koutei_mei": "試験工程2", "koutei_kbn": "検査"}, r["id"])
    assert (r2["koutei_mei"], r2["koutei_kbn"]) == ("試験工程2", "INSP")          # 区分は表示名でもよい
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "admin", "M_KOUTEI", {"houjin_id": houjin_a, "koutei_cd": "TEST1", "koutei_kbn": "PROC"})
    assert e.value.code == "HOSHU_JUUFUKU"
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "admin", "M_KOUTEI", {"houjin_id": houjin_a, "koutei_kbn": "PROC"})
    assert e.value.code == "HOSHU_HISSU"
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "admin", "M_KOUTEI", {"houjin_id": houjin_a, "koutei_cd": "X", "koutei_kbn": "ZZZ"})
    assert e.value.code == "HOSHU_ATAI_FUSEI"
    # 使われている工程は削除できない、使われていなければ削除できる
    seikei = await _id(db, "SELECT koutei_id AS id FROM M_KOUTEI WHERE koutei_cd = 'SEIKEI'")
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_sakujo(db, "admin", "M_KOUTEI", seikei)
    assert e.value.code == "HOSHU_SANSHOU_ARI" and "ステップ" in e.value.message
    await hoshu.hoshu_sakujo(db, "admin", "M_KOUTEI", r["id"])
    assert (await hoshu.hoshu_ichiran(db, "M_KOUTEI", kensaku="TEST"))["kensuu"] == 0
    f = await hoshu.hoshu_fukusei(db, "M_KOUTEI", seikei)
    assert f["koutei_cd"] == "SEIKEI" and "koutei_id" not in f


async def test_bop_han(db):
    v2 = await _id(db, """SELECT b.seihin_bop_id AS id FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                           WHERE i.itm_cd = 'SEMI-2040' AND i.sub1 = 'A' AND b.han = 2""")
    w = await _id(db, """SELECT w.bop_hinmoku_wariate_id AS id FROM M_BOP_HINMOKU_WARIATE w
                          JOIN M_BOP_SHIYOU_KASHO u ON u.bop_shiyou_kasho_id = w.bop_shiyou_kasho_id
                         WHERE u.seihin_bop_id = $1 ORDER BY 1 LIMIT 1""", [v2])
    with pytest.raises(GyoumuError) as e:                         # 承認済の版の子は変更できない
        await hoshu.hoshu_hozon(db, "admin", "M_BOP_HINMOKU_WARIATE", {"kousei_suuryou": "2"}, w)
    assert e.value.code == "HOSHU_HAN_KOTEI"
    with pytest.raises(GyoumuError) as e:                         # 作成中の版（v3）があれば作らない（DESIGN_NOTES 251）
        await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", v2)
    assert e.value.code == "HOSHU_HAN_SAKUSEI_CHUU_ARI" and e.value.detail["han"] == 3 and "版3" in e.value.message
    from genpin.services import kousei
    await kousei.sakujo(db, "admin", "M_SEIHIN_BOP", e.value.detail["draft_id"])
    n = await hoshu.han_shinki(db, "admin", "M_SEIHIN_BOP", v2)
    assert n["han"] == 4                                          # 削除した v3 の番号は使わないので 4
    cnt = lambda t, fk, i: db.query(f"SELECT count(*)::int AS n FROM {t} WHERE {fk} = $1 AND sakujo_flg = 0", [i])  # noqa: E731
    assert (await cnt("M_BOP_SHIYOU_KASHO", "seihin_bop_id", n["id"]))[0]["n"] == 3
    assert (await cnt("M_BOP_SENI", "seihin_bop_id", n["id"]))[0]["n"] == 4
    w_new = await db.query("""SELECT count(*)::int AS n FROM M_BOP_HINMOKU_WARIATE w JOIN M_BOP_SHIYOU_KASHO u
                                ON u.bop_shiyou_kasho_id = w.bop_shiyou_kasho_id WHERE u.seihin_bop_id = $1""", [n["id"]])
    w_old = await db.query("""SELECT count(*)::int AS n FROM M_BOP_HINMOKU_WARIATE w JOIN M_BOP_SHIYOU_KASHO u
                                ON u.bop_shiyou_kasho_id = w.bop_shiyou_kasho_id WHERE u.seihin_bop_id = $1""", [v2])
    assert w_new[0]["n"] == w_old[0]["n"]
    # 遷移ルールの使用箇所は新しい版の使用箇所に付け替わっている
    bad = await db.query("""SELECT count(*)::int AS n FROM M_BOP_SENI s JOIN M_BOP_SHIYOU_KASHO u
                              ON u.bop_shiyou_kasho_id = s.seni_moto_bop_shiyou_kasho_id
                             WHERE s.seihin_bop_id = $1 AND u.seihin_bop_id <> $1""", [n["id"]])
    assert bad[0]["n"] == 0
    nw = await _id(db, """SELECT w.bop_hinmoku_wariate_id AS id FROM M_BOP_HINMOKU_WARIATE w
                           JOIN M_BOP_SHIYOU_KASHO u ON u.bop_shiyou_kasho_id = w.bop_shiyou_kasho_id
                          WHERE u.seihin_bop_id = $1 ORDER BY 1 LIMIT 1""", [n["id"]])
    await hoshu.hoshu_hozon(db, "admin", "M_BOP_HINMOKU_WARIATE", {"kousei_suuryou": "2"}, nw)   # 作成中は変更できる
    r = await hoshu.hoshu_hozon(db, "admin", "M_SEIHIN_BOP", {"joutai_kbn": "APPROVED"}, n["id"])
    assert r["joutai_kbn"] == "DRAFT"                              # 状態はフォームでは変えない
    s = await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", n["id"])
    assert s["haishi"] == [v2]
    st = {x["seihin_bop_id"]: x["joutai_kbn"] for x in await db.query(
        "SELECT seihin_bop_id, joutai_kbn FROM M_SEIHIN_BOP WHERE seihin_bop_id = ANY($1::bigint[])", [f"{{{v2},{n['id']}}}"])}
    assert st == {v2: "OBSOLETE", n["id"]: "APPROVED"}
    item = await _id(db, "SELECT hinmoku_id AS id FROM M_HINMOKU WHERE itm_cd = 'SEMI-2030'")
    with pytest.raises(GyoumuError) as e:                         # 廃止した版では発行できない
        await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=v2, hinmoku_id=item, suuryou=10, kyoten_cd="JP1")
    assert e.value.code == "BOP_MI_SHOUNIN"
    r = await genpinhyo.hakkou(db, "nakamura", seihin_bop_id=n["id"], hinmoku_id=item, suuryou=10, kyoten_cd="JP1")
    assert r["koutei"]["step_no"] == 10
    with pytest.raises(GyoumuError) as e:
        await hoshu.han_shounin(db, "admin", "M_SEIHIN_BOP", n["id"])
    assert e.value.code == "HOSHU_HAN_KOTEI"


async def test_group_and_kensa_han(db):
    g = await _id(db, "SELECT koutei_group_id AS id FROM M_KOUTEI_GROUP WHERE koutei_group_cd = 'G-SM'")
    n = await hoshu.han_shinki(db, "admin", "M_KOUTEI_GROUP", g)
    steps = await db.query("SELECT step_no FROM M_KOUTEI_GROUP_STEP WHERE koutei_group_id = $1 ORDER BY step_no", [n["id"]])
    assert [s["step_no"] for s in steps] == [10, 20, 30]
    seni = await db.query("""SELECT count(*)::int AS n FROM M_KOUTEI_GROUP_SENI x JOIN M_KOUTEI_GROUP_STEP s
                               ON s.koutei_group_step_id = x.seni_moto_koutei_group_step_id
                              WHERE x.koutei_group_id = $1 AND s.koutei_group_id = $1""", [n["id"]])
    assert seni[0]["n"] == 2
    await hoshu.han_shounin(db, "admin", "M_KOUTEI_GROUP", n["id"])
    assert (await db.query("SELECT joutai_kbn FROM M_KOUTEI_GROUP WHERE koutei_group_id = $1", [g]))[0]["joutai_kbn"] == "OBSOLETE"
    # 検査規格：承認済の版（とその項目）は変更できない。新しい版（作成中）は直せる（DESIGN_NOTES 220）
    used = await _id(db, "SELECT kensa_kikaku_id AS id FROM T_KENSA_KEKKA WHERE kensa_kikaku_id IS NOT NULL LIMIT 1")
    item = await _id(db, "SELECT kensa_kikaku_koumoku_id AS id FROM M_KENSA_KIKAKU_KOUMOKU WHERE kensa_kikaku_id = $1 LIMIT 1",
                     [used])
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "admin", "M_KENSA_KIKAKU_KOUMOKU", {"jougen": "6"}, item)
    assert e.value.code == "HOSHU_HAN_KOTEI"
    k = await hoshu.han_shinki(db, "admin", "M_KENSA_KIKAKU", used)
    assert k["han"] == 2
    nitem = await _id(db, "SELECT kensa_kikaku_koumoku_id AS id FROM M_KENSA_KIKAKU_KOUMOKU WHERE kensa_kikaku_id = $1 "
                          "ORDER BY koumoku_no DESC LIMIT 1", [k["id"]])
    r = await hoshu.hoshu_hozon(db, "admin", "M_KENSA_KIKAKU_KOUMOKU", {"jougen": "6"}, nitem)
    assert r["jougen"] == 6


async def test_saiban_kasanari(db):
    sh = (await db.query("SELECT * FROM M_SAIBAN_HANI ORDER BY saiban_hani_id LIMIT 1"))[0]
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "admin", "M_SAIBAN_HANI", {
            "houjin_id": sh["houjin_id"], "kyoten_id": sh["kyoten_id"], "settoubu": sh["settoubu"],
            "kaishi_no": sh["kaishi_no"] + 10, "shuuryou_no": sh["kaishi_no"] + 20, "tsugi_no": sh["kaishi_no"] + 10,
            "joutai_kbn": "ACTIVE"})
    assert e.value.code in ("HOSHU_KASANARI", "HOSHU_CHECK")


async def test_torikomi_csv(db):
    name, data = await hoshu.template_csv(db, "M_SOUCHI")
    header, rows = torikomi.read_table(name, data)
    assert header[0] == hoshu.hoshu_meta("M_SOUCHI")["columns"][0]["jp"] and len(rows) == 6
    cols = [c["col"] for c in hoshu.hoshu_meta("M_SOUCHI")["columns"]]
    i_mei, i_cd = cols.index("souchi_mei"), cols.index("souchi_cd")
    rows[0][i_mei] = "成形機1号（更新）"
    new = list(rows[1])
    new[i_cd], new[i_mei] = "CL-120-09", "成形機9号"
    r = await hoshu.torikomi(db, "admin", "M_SOUCHI", header + ["メモ"], rows + [new])
    assert (r["touroku"], r["koushin"], r["mushi"]) == (1, 6, ["メモ"])
    assert (await db.query("SELECT souchi_mei FROM M_SOUCHI WHERE souchi_cd = 'CL-120-01'"))[0]["souchi_mei"] == "成形機1号（更新）"
    bad = list(new)
    bad[i_cd] = "CL-120-10"
    bad[cols.index("kadou_joutai_kbn")] = "???"
    with pytest.raises(GyoumuError) as e:                         # 1行でも失敗したら何も入れない
        await hoshu.torikomi(db, "admin", "M_SOUCHI", header, [new[:i_cd] + ["CL-120-11"] + new[i_cd + 1:], bad])
    assert e.value.code == "HOSHU_TORIKOMI_ERR" and e.value.detail["errors"][0].startswith("3行目")
    assert not await db.query("SELECT 1 FROM M_SOUCHI WHERE souchi_cd = 'CL-120-11'")


def _xlsx(rows):
    """最小の .xlsx（共有文字列と数値）。"""
    strings, xml_rows = [], []
    for ri, r in enumerate(rows, 1):
        cells = []
        for ci, v in enumerate(r):
            ref = f"{chr(65 + ci)}{ri}"
            if isinstance(v, (int, float)):
                cells.append(f'<c r="{ref}"><v>{v}</v></c>')
            else:
                strings.append(v)
                cells.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
        xml_rows.append(f'<row r="{ri}">{"".join(cells)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/sharedStrings.xml", f'<sst {ns}>' + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{"".join(xml_rows)}</sheetData></worksheet>')
    return buf.getvalue()


async def test_torikomi_xlsx(db):
    h, rows = torikomi.read_table("x.xlsx", _xlsx([["法人", "装置型式コード", "装置型式名", "型番"],
                                                   ["A", "LS-01", "レーザー", "LS-01X"], ["A", "LS-02", "レーザー2", 1200.0]]))
    assert h[1] == "装置型式コード" and rows[1][3] == "1200"
    r = await hoshu.torikomi(db, "admin", "M_SOUCHI_KATASHIKI", h, rows)
    assert r["touroku"] == 2
    assert {x["souchi_katashiki_cd"] for x in await db.query("SELECT souchi_katashiki_cd FROM M_SOUCHI_KATASHIKI "
                                                            "WHERE souchi_katashiki_cd LIKE 'LS-%'")} == {"LS-01", "LS-02"}


async def test_koutei_eikyou(db):
    seikei = await _id(db, "SELECT koutei_id AS id FROM M_KOUTEI WHERE koutei_cd = 'SEIKEI'")
    r = await master.koutei_shiyou_kasho(db, seikei)
    assert r["steps"][0]["koutei_group_cd"] == "G-SM"
    assert {b["itm_cd"] for b in r["bops"]} >= {"SEMI-2040", "FG-7310-A"}
    assert any(x["genpinhyo_no"] == "JP1-0004821810" for x in r["lots"])
