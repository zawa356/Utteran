# Backend — current state (正本)

> **2026-12-20、0.2.0公開候補（スプリント2、[#145](https://github.com/zawa356/Utteran/pull/145)）。** 引数なしの`utteran-gui`は製品用の起動経路で、`--next-ui-v1`と同じ`create_app()`のv1境界（セッション鍵、Host/Origin、B7 `activate()`、heavy slot 1つ、停止順序）を使い、api modeは`v1`。データルートはビルドが解決するもの（`UTTERAN_DATA_ROOT`／ポータブル、なければプラットフォーム既定）で、GUIロック下で固定の製品markerを置く。G-09の開発用rootは拒否し、旧資産の移行・削除・再初期化はしない。B4証拠は製品markerのrootでも読み書きできる（下表の「既定レイアウト・配布版では証拠が置けない」を更新）。旧UIは`--legacy-ui`、旧API版新UIは`--next-ui`。Windows実機の起動は未確認。

> **2026-12-04、0.1.74開発候補。** 試行診断の保存と参照、Setupの永続終端、停止時のheavy slotの扱いは[束H H2-A](../program/h2-diagnostics-reliability.md)を参照。Windows Intel実機はNOT_RUN。

> **2026-12-01 追補:** main `f859a5d6345f4a824de5c43f6b8f1baa77688d78`（0.1.69、未リリース）と、最新実機検証対象の [Draft #103](https://github.com/zawa356/Utteran/pull/103) `0ba180a95d2763ef37f9eb9a6ed74a3e03132cb6`（0.1.73）を区別する。後者のコードレビュー・合成CIはPASS。2026-12-01実機は既存root・通常TEMP/TMPのSetup簡易試験/ready PASS、GUI実ジョブ/診断性 FAIL。実機受入中断。 現在の計画は [全体ロードマップ #17](https://github.com/zawa356/Utteran/issues/17) / [束H #105](https://github.com/zawa356/Utteran/issues/105)、診断/実ジョブ障害は [#104](https://github.com/zawa356/Utteran/issues/104)。以下の過去版の実装/提供状況表を最終候補の現況とみなさず、H1で対象SHAのコード・schema・証拠と照合する。Windows native再出力/成果物削除等の既存安全制約は解除しない。

更新: 2026-11-03 JST。開発版 **0.1.39（未リリース）**。基点 `main` = `e803ecc3`（PR #33 B8+B9 merge）。
追補: 2026-11-12 JST、開発版 **0.1.50**（B4 ready/smokeの明示実行・private evidence。下表のB4/B7行）。
追補: 2026-11-12 JST、開発版 **0.1.51**（UI-3 S5-A: `--next-ui-v1`の新UIがB5/B7の単一ジョブ経路を使う。B5 store初回並行openの競合修正。下表のB5行と[ui3/s5a](../ui3/s5a-v1-single-job.md)）。
追補: 2026-11-16 JST、開発版 **0.1.52**（束A1: backend固有分岐をエンジン宣言表へ一本化。workerの実行範囲と下表の状態は不変。[engine-adapters](engine-adapters.md)）。

## 追補（2026-11-25、0.1.71未リリース、束F）

B8 の承認済み setup に検証設定を付けると、最後の `capability_smoke` ステップが既存 B4 smoke 子を B8 の heavy slot・journal で起動し、private evidence を記録する（下表の「B4登録は拒否」「setup成功はB4 readyに昇格しない」を更新: 昇格ではなく、B4 evaluator が従来どおり証拠を読んで判定する）。`POST /api/v1/readiness-checks`（推論なし）と `GET/POST /api/v1/setup-diagnostics`（single-flight・非同期）を追加。fw-cuda の runtime/hardware fingerprint と VRAM を NVML から取得（取れなければ unknown）。CUDA 実機・Windows 実機は未受入。[ui3/f-setup](../ui3/f-setup.md)。

## 追補（2026-11-17、0.1.56未リリース、現行main）

束A1/A2/C1/C2a/C2bを[#49](https://github.com/zawa356/Utteran/pull/49)〜[#53](https://github.com/zawa356/Utteran/pull/53)でmainへ統合。HEAD `c5af76726f913e4044f6e73492fee851c2acdd8c`、[最終main CI](https://github.com/zawa356/Utteran/actions/runs/44033681672)は初回success。以下のB1〜B9統合表は先行基盤の履歴。現行のv1 runtimeは**layout v7**（C2aでjob_visibilityを追加）、一覧のETag・形式別成果物照合は[#52](https://github.com/zawa356/Utteran/pull/52)の修正を含む。

専用rootで明示起動する`--next-ui-v1`（通常：単件／Expert：原子的batch）はWindows 11実WebView2と実CPU `fw-cpu / large-v3-turbo` の差分受入**CONDITIONAL**。W-01と補助一覧同期はPASS。native DPI・Explorer D&Dは[#22](https://github.com/zawa356/Utteran/issues/22)、W-06/W-11異常系は[#55](https://github.com/zawa356/Utteran/issues/55)で未受入。旧GUI/CLIと`--next-ui`は不変、GPU経路、Windows ACL、実配布・installer等は未受入。次は安全な履歴墓標化・成果物削除[#56](https://github.com/zawa356/Utteran/issues/56)（**0.1.57でDraft PR**: layout v8、③履歴の墓標化のみ。成果物削除は全環境で無効（PR #58レビュー）、Windows実機未受入。[c2c設計](../program/c2c-deletion-design.md)）。旧時点の「Windows未受入」表記はこの追補と[W-C2レビュー](https://github.com/zawa356/Utteran/pull/53#pullrequestreview-5934044093)を優先する。

この文書群は**コードから逆引きした現在の実装**を記述する。Phaseごとの詳細仕様は各`bN/`へリンクする。
読む順番は[../README.md](../README.md)。

## 統合状態

| Phase | 内容 | main統合 | リリース |
|---|---|---|---|
| A | 契約・lifecycle・OpenAPIの**提案** | PR #30 `7318a2f` | — |
| B1/B2 | 共有DTO（`utteran_contracts`）／presentation非依存application | PR #30 | 未 |
| B3 | 1 request profile worker（`python -m utteran.worker --protocol 1`） | PR #24 `cf84f33` | 未 |
| B4 | read-only capability inventory・pure resolver | PR #25 `417e3be` | 未 |
| B5 | Preset/Policy履歴store・preview（`/api/v1` opt-in） | PR #26 `8a3f175` | 未 |
| B6 | 永続control store・transactional Outbox | PR #28 `c636555` | 未 |
| B7 | 不変Job投入・永続Queue・単一slot dispatch | PR #32 `4fbb4d1` | 未 |
| B8 | Setup Plan・承認・永続Setup実行 | PR #33 `e803ecc` | 未 |
| B9 | SSE `/events`・`/sync`・diagnostics・Outbox compaction | PR #33 `e803ecc` | 未 |
| U0〜U3 | 新UI | `--next-ui`（旧API）・`--next-ui-v1`（S5-A単一ジョブのみ、0.1.51）で opt-in | 未 |

**B7〜B9はmain統合済み・未リリース・opt-in**。通常のGUI起動（`utteran_gui/app.py` → `create_app(session_key,
repo_root=...)`）は**どれも有効化しない**。v1経路は`create_app(..., enable_v1_*=True)`を明示的に組み立てた
場合（現状はテストと開発者の明示構成のみ）に限り存在する。

## 機能ごとの提供状況

凡例: ✅ 実装済み（モデル不要テストで検証）／◐ 限定実装／— 未実装／⚠ 実機未検証

| 機能 | 状態 | 注意 |
|---|---|---|
| 旧GUI/CLI（`/api/*`、in-memory `OperationQueue`、旧wizard） | ✅ | 0.2.0から明示の`--legacy-ui`（既定は製品v1）。v1稼働中は旧queueが閉じ、旧wizard/jobs投入は409 |
| B5 Preset/Policy CRUD・preview（`/api/v1/presets` 等） | ✅ | 保存成功は実行readyを意味しない。0.1.51: 新規storeの初回openが並行しても、O_EXCLの作成者がschemaをcommitするまで他のopenerは有界待機（従来は`store_schema_unsupported`で失敗し得た。空のまま残るfileは引き続き拒否） |
| B7 execution resolution / Job batch投入 / Queue CAS制御 | ✅ | — |
| B4 明示smoke・private evidence（0.1.50） | ◐ ⚠ | 開発専用`python -m utteran_gui.capability_smoke`だけが実行。G-09 markerの専用rootのみ、GUI稼働中は拒否。refresh/resolveは読取のみ。fw-cpuのみready到達可、fw-cudaはidentity/VRAM未観測で`unknown`。**Windows fw-cpu実モデルのsmoke・readyは隔離VMで実測済み。GPU実機は未受入**（[b4/smoke](../b4/smoke.md)、[#53](https://github.com/zawa356/Utteran/pull/53)） |
| B7 Job実行（B3 worker dispatch） | ◐ ⚠ | B4のready証拠が必要。**証拠はG-09 markerの開発用rootか、0.2.0の製品marker付きrootにだけ置ける。証拠がなければ 409 `execution_unavailable`（fail closed）**。0.1.50で専用root＋明示smoke後のfw-cpuだけがadmissionを通り得る（prestartでも同じ規則）。旧CLIへのsilent fallbackはしない |
| B7 force cancel / 汎用retry以外の高度な操作 | — | `cancel_mode_unsupported` |
| B8 Setup plan（read-only）/ approval / operation | ✅ | plan作成に副作用なし |
| B8 Setup実行（モデルverify/download、Windows新規profile作成、credential preflight、smoke） | ◐ ⚠ | fake child runnerでのみ検証。**実setup.ps1・GPU・実モデルDLは未受入**。whisper.cpp(native build)・OpenVINO・既存venv rebuild・B4登録は拒否。setup成功はB4 readyに昇格しない |
| B9 SSE `/events` | ✅ ⚠ | TestClientでframing・cursor・再接続を検証。**実ブラウザ`EventSource`/WebView2は未受入** |
| B9 `/sync`（1 read transaction・snapshot paging） | ✅ | — |
| B9 diagnostics（固定code・時刻・stage・attemptのみ） | ✅ | — |
| Outbox compaction（7日超・最新100,000件より古い部分） | ✅ | 明示activate時のみ。background loopなし |
| progress / inventory_changed / fallback イベント | — | 永続証拠が無いため配信しない |
| 起動時recovery（paused・held・`recovery_required`） | ✅ ⚠ | 実process kill・Windows ACL・reparse判定は実機未受入 |
| private DBの暗号化・ACL方針・retention・完全削除 | — | **owner判断待ち**（[persistence-recovery.md](persistence-recovery.md#privacy)） |

## 既知の制約（要約）

- **fail closed**: 未検証の構成・未知のschema・確認できないownerは実行せず、409/`recovery_required`で止める。
  未対応backendへのsilent fallbackは禁止。
- **migrationは一方向**（v1→…→v6）。旧classはv6を開けない。旧版へ戻すにはactivate時の
  `operations-pre-v1-*.sqlite3`（0.1.39から**migration前のlayoutのまま**保存）を復元する。復元はtmp DBで
  テスト済みだが、実機での復元手順は未受入（[persistence-recovery.md](persistence-recovery.md#backup-と-restore)）。
- **privacy**: private DBにはPrompt・入力path等が**平文・無期限**で残り得る。公開DTOはallowlist、ログは抑制、
  `/api/v1`はsession＋Host＋Origin検証。DBのbackupも秘密を含むので公開・共有しない。
- **実機ゲート**（Windows実機、GPU、native build、実モデルDL、長時間音声、installer/portable、WebView2）は
  本ブランチの完了条件に含まれず、**確認済みではない**（[testing-and-operations.md](testing-and-operations.md#未受入ゲート)）。

## 次に読む

- 構成と依存: [components.md](components.md)
- API・状態遷移: [interfaces.md](interfaces.md)
- DB・復旧・privacy: [persistence-recovery.md](persistence-recovery.md)
- CI・E2E・運用: [testing-and-operations.md](testing-and-operations.md)
