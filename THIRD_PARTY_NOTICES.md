# Third-party notices

utteran のソースコード自体は MIT License で提供されますが、依存ライブラリ、モデル、
および外部プログラムには個別のライセンスと利用条件が適用されます。利用・再配布前に、
実際に導入したバージョンのライセンスを確認してください。

**モデルはcodeと別の配布物です。** `utteran models`が表示するlicense、配布元のmodel card、
gated条件をdownload前に確認してください。利用条件への同意を要求されるmodelは、同意なしに
取得・利用できません。gatedでないmodelも、利用・再配布時点の条件確認が必要です。

| 対象 | ライセンス | 注意事項 |
|---|---|---|
| OpenAI Whisper | MIT | faster-whisper で互換モデルを利用します。 |
| Kotoba Whisper v2.0 faster | MIT | 日本語向け CTranslate2 モデルです。 |
| faster-whisper | MIT | CTranslate2 を利用します。 |
| CTranslate2 | MIT | CPU/CUDA向けWhisper推論runtimeです。 |
| Hugging Face Hub client | Apache-2.0 | model metadataと明示downloadに利用します。 |
| keyring | MIT | OS credential storeからtokenを取得します。 |
| platformdirs | MIT | user config/cache/data pathを解決します。 |
| Pydantic / pydantic-settings | MIT | config validationと設定source統合に利用します。 |
| python-dotenv | BSD-3-Clause | `.env`のlocal読取りに利用します。 |
| Rich | MIT | console表示に利用します。 |
| Typer | MIT | CLIに利用します。 |
| FastAPI | MIT | GUIのloopback APIに利用します。 |
| Uvicorn | BSD-3-Clause | GUIのloopback ASGI serverに利用します。 |
| pywebview | BSD-3-Clause | Windows desktop WebView windowに利用します。platform固有runtimeの条件も確認してください。 |
| Vue (`vue`, `@vue/*` runtime) | MIT | 次期GUI（`--next-ui`）のbundleに含まれます（`frontend/package-lock.json`の版）。 |
| Vuetify (`vuetify`, `@vuetify/v0`) | MIT | 次期GUIのUI部品。bundleに含まれます。 |
| Material Design Icons (`@mdi/js`) | Apache-2.0 | 次期GUIで使うSVG icon path。bundleに含まれます（外部font・CDNは使いません）。 |
| PyInstaller bootloader | GPL-2.0-or-later with bootloader exception | GUI shell（`utteran-gui.exe`）に組み込まれます。例外条項により本体のlicenseは制約されません。原文は`THIRD_PARTY_LICENSES/`。 |
| CPython runtime | PSF-2.0（および同梱third-party） | GUI shellに`python3*.dll`と標準libraryが含まれます。原文は`THIRD_PARTY_LICENSES/python-runtime/LICENSE.txt`。 |
| Microsoft WebView2 SDK (`Microsoft.Web.WebView2`) | Microsoft BSD-style license + NOTICE | pywebviewに含まれる`Microsoft.Web.WebView2.Core.dll`/`WinForms.dll`/`WebView2Loader.dll`がGUI shellに入ります。WebView2 Runtime自体はOS側で同梱しません。原文は`THIRD_PARTY_LICENSES/microsoft-webview2/`。 |
| proxy-tools 0.1.0 | BSD系（上流repositoryの`LICENSE.txt`）＋Werkzeug由来部分のBSD-3-Clause | pywebviewの依存でGUI shellに入ります。配布物にlicense fileが無いため、上流repositoryの`LICENSE.txt`とWerkzeug 0.9.4の`LICENSE`の原文を`THIRD_PARTY_LICENSES/python/proxy-tools-0.1.0/`に同梱します。 |
| pythonnet / clr-loader | MIT | Windowsでpywebviewが.NET経由のWebView2制御に使い、GUI shellに入ります。 |
| PyO3 / libc / once_cell / windows-sys / Rust standard library | MIT OR Apache-2.0（MITを選択） | `utteran_native_fs`（Rust拡張）に静的linkされ、GUI shellに入ります。原文は`THIRD_PARTY_LICENSES/native-fs-rust/`。 |
| Vite runtime helper / @vitejs/plugin-vue helper | MIT | 次期GUI bundleに小さなruntime helperが入ります。 |
| OpenVINO / OpenVINO GenAI | Apache-2.0 | デバイス検出と将来 backend の準備に利用します。 |
| OpenAI Whisper Python package | MIT | OpenVINO encoder IR生成時に利用します。 |
| ONNX Script | Apache-2.0 | OpenVINO encoder export時に利用します。 |
| ONNX Runtime | MIT | 将来backend用のoptional runtimeです。 |
| CMake | BSD-3-Clause | whisper.cpp native build用のoptional toolです。 |
| whisper.cpp (ggml-org) | MIT | `utteran native build` がソースから取得・ビルドし、ASRに利用します。配布用 native ZIP には `licenses/`（上流LICENSE、Utteran patch、`tools/native_licenses/THIRD-PARTY-NOTICES.txt`）を同梱します。 |
| whisper.cpp GGML Whisper models | MIT（変換元OpenAI Whisper） | repositoryへ同梱せず、選択fileだけを明示取得します。model cardも確認してください。 |
| Silero VAD v6.2.0 / whisper.cpp GGML conversion | MIT | opt-in VAD model。repositoryへ同梱しません。 |
| OpenVINO whisper-large-v3-turbo-fp16-ov | MIT | OpenVINO 形式の配布モデルです。 |
| pyannote.audio | MIT | モデルのライセンスとは別です。 |
| pyannote speaker-diarization-community-1 | CC-BY-4.0 | Hugging Face 上で利用条件への同意が必要です。 |
| PyTorch / torchaudio | BSD-3-Clause | profileによりCPU版またはCUDA 12.6版wheelを導入します。 |
| NVIDIA CUDA / cuDNN / cuBLAS components | NVIDIA Software License Agreement | CUDA版PyTorch wheelに含まれる配布物の条件を確認してください。 |
| Vulkan Loader / headers / SDK components | 主にApache-2.0 | 利用者が別途導入します。driverはvendor固有条件です。 |
| shaderc / `glslc` | Apache-2.0 | Vulkan native build時にVulkan SDKから利用します。同梱しません。 |
| FFmpeg | LGPL-2.1-or-later / GPL-2.0-or-later | ビルド構成により異なります。utteran には同梱しません。 |
| gyan.dev FFmpeg release essentials build 9.1 | GPLv3 | `setup.ps1` がユーザー領域へ取得する Windows build です（固定版9.1。URL・archiveのSHA-256とサイズ・`ffmpeg.exe`と通知のSHA-256を`setup.ps1`に固定し、一致しなければ何も置かずにセットアップを失敗させます）。archive内の`LICENSE`（GPLv3）と`README.txt`（版・build構成・対応source commit）を`ffmpeg-LICENSE.txt`／`ffmpeg-README.txt`として`ffmpeg.exe`の隣に置きます。対応するsourceはREADMEが示すFFmpegのcommit（9.1は`74e4393595`）です。 |

## 配布物ごとの同梱ライセンス

| 配布物 | 第三者コンポーネントの扱い |
|---|---|
| Windows installer / portable ZIP | GUI shellが同梱するPython distribution、CPython、PyInstaller bootloader、WebView2 SDK DLL、Rust crate、次期GUI bundleのlicense原文を、build時に`THIRD_PARTY_LICENSES/`へ自動収集します（一覧は`THIRD_PARTY_LICENSES/INDEX.txt`）。推論core（PyTorch等）、FFmpeg、uv、モデルは同梱せず、Setupが利用者の環境へ公式配布元から取得します。Microsoft Visual C++ runtime（`vcruntime140*.dll`等）は再頒布の条件を確認できないため同梱せず、利用者がMicrosoft公式のVisual C++ 再頒布可能パッケージ（x64）を導入します。 |
| prebuilt whisper.cpp native ZIP | ZIP内の`licenses/`に上流LICENSE、Utteran patch、`THIRD-PARTY-NOTICES.txt`、Apache-2.0原文を同梱します。VC++ runtime、`vulkan-1.dll`、`openvino.dll`は同梱しません。 |
| source（repository / portable内の`src/`） | `src/utteran/models/vendor/convert_whisper_to_openvino.py`はwhisper.cpp v1.9.2の`models/convert-whisper-to-openvino.py`（MIT）を改変したものです。下記のwhisper.cpp MIT Licenseが適用されます。 |

確認根拠と未確定事項は`docs/release/0.2.0-third-party-compliance.md`を参照してください。

### whisper.cpp MIT License（`convert_whisper_to_openvino.py`の上流）

上流: https://github.com/ggml-org/whisper.cpp （tag v1.9.2, commit 306c88f4d1286aec1bf96e544632897886af5501）

```text
MIT License

Copyright (c) 2023-2026 The ggml authors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

Pythonのtransitive dependenciesにも個別licenseがあります。次期GUIのbuild tool（Vite、TypeScript、Vitest、Playwright、ESLint等）は
bundleに含まれず配布されないため、この表には載せていません（`frontend/package-lock.json`参照）。release時は`uv.lock`の解決結果と
各配布packageのlicense metadataを再確認してください。この一覧は法的助言ではありません。
