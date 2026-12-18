# タスク E — D2 同一ジョブ内並列推論の合成stage PoC

目的: #98/#112。D1-BのA/B/C実装が揃う前に、**合成stage限定**で並列orchestrationの最小縦経路を検証する。実ASR・pyannote接続、製品pipeline/GUI/CLI、GPU並列・memory admission採用は行わない。逐次既定を変更しない。

## 基点と範囲
- 固定基点 `e78ed7e964974a35baf0e88092a98acf878104e6`、base branch `codex/d1b-nightly-base-20261218`（#132上に#117の11ファイル差分を収録したD1-A共通seed＋A〜D指示書）。このHEADが変わっていれば停止。branch例 `claude/d2-synthetic-20261218`。
- 参照: #98、#99、#112、#117、`docs/architecture/backend/stage-workers.md`、`src/utteran/stages/{contract,launcher,runner,backends,synthetic}.py`、`tools/d0_baseline.py`、`pipeline.py` の現行resume・merge・memory guard。
- 所有: `tools/research/d2_parallel/`、必要なら新規 `tests/test_research_d2_parallel.py`、`docs/architecture/backend/d2-synthetic-poc.md` のみ。A/B/C所有の `src/utteran/stages/**`、worker_client/worker_runtime、pipeline、共通契約・CLI/GUI・D0既存計測ツールは編集しない。既存D1-A実装をimportして使い、そのバグを見つけてもこのタスクで共有修正しない。

## E-1 最小実装と設計契約
1. 正規化済みの合成16kHz mono WAVとdigestを親が固定する。1つの入力に既存StageRequestを2つ（ASR / diarization）同一audio/digestに対し発行する。既存launcherの明示interpreterと`synthetic=True`、個別child work rootを用いる。双方が独立processで動くことを実測し、同一processでのスレッド計測と混同しない。親だけが合成結果とmerge/exportハーネスの出力を所有。既存D1-A stage契約を変えない。
2. sequentialとparallelを **同一入力、同一合成stage設定、同一実行環境**で比較する小さな研究用runnerを実装。両方ともload/compute/unload時間や3つのタイムスタンプ（親の開始/両stageの開始完了/親の終了）、cold-child、stage時間、wall、RTF、加速比、RAM取得可能範囲を記録。並列であることはstage実行intervalの重なりや独立PIDの内部検証（公開値は出さない）で示す。未知GPUメモリを0にせずunknown。合成遅延を増やして見せかけの製品高速化を報告しない。理論下限 audio + max(asr,dia) + merge/export を測定と区別。
3. parallelは明示の研究フラグのみ。共有resource reservation・合計予算・同一GPU/異種GPUの判断は製品未実装。小さな純粋な実験budgetの mockを使うなら、「両stage準備済み/両方許容/未知/既知不足」の区別と拒否・逐次選択の仕様案のみ。unknownからGPU安全性を推論しない。製品の自動fallback・admission挙動変更禁止。
4. 片側失敗/timeout/cancel時は親のcancel tokenを双方に伝え、両方の終了を待つ。D1-Aの既存tree終了証明の結果を尊重し、終了未確認はfail closed。片方が完了済みでも他方が失敗したらmerge/exportしない。例外や取消をparallel成功と誤判定しない。thread futureのcancelだけを実process停止とみなさず、siblingが残っている場合はfail。実験ではB3内から呼ばない（UTTERAN_PROFILE gate維持）。
5. 親の合流は既存TranscriptionPayload/DiarizationPayloadと既存merge/alignmentを流用可能な範囲で利用する。sequential/parallelの同一結果（順序・overlap・speaker assignment含む）を比較。中間結果再利用は合成ハーネスの対象内で、完全成功したstage結果・入力/設定digest一致・atomic commitという設計を検証し、部分結果を既存製品job manifestに書かない。resumeの実製品統合は後段。
6. 将来のB3接続にはCの証明とA/B実adapter、資源guardが先に必要。D2は部分的PoCとして扱い、次に必要な共有契約、予算評価、CPU/GPU実測、取消時のparent heavy slot/lease維持、実機比較、一時結果利用条件を文書に明記。

## E-2 回帰試験
- sequential/parallel一致、実stage interval overlap、diarization無効、異なるinput digest、子エラー/invalid payload/OOM模擬、片側timeout、片側cancel、双方cancel、子孫回収を既存synthetic mechanismsの範囲で注入。未確認treeを成功にしない。親merge書込み回数・途中失敗で成果物不変。
- モデル・GPU不要のテストと実process実行を分離。Linux/Windows標準CIで可能なら試験。基点のD1-A試験も再実行。B3 gate拒否が継続したことを確認。
- short合成fixtureで2〜3反復のsequential/parallel計測。正確な速度保証を出さず、起動overhead・負荷競合・合成値の限界を示す。実CUDA/XPU/ASR/pyannote/GPU memory/60分品質はNOT_RUN。
- 最終成果: 研究runner＋テスト＋D2統合設計/測定結果。実並列/オプトイン製品実装は未着手として残す。#98へDraftリンクを記す。

## 全タスク共通制約（A〜Dと合わせて10並列）

- 本書はこの1タスクの正式作業範囲。オーナーがClaudeタスクを開始することにより本書の限定先行範囲を承認する。製品採用、共有設計変更、実機受入、他Issueの完了、次期版番号、0.2.0 Releaseは別承認。独立タスクのため他9本を待たない、統括しない、他タスクのブランチや結果を取り込まない。実装中に設計判断の追加が必要な場合は選択肢と実証根拠を記してレビュー待ちにする。
- リポジトリの現在のAGENTS.mdを読み、固定基点・PR base・HEAD/cleanを確認。専用clone/worktree/一時root/独立branchを使用する。既存branch名の衝突時は固有suffix。先行作業は版据置（0.1.81、#132ベース）。pyproject/uv.lock/版/変更履歴・共通製品コードは担当範囲外。固定seedのブランチ、#132、#117、#116、#119、#120、#123および他タスクのbranchへのpush・merge・rebase・force-push・Ready化・auto-merge・Release/tag・Issue closeは禁止。
- Windows/GPUユーザー実機、既存root、VPN、LAN、アカウント、Computer Use、資格情報に触らない。cloud CPU/合成fixture・必要ならGitHubの標準hosted runnerのみ（少数jobの既存PR CIまたは本書で許可する開発用workflow）。gated model、HF token探索・同意代行、個人ファイルや利用者データ、モデル/音声/転写/ログのcommit・public upload不可。試験用の匿名取得可能で版/revision/hashとライセンスを確認できる非機密小型モデル・OSSを必要なものだけ専用一時領域へ取得可。認証が必要、規約や出典不明、ネット接続不良ならNOT_RUN/BLOCKED。
- 外部実行・依存の公式出典を確認し固定。実験依存は専用venv（固定版・再現手順）だけに入れ、製品lock/依存indexを変えない。クラウドGPUや従量課金runner、有料API、追加credit購入を禁止。既存CIの重複起動を避け、実験は最小代表構成・有限timeout・有限リトライで打切る。PR CIは原則最終差分をまとめて1回、失敗時は具体原因で必要な修正のみ。10並列に伴うrunner待ち/割当失敗は製品不具合と区別。
- privacy: 既存AGENTS.md/scan/secret検査のルールを厳守。外部の生ログやモデル・出力値・ユーザー名/メール/絶対パス/UUID/秘密値は公開しない。GitHub投稿は匿名化集計・固定code、CI URL/版/commit digest、再現手順のみ。archiveの未知形式・観測不能はPASSにしない。公開済み資産の削除/差替、履歴書換えはオーナー承認。
- ローカルで対象テスト、ruff check/format、必要なmypy、uv lock --check、pytest -m "not requires_model"、関連schema/BOM/分割、public_history_scan worktree/delta（各PR基点から）等の既存品質ゲートを可能な範囲で通す。基点で既存の失敗があれば対照確認し、実数・根拠・残件を記す。CI/全体試験をskip化・削除・緩和してPASSにしない。研究専用testsが通常testpaths外なら個別実行も明記する。
- 完了: 独立Draft PR 1件（別タイトル・別branch）、本文に本書URL、基点/HEAD、専用ファイル、試験コマンド/結果/CI run URL、実測とmockの区別、NOT_RUN/CONDITIONAL、リスク/統合時の判断を記す。関連正本IssueにはPRリンク・匿名化要約を1回記録し、レビュー待ちで停止。P0/P1・担当外の不整合・承認事項は限界を明記する。実機は未実施、未確認を合格としない。過剰品質防止#17を維持し、無関係な改善・機構の増築を避ける。
