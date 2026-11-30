# #101 Setup 診断（Cloud 先行実装、2026-11-30、0.1.72 据え置き）

正本: [#101 Cloud 先行実装指示](https://github.com/zawa356/Utteran/issues/101#issuecomment-7269140050)。
基点: #97 `claude/ui-design-recovery` `247ca02e3d390db52e45c2727c1d152974c9672e`（着手時の remote HEAD と一致、
進行なし）。作業 branch `claude/setup-diagnostics`、#97 を base とする stacked Draft PR。版は指示により 0.1.72 のまま
（AGENTS.md の「作業単位ごとの patch 版上げ」より本件指示を優先。`pyproject.toml`／`uv.lock`／`変更履歴.md`／
`AISTATE.md` は競合回避のため変更しない。記録は本書に集約）。

> **本件は観測性の改善であり、#101 の Intel 実機 Setup 失敗の原因は未特定のまま。** 修正済みとは判断しない。
> Cloud の合成試験・E2E は実機合格ではない。Windows／Intel GPU／WebView2 での確認はすべて **NOT_RUN**。

## 1. 調査: どこで情報が失われていたか

| 層 | 修正前の挙動 | 失われていた情報 |
|---|---|---|
| Setup Executor `ProcessChildRunner`／`_Drain` | stdout・stderr を 2 thread で並行 drain し、**全 byte を破棄**（preflight／B4 の JSON status 1 行だけ保持） | venv（`setup.ps1`→uv）・model・native/IR 工程のエラー出力すべて |
| Executor `_child` | 起動例外は `launch_failed`／`process_failed` に変換、例外は `from None` | 例外種別、`errno`／`winerror`、メッセージ |
| Executor `_attempt` | 想定外例外は `LOGGER.warning("v1 setup executor failed")` だけ | 例外種別・メッセージ（`app.log` にも型なし） |
| Executor `_capability_smoke` | B4 子の outcome を `SMOKE_REASONS` で公開 StepReason に集約。未登録は `smoke_failed`、元コードは保存しない | `inference_failed`／`internal_error`／`evidence_write_failed`／`request_invalid`／`profile_mismatch` 等の区別、evidence 状態 |
| B4 smoke 子 `utteran.capabilities.smoke` | fd1/fd2 を devnull、`logging.disable(CRITICAL)`、stdout に固定 3 key だけ | 失敗工程（ASR load／推論／native／話者分離／証拠書込…）、元例外の型とメッセージ、実際の engine/variant/device |
| B4 各 runtime | `except Exception: raise SmokeFailure(...) from None` | 例外内容（ただし `__context__` には残っていた） |
| whisper.cpp private native 経路 | stderr は `utteran ` marker 行だけ収集、失敗は固定文 `native inference failed`／`native route unverified`／`Vulkan device identity unverified` | 子の exit code、観測 route、GPU 数・Vulkan device 数・名前一致の真偽 |
| 開発入口 `utteran_gui.capability_smoke` | 固定 code 1 行のみ表示 | 同上（B4 子の情報） |
| B8 step journal | `intent`／`launched`（PID）／`exited`（exit code）／`result`（StepReason）を private に記録 | 失われていない。ただし公開・GUI から参照する経路がなかった |
| B9 diagnostics | journal の `result`／`launch_failed` を固定コード化して公開。exit code・自由文字列は**意図的に読まない** | 設計上の境界（変更しない） |
| GUI `app.log` | `RotatingFileHandler`、JSON、`mask_secrets`。Setup 工程の記録はなし | Setup 工程の開始/終了/所要時間 |
| SetupWizard／V1Verify | `fs.opError.<code>` の定型文と再試行のみ | 失敗工程以外すべて |

`raw_subprocess_logs`（既存）は文字起こし本文を含み得る worker 用の生ログであり、Setup には使わない（有効化もしない）。

## 2. 設計

### 2.1 チャネルの分離

1. **stdout プロトコルは不変**。B4 子の status は従来どおり `{"schema_version","outcome","evidence"}` の厳密 3 key、
   preflight の JSON 行も従来どおり。上限・曖昧行拒否・exit code・reap・fencing・冪等・CAS は変更しない。
2. **B4 子の private trace**: 子は親が作った空の private work dir に `smoke-diagnostic.json`（≤32 KiB、`O_EXCL`＋`os.replace`）を書く。
   内容は失敗段階（固定 16 種）、段階ごとの所要時間、元例外の**型の連鎖**（≤4、`SmokeFailure` は除外）と**秘匿化済み**メッセージ（≤600 文字）、
   catalog/enum 値だけの実行対象（recipe・engine・variant・device・compute・model・話者分離 device/model・観測 device/route）、
   B4 evaluator の固定 `kind:code` issue（precheck 拒否時）。書けなくても結果は変わらない。親は子の reap 後に読み、
   **全項目を再検証・再秘匿化**（未知 key・不正 stage・長大値・制御文字は捨てる）してから work dir を削除する。
3. **GUI の private 診断ログ** `setup_trace.SetupLog`: operation ごとの JSON Lines。B9・SSE・sync・公開 DTO からは読まない。
4. **B8 journal**（既存）: 工程の正本。ログ書込が失敗しても、レポートは journal だけで「どの工程・どの exit code」かを返す。

### 2.2 記録する内容とレベル

| level | 常時 | event | 主な項目 |
|---|---|---|---|
| info | ○ | `attempt_started` | profile、工程一覧（`id:kind`）、recipe、model_ref、engine、話者分離有無、debug 有無 |
| info | ○ | `step_started`／`child_started`／`child_exited`（0）／`step_finished`（成功） | step id/kind/target、exit code、所要時間、stdout/stderr の総 byte 数 |
| warning | ○ | `child_long_running`（既定 600 秒ごと）／`attempt_finished`（取消） | 経過時間。**診断のみで停止・timeout はしない**（既存の意味論を変えない） |
| error | ○ | `child_failed`／`child_unconfirmed`／`child_exited`（非0）／`output_summary`／`smoke_result`／`step_finished`（失敗）／`attempt_finished`（失敗） | cause、元の B4 outcome、evidence、stage、exception 型、`errno`/`winerror`、秘匿化済みメッセージ、エラー marker 行（≤12 行） |
| debug | `UTTERAN_SETUP_DEBUG=1` のときだけ | `output_tail` | 秘匿化済みの出力末尾（≤64 行） |

相関: すべての record に `operation_id`、`attempt_id`（B8 の attempt）、`step_id`。時刻は ms 精度 UTC。
`app.log` には warning/error を **固定スカラー項目だけ**（ID・コード・exit code・例外型）で二重記録する（自由文字列なし）。

cause の語彙: `launch_failed`／`child_exit_nonzero`／`child_unconfirmed`／`pipe_read_failed`／`verification_failed`／`smoke_outcome`／
`smoke_protocol_invalid`／`executor_failed`／`unsupported_step`／`cancelled`／`waiting`／`unknown`。B4 outcome は allowlist
（`SmokeOutcome` 19 種）以外を `unrecognized` とし、生の値は保存しない。

### 2.3 出力（stdout/stderr）の扱い

| 工程 | 出力 tail | 理由 |
|---|---|---|
| `venv_sync`（setup.ps1／uv）、`model_download`（verify/download）、`native_build`／`ir_build` | **保持**（各 pipe 16 KiB のリングバッファ、メモリのみ）。非0 終了時だけ要約を記録 | 技術ログ。トークンは env/ヘッダーで渡り出力されない前提だが、秘匿化を必須とする |
| `credential_preflight` | **保持しない** | token 状態の確認子。出力は status 1 行だけ従来どおり |
| `smoke`（旧 transcribe 確認） | **保持しない** | 文字起こし結果・パスを含み得る |
| `capability_smoke`（B4） | **保持しない**（子側で fd2 は devnull のまま） | 推論ライブラリの出力の安全性を保証できない。代わりに 2.1 の構造化 trace |

両 pipe の並行 drain は従来どおり（tail は drain 中に byte をコピーするだけ）。長大行は末尾だけ、`\r` 進捗は最終状態だけ、
不正 UTF-8 は置換、切詰めは記録する。

### 2.4 秘匿化（`utteran_contracts.redaction`、書込前と読出後の二重）

順に: 制御文字・bidi/zero-width 等（Cc/Cf/Cs/Co/Cn）を空白へ → 呼出側が渡す private 値（data root、repo、home、temp、
work dir、prompt／glossary の文字列）を `<private>` → URL の user-info・query・fragment → `hf_` token、`Bearer`、
`*token*=`／`password=`／`api_key=` 等の代入値、e-mail → Windows（drive／UNC）・POSIX の絶対パス `<path>` →
40 文字以上の不透明な連続値 `<long>` → 上限で `…[truncated]`。GUI 側では登録済み秘密（`security.register_secret`）を
行結合前に適用し、**改行やチャンク境界で分断された token** を隣接行の組で検出して両行を伏せる。

残余リスク（文書化）: 秘匿化は技術メッセージ用の best effort で、任意文字列の完全な安全性は保証しない。そのため
文字起こし・prompt を含み得る出力はそもそも保持しない（2.3）。`hf_`＋3 文字未満で改行され、残りが 12 文字未満の
数字を含まない断片になる等、ヒューリスティクスで拾えない分断はあり得る。

### 2.5 保存先・保持方針

| 項目 | 値 |
|---|---|
| 場所 | `<data root>/logs/setup/setup_<operation id>.jsonl`（＋ローテーション 1 世代 `.1.jsonl`）。`--next-ui-v1` では `UTTERAN_DATA_ROOT` の専用 root 配下。root 未指定の既定レイアウトでは `platformdirs.user_log_dir("utteran")/setup`（Windows 実機での実パスは未確認） |
| 上限 | 1 行 16 KiB（超過は ID と固定項目だけの `truncated` record）、1 file 256 KiB、合計 16 MiB／400 file、30 日 |
| 削除 | 起動時（最初の書込時）と 64 書込ごと。対象は `setup_<32hex>(.1).jsonl` の通常 file だけ（他の名前・symlink は触らない） |
| 権限 | POSIX: dir 0700、file 0600（`O_NOFOLLOW`）。**Windows: 明示 ACL は設定せず data root の継承 ACL に従う**（追加保証なし、実機未確認） |
| 境界 | root または親が symlink／reparse point なら書込・読出とも拒否（`unavailable`）。読み出す名前は operation ID から固定生成（任意パス参照なし） |
| 失敗時 | 書込失敗は件数を数え `app.log` に 1 回だけ固定文で警告。Setup の結果・ready 判定・再試行には影響しない |
| 既存設定 | `general.log_dir`／`log_retention_days`／`log_max_mib` は GUI `app.log` 用。本ログは data root 側の独立上限（上記）で、既存設定は変更しない |

DB schema・control store layout は変更しない（journal は既存列のまま、読取専用 method `attempt_journal` を追加しただけ）。

## 3. API 差分

- **追加** `GET /api/v1/setup-operations/{id}/report[?attempt_id=att_…]`（v1 opt-in のみ、同じ session 認証・Host 検査）。
  - 応答 `SetupFailureReport`（`utteran_contracts.setup_report`、`docs/architecture/b8/setup.schema.json` に追加、
    `Cache-Control: no-store`）。attempt 省略時は最新 attempt。**他 operation の attempt ID・不正 ID・未知 ID は 404**。
  - 読取のみ: store への書込、子の起動、probe、heavy slot の取得、ログ書込をしない（試験で DB 件数・子呼出・ログ byte の不変を確認）。
  - log の場所は data root からの相対名（`logs/setup/setup_<id>.jsonl`）だけ。絶対パスは返さない。
  - DTO に収まらない private record は捨て、journal 由来の値だけで応答（`log.state = "partial"`）。
- **不変**: `GET /setup-operations/{id}`（`SetupOperation`。frontend は既存の `attempts` を読むようにしただけ）、
  B9 `GET …/diagnostics`（固定 5 項目、exit code なし）、SSE、sync、旧 API・既定 `create_app()`。
- 開発入口: `python -m utteran_gui.capability_smoke … --diagnostics` で、検証・秘匿化済みの子 trace を 1 行 JSON で追加表示（既定は従来どおり固定 code のみ）。

## 4. GUI（SetupWizard／V1Verify）

- 失敗・中断・`recovery_required` のときだけ `SetupFailureDetails` を表示。通常表示は「失敗した工程: …」の 1 行と既存の短い文言
  （`fs.opError.smoke_failed` を「簡易試験（実行の検証）に失敗しました。［詳細］で原因を確認できます。」へ短縮）。
- 「詳細」（`v-expansion-panels`）を開いたときだけ report を GET。判明している原因（B4 outcome 優先、なければ cause、
  なければ「原因は特定できていません」）、失敗段階、対処、エラー詳細（工程・試行番号と ID・結果コード・終了コード／
  「終了を確認できていません」・例外型・秘匿化済みメッセージ・実行対象・所要時間・エラー出力要約）、ローカルログの相対位置。
- 「診断情報をコピー」: 秘匿化済み report の言語非依存テキストだけを clipboard へ。失敗時は選択可能なテキストを表示。共有前確認の注意 1 行。
- 取り違え防止: key＝operation ID＋最新 attempt ID。応答の operation/attempt が一致しない、または表示中の対象が変わった後の応答は捨てる。
  再試行（新 operation）・閉じるで状態を消す。ja/en 追加、Vuetify 標準部品のみ。正常時は何も表示・取得しない。

## 5. 試験（Cloud、合成）

| 区分 | 結果 |
|---|---|
| 新規 pytest `tests/test_setup_diagnostics_101.py` | 32 passed。正常 Setup で error/warning が 0 件（`models verify` の想定内 exit 1 は info）、実子 process（stdout/stderr 同時 約 3.4 MB ずつ・exit 7、venv 失敗 exit 9、起動失敗 FileNotFoundError、長時間子の警告）、未知 outcome・不正 JSON・JSON 2 行・exit≠0 の passed、改ざん trace、取消、unconfirmed、ログ書込失敗、symlink root、ローテーション/保持/総量、不正行、4 thread 同時書込、retry（別 operation）と resume（同 operation の 2 attempt）の分離、prompt／token／パスの非混入、実 B4 子（`python -m utteran.capabilities.smoke run`）の trace と stdout 厳密性、HTTP（認証・404 範囲・読取専用・B9 不変）、GUI module の core 非 import |
| 全 pytest（`-m "not requires_model"`、Linux／Python 3.11） | 2066 passed / 13 skipped / 1 xfailed（既存 xfail・Windows 専用 skip は従来どおり） |
| Vitest | 62 files / 710 tests passed（controller の取り違え防止・再読込、DTO parse 拒否、コピー文の非機密性、i18n 同数） |
| Playwright（headless Chromium、`--setup-e2e`） | 新規 `e2e/setup-diagnostics.v1.spec.ts` 4 件: D-01 smoke 失敗→詳細→コピー→ローカルログ→再試行成功、D-02 実子 venv 失敗（英語、exit 2、秘匿化行）、D-03 正常時に詳細なし・report 未取得、D-04 V1Verify 失敗→詳細→再試行。全 E2E 190 passed / 4 skipped（executor 最終修正前）、最終修正後に Setup 系 3 spec 17 件を再実行し passed |
| その他 | ruff／format、mypy（Linux・win32）、schema 8 種 `--check`、`uv lock --check`、PowerShell BOM、`public_history_scan --worktree`（blocking 0）、`npm run audit:prod` |

合成 fixture（`tools/ui2/synthetic_setup.py` の `fail-verify` trace・`fail-venv` 子）は実際の Intel 失敗を再現したものではない。

## 6. Windows 実機での再現・診断情報取得手順（未実施、実機担当向け）

前提: GUI・CLI・smoke を**すべて終了**してから作業する。既存の失敗 root を**初期化・削除・再取得しない**。キューの dispatch を
無断で再開しない（Setup の確認画面で明示的に再開するのは手順どおりの操作だけ）。生ログ・画面・パスを公開 GitHub に貼らない。

1. **既存証拠の保全**（新コードで開く前）。失敗した専用 root を丸ごと別ドライブ／別フォルダーへ複製する（元は変更しない）。

   ```powershell
   $FailedRoot = "D:\utteran-dev-root"          # 失敗時に使った UTTERAN_DATA_ROOT（実際の値に置換）
   $Backup     = "D:\utteran-evidence\$(Get-Date -Format yyyyMMdd-HHmmss)"
   New-Item -ItemType Directory -Path $Backup | Out-Null
   robocopy $FailedRoot "$Backup\root" /E /COPY:DAT /R:1 /W:1 /XJ /NFL /NDL
   git -C C:\src\Utteran rev-parse HEAD | Out-File "$Backup\old-head.txt"
   ```

2. **新コードの取得**（別 clone 推奨。既存作業ツリーの未 push 差分を上書きしない）。

   ```powershell
   git clone https://github.com/zawa356/Utteran.git C:\src\Utteran-diag
   git -C C:\src\Utteran-diag checkout claude/setup-diagnostics
   git -C C:\src\Utteran-diag rev-parse HEAD     # PR に記録された最終 SHA と一致すること
   ```

   profile venv は `uv sync --locked`（既定 editable）で作られるため、通常は再構築不要で新しい B4 子のコードが使われる
   （`uv.lock` は不変）。実機でこの前提は未確認。

3. **既存失敗 root で再試行**（推奨、再取得なし）。debug を有効にするなら起動前に設定する。

   ```powershell
   $env:UTTERAN_DATA_ROOT = $FailedRoot
   $env:UTTERAN_SETUP_DEBUG = "1"                # 任意: 出力末尾も記録（秘匿化済み）
   cd C:\src\Utteran-diag
   uv run --no-sync utteran-gui --next-ui-v1
   ```

   Setup 画面で失敗した操作の［再試行］を押す（承認済み計画の新 operation。検証済みの工程は再利用され再取得しない）。
   旧版で失敗した既存 operation には診断ログがない（「ログファイルはありません」と表示されるのが正しい）。
   新規の**空の専用 root**での再現は、既存 root と混ぜずに別フォルダーで G-09 の手順どおり行う（モデル再取得を伴う）。

4. **確認・取得するもの**（失敗後）。
   - 画面: Setup の「詳細」→ 判明している原因・失敗した処理段階・検証子プロセスの結果コード・終了コード・メッセージ・実行対象。
   - ［診断情報をコピー］→ メモ帳に貼り付けて `$Backup\copied-diagnostics.txt` に保存。
   - ファイル: `"$FailedRoot\logs\setup\setup_<operation id>.jsonl"`（あれば `.1.jsonl` も）と、GUI の `app.log`
     （開発起動では `C:\src\Utteran-diag\logs\app.log`）。

   ```powershell
   Copy-Item "$FailedRoot\logs\setup\setup_*.jsonl" $Backup
   Copy-Item "C:\src\Utteran-diag\logs\app.log*" $Backup
   ```

5. **任意: 開発入口で B4 子だけを再実行**（GUI を終了してから。同じ root の lock を取る）。設定 JSON は Setup に使った実効設定
   （prompt を含む場合は共有しない）。

   ```powershell
   Get-Content .\verify-settings.json -Raw | uv run --no-sync python -m utteran_gui.capability_smoke `
     --profile intel --recipe wc-vulkan --model base --diagnostics
   ```

6. **共有**: 上記ファイルは秘匿化済みだが、共有前に内容を目視確認し、オーナーへ非公開の経路で渡す。公開 Issue には
   結果コード・段階・exit code など固定値の要約だけを書く。

実機で読むときの観点（**仮説であり未確認**）: `stage=native_inference` と `Vulkan device identity unverified (gpu_count=…,
vulkan_devices=…, …)` の組合せなら、[Intel 受入](intel-windows-acceptance.md) の「同一 UUID の Vulkan 列挙が 2 件」との関係を確認する。
`native inference failed (exit=…)` なら whisper.cpp 子の終了コード、`stage=diarization_*` なら話者分離側を確認する。

## 7. 未確認・残件

- Windows／Intel 実機、WebView2、実モデル・実 GPU での動作、Windows ACL、Windows の symlink/junction 実挙動: **NOT_RUN**。
- #101 の根本原因・Setup 合格: **未解決**（本件で推測修正はしていない）。
- 追加の timeout／子の停止は導入していない（長時間は警告のみ）。Setup 子の hang 対策は別判断。
- 診断エクスポート全般・修復・初期化、#100 の他 UX 課題は対象外。
