# タスク G — whisper.cpp v1.9.6 更新候補のネイティブビルド検証

目的: #14/#8/#112。#123のLinux CPU/llvmpipeでのv1.9.6パッチ適用成功を受け、#132で確立したWindows native build基盤を次のwhisper.cpp候補でも再利用できるか試す。**製品pinはv1.9.2のまま**。正式公開、依存lock変更、Flash Attention既定変更、現行OpenVINO GenAIの制限解除は不可。

## 基点
- zawa356/Utteran。#132 HEAD `9cfd27d6bb589dae779e1d82948b137a03c91e15`（0.1.81）、base branch `claude/project-thread-tmn57p`。この固定コミットから独立branchを作成し、PRのbaseは上記branch。先行A/B/C用seedや他のPRを取り込まない。既存branchのHEADが異なれば勝手に追従せず報告。

- branch例 `claude/native-upgrade-research-20261218`。先行 #123 `0b97a505a0b456608e329d5cef156bc35e57c346`（特に `tools/research/intel_asr/README.md` / probe）を読む。#132の `src/utteran/native.py`、`tools/native_dist.py`、`src/utteran/native_dist.py`、`src/utteran_contracts/native_catalog.py`、`.github/workflows/native-dist.yml`、`docs/native配布資産手順.md` を参照。
- 所有 `tools/research/native_upgrade/`、専用テスト `tests/test_research_native_upgrade.py`、`docs/architecture/backend/native-upgrade-v196.md`、必要なら新規 `.github/workflows/native-upgrade-probe.yml` のみ。現行native_build/pack/verify本体、release tag/catalog/notice、A〜F/H〜J、既存workflowsの変更禁止。Dのライセンス監査とは独立し、研究用upstream属性の記録のみ。

## G-1 研究ビルド・検証
1. 候補をv1.9.6とし、公式upstream tagの完全commit SHAと取得内容を独立検証。targetが不存在/不可ならBLOCKED、masterや最新を勝手に選ばない。#123の既存patch適用結果を再利用して、#132の4種類のpatch（token JSON、private CLI、build layout、route等）を同じ順序・同じ入力git treeに対して適用できるか確認。適用失敗はアンカー/差分だけ分析し無理な部分適用、patch無効化、private stdin/route証拠の削除で回避しない。
2. `tools/research/native_upgrade` に版/commit、対象host/variant、明示work rootを受ける小さな実験runnerを実装。製品の固定版/カタログは変更せず、専用の一時checkout・一時ビルドdirで候補sourceに既存patchを適用、既存portable AVX2基準・native buildと同等CMake flagsを再利用。試験用pin変更が必要なら一時checkout内の明示diffとしてのみ行い、変更元SHA＋差分hash＋upstream SHAを証拠に記録（未コミット変更を現行正式build provenanceと誤称しない）。現在の正式manifestと同名・同build_id・同release名を生産しない。
3. Windows x64 hosted runnerでCPU variantの実ビルド→clean環境でhelp→既存固定tiny-q5_1モデル（#132の公開匿名revision/hash）＋合成短尺で実推論、token JSON/private stdin/route観測の成立を確認。Vulkan variantはSDK固定版/hashの現行手順を流用してcompile/helpまで、OpenVINO 2 variantは必要な固定packageを取れる場合だけcompile/helpまで（GPU推論はNOT_RUN）。上限は1回のmatrix相当、各variant1回の原因調査後に限定再実行。利用可能なrunnerでCPU/Vulkanを優先し、他variantはNOT_RUNでも根拠を報告。Linux CPUローカルは先に最小確認。
4. 新規Workflowが必要なら、今回の研究PRの専用pathだけをpull_requestで対象、`contents: read`、checkout/セットアップ等のactionは既存の固定SHAを再利用、外部inputで任意コマンドやrefを指定できる仕組みを入れない。timeout/max-parallelを設定（標準hosted runner最大2並列、全4variantを超えない）。`pull_request_target`・secret・release write・attestation・publish stepは不可。成果物は開発用の匿名化した計測/manifest抜粋・hashのみ（候補exe/DLL、model、音声、rawログを公開artifactにしない）。
5. 現行native verifier/PE import検査/clean PATH手順を再利用できるか評価。正式カタログに未pinの候補を実行入口で信頼させない。本研究の試験用の直接実行は専用rootでのみ、全file・hash・variant/routeを確認して実行。公開版install/reuseの合格とはしない。調査結果としてdll増減、外部API・AVX2/依存・OpenVINO固定版・ライセンス通知の差分、将来release tag/manifest/catalogの更新順をまとめる。
6. FA/DTW: #123のtoken offsets優先の所見を再現可能なら同一short fixture・条件で比較し、timestamp単調性、正規化元音声時間・既存変換後word列の一致/差分を数値で報告する。CPU・Vulkan software adapterの値をIntel実GPUと混同しない。FA無効/DTWの設定を製品変更せず、GPU実測後の採否基準として残す。

## G-2 完了条件
- 研究runner/test、固定候補のpatch適合・build flags/pin・ローカル/CIの実行証拠、CPU smoke、他variantのbuild/help可否（未実行を明記）とnative更新時の差分/リスク。実ビルド不能時は原因の段階と再現コマンド、現在の#132を変更しない。
- #14にPRリンク、#8を関連参照。0.2.0用v1.9.2の既存公開資産/カタログ、openvino-genai現行版/非スペース言語制限を維持。更新・公開・Intel実機性能判断は別承認。

## 全タスク共通制約（A〜Dと合わせて10並列）

- 本書はこの1タスクの正式作業範囲。オーナーがClaudeタスクを開始することにより本書の限定先行範囲を承認する。製品採用、共有設計変更、実機受入、他Issueの完了、次期版番号、0.2.0 Releaseは別承認。独立タスクのため他9本を待たない、統括しない、他タスクのブランチや結果を取り込まない。実装中に設計判断の追加が必要な場合は選択肢と実証根拠を記してレビュー待ちにする。
- リポジトリの現在のAGENTS.mdを読み、固定基点・PR base・HEAD/cleanを確認。専用clone/worktree/一時root/独立branchを使用する。既存branch名の衝突時は固有suffix。先行作業は版据置（0.1.81、#132ベース）。pyproject/uv.lock/版/変更履歴・共通製品コードは担当範囲外。固定seedのブランチ、#132、#117、#116、#119、#120、#123および他タスクのbranchへのpush・merge・rebase・force-push・Ready化・auto-merge・Release/tag・Issue closeは禁止。
- Windows/GPUユーザー実機、既存root、VPN、LAN、アカウント、Computer Use、資格情報に触らない。cloud CPU/合成fixture・必要ならGitHubの標準hosted runnerのみ（少数jobの既存PR CIまたは本書で許可する開発用workflow）。gated model、HF token探索・同意代行、個人ファイルや利用者データ、モデル/音声/転写/ログのcommit・public upload不可。試験用の匿名取得可能で版/revision/hashとライセンスを確認できる非機密小型モデル・OSSを必要なものだけ専用一時領域へ取得可。認証が必要、規約や出典不明、ネット接続不良ならNOT_RUN/BLOCKED。
- 外部実行・依存の公式出典を確認し固定。実験依存は専用venv（固定版・再現手順）だけに入れ、製品lock/依存indexを変えない。クラウドGPUや従量課金runner、有料API、追加credit購入を禁止。既存CIの重複起動を避け、実験は最小代表構成・有限timeout・有限リトライで打切る。PR CIは原則最終差分をまとめて1回、失敗時は具体原因で必要な修正のみ。10並列に伴うrunner待ち/割当失敗は製品不具合と区別。
- privacy: 既存AGENTS.md/scan/secret検査のルールを厳守。外部の生ログやモデル・出力値・ユーザー名/メール/絶対パス/UUID/秘密値は公開しない。GitHub投稿は匿名化集計・固定code、CI URL/版/commit digest、再現手順のみ。archiveの未知形式・観測不能はPASSにしない。公開済み資産の削除/差替、履歴書換えはオーナー承認。
- ローカルで対象テスト、ruff check/format、必要なmypy、uv lock --check、pytest -m "not requires_model"、関連schema/BOM/分割、public_history_scan worktree/delta（各PR基点から）等の既存品質ゲートを可能な範囲で通す。基点で既存の失敗があれば対照確認し、実数・根拠・残件を記す。CI/全体試験をskip化・削除・緩和してPASSにしない。研究専用testsが通常testpaths外なら個別実行も明記する。
- 完了: 独立Draft PR 1件（別タイトル・別branch）、本文に本書URL、基点/HEAD、専用ファイル、試験コマンド/結果/CI run URL、実測とmockの区別、NOT_RUN/CONDITIONAL、リスク/統合時の判断を記す。関連正本IssueにはPRリンク・匿名化要約を1回記録し、レビュー待ちで停止。P0/P1・担当外の不整合・承認事項は限界を明記する。実機は未実施、未確認を合格としない。過剰品質防止#17を維持し、無関係な改善・機構の増築を避ける。
