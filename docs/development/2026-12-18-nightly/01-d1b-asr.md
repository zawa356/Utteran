# 夜間独立タスク A — D1-B ASR実アダプター接続部

目的: #99/#112。faster-whisper と whisper.cpp の現行実装を、将来の独立ASR stage childから安全に利用できるよう、D1-Aのtyped requestに接続する子側factory・拒否検証・回帰試験を実装する。既定製品とは未接続。OpenVINO GenAI追加、VAD共通化、ASR最適化は含めない。

## 固定基点・分担

- リポジトリ: zawa356/Utteran。開発seed: 91ed6a37ec9706c04a2dff16c2c3487a34c49690（#132 9cfd27d6bb589dae779e1d82948b137a03c91e15 のtreeにレビュー済み #117 ebb09bc03a5ff417f48776d7f8e647794c702f22 の11ファイル差分をそのまま収録、共通祖先 #109 c575276 からの変更ファイルが交差しないことを確認済み）。既存の#132・#117のブランチは不変。このseed自体の組合せCIはまだ未確認。安定候補ではない。
- 開始: リモート `codex/d1b-nightly-base-20261218` をfetchし、この指示書4本を格納するコミットの直前の親が上記seedであることを確認。作業ブランチは指示書が載った固定コミットから作り、Draft PRのbaseは `codex/d1b-nightly-base-20261218`。このbaseは夜間固定・変更禁止。別のbaseに変えない。既存#117の元ブランチでは実装しない（CUDA精度、GPU個体確認、診断、native catalogが古いため）。初期のD1-A試験に失敗したら原因と基点を報告し、担当外の共有コードは触らない。
- D1-Aの正本: `docs/architecture/backend/stage-workers.md` / `src/utteran/stages/{contract,runner,backends,launcher,_winjob}.py`、#117、#99。最新製品の正本: #132/#130/#129/#127、`docs/architecture/backend/engine-adapters.md` と現行実装。D1-A文書の0.1.75表記は歴史的基点であり、この作業の製品版を戻す指示ではない。
- 所有境界: A=ASR専用module/ASR固有adapter、B=diarization専用module/diarization固有adapter、C=launcher・プロセス監督・B3終了証明の限定準備。A/Bはrunner, contract, backends, launcher, worker_runtime, worker_client, pipeline, 共通diagnostics・公開契約を編集しない。CはA/Bの専用moduleと個別adapterを変更しない。共有wire変更、real backend dispatch、実venv provisioning、共通proxyとB3接続、D2実並列は後続のオーナー統合タスクで行う。
- 本作業では既存D1-A `StageRequest` (stage_revision=1) を利用したローカルtyped接続まで。modelは実体の明示絶対ローカルディレクトリとし、別引数のcanonical model IDと照合する（モデル名とロード先を混同しない）。将来のwire追加は本書で許可しない。A/Bのfactoryは子側でのみ呼ぶ。結果の観測値に要求値を代入して一致を偽造しない。子は正規化WAVとモデル/承認済みruntimeを読み、親のみがjob・manifest・DB・calibration・export・resume cacheを所有する。
- 共通の統合境界: stage factoryはコンテキストマネージャで、明示 `StageRequest` と既存adapter用の子側で構築済みのtyped設定・canonical ID・必要なmanaged path・expected CUDA bindingを受け、既存ASRBackend/DiarizationBackendをyield。CUDA bindingは `tuple[str, str] | None`（正規化device、private digest）で、存在するなら `devices.expect_cuda_identities` をloadからunloadまで有効にする。値はIPC将来設計に渡すため私的、ログ・env・argvに書かない。StageRequestのprotocolは変更しない。現在のB3 gateは外さない。CPUのみの成功をGPU証拠にしない。

## 担当範囲と成果物
- 新規 `src/utteran/stages/real_asr.py`（必要なら同名の専用補助module）、`tests/test_stage_real_asr.py`、必要に応じ `tools/research/stage_asr/` の小さな専用実験ハーネス、`docs/architecture/backend/d1b-asr-integration.md`。
- ASR固有の必要な変更に限り `src/utteran/asr/{faster_whisper,whisper_cpp,registry}.py` 等。変更理由を個々に記録し既存挙動を試験で維持。native verifier、device/compute共通判定、親pipeline、共通runner・IPCを変更しない。設計上不可ならその部分を止める。
- branch例 `claude/d1b-asr-20261218`。PR対象は上記固定seedのbranch。関連 #99 / #112 / #128 / #126 / #104。

## A-1 実装する契約
- `prepare_asr_stage(request: StageRequest, *, config: Config, model_id: str, native_root: Path | None = None, model_root: Path | None = None, cuda_identity: tuple[str, str] | None = None) -> Iterator[ASRBackend]` を `@contextmanager` で提供（引数configは呼出側が既存B3検証を経た子内の明示Config、wireにConfig全体を追加しない）。`request.stage == "asr"`、asr optionsのみ、backendはfaster-whisper/whisper-cppの固定表、canonical model IDがengine catalog、request.modelがconfig.asr.modelの絶対ローカル実体、deviceとcomputeが凍結済み設定に一致することを確認する。相対/空/Hub ID/auto/未知型、必要path/モデルファイル欠損、明示variant不一致を load 前拒否。正確な拒否codeは既存WorkerErrorCodeを再利用し、例外の原文を露出しない。設定optionは `pipeline._asr_options` の現行ワード時刻分岐に照らし、無視できない差は拒否。D1-Aの型では表現できない情報は統合文書へ残す。新規任意plugin/module importを作らない。
- `worker_runtime.explicit_config/offline_preflight` と `asr.registry.create_asr_backend` を設計参照。faster-whisper は `local_only=True`、whisper.cppは `private_model=(model_id, local_dir)` と固定variant。汎用のConfig.load、既定backend選択、HF自動取得、暗黙token・cache探索、別deviceやnative variantへのfallbackを禁止。CT2の #128 正常具体化（int8→supportedなint8_float32/int8_float16）の既存単一規則を維持、明示具体型/不明値/非量子化の受理範囲は広げない。
- CUDAアダプターは凍結済みordinal/identityを子で再確認する。複数GPUでprivate bindingを必須とする既存条件、CUDA_VISIBLE_DEVICES等で照合が不能なら停止。bindingをenvへコピーして済ませない。単体GPUも現行の安全規則を弱めない。nativeでは固定配布catalog・NativeBuilder.worker_executableと期待route確認をそのまま使う。runnableでない配布版、余分DLL、pin不一致、OpenVINO版不一致は実行しない。
- 重要: 現行private whisper.cppは `resolve_data_paths().native/models` を参照し、stage childは意図的にUTTERAN_DATA_ROOTを継承しない。明示の管理下native/model rootが必要ならASR private constructorの型付けされた注入点を最小追加する（既定の旧呼出は完全互換）。caller由来の任意exe/path/variantを許す仕組みは作らない。適用可能なら既存trusted native root/モデル管理の照合を再利用し、解決できない場合はfail closedとして記録。VADのSileroモデル欠落は無断offにせず拒否。私的prompt/音声pathをargvに露出しない現行stdin/relative stagingを保持する。
- factoryの利用者は既存D1-A `runner._run` 相当でload→transcribe→unloadを呼ぶ。factoryはモデルをロードしない。expected_cuda contextと必要な診断収集がload～unload中に有効であること。既存result/TranscriptionPayloadへの往復、元の音声時間基準・word timestamps/VAD/beam/promptを比較。結果model_idが現行adapterでcanonical ID／local pathのいずれかを実際に返すか確認し、親のD1-A `_check_identity` と整合する将来の照合案を記述。要求値を実測として埋め戻さない。
- 子専用venvは現行profile依存を利用した明示Pythonでテスト可能にする。共通StageRuntime・envの改変やvenv作成機能はC/後段の担当。ASR側からtorch/pyannoteが必須になるような新依存を導入しない。特定のLinux環境のみの結果でWindows実行を保証しない。

## A-2 試験と受入
1. backend/option/device/model/routeの正常・異常、unknown/auto/別ordinal/不正binding、path不正・欠損モデル、unknown runtimeの拒否をモデル不要テストで固定。失敗時adapter loadが呼ばれないこと。
2. faster-whisper local-onlyのロード・推論・unload、int8可否/実効値の模擬検証、GPU不一致を拒否。whisper.cpp private variant/VAD、pin済み実行入口、frozen options、native子失敗の固定エラーを模擬で検証。現行 #126/#128/#132 の関係試験も実行。
3. 既存fixtureを使い、factoryと `runner._run` による縦経路をモデルなしでテスト。可能ならテスト専用の1 request/1 childハーネスで親子を分け、親への推論依存importなし、private contextがargv/env/debugに露出しないことを立証。**共通runnerを登録変更しない**。実CPU推論は明示匿名の固定tinyモデル＋既存合成音声で可能な場合だけ。実GPU/Intel/WindowsユーザーPCはNOT_RUN。
4. abort/初期化失敗/unload失敗で成功しない。子の結果を未検証で親が受け入れない。既存動作のテストに回帰がないこと。
5. 統合メモにfactory署名、必要なtyped private context（canonical ID/local path/variant/native root/model root/identity/実効精度とroute）、親の `_asr_options`/proxy名問題、diagnostic transportの必要項目、stage別venv依存、残る試験を明記し、実dispatchは別PRで解禁とする。

完了: factory＋実adapter経路の単体/縦試験＋文書、Draft PR。CPU実モデル未実施でも限定実装として報告、D1-B全体の完了とはしない。

## 作業ルール（4タスク共通・必読）

- この指示書が当該作業の担当範囲の正本。Issue #112/#99 の「D1-B未承認」は、今回の限定先行実装のみ対象として読み替える。D1-B全体の製品採用・D2の実並列・D4・版決定は承認されていない。実装上の設計判断が本書を越える場合は、代替案・理由・具体的な差分とともにレビュー待ちにする。独立タスクに統括・統合作業を依頼しない。他のClaudeスレッドの状況・返答・成果物を待たない。
- 自分の独立clone/worktree・独立branch・一時rootのみ使用。GitHubに既存の同名ブランチがあれば、上書きせず固有suffixを付ける。指示と現行AGENTS.mdを読み、開始時にHEAD/基点とclean treeを記録。共有作業ツリーの改変、main push、他PRへのpush、force-push、共有branchのrebase、merge、Ready化、auto-merge、既存Issueのclose、tag/release・公開assetの変更を禁止。他タスクの差分をcherry-pickしない。既存の完成済み試験や証拠は保全する。
- 先行作業のため、この単位は例外として **版据置（0.1.81）**。pyproject/uv.lock/変更履歴の版更新、製品の既定経路、public API/DB/schema/GUI/Setup、実機受入状態を変更しない。依存の変更は原則禁止。必要なら一時環境の固定依存で検証し、採用条件のみ報告する。各タスクの許可範囲が優先。AGENTS.mdの他の安全・品質・privacy規則は維持する。
- Windows実機、ユーザーPC、Computer Use、Playwrightでの実機操作、VPN・LAN・資格情報・既存データrootにはアクセスしない。GPU、実機受入、gated model、利用条件の同意を代行しない。公開・匿名取得可能かつライセンスと固定revision/hashの根拠を確認できる非機密の小型試験モデルのみ、必要に応じ一時領域へ取得可能。取得不能なら模擬試験とNOT_RUNで報告。認証token・既存モデルcacheを探さない。秘密/録音/文字起こし/絶対パス/UUID/生ログをGitHubやCIに出さない。試験は合成fixture・専用一時rootを使用する。モデルやビルドartifactをcommitしない。
- 性能や安全性を推測でPASSにしない。実測・mock・静的検証・NOT_RUN・BLOCKEDを分ける。CIの失敗は固定基点での対照やログで原因を確認し、試験削除・skip化・continue-on-error・gate緩和・広いprivacy例外で回避しない。runner枯渇や通信停滞は有限リトライ後停止。既存CIを無断で拡大しない。
- 完了条件: 担当コードと回帰テストを実装し、対象テスト、ruff check/format、mypy（Linux/Win32）、uv lock --check、pytest -m "not requires_model"、関連schema/BOM/分割等AGENTS.mdの既存品質ゲート、公開前 worktree/delta scan を可能な限り実施。固定HEADに対する既存CIを確認し、未完了を明記する。GitHub Actionsは通常のPR CIで足りる範囲を優先。モデル/OS/runnerの理由で未実施なら事実を記録。過剰な網羅監査や無関係な改善は行わない（#17）。
- 結果は自分の独立Draft PR 1件に記録。PR本文に基点SHA・HEAD・指示書URL・担当ファイル・実装内容・安全境界・再現コマンド・テストの実数・CI run URL・失敗/skip/NOT_RUN・残課題・後段統合手順を記す。関連Issueには1回、PRへのリンクと匿名化した結論のみを追記。P0/P1や基点の不整合、担当外変更が必要な場合は停止して具体的根拠を報告。CIが緑でもレビュー待ちで停止する。期限を埋めるための追加開発をしない。ユーザー不在時に承認を前提とした公開や費用発生操作を行わない。
