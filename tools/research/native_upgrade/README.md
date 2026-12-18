# whisper.cpp 更新候補の研究runner（タスクG、#14 / #8 / #112）

研究専用です。製品のpin（v1.9.2 `306c88f`）、固定カタログ、公開済みRelease、`utteran native build/install`、既存workflowは変更しません。
結果と判断材料は [docs/architecture/backend/native-upgrade-v196.md](../../../docs/architecture/backend/native-upgrade-v196.md) にまとめています。

## 何をするか

`runner.py run --variant <v> --work-root <空または研究用の目印付きフォルダ> --evidence <json>` が、次の段階を順に実行します。失敗した段階より後は `NOT_RUN` になります。

| 段階 | 内容 | 製品から再利用するもの |
|---|---|---|
| `source` | 公式repositoryの `refs/tags/v1.9.6` について、remoteの広告と取得したtag objectの両方が固定commit `96ec4d98…` を指すことを確認し、clean checkoutに4つのpatchを製品と同じ順序で当てます。差分のSHA-256、再適用で差分が変わらないこと、v1.9.2との差分件数（ライセンス類・patch対象ファイル）を記録します。アンカー不一致は `BLOCKED` で止まり、部分適用・patch無効化はしません | `utteran.native._patch_whisper_cpp_*`（`_ensure_source` と同じ順序。テストで照合） |
| `build` | 研究用rootの中で、製品と同じCMake構成・ビルドコマンドで候補をビルドします。CPU基準は配布と同じ `-DGGML_NATIVE=OFF`（x86-64 AVX2） | `NativeBuilder._build_variant`、`build_all(distribution=True)` のvariant flags（テストで照合） |
| `smoke` | 記録したファイルだけを新しいフォルダへコピーしてhashを再確認し、PE importの検査とclean PATHでの `--help` を行います。CPUでは固定tiny-q5_1モデルと合成読み上げfixtureで、製品の公開 `-oj` smokeと、private stdin経路（`--utteran-stdin`、route行、token JSONのoffsets、不正bodyの拒否）を確認します | `tools/native_dist.py` の `check_dependencies` / `_clean_env` / `smoke` |
| `fa_dtw` | CPUで、既定（FA）と製品の `--dtw tiny --no-flash-attn` を同じ条件で1回ずつ実行し、製品の `tokens_to_words` で作ったword列の一致と時刻差、単調性、DTW時刻だけを使った場合の差を数値で記録します | `utteran.asr.whisper_cpp_words.tokens_to_words` |
| `published` | 固定カタログにpin済みのv1.9.2資産を読み取り専用で取得し、digestを照合したうえで、同梱ファイル（DLL）の増減と合計サイズを比べます | `utteran_contracts.native_catalog.native_asset` |

## 守っていること

- 研究用rootは空か目印（`.utteran-native-upgrade-research`）付きのフォルダだけを使います。製品のnativeフォルダとの重なりや、製品のmanifest・sourceがあるフォルダは拒否します。
- 候補はzipにせず、製品の `build_id` も名乗りません（`research-whisper.cpp-v1.9.6-<commit12>+patchdiff-<12>+x86-64-avx2`）。NativeBuilderのmanifestは書かないため、`worker_executable` が候補を信頼することはありません。
- evidence JSONに入るのはdigest・件数・固定コードだけです。認識本文、絶対パス（`<work-root>` などに置換）、生ログは含めません。推論の出力フォルダは確認後に削除します。
- 製品の固定版を書き換える必要はありません（runnerが `_ensure_source` を通らないため）。そのため「一時checkout内の試験用pin差分」は発生せず、証拠には変更元SHA・patch差分hash・upstream SHAを記録します。

## 実行例

```bash
# Linux CPUの最小確認（source・patch・build・--help）。モデルが要る段階はNOT_RUNになります
CMAKE_BUILD_PARALLEL_LEVEL=4 uv run python tools/research/native_upgrade/runner.py run \
  --variant cpu --work-root /tmp/nu --evidence /tmp/nu-cpu.json --steps source,build,smoke

# 対照：現行v1.9.2でも同じsource段階が通ること
uv run python tools/research/native_upgrade/runner.py run --variant cpu --work-root /tmp/nu192 \
  --evidence /tmp/nu192.json --tag v1.9.2 --commit 306c88f4d1286aec1bf96e544632897886af5501 --steps source
```

Windowsの4 variantは `.github/workflows/native-upgrade-probe.yml`（このPRの研究ファイルだけが対象のpull_request、`contents: read`、最大2並列）で実行します。テストは `uv run pytest tests/test_research_native_upgrade.py`（通常のtestpaths内）です。
