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

## 独立レビュー追補（2026-12-07）

#107の候補 `5c3f699` に対し、サブエージェント5体が領域別に読取専用で独立レビューした。対象はWorker／IPC、Core／native／FFmpeg、Setup／dispatcher／復旧、GUIログ導線／作業セット／F-06、機密保護／網羅性。統合と修正はメイン担当。機密保護、GUIログ導線、作業セット、F-06に確認済みの欠陥はなかった。F-06は、弱体化（timeout延長・retry・skip・assertion削除）がないこと、復元中の自動「後で」が原因であることをコードで再確認した。確認済みの欠陥は次のとおりで、いずれも修正前FAIL・修正後PASSの回帰試験を追加した。

| 指摘 | 欠陥 | 修正 | 回帰試験 |
|---|---|---|---|
| H1-01/23 | 子孫回収未確認の予約終了値が3だった。WindowsのMSVC `abort()`（GGML_ABORT、`std::terminate`）も3を返すため、通常のnative異常終了で共有heavy枠が再起動後も保留されたままになる（Setup smoke、Worker） | 予約値をPython・`abort()`・sysexits・シェル慣習・シグナルと重ならない86へ変更（既存CLIもモデル系エラーで3を使う。[b2互換表](../b2/compatibility.md)）。回収未確認の判定条件は変えない | `test_capability_smoke_native_abort_exit_is_an_ordinary_failure`（2件）、`test_native_abort_exit_code_is_an_ordinary_crash` |
| H1-21 | legacyで直接の子が終了した後、stdoutを保持した子孫が残ると、取消も効かずジョブと枠が保持され続ける | 枠はEOFまで保持したまま、CLI自身のPOSIXプロセスグループを停止する。Windowsは親終了後に木を限定して停止する手段がないため、待機を継続し、GUI終了時のJob Objectで終了する | `test_legacy_descendant_holding_stdout_does_not_hold_queue_forever` |
| H1-01 | 診断が件数上限64を超えると、Workerの終端エラーが `oversized_message` に置き換わる | 種別ごとの最新を保持し、超過数を `diagnostics_over_limit` に記録 | `test_excess_diagnostics_keep_the_worker_terminal_error` |
| H1-01 | 親の処理・検証期限による取消が試行ログに残らない | `parent_timeout` に固定コードを記録 | `test_parent_validation_timeout_is_recorded` |
| H1-03 | native終了未確認の記録が後続の取消／失敗記録で上書きされる。進捗コールバック経由の取消を失敗と分類する。子の終了後のstdin書込失敗でパイプ閉鎖の確認を省く | 未確認記録を最後に残す。取消を取消と分類。終了後は通常終了と同じパイプ確認を適用し、閉じなければ回収未確認 | `test_native_unconfirmed_exit_is_the_last_native_record` ほか2件 |
| H1-05 | Setupログ履歴が最も古い操作を既定選択する | 作成日時の新しい順に表示 | フロントエンド `logFolder.test.ts`（ジョブ・Setupのログ応答の固定名、他試行・他操作・パス・回転範囲外の拒否、13件） |

レビューで挙がった未修正の懸念（いずれも再現なし、または後段で扱う）:

- WindowsでGUIが `app.log` を読む間に回転が重なると、その1行の書込が失われる可能性がある。過去の実行が別のログフォルダ（startup fallback等）に書いた場合、現在のフォルダにないため「記録なし」と表示される。H2-Bで確認する。
- Setupのログフォルダを開けなかった場合、履歴画面に相対ファイル名が出ない（失敗詳細では表示される）。H3の文言・導線整理で扱う。
- FFmpegの実ジョブ時の非ゼロ終了は、起動不能とデコード失敗を区別せず `decode_failed` とする。起動不能は入場時の `-version` 検査で別に分類される。
- `vad_min_speech_ms` / `vad_min_silence_ms` は未記録（unknown）。native stderr読取の障害、または直接の子の終了後で排出確認前の取消は、Worker側の木の回収で扱う（コア単体では子孫の終了を確認しない）。
- 実ジョブのXPU到達を証明する型付き診断はない（H2-B手順4）。

## オーナーレビュー P2-1 — 子孫終了の証明（2026-12-08）

[オーナーレビュー](https://github.com/zawa356/Utteran/pull/107#pullrequestreview-6233755637)はH2-AをCONDITIONAL PASSとし、H2-B前の限定修正としてP2-1を指定した。直接の子の終了は、その子孫が終了したことの証明にならない。共有heavy枠の解放には、子孫終了の明示的な証拠を要する。

| 経路 | 修正前 | 修正後 |
|---|---|---|
| Windows Job Object | `CloseHandle` のBOOLを検査しない。`KILL_ON_JOB_CLOSE` の閉鎖は非同期で、成功しても終了の証拠にならない。直接のWorkerが消え、子孫が標準pipeを保持していないと通常終端に進む | `TerminateJobObject` の後、`QueryInformationJobObject` の `ActiveProcesses` が0になるまで待つ（上限はshutdownの残り時間、最低0.5秒）。0を観測した場合だけ `descendants_confirmed`。終了・照会の失敗やtimeoutは `DescendantExitUnconfirmed`。`CloseHandle` の失敗は別のエラーとして報告し、終了の証拠にはしない |
| Worker（`worker_client`） | 監督終了の例外を `descendants=False` で記録するため、再起動後に直接PIDの消失だけで枠を解放し得る | POSIXのプロセスグループが空（`ESRCH`、またはLinuxで全員zombie）か、Windowsのjobが空の場合だけ子孫終了とする。それ以外は `descendant_exit_unproven` / `supervisor_job_exit` として `descendants_unverified` を永続側へ渡し、既存の `recovery_launch_unconfirmed` を維持する。POSIXのgroup停止の失敗も同じ分類 |
| Setup（`ProcessChildRunner`） | 読取例外の後、直接の子の終了だけで `ChildOutputError` → `step_exited` へ進む | 読取例外は正常EOFの観測ではない。POSIXのグループが空の場合だけ従来の失敗、それ以外は既存の `ChildUnconfirmed(descendants_unverified=True)`。WindowsのSetupはGUI全体のjobを共有し、子ごとの証明手段がないため回収未確認とする |
| B4 bridge | 監督終了の例外は分類外で送出される | パイプ保持と同じ `bridge_io_error` |

正常終了と、通常のabort（終了値3）は、空のグループまたは空のjobを観測できれば従来どおり枠を解放する。プロセスグループの判定はグループの存在照会に限定し、空のグループを生存とする誤判定は保守的な側に倒れる。PID再利用で無関係なプロセスを停止することはない。

回帰試験（修正前FAIL・修正後PASS）:
- **Worker:** `test_unproven_descendant_exit_after_worker_exit_requires_recovery`（直接子の消失＋job終了失敗、通常エラー／abort 3の2件）、`test_posix_group_check_failure_is_not_descendant_exit`。対照の `test_empty_job_after_worker_exit_is_an_ordinary_terminal` 2件は通常終端。
- **Setup:** `test_reader_failure_with_a_descendant_left_is_unconfirmed`（実プロセス）。executor経由で、再起動後に回復済みPIDがGONEでも保持することは `test_capability_smoke_unconfirmed_descendant_keeps_slot_across_recovery[reader_unproven]` で確認。
- **Supervisor:** `test_windows_job_end_failure_is_not_descendant_exit`、`test_windows_close_failure_after_empty_job_is_reported`、`test_windows_empty_job_confirms_descendants`、`test_process_group_gone_requires_an_empty_group`。

P2-1修正の独立レビュー（読取専用のサブエージェント1体）を受けて、次の4点を追加修正した。
- Job Objectへの割当に失敗した子がある場合、空のjobを子孫終了の証拠にしない（`test_windows_unassigned_child_is_not_proven_by_an_empty_job`）。
- Setupの監視ループで子の終了後に例外が起きた場合も、グループが空でなければ `ChildUnconfirmed(descendants_unverified=True)` とする。
- B4 bridgeの回収失敗時も、reader threadのjoinとpipeのcloseを行う。
- Windows CIで実行される実Job Objectの試験に `descendants_confirmed` の確認を追加した。

レビューで挙がった残件:
- 割当に失敗した子が5秒以内に終了した場合（起動失敗、handshake前でWorkerは子を起動しない）。
- 起動から割当までの短い競合窓。
- POSIXでは `start_new_session` のdevice probeがWorkerのグループ外に出る（修正前から）。
- `CloseHandle` の失敗だけでも、Worker試行は回復確認へ回る（子孫は確認済みのため、再起動後の回復で解放され得る）。

修正前の挙動として、Windows相当の構成（グループの証明なし）でjob閉鎖に失敗した場合に `descendants_unverified=False` となることを、スクラッチ試験で確認した。Windows APIは合成置換による試験のみで、実機での `TerminateJobObject` / `ActiveProcesses` の挙動は **NOT_RUN**。H2-Bで確認する。

## H2-B Windows Intel 限定検証

判定は **NOT_RUN**。2026-12-01の既存rootではSetupとreadinessがPASS、GUIジョブがFAIL。独立Worker診断では期待経路 Vulkan/Vulkan、観測 unknown/unknown、双方のmarker数0で、音声変換は通過した。GUI失敗との同一性とGPU実経路は未確定。 [#104](https://github.com/zawa356/Utteran/issues/104) · [#22](https://github.com/zawa356/Utteran/issues/22)

1. H2-A DraftのオーナーレビューとH2-Bの着手指示を待つ。候補（#107の最終HEAD、PR本文に記録）のSHA、0.1.74、リポジトリorigin、GUIとIntel profileが同じ候補由来であることを確認する。Windowsで起動する前に旧GUIおよび同じrootを使う処理が停止していることを確認する。既存のroot、DB、共有キュー、profile、モデル、成果物は削除・初期化・移動・手動編集しない。異常があっても状態を変更せず記録し、オーナーへ引き継ぐ。
2. 既存の検証用rootと通常の `TEMP`/`TMP` を使う。既存profileのlock・実行元、モデルとnativeバイナリの復元可能な識別情報を記録し、候補のlockと差分があるかを `uv lock --check` 相当の手順と既存の識別情報で照合する。差分は同期前に記録する。候補への同期が必要な場合は、既存の[同期と起動元確認手順](../ui3/setup-diagnostics.md#64-profile-と-gui-環境を新コードへ同期正規手順)に沿って対象Intel profileとGUI環境だけをlocked同期する。両環境のPythonで `-I -B tools/check_runtime_origin.py --role gui|profile --expect-root <checkout>`（実行環境に応じて片方のrole）を実行し、`ok=true`、候補の `expected_head` と `trees` のSHA、診断revision 4を確認する。結果が一致しなければ再現を開始しない。この起動元確認は検証担当者が候補の構成を固定するための事前確認であり、利用者向けの手順やDB抽出・Pythonの直接実行による診断の代替ではない。再現と診断はGUIの通常経路と画面のログ導線で行う。
3. GUIから前回と同じIntel構成（Vulkan ASR、同じモデル・VAD・XPU話者分離・出力設定）を選ぶ。Setupの簡易試験とreadinessを確認し、操作ID・試行ID、選択ルート、検証結果を控える。共有キューの状態を確認し、必要なら利用者が明示操作で再開する。
4. GUIの通常ジョブ経路で、同一の非機密fixtureを実行する。ジョブと試行を特定し、成功／失敗と成果物を記録する。話者分離のXPU到達は、H2-Aの型付き診断では設定値（`diarization_device`）と実行段階しか記録しないため証明できない。証拠がなければ「unknown」と記録し、到達したと判定しない。公開面へ入力・本文・個人パス・生ログを貼らない。
5. 画面から該当試行のログフォルダを開く。Setupと実ジョブの実効設定、資産・runtime identity、音声前処理／VAD、nativeの終了値、期待／観測ルートとmarker数を照合する。記録なし・期限切れ・利用不能はその状態を記録する。試行ログの `cleanup_faults` に `descendant_exit_unproven` / `supervisor_job_exit` が出た場合は、ジョブ・Setupが回復待ちとして共有枠を保持しているかを記録する（P2-1。強制解除しない）。失敗を再試行した場合は旧試行と新試行を区別し、履歴再読込後も照合する。
6. 確認した事実と未知値を分けて #104/#22 に記録する。VAD無音、native未起動、プロセス異常、route証拠不足を区別し、根因を支持する証拠が揃った段階でH2-Cへ引き継ぐ。H6の総合受入は別途実施する。

## 後続への引継ぎ

#100 UX-021（P1）の真の初回SetupはH3で扱う。1回の明示操作を設計する際は、初回の判定、先行ジョブが存在しないことの確認、queue revisionと承認／冪等性、単一heavy枠の保護を同じ制御境界で検討する。共有キューに既存ジョブがある場合は明示再開が必要。

## H2-C 限定修正（2026-12-15）

[正式実装指示（Claude Code改訂版）](https://github.com/zawa356/Utteran/issues/104#issuecomment-7723141550)に基づく。固定基点は #107 `384a01cff0ece4138f7f1747909e5cc64793e2ad`。版は0.1.74のままで、#107に集約する。根拠は[12/8 H2-Bレビュー残件](https://github.com/zawa356/Utteran/issues/104#issuecomment-7510342058)、[12/14追加指摘](https://github.com/zawa356/Utteran/issues/104#issuecomment-7691009534)、[実測追補](https://github.com/zawa356/Utteran/issues/104#issuecomment-7696733881)。以上の各節の記録は当時のもので、書き換えていない。

### 設計判断

| ID | 判断 | 契約・互換性 |
|---|---|---|
| ADD-01 メモリ | 指標を2種類に分けた。`process_working_set`（プロセスツリーのRSS／working set、RAMの観点）と `device_allocator_peak`（`torch.<cuda\|xpu>.max_memory_reserved`）。予算の指標は、CUDA/XPUが `device_allocator_peak`、CPU/Vulkan/OpenVINOが `process_working_set`。同梱の既定値（CUDA 7.31 GiBを含む）はすべてworking setで、数値は変えていない。CUDA/XPU予算とは比較しない（`unknown`・参考値・警告のみ）。`impossible` には次の3条件をすべて求める。指標が一致すること、その機械の局所校正が3点以上あること、基礎量がデバイスの**容量**（空き容量ではない）×(1−安全率)を超えること。空き容量だけを超える場合は `danger`。auto退避は、選択deviceとCPUの両方が比較可能な場合に限る。`warn` は拒否しない。`off` は推定の事前判定だけを止める。runtime OOMのCPU再試行（auto device限定・明示deviceなし）は変更なし | 校正ファイルschema 2（各点に `metric`）。schema 1は `process_working_set` として読み、最初の書込前に `<stem>.schema1.json` へバイト単位でバックアップする。未知schema、壊れたファイル、指標不明の点を含むファイルは上書きしない。校正の書込失敗でジョブは失敗しない。`result.memory` に `peak_device_bytes`／`peak_device_metric`、`assessment` に指標・容量・比較可否を追加（追加のみ） |
| ADD-02 GPU個体 | CUDAの序数は既定（FASTEST_FIRST）のまま。`CUDA_DEVICE_ORDER` 等を親・子・他profileに設定しない。probe子（実行runtimeと同じプロセス・環境）で `cuDeviceGetUuid` を使って序数→UUIDを求め、NVML snapshotとUUIDで結合する。全序数が別々のUUIDで、snapshotに1回ずつ現れる場合だけ名称と容量を `identity_verified=true` にする。それ以外はCT2が従来の「NVIDIA CUDA n」・容量不明、torchは自身の名称で未確認。UUIDはprobe子の外に出さない | `AcceleratorDevice.identity_verified`、`VulkanReport.runtime_device_count`／`runtime_device_unambiguous`（追加のみ）。probe cache schema 2。キーに `CUDA_VISIBLE_DEVICES`・`CUDA_DEVICE_ORDER`・`GGML_VK_VISIBLE_DEVICES`・`ZE_AFFINITY_MASK`・`ONEAPI_DEVICE_SELECTOR` のdigestとNVMLの有無を含める。旧cacheは破棄。旧来の推測関数 `_nvidia_metadata` を削除 |
| ADD-02 Vulkan | 設定にVulkan序数はない。legacyの `--device 0` はggmlのdevice 0で、選択された物理GPUを意味しない。vulkaninfoをGPUブロック単位で解析し（`deviceType` は `deviceName` より前に出る）、ソフトウェア（CPU型）を除いて2台以上なら特定GPUの名称を表示しない。名前のないdeviceがあれば不明。private経路（1台・identity照合）とIntel単一GPUの成功経路は変更なし | 表示名のみ |
| 12/8 Setup | 子孫の終了を証明できない全経路で `ChildUnconfirmed(descendants_unverified=True)` とした。対象は、直接子が生存中のreader failure・監視例外・起動未確認・on_spawn失敗、直接子の消失後もPOSIXのグループが空でない場合、Windows（子ごとの証明手段がない）。再起動後も直接PIDの消失だけでは枠を解放しない（`recovery_launch_unconfirmed`） | 永続側の既存理由コードのまま |
| 12/8 stage | 試行ごとに `stage_outcome`（audio/asr/diarization = executed・reused・rerun_after_load_failure・disabled・not_reached・failed・unobservable）を `finally` で1件記録する。ASRの再利用は読込成功後だけskip報告とし、読込失敗後の実再実行と区別する。diarization有効時に読込が失敗した場合も再実行する。開始前の取消は `not_reached`。キャッシュのhash・再利用方針は変えない | B3診断の新kind（下記wire revision 2） |
| 12/8 pyannote | `diarization_device` に次を記録する。要求・選択の種類と序数、auto時のCPU退避、`pipeline.to` の完了、offline検証（passed/failed/not_run）、推論（not_started〜completed/failed/cancelled）、選択序数のallocator peak（リセットしない）、自由度警告の件数。`kernel_execution` は常に `unknown` で、配置やメモリは状況証拠にすぎない | 同上 |
| VAD・FFmpeg | VADの最小発話／無音は設定がなく、ライブラリ・バイナリの既定値は観測できないため `unknown`（None）。FFmpegは起動時のOSErrorを `launch_error`（not_found/permission/other）、出力が空の場合を `output_empty` とする。非ゼロ終了は従来どおり `decode_failed` で、原因は断定しない | ffmpeg kindに省略可能な2項目 |
| ログ欠損 | ジョブのログフォルダ照会は、現在のフォルダ、データroot既定、インストール既定の順にサーバー側の候補を探す。Workerの記録がある候補を優先する。見つからない理由を `found`・`log_in_other_location`・`expired`・`not_recorded`・`unknown` の固定値で返す。期限切れは現在のフォルダ自身の記録範囲だけで判定し、読めないログファイルがあれば `unknown`。回転中の読取障害は1回だけ再試行する。パスは返さない | `/jobs/{id}/log-folder` 応答に `reason` を追加（schema_version 1のまま、追加のみ）。Vue側は閉じた列挙として検証し、欠落は `unknown` |

**診断wire revision。** Workerの親は `UTTERAN_WORKER_DIAGNOSTICS=2` を通知する。Workerは "1" のとき従来kindだけを送り、ffmpegも従来の形（新項目を含めない）にする。"2" で新kindを送る。旧GUI＋新profileで `malformed_message` にならないことを試験で確認した。新GUI＋旧profileでは旧Workerが "1" しか受け付けないため、Worker診断は出ない（成功・失敗の処理自体は変わらない）。Setupのsmoke traceも新kindを含み得るため、`DIAGNOSTICS_REVISION`（`smoke.py`／`setup_trace.py`／`tools/check_runtime_origin.py`）を5に上げた。H6の起動元確認では revision 5 を確認する。

### 試験と検証

- 担当別の回帰（修正前FAIL→修正後PASSを確認したもの）。
  - メモリ：8 GiB全空き＋既定7.31（0.235秒／60分／139分）、5.38 GiB予算、局所校正による容量超過、空き容量だけの超過、未検証の比較可能モデル、同梱既定は検証済みにならない、指標別fit、schema 1の保全とバックアップ、未知／破損／指標不明ファイルを上書きしない、guard auto/warn/off、明示／auto、OOM再試行、選択序数の予算、校正書込失敗。
  - GPU：序数逆転（1050/1070 Ti）、同名GPU、UUID不明／重複／例外、明示0/1・auto、環境変数5種とNVMLの有無によるcache失効、Vulkan 2台・1台・型順序・名前なし、公開面にUUID/PCIなし。
  - Setup：生存中のreader failure、on_spawn、直接子の消失＋実子孫の残存＋再起動回復、対照（空グループ）。Windows専用の実孫Job Object試験 `test_supervisor_shutdown_terminates_a_real_grandchild` を追加（Linuxではskip、Windows CIで実行）。
  - stage：executed/reused/disabled/failed/not_reached/unobservable、読込失敗後の再実行、開始前の取消。
  - pyannote：検証・推論・peak・警告件数（失敗時も再発行）。FFmpeg：起動エラー分類、空出力、終了後のOSError。
  - ログ：別フォルダ、Worker記録の優先、期限切れ、未記録、不明、読取不能、再試行。
  - wire：revision 1のffmpegの形、kindの通知。
- サブエージェントによる独立レビュー（読取専用4体）。対象は silent-failure、試験網羅、型設計、統合・互換・機密。確認済みの指摘は修正済み。主なもの：revision 1の親に対するffmpeg項目の互換性、pyannote peakが現在のdevice（0）を読んでいた問題と内側でリセットしていた問題、vulkaninfoの型の対応ずれ、ログ理由の判定に複数フォルダの記録を混ぜていた問題、同梱既定値が「検証済み」になる問題。
- CIの最終結果、HEAD、件数は #107 の本文・コメントに記録する。

### ADD-04（pyannote自由度警告、調査記録）

uv.lockの `pyannote-audio` 4.0.7 のsdistを読取専用で確認した（venvへは導入していない）。`StatsPool.forward` は `weights is None` の場合に `std(correction=1)` を使う。1フレームでは分母が0になり、NaNと「degrees of freedom <= 0」の警告が出る（torchの仕様から判断、torchは未導入のため未実行）。重み付きの経路は分母に `1e-8` を加えるため、NaNにならない。話者分離のembedding経路（WeSpeaker ResNet）は常にマスクを重みとして渡すため、NaN分岐には通常到達しないとみられる。観測された警告の発生源は未確定。下流では `clustering.py` がNaNを含むembeddingを除外し、`speaker_diarization.py` がmaskに `nan_to_num` を適用している。実害の根拠は見つからなかった。修正、警告抑制、上流改変は行わず、件数だけを `diarization_device.dof_warnings` に記録する。H6で短尺・短区間の実ジョブの件数と出力を確認する。

### ADD-03・H1-02・残件（H6へ引継ぎ）

- **ADD-03**：12/14のCLI 19件、15.40 h、ASR加重19.23倍、話者分離加重26.30倍、3334.741秒の音声のASRが101.44秒、という記録を比較基準として保存する。物理GPUは未確定、精度は未評価。H2-Cの合格条件ではない。Arc 140Tとの公平な比較は、同一の非機密音声、同等のモデル・精度・設定、実推論（再利用を除く）、warm/coldの区別、実GPU、各stageの時間・メモリで行う。
- **H1-02**：12/1のIntel Vulkan marker欠落は、既存証拠と現候補の静的比較では具体的な原因を立証できなかった。経路証明は緩和していない。今回のVulkan device 0表示の修正とは別の問題として扱う。H6で再発を確認する。
- **未対応で残すもの**：
  - 保存済みの選択を物理identityに固定することはしない。選択は同一プロセス・同一環境の序数のまま。v1は序数0だけで、B4は複数GPUを拒否する。
  - CT2のattestationは `cuDeviceGetUuid` に依存する。Windowsのprobe子でこれが失敗した場合は不明表示になる。
  - 最初の局所校正が3点に達するまで、CUDA/XPUの事前判定は警告だけで、保護はruntime OOM処理に依存する。
  - 旧profileがデータrootを共有している場合、schema 2の校正ファイルを空として読み、schema 1で書き直し得る（参考データのみ）。
  - 新GUI＋旧profileではWorker診断が出ない。
  - `DiarizationDeviceDiagnostic` に項目間の整合検査はない。
  - Windowsのログ回転とファイル共有、実孫Job Objectの実機挙動は合成またはCIのみ。
- **H6手順（追加分）**：
  - 8 GB級NVIDIA（例：1050と1070 Tiの2枚）で、通常guardのGUI／CLIを確認する。`utteran devices --refresh` で、CT2とtorchの名称・容量が序数ごとに一致し、`identity_verified=true` であること。`CUDA_VISIBLE_DEVICES=1` と `CUDA_DEVICE_ORDER=PCI_BUS_ID` のそれぞれで再probe（cache hitなし）になり、名称が正しいこと。
  - ASR／話者分離を個別に明示したGPU選択と、`nvidia-smi --query-gpu=index,name,pci.bus_id,memory.used --format=csv -l 1` による実使用GPUの照合。
  - 予算と `peak_device_bytes`、局所校正3点後の判定。短尺／長尺。隔離rootでの実OOMと回収。
  - Intel Vulkan/XPUの単一GPUが従来どおり動くこと、`diarization_device` のXPU証拠、ログフォルダ導線と `reason` の表示、起動元確認の revision 5。

## H2-C オーナーレビュー限定修正（2026-12-15）

[オーナーレビュー](https://github.com/zawa356/Utteran/pull/107#pullrequestreview-6344971136)（CONDITIONAL PASS、対象 `01a1aaf`）のP1-1・P1-2・P2-1だけを修正した。版は0.1.74のまま、#107に集約する。上の「H2-C 限定修正」節は当時の記録で、書き換えていない。次の点は、この節の内容で置き換わる。`impossible`判定、推定による事前CPU退避、schema 2の校正ファイル、「保存済み選択を物理identityに固定しない」という残件。

| ID | 修正 | 契約・互換性 |
|---|---|---|
| P1-1 メモリ | 局所校正の3点以上の当てはめも経験的な推定で、必要量の下限を証明しない。このため `impossible` を廃止し（`MemoryStatus` は safe/danger/unknown）、どのguardでも処理前に拒否しない。推定による事前のCPU退避もしない（`MemoryDecision` から実行deviceと退避の項目を削除）。容量×(1−安全率)を超える推定は「危険」の警告にとどめる。実際のOOMに対するCPU再試行（device=autoかつguardがauto/offの場合だけ）と、明示deviceで再試行しない動作は維持する。校正点に非公開の `scope` を持たせた。torchのdevice UUID・容量・モデルIDのSHA-256の先頭24桁で、CPU系はシステムRAM総量・モデル。同じscopeの点だけから当てはめ、scopeを求められない場合は記録しない。device peakは段階開始時の予約量を差し引いた増分とした。CUDA予算には、このプロセスのallocator cache（予約済みで未割り当ての分）を加える。計測した（kind, 序数）と結果のdeviceが一致しない場合、peakを帰属させない | `result.memory.assessment.status` の値から `impossible` がなくなる。`fallback.trigger` は `oom` だけになる。`MemoryBudgetError` は定義のみ残し、送出しない |
| P2-1 校正の保全 | 新しい校正は `memory-calibration-v3.json`（schema 3）に保存する。旧版が書く `memory-calibration.json` は表示用の件数を読むだけで、書き換え・改名・削除をしない（`memory reset` も新ファイルだけを削除する）。schema 1からのバックアップ処理は不要になったため削除した。旧profileと新profileが交互に同じrootを使っても、新しいデータは消えない | 校正ファイルのパスとschemaを変更。scopeのない旧データは当てはめに使わない |
| P1-2 GPU個体 | probe子は、照合できた序数ごとにUUIDのdigestを返す。ドメインを分けたSHA-256の先頭16桁で、UUID自体は返さない。probe cacheはschema 3。GUIの選択肢で物理名を表示するのは、UUIDを照合できたCUDA GPUだけで、選択肢にdigestを持たせる。照合できないCUDA GPUとXPUは「CUDA n (名称未照合)」のように序数で表示する。ジョブ開始のAPIは、照合済みの選択肢についてはdigestの一致を必須とし、未照合の選択肢にdigestが付いていれば拒否する（409、選び直しを案内）。CLIは `--asr-device-identity`／`--diarization-device-identity`（明示した `cuda:N` と組み合わせる場合だけ）を受け取る。`BackendPool` はASR・話者分離それぞれのモデル読込の直前に、同じプロセスで序数のUUID digestを再照合する。異なるか不明であれば中止し、別のGPUやCPUへは切り替えない。digestを渡さないCLIの `cuda:N` は従来どおり序数で、ヘルプにもそう明記した | `/api/jobs` に省略可能な `asr_device_identity`／`diarization_device_identity` を追加。環境の選択肢に省略可能な `identity` を追加。照合済みの選択肢でdigestのない要求は拒否する（旧クライアントは選び直しが必要）。digest・UUIDはメッセージやログに出さない（`cuda_identity_check` イベントは結果だけ） |

**BLOCKED／NOT_SUPPORTED（H2-Cでは保証しない範囲）**
- v1（B4/B5）の複数GPU選択。v1の候補は序数0だけで、B4は複数GPUを拒否する（従来のfail-closedを維持）。
- Vulkan（whisper.cpp）の個体指定。ggmlのdevice 0で、複数の物理GPUがある場合は名称を表示しない。
- XPUの個体保証。torchのXPUには照合の手段がないため、序数で表示し、保証しない。
- UUIDを照合できないCUDA（Windowsのprobe子で `cuDeviceGetUuid` が失敗する場合などを含む）。序数で表示し、保証しない。
- 保存済み設定は序数だけを保存する。再起動後は最新の検出結果で名称を表示し、提出時に表示されていた個体と実行時の個体を照合する。
- 実GPUでの照合と誤選択の防止は NOT_RUN（H6）。機能の解禁はH6実機の証拠、または別のオーナー判断による。

**回帰（合成、実GPUなし）**
- P1-1
  - オーナーの反例（8 GiBで7.5 GiB×3点）が危険の警告にとどまること。
  - 1070 Tiと1050の校正を混用しないこと。未知のscopeとUUIDがない場合。
  - 序数を逆にしてもscopeが維持されること。
  - 開始時の予約量を差し引くこと。allocator cacheを予算に加えること。
  - auto＋危険でも事前に退避せず、選択したGPUで実行すること。
  - 別の序数のpeakを帰属させないこと。
  - 明示deviceのOOMで再試行しないこと。autoのOOMでは1回だけ再試行すること（既存）。
- P2-1：旧ファイルを読取専用で扱うこと。旧profileが交互に書き込んでも新しい点が残ること。既定のパスが分かれていること。
- P1-2：digestにUUIDを含めないこと、同名GPU、照合不能、旧cacheの破棄、照合済みGPUだけを名称で表示すること、序数の入れ替え後の拒否、ASRと話者分離を別々に照合すること、不正な形式、CLI引数、`BackendPool` の読込直前の拒否、digestなしの序数の契約、frontendの往復。

## H6-D 前半 — Worker診断ログ欠損の限定修正（0.1.80、2026-12-17）

[正式指示](https://github.com/zawa356/Utteran/issues/104#issuecomment-7795894686)。基点 #129 `3357521`。CUDA 4件・Intel 2件の成功ジョブで、ジョブ作業フォルダの `utteran.log` が 0 byte だった（[共通残件](https://github.com/zawa356/Utteran/issues/104#issuecomment-7795838650)）。`app.log` の `worker_attempt_diagnostic` は存在したが、実効演算精度・GPU個体照合・メモリ事前判定の内訳がなかった。

**原因（固定基点で再現）。** 実Worker子プロセス＋実pipeline（合成backend）で同じ0 byteを再現した。
1. `utteran/worker.py` はプロセス全体で `logging.disable(sys.maxsize)` を設定する。第三者ライブラリの生出力を事後の正規表現で秘匿できないための意図的な設計で、変更しない。一方、`job_log` は `FileHandler` を即時に開くため、記録が1件もない空ファイルを作っていた。CLIは同じ `job_log` に記録が入る。
2. #128の `asr_backend_resolved`（要求/実効の演算精度）、#126の `cuda_identity_check`、話者分離のメモリ事前判定は、構造化ログイベントか警告文にしかなかった。Worker内ではこれらが捨てられ、親へ送る型付き診断にも含まれていなかった。別の記録経路はない（`app.log` は親が書く型付き診断だけ）。

**修正。**
- 型付きWorker診断の wire revision 3 を追加した。新しい種類は `asr_runtime`（device種別・CUDA序数、要求/実効の演算精度の固定分類、`compute_check` accepted/rejected）、`gpu_identity`（対象 asr/diarization、結果 matched/mismatch/unknown/device_changed/not_bound）、`memory_assessment`（guard、safe/danger/unknown/not_assessed、理由の固定分類、推定・基礎・予算・容量のバイト数、安全率、予算のsourceと指標、モデルの出所と指標・点数、比較可否）。不明は `null`/`unknown` で、値を作らない。UUID・digest・パス・理由の文章・例外本文は含めない。
- 親（`worker_client`）は revision 3 を宣言し、`gpu_identity` は対象ごとに保持する。記録先は既存の `app.log` の `worker_attempt_diagnostic`（ジョブID・試行ID付き）で、既存の［ログフォルダを開く］導線から辿れる。revision 2 以下の親には新しい種類を送らない。旧Workerに revision 3 を渡すと診断なしになる（profileは版の変更で再構築されるため、通常の組合せではない）。
- Setupの簡易試験の記録は revision 2 の `Diagnostic` のまま（8種類・種類の重複不可の検証）で、新しい種類は記録しない。B4/B8のschemaは変更なし。
- `job_log` は最初の記録でファイルを開く（`delay=True`）。CLIの `utteran.log` は従来どおり。Workerでは空ファイルを作らない。
- `gpu_identity` は対象ごとに最新の照合を保持する。話者分離は driver API の照合（`BackendPool`）の後、読込前・移動後に PyTorch 側でも照合する（`community.verify_torch_cuda_identity`）。この後段の結果（不一致・属性取得の例外・序数不一致）も記録し、先行する matched を上書きする（オーナーレビュー P2-1）。`driver_check`／`torch_check` で根拠を区別し、torch に UUID 属性がない場合の一致は `torch_check=unavailable`（driver API のみの根拠）とする。
- 既存の構造化イベント（#128・#126）は維持し、同じ事実の型付き記録を追加した。診断の生成に失敗しても、対象の段階を失敗させない。親のログ書込失敗がプロセス・IPCの結果を変えない既存の扱いは不変。

**回帰（合成、実GPUなし）。** `tests/test_worker_attempt_log_h6d.py`。実Worker子プロセス経路での成功・代表失敗（話者分離GPU照合の不一致）・2試行の非混同と、空の `utteran.log` が残らないこと。修正前の固定基点では、実Worker経路の3件が `asr_runtime`・`gpu_identity`・`memory_assessment` の欠落でFAIL。faster-whisper読込の許容/拒否、GPU照合の各結果と値の非記録、メモリ判定（guard off・予算不明・safe・danger）、revision 2 の親への非送信、Setup traceの除外、ログ無効時の `job_log`。`tests/test_worker_protocol.py` の revision 別の送信試験に revision 3 と未知値を追加。P2-1：`tests/test_multi_cuda_selection_126.py` の driver一致／torch不一致の読込前拒否で、試行記録が matched から mismatch（driver matched / torch mismatch）、序数違いで device_changed に変わること（修正前FAIL）。torch 側の unavailable／error／driver不一致の記録。

**観測の限界。** whisper.cpp（Intel Vulkan）の精度は既存の `native`/`native_inputs` 診断が担い、`asr_runtime` は faster-whisper だけ。CUDAのASRプロセス別VRAMはWDDMで取得できず、`memory_assessment` の対象は話者分離の事前判定だけ（ASRのreadiness `memory_unknown` は親側の既存表示）。実機確認は[範囲縮小](https://github.com/zawa356/Utteran/issues/104#issuecomment-7796172682)により Intel の短尺1件のみで、レビュー・CI成功後の別工程。CUDA の 0.1.80 実GPU再試験は NOT_RUN（0.1.79 の CUDA 実機証拠を保持）。
