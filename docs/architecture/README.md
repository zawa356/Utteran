# Architecture documents — where to start

追補（2026-12-16 JST、0.1.75）。[束H H3＋H4 UI/UX・保守・CI](program/h3-h4-ux-maintenance.md)。

追補（2026-12-04 JST、0.1.74開発候補）。[束H H2-A 診断・ログ・実行制御](program/h2-diagnostics-reliability.md) に指摘対応、診断経路、検証と Windows Intel の引継ぎを集約。

> **2026-12-03 束Hの監査結果:** [H1監査報告](program/h1-audit-report.md)、[指摘台帳](program/h1-findings.md)、[H2〜H5計画](program/h1-remediation-plan.md)。候補 #103 のv1 runtimeはlayout v8。旧版のv7記述は導入当時の記録。工程の最新状態は [#105](https://github.com/zawa356/Utteran/issues/105)。

> **2026-12-01 最新入口:** [全体ロードマップ #17](https://github.com/zawa356/Utteran/issues/17) / [束H #105](https://github.com/zawa356/Utteran/issues/105) と [program roadmap](program/roadmap-2026-11-16.md)。main `f859a5d6345f4a824de5c43f6b8f1baa77688d78`（0.1.69、未リリース）と、最新実機検証対象の [Draft #103](https://github.com/zawa356/Utteran/pull/103) `0ba180a95d2763ef37f9eb9a6ed74a3e03132cb6`（0.1.73）を区別する。後者のコードレビュー・合成CIはPASS。2026-12-01実機は既存root・通常TEMP/TMPのSetup簡易試験/ready PASS、GUI実ジョブ/診断性 FAIL。実機受入中断。 下記の旧「現在地」・提出記録は当時の履歴。H1でコード/schema/承認仕様・未完了Issueと照合する。[Design Freeze](ui3/design-freeze.md)、[移植記録](ui3/design-freeze-port.md)、[Setup診断](ui3/setup-diagnostics.md) を参照。Windows native再出力は無効を維持。

追補（2026-11-30、0.1.72据え置き）。[#101 Setup診断](ui3/setup-diagnostics.md)。`GET /api/v1/setup-operations/{id}/report`（private、読取専用、`SetupFailureReport`をB8 schemaへ追加）と`<data root>/logs/setup`の有界・秘匿化ログ。DB layout・B9 diagnostics・stdoutプロトコルは不変。

追補（2026-11-26、0.1.72未リリース）。[束G Intel 優先マルチプロファイル推論](ui3/g-multiprofile.md)。開発専用 v1 の native IPC・offline 話者分離・B4 証拠と総合受入条件。

追補（2026-11-25、0.1.71未リリース）。[束F セットアップ・診断・検出](ui3/f-setup.md)。B8 の承認済み setup が B4 smoke 証拠を記録（`capability_smoke`）、`/api/v1/readiness-checks`・`/api/v1/setup-diagnostics` を追加。DB layout は不変。

追補（2026-11-25、0.1.70 未リリース）。[E-C2a Rust 共通安全ファイル操作基盤の ADR](ui3/e-c2a-rust-safe-fs.md)（#86 採用、§13 で #87 の Windows 再出力を組込み）。wheel は `uv.lock` に入れず build で同梱、`native.yml` は独立 gate。Windows VM 受入待ち。

追補（2026-11-25、0.1.69未リリース）。[`--next-ui-v1` 検証済みJSONからのASRなし再出力](ui3/e-c-reexport.md)。共通レンダラ、独立 private ストア `reexport-v1`、B5/B7 不変。Windows は BLOCKED、実機未受入。

追補（2026-11-24、0.1.68未リリース）。[`--next-ui-v1` 名前付き作業セットの自動保存・復元](ui3/e-b-worksets.md)。独立 private ストア `worksets-v1`、B5/B7 不変。Windows実機未受入。

追補（2026-11-19、0.1.61未リリース）。[`--next-ui-v1` Expert 結果・履歴](ui3/d3a-results-history.md)。既存B7/C2cに接続。Windows実機未受入。

追補（2026-11-19、0.1.60未リリース）: [D2-B Expertキュー操作](ui3/d2b-queue-actions.md)。B7既存契約へ接続、単一mutation gate、Draft PR。Windows実機は未受入。

更新: 2026-11-12 JST（UI-3 S5-A 新UIからv1単一ジョブ、開発版0.1.51・未リリース）

このディレクトリには **「現在の実装の正本」** と **「各Phaseの提出・検証記録（歴史資料）」** が混在する。
UI刷新（U0〜U3）やバックエンド変更を始める前に、まず次の正本を読むこと。

## 0.2.0 既定GUI（2026-12-20、スプリント2）

引数なしの`utteran-gui`はv1接続の新UIを製品用の起動経路で開く（owner決定、[#105 スプリント2](https://github.com/zawa356/Utteran/issues/105#issuecomment-7869244858)、[#145](https://github.com/zawa356/Utteran/pull/145)）。境界は[backend/README](backend/README.md)冒頭とAGENTS.mdの実行境界を正本とする。以下の「既定GUIは旧UIのまま」等の記述は0.2.0以前の記録。

## 現在地（2026-11-17、0.1.56・未リリース）

PR [#49](https://github.com/zawa356/Utteran/pull/49) → [#50](https://github.com/zawa356/Utteran/pull/50) → [#51](https://github.com/zawa356/Utteran/pull/51) → [#52](https://github.com/zawa356/Utteran/pull/52) → [#53](https://github.com/zawa356/Utteran/pull/53)の束A1/A2/C1/C2a/C2bを**main統合済み**。HEAD `c5af76726f913e4044f6e73492fee851c2acdd8c`、[main CI](https://github.com/zawa356/Utteran/actions/runs/44033681672)初回success。開発専用`--next-ui-v1`で原子的batch、論理ジョブのキュー/履歴、非表示/再表示、成果物の形式別照合を利用できる。**既定GUI・`--next-ui`・CLIは従来経路のまま**。

Windows差分は[UI-3 S5-B](ui3/s5b-multi-job-board.md#0-統合windows差分受入の確定記録2026-11-17)と[PR #53受入レビュー](https://github.com/zawa356/Utteran/pull/53#pullrequestreview-5934044093)で**CONDITIONAL**。W-01・日英案内・実CPUのhide/show同期はPASS、OS DPIとExplorer D&Dは[#22](https://github.com/zawa356/Utteran/issues/22)でBLOCKED。回復性の未実施は[#55](https://github.com/zawa356/Utteran/issues/55)、legacy E2E間欠失敗は[#45](https://github.com/zawa356/Utteran/issues/45)・[#54](https://github.com/zawa356/Utteran/issues/54)。削除機能C2cは**0.1.57でDraft PR**（[c2c設計](program/c2c-deletion-design.md)、layout v8、③履歴の墓標化のみ。**成果物削除は全環境で無効**（PR #58レビュー）、Windows実機未受入）、[#56](https://github.com/zawa356/Utteran/issues/56)。本節と下記の旧進捗節は作成当時の記録。

## 現在の実装の正本（current）

| 読む順 | 文書 | 内容 |
|---|---|---|
| 1 | [backend/README.md](backend/README.md) | 現在地、機能ごとの提供状況（実装済み/限定/未実装/実機未検証）、既知の制約 |
| 2 | [backend/components.md](backend/components.md) | 実コードのモジュール責務・依存境界・起動経路（Mermaid図） |
| 3 | [backend/interfaces.md](backend/interfaces.md) | `create_app()`の有効化条件、現行route一覧、DTO正本、状態遷移、Phase A OpenAPIとの差異 |
| 4 | [backend/persistence-recovery.md](backend/persistence-recovery.md) | SQLite layout v1〜v7、migration、backup/restore、排他・fencing・復旧、privacy |
| 5 | [backend/testing-and-operations.md](backend/testing-and-operations.md) | CIジョブの守備範囲、E2E、実機受入ゲート、障害時の確認手順 |
| — | [backend/engine-adapters.md](backend/engine-adapters.md) | エンジン宣言表と共通の実行契約（0.1.52）。エンジン／経路を開く手順 |
| — | [program/roadmap-2026-11-16.md](program/roadmap-2026-11-16.md) | 大規模開発プログラムのロードマップ・棚卸し・機能/証拠マトリクス、Windows受入指示書 |
| — | [backend/validation.md](backend/validation.md) | 作業開始時と完了時の実測証拠（CI run・commit・件数） |
| — | [backend/docs-audit.md](backend/docs-audit.md) | 既存文書の監査結果（updated / reviewed-no-change と理由） |

DTOとAPIの機械可読な正本は、コード（`src/utteran_contracts/`）と、CIで`--check`されるoffline schema
（[b1](b1/contracts.schema.json)、[b3](b3/worker.schema.json)、[b4](b4/capabilities.schema.json)、
[b5](b5/preview.schema.json)、[b6](b6/control.schema.json)、[b7](b7/jobs.schema.json)、
[b8](b8/setup.schema.json)、[b9](b9/events.schema.json)）である。

## UI刷新（UI-1 設計 → UI-2 基盤 → UI-3-0 画面設計）

- **UI-3 束D2-A（2026-11-19、`0.1.59`未リリース、Draft PR）**: [ui3/d2a-queue-page](ui3/d2a-queue-page.md)。`--next-ui-v1`のExpert「キュー」を既存`core.v1.board`に接続した読み取り専用ページ（論理ジョブの表＋詳細、検索・絞り込み・表示ソート）。legacyは未移行のまま。キュー操作はD2-B。Windows実機未受入。
- **UI-3 束D1（2026-11-19、`0.1.58`未リリース、Draft PR）**: [ui3/d1-shell-navigation](ui3/d1-shell-navigation.md)。`/next/`のシェルをNormal上部3導線／Expert管理sidebar 6項目に分離し、モード別に最後のページを保持。状態・API・3ペインは不変。D2〜D4は後続。Windows実機未受入。
- **UI-3 S5-B／束C2b（2026-11-16、`0.1.56`未リリース、Draft PR）**: [ui3/s5b](ui3/s5b-multi-job-board.md)。`--next-ui-v1`で複数ファイルの原子的な一括投入、`retry_of`連鎖を1行にした論理ジョブのキュー/履歴、非表示/再表示、成果物の読み取りビュー。機能接続であり、Design Freezeの画面構成は未達（同文書§5）。削除機能なし。Windows実機未受入。
- **UI-3 S5-A（2026-11-12、`0.1.51`未リリース、Draft PR）**: [ui3/s5a](ui3/s5a-v1-single-job.md)。`--next-ui-v1`に限り、Vueの単一入力を保存済みB5 Preset/Policy（revision凍結、初回は明示作成）→ B5 validation（画面と同じ有効設定のときだけ）→ B7 resolution → B7 durable job → `GET`の状態表示へ接続。サーバーが`/next/`に書く`utteran-api-mode` metaだけでモードを決め、v1では旧投入を呼ばない。結果不明は同key・同bodyの明示再照合のみ、queue `paused`は明示再開のみ、取消は協調的のみ。B5 storeの初回並行openの競合を修正。`--next-ui`・既定は不変。Windows WebView2実機・実モデルは未受入。
- **B4 ready/smoke（2026-11-12、`0.1.50`未リリース、Draft PR）**: [b4/smoke](b4/smoke.md)。開発専用の明示smoke入口（`python -m utteran_gui.capability_smoke`、専用markerのrootのみ・GUI稼働中は拒否）、profile内の単発子process、version付きprivate evidence（digestと固定codeのみ、24時間TTL、fail-closed読取）、`refresh/resolve`とB7 prestartでの読取専用統合。fw-cpuだけがready到達可、fw-cudaは`unknown`。実機手順は[smoke-local-acceptance](b4/smoke-local-acceptance.md)（**未実施**）。
- **G-09（2026-11-11、`0.1.49`未リリース、Draft PR）**: [ui3/g09](ui3/g09-next-ui-v1-startup.md)。暫定・開発専用`--next-ui-v1`（専用markerのdata rootのみ、ポート先取り後に実authorityでB5〜B9）、同一data rootのGUIプロセス排他（全モード、OSロック。CLI・旧バイナリは対象外）、停止順序と`shutdown()`結果code。既定・`--next-ui`・API・schema・DBは不変。新UIのv1製品接続は未完了（旧投入は409）。
- B9 **Issue #37（2026-11-11、`0.1.48`未リリース、Draft PR）**: 別epochの`/sync`でqueue revisionも再初期化（Python `EventReducer`・TS port・共通fixture。[b9/sync](b9/sync.md#epochとrevisionの有効範囲issue-370148)）。API・schema・DB・旧GUI・v1の既定は不変。新UIの正規の接続先は`/api/v1`（owner方針、[ui2/migration-next](ui2/migration-next.md)冒頭）。
- [ui3/](ui3/README.md): **UI-3 S3-B1（2026-11-10、`0.1.47`未リリース、Draft PR）**: [s3b1-multi-input-and-admission](ui3/s3b1-multi-input-and-admission.md)。`--next-ui`で複数入力の一覧・ファイル別override・出力先、旧`POST /api/jobs`を1件ずつ順に呼ぶ段階的な投入（トランザクションではない。全件preflight・投入時凍結・単件と共通のsingle-flightゲート・4xx=拒否/応答なし・5xx=結果不明で停止）。複数ジョブの監視はS3-B2、B7/同一入力の再実行/出力命名はS5。backend変更なし、Windows実機未受入。
- 同上 **UI-3 S3-A（2026-11-09、`0.1.46`）**: [s3a-legacy-transcription](ui3/s3a-legacy-transcription.md)。`--next-ui`で1ファイルの文字起こしを旧`/api/jobs`へ投入・進捗・取消（話者分離なし、GETが状態の正本、非冪等POSTは自動再送しない、legacy queueは非永続。backend変更なし、Windows実機未受入）。S2は[s2-environment-visibility](ui3/s2-environment-visibility.md)（`0.1.45`）。
- 同上 **UI-3 S2（2026-11-09、`0.1.45`未リリース、Draft PR）**: [s2-environment-visibility](ui3/s2-environment-visibility.md)。`--next-ui`の実行環境表示を旧`GET /api/environment`の観測結果で完成（旧環境stripの4項目・Expert詳細、readyとは表示しない。B4 readiness＝G-01は後続、backend変更なし、Windows実機未受入）。
  **UI-3 S1（2026-11-09、`0.1.44`）**: [s1-settings-and-host](ui3/s1-settings-and-host.md)。`--next-ui`の設定画面を旧`/api/settings`・`/api/token`・`/api/open-folder`・`/api/wizard/status`とhost `pickPath`へ接続（backend変更なし、Windows実機未受入）。
  **UI-3-0設計確定（2026-11-06、`0.1.43`）**。[design-freeze](ui3/design-freeze.md)が採用仕様・証拠・未実装とS1〜S5引継ぎの正本。[PR #38](https://github.com/zawa356/Utteran/pull/38)をmainに統合（`701a94e`、CI成功）。通常1ファイル中心/Expert可変3ペイン、モデル選択、キューと履歴の分離、個別出力先・用語集一括入力は**合成プロトタイプの設計**。実APIとWindows配布は未受入、UI-3 #21は継続。

- [ui2/](ui2/README.md): **次期GUIのfrontend基盤（S0）とopt-in新UI**（2026-11-04、0.1.41→0.1.42。Windows WebView2で条件付き受入、DPI 200%の初期窓に制約）。Vue 3 + Vuetify 4、
  `utteran-gui --next-ui`のときだけ表示。既定GUIは旧UIのまま。設計・実測・UI-3への移行計画。
- [ui1/](ui1/README.md): 現行GUI監査・再現・技術比較・理想UI情報設計・次期frontendアーキテクチャ・backendギャップ（2026-11-04）。
  技術選定は[ADR-003](../adr/ADR-003-ui-frontend-stack-and-host-boundary.md)（**Accepted**、2026-11-04 owner採択）。

## 歴史資料（historical, 書き換えない）

- [phase-a/](phase-a/README.md): **2026-10-30時点の提案**。`phase-a/openapi.yaml`はB5〜B9の現行実装を
  自動的に表す正本ではない（差異は[interfaces.md](backend/interfaces.md#phase-a-openapiとの差異)）。
- [b1/](b1/README.md)〜[b9/](b9/README.md): 各Phaseの設計・提出・レビュー修正・検証の記録。
  文中の「Draft・未マージ」等は**提出時点**の状態。現在の統合状態は[backend/README.md](backend/README.md)を見る。
- [integration-2026-11-02.md](integration-2026-11-02.md): Phase A〜B6のmain統合記録（B7〜B9は追補）。

過去の監査・検証の事実は改変せず、現行情報へのリンクで誘導する方針とする。
食い違いを見つけた場合は、コード → offline schema → backend/*.md → 各Phase資料 の順に優先する。
