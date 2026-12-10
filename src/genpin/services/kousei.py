"""製品構成（BOM・BOP）：製品が出来上がるまでの「工程グループ → 工程（ステップ）→ 使う品目・出来る品目・装置・作業標準」を
ひとまとめに引く照会と、その画面（ui/screens/kousei.py）用の登録の補助。

- 照会は製品BOP の数によらず決まった回数の SQL で引き、Python で階層に組み立てる（ブラウザの PGlite で遅くならないように）。
- 1行ごとの登録・変更は hoshu.hoshu_hozon（表定義から作る汎用の保守。版の固定・必須・重複の検証つき）をそのまま使う。
  ここに足すのは、子ごとの削除（sakujo）と、使用箇所を足すときに前の使用箇所からの進み方も足す（shiyou_kasho_tsuika）だけ。
- 主材（工程を流れる品目）と部材の区別は実行時にはロットの品目で決まる（koutei_jisseki._buzai_list）。ここでは表示のために、
  投入品目のうち「原材料でない」「この製品BOP のどこかで産出される」「製品BOP の対象品目」のどれかに当たるものを主材とみなす。
判断は docs/DESIGN_NOTES.md の「製品構成の画面」。
"""
from __future__ import annotations

from decimal import Decimal

from genpin.db.base import D, Database, insert, one, pk_column, update
from genpin.schema.codes import label as code_label
from . import hoshu
from ._common import int_array
from .errors import GyoumuError

S_SAKUJO = "KOUSEI.SAKUJO"
S_TSUIKA = "KOUSEI.SHIYOU_KASHO_TSUIKA"
S_KORITSU = "KOUSEI.KORITSU_HAZUSU"

# 子ごと消すときの子の表：親の表 → [(子の表, 親を指す列…)]
_KO: dict[str, list[tuple[str, tuple[str, ...]]]] = {
    "M_BOP_SHIYOU_KASHO": [("M_BOP_HINMOKU_WARIATE", ("bop_shiyou_kasho_id",)),
                           ("M_BOP_STEP_KYOTEN", ("bop_shiyou_kasho_id",)),
                           ("M_BOP_SENI", ("seni_moto_bop_shiyou_kasho_id", "seni_saki_bop_shiyou_kasho_id"))],
    "M_SEIHIN_BOP": [("M_BOP_SENI", ("seihin_bop_id",)), ("M_BOP_SHIYOU_KASHO", ("seihin_bop_id",))],
    "M_KOUTEI_GROUP_STEP": [("M_KOUTEI_GROUP_SENI", ("seni_moto_koutei_group_step_id", "seni_saki_koutei_group_step_id"))],
    "M_KOUTEI_GROUP": [("M_KOUTEI_GROUP_SENI", ("koutei_group_id",)), ("M_KOUTEI_GROUP_STEP", ("koutei_group_id",))],
    "M_SAGYOU_HYOUJUN": [("M_SAGYOU_HYOUJUN_TEJUN", ("sagyou_hyoujun_id",))],
}


def _nagare(ids: list, edges: list[tuple]) -> dict:
    """実際に流れる順（0 から）。ids＝番号順の ID、edges＝[(元, 先)]（進み方。リワークなどの戻りは渡さない）。
    進み方をたどって、元より先が必ず後ろになるように並べる（分岐の合流は、遠回りの道の後ろ）。同じ深さは番号順。
    進み方が輪になっているときは番号順のまま。"""
    depth = {i: 0 for i in ids}
    es = [(a, b) for a, b in edges if a != b and a in depth and b in depth]
    for _ in range(len(ids) + 1):
        changed = False
        for a, b in es:
            if depth[b] < depth[a] + 1:
                depth[b], changed = depth[a] + 1, True
        if not changed:
            break
    else:
        return {i: n for n, i in enumerate(ids)}
    order = sorted(ids, key=lambda i: (depth[i], ids.index(i)))
    return {i: n for n, i in enumerate(order)}


def _by(rows: list[dict], key: str) -> dict:
    out: dict = {}
    for r in rows:
        out.setdefault(r[key], []).append(r)
    return out


# ---------------------------------------------------------------------------
# 工程（装置型式・作業標準・検査規格）の付帯情報
# ---------------------------------------------------------------------------
async def _koutei_futai(db: Database, koutei_ids: set) -> dict:
    """工程ごとの装置型式（その型式の装置つき）・作業標準（承認済と作成中の版。手順つき）・検査規格（承認済と作成中の版）。
    廃止の版は出さない（DESIGN_NOTES 220）。
    戻り値: {'katashiki': {koutei_id: [...]}, 'hyoujun': {koutei_id: [...]}, 'kensa': {koutei_id: [...]}}"""
    if not koutei_ids:
        return {"katashiki": {}, "hyoujun": {}, "kensa": {}}
    ks = int_array(koutei_ids)
    kat = await db.query("""SELECT x.koutei_souchi_katashiki_id, x.koutei_id, t.souchi_katashiki_id, t.souchi_katashiki_cd,
                                   t.souchi_katashiki_mei, t.kataban
                              FROM M_KOUTEI_SOUCHI_KATASHIKI x JOIN M_SOUCHI_KATASHIKI t
                                ON t.souchi_katashiki_id = x.souchi_katashiki_id
                             WHERE x.koutei_id = ANY($1::bigint[]) AND x.sakujo_flg = 0
                             ORDER BY t.souchi_katashiki_cd""", [ks])
    souchi = []
    if kat:
        souchi = await db.query("""SELECT s.souchi_katashiki_id, s.souchi_cd, s.souchi_mei, s.kadou_joutai_kbn, k.kyoten_cd,
                                          a.sagyouku_cd
                                     FROM M_SOUCHI s JOIN M_KYOTEN k ON k.kyoten_id = s.kyoten_id
                                     LEFT JOIN M_SAGYOUKU a ON a.sagyouku_id = s.sagyouku_id
                                    WHERE s.souchi_katashiki_id = ANY($1::bigint[]) AND s.sakujo_flg = 0
                                    ORDER BY k.kyoten_cd, s.souchi_cd""", [int_array({r["souchi_katashiki_id"] for r in kat})])
    sby = _by(souchi, "souchi_katashiki_id")
    for r in kat:
        r["souchi"] = [{k: v for k, v in s.items() if k != "souchi_katashiki_id"} for s in sby.get(r["souchi_katashiki_id"], [])]
    hy = await db.query("""SELECT s.sagyou_hyoujun_id, s.koutei_id, s.hinmoku_id, i.itm_cd, i.sub1, i.hinmoku_mei, s.han,
                                  s.joutai_kbn, s.hyoujun_jikan_fun, s.chuui_jikou, s.bunsho_sanshou
                             FROM M_SAGYOU_HYOUJUN s JOIN M_HINMOKU i ON i.hinmoku_id = s.hinmoku_id
                            WHERE s.koutei_id = ANY($1::bigint[]) AND s.sakujo_flg = 0 AND s.joutai_kbn <> 'OBSOLETE'
                            ORDER BY i.itm_cd, i.sub1, s.han""", [ks])
    tejun = []
    if hy:
        tejun = await db.query("""SELECT sagyou_hyoujun_tejun_id, sagyou_hyoujun_id, tejun_no, tejun_naiyou, kanri_point
                                    FROM M_SAGYOU_HYOUJUN_TEJUN WHERE sagyou_hyoujun_id = ANY($1::bigint[]) AND sakujo_flg = 0
                                   ORDER BY tejun_no""", [int_array({r["sagyou_hyoujun_id"] for r in hy})])
    tby = _by(tejun, "sagyou_hyoujun_id")
    for r in hy:
        r["tejun"] = [{k: v for k, v in t.items() if k != "sagyou_hyoujun_id"} for t in tby.get(r["sagyou_hyoujun_id"], [])]
    ke = await db.query("""SELECT s.kensa_kikaku_id, s.koutei_id, s.hinmoku_id, i.itm_cd, i.sub1, s.han, s.joutai_kbn,
                                  s.nukitori_houshiki_kbn,
                                  (SELECT count(*)::int FROM M_KENSA_KIKAKU_KOUMOKU m WHERE m.kensa_kikaku_id = s.kensa_kikaku_id
                                      AND m.sakujo_flg = 0) AS koumoku_suu
                             FROM M_KENSA_KIKAKU s JOIN M_HINMOKU i ON i.hinmoku_id = s.hinmoku_id
                            WHERE s.koutei_id = ANY($1::bigint[]) AND s.sakujo_flg = 0 AND s.joutai_kbn <> 'OBSOLETE'
                            ORDER BY i.itm_cd, i.sub1, s.han""", [ks])
    return {"katashiki": _by(kat, "koutei_id"), "hyoujun": _by(hy, "koutei_id"), "kensa": _by(ke, "koutei_id")}


def _henka(tounyuu: list[dict], sanshutsu: list[dict], kansan: dict) -> dict | None:
    """ステップでの品目・単位の変化（主材 → 産出）。変わらなければ None。
    戻り値: {'hinmoku': 品目が変わるか, 'tani': 単位が変わるか, 'moto_tani', 'saki_tani',
             'keisuu': 主材1単位が産出の何単位か（単位が変わるのに換算が無ければ None）}"""
    shu = [x for x in tounyuu if x["shuzai"]]
    if not sanshutsu or not shu:
        return None
    moto = shu[0]
    hin = len(sanshutsu) > 1 or sanshutsu[0]["hinmoku_id"] not in [x["hinmoku_id"] for x in shu]
    saki = sanshutsu[0]
    mt, st = moto["kijun_tani"], saki["kijun_tani"]
    if not hin and mt == st:
        return None
    keisuu: Decimal | None = Decimal(1)
    if mt != st:   # _common.kansan_keisuu と同じ決め方
        a = kansan.get((saki["hinmoku_id"], mt))
        b = kansan.get((moto["hinmoku_id"], st))
        keisuu = D(a) if a else (Decimal(1) / D(b) if b else None)
    return {"hinmoku": hin, "tani": mt != st, "moto_tani": mt, "saki_tani": st, "keisuu": keisuu}


# ---------------------------------------------------------------------------
# 製品BOP の構成
# ---------------------------------------------------------------------------
async def _bop_kumitate(db: Database, where: str, params: list) -> list[dict]:
    bops = await db.query(f"""SELECT b.seihin_bop_id, b.houjin_id, h.houjin_cd, b.hinmoku_id, i.itm_cd, i.sub1, i.hinmoku_mei,
                                     i.hinmoku_kbn, i.kijun_tani, b.han, b.joutai_kbn, b.tekiyou_kaishi_bi
                                FROM M_SEIHIN_BOP b JOIN M_HOUJIN h ON h.houjin_id = b.houjin_id
                                JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                               WHERE b.sakujo_flg = 0 {where}
                               ORDER BY h.houjin_cd, i.itm_cd, i.sub1, b.han""", params)
    if not bops:
        return []
    bids = int_array({b["seihin_bop_id"] for b in bops})
    us = await db.query("""SELECT u.bop_shiyou_kasho_id, u.seihin_bop_id, u.shiyou_jun, g.koutei_group_id, g.koutei_group_cd,
                                  g.koutei_group_mei, g.han AS koutei_group_han, g.joutai_kbn AS koutei_group_joutai_kbn,
                                  k.kyoten_id AS kitei_jisshi_kyoten_id, k.kyoten_cd AS kitei_jisshi_kyoten_cd,
                                  k.kyoten_mei AS kitei_jisshi_kyoten_mei, u.hyoujun_lt
                             FROM M_BOP_SHIYOU_KASHO u JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = u.koutei_group_id
                             JOIN M_KYOTEN k ON k.kyoten_id = u.kitei_jisshi_kyoten_id
                            WHERE u.seihin_bop_id = ANY($1::bigint[]) AND u.sakujo_flg = 0 ORDER BY u.shiyou_jun""", [bids])
    steps, uwagaki, wari = [], [], []
    if us:
        uids = int_array({u["bop_shiyou_kasho_id"] for u in us})
        steps = await db.query("""SELECT s.koutei_group_step_id, s.koutei_group_id, s.step_no, p.koutei_id, p.koutei_cd,
                                         p.koutei_mei, p.koutei_kbn, s.step_shubetsu_kbn, s.shikyuu_keitai_kbn
                                    FROM M_KOUTEI_GROUP_STEP s JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                                   WHERE s.koutei_group_id = ANY($1::bigint[]) AND s.sakujo_flg = 0 ORDER BY s.step_no""",
                               [int_array({u["koutei_group_id"] for u in us})])
        uwagaki = await db.query("""SELECT o.bop_step_kyoten_id, o.bop_shiyou_kasho_id, o.koutei_group_step_id,
                                           k.kyoten_id, k.kyoten_cd, k.kyoten_mei
                                      FROM M_BOP_STEP_KYOTEN o JOIN M_KYOTEN k ON k.kyoten_id = o.jisshi_kyoten_id
                                     WHERE o.bop_shiyou_kasho_id = ANY($1::bigint[]) AND o.sakujo_flg = 0""", [uids])
        wari = await db.query("""SELECT w.bop_hinmoku_wariate_id, w.bop_shiyou_kasho_id, w.koutei_group_step_id,
                                        w.tounyuu_sanshutsu_kbn, w.kousei_suuryou, w.sanshutsu_hiritsu, w.hyoujun_budomari,
                                        i.hinmoku_id, i.itm_cd, i.sub1, i.hinmoku_mei, i.hinmoku_kbn, i.kijun_tani
                                   FROM M_BOP_HINMOKU_WARIATE w JOIN M_HINMOKU i ON i.hinmoku_id = w.hinmoku_id
                                  WHERE w.bop_shiyou_kasho_id = ANY($1::bigint[]) AND w.sakujo_flg = 0
                                  ORDER BY w.bop_hinmoku_wariate_id""", [uids])
    seni = await db.query("""SELECT r.bop_seni_id, r.seihin_bop_id, r.seni_moto_bop_shiyou_kasho_id AS moto_id,
                                    a.shiyou_jun AS moto_shiyou_jun, ga.koutei_group_mei AS moto_koutei_group_mei,
                                    r.seni_saki_bop_shiyou_kasho_id AS saki_id, c.shiyou_jun AS saki_shiyou_jun,
                                    gc.koutei_group_mei AS saki_koutei_group_mei,
                                    r.seni_saki_koutei_group_step_id AS saki_step_id, st.step_no AS saki_step_no,
                                    sp.koutei_mei AS saki_koutei_mei, r.seni_shubetsu_kbn
                               FROM M_BOP_SENI r
                               JOIN M_BOP_SHIYOU_KASHO a ON a.bop_shiyou_kasho_id = r.seni_moto_bop_shiyou_kasho_id
                               JOIN M_KOUTEI_GROUP ga ON ga.koutei_group_id = a.koutei_group_id
                               JOIN M_BOP_SHIYOU_KASHO c ON c.bop_shiyou_kasho_id = r.seni_saki_bop_shiyou_kasho_id
                               JOIN M_KOUTEI_GROUP gc ON gc.koutei_group_id = c.koutei_group_id
                               LEFT JOIN M_KOUTEI_GROUP_STEP st ON st.koutei_group_step_id = r.seni_saki_koutei_group_step_id
                               LEFT JOIN M_KOUTEI sp ON sp.koutei_id = st.koutei_id
                              WHERE r.seihin_bop_id = ANY($1::bigint[]) AND r.sakujo_flg = 0
                              ORDER BY a.shiyou_jun, c.shiyou_jun, r.bop_seni_id""", [bids])
    futai = await _koutei_futai(db, {s["koutei_id"] for s in steps})
    g_seni = []
    if us:
        g_seni = await db.query("""SELECT koutei_group_id, seni_moto_koutei_group_step_id AS a, seni_saki_koutei_group_step_id AS b
                                     FROM M_KOUTEI_GROUP_SENI WHERE koutei_group_id = ANY($1::bigint[]) AND sakujo_flg = 0""",
                                [int_array({u["koutei_group_id"] for u in us})])
    g_seni_by = _by(g_seni, "koutei_group_id")
    hin_ids = {w["hinmoku_id"] for w in wari} | {b["hinmoku_id"] for b in bops}
    kansan_rows = await db.query("""SELECT hinmoku_tani_kansan_id, hinmoku_id, tani, kansan_keisuu FROM M_HINMOKU_TANI_KANSAN
                                     WHERE hinmoku_id = ANY($1::bigint[]) AND sakujo_flg = 0 ORDER BY tani""",
                                 [int_array(hin_ids)])
    kansan = {(r["hinmoku_id"], r["tani"]): r["kansan_keisuu"] for r in kansan_rows if D(r["kansan_keisuu"]) > 0}
    kby = _by(kansan_rows, "hinmoku_id")
    us_by, st_by, seni_by = _by(us, "seihin_bop_id"), _by(steps, "koutei_group_id"), _by(seni, "seihin_bop_id")
    uw = {(o["bop_shiyou_kasho_id"], o["koutei_group_step_id"]): o for o in uwagaki}
    w_by: dict = {}
    for w in wari:
        w_by.setdefault((w["bop_shiyou_kasho_id"], w["koutei_group_step_id"]), []).append(w)
    st_ids = {g: {x["koutei_group_step_id"] for x in xs} for g, xs in st_by.items()}
    u_gid = {u["bop_shiyou_kasho_id"]: u["koutei_group_id"] for u in us}
    koritsu: dict = {}      # 使用箇所 → 工程グループの版に無い工程を指す行の数（DESIGN_NOTES 239）
    for x in [(w["bop_shiyou_kasho_id"], w["koutei_group_step_id"]) for w in wari] \
            + [(o["bop_shiyou_kasho_id"], o["koutei_group_step_id"]) for o in uwagaki] \
            + [(r["saki_id"], r["saki_step_id"]) for r in seni if r["saki_step_id"]]:
        if x[0] in u_gid and x[1] not in st_ids.get(u_gid[x[0]], set()):
            koritsu[x[0]] = koritsu.get(x[0], 0) + 1
    for b in bops:
        b["henshuu_ka"] = b["joutai_kbn"] == "DRAFT"
        mine = us_by.get(b["seihin_bop_id"], [])
        uid_set = {u["bop_shiyou_kasho_id"] for u in mine}
        all_w = [w for (u, _s), ws in w_by.items() if u in uid_set for w in ws]
        out_ids = {w["hinmoku_id"] for w in all_w if w["tounyuu_sanshutsu_kbn"] == "OUT"}
        hin_all = {w["hinmoku_id"] for w in all_w} | {b["hinmoku_id"]}
        b_seni = [r for r in seni_by.get(b["seihin_bop_id"], []) if r["seni_shubetsu_kbn"] != "REWORK"]
        u_jun = _nagare([u["bop_shiyou_kasho_id"] for u in mine], [(r["moto_id"], r["saki_id"]) for r in b_seni])
        for u in mine:
            u.pop("seihin_bop_id")
            u["nagare_jun"] = u_jun[u["bop_shiyou_kasho_id"]]
            u["tsugi"] = [{"shiyou_jun": r["saki_shiyou_jun"], "koutei_group_mei": r["saki_koutei_group_mei"],
                           "seni_shubetsu_kbn": r["seni_shubetsu_kbn"]} for r in b_seni
                          if r["moto_id"] == u["bop_shiyou_kasho_id"] and r["saki_id"] != r["moto_id"]]
            u["steps"] = []
            u["koritsu"] = koritsu.get(u["bop_shiyou_kasho_id"], 0)
            u["koritsu_utsuseru"] = u["koritsu_nokori"] = 0
            if u["koritsu"]:        # 保存し直すと移るものと、移せないもの（DESIGN_NOTES 249）
                k = await hoshu.tsukekae_keikaku(db, u["bop_shiyou_kasho_id"], u["koutei_group_id"])
                u["koritsu_utsuseru"], u["koritsu_nokori"] = len(k["utsusu"]), len(k["utsusenai_gyou"])
            g_steps = st_by.get(u["koutei_group_id"], [])
            s_jun = _nagare([x["koutei_group_step_id"] for x in g_steps],
                            [(e["a"], e["b"]) for e in g_seni_by.get(u["koutei_group_id"], [])])
            for s0 in g_steps:
                s = dict(s0)
                s.pop("koutei_group_id")
                s["nagare_jun"] = s_jun[s["koutei_group_step_id"]]
                o = uw.get((u["bop_shiyou_kasho_id"], s["koutei_group_step_id"]))
                s["bop_step_kyoten_id"] = o["bop_step_kyoten_id"] if o else None
                s["uwagaki"] = o is not None
                s["jisshi_kyoten_id"] = o["kyoten_id"] if o else u["kitei_jisshi_kyoten_id"]
                s["jisshi_kyoten_cd"] = o["kyoten_cd"] if o else u["kitei_jisshi_kyoten_cd"]
                s["jisshi_kyoten_mei"] = o["kyoten_mei"] if o else u["kitei_jisshi_kyoten_mei"]
                ws = []
                for w0 in w_by.get((u["bop_shiyou_kasho_id"], s["koutei_group_step_id"]), []):
                    w = {k: v for k, v in w0.items() if k not in ("bop_shiyou_kasho_id", "koutei_group_step_id")}
                    w["shuzai"] = (w["tounyuu_sanshutsu_kbn"] == "IN" and
                                   (w["hinmoku_kbn"] != "RAW" or w["hinmoku_id"] in out_ids or w["hinmoku_id"] == b["hinmoku_id"]))
                    w["tani_kansan"] = [{k: v for k, v in r.items() if k != "hinmoku_id"} for r in kby.get(w["hinmoku_id"], [])]
                    ws.append(w)
                s["tounyuu"] = [w for w in ws if w["tounyuu_sanshutsu_kbn"] == "IN"]
                s["sanshutsu"] = [w for w in ws if w["tounyuu_sanshutsu_kbn"] == "OUT"]
                s["henka"] = _henka(s["tounyuu"], s["sanshutsu"], kansan)
                s["souchi_katashiki"] = [{k: v for k, v in x.items() if k != "koutei_id"}
                                         for x in futai["katashiki"].get(s["koutei_id"], [])]
                s["sagyou_hyoujun"] = [{k: v for k, v in x.items() if k != "koutei_id"}
                                       for x in futai["hyoujun"].get(s["koutei_id"], []) if x["hinmoku_id"] in hin_all]
                s["kensa_kikaku"] = [{k: v for k, v in x.items() if k != "koutei_id"}
                                     for x in futai["kensa"].get(s["koutei_id"], []) if x["hinmoku_id"] in hin_all]
                u["steps"].append(s)
        _nagare_hinmoku(mine, b_seni, hin_all)
        b["shiyou_kasho"] = mine
        b["iriguchi"] = _iriguchi(mine)
        b["seni"] = [{k: v for k, v in r.items() if k != "seihin_bop_id"} for r in seni_by.get(b["seihin_bop_id"], [])]
        b["kakunin_ichi"] = _kakunin(b)
        b["kakunin"] = [x["text"] for x in b["kakunin_ichi"]]
    return bops


def _nagare_hinmoku(us: list[dict], seni: list[dict], hin_all: set) -> None:
    """工程ごとに「実際に流れる品目」（ロットの品目になりうるもの）を求めて 'nagare_hinmoku_ids' に入れ、作業標準・検査規格を
    その品目のものだけに絞る。流れる順に工程をたどり、投入（主材）の登録があればその品目、無ければ前の工程から来る品目
    （前の工程の産出。産出の登録が無ければそこを流れた品目のまま）。工程グループの最初は、進み方の元の工程グループを
    出た品目。どれからも決まらない工程は、製品BOP に出てくる品目すべて（隠しすぎないため）。"""
    deta: dict = {}
    for u in sorted(us, key=lambda x: x["nagare_jun"]):
        uid = u["bop_shiyou_kasho_id"]
        kita: set = set()
        for r in seni:
            if r["saki_id"] == uid and r["moto_id"] != uid:
                kita |= deta.get(r["moto_id"], set())
        for s in sorted(u["steps"], key=lambda x: x["nagare_jun"]):
            shu = {w["hinmoku_id"] for w in s["tounyuu"] if w["shuzai"]}
            nagare = shu or kita or {w["hinmoku_id"] for w in s["tounyuu"]}
            out = {w["hinmoku_id"] for w in s["sanshutsu"]}
            kita = out or nagare or kita
            miru = nagare or hin_all
            s["nagare_hinmoku_ids"] = sorted(miru)
            s["sagyou_hyoujun"] = [x for x in s["sagyou_hyoujun"] if x["hinmoku_id"] in miru]
            s["kensa_kikaku"] = [x for x in s["kensa_kikaku"] if x["hinmoku_id"] in miru]
        deta[uid] = kita


def _iriguchi(us: list[dict]) -> list[dict]:
    """入口の品目：最初の工程グループ（使用順の最小）の最初の工程（流れる順の先頭）に投入する主材。ロットを次の製品BOP へ
    引き継ぐときの候補と同じ決め方（koutei_jisseki._IRIGUCHI_SQL。DESIGN_NOTES 93）。"""
    if not us:
        return []
    u = min(us, key=lambda x: x["shiyou_jun"])
    out, seen = [], set()
    for s in sorted(u["steps"], key=lambda x: x["nagare_jun"])[:1]:
        for w in s["tounyuu"]:
            if w["shuzai"] and w["hinmoku_id"] not in seen:
                seen.add(w["hinmoku_id"])
                out.append({k: w[k] for k in ("hinmoku_id", "itm_cd", "sub1", "hinmoku_mei", "hinmoku_kbn", "kijun_tani")}
                           | {"shiyou_jun": u["shiyou_jun"], "koutei_group_mei": u["koutei_group_mei"],
                              "step_no": s["step_no"], "koutei_mei": s["koutei_mei"]})
    return out


def moto_bop(bops: list[dict], b: dict) -> list[dict]:
    """元になる中間品の製品BOP を遡って並べる（近い順。深さ優先）。b の入口の品目（_iriguchi）を対象品目に持つ同じ法人の
    製品BOP を元とし、その元の入口の品目…と遡る。版は承認済、無ければ廃止でない最新の版。同じ製品BOP は1度だけ出す。
    bops＝kousei_ichiran の戻り値（法人をまたいでもよい）。

    戻り値: [{'dan': 1（b のすぐ元）, 2, …, 'hinmoku': 入口の品目（_iriguchi の1行。'shiyou_jun','koutei_group_mei',
              'step_no','koutei_mei' は投入する側の工程）, 'saki_seihin_bop_id': 投入する側の製品BOP,
              'bop': 元の製品BOP の構成（bop_kousei と同じ形）}]
    """
    out: list[dict] = []
    seen = {b["seihin_bop_id"]}

    def erabu(houjin_id, hinmoku_id):
        hs = [x for x in bops if x["houjin_id"] == houjin_id and x["hinmoku_id"] == hinmoku_id
              and x["joutai_kbn"] != "OBSOLETE"]
        ok = [x for x in hs if x["joutai_kbn"] == "APPROVED"]
        return max(ok or hs, key=lambda x: x["han"]) if hs else None

    def walk(cur: dict, dan: int):
        for h in cur.get("iriguchi") or []:
            m = erabu(cur["houjin_id"], h["hinmoku_id"])
            if not m or m["seihin_bop_id"] in seen:
                continue
            seen.add(m["seihin_bop_id"])
            out.append({"dan": dan, "hinmoku": h, "saki_seihin_bop_id": cur["seihin_bop_id"], "bop": m})
            walk(m, dan + 1)

    walk(b, 1)
    return out


def _kakunin(b: dict) -> list[dict]:
    """登録内容の気づき（承認の前に見直す点）。止めはしない（工程グループの版に無い工程を指す行だけは承認で止める）。
    戻り値: [{'text','bop_shiyou_kasho_id'（どの工程グループの話か。製品BOP 全体なら None）,'koutei_group_step_id'}]"""
    out = []
    us = b["shiyou_kasho"]

    def add(text, u=None, s=None):
        out.append({"text": text, "bop_shiyou_kasho_id": u["bop_shiyou_kasho_id"] if u else None,
                    "koutei_group_step_id": s["koutei_group_step_id"] if s else None})

    if not us:
        add("工程グループがまだありません")
    saki = {r["saki_id"] for r in b["seni"] if r["seni_shubetsu_kbn"] != "REWORK"}
    for u in us[1:]:
        if u["bop_shiyou_kasho_id"] not in saki:
            add(f"{u['shiyou_jun']} {u['koutei_group_mei']} に進む「進み方」がありません", u)
    for u in us:
        if u["koutei_group_joutai_kbn"] != "APPROVED":
            jt = {"DRAFT": "作成中", "OBSOLETE": "廃止"}.get(u["koutei_group_joutai_kbn"], u["koutei_group_joutai_kbn"])
            add(f"{u['shiyou_jun']} {u['koutei_group_mei']} の工程グループの版が{jt}です", u)
        if u.get("koritsu_utsuseru"):
            add(f"{u['shiyou_jun']} {u['koutei_group_mei']}：今の版に無い工程を指す品目の割当など {u['koritsu_utsuseru']} 件"
                "（「直す」で保存し直すと同じ工程へ移ります）", u)
        if u.get("koritsu_nokori"):
            add(f"{u['shiyou_jun']} {u['koutei_group_mei']}：今の版に無い工程を指す品目の割当など {u['koritsu_nokori']} 件"
                "は移せません（今の版に同じ工程が無いか、対応が決まらない）。「移せない割当を外す」で外します", u)
        for s in u["steps"]:
            h = s["henka"]
            if h and h["tani"] and h["keisuu"] is None:
                add(f"{u['shiyou_jun']}-{s['step_no']} {s['koutei_mei']}：{h['moto_tani']} → {h['saki_tani']} の単位換算がありません",
                    u, s)
    return out


async def kousei_ichiran(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """すべての製品BOP（全版）の構成。一覧（階層の表）用。戻り値: bop_kousei と同じ形のリスト（法人・品目・版の順）"""
    if houjin_cd:
        return await _bop_kumitate(db, "AND h.houjin_cd = $1", [houjin_cd])
    return await _bop_kumitate(db, "", [])


async def bop_kousei(db: Database, seihin_bop_id: int) -> dict:
    """製品BOP 1版の構成（行の ID つき。画面で選んでその場で直すため）。

    戻り値: {'seihin_bop_id','houjin_id','houjin_cd','hinmoku_id','itm_cd','sub1','hinmoku_mei','hinmoku_kbn','kijun_tani','han',
             'joutai_kbn','tekiyou_kaishi_bi','henshuu_ka'（作成中＝直せる）,'kakunin': [見直す点の文],
             'kakunin_ichi': [{'text','bop_shiyou_kasho_id','koutei_group_step_id'}]（見直す点と、その場所。場所が無ければ None）,
             'shiyou_kasho': [{'bop_shiyou_kasho_id','shiyou_jun','nagare_jun'（進み方をたどった実際に流れる順。0 から。
                 リワークの戻りは数えない。リストの並びは使用順のまま）,'tsugi': [{'shiyou_jun','koutei_group_mei',
                 'seni_shubetsu_kbn'}]（次に進む工程グループ。無ければ最後）,'koutei_group_id','koutei_group_cd','koutei_group_mei',
                 'koutei_group_han','koutei_group_joutai_kbn','kitei_jisshi_kyoten_id','kitei_jisshi_kyoten_cd',
                 'kitei_jisshi_kyoten_mei','hyoujun_lt','koritsu'（工程グループの版に無い工程を指す品目割当・拠点の上書き・
                 入る工程の数。DESIGN_NOTES 239）,'koritsu_utsuseru'（そのうち保存し直すと移るもの）,
                 'koritsu_nokori'（そのうち移せないもの。koritsu_hazusu で外す。DESIGN_NOTES 249）,
                 'steps': [{'koutei_group_step_id','step_no','nagare_jun'（グループ内遷移をたどった順）,'koutei_id','koutei_cd',
                     'koutei_mei','koutei_kbn','step_shubetsu_kbn','shikyuu_keitai_kbn','jisshi_kyoten_id','jisshi_kyoten_cd','jisshi_kyoten_mei','uwagaki','bop_step_kyoten_id',
                     'tounyuu': [{'bop_hinmoku_wariate_id','hinmoku_id','itm_cd','sub1','hinmoku_mei','hinmoku_kbn','kijun_tani',
                                  'kousei_suuryou','shuzai'（主材とみなすか）,'tani_kansan': [{'hinmoku_tani_kansan_id','tani',
                                  'kansan_keisuu'}]}],
                     'sanshutsu': [{…同じ列。'sanshutsu_hiritsu','hyoujun_budomari'}],
                     'henka': None | {'hinmoku','tani','moto_tani','saki_tani','keisuu'}（主材 → 産出の品目・単位の変化）,
                     'souchi_katashiki': [{'koutei_souchi_katashiki_id','souchi_katashiki_id','souchi_katashiki_cd',
                         'souchi_katashiki_mei','kataban','souchi': [{'souchi_cd','souchi_mei','kadou_joutai_kbn','kyoten_cd',
                         'sagyouku_cd'}]}],
                     'sagyou_hyoujun': [{'sagyou_hyoujun_id','hinmoku_id','itm_cd','sub1','hinmoku_mei','han','joutai_kbn',
                         'hyoujun_jikan_fun','chuui_jikou','bunsho_sanshou','tejun': [{'sagyou_hyoujun_tejun_id','tejun_no',
                         'tejun_naiyou','kanri_point'}]}]（その工程を実際に流れる品目 × その工程の承認済と作成中の版）,
                     'nagare_hinmoku_ids': [その工程を実際に流れる品目の ID。投入（主材）の登録があればその品目、無ければ
                         前の工程から来る品目。決まらなければ製品BOP に出てくる品目すべて],
                     'kensa_kikaku': [{'kensa_kikaku_id','hinmoku_id','itm_cd','sub1','han','joutai_kbn',
                         'nukitori_houshiki_kbn','koumoku_suu'}]（承認済と作成中の版）}]}],
             'seni': [{'bop_seni_id','moto_id','moto_shiyou_jun','moto_koutei_group_mei','saki_id','saki_shiyou_jun',
                       'saki_koutei_group_mei','saki_step_id','saki_step_no','saki_koutei_mei','seni_shubetsu_kbn'}],
             'iriguchi': [{'hinmoku_id','itm_cd','sub1','hinmoku_mei','hinmoku_kbn','kijun_tani','shiyou_jun','koutei_group_mei',
                           'step_no','koutei_mei'}]（入口の品目：最初の工程に投入する主材。次の製品BOP へ引き継げる品目）,
             'moto': moto_bop の戻り値（元になる中間品の製品BOP を遡ったもの。bop_kousei だけ。kousei_ichiran には無い）}
    例外: MASTER_NASHI
    """
    rows = await _bop_kumitate(db, "AND b.seihin_bop_id = $1", [int(seihin_bop_id)])
    if not rows:
        raise GyoumuError("MASTER_NASHI", taishou="製品BOP", cd=seihin_bop_id)
    b = rows[0]
    b["moto"] = moto_bop(await _bop_kumitate(db, "AND b.houjin_id = $1", [b["houjin_id"]]), b)
    return b


def _kansan(moto_tani: str, moto: dict | None, saki: dict) -> Decimal | None:
    """流す品目（単位 moto_tani）1 が産出 saki の基準単位でいくつか（_henka・_common.kansan_keisuu と同じ決め方）。"""
    st = saki["kijun_tani"]
    if moto_tani == st:
        return Decimal(1)
    a = next((k["kansan_keisuu"] for k in saki.get("tani_kansan") or [] if k["tani"] == moto_tani and D(k["kansan_keisuu"]) > 0),
             None)
    if a:
        return D(a)
    b = next((k["kansan_keisuu"] for k in (moto or {}).get("tani_kansan") or [] if k["tani"] == st
              and D(k["kansan_keisuu"]) > 0), None)
    return Decimal(1) / D(b) if b else None


def _ato_e(s: dict, ato_shu: set, tani_of: dict, f: Decimal) -> Decimal | None:
    """部材表の製品1あたり：工程 s の産出のうち後へ流れるもの 1（f）に対して、s に入る流す品目の量。求められなければ None。"""
    nagareru = [o for o in s["sanshutsu"] if o["hinmoku_id"] in ato_shu]
    if not nagareru or len({o["kijun_tani"] for o in nagareru}) > 1:
        return None
    shu = [w for w in s["tounyuu"] if w["shuzai"]]
    if shu:
        moto, mt = shu[0], shu[0]["kijun_tani"]
    else:                   # 主材の登録が無い：前の工程から来る品目の単位（1つに決まるときだけ）
        tani = {tani_of.get(h) for h in s.get("nagare_hinmoku_ids") or []}
        if len(tani) != 1 or None in tani:
            return None
        moto, mt = None, tani.pop()
    goukei = Decimal(0)
    for o in nagareru:
        k = _kansan(mt, moto, o)
        if k is None:
            return None
        r = D(o["sanshutsu_hiritsu"]) if o.get("sanshutsu_hiritsu") not in (None, 0) else Decimal(1)
        y = D(o["hyoujun_budomari"]) if o.get("hyoujun_budomari") not in (None, 0) else Decimal(1)
        goukei += k * r * y
    return f / goukei if goukei else None


def buzai_hyou(bop: dict) -> list[dict]:
    """部材表（BOM）：製品BOP の構成（bop_kousei の戻り値）から、品目ごとに「どの工程で入れて、どの工程で出来るか」をまとめる。

    戻り値: [{'hinmoku_id','itm_cd','sub1','hinmoku_mei','hinmoku_kbn','kijun_tani',
              'shurui': 'BUZAI'（外から入れる部材）|'SHUZAI'（流す品目。投入と産出の両方に出る品目もここ）|'SANSHUTSU'（工程で出来る品目）,
              'tounyuu': [{'basho': '10-30 メッキ・膜厚選別', 'kousei_suuryou', 'nagare': 流れる順（0 から）}],
              'sanshutsu': [{'basho', 'sanshutsu_hiritsu', 'hyoujun_budomari', 'nagare'}],
              'seihin_atari': 部材だけ。製品1（基準単位）あたりの量の目安（Decimal。求められなければ None）}]
             （部材 → 流す品目 → 出来る品目の順。tounyuu・sanshutsu は流れる順）

    製品1あたり（DESIGN_NOTES 240・250）：流れる順（工程グループ・工程の nagare_jun）の最後の工程から遡り、工程ごとに
    「後へ流れる産出1あたりに要る流す品目の量」＝1 ÷ Σ（単位の換算 × 産出比率 × 標準歩留）を掛けていく（産出の登録が無い
    工程は 1）。Σ は、その工程の産出のうち後へ流れるもの（後の工程の主材になる品目と、製品BOP の品目。主材の登録が無い
    後の工程は、そこへ前の工程から来る品目。DESIGN_NOTES 270）の合計。
    部材の量＝構成数量 × その工程に入る流す品目の量。分岐は1本の並びとして数えるので目安。後へ流れる産出が無い・単位が
    揃わない・換算が無い・入る品目の単位が決まらない工程と、それより前は None（推測しない）。
    """
    items: dict = {}
    order = sorted(((u, s) for u in bop["shiyou_kasho"] for s in u["steps"]),
                   key=lambda x: (x[0].get("nagare_jun", 0), x[1].get("nagare_jun", 0), x[0]["shiyou_jun"], x[1]["step_no"]))
    jun = {(u["bop_shiyou_kasho_id"], s["koutei_group_step_id"]): i for i, (u, s) in enumerate(order)}
    tani_of = {w["hinmoku_id"]: w["kijun_tani"] for _u, s in order for w in s["tounyuu"] + s["sanshutsu"]}
    hairu: dict = {}            # 工程に入る流す品目の量（製品1あたり）
    f: Decimal | None = Decimal(1)
    ato_shu = {bop["hinmoku_id"]}     # 後の工程の主材と、製品BOP の品目（後へ流れる品目）
    mae_out: list[set] = []           # i 番目の工程より前の工程の産出の品目
    acc: set = set()
    for _u, s in order:
        mae_out.append(set(acc))
        acc |= {o["hinmoku_id"] for o in s["sanshutsu"]}
    for i in reversed(range(len(order))):
        u, s = order[i]
        if f is not None and s["sanshutsu"]:
            f = _ato_e(s, ato_shu, tani_of, f)
        hairu[(u["bop_shiyou_kasho_id"], s["koutei_group_step_id"])] = f
        shu = {w["hinmoku_id"] for w in s["tounyuu"] if w["shuzai"]}
        # 主材の登録が無い工程は、前の工程から来る品目（nagare_hinmoku_ids のうち、前の工程の産出）が後へ流れる
        # （_ato_e が入る品目の単位をそこから求めるのと合わせる。DESIGN_NOTES 270）
        ato_shu |= shu or (set(s.get("nagare_hinmoku_ids") or []) & mae_out[i])
    for u in bop["shiyou_kasho"]:
        for s in u["steps"]:
            basho = f"{u['shiyou_jun']}-{s['step_no']} {s['koutei_mei']}"
            nj = jun[(u["bop_shiyou_kasho_id"], s["koutei_group_step_id"])]
            fin = hairu[(u["bop_shiyou_kasho_id"], s["koutei_group_step_id"])]
            for w in s["tounyuu"] + s["sanshutsu"]:
                it = items.setdefault(w["hinmoku_id"], {
                    **{k: w[k] for k in ("hinmoku_id", "itm_cd", "sub1", "hinmoku_mei", "hinmoku_kbn", "kijun_tani")},
                    "tounyuu": [], "sanshutsu": [], "_shu": False, "_atari": Decimal(0)})
                if w["tounyuu_sanshutsu_kbn"] == "IN":
                    it["tounyuu"].append({"basho": basho, "kousei_suuryou": w["kousei_suuryou"], "nagare": nj})
                    q = w["kousei_suuryou"]
                    it["_atari"] = None if it["_atari"] is None or fin is None or q is None else it["_atari"] + D(q) * fin
                    it["_shu"] = it["_shu"] or w["shuzai"]
                else:
                    it["sanshutsu"].append({"basho": basho, "sanshutsu_hiritsu": w["sanshutsu_hiritsu"],
                                            "hyoujun_budomari": w["hyoujun_budomari"], "nagare": nj})
    out = []
    for it in items.values():
        shu = it.pop("_shu")
        atari = it.pop("_atari")
        it["shurui"] = "SANSHUTSU" if it["sanshutsu"] and not it["tounyuu"] else ("SHUZAI" if shu or it["sanshutsu"] else "BUZAI")
        it["seihin_atari"] = (atari.quantize(Decimal("0.000001")).normalize() if atari is not None else None) \
            if it["shurui"] == "BUZAI" else None
        it["tounyuu"].sort(key=lambda x: x["nagare"])
        it["sanshutsu"].sort(key=lambda x: x["nagare"])
        out.append(it)
    order = {"BUZAI": 0, "SHUZAI": 1, "SANSHUTSU": 2}
    out.sort(key=lambda x: (order[x["shurui"]], x["itm_cd"], x["sub1"] or ""))
    return out


# ---------------------------------------------------------------------------
# 工程グループの構成
# ---------------------------------------------------------------------------
async def koutei_group_ichiran(db: Database, houjin_cd: str | None = None) -> list[dict]:
    """工程グループ（全版）の構成。

    戻り値: [{'koutei_group_id','houjin_id','houjin_cd','koutei_group_cd','koutei_group_mei','han','joutai_kbn',
              'tekiyou_kaishi_bi','henshuu_ka',
              'steps': [{'koutei_group_step_id','step_no','nagare_jun'（グループ内遷移をたどった順。0 から）,'koutei_id',
                         'koutei_cd','koutei_mei','koutei_kbn','step_shubetsu_kbn','shikyuu_keitai_kbn',
                         'souchi_katashiki': [bop_kousei と同じ形]}],
              'seni': [{'koutei_group_seni_id','moto_step_id','moto_step_no','saki_step_id','saki_step_no','seni_shubetsu_kbn'}],
              'shiyou_seihin': [{'seihin_bop_id','itm_cd','sub1','han','joutai_kbn'}]（この工程グループを使う製品BOP）}]
    """
    params, cond = [], ""
    if houjin_cd:
        params.append(houjin_cd)
        cond = " AND h.houjin_cd = $1"
    gs = await db.query(f"""SELECT g.koutei_group_id, g.houjin_id, h.houjin_cd, g.koutei_group_cd, g.koutei_group_mei, g.han,
                                   g.joutai_kbn, g.tekiyou_kaishi_bi
                              FROM M_KOUTEI_GROUP g JOIN M_HOUJIN h ON h.houjin_id = g.houjin_id
                             WHERE g.sakujo_flg = 0{cond} ORDER BY h.houjin_cd, g.koutei_group_cd, g.han""", params)
    if not gs:
        return []
    gids = int_array({g["koutei_group_id"] for g in gs})
    steps = await db.query("""SELECT s.koutei_group_step_id, s.koutei_group_id, s.step_no, p.koutei_id, p.koutei_cd, p.koutei_mei,
                                     p.koutei_kbn, s.step_shubetsu_kbn, s.shikyuu_keitai_kbn
                                FROM M_KOUTEI_GROUP_STEP s JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id
                               WHERE s.koutei_group_id = ANY($1::bigint[]) AND s.sakujo_flg = 0 ORDER BY s.step_no""", [gids])
    seni = await db.query("""SELECT t.koutei_group_seni_id, t.koutei_group_id, a.koutei_group_step_id AS moto_step_id,
                                    a.step_no AS moto_step_no, b.koutei_group_step_id AS saki_step_id, b.step_no AS saki_step_no,
                                    t.seni_shubetsu_kbn
                               FROM M_KOUTEI_GROUP_SENI t
                               JOIN M_KOUTEI_GROUP_STEP a ON a.koutei_group_step_id = t.seni_moto_koutei_group_step_id
                               JOIN M_KOUTEI_GROUP_STEP b ON b.koutei_group_step_id = t.seni_saki_koutei_group_step_id
                              WHERE t.koutei_group_id = ANY($1::bigint[]) AND t.sakujo_flg = 0
                              ORDER BY a.step_no, b.step_no""", [gids])
    seihin = await db.query("""SELECT DISTINCT u.koutei_group_id, b.seihin_bop_id, i.itm_cd, i.sub1, b.han, b.joutai_kbn
                                 FROM M_BOP_SHIYOU_KASHO u JOIN M_SEIHIN_BOP b ON b.seihin_bop_id = u.seihin_bop_id
                                 JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                                WHERE u.koutei_group_id = ANY($1::bigint[]) AND u.sakujo_flg = 0 AND b.sakujo_flg = 0
                                ORDER BY i.itm_cd, i.sub1, b.han""", [gids])
    futai = await _koutei_futai(db, {s["koutei_id"] for s in steps})
    sby, eby, pby = _by(steps, "koutei_group_id"), _by(seni, "koutei_group_id"), _by(seihin, "koutei_group_id")
    for g in gs:
        gid = g["koutei_group_id"]
        g["henshuu_ka"] = g["joutai_kbn"] == "DRAFT"
        s_jun = _nagare([s["koutei_group_step_id"] for s in sby.get(gid, [])],
                        [(e["moto_step_id"], e["saki_step_id"]) for e in eby.get(gid, [])])
        g["steps"] = [{**{k: v for k, v in s.items() if k != "koutei_group_id"},
                       "nagare_jun": s_jun[s["koutei_group_step_id"]],
                       "souchi_katashiki": [{k: v for k, v in x.items() if k != "koutei_id"}
                                            for x in futai["katashiki"].get(s["koutei_id"], [])]} for s in sby.get(gid, [])]
        g["seni"] = [{k: v for k, v in x.items() if k != "koutei_group_id"} for x in eby.get(gid, [])]
        g["shiyou_seihin"] = [{k: v for k, v in x.items() if k != "koutei_group_id"} for x in pby.get(gid, [])]
    return gs


# ---------------------------------------------------------------------------
# 選択肢
# ---------------------------------------------------------------------------
# shurui → (SQL〔value・label・hosoku・kbn・houjin_id〕, 区分の種別〔表示名にする〕)
_SENTAKU = {
    "hinmoku": ("""SELECT x.hinmoku_id AS value, x.itm_cd || CASE WHEN x.sub1 <> '' THEN ' ' || x.sub1 ELSE '' END || '　'
                          || x.hinmoku_mei AS label, x.kijun_tani AS hosoku, x.hinmoku_kbn AS kbn, x.houjin_id
                     FROM M_HINMOKU x WHERE x.sakujo_flg = 0""", "HINMOKU_KBN"),
    "koutei": ("""SELECT x.koutei_id AS value, x.koutei_cd || '　' || COALESCE(x.koutei_mei, '') AS label, NULL AS hosoku,
                         x.koutei_kbn AS kbn, x.houjin_id FROM M_KOUTEI x WHERE x.sakujo_flg = 0""", "KOUTEI_KBN"),
    "koutei_group": ("""SELECT x.koutei_group_id AS value, x.koutei_group_cd || '　' || COALESCE(x.koutei_group_mei, '') AS label,
                               '版' || x.han AS hosoku, x.joutai_kbn AS kbn, x.houjin_id
                          FROM M_KOUTEI_GROUP x WHERE x.sakujo_flg = 0 AND x.joutai_kbn <> 'OBSOLETE'""", "HAN_JOUTAI_KBN"),
    "souchi_katashiki": ("""SELECT x.souchi_katashiki_id AS value, x.souchi_katashiki_cd || '　' || COALESCE(x.souchi_katashiki_mei, '')
                                   AS label, x.kataban AS hosoku, NULL AS kbn, x.houjin_id
                              FROM M_SOUCHI_KATASHIKI x WHERE x.sakujo_flg = 0""", None),
    "kyoten": ("""SELECT x.kyoten_id AS value, x.kyoten_cd || '　' || COALESCE(x.kyoten_mei, '') AS label, NULL AS hosoku,
                         x.kyoten_kbn AS kbn, NULL::bigint AS houjin_id FROM M_KYOTEN x WHERE x.sakujo_flg = 0""", "KYOTEN_KBN"),
    "houjin": ("""SELECT x.houjin_id AS value, x.houjin_cd || '　' || COALESCE(x.houjin_mei, '') AS label, NULL AS hosoku,
                         NULL AS kbn, NULL::bigint AS houjin_id FROM M_HOUJIN x WHERE x.sakujo_flg = 0""", None),
}


async def sentakushi(db: Database, shurui: str, houjin_id: int | None = None) -> list[dict]:
    """入力欄の選択肢。shurui＝'hinmoku'／'koutei'／'koutei_group'（廃止の版は除く）／'souchi_katashiki'／'kyoten'／'houjin'。
    houjin_id を渡すとその法人のものだけ（拠点・法人は絞らない。実施拠点は外注先・グループ工場も選べるため）。
    戻り値: [{'value': id, 'label', 'sub': 補足（区分の表示名・単位・版など）, 'kbn': 区分のコード（品目区分・版の状態など。無ければ None）,
             'tani': 品目の基準単位（'hinmoku' のとき。ほかは None。入力欄の数量の単位に出す）}]
    （表示名順）"""
    if shurui not in _SENTAKU:
        raise GyoumuError("HOSHU_TAISHOU_GAI", table=shurui)
    sql, kbn = _SENTAKU[shurui]
    rows = await db.query(f"SELECT * FROM ({sql}) q ORDER BY label")
    return [{"value": r["value"], "label": r["label"], "kbn": r["kbn"],
             "sub": "　".join(x for x in (r["hosoku"], code_label(kbn, r["kbn"]) if kbn and r["kbn"] else None) if x) or None,
             "tani": r["hosoku"] if shurui == "hinmoku" else None}
            for r in rows if houjin_id is None or r["houjin_id"] is None or r["houjin_id"] == houjin_id]


# 製品構成の画面で開く先：表 → (製品BOP の ID を引く SQL, 工程グループの ID を引く SQL)（$1 は行の ID）
_HIRAKU = {
    "M_SEIHIN_BOP": ("SELECT seihin_bop_id AS id FROM M_SEIHIN_BOP WHERE seihin_bop_id = $1 AND sakujo_flg = 0", None),
    "M_BOP_SHIYOU_KASHO": ("SELECT seihin_bop_id AS id FROM M_BOP_SHIYOU_KASHO WHERE bop_shiyou_kasho_id = $1 AND sakujo_flg = 0",
                           None),
    "M_BOP_SENI": ("SELECT seihin_bop_id AS id FROM M_BOP_SENI WHERE bop_seni_id = $1 AND sakujo_flg = 0", None),
    "M_BOP_HINMOKU_WARIATE": ("""SELECT u.seihin_bop_id AS id FROM M_BOP_HINMOKU_WARIATE w
                                  JOIN M_BOP_SHIYOU_KASHO u ON u.bop_shiyou_kasho_id = w.bop_shiyou_kasho_id
                                 WHERE w.bop_hinmoku_wariate_id = $1 AND w.sakujo_flg = 0 AND u.sakujo_flg = 0""", None),
    "M_BOP_STEP_KYOTEN": ("""SELECT u.seihin_bop_id AS id FROM M_BOP_STEP_KYOTEN k
                              JOIN M_BOP_SHIYOU_KASHO u ON u.bop_shiyou_kasho_id = k.bop_shiyou_kasho_id
                             WHERE k.bop_step_kyoten_id = $1 AND k.sakujo_flg = 0 AND u.sakujo_flg = 0""", None),
    "M_KOUTEI_GROUP": (None, "SELECT koutei_group_id AS id FROM M_KOUTEI_GROUP WHERE koutei_group_id = $1 AND sakujo_flg = 0"),
    "M_KOUTEI_GROUP_STEP": (None, """SELECT koutei_group_id AS id FROM M_KOUTEI_GROUP_STEP
                                     WHERE koutei_group_step_id = $1 AND sakujo_flg = 0"""),
    "M_KOUTEI_GROUP_SENI": (None, """SELECT koutei_group_id AS id FROM M_KOUTEI_GROUP_SENI
                                     WHERE koutei_group_seni_id = $1 AND sakujo_flg = 0"""),
}


async def hiraku_saki(db: Database, table: str, row_id: int) -> dict:
    """マスタ保守の行から製品構成の画面（/kousei）を開くときの開く先。製品BOP 関連の表なら製品BOP、工程グループ関連の表
    なら工程グループ。

    引数: table＝マスタ保守の表（M_SEIHIN_BOP・M_BOP_SHIYOU_KASHO・M_BOP_SENI・M_BOP_HINMOKU_WARIATE・M_BOP_STEP_KYOTEN・
          M_KOUTEI_GROUP・M_KOUTEI_GROUP_STEP・M_KOUTEI_GROUP_SENI）、row_id＝その行の ID
    戻り値: {'bop': 製品BOP の ID か None, 'group': 工程グループの ID か None}（対象外の表・見つからない行はどちらも None）。
            見つかった行が製品BOP・工程グループの中の行なら 'sel': 製品構成の木で選ぶ行（'w.<品目割当>'・'s.<使用箇所>.<ステップ>'・
            'u.<使用箇所>'・'seni.<進み方>'・'gs.<ステップ>'・'ge.<遷移>'。画面の URL の sel）も付く
    """
    sql = _HIRAKU.get(table)
    out = {"bop": None, "group": None}
    if not sql:
        return out
    for k, q in zip(("bop", "group"), sql):
        if q:
            r = await one(db, q, [row_id])
            out[k] = r["id"] if r else None
    if out["bop"] is None and out["group"] is None:
        return out
    sel = None
    if table == "M_BOP_HINMOKU_WARIATE":
        sel = f"w.{int(row_id)}"
    elif table == "M_BOP_STEP_KYOTEN":
        r = await one(db, "SELECT bop_shiyou_kasho_id AS u, koutei_group_step_id AS s FROM M_BOP_STEP_KYOTEN "
                          "WHERE bop_step_kyoten_id = $1", [int(row_id)])
        sel = f"s.{r['u']}.{r['s']}" if r else None
    elif table == "M_BOP_SHIYOU_KASHO":
        sel = f"u.{int(row_id)}"
    elif table == "M_BOP_SENI":
        sel = f"seni.{int(row_id)}"
    elif table == "M_KOUTEI_GROUP_STEP":
        sel = f"gs.{int(row_id)}"
    elif table == "M_KOUTEI_GROUP_SENI":
        sel = f"ge.{int(row_id)}"
    return out | ({"sel": sel} if sel else {})


def hiraku_taishou(table: str) -> bool:
    """マスタ保守のその表の行から、製品構成の画面を開けるか（hiraku_saki の対象の表か）。"""
    return table in _HIRAKU


# ---------------------------------------------------------------------------
# 登録の補助
# ---------------------------------------------------------------------------
async def shiyou_kasho_tsuika(db: Database, user: str, values: dict) -> dict:
    """製品BOP（作成中の版）に工程グループを足す。前の使用箇所（使用順がすぐ前）があり、そこからの「通常」の進み方が
    まだ無ければ、前 → 足した使用箇所 の進み方（通常）も足す（足し忘れると、前の工程グループを終えたロットの行き先が無い）。

    引数: values＝M_BOP_SHIYOU_KASHO の列（seihin_bop_id・shiyou_jun・koutei_group_id・kitei_jisshi_kyoten_id・hyoujun_lt）
    戻り値: {'id': 足した使用箇所の ID, 'seni': 足した進み方の ID（足さなければ None）}
    例外: hoshu.hoshu_hozon と同じ（HOSHU_HAN_KOTEI・HOSHU_HISSU・HOSHU_JUUFUKU ほか）
    """
    async with db.transaction():
        r = await hoshu.hoshu_hozon(db, user, "M_BOP_SHIYOU_KASHO", values)
        bid, jun = r["seihin_bop_id"], r["shiyou_jun"]
        mae = await one(db, """SELECT bop_shiyou_kasho_id FROM M_BOP_SHIYOU_KASHO WHERE seihin_bop_id = $1 AND shiyou_jun < $2
                                AND sakujo_flg = 0 ORDER BY shiyou_jun DESC LIMIT 1""", [bid, jun])
        seni = None
        if mae:
            ari = await one(db, """SELECT 1 AS x FROM M_BOP_SENI WHERE seni_moto_bop_shiyou_kasho_id = $1
                                    AND seni_shubetsu_kbn = 'NORMAL' AND sakujo_flg = 0""", [mae["bop_shiyou_kasho_id"]])
            if not ari:
                seni = await insert(db, "M_BOP_SENI", {"seihin_bop_id": bid,
                                                       "seni_moto_bop_shiyou_kasho_id": mae["bop_shiyou_kasho_id"],
                                                       "seni_saki_bop_shiyou_kasho_id": r["id"],
                                                       "seni_shubetsu_kbn": "NORMAL"}, user, S_TSUIKA)
    return {"id": r["id"], "seni": seni}


async def step_tsuika(db: Database, user: str, values: dict) -> dict:
    """工程グループ（作成中の版）にステップを足す。前のステップ（ステップ番号がすぐ前）があり、そこからの「通常」の
    グループ内遷移がまだ無ければ、前 → 足したステップ の遷移（通常）も足す（無いと前の工程を終えたロットが次へ進めない）。

    引数: values＝M_KOUTEI_GROUP_STEP の列（koutei_group_id・step_no・koutei_id・step_shubetsu_kbn・shikyuu_keitai_kbn）
    戻り値: {'id': 足したステップの ID, 'seni': 足した遷移の ID（足さなければ None）}
    例外: hoshu.hoshu_hozon と同じ
    """
    async with db.transaction():
        r = await hoshu.hoshu_hozon(db, user, "M_KOUTEI_GROUP_STEP", values)
        gid, no = r["koutei_group_id"], r["step_no"]
        mae = await one(db, """SELECT koutei_group_step_id FROM M_KOUTEI_GROUP_STEP WHERE koutei_group_id = $1 AND step_no < $2
                                AND sakujo_flg = 0 ORDER BY step_no DESC LIMIT 1""", [gid, no])
        seni = None
        if mae:
            ari = await one(db, """SELECT 1 AS x FROM M_KOUTEI_GROUP_SENI WHERE seni_moto_koutei_group_step_id = $1
                                    AND seni_shubetsu_kbn = 'NORMAL' AND sakujo_flg = 0""", [mae["koutei_group_step_id"]])
            if not ari:
                seni = await insert(db, "M_KOUTEI_GROUP_SENI", {"koutei_group_id": gid,
                                                               "seni_moto_koutei_group_step_id": mae["koutei_group_step_id"],
                                                               "seni_saki_koutei_group_step_id": r["id"],
                                                               "seni_shubetsu_kbn": "NORMAL"}, user, S_TSUIKA)
    return {"id": r["id"], "seni": seni}


async def sakujo(db: Database, user: str, table: str, row_id: int) -> dict:
    """1行を、その中身（子の行）ごと論理削除する。子：使用箇所＝品目割当・実施拠点の上書き・その使用箇所の進み方、
    製品BOP＝使用箇所とその子・進み方、工程グループのステップ＝そのステップのグループ内遷移、工程グループ＝ステップ・遷移、
    作業標準＝手順。子を持たない表は hoshu.hoshu_sakujo と同じ。

    版の決まり（承認済・廃止の版は直せない。作業標準も同じ）と、子以外からの参照（ロット・実績など）は hoshu と同じに断る。
    戻り値: {'id', 'ko': 消した子の行数}
    例外: HOSHU_HAN_KOTEI、HOSHU_SANSHOU_ARI、MASTER_NASHI
    """
    meta = hoshu.hoshu_meta(table)
    n = 0
    async with db.transaction():
        row = await one(db, f"SELECT * FROM {table} WHERE {meta['pk']} = $1 AND sakujo_flg = 0", [int(row_id)])
        if not row:
            raise GyoumuError("MASTER_NASHI", taishou=meta["jp"], cd=row_id)
        await hoshu._han_kenshou(db, table, {}, row)   # 子を消す前に、版が直せる状態かを確かめる
        n = await _ko_sakujo(db, user, table, int(row_id))
        await hoshu.hoshu_sakujo(db, user, table, int(row_id))
    return {"id": int(row_id), "ko": n}


async def _ko_sakujo(db: Database, user: str, table: str, row_id: int) -> int:
    n = 0
    for child, fks in _KO.get(table, []):
        cond = " OR ".join(f"{fk} = $1" for fk in fks)
        pk = pk_column(child)
        for r in await db.query(f"SELECT {pk} AS id FROM {child} WHERE ({cond}) AND sakujo_flg = 0", [row_id]):
            n += await _ko_sakujo(db, user, child, r["id"])
            await update(db, child, r["id"], {"sakujo_flg": 1}, user, S_SAKUJO)
            n += 1
    return n


# ---------------------------------------------------------------------------
# 確認（付け替え・承認の前に見せる見通し）
# ---------------------------------------------------------------------------
async def tsukekae_mitooshi(db: Database, bop_shiyou_kasho_id: int, koutei_group_id: int) -> dict:
    """製品BOP の中の工程グループ（使用箇所）を別の工程グループ（別の版など）に変える前の見通し。保存（hoshu.hoshu_hozon）で
    同じ工程の新しいステップへ移る行の数と、移す先の無い工程（あれば保存は BOP_TSUKEKAE_FUKA で止まる）。DESIGN_NOTES 239。
    戻り値: {'wariate','kyoten','seni': 移る行の数, 'utsusenai': [{'step_no','koutei_mei','kensuu'}]}"""
    k = await hoshu.tsukekae_keikaku(db, bop_shiyou_kasho_id, koutei_group_id)
    return {"wariate": k["wariate"], "kyoten": k["kyoten"], "seni": k["seni"], "utsusenai": k["utsusenai"]}


_KORITSU_MEI = {"M_BOP_HINMOKU_WARIATE": "品目の割当", "M_BOP_STEP_KYOTEN": "実施拠点の上書き", "M_BOP_SENI": "進み方の入る工程"}


async def koritsu_meisai(db: Database, bop_shiyou_kasho_id: int) -> list[dict]:
    """使用箇所の、今の工程グループの版に無い工程を指したまま移せない行（孤立のうち、保存し直しても移らないもの。
    hoshu.tsukekae_keikaku の utsusenai_gyou）。外す前の確認に出す（DESIGN_NOTES 249）。

    戻り値: [{'table','id','shurui'（品目の割当／実施拠点の上書き／進み方の入る工程）,'step_no','koutei_mei'（指している前の工程）,
              'naiyou'（品目・拠点・進み方の元）,'riyuu'}]（表・工程の順）
    """
    u = await one(db, "SELECT koutei_group_id FROM M_BOP_SHIYOU_KASHO WHERE bop_shiyou_kasho_id = $1 AND sakujo_flg = 0",
                  [int(bop_shiyou_kasho_id)])
    if not u:
        raise GyoumuError("MASTER_NASHI", taishou="グループ使用", cd=bop_shiyou_kasho_id)
    k = await hoshu.tsukekae_keikaku(db, bop_shiyou_kasho_id, u["koutei_group_id"])
    rows = k["utsusenai_gyou"]
    if not rows:
        return []
    ids = lambda t: int_array({r[1] for r in rows if r[0] == t})  # noqa: E731
    st = {r["id"]: r for r in await db.query(
        """SELECT s.koutei_group_step_id AS id, s.step_no, p.koutei_mei FROM M_KOUTEI_GROUP_STEP s
             JOIN M_KOUTEI p ON p.koutei_id = s.koutei_id WHERE s.koutei_group_step_id = ANY($1::bigint[])""",
        [int_array({r[3] for r in rows})])}
    naiyou: dict = {}
    for r in await db.query("""SELECT w.bop_hinmoku_wariate_id AS id, w.tounyuu_sanshutsu_kbn AS kbn, i.itm_cd, i.sub1, i.hinmoku_mei
                                 FROM M_BOP_HINMOKU_WARIATE w JOIN M_HINMOKU i ON i.hinmoku_id = w.hinmoku_id
                                WHERE w.bop_hinmoku_wariate_id = ANY($1::bigint[])""", [ids("M_BOP_HINMOKU_WARIATE")]):
        naiyou[("M_BOP_HINMOKU_WARIATE", r["id"])] = (f"{'投入' if r['kbn'] == 'IN' else '産出'} {r['itm_cd']}"
                                                      f"{(' ' + r['sub1']) if r['sub1'] else ''} {r['hinmoku_mei'] or ''}").strip()
    for r in await db.query("""SELECT o.bop_step_kyoten_id AS id, k.kyoten_cd, k.kyoten_mei FROM M_BOP_STEP_KYOTEN o
                                 JOIN M_KYOTEN k ON k.kyoten_id = o.jisshi_kyoten_id
                                WHERE o.bop_step_kyoten_id = ANY($1::bigint[])""", [ids("M_BOP_STEP_KYOTEN")]):
        naiyou[("M_BOP_STEP_KYOTEN", r["id"])] = f"拠点 {r['kyoten_cd']} {r['kyoten_mei']}"
    for r in await db.query("""SELECT r.bop_seni_id AS id, a.shiyou_jun, g.koutei_group_mei, r.seni_shubetsu_kbn FROM M_BOP_SENI r
                                 JOIN M_BOP_SHIYOU_KASHO a ON a.bop_shiyou_kasho_id = r.seni_moto_bop_shiyou_kasho_id
                                 JOIN M_KOUTEI_GROUP g ON g.koutei_group_id = a.koutei_group_id
                                WHERE r.bop_seni_id = ANY($1::bigint[])""", [ids("M_BOP_SENI")]):
        naiyou[("M_BOP_SENI", r["id"])] = (f"{r['shiyou_jun']} {r['koutei_group_mei']} から"
                                           f"（{code_label('M_BOP_SENI.SENI_SHUBETSU_KBN', r['seni_shubetsu_kbn'])}）")
    jun = list(_KORITSU_MEI)
    out = [{"table": t, "id": rid, "shurui": _KORITSU_MEI[t], "step_no": st.get(sid, {}).get("step_no"),
            "koutei_mei": st.get(sid, {}).get("koutei_mei"), "naiyou": naiyou.get((t, rid), ""), "riyuu": riyuu}
           for t, rid, _col, sid, riyuu in rows]
    out.sort(key=lambda x: (jun.index(x["table"]), x["step_no"] or 0, x["id"]))
    return out


async def koritsu_hazusu(db: Database, user: str, bop_shiyou_kasho_id: int) -> dict:
    """使用箇所の、今の版に無い工程を指したまま移せない行（koritsu_meisai）を外す（DESIGN_NOTES 249）。
    品目の割当・実施拠点の上書きは論理削除する。進み方は行を残し、入る工程だけを空にする（工程グループの最初の工程に入る）。
    保存し直せば移る行は外さない。作成中の版だけ。

    戻り値: {'wariate','kyoten','seni': 外した行の数}
    例外: MASTER_NASHI、HOSHU_HAN_KOTEI（承認済・廃止の版）
    """
    out = {"wariate": 0, "kyoten": 0, "seni": 0}
    async with db.transaction():
        row = await one(db, "SELECT * FROM M_BOP_SHIYOU_KASHO WHERE bop_shiyou_kasho_id = $1 AND sakujo_flg = 0",
                        [int(bop_shiyou_kasho_id)])
        if not row:
            raise GyoumuError("MASTER_NASHI", taishou="グループ使用", cd=bop_shiyou_kasho_id)
        await hoshu._han_kenshou(db, "M_BOP_SHIYOU_KASHO", {}, row)       # 作成中の版だけ直せる
        k = await hoshu.tsukekae_keikaku(db, bop_shiyou_kasho_id, row["koutei_group_id"])
        for t, rid, col, _sid, _riyuu in k["utsusenai_gyou"]:
            if t == "M_BOP_SENI":
                await update(db, t, rid, {col: None}, user, S_KORITSU)
                out["seni"] += 1
            else:
                await update(db, t, rid, {"sakujo_flg": 1}, user, S_KORITSU)
                out["wariate" if t == "M_BOP_HINMOKU_WARIATE" else "kyoten"] += 1
    return out


def kyoutsuu_seihin(bops: list[dict], *, koutei_id: int | None = None, hinmoku_id: int | None = None) -> list[dict]:
    """版を持たない付帯情報（工程の装置型式・作業標準、品目の単位換算）が効く製品BOP（廃止の版を除く）。
    bops＝kousei_ichiran の戻り値。koutei_id＝その工程を使う製品BOP、hinmoku_id＝その品目を投入・産出する製品BOP。
    戻り値: bops の要素のリスト（DESIGN_NOTES 89・241）"""
    out = []
    for b in bops:
        if b["joutai_kbn"] == "OBSOLETE":
            continue
        steps = [s for u in b["shiyou_kasho"] for s in u["steps"]]
        if koutei_id is not None and any(s["koutei_id"] == koutei_id for s in steps):
            out.append(b)
        elif hinmoku_id is not None and (b["hinmoku_id"] == hinmoku_id or any(
                w["hinmoku_id"] == hinmoku_id for s in steps for w in s["tounyuu"] + s["sanshutsu"])):
            out.append(b)
    return out


def _bop_mei(b: dict) -> str:
    return f"{b['itm_cd']}{(' ' + b['sub1']) if b.get('sub1') else ''} {b.get('hinmoku_mei') or ''}".strip()


def _q(v) -> str:
    """差の文の数値（末尾の 0 を落とす。無ければ「—」）。"""
    if v is None or v == "":
        return "—"
    try:
        d = D(v)
    except Exception:  # noqa: BLE001
        return str(v)
    t = f"{d:f}"
    return t.rstrip("0").rstrip(".") if "." in t else t


def _nth(rows: list[dict], key, order) -> dict:
    """行を (キー, 何番目か) で引けるようにする（同じ工程グループ・工程を2回使うときも区別する）。"""
    n: dict = {}
    out: dict = {}
    for r in sorted(rows, key=order):
        k = key(r)
        n[k] = n.get(k, 0) + 1
        out[(k, n[k])] = r
    return out


def _henkou(sa: list, what: str, name: str, a, b, fmt=_q) -> None:
    if a != b:
        sa.append(f"{what}を変更：{name} {fmt(a)}→{fmt(b)}")


def _bop_sa(mae: dict, cur: dict) -> list[str]:
    """製品BOP の前の承認済の版との差（DESIGN_NOTES 252）。工程グループの使い方（使用箇所）は（工程グループのコード, 何回目か）で
    対応づけ、順番・工程グループの版・既定の実施拠点・標準LT を比べる。その中の工程は（工程コード, 何回目か）で対応づけ、
    拠点の上書きと品目の割当（投入・産出と品目で対応づけ、数量・比率・歩留・扱い〔投入／部材〕）を比べる。進み方は元・先・
    入る工程・種別の組で比べる。"""
    U0 = _nth(mae["shiyou_kasho"], lambda u: u["koutei_group_cd"], lambda u: (u["shiyou_jun"], u["bop_shiyou_kasho_id"]))
    U1 = _nth(cur["shiyou_kasho"], lambda u: u["koutei_group_cd"], lambda u: (u["shiyou_jun"], u["bop_shiyou_kasho_id"]))

    def gm(k):
        return k[0] if k[1] == 1 else f"{k[0]}（{k[1]}回目）"

    sa: list[str] = []
    for k, u in U1.items():
        if k not in U0:
            sa.append(f"足す：工程グループ {gm(k)} 版{u['koutei_group_han']}（順番 {u['shiyou_jun']}）")
    for k, u in U0.items():
        if k not in U1:
            sa.append(f"外す：工程グループ {gm(k)}（順番 {u['shiyou_jun']}）")
    for k in [k for k in U1 if k in U0]:
        a, b = U0[k], U1[k]
        g = gm(k)
        _henkou(sa, "順番", g, a["shiyou_jun"], b["shiyou_jun"])
        _henkou(sa, "工程グループの版", g, a["koutei_group_han"], b["koutei_group_han"], lambda x: f"版{x}")
        _henkou(sa, "既定の実施拠点", g, a["kitei_jisshi_kyoten_cd"], b["kitei_jisshi_kyoten_cd"])
        _henkou(sa, "標準LT", g, a["hyoujun_lt"], b["hyoujun_lt"], lambda x: _q(x) + ("日" if x is not None else ""))
        S0 = _nth(a["steps"], lambda s: s["koutei_cd"], lambda s: (s["step_no"], s["koutei_group_step_id"]))
        S1 = _nth(b["steps"], lambda s: s["koutei_cd"], lambda s: (s["step_no"], s["koutei_group_step_id"]))
        for sk, st in S1.items():
            if sk not in S0:
                sa.append(f"足す：工程 {st['step_no']} {st['koutei_mei']}（{g}）")
        for sk, st in S0.items():
            if sk not in S1:
                sa.append(f"外す：工程 {st['step_no']} {st['koutei_mei']}（{g}）")
        for sk in [x for x in S1 if x in S0]:
            s0, s1 = S0[sk], S1[sk]
            basho = f"{s1['step_no']} {s1['koutei_mei']}"
            _henkou(sa, "工程の順番", f"{s1['koutei_mei']}（{g}）", s0["step_no"], s1["step_no"])
            k0 = s0["jisshi_kyoten_cd"] if s0["uwagaki"] else None
            k1 = s1["jisshi_kyoten_cd"] if s1["uwagaki"] else None
            if k0 != k1:
                sa.append(f"拠点の上書きを足す：{basho}（{g}）{k1}" if k0 is None else
                          f"拠点の上書きを外す：{basho}（{g}）{k0}" if k1 is None else
                          f"拠点の上書きを変更：{basho}（{g}）{k0}→{k1}")

            def wk(w):
                return (w["tounyuu_sanshutsu_kbn"], w["itm_cd"], w["sub1"] or "")

            W0 = {wk(w): w for w in s0["tounyuu"] + s0["sanshutsu"]}
            W1 = {wk(w): w for w in s1["tounyuu"] + s1["sanshutsu"]}

            def shu(w):
                return ("投入" if w["shuzai"] else "部材") if w["tounyuu_sanshutsu_kbn"] == "IN" else "産出"

            def hin(w):
                return f"{w['itm_cd']}{(' ' + w['sub1']) if w['sub1'] else ''}"

            for wkey, w in W1.items():
                if wkey not in W0:
                    sa.append(f"足す：{shu(w)} {hin(w)}（{basho}）")
            for wkey, w in W0.items():
                if wkey not in W1:
                    sa.append(f"外す：{shu(w)} {hin(w)}（{basho}）")
            for wkey in [x for x in W1 if x in W0]:
                w0, w1 = W0[wkey], W1[wkey]
                nm = f"{hin(w1)}（{basho}）"
                if wkey[0] == "IN":
                    _henkou(sa, "数量", nm, w0["kousei_suuryou"], w1["kousei_suuryou"])
                    _henkou(sa, "扱い", nm, shu(w0), shu(w1), str)
                else:
                    _henkou(sa, "比率", nm, w0["sanshutsu_hiritsu"], w1["sanshutsu_hiritsu"])
                    _henkou(sa, "歩留", nm, w0["hyoujun_budomari"], w1["hyoujun_budomari"])

    def seni(b, U):
        ukey = {u["bop_shiyou_kasho_id"]: k for k, u in U.items()}
        skey = {}
        for u in b["shiyou_kasho"]:
            for sk, st in _nth(u["steps"], lambda s: s["koutei_cd"], lambda s: (s["step_no"], s["koutei_group_step_id"])).items():
                skey[st["koutei_group_step_id"]] = sk
        out = {}
        for r in b["seni"]:
            k = (ukey.get(r["moto_id"]), ukey.get(r["saki_id"]), skey.get(r["saki_step_id"]), r["seni_shubetsu_kbn"])
            out[k] = (f"{gm(k[0]) if k[0] else '?'} → {gm(k[1]) if k[1] else '?'}"
                      + (f"（{r['saki_step_no']} {r['saki_koutei_mei']} へ）" if r["saki_step_id"] else "")
                      + f"（{code_label('M_BOP_SENI.SENI_SHUBETSU_KBN', r['seni_shubetsu_kbn'])}）")
        return out

    E0, E1 = seni(mae, U0), seni(cur, U1)
    sa += [f"足す：進み方 {v}" for k, v in E1.items() if k not in E0]
    sa += [f"外す：進み方 {v}" for k, v in E0.items() if k not in E1]
    return sa


def _group_sa(mae: dict, cur: dict) -> list[str]:
    """工程グループの前の承認済の版との差（DESIGN_NOTES 252）。名前、工程（工程コードと何回目かで対応づけ、順番・種別・
    支給形態）、工程の間の進み方（元・先・種別の組）を比べる。"""
    sa: list[str] = []
    _henkou(sa, "名前", "", mae["koutei_group_mei"] or "", cur["koutei_group_mei"] or "", str)
    if sa:
        sa[0] = sa[0].replace("名前を変更： ", "名前を変更：")
    S0 = _nth(mae["steps"], lambda s: s["koutei_cd"], lambda s: (s["step_no"], s["koutei_group_step_id"]))
    S1 = _nth(cur["steps"], lambda s: s["koutei_cd"], lambda s: (s["step_no"], s["koutei_group_step_id"]))
    sa += [f"足す：{st['step_no']} {st['koutei_mei']}" for k, st in S1.items() if k not in S0]
    sa += [f"外す：{st['step_no']} {st['koutei_mei']}" for k, st in S0.items() if k not in S1]
    for k in [x for x in S1 if x in S0]:
        a, b = S0[k], S1[k]
        _henkou(sa, "順番", b["koutei_mei"], a["step_no"], b["step_no"])
        _henkou(sa, "種別", f"{b['step_no']} {b['koutei_mei']}", a["step_shubetsu_kbn"], b["step_shubetsu_kbn"],
                lambda x: code_label("STEP_SHUBETSU_KBN", x) or "—")
        _henkou(sa, "支給形態", f"{b['step_no']} {b['koutei_mei']}", a["shikyuu_keitai_kbn"], b["shikyuu_keitai_kbn"],
                lambda x: code_label("SHIKYUU_KEITAI_KBN", x) if x else "—")

    def seni(g, S):
        rk = {st["koutei_group_step_id"]: k for k, st in S.items()}
        nm = {st["koutei_group_step_id"]: f"{st['step_no']} {st['koutei_mei']}" for st in g["steps"]}
        return {(rk.get(e["moto_step_id"]), rk.get(e["saki_step_id"]), e["seni_shubetsu_kbn"]):
                f"{nm.get(e['moto_step_id'], '?')} → {nm.get(e['saki_step_id'], '?')}"
                f"（{code_label('M_KOUTEI_GROUP_SENI.SENI_SHUBETSU_KBN', e['seni_shubetsu_kbn'])}）" for e in g["seni"]}

    E0, E1 = seni(mae, S0), seni(cur, S1)
    sa += [f"足す：進み方 {v}" for k, v in E1.items() if k not in E0]
    sa += [f"外す：進み方 {v}" for k, v in E0.items() if k not in E1]
    return sa


_FUTAI_SA = {   # 作業標準・検査規格：見出しの列（列, 名前）と子（表, 親の列, 番号の列, [(列, 名前)], 子の名前）
    "M_SAGYOU_HYOUJUN": ([("hyoujun_jikan_fun", "標準作業時間"), ("chuui_jikou", "注意事項"), ("bunsho_sanshou", "作業標準書")],
                         ("M_SAGYOU_HYOUJUN_TEJUN", "sagyou_hyoujun_id", "tejun_no",
                          [("tejun_naiyou", "内容"), ("kanri_point", "管理のポイント")], "手順")),
    "M_KENSA_KIKAKU": ([("nukitori_houshiki_kbn", "抜取方式")],
                       ("M_KENSA_KIKAKU_KOUMOKU", "kensa_kikaku_id", "koumoku_no",
                        [("kensa_koumoku_mei", "項目名"), ("kagen", "下限"), ("jougen", "上限"),
                         ("hantei_houshiki_kbn", "判定方式")], "検査項目")),
}


async def _futai_sa(db: Database, table: str, mae_id: int, cur_id: int) -> list[str]:
    """作業標準・検査規格の前の承認済の版との差（見出しの列と、手順・検査項目を番号で対応づけて各列。DESIGN_NOTES 252）。"""
    head, (ko, fk, no, cols, ko_mei) = _FUTAI_SA[table]
    pk = pk_column(table)
    rows = {r[pk]: r for r in await db.query(f"SELECT * FROM {table} WHERE {pk} = ANY($1::bigint[])", [int_array({mae_id, cur_id})])}

    def tx(v):
        if isinstance(v, (Decimal, int, float)):
            return _q(v)
        return "—" if v in (None, "") else (str(v)[:20] + ("…" if len(str(v)) > 20 else ""))

    def ab(a, b) -> str:
        """「前→今」。長い文字の列で先頭 20 文字が同じとき（後ろだけ変えた）は、違い始める少し前から出す（A→A に見せない。
        DESIGN_NOTES 273）。"""
        if isinstance(a, str) and isinstance(b, str) and tx(a) == tx(b):
            p = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
            st = max(0, p - 8)

            def cut(v):
                return "…" + v[st:st + 20] + ("…" if len(v) > st + 20 else "")
            return f"{cut(a)}→{cut(b)}"
        return f"{tx(a)}→{tx(b)}"

    def nz(v):
        return None if v in (None, "") else (D(v) if isinstance(v, (Decimal, int, float)) else v)

    sa: list[str] = []
    for c, m in head:
        a, b = rows[mae_id].get(c), rows[cur_id].get(c)
        if nz(a) != nz(b):
            sa.append(f"{m}を変更：{ab(a, b)}")
    kids = await db.query(f"SELECT * FROM {ko} WHERE {fk} = ANY($1::bigint[]) AND sakujo_flg = 0 ORDER BY {no}",
                          [int_array({mae_id, cur_id})])
    K0 = {r[no]: r for r in kids if r[fk] == mae_id}
    K1 = {r[no]: r for r in kids if r[fk] == cur_id}
    sa += [f"足す：{ko_mei} {n}" for n in K1 if n not in K0]
    sa += [f"外す：{ko_mei} {n}" for n in K0 if n not in K1]
    for n in [x for x in K1 if x in K0]:
        for c, m in cols:
            a, b = K0[n].get(c), K1[n].get(c)
            if nz(a) != nz(b):
                sa.append(f"{m}を変更：{ko_mei} {n} {ab(a, b)}")
    return sa


async def _hoka_sakusei(db: Database, table: str, row_id: int) -> list[int]:
    """同じ対象のほかの作成中の版の版番号（作成中の版は1つの決まりの前に作られたもの。DESIGN_NOTES 251）。"""
    pk = pk_column(table)
    if table == "M_SEIHIN_BOP":
        key = "x.hinmoku_id = y.hinmoku_id"
    elif table == "M_KOUTEI_GROUP":
        key = "x.houjin_id = y.houjin_id AND x.koutei_group_cd = y.koutei_group_cd"
    else:
        key = "x.hinmoku_id = y.hinmoku_id AND x.koutei_id = y.koutei_id"
    return [r["han"] for r in await db.query(
        f"""SELECT x.han FROM {table} x JOIN {table} y ON {key}
             WHERE y.{pk} = $1 AND x.{pk} <> $1 AND x.joutai_kbn = 'DRAFT' AND x.sakujo_flg = 0 ORDER BY x.han""",
        [int(row_id)])]


async def _group_tsukekae(db: Database, mae: dict, cur_id: int) -> list[dict]:
    """工程グループの新しい版を承認する前の、前の版を使う製品ごとの付け替えの見通し（hoshu.tsukekae_keikaku。DESIGN_NOTES 253）。"""
    ids = [p["seihin_bop_id"] for p in mae["shiyou_seihin"] if p["joutai_kbn"] != "OBSOLETE"]
    if not ids:
        return []
    us = await db.query("""SELECT u.bop_shiyou_kasho_id, u.shiyou_jun, b.seihin_bop_id, b.han, b.joutai_kbn, i.itm_cd, i.sub1,
                                  i.hinmoku_mei
                             FROM M_BOP_SHIYOU_KASHO u JOIN M_SEIHIN_BOP b ON b.seihin_bop_id = u.seihin_bop_id
                             JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                            WHERE u.seihin_bop_id = ANY($1::bigint[]) AND u.koutei_group_id = $2 AND u.sakujo_flg = 0
                            ORDER BY i.itm_cd, i.sub1, b.han, u.shiyou_jun""", [int_array(ids), mae["koutei_group_id"]])
    out = []
    for u in us:
        k = await hoshu.tsukekae_keikaku(db, u["bop_shiyou_kasho_id"], cur_id)
        out.append({**u, "utsuseru": len(k["utsusu"]), "utsusenai": k["utsusenai"],
                    "utsusenai_kensuu": len(k["utsusenai_gyou"]), "shurui": hoshu.utsusenai_shurui(k["utsusenai_gyou"])})
    return out


ONAJI = "前の版と同じ内容です"


async def shounin_mitooshi(db: Database, table: str, row_id: int) -> dict:
    """版を承認する前の確認（製品BOP・工程グループ・作業標準・検査規格）。承認（hoshu.han_shounin）の前に、何が承認され、
    どの版が廃止になり、前の承認済の版と何が違い、何に効くかを見せる（DESIGN_NOTES 242・252）。

    戻り値: {'taishou': '製品BOP FG-111X 製品111X 版2' など（対象と版）, 'han',
             'mae': {'id','han'}（廃止になる承認済の版。無ければ None）,
             'sa': [前の承認済の版との差の1件ずつの文（「外す：工程 20 バリ取り（G-111A）」「順番を変更：G-SM 30→45」
                    「数量を変更：PL-MAT-14（30 メッキ） 0.005→0.006」など。比べる項目は DESIGN_NOTES 252）]
                   （前の版が無ければ []。どれも一致すれば ['前の版と同じ内容です']）,
             'onaji': 前の版とすべて一致するか（前の版が無ければ False）,
             'hoka_sakusei': [同じ対象のほかの作成中の版の版番号]（作成中の版は1つの決まりの前に作られたもの。DESIGN_NOTES 251）,
             'kyuuhan_shiji': [前の版で登録した未完了の製造指示の番号]（製品BOP。旧版のまま作り切る。DESIGN_NOTES 219）,
             'eikyou_bop': [{'seihin_bop_id','itm_cd','sub1','hinmoku_mei','han','joutai_kbn'}]（工程グループ：前の承認済の版を
                 使う、廃止でない製品BOP。承認後は廃止の版を使うことになり、新しい版で付け替えが要る）,
             'tsukekae': [{'seihin_bop_id','itm_cd','sub1','hinmoku_mei','han','joutai_kbn','bop_shiyou_kasho_id','shiyou_jun',
                           'utsuseru': そのまま移せる行の数, 'utsusenai': [{'step_no','koutei_mei','riyuu','kensuu'}],
                           'utsusenai_kensuu', 'shurui': 移せない行の種類の文}]（工程グループ：eikyou_bop の使用箇所ごとに、
                 この版へ付け替えたときの見通し。DESIGN_NOTES 253）,
             'kakunin': [見直す点の文]（製品BOP）}
    例外: HOSHU_TAISHOU_GAI、MASTER_NASHI
    """
    if table not in hoshu.SHOUNIN_TABLES:
        raise GyoumuError("HOSHU_TAISHOU_GAI", table=table)
    out: dict = {"mae": None, "sa": [], "onaji": False, "hoka_sakusei": [], "kyuuhan_shiji": [], "eikyou_bop": [],
                 "tsukekae": [], "kakunin": []}

    def sa_set(sa: list[str]):
        out["onaji"] = not sa
        out["sa"] = sa or [ONAJI]

    if table == "M_SEIHIN_BOP":
        bs = await _bop_kumitate(db, "AND b.hinmoku_id = (SELECT hinmoku_id FROM M_SEIHIN_BOP WHERE seihin_bop_id = $1)",
                                 [int(row_id)])
        cur = next((b for b in bs if b["seihin_bop_id"] == int(row_id)), None)
        if cur is None:
            raise GyoumuError("MASTER_NASHI", taishou="製品BOP", cd=row_id)
        mae = next((b for b in bs if b["joutai_kbn"] == "APPROVED" and b["seihin_bop_id"] != cur["seihin_bop_id"]), None)
        out |= {"taishou": f"製品BOP {_bop_mei(cur)} 版{cur['han']}", "han": cur["han"], "kakunin": cur["kakunin"],
                "hoka_sakusei": [b["han"] for b in bs if b["joutai_kbn"] == "DRAFT" and b["seihin_bop_id"] != cur["seihin_bop_id"]]}
        if mae:
            out["mae"] = {"id": mae["seihin_bop_id"], "han": mae["han"]}
            sa_set(_bop_sa(mae, cur))
            out["kyuuhan_shiji"] = [x["seizou_shiji_no"] for x in await db.query(
                """SELECT seizou_shiji_no FROM T_SEIZOU_SHIJI WHERE seihin_bop_id = $1 AND joutai_kbn = 'OPEN'
                     AND sakujo_flg = 0 ORDER BY seizou_shiji_no""", [mae["seihin_bop_id"]])]
        return out
    if table == "M_KOUTEI_GROUP":
        g = await one(db, "SELECT houjin_id, koutei_group_cd FROM M_KOUTEI_GROUP WHERE koutei_group_id = $1 AND sakujo_flg = 0",
                      [int(row_id)])
        gs = [x for x in await koutei_group_ichiran(db) if x["houjin_id"] == g["houjin_id"]
              and x["koutei_group_cd"] == g["koutei_group_cd"]] if g else []
        cur = next((x for x in gs if x["koutei_group_id"] == int(row_id)), None)
        if cur is None:
            raise GyoumuError("MASTER_NASHI", taishou="工程グループ", cd=row_id)
        mae = next((x for x in gs if x["joutai_kbn"] == "APPROVED" and x["koutei_group_id"] != cur["koutei_group_id"]), None)
        out |= {"taishou": f"工程グループ {cur['koutei_group_cd']} {cur['koutei_group_mei'] or ''} 版{cur['han']}".replace("  ", " "),
                "han": cur["han"],
                "hoka_sakusei": [x["han"] for x in gs if x["joutai_kbn"] == "DRAFT" and x["koutei_group_id"] != cur["koutei_group_id"]]}
        if mae:
            out["mae"] = {"id": mae["koutei_group_id"], "han": mae["han"]}
            sa_set(_group_sa(mae, cur))
            ids = [p["seihin_bop_id"] for p in mae["shiyou_seihin"] if p["joutai_kbn"] != "OBSOLETE"]
            if ids:
                out["eikyou_bop"] = await db.query(
                    """SELECT b.seihin_bop_id, i.itm_cd, i.sub1, i.hinmoku_mei, b.han, b.joutai_kbn
                         FROM M_SEIHIN_BOP b JOIN M_HINMOKU i ON i.hinmoku_id = b.hinmoku_id
                        WHERE b.seihin_bop_id = ANY($1::bigint[]) ORDER BY i.itm_cd, i.sub1, b.han""", [int_array(ids)])
                out["tsukekae"] = await _group_tsukekae(db, mae, cur["koutei_group_id"])
        return out
    # 作業標準・検査規格（品目×工程）：見出しの列と手順・検査項目
    pk = pk_column(table)
    r = await one(db, f"""SELECT x.hinmoku_id, x.koutei_id, x.han, i.itm_cd, i.sub1, p.koutei_mei FROM {table} x
                           JOIN M_HINMOKU i ON i.hinmoku_id = x.hinmoku_id JOIN M_KOUTEI p ON p.koutei_id = x.koutei_id
                          WHERE x.{pk} = $1 AND x.sakujo_flg = 0""", [int(row_id)])
    if not r:
        raise GyoumuError("MASTER_NASHI", taishou=hoshu.hoshu_meta(table)["jp"], cd=row_id)
    out |= {"taishou": f"{'作業標準' if table == 'M_SAGYOU_HYOUJUN' else '検査規格'} {_bop_mei(r)}・{r['koutei_mei']} 版{r['han']}",
            "han": r["han"], "hoka_sakusei": await _hoka_sakusei(db, table, row_id)}
    m = await one(db, f"""SELECT {pk} AS id, han FROM {table} WHERE hinmoku_id = $1 AND koutei_id = $2 AND joutai_kbn = 'APPROVED'
                           AND sakujo_flg = 0 AND {pk} <> $3""", [r["hinmoku_id"], r["koutei_id"], int(row_id)])
    if m:
        out["mae"] = {"id": m["id"], "han": m["han"]}
        sa_set(await _futai_sa(db, table, m["id"], int(row_id)))
    return out
