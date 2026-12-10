"""マスタ参照（UI のマスタ参照画面・選択肢用）。すべて SAKUJO_FLG = 0 の行だけを返す。"""
from __future__ import annotations

from genpin.db.base import Database, one
from .errors import GyoumuError


async def houjin_list(db: Database) -> list[dict]:
    """法人。戻り値: [{'houjin_id','houjin_cd','houjin_mei','kuni_cd','kinou_tsuuka_cd','kijun_timezone'}]"""
    return await db.query("SELECT houjin_id, houjin_cd, houjin_mei, kuni_cd, kinou_tsuuka_cd, kijun_timezone FROM M_HOUJIN "
                          "WHERE sakujo_flg = 0 ORDER BY houjin_cd")


async def kyoten_list(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """拠点。戻り値: [{'kyoten_id','kyoten_cd','kyoten_mei','kyoten_kbn','timezone','houjin_cd','torihikisaki_cd'}]"""
    params, cond = [], ""
    if houjin_cd:
        params.append(houjin_cd)
        cond = " AND h.houjin_cd = $1"
    return await db.query(f"""SELECT k.kyoten_id, k.kyoten_cd, k.kyoten_mei, k.kyoten_kbn, k.timezone, h.houjin_cd,
                                     t.torihikisaki_cd
                                FROM M_KYOTEN k JOIN M_HOUJIN h ON h.houjin_id = k.houjin_id
                                LEFT JOIN M_TORIHIKISAKI t ON t.torihikisaki_id = k.torihikisaki_id
                               WHERE k.sakujo_flg = 0{cond} ORDER BY h.houjin_cd, k.kyoten_cd""", params)


async def sagyouku_list(db: Database, kyoten_cd: str | None = None) -> list[dict]:
    """作業区。戻り値: [{'sagyouku_id','sagyouku_cd','sagyouku_mei','kyoten_cd'}]"""
    params, cond = [], ""
    if kyoten_cd:
        params.append(kyoten_cd)
        cond = " AND k.kyoten_cd = $1"
    return await db.query(f"""SELECT s.sagyouku_id, s.sagyouku_cd, s.sagyouku_mei, k.kyoten_cd
                                FROM M_SAGYOUKU s JOIN M_KYOTEN k ON k.kyoten_id = s.kyoten_id
                               WHERE s.sakujo_flg = 0{cond} ORDER BY k.kyoten_cd, s.sagyouku_cd""", params)


async def sagyousha_list(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """作業者。戻り値: [{'sagyousha_id','sagyousha_cd','sagyousha_mei','houjin_cd','sagyouku_cd','login_id','yuukou_flg'}]"""
    params, cond = [], ""
    if houjin_cd:
        params.append(houjin_cd)
        cond = " AND h.houjin_cd = $1"
    return await db.query(f"""SELECT w.sagyousha_id, w.sagyousha_cd, w.sagyousha_mei, h.houjin_cd, s.sagyouku_cd,
                                     u.login_id, w.yuukou_flg
                                FROM M_SAGYOUSHA w JOIN M_HOUJIN h ON h.houjin_id = w.houjin_id
                                LEFT JOIN M_SAGYOUKU s ON s.sagyouku_id = w.sagyouku_id
                                LEFT JOIN M_USER u ON u.user_id = w.user_id
                               WHERE w.sakujo_flg = 0{cond} ORDER BY h.houjin_cd, w.sagyousha_cd""", params)


async def souchi_list(db: Database, kyoten_cd: str | None = None) -> list[dict]:
    """装置（型式つき）。戻り値: [{'souchi_id','souchi_cd','souchi_mei','kadou_joutai_kbn','souchi_katashiki_cd',
    'souchi_katashiki_mei','kyoten_cd','sagyouku_cd'}]"""
    params, cond = [], ""
    if kyoten_cd:
        params.append(kyoten_cd)
        cond = " AND k.kyoten_cd = $1"
    return await db.query(f"""SELECT s.souchi_id, s.souchi_cd, s.souchi_mei, s.kadou_joutai_kbn, t.souchi_katashiki_cd,
                                     t.souchi_katashiki_mei, k.kyoten_cd, a.sagyouku_cd
                                FROM M_SOUCHI s JOIN M_SOUCHI_KATASHIKI t ON t.souchi_katashiki_id = s.souchi_katashiki_id
                                JOIN M_KYOTEN k ON k.kyoten_id = s.kyoten_id
                                LEFT JOIN M_SAGYOUKU a ON a.sagyouku_id = s.sagyouku_id
                               WHERE s.sakujo_flg = 0{cond} ORDER BY k.kyoten_cd, s.souchi_cd""", params)


async def torihikisaki_list(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """取引先。戻り値: [{'torihikisaki_id','torihikisaki_cd','torihikisaki_mei','torihikisaki_kbn','houjin_cd','aite_houjin_cd','gaibu_cd'}]"""
    params, cond = [], ""
    if houjin_cd:
        params.append(houjin_cd)
        cond = " AND h.houjin_cd = $1"
    return await db.query(f"""SELECT t.torihikisaki_id, t.torihikisaki_cd, t.torihikisaki_mei, t.torihikisaki_kbn, h.houjin_cd,
                                     a.houjin_cd AS aite_houjin_cd, t.gaibu_cd
                                FROM M_TORIHIKISAKI t JOIN M_HOUJIN h ON h.houjin_id = t.houjin_id
                                LEFT JOIN M_HOUJIN a ON a.houjin_id = t.aite_houjin_id
                               WHERE t.sakujo_flg = 0{cond} ORDER BY h.houjin_cd, t.torihikisaki_cd""", params)


async def hinmoku_list(db: Database, *, houjin_cd: str | None = None, hinmoku_kbn: str | None = None,
                       kensaku: str | None = None) -> list[dict]:
    """品目（グループ共通品目の対応つき）。kensaku は品目コード・品目名の部分一致。

    戻り値: [{'hinmoku_id','houjin_cd','itm_cd','sub1','sub2','sub3','hinmoku_mei','hinmoku_kbn','kijun_tani',
              'lot_kanri_kbn','zumen_sanshou','yuukou_nissuu'（有効日数。無ければ None）,'shukka_kensa_flg',
              'kyoutsuu_hinmoku_cd','kyoutsuu_hinmoku_mei','kansan_keisuu'}]
    """
    conds, params = ["i.sakujo_flg = 0"], []
    if houjin_cd:
        params.append(houjin_cd)
        conds.append(f"h.houjin_cd = ${len(params)}")
    if hinmoku_kbn:
        params.append(hinmoku_kbn)
        conds.append(f"i.hinmoku_kbn = ${len(params)}")
    if kensaku:
        params.append(f"%{kensaku}%")
        conds.append(f"(i.itm_cd ILIKE ${len(params)} OR i.hinmoku_mei ILIKE ${len(params)})")
    return await db.query(f"""
        SELECT i.hinmoku_id, h.houjin_cd, i.itm_cd, i.sub1, i.sub2, i.sub3, i.hinmoku_mei, i.hinmoku_kbn, i.kijun_tani,
               i.lot_kanri_kbn, i.zumen_sanshou, i.yuukou_nissuu, i.shukka_kensa_flg,
               g.kyoutsuu_hinmoku_cd, g.kyoutsuu_hinmoku_mei, x.kansan_keisuu
          FROM M_HINMOKU i JOIN M_HOUJIN h ON h.houjin_id = i.houjin_id
          LEFT JOIN M_HINMOKU_TAIOU x ON x.hinmoku_id = i.hinmoku_id AND x.sakujo_flg = 0
          LEFT JOIN M_KYOUTSUU_HINMOKU g ON g.kyoutsuu_hinmoku_id = x.kyoutsuu_hinmoku_id
         WHERE {' AND '.join(conds)} ORDER BY h.houjin_cd, i.itm_cd, i.sub1, i.sub2, i.sub3""", params)


async def kyoutsuu_hinmoku_list(db: Database) -> list[dict]:
    """グループ共通品目と各法人の対応品目。戻り値: [{'kyoutsuu_hinmoku_cd','kyoutsuu_hinmoku_mei','kijun_tani',
    'taiou': [{'houjin_cd','itm_cd','sub1','hinmoku_mei','kansan_keisuu'}]}]"""
    gs = await db.query("SELECT kyoutsuu_hinmoku_id, kyoutsuu_hinmoku_cd, kyoutsuu_hinmoku_mei, kijun_tani "
                        "FROM M_KYOUTSUU_HINMOKU WHERE sakujo_flg = 0 ORDER BY kyoutsuu_hinmoku_cd")
    for g in gs:
        g["taiou"] = await db.query("""SELECT h.houjin_cd, i.itm_cd, i.sub1, i.hinmoku_mei, x.kansan_keisuu
                                         FROM M_HINMOKU_TAIOU x JOIN M_HINMOKU i ON i.hinmoku_id = x.hinmoku_id
                                         JOIN M_HOUJIN h ON h.houjin_id = i.houjin_id
                                        WHERE x.kyoutsuu_hinmoku_id = $1 AND x.sakujo_flg = 0 ORDER BY h.houjin_cd""",
                                    [g.pop("kyoutsuu_hinmoku_id")])
    return gs


async def koutei_list(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """工程（使える装置型式つき）。戻り値: [{'koutei_id','houjin_cd','koutei_cd','koutei_mei','koutei_kbn','souchi_katashiki': [cd]}]"""
    params, cond = [], ""
    if houjin_cd:
        params.append(houjin_cd)
        cond = " AND h.houjin_cd = $1"
    rows = await db.query(f"""SELECT p.koutei_id, h.houjin_cd, p.koutei_cd, p.koutei_mei, p.koutei_kbn
                                FROM M_KOUTEI p JOIN M_HOUJIN h ON h.houjin_id = p.houjin_id
                               WHERE p.sakujo_flg = 0{cond} ORDER BY h.houjin_cd, p.koutei_cd""", params)
    for r in rows:
        r["souchi_katashiki"] = [x["souchi_katashiki_cd"] for x in await db.query(
            "SELECT t.souchi_katashiki_cd FROM M_KOUTEI_SOUCHI_KATASHIKI x JOIN M_SOUCHI_KATASHIKI t "
            "ON t.souchi_katashiki_id = x.souchi_katashiki_id WHERE x.koutei_id = $1 AND x.sakujo_flg = 0 "
            "ORDER BY t.souchi_katashiki_cd", [r["koutei_id"]])]
    return rows


async def koutei_group_list(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """工程グループ（ステップとグループ内遷移つき）。

    戻り値: [{'koutei_group_id','houjin_cd','koutei_group_cd','koutei_group_mei','han','joutai_kbn','tekiyou_kaishi_bi',
              'steps': [{'koutei_group_step_id','step_no','koutei_cd','koutei_mei','step_shubetsu_kbn','shikyuu_keitai_kbn'}],
              'seni': [{'moto_step_no','saki_step_no','seni_shubetsu_kbn'}],
              'shiyou_seihin': [{'itm_cd','han'}]（この工程グループを使う製品BOP）}]
    """
    params, cond = [], ""
    if houjin_cd:
        params.append(houjin_cd)
        cond = " AND h.houjin_cd = $1"
    gs = await db.query(f"""SELECT g.koutei_group_id, h.houjin_cd, g.koutei_group_cd, g.koutei_group_mei, g.han, g.joutai_kbn,
                                   g.tekiyou_kaishi_bi
                              FROM M_KOUTEI_GROUP g JOIN M_HOUJIN h ON h.houjin_id = g.houjin_id
                             WHERE g.sakujo_flg = 0{cond} ORDER BY h.houjin_cd, g.koutei_group_cd, g.han""", params)
    for g in gs:
        gid = g["koutei_group_id"]
        g["steps"] = await db.query("""SELECT s.koutei_group_step_id, s.step_no, p.koutei_cd, p.koutei_mei, s.step_shubetsu_kbn,
                                              s.shikyuu_keitai_kbn
                                         FROM M_KOUTEI_GROUP_STEP s JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                                        WHERE s.koutei_group_id = $1 AND s.sakujo_flg = 0 ORDER BY s.step_no""", [gid])
        g["seni"] = await db.query("""SELECT a.step_no AS moto_step_no, b.step_no AS saki_step_no, t.seni_shubetsu_kbn
                                        FROM M_KOUTEI_GROUP_SENI t
                                        JOIN M_KOUTEI_GROUP_STEP a ON a.koutei_group_step_id = t.seni_moto_koutei_group_step_id
                                        JOIN M_KOUTEI_GROUP_STEP b ON b.koutei_group_step_id = t.seni_saki_koutei_group_step_id
                                       WHERE t.koutei_group_id = $1 AND t.sakujo_flg = 0 ORDER BY a.step_no, b.step_no""", [gid])
        g["shiyou_seihin"] = await db.query("""SELECT DISTINCT i.itm_cd, i.sub1, b.han FROM M_BOP_SHIYOU_KASHO u
                                                 JOIN M_SEIHIN_BOP b ON b.seihin_bop_id = u.seihin_bop_id
                                                 JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                                                WHERE u.koutei_group_id = $1 AND u.sakujo_flg = 0 ORDER BY i.itm_cd""", [gid])
    return gs


async def seihin_bop_list(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """製品BOP の版の一覧。戻り値: [{'seihin_bop_id','houjin_cd','itm_cd','sub1','hinmoku_mei','han','joutai_kbn','tekiyou_kaishi_bi'}]"""
    params, cond = [], ""
    if houjin_cd:
        params.append(houjin_cd)
        cond = " AND h.houjin_cd = $1"
    return await db.query(f"""SELECT b.seihin_bop_id, h.houjin_cd, i.itm_cd, i.sub1, i.hinmoku_mei, b.han, b.joutai_kbn,
                                     b.tekiyou_kaishi_bi
                                FROM M_SEIHIN_BOP b JOIN M_HOUJIN h ON h.houjin_id = b.houjin_id
                                JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                               WHERE b.sakujo_flg = 0{cond} ORDER BY h.houjin_cd, i.itm_cd, b.han""", params)


async def seihin_bop_shousai(db: Database, seihin_bop_id: int) -> dict:
    """製品BOP の詳細：使用箇所（工程グループ・既定の実施拠点・標準LT）、各ステップ（拠点上書き・品目割当）、遷移ルール。

    戻り値: {'seihin_bop_id','houjin_cd','itm_cd','sub1','hinmoku_mei','han','joutai_kbn',
             'shiyou_kasho': [{'bop_shiyou_kasho_id','shiyou_jun','koutei_group_cd','koutei_group_mei','kitei_jisshi_kyoten_cd',
                               'hyoujun_lt','steps': [{'koutei_group_step_id','step_no','koutei_cd','koutei_mei','step_shubetsu_kbn',
                                   'shikyuu_keitai_kbn','jisshi_kyoten_cd','jisshi_kyoten_mei','uwagaki': bool,
                                   'tounyuu': [{'itm_cd','sub1','hinmoku_mei','kousei_suuryou','kijun_tani'}],
                                   'sanshutsu': [{'itm_cd','sub1','hinmoku_mei','sanshutsu_hiritsu','hyoujun_budomari'}]}]}],
             'seni': [{'moto_shiyou_jun','moto_koutei_group_mei','saki_shiyou_jun','saki_koutei_group_mei','saki_step_no',
                       'seni_shubetsu_kbn'}]}
    """
    b = await one(db, """SELECT b.seihin_bop_id, h.houjin_cd, i.itm_cd, i.sub1, i.hinmoku_mei, b.han, b.joutai_kbn, b.tekiyou_kaishi_bi
                           FROM M_SEIHIN_BOP b JOIN M_HOUJIN h ON h.houjin_id = b.houjin_id
                           JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                          WHERE b.seihin_bop_id = $1 AND b.sakujo_flg = 0""", [seihin_bop_id])
    if not b:
        raise GyoumuError("MASTER_NASHI", taishou="製品BOP", cd=seihin_bop_id)
    us = await db.query("""SELECT u.bop_shiyou_kasho_id, u.shiyou_jun, g.koutei_group_id, g.koutei_group_cd, g.koutei_group_mei,
                                  k.kyoten_cd AS kitei_jisshi_kyoten_cd, k.kyoten_mei AS kitei_jisshi_kyoten_mei, u.hyoujun_lt
                             FROM M_BOP_SHIYOU_KASHO u JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = u.koutei_group_id
                             JOIN M_KYOTEN k ON k.kyoten_id = u.kitei_jisshi_kyoten_id
                            WHERE u.seihin_bop_id = $1 AND u.sakujo_flg = 0 ORDER BY u.shiyou_jun""", [seihin_bop_id])
    for u in us:
        u["steps"] = await db.query("""
            SELECT s.koutei_group_step_id, s.step_no, p.koutei_cd, p.koutei_mei, s.step_shubetsu_kbn, s.shikyuu_keitai_kbn,
                   COALESCE(ok.kyoten_cd, $3) AS jisshi_kyoten_cd, COALESCE(ok.kyoten_mei, $4) AS jisshi_kyoten_mei,
                   (o.bop_step_kyoten_id IS NOT NULL) AS uwagaki
              FROM M_KOUTEI_GROUP_STEP s JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
              LEFT JOIN M_BOP_STEP_KYOTEN o ON o.bop_shiyou_kasho_id = $2 AND o.koutei_group_step_id = s.koutei_group_step_id
                                           AND o.sakujo_flg = 0
              LEFT JOIN M_KYOTEN ok ON ok.kyoten_id = o.jisshi_kyoten_id
             WHERE s.koutei_group_id = $1 AND s.sakujo_flg = 0 ORDER BY s.step_no""",
                                    [u["koutei_group_id"], u["bop_shiyou_kasho_id"], u["kitei_jisshi_kyoten_cd"],
                                     u["kitei_jisshi_kyoten_mei"]])
        for s in u["steps"]:
            w = await db.query("""SELECT w.tounyuu_sanshutsu_kbn, i.itm_cd, i.sub1, i.hinmoku_mei, i.kijun_tani, w.kousei_suuryou,
                                         w.sanshutsu_hiritsu, w.hyoujun_budomari
                                    FROM M_BOP_HINMOKU_WARIATE w JOIN M_HINMOKU i ON i.hinmoku_id = w.hinmoku_id
                                   WHERE w.bop_shiyou_kasho_id = $1 AND w.koutei_group_step_id = $2 AND w.sakujo_flg = 0
                                   ORDER BY w.bop_hinmoku_wariate_id""", [u["bop_shiyou_kasho_id"], s["koutei_group_step_id"]])
            s["tounyuu"] = [x for x in w if x["tounyuu_sanshutsu_kbn"] == "IN"]
            s["sanshutsu"] = [x for x in w if x["tounyuu_sanshutsu_kbn"] == "OUT"]
        u.pop("koutei_group_id")
        u.pop("kitei_jisshi_kyoten_mei")
    b["shiyou_kasho"] = us
    b["seni"] = await db.query("""
        SELECT a.shiyou_jun AS moto_shiyou_jun, ga.koutei_group_mei AS moto_koutei_group_mei,
               c.shiyou_jun AS saki_shiyou_jun, gc.koutei_group_mei AS saki_koutei_group_mei, st.step_no AS saki_step_no,
               r.seni_shubetsu_kbn
          FROM M_BOP_SENI r
          JOIN M_BOP_SHIYOU_KASHO a ON a.bop_shiyou_kasho_id = r.seni_moto_bop_shiyou_kasho_id
          JOIN M_KOUTEI_GROUP ga ON ga.koutei_group_id = a.koutei_group_id
          JOIN M_BOP_SHIYOU_KASHO c ON c.bop_shiyou_kasho_id = r.seni_saki_bop_shiyou_kasho_id
          JOIN M_KOUTEI_GROUP gc ON gc.koutei_group_id = c.koutei_group_id
          LEFT JOIN M_KOUTEI_GROUP_STEP st ON st.koutei_group_step_id = r.seni_saki_koutei_group_step_id
         WHERE r.seihin_bop_id = $1 AND r.sakujo_flg = 0 ORDER BY a.shiyou_jun, r.seni_shubetsu_kbn""", [seihin_bop_id])
    return b


async def kensa_kikaku_list(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """検査規格（全版。項目つき）。戻り値: [{'kensa_kikaku_id','houjin_cd','itm_cd','sub1','koutei_cd','koutei_mei','han',
    'joutai_kbn'（版の状態。検査に使うのは承認済。DESIGN_NOTES 220）,'nukitori_houshiki_kbn',
    'koumoku': [{'koumoku_no','kensa_koumoku_mei','kagen','jougen','hantei_houshiki_kbn'}]}]"""
    params, cond = [], ""
    if houjin_cd:
        params.append(houjin_cd)
        cond = " AND h.houjin_cd = $1"
    ks = await db.query(f"""SELECT s.kensa_kikaku_id, h.houjin_cd, i.itm_cd, i.sub1, p.koutei_cd, p.koutei_mei, s.han,
                                   s.joutai_kbn, s.nukitori_houshiki_kbn
                              FROM M_KENSA_KIKAKU s JOIN M_HOUJIN h ON h.houjin_id = s.houjin_id
                              JOIN M_HINMOKU i ON i.hinmoku_id = s.hinmoku_id JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                             WHERE s.sakujo_flg = 0{cond} ORDER BY h.houjin_cd, i.itm_cd, p.koutei_cd, s.han""", params)
    for k in ks:
        k["koumoku"] = await db.query("""SELECT koumoku_no, kensa_koumoku_mei, kagen, jougen, hantei_houshiki_kbn
                                           FROM M_KENSA_KIKAKU_KOUMOKU WHERE kensa_kikaku_id = $1 AND sakujo_flg = 0
                                          ORDER BY koumoku_no""", [k["kensa_kikaku_id"]])
    return ks


_SAGYOU_HYOUJUN_SELECT = """SELECT s.sagyou_hyoujun_id, h.houjin_cd, i.itm_cd, i.sub1, i.hinmoku_mei, p.koutei_cd, p.koutei_mei,
                                    s.han, s.joutai_kbn, s.hyoujun_jikan_fun, s.chuui_jikou, s.bunsho_sanshou
                               FROM M_SAGYOU_HYOUJUN s JOIN M_HOUJIN h ON h.houjin_id = s.houjin_id
                               JOIN M_HINMOKU i ON i.hinmoku_id = s.hinmoku_id JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                              WHERE s.sakujo_flg = 0"""


async def _sagyou_hyoujun_tejun(db: Database, sagyou_hyoujun_id: int) -> list[dict]:
    return await db.query("""SELECT tejun_no, tejun_naiyou, kanri_point FROM M_SAGYOU_HYOUJUN_TEJUN
                              WHERE sagyou_hyoujun_id = $1 AND sakujo_flg = 0 ORDER BY tejun_no""", [sagyou_hyoujun_id])


async def sagyou_hyoujun_list(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """作業標準（全版。手順つき）。戻り値: [{'sagyou_hyoujun_id','houjin_cd','itm_cd','sub1','hinmoku_mei','koutei_cd',
    'koutei_mei','han','joutai_kbn'（版の状態。工程実績入力に出すのは承認済。DESIGN_NOTES 220）,'hyoujun_jikan_fun','chuui_jikou',
    'bunsho_sanshou','tejun': [{'tejun_no','tejun_naiyou','kanri_point'}]}]（品目×工程ごとに新しい版から）"""
    params, cond = [], ""
    if houjin_cd:
        params.append(houjin_cd)
        cond = " AND h.houjin_cd = $1"
    rows = await db.query(_SAGYOU_HYOUJUN_SELECT + cond + " ORDER BY h.houjin_cd, i.itm_cd, i.sub1, p.koutei_cd, s.han DESC",
                          params)
    for r in rows:
        r["tejun"] = await _sagyou_hyoujun_tejun(db, r["sagyou_hyoujun_id"])
    return rows


async def sagyou_hyoujun(db: Database, hinmoku_id: int, koutei_cd: str) -> dict | None:
    """品目×工程の作業標準（承認済の版。工程実績入力の「作業標準」用）。承認済の版が無ければ None（作成中の版は承認する
    まで出さない。DESIGN_NOTES 220）。戻り値: sagyou_hyoujun_list の1件と同じ形"""
    r = await one(db, _SAGYOU_HYOUJUN_SELECT + " AND s.hinmoku_id = $1 AND p.koutei_cd = $2 AND p.houjin_id = i.houjin_id"
                                               " AND s.joutai_kbn = 'APPROVED' ORDER BY s.han DESC LIMIT 1",
                  [hinmoku_id, koutei_cd])
    if r is None:
        return None
    r["tejun"] = await _sagyou_hyoujun_tejun(db, r["sagyou_hyoujun_id"])
    return r


async def hinmoku_shiyou_kasho(db: Database, hinmoku_id: int) -> dict:
    """品目の使用箇所（どの製品BOPのどのステップで投入・産出されるか）と、その品目を使う仕掛・在庫のロット（変更の影響確認用）。

    戻り値: {'wariate': [{'seihin_bop_id','itm_cd'(製品),'han','joutai_kbn'(製品BOP の版の状態),'shiyou_jun','koutei_group_mei',
                          'step_no','koutei_mei','tounyuu_sanshutsu_kbn'}],
             'lots': [{'genpinhyo_no','butsuri_joutai_kbn','genzai_suuryou','kyoten_cd'}]}
    """
    w = await db.query("""SELECT b.seihin_bop_id, pi.itm_cd, b.han, b.joutai_kbn, u.shiyou_jun, g.koutei_group_mei, s.step_no, p.koutei_mei, w.tounyuu_sanshutsu_kbn
                            FROM M_BOP_HINMOKU_WARIATE w
                            JOIN M_BOP_SHIYOU_KASHO u ON u.bop_shiyou_kasho_id = w.bop_shiyou_kasho_id
                            JOIN M_SEIHIN_BOP b ON b.seihin_bop_id = u.seihin_bop_id
                            JOIN M_HINMOKU pi ON pi.hinmoku_id = b.hinmoku_id
                            JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = u.koutei_group_id
                            JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_step_id = w.koutei_group_step_id
                            JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                           WHERE w.hinmoku_id = $1 AND w.sakujo_flg = 0 ORDER BY pi.itm_cd, b.han, u.shiyou_jun, s.step_no""",
                        [hinmoku_id])
    lots = await db.query("""SELECT l.genpinhyo_no, l.butsuri_joutai_kbn, l.genzai_suuryou, k.kyoten_cd
                               FROM T_LOT l JOIN M_KYOTEN k ON k.kyoten_id = l.shozai_kyoten_id
                              WHERE l.hinmoku_id = $1 AND l.sakujo_flg = 0 AND l.genzai_suuryou > 0
                                AND l.butsuri_joutai_kbn IN ('WIP','STOCK','TRANSIT') ORDER BY l.genpinhyo_no""", [hinmoku_id])
    return {"wariate": w, "lots": lots}


async def code_list(db: Database, code_shubetsu: str) -> list[dict]:
    """コードマスタ（M_CODE）。戻り値: [{'code','hyouji_mei_ja','hyouji_mei_en'}]（表示順）"""
    return await db.query("SELECT code, hyouji_mei_ja, hyouji_mei_en FROM M_CODE WHERE code_shubetsu = $1 AND sakujo_flg = 0 "
                          "ORDER BY hyouji_jun, code", [code_shubetsu])


async def code_shubetsu_list(db: Database) -> list[dict]:
    """コードマスタ（M_CODE）にあるコード種別と件数（マスタ参照画面の「コード」タブ用）。

    戻り値: [{'code_shubetsu','kensuu'}]（コード種別の名前順）
    """
    return await db.query("SELECT code_shubetsu, count(*)::int AS kensuu FROM M_CODE WHERE sakujo_flg = 0 "
                          "GROUP BY code_shubetsu ORDER BY code_shubetsu")


async def user_list(db: Database) -> list[dict]:
    """利用者（ログイン画面用）。戻り値: [{'user_id','login_id','hyouji_mei','houjin_cd','joutai_kbn','roles': [ROLE_CD]}]"""
    us = await db.query("""SELECT u.user_id, u.login_id, u.hyouji_mei, h.houjin_cd, u.joutai_kbn FROM M_USER u
                             JOIN M_HOUJIN h ON h.houjin_id = u.houjin_id WHERE u.sakujo_flg = 0 ORDER BY u.login_id""")
    for u in us:
        u["roles"] = [r["role_cd"] for r in await db.query(
            "SELECT DISTINCT r.role_cd FROM M_USER_ROLE x JOIN M_ROLE r ON r.role_id = x.role_id "
            "WHERE x.user_id = $1 AND x.sakujo_flg = 0 ORDER BY r.role_cd", [u["user_id"]])]
    return us


async def riyousha_settei(db: Database, login_id: str, sagyouku_cd: str | None = None) -> dict:
    """画面の「利用者・作業区」を組み立てる（起動時の既定と、切替ダイアログで使う）。

    引数: login_id＝M_USER.LOGIN_ID、sagyouku_cd＝作業区（省略時は利用者に結び付いた作業者の作業区。
          作業者が無ければ利用者の法人の最初の拠点の最初の作業区）
    戻り値: {'user_cd','user_mei','houjin_id','houjin_cd','houjin_mei','kyoten_id','kyoten_cd','kyoten_mei',
             'sagyouku_id','sagyouku_cd','sagyouku_mei','sagyousha_cd'（利用者に結び付いた作業者。無ければ None）,
             'sagyousha_mei','roles': [ROLE_CD], 'gengo': 表示言語（M_USER.HYOUJI_GENGO_CD。'ja'／'en'）}
    例外: MASTER_NASHI（利用者・作業区が無い）
    """
    u = await one(db, """SELECT u.user_id, u.login_id, u.hyouji_mei, u.hyouji_gengo_cd, h.houjin_id, h.houjin_cd, h.houjin_mei
                           FROM M_USER u JOIN M_HOUJIN h ON h.houjin_id = u.houjin_id
                          WHERE u.login_id = $1 AND u.sakujo_flg = 0""", [login_id])
    if not u:
        raise GyoumuError("MASTER_NASHI", taishou="利用者", cd=login_id)
    w = await one(db, """SELECT w.sagyousha_cd, w.sagyousha_mei, s.sagyouku_cd FROM M_SAGYOUSHA w
                           LEFT JOIN M_SAGYOUKU s ON s.sagyouku_id = w.sagyouku_id
                          WHERE w.user_id = $1 AND w.sakujo_flg = 0 ORDER BY w.sagyousha_cd LIMIT 1""", [u["user_id"]])
    cd = sagyouku_cd or (w["sagyouku_cd"] if w else None)
    base = """SELECT s.sagyouku_id, s.sagyouku_cd, s.sagyouku_mei, k.kyoten_id, k.kyoten_cd, k.kyoten_mei
                FROM M_SAGYOUKU s JOIN M_KYOTEN k ON k.kyoten_id = s.kyoten_id
               WHERE s.sakujo_flg = 0"""
    if cd:
        s = await one(db, base + " AND s.sagyouku_cd = $1", [cd])
    else:
        s = await one(db, base + " AND k.houjin_id = $1 ORDER BY k.kyoten_cd, s.sagyouku_cd LIMIT 1", [u["houjin_id"]])
    if not s:
        raise GyoumuError("MASTER_NASHI", taishou="作業区", cd=cd or "")
    roles = [r["role_cd"] for r in await db.query(
        "SELECT DISTINCT r.role_cd FROM M_USER_ROLE x JOIN M_ROLE r ON r.role_id = x.role_id "
        "WHERE x.user_id = $1 AND x.sakujo_flg = 0 ORDER BY r.role_cd", [u["user_id"]])]
    return {"user_cd": u["login_id"], "user_mei": u["hyouji_mei"], "gengo": u["hyouji_gengo_cd"] or "ja",
            "houjin_id": u["houjin_id"], "houjin_cd": u["houjin_cd"],
            "houjin_mei": u["houjin_mei"], "kyoten_id": s["kyoten_id"], "kyoten_cd": s["kyoten_cd"],
            "kyoten_mei": s["kyoten_mei"], "sagyouku_id": s["sagyouku_id"], "sagyouku_cd": s["sagyouku_cd"],
            "sagyouku_mei": s["sagyouku_mei"], "sagyousha_cd": w["sagyousha_cd"] if w else None,
            "sagyousha_mei": w["sagyousha_mei"] if w else None, "roles": roles}


async def koutei_shiyou_kasho(db: Database, koutei_id: int) -> dict:
    """工程の使用箇所（変更の影響確認）：その工程を持つ工程グループのステップ、そのグループを使う製品BOP、
    そのステップにいる仕掛のロット。

    戻り値: {'steps': [{'koutei_group_cd','han','joutai_kbn','step_no'}],
             'bops': [{'itm_cd','sub1','han','joutai_kbn','koutei_group_cd'}],
             'lots': [{'genpinhyo_no','koutei_joutai_kbn','genzai_suuryou','tani','kyoten_cd'}]}
    """
    steps = await db.query("""SELECT g.koutei_group_cd, g.han, g.joutai_kbn, s.step_no, s.koutei_group_step_id
                                FROM M_KOUTEI_GROUP_STEP s JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = s.koutei_group_id
                               WHERE s.koutei_id = $1 AND s.sakujo_flg = 0 AND g.sakujo_flg = 0
                               ORDER BY g.koutei_group_cd, g.han, s.step_no""", [koutei_id])
    bops = await db.query("""SELECT DISTINCT i.itm_cd, i.sub1, b.han, b.joutai_kbn, g.koutei_group_cd
                               FROM M_KOUTEI_GROUP_STEP s JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = s.koutei_group_id
                               JOIN M_BOP_SHIYOU_KASHO u ON u.koutei_group_id = g.koutei_group_id AND u.sakujo_flg = 0
                               JOIN M_SEIHIN_BOP b ON b.seihin_bop_id = u.seihin_bop_id AND b.sakujo_flg = 0
                               JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                              WHERE s.koutei_id = $1 AND s.sakujo_flg = 0
                              ORDER BY i.itm_cd, i.sub1, b.han""", [koutei_id])
    lots = await db.query("""SELECT l.genpinhyo_no, l.koutei_joutai_kbn, l.genzai_suuryou, l.tani, k.kyoten_cd
                               FROM T_LOT l JOIN M_KOUTEI_GROUP_STEP s ON s.koutei_group_step_id = l.genzai_koutei_group_step_id
                               JOIN M_KYOTEN k ON k.kyoten_id = l.shozai_kyoten_id
                              WHERE s.koutei_id = $1 AND l.sakujo_flg = 0 AND l.genzai_suuryou > 0
                                AND l.butsuri_joutai_kbn IN ('WIP','TRANSIT') ORDER BY l.genpinhyo_no""", [koutei_id])
    return {"steps": [{k: v for k, v in s.items() if k != "koutei_group_step_id"} for s in steps], "bops": bops,
            "lots": lots}
