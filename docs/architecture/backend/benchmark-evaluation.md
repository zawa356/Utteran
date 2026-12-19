# D0 ベンチマーク・品質評価・比較ハーネス（研究ツール）

> 2026-12-18、0.1.81 開発候補。指示書: [08-benchmark-evaluation.md @58e04bf](https://github.com/zawa356/Utteran/blob/58e04bf80af34b5990bc64510c6179a644fa4307/docs/development/2026-12-18-nightly-extra/08-benchmark-evaluation.md)。
> 関連: [#13](https://github.com/zawa356/Utteran/issues/13)（D0）、[#112](https://github.com/zawa356/Utteran/issues/112)（D 系研究）。
> GPU、実会議、利用者の Windows 実機、Windows TTS で生成した音声での測定は **NOT_RUN**。

## 位置づけ

`tools/research/benchmark_evaluation/` は、評価用コーパス（#116 の出力レイアウト）の検証、1 件の文字起こし・話者分離結果の品質採点、既存の計測結果（D0 #117、D3-A #119、ONNX #120、`utteran benchmark`）の取り込みと条件別比較を行う研究用 CLI である。

- 製品コード（`src/utteran*`）、製品 DB、IPC、GUI には登録しない。既定起動・v1 の境界は変えない。
- 既存の評価器は import して再利用し、変更しない: `utteran.diarization_quality`（DER・最適対応付け）、`utteran.benchmark`（CER と正規化）。
- #116 の fixture 生成器や PS1、#117/#119/#120 のコードは取り込まない。各形式は出力 JSON の読み取りだけで対応する。
- ネットワーク取得、モデルのダウンロード、推論の実行はしない。入力は明示したローカルファイルだけ。

## コマンド

```
python -m tools.research.benchmark_evaluation validate --fixture DIR [--json OUT]
python -m tools.research.benchmark_evaluation quality  --fixture DIR --hypothesis H.json [--json OUT]
python -m tools.research.benchmark_evaluation adapt    --input R.json [--format F] [--fixture DIR] [--json OUT]
python -m tools.research.benchmark_evaluation compare  --records A.json [B.json ...] [--baseline LABEL]
                                                       [--json OUT] [--csv OUT] [--markdown OUT]
```

| 終了コード | 意味 |
|---|---|
| 0 | 正常（validate: VALID、compare: 全グループが基準と比較可能） |
| 1 | 拒否・不正・比較不可（理由は出力 JSON に固定コードで記録） |
| 2 | 使い方の誤り、入力が読めない、出力先が既に存在する |

- 出力は新規ファイルだけに書く（既存ファイルは上書きせず `output_exists` で終了 2）。指定しなければ標準出力。
- エラー表示は固定コードだけで、パスや値を含めない。シンボリックリンクと 256 MiB を超える入力は拒否する。
- すべての出力 JSON/CSV/Markdown は書き出し前に公開値チェック（`public.ensure_public`）を通す。絶対パス、ホーム配下のパス、UUID、メールアドレス、トークン形式、160 文字を超える文字列、NaN/Inf は拒否する。キーも検査する。

## スキーマ

| 名前 | 内容 |
|---|---|
| `utteran.research.benchmark_evaluation.fixture/1` | validate の出力。`status` が `VALID` / `INVALID`、`errors`、`warnings`、`fixture`（公開してよい同一性情報だけ） |
| `utteran.research.benchmark_evaluation.quality/1` | quality の出力。話者分離・断片化・相づち・ASR の各ブロック |
| `utteran.research.benchmark_evaluation.run/1` | 1 回の実行記録。adapt の出力、compare の入力 |
| `utteran.research.benchmark_evaluation.report/1` | compare の出力。定義、基準グループ、グループごとの集計と比較可否 |

測れない値は推測で埋めず、文字列 `unknown` か、状態フィールドの理由付き値で表す。測った段に関係しない設定（話者分離だけの計測での beam_size など）は `not_applicable` とし、`unknown`（測っていない、分からない）と区別する。

## コーパス検証（validate）

#116 のレイアウト（`manifest.json`、`corpus.wav`、`ground_truth.json`、`reference.txt`）を読み、次を確かめる。

- 4 ファイルが揃っていて、シンボリックリンクでないこと。manifest の SHA-256 と実ファイルが一致すること。
- WAV が 16 kHz・モノラル・PCM16 で、ヘッダの宣言と実フレーム数、manifest の秒数・サンプル数が一致すること。
- tier（short 60–120 s / 10min 600–720 s / 60min 3600–3900 s）と `tier_within_range` の整合。範囲外は警告 `tier_out_of_range`。
- `fixture_id` が `{script_id}-v{version}-{tier}-seed{seed}` と一致すること。
- ground truth が `utteran eval` schema v1 として読めること。サンプリング周波数、総サンプル数、長さ、話者集合が manifest と一致すること。発話と重なり区間がタイムライン内にあり、サンプル格子上にあること。turn が排他的であること。
- `reference.txt` の各行が ground truth の発話テキストと一致し、空行がないこと。発話数・相づち数・重なり数の件数一致。
- 話者ごとの声の割り当て（voice persona）が重複せず、3 種類以上あること。
- `engine=synthetic` のとき `cer_valid=false`、`windows` のとき `true` であること。長い tier の `repeated_for_load` の整合。

`fixture_digest` は manifest の SHA-256。比較時のコーパス同一性はこの値で判定する。合成トーン（`engine=synthetic`）は発話内容を持たないため、用途は `pipeline_timeline`、`der_plumbing`、`processing_load` に限られ、CER と DER の品質根拠にはならない（`der_quality_evidence` は常に false）。

## 品質採点（quality）

入力は `utteran` の JSON 出力と同じ形（`input.duration`、`segments[]` の `speaker`・`start`・`end`・`text`・`words[].probability`、任意の `speaker_confidence`）。

- 仮説の話者ラベルは出現順に `H1`、`H2`… へ匿名化する。表示名は出力に残らない。
- `input.duration` が fixture の長さと 0.05 s を超えて違う場合は、別音声か切り出しとみなして `audio_clip_or_mismatch` で採点を拒否する（話者分離・ASR のブロックを出さない）。長さが無い場合は警告 `hypothesis_duration_unknown` を付ける。

| ブロック | 主な値 |
|---|---|
| diarization | `utteran.diarization_quality.evaluate_diarization` の DER と内訳（collar なし、排他 DER、最適対応付け）、対応表、重なり区間と通常区間に分けた DER 内訳（同じ対応表で再計算）、境界誤差の秒数、単語の途中で話者が切り替わった数、unknown 話者の割合。`overlap_aware_der` は `unknown`（重なりを複数話者として採点する評価器は D3-A/#120 側） |
| fragmentation | 参照・仮説の話者数と turn 数、参照話者に対応しなかった仮説話者の数と秒数、短い turn と 1 単語だけの turn の数 |
| acknowledgement | `evaluate_diarization` の相づち数、保持された数と割合（相づちが 0 件なら割合は null） |
| asr | `cer_status` が `measured`、`not_applicable:synthetic_tone`、`unknown:hypothesis_duration_unknown`、`unknown:hypothesis_text_missing` のいずれか。`measured` のときだけ `utteran.benchmark.character_error_rate` の CER を出す |
| asr.confidence | 単語確率の付与率と平均、話者信頼度が低いセグメントの割合 |
| asr.repetition | 連続した同一テキストのセグメント数。デコーダが捨てた繰り返し数は `unknown` |
| asr.hallucination | `unknown`（無音区間の参照が必要で、現行の ground truth では判定できない） |

## 実行記録（run/1）

| 項目 | 値 |
|---|---|
| `run_kind` | `real`（実推論）、`synthetic`（合成入力での実処理）、`mock`（模擬値） |
| `model_state` | `cold`、`warm`、`cold-child`、`reused`、`unknown` |
| `status` | `ok`、`failed`、`skipped` など |
| `fixture.binding` | `verified`（音声ダイジェスト一致）、`declared`（長さ一致のみ）、`clip`（切り出し）、`mismatch`、`unknown` |
| `conditions` | 品質設定（stage、model、revision、precision、vad、beam_size、word_timestamps、timestamps、settings_digest）と変数（engine、backend、device、route、batch）。段に関係しない品質設定は `not_applicable` |
| `environment` | os、architecture、cpu、gpu、runtime、driver。CPU だけの実行では gpu・driver を `not_applicable` にできる |
| `timing` | wall_seconds、load_seconds、stage_seconds、stages_parallel、stage_coverage（`complete` / `partial` / `unknown`。stage_seconds が実行の全段を含むかの宣言） |
| `memory` | 値と計測範囲（scope）の組。範囲が違う値は同じ列で比べない |
| `quality` | cer、der、der_pyannote、der_overlap_aware のみ |

`ok` なのに wall_seconds が無い記録、未知の品質指標名、`stage_coverage: complete` なのに段の値が `unknown` の記録（`stage_coverage_inconsistent`）は記録として拒否する。

## 比較（compare）

記録を条件キー（コーパス、音声長、run_kind、model_state、再利用した段、品質設定、変数、環境）でグループ化し、グループごとに件数、RTF（wall / audio、小さいほど速い）、速度倍率（audio / wall）、段ごとの中央値、メモリ（範囲ごと）、品質値を集計する。

段時間の合計（`stage_sum_seconds`）は、`stage_coverage: complete` で全段に数値がある記録だけから出す。一部の段が `unknown` の記録や、範囲を宣言していない記録は合計に入れず、件数を `stage_sum_excluded_runs` に出す（部分的な合計が全体の合計や重なり時間に見えないようにするため）。段の合計と wall の差（並列で重なった時間）は、その完全な合計がある記録のうち `stages_parallel` が true のものだけで出す。

基準グループ（`--baseline` のラベル、省略時は最初のグループ）と各グループを比べ、次のどれかに当たれば「比較不可」として理由を並べる。基準グループ自身も同じ検査を通すため、基準が模擬値や条件不明なら基準の行も比較不可になる。

同じ条件であることが証明できる場合だけを比較可能とする。必須の比較項目は、model_state、品質設定のうち settings_digest 以外の全項目（stage、model、revision、precision、vad、beam_size、word_timestamps、timestamps）、環境の全項目（os、architecture、cpu、gpu、runtime、driver）で、どれかが片側でも `unknown` なら、両側が同じ `unknown` でも比較不可にする。`not_applicable` は既知の値として扱う。settings_digest は補助項目で、両側に無ければ比べず、片側だけにあれば不明として比較不可にする。

| 理由 | 意味 |
|---|---|
| `fixture_unknown` / `fixture_mismatch` / `audio_duration_mismatch` | 同じコーパス・同じ長さで測っていない |
| `fixture_binding_not_verified` | 音声が切り出しか不一致か不明 |
| `run_kind_mismatch` / `not_real_inference:<kind>` | 実推論でない記録を性能比較に使わない |
| `model_state_mismatch` / `model_state_unknown` | cold と warm を混ぜない。model_state が不明なら比較しない |
| `cache_reuse_not_inference` | どちらかに再利用した段や `reused` の model_state があれば、両側が同じ再利用でも推論時間として扱わない |
| `quality_setting_mismatch:<key>` / `quality_setting_unknown:<key>` | 必須の品質設定が違う、または片側でも不明 |
| `environment_mismatch:<key>` / `environment_unknown:<key>` | OS・アーキテクチャ・CPU・GPU・ランタイム・ドライバが違う、または片側でも不明 |
| `no_successful_run` | 成功した実行が無い |

比較可能なグループにだけ `wall_ratio_vs_baseline`（中央値の比）を出す。CSV と Markdown は同じ表（`TABLE_COLUMNS`）を出力する。

## 既存形式の取り込み（adapt）

| 形式 | 元 | 対応 |
|---|---|---|
| `utteran-benchmark` | `utteran benchmark` schema_version 3 | サンプルごとにバックエンドを作り直すため `cold`。`device_fingerprint` は捨てる。CER は音声が fixture に結び付いたときだけ記録 |
| `d0-baseline` | `utteran-d0-baseline/1`（#117） | 段ごとの時間とメモリを写す。`unknown` の段もそのまま残し、範囲は宣言しないため段の合計は出さない |
| `xpu-probe` | `utteran.research.xpu_diarization_probe/1`（#119） | cold / warmup / timed。デコーダ設定（vad、beam_size、word_timestamps、timestamps）は `not_applicable`。warmup は `skipped`。`der_vs_reference` は `der_pyannote`、`model@rev` から revision を取る。16 文字以上の音声ダイジェスト接頭辞で結び付けを検証 |
| `crossvendor-poc` | #120 の report.json | ケース名ごとに settings_digest を付ける。デコーダ設定は `not_applicable`。`utteran_exclusive_evaluator` を `der`、`overlap_aware` を `der_overlap_aware` |
| `run` | run/1 の記録（D2 #98 などスキーマ未定の結果もこの形で書く） | そのまま検証して読む |

`--fixture` を付けると、記録の音声ダイジェストまたは長さで fixture との結び付き（`binding`）を判定する。モデル指定がローカルパスなら `<local-path>` に置き換える。元形式は変更しない。

## このリポジトリで確認したこと

- 合成テスト `tests/test_benchmark_evaluation.py`（`tmp_path` に架空の 61.5 s fixture を作る。#116 のファイルはコピーしない）。
- #116 の生成器（`pr/116` = `3de47f88`）を一時 worktree で `--engine synthetic --tier all` 実行し、short 68.5 s / 10min 603.7 s / 60min 3646.7 s の 3 本が validate で VALID（コーパス自体はコミットしない）。
- short に対する quality: 完全な仮説で DER 0、全区間を 1 話者にした仮説で DER 0.633747（重なり区間 0.2 s + 通常区間 38.11 s の誤りの和が総誤り 38.31 s と一致）。
- 模擬記録（`run_kind=mock`）2 グループの compare は、基準を含めて比較不可（`not_real_inference:mock`）、終了コード 1。
- 既存形式の取り込み結果は、元の JSON に環境やデコーダ設定の一部が無いため、多くが `environment_unknown` などで比較不可になる。実機で比較するときは run/1 形式で必須項目を埋めるか、元ツール側で記録する。

## NOT_RUN と次の実機手順

次は未実施で、PASS ではない。

- Windows TTS（`engine=windows`）で生成したコーパスでの CER 測定。
- GPU（CUDA / Intel XPU / DirectML など）での cold / warm 実測。
- 実会議音声、利用者の Windows 実機での測定。
- 実モデルを使った `utteran benchmark`、#117、#119、#120 の出力の取り込み（形式は合成 JSON で確認）。

実機で取るときの手順（データ root、モデル、出力は private のまま。公開してよいのは compare の report/CSV/Markdown だけ）:

1. #116 の生成器で `--engine windows --tier short` のコーパスを作り、`validate` で VALID を確認する。
2. 各計測ツールを同じコーパスで実行し、`adapt --fixture DIR` で run/1 に変換する（binding が `verified` になることを確認）。
3. `compare --records ... --baseline <ラベル> --json/--csv/--markdown` で比較表を作り、比較不可の理由が空のグループだけを性能比較として扱う。
