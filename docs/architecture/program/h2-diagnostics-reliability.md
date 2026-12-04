# Utteran 束H・H2-A 診断、ログ、実行制御

開発版 0.1.74。作業基点は Draft [#106](https://github.com/zawa356/Utteran/pull/106) の `a4437449df0b56e64b1f8cd5631e538a50116cc4`（`docs/h-stabilization-roadmap`）。作業ブランチは `codex/h2-diagnostics-reliability`。[正式実装指示](https://github.com/zawa356/Utteran/issues/104#issuecomment-7398295933) · [H1台帳](h1-findings.md) · [修正計画](h1-remediation-plan.md)

## 固定基点の検証

| ワークフロー | 結果 |
|---|---|
| Full | F-06の同一アサーションで2回連続失敗、各61 pass / 1 fail。 [初回](https://github.com/zawa356/Utteran/actions/runs/47005575308/job/143909689485) · [再実行](https://github.com/zawa356/Utteran/actions/runs/47005575308/job/144002369258) |
| Native | [PASS](https://github.com/zawa356/Utteran/actions/runs/47005575419) |
| Historical | [PASS](https://github.com/zawa356/Utteran/actions/runs/47005575339) |
| Lightweight | [PASS](https://github.com/zawa356/Utteran/actions/runs/47005568891) |

## 指摘への対応

| ID | 変更と根拠 |
|---|---|
| H1-01 | B3の親が明示した場合に限りWorkerが型付き診断を送る。通常ログにジョブ／試行ID、構成、段階、固定エラー分類、終了・取消・回収状態、型付き観測を記録。旧Workerでは取得不能を示す。公開状態投影とstdout framingを維持。 |
| H1-02 | Setup smokeと実ジョブで同じnative観測を収集する。入力サンプル数・時間・PCM16無音、VAD設定とnative発言区間数、native・VADバイナリのdigest、モデル／動的ライブラリのメタデータidentity、Vulkan/OpenVINO runtime identity、終了コードとroute／markerを比較できる。モデルのメタデータidentityは内容digestの代わりではない。 |
| H1-03 | stderrの正常EOF、読取障害・停滞、stdin障害、非ゼロ終了を区別する。パイプや子の終了を証明できない場合は成功判定をせず、所有権を回復用に保留する。 |
| H1-04 | Setup reportの保存状態と相対ファイル名を、選択した試行のレコードに結び付ける。書込失敗、開始／終端レコードなし、連続番号の欠損、ローテーションを扱う。B8 journalは終端状態の根拠として保持。 |
| H1-05 | Normal・Expert・履歴のジョブ詳細とSetupの失敗詳細／履歴に、サーバーで選んだフォルダをOSで開く導線を追加。所有するジョブ・試行IDから検索し、相対ファイル名と検索IDを表示する。 |
| H1-06 | 任意のrawログが書き込めない場合も元のnative成功／失敗を保持する。保存結果は固定の警告で追跡。 |
| H1-07 | JobとSetupの準備をロック外で行い、停止判定・試行確定・active公開を調整。準備中の停止では子を起動せず、確定済みは協調取消へ進む。 |
| H1-17 | 実ジョブと同じprofile側で、FFmpegの起動を入力なし・5秒上限で確認する。欠落／起動不能を入場・readinessで分類し、デコード失敗を実ジョブの診断で区別。B4の音声fixtureによる推論証拠をそのまま保持する。開始前検査の公開理由は既存の `candidate_unavailable`。 |
| H1-18 | 作業セットの初期化中／中断を固定分類に変換する。初期化側の `auto_vacuum` が先にSQLiteヘッダーを書いても、バージョンとスキーマの有無を同一の読取スナップショットで判定する。読取によるDB作成なし。未知schemaと既存データは保持。 |
| H1-21 | legacyの起動／読取／wait障害を固定分類で記録し、終了確認までqueue slotを保持する。子を確認後、内外の終端を同期する。 |
| H1-23 | 再観測例外を処理し、子終了が確認された場合にfence付き終端へ進む。DB終端確定と工程完了をログで区別する。fence失効・commit不能・未確認子では既存の回復境界を適用する。 |
| H1-28 | 下記の追補。 |

## 保存先とログ導線

- **通常ログ。** GUIが実際に選択したログフォルダの `app.log`（1ファイル10 MiB、最大5世代）。GUIの設定した保存先、既定またはstartup fallbackを使用する。日数・合計容量は既存の起動時管理に従う。Normalのジョブ状態・Expertの詳細／結果・履歴から「ログフォルダを開く」を選び、表示されたファイルと試行IDを探す。同じジョブの複数試行では対象試行を選択する。
- **Setup。** データroot側の `logs/setup/setup_<operation ID>.jsonl`（256 KiBと前1世代、整理基準30日・400ファイル・16 MiB）。失敗詳細またはSetupのログ履歴から操作と試行を指定し、相対ファイル名と試行IDを参照する。POSIX新規ファイルは0600、ディレクトリは0700。Windowsはrootの継承ACLを使用する。 [保管・保持仕様](../ui3/setup-diagnostics.md#25-保存先保持方針)
- 保存できなかった、期限切れ、回転で消失した等の理由を特定できない場合はログを取得できない状態として扱う。通常ログは実際に保持されたアプリログを有界読取りし、dispatcherの記録しか見つからなければWorker観測の欠落を表示する。Setupの書込失敗件数は稼働中のみ観測できる。再起動後はレコード欠損・保持状態から判定し、記録のない書込失敗原因は推定しない。
- 新規の型付きnative観測は私有ログに記録する。公開応答に使用するのは固定分類、ID、相対ファイル名、利用可否。生stdout／stderr、コマンド、例外の任意文、入力パスと本文は新規B3観測に含めない。

## H1-28 追補 — F-06 初回Setupの既定値復元

#106のFull CIは、両試行で `fsetup-defaults-created` の可視性確認中に共通fixtureの `wizard-close` locator handlerが介入した。通常テスト用の自動「後で」が、復元後の初回ウィザードまで閉じる競合だった。固定基点の通常実行ではPASSした。固定基点の別コピーで復元時の `GET /api/v1/setup-operations/*/defaults` だけを1秒保持すると、自動「後で」のクリックから同じアサーション失敗に至った。復元時、操作一覧の取得からdefaults照合までの間は「後で」を表示できるため、タイミングで再現が変わる。この遅延は再現用であり、製品や本試験の待機時間には反映していない。永続Setup終端を画面復元前に観測しており、H1-23とは異なる経路。

F-06だけが既存 `keepFirstRun` fixtureを利用し、初回の「後で」と復元時の「完了」を明示操作する。成功時までブラウザーを離脱し、復元前はサーバー上で既定値が未作成であること、復元画面で作成・readinessが見えること、再読込後もPreset/Policyの同じID・revisionが1組だけ残ることを確認する。復元後のSetup書込が承認済みdefaultsの1回であることも検証する。既存設定の保護、同時作成、応答喪失はサーバー試験7件と画面制御の単体試験39件で確認した。Node 22と固定Chromiumで修正版の単独試験、同じGET遅延を使った対照試験は各1件PASS。統合前のCI相当shard 2は62件PASS、skip／flakeなし。統合後のF-04・F-06・F-07は3件PASS。

## 全診断経路の照合

| H1 エラー経路 | 記録と参照先 | 対応・後段検証 |
|---|---|---|
| 起動・WebView | 起動拒否はstderr／packaged通知。GUI起動後の既存診断は通常ログ | 既存経路。拒否時は他の所有者のrootに書き込まない。実WebView2および通常ログ書込不能の運用確認は後段 |
| 既定legacy GUI | CLI進捗とプロセス内の状態。通常ログをジョブIDで照合 | H1-21。読取・wait例外の回収、未回収時に次のheavy処理を開始しないことを確認 |
| CLI | 端末、通常ログ、個別manifest。生ログは従来の明示オプトイン | H1-06。診断I/O失敗時にも元の子結果を保持 |
| 環境・検出 | Setup診断レポート、固定probe分類／キャッシュ | 既存経路。実機固有のprobe値、失敗時のWindows診断はH2-B/H6 |
| B4 bridge、B5/B7入場、readiness | GUIのreadinessと固定issue、B4の私有証拠 | H1-17。FFmpegの実行可否とB4推論の証拠は別に扱う |
| B8 Setup・smoke | 操作別ローカルログ、B8 journal、選択試行の診断レポート | H1-04/05/23。ログと永続状態を照合 |
| API、DB、イベント | 固定エラー、B9時刻・試行、通常ログ | 既存境界。DB書込失敗やfence拒否はH1-23回帰。全DB障害の追加計測は後段 |
| dispatcher・回復 | 通常ログと永続状態 | H1-01/07/23。準備中停止、子終了未確認、終端未確定を区別。Setupの試行確定前は通常ログの操作IDを参照。H1-08はH4候補 |
| B3 Worker・IPC | 親の試行別診断、通常ログ | H1-01。プロセス境界に型と上限を設定。公開イベントは固定分類 |
| FFmpeg | CLI／Workerの変換段階、子終了分類 | H1-01/17。個別入力のデコード可否は実ジョブの結果から判定 |
| ASR・VAD | 通常ジョブとSetup smokeのローカル観測、従来のCLI manifest | H1-01/02/03/06。ネイティブ実経路の根因はH2-B、修正はH2-C |
| 話者分離・統合 | 設定、実行段階・固定分類、Setupのsmokeレポート | H1-01。Windows実ジョブのXPU到達、device証明はH2-B |
| モデル・変換・build | Setup工程記録、既存buildログ、CLI端末 | H1-06。raw保存失敗が変換失敗を覆う経路を修正。Windows buildの証拠は後段 |
| 成果物・入出力 | manifest、固定artifact分類・SafeFs結果 | H1-01。実成果物はH2-B。Windows再出力・成果物削除・外部成果物起動の既存制約を適用 |
| 作業セット | HTTP固定分類、既存復旧案内 | H1-18。読取で初期化せず、既存データと未知schemaを保全 |

## 検証と残件

- サブエージェント6体が担当を分けて作業した。Worker／IPC、Core／native／FFmpeg、Setup／dispatcher／legacy制御、F-06、GUIログ導線／作業セット、診断の機密保護と終了・回復の独立レビュー。共有契約、固定基点、統合、試験、GitHubへの反映はメイン担当。
- 停止barrier（Job、Setup）、Setupの再観測例外、legacyのwait障害は固定基点でFAILを確認した。新しい試験は終了未確認、取消競合、終端commit失敗、fence失効、後続Jobと再起動も確認する。制御関連は356件PASS、Windows専用3件skip。主な対象は `tests/test_b7_jobs.py`、`tests/test_b8_setup.py`、`tests/test_f_setup.py`、`tests/test_gui.py`。
- 回転ファイル・別試行・別root、Setupのログ破損／書込不能、strict IPC・終了コード・応答欠損、合成VAD無音／短尺、FFmpegの欠落・起動不能・入力失敗、raw書込不能、作業セットの中断と読取専用経路を対象試験で確認。初回統合候補では同時bootstrapがヘッダーだけを見て `store_schema_unsupported` になる競合が再現した。既存の並行試験を使い、ヘッダーだけの場合の決定的な回帰を追加した。診断が失敗した試行の状態を書き換えず、本文や入力パス等を新規の型付き記録に含めないことを確認した。
- Linux／win32のmypy、Ruff、offline schema 8件、lock、PowerShell BOM、フロントエンドlint・型検査・718単体試験・build、npm production auditを確認。製品Playwrightの最終全数とWindows pytest・NativeはDraftのActionsを参照する。
- 子孫終了を証明できない場合、直接のWorker／Setup子PIDが消失しても、再起動時に `recovery_launch_unconfirmed` を維持する。安全な証明のない強制解除手段は提供されていない。実機で該当する場合は **BLOCKED** と記録し、DBやキューを変更せずオーナーへ引き継ぐ。
- Windows IntelのVulkan/XPU実処理、WebView2からのファイルマネージャー操作、継承ACL・複数プロセスでログを共有したときの回転、および実機のFFmpeg・モデル・DLLは **NOT_RUN**。候補と資産の差分がある場合、メタデータidentityだけでファイルの同一内容を認定しない。

## H2-B Windows Intel 限定検証

判定は **NOT_RUN**。2026-12-01の既存rootではSetupとreadinessがPASS、GUIジョブがFAIL。独立Worker診断では期待経路 Vulkan/Vulkan、観測 unknown/unknown、双方のmarker数0で、音声変換は通過した。GUI失敗との同一性とGPU実経路は未確定。 [#104](https://github.com/zawa356/Utteran/issues/104) · [#22](https://github.com/zawa356/Utteran/issues/22)

1. H2-A DraftのオーナーレビューとH2-Bの着手指示を待つ。候補の最終SHA、0.1.74、リポジトリorigin、GUIとIntel profileが同じ候補由来であることを確認する。Windowsで起動する前に旧GUIおよび同じrootを使う処理が停止していることを確認する。
2. 既存の検証用rootと通常の `TEMP`/`TMP` を使う。既存profileのlock・実行元、モデルとnativeバイナリの復元可能な識別情報を記録する。候補への同期が必要な場合は、既存の[同期と起動元確認手順](../ui3/setup-diagnostics.md#64-profile-と-gui-環境を新コードへ同期正規手順)に沿って対象Intel profileとGUI環境だけをlocked同期する。両環境のPythonで `-I -B tools/check_runtime_origin.py --role gui|profile --expect-root <checkout>`（実行環境に応じて片方のrole）を実行し、`ok=true`、候補の `expected_head` と `trees` のSHA、診断revision 4を確認する。結果が一致しなければ再現を開始しない。
3. GUIから前回と同じIntel構成（Vulkan ASR、同じモデル・VAD・XPU話者分離・出力設定）を選ぶ。Setupの簡易試験とreadinessを確認し、操作ID・試行ID、選択ルート、検証結果を控える。共有キューの状態を確認し、必要なら利用者が明示操作で再開する。
4. GUIの通常ジョブ経路で、同一の非機密fixtureを実行する。ジョブと試行を特定し、成功／失敗、成果物、XPU到達の証拠を記録する。公開面へ入力・本文・個人パス・生ログを貼らない。
5. 画面から該当試行のログフォルダを開く。Setupと実ジョブの実効設定、資産・runtime identity、音声前処理／VAD、nativeの終了値、期待／観測ルートとmarker数を照合する。記録なし・期限切れ・利用不能はその状態を記録する。失敗を再試行した場合は旧試行と新試行を区別し、履歴再読込後も照合する。
6. 確認した事実と未知値を分けて #104/#22 に記録する。VAD無音、native未起動、プロセス異常、route証拠不足を区別し、根因を支持する証拠が揃った段階でH2-Cへ引き継ぐ。H6の総合受入は別途実施する。

## 後続への引継ぎ

#100 UX-021（P1）の真の初回SetupはH3で扱う。1回の明示操作を設計する際は、初回の判定、先行ジョブが存在しないことの確認、queue revisionと承認／冪等性、単一heavy枠の保護を同じ制御境界で検討する。共有キューに既存ジョブがある場合は明示再開が必要。
