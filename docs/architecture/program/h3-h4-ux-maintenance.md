# 束H H3＋H4 UI/UX仕上げ・保守改善・CI効率化（2026-12-16 JST、0.1.75）

[正式指示](https://github.com/zawa356/Utteran/issues/105#issuecomment-7754129935)。基点 #107 `50718b8`（0.1.74）。工程の正本は [#105](https://github.com/zawa356/Utteran/issues/105)、UX台帳は [#100](https://github.com/zawa356/Utteran/issues/100)。合成のChromium・CIでの確認であり、実WebView2・Windows DPI/IME・native picker/D&D・実GPUは H6（NOT_RUN）。

## UX-021 初回の開始1回（方式）

- Setup開始要求に任意の `first_run_dispatch`（B8 `SetupStart`）を追加した。初回ウィザードの［開始］だけが送る。
- ストアは開始と同じトランザクションで、次をすべて満たす場合にだけ dispatch を running にする。dispatch が paused、leaseなし、キュー項目は今回のSetupだけ、他の未完了・回復待ちoperationなし、ジョブと成功済みoperationが一度もない、最新のdispatch変更が起動時回復の停止（`recovery_paused`）。利用者の一時停止や履歴の圧縮で由来が分からない場合は変更しない（fail closed）。
- 条件を満たさない場合はキューを変更せず、従来の明示「実行を再開」を案内する。既存ジョブ・保留・回復待ちは再開しない。冪等キーの再送は元の応答を返し、二重の変更はない。再起動後は回復処理が保留するため、明示操作が必要なまま。
- 停止の由来は「dispatchが実際に running→paused へ変わったイベント」で判定する。回復処理は既に停止中でも待機項目をholdすると `recovery_paused` を記録するため、最新の理由だけでは利用者の停止を上書きし得た（オーナー先行レビューP1で修正）。変化点が履歴の圧縮で見えない場合は由来不明として変更しない。
- 回帰: `tests/test_h3_first_run_dispatch.py`（初回、フラグなし、再送、利用者の停止、利用者の停止後に回復holdと取消を挟む経路、再開後の再起動、既存・保留、成功済み、取消済みの前回、既存ジョブ、由来不明、拒否された開始）。最初の9件は旧実装で実行し全件FAIL。後から追加した3件は、利用者停止＋回復holdの1件を修正前の実装でFAILと確認し、他は旧版未実行。

## 対応表

| ID | 状態 | 内容 |
|---|---|---|
| UX-021 / H1-22 | 対応 | 上記。 |
| UX-020 | 対応 | 初回で停止が残る場合の文言をSetupの待機として短く説明。 |
| UX-028 / H1-09 | 対応 | 成功後の［完了］はSetupページからも文字起こしへ。検証・失敗・取消・実行中は従来の戻り先（`goesHomeAfterDone`）。 |
| UX-033 / H1-24 | 対応 | 標準↔カスタム往復で明示したモデル・主モデル・話者分離を保持。明示がなければ推奨に追従。plan・承認は従来どおり失効。 |
| UX-029 / H1-10 | 対応 | 出力先は「明示個別 > 明示共通（保存済み含む） > 各入力の親」。親はWindows（drive/UNC）では `\` と `/`、POSIXでは `/` だけで切る（先行レビューP2）。クライアントで確定し `output_dir` として送るため、サーバーの検証・上書き防止とsnapshotが同じ値を見る。旧snapshotは不変。親が分からない入力は従来どおり未指定エラー。 |
| UX-030 / H1-11 | 対応（合成のみ） | ログダイアログを1枚の `v-card`（本文スクロール＋操作）に統合、長パス折返し、Esc、閉じた後のfocus復帰。WebView2の原因は未確定でH6。 |
| UX-032 / H1-12 | 対応 | メモリをRAM（システムメモリ）／VRAM／種類不明で表記（共有メモリはDTOにないため表示しない）。工程詳細の時刻はUTCオフセット付き。 |
| UX-019/025/031 | 既対応 | H2の失敗対象・原因・試行ログ導線を確認。変更した文言のみ日英を確認。 |
| UX-022/023/024 | 既対応 | 工程名＋対象＋状態、再利用の短い状態、失敗見出しの具体化。 |
| UX-014/015 | 保留 | 既知モデル分と未算出分の分離には計画ハッシュに入る `Estimate` の契約変更が必要。既存planとの整合を含めowner判断へ。取得済み除外・「未算出」表示は既存。 |
| UX-016/017 | 保留 | 実ビルドか再利用かはplan時点で決まらない（実行時判定）。区別にはplan項目の追加が必要。 |
| UX-001〜013/018/027 | 既対応 | 代表画面とE2Eで確認。UX-007/011は対象外。 |
| H1-14 | 対応 | `components/statusVisual.ts` を共通化し、取消の色・アイコンを統一。 |
| H1-13 | 対応（試験のみ） | `tests/test_profile_definition_consistency.py` が setup.ps1・core・GUI・pyproject・contracts のprofile/extrasの不一致を検出。データ共有はcore-free GUIとPowerShell pre-uvを崩すため見送り。 |
| H1-19 | 対応 | cursor継続で全IDを読み直さない（フィルタはcursor MACで束縛）。合成計測：継続1回あたり 100件 0.90→0.06 ms、1,000件 2.66→0.07 ms、10,000件 13.9→0.12 ms。初回ページ（10,000件で約5 s）は上限設計の別課題。 |
| H1-20 | 対応（境界の明示） | `transport/sync.ts`・`reducer.ts` は試験資産と明記、`ifMatch` を `api/ifMatch.ts` へ分離。H5向け: `api/v1.ts` の `syncAll`・`eventsUrl`・sync/event parser は試験専用で、将来分割候補。 |
| H1-08 / H1-15 / H1-16 | 保留 | 指示どおり。 |

表示の小修正（代表画面で発見）: 工程詳細の「状態」列が1文字ずつ折り返す問題、このPCカードでラベルが値列を圧迫する問題。

## CI効率化

- Windows pytest を3つのファイルshardに分割（`tools/ci_test_shards.py`、標準ライブラリのみ、`--check` で全ファイルがちょうど1回含まれることを各shardで検査）。xdist・新依存なし。Job Object 20回・B6 10回の反復はshard 3で継続。集約ゲート「Full product quality gate」は `needs.windows-tests.result` を見るため、どのshardが失敗・取消・skipでも通過しない。和集合の収集数は全体と同じ（2392件）。
- 基準（Full #49541940137 / #49468477097）: Windows pytest のjob 603 s / 575 s（試験本体 533 s / 481 s、queue待ちは数秒）。E2E 1〜3 は 399/469/404 s・336/476/356 s。
- Playwright のshard再配分は保留（shard 2 が恒常的に約70〜130 s長いが、`--shard` はファイル単位で、job名変更が集約ゲートに波及する）。
- トレードオフ: Windows runnerが同時に2台増え、準備時間ぶん総分数が1〜2分増える見込み。前後比較は統合候補のCIで記録する。

## 検証

最終HEADの数値はDraft PRに記録する。実機（WebView2・GPU・Windows DPI/IME/D&D）は NOT_RUN。
