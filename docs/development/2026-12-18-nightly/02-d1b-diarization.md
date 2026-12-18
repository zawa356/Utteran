# 夜間独立タスク B — D1-B 話者分離実アダプター接続部

目的: #99/#112。現行pyannote community-1 を独立したdiarization childから安全に利用する子側factory・ローカルoffline検証・結果変換回帰を実装する。代替ONNX/DirectML/WinMLやXPU最適化は別。
## 固定基点・分担

- リポジトリ: zawa356/Utteran。開発seed: 91ed6a37ec9706c04a2dff16c2c3487a34c49690（#132 9cfd27d6bb589dae779e1d82948b137a03c91e15 のtreeにレビュー済み #117 ebb09bc03a5ff417f48776d7f8e647794c702f22 の11ファイル差分をそのまま収録、共通祖先 #109 c575276 からの変更ファイルが交差しないことを確認済み）。既存の#132・#117のブランチは不変。このseed自体の組合せCIはまだ未確認。安定候補ではない。
- 開始: リモート `codex/d1b-nightly-base-20261218` をfetchし、この指示書4本を格納するコミットの直前の親が上記seedであることを確認。作業ブランチは指示書が載った固定コミットから作り、Draft PRのbaseは `codex/d1b-nightly-base-20261218`。このbaseは夜間固定・変更禁止。別のbaseに変えない。既存#117の元ブランチでは実装しない（CUDA精度、GPU個体確認、診断、native catalogが古いため）。初期のD1-A試験に失敗したら原因と基点を報告し、担当外の共有コードは触らない。
- D1-Aの正本: `docs/architecture/backend/stage-workers.md` / `src/utteran/stages/{contract,runner,backends,launcher,_winjob}.py`、#117、#99。最新製品の正本: #132/#130/#129/#127、`docs/architecture/backend/engine-adapters.md` と現行実装。D1-A文書の0.1.75表記は歴史的基点であり、この作業の製品版を戻す指示ではない。
- 所有境界: A=ASR専用module/ASR固有adapter、B=diarization専用module/diarization固有adapter、C=launcher・プロセス監督・B3終了証明の限定準備。A/Bはrunner, contract, backends, launcher, worker_runtime, worker_client, pipeline, 共通diagnostics・公開契約を編集しない。CはA/Bの専用moduleと個別adapterを変更しない。共有wire変更、real backend dispatch、実venv provisioning、共通proxyとB3接続、D2実並列は後続のオーナー統合タスクで行う。
- 本作業では既存D1-A `StageRequest` (stage_revision=1) を利用したローカルtyped接続まで。modelは実体の明示絶対ローカルディレクトリとし、別引数のcanonical model IDと照合する（モデル名とロード先を混同しない）。将来のwire追加は本書で許可しない。A/Bのfactoryは子側でのみ呼ぶ。結果の観測値に要求値を代入して一致を偽造しない。子は正規化WAVとモデル/承認済みruntimeを読み、親のみがjob・manifest・DB・calibration・export・resume cacheを所有する。
- 共通の統合境界: stage factoryはコンテキストマネージャで、明示 `StageRequest` と既存adapter用の子側で構築済みのtyped設定・canonical ID・必要なmanaged path・expected CUDA bindingを受け、既存ASRBackend/DiarizationBackendをyield。CUDA bindingは `tuple[str, str] | None`（正規化device、private digest）で、存在するなら `devices.expect_cuda_identities` をloadからunloadまで有効にする。値はIPC将来設計に渡すため私的、ログ・env・argvに書かない。StageRequestのprotocolは変更しない。現在のB3 gateは外さない。CPUのみの成功をGPU証拠にしない。

## 担当範囲と成果物
- 新規 `src/utteran/stages/real_diarization.py`（専用補助module可）、`tests/test_stage_real_diarization.py`、必要時 `tools/research/stage_diarization/`、`docs/architecture/backend/d1b-diarization-integration.md`。
- 必要な場合にのみ `src/utteran/diarization/{pyannote,community}.py` の固有境界を最小変更し、既存挙動を回帰固定。ASR・共通runner/contract/launcher/backends/worker_runtime/worker_client/pipeline・memory guard/calibration共通処理は変更しない。
- branch例 `claude/d1b-diarization-20261218`、関連 #99 / #112 / #126 / #104 / #108。

## B-1 実装する契約
- `prepare_diarization_stage(request: StageRequest, *, config: Config, model_id: str, cuda_identity: tuple[str, str] | None = None) -> Iterator[DiarizationBackend]` を `@contextmanager` で提供。configは既存B3の事前検証を経た子側のtyped設定（wireにraw Config全体を追加しない）。stage=diarization、backend=pyannote、canonical IDはcommunity.MODEL、request.modelはconfig.diarization.modelと一致する明示絶対ローカルディレクトリ、deviceは凍結済みCPU/CUDA/XPUの正規化値（auto拒否）、enabledとspeaker数optionも現行 `pipeline._diarization_options` と一致。矛盾する数・未知キー・不正path・model/SDK不整合をload前または既存offline load内で確実に拒否。
- `PyannoteBackend(offline=True)` と `diarization.community` の固定revision・ASSETS hash・config blob・SDK_VERSION検証を活用する。重み/PLDAは検証済みbytesのローカルload。ユーザーのHF資格情報、cache lookup、Hub pipeline fallback、推移的remote取得、設定ファイルの未知loaderを禁止。local-onlyとofflineを名目で済ませない。明示path以外の読取りを増やさない。token providerが必要でもtoken取得を呼ばない専用no-token境界を渡すこと。既存gated modelのダウンロード・利用条件同意は禁止。
- CUDA identityを子で再照合し、driverとPyTorch両方の照合結果（PyTorch UUIDなしはdriver-only/unavailableと区別）を維持。複数GPU時にbindingを失わない。bindingはprivate contextの `devices.expect_cuda_identities(diarization=...)` でload～unloadまで有効。別ordinal、見えないdevice、CPUや別GPUへの退避を拒否。XPUは既存platform/adapter・ordinal照合を維持、無条件対応範囲拡大なし。
- factoryはロードせず、既存D1-A `runner._run` 相当のload→diarize→unloadを利用。既存DiarizationResult→DiarizationPayloadのlossless検証（regular turns/exclusive turns、重複区間、speaker count、memory情報、backend/model/device）。実行結果のmodel/deviceを書き換えて要求に合わせない。元音声のタイムラインと既存alignmentに影響を与えない。
- memory guardとcalibrationは親が所有。子allocatorの既存measured値は観測値のみ、取得不能/metric mismatch/共有メモリはunknown、捏造しない。親allocatorを子GPUの値とみなさない。推論OOMは既存VramExhaustedError、明示deviceでのfallbackなし。既定のauto-only retryは親の責務として変更しない。子がcalibrationやjob manifestに書き込みをしない。
- 子専用venvの実装準備として、pyannote/Torch profile依存を列挙、他stage依存を新規に必須化せず、明示interpreter境界でテスト。共通ランタイム作成機能は後段。診断は許可された既存型のみ、後段wire提案として #104 の `gpu_identity` / memory / error種別の継承方法を記録。raw path/identity digest/生例外/話者内容なし。

## B-2 試験と受入
1. default/explicit CPU、CUDA/XPUのmock、正しい/不正モデルID・dir・hash・SDK版、auto・device mismatch、speaker options、disabled、non-local accessをモデルなしで回帰試験。欠損/不正資産は追加入手せず拒否。既存community/identityテストも実行。
2. mock pyannote/Torchでload, diarize, unloadの順序・明示bindingがload前と後に効くこと、driver-only／torch UUID mismatch、XPU条件、CPU退避なし、OOMとcancel、unload例外を確認する。mockを実機証拠にしない。
3. 既存fixtureを使って `runner._run` 相当のstage payloadと既存alignerに渡せる形式の確認。重複発話、exclusive turns、speaker count、memory unknown、非有限・逆転区間をテストする。既存wire/runnerを変更しない。可能ならテスト専用の1 request/1 childハーネスで、親importや書込みを分離し、子側だけで実adapterをmock経由で呼ぶ。
4. community-1実モデル推論は新規取得や資格情報探索をしないため原則NOT_RUN。実GPU/Windows/XPU/CUDAもNOT_RUN。仮に公開合成モデルで試した場合もcommunity-1実推論とは記録を分ける。
5. 統合メモにfactoryのexact signature、canonical IDとlocal path/result IDの照合、GPU binding、diagnostic/memoryのparent transport、ステージ別venvの依存、B3接続時の残りの安全試験を明記。

完了: factory＋offline・identity・結果契約の直接試験と縦試験＋文書／独立Draft PR。D1-B全体・実モデル品質にPASSを付けない。

## 作業ルール（4タスク共通・必読）

- この指示書が当該作業の担当範囲の正本。Issue #112/#99 の「D1-B未承認」は、今回の限定先行実装のみ対象として読み替える。D1-B全体の製品採用・D2の実並列・D4・版決定は承認されていない。実装上の設計判断が本書を越える場合は、代替案・理由・具体的な差分とともにレビュー待ちにする。独立タスクに統括・統合作業を依頼しない。他のClaudeスレッドの状況・返答・成果物を待たない。
- 自分の独立clone/worktree・独立branch・一時rootのみ使用。GitHubに既存の同名ブランチがあれば、上書きせず固有suffixを付ける。指示と現行AGENTS.mdを読み、開始時にHEAD/基点とclean treeを記録。共有作業ツリーの改変、main push、他PRへのpush、force-push、共有branchのrebase、merge、Ready化、auto-merge、既存Issueのclose、tag/release・公開assetの変更を禁止。他タスクの差分をcherry-pickしない。既存の完成済み試験や証拠は保全する。
- 先行作業のため、この単位は例外として **版据置（0.1.81）**。pyproject/uv.lock/変更履歴の版更新、製品の既定経路、public API/DB/schema/GUI/Setup、実機受入状態を変更しない。依存の変更は原則禁止。必要なら一時環境の固定依存で検証し、採用条件のみ報告する。各タスクの許可範囲が優先。AGENTS.mdの他の安全・品質・privacy規則は維持する。
- Windows実機、ユーザーPC、Computer Use、Playwrightでの実機操作、VPN・LAN・資格情報・既存データrootにはアクセスしない。GPU、実機受入、gated model、利用条件の同意を代行しない。公開・匿名取得可能かつライセンスと固定revision/hashの根拠を確認できる非機密の小型試験モデルのみ、必要に応じ一時領域へ取得可能。取得不能なら模擬試験とNOT_RUNで報告。認証token・既存モデルcacheを探さない。秘密/録音/文字起こし/絶対パス/UUID/生ログをGitHubやCIに出さない。試験は合成fixture・専用一時rootを使用する。モデルやビルドartifactをcommitしない。
- 性能や安全性を推測でPASSにしない。実測・mock・静的検証・NOT_RUN・BLOCKEDを分ける。CIの失敗は固定基点での対照やログで原因を確認し、試験削除・skip化・continue-on-error・gate緩和・広いprivacy例外で回避しない。runner枯渇や通信停滞は有限リトライ後停止。既存CIを無断で拡大しない。
- 完了条件: 担当コードと回帰テストを実装し、対象テスト、ruff check/format、mypy（Linux/Win32）、uv lock --check、pytest -m "not requires_model"、関連schema/BOM/分割等AGENTS.mdの既存品質ゲート、公開前 worktree/delta scan を可能な限り実施。固定HEADに対する既存CIを確認し、未完了を明記する。GitHub Actionsは通常のPR CIで足りる範囲を優先。モデル/OS/runnerの理由で未実施なら事実を記録。過剰な網羅監査や無関係な改善は行わない（#17）。
- 結果は自分の独立Draft PR 1件に記録。PR本文に基点SHA・HEAD・指示書URL・担当ファイル・実装内容・安全境界・再現コマンド・テストの実数・CI run URL・失敗/skip/NOT_RUN・残課題・後段統合手順を記す。関連Issueには1回、PRへのリンクと匿名化した結論のみを追記。P0/P1や基点の不整合、担当外変更が必要な場合は停止して具体的根拠を報告。CIが緑でもレビュー待ちで停止する。期限を埋めるための追加開発をしない。ユーザー不在時に承認を前提とした公開や費用発生操作を行わない。
