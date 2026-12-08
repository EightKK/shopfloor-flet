"""src/genpin/services/ の公開関数（先頭が _ でない async 関数）の引数と docstring から docs/SERVICE_API.md を作る。

使い方: python3 tools/gen_service_api.py
"""
from __future__ import annotations

import importlib
import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

MODULES = ["genpinhyo", "koutei_jisseki", "hinshitsu", "lot_henkan", "zaiko", "ukeharai", "idou", "souko", "juchu", "seizou_shiji", "souchi", "kanban", "genka", "genka_keisan", "hoshu", "kousei", "kanri", "kengen", "trace", "master", "torikomi"]

HEADER = """# サービス API 一覧（画面から呼ぶ関数）

tools/gen_service_api.py が src/genpin/services/ の docstring から生成する。手で直さず、docstring を直して作り直すこと。

## 共通の約束
- すべて `async`。第1引数は `db`（`genpin.db.base.Database` の実装）。登録・更新をする関数は第2引数に `user`（ログイン中の利用者コード＝M_USER.LOGIN_ID）を取り、共通列の登録者・更新者に入れる。登録処理・更新処理には `KOUTEI_JISSEKI.KAISHI` のようなサービス関数の識別子が入る。
- 戻り値は dict または dict の list。キーは小文字の列名か、各関数の説明にある名前。値の型は docs/ARCHITECTURE.md §4（BIGINT→int、NUMERIC→Decimal、日時→ISO 8601 の UTC 文字列、日付→'YYYY-MM-DD'）。
- 数量の引数は Decimal・int・文字列のどれでもよい（内部で Decimal にする。float は使わない）。
- 業務エラーは `genpin.services.errors.GyoumuError`（属性 code・message・msg_no・level・detail、`to_dict()`）。message はそのまま画面に出せる日本語。msg_no は工程実績入力画面 第3版 06章のメッセージ一覧の No（06章に無いものは None）。level は 'ERROR'（赤・止める）か 'WARN'（橙・続けられる）。
- 区分値は英大文字コード。表示名は `genpin.schema.codes.label(コード種別, コード)`（DB を引かない）か `master.code_list(db, コード種別)`。列ごとのコード種別は `codes.COLUMN_CODES`。
- 複数表を更新する関数は内部で1トランザクション（`async with db.transaction()`）。失敗したら何も残らない。

## エラーコード一覧
| コード | 06章 No | 強さ | 文言（{ } は detail の値） |
|---|---|---|---|
"""


def main():
    from genpin.services.errors import MESSAGES
    out = [HEADER]
    for code, spec in MESSAGES.items():
        out.append(f"| {code} | {spec.get('no') or ''} | {spec.get('level', 'ERROR')} | {spec['text']} |\n")
    for name in MODULES:
        mod = importlib.import_module(f"genpin.services.{name}")
        out.append(f"\n## {name}.py\n\n{(mod.__doc__ or '').strip()}\n")
        for fname, fn in inspect.getmembers(mod, inspect.iscoroutinefunction):
            if fname.startswith("_") or fn.__module__ != mod.__name__ or fname in getattr(mod, "_INTERNAL", ()):
                continue
            sig = str(inspect.signature(fn)).replace("'", "")
            doc = inspect.getdoc(fn) or ""
            out.append(f"\n### `{name}.{fname}{sig}`\n\n```text\n{doc}\n```\n")
    p = ROOT / "docs" / "SERVICE_API.md"
    p.write_text("".join(out), encoding="utf-8", newline="\n")   # Windows でも LF（CRLF にすると全行が差分になる）
    print(f"wrote {p}")


if __name__ == "__main__":
    main()
