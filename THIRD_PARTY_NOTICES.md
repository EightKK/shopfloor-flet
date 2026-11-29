# 第三者のソフトウェア（同梱物）とライセンス

配信物（ビルドした `dist/`）と、ビルドの入力（`tools/fetch_vendor.sh` が取得する `vendor/`。git 管理外）に含まれる第三者のソフトウェアの一覧です。
版とライセンスは、各パッケージに同梱されているメタデータ・ライセンスファイルで確認しました（2026-11-28）。同梱物から確認できなかったものは「要確認」と書いています。

## 一覧

| 名称 | 版 | ライセンス | 確認した根拠（同梱物） | 配信物の中の場所 |
|---|---|---|---|---|
| Flet（Python パッケージ） | 1.1.4 | Apache-2.0 | flet-1.1.4 の wheel の METADATA（License-Expression: Apache-2.0）。ライセンス本文は wheel に含まれない | app.tar.gz の `__pypackages__/flet` |
| Flet の Web クライアント（flet-web。Flutter で作られた main.dart.js ほか） | flet-web 1.1.4（flet_client 1.1.0） | Apache-2.0（flet-web の METADATA）。中に含まれる Flutter・Dart の各パッケージとエンジン（Skia／CanvasKit、HarfBuzz、ICU など 300 余り）のライセンスは assets/NOTICES に列挙されている | flet-web の METADATA、`assets/NOTICES`（flet-web に同梱。Flutter が生成） | main.dart.js、flutter.js、flutter_bootstrap.js、canvaskit/、assets/（NOTICES、fonts、packages、shaders）、icons/、python.js、python-worker.js |
| Pyodide | 314.0.7 | MPL-2.0 | flet-web に同梱の `pyodide/package.json`（"license": "MPL-2.0"）。本文は Pyodide 314.0.7 の LICENSE を licenses/Pyodide-MPL-2.0.txt に置いた | pyodide/（pyodide.mjs、pyodide.asm.mjs、pyodide.asm.wasm、pyodide-lock.json） |
| CPython 標準ライブラリ（Pyodide 内の Python 3.14.2） | 3.14.2 | PSF License（Python Software Foundation License Version 2） | pyodide-lock.json の info（python 3.14.2）。本文は CPython v3.14.2 の LICENSE を licenses/CPython-PSF-LICENSE.txt に置いた | pyodide/python_stdlib.zip、pyodide.asm.wasm |
| msgpack（Python、Pyodide 用ビルド） | 1.1.2 | Apache-2.0 | wheel の METADATA（License-Expression: Apache-2.0）と同梱の COPYING | pyodide/msgpack-1.1.2-cp314-cp314-pyemscripten_2026_0_wasm32.whl |
| repath | 0.9.0 | MIT | wheel の METADATA（License: MIT）と同梱の LICENSE | app.tar.gz の `__pypackages__/repath.py` |
| six | 1.17.0 | MIT | wheel の METADATA（License: MIT）と同梱の LICENSE | app.tar.gz の `__pypackages__/six.py` |
| PGlite（@electric-sql/pglite） | 0.6.0 | Apache-2.0（package.json の "license"）。README には「Apache License 2.0 と PostgreSQL License のデュアルライセンス」とある | node_modules/@electric-sql/pglite の package.json・LICENSE（Apache-2.0 の本文）・README.md | genpin_db/pglite/ |
| PostgreSQL（PGlite に組み込み） | 19.0（PGlite 0.6.0 の版表示） | PostgreSQL License（PGlite の README の記載による）。本文は PGlite のリポジトリの POSTGRES-LICENSE を licenses/PostgreSQL-LICENSE.txt に置いた | PGlite の README.md | genpin_db/pglite/（pglite.wasm、pglite.data、initdb.wasm） |
| Noto Sans JP（Regular、SubsetOTF） | Version 2.004 | SIL Open Font License 1.1 | vendor/fonts/LICENSE（OFL 1.1 の本文）、フォント内の name テーブル（版・ライセンス） | assets/fonts/NotoSansJP-Regular.otf、assets/fonts/NotoSansJP-LICENSE.txt |
| Noto Sans JP（Bold、SubsetOTF） | Version 2.004（Regular と同じ取得元） | SIL Open Font License 1.1 | vendor/fonts/LICENSE | vendor/ のみ（既定のビルドでは配信物に入らない。`--font-bold` で入る） |
| python-build の manifest（flet publish が Python の版の対応に使う JSON） | 20261027 | 要確認（ファイルにライセンスの記載が無い） | vendor/flet/manifest-20261027.json（取得元：flet-dev/python-build の Release 20261027） | vendor/ のみ（配信物には入らない） |

## ライセンス本文の置き場所

- 配信物の `licenses/`（ビルドで tools/build_web.py が置く）：PGlite の LICENSE（Apache-2.0 本文。Flet・flet-web・msgpack の Apache-2.0 も同じ本文）、msgpack の COPYING、repath・six の LICENSE、Noto Sans JP の OFL 1.1、この文書の写し（THIRD_PARTY_NOTICES.txt）。
- 配信物の `assets/NOTICES`：Flutter の Web クライアントに含まれるパッケージのライセンス（flet-web に同梱のものをそのまま置いている）。
- 配信物の `assets/fonts/NotoSansJP-LICENSE.txt`：Noto Sans JP の OFL 1.1。
- 配信物の `licenses/` にはさらに、同梱物に本文が無い MPL-2.0（Pyodide）・PostgreSQL License・PSF License（CPython）の本文と、このアプリの LICENSE（MIT）を置いています（ソースの licenses/ と LICENSE から tools/build_web.py が写す）。

## ビルド・テストだけで使うもの（配信物に入らない）

| 名称 | 版 | ライセンス | 根拠 |
|---|---|---|---|
| flet-cli | 1.1.4 | 要確認（この文書では確かめていない） | pip で入れたもの |
| Node.js | 22 | 要確認（この文書では確かめていない） | テスト用 DB の実行 |
| pytest・pytest-asyncio・playwright・Google Chrome for Testing | 9.0.3・1.4.1・1.63・153 | 要確認（この文書では確かめていない） | テスト・画面の確認 |
| design-system-skills の smarthr-design-system（エージェント用スキル。SKILL.md・DESIGN.md） | コミット 6195a0e（2026-03-26） | MIT（Copyright (c) 2026 Hidekatsu Izuno） | 同梱の .claude/skills/smarthr-design-system/LICENSE。取得元 github.com/hidekatsu-izuno/design-system-skills。開発の手引きで、配信物には入らない。SmartHR風テーマの色は smarthr-ui（kufu/smarthr-ui）の公開トークンの値を参照しただけで、コード・ロゴ・フォントは含まない |
| SAP/ai-skills-library の sap-fiori-guidelines（エージェント用スキル。SKILL.md・references/ の一部） | コミット 34999d1（2026-11-20。SAP Fiori Design Guidelines v1.145 から作られたもの） | Apache-2.0（Copyright 2026 SAP SE or an SAP affiliate company and ai-skills-library contributors） | 同梱の .claude/skills/sap-fiori-design/LICENSE（上流の LICENSES/Apache-2.0.txt）。取得元 github.com/SAP/ai-skills-library。SKILL.md はこのリポジトリで書き換え（変更点は SKILL.md の冒頭に記載）、references/ の 13 ファイルは改変なし。開発の手引きで、配信物には入らない |
| @sap-theming/theming-base-content（SAP Horizon テーマのトークン） | 11.36.5 | Apache-2.0（package.json の "license"） | SAP Fiori風テーマの色・角丸・影の値（`theme.FIORI`）を content/Base/baseLib/sap_horizon/css_variables.css から参照しただけで、ファイル・コード・フォント（72）・アイコン・ロゴは含まない。SAP・SAP Fiori は SAP SE の商標で、このアプリは SAP と関係が無い |

## このアプリ自体

src/、tools/、tests/、docs/、assets/docs/ はこのプロジェクトで作ったもので、MIT License です（リポジトリ直下の LICENSE）。
