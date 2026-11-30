# UI-3 #96 — Design Freeze第5案とのUI整合性回復（先行実装）

- **状態:** 先行実装（Intel実機受入 #95/#22 と並行）。stacked Draft PR、owner review待ち。[#96](https://github.com/zawa356/Utteran/issues/96)は完了扱いにしない。
- **基点:** #95 `codex/windows-integration-acceptance` の公開HEAD `4d07f075b4983c1cbf114a40dd6c73368cd4e287`（作業開始時にremoteで一致を確認、同名branchなし）。
  作業branch `claude/ui-design-recovery`。Draft PRのbaseは `codex/windows-integration-acceptance`。
- **設計基準:** [design-freeze.md](design-freeze.md)、第5案 [#38](https://github.com/zawa356/Utteran/pull/38) 最終HEAD `1f72f28f6fac51cb76e0b5e8aaeda0f2911b2abd`（`frontend/src/preview/`は基点HEADでも同一内容）、
  [iteration-5.md](iteration-5.md)、後続owner決定（内蔵Viewerなし、retry＝新しい内部Job、成果物物理削除の無効、§7）。
- **版:** 0.1.72 据え置き（`pyproject.toml`/`uv.lock`/`変更履歴.md`/共有AISTATEは最終同期時に更新）。
- **対象:** `--next-ui-v1`（`v1-dev`）の表示層だけ。旧`--next-ui`（legacy形）、既定GUI、CLI、Python、API schema/client、B4〜B9、domain/store、
  Setup（`SetupWizard.vue`/`SetupCard.vue`/`api/setup.ts`/`domain/v1/setup.ts`/Setupのi18nキー）は変更していない。

## 00. 最終レビュー修正（2026-11-30）

- **正本:** [#97 comment 7265023681](https://github.com/zawa356/Utteran/pull/97#issuecomment-7265023681)・[review 6105503402](https://github.com/zawa356/Utteran/pull/97#pullrequestreview-6105503402)。基点 `49910cf`。版は0.1.72据え置き。Python・API schema・B4〜B9は**変更なし**（frontendと本文書のみ）。
- **方針:** UIの再設計はしない。説明は最小、Vuetify標準部品、B4の範囲（identity＋実効設定digest）は緩めない。

### 00.1 指摘の対応表

| 指摘 | 対応 | 検証 |
|---|---|---|
| **P1** 変更した実効設定のB4 readiness/再検証 | 開始が`execution_unavailable`で止まった時だけ、**その実効設定そのもの**（入力・設定・Policy版で識別、`scopeKey`）をreadiness（読取のみ）に問い合わせ、検証可能な候補があれば「動作を確認…」→ B8 plan（`verification_settings`＝実効設定、別モデル/話者分離は必要なmodel_refsだけ）→ 変更内容・トークン不足・同意 → 明示の開始 → operation（キュー停止時は明示再開）→ 同じ設定を再readiness。readyになっても**自動投入しない**（もう一度「開始」）。既に証拠がある設定は何も出さず1クリックのまま（既存証拠の再利用）。複数ファイルで設定が異なる場合は拒否された`/files/{i}`の設定だけを1つずつ。`auto`エンジンや未対応モデルは検証を提案せず理由＋「セットアップを開く」。結果のunknown・失敗・取消は既存Setupと同じ規則（再照合・再試行のみ） | Vitest `setup.test.ts` #96 P1×3（実効設定でreadiness/plan、呼出元の後変更が影響しない、verify解除で破棄、検証成功後に同じ設定を再確認）。E2E **FR-01**（言語だけ変更→拒否→検証→ready→手動開始、jobs/plan/operationのPOST数で自動送信なしを確認）・**FR-04**（2ファイル・異なる設定で1 scopeだけ検証→バッチ開始） |
| **P2-1** バッチ/再実行の警告と実際のモデル・デバイス | バッチは各ファイルに「実行: エンジン・モデル・デバイス（精度）」と解決の警告、警告があれば投入前に停止し「この内容で開始」。再実行ダイアログも同じ表示。stale/期限切れは「開始」を再表示（stale送信不可のまま） | E2E FR-04（警告時の明示投入分岐）、既存 s5b/s5e |
| **P2-2** Normalは表示中の行だけ | Normalの設定・出力先は表示中ファイルの行だけに書く（共通・他の行・投入済みsnapshotは不変）。ファイルがない時は既定値を読取専用で表示。Normalで新しく追加したファイルは直前に表示していたファイルの設定と出力先を引き継ぐ（自分の設定を持つ行は上書きしない）。共通既定の出力先はExpert ②共通・出力／設定画面 | Vitest `inputCollection.test.ts`（行だけ変更・継承1回・既存行は上書きなし）。E2E **FR-02**（言語・出力先の継承、Expert共通は不変） |
| **P2-3** 候補と連動グループの整合 | エンジンは自動・faster-whisper・whisper.cppのみ（GenAIはworker未実装）。whisper.cppのvariant（Vulkan／OpenVINO＋Vulkan／OpenVINO(CPU)）を追加。モデル候補はエンジン別（whisper.cpp＝native、faster-whisper＝worker、自動＝両方）、エンジン変更で候補外のモデルは同じ層で先頭候補へ。下位の層（Preset・共通）に別エンジンの設定がある時、そのエンジンは**無効化して理由を表示**（他の層を黙って削除しない）。有効な構成へは共通の変更または別Presetで | E2E **FR-05** |
| **P2-4** 複数選択の混在 | 形式は各行の集合への**追加/解除**（全/一部/なし。一部は−アイコン、`data-state`）。全置換はしない。いずれかの行が空になる解除は拒否して短く表示。話者数は各leafの混在を「混在」placeholderで表示、モード変更は同じモードの行を保持。投入済み・unknownの行（legacy台帳でロック）は変更せず「n件は投入済みのため変更しません」 | Vitest `inputCollection.test.ts`（ロック行は不変）。E2E **FR-03**（一部→追加で全、他形式保持、空集合拒否） |
| 補足: 標準Setupのモデル変更 | 標準の「モデルを変更…」でworkerモデルを選択（計画・検証設定に反映） | E2E **FR-06** |
| 補足: §0.2 GenAI最大トークン／§0.7 | §0.2を訂正、§0.7を歴史記録と明記 | 本文書 |

注: v1形では投入済みジョブの設定はサーバー側snapshotで凍結され（B7）、行を編集しても次の投入にだけ効く（stale検出で確認済みの内容との差を示す）。ロック表示はlegacy台帳でロックされた行が対象。

### 00.2 文言監査（追加分）

| 対象 | 判断 |
|---|---|
| `ui3.verify.needed`（「この設定（{model}・{device}）の動作確認が必要です。」）／`ui3.verify.plan`／`ui3.verify.start`／`ui3.verify.ready`／`ui3.verify.openSetup` | 状態＋具体的な次の操作（必要な時だけ表示） |
| `ui3.field.engineConflict`／`ui3.field.formatsEmpty`／`ui3.inspector.locked` | 維持（操作できない理由を短く） |
| `ui3.batch.review` | 維持（警告がある時だけ） |
| `ui3.setup.changeModel` | 操作名のみ |

### 00.3 独立レビューと対応

| 指摘 | 対応 |
|---|---|
| P2: 投入後もロック行の表示・編集可否が更新されない（台帳storeを購読していない） | 設定欄・インスペクタが台帳（gate）storeも購読。ロック行は編集対象・形式の集計から外れ、件数を表示 |
| P2: Expertで単件とバッチの検証パネルがreadinessの1枠を共有し、片方が空表示になる | 自分の設定のreadinessがない時は「再確認」を表示（明示操作で問い合わせ直す）。枠の多重化は未対応（同時に2つの拒否が並ぶ時だけ、再確認1回で回復） |
| P2: 検証成功後もnot readyだと次の操作がない | operation終了後は理由と「動作を確認…」を再表示（再計画は明示操作） |
| P2: 標準Setupで選んだモデルが後から終わった検出で置き換わる | モデル/主モデルの編集も「人が選んだ」扱いにし、検出結果で上書きしない（Vitest追加） |
| P2: 開始由来の検証対象が残り、Setup画面の計画に混ざる | 計画の破棄・結果の閉じる・Setup画面を開いた時（計画/operationがない場合）に検証対象を破棄して標準へ戻す（Vitest追加） |
| P3: エンジン変更で有効なモデルまで置換 | 候補外のモデルの行だけを変更 |
| P3: 形式の拒否表示が別の選択に残る | 対象の行が変わったら消す |
| P3: 「モデルを変更…」に`aria-expanded` | 追加 |
| P3（未変更）: 形式の追加/解除は行ごとに値を固定する | 他の欄と同じ書込み規則。共通と同じ値でも行の値として保持（リセットで共通に戻る） |
| P3（未変更）: 継承は表示中ファイルが新しい行に変わった時だけ | 追加は常に新しい行を表示するため現状で成立。workset読込・削除・Expertでは継承しないことを確認 |

### 00.5 試験結果（Linux cloud・headless Chromium・合成store/runner/B4証拠）

| ゲート | 結果 |
|---|---|
| lint / typecheck / build | 合格 |
| Vitest | 61 files / **702 passed** |
| 製品E2E（legacy＋v1、HEAD `73e26fe`のbuild） | **186 passed・0 failed**・4 skipped（比較撮影spec）。追加 `final-review.v1.spec.ts` FR-01〜06 |
| 最終レビューで変わった既存E2E | s5a: Normalの言語変更は`common_overrides`ではなく`files[0].overrides`に入る（P2-2の意図した変更） |
| public history scan（worktree）/ delta（`49910cf`..HEAD） | blocking 0 / new_blocking 0 |
| PowerShell BOM | 合格（9件） |
| Python（ruff・mypy・pytest） | 本修正でPython/schemaは未変更。CIで確認 |

比較画像: [owner専用の非公開Artifact](https://claude.ai/artifact/HPKuz4Z5kZFToAtSthS6SQ)に「最終レビュー修正」の10画面を追加（`UI3_RECOVERY_SHOTS=<folder>`で`final-review.v1.spec.ts`が撮影）。

### 00.4 残件（総合CONDITIONAL、#96はcloseしない）

- **NOT_RUN（実機）:** 新UIでの差分実機受入（WebView2、Intel/CPU/CUDA）: 初回Setup → Normalで設定変更 → 必要な検証 → 実推論成功。本修正の検証経路はheadless Chromium＋合成B4証拠のみで、実機でのPASSとはしない。
- 導入済みモデルの動的一覧（B4公開APIが必要、G-01）。候補は形式検査＋エンジン別の固定一覧。
- Aboutの版表示、診断出力・修復・初期化（安全契約なし）。
- `auto`エンジンの実効設定は検証対象にできない（B4範囲がdigest単位のため）。Setupまたは具体的なエンジン指定で対応。

## 0. 後半実装（2026-11-29、Intel受入後）

- **同期:** #95最終HEAD `a56dcf3360d2c202fac27e5f6a22abf1ef027ce0` を通常merge（merge commit `4ef2c00`）。共通祖先`4d07f07`、重複は日英辞書のみで**競合なし**（自動merge、Vitest 685件で確認）。#95のIntel修正・Gの文言・SetupController/試験は保持。force pushなし。
- **正本:** [Issue #96 指示 7252691838](https://github.com/zawa356/Utteran/issues/96#issuecomment-7252691838)。§1〜§7は先行実装時の記録（一部は本節で置換）。版は0.1.72据え置き。

### 0.1 オーナーレビュー指摘の対応表

| 指摘 | 対応 | 検証 |
|---|---|---|
| #97 P2-1 話者分離・初期プロンプトの「未対応」固定表示 | 固定文言を削除。Normal/Expertで話者分離ON/OFF・話者数・デバイス、Expertで初期プロンプトを**実際に編集**（B5 leaf `/diarization/*`・`/asr/initial_prompt`）。Presetの実値（話者分離ON/OFF・プロンプト有無・用語集語数）を詳細に表示 | Vitest `unifiedSettings.test.ts`、`singleJob.test.ts`（話者分離ONがsession/effectiveに入る） |
| #97 P2-2 Expert個別の継承元がlegacy | v1専用の値参照（Preset→共通差分→ファイル差分）に統一。個別欄は`settingFields.rowsView`で**v1共通の実効値**を継承・混在表示し、書込みは`InputCollection.setRowLeaf`。legacyの`InputOverrides`はlegacy形だけで使用 | Vitest 共通→個別→B5 overrides→workset往復が一致 |
| #97 P2-3 説明過多・内部仕様の常設 | §0.4の監査。開発版表示はアプリバーの1か所（「開発版（--next-ui-v1）」）に集約、Normalのv1説明・Preset差分説明・検証/プロファイル/recipe/根拠・受付≠開始・進捗率非表示・画面閉鎖・キュー注記・作業セット説明などを削除/状態表示/折りたたみへ | E2E（`queue-stage-note`は0件、shell試験で開発版文言を固定） |
| #97 P2-4 Normalの個別設定と実投入の不一致 | Normalは**表示中ファイルの実効値**を表示・編集（個別値があれば個別、なければ共通既定値）。出力先も同じ規則。単件投入は個別差分を**B5 file overridesとして送信**（デバイス個別指定のみ従来どおり拒否）。「個別設定が使われます」等の断定文とExpert誘導を削除 | Vitest `singleJob.test.ts` #96 P2-4 |
| #97 P2-5 設定・Setupの古い説明/機能不足 | 「セットアップは旧画面」等を削除。設定はNormal＝一般＋トークン＋ログの短い1ページ、Expert＝カテゴリ（一般/トークン/ログ）タブ。v1形のSetupカード（旧導線）を外し、メニュー/ナビへ。Setup文言（話者分離の注記、トークン未登録、取得のみ等）を短縮 | E2E settings（legacyは不変） |
| #95 P2 新計画が旧承認/開始intentを引き継ぐ | 新しいplan generationで承認・承認intent・開始intentを破棄。開始結果がunknownの間は編集・新計画を拒否し、同じintentの再照合だけを許可 | Vitest A完了→B新計画→B新承認/新opのキー・plan_ref・approval_idがBに一致、unknown再照合で同一キー。E2E **F-07**（実backend） |

### 0.2 設定基盤（Normal/Expert共通）

- **値の正本:** Preset（版固定）→ 共通差分（`library.screen`: 言語・形式＋`leaves`）→ ファイル差分（行`overrides`＋`leaves`）。B5へは差分だけを送り（`commonOverrides`/`fileOverrides`）、B5 validationの実効設定と一致しない場合は従来どおり送信しない。
- **編集できる項目（B5登録leaf、バックエンド対応済み）:** 音声認識＝エンジン・モデル・言語・計算精度（faster-whisper）・VAD・ビーム幅・単語時刻・前文脈／プロンプト・用語集＝初期プロンプト・用語集（共通はPresetの版、ファイル別はE-A）／話者分離＝ON/OFF・話者数（自動/人数/範囲）・デバイス・メモリ保護／出力＝形式・話者名・改行・SRT BOM・出力先／詳細＝whisper.cppのvariant・スレッド・温度・しきい値（**そのエンジンの時だけ表示**）、後処理（結合間隔・話者切替・区切り）、Preset/Policy・実行環境。
- **エンジン（最終レビューで訂正）:** 選択肢は自動・faster-whisper・whisper.cpp。OpenVINO GenAIはworkerに実装がなく選択肢にも項目にも出さない（最大トークンは§0.6で削除済み。本節の旧記述は誤り）。whisper.cppの「OpenVINO」はvariant（`/asr/whisper_cpp/variant`: vulkan／openvino_vulkan／openvino）で、GenAIとは別経路。
- **作業セット:** 共通/ファイルの追加leafを`settings`（任意・正規化・B5 overrideと同じ検証）として保存・復元（`worksets_model.py`、schema再生成）。既存の保存状態はそのまま読める。
- **非互換構成:** 別エンジンの項目は表示しない。B5の意味検査（例: 非アクティブなエンジン設定、話者分離と単語時刻never）は投入前の確認で止まり理由を表示。モデルは候補＋手入力（形式検査のみ）で、実行可否はB4/B7が判定（readyを偽装しない）。

### 0.3 開始（1クリック）

- Normal「文字起こしを開始」/Expert「選択したn件を開始」は**同じ凍結リクエスト**に対し validate→resolve→submit を順に1回ずつ実行（`V1SingleJobController.start`/`V1BatchController.start`）。拒否・unknown・検証/解決の警告・途中の編集（stale）・期限切れ・ゲート使用中のいずれかで**投入前に停止**し、内容と「この内容で開始」を表示。自動再送・キューの無断再開なし（キュー停止時は「キューとサーバー上の記録」が自動で開き、再開は明示操作）。
- 「実行内容を確認」で投入せずに実際のエンジン・モデル・デバイス（B7解決結果）を確認できる。選択の根拠（profile/recipe/確度/証拠）は折りたたみ。

### 0.4 文言監査（v1形、正常/空/処理中/完了/エラー/unknown）

判断: **削除**＝常設の説明・内部仕様・経緯／**状態**＝短い状態表示に置換／**詳細**＝折りたたみ・tooltip・ダイアログへ移動／**維持**＝警告・同意・失敗/unknownの対処・破壊的操作の影響。

| 画面 | 対象（キー/要素） | 判断 |
|---|---|---|
| 共通 | `app.previewNoticeV1`（話者分離なし・結果履歴の案内） | 状態（「開発版（--next-ui-v1）」1か所） |
| 共通 | サイドバーの「一部移行/未移行」 | 削除（v1形のみ。legacyは維持） |
| Normal | `v1.mode.notice` | 削除 |
| Normal ファイル | パスのhint、ドロップ案内（入力がある時）、「n件を追加しました」、入力元「手入力」 | 削除（ドロップ案内は空の時だけ） |
| Normal 出力先 | 入力元hint、`v1.output.checked` | 削除（保存済み既定の時だけ「設定の既定」） |
| Normal 設定 | `v1.diff.explain`、未対応表示 | 削除（実値を編集可能に） |
| 文字起こし | `v1.job.explain`、`v1.job.validated`（長文）、`v1.job.resolved`、spec/recipe/根拠、`acceptedNote`、`followedNote`、`noProgress`、`leaveNote`、`rejectedNote`、`unknown.memory`、ジョブID/理由 | 削除／状態（「設定を確認しました」「受け付けました」）／詳細（根拠・ジョブの詳細） |
| 記録 | `v1.queue.pausedNote`、`v1.recent.explain`、queue revision | 削除（件数だけ） |
| Expert ① | 「外す」の説明、legacy評価の「設定に問題あり」、入力元 | 削除（v1の問題は投入前の確認で表示） |
| Expert ② | 共通/個別の説明文 | 削除（切替ボタンと件数で表現） |
| Expert ③ | `v1.batch.explain` | 削除 |
| Preset/Policy | `v1.lib.explain`、Preset件数、「使用中…で固定」、作成時の説明・ready注意 | 削除／状態（名前・版・モデル・言語・形式・話者分離・プロンプト有無・用語集を1〜2行） |
| Preset管理 | 「revision」「B5 JSON」 | 状態（「版」「JSON」） |
| 実行環境 | `env.unverifiedBody` | 削除（v1形。バッジで表現） |
| キュー | `queue.explain`、順序/工程/操作の注記 | 削除 |
| 成果物 | `v1.artifacts.note`（今後対応） | 削除 |
| 再出力 | `ec.explain` | 短縮（元ファイルを変更しない旨は維持） |
| 設定 | `settings.slice`（旧画面でセットアップ）、各hint、v1のSetupカード | 削除（v1形） |
| Setup | `fs.body`、`fs.review.confirm`、`fs.ready.body`、話者分離注記、トークン未登録、取得のみ、未対応プロファイル | 削除／短縮（同意・トークン要否・キュー再開の影響は維持） |
| 維持 | 警告（ワーカー制限、検証/解決の警告、期限切れ、stale）、拒否理由、unknownの再照合/了承、取消の状態、削除/履歴の確認、同意、トークン、VC++/ドライバー案内、キュー停止 | 維持 |

残る内部語: Preset/Policy管理と選択の根拠・ジョブの詳細（折りたたみ内）の「revision」「profile/recipe」は管理・診断用として残す（E2Eの照合対象を含む）。

### 0.5 Setup 6段階

ようこそ（標準/カスタム。Normal/Expertとは独立）→ 実行環境とモデル（診断の読取・再検出、推奨、標準/カスタムの切替、プロファイル・variant・複数モデル・主モデル）→ 使用する機能（話者分離ON時だけデバイス・話者数・トークン状態・利用条件の同意）→ 確認（B8 plan: 変更・容量・保持、手順は折りたたみ、トークン/同意の不足、「インストールを開始」）→ 実行（operationの状態・工程・キュー停止時の明示再開・取消/再開/再試行）→ 完了（既定値の作成結果・実行可否・再検証）。段階はcontrollerの状態から導出（operationがあれば実行/完了、planがある時だけ確認、unknownの開始中は確認に留まり編集不可）。#95のIntel base自動選択・local verified資産再利用・完了後の新計画レビューは保持。

### 0.6 独立レビュー（後半）と対応

| 指摘 | 対応 |
|---|---|
| P1: キュー注記の削除でE2Eが失敗／一時停止の影響説明は残すべき | 一時停止の影響（実行中ジョブは止まらない）を1行に短縮して操作の横に維持。並べ替え・運用の常設注記は削除し試験を不在確認に変更 |
| P1: unknownの開始が破棄・再検証・戻るで失われ得る | `discardPlan`/`prepareVerification`/`dismissResult`を`startUnknown()`中は拒否、破棄・再検証ボタンも無効、戻る操作も拒否（Vitest追加） |
| P1: 再検証のunknownが見えない | 再検証の計画も確認段階で表示（`current`=review）、完了画面からの再検証は確認へ進む |
| P2: 話者数の3 leafが共通/ファイルに分かれ得る | 3 leafを1グループとして同じ層へ書込み（ファイルがどれかを持っていればファイル、なければ共通）。リセットもグループ単位 |
| P2: 数値欄が打鍵ごとに確定 | 入力はバッファしEnter/フォーカス外れで確定。空欄は任意項目なら既定に戻す、必須項目はエラー表示で変更しない |
| P2: エンジン変更後に別エンジンの設定が隠れたまま残る | エンジン変更時に同じ対象が持つ別エンジンのleafを削除 |
| P2: 非互換の選択肢 | OpenVINO GenAIの最大トークン（宣言で非対応）を削除、前文脈はfaster-whisperのみ、単語時刻neverはfaster-whisperで非表示、モデル候補をエンジン別に |
| P2: staleや期限切れで「開始」がない | stale・期限切れでは「文字起こしを開始」を再表示（stale送信は不可のまま） |
| P2: unknownの影響文の削除 | 「この画面を閉じると再照合できなくなります」に短縮して維持 |
| nit | Presetと同じ値の共通差分は保持しない、`/output/speaker_labels`（map leaf）の復元を受理、後処理の上限をB5に合わせて撤廃。行ロック時の通知・Aboutの版表示は残件 |

### 0.7 後半の試験結果（**歴史記録**: 後半実装時点、HEAD `51ba9a1`。最新は§00.5）

| ゲート | 結果 |
|---|---|
| lint / typecheck / build | 合格 |
| Vitest | 61 files / **695 passed** |
| 製品E2E（legacy＋v1、最終build） | **180 passed・0 failed**・4 skipped（比較撮影spec） |
| 試作E2E | 96 passed・4 skipped（試作は未変更。先行時の結果） |
| pytest `-m "not requires_model"` | **2034 passed**・13 skipped・1 xfailed（既知のUI-1 D-08） |
| ruff check / format・mypy・mypy win32・uv lock --check・B1 schema check | 合格 |
| `e-b-worksets.schema.json`（再生成）・`test_eb_worksets.py` | 67 passed・1 skipped |
| public history scan（worktree）/ delta（4d07f07..HEAD） | blocking 0 / new_blocking 0（12 commits） |
| 代表viewportの実測（1280/900/640、Normal/Expert） | 横overflow 0。本文16/15/14px中心・補助12px、12px未満はアプリバーの試験版チップのみ→v1では削除（開発版表示の重複）。主要操作は大ボタン（44px）、最小は28pxのアイコン/テキスト補助操作 |

比較画像: [owner専用の非公開Artifact](https://claude.ai/artifact/HPKuz4Z5kZFToAtSthS6SQ)（Design Freeze／先行前／後半の3列、Normal・Expert・Setup 14状態）。再現は§5.1（`UI3_RECOVERY_SHOTS=<folder>`）。
**NOT_RUN:** 実WebView2、Windows DPI 125/150/200%（owner見送り済み）、IME実機、native D&D/任意resize、実モデル・CUDA/tiny、安全FS/installer/portable。推論経路の実機は#95の結果（総合CONDITIONAL）を引き継ぎ、新UIでの差分実機受入は未実施。

### 0.8 残件

- 新UIでの差分実機受入（WebView2、Intel/CPU/CUDA）、#55/#7/#8/#94。
- 診断出力・修復・初期化（安全契約なし）、Aboutの版表示（版の取得APIなし）、行ロック時の「n件は変更されません」表示。
- モデル候補は形式検査のみ（実行可否はB4/B7）。導入済みモデル一覧での絞り込みはB4公開APIが必要（G-01）。
- Preset/Policy管理・根拠表示の「revision/profile/recipe」は管理・診断用として残置。

## 1. 差分表（承認設計・変更前・変更後）

区分: **回復**＝今回Freezeに合わせた／**維持**＝製品の機能・安全のため意図的に残した差／**未対応**＝既存契約で表現できず明示表示にした／**後続**＝Intel受入後。

| # | 領域 | 承認設計（第5案） | 変更前（#95 `4d07f07`） | 変更後 | 区分・理由 |
|---|---|---|---|---|---|
| N1 | Normal 全体 | 左＝ファイル＋設定、右＝実行・進捗・結果の2列（880px未満で1列）。見出しは画面上sr-only | 作業セット説明・入力・「共通の処理設定」（Preset/Policy作成・差分・出力先）・実行環境・ジョブ実行（v1キュー・サーバー上のジョブ）が全展開の縦長 | 左「ファイル」「設定」、右「文字起こし」の2カード（カード幅のcontainer query、880px以上で2列） | 回復 |
| N2 | ファイル | 1ファイル（名前を大きく＋形式）、別のファイル、保存先 | 入力パス（monospace）のみ、出力先は設定カードの下 | ファイル名＋フルパスのfile box、同じカードに「出力先フォルダ」（入力欄＋選択ボタン） | 回復。ネイティブpicker・手入力・D&Dは既存のまま |
| N3 | 設定（基本） | 言語・話者分離・出力形式（チップ、最小幅4.75rem/gap 8px）、2列⇔1列（520px） | 言語select・形式checkbox（Presetとの差分欄） | 言語・話者分離・出力形式チップ。値は従来どおりB5 `common_overrides`（`/asr/language`, `/output/formats`） | 回復 |
| N4 | 話者分離 | ON/OFFスイッチ | 表示なし（バナーで「話者分離なしで実行」） | 「この実行経路では未対応（話者分離なしで実行）」と表示。スイッチは置かない | 未対応（v1 worker/B3は話者分離なし。ダミーのスイッチを作らない） |
| N5 | 詳細 | 「詳細（モデル・話者数）」折りたたみ | Preset/Policy・実行環境が常時展開 | 「詳細（モデル・Preset・実行環境）」にモデル（Presetの値）・Preset/Policyの選択と作成・実行環境を収容。**開始に必要な時（Preset/Policy未選択、版の欠落/新版、一覧失敗）は自動で開き「確認が必要」**を表示。自動では閉じない | 回復＋維持（機能は削除しない。暗黙の作成・採用・保存なし） |
| N6 | モデル | 詳細でモデル選択 | Preset作成時のみ指定 | Presetのモデルを読み取り表示し、変更方法（Preset作成／Expertのファイル別）を案内 | 未対応（共通overrideに`/asr/model`がない。新しい操作を作らない） |
| N7 | 実行 | 大きな「文字起こしを開始」1つ、理由表示、進捗、結果 | ①確認→②投入（小ボタン）、v1キュー・サーバー上のジョブが常時展開 | ①確認→②投入を大きなボタンで横並び。v1キュー・サーバー上のジョブは「キューとサーバー上の記録」に格納し、**追跡中ジョブがあるのにキュー停止中・キュー操作の失敗/不明・送信結果不明・追跡喪失の時は自動で開く** | 維持（validate/resolve/submit・期限・CAS・冪等性・unknown時の停止を保つため2段のまま）＋回復（密度） |
| E1 | Expert ペイン | sidebar＋可変3/2/1ペイン、各ペインは1枚の面に「①ファイル 選択中: n件」等の見出し | 見出しが面の外、中に複数のカード | 各ペインを1枚の面にし、番号丸＋見出し＋件数（選択中/対象）を面の上端に。3/2/1切替・resize・F6は不変 | 回復 |
| E2 | ② 対象切替 | 「共通の既定値／選択した{n}件」 | なし（共通の処理設定と選択中の個別設定を縦に並置） | 同じ切替を追加。①で選択が0→1件以上になると「選択」へ、0件になると「共通」へ（値は変えない） | 回復 |
| E3 | ② カテゴリ | 音声認識／プロンプト・用語集／話者分離／出力／詳細（折り返すボタン列、下線で現在地） | なし | 5カテゴリを同じ見た目で追加（下表§2）。切替は表示だけで、未適用の個別変更は共有storeに残る | 回復。Issue本文の「基本/ASR/…」はFreezeの正式名に合わせた |
| E4 | ③ キュー投入 | 「選択した{n}件をキューへ投入」、簡易キュー、キューを開く | 一括投入・簡易キュー・単件ツールが別カード | 1枚の面に一括投入→簡易キュー→単件ツール（折りたたみ） | 回復（面）＋維持（2段投入、B7 retry/rerun・照合・回復は不変） |
| E5 | 作業セット | （束Eで追加。Freezeに対応物なし） | 説明文付きのカード | 1行の帯（選択・状態・操作）、説明はiボタンのtooltipへ。Normal/Expert共通 | 自然な配置（機能・自動保存・競合表示は不変） |
| S1 | アプリバー | アイコン＋Utteran、メニュー（ファイル/表示/ツール/ヘルプ）、Normalは3行先、モード切替（primary色）、高さ52px | アイコン・メニューなし | v1形のみ: 既存アイコン（`icon/utteran.svg`のバイト同一コピー、Vitestで照合）、メニュー（ファイルを追加…/通常・Expert/ペイン幅を戻す/セットアップ/設定）、primary色のモード切替、高さ52px。1000px未満は1つのメニューボタン | 回復。ヘルプ（About/リポジトリ）・ログ/診断ダイアログ・修復と初期化は製品実装がないため出さない（後続） |
| S2 | テーマ | 青/緑×ライト/ダーク | 実装済み（D4） | 変更なし（新しい色・tokenは追加していない） | 維持 |
| S3 | 余白・密度 | カードpadding 16px・カード間16px・見出し1rem/600 | `pa-3`（12px）、見出し大小混在 | v1形の`.u-fcard`（16px）、カード間16px、カード見出し1rem/600、折りたたみ枠（`.u-fold`）。値はpreview.cssから採用 | 回復 |
| W1 | Setup | ようこそ→実行環境とモデル→使用する機能→確認→実行→完了の段階式（4手順＋実行・完了、戻る/次へ） | 1ページに 1.環境の確認／2.内容／3.計画の確認／4.実行状況／5.実行の可否 を縦積み | **変更なし**（§4に対応表と移植手順） | 後続（Intel受入後） |

意図的に残す差（Design Freezeから変える箇所）: N4/N6（契約にない操作を作らない）、N7/E4の2段投入（S5-Aの安全条件）、開発版バナー（`--next-ui-v1`の開発専用表示。試作のレビュー帯・「試作版」帯とは別物）。

## 2. Expert ② カテゴリの割当（既存部品の再配置のみ）

| カテゴリ | 共通の既定値 | 選択した{n}件 |
|---|---|---|
| 音声認識 | 言語（共通差分）、モデル（Presetの値）、エンジン/デバイスの決まり方 | エンジン・モデル・デバイス・言語の個別設定（`InputOverrides`、適用/破棄/共通に戻す） |
| プロンプト・用語集 | 初期プロンプトは未対応と表示、共通用語集＝Presetの語数と「Presetを管理」（新しい版として保存、E-A） | 初期プロンプト未対応、ファイル別用語集（`RowGlossary`、E-A） |
| 話者分離 | 未対応（話者分離なしで実行）と表示 | 同左 |
| 出力 | 出力形式チップ（共通差分）、出力先フォルダ | 出力形式・出力先の個別設定（`InputOverrides`） |
| 詳細 | Preset/Policyの選択・作成、実行環境（detail） | ファイル別の詳細項目はない旨、実行デバイスの決まり方 |

`InputOverrides`はカテゴリごとに表示する欄だけを絞る（`fields`）。staged変更は既存の入力controllerにあるため、カテゴリや対象を切り替えても失われず、
どのカテゴリの「適用」も全staged項目を同じ規則（ロック済み行は除外、混在表示、空の形式は拒否）で反映する。

## 3. 変更ファイル

| 種別 | ファイル |
|---|---|
| 新規 | `features/expert/ExpertInspector.vue`（②の対象切替＋5カテゴリ）、`features/workspace/NormalSettingsCard.vue`、`features/transcribe/V1BasicSettings.vue`、`V1LibrarySettings.vue`、`V1OutputFolder.vue`、`features/shell/AppMenu.vue`、`assets/utteran.svg`（既存アイコンのコピー）＋`features/shell/appIcon.test.ts` |
| 削除 | `features/transcribe/V1Settings.vue`（内容を`V1LibrarySettings`/`V1BasicSettings`/`V1OutputFolder`へ分割。testid・処理は同一） |
| 変更 | `NormalWorkspace.vue`（v1形のみ再構成、legacy形は同一）、`ExpertWorkspace.vue`（v1形のペイン面）、`AppShell.vue`（v1形のアイコン・メニュー・52px）、`V1Job.vue`（`bare`、記録の折りたたみ）、`WorksetBar.vue`（`compact`）、`TranscribeInput.vue`/`InputList.vue`（`bare`）、`InputOverrides.vue`（`fields`/`bare`）、`styles/v1.css`（v1スコープのFreeze値）、`i18n/ja.ts`/`en.ts`（`ui3.*`のまとまった追加のみ。既存キーは不変） |
| 試験 | `e2e/fixtures.ts`（折りたたみを開く補助）、既存E2Eの操作手順（§5）、比較撮影 `e2e/ui3-recovery-capture.v1.spec.ts`・`e2e-preview/recovery-capture.spec.ts` |

## 4. Setup：第5案の段階式と現実APIの対応（後続の移植準備）

| 第5案の手順 | 試作の内容 | 製品の現在（`SetupWizard.vue`、束F） | 実API・状態 | 移植時の扱い |
|---|---|---|---|---|
| 1 ようこそ | 標準／カスタムの選択 | 「2. セットアップの内容」のトグル | — | 段階1に方式の選択を移す。方式切替でplanを変えない点は製品も同じ |
| 2 実行環境とモデル | GPU/ディスクの事実、デバイス、推奨モデル（標準）／エンジン・複数モデル・主モデル（カスタム） | 「1. 環境の確認」（診断の読取・再検出）＋「2. 内容」 | `GET/POST /api/v1/setup-diagnostics(/refresh)`、推奨はB8/B4 | 試作の`setupCatalog.ts`（合成表）は持ち込まない。候補・推奨・不可理由はserver応答だけ |
| 3 使用する機能 | 話者分離ON時のみ同画面でトークン状態・利用条件の同意（独立判定） | 「2. 内容」の話者分離スイッチと注記 | token状態・同意はB8 planの`consents`/credential preflight | 同意とトークンを独立に表示・判定（P1-1）。値は表示しない |
| 4 確認 | 差分の表（DL/容量/不明分）＋「インストールを開始」 | 「3. 計画の確認」（手順列挙・容量・同意） | `POST /api/v1/setup-plans`→`.../approve`→`POST /setup-operations` | 表形式へ。plan digest・approvalは製品の正本のまま |
| 5 実行 | 工程・失敗時の3手段 | 「4. 実行状況」（工程・再試行/再開・キュー再開） | `GET /setup-operations/{id}`、retry/resume、journal | 同一承認planのretry/resumeのみ工程保持（製品の既存判定を使う） |
| 6 完了 | 実行環境/モデル/話者分離の要約 | 既定値作成の結果＋「5. 実行の可否」 | `POST .../defaults`（create-if-empty）、`POST /readiness-checks` | Setup成功とready（B4判定）を分けて表示する現行方針を維持 |

移植手順（Intel受入後、同じbranch）: ① #95最新HEADへ同期し`SetupWizard.vue`の差分を確認 → ② 既存の`domain/v1/setup.ts` controllerの状態から「現在の段階」を導く薄いview adapterを作る（storeは変えない）
→ ③ 各段階をFreezeの見た目（ヘッダ「手順 n/4」、戻る/次へ、あとで）で表示し、`fsetup-*`のtestid・F-01〜F-06 E2Eを維持 → ④ 実WebView2で受入。
未接続の表示部品は今回作っていない（製品bundleに未使用部品を入れない）。

## 5. 試験・比較

### 5.1 比較画像の再現手順（同一条件: 1280×820、ja、ライト、緑、合成データ。英語ダーク・狭幅は別名）

```bash
cd frontend && npm ci && npm run build
UI3_RECOVERY_SHOTS=after npx playwright test e2e/ui3-recovery-capture.v1.spec.ts --project v1 --trace off
UI3_RECOVERY_SHOTS=after npx playwright test -c playwright.preview.config.ts e2e-preview/recovery-capture.spec.ts --trace off
```

画像は `frontend/ui3-recovery/<before|after>/`（git-ignored）。`freeze-*`＝第5案試作（レビュー帯は非表示、試作バナーは表示）、`product-*`＝製品v1。
変更前は基点`4d07f07`で同じspecを実行した。環境変数なしの通常実行ではこの2つのspecはskipされる。PRには代表画像だけを添付する。

### 5.2 独立レビュー（コード・設計差分）と対応

| 指摘 | 対応 |
|---|---|
| P1: 既存E2Eが折りたたみ・カテゴリで要素に届かない | `e2e/fixtures.ts`に表示だけを行う補助（`revealLibrary`/`fillOutput`/`inspectorCategory`/`openRunRecords`、`openSingleJobTools`は記録も開く）を追加し、操作手順だけを更新。安全・機能のassertionは変更なし |
| P1: 追跡中ジョブがない時にキュー停止が見えない | 「キューとサーバー上の記録」は、待機項目がある停止中キュー・切替不可の表示中も自動で開く |
| P2: 「詳細」が起動直後に常に開く | 一覧と復元選択の応答後にだけ判定（読込前の未選択では開かない） |
| P2: カテゴリ表示中の「共通に戻す」が他カテゴリも戻す／他カテゴリの未適用が見えない | 表示中の欄だけを戻す。他カテゴリに未適用の変更がある時は「適用」がまとめて反映する旨を表示 |
| P2: Preset未選択の案内の重複 | 言語/形式がある時だけ表示 |
| nit: メニューの選択状態の読み上げ、件数を含む見出し名、sticky位置、重複CSS | `menuitemradio`/`aria-checked`、件数は`aria-hidden`、44px、重複削除 |
| 残置: ②の「選択した{n}件」は選択数（送信済み行を含む）。個別設定の編集対象数は既存の「変更対象」「ロック中」表示で示す | Freezeの表記を優先 |

## 6. 受入結果・未実施

実施環境: Linux cloud、headless Chromium、合成store/runner（2026-11-27）。

| ゲート | 結果 |
|---|---|
| `npm run lint` / `npm run typecheck` | 合格 |
| Vitest | 60 files / 683 passed |
| `npm run build` | 合格 |
| 製品E2E legacy project | 73 passed（最終build） |
| 製品E2E v1 project | 105 passed・1 failed・4 skipped（skip＝比較撮影spec）。failedの`worksets-eb`（ExpertでPreset表示を開く手順の不足）を修正後、同spec 9/9 passed |
| 試作E2E（`playwright.preview.config.ts`） | 96 passed・4 skipped（比較撮影spec） |
| `tests/test_ui2_next_ui.py` | 20 passed |
| `tools/public_history_scan.py --worktree --fail-on-findings` | blocking 0 |
| `tools/check_powershell_bom.py` | 合格（.ps1変更なし） |
| 比較撮影 | before/after 各 product 12・freeze 20枚（未コミット、§5.1） |

途中の全体実行で`setup-f` F-03が1回失敗（Intel variant表示の待機）。基点`4d07f07`と本branchの単独実行ではどちらも合格し、v1全体の再実行でも合格したため、並列負荷時の一過性と判断（Setupは未変更）。
Python/core/schemaは変更していないため、uv lock・ruff・mypy・pytest全体・schema `--check`はCIに委ねる（stacked DraftではCIが起動しない場合があり、その場合は未実行）。
**実WebView2・Windows DPI/IME・native picker/D&D・実モデル：NOT_RUN。**

## 7. 保留事項（Intel受入後・契約変更が必要なもの）

| 項目 | 必要なもの |
|---|---|
| Normalのモデル選択 | 共通overrideに`/asr/model`（B5 registered leaf）を許すか、Preset切替を「モデル選択」として見せる設計判断 |
| 話者分離・初期プロンプト | v1 worker/B3の対応とB5 leafの登録。現状は未対応表示 |
| 単一の「開始」ボタン | resolve tokenの期限・CAS・unknown時停止を保ったまま確認と投入を1操作にするには、server側で「確認して投入」を原子的に扱う契約が要る |
| メニューのヘルプ・ログ/診断ダイアログ・修復と初期化 | 製品側の実装（About情報源、ログ/診断の安全なexport、修復ランチャー）。現在は設定画面のログ欄だけ |
| Setupの段階式 | §4の手順（#95同期後） |
| 最終統合 | #95最新同期、意味的差分の確認、最終CI、実WebView2受入、#94の撮影 |
