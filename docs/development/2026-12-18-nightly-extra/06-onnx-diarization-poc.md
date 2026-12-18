# タスク F — ONNX Runtime話者分離・EP切替の実験adapter

目的: #63/#112。先行 #120 の「CPU/CUDA参照sherpa-onnx」「ONNX segmentation/embedding＋EP切替が有力だが未実証」という結果を使い、個別のONNXモデルを明示EPで実行し既存中立DiarizationResultに結びつける研究用adapterを実装する。AMD/Intel/NVIDIA対応完了とはしない。製品への採用・pyannote差替は別。

## 基点
- zawa356/Utteran。#132 HEAD `9cfd27d6bb589dae779e1d82948b137a03c91e15`（0.1.81）、base branch `claude/project-thread-tmn57p`。この固定コミットから独立branchを作成し、PRのbaseは上記branch。先行A/B/C用seedや他のPRを取り込まない。既存branchのHEADが異なれば勝手に追従せず報告。

- branch例 `claude/onnx-diarization-poc-20261218`。#120 固定 `4c105fdca831ab34cb5e39e7dcb24087ec123665` を参照。既存 `tools/research/crossvendor_diarization/` のファイルを必要ならその固定refから正確に復元できる（旧PRのブランチへpush・mergeはしない）。復元が必要な場合は「#120研究土台の正確なコピー」だけの1コミットと、今回の新規差分を分ける。既存研究結果の改竄・他の製品ファイルの持込みは不可。
- 専用 `tools/research/crossvendor_diarization/onnx_*.py`、専用研究テスト、`onnx_followup.md` 等のみ。A/Bの実adapter、C/D/E/H/I/Jの所有ファイル、依存lock、製品registry/GUI/Setup/metadataを変更しない。#120のmetrics/sherpa adapterの利用は可、無意味に同等実装を増やさない。

## F-1 技術要件
1. 既存ADR/README・`check_runtimes.py`・`sherpa_backend.py` を読み、segmentation/embeddingの入出力・sample rate・window/hop・音声前処理・dtype・dynamic shape・speaker count/overlap・clustering、model revision/hashを棚卸し。ONNXモデルをロードする前にlightweightの型・形状/値域・必要assetを検証。モデルは明示ローカルpathとpin、任意urlやimportコード、remote custom op loaderを受け取らない。参考modelにgatedなpyannote派生物が含まれるなら出典・条件の確認が必要。取得してよいのは明示ライセンス・匿名公開の小型ONNXのみ。gated重みや変換元の条件不明な第三者転載を使わない。得られない場合は自生成した小型決定的ONNX graphで境界のみ試験する。
2. `InferenceSession` の作成に明示 `provider` とprovider optionsを渡し、CPU/CUDA/DirectML/OpenVINOの候補を研究表で比較（WinMLは独立runtime。DirectML EPを指定しただけでWinML動作とはしない）。ホスト/パッケージが本当に提供するprovider一覧、要求したEP、実際の登録順/実行帰属情報を区別。GPU EP依頼時に未提供・初期化失敗・明示されないCPU fallbackがあれば安全に拒否。EPが一覧にあるだけでは実GPU推論を示さない。ORTの固定バージョンにおけるCPU EP fallback無効化の可否・セッション作成結果を公式資料／APIと試験で確かめ、厳密なoperator placementが得られないGPUはunknownで停止。WinML/DirectMLの現行サポート・配布制約は公式資料を当日確認し根拠URLと版を記録。採用はしない。
3. 研究用の `OnnxDiarizationBackend` 又は同等の薄い型を実装。既存 `DiarizationBackend` / `DiarizationOptions` / `DiarizationResult` を参照し、load→segmentation→embedding→clustering→regular/exclusive turn→unloadの処理を分離。実モデルの時間軸・overlap・speaker labels・min/max/num制約は文書化し、未対応optionを無視しない。非有限値、空window、shape不一致、ダイナミック量子化のGPU非対応等は明示拒否。speaker clusterの数値処理は実験用の既存比較可能な最小方法に限定し、community-1 のVBx品質を保証しない。CPU上のsegmentationとembeddingの異なる実行を比較できる構成とし、実GPUを前提にしない。
4. 既存 #120 の合成fixture・aligner・overlap対応metricsを用い、regular/exclusiveと出力時刻が一致すること、DER/overlap/fragmentationの計測値を得る。CPU実行が可能なら既存のsherpa CPU参照と同じ公開合成音声・条件で比較し、異なるmodel/音声条件は別表。合成graphの出力から実音声の品質を主張しない。正規化WAVは一時rootから読み、モデルdataや録音・結果本文をcommitしない。
5. 実装の採用条件を整理: ONNX export/変換と再利用、必要なnative/provider依存、gated modelライセンス、offline、XPU/Intel/AMD/NVIDIA、device個体の証拠、cancel/OOM、依存venvの分離、D1-Bのfactoryに必要なprivate context。追加製品engineの登録は行わない。CPU/実機を分けた次段PoC手順を記す。

## F-2 試験と完了条件
- 合成ONNX graphまたは匿名可能な公開モデルについて、実CPU ORT実行（可能なら）・型/shape/finite検証・EP非対応拒否・mock GPU/provider failure・CPUに無断退避しないテスト・regular/exclusiveとaligner・空/overlap・speaker count・正規化時刻のテスト。mock providerを実EP証拠にしない。
- 固定EP/ONNX/runtime版、実行コマンド、可能ならCPU load/wall/RTF/peak RSS、品質指標の採取条件と限界。実GPU/DirectML/WinML/CUDA/OpenVINO GPU/AMD/実会話/pyannote community-1比較はNOT_RUN。CPU OpenVINO EP等を本当に試せる場合は個別に記録。
- 独立研究adapter、テスト、比較結果、次の採否判断。#63へPRリンク。本研究の成功は実AMD対応・D1-B・0.2.0の合格を意味しない。

## 全タスク共通制約（A〜Dと合わせて10並列）

- 本書はこの1タスクの正式作業範囲。オーナーがClaudeタスクを開始することにより本書の限定先行範囲を承認する。製品採用、共有設計変更、実機受入、他Issueの完了、次期版番号、0.2.0 Releaseは別承認。独立タスクのため他9本を待たない、統括しない、他タスクのブランチや結果を取り込まない。実装中に設計判断の追加が必要な場合は選択肢と実証根拠を記してレビュー待ちにする。
- リポジトリの現在のAGENTS.mdを読み、固定基点・PR base・HEAD/cleanを確認。専用clone/worktree/一時root/独立branchを使用する。既存branch名の衝突時は固有suffix。先行作業は版据置（0.1.81、#132ベース）。pyproject/uv.lock/版/変更履歴・共通製品コードは担当範囲外。固定seedのブランチ、#132、#117、#116、#119、#120、#123および他タスクのbranchへのpush・merge・rebase・force-push・Ready化・auto-merge・Release/tag・Issue closeは禁止。
- Windows/GPUユーザー実機、既存root、VPN、LAN、アカウント、Computer Use、資格情報に触らない。cloud CPU/合成fixture・必要ならGitHubの標準hosted runnerのみ（少数jobの既存PR CIまたは本書で許可する開発用workflow）。gated model、HF token探索・同意代行、個人ファイルや利用者データ、モデル/音声/転写/ログのcommit・public upload不可。試験用の匿名取得可能で版/revision/hashとライセンスを確認できる非機密小型モデル・OSSを必要なものだけ専用一時領域へ取得可。認証が必要、規約や出典不明、ネット接続不良ならNOT_RUN/BLOCKED。
- 外部実行・依存の公式出典を確認し固定。実験依存は専用venv（固定版・再現手順）だけに入れ、製品lock/依存indexを変えない。クラウドGPUや従量課金runner、有料API、追加credit購入を禁止。既存CIの重複起動を避け、実験は最小代表構成・有限timeout・有限リトライで打切る。PR CIは原則最終差分をまとめて1回、失敗時は具体原因で必要な修正のみ。10並列に伴うrunner待ち/割当失敗は製品不具合と区別。
- privacy: 既存AGENTS.md/scan/secret検査のルールを厳守。外部の生ログやモデル・出力値・ユーザー名/メール/絶対パス/UUID/秘密値は公開しない。GitHub投稿は匿名化集計・固定code、CI URL/版/commit digest、再現手順のみ。archiveの未知形式・観測不能はPASSにしない。公開済み資産の削除/差替、履歴書換えはオーナー承認。
- ローカルで対象テスト、ruff check/format、必要なmypy、uv lock --check、pytest -m "not requires_model"、関連schema/BOM/分割、public_history_scan worktree/delta（各PR基点から）等の既存品質ゲートを可能な範囲で通す。基点で既存の失敗があれば対照確認し、実数・根拠・残件を記す。CI/全体試験をskip化・削除・緩和してPASSにしない。研究専用testsが通常testpaths外なら個別実行も明記する。
- 完了: 独立Draft PR 1件（別タイトル・別branch）、本文に本書URL、基点/HEAD、専用ファイル、試験コマンド/結果/CI run URL、実測とmockの区別、NOT_RUN/CONDITIONAL、リスク/統合時の判断を記す。関連正本IssueにはPRリンク・匿名化要約を1回記録し、レビュー待ちで停止。P0/P1・担当外の不整合・承認事項は限界を明記する。実機は未実施、未確認を合格としない。過剰品質防止#17を維持し、無関係な改善・機構の増築を避ける。
