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

## 5. 試験・CI・比較撮影（実装後に記入）
