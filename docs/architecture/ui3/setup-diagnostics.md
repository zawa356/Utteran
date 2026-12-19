# #101 Setup 診断（Cloud 先行実装、2026-11-30、0.1.72 据え置き）

正本: [#101 Cloud 先行実装指示](https://github.com/zawa356/Utteran/issues/101#issuecomment-7269140050)。
基点: #97 `claude/ui-design-recovery` `247ca02e3d390db52e45c2727c1d152974c9672e`（着手時の remote HEAD と一致、
進行なし）。作業 branch `claude/setup-diagnostics`、#97 を base とする stacked Draft PR。版は指示により 0.1.72 のまま
（AGENTS.md の「作業単位ごとの patch 版上げ」より本件指示を優先。`pyproject.toml`／`uv.lock`／`変更履歴.md`／
`AISTATE.md` は競合回避のため変更しない。記録は本書に集約）。

> **#102 最終レビュー修正（2026-11-30、[指示](https://github.com/zawa356/Utteran/pull/102#issuecomment-7271167691)・[レビュー](https://github.com/zawa356/Utteran/pull/102#pullrequestreview-6107961249)）**:
> P1-1 実機反映手順（§6 を全面改訂、`tools/check_runtime_origin.py` を追加）、P2-1 診断と本体の分離（§2.6）、
> P2-2 読出時の再検証・再秘匿化（§2.4・§2.6）、P2-3 ファイルシステム境界（§2.5）。各指摘の対応と試験は §8。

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

切断の扱い（#102 P2-2）: 正規表現の前に入力を上限で切るとき、切断位置の連続した非空白列（token の先頭の可能性）と、
末尾に残った private 値の先頭部分は捨てる（半分だけ秘匿された値を残さない）。出力 tail は、上限を超えて先頭が切れた
行を**必ず捨てる**（切れた 1 行だけの長大出力は全体を捨て、`<earlier output omitted>` だけを残す）。
**読出時にも**、保存済みの自由文（`detail`・`lines`）を登録済み秘密の適用・分断検出・`redact_text` に再度通す（§2.6）。

残余リスク（文書化）: 秘匿化は技術メッセージ用の best effort で、任意文字列の完全な安全性は保証しない。そのため
文字起こし・prompt を含み得る出力はそもそも保持しない（2.3）。`hf_`＋3 文字未満で改行され、残りが 12 文字未満の
数字を含まない断片になる等、ヒューリスティクスで拾えない分断はあり得る。

### 2.5 保存先・保持方針

| 項目 | 値 |
|---|---|
| 場所 | `<data root>/logs/setup/setup_<operation id>.jsonl`（＋ローテーション 1 世代 `.1.jsonl`）。`--next-ui-v1` では `UTTERAN_DATA_ROOT` の専用 root 配下。root 未指定の既定レイアウトでは `platformdirs.user_log_dir("utteran")/setup`（Windows 実機での実パスは未確認） |
| 上限 | 1 行 16 KiB（超過は ID と固定項目だけの `truncated` record）、1 file 256 KiB（超えるとき `.1` へ 1 世代ローテーション）。合計 16 MiB／400 file・30 日は**整理基準**: 最初の書込時と 64 書込ごとの定期 prune で古い順に削除するため、prune と prune の間は一時的に超え得る（厳密な瞬間上限ではない） |
| 削除 | 上記 prune のみ。対象は `setup_<32hex>(.1).jsonl` の名前で、lstat が通常 file のものだけ（他の名前・symlink・reparse point・FIFO 等の特殊 file・ディレクトリは触らない） |
| 権限 | POSIX: dir 0700、file 0600（新規作成時）。**Windows: 明示 ACL は設定せず data root の継承 ACL に従う**（追加保証なし、実機未確認） |
| 境界（#102 P2-3） | 書込・読出・prune・ローテーションの**毎回**、log dir 自身とその**全祖先**（存在するもの）を lstat し、どれかが symlink／Windows reparse point（`FILE_ATTRIBUTE_REPARSE_POINT`）またはディレクトリでなければ拒否（書込は失敗件数に計上、読出は `unavailable`）。既存の B7 入力検査（`job_admission`）・作業セット検査と同じ方式。初回準備後に dir を symlink へ置換しても次の操作で拒否される |
| file | 開く前に lstat で通常 file（link・reparse・特殊 file でない）を確認し、`O_NOFOLLOW`（POSIX）・`O_NONBLOCK`（FIFO で待たない）で開いた後、`fstat` で通常 file かつ同一 inode（既存 file の場合）を再確認。新規作成は `O_CREAT|O_EXCL`。ローテーション先 `.1.jsonl` が link・特殊 file なら置換しない。読出は file ごと最大 528 KiB、1 行 16 KiB を超える行は捨てる。名前は operation ID から固定生成（任意パス参照なし） |
| 保証範囲 | 同じアカウントの別プロセスとの競合（検査と open の間の置換）を**狭めるが完全には防がない**。Windows には `O_NOFOLLOW` 相当がなく、reparse 判定は lstat 属性による。Windows ACL・junction の実挙動は実機未確認。data root が reparse 属性を持つフォルダー（例: OneDrive 同期フォルダー）配下にある場合は、ログは `unavailable` になる（Setup 本体には影響しない。B7 入力検査と同じ制限） |
| 失敗時 | 書込失敗は件数を数え `app.log` に 1 回だけ固定文で警告。Setup の結果・ready 判定・再試行には影響しない |
| 既存設定 | `general.log_dir`／`log_retention_days`／`log_max_mib` は GUI `app.log` 用。本ログは data root 側の独立上限（上記）で、既存設定は変更しない |

DB schema・control store layout は変更しない（journal は既存列のまま、読取専用 method `attempt_journal` を追加しただけ）。

### 2.6 診断は best effort、保存済み記録は非信頼（#102 P2-1・P2-2）

- **本体の判定は従来どおり**: 成功は「stdout の厳密な status が `passed`・exit 0・B4 evidence」、失敗の公開コードも従来の
  対応表のまま。private trace・診断ログは判定に**一切使わない**。
- Executor の診断処理（ログ書込、出力要約、子 trace の読取・整形、例外整形、長時間監視）は `_best_effort` で包み、
  どの例外も Setup の結果・work dir の削除・journal・fence・取消・reap に伝播しない（失敗件数にだけ計上）。
  `ChildUnconfirmed`（子の終了を確認できない）では従来どおり work dir に**触れない**（recovery が判断）。
- 子 trace（`read_child_trace`／`parse_child_trace`）: 32 KiB 以下の通常 file だけを読む（§2.5 と同じ file 検査）。
  全 field を型・語彙・範囲で検査し、不正な任意 field は**その field だけ**捨てる（list 内の不正要素は要素単位で除外し、
  正当な issue・例外型は残す）。JSON として不正・最上位が object でない・深すぎる（`RecursionError`）・UTF-8 不正・過大は
  「trace なし」。決して例外を出さない。
- 保存済み JSONL（`SetupLog.read`）: event 名・level・時刻・operation/attempt/step ID・step 種別・StepReason・
  StepStatus・SetupErrorCode・cause・outcome・B4 outcome・stage・evidence・例外型・整数範囲・list 件数を共通 schema で
  再検証し、不正な既知 field を 1 つでも含む record は丸ごと捨てて `partial`。未知 field は返さない。自由文は再秘匿化（§2.4）。
- `build_report`: 記録由来の値がそれでも DTO に合わなければ、**journal だけ**で組み直して `log.state = "partial"` を返す
  （fallback には記録由来の値が残らない）。未知の operation/attempt の 404 は従来どおり。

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
#102 レビュー修正後の結果は §8 を参照。

## 6. Windows 実機への反映・再試行・診断情報取得手順（#102 P1-1 で改訂、未実施）

> **旧版 §6 の訂正**: 「別 clone を作れば既存 profile venv は再構築不要で新しい B4 コードを使う」は**誤り**。profile venv は
> `uv sync` が作る editable install で、`site-packages` の `.pth` が**同期を実行した clone の `src`** を指す。別 clone を作るだけでは、
> GUI だけが新しく B4 smoke 子（`<root>\.venvs\win-<profile>\Scripts\python.exe -I -B -m utteran.capabilities.smoke run`）は旧 clone の
> コードのまま動き、新しい trace が出ない。また新 clone には GUI 用 venv がないため `uv run --no-sync` では起動できない場合がある。

**Cloud での確認（Linux、2026-11-30）**: 旧 checkout（`247ca02`）から同期した venv は、新 checkout を作った後も
`-I -B` で旧 checkout の `utteran`（`DIAGNOSTICS_REVISION` なし）を import した（`check_runtime_origin.py` が exit 1）。
同じ `uv.lock` のまま新 checkout から `uv sync --locked` すると、変更は `utteran` 1 パッケージの参照先だけで（`Uninstalled 1 /
Installed 1`）、`.pth` は新 checkout を指し exit 0 になった。extras を付けずに `uv sync` すると、その profile の追加パッケージが
**削除対象になる**（`--dry-run` で確認）。このため手順は extras を正しく渡す `setup.ps1 -Profile <name>` を使い、事前に
同じ extras の `--dry-run` で「`utteran` 以外は変わらない」ことを確かめる。**Windows では未確認**（PowerShell 5.1・
`Scripts\` 配置・junction の実挙動を含む）。

### 6.0 前提と禁止事項

- 対象: 失敗した専用 root（`--next-ui-v1` の `UTTERAN_DATA_ROOT`）と、Setup が使う profile（#101 の構成では `intel`）。
  GUI・CLI・開発 smoke を**すべて終了**してから始める。
- しないこと: root・旧 clone・旧 venv の削除／初期化、モデル・native 資産（`<root>\models`、`<root>\native`）の再取得、
  全 profile の再構築、無断のキュー再開。下記の「止まる条件」に当たったら作業を止めて報告する。
- 公開 GitHub に生ログ・画面・パスを貼らない（§6.6）。

```powershell
# 実際の値に置き換える（以降の手順はこの変数を使う）
$Root    = "D:\utteran-dev-root"                 # 失敗時の UTTERAN_DATA_ROOT
$New     = "C:\src\Utteran-diag"                 # 新しい clone（既存作業ツリーとは別の場所）
$Profile = "intel"                               # Setup の profile
$Pr      = "<#102 の最終 SHA>"                   # PR #102 に記録された最終 HEAD
$Backup  = "D:\utteran-evidence\$(Get-Date -Format yyyyMMdd-HHmmss)"
$ProfilePython = Join-Path $Root ".venvs\win-$Profile\Scripts\python.exe"
Remove-Item Env:PYTHONPATH, Env:UV_PROJECT_ENVIRONMENT, Env:UTTERAN_VENV_DIR -ErrorAction SilentlyContinue
```

### 6.1 失敗記録の保全（変更の前に必ず）

モデル・native・venv 本体は手順で変更しない（profile venv では `utteran` の参照先と manifest だけが変わる）ため、
既定では**それ以外**を複製する。容量に余裕があれば `/XD` を外して root 全体を複製してよい。

```powershell
New-Item -ItemType Directory -Path $Backup | Out-Null
robocopy $Root "$Backup\root" /E /COPY:DAT /R:1 /W:1 /XJ /NFL /NDL /XD (Join-Path $Root "models") (Join-Path $Root "native") (Join-Path $Root ".venvs")
if ($LASTEXITCODE -ge 8) { throw "robocopy failed ($LASTEXITCODE): stop here, nothing was changed" }
# profile venv で変わり得る小さな file だけ別途複製（元へ戻すときの照合用）
$Site = Join-Path $Root ".venvs\win-$Profile\Lib\site-packages"
New-Item -ItemType Directory -Path "$Backup\venv-$Profile" | Out-Null
Copy-Item (Join-Path $Root ".venvs\win-$Profile\.utteran-profile.json") "$Backup\venv-$Profile\"
Get-ChildItem $Site -Filter "*utteran*" | Where-Object { $_.Name -match '\.pth$|dist-info$' } |
    Copy-Item -Destination "$Backup\venv-$Profile\" -Recurse
Get-ChildItem -Recurse "$Backup\root" | Measure-Object -Property Length -Sum | Out-File "$Backup\backup-size.txt"
```

robocopy の終了コードは 0〜7 が成功、8 以上が失敗（その場合は何も変更せず止まる）。

### 6.2 新しい clone の取得

```powershell
git clone https://github.com/zawa356/Utteran.git $New
git -C $New checkout claude/setup-diagnostics
git -C $New rev-parse HEAD        # $Pr と一致しなければ止まる
```

### 6.3 現状の確認（読取専用）と止まる条件

```powershell
# 旧 venv が今どの tree を import しているか（B4 子と同じ -I -B）。ここでは ok=false が正常。
& $ProfilePython -I -B "$New\tools\check_runtime_origin.py" --role profile --expect-root $New |
    Tee-Object "$Backup\origin-profile-before.json"
# lock の一致: 旧 tree（上の "trees" に出る path）・新 clone・profile manifest の 3 つ
$Old = "<上の出力の trees の path>"
(Get-FileHash "$Old\uv.lock").Hash.ToLowerInvariant()
(Get-FileHash "$New\uv.lock").Hash.ToLowerInvariant()
(Get-Content (Join-Path $Root ".venvs\win-$Profile\.utteran-profile.json") | ConvertFrom-Json).lock_sha256
```

- 3 つの lock hash が一致しない → **止まる**（依存の追加取得・削除が起きる。オーナー判断）。
- 予行（実際には変えない）: その profile の extras（`setup.ps1` の `$ProfileExtras` と同じ。intel は
  `xpu whisper-cpp openvino openvino-genai japanese`）で dry-run し、`utteran` 以外が出たら**止まる**。

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $Root ".venvs\win-$Profile"
uv sync --locked --dry-run --project $New --extra xpu --extra whisper-cpp --extra openvino --extra openvino-genai --extra japanese
Remove-Item Env:UV_PROJECT_ENVIRONMENT
```

### 6.4 profile と GUI 環境を新コードへ同期（正規手順）

```powershell
Set-Location $New
$env:UTTERAN_DATA_ROOT = $Root
# 対象 profile だけ: <root>\.venvs\win-<profile> を新 clone から locked 同期（venv は削除しない。ffmpeg は触らない）
.\setup.ps1 -Profile $Profile -Yes -SkipFfmpeg
if ($LASTEXITCODE -ne 0) { throw "profile sync failed ($LASTEXITCODE)" }
# GUI 用 venv は新 clone の .venvs\win-gui に作る（-VenvDir は UTTERAN_DATA_ROOT より優先）
.\setup.ps1 -Profile gui -VenvDir "$New\.venvs" -Yes -SkipFfmpeg
if ($LASTEXITCODE -ne 0) { throw "GUI environment sync failed ($LASTEXITCODE)" }
```

- profile 側は `utteran` の参照先と `.utteran-profile.json`（同じ lock hash で再生成）が変わり、最後に既存の device 確認
  （`utteran devices --json`）が走る。モデル・native・`<root>` の他のデータには触れない。新 clone に `.env` がなければ
  `.env.example` から作られる（token は含まない）。
- GUI 側は `fastapi`・`uvicorn`・`pywebview` 等の軽量パッケージを入れる（uv cache にあれば再取得なし、なければ取得が発生）。
- 他の profile（cpu／cuda／vulkan）は変更しない（その profile で Setup するときに同じ手順を行う）。

**新 clone の frontend ビルド（必須、#102 再レビュー）**: 新 UI の bundle（`src/utteran_gui/web-next`）は Git に含まれず、
`setup.ps1` は npm を実行しない。未生成だと `--next-ui-v1` の画面は 503（`next_ui_assets_missing`）になり、新しい
「詳細」表示も使えない。GUI Python の import 元を確認しても画面側の反映は保証されないため、ここでビルドする。

```powershell
node --version                                   # v22.12 以上 23 未満（frontend/package.json の engines）
Set-Location "$New\frontend"
npm.cmd ci
if ($LASTEXITCODE -ne 0) { throw "npm ci failed ($LASTEXITCODE)" }
npm.cmd run build
if ($LASTEXITCODE -ne 0) { throw "frontend build failed ($LASTEXITCODE)" }
Set-Location $New
# bundle の存在確認（サーバーが起動時に検査するのと同じ 2 点）
if (-not (Test-Path "$New\src\utteran_gui\web-next\index.html" -PathType Leaf) -or
    -not (Test-Path "$New\src\utteran_gui\web-next\assets" -PathType Container)) { throw "next UI bundle missing" }
(Get-Item "$New\src\utteran_gui\web-next\index.html").LastWriteTime   # 今回のビルド時刻であること
```

`npm.cmd ci` は npm registry からの取得を伴う（npm cache にあれば再取得なし）。Node のバージョンが範囲外なら止まって
報告する（範囲外の Node での結果は CI と区別して記録する）。

### 6.5 実行コードの確認（起動前、必須）

```powershell
& "$New\.venvs\win-gui\Scripts\python.exe" -I -B "$New\tools\check_runtime_origin.py" --role gui --expect-root $New |
    Tee-Object "$Backup\origin-gui.json"
& $ProfilePython -I -B "$New\tools\check_runtime_origin.py" --role profile --expect-root $New |
    Tee-Object "$Backup\origin-profile-after.json"
```

両方が `"ok": true`、`"trees"` の SHA ＝ `expected_head` ＝ `$Pr`、`diagnostics_revision` が 3 であること（§9 の恒久修正で 2→3）。
どちらかが false なら**再試行せず止まり**、出力を報告する（旧コードのまま再試行しても新しい診断は出ない）。

### 6.6 起動・再試行・取得

```powershell
$env:UTTERAN_DATA_ROOT    = $Root
$env:UTTERAN_PROJECT_ROOT = $New
$env:UTTERAN_SETUP_DEBUG  = "1"                  # 任意: 秘匿化済みの出力末尾も記録
& "$New\.venvs\win-gui\Scripts\utteran-gui.exe" --next-ui-v1
```

1. Setup 画面で失敗済みの操作の［再試行］を押す（承認済み計画の新 operation。検証済み工程は再利用され再取得しない）。
   共有キューが停止中のときは、**再開する前に**次を確認する。［キューの実行を再開］は Setup だけでなく、同じ root で
   待機している既存の文字起こしジョブもすべて動かす。
   - 「キュー」画面で、この Setup 以外に待機・保留中の項目がないこと（Setup 画面に「前に n 件の処理が待っています。」が表示されていないこと）。
   - 他の項目がある場合は**再開しない**。オーナーが明示的に了承した場合だけ再開する（了承の有無を記録する）。
   - 条件を満たすときだけ、画面の［キューの実行を再開］を押す。
2. 失敗したら「詳細」を開き、判明している原因・失敗した処理段階・結果コード・終了コード・メッセージ・実行対象を確認する。
   ［診断情報をコピー］→ メモ帳に貼り付けて `"$Backup\copied-diagnostics.txt"` に保存。
3. GUI を終了してからファイルを集める（旧版で失敗した operation には診断ログがなく「ログファイルはありません」となるのが正しい）。

```powershell
Copy-Item "$Root\logs\setup\setup_*.jsonl" $Backup -ErrorAction SilentlyContinue
Copy-Item "$New\logs\app.log*" $Backup -ErrorAction SilentlyContinue   # 開発起動の app.log
```

4. 任意（GUI 終了後、同じ root の lock を取る）: B4 子だけを開発入口で再実行し、検証済み trace を表示する。
   設定 JSON は Setup に使った実効設定（prompt を含む場合は共有しない）。

```powershell
Get-Content .\verify-settings.json -Raw | & "$New\.venvs\win-gui\Scripts\python.exe" -m utteran_gui.capability_smoke `
    --profile $Profile --recipe wc-vulkan --model base --diagnostics
```

5. 共有: 上記ファイルは秘匿化済みだが、共有前に目視確認し、オーナーへ非公開の経路で渡す。公開 Issue には結果コード・
   段階・exit code など固定値の要約だけを書く。

### 6.7 元へ戻す場合

profile を旧 clone のコードへ戻すときは、旧 clone で同じく `.\setup.ps1 -Profile $Profile -Yes -SkipFfmpeg`
（`UTTERAN_DATA_ROOT=$Root`）を実行し、6.5 の確認を `--expect-root $Old` で行う。`$Backup` は削除しない。

実機で読むときの観点（**仮説であり未確認**）: `stage=native_inference` と `Vulkan device identity unverified (gpu_count=…,
vulkan_devices=…, …)` の組合せなら、[Intel 受入](intel-windows-acceptance.md) の「同一 UUID の Vulkan 列挙が 2 件」との関係を確認する。
`native inference failed (exit=…)` なら whisper.cpp 子の終了コード、`stage=diarization_*` なら話者分離側を確認する。

## 7. 未確認・残件

- Windows／Intel 実機、WebView2、実モデル・実 GPU での動作、Windows ACL、Windows の symlink/junction 実挙動: **NOT_RUN**。
- #102 で追加した §6 の反映手順（`setup.ps1` による profile／GUI の同期、`check_runtime_origin.py` の Windows 出力、robocopy の除外指定）: **実機未実施**。Cloud で確認したのは Linux の editable 参照先の挙動だけ。
- POSIX 専用の symlink／FIFO 境界試験は Windows では skip。Windows の reparse 判定は lstat 属性の stub 試験のみで、実 junction／mount point は未確認。
- #101 の根本原因・Setup 合格: 根本原因（private staging のパス表現不一致）は §9 で特定・修正。**元の TEMP/TMP での Windows 実機 Setup・実音声文字起こしは NOT_RUN**（§9.5）で、#101 は未クローズ。
- 追加の timeout／子の停止は導入していない（長時間は警告のみ）。Setup 子の hang 対策は別判断。
- 診断エクスポート全般・修復・初期化、#100 の他 UX 課題は対象外。

## 8. #102 最終レビュー修正の記録（開始 `728fe49`、0.1.72 据え置き）

| 指摘 | 修正 | 回帰試験（`tests/test_setup_diagnostics_101.py`） |
|---|---|---|
| P1-1 実機反映で旧 B4 コードを再利用し得る | §6 を全面改訂（失敗記録の保全と robocopy 終了コード確認 → lock hash 3 点照合・extras 付き `--dry-run` で止まる条件 → `setup.ps1 -Profile <name>` で対象 profile だけ locked 同期、GUI 用 venv を新 clone に作成 → 起動前に GUI／profile 双方の import 元・commit・診断版を確認）。`tools/check_runtime_origin.py`（標準ライブラリのみ・読取専用、`-I -B` で実行）と `DIAGNOSTICS_REVISION = 2`（`smoke.py`／`setup_trace.py`）を追加 | `test_origin_check_reports_this_tree_and_revision`（gui／profile）、`test_origin_check_fails_for_another_tree`、`test_origin_check_reads_git_heads_of_worktrees`。加えて Cloud で旧 checkout 同期の venv → 新 checkout 作成後も旧 tree（exit 1）→ 新 checkout から `uv sync --locked` で新 tree（exit 0、変更は `utteran` 1 件のみ）、extras なしの sync は追加パッケージを削除対象にすることを確認（§6 冒頭） |
| P2-1 壊れた trace で Setup 結果が変わり得る | `parse_child_trace`／`read_child_trace` は全 field を型・語彙・範囲で検査し、決して例外を出さない。Executor の診断処理を `_best_effort` で分離。cleanup・未 reap 時の保全は従来どおり | `test_parse_child_trace_never_raises`（10 種: 不正型・list/dict・深い JSON・不正 UTF-8・過大）、`test_broken_trace_keeps_the_protocol_result_and_cleanup`（7 種×成功/失敗）、`test_diagnostics_exceptions_never_reach_the_setup`（trace 読取・要約・outcome 整形・ログ書込が例外）、`test_unreaped_smoke_child_files_are_kept`、`test_real_child_with_a_broken_trace`（実子・実 pipe・stdin） |
| P2-2 保存済み診断の読取時の再検証・再秘匿化 | `SetupLog.read` で全 record を event 共通 schema で再検証（不正 record は除外して `partial`）、自由文を再秘匿化。`build_report` は journal のみの fallback。redaction の事前切断で切断位置の非空白列と private 値の先頭部分を捨てる。出力 tail の切れた先頭行・切れた単一長大行は保持しない | `test_tampered_log_is_revalidated_and_redacted_on_read`（HTTP。秘密形状・制御文字・bidi・不正型・不正 status/cause/evidence・深い JSON・不正 UTF-8・長大行。正当な exit code と秘匿化済み行は残る）、`test_report_falls_back_to_the_journal_when_a_record_slips_through`、`test_redaction_cut_never_keeps_half_a_secret`、既存の tail 試験を新方針へ更新 |
| P2-3 ログパスのリンク／特殊 file 境界 | 毎回の全祖先 lstat（symlink・reparse・非ディレクトリを拒否）、通常 file のみ `O_NOFOLLOW|O_NONBLOCK` で開き `fstat` 再確認、新規は `O_EXCL`、ローテーション先・prune 対象も通常 file のみ。§2.5 の保証範囲を実装に合わせて記述（競合の完全防止・Windows ACL は主張しない、prune 基準は瞬間上限ではない） | `test_symlinked_parent_or_ancestor_is_refused`、`test_directory_swapped_after_first_use_is_refused`、`test_special_files_are_never_opened_or_followed`（FIFO・ディレクトリ、10 秒の hang 検知付き）、`test_rotation_target_link_is_refused`、`test_windows_reparse_attribute_is_refused`（reparse 属性の stub、全 OS で実行） |

結果（Cloud、Linux）: 本ファイル 73 passed、全 pytest 2107 passed / 13 skipped / 1 xfailed、Vitest 710 passed、
Setup 系 E2E 3 spec 17 passed、ruff・format・mypy（Linux／win32）・schema 8 種・`uv lock --check`・PowerShell BOM 合格。
POSIX 専用の symlink／FIFO 試験は Windows CI では skip（Windows の reparse 判定は stub 試験で全 OS 実行）。
最終 HEAD の CI は PR #102 に記録する。**Windows／Intel 実機は NOT_RUN、#101 の根本原因は未特定、総合 CONDITIONAL**。

### 8.1 #102 再レビュー（2026-11-30、[review 6108299863](https://github.com/zawa356/Utteran/pull/102#pullrequestreview-6108299863)）後の補足

- Windows pytest の setup エラー 2 件（`PYTEST_CURRENT_TEST` の 32,767 文字制限）: 不正 trace 10 種の parametrize に短い固定 ID
  （`evidence-list` … `oversized-json`）を付けた。入力データ・期待結果・件数（10＋14 ケース）は不変、Windows skip の追加なし。
  他の試験の長い ID は既存のもの（最長 1,871 文字、Windows CI で合格済み）で変更していない。
- §6.4 に新 clone の frontend ビルド（Node 22 の確認、`npm.cmd ci`／`npm.cmd run build` の終了コード、bundle の存在確認）を追加。
- §6.6 にキュー再開前の確認（他の待機項目がないこと、ある場合はオーナーの明示了承がある場合だけ）を追加。
- 実機の手順（§6）は引き続き**未実施**。

## 9. #101 恒久修正: private whisper.cpp staging のパス表現統一（2026-12-01、オーナー承認、0.1.72 据え置き）

指示: [PR #102 コメント 7296296455](https://github.com/zawa356/Utteran/pull/102#issuecomment-7296296455)。基点 `5ec9d51`。
実機証拠（[7295775687](https://github.com/zawa356/Utteran/pull/102#issuecomment-7295775687)・[7295974127](https://github.com/zawa356/Utteran/pull/102#issuecomment-7295974127)）:
`stage=native_inference`、`child_outcome=inference_failed`、`exception_types=ValueError`、`detail` に `is not in the subpath of`。
TEMP/TMP を専用 ASCII ディレクトリにしたときだけ Setup 6/6 が完了した（暫定回避。製品解決ではない）。

### 9.1 根本原因

`WhisperCppBackend.transcribe()` の private 経路（B4 smoke・v1 worker）は、`tempfile.TemporaryDirectory()` の**字句表現**
（`%TEMP%` の綴りのまま）を root とし、ASR モデル・音声・出力を root からの相対引数にして、子を root を cwd として起動する。
VAD だけは `build_command()` → `_resolve_vad_model()` が `settings.vad_model.expanduser().resolve()` を返し、その文字列を
`Path(...).relative_to(temporary_path)` で相対化していた。`Path.resolve()` は Windows では 8.3 短縮名を長い名前に、junction や
symlink を実体に展開する（POSIX では symlink の TMPDIR を展開する）。TEMP が別名を含むと、解決済みの VAD パスは未解決の root
配下に見えず `ValueError: ... is not in the subpath of ...` になる。例外は native 子の起動前（0 ms）に起き、smoke の子は
プロトコル上の `inference_failed` を報告して exit 0 で終わる — 実機の観測と一致する。ASR モデルは root から字句的に作るので
影響を受けず、VAD 無効なら起きない。

- 再現（Cloud、Linux、実別名）: TMPDIR を symlink にすると、修正前のコードで実機と同じ `is not in the subpath of` が出る
  （`tests/test_whisper_cpp_private_staging_101.py` の修正前実行で 11 件失敗）。
- Windows の 8.3 短縮名・junction の実別名による再現: Windows CI の同じ試験で実施（別名を作れない runner では
  `NOT_RUN:` 理由付き skip）。**実機の TEMP の具体的な短縮名／別名の形と、実機での例外発生行は未確認**（ログは公開しない方針）。
  上記の機序と、ASCII・別名なしの TEMP で成功した事実は整合するが、実機の綴りでの直接確認ではない。

### 9.2 修正（`src/utteran/asr/whisper_cpp.py`）

- private 経路の VAD 引数を、`build_command()` が出力した解決済みの綴りから作らない。自分で staging した
  `temporary_path / "vad-model" / <name>` を、ASR モデルと同じ字句 root に束縛した相対パス（`vad-model/<name>`）として渡す。
- 新しい `_private_relative(path, root)` を ASR モデルと VAD の両方に使う: root から作った子であること（`..`・空・root 自身を拒否）、
  root と子を**同じ方法で解決した形同士**で比べて物理的にも root 配下であること、子が symlink でない通常ファイルであること、
  元のパスと同一ファイル（`samefile`）であることを確認する。外れたら固定文言 `BackendUnavailableError("private staging path
  outside root")`（パスを含まない）で fail closed し、子を起動しない。`os.path.relpath` で境界を無条件に緩めない、絶対パスに戻さない。
- 変えていないもの: private stdin transport（引数は stdin、argv は `--utteran-stdin` のみ）、cwd（字句 root のまま）、GPU identity
  （Vulkan 名・OpenVINO LUID）、route 照合、`openvino` の `--no-gpu`、VAD 必須（private で VAD モデル欠如は `ModelNotFoundError`）、
  CPU fallback なし、B4 証拠・ready 判定、話者分離、秘密保護。non-private（従来 CLI）経路の引数（絶対パス）も不変。
  恒久的な TEMP 変更はしない。

### 9.3 `log.state=partial` / `invalid_records=1`（別原因、同じ PR の診断機能の欠陥として限定修正）

実機 report の `invalid_records=1` は本障害とは**別原因**。話者分離の工程 target `pyannote:pyannote/speaker-diarization-community-1`
の `pyannote/speaker-diarization-community-1` がちょうど 40 文字で、書込み時の自由文秘匿化（40 文字以上の連続を `<long>` に置換）が
`pyannote:<long>` に変え、読込み時の識別子検証（`[A-Za-z0-9._:/+-]`）が `step_started` record を不正として捨てていた。
community-1 を含む全 attempt で 1 件ずつ発生する。原因の診断値（smoke_result）は失われていなかった。

修正: `utteran_contracts.redaction.redact_identifier()` を追加し、計画・カタログ識別子（`target`／`recipe_id`／`model_ref`／
`engine`、および `execution` の文字列値）は値ごと「そのまま保存」か「破棄」のどちらかにする（部分秘匿の値は残さない）。
保存するのは、識別子の形で `redact_text` が値を変えないもの（従来も保存されていた値）と、既知のセットアップカタログ
（`SETUP_MODELS` の ref・model_id・repository_id。core カタログとの drift は既存試験で検査）に完全一致するものだけ。
`<long>` 規則の例外はこの既知値に限る（#102 review P2 で、当初の「区切りごとの部分が 32 文字未満なら許容」を廃止。
`"A"*20 + "-" + "B"*20` のような区切り入りの不透明な値は破棄し、永続 JSONL に残らない）。読込み側の検証・再秘匿化、
自由文（`detail`・出力行）の秘匿化は不変。

### 9.4 試験（Cloud、合成。実 GPU・実モデルではない）

`tests/test_whisper_cpp_private_staging_101.py`（native 子だけを合成 runner に置換。staging・command 構築・相対引数・境界検査は製品コード）:

| 区分 | 内容 | Linux | Windows CI |
|---|---|---|---|
| 別名 TEMP（VAD 有／無） | symlink TMPDIR・junction・8.3 短縮名（長い日本語名ディレクトリ）。cwd は字句 root、引数はすべて相対、絶対パスが子に渡らない | symlink 実施、junction／短縮名は `NOT_RUN` skip | 3 種とも実施（作れない場合は `NOT_RUN` skip、`-rs` で理由表示） |
| Unicode TEMP | `vulkan`／`openvino_vulkan`／`openvino`（`--no-gpu`・OpenVINO IR 同梱 staging） | 実施 | 実施 |
| non-private 経路 | 別名 TEMP で絶対引数・cwd なし・`--no-gpu` なし（従来どおり） | symlink のみ | 3 種 |
| 境界外拒否 | 外部・`..`・root 自身・ディレクトリ・欠如、staging ディレクトリ／ファイルの symlink、transcribe 中に VAD staging が外を指す場合は子を起動しない、固定文言にパスなし | 実施 | symlink 権限がなければ `NOT_RUN` skip |
| 解決済み綴りの無視 | `_resolve_vad_model` が別の綴り（短縮名相当）を返しても引数は `vad-model/<name>` | 実施 | 実施 |

`tests/test_setup_diagnostics_101.py`: community-1 target・execution の往復で `invalid=0`、既知カタログ値だけが `<long>` 規則の例外であること、
token・Windows／POSIX パス・不透明な長い連続（区切りなし／区切り入り 3 種）・資格情報代入・空白を含む値は target・execution とも
保存されず `<long>`／`<path>` も残らない（11 件。review P2 の区切り入りケースは P2 修正前のコードで失敗）。

修正前のコードでは上の whisper.cpp 試験 11 件・診断試験 7 件が失敗することを確認した。全体の結果・HEAD・CI は PR #102 に記録する。

### 9.5 Windows Intel 実機の受入（**NOT_RUN**、オーナー／実機担当へ引継ぎ）

Cloud からは実機を利用できない。受入は「元の TEMP/TMP」での次の全項目。暫定回避（ASCII 専用 TEMP）での成功は恒久修正 PASS としない。

1. §6.1〜6.4 の手順で失敗記録を保全し、新 clone（PR #102 の最終 HEAD）へ GUI／`intel` profile を同期する。
2. **TEMP/TMP を元の値へ戻す**（暫定対策の専用 ASCII パスを使わない）。新しい PowerShell で `[IO.Path]::GetTempPath()` と
   `$env:TEMP`・`$env:TMP` が元の値であることを確認し、値は公開しない。可能なら非公開の記録に「短縮名（`~` を含む）か」
   「junction／リダイレクトか」の別だけ残す（`cmd /c "for %I in ("%TEMP%") do @echo %~sI"` と `Get-Item $env:TEMP | Select LinkType`）。
3. §6.5: `check_runtime_origin.py` が GUI／profile とも `"ok": true`、SHA が最終 HEAD、`diagnostics_revision` が **3**
   （本修正で 2→3。profile 側は `utteran.asr.whisper_cpp` の import 元も確認対象に追加）。
4. 同一構成（wc-vulkan／base／Silero VAD／community-1 XPU）で Setup を再試行し、capability smoke 成功、実行可否 `wc-vulkan / gpu`
   が実行可能になることを確認する。診断 report が出る場合は `log.state=available`・`invalid_records=0` であること。
5. 新 UI から実音声 fixture（合成または同意済みの非機密音声）を文字起こしし、成果物（5 形式のうち少なくとも既定形式）と
   実行 route（encoder／decoder＝vulkan、話者分離 XPU）を確認する。
6. 結果を PASS／FAIL／BLOCKED／NOT_RUN で #102・#101 に固定値の要約として記録する（生ログ・画像・パスは貼らない）。

## 10. H2-A の試行別ログ

詳しい対応結果と実機検証手順は [H2-A](../program/h2-diagnostics-reliability.md) を参照。レポートは選択した試行の記録だけからログ状態と相対ファイル名を返す。最新ファイルに対象の記録がなく、ローテーション世代にだけ残っている場合は `.1.jsonl` を案内する。30 日の保持期限を過ぎた記録は読み取り対象外。試行内の連番の欠落、終端記録の欠落、既知の書き込み失敗は `partial` を示す。再起動後に失敗回数が不明でも、記録が残る範囲で欠落を検出する。旧版に連番がない場合は開始・終端記録を確認する。どの状態でもジャーナルを終了結果の根拠とする。

Setup の失敗詳細と環境画面の「セットアップの試行ログ」から、対象試行の既存フォルダーを OS 標準のファイル管理機能で開く。セッション・Host・Origin の検証下にある `POST /api/v1/setup-operations/{operation_id}/log-folder?attempt_id=…` は、所有する試行と対象ログを再確認し、実保存先のフォルダーを開いて相対ファイル名だけ返す。旧試行も同様に選択できる。要求にファイルパスを指定する必要はない。

通常ジョブは失敗詳細または履歴の試行から `app.log` の該当世代を開き、試行 ID で検索する。詳細な型付き観測は個別ログまたは通常ログに保存され、公開 DTO・SSE には含まれない。Setup の記録と通常ログは異なる保存先を使う場合がある。
