# D3-A 話者分離 XPU 性能実験ツール

`xpu_diarization_probe.py` は、pyannote community-1（SDK 4.0.7 固定）の話者分離を
CPU / CUDA / XPU の明示 device で計測する開発用ツールです。製品の推論経路・依存・設定は
変更しません。製品への採用は D3-B で実測に基づいて判断します。

## 守ること

- `run --opt-in` を付けたときだけ動きます。`plan` と `compare` は何も読み込みません。
- モデルは検証済みのローカル資産（`utteran.diarization.community.load_pipeline` と同じ検証）だけを使います。
  実行中は `HF_HUB_OFFLINE=1` を強制し、ダウンロード・token 入力・保存はしません。
- device は `cpu` / `cuda[:N]` / `xpu[:N]` の明示指定のみで、`auto` やフォールバックはありません。
  load 後に両モデルの全パラメータが指定 device 上にあることを確かめ、確認できなければ中止します。
- 出力 JSON にはパス・文字起こし・ユーザー情報を含めません（音声は SHA-256 先頭16桁のみ）。
  エラーメッセージのパスは `<path>` に置換します。
- 入力音声は非機密の 16 kHz / mono / PCM16 WAV を使ってください（製品と同じ読込関数）。
- sweep は既定で最大12構成です。全組合せの自動 sweep はしません。

## 実行例（Windows Intel 実機、既存 profile venv）

```powershell
# profile venv の python（既定は <venv root>\windows-intel\Scripts\python.exe）
$py = "<venv root>\windows-intel\Scripts\python.exe"
$model = "<managed community-1 directory>"   # 絶対パス
$wav = "<non-confidential 16k mono wav>"

# 1) 構成だけ確認（何も読み込まない）
& $py tools\research\xpu_diarization_probe.py plan --device xpu --segmentation-batch 1,8,32 --embedding-batch 1,8,32

# 2) 最小比較：CPU と XPU の既定 baseline
& $py tools\research\xpu_diarization_probe.py run --opt-in --device cpu --model-dir $model --audio $wav --output d3a-cpu.json
& $py tools\research\xpu_diarization_probe.py run --opt-in --device xpu --model-dir $model --audio $wav --output d3a-xpu.json

# 3) XPU で embedding batch と精度の小規模 sweep（embedding のみ autocast）
& $py tools\research\xpu_diarization_probe.py run --opt-in --device xpu --model-dir $model --audio $wav `
    --embedding-batch 1,8,32 --precision fp32,fp16,bf16 --precision-scope embedding --output d3a-xpu-emb.json

# 4) 比較表
& $py tools\research\xpu_diarization_probe.py compare d3a-cpu.json d3a-xpu.json d3a-xpu-emb.json
```

正解 RTTM がある合成 fixture では `--reference-rttm` で DER（collar 0、overlap 込み、pyannote.metrics）も記録します。
モデル資産がない環境では `--synthetic-models --synthetic-audio-seconds 60` で、未学習の同形モデルを使い
計測・引数・エラー処理だけを確認できます（品質値は無意味で、表に `*` が付きます）。

終了コード: 0 = 全構成成功、1 = 一部構成が失敗/非対応（結果は保存済み）、2 = 入力エラー。

## 記録する値

| 項目 | 内容 |
| --- | --- |
| `load_seconds` | 資産検証＋pipeline 構築＋`to(device)`（同期後） |
| run `kind` | `cold`（load 後最初の推論、中央値に含めない）/ `warmup` / `timed` |
| `stages` | pyannote hook の最終呼出し間の時間。`segmentation` / `speaker_counting` / `embeddings` / `clustering_reconstruct`（VBx＋再構成）/ `annotation`。各境界で device を synchronize |
| `rtf` | wall / 音声秒 |
| `segmentation_chunks` / `embedding_batches` | 実効チャンク数・embedding batch 数（hook の total） |
| `effective` | pipeline に設定後に読み戻した batch 値 |
| `observed_output_dtype` | 各モデルが実際に出力した dtype（autocast が効いた証拠） |
| `memory` | device の allocated / reserved / peak（run ごとに peak を reset）、プロセス RSS / peak。iGPU の共有メモリは torch から取れないため常に unknown |
| `quality` | 話者数・turn 数・0.5 秒未満 turn 数・発話秒数（regular / exclusive）、反復一致、baseline との DER と完全一致、正解との DER |
| `device_allocation_observed` | GPU 指定時、peak allocated が 0 より大きかったか |

GPU 利用率や空き容量は成功判定に使いません。`device_verified` と `device_allocation_observed` の両方がない GPU 結果は GPU 実行の証拠になりません。

## 精度（FP16/BF16）の扱い

autocast は `--precision-scope` で選んだ学習済みモデル（segmentation / embedding）の forward だけにかけ、
出力は FP32 に戻します。pyannote は出力を `.numpy()` で変換し BF16 を受け付けないため（CPU で確認済み）、
また clustering は NumPy の FP32 のままにするためです。この forward 差し替えは実験中だけで、終了時に外します。
autocast が使えない device / dtype は `unsupported` と理由を記録します。

## 確認済み / 未確認

- 確認済み（Linux CPU、torch 2.9 CPU、pyannote.audio 4.0.7、合成モデル）: hook による stage 計測、batch 読み戻し、
  embedding batch と BF16/FP16 autocast、失敗構成の継続、JSON 出力と比較表。
- NOT_RUN: 実モデル資産での実行、XPU / CUDA 実機、品質差の実測。実機で性能が改善したとは主張しません。

## 次の候補（OpenVINO 代替 runtime）

公開例を短く確認した範囲では、community-1 を OpenVINO で動かした事例は見つかりませんでした。
pyannote 3.x では OpenVINO 公式 notebook（`pyannote-speaker-diarization`、segmentation と embedding を
ONNX 経由で IR 化し、clustering は Python 側）が最も再現手順が明確です。D3-A の実測で embedding 段が支配的かつ
XPU の改善が小さい場合に限り、次の候補はこの方式で **embedding（WeSpeaker ResNet34）だけを OpenVINO GPU で実行**
する比較とします（入力形状の固定/動的、CPU 出力との一致、FP16 の差を最初に確認）。
