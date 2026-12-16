# R-AMD: AMD GPU向けASR・Windows/Linux適合研究（#114）

研究専用です。製品コード、Setup、依存lock、版（0.1.75）、既存CIは変更していません。
固定基点は #109 `c57527674e3a6edb8bb2ce641daa86d43a93dba5`、確認日は2026-12-16です。
この環境にAMD GPUはありません。**実GPUの性能・動作はすべてNOT_RUN**です。CPUとソフトウェアVulkan（Mesa llvmpipe）の結果をGPU性能の代わりにはしていません。

ラベルの意味は次のとおりです。

- 【上流】上流の公式文書・ソースで確認したこと
- 【Utteran】c575276のコードで確認したこと
- 【CPU実測】このクラウド環境（Xeon 2.3GHz 4コア、GPUなし）で実行したこと
- 【未確認】推測、または確認できなかったこと

## 1. 結論

| 区分 | 候補 | 判断 |
|---|---|---|
| 推奨1 | whisper.cpp Vulkan（既存経路の継続） | 採用継続。ただし現状の判定はRyzen iGPU＋Radeon dGPU構成を拒否する。D系で機器同定を改善する価値が最も高い |
| 推奨2（保留） | faster-whisper＋CTranslate2 ROCm | 上流がv4.7.0（2026-02）でROCm/HIPに対応した。PyPIにROCm wheelはなく、Utteranは4.8.1（PyPI）に固定している。Linux（RDNA2/3）の次候補として実機検証待ち |
| 不採用 | whisper.cpp HIP/ROCm | 速度の上積みが小さく（公開値でVulkan比 約10%）、gfx別ビルドとROCm runtime同梱が重い。WindowsのROCm対象はRDNA3/4に限られる |
| 不採用 | ONNX Runtime DirectML | 上流がsustained engineering（新機能はWinMLへ移行）。Whisper ONNXパイプラインを新設する必要がある |
| 保留 | Windows ML（MIGraphX EP） | ドライバー版の厳密な指定があり、GenAIは非対応。Windows 11限定。ASR用のONNX Whisperを新設する必要がある |
| 保留 | sherpa-onnx（DirectML provider） | ソースにdirectml providerはある【上流】。日本語品質、timestamp、AMDでの実行は未確認 |

## 2. 既存Vulkan経路の実態【Utteran】

- whisper.cpp `v1.9.2`（`306c88f4d128…`）をUtteranのパッチ付きでソースビルドする（`src/utteran/native.py`）。variantは`vulkan`と`openvino_vulkan`。Windowsのビルドには、LunarG Vulkan SDKの`glslc`が必要。
- AMD/その他のGPUを検出すると、推奨profileは`vulkan`になる（`src/utteran_gui/hardware.py`）。ASRはrecipe `wc-vulkan`を使い、話者分離はCPUで動く。
- B4の実行時検証（`_verify_native_route`、`windows_display_adapter`）は、次の**すべて**を満たす場合にだけ通る。
  1. Windowsである（Linuxでは`windows_display_adapter()`が常に`None`を返す）
  2. `Win32_VideoController`の`PCI\VEN_*`がちょうど1台
  3. ggmlのGPU/IGPUデバイス数が1（`utteran gpu count 1`）で、その名前がアダプター名と一致する
- ggml v1.9.2はdiscreteとintegratedの両方を数える（`ggml_vk_instance_init`）【上流】。このため次の構成は**現状すべて`device_unverified`で拒否される**（`vulkan_gate.py`で予測し、テストで再現した。予測であり、実機でB4が通る/通らないことの証明ではない）。
  - Ryzen 7000/9000など、iGPUを内蔵したCPUにRadeon dGPUを挿した構成
  - Intel iGPUとRadeon dGPUの構成
  - Linux全般
- AMD実機での検証記録はない（`docs/utteran_Phase3c_指示書.md`：「Vulkan経路は実装済みだが、検証機がない」）。**「AMDでVulkan ASRが動作確認済み」とは表示できない。**
- Linuxでのビルドには、`glslc`に加えて`spirv-headers`（SPIRV-Headers）が必要だった【CPU実測】。Utteranの`check_glslc`はこれを確認しない（Windows SDKには同梱されている）。

## 3. Runtime対応表（2026-12-16時点）

### 3a. OS・runtime別

| Runtime | Windows | Linux | Radeon世代 | 配布 | Utteran現状 |
|---|---|---|---|---|---|
| whisper.cpp Vulkan | ドライバー同梱のvulkan-1で動く。ビルドにはVulkan SDKが必要 | RADV（Mesa）またはAMDVLK。ggmlは同一GPUの重複をUUIDで除外し、RADVを優先する【上流】 | Vulkan 1.2と`storageBuffer16BitAccess`があれば動く。GCN、RDNA1〜4 | 単一の`ggml-vulkan`（Linuxで約40MB、shader埋め込み）【CPU実測】 | 実装済み。Windowsの単一アダプター構成だけが通る |
| whisper.cpp HIP | HIP SDK for Windowsが必要 | ROCmが必要 | `AMDGPU_TARGETS`でgfxごとにビルド（README例：gfx1100/1101/1201）【上流】 | ROCm runtime（rocBLAS等）の同梱が必要。サイズは【未確認】 | なし |
| CTranslate2 ROCm（faster-whisper） | v4.8.5でソースビルド手順を追加。v4.8.3でWindowsのhang/DLL不具合を修正【上流】 | GitHub Releasesでwheelを配布（PyPIにはない）。v4.9.0でgfx1031/1032/1035/1103を追加 | 文書上はRDNA2/3（RX 6000/7000） | 別indexからのwheel取得とROCm runtimeが必要 | 4.8.1（PyPI、CPU/CUDA）。ROCmは使っていない |
| ORT DirectML | Windows 10 1903以降、DX12 GPU（AMD GCN1以降） | なし | 広い | `onnxruntime-directml`。単一セッションの並列Run不可、mem pattern無効が必要【上流】 | なし（ORT 1.28はCPUで使用） |
| Windows ML（MIGraphX EP） | Windows 11。EPはMSIXで自動配布。特定のドライバー版が必要。GenAIは非対応【上流】 | なし | MS表のGPU EP | OSが配布 | なし |
| ORT ROCm EP | — | v1.23.0で**削除**。後継はMIGraphX/Vitis AI【上流】 | — | — | — |
| PyTorch ROCm | ROCm 10.0の表でPyTorchが対象 | 同左 | 3bを参照 | 大きい | ASRには使っていない（話者分離は#63の範囲） |

### 3b. Radeon世代別

ROCm欄は、ROCm公式リポジトリの`docs/data/os-support.yaml`と`gpus.yaml`（ROCM_VERSION 10.0.0、2026-09-01）による。Windowsの条件は11 25H2とAdrenalin 26.8.1。

| 世代 | 代表（gfx） | Vulkan（ggml） | ROCm Windows | ROCm Linux | 備考 |
|---|---|---|---|---|---|
| GCN | RX 400/500、Vega | 動作対象。`AMD_GCN`向けチューニングあり | × | × | DirectMLは可 |
| RDNA1 | RX 5000 | 動作対象。Windowsの公式ドライバーでは旧FA経路を使う | × | × | |
| RDNA2 | RX 6000（gfx1030〜） | 動作対象。公式ドライバーではcoopmatを使わず、旧FA経路 | × | W6800/V620のみ（gfx1030） | CTranslate2の文書はRDNA2を対象と記載 |
| RDNA3 | RX 7900/7800/7700/7600（gfx1100〜1102） | 動作対象。公式ドライバーでもcoopmatを使う（RDNA3と判定された場合） | ○ | ○ | |
| RDNA3.5 APU | Ryzen AI 300/Max（gfx115x） | iGPUとして数えられる | ○（Ryzen AIの表） | ○ | dGPUと併用すると現状は拒否される |
| RDNA4 | RX 9070/9060（gfx1201/1200） | 動作対象。ggmlにRDNA4の判定enumはない。RDNA3扱いになるかは【未確認】 | ○ | ○ | |

## 4. PoC【CPU実測】

whisper.cpp `v1.9.2`（Utteranと同じcommit `306c88f`）を、Ubuntu 24.04で上流のままCPU版とVulkan版にビルドした。fixtureは`tests/fixtures/benchmark/japanese_reference.wav`（25.8秒、合成音声）、`-l ja -t 4`。モデルはUtteranのcatalogにある`ggml-*.bin`で、サイズが一致することを確認した。

| 実行 | device_kind（選択backend） | wall(s) | RTF | peak RSS(MiB) | CER | segments |
|---|---|---|---|---|---|---|
| CPU base-q5_1 | cpu（CPU） | 5.32 | 0.21 | 202 | 1.64% | 5 |
| Vulkan/llvmpipe base-q5_1 | vulkan-software（Vulkan0） | 22.5 | 0.87 | 392 | 1.64% | 5 |
| CPU base | cpu（AMX+CPU） | 4.67 | 0.18 | 285 | 1.64% | 4 |
| Vulkan/llvmpipe base | vulkan-software（Vulkan0） | 19.7 | 0.76 | 475 | 1.64% | 4 |
| CPU small-q5_1 | cpu（CPU） | 12.5 | 0.49 | 467 | 1.64% | 3 |
| Vulkan/llvmpipe small-q5_1 | vulkan-software（Vulkan0） | 44.5 | 1.72 | 674 | 1.64% | 3 |
| Vulkanビルド・デバイスなし base-q5_1 | cpu（CPU） | 5.15 | 0.20 | 268 | 1.64% | 5 |

- **llvmpipeの速度はGPU性能を表さない。** 4コアの共有環境なので、wall timeは実行ごとに数十%ぶれる。このPoCで確かめたのは、Vulkan shader経路が日本語で正しく動くかどうかだけ。
- 3モデルとも、CPUとVulkanの出力テキストのSHA-256が一致した（文字起こし本文はharnessの出力に含めない）。
- `device_kind`は、build名やggmlのデバイス列挙からではなく、whisper.cppの選択ログ（`whisper_backend_init_gpu: using <Dev> backend` / `no GPU found`）と重みの配置先（`whisper_model_load: <Buf> total size`）が一致した場合だけ決める。食い違えば`unknown`にする。列挙されたデバイスは別欄に記録する。選択できるのはggmlのデバイス番号（`Vulkan0`など）までで、その背後の物理GPUは証明しない（`physical_identity`は常に`unverified`）。GPU backendが対応しない演算をCPUに回す場合があり、演算単位の配置も証明しない。
- GPUのないVulkanビルドは`ggml_vulkan: No devices found.`を出したあと、**CPUで実行を続ける**（上表の最終行は`cpu`と判定された）。
- `GGML_VK_VISIBLE_DEVICES=0`を指定すると、CPU型のllvmpipeも強制的に使われる（警告が出る）。
- peak RSSは、そのwhisper-cli子プロセスに対する`wait4`の値（POSIXのみ）。終了コードが0以外の実行や、出力が空の実行は`valid=false`とし、RTF・CER・peak RSSを記録しない。CERを計算できない場合（`utteran`をimportできないなど）は`null`のままにする。
- DTW単語時刻の比較は、harnessの機能ではなく別途手作業で行った。`whisper-cli --dtw base -nfa -ojf`（Utteranの単語時刻と同じ指定）のJSONから、tokenの`t_dtw`を直接比べた。token 115件中109件に`t_dtw`が付いた（CPU/Vulkanとも）。差は最大0.20秒、平均0.004秒。harnessの`segment_summary`が確認するのは、segment単位の時刻順序だけ。

## 5. 再現手順

```bash
git clone --depth 1 --branch v1.9.2 https://github.com/ggml-org/whisper.cpp wc   # 306c88f
sudo apt-get install -y glslc spirv-headers libvulkan-dev mesa-vulkan-drivers vulkan-tools
cmake -S wc -B wc/build-vk -DGGML_VULKAN=ON -DCMAKE_BUILD_TYPE=Release && cmake --build wc/build-vk -j --target whisper-cli
cmake -S wc -B wc/build-cpu -DCMAKE_BUILD_TYPE=Release && cmake --build wc/build-cpu -j --target whisper-cli
# 実GPUではGGML_VK_VISIBLE_DEVICESを外す。llvmpipeで機能確認するときだけ0を指定する
GGML_VK_VISIBLE_DEVICES=0 uv run --no-sync python tools/research/amd_asr/whisper_cli_compare.py \
  --cli wc/build-vk/bin/whisper-cli --model ggml-base-q5_1.bin \
  --wav tests/fixtures/benchmark/japanese_reference.wav \
  --reference tests/fixtures/benchmark/japanese_reference.txt --label vk-base-q5_1
# 判定の予測（vulkaninfo --summary とWin32_VideoControllerのJSONをcaseファイルにする）
python -I tools/research/amd_asr/vulkan_gate.py case.json
```

HIP版の比較には`-DGGML_HIP=1 -DAMDGPU_TARGETS=<gfx>`を使い、上と同じharnessで実行する（選択backendが`ROCm0`なら`device_kind=hip`）。

### 実機検証計画（NOT_RUN、機材待ち）

1. Windows 11、RDNA3（RX 7800 XT等）、iGPUのない構成（またはiGPUを持たないCPU）。Utteranの`wc-vulkan` B4 smokeが通るか、デバイス名の一致を確認する。base/small/large-v3-turbo-q5_0のRTF、VRAM、CERを測る。
2. iGPUとdGPUの両方がある機材で、`device_unverified`で拒否されることを確認する（`vulkan_gate.py`の予測どおりか）。iGPUの無効化などのBIOSやドライバーの設定変更は、オーナーの別途承認が必要な任意の試験条件とし、唯一の回避策とは扱わない。
3. Linux（Ubuntu 24.04、RADV）。上流のwhisper-cliでVulkanとHIP（ROCm 10.x）を同条件で比較する。
4. 可能ならRDNA2とRDNA4で手順1を行う。RDNA4のggml判定とcoopmatの有無をstderrで確認する。
5. Linuxで、CTranslate2 ROCm wheelとfaster-whisper（int8_float16/float16）のRTFとCERを測る。

## 6. D系への最小接続点（提案のみ、未実装）

- **D1-B（機器同定）**：PCI 1台・名前一致という条件の代わりに、ggmlの選択デバイスをVulkanの`deviceLUID`（Windows）または`deviceUUID`と、WMI/DXGIのLUIDで照合する。そのうえで`GGML_VK_VISIBLE_DEVICES`で明示的に固定すれば、iGPU＋dGPU構成でも個体を特定できる。ggmlパッチの`utteran device`行にLUIDを出力する必要がある。
- **D2（runtime追加）**：CTranslate2 ROCmは、profileを追加せず`cuda`系APIで動く（`device="cuda"`）【上流】。採用する場合は、wheelの取得元・固定版・gfxの範囲を承認事項にする。
- **D3（話者分離）**：AMDでの話者分離（#63）とは独立している。本研究ではPyTorch ROCmの採否を判断していない。

## 7. ライセンス・オフライン

- whisper.cpp/ggml：MIT。ggml Whisperモデル：MIT（OpenAI Whisperの重み）。完全オフラインで動く。
- CTranslate2：MIT。sherpa-onnx：Apache-2.0。ONNX Runtime：MIT。
- ROCm/HIP SDK for Windowsの再配布条件、DirectMLの再配布条件、SenseVoiceモデルの利用条件：【未確認】（採用前に確認が必要）。
- 本研究で取得したのは、Utteranのcatalogにある`ggml-base.bin`、`ggml-base-q5_1.bin`、`ggml-small-q5_1.bin`（Hugging Face `ggerganov/whisper.cpp`、MIT）だけ。gated modelや有料APIは使っていない。

## 8. 出典（確認日2026-12-16）

- whisper.cpp v1.9.2：https://github.com/ggml-org/whisper.cpp （`ggml/src/ggml-vulkan/ggml-vulkan.cpp`のdevice選択とAMD判定、READMEのHIP節）
- ROCm 10.0.0の互換データ：https://github.com/ROCm/ROCm （`docs/data/os-support.yaml`、`gpus.yaml`、`driver-firmware-support.yaml`、commit `63fd839`）。Windows互換表のページ（rocm.docs.amd.com）は、この環境からはCloudflareとHTTP 429で取得できなかった。
- ONNX Runtime DirectML EP：https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html
- ORT ROCm EPの削除（v1.23.0）：https://github.com/microsoft/onnxruntime/commit/c2ec3b734bb1816421fbf5dc6d8e162671aa0cd8
- Windows ML EP：https://learn.microsoft.com/windows/ai/new-windows-ml/supported-execution-providers
- CTranslate2 CHANGELOG（v4.7.0〜v4.9.3）：https://github.com/OpenNMT/CTranslate2/blob/master/CHANGELOG.md 、ハードウェア対応：https://opennmt.net/CTranslate2/hardware_support.html
- sherpa-onnx 2.0.4（`sherpa-onnx/csrc/provider.cc`の`directml`）：https://github.com/k2-fsa/sherpa-onnx
- whisper.cppのHIPとVulkanの比較（Strix Halo、第三者、単一の測定点）：https://whylucian.github.io/softab/docker/whisper-cpp/BENCHMARKS.html
