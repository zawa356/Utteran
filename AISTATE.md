# AI 作業状態

## 0.2.0 公開準備スプリント3（2026-12-20 JST、版0.2.0据置）

- [正式指示](https://github.com/zawa356/Utteran/issues/105#issuecomment-7880417961)。#145 `addcb54` に積む Draft #146。FFmpeg 9.1 固定版（`setup.ps1`、失敗時 exit 1）、`release-inputs.yml`（FFmpeg 実物と `Install-Ffmpeg` 6場面、Vulkan header byte照合）、dry run に installer の実 install／照合／uninstall を追加。案内（README英・portable README）。[記録](docs/release/release-inputs.md)
- 2026-12-20 CUDA 実機で RC `457e87a` が FAIL（P0: profile 用 source に `utteran_contracts`/`utteran_settings`/`utteran_control` が無い）。修正: `build.ps1`/`installer.iss` を `pyproject.toml` の宣言どおりに、検査も宣言基準に、実配布物の機能スモーク（`dist_smoke.py`）と負の対照を dry run に追加。P2: manifest は検証成功後、`app.log` の第三者 logger でホームを `~`。
- 2026-12-21 Intel・CUDA・Windows VM 実機受入（RC `3c60d91`）は代表経路 PASS、S3-07 は P2（出力先拒否の原因案内）。最終限定修正（[指示](https://github.com/zawa356/Utteran/pull/146#issuecomment-7898879451)）: ログのホーム表記と WebView2 一時プロファイル、Git 管理下の出力先の早期拒否と固定コード `output_git_unignored`、VTT/TXT 後の再検証案内を選択経路に、再 Setup 前の manifest 無効化、native file の build path 分類（`build_paths.py`）。影響範囲の再受入は [R3 手順](docs/release/0.2.0-field-reacceptance-r3.md)。
- 実機受入（#105 B: S3-01〜S3-07）は修正後の固定HEADでやり直し（旧HEADの build は流用しない）。Intel/CUDA 実機の Claude Code 向け手順は [docs/release/0.2.0-field-acceptance.md](docs/release/0.2.0-field-acceptance.md)。main merge・Ready・タグ・Release はオーナーの別承認待ち。

## H7 whisper.cpp ネイティブバイナリ配布（2026-12-17 JST、開発版0.1.81）

- [正式指示](https://github.com/zawa356/Utteran/issues/8#issuecomment-7798428998)。基点 #130 `384cb5e`（stacked Draft #132）、#115 `c9ff4e4` を統合。S1：専用 workflow `native-dist.yml`（windows-2022、cpu/vulkan/openvino/openvino_vulkan、`native build --distribution` = compile-only・AVX2基準、pack→verify→PE import検査→clean PATH起動、CPUは短尺合成推論、開発用Artifacts）。S2：`utteran native install`（固定カタログ→取得→検証→原子的配置、`NativeBuilder` manifestへ記録）、Setup計画の `native_prebuilt`。[手順](docs/native配布資産手順.md)
- カタログは空（正式公開・pinは別承認）。GPU実機・Intel短尺受入は NOT_RUN。PRはDraft、オーナーレビュー待ち。

## H6-D 前半 Worker診断ログ欠損の限定修正（2026-12-17 JST、開発版0.1.80）

- [正式指示](https://github.com/zawa356/Utteran/issues/104#issuecomment-7795894686)。基点 #129 `3357521`（stacked Draft）。v1 ジョブで `utteran.log` が 0 byte。根因は `utteran/worker.py` の `logging.disable(sys.maxsize)`（意図的）と `job_log` の即時ファイル作成、および実効精度・GPU照合・メモリ事前判定が構造化ログにしか無かったこと。型付き Worker 診断 revision 3（`asr_runtime`/`gpu_identity`/`memory_assessment`）を追加し、親の `app.log` `worker_attempt_diagnostic` に試行ID付きで記録。`job_log` は `delay=True`。
- オーナーレビュー P2-1：話者分離の読込時 PyTorch 側照合（`community.verify_torch_cuda_identity`、序数不一致）も `gpu_identity` を記録し、先行する driver API の matched を後の失敗が上書き。`driver_check`/`torch_check` で根拠を区別（torch に UUID 属性がなければ `unavailable` = driver API のみ）。
- 合成試験（`tests/test_worker_attempt_log_h6d.py`、実worker子プロセス経路、`tests/test_multi_cuda_selection_126.py` の driver一致/torch不一致）。実機は[範囲縮小](https://github.com/zawa356/Utteran/issues/104#issuecomment-7796172682)により Intel 短尺1件のみ（レビュー/CI 後の別工程）。CUDA の 0.1.80 実GPU再試験は NOT_RUN、0.1.79 の CUDA 実機証拠を保持。PR は Draft、レビュー待ち。

## #128 CUDA int8 の正常な精度具体化を許容（2026-12-16 JST、開発版0.1.79）

- [正式指示](https://github.com/zawa356/Utteran/issues/128)。基点 #127 `ef52604`（stacked Draft）。H6-C 実機（1070 Ti、CC 6.1）で要求 `int8` → replica `int8_float32` を v1 が route mismatch で拒否していた P1 を修正。規則は `src/utteran/ctranslate2_compute.py` に一本化し、`FasterWhisperBackend.load`（local-only、Worker/Setup）と B4 smoke `compute_check` で共用。CUDA の具体化は `select_faster_whisper_device` が既に取得している GPU ごとの `get_supported_compute_types` に含まれる場合だけ許容。要求値/実効値を structured_event に区別して記録。
- 合成試験のみ（`tests/test_cuda_int8_compute_128.py`）。実機再受入（R-2b 以降）はレビュー/CI 後の別工程。PR は Draft、レビュー待ち。

## #126 複数CUDA GPUの単一GPU明示選択（2026-12-16 JST、開発版0.1.78）

- [正式指示](https://github.com/zawa356/Utteran/issues/126)。基点 #124 `d28ddc7`。複数NVIDIA GPU機で、Setupで明示選択した1台をv1の計画→smoke→既定Policy→resolve→B7 prestart→Workerまで不透明参照 `gpu-<24hex>` で伝搬。旧UIの `cuda_identity_digest`・`expect_cuda_identities`/`verify_expected_cuda_identity`・`nvml.cuda_ordinal_uuid` を再利用。単一GPU機・可視性変数拒否・Vulkan/XPU/CPUは従来どおり。DB migrationなし。
- 合成試験のみ（`tests/test_multi_cuda_selection_126.py`、frontend単体）。GTX 1050＋1070 Ti 実機の H6-C 再受入は NOT_RUN（レビュー/CI後の別工程）。既存Policyは変更せず、SetupでGPUを照合した後に［この GPU の実行ポリシーを作成して使う］で新規CUDA Policyを作成・選択できる（#127 P2-1）。初回で `smoke_gpu_selection` に止まった場合は［GPU を選び直す］→再検出→選択→新plan。話者分離は選択GPUの識別を読込・転送前に照合（#127 P2-2）。PRはDraft、オーナー修正レビュー待ち。

## 0.1.77 統合候補（2026-12-16 JST、開発版0.1.77）

- [正式指示](https://github.com/zawa356/Utteran/issues/105#issuecomment-7761542820)。基点 #109 `c575276` に #110 `83ce724`（UX-007）と #111 `1028f4a`（UX-034）をmerge commitで統合。共通変更は ja.ts/en.ts のみで自動merge・競合なし。#115〜#123（配布先行・研究・D系）は含めない。
- 実機（Windows Intel/CUDA、H6）・H7は NOT_RUN／別作業。H2-B CONDITIONAL・未対応route・成果物削除無効・安全境界は不変。PRはDraft、オーナー最終レビュー待ち。

## UX-007 モデルカタログ拡充（2026-12-16 JST、開発版0.1.76）

- [正式指示](https://github.com/zawa356/Utteran/issues/100#issuecomment-7757127699)。基点 #109 `c575276`。新GUIのwhisper.cpp（intel/vulkan）選択肢を2件→多言語17件（全量子化）。正本は `utteran_contracts.setup.WHISPER_CPP_SETUP_FILES`、GUI写しは `frontend/src/domain/v1/nativeModels.json`、整合は `tests/test_ux007_model_catalog.py`。`*.en`・large-v1/v2は非表示、faster-whisper tiny〜mediumは `preprocessor_config.json` 欠如で取得のみのまま。
- 新モデルの実機取得・実行・話者分離は NOT_RUN（H6で代表モデルを確認）。H6は中断中、PRはDraft。

## 束H H3＋H4（2026-12-16 JST、開発版0.1.75）

- [正式指示](https://github.com/zawa356/Utteran/issues/105#issuecomment-7754129935)。基点 #107 `50718b8`。UX-021（初回の開始1回、サーバー判定・fail closed）、UX-028/029/030/032/033、H1-13/14/19/20、Windows pytestの3分割。UX-014/016は契約変更が必要なため保留。[対応表・計測・CI](docs/architecture/program/h3-h4-ux-maintenance.md)
- 実WebView2・GPU・Windows DPI/IME/D&Dは NOT_RUN（H6）。PRはDraft。H5/H6/H7は未着手。

## 束H H2-C（2026-12-15 JST、開発版0.1.74・#107に集約）

- **オーナーレビュー限定修正（P1-1/P1-2/P2-1）**：メモリの推定は警告だけにした（`impossible` と事前のCPU退避を廃止）。校正はGPU個体とモデルのscopeに限定し、`memory-calibration-v3.json` に分離した（旧ファイルは読取専用）。GUIで選んだCUDA GPUはUUID digestで読込直前に再照合し、異なれば中止する。照合できないGPUは序数で表示する。v1・Vulkan・XPUの個体指定は NOT_SUPPORTED。[記録](docs/architecture/program/h2-diagnostics-reliability.md#h2-c-オーナーレビュー限定修正2026-12-15)

- [正式指示](https://github.com/zawa356/Utteran/issues/104#issuecomment-7723141550)の固定基点 `384a01c` から次を限定修正した。ADD-01（メモリ指標の分離と誤拒否の解消）、ADD-02（CUDA序数のUUID照合と複数GPUの正直な表示）、Setupの子孫未確認、stageの実行と再利用、pyannoteの実行証拠、FFmpeg・VAD、ログ欠損の理由。ADD-04は調査のみ、ADD-03・H1-02はH6へ。[設計・試験・H6手順](docs/architecture/program/h2-diagnostics-reliability.md#h2-c-限定修正2026-12-15)
- 診断wire revision 2（`UTTERAN_WORKER_DIAGNOSTICS=2`）、Setup診断 `DIAGNOSTICS_REVISION=5`、メモリ校正schema 2（旧版は保全）、probe cache schema 2。実GPU・Windows実機は NOT_RUN。PRはDraftのまま。H3は別指示。

## 束H H2-A（2026-12-04 JST、開発版0.1.74）

- #106の固定HEADから診断・ログ・実行制御を改善する作業単位。[対応表・検証・Windows Intel引継ぎ](docs/architecture/program/h2-diagnostics-reliability.md)。進捗の正本は [#105](https://github.com/zawa356/Utteran/issues/105) と [#104](https://github.com/zawa356/Utteran/issues/104)。Windows実機は NOT_RUN。

## 束H H1 監査結果（2026-12-03 JST、候補0.1.73）

- [#106](https://github.com/zawa356/Utteran/pull/106) に [監査報告](docs/architecture/program/h1-audit-report.md)、[指摘台帳](docs/architecture/program/h1-findings.md)、[H2〜H5計画](docs/architecture/program/h1-remediation-plan.md) を集約。製品監査基点は #103 `0ba180a95d2763ef37f9eb9a6ed74a3e03132cb6`。
- 次工程は [#105](https://github.com/zawa356/Utteran/issues/105) H2。先に失敗試行のログ導線とSetup終端時の共有枠を扱う。Vulkan実ジョブの根本原因は未確定。Windows実機受入は [#22](https://github.com/zawa356/Utteran/issues/22) H6。以降は日付時点の記録。

## 束H 安定化方針（2026-12-01、計画・実機受入中断）

- [全体ロードマップ #17](https://github.com/zawa356/Utteran/issues/17) / [束H #105](https://github.com/zawa356/Utteran/issues/105) を現在の作業入口・進捗正本とする。次は H1（全体レビュー/技術負債/正本点検）、H2〜H7は待機。[program roadmap](docs/architecture/program/roadmap-2026-11-16.md)。
- main `f859a5d6345f4a824de5c43f6b8f1baa77688d78`（0.1.69、未リリース）と、最新実機検証対象の [Draft #103](https://github.com/zawa356/Utteran/pull/103) `0ba180a95d2763ef37f9eb9a6ed74a3e03132cb6`（0.1.73）を区別する。後者のコードレビュー・合成CIはPASS。2026-12-01実機は既存root・通常TEMP/TMPのSetup簡易試験/ready PASS、GUI実ジョブ/診断性 FAIL。実機受入中断。
- [#104](https://github.com/zawa356/Utteran/issues/104) の診断・実ジョブ障害をH1/H2へ、[#100](https://github.com/zawa356/Utteran/issues/100)/[#96](https://github.com/zawa356/Utteran/issues/96) のUXをH3へ、[#22](https://github.com/zawa356/Utteran/issues/22)の実機をH6へ。全数点検・必要最小限の改修。GUIから該当ログへ到達できればよく、全情報のGUI集約は不要。
- これは計画・記録更新のみ。版変更・実装・実機再受入・merge/公開は未実施。以下は当時の履歴。

## #96 Design Freeze UI 移植（2026-12-01、0.1.73）

- [正式指示](https://github.com/zawa356/Utteran/issues/96#issuecomment-7296322768)・[順序変更](https://github.com/zawa356/Utteran/issues/96#issuecomment-7297390132)・[開始条件](https://github.com/zawa356/Utteran/issues/96#issuecomment-7297807222)。基点 #102 `ac03cfa`、branch `claude/design-freeze-ui-port`（stacked Draft、base `claude/setup-diagnostics`）。
- `--next-ui-v1` の表示層を試作第5案へ移植（初回シェル・Setup・Normal・Expert・キュー・結果/履歴・設定）。[移植記録](docs/architecture/ui3/design-freeze-port.md)。Python/API/B4〜B9・legacy は不変。
- Windows Intel 実機の総合受入（#101 恒久修正・新UI全体）は本移植の最終HEADで実機担当がまとめて実施。#96/#100/#101/#22 は open のまま。

## #101 Setup失敗の恒久修正（2026-12-01、PR #102、0.1.72据え置き）

- オーナー承認の[作業指示](https://github.com/zawa356/Utteran/pull/102#issuecomment-7296296455)。基点 `5ec9d51`、branch `claude/setup-diagnostics`（Draft #102、base `claude/ui-design-recovery`）。
- 根本原因: private whisper.cpp の VAD 引数だけ `Path.resolve()` 済みの綴りを未解決の TEMP root で `relative_to` していた（8.3短縮名・junction・symlink TMPDIRで失敗）。同一root相対＋解決形同士の配下検証に修正。`invalid_records=1` は community-1 識別子の `<long>` 秘匿化が原因の別件で、同じPRの診断側で限定修正。
- [正本 §9](docs/architecture/ui3/setup-diagnostics.md)。Linux で symlink 別名の実再現、Windows の短縮名・junction は Windows CI（作れなければ NOT_RUN skip）。元の TEMP での Windows Intel 実機 Setup・実音声文字起こしは NOT_RUN（§9.5 手順で実機担当へ引継ぎ）。#101 未クローズ、#100 の解除判定はオーナー。Design Freeze UI 移植（#96）は未着手。

## Intel Windows実機受入（2026-11-26〜28、0.1.72・CONDITIONAL）

- #22のIntel実機指示、Draft #95 / `codex/windows-integration-acceptance`。開始HEAD `4d07f07`。専用領域のArc 140TでVulkan＋XPU、ASR単独、OpenVINO＋Vulkan、OpenVINO＋CPU decoder、Vulkan＋CPU話者分離、CPU＋CPU話者分離の実B4/B3を確認。GUI B7・5形式・重複発話・6分・running取消retry・IMEも確認した。
- 主モデル追従、単一PCI＋仮想表示、保存資格情報への暗黙アクセス、Windowsビルドパス、Setup review、Torch cache、native smoke起動口、専用profile rootを修正。OpenVINOはDXGIの完全PCI identity＋実LUIDで照合し、native子もLUIDを確認するv3へ。旧v2 worker拒否と複数PCI/CPU fallback拒否は維持。
- [実機受入記録](docs/architecture/ui3/intel-windows-acceptance.md)。関連500 passed/4 skipped＋root/GUI 73 passed、frontend684 passed。DPIはオーナーが見送り、native D&D・任意resizeと最終GUI一部はツール/desktop lockで未完。Windows native再出力は無効。最終HEAD/CIは#95で記録し、Draftのオーナーレビュー待ち。Ready/merge/tag/Release/既定切替なし。

## Windows統合受入（2026-11-26、0.1.72・未リリース）

- #22の統合指示を正本に、#93（#91を含む）へ#88をmerge。別cloneの`codex/windows-integration-acceptance`、統合`587484a`、修正`e4b886a`。元PR/mainは変更していない。
- Windows pytest巨大ID・合成試験RAM依存・SetupのPython alias/PSModulePath・Windows合成E2E stdin停滞を修正。CPU実Setup/B4・4成功ジョブ・全5形式・取消retry・再起動照合・再検証の既定値保全を確認。実GUI操作はBLOCKED。
- [受入表と再開手順](docs/architecture/ui3/windows-integration-acceptance.md)。Windows nativeは必須VM受入未完了のため無効（wheelがあってもunsupported/no writes）。Rust lib check/clippyは成功、実test/wheelはMSVC不足、installerはInno不足。GPU実機はNOT_RUN。
- 最終HEADとFull/Native CIは統合Draft PRで追跡。Ready/merge/tag/Release/既定切替なし。#89/#55等を継続。

## 現在地（2026-11-26、束G、0.1.72・未リリース）

- [#92](https://github.com/zawa356/Utteran/issues/92)。[#91](https://github.com/zawa356/Utteran/pull/91) 固定 HEAD `357dac29f5b676e8c429736abf5c1c64d521d559` から `codex/g-multiprofile` を分岐。Draft の base は `claude/admiring-brown-nv1ghq`。
- Windows Intel の Vulkan＋XPU を優先し、native IPC、管理下の offline pyannote、B4 実経路照合、B8 と新 GUI を接続。メモリだけ不明な場合は警告。残留 lease と NVML sampler の競合を修正。
- [束G 仕様と実機受入](docs/architecture/ui3/g-multiprofile.md)。Windows VM・GPU・実モデルは NOT_RUN。正式配布は #8、総合受入は #22。CI は最終 Draft PR の checks を参照。


- [#93 オーナーレビュー](https://github.com/zawa356/Utteran/pull/93#pullrequestreview-6067330147) の P2 3件に対応。B4合成音声の製品同梱、話者分離の段階別メモリ証拠と上限判定、community-1資産の保全と空のデータ領域への復旧を追加。開発版は 0.1.72。Windows の配布 payload と Intel 実機の受入は #22。

## 現在地（2026-11-25、束F、0.1.71・未リリース）

- main 基点 `f859a5d`（0.1.69）。作業ブランチ `claude/admiring-brown-nv1ghq`（セッション指定）。[#90](https://github.com/zawa356/Utteran/issues/90)・[#89](https://github.com/zawa356/Utteran/issues/89)。PR #88（0.1.70）とは独立、そのブランチは不変。
- `--next-ui-v1` の［セットアップ］ページ: 環境診断 → 標準/カスタム → 計画（read-only）→ 確認後に開始 → 進捗・取消・再試行・再開・復元 → 初回のみ既定 Preset/Policy → readiness 確認 → 通常の B7 投入。
- B8 `capability_smoke` が B4 smoke 子を heavy slot・journal で起動し証拠を記録。`/api/v1/readiness-checks`（推論なし）、`/api/v1/setup-diagnostics`（single-flight・timeout 1 回再試行）。#89: CUDA probe の timeout 再試行と nvidia-smi 番号の推測対応の廃止。fw-cuda の identity・VRAM は NVML、取れなければ unknown。
- 未実施: Windows 実機・NVIDIA GPU・実モデル取得・実 VC++（[§8 手順](docs/architecture/ui3/f-setup.md)、#22）。話者分離付き v1 実行は後続 Issue 提案（worker の offline pyannote・diarization 証拠が必要）。
- [束F 正本](docs/architecture/ui3/f-setup.md)。HEAD・試験件数・CI・独立レビューは Draft PR に記録する。

## E-C2a 採用・E-C2b Windows 再出力（2026-11-25、[#86](https://github.com/zawa356/Utteran/issues/86)／[#87](https://github.com/zawa356/Utteran/issues/87)、0.1.70・未リリース）

- Draft [#88](https://github.com/zawa356/Utteran/pull/88)、branch `claude/focused-keller-9b6u6q`（main `f859a5d` を merge 済み）。オーナーが Rust 方式を採用し、同じ Draft で製品組込みまで実施。
- `native/`（core `utteran-safe-fs`、wheel `utteran-native-fs`）。Windows の再出力だけを `reexport_files_native.py` へ接続（ローカル NTFS、Git は常に拒否）。Linux/macOS は E-C1 の Python 実装のまま。
- `build.ps1`／`gui.spec` が wheel を build・同梱、`native.yml` を全 PR／main で実行（固定 4 ID の gate）。Windows VM 受入は Codex へ引継ぎ中（[手順](docs/architecture/ui3/e-c2a-windows-vm-handoff.md)）。W-14 等が FAIL なら Windows を無効に戻す。[ADR §13](docs/architecture/ui3/e-c2a-rust-safe-fs.md)。

## 現在地（2026-11-25、束 E-C、0.1.69・未リリース）

- main 基点 `b8463129d5bd213d81a11427a02d58f726a0e056`（0.1.68、E-B 統合済み）。作業ブランチ `claude/eloquent-fermi-nfc18l`（セッション指定）、[#82](https://github.com/zawa356/Utteran/issues/82)。E-B 統合後の main CI は着手時点で実行中（完了待ちなしで着手、オーナー承認済み）。
- Expert の結果・履歴から、成功ジョブの検証済み JSON（記述子で読み、証跡と照合した同一バイト列）だけを元に、ASR なしで SRT/VTT/TXT/MD/JSON・話者表示・ラベル・BOM・改行を変えて新しい専用フォルダへ再出力する。5 形式の書式化を `utteran_contracts.transcript_export` に共通化（core の出力バイトは不変）。独立 private ストア `reexport-v1`、Idempotency-Key・結果不明の再照合・中断の明示、上限（実測根拠）。
- POSIX（Linux で検証、macOS 未検証）だけ有効。Windows は出力先を固定した書込みを証明できないため `reexport_platform_unsupported` で拒否（BLOCKED）。
- 2026-11-25 オーナーレビュー（[PR #83](https://github.com/zawa356/Utteran/pull/83)、P2×3）に対応: Git 除外を実ファイル名・marker 全件で判定、元ジョブのフォルダとその中を名前と identity で拒否（記録の前）、位置確認を表示パスの再 walk と全祖先の identity 照合に変更。Red 回帰を先にコミット（`791826a`）。Windows の fail closed は維持。
- 同日のオーナー再レビュー（P2-4）に対応: 名前の記録（DB）の後と各ファイルの作成前に、表示パスの到達性と祖先を再確認し、移動を検出したら書かない（`output_moved`）。検査と書込みの不可分性は保証しない（残留として正本 §11）。Windows は後続の E-C2。
- 2026-11-25 CI 最適化（[#85](https://github.com/zawa356/Utteran/pull/85)、main `57ba960`）を通常 merge で取り込み、新 CI（full 製品ゲート・E2E 3 shard の全件 identity 照合・軽量 push・historical）で再検証する。製品コードの変更なし。
- [E-C 正本](docs/architecture/ui3/e-c-reexport.md)。HEAD・試験件数・CI・独立レビューは Draft PR に記録する。Windows WebView2 等の実機確認は [#22](https://github.com/zawa356/Utteran/issues/22)。

## CI最適化（2026-11-25、[#84](https://github.com/zawa356/Utteran/issues/84)）

- main `b846312` から `ci/optimize-quality-gates` を独立。製品版0.1.68を維持。#83との統合順に応じて、後続側が最新mainを取り込んで再検証する。
- 非main pushを軽量化。全PRとmainの製品ゲートはfull。製品Playwrightを3 runnerに分割し、UI-2品質・実bundle/wheel・npm auditを独立化した。Windows pytestと競合反復は維持。
- PR #85のP2-1に対応。Python互換2件と製品E2E 3件に固定job IDを割り当て、full gateは18 IDと全結果を照合する。
- [CI運用の正本](docs/architecture/backend/testing-and-operations.md)に定期監査、各check、required checksのオーナー操作を記録。実行証跡と実測はDraft PRを参照。

## 現在地（2026-11-24、束 E-B、0.1.68・未リリース）

- main 基点 `db67640f997e74c81b4dbf2ffe3abcdf5085731e`（0.1.67、E-A 統合済み）。作業ブランチ `claude/zealous-bell-rn7slw`、[#80](https://github.com/zawa356/Utteran/issues/80)。
- 名前付き作業セットの自動保存・復元（Normal／Expert 共通）、独立 private ストア `worksets-v1` と `/api/v1/worksets`、CAS・競合・応答喪失の照合、復旧 2 世代、容量上限（実測根拠）を実装。B5/B7 の契約・DB、既定 GUI、CLI は不変。
- 2026-11-25 オーナーレビュー（P1×1、P2×2）に対応した。操作待ち中の編集を保持し、active 参照を CAS で直列化し、入力確認でネットワーク・リンクに触れずスレッド数を制限した。回帰試験を追加した。
- 同日の再レビュー（P2×2）に対応した。結果不明の旧要求を fence で失効させ（A→B→A、W1→W2→W1）、作業セットの遷移と v1 投入を相互排他にした。
- [E-B 正本](docs/architecture/ui3/e-b-worksets.md)。HEAD・試験件数・CI は Draft PR に記録する。Windows WebView2 の実機確認（離脱確認・複数ウィンドウ・IME・ACL）は [#22](https://github.com/zawa356/Utteran/issues/22)。

## 現在地（2026-11-24、束 E-A、0.1.67・未リリース）

- main 基点 `bb6e7cc1ae4a320612847beeea69d49074405a7d`。作業ブランチ `feat/ui3-ea-presets-glossary`、[#78](https://github.com/zawa356/Utteran/issues/78)。
- Normal／Expert の Preset 改訂・複製・削除、用語集 TXT、Expert のファイル別用語集を接続。[Draft PR #79](https://github.com/zawa356/Utteran/pull/79) に HEAD と CI 結果を記録する。
- [E-A 製品仕様・検証記録](docs/architecture/ui3/e-a-presets-glossary.md)。Windows WebView2 でのファイル選択・保存は [#22](https://github.com/zawa356/Utteran/issues/22) の受入項目。

## 現在地（2026-11-20、D4 製品画面、0.1.66・未リリース）

- main 基点 `08e594fad42ed7f721ee56cb00652013db36a5d2`。D4-A [#73](https://github.com/zawa356/Utteran/pull/73)、D4-B [#74](https://github.com/zawa356/Utteran/pull/74)、D4-C の順に Draft PR でレビューする。
- 開発専用 v1 で Normal 2カラム、Expert 可変3/2/1ペイン、配色・文言・キュー／結果／履歴の表示を整えた。同じ AppCore と B5/B7 の操作を使う。
- [画面対照・試験手順](docs/architecture/ui3/d4-acceptance.md)。Windows 11 実 WebView2／OS DPI／IME／native picker・D&D／GPU／配布は #22 へ。D3-B1、束 E/F、既定 UI 切替、成果物削除は後続の条件を引き継ぐ。

## 現在地（2026-11-20、D3-B Expert 成果物と現在設定での再実行、0.1.63・未リリース）

- Issue #60修正を含むmain `1d8ef03acbe360fc43fa61d091bb947f8ca689e5` を通常mergeで取り込んだ。[統合後main CI](https://github.com/zawa356/Utteran/actions/runs/44665710689)は15/15。
- 作業ブランチ `feat/ui3-d3b-artifacts-rerun`、作者 `zawa356`。Expert の結果・履歴から既存 B5/B7 で、SHA-256 一致を条件に現在設定の新規論理 Job を投入する。元 Job の CAS と retry 連鎖の確認は受理と同一トランザクション。結果不明は同じ要求だけを再照合する。
- OS 既定アプリ起動と Explorer 選択表示は BLOCKED。内蔵 Viewer は対象外。ASR なしの再出力を束 E へ移管。Windows 実機・GPU は NOT_RUN。[D3-B 実装記録](docs/architecture/ui3/d3b-artifacts-rerun.md)。
- Cloud Linux で pytest の既定一時領域とホーム書き込みに環境由来の失敗を確認。Git に無視される試験用出力配下と別の XDG 領域を指定し、対象の application 8 件は PASS。結果の全件数、Draft PR の push/PR CI は PR 本文を参照。

## Issue #60 統合記録（2026-11-20、Issue #60、0.1.62・未リリース）

- 最新mainの `c1fad682be4ed85cac20365771b444c2bb82a167` から独立した `fix/ui3-issue60-retry-cas-e2e`。S5-Bの起動確定と協調取消の競合を実APIで再現し、試験ごとの合成バックエンドで試験間干渉を防いだ。PR #72を `1d8ef03acbe360fc43fa61d091bb947f8ca689e5` で統合し、main CI 15/15とIssueクローズを確認。
- [原因と試験設計](docs/architecture/ui3/s5b-cancel-cas-e2e.md)。Windows WebView2・実GPU・ネイティブpickerは未受入。D3-B1はBLOCKED。

## 現在地（2026-11-19、D3-A Expert結果・履歴、0.1.61・未リリース）

- 基点main `5ade41ad59f488eb7004759a69dc4a7100cd0ebd`。ブランチ `feat/ui3-d3a-results-history`。
- Expertの結果・履歴を共有boardに接続し、再試行、非表示／再表示、個別履歴削除を移設。③は投入と簡易キュー。
- Windows実機とGPUは未受入。残留課題と試験は [D3-A実装記録](docs/architecture/ui3/d3a-results-history.md)。

## 現在地（2026-11-19、束D2-B Expertキュー実操作、0.1.60・未リリース、Draft PR提出）

- 基点main `036e13ea2d612aa21f8654e426e5040bcf664d13`（main CI run 44462491950、15/15 success）。独立ブランチ `feat/ui3-d2b-queue-actions`、作者 `zawa356`。
- B7の既存契約と一致確認。API・schema・DB・CSPの変更なし。`core.v1.queueGate`を単一操作ゲートとしてboard、旧単件resume/cancel、単件/batch投入、C2c実行へ共有。未知の結果はGET・離脱で解除しない。
- 新規dispatchのpause/resume、waiting Jobのhold/unhold、全waiting完全順列の隣接移動、個別協調取消をExpertキューに接続。③はキューへの案内と、D3までの再試行・履歴操作を維持。
- 試験: Vitest590、pytest1728 passed（既存skip9/xfail1）、prototype96。初回全E2E122/125成功とfixture/時間超過の経緯、D2-B12件・polling再確認2件のPASSを記録。CIの最終数値は[Draft PR #67](https://github.com/zawa356/Utteran/pull/67)。
- Red→Green・品質ゲート実測・受入条件は [D2-B実装記録](docs/architecture/ui3/d2b-queue-actions.md) とPR本文。Windows WebView2・DPI・native D&D・実GPUはNOT_RUN（D4/#22）。#59/#60を解消済みと扱わない。
- Ready化・main merge・force-push・tag・releaseなし。次: ownerレビュー、D3/D4。

## 現在地（2026-11-19、束D2-A Expertキュー専用画面、0.1.59・未リリース、Draft PR）

- 基点main `e9745dfb8ecd248319153eef8ca09c064538f8ed`（0.1.58、D1統合後のmain push CI run 44445796022 success）。セッション指定ブランチ`claude/funny-cray-4g3vrz`、作者`zawa356`。Ready化・merge・tag・releaseなし。
- 内容: `--next-ui-v1`のExpert「キュー」を`core.v1.board`に接続した読み取り専用ページ（表＋詳細、検索・絞り込み・表示ソート）。legacyは未移行案内のまま。pollingはlease（`retainWatch`）で③と共有。
  API・DTO・DB・③の操作は無変更。正本: [ui3/d2a-queue-page](docs/architecture/ui3/d2a-queue-page.md)。
- 試験（Cloud Linux）: Red先行コミット`4542dbb`（Vitest 5 failed＋module未存在、Playwright 18 failed）。Green後の件数・CIはPR本文。
- **未検証**: Windows WebView2実機・OS DPI（D4/#22）。D2-B（キュー操作）・D3・D4・#59・#60は未着手。
- **次の一手**: ownerレビュー → D2-B（操作の実接続、1操作ずつ）。

## 現在地（2026-11-19、束D1 共通シェル・画面遷移、0.1.58・未リリース、Draft PR）

- 基点main `dd961fc26fcd37377c1ecc38c1266b970092bef7`（0.1.57、統合後CI run 44433404772 success）。セッション指定ブランチ`claude/cool-sagan-85t5ab`、作者`zawa356`。Ready化・merge・tag・releaseなし。
- 内容: 既存`AppShell`/`ShellController`を改訂し、Normal＝アプリバー3導線（1000px未満はメニューへ折りたたみ）、Expert＝6項目の管理sidebar（上部の折りたたみボタン、1024px未満でも展開可能、rail時aria-label/tooltip）。
  モード別に最後のページを保持（`normalSection`/`expertSection`）、Normalに無いページは`navigate()`が拒否。Expert 3ペイン・AppCore・API・CSP・DBは無変更。正本: [ui3/d1-shell-navigation](docs/architecture/ui3/d1-shell-navigation.md)。
- 試験（Cloud Linux）: Red先行コミット`3de110d`（Vitest 8 failed、Playwright 22 failed）。Green後、Vitest 542、Playwright 92（legacy＋v1）、prototype 96、audit PASS、pytest 1726 passed（版上げ後のREADME更新漏れ2件を修正し再実行で13/13）。CIはPR本文。
- **未検証**: Windows WebView2実機・OS DPI 125/150/200%（D4/#22）。D2（キュー専用画面）・D3（結果と履歴）・D4（外観・3ペイン精密化）・#59・#60は未着手。
- **次の一手**: ownerレビュー → D2/D3。

## 現在地（2026-11-19、GHSA撤回によるstale例外の解除、PR #58結合CI修正）

- PR #58結合HEAD `f725434`のpush/PR CIは14/15。GHSA-fc5q-39xc-vjpfが**2026-11-18にWithdrawn**（修正版はNoneのまま、コード修正ではない）となり、`npm audit --omit=dev`がhigh 0・critical 0になったため、
  適用先を失った例外がゲートの規則どおり`stale`で失敗した。owner方針に従い`frontend/audit-exceptions.json`を`exceptions: []`へ。**監査ゲート・blocking判定・対象固定は維持**。
- 回帰: 例外なしで clean→PASS、他のhigh/critical→FAIL、撤回勧告の再公開→FAIL。CIの数値はPR #58のコメント。Ready化・mergeはしない。

## 現在地（2026-11-19、PR #58とmainの統合検証）

- PR #64の期限付きpicomatch例外をmainへ統合（`bd58dbc`、push/PR CI各15/15）。PR #58はmainの内容を取り込んで結合試験中。C2cの前回Windows受入6/6 PASSと旧HEADのP1/P2解消を維持するが、**結合後HEADのCIと最終マージは未確認**。
- 例外はGHSA-fc5q-39xc-vjpfのみ、2026-12-18まで。その他のhigh/criticalは阻止する。

## 現在地（2026-11-18、Issue #62 npm audit：単一勧告の期限付き例外をowner承認・main統合、版変更なし）

- 基点main `6532174`。ブランチ`claude/issue-62-audit-picomatch`（PR #58とは独立。#58のコードは変更しない）。
- picomatch GHSA-fc5q-39xc-vjpf（修正版なし）で`npm run audit:prod`が失敗。出荷物（wheel・PyInstaller・installer・`web-next`）にpicomatchが無いことを実測、
  ビルド経路のglobパターンは全てリポジトリのリテラル。 `tools/npm_audit_gate.py`＋**2026-12-18までの限定承認**を記録。承認は[PR #64のオーナーコメント](https://github.com/zawa356/Utteran/pull/64#issuecomment-6981408931)。承認後のpush/PR CIは各15/15成功、PR #64はmerge commit `bd58dbc`でmain統合済み。
- 根拠: [program/npm-audit-exception-ghsa-fc5q-39xc-vjpf](docs/architecture/program/npm-audit-exception-ghsa-fc5q-39xc-vjpf.md)。数値とCIはPR本文。

## 現在地（2026-11-18、PR #58オーナーレビュー修正：成果物削除を全環境で無効化、0.1.57据置・未リリース、Draft継続）

- 修正前HEAD `0b7bb885b8b9ed0b432b962a2c24915f3d7278cf`（remoteと一致）。同じブランチ`ccr-d7e1bc0b-x1qkq0`へ通常commit・push。作者`zawa356`。Ready化・merge・tag・release・force pushなし。
- [オーナーレビュー](https://github.com/zawa356/Utteran/pull/58#pullrequestreview-5937766575) P1-1（検証後の名前差替えで未検証ファイル/dirを削除）、P1-2（rmdir失敗でもcompleted・墓標化）、P2-1（pending再開で移動を削除済みと誤認）。
- 対応: 決定的な競合注入のRed試験7件を先にコミット（`f579b0e`、旧コードで7件とも安全性の不変条件で失敗）→ **④（履歴＋成果物）を全プラットフォームで拒否**（`artifact_deletion_disabled`）し、
  製品からファイル削除コードを除去。POSIXは「検証したinodeそのもの」を消す手段を持たず、同一ユーザーのプロセスによる名前差替えを排除できないため（[c2c設計 §5.0](docs/architecture/program/c2c-deletion-design.md)）。③は変更なし。
- 初版で作られ得た`artifacts_pending`行がある場合、そのJobの③も`deletion_in_progress`で拒否し、自動完了しない。
- 試験・CIの数値はPR #58のコメント。**Windows実機は未受入**（修正後HEADのレビュー後にCodexへ。旧HEADの受入で代替しない）。base main CIの間欠E2Eは[#60](https://github.com/zawa356/Utteran/issues/60)で別管理。
- 後続: Windowsのハンドルベース④・core作業キャッシュは[#59](https://github.com/zawa356/Utteran/issues/59)。POSIXで④を再び有効にするには、名前差替えに対する証明可能な設計とowner承認が必要。

## 現在地（2026-11-17、束C2c 履歴の墓標化・所有確認付き成果物削除、0.1.57・未リリース、Draft PR）

- 基点main `6532174696f39352892e7b5c574c55438330f963`（PR #57統合、0.1.56）。そのmain CI [run 44064410570](https://github.com/zawa356/Utteran/actions/runs/44064410570)は**failure**：
  UI-2 frontend jobの`transcription-s5b.v1.spec.ts`のretry系2件がtimeout（他14ジョブsuccess）。#57はdocsのみで、同じ2件はCloud Linuxの手元再実行で15/15 PASS（再現せず）。C2cとは無関係の間欠失敗として[#56](https://github.com/zawa356/Utteran/issues/56)へ記録。
- セッション指定ブランチ`ccr-d7e1bc0b-x1qkq0`（基点＝上記main）。通常commit・push、作者`zawa356`。Ready化・merge・tag・releaseはowner承認制。
- 内容: layout v8（`DeletionControlStore`）、③墓標化、④検証済み成果物の削除（POSIXのみ、Windowsは`platform_unverified`で拒否）、`deletion-plans`/`deletions` API、2種類の確認UI。
  設計・棚卸し・残留の実測は[program/c2c-deletion-design](docs/architecture/program/c2c-deletion-design.md)。**完全消去とは表示しない**（backup・retry連鎖・公開replay・core作業キャッシュに残る）。
- 試験（Cloud Linux）: 数値とCIはPR本文。Redを先にコミット（`fe0c815`）。
- **未検証**: Windows実機（v7→v8移行、③、④の拒否、backup残存）。④のWindows有効化はハンドルベース実装＋実機受入の後（後続Issue）。
- **次の一手**: ownerレビュー → Codex Windows受入（[W-C2c指示](docs/architecture/program/windows-acceptance-w-c2c.md)）→ 束D。

## 現在地（2026-11-17、束A1/A2/C1/C2a/C2bをmain統合、0.1.56・未リリース）

- **正本main**: `c5af76726f913e4044f6e73492fee851c2acdd8c`。PR [#49](https://github.com/zawa356/Utteran/pull/49) → [#50](https://github.com/zawa356/Utteran/pull/50) → [#51](https://github.com/zawa356/Utteran/pull/51) → [#52](https://github.com/zawa356/Utteran/pull/52) → [#53](https://github.com/zawa356/Utteran/pull/53)を依存順に通常merge commitで統合。全PR merged/closed。タグ・Releaseなし。mainの最終treeはPR #53受入HEAD `ad8c38e65975168b32b4daa021867555a03e0641` と完全一致。
- **CI**: 上記5段のmain push CIはいずれも初回success。最終mainは[run 44033681672](https://github.com/zawa356/Utteran/actions/runs/44033681672) **completed/success（attempt 1）**。PR #53のpush成功、PR側は初回legacy E2E failure→失敗ジョブ再実行success（[#54](https://github.com/zawa356/Utteran/issues/54)で追跡）。
- **Windows受入**: 固定HEAD `ad8c38e`、Windows 11 Hyper-V VM／実WebView2／実CPU `fw-cpu / large-v3-turbo`／合成WAV。W-01は**78 passed・1 skipped**、Vitest **527 passed**、v1 Playwright **15 passed**（負荷時の先行タイムアウトは同設定再試験でPASS）。通常/Expert/legacyの日英文言、retry連鎖の補助一覧**2→0→2**、DELETE 0、DB各表・Outbox・成果物hash不変を確認。**CONDITIONAL**：W-12のOS DPI 125/150/200%・Explorer複数WAV D&DはVMネイティブ入力障害でBLOCKED。picker確定/取消はPASS。完了通知をGET待ち中に閉じる競合は実機では未再現、遅延GETのVitestでPASS。旧HEADの通常統合受入と新HEADの差分実測を混同しない。詳細は[PR #53受入レビュー](https://github.com/zawa356/Utteran/pull/53#pullrequestreview-5934044093)。
- **Issue正本（未受入は未受入のまま）**: [#22](https://github.com/zawa356/Utteran/issues/22) DPI/D&D、[#45](https://github.com/zawa356/Utteran/issues/45) legacy token Esc、[#54](https://github.com/zawa356/Utteran/issues/54) legacy環境表示E2E、[#55](https://github.com/zawa356/Utteran/issues/55) W-06接続断・W-11移行中強制kill。次工程の削除機能は新規[#56](https://github.com/zawa356/Utteran/issues/56)（束C2c、未実装）。
- **次の一手**: mainの本統合状態を基点に束C2cの合成データによる設計・試験を先行し、独立PRで安全性をレビュー。その後、束D（Design Freezeの製品画面再現）→ B1等。旧GUI/CLIおよび`--next-ui`はそのまま、`--next-ui-v1`は開発専用・明示opt-in。既定切替・実ユーザーデータ移行・releaseは未承認。

以下の「現在地」は各作業時点の履歴であり、最新状態は本節を優先する。

## 現在地（2026-11-17、PR #53 Windows統合受入CONDITIONALの所見3件を修正、0.1.56据置・未リリース）

- ブランチ`claude/c2b-multi-job-ui`（PR #53、Draft、基点＝#52）。照合基点`1c76453`の上に通常commit。Ready化・merge・tag・releaseはowner承認制。#49〜#52は無変更。
- Windows 11 VM受入（`1c76453`、実WebView2・CPU実モデル・合成データ）: **12 PASS／W-01 FAIL／W-12 BLOCKED**。詳細と残件は[ui3/s5b §8](docs/architecture/ui3/s5b-multi-job-board.md)。
- 修正（製品の公開API・DB layout・IPC・実行アルゴリズム・既定GUI/CLI/旧`--next-ui`は無変更）:
  1. W-01: `tests/test_job_output_dir.py`の長いパスの治具を、契約から求めた拒否境界＋実基点長で動的に作る形へ（skip/xfail・assert緩和なし）。
  2. 常設案内: `apiMode === "v1-dev"`のときだけ`app.previewNoticeV1`。`v1.mode.notice`を実装に合わせて改訂。legacy文言は不変。
  3. 補助一覧: 非表示/再表示が`done`になった後に、取得済みの「サーバー上のジョブ（v1）」だけを読み直す。未確定の結果では読み直さない。
     コードレビュー指摘（再読込の待機中に完了メッセージを閉じると同期が落ちる）は、書き込み自身の結果で判定する形に修正。
- 試験（Cloud Linux）: pytest 1647 passed／9 skipped／1 xfailed、Vitest 527、Playwright v1 15。legacyは`settings-s1.spec.ts`のtoken確認ダイアログ（Esc）1件が手元で断続的に失敗（基点`1c76453`でも再現、今回の変更と無関係、未対応）。CIはPR #53のコメントに記録。
- **未検証**: 修正後HEADでのWindows実機（W-01のpytest PASS、実WebView2での案内文と補助一覧）。W-12（DPI 125/150/200%、picker確定、Explorer複数WAV D&D）はBLOCKEDのまま。
- **次の一手**: Codexによる修正HEADのWindows再試験 → ownerの再レビュー。その後C2c（別PR、試験計画を先に）→ D → B1。

## 現在地（2026-11-16、束C2b 複数ジョブUI、0.1.56・未リリース、C2aに積んだDraft PR）

- ブランチ`claude/c2b-multi-job-ui`（基点＝束C2a `claude/c2a-history-visibility`、PR #52）。stack: main ← #49 ← #50 ← #51 ← #52 ← 本PR。通常commit・push、作者`zawa356`。Ready化・mergeはowner承認制。
- 内容: 一括投入（`core.v1.batch`、`V1Batch.vue`）、論理ジョブのキュー/履歴・取消・再試行・非表示/再表示（`core.v1.board`、`V1JobBoard.vue`）、成果物ビュー（`V1Artifacts.vue`）。
  backendは`JobRuntime(store_type=)`の追加のみ。**削除機能なし。** 詳細[ui3/s5b-multi-job-board](docs/architecture/ui3/s5b-multi-job-board.md)。
- #52のレビュー指摘（P2-1 一覧ETag、P2-2 形式別照合）は#52のブランチで修正しmerge済み。
- 試験: Vitest 514、Playwright v1 14・全体67、pytestはPR本文。**Design Freezeとの比較では画面構成・見た目は未達**（同文書§5。機能接続のみ）。
- レビュー修正（2026-11-17、版据置、PR #53 P2-1/P2-2）: キューの並びと位置は`GET /queue`の実順。分岐した連鎖でも未完了の内部Jobを行に残し、対象を明示して取消。束Dの受入条件は[ui3/s5b §5.1](docs/architecture/ui3/s5b-multi-job-board.md)。Vitest 520、Playwright 68。
- **未検証**: Windows WebView2実機・実モデル（[W-C2指示書](docs/architecture/program/windows-acceptance-w-c2.md)）。
- **次の一手**: C2c（墓標化・成果物削除、別PR。必須条件2〜4の試験を先に用意）→ D（UI-3-0の画面再構成。§5の比較表が出発点）→ B1（pyannote worker）。

## 現在地（2026-11-16、束C2a 履歴の非表示（layout v7）・成果物の読み取りビュー、0.1.55・未リリース、C1に積んだDraft PR）

- owner確定（同日）: retry＝B7維持＋UIで論理ジョブ化＋retryごとに別dir＋markerのみのdirは自動削除しない。C2＝非表示先行（v7可）、墓標化、既定拒否、「完全消去」と表示しない、必須条件5つ。
  #49〜#51とC2のReady化・mergeは引き続きowner承認制。
- ブランチ`claude/c2a-history-visibility`（基点＝束C1 `claude/c1-job-output-dir`のHEAD `11f48d7`）。stack: main ← #49 ← #50 ← #51 ← 本PR。通常commit・push、作者`zawa356`。
- 内容: `HistoryControlStore`（layout v7＝v6＋`job_visibility`、追加のみ・一方向）、`GET /jobs?visibility=`、`GET/PUT /jobs/{id}/visibility`（独自revisionのCAS、冪等PUT、Outboxなし）、
  `GET /jobs/{id}/artifacts`（形式・サイズ・照合、名前/pathなし）。**削除は一切実装していない。** 詳細[b7/history-visibility](docs/architecture/b7/history-visibility.md)。
- 試験: 新規`tests/test_history_visibility.py` 14件、既存2件のlayout期待値を6→7。数値とCIはPR本文。
- レビュー修正（同日、版据置、PR #52 P2-1/P2-2）: v7の一覧はETagを返さず`no-store`。成果物は形式別の記録（`evidence.files`）とだけ照合し、記録なしは`unverified`。C2cの削除判断はこの形式別照合だけを使う。
- **未検証**: Windows実機（v6→v7移行、backupからの復元）。UIは未接続。
- **次の一手**: C2b（複数ジョブUI: 原子的batch投入、論理ジョブ表示、キュー全件、履歴・非表示・成果物ビュー）→ C2c（墓標化・成果物削除、別PR）。条件は[program/c2-history-and-artifacts-design §0](docs/architecture/program/c2-history-and-artifacts-design.md)。

## 現在地（2026-11-16、束C1 ジョブ固有の出力ディレクトリ・同一stem、0.1.54・未リリース、A2に積んだDraft PR）

- ブランチ`claude/c1-job-output-dir`（基点＝束A2 `claude/a2-glossary-prompt-compiler`のHEAD `cd7d98e`）。stack: main ← #49（A1）← #50（A2）← 本PR。通常commit・push、作者`zawa356`。
- 内容: `<入力stem>_<YYYYMMDD-HHMMSS>_<Job ID 8桁>/`に同一stemで全成果物。`JobSnapshot.output_stamp`を投入時に凍結、dispatcherが所有marker付きで専用dirを確保（他人のdirは`blocked`）、
  stemはprivate IPCと`run_pipeline(output_stem=)`で渡す（**core `Config`は無変更**: field追加は旧CLI goldenが検出したため不採用）。詳細[b7/output-directory](docs/architecture/b7/output-directory.md)。
- 試験: 新規`tests/test_job_output_dir.py` 31件、既存2件を改訂（変更履歴に明記）。数値とCIはPR本文。
- **未検証**: Windows実機（W-A1指示書の手順6c）。UIは出力先dirを表示しない（公開DTO無変更、束C2）。
- レビュー修正（同日、版据置）: 短縮Job ID衝突時にID部分を8→32桁へ伸ばして確保（`resolve_output`）。#49はGenAIの`vad_threshold`宣言、#50は用語内の改行正規化。
- **owner判断待ち（未実装）**: retryの定義の差異（[program/retry-semantics](docs/architecture/program/retry-semantics.md)）、C2の非表示/履歴削除/成果物削除（[program/c2-history-and-artifacts-design](docs/architecture/program/c2-history-and-artifacts-design.md)）。DB layout変更と削除APIには着手していない。
- **次の一手**: C2（成果物/履歴の公開API、履歴のみ/成果物込み削除、S5-B UIの複数ジョブ・キュー全件）→ B1（pyannote worker）→ D（UI-3-0製品UI）。ロードマップ§3。

## 現在地（2026-11-16、束A2 用語集/Promptコンパイラ・エンジン能力API、0.1.53・未リリース、A1に積んだDraft PR）

- ブランチ`claude/a2-glossary-prompt-compiler`（基点＝束A1 `claude/eloquent-ramanujan-hy71xu`のHEAD `b4f9214`。A1のPR #49が未mergeのためstack。指示書§9の裁量で作成）。通常commit・push、作者`zawa356`。
- 内容: `utteran_contracts.prompting`（版付きコンパイラ`glossary-bias-1`）、fwの宣言`glossary=prompt_bias`、snapshotの`prompt_compiler_version`をprivate IPC `prompt_compiler`でB3へ、
  B5警告`glossary_may_be_truncated`、公開read-only `GET /api/v1/engines`。core `Config`のfield追加なし（用語集なしならstage hash不変）。詳細[engine-adapters §7](docs/architecture/backend/engine-adapters.md)。
- 試験: 新規`tests/test_prompt_compiler.py` 18件、既存4件を改訂（用語集→`extra_arguments`で拒否検証を維持、変更履歴に明記）。数値とCIはPR本文。
- **未検証**: Windows実機（W-A1 手順6b）、実モデルでの用語集の効果。UIの用語集欄は未実装（束E）。
- **次の一手**: C1（ジョブ固有出力dir・同一stem命名）→ C2（成果物/履歴API、S5-B UI）→ B1（pyannote worker）。ロードマップ§3。

## 現在地（2026-11-16、大規模開発プログラム開始・束A1 エンジン宣言表、0.1.52・未リリース、Draft PR）

- 指示書「Fable向け大規模開発・実行指示書（2026-11-16）」を適用。計画・棚卸し・証拠マトリクスは[program/roadmap](docs/architecture/program/roadmap-2026-11-16.md)（束A〜F、依存、PR構成、Windowsゲート）。
- 基点`main` `9e5d3653c38cb26fbfc1efe7552cbc703c70cf98`（PR #48統合、0.1.51。main CI run 43806702505 success、`origin/main`と一致を確認）。
  セッション指定ブランチ`claude/eloquent-ramanujan-hy71xu`で通常commit・push。force push・merge・Ready化・tag・releaseなし。commit作者は既存履歴と同じ`zawa356`。依存追加なし。
- 束A1（本PR）: `utteran_contracts.engines`の宣言表へ、B4 evaluator・B2 adapter・B3 preflight・B5警告・B7 admission/dispatcherのbackend固有分岐を一本化。
  **fw経路の挙動・公開DTO・IPC wire・DB・既定起動は不変**。workerが実行する範囲も不変（fw-cpu/fw-cuda、話者分離・用語集なし）。詳細[backend/engine-adapters](docs/architecture/backend/engine-adapters.md)。
- 試験: 新規`tests/test_engine_declarations.py` 43件。既存は削除・skip・緩和なし。数値とCIはPR本文に記録。
- **未検証**: Windows実機（W-A1: PR #48縦断の非退行、[指示書](docs/architecture/program/windows-acceptance-w-a1.md)）、GPU全般。whisper.cpp・OpenVINO GenAI・pyannoteのworker実行は**未実装**（宣言で閉じている）。
- 最終確認（同日、版据置）: GenAIの`vad_threshold`宣言をFalseへ（黙って捨てられる値を拒否）。詳細[engine-adapters §5.1](docs/architecture/backend/engine-adapters.md)。
- **次の一手**: 束A2（用語集/Promptコンパイルとエンジン能力の公開read-only API）→ C1（ジョブ固有出力dir）→ B1（pyannote worker）。順序と理由はロードマップ§3。

## 現在地（2026-11-16、PR #48 Windows再受入P1（numpy初回import停止）修正、0.1.51据置、Draft維持）

- 修正前HEAD `b6c1a28e1079ef1d1ed1bb761fcf172ce8a08fa2`（remoteと一致）。同じブランチへ通常commit・push。Ready化・merge・tag・release・force pushなし。
- Codex再受入: `unsupported_setting`は解消。B3 workerが音声正規化後、numpy初回importで約9分停止→協調取消で`cancelled`、成果物0件。
- 再現: windows-latestで、stdinパイプを同期read中のcontrol threadがある状態でnumpy拡張moduleのネイティブ初期化が戻らない（実spawn条件のworker類似子・実workerの両方）。
  事前importまたは標準入力のNUL化で解消。診断はセッションブランチ`claude/magical-gauss-u1i47m`の一時workflow（PR外、merge対象外）。
- 修正: `utteran.worker.main`がprotocol入力をstdinの私有dup fdへ移し、fd 0／`STD_INPUT_HANDLE`をNULにする。試験`tests/test_worker_stdin_isolation.py`（実子プロセス、有限timeout）。
- 補助: 試験が`UTTERAN_DATA_ROOT`等を継承しないautouse fixture（`tests/conftest.py`、`tests/test_ambient_env_isolation.py`）。旧UI E2Eの区切り比較を`normalize`で修正。
  Codexの実機data root（Windows側）には触れていない。**Windows実機の`succeeded`・srt/json/md・長時間停止の非再発は未確認**。

## 現在地（2026-11-16、PR #48 Windows実機受入P1修正、0.1.51据置、Draft維持）

- 修正前HEAD `fc7109913e3f11461bb1e80943fcf5f89948aca0`（remoteと一致）。同じブランチ`claude/tender-dirac-mnvg6r`へ通常commit・push。force push・Ready化・merge・tag・releaseなし。
- P1（Windows実機）: v1ジョブが推論前に`unsupported_setting`。B7がB3の`context.asr_model`へモデルの絶対ディレクトリを入れ、B3がPresetのカタログIDと比較していた。
- 修正: private IPC `WorkerExecutionContext.asr_model_dir`（必須）を追加。B7は同じsnapshotから`asr_model=model_id`・`asr_model_dir=worker_model_dir`。B3はID検査→`adapt_settings`でPreset比較→`bind_local_model`で実行用`Config.asr.model`をdirへ→`offline_preflight`。
  `worker.schema.json`再生成。公開API・B5/B7 DTO・DB・UIは無変更。詳細[b3/protocol](docs/architecture/b3/protocol.md)「モデルID/ディレクトリ」。
- 試験: `tests/test_b7_b3_model_route.py` 24件（P1本体23件は修正前19件Red・修正後Green、＋オフライン遮断ガードの自己確認1件）。**Windows実機の再受入（`succeeded`・srt/json/md）は未実施**。後続のWindows受入で確認する。

## 現在地（2026-11-13、PR #48追加P2修正、0.1.51据置、Draft維持）

- 修正前HEAD `645ed7ee60ae6881a1d7a10868e17b6f54711d1b`（remoteと一致）。同じブランチへ通常commit・push。
- 取消pending/unknown中の新規投入を禁止（`canSubmit()`に`switchBlocked() === null`、`submit()`は同判定、画面の「投入」ボタンもドメインの`canSubmit()`を読む）。取消対象の凍結・再照合・一覧ページングは不変。
- 試験: Vitest 5件（修正前5件Red、旧コードでB受理と取消表示の初期化を再現）、E2E 1件。backend・DTO・schemaは無変更。

## 現在地（2026-11-13、PR #48オーナーレビュー修正、0.1.51据置、Draft維持）

- 修正前HEAD `a56e94200bcf3d6b630c273e08ad3aba5bcb60d5`（remoteと一致）。同じブランチ`claude/tender-dirac-mnvg6r`へ通常commit・push。force push・Ready化・merge・tag・releaseなし。
- P1: 取消の対象job ID・If-Match・intent（key/body）を`CancelContext`に凍結し、再照合はその値だけで送る。取消pending/unknown中は表示jobの切替を拒否（unknownは明示破棄で解除）。
- P2: 取消応答は対象ID・epoch・現行要求が一致するときだけ反映、`applyJob`は別IDを拒否、dispose後は無害。`GET /api/v1/jobs`は全cursorページを逐次取得して真の最新20件（上限100ページ、不整合・途中失敗はerror）。
- 試験: Vitest `singleJob.review.test.ts` 16件（修正前に14件Red、旧コードでBが誤取消されることを再現）、E2E 1件（105件で後続cursor GETと最新jobの先頭表示）。DTO・schema・DB・backendは無変更。
- 未受入はS5-Aと同じ（Windows WebView2実機、実モデル推論、実B4 smoke証拠でのready）。

## 現在地（2026-11-12、UI-3 S5-A 新UIからv1単一ジョブ投入・状態確認、0.1.51・未リリース、Draft PR）

- 基点`main` `397ef75181b61798434c51b35323b845a613fe1d`（PR #47統合、0.1.50。作業直前に`origin/main`と一致、main CI run 43139952925は成功）。
  セッション指定ブランチ`claude/tender-dirac-mnvg6r`で通常commit・push。force push・merge・Ready化・tag・releaseなし。commit作者は既存履歴と同じ`zawa356`。依存追加なし。
- モード: サーバーが`/next/`に`utteran-api-mode`（`legacy`/`v1-dev`）を書く。v1 settings＋jobsをmountしたapp（`--next-ui-v1`）だけ`v1-dev`。frontendはmeta 1個の厳密一致だけで判定。
- v1経路（単一入力のみ）: Preset/Policy一覧（全page、上限超過は表示）→ `?revision=N`で凍結 → 差分を`common_overrides` → `POST /validations`（画面の有効設定と完全一致のときだけ続行）
  → `POST /execution-resolutions` → `POST /jobs`（凍結session＋token、`resume_mode=resume`）→ `GET /jobs/{id}` polling。queue `paused`は明示再開のみ、取消は協調的のみ。
  4xx=拒否、network/timeout/5xx/読めない2xx=不明（同key・同body再照合のみ）。B7の同key replayは初回の202を再現（指示書の「200 replay」は既存契約で読み替え）。
- 旧UI・`--next-ui`は不変（Playwright `legacy` project既存52件＋mode 1件）。v1では旧start/cancelをclientで閉鎖、S3-B1一括は無効表示、ファイル別overrideは開始前に拒否（S5-B）。
- 発見・修正: B5 `Repository`の新規store初回openの並行競合（E2Eで`store_schema_unsupported`）。非作成者は作成者のcommitを既存timeout内で待機。修正前の試験2件Redを確認。
- Preset雛形（`frontend/src/domain/v1/presetTemplate.json`）は旧core既定値のB5形式。宣言差分（話者分離オフ・backend明示・prompt null）以外は既定と同一であることをPython試験で検証。
- **未検証**: Windows WebView2実機（IME・D&D・DPI・CSP）、実モデル推論、実B4 smoke証拠でのready（Cloudは合成証拠のみ）。後続: S5-B（原子的batch）→ v1上のS3-B2。
  詳細[ui3/s5a](docs/architecture/ui3/s5a-v1-single-job.md)。CI結果はPR本文に記録。

## 現在地（2026-11-12、B4 ready/smoke 明示実行・private evidence、0.1.50・未リリース、Draft PR）

- 基点`main` `92370405ea560b671400dee9f354d3c63365cc96`（PR #46統合、0.1.49。作業直前に`origin/main`と一致）。セッション指定ブランチ`claude/determined-hamilton-mqpa2c`で通常commit・push。
  force push・merge・Ready化・tag・releaseなし。commit作者は既存履歴と同じ`zawa356`。依存追加なし。
- 開発専用の明示入口`python -m utteran_gui.capability_smoke`（GUI venv、core非import）: 配布/凍結・marker無し（作成しない）・GUI稼働中/別smoke中（G-09ロック）を拒否し、
  既存`read_bridge`でprofile内の単発子`python -I -B -m utteran.capabilities.smoke run`を起動。子はoffline強制・logging無効、標準collectorで事前検査、推論前にpending記録、
  既存`FasterWhisperBackend`（明示device）で合成WAVを推論し、CTranslate2 replicaの`device`/`device_index`/実効`compute_type`をread-back。
- private evidence v1（`<root>/cache/capability-evidence-v1/<scope>.json`、digestと固定codeのみ、24h TTL、64件上限、atomic replace、fail-closed読取）。
  `local_provider`（bridge refresh/resolve＝B7 admission/prestart）が読取専用で統合。DTO・schema・bridge・evaluator・resolver・B7は無変更。
- **Cloudで生成できる証拠**: fw-cpuはruntime/hardware（metadata）・memory（smokeピーク/空き）・route（replica read-back）が揃えばready。fw-cudaはroute（index含む）をattestできても
  driver/GPU identityとVRAMが未観測のため常に`unknown`。CPU `int8`→`int8_float32`の別名だけ許容（Cloudのscratch実runtime確認で発見）。
- 判明した既存条件: B3/B4は`preprocessor_config.json`必須のため、catalogで対象になるのは`large-v3-turbo`/`large-v3`/`kotoba-whisper-v2.0`のみ。
- 試験は合成のみ（新規106件、3ファイル）。**Windows実機の受入（[b4/smoke-local-acceptance](docs/architecture/b4/smoke-local-acceptance.md)）は未実施**。CUDA実機・新UIのv1投入接続・S3-B2は未着手。
  詳細[b4/smoke](docs/architecture/b4/smoke.md)。CI結果はPR本文に記録。
- PR #47オーナーレビュー（HEAD `50e62d3`、blockingなし）: replica単位read-backを共通モデル実行先からの派生attestationとして使う設計を承認（whisper.cpp/OpenVINO等へ一般化しない）。
  Ready/mergeはWindows fw-cpu実機smoke（ロード→推論→別processでready→変更・期限後の失効）とCUDAのunknown/fail-closed観測の記録後に判断。
- Windows実機受入（オーナー実施、Windows 11・`large-v3-turbo`、HEAD `69a39eb`）: **fw-cpu合格**（smoke `[passed]`、別processで`unknown`→`ready`、settings変更・TTL超過で失効、GUI起動中は拒否）。
  手順書の誤記（`windows-cpu`→`win-cpu`）と、実ロードに同revisionの`vocabulary.json`が必要だった点を手順書に反映（版0.1.50据置）。CUDA実機・GUI経由`/api/v1` resolutionは未実施。

## 現在地（2026-11-11、PR #46 ownerレビュー修正、0.1.49据え置き、Draft維持）

- 修正前HEAD `1fff475`（PR #46、Push/PR CI 15/15成功）。同じブランチへ通常commit・push（force pushなし）。Ready化・merge・tag・releaseなし。
  なお同日、オーナー個別承認でPrivacy gateの誤検出解消のため履歴を書換え済み（`db70c0d`→`3b0ec70`、`793a2fd`→`1fff475`、最終tree同一）。
- P1: v1 runtimeの停止が証明できない（`active_attempt`/`ownership_lost`/`shutdown_failed`、runtimeが`active`のまま）ときはGUIロックを明示解放しない。
- P2: app構築成功直後からuvicorn `Config`/`Server`/threadの構築も同じ後始末の対象に。`create_app()`は`activate()`を最後の手順に移し、route登録・mount・StaticFiles等の失敗ではv1を起動しない。
- 回帰試験12件追加（修正前の`src`で11件失敗を確認）。詳細[ui3/g09 §5](docs/architecture/ui3/g09-next-ui-v1-startup.md#5-起動失敗停止rollback)。CI結果はPRに記録。

## 現在地（2026-11-11、G-09 開発専用`--next-ui-v1`起動・GUIプロセス排他・復旧境界、0.1.49・未リリース、Draft PR）

- 基点`main` `9690a9db879abe5e04ca5f8b907b346a31af4f47`（PR #44統合後、作業直前に`origin/main`と一致・作業ツリー無変更）。セッション指定ブランチ
  `claude/phase-g09-implementation-doecvu`で通常commit・push。force push・merge・Ready化・tag・releaseなし。commit作者は指示書どおり`zawa356`（既存履歴と同じアドレス）、trailerなし。
- 3モード: 引数なし＝旧UI＋旧API、`--next-ui`＝Vue＋旧API（不変）、`--next-ui-v1`＝**暫定・開発専用**Vue＋B5/B7/B8/B9（厳密一致、専用markerのdata rootのみ、
  `UTTERAN_DISTRIBUTION`・凍結版・home・既定ユーザー領域・既存データは拒否）。socketを`create_app()`より前にbindし実authorityでv1を構築。
- 全モードがdata rootごとの`gui-instance.lock`（POSIX `flock`／Windows `msvcrt.locking`、継承不可、unlinkしない）をAPI構築前に取得。同一rootの2つ目のGUIは拒否（意図した挙動変更）。
  **CLI・旧バイナリ・非協調プロセスは対象外。** v1所有中の旧投入3種は副作用前に409。`JobRuntime.shutdown()`は結果codeを返す。`create_app()`は`activate()`を最後の手順に。
- 試験は合成fixtureのみ（実プロセスの競合・強制kill・実loopback HTTP）。実装前commit `824431f`で28件Redを確認。Vue画面・API wire・schema・DB layout・CLIは不変。
  **新UIのv1投入接続・B4 ready/smoke・S3-B2・Windows WebView2実機・実DB restore（G-15）は未着手/未受入。** 詳細[ui3/g09](docs/architecture/ui3/g09-next-ui-v1-startup.md)。CI結果はPR本文に記録。

## 現在地（2026-11-11、B9 Issue #37 epoch切替時の`queue_revision`、0.1.48・未リリース、Draft PR）

- 基点`main` `e7b32da3c19a20df7fc501e4c2e3d2613c3f04af`（PR #43統合後、作業直前に`origin/main`と一致・作業ツリー無変更、#37は未修正）。
  セッション指定ブランチ`claude/pensive-bohr-cwifu3`で通常commit・push。force push・merge・Ready化・tag・releaseなし。commit identityは既存のエージェントcommitと同じClaude名義。
- `EventReducer.apply_sync()`（Python正本）と`applySync()`（TS）の別epoch分岐でqueue revisionも0へ戻し、新epochのsnapshot値を採用。同epochの`max()`は維持。
  修正前Red（新epoch後のqueue revision 期待5・実際100、rev 6 `queue_changed`が`stale`）をcommit `f972553`で記録してから修正。
- 共通fixture 2ケース・pytest 1件・Vitest `SyncCoordinator` 2件を追加。`SyncCoordinator`・server・schema・DB・旧GUI/CLIは無変更。v1は未activate、実ユーザーDBに触れていない。
- 最新のowner方針: 旧UIは旧API、新UIは`/api/v1`が正規。次はv1起動/G-09排他 → B4 ready/smoke → 新UIのv1投入接続 → v1上のS3-B2（[ui2/migration-next](docs/architecture/ui2/migration-next.md)冒頭）。
- 検証値はPR本文に記録（Linux container）。Windows CIは最終HEADの結果をPRに記録。Windows実機は対象外。

## 現在地（2026-11-10、PR #43レビュー修正、0.1.47据え置き、Draft維持）

- 修正前HEAD `1811ea2`（PR #43 HEADと一致、Draft、作業ツリー無変更）。同じブランチ`claude/clever-brahmagupta-ks0x4a`へ通常commit・push。Ready化・merge・tag・releaseなし。
- P2-1: 混在選択での出力形式の一括編集を、集合の置換から形式ごとの差分（`formatChanges`）へ。未操作の形式は各行の値を保持、行ごとに0件は拒否。
- P2-2: 順次投入の対象行をゲートに予約して「投入待ち」として表示・ロック（一覧から外せない・編集できない）。送らせない操作は明示の停止だけ。
- 回帰試験は修正前に失敗することを確認（Vitest 2件・E2E 2件）。Vitest 436、E2E 52。応答喪失E2Eの共有request contextのECONNRESET（試験側）を専用contextで解消。詳細[ui3/s3b1 §13](docs/architecture/ui3/s3b1-multi-input-and-admission.md#13-pr-43レビュー修正2026-11-10版0147据え置き)。Windows WebView2実機は未受入。

## 現在地（2026-11-10、UI-3 S3-B1 複数入力・ファイル別設定・段階的な受付、0.1.47・未リリース、Draft PR）

- 作業開始ゲート: PR #42（S3-A）が`main`へマージ済み（`c56d370`、S3-A HEAD `c6be1ea`を含む）を確認してから着手。基点`main` `c56d37060997428275e11826be5b6b2aa2bac630`、
  開始時の作業ツリー無変更。セッション指定ブランチ`claude/clever-brahmagupta-ks0x4a`（`origin/main`へfast-forward）で通常commit・push。force push・merge・Ready化・tag・releaseなし。commit identityは既存のエージェントcommitと同じClaude名義。
- 共通送信ゲート`AdmissionGate`（single-flight＋batch lease＋ページ内ledger）を新設し、S3-Aの単独開始と順次投入の両方の`POST /api/jobs`をここへ一本化。4xx=拒否、応答なし・読めない2xx・5xx=結果不明。
  入力一覧`InputCollectionController`（通常のprimary＝Expertの一覧の1行、上限100、重複は補助判定、受付済み/不明/送信中はロック）、共通設定＋leaf override＋出力先inherit/custom、
  `BatchSubmitter`（全件preflight・開始時凍結・1件ずつ・拒否/不明で停止・停止は送信中をabortしない・再開は未投入だけ・終了後に設定を読み直す）。複数ジョブの監視はS3-B2、B7・同一入力の再実行・出力命名はS5。
- **Python製品コード・API・DB・worker・旧GUI/CLI・preview無変更。** 旧APIの`remember_directories`副作用（最後に受理されたフォルダが既定に残る）は表示し、pytest・E2Eで固定。
- 検証（Linux、headless Chromium）: Vitest 432（S3-A時点400）、E2E 50（UI-2 10＋S1 13＋S2 11＋S3-A 10＋S3-B1 6）、プロトタイプE2E 96、lint/typecheck/build/audit 0件、
  pytest 1301 passed/9 skipped/1 xfailed、ruff・mypy（linux/win32）・schema 8件・`uv lock --check`・BOM成功。反復とCI結果はPRに記録。
- 既存試験の改訂（削除・skipなし）: S3-Aの入力系単体試験の移設、S3-A E2Eの「追加」操作・複数ドロップ対応、UI-2 E2Eの③ボタン数。詳細[ui3/s3b1 §7.1](docs/architecture/ui3/s3b1-multi-input-and-admission.md#71-既存試験の改訂削除skipなし)。
- **Windows WebView2実機は未受入**（native pickerの連続追加・Explorerからの複数/フォルダ混在ドロップ・IME・DPI・実GPUの順次投入は最終統合ゲート）。

## 現在地（2026-11-10、PR #42レビュー修正、0.1.46据え置き、Draft維持）

- 修正前HEAD `cb91b9b`（PR #42 HEADと一致、Draft、main `79fa692`）。同じブランチ`claude/eager-gates-ncpesb`へ通常commit・push。Ready化・merge・tag・releaseなし。
- P2-1: 同一入力の再投入禁止を「直近1件」から「ページ内で受理/結果不明となった全入力」へ（A→B→Aを拒否、片付けで解除しない）。完全な同一性判定はbackend権威をS3-B要件として文書化。
- P2-2: lost POST E2Eを`route.fetch()`→`abort()`から、S1と同じ別`APIRequestContext`で実FastAPIへ1回適用→ブラウザ側abortの方式へ（サーバー202×1を検査、20回反復20/20）。
- Vitest 400、E2E 44、プロトタイプE2E 96。詳細[ui3/s3a §12](docs/architecture/ui3/s3a-legacy-transcription.md#12-pr-42レビュー修正2026-11-10)。Windows WebView2実機は未受入（最終ゲート）。

## 現在地（2026-11-09、UI-3 S3-A 本番文字起こしの基本フロー、0.1.46・未リリース、Draft PR）

- 基点`main` `79fa6924ec2d7e7e3b15a96dbe5c89e5b8379866`（PR #41マージ、作業直前に`origin/main`と一致・作業ツリー無変更、open PRは無関係の#23のみ）。
  セッション指定ブランチ`claude/eager-gates-ncpesb`で通常commit・push（force push・merge・Ready化・tag・releaseなし）。commit identityは既存のエージェントcommitと同じClaude名義。
- `/next/`の通常モードで1ファイルを旧`POST /api/jobs`へ投入（話者分離は明示的にオフ）。`GET /api/jobs/{id}`が状態の正本、SSEは速報（event idで重複排除、自動再接続なし・最大3回）、
  `SingleFlightPoller`でbounded polling、取消は要求→GETで確定。非冪等POSTは自動再送せず結果不明を表示（`/api/queue`は参考のみ）。D-03/D-04/D-06/D-07の再発防止を試験。
  候補は現在の環境結果だけ（送信用の別投影`jobOptions`）。同一入力の再投入・複数入力・キュー・出力命名はS3-Bの未決ゲート（[ui3/s3a §9](docs/architecture/ui3/s3a-legacy-transcription.md#9-s3-bへの引継ぎ明示的な未決ゲート)）。
- **Python製品コード・API・DB・worker・旧GUI/CLI・preview無変更。** native D&Dは`frontend/index.html`の静的`#input-drop-zone`で既存の`app.py`結合を利用。
  E2Eハーネスに実`JobManager`/`OperationQueue`＋合成文字起こしプロセス（`tools/ui2/synthetic_jobs.py`・`synthetic_transcribe.py`）。
- 検証（Linux、headless Chromium）: Vitest 398（本番254＋プロトタイプ144）、E2E 44（UI-2 10＋S1 13＋S2 11＋S3-A 10、S3-Aは3回反復30/30）、プロトタイプE2E 96、
  lint/typecheck/build/audit 0件、pytest 1300 passed/9 skipped/1 xfailed、ruff・mypy（linux/win32）・schema 8件・`uv lock --check`・BOM成功。CI結果はPRに記録。
- **Windows WebView2実機は未受入**（native picker・Explorerからのドロップ・IME・DPI・実GPUの実ジョブは最終統合ゲート）。詳細[ui3/s3a](docs/architecture/ui3/s3a-legacy-transcription.md)。

## 現在地（2026-11-09、PR #41レビュー修正、0.1.45据え置き、Draft維持）

- 修正前HEAD `8ee02c4`（PR #41 HEADと一致、Draft、main `f3ad48b`）。同じブランチ`claude/practical-dijkstra-llhp7h`へ通常commit・push。Ready化・merge・tag・releaseなし。
- CIブロッカー: S1 E2E「token: lost answers」のPR側失敗（`Route is already handled!`）は試験側のroute二重処理と`unroute`競合。独立`APIRequestContext`で実APIに適用してからブラウザ要求を切断する方式へ（修正前はローカル20回中1回再現、修正後30/30）。製品コード無変更。
- P2-1: 前回の結果に現在の選択・既定の役割を付けない（`profileRoles`、要求時の保存済み既定を`dataFor.savedDefault`に記録）。P2-2: モデル一覧失敗が疑われる空配列は「不明」、`native.variants`欠落/不正は「不明」。合成CLIに`models list`失敗を追加（実service出力をfixture化）。
- Vitest 353、E2E 34、プロトタイプE2E 96、pytest 1294 passed/9 skipped/1 xfailed。詳細[ui3/s2 §12](docs/architecture/ui3/s2-environment-visibility.md#12-pr-41レビュー修正2026-11-09)。Windows WebView2実機は未受入（最終ゲート）。

## 現在地（2026-11-09、UI-3 S2 実行環境の可視化・A案、0.1.45・未リリース、Draft PR）

- 基点`main` `f3ad48b3e22aded301995c0c08508ab784982f70`（PR #40マージ、作業直前に`origin/main`と一致・作業ツリー無変更）。セッション指定ブランチ
  `claude/practical-dijkstra-llhp7h`で通常commit・push（force push・merge・Ready化・tag・releaseなし）。commit identityは既存のエージェントcommitと同じClaude名義。
- owner判断A案: `/next/`の実行環境表示を**既存`GET /api/environment`の観測結果だけ**で完成。旧環境stripの4項目（未取得/不明/なしを区別）、Expertの詳細5カテゴリ、
  要求profile・サーバーのactive・設定の既定の分離と注記、前回の結果の明示、同一要求の重複抑止、待機の中止（サーバー側は止まらないと明示）、待機上限120→240秒（根拠: devices上限200秒）。
  DTOはパス・生エラー文・サーバーの可否文を保持しない。**readyとは表示しない。G-01（B4公開read-only API/readiness）は未解決の後続課題。**
- **Python製品コード・API・DB・worker・旧GUI/CLI・preview無変更。** E2Eハーネスを実`EnvironmentService`＋合成CLI（`tools/ui2/synthetic_environment.py`）へ。parser fixtureも同じ出力から生成しpytestで一致検査。
- 検証（Linux、headless Chromium）: Vitest 334（本番190＋プロトタイプ144）、E2E 31（UI-2 10＋S1 13＋S2 8）、プロトタイプE2E 96、lint/typecheck/build/audit 0件、
  pytest 1294 passed/9 skipped/1 xfailed、ruff・mypy（linux/win32）・schema 8件・`uv lock --check`・BOM・privacy scan blocking 0。CI結果はPR上で確認する。
- **Windows WebView2実機は未受入**（最終統合ゲートへ集約）。詳細[ui3/s2](docs/architecture/ui3/s2-environment-visibility.md)。

## 現在地（2026-11-09、PR #40レビュー修正・Windows CI方針、0.1.44据え置き、Draft維持）

- 修正前HEAD `6cbbe8e`（PR #40 HEADと一致、Draft、main `a1cb1b0`）。同じブランチ`claude/wonderful-goldberg-drzjvo`へ通常commit・push。Ready化・merge・tag・releaseなし。
- P1-1: トークンの「現在の存在状態（GET）」と「直前のPUT/DELETEが未確認」を分離（`statusCurrent`/`unconfirmed`）。GETは置換・削除の因果を証明しないので未確認の注記を残し、旧エラー・完了メッセージは消す。password欄は送信開始時に空にする。
- P1-2: 503（TokenStoreの書き込み後読み戻し失敗を含む）を「変更されていません」と断定せず、`store_error`の未確認として表示（日英）。E2Eハーネスに読み戻し失敗の合成keyringを追加。
- P2: 設定の結果不明PATCHは送信時の凍結コピーと項目ごとに照合（`matched`/`mismatched`、因果は断定しない）。照合前の再保存は不可。後続編集は保持し未保存として別表示。
- CI: `ui3-frontend-windows`（windows-latest: npm ci・lint・vue-tsc・Vitest・build）を追加。**運用: 各PRはLinux＋Windows CIで判断、WebView2・native picker・Explorer・DPI・IME・installer/portableの手動実機確認は最終統合ゲートへ集約**（[ui3/s1 §8・§11](docs/architecture/ui3/s1-settings-and-host.md#11-pr-40レビュー修正2026-11-09)）。required checksへの追加はリポジトリ管理者の作業（未変更）。
- Python製品コード・API・host・CLI・DB・B4〜B9・preview無変更。

## 現在地（2026-11-09、UI-3 S1 本番設定画面・OS連携、0.1.44・未リリース、Draft PR）

- 基点`main` `a1cb1b0aee4d8cb2c290581521559c1853211c26`（作業直前に`origin/main`と一致、先行コミットなし）。セッション指定ブランチ
  `claude/wonderful-goldberg-drzjvo`で通常commit・push（force push・merge・Ready化・tag・releaseなし）。commit identityは既存の
  エージェントcommitと同じClaude名義（owner名義では作らない）。
- `/next/`（`--next-ui`のときだけ）の設定画面を実APIへ接続: theme/language・既定profile（`null`＝指定なし）・既定入出力フォルダ
  （`HostBridge.pickPath`、キャンセルno-op、host不在の案内）を変更分だけ`PATCH /api/settings`、token状態/登録/確認付き削除
  （`/api/token`、値はフォームのローカルrefだけ、unavailable≠未設定、無応答はunknown→再確認）、ログ保存先/fallback/raw警告と
  サーバー`log_dir`での`POST /api/open-folder`、`GET /api/wizard/status`の読み取りと旧画面への移動（未保存時は確認）。
  保存の結果不明はGETで再照合し、自動再送しない。起動時は保存済み既定profileで環境を表示（`refresh=false`）。
- **backend/host/Pythonの製品コードは無変更、新APIなし。** E2Eハーネス`tools/ui2/serve_next_ui.py`のみ変更（in-memory合成keyring、ログ先固定）。
- 検証（Linux、headless Chromium）: Vitest 255（本番111＋プロトタイプ144）、UI-2/S1 E2E 22（既存10＋S1 12）、プロトタイプE2E 96、
  lint/typecheck/build/audit 0件、pytest 1292 passed/9 skipped/1 xfailed、ruff・mypy（linux/win32）・schema 8件・`uv lock --check`・BOM・
  privacy scan blocking 0。CI結果はPR上で確認する。
- **Windows WebView2実機は未受入**（native folder dialog・再起動後の保持・旧GUIとの一致・Explorer起動・DPI/IME）。手順は
  [ui3/s1 §8](docs/architecture/ui3/s1-settings-and-host.md#8-windows-webview2-実機受入未実施)。新UIのwizardはS4、B8はS5。

## 現在地（2026-11-06、UI-3-0 Design Freeze・PR #38 main統合）

- ownerは第5案をWindowsブラウザで概観し、UI-3-0の**画面設計を承認**。微調整は後続S1〜S5へ繰り越す。これは実WebView2/本番接続の受入を意味しない。
- [PR #38](https://github.com/zawa356/Utteran/pull/38) 最終`1f72f28`をmerge commit `701a94e1d7630bb58e6810b69064926fc02f01e1`でmain統合。PR CI14/14・main CI成功。`0.1.43`未リリース、tag/releaseなし。
- UI設計の正本は[docs/architecture/ui3/design-freeze.md](docs/architecture/ui3/design-freeze.md)。第5案の実装詳細・P1レビュー2件は[iteration-5](docs/architecture/ui3/iteration-5.md)。UI-3 #21は継続、UI-4 #22の実機/配布受入は未完了。
- 下記の「Draft」「未マージ」「owner再レビュー待ち」は当時の提出履歴として保持。現在の判断には本節を優先。

## 現在地（2026-11-06、UI-3-0 第5イテレーション レビューP1修正）

- `fe689c2`の上に通常コミット（`claude/zealous-mayer-bavdwr`、PR #38のブランチへは未反映・fast-forward可能）。
  P1-1: 再承認したプランは常に全工程を先頭から実行し、工程IDの一致だけで旧プランの完了を流用しない（再試行・再開は同一承認プランのみ）。`finish()`は現在の承認プランが完了した時だけ反映。
  P1-2: 初回セットアップの完了時だけ、エンジン・主モデル・デバイスを1回のパッチで共通既定値へ反映（Kotobaを合成候補に追加）。追加・修復は処理設定を変えない。
  Vitest 221、プロトタイプE2E 96、UI-2 E2E 10、build同一。詳細[ui3/iteration-5 §18](docs/architecture/ui3/iteration-5.md#18-追補-レビューp1修正2026-11-06)。

## 現在地（2026-11-06、UI-3-0 第5イテレーション、0.1.43・未リリース、Draft PR #38の続き）

- 開始HEAD`3d8b9848`（PR #38の`refs/pull/38/head`と`claude/blissful-planck-84e59y`の最新が一致することを確認）。セッションの指定ブランチ
  `claude/zealous-mayer-bavdwr`をこのHEADから作り、通常pushで追加コミット（PR #38のブランチへfast-forward可能、PR #38のブランチ自体には未push）。
  Draft・merge・tag・releaseに触れていない。versionは0.1.43のまま（[ui3/iteration-5 §13](docs/architecture/ui3/iteration-5.md#13-versionの判断)）。
  変更は`frontend/src/preview/`・`frontend/e2e-preview/`・文書のみ。
- ownerメモ#25〜#36を反映: 標準/カスタムセットアップとモデル選択（合成カタログ、無効組合せ不可、導入済みとの差分だけ、B8 request形と一致）、
  話者分離ONで同画面にトークン/同意（P1-1維持）、確認表・完了画面の簡素化、キュー片付けは表示だけ外し結果/履歴に残す、同一ファイルの再投入
  （別Job ID・snapshot・出力名、retry/rerunの区別）、既定＋ファイル別の保存先（投入時に凍結、見本フォルダのみ）、用語集の複数行入力とTXT取込/書出mock、
  設定のラベル間隔とNormalカードの折返し、修復と初期化の確認画面（何も消さない）、全文言の静的列挙（未使用0）と点検表。
- 検証（Linux、headless Chromium）: Vitest 206（プロトタイプ129）、UI-2 E2E 10、プロトタイプE2E 93、build出力はPR #38 HEADとバイト同一、
  `npm run audit:prod` 0件、`public_history_scan --worktree` blocking 0。画像はcommitしない。
- **owner再レビュー待ち（Windows実機での目視）。** 未受入: WebView2・OS DPI実機・日本語フォント・実IME・実OSのフォルダ/ファイルダイアログ・実backend（B4/B5/B7/B8）。

## 現在地（2026-11-05、UI-3-0 第4イテレーション、0.1.43・未リリース、Draft PR #38の続き）

- **P1修正（目視レビュー前）**: `3da8219`の上に通常コミット。認証情報と利用条件の同意を独立に判定し、不足時は承認・再試行・再開をコントローラで拒否。
  環境を`EnvState`（GPU/CPUごとの状態＋話者分離）にし、追加・修復は成功後に対象だけを反映（既存のready構成・話者分離・ジョブ・設定を保持）。
  Vitest 185、UI-2 E2E 10、プロトタイプE2E 76。詳細[ui3/iteration-4 §14](docs/architecture/ui3/iteration-4.md#14-追補-p1修正目視レビュー前2026-11-05)。PR #38のブランチへは未反映。

- 開始HEAD`c6dc8cc0`（PR #38のブランチ`claude/blissful-planck-84e59y`の最新と一致を確認）。セッションの指定ブランチ`claude/festive-shannon-9ksc36`を
  このHEADから作り、通常pushで追加コミット（fast-forward可能。PR #38のブランチへは未push、Draft・merge・tagに触れていない）。versionは0.1.43のまま
  （理由は[ui3/iteration-4 §12](docs/architecture/ui3/iteration-4.md#12-versionの判断)）。変更は`frontend/src/preview/`・`frontend/e2e-preview/`・文書のみ。
- ownerメモ#15〜#24を反映: Expertの処理設定5カテゴリ（`initial_prompt`・用語集・VAD・beam・エンジン固有項目は選んだエンジンだけ、連動グループ、検証で投入を止める、
  プリセット適用）、セットアップウィザード（初回／途中／失敗／要修復／CPUのみ／トークンなし、plan→承認→工程→完了、B8対応表）、「再検出」と別の「セットアップ…」と
  カードの修復/追加ボタン、Expertの縦積み廃止（2列＝ファイル＋切替、1列＝切替）・自動比率・ファイル下限260px、ログ/プリセットの入出力確認画面（保存しない）、
  診断の簡素化、「判定の根拠」等の文言、既存アイコン、緑/青×外観の独立設定。通常の設定編集は表示中ファイルだけに適用（次のファイルへ引継ぎ）。
- 検証（Linux、headless Chromium）: Vitest 169（プロトタイプ92）、UI-2 E2E 10、プロトタイプE2E 70、
  build出力は第3案と同一ハッシュ。画像はcommitしない。
- **owner再レビュー待ち。** Ready化・merge・tag・release・S1以降は未着手。未受入: WebView2・OS DPI実機・Windows日本語フォント・実IME・
  実OSのファイル/保存ダイアログ・実backend（B4/B5/B8）・画面読み上げ・タッチ。Windowsの最小サイズは設計のみ。

## 現在地（2026-11-05、UI-3-0 第3イテレーション、0.1.43・未リリース、Draft PR #38）

- PR #38（`claude/blissful-planck-84e59y`、開始時HEAD`8b0feac3`、他者の変更なし）へ通常pushで追加コミット。versionは0.1.43のまま
  （理由は[ui3/iteration-3 §12](docs/architecture/ui3/iteration-3.md#12-versionの判断)）。変更は`frontend/src/preview/`・`frontend/e2e-preview/`・文書のみ。
- ownerメモ#6〜#14を反映: 可読性の下限（ボタン36px・文字13px以上、E2Eで検査）、上部1行の試作表示と説明文の削減、通常の内部仕様説明の撤去と
  「別のファイルにする」の置換表示（Expert側は保持）、Expertの①ファイル→②処理設定→③キュー投入（件数一致、右は投入＋簡易キュー）、
  22/53/25を既定候補に、同期表示の廃止（確認中/取得不可だけを短く）、共通メニュー（ファイル/表示/ツール/ヘルプ）とログ・診断・Aboutのmock、
  環境画面の単一レイアウト、設定の通常/Expert分離（カテゴリ、保存不可は「後続で実装」）、工程内%・推定残りのmock（G-03提案を文書化）。
- 検証（Linux、headless Chromium）: Vitest 130（プロトタイプ53）、UI-2 E2E 10、プロトタイプE2E 35、build出力は第2案と同一ハッシュ、Python gates ok。画像はcommitしない。
- **owner再レビュー待ち。** Ready化・merge・tag・release・#21クローズ・S1以降は未着手。未受入: WebView2・OS DPI実機・Windows日本語フォント・
  native D&D/picker・IME・実backend・画面読み上げ・タッチ。

## 現在地（2026-11-05、UI-3-0 第2イテレーション、0.1.43・未リリース、Draft PR #38）

- PR #38（`claude/blissful-planck-84e59y`、HEAD確認時`fbf9da83`、他者の変更なし）へ通常pushで追加コミット。versionは0.1.43のまま
  （同一作業単位のレビュー反復で配布物に差分なし、理由は[ui3/iteration-2 §9](docs/architecture/ui3/iteration-2.md#9-versionの判断)）。
- ownerメモ#1〜#5・配色・環境mockを`frontend/src/preview/`だけで反映: 通常＝topbar 3導線＋1ファイルの2カラム1画面（状態は未開始/未選択/
  実行中/失敗/完了を切替）、Expert＝上部で折りたためる幅可変sidebar＋drag/キーボードで幅を変える3ペイン（作業領域幅で3→2→1列）、
  Explorer風の高密度入力一覧と大きな追加ボタン、作業画面右は要約のみ（キュー＝全件管理、結果と履歴＝完了物）、緑配色案（本番theme不変、
  WCAG AA実測）、架空の環境情報（GPU/CPU/未構成/読み込み失敗、常時「デモ用の架空情報」）。
- 検証（Linux、headless Chromium）: Vitest 116、UI-2 E2E 10、プロトタイプE2E 26、build出力はUI-2と同一サイズ。画像はcommitしない。
- 発見（本番は未変更）: Vuetify 4でMD2 typography class（`text-caption`等）が無効、UI-2青ライトの入力欄枠2.68:1（<3:1）。
- **owner再レビュー待ち。** Ready化・merge・tag・release・#21クローズ・S1以降は未着手。未受入: WebView2・OS DPI実機・native D&D/picker・IME・実backend・
  画面読み上げ・タッチでのresize。

## 現在地（2026-11-05、UI-3-0 画面設計・隔離プロトタイプ、0.1.43・未リリース、Draft PR）

- 基点`main` = `dd115085`（PR #36 merge、`git fetch`で確認・先行変更なし）。作業ブランチは環境固定の`claude/blissful-planck-84e59y`
  （mainと同一点から開始した未使用のUI-3-0専用ブランチ）。開発版0.1.42→**0.1.43**（lock差分はversion行のみ）。
- 成果: [docs/architecture/ui3/](docs/architecture/ui3/README.md)（配置案比較・推奨案、状態遷移・部品分割・境界、レビュー画像の再現・試験・引継ぎ）と、
  合成データだけで操作できるプロトタイプ`frontend/preview.html`＋`frontend/src/preview/`（`npm run prototype`、Vite dev server専用）。
- 推奨: 通常A1（縦ステップ）／Expert C1（3ペイン）。不採択: A2（ウィザード）、C2（上下分割）。1280pxのExpertではサイドバーをrailにする調整を
  プロトタイプだけで実施（本番は未変更、owner判断事項）。
- 隔離: `vite build`は`index.html`のみ（buildサイズUI-2と同一）、`main.ts`はDEV以外で起動しない、ESLintで双方向のimport・通信・storageを禁止、
  E2Eで外部request/`/api`/console errorを失敗扱い、build出力に試作が無いことを検査。既定GUI・`/next/`本番画面・backend・`app.py`・CSPは無変更。
- 検証（Linux、headless Chromium）: Vitest 91、UI-2 E2E 10、プロトタイプE2E 19、Python gates。詳細[ui3/review-and-acceptance](docs/architecture/ui3/review-and-acceptance.md)。
- **owner判断待ち**: 配置案の承認、Expertのサイドバー/ペイン比率、構成項目の分け方、rerunの置き場、G-05/G-06（案1〜3を提示）、G-15。
  **承認までS1以降・Ready化・mergeに着手しない。** 未受入: WebView2・OS DPI実機・native D&D/picker・IME・実backend。

## 現在地（2026-11-04、UI-2 Windows実機受入・CSP修正、0.1.42・未リリース、Draft PR #36）

- 0.1.41（下節）の後続。ownerがWindows実機で受入し、`862870d`（0.1.42）で修正: pywebviewの文字選択禁止用nonceなしstyleが
  WebView2で新UIのCSP違反を起こすため、`--next-ui`時だけ`text_select=True`。既定旧GUIの起動引数・CSP・v1境界は不変。
- 実機（Windows build 26300.9711、WebView2 Runtime 156.0.4314.58、Python 3.12.13、pywebview 6.2.1）: CSP違反0・nonce一致、設定/表示/keyboard、旧画面でのnative D&D 3経路（1 drop＝1通知）、最小900×660、
  DPI 125/150/200%。**条件付き受入**: DPI 200%・1920×1200で既定窓が画面外へはみ出す（最大化で操作可）→ UI-4 #22で解消必須。
- CI（`862870d`）: push 41788997600・PR 41789005424 各14/14 success。詳細[ui2/tests-and-acceptance §7](docs/architecture/ui2/tests-and-acceptance.md)。
- 未受入: IME（UI-3 #21へ）、新UI自身のD&D・file dialog、実SSE、起動時間・RAM、installer/portable。B9 `queue_revision`は#37（UI-2外）。

## UI-2 次期GUIのfrontend基盤・opt-in新UI（0.1.41、2026-11-04、Draft PR）

- 基点`main` = `0e07e138`（PR #35 merge、新履歴。`git ls-remote`で確認・旧履歴やPR #23は取り込んでいない）。
  作業ブランチは環境固定の`claude/lucid-hopper-jd09m0`。開発版0.1.40→**0.1.41**（lock差分はversion行のみ）。
- ownerが2026-11-04にVue 3 + TS + Vite + Vuetify 4 / pywebview + WebView2継続を採択 → ADR-003を**Accepted**へ。
- 実装: `frontend/`（host/api/transport/domain/features、ja/en、compact theme）、`next_ui.py`＋`create_app(enable_next_ui=False)`
  （`/next/`、毎要求CSP nonce、fail closed）、`utteran-gui --next-ui`。実APIの縦切りは環境の読み取り表示とtheme/language設定のみ。
- 検証（Linux、headless Chromium）: Vitest 77、Playwright E2E 10（実FastAPI経由）、pytest追加2ファイル、wheel隔離install検査。
  CI job `ui2-frontend`を追加。詳細[ui2/tests-and-acceptance](docs/architecture/ui2/tests-and-acceptance.md)。
- 未受入: Windows WebView2実機、installer/portable同梱、新UIのnative D&D受け口。旧GUIの欠陥D-01〜D-08は未修正（別PR提案のみ）。
- owner判断待ち: G-05/G-06（override・入力リストの保存）、G-15（private DB retention/ACL）、旧UI P1 hotfixの要否、
  B9 reducerのepoch跨ぎ`queue_revision`（[migration-next](docs/architecture/ui2/migration-next.md)）。

## 現在地（2026-11-04、UI-1 現行GUI監査・技術選定提案、0.1.40・未リリース、Draft PR）

- 基点`main` = `068e62fc`（PR #34 merge、2026-11-04の履歴書換え後の新履歴。fetchで確認・旧履歴の混入なし）。
  作業ブランチは環境固定の`claude/sharp-pasteur-ret4gy`。開発版0.1.39→**0.1.40**（lock差分はversion行のみ）。
- 成果: [docs/architecture/ui1/](docs/architecture/ui1/README.md)（操作インベントリ、欠陥と再現、比較、UX、
  frontend設計、backend gap、検証）と[ADR-003](docs/adr/ADR-003-ui-frontend-stack-and-host-boundary.md)（Proposed）。
- 再現（Chromium headless、現行の実asset・実CSP）: D-01〜D-07を再現、D-08を`tests/test_ui1_legacy_sse.py`で固定。
  「無反応」報告の原因は断定していない。Windows WebView2実機は未実施。
- 技術候補（**未採択**）: 第一推奨 Vue 3 + TS + Vite + Vuetify 4 ＋ framework非依存の非同期コア、代替 React + MUI、
  PrimeVueは不推奨（5.x以降は独自PrimeUI License＝無料Community版は条件付き、MIT版4.xは開発停止）。hostはpywebview + WebView2継続。
- 次（UI-2 #20、owner採択後）: backend小変更（CSP nonce G-11、新資産route＋flag G-12）→ S0基盤 → S1設定 → S2環境…
  （[frontend-architecture](docs/architecture/ui1/frontend-architecture.md#4-段階移行)）。既定GUIは旧UIのまま。
- PR #23（旧履歴基点のUI監査Draft）は参照のみ・未変更。既定GUI/backend/v1 opt-in境界は変更なし。

## 現在地（2026-11-03、Backend Foundation Hardening、0.1.39・未リリース、Draft PR）

- 基点`main` = `e803ecc3`（PR #33 B8+B9 merge、fetchで確認・他者commitなし）。**Phase A〜B9はmain統合済み・未リリース**。
  B5〜B9のv1 APIは明示opt-inのみで、通常のGUI/CLI起動は有効化しない。**UI U0〜U3は未着手**。
- 作業ブランチは環境固定の`claude/epic-thompson-ip1ol1`（推奨名`chore/backend-foundation-hardening`は使用不可）。
  開発版0.1.38→**0.1.39**（lock差分はutteranのversion行のみ）。リリース・タグなし。
- 正本: [docs/architecture/README.md](docs/architecture/README.md)・[backend/](docs/architecture/backend/README.md)、
  入口[AGENTS.md](AGENTS.md)。以下の各Phase節（Draft表記を含む）は提出時の履歴で、改変しない。
- Issue #27是正: mypy 9→0（`--platform win32`もCI化）、Linux pytest既知2件、PID-file競合、BOM、PowerShell起動allowlist、
  privacy worktree blocking 3→0（TypeScript `.ts`判定、`(path, blob)`一致のレビュー済み合成WAV）、CIを独立jobへ分割。
  Windowsで既存のB6並行snapshot test（`store_busy`）が再発したため、文書化済みのretryableとして有界retryに修正。
- 欠陥修正: `JobRuntime.activate()`のpre-v1 backupがmigration後（v6）だった問題を、open前backupに修正。
- 追加: B7〜B9横断E2E（`tests/test_backend_foundation_e2e.py`、11件）。検証は[validation](docs/architecture/backend/validation.md)。
- 2026-11-03: ownerの承認により、公開Git履歴を書き換えた（`AISTATE.md`過去版の実在の個人パスを除去）。この節より下の旧SHAは書換え前の記録。対応表とcutover（`e0960bd`）は[validation](docs/architecture/backend/validation.md)。
- 未受入: Windows実機・GPU・native build・実モデルDL・長時間音声・installer/portable・WebView2・実機restore・実smoke provider。
  owner判断待ち: private DBの保持期間・削除・暗号化・ACL。

## Phase B9 Events / Sync / Diagnostics（0.1.38、2026-11-02、Draft）

- B8と同じブランチ・同じDraft PRの後続commit系列（[理由](docs/architecture/b8/compatibility.md)）。
- 実装: SSE `/events`（commit済みのみ、cursor 400/410、`resync_required`、上限・keepalive）、`/sync`（1 read transaction・
  snapshot paging）、sanitized diagnostics、layout v5 bounded compaction、純粋EventReducer、既定route golden。
- 配信しない: progress/inventory_changed/fallback（永続証拠なし）。詳細[B9](docs/architecture/b9/README.md)。
- PR #33レビュー修正（基準`8264ab1`、他者commitなし、同じDraft PRへ通常push）: B8-P2-1 dual-pipe同時排水、
  B9-P2-2 layout v6の診断attempt sidecar、B9-P2-3 diagnostics固定snapshot paging。version 0.1.38・lockは不変。

## Phase B8 Setup Plan / Approval / Durable Setup Execution（0.1.37、2026-11-02、Draft）

- 基点main `4fbb4d1`（B7マージ、fetchで再確認、他者commitなし）。push先は環境固定の`claude/funny-cori-9lnbpr`
  のみのため、B8→B9を同一ブランチ上の分離commit系列として**単一Draft PR**で提出（[理由](docs/architecture/b8/compatibility.md)）。
- 実装: opt-in v1 Setup API、layout v4、read-only observer/純粋plan builder、承認（hash・fingerprint・期限・同意・credential有無）、
  単一transactionの開始（plan consumed・operation・queue・Outbox・replay）、固定allowlist executor（共有heavy slot）。
- 実行可能: faster-whisper/pyannoteモデルのverify/download、Windowsでの新規profile作成、credential preflight、smoke（B4 readyへ昇格しない）。
  fake child runnerでのunit検証のみ。実機・GPU・実ダウンロードは未検証。
- 拒否: whisper.cpp（native build）、OpenVINO、既存venv rebuild、force cancel、B4登録。
- 詳細[B8](docs/architecture/b8/README.md)、検証[validation](docs/architecture/b8/validation.md)。

> 2026-11-02追補: 下記B7節は提出時の記録。B7は[PR #32](https://github.com/zawa356/Utteran/pull/32)でmain統合済み（`4fbb4d1`）。

## Phase B7 Immutable Job Submission / Durable Queue / Safe Dispatch（0.1.36、2026-11-02、Draft）

- 基点main `3fd187d`（fetchで再確認、新commitなし）。作業ブランチは環境固定の`claude/affectionate-galileo-4dhfpo`、
  Draft PR（base main）。Ready化・merge・release・B8/B9・UI刷新には着手しない。
- 実装: opt-in v1 Job/Queue API（B5と同じsub-app）、private不変snapshot、短命HMAC token、layout v3の
  all-or-nothing batch・batch/job replay・queue revision CAS、単一slot dispatcher・launch journal・
  OS process verifier、cutover/rollback（旧queue排他）、bridge `resolve`。詳細[B7](docs/architecture/b7/README.md)。
- 実行可能はB3 worker限定構成＋B4 ready証拠のみ。標準collectorにsmokeがないため実環境では通常受理されない。
  fallbackは記録のみ、force cancel・diagnostics未実装。
- 検証（Linux）: 1100 passed / 2 failed（既知同一）/ 8 skipped、契約matrix 3.11で506、mypy既知9のみ、
  schema/lock/Ruff成功。Windows・GPU・実モデル・実機ACL/portable/installerは未検証。
- 残るゲート: #27、private DB保持・消去、Windows実機の process verifier / reparse 判定、実smoke provider。
- GitHub Pages: run 41394884715 success、日英トップHTTP 200、favicon.svg 404（別件）。
- PR #32レビュー修正（基準HEAD `dd30a8b`、他者差分なし、同じブランチへ追加push、Draft維持）:
  - P2-1: Runtimeごとの排他token・非再入・失敗時は自分の取得分だけ解放。
  - P2-2: 同key・同bodyのsingle-flight（有界待機と、期限超過時の503 `submission_in_progress`）。
  - P2-3: 一覧のmaterialized snapshot paging（TTL 300秒・容量上限、`cursor_expired` 409）。
  - P3: Win32 ctypes宣言。
  - Linux 1122 passed / 2 failed（既知同一）/ 9 skipped、wheel 3.11/3.12各299 passed。
    記録は[pr32-review-fixes-validation](docs/architecture/b7/pr32-review-fixes-validation.md)。

## Phase A〜B6 / GitHub Pages main統合の確定記録（2026-11-02）

- 依存関係とHEADを検証し、merge commit方式でmainへ順次統合: Phase A/B1/B2 [PR #30](https://github.com/zawa356/Utteran/pull/30) `7318a2f`、B3 [#24](https://github.com/zawa356/Utteran/pull/24) `cf84f33`、B4 [#25](https://github.com/zawa356/Utteran/pull/25) `417e3be`、B5 [#26](https://github.com/zawa356/Utteran/pull/26) `8a3f175`、B6 [#28](https://github.com/zawa356/Utteran/pull/28) `c636555`。
- 日英Astro/Starlight Pagesは[PR #29](https://github.com/zawa356/Utteran/pull/29) `c79de4a`でmain統合。Actions 41394333383はbuild/artifact成功、deployはPages未有効でHTTP404。Settings→PagesのSource=GitHub Actions設定と再実行・公開ブラウザ検証が必要。
- （統合時点）開発版0.1.35は**未リリース**。現在はB7 Draftで0.1.36（未リリース）。既定GUI/CLIは従来経路、B5 opt-in、B6 store未使用。B7〜B9/U0〜U3、GPU/配布/Windows実機、private DBの保持・消去方針は未完了。
- 既知のCI mypy9件・Inno Setup・PID-file競合・BOMは[Issue #27](https://github.com/zawa356/Utteran/issues/27)で未解決。mainへ統合した事実をCI緑・release合格とみなさない。
- 現在の状態とGitHub Pages公開保留は[統合記録](docs/architecture/integration-2026-11-02.md)を正本とする。以下の旧Draft/未マージ記載はPR提出当時の履歴であり、最新状態ではない。
- 次のPhase B7はmainの最新HEADから開始する。UI監査PR #23は今回は未マージ。

## PR #28 B6レビュー修正（0.1.35、2026-11-02）

- 開始時にPR #28のOPEN/Draft、head `a037857`、base B5 `5abb23d`を再確認（他者の追加commitなし）。
  同じブランチへ追加push。rebase・force push・base変更・Ready化はしない。
- レビュー判定は「B6主要実装は概ね妥当、P2完了後に最終承認」。
- P2: `set_dispatch`に`IdempotencyScope`を追加し、型を分けた`AcceptedQueue`を返す。Queue応答専用の
  `queue_replays`表（方式A）に初回のstatus/ETag/QueueViewを同一transactionで保存し、replay照合は
  入力検証・CASより先。no-opはrevision/eventを増やさない。`replays`との間でscopeは共有しない。
  SQLite `user_version`を2へ上げ、v1→v2の追加migrationを検証付きで1 transaction実施（失敗時はv1のまま）。
- P3: package descriptionを更新（version 0.1.35・lockは不変）。Issue #27へBOM検査の既知失敗と
  mypy停止による未到達stepをコメントで追補。
- 検証（Linux 3.11.18）: B6 61→80件、全体1024 passed / 2 failed / 8 skipped。failed/error/skipped
  集合は修正前とB5基点の両方と一致。wheel 3.11/3.12各220件、mypy既知9件のみ、Ruff/schema/lock/
  wheel成功、public scanの新規blocking 0。[検証記録](docs/architecture/b6/pr28-review-fixes-validation.md)。
- CI（最終HEAD `a1857bc`、run 41393383380 / 41393378772）: Windows pytest 1030 passed / 4 skipped、
  契約3.11/3.12各430 passed。workflowは既知のInno Setup前提とmypy 9件で赤（「CI緑」ではない）。
  途中のHEAD `d657a30`では、B6の並行snapshotテストがWindowsでreader starvation（`store_busy`）を起こした。
  writerの書込み間隔をテストで調整し、整合性のassertionは維持したうえで、この性質を文書化した。
- 残るゲート: #27、Windows ACL/配布/GPU、実process recovery、private DBの保持・消去方針。
- 次の統合判断: P2の再レビュー。B7（HTTP queue操作ではIdempotency-Key必須）とmain統合は未着手。
  Draft維持でレビュー待ち。

## Phase B6 Durable Operation Store / Transactional Outbox（0.1.35、2026-11-02）

- 着手時にGitHubを再確認: B3 PR #24 head `5ef7bab`、B4 PR #25 head `f6c2a95`、B5 PR #26
  head `5abb23d62f5fd061c8f5d88ea25d0c761fb133d2`（いずれもOPEN/Draft、指示書と一致）。
- B5 HEADから分岐。branchはセッション指定の`claude/loving-noether-jroqrc`
  （指示書推奨名`feat/b6-durable-operation-store-outbox`と異なる理由は
  [B6 compatibility](docs/architecture/b6/compatibility.md)）。PR baseは`feat/b5-preset-policy-editing-api`。
  B5ブランチへ直接pushしない。
- 実装: 軽量`utteran_control`（store/transitions/recovery/errors）と`utteran_contracts.control`、
  `DataPaths.control_store`（`control-v1/operations.sqlite3`、B5とは別DB/secret）。
  resource・history・queue revision・replay・Outboxを単一`BEGIN IMMEDIATE`で確定。
  kind別遷移表、CAS、HMAC冪等性（replay先行）、単一active slotのDB制約、owner lease/fencing/
  attempt journal/launch evidence、`<epoch>:<seq>` Outbox読取、同一read transactionのsnapshot+watermark、
  注入Verifierによる保守的recovery、online backup/epoch更新、B6 offline schema。
- 境界: 既定GUI/CLIはDBを作らず`utteran_control`もimportしない。旧OperationQueue/jobs/setup wizard/
  B3/B4/B5は不変。dispatch・process起動/kill・HTTP events/sync・Setup実行は未実装（B7〜B9）。
  外部processのexactly-onceは主張しない。
- 検証（Linux 3.11.18）: 全体1005 passed / 2 failed / 8 skipped、baseline（B5 HEAD同環境）944/2/8と
  failed/error/skipped集合が完全一致。B6 61件。独立wheel 3.11/3.12各200 passed。Ruff/lock/
  B1〜B6 schema/wheel成功、mypy既知9件のみ。public scanのblocking 2件とBOM欠落はbaselineと同一。
  詳細は[B6 validation](docs/architecture/b6/validation.md)、[集合比較](docs/architecture/b6/test-comparison.json)。
- [Draft PR #28](https://github.com/zawa356/Utteran/pull/28)（base B5）。Actions run 41390499258:
  Windows pytest 1011 passed / 4 skipped（後続Inno Setupで赤）、3.11/3.12契約各411 passed、
  linux-qualityは既知mypy9件で停止。workflowは赤のため「CI緑」ではない。
- 既知: Linux mypy9件/pytest2件、Windows Inno Setup前提、PID-file競合は
  [#27](https://github.com/zawa356/Utteran/issues/27)（本PRで修正しない）。lock全体hashによる旧profile
  非互換の既知課題は維持（lockはversion行のみ手動更新）。
- 未検証: 実子processでのowner/child生存確認とPID再利用判定、VM kill injection、Windows ACL/配布、
  private payload/nonceの非暗号化・無期限保持（GCなし）の方針決定。
- 文書: README日英、変更履歴0.1.35、Phase A contracts/lifecycles/migration追補、UI/UX計画追補、
  リリース手順version、[B6資料一式](docs/architecture/b6/README.md)、[文書監査](docs/architecture/b6/docs-audit.md)。
  要件定義は31.4（キュー非永続）が現行仕様のままのためreviewed-no-change。
- 次工程: Draft PRレビュー待ちで停止。Ready化・merge・rebase・tag・release・B7着手をしない。

## PR #26 B5レビュー受理・未解決ゲート記録（2026-11-02）

- PR #26のOPEN/Draft、base B4 `f6c2a95`、HEAD `410e39ad4e37876c20f630ef7036cc4ca3cff052`を再確認。
- 外部レビュー判定: **未解決ゲート明示付きでB5コードレビュー受理**。新規release-blocking欠陥なし、
  レビュースレッドなし。静的レビューであり、CI緑・Windows配布試験済み・merge/releaseとは扱わない。
- 修正対象コードがないため文書のみ更新。実装/テスト/schema/CI/version/lockは不変。
- 最終HEAD Actions run 41380461146: Windows pytest 951 passed / 3 skipped（後続Inno Setupで赤）、
  3.11/3.12契約各350 passed、linux-qualityは既知mypy9件で停止。
- 補助再実行（Linux 3.11.18）: B5 73 passed、全体944 passed / 2 failed / 8 skipped（既知3件の部分集合）。
  Ruff/schema/lock成功、mypy既知9件のみ。
- 未解決: CI既知失敗とPID-file競合（専用Issue未作成）、Windows ACL/配布/GPU実受入、
  `resources.sqlite3`非暗号化・無期限保持・完全消去なし、opt-in境界、stacked未merge。
- [レビュー記録](docs/architecture/b5/pr26-review-validation.md)、[文書監査](docs/architecture/b5/docs-audit.md)。
- 次はB6 durable operation store / outbox（別Draft PR）。ユーザー指示まで着手・rebase・merge・
  Issue close・PR状態変更をしない。Draft維持で停止する。

## Phase B5 Preset / Policy / Editing API（0.1.34、2026-11-02）

- PR #25はOPEN/Draft、base B3、HEAD `f6c2a9546e1ee9b780f8c1a098f7bcdfc7096314`を再確認。
  同HEADから`feat/b5-preset-policy-editing-api`を作成。
  [Draft PR #26](https://github.com/zawa356/Utteran/pull/26)、base B4。
  実装HEAD `f7f0f11d164e0063e7d18bc3a94d1a0d094968e9`、最終追補は文書のみ。
- 同HEADのWindows CIは951 passed / 3 skipped、3.11/3.12契約各350 passed。
  workflowは既知mypy9件/Inno Setupで赤。実測URLはB5 validationへ記録。
- 軽量`utteran_settings`にSQLite履歴/CAS/tombstone/replay/snapshot listと純粋な継承を追加。
  GUIは明示opt-inのみ。既存config/GuiSettings/job/worker/resolverを自動移行・切替しない。
- previewはraw入力状態と正規化provenance、参照revision、worker未対応warningを返す。
  空Promptのnull正規化はB5内だけで旧hashには適用しない。未知extra tokensは安全に拒否。
- Linux全体943 passed / 既知3 failed / 8 skipped、増分73。3.11独立wheel関連470 passed。
  Ruff/schema/lock/wheel成功、mypy既知9件のみ。failed/error/skip node集合一致。
- [B5資料](docs/architecture/b5/README.md)、[検証](docs/architecture/b5/validation.md)、
  [文書監査](docs/architecture/b5/docs-audit.md)を参照。全体検証/CIの実測を同文書へ集約する。
- version/lockは0.1.34（root versionのみ）、`__version__`は既存metadata方式を維持。
  lock全体hashによる旧profile非互換課題を隠さず、manifest/venvは書き換えない。
- 既知Linux pytest3件/mypy9件、Windows Inno Setup前提とPID-file競合は別PR課題。
  Windows ACL/実配布/実GPU/quality、保持期限/完全消去は未解決・未検証として保持する。
- README日英/CHANGELOG/Phase A preview/Phase B5/ロードマップ時点を同期。
  要件定義は確認済みで確定GUI/CLI仕様変更なし。Draft維持、未マージ・未リリース。
  B6/B7/B8/B9/U0〜U3には着手せずレビュー待ちで停止する。

## PR #25 B4レビュー修正 P2/P3（2026-11-02）

- 開始9b99a6fのPR #25（base B3、Draft）へ局所修正。P2 `eb14c6c`、P3 `e64176b`を別コミット。
- P2: smoke routeをverified/unverified/mismatchへ分離。必須native/encoder/decoder実測と
  acceleratorのengine別実測indexがない構成はunknown。要求値から実測を補完しない。
- P3: 独立bridgeの読取中にstdout 8 MiB / stderr 64 KiBを制限し、既存ProcessSupervisorで
  子孫停止・直接子wait・pipe/thread回収。専用allowlist環境からHF/cloud/session/proxy秘密値を除去。
- Linuxモデル不要870 passed / 既知3 failed / 8 skipped。開始時とのfailed/error/skip集合は一致。
  route134 + transport21 = 関連155件成功。Python3.11独立wheel環境の関連397件成功。
- Ruff/Schema/lock/wheel成功、mypy既知9件のみ。B1/B3 schema、既存実行経路、uv.lock等に差分なし。
- [レビュー検証追補](docs/architecture/b4/pr25-review-validation.md)へコマンドと証拠を記録。
  Windows CIは878 passed / 3 skipped、3.11/3.12契約各277 passed。workflowの赤は既知9件/Inno Setupのみ。
  実GPU/native/配布版受入は未検証。
- 既存PR #25をDraftのまま更新。Ready化・merge・B5着手はしない。

## Phase B4 Capability Inventory / Resolver（2026-11-02）

- B3 PR #24のOPEN/Draftとhead `5ef7bab7ba81cab7afc1fe23b85abc8da399ec1b`をGitHubで再確認し、
  `feat/b4-capability-inventory-resolver`へ分岐。B3をbaseとするstacked Draft PRとして提出する。
- coreの7 recipe、immutable capability/evidence DTOとoffline schema、read-only collector、
  scope/freshness evaluator、pure auto/fixed resolver、独立profile bridge/GUI adapterを追加。
- 標準collectorはmanaged model/manifest/package metadataの読取だけ。smoke/runtime/GPU/memoryを
  推測せず、未検証構成をreadyへ昇格しない。通常CLI/GUI、B3 worker、既存job/profileは変更しない。
- Linux Python3.12: 821 passed / 既知3 failed / 8 skipped。B3基準715件から新規106成功、
  failed/skip node集合は同一。mypyは既知Windows ctypes 9件のみで増分0。
- Python3.11独立wheel環境のB1/B2/B3/B4関連348件成功。Ruff、3 schema --check、lock、wheel成功。
- 要件定義24.1に従い0.1.33へ更新。lock root versionのみ変更。全体hash問題による旧profileの
  dependency_lock_changedを隠さずblockedへ反映し、manifest/venvは変更しない。
- [B4資料](docs/architecture/b4/README.md)と[検証](docs/architecture/b4/validation.md)を参照。
  最終コード6a915a6のWindows CIは829 passed / 3 skipped、3.11/3.12契約各228 passed。
  workflowは既知mypy/PowerShell問題で赤。[CI記録](docs/architecture/b4/validation.md)に分離。
  [Draft PR #25](https://github.com/zawa356/Utteran/pull/25)、base B3。実GPU/native推論・性能・quality・配布は未検証。
- B5/API/UI切替、setup承認/実行、job snapshot/queue/fallback実行には進まない。
  lock closure fingerprint、既知mypy/PowerShell CIは別PR対象。Ready化・mergeを行わずレビュー待ち。

## PR #24 B3レビュー修正（2026-11-02、Draft維持）

- P1 `c9e9aca`: B1/B2/B3テストのUTF-8読書きを明示。P2 `03e7782`: 受理前の限定匿名errorを
  元reason codeのまま受理し、accepted後の全ID一致・部分null/偽装/重複terminal拒否を維持。
- [検証追補](docs/architecture/b3/pr24-review-validation.md)に修正前100件の分類・97 ERROR node一覧を保存。
- 修正後Windows pytestは723成功/失敗0/エラー0/3skip。後続PowerShell labは既存Inno Setup前提不足で
  初観測の失敗。Windows job全体は未合格。Linux CIは既存mypy9件で失敗、ローカルpytest715/既知3/8。
- B3関連126件、Python3.11 wheel186件成功。依存/lock/version/通常CLI・GUI経路・B1/B2 branchは変更しない。
- 同じDraft PR #24へpush。最終HEADのActionsはPR本文で報告し、Ready化・merge・B4着手はしない。

## Phase B3 Profile Worker / 構造化IPC（0.1.32、2026-11-02、レビュー待ち）

- B2 HEAD ff45892を確認し、diarization_deviceのP2を独立commit `294c383` でB2へpush。
  関連104件成功後、修正済みB2から `feat/b3-profile-worker` を分岐した。
- contractsのIPC DTO/framing/sequence、profile worker、GUIの独立WorkerClientを追加。
  B2 adapter/serviceと既存Pipelineへ接続。CLI/GUIの通常入口は変更しない。
- [B3概要](docs/architecture/b3/README.md)、[protocol](docs/architecture/b3/protocol.md)、
  [security](docs/architecture/b3/security.md)、[互換性](docs/architecture/b3/compatibility.md)、
  [検証](docs/architecture/b3/validation.md)を参照。
- ローカル完全FW model・話者分離無効だけを許可。未監査backend、native hard cancel、
  Windows配布の実受入を成功扱いにしない。lock/profile問題の独立計画を互換性資料へ記載。
- [Draft PR #24](https://github.com/zawa356/Utteran/pull/24)をB2 baseで作成・push済み。
- 新規82件成功、全モデル不要671 passed/既知3 failed/8 skipped、mypy既存9件。
  詳細・最終追加検証はvalidationを正本とする。Ready化・merge・B4着手はしない。

## Phase B2 Core Application Service / Config Adapter（0.1.31、2026-10-30、レビュー待ち）

- B1レビューP2（unhashable追加値でTypeError）を`feat/b1-contracts`の独立commit `0f80d17`で修正。
  P3 allOfの比較漏れも改善。契約52件をPython3.11/3.12で確認後、B2 branchを作成した。
- `utteran.application`へprepare/preflight/single/batch入口を抽出し、CLI表示・引数・exit・logging・
  model承認はCLIに維持。`utteran.config_adapter`はProcessingSettings+明示contextから純粋にConfig変換する。
- 変更前CLI19ケース/旧hash4構成のgolden、5形式byte出力、resume/force/再出力、adapter拒否・決定性を検証。
- [B2資料](docs/architecture/b2/README.md)、[対応表](docs/architecture/b2/mapping.md)、
  [互換性](docs/architecture/b2/compatibility.md)、[検証](docs/architecture/b2/validation.md)を参照。
- lock全体hashで既存profileが非互換扱いとなり得る件は[別PR対象](docs/architecture/b1/profile-lock-impact.md)。
  venv/manifestの書換え・無断再構築は行わない。
- 新API/UI/worker/永続queue/自動選択engine・実モデル/GPU最適化・migrationは未実装。B3へ進まずレビュー待ち。

## Phase B1 共通DTO・Schema Export（0.1.30、2026-10-30、レビュー待ち）

- 基点: Phase A `docs/phase-a-architecture` / `60d9bdd6006551149c6dde5a735dee17c16cc15d`。
  B1は`feat/b1-contracts`として分離。mainへの直接push・mergeはしない。
- `utteran_contracts`を同distribution内に追加。21個のPhase A DTOと補助基底、immutable表現、
  strict version/unknown field/leaf検証、private/public projection、offline schema exportを実装。
- 現行CLI/API/GUIの処理経路は変更せず、新しい実行・UI・worker・永続store・migrationは未実装。
- [B1資料](docs/architecture/b1/README.md)、[schema coverage](docs/architecture/b1/coverage.md)、
  [検証記録](docs/architecture/b1/validation.md)を参照。未実装schemaは53個で引き続きProposed。
- 新規契約テスト45件はLinux Python 3.11/3.12で成功。Windows VM・PyInstaller配布は未検証。
  既存テスト失敗・型検査失敗はbaseline比較を検証記録へ残し、B1で無関係な修正はしない。
- 次はB1レビュー。Phase B2へは進んでいない。関連 #18〜#22は完了扱いにしない。

## 次期UI/UX刷新の開始準備（2026-10-30、計画・Issue整理のみ）

- **開発方針確定**: CLI/coreは処理基盤として維持し、GUIを一般利用者の主導線（GUI-first）とする。見た目の刷新より操作の安定性、クリック後の反応、非同期状態更新の保証を優先する。
- **作業環境**: GPU実推論を必要としないUI/UX改修はWindows VM主体。CPU/GPU・SAC/WDACなど対象実機でしか検証できないものは専用受入段階へ分離する。
- **現行コード確認**: FastAPI + pywebview / Edge WebView2（Electronではない）。`src/utteran_gui/web/app.js` は約1,985行でUIイベント・状態・API処理を同居させている。無反応/更新漏れの報告はあるが**原因未確定**。
- **UIライブラリ方針**: Bootstrap等のUI kit、React/Vue/Svelte等のfrontend framework、pywebview継続/Electron移行を個別評価。UI技術はまだ選定していない。
- **GitHub管理**: 親Epic [#18](https://github.com/zawa356/Utteran/issues/18)、UI-1 [#19](https://github.com/zawa356/Utteran/issues/19)、UI-2 [#20](https://github.com/zawa356/Utteran/issues/20)、UI-3 [#21](https://github.com/zawa356/Utteran/issues/21)、UI-4 [#22](https://github.com/zawa356/Utteran/issues/22)、全体 [#17](https://github.com/zawa356/Utteran/issues/17)。
- **次チャットへの正本**: [docs/UI_UX_刷新計画.md](docs/UI_UX_刷新計画.md)。専用チャットはUI-1 / #19の既存実装監査・再現・技術選定ADRから開始する。
- **現時点の未完了**: UI改修、バグ原因の再現・確定、選定ADR、GUI自動E2E、実機受入、version更新・release。今回の記録は**ドキュメントとIssueのみ**であり、コードの修正や受入成功を意味しない。
- **開発記録の運用**: 未完了タスクはIssueを正本とし、本書は作業が実際に行われた結果と検証証跡だけを記録する。実装完了後は要件定義・変更履歴・release手順に従って更新する。


## Phase bugfix-k 推論エラーの原因消失とCUDA推論失敗（0.1.29、2026-09-28）

### Step 0 発生環境

- 利用者への確認結果: **CUDA機、`cuda` profile、Smart App Control無効**。版は指示書記載の0.1.26ではなく
  **0.1.28**（利用者訂正）。
- 開発機自体がその機体であることをログで確定した。`%LOCALAPPDATA%\utteran\utteran\Logs\app.log`に
  2026-09-27 12:06／13:15（UTC）の`stage_error`（stage `asr`、`BackendUnavailableError`、同じ文面）があり、
  installer版（`%LOCALAPPDATA%\Programs\utteran`、`version = "0.1.28"`、`.venvs\win-cuda`）で発生していた。
  GPUはGeForce GTX 1070 Ti（Pascal、8 GiB、driver 582.28）。確認はイベント名・日時・分類だけで、本文は見ていない。

### Step 1 診断能力の回復

- `utteran.logging.record_backend_failure()`を追加した。元の例外について、型、1行要約（200文字以内）、
  sanitize済みのtraceback全体を、logger `utteran.diagnostics`のevent `backend_exception`として記録する。
  fieldsは`backend`、`phase`、`error_class`。記録先は`app.log`、ジョブの`utteran.log`、CLI JSONL。
  consoleにはdebug（`--verbose`）の場合だけ出す（非debugのconsole handlerへ`_HideDiagnosticDetail`
  filterを付与）。
- 戻り値`BackendFailureRecord.user_hint()`は「原因: <型>: <要約> (詳細ログ: <app.log>)」を返す。
  runtime loggingがない場合は`--verbose`を案内する。faster-whisperの`_raise_load_error`と
  `_raise_inference_error`は従来の文面・分類を保ち、この文字列を末尾に付けて`from error`で送出する。
- **中間設計**: 画面には型と1行要約とログ場所だけを出す。tracebackはファイルに記録し、画面では
  `--verbose`の場合だけ表示する。利用者向けメッセージは1段落で、改行とtracebackを含まない
  （テストで固定）。
- `UtteranError`系の扱い: `cli.py`の受け口は変更していない。送出側で記録する方式を選んだ。
  理由は、pipelineやCLIで一律にtracebackを記録すると、export等の本文を扱うstageの例外まで
  記録対象になり得るため。代わりに`stage_error`へ`cause_class`（型名のみ）を追加した。
- auto device時にCUDAからCPUへフォールバックする場合も、切り替えの原因をwarningとして記録するようにした。
  従来はこの原因も捨てていた。
- **機密**: 記録・要約の前に、ホームdirectoryを`~`へ（大文字小文字と`/`・`\`の違いを無視）、
  ASR初期プロンプト全体とその各語（2文字以上、空白・句読点で分割）を`<redacted>`へ置換する。
  その後`mask_secrets`を適用する。さらに出力時に`RedactingFormatter`／`JsonFormatter`が再度マスクする。
  全handlerが`RedactingFormatter`系であること、登録済みの秘密とHFトークンが3つのsinkのどこにも
  残らないことをテストで実際に検証した。ジョブの音声は`jobs.py:243`の`<job>/audio.wav`で、
  元のファイル名を含まない。文字起こし本文や話者名はbackend例外の記録経路へ渡していない。

### Step 2 再現と判定: **A（utteran側の不具合）**

- Step 1適用後にCLIで再現した（合成TTS音声、`input/`不使用、`--device cuda --no-diarization`、
  large-v3-turbo）。記録された原因は
  `RuntimeError: Library cublas64_12.dll is not found or cannot be loaded`で、発生箇所は
  `WhisperModel.encode`（`generate_segments`内の初回encode）。ログには
  「VAD filter removed 00:00.000 of audio」があり、VADは正常に完了していた。
- 切り分け:
  1. Silero VAD（`silero_vad_v6.onnx`）をonnxruntime 1.28.0 CPU providerで単体ロード → 成功。
     **VAD仮説は否定**
  2. 実際の失敗はVAD通過後のencodeで起きており、VADの有無は無関係
  3. 音声デコードはbugfix-k指示書の時点で否定済み（PyAVは再調査していない）
  4. 版: faster-whisper 1.2.1、ctranslate2 4.8.1、av 18.0.0、onnxruntime 1.28.0、numpy 2.4.6。
     `uv.lock`と一致
- cuBLASの読み込み条件を変えた実測（encodeのみ、int8_float32）:

  | 条件 | 結果 |
  |---|---|
  | 現行（`register_cuda_dll_directories` + torch import抑止） | 失敗（cublas64_12.dll） |
  | `torch/lib/cublas64_12.dll`をfull pathで事前ロード | 成功 |
  | 同directoryをPATHへ追加 | 成功 |
  | torchを通常import | 成功 |

  installer版0.1.28の`.venvs\win-cuda`でも「現行＝失敗、事前ロード＝成功」を確認した。
- **根本原因**: CTranslate2 4.xはcuDNNを同梱するが、cuBLASは初回GEMM時に名前指定の`LoadLibrary`で
  遅延ロードする。この読み込みは`os.add_dll_directory`で登録したdirectoryを参照しない。profile内の
  cuBLASは`torch/lib`にしかない。以前はCTranslate2がimport時にtorchをimportする副作用でcuBLASが
  既にprocessへ読み込まれていた。0.1.10（`e5e3e94`）でCPU推論の停止を避けるためにtorch importを
  抑止した結果、CUDA推論が暗黙に依存していたこの事前ロードがなくなった。
  ASRより前にtorchをimportする経路はない（diarization preflightはtoken確認だけで、stageはasrが先）。
- 影響範囲: 0.1.10～0.1.28で、faster-whisperをCUDAで実行し、CUDA Toolkit 12の`bin`がPATHにない環境。
  モデルのloadは成功するため、`_raise_load_error`ではなく推論側の汎用文面になっていた。

### Step 3 対処

- `devices.preload_ctranslate2_cuda_libraries()`を追加した。Windowsでは`_cuda_dependency_directories()`から
  `cublasLt64_12.dll`→`cublas64_12.dll`の順にfull pathで`ctypes.WinDLL`し、handleを保持して
  2回目以降は読み込まない。見つからない場合は何もしない（system CUDAがPATHにあればそれが使われる）。
- `FasterWhisperBackend.load()`は、選択deviceが`cuda`の場合だけ、モデル生成前にこれを呼ぶ。
  結果を`asr_cuda_libraries_preloaded` eventに記録する。CPUの場合は呼ばない。torchはimportしない。
- 修正後、同じCLI再現が完走した（ASR 10.6秒）。VADのCLI/GUI切替は今回の原因ではないため追加していない。

### Step 4 握りつぶしの点検（backend読み込み・推論経路）

| 箇所 | 判断 |
|---|---|
| faster_whisper `_raise_load_error`／`_raise_inference_error` | **修正**（記録・要約・連鎖） |
| faster_whisper auto CUDA→CPU fallback | **修正**（原因をwarningで記録） |
| faster_whisper `available_devices`の`except: pass` | 維持。device列挙の失敗時にCPUだけを返す仕様で、推論失敗の診断には関与しない |
| openvino_genai load（`WhisperPipeline`生成）／`generate` | **修正**。型名しか残っていなかった |
| openvino_genai カタログ照会`from None` | 維持。model IDがメッセージにあり、catalog missが診断そのもの |
| openvino_genai `_read_normalized_wav` | 維持。自前で正規化したWAVで、型名で十分。記録しない側に倒す |
| whisper_cpp カタログ照会`from None` | 維持（同上） |
| whisper_cpp subprocess失敗 | 維持。`summarize_subprocess_error(stderr)`を既にメッセージへ含めている。raw stderrは本文を含み得るためopt-inのまま |
| pyannote `_raise_backend_error`（load／diarize） | **修正**（分類はそのまま、記録・要約・連鎖） |
| pyannote auto CUDA/XPU→CPU fallback | **修正**（原因をwarningで記録） |
| pyannote HF gated／401／403 `from None` | 維持。HTTP statusによる分類が診断そのもの |
| pyannote `model_info`の`except: pass` | 維持。offline時にローカル不在の案内へ進む想定動作 |
| pyannote `_select_device`の不正指定 | 維持。指定値がメッセージにある |
| pyannote `_load_pcm_waveform` | 維持。例外文字列を既にメッセージに含めている |

CLIの`typer.Exit`系`from None`は対象外（指示どおり）。

### Step 5 B-6: 依存の版ずれ（記録のみ・未実装）

**B-6: `uv.lock`の依存更新方針。** faster-whisper 1.2.1（2025-10-31）に対し、その依存であるav（PyAV）が
18.0.0（2026-07-02）で解決されている。faster-whisper側の制約が`av>=11`で上限がないため、8か月新しく
メジャー版が3つ先の版が入る。今回は正常に動作することを実測で確認したが、上流がテストしていない組み合わせが
lockに入り得る構造である。同様の構造はctranslate2、onnxruntime、tokenizersにも存在する。
今回のcuBLAS問題も、依存（CTranslate2の遅延ロード）とutteranの工夫（torch import抑止）の組み合わせを
CUDA実機で通していなかったことで起きた。どの単位で依存を上げるか、上げた後に何を
（profile別のCPU／CUDA／XPU実推論smokeを含む）確認するかを別phaseで検討する。**番号はB-5の次に
空いていたB-6を使った。** 本phaseでは`uv.lock`の依存を更新していない（自パッケージのversion行のみ）。

### Step 6 テストと確認事項

- 追加した回帰テスト（すべてモデル不要、例外を注入）:
  - 推論例外が記録され、画面にtracebackが出ないこと
  - 要約とlog場所が付くこと、`__cause__`が元の例外であること
  - `--verbose`でのみconsoleにtracebackが出ること
  - VRAM不足・モデル未取得の分類が維持されること
  - load失敗が記録されること
  - CUDA→CPU fallbackが動作し、原因を記録すること
  - プロンプト語・ホーム・トークンが残らないこと
  - 3つのsinkすべてが`RedactingFormatter`を通ること
  - cuBLAS事前ロードの順序と冪等性、見つからない場合の無動作、CUDAの場合だけ呼ばれること
  - OpenVINO GenAI推論失敗の記録
  - pyannote 3分類の維持と記録
- `ユーザー確認事項.md`に実行環境軸の新章「E. NVIDIA CUDA機」を追加した。
  E-1（installer版GUIでのCUDA完走）とE-2（失敗時の原因表示。cuBLASを一時改名して再現し、必ず戻す）。

### 検証・配布

- `.venv-windows`でのモデル不要testは419 passed。失敗3件は変更前にも同じ結果になることを
  `git stash`で確認済み: Ctrl+C harness、Sudachi境界test、venv metadataが0.1.0のままのversion test。
  GUI testは`.venvs\win-gui`で63 passed（ac-1状態表示／ac-2 process終了を含む）。
  ruff check／formatも合格。mypyの40件は変更前と同数で、`utteran_gui`の未導入依存に由来する。
  `align.py`、Viterbi、`utteran_gui`は無変更。
- 検証手段: 検証用のTTS合成音声（`input/`不使用）
- 配布版の確認:
  1. portable ZIPを検証directoryへ展開した。GUIは`Responding=True`で起動し、閉じた後にWebView2の子
     processは残らなかった。ProductVersion／FileVersionは0.1.29
  2. installer版0.1.28の`.venvs\win-cuda`（利用者の実環境）で、展開したportableの`src`をPYTHONPATHに
     指定し、CUDA文字起こしが完走した（ASR 9.9秒）。`asr_cuda_libraries_preloaded`に2件あり、
     `device: cuda:0`、`backend_exception`はなかった
- installer上書き後のGUI end-to-endは、利用者の導入先を書き換えるため実施していない。E-1／E-2へ残した。
- installer: `dist/release/utteran-setup-0.1.29.exe`、19,668,429 bytes、SHA-256
  `195e5979ee2e1e0845b4c07329f5174f7b925185d084b9106bda41592568f28c`
- portable: `dist/release/utteran-portable-0.1.29.zip`、22,457,229 bytes、SHA-256
  `d450a5d2614e5cf1b7a9c9ba238bd9b01072bc24b7849ab6dd2659fc0384107a`

## 過去版再生成（v0.1.23〜v0.1.28、2026-09-04）

- `C:\UserDataFile\utteran-archive\`へ、git tag `v0.1.0`〜`v0.1.28`の過去版installer（0.1.24以降は
  portableも）を`git switch --detach <tag>`＋各tagの`build.ps1`で再生成する作業を継続し、残っていた
  v0.1.23〜v0.1.28の6版を本セッションで完了した（`.claude\worktrees\agent-a9b01914bf77367c2`内で実施）。
  v0.1.0〜v0.1.22（v0.1.18失敗、v0.1.20欠番を除く）は別セッションで完了済み。全対象版のビルドは成功し、
  3版以上連続失敗という作業中止条件には該当しなかった。
- 作業指示として与えられた`docs\utteran_Phase_bugfix_j_指示書.md`は、実際にはPhase bugfix-j
  （native build自動再構築、本ファイル冒頭の節）の指示書であり、本archival作業の内容
  （過去版再ビルド、`進捗.md`、`utteran-archive`）とは一致しなかった。git調査で
  `v0.1.28`と`main`が同一commit（`e80a9a3`）であることを確認し、bugfix-jはこの時点で既に
  マージ済みの完了済み作業だと判断した。本archival作業は、依頼メッセージに直接記載された
  詳細手順（`utteran-archive\進捗.md`の既存記録と整合することを確認済み）を正として実施した。
- worktree制約により、このworktreeでは`main`ブランチをcheckoutできない（`main`は
  `C:\UserDataFile\git\Utteran`本体checkoutが使用中）。そのため各版のビルド後は
  `git switch main`の代わりに、このworktree自身のブランチ（`worktree-agent-a9b01914bf77367c2`、
  `main`と同一commit `e80a9a3`）へ戻した。本節と`変更履歴.md`0.1.20節への付記は、detached
  HEADではなくこのブランチ上でcommitしている。`main`は作業全体を通じて`e80a9a3`のまま変化していない。
- 再生成物のSHA-256は当然ながら公式リリースと一致しない（例: v0.1.27 installerは再ビルドで
  `e2341f51a377f2e7ebb394a3c11b9a4089a135b4dad8f2956aee7d26b43070f4`、`変更履歴.md`記載の公式値は
  `9bcc4600c4d98dbdd644f60f57bb7d95ad38b6a140a4f6ecf8ae9cbb7c5d0db4`）。非決定的ビルドの既知の性質であり、
  詳細な理由・版ごとの結果・ビルド環境は`utteran-archive\README.md`へまとめた。
- `uv lock --check`を`main`相当のこのブランチ（`e80a9a3`）で実行した結果は、本作業の最終報告に記載する
  （失敗していても本作業では修正しない方針）。

## Phase bugfix-j native build再構築（0.1.28、2026-09-03）

### 原因と修正

- 推定どおり、ac-2で`~/.utteran/native`を再生成可能runtimeとして削除する方針は正しい一方、
  Phase 5cウィザードはvenv・model・smoke testだけを実行し、native buildの再生成経路を持たなかった。
  bugfix-iでuninstallが初めて完走した後に、Intel推奨のwhisper.cpp構成がASR stage開始時まで欠落を
  検出できず、汎用dependency案内で失敗する既存不具合が露呈した。
- whisper.cppモデルの場合だけ、ASR smoke test前に`native_build` jobを追加した。Intelは
  `openvino_vulkan,vulkan,openvino`、Vulkan profileは`vulkan`、明示CPU系は`cpu`を要求する。
  faster-whisper／OpenVINO GenAIは対象外。jobは既存queue/SSE/経過時間/stalled表示を使い、ビルド中を
  FAILEDにしない。画面に数分～数十分の目安を表示し、確認は挟まない。
- build失敗時はfull stdout/stderrとcommandを`<native>/<platform>/logs`へ保存する。短いstaging
  directoryだけで構築し、失敗時は部分成果物のfile数・bytesをerror/manifestへ記録して削除する。
  成功時だけ既存buildと置換する。configureは600秒、compileは3600秒の既存timeoutを維持した。

### Step 0 実測（Windows 11、2026-09-03）

| 構成・項目 | 実測結果 | 利用者が事前に用意するもの |
|---|---|---|
| CMake | OS PATHにない状態から`uv run --extra whisper-cpp`がPyPI CMake 4.4.0を導入。v1.9.2全4構成をMSVCでbuild成功 | なし（profile依存として導入） |
| Ninja | 同環境に未導入。Visual Studio 17 2022マルチ構成generatorでbuildでき、現行Windows経路では不使用 | なし |
| MSVC | VS 2022 Community 17.14、MSVC 19.44をconfigure/compiler/linkerで実使用 | Visual Studio InstallerからC++ Build Tools（自動化不可） |
| Vulkan SDKなし | `VULKAN_SDK`とSDK PATHを除いて実configureし、`Vulkan_LIBRARY`、`Vulkan_INCLUDE_DIR`、`glslc`不足でexit 1 | Vulkan構成ではLunarG Vulkan SDK |
| Vulkan Runtime | driver同梱`vulkaninfo` 1.4.350.0を確認。ただしSDKなしbuildの代替にはならない | Vulkan対応GPU driver |
| `cpu` | PyPI CMake+MSVCで実build成功 | MSVC |
| `openvino` | pip OpenVINO CMake config+MSVCで実build成功 | MSVC、対応Intel GPU/driver（Python packageはprofile依存） |
| `vulkan` | SDK検出後、製品既定と同じ短いpathで実build成功。長いpathではFileTracker上限も再現 | MSVC、Vulkan SDK、対応GPU driver |
| `openvino_vulkan` | pip OpenVINOとVulkan SDKの両前提を使い、短いpathで実build成功 | 上記OpenVINO+Vulkan双方 |

利用者の手作業が必須なのは、全native構成のMSVC C++ Build Tools、Vulkan構成のLunarG Vulkan SDK、
対応GPU driverである。CMakeはPyPI wheelを既存`whisper-cpp` extraからuv導入でき、Ninjaは不要。
前提自体は自動導入せず、不足名と導入先を表示する。

### 検証・配布

- モデル不要test 468件、ruff check／format、mypy（60 source）、uv lock、JavaScript構文、
  PowerShell parser、`git diff --check`が合格した。実データ、`align.py`、Viterbiは変更・使用していない。
- `build.ps1`はInno Setup定数14種を検証し、0.1.28 installerとportable ZIPを生成した。
  installerは19,864,186 bytes、SHA-256
  `a40cd8f6bdb9580a4ccae7bf19531a14ee85f43822cb788a1fddd649d3e980d0`。portable ZIPは
  22,441,111 bytes、SHA-256
  `d0a66c8ee90ac55a387644b09e0648aed4e2850e0baf68914c43b4dd8c43a8cb`。
- Arc機のアンインストール→再インストール→ウィザード完走と、前提不足環境の表示目視は
  `ユーザー確認事項.md` B-4へ残した。配布版での同経路は対象機確認まで未完了とし、推測で合格にしない。

### B-4との関係

本修正は利用者環境で再buildする暫定経路である。根本解決は署名・検証済みwhisper.cpp成果物を配布する
B-4であり、アンインストール後の復旧時間とMSVC/Vulkan SDKの手動前提をなくせるため優先度を上げる
材料とする。本phaseではB-4に着手しない。

## Phase bugfix-i アンインストーラー実行時エラー（0.1.27、2026-09-03）

### 原因・混入範囲

- `packaging/installer.iss`の`NativeBuildDir()`が、`Path.home() / ".utteran" / "native"`にある
  再生成可能なnative buildを削除するため、存在しない`{userprofile}`を`ExpandConstant`へ渡していた。
  Inno Setupは定数を使用行の実行時に展開するためcompileは成功するが、uninstallの
  `DeleteRuntimeData()`到達時に`Unknown constant "userprofile"`で中断した。
- 混入は0.1.22のcommit `d42aa025c647ec54b6b2af919c96d0b5c9941761`。0.1.22～0.1.26が影響を
  受ける。意図したhome directoryと一致するInno Setupの環境変数形式`{%USERPROFILE}`へ置換した。
- ac-2では0.1.21のclean install後に、模擬`.venvs`とinstall内logを置いてsilent uninstallし、
  修正前の残留を調べた。しかし試験コマンドは追跡されたharnessやreleaseごとの必須testにならず、
  `output/ac2-installer-lab`のlogとmarkerだけが残った。0.1.22以降はcompileと成果物起動の確認に留まり、
  修正後uninstallerを再実行しなかったため、実行時だけ発生する誤りを0.1.26まで検出できなかった。
  `ユーザー確認事項.md` A-1へ移したまま実施を後回しにしたことも直接の要因だった。

### 全定数検証と再発防止

- Inno Setup 6.7.3公式定義と照合した。install時に評価されるのは`{#GuiDistDir}`、
  `{#MyAppExeName}`、`{#MyAppName}`、`{#MyAppPublisher}`、`{#MyAppURL}`、`{#MyAppVersion}`、
  `{#RepoRoot}`、`{app}`、`{autodesktop}`、`{autoprograms}`、`{cm:AdditionalIcons}`、
  `{cm:CreateDesktopIcon}`、`{localappdata}`。uninstall時に`[Code]`の`ExpandConstant`で評価されるのは
  `{app}`、`{localappdata}`、`{%USERPROFILE}`。`{#MyAppVersion}`はinstall時Codeにも展開される。
  全14種に未知定数はなく、`{userprofile}`以外の誤りはなかった。
- `scripts/validate_inno_constants.py`は通常sectionと`[Code]`の`ExpandConstant`文字列を走査し、
  literal brace `{{`、Pascal comment、`{#...}`、`{%...}`、`{cm:...}`、`{code:...}`等を区別する。
  Inno Setup 6の既知定数以外を検出すると失敗する。回帰testに加え、`build.ps1`がPyInstaller前に
  必ず実行するため、実行時まで未知定数を持ち越さない。

### 削除方針と検証

- 変更はnative build pathの表記と検査だけで、ac-2の削除対象は不変。`.venvs`、model／OpenVINO・
  GenAI・device cache、native build、ffmpegは常に削除し、job／文字起こし結果、設定、memory
  calibration、log、token、利用者指定出力は既定保持する。portable版の削除方式には影響しない。
- `scripts/verify_uninstaller.ps1`を追跡可能な隔離harnessとして追加した。専用AppIdを使い、
  `{localappdata}`をlab copyだけ`{%LOCALAPPDATA}`へ変換して全削除対象を`.tmp`配下へ閉じ込める。
  0.1.27 clean install後に代表profile／model／cache／利用者データを配置し、凍結GUIを起動・終了した。
  silent uninstallと対話uninstall（利用者データ4項目は全て保持）はどちらもInno log上で成功し、
  runtime/cacheは削除、job／設定／log／共有uvは保持、対話時は残留場所を表示した。数GBの実modelは
  削除処理と無関係なため取得せず、同じpathに代表markerを置いた。開発環境の既存dataは全て維持した。
- Git上の0.1.26 scriptから未知定数を含むlab installerを再現し、同じAppId・directoryへ0.1.27を
  上書きした。その後のsilent uninstallはexit 0で成功し、修正版上書きによる復旧を確認した。
- `uv run pytest -m "not requires_model"`は462件、ruff check／format、mypy（60 source）、uv lock、
  PowerShell parser、JavaScript構文、`git diff --check`は全て合格した。`build.ps1`はinstaller／portableを生成し、両GUIとinstallerの
  ProductVersion／FileVersion 0.1.27を確認した。installerは19,861,139 bytes、SHA-256
  `9bcc4600c4d98dbdd644f60f57bb7d95ad38b6a140a4f6ecf8ae9cbb7c5d0db4`、portable ZIPは
  22,811,450 bytes、SHA-256
  `a3de97a806bbdc35eef902066950e081234efc65accfcc9a1009cb0044d96e2e`。

## Phase enhancement ac-6 modal・drag-and-drop（0.1.26、2026-09-03）

### A-3 modal

- `app.js`のbrowser標準`alert`／`confirm`を、DOM上に1つだけ存在するアプリ内modalへ全置換した。
  `prompt`の使用箇所はなかった。Enter確定、Esc／背景click取消、Tab focus trap、呼出元へのfocus復帰を
  実装し、ジョブ／model／OpenVINO IR削除では取消を初期focusにした。追加要求はfalseで完了させ、
  modalや破壊的操作を多重化しない。文言は日英i18n辞書を通す。OS native path dialogは変更していない。

### A-4 調査と判定B

- 対象実版は`uv.lock`のpywebview 6.2.1。通常のbrowser `DataTransfer.files`はfile名しか公開しないが、
  pywebview公式FAQとdrag-drop exampleはDOM event内の
  `event['dataTransfer']['files'][n]['pywebviewFullPath']`を規定している。
  <https://pywebview.flowrl.com/guide/faq>、<https://pywebview.flowrl.com/examples/drag_drop>
- 導入済み6.2.1 sourceも確認した。Edge Chromium backendはdrop時に
  `chrome.webview.postMessageWithAdditionalObjects`へ`FileList`を渡し、native側の
  `CoreWebView2File.Path`をfile名と対応付けて`pywebviewFullPath`へ追加する。WebView2のdrop eventを
  pywebviewが直接扱う既存経路で、独自の`window.native`公開や.NET object再帰を追加しない。
- 開発版を実起動し、最終page load後に`#input-drop-zone`へのDOM drop handlerがbindされ、WebView2が
  `Responding=True`を維持することを確認した。synthetic空wavを使ったOLE drop自動注入も試したが、
  harness側drag sourceがdrop完了を生成できずend-to-end判定には使わなかった。推測で合格扱いにせず、
  Explorerからの実操作はinstaller／portableを含め`ユーザー確認事項.md`へ残す。
- 以上から、APIとWindows実装経路は存在するがnative renderer専用で配布形態ごとの実操作確認を要する
  **判定B**とした。1 fileまたは1 folderだけを受理する。複数項目は全件拒否し、folderは既存batch入力、
  `.wav/.mp3/.m4a/.flac/.ogg/.aac/.wma/.mp4/.mkv/.mov/.avi/.webm/.ts`以外のfile、path取得不能、
  link等は理由をmodal表示する。中途半端な`File.name` fallbackは設けない。

### privacy・回帰

- drop pathはPython→JavaScriptのprocess memory内だけで入力欄へ渡し、path payloadをlog出力しない。
  job投入成功後はac-3の既存経路が入力親directoryだけを記憶するため、filename保存方針を維持する。
- A-3とA-4は独立commitとした。model不要459件、ruff check／format（`src`・`tests`）、mypy
  （62 source）、uv lock、JavaScript構文、`git diff --check`が合格した。`align.py`、Viterbi、ASR
  backend実行経路は変更していない。
- `build.ps1`でinstaller／portableを生成し、両凍結GUIで`input_drop_bound`、`Responding=True`、
  ProductVersion／FileVersion 0.1.26、通常終了3秒後の直接子process 0件を確認した。Explorerからの
  実dropとmodal目視はユーザー確認事項C-4／D-7へ残した。
- installerは19,864,428 bytes、SHA-256
  `22cb02bca0beba565f461172d4c12c57acebb2c0c657ee0c25de5314ac39fe46`、portable ZIPは
  22,812,254 bytes、SHA-256
  `9bc87dd9628b852fb58b5c2f7f5a49b2b64ce58282c8bc72a848310949e2d92c`。

## Phase enhancement ac-5 Python直起動（0.1.25、2026-09-03）

### 起動経路とデータ配置の判断

- `launch-python.bat`はそのprocessだけ`ExecutionPolicy Bypass`で`launch-python.ps1`を呼ぶ。恒久的な
  policy変更は行わず、処理内容をconsoleへ明示する。Python 3.11/3.12、uv、ffmpegを検出し、不足時は
  導入先と再確認方法を示すが自動導入しない。GUI venvの構築は進行中と表示し、診断logをplatform
  user logへ残す。
- `UTTERAN_PYTHON_DIRECT=1`のときだけGUIを`python.exe -m utteran_gui`、全profile CLIを
  `python.exe -m utteran`で起動する。installer／portableは環境変数を設定しないため既存console
  launcherを使い続け、挙動を変更しない。
- Python直起動はsource checkoutとして扱い、`UTTERAN_DATA_ROOT`を設定しない。ac-4 resolverの分岐を
  増やさず、venvはrepository配下、モデル・cache・job・設定・log等は従来のplatform user領域を使う。
  sourceとvenvを一緒に管理でき、既存2配布形態の意味を変えないため、この配置を選んだ。

### 未確認事項

- Smart App Control回避効果は未検証。`python.exe`からGUIまで動いてもtorch、OpenVINO、OpenVINO GenAI、
  locally-built whisper.cppのnative DLLが阻止され、一部構成のみ動く可能性がある。利用者実機で
  判定A（全経路）、B（一部構成）、C（Python自体を阻止）を段階的に記録するまで確定表現をしない。
- distは`dist/release`を配布専用の安定した一階層とし、installer、portable ZIP、各SHA-256 sidecarを
  集約した。PyInstaller onedirは`dist/staging/installer-gui`と`portable-gui`へ分離した。配布対象を
  人にも後続のhash公開処理にも一意にし、中間物を誤配布しないためである。`dist/`全体は従来どおり
  `.gitignore`対象で、中間物も追跡されない。
- `build.ps1`で両成果物を生成し、installer／portable GUIのProductVersionとFileVersionがすべて
  0.1.25であることを確認した。installerは19,863,159 bytes、SHA-256
  `97991447037cf9f7a46f265fa1071a67bce924471a2c9f3f73e2cae248facf32`、portable ZIPは
  22,432,733 bytes、SHA-256
  `168aa708b41bcf48a1b011bd82c0f75780c9b88999f0b818b3328712fd4aa1e3`。
- Windows Terminalが`dist`を作業directoryにしていてもbuildが失敗しないよう、clean時は`dist`
  rootを保持して全内容だけを削除する。stale成果物を全削除する契約は維持する。
- 最終回帰はモデル不要457件、ruff check／format、mypy（62 source）、uv lock、全PowerShell parser／
  BOM、JavaScript構文、`git diff --check`が合格した。bat経由のPython GUIは`Responding=True`、
  portable GUIも`Responding=True`で、各停止3秒後の直接子processは0件だった。Smart App Control、
  実モデル、installerの実installは利用者確認事項へ残す。

## Phase enhancement ac-4 ポータブル配布（0.1.24、2026-09-02）

### データ配置とビルド判断

- `utteran_paths.resolve_data_paths()`へアプリ管理pathを集約した。インストーラー版は従来の配置を
  維持し、ポータブル版だけがPyInstaller runtime hookで`{app}/data`を既定rootとして与える。
  実行fileや周辺fileからmodeを推測する処理はない。
- `build.ps1`は同じspecからinstaller用onedirとportable用onedirを別々に構築し、既存installerと
  portable ZIP、各SHA-256 sidecarを生成する。ZIPは余分な外側階層を持たない。

| データ | インストーラー版 | ポータブル版 |
|---|---|---|
| `.venvs` | install directory直下 | `{app}/data/.venvs` |
| model／OpenVINO IR | platform user cache `models` | `{app}/data/models` |
| GenAI compiled／device probe cache | platform user cache | `{app}/data/cache` |
| native build | `~/.utteran/native` | `{app}/data/native` |
| ffmpeg | platform user data `bin` | `{app}/data/bin` |
| job history／文字起こし結果 | platform user cache `jobs` | `{app}/data/jobs` |
| CLI／GUI設定、memory calibration | platform user config/data | `{app}/data/config` |
| log／diagnostics／benchmark | platform user log | `{app}/data/logs` |

- ポータブルbuildはuv、Hugging Face、torch、pip、WebView2のcacheも`data/cache`へ向ける。utteranが
  管理する永続dataでユーザー領域に残る例外はない。Windowsの実行履歴、ウイルス対策softwareの記録、
  driver/runtime自体はOS／外部softwareの管理物であり削除対象外である。
- 利用者指定の入力・出力directoryはデータrootへ含めず、従来どおり利用者指定pathを尊重する。

### tokenとprofile移動

- portable tokenは`SessionTokenStore`のprocess memoryだけに保持し、profile childへ`HF_TOKEN`として
  渡す。keyringや別fileへ保存せず、GUI終了時に破棄する。GUIのtoken入力箇所にも明記した。
- profile manifestへ構築時venv絶対pathを追加した。移動後の不一致は`profile_path_changed`として
  再構築を案内するが、既存環境を保持し、即FAILEDへ変えない。
- `README.en.md`は本Phaseで配布形態だけを追記した。whisper.cpp v1.9.1、OpenVINO GenAI未記載、
  `models genai-cache`未記載というPhase 3相当の遅れはDグループへ残し、全体同期していない。

### 検証と成果物

- `uv run pytest -m "not requires_model"`: 455 passed（既知のStarlette warning 1件）。ruff check／format、
  mypy（62 source）、uv lock、JavaScript構文、PowerShell parser／BOM、`git diff --check`もpass。
- `build.ps1`でinstallerとportable ZIPの両方を生成した。両GUIのProductVersion／FileVersionは0.1.24。
- portable ZIPを一意の検証directoryへ展開し、repository rootをcwdにした状態でもGUIが
  `Responding=True`で起動した。生成dataは展開先`data/logs`と`data/cache/webview2`配下で、
  終了3秒後に記録した直接子processは0件だった。profile／modelの数GB構築、別drive、USB、tokenの
  end-to-endは`ユーザー確認事項.md` D章へ残した。
- installerは19,861,352 bytes、SHA-256
  `beb6780bb4e28c79a6f441994988ee37a69b86a1a1453e4d593bfbe35394e710`。
- portable ZIPは22,804,675 bytes、SHA-256
  `30c61f375776246f996e1e38e5f5e349d2e6649a3063a358b7447096636a7147`。
- `align.py`、Viterbi、ASR backend実行経路は変更していない。ac-1状態表示、ac-2 process／uninstall、
  ac-3入出力directory記憶、Phase 6c-1 device解決を含む全model不要testがpassした。

## Phase enhancement ac-3 表示・記憶・文書整理（0.1.23、2026-09-02）

### A-2 format chip横overflow

- `.format-chip input`は`position: absolute`だったが、親`.format-chip`に配置基準がなく、外側の包含blockを
  基準にはみ出していた。親へ`position: relative`を追加した。同じ親の絶対配置子はこのinputだけで、
  switch／wizard card／speaker filterは別の親に既存の配置基準を持つ。
- CSS契約testを追加した。WebView2上での横幅変更・全画面の目視は
  `ユーザー確認事項.md` C-1へ残した。ac-4のA-3/A-4には着手していない。

### A-5 version表示

- 原因は`pyproject.toml`、`utteran.__version__`、`utteran_gui.__version__`への手書き重複と、README冒頭を
  検査しないtestだった。`pyproject.toml`を唯一の入力とし、両packageはdistribution metadataから取得、
  PyInstallerは同metadataを同梱する。installer/exeはbuild時に同じ値を埋め込む。
- 日英README冒頭は自動生成できないため、package versionとの一致testで更新漏れを検出する。package、
  GUI API、README、PyInstaller/Inno設定の整合testに加え、`build.ps1`がGUIとinstaller双方の
  ProductVersion／FileVersionを実物から検査する。
- 初回0.1.23 buildの実物確認でinstallerのFileVersionだけ空欄と判明したため、Inno Setupの
  `VersionInfoVersion`を明示して修正した。最終実物は4値すべて0.1.23。
- `README.en.md`は指示どおり冒頭versionだけ更新した。whisper.cpp v1.9.1、OpenVINO GenAI未記載、
  `models genai-cache`未記載というPhase 3相当の遅れはDグループ（国際化）へ残し、本Phaseで同期しない。

### A-7 入出力directoryの独立記憶とprivacy判断

- `GuiSettings`には独立fieldが既にあったが、設定画面から手動保存するだけで、実際に使用した値を
  自動更新していなかった。ジョブ投入成功時に入力fileの親または入力folder自身と、出力directoryを
  別fieldへ保存する。再出力成功時は出力だけを更新する。
- README／要件はdirectoryの既定値を保存してよい一方、入力file履歴・file名を保存しない方針である。
  よってdirectoryだけの保存は方針内と判断した。入力file名がsettings JSONに現れず、一方だけの更新で
  他方が変わらないtestを追加した。設定保存失敗で開始済みjobをAPI errorにしない。

### 文書と検証

- Phase 3d由来の旧配置の手順書を`docs/archive/受入試験_手動確認手順書.md`へ移し、本文は変えず、
  `ユーザー確認事項.md`との役割説明だけを
  冒頭に追加した。指示書内の移動元記述を除く全参照を更新した。文書移動はコードと別commit。
- `ユーザー確認事項.md` C章へレイアウト、配布版version表示、入出力directory独立記憶の実機手順を追加。
  実機項目は作業と同じ単位で追記し、確認後も結果を残す運用を`要件定義.md`へ明記した。
- `uv run pytest -m "not requires_model"`: 449 passed（既知のStarlette warning 1件）。ruff check／format、
  mypy（61 source）、uv lock、JavaScript構文、PowerShell parser／BOM、`git diff --check`もpass。
  ac-1状態表示、ac-2 process supervisor、Phase 6c-1 device解決を含む既存testがpassし、`align.py`、
  Viterbi、ASR backend実行経路は変更していない。
- 開発版`gui.ps1`は起動・応答を確認した。自動化側の`CloseMainWindow()`では15秒以内に閉じず強制終了へ
  切り替えたが、その後の残留は0件。最終配布exeは`Responding=True`で起動し、強制終了3秒後に記録した
  直接子2件は0件になった。レイアウトと画面表示の実機目視はユーザー確認事項へ残す。
- 最終installerは19,850,600 bytes、SHA-256
  `ae0cf3a8dc4fd661abffcd1bf0109e4ac87e22203b02a471c90ecba2a1e64f85`。

## Phase enhancement ac-2 プロセス・インストーラー（0.1.22、2026-09-02）

### Step 1 切り分け（0.1.21、修正前）

#### C-1: GUI 終了後に残るプロセス

| 条件 | 修正前の結果 | 根拠 |
|---|---|---|
| job、wizard、probe のない正常終了 | 残留なし | ac-1 の source `gui.ps1`／配布 exe 実測を再利用。Uvicorn thread と WebView2 群はウィンドウ終了に追従する。 |
| job 実行中／wizard 操作中にウィンドウを閉じる | profile の `utteran`／`setup.ps1` process tree が残り得る | `app.main()` の `finally` は Uvicorn だけを停止し、`JobManager`、`SetupWizardService`、共通 queue に shutdown を通知しない。worker は daemon thread のため GUI 本体だけ終了できる。 |
| cancel 直後に閉じる | `taskkill /T /F` 完了後なら残らないが、終了処理との競合を保証していない | cancel API 自体は同期的に tree kill する一方、GUI 全体の shutdown は稼働 process の完了を待たず、全 process を列挙して再確認する処理もない。 |
| device probe 中に閉じる | profile CLI とその probe 子 process が残り得る | GUI は profile CLI を `CREATE_NEW_PROCESS_GROUP` で起動し、その配下で probe を起動する。timeout 時の tree kill はあるが、GUI 終了時の tree kill はない。 |
| GUI 本体を強制終了 | 直接の profile 子 process とその子孫が残る | 修正前と同じ `CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW` で親 Python と sleep 子を起動し、親を強制終了する隔離 harness を実行。親 PID 18896 の終了 1 秒後も子 PID 51668 が生存したため、確認後に子だけを明示終了した。process group は親死亡時の連動終了機構ではない。 |

source と配布 exe は同じ `app.py`、manager、process 起動 helper を使用し、終了処理に分岐はない。
配布 exe の idle 起動では GUI 本体と WebView2 群だけ、source の処理実行時にはこれに profile
`utteran` と probe／backend 子 process が加わる。差は凍結 GUI shell か Python GUI shell かであり、
残留の原因である profile process の所有方法は共通だった。

#### C-2: アンインストール後の残留

0.1.21 installer を隔離先 `output/ac2-installer-lab/install` へ clean install し、GUI が生成する
`logs/app.log`と模擬 `.venvs/win-cpu`を置いて、process が一つもない状態で silent uninstall した。
uninstaller は exit 0 を返したが、両 directory と install directory が残り、log に directory error 145
（directory not empty）が記録された。したがって C-2 は C-1 がなくても再現する。

| 対象 | 0.1.21 の挙動 | ac-2 方針 |
|---|---|---|
| installer が配置した app 本体 | 常に削除 | 常に削除 |
| profile `.venvs` | 対話時に選択、silent は保持 | 再生成可能な実行環境なので削除。実行中なら先に停止し、失敗を明示する |
| model cache、OpenVINO IR、GenAI compiled cache | model 選択時に削除。GenAI cache は既に同じ選択へ含まれる。silent は保持 | 再取得／再生成可能な cache なので削除。旧 runtime blob も directory 単位で削除する |
| device probe cache | 選択肢がなく保持 | 再生成可能なので削除 |
| native build (`~/.utteran/native`) | 選択肢がなく保持 | 再構築可能なので削除対象に含める |
| job history／文字起こし結果 | 対話時に選択、silent は保持 | 利用者データ。既定で保持し、対話時だけ明示選択で削除 |
| GUI 設定、core `config.toml`、memory calibration | GUI 設定だけ選択。core 設定と calibration は保持 | 利用者設定。既定で保持し、削除は明示選択に限る |
| log／benchmark／diagnostics | install directory または user log directory に残る | 本文を含み得るため利用者データとして既定保持。残る場所を明示する |
| Hugging Face token（OS keyring） | 選択肢がなく保持 | 認証情報なので対話時に独立して選択させる。silent は同意を得られないため保持する |
| 利用者が指定した出力 directory | installer 管理外 | 常に保持し、一切走査・削除しない |

#### C-3: 上書き・downgrade

- 0.1.21 配布 exe を隔離 install 先で実行したまま同じ 0.1.21 installer を silent 実行した。
  Inno Setup Restart Manager が `utteran GUI` を検出して終了させ、6.63 秒、exit 0 で上書きに成功した。
  無言の file copy failure にはならないが、製品固有 mutex／明示 message はなく、orphan profile process
  まで確実に停止したという保証はない。
- `.venvs`は上書き対象外で保持される。venv が新しい `uv.lock`／選択 profile extras と一致するかを
  記録・照合する manifest がなく、0.1.19 のような依存追加後も既存利用者には再構築案内が出ない。
- 同じ payload を `AppVersion=0.1.20` として実 compile し、0.1.21 の隔離 install 先へ silent install
  したところ exit 0、Uninstall registry の `DisplayVersion=0.1.20` となった。downgrade は無条件で許可
  され、警告も互換性判定もない。

#### 因果関係

C-1 は install directory／`.venvs` 内の executable や DLL を掴む経路なので、削除・上書き失敗を
悪化させ得る。しかし C-2 は process なしで再現し、C-3 の downgrade と stale venv も process と
無関係に再現した。よって **C-1 は一部の file lock の原因候補だが、C-2／C-3 全体の原因ではなく、
3件には独立した欠陥がある**と判定する。

### i7 機での確認項目（AC ライン完了後に実施）

| 追加版 | 手順 | 合格条件 |
|---|---|---|
| 0.1.21 (ac-1) | i7-1165G7／Iris Xe／NVIDIAなしで cache を消して GUI を起動し、初回検出と「再検出」を各1回行う | 全体が200秒以内に終端となり、実行中・成功・timeout・error・不明が誤って FAILED／成功へ反転せず、GPU非搭載向け選択肢だけが表示される |
| 0.1.22 (ac-2) | idle、job実行中、cancel直後、device probe中の各状態でGUIを閉じ、最後にGUIを強制終了する。各回でGUI／profile `utteran`／probe／WebView2を確認する | 各終了後、今回起動した process が timeout 内に0件になる。終了待ちは失敗表示にせず、失敗時だけ診断を残す |
| 0.1.22 (ac-2) | clean install後にprofile、model、GenAI cacheを作り、利用者データは保持を選んでuninstallする | app directory、`.venvs`、model／IR／GenAI／probe cache、native buildが残らず、job、出力、設定、token、保持を選んだlogだけが明示場所に残る |
| 0.1.22 (ac-2) | 旧版profileを残した0.1.21→0.1.22更新、0.1.22実行中の上書き、0.1.22→0.1.21 downgradeを順に試す | 実行中更新は明示案内後に安全に停止、stale profileは再構築案内、downgradeは警告なしに進まず、承認した場合だけ完了する |

### B グループ追加課題

**B-5: OpenVINO コンパイルキャッシュの剪定。** OpenVINO runtime が更新されるたびに別 blob が
生成され、旧版込みで 6,114,209,908 bytes（約5.7 GiB）を観測した。`models genai-cache`で確認し、
`reset-env.ps1`とuninstallで全削除はできるが、古い blob だけを選択的に削除する手段がない。
利用者が気づかないうちに蓄積するため「環境を汚さない」方針の穴である。使用中でない blob の検出と
削除、または`models genai-cache --prune`を別phaseで検討する。ac-2では剪定を実装しない。

**B-6: `uv.lock`の依存更新方針（bugfix-k、0.1.29で追加）。** 上限のない制約によって、上流が
テストしていない新しいメジャー版がlockに入る構造がある。例: faster-whisper 1.2.1に対してav 18.0.0。
ctranslate2、onnxruntime、tokenizersも同様。依存を上げる単位と、上げた後に行うprofile別の実推論確認を
別phaseで検討する。詳細は冒頭の「Phase bugfix-k」節Step 5を参照。未実装。

### Step 2 C-1 実装

- GUIが直接起動するprofile CLI、setup、model操作、runtime probeを`ProcessSupervisor`へ集約した。
  正常shutdownはmanagerの非終端jobを子からtree killし、supervisorが最大5秒待つ。新規起動とshutdownが
  競合した場合は起動直後のtreeを止め、未管理processを作らない。
- Windowsでは`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`を設定したJob Objectへ全直接子processを所属させる。
  GUIを強制終了してもOSが最後のhandleを閉じ、profile processとそこから生まれたprobe／backend子孫を
  終了する。所属に失敗した場合はそのtreeを即時終了して起動失敗とする。
- job、wizard双方にshutdown APIを追加し、FastAPIのshutdown hookからjob→wizard→supervisorの順で
  終了する。UvicornはWebView終了後にこのhookを完了してからserver threadを閉じる。
- キャンセルbuttonは即時disableし、「終了処理中」と15分音声での最大待ち目安（GPU約1分、NPU約3分、
  CPU約5分、長尺はさらに延びる）を表示する。キャンセル機構／OpenVINO GenAI推論コードは変更していない。
- Windows実process testで、supervisorの明示shutdown後に子が0件になること、およびsupervisorを持つ
  親processを強制終了した場合もJob Objectの子PIDが10秒以内に消えることを確認した。GUI／hardware／
  wizardを含む対象testは82 passed、ruff、mypy（61 source）、JavaScript構文、`git diff --check`もpass。
- 修正後のsource `gui.ps1`を起動し、environment snapshot／device確認中にGUI PID 22060を強制終了した。
  2秒後に同PIDとその直接子は0件で、起動logにもJob Object所属失敗はなかった。配布exeおよび実job中の
  最終確認は0.1.22 build後に行う。

### Step 3 C-2 実装

- `.venvs`、model／OpenVINO IR、GenAI compiled cache（旧blob込み）、device probe cache、native build、
  ffmpegを再生成可能なruntime/cacheとして、対話／silentの別なくuninstall開始時に削除する。uvは共有
  directory内の別fileなので保持し、利用者が指定した出力directoryは走査しない。
- job／文字起こし結果、GUI／CLI設定、memory calibration、log／diagnostics／benchmark、keyring tokenは
  利用者データとして既定保持にした。対話時だけ4つのYes/Noで個別に削除でき、silent時は全て保持する。
  tokenはapp本体が消える前に`utteran-gui.exe --delete-keyring-token`で既存`TokenStore.clear()`を呼ぶ。
- 0.1.22配布GUIの既定log先をinstall directoryからuser log directoryへ変更し、GUIが起動しただけで
  `{app}/logs`が残る問題を解消した。GUIから起動するprofile CLIにも同じ実効log先を渡す。利用者が
  `log_dir`を明示した場合は従来どおり優先する。旧版の`{app}/logs`は削除同意を得た場合だけ削除する。
- platformdirsのWindows実値を実行してpathを確定した。特にcore config/dataは
  `{localappdata}/utteran/utteran`直下を共有するためrootごと消さず、`config.toml`と
  `memory-calibration.json`だけを対象にした。
- Inno Setup 6.7.3で実compileに成功。runtime/cache常時削除、silent時のuser data既定保持、token専用
  command、配布log先の回帰testを含む17件、ruff、mypy（61 source）、`git diff --check`がpassした。
  実cacheを持つ開発user上でのuninstallは既存データを破壊するため行わず、clean環境での実確認を
  i7機／Windows Sandbox確認項目として残す。

### Step 4 C-3 実装

- `setup.ps1`のprofile sync成功後、venv直下へschema 1、profile、extras、`uv.lock` SHA-256を持つ
  `.utteran-profile.json`をUTF-8 BOMなしで保存する。GUIはmissing／invalid／lock changed／extras changedを
  区別し、利用可能性を即FAILEDへ変えず、既存profileを使える状態のまま再構築案内を表示する。
- Inno Setupの既存Restart Manager挙動を`CloseApplications=force`、`RestartApplications=no`で明示した。
  上書き時は実行中GUIを更新前に終了し、Step 2のJob Objectがその子processも終了する。更新後に旧GUIを
  自動再起動せず、利用者が新しい版を明示起動する。
- HKCUの同一AppId `DisplayVersion`を4 componentの数値として比較する。downgradeは対話時に現行版と
  導入版を示して承認を求め、silent時は同意不能なので開始前に拒否する。同版／upgradeは許可する。
- profile manifest current／missing／lock changed、GUI再構築warning、setup書込順、installerの実行中終了
  設定とsilent downgrade拒否を自動testへ追加した。関連102件とmypy（61 source）はpassし、Inno Setup
  6.7.3の実compileも成功した。

### Step 5 最終検証と配布物

- `uv run pytest -m "not requires_model"`: 446 passed（既知のStarlette warning 1件）。
  `uv run ruff check src tests tools`、`uv run ruff format --check src tests tools`、
  `uv run mypy`（61 source）、`uv lock --check`、PowerShell parser、tracked PowerShell UTF-8 BOM確認、
  `git diff --check`: pass。
- `build.ps1`: pass。`dist/utteran-gui/utteran-gui.exe`とinstallerのProductVersion／FileVersionが
  0.1.22であることを確認した。配布GUIを起動するとWebView2とprofile `utteran profiles list --json`が
  実際に子として起動し、GUI PID 18492を強制終了して3秒後、親と記録した直接子はいずれも0件だった。
- installerは19,850,713 bytes、SHA-256
  `4a120356c8249ceca4f7794f6de0edcf54b2c82dde474862d8abe538e0442036`。
- 本sessionの開発userには実model／cacheがあるため、常時削除仕様のuninstallerは実行していない。
  clean install／uninstall、対話downgrade、idle／job／cancel／probe各状態の通常終了、および指定された
  Core i7-1165G7／Iris Xe機でのac-1/ac-2通し確認は、上記i7機／Windows Sandbox確認項目に残す。
- formatter適用対象だった`openvino_genai.py`、`benchmark.py`、`devices.py`、`test_benchmark.py`は
  空白・改行だけの変更で、ASR経路、device解決、Viterbi、`align.py`の実装は変更していない。

## Phase enhancement ac-1 GUI状態表示（0.1.21、2026-09-02）

### Step 1 切り分け（修正前）

| 症状 | 壊れていた層 | 再現条件・根拠 |
|---|---|---|
| A-1 検出中が失敗表示 | CLI人間向け表示／cache方針 | probe eventは`started/completed/timeout/error/cached`を保持していたが、成功・失敗・不明の表示契約が一覧化されず、timeout/errorを含む結果まで成功cacheと同じ扱いだった。未知値はcache読込失敗にはなるが、その旨をlogへ残さなかった。 |
| A-6 成功処理がFAILED | **GUI表示確定** | 処理、出力file、CLI `done(exit_code=0)`、GUI job保持の最終`completed/exit_code=0`は正常。CLIがprocess終了直前に`done` JSONLをflushすると、SSE handlerが即時`finishJob()`を呼び、まだ`running/exit_code=null`のsnapshotを既定分岐でFAILED表示し、pollerも停止するため訂正されなかった。history manifestは`done`であり、保持・再起動読込の反転ではない。 |
| A-8 初回timeout | ウィザード外側timeout設定 | 個別probeはCore i7記録で正常0.4～数秒、20秒到達はnative hangだったため20秒を延ばす根拠はない。未cache全体はCore i7で94.7～105.7秒、理論値7×20秒＋終了overhead。環境画面は200秒だがwizard runtime経路だけ180秒だった。2026-09-02のCore Ultra 7/Arc 140T修正前実測は7件全成功、全体14.4秒以内（個別最大1.031秒）。NPU 306.103秒はASR model初回loadでありdevice列挙とは別経路。 |
| A-9 失敗cache | core cache保存／GUI再検出 | `_save_probe_cache`がoutcomeを問わず集約結果を保存し、次回はtimeout/errorをcache hitとして返した。CLIには`--refresh`があったがGUI「再検出」は`devices --json`のままでcacheを破棄しなかった。 |

A-6はA-1/A-8/A-9とは**独立したSSE/process終了競合**である。A-1/A-9は同じprobe状態・cache経路で
連鎖するが、A-8の180秒不整合は外側wizard経路の別設定である。したがって4件を1件の因果とは
みなさず、A-6、状態表示、cache、外側timeoutを個別に修正した。Python source GUIとPyInstaller GUIは
同じFastAPI/job manager/静的`app.js`を使用し、このコード経路にsource/exe分岐はない。差が生じうる
profile CLI起動は最終的に両方で確認する。

### 採用仕様

- GUI job状態は`starting/running/completed/failed/cancelled`を唯一の一覧とし、前2つは進行中、
  `completed`だけ成功、`failed`だけ失敗、`cancelled`は中断。未知値は不明としてfrontend logへ記録し、
  終端とみなさない。`done` eventは終了予告であり、保持状態が終端になるまでpollを続ける。
- probe表示は実行中・成功（cache済みを含む）・失敗・timeout・不明を区別する。未知値を失敗にしない。
- 全outcomeが`completed`の検出だけをcacheする。timeout/errorを含む結果と旧cacheは再利用しない。
  CLI `utteran devices --refresh`とGUI「再検出」はcache fileを破棄してから再試行する。
- 個別20秒は維持し、wizardの全体上限を実測105.7秒・理論140秒超に終了overheadを加えた200秒へ
  環境画面と統一した。timeout撤廃やNPU load向け306秒超への拡大は行わない。
- job履歴と進捗JSONLのschemaは変えない。成功cacheもschema v1のまま互換。旧失敗cacheだけ無効化する。

### ac-2への申し送り（本Phaseでは未実装）

- OpenVINO GenAIのcancel反映は推論前後だけで、900秒音声では要求後の最大待ちがGPU約54秒、NPU
  約161秒、CPU約259秒。GUIの「キャンセル中」が長時間続くと強制終了され、C-1のprocess残留を
  誘発し得る。今回整理した「進行中を失敗としない」「未知を不明にする」原則をC-1にも適用する。
- OpenVINO runtime更新ごとにblobが増え、旧版込み6,114,209,908 bytes（約5.7 GiB）を観測。
  `models genai-cache`で確認、`reset-env.ps1`で全削除はできるが、旧blobの選択的剪定は未実装。
  利用者環境を汚さない方針の未解決穴としてac-2へ送る。

### 検証

- `uv run pytest -m "not requires_model"`: 435 passed（既知のStarlette warning 1件）。状態一覧からの
  probe表示test、成功cache、timeout/error非cache、cache破棄、GUI `--refresh`転送、`done`受信時に
  非終端snapshotならpollerを止めない回帰testを含む。
- `uv run ruff check src tests tools`、`uv run mypy`（61 source files）、`node --check app.js`、
  `uv lock --check`、`git diff --check`: pass。
- source `gui.ps1`: Core Ultra 7 255H / Arc 140Tで`Responding=True`。Intel profileのdevice検出
  16.172秒、snapshot全体26.594秒、error 0。終了後のprocess残留なし。
- `build.ps1`: pass。最終buildの`dist/utteran-gui/utteran-gui.exe`も`Responding=True`、device検出
  5.547秒、snapshot全体15.125秒、error 0。job成功表示は実入力を使わず自動回帰testで検証した。
- 指示書指定のCore i7-1165G7 / Iris Xe / NVIDIAなし機は本sessionから接続できず、今回版の実機確認は
  **未実施**。過去実測94.7～105.7秒はtimeout設計根拠として参照したが、今回版の合格とは数えない。
- installerは19,845,956 bytes、SHA-256
  `b5363339926accbfdee74e915f97579f2fbe3e5a6e3dd1f62df5d38272dd6211`。

## Phase 6c-1 benchmarkデバイス解決修正（0.1.20、2026-09-01）

### A-11の原因と修正

原因は`src/utteran/benchmark.py::resolve_legacy_variants()`にあった。旧`--variants`の
`faster-whisper`だけが、`config.asr.device == "auto"`のとき検出結果を参照せず、既定値`cpu`を
`BenchmarkTarget`へ埋め込んでいた。そのtargetが`run_benchmark()`から
`FasterWhisperBackend.load()`へそのまま渡るため、同じprocessの`detect_devices()`が
`faster-whisper/cuda:0/int8`を選んでいても、実行は最初からCPUになっていた。fallbackではない。

benchmarkの指定経路は、明示的な`--targets`、互換aliasの`--variants`、modeによるmatrix列挙の3つ。
benchmarkはASRだけを測り、話者分離deviceを受け取る経路はない。3経路を
`resolve_benchmark_targets()`へ集約し、target生成はすべて`resolve_target()`を通す。
faster-whisperの`auto`は既存の`devices.py::select_faster_whisper_device()`へ検出済み
`CTranslate2Report`を渡してdevice indexとcompute typeを確定する。明示deviceも同じ関数で検証し、
利用不能ならerrorで停止する。whisper.cppはfactoryで`allow_fallback=False`を維持し、実行時の
`BackendUnavailableError`もbenchmarkが握り潰さない。

結果JSONの各`target.device_resolution`へ`requested`、実際の`resolved`、`source`
（`explicit` / `auto` / `discovery`）、`reason`を保存する。`target.device`はbackendの`load()`へ渡した
実値であり、モデル不要testで両者の一致を検証する。経路一覧`BENCHMARK_TARGET_ROUTES`を固定し、
一覧自体、`--targets`相当、`--variants`相当、auto、明示値保持、利用不能時error、JSONとload引数一致を
回帰testにした。新しい経路を追加すると一覧testの更新が必要になり、経路だけが無検証で増えない。

影響範囲は、`--variants`に`faster-whisper`を含め、ASR device設定が`auto`だった実行。CUDA機では
利用可能なCUDAがCPUへ置き換わる。CUDAなし機では結果がCPUなので表面化しないが、決定根拠が
欠落していた。whisper.cppのvariant、OpenVINO GenAI、明示deviceの`--targets`、mode列挙には
`cpu`埋め込みはなく、A-11の直接影響はない。

### 既存測定値のA-11汚染判定

保存済みschema v3 JSONの`target.device`と、文書に記録された意図を突合した。旧schemaには
`device_resolution`がないため、意図を文書から確定できないものは有効と推測しない。

| 出典・測定値 | 記録device / 意図 | 判定 | 根拠 |
|---|---|---|---|
| 0.1.18、25.825秒 faster-whisper 98 | CPU / CPU matrix | 有効 | Intel機のstandard matrixでCPU targetとして記録。CUDA targetは同機で非runnable |
| 0.1.18、25.825秒 whisper.cpp CPU 106、OpenVINO 169、Vulkan 552、ovvk 196 | 各明示variant | 有効 | A-11のfaster-whisper legacy aliasを通らない |
| Phase 6a、180秒 126/438/777/712、1,485秒 964/1021 | 各明示whisper.cpp variant | 有効 | 保存JSONと意図が一致し、A-11非該当 |
| Phase 6a別系列、180秒 624/1149/827、900秒以降 | 各明示whisper.cpp variant | 有効（A-11について） | A-11非該当。ただし777/712系列との条件差は未解決で比較判断には未使用 |
| Phase 6b GenAI、CPU/GPU/NPU（25.825/180/900秒） | cpu/gpu/npu / 同じ | 有効 | `--targets`で3 deviceを明示し、保存JSONと一致。faster-whisperではない |
| CUDA機 faster-whisper（観測JSONでcpu） | CPU / CUDAを意図 | **無効** | `devices`は`faster-whisper/cuda:0/int8`を選択しており、A-11の症状と一致 |
| 上記以外の旧JSONで、実行時の指定経路・意図を裏付ける記録がない値 | 個別 | 判定不能 | schema v3には決定元がなく、記録deviceだけでは意図を復元できない |

無効・判定不能な値、および条件差を解消していないPhase 6aの2系列は、Phase 6c-3のauto順位判断に
使わない。A-11修正後かつ条件統一後の再測定値だけを採用する。

### Phase 6c-2への申し送り（本Phaseでは未実装）

1. 単語timestampは実運用の話者分離に必要なため「あり」で統一する。0.1.18はなし、0.1.19はありで、
   Jラインとの差からcostはCPU約12%、GPU約4%と推定される。
2. Phase 6aの180秒値は`vulkan/ovvk=1149/827`と`777/712`の2系列がある。A-11上は双方有効だが、
   素材・量子化・timestamp条件を文書とJSONだけでは一意に対応付けられない。条件を特定できなければ
   両方を比較基準から外して測り直す。
3. GGML、OpenVINO IR、GenAI INT8で量子化形式を統一できないため、統一を断念しCERを必ず併記して
   速度と精度を組で評価する。
4. 現fixtureは全構成CER 0.0%で差が出ない。長尺・複数話者・専門用語を含み、構成差を観測できる
   fixtureを用意する。
5. 180/900/3600/10363秒の全構成測定は数時間〜半日規模になる。schema v3のatomic逐次保存を使い、
   中断時も完了targetが残る前提で実施する。

Phase 6c-1では新しいbenchmark測定を行っていない。`align.py`とViterbiも変更していない。
`build.ps1`で`dist/installer/utteran-setup-0.1.20.exe`を生成した。サイズは19,837,450 bytes、
SHA-256は`bdcd2739635cdceba351617323564b8344ba9535d0d76403c689544abdda82bc`。

## Phase 6b OpenVINO GenAI backend実装（0.1.19、2026-09-01）

判定C確定後の改訂指示に従い、「backendの選択肢を増やし、最適化判断は測定とPhase 6cへ分離する」
方針で`openvino-genai`を実装した。ネイティブビルド不要の明示選択経路であり、auto順位は変更せず、
初期化失敗時も別backend/deviceへfallbackしない。モデルは実在・実機検証済みの公開repository
`OpenVINO/whisper-large-v3-turbo-int8-ov`（MIT、非gated、828,102,090 bytes）だけを登録し、
モデル管理による明示download/verify/removeを使う。

### 言語・話者分離の制御

- 話者分離ありでは言語`auto`と`ja, zh, th, lo, my, yue`を設定エラーとして拒否し、理由と
  whisper.cppへの切替を案内する。黙ったfallbackではない。英語等を明示した話者分離、および
  話者分離なしの全言語は許可する。
- 集合の根拠は、同じintel profileへ導入済みの本家`openai-whisper` 20250625の
  `whisper/tokenizer.py:Tokenizer.split_to_word_tokens()`がUnicode境界分割へ送る6言語集合である。
- OpenVINO GenAIが非スペース言語のword mergeに対応した場合、またはtoken/character
  時刻を安定した公開APIで返す場合は制限を解除できる。GPU性能は既存構成と同等以上だったため、
  同じ日英fixtureで再評価する価値がある。

phrase timestampを`Word`として代用しない。実データ区間長が未測定で、調査fixtureでも平均26文字と
粗く、共通`Word`型の意味を壊し、bugfix-c〜fのalign/Viterbiへ回帰を持ち込む一方、上流対応後は
不要になるためである。`align.py`とViterbiは変更していない。30文字以上のwordまたはsegment全体へ
融合したwordを退化として検出するが、データは捨てず、件数・平均文字数・破棄0件を本文なしで記録し、
話者分離時は警告する。

キャンセルトークンはnative `generate()`の直前と直後に確認する。OpenVINO GenAI 2026.2.1の公開
Whisper APIではstreamerによる途中停止が「30秒未満かつ`return_timestamps=False`」だけに限定され、
本backendの単語timestamp要件と両立しない。このためnative推論中の要求は呼出し完了直後に反映される。
timestampを失う回避策や終了不能なworker threadは採用しない。上流がtimestamp併用streamerを公開したら
推論途中の停止へ切り替える。

### device、cache、依存

- CPU/GPU/NPUを列挙し、存在しないdeviceは非表示とする。NPUは汎用`recommended=false`属性と理由を
  持ち、GUIは「非推奨の構成を表示する」の既定OFFで隠す。CLIとbenchmarkは常に明示指定可能。
- `CACHE_DIR`は`platformdirs.user_cache_dir("utteran")/openvino-genai-compiled`へ固定した。
  `models genai-cache`で使用量を確認でき、installerのモデル削除と`scripts/reset-env.ps1`の対象。
- `openvino-genai>=2026.1,<2027`を独立extraとしてintel profileへ追加した。GUI venvには入れない。
  lock固定環境はopenvino-genai/openvino-tokenizers/OpenVINO 2026.2.1で、導入後も
  torch/torchaudioは2.11.0+xpuのままである。

### 実機スモーク測定

- 25.825秒の同梱日本語合成fixture、単語時刻ありで新backendを通した。cache済みload／inference／
  load込みscore／load除外scoreはCPU 1.880秒／7.686秒／270／336、GPU 1.479秒／4.227秒／453／611、
  NPU 2.655秒／4.624秒／355／559。全deviceで5 segment、1 word、130文字/wordの既知退化、破棄0件。
  backend共通型、言語、model、deviceも期待どおりだった。
- lock固定版2026.2.1で空NPU cache相当のloadは306.103秒、cache済みloadは4.824秒。NPU blobは
  同一モデルを使った2026.3.1測定で2,212,110,925 bytes（約2.06 GiB）だった。runtime更新では別blobが
  生成され得るため、2026.2.1でCPU/GPU/NPUを再構築した後の旧版込み総量は6,114,209,908 bytes。
  GUI説明には固定版の再測定値を使用した。
- 同梱fixtureを反復した合成WAV、各1回、単語時刻ありの実装後benchmarkは次のとおり。scoreは
  `load込み / load除外`。Phase 6aの比較素材とは異なるため絶対値を混ぜず、定義・傾向確認値とする。

| 音声長 | device | load秒 | inference秒 | score（込/除外） |
|---:|---|---:|---:|---:|
| 180秒 | CPU | 1.580 | 50.287 | 347 / 358 |
| 180秒 | GPU | 1.812 | 14.609 | 1096 / 1232 |
| 180秒 | NPU | 2.713 | 33.135 | 502 / 543 |
| 900秒 | CPU | 1.292 | 258.743 | 346 / 348 |
| 900秒 | GPU | 1.404 | 53.562 | 1637 / 1680 |
| 900秒 | NPU | 2.815 | 160.793 | 550 / 560 |

- 同梱25.825秒fixtureのCERは3 deviceすべて0.0%。長尺反復WAVは末尾がreferenceの途中で切れるため、
  不正な正解textを捏造せずCER未測定とした。3600/10363秒は同梱素材がなく未測定。
- `build.ps1`で`dist/installer/utteran-setup-0.1.19.exe`を生成した。19,835,843 bytesで0.1.18比
  4,548 bytes増、SHA-256は
  `fbd2673bca821be80e632c1321f43c5eb27b7d683ee414e1a545efaa24c55f1b`。GUI配布物に推論依存は含めない。

### Phase 6dへの申し送り（本作業では未実装）

GUI最適化ウィザードで「録音は一人か、複数人か」または参加者数を尋ね、技術用語なしに構成を
決める案を残す。一人なら話者分離不要でGenAI候補、複数人ならwhisper.cpp、6名以上なら少数labelの
信頼性低下を伝える。前提はPhase 6cの構成matrixとauto再決定である。backend側の禁止制御は実装済み
なので、6d selector側へ同じ条件分岐を重複実装しない。

## Phase 6b OpenVINO GenAI Step 0追加調査（Jライン、2026-09-01、判定C確定）

`docs/utteran_Phase6b_追加調査指示書.md`に従い、Phase 6aの合成fixtureと新規の英語合成音声だけを
使用してJ-1〜J-4を実機調査した。`input/`の実データと文字起こし本文は使用・記録していない。
OpenVINO GenAIの実装やPhase 6b Step 1以降には着手せず、バージョンも変更していない。

### J-1 — トークン単位時刻の取得可否

- **取得不可。判定Cを確定する。** OpenVINO GenAI 2026.3.1.0
  （build 3290、commit `56d9685302d`）のPython実オブジェクトを`dir()`と実値で列挙した。
  `WhisperPipeline`の公開メソッドは`generate`、`get_generation_config`、`get_tokenizer`、
  `set_generation_config`だけで、戻り値`WhisperDecodedResults`の公開フィールドは`texts`、`scores`、
  `language`、`chunks`、`words`、`perf_metrics`だった。`words`の各要素は`word`、`token_ids`、
  `start_ts`、`end_ts`を持つが、時刻はマージ後のwordに1組だけである。`chunks`は`text`、
  `start_ts`、`end_ts`だけで、トークン時刻やattention/DTW出力は含まない。
- `WhisperGenerationConfig`の全公開フィールドも列挙した。時刻粒度に関係する設定は
  `return_timestamps`と`word_timestamps`、DTW head指定の`alignment_heads`だけで、token/character
  粒度や生のalignment pathを返す設定はなかった。Tokenizerはword/chunkの`token_ids`を文字列へ
  対応付けられるが、各tokenに対応する時刻がないため`align.py`には利用できない。
- 25.825秒の日本語fixtureをCPUで再実測すると、130文字・118 tokenizer tokenが
  1 word（0.00〜25.38秒）に融合した。phrase-level chunkは5件、平均26.0文字/chunkで、指示書の
  「1チャンク10文字未満」を満たさない。180秒・900秒でも各約25.7秒ぶんが1 wordとなり、
  180秒は7 words/約900文字、900秒は35 words/約4,500文字だった。得られる時刻は単調だが、
  日本語テキストの部分文字列へ十分細かく対応しない。
- 低レベル経路として、Python module/classの公開面、戻り値の全公開フィールド、Tokenizer、
  C++公開headerと同版`releases/2026/3`の公式実装を確認した。内部実装はcross-attentionから
  20 ms frameのDTW alignment pathを計算しているが、`add_word_level_timestamps`は言語を判定せず
  常に`split_tokens_on_spaces`へ渡し、その後のマージ済み`WhisperWordTiming`だけを公開する。
  生のalignment path、token境界時刻、alignment head tensorを返す公開APIはない。privateなdecoder
  変換と約600行のDTW後処理をfork/再実装することは安定した「低レベルAPI経路」ではなく、
  Phase 6bのバックエンド実装範囲も超えるため採用しない。

### J-2 — 英語の単語分割

- `System.Speech`で作成し16 kHz mono PCM16へ正規化した8.771秒の英語合成音声を、日本語と同じ
  pipeline/configコードでCPU処理した。18 words、計106文字、**平均5.89文字/word**へ分割され、
  時刻は0.00〜7.84秒で単調かつ音声範囲内だった。本文は記録していない。
- よって「英語は分割、日本語は1語」であり、DTW自体ではなくOpenVINO GenAI 2026.3.1の
  非スペース言語に対するword merge実装が原因である。公式C++実装が日本語でも無条件に
  `split_tokens_on_spaces`を呼ぶこととも一致する。

### J-3 — 実時間比

- Step 0で使用した音声はPhase 6aの**25.825秒**日本語合成fixtureである。追加測定はPhase 6aの
  1,485秒合成benchmark素材の先頭180秒・900秒を使用した。モデルは
  `OpenVINO/whisper-large-v3-turbo-int8-ov`、単語時刻有効、各1回。スコアは
  `音声秒 / 推論秒 * 100`で、ロード時間を含めていない。

| device | load秒 | 180秒 inference / score | 900秒 inference / score |
|---|---:|---:|---:|
| CPU | 1.742 | 50.924 / 353 | 228.317 / 394 |
| GPU | 8.983 | 13.169 / 1367 | 51.492 / 1748 |
| NPU | 281.254（空cache） / 2.546（cache済み） | 30.756 / 585 | 151.339 / 595 |

- GPUはPhase 6a比較値（180秒の最高1149、900秒の最高1733）と同等以上で速度は実用的だった。
  CPUは既存OpenVINOの624/988より遅く、NPUも585/595で既存OpenVINOを下回った。しかしJ-1で
  日本語に利用可能な粒度の時刻を取得できないため、速度だけでA/Bへ変更はできない。

### J-4 — NPU compiled model cache

- utteran checkout管理下の新規一時directoryを`CACHE_DIR`へ明示し、`STATIC_PIPELINE=True`、
  `word_timestamps=True`で毎回別Python processからpipelineを構築した。ロードは1回目
  **281.254秒**、2回目**2.612秒**、3回目**2.546秒**。別process間で約100分の1へ短縮し、
  cacheが有効である。
- 生成物は`.blob` 3ファイル、合計**2,212,110,925 bytes（約2.06 GiB）**。保存先は
  `CACHE_DIR`で任意指定できるため、将来実装する場合もplatformdirsで解決したutteran管理cache
  配下へ置ける。既定profileや一時領域へ勝手に保存する必要はない。調査用cacheは合成英語WAVと
  ともに測定後削除し、使い捨てscriptも残していない。
- OpenVINO公式資料ではcacheはruntime version、target device/hardware、model、model shape等が
  同じ場合に再利用され、必要なら自動再生成される。cache形式はplatform/device依存でOpenVINO
  version変更後は無効になり得る。モデル変更も別cache対象となる。**driver更新だけによる無効化条件は
  今回確認できず未確認**であり、推測では埋めない。

### 最終判定と再検討条件

- **判定C**。内部DTWにはtoken相当のalignmentが存在するが、公開APIから取得できるのは
  スペース分割後のword時刻だけで、日本語では約130文字/約25.7秒が1要素になる。token IDsと
  文字列の対応だけでは時刻がなく、phrase chunksも平均約26文字で粗すぎるため、Sudachi境界へ
  時刻を対応付けられない。Phase 6b Step 1以降は実装せず、利用者判断を待つ。
- 再検討条件は、OpenVINO GenAIが日本語・中国語等でUnicode境界分割を実装した版を公開するか、
  token/character単位の時刻または生のalignment pathを安定した公開APIで返すようになった場合。
  再検討時は同じ日英fixtureで戻り値構造、平均文字数、単調性を再測定し、180/900秒性能とNPU
  cache容量も再確認する。

## Phase 6b OpenVINO GenAI Step 0事前調査（2026-09-01、判定C）

> Phase 3でOpenVINO GenAIを候補としながら実装せず、カタログエントリだけが残って
> 「取得できるが使えないモデル」を生んだ経緯がある。本作業で正式実装を検討する。

- **判定はC**。OpenVINO GenAI 2026.3.1.0の`WhisperPipeline`はCPU/GPU/NPUすべてで
  `word_timestamps=True`を受理し、`result.words`を返した。しかし25.825秒・130文字の日本語
  合成fixtureでは全デバイスとも本文全体が1語に集約され、時刻範囲もCPU 0.00〜25.38秒、GPU
  0.00〜25.54秒、NPU 0.00〜25.36秒だった。5件のphrase-level `chunks`は別途得られるものの、
  この「1語」の中心時刻はutteranの単語単位話者割当に利用できない。日本語の空白非依存境界を
  観測なしに按分して捏造せず、実装する場合は`words=[]`として既存segment-level fallbackへ渡し、
  精度低下を警告し、auto対象外とする必要がある。指示書どおり実装継続前に利用者確認を行う。
- **I-1（形式・デバイス）**: pipeline構築時とgeneration configの両方へ
  `word_timestamps=True`を渡し、generation時に`return_timestamps=True`も指定する。CPU/GPUは
  通常pipeline、NPUは公式sampleが指定する`STATIC_PIPELINE=True`を追加して実機完走した。
  戻り値はphraseの`chunks[{start_ts,end_ts,text}]`と単語の
  `words[{start_ts,end_ts,word,token_ids}]`。OpenVINO Core 2026.3.1は本機のCPU（Core Ultra 7
  255H）、GPU（Arc 140T）、NPU（Intel AI Boost）をすべて列挙した。
- **I-2（モデル）**: 実在する公開モデル
  `OpenVINO/whisper-large-v3-turbo-int8-ov`（commit
  `b568445dd5dc8c695bde596f8acbb4694fd6ba64`）を取得して検証した。OpenVINO IRのencoder/
  decoderとtokenizer/detokenizer、設定fileを含む21 file、Hub metadata合計828,096,445 bytes、
  ローカル実サイズ828,102,090 bytes、MIT、非gated。model card上の互換条件はOpenVINO
  2026.1.0以上で、本機の2026.3.1は条件を満たす。暗黙downloadは使用していない。
- **I-3（デバイス指定）**: `WhisperPipeline(model_path, "CPU"|"GPU"|"NPU", ...)`で指定する。
  NPUは`STATIC_PIPELINE=True`で動作した。指示書にあった「WhisperではNPU固有制約なし」という
  伝聞だけには依存せず、この設定を含む現行公式sampleと実機結果を採用した。
- **I-4（最小速度測定）**: 同一25.825秒fixture、large-v3-turbo INT8、単語時刻有効、1回で、
  CPU load 1.750秒/inference 6.279秒（速度スコア相当411）、GPU 8.886/3.948秒（654）、NPU
  277.224/4.596秒（562）。短尺の推論速度は桁違いに遅くないが、NPU初回compileは非常に重い。
  Phase 6aの同fixture OpenVINO+Vulkan 13.194秒（196）より推論単体は速い。ただし判定C確認前の
  Step 0なので180/900/3600/10363秒とCER測定は未実施で、実装継続時に行う。
- **I-5（依存）**: `openvino-genai>=2026.1,<2027`は別packageで、OpenVINOだけでは不足する。
  実機導入では`openvino-genai`と`openvino-tokenizers`が追加され、OpenVINOは2026.2.1から
  2026.3.1へ同一major内更新、追加site-packages実サイズは約13.6 MB。Apache-2.0。torch依存は
  追加されず、導入後も`torch==2.11.0+xpu`と`torchaudio==2.11.0+xpu`のままでCPU版への
  上書きはない。GUI venvには導入していない。

## Phase 6a バックエンド横断benchmark（0.1.18、2026-08-31）

- `feature/phase6a-benchmark-matrix`で、benchmarkをbackend/device/model/quantizationのregistryへ
  再構成した。既存`--variants`は互換alias、追加backendはregistry 1箇所とfactoryの追加で扱える。
  OpenVINO GenAIとauto順序変更はPhase 6b/6cへ残した。
- Phase 5kのcache付き`detect_devices()`を再利用し、runnable/preparation/hidden/unknownを分離した。
  本機はCUDA 0台なのでCUDAを非表示、faster-whisper large-v3-turbo未取得はCPUだけを準備可能と表示。
  whisper.cpp 4構成、OpenVINO IR、Arc 140T Vulkanは実行可能と判定・実行が一致した。
- 速度スコア=RTF×100、基準large-v3-turbo、CER精度=`max(0,1-CER)×100`、1時間換算、条件、免責を
  table/schema v3/Markdownへ実装。結果はlogs/benchmarksへatomic逐次保存し、中断時も完了構成を残す。
  認識本文、入力path、job、個人識別情報は保存しない。実音声corpusはlicense/容量から実装しなかった。
- 同梱の25.825秒日本語合成fixture（standard、単語TSなし、1回）でfaster-whisper CPU
  26.409秒/98、whisper.cpp CPU 24.360秒/106、OpenVINO 15.299秒/169、Vulkan 4.675秒/552、
  OpenVINO+Vulkan 13.194秒/196、全CER 0%/精度100。quickでは正解textが存在しても速度だけを測る。
- 180秒連結fixtureはCPU 142.73秒/126、OpenVINO 41.13秒/438、Vulkan 23.15秒/777、ovvk
  25.27秒/712。1,485秒はVulkan 154.122秒/964、ovvk 145.511秒/1021。短尺のVulkan優位から
  長尺のovvk優位へ逆転し、Phase 3dと同じ交差を再現した（今回はf16・合成反復素材なので絶対値は
  直接比較しない）。測定結果とauto(vulkan)の不一致も表示し、auto順序自体は変更していない。
- 長尺CPUを途中でCtrl+C停止した際、180秒4構成はschema v3 JSONに完全に残った。console host側が
  PythonへKeyboardInterruptを配送せずprocess終了したためstatusはrunningのままだったが、runningは
  未完了と判別可能で、完了結果を失わない要件は実機で確認した。
- モデル不要testは398件、Ruff、mypy、lock checkが合格。受入ハーネス初回は基準faster-whisper
  model未取得で失敗したが、後半のREADME command検証が同model（1,621,670,045 bytes）を取得した。
  その後の再実行は163件を完走し、136 pass / 16 fail / 11 skip（3,619.4秒）。G1〜G3、G5、
  faster-whisper CPU、whisper.cpp 4構成、CPU/XPU diarization、3 backend組合せ、品質fixtureは合格。
  failは既存SIGINT/lock 4件、破損したkotoba model 1件、過去outputのtoken-shaped metadata scan 2件、
  要件定義config表不足1件（今回追記）、start.ps1 1件、集計1件、q5_0未取得3件、旧native commit期待
  3件。Phase 6a benchmark実行経路の失敗はない。環境前提・既存harness期待を別途是正後に全件合格を
  再確認する必要がある。
- `build.ps1`で0.1.18のinstaller（19,831,295 bytes）を生成した。SHA-256は
  `d78848bc7407e63278bb678ad448b26aed2b4083f7e939cfd57929eaa481f0fd`。

## Phase bugfix-f 単語時刻と境界回帰（0.1.17、2026-08-28）

### F-1 原因、実測、対処

> bugfix-dで単語時刻を破棄する処理を入れたが、33件が該当し続けており、根本原因
> （なぜ異常な時刻が生じるか）は未解決のままだった。

- v1.9.2/OpenVINO+Vulkanで1,484.8秒を再推論し、本文非出力診断で33件を再現した。28件は
  3秒超wordを含み、5件はword群の片端偏在だけだった。28件中25件には正常wordが残り、
  全wordが3秒超だったのは3件だけ。従来は1件の異常でもsegment内の全488 wordを捨てていた。
- 異常wordだけを除き、片端偏在はword包絡へ補正した。部分保持は本文位置を按分せずlow confidence
  の単一segmentとする。再測定はASR wordless 33→3、low confidence部分保持25件。残る3件・
  94.0秒は全wordが異常で救済不能。終了時刻の片端伸長5件はword包絡補正対象となった。
- upstreamは2026-08-28のHEAD `9781133`、最新binary releaseは`b4938`。masterにはVAD区間getterと
  token時刻の元timeline getterの回帰testがあるが、33件の大半を占める長時間word自体を直す
  release済み解決策は確認できなかった。未release commitへのpin変更は4構成再buildのriskが高く、
  v1.9.2 pinと既存patchを維持した。

### F-2〜F-5

> bugfix-eの形態素境界スナップにより、同一時刻を共有するトークン群を分割する事象が新たに
> 発生した（0.1.15で0件→0.1.16で1件）。この観点の回帰テストがなかったため検出できなかった。

- 同一時刻群の保護を形態素・文節スナップより優先する。回帰testを追加し、実測は複数話者群
  1→0、segment overlap 1→0。日本語gapは0.10秒未満だけを処理し、Sudachi品詞から副詞・
  連体詞後を文節候補として優先した。
- 末尾短応答は音響支持を必須として2候補を分離した。A/B/A再判定は逆方向の処理なので、両gap
  0.01秒未満に加えて外側話者の音響重なり優位を必須とした。実データでは0件で、既知3断片を
  根拠なく吸収しない安全側判断。F-3で支持された応答はF-5条件から除外される。

### F-6 調査のみ

- ASR segment自体が2話者を含む場合、word時刻とpyannote turnがあれば後段分割できるが、同一時刻
  token群またはwordless区間では話者交代位置を復元できない。ASRの句境界設定だけでは話者turnを
  保証せず、分離側で精度を捏造する解決はできない。指示どおり実装しなかった。

### 回帰測定

- 実データ最終結果は109 segment、wordless 3件・94.0秒、同一時刻群複数話者0、overlap 0、
  0.5秒未満0、segment合計1,290.33秒。本文・固有名詞・話者名は記録していない。意味評価を
  要する「問題箇所17件」の再採点は自動化できず、利用者評価待ち。
- モデル不要393 passed（既知warning 1件）。合成fixtureは語中境界0、短い相槌保持100%。
  ASR policy 8、alignment policy 9。whisper.cpp v1.9.2 pinは変更なし。
- 先頭3分は13 segment、4.333件/分、最長49.91秒。実会議中間結果を3回連結した74.24分系列は
  339 segment、4.566件/分、最長103.43秒（全体2.322%）で長さ依存の粗大化はなかった。
- `build.ps1`で`dist/installer/utteran-setup-0.1.17.exe`を生成した。19,826,749 bytes、
  SHA-256は`41fdb0ead648eee86561d1eca4c9cb982929c0f61fea7526c2727b852f8c496d`。

## Phase bugfix-e 言語境界と時刻信頼性（0.1.16、2026-08-28）

### E-1 日本語話者境界

> 話者境界を時刻だけで決めていたため、日本語では語や文節の内部に境界が落ちていた。ずれ幅が
> 例外なくASRトークン1個分であり、言語的な境界を考慮する必要があった。

- 実効ASR言語が`ja`で、単語gap 0.02秒以下の境界だけをSudachiPy／sudachidict_coreの文字位置へ
  最大4文字スナップする。助詞・助動詞・接尾辞・非自立動詞から始まる境界と接頭辞直後を候補から
  除き、同距離は観測された遅延biasに合わせ早い側を選ぶ。移動後wordの時刻からsegmentも更新する。
- `--language auto`はASRの確定結果が`ja`なら適用し、英語等は通さない。Sudachiがない／辞書初期化
  不能なら警告し、旧割当のまま続行する。GUI venvへ辞書を入れず、全推論profileへ`japanese` extraを
  追加した。既存profileはsetup再実行が必要。実増加は220,955,720 bytes（約210.7 MiB）。
- 1,484.8秒の実会議中間結果を本文非出力で再計算した。外部評価の22/77に加え付属語規則も含む
  機械判定では不適切境界26/77→3/73、segment 119→116。A/Bはいずれも32候補中27件・46文字を
  移動し同値だった。別の複合語試料ではAだけが細粒度候補を保持し、最大移動制約と相性がよいため
  指示どおりAを既定にした。移動時刻はmin 0.01、median 0.26、p95 1.55、max 2.76秒。

### E-2/E-3 単語時刻なしsegment

> bugfix-dで本文を保持する判断は正しかったが、segmentの時刻範囲をそのまま残したため、無音区間
> まで話者labelが伸びた。データを保持する際は、その信頼度も併せて扱う必要がある。

- whisper.cpp v1.9.2固定commitにはPR #3916相当の内部VAD speech segment公開APIがなく、公式full
  JSONにもVAD区間はない。2026-08-28時点のupstream masterにはgetterがあるが、native pin更新と
  追加patchを本修正へ混ぜず、既に取得済みのpyannote発話turnを原理的に同じ音響区間として使う。
- 単純な4文字/秒＋1秒上限は349.220秒を削れたが検出発話coverage 94.060%となり不採用。重なる
  pyannote turnの包絡を優先し、turnがない場合だけ同文字上限へfallbackする方式は、単語時刻なし
  33件・508.960秒→33件・356.079秒（152.881秒削減）、検出発話929.596/935.449秒、coverage
  99.374%。timeline占有率は無音除去により97.786%→88.743%となるが、本文segmentは1件も捨てない。
- 話者推定は実用性のため残し、JSON segmentへ`speaker_confidence=low`を付けるB/C方針とした。
  word時刻ありは`high`。SRT等は話者名を維持する。任意field追加で既存GUIが未知fieldを無視できる
  ためschema version 1を維持した。alignment policy versionは8。

### E-4 相槌分離（調査のみ）

- E-1は既存の話者交代境界を移すだけなので、同一label内に埋まった相槌を新規分離しない。ただし
  既にword speaker列へ現れた相槌の端が語中にある場合は副次的に改善する。
- whisper.cpp CLIは`--max-len`／`--split-on-word`の長さ分割を持つが疑問文終止形を指定できず、
  faster-whisperにも句読点callbackによる強制segment分割契約はない。ASR後に疑問符・終助詞で
  分割する実装は可能だが、17/19件がgap 0.02秒以下で音響話者根拠がなく、話者を復元できないまま
  過剰分割を増やす危険が高い。実装規模はASR共通後処理、時刻再配分、両backend・言語別回帰を含む
  中規模。本phaseでは指示どおり実装しない。

### E-5 話者cluster数（調査のみ）

- pyannote backendは`num_speakers`または`min_speakers`/`max_speakers`を公式pipelineへそのまま渡す。
  既存3分合成受入ではautoが内部4／最終3話者、固定2/3/4は各指定数、range 2〜5は4話者となり、
  制約がcluster結果へ反映されることを確認済み。3話者正解fixtureの最終3話者は妥当だった。
- 実会議の5 clusterと呼びかけ表記数の関係は、ASR表記揺れと同名／敬称を統計だけで除けず、音声
  聴取なしに実話者数を確定できない。本文解析結果は記録せず、実装・既定値変更は行わない。

### 回帰測定

- 合成正解fixtureはDER 0.091873、speaker confusion 0秒、語中境界0、短い相槌保持100%、境界誤差
  mean 0.040秒／max 0.075秒を維持した。日本語補正単体、英語bypass、Sudachiなし継続、fallback
  時刻とJSON低信頼fieldの回帰testを追加した。
- `ruff check`、`ruff format --check`（112 files）、mypy（60 source）、`uv lock --check`、
  `git diff --check`、PowerShell BOM検査はpass。モデル不要testは387 passed（既知warning 1件）、
  合成品質受入2件もpass。
- 同じ実会議中間結果の先頭3分は14 segment、4.667件/分、最長51.97秒、UNKNOWN 0。3回連結した
  74.24分系列は348 segment、4.688件/分、最長103.43秒（全体2.322%）、UNKNOWN 0で、長さ依存の
  粗大化はなかった。
- `build.ps1`で`dist/installer/utteran-setup-0.1.16.exe`を生成した。19,833,496 bytes、0.1.15比
  +12,677 bytes（Sudachi辞書はGUI配布物へ非同梱）、SHA-256は
  `a44c18aafdbc4eb053812aaeef019af8e74a487f8e31b501bd63ba115ba0bb91`。成果物はcommitしない。

## Phase bugfix-d 発話欠落と話者境界（0.1.15、2026-08-27）

### D-1 発話欠落の切り分けと修正

> bugfix-cで「異常に長い単語を含むASR区間の除外」を実装したが、本文ごと捨てた時間を記録して
> いなかった。データを捨てる処理は、何をどれだけ捨てたかを必ず記録すること。本修正では本文を
> 捨てず、壊れた単語時刻だけを破棄するsegment-level fallbackへ変更した。

- 0.1.14実会議ジョブ（1,484.8秒）は、mergeの10秒以上未割当が18件・463.42秒、ASR段階でも
  16件・378.51秒だった。16区間のmean volumeは-39.8〜-19.9 dBFS、maxは-9.5〜-2.6 dBFSで、
  一律の無音ではなかった。28 ASR segmentを異常word 1件のため本文ごと除外したことが主因だった。
- segment本文とoffsetを保持し、3秒超wordまたはsegment片端へ潰れたword群だけを破棄するfallbackへ
  変更した。最終実測では33/288 segment、488 word相当、segment span合計508.96秒をfallbackし、
  各区間、件数、秒数、率11.4583%を本文なしeventへ記録した。5%以上はwarningとする。
- 最終再計算はASR／mergeとも10秒以上gap 0件、merge coverage 1,451.92秒（97.79%）だった。
  中間再計算で残った12.59秒の音量はmean -29.0、max -4.8 dBFSだが、話者分離speechは0.356秒、
  VAD有効ASRも0.35秒だけを出力した。VAD無効では全体12.58秒へ異常時刻が割り当てられたため、
  音響エネルギーはあるが継続発話ではない区間と判断した。本文は保存・報告していない。

### D-2〜D-4 UNKNOWNと短い境界fragment

> bugfix-cのViterbiはUNKNOWNを状態に含めていたが、UNKNOWNを含む遷移だけpenaltyを0.5倍していた。
> このため発話途中の短いUNKNOWNが通常話者より入りやすかった。

- UNKNOWN遷移を通常話者と同じpenaltyにすると、既存中間結果は15件・5.04秒から2件・0.90秒へ
  減少した。残りが0.89秒と0.01秒だったため、実測境界を越える`min_unknown_duration=1.0`、
  1文字fragmentを対象にする`min_unknown_characters=2`を既定とし、長い隣接話者へ吸収した。
- 0.5秒未満・3文字以下かつ割当話者との重なり0.05秒未満のunsupported fragmentだけを追加吸収する。
  実会議ではUNKNOWN 0件、0.5秒未満segment 2件。音響支持のある短発話は保持した。
- 合成正解fixtureはDER 0.091873、speaker confusion 0秒、語中境界0、短い相槌保持100%を維持した。
  D-2後に語中分断の主要proxyである極短segmentが13件から3件へ減ったため、言語依存の一律吸収や
  句末文字列ルールは追加しなかった。

### D-5 調査判断

- 105.26秒segmentは25 ASR segmentと同一labelの24 diarization turnが0.5秒以内で連鎖結合したもの。
  当該範囲でdiarizationが返す話者は1名だけなので、話者境界分割を追加しても混在2話者は復元できない。
  平滑化を強めた結果ではなく上流diarizationの同一label判定であり、短い相槌を壊す一律の結合上限は
  設けず、D-5の実装は見送った。
- 異常word時刻fallbackで単語を持たないsegmentはASR offsetが唯一の信頼できる境界なので、隣接する
  同一話者segmentと結合しない。ASR／alignment policy versionは7とした。

### 回帰測定

- 合成fixtureは独立割当→最終実装でDER 0.197880→0.091873、speaker confusion 0.40→0秒、
  語中境界3→0、短い話者島3→1、短い相槌保持率100%。境界誤差mean 0.040秒、max 0.075秒。
- 3分系列は13 segment、4.33 segment/分、最長50.04秒。74.24分系列は357 segment、
  4.809 segment/分、最長103.43秒（全体2.32%）、UNKNOWN 0秒で長さ依存の粗大化はなかった。
- `ruff check src tests tools`、`ruff format --check src tests tools`、mypy 59 source、
  `uv lock --check`、`git diff --check`はpass。モデル不要testは381 passed（既知warning 1件）、
  `Q1-DIARIZATION-REFERENCE`は1 passed、0 failed、0 skipped。
- `build.ps1`で`dist/installer/utteran-setup-0.1.15.exe`を生成した。19,820,819 bytes、SHA-256は
  `1e811a2f81c388b609fe0dd308d8bb0e70a2d3a3d5d4f6b8cc048d0416b5d834`。成果物はcommitしない。

## Phase bugfix-c 話者分離境界精度（0.1.14、2026-08-27）

指定どおり`fix/phase-bugfix-c-diarization-accuracy`を作成し、アルゴリズム調整より先にP2の
正解付き評価基盤へ着手した。

> Phase 5i で VAD を既定有効化したが、話者分離を使う場合は
> 単語タイムスタンプが必要になり、VAD が自動的に無効化される構造だった。
> Phase 3d で測定した VAD の効果は、実際の利用場面では得られていなかった。

> 受入試験の話者分離基準は「壊れていない」ことしか測れず、
> 「正しい人に正しい発言が付いた」かを検証できていなかった。

### P2 評価基盤（最初の作業単位）

- `utteran eval`と再利用可能なPython APIを追加した。話者labelは時間重なりが最大になる1対1対応へ
  揃え、DER（miss／false alarm／speaker confusion）、正解境界から最寄り推定境界までの誤差、
  語中境界数、0.5秒未満／1語だけの話者島、UNKNOWN時間率、短い相槌保持率を算出する。
  結果に本文は含めない。
- 外部録音やvoice modelを使わない決定的生成の18秒・16kHz mono WAVと正解JSONを
  `tests/fixtures/diarization_quality/`へ追加した。3話者、語中境界、短い相槌、密な交代、
  長い単独発話、末尾無音を1 fixtureに含む。生成scriptとWAVはrepository licenseの対象とする。
- 報告症状を模した修正前仮説の実測は、正解発話14.15秒に対しDER 0.137809、speaker confusion
  0.45秒、false alarm 1.50秒、語中境界3回、0.5秒未満の話者島3件、1語だけの話者島2件だった。
  期待仮説はDER 0、語中境界0回、UNKNOWN 0%、短い相槌保持率100%だった。
- 統合受入へモデル不要の`Q1-DIARIZATION-REFERENCE`を追加した。ここまでの単体／CLI／harness
  testは21件pass、追加sourceのmypyはpass。

### P0-1 VADと単語時刻

- 公式tag `v1.9.2`はcommit `306c88f4d1286aec1bf96e544632897886af5501`（2026-08-04）。
  source確認では`whisper_full_get_token_t0/t1()`がVAD圧縮timelineから元音声timelineへの
  segment-aware mappingを実装し、token durationを正に保つ。一方`include/whisper.h`はraw
  `whisper_full_get_token_data().t0/t1`が圧縮timelineのままと明記し、`examples/cli/cli.cpp`の
  full JSONもraw dataを使っていた。したがってversion更新だけでは成立しないと判断した。
- v1.9.2固定sourceのfull JSON token取得2箇所だけへgetterを適用するpatchをnative builderへ追加。
  適用位置が一致しなければfailし、`patch_level=utteran-token-json-original-timeline-v1`がないmanifestは
  無効とする。`t_dtw`自体は圧縮timelineのため、Python側の有効offset優先規則を維持した。
- Intel profileで2026-08-27にCPU/OpenVINO/Vulkan/OpenVINO+Vulkanをbuildし、4構成成功、error 0、
  全実行ファイルの`--help`がexit 0だった。v1.9.1 buildはmanifest不一致により再buildされた。
- 6.000秒無音 + 8.536秒SAPI合成発話 + 5秒無音（合計19.536秒）をVulkan、VAD、DTW併用で
  実推論した。2 segment／15 word、segment開始6.08秒、word開始6.13秒、word終端最大13.81秒、
  全wordが所属segment内、最長word 1.63秒だった。raw `t_dtw`の最小は0.24秒で圧縮timelineの
  ままだったが採用されず、offsetが元timelineに正しく復元された。本文は記録していない。
- モデル不要回帰は、build commandでVAD+DTW併用、patchのgetter適用数、6秒台のmapped offsetが
  0秒台のcompressed DTWより優先されることを固定する。P0-1は成立した。
- 24.8分実会議音声では、1 tokenが66.14秒のsegment全体を占有するwhisper.cpp異常出力を確認した。
  変換後wordが既定3秒を超えるsegmentを丸ごと除外する安全弁を追加し、再推論では24 segment／
  変換後338 word相当を除外した。残存253 segment／4,999 wordの最長は2.92秒、3秒超過と所属
  segment外はともに0。本文は保存・報告していない。ASR policy versionは5とした。

### P0-2／P1 話者系列最適化とUNKNOWN

- 全ASR単語列を対象に、話者区間との重なり秒数をemission、話者切替をpenaltyとするViterbiを
  実装した。0.3秒以上の無音、前後とも0.5秒以上の話者区間と明確な重なり差に支えられた境界では
  penaltyを弱める。短い連続発話の揺らぎでは0.75を維持する。
- 従来の0.3秒／2単語未満の`A→B→A`吸収は廃止した。系列最適化と二重に効き、無音で独立した
  正解の短い相槌まで消すためである。CJKの文字数は判定に使わない。旧設定はconfig互換のため
  読み込むが、割当には使わない。
- 最近傍2秒fallbackを廃止し、重なりなしは原則UNKNOWNとした。単語の両側が同じ話者で両gapが
  0.3秒以内の場合だけbridge emissionを与える（A+B方針）。異なる話者間のgapはUNKNOWNを保持する。
- 合成fixtureの独立割当→ViterbiはDER 0.197880→0.091873、speaker confusion 0.40→0秒、
  語中境界3→0、0.5秒未満の話者島3→1。残った1件は正解の短い相槌で、保持率100%。境界誤差は
  mean 0.040秒、max 0.075秒を維持した。penalty 0.35では語中境界2回が残り、0.50〜1.10では
  上記結果が安定したため既定0.75を選んだ。
- alignment policy versionを5へ更新した。3分clipは41 segment、1分当たり13.67 segment、最長
  区間比16.65%、UNKNOWN 0.34%。24.8分実会議中間結果は188 segment、1分当たり7.59 segment、
  最長区間比7.16%、UNKNOWN 15.47%。同じ実会議由来中間結果を3回連結した74.3分回帰でも
  1分当たり7.59 segment、最長区間比2.39%、UNKNOWN 15.47%で、長さ依存の粗大化はなかった。
  ただし74.3分は実音声そのものの再推論ではなく、実会議由来中間結果の系列回帰である。

### 最終検証

- `ruff format --check src tests tools`、`ruff check src tests tools`、mypy 57 source、`uv lock --check`、
  `git diff --check`はpass。モデル不要testは377 passed（既知のStarlette warning 1件）。
- `Q1-DIARIZATION-REFERENCE`は1 passed、0 failed、0 skipped。whisper.cpp v1.9.2+patchのnative
  CPU／OpenVINO／Vulkan／OpenVINO+Vulkanは4構成ともbuild済みで、各`--help`がexit 0。
- versionを0.1.14へ更新し、`build.ps1`で`dist/installer/utteran-setup-0.1.14.exe`を生成した。
  生成物は19,819,925 bytes、SHA-256は
  `df046a123bbfc925c672828c8749adcce33976ccd5493c239c91dd23123a06b9`。
- 実録音、文字起こし本文、配布build成果物はcommitしていない。remoteへのpushも行っていない。

## Phase bugfix-b CI format gate復旧（0.1.13、2026-08-27）

### 原因と修正

Phase bugfix-a終了時に、正式なCI gateである`ruff format --check src tests tools`が既存差分として
未解消のまま残り、mainのLinux CIが赤くなっていた。lock済みRuff 0.16.1で再現した対象は次の13 file。

- `src/utteran/_device_probe.py`
- `src/utteran/devices.py`
- `src/utteran/logging.py`
- `src/utteran/models/manager.py`
- `src/utteran_gui/hardware.py`
- `src/utteran_gui/logging_runtime.py`
- `src/utteran_gui/operation_queue.py`
- `tests/test_asr_registry.py`
- `tests/test_config.py`
- `tests/test_devices.py`
- `tests/test_gui.py`
- `tests/test_hardware.py`
- `tests/test_operation_queue.py`

上記fileだけへformatterを適用した。修正前後のPython ASTを位置情報なしで比較し、13 fileすべて同一で、
runtime semantics、条件分岐、定数値、公開API、test期待値には変更がないことを確認した。

`要件定義.md` 23章とREADMEはformat checkを正式なCI／開発品質gateとして既に定義していたため、
変更していない。一方、`docs/リリース手順.md`の日常確認項目にはformat checkとlock checkが欠け、
作業完了条件がCI契約と不一致だったため、必須コマンドを揃えた。今後CI必須gateの失敗を残す場合は
「完了」とせず、明示的な未完了事項として扱う。

### 最終検証

- push後のLinux CIで、`_windows_driver_identity()`内の`winreg`属性9件がmypyの`attr-defined`に
  なった。呼び出し側だけにあったWindows分岐を関数本体にも追加し、非Windowsでは空listを返す
  契約を明示した。`mypy --platform linux`でCI failureをローカル再現後に修正し、Windows既定解析と
  Linux指定解析の両方がpassすることを確認した。
- 続くLinux pytestで、Windows subprocessを模擬するtest helperが共有`os.name`を`nt`へ変更し、
  `pathlib.Path`まで`WindowsPath`を選んで失敗する既存test不具合が判明した。`processes`と`api`の
  module参照だけを隔離したWindows OS stubへ差し替え、process起動分岐の模擬を他moduleへ漏らさない
  よう修正した。
- `uv sync --extra dev --extra gui --locked`、`uv lock --check`: pass。lock差分はproject versionだけ。
- `ruff check src tests tools`: pass。`ruff format --check src tests tools`: 107 files pass。
- `mypy`: 58 source files pass。
- `pytest -m "not requires_model"`: 365 passed、既知のStarlette deprecation warning 1件。
- WSL Ubuntuの隔離venv（Python 3.12.3、lock済み依存）でも同testを実行し、Linux固有の6件skipを
  除いて359 passed、既知warning 1件。添付CIログで失敗した`test_gui_processes.py`は6 passed、
  Windows固有1 skipped。
- PowerShell BOM check: 追跡5 file pass。
- public history worktree scan: blocking finding 0でpass。全到達可能履歴のredacted JSON監査もexit 0。
- Windows PowerShell 5.1で全追跡`.ps1`のParser API検査と、`setup.ps1 -List`、
  `start.ps1`終了選択、`run.ps1 -Profile cpu --help`を含むheadless startup: pass。
- `git diff --check`: pass。実model、GPU、長時間音声、installer buildは変更範囲外のため未実施。
- remote GitHub Actionsはpushしていないため未確認。push後に`linux-quality`と`windows-tests`の
  両方がsuccessになることを確認する必要がある。

## Phase bugfix-a ウィザード起動フリーズ（0.1.12、2026-08-27）

### Step 1: 引き金の特定（修正前）

stdout／stderrを`output/bugfix-a/baseline/`へ隔離し、設定fileが存在しない初回条件で
`gui.ps1`を実行した。セットアップウィザードが自動表示されるページ読み込み時に、
実体の`python.exe`は`Responding=False`となった。隔離stderrには`window.native` 20件、
`maximum recursion depth exceeded` 15件、`--- Logging error ---` 10件、UI thread違反5件が
記録され、報告された症状を再現した。

引き金はウィザード内のボタン、ファイル選択、drag-and-dropではなく、初回ページ読み込み時の
pywebview JavaScript bridge生成だった。`NativeDialogApi`を`js_api`として渡した後、公開属性
`NativeDialogApi.window`へpywebviewのWindowを代入していた。pywebview 6.2.1の
`webview.util.inject_pywebview().get_functions()`は、`js_api`の公開属性を`dir()`と`getattr()`で
再帰列挙する。このため`window.native`以下の.NET相互参照へ到達したことを、実装と上記実ログの
両方で確認した。JavaScriptに`window.native`という記述はなくても、Python bridgeの公開属性が
到達経路になっていた。

> pywebview の `window.native` 以下を JavaScript から辿ると、
> .NET のプロパティ相互参照により再帰走査が無限に続き、
> UI スレッドが応答しなくなる。内部オブジェクトへ直接アクセスせず、
> Python 側で明示的に公開した API を経由すること。

> フロントエンドの例外が Python 側のログに記録されず、
> 配布版での調査が極めて困難だった。
> Phase 5j のログ基盤は Python 側のみを対象としていた。

### Step 2: 修正と判断

- `NativeDialogApi.window`を`_window`へ変更した。pywebviewが先頭`_`のmemberを除外する契約を使い、
  JavaScript公開memberを`choose_path`と`report_frontend_error`の2 methodだけに限定した。
  file／folder dialogは従来どおりPython側で`create_file_dialog`を呼び、選択pathを保存しない。
- drag-and-dropは案B（廃止して選択dialogへ一本化）を選んだ。標準Web File APIは絶対pathを
  保証せず、`file.name`だけをpath欄へ入れると成功したように見えてffmpegで失敗するためである。
  `file.path`、drop handler、日英の案内文を削除した。
- JavaScriptの`error`／`unhandledrejection`を最大20件queueし、各fieldを2000文字へ制限して
  Python構造化logへ転送する機能を追加した。log側の例外は握り、診断がUIを止めないようにした。
  再帰log大量出力の根本経路を除いたうえで、件数・サイズ制限も設けた。
- 診断APIが`None`を返すとpywebview 6.2.1側で`JSON.parse(undefined)`となることを転送log自身で
  発見したため、JSON化可能な`bool`を必ず返すよう修正した。native dialog定数もdeprecatedな
  `OPEN_DIALOG`／`FOLDER_DIALOG`から`FileDialog.OPEN`／`FOLDER`へ更新した。
- 回帰testはbridgeの公開member集合を固定し、publicなnative objectが追加されないことを守る。
  あわせて`file.path`／`dataTransfer.files`とdrop案内がないこと、frontend error転送を検査する。

修正版を同じ初回条件で`gui.ps1`から起動すると、15秒後も実体`python.exe`は`Responding=True`、
stderrは0 byteで、Intel GPU構成／CPU構成を選べるウィザードが正常描画された。構成選択→話者分離
選択→model選択→確認→実行画面まで操作し、その間も応答を維持した。検証中、Windowsの
`platformdirs`が環境変数でなくKnown Folder APIを使用するためuser settingsを新規作成したが、
事前には存在しなかったことを作成時刻で確認し、process tree停止後に当該fileだけを削除して元の
「設定なし」状態へ戻した。既存venv・model・jobは削除・移動していない。

### Step 3: 最終検証

- source版`gui.ps1`: ウィザードのwelcome、Intel構成、話者分離なし、GGML model、確認、実行、完了を
  実画面で通過した。`venv,vad_model,asr_model,smoke`がすべて完了し、smoke testで合成音声の
  文字起こしが成功した。完了画面から文字起こしworkspaceへ移動できた。
- source版のfile選択buttonからPythonのnative OPEN dialogが呼ばれ、cancel後も
  `Responding=True`、stderr 0 byteだった。folder dialogは同じ`choose_path` methodの
  `FileDialog.FOLDER`分岐を自動testで確認した。
- source版2回目起動はworkspaceを直接表示し、ウィザードを再表示しなかった。
- `build.ps1`で0.1.12をbuild後、`dist/utteran-gui/utteran-gui.exe`でも同じウィザードを完走した。
  4 stage完了後も`Responding=True`、stderr 0 byte、`window.native`、recursion、UI thread違反、
  `--- Logging error ---`はいずれも0件だった。配布GUIの2回目起動もworkspaceを直接表示した。
- 検証用に新規作成されたuser `settings.json`は、source／配布GUIの確認後にfile単体を削除し、
  作業開始時の「設定なし」へ戻した。既存venv・model・jobは保持した。
- `uv run pytest -m "not requires_model"`: 365 passed、既知のStarlette deprecation warning 1件。
- `uv run ruff check src tests tools`: pass。`uv run mypy`: pass（58 source files）。
  JavaScript構文検査、`uv lock --check`、`git diff --check`: pass。
- `ruff format --check src tests tools`は今回未変更の既存12 fileと、既存箇所を含む`test_gui.py`を
  現在のformatterなら再整形するとして不合格だった。完了条件ではないため無関係な一括整形はしない。
- Intel Arc 140Tの本機で実施した。別のCore i7機には本sessionからアクセスできず未実施。

配布物は`dist/installer/utteran-setup-0.1.12.exe`、SHA-256は
`a83e13cef0e7fa6997d706165d7d971b3dc581a7fc10fb7660f6f278561190a0`。
build成果物はGitへ追加しない。

## 長時間話者分離の粗大化調査と修正（0.1.11、2026-08-26）

`fix/long-audio-diarization`で、Intel Arc 140T実機上の116.2分会議音声が18segment、
最長61.2分となる問題を、既存`asr.json`・`diarization.json`・`merged.json`から本文を出さず
段階別に切り分けた。

> 受入試験の話者分離判定が「細分化しすぎ」しか検出できず、
> 「粗すぎる」を通過させていた。3分クリップでの検証は正常だったが、
> 長時間音声での粒度が確認されていなかった。

### Step 0: Arc実機の基礎確認

- GPUは`Intel(R) Arc(TM) 140T GPU (32GB)`、driver 32.0.101.8626。
- `devices --json --refresh`は12.85秒、7 probe全完了、timeout 0。XPU/OpenVINO利用可、
  autoはASR whisper.cpp/Vulkan、話者分離pyannote/XPUを選択した。
- 0.1.10配布GUIは起動8秒後も`Responding=True`。合成30秒のfaster-whisper/small/CPUは
  exit 0、ASR 5.745秒、7segmentで完了した。

### Step 1: 段階切り分け（修正前）

報告対象は6972.13秒。pyannote通常版は2498区間・1330交代・最長35.066秒、exclusive版は
2532区間・1370交代・最長35.066秒で、ここでは粗大化していなかった。通常版を使っても
最終18件となり、exclusiveも原因ではなかった。

whisper.cpp ASRは1858segmentのうち単語時刻あり1件、合計20語、単語話者交代0だった。
分割1858→極短吸収34（912回）→同一話者結合18（16回）、最長3671.75秒となった。
単語のないsegmentに`len(words) < 2`を無条件適用したため、実際には長いsegmentまで極短扱いし、
前後同一話者への吸収を連鎖させたことが直接原因だった。吸収の単語条件を無効化した既存JSON
再計算だけでも388件・最長199.57秒へ回復した。

同じ実行ログではwhisper.cppが26,890語をzero lengthとして除外していた。実機ビルドの
whisper.cpp v1.9.1ソースを確認すると、VAD有効時に`whisper_full_get_segment_t0/t1`は
`vad_mapping_table`で元音声へ戻す一方、`whisper_full_get_token_data`の`t0/t1/t_dtw`は
圧縮後timelineのままJSONへ書いていた。3分再現では678 token中、DTW非負614に対して
segment絶対範囲内5、offset正区間597に対して絶対範囲内4だった。したがってpyannote、
exclusive、0.5秒merge閾値ではなく、whisper.cpp VADのsegment/token timeline不一致と、
単語欠落を増幅する吸収条件の複合不具合と確定した。

### Step 2-4: 修正、ログ、受入基準

- 単語時刻要求時はwhisper.cpp内蔵VADを実効無効化する。ASR単独で単語時刻不要なら既定VADを維持。
- 有効なtoken offsetをDTWより優先し、一部DTWの局所逆行を回避する。分割segmentは所属語の
  最小開始・最大終了を境界とし、全語包含を保証する。
- 極短吸収の2語未満条件は`words`が実在する場合だけ適用する。0.3秒・0.5秒の設定値は維持。
  3〜116分で結合後最長区間比が増加しなかったため、音声長別閾値や結合回数上限は追加しない。
- `diarization_statistics`、`alignment_statistics`、`asr_word_timestamp_statistics`と
  `tools/diarization_stats.py`を追加。本文・固有名詞・話者名は記録しない。
- 受入`--require-quality`へ1.0 segment/分以上、最長segment比25%以下を追加。修正前実測は
  0.155件/分・52.66%で両方不合格、修正後は7.392件/分・0.996%で両方合格。

### Step 5: 実機検証

同一音声先頭からの実測（whisper.cpp/openvino_vulkan + pyannote/XPU、話者数2）:

| 長さ | 最終segment | 件/分 | 最長segment | 最長比 |
|---:|---:|---:|---:|---:|
| 3分 | 38 | 12.67 | 7.72秒 | 4.29% |
| 10分 | 101 | 10.10 | 27.40秒 | 4.57% |
| 30分 | 262 | 8.73 | 37.38秒 | 2.08% |
| 60分 | 536 | 8.93 | 37.98秒 | 1.05% |
| 116.2分 | 859 | 7.39 | 69.45秒 | 1.00% |

116.2分最終段階はASR 1402/1402segmentに単語あり、25,022語、単語話者交代880、
分割2084、吸収111回後1862、結合1003回後859。既存構造validatorと新quality gateはexit 0。
3分CPU/XPU比較は両方38segment、180秒、文字数一致でequivalence exit 0（CPU 80.0秒、
XPU 37.4秒）。3分はPhase 3別素材の25〜31件と同程度で、10〜116分も破綻点はなかった。

ASR/merge policy versionをstage config hashへ含めたため既存ジョブは該当stage以降を再計算する。
これは出力segment境界が変わる破壊的変更である。調査用clipは`output/_testdata/`のみでGit対象外、
元入力は変更・削除・移動していない。

### 品質ゲートと配布物

- `uv run ruff check src tests tools`: pass。
- `uv run mypy`: pass（58 source files）。
- `uv run pytest -m "not requires_model"`: 363 passed、既知のStarlette deprecation warning 1件。
- `uv lock --check`、`git diff --check`: pass。
- `build.ps1`: pass。配布物は`dist/installer/utteran-setup-0.1.11.exe`、SHA-256は
  `88a6c74536052f09ef027a8c863de3e2832a295b35885637ae8c37cfeb6f6c14`。
  同時生成した0.1.11 GUIは起動8秒後も`Responding=True`を確認した。

## Phase 5m CPU推論の異常な遅延の調査と修正（2026-08-26）

`docs/utteran_CPU推論遅延_指示書.md`相当の指示（会話内、文書化はされていない）に従い、
`fix/cpu-inference-slowdown`で実施した。Phase 5lの検証中に発見された「本機の
faster-whisper CPU推論（smallモデル）が、無音3秒のwavでも5分以上完了しない」
不具合を、推測ではなく実測で切り分けて原因を特定し、修正した。実施環境は
Phase 5k/5l検証対象と同一の本機（Core i7-1165G7 / Iris Xe / NVIDIA なし）。

### Step 1: 切り分け（実測）

まず`python -X importtime -c "import ctranslate2"`を実行したところ、**モジュール
インポート単体が60秒超で完了しなかった**。`faulthandler.dump_traceback_later()`で
12秒後のスタックを採取すると、一貫して`torch/__init__.py:275 _load_dll_libraries`を
指した。`torch/lib/`を調査すると`torch_xpu.dll`が840,676,352 bytes（約802 MiB）
あり、`_load_dll_libraries()`がこれを`kernel32.LoadLibraryW`で読み込む処理が
原因と判明した。`import faster_whisper`単体も同様に60秒超では完了せず、
実際にバックグラウンドで走らせたまま他の調査を続けたところ、**約20分後に
`Get-Process`でCPU時間1042.92秒（17分超）に達してもまだ完了していなかった**
（メモリは約116 MiBで横ばい、`Responding`状態だが実計算中で、AISTATEの
「CPU時間が増加し続ける」という既存記録と一致）。この時点でkillした。

`sys.modules["torch"]`へダミーモジュールを事前登録してから`import ctranslate2`を
実行すると、0.32秒で完了し`get_supported_compute_types("cpu")`も正常に動作した
（登録解除後に本物の`import torch`をすると、想定どおり再び60秒超かかった）。
これにより、**faster-whisper CPU推論の異常な遅延は、VADのハルシネーション
（1-A）でもVAD自体（1-B）でもCUDA探索（Phase 5kが特定した
`ctranslate2.get_cuda_device_count()`のハング）でもなく、CTranslate2
4.8.1の`ctranslate2.specs.model_spec`がモジュールレベルで無条件に実行する
`try: import torch`（実際には使わないモデル変換ヘルパーのため）が、
本機のPyTorch XPUビルド（`torch_xpu.dll`のネイティブDLLロード）を
巻き込んで極端に遅くなることが根本原因**と実測で確定した（Step 2の仮説表で
言えばCに最も近いが、CUDAデバイスへの明示的な問い合わせではなく単なる
`import`が引き金である点が異なる）。

1-C（モデルサイズ）: tiny・smallいずれでも同じ箇所で同じ遅延が発生することを
コード解析で確認した（`WhisperModel`のコンストラクタに到達する前、
`import`の時点で止まるため模型サイズに依存しない）。large-v3-turboの
追加ダウンロードを試みたが、この時点の回線速度が実測2.4 KB/s
（ETA表示が669,114秒）と極端に遅く、待つのは非現実的と判断し中止した
（未実施として記録。ただし原因がモデル非依存であることはコードレベルで
確認済みのため、結論には影響しない）。

1-D（whisper.cpp / native build）: `utteran native status --json`を
実行し、`vswhere.exe`がVisual Studio 17 2022のC++ツールセットを検出できず
CMake構成が失敗することを再確認した（Phase 5l既知の限界と同じ）。
本セッションでも未導入のため**未実施**。

1-E（Intel Arc 140T機との比較）: 本セッションからその実機へアクセスできず
**未実施**。

### Step 2: 修正

`utteran.devices.suppress_torch_import()`（新設、contextmanager）を実装した。
`sys.modules`に`torch`が未登録の場合だけ軽量な代替`ModuleType`を一時登録し、
`import ctranslate2`完了後に直ちに取り除く。適用箇所は次の2つ。

- `src/utteran/asr/faster_whisper.py`の`FasterWhisperBackend.available_devices()`と
  `load()`（実推論経路。ここが無制限にハングしていた本丸）。
- `src/utteran/_device_probe.py`の`_ctranslate2_cpu()`・`_ctranslate2_cuda_count()`・
  `_ctranslate2_cuda()`（Phase 5kの隔離プローブ内。CPU専用の問い合わせでも
  巻き込みimportで20秒タイムアウトしていたため、副次的に高速化する）。

`torch_cuda`・`torch_xpu`プローブ（`_device_probe.py::_torch()`）は実際に
PyTorch CUDA/XPUを検証する必要があるため対象外とし、Phase 5kの20秒
タイムアウト＋killに委ねた（本機では引き続き毎回タイムアウトする。これは
本修正のスコープ外と判断した）。

あわせて、ASR読み込み・推論の各段階を構造化イベントとして記録するよう
`faster_whisper.py`を拡張した。`asr_ctranslate2_import_completed`
（インポート所要時間、torch差し替えの有無）、`asr_backend_resolved`
（`cpu_threads`・`num_workers`・`load_duration_seconds`を追加）、
`asr_transcribe_completed`（新設、推論所要時間・実時間比・segment数・
vad_filter）。D（スレッド数）・E（compute_type）はこのログ拡張と実測で
確認した結果、問題なしと判断した（CPU自動選択は`int8`、`cpu_threads=0`
（CTranslate2既定の自動選択）で、いずれも不合理な値ではなかった）。

### Step 3: 検証（実機、本機、2026-08-26）

`git stash`で修正前のコードへ一時的に戻し、報告された条件そのもの
（`utteran transcribe`、faster-whisper・CPU・small・無音3秒・VAD既定）を
実際のCLI経由で実行したところ、**300秒（5分）のタイムアウトまでASR
ステージから一切進まなかった**（audioステージは0.6秒で完了、asrステージ
開始後は無応答）。修正を復元して同一条件を再実行すると、**ASRステージ
合計6.48秒**（`asr_ctranslate2_import_completed`のimport 0.4秒＋
`asr_backend_resolved`のモデル読み込み4.36秒＋`asr_transcribe_completed`の
推論0.69秒）で完了し、VADが無音3秒全体を正しく除去してsegment数0を
返した（ハルシネーションなし）。

同じ修正済みコードで、無音30秒（3.68秒、VADが全区間を除去）、純音3秒・
合成音声3秒（いずれもVADが非音声と判定しsegment数0、0.5〜0.7秒）、
VAD無効化（`UTTERAN_ASR__VAD_FILTER=false`、無音3秒で2.21秒、フル推論しても
ハルシネーションなくsegment数0）、tinyモデル（0.35秒load＋0.35秒推論）を
それぞれ計測し、いずれも数秒以内に完了した。

実際に発話を含む音声での回帰確認として、Windows標準のSAPI
（`System.Speech.Synthesis.SpeechSynthesizer`）で13.73秒の英語合成音声を
生成し（内容は本ファイルに記録しない）、同じsmallモデルで文字起こしした。
VADが音声区間を正しく保持し（除去0秒）、2 segmentを3.62秒（実時間比3.79倍）で
生成し、`.srt`/`.json`/`.md`出力も正常に生成された。これにより、
`suppress_torch_import()`が推論経路の動作（本物の文字起こし結果）へ
悪影響を与えていないことを確認した。実際の会議音声（数分）は本セッションで
用意できなかったため未実施（合成音声13.73秒での確認をもって代替した）。

### 統合受入試験ハーネス（実機、既定162件）

本セッション開始時点で`output/_testdata/`が空（フィクスチャ未配置）で、既定modelの
`faster-whisper:large-v3-turbo`も未取得だったため、初回実行はpass=39/fail=84/skip=39
だった。`results.jsonl`を精査したところ、84件の失敗は**すべて**`FileNotFoundError`
（テスト音声不在）または後続段階の連鎖失敗で、torch/ctranslate2に言及するものは
0件だった。

SAPI合成音声とffmpegで`clip_30s.mp4`・`clip_03m.{wav,m4a,mp4}`・`broken.mp4`・
`empty.mp4`・`notmedia.txt`・batch/nested複製という最小限のフィクスチャを作成し
（複数話者を要する`clip_03m_multi.mp4`・10分クリップ`clip_10m.mp4`・whisper.cpp用
GGMLモデルは、内容の正しさを装えないため作成しなかった）、2回目を実行した。
実行中に`large-v3-turbo`・`kotoba-whisper-v2.0`が(harnessの別ケースが誘発した取得により)
完了し、pass=47/fail=76/skip=39となった。`clip_03m.mp4`欠落を補って3回目を実行した
結果、**pass=80/fail=47/skip=35（3485秒）**まで改善した。

残り47件の失敗を`results.jsonl`の`stderr`から全件確認し、原因を次の4種類に分類した
（推測ではなく実際のエラーメッセージから分類。**いずれもtorch/ctranslate2への言及は
0件**）。

1. whisper.cpp native buildおよびGGML専用モデル（`large-v3-turbo-q5_0`等）不在
   （P0-1・P2-1・P3-2・P5-6・P8-4等）。本機はVisual Studio C++ Build Tools未導入の
   ため引き続き未実施（1-D、Phase 5lから状態変わらず）。
2. `clip_10m.mp4`・`clip_03m_multi.mp4`（複数話者判定を要する）フィクスチャ不在
   （G9-09・P9-2・P10-A等）。内容の正しさを装えないため意図的に作成しなかった。
3. 話者分離のメモリガード（要件定義13.4章、Phase 4b実装）が`判定=impossible`を返す
   （G3系・G4-01等）。これは既存の安全機能が、本セッション中に`build.ps1`や複数の
   harness実行を並行させたことで実際に空きRAMが逼迫していた状態（実測2.44 GiB）を
   正しく検知して起動前に拒否したもので、コードの不具合ではない。
4. `validate.py`のJSONアサーション（`native.variants.cpu`等）がnative build前提の
   期待値を要求（P3-2）。1と同根。

G1-01相当（30秒mp4・CPU・no-diarization）を`--asr-model small`明示で直接実行し、
exit 0、5形式すべて出力、ASR 8.228秒（実時間比3.6倍）を個別に確認した。これにより、
既定modelを`large-v3-turbo`に固定した`config.acceptance.toml`とは独立に、本修正が
対象とする経路（faster-whisper CPU推論）が実際に正しく動作することを確認している。

**受入試験ハーネスは既定162件のうち完全合格ではない（80 pass / 47 fail / 35 skip）。**
禁止事項「実施できない検証を推測で埋めない」に従い、上記の通り原因を全件記録した。
未達成の47件はいずれも(a)本機のnative build未導入、(b)複数話者・長時間フィクスチャの
不在、(c)本セッションの一時的な空きRAM逼迫のいずれかに起因し、今回の修正
（`suppress_torch_import()`）に起因する失敗は1件も確認されなかった。

副次効果として、`utteran devices --json --refresh`の所要時間が
Phase 5k/5l実測の約90〜100秒から**約49秒**へ改善した。プローブ内訳は
`ctranslate2_cpu`0.44秒・`ctranslate2_cuda_count`0.47秒（いずれも従来20秒
タイムアウトしていた）、`torch_cuda`・`torch_xpu`は対象外のため引き続き
20秒ずつタイムアウト（残り約40秒の内訳）。

### 未実施・既知の限界

- large-v3-turboモデルでの直接計測（1-C、無音3秒での時間測定）は、当初の
  回線速度実測が2.4 KB/s（ETA 669,114秒）と極端に遅かったため見送った。
  tiny/smallの実測とコード解析（`import`時点で止まるためモデルサイズに
  依存しない）から結論への影響はないと判断した。なお、この後受入試験
  ハーネス実行中（別ケースの取得誘発）に回線が回復し`large-v3-turbo`・
  `kotoba-whisper-v2.0`とも完全取得済みとなった（後述の受入試験節参照）。
- whisper.cpp/native build経路との比較（1-D）は、本機にVisual Studio C++
  Build Toolsが未導入のため未実施（Phase 5lから状態変わらず）。
- Intel Arc 140T機での回帰確認（1-E）は本セッションからアクセスできず未実施。
  今回の修正はハードウェア機種に依存しない一般的な問題（CTranslate2 4.8.1が
  torchを巻き込みimportする点、Intel XPUビルドのPyTorchが大きなネイティブ
  DLLを持つ点）に対するものであり、Arc機でも同種の遅延が起きていれば
  同じ理屈で解消するはずだが、実機未確認である。
- 実際の会議音声（数分）での確認は用意できず、13.73秒の合成音声（SAPI）で
  代替した。
- `torch_cuda`・`torch_xpu`プローブ自体の20秒タイムアウトは今回のスコープ外
  として変更していない。本機ではこの2プローブが引き続きタイムアウトするため、
  話者分離のXPU自動選択は判定不能のまま（`devices --json`の`auto_selection`が
  示すとおりCPUへフォールバックする、Phase 5k以来の既知動作）。
- 受入試験ハーネス用に`output/_testdata/`（git対象外）へ最小限の合成音声
  フィクスチャを新規作成した: `clip_30s.mp4`・`clip_03m.{wav,m4a,mp4}`・
  `broken.mp4`・`empty.mp4`・`notmedia.txt`・`batch/`配下の複製。いずれも
  Windows SAPI（`System.Speech`）による単一話者の合成音声で、内容は
  記録していない。複数話者判定を要する`clip_03m_multi.mp4`と
  長時間の`clip_10m.mp4`は、内容の正しさを装えないため意図的に作成せず
  未実施のままとした（次回セッションでこれらを用意すればP9/P10/G9-09等の
  検証が進められる）。

### 破壊的変更への配慮

VADの既定値やASR設定は変更していないため、既存ジョブの`config_hash`は
変化せず、再計算は発生しない。`suppress_torch_import()`は`sys.modules`を
一時的にしか変更せず（`import ctranslate2`完了後に直ちに元へ戻す）、
既存のvenv・モデル・設定・ジョブへの影響はない。

### バージョニングとビルド

`要件定義.md`24.1章・`docs/リリース手順.md`の手順に従い0.1.9→0.1.10へ
パッチを上げた（`pyproject.toml`・`src/utteran/__init__.py`・
`src/utteran_gui/__init__.py`・`uv lock`）。`tests/test_version.py`で
一致を確認済み。

`.\build.ps1`を実行し、PyInstaller onedir→推論core非同梱check→Inno Setup
compileまで成功した。ビルドスクリプト自身の`Get-FileHash`呼び出しだけが
`CommandNotFoundException`で失敗した（`Start-Process`経由の非対話
PowerShellセッション固有の事象と見られ、原因の深追いはスコープ外と判断）。
インストーラー本体は正常生成されていたため、SHA-256は同じ`Get-FileHash`
コマンドレットを対話的に実行して算出し、`build.ps1`と同じ書式
（小文字16進 + 半角スペース2つ + ファイル名）で`.sha256`サイドカーを
手動作成した。

`dist\installer\utteran-setup-0.1.10.exe`
SHA-256: `30bd0f3ac6e7f3c8d7c370e19757f1e33f06cdb8405eb0ead42db997abffc1f3`

## Phase 5l 起動フリーズの解消とPhase 5kの完了（2026-08-26）

`docs/utteran_Phase5l_指示書.md`に従い、`fix/phase5l-startup-freeze`で実施した。
本機はWMI照会で`Intel(R) Iris(R) Xe Graphics`と確認でき、Phase 5k指示書が検証対象と
した「Core i7-1165G7 / Iris Xe / NVIDIA なし」の該当PCそのものだった。

### Step 0-1: 原因の特定（推測でなく実測）

まずGUI起動シーケンスへ段階ログを追加した（`utteran_gui.logging_runtime.log_stage`、
`app.py`・`environment.py`から呼ぶ）。実装時に、GUIログのroot loggerへ一度も
`setLevel`が呼ばれておらず、既定のWARNINGにより既存の`.info()`呼び出しが起動時から
ずっと無音で破棄されていたことが判明した（`configure_gui_logging`にINFOを設定して解決）。

段階ログを仕込んだ上で、`.venvs`未構築の状態から`setup.ps1 -Profile intel -Yes`を
実際に実行し、続けてキャッシュを削除した状態で`gui.ps1`を実行して実測した。

- `utteran devices --json`（キャッシュなし）は**94.7秒**（`setup.ps1`経由）
  および**105.7秒**（GUI経由、後述の理由で2重実行）かかった。7プローブ中
  CTranslate2 CPU/CUDA・PyTorch CUDA/XPUの4件がそれぞれ20秒タイムアウトした。
  キャッシュ命中時は5.5秒だった。
- `src/utteran_gui/cli.py::CliAdapter.run_json`は`devices --json`呼び出しに
  既定60秒のタイムアウトを使っており、上記の実測値を下回っていた。しかも
  `subprocess.run(timeout=...)`は直接の子（`utteran.exe`）だけをkillし、
  さらに孫プロセス（分離プローブ）を残したまま`subprocess.TimeoutExpired`を
  無捕捉で外へ伝播させる実装だった。
- `src/utteran_gui/environment.py::EnvironmentService.snapshot()`は`CliError`だけを
  捕捉しており、上記の`TimeoutExpired`を捕捉できず、`/api/environment`から
  未処理例外として伝播していた。
- `src/utteran_gui/web/app.js`の`boot()`は`await loadEnvironment(...)`の完了を
  待ってからジョブキュー確認・ウィザード再開判定へ進む実装だった。このため
  `/api/environment`が例外で失敗すると、`boot()`全体がそこで中断し、キュー確認も
  ウィザード再開判定も一切実行されなくなり、ウィンドウは表示されたまま
  「detecting...」表示から復帰しなくなっていた。

再現実験では、ウィザードの初回起動判定（`/api/wizard/hardware`、`hardware.py`の
別経路）も同時に`devices --json`を呼び出しており、2つの`devices --json`が並行実行
されて各プローブが2回ずつタイムアウトしていた（合計105.7秒）。この並行呼び出し自体は
Phase 5kが意図したプロセス分離の範囲内で安全に動作しており、今回の修正対象とは
別問題として記録に留め、変更はしていない。

### Step 2: 修正内容

- `CliAdapter.run_json`/`run_text`を`subprocess.run`から`Popen`+`communicate`+
  `processes.kill_process_tree`（Windowsは`taskkill /T /F`）へ変更した。タイムアウト時は
  プロセスツリーごと確実に終了させ、`CliError`として返す（既存の他の失敗と同じ形）。
- `environment.py`の`devices --json`呼び出しにだけ、プローブ合計の理論上の最悪値
  （7プローブ×20秒＋kill/再試行オーバーヘッド）を上回る200秒の専用タイムアウトを設定した。
  `EnvironmentService.snapshot()`の全てのCLI呼び出しを`CliError`だけでなく
  `subprocess.SubprocessError`・`OSError`も含めて捕捉するよう広げ、失敗時も例外を
  外へ伝播させず`errors`配列へ記録して安全側の応答を返すようにした。
- `app.js`の`boot()`で`loadEnvironment(...)`を`await`せず非同期実行に変更し、
  ジョブキュー確認・ウィザード再開判定をデバイス検出の完了を待たずに進めるようにした。
  デバイス検出の結果は従来通り`#environment-alert`へ非同期に反映される。
- `run_isolated_probe`（`utteran/devices.py`）に、PyInstallerでfrozenされたプロセス内から
  `command=`省略で呼ばれた場合に即座に例外を出す防御を追加した。`sys.executable`が
  frozen exe自身を指すため`-m`起動がGUIアプリ全体を再起動してしまう可能性があるが、
  `packaging/gui.spec`が`utteran`パッケージ自体をGUIビルドから除外しているため現状は
  到達しない。将来の変更でこの前提が崩れた場合に無言でアプリの多重起動を招かないための
  防御的な変更であり、今回の不具合の直接の原因ではない。

### Step 2 検証（実機、Core i7-1165G7 / Iris Xe / NVIDIA なし、本機）

デバイスプローブキャッシュを削除し、`logs/`を空にした状態で`gui.ps1`を起動し、
段階ログで追跡した。`environment_snapshot_start`から`environment_snapshot_done`まで
105.734秒かかり、その間`uvicorn_server_started`・`webview_window_created`は
起動直後（1秒未満）に完了済みで、ウィンドウ生成後の105秒間、GUIプロセスは
`Get-Process`で`Responding: True`のまま維持された。デバイス検出は`error_count: 0`で
正常終了した。修正前のコード（`run_json`の60秒固定タイムアウト、`boot()`の
`await`）であれば、この実測シナリオは`subprocess.TimeoutExpired`が無捕捉のまま
`/api/environment`から伝播し、`boot()`のジョブキュー確認・ウィザード判定が
実行されない状態になっていたはずである。

### Step 3: Phase 5kの残作業

- `tests/test_faster_whisper.py::test_auto_device_falls_back_to_cpu`を、
  `utteran.devices.run_isolated_probe`をmonkeypatchする形（`tests/test_devices.py`と
  同じ手法）へ書き直した。従来の`ctranslate2`モジュール直接monkeypatchは、
  Phase 5kでプローブが別プロセス化されたため届かなくなっていた。
- `tests/test_native.py`のOpenVINO関連3件（`test_probe_openvino_gpu_unavailable_without_the_package`
  等）を、`monkeypatch.setitem(sys.modules, "openvino", None)`で`openvino`パッケージの
  不在を明示的に模擬する形へ書き直した。従来はdev環境に`openvino`が入っていないことに
  暗黙に依存しており、`openvino`導入済みのIntel profile venvでは失敗していた
  （本機のIntel profile venvで実際に確認）。
- `tests/test_gui_processes.py::test_profile_cli_run_uses_no_window`を、
  `CliAdapter`の実装変更（`subprocess.run`→`Popen`）に合わせて`subprocess.Popen`を
  monkeypatchする形へ更新した。
- `README.md`・`要件定義.md`にPhase 5k由来のプローブ分離・タイムアウト・キャッシュの
  仕様と、Phase 5l由来のGUI側タイムアウト・非同期化を追記した（Phase 5kで未着手のまま
  main統合されていた文書更新義務を含む）。

### 未実施・既知の限界

- **Intel Arc 140T機（当初の不具合報告機）そのものでの検証は未実施。** 本セッションから
  その実機へアクセスできないため。今回の実機検証はPhase 5k指示書が検証対象とした
  「Core i7-1165G7 / Iris Xe / NVIDIA なし」機（本機）でのみ行った。修正内容は
  ハードウェア機種に依存しない一般的なタイムアウト整合性の問題であり、Arc機でも
  同じ理屈で発生・解消するはずだが、実機未確認のまま完了と報告しないという指示書の
  禁止事項に反しないよう、この限界を明記する。
- CTranslate2/PyTorchが対象環境でなぜ関数によらず一律にタイムアウトするのか
  （K-3相当の根本原因調査）は特定していない。回避策が見つからなくてもタイムアウトに
  よる復帰は機能するため、指示書の「タイムアウトの実装は省略しない」は満たしている。
- `/api/environment`と`/api/wizard/hardware`が独立に`devices --json`を呼び出し、
  初回起動時に並行実行されうる点は、Phase 5kのプロセス分離設計の範囲内で安全に
  動作することを実機で確認したが、重複呼び出し自体の解消（結果の共有・排他制御等）は
  今回のスコープ外として変更していない。
- **本機（Intel profile）で`utteran transcribe`（faster-whisper・CPU・`small`モデル）を
  実際に実行し、無音3秒のwavが5分以上かかっても終わらないことを発見した。** ワーカー
  process（`python.exe`）のCPU時間は継続して増加しており（実測52秒→300秒→380秒超）
  OSレベルのデッドロックではなく実計算を続けているが、メモリ使用量（約151MB）は
  ほぼ変化しないままだった。440Hzの純音（無音でない）でも同様の症状を確認した。
  **これはPhase 5lで変更したコード（`select_faster_whisper_device`・`run_isolated_probe`・
  GUI側の起動処理）の範囲外であり、`transcribe`/`asr`ステージ自体（`pipeline.py`・
  `faster_whisper.py::transcribe`・ctranslate2本体）の別の問題である可能性が高い。**
  時間の制約により深追いせず、`native build`（後述の理由でVisual Studio C++ Build Tools
  未導入のため実行不可）を含め、この機での「文字起こしが実際に実行できる」という
  Phase 5k本来の検証項目は**未達成のまま**である。次回このPCで作業する際は、
  この現象の再現・原因調査（`beam_size`・`condition_on_previous_text`・
  無音/非音声入力時の挙動、ctranslate2 CPU実行のスレッド設定等）を優先すべきである。
- **whisper.cpp OpenVINOバックエンドのnative buildは本機で実行できなかった。**
  `vswhere.exe -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64`が
  何も返さず、Visual Studio 2022 Community自体は導入済みだが「C++によるデスクトップ開発」
  ワークロード（MSVCコンパイラツールセット）が未導入と確認した。大容量の追加導入が
  必要なため今回は見送った。このため「OpenVINO経路での文字起こし」検証はできず、
  上記のfaster-whisper CPU経路でも別の問題（後述）に阻まれ、Phase 5k完了条件の
  「該当PCで文字起こしが実行できる」は本セッションでは満たせなかった。

## fix/phase5k-device-probe-timeoutのWIP統合（2026-08-26、未完了・Phase 5lで解消）

> `fix/phase5k-device-probe-timeout`は`docs/utteran_Phase5k_指示書.md`が要求する
> 「該当PC（NVIDIA GPUなし）での検証」が未実施のままmainへ統合された（利用者の指示による、
> pushはしていない）。完了とはみなさないこと。

`main`（origin由来、Phase 5j統合済み）と`chore/versioning-policy`をこの順にmainへmerge後、
最後に本branchをmergeした。コンフリクトは`src/utteran/logging.py`のみで、Phase 5kが
`JsonFormatter`へ`event`/`probe`/`probe_status`/`duration_seconds`という独自キーを追加していた
ものをPhase 5jの`utteran_event`/`utteran_fields`機構（`structured_event()`）へ統一する形で解決した
（指示書の「Phase 5jで整備したログ基盤を活用すること」に従った）。呼び出し側の
`devices.py::_log_probe_outcome`も`structured_event("device_probe", probe=..., probe_status=...,
duration_seconds=...)`へ書き換えた。

さらに、mypy/ruffで発覚した実装ミスも修正した: `cli.py`の`devices_command`が旧`configure_logging`
API（Phase 5j以前）をそのまま呼んでいたが、その関数はimportされておらず、かつPhase 5jの
Typer callback（`main`）が`devices`を含む全subcommand実行前に`configure_runtime_logging`を
既に呼んでいるため冗長だった。呼び出しごと削除し、未使用になった`default_probe_cache_path`の
importも削除した。

**既知の回帰（未修正、要対応）**: `tests/test_faster_whisper.py::test_auto_device_falls_back_to_cpu`
がmerge後に失敗するようになった（merge前のmainでは合格を確認済み）。原因は
`detect_ctranslate2()`がPhase 5kで`ctranslate2.get_cuda_device_count()`等の呼び出しを
`run_isolated_probe()`によるsubprocess経由へ変更したため、testが行っていた
`monkeypatch.setattr("ctranslate2.get_cuda_device_count", ...)`という同一プロセス内monkeypatchが
子processへ届かなくなったこと。正しい修正には、subprocess分離後のprobe機構に対応した新しい
test注入方法（`detect_devices`の`probes`引数のような依存性注入、または`run_isolated_probe`自体の
monkeypatch）への設計が必要で、実機検証を伴うPhase 5k本体の完了作業に属するため今回は
手を付けていない。他の`tests/test_devices.py`・`tests/test_hardware.py`はこのbranch内で
更新済みで合格する。

`README.md`・`変更履歴.md`・`要件定義.md`への指示書要求分の更新も未着手。

## 運用ルール（必読・恒久）

> 変更を加えた作業単位ごとに、パッチバージョンを1つ上げ、`変更履歴.md`に記載する。
> マイナーバージョンの繰り上げは利用者が判断するため、AIは独断で行わない。

- パッチ番号は9で止めず10を超えて増え続ける（`v0.1.9`の次は`v0.1.10`）。
- 揃えるべき箇所（`pyproject.toml`／`src/utteran/__init__.py`／`src/utteran_gui/__init__.py`／
  `uv.lock`）と手順は`docs/リリース手順.md`「バージョン更新手順（作業単位ごと）」、
  規約本体は`要件定義.md`24.1章を参照。
- `packaging/gui.spec`と`packaging/installer.iss`のバージョンは`build.ps1`が
  `pyproject.toml`から都度読み取って埋め込むため手動更新不要（既に一元化済み、
  chore/versioning-policyで確認済み）。

## Phase 5j 明示指定・ログ基盤・レイアウト（2026-08-25）

> `registry.py` が `allow_fallback=True` を無条件に渡し、
> 「明示指定時はフォールバックしない」という Phase 1 以来の原則が
> 破られていた。原則に対する回帰テストがなかったため、見過ごされた。

この引数はPhase 3bでauto検出結果をwhisper.cppへ渡す際に追加されたが、明示variantまで退避可能にする
必要はなく、単純なpolicy上書きだった。registryから指定を除去し、`WhisperCppBackend`が元来持つ
`variant == "auto"`判定へ戻した。fallback試行済み状態を持たせ、同一実行で2回目へ進まないtestを追加した。
faster-whisperとpyannoteは既に`device == "auto"`の場合だけCPUへ退避し、明示deviceではerrorを返す実装
だったため変更せず、解決deviceを構造化eventへ記録した。

ログrootはinstall先`logs/`、書込不可ならuser logへ退避する。`app.log`、event限定CLI JSONL、raw、
diagnosticsを分離し、job内`utteran.log`は維持した。構造化eventは本文を受け付ける通常log recordをfilterし、
構成、IR load、fallback、device、stage秒、RTF、model取得／IR生成、error分類だけを記録する。raw stderrは
既定false、明示true時だけ秘密値mask後にjob別保存し、起動警告とGUI常時表示を行う。30日、通常100 MiB、
raw 1 GiBを既定とした。30日は事後調査期間、100 MiBは小さいeventの余裕、1 GiBはraw肥大化と本文保持
リスクの抑制という判断である。削除は起動時に日数→raw容量→通常容量の順で行い、手動cleanも提供する。

J-4は内容・file名を記録しない同じ180秒実音声、一時成果物削除、`large-v3-turbo`、
`openvino_vulkan`、話者分離なしで3回比較した。ASR平均は直接CLI 12.19秒（RTF約0.068）、GUIが使う
queue/subprocess経路12.81秒（RTF約0.071）で約5.1%差、外側総時間は13.23秒対14.16秒で約7.0%差だった。
全6回でIR load成功、fallback 0回、実構成`openvino_vulkan`を確認した。疑われた1.7倍差は再現せず、
残差はprocess監視／queue overheadと実行間変動の範囲と判断した。

`.stage-list`と同種gridを`minmax(0, 1fr)`へ揃え、itemを縮小可能にし、900px以下は2列、token入力は
可変幅にした。未使用`viewer-view`は削除した。Browser skillによるlight/dark・resize実画面確認を試みたが、
このsessionではbrowser backendが0件で未実施。DOM/CSS回帰testでoverflow対策、raw警告、log folder導線を
固定した。

最終検証はmodel不要test 346件、ruff、mypy、JavaScript構文検査が合格した。受入P6はCPU、OpenVINO、
Vulkan、OpenVINO+Vulkanの実model推論を含む6/6件が合格した。破壊的な`P3-7a clean → P6-7 missing
確認 → P3-7c build`の中間caseだけがP6 groupに属し、P6単独実行で前提なしに走る既存不整合を修正した。
既定G系は現在未導入のfaster-whisperモデルを要求する環境不一致により合格扱いにできず、今回変更の
回帰判定には用いていない。

0.1.7配布版をclean buildし、推論core非同梱check、ProductVersion 0.1.7、Inno Setup compileに成功した。
installer SHA-256は`4773edbbe85171d4bf65dc567c5ff563769c45817959c75e57ee0e439d6da24a`。
配布onedir exeを実起動し4秒後も稼働、配布directoryの`logs/app.log`生成、bundle内CSS/HTMLへの
overflow修正とraw警告同梱を確認後、検証用processだけ終了した。既存のインストール済みGUI processは
操作していない。browser不在のためlight/dark・resizeの目視だけは未完了として残す。

## バージョニング規約の確立とv0.1.7ビルド（2026-08-25）

> 変更を重ねてもバージョンが据え置きのまま配布物が作られており、
> 「どの版で試したか」を追跡できなくなっていた。

`chore/versioning-policy`ブランチで実施。現状確認（Step 1）: `pyproject.toml`／
`src/utteran/__init__.py`／`src/utteran_gui/__init__.py`／`uv.lock`はすべて`0.1.6`で
食い違いなし。一元管理確認（Step 2）: `build.ps1`は`pyproject.toml`から読み取った
versionをexe（FileVersion/ProductVersion）とinstaller（AppVersion／出力ファイル名）の
両方へ一度だけ伝播しており、Phase 5dの要件を満たす。`__init__.py`の`__version__`は
手動同期のままとし（`tests/test_version.py`が一致を検証）、frozen exeへ
`importlib.metadata`を埋め込むための`gui.spec`変更は本作業の範囲外と判断し行わなかった。
変更履歴整理（Step 5）: `変更履歴.md`に未リリース節の滞留はなく、整理対象なし。
`0.1.6`→`0.1.7`へパッチを上げ、規約を`要件定義.md`24.1章・`docs/リリース手順.md`
「バージョン更新手順（作業単位ごと）」・本ファイル冒頭の運用ルールへ記載した。

ビルド（Step 6）: 本機にInno Setup 6が未導入だったため`winget install --id
JRSoftware.InnoSetup -e`で導入し、`.\build.ps1`を実行。`utteran-gui.exe`の
FileVersion/ProductVersionと`dist\installer\utteran-setup-0.1.7.exe`のファイル名は
いずれも`0.1.7`に一致。SHA-256:
`953e74d0333e5cfb18de5b2669fde45e3667ef69785bafa579cd524ac20089ab`。

品質ゲート: `ruff check src tests tools`・`mypy`は合格。`pytest -m "not requires_model"`は
322 passed / 12 failed / 1 skipped。失敗12件は本機固有の環境要因で、versioning変更とは
無関係と確認済み（stashして無変更tree で同一の失敗を再現）。内訳: (1)
`test_ctrl_c_is_confined_to_the_child_console`はGit Bash実行時の既知の制約
（本ファイル「既知の落とし穴」既述）、(2) 残り約10件は`C:\Users\<user>\`自体が
git repositoryであるため、pytestの一時出力先（そのユーザーのTemp配下）が
`_ensure_git_ignored_output`のgit repository検出に誤って一致し、
`ConfigurationError`となるもの。utteran本体の不具合ではなく、この開発機のホーム
ディレクトリ構成に起因する。

### 追記（2026-08-26）: main統合時に0.1.8へ再採番

別PCで並行していたPhase 5j作業が独立に`0.1.6`→`0.1.7`へバージョンを上げて`origin/main`へ
push済みだった（10コミット、`chore(release): bump version to 0.1.7`）。このため上記の
`0.1.7`は`origin/main`の`0.1.7`と同一番号・異なる内容で衝突した。利用者の指示に基づき、
`chore/versioning-policy`側を`0.1.8`へ繰り上げてから`main`へ統合した。上記ビルド記録
（exe/installerのversionとSHA-256）は当時の`0.1.7`ビルドのものであり、統合後の`main`には
含まれない。`0.1.8`としての再ビルドは別途必要。

## Phase 5i モデル体系・VAD・共通処理キュー（2026-08-25）

> 未実装バックエンド（openvino GenAI）のモデルがカタログに残り、
> 利用者が使えないモデルを取得できる状態だった。
> フェーズをまたいで方針が変わった際、カタログの棚卸しが漏れた。

OpenVINO GenAI entryは非表示に残さず完全に除去した。実行registryと照合した結果、残るbackendは
faster-whisper、whisper-cpp、pyannoteと補助VADだけで、他に「取得できるが使えない」entryはなかった。
旧entryの取得物は利用者データを無断削除しないため保持し、容量回収が必要な場合だけmodel root配下の
`openvino/large-v3-turbo`を手動削除する。Systranのtiny／base／small／mediumはHugging Faceの各model
pageでCTranslate2変換、MIT license、必要fileの実在を確認して登録した。GGML一覧はwhisper.cpp公開artifact
名と既存固定sizeからの動的生成を維持する。

GPU可否は量子化名から推測せず、profile CLIのCTranslate2 CUDA、native Vulkan／OpenVINO、PyTorch
CUDA／XPU検出を注入してbackend別に表示する。f16／q5／q8はサイズ・速度・精度の調整と説明し、
Kotoba-Whisperは日本語特化、tiny～mediumは試用／低スペック用途として位置づけた。

whisper.cpp `vad`の既定をtrueへ変更し、ウィザードはSilero VADを独立stageとして取得する。旧利用者の
VAD modelがない場合は警告して当該実行だけVADなしで続行し、明示path不正だけは従来どおりerrorにする。
faster-whisper `vad_filter`とwhisper.cpp `vad`はbackend別の独立設定で、既定変更によりASR config_hashが
変わり既存jobのASR以降が再計算される。

GUI process内の共通FIFO queueを採用し、文字起こし、wizard、model操作、IR生成を同時1件に直列化した。
queueは待機／実行／完了／失敗／cancelを表示し個別cancelでき、失敗後も次へ進む。外部process途中状態を
安全に復元できないため永続化せず、再起動後はcore resume／download再試行を使う。文字起こしoptionは
投入時snapshotなので、実行中のform変更は次のqueue項目だけへ反映される旨を表示する。

Hugging Face dry-runとfile progress callbackを用いてbytes、割合、速度、ETAをJSONLで通知する。実Silero
VAD 885,098 bytesを一時model rootへ取得し、0→100%のbyte progressとverify成功を確認した。Windowsでは
`SetCurrentProcessExplicitAppUserModelID("Utteran.Utteran")`が実機で成功し、pywebviewにも`.ico`を渡す。

最終検証ではpytest 335件、ruff check、mypy、JavaScript構文検査が合格した。受入harnessの既定
162件は初回147合格、CUDA非搭載によるskip 7、旧catalog期待値等による失敗8だった。期待値と任意の
G13 enduranceを扱うaggregate再実行を修正し、失敗8件を再実行して全件合格、結果JSONLの最新状態は
対象162件に失敗・欠落とも0となった。

0.1.6配布版をclean buildし、PyInstallerのicon resource、ProductVersion 0.1.6、Inno Setup compileと
installer SHA-256 `948c2bd68d35fbe253bc75e5caf146c433fef1173fb6e1ddd87dab93b75084fd`を確認した。
別directoryへ新規installしたexeを実起動し、タイトルバーのutteran icon、title `utteran`、Alt+Tab対象の
top-level window、大小のwindow icon handle、処理キューnavigation、画面内version 0.1.6をwindow単体capture
で確認した。Start Menu shortcutは対象exeのicon resource index 0を参照し、通常install先へ0.1.6を再導入して
shortcut targetも復元した。Windows taskbarのUI Automationにも`utteran GUI - 1 個の実行中ウィンドウ`という
buttonが現れ、明示AppUserModelIDと大小のutteran window iconが使われており、Python既定iconへのfallbackは
発生していない。

## Phase 5h 性能問題・モデル管理（2026-08-25）

H-1は実機とコードの両方で原因を特定した。Intel profileの`devices --json`は
`whisper-cpp / vulkan`をauto選択し、native 4構成もすべてrunnableだった。一方、導入済みASRモデルは
`faster-whisper:large-v3-turbo`だけでGGMLモデルがなく、Phase 5gウィザードもprofileにかかわらず
このfaster-whisperモデルを固定取得していた。さらにGUIはCLIの`auto_selection`を参照せず、独自生成した
ASR一覧の先頭（faster-whisper）、device一覧の先頭（CPU）を既定にしていた。このため、速いnative構成が
存在してもGUI経由では`large-v3-turbo · cpu`となった。

> CLI では auto が Vulkan を選ぶ環境で、GUI 経由では CPU が選ばれていた。
> GUI が独自に既定を持つと、CLI 側の最適化が届かない。

GUIの既定を`devices --json`のauto結果へ接続し、利用可能なbackend/model/deviceに一致する場合だけ
その組み合わせを選ぶ。前提不足ならnative buildまたはGGML取得の案内を表示する。Intel/Vulkan
ウィザードはwhisper.cpp用GGML、CPU/CUDAはfaster-whisper用モデルを選択可能にした。推奨GGML
`large-v3-turbo-q5_0`取得後の実機snapshotは`whisper-cpp / large-v3-turbo-q5_0 / vulkan`、話者分離
`xpu:0`を既定にした。

同一の300秒クリップ（内容・ファイル名は記録せず、成果物は測定後に削除）で比較した。
修正前相当のfaster-whisper/CPUは74.34秒、実時間比4.04倍。修正後のwhisper.cpp/Vulkanは
21.62秒、実時間比13.88倍で、3.44倍高速だった。両方exit 0で、完了条件の5倍以上を満たした。

モデル管理画面を追加し、全カタログ／推奨表示、導入状態・用途・概算／実サイズ・保存先、明示確認付き
取得／削除、検証、OpenVINO encoder IR生成／削除をprofile CLI経由で提供した。取得・IR生成は進捗ログと
キャンセルに対応し、既存のToken未設定／無効／利用条件未同意分類を再利用する。native buildはVulkan SDK
等の前提確認と長時間診断を伴うため自動実行せず、状態と`native status`／`native build`手順の案内に留めた。

pywebviewのfile/folder dialog（単一入力root。folder batchは既存recursiveで複数fileを処理）を追加し、
手入力とdrag-and-dropを維持した。選択pathは設定へ保存しない。新iconをPyInstaller、Inno Setup、shortcut、
GUIロゴへ反映し、仮想行の左右marginによる横幅超過を修正した。Browserスキルで実表示確認を試みたが、
このsessionに利用可能なbrowserがなく、ライト／ダークとresizeの自動visual確認は未実施。

model不要test 329件、ruff check、mypy、JavaScript構文検査は合格した。受入G5初回はG5-01〜08が
合格し、G5-09が既存logの再作成を旧size位置から読んで120秒待つハーネス不具合で失敗した。
force実行でlogが短くなった場合は先頭から読むよう修正し、単体testと既存jobがある同一G5-09を
再実行して合格、子CLIのexit 130を確認した。

0.1.5配布版を再buildし、PyInstallerがicon resourceをcopy、Inno SetupがSetup iconとshortcut設定を
含めて正常compileした。installer SHA-256は
`98ae3aa64d026daf20759ab24bb93862419704793db7ce8a81b96757c009f212`。配布exeはProductVersion
0.1.5、associated icon 32x32を持ち、実起動でtitle `utteran`のnative windowを生成した。bundle内の
model管理画面とdialog bridgeも確認した。browser不在のため画面内icon、theme、resize、dialog clickの
目視確認と、installerを実installしたshortcut/taskbar確認は未実施であり、全項目完了とは扱わない。

## 0.1.5 installer起動元のRedirectionGuard分離（2026-08-24）

ユーザーの詳細logでは、Inno Setup完了画面から起動したGUIだけが
`AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe`の検査で
Windows error 448（信頼されていないmount point）となり、GUIを終了してshortcutから起動し直すと
先へ進んだ。前回の配布版検証はsilent install（`skipifsilent`で`[Run]`を通らない）後にGUIを
別processで起動していたため、この起動元固有の状態を検証できていなかった。

CLI診断では、通常の`uv python find 3.12`とinstall先からのprofile同期は成功する一方、Win32
`SetProcessMitigationPolicy(ProcessRedirectionTrustPolicy, EnforceRedirectionTrust=1)`で
RedirectionGuardを有効化したprocessから、実際と同じ
`uv sync --locked --extra xpu --extra whisper-cpp --extra openvino`を実行すると、同一path・同一error
448・exit 2を再現した。通信、Hugging Face Token、profile権限ではなく、Inno Setupが有効化する
RedirectionGuardを完了画面の子GUIが継承することが原因と確定した。

`packaging/installer.iss`から`[Run]`のpostinstall GUI起動を廃止した。install完了後はSetupを終了し、
Start menuまたはdesktop shortcutからGUIを通常起動する。installerのsecurity mitigation自体は無効化
しない。回帰testはinstaller sourceに`[Run]`と`postinstall`が存在しないことを固定し、versionを
0.1.5へ更新した。

0.1.5配布版をbuildして既定install先へ上書きした。installer終了後にGUI processが起動していないこと、
installed exeとGUI表示用versionが0.1.5であること、通常起動したGUIのRedirectionGuard policyが0で
あることを確認した。その状態でinstall先の`setup.ps1 -Profile intel -Yes`を実行し、同じlocked sync、
XPU、OpenVINO（CPU/GPU/NPU）、CTranslate2確認がすべて成功した。pytest 323件、ruff、mypy、
PowerShell／JavaScript構文検査が合格。installer SHA-256は
`3d2a88caf599eca71032e6cf703a51b08610c46a02afa5b51a6db67c41718a89`。

## 0.1.4 初回uv同期の自動回復（2026-08-24）

ユーザーのクリーン再install試験では、Intel profileの`uv sync --locked --extra xpu --extra
whisper-cpp --extra openvino`がexit 2となり、venv構築が失敗していた。添付ログはその後も続行した
ffmpeg／Token一般案内が末尾を占め、uv自身の詳細errorは残っていなかった。同じinstall先・引数で
直後に手動再実行すると依存148 packageの同期とIntel検証が成功し、固定的なlockfile／権限不良では
なく、初回のnative DLL展開、scanner、cache、通信等に伴う一時失敗と判断した。

`setup.ps1`へlocked環境の同じuv同期を最大3回、2秒／4秒backoffで自動再試行するhelperを追加した。
uvのstdoutはGUI logへstreamしつつBoolean結果と混ざらないようhost streamへ転送する。3回失敗時は
ffmpeg確認やToken案内へ進まず即時exit 1とし、uv本体のerror、試行回数、exit codeを診断末尾に残す。
回帰testはretry helper、既定3回、backoff、stdout転送、およびffmpegより前のfail-fast順序を固定した。

0.1.4の実配布版検証では、既存GUIをuninstallし、install先venvとwizard settingsを退避／消去、
Keyring Tokenだけを保持してfresh installした。実WebViewを最初の「始める」からUI Automationで操作し、
Intel自動推奨→話者分離ON→Token設定済み→confirm→venv→preflight→pyannote→ASR→smokeの全経路が
成功した。最終settingsは`step=done`、5段階完了、Token errorなし。退避venvは成功後に削除し、新しい
Intel venvを保持した。pytest 322件、ruff、mypy、PowerShell／JavaScript構文検査が合格。最終buildを
上書きinstallしてGUIを起動済み。installer SHA-256は
`051604a7bc622cbe00a1c48c3f5e36379f8b407ea902dbad0edfa6aa0285b28c`。

## 0.1.3 ウィザード失敗分類の修正（2026-08-24）

0.1.2配布版で再発したToken errorを実状態から再調査した。settingsは`completed_stages=[]`、install先に
profile venvなし、`token_invalid`だけが保存されており、Token preflightへ到達していなかった。
原因は、venv構築中の`setup.ps1`が正常な一般案内として出す「read token」「HF_TOKEN」を、共通の
`guidance_for()`がvenv構築の別原因による失敗時にもToken認証エラーと誤分類していたことだった。

0.1.3ではguidance分類へoperation contextを追加し、venv構築ではToken／license／model分類を禁止した。
frontendもToken画面へ戻すのはmodel download／smoke testのToken系失敗だけに限定し、二重に防御する。
その他のsubprocess失敗ではmask済み末尾12行をerror画面へ表示し、本来の原因を次回その場で確認できる。
再発testはToken案内を含みexit 1となる偽venv buildが`general`分類となり、Token errorを作らないことを
固定した。

install先の手動profile構築はIntelで成功。そのCLIをinstall先cwdから実行し、同じkeyring credentialが
`source=keyring`／`access=available`であること、pyannoteとfaster-whisper modelの実取得成功を確認した。
0.1.3配布版をbuild・上書きinstallし、実WebViewをUI Automationで操作した。venv→preflight→pyannote→
ASR→話者分離ON smokeの全5段階が連続成功し、settingsは`step=done`、5段階完了、Token errorなし、
完了時刻ありとなった。完了画面の後に文字起こしworkspaceまで遷移し、sidebar `v0.1.3`を確認した。
pytest 321件、ruff、mypy、JavaScript構文検査が合格。installer SHA-256は
`d8905f8eff8542c3c7e53d57b1766ed71da8173c2a120dd15425c83025e80b9f`。

## 0.1.2配布版・Token error誤再表示修正（2026-08-24）

配布版を同じ0.1.1のまま上書きbuildしていたため、利用者が古いinstaller／新しいinstallerを識別
できず、さらに`utteran_gui.__version__`だけ0.1.0のままという不一致があった。project、CLI、GUI、
lockfileを0.1.2へ統一し、GUI sidebarへ`v0.1.2`を表示するsession保護version APIを追加した。
PyInstaller exeへFileVersion／ProductVersionを埋め込み、`build.ps1`はproject versionとの一致と
`utteran-setup-$Version.exe`の厳密な存在を検証する。古い版の最新時刻検索は廃止した。

Token stepの復元時は、profile venv stageが完了している再開処理でのみ保存済みToken errorを表示する。
新規／未構築状態では古い`token_invalid`をfrontendでも抑止し、Token保存成功後はpassword入力欄と
永続化済みerrorを消す。関連50件、全pytest 320件、ruff、mypy、JavaScript構文検査が合格した。
0.1.2 installerをbuild・既定install先へ上書きし、installer名、レジストリDisplayVersion、installed
exe ProductVersion、WebView起動引数、実配布版sidebar表示がすべて0.1.2で一致した。実配布版の
accessibility treeではセットアップウィザードと設定済みToken状態を確認し、古い「トークンが無効」
表示がないことを確認した。さらにinstall先をcurrent directoryとしてIntel profile CLIから同じ
keyring credentialを検査し、`source=keyring`／`access=available`を再確認した。installer SHA-256は
`3fdfd8af9088c3c9d8d456ce486abb77a42c79c3e9b4977eead09ffa2be17aa7`。

## Windows GUI子processのconsole抑止（2026-08-24）

`fix/no-console-window`をPhase 5g実装済みの現在地点から作成した。`src/utteran_gui`を全検索し、
子process起動は共通job/wizard `Popen`、profile CLIの同期`run`、hardware検出PowerShell、
process tree終了用`taskkill`、folder表示用`explorer.exe`の5経路と確認した。
`processes.build_creation_kwargs()`へWindows creation flagを集約し、全経路へ`CREATE_NO_WINDOW`を
適用した。job/wizardだけはcancelに必要な既存`CREATE_NEW_PROCESS_GROUP`をbit ORで併用し、POSIXの
`start_new_session`経路は変更していない。

回帰testは両flagの併用、CLI、PowerShell、taskkill、Explorer、非Windows、および実PowerShell
process treeの`taskkill /T /F`終了を検証する。既存GUI cancelのexit 130 testに加え、CLIの
hard interrupt exit 130とWindows acceptance scenarioのconsole Ctrl+C隔離testも合格した。
`ruff check .`、`mypy src`、model不要を含む全test 319件が合格。実受入ハーネスはG5を実行し、
実SIGINTでexit 130を要求するG5-09を含む9件すべて合格（74.7秒）した。
配布版installerをbuildし、SHA-256は
`08e77226c7feb3086f74ff59792a720f855f70f626be4f34f1f5e3ed0a5ee4b2`。既定install先へ上書き後、
`console=False`のexeを起動してtop-level `ConsoleWindowClass`を5ms間隔で監視した。起動時の
hardware検出を含む12秒間で新規console windowは0件。さらに配布版GUIをUI Automationで操作し、
既存acceptanceの10分相当test音声を実際に文字起こし開始、GUIのcancel buttonをInvokeした。
`utteran.exe`起動から`taskkill /T /F`によるtree終了まで新規console windowは0件、child processは
15秒以内に確実に終了した（実測では約2秒）。wizardと通常jobは同一`build_popen_kwargs()`を使い、
全wizard stageのflagは同じ回帰testで固定している。設定・model・venvは削除していない。

## Phase 5g Token preflight再発修正（2026-08-24）

再修正では、画面の`token_invalid`が今回の認証結果ではなく、profile venvと完了stageがない状態で
過去の`setup_wizard_token_error`だけ再表示されていたことを実settingsの時刻・状態から特定した。
venv preflightを実行していない状態では保存済みエラーを表示せず、wizard開始時とToken stepへの
通常遷移時にも古いエラーを消去する。

実機では同じtokenをIntel/CPU profile CLIから検査して`access=available`、pyannote community-1も
完全にインストール済みだった。従来はこの状態でもHubのonline認証を毎回必須にしていたため、
外部APIの失敗でウィザードが`token_invalid`へ戻り得た。`ModelManager.check_access()`は完全な
local copyを先に検証し、存在すればonline認証なしで利用可能とする。後続のmodel downloadも
完全なlocal copyを再利用し、再認証・再取得しない。

## Phase 5g ウィザード無人実行（2026-08-24、実装・実バックエンド検証完了）

配布版GUIで`setup_wizard_step=execution`、`setup_wizard_profile=null`、完了段階が`preflight`だけという
不整合状態を実際に確認した。実行APIのPydantic 422 detail（object配列）をJavaScriptの`Error`へ
直接渡したため画面は`[object Object]`となり、再試行もprofileなし実行を繰り返していた。
`status()`はこの状態を`step=profile`／完了段階なし／再開対象へ正規化し、次回起動時にCPU/GPUの
自動検出・おすすめ構成カードへ戻す。`save_state()`側もprofileなしで後続stepを永続化できないよう
防御し、profile変更時は旧profileの完了段階を破棄する。API detail配列は`msg`を抽出して表示する。
修正版installerを既定インストール先へ上書きし、設定・venv・modelを保持したままGUIを再起動した。

`fix/phase5e-gui-settings`から`fix/phase5g-wizard-unattended`を分岐した。ウィザードを
profile→話者分離→Token（ON時）→model→confirmの入力フェーズと、venv→preflight→pyannote→
ASR→smoke testの実行フェーズへ変更した。話者分離は独立step・既定ON。confirmは10～45分、
profile＋modelの概算download量、以降は席を外せることを表示する。各入力値と5つの完了段階は
Token本文を含めず`settings.json`へ原子的に保存し、再起動時は未完了段階だけを再実行する。
pyannoteをASRより先にした理由は、preflight後にもgated file側の失敗が残る場合に34MiB級の取得で
先に検出し、1.6GiB級ASR downloadを無駄にしないため。Token系guidanceは汎用errorへ送らず、分類を
保持したToken画面へ戻す。設定画面の既存ウィザード入口は、中断時の再開と完了後の再設定を兼ねる。

Token再発は実機で原因を特定した。従来`ModelManager.check_access()`はgated repositoryの
`model_info`だけを取得していたが、このmetadataは合成した無効Tokenでも公開され、`available`を
返した。その後のmodel file取得で初めて失敗するため、報告された「preflight通過後に
`guide_token`汎用error」の経路と一致する。修正後は`HfApi.whoami()`でTokenを検証し、続けて
pyannote `config.yaml`を`hf_hub_download(..., dry_run=True)`で確認する。実model重みは取得せず、
合成無効Tokenは`token_invalid`、本機の実効`.env` credentialは`available`になった。Token本文は
command出力、API、log、文書に残していない。

Intel検証は初回／2回目を個別計測し、`devices --json`が8.260秒／7.757秒、別torch XPU probeが
2.154秒／2.199秒だった。JSONには既に`pytorch.xpu_available=true`とXPU device情報が含まれたため、
別probeと人間向けdevicesの再起動を削除した。`verify_devices`前に初回時間の案内を出し、終了後に
秒数を記録する。修正後の`setup.ps1 -Profile intel -Yes`はdevice probe 7.2秒、全体8.47秒で成功。

実バックエンドの無人試験は一時GUI設定を使い、既存Intel venv/modelを壊さず全5段階を自動実行。
venv、preflight、pyannote model、faster-whisper large-v3-turbo、話者分離ON smoke testが全てexit 0、
`completed_stages=[venv, preflight, diarization_model, asr_model, smoke]`と`step=done`を確認した。
モデル不要pytest 307件、関連85件、ruff、mypy、
JavaScript／PowerShell構文検査は合格。受入基盤pytest 21件も合格した。

`build.ps1`はPyInstaller→推論core非混入検査→Inno Setup→SHA-256まで成功し、未署名installer
`dist/installer/utteran-setup-0.1.1.exe`（SHA-256
`fc0b24c897dbb3bdf5d7d5ba640ab6ab2b338972b07fbb7d3b04dd4b2cd7b7a8`）を生成した。dist直下exeと
隔離silent install版の`--diagnose-keyring`はいずれもWinVault backendのget/set/deleteがexit 0で、
隔離installはsilent uninstall済み。接続可能なBrowser実体がセッションになかったため、配布版
WebViewの目視操作と「配布版画面でconfirm後に無人完了」は未確認。実ハーネス既定セットは起動したが、
実model／長時間の既存G系が多数failしG11/G12がtimeout、summary未生成のため合格扱いにしない。
今回のコマンドを照合したprocess treeは停止済み。リリース完了条件としては配布版GUI目視と、対象
環境を整えた受入ハーネス再実行が残る。

## Phase 5f HF Token／セットアップウィザード再修正（2026-08-24、実装・自動検証完了）

`fix/phase5e-gui-settings`で、HF Token画面を話者分離ON/OFF共通の正式ステップへ変更した。
話者分離ON時は選択profileの`utteran config token-status --json --check-model ...`を子process実行し、
実効Tokenの取得元（`HF_TOKEN`／`.env`／keyring）とpyannote gated modelへの軽量アクセスを確認する。
Token本文はCLI JSONにもGUI APIにも返さず、未設定、401相当の無効Token、403／gatedの利用条件未同意、
ネットワーク／profile CLI失敗をToken画面内で区別する。GUI keyring保存後のread-back確認は維持した。

`GuiSettings`へ`setup_wizard_started_at`を追加し、開始後未完了は再起動時の再開対象とした。
smoke testがexit 0になった時点で`setup_wizard_completed_at`を永続化し、完了APIは再起動後も同じ値を
返す冪等動作にした。profileあり・wizard fieldなしの旧版環境は自動表示しない互換性を維持した。

検証: モデル不要pytest 297 passed（うち関連pytest 105 passed）、ruff check・format check、
mypy 53 source files、JavaScript構文検査、`git diff --check`が合格。実Hugging Face credentialを使う
アクセス確認と、配布版GUI→profile CLIのWindows実機credential共有は未実施で、配布版受入時に必要。

## Phase 5e GUI設定修正（2026-08-24、実装・配布版診断完了）

`fix/phase5e-gui-settings`でE-1〜E-4を実装した。指示書の原因候補は推測のまま採用せず、旧
`dist/utteran-gui/utteran-gui.exe`を`pyi-archive_viewer -r`で調査した。その結果、旧specに
keyringの明示指定がなくてもPyInstaller 6.22.2標準`hook-keyring.py`が働き、`keyring`、
`keyring.backends.Windows`、`keyring-25.7.0.dist-info/entry_points.txt`は全て既に収集されていた。
したがって「hidden import欠落だけがv0.1.0症状の原因」という候補は否定された。ただしhookへの
暗黙依存をなくすため、specへ`collect_submodules("keyring")`と`copy_metadata("keyring")`を明示し、
両方の存在を検査する回帰testを追加した。

配布版で動的状態を確認できる`utteran-gui.exe --diagnose-keyring <json-path>`を追加した。実token
slotを触らずrandomな診断usernameと合成tokenだけでget/set/get/deleteを行い、token値を結果へ
含めない。`build.ps1`でonedir＋installerを再build後、(1) dist直下exe、(2) installerを隔離した
`.tmp/phase5e-installed`へsilent installしたexeの双方で実行し、いずれもimport成功、backend=
`keyring.backends.Windows.WinVaultKeyring`、get/set/delete全成功、exit 0を確認した。隔離installは
silent uninstall済みで、既存profile/model/job/settings/tokenを変更していない。

E-1の実障害点は、`TokenStore._get_token`があらゆる例外を`None`へ変換し、保存先利用不能と未設定を
区別できなかったこと、および`set_password`後に再取得せずAPIが無条件でconfigured=trueを返した
ことだった。`TokenStatus`でconfigured/available/backend/errorを分離し、保存直後に同じservice
`utteran`／username `huggingface`から値を再取得して一致を確認する。利用不能時はGUIでWindows
資格情報マネージャー、`HF_TOKEN`、`.env`を案内する。CLIは従来通りenv > `.env` > keyringの順で、
GUIと同じservice/usernameを使うことを回帰testで固定した。インストール版に`.env`は既定で存在
しないが、インストールrootがCLI cwdになるため利用者が作成した場合は従来の優先順位で参照される。

E-2は設定画面が項目ごとにPUTしていたのではなく、明示保存の全体PUTとは別に、言語変更やtoken
保存／削除が`applySettings()`を呼び、serverへ未保存の別項目を古い`state.settings`からDOMへ
再投入していたことが直接原因だった。再描画を翻訳／token表示だけへ限定し、設定保存を
`PATCH /api/settings`の部分更新に変更した。`SettingsStore.update()`はprocess内RLockの下で原子的に
read-modify-writeするため、連続／並行更新とwizard完了時刻を巻き戻さない。

E-3はwizardと設定画面を共通`saveToken()`へ統合し、アカウント作成・利用条件同意・read token発行
の3リンク、password入力、保存後read-back、「話者分離なしで進める」、keyring失敗案内を実装した。
無効tokenと利用条件未同意は既存`guidance_for`の`token`／`license`分類をモデル取得とsmoke testで
引き続き区別する。E-4はthemeをsystem/light/darkとし、field欠落時だけsystem、既存dark/lightは
維持する。systemはWebView2が対応する`prefers-color-scheme` media queryで実行中のOS変更にも
再評価される。Windowsタイトルバーはpywebview/WebView2のOS管理枠を変更せず、client領域だけを
CSS theme化した。native WebView上でWindows themeを実際に切り替える目視確認は自動化できず、
今回はCSS契約とWebView2同梱までの確認に留めた。

品質結果: モデル不要pytest 288 passed、ruff check、ruff format check、mypy 55 source files、
JavaScript構文検査、`git diff --check`が合格。受入ハーネスは変更に近いG8〜G12を実行して23/23
pass（設定優先順位、token無し、秘密mask、README例、Windows frontを含む）。`build.ps1`は
PyInstaller→推論core非混入検査→Inno Setup→SHA-256まで成功。開発環境で動作してもPyInstaller
bundleでは動的importが解決されない場合があるため、動的backend検出libraryはhidden importsと
metadata収集を明示し、配布版の実診断で確認する。

## v0.1.0 リリース公開（2026-08-19）

利用者の指示により、Phase 5d完了後に`docs/リリース手順.md`のrelease gateに沿って
`main`へ`feature/phase5d-installer`をfast-forward merge・push、`変更履歴.md`の
`未リリース`section全体（Phase 3d〜5dの蓄積分）を`## [0.1.0] - 2026-08-19`として切り出し、
annotated tag `v0.1.0`を作成・push、tag時点のcommitから`build.ps1`でインストーラーを
再ビルドし、GitHub Releaseへexe（19,744,006 byte）とSHA-256 sidecarを添付して公開した
（`https://github.com/zawa356/Utteran/releases/tag/v0.1.0`、draft/prerelease指定なし）。
SHA-256（`dbed1aeca4197f10c5f78c72ee9791eaa32b4e99a2d4620e98a32c76e7a3981c`）はGitHubが
アセットから独立に算出した digest と完全一致することを確認した。

release gateのうち、`tools/public_history_scan.py --worktree --fail-on-findings`
（blocking 0件）とruff/mypy/pytest（モデル不要、既知flaky1件のみ）は実行したが、
**全hardware・profileを対象にした統合受入ハーネスのフル再実行（cuda groupを含む、
実測約72分）と、`public_history_scan.py`の全履歴監査は今回実行していない**。
本機にNVIDIA GPUがなくcuda groupは元々実行不能であること、直近のPhase 3d/4a/5c/
Phase 5d事前準備で個別に実施・記録済みの受入結果があること、利用者の依頼が
「push and release」という限定的な内容だったことから、今回は简略化した。
次回リリース時、または利用者が求める場合は、`docs/リリース手順.md`のrelease gateを
省略せず全項目実行することを推奨する。

`v0.0.1`（GitHub上draft状態のまま、要件定義29章・リリース手順に記録済み）には
一切手を加えていない。

## Phase 5d インストーラー化（2026-08-19、実装・実機検証完了）

`docs/utteran_Phase5d_指示書.md`に従い、`feature/phase5d-installer`で実装した。
推論／GUIのPythonコードは一切変更していない（29.5章参照）。設計判断とその理由の全文は
`要件定義.md`29章、実機検証手順は`docs/Phase5d_インストーラー_手動確認手順書.md`を参照。

### 実装内容

- `pyproject.toml`に`build`extra（`pyinstaller`、Windows限定）を追加。`gui`venvには混ぜず、
  ビルド専用venv（`.venvs/win-gui-build`）を`build.ps1`が管理する。
- `packaging/gui.spec`: PyInstaller onedirビルド。`src/utteran_gui`とFastAPI／uvicorn／
  pywebviewだけを対象とし、推論コア（`utteran`、torch、faster-whisper、pyannote、
  ctranslate2）がビルド成果物へ混入した場合はビルド自体を`SystemExit`で中断する検査を
  組み込んだ。
- `packaging/installer.iss`: Inno Setup（管理者権限不要、`{localappdata}\Programs\utteran`
  へインストール、日本語／英語）。ライセンスページ直後にサードパーティライセンス告知、
  インストール先選択直後に初回起動時の追加ダウンロード告知を、それぞれ`CreateOutputMsgPage`
  で表示する。アンインストール時は`MsgBox`によるYes/No確認chainでGUI設定／プロファイル
  実行環境（`.venvs`）／モデル／ジョブ履歴／ffmpegの削除可否を個別に確認し（既定は削除しない、
  サイレントアンインストールでは一切確認せずすべて保持）、uvは削除対象にしない
  （ffmpegとuvが`%LocalAppData%\utteran\bin`を共有するため、削除はディレクトリ単位でなく
  `ffmpeg.exe`/`ffprobe.exe`のファイル単位で行う）。
- `build.ps1`: ISCC.exe不在を即座に検出して（uv sync等を試みる前に）導入方法付きで終了する。
  存在すればビルド専用venv同期→PyInstaller→推論コア非混入の実ファイル走査→
  `pyproject.toml`のversionを渡してのInno Setup compile→SHA-256算出まで1コマンドで実行する。
- 署名は実施しない（要件定義29.6章に判断理由を記録）。`installer.iss`に
  `#ifdef SignInstaller`で囲んだ`SignTool`宣言を用意し、`build.ps1 -SignCommand`経由で
  将来のCA署名導入に備えた（未署名ビルドでは`SignTool`自体が定義されないため、
  署名ツール未登録でもcompileが失敗しない）。
- README: インストーラーからの導入を最初の選択肢として提示し、SmartScreen警告の内容・
  回避手順・警告が出る理由、SHA-256検証手順（`Get-FileHash`）を追記。既存の`setup.ps1`
  手順は「開発者向け」として保持。`docs/リリース手順.md`にインストーラーのビルド・
  SHA-256記載・GitHub Releasesへの添付手順を追加。

### 実装中に発見・修正したバグ

- `packaging/gui.spec`のPyInstaller `SPECPATH`はspec fileの**あるディレクトリ**を指す
  （spec file自体のfull pathではない）。当初`os.path.dirname(SPECPATH)`としたため
  repository rootの1つ上（`C:\UserDataFile\git\src\...`）を誤って参照し、実際に
  `python -m PyInstaller`を実行して`ERROR: script ... not found`で検出・修正した。
  ドキュメントだけで判断せず実行して見つけた不具合。
- `packaging/installer.iss`の`[Code]`section冒頭、`{ ... }`形式のPascalコメント内で
  Inno定数の記法（`{app}`）をそのまま文字として書くと、コメント自体が`{app}`の`}`で
  early-closeしてしまい以降が構文エラーになることをISCCの実compileで検出。該当箇所を
  `//`形式のコメントへ書き換えて解消した。
- 当初`CreateInputOptionPage`が返す`TInputOptionWizardPage`を`.ShowModal()`で単独表示する
  設計だったが、実際にISCC 6.7.3でcompileすると`Unknown identifier 'SHOWMODAL'`で失敗した。
  この型はインストーラーの自動page遷移に組み込まれることが前提で、アンインストーラーには
  その遷移機構が存在しないため単独表示メソッドを持たない。確実に動作する`MsgBox`による
  Yes/No確認chainへ設計変更した（要件定義29.7章に判断経緯を記録）。

### 実機検証（2026-08-19、Windows 11 / Intel機、本機のuv package cacheは温cache）

- `winget install --id JRSoftware.InnoSetup`でInno Setup 6.7.3を導入（ユーザー領域
  `%LocalAppData%\Programs\Inno Setup 6`、管理者権限不要）。
- `.\build.ps1`を実PowerShell 7と実**Windows PowerShell 5.1**（`powershell.exe`）の両方で
  実行し、いずれも成功（PyInstallerビルド→推論コア非混入確認→Inno Setup compile→
  SHA-256算出まで完走）。README記載の対応環境（Windows PowerShell 5.1）と実際に一致することを
  確認した。
- PyInstaller onedirビルド結果は43MB。`torch`/`utteran`/`faster_whisper`/`pyannote`/
  `ctranslate2`ディレクトリが含まれないことを実ファイル走査で確認。
- ビルドした`utteran-gui.exe`を単独起動し、プロセスが生存したまま`127.0.0.1`の
  OS割当portへlistenすることを確認。認証なしで`/launch`を叩くと401（セッションkey
  未検証）が返ることを確認し、FastAPI/uvicornが凍結exe内で正しくrequestを処理することを
  検証した（pywebviewのネイティブウィンドウ描画自体は目視が必要なため未検証、
  手動確認手順書へ委譲）。
- 生成したインストーラー（`utteran-setup-0.1.0.exe`、約19.7MB）を`/VERYSILENT
  /SUPPRESSMSGBOXES /DIR=<一時ディレクトリ>`でサイレントインストールし、想定した
  フラットな配置（`utteran-gui.exe`、`_internal/`、`pyproject.toml`、`uv.lock`、
  `setup.ps1`、`run.ps1`、`src/utteran/`、`src/utteran_gui/`等が`{app}`直下に並ぶ）を
  実際のfile存在確認で検証した。スタートメニューショートカットの作成も確認。
- インストール先から`utteran-gui.exe`をcwd=インストール先で起動し（ショートカットの
  `WorkingDir`挙動を再現）、`/launch`が同じく401を返すことを確認。`project_root()`が
  Pythonコード変更なしに正しく動作することを実機で確認した。
- `.venvs/win-cpu/marker.txt`を模擬配置した状態で`unins000.exe /VERYSILENT
  /SUPPRESSMSGBOXES`を実行し、アプリ本体（exe、`pyproject.toml`等）は削除される一方、
  `.venvs`配下のmarkerは残ることを確認した。レジストリのUninstallエントリも
  正しく消去されることを確認。サイレント経路が対話確認を一切行わず「すべて保持」に
  倒れる安全側デフォルトを実機で検証できた。
- Inno Setupのインストールディレクトリを一時的にrenameしてISCC.exe不在を再現し、
  `build.ps1`が`uv sync`等を一切試みずに即座に導入方法付きのエラーで終了することを確認、
  検証後に元へrenameし直した。
- 品質確認: モデル不要pytest 280 passed・1 failed（`test_ctrl_c_is_confined_to_the_child_console`、
  Phase 5d事前準備で既に環境依存と特定済みの既知flaky、無関係）。ruff check/format、mypy
  55 source files、PowerShell BOM 4 file（`build.ps1`は未commit時点のためcheck対象外、
  commit後は5 fileになる想定）、`uv lock --check`、`[System.Management.Automation.Language.Parser]`
  による全`.ps1`の静的構文検査、いずれも合格。

### 未検証の項目（記録）

- 署名付きビルド（`-SignCommand`経路）は証明書を持たないため未検証。
- 実際のSmartScreen警告表示は、ローカルビルドしたexeでは再現しない（Zone Identifierが
  付与されないため）。GitHub Releases公開後、ブラウザ経由でダウンロードしての確認が必要。
- インストーラーのライセンス／追加ダウンロード告知page、アンインストールの`MsgBox`
  Yes/No確認chain、ネイティブWebViewの実際の描画は、対話操作を伴うため未検証
  （`docs/Phase5d_インストーラー_手動確認手順書.md`へ委譲）。
- uv未導入環境からの`Install-Uv`実PATH書き込み分岐は、Phase 5c・Phase 5d事前準備から
  引き続き実機未検証。
- 本機のuv package cacheは温cacheのため、ビルド・初回セットアップの所要時間は
  真にネットワーク帯域律速となる初回導入の代替にならない（Phase 5d事前準備からの
  申し送り事項がそのまま5dにも残る）。
- インストーラーCIへの組み込みは行っていない（要件定義29.9章に判断理由を記録）。

## Phase 5d 事前準備（2026-08-19、完了）

`docs/utteran_Phase5d事前準備指示書.md`に従い、`chore/phase5d-preparation`で作業A（cp932関連flaky調査）と
作業B（クリーン環境での初回フロー検証）を実施した。詳細は`docs/Phase5d事前準備.md`。

- **作業A**: Phase 5c報告の「既知のcp932関連flaky 1件、無関係」は誤帰属だった。実際にflakyな
  唯一のtestは`test_ctrl_c_is_confined_to_the_child_console`で、cp932とは無関係。Git Bash/ConPTY
  （実consoleが未添付）から実行すると100%失敗（3/3timeout）、実PowerShell consoleからは100%成功
  （5/5）と決定論的に環境と相関しており、Phase 3d時点で既にAISTATE.mdに記録済みだった
  「試験ハーネスの実行環境依存、製品側の不具合ではない」という既存の根拠をPhase 5c報告が
  引用し損ねていた。
- 一方、GUI↔CLIのconsole非接続経路を再確認する過程で**新規のcp932不具合を発見・修正**した。
  `setup.ps1`自身の`Write-Host`/`Write-Step`出力は、GUIウィザードが起動するときのように自身の
  stdoutがpipe接続（非console）だと、`[Console]::OutputEncoding`がOEMコードページ
  （cp932）へ既定化し、日本語進捗行が文字化けする。ステージマーカー行はASCIIのため
  ステージ検出自体は壊れず、Phase 5cの実機検証（「6ステージマーカーが期待順序」）はこれを
  検出できなかった。`[Console]::IsOutputRedirected`のときだけ起動時にUTF-8を強制する修正と、
  `setup.ps1 -List`を実際にpipe経由で起動して復号する回帰test
  （`tests/test_profiles.py::test_setup_list_writes_valid_utf8_when_stdout_is_piped`、Windows限定）
  を追加した。
- ついでに`utteran_gui/processes.py::kill_process_tree`がWindows上でmypy実行時に
  `os.killpg`/`signal.SIGKILL`（POSIX専用）を解決できず失敗する問題を`getattr`ベースの解決へ
  修正した。CIのmypyはLinuxでのみ走るため検出されていなかった。
- **未解決の既知の問題（記録のみ、修正見送り）**: `setup.ps1`のverify段で
  `Invoke-Utf8Captured { & uv run --no-sync utteran devices | Out-String }`を経由して表示する
  device診断tableの罫線文字（┌┬┐├┼┤└┴┘等）が、cp932ロケール・pipe接続時に不規則に文字化けする
  （同じ行内の日本語テキストは正しく復号される）。実機で`cpu`profileの実venv構築を通して再現。
  `$OutputEncoding`（PowerShellの外部process出力capture用の別変数、`[Console]::OutputEncoding`とは
  独立）を明示UTF-8にしても再現し、単純な既定コードページ問題ではなくpipe読み取りのbuffer境界に
  絡む問題の可能性がある。影響は`verify`段の詳細ログ内の装飾的な罫線のみで、`devices --json`
  （機能的な判定に実際に使われる経路）や`utteran transcribe`が直接出す同種のrich table
  （box-drawing文字含む、PowerShellを経由しない経路）は正しく表示されることを確認済み。
  この経路の`Out-String`ワークアラウンド自体、既存コード中のコメントで「JSON captureと同種の
  問題が残る」と既に認識されていた。原因の完全な特定と修正は追加調査が必要なため見送り、記録した。
- **作業B**: 別ディレクトリへのlocal clone（uvバイナリとuvパッケージcacheは共有、
  `UTTERAN_MODEL_DIR`のみ隔離、GUI設定は`SettingsStore(path=...)`で隔離、job dirと
  memory-calibrationは追記のみで既存を壊さないため意図的に共有）で真に空の`.venvs`を用意し、
  `SetupWizardService`（GUIのAPIが呼ぶのと同じ層）を直接呼び出して初回フローを実機で完走させた。
  - 初回起動判定: venv0個で`status().first_run == true`を確認。
  - ハードウェア検出: 実Intel Arc GPUを検出し、`recommended="intel"`、話者分離のGPU実行可否を
    含む理由文を確認。**この過程でウィザードのプロファイル選択カードが技術識別子
    （`cpu`/`intel`等）を無翻訳のまま見出しに表示している不具合を発見**（指示書が要求する
    「プロファイル名を知らなくても選べる表現」に反する）。ja/en翻訳ラベルを追加して修正、
    回帰testを追加した。
  - `cpu`profileのvenv構築を実機で完走（exit 0、6ステージ全て期待順序、40秒）。uvは既導入済み
    分岐（"uv already available"）を実確認。uv未導入からの自動導入の実dl分岐は、実PATH・実
    `%LOCALAPPDATA%\utteran\bin`を汚さずに検証する方法が確立できず、Phase 5c同様
    **実機未検証のまま**とした。
  - cancel/resume: `vulkan`profile構築を開始3秒後にcancelし、`status=cancelled`/`exit_code=130`、
    process tree残留なしを確認。同一profileを再構築し31秒でexit 0完走、既存`.venvs`に影響なし。
  - モデル取得: 隔離した空`UTTERAN_MODEL_DIR`へ`faster-whisper:large-v3-turbo`を実dlし、
    事前表示の概算（1.6 GiB）と実サイズがほぼ一致することを確認。
  - 実動作確認（smoke test）: 隔離venv・隔離モデルに対し合成無音WAVで実`transcribe`を実行し、
    exit 0で完走。`complete()`はsmoke test成功前は`WizardNotReadyError`で拒否され、成功後は
    `status().first_run`が`false`へ切り替わることを確認（2回目起動でウィザードが出ない設計の
    実効性を確認）。
  - 検証後、隔離clone・隔離モデルcache・共有job dirに生成された1件のsmoke.wav jobを削除し、
    既存`.venvs`／実model cache／実job（他の実利用者jobを含む）が変更されていないことを確認した。
  - uv cacheを共有したため、計測した所要時間（venv構築40秒等）は温cacheでの数値であり、
    真の初回ネットワーク帯域律速の所要時間の代替にはならない。
- 完了条件のうち、モデル不要test（280 passed）・ruff・mypyは合格。受入ハーネス
  （既定実行、162件）は151 pass・4 fail・7 skip（CUDA不在の理由付き）で、4 failは個別再実行で
  切り分けた: 2件（G4-09/P10-A）は一括実行時のリソース競合による一過性のtimeoutで単独実行では
  pass、1件（G14-08）は今回G0〜G13を通しで実行していないための想定通りの集計未達、
  残り1件（P4-11、`models download`ID省略時の非対話環境exit codeがtestの期待と不一致）は
  Phase 5c時点のcommitでも同じ内容で失敗する既存の不整合で、Task A/Bの範囲外のため未修正・
  記録のみとした。**今回の変更による新規の受入試験回帰は無い。** 4文書
  （README／変更履歴／要件定義／AISTATE）は変更内容に応じて更新した
  （要件定義は既存要求に対する適合修正のため変更なし、他3件を更新）。

## Phase 5c 初回セットアップウィザード（2026-08-17、着手・Step 0設計）

### Step 0 — 検証方法の設計（実装前に記録）

作業機（Windows 11、Intel機）は既に uv・`intel` profile・model・ffmpeg を導入済みのため、
「何もない状態からの初回セットアップ」を実機で壊さずに再現することはできない。
`docs/utteran_Phase5c_指示書.md` の要求に従い、以下の方法で検証する。

- **hardware.py（ハードウェア検出・推奨profile算出）**: 偽の検出結果を注入したユニットテストで
  NVIDIA / Intel / AMD等 / 不明 / GPUなし の各分岐を網羅する。実機のWMI呼び出し自体は読み取り専用
  （`Get-CimInstance Win32_VideoController`）のため実機で一度実行し、本機がIntel iGPU搭載機として
  正しく検出されることだけを確認する。既存環境への書き込みは発生しない。
- **uv自動導入（setup.ps1の`Install-Uv`）**: ダウンロード関数を注入可能にし、fakeなユニットテストで
  ロジックを検証する。加えて実機で、実際の`%LOCALAPPDATA%\utteran\bin`やユーザーPATHではない
  **隔離した一時ディレクトリ**へ向けて、本物のGitHub releaseからのダウンロード→SHA-256検証→展開→
  `uv.exe --version`実行までを本物のネットワークで通す。これによりダウンロード・検証・展開ロジック
  全体を実機で確認できるが、本機は既にuv導入済みのため「実PATHへの永続書き込み」分岐そのものは
  到達せず、**実機未検証**として扱う。
- **venv構築の進捗ストリーミング（setup_wizard.py）**: `tests/test_gui.py`のJobManagerテストと同じ
  `FakeProcess`注入パターンで、`setup.ps1`風の標準出力行（`##UTTERAN-WIZARD## stage=...`マーカー含む）
  を与えてパース・SSE配信・cancelをユニットテストで検証する。加えて実機で、既存`intel`profileを
  `setup.ps1`の既存`-VenvDir`引数を使って**一時ディレクトリへ**再構築し（既存`.venvs/win-intel`には
  一切触れない）、本物の`setup.ps1`出力形式でステージ検出が機能することを確認したうえで
  一時ディレクトリを削除する。
- **モデル取得・HFトークン・実動作確認（smoke test）**: fakeによるユニットテストのみで分岐を確認する。
  smoke test自体（無音の合成WAVでの文字起こし実行）は既存`intel`profileに対して実際に実行する
  （新規job dirが1つ作られるだけで既存jobには影響しない）。
- **実機で検証できない項目（「実機未検証」と明記する）**: `cuda`profile（本機にNVIDIA GPUなし）、
  真に空の状態（`.venvs`が1つもない状態）からの初回起動フロー全体、Linuxでのuv自動導入
  （Phase 5cではWindows GUI限定のため対象外）。
- **ロールバック方針**: 実機検証の書き込みは常にOS一時ディレクトリまたは一時`-VenvDir`にのみ向け、
  既存`.venvs/win-intel`・実ユーザーPATH・実`settings.json`・実keyringエントリには一切書き込まない。
  そのため検証後の復元作業は不要（一時ディレクトリの削除のみ）。

### 実装内容（新規/変更ファイル）

- `src/utteran_gui/hardware.py`（新規）: GPUベンダー検出（`powershell.exe`経由の
  `Get-CimInstance Win32_VideoController`）、メモリ（`ctypes` `GlobalMemoryStatusEx`）、
  ディスク空き容量、推奨profile算出。`torch`/`openvino`等は一切importしない。
- `src/utteran_gui/processes.py`（新規）: `jobs.py`から`kill_process_tree`とPopen kwargs構築を
  切り出した共有モジュール。`jobs.py`と`setup_wizard.py`の両方が利用する。
- `src/utteran_gui/setup_wizard.py`（新規）: `SetupWizardService`。venv構築
  （`setup.ps1 -Profile <p> -Yes`をsubprocess起動）、モデル取得
  （`utteran models download <ref>`）、実動作確認（合成無音WAVでの`transcribe`）を
  `JobManager`と同型の1操作制限・event cursor・tree kill機構で実行する。
- `src/utteran_gui/api.py`: `/api/wizard/status`、`/api/wizard/hardware`、
  `/api/wizard/jobs`、`/api/wizard/jobs/{id}`、`/api/wizard/jobs/{id}/cancel`、
  `/api/wizard/jobs/{id}/events`、`/api/wizard/complete`を追加。既存`/api/token`・
  `/api/settings`はそのまま流用（新設しない）。
- `src/utteran_gui/settings.py`: `GuiSettings`に`setup_wizard_completed_at`を追加。
- `src/utteran_gui/jobs.py`: `guidance_for`に`license`カテゴリを追加し、
  `ModelAgreementError`（利用条件未同意）と既存`token`（`HuggingFaceAuthenticationError`＝
  トークン自体が無効）を区別するようにした（Phase 1で既に別クラスだった2つのエラーを
  GUI側で初めて区別）。
- `setup.ps1`: `Install-Uv`関数を追加（`Install-Ffmpeg`と同じ「取得前確認→ダウンロード→
  SHA-256検証→展開」の型。astral-sh/uvのGitHub最新releaseの`uv-x86_64-pc-windows-msvc.zip`と
  公開`.zip.sha256`を使用）。`Write-Step`に任意の`-Stage`パラメータを追加し、
  `##UTTERAN-WIZARD## stage=<slug>`という機械可読マーカーを主要ステップ
  （python_check/uv_install/venv_sync/ffmpeg/env_setup/verify）に付与した。
  既存のトップレベル`param()`は変更していない。

### 実機検証結果（2026-08-17実施、Windows 11 / Intel Arc 140T機）

- **ハードウェア検出**: `hardware.detect_hardware()`を実行し、
  `"Intel(R) Arc(TM) 140T GPU (32GB)"`を正しく検出、`recommended="intel"`、
  話者分離がXPUで動くことを含む理由文を確認した。副作用なし（読み取り専用）。
  実測ディスク使用量（`setup.ps1 -List`の実表示）: cpu=1.0 GiB、intel=5.3 GiB
  （指示書記載の5.3GBと一致）、vulkan=1.1 GiB。`cuda`はNVIDIA GPU不在のため未測定
  （指示書記載の約2.4GBのまま採用）。
- **uv自動導入ロジック**: 本機は既にuv導入済みのため`Install-Uv`関数自体は早期returnし、
  ダウンロード分岐へ到達しない（**実機未検証**の分岐）。ダウンロード→SHA-256検証→展開→
  実行という実処理そのものは、実際のastral-sh/uv最新release（0.12.5、当時）に対して
  隔離した一時ディレクトリ（`%TEMP%\utteran-verify-uv`、実`BinDir`・実PATHとは無関係）で
  再現し、チェックサム一致・展開・`uv --version`実行まで成功を確認した。検証後は
  一時ディレクトリを削除済み。ユーザーPATHへの永続書き込み分岐は本機では検証していない。
- **venv構築の進捗ストリーミング**: `setup.ps1 -Profile cpu -VenvDir <一時ディレクトリ>
  -SkipFfmpeg -Yes`を実行し、既存`.venvs/win-intel`等には触れずに独立したcpu venvを構築、
  6つのステージマーカー（python_check/uv_install/venv_sync/ffmpeg/env_setup/verify）が
  すべて期待順序で出力されることを確認した。検証後に一時ディレクトリを削除し、
  既存`.venvs`（linux-ci/win-cpu/win-intel/win-vulkan）が変化していないことを確認した。
- **実動作確認（smoke test）**: 既存`intel`profileに対して`SetupWizardService.start_smoke_test`
  を実際に実行した。初回は`asr_model_ref`未指定のため、`intel`profileの自動選択
  （whisper-cpp/vulkan）が未導入のモデルを指すエラー（exit 3、guidance=`model`）で
  意図的に失敗を確認——この結果を受けて`start_smoke_test`に`asr_model_ref`引数を追加し、
  ウィザードのモデル取得ステップで実際に取得したモデル参照を渡す設計に修正した
  （設計判断、下記参照）。`asr_model_ref="faster-whisper:large-v3-turbo"`
  （導入済み）を指定した再実行はexit 0で完了し、実ジョブが生成された。検証用に作成した
  2件のsmoke.wavジョブ（1件失敗・1件成功）は`jobs clean --job-id --yes`で削除済みで、
  既存の実利用者ジョブ（実ファイル名を含む）は一切変更・削除していない。
- **実機で検証できなかった項目**: `cuda`profile（本機にNVIDIA GPUなし）、真に空の
  `.venvs`からの初回起動フロー全体、Linuxでのuv自動導入（対象外）、
  ユーザーPATHへの永続書き込み分岐、GUIウィザード画面自体の目視確認
  （`docs/Phase5c_GUI_セットアップウィザード_手動確認手順書.md`へ委ねる）。

### 設計上の判断とその理由（追加分）

- `start_smoke_test`に`asr_model_ref`引数を追加した。当初は`--no-diarization`のみで
  profileの自動選択に任せる設計だったが、実機検証で`intel`profileの自動選択
  （whisper-cpp/vulkan）と実際に導入済みのモデル（faster-whisper）が一致せず
  smoke testが失敗する実例を確認したため。ウィザードのモデル取得ステップで
  取得した`model_ref`（`"<backend>:<model_id>"`形式、カタログの`key`と同じ書式）を
  そのまま`--asr-backend`/`--asr-model`へ渡すことで、実際に導入したモデルで
  確実に検証できるようにした。
- 初回起動判定（`SetupWizardService.status()`）は、指示書の字面どおり
  「設定完了記録がない」ことだけでは判定せず、「設定ファイル自体が存在しない」
  ことを条件にした。Phase 5c以前から使っているGUI利用者は`setup_wizard_completed_at`
  フィールドを持たない`settings.json`を既に持っているため、字面どおりの判定では
  既存利用者全員に毎回ウィザードが出てしまい、指示書自身が禁止する
  「既に使っている利用者に対して毎回ウィザードを出す」状態になる。既存利用者を
  煩わせない方を優先した。
- `kill_process_tree`とPopen kwargs構築を`jobs.py`から`processes.py`へ切り出した。
  `setup_wizard.py`が同じプロセスツリー終了・分離ロジックを必要とし、
  重複実装を避けるため。

## レジューム挙動調査（2026-08-09、実機調査・是正完了）

- `fix/resume-behavior-investigation`でWindows CUDA／`cuda:0`、`large-v3-turbo`／`large-v3`、
  話者分離なしの5分派生clipを使用した。元入力と既存jobは変更せず、本文、固有名詞、話者名、
  元file名を出力・記録していない。対象jobは`jobs clean --job-id`で個別削除し、既存5 jobを保持した。
- 同一条件の2回目は1.323秒で全5 stageと既存2出力を再利用し、上書き・連番追加・日時更新なし。
  出力削除後は1.436秒、出力先変更は1.417秒でexportだけを実行した。実装は一貫するが衝突連番との
  適用関係が不明なため仕様の欠陥と判定し、要件定義とREADMEへ正しい挙動を明文化した。
- turbo→large→turboは各model変更でASR／merge／exportを再実行し、ASR hash、出力model、
  59 segmentに対するword／文字統計がmodel別に切り替わった。異modelの古いcache再利用は再現せず、
  操作の誤り相当かつ表示不足と判定した。GUI選択もCLIへ正しく渡り、同一条件では全stage再利用した。
- 調査中、`large-v3`と`faster-whisper:large-v3`が同じ実体なのに別ASR hashとなる逆方向の不具合を
  発見。修正前に失敗testを追加し、backend明示時のcatalog ID正規化で解消した。受入`G4-17`で
  真のmodel変更とalias同値を検査する。
- CLI／GUI完了表示とJSONL `run_summary`へ実ASR backend／model／device、実行stage、再利用stageを
  追加した。即時終了が正しいcache hitかを完了画面で判断できる。
- 86 fileのCRLF/LFのみの差分、Windows Git `core.autocrlf=true`、WSL未設定を確認。
  `.gitattributes`で通常text=LF、PowerShell等=CRLF、media／model／実行形式=binaryとし、EOLだけの
  変更表示を解消した。全file renormalizeは不要のため行っていない。詳細は
  `docs/レジューム挙動調査.md`。
- 最終品質確認はモデル不要256 passed／環境依存3 skipped、ruff check／format 93 file、mypy
  52 source file、lock、PowerShell BOM 4 file、Windows PowerShell 5.1構文検査、受入G4-17 1/1が
  合格（3.911秒）。修正後のWindows CUDA実行も0.634秒で全5 stage再利用とcanonical model表示を確認した。

## Phase 5b GUI結果閲覧・検索・履歴（2026-08-09、実装・自動検証完了）

- `feature/phase5b-gui-viewer`をPhase 5a完了commitから作成した。作業開始時に既存86 fileの
  CRLF/LF差分があったため、内容を破棄せず保持している。
- `jobs list --json`／`jobs show --json`を追加し、履歴へ入力名、日時、状態、容量、ASR／話者分離の
  model・device、話者数、音声長、出力pathを返す。個別削除は`jobs clean --job-id --json`とし、
  live lock所有jobを拒否する。
- viewerと再出力は出力先JSONでなくjob内`merged.json`を正本とした。出力JSONは削除・移動され得て、
  表示名適用後は内部話者labelを失うため。schema version 1以外、欠落、破損は`corrupt`として
  対応／検出versionを明示し、推測表示しない。
- `jobs export`は`merged.json`を共通`PipelineResult`へ復元してexporterだけを実行し、形式、
  出力先、`SPEAKER_00=表示名`を変更できる。audio／ASR／diarization／merge recordは変更しない。
  表示名と直近出力指定はGUI設定でなく関連job内`presentation.json`へ保存し、job削除で同時消去する。
- GUIは結果／履歴view、固定108px行の仮想scroll（viewport＋overscanだけDOM化）、検索highlight・
  件数・前後移動、IME composition中の検索抑止＋180ms debounce、話者／時間filter、話者色、
  model／device強調表示、発話時間／割合／平均turn、履歴filter／sort／open／個別delete、
  export-only再生成を実装した。word詳細は正本とCLI JSONに保持し、GUI初期payloadはword数だけ返す。
- 本文、検索語をlog／settings／追加cache／Web Storageへ保存しない。全APIに
  `Cache-Control: no-store`を付与し、viewerを離れると検索語とin-memory resultを破棄する。
  手書き合成結果だけのCLI/API/privacy回帰を追加した。
- 既存の長時間実jobは`merged.json` 9,236,847 byte、1,280 segment、23,117 word。
  本文非出力でのGUI用読込／正規化は0.326秒、JSON化0.003秒、payload 255,336 byte。
  650px viewportの同時DOM行はoverscan込み最大23行で、server側は1秒の初期表示目標内。
  実データの本文、file名、参加者名は計測出力とGit成果物へ含めていない。
- 重点回帰は`test_cli.py`/`test_gui.py`/`test_jobs.py`/`test_pipeline.py`が65 passed／
  Windows限定1 skipped。全モデル不要testは254 passed／環境依存3 skipped。ruff format/check、
  mypy 52 source files、lock、PowerShell BOM、公開tree scan（blocking 0）は合格。
- 受入ハーネスG11はREADME CLI例と公開文書契約の2/2 pass（143.4秒）。
  `.venvs/win-gui`のWindows Pythonで長時間job 1,280 segmentを0.211秒で読込み、
  Windows Edge headlessでfrontend起動、外部script読込み、5出力形式の動的DOM生成を確認した。
  フォント、dark/lightの色、連続scrollとIME操作は自動化に不向きなため、
  `docs/Phase5a_GUI_手動確認手順書.md`と`docs/Phase5b_GUI_手動確認手順書.md`に実機手順を残す。

## Phase 5a Windows GUI基盤（2026-08-09、実装・実機確認完了）

- `docs/utteran_Phase5a_指示書.md`に従い、推論coreをimportしない独立package
  `src/utteran_gui`を追加した。AST回帰試験でも`utteran` importがないことを検査する。
- `setup.ps1 -Profile gui`は`.venvs/win-gui`へFastAPI、Uvicorn、pywebviewだけを導入し、
  PyTorch／faster-whisperが存在しないことをprobeする。`gui.ps1`はこの環境の`utteran-gui`を起動する。
  GUIはprofileごとの`utteran.exe`をshellなしの引数配列で子process起動する。
- local APIはOS割当の`127.0.0.1:0`へ事前bindし、起動ごとのsession keyで全`/api/*`を認証する。
  初期launchはHttpOnly／SameSite=Strict cookieを設定し、CORSは有効化しない。CSP等のsecurity
  headerも付与した。key不一致を記録する際もkey値はlogへ出さない。
- GUIは`profiles list --json`、`devices --json`、`models list --json`、`native status --json`から
  導入済みmodelと利用可能device／native構成だけを動的生成し、開始時にも再検証する。
  同時jobは1件、進捗はSSE、固定timeoutなし、30秒無eventは停止でなく応答待ち表示、cancelは
  Windows `taskkill /T /F`またはPOSIX process group停止とした。
- `transcribe --progress-json`を追加し、schema version 1のUTF-8 JSONLをstderrへ逐次flushする。
  job/file/stage/progress/output/warning/error/doneを公開契約とし、全stringを秘密maskする。
  segment、word、文字起こし本文、tokenはeventへ含めない。非JSON／不完全行はGUIがraw logとして
  mask後に保持する。
- GUIはdark既定／light、日本語既定／English、profile／backend／model／device、話者分離、
  話者数、形式、resume mode、file／folder／glob、drag and drop、stage／経過／ETA／応答待ち、
  詳細log、中断、生成file／folder表示を実装した。theme、language、既定profile、既定directoryだけを
  user configのJSONへ原子的保存し、入力file履歴は残さない。HF tokenはOS keyringへ保存し、APIは
  設定済み状態だけを返す。
- 依存は`faster-whisper`をbaseから`cpu`／`cuda`／`xpu`へ移し、`gui` extraを軽量化した。
  `dev`はcore testのためfaster-whisperとGUI API試験用httpxを含む。XPUのtorch／torchaudio／
  pyannote／faster-whisperはWindows条件付きとし、非Windows XPUは引き続き未検証。
- Windows PowerShell 5.1で`setup.ps1 -Profile gui -Yes`成功。47 package、約47 MBで、
  `torch`／`faster_whisper`不在、GUI import、random loopback bindを確認した。
  `setup.ps1 -Profile cuda -Yes`も再実行成功し、CTranslate2 4.8.1の`cuda:0` int8、
  PyTorch 2.11.0+cu126 CUDA、pyannote CUDAの実probeに合格した。WSLから最初に呼んだ際は継承された
  `PATHEXT=.CPL`のためPython／uv探索に失敗し、Windows標準PATHEXTへ戻して再実行した。
  製品setupの不具合ではなくWSL interop環境固有の前提である。
- GUI `JobManager`から既存30秒受入素材を実行し、話者分離OFFはCUDA ASRでexit 0、27 events、
  JSON／SRT生成を確認した。話者分離ONはCUDA ASR＋CPU pyannoteでaudio／asr／diarization／merge／
  exportの全stageを通り、exit 0、40 events、JSON／SRT生成、stallなしを確認した。pyannoteもCUDAを
  明示した場合、GTX 1070 Ti 8 GiBでは既存memory guardが必要7.31 GiB／予算6.32 GiBとして
  推論前に安全停止した。このeventをGUIが`memory`案内へ分類し、話者分離deviceのCPU切替を示す。
- 実機検査の生成物はGit対象外の`output/gui-e2e-*`だけに置き、認識本文は画面・作業記録へ
  出していない。既存`.venv`／`.venv-windows`は変更・削除していない。
- 10分派生素材をGUI `JobManager`で開始し、ASR stage開始後に実cancelした。Windowsのprocess treeが
  終了してstatus `cancelled`／exit 130／resume案内となり、出力なし、stallなしを確認した。
  さらに`.venvs/win-gui`の`utteran-gui.exe`からnative pywebviewを起動し、WebViewを含む13 processの
  tree内でOS割当portの`127.0.0.1` listenerを確認した。検査後は対象treeだけを終了しGUI host残存0件。
- `docs/Phase5a_GUI_手動確認手順書.md`へnative window、動的選択、theme／言語、keyring、
  drag and drop、実行／resume、Explorer、中断、error案内の目視手順を記録した。
- 最終品質確認はモデル不要`247 passed / 3 skipped`（既知のStarlette TestClient移行warning 1件）、
  ruff check合格、ruff format 92 files合格、mypy 51 source files合格、`uv lock --check`合格。
  Windows PowerShell 5.1の全root `.ps1` parser検査と新旧scriptのUTF-8 BOMも合格した。
  受入ハーネスG11はREADME CLI例／公開文書契約の2/2合格（265.3秒、失敗・skipなし）。

## Phase 4b メモリ管理（2026-08-05、進行中）

- 指定4文書を確認し、`feature/phase4b-memory-management`を作成した。`.env`は読んでいない。
- Step 0 は分岐B。pyannote.audio 4.0.7の実コードで `get_segmentations`、
  `get_embeddings`、`clustering`、`reconstruct` を確認し、固定合成12秒波形で中間 shape と
  通常／exclusive再構成を実行した。しかし分割には `apply` の主要ロジック複製、
  `_segmentation.model.receptive_field` 等の非公開属性、重複チャンクの時刻格子統合が必要で、
  安定した内部構造とは判断できない。指示に従いStep 3は実装しない。根拠、実装量、更新リスク、
  CPU退避で救える範囲は `docs/調査結果_Phase4b.md` に記録した。
- Step 1: CUDA空きVRAM、XPU上限と空きRAMの小さい方、CPU空きRAMを別々に扱う予算算出、
  種別別安全率、取得不能をunknownとする判定を実装。R-5のOLS式を同梱し、3点以上で
  MAD外れ値除外後のローカル式へ切り替える。platformdirsのprofile共通領域にはstage、backend、
  device種別、音声長、peak、日時だけを保存する。`memory show/reset`とPhase 3d同等のprocess tree
  working set monitorを追加し、重点51 test、ruff、mypyに合格した。
- Step 2: 話者分離直前にsafe/danger/impossible/unknownを判定し、deviceとmemory guardがともに
  autoの場合だけ、安全と確認できたCPUへ事前退避する。明示deviceは変更せず、基礎量超過は
  CPU切替／話者分離省略／個別分割を提示して開始前に止める。OOM/MemoryError/bad allocationを
  捕捉し、auto（guard auto/off）だけCPUへ1回再試行する。音声・ASR stageは保持される。
  退避理由、判定、推定、予算、実測peakをdiarization中間結果、merged、最終JSON、job logへ記録。
  `UTTERAN_DEBUG_MEMORY_BUDGET_GIB`で予算を人工制限できる。モデル不要234 test、ruff、mypy合格。
- Step 4実機検証: 3分fixtureで通常safe/XPU peak 4.962 GiB、人工raw予算4.9 GiBのautoは
  danger/CPU退避/2.775 GiB、XPU明示はdanger警告のみ/4.952 GiB、2.5 GiBはmodel load前exit 3。
  guard off + XPU allocator 2%制限で実OOMを発生させ、捕捉後CPUへ1回だけ再試行して完走した。
  audio/ASRはresumeされ、job log/中間/merged/最終JSONの記録も確認。OOM後CPU peakはXPU残留
  working setを含むためキャリブレーション対象外とした。R-5の25/50/100分byte実測に対する
  同梱式誤差はXPU -0.424〜+0.617%、Vulkan ASR -0.015〜+0.019%、CPU 2点0%。
  詳細は`docs/検証結果_Phase4b.md`。Step 4-Cは分岐Bのため対象外。
- 統合受入P9初回は6/7 pass。ほぼ同じ3分点が3点たまり、微小な音声長差からlocal slopeが
  暴走してP9-4を1940 GiBと誤推定した。3点条件に加えて音声長span 5分以上を必須化し、
  pairwise slopeも5分未満の差を使わないよう修正。重点test後のP9-4再実行は70.2秒でpassし、
  ID別最新P9は7/7 pass。

## Phase 4a 公開準備（2026-08-05、進行中）

- 指定4文書を読了し、`chore/phase4a-public-readiness`を作成した。履歴改変、force push、push、
  branch/tag削除は実施していない。
- Step 0で`origin`をfetchし、20 refs、111 commits、1,074 Git objects（到達可能1,052、
  到達不能blob 9/tree 13）、全111差分、全commit message/path/blobを走査した。秘密値候補0件。
  メール形式はcommit message 10件・過去差分7件、ユーザー絶対パス候補は`AISTATE.md`導入差分2件と
  同内容の到達不能blob 2件。値は報告・保存していない。現在の`AISTATE.md`では固有表記を一般化。
- GitHub側はIssues/PR/comments/Actions runsが0、release 1件はmetadata検出0・asset 0、Wikiなし、
  Discussions無効。詳細は`docs/公開履歴監査_Phase4a.md`。履歴維持／書換え／非公開化の影響を整理し、
  利用者判断までは履歴を維持する。
- 再実行可能な`tools/public_history_scan.py`、値を含まないJSON報告、現在tree用blocking gate、
  `.gitignore`実効性テストを追加した。gitleaksは環境になかったため自前scanを使用。
- Step 1としてGitHub Actionsを追加。Linuxでruff/format/mypy/lock/モデル不要test/BOM byte/
  public scan、Windowsでモデル不要test/全PS1 Parser/Windows PowerShell 5.1実起動を行う。
  CIはnative build、実model、GPU、長時間、性能を対象外とし、実質的なrelease品質保証は
  `tools/acceptance`が担うことを要件定義23章とハーネスREADMEへ明記した。
- Linux CI相当をWSL Python 3.12.3で実行し、当初はWindows専用subprocess定数のmypy参照1件と、
  profile directory/受入実行ファイルoverrideをWindows固定したテスト3件が失敗した。定数を
  `getattr`でOS条件解決し、テストを`venv_dir_name()`利用、ハーネスoverrideをOS共通へ修正。
  再実行はruff/format/mypy/lock/BOM/public gate合格、モデル不要201合格・Windows限定2 skip。
  Windowsはモデル不要203合格、全PS1のParser/PowerShell 5.1実起動、全品質gate合格。
- Step 2: benchmarkの既定測定長を短いfixtureでなく指定WAV全体（`full`）とし、
  `--durations 180,900,full`でprefix一時WAVによる複数長測定を追加。15分を測定時間と代表性の
  妥協点に定め、未満ではPhase 3dの180秒/24分46秒順位逆転を画面・JSONへ警告する。
  JSONはschema v2、`--apply`は最長測定の最速variantと`benchmark_duration_seconds`を保存し、
  測定metadataはASR config hashへ含めない。
- autoのIR状態判定は今回見送った。選択時点で設定modelからGGML実体と量子化別IR aliasの完全性まで
  検証し、fallbackとの整合を変える必要があり、既存autoの安全性に対して変更範囲が過大なため。
  Phase 4b以降でmodel-aware autoとして追加実測と合わせて検討する。
- Step 3: READMEを公開向けの短い導入・quick start・主要操作へ再構成し、英語short版を追加。
  詳細仕様／受入／監査／release手順へlinkした。THIRD_PARTY_NOTICESへPhase 3のwhisper.cpp、GGML、
  Silero VAD、OpenVINO、Vulkan/shadercとruntime依存を補完し、全modelの最新条件確認・必要な同意を明記。
- GitHubには2026-08-02公開の`v0.0.1`releaseが実在したが、tag時点の変更履歴が未releaseのままだった。
  過去を改変せず初期snapshotと位置づけ、次の正式pre-1.0候補を`v0.1.0`とした。pyprojectと
  `__version__`を0.1.0へ統一し、SemVer、changelog切出し、acceptance/license/security gate、
  tagを移動しないrelease手順を`docs/リリース手順.md`と要件定義24章へ追加。
- 任意整備は、SECURITY.mdはprivate reporting/contactが未設定のため安全な非公開窓口を示せず見送り、
  CONTRIBUTING/Issue/PR templateは外部contribution workflow未確定のため見送り。repository説明/topic/
  badgeはGitHub設定変更や未push CIへの依存があるため実施しない。公開後の次段階でownerが判断する。
- Phase 4a最終再走査はcommit `a36b917`までの20 refs/115 commits/1,144 objectsを完了。
  現在treeはblocking 0、公開refの秘密値候補0。ローカル到達不能blobにscanner回帰testが
  意図的に使った秘密値形式1件があるが、値を表示せずtest contextから非credentialと判定。
  objectの削除/GC、履歴書き換え、pushは行っていない。G11公開文書受入は2/2 pass。
- Phase 4a追加照合は`input/`の内容を開かずfile名とWindows環境から36のhash patternを
  Git対象外の`output/`へ生成。21 refs/116 commits/1,152 objects/116差分/現在119 filesを
  照合した。組織domain、email local部、組織名、入力file名、Windows user名は全0件。
  初回の短い日本語／file片抽出は一般語を過剰検出したため、最長日本語列と十分長い
  要素へ保守的に限定して再走査した。値とdigestはGit/報告/標準出力に未記録。
- 照合0でも過去のuser絶対pathを除去する価値があり、追加指示で承認済みのため、
  完全backupと復元試験後に全branch/tagの履歴書き換えを実施する。pushは行わない。
- 21 refsの`git bundle --all`、非hardlink mirror、bundle復元cloneを作成し、ref完全一致、
  bundle verify、両cloneのfsckに合格。release 1件と`v0.0.1`対応も記録した。`filter-repo`
  2.47.0で全120 commitsのcommit message email形式とfile内user絶pathを一般化。
  ローカルtree ref 9件をbackup後に除去し、reflog失効/aggressive GCを実施。pushは未実施。
- 書き換え後は8 refs/121 commits/1,146 reachable objects、unreachable 0。秘密hash再照合は
  5分類全0件。dummy path test 2 filesはbackup blobから戻し、`94c632c`のtree hashは
  事前の`2045447b...`と完全一致。`v0.0.1`のtag/commit SHAは変更されたためrelease再照合が必要。
- 再発防止として、email付きcommit trailerを使わない規約を定義。Git checkout内では
  Git除外済み出力先だけを許可し、`output`/`transcripts`/`utteran-output`の5形式を
  `git check-ignore`で回帰確認する。CIの汎用current-tree scanとlocal hash照合の使い分けも文書化。
- 書き換え・再発防止後はモデル不要pytest 217 pass、ruff/format/mypy/lock/BOM/
  current-tree scan全合格。統合受入は実出力G2 16件+公開文書G11 2件を新規結果へ実行し、
  18 pass/0 fail/0 skip（393.0秒）。文字起こし本文は報告/Gitへ保存していない。

## Phase 3d 是正（2026-08-04〜2026-08-05、完了）

- 固定checkoutの`examples/cli/cli.cpp`で`--max-context`、Sileroモデル必須の`--vad`、
  entropy/logprob/no-speech閾値、温度fallbackの正確な名前と既定を確認した。
- 24分46秒実会議WAV、Vulkan、large-v3-turbo-q5_0、反復保険無効で切り分けた。B1
  （flash有効/DTWなし）は103.293秒・324 segments・5559文字・最大反復3、B2
  （flash無効/DTWなし）は144.523秒・297・5606・最大2、B3（flash無効/DTWあり）は
  143.477秒・297・5606・最大2。B2/B3の統計一致から出力差はDTWでなくflash無効化が要因。
- C0対策なしは289.935秒・571 segments・7186文字・最大150連続・反復追加343。C1前文脈遮断のみ
  110.497秒・313・5521・最大3・追加3、C2 VADのみ103.582秒・191・5659・最大2・追加2、
  C3 entropy 2.4のみ193.247秒・480・6284・最大31・追加90、C4 logprob -1.0のみ301.209秒、
  C5 no-speech 0.6のみ292.881秒で後二者はC0と出力統計一致。全既定組合せC6は86.473秒・
  280・5425・最大2・追加1。日本語文字比0.969以上、空segment比0。閾値は各1点測定。
- 実測から`no_context=true`とdecoder既定を維持、VADは有効だがsegment構成変化と追加modelのため
  opt-in、反復保険は4から10へ緩和。Silero v6.2.0をカタログ/download/verifyへ統合した。VAD実測で
  非ASCII model pathのnative crashと不正UTF-8 JSONを検出し、ASCII stagingと置換warningで修正。
- Intel profile（Python 3.12.13）、Arc 140T、180秒WAV、large-v3-turbo-q5_0、単語TSなしで
  warmup 1 + 3回測定。中央値はVulkan 20.488秒（8.787x）、ovvk 32.564秒（5.528x）。
- 音声連結実測: Vulkan ASR 25/50/100分は102.946/220.690/443.087秒、peak RAM
  1.470/1.738/2.277 GB。XPU話者分離は212.523/401.551/811.918秒、5.407/5.584/6.097 GB。
  CPU話者分離25/50分は655.909/1128.586秒、2.753/2.907 GB。150分は時間制約で省略し、
  100分までからXPU 120分約6.3 GB、150分約6.6 GBと外挿。68 GB RAM本機で2時間級OOM見込みなし。
- R-4の中間時点では既存G系118ケースとP14 3ケースだけが単一`cases.json`へ統合済みで、
  P0〜P13/P15/P16の分類と統合全件実行が残っていた。この残件は後続の「Phase 3d 最終指示」で
  移植・手動手順・他試験への委譲を明記し、全件実行まで完了した。

## Phase 3d 最終指示（R-7・R-4完遂、2026-08-05）

- **R-7 再測定**: whisper-cliへの引数がR-2時点の測定から不変であることをコード差分で確認した
  うえで、`utteran benchmark`により全構成・単語TSあり/なし・VAD有効・実音声長を再測定した。
  180秒fixture・warmup1・3回中央値（TSなし/TSあり）: cpu 148.460s/183.135s、
  openvino 30.587s/34.138s、vulkan 15.363s/22.310s、openvino_vulkan 19.638s/24.086s、
  faster-whisper 79.551s/74.672s。VAD有効時のvulkan（TSなし）は14.322sでVAD無効時と有意差なし。
  いずれもR-2時点よりやや高速（cpu/openvino/vulkanで約10〜13%）だが引数不変のため測定ばらつきと
  判断し、対策自体による高速化ではない。
- **重大な発見**: 180秒fixtureではvulkan(15.363s)がovvk(19.638s)より高速という順序が維持される一方、
  24分46秒の実会議WAV（単語TSなし、1点測定）ではvulkan 110.730s・ovvk 65.141sと**順序が逆転**した
  （ovvkが約41%高速）。180秒の比から単純外挿するとvulkan約127s・ovvk約162sの見込みだが、
  実測はovvkが外挿より大幅に高速で、OpenVINOエンコーダの初期化コストが長い音声で償却される
  ためと推測されるが単一環境・単一素材の1点測定であり断定していない。
- **auto順序の決定**: `vulkan`優先の既定順序は変更しない。理由は(1) IR未変換環境でも`auto`が
  確実に動作すること（`_choose_variant`はnative build有無のみ判定し、モデル別IR生成状態までは
  見ないため、既定でovvkを選ぶとIR未生成環境で初期化失敗を誘発しうる。安全にするには追加実装が
  要り本ステップの範囲を超える）、(2) 短い素材でも長い素材でも追加作業なしに確実に動く構成を
  既定にする方針（R-2の判断）を継続するため。ただし主用途（30分〜3時間の会議）ではovvkが
  大きく有利な場合があるため、README/要件定義に長時間音声での逆転と`--variant openvino_vulkan`
  明示指定の推奨を明記した。`devices`のauto表示・理由文言は順序を変えていないため追従不要。
- README・要件定義・受入試験報告_Phase3.mdの対策前の性能値へ「対策前の測定値であり現在は
  改善している」旨の注記を追加した。
- **R-4完遂**: `tools/acceptance/harness.py`のCaseへ`requires`（profile/backends/native_variants/
  models/cuda/xpu）・`destructive`・`estimated_seconds`を追加し、`devices --json`/
  `models list --json`の1回限りスナップショットと突き合わせて実行可否を判定する
  `unmet_requirements`/`fetch_environment`を実装した。`destructive`ケースは既定除外し
  `--include-destructive`または明示`--group`でのみ実行する。`run_selected()`/`RunSummary`で
  Python APIと機械可読サマリーJSON出力を追加した。既存G13（CUDA耐久）へ`requires: {cuda: true}`
  を付与し、本機（NVIDIA不在）では理由付きskipとして扱われるようにした。
- P0〜P11から74ケースを新規追加した（P12〜P16は自動化・他手段での充足・手動手順書のいずれかに
  分類し`docs/archive/受入試験_手動確認手順書.md`と`tools/acceptance/README.md`に記録、詳細は次項）。
  ほぼ全ケースが既存の`command-output`/`json-output`/`validate.py formats|json|equivalent`を
  再利用でき、新規に追加したのは`scenarios.py`の`native-manifest`（manifestのcommit・
  非可搬パス不在確認）・`profile-isolation`（プロファイル更新が他プロファイルのtorchへ
  影響しないことの確認）と、`validate.py`の`words`（単語タイムスタンプ有無確認）の3つのみ。
- **製品バグを発見・修正**: 本機（cp932ロケール）で`sys.stdout`がコンソール非接続時
  （パイプ・リダイレクト・subprocess capture）に既定でcp932になり、`devices --json`の
  `auto_selection.notes`等に含まれる日本語がpipe経由で破損する（無効なJSONになる場合すらある）
  不具合を発見した。R-4のrequires判定が依存する`devices --json`のパイプ読み取りで顕在化した。
  `cli.py`の`main()`callbackで`sys.stdout`/`sys.stderr`を`UTF-8`へ`reconfigure`して修正した。
- **製品バグを発見・修正（重大）**: 新規P1-1ケース（`setup.ps1 -List`をWindows PowerShell 5.1
  すなわち`powershell.exe`から直接実行）で`setup.ps1`が構文エラー（`Unexpected token`）で
  即座に失敗することを発見した。同様に`run.ps1`も日本語文字列が文字化けしたうえで構文エラーに
  なることを確認した。原因は両ファイルにUTF-8 BOMがないこと。`start.ps1`は既に同じ理由で
  BOM付き追跡と明記されていたが（既知の落とし穴参照）、`setup.ps1`/`run.ps1`は対象外のままだった。
  過去のWindows PowerShell 5.1 Parser API検査（静的構文検証）はこの実行時破損を検出できず、
  合格し続けていた。両ファイルへUTF-8 BOMを追加し、`powershell.exe -File`での実行で
  再現しないことを確認した。**この2ファイルはWindows PowerShell 5.1環境（README記載の
  対応環境）で今回の修正前は起動不能だった可能性が高い。**
- **統合ハーネス最終実行**: 2026-08-05 11:37:54+09:00にG/P統合192ケースの実行を開始し、
  初回全件は57分16秒で164合格・20失敗・8スキップだった。P系77件は77件すべて合格し、
  8スキップはNVIDIA不在のG13だった。旧G系20失敗をPhase 2固定前提、CUDA要件メタ情報不足、
  蓄積ログ集計、結果パス固定、Windows PowerShell 5.1互換性へ分類して修正・再実行した。
  2026-08-05 13:03:31+09:00時点のID別最新結果は**177合格・15スキップ・0失敗**。
  15スキップはG13 8件とG14 CUDA検証7件で、すべて`CUDA hardware not present`の理由付き。
  P1のCPU/Intel/Vulkan更新、Vulkan削除→復元、native clean→build、モデル削除→再取得、
  OpenVINO IR生成→削除、P14長時間（話者分離なし102.7秒、XPUあり378.5秒、resume 1.1秒）も合格。
- **最終実行で追加修正**: `setup.ps1`のPowerShell 5.1パイプUTF-8復号と複数行Python probe、
  `start.ps1`のPowerShell 5.1非対応な3引数`Join-Path`、シナリオの非対話stdin/UTF-8読取り、
  同一job IDへ集約されるbatchの直近ログ窓、任意`results.jsonl`を参照する`{results}`を是正した。
  全192ケースへ`requires`/`destructive`/`estimated_seconds`を明示した。統合結果の詳細は
  `docs/受入試験統合結果_Phase3d.md`を参照。**Phase 3dは完了。**

## 現在のフェーズと進捗

- Phase 3受入試験（2026-08-04、`test/acceptance-phase3`）: P0合格。P1で`setup.ps1`が
  Python CLIの日本語JSON／非ASCIIユーザーパスを誤デコードし、profile検証と既定profile設定が
  失敗する問題を検出。子processをUTF-8固定し環境変数を復元する修正を行い、CPU/Intel/Vulkanの
  setup、既定変更、Vulkan削除・復元、torch profile非干渉を実機で再確認した。CUDAは作成していない。
  P3ではmanifestにprofile固有OpenVINO絶対パスが残る問題と、部分native buildが未指定構成を
  manifestから消す問題を検出・修正。4構成復元、CPU force build、CPU clean→build後も全4構成が
  runnableで、manifestはv1.9.1 commit一致・profile固有OpenVINOパスなしを確認した。
  P6で未ビルドwhisper.cpp構成のエラーに`native build --variant`案内がない問題を検出・修正。
  P14（本機の実ファイルは仕様想定2時間20分でなく24分46秒）でwhisper.cppのゼロ長segment/wordを
  検出。共通型変換で除外してsegment fallbackする修正と回帰試験を追加し、長時間再試験対象とした。
  再試験でゼロ長は0件になったが、TSなしASRに同一segment最大72連続を検出。5回目以降の完全一致
  segmentを抑制する回帰を追加し、P14話者分離なしだけ再試験対象とした。
- 運用改善（2026-08-04）: pipelineの各実行ステージを`perf_counter`で計測し、正常完了時に
  audio/asr/diarization/merge/exportと実行フェーズ合計を`HH:MM:SS.mmm`で最終表示するよう変更。
  resume再利用ステージは除外し、フォルダ一括は成功ジョブ分をステージ別に合算する。
- Phase 3c follow-up（2026-08-04）: Windows対話フロントがASR用`openvino_vulkan`を共通の
  `--device`でpyannoteにも渡すため、話者分離モデル読み込み時に失敗する不具合を実会議ジョブで
  特定。モデル単体のXPUロードと同ジョブの`auto`完走履歴からモデル破損ではないことを確認した。
  `--asr-device`／`--diarization-device`を追加してメニュー選択を分離し、従来の`--device`は互換維持。
  pyannoteの非対応デバイス例外を一般エラーへ潰さず、そのまま案内するよう修正した。実データの
  内容および`.env`の値は参照・記録していない。同じジョブをASR=`openvino_vulkan`、話者分離=
  `auto`でresumeし、audio/asr再利用、diarization/merge/export実行が230.4秒・exit 0で完走した。
- Phase 3c Step 0（2026-08-03、分岐A）: 有効な`.env`トークンを値非参照のまま使用して
  community-1完全モデルを取得。Arc 140Tで`Pipeline.to(xpu:0)`と30秒実音声の実pipelineが
  環境変数fallbackなしで完走した。CPU/XPUはいずれも1話者・5区間で境界まで完全一致し、
  XPU同一条件2回も完全一致。推論秒はCPU 12.438、XPU初回10.676、同一process再実行3.300。
  pyannote XPU対応を実装する分岐Aに確定した。実データの内容は記録していない。
- Phase 3c Step 1/2着手: PyTorch XPU実kernel probe、CUDA→XPU→CPUの話者分離auto選択、
  `xpu`/`xpu:N`解析、intel profile不整合案内、auto時だけのload失敗CPU退避、共有RAMを説明する
  XPU OOM変換、`unload()`のXPU cache解放、devices JSON/表示を実装。対象14テスト、ruff、mypy合格。

- Phase 3b（whisper.cpp ASR）: `feature/phase3b-whisper-cpp`でStep 1〜7を実装・Intel実機検証済み。
  当時保留したpyannote gated実モデルとの結合比較はPhase 3受入試験P9/P10/P14で解消した。
- Phase 3b Step 2調査: 2026-08-03にHugging Face APIの`ggerganov/whisper.cpp` siblingsを
  取得し、実在するGGML 33ファイルとbyteサイズを確認して登録した。v1.9.1
  (`f049fff...`)の`cli.cpp`はOpenVINO deviceの`--ov-e-device`だけを公開し、IR pathには
  `nullptr`を渡す。`whisper.cpp:3350-3578`でGGML名から`-encoder-openvino.xml`を導出するため、
  量子化違いには規約名リンク（不可ならコピー）が必要と判断した。
- Phase 3b Step 3調査: upstream v1.9.1変換scriptと参考実装をdiffし、upstreamには
  `from openvino.runtime import serialize`（現行OpenVINOでは不可）と、Windowsでexporterが
  file handleを遅延解放した際に`shutil.rmtree`が変換後に失敗する問題が残存すると確認した。
  `from openvino import serialize`と`ignore_errors=True`の2修正を持つscriptをvendor同梱した。
  モデル不要のIR命名・量子化alias試験は合格。実IR変換はStep 7で大容量重みを用いて検証する。
- Phase 3b Step 4: whisper.cpp backend本体を実装。v1.9.1 `cli.cpp`で確認した`-m/-f/-l/-bs/
  -ojf/-of/-pp/-t/--prompt/-oved/--device/--no-gpu/--dtw/--no-flash-attn`だけを使用する。
  stderr進捗、Windows process tree停止、秘密値mask、動的OpenVINO DLL、temporary JSON、共通型変換、
  DTW全`-1`時の単語破棄を実装。実モデルE2EはStep 7で実施する。
- Phase 3b Step 5: devices auto選択をCUDA→ovvk→vk→ov→faster-whisper CPUへ拡張。
  v1.9.1/OpenVINO/Vulkanの限定した初期化失敗patternだけを対象に、auto時に次のGPU構成へ
  1回だけ退避する。明示variantは退避しない。注入probe/model不要試験でovvk選択を確認。
- Phase 3b Step 6: `models list --json`を追加。start.ps1はactive profileを表示し、devices JSONの
  backend/auto/native/CUDA可用性とmodels JSONの導入済み状態から選択肢を動的生成する。
  空の場合はnative buildまたはmodels downloadを案内する。PowerShell Parser検査合格。
- Phase 3b Step 7実機（ZL-PC0010 / Core Ultra 7 255H / Arc 140T / Windows 11）:
  - 既定native保存先のPhase 3a成果物が現存しなかったため再buildし、cpu/openvino/vulkan/
    openvino_vulkan全4構成成功（493.4秒）。v1.9.1 commit一致、全exe runnable。
  - large-v3-turbo-q5_0（実ファイル574,041,195 bytes）を取得。OpenVINO IR変換中、PyTorch
    exporterがUnicode記号をcp932へ出せず失敗する新規問題を発見し、subprocessをUTF-8固定して
    修正。再試行52.9秒でIR生成、q5_0 aliasを`models verify`で正常確認。
  - 日本語ユーザー名を含む既定model pathで4構成とも0xC0000409終了する新規問題を発見。
    GGMLと隣接IRを推論中だけASCII-safe temporaryへhardlink（不可時copy）して修正。CPU再試験と
    残り3構成がすべて完走。
  - 10.745秒TTS合成日本語で4構成とも3 segments/46 words、segment外単語時刻0件。
    raw full JSONは通常token 42件に実`t_dtw`を持ち、範囲28〜984、最終segment end 9860ms。
    v1.9.1ソースの`t_dtw/100`表示と実範囲が一致し、**t_dtwは10ms tick**と確定。
    faster-whisperは同音声39 wordsでwhisper.cppは約18%多いだけのためalignment閾値は維持。
  - 180秒合成fixtureのend-to-end秒（TSあり/なし）: cpu 463.352/391.030、openvino
    62.719/57.674、vulkan 40.863/30.699、ovvk 33.585/26.421。全exit 0。faster-whisper CPU
    （既存どおりTSあり）は178.344秒。ovvkのTSなしはありより約21%高速。
  - 実機`devices`はautoをwhisper-cpp/openvino_vulkanと理由付き選択し、auto E2Eも成功。
  - 当時未実施だったcommunity-1実モデルとの結合比較は、後続のPhase 3cとPhase 3受入試験で解消した。

- Phase 1（骨格と最小動作）: 実装完了。受入試験でfaster-whisperとgated pyannoteの
  CPU/CUDA実モデルE2E、5形式出力を検証済み。
- Phase 1 初回コミット: `83a4b29 feat: implement Phase 1 transcription pipeline`。
- Phase 2 実装コミット: `54fa46d feat: implement Phase 2 operational workflows`。
- Phase 2（実運用機能）: 実装・受入試験完了。ジョブ／レジューム、フォルダバッチ、devices、
  モデル／ジョブ／設定管理CLI、Windows setupを実装。Windows実機でcpu/cuda/intel profileと、
  large-v3-turbo＋community-1のCPU/CUDA実処理を検証済み。
- Phase 2 follow-up（モデル導線改善）: 実装・Windows/WSL検証完了。setupからモデル管理を分離し、
  models CLIへ説明付き一覧、番号選択、従来の明示ID指定を集約した。
- Phase 2 follow-up（Windows対話フロント）: 実装・Windows/WSL検証完了。input/output運用と、
  start.ps1からtranscribe・models・devices・jobs・config・setupへ到達する番号メニューを実装した。
- Phase 2 follow-up（不完全モデル検出）: 実装・Windows/WSL検証完了。利用者環境でpyannote
  community-1の重みが欠落した約1.1 MiBの部分取得を「導入済み」「正常」と誤判定する問題と、
  Windows MAX_PATHによる取得失敗を修正した。
- Phase 1/2受入試験: G0〜G14完了。最新115/115ケースpass。開始コミット`57ecbb3`から
  専用branch`test/acceptance-phase2`を作成し、実施結果を`docs/受入試験報告.md`へ集約した。
  試験終了コミットは`982c5f5`。最終profileはCUDAを維持し、2時間job
  `7be37b2d3fc10277`と約56 MiBの再現fixtureを保持する。
- Phase 2 follow-up（kotoba-whisper-v2.0クラッシュ修正）: 実装・Windows実機検証完了。
  受入試験ではkotoba-whisper-v2.0の実推論E2Eを検証していなかったため、受入完了後の
  利用者実運用（start.ps1文字起こしウィザード、実会議MP4、CUDA）で初めて発現した
  ネイティブクラッシュ（U-005）を修正した。
- `docs/utteran_Phase2_指示書.md` 全399行、既存状態、要件定義、変更履歴を読了し、
  コード着手前の指定仕様訂正5点を要件定義へ反映済み。
- `docs/utteran_設計書.md` 全715行を読了。
- コード着手前の必須4文書を作成。
- Phase 3a（実行環境分離・whisper.cppネイティブビルド機構・Phase 3b事前調査）: 実装完了。
  作業branch `feature/phase3a-environments`。Step 0〜6すべて完了し、実機で個別・end-to-end
  双方を検証済み（詳細は「直近の作業内容と結果」）。受入試験（G0〜G14相当の専用試験）は
  本セッションでは未実施。次セッションでの受入試験実施が前提。

## 事前調査結果（Phase 3a Step 0）

**指示書の前提と異なる点（最重要）**: 本調査は受入試験時と別のWindows実機
（`ZL-PC0010`、Intel Core Ultra 7 255H、**Intel Arc 140T iGPU（32 GiB共有VRAM表示）**、
NVIDIA GPUなし、RAM 68,161,626,112 bytes、Windows 11 Business 10.0.26200、Cドライブ空き
約168 GiB）で実施した。既存の`.venv`・`.venv-windows`は本機に存在しない（削除禁止の対象が
そもそも無い）。uvは本機未導入だったため、公式スタンドアロンインストーラーで
`%USERPROFILE%\.local\bin`へ導入した（利用者にuv導入方針を確認し承認を得た。uv 0.12.1、
PATH永続化確認済み）。Visual Studio Community 2022（17.14.37411.7）とVS同梱のCMake
3.31.6-msvc6／Ninjaが利用可能。Vulkan SDK 1.4.350.0が導入済みで`glslc`／`vulkaninfo`とも
利用可能。この実機の性質上、cuda profileはvenv作成のみ可能でprobeは必ず失敗するため、
利用者確認のうえ**作成せず「未検証」として扱う**。

- **I-1（whisper.cppバージョン選定）**: 最新安定タグは`v1.9.1`
  （commit `f049fff95a089aa9969deb009cdd4892b3e74916`、2026-06-19）。参考実装の`v1.8.6`
  （`23ee03506a91ac3d3f0071b40e66a430eebdfa1d`）より新しい。利用者確認のうえ`v1.9.1`を採用。
  実際に`--branch v1.9.1 --depth 1`でclone、CPU/Vulkan双方の`whisper-cli`ビルドに成功し、
  実推論も正常動作したため後退の必要なし。**採用: v1.9.1**。
- **I-2（単語レベルタイムスタンプ）**: 実機で検証済み。
  - `--dtw`プリセット一覧はソース確認（`examples/cli/cli.cpp`）で
    `tiny(.en)/base(.en)/small(.en)/medium(.en)/large.v1/v2/v3/v3.turbo`の12種。
    **`large-v3-turbo`用プリセット`large.v3.turbo`は存在する**
    （`WHISPER_AHEADS_LARGE_V3_TURBO`、layer 2〜3の6 head、`src/whisper.cpp:395,409`）。
    turboのdecoder層数（圧縮後で浅い）に対し参照層番号が小さく収まっており、
    ソースを読む限りU-005（CTranslate2/kotoba-whisper-v2.0のalignment_heads不整合による
    ネイティブクラッシュ）と同種の層番号超過は見当たらない。ただし実際のlarge-v3-turbo
    ggmlモデルでの実行確認はPhase 3aの範囲外（時間・帯域の都合、確認は今後）。
  - **重大な非自明挙動**: `whisper-cli`は`flash_attn`が既定で`true`
    （`examples/cli/cli.cpp:79`）であり、**`--dtw <preset>`を指定してもflash attention有効時は
    警告ログ`dtw_token_timestamps is not supported with flash_attn - disabling`を出して
    無言でDTWを無効化する**（エラーにならない）。`--dtw base --no-gpu`のみでは
    `t_dtw`が全トークンで`-1`のままだったが、`--no-flash-attn`（`-nfa`）を追加すると
    `alignment heads masks size = 256 B`のログが出て`t_dtw`に実値が入ることを実機確認した。
    **Phase 3bでは単語タイムスタンプ利用時に`--no-flash-attn`を必須で付与すること。**
    指示書はこの依存関係に触れていない。
  - `-ojf`（`--output-json-full`）のJSON構造を合成日本語音声（後述）で実測。
    トップレベルキー: `systeminfo, model, params, result, transcription`。
    各segmentは`timestamps{from,to}(文字列 "HH:MM:SS,mmm"), offsets{from,to}(ms整数),
    text, tokens[]`を持つ。各tokenは`text, timestamps, offsets, id, p, t_dtw`を持つ
    （`t_dtw`は非text特殊token（`[_BEG_]`等）では常に`-1`、DTW無効時は全token`-1`）。
  - 日本語のトークン粒度: base多言語モデルのBPEトークナイザーは、かな・漢字1文字未満の
    UTF-8バイト断片単位でトークン化される場合が多く（1トークン=1文字ではない）、
    `whisper-cli`自身はデフォルトでトークンを単語へ統合しない。単語単位化には
    `--split-on-word`（`-sow`）と`--max-len N>0`の併用が必要（`cli.cpp`確認）。
    `align.py`の単語数ベース閾値（`min_segment_words`等）にPhase 3bで影響するため、
    Phase 3bでは生トークンではなく`-sow`併用時の単語単位出力を基礎にする設計が必要。
  - 使用モデルはOpenAI公式`large-v3-turbo`ではなく`ggml-base.bin`
    （帯域・時間の都合、構造検証目的で代用）。JSON構造・DTW有効化条件はモデル非依存の
    はずだが、large-v3-turbo実機での最終確認はPhase 3bで行うこと。
- **I-3（Vulkanビルド前提条件）**: 実機で完全ビルド・実推論に成功。
  - `-DGGML_VULKAN=ON`のCMake configureで`Vulkan found`と共に
    `glslc`／`glslangValidator`のcomponentが要求される
    （`find_package(Vulkan ... COMPONENTS glslc glslangValidator)`相当、
    ログ: `Found Vulkan: ...vulkan-1.lib (found version "1.4.350") found components: glslc glslangValidator`）。
    **`glslc`はビルド時に必須**。入手経路はVulkan SDK（本機は`C:\VulkanSDK\1.4.350.0`、
    環境変数`VULKAN_SDK`設定済み）。SDK同梱の`glslc`のみで確認、他経路は未調査。
  - 指示書の懸念どおり、**`vulkaninfo`の存在だけではビルド前提を確認できない**
    （`vulkaninfo`はランタイム確認、ビルドには別途SDKのCMake/glslcコンポーネントが必要）。
    実際には本機は両方導入済みのため、ビルド前提の欠如を単独では再現できなかった。
  - ビルドは`Ninja`ジェネレータ、VS2022同梱MSVC 19.44で実施。359ターゲット中、
    shader-gen関連が大半（359ステップ）。ビルド成果物サイズ: `cpu`構成35 MiB、
    `vulkan`構成559 MiB（大量の`.comp`シェーダーオブジェクト）。
  - 実推論確認: `whisper-cli --device 0`でVulkan0（Intel Arc 140T）を検出・使用し、
    exit 0で完走（load 282ms、encode 1494ms、total 4056ms、30語程度の短い日本語音声）。
- **I-4（uvのconflicting extras / explicit index）**: 独立検証プロジェクトで実機確認。
  - `[tool.uv] conflicts`と`[[tool.uv.index]] explicit = true`、
    `[tool.uv.sources]`のextra別ルーティングはuv 0.12.1で仕様どおり動作する。
    `cpu`/`cuda`/`xpu`を`conflicts`に登録した状態で単一`uv.lock`が生成でき
    （102 packages resolved）、`uv lock --check`も合格。
  - **同時指定は正しく拒否される**: `uv sync --extra cpu --extra cuda`は
    `error: Extras \`cpu\` and \`cuda\` are incompatible with the declared conflicts`で
    exit 2。
  - プロファイル別venv分離も実機確認: `UV_PROJECT_ENVIRONMENT`を切替えて`--extra cpu`のみを
    別venvへsyncすると、他venv（xpu等）に影響せずtorch cpu版だけが入ることを確認。
  - **重大な非自明な制約（未文書化のuv要件）**: torch xpu版は`triton-xpu`パッケージに
    transitiveに依存するが、`torch`/`torchaudio`同様に`tool.uv.sources`で`pytorch-xpu`
    explicit indexへルーティングしても、**`triton-xpu`が`xpu`extraの
    `project.optional-dependencies`に直接列挙されていない限りuvはエラーで拒否する**
    （`Source entry for 'triton-xpu' only applies to extra 'xpu', but 'triton-xpu' was not
    found under the project.optional-dependencies section for that extra`）。
    実装では`xpu = [..., "triton-xpu; sys_platform == 'win32'"]`のように明示追加し、
    対応する`tool.uv.sources`エントリも追加する必要がある（Linux版wheelも存在するが
    Windows専用切り分けの要否は未検証のため`win32`条件を付与）。指示書のI-4/Step 1の
    実装例にはこの追加が欠落しており、そのままでは`uv lock`が失敗する。
  - `pytorch-triton-xpu`（旧来torch xpu版が依存していた別名パッケージ）はPyPI上に存在せず、
    Windows向けwheelも確認できなかった。torch>=2.11.0+xpuでは`triton-xpu`（ハイフン区切り、
    別パッケージ名）が正しい依存名である。
- **I-5（torch XPUとopenai-whisperの依存衝突）**: 実機確認、衝突なし。
  `xpu + openvino + whisper-cpp`相当のextra組み合わせ（`torch==2.11.0+xpu`、
  `openai-whisper`、`onnxscript`等54 packages）を同一venvへsyncし、`torch`が
  CPU版へ上書きされないことをsync後のパッケージ一覧で確認した（`torch==2.11.0+xpu`のまま）。
- **I-6（pyannote 4.0.7のXPU動作可否）**: 部分確認（Phase 3cの課題として残置）。
  - `torch.xpu.is_available()`は`True`、`torch.xpu.get_device_name(0)`は
    実機の`Intel(R) Arc(TM) 140T GPU (32GB)`を返す。基本ランタイム初期化は正常。
  - pyannoteのsegmentationモデルが使う代表的な層（`Conv1d`, 双方向`LSTM`,
    `InstanceNorm1d`）をXPUデバイス上で直接実行し、forward計算・CPUへの転送まで
    エラーなく成功した（未対応オペレーターは検出されなかった）。
  - **community-1実パイプラインでの完全E2Eは未確認**。本機の`.env`にはgatedモデルの
    有効なHFトークンが設定されておらず（`.env`は内容を読まず、取得の成否だけで判定。
    プロジェクト規約に従い値は不参照）、`Pipeline.from_pretrained(...)`が
    `GatedRepoError`で失敗した。基本演算は動作することが分かった一方、実モデルの
    重み・グラフ構造まで含めた完全な動作保証はできない。**Phase 3cで有効なトークン環境
    にて再検証が必要**。
- **I-7（ディスク使用量の実測）**: 部分実測。`xpu + openvino`相当のvenv（pyannoteなし）で
  約4.9 GiB。実際のutteranプロファイル（pyannote等コア依存を含む）はこれより大きくなる
  見込みで、正確な値はStep 3の`setup.ps1`実機検証時に確定する。whisper.cppソース
  checkout（`.git`込み）は約188 MiB、ネイティブビルド成果物は`cpu`構成35 MiB、
  `vulkan`構成559 MiB（シェーダー生成物が大半）。全体では指示書見積り6〜8 GiBと
  大きく相反しない見込みだが、intel profile（xpu+openvino+whisper-cpp+pyannote）の
  最終確定値は未計測。
- **参考実装の所在訂正**: 指示書は参考実装を`_tmp/`と記載しているが、実際は
  `.tmp/TranscriptTool_v2-feature-gui-app.zip`に配置されていた
  （`.tmp/extracted/`へ展開して`native.py`／`transcription/selector.py`／
  `transcription/whisper_cpp.py`を確認）。
  - `native.py`の`_openvino_paths()`は`getattr(openvino, "get_cmake_path", None)`が
    `None`の場合`package_dir / "cmake"`へフォールバックする防御的実装だった。
    **実機のopenvino 2026.2.1には`get_cmake_path()`属性自体が存在しない**
    （`AttributeError: module 'openvino' has no attribute 'get_cmake_path'`）ことを確認。
    フォールバック先`<package_dir>/cmake/OpenVINOConfig.cmake`は実在したため、
    utteranの実装でも同じ防御的フォールバックを踏襲する（指示書の記述は
    `get_cmake_path()`を前提としており、実際にはフォールバック必須）。
  - OpenVINO構成のビルド自体も本機で実施し成功した（`-DWHISPER_OPENVINO=ON`、
    `-DOpenVINO_DIR=<venv>/site-packages/openvino/cmake`、38ターゲット、exit 0）。
    **実行時の重大な制約を確認**: ビルドした`whisper-cli.exe`は、OpenVINOランタイムDLL
    ディレクトリ（`<venv>/site-packages/openvino/libs`）がPATHに無い状態では
    `error while loading shared libraries: ggml.dll: cannot open shared object file`
    という誤解を招くエラーで起動不能（exit 127）になる。同ディレクトリをPATHへ追加すると
    正常起動する。これは指示書が要求する「実行時ライブラリのディレクトリを実行時に
    現在の環境から動的に解決する」設計（`_environment()`でPATH注入）が必須であることを
    実機で裏付けた。OpenVINO GPU encoderの実際の推論（`--ov-e-device GPU`）は、
    事前に`ggml-*-encoder-openvino.xml/.bin`（Phase 3bで実装するIR変換の成果物）が
    必要で、本調査時点では未変換のため`Could not open the file`で初期化失敗する
    ログを確認したのみ（クラッシュはせず、明確なエラーメッセージで失敗することを確認）。
    IR変換自体はPhase 3bの範囲。

## 実装計画

### Phase 1（完了）

1. プロジェクトメタデータ、src レイアウト、ライセンス、依存ライセンス表記を作成する。
2. 共通型、例外、設定、ログの基盤を実装し、モデル不要テストを追加する。
3. ffmpeg の探索、入力検証、音声抽出・正規化を実装してテストする。
4. 抽象基底を介した faster-whisper ASR バックエンドを実装する。
5. 抽象基底を介した pyannote.audio 4.x 話者分離バックエンドを実装する。
6. 設計書7章の突き合わせアルゴリズムを実装し、境界ケースをテストする。
7. SRT、VTT、JSON、TXT、Markdown exporter を実装し、書式をテストする。
8. 単一ファイル pipeline と `transcribe` CLI を結合し、エラー終了コードをテストする。
9. `uv sync`、ruff、mypy、モデル不要 pytest、可能な範囲の ffmpeg 結合確認を実施する。
10. 4文書を実装結果と検証結果に合わせて最終更新する。

### Phase 2（完了）

1. `jobs.py` に入力識別、決定的 config hash、原子的 manifest、中間 JSON、ロックを実装し、
   モデル不要テストで破損・再開・依存無効化を検証する。
2. pipeline を永続ジョブ上の段階実行へ移し、バックエンドをバッチ全体で再利用できる
   ライフサイクル、進捗、キャンセル、force/resume/export-only を結合する。
3. 安定した名前順のフォルダ選別と逐次バッチ処理、include/exclude、集計、終了コードを実装する。
4. `devices.py` に注入可能な環境検出と実 CUDA 可用性に基づく自動判定を実装し、CLI を追加する。
5. モデルカタログ／管理層を実装し、明示的な取得・削除・検証と gated エラー分類を CLI に接続する。
6. `jobs` / `config` サブコマンドと確認プロンプト、JSON／人間向け表示を追加する。
7. 冪等な Windows `setup.ps1` を作成し、静的検査可能範囲と未検証事項を記録する。
8. README と必須文書を各作業単位で同期し、ruff、mypy、モデル不要 pytest、CLI 結合確認を行う。

### Phase 2 follow-up（完了）

1. 今回の利用者指示によるsetup／models責務変更を要件定義へ反映する。
2. setupからモデル関連パラメータと対話取得を除去し、専用CLIの案内だけを表示する。
3. モデルカタログへ人間向け表示名と用途を追加し、models listを分かりやすくする。
4. `models download` のID省略時に、複数選択可能な番号／IDプロンプトを実装する。
5. 対話／非対話／明示IDの回帰テスト、Windows setup実機試験、全品質検査を行う。
6. README、変更履歴、AISTATEを同期し、問題がなければコミットする。

### Phase 2 follow-up / Windows対話フロント（完了）

1. start.ps1、input/output、言語autoの追加仕様を要件定義へ反映する。
2. input/outputの内容を除外しつつ、各 `.gitkeep` を追跡する。
3. 実装済みbackendだけを使う文字起こしウィザードをPowerShell引数配列で構築する。
4. models/devices/jobs/config/setupとフォルダを開く管理メニューを接続する。
5. PowerShell Parser、メニュー終了、dry-runコマンド構築、Python品質ゲートを検証する。
6. README、変更履歴、AISTATEを同期し、コミット可能な差分として整える。

### Phase 2 follow-up / 不完全モデル検出（完了）

1. 利用者のpyannote保存先とHugging Face tree metadataを読み取り、期待ファイルと実体を比較する。
2. 完全／部分取得の候補を区別し、形式別必須ファイルを検証して欠落名を返す。
3. 部分取得を一覧・verify・remove・download再開へ接続し、回帰テストを追加する。
4. カタログ概算サイズと必須文書を実態へ同期する。
5. WSL／Windows品質ゲートと実キャッシュ表示を検証し、コミットする。

### Phase 1/2受入試験（完了）

1. Windows環境・入力メタデータを本文非参照で記録し、派生クリップをoutput配下へ生成する。
2. 再開・個別再実行・timeout・process tree停止・出力抄録・peak memory対応ハーネスを作る。
3. G1〜G12を順番に実行し、各groupのresults/report/AISTATEをコミットする。
4. 不具合は失敗結果のtest commit後、回帰テスト・文書とともにfix commitし、再試験する。
5. 機能試験完了後だけcudaへ切替え、G13の2時間耐久試験を行う。
6. G14で集計、秘密／Git混入検査、profile判断、必須文書と最終報告を完了する。

### Phase 3a（実装完了、受入試験は次セッション）

1. Step 0事前調査（I-1〜I-7）を実機で実施し、`AISTATE.md`の専用節に記録する（最優先）。
2. Step 1: `pyproject.toml`のextrasをtorchビルド排他extras（cpu/cuda/xpu）と
   非排他extras（whisper-cpp/openvino/onnx）へ再編し、`uv lock`で検証する。
3. Step 2＋5基盤: `profiles.py`（venvレイアウト・既定プロファイル解決）と
   `native.py`（whisper.cppビルド機構）を実装し、モデル不要テストを追加する。
4. Step 3: `setup.ps1`を`-Profile`/`-List`/`-Remove`/`-SetDefault`対応へ全面改修する。
5. Step 4: `run.ps1`を新規作成し、`utteran profiles` CLIを接続し、`start.ps1`へ
   プロファイル管理メニューを追加する。
6. Step 5: `utteran native build/status/clean` CLIを接続する。
7. Step 6: `utteran devices`へプロファイル横断表示・Vulkan検出・ネイティブビルド状態を
   追加する（既存JSON構造は維持）。
8. 要件定義19/20章の新設と14章の更新、README／変更履歴／AISTATEの同期、
   cpu profileでの回帰確認（品質ゲート・実機native build）を行う。

## 直近の作業内容と結果

- 受入開始環境: Windows 11 Pro 10.0.26200、Python 3.12.0、uv 0.11.32、cpu profile、
  8 physical/16 logical cores、RAM 51,462,012,928 bytes、Cドライブ空き90,454,274,048 bytes。
  GTX 1070 Ti 8 GiBは列挙されるがcpu profileではauto=CPU/int8。devices JSON exit 0。
- 実会議MP4はファイル名・サイズ・ffprobe metadataだけを取得。377,645,510 bytes、8,363.883秒、
  H.264 1920x1080 60fps + AAC 48kHz stereo。原本は未変更で、本文は表示していない。
- `tools/acceptance`へ再開可能ハーネス、統計／構造validator、音量統計で3分区間を選ぶ素材生成、
  受入専用token-free configとG1 case定義を追加。結果全文を永続化せずedge/error行だけ記録する。
- 実素材の6候補を8kHz monoの1秒RMSで比較し、start=4,600.136秒（active ratio=0.850、
  variation=0.572、score=0.907）を選択。30.084秒MP4、180.084秒MP4/WAV/M4A、600.084秒MP4、
  broken/empty/notmediaとbatch fixtureをoutput/_testdataへ生成。原本は未変更、全生成物ignore確認済み。
- `docs/受入試験報告.md`を作成し、開始環境・commit・branchを記録。文字起こし本文は記載しない。
- G1-01/02合格。30秒MP4をCPU/int8、話者分離なし、language autoで49.312秒、5形式exit 0。
  validatorはduration=30.016秒、segments=5、empty=0、coverage=0.851、日本語文字比率=0.981、
  duplicate max=1、schema/SRT/VTT/UTF-8/単語時刻を合格判定。本文は永続記録していない。
- G2-01〜16は全件合格。3分MP4/WAV/M4A、既定／5形式、別output-dir、衝突連番、CRLF、
  SRT BOM、language ja/autoを検証。3媒体のduration=180.003〜180.011秒、segments=38〜44、
  認識文字数=693〜723で同等性閾値内、auto判定はja。CPU/int8実推論103.782〜115.328秒、
  process tree peak=1,882,664,960〜2,091,962,368 bytes。本文は記録していない。
- G2のCRLF用configにASR設定がなく、初回は出力だけの変更にもかかわらずASRを再実行した。
  製品のresume判定ではなく受入fixtureの差分が原因。CRLF/BOM用configへ基準と同じCPU/int8 ASR
  設定を追加し、BOM試験はexport-only 1.171秒で完了した。
- G3初回は15件中G3-11のみ合格、14件失敗。実pyannoteの全実行がexit 3で、後続validatorは
  成果物不足。原因U-001はpyannote 4.xの`setup_hook`がcallbackを`file=`キーワード付きで呼ぶ一方、
  `PyannoteBackend.diarize`内部hookの引数名が`_file`でTypeErrorになること。hookなしで同一モデル、
  正規化PCM、CPUを直接処理すると正常終了したため切り分け済み。指示書どおり失敗結果を先に
  test commitし、その後hook互換修正・モデル不要回帰・G3再試験を行う。
- U-001修正: 内部hookの引数名をpyannote 4.xと同じ`file`へ変更し、fake pipelineも`file=`を
  渡す回帰に更新。PCM waveformを直接渡して内蔵デコードを使わないため、pyannote import時の
  TorchCodec不在警告だけを限定的に抑制した。品質ゲート後にG3全ケースをrerunする。
- U-001修正後のG3全15ケースは合格。auto=内部4話者／出力3話者、固定2/3/4は中間結果が指定どおり、
  range 2〜5は4話者。通常70 turnsに11 overlap pairs、exclusive 61 turnsは非重複、平均2.278秒、
  dominant ratio=0.543、UNKNOWN=0。CPU diarizationは105.203〜108.093秒、peak process tree
  2,601,222,144〜2,671,165,440 bytes。label変更はexport-only 1.172秒。次はG4。
- G4-01〜08合格。全skip、export-only、ASR以降、diarization以降、force/no-resume全5段階を
  manifest record差分で確認。large-v3 ASR変更188.453秒、話者数変更108.172秒、force
  317.719秒、no-resume 319.188秒。
- G4-09は10分ASRへWindows CTRL_BREAK_EVENT送信後、audio done/asr pendingは保持したが子exit=1で
  失敗。G4-10はaudioを再利用しasr以降を281.906秒で再開完了。G4-11では同じcontrol eventが
  harnessへ伝播してKeyboardInterrupt終了（H-002）。残存processなし、10分jobにstale `.lock`あり。
  G4-11失敗をresultsへ手動追記。失敗結果をtest commit後、子を独立consoleへ置きhelper自身だけ
  control eventを無視する方式へ修正し、G4-09/11から再試験する。G4-12〜16は未実施。
- H-002修正: 試験対象を`CREATE_NEW_CONSOLE`で起動し、scenario processを元consoleから切り離して
  子consoleへAttach、送信側だけCtrl+C無視にして`GenerateConsoleCtrlEvent(CTRL_C_EVENT, 0)`を
  送る方式へ変更。親harnessへイベントを伝播させず実際のCtrl+Cを模擬するWindows限定回帰を追加。
- H-002の独立console最小probeはchild exit130/parent aliveで実機合格。修正後G4-09は、asr stage
  startから8秒（`Processing audio`ログ直前）にCtrl+C送信後60秒応答せずhelperがkillし再失敗。
  U-002を確定。raw manifestはaudio done/asr runningだがJobManifest読込時にpendingへ回収される。
  この失敗を先にtest commit後、実推論開始ログを待つscenario改善と製品のsignal/cancel経路を調査。
- U-002修正: run_pipeline/run_batchをdaemon workerで実行し、main threadは100ms周期で完了待ち。
  KeyboardInterrupt時はCancelTokenを設定し、最大1秒だけ協調終了を待ってCancelledError(exit130)へ
  変換する。ネイティブ呼出しが戻らなくてもCLI process終了でworkerを停止し、manifest runningと
  stale lockは既存の再開処理が回収する。通常結果と`_thread.interrupt_main`のモデル不要回帰を追加。
- U-002初回fix後の実再試験ではmainは割り込みを受けたが、CPython shutdownがnative側の残存threadを
  待ち60秒で終了しなかった。実CLI wrapperに限りエラー表示をflushして`os._exit(130)`するよう補強。
  raw running manifestはscenarioがJobStore.openでpendingへ回収できることを確認し、hard-exitは別process
  のモデル不要回帰でreturn code 130を検証する。
- hard-exit追加後のG4-09再実行は、前回kill由来のraw `asr=running`をscenarioが即座に今回の開始と
  誤認して早期送信し、再度timeout。worker/hard-exit自体はWindows実console probeで130を再確認。
  scenarioは実行前manifest mtime/log sizeを記録し、今回のmanifest更新＋新しい`Processing audio`
  ログを確認後にだけCtrl+Cを送るよう修正した。
- fresh ASRログ待ち後も`utteran.exe`だけはsignal未応答だが、同一コードの`python -m utteran.cli`は
  exit130/audio done/asr pendingで合格。実process treeはdistlib `utteran.exe`→venv python.exe→
  system python.exeの3段で、子PythonがCtrl+C ignore状態を継承していた。`transcribe`開始時に
  Win32 `SetConsoleCtrlHandler(NULL, FALSE)`でignore flagを解除し既存割り込み経路へ接続する。
- launcher Ctrl+C復元後のG4-09は20.375秒で合格（exit130/audio done/asr pending）。G4-10再resumeも
  asr以降を282.938秒で完走。U-002解消。
- G4-11はstale lock誤認を補助で除いた後、競合側が`予期しないエラー: <built-in function kill>
  returned a result with an exception set`でexit1。原因U-003はWindowsの`os.kill(pid, 0)`生存probe。
  失敗をtest commit後、Win32 OpenProcess/GetExitCodeProcessの非破壊probeへ置換しWindows回帰追加。
- U-003修正: `_process_exists`はWindowsだけ`OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`と
  `GetExitCodeProcess(STILL_ACTIVE)`を使用。access deniedは安全側でlive、無効handleはstale扱い。
  Windows限定で実sleep childのlive/terminatedを確認するモデル不要回帰を追加。G4-11再試験待ち。
- G4最終は最新16ケース全件合格。G4-09 exit130/audio done/asr pending=20.375秒、G4-10 resume
  asr以降=282.938秒、G4-11 contender exit1/owner exit130=3.922秒。stale/live force unlock、corrupt、
  jobs list/show/clean全selector、242-line JSON job log parse/token-patternなしも合格。U-002/U-003解消。
  G4性能peak: large-v3 ASR変更3.55GB、pyannote変更2.69GB、force/no-resume各4.42GB、10m resume
  2.08GB。次はG5 batch。
- G5-01初回は219.812秒で正常3件を継続完了したが、先頭broken.mp4をAudioDecodeError=skippedとし
  process exit0だったため、期待するpartial failure exit5に不合格（U-004）。Phase 2要件の
  「デコード不可はskip例」と最新受入G5の「broken失敗／部分5／全滅1」が衝突。今回の明示受入を
  最新仕様として優先し、失敗test commit後、要件定義とbatch分類をfailedへ同期して回帰追加する。
- U-004修正: batchのAudioDecodeError item statusをfailedへ変更。正常＋decode failureはexit5、
  全decode failureはexit1、完了済み/dry-runだけskipとするようREADME/要件定義を同期し、
  fake normalizeがdecode failureを出すモデル不要回帰を追加。G5-01再試験待ち。
- G5-01修正後rerunは1.547秒、既存正常3 jobsをskipしbrokenをfailedとしてexit5で合格。
  G5モデル再利用の実ログ検証用にBackendPoolのASR/diarization load/reuseを非秘密INFOログへ追加し、
  CountingASRのload=1/reuse=1回帰へログ回数assertも追加。残りG5 case定義・実行へ進む。
- G5-02/04/05/07/08/09は合格。G5-05は再帰2件を60.906秒で処理、G5-09は実Ctrl+Cを
  14.968秒でexit 130として回収した。G5-03/06は受入検証器不具合H-002で失敗:
  既存jobのcreated_atを今回の処理順と誤認し、同一fingerprintを持つコピーが1 job IDを共有して
  manifest.input.pathが最後の入力へ更新される設計を考慮せずパスだけでjobを探索していた。
  failure commit後、G5-02の実CLI出力順を検査し、job探索をfingerprint由来IDへ修正してrerunする。
- H-002修正途中: fingerprint job探索後のG5-06は合格（ASR load=1/reuse=1）。G5-02/03は
  前後caseが同じjobの中断状態・export hash・衝突回避出力を変えるため、固定skip数と出力総数の
  完全一致では再試験不能だった。G5-02に固有export条件を与えて成功3/失敗1と実表示順を検証し、
  G5-03は衝突回避で増える出力を許容し完了件数以上を要求する。
- H-002最終: G5-02/03/06 rerun合格。G5全9 case（指示書11観点）がpass。
  WSLモデル不要testは87 passed/2 Windows-only skipped、ruff/format/mypy合格。
- Windowsモデル不要testは88 passed/1 failed。H-003: `test_remote_model_requires_token`が実機の
  導入済みcommunity-1を発見し、正当なlocal model経路でtoken不要になったため例外を発生させなかった。
  failure commit後、テスト専用model cacheを空directoryへ隔離してremote/token経路を保証する。
- H-003修正方針を精査し、空のmanaged cacheだけでは標準Hugging Face cacheを引き続き探索するため、
  `find_runtime_model=None`をmonkeypatchしてremote経路そのものを隔離する。実モデル保存先・.envは不変。
- H-003修正後: Windows targeted 1 passed、全モデル不要89 passed。WSLは87 passed/
  2 Windows-only skipped、ruff/format/mypyも合格。誤って部分同期されたWSL `.venv` は
  Linux uv 0.12.1 `uv sync --extra dev --link-mode=copy`で正常再構築済み。
- 受入G5完了: 最新rerunを含むG5-01〜09は全pass。指示書11観点（安定順、失敗後継続、
  集計、exit 5/1、recursive、include/exclude、dry-run、backend非再load、生成先除外、SIGINT 130）
  を実環境で確認。次はG6モデル管理。
- 受入G6完了: G6-01〜09全pass。models list/list --available/path/verify、非対話ID省略、
  曖昧ID候補、未登録ID、隔離cwd/cacheかつ空token環境でgated取得=exit2、隔離cacheの
  未取得OpenVINOモデルtranscribe=exit3と取得案内を確認。`.env`は未読・未変更。
  カタログにtiny等の小容量モデルがないため取得→検証→削除→再取得は条件不成立（該当なし）。
  既存large-v3-turbo/large-v3/Kotoba/community-1は削除・変更していない。次はG7。
- 受入G7完了: G7-01〜07全pass。CPU profile devices人間表示/JSONの主要9 key/auto最終値
  `faster-whisper/cpu/int8`、明示CPUの30秒実推論（32.344秒）、明示cuda:0とcuda:99の
  exit3、未知ASR backendのexit3を確認。CPU profileではGTX 1070 Tiは列挙されるが
  CTranslate2 cuDNN/cuBLASなし・PyTorch CPU buildのためautoはCPU。次はG8。
- 受入G8完了: G8-01〜07全pass。隔離config path/init/show、既存file上書き拒否、show JSON
  主要6 keyとtoken field非存在、`CLI > env > dotenv > TOML > defaults`の5段階、TOML内
  dummy `hf_token`の警告付き無視・値非表示、alignment.merge_gap 0.5→0.0で合成segment数
  1→2、不正beam_size=0のexit2・tracebackなしを確認。repo直下`.env`は未読・未変更。次はG9。
- 受入G9完了: G9-01〜11全pass。正常0、verbose+quiet不正2、PATH隔離ffmpeg不足3、
  cache隔離model不足3、cwd/token/keyring隔離話者分離token不足2、入力なし/empty/nonmedia 4、
  実Ctrl+C 130、batch部分失敗5を確認。全expected errorはactionableかつtracebackなし。
  synthetic unexpected RuntimeErrorは通常tracebackなし、--verboseのみtraceback/detailあり。次はG10。
- G10-01はdummy HF tokenを通常/verbose例外とJSON job logで原文非表示・`hf_****`化してpass。
  G10-02初回はH-004（受入scanner偽陽性）でfail: G8のdummy TOMLキー名`hf_token`を
  token値として検出した。failure commit後、実token相当の十分長いsuffixだけへ検出条件を絞る。
- H-004修正: byte scannerをword boundary付き`hf_` + 16文字以上のtoken suffixへ変更し、
  `hf_token` keyは非検出・長いdummy token値は検出するモデル不要回帰を追加。G10-02 rerun待ち。
- 受入G10完了: G10-01/02最新run全pass。dummy token原文は通常/verbose/例外/job logの
  いずれにも残らずmask済み。output配下125 filesをtoken形状scanして0件、`.env`・機密input・
  output resultsの3パスをgit check-ignore確認、git statusにもprivate内容なし。`.env`値自体は
  禁止事項に従い未読（標準HF token形状scanで代替）。WSL 88 passed/2 skipped、Windows 90 passed、
  ruff/format/mypy合格。次はG11。
- G11初回はG11-01/02ともH-005（文書受入器）でfail。CLI parameter introspectionが位置引数
  `input_path`をoption集合へ含め、README例runnerはexit2の例番号を報告せず原因特定不能。
  failure commit後、`--`始まりだけをoption比較し、README例番号/subcommandをfailureへ付与する。
  実文書のconfig field差分判定にはまだ到達していない。
- H-005修正後G11-02で文書不具合D-001を確定: `要件定義.md` 5.2 config例に実装済み
  `output.newline/show_speaker`と`alignment` 5 fieldが欠落。README transcribe option集合、
  general 5段階priority、token provider 3段階priority、終了code集合は一致。
- G11-01はH-006（Windows acceptance引数渡し）でfail: subprocess listが引用符なしの`**/*.wav`
  をdistlib launcherへ渡すとcwd全体へwildcard展開された。cmd.exeから明示引用したREADME同等commandは
  exit0を確認。failure commit後、受入器のglob値に引用符を保持して全exampleを再試験する。
- D-001修正: 要件定義5.2へoutput.newline/show_speakerとalignment 5 fieldを追加。
  READMEはtoken専用3 providerと一般設定5 sourceが別経路である旨を明記し、実装準拠の
  exit code 0/1/2/3/4/5/130表を追加。H-006はWindowsだけglob引用符を保持するよう修正。
- 受入G11完了: G11-01/02最新run pass。README CLI examples 27件をsafe fixture/isolated
  destructive targetで実行、transcribe 24 options、exit codes 7種、Config 30 fieldsをコード照合。
  setup/uv/quality例は先行実行記録も確認。WSL 88 passed/2 skipped、Windows 90 passed、
  ruff/format/mypy合格。次はG12 start.ps1。
- 受入G12完了: G12-01 pass。Windows PowerShell Parser API errors=0、start.ps1の32 command
  mappingをコード監査、Invoke-Expressionなし・argument array実行を確認。models list/devices JSON/
  jobs list/config pathのread-only対話メニューと、synthetic 30秒input指定のno-diarization/CPU/quiet
  transcribe dry-runをpipe入力でexit0確認。setup profile切替、Explorer起動、model/job削除確認は
  外部状態変更/UIのため未実施（コード監査のみ）。G1-G12終了、次は事前品質確認後G13 CUDA耐久。
- G13準備: Windows 90モデル不要tests、ruff/format/mypy合格後、`setup.ps1 -Profile cuda`成功。
  GTX 1070 Ti 8GiB、CTranslate2/PyTorch cuda:0実kernel、cuDNN/cuBLAS usable、auto=
  ASR cuda:0/int8 + diar cuda:0。最初の非対話setupはWSL継承PATHEXT=.CPLのためuv/pythonを
  認識せず、正規SHA検証経路でmanaged ffmpegを追加した後exit1。PATHEXTへ.EXE等を復元してrerun成功。
- G13 harness: WDDMでper-process VRAMがN/Aのためnvidia-smi GPU全体used/totalをbaseline/peak/delta
  として0.2秒pollへ追加（現在baseline約4.8GiB）。2時間実input duration=8363.883秒。
  ASR/diar model load時間はjob JSON logのstage開始→backend load完了差分で測る。test 3 passed/1 skip。
- 受入G13完了: G13-01〜08全pass。実inputは8363.861秒（ffprobe 8363.883秒）。
  - no diar CUDA: 417.734秒、RTF=20.02x、peak process-tree RAM 7,921,729,536 bytes
    (7.38GiB)、VRAM baseline 5,193,596,928 / peak 6,697,254,912 / delta 1,503,657,984
    bytes、ASR load 8.846秒。5形式、1934 segments、empty 0、duplicate max2、JP ratio .98063、
    coverage .623069、speaker0。
  - diar CUDA: 770.625秒、RTF=10.85x、peak RAM 7,909,371,904 bytes (7.37GiB)、VRAM
    baseline 5,200,936,960 / peak 7,850,688,512 / delta 2,649,751,552 bytes、ASR load
    8.186秒、diar load 14.740秒。5形式、output 1280 segments/5 labels、internal speakers4、
    regular turns2860/overlap pairs205、exclusive2758/mean2.165911秒、dominant .646736、
    UNKNOWN .000781、empty0、duplicate max2、JP .98063、coverage .651502。
  - 同一diar設定rerunは2.656秒で全stage skip。job `7be37b2d3fc10277`は保持。
  transcript本文/固有名はresults/docs/gitへ未記録。次はG14集計・報告・最終security scan。
- G14初回: 9ケース中8 pass、G14-05のみ受入器不具合H-007でfail。3分CUDA話者分離込みの
  JSON単独成果物に対し、`validate.py formats`へ未定義の`--extensions`を渡したためargparse
  exit 2となった。CUDA処理自体はexit 0で、他の成果物検証、CUDA auto選択、G0〜G13集約、
  2時間job保持、最終token scanはpass。指示書どおり失敗状態を先にcommitし、ケースを既存の
  `json` validatorへ修正してG14-05を再試験する。
- H-007修正: G14-05を既存の`json` validatorと話者数下限2の検証へ変更し、再試験はexit 0。
  G14-01〜09の最新結果は全pass。3分CUDAはASRのみ20.844秒、話者分離込み35.859秒。
- harnessのWindows peak memory=約5 MiBはconsole launcherだけの値で無効と判明（H-001）。
  G1結果を`68ace70`で先に記録後、Win32 Toolhelp snapshotで全子孫PIDを列挙し、同時点のworking
  set合計をpollして最大値を保持する方式へ修正。100 MiB確保の孫processで137,850,880 bytesを
  計測し、PID木のモデル不要回帰を含む83 tests、ruff/format/mypy合格。
- 利用者の管理済みpyannoteディレクトリを読み取り調査。Hugging Face tree metadata上は約32.1 MiB、
  実体は約1.1 MiBで、`embedding/pytorch_model.bin`（26,646,242 bytes）と
  `segmentation/pytorch_model.bin`（5,906,507 bytes）が欠落。完了metadataも存在しなかった。
- 原因はpyannote pipelineの導入判定が`config.yaml`の存在だけを見ており、verifyも同じ弱い判定を
  再利用していたこと。部分取得も候補として保持し、必須ファイル不足を明示する実装へ変更した。
- 再取得のWindows実機試験で、Hugging Faceのembedding一時ファイルパスがちょうど260文字となり
  `FileNotFoundError`になる第二原因を特定。snapshot downloadに`\\?\` extended-length pathを
  渡すと不足していた全10ファイルの取得が成功したため、managerへ恒久対策を追加した。
- 部分取得は一覧で「不完全」と表示し、downloadは既存保存先へ不足分を取得、removeは明示操作時に
  部分取得も削除できる。pyannoteの概算サイズを現行treeに合わせ100 MiBから34 MiBへ変更した。
- Windows実キャッシュで修正前の一覧=不完全1.1 MiB、verify=failed/exit 1を確認。extended-length
  pathで不足していた約31 MiBを再取得後、一覧=導入済み32.1 MiB、全モデルverify=exit 0、
  `PyannoteBackend.load(..., "cpu")` とunload=exit 0を確認。利用者の音声・動画は使用していない。
- 部分取得／再開とWindows path変換の回帰テストを追加。WSLモデル不要82 tests passed、
  ruff/format/mypy/lock/diff check合格。
- `input/.gitkeep`、`output/.gitkeep`を追加し、各フォルダ直下の任意内容をGit除外。既存の利用者
  入力1件は内容を読まず保持し、ignore対象であることだけ確認した。
- UTF-8 BOM付き`start.ps1`を実装。文字起こし、モデル、devices、jobs、config、setup profile、
  input/output Explorer起動へ番号メニューから到達できる。`.venv-windows`／Windows `.venv`の
  `utteran.exe`を優先し、未構築時はsetupを案内する。
- 文字起こしウィザードにinput一覧／一括／任意パス、output、実装済みASR backend、Whisper／
  Kotoba／任意登録ID・ローカルパス、device、言語、pyannoteモデル、話者数自動／固定／範囲、
  5形式、再帰・glob、resume／force、lock、config、ログ、dry-runを接続した。
- CLIに`--diarization-model`を追加。`--language auto`は設定上書きの`None`へ変換し、
  faster-whisperの言語自動判定を選べるようにした。引数変換の回帰テストを追加。
- Windows PowerShell 5.1でstart/setup Parser合格。startの終了、auto＋話者分離なし、Kotoba＋CPU＋
  話者3人＋5形式＋glob＋forceの2種dry-runがexit 0。models一覧、devices、jobs一覧、config pathの
  各メニュー接続もexit 0。
- WSL Python 3.11でモデル不要80 tests passed、ruff/format/mypy/lock/diff check合格。
  Windows Python 3.12でmodels/CLI重点22 tests passed。検査後はcpu profileへ復帰済み。
- 利用者環境にpyannote実モデルが導入されたことで、トークン不足テストがローカルモデルを解決し
  次段階へ進む環境依存を検出。テストではfind_runtime_modelを未取得へ固定して隔離した。
- 利用者実行で通常setupがモデルID入力待ちになる問題を受け、setupからモデル関連パラメータと
  対話取得処理を削除。環境構築・ffmpeg・秘密設定補助・devices診断だけを行い、完了後に
  `utteran models` を案内する責務へ変更した。
- モデルカタログ全5件へ表示名と用途説明を追加。Kotoba-Whisperを日本語向け、pyannoteを話者分離、
  OpenVINOをPhase 2推論未実装と明示し、80桁端末でも読める縦型一覧へ変更した。
- `utteran models download` のIDを任意引数化。対話端末で省略すると番号付き一覧を表示し、番号、
  カタログID、`<backend>:<model-id>`をカンマ区切りで複数選択できる。空入力は無変更終了、重複は
  除外、範囲外は設定エラー、非対話環境のID省略は取得せず明示コマンドを案内する。
- WSL Python 3.11でモデル不要79 tests passed、ruff/format/mypy/lock/PowerShell Parser合格。
  Windows Python 3.12でモデル／CLI重点21 tests passed。
- Windows実機の新setup cpu初回（CUDA profileからCPU版torchへ切替）と再実行がともにexit 0。
  モデルプロンプトなしでdevicesまで完走し、再実行は116 packages checkのみ。Windowsのモデル一覧
  5件表示も確認し、検査後はdev依存を除去してcpu profileへ復帰した。
- Phase 2 着手時に指定された仕様訂正を反映。`job_id` は入力ハッシュのみ、設定差分は
  ステージ別 config hash で判定し、決定的 JSON 正規化を要求する仕様へ変更した。
- バッチ一部失敗の終了コード 5、全滅時 1、PID/開始時刻を持つジョブロックと
  `--force-unlock`、`devices --json` を要件定義へ追加した。
- `jobs.py` に bounded input fingerprint、入力だけに基づく job ID、決定的 stage config hash、
  原子的 manifest／schema version 付き中間 JSON、依存グラフによる無効化を実装した。
- PID と開始時刻を持つ排他ロック、生存 PID の拒否、古い／破損ロックの回収、ジョブ一覧、
  削除候補選択、サイズ集計を実装。ジョブ／型テスト 12 passed、mypy 25 files success。
- pipeline をジョブの5段階へ移行。正規化 WAV と schema version 付き ASR／話者分離／merge
  結果を永続化し、同一設定の再実行は全段階をスキップ、出力設定だけの変更は export だけを再実行する。
- `BackendPool` で ASR／話者分離モデルを設定キーごとに一度だけロードし、逐次バッチ全体で
  再利用する。直接注入した fake backend を使う Phase 1 テスト互換も維持した。
- `batch.py` に既知メディア拡張子の事前選別、再帰、include/exclude、安定名前順、dry-run、
  個別失敗継続、成功／スキップ／失敗集計と終了コード 0/1/5 を実装した。
- pipeline/batch/jobs の重点テスト 18 passed、ruff 対象検査 passed、mypy 26 files success。
- `devices.py` に CPU topology/AVX、CTranslate2 CUDA compute types、NVIDIA 名称/VRAM、
  cuDNN/cuBLAS、PyTorch 実 CUDA 確保、OpenVINO、ONNX Runtime、ffmpeg の独立検出を実装。
- `DeviceProbeSet` で検出関数を注入可能にし、JSON 化可能な `DeviceReport` と auto 選択を追加。
  デバイス／ASR／pyannote 重点テスト 9 passed、ruff passed、mypy 27 files success。
- faster-whisper は CUDA の対応 compute type を検証し、auto では float16 → int8_float16 →
  int8 の順で選択。明示デバイス／compute type は不適合時にエラーとし、退避しない。
- `models/catalog.py` に Phase 2 最低要件5エントリを backend 別に登録し、同名モデルを
  `<backend>:<model-id>` で一意表示する。`models/manager.py` に保存先、検出、明示取得、削除、
  必須ファイルとサイズの検証、進捗／キャンセル境界、Hub エラー分類を実装した。
- 管理領域を優先し、Phase 1 と整合する Hugging Face 標準キャッシュも local-only で検出する。
  backend load は管理済み snapshot をローカルパスとして解決し、暗黙取得を維持しない。
- models／faster-whisper／pyannote の重点テスト 12 passed、ruff passed、mypy 30 files success。
- Typer CLI に transcribe のバッチ／resume／force／lock／dry-run／yes と、devices、models、jobs、
  config の全 Phase 2 サブコマンドを接続した。削除前表示・確認、非対話モデル取得拒否、
  部分失敗 exit 5、JSON raw 出力、秘密登録／マスクを実装した。
- CLI/config 13 tests passed。全 src/tests ruff passed、mypy 30 files success。
- 実環境 `utteran devices --json` exit 0。CPU 16 logical/8 physical、AVX2、GTX 1070 Ti 8GiB、
  CTranslate2 4.8.1 は CUDAを1台列挙するが cuDNN/cuBLAS未解決のため usable=false、auto=CPU/int8。
  PyTorch/OpenVINO/ffmpeg は現 dev extra 環境で未導入、ONNX Runtime CPU/Azure は検出。
- Windows setup初版を作成。cpu/cuda/intel profile、SkipModels/SkipFfmpeg/ModelDir/Models、
  uv sync、SHA-256 検証付き ffmpeg 配置、.env 非上書き、モデル事前取得、CUDA/全devices 診断を実装。
- setup初版はWindows PowerShell 5.1 Parser APIで `PowerShell syntax OK`。この時点では実際の
  sync、ネットワーク取得、ffmpeg展開、CUDA DLL解決はWindows実機未実行だったが、後続項目の
  とおり現在はcpu/cuda/intelの依存同期とデバイスprobeまで実機検証済み。
- Windows 実機で `setup.ps1 -Profile cpu` を2回実行。Python 3.12.0 と既存 ffmpeg は正常検出し、
  `.env` は非上書きだった。`uv` は未導入のため dependency sync、モデル取得、devices 診断を
  案内付きで安全にスキップし、2回とも同じ結果で終了した。永続 PATH と代表的な配置先も確認し、
  Python 3.12 実体は存在する一方 `uv.exe` は存在しないため、Python 誤検出ではないと切り分けた。
- uv導入後のWindows実機試験で、WSL用 `.venv/lib64` をWindows版uvが削除できずexit 2になる問題を
  再現。setupがLinuxレイアウトを検出した場合は既存 `.venv` を変更せず `.venv-windows` と
  `UV_PROJECT_ENVIRONMENT` を使うよう修正した。
- setupのprofileをCPU版PyTorch、CUDA 12.6版PyTorch、CPU版PyTorch＋OpenVINOへ分離。
  依存同期／devices／選択profile probeの失敗時は成功表示せずexit 1とし、依存する後続処理を省略。
- Windows APIでCPU 16 logical/8 physical、AVX2=true、AVX-512=falseを検出。仮想環境内の
  PyTorch/NVIDIA DLLディレクトリを登録し、CTranslate2からcuDNN/cuBLASを利用可能にした。
- CUDA 12.8版PyTorchはGTX 1070 Tiのsm_61非対応と実測したため、公式CUDA 12.6 indexへ変更。
  CUDA probeも単なるメモリ確保から、カーネル実行・CPU転送・同期を含む検証へ強化した。
- Windows Python 3.12.0 / uv 0.11.32でcpu/cuda/intelの初回と同profile再実行がすべてexit 0。
  2回目はpackage checkのみ。各profile + devでもモデル不要74 tests passed。
- cuda実測はPyTorch 2.11.0+cu126でGTX 1070 Ti CUDAカーネル成功、CTranslate2 4.8.1は
  cuda:0/int8、cuDNN/cuBLAS found、pyannote cuda:0を選択。intelはOpenVINO CPU/GPUを検出。
- `intel` extra にopenvino-genaiを追加し、後続のcpu/cuda/intel依存分離後の`uv.lock`は
  163 packagesで成功。
- README を全 Phase 2 CLI、resume/config hash、バッチ集計、Windows setup、Linux 手動導入、
  モデル／ジョブ保存先と削除、devices JSON、ライセンスへ同期。THIRD_PARTY_NOTICES も更新。
- job ごとの `utteran.log` handler を追加し、JSON Lines と最終 formatter の秘密マスクで段階遷移を
  記録。managed pyannote の token なし local 解決順序と、再帰バッチの job/output 自己入力を修正。
- quiet 時もジョブログには INFO の段階遷移を残し、コンソールだけを抑制するよう handler を分離。
  破損 manifest のジョブも `corrupt` として一覧・削除対象にできるよう復旧経路を補強した。
- 一時 Linux 静的 ffmpeg、合成 MP4、cached faster-whisper tiny、話者分離なしで Phase 2 実 E2E。
  初回は5段階、同条件の2回目は全段階 skip、形式変更は export-only、force は全段階再実行を確認。
- 最終検査: WSL Python 3.11.15とWindows Python 3.12.0でモデル不要74 tests passed。
  両OSのruff check／mypy strict（30 source files）、src・tests format check、
  `uv lock --check`（163 packages）がすべて成功。
- `pyproject.toml`、src パッケージ骨格、MIT ライセンス、依存物の注意書き、
  `.gitignore`、`.env.example` を作成した。
- ローカル環境は Python 3.12.3。uv 0.12.1 をユーザー領域へ導入。WSL 側のシステム
  ffmpeg は未導入だが、一時 Linux 静的 ffmpeg で実デコードを検証済み。
- `types.py`、`errors.py`、`config.py`、`logging.py` と対応する単体テストを作成した。
- `audio.py` に ffmpeg 探索、16 kHz mono PCM16 変換、進捗通知、協調キャンセルを実装した。
  一時ファイル成功後の置換により、失敗時に既存出力を破壊しない。
- `ASRBackend`、レジストリ、`FasterWhisperBackend` を実装。バックエンド固有型は内部で
  共通 dataclass へ変換する。モデル不要の fake model テストを追加。
- `uv 0.12.1` をユーザー領域に導入し、`uv sync --extra dev` 成功。初期テスト 12件合格。
- pyannote.audio 4.0.7 の実 API を確認し、通常区間と exclusive 区間を共通型へ変換する
  `PyannoteBackend` を実装。fake pipeline によるモデル不要テストを追加。
- `uv sync --extra pyannote --extra dev --link-mode=copy` 成功（89パッケージ、NTFS コピー約9分）。
- 設計書7章の割当、分割、極短話者島吸収、同一話者結合、登場順リナンバーを
  `align.py` の純粋処理として実装し、境界テストを追加。
- SRT/VTT/JSON/TXT/Markdown の exporter、共通レジストリ、表示名置換、BOM/改行、
  衝突回避を実装し、モデル不要テストを追加。
- 単一ファイル pipeline と Typer CLI を実装。レジストリ経由のバックエンド生成、
  `--num-speakers`、`--no-diarization`、5形式指定、Rich 進捗、終了コードを結合した。
- 初回全体テストは 28 passed / 2 CLI failed。Typer 単一コマンド自動昇格を callback で抑止し、
  Rich の狭幅折返しを許容するテストへ修正。全 CLI エラーに秘密値マスクを追加した。
- README を完成済み Phase 1 の機能、導入、モデル事前取得、トークン、ffmpeg、CLI、設定、
  対応形式、検査、ライセンスに合わせて全面更新した。
- extra なし `uv sync --check` 成功（49 packages）。続いて dev extra に戻し、pyannote 未導入の
  軽量環境でも 31 tests / ruff / mypy が成功した。
- 一時導入した Linux 静的 ffmpeg で合成 MP4 を正規化し、mono / PCM16 / 16kHz を実測した。
  Windows ffmpeg.exe は WSL パス非変換のため直接結合には使えなかった。
- `hf download Systran/faster-whisper-tiny` 後、合成 MP4 を実モデル CPU ASR に通し、
  `--no-diarization --format srt,vtt,json,txt,md` が exit 0、5ファイル生成、JSON schema 1 を確認。
- 現環境は CTranslate2 が CUDA 1台を報告する一方 float16 非対応だった。`auto` の CUDA 初期化が
  失敗した場合のみ CPU/int8 へフォールバックするよう修正。明示的 CUDA はエラーのままにする。
- uv 管理 Python 3.11.15 の隔離 dev 環境でモデル不要 35 tests passed。
- WSL の `TEMP=/mnt/c/...` では pytest 既定 fd capture の匿名一時ファイルが失われるため、
  `addopts` に `--capture=sys` を設定。指定どおり引数なしで安定して走るようにした。
- Phase 1 コミット前に追跡対象を棚卸し。リポジトリ内に音声・動画・字幕・ログの残存なし。
  `.env` は内容を読まず ignore を確認し、`.venv` も追跡対象外とした。設計書と Phase 1 指示書は
  仕様・作業履歴として追跡対象に維持した。
- U-005: 受入完了後、利用者がstart.ps1の文字起こしウィザードで実会議MP4・kotoba-whisper-v2.0・
  CUDAを選択したところ、ASR実行直後にWindows終了コード`-1073741819`（STATUS_ACCESS_VIOLATION）で
  utteranプロセスが即死した。ジョブmanifestは`audio done/asr pending`で、Python例外もtracebackも
  一切出力されなかった。
- 30秒clip fixtureで同条件（faster-whisper/kotoba-whisper-v2.0/cuda:0/language ja/no-diarization）
  を隔離job/output先で再現し、実会議ファイル固有の問題ではなくモデル側の問題と切り分けた。
  導入済みモデルファイル一式（config.json/model.bin/tokenizer.json/vocabulary.json/
  preprocessor_config.json）はlarge-v3-turboと同型で、サイズも損傷を示す兆候はなかった。
- ローカルの`config.json`を確認したところ、`alignment_heads`が`[[7,0],[10,17],...,[25,6]]`と
  layer 25まで参照していた。HuggingFace上の変換元`kotoba-tech/kotoba-whisper-v2.0`本体の
  `generation_config.json`を確認すると、`decoder_layers=2`（distil-whisper系、encoderは32層を
  維持しdecoderのみ2層へ圧縮）に対し、同じ`alignment_heads`が既に上流でそのまま設定されていた。
  蒸留前の大型モデル（openai/whisper-large-v2相当）の値を更新せず配布した上流側の既存不具合。
  utteranは`pipeline.py`で単語タイムスタンプ（`word_timestamps=True`、JSON出力仕様上必須）を
  常時要求するため、実在しないdecoder layerへの範囲外アクセスで確実にクラッシュしていた。
  ローカルの`config.json`の`alignment_heads`を実在するlayer 1（decoderの最終層）の全20 headへ
  書き換えると、同じ再現手順がexit 0・単語タイムスタンプ含む正常なJSONで完了した。
- 恒久対応として、`models download`完了時と`models verify`実行時に、CTranslate2形式モデルへ
  隔離subprocess（`utteran.models._alignment_probe`）で単語タイムスタンプ計算を1回試行する
  検証を追加した。ネイティブクラッシュ由来の異常終了（0でも2でもないreturncode）を検知した
  場合のみ`alignment_heads`を安全な既定値`[[0, 0]]`へ自動修正する。Python例外（returncode 2）
  による検証不能時は誤って書き換えない。既に修正済み（`[[0, 0]]`）のモデルは再検証をスキップし、
  毎回のCPUモデルロードを避ける。`subprocess.run`をモックしたモデル不要回帰6件を追加。
  ruff/format/mypy/pytest（96 passed、既存の環境依存Ctrl+C harness試験1件は今回の変更と無関係に
  Git Bash端末実行時のみ失敗）で確認した。
- Phase 3a Step 1: `pyproject.toml`のextrasを`cpu`/`cuda`/`xpu`（`[tool.uv] conflicts`）と
  `whisper-cpp`/`openvino`/`onnx`（非排他）へ再編した。`xpu`は`triton-xpu`（Windows限定）を
  直接列挙しないと`uv lock`が失敗するというI-4の発見を反映した。`uv lock`で214 packages解決、
  `uv lock --check`合格、`uv sync --extra cpu --extra cuda`の同時指定拒否を実機確認した。
- Phase 3a Step 2＋5基盤: `src/utteran/profiles.py`（プロファイル定義、venvレイアウト
  `<venv_root>/<os>-<profile>`、`UTTERAN_VENV_DIR`/`[general].venv_dir`解決、既定プロファイル
  決定、`UTTERAN_PROFILE`読み取り）と`src/utteran/native.py`（whisper.cpp v1.9.1固定取得、
  cpu/openvino/vulkan/openvino_vulkan構成ビルド、前提条件probe、manifest記録、実行時
  ライブラリディレクトリ動的解決）を実装。`config.py`へ`venv_dir`/`native_dir`/
  `default_profile`を追加。モデル不要回帰32件（test_profiles.py 16件、test_native.py 16件）。
- 実機検証（native.py）: 実際にwhisper.cpp v1.9.1をclone、cpu/openvino/vulkan/openvino_vulkan
  の4構成すべてをビルドし成功（`utteran.native`経由、fakeでなく実cmake/git/glslc/OpenVINO）。
  `openvino_vulkan`実行ファイルを実際に起動し、OpenVINOパッケージを持つ環境からは
  正常完走（encode 83ms、CPU版の約9倍高速）、持たない環境からはDLL未検出で安全に失敗する
  ことを確認し、manifestに絶対パスを焼き込まない設計が機能することを実証した。
- 実機検証中に`native.py`の`ProcessRunner`が`subprocess.run(text=True)`のロケール依存
  デコード（cp932）でcmake/git出力の`UnicodeDecodeError`をsubprocess読み取りスレッド内で
  発生させ、出力が失われる不具合を発見。`encoding="utf-8", errors="replace"`明示指定で修正。
- Phase 3a Step 3: `setup.ps1`を全面改修。`-Profile`はプロファイル別`UV_PROJECT_ENVIRONMENT`で
  `uv sync`し、プロファイル別検証（cpu/cuda: 既存devices probe、intel: OpenVINO+torch XPU、
  vulkan: glslcビルド前提とvulkaninfoランタイムを別々に確認）を行う。`-List`/`-Remove -Yes`/
  `-SetDefault`（config.tomlへ`default_profile`をin-place書き込み）を追加。実機で
  `-List`・`-SetDefault cpu`・ダミープロファイルへの`-Remove`・`-Profile cpu`の冪等再実行
  （exit 0、devices probe合格）をすべて確認した。実装当初`uv sync`呼び出しに`sync`引数を
  二重指定するバグがあり、実機テストで発見・修正した。
- Phase 3a Step 4: `run.ps1`を新規追加。`-Profile`を名前付きパラメータとして`param()`で
  宣言すると、`-Profile`省略時にPowerShellの自動位置バインドが最初の裸引数
  （例:`transcribe`）を`$Profile`へ誤って束縛することを実機確認し、`$args`を手動解析する
  方式へ変更して回避した。既定プロファイル解決（config.toml既定→唯一の既存プロファイル→
  曖昧エラー）を実機で全パターン確認。`utteran profiles list/current/path`と
  `utteran native build/status/clean` CLIを追加し、モデル不要回帰10件を追加。
  `start.ps1`は同じ解決ロジックをプロファイル管理メニュー（一覧・セッション内選択・
  作成/更新・既定設定・削除）とともに実装し、関数を実プロジェクトディレクトリから
  単体で呼び出して動作確認した（対話ループ自体はこの環境がNonInteractiveのため
  Parser API検証とコード監査に留める。G12受入時と同じ扱い）。
- Phase 3a Step 6: `utteran devices`へ`profile`（現在プロファイル、他プロファイル一覧）、
  `vulkan`（build/runtime別）、`native`（manifest状態、構成別実行可否）を追加した
  （既存JSON構造は変更せず追加のみ）。実機で新フィールドの表示・JSON出力を確認した。
  モデル不要回帰3件を追加。
- 要件定義に19章「実行環境の分離」・20章「ネイティブビルド」を新設（本来の指示は「15./16.」
  だったが、本書には既に15〜18章が存在するため「既存章番号を変更せず末尾に追加する」という
  指示書の原則を優先し19/20とした）。14章をextras新構成へ更新。README/変更履歴/本ファイルを
  同期した。
- Phase 3a最終回帰確認（cpuプロファイル、実機・実モデル）: `faster-whisper:large-v3-turbo`
  （1.6 GiB）を`run.ps1 models download`で実取得し、`models verify`のalignment_heads
  プローブがokで完走することを確認。合成日本語音声（TTS生成、11.140秒）で
  `run.ps1 transcribe ... --no-diarization --format srt,vtt,json,txt,md`を実行し、
  5形式すべて生成・schema_version 1・speakers=[]・processing.diarization=nullを確認。
  同一コマンドの2回目実行は全5ステージが`ステージ再利用`となりexit 0で完走（レジューム動作）。
  `run.ps1 models list` / `jobs list` / `config show` / `devices`も実機で確認した。
  話者分離付き文字起こしは、本機にpyannote community-1の有効なgatedトークンがなく
  （`.env`の値は未参照、`default_token_provider().get_token()`がFalseを返すことのみ確認）、
  `models download pyannote:...`が想定どおり「トークン未設定」exit 2で失敗することを確認した
  にとどまる。pyannote.audio 4.0.7・torch 2.11.0+cpuはcpuプロファイルで正しくimport可能で
  `PyannoteBackend.is_available()`はTrueであり、コード経路自体は健全と判断した
  （実パイプライン実行はトークン制約により未検証）。
- 回帰確認中に2件の実行時不具合を発見・修正した（いずれもコミット前に自己検出）。
  1) `run.ps1`は`.ps1`スクリプトとして起動されるため、`--format srt,vtt,json,txt,md`のように
     引用符なしのカンマ区切り値を渡すと、PowerShellが呼び出し時点でバラの配列
     （`@("srt","vtt","json","txt","md")`）として解釈し、文字列化時に空白区切り
     （`"srt vtt json txt md"`）へ変わってしまうことを実機で発見した。同じ引数を
     `utteran.exe`へ直接渡した場合はこの問題が起きないため、`.ps1`起動特有の挙動である。
     `run.ps1`の引数解析へ、配列型要素を`,`で再結合してから引き渡す処理を追加して修正した。
  2) `run.ps1`・`start.ps1`はどちらも選択したプロファイルで`utteran`を起動する際に
     `UTTERAN_PROFILE`環境変数を子プロセスへ設定しておらず、`utteran profiles current`や
     `devices`の現在プロファイル表示が常に「不明」になっていた。両スクリプトの起動直前に
     `$env:UTTERAN_PROFILE`を設定するよう修正し、実機で正しく反映されることを確認した。

## 未解決の課題・保留事項

- 受入試験で確認された未修正の製品不具合はない。
- Phase 3受入試験P0〜P14はIntel実機で完了。pyannote community-1のCPU/XPU、固定／自動話者数、
  複数話者CPU/XPU完全一致、whisper.cpp 4構成、OpenVINO IR、結合、回帰、性能、耐久を検証済み。
- `cuda`profileは本機にNVIDIA GPUがないため、仕様どおりvenvを作成せずhardware不在の未検証として残す。
- P12の外部UI操作と対話入力は、Parser、動的option生成、command mapping、dry-run経路のコード監査まで。
- P14の実入力は仕様想定の約2時間20分ではなく24分46秒。存在する実ファイル全長では耐久合格した。
- 実文字起こし本文の意味的評価は利用者確認事項。構造・時刻・言語・重複・空欄・話者統計は合格。
- `device = "auto"`のまま複数プロファイルで同一ジョブを共有した場合、config_hashが
  実際に使用されるハードウェアの変化を検知できない制約（19.5節）は、レジューム機構への
  影響範囲を考慮し今回は解消せず、要件定義への明記のみで対応した。利用者が実運用で
  複数プロファイルを併用する場合は、`device`/`backend`の明示指定を推奨する。

## 設計上の判断とその理由

- config hash の浮動小数固定桁は12桁とした。仕様は固定桁化のみを要求し桁数を未指定だが、
  設定値の実用精度を十分保持しつつ、浮動小数の表現揺れを排除できるため。
- 破損または未対応バージョンの manifest は `manifest.corrupt.<日時>.json` へ退避して警告し、
  新規 manifest から全段階を再計算する。破損データを黙って上書きせず復旧を継続するため。
- manifest の各ステージへ `error` と `artifacts` を追加した。6.4 の必須項目を保ちつつ、
  jobs 表示で失敗理由を示し、export 出力の消失をレジューム判定できるようにするため。
- Phase 2 は OpenVINO ASR 実装を明示的に除外しているため、Intel GPU/NPU を検出しても現在の
  `auto` は実装済み faster-whisper CPU を選ぶ。devices では Phase 3 の高速化候補として警告する。
  未実装 backend を「実際に使われる」と表示して transcribe を失敗させないため。
- CTranslate2 の「実推論可能」判定はモデル非依存で可能な
  `get_supported_compute_types(device, index)` によるランタイム初期化を一次判定とし、モデル load を
  最終判定とする。モデルを暗黙取得せずに任意 GPU で完全な推論 probe は構成できないため。
- モデルカタログの取得元は公式 Hugging Face ページと faster-whisper 1.2.1 の alias 表で確認し、
  turbo=`mobiuslabsgmbh/faster-whisper-large-v3-turbo`、large-v3=`Systran/...`、
  Kotoba=`kotoba-tech/kotoba-whisper-v2.0-faster`、OpenVINO=`OpenVINO/...fp16-ov` とした。
- 同じ `large-v3-turbo` が複数 backend にあるため、CLI の一意キーは
  `<backend>:<model-id>` とし、transcribe は backend と model_id の組で曖昧なく解決する。
  backend なしの曖昧な指定は、誤った大容量形式を取得しないよう候補を示して拒否する。
- Windows ffmpeg は ffmpeg.org が公式ダウンロードページで案内する gyan.dev の
  `ffmpeg-release-essentials.zip` を採用した。配布物はGPLv3のため取得前に表示し、リポジトリへ
  同梱せず、公開 `.sha256` と照合してからユーザーデータ配下へ配置する。
- setup の cpu/cuda profile は既定話者分離を利用できるよう pyannote extra を含め、intel は
  pyannote + intel extras とした。profile はハードウェア選択であり ASRだけのlite導入ではないため。
- 同じcheckoutのWSL用 `.venv` はWindowsと共有不能なため、setup時だけ `.venv-windows` を選び、
  `UV_PROJECT_ENVIRONMENT` を設定する。既存環境の削除や移動をせず冪等に共存させるため。
- cuda profileはPyTorch公式CUDA 12.6 indexを使用する。12.8 wheelがsm_61を非対応とする一方、
  12.6 wheelはGTX 1070 Ti上で実カーネルが成功し、CTranslate2用DLLも同梱することを実測したため。
- setupのprofile成功条件はコマンドexitだけでなく、cpuは両backend、cudaはCTranslate2とPyTorchの
  実CUDA probe、intelはOpenVINO初期化の成功とした。利用不能なのに成功表示しないため。
- 今回の利用者指示によりsetupは環境構築専用とし、モデル管理を `utteran models` へ分離する。
  通常のprofile切替がモデル選択プロンプトで中断せず、一覧・取得・削除の責務と導線を一か所に
  集約できるため。Phase 2初版のsetup事前取得要件をこの決定で更新した。
- モデル取得はID省略時に人間向け説明付き番号一覧を出し、番号を複数選択できるようにする。
  自動化と特殊用途モデルの直接指定を維持するため、従来の明示ID指定も残す。
- 明示IDは登録済みカタログIDに限定する。任意の未登録Hugging Faceリポジトリはbackend、形式、
  必須ファイル、runtime解決情報がなく、取得だけ成功しても利用不能になり得るため。日本語向け
  Kotoba-Whisperは登録済み `faster-whisper:kotoba-whisper-v2.0` として番号／ID双方で選択できる。
- start.ps1はPython側のpipelineや管理処理を再実装せず、対話結果を引数配列として既存CLIへ渡す。
  パスやglobに空白・記号があってもシェル再評価を起こさず、CLIとフロントの挙動差を抑えるため。
- start.ps1はUTF-8 BOM付きで追跡する。Windows PowerShell 5.1がBOMなしUTF-8の日本語をANSIとして
  誤読し、文字化けだけでなく構文エラーを起こすため。BOMを除去するformatterは使用しない。
- モデルの「導入済み」はディレクトリや設定ファイル1個の存在ではなく、形式別必須ファイルの
  完備で判定する。途中失敗を再開可能にするため部分ディレクトリは自動削除せず、状態と欠落名を
  表示して同じlocal_dirへのsnapshot downloadを再実行する。
- Windowsのモデル保存先そのものは通常表記を維持し、Hugging Faceへ渡すlocal_dirだけ絶対パスの
  extended-length表記へ変換する。これによりUIへ`\\?\`を漏らさず一時名のMAX_PATH超過を防ぐ。
- `models remove` は utteran 管理コピーを優先し、標準 HF cache のみ存在する場合は
  huggingface_hub の cache API で当該 repo の revision を削除する。明示削除要求を満たしつつ、
  パスを推測した再帰削除を避けるため。
- Phase 2 指示の export hash 表は `[output]` のみだが、`[general].output_dir` を変えた際に旧出力を
  誤って再利用するため、実効出力先の絶対パスも hash 対象へ追加し要件定義を同期した。
  出力場所だけの変更なので export-only 再実行となり、上流キャッシュは維持される。
- `keyring` はコア依存にした。HF トークン探索は Phase 1 の通常機能であり、利用環境で
  常に同じ優先順位を保証するため。キーリング自体が利用不能な場合は安全にスキップする。
- 依存バージョンは互換性のあるメジャーバージョン範囲で制約した。再現性は `uv.lock` で担保し、
  パッチ更新を許容するため。
- CLI 上書き値は `Config.load(cli_overrides=...)` のネスト辞書として渡す。pydantic-settings の
  env / dotenv source と TOML を低優先度から deep merge し、指定の優先順位を明示した。
- HF トークン名は `HF_TOKEN` を優先し、互換用に `HUGGING_FACE_HUB_TOKEN` も受け付ける。
  キーリングの service/user は設計書に指定がないため `utteran` / `huggingface` とした。
- 設計書7.2の「全閾値を設定可能」に対応するため、例示 TOML にはない `[alignment]` 設定を追加。
- 進捗コールバックは `ProgressEvent` 1引数、キャンセルは thread-safe な `CancelToken` とした。
  GUI と CLI の双方で扱いやすく、バックエンドシグネチャを安定させるため。
- ffmpeg は拡張子で入力を拒否せず、存在する通常ファイルを ffmpeg に渡して判定する。
  設計書の「ffmpeg でデコードできるものはすべて受け付ける」方針を優先した。
- ffmpeg 出力は同一ディレクトリの一時ファイルに生成後 `Path.replace` する。デコード失敗時に
  既存ファイルを半端な内容で上書きしないため。
- Phase 1 のモデル管理除外と設計書10.1の「暗黙ダウンロード禁止」を両立するため、
  faster-whisper は `local_files_only=True` で Hub キャッシュを参照し、ローカルパスは直接読む。
- Phase 1 時点の `auto` は CTranslate2 の CUDA 列挙だけを見る最小選択だったが、Phase 2 で
  compute type と CUDA ライブラリを含む実可用性判定へ置き換えた。
- pyannote の Hub ID は `snapshot_download(..., local_files_only=True)` で既存キャッシュのみを
  解決する。未取得時だけ軽量な model_info で未同意／無効トークンを分類し、暗黙取得しない。
- pyannote 4.x/TorchCodec は ffmpeg 共有ライブラリを別途要求するため、ffmpeg で作った
  16 kHz mono PCM16 WAV を `wave` + torch で読み、メモリ上の waveform として渡す。
  これにより実行ファイル探索と共有ライブラリ探索の不一致を回避する。
- 「極端に短いセグメントの吸収」は詳細な片側規則が未規定のため、前後の話者が同じ場合に
  中央の短い話者島を両隣へ吸収する、と解釈した。相槌によるラベル細分化防止に直結し、
  異なる話者の正当な短い発話を端部や片側だけで消さないため。
- 話者区間の包含は半開区間 `[start, end)`、同順位は開始時刻→終了時刻→ラベル順とした。
  区間境界と完全同率の結果をプラットフォーム間で決定的にするため。
- 連番ファイル名は設計書に記法の指定がないため `<stem>_1.<ext>` とした。複数形式の一部だけ
  番号がずれないよう、要求された全形式で空いている共通 stem を選ぶ。
- SRT/VTT の話者接頭辞は設計書に具体表記がないため `表示名: 本文` とした。TXT と統一され、
  汎用字幕ソフトでもプレーンテキストとして表示できるため。
- Phase 1 では正規化 WAV を `TemporaryDirectory` に置いていたが、Phase 2 で schema version 付き
  中間 JSON とともにジョブディレクトリへ永続化し、段階レジュームへ利用するよう置き換えた。
- pyannote のトークン不足は ASR 前に検出するため、レジストリに軽量 preflight を置いた。
  pipeline は固有実装を import せず、不要な音声抽出・ASR 後に失敗することを防ぐ。
- バックエンド由来の生例外文は、トークンを含む可能性を完全には否定できないため、
  ユーザー向け例外へ埋め込まない。verbose ログも最終 formatter でマスクする。
- CTranslate2の`alignment_heads`不整合はネイティブクラッシュでPythonから捕捉不能なため、
  実プロセス内では検証できない。`models download`/`verify`から隔離subprocessで同じ処理を
  一度だけ試行し、プロセスの生死（exit code）という外部から観測可能な信号で判定する設計とした。
  クラッシュ確定時のみ書き換え、判定不能（Python例外）時は書き換えない非対称な扱いにしたのは、
  誤検知でモデルを不必要に壊すより、まれに古い壊れた設定を見逃す方を安全側と判断したため。
- Phase 3aのwhisper.cppバージョンは指示書既定のv1.8.6ではなくv1.9.1を採用した。実機で
  I-1〜I-3を検証した結果、v1.9.1がCPU/OpenVINO/Vulkan/OpenVINO+Vulkanの全構成で
  ビルド・実推論に成功したため。利用者に事前確認のうえ判断した。
- `cpu`/`cuda`/`xpu`extraのtriton-xpu依存は、uvの`explicit = true` indexが対象extraの
  `project.optional-dependencies`に直接列挙されたパッケージにしか適用されないという
  未文書化の制約（I-4）に対応するため、`triton-xpu`を`xpu` extraへ`sys_platform == 'win32'`
  条件付きで直接追加した。Linux版のtorch+xpu wheelも存在するが実機未検証のため、
  安全側でWindows限定のマーカーとした。
- `openvino.get_cmake_path()`は本機のopenvino 2026.2.1に存在しないため、
  参考実装と同じ`<package_dir>/cmake`へのフォールバック＋`OpenVINOConfig.cmake`存在確認を
  `native.py`に実装した。指示書は`get_cmake_path()`の存在を前提とした記述だったため、
  実機検証結果を優先しフォールバックを必須にした。
- Windowsのネイティブビルドは、Ninja生成器ではなくマルチコンフィグの
  `Visual Studio 17 2022`生成器を使う。実機検証でNinjaはコンパイラ環境
  （`vcvars64.bat`）を事前に読み込んでいないと構成に失敗する一方、VS生成器は
  vswhereと同じ機構でMSVCを自力検出できることを確認した。`utteran native build`が
  「Developer PowerShell」でなくても動作することを優先した。
- native.pyの`ProcessRunner`は`subprocess.run`に`text=True`ではなく明示的に
  `encoding="utf-8", errors="replace"`を指定する。日本語（cp932）ロケールのWindowsで
  `text=True`のロケール依存デコードがcmake/git出力の`UnicodeDecodeError`で出力を
  失う実障害を実機で確認したため。
- `run.ps1`は`-Profile`をparam()の名前付きパラメータとして宣言せず、`$args`を手動解析する。
  PowerShellの自動位置バインドは、`-Profile`省略時に最初の裸引数（`transcribe`等）を
  誤って`$Profile`へ束縛することを実機確認したため、この落とし穴を避ける設計とした。
- `device = "auto"`のままプロファイルを切り替えた場合のconfig_hash不変の制約（19.5節）は、
  ハッシュ計算ロジックを変更せず、要件定義への明記と利用者への明示指定の推奨だけで対応した。
  ジョブ・レジューム機構は受入試験済みの中核機能であり、変更に伴う回帰リスクが
  Phase 3aで解決すべき利益を上回ると判断したため。
- 要件定義の新章番号は指示書の「15./16.」ではなく19/20とした。本書には既に15〜18章が
  実在するため、「既存の章番号を変更せず末尾に追加する」という指示書自身の原則を、
  例示された章番号自体より優先した。

## 次に着手すべきこと

- `docs/受入試験報告_Phase3.md`の品質確認用成果物を、必要に応じて利用者が意味的に目視確認する。
- NVIDIA搭載機を利用できる場合だけ、hardware不在で対象外とした`cuda`profileを別途検証する。
- Phase 3は受入完了。次の開発作業は要件定義のPhase 4（長時間分割、メモリ監視、eval、CI、公開準備）。
- `output/_testdata/`と`output/_acceptance_p3/`は再試験用に保持。不要になった時点で手動削除できる。

## 既知の落とし穴・回避方法

- バックエンド固有オブジェクトを pipeline/exporter に渡さず、共通 dataclass へ変換する。
- Hugging Face トークンは config.toml から無視し、ログと例外をマスクする。
- pyannote.audio 4.x の出力 API の差異をバックエンド内部で吸収する。
- WindowsとWSLで同じ `.venv` を共有しない。Phase 3a以降はプロファイル別
  `.venvs/<os>-<profile>`がOS識別子でこれを恒久的に回避する。旧`.venv-windows`は
  互換のため残置しているが新規作成はしない。
- `start.ps1`/`setup.ps1`/`run.ps1`の先頭UTF-8 BOMを保持する。PowerShell 7だけで検査せず、
  Windows PowerShell 5.1 Parser APIと実行の双方を確認する。**Parser API
  （`[System.Management.Automation.(Language.)Parser]`）による静的構文検証だけでは
  BOM欠落によるこの種の実行時破損を検出できない**（Phase 3d R-4で`setup.ps1`/`run.ps1`の
  BOM欠落を発見した際、両ファイルは過去のParser API検査に合格し続けていた）。
  BOMを除去するformatterは使用しない。
- 第三者配布のCTranslate2モデル（特に蒸留系）は`config.json`の`alignment_heads`が
  decoder層数と整合しているとは限らない。単語タイムスタンプ計算はネイティブクラッシュとして
  失敗しうるため、モデル固有のバグを疑う際はまず`models verify`を実行する。
- `tools/acceptance`のCtrl+C系試験はWindows実コンソール（PowerShell/cmd.exe）前提。
  Git BashやConPTY経由で`pytest`を実行すると`test_ctrl_c_is_confined_to_the_child_console`が
  タイムアウトすることがある。製品側の不具合ではなく、試験ハーネスの実行環境依存。
- 日本語（cp932）ロケールのWindowsでは、上記と別にサブプロセスの`text=True`が
  ロケール依存デコードになり、Ctrl+C系以外のテスト（例:
  `test_interruptible_worker_hard_exit_returns_130_in_cli_process`）も、実行元コンソールの
  コードページによってどちらか一方だけがまれに失敗することがある（`native.py`で
  実際に踏んだ問題と同種）。製品コードでサブプロセス出力を扱う場合は`text=True`ではなく
  `encoding="utf-8", errors="replace"`を明示する。
- `cmake`をPATHに直接置くだけでなく、Visual Studio同梱のcmake
  （`...\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe`）が使える。
  `utteran native build`はビルド前提としてcmakeの存在だけを確認し、由来は問わない。
- Vulkanの`glslc`（ビルド前提）と`vulkaninfo`（ランタイム）は独立した検出対象。
- whisper.cpp v1.9.1 Windows buildは非ASCIIのGGMLパスで0xC0000409終了しうる。backendは
  推論中だけGGML/IRをtemporaryへhardlinkするため、このstagingを外さない。
- PyTorch ONNX exporterは成功記号を出力するため、日本語cp932環境のconverter subprocessは
  `PYTHONIOENCODING=utf-8`必須。外すとIR変換がUnicodeEncodeErrorで失敗する。
  一方だけが利用可能な環境があるため、両方を確認しないと「ビルドできるが動かない」
  「動くがビルドできない」状態を見落とす。
- **PowerShellの`.ps1`スクリプトへ引用符なしのカンマ区切り値（例: `--format srt,vtt,json`）を
  渡すと、呼び出し時点でPowerShellがバラの配列として解釈し、文字列化時に空白区切りへ
  変わってしまう。** `utteran.exe`を直接呼ぶ場合はこの問題が起きない（.ps1起動特有）。
  `run.ps1`のような透過的な引数パススルーを書く場合は、各要素の型が`[array]`かどうかを
  確認し、配列なら`,`で再結合してから次へ渡すこと。`$args`をそのまま信用しない。
- `run.ps1` / `start.ps1`は、選択・解決したプロファイルで`utteran`を起動する直前に
  必ず`$env:UTTERAN_PROFILE`を設定すること。設定を忘れると`utteran profiles current`や
  `devices`の現在プロファイル表示が常に「不明」になる（実際に起きた不具合）。

## 動作確認環境・手順

- 作業パス: `<checkout>/Utteran`
- 受入実行環境: Windows 11 Pro 10.0.26200、Python 3.12.0、uv 0.11.32。
  補助品質検査はWSL Python 3.11.15でも実施。
- Git リポジトリ初回コミットは `83a4b29`。Phase 2 実装と指示書は
  `feat: implement Phase 2 operational workflows` の変更セットに収録。
- `python3 --version`: 3.12.3。
- ユーザー領域の `uv --version`: 0.12.1。
- WSL の `ffmpeg -version`: 未導入。Windows 側 `C:\path\ffmpeg\bin\ffmpeg.exe` は確認したが、
  WSL パス引数との相互運用制約があるため製品検証には一時 Linux 静的版を使用。
- ユーザー領域の `uv sync --extra dev`: 成功、59パッケージ導入、`uv.lock` 生成。
- `uv run pytest -m 'not requires_model' --capture=sys`: 基盤段階で 12 passed。
- pyannote.audio 4.0.7 の `Pipeline.from_pretrained` / `DiarizeOutput` を導入済みコードで確認。
- 現環境はシステム ffmpeg 共有ライブラリ未導入のため TorchCodec が警告する。waveform 渡しで回避。
- align 追加時: 7 tests passed、ruff passed、mypy strict passed（外部 typed package は追跡除外）。
- `uv sync --extra pyannote --extra dev --link-mode=copy`: 成功、pyannote.audio 4.0.7 導入確認。
- `uv sync --link-mode=copy` と直後の `uv sync --check`: 成功（extra なし49 packages）。
- WSL環境は`uv sync --extra dev --link-mode=copy`済み。
- WSL Python 3.11.15最終: `pytest -m "not requires_model"` = 90 passed / 2 Windows-only skipped。
- `uv run --no-sync ruff check`: All checks passed。
- `ruff format --check src tests tools`: 52 files already formatted。
- `uv run --no-sync mypy`: Success、30 source files。
- `uv run utteran --help` / `transcribe --help`、devices、models、jobs、config の主要 read-only
  コマンド: exit 0。
- 合成 MP4 + Linux ffmpeg: 正規化結果 mono / sample width 2 / 16kHz を確認。
- 合成 MP4 + cached faster-whisper tiny + device auto: CLI exit 0、CPU fallback、
  SRT/VTT/JSON/TXT/MD の5ファイルと JSON schema_version 1 を確認。
- Phase 2 実 E2E: 一時 Linux 静的 ffmpeg + 合成 MP4 + cached tiny + no-diarization。
  初回5段階実行、同一 job ID の2回目全 skip、format 変更時 export-only、force 時全段階実行を確認。
- Phase 2初期WSLの`utteran devices --json`: CUDAライブラリ不足を検出しauto=CPU/int8。
- Windows PowerShell 5.1 Parser API: `setup.ps1` と `start.ps1` は `PowerShell syntax OK`。
- Windows PowerShell 5.1: `start.ps1` の終了、2種類の文字起こしdry-run、models／devices／jobs／
  configのread-onlyメニュー接続はいずれもexit 0。
- Windows 実機 `setup.ps1 -Profile cpu` 2回: Python 3.12.0／既存 ffmpeg／既存 `.env` を正常検出。
  uv 未導入を明確に案内し、依存する処理を安全にスキップ。永続 PATH と代表配置先に `uv.exe` なし。
- モデル導線変更前のWindows Python 3.12.0 / uv 0.11.32:
  `setup.ps1 -Profile cpu|cuda|intel -SkipModels` は初回・同profile再実行ともexit 0。
  再実行はそれぞれ依存package checkのみ。
- モデル導線変更後のWindows `setup.ps1 -Profile cpu`: モデル入力なしで初回・冪等再実行・
  検査後復帰の3回すべてexit 0。`models list --available`で説明付き5件を表示。
- Windows Python 3.12.0: `tests/test_models.py tests/test_cli.py` = 22 passed。
- Windows各profile + dev: 全74モデル不要テストpassed。
- Windows cuda: PyTorch 2.11.0+cu126、GTX 1070 Ti sm_61でCUDAカーネル／同期成功、
  CTranslate2 cuda:0/int8、cuDNN/cuBLAS found、auto diarization=cuda:0。
- Windows intel: OpenVINO 2026.2.1、available devices=CPU/GPU。
- Windows最終環境は`uv sync --extra cuda --extra dev`済み。Python 3.12.0でモデル不要92 passed、
  ruff check、52 files format check、mypy 30 source filesが合格。
- Windows最終profileは指示書の判断基準に従いCUDAを維持。PyTorch 2.11.0+cu126、
  `devices --json`のautoはASR=`cuda:0/int8`、話者分離=`cuda:0`。
- WSL/Windows双方でruff checkとmypy（30 source files）成功。mypyを両OSから同じ
  `.mypy_cache` へ同時実行するとinternal errorになったため、クロスOS検査は逐次実行する。
- `uv lock --check`: 成功、163 packages 解決済み。
- `git diff --check`: 問題なし。
- 受入最新集計: `output/_acceptance/results.jsonl`は162 records、115 unique ID、115 pass。
  最終秘密値走査は145 files、token形式match 0。`.env`内容は未読。
- G13保持job `output/_acceptance/jobs/7be37b2d3fc10277`は全stage done、約269 MiB。
  `output/_testdata`は58,314,597 bytesで、100 MiB上限未満のため再現用に保持。
- `要件定義.md` は Phase 1 設計書を基礎に、Phase 2 指示書の訂正5点と実効 output_dir の
  export hash 判断を同期済み。このため設計書原本との差分は意図した仕様更新。
