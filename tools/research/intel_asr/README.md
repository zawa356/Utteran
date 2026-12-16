# R-Intel: Intel ASR経路と日本語timestamp（研究ツールと報告）

[#14 正式指示](https://github.com/zawa356/Utteran/issues/14#issuecomment-7760241654)・親Epic #112の独立研究です。
固定基点 #109 `c57527674e3a6edb8bb2ce641daa86d43a93dba5`（0.1.75、版据置）。製品経路・依存lock・CI・設定は変更していません。
D3-A（#108 pyannote XPU）と#8 native配布の担当ファイルにも触れていません。確認日はすべて2026-12-16です。

表記の区別: **上流対応**（upstreamのコード/文書にある）／**Utteran経路**（現行製品が実際に使う）／**CPU実測**（この研究環境で実行）／**NOT_RUN**（実GPU・NPU未測定）。

## 結論

推奨候補は次の2件です。どちらも製品組込・既定変更は別承認です。

1. **OpenVINO GenAIを2026.4.0以上（現行2026.5.1）へ上げ、#14の日本語word timestamp制限の解除を再評価する。**
   上流PR [openvino.genai#4131](https://github.com/openvinotoolkit/openvino.genai/pull/4131)（2026-07-17、2026.4.0で初出）で、ja/zh/th/lo/my/yueはUnicode単位で分割されるようになりました。
   Utteranのlockは2026.2.1で、この修正の前です。CPU実測では同じ日本語fixtureで、2026.2.1は2語（最大103文字、21秒）、2026.5.1は110語（最大4文字、0.58秒）でした。
   #14の再評価トリガー1「Unicode境界を考慮したword splitがupstreamに入る」は上流で満たされています。
   解除の前に、GPU/NPU、180/900秒、話者分離との組合せ、記号のみの語（後述）の扱いを確認する必要があります。
2. **whisper.cppのDTWとFlash Attentionの扱いを見直す（Vulkan/OpenVINO+Vulkan経路）。**
   Utteranはword timestamp時に`--dtw <preset> --no-flash-attn`を付けますが、製品の語変換（`tokens_to_words`）はtokenの`offsets`を優先し、DTW値は`offsets`が無いときの代替にしか使いません。
   このfixtureでは、DTWの有無で製品変換後の語時刻は完全に一致しました（v1.9.2・master、tiny・base）。一方、FAを切ることでCPUのASR時間はv1.9.2で8.16秒対5.29秒（FA有・DTW無）でした。
   DTWを本当に使うなら上流PR [#3704](https://github.com/ggml-org/whisper.cpp/pull/3704)（未マージ）でencoderのFAを維持でき、DTW出力はビット単位で同一でした。
   実GPUでのFA有無の差（#108の仮説）はNOT_RUNで、次の実機測定の最優先項目です。

保留・不採用:

- **whisper.cpp SYCL/oneAPI: 保留。** ggml SYCL backendはWindows 11・Arc A/B・Lunar Lake/Arrow Lake内蔵GPUを支援対象にしています（llama.cpp `docs/backend/SYCL.md`）。ただしwhisper.cppの`README_sycl.md`は2025-05から更新がなくWindowsを「Ongoing」としており、whisper.cppのCI/releaseにWindows SYCLはありません。
  icx/oneAPIでのビルドとSYCL runtime DLLの同梱、初回JIT、配布サイズの負担が大きいため、Arc実機でVulkanとの差が確認されるまで採用しません。
- **ggml-openvino backend（`GGML_OPENVINO`）: 保留。** LLM中心に開発中で、whisperでの対応は部分的です（[#3997](https://github.com/ggml-org/whisper.cpp/pull/3997)のcross-attention scaling回避のみ）。現行の`WHISPER_OPENVINO`（encoderのみ）とは別物です。
- **whisper.cpp masterへの即時追従: 不採用（v1.9.6は可）。** Utteranの4つのsource patchはv1.9.6ではすべて適用できました。masterでは#4170でtoken JSONが変わり、`_patch_whisper_cpp_token_json`のanchorが一致しません（`check_native_patches.py`で確認）。
  さらにmasterの`t_dtw`はtokenの終了時刻（`t_dtw_start`が開始）に意味が変わり、整数化されています（#4217）。製品の変換器は`t_dtw`を開始時刻として扱うため、追従時は変換器の修正が要ります。
- **ONNX Runtime/OpenVINO EP: 調査対象外。** GenAIが同じOpenVINO runtimeでword timestampを直接返すため、比較の必要がありませんでした。
- **NPU: 成立性のみ。** GenAI 2026.5で`StaticWhisperPipeline`は非推奨化され（openvino.genai#4795）、NPUのword timestamp経路はコード上存在します。製品の既存記録（初回約306秒・cache約2.06 GiB）を超える情報はなく、NOT_RUNです。

## 主要所見と根拠

### F1. OpenVINO GenAIの日本語word timestamp（#14）

- 上流: `src/cpp/src/whisper/word_level_timestamps.cpp`の`split_to_word_tokens`が`sot_result.language`を見てUnicode分割へ切り替えます。言語自動検出（`--language auto`）でも検出言語が使われ、CPU実測でも`ja`検出・110語でした。
- 追加修正: 置換文字のUTF-8化（#4259、2026.5.0）、lone timestampでの無限ループ修正（#4975、2026.5.1後のmaster）。
- 新しい注意点: 2026.5.1は句読点「。」や空白「 」を独立した語として返します（baseで9語）。製品の`degraded_word_statistics`は問題にしませんが、話者割当で記号のみの語に話者が付く可能性があります。採用時は直前の語へ結合する薄い処理が要ります。
- 製品の現状: `utteran_contracts.engines.NON_SPACE_LANGUAGES`とGenAIの`non_space_word_timestamps=False`で、非スペース言語＋話者分離を拒否しています。PyPIのwheel（Apache-2.0、win_amd64あり）は製品の依存範囲`>=2026.1,<2027`の中にあり、lock更新だけで試せます（lock変更は別承認）。

### F2. Utteranのwhisper.cpp経路でのDTWとFA

- `src/utteran/asr/whisper_cpp.py`の`_build_command`: `options.word_timestamps`かつDTW presetがあると`--dtw`と`--no-flash-attn`を付けます。
- `src/utteran/asr/whisper_cpp_words.py`の`_token_time_in_segment`: `offsets`（whisper.cppの非DTW token timestamp）が区間内にあればそれを使い、DTWは使いません。`-ojf`では`token_timestamps`が常に有効なので`offsets`は通常存在します。
- CPU実測（base、5回中央値）: v1.9.2のDTW+FA無は8.16秒、FA有（DTW無）は5.29秒です。製品変換後の語はDTW有無で一致しました。VAD有効時（製品はoriginal timeline用patchあり）と長尺はNOT_RUNです。
- 生のDTW時刻（`--converter raw`）は句読点を独立語にし、休止境界誤差は平均0.093秒でした（offsets由来は0.067秒）。このfixtureでは、DTWがoffsetsより良いという根拠は得られませんでした。

### F3. 上流PR #3704（DTWとencoder FAの両立）

- 未マージ（2026-03-11作成）。関連issue #3662は「#3704で解決」としてcloseされています。masterに`git apply --3way`できれいに適用できました。
- CPU実測: master+#3704のDTW+FAは、master DTW+FA無と比べDTW時刻が110語すべてで同一、ASRは4.04秒→3.24秒でした。
- 未マージpatchを製品に入れると恒久fork相当になるため、指示書に従い採用しません。マージされるか、FA無効化の必要自体が無いと実機で分かるまで追跡します。

### F4. whisper.cppの版

- 最新release v1.9.6（2026-11-18）。master（c331e9ca、2026-12-11）はv1.9.6から305 commit先です。
- v1.9.6までに入った関連修正: encoderとcross-attentionで、FAがpadding K/Vを参照していた問題の修正（#4127）、DTW median filterの短区間assert回避（#4096）、OpenVINO変換スクリプトの修正（#4003）、区間終端を音声長で丸める修正（#4137）。masterのみ: DTW開始時刻とVAD時刻の対応付け（#4170）、DTW時刻の整数出力（#4217）。
- CPUではencode（FA無）が4.29秒（v1.9.2）→1.56秒（master）でした。ggmlのCPU最適化によるもので、GPUへの波及は不明です。

### F5. Intel GPU runtimeの対応表

| 経路 | OS | Intel GPU | Utteran経路 | word timestamp | 主な制約 | 状態 |
|---|---|---|---|---|---|---|
| whisper.cpp Vulkan | Win/Linux | Arc dGPU・内蔵Arc（Vulkan 1.2+ driver） | 採用済（v1.9.2自前build） | token offsets（DTWは代替） | DTW時FA無効、device 0固定 | 実GPU NOT_RUN |
| whisper.cpp OpenVINO encoder＋Vulkan | Win/Linux | 同上 | 採用済 | 同上 | encoder IR変換が必要、READMEはOV 2026.3推奨 | 実GPU NOT_RUN |
| whisper.cpp OpenVINO encoder＋CPU | Win/Linux | 同上 | 採用済 | 同上 | decoderはCPU | 実GPU NOT_RUN |
| whisper.cpp SYCL | Linux（Ubuntu CI）、Windowsはggml側のみ記載 | Arc A/B、内蔵Arc（MTL/ARL/LNL） | 無し | whisper.cppと同じ | oneAPI/icx、runtime同梱、JIT | 保留 |
| ggml-openvino | Win/Linux | CPU/GPU/NPU | 無し | 不明 | whisperは部分対応 | 保留 |
| OpenVINO GenAI 2026.2.1 | Win/Linux | CPU/GPU/NPU | 採用済（lock） | 日本語は融合 | #14で非スペース言語＋話者分離を拒否 | CPUで再現 |
| OpenVINO GenAI 2026.5.1 | Win/Linux | CPU/GPU/NPU | 無し | 日本語は文字単位 | 記号のみの語が出る | CPU実測済、GPU/NPU NOT_RUN |

Intel Arc 140Tなど共有GPUメモリの機種では、表示上の共有メモリ（例: 約32 GB）は固定確保ではありません。測定時は、使用量（タスクマネージャーの「共有GPUメモリ」とOpenVINOの`GPU_MEMORY_STATISTICS`）、モデル同時常駐の可否、帯域・電力を分けて記録してください。

## CPU実測（2026-12-16）

環境: クラウドのIntel Xeon 2.30 GHz、4 vCPU、Linux、GPUなし。fixtureは`tests/fixtures/benchmark/japanese_reference.wav`（合成日本語、25.8秒、5文）です。
モデル: GGML `ggml-base.bin`（sha256 `60ed5bc3…2efe`）、OpenVINO `OpenVINO/whisper-base-fp16-ov`（rev `84fbe975`）。どちらも一時領域に取得し、コミットしていません。
whisper.cppはbeam 5、4 threadsで5回の中央値です（`ASR s`はprocess wall時間からload時間を引いた値）。GenAIは`generate()`初回の値です（greedy、2回目以降は約0.9秒）。

| run | CER | words | chars/word | max chars | symbol-only | fused≥30 | max word s | bridging pause | pause edge err s | load s | ASR s |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A whisper.cpp v1.9.2 DTW+FA無（現行製品相当） | 0.033 | 122 | 1 | 1 | 0 | 0 | 1.31 | 0 | 0.067 | 0.11 | 8.161 |
| B v1.9.2 FA有・DTW無 | 0.016 | 122 | 1 | 1 | 0 | 0 | 1.31 | 0 | 0.115 | 0.121 | 5.286 |
| C master DTW+FA無 | 0.033 | 122 | 1 | 1 | 0 | 0 | 1.31 | 0 | 0.067 | 0.104 | 4.038 |
| C2 同上、生DTW時刻 | 0.033 | 110 | 1.208 | 4 | 9 | 0 | 1.06 | 0 | 0.093 | 0.16 | 4.084 |
| D master FA有・DTW無 | 0.033 | 122 | 1 | 1 | 0 | 0 | 1.31 | 0 | 0.067 | 0.098 | 3.36 |
| E master+#3704 DTW+FA | 0.033 | 122 | 1 | 1 | 0 | 0 | 1.31 | 0 | 0.067 | 0.108 | 3.239 |
| E2 同上、生DTW時刻 | 0.033 | 110 | 1.208 | 4 | 9 | 0 | 1.06 | 0 | 0.093 | 0.129 | 3.046 |
| G GenAI 2026.2.1 CPU | 0.016 | 2 | 61 | 103 | 0 | 1 | 21 | 6 | 7.061 | 0.467 | 0.932 |
| G GenAI 2026.5.1 CPU | 0.016 | 110 | 1.208 | 4 | 9 | 0 | 0.58 | 0 | 0.074 | 0.726 | 1.222 |

列の意味: `bridging pause`は文中の休止（`detect_pauses`で音声から検出した8区間）をまたぐ語の数で、話者交代がそこにあれば1人に割り当てられない語です。`pause edge err`は休止の端から最も近い語端までの平均距離です。
whisper.cppとGenAIは復号条件（beam/greedy、temperature fallback）とプロセス構成が違うため、速度は同列に比較できません。同一runtime内の比較だけを根拠にしています。
生データ: [results/2026-12-16-cpu/](results/2026-12-16-cpu/)。

NOT_RUN: Arc 140T/Arc dGPUでのVulkan・OpenVINO GPU・SYCL・GenAI GPU、NPU、VAD有効時、180/900秒、英語の回帰、複数話者の実音声（#13のfixture待ち）、peak memory、実device identity。

## 再現手順

研究用依存は製品venvと分けます。リポジトリrootで実行します。

```bash
# 1) OpenVINO GenAI（版ごとに別venv）
uv venv /tmp/venv-ov25 -p 3.12
VIRTUAL_ENV=/tmp/venv-ov25 uv pip install "openvino-genai==2026.5.1.0"
/tmp/venv-ov25/bin/python -I tools/research/intel_asr/run_openvino_genai.py \
  --model-dir <whisper-base-fp16-ov> --device CPU --language ja --repeat 4 \
  --audio tests/fixtures/benchmark/japanese_reference.wav --out out/genai-2026.5-cpu.json
#   Arc: --device GPU（複数GPUはGPU.0/GPU.1）、NPU: --device NPU。--cache-dirでcompile cacheを分離。

# 2) whisper.cpp（専用worktreeで。--with-pr3704はcheckoutを書き換えます）
uv run python tools/research/intel_asr/build_whisper_cpp.py --source <wcpp> --variant vulkan
uv run python tools/research/intel_asr/run_whisper_cpp.py --cli <wcpp>/build-vulkan/bin/whisper-cli \
  --model <ggml-base.bin> --dtw base --flash-attn off --repeat 5 --label v1.9.2-vulkan \
  --audio tests/fixtures/benchmark/japanese_reference.wav --out out/wcpp-vulkan-dtw-nofa.json
#   同じbuildで --flash-attn on（--dtwなし）も測り、FA有無の差を取ります。
#   OpenVINO encoder: --variant openvino でbuildし、runに `-- -oved GPU` を付けます。
#   Windowsでは<wcpp>\build-vulkan\bin\Release\whisper-cli.exe になります。

# 3) 比較表（--turns で話者交代の参照を与えると straddling turn 列が出ます）
uv run python tools/research/intel_asr/compare.py out/*.json \
  --audio tests/fixtures/benchmark/japanese_reference.wav \
  --reference tests/fixtures/benchmark/japanese_reference.txt --json out/summary.json

# 4) 上流版へのpatch適用可否
uv run python tools/research/intel_asr/check_native_patches.py <wcpp-v1.9.6> <wcpp-master>
```

実GPUで測る際は、runごとの`environment`（GenAIの`available_devices`、whisper.cppの`diagnostic_lines`）で実deviceを確認し、CPUへ落ちた結果をGPUとして扱わないでください。

## D1-B/D2/D3への最小接続点

- **D3（#108）**: 実機測定では、上の手順2でVulkanとOpenVINO+Vulkanについて「DTW+FA無」と「FA有」の差を取るのが最小です。差が大きければ、製品のFA無効化を見直す根拠になります。
- **D1-B（#99）**: ASR stage出力の語は、backendに関係なく`{start,end,text}`へ正規化され、`word_timing.py`で評価できます。GenAIの記号のみの語の結合は、adapter内で閉じた処理にできます。
- **D2（#98）**: 共有GPUメモリでの同時常駐は、GenAIの`CACHE_DIR`分離とpeak memory記録が前提です。今回はNOT_RUNです。
- **#14の解除判断**: GenAI 2026.5.xで、日英の同一fixture、180/900秒、CPU/GPU/NPU、話者分離との組合せを`compare.py --turns`で測ってください。

## ファイル

- `word_timing.py`: 正規化結果の読込と指標（粒度、単調性、休止検出、話者割当可能性、CER）。標準ライブラリのみ。
- `run_openvino_genai.py`: GenAI WhisperPipelineのrunner（Utteranのimport不要）。
- `run_whisper_cpp.py`: whisper-cliのrunner。v1.9.xとmasterのJSON両方に対応します。
- `build_whisper_cpp.py`: cpu/vulkan/sycl/openvino buildと、PR #3704の適用（`--dry-run`可）。この環境で実行確認したのは`--variant cpu --with-pr3704`だけです（glslc/icx/OpenVINO SDKが無いため、他のvariantはコマンド生成のみ）。
- `check_native_patches.py`: Utteranのsource patchを一時コピーへ適用して検査します。
- `tests/test_research_intel_asr.py`: 合成データでの単体テスト（モデル・GPU不要）。

## 参照（確認日 2026-12-16）

- whisper.cpp: https://github.com/ggml-org/whisper.cpp （v1.9.6、master c331e9ca）、`README_sycl.md`（最終更新2025-05-27）、PR #3704、issue #3662、PR #4170、#4217、#4127、#4096、#3997
- ggml SYCL: https://github.com/ggml-org/llama.cpp/blob/master/docs/backend/SYCL.md
- OpenVINO GenAI: https://github.com/openvinotoolkit/openvino.genai （2026.5.1.0、PR #4131、#4259、#4975、#4795）、https://docs.openvino.ai/
- モデル: https://huggingface.co/OpenVINO/whisper-base-fp16-ov （Apache-2.0）、https://huggingface.co/ggerganov/whisper.cpp （MIT）
