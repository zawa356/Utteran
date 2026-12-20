# whisper.cpp native配布資産の生成・検証・導入（#8 H7）

開発者・CI・保守者向けの手順です。利用者は通常の［セットアップ］から使います。

## 全体像

1. **生成（CI）**：`.github/workflows/native-dist.yml` が GitHub-hosted の Windows runner（`windows-2022`）で、Windows x64 の `cpu` / `vulkan` / `openvino` / `openvino_vulkan` をビルドし、pack・検証して開発用 Actions Artifacts（14日保持）に保存します。PRでは読み取り権限だけで、Releaseは作りません。手動実行（`workflow_dispatch`、default branchへの反映後）のときだけ build provenance の attestation を付けます。
2. **公開（別承認）**：オーナー承認後、アプリの版と独立した固定の native release（例：`native-whisper-cpp-v1.9.2-r1`）に asset として公開します。
3. **pin（別作業）**：公開した asset の URL・SHA-256・サイズと、archive内 `manifest.json` の SHA-256（`manifest_sha256`、native-dist の Pack ログに出力）を `src/utteran_contracts/native_catalog.py` の `NATIVE_ASSETS` に固定します。これが信頼源です。zipの隣のsidecarやattestationだけを根拠にしません。
4. **導入（Setup）**：新UIの［セットアップ］の whisper.cpp 準備段階が、pin済みのvariantなら `utteran native install` を実行し、取得→検証→原子的配置を行います。pinがないvariantは従来どおり明示の local build（MSVC・Vulkan SDK等が必要）です。

## ビルド（compile-only 配布経路）

```powershell
uv run utteran native build --variant vulkan --distribution --managed-root
```

- `--distribution`（非表示・開発/CI用）：OpenVINO のビルド時 GPU probe を省き（`openvino` パッケージとCMake構成は必須）、`-DGGML_NATIVE=OFF` で runner に依存しない x86-64 AVX2 基準（SSE4.2/AVX/AVX2/BMI2/FMA/F16C）でビルドします。実行時の device/route/readiness/fail-closed 検査は変わりません。
- whisper.cpp は v1.9.2 `306c88f`・既存 patch level のまま。OpenVINO は `uv.lock` の版、Vulkan SDK は LunarG 1.4.341.1（公開SHA-256で照合）。
- `pack` は `--distribution` でビルドしていないもの（runner固有の命令セット）を拒否します。

## zipとmanifest

- `whisper-cli.exe`、同じフォルダのDLL、`manifest.json`、`licenses/`：`whisper.cpp-LICENSE`（上流LICENSE、vendored ggmlも含むMIT）、`utteran-LICENSE`（Utteran patch）、`THIRD-PARTY-NOTICES.txt`（YaRN片MIT、Vulkan headers、OpenVINO headers、stb_vorbis/miniaudio、非同梱runtime）、`Apache-2.0.txt`。後3者の元は `tools/native_licenses/`。
- `manifest.json`：`platform`・`whisper_cpp`（tag/commit/patch level/repository）・`backends`（cmake flags・requires）・`files`（path/sha256/size）・`distribution`（`build_id`、`cpu_baseline`）・`provenance`（コンパイラーID/版、CMake版/generator、OpenVINO版、Vulkan SDK版、同梱しない実行時前提、CI run URL、ビルド元 commit）。絶対パスは記録しません。
- `build_id` は `whisper.cpp-<tag>-<commit12>+<patch level>+<cpu baseline>` で、アプリの版を含みません（アプリ確定→再ビルド→hash変化の循環を避けるため）。
- 同梱しないもの：VC++ runtime（vcomp140を含む。Setupの環境確認で案内）、Vulkan loader（GPU driver）、OpenVINO runtime（profile venv、版一致を導入時に確認）。

## 検証（`tools/native_dist.py verify`）が拒否するもの

- 信頼済みSHA-256（`--sha256`、Setupでは固定カタログ）との不一致。archiveは1回だけ開き、hashを取ったbytesをそのまま読むので、照合後の差し替えは効きません。
- platform・variant・whisper.cpp commit/patch level・`build_id` の不一致、variantと `requires` の不整合。
- 許可外のentry名（`..`、絶対パス、ドライブ、`\`、`licenses/` 以外のサブフォルダ、Windows予約名 `CON`/`NUL`/`COM1` 等、末尾dot）、大文字小文字を無視した重複、ディレクトリ・symlink・暗号化entry、manifestとentryの不一致、件数・サイズ上限超過、各ファイルのサイズ・SHA-256不一致。
- 既存の展開先。失敗時は一時フォルダを削除し、展開先には何も残しません。
- `--smoke`：同梱PEのimportを解析し、同梱・OS・variantの宣言済み実行時前提（Vulkan loader、OpenVINO）以外のDLLを拒否します。その後、開発者PATHを外した clean PATH で `whisper-cli --help` を起動します。`--model`/`--audio` で短尺の実推論（CIではCPUの合成音のみ）も行います。

## 導入（`utteran native install`）

- 固定カタログのentryがなければ拒否します（無断のlocal build・CPU fallbackはしません）。
- 既存の検証済み資産は再利用します：明示の local build はそのまま使い、置き換えません。配布版は、検証済みarchiveを `<native>/<platform>/dist/` に保持し、再利用のたびにそのarchiveをカタログのdigestで照合したうえで、local manifestの記録がarchiveのmanifestと一致し、variantフォルダが**ちょうど**そのファイル集合（余分なDLL・link・フォルダなし、各hash一致）で、CPU・OpenVINO版の互換性が保たれていることを確認します。食い違いは保持archive（なければ再取得）から入れ直し、互換性の不一致は拒否します。
- 実行入口（`worker_executable`。private worker・通常CLI経路・fallback・status・capabilities 共通）も、Setupを通さずに毎回同じ基準で確認します：同梱の固定カタログ（開発用 `--catalog-file` は対象外）の archive／manifest digest が記録と一致し、展開済み `manifest.json` がpinした digest のまま、そのfile listどおりの正確なファイル集合・exe、このCPUのAVX2、OpenVINO版の一致。満たさなければ使いません（fail closed）。archiveの再展開はしません。明示の local build は従来どおりです。
- 実行経路でも、`worker_executable` が配布版のvariantフォルダを毎回同じ基準（正確なファイル集合・hash・exeの位置・導入時のOpenVINO版）で再確認し、満たさなければ使いません。
- 導入は platform フォルダ単位で排他（OSのファイルロック）し、作業は variant ごとの `dl-<slug>` で行います。旧フォルダは作業フォルダの外の `<slug>.previous` に退避し、manifestの記録が確認できるまで消しません。途中終了やrollbackの失敗で残った場合は、次回の導入が最初に復元（または記録済みなら破棄）し、復元できなければ安全に停止します。
- 取得は https のみ、カタログのサイズを超えたら中止、SHA-256不一致は拒否、通信失敗は最大3回まで再試行します。GitHub CLIやログインは不要です。
- 検証後、CPUのAVX2とOpenVINOの版を確認し、新しいフォルダへ展開してから既存のvariantフォルダと入れ替え、既存の local manifest に記録します。途中で失敗したら以前のフォルダとmanifestに戻します。中断で残った作業フォルダ（取得・展開途中のもの）は次回に破棄します。
- 配置後は既存の `worker_executable`・capability smoke・readiness がそのまま判定します。GPUの実動作は導入では主張しません。

## 未了・別承認

- 署名（#7）、固定配布物を使うIntel短尺の実機受入。

## 公開済み資産（2026-12-17）

- Release `native-whisper-cpp-v1.9.2-r1`（prerelease、latestではない、tag はビルド元 `744e384`）。CI run 50039537505 の4 variant をそのまま公開し、`NATIVE_ASSETS` に pin 済み。値は `src/utteran_contracts/native_catalog.py` が正です。
- 旧GUIのセットアップウィザード（legacy）は従来の local build のままです。
