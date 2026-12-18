# 夜間独立タスク C — D1-B stage子プロセス監督・終了証明

目的: #99/#112 / #55。D1-AのB3 gateが閉じている根拠（外側workerが別POSIX sessionの終了を証明できない、nativeコード/GIL停止時に子のEOF監視不能）を解消する監督部の実装・異常系再現。**既定B3/CLI/GUIに実adapterを接続しない。gateはこのPRでは解除しない。** A/Bの実装を待たず合成stageで試験する。

## 固定基点・分担

- リポジトリ: zawa356/Utteran。開発seed: 91ed6a37ec9706c04a2dff16c2c3487a34c49690（#132 9cfd27d6bb589dae779e1d82948b137a03c91e15 のtreeにレビュー済み #117 ebb09bc03a5ff417f48776d7f8e647794c702f22 の11ファイル差分をそのまま収録、共通祖先 #109 c575276 からの変更ファイルが交差しないことを確認済み）。既存の#132・#117のブランチは不変。このseed自体の組合せCIはまだ未確認。安定候補ではない。
- 開始: リモート `codex/d1b-nightly-base-20261218` をfetchし、この指示書4本を格納するコミットの直前の親が上記seedであることを確認。作業ブランチは指示書が載った固定コミットから作り、Draft PRのbaseは `codex/d1b-nightly-base-20261218`。このbaseは夜間固定・変更禁止。別のbaseに変えない。既存#117の元ブランチでは実装しない（CUDA精度、GPU個体確認、診断、native catalogが古いため）。初期のD1-A試験に失敗したら原因と基点を報告し、担当外の共有コードは触らない。
- D1-Aの正本: `docs/architecture/backend/stage-workers.md` / `src/utteran/stages/{contract,runner,backends,launcher,_winjob}.py`、#117、#99。最新製品の正本: #132/#130/#129/#127、`docs/architecture/backend/engine-adapters.md` と現行実装。D1-A文書の0.1.75表記は歴史的基点であり、この作業の製品版を戻す指示ではない。
- 所有境界: A=ASR専用module/ASR固有adapter、B=diarization専用module/diarization固有adapter、C=launcher・プロセス監督・B3終了証明の限定準備。A/Bはrunner, contract, backends, launcher, worker_runtime, worker_client, pipeline, 共通diagnostics・公開契約を編集しない。CはA/Bの専用moduleと個別adapterを変更しない。共有wire変更、real backend dispatch、実venv provisioning、共通proxyとB3接続、D2実並列は後続のオーナー統合タスクで行う。
- 本作業では既存D1-A `StageRequest` (stage_revision=1) を利用したローカルtyped接続まで。modelは実体の明示絶対ローカルディレクトリとし、別引数のcanonical model IDと照合する（モデル名とロード先を混同しない）。将来のwire追加は本書で許可しない。A/Bのfactoryは子側でのみ呼ぶ。結果の観測値に要求値を代入して一致を偽造しない。子は正規化WAVとモデル/承認済みruntimeを読み、親のみがjob・manifest・DB・calibration・export・resume cacheを所有する。
- 共通の統合境界: stage factoryはコンテキストマネージャで、明示 `StageRequest` と既存adapter用の子側で構築済みのtyped設定・canonical ID・必要なmanaged path・expected CUDA bindingを受け、既存ASRBackend/DiarizationBackendをyield。CUDA bindingは `tuple[str, str] | None`（正規化device、private digest）で、存在するなら `devices.expect_cuda_identities` をloadからunloadまで有効にする。値はIPC将来設計に渡すため私的、ログ・env・argvに書かない。StageRequestのprotocolは変更しない。現在のB3 gateは外さない。CPUのみの成功をGPU証拠にしない。

## 担当範囲と成果物
- `src/utteran/stages/{launcher,_winjob,runner}.py` のプロセス衛生、必要な専用 `supervision.py` 等。 `src/utteran_gui/{processes,worker_client}.py` は既存B3終了証明への最小の非有効化接続が必要な場合のみ。coreとGUI間のimport境界を維持。既存 `worker.py` は終了証拠の対応が必要な場合のみ。新規 `tests/test_stage_supervision.py`、既存 `tests/test_stage_workers.py` / `tests/test_worker_client.py` の監督回帰に限定。文書 `docs/architecture/backend/d1b-supervision-integration.md`。
- ASR/diarization固有adapter、A/B module、共通result payload、stage/backend登録、stage optionの拡張、モデル/依存lock、公開B3/B4等のschema・DB・job dispatcher・既定ルートを変更しない。wire拡張やB3公開契約変更が必須なら設計案と専用PoCで停止（統合で承認）。このPR自身はgateを外さない。
- branch例 `claude/d1b-supervision-20261218`。関連 #99/#112/#55/#104。#55を完了扱いにしない。

## C-1 監督設計（判断の境界）
- 既存 `launcher.run_stage` は 1 request 1 child、明示interpreter、`python -I`、親所有work root、fd・env allowlist、有界framing。現行successは sequence/ID/phase/typed result/exit=0/EOF/tree gone/input digest 条件を全て満たすこと。cancel/crash/timeout/初期化・unload異常時もtreeが終了した証拠なしに成功や再利用を許さない。stop不能は `ChildExitUnconfirmedError` →既存B3予約exit/cleanup failure/recovery_required、heavy slot開放禁止という責務を維持。
- Windows: 現行suspended → Job割当 → resume、job kill-on-close、`ActiveProcesses==0` 証明を再利用。外側B3 Jobとstage nested Jobの所有/handle閉鎖順序、venv redirectorの起動競合、stageが作るnative子/孫を対象にする。割当・再開・終了照合失敗時は処理開始不可／exit unconfirmed。breakawayを許可しない。Windows CIのプロセス（実GPUなし）で再現できれば記録。
- POSIX: 現行standalone新sessionはlauncherが停止・証明。B3の外側groupから外れるstage sessionを親死後のEOF監視だけに任せない。**設計要求:** 外側の生きている所有者が、stageがnative推論/孫起動可能になる前から回収対象を確定し、workerの無応答/強制終了（子がGILを保持）後にもOSの手段で対象を停止・終了確認できること。単なるPID/PGID自己申告・PIDファイル・kill(pid,0)・子threadの生存を終了証拠にしない。登録前の逃げ窓、PID再利用、所有者と異なるprocessの誤停止、グループ移動/孤児/管轄外孫、権限不足・観測不能を考慮。外側の監督者による起動所有・ack付き登録等を比較し、既存group契約を弱めず成立する最小方式を専用ハーネスに実装。安全な解がないOS/条件はfail closedとしgate維持。OSごとに未成立を明記。任意PIDを殺すAPIや強制オプションを追加しない。
- 協調cancel/timeout→有限grace→親所有tree強制停止→明示終了証明。終了していても孫残存・pipe残存・余分event・reader/writer failure、入力digest不一致なら失敗。子がstdoutへ非protocol/native出力を出しても親がhangしない。reader/writer join/queue負荷を必要な範囲で検査。cleanup不明を単なるCANCELLEDや正常exitに上書きしない。診断は固定codeとstage/phaseなど許可項目のみ（PID等の生値やrequest payloadを公開しない）。
- 明示venv interpreter・cwd・OS env allowlistを維持。別venvのPython、venv redirector、native subprocessの孫を実際に使うOSテストを追加。外部環境への無制限PATH/PYTHONPATH/UTTERAN_* / HF_TOKEN継承なし。実モデル/venvプロビジョニング/real stage context追加は後段。

## C-2 試験と受入
1. D1-A既存の正常終了/異常順序/ID/exit/EOF/入力hash/OOM/cancel/timeout/親SIGKILL・孫回収試験を再実行。B3 gateがそのまま拒否する試験を必須にする。
2. 独立合成ハーネスで、stage子がPython callbackに戻らないnative処理（GIL保持または同等の制御thread不応答を実証できる方式）＋孫を起動し、外側workerの強制終了後に監督者からstage treeを停止・独立照合。単なるsleepだけでnative/GILケースをPASSとしない。親/子/孫の生存はPID再利用を考慮した観測、POSIX zombieはlive memberと区別。試験自体は一時root/自分が起動したprocess限定、finallyで回収。回収不能ならその試験を失敗、共有runnerを巻き込まない。
3. launch失敗/登録競合/assign失敗/registration前のworker死亡/cleanup途中の親死亡/pipe EOF保持/異常完了/権限エラー/停止証明timeoutを可能な範囲で注入。無関係なprocessは停止されないこと。Windows Job Object nested、POSIX/Linux（macOSはrunner利用可なら）、異なるvenvの合成実processを分けて記録。未試験OSはNOT_RUN、mockと実processを区別。
4. CだけでB3との完全接続ができなくても、具体的にどこまで証明できたかと阻害条件を残す。**製品gate解除を成功条件にしない。** 既存B3 worker_clientが終了証明不足をrecovery_required側へ返すこと、既定逐次job/現行受入契約を変えていないことを回帰で確認。
5. 後段メモ: 外側所有者・stage所有者・開始/登録/終了の順序図、証拠の型/責務、異常時の回収とfail closed、OS別成立条件、private IPC拡張が必要な場合の具体案（互換/未知版拒否/秘密投影）、B3 gateの解除条件、A/B接続後の試験一覧。共有契約の最終採用・D2実並列はオーナー判断。

完了: 監督モジュールまたは既存部への限定改善、再現性のあるプロセス実試験、OS別結論・統合手順、Draft PR。未解消の安全条件を残したまま採用しない。

## 作業ルール（4タスク共通・必読）

- この指示書が当該作業の担当範囲の正本。Issue #112/#99 の「D1-B未承認」は、今回の限定先行実装のみ対象として読み替える。D1-B全体の製品採用・D2の実並列・D4・版決定は承認されていない。実装上の設計判断が本書を越える場合は、代替案・理由・具体的な差分とともにレビュー待ちにする。独立タスクに統括・統合作業を依頼しない。他のClaudeスレッドの状況・返答・成果物を待たない。
- 自分の独立clone/worktree・独立branch・一時rootのみ使用。GitHubに既存の同名ブランチがあれば、上書きせず固有suffixを付ける。指示と現行AGENTS.mdを読み、開始時にHEAD/基点とclean treeを記録。共有作業ツリーの改変、main push、他PRへのpush、force-push、共有branchのrebase、merge、Ready化、auto-merge、既存Issueのclose、tag/release・公開assetの変更を禁止。他タスクの差分をcherry-pickしない。既存の完成済み試験や証拠は保全する。
- 先行作業のため、この単位は例外として **版据置（0.1.81）**。pyproject/uv.lock/変更履歴の版更新、製品の既定経路、public API/DB/schema/GUI/Setup、実機受入状態を変更しない。依存の変更は原則禁止。必要なら一時環境の固定依存で検証し、採用条件のみ報告する。各タスクの許可範囲が優先。AGENTS.mdの他の安全・品質・privacy規則は維持する。
- Windows実機、ユーザーPC、Computer Use、Playwrightでの実機操作、VPN・LAN・資格情報・既存データrootにはアクセスしない。GPU、実機受入、gated model、利用条件の同意を代行しない。公開・匿名取得可能かつライセンスと固定revision/hashの根拠を確認できる非機密の小型試験モデルのみ、必要に応じ一時領域へ取得可能。取得不能なら模擬試験とNOT_RUNで報告。認証token・既存モデルcacheを探さない。秘密/録音/文字起こし/絶対パス/UUID/生ログをGitHubやCIに出さない。試験は合成fixture・専用一時rootを使用する。モデルやビルドartifactをcommitしない。
- 性能や安全性を推測でPASSにしない。実測・mock・静的検証・NOT_RUN・BLOCKEDを分ける。CIの失敗は固定基点での対照やログで原因を確認し、試験削除・skip化・continue-on-error・gate緩和・広いprivacy例外で回避しない。runner枯渇や通信停滞は有限リトライ後停止。既存CIを無断で拡大しない。
- 完了条件: 担当コードと回帰テストを実装し、対象テスト、ruff check/format、mypy（Linux/Win32）、uv lock --check、pytest -m "not requires_model"、関連schema/BOM/分割等AGENTS.mdの既存品質ゲート、公開前 worktree/delta scan を可能な限り実施。固定HEADに対する既存CIを確認し、未完了を明記する。GitHub Actionsは通常のPR CIで足りる範囲を優先。モデル/OS/runnerの理由で未実施なら事実を記録。過剰な網羅監査や無関係な改善は行わない（#17）。
- 結果は自分の独立Draft PR 1件に記録。PR本文に基点SHA・HEAD・指示書URL・担当ファイル・実装内容・安全境界・再現コマンド・テストの実数・CI run URL・失敗/skip/NOT_RUN・残課題・後段統合手順を記す。関連Issueには1回、PRへのリンクと匿名化した結論のみを追記。P0/P1や基点の不整合、担当外変更が必要な場合は停止して具体的根拠を報告。CIが緑でもレビュー待ちで停止する。期限を埋めるための追加開発をしない。ユーザー不在時に承認を前提とした公開や費用発生操作を行わない。
