# D1-B 話者分離stage: 子側factoryと統合メモ（夜間タスクB、#99/#112）

> 2026-12-18、基点 `codex/d1b-nightly-base-20261218`（指示書コミット `e78ed7e`、seed `91ed6a3`）。版は0.1.81据置。
> 限定先行実装。既定CLI/GUI/B3の経路、`StageRequest`（stage_revision=1）、runner/contract/backends/launcher/
> worker_runtime/worker_client/pipelineは不変。D1-B全体・実モデル品質・実GPUはPASSではない（下記NOT_RUN）。

## 追加したもの

- `src/utteran/stages/real_diarization.py`: 子側だけで呼ぶfactory、要求照合、結果照合、no-token境界、依存列挙。
- `tests/test_stage_real_diarization.py`: モデル・GPU・資格情報なしの回帰試験と、1 request/1 child の縦試験。
- `diarization/{pyannote,community}.py` は変更していない（既存のoffline load・資産照合・GPU照合をそのまま使う）。

## factoryの正確なsignature

```python
@contextmanager
def prepare_diarization_stage(
    request: StageRequest,
    *,
    config: Config,
    model_id: str,
    cuda_identity: tuple[str, str] | None = None,
) -> Iterator[DiarizationBackend]: ...
```

- `config` は既存B3の事前検証（`worker_runtime.explicit_config`/`offline_preflight` 相当）を経た子側のtyped設定。
  wireにraw Configは載せない。`model_id` はcanonical ID（`community.MODEL`）で、ロード先ではない。
- 呼出し側（将来の `runner.resolve_backend` 置換点）は `with` の中で既存 `runner._run` と同じ
  load → diarize → unload を行う。factory自体はロードしない。`with` を抜けるときにloadedのままなら先にunloadし、
  それからGPU bindingを外す。返したbackendは `with` 終了後にloadできない（`invalid_context`）。
- loadは1回だけ。load失敗・取消・load前拒否のときはwrapperが1回だけ後始末し（後始末の例外は握り、元の失敗を返す）、
  `runner._run` の `finally` のunloadはそれ以上adapterを呼ばない。成功後のunloadも1回だけ。
- 例外は既存の分類のまま: 照合違反は `ProtocolError`（下表）、資産欠損/不一致は `ModelNotFoundError`
  （→`model_missing`）、SDK版・GPU照合・明示device不可は `BackendUnavailableError`（既存の分類どおり→`dependency_missing`）、推論OOMは
  `VramExhaustedError`（→`out_of_memory`）、取消は `CancelledError`（→`cancelled`）。

## 照合（load前、ファイル読取りはmodel dirのstatのみ）

| 対象 | 条件 | 違反時 |
|---|---|---|
| stage/backend | `diarization` / `pyannote`、設定のenabledかつbackend=pyannote | `unsupported_setting` |
| canonical ID | `model_id == community.MODEL`（完全一致、str型） | `unsupported_setting` |
| device | `cpu`・`cuda:N`・`xpu:N` のみ（`auto`は契約側で拒否、裸の`cuda`/`xpu`も拒否）、設定の凍結値と一致 | `invalid_context` |
| model | `request.model == config.diarization.model`、絶対・正規化済み（`.`/`..`/末尾区切りなし）・NULなし・symlinkでない | `invalid_context` |
| model dir | 実在するディレクトリ | `model_missing` |
| speaker option | 矛盾なし（num と min/max の併用、min>max を拒否）かつ `pipeline._diarization_options` と同じ導出に一致 | `invalid_context` |
| CUDA binding | 指定時は `request.device` と同じ `cuda:N` と正しい形式のdigest（`parse_cuda_identity_binding`）。CPU/XPUへのbindingは拒否 | `invalid_context` |
| SDK | `pyannote.audio` が導入済みかつ `community.SDK_VERSION`（4.0.7）と一致（metadataのみ、importしない） | `dependency_missing` |

speaker optionの導出は子が親pipelineをimportしないよう再実装し、`pipeline._diarization_options` との一致を試験で固定した。
未知キーは `StageRequest`（extra=forbid）が拒否する。

## canonical IDとlocal path、結果ID

- ロードは既存 `PyannoteBackend(offline=True)` → `community.load_pipeline(明示dir)` のみ。固定revisionの資産4件の
  size+SHA-256、config.yamlのgit blob、SDK版を照合し、検証済みbytesを私的一時dirへ写してSDKに渡す（Hub/cache/推移的取得なし）。
- adapterには専用 `_NoTokenProvider` を渡す。token取得が呼ばれた時点で `unsupported_setting` で拒否し、env/.env/keyringを読まない。
- 結果は書き換えない。`backend == "pyannote"`、`model_id == request.model`（明示dir。親proxy `_check_identity` の要求と同じ）、
  `device == request.device` のいずれかが違えば `artifact_invalid`。`memory` が子で入っていても拒否（親の所有）。
  `num_speakers` は通常turnの話者数と一致、exclusive turnsの話者は通常turnの部分集合であること。
  `DiarizationPayload` で非有限・負・逆転区間を拒否し、payload→`DiarizationResult` の往復が元と完全一致することを確認する（重複区間・空結果・exclusiveなしも可逆）。
  時刻の並べ替え・丸め・ずらしは行わない。

## GPU binding

- `cuda_identity` は親が選んだGPUの私的 `(cuda:N, digest)`。`devices.expect_cuda_identities(diarization=...)` をload前から
  unload後まで有効にし、`with` を抜けると元に戻る。ログ・env・argv・payload・診断には出さない（試験で確認）。
- 照合は既存のまま: load前に `verify_bound_cuda_before_load`（driver APIとPyTorch UUID。PyTorchにUUIDがなければ
  `torch_check="unavailable"` のdriver-only一致として記録し、取得失敗は `error`、driver側不明は `unknown`）、`.to()` 後に
  `verify_pipeline_device`（ordinalと全parameterのdevice）。別ordinal・見えないdevice・CPUや別GPUへの退避は拒否。
- bindingなしのCUDAは単一GPUのordinal 0だけ。既存adapterはbindingなしの複数GPUを `load_pipeline` と `.to()` の後で
  拒否するため、本moduleの `verify_unbound_cuda_before_load` がadapterのload前に既存の単一GPU判定（`single_cuda_gpu`、
  `torch.cuda.device_count() == 1`、ordinal 0のdriver UUID一致）を行い、証明できない場合（複数・不明・ordinal違い・取得失敗）は
  loader・モデル移動・推論を呼ばずに拒否する（#133 レビューP1-1）。XPUは既存のprofile・ordinal 0・adapter名照合のまま（範囲拡大なし）。

## memoryとdiagnosticの親への受渡し（後段wire提案、#104）

- 子のpayloadの `memory` は常に `None`（unknown）。子allocatorの観測値は既存の `DiarizationDeviceDiagnostic.device_peak_allocated_bytes`
  （取得不能はNone）に残るだけで、payloadにもcalibrationにも入れない。親allocatorの値を子GPUの値とみなさない。
- 現行 `pipeline._diarize_with_memory_guard` は親側の `measure_device_peak` を使うため、stage子では `peak_device_bytes` が
  子GPUを表さない。統合時は親がこの値をunknown扱いにするか、子の観測値を下記の型で受け取る。
- 提案（未実装、wire変更は本書の範囲外）: `StageCompleted`/`StageError` に任意の `diagnostics` を追加し、許可済み型だけを運ぶ。
  - `GpuIdentityDiagnostic`（target/result/driver_check/torch_check、UUID・digestなし）
  - `DiarizationDeviceDiagnostic`（requested/selected kind・index、auto fallback、model.to、offline verification、inference、
    device peak bytes、dof warning数）
  - error種別は既存 `WorkerErrorCode` のみ。生例外・path・話者内容は運ばない。親は受け取った値を観測値として既存の
    attempt診断へ流し、memory guard/calibrationへは「子観測・metric=device_allocator_peak」と明示した場合だけ使う。

## ステージ別venvの依存（準備のみ）

- 子に必要な追加distribution: `RUNTIME_DISTRIBUTIONS = ("pyannote.audio", "torch", "torchaudio")`。版は既存profile extra
  （`cpu`/`cuda`/`xpu`）の範囲で、pyannote.audioはadapterが4.0.7に固定。ASR側（faster-whisper等）は必須にしない。
- `missing_runtime_distributions()` はmetadataだけで不足を返す（importしない）。明示interpreter（`python -I`）で
  factoryのimportがtorch/pyannote/親pipelineを読み込まないことを試験した。venv作成・provisioningは後段。

## 試験（2026-12-18、Linuxコンテナ、合成のみ）

- `tests/test_stage_real_diarization.py` 62件 PASS（mock/静的）。内容: default/明示CPU、CUDA bound（一致・driver-only・
  torch UUID不一致・driver不一致・driver不明・torch取得失敗）、bindingのordinal/CPU/XPU不一致と形式不正、bindingなしの
  複数/不明/ordinal違いGPUのload前拒否、load失敗・取消時の1回だけの後始末と分類維持、`with` 後の再利用拒否、明示CUDA不可でCPU退避なし、SDKがweightを別deviceに残す場合の拒否、XPUのprofile/ordinal、OOM（分類維持・
  unload・再試行なし）、取消、unload例外（失敗として扱い二重unloadなし）、no-token境界、Hub/cache/token/socketの遮断、
  canonical ID・path・SDK版・資産欠損/blob不一致（実 `community.load_pipeline`）、speaker option、結果ID・memory・話者数・
  非有限/逆転/負区間、重複区間と空結果の可逆性、既存alignerへの入力、`python -I` の1 request/1 child縦試験
  （親モジュールをimportせず、作業dirへの書込みなし、音声・model dir不変）、依存列挙。
- 主要な照合（binding、option照合、memory拒否、symlink拒否、退出時unload、bindingなしCUDAのload前判定、unloadの重複防止、
  `with` 後の閉鎖、load失敗時の後始末、拒否後の再load防止）を外すと対応試験が失敗することを手元で確認。
- NOT_RUN: community-1実モデル推論（取得・資格情報探索をしない）、正しいhashを持つ実資産でのload、実CUDA/複数GPU/XPU/Windows実機、
  実pyannote/PyTorchでのOOM。mockの結果は実機証拠ではない。

## B3接続時に残る作業と安全試験（オーナー統合タスク）

1. `runner.resolve_backend` に `backend == "pyannote"` の分岐を追加し、子側typed設定・canonical ID・`cuda_identity` を
   受け取る手段（wire追加の可否）を決める。現行 `StageRequest` だけではConfigとbindingを運べない。
2. 親 `StageProcessDiarizationBackend` → `run_stage` の `StageRuntime.interpreter` を話者分離venvへ。子環境へ渡す変数は明示列挙
   （HF/pyannoteのoffline変数は既に子runnerが設定）。
3. 親memory guard: 子stageでは親のdevice peakを使わない（上記）。auto-only CPU再試行は親の責務のまま。
4. B3 gate（`run_stage` はprofile worker内で拒否）は、stage sessionを `worker_client` の終了証明へ含めるまで外さない。
5. 安全試験: 実子processでのbinding有効期間、GPU並び替え時の拒否、OOM/取消時のprocess tree回収、診断の値なし確認、
   Windows Job Object下での実pyannote load、実community-1資産での照合と推論（オーナー環境）。
