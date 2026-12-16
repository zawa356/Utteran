# R-Intel: Intel ASR経路と日本語timestamp — 研究PoC (#14)

研究専用です。製品コード、公開API、DB、GUI、Setup、依存lock、版、既存CIは変更していません。
固定基点は #109 `c57527674e3a6edb8bb2ce641daa86d43a93dba5`（0.1.75）、確認日は2026-12-16です。
D3-A（#108、pyannote XPU）と #8（native配布）の担当ファイルには触れていません。

この文書では、次の4つの状態を区別して書きます。

- **上流**: 上流のrepository、release、公式文書で確認できたこと
- **CPU実測**: このクラウド環境（GPUなし、4 vCPU）で実際に実行したこと
- **Utteran**: 現在の製品経路のコードから読み取れること
- **NOT_RUN**: 実行していないこと。性能や動作の主張には使いません

## 1. 結論（推奨候補）

### 推奨1: OpenVINO GenAIを2026.4以降に更新し、日本語word timestampを再評価する

- **上流**: GenAIは [#4131](https://github.com/openvinotoolkit/openvino.genai/pull/4131)（2026-07-17 merge）で、ja/zh/th/lo/my/yueのwordをUnicode単位で分割するようになりました。この変更は2026.4.0.0以降のtagに含まれ、2026.3.1.0には含まれません。Issue #14の再評価トリガー「Unicode境界を考慮したword split」は、上流では満たされています。
- **Utteran**: uv.lockのGenAIは `2026.2.1.0` で、この修正より前の版です。製品は `utteran_contracts/engines.py` の `non_space_word_timestamps=False`（openvino-genai）によって、非スペース言語と話者分離の組み合わせを拒否しています。
- **CPU実測**（日本語fixture 25.8秒、fp16 IR、CPU）:

  | GenAI | model | word数 | 平均文字数/word | 最大文字数/word | 最大word長 | 単調性 | 交代1.5秒の合成話者境界をまたぐword | CER |
  |---|---|---:|---:|---:|---:|---|---:|---:|
  | 2026.2.1 | tiny | 1 | 122 | 122 | 25.8 s | ✓ | 100% | 0.115 |
  | 2026.2.1 | base | 2 | 61 | 103 | 21.0 s | ✓ | 100% | 0.016 |
  | 2026.5.1 | tiny | 104 | 1.20 | 4 | 1.00 s | ✓ | 13% | 0.115 |
  | 2026.5.1 | base | 101 | 1.21 | 4 | 0.58 s | ✓ | 13% | 0.016 |

  #14に記録された「約25秒・100文字超が1 wordへ融合する」現象は2026.2.1で再現し、2026.5.1では解消しました。英語（jfk.wav）はword数・最大長ともに両版で同一で、退行は見られませんでした。CPUのRTFは2026.5.1のほうがやや良い結果でした（base 0.100→0.066）。ただし1回の測定なので、目安にとどめてください。
- **残る確認**: Intel GPU/NPU上の同じ比較（NOT_RUN）、実会話でのDER/話者境界の品質（NOT_RUN）、NPUのcompiled cache容量（NOT_RUN）。
- **上流コードで気づいた点（未検証）**: `split_tokens_on_unicode` は `std::string(1, char) == "\xEF\xBF\xBD"` という比較をしています。1バイトと3バイトを比べているため、常に偽になります。さらに置換文字がない場合も、`decoded.find()` の結果（npos）で添字を計算しています。不正なUTF-8 byte列が出力に含まれると、以降のtokenが1 wordへ融合する可能性があります。製品側の `degraded_word_statistics` による検出は、解除後も残すべきです。

### 推奨2: whisper.cpp（Vulkan / OpenVINO encoder）は継続し、v1.9.6以降への更新と「word timestamp時のDTW＋FA無効化」の見直しを行う

- **Utteran**: word timestampを要求すると（既定の `auto` では話者分離が有効なとき）、`--dtw <preset> --no-flash-attn` が付きます（`asr/whisper_cpp.py`）。一方、`whisper_cpp_words.tokens_to_words` はtokenの `offsets`（t0/t1。#109のpatchにより元音声の時間軸）を優先し、DTW時刻はoffsetsが区間外のときにしか使いません。
- **CPU実測**: v1.9.2（Utteran patch適用）、v1.9.6（patch適用）、master × tiny/baseの6条件すべてで、`--dtw`の有無にかかわらず製品変換後のword列は**完全に一致**しました。DTWの時刻を実際に使った場合（offsetsを除去して変換）は平均約0.21秒ずれ、baseでは最大7.4秒のwordが生じました。つまり現状のDTWは、製品出力の時刻に影響しないまま、Flash Attentionを止めるコストだけを生んでいます。
  - コスト（CPU、base、3回の中央値）: v1.9.2はFA 4.9秒に対しDTW 7.9秒（1.6倍）、v1.9.6はFA 2.9秒に対しDTW 3.6秒（1.2倍）でした。peak RSSは+120〜150MB増えました。
  - **上流**: Intel向けのVulkan Flash Attention kernel（Xe-LPG Plus/Xe2/Xe3 split-k: [llama.cpp#24406](https://github.com/ggml-org/llama.cpp/pull/24406)、2026-09。prefill: llama.cpp#29357、2026-11）はv1.9.5/v1.9.6に含まれ、v1.9.2には含まれません。`xe_fa_support` はIntelのXe2、またはUMAのXe1（Arc 140TのようなiGPU）で有効になります。Arc上で話者分離を行う経路では、現状これらのkernelが使われていない可能性が高いです（#108のASR側の仮説の1つ。実機NOT_RUN）。
- **CPU実測（版差）**: base・FAで、master/v1.9.6はv1.9.2より約1.6倍速くなりました。未patchのv1.9.2でも同じ傾向だったため、差はUtteranのpatchではなく上流ggmlの改善によるものです。
- **Utteran patchの互換性**: Utteranの4つのpatch（token JSON、private CLI、routes、build layout）は**v1.9.6にそのまま適用でき**、CPUとVulkan（Mesa llvmpipe、機能確認のみ）でビルド・実行・JSON変換まで通りました。masterでは、#4170がCLIのJSON出力を変更したため、token JSON patchのアンカーが一致しません。
- **上流（master、未リリース）**: [#4170](https://github.com/ggml-org/whisper.cpp/pull/4170) により `t_dtw_start` と、VAD使用時に元音声へ写像したDTW時刻のAPIが追加されました。DTWとFAの併用は今もlibrary側で無効化されます（`dtw_token_timestamps is not supported with flash_attn`。v1.9.2/v1.9.6/masterで警告を確認）。
- **上流（未マージPR）**: [#3704](https://github.com/ggml-org/whisper.cpp/pull/3704)（2026-03-11作成、2026-12-16時点でmasterに未取込み。関連issue #3662）は、DTWを有効にしたままencoder側のFAを維持する変更です（`src/whisper.cpp`の+11/−4行）。並行して行われた検証（#122、master＋#3704、CPU、base）では、DTW時刻は全語で同一で、ASR時間は4.04秒から3.24秒に短縮されました。未マージのpatchを製品に入れると恒久forkに相当するため、指示書に従い採用せず、追跡のみとします。
- **次の判断材料**（実装は別承認）: (a) word timestampでもDTWを外してFAを維持する（出力不変はCPUで確認済み、Arc実機で速度を測る）。(b) 次のreleaseで#4170を取り込み、DTW時刻を実際に使う（品質評価が必要。#3704がマージされればFAとの両立も可能）。どちらもfixed upstream版の更新と、#8配布資産の再作成が前提です。

### 保留・不採用

| 候補 | 判定 | 理由 |
|---|---|---|
| whisper.cpp SYCL / oneAPI | 保留 | ggml-syclは活発に開発されています（ARL-HのXMX経路もあり）。ただしwhisper.cppの [README_sycl.md](https://github.com/ggml-org/whisper.cpp/blob/master/README_sycl.md) は最終更新が2025-05で、Windowsは「Ongoing」、旧オプション名（`WHISPER_SYCL`は`GGML_SYCL`への非推奨alias）のままです。whisper.cppのCIはLinuxのビルドのみで、Windows用SYCLバイナリの配布はありません。icx/oneAPI toolchainとruntime DLLの同梱が必要で、#8の配布サイズとライセンスへの影響が大きいです。Vulkanの最新版（Intel FA kernel入り）と実機で比べ、明確な優位がある場合に限って再検討します。NOT_RUN（このコンテナにはoneAPIもGPUもありません） |
| ggml OpenVINO backend（`GGML_OPENVINO`、2026-03追加） | 保留 | LLM向けの開発が中心で、whisperのgraph（conv/im2col/FA）がどこまで対応しているかは不明です。現行のWHISPER_OPENVINO（encoderのみ）とは別物です |
| whisper.cpp OpenVINO encoder（現行の `openvino` / `openvino_vulkan`） | 継続 | 製品経路はすでに存在します。encoderのみなのでdecoderとDTWの問題は上と同じです |
| ONNX Runtime + OpenVINO EP | 不採用（現時点） | word timestamp（cross-attentionの取得とDTW）を自前で実装する必要があり、GenAIで代替できます |
| NPU（GenAI `STATIC_PIPELINE`） | 成立性のみ | 上流のコードではstatic pipelineもword timestampを処理します（`pipeline_static.cpp`）。実機NOT_RUN |

## 2. 対応表（2026-12-16時点）

| 経路 | OS | Intel GPU | 上流の状態 | Utteranの状態 | 日本語word timestamp | 制限・備考 |
|---|---|---|---|---|---|---|
| whisper.cpp Vulkan | Win/Linux | Arc dGPU、Xe-LPG(+) / Xe2 iGPU | v1.9.6でIntel FA kernelあり | v1.9.2で組込済 | ○（token offsets、CJKは1文字単位） | word要求時はFA無効。ggmlは常に `--device 0` |
| whisper.cpp OpenVINO encoder + Vulkan decoder | Win | 同上 | 継続 | 組込済 | ○ | encoder IRの変換が必要 |
| whisper.cpp SYCL | Linux（公式）、Windows（llama.cpp側の文書では対応） | Arc / MTL / ARL / LNL（llama.cppで検証） | whisper側の文書は古い | 未組込 | ○（共通CLIのJSON） | oneAPI runtimeの配布が必要 |
| OpenVINO GenAI 2026.2.1 | Win/Linux | CPU/GPU/NPU | — | 組込済（lock） | ✕（1 wordへ融合） | 非スペース言語×話者分離は拒否中 |
| OpenVINO GenAI ≥2026.4（検証は2026.5.1） | Win/Linux | CPU/GPU/NPU | Unicode分割に対応 | 未更新 | ○（CPU実測、平均1.2文字/word） | GPU/NPUは未実測。上記の上流コード懸念あり |

Arc 140T（Arrow Lake-H、Xe-LPG Plus、XMXあり）の共有メモリについて: iGPUはsystem RAMを共有します（UMA）。表示される約32GBは確保済みのVRAMではありません。whisperのモデルはlarge-v3-turboでも数GB以内なので、容量より帯域と電力が律速になると見ています（仮説、NOT_RUN）。ggml-vulkanはUMAを検出してFAのtile設定を変えます。`GGML_VK_PREFER_HOST_MEMORY` などの切替は比較対象の候補です。

## 3. PoCファイル

| ファイル | 内容 |
|---|---|
| `whisper_cpp_probe.py` | 任意のwhisper-cli（CPU/Vulkan/SYCL/OpenVINO）を `fa` / `nofa` / `dtw` / `dtw_fa` で実行します。wall time（中央値）、`whisper_print_timings`、peak RSS（POSIX）、FA/DTWの実効状態を記録し、製品の変換関数と「DTW時刻のみ」の両方でwordを作ります。反復ごとに別の出力先を使います。すべての反復が終了コード0で、かつ新しい正しいJSONを書いたときだけ `valid: true` になり、それ以外は比較値をnullにして非0で終了します。実行deviceは `execution_evidence`（stderrに出たbackend名やVulkan device 0の名前、OpenVINO encoderの読込）で示し、証明できない場合は `unknown` です |
| `genai_probe.py` | 製品と同じ引数でOpenVINO GenAI WhisperPipelineを実行し、words/chunks・時間を記録します。`device_requested` は指定値、`devices_enumerated` は利用可能deviceの列挙で、どちらも実行deviceの証明ではありません。GenAIは実行deviceの証拠を出さないため、`device_executed` は常に `unknown` です。例外が起きたときは結果を書かずに非0で終了します。隔離したvenvで `python -I` で実行します |
| `timestamp_metrics.py` | word粒度、単調性、重なり、長wordの数、CER、話者境界をまたぐwordの割合（`--turns` または合成の交代 `--alternate-every`）を計算します。`valid: true` でない結果は指標を出さずに一覧だけ示し、非0で終了します。本文は出力しません |
| `results/cpu-2026-12-16.json` | 今回の実測のcontent-freeな集計です（本文やword文字列は含みません）。`label` は実行者が付けた名前で、実行deviceの証拠ではありません（今回の実行deviceは未記録のためunknown）。初版のprobeで測ったため、反復ごとの終了コードは検証していません（注記を参照、再計測はしていません） |

**取り扱い**: probeが書くJSON（`whispercpp-*.json`、`genai-*.json`）には認識本文とword文字列が入ります。ローカル専用とし、commitや共有はしないでください。共有するのは `timestamp_metrics.py` の集計（content-free）だけです。
| `tests/test_research_intel_asr.py` | モデル・GPU不要のunit test |

## 4. 再現手順

```bash
# 0) モデル（作業用の一時領域にのみ置く。commitしない）
mkdir -p /tmp/models && cd /tmp/models
curl -LO https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin      # MIT
# OpenVINO IR: https://huggingface.co/OpenVINO/whisper-base-fp16-ov の全ファイルを ov-base/ へ（Apache-2.0）

# 1) whisper.cpp（Utteranのpatchを当てる場合）
git clone --branch v1.9.6 https://github.com/ggml-org/whisper.cpp /tmp/w196
uv run python -c "from pathlib import Path; from utteran import native as n; s=Path('/tmp/w196'); \
  [f(s) for f in (n._patch_whisper_cpp_token_json, n._patch_whisper_cpp_private_cli, \
  n._patch_whisper_cpp_routes, n._patch_whisper_cpp_build_layout)]"
cmake -S /tmp/w196 -B /tmp/w196/build -DCMAKE_BUILD_TYPE=Release            # Vulkan: -DGGML_VULKAN=ON
cmake --build /tmp/w196/build -j --target whisper-cli                       # SYCL: README_sycl / llama.cpp SYCL.md を参照
uv run python tools/research/intel_asr/whisper_cpp_probe.py --cli /tmp/w196/build/bin/whisper-cli \
  --model /tmp/models/ggml-base.bin --dtw base --audio tests/fixtures/benchmark/japanese_reference.wav \
  --label cpu-v1.9.6 --out-dir /tmp/res            # GPU: --label vulkan-v1.9.6 -- --device 0

# 2) OpenVINO GenAI（版ごとに隔離したvenv）
uv venv -p 3.12 /tmp/ovg && VIRTUAL_ENV=/tmp/ovg uv pip install openvino-genai==2026.5.1.0
/tmp/ovg/bin/python -I tools/research/intel_asr/genai_probe.py --model /tmp/models/ov-base \
  --audio tests/fixtures/benchmark/japanese_reference.wav --device CPU --language ja \
  --out /tmp/res/genai-2026.5.1-base.json          # GPU / NPU も --device で指定

# 3) 集計
uv run python tools/research/intel_asr/timestamp_metrics.py \
  --reference tests/fixtures/benchmark/japanese_reference.txt --alternate-every 1.5 /tmp/res/*.json
# 実際の話者境界: --turns tests/fixtures/diarization_quality/meeting_ground_truth.json（ただしmeeting.wavは音声ではないためASRには使えない）
```

Windows（Arc 140T）で実機確認するときの追加手順:
`vulkaninfo --summary` と、whisper-cliのstderrに出る `ggml_vulkan: 0 = ... | uma: 1 | ... | matrix cores: ...` を記録し、Intel FAが選ばれたかどうかを `GGML_VK_PERF_LOGGER=1` で確認します。
SYCLは `sycl-ls`、`GGML_SYCL_DEVICE`、`test-backend-ops -b SYCL0 -o FLASH_ATTN_EXT` で、FA/CONV/IM2COLの対応を先に確かめます。
実行deviceの表記は次のとおり揃えます。`label` と `device_requested` は指定値、`devices_enumerated` は列挙、`execution_evidence` はwhisper.cppのstderrが示した実行の証拠です。GenAIの実行deviceはこのPoCでは証明できないため `unknown` とし、必要ならIntel GPU使用率など外部の観測を別に記録します。
peak memoryはWindowsでは取得できない（`null`）ため、Task ManagerのGPU共有メモリ表示かPresentMon等で別途記録してください。
#13の長尺fixtureに切り替えるときは、`--audio` と一緒に `--reference`（正解文）と `--turns`（話者timeline）も同じfixtureのものへ差し替えます。音声だけを差し替えて、別のfixtureの正解文や話者timelineと比べてはいけません。

## 5. NOT_RUN（未実行）

- Intel GPU（Arc 140T、Arc dGPU）とNPUの実機での速度・peak memory・device identity。このコンテナにGPUはありません。CPUの結果をGPUの代わりにはしていません
- SYCL/oneAPIのビルドと実行
- GenAI ≥2026.4のGPU/NPUでのword timestamp
- 実会話の長尺音声でのDER/CER、180/900秒の性能（#13のfixture待ち）
- v1.9.6＋FA維持（DTWなし）での、話者分離を含む製品経路全体の比較

## 6. D1-B / D2 / D3 への最小接続点（どれも別承認）

- D3/#108: Arc実機で `whisper_cpp_probe.py` を `fa` と `dtw` で比べると、ASR側のFA無効化コストを直接測れます。pyannote側（D3-A）とは独立に実行できます。
- D1-B: ASR stageの契約に「word timestampの時刻ソース（token offsets / DTW）」と「FA状態」を診断値として持たせると、比較が容易になります。
- D2: ASRとdiarizationを並列にする場合、iGPUのUMA帯域を両方で奪い合います。両方を同時に走らせたときの `infer_s` を、単独実行と比較してください。
- GenAI更新: lockの更新（2026.4以降）、`engines.py` の `non_space_word_timestamps` を版で条件付けること、#14の評価項目（GPU/NPU、DER）を満たすことの3点が前提です。

## 出典（確認日 2026-12-16）

- whisper.cpp: tags v1.9.2–v1.9.6（v1.9.6 = 2026-11-23）、master `c331e9ca30b539cb5104150cabd654b6d6cd011c`（2026-12-11）。[#3704](https://github.com/ggml-org/whisper.cpp/pull/3704)（未マージ）。[README_sycl.md](https://github.com/ggml-org/whisper.cpp/blob/master/README_sycl.md)、[#4170](https://github.com/ggml-org/whisper.cpp/pull/4170)、[#4127](https://github.com/ggml-org/whisper.cpp/pull/4127)（FAのpadding修正、v1.9.6に含まれる）
- llama.cpp [docs/backend/SYCL.md](https://github.com/ggml-org/llama.cpp/blob/master/docs/backend/SYCL.md)（Windows対応、built-in Arc（MTL/ARL/LNL）の検証、`GGML_SYCL_SUPPORT_XMX`）
- OpenVINO GenAI: tags 2026.2.1.0 / 2026.4.0.0 / 2026.5.1.0、[#4131](https://github.com/openvinotoolkit/openvino.genai/pull/4131)、`src/cpp/src/whisper/word_level_timestamps.cpp`、[WhisperPipeline API](https://docs.openvino.ai/2026/api/genai_api/_autosummary/openvino_genai.WhisperPipeline.html)
- Arc 140T（Xe-LPG Plus、XMX）: [Notebookcheck](https://www.notebookcheck.net/Intel-Arc-Graphics-140T-analysis-Arrow-Lake-H-iGPU-gains-frame-generation-support.960242.0.html)
- モデル: ggml-tiny/base（MIT、[ggerganov/whisper.cpp](https://huggingface.co/ggerganov/whisper.cpp)）、OpenVINO/whisper-{tiny,base}-fp16-ov（Apache-2.0）。取得はオーナーの承認済みで、repositoryには含めません
