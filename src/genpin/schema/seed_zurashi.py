"""サンプルデータの日付を「今日」に合わせてずらす（DESIGN_NOTES 206〜）。

seed.sql（seed.py を 2026年11月の時刻で流した結果）の文字列を、流す直前に一様に書き換える。表ごとに UPDATE するのではなく
SQL の文字の中の日付をすべて同じ規則で置き換えるので、伝票番号・連携データの中身・監査ログの変更内容に埋まった日付も
同じだけずれ、どこも食い違わない。標準ライブラリ（re・datetime）だけで動く（Pyodide）。

ずらす量は整数の週（曜日を保ち、拠点カレンダーの非稼働日・標準LT の稼働日計算を変えない）：
    週数 = floor((今日 − 基準日 seed.KIJUN_BI) / 7日)。0 以下ならずらさない。

置き換えの規則（d = 7 × 週数 日）
- ISO の日付・日時 'YYYY-MM-DD'・'YYYY-MM-DDThh:mm:ss…'（年 2000〜2099、前後が数字・英字・'-' でないもの）：日付の部分に d 日
  を足す（時刻・時差の部分はそのまま。日時は UTC か拠点の現地時刻なので、日を足すのは時刻を d 日進めるのと同じ）
- 伝票番号 {種別2文字}-{拠点}-{YYMMDD}-{連番}（services/_common.next_doc_no）：YYMMDD に d 日を足す
- 会計の連携 ACC-{拠点}-{YYYYMMDD}（と訂正版 -R2…。services/kanri.renkei_sakusei）：YYYYMMDD に d 日を足す
- 年月 'YYYY-MM'（SQL の文字列の値そのものが年月のもの＝月次締めの年月）：月の数だけずらす。月の数は
  「履歴の最初の日 seed.RIREKI_SAISHO_BI の月」から「その日を d 日ずらした日の月」まで。締めた月は「ずらした後の最初の受払の
  月の前月」になり、締めた月の後に履歴が始まる（DESIGN_NOTES 208）
変えないもの：現品票番号（JP1-0004790455）・品目コード・顧客注文番号（C5001-PO-7701）・外部の伝票番号（SO-26-1140・
PO-26-11-0101・B-1119-2）・仕入先ロット番号（MK-2611-001）・変更依頼番号（CR-2026-0012）・数量など（上の形に当たらない）。
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from genpin.schema.seed import KIJUN_BI, MASTER_NICHIJI, RIREKI_SAISHO_BI

JST = timezone(timedelta(hours=9))

# 1つの正規表現で4つの形を拾う（左から順に試す。順番が大事：会計の連携・伝票番号を ISO の日付より先に見る）
_PAT = re.compile(
    r"(?P<acc>ACC-[A-Z0-9]+-)(?P<acc_d>20\d{6})(?!\d)"
    r"|(?<![A-Za-z0-9])(?P<doc>[A-Z]{2}-[A-Z0-9]+-)(?P<doc_d>\d{6})(?P<doc_s>-\d{4,})(?!\d)"
    r"|(?<![A-Za-z0-9-])(?P<iso>20\d\d-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01]))(?![\d])"
    r"|'(?P<ym>20\d\d-(?:0[1-9]|1[0-2]))'"
)


def kyou_jst(now: datetime | None = None) -> date:
    """ずらす量を決める「今日」（法人A の基準タイムゾーン＝日本の暦日）。now を省くと実際の今。"""
    return (now or datetime.now(timezone.utc)).astimezone(JST).date()


def shuusuu(kyou: date | None) -> int:
    """ずらす週数＝floor((今日 − 基準日) / 7日)。kyou が None か、基準日から7日未満なら 0（ずらさない）。"""
    if kyou is None:
        return 0
    return max(0, (kyou - KIJUN_BI).days // 7)


def _tsuki_sa(shuu: int) -> int:
    a = RIREKI_SAISHO_BI
    b = a + timedelta(days=7 * shuu)
    return (b.year - a.year) * 12 + (b.month - a.month)


def zurasu_hizuke(s: str, shuu: int) -> str:
    """'YYYY-MM-DD'（後ろに時刻が続いてもよい）の日付の部分を 7×shuu 日ずらす。"""
    d = date.fromisoformat(s[:10]) + timedelta(days=7 * shuu)
    return d.isoformat() + s[10:]


def zurasu_nengetsu(ym: str, shuu: int) -> str:
    """年月 'YYYY-MM' を月次締めの規則でずらす（履歴の最初の日の月がずれる月の数だけ）。"""
    y, m = int(ym[:4]), int(ym[5:7])
    n = y * 12 + (m - 1) + _tsuki_sa(shuu)
    return f"{n // 12:04d}-{n % 12 + 1:02d}"


def zurashi_sql(sql: str, shuu: int) -> str:
    """seed.sql の文字列の日付を shuu 週ずらす（上の規則）。shuu が 0 以下ならそのまま返す。"""
    if shuu <= 0:
        return sql
    delta = timedelta(days=7 * shuu)
    tsuki = _tsuki_sa(shuu)
    cache: dict[str, str] = {}

    def iso(s: str) -> str:
        r = cache.get(s)
        if r is None:
            r = cache[s] = (date.fromisoformat(s) + delta).isoformat()
        return r

    def rep(m: re.Match) -> str:
        if m.group("iso"):
            return iso(m.group("iso"))
        if m.group("doc"):
            d = m.group("doc_d")
            x = iso(f"20{d[:2]}-{d[2:4]}-{d[4:]}")
            return f"{m.group('doc')}{x[2:4]}{x[5:7]}{x[8:10]}{m.group('doc_s')}"
        if m.group("acc"):
            d = m.group("acc_d")
            return m.group("acc") + iso(f"{d[:4]}-{d[4:6]}-{d[6:]}").replace("-", "")
        y, mo = int(m.group("ym")[:4]), int(m.group("ym")[5:7])
        n = y * 12 + (mo - 1) + tsuki
        return f"'{n // 12:04d}-{n % 12 + 1:02d}'"

    return _PAT.sub(rep, sql)


def zurasu(s: str, shuu: int) -> str:
    """任意の文字列（伝票番号・日付・メッセージID など）に seed.sql と同じ変換を掛ける（ブラウザ確認のシナリオ・テスト用）。
    年月だけの文字列は 'YYYY-MM' をそのまま渡せば月次締めの規則でずらす。"""
    if re.fullmatch(r"20\d\d-(?:0[1-9]|1[0-2])", s):
        return zurasu_nengetsu(s, shuu) if shuu > 0 else s
    return zurashi_sql(s, shuu)


def zurasu_nichiji(t: datetime, shuu: int) -> datetime:
    """日時を 7×shuu 日進める（テストで「基準日＋N 週」の時計を作る）。"""
    return t + timedelta(days=7 * max(0, shuu))


def master_nichiji_utc() -> str:
    """マスタの登録日時（ずらす前、UTC の ISO）。"""
    return MASTER_NICHIJI.astimezone(timezone.utc).isoformat()
