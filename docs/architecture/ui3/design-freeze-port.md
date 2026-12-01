# UI-3 #96 — Design Freeze UI の製品移植（0.1.73）

- **状態:** 実装中（stacked Draft PR、owner review 待ち）。#96・#100・#22 は close しない。
- **正本:** [#96 正式実装指示 7296322768](https://github.com/zawa356/Utteran/issues/96#issuecomment-7296322768)、
  [順序変更 7297390132](https://github.com/zawa356/Utteran/issues/96#issuecomment-7297390132)、
  [開始条件 7297807222](https://github.com/zawa356/Utteran/issues/96#issuecomment-7297807222)、
  [分担追補 7297839004](https://github.com/zawa356/Utteran/issues/96#issuecomment-7297839004)、
  [#100](https://github.com/zawa356/Utteran/issues/100) 本文と全コメント（UX-001〜027 を受入基準として引継ぎ）。
- **基点:** #102 最終 HEAD `ac03cfa0ce72cae974500f089f8b90e96270fb87`（`claude/setup-diagnostics`）。branch `claude/design-freeze-ui-port`（同名 remote branch なしを確認）。
  Draft PR の base は `claude/setup-diagnostics`。
- **設計の固定基点:** #38 最終 `1f72f28f6fac51cb76e0b5e8aaeda0f2911b2abd` の `frontend/src/preview/`。基点 HEAD の `preview/` との差は
  palette / ResizeHandle / pane 計算の共通化だけ（表示は同一）。比較基準として `preview/` は残す。
- **版:** 0.1.73。

## 1. 移植規約（全担当共通）

1. **試作の表示層を実装基盤にする。** 対応する試作部品（`preview/wizard/*`、`normal/*`、`expert/*`、`sections/*`、`settings/*`、
   `components/*`、`shell/*`、`dialogs/*`）のテンプレート・Vuetify 部品・操作構成・余白をそのまま製品側
   `features/**` へ移し、`usePreview()`/`demo`/合成 store を製品の controller（`useCore()`・`useStore()`・`core.v1.*`）へ置き換える。
   別部品へ置き換える場合は理由を本書 §4 に残す。
2. **製品から `src/preview/**` を import しない**（eslint で禁止）。合成 store・静的互換表（`setupCatalog.ts` 等）・ダミー成功・
   架空 API・レビュー帯・デモ用ボタンは移植しない。製品にない機能（修復/初期化、診断の書き出し、内蔵 Viewer、外部起動、
   成果物の物理削除、Windows 再出力）は表示しない。
3. **共通基盤（メイン担当のみ変更）:** `styles/freeze.css`（試作 `preview.css` の `.p-*` 規則。`.p-app` は v1 の `v-app` にだけ付く）、
   `styles/theme.ts` の `freezeDefaults`（＝試作 `previewDefaults`、v1 の既定）、`styles/palette.ts`、`AppShell.vue`/`AppMenu.vue`、
   初回シェル `domain/v1/firstRun.ts`。各画面は `.p-*` クラスと既定値をそのまま使い、画面単位の独自色・独自 density・
   `size="small"` 等の縮小を追加しない。足りない共通規則はメインへ依頼する。
4. **選択状態:** 試作と同じ Vuetify 標準部品（`v-radio-group color="primary"`、`v-btn-toggle variant="outlined" divided color="primary"`、
   `v-tabs color="primary"`、形式は `v-chip filter`）。薄い背景差だけに頼らず、選択・hover・focus-visible・disabled を区別する。
5. **文言:** 通常表示は短く、補足は小さく。常設の内部仕様・同義反復・正常時の大きな Alert を置かない。
   詳細・診断・エラー理由・次の操作・同意/警告は維持し、Normal からも「詳細」で到達できる。不明を捏造しない（ETA・%・ready）。
   エラーは対象・判明した理由・次の操作を示し、コード/詳細への導線を残す（R-22〜26）。
6. **契約は変えない:** `api/`、B4〜B9 の状態・安全契約、Python、schema、DB は原則変更しない。表示のための view adapter / composable の追加は可。
   domain の変更が必要なら最小にして試験を足し、報告する。
7. **testid:** 同じ機能の既存 testid は維持（安全性 assertion が依存）。新しい要素は試作の testid を優先。selector の更新は可、安全性 assertion の削除は不可。
8. **legacy `--next-ui`:** 既定起動・legacy 形の表示は変えない（共有部品を変える時は `apiMode` で分岐し legacy を保つ）。

## 2. 初回シェル（UX-013）

`FirstRunController`（`domain/v1/firstRun.ts`）が起動時に1回だけ判定する。Preset 一覧と Policy 一覧の両方が**読み込み成功かつ0件**のときだけ
「初回」＝ Setup ウィザードが画面全体（ナビ・Normal/Expert 切替なし、メニューはツール［ログ］とヘルプのみ）。読み込み中は判定待ち
（進捗線のみ）、失敗・truncated・既存の Preset/Policy があれば通常シェル（unknown で閉じ込めない）。共通既定値は初回 Setup の成功時にだけ
作られるため、空＝この data root で Setup 未完了。判定後は固定し、完了/「あとで」で通常シェルへ。OS の終了は妨げず、再起動後は
サーバー状態から再判定し、未完了の operation は SetupController が復元する。E2E は `keepFirstRun` を指定しない限り「あとで」で抜ける。

## 3. 試作部品 → 製品部品

| 試作 (`preview/`) | 製品 (`features/` 等) | 備考 |
|---|---|---|
| `theme.ts` previewDefaults・`preview.css` | `styles/theme.ts` freezeDefaults・`styles/freeze.css` | 試作は製品側を再export。レビュー帯・デモ規則は複製しない |
| `PreviewShell` / `PrototypeBanner` | `shell/AppShell.vue`（v1分岐） | 開発版表示は1行の帯。初回シェル（§2）。旧画面リンクなし |
| `shell/AppMenu`・`NormalTopNav`・`ExpertSidebar` | `shell/*`（既存の移植を維持） | 初回はツール［ログ］/ヘルプのみ |
| `dialogs/AboutView` | `settings/AboutDialog.vue` | 版は表示しない（信頼できる取得元なし）。リポジトリは文字列 |
| `sections/LaterSection` | `models/ModelsPage.vue` | 一覧未対応を1行＋「セットアップを開く」 |
| `wizard/SetupWizard`（枠・手順位置・固定フッター） | `setup/SetupWizard.vue` | `first-run` で「あとで」、完了は右下Primary「完了」 |
| `WizardWelcome` | `setup/WizardWelcome.vue` | primary radio-group、各選択肢に短い説明 |
| `WizardEnvironment`＋`WizardModels` | `setup/WizardEnvironment.vue`・`MachineFacts.vue`・`WizardModels.vue` | GPU配下にドライバー/ランタイム、正常値は折りたたみ |
| `WizardFeatures` | `setup/WizardFeatures.vue`・`SetupToken.vue` | トークン登録/スキップをその場で（既存 `core.token`）。同意は独立 |
| `WizardReview` | `setup/WizardReview.vue` | 1つの表＋「計画の詳細」（内部計画・工程・ID） |
| `WizardRun` | `setup/WizardRun.vue`・`OperationDetails.vue` | 「n/m 工程」、対象名、実測なしはindeterminate、#102詳細/コピー |
| `WizardDone` | `setup/WizardDone.vue`・`SetupReadiness.vue` | 完了＋実行可否＋次の操作、詳細は折りたたみ |
| `sections/SetupSection`＋`ProfileCard` | `setup/SetupPage.vue`・`ConfigCard.vue`・`MachineCard.vue` | 実行可否パネルは開始手順から移設。開くだけではPOSTしない |
| `normal/NormalHome` | `workspace/NormalWorkspace.vue` | `.p-home` 2列、利用幅880px未満で1列 |
| `normal/NormalFileCard`・`output/OutputDirField` | `workspace/NormalFileCard.vue`・`transcribe/V1RowOutput.vue` | 実際に使う出力先を表示、パス入力・D&D・OS pickerを維持 |
| `normal/NormalSettingsCard` | `workspace/NormalSettingsCard.vue` | 詳細内にモデル・話者数・Preset/Policy・実行環境 |
| `normal/NormalRunCard`＋`components/Job*` | `workspace/NormalRunCard.vue`（`V1Job.vue`）・`components/job/JobStateChip.vue` | 工程/%/ETAは未提供（捏造しない） |
| `expert/ExpertLayout`・`PaneHeading` | `expert/ExpertWorkspace.vue`・`PaneHeading.vue` | 3/2/1ペイン・resize・F6 |
| `expert/InputsPane`＋`InputTable` | `expert/ExpertInputsPane.vue` | `.p-explorer`、状態アイコン＋文字、個別件数 |
| `expert/InspectorPane`＋`settings/SettingsEditor/SettingRow` | `expert/ExpertInspector.vue`・`transcribe/V1SettingField.vue` | 共通/選択、5カテゴリと個別件数、由来チップ |
| `expert/QueuePane` | `expert/ExpertQueuePane.vue`（`V1Batch`＋`V1JobBoard`） | 簡易キューは1つ（V1JobBoard） |
| `sections/QueueSection`・`JobDetail` | `queue/QueuePage.vue`・`QueueDetail.vue`・`QueueControls.vue` | revision CAS・保留/一時停止の意味を維持 |
| `sections/ResultsSection`・`ResultDetail`・`JobOutputs` | `results/ResultsPage.vue`・`ResultDetail.vue`・`transcribe/V1Artifacts.vue` | 結果/履歴タブ、再試行/再実行/再出力/非表示 |
| `sections/SettingsSection`・`SettingLine` | `settings/SettingsPage.vue`・`SettingLine.vue` | Normal 1ページ／Expert カテゴリ |
| `settings/PresetManager`・`GlossaryEditor` | `settings/PresetLibrary.vue`・`transcribe/PresetManager.vue`・`GlossaryEditor.vue` | 取込プレビューは同一ダイアログ内 |

移植しないもの: 合成store・`setupCatalog`等の静的表・デモ操作・レビュー帯、DiagnosticsView/MaintenanceView/SaveMock（製品に契約なし）、Preset取込/書出（形式未定）。

## 4. 不足補完・意図した差・保留

**意図した差（理由）**
- 作業セット（E-B、Freeze後の追加）: ファイルカード上部の1行（選択・保存状態・メニュー）。競合・復旧・unknownの表示は維持。
- Expert個別設定: 欄の変更で個別値を作り「共通に戻す」で解除（試作の「個別に設定」切替は手順と解除が重複するため不採用）。
- 結果画面: D3Aの幅要件のため利用幅630pxまで2列。行選択は行内のbutton（キーボード操作）。
- 用語集の取込プレビューは同一ダイアログ内（Preset編集ダイアログの入れ子を避ける）。
- Setupページの実行可否は開いただけでは問い合わせない（ページ表示で書込みしない契約、s5d）。「確認」で問い合わせる。
- 初回シェルの「あとで」は実行中・開始応答待ち・復元前は出さない。

**保留（API/バックエンドが必要、捏造しない）**
- UX-021 初回の開始1回での実行（共有キューの明示再開は安全契約。別系統）。UX-007 モデル拡充。
- UX-014 容量の内訳（planに内訳なし。venv/native工程があると「未算出（実行環境の準備を含むため）」）。UX-016 実ビルドと再利用の区別（planで判別不可のため native_build がある時だけ短い注記）。
- ジョブの工程・%・ETA、ファイル長、フォルダ追加、ファイル別Preset適用、Policy編集、Preset取込/書出、Aboutの版、導入済みモデル一覧（G-01）。

## 5. 試験・比較撮影

### 5.1 ローカル試験（Linux cloud・headless Chromium・合成store/runner/B4証拠/Setup子）

| ゲート | 結果 |
|---|---|
| lint / typecheck / build | 合格 |
| Vitest | 63 files / **715 passed** |
| 製品E2E（legacy＋v1、統合最終） | **192 passed・0 failed・5 skipped**（skip は `UI3_RECOVERY_SHOTS` 未指定の比較撮影spec） |
| 試作E2E（`playwright.preview.config.ts`、撮影含む） | **102 passed** |
| 試作分離（`playwright.isolation.config.ts`） | 1 passed |
| uv lock --check / ruff check・format / PowerShell BOM | 合格 |
| public scan（worktree）/ history delta（`ac03cfa`..HEAD） | blocking 0 / new_blocking 0 |

改修前（基点 `ac03cfa`）のE2Eは初回シェル導入直後に6件が新しい初回画面で止まった（新規ページ・再起動・再読込）。fixture の
`leaveFirstRun`/`normalShell` と v1 の旧画面リンクの期待値変更で解消。安全性 assertion の削除はない。新規 `first-run.v1.spec.ts`
（FRS-01/02）と F-04（実行中の再読込で「ようこそ」「あとで」を出さない）を追加。

並行実装の途中で一時的な中間コミットが公開履歴スキャンのパス検出に誤一致したため、オーナー承認のうえ内容同一の1コミットへ
再構成した（`--force-with-lease`）。

### 5.2 比較撮影（3者）

再現: `frontend/` で `npm ci`、`npm run build`。

- 試作: `UI3_RECOVERY_SHOTS=<dir> npx playwright test -c playwright.preview.config.ts e2e-preview/recovery-capture.spec.ts`（`freeze-*.png`）
- 製品: `UI3_RECOVERY_SHOTS=<dir> npx playwright test --project=v1 e2e/ui3-recovery-capture.v1.spec.ts`（`product-*.png`）
- 改修前は `ac03cfa` の checkout で同じ製品specを実行（当時のspecは初回シェルを持たない）。

画像は `frontend/ui3-recovery/<dir>/`（git-ignored、合成データのみ、公開Issueへ転載しない）。状態: Normal（空・準備・確認・受付・完了・640px・英語ダーク）、
Expert（共通/選択×5カテゴリ・1100/640px）、Setup（初回のようこそ〜確認・実行・完了・失敗と詳細・Setupページ・640px）、設定（Normal/Expert）、
キュー、結果、履歴（640px含む）、モデル。開発版の帯と試作のレビュー帯・試作版バナーの差は評価から除外。

**比較結果:** 画面構成・操作部品・階層・選択状態は試作に一致。合理的な差は §4。主な残差:
- Normal は実機能（作業セット1行、パス入力、Preset/Policy/実行環境の折りたたみ、記録の折りたたみ）の分だけ縦に長い。
- 確認画面の容量は計画に内訳がないため「未算出（実行環境の準備を含むため）」（試作は合成の内訳表）。
- 結果表は形式列の代わりに出力数（API不足）。キュー・進捗は工程/%/ETAなし（不明を捏造しない）。
- 製品の新規データ領域の既定アクセントは青（試作の既定は緑）。

### 5.3 独立レビュー・文言監査

読み取り専用レビュー（P1なし）の P2-1（Setupページで未知/読込中を「未完了」と表示）・P2-2（選択トグルの `aria-pressed`）・P3（初回「あとで」と
開始unknown、成功後の戻る、キューの説明の可視化、見出し階層、Preset編集ダイアログの再マウント）を修正。未対応の軽微点: Normal 実行カードの
状態ブロックは視覚順を試作に合わせ `order` で上に置くため読み上げ順と異なる、作業セット保存時刻とExpert①のフルパスは tooltip、
「すべて共通に戻す」は確認なし（個別値の解除のみ）。

文言監査77件を適用（旧画面誘導の撤去、v1/revision/再照合/計画/プロファイル等の内部語、用語統一: 出力先・キャンセル・結果を再確認・
再読み込み・プリセット/実行ポリシー・版・実行環境・簡易試験・共通設定・（推奨））。legacy と共有する env.*・settings.profile・common.details・
tx.input.clear は v1用キーへ分岐し legacy の文言は不変。

### 5.4 オーナーレビュー #103（CONDITIONAL、P2×2）の限定修正

| 指摘 | 対応 | 検証 |
|---|---|---|
| P2-1 復元（`listOperations`）失敗が見えず新規導線へ進む | `SetupState.recovery`（pending/done/error）を追加し、失敗時は対象・原因・コード・「再確認」（GETのみ）を表示。ようこそ以降の新規導線と Setup ページの「セットアップ…」を出さない/無効化。初回の「あとで」・OS終了は妨げない。復元した operation の計画は `operationPlan` として**表示専用**に `getPlan` で取得し工程の対象名に使う（承認・開始・再試行には使わない、取得失敗は明示） | Vitest 2件（失敗→再確認で running を復元、POSTなし／表示専用plan・取得失敗）。E2E **FRS-03**（GET 503→表示→再確認→running と「large-v3-turbo の準備」、setup POST 0件） |
| P2-2 実行可否からの再検証の計画作成失敗が消える | 「簡易試験…」は先にウィザードを開いてから計画を作る。verify モードでは計画中/失敗/unknown/計画済みを review に保持（Done の旧 operation より優先、自分の operation ができたら実行/完了）。失敗時はエラーと明示の「再試行」（同じ intent の再送）、開始は明示のまま | E2E **FRS-04**（500→エラーと再試行、接続断＝unknown→再試行、成功→review、自動開始なし、戻るで一覧へ） |

**再レビュー（非同期の操作境界）:** P2-1残＝`recoveryUnknown()` は operation の有無がサーバーで確定するまで（初回の読込前・再確認中・失敗時）真。ウィザードの新規導線・Setupページ「セットアップ…」・構成カード・「簡易試験…」を出さない/無効化（既存operationの操作・明示の再確認・離脱は維持、初回「あとで」は失敗時のみ）。P2-2残＝計画作成中は「戻る」「あとで」「閉じる」を無効化し `discard()` も拒否（遅延応答は同じ確認画面に表示）。検証: Vitest（未確定/再確認中/失敗→成功）、E2E FRS-04 に遅延した計画POSTと遅延・失敗した一覧GETの確認を追加（setup関連 24 passed）。`layout-d4` の間欠失敗は、Expert切替直後のサイドバー展開中にペイン幅の範囲が変わる中でキー操作していたことが原因で、範囲の安定を待つよう試験を修正（`--repeat-each=5` で 25 passed）。

### 5.5 #100 UX 対応状況（今回の表示範囲）

| 状態 | UX |
|---|---|
| 対応（Cloud合成で確認、実機未確認） | 001, 002, 003, 004, 005, 006, 008, 009, 010, 012, 013, 015, 017, 018, 019, 022, 023, 024, 027、12/01追加コメント（完了画面・右下「完了」・選択状態・開始画面の実行可否パネル移設） |
| 部分対応 | 011（同意チェックは契約どおり維持し配置のみ整理）、014（内訳はAPI不足、表示文言のみ）、016（実ビルド判別はAPI不足、native工程がある時だけ短い注記）、020（初回はセットアップの語で説明、再開は明示のまま）、025（v1全体の横断監査を適用。実機表示での再確認は未） |
| 別系統・保留 | 007（モデル拡充＝バックエンド）、021（開始1回での実行＝安全契約の判断が必要）、026（#101/#102 で対応、実機確認待ち） |
| 未検証 | 全UXの Windows WebView2 実機表示・DPI・IME・実モデル。最終統合候補HEADで実機担当がまとめて受入（オーナー決定 7297390132） |
