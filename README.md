# shopfloor-flet — 現品・工程実績管理（試作・要件確認用）

**Live demo: https://eightkk.github.io/shopfloor-flet/**

現品票（ロットに付けるラベル）を中心に、製造指示（何をいつまでにいくつ作るか）、現品票の発行、工程実績の入力、ロットの分割・統合、在庫照会、移動・出荷・受入、トレース（系譜）照会、受注のロット引当と出荷、受払表（数量・金額）と月次締めを **ブラウザだけで** 試せるアプリです。Python の [Flet](https://flet.dev) 1.1.4 で画面を作り、静的サイトとして出力します（Python はブラウザ内の Pyodide で動き、DB は [PGlite](https://pglite.dev)＝WebAssembly 版 PostgreSQL を IndexedDB に保存）。サーバーは不要で、実行時に CDN 等の外部へも取りに行きません。

> **English.** A prototype shop-floor production tracking app (manufacturing orders, lot labels, process results, lot split/merge, inventory, sales orders with lot allocation, shipping, stock ledger with moving-average costing and monthly closing, traceability) built with Flet 1.1.4 and exported as a fully static site: Python runs in the browser on Pyodide, and the database is PGlite persisted in IndexedDB. No server, no CDN at run time. The UI and docs are in Japanese. Sample data loads on first start, and your data stays in your own browser.

![工程実績入力](docs/screenshots/04_koutei_jisseki_open.png)

## できること

| 画面 | 内容 |
|---|---|
| ホーム | 拠点の状況、業務の流れ（段階ごとの入口と待ちの件数） |
| 製造指示 | 何を・どこで・いつまでに・いくつ作るかの登録（受注明細からも）、現品票の発行と在庫の中間品の引継ぎを指示に充てる（着手）と上限、進み具合（ロットから数える・自動で完了）、納期遅れ・遅れ見込み・着手遅れの警告。計画・所要量・負荷・日程の計算はしない |
| かんばん | 拠点×品目ごとの枚数・収容数で中間品・製品の在庫を回す生産指示かんばん（現品票1枚＝1枚）。在庫・仕掛・補充待ちの枚数をロットから数え、補充待ちの分だけ現品票を発行。在庫切れは作業リストで急ぎと同じ順位・アラート |
| 現品票発行・工程実績入力・分割・統合 | 現場端末の画面。スキャン、着手時の検証、装置・作業者・部材の照合、中断・再開、不良、完了 |
| 品質・訂正 | 不適合の起票と処置（リワーク・特別採用・廃棄）、保留の解除、検査記録（出荷前検査も）、使用期限の変更（理由と履歴）、完了の取消 |
| 設備 | 装置の状態（稼働・停止・保全中）を理由つきで切り替え、履歴に残す。工程実績の中断（装置異常）で停止・再開で稼働に戻す。停止・保全の時間と回数・平均復旧時間・理由別の集計（暦時間。稼働率・OEE は出さない）、長い停止のアラート |
| 在庫照会・移動・出荷・受入・倉庫 | 5つの見方の在庫（引当済・引当可能の数も、製造日・使用期限と期限切れ・間近・出荷前検査未了の札）と受払表（拠点×工程×品目。金額は受入単価と工数×賃率からの総平均、月次締め）、法人内移動・外注支給・法人間出荷・受入（受入単価・製造日・使用期限）、出荷のピッキング（期限の早い順の配分、期限切れ・出荷前検査未了は出さない）、棚卸 |
| 受注 | 受注の登録・CSV 取込、出荷拠点の在庫ロットへの引当・再引当、出荷準備→倉庫のピッキング→出荷確定、分納、引当の自動解除、納期遅れ・引当不足の警告 |
| トレース照会 | 前方・後方の系譜図、影響ロットの一括保留 |
| マスタ参照・製品構成・マスタ保守 | 品目・工程・製品BOP・組織・仕入単価・賃率・販売単価、BOM／BOP の木、版の管理、Excel・CSV の一括取込 |
| 設計情報 | システム概要、機能一覧、用語集、BPMN の業務フロー（受注〜出荷、受払表・原価・月次締め、製造指示・かんばん、使用期限・出荷前検査・装置の停止を含む7つ）、概念データモデル、ER 図 |
| 管理・設定 | 監査ログ、連携（模擬）、カレンダー、権限、エクスポート・インポート・初期化 |

どの画面も、上部バーの「使い方」で目的と手順を見られます。サンプルデータ（法人A 日本・法人B タイ）は初回起動時に自動で入ります。サンプルの日付は開いた日に合わせて週単位でずらして入れる
ので、いつ開いても「直近2週間ほどの履歴」に見えます（入れた後は実際の時間で古くなります。設定の「初期化」で入れ直せば今日に合います）。

## 動かす

```bash
tools/fetch_vendor.sh            # 一度だけ：ビルドの入力（vendor/・node_modules/）をそろえる
python tools/build_web.py        # → dist/
python -m http.server -d dist 8000   # → http://127.0.0.1:8000/
```

Windows では `start.bat`（初回は環境作成とビルドも行う）／`stop.bat`。`file://` で直接開いても動きません。テストは `npm ci && pip install -r requirements-dev.txt && python -m pytest`。

## 主な制約

- データはブラウザ（オリジン）ごとで、端末間で共有しません。残したいデータは設定画面でエクスポートしてください。
- 確認したブラウザは Chrome だけです。配信物は約 75 MB で、初回起動に十数秒かかります。
- 認証、ラベルの実際の印刷、外部システムとの実際の連携（送るデータは作るが送信は模擬、受信の処理は無い）、会計の仕訳・請求・消費税はありません。
- 位置づけは基幹システム（ERP）の下の MES です。受注と引当・製造指示の手登録・受払の金額と月次締めは、上位の ERP が無い工場向けの簡易機能です（[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) §10）。
- 受払表・原価は開くたびに最後の月次締めを起点に計算します（締めていない月が続くと重くなります）。

詳細は [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) §8。本番で使う仕組みにするときの前提（サーバDB・認証と権限・競合制御と採番・ラベルとスキャナ・非機能）は [docs/PRODUCTION_READINESS.md](docs/PRODUCTION_READINESS.md)。

## ドキュメント

| 文書 | 内容 |
|---|---|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | 構成、層、DB 契約と値の型、既知の制約、Flet 静的出力の制約、システム境界と連携一覧 |
| [UI_GUIDELINES.md](docs/UI_GUIDELINES.md) | 画面の作り方・見た目・案内の出し方 |
| [DEVELOPMENT.md](docs/DEVELOPMENT.md) | ビルド、テスト、画面の確認、生成物の作り直し |
| [DEPLOY.md](docs/DEPLOY.md) | GitHub Pages・Amazon S3 への配置 |
| [DATA_MODEL.md](docs/DATA_MODEL.md)・[DIAGRAMS.md](docs/DIAGRAMS.md) | 表・列の定義と図の正本（スキーマと図はここから生成） |
| [SERVICE_API.md](docs/SERVICE_API.md) | 業務ロジックの関数一覧（生成物） |
| [DESIGN_NOTES.md](docs/DESIGN_NOTES.md) | 設計書に無く実装で補った判断 |
| [PRODUCTION_READINESS.md](docs/PRODUCTION_READINESS.md) | 本番化の前提（決めること・作り直すこと・順番） |

## ライセンス

[MIT License](LICENSE)。配信物に同梱する第三者のソフトウェア（Flet、Pyodide、PGlite、Noto Sans JP ほか）は [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
