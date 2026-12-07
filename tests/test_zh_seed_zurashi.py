"""(zh) サンプルデータの日付を今日に合わせてずらす（DESIGN_NOTES 206〜）：週数の計算、seed.sql の文字列の変換（ISO の日付・
伝票番号・会計の連携番号・月次締めの年月。現品票番号などは変えない）、seed.sql の生成が決定的であること、そして要の
「時間をずらしても結果が変わらない」こと：ずらしていない DB を基準日の時刻で見た結果に同じ変換を掛けたものと、N 週ずらした DB を
「同じ時刻＋N 週」で見た結果が一致する（N＝1 と、月と年をまたぐ 9）。ずらした DB は共有の DB（スナップショット "base"）とは別の
Node のブリッジに作る。"""
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import pytest_asyncio

from genpin.db.base import set_clock
from genpin.db.migrate import apply_schema, ensure_schema, is_applied, reset_all, seed_sql, zurashi_shuusuu
from genpin.db.node_bridge import NodeBridgeDatabase
from genpin.schema import seed_zurashi as Z
from genpin.schema.seed import KIJUN_BI, MASTER_NICHIJI, RIREKI_SAISHO_BI
from genpin.services import (genka_keisan, juchu, kanban, kanri, koutei_jisseki as kj, seizou_shiji, souchi, ukeharai,
                             zaiko)
from conftest import ROOT, assert_balances, jst

SHUU = (1, 9)   # 1 週（履歴が 11月と12月にまたがる）と 9 週（2027年1月。月と年をまたぐ）


# ---------------------------------------------------------------------------
# 変換の関数
# ---------------------------------------------------------------------------
def test_shuusuu():
    assert KIJUN_BI == date(2026, 11, 27) and KIJUN_BI.weekday() == 4   # 金曜
    assert Z.shuusuu(None) == 0
    assert Z.shuusuu(date(2026, 11, 1)) == 0          # 基準日より前はずらさない
    assert Z.shuusuu(KIJUN_BI) == 0
    assert Z.shuusuu(KIJUN_BI + timedelta(days=6)) == 0
    assert Z.shuusuu(KIJUN_BI + timedelta(days=7)) == 1
    assert Z.shuusuu(KIJUN_BI + timedelta(days=13)) == 1
    assert Z.shuusuu(KIJUN_BI + timedelta(days=14)) == 2
    assert Z.shuusuu(date(2027, 6, 1)) == (date(2027, 6, 1) - KIJUN_BI).days // 7
    # 今日（日本の暦日）：UTC の 15:00 は日本の翌日
    assert Z.kyou_jst(datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc)) == date(2026, 12, 4)
    assert Z.kyou_jst(datetime(2026, 12, 3, 14, 59, tzinfo=timezone.utc)) == date(2026, 12, 3)


def test_zurashi_sql_no_kisoku():
    sql = ("INSERT INTO X VALUES ('2026-11-16', '2026-11-27T00:30:00.000000+00:00', 'WR-JP1-261127-0024', "
           "'SH-KSHA-261231-10000', 'SAL-SH-JP1-261120-0001', 'PUR-RC-TH1-261116-0001', 'ACC-JP1-20261130', "
           "'ACC-TH1-20261125-R2', '2026-10', '{\"hi\": \"2026-11-30\", \"shukka_yotei\": \"2026-12-31\"}', "
           # 変えないもの
           "'JP1-0004790455', 'TH1-0007100002', 'SEMI-2030', 'C5001-PO-7701', 'TH-PO-26-0470', 'PO-26-11-0101', "
           "'SO-26-1140', 'KS-DN-1126', 'B-1119-2', 'MK-2611-001', 'CR-2026-0012', 1000.0000, 2026, "
           "'OVS-TH1-1127-03', 'G0002')")
    out = Z.zurashi_sql(sql, 9)
    for a, b in [("'2026-11-16'", "'2027-01-18'"), ("'2026-11-27T00:30:00.000000+00:00'", "'2027-01-29T00:30:00.000000+00:00'"),
                 ("WR-JP1-261127-0024", "WR-JP1-270129-0024"), ("SH-KSHA-261231-10000", "SH-KSHA-270304-10000"),
                 ("SAL-SH-JP1-261120-0001", "SAL-SH-JP1-270122-0001"), ("PUR-RC-TH1-261116-0001", "PUR-RC-TH1-270118-0001"),
                 ("ACC-JP1-20261130", "ACC-JP1-20270201"), ("ACC-TH1-20261125-R2", "ACC-TH1-20270127-R2"),
                 ("'2026-10'", "'2026-12'"), ('"2026-11-30"', '"2027-02-01"'), ('"2026-12-31"', '"2027-03-04"')]:
        assert a in sql and b in out, (a, b)
    for keep in ("JP1-0004790455", "TH1-0007100002", "SEMI-2030", "C5001-PO-7701", "TH-PO-26-0470", "PO-26-11-0101",
                 "SO-26-1140", "KS-DN-1126", "B-1119-2", "MK-2611-001", "CR-2026-0012", "1000.0000", " 2026,",
                 "OVS-TH1-1127-03", "G0002"):
        assert keep in out, keep
    assert len(out) == len(sql)          # 置き換えは同じ長さ
    assert Z.zurashi_sql(sql, 0) == sql and Z.zurashi_sql(sql, -3) == sql
    # 週でずらすので曜日が変わらない
    assert date(2027, 1, 18).weekday() == RIREKI_SAISHO_BI.weekday()


def test_nengetsu_no_tsukekae():
    """締めた月＝ずらした後の最初の受払の月の前月（履歴の最初の日 11/16 の月が何か月ずれたか）。"""
    for shuu, shime, saisho in [(1, "2026-10", "2026-11"), (2, "2026-10", "2026-11"), (3, "2026-11", "2026-12"),
                                (6, "2026-11", "2026-12"), (7, "2026-12", "2027-01"), (8, "2026-12", "2027-01"), (9, "2026-12", "2027-01"),
                                (60, "2027-12", "2028-01")]:
        assert Z.zurasu_nengetsu("2026-10", shuu) == shime, shuu
        d = RIREKI_SAISHO_BI + timedelta(days=7 * shuu)
        assert d.isoformat()[:7] == saisho
        assert Z.zurasu("2026-10", shuu) == shime
        # 締めた日時（11/16 7:00 JST）はずらした後、締めた月の翌月＝最初の受払の月に入る
        assert Z.zurasu_hizuke("2026-11-16", shuu)[:7] == saisho
    assert Z.zurasu("2026-10", 0) == "2026-10"
    assert Z.zurasu("SO-JP1-261126-0003", 1) == "SO-JP1-261203-0003"
    assert Z.zurasu("2026-12-18", 1) == "2026-12-25"


def test_seed_sql_no_henkan():
    """実際の seed.sql：変わるのは上の形だけで、長さは同じ。変換は速い（Pyodide でも起動時間をほとんど増やさない）。"""
    import time
    s = seed_sql()
    t = time.perf_counter()
    o = Z.zurashi_sql(s, 9)
    assert time.perf_counter() - t < 1.0
    assert len(o) == len(s)
    kinds = set()
    for m in re.finditer(r"[A-Za-z0-9:+.\-]+", s):
        a, b = m.group(0), o[m.start():m.end()]
        if a != b:
            kinds.add(re.sub(r"[A-Z]{2,4}\d?\b", "X", re.sub(r"\d", "9", a)))
    assert kinds <= {"9999-99-99T99:99:99.999999+99:99", "9999-99-99T99:99:99+99:99", "9999-99-99", "9999-99",
                     "X-X-999999-9999", "X-X-X-999999-9999", "X-X-99999999"}, kinds
    assert "'2026-10'" in s and "'2026-12'" in o
    # 期限切れのロット・期限間近のロットの期限
    assert "'2026-11-20'" in s and "'2026-12-07'" in s


async def test_seed_sql_ga_kettei_teki():
    """tools/gen_seed_sql.py の生成は決定的（マスタも固定の時刻で入れる）：今の seed.py から作った中身が今の seed.sql と同じ。"""
    sys.path.insert(0, str(ROOT / "tools"))
    import gen_seed_sql
    other = await NodeBridgeDatabase.start()
    try:
        assert await gen_seed_sql.render(other) == seed_sql()
    finally:
        await other.close()
        set_clock(None)
    s = seed_sql()
    assert MASTER_NICHIJI.isoformat() == "2026-11-01T07:00:00+09:00"
    assert "'2026-10-31T22:00:00.000000+00:00'" in s           # マスタの登録日時
    assert max(re.findall(r"'(20\d\d-\d\d-\d\dT[^']*)'", s)) < "2026-11-28"   # 未来の登録日時が無い


# ---------------------------------------------------------------------------
# ずらした DB（別のブリッジ）
# ---------------------------------------------------------------------------
@pytest_asyncio.fixture(scope="module")
async def zdb():
    db = await NodeBridgeDatabase.start()
    try:
        assert not await is_applied(db)
        # 1 週：ensure_schema に今日を渡す（基準日の 10 日後＝金曜から 10 日目の月曜）
        assert await ensure_schema(db, kyou=KIJUN_BI + timedelta(days=10))
        await db.snapshot("z1")
        # 9 週：初期化（reset_all）に今日を渡す
        assert await reset_all(db, kyou=KIJUN_BI + timedelta(days=63)) == 9
        await db.snapshot("z9")
        yield db
    finally:
        set_clock(None)
        await db.close()


def _z(obj, shuu):
    """結果（JSON にしたもの）に seed.sql と同じ変換を掛ける。年月だけの文字列は月次締めの規則。"""
    if isinstance(obj, dict):
        return {_z(k, shuu): _z(v, shuu) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_z(v, shuu) for v in obj]
    if isinstance(obj, str):
        return Z.zurasu(obj, shuu)
    return obj


def _j(obj):
    return json.loads(json.dumps(obj, ensure_ascii=False, default=str))


async def _kekka(db, now: datetime, shuu: int) -> dict:
    """主な照会の結果。shuu はずらした週数（照会の引数の日付を同じだけずらす）。"""
    set_clock(now)
    zh = lambda s: Z.zurasu(s, shuu)  # noqa: E731
    out = {
        "zaiko_shoukai": await zaiko.zaiko_shoukai(db),
        "keika_kikan_betsu": await zaiko.keika_kikan_betsu(db),
        "tairyuu": await zaiko.tairyuu_ichiran(db),
        "lot_ichiran": await zaiko.lot_ichiran(db, limit=500),
        "kigen": await zaiko.kigen_ichiran(db),
        "kigen_majika": await zaiko.kigen_ichiran(db, nissuu=30),
        "sagyou_list": {k: await kj.sagyou_list(db, k) for k in ("JP1", "JP2", "TH1", "KSHA")},
        "seizou_shiji": await seizou_shiji.ichiran(db, joutai_kbn=None),
        "kanban": await kanban.ichiran(db),
        "alert": await kanri.alert_hantei(db),
        "juchu": await juchu.juchu_ichiran(db, limit=None),
        # 締めの状態：締めた月・日時・次の月まで（次の月を今締められるかは今日が月のどこかで変わる＝月の単位なので比べない）
        "shime_joutai": [{k: h[k] for k in ("houjin_cd", "shime", "saigo_nengetsu", "tsugi_nengetsu")}
                         for h in await genka_keisan.shime_joutai(db)],
        # 受払表（数量）：締めた月（10月）をまたぐ期間と、履歴の期間
        "ukeharai_mataide": await ukeharai.ukeharai_hyou(db, kaishi=zh("2026-10-01"), shuuryou=zh("2026-11-27")),
        "ukeharai_rireki": await ukeharai.ukeharai_hyou(db, houjin_cd="A", kaishi=zh("2026-11-16"), shuuryou=zh("2026-11-30")),
        "souchi": await souchi.shuukei(db, kaishi=Z.zurasu_nichiji(jst(16, 0), shuu),
                                       shuuryou=Z.zurasu_nichiji(jst(28, 0), shuu)),
    }
    set_clock(None)
    return _j(out)


async def _renkei(db, now: datetime) -> dict:
    """連携データの再作成（作ったメッセージ）。DB を変えるので最後に呼ぶ。"""
    set_clock(now)
    mae = (await db.query("SELECT coalesce(max(renkei_soushin_id), 0) AS m FROM T_RENKEI_SOUSHIN"))[0]["m"]
    r = await kanri.renkei_sakusei(db, "admin")
    rows = await db.query("SELECT message_id, atesaki_shubetsu, naiyou FROM T_RENKEI_SOUSHIN WHERE renkei_soushin_id > $1 "
                          "ORDER BY renkei_soushin_id", [mae])
    set_clock(None)
    return _j({"sakusei": r, "rows": rows})


@pytest.mark.parametrize("shuu", SHUU)
@pytest.mark.parametrize("now", [jst(27, 12), jst(28, 9), jst(30, 10)])
async def test_jikan_wo_zurashite_mo_onaji(db, zdb, shuu, now):
    """ずらしていない DB を時刻 now で見た結果に変換を掛けたもの＝ shuu 週ずらした DB を now＋shuu 週で見た結果。"""
    await zdb.restore(f"z{shuu}")
    assert await zurashi_shuusuu(db) == 0 and await zurashi_shuusuu(zdb) == shuu
    moto = await _kekka(db, now, 0)
    saki = await _kekka(zdb, Z.zurasu_nichiji(now, shuu), shuu)
    for k in moto:
        assert _z(moto[k], shuu) == saki[k], k
    a = await _renkei(db, now)
    b = await _renkei(zdb, Z.zurasu_nichiji(now, shuu))
    assert _z(a, shuu) == b
    if now == jst(27, 12):
        # 基準日には作るものが無い（seed の 11/27 9:30 に作った後で、訂正版・重複が生まれない）
        assert a["rows"] == [] and set(a["sakusei"]["sakusei"].values()) == {0}
    else:
        # 翌日以降は前日までの会計の分だけ（訂正版 -R は作らない）
        assert a["rows"] and all(r["atesaki_shubetsu"] == "ACCOUNTING" and "-R" not in r["message_id"] for r in a["rows"])


async def test_zurashita_db_no_seigou(zdb):
    """ずらした DB でも受払の累計＝現在数量、締めた月の後に履歴が始まる、伝票番号の日付＝伝票の日付、期限の関係が保たれる。"""
    for shuu in SHUU:
        await zdb.restore(f"z{shuu}")
        await assert_balances(zdb)
        shime = await zdb.query("SELECT shime_nengetsu, shime_nichiji FROM T_GETSUJI_SHIME ORDER BY houjin_id")
        assert [r["shime_nengetsu"] for r in shime] == [Z.zurasu_nengetsu("2026-10", shuu)] * 2
        saisho = (await zdb.query("SELECT min(hassei_nichiji) AS t FROM T_LOT_UKEHARAI"))[0]["t"]
        tsugi = genka_keisan._tsugi(shime[0]["shime_nengetsu"])
        assert str(saisho)[:7] == tsugi                                   # 締めた月の翌月に最初の受払
        assert all(str(r["shime_nichiji"])[:7] == tsugi for r in shime)   # 締めた日時は締めた月より後
        # 伝票番号の YYMMDD は受入日（拠点の暦日。JP1 は日本時間）と同じ
        for r in await zdb.query("""SELECT u.ukeire_no, (u.ukeire_nichiji AT TIME ZONE 'Asia/Tokyo')::date::text AS d
                                      FROM T_UKEIRE u JOIN M_KYOTEN k ON k.kyoten_id = u.kyoten_id WHERE k.kyoten_cd = 'JP1'"""):
            assert r["ukeire_no"][7:13] == r["d"][2:4] + r["d"][5:7] + r["d"][8:10], r
        # 期限間近の例：期限＝基準日＋10日＋ずらした分。期限切れの例は基準日より前のまま
        k = {r["genpinhyo_no"]: str(r["shiyou_kigen_bi"])[:10] for r in await zdb.query(
            "SELECT genpinhyo_no, shiyou_kigen_bi FROM T_LOT WHERE genpinhyo_no IN ('JP1-0004790455', 'JP1-0004790456')")}
        assert k == {"JP1-0004790455": Z.zurasu_hizuke("2026-11-20", shuu),
                     "JP1-0004790456": Z.zurasu_hizuke("2026-12-07", shuu)}
        # 拠点カレンダーの土日は非稼働のまま
        bad = await zdb.query("SELECT hizuke FROM M_KYOTEN_CALENDAR WHERE kadoubi_flg = "
                              "(CASE WHEN extract(isodow FROM hizuke) >= 6 THEN 1 ELSE 0 END)")
        assert bad == []


async def test_kigen_majika_no_sample(db):
    """期限間近の例（JP1-0004790456、期限 12/7）：基準日には「使用期限間近」に出る。開いた日の 4〜10 日先（ずらした後）。"""
    set_clock(jst(27, 12))
    assert [(r["genpinhyo_no"], r["nokori_nissuu"]) for r in await zaiko.kigen_ichiran(db)] == [("JP1-0004790455", -7)]
    assert [(r["genpinhyo_no"], r["nokori_nissuu"]) for r in await zaiko.kigen_ichiran(db, nissuu=30)] == \
        [("JP1-0004790456", 10)]
    a = {r["taishou_kbn"]: r for r in await kanri.alert_hantei(db)}
    assert a["KIGEN_MAJIKA"]["kensuu"] == 1 and a["KIGEN_GIRE"]["kensuu"] == 1
    for d in range(0, 7):   # 基準日〜6日後に開くとずらさない → 期限まで 10〜4 日
        kyou = KIJUN_BI + timedelta(days=d)
        assert Z.shuusuu(kyou) == 0 and 4 <= (date(2026, 12, 7) - kyou).days <= 10
    for d in range(7, 40):  # それより後に開くとずらす → 期限まで 4〜10 日
        kyou = KIJUN_BI + timedelta(days=d)
        kigen = date.fromisoformat(Z.zurasu_hizuke("2026-12-07", Z.shuusuu(kyou)))
        assert 4 <= (kigen - kyou).days <= 10, d
    set_clock(None)


def test_decimal_wa_kawaranai():
    assert _z(_j({"q": Decimal("2026.1116"), "n": 261127}), 3) == {"q": "2026.1116", "n": 261127}
