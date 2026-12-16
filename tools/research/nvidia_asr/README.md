# R-NVIDIA: CUDA ASR runtime / GPU世代適合性 研究記録（#113）

- 指示: [#113 正式指示書](https://github.com/zawa356/Utteran/issues/113#issuecomment-7760243264)（Epic #112）
- 固定基点: `c57527674e3a6edb8bb2ce641daa86d43a93dba5`（0.1.75、版据置）
- 確認日: 2026-12-16。作業環境は **GPUなしの Linux クラウドコンテナ**。実GPUでの推論・速度・VRAMは
  すべて **NOT_RUN**。CPU結果や合成結果で代用していない。
- 製品コード・依存lock・CI・公開API/GUI/Setup は変更していない。本ディレクトリは研究用ツールと記録のみ。

証拠の区分（表中の記号）:

| 記号 | 意味 |
|---|---|
| **B** | 本研究で配布バイナリを直接検査した実測（`fatbin_audit.py`、結果は `results/`） |
| **U** | 上流の公式文書・ソースコード・リリースの記載（URLは末尾） |
| **C** | Utteran 基点コードの読解 |
| **?** | 未確認（実機で `probe.py` / `bench_*.py` を実行して確定する） |

## 1. 結論

**推奨1: 現行の faster-whisper / CTranslate2 CUDA 経路を維持し、その中で最適化する。**
CTranslate2 4.9.3 は比較対象の中で最も広いネイティブ SASS（sm_53〜sm_120）を収録しており（B）、
現行経路の維持が最も低コストである。なお whisper.cpp CUDA や旧 ORT も PTX 経由で Pascal〜Blackwell の
多くを含む（一部世代は除外、§3）。fatbin の収録集合は個々の kernel や依存全体の動作保証ではなく、
JIT と実互換は未検証（?）。改善候補は次の3点で、いずれも実機比較の後に別承認で判断する。

1. **CTranslate2 を 4.9.1 以降へ上げる**: 基点の 4.8.1 は SM 12.0 用のネイティブコードを持たず、
   RTX 50xx では PTX（compute_86）の JIT コンパイルで動く（B）。4.9.3 は sm_100/sm_120 を
   ネイティブ収録（B）。ただし cuBLAS も 12.6.4.1（torch cu126 側の固定）では sm_120 が JIT（B）。
2. **`BatchedInferencePipeline`（batch推論）を比較対象に加える**: 上流ベンチマーク（RTX 3070 Ti、
   large-v2、13分音声）で fp16 63秒 → batch 8 で 17秒、int8 59秒 → batch 8 で 16秒（U）。
   ただし VAD 分割が前提で、前文脈を使わないなど処理方式が変わるため、
   日本語の CER と単語時刻への影響を必ず測る（?）。
3. **compute type の選択**: Pascal では float16 が使えず、現行 `auto` は `int8` を選ぶ（U+C、
   §3）。Turing 以降では `float16` と `int8_float16` の速度・VRAM・CER を比較する（?）。

**推奨2（保留付き）: NVIDIA 機での既存 whisper.cpp Vulkan 経路を実測し、CUDA 版 whisper.cpp の
要否を判断する。** whisper.cpp CUDA 版は動作するが、配布物が大きい（公式 Windows CUDA 12.4
zip は 701 MiB、展開後 約1.3 GB。内訳は ggml-cuda.dll 650 MiB と cuBLASLt 452 MiB）。また SM 8.6/8.9
以外は PTX JIT になる（B）。Vulkan 版は CUDA ランタイムが不要で、Utteran は既にこれを
ビルドしている（C）。

**不採用・保留**:

| 候補 | 判定 | 理由 |
|---|---|---|
| ONNX Runtime CUDA EP | 不採用 | 最新 1.32.0 の CUDA EP は SM 7.5 以上のみ（Pascal と Volta は対象外、B）。PyPI の既定は 1.27 から CUDA 13（U）。Whisper の ONNX 化、デコードループ、単語時刻を自前で用意する必要があり、時刻出力の既知不具合もある（U）。CTranslate2 より優れている根拠がない |
| TensorRT 11.x / TensorRT-LLM | 不採用 | SM 7.5 以上（U）。エンジンが GPU 世代と TRT 版に依存し、利用者の環境ごとに再ビルドが要る。TRT-LLM の Whisper は Linux 中心（U）。配布と保守のコストが見合わない |
| TensorRT for RTX（ORT の TensorRT-RTX EP 経由を含む） | 保留 | Windows に対応し SM 7.5/8.6/8.9/12.0 で動く（U）。Pascal は対象外で、既定のエンジンには Turing も含まれない（U）。ONNX 化の課題は ORT と同じ。RTX 30 以降に限った追加経路として、将来の再評価対象とする |
| 新モデル kotoba-whisper v2.0（CT2版） | 保留 | 日本語特化の distil 版で、`preprocessor_config.json` を同梱する（U）。ただし CT2 変換版の表記は MIT、元モデルは Apache-2.0 でライセンス表記が食い違う（U）。品質・時刻境界・利用条件が明確になるまで候補にとどめる |

## 2. 現行 CUDA 経路（基点 c575276、C）

- `faster-whisper>=1.1,<2`（lock 1.2.1）+ `ctranslate2` 4.8.1。CUDA ライブラリは
  `nvidia-cublas-cu12` 12.6.4.1 と `nvidia-cudnn-cu12` 9.10.2.21（torch cu126 と共有）。
- `utteran.devices._choose_compute_type`: CUDA の `auto` は
  `float16 → int8_float16 → int8 → float32 → int8_float32` の順で、CT2 が報告する型から選ぶ。
- 推論は `WhisperModel.transcribe` の逐次処理で、beam・VAD・word timestamps はオプションで指定し、
  `condition_on_previous_text` も渡している。`BatchedInferencePipeline` は使っていない。
- `_apply_cuda_library_status` は cuDNN と cuBLAS の両方が見つからないと CUDA の自動選択を拒否する。
  ただし **CTranslate2 4.8.1 は cuDNN を参照しない**（B: Windows の `ctranslate2.dll` が取り込む
  `*64_*.dll` は `cublas64_12.dll` のみで、"cudnn" という文字列もない。Linux の `.so` も
  `libcublas.so.12` のみ）。CT2 4.6.3 で conv1d が純 CUDA 実装になり、cuDNN は任意になった（U）。
  ASR 単独の worker（D1-B）では、cuDNN を外せる可能性がある。660 MiB は ASR 環境単体で見た
  圧縮 wheel 相当の値であり、pyannote/torch 側の依存が残る限り、製品全体が 660 MiB 減るとは限らない。
  D1-B で実依存を分離した後に判断する。
- whisper.cpp は v1.9.2（`306c88f`）をソースからビルドし、Vulkan と OpenVINO の variant を持つ（C）。
  Vulkan 経路は、GPU が1台で Windows のアダプタ名と一致することを確認して fail closed にしている。
  このため iGPU と NVIDIA dGPU が併存するノート PC では拒否される可能性がある（C、実機は ?）。

## 3. GPU 世代別の対応表

| 世代（SM） | 例 | CT2 4.8.1（現行） | CT2 4.9.3 | cuBLAS 12.6.4.1 | whisper.cpp CUDA 12.4 公式bin | ORT-GPU 1.26.0 | ORT-GPU 1.32.0 | TensorRT 11.5 / TRT-RTX |
|---|---|---|---|---|---|---|---|---|
| Pascal 6.1 | GTX 1070 Ti | native (B) | native (B) | native (B) | PTX JIT (B) | native (B) | **不可** (B) | **不可** (U) |
| Volta 7.0 | Titan V | native | native | native | PTX JIT | **不可** | **不可** | **不可** |
| Turing 7.5 | RTX 20xx / GTX 16xx | native | native | native | PTX JIT | native | native | 可（TRT-RTX は専用エンジンが必要, U） |
| Ampere 8.6 | RTX 30xx | native | native | native | native | native | native | 可 |
| Ada 8.9 | RTX 40xx | native（sm_86 SASS） | native | native | native | native | native | 可 |
| Blackwell 12.0 | RTX 50xx | **PTX JIT** | native | **PTX JIT** | PTX JIT | PTX JIT | native | 可 |

- この表は fatbin に収録されたアーキテクチャ集合からの判定であり、個々の kernel や依存ライブラリ全体の
  動作保証ではない。
- 判定規則（`compat.binary_compatibility`）: SASS `sm_XY` は同じ major で minor が X.Y 以上の GPU で動く。
  PTX `compute_XY` は X.Y 以上の GPU でドライバが JIT コンパイルする。JIT には初回の遅延がある。
  キャッシュ（`CUDA_CACHE_MAXSIZE`）が足りないと、起動のたびに再コンパイルされうる（?）。
  ggml-cuda.dll は 650 MiB あるため、特に注意が要る。
- ドライバ: Maxwell/Pascal/Volta は R580 が最後のブランチ（U）。CUDA 13.x は driver 580 以上、
  12.x は 525 以上の minor version compatibility（U）。ただし **PTX JIT はビルドに使った CUDA の
  PTX ISA を解釈できるドライバが必要**。CUDA 12.4 でビルドした PTX には概ね R550 以上が必要（?、実機で確認）。
- Pascal 世代は CUDA 13 系ツールキットの対象外（cuFFT のリリースノートで明記、U）。
  Pascal を残すなら CUDA 12.x ビルドの成果物を維持する必要がある。ORT は 1.27 から CUDA 13 が既定で、1.32 は既に Pascal を外している（B）。

### CTranslate2 の compute type（U: `src/cuda/utils.cc`, `src/types.cc` v4.8.1/master）

| SM | CT2 が報告する型（予測） | 現行 `auto` の選択 |
|---|---|---|
| 6.0 以下 | float32 | float32 |
| 6.1 | float32, int8, int8_float32 | **int8** |
| 7.x | + float16, int8_float16 | float16 |
| 8.0 以上 | + bfloat16, int8_bfloat16 | float16 |

- CT2 4.6.2 の CHANGELOG に「sm120 の INT8 を無効化」とある。一方、4.8.1 と master の
  `utils.cc` には除外の分岐がない（U）。RTX 50xx で int8 が使えるかは `probe.py` の観測で確定する（?）。
- `CT2_CUDA_ALLOW_FP16=1` を設定すると、Pascal でも float16 を強制できる（U）。ただし Pascal の
  コンシューマ向け GPU は FP16 演算が遅いため、利点はないと予想する（?）。

## 4. 量子化・VRAM・速度

上流の数値（U、faster-whisper README、RTX 3070 Ti 8GB、CUDA 12.4、13分音声、large-v2、beam 5）:

| 構成 | 時間 | VRAM |
|---|---|---|
| fp16 | 1m03s | 4525 MB |
| fp16, batch 8 | 17s | 6090 MB |
| int8 | 59s | 2926 MB |
| int8, batch 8 | 16s | 4500 MB |

- Utteran の既定モデル（`large-v3-turbo`）、日本語、Pascal、8/12/16/24GB 級での値は
  すべて **NOT_RUN**。`bench_fw.py` で compute type × beam × batch を同条件で測る。
- 目安（推定、未検証）: 8GB 級の Pascal では int8 + 逐次が現実的。12GB 以上なら batch 8〜16 の
  候補になる。batch の大きさは VRAM の上限で決める。

## 5. 日本語品質・時刻

- 共通 fixture: `tests/fixtures/benchmark/japanese_reference.wav`（約25.8秒、合成音声、非機密）と
  `.txt` の参照文。CER は既存の `utteran.benchmark.character_error_rate` を再利用する
  （NFKC、大文字小文字の統一、空白と句読点の除去）。
- 単語時刻は `common.timestamp_checks` で検査する（重なりの有無、音声長を超えないか、長さ0の語）。
  境界の妥当性（DTW との一致など）は #14・#13 の長尺 fixture と共通の手順で後から比較する。
- batch 推論は VAD による分割と前文脈なしの処理になる。逐次処理との CER と時刻の差は未測定（?）。

## 6. 配布・導入コスト

| 経路 | 追加依存 | 規模（B/U） | 備考 |
|---|---|---|---|
| CT2（現行） | cuBLAS cu12（＋現状 cuDNN） | CT2 wheel 18〜22 MiB、cuBLAS 414 MiB、cuDNN 660 MiB（Windows wheel） | cuDNN は ASR 単独なら不要の可能性（§2） |
| whisper.cpp CUDA | CUDA Toolkit（ビルド時）、cuBLAS/cuBLASLt（実行時） | 公式 zip 701 MiB | ソースビルドには nvcc と VS が必要。H7 の native 配布パック（#8）とは別枠 |
| whisper.cpp Vulkan（既存） | GPU ドライバのみ | 小 | NVIDIA での性能は未測定 |
| ORT CUDA | onnxruntime-gpu＋CUDA 12.8/13 | wheel 150〜216 MiB＋CUDA libs | ONNX 化パイプラインの保守が要る |

## 7. 再現手順

すべてリポジトリのルートで実行する（`python -m tools.research...`）。モデルは自動で取得しない。

1. **配布バイナリの SM 監査**（GPU 不要）:
   ```bash
   mkdir -p /tmp/wheels && pip download --no-deps --only-binary=:all: \
       --platform win_amd64 --python-version 3.12 ctranslate2==4.9.3 -d /tmp/wheels
   uv run python -m tools.research.nvidia_asr.fatbin_audit /tmp/wheels/*.whl --json audit.json
   ```
   Windows の DLL も Linux 上で読める（`cuobjdump` は PE を扱えないため、fatbin ヘッダを直接解析する）。
   Linux の `.so` では `cuobjdump -lelf -lptx`（CUDA 13 の `nvidia-cuda-cuobjdump` wheel）と結果が一致することを確認した。
2. **GPU と CT2 の観測**（CUDA 機、CUDA profile の venv）:
   ```bash
   uv run --extra cuda python -m tools.research.nvidia_asr.probe --json probe.json
   ```
   CUDA ordinal ごとに、ドライバ API の UUID で nvidia-smi の行と照合した物理 GPU（名前、SM、VRAM）、
   CT2 が実際に報告する compute type と上流規則の一致、現行 `auto` の選択を出力する。
   CUDA の論理 ordinal は `CUDA_VISIBLE_DEVICES` や `CUDA_DEVICE_ORDER` で番号が変わり、nvidia-smi の
   index（PCI 順）とは一致しないことがあるため、番号では照合しない。照合できない ordinal は
   名前、SM、VRAM を unknown とし、全体の status を `UNVERIFIED` にする。UUID は出力しない。
   GPU がない環境では `status: NOT_RUN` になる。
3. **faster-whisper のマトリクス計測**（ローカルの CT2 モデルディレクトリを指定）:
   ```bash
   uv run --extra cuda python -m tools.research.nvidia_asr.bench_fw \
       --model-dir <CT2モデル> --audio tests/fixtures/benchmark/japanese_reference.wav \
       --device cuda:0 --compute-types float16,int8_float16,int8 --beams 1,5 --batches 0,8 \
       --word-timestamps --out fw.jsonl
   ```
   条件ごとに子プロセスで実行する。load、cold、warm の中央値、speed（音声秒 / 推論秒）、
   VRAM ピーク（デバイス全体の使用量の増分、UUID 指定の `nvidia-smi -lms 100`）、CER、時刻検査、
   失敗の分類を記録する。モデルディレクトリに `model.bin`、`tokenizer.json`、`config.json`、
   `preprocessor_config.json` が揃っていなければ開始しない。子プロセスは Hugging Face の offline
   モードで実行するため、取得は起きない。親と子の双方で CUDA ordinal の UUID を照合し、一致しない場合は
   GPU 識別と VRAM を unknown にする。転写本文、パス、生の stderr は保存しない（失敗は
   `out_of_memory` / `model_incomplete` / `failed` と例外クラス名のみ）。Pascal では `--compute-types int8,float32` を指定する。
4. **whisper.cpp CUDA**（基点と同じ v1.9.2 `306c88f` を想定）:
   ```bash
   cmake -B build-cuda -DGGML_CUDA=ON -DGGML_NATIVE=OFF \
       -DCMAKE_CUDA_ARCHITECTURES="61-real;75-real;86-real;89-real;120-real" \
       -DWHISPER_BUILD_TESTS=OFF -DCMAKE_BUILD_TYPE=Release
   cmake --build build-cuda -j --config Release
   uv run python -m tools.research.nvidia_asr.bench_whispercpp --cli build-cuda/bin/whisper-cli \
       --model <ggml-large-v3-turbo.bin> --audio tests/fixtures/benchmark/japanese_reference.wav \
       --beams 1,5 --flash-attn on,off --out cpp.jsonl
   ```
   `120-real` には CUDA 12.8 以上が必要。Pascal を対象に含めるには CUDA 12.x が必要（§3）。
   初回の実行は `first_run` として別に記録し、JIT とロードの影響を分ける。各 run は専用の出力ディレクトリを使う。
   exit 0、その run 自身の JSON 出力、ggml の `using CUDA<n> backend` の3つがそろった run だけを成功として
   CER と速度に使う。ggml の `Device <n>` 行の名前と SM が UUID で照合した GPU と一致しない場合、
   GPU 識別と VRAM は unknown にする。Vulkan ビルドは CUDA 計測として数えず、Vulkan の ordinal から
   CUDA の index を推測しない。

## 8. 実測 / NOT_RUN

| 項目 | 状態 |
|---|---|
| CT2 4.8.1/4.9.3、ORT-GPU 1.26.0/1.32.0、cuBLAS cu12 12.6.4.1、whisper.cpp b5907 Windows CUDA 12.4 の SM 収録 | **実測（B）** `results/fatbin_audit_2026-12-16.json` |
| CT2 4.8.1 が cuDNN を参照しないこと（Windows/Linux） | **実測（B）**、ただし実行時の挙動は ? |
| probe / bench ツールの純ロジック | `tests/test_research_nvidia_asr.py`（34件 pass、GPU 不要。ordinal ずれ、識別不能、失敗 run の代表ケースを含む） |
| 実 GPU での compute type 一覧、速度、VRAM、CER、時刻 | **NOT_RUN**（GPU なし） |
| CPU での共通 fixture 比較 | **NOT_RUN**（ローカルに利用条件を確認済みの完全なモデルがなく、新たな取得は承認されていない） |
| PTX JIT の初回遅延とキャッシュ | **NOT_RUN** |

## 9. 次期設計（D1-B / D2 / D3）への最小接続点

- **D1-B（モジュール分離）**: ASR worker を torch/pyannote と別の venv に分ければ、次が可能になる。
  (a) cuBLAS を torch の cu126 固定から切り離して 12.8 以上にする（Blackwell native）。
  (b) ASR 環境から cuDNN 依存を外す（ASR 環境単体で圧縮 wheel 約 660 MiB。製品全体の削減量は依存分離後に判断）。
  (c) CT2 を 4.9.x に上げる。
  いずれも共有 lock の変更なので、別承認とする。
- **D2（並列）**: batch 推論は VRAM を多く使う（上流で int8 2.9 GB → batch 8 で 4.5 GB）。
  pyannote と同じ GPU で並列実行する場合は、VRAM 予算と batch サイズを同時に決める必要がある。
  `bench_fw.py` の `peak_vram_delta_mib` をその入力にする。物理 GPU の割当（#98）は変更しない。
- **D3**: NVIDIA 側に専用の最適化 stage は不要と判断する。`compute_type` と `batch_size` を
  ASR stage の設定値として受け取れれば足りる。
- whisper.cpp CUDA を将来採用する場合は、既存の Vulkan variant と同じく実デバイスの識別行
  （`utteran device ...`）と fail-closed の検証を CUDA にも用意することが前提になる。

## 10. 出典（確認日 2026-12-16）

- CTranslate2: [Quantization](https://opennmt.net/CTranslate2/quantization.html)、[Installation](https://opennmt.net/CTranslate2/installation.html)、
  [CHANGELOG](https://github.com/OpenNMT/CTranslate2/blob/master/CHANGELOG.md)（4.5.0 cuDNN 9、4.6.2 sm120 INT8、4.6.3 cuDNN 任意化、4.9.1 Blackwell）、
  [src/cuda/utils.cc v4.8.1](https://github.com/OpenNMT/CTranslate2/blob/v4.8.1/src/cuda/utils.cc)、
  [prepare_build_environment_linux.sh](https://github.com/OpenNMT/CTranslate2/blob/master/python/tools/prepare_build_environment_linux.sh)、PyPI ctranslate2 4.8.1 / 4.9.3
- faster-whisper: [README](https://github.com/SYSTRAN/faster-whisper)（GPU 要件、ベンチマーク、BatchedInferencePipeline）、requirements（`ctranslate2>=4.0,<5`）、PyPI 1.2.1
- whisper.cpp: [releases](https://github.com/ggml-org/whisper.cpp/releases)（v1.9.6 はソースのみ、nightly b5907 に Windows CUDA 11.8/12.4 のバイナリ）、
  [ggml-cuda CMakeLists](https://github.com/ggml-org/whisper.cpp/blob/master/ggml/src/ggml-cuda/CMakeLists.txt)（既定アーキテクチャ: CUDA<13 で 50/61/70-virtual）
- ONNX Runtime: [CUDA EP requirements](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html)、PyPI onnxruntime-gpu 1.26.0 / 1.32.0
- TensorRT: [Support Matrix 11.5](https://docs.nvidia.com/deeplearning/tensorrt/latest/getting-started/support-matrix.html)（SM 7.5 以上）、
  [TensorRT-RTX 1.5 Support Matrix](https://docs.nvidia.com/deeplearning/tensorrt-rtx/latest/getting-started/support-matrix-1/1.5.html)
- CUDA: [Toolkit Release Notes](https://docs.nvidia.com/cuda/cuda-toolkit-release-notes/index.html)（13.5 U1、ドライバ要件、cuFFT の Maxwell/Pascal/Volta 削除）、
  [Phoronix: R580 が Maxwell/Pascal/Volta 最後のドライバ](https://www.phoronix.com/news/NVIDIA-580-Linux-Driver-Last-HW)
- モデル: [kotoba-whisper-v2.0-faster](https://huggingface.co/kotoba-tech/kotoba-whisper-v2.0-faster)、[kotoba-whisper-v2.0](https://huggingface.co/kotoba-tech/kotoba-whisper-v2.0)
