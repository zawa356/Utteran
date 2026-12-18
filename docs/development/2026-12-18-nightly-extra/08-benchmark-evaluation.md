# タスク H — D0 ベンチマークcorpus・評価結果の比較ハーネス

目的: #13/#112。#116のshort/10min/60min合成corpusと期待時間軸を再利用し、D1/D2/ASR/ONNX/XPU研究で同じ入力から比較できる **入力検証・品質/時間集計・比較可能性判定** を作る。GPUや実利用者音声なしで準備する。A〜G/I/Jの成果を待たない。

## 基点
- zawa356/Utteran。#132 HEAD `9cfd27d6bb589dae779e1d82948b137a03c91e15`（0.1.81）、base branch `claude/project-thread-tmn57p`。この固定コミットから独立branchを作成し、PRのbaseは上記branch。先行A/B/C用seedや他のPRを取り込まない。既存branchのHEADが異なれば勝手に追従せず報告。

- branch例 `claude/benchmark-evaluation-20261218`。参照 #116 `3de47f88ee4ce1e6bd3b5d46020aaf68b9cca59c`、#117（D0の `tools/d0_baseline.py`）、#119（D3-A opt-in probe）、#120（overlap-aware metrics）、#13/#108/#98。#116の `tools/generate_benchmark_corpus_fixture.py` とmanifest/ground_truth例を固定refの一時worktreeから実行/検証に利用可。**#116の製品外fixture/PS1等を今回の製品branchへコピーしない**; 調査用の参照を固定。不足する入力は既存短尺合成fixtureと手作りmanifestでテストできる作りにする。
- 所有: `tools/research/benchmark_evaluation/`、新規 `tests/test_benchmark_evaluation.py`、`docs/architecture/backend/benchmark-evaluation.md`。既存benchmark.py / diarization_quality.py / d0_baseline.py / fixture生成器 / `tools/research/xpu_diarization_probe.py` / #120 metrics等を直接変更しない。既存型・関数をimportで利用。研究成果のschemaを製品DB/IPCへ登録しない。

## H-1 比較可能な入力と評価
1. #116生成manifest、WAV header、reference text、ground_truth、各file SHA-256を検証する前処理。manifest schema/engine/seed/tier/actual samples/fixture digest、voice distinctness・repeated_for_load、CER利用可否を確認。short/10min/60minの規定尺内外を区別。WAV 16kHz mono/PCM・duration一致、ground truthが元のsample timeline内にあること、text/turnのrevision・ファイルhash整合、未知・破損は拒否。絶対pathやraw transcriptを公開結果に載せない。入力rootと相対file集合は明示、任意path/ネット取得を行わない。
2. #116同一fixtureの合成音(tone)はCER不可・実音声のDER品質証拠不可、反復長尺は負荷向け。Windowsのja-JP distinct personaが3種以上なら実発話fixture生成を試す候補。ユーザー実機は禁止、GitHub標準Windows runnerで既に利用できる音声がある場合の短尺代表1件まで（新規大規模CIや全言語パック導入・有料TTS・外部音声アップロードは禁止）。足りなければNOT_RUNとして「Windows TTSの実生成」は後続のまま。新たなTTS engineの採用や同一voiceピッチ変換によるpersona偽装をしない。
3. 既存 `utteran benchmark` と `utteran eval` / diarization_quality.py の数値定義を確認し、CER・DER/false alarm/missed/confusion（既存で取得可能）、overlap/regular/exclusive、speaker fragmentation、短い相槌保持、confidence/repetition/hallucinationについて取得可能なものとunknownを区別する。任意出力JSONをtoolへ渡し、既存評価実装を再利用して各metricを機械的に集計できる小さなCLI。音声referenceが対応しない切り出しではCERを出さない。複数話者ラベルの対称性、overlap評価ルール、silence・空発話をテスト。合成テストのperfect/mismatched/fragmented仮説で期待値を検証する。新規DER算法を独自仕様で上書きしない。
4. 比較のキー: fixture/manifest digest、audio duration、engine/model/revision/precision/backend/device/route/settings/VAD/beam/timestamp、warm/cold/cold-child/reused、runtime/driver（取れないはunknown）、run種別/OS/CPU/GPU。異なるfixtureやquality設定を同一性能比較に混ぜない。RTF=wall/audioと実時間倍率を明示、stage時間とtotal/parallel overlap、median/範囲・失敗/skipの数、peak RAM/VRAM/共有メモリの測定scopeを分離。省略やcache reuseを実推論と同一にしない。値欠落/NaN/負値/異なるmetricは明示拒否またはunknown。
5. D0/#117・D3-A/#119・D2(#98)・ONNX(#120)の結果schemaとの対応を調査、既存の公開形式を変更せず読み込みadapterあるいは変換例を作る。新規レポートは研究用version付きJSON/optional CSV、識別子は非機密なSHAや既知固定enum、元テキスト/パス/個体UUID/トークンは出さない。比較の根拠とNG理由を出せること。簡易markdown表を生成しても独自UIを作らない。

## H-2 試験・成果
- 合成fixtureでvalid/破損hash/誤sample数/欠損reference/manifest不足/CER不可/反復長尺を検証。完全仮説、speaker入替、fractional overlap、speaker confusion、timingズレ、warm/reuseで比較不可などを既存metricと照合。出力にprivate値がないこと、既存fixture生成とD0製品処理が不変。
- CPUで実行可能な生成・cold/warm最小計測を実施（実匿名モデルが手元にある場合のみ）。GPU/実会議/実WindowsユーザーPCはNOT_RUN、Windows TTSも利用不能ならNOT_RUN。既存の実モデル比較を実施したと偽らない。
- 再利用可能な評価CLI・固定フィールド定義・比較例、必要な次の実機コマンド。#13へPRリンク。#116やD1-Bが未統合でも利用可能な独立研究道具を完成させる。

## 全タスク共通制約（A〜Dと合わせて10並列）

- 本書はこの1タスクの正式作業範囲。オーナーがClaudeタスクを開始することにより本書の限定先行範囲を承認する。製品採用、共有設計変更、実機受入、他Issueの完了、次期版番号、0.2.0 Releaseは別承認。独立タスクのため他9本を待たない、統括しない、他タスクのブランチや結果を取り込まない。実装中に設計判断の追加が必要な場合は選択肢と実証根拠を記してレビュー待ちにする。
- リポジトリの現在のAGENTS.mdを読み、固定基点・PR base・HEAD/cleanを確認。専用clone/worktree/一時root/独立branchを使用する。既存branch名の衝突時は固有suffix。先行作業は版据置（0.1.81、#132ベース）。pyproject/uv.lock/版/変更履歴・共通製品コードは担当範囲外。固定seedのブランチ、#132、#117、#116、#119、#120、#123および他タスクのbranchへのpush・merge・rebase・force-push・Ready化・auto-merge・Release/tag・Issue closeは禁止。
- Windows/GPUユーザー実機、既存root、VPN、LAN、アカウント、Computer Use、資格情報に触らない。cloud CPU/合成fixture・必要ならGitHubの標準hosted runnerのみ（少数jobの既存PR CIまたは本書で許可する開発用workflow）。gated model、HF token探索・同意代行、個人ファイルや利用者データ、モデル/音声/転写/ログのcommit・public upload不可。試験用の匿名取得可能で版/revision/hashとライセンスを確認できる非機密小型モデル・OSSを必要なものだけ専用一時領域へ取得可。認証が必要、規約や出典不明、ネット接続不良ならNOT_RUN/BLOCKED。
- 外部実行・依存の公式出典を確認し固定。実験依存は専用venv（固定版・再現手順）だけに入れ、製品lock/依存indexを変えない。クラウドGPUや従量課金runner、有料API、追加credit購入を禁止。既存CIの重複起動を避け、実験は最小代表構成・有限timeout・有限リトライで打切る。PR CIは原則最終差分をまとめて1回、失敗時は具体原因で必要な修正のみ。10並列に伴うrunner待ち/割当失敗は製品不具合と区別。
- privacy: 既存AGENTS.md/scan/secret検査のルールを厳守。外部の生ログやモデル・出力値・ユーザー名/メール/絶対パス/UUID/秘密値は公開しない。GitHub投稿は匿名化集計・固定code、CI URL/版/commit digest、再現手順のみ。archiveの未知形式・観測不能はPASSにしない。公開済み資産の削除/差替、履歴書換えはオーナー承認。
- ローカルで対象テスト、ruff check/format、必要なmypy、uv lock --check、pytest -m "not requires_model"、関連schema/BOM/分割、public_history_scan worktree/delta（各PR基点から）等の既存品質ゲートを可能な範囲で通す。基点で既存の失敗があれば対照確認し、実数・根拠・残件を記す。CI/全体試験をskip化・削除・緩和してPASSにしない。研究専用testsが通常testpaths外なら個別実行も明記する。
- 完了: 独立Draft PR 1件（別タイトル・別branch）、本文に本書URL、基点/HEAD、専用ファイル、試験コマンド/結果/CI run URL、実測とmockの区別、NOT_RUN/CONDITIONAL、リスク/統合時の判断を記す。関連正本IssueにはPRリンク・匿名化要約を1回記録し、レビュー待ちで停止。P0/P1・担当外の不整合・承認事項は限界を明記する。実機は未実施、未確認を合格としない。過剰品質防止#17を維持し、無関係な改善・機構の増築を避ける。
