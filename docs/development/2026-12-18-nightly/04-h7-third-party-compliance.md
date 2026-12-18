# 夜間独立タスク D — 0.2.0 H7 第三者ライセンス・配布物通知の準備

目的: #125 / #8 / #15 / #16。公開済みnative配布と、0.2.0で予定する実際のinstaller/portable/source/UI bundle等について、第三者コンポーネントの上流原本、実ファイル、再配布条件、必要な通知を照合し、必要最小の通知文書同梱修正と配布検証を独立Draftにする。正式公開・H7完了判定は別とする。#125の「H6中は作業しない」は今回の先行準備の範囲だけ読み替える。法的判断を要する点を未確認のまま承認扱いしない。

## 基点・所有範囲
- zawa356/Utteran、固定基点 #132 **9cfd27d6bb589dae779e1d82948b137a03c91e15** (0.1.81)、実ブランチ `claude/project-thread-tmn57p`。独立作業branch例 `claude/h7-license-20261218`。Draft PRのbaseは #132 の既存branchで、HEADが固定値と異なれば無断追従せず報告する。この指示書は別branchに置いてあるためURLから読む。D1用seedや他タスクを取り込まない。
- 主な参照: #125、#132 [公開報告](https://github.com/zawa356/Utteran/pull/132#issuecomment-7806382728)、#8、#16、`THIRD_PARTY_NOTICES.md`、`tools/native_licenses/`、`tools/native_dist.py`、`docs/native配布資産手順.md`、`src/utteran_contracts/native_catalog.py`、実際のpackaging/workflow、`uv.lock`、`frontend/package-lock.json`、本体LICENSE。
- 新規 `docs/release/0.2.0-third-party-compliance.md`（照合表・根拠）、必要なら通知原本/同梱手順用の専用dir・`THIRD_PARTY_NOTICES.md`・既存installer/portable出力の通知同梱箇所とそのテストのみ変更可。実製品の処理、native pin/既存公開asset、native pack/verifyの信頼契約、依存lock、version、本体LICENSE、SAC/署名、全面README/サイト改修、公開リリースは変更しない。既存公開native ZIPに不整合が出たら、修正・再公開の前にオーナーへ判断を返す。既存公開資産の削除/差替え禁止。

## D-1 実際の配布表の作成
1. まず0.2.0で想定されるソース配布、Windows installer/portable、本体wheelやWebView bundle、公開native ZIP 4 variants、Setupでユーザー領域へdownloadする資産を区別する。実際のbuild/pack script、lock、PE import、manifest・wheel metadata等で「同梱、静的リンク、実ファイル、OS/driver提供、ユーザー公式取得、開発/CIのみ、未確定」を記録。未作成installerは未作成と明記し、計画を配布実績としない。公開済みtag `native-whisper-cpp-v1.9.2-r1` の4 ZIPについて匿名で取得し、固定catalogのarchive size/SHA-256/manifest sha、manifest file setを既存verifyで実物照合。できない場合はBLOCKED/NOT_RUN、開発Artifactで実物の代用をしない。Windows実行はNOT_RUN。
2. #132のnative限定調査を重複してやり直すのではなく独立照合: whisper.cpp v1.9.2固定commit、ggml/YaRN、Khronos Vulkan-Hppヘッダ、OpenVINO 2026.2.1ヘッダ、Utteran patch、選択したstb/miniaudio等の条件について、実バイナリ/ビルドフラグと公式固定ソースLICENSE/NOTICE/著作権表示を比較。既知の同梱外VC++/vulkan-1.dll/openvino.dllを同梱扱いしない。公開ZIPの原本相当のlicense/notice/全文、ライセンス選択根拠を確認（単に SPDX名が一致では不可）。#132で同梱した原本/通知ファイルの不足、有効な説明URL等を明記。
3. 本体配布で実際に含まれるfrontend runtime/transitive dependency（production bundle）、Python packages/wheels、native Rust/ライブラリ、Python埋込runtime、Windows redistributable等をpack結果と照合。依存のlockすべてを無意味に網羅せず、出荷対象・リンク・再配布対象を抽出し、第三者ファイルとして必要なnotificationを根拠と対応付ける。faster-whisper/CT2/PyTorch/pyannote/OpenVINO/CUDA等を同梱する場合のみ各実版の法的条件を原典から確認。Setupによる公式downloadは別欄。SDK全体/driver/VC++ redistributableやCUDA部品を許諾不明のまま追加しない。
4. FFmpegは実際の配布元・版・build options/configuration（LGPL/GPL/nonfree）、Utteran同梱か利用者取得か、配布時の通知・ソース提供等の条件を分離。モデルのlicense/model card/gated条件もcodeと別。community-1等の重みや認証情報を配布しない。実際の取得方式、変換物と元モデル、表示義務、同意手順を記録。法的・契約的不明点は「要オーナー判断/要上流確認」とし、採用や再配布を独断で宣言しない。
5. 根拠は公式上流の固定tag/commitのLICENSE/NOTICE、version-specific公式redistribution terms、registry wheel metadata等。URL、版・revision、確認日、対象file、条件と遵守方法を表にする。二次サイトや既存noticeだけで結論を出さない。原典未取得はそのまま明示する。外部ネットワーク不可ならローカル根拠と不足リストに限定。生の機密値は記録しない。

## D-2 限定実装と検証
- 必要な通知文書/原本を本体の実配布物へ同梱する最小変更を提案・実装。通知に実際含まれる版と出荷形態の対応を付ける。ビルド時の開発ツールのみを過剰に列挙しない。ライセンス原本は上流の許諾・記載条件に従い必要なもののみ、変更を加えない。既存配布ファイルの名前やpinを変更しない。
- installer/portableをcloud CIで既存の開発用・非公開artifactとして生成できる場合のみ、既存手順/権限で生成→archive contents→notice/hash→privacy scanを行い、結果を固定候補と紐づける。実配布形式が未確定なら無理に別形式を新設せず、既存packagingの変更とsynthetic fixtureによるテストを優先。CIのrelease workflow・write permission・公開機能は起動しない。
- 通知欠損・余計なファイル・gatedモデル・資格情報・実ユーザー情報を検出する既存scan/テストを優先。必要なら小さな回帰試験。大規模なSBOMサービスや新規CI gate、公開history書換・旧release監査は#16の別作業であり今回は行わない。実際のarchiveの検査をできない限り完了と称さない。
- #125のチェック項目に対して PASS / CONDITIONAL / BLOCKED / NOT_RUN を表にまとめ、同梱物一覧、upstream根拠、遵守手順、実配布未確認・owner判断が必要な項目、0.2.0公開を止める重大な未確定事項を明示。既存ソースライセンスの変更・配布不可の資産の追加・利用条件への同意は無断で行わない。SAC/WDAC、全面ドキュメント更新、Intel実機受入は対象外。
- 完了時に #125 へPRリンクと「公開前の残判定」をコメントし、#8/#16は参照先に留める。native公開資産の差替、main統合、Ready、タグ/Release、H7の完了は別承認。

## 作業ルール（4タスク共通・必読）

- この指示書が当該作業の担当範囲の正本。Issue #112/#99 の「D1-B未承認」は、今回の限定先行実装のみ対象として読み替える。D1-B全体の製品採用・D2の実並列・D4・版決定は承認されていない。実装上の設計判断が本書を越える場合は、代替案・理由・具体的な差分とともにレビュー待ちにする。独立タスクに統括・統合作業を依頼しない。他のClaudeスレッドの状況・返答・成果物を待たない。
- 自分の独立clone/worktree・独立branch・一時rootのみ使用。GitHubに既存の同名ブランチがあれば、上書きせず固有suffixを付ける。指示と現行AGENTS.mdを読み、開始時にHEAD/基点とclean treeを記録。共有作業ツリーの改変、main push、他PRへのpush、force-push、共有branchのrebase、merge、Ready化、auto-merge、既存Issueのclose、tag/release・公開assetの変更を禁止。他タスクの差分をcherry-pickしない。既存の完成済み試験や証拠は保全する。
- 先行作業のため、この単位は例外として **版据置（0.1.81）**。pyproject/uv.lock/変更履歴の版更新、製品の既定経路、public API/DB/schema/GUI/Setup、実機受入状態を変更しない。依存の変更は原則禁止。必要なら一時環境の固定依存で検証し、採用条件のみ報告する。各タスクの許可範囲が優先。AGENTS.mdの他の安全・品質・privacy規則は維持する。
- Windows実機、ユーザーPC、Computer Use、Playwrightでの実機操作、VPN・LAN・資格情報・既存データrootにはアクセスしない。GPU、実機受入、gated model、利用条件の同意を代行しない。公開・匿名取得可能かつライセンスと固定revision/hashの根拠を確認できる非機密の小型試験モデルのみ、必要に応じ一時領域へ取得可能。取得不能なら模擬試験とNOT_RUNで報告。認証token・既存モデルcacheを探さない。秘密/録音/文字起こし/絶対パス/UUID/生ログをGitHubやCIに出さない。試験は合成fixture・専用一時rootを使用する。モデルやビルドartifactをcommitしない。
- 性能や安全性を推測でPASSにしない。実測・mock・静的検証・NOT_RUN・BLOCKEDを分ける。CIの失敗は固定基点での対照やログで原因を確認し、試験削除・skip化・continue-on-error・gate緩和・広いprivacy例外で回避しない。runner枯渇や通信停滞は有限リトライ後停止。既存CIを無断で拡大しない。
- 完了条件: 担当コードと回帰テストを実装し、対象テスト、ruff check/format、mypy（Linux/Win32）、uv lock --check、pytest -m "not requires_model"、関連schema/BOM/分割等AGENTS.mdの既存品質ゲート、公開前 worktree/delta scan を可能な限り実施。固定HEADに対する既存CIを確認し、未完了を明記する。GitHub Actionsは通常のPR CIで足りる範囲を優先。モデル/OS/runnerの理由で未実施なら事実を記録。過剰な網羅監査や無関係な改善は行わない（#17）。
- 結果は自分の独立Draft PR 1件に記録。PR本文に基点SHA・HEAD・指示書URL・担当ファイル・実装内容・安全境界・再現コマンド・テストの実数・CI run URL・失敗/skip/NOT_RUN・残課題・後段統合手順を記す。関連Issueには1回、PRへのリンクと匿名化した結論のみを追記。P0/P1や基点の不整合、担当外変更が必要な場合は停止して具体的根拠を報告。CIが緑でもレビュー待ちで停止する。期限を埋めるための追加開発をしない。ユーザー不在時に承認を前提とした公開や費用発生操作を行わない。
