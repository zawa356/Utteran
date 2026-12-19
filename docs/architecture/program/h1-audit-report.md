# Utteran 0.2.0 束H・H1 全体監査

実施日 2026-12-03 JST。進捗の正本は [束H #105](https://github.com/zawa356/Utteran/issues/105) と [ロードマップ #17](https://github.com/zawa356/Utteran/issues/17)。根拠・優先度・エラー経路は [指摘台帳](h1-findings.md)、実装単位と受入は [H2〜H5計画](h1-remediation-plan.md)。

## 所見と基点

- 既存rootのWindows Intel Setup／readinessはPASS、続くGUI実ジョブと診断性はFAIL。#104の独立Worker診断で期待Vulkan/Vulkanのmarkerが双方0と確認された。GUIと直接診断の同一性、marker欠落の原因、実行デバイス、実XPU話者分離は未確定。起動／資産、音声・VAD、実行証拠、終了を同じ試行で追えるようにするのがH2の最初の仕事。 [#104](https://github.com/zawa356/Utteran/issues/104)
- H2では、失敗時の証拠とログ導線（H1-01）、Vulkanの切り分け（H1-02）、Setup終端時の観測失敗で共有枠が残る経路（H1-23）を優先する。H1-23は合成故障注入で確認した。監査範囲でP0は確認されなかった。
- Freezeの画面・操作構造は製品v1へ概ね移植済み。Setup方式往復の選択消失、追加Setup完了時の遷移、出力先既定、ログダイアログはH3。作業セット等の後発機能や既存安全制約による差は受入時の前提として扱う。
- 監査開始時、リモートの [#106](https://github.com/zawa356/Utteran/pull/106) と `docs/h-stabilization-roadmap` はともに `b10468c9864fd330daeed6decac39d02278204cb`。baseは [#103](https://github.com/zawa356/Utteran/pull/103) `0ba180a95d2763ef37f9eb9a6ed74a3e03132cb6`（0.1.73）。差分は文書10件。mainは `f859a5d6345f4a824de5c43f6b8f1baa77688d78`（0.1.69開発版）。環境の作業ツリーは開始時cleanでmainと同じSHAだったため、#106開始SHAの別worktreeで調査した。Build、テストと故障注入は合成データ・独立scratchのみ。

## 実施範囲と深度

| 領域・実担当 | 確認済みの範囲 | 残る検証 |
|---|---|---|
| A UI/UX（`a_ui`） | Freeze固定基点との画面・操作・API接続比較。下記対象とUX-001〜032。Fの合成実画面も参照。 | 実WebView2、DPI、IME、native picker/D&D、全画面の実機判定。 |
| B Core（`b_core`） | CLIのfaster-whisper CPU/CUDA、whisper.cpp CPU/Vulkan/OpenVINO/OpenVINO+Vulkan、OpenVINO GenAI CPU/GPU/NPU、エンジン別VAD。v1 B4/B3の選択レシピ、ローカルcommunity-1 CPU/CUDA/XPU、audio/FFmpeg、モデル管理、Windows adapter・profile/venv・native証拠、Setup smoke→readiness→B7再検査→Workerを静的追跡。Rustのhandle/identityとPOSIX再出力、Windows明示拒否、wheel同梱条件も照合。 | 実音声と全profileの実推論、Windowsでの資産・DLL・条件の同一性、特異FS・配布署名・新規root。 |
| C 制御（`c_control`） | 下記B1〜B9と所有権。JobとSetupの停止競合、Setup終端の観測例外を、実クラスとstub DB/子の合成ケースで実行確認。 | Windowsの子確認・終了、実データ復元、ACL、実WebView2。 |
| D 障害・診断（`d_diagnostics`） | 台帳の全経路群を入口→分類→保存→GUIで照合。Bと独立にVulkan markerとVAD分岐、AとGUI導線を確認。ソースの例外・境界、既存試験、#104の実機事実を使用。 | 各故障の実端末での発生頻度、保存先とログ健全性、実機診断による根因の証明。 |
| E 品質・負債（`e_debt`） | frontendのimport到達と依存宣言、profile、Setupの責務、DB・通信の重複を確認。作業セット初期化中断の500を合成SQLite・FastAPIで確認。現行CLIで利用するonnxを使用確認。 | 外部開発手順でのdev依存利用、実配布サイズ・GPU/Windowsの負荷。 |
| F テスト・CI（`f_tests`） | CIの実測、Python対象試験、既存Playwrightの合成レンダリングを下記に記録。AのSetup選択の差を独立した合成ブラウザー試験で確認。 | 旧間欠失敗の統計、実ホスト・実GPU・配布の受入。 |
| G GitHub・文書（`g_docs`） | 主要文書、全open Issue/PR、重複Draftと保存すべき受入残件を下記で照合。 | close・統合・公開には後続の証拠と判断が必要。 |

A〜Fを同時に実起動し、空いた枠でGを起動した。各担当は固定基点で読取・検証を行い、監査担当が重要経路の行番号・評価を再確認し、重複の集約、文書とGitHubの反映を担当した。

### B1〜B9と運用境界

| 範囲 | 現行証拠と境界 |
|---|---|
| B1 DTO、B2 Core | `src/utteran_contracts/base.py:24–99` と `src/utteran/application.py:34–119`。DTOの依存方向・値なしエラー、Coreを明示設定で呼ぶ境界。 |
| B3 IPC、B4 capability | `worker_client.py:184–243,276–374` と `job_admission.py:679–753,911–935`。profileの子、framing・ID・終了・成果物証明、readinessのidentity再確認、拒否時の無断fallback禁止。 |
| B5 API、B6 DB | `src/utteran_gui/api.py:213–273`、`app.py:226–259,353–364`、`src/utteran_control/store.py:494–579,1042–1106,1468–1565`。既定legacyと専用rootのv1 opt-in、OS lock・先bind、session/Host/Origin、一方向DDL、失敗時のlease保持。 |
| B7 Job、B8 Setup | `src/utteran_control/job_repository.py:637–755,920–1005`、`setup_repository.py:378–455,886–918,1090–1187`、`src/utteran_gui/execution_gate.py:15–35`。不変snapshot、冪等再照合、承認・期限、単一heavy枠、CASとfencing、協調取消、未確認所有者の回復。停止競合と終端例外は台帳。 |
| B9 イベントと履歴 | `src/utteran_gui/events_api.py:118–205`、`src/utteran_control/events_repository.py:239–305`。commit済みoutbox、epoch/cursor、同一読取snapshot。製品v1ボードはGET polling。 |
| 出力・データ所有権 | `src/utteran_gui/job_runtime.py:118–152,208–223`、`job_artifacts.py:23–42,86–129`、`src/utteran_control/deletion_repository.py:341–360,417–435`。旧キューidleからの所有移転、成果物の所有・digest、墓標を書けるパスの限定。成果物削除・外部起動・Windows再出力には既存の拒否契約がある。 |

## Design Freeze 第5案との対照

Freeze [1f72f28](https://github.com/zawa356/Utteran/tree/1f72f28f6fac51cb76e0b5e8aaeda0f2911b2abd) と製品 [0ba180a](https://github.com/zawa356/Utteran/tree/0ba180a95d2763ef37f9eb9a6ed74a3e03132cb6) を比較した。移植の技術的経緯は [移植記録](../ui3/design-freeze-port.md)。

| 対象 | 確認結果と残件 |
|---|---|
| Normal／Expert、選択と焦点 | Normalは2→1列・1件のフロー。Expertは3/2/1切替、F6/Shift+F6、IME/モーダル除外、resize、Inspectorの共通／選択・由来。狭幅の長パス・情報密度は #76。 |
| 初回・追加・修復・再検証 | B8承認・実行に接続、初回用シェル、実行中・結果不明の保護。方式往復、共有キュー開始案内、容量・工程、完了後遷移、ログ導線は台帳。試作の修復ランチャー／初期化は製品にない。 |
| キュー、結果・履歴、画面遷移 | CASと明示pause/cancel/hold、終端のキュー自動除外と履歴保持は製品設計。結果と履歴は別タブ。出力数と進捗は現在のB7契約。読上げ順、キュー密度・操作案内はH3。 |
| 設定、プリセット、用語集、モデル | Normal単面、Expert分類、B5へのPreset/用語集・E-B作業セット。Preset入出力は未契約。モデル管理はSetup導線。部分対応の表示と将来の資産追加を区別。 |
| 共通ダイアログ、テーマ・CSS・文言 | ログ/About、入力除去、token削除、Preset/用語集、作業セット、再実行・再出力・履歴削除を静的確認。移植CSSはv1のみ。製品の既定青は移植記録に明記。日英辞書のキー一致と動的文言の実機確認は別証拠。 |
| 接続 | サーバー設定のmetaからAPIモードを設定。v1は明示起動、v1処理はB5/B7、SetupはB8。既定CLI／GUI経路も別に確認。 |

### #100 UX-001〜032

「実装済み」は固定候補で確認できることを示す。実機受入は各IDに対応する [#100](https://github.com/zawa356/Utteran/issues/100) と [#22](https://github.com/zawa356/Utteran/issues/22) の証拠を要する。

| 判定 | IDと残件 |
|---|---|
| 実装済み／合成または静的、対象実機未受入 | 001 短文、002 選択強調、003 選択肢説明、004 GPU診断文、005 GPU階層、006 モデルselect、008 配置、009 話者数配置、010 条件付き認証、012 登録/skip、013 初回シェル、015 同義反復、017 概要・詳細、018 開始ラベル、027 v1の旧UI誘導解消。 |
| 意図した設計・配置改善済み | 011 資格情報と同意の独立。 |
| 部分対応 | 014 容量内訳、016 build/再利用の説明、019 Setup詳細あり・実ジョブ欠損、020 共有キュー文言、022 工程/モデル名あり・実進捗残、023 工程短文化・実機再照合、024 Setupレポートあり・直接導線残、025 77件の改訂・動的文脈残、026 既存root Setup PASS・実ジョブ診断FAIL、028 初回ホームのみ、032 メモリラベル・時刻と折返し確認。 |
| 未対応／保留 | 007 モデル拡充、021 開始後の共有キュー手動再開、029 入力親フォルダの既定。 |
| 実機FAIL | 030 ログダイアログ描画、031 実ジョブの診断性。 |

## 検証と証拠

開始時の既存CIはGitHub Actions APIでworkflowとjob conclusionを確認した。件数はActionsジョブ数。Historicalのskipは条件分岐。ダウンロード用署名URLが403だったため、各ランの試験総数はrun/jobの結論やPR記録と区別する。

| 対象 | CI | Native | Historical | Light push |
|---|---|---|---|---|
| #106開始 b10468c | [46620580785](https://github.com/zawa356/Utteran/actions/runs/46620580785) 19成功 | [46620580749](https://github.com/zawa356/Utteran/actions/runs/46620580749) 5成功 | [46620580622](https://github.com/zawa356/Utteran/actions/runs/46620580622) 1成功・3skip | [46620434015](https://github.com/zawa356/Utteran/actions/runs/46620434015) 6成功 |
| #103 最終 0ba180a | [46601082750](https://github.com/zawa356/Utteran/actions/runs/46601082750) 19成功 | [46601082643](https://github.com/zawa356/Utteran/actions/runs/46601082643) 5成功 | [46601082662](https://github.com/zawa356/Utteran/actions/runs/46601082662) 2成功・2skip | [46601076069](https://github.com/zawa356/Utteran/actions/runs/46601076069) 6成功 |

- 合成Linux/Python 3.12.14で `test_setup_diagnostics_101.py`、`test_whisper_cpp_private_staging_101.py`、`test_backend_foundation_e2e.py` は111 pass・6 skip（Windows junction、8.3名）・deprecation warning 1。既存実データとprofileは使わなかった。
- 製品frontend build PASS。JS chunkサイズ警告あり。モデルなしの既存合成経路はB5/B8→queue/readiness→B7受理を確認するが、profile CLI、B4、native、runnerには代替が入る。実プロセス境界の決定的fixtureとH6の実機を組み合わせ、同じ設定・資産と失敗証拠を照合する。
- Linux Chromiumの製品対象20ケースは初回18 pass・2 fail。通常layoutの1件は監査probeとtrace出力競合し、出力分離・固定Chromiumで3回ともPASS。任意Expert撮影は30秒でtimeoutし、固定Chromium・撮影のみ60秒上限で1 pass。これで対象20ケースすべてにPASSを確認。設定はscratch内のみ。製品の別probe 1 passでモデル選択の消失を確認。Freeze固定版の同一lock Chromium 153は7 pass（比較撮影6、選択保持1）。当初のsystem Chromiumでは試作faviconの404がconsole assertionにかかった。
- 撮影でNormalの2列・英語dark、Expert 1280/1100、Setup初回・確認・待機、設定・キュー・結果／履歴を目視。Normalの作業セット／パス・Preset／Policy・開始可否、Setup容量未算出と明示再開、結果表の出力数を比較した。キュー投入状態や詳細の展開条件が異なるため、比較は画面構造と確認状態に限る。
- full CIの18必須ジョブを集約、製品Playwrightのshard同一性検査とflake拒否、既定retryなし、Windows PID-file/B6の反復、3 OS nativeとwheelの各ゲートを確認した。mainのclassic branch protectionはAPI 403で設定未確認。Rules APIで対象のrequired status checksを確認できなかったため、H5で運用設定を照合する。#45/#54/#70は過去の間欠失敗を追跡し、今回の少数実行で解消扱いにしない。 [CI定義](../../../.github/workflows/ci.yml) · [ゲートの運用](../backend/testing-and-operations.md)
- #101のTEMP別名の修正は固定候補の合成テストと#104に記録された既存rootの実機Setupに証拠がある。Windows Intelの通常GUIジョブ、新規root、実WebView2操作、ログ健全性・GPU経路を今回のLinuxで合格扱いにしない。以前の#95の合格は当時の記録。

## GitHub・設計文書の整合

開始時のopen 45 Issue、9 Draft PRを照合した。各Issueで監査後に追う場所は以下のとおり。

| 対象 | H1の判定・引継ぎ |
|---|---|
| #17 #18 #21 #105 | #17が現在の入口、#105が進捗。#18/#21の旧フェーズは依存関係として参照。H1成果物と次工程を#105へ。 |
| #104 #101 #90 #92 | #104の監査を台帳へ。#101の既存root Setup部分PASSと後段の失敗を分ける。#90/#92の実装は#95経由で継承し、現候補の受入は#22。 |
| #89 #61 #10 #11 | CUDA初回検出、旧CUDA原因消失、依存更新・smoke、PowerShell cp932を追跡。現行診断に接続し、過去版と現候補での発生を区別。 |
| #96 #100 #76 #1 #6 #12 | FreezeとUI残件は#100/#96へ集約。#1のv1用語集/Presetは接続済み、CLIの導線・実用効果は別。#6は診断・推奨と実操作を分ける。#12 GenAI遅延取消はlegacyの残件。 |
| #19 #27 #45 #54 #70 | #19の調査と技術選定は整理候補、既定legacyの操作と実機信頼性は継続。#27はCI修正・反復の実装済み候補。#45/#54/#70は間欠系としてF/H5へ引継ぎ。 |
| #77 #82 #86 #87 #59 | 作業セット／再出力とRustは実装・受入を分ける。POSIXとWindowsの証拠は別。Windows再出力・成果物削除の拒否は維持。 |
| #22 #15 #55 | #22でWindows操作、実GPU、native FSの対象を保持。#55 W-06/W-11は実切断・migration途中停止。#15は配布と旧手動ケースを対象候補SHAと分けて追う。 |
| #94 #7 #8 #16 | H7で日英公開資料、SAC/WDAC、署名・native配布、公開物privacy。リリース手順の旧版手動編集箇所とnative CI説明を現行へ同期する。 |
| #2 #3 #4 #5 #9 #13 #14 #63 #98 #99 | 話者品質、評価fixture、キャッシュ、言語・AMD・並列化・engine再設計の別バックログ。束Hの受入条件へ新規に加えない。 |

- 現候補の連鎖は main ← #95 ← #97 ← #102 ← #103 ← #106。#88（`14dfaecd`）、#91（`357dac29`）、#93（`127509d8`）は `git merge-base --is-ancestor` で #95 `a56dcf3` の祖先と再確認。最終ツリーにもRust基盤、F Setup/B4、GのIntel/XPUが残る。#95のVulkan/OV/CPU・XPUと実出力は当時の受入。Windows native再出力は拒否、DPI・native D&D・任意resize・最終GUI一部とCUDAは未完。 [#95](https://github.com/zawa356/Utteran/pull/95) · [Intel記録](../ui3/intel-windows-acceptance.md) · [統合記録](../ui3/windows-integration-acceptance.md)
- #23の実差分は未採択の旧ADR-001。採択は [ADR-003](../../adr/ADR-003-ui-frontend-stack-and-host-boundary.md)、再照合は [UI-1記録](../ui1/README.md)。#19と#23は歴史参照として整理候補。全Draft・Issueは現状態を維持する。 [#23](https://github.com/zawa356/Utteran/pull/23)
- 要件定義、ユーザー確認事項、AISTATE、architecture、backend、program roadmap、UI-3の先頭と後段の旧「現行」を照合した。backendの interfaces／persistence-recovery はlayout v7の時点の説明を含む。固定候補のB8付きruntimeが使うのはlayout v8（`job_runtime.py:144–148`）。承認済み目標はIssue/ADR/Freeze、実装事実は固定コード/schema、受入は固定候補の実測を正本とする。 [Architecture索引](../README.md)
- #104の正式な事実と仮説、#100の実機追補、#101の修正、#15/#22の環境境界を各本文・台帳から辿れるようにする。旧ユーザー確認事項のA-2〜5（削除・重ねインストール等）、B-1〜4（検出・実ジョブ等）、C-1〜4（画面と入出力）、D-1〜7（ZIP/移設/USB等）、E-1〜2（CUDA配布）を#15へ対応付ける。旧版のPASSを現候補へ引き継がない。

## H1の境界

製品、版、実機データ・検証環境は読取対象。診断や制御等の修正は [後続計画](h1-remediation-plan.md) の着手単位に引き継ぐ。Vulkan根因、未実機の受入、過去の間欠失敗の解消、公開判断は保留。
