# タスク I — 配布artifactのプライバシー検査（0.2.0）

目的: #16/#125/#15。Git tree/privacy history scanの対象外となる公開native ZIP・installer/Portable/source archive等に対し、内容とファイル名を安全に読み取り、機密値を出力しない実用的な検査CLIを追加する。既存Releaseを直接変更しない。Dはライセンス通知文書、Jはビルド手順担当。本タスクは配布物の検査だけ。

## 基点
- zawa356/Utteran。#132 HEAD `9cfd27d6bb589dae779e1d82948b137a03c91e15`（0.1.81）、base branch `claude/project-thread-tmn57p`。この固定コミットから独立branchを作成し、PRのbaseは上記branch。先行A/B/C用seedや他のPRを取り込まない。既存branchのHEADが異なれば勝手に追従せず報告。

- branch例 `claude/release-artifact-privacy-20261218`。既存 `tools/public_history_scan.py`、`tools/public_history_delta.py`、`tools/public_scan_reviewed_media.json`、`tests/test_public_history_scan.py`、#132 `tools/native_dist.py` / native release manifest、`docs/リリース手順.md`、#16を参照。
- 所有: 新規 `tools/public_artifact_scan.py` と必要な専用helper（既存scannerの判定規則は再利用するが変更しない）、`tests/test_public_artifact_scan.py`、`docs/release/artifact-privacy-scan.md`。build.ps1、installer.iss、gui.spec、notice、既存privacy/history gate・reviewed_media allowlist、CI workflowは変更しない。他タスクとの衝突回避。将来CIの接続はオーナー統合。

## I-1 検査の仕様
1. 入力: 明示ローカルfile（ZIP/source archive/wheel/tar.gzなど実際の配布形式）、明示ステージングdirectory、またはinstaller等の取得済みPE。読み取り専用。入力は指定されたrootだけ、ネットワーク取得機能・任意パス探索・既存利用者rootのスキャンは禁止。外部リンク・junction/symlink・特殊fileをfollowしない。archiveはディスクへ無条件展開せず、entry metadataとbounded streamで読む。absolute path/traversal/予約名/衝突/重複/symlink/encrypted/archive malformed/zip bomb/総展開サイズ・個別サイズ・entry数・nest depthの上限を持つ。未対応/破損/観測不能はINCOMPLETEまたは拒否（0件合格にしない）。圧縮される中身を実際に展開して読まないraw binary scanのみを「全部確認済み」としない。
2. 既存privacy PATTERNSとplaceholder規則、reviewed synthetic fixtureのexact blob/path判定を外れる範囲に無断拡大しない。entry名、UTF-8/必要ならUTF-16LE、バイナリの可視文字列、テキスト設定/manifest/log、archive member・必要なnested archiveに、秘密らしい値、ユーザーパス/メール、画像/音声/転写候補、.env/cache/job/model等の出荷禁止または要確認分類を適用。OS/CI標準のbuild path、公式ライセンス著作権のメール、既知合成fixture等のfalse-positiveは区別し、重大所見とreview-neededを分ける。原本許可の根拠を回避正当化に使わない。広いallowlistやnameだけで例外は作らない。
3. 重要: 既存Findingがpathを保持することがある。**新CLIからは検出値・生のarchive member名・絶対path・鍵・入力ファイル名・例外本文を出力しない。** 固定detector/category/code、count、対象のopaque per-run ID、構造化集計、検査したartifact SHA-256（配布artifact全体、機密値hashではない）で報告。機密値を直接hashして公開する機能は不要。stderr/debug/exception tracebackも制御し、raw logsをartifactへ出さない。入力名そのものが機密の場合もpublic projectionを通す。
4. installer/PE/PyInstallerの圧縮内容: raw strings検査と内包file検査を区別。安全に信頼済みの固定extractorを導入できる場合でもinstallerを実行しない。専用root、path検証、時間/サイズ上限、抽出後の内容の照合、適用できる形式を文書化。未対応Inno/PE/PYZなどは「binary content incomplete」、別途既存build stagingからの検査が必要と明示。専用プログラムをダウンロード実行するのを必須にしない。署名＝privacy安全とはしない。
5. CLIは例 `python tools/public_artifact_scan.py --input <file> --report <temp-json> --fail-on-findings`。exit codeでclean / blocking / incomplete/errorを区別、明示上限の理由とcovered/unknownを表す。既存scannerをfail-openにしない。対象セットの固定識別とCIへの接続例（提案のみ）、redacted reportの確認手順を文書化する。

## I-2 実物試験と完了条件
- synthetic ZIP/tar/dir、nested、巨大/破損/重複/暗号化/UTF-16/private path・token・member名・.env/音声/転写をruntimeに生成し、既存private scannerに本物の秘密を引っ掛けない。正常/要確認/拒否/unknown、traversalなし、sensitive値がstdout/stderr/report/例外に出ないことを直接試験する。読み取り前後のdigest・入力不変、外部ファイル非アクセス。
- #132公開 `native-whisper-cpp-v1.9.2-r1` の4 ZIPを匿名で取得できる場合だけ、固定catalog digest/size/manifestを照合し、実物scan。通信不可ならBLOCKED。公式依存notice/runner path等のfalse positivesは根拠付き集計だけ記録。installer, portableの未生成/未取得物はNOT_RUN。過去全Releaseの一括修正/削除/新releaseを行わない。
- 新CLI・モデル不要の回帰、実公開4資産の検査可否、圧縮形式別の残coverage、0.2.0 buildへの接続手順、重大所見はvalue-freeでオーナー判断へ。#16へPRリンク。D/Jの結果を待たず単独で完了する。#16全体の完了扱いは禁止（旧Release・全配布対象など未確認範囲が残る）。

## 全タスク共通制約（A〜Dと合わせて10並列）

- 本書はこの1タスクの正式作業範囲。オーナーがClaudeタスクを開始することにより本書の限定先行範囲を承認する。製品採用、共有設計変更、実機受入、他Issueの完了、次期版番号、0.2.0 Releaseは別承認。独立タスクのため他9本を待たない、統括しない、他タスクのブランチや結果を取り込まない。実装中に設計判断の追加が必要な場合は選択肢と実証根拠を記してレビュー待ちにする。
- リポジトリの現在のAGENTS.mdを読み、固定基点・PR base・HEAD/cleanを確認。専用clone/worktree/一時root/独立branchを使用する。既存branch名の衝突時は固有suffix。先行作業は版据置（0.1.81、#132ベース）。pyproject/uv.lock/版/変更履歴・共通製品コードは担当範囲外。固定seedのブランチ、#132、#117、#116、#119、#120、#123および他タスクのbranchへのpush・merge・rebase・force-push・Ready化・auto-merge・Release/tag・Issue closeは禁止。
- Windows/GPUユーザー実機、既存root、VPN、LAN、アカウント、Computer Use、資格情報に触らない。cloud CPU/合成fixture・必要ならGitHubの標準hosted runnerのみ（少数jobの既存PR CIまたは本書で許可する開発用workflow）。gated model、HF token探索・同意代行、個人ファイルや利用者データ、モデル/音声/転写/ログのcommit・public upload不可。試験用の匿名取得可能で版/revision/hashとライセンスを確認できる非機密小型モデル・OSSを必要なものだけ専用一時領域へ取得可。認証が必要、規約や出典不明、ネット接続不良ならNOT_RUN/BLOCKED。
- 外部実行・依存の公式出典を確認し固定。実験依存は専用venv（固定版・再現手順）だけに入れ、製品lock/依存indexを変えない。クラウドGPUや従量課金runner、有料API、追加credit購入を禁止。既存CIの重複起動を避け、実験は最小代表構成・有限timeout・有限リトライで打切る。PR CIは原則最終差分をまとめて1回、失敗時は具体原因で必要な修正のみ。10並列に伴うrunner待ち/割当失敗は製品不具合と区別。
- privacy: 既存AGENTS.md/scan/secret検査のルールを厳守。外部の生ログやモデル・出力値・ユーザー名/メール/絶対パス/UUID/秘密値は公開しない。GitHub投稿は匿名化集計・固定code、CI URL/版/commit digest、再現手順のみ。archiveの未知形式・観測不能はPASSにしない。公開済み資産の削除/差替、履歴書換えはオーナー承認。
- ローカルで対象テスト、ruff check/format、必要なmypy、uv lock --check、pytest -m "not requires_model"、関連schema/BOM/分割、public_history_scan worktree/delta（各PR基点から）等の既存品質ゲートを可能な範囲で通す。基点で既存の失敗があれば対照確認し、実数・根拠・残件を記す。CI/全体試験をskip化・削除・緩和してPASSにしない。研究専用testsが通常testpaths外なら個別実行も明記する。
- 完了: 独立Draft PR 1件（別タイトル・別branch）、本文に本書URL、基点/HEAD、専用ファイル、試験コマンド/結果/CI run URL、実測とmockの区別、NOT_RUN/CONDITIONAL、リスク/統合時の判断を記す。関連正本IssueにはPRリンク・匿名化要約を1回記録し、レビュー待ちで停止。P0/P1・担当外の不整合・承認事項は限界を明記する。実機は未実施、未確認を合格としない。過剰品質防止#17を維持し、無関係な改善・機構の増築を避ける。
