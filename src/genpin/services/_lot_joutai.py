"""ロットの状態の組み合わせと物理状態の遷移の定義、T_LOT を書く唯一の入口（DESIGN_NOTES 227）。

ロットの状態は1つの列ではなく、物理状態・工程状態・品質状態・保留・今の数量・現在の使用箇所とステップ・リワークの戻り先と
復帰先などの組み合わせで表す。許される組み合わせを JOUKEN（行として成り立つ条件）と SENI（物理状態の遷移）にデータで持ち、
services の T_LOT の書き込みはすべて lot_touroku（登録）・lot_koushin（更新）を通して、書く前に検証する。
JOUKEN の SQL は T_LOT の CHECK 制約にもなる（tools/gen_ddl.py が読む。docs/DATA_MODEL.md の T_LOT の表と同じ内容）。

UI からは直接使わない（各サービスの公開関数を使う。点検は kanri.lot_joutai_tenken）。
"""
from __future__ import annotations

from typing import Callable

from genpin.db.base import D, Database, insert, one, update
from genpin.schema.codes import label
from .errors import GyoumuError

# 終わった物理状態（数量を持たない。ここから出るのは取消だけ。廃棄は戻さない）
OWARI = ("CONSUMED", "SHIPPED", "SCRAPPED")


def _nashi(r: dict, col: str) -> bool:
    return r.get(col) is None


# 行として成り立つ条件：(キー, 説明, CHECK の SQL, Python の判定)。どれも1行だけで決まる（DB の CHECK にする）。
# 条件は、今のコード・サンプル・全テストで実際に現れた組み合わせを集計して決めた（DESIGN_NOTES 227）。
# 数量0なら消費済、のような条件は置かない（棚卸で0になった在庫は在庫のまま。DESIGN_NOTES 56）。
# 在庫のまま着手する（物理状態＝在庫・工程状態＝着手中。DESIGN_NOTES 205）。保留・品質状態・用途は組み合わせを縛らない。
# SQL は NULL にならない書き方にする（CHECK は NULL を通すので、Python の判定と食い違わないように）。
JOUKEN: list[tuple[str, str, str, Callable[[dict], bool]]] = [
    ("OWARI_SUURYOU", "消費済・出荷済・廃棄のロットは数量0",
     "BUTSURI_JOUTAI_KBN NOT IN ('CONSUMED', 'SHIPPED', 'SCRAPPED') OR GENZAI_SUURYOU = 0",
     lambda r: r["butsuri_joutai_kbn"] not in OWARI or D(r["genzai_suuryou"]) == 0),
    ("SHIKAKE_STEP", "仕掛中のロットは現在のステップを持つ",
     "BUTSURI_JOUTAI_KBN <> 'WIP' OR GENZAI_KOUTEI_GROUP_STEP_ID IS NOT NULL",
     lambda r: r["butsuri_joutai_kbn"] != "WIP" or not _nashi(r, "genzai_koutei_group_step_id")),
    ("SHIYOU_KASHO_STEP", "現在の使用箇所とステップは両方あるか両方無い",
     "(GENZAI_BOP_SHIYOU_KASHO_ID IS NULL) = (GENZAI_KOUTEI_GROUP_STEP_ID IS NULL)",
     lambda r: _nashi(r, "genzai_bop_shiyou_kasho_id") == _nashi(r, "genzai_koutei_group_step_id")),
    ("KOUTEI_JOUTAI_STEP", "工程状態は現在のステップがあるときだけ持つ",
     "(GENZAI_KOUTEI_GROUP_STEP_ID IS NULL) = (KOUTEI_JOUTAI_KBN IS NULL)",
     lambda r: _nashi(r, "genzai_koutei_group_step_id") == _nashi(r, "koutei_joutai_kbn")),
    ("SHIYOU_KASHO_BOP", "現在の使用箇所があれば製品BOP（版）を持つ",
     "GENZAI_BOP_SHIYOU_KASHO_ID IS NULL OR SEIHIN_BOP_ID IS NOT NULL",
     lambda r: _nashi(r, "genzai_bop_shiyou_kasho_id") or not _nashi(r, "seihin_bop_id")),
    ("CHAKUSHU_BUTSURI", "着手中のロットは仕掛中か在庫",
     "KOUTEI_JOUTAI_KBN IS DISTINCT FROM 'RUN' OR BUTSURI_JOUTAI_KBN IN ('WIP', 'STOCK')",
     lambda r: r.get("koutei_joutai_kbn") != "RUN" or r["butsuri_joutai_kbn"] in ("WIP", "STOCK")),
    ("REWORK_RYOUHOU", "戻り先と復帰先は両方あるか両方無い",
     "(MODORISAKI_KOUTEI_GROUP_STEP_ID IS NULL) = (FUKKISAKI_KOUTEI_GROUP_STEP_ID IS NULL)",
     lambda r: _nashi(r, "modorisaki_koutei_group_step_id") == _nashi(r, "fukkisaki_koutei_group_step_id")),
    ("REWORK_STEP", "リワーク中（戻り先あり）のロットは現在のステップを持つ",
     "MODORISAKI_KOUTEI_GROUP_STEP_ID IS NULL OR GENZAI_KOUTEI_GROUP_STEP_ID IS NOT NULL",
     lambda r: _nashi(r, "modorisaki_koutei_group_step_id") or not _nashi(r, "genzai_koutei_group_step_id")),
]

# 物理状態の遷移：前の状態 → 動ける先（同じ状態のままはいつでもよい）。None＝新しいロット（登録）。
# 消費済・出荷済から戻すのは取消の処理だけ（TORIKESHI_NOMI）。廃棄・予約（使っていない区分値）からはどこへも動かない。
SENI: dict[str | None, frozenset[str]] = {
    None: frozenset({"WIP", "STOCK"}),                                       # 発行・完了の産出・分割統合・受入・ピッキング
    "WIP": frozenset({"STOCK", "TRANSIT", "CONSUMED", "SHIPPED", "SCRAPPED"}),
    "STOCK": frozenset({"WIP", "TRANSIT", "CONSUMED", "SHIPPED", "SCRAPPED"}),
    "TRANSIT": frozenset({"WIP", "STOCK"}),                                  # 到着・出発の取消
    "CONSUMED": frozenset({"WIP", "STOCK"}),                                 # 完了・分割統合の取消
    "SHIPPED": frozenset({"WIP", "STOCK"}),                                  # 出荷の取消
    "SCRAPPED": frozenset(),
    "RESERVED": frozenset(),
}
TORIKESHI_NOMI = frozenset({"CONSUMED", "SHIPPED"})


def torikeshi_no_shori(shori: str | None) -> bool:
    """取消の処理か（処理名の最後の部分が TORIKESHI で終わる。例 KOUTEI_JISSEKI.KANRYOU_TORIKESHI、LOT_HENKAN.TORIKESHI）。"""
    return bool(shori) and shori.rsplit(".", 1)[-1].endswith("TORIKESHI")


def _b(code: str | None) -> str:
    return label("BUTSURI_JOUTAI_KBN", code) if code else "（なし）"


def gyou_kenshou(r: dict) -> list[str]:
    """ロットの行（T_LOT の列名の小文字をキーにした dict）が JOUKEN を満たすか。戻り値: 満たさない条件の説明の list"""
    return [setsumei for _k, setsumei, _sql, ok in JOUKEN if not ok(r)]


def kenshou(mae: dict | None, ato: dict, shori: str | None = None) -> list[str]:
    """ロットの行（ato。T_LOT の列名の小文字をキーにした dict）が許される組み合わせか、mae（書く前の行。None＝新しいロット）
    からの遷移が許されるかを確かめる。行の条件は、この書き込みで新たに崩したものだけを返す（前の版の DB に残った違反の行でも、
    その違反に関わらない書き込みは止めない。残った違反は tenken で見つける）。

    戻り値: 違反の説明の list（空＝許される）
    """
    mae_ng = gyou_kenshou(mae) if mae is not None else []
    out = [x for x in gyou_kenshou(ato) if x not in mae_ng]
    mb = mae["butsuri_joutai_kbn"] if mae is not None else None
    ab = ato["butsuri_joutai_kbn"]
    if mae is None or mb != ab:
        if ab not in SENI.get(mb, frozenset()):
            out.append(f"物理状態は{_b(mb)}から{_b(ab)}へ動けない" if mae is not None else f"{_b(ab)}のロットは作れない")
        elif mb in TORIKESHI_NOMI and not torikeshi_no_shori(shori):
            out.append(f"{_b(mb)}から戻すのは取消だけ")
    if mae is not None and mae.get("sakujo_flg") and not ato.get("sakujo_flg"):
        out.append("無効にしたロットは戻さない")
    return out


def _tomeru(mae: dict | None, ato: dict, shori: str) -> None:
    ng = kenshou(mae, ato, shori)
    if ng:
        raise GyoumuError("LOT_JOUTAI_FUSEI", genpinhyo_no=ato.get("genpinhyo_no") or ato.get("lot_id"),
                          riyuu="、".join(ng))


async def lot_touroku(db: Database, user: str, shori: str, vals: dict) -> int:
    """新しいロットの行を、組み合わせを確かめてから登録する（_common.create_lot だけが使う）。

    戻り値: LOT_ID
    例外: LOT_JOUTAI_FUSEI（何も記録しない）
    """
    vals = {k.lower(): v for k, v in vals.items()}
    ato = {"genzai_suuryou": 0, "butsuri_joutai_kbn": "WIP", "horyuu_flg": 0, "sakujo_flg": 0, **vals}
    _tomeru(None, ato, shori)
    return await insert(db, "T_LOT", vals, user, shori)


async def lot_koushin(db: Database, user: str, shori: str, lot_id: int, vals: dict, *, ima: dict | None = None) -> dict:
    """ロットの行に vals を重ねた結果を確かめてから更新する（T_LOT の更新はすべてここを通す。状態に関わらない列も）。

    ima＝書く前の今の行（同じ取引の中で、この後にそのロットを書いていない get_lot・SELECT の行）。省略すると読み直す。
    戻り値: 更新した後の行（ima に vals を重ねた dict）
    例外: LOT_JOUTAI_FUSEI（書かない。呼び出し側の取引ごと巻き戻す）、LOT_NASHI
    """
    vals = {k.lower(): v for k, v in vals.items()}
    if ima is None or ima.get("lot_id") != lot_id:
        ima = await one(db, "SELECT * FROM T_LOT WHERE lot_id = $1", [lot_id])
        if ima is None:
            raise GyoumuError("LOT_NASHI", genpinhyo_no=lot_id)
    ato = {**ima, **vals}
    _tomeru(ima, ato, shori)
    await update(db, "T_LOT", lot_id, vals, user, shori)
    return ato


def tenken_sql() -> str:
    """全ロット（論理削除したものも）のうち、行として成り立たないものを、違反した条件のキーの配列とともに返す SQL。"""
    hairetsu = ", ".join(f"CASE WHEN NOT ({sql}) THEN '{k}' END" for k, _s, sql, _f in JOUKEN)
    return (f"SELECT lot_id, genpinhyo_no, sakujo_flg, array_remove(ARRAY[{hairetsu}], NULL)::text AS ihan FROM T_LOT "
            f"WHERE NOT ({' AND '.join(f'({sql})' for _k, _s, sql, _f in JOUKEN)}) ORDER BY lot_id")


async def tenken(db: Database) -> list[dict]:
    """全ロット（論理削除したものも）を JOUKEN で点検する。移行で CHECK を確かめられなかった前の版の行もここで見つかる。

    戻り値: [{'lot_id','genpinhyo_no','sakujo_flg','ihan': [違反の説明]}]（空＝違反なし）
    """
    setsumei = {k: s for k, s, _sql, _f in JOUKEN}
    out = []
    for r in await db.query(tenken_sql()):
        keys = [x for x in (r["ihan"] or "").strip("{}").split(",") if x]
        out.append({"lot_id": r["lot_id"], "genpinhyo_no": r["genpinhyo_no"], "sakujo_flg": r["sakujo_flg"],
                    "ihan": [setsumei[k] for k in keys]})
    return out
