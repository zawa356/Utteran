# whisper.cpp v1.9.6 更新候補のネイティブビルド検証（研究、タスクG）

対象Issue: #14（主）、#8・#112（関連）。指示書: `docs/development/2026-12-18-nightly-extra/07-native-v196-upgrade.md`（58e04bf）。
基点: #132 HEAD `9cfd27d6bb589dae779e1d82948b137a03c91e15`（0.1.81、base branch `claude/project-thread-tmn57p`）。確認日 2026-12-18。

**製品のpinはv1.9.2のままです。** この文書は研究の記録で、更新・公開・依存lock変更・Flash Attention既定の変更・OpenVINO GenAIの制限解除はしていません。0.2.0用のv1.9.2公開資産（`native-whisper-cpp-v1.9.2-r1`）と固定カタログも変更していません。

表記: **上流** = 公式repositoryで確認した事実、**実測** = このPRのrunnerで実行した結果（Linux = クラウドCPU、Windows = GitHub hosted runner）、**NOT_RUN** = 実行していないこと。

## 1. 結論

- **上流**: v1.9.6は公式tag `refs/tags/v1.9.6`（annotated tag object `00c1630c14fc8fc187aa4c5ae3975d81ac2e6517`）で、commitは `96ec4d9823e9d0211944172da35f9f29134af990`（2026-11-23）、tree `bf31a3c3535eea85fef3bb7e5b4fee55132dc1c3` です。remoteの広告と取得したobjectの両方で一致しました。
- **実測（Linux）**: #132の4つのpatch（token JSON → private CLI → routes → build layout、製品と同じ順序）は、v1.9.6のclean treeにアンカー不一致なしで適用できました。再適用しても差分は変わりません（冪等）。patch差分のSHA-256は `57be2629e070cde8db45090f5a1f3858814d5c3278a888c45781b221e96715ea` です（cli.cpp +55、whisper.cpp +37/−3、OpenVINO encoder +28、ggml-vulkan CMakeLists +1）。#123の所見（v1.9.6にそのまま適用できる）を、独立したrunnerで再現しました。対照として現行v1.9.2でも同じsource段階が通ります。
- **実測（Linux）**: 配布と同じCMake flags（`-DWHISPER_OPENVINO=OFF -DGGML_VULKAN=OFF -DGGML_NATIVE=OFF`）でCPU版をビルドし（約70秒、4 vCPU）、記録したファイルだけをコピーした場所からclean PATHで `--help` が起動しました。
- **実測（Windows）**: GitHub hosted runnerで4 variant（cpu / vulkan / openvino / openvino_vulkan）すべてがsource・build・clean PATH help・公開資産との比較を通りました。CPU版は固定モデルと合成音声で公開 `-oj`、private stdin、route、token JSONまで通りました。同梱ファイルの構成は公開中のv1.9.2版と同じです（追加・削除なし）。再実行はしていません。

## 2. 何を再利用し、何を変えていないか

| 項目 | 研究runnerの扱い |
|---|---|
| patch本文 | `utteran.native` の関数をそのまま呼びます（コピーしない）。順序は `_ensure_source` と同じことをテストで確認しています |
| CMake構成・ビルド | `NativeBuilder._build_variant` を研究用rootで直接呼びます（同じ構成コマンド・target・timeout・失敗ログ）。variant flagsは `build_all(distribution=True)` と一致することをテストで確認しています |
| pin | 製品の `WHISPER_CPP_TAG/COMMIT/PATCH_LEVEL` は変更しません。runnerは `_ensure_source` を通らないため、試験用のpin差分も不要です。証拠には変更元SHA（Utteran）・patch差分hash・upstream SHAを記録します |
| 配布物 | zip・manifest・Releaseは作りません。`build_id` は `research-whisper.cpp-v1.9.6-96ec4d9823e9+patchdiff-57be2629e070+x86-64-avx2` で、製品の `whisper.cpp-v1.9.2-306c88f4d128+…` とは衝突しません |
| 実行入口 | NativeBuilderのmanifestを書かないため、`worker_executable`・Setup・statusが候補を信頼することはありません。研究の直接実行は専用rootの中だけで、全ファイルのhashを確認してから行います。公開版のinstall/reuseの合格とはみなしません |
| verifier | `tools/native_dist.py` の PE import検査、clean PATH環境、`--help`・公開 `-oj` smokeをそのまま使います。archive検証（`verify`）はzipを作らないため使いません（候補を配布物として扱わないため） |

## 3. v1.9.2 → v1.9.6 の差分（上流、件数のみ）

- 変更ファイル数 1213。patch対象のうち `examples/cli/cli.cpp`（+55/−28）、`src/whisper.cpp`（+273/−66）、`ggml/src/ggml-vulkan/CMakeLists.txt`（+17）が変わっていますが、patchのアンカーは保たれていました。`src/openvino/whisper-openvino-encoder.cpp` は変更なしです。
- 上流 `LICENSE` のSHA-256は両版で同一（`94f29bbe…`）で、ライセンス類のファイル名（LICENSE/COPYING/NOTICE/license）の追加・削除はありません。配布時の `licenses/` と第三者通知（タスクD/#125の範囲）の見直しは、同梱DLLの増減（4章）とあわせて別途行う必要があります。
- ggmlには新しいbackend（`ggml-openvino` など）が増えていますが、Utteranのflagsでは有効にしていません（現行のWHISPER_OPENVINOはencoderのみの別機構です）。

## 4. Windows hosted runnerの結果

**実測（Windows）**: run [50194300279](https://github.com/zawa356/Utteran/actions/runs/50194300279)、`windows-2022`（image 20261213.394.1）、MSVC 19.44、CMake 4.4.0（Visual Studio 17 2022 x64）。4 variantとも1回目で成功し、再実行はしていません。

| variant | ビルド時間 | 同梱ファイル | CRT以外の外部import | 合計サイズ（候補 / 公開v1.9.2） |
|---|---|---|---|---|
| cpu | 75.7秒 | 5（公開版と同じ構成） | `msvcp140` `vcomp140` `vcruntime140` `vcruntime140_1` | 3,550,208 / 3,327,488 |
| vulkan | 258.4秒 | 6（同じ） | 上記 + `vulkan-1.dll` | 44,152,320 / 54,032,384 |
| openvino | 81.9秒 | 5（同じ） | 上記 + `openvino.dll` | 3,686,912 / 3,465,216 |
| openvino_vulkan | 210.3秒 | 6（同じ） | 上記 + `openvino.dll` `vulkan-1.dll` | 44,289,024 / 54,170,112 |

- 外部importはどのvariantも `kernel32` `advapi32` と `api-ms-win-crt-*` のほかは上表のとおりで、配布の依存検査（`check_dependencies`）を通りました。依存版はVulkan SDK 1.4.341.1、OpenVINO 2026.2.1（`uv.lock` と同じ）です。
- Vulkan入りの2 variantは合計が約9.9MB小さくなっています。CPU版の合計は約0.2MB増えているため、差はほぼ `ggml-vulkan.dll`（候補 40,601,088 bytes）から来ています。原因（shaderの構成変更など）は確認していません。
- **CPU smoke**: clean PATHで `--help` と公開 `-oj` が通りました。private stdin（`--utteran-stdin`）はexit 0で、routeは `gpu count 0` / encoder CPU / decoder CPU、token JSONは5 segment・115 tokenで全tokenに `offsets` がありました。壊れた本文（`-h`）はexit 1で拒否されました。
- **Vulkan / OpenVINO**: compileとclean PATHの `--help` のみです。runnerにGPUドライバーがないため、Vulkan loaderはSDKのものを実行時だけ加えています。GPU推論はNOT_RUNです。
- private stdinの約束（NUL区切り本文、上限、環境変数）とroute行は、同じpatchを当てているため変わっていません。上流のCLIに同等の機能は入っていないため、v1.9.6でもpatchは引き続き必要です。

## 5. FA/DTW（#123の追試）

**実測（Windows CPU、1回）**: モデルは固定の `ggml-tiny-q5_1.bin`、音声は合成の `tests/fixtures/benchmark/japanese_reference.wav`（25.825秒）です。CPUの値なので、Intel実GPUやVulkanのsoftware adapterの値と混同しないでください。

| 条件 | flash_attn表示 | 単語数 | DTW付きtoken | 処理時間 | 開始時刻の単調性 / 音声内 / 終了≧開始 |
|---|---|---|---|---|---|
| FA（既定） | 1 | 124 | 0（DTWを要求していない） | 3.00秒 | すべて成立 |
| DTW（`--dtw tiny --no-flash-attn`、製品の単語時刻と同じ組み合わせ） | 0 | 124 | 109 | 3.17秒 | すべて成立 |

- 製品の単語化（`offsets` 優先、`t_dtw` は予備）では、FAとDTWの単語列は完全に一致しました（同じ文字列、時刻差 最大0.0秒）。
- `offsets` を外してDTWの時刻だけで単語化すると、文字列は同じですが時刻は平均0.40秒、最大4.49秒ずれ、1単語の長さが最大4.24秒になりました（`offsets` 使用時は最大0.9秒）。製品が `offsets` を優先する現行の方針は、v1.9.6でも妥当です。
- 速度差は1回・CPU・短い音声の値で、FA既定化の判断材料にはなりません（FA既定の変更は範囲外です）。

## 6. 将来、更新するときの順序（別承認）

1. 製品の `WHISPER_CPP_TAG/COMMIT` と patch level を更新するPR（`_ensure_source` のpinと `load_manifest` の互換範囲、token JSON patchのエラーメッセージの版表記）。既存のlocal buildは再ビルドが必要になります。
2. `native-dist.yml` で4 variantを再ビルドし、新しい `build_id` で開発用artifactを作成・検証します。
3. Intel実機での受入（Vulkan/OpenVINOのGPU推論、FA有効時の速度、DTW時の挙動）。
4. ライセンス・第三者通知の確認（DLLの増減、新規vendoredコード）。
5. オーナー承認後に新しい固定native release（例: `native-whisper-cpp-v1.9.6-r1`）を公開し、`NATIVE_ASSETS` を新しいURL・SHA-256・サイズ・`manifest_sha256` へ切り替えます。旧releaseは削除しません。
6. 既存利用者は、pinの変更によって次回Setupで再取得されます（v1.9.2の配布版はpin不一致として使われなくなります）。

## 7. NOT_RUN・残るリスク

- Intel実機（Arc 140T等）のVulkan/OpenVINO GPU推論、速度、FA kernelの選択。hosted runnerにGPUはありません。
- OpenVINO GenAIの更新（#14の推奨1）はこのタスクの範囲外です。現行版と非スペース言語の制限は維持しています。
- 公開URLからのinstall/reuse、署名（#7）。
- `ggml-vulkan.dll` が約9.9MB小さくなった理由は未確認です。Intel実機での受入（6章の3）で、shaderの欠落がないことを確かめる必要があります。
- FA/DTWは1回だけの測定で、DTW presetは `tiny` のみです。製品で使う他のモデルのpresetは試していません。
