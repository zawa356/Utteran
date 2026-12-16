# UI-3-0 — 第5案で設計確定した隔離プロトタイプ

> **2026-12-01 最新入口:** [全体ロードマップ #17](https://github.com/zawa356/Utteran/issues/17) / [束H #105](https://github.com/zawa356/Utteran/issues/105)。main `f859a5d6345f4a824de5c43f6b8f1baa77688d78`（0.1.69、未リリース）と、最新実機検証対象の [Draft #103](https://github.com/zawa356/Utteran/pull/103) `0ba180a95d2763ef37f9eb9a6ed74a3e03132cb6`（0.1.73）を区別する。後者のコードレビュー・合成CIはPASS。2026-12-01実機は既存root・通常TEMP/TMPのSetup簡易試験/ready PASS、GUI実ジョブ/診断性 FAIL。実機受入中断。 [Design Freeze移植](design-freeze-port.md)、[#100 UX台帳](https://github.com/zawa356/Utteran/issues/100)、[#96](https://github.com/zawa356/Utteran/issues/96)、[#104](https://github.com/zawa356/Utteran/issues/104)、[#22](https://github.com/zawa356/Utteran/issues/22)。H1/H3で実装・Freeze適合・UX残件を確認する。Windows native再出力は #95 以降の候補で無効。以下の過去記録の「有効化」「未受入」「未着手」は当時の状態。

追補（2026-11-30、0.1.72 据え置き）。[#101 Setup 診断（Cloud 先行）](setup-diagnostics.md)。失敗工程・元の B4 結果コード・exit code・例外型・秘匿化済み要約を private に記録し、SetupWizard／V1Verify の「詳細」から参照・コピーする。Intel 実機の失敗原因は未特定、実機は NOT_RUN。

追補（2026-11-25、0.1.71 未リリース）。[束F 新GUIセットアップ・環境診断・ハードウェア検出](f-setup.md)。B8 setup から B4 証拠を記録し、readiness を確認する。CUDA・Windows 実機は未受入（#22）。

追補（2026-11-25、0.1.70 未リリース）。[E-C2a Rust 共通安全ファイル操作基盤（ADR、採用・§13 で E-C2b 組込み）](e-c2a-rust-safe-fs.md)と[Windows 11 VM 引継ぎ](e-c2a-windows-vm-handoff.md)（#86／#87）。Windows の再出力を Rust core で有効化、VM 受入待ち。

追補（2026-11-25、0.1.69 未リリース）。[束 E-C 検証済み JSON からの ASR なし再出力](e-c-reexport.md)。Windows は安全な書込みを証明できないため BLOCKED、実機は未受入。

追補（2026-11-24、0.1.68 未リリース）。[束 E-B 名前付き作業セットの自動保存・復元と容量上限](e-b-worksets.md)（offline schema [e-b-worksets.schema.json](e-b-worksets.schema.json)）。Windows 実機は未受入。

追補（2026-11-24、0.1.67 未リリース）。[束 E-A の製品仕様・検証記録](e-a-presets-glossary.md)。

追補（2026-11-19、0.1.60未リリース）: [D2-B Expertキュー操作](d2b-queue-actions.md)。B7既存契約へ接続、単一mutation gate、Draft PR。Windows実機は未受入。

## 最新の実装進捗（2026-11-19、束D2-A、0.1.59未リリース・Draft PR）

- [束D2-A Expertキュー専用画面](d2a-queue-page.md): `--next-ui-v1`のExpert「キュー」を`core.v1.board`に接続（表＋詳細、検索・絞り込み・表示ソート、読み取り専用）。legacyは未移行。D2-B（キュー操作）・D3・D4は未着手。Windows実機は未受入。

## 最新の実装進捗（2026-11-19、束D1、0.1.58未リリース・Draft PR）

- [束D1 共通シェル・画面遷移](d1-shell-navigation.md): Normal＝アプリバー3導線（狭幅はメニューへ折りたたみ）、Expert＝6項目の管理sidebar（上部の折りたたみ、全幅で展開可能）、モード別に最後のページを保持。既存のAppShell/ShellController/3ペインを再利用。D2（キュー）・D3（結果と履歴）・D4（外観・3ペイン精密化・実機DPI）は未着手。Windows実機は未受入。

## 最新の実装進捗（2026-11-17、0.1.56未リリース）

- [PR #49〜#53](https://github.com/zawa356/Utteran/pull/53)（A1/A2/C1/C2a/C2b）をmainへ依存順に統合し、main `c5af76726f913e4044f6e73492fee851c2acdd8c` の[CI](https://github.com/zawa356/Utteran/actions/runs/44033681672)は初回success。
- 開発専用`--next-ui-v1`の通常モードは単件、Expertは原子的batch、論理Jobのキュー/履歴・hide/show・成果物の読み取り照合を実装。既定GUI/CLIと旧`--next-ui`は不変。Design Freezeの3ペイン製品画面構成、Viewer、削除はまだ未達（[S5-B](s5b-multi-job-board.md)）。
- Windows 11 VM実WebView2/CPUモデルの**差分受入PASS、全体CONDITIONAL**。W-01、案内ja/en、補助一覧2→0→2はPASS。OS DPI 125/150/200%とExplorer複数WAV D&DはBLOCKED（[#22](https://github.com/zawa356/Utteran/issues/22)）。接続断/移行中killはNOT_RUN（[#55](https://github.com/zawa356/Utteran/issues/55)）。[PR #53受入](https://github.com/zawa356/Utteran/pull/53#pullrequestreview-5934044093)。
- 次工程：履歴墓標化・成果物削除の安全な設計と試験（[C2c #56](https://github.com/zawa356/Utteran/issues/56)）→束D等。以下のDraft・未実機受入などの記述は当時の実装履歴。

**2026-11-06 Design Freeze:** ownerがWindowsブラウザで第5案を概観し、細かなUI改修は後続として設計基準を承認。[PR #38](https://github.com/zawa356/Utteran/pull/38)をmainにマージ（`701a94e`）。開発版`0.1.43`、未リリース。**本番機能の完成・Windows WebView2実機受入ではない。**

現在のUI-3-0正本: **[設計確定・受入・S1〜S5引継ぎ](design-freeze.md)**。

**2026-11-09 UI-3 S1（本番、opt-in）:** `/next/`の設定画面を実APIとhost bridgeへ接続（テーマ・言語・既定プロファイル・既定入出力フォルダとOSのフォルダ選択・
Hugging Faceトークンの状態/登録/削除・ログ保存先と「ログフォルダを開く」・セットアップの状態表示と旧画面への移動）。正本は[s1-settings-and-host.md](s1-settings-and-host.md)。
開発版`0.1.44`、未リリース、Draft PR。**Windows WebView2実機は未受入。**既定GUIは旧画面のまま。
同日PR #40レビュー（P1×2・P2×1）を反映し、Windows CI（frontend lint/型/Vitest/build）を追加。**各PRはLinux＋Windows CIで判断し、Windows実機の手動確認は最終統合ゲートへ集約する**（[s1 §8](s1-settings-and-host.md#8-windows-webview2-実機受入未実施最終ゲートへ集約)）。

**2026-11-09 UI-3 S2（本番、opt-in、A案）:** 実行環境表示を既存`GET /api/environment`の観測結果で完成（旧環境stripの4項目・Expertの詳細カテゴリ・
要求/サーバー選択/設定の既定の区別・前回の結果・待機の中止と240秒の時間切れ）。**B4 readiness（G-01）は未解決の後続課題で、readyとは表示しない。**
正本は[s2-environment-visibility.md](s2-environment-visibility.md)。開発版`0.1.45`、未リリース、Draft PR。Windows WebView2実機は未受入（最終ゲートへ集約）。
同日PR #41レビュー（CIブロッカー1件・P2×2: 前回の結果の役割表示、モデル数/native variantの不明と0/なしの区別）を反映（[s2 §12](s2-environment-visibility.md#12-pr-41レビュー修正2026-11-09)）。

**2026-11-09 UI-3 S3-A（本番、opt-in）:** 通常モードで1ファイルの文字起こしを旧`/api/jobs`へ投入し、`GET /api/jobs/{id}`を正本に進捗・取消・終了を表示
（話者分離オフ、SSEは速報でevent idにより重複排除、非冪等POSTは自動再送せず結果不明を表示、legacy job/queueは非永続）。Expertは同じ1件を3ペインで表示。
正本は[s3a-legacy-transcription.md](s3a-legacy-transcription.md)。開発版`0.1.46`、未リリース（PR #42でmainへ統合）。Windows WebView2実機は未受入（最終ゲートへ集約）。

**2026-11-10 UI-3 S3-B1（本番、opt-in）:** 複数入力の一覧（picker追加・複数D&D・手入力の追加、上限100、重複は補助判定）、共通設定＋ファイル別override＋出力先、
旧`POST /api/jobs`を1件ずつ順に呼ぶ段階的な投入（全件preflight・投入時凍結・単件開始と共通の送信ゲート・拒否/結果不明で停止・停止は送信中をabortしない）。
受付サマリーは実行状態の正本ではない。正本は[s3b1-multi-input-and-admission.md](s3b1-multi-input-and-admission.md)。開発版`0.1.47`、未リリース、Draft PR。
S3-B2（複数ジョブの監視・取消・絞込み）とS5（B7・同一入力の独立再実行・出力命名）は後続。Windows WebView2実機は未受入。

**2026-11-11 B9 Issue #37（0.1.48、未リリース、Draft PR）:** v1接続の前提だったreducerのepoch跨ぎ`queue_revision`を修正（Python正本・TS port、新UIは未接続・v1は未activate）。
owner方針で新UIの正規の接続先は`/api/v1`。順序はv1起動/G-09排他 → B4 ready/smoke → 新UIのv1投入接続 → v1上のS3-B2（[ui2/migration-next](../ui2/migration-next.md)冒頭）。

**2026-11-12 UI-3 S5-A（0.1.51、未リリース、Draft PR）:** `--next-ui-v1`に限り、単一入力をB5 Preset/Policy（revision凍結・明示作成）→ B5 validation → B7 resolution → durable job → `GET`へ接続。
Normal/Expert共通の1つのcontroller、旧投入は呼ばない、複数投入は無効表示。正本は[s5a-v1-single-job.md](s5a-v1-single-job.md)。Windows WebView2実機は未受入。

**S5-B／束C2b（2026-11-16、`0.1.56`未リリース）**: 複数ファイルの原子的な一括投入、論理ジョブ（`retry_of`連鎖）のキュー/履歴、非表示/再表示、成果物ビュー。
正本は[s5b-multi-job-board.md](s5b-multi-job-board.md)。S5-Aの「複数投入は無効表示」は本束で実パネルに置き換わった。Design Freezeの画面構成は未達（同§5）。

**2026-11-11 G-09（0.1.49、未リリース、Draft PR）:** 暫定・開発専用`utteran-gui --next-ui-v1`（専用markerのdata rootのみ、ポート先取り後にB5/B7/B8/B9を同一originで有効化）、
同一data rootのGUIプロセス排他（3モード共通のOSロック）、起動失敗・停止・rollbackの境界。正本は[g09-next-ui-v1-startup.md](g09-next-ui-v1-startup.md)。
**v1の製品接続ではない**: 現行S3-A/B1の旧投入はこのモードで409。Vue画面・Design Freezeは不変。実ジョブ・B4 ready/smoke・S3-B2・Windows WebView2実機は未受入。

## 設計基準

- 通常モード: 1ファイル中心、文字起こし・セットアップ・設定の短い導線。Expert: sidebar＋①ファイル②処理設定③キュー投入の可変3ペイン。
- 共通設定→ファイル個別設定→投入時の不変snapshot。通常/Expertは同じ作業状態を異なる画面で扱い、切替でデータを消さない。
- 標準/カスタムのモデル選択、話者分離のトークンと利用条件の独立確認。再承認で旧プランの完了工程を流用しない。初回成功時の主モデルが新規ジョブに反映される。
- キューからの片付けは表示だけ、履歴と出力情報は保持。同じ入力を設定違いで複数ジョブ化。既定＋ファイル個別出力先。用語集の複数行一括入力。
- 日英・青/緑・ライト/ダークと可読性・レスポンシブ。修復/初期化の破壊的操作は試作では行わない。

## 文書一覧

| 文書 | 役割 |
|---|---|
| [e-b-worksets.md](e-b-worksets.md) | **E-B: 作業セットのUX、永続API・DTO・CAS、保存プロジェクション、ストア・復旧、容量実測、セキュリティ、試験、残留課題** |
| [design-freeze.md](design-freeze.md) | **確定した設計判断・受入証拠・未実装とS1〜S5引継ぎ** |
| [s3b1-multi-input-and-admission.md](s3b1-multi-input-and-admission.md) | **S3-B1: 入力一覧・ファイル別override・出力先、段階的な受付（共通送信ゲート・preflight・凍結・部分受付）、旧APIの副作用、試験、S3-B2/S5引継ぎ** |
| [s3a-legacy-transcription.md](s3a-legacy-transcription.md) | **S3-A: 1ファイルの文字起こし（旧`/api/jobs`）、DTO、状態遷移、制約、試験、S3-Bへの未決ゲート** |
| [s2-environment-visibility.md](s2-environment-visibility.md) | **S2: 実行環境の可視化、API projection、旧strip対応、状態・中止・時間制約、試験、G-01と未受入** |
| [s1-settings-and-host.md](s1-settings-and-host.md) | **S1: 本番設定画面・OS連携の実装、API対応表、状態遷移、試験、Windows手順と未検証** |
| [iteration-5.md](iteration-5.md) | メモ#25〜#36、P1修正、最終レビューとCI |
| [iteration-4.md](iteration-4.md) | メモ#15〜#24、設定とWizard |
| [iteration-3.md](iteration-3.md) | メモ#6〜#14、操作導線・可読性 |
| [iteration-2.md](iteration-2.md) | メモ#1〜#5、画面配置・sidebar |
| [screen-design.md](screen-design.md) | 第1案A1/A2/C1/C2の比較履歴 |
| [interaction-and-component-map.md](interaction-and-component-map.md) | 初期状態図と第5案による追補 |
| [review-and-acceptance.md](review-and-acceptance.md) | 画面/試験再現手順、当時の結果、最終受入 |

## 起動と検証

`frontend/` で `npm ci`、`npm run prototype`。ブラウザで `http://127.0.0.1:5180/preview.html`。下端のレビュー帯で初回起動・同一入力2ジョブ・キュー整理後・保存先混在・用語集120語などを確認する。

**合成・開発専用**: 実音声処理、ファイル/モデル入出力、GPU検出、DB、実API・native pickerを使わない。`/next/`や既定旧GUIには含まれない。

最終HEAD `1f72f28` の検証はVitest **221**、プロトタイプE2E **96**、UI-2 E2E **10**成功。PR CI **14/14**とmain統合後CIも成功。UI-3 #21の本番移行とUI-4 #22のWindows実機受入は継続する。
