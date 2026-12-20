# 配布artifactのプライバシー検査（`tools/public_artifact_scan.py`）

関連: #16（公開前の機密検査）、#125（0.2.0 配布物の確認）、#15。
指示書: `docs/development/2026-12-18-nightly-extra/09-artifact-privacy-scan.md`（@58e04bf）。

`tools/public_history_scan.py` / `public_history_delta.py` は Git の object・diff・commit
message を検査する。native ZIP、wheel、source archive、installer / Portable、ビルドの
staging directory は Git の外で作られるため、そちらでは検査されない。このツールはそれらを
読み取り専用で検査し、検出値を一切出力しない報告を作る。

このツールは検査だけを行う。既存 Release の変更・削除・再公開、CI への組み込み、
ライセンス通知（タスクD）、ビルド手順（タスクJ）は範囲外。

## 使い方

```
python tools/public_artifact_scan.py --input <artifact> [--input <artifact> ...] \
    [--expect-sha256 <hex> ...] [--report <temp-dir>/report.json] [--fail-on-findings]
```

- `--input` はローカルの file（ZIP / wheel / tar / tar.gz / tar.bz2 / tar.xz / PE など）か、
  明示したステージング directory。複数指定できる。ネットワーク取得はしない。
- `--expect-sha256` は `--input` と同じ数・同じ順で指定する。一致しなければ検査せず拒否する
  （対象セットの固定識別。下の例を参照）。
- `--report` は値を含まない JSON。入力 directory の中には書けない（`report_inside_input`）。
- 依存は標準ライブラリだけ。`uv run --no-project python ...` でも動く。

| exit | 意味 |
|---|---|
| 0 | clean（全入力を読み切り、blocking 所見なし）。`--fail-on-findings` なしなら blocking でも 0 を返し、報告だけを出す（既存 scanner と同じ） |
| 1 | blocking 所見あり（`--fail-on-findings` 指定時） |
| 2 | incomplete（読めない部分がある。blocking がなくても合格にしない） |
| 3 | 入力拒否・エラー（`input_is_link`、`sha256_mismatch`、`usage`、`internal_error` など固定コード） |

## 出力の匿名化

- 検出値、生の member 名、絶対パス、入力ファイル名、例外本文は stdout / stderr / report の
  どれにも出さない。argparse のエラーも引数を引用せず `code=usage` だけを出す。
  stdlib の warning（member 名を含むことがある）は検査中は抑止する。
- 入力は `in1`、`in2`…、entry は artifact 自身の並び順での位置 `e<N>`（nested は
  `e<N>/e<M>`）で示す。directory 入力は名前順に走査した位置。
- 各入力について artifact 全体の SHA-256 とサイズを出す（機密値の hash ではない）。
- 所見は `category` / `detector` / `severity`（`blocking` / `review` / `info`）/ `count` と、
  どこで見つかったか（`name`、`content`、`link-target`、`archive-comment`、`entry-comment`、
  `central-extra`、`local-extra`、`member-trailing-data`、`member-excess-data`、`archive-gap`、`tar-metadata`、
  `tar-header`、`tar-padding`、`trailing-data`。生 bytes 系は UTF-16LE 版に `-utf16le` が付く）だけ。

## 検査内容

既存 `public_history_scan.py` の `PATTERNS`、placeholder 判定、reviewed fixture の
exact `(path, blob)` 判定、path 分類（media / `.env` / transcript 候補 / `.ts`）をそのまま
読み込んで使う。既存 scanner と allowlist は変更しない。

対象:

- entry 名（path 分類 + 名前文字列への PATTERNS）
- 中身の生 bytes（UTF-8/ASCII とバイナリ中の可視文字列）と、UTF-16LE として読んだ 2 通りの
  境界（Windows の PE resource / wide string 向け）
- archive comment、entry comment、tar の pax header
- member の読み取りでは通らない構造上の bytes（#140 レビュー P1 で追加）:
  - ZIP: central directory と local file header 両方の extra field、圧縮 stream の終端より後で
    member 領域内に残る bytes、宣言サイズを超える展開データ、member 間の隙間、central directory と
    end record の間。上限・暗号化・エラーで読まなかった member は構造確認のために再展開しない
    （既に incomplete）。再展開には展開量の上限と入力ごとの時間上限をかける
  - tar: header block（pax / GNU long name の block、未使用部分を含む）、data 後の padding、
    member 間の隙間、最後の member より後（圧縮 tar では展開後の終端以降と、圧縮 stream の後の生 bytes の両方）
- nested ZIP / tar（最大深さ 3）

artifact 用に追加した分類（名前の完全一致か拡張子だけ。既存判定を弱めることはない）:

| detector | severity | 対象 |
|---|---|---|
| `git-directory` | blocking | `.git` 配下 |
| `credential-file-name` | blocking | `id_rsa` 等、`.netrc`、`.pypirc`、`.npmrc`、`.git-credentials`、`.pfx` / `.p12` / `.jks` / `.keystore` |
| `media-content-signature` | blocking | 中身が RIFF WAVE/AVI、FLAC、Ogg、ID3、MP4 系、Matroska（名前に依らない） |
| `traversal-name` / `absolute-name` / `windows-reserved-name` / `control-char-name` / `duplicate-name` / `case-collision-name` | blocking | 展開時に危険、または別 entry を隠せる名前 |
| `directory-entry-with-data` | blocking | 名前が `/` で終わる（directory 扱い）のに中身を持つ ZIP member。中身も通常の file と同じく検査する |
| `declared-size-mismatch` | blocking | ZIP member の展開長（stored は格納長）が宣言サイズと違う。宣言サイズを超えた部分も検査する（`member-excess-data`） |
| `key-or-certificate-file` | review | `.pem` / `.key`（CA bundle の可能性があるため。中身の秘密鍵は `private-key` が blocking） |
| `database-file` / `log-file` / `cache-directory` / `job-directory` | review | `.db` / `.sqlite*`、`.log`、`__pycache__` 等の cache、`jobs/` 配下 |
| `model-weights-file` / `image-file` | review | `.gguf` / `.safetensors` / `.onnx` / `.pt` 等、`ggml-*.bin`、画像 |
| `link-entry` / `special-entry` / `encrypted-entry` | review | symlink / hardlink / junction（追わない。link 先文字列だけ検査）、FIFO 等、暗号化 entry |
| `tar-owner-name` | review | tar header の uname / gname が空でも `root` でもない（値は出さない） |

### false positive の区別（`info`、非 blocking だが件数は残す）

| detector | 条件 |
|---|---|
| `test-placeholder:*` | 既存 scanner の placeholder 規則（`<user>`、`example.com` 等、値全体で判定） |
| `ci-runner-user-path` | ユーザーパスの account が GitHub hosted runner の `runner` / `runneradmin` と完全一致 |
| `license-copyright-email` | license / notice / copying 系の名前か `licenses/` 配下の file で、かつ同じ行に `Copyright` / `(c)` / `©` がある mail address。名前だけ、または同じ行に著作権表記がない場合は blocking のまま |
| `reviewed-synthetic-media` | 既存 manifest の exact path + git blob と一致する合成 fixture（archive 内の相対 path が repo の path と完全一致する場合だけ） |
| `typescript-source-path` | `.ts` が NUL なし UTF-8 の TypeScript（既存規則） |
| `pinned-license-notice-email` | 0.2.0 スプリント2。ファイル名が `COPYRIGHT-library.html` と完全一致し、かつ中身の SHA-256 が `PINNED_NOTICE_SHA256`（Rust std 1.97.0、`packaging/third_party/manifest.json` の `sysroot_files` と同値であることを試験で確認）と一致する file の、生 bytes の mail address だけ。同じ file の他の detector、別の bytes・別の名前・UTF-16LE view は通常どおり（別 email や token は blocking のまま、回帰試験あり） |
| `empty-deflate-directory` | 0.2.0 スプリント2。`/` で終わる ZIP member で、宣言サイズ 0、deflate、member 領域（16 bytes 以下）がちょうど1個の完結した空 deflate stream（展開長 0、stream が領域内で終わり、後ろに bytes がない）。.NET `ZipArchive`（`build.ps1`）が空フォルダをこの形で書く。中身・余剰・stored の bytes がある directory 名 member は `directory-entry-with-data` で blocking のまま |

広い allowlist、名前だけの例外、原本の許可を理由にした除外は作らない。

## 上限と incomplete の理由コード

既定値（`Limits`）: entry 数 100,000、1 entry 256 MiB、入力ごとの総読み取り 4 GiB、nest 深さ 3、
圧縮率 200 倍超かつ展開後 16 MiB 超で読まない、入力ごと 900 秒。展開は常にメモリ内で、
ディスクには書かない。

| コード | 意味 |
|---|---|
| `entry_too_large` / `total_size_limit` / `entry_count_limit` / `compression_ratio_limit` / `nest_depth_limit` / `time_limit` / `decompression_limit` | 上限で読まなかった（`decompression_limit` は構造確認のための再展開が上限を超えた場合） |
| `encrypted_entry` / `unsupported_compression` / `corrupt_entry` / `archive_malformed` | 暗号化・未対応圧縮・CRC 不一致・壊れた archive |
| `archive_prefix_data` / `archive_trailing_data` | ZIP の先頭 local header より前、end record より後に bytes がある（zipfile が読まない部分） |
| `archive_layout_unverified` / `tar_layout_unverified` | member の位置・data descriptor・圧縮 stream の終端・central directory の並びを確認できない、重なりがある、未対応圧縮方式の member 領域、GNU sparse member |
| `unsupported_archive_format` / `unsupported_compressed_format` | 7z / RAR / CAB / OLE(MSI) / 単体 gzip・bz2・xz・zstd |
| `pe_overlay_not_extracted` / `pyinstaller_archive_not_extracted` / `inno_setup_not_extracted` / `nsis_not_extracted` / `embedded_7z_not_extracted` / `packed_executable` / `pe_malformed` | PE の中に展開していない payload がある |
| `special_file` / `link_unreadable` / `entry_unreadable` / `directory_unreadable` | directory 入力で読めなかった |

拒否（exit 3）: link / junction の入力、通常 file でも directory でもない入力、filesystem root・
home・home の祖先、`UTTERAN_DATA_ROOT` と重なる directory、`sha256_mismatch`、
検査中に入力の SHA-256 が変わった（`input_changed_during_scan`）。

## 形式別の coverage

| 形式 | 状態 |
|---|---|
| ZIP / wheel / nupkg / docx 等（stored, deflate, bzip2） | 名前・中身・extra（両 header）・圧縮 stream 後の残り・member 間と central directory 後の隙間を読む。lzma 等その他の圧縮方式は中身は読むが member 領域の残りを確認できないため incomplete |
| tar / tar.gz / tar.bz2 / tar.xz（ustar magic、または圧縮 stream が tar として開けるもの） | 名前・中身・pax header・header block・padding・隙間・終端以降（展開後と圧縮 stream 後の両方）を読む。magic のない古い v7 tar は平文の file として生 bytes を検査する |
| staging directory | 名前順に全 file を読む。link / junction は追わない |
| PE（DLL / EXE、overlay なし、または Authenticode 証明書だけの overlay） | 生 bytes と UTF-16LE の文字列を読む。中身は圧縮されていないため complete 扱い |
| installer / Portable の PE（Inno Setup、NSIS、PyInstaller、7z SFX、UPX、overlay あり） | 生 bytes の文字列検査はするが **binary content incomplete**（exit 2）。中の file は展開しない |
| 7z / RAR / CAB / MSI / 単体 gzip 等 | incomplete（未対応形式） |

installer を実行して展開することはしない。信頼済み extractor（innoextract、pyinstxtractor 等）は
導入していない。将来導入する場合の条件: 公式出典・固定版・hash を確認して専用 venv / 一時領域に
置く、ダウンロード実行を必須にしない、専用の空 root に展開して path（traversal・絶対・予約名・
link）を検証、時間とサイズの上限、展開後の file 一覧と sizes を installer 側の情報と照合、
installer 自体は実行しない。署名があることはプライバシー上安全である根拠にならない。

**installer / Portable を出す前は、同じビルドの staging directory（PyInstaller の出力 directory、
Inno Setup に渡す前の配置）をこのツールで検査する。** installer そのものの検査は raw 文字列の
補助確認であり、それだけで「全部確認済み」とはしない。

## 対象セットの固定識別と実行例

native ZIP は `src/utteran_contracts/native_catalog.py` の固定 digest で入力を固定する:

```
python tools/public_artifact_scan.py \
  --input utteran-whisper-cpp-v1.9.2-win-amd64-cpu.zip --expect-sha256 e28db1f1ecffbd9081b191ec3f1aa31fb33a575189ca0cd1d10dd4b191b3f59a \
  --input utteran-whisper-cpp-v1.9.2-win-amd64-vulkan.zip --expect-sha256 29d6dd50b3d41894048abdce58ebbb972d45d67ed750d2d60f3ac7df29297115 \
  --input utteran-whisper-cpp-v1.9.2-win-amd64-openvino.zip --expect-sha256 c9bba8b7ac71cea45f9b83af4cf2e8f03f96677103713e78f6b34b1284867b74 \
  --input utteran-whisper-cpp-v1.9.2-win-amd64-openvino_vulkan.zip --expect-sha256 8cc64dc1824691ddc7ba8909dd164b71adff095533c6b7617a1253bcd0630ff4 \
  --report "$RUNNER_TEMP/artifact-scan.json" --fail-on-findings
```

### 0.2.0 build への接続手順（提案。CI workflow はこの PR では変更しない）

1. ビルド後、upload 前に staging directory を検査する（`--input dist/<staging>`）。
2. Portable ZIP、source archive（`git archive`）、wheel、native ZIP を `--expect-sha256` 付きで検査する。
3. installer は検査して exit 2（incomplete）になることを確認し、1. の staging 検査が同じビルドで
   clean であることを根拠として記録する。
4. exit 0 以外は upload しない。report は runner の一時領域に置き、公開 artifact には入れない。
   PR / Issue には summary と `counts_by_detector`、入力 SHA-256、CI run URL だけを書く。

CI に入れる場合の例（オーナー統合時の提案）:

```yaml
      - name: Scan release artifacts (value-free)
        run: >
          uv run --no-project python tools/public_artifact_scan.py
          --input dist/staging --input dist/portable.zip
          --report "${{ runner.temp }}/artifact-scan.json" --fail-on-findings
```

### redacted report の確認手順

1. `verdict` と各入力の `status` / `unknown` を見る。`incomplete` は合格ではない。
2. `summary.counts_by_detector` で blocking / review / info の内訳を見る。
3. 個別の所見は `findings[].input` / `entry` で場所を特定する。entry 名を確認する必要があるときは、
   オーナーの手元だけで artifact を一覧する（例: ZIP は
   `python -c "import sys,zipfile;[print(i,n) for i,n in enumerate(zipfile.ZipFile(sys.argv[1]).namelist(),1)]" <zip>`）。
   その出力や値を Issue / PR / CI log に貼らない。
4. 誤検出と判断した場合も、このツールに allowlist は足さない。既存 manifest の exact
   `(path, blob)` 例外の手続き、またはオーナー判断として記録する。

## 実測（2026-12-18、cloud CPU、基点 #132 HEAD 9cfd27d）

- Release `native-whisper-cpp-v1.9.2-r1` の 4 ZIP を匿名で取得。SHA-256 とサイズは
  `native_catalog.py` の固定値と一致、`tools/native_dist.py verify --sha256` も 4 件 verified、
  各 `manifest.json` の SHA-256 も固定値と一致。
- 4 件とも `verdict=clean`、`status=complete`、所見 0 件（blocking 0 / review 0 / info 0）。
  entry 10 / 10 / 11 / 11、PE 22 件は overlay なしで raw 文字列検査。所要約 29 秒。
- 参考: 同じ基点の `git archive`（tar.gz と zip）は 2 件とも complete、blocking 0。review 3,506 件の
  大半は `media-path-in-content`（コード中の拡張子参照）、info 490 件は placeholder・TypeScript・
  reviewed fixture。
- 2026-12-19 再レビュー（P1: 中身のある directory 名 member・宣言サイズ照合、P2: 再展開の上限）対応後も、
  4 ZIP と `git archive` の結果は下の行と同じ。
- 2026-12-19 レビュー P1 修正後の再実行: 4 ZIP は `--expect-sha256` 照合のうえ同じく clean・complete・
  所見 0。`git archive` は complete・blocking 0、review 3,741（tar header の raw 検査分が増加）。

## 既知の限界

- ZIP の先頭・末尾の余分な bytes は読まずに incomplete として報告する（SFX の stub 等を想定）。
- tar header の raw 検査は名前の検査と重なるため、同じ値が `name` と `tar-header` の両方で数えられることがある（件数は増えるが判定は変わらない）。
- UTF-16BE の文字列は検査しない。1 entry 256 MiB を超えるものは incomplete。
- directory 入力は読み取り前後の digest 比較をしない（file 入力はする）。走査中に link へ
  差し替えられる競合は、各 file を `O_NOFOLLOW` 相当で開くことで抑えているが完全ではない。
- reviewed fixture は archive 内の相対 path が repo の path と完全一致する場合だけ一致する。
  `git archive --prefix=...` の archive では blocking になる（例外を広げない方針）。
- entry 番号は artifact 内の並び順で、検査ごとに安定するが名前の代わりにはならない。
- installer / PyInstaller の中身、旧 Release 全体、未生成の installer / Portable は未確認。#16 は完了扱いにしない。
