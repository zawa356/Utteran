# D0 基準計測 / D1-A stage独立Worker（先行開発、#112）

> 2026-12-16、基点 #109 `c575276`（0.1.75据置）。開発/明示PoCのみ。既定CLI/GUI/B3は従来どおり同一process内で逐次実行する。
> D1-B（実adapter接続・モジュール別venv）、D2（並列）、D3（XPU）、D4（実機統合）は未着手。

## D0: 基準計測の手順

`tools/d0_baseline.py` は既存の `PipelineOutcome.stage_durations` / `executed_stages`、`memory.measure_peak`
（process tree合計、stage子processを含む）、`measure_device_peak`（cuda/xpuのallocator reservation増分）と、
`--probe-devices` 時はbenchmarkの環境記録を使う。job/output/calibrationは `--root` の専用実験rootだけに書く。

```
uv run python tools/d0_baseline.py --input <fixture.wav> --root <実験root> --config <d0.toml> --runs 2 --json d0.json
uv run python tools/d0_baseline.py --input tests/fixtures/benchmark/japanese_reference.wav --root <実験root> --synthetic stage-process
```

- 記録: 全体wall、stage別秒（audio=正規化/asr/diarization/merge/export）、RTF=処理秒/音声秒（小さいほど速い。benchmarkの
  `realtime_factor` は逆数なので混同しない）、`model_state`（in-processは1回目cold=model load込み、以降warm=同じpoolで
  load済み。stage-processは常に`cold-child`）、全runで`force`（既存rootでもresumeせず全stage実行）、executed/reused、ASR/話者分離の実backend・model・device、model/compute_type/beam/word timestamps/VAD（whisper.cppは内蔵VAD）。
- 取れない値は `unknown`: 共有GPUメモリ（可搬な読取りなし）、cuda/xpu以外のdevice peak。device peakは親processの
  allocatorのみで、stage子のGPU使用量は測らない（D1-Bで子側計測）。並列化後もstage別wallと全体wallは
  別計測で、加算しない。stage-processは毎回cold（1 request 1 child）。
- fixture: 合成短尺 `tests/fixtures/benchmark/japanese_reference.wav`（25.8秒）と `tests/fixtures/diarization_quality/meeting.wav`
  （18秒、3話者）。長尺は#13の非機密fixtureをオーナー環境で指定する。実CUDA/XPUの値はその環境でのみ記録する。

## D1-A: stage契約と独立process

- `utteran.stages.contract`: private IPC。B3と同じframing（有界UTF-8 JSONL、`schema_version`/`protocol_version`=1）に
  `stage_revision`=1を加え、B3 `execute` と相互に拒否する。request = 1 stage（`asr`|`diarization`）、backend、model参照、
  解決済みdevice（`auto`拒否）、正規化WAVの絶対pathとSHA-256、stage別option（`ASROptions`/`DiarizationOptions` の写し）。
  event = hello → accepted → lifecycle（loading/running/unloading/unloaded）/progress → completed|error、cancel ack。
  結果は既存 `TranscriptionResult`/`DiarizationResult` の検証済みpayload（未知key・NaN・逆転区間を拒否）。
- `utteran.stages.runner`（子、`python -I -m utteran.stages.runner --protocol 1`）: B3 workerと同じfd衛生
  （protocol専用fd、fd1/2はnull、stdinはNUL）。backendは固定表のみ。入力digestを照合してから load → 推論 → unload → exit。
  job・manifest・control DB・calibrationを開かない。
- `utteran.stages.launcher.run_stage`（親）: 明示interpreterと親所有のwork root（cwd）で起動、環境変数はallowlist
  （UTTERAN_*・token類なし）。stage tree（子と孫）の所有: Windowsは子ごとのkill-on-close Job Object（request送信前に割当、
  親が死ねばOSがtreeを終了、終了後は`ActiveProcesses==0`で証明。外側のJob Objectにnest）。POSIXは新session（launcherが
  group全体を停止・証明。D1-B Cで「launcherのsession内の新group」に変更、[d1b-supervision-integration.md](d1b-supervision-integration.md)）、親が死んだら子がrequest pipeのEOFで自分のgroupをSIGKILLする。外側B3の`worker_client`は
  POSIX stage sessionの終了を自分では証明できないため、`run_stage` はB3 profile worker内（`UTTERAN_PROFILE`あり）では
  実行を拒否する（D1-Bで証明へ組み込むまでのgate）。成功条件は
  順序・ID一致かつloading→running→unloading→unloaded後のcompleted、backend/model/device一致、exit 0、protocol EOF、POSIX group残存なし、入力digest不変、payload検証の全部。exit codeだけでは
  成功にしない。timeout/取消（cancel record → grace後にtree停止）/異常終了/不正結果/stdout混入はfail closed、
  停止を確認できなければ `ChildExitUnconfirmedError`（B3の予約exit証拠へ）。OOMは `VramExhaustedError` に戻し既存のauto-only CPU再試行を保つ。
- `utteran.stages.backends`: `StageProcessASRBackend`/`StageProcessDiarizationBackend` は既存backend interfaceの実装で、
  `BackendPool` に注入して使う。skip/resume hash、ASR解放、memory guard、GPU identity照合、intermediate/manifest/calibration
  の書込みは親pipelineのまま。今回は逐次2 stageのみ。
- 合成backend（`utteran.stages.synthetic`）はlauncherの `synthetic=True`（tests/PoC）でのみ有効で、結果は常に `synthetic`。

## D1-Bへの接続点と保留

- `runner.resolve_backend` に実adapter（whisper.cpp/faster-whisper/pyannote）を追加し、`worker_runtime.explicit_config`/
  `offline_preflight` と同等のmodel dir・依存照合を子側で行う。modelは現状opaqueな参照。
- `StageRuntime.interpreter` をモジュール別venvのPythonへ。子へ渡す必要な環境（GPU identity照合用変数等）は明示列挙で追加する。
- B3 worker（`worker_runtime.execute`）からの利用、進捗のB3 progressへの写像、diagnosticsのstage outcome記録は未接続。
- proxyの `name` は `stage-process`。`_asr_options` のwhisper.cpp専用word timestamps判定は親configの値で決まるため、
  D1-Bで子backend名に合わせる。
- 試験: timeout時の孫回収、正常終了でも孫が残れば失敗、launcher processの強制終了でstage子と孫が消えること（POSIX/Windows、
  Windowsは既存CIでのみ確認）。POSIXで子がGILを握ったままnativeで停止した場合の自己回収は未確認。
- B3接続時（D1-B）: stage sessionをB3 `worker_client` の終了証明へ含める（例: stage pgidの申告と確認）までgateを外さない。
- 計測: 2026-12-16、Linux 4 vCPU（コンテナ）、`japanese_reference.wav` 25.8秒。合成in-process cold 0.32秒、stage-process
  cold 0.73秒（stage子1個あたり約0.27秒の起動・検証overhead）。faster-whisper `tiny` int8 CPU: cold 4.0秒（RTF 0.155）、
  warm 2.4秒（RTF 0.094）、process tree peak 約0.37GB。CUDA/Intel XPU/話者分離実モデル: NOT_RUN。
