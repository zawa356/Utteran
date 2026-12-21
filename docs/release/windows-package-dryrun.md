# Windows package dry run（開発用、タスクJ）

正本: [指示書 10](https://github.com/zawa356/Utteran/blob/58e04bf80af34b5990bc64510c6179a644fa4307/docs/development/2026-12-18-nightly-extra/10-windows-package-dryrun.md)、[#15](https://github.com/zawa356/Utteran/issues/15)、[#105](https://github.com/zawa356/Utteran/issues/105)、[#132](https://github.com/zawa356/Utteran/pull/132)。

`build.ps1` によるアプリ本体の installer EXE と portable ZIP の生成を、標準の GitHub-hosted
Windows runner で再現し、生成物を検査する**開発用**の仕組みです。0.2.0 の正式バイナリを生成・公開した
ことにはなりません。署名なし、Smart App Control／WDAC 未対応のままです。

## 構成

| ファイル | 役割 |
|---|---|
| `.github/workflows/windows-package-dryrun.yml` | windows-2022 の1 job。frontend 監査とビルド、固定 Rust、`build.ps1`、検査、installer の実 install／照合／uninstall（スプリント3） |
| `tools/release_dryrun/` | 生成物の検査（stdlib のみ）。値を含まない JSON report と固定 finding code を出す |
| `tests/test_release_dryrun.py` | 合成データによる検査の回帰テストと workflow の静的検証 |

`build.ps1`、`packaging/gui.spec`、`packaging/installer.iss`、license／notice ファイル、既存 workflow は
変更していません。

## 起動条件と権限

- `pull_request` は上表の3ファイルと `build.ps1`（0.1.82 から）、`packaging/**`・`tools/third_party_licenses.py`・`tools/public_artifact_scan.py`・`tests/test_release_notices.py`（0.2.0 スプリント2 から）が変わったときだけ起動します。既存の CI、Native、Native distribution とは独立です。
- `workflow_dispatch` は入力なしです。GitHub は既定ブランチにある workflow だけを手動実行できるため、
  main へ統合されるまでは PR からの起動だけが使えます。統合後は Actions 画面で対象ブランチを選んで実行します。
- `permissions: contents: read` のみ。`pull_request_target`、secret、書き込み token、署名、attestation、
  release、tag、push はありません。checkout は認証情報を残しません（`persist-credentials: false`）。
- action はすべて固定 commit SHA。`timeout-minutes: 90`、PR ごとの concurrency で古い実行を取り消します。

## ツールチェーンの出典

| 道具 | 出典と固定方法 |
|---|---|
| Inno Setup 6 | runner image に同梱の `ISCC.exe`。SHA-256 が workflow の `INNO_SETUP_ISCC_SHA256` と完全一致、Authenticode 署名が Valid、署名者が `INNO_SETUP_SIGNER`（初回実行で観測した `Pyrsys B.V.`）と一致、版が 6.x.y（ISCC.exe の版情報、なければ導入済み製品の登録値）、`Languages\Japanese.isl` があることを確認してから PATH の先頭に置きます。いずれかが外れると `inno_setup_*` で停止します（BLOCKED）。外部からのダウンロードはしません |
| Python | `astral-sh/setup-uv`（固定 SHA）で 3.12。`build.ps1` の `uv sync --locked --extra gui --extra build` |
| PyInstaller | `uv.lock` の版。実際の venv の版を lock と照合 |
| Rust | `native/rust-toolchain.toml` の 1.97.0。`build.ps1` は repo root から maturin を呼ぶため `RUSTUP_TOOLCHAIN` で固定し、`rustc --version` を照合 |
| maturin | `build.ps1` の `maturin==1.16.0` |
| Node／npm | 既存 `setup-frontend` action（`.nvmrc`、npm 固定、`npm ci`）。`npm run audit:prod` と `npm run build` を先に実行 |

`build.ps1` は製品の対象である Windows PowerShell 5.1 から既定のパラメーター（`-SignCommand` なし）で起動します。

## 検査内容（`tools/release_dryrun`）

すべての検査を最後まで行い、問題ごとに固定コードを記録します。入力がない、読めない、形式が不明な場合は
失敗です。

- **版と出力名**: `pyproject.toml` の版、`dist/release` の4ファイル（installer、portable ZIP、各 `.sha256`）以外がないこと、名前、空でないこと
- **sidecar**: `<64桁hex><2 spaces><name>\n` の形式と実ファイルの SHA-256 の一致
- **PE**: GUI exe（両 staging）と native `.pyd` が x64、GUI exe と installer の VS_FIXEDFILEINFO（file／product）が `X.Y.Z.0`。Inno Setup 6 の loader は 32-bit のため installer は x86／x64 を許容し、x64 限定は `installer.iss` の `ArchitecturesAllowed` で確認
- **staging inventory**: 両 staging の全ファイル数、合計サイズ、`相対パス\tサイズ\tSHA-256` 一覧の digest
- **新UI／旧UI**: `_internal/utteran_gui/web-next/index.html` と `assets/*.js`、`_internal/utteran_gui/web/index.html`
- **版メタデータ**: `_internal/utteran-<版>.dist-info/`
- **safe-fs native**: `utteran_native_fs*.pyd` がちょうど1つ
- **推論分離**: GUI bundle に `utteran`、`torch`、`faster_whisper`、`pyannote`、`ctranslate2`、`openvino`、`onnxruntime`、`whisper` などのディレクトリや推論 DLL がないこと。portable の `src/` は製品どおり core Python ソースを含みますが、そこにバイナリ（`.dll`、`.pyd`、モデル形式など）がないこと
- **PyInstaller 分析結果**: `build/gui/Analysis-00.toc` と `build/portable/gui/Analysis-00.toc` を読み、推論 module がなく、`utteran_gui` と native 拡張が収集されていること
- **portable ZIP**: 絶対パス、ドライブ名、`..`、symlink、暗号化、重複を拒否（`zip_unsafe_entry`）。バックスラッシュ区切りは `zip_backslash_separator` で失敗にしたうえで、`/` に置き換えた名前で残りの検査を続けます。CRC 検査、2 GiB 上限、staging と同一のファイル一覧と CRC・SHA-256、必須ファイル、`README.md` が `packaging/README.portable.md` と同一、`setup.ps1`・`uv.lock`・`src/**` などが repo と同一、`__pycache__`／`.pyc` がないこと
- **installer.iss 収録規則**: `GuiDistDir` が `dist/staging/installer-gui`、`OutputDir`、`OutputBaseFilename`、`ArchitecturesAllowed`、`VersionInfoVersion`、`[Run]` がないこと、`[Files]` の各 Source が存在すること。収録予定のファイル数とサイズを記録
- **source／toolchain**: 期待 commit と HEAD の一致、作業ツリーが clean、Python 3.11／3.12、PyInstaller・Rust・Node の版

installer の中身の展開（固定の安全な extractor による読み取り）は使いません。代わりに 0.2.0 スプリント3 から、
build した installer を runner の使い捨てフォルダへ Inno Setup 自身のエンジンで無人 install し（`/VERYSILENT`）、
installed tree の全ファイルを `installer.iss` [Files] の source と SHA-256 で照合します（`tools/release_dryrun/installed.py`、
`installed-report.json`）。Inno が書く `unins000.exe`／`unins000.dat` 以外の過不足・内容差は失敗です。続けて、
スタートメニューのショートカットが引数なしで `utteran-gui.exe` を指すこと、無人 uninstall でアプリのフォルダ・アンインストール登録・
ショートカットが消え、事前に置いた利用者データの marker と共有の `uv.exe` が残り、管理 ffmpeg が消えることを確認します
（`install-uninstall.json`）。runner 上の確認であり、実機での install／起動の代わりではありません。

### 0.2.0 スプリント2 で追加した検査

- **第三者通知（`--notices`、`tools/release_dryrun/notices.py`）**: 両 staging の `THIRD_PARTY_LICENSES/` について、
  `INDEX.txt` に載る全ファイルの存在と載っていないファイルがないこと、`packaging/third_party/manifest.json` の
  原本（WebView2 SDK、Rust crate と std の `COPYRIGHT-library.html`、web-next の npm、proxy-tools＋Werkzeug）の
  SHA-256、`[python]` 節の各 license が build venv（`.venvs/win-gui-build`）の `*.dist-info` 原本と同一であること、
  各グループが該当部品の同梱と一致すること（適用範囲）、VC++ runtime の DLL がないことを照合します。portable ZIP は
  staging とファイル単位で同一（size・CRC-32 に加えて各 member の SHA-256）であることを確認しているため、同じ通知を持ちます。
- **PyInstaller payload の読取り（`tools/release_dryrun/pyinstaller_payload.py`）**: raw 検査では読めない
  `utteran-gui.exe` 内の CArchive と PYZ を、build venv の固定 PyInstaller（`uv.lock`）自身の reader で読み、
  同じ run の `PKG-00.toc`／`PYZ-00.toc` と一覧を照合したうえで、展開した bytes（PYZ は unmarshal しない）を
  専用の一時領域（`RUNNER_TEMP`）に書きます。exe は実行しません。
- **privacy gate（`tools/release_dryrun/privacy_gate.py`）**: 同じ build の installer payload（`installer.iss`
  [Files] のとおりに一時領域へ複写したもの）、portable staging、portable ZIP（sidecar の SHA-256 固定）、
  installer raw（同）、各 exe 単体、各 PyInstaller payload を `tools/public_artifact_scan.py` で検査します。
  blocking・拒否が 0 で、読めなかった部分が「exe 単体の PyInstaller archive（payload を読んで検査済み）」と
  「installer の Inno Setup payload（installer payload の複写を検査済み）」だけで説明できるときに限り PASS です。
  incomplete を clean とは扱いません。report は件数・固定コード・入力 SHA-256 だけで、名前や値を含みません。
- **blocking の由来（`attribution.py`、`embedded.py`、#145 レビュー対応）**: exe／installer の raw bytes に出た
  blocking は、埋め込み payload の実際の構造（PyInstaller の cookie・TOC・各 zlib entry・PYZ の zlib stream、
  Inno Setup 6.7 の offset table（CRC）・`setup.e32` と `setup-0` の圧縮 block（各 chunk の CRC）・`setup-1` の
  `zlb\x1a` LZMA2 chunk と `TotalSize`）を読み、値のすべての出現が「range coder の出力だけの領域（LZMA1 圧縮
  block の本体、LZMA2 の LZMA chunk の packed data。chunk の並びが終端 marker まで正しいことを確認）」「完全に展開
  できる圧縮 stream の中で、展開後の bytes にその値がない」（どちらも圧縮 bytes の偶然一致）か「PyInstaller の
  非圧縮 entry の中（展開済み payload 側で別途検査・由来確認）」の場合だけ説明済みにします。LZMA2 の非圧縮 chunk
  は installer に入るファイルの bytes をそのまま持つため、同じ build の installer payload の複写の検査でその値が
  由来つきで説明済みの場合（複写の `utteran-gui.exe` の中で上記の構造により証明した値を含む。圧縮済みの exe の bytes は
  LZMA2 でそのまま格納されることがある）、またはその値を持つ複写のファイルがすべて自分で説明できる場合（deflate された ZIP
  member の圧縮 bytes の中にだけあり member の展開後にない、またはライセンス文書の著作権表示・固定 SHA の Rust
  通知のように scanner がそのファイルの文脈で blocking としない一致で、`THIRD_PARTY_LICENSES` は通知照合済みのとき
  だけ）に限り説明済みとし、それ以外は unexplained です（理由は固定コードで report に残します）。header・TOC・隙間・PE 本体・archive／`TotalSize` の後ろ・
  展開できない stream・展開後にも同じ値がある場合は unexplained で FAIL です。report には領域の種類と offset、
  説明できない場合の固定の理由コードだけを残します（`embedded_evidence`）。portable ZIP は各 member を読み出して staging の SHA-256 と直接照合し
  （`zip_sha256_mismatch`）、一致したときだけ staging の由来を引き継ぎます。component 名は build venv の
  distribution 記録、標準ライブラリの module 一覧、repo の追跡対象の名前にあるものだけを出し、それ以外は
  `other` にします。

## NOT_RUN

installer の install／uninstall、payload 展開、GUI 起動、新UI の実動作、native 推論、コード署名、
SmartScreen・Smart App Control・WDAC、WebView2、実 GPU、Setup によるプロファイル取得。実利用者 PC への
install は行いません。

## privacy と artifact

公開 repo の Actions artifact は誰でも見られる可能性があるため、exe、zip、生の build ログ、staging は
upload しません。upload するのは `report.json` と `privacy-report.json`（7日保持）だけで、内容は repo 相対名、
サイズ、digest、版、commit、固定 finding code、検査件数に限ります。PyInstaller payload と installer payload の
複写は runner の一時領域にだけ置きます。report に build root の絶対パスや Windows の絶対パスが入りそうな
場合、検査ツールは report を書かずに止まります。実 binary の開発用 upload は、タスクI（artifact privacy
検査）の成果と通知同梱の扱いが確立したあとで、別途オーナー承認を得てから検討します。

## 0.2.0 公開までの順序（提案）

1. #132 の Intel native 実機受入
2. D（第三者通知）、I（artifact privacy）、J（本書）などの差分レビューと必要な統合
3. 新UI既定化と 0.2.0 版番号の別承認
4. release candidate commit の固定
5. 同一 commit で dry run、verify、privacy、通知同梱を確認
6. 署名なしの残制約の明記と実機受入（install／起動／uninstall、Setup、GPU）
7. オーナー承認後に限り、実 release

既存の履歴や古い draft `v0.0.1` には触れません。

## 修正済み: portable ZIP のバックスラッシュ区切り（0.1.82）

初回の実 build（PR #136 の dry run）で、`build.ps1` が作る portable ZIP の、サブディレクトリ内の全エントリ名が
`icon\utteran.ico` のようにバックスラッシュ区切りでした。`build.ps1` は Windows PowerShell 5.1 で動き、その
`Compress-Archive`（Microsoft.PowerShell.Archive 1.0.1.0）は区切りに `\` を書きます。ZIP 仕様（APPNOTE 4.4.17）は
`/` を求めており、Windows の Explorer や Python の `zipfile` では読めても、ほかの展開ツールではフォルダにならず
`\` を含む1つのファイル名として展開されることがあります。

- 再現: `windows-2022` で `powershell.exe -File .\build.ps1` を実行し、ZIP の central directory のファイル名を
  正規化せずに読む（Python なら `ZipInfo.orig_filename`）
- 修正（0.1.82）: `Compress-Archive` をやめ、`System.IO.Compression.ZipArchive` でエントリ名を `/` 区切りにして書く。
  中身（全ファイル、空フォルダのエントリ、Optimal 圧縮）は従来どおり
- 確認: この dry run で `zip_backslash_separator` が出ないこと。検査自体は回帰検出のため残します

## 手動ビルドを置き換えるための残項目

- 実機での install、初回起動、Setup、uninstall（データ保持の確認を含む）
- installer payload の読み取り検査（固定の安全な extractor の選定）
- 実 binary artifact の privacy gate（タスクI）と通知同梱（タスクD）との接続
- 署名方針（現状は署名なし。`-SignCommand` の利用は別承認）
- runner image の Inno Setup が更新されたときの `INNO_SETUP_ISCC_SHA256` 更新（停止時のログで版と署名者を確認してから更新）

## 配布 payload の package と機能スモーク（0.2.0 スプリント3、#146 P0）

RC `457e87a` は、ファイル単位の検査をすべて通ったまま、profile 用 source に `pyproject.toml` が宣言する 6 package のうち 3 つしか
入っておらず、実機の Setup が import error で失敗しました。期待値を `installer.iss` や `build.ps1` と同じ一覧から作っていたためです。

- **宣言を期待値にする**: `tools/release_dryrun/source_packages.py` が `[tool.hatch.build.targets.wheel] packages` を読みます。
  `build.ps1` は portable に copy する package をここから取り、`installer.iss` が宣言の全 file を収録しなければ compile しません。
  dry run は portable ZIP の member、`installer.iss` の payload、実 install 後の tree のそれぞれを、宣言 package の repository 上の全 file
  （`__pycache__`・`*.pyc` を除く）と照合します（`zip_source_package_missing`、`iss_source_package_missing`、`installed_source_package_missing` 等）。
- **機能スモーク**（`tools/release_dryrun/dist_smoke.py`、`smoke-portable.json`・`smoke-installed.json`）: 実 portable ZIP を checkout の外へ展開した
  フォルダと、実 install 先のそれぞれで、`PYTHONPATH` 等を除いた環境の新規 venv に `uv sync --locked`（基本依存のみ）を行い、宣言 package が
  配布物のフォルダから import できること、CLI と worker の入口 module、`utteran --help`、`utteran devices --json` が動くこと、配布物が
  変わらないことを確認します。
- **負の対照**（`smoke-negative-control.json`）: 展開した portable から旧 RC と同じ 3 package を消したものは import error で失敗しなければならず、
  失敗しなければ job が失敗します（スモークが欠落を見つけられることを毎回確かめる）。
- 範囲外: profile の extras（torch・ctranslate2・pyannote 等）、GPU、モデル取得、GUI の Setup。これらは実機受入で確認します。

## native file の build path（0.2.0 最終限定修正、#146 P2-5）

`tools/release_dryrun/build_paths.py` が installer／portable の staging、両 exe の PyInstaller payload、portable ZIP、installer exe の
native file（`.exe`・`.dll`・`.pyd`・`.so`・`.pyc`、ZIP 内も）の ASCII・UTF-16 文字列から絶対パスを探し、出所別に数える:
`own_workspace`（この repository の CI checkout `<drive>:\a\Utteran\Utteran`、`--own-root`、native-dist の build root `C:\un`）、
`ci_runner`（他の GitHub runner の場所）、`upstream_other`（上流の build 機）。個人のホームフォルダ（`user_home`、runner の account と
Windows の既定フォルダを除く）と UNC のホスト（`unc_host`）は、この build のパスでは blocking、上流の file では `review` として数える
（上流の file は変更せずに同梱するもので、privacy gate が各 hit を上流の file に帰属させられなければ gate が FAIL する）。値は出さず、`build-paths.json`（件数と固定コード）だけを残す。
pin 済みの native ZIP は `release-inputs.yml` の job `native-assets` が digest 照合後に同じ分類をする（2026-12-21 のローカル実行では
4種 22 file、絶対パスのある 18 file はすべて `own_workspace`、blocking 0）。

