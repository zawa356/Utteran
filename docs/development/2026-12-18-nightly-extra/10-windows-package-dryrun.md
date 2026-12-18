# タスク J — Windows Installer / PortableのActionsビルド準備（0.2.0）

目的: #15/#105/#132。現行 `build.ps1` のWindowsアプリ配布生成を標準GitHub Actions上で再現する開発用dry run基盤を整え、0.2.0の最終ビルドを人手依存にしない。native-distributionを再生成するタスクではなく**アプリ本体**のInstaller/Portable。GitHub release公開、version切替、GUIの既定切替、実WindowsユーザーPCのinstallは実施しない。

## 基点
- zawa356/Utteran。#132 HEAD `9cfd27d6bb589dae779e1d82948b137a03c91e15`（0.1.81）、base branch `claude/project-thread-tmn57p`。この固定コミットから独立branchを作成し、PRのbaseは上記branch。先行A/B/C用seedや他のPRを取り込まない。既存branchのHEADが異なれば勝手に追従せず報告。

- branch例 `claude/windows-release-build-dryrun-20261218`。参照 `build.ps1`、`packaging/gui.spec`、`packaging/installer.iss`、`packaging/portable_runtime.py`、`packaging/README.portable.md`、`scripts/validate_inno_constants.py`、`docs/リリース手順.md`、`.github/workflows/ci.yml`（frontend-bundle-wheel等）、Native quality gate、#132のnative-dist。
- 所有: 新規 `.github/workflows/windows-package-dryrun.yml`、必要な専用 `tools/release_dryrun/` / `tests/test_release_dryrun.py`、`docs/release/windows-package-dryrun.md`。Dが通知同梱で編集し得る `build.ps1`、`packaging/installer.iss`、`packaging/gui.spec`、license/noticeファイルは本作業で**変更しない**。Iのprivacyツールも待たない。既存のbuild script不具合を見つけた場合は専用再現手順と修正案を報告し、共有ファイル無断修正はしない。

## J-1 Workflowの実装
1. 現行 `build.ps1` はlocked gui/build venv、Rust native safe-fs wheel、Inno Setup 6、PyInstaller、GUI exe内版確認、禁止推論module検査、installer/portable生成・SHA sidecarを持つ。repoの現行仕様に沿ってこれらを実行する最小workflow。Windows x64標準hosted runner1 job、明示timeout・concurrency・専用repo checkout/runner temp、既存actionの固定commit SHA・read-only permissions。PRは本workflow/専用helper/testの変更に限定して起動（既存4/5 workflowは変更しない）、必要なら安全な将来的なworkflow_dispatch手順を文書化。release/tag/pushやwrite token/secret、signing/attestation/環境credential、`pull_request_target`禁止。既存locked dependencies/indexを維持。Inno Setupの固定版・公式出典・digestを確認して取得するか、runnerにある固定コンパイラを版確認して利用。不明なlatest、無検証installer、第三者配布スクリプトは不可。安全に入手できなければBLOCKED。
2. frontendのnpm ci・audit:prod・buildを既存CI手順で先行し、`src/utteran_gui/web-next/index.html` の存在を確認。現行gui.specはnext assetsが存在する場合のみ同梱することに注意。新UI bundle不在を成功としない。Rust toolchain・Cargo.lock・native wheel・PyInstallerの固定版確認、Python 3.11/3.12の製品条件に沿う。CI環境の依存を本体ソースに無断変更しない。署名なしの開発用build、SAC/WDAC未対応を明示。
3. `build.ps1`を隔離checkoutから通常paramsで起動し、dist/releaseのinstaller EXE・portable ZIP・各SHA-256 sidecarを実生成。versionは固定基点0.1.81のまま、pyproject/EXE metadata/installer versionと出力名が一致、sidecar digestが実物と一致。stagingの正確なfile inventory、PyInstaller分析結果・bundle内部の新UI資産、safe-fsネイティブwheel/pyd、現行GUI/inference分離（core Pythonソース同梱と推論frameworkバイナリ同梱を区別）を検査。EXE/DLLが存在しているだけでは正常起動とはしない。既定の起動・新UI移行・legacy除去は許可しない。
4. Portable ZIPを安全に読んで必要なroot構成・setup.ps1・uv.lock・src適切配置・README・実バンドルを検証。インストーラーは生成・PE版/size/hash・staging/installer.iss収録ルールの照合まで（実install/uninstall、registry更新、SAC、ユーザーデータ削除はしない）。可能なら固定安全extractorによる読み取りのみ、未実施は明記。署名・Windows SmartScreen・WebView2・実GPU・Setup実取得はNOT_RUN。
5. 公開repoのActions artifactは閲覧可能になり得るので、本タスクでは**exe/zip、raw build logs、build stagingをuploadしない**。匿名化した構造検査サマリ・hash/size・対象版/commit、CI run URLと短命なredacted reportのみ許可。Iの成果との統合レビューで実artifactのprivacy gate・通知同梱・正式publish条件が確立してから、開発用binary artifact uploadを別途承認する。CI内でも自動的に派生ファイル名/absolute path/秘密を出力しないよう留意。stream/ログは既存の安全な出力・要約とし、秘密をmaskせず出力する仕組みを追加しない。
6. 将来の0.2.0公開順を明確化する: #132 Intel native実機受入 → D/I/J等の差分レビュー/必要な統合 → 新UI既定・0.2.0版の別承認 → 固定release candidate commit → 同一commitでdry run/verify/privacy/通知を確認 → 署名なしの残制約と実機受入 → owner承認後だけ実release。既存履歴や古いdraft v0.0.1は触らない。手動ビルドの代替に必要な前提/実機の残項目を短い文書に整理する。

## J-2 テストと完了条件
- helperの正常/不正version/hash sidecar/不足file/余計な推論runtime/next-ui欠損/誤platform/source manifestなどを合成データで回帰テスト。破損・未生成なら成功にしない。action workflowのYAML/permission/固定actions/条件を静的検証。
- 可能ならWindows Actionsで1回、実際のbuild.ps1によるinstaller/portable生成と全チェック、実ファイルサイズ/hash、CI success/失敗箇所・エラー固定コードを報告。runner未割当や公式toolchain取得失敗は対照根拠を残す。定義したworkflowが存在するだけでbuild成功とはしない。正常install、GUI実動、native推論はNOT_RUN。
- 新規workflow・検証helperとテスト・実行結果/残項目、#15へPRリンク。0.2.0の正式バイナリはまだ生成・公開された扱いにしない。D/Iとの最終接続はオーナーが後で指示する。

## 全タスク共通制約（A〜Dと合わせて10並列）

- 本書はこの1タスクの正式作業範囲。オーナーがClaudeタスクを開始することにより本書の限定先行範囲を承認する。製品採用、共有設計変更、実機受入、他Issueの完了、次期版番号、0.2.0 Releaseは別承認。独立タスクのため他9本を待たない、統括しない、他タスクのブランチや結果を取り込まない。実装中に設計判断の追加が必要な場合は選択肢と実証根拠を記してレビュー待ちにする。
- リポジトリの現在のAGENTS.mdを読み、固定基点・PR base・HEAD/cleanを確認。専用clone/worktree/一時root/独立branchを使用する。既存branch名の衝突時は固有suffix。先行作業は版据置（0.1.81、#132ベース）。pyproject/uv.lock/版/変更履歴・共通製品コードは担当範囲外。固定seedのブランチ、#132、#117、#116、#119、#120、#123および他タスクのbranchへのpush・merge・rebase・force-push・Ready化・auto-merge・Release/tag・Issue closeは禁止。
- Windows/GPUユーザー実機、既存root、VPN、LAN、アカウント、Computer Use、資格情報に触らない。cloud CPU/合成fixture・必要ならGitHubの標準hosted runnerのみ（少数jobの既存PR CIまたは本書で許可する開発用workflow）。gated model、HF token探索・同意代行、個人ファイルや利用者データ、モデル/音声/転写/ログのcommit・public upload不可。試験用の匿名取得可能で版/revision/hashとライセンスを確認できる非機密小型モデル・OSSを必要なものだけ専用一時領域へ取得可。認証が必要、規約や出典不明、ネット接続不良ならNOT_RUN/BLOCKED。
- 外部実行・依存の公式出典を確認し固定。実験依存は専用venv（固定版・再現手順）だけに入れ、製品lock/依存indexを変えない。クラウドGPUや従量課金runner、有料API、追加credit購入を禁止。既存CIの重複起動を避け、実験は最小代表構成・有限timeout・有限リトライで打切る。PR CIは原則最終差分をまとめて1回、失敗時は具体原因で必要な修正のみ。10並列に伴うrunner待ち/割当失敗は製品不具合と区別。
- privacy: 既存AGENTS.md/scan/secret検査のルールを厳守。外部の生ログやモデル・出力値・ユーザー名/メール/絶対パス/UUID/秘密値は公開しない。GitHub投稿は匿名化集計・固定code、CI URL/版/commit digest、再現手順のみ。archiveの未知形式・観測不能はPASSにしない。公開済み資産の削除/差替、履歴書換えはオーナー承認。
- ローカルで対象テスト、ruff check/format、必要なmypy、uv lock --check、pytest -m "not requires_model"、関連schema/BOM/分割、public_history_scan worktree/delta（各PR基点から）等の既存品質ゲートを可能な範囲で通す。基点で既存の失敗があれば対照確認し、実数・根拠・残件を記す。CI/全体試験をskip化・削除・緩和してPASSにしない。研究専用testsが通常testpaths外なら個別実行も明記する。
- 完了: 独立Draft PR 1件（別タイトル・別branch）、本文に本書URL、基点/HEAD、専用ファイル、試験コマンド/結果/CI run URL、実測とmockの区別、NOT_RUN/CONDITIONAL、リスク/統合時の判断を記す。関連正本IssueにはPRリンク・匿名化要約を1回記録し、レビュー待ちで停止。P0/P1・担当外の不整合・承認事項は限界を明記する。実機は未実施、未確認を合格としない。過剰品質防止#17を維持し、無関係な改善・機構の増築を避ける。
