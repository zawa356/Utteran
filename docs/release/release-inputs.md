# Release inputs（0.2.0 スプリント3）

正本: [#105 スプリント3指示書](https://github.com/zawa356/Utteran/issues/105#issuecomment-7880417961)、[#125](https://github.com/zawa356/Utteran/issues/125)。
この文書は法的助言ではありません。上流の許諾を推測しません。

クラウドの作業環境から到達できない取得元（gyan.dev、sdk.lunarg.com）の実物を、標準の GitHub-hosted
Windows runner（windows-2022）で確認する仕組みと、その結果です。

## workflow（`.github/workflows/release-inputs.yml`）

- 起動: `pull_request`（この workflow、`tools/release_inputs/**`、`tests/test_release_inputs.py`、`setup.ps1` の変更時）と入力なしの `workflow_dispatch`。
- 権限は `contents: read` のみ。secret、署名、release、tag、push なし。action は固定 SHA、checkout は認証情報を残さない。
- upload は値を含まない JSON report だけ（公開されている上流ファイルの版・SHA-256・サイズ・名前）。archive、SDK、exe は upload しない。

### FFmpeg（job `ffmpeg`）

`tools/release_inputs/ffmpeg_setup_check.ps1` を Windows PowerShell 5.1 で実行します。

1. 取得元の確認: gyan.dev の `release-version`（現行版）、固定版の gyan.dev package と GitHub mirror の両方を取得し、SHA-256・サイズ・同梱ファイル一覧・`ffmpeg.exe`／`ffprobe.exe`／`LICENSE`／`README.txt` の SHA-256・`-version` の版行・`-buildconf` の configure flag を記録。`setup.ps1` の固定値と1つでも違えば失敗。
2. `setup.ps1` の固定値の代入と `*Ffmpeg*` 関数だけを構文解析で読み込み（GUI の Setup が実行するのと同じ code）、場面ごとに専用の data root で実行。PATH 上の ffmpeg はこの process から隠す。

| 場面 | 期待 |
|---|---|
| fresh | 固定版を取得し、`ffmpeg.exe`・`ffprobe.exe`・`ffmpeg-LICENSE.txt`・`ffmpeg-README.txt` が固定 SHA-256 で置かれ、版行が固定版、一時フォルダが残らない |
| reuse | 取得元を到達不能にしても成功し、ファイルを書き換えない（再取得しない） |
| notice_repair | README を消し LICENSE を書き換えると、取得し直して固定 SHA-256 に戻る |
| user_provided | 別の `ffmpeg.exe` は残し、それを説明しない通知 2 つは消す。取得しない |
| digest_mismatch | 固定 SHA-256 と違えば失敗（`setup.ps1` は exit 1）、何も置かず一時フォルダも残さない |
| download_failure | 取得できなければ失敗、exe の無い古い通知も消す |

### Vulkan header（job `vulkan-headers`）

native-dist.yml と同じ LunarG Vulkan SDK 1.4.341.1（同じ SHA-256 で検証してから導入）の `Include/vulkan`・`Include/vk_video` と、
Khronos Vulkan-Headers の tag `vulkan-sdk-1.4.341.0`（commit `b5c8f996196ba4aa6d8f97e52b5d3b6e70f7e4e2`）の `include/` を
`tools/release_inputs/vulkan_headers.py` で file ごとに照合します（SHA-256、改行だけの差は別に記録）。tag の全 header が SDK に同一内容で
あり、`VK_HEADER_VERSION` が一致すれば PASS。

### native ZIP の build path（job `native-assets`、0.2.0 最終限定修正 #146 P2-5）

`tools/release_inputs/native_assets.py` が `src/utteran_contracts/native_catalog.py` の pin（URL・サイズ・SHA-256）どおりに native ZIP 4種を
取得し、一致しなければ `digest_mismatch` で止める。一致したものは `tools/release_dryrun/build_paths.py` で native file の build path を
出所別に数える（値は出さない）。個人のホームフォルダ・UNC のホストは blocking。

## 結果（run 50581220124、commit `af84555`、2026-12-20）

### FFmpeg

| 項目 | 値 |
|---|---|
| 取得元の現行版（`release-version`） | 9.1 |
| 固定版 | 9.1（release essentials） |
| 固定 URL | `https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip`（gyan.dev の GitHub mirror。全版を保持） |
| 同版の gyan.dev package | `https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip`、SHA-256・サイズとも mirror と一致 |
| archive SHA-256 / サイズ | `b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd` / 119467219 bytes（最新版 URL の `.sha256` とも一致） |
| `ffmpeg.exe` SHA-256 | `ed8f66cb877087a96f5bbb40a2944f0e764f2ad8870d5cb647360d912e62bc07` |
| 版行 | `ffmpeg version 9.1-essentials_build-www.gyan.dev` |
| build 構成 | `--enable-gpl --enable-version3`、`--enable-nonfree` なし（configure flag 60 個（enable/disable）を report に記録） |
| `LICENSE` | GNU GPL v3 全文、SHA-256 `8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903` |
| `README.txt` | `License: GPL v3`、`Source Code: https://github.com/FFmpeg/FFmpeg/commit/74e4393595`、build 構成一覧。SHA-256 `693a04eb542211fceb84169b073578311c0fed751d716ff90806e0818c71e780` |
| 保存先 | `ffmpeg.exe`・`ffprobe.exe`・`ffmpeg-LICENSE.txt`・`ffmpeg-README.txt` を data root の `bin\`（installer 版は `%LOCALAPPDATA%\utteran\bin`、portable 版は展開先 `data\bin`）。`ffplay.exe` は置かない |

固定値の採用後の6場面の結果は PR #146 の記録コメントを参照（最終 HEAD の run）。

判断: 非同梱を維持。固定版の取得・照合・保存は上表のとおり。gyan.dev が build を GPLv3 と表示し、archive に GPLv3 全文と対応 source commit が入っていることは確認したが、GPL の義務の充足についての法的判断はしていない（要オーナー判断の範囲は従来どおり）。

### Vulkan header

| 項目 | 値 |
|---|---|
| tag の header | 49 file |
| SDK 1.4.341.1 の対応 file | 49 file すべて byte 一致（改行差なし、内容差なし、欠落なし） |
| `VK_HEADER_VERSION` | 341（両方） |
| SDK にだけある file | 11（`vulkan/utility/*` 8、`vk_enum_string_helper.h`、`vulkan_layer_settings.hpp`、`vulkan_profiles.hpp`。Vulkan-Headers 外の SDK 同梱物） |
| whisper.cpp v1.9.2（`306c88f`）の `ggml-vulkan` が include する Vulkan header | `vulkan/vulkan.hpp`、`vulkan/vulkan_core.h` のみ（どちらも tag と一致する 49 file に含まれる） |

判断: **PASS**。native ZIP（vulkan／openvino_vulkan）の build が使った SDK の header は、同梱通知の元にした tag の header と byte 一致する。
SDK にだけある 11 file は ggml-vulkan が include しないため、通知の範囲は変わらない（同梱 notice の Apache-2.0 / MIT 表示のまま）。公開済み native 資産の pin・内容は変更していない。
