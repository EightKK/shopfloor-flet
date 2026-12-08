"""スキーマの適用とサンプルデータの投入。

- `await ensure_schema(db)` … スキーマ未適用なら schema.sql とサンプルデータを流す（起動時に呼ぶ）。戻り値 True＝今回適用した
- `await reset_all(db)`     … public スキーマを消して作り直し、schema.sql とサンプルデータを流し直す（「初期化」）
- `await apply_schema(db, with_seed=True)` … 空の DB にスキーマ（と任意でサンプルデータ）を流す
  3つとも kyou（今日の日付）を渡すと、seed.sql の日付を今日に合わせて整数の週だけずらしてから流す（schema/seed_zurashi.py。
  DESIGN_NOTES 208〜）。既定（None）はずらさない＝2026年11月のまま（テスト・seed.sql の生成）。アプリの起動と設定の初期化は今日を渡す
- `await zurashi_shuusuu(db)` … サンプルを何週ずらして入れたか（マスタの登録日時から読む。分からなければ None）
- `await upgrade(db)`       … 前の版のスキーマで作られた DB（ブラウザに残っているもの・前の版でエクスポートしたファイル）に、
                              後から足した列・表を足す（起動時とインポートの後に呼ぶ）。足したものの名前の list を返す
- `await ensure_kansa(db)`  … 監査ログのトリガー（全表の登録・変更・論理削除を T_KANSA_LOG に記録）を付ける。
                              サンプルデータの投入の後と upgrade で呼ぶ（サンプルの投入そのものは記録しない）
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from .base import Database

_SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schema"


def schema_sql() -> str:
    """schema.sql の中身（パッケージに同梱。Pyodide では展開されたファイルを読む）。"""
    try:
        from importlib.resources import files
        return files("genpin.schema").joinpath("schema.sql").read_text(encoding="utf-8")
    except Exception:  # pragma: no cover
        return (_SCHEMA_DIR / "schema.sql").read_text(encoding="utf-8")


async def is_applied(db: Database) -> bool:
    """スキーマが適用済みか（T_LOT の有無で判定）。"""
    rows = await db.query("SELECT count(*) AS n FROM information_schema.tables "
                          "WHERE table_schema = 'public' AND table_name = 't_lot'")
    return bool(rows and rows[0]["n"])


def seed_sql() -> str | None:
    """seed.sql の中身（tools/gen_seed_sql.py が seed.py から生成）。無ければ None。"""
    try:
        from importlib.resources import files
        p = files("genpin.schema").joinpath("seed.sql")
        return p.read_text(encoding="utf-8") if p.is_file() else None
    except Exception:  # pragma: no cover
        p = _SCHEMA_DIR / "seed.sql"
        return p.read_text(encoding="utf-8") if p.exists() else None


async def apply_schema(db: Database, with_seed: bool = True, use_seed_sql: bool = True, kyou: date | None = None) -> int:
    """空の DB にスキーマを流し、with_seed ならサンプルデータも入れる。ずらした週数を返す（ずらさなければ 0）。

    use_seed_sql=True なら seed.sql（速い）を流し、無ければ seed.py（サービス関数で履歴を作る）を使う。
    kyou を渡すと seed.sql の日付を「kyou − 基準日」の整数の週だけ後ろへずらす（seed.py で作るときはずらさない）。
    """
    await db.exec_script(schema_sql())
    shuu = 0
    if with_seed:
        s = seed_sql() if use_seed_sql else None
        if s:
            from genpin.schema import seed_zurashi
            shuu = seed_zurashi.shuusuu(kyou)
            await db.exec_script(seed_zurashi.zurashi_sql(s, shuu))
        else:
            from genpin.schema.seed import load_seed
            await load_seed(db)
    await ensure_kansa(db)
    return shuu


async def zurashi_shuusuu(db: Database) -> int | None:
    """サンプルデータを何週ずらして入れたか。マスタの登録日時は seed.MASTER_NICHIJI に固定してあり、一緒にずれるので、
    法人A の登録日時との差から求める（DB の表を増やさずに控える）。サンプルでない・前の版の DB など、分からなければ None。"""
    from genpin.db.base import parse_ts
    from genpin.schema.seed import MASTER_NICHIJI
    r = await db.query("SELECT touroku_nichiji FROM M_HOUJIN WHERE houjin_cd = 'A' AND tourokusha = 'SEED' "
                       "ORDER BY houjin_id LIMIT 1")
    if not r:
        return None
    sa = parse_ts(r[0]["touroku_nichiji"]) - MASTER_NICHIJI
    if sa.total_seconds() < 0 or sa.total_seconds() % (7 * 86400):
        return None
    return int(sa.total_seconds() // (7 * 86400))


# 監査ログ（DESIGN_NOTES 63）。誰が＝登録者・更新者（利用者コード）から M_USER を引く。何を＝表・主キー・変わった列（変更前後）。
# 操作＝INSERT／UPDATE／DELETE（論理削除）＋ 登録処理・更新処理（サービス関数の識別子）。法人＝行の法人、無ければ利用者の法人。
# いつ＝行の更新日時（サービスが業務の時刻で入れる。サンプルの履歴も過去の時刻で残る）。無ければ now()。
KANSA_FUNCTION = """
CREATE OR REPLACE FUNCTION FN_KANSA_LOG() RETURNS trigger AS $$
DECLARE
  n jsonb := to_jsonb(NEW); o jsonb; d jsonb := '{}'::jsonb; k text; who text; hj bigint; uid bigint; op text; shori text;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    o := to_jsonb(OLD);
    FOR k IN SELECT jsonb_object_keys(n) LOOP
      IF k NOT IN ('koushinsha', 'koushin_nichiji', 'koushin_shori') AND (n -> k) IS DISTINCT FROM (o -> k) THEN
        d := d || jsonb_build_object(k, jsonb_build_array(o -> k, n -> k));
      END IF;
    END LOOP;
    IF d = '{}'::jsonb THEN RETURN NULL; END IF;
    op := CASE WHEN (n ->> 'sakujo_flg') = '1' AND (o ->> 'sakujo_flg') = '0' THEN 'DELETE' ELSE 'UPDATE' END;
    who := n ->> 'koushinsha'; shori := n ->> 'koushin_shori';
  ELSE
    d := n - 'tourokusha' - 'touroku_nichiji' - 'touroku_shori' - 'koushinsha' - 'koushin_nichiji' - 'koushin_shori' - 'sakujo_flg';
    op := 'INSERT'; who := n ->> 'tourokusha'; shori := n ->> 'touroku_shori';
  END IF;
  SELECT user_id, houjin_id INTO uid, hj FROM m_user WHERE login_id = who AND sakujo_flg = 0 LIMIT 1;
  hj := COALESCE((n ->> 'houjin_id')::bigint, (n ->> 'shoyuu_houjin_id')::bigint, hj, (SELECT min(houjin_id) FROM m_houjin));
  IF hj IS NULL THEN RETURN NULL; END IF;
  INSERT INTO t_kansa_log (houjin_id, hassei_nichiji, user_id, sousa, taishou_table, taishou_id, henkou_naiyou,
                           tourokusha, touroku_shori, koushinsha, koushin_shori)
  VALUES (hj, COALESCE((n ->> 'koushin_nichiji')::timestamptz, now()), uid, op || ' ' || COALESCE(shori, ''), upper(TG_TABLE_NAME),
          (n ->> (substr(TG_TABLE_NAME, strpos(TG_TABLE_NAME, '_') + 1) || '_id'))::bigint, d::text,
          COALESCE(who, 'SYSTEM'), 'KANSA', COALESCE(who, 'SYSTEM'), 'KANSA');
  RETURN NULL;
END $$ LANGUAGE plpgsql;
"""


async def ensure_kansa(db: Database) -> int:
    """監査ログの関数と、まだ付いていない表にトリガーを付ける（T_KANSA_LOG・M_CODE を除く M_・T_ の表）。付けた数を返す。"""
    await db.exec_script(KANSA_FUNCTION)
    rows = await db.query(r"""SELECT t.table_name FROM information_schema.tables t
                              WHERE t.table_schema = 'public' AND t.table_type = 'BASE TABLE'
                                AND (t.table_name LIKE 'm\_%' OR t.table_name LIKE 't\_%')
                                AND t.table_name NOT IN ('t_kansa_log', 'm_code')
                                AND NOT EXISTS (SELECT 1 FROM pg_trigger g JOIN pg_class c ON c.oid = g.tgrelid
                                                 WHERE c.relname = t.table_name AND g.tgname = 'tr_kansa_' || t.table_name)
                              ORDER BY 1""")
    for r in rows:
        t = r["table_name"]
        await db.exec_script(f"CREATE TRIGGER TR_KANSA_{t} AFTER INSERT OR UPDATE ON {t} "
                             f"FOR EACH ROW EXECUTE FUNCTION FN_KANSA_LOG();")
    return len(rows)


async def _seed_sagyou_hyoujun(db: Database) -> None:
    """作業標準の表を足した DB に、サンプルの品目・工程があれば作業標準のサンプルを入れる。"""
    from genpin.schema.seed import seed_sagyou_hyoujun
    await seed_sagyou_hyoujun(db)


async def _seed_genka(db: Database) -> None:
    """原価の表を足した DB に、サンプルの取引先・品目・作業区があれば仕入単価・賃率、ロール「原価」と担当を入れる。
    受入の単価は入れない（前の版の受入は単価なし。必要なら genka.ukeire_tanka_shuusei で入れる）。"""
    from genpin.schema.seed import seed_genka
    await seed_genka(db)


async def _seed_juchu(db: Database) -> None:
    """受注の表を足した DB に、サンプルの取引先・品目があれば販売単価、ロール「営業」と担当、受注のアラート条件を入れる。
    受注そのものは入れない（前の版の在庫に引当を作らない）。"""
    from genpin.schema.seed import seed_juchu_master
    await seed_juchu_master(db)


async def _seed_seizou_shiji(db: Database) -> None:
    """製造指示の表を足した DB に、機能「製造指示」の権限（班長・営業・作業者のロールがあれば）と製造指示のアラート条件を
    入れる。製造指示そのものは入れない（前の版の仕掛を指示に紐づけない）。"""
    from genpin.schema.seed import seed_seizou_shiji_master
    await seed_seizou_shiji_master(db)


async def _seed_kigen(db: Database) -> None:
    """使用期限の変更履歴の表を足した DB に、使用期限のアラート条件（法人A があれば）を入れる。品目の有効日数・出荷前検査は
    入れない（前の版の品目は期限なし・出荷前検査なしのまま。DESIGN_NOTES 169・175）。"""
    from genpin.schema.seed import seed_kigen_master
    await seed_kigen_master(db)


async def _souchi_ikou(db: Database) -> None:
    """装置状態履歴の表を足した DB に、装置ごとに今の稼働状態の最初の行（開始＝移行した時刻、理由なし）を作り、設備の権限と
    装置の長い停止のアラート条件（ロール・法人A があれば）を入れる（DESIGN_NOTES 185）。"""
    from genpin.db.base import utcnow
    from genpin.schema.seed import seed_souchi_master
    from genpin.services import souchi
    now = utcnow()
    for r in await db.query("SELECT souchi_id FROM M_SOUCHI WHERE sakujo_flg = 0 ORDER BY souchi_id"):
        await souchi.hajime(db, "SYSTEM", "MIGRATE.SOUCHI", r["souchi_id"], now)
    await seed_souchi_master(db)


def _tz_hours_sql(col: str) -> str:
    """拠点のタイムゾーン（M_KYOTEN.TIMEZONE）を時間の差にする SQL の式（db.base._TZ_OFFSETS と同じ固定の差。無いものは 0＝UTC）。"""
    from .base import _TZ_OFFSETS
    return "CASE " + col + " " + " ".join(f"WHEN '{k}' THEN {v}" for k, v in _TZ_OFFSETS.items()) + " ELSE 0 END"


# ロットの製造日・使用期限（DESIGN_NOTES 169〜）。前の版のロットの製造日は、最初の現品票発行の拠点（無ければ所在拠点）の
# 暦日での登録日時。使用期限は入れない（期限なし。DESIGN_NOTES 177）
LOT_SEIZOU_BI_SQL = f"""
ALTER TABLE T_LOT ADD COLUMN SEIZOU_BI DATE;
ALTER TABLE T_LOT ADD COLUMN SHIYOU_KIGEN_BI DATE;
UPDATE T_LOT l SET SEIZOU_BI = (l.TOUROKU_NICHIJI + make_interval(hours => {_tz_hours_sql("k.TIMEZONE")}))::date
  FROM M_KYOTEN k
 WHERE k.KYOTEN_ID = COALESCE((SELECT r.KYOTEN_ID FROM T_GENPINHYO_HAKKOU_RIREKI r WHERE r.LOT_ID = l.LOT_ID
                                ORDER BY r.HAKKOU_NICHIJI, r.GENPINHYO_HAKKOU_RIREKI_ID LIMIT 1), l.SHOZAI_KYOTEN_ID);
UPDATE T_LOT SET SEIZOU_BI = TOUROKU_NICHIJI::date WHERE SEIZOU_BI IS NULL;
ALTER TABLE T_LOT ALTER COLUMN SEIZOU_BI SET NOT NULL;
"""
async def _juutou_ikou(db: Database) -> None:
    """製造指示充当の表を足した DB に、今の紐づけから発行の充当を作り、引継ぎで受け継いだ指示を外す（DESIGN_NOTES 187）。"""
    from genpin.services.seizou_shiji import juutou_ikou
    await juutou_ikou(db)


async def _seed_kanban(db: Database) -> None:
    """かんばんの表を足した DB に、機能「かんばん」の権限（班長・作業者のロールがあれば）とアラート条件を入れる。"""
    from genpin.schema.seed import seed_kanban_master
    await seed_kanban_master(db)


def _shinchoku_mei() -> str:
    """製造指示の進み具合（SEIZOU_SHINCHOKU）の表示名を codes.py に合わせる SQL（DESIGN_NOTES 189）。"""
    from genpin.schema.codes import CODES

    def q(x: str) -> str:
        return "'" + x.replace("'", "''") + "'"
    return "".join(f"UPDATE M_CODE SET HYOUJI_MEI_JA = {q(ja)}, HYOUJI_MEI_EN = {q(en)} WHERE CODE_SHUBETSU = 'SEIZOU_SHINCHOKU' "
                   f"AND CODE = {q(c)} AND SAKUJO_FLG = 0;\n" for c, ja, en in CODES["SEIZOU_SHINCHOKU"])


_SHINCHOKU_MEI = _shinchoku_mei()


async def _shime_lot(db: Database) -> None:
    """月次締めロットの表を足した DB に、締めてある月ごとの起点（ロットの状態）を作る（DESIGN_NOTES 147）。"""
    from genpin.services.genka_keisan import shime_lot_saisakusei
    await shime_lot_saisakusei(db)


def code_sql(*shubetsu: str) -> str:
    """codes.py のコード種別の M_CODE の行を足す SQL（すでにある行は足さない）。区分を足した表・制約の移行に使う。"""
    from genpin.schema.codes import CODES

    def q(x: str) -> str:
        return "'" + x.replace("'", "''") + "'"
    vals = ", ".join(f"({q(sh)}, {q(c)}, {q(ja)}, {q(en)}, {i * 10})"
                     for sh in shubetsu for i, (c, ja, en) in enumerate(CODES[sh], start=1))
    return ("INSERT INTO M_CODE (CODE_SHUBETSU, CODE, HYOUJI_MEI_JA, HYOUJI_MEI_EN, HYOUJI_JUN)\n"
            f"SELECT v.s, v.c, v.ja, v.en, v.j FROM (VALUES {vals}) AS v(s, c, ja, en, j)\n"
            "WHERE NOT EXISTS (SELECT 1 FROM M_CODE m WHERE m.CODE_SHUBETSU = v.s AND m.CODE = v.c AND m.SAKUJO_FLG = 0);\n")


def check_sql(table: str, column: str) -> str:
    """schema.sql にある表・列の区分の CHECK 制約を作り直す SQL（制約名・定義は schema.sql のもの）。"""
    m = re.search(rf"^CREATE TABLE {table} \(.*?\n\);", schema_sql(), re.S | re.M)
    if not m:
        raise ValueError(f"schema.sql に {table} がありません")
    c = re.search(rf"CONSTRAINT (\w+) CHECK \({column} IN \(.*?\)\)", m.group(0))
    if not c:
        raise ValueError(f"schema.sql に {table}.{column} の CHECK がありません")
    return f"ALTER TABLE {table} DROP CONSTRAINT {c.group(1)};\nALTER TABLE {table} ADD {c.group(0)};\n"


def column_ddl(table: str, column: str) -> str:
    """schema.sql にある表に後から足した列の SQL（ADD COLUMN と、その列の外部キー・検索用インデックス。定義は schema.sql のもの）。"""
    sql = schema_sql()
    m = re.search(rf"^CREATE TABLE {table} \(.*?\n\);", sql, re.S | re.M)
    c = re.search(rf"^  {column} ([^\n]*?),?$", m.group(0), re.M) if m else None
    if not c:
        raise ValueError(f"schema.sql に {table}.{column} がありません")
    out = [f"ALTER TABLE {table} ADD COLUMN {column} {c.group(1)};"]
    out += [ln for ln in sql.splitlines()
            if re.match(rf"^ALTER TABLE {table} ADD CONSTRAINT FK_{table}_{column} ", ln)
            or re.match(rf"^CREATE INDEX IX_{table}_{column} ON ", ln)]
    return "\n".join(out) + "\n"


def table_checks_sql(table: str) -> str:
    """schema.sql にある表の CHECK 制約をすべて作り直す SQL（同じ名前のものは消してから足す。定義は schema.sql のもの）。
    フラグの列を足すと CHECK の番号がずれる（SAKUJO_FLG の CHECK の番号が1つ後ろになる）ので、表の CHECK をそろえ直すのに使う。"""
    m = re.search(rf"^CREATE TABLE {table} \(.*?\n\);", schema_sql(), re.S | re.M)
    if not m:
        raise ValueError(f"schema.sql に {table} がありません")
    cks = [c for c in (re.match(r"^  CONSTRAINT (\w+) (CHECK .*?),?$", ln) for ln in m.group(0).splitlines()) if c]
    return "".join(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {c.group(1)};\n" for c in cks) + \
        "".join(f"ALTER TABLE {table} ADD CONSTRAINT {c.group(1)} {c.group(2)};\n" for c in cks)


def schema_ddl(*tables: str) -> str:
    """schema.sql から表の定義（CREATE TABLE・一意インデックス・外部キー・検索用インデックス）を抜き出す。
    後から足した表を既存の DB に足すのに使う（同じ定義を2か所に書かない）。"""
    sql = schema_sql()
    head, tail = [], []
    for t in tables:
        m = re.search(rf"^CREATE TABLE {t} \(.*?\n\);\n(?:CREATE UNIQUE INDEX [^\n]*\n)*", sql, re.S | re.M)
        if not m:
            raise ValueError(f"schema.sql に {t} がありません")
        head.append(m.group(0))
        tail += [ln for ln in sql.splitlines()
                 if re.match(rf"^ALTER TABLE {t} ADD CONSTRAINT FK_", ln) or re.match(rf"^CREATE INDEX \w+ ON {t} \(", ln)]
    return "".join(head) + "\n".join(tail) + "\n"


def han_joutai_sql(table: str) -> str:
    """版の状態（JOUTAI_KBN）が無かった版の表（検査規格・作業標準）に状態を足す SQL（DESIGN_NOTES 220）。
    同じ品目×工程の最新の版（論理削除していないもの）を承認済、それ以外を廃止にする。状態の CHECK が増えて番号がずれるので
    表の CHECK を作り直す。"""
    return (f"ALTER TABLE {table} ADD COLUMN JOUTAI_KBN TEXT;\n"
            f"UPDATE {table} s SET JOUTAI_KBN = CASE WHEN s.SAKUJO_FLG = 0 AND s.HAN = (\n"
            f"  SELECT max(o.HAN) FROM {table} o WHERE o.HINMOKU_ID = s.HINMOKU_ID AND o.KOUTEI_ID = s.KOUTEI_ID\n"
            f"     AND o.SAKUJO_FLG = 0) THEN 'APPROVED' ELSE 'OBSOLETE' END;\n"
            f"ALTER TABLE {table} ALTER COLUMN JOUTAI_KBN SET NOT NULL;\n" + table_checks_sql(table))


def upg_check_sql(table: str, column: str, name: str) -> str:
    """後から足した区分列の CHECK 制約を、別の名前（name）で足す SQL（定義は schema.sql のもの）。既存の DB では
    CHECK の番号が SAKUJO_FLG などと重なるので、番号の名前は使わない。"""
    m = re.search(rf"^CREATE TABLE {table} \(.*?\n\);", schema_sql(), re.S | re.M)
    c = re.search(rf"CHECK \({column} IN \(.*?\)\)", m.group(0)) if m else None
    if not c:
        raise ValueError(f"schema.sql に {table}.{column} の CHECK がありません")
    return f"ALTER TABLE {table} ADD CONSTRAINT {name} {c.group(0)};\n"


def guard_sql() -> str:
    """論理削除のガード（FN_SAKUJO_GUARD）を schema.sql の定義で作り直す SQL。"""
    m = re.search(r"^CREATE OR REPLACE FUNCTION FN_SAKUJO_GUARD\(\).*?\nEND \$\$;\n", schema_sql(), re.S | re.M)
    if not m:
        raise ValueError("schema.sql に FN_SAKUJO_GUARD がありません")
    return m.group(0)


# 後から足した列・表（schema.sql と同じ定義）。(テーブル, 列, SQL[, 流した後に呼ぶ async 関数])。テーブル.列 が無ければ流す。
# schema.sql を作り直したら、既存の DB 向けにここにも足す。
UPGRADES = [
    ("t_lot_henkan", "henkan_riyuu_kbn", """
ALTER TABLE T_LOT_HENKAN ADD COLUMN HENKAN_RIYUU_KBN TEXT;
ALTER TABLE T_LOT_HENKAN ADD CONSTRAINT CK_T_LOT_HENKAN_UPG1 CHECK (HENKAN_RIYUU_KBN IN ('REWORK', 'SAMPLE', 'SHIP_UNIT', 'OTHER'));
ALTER TABLE T_LOT_HENKAN ADD CONSTRAINT CK_T_LOT_HENKAN_UPG2 CHECK (HENKAN_RIYUU_KBN IS NULL OR (HENKAN_SHUBETSU_KBN = 'SPLIT' AND HENKAN_RIYUU_KBN IN ('REWORK', 'SAMPLE', 'SHIP_UNIT', 'OTHER')) OR (HENKAN_SHUBETSU_KBN = 'MERGE' AND HENKAN_RIYUU_KBN IN ('SHIP_UNIT', 'OTHER')));
INSERT INTO M_CODE (CODE_SHUBETSU, CODE, HYOUJI_MEI_JA, HYOUJI_MEI_EN, HYOUJI_JUN)
SELECT v.s, v.c, v.ja, v.en, v.j FROM (VALUES
  ('HENKAN_RIYUU_KBN', 'REWORK', '一部リワーク', 'Partial rework', 10),
  ('HENKAN_RIYUU_KBN', 'SAMPLE', 'サンプル抜き取り', 'Sampling', 20),
  ('HENKAN_RIYUU_KBN', 'SHIP_UNIT', '出荷単位調整', 'Shipping unit adjustment', 30),
  ('HENKAN_RIYUU_KBN', 'OTHER', 'その他', 'Other', 40)) AS v(s, c, ja, en, j)
WHERE NOT EXISTS (SELECT 1 FROM M_CODE m WHERE m.CODE_SHUBETSU = v.s AND m.CODE = v.c AND m.SAKUJO_FLG = 0);
"""),
    # 作業標準（DESIGN_NOTES 78）
    # 作業標準の表は今の定義（版の状態つき。DESIGN_NOTES 220）で足す
    ("m_sagyou_hyoujun", "sagyou_hyoujun_id", schema_ddl("M_SAGYOU_HYOUJUN", "M_SAGYOU_HYOUJUN_TEJUN"),
     _seed_sagyou_hyoujun),
    # 原価：受入単価・仕入単価・賃率・月次締め（DESIGN_NOTES 97〜101）。CHECK の名前は今の schema.sql と同じ（受入の状態の列で _3→_4。DESIGN_NOTES 224）
    ("t_ukeire", "ukeire_tanka", """
ALTER TABLE T_UKEIRE ADD COLUMN UKEIRE_TANKA NUMERIC(18,6);
ALTER TABLE T_UKEIRE ADD CONSTRAINT CK_T_UKEIRE_4 CHECK (UKEIRE_TANKA IS NULL OR UKEIRE_TANKA >= 0);
"""),
    ("m_shiire_tanka", "shiire_tanka_id", schema_ddl("M_SHIIRE_TANKA", "M_CHINRITSU"), _seed_genka),
    ("t_getsuji_shime", "getsuji_shime_id", schema_ddl("T_GETSUJI_SHIME", "T_GETSUJI_SHIME_MEISAI")),
    # 受注：販売単価・受注・受注明細・受注引当（DESIGN_NOTES 120〜）
    ("t_juchu", "juchu_id", schema_ddl("M_HANBAI_TANKA", "T_JUCHU", "T_JUCHU_MEISAI", "T_JUCHU_HIKIATE")
     + code_sql("JUCHUSAKI_KBN", "T_JUCHU.JOUTAI_KBN", "T_JUCHU_MEISAI.JOUTAI_KBN", "T_JUCHU_HIKIATE.JOUTAI_KBN",
                "JUCHU_SHINCHOKU"), _seed_juchu),
    # 月次締めロット（締めの起点のロットの状態。DESIGN_NOTES 143〜）。締めてある月の分は作り直す
    ("t_getsuji_shime_lot", "getsuji_shime_lot_id", schema_ddl("T_GETSUJI_SHIME_LOT"), _shime_lot),
    # 製造指示とロットの製造指示（DESIGN_NOTES 161〜）。権限・アラート条件のサンプルを入れる（受注の移行の後：ロール「営業」を使う）
    ("t_seizou_shiji", "seizou_shiji_id", schema_ddl("T_SEIZOU_SHIJI")
     + code_sql("T_SEIZOU_SHIJI.JOUTAI_KBN", "YUUSENDO_KBN", "SEIZOU_SHINCHOKU"), _seed_seizou_shiji),
    ("t_lot", "seizou_shiji_id", column_ddl("T_LOT", "SEIZOU_SHIJI_ID")),
    # 品目の有効日数・出荷前検査（DESIGN_NOTES 169・175）。フラグの CHECK が増えて番号がずれるので表の CHECK を作り直す
    ("m_hinmoku", "shukka_kensa_flg", column_ddl("M_HINMOKU", "YUUKOU_NISSUU") + column_ddl("M_HINMOKU", "SHUKKA_KENSA_FLG")
     + table_checks_sql("M_HINMOKU")),
    # ロットの製造日・使用期限（DESIGN_NOTES 169〜）と使用期限の変更履歴（DESIGN_NOTES 173）
    ("t_lot", "seizou_bi", LOT_SEIZOU_BI_SQL),
    ("t_lot_kigen_rireki", "lot_kigen_rireki_id", schema_ddl("T_LOT_KIGEN_RIREKI"), _seed_kigen),
    # 装置状態履歴（DESIGN_NOTES 178〜）。今の状態の最初の行（開始＝移行の時刻）、設備の権限、アラート条件を入れる
    ("t_souchi_joutai_rireki", "souchi_joutai_rireki_id", schema_ddl("T_SOUCHI_JOUTAI_RIREKI") + code_sql("TEISHI_RIYUU_KBN"),
     _souchi_ikou),
    # 引継ぎで指示から外れる・製造指示充当（DESIGN_NOTES 186・187）。充当は今の紐づけから作り、前の版で引継ぎにより
    # 指示を受け継いだロットは指示から外す。進み具合の表示名「未発行・一部発行」を「未着手・一部着手」に変える（189）
    ("t_lot", "mae_seizou_shiji_id", column_ddl("T_LOT", "MAE_SEIZOU_SHIJI_ID")),
    ("t_seizou_shiji_juutou", "seizou_shiji_juutou_id", schema_ddl("T_SEIZOU_SHIJI_JUUTOU")
     + code_sql("T_SEIZOU_SHIJI_JUUTOU.JUUTOU_KBN") + _SHINCHOKU_MEI, _juutou_ikou),
    # かんばん（DESIGN_NOTES 190〜）。権限・アラート条件のサンプルを入れる（設定そのものは入れない）
    ("m_kanban", "kanban_id", schema_ddl("M_KANBAN"), _seed_kanban),
    # 復帰先の完了の取消でリワークを戻す（DESIGN_NOTES 203）。移行前の完了は値が無く、取り消してもリワークは戻らない
    ("t_koutei_jisseki", "mae_modorisaki_koutei_group_step_id",
     column_ddl("T_KOUTEI_JISSEKI", "MAE_MODORISAKI_KOUTEI_GROUP_STEP_ID")),
    # 完了の取消で対象ロットを完了の前の物理状態に戻す（DESIGN_NOTES 205）。移行前の完了は値が無く、仕掛中で戻す。
    # 既存の DB では CHECK の番号が SAKUJO_FLG と重なるので、別の名前で足す
    ("t_koutei_jisseki_lot", "mae_butsuri_joutai_kbn", column_ddl("T_KOUTEI_JISSEKI_LOT", "MAE_BUTSURI_JOUTAI_KBN")
     + "ALTER TABLE T_KOUTEI_JISSEKI_LOT ADD CONSTRAINT CK_T_KOUTEI_JISSEKI_LOT_UPG1 "
     + re.search(r"CHECK \(MAE_BUTSURI_JOUTAI_KBN IN \(.*?\)\)", schema_sql()).group(0) + ";\n"),
    # 復帰先でないステップでリワークを終えた完了の取消（DESIGN_NOTES 207）。移行前の行は空で、復帰先＝その実績のステップ
    ("t_koutei_jisseki", "mae_fukkisaki_koutei_group_step_id",
     column_ddl("T_KOUTEI_JISSEKI", "MAE_FUKKISAKI_KOUTEI_GROUP_STEP_ID")),
    # 検査規格・作業標準の版の状態（DESIGN_NOTES 220）。品目×工程の最新の版を承認済、それより古い版を廃止にする
    # 同じ版で足した、製造指示の進み具合「良品なし」（DESIGN_NOTES 218）の M_CODE の行もここで足す
    ("m_kensa_kikaku", "joutai_kbn", han_joutai_sql("M_KENSA_KIKAKU") + code_sql("SEIZOU_SHINCHOKU")),
    ("m_sagyou_hyoujun", "joutai_kbn", han_joutai_sql("M_SAGYOU_HYOUJUN")),
    # 出荷・受入・移動・分割統合の取消（DESIGN_NOTES 222〜226）。取消の前に戻す値（出荷前・出発前の状態と場所）、受入の状態、
    # 取消の理由。移行前の出荷・出発は前の値が無く、取消では今の工程の位置から決める。受入は受入済。ロット対応の論理削除の
    # ガードは受入の取消を通すよう作り直す
    ("t_ukeire", "joutai_kbn", column_ddl("T_UKEIRE", "JOUTAI_KBN") + column_ddl("T_UKEIRE", "TORIKESHI_RIYUU")
     + upg_check_sql("T_UKEIRE", "JOUTAI_KBN", "CK_T_UKEIRE_UPG1") + code_sql("T_UKEIRE.JOUTAI_KBN") + guard_sql()),
    ("t_shukka", "torikeshi_riyuu", column_ddl("T_SHUKKA", "TORIKESHI_RIYUU") + column_ddl("T_SHUKKA", "MOTO_SHUKKA_ID")),
    ("t_shukka_meisai", "mae_butsuri_joutai_kbn", column_ddl("T_SHUKKA_MEISAI", "MAE_BUTSURI_JOUTAI_KBN")
     + column_ddl("T_SHUKKA_MEISAI", "MAE_KOUTEI_JOUTAI_KBN")
     + upg_check_sql("T_SHUKKA_MEISAI", "MAE_BUTSURI_JOUTAI_KBN", "CK_T_SHUKKA_MEISAI_UPG1")
     + upg_check_sql("T_SHUKKA_MEISAI", "MAE_KOUTEI_JOUTAI_KBN", "CK_T_SHUKKA_MEISAI_UPG2")),
    ("t_idou_denpyou", "mae_butsuri_joutai_kbn", column_ddl("T_IDOU_DENPYOU", "MAE_BUTSURI_JOUTAI_KBN")
     + column_ddl("T_IDOU_DENPYOU", "MAE_HOKAN_BASHO_ID") + column_ddl("T_IDOU_DENPYOU", "TORIKESHI_RIYUU")
     + upg_check_sql("T_IDOU_DENPYOU", "MAE_BUTSURI_JOUTAI_KBN", "CK_T_IDOU_DENPYOU_UPG1")),
    ("t_lot_henkan", "torikeshi_riyuu", column_ddl("T_LOT_HENKAN", "TORIKESHI_RIYUU")),
]


# 区分値を足した CHECK 制約（schema.sql と同じ定義）。(制約名, 足した値, SQL)。制約の定義にその値が無ければ流す。
# 区分値は codes.py が正本。値を足して schema.sql を作り直したら、既存の DB 向けにここにも足す。
CHECK_UPGRADES = [
    # 工程遷移履歴の事象「次の製品へ引継ぎ」（DESIGN_NOTES 93）
    ("ck_t_lot_koutei_rireki_1", "HIKITSUGI", """
ALTER TABLE T_LOT_KOUTEI_RIREKI DROP CONSTRAINT CK_T_LOT_KOUTEI_RIREKI_1;
ALTER TABLE T_LOT_KOUTEI_RIREKI ADD CONSTRAINT CK_T_LOT_KOUTEI_RIREKI_1 CHECK (JISHOU_KBN IN ('ARRIVE', 'START', 'COMPLETE', 'REWORK', 'RETURN', 'SKIP', 'CANCEL', 'HIKITSUGI'));
INSERT INTO M_CODE (CODE_SHUBETSU, CODE, HYOUJI_MEI_JA, HYOUJI_MEI_EN, HYOUJI_JUN)
SELECT 'JISHOU_KBN', 'HIKITSUGI', '次の製品へ引継ぎ', 'Hand over', 80
WHERE NOT EXISTS (SELECT 1 FROM M_CODE m WHERE m.CODE_SHUBETSU = 'JISHOU_KBN' AND m.CODE = 'HIKITSUGI' AND m.SAKUJO_FLG = 0);
"""),
    # アラートの対象「納期遅れ・引当不足・引当の自動解除」（DESIGN_NOTES 127）
    ("ck_m_alert_rule_1", "HIKIATE_KAIJO", check_sql("M_ALERT_RULE", "TAISHOU_KBN") + code_sql("M_ALERT_RULE.TAISHOU_KBN")),
    # アラートの対象「製造指示の遅れ」（DESIGN_NOTES 166）
    ("ck_m_alert_rule_1", "SEIZOU_OKURE", check_sql("M_ALERT_RULE", "TAISHOU_KBN") + code_sql("M_ALERT_RULE.TAISHOU_KBN")),
    # アラートの対象「使用期限切れ・使用期限間近」（DESIGN_NOTES 174）
    ("ck_m_alert_rule_1", "KIGEN_MAJIKA", check_sql("M_ALERT_RULE", "TAISHOU_KBN") + code_sql("M_ALERT_RULE.TAISHOU_KBN")),
    # アラートの対象「装置の長い停止」（DESIGN_NOTES 183）
    ("ck_m_alert_rule_1", "SOUCHI_TEISHI", check_sql("M_ALERT_RULE", "TAISHOU_KBN") + code_sql("M_ALERT_RULE.TAISHOU_KBN")),
    # アラートの対象「かんばんの在庫切れ」（DESIGN_NOTES 194）
    ("ck_m_alert_rule_1", "KANBAN_KIRE", check_sql("M_ALERT_RULE", "TAISHOU_KBN") + code_sql("M_ALERT_RULE.TAISHOU_KBN")),
    # 受払の発生元「出荷の取消・受入の取消」（DESIGN_NOTES 222）
    ("ck_t_lot_ukeharai_2", "UKEIRE_TORIKESHI", check_sql("T_LOT_UKEHARAI", "HASSEIMOTO_SHUBETSU_KBN")
     + code_sql("HASSEIMOTO_SHUBETSU_KBN")),
]


# 後から足した、行の組み合わせの CHECK 制約（schema.sql と同じ名前・定義）。(表, [制約名])。無ければ足す。
# 前の版の DB に条件を満たさない行が残っていても起動できるように、NOT VALID で足してから確かめる（VALIDATE）。
# 確かめられなければ NOT VALID のまま残す：残った行はそのままで、以後の登録・更新（残った行の更新を含む）には効く。
# 残った行は kanri.lot_joutai_tenken で見つかる。起動のたびに確かめ直し、行が直っていれば有効にする。
ROW_CHECK_UPGRADES = [
    # ロットの状態の組み合わせ（DESIGN_NOTES 227。services/_lot_joutai.JOUKEN）
    ("T_LOT", [f"CK_T_LOT_{i}" for i in range(8, 16)]),
]


def table_check_defs(table: str) -> dict[str, str]:
    """schema.sql にある表の CHECK 制約 {制約名: 'CHECK (…)'}。"""
    m = re.search(rf"^CREATE TABLE {table} \(.*?\n\);", schema_sql(), re.S | re.M)
    if not m:
        raise ValueError(f"schema.sql に {table} がありません")
    return {c.group(1): c.group(2) for c in (re.match(r"^  CONSTRAINT (\w+) (CHECK .*?),?$", ln)
                                             for ln in m.group(0).splitlines()) if c}


async def row_checks(db: Database) -> list[str]:
    """ROW_CHECK_UPGRADES のうち、無い制約を NOT VALID で足し、まだ確かめていない制約を確かめる（VALIDATE）。
    足した制約を '制約名'（行が残って確かめられなかったものは '制約名(NOT VALID)'）の list で返す。"""
    from .base import DatabaseError
    done = []
    for table, names in ROW_CHECK_UPGRADES:
        defs = table_check_defs(table)
        for name in names:
            r = await db.query("SELECT convalidated FROM pg_constraint WHERE lower(conname) = $1", [name.lower()])
            if r and r[0]["convalidated"]:
                continue
            if not r:
                async with db.transaction():
                    await db.exec_script(f"ALTER TABLE {table} ADD CONSTRAINT {name} {defs[name]} NOT VALID;")
            try:
                async with db.transaction():
                    await db.exec_script(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name};")
                ok = True
            except DatabaseError:
                ok = False   # 条件を満たさない行が残っている（NOT VALID のまま）
            if not r:
                done.append(name if ok else f"{name}(NOT VALID)")
    return done


async def upgrade(db: Database) -> list[str]:
    """適用済みの DB に、UPGRADES のうちまだ無い列・表を足し、CHECK_UPGRADES のうちまだ値の無い制約を作り直し、
    ROW_CHECK_UPGRADES のうち無い制約を足す。足したものを 'テーブル.列'（制約は '制約名:値'、行の組み合わせの制約は
    '制約名'。前の版の行が条件を満たさず確かめられなかったものは '制約名(NOT VALID)'）の list で返す。"""
    done = []
    for name, value, sql in CHECK_UPGRADES:
        r = await db.query("SELECT pg_get_constraintdef(oid) AS d FROM pg_constraint WHERE lower(conname) = $1", [name])
        if not r or f"'{value}'" in (r[0]["d"] or ""):
            continue
        async with db.transaction():
            await db.exec_script(sql)
        done.append(f"{name}:{value}")
    for table, column, sql, *after in UPGRADES:
        r = await db.query("SELECT count(*) AS n FROM information_schema.columns WHERE table_schema = 'public' "
                           "AND table_name = $1 AND column_name = $2", [table, column])
        if r and r[0]["n"]:
            continue
        async with db.transaction():
            await db.exec_script(sql)
            for fn in after:
                await fn(db)
        done.append(f"{table}.{column}")
    done += await row_checks(db)
    if await ensure_kansa(db):
        done.append("T_KANSA_LOG(trigger)")
    return done


async def ensure_schema(db: Database, with_seed: bool = True, kyou: date | None = None) -> bool:
    """スキーマ未適用なら schema.sql とサンプルデータ（kyou を渡せば今日に合わせてずらす）を流す。適用したら True。"""
    if await is_applied(db):
        await upgrade(db)
        return False
    await apply_schema(db, with_seed, kyou=kyou)
    return True


async def reset_all(db: Database, with_seed: bool = True, kyou: date | None = None) -> int:
    """全消去して再投入する（public スキーマを作り直す）。kyou を渡せばサンプルを今日に合わせてずらす。ずらした週数を返す。"""
    await db.exec_script("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public; SET TIME ZONE 'UTC';")
    return await apply_schema(db, with_seed, kyou=kyou)
