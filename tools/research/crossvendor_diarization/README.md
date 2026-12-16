# R-DIA：3社共通の代替話者分離エンジン 研究記録

- 指示: [#63 正式指示](https://github.com/zawa356/Utteran/issues/63#issuecomment-7760246576)（親Epic #112）
- 固定基点: `c57527674e3a6edb8bb2ce641daa86d43a93dba5`（0.1.75、版据置）
- 確認日: 2026-12-16（JST）。版・ライセンスは下記出典をこの日に確認したもの
- 範囲外: D3-A（#108、既存pyannoteのXPU batch/精度実験）、#99 stage adapter本体、ASR研究（#14/#113/#114）。製品コード・依存lock・CIは変更していない

## 1. 結論（推奨1〜2件）

| 区分 | 候補 | 理由 |
|---|---|---|
| **推奨A（有力候補）** | **ONNX化したpyannote系パイプラインをONNX Runtime（EP切替）で実行**：segmentation-3.0 ONNX＋speaker embedding ONNX＋numpyクラスタリング | 3社共通化の**有力候補（未実証：実GPUでの動作・精度は未確認）**。NN部分は標準opのみのONNXで、ORT CPU/CUDA/DirectML・WinML/OpenVINO EP/MIGraphX・AMDGPU EPに渡せる形式（各EPでの実行はNOT_RUN）。torch不要で配布が軽い。既存DiarizationResult（turns/exclusive_turns）にそのまま写像でき、PoCでalignerまで接続を確認 |
| **推奨B（基準実装・短期）** | **sherpa-onnx 2.0.4**（Apache-2.0）をCPU/NVIDIA CUDAの参照・比較基準に使う | 推奨Aと同じ構成（pyannote seg-3.0＋embedding＋FastClustering）を既製C++で実行。PyPI CPU wheelとCUDA wheel（Linux/Windows）が公式配布。PoCでCPU実推論・結果型変換・aligner接続まで動作。ただしDirectML/OpenVINO/AMDの公式wheelはなく、min/max話者数・exclusive出力・VBxはない |
| 保留 | NVIDIA Nemotron-3-Diarization / Streaming Sortformer v2.x | 精度は公表値で高いがNVIDIA GPU専用（NeMo/PyTorch）、学習言語に日本語の明記なし、最大8/4話者。3社共通の目的に合わない。NVIDIA専用の上位オプションとして後で再評価 |
| 保留 | OpenVINO notebook方式（pyannote community-1のseg/embeddingをIR化、clusteringはpyannote） | Intel専用で、clusteringにpyannote/torchが残る。推奨AのOpenVINO EP/ネイティブOpenVINO実行に包含できる |
| 不採用 | ONNX Runtime ROCm EP | ORT 1.23でソースから削除。AMDはMIGraphX/AMDGPU EP/Vitis AIへ移行 |
| 新規主経路にしない | DirectML EP 単独 | 「sustained engineering」（保守のみ）。WinML内でも“legacy”。ただしWindowsで3社を1パッケージで動かせる唯一の既製手段なのでfallback候補として残す |

## 2. モデル・エンジン比較

「上流対応」「モデルが動く」「Utteran組込」「実機確認」を分けて記載。実機GPUはこの環境にないため全てNOT_RUN。

| 項目 | pyannote community-1（現行） | sherpa-onnx（seg-3.0＋3D-Speaker/NeMo emb） | 推奨A：自前ORTパイプライン | Nemotron-3-Diarization | Streaming Sortformer 4spk v2.1 |
|---|---|---|---|---|---|
| 用途 | diarization（overlap/exclusive両出力） | diarization（overlap可、exclusiveなし） | diarization | diarization（E2E、最大8話者） | diarization（E2E、最大4話者） |
| 重複発話 | ○ powerset＋VBx | ○ powerset（PoCでoverlap recall 0.71〜1.0） | ○（seg-3.0のpowerset） | ○ | ○ |
| 話者数指定 | num/min/max | **numのみ**（num_clusters）＋閾値。min/maxなし | 自前クラスタで num/min/max 実装可 | 上限8固定 | 上限4固定 |
| exclusive出力 | ○ | ×（PoCで導出関数を実装） | 導出 or VBx移植 | × | × |
| 日本語 | 言語非依存（音響のみ）。公表DERに日本語データなし | 同左。PoCは日本語TTS由来の合成で動作 | 同左 | 学習言語に日本語の記載なし | 主に英語と明記 |
| 長尺 | ○（チャンク＋全体clustering） | ○（全体を一括process。メモリは音声長比例） | 実装次第（windowing＋streaming埋め込み） | ○（chunk推論） | ○（数時間、劣化の注記あり） |
| ライセンス | CC-BY-4.0、**gated**（HF同意要、以後offline可） | 本体Apache-2.0。seg-3.0 ONNXはMIT（同梱LICENSE確認）、3D-Speaker ERes2NetはApache-2.0（上流記載、未精査） | 同上モデルを利用 | OpenMDW v1.1 | NVIDIA Open Model License |
| offline | ○（ローカルclone） | ○（ファイル指定のみ、トークン不要） | ○ | ○（取得時HF token） | ○（取得時HF token） |
| 配布 | torch＋pyannote（重い、ベンダー別torch wheel） | wheel 約44MB＋モデル7〜46MB、torch不要 | onnxruntime（既存`onnx` extra）＋モデル | NeMo/PyTorch＋CUDA | NeMo/PyTorch＋CUDA |
| GPU | CUDA、Intel XPU（D3-A）。AMDなし | CPU/CUDA公式wheel。DirectML等はソースbuild（未確認） | EP次第で3社 | NVIDIA Ampere以降のみ | NVIDIA |
| 公表DER | DIHARD3 20.2 / CALLHOME 26.7 / AMI-IHM 17.0 | 未公表（PoCの合成proxyのみ） | — | DIHARD3 12.73 / CALLHOME 9.10（評価条件が異なり直接比較不可） | DIHARD3 19.49 / CALLHOME 10.10 |

## 3. Runtime / Execution Provider 対応表

| Runtime / EP | Intel | NVIDIA | AMD | OS | 状態（2026-12確認） |
|---|---|---|---|---|---|
| ORT CUDA EP（onnxruntime-gpu 1.32.0） | — | ○ | — | Win/Linux | 現行。sherpa-onnxもCUDA wheelあり |
| ORT DirectML EP（onnxruntime-directml 1.24.4） | ○ | ○ | ○ | Windows | sustained engineering。最終PyPI版1.24.4（2026-03）で本体1.32と乖離 |
| Windows ML（onnxruntime-windowsml 1.30.1） | OpenVINO EP | NvTensorRtRtx EP（RTX30以降） | AMDGPU EP（MIGraphXは2.xでdeprecated）/VitisAI(NPU) | Windows 11 24H2+ | EPはOSがオンデマンド配布。DirectMLはlegacy同梱 |
| ORT OpenVINO EP / OpenVINO 2026.5.1 ネイティブ | ○（CPU/GPU/NPU） | — | — | Win/Linux | PoCでONNXモデルをOpenVINO CPUで実行・一致を確認 |
| ORT MIGraphX EP（onnxruntime-migraphx 1.27.1） | — | — | ○ | Linux（ROCm） | ROCm EPの後継 |
| ORT ROCm EP | — | — | （×） | Linux | **ORT 1.23で削除** |
| PyTorch ROCm（pyannote直実行） | — | — | ○ | Linux中心 | Windows ROCmはUtteranの前提外。D3系と別 |

## 4. CPU PoC（実測）

環境: クラウドcontainer、Intel Xeon 2.10GHz 4 vCPU、Linux x86_64、Python 3.13、GPUなし（GPUは全てNOT_RUN）。
モデル（オーナー承認の上で一時領域に取得、repoには入れていない）:

| ファイル | sha256 | サイズ |
|---|---|---|
| sherpa-onnx-pyannote-segmentation-3-0/model.onnx | `220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079` | 5,992,913 |
| sherpa-onnx-pyannote-segmentation-3-0/model.int8.onnx | `d582f4b4c6b48205de7e0643c57df0df5615a3c176189be3fc461e9d18827b5d` | 1,540,506 |
| 3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx | `f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498` | 39,593,762 |

fixture: `make_fixture.py` が既存の非機密合成TTS `tests/fixtures/benchmark/japanese_reference.wav` をffmpegでピッチ・フォルマント変換して3話者30秒の混合（短い応答、1.5秒の重複、長い独話、末尾無音）を生成。**同一話者の変換なので実話者評価として扱わない。DERはエンジン比較に使えない**（配線と型・時間軸の検証用）。#13 fixtureでの再計測手順は5章。

| ケース（4 threads） | 検出話者 | overlap-aware DER | overlap recall | Utteran評価器DER（exclusive） | aligner語話者一致 | RTF | load |
|---|---|---|---|---|---|---|---|
| fp32 / 自動 | 2 | 0.424 | 1.00 | 0.468 | 0.750 | 0.102 | 0.33s |
| fp32 / num_speakers=3 | 3 | 0.365 | 0.71 | 0.435 | 0.763 | 0.100 | 0.28s |
| int8 seg / num_speakers=3 | 2 | 0.436 | 1.00 | 0.477 | 0.658 | 0.096 | 0.25s |
| fp32 / min=2,max=4 | 2（min/maxは無視と記録） | 0.424 | 1.00 | 0.468 | 0.750 | 0.099 | 0.28s |

- 1 threadではRTF 0.21〜0.23。peak RSSは約270〜340MiB（プロセス累積値）。
- 誤りの大半はREF_A/REF_B（同一声の+32%ピッチ変換）の混同と、最初の短い応答のclustering。int8でnum_clusters=3を指定しても2話者になった（短いclusterが最小継続時間で消えると推定、未調査）。
- `DiarizationResult.to_dict/from_dict`往復一致、既存`align_transcription`（Viterbi）がUNKNOWNなしで処理できることを確認。

ONNX互換性（`check_runtimes.py`、同一乱数入力、ORT 1.32.0 CPU vs OpenVINO 2026.5.1 CPU）:

| モデル | 非標準op | 一致 |
|---|---|---|
| seg-3.0 fp32 | なし（標準ai.onnxのみ） | powerset argmax一致率 1.0 |
| seg-3.0 int8 | `com.microsoft:DynamicQuantizeLSTM`×4 | argmax一致率 1.0（OpenVINO CPUは読めた） |
| ERes2Net embedding | なし | cosine 0.99996 |

→ GPU EPではint8 segmentationのcontrib opがCPU fallbackになる可能性が高く、**GPU経路はfp32モデルを使う**のが安全（GPU上は未確認）。

## 5. 再現手順

```bash
# モデルは事前に <models> に配置（上表のファイル、sherpa-onnx GitHub release
# speaker-segmentation-models / speaker-recongition-models から）
uv run --frozen --with sherpa-onnx==2.0.4 python -m \
  tools.research.crossvendor_diarization.run_poc --models <models> --out <out> --threads 4
uv run --frozen --with onnxruntime==1.32.0 --with openvino==2026.5.1 --with onnx python -m \
  tools.research.crossvendor_diarization.check_runtimes --models <models>
uv run --frozen pytest tools/research/crossvendor_diarization/tests   # モデル不要
```

#13 benchmark corpus（PR #116の生成物）で測る場合は、生成済みの`corpus.wav`と`ground_truth.json`を`--wav`/`--truth`で渡す（#116への依存追加・統合はしない）:

```bash
uv run --frozen --with sherpa-onnx==2.0.4 python -m \
  tools.research.crossvendor_diarization.run_poc --models <models> --out <out> \
  --wav output/benchmark_corpus/short-<engine>/corpus.wav \
  --truth output/benchmark_corpus/short-<engine>/ground_truth.json
```

`normalize_truth`は#13の`utterances`（話者ごとの区間、重複あり）をoverlap-aware DERの正解、`turns`（exclusive）をUtteran評価器・alignerの正解として読み、`text`は読まない。`--engine synthetic`の#13出力は音声ではないため、これも実話者評価として扱わない。

`run_poc.py`の出力は時刻・ラベル・指標のみ（文字起こし本文なし）。話者対応付けはUtteran評価器と同じ方式（8話者以下は厳密探索、超過時はgreedy）で、過分離でも計算が爆発しない。

## 6. 次期D系への最小接続点（実装は別承認）

- **D1-B（#99 worker/依存環境）**: 推奨Aは`DiarizationBackend`（load/diarize/unload）に`onnx`系backendとして追加し、独立profile venv（onnxruntime-gpu / -directml / -windowsml / openvino のいずれか1つ）で動かす。torchを含まないためprofile間競合が少ない。`sherpa_backend.py`の`clustering_plan`・`turns_from_segments`・`exclusive_from_turns`が写像の原型。
- **D2（#98 並列）**: torch非依存のdiarization workerはASR（torch/CT2）と別プロセス・別EPで並列化しやすい。CPU RTF≈0.1（4 vCPU）なので、GPUがASRに専有される構成ではdiarizationをCPUに置く選択肢もある（要実機比較）。
- **D3**: D3-AはpyannoteのXPU最適化。推奨AのIntel経路（OpenVINO EP/ネイティブ）はその比較対象として同一fixtureで測る。
- 製品へ入れる前に必要なもの: (1) 実話者・日本語の#13 fixtureでcommunity-1とのDER/fragmentation比較、(2) min/max話者数とexclusive出力の仕様、(3) embeddingモデルの選定とライセンス精査（community-1のWeSpeaker ResNet34をONNX化すれば現行と同等の埋め込み、gated資産の再配布条件の確認が必要）、(4) 各EPの実GPU（Intel Arc/iGPU、NVIDIA、AMD Radeon）でのdevice identity・RTF・メモリ。

## 7. NOT_RUN / 未確認

- 全GPU経路（CUDA、DirectML、WinML各EP、OpenVINO GPU/NPU、MIGraphX、AMDGPU EP）: この環境にGPUなし
- pyannote community-1との同一fixture比較: gatedモデルの同意・取得はこの研究で行っていない
- 実話者・日本語会話でのDER、1時間級の長尺メモリ（sherpa-onnxは全音声を一括保持）
- sherpa-onnxのDirectML/OpenVINO provider（ソースbuild要、未試行）
- Nemotron/Sortformerの日本語性能、ONNX化の可否（第三者ONNX変換は存在するが公式ではない）

## 出典（2026-12-16確認）

- sherpa-onnx: https://github.com/k2-fsa/sherpa-onnx 、PyPI `sherpa-onnx` 2.0.4（2026-12-09）、CUDA wheel一覧 https://k2-fsa.github.io/sherpa/onnx/cuda.html
- pyannote community-1: https://huggingface.co/pyannote/speaker-diarization-community-1 （CC-BY-4.0、gated、DER表）、PyPI `pyannote.audio` 4.2.0
- OpenVINO pyannote notebook: https://github.com/openvinotoolkit/openvino_notebooks/tree/latest/notebooks/pyannote-audio 、PyPI `openvino` 2026.5.1
- DirectML EP: https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html （sustained engineering）、PyPI `onnxruntime-directml` 1.24.4
- Windows ML EP一覧: https://learn.microsoft.com/en-us/windows/ai/new-windows-ml/supported-execution-providers （2026-12-09更新）
- ORT ROCm EP削除: onnxruntime v1.23.0 release notes / PR #25181、PyPI `onnxruntime-migraphx` 1.27.1、`onnxruntime` 1.32.0
- NVIDIA: https://huggingface.co/nvidia/Nemotron-3-Diarization 、https://huggingface.co/nvidia/diar_streaming_sortformer_4spk-v2.1
