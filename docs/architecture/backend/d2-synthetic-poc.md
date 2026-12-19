# D2 同一ジョブ内並列推論 — 合成stage PoC（研究用、#98/#112）

> 2026-12-18、固定基点 `e78ed7e`（`codex/d1b-nightly-base-20261218`、#132上のD1-A seed）、0.1.81据置。
> 研究用runnerのみ。製品pipeline・CLI・GUI・B3・既定の逐次実行・D1-A stage契約は変更していない。
> 実ASR/pyannote接続、GPU並列、memory admission採用、resumeの製品統合は未着手。

## 構成

| ファイル | 役割 |
|---|---|
| `tools/research/d2_parallel/harness.py` | 入力固定、要求生成、逐次/並列の監督、合流、研究用キャッシュ・commit |
| `tools/research/d2_parallel/__main__.py` | 逐次と並列を同一条件で比較する計測runner（並列は `--enable-parallel-research` 指定時のみ） |
| `tools/research/d2_parallel/budget.py` | 実験用の純粋な予算判定mock（仕様案。製品は読まない） |
| `tests/test_research_d2_parallel.py` | 回帰試験（通常testpaths内、Linux/Windows CIで実行） |

```
uv run python -m tools.research.d2_parallel --root <checkout外の実験dir> --seconds 8 --iterations 3 \
    --enable-parallel-research --json d2.json
uv run pytest tests/test_research_d2_parallel.py
```

## 設計契約（このPoCで検証した範囲）

1. **入力と要求**: 親が正規化済み合成WAV（16 kHz mono PCM16、`fix_input` が形式を確認）とSHA-256を1回だけ固定する。
   同じaudio path/digestに既存 `StageRequest` を2つ（ASR / diarization）発行し、異なればharnessが拒否する。
   各stageは既存 `launcher.run_stage` を明示interpreter・`synthetic=True`・stage別の個別work rootで実行する（契約の変更なし）。
2. **独立process**: 並列は親のthreadから2つの `run_stage` を同時に呼ぶだけで、推論は各stage子processにある。
   親側のstage呼出区間（開始/終了）の重なりと、Linuxでは `/proc` のcwdでstage work root内のprocessを10 ms毎に観測し、
   stageごとに別PIDであること・同時に生存していたことを内部で確認する。公開記録はbooleanと件数のみ（PID・pathは出さない）。
   Linux以外ではPID観測は `unknown`。
3. **並列は明示時のみ**: `run_pair(mode="parallel")` または計測runnerの研究フラグ。製品のfallback・admission・既定は不変。
4. **失敗・取消（fail closed）**: stageごとにcancel tokenを持つ。job取消、またはいずれかのstageが検証済み結果以外で
   終わったら、他の全stageにcancelを送り、すべての `run_stage` が戻るまで待つ。threadの中断をprocess停止とみなさない。
   - `run_stage` 自身がstage treeの停止を証明する（D1-Aの既存証明を尊重）。`ChildExitUnconfirmedError` は `exit_unconfirmed`。
   - 上限時間（stage timeout＋取消猶予＋終了猶予×3＋余裕）内に戻らない呼出は、全stageにcancelを送ったうえで監督側が
     `exit_unconfirmed` に封印する（daemon threadとして放棄）。stageの記録は1回だけ封印され（stage threadの完了時か監督の期限時の先着）、
     封印後に `run_stage` が正常に戻っても結果は破棄される。期限は封印時にも照合し、期限以後に届いた結果は内容によらず`exit_unconfirmed` として封印する。期限時は封印してからcancelを送る。期限後の遅延thread解放、cancelに反応した遅延成功、監督の次のpoll前に戻った遅延成功をそれぞれ回帰試験で固定（#142 レビューP1/P2）。
   - 全呼出の終了後、stage work rootに生存processが残っていれば `exit_unconfirmed`（Linux `/proc`。他OSはlauncherの証明に従う）。
   - 片方が完了済みでも他方が失敗・取消・timeoutならmerge/exportしない。合流直前・直後にjob取消を確認する。
   - B3 profile worker内の拒否（`UTTERAN_PROFILE` gate）はそのまま。harnessは回避しない。
5. **合流**: 既存 `TranscriptionPayload`/`DiarizationPayload` で検証し、backend/model/deviceの一致を確認後、既存
   `pipeline._merge_result`（alignment）と `export_all` を使う。逐次と並列の結果（segment順・境界・speaker割当・
   transcription/diarization全体）は完全一致した。親だけが `ResultCommit` に書く: staging dirへexportしてから1回の
   renameでcommitし、書込み回数を数える。途中失敗ではcommit rootは変わらない。
6. **中間結果再利用（研究用のみ）**: `StageCache` は完全成功したstage結果だけを、入力digestとstage設定digest
   （request_id・入力pathを除いたrequest）をkeyにatomic writeする。不一致・破損・検証失敗は再利用せず再実行する。
   読込時も新しい結果と同じ検証（payload型、backend/model/deviceがrequestと一致）を通す。失敗stageは保存せず、
   job全体が `exit_unconfirmed` のときは完了済みstageも含め何も保存しない。製品のjob manifestには書かない。resumeの製品統合は後段。

## 予算判定mock（仕様案のみ）

`budget.decide` の順序: 未準備stageあり→`refuse`、単独で既知不足→`refuse`、使用deviceのいずれかで必要量または空きが
未知→`sequential`、同一deviceの既知合計が空きを超える→`sequential`、それ以外→`parallel`。
未知からGPU安全性を推論しない（異なるdeviceでも未知なら逐次）。製品のadmissionには接続していない。

## 計測（2026-12-18、cloud Linux 4 vCPU、GPUなし、Python 3.12.3、合成8秒、3反復）

| 反復 | 逐次 wall | 並列 wall | 逐次 ASR / 話者分離 | 並列 ASR / 話者分離 | stage区間の重なり | process tree peak 逐次 / 並列 |
|---|---|---|---|---|---|---|
| 0 | 0.687 s | 0.328 s | 0.331 / 0.320 s | 0.321 / 0.320 s | 0.320 s | 106 / 172 MiB |
| 1 | 0.627 s | 0.318 s | 0.312 / 0.309 s | 0.310 / 0.307 s | 0.307 s | 141 / 173 MiB |
| 2 | 0.624 s | 0.441 s | 0.309 / 0.308 s | 0.302 / 0.409 s | 0.302 s | 141 / 174 MiB |

- 中央値: 逐次 0.627 s、並列 0.328 s、比 1.91。理論下限（逐次runから導出、実測ではない）audio 0.0004＋max(asr, dia)≈0.31＋merge/export≈0.002 ≈ 0.315 s。
  RTF（wall/音声秒、小さいほど速い）逐次 0.078、並列 0.041。全runで別PID・並列時のみ同時生存を観測、生存process残りなし、結果一致。
- **これは製品の高速化ではない**。合成stageは推論をしないので、各stage約0.31秒はほぼ全部が子processの起動・import・
  protocol・検証のoverheadであり、それが重なっただけである。合成遅延は加えていない。並列ではRAMが子1つ分（約30〜65 MiB）増える。
- load/compute/unloadの内訳は `unknown`: D1-A launcherはlifecycle eventの時刻を親に渡さない。model状態は常に `cold-child`。
  GPUメモリは常に `unknown`（0にしない）。反復2の並列話者分離の延びは4 vCPU上の競合とみられるが、原因は未確認。

## B3接続・製品化の前に必要なもの（このPoCの範囲外）

- **共有契約**: lifecycle時刻（load/compute/unload）と子PID/treeの申告をstage eventへ追加すること（D1-A所有、ここでは変更しない）。
  合流の公開入口（現在は `pipeline._merge_result` を研究用に直接importしている）。
- **終了証明**: Cの証明（B3 `worker_client` がPOSIX stage sessionの終了を証明できる）とA/Bの実adapterが先。gate解除はその後。
- **資源予算**: 同一GPU/異種GPU/CPUの必要量と空きの実測、並列時の計測帰属、共有slot内での2stage同時load可否。未知は逐次。
- **取消時のslot/lease**: 並列stageのいずれかが停止未証明の間、親のheavy slot/leaseを保持し続けること（ここでは未実装）。
- **実測**: 実CUDA/XPU/実ASR/pyannote、GPUメモリ、60分fixtureの品質と時間を逐次/並列の同一条件で比較（オーナー環境）。
- **一時結果の利用条件**: 製品manifestへ部分結果を書く条件（完全成功stage・入力/設定digest一致・atomic commit）の正式化と、既存resumeとの整合。

## 試験とNOT_RUN

- 試験: 逐次/並列一致、stage区間の重なりと別PID・同時生存（Linux）、話者分離無効、入力digest不一致・固定後の入力変更、
  子エラー/不正payload/OOM/完了後の子孫残り/exit 0のみ、片側timeout、片側cancel、job取消（逐次/並列、取消無視の子を含む）、
  兄弟treeの孫回収、B3 gate拒否継続、停止未確認・戻らない呼出・期限後に戻った遅延結果の破棄（cancel反応・poll前を含む）・生存process残り・合流中の取消、キャッシュ再利用条件（identity不一致の拒否、停止未確認jobでの保存なし）、commitのatomic性と回数、予算mock。
- NOT_RUN: 実CUDA/XPU、実ASR/pyannote、GPUメモリ、60分品質、Windows実機（WindowsはCIの標準runnerのみ）、
  POSIX以外での生存process観測。
