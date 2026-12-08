"""作業標準（M_SAGYOU_HYOUJUN）と、データモデル設計書（docs/DATA_MODEL.md）からの生成。"""
import sys

from conftest import ROOT, lot

from genpin.schema.seed import SAGYOU_HYOUJUN
from genpin.services import koutei_jisseki as kj, master

sys.path.insert(0, str(ROOT / "tools"))


async def test_sagyou_hyoujun_latest_version(db):
    """ロットの品目×今の工程の承認済の版を手順つきで返す。前処理は版2（手順4つ）。無い組み合わせは None。"""
    l = await lot(db, "JP1-0004821802")          # SEMI-2030、ステップ20 前処理の開始待ち
    y = await kj.lot_yomikomi(db, "JP1-0004821802", "JP1")
    assert y["koutei"]["koutei_cd"] == "MAESHORI"
    sh = await master.sagyou_hyoujun(db, y["lot"]["hinmoku_id"], y["koutei"]["koutei_cd"])
    assert sh["han"] == 2 and sh["itm_cd"] == "SEMI-2030" and sh["joutai_kbn"] == "APPROVED"
    assert [t["tejun_no"] for t in sh["tejun"]] == [1, 2, 3, 4]
    assert sh["tejun"][0]["kanri_point"] == "液温 50±5℃"
    assert sh["chuui_jikou"] and sh["bunsho_sanshou"]
    assert await master.sagyou_hyoujun(db, l["hinmoku_id"], "KONPOU") is None


async def test_sagyou_hyoujun_list(db):
    """一覧は全版を状態つきで返す（前処理は版2が承認済、版1が廃止）。法人で絞れる。"""
    ws = await master.sagyou_hyoujun_list(db)
    assert len(ws) == len(SAGYOU_HYOUJUN)
    mae = [w for w in ws if w["itm_cd"] == "SEMI-2030" and w["koutei_cd"] == "MAESHORI"]
    assert [(w["han"], w["joutai_kbn"]) for w in mae] == [(2, "APPROVED"), (1, "OBSOLETE")]
    assert all(w["tejun"] for w in ws)
    assert {w["houjin_cd"] for w in await master.sagyou_hyoujun_list(db, "B")} == {"B"}


async def test_upgrade_adds_sagyou_hyoujun(db):
    """作業標準の表が無い版の DB に migrate.upgrade が表を足し、サンプルを入れる。もう一度流しても何もしない。"""
    from genpin.db import migrate
    await db.exec_script("DROP TABLE M_SAGYOU_HYOUJUN_TEJUN; DROP TABLE M_SAGYOU_HYOUJUN;")
    assert "m_sagyou_hyoujun.sagyou_hyoujun_id" in await migrate.upgrade(db)
    assert len(await master.sagyou_hyoujun_list(db)) == len(SAGYOU_HYOUJUN)
    assert await migrate.upgrade(db) == []
    # 監査ログのトリガーも付く（以後の変更が記録される）
    trg = await db.query("SELECT 1 FROM pg_trigger WHERE tgname = 'tr_kansa_m_sagyou_hyoujun'")
    assert trg


async def test_hoshu_sagyou_hyoujun(db):
    """マスタ保守：新しい版（作成中）は手順ごと写し、承認するまで使われない。作成中の版は直せて手順も足せる。承認すると
    切り替わり、前の版は廃止。承認済・廃止の版とその手順は変更できない（DESIGN_NOTES 220）。"""
    import pytest

    from genpin.services import hoshu
    from genpin.services.errors import GyoumuError
    assert "M_SAGYOU_HYOUJUN" in [t["table"] for g in hoshu.hoshu_tables() for t in g["tables"]]
    assert hoshu.hoshu_meta("M_SAGYOU_HYOUJUN")["han"]
    l = await lot(db, "JP1-0004821802")
    cur = await master.sagyou_hyoujun(db, l["hinmoku_id"], "MAESHORI")                  # 版2
    n = await hoshu.han_shinki(db, "admin", "M_SAGYOU_HYOUJUN", cur["sagyou_hyoujun_id"])
    assert n["han"] == 3
    assert (await master.sagyou_hyoujun(db, l["hinmoku_id"], "MAESHORI"))["sagyou_hyoujun_id"] == cur["sagyou_hyoujun_id"]
    # 承認済の版（版2）とその手順は変更できない
    with pytest.raises(GyoumuError) as e:
        await hoshu.hoshu_hozon(db, "admin", "M_SAGYOU_HYOUJUN", {"hyoujun_jikan_fun": "35"}, cur["sagyou_hyoujun_id"])
    assert e.value.code == "HOSHU_HAN_KOTEI"
    old_t = (await db.query("SELECT sagyou_hyoujun_tejun_id AS id FROM M_SAGYOU_HYOUJUN_TEJUN WHERE sagyou_hyoujun_id = $1 "
                            "LIMIT 1", [cur["sagyou_hyoujun_id"]]))[0]["id"]
    with pytest.raises(GyoumuError):
        await hoshu.hoshu_hozon(db, "admin", "M_SAGYOU_HYOUJUN_TEJUN", {"kanri_point": "x"}, old_t)
    # 新しい版は直せて、手順も足せる
    await hoshu.hoshu_hozon(db, "admin", "M_SAGYOU_HYOUJUN", {"hyoujun_jikan_fun": "35"}, n["id"])
    await hoshu.hoshu_hozon(db, "admin", "M_SAGYOU_HYOUJUN_TEJUN", {"sagyou_hyoujun_id": n["id"], "tejun_no": "5",
                                                                     "tejun_naiyou": "乾燥後に外観を見る"})
    s = await hoshu.han_shounin(db, "admin", "M_SAGYOU_HYOUJUN", n["id"])
    assert s["haishi"] == [cur["sagyou_hyoujun_id"]]
    new = await master.sagyou_hyoujun(db, l["hinmoku_id"], "MAESHORI")
    assert new["sagyou_hyoujun_id"] == n["id"] and new["hyoujun_jikan_fun"] == 35 and new["tejun"][-1]["tejun_no"] == 5
    assert [t["tejun_naiyou"] for t in new["tejun"][:-1]] == [t["tejun_naiyou"] for t in cur["tejun"]]
    # 参照の選択肢は「品目 工程 版（状態）」
    opts = await hoshu.hoshu_sentakushi(db, "M_SAGYOU_HYOUJUN")
    assert any(o["label"] == "SEMI-2030 前処理 版3（APPROVED）" for o in opts)


def test_schema_sql_is_generated_from_design_doc():
    """schema.sql は docs/DATA_MODEL.md から gen_ddl.py で作ったものと一致する（手で直していない・作り直し忘れが無い）。"""
    import gen_ddl
    sql, meta = gen_ddl.generate()
    assert sql == (ROOT / "src/genpin/schema/schema.sql").read_text(encoding="utf-8")
    assert "M_SAGYOU_HYOUJUN" in meta["tables"] and "M_SAGYOU_HYOUJUN_TEJUN" in meta["tables"]
