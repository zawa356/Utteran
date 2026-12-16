# whisper.cpp native配布資産の生成・検証手順（#8 H7先行準備）

開発者・CI向けの手順です。製品のSetupはまだこの資産を取得しません（正式な取得経路、Release公開、署名はH7・#7の別作業）。

## 流れ

1. 既存の `NativeBuilder` でvariantをビルドします（MSVC・Vulkan SDK・OpenVINOなど、variantの前提が必要です）。
   ```powershell
   uv run utteran native build --variant cpu
   ```
2. ビルド済みvariantを1つのzipにまとめます。zipの隣に `<zip>.sha256`（`sha256sum` 形式）が出力されます。
   ```powershell
   uv run python tools/native_dist.py pack --native-dir <native_dir> --variant cpu --out dist
   ```
3. 検証します。`--extract-to` は存在しない新しいフォルダだけを受け付け、全件の検証が通った後に一括で配置します。`--smoke` は展開したファイルで `whisper-cli --help` を実行し、DLLの不足を検出します。
   ```powershell
   uv run python tools/native_dist.py verify dist/<zip> --variant cpu --extract-to <new_dir> --smoke
   ```

## zipの中身

- `whisper-cli(.exe)`、同じフォルダのDLL（Windows）、`licenses/whisper.cpp-LICENSE`（vendored ggmlも含むMIT）。
- `manifest.json`：ローカルmanifestの `schema_version` / `platform` / `whisper_cpp` / `backends` の形を流用し、`kind: utteran-native-dist`、`files`（path・sha256・size）、`provenance`（コンパイラーID・版、CMakeの版・generator、OpenVINO版、同梱しない実行時前提、CIのrun URL）を加えたものです。絶対パスは記録しません。
- 同梱しないもの：VC++ runtime（vcomp140を含む）、Vulkan loader（GPU driver）、OpenVINO runtime（profile venv）。

## verifyが拒否するもの

- zip全体のSHA-256の不一致、期待値（`--sha256` または sidecar）がない場合。
- platform・variant・whisper.cppのcommit/patch levelがこの版と異なる場合（旧nativeの混在防止）。variantと `requires` の不整合。
- 許可外のentry名（`..`、絶対パス、ドライブ、`\`、サブフォルダは `licenses/` だけ）、大文字小文字を無視した重複、ディレクトリ・symlink・暗号化entry、manifestに無い・足りないentry、件数とサイズの上限超過、各ファイルのサイズとSHA-256の不一致。
- 既存の展開先。失敗時は一時フォルダを削除し、展開先には何も残しません。

## 注意

- SHA-256は破損と取り違えの検出です。署名や配布元の信頼の証明ではありません。zipの隣にあるsidecarは同じ経路から来るため、信頼の根拠になりません。正式な取得では固定の信頼源（署名・provenance、#7）と組み合わせます。
- 対象はWindowsのcpu / openvino / vulkan / openvino_vulkanです。Linux・macOSのzipは仕組みの確認用で、配布対象ではありません（POSIXのビルドはビルドツリーのRUNPATHを持つため、smokeでは `LD_LIBRARY_PATH` を展開先に向けます）。
- CI上での生成用workflowは追加していません。`workflow_dispatch` のworkflowはdefault branch（main）に存在しないと手動実行できないため、CIで回す場合はmainへの追加を別途オーナーが判断します。Actionsの一時artifactは正式Releaseではありません。
