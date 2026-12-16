# UX-034 screenshots (review only — not product code)

- before: code SHA `c57527674e3a6edb8bb2ce641daa86d43a93dba5` (#109 head, 0.1.75)
- after: code SHA `6b52011985b74e820eb0b705552e29c37d0a48e7` (branch `claude/project-thread-kfzg50`, 0.1.75; product code identical to `ba36072`)
- How: `cd frontend && npm run build && UX034_SHOTS=<before|after> npx playwright test e2e/ux034-capture.v1.spec.ts --project v1`
  (spec `frontend/e2e/ux034-capture.v1.spec.ts`; the before run used the same spec on a worktree of the base SHA).
- Real product bundle served by `tools/ui2/serve_next_ui.py --v1` with the synthetic store, inputs, runner and setup backend.
  Headless Chromium 1280×820 (640 px where named), ja/light unless named. NOT WebView2; real-hardware checks stay in H6.
- Synthetic data only: temp paths `/tmp/utteran-s5b-e2e-*`, preset "Synthetic review", policy "Synthetic CPU", GPU "NVIDIA Synthetic GPU".
  Server-made ids (job ids, pre_/pol_ ids) are masked in magenta. PNGs carry no text/EXIF chunks.
- Viewport images unless marked full-page (full-page expands the inner scroll area).

| Screen | Before | After |
|---|---|---|
| Normal: Preset/Policy未保存（開始不可の具体的エラーと復旧導線） | [before](before/normal-01-missing-settings.png) | [after](after/normal-01-missing-settings.png) |
| Normal: Preset/Policy未保存（開始不可の具体的エラーと復旧導線）（full-page） | [before](before/normal-01-missing-settings-full.png) | [after](after/normal-01-missing-settings-full.png) |
| Normal: 準備完了（ファイル・出力先・基本設定） | [before](before/normal-02-ready.png) | [after](after/normal-02-ready.png) |
| Normal: 準備完了（ファイル・出力先・基本設定）（full-page） | [before](before/normal-02-ready-full.png) | [after](after/normal-02-ready-full.png) |
| Normal: 詳細（モデル・話者数）を展開 | [before](before/normal-03-details.png) | [after](after/normal-03-details.png) |
| Normal: 詳細（モデル・話者数）を展開（full-page） | [before](before/normal-03-details-full.png) | [after](after/normal-03-details-full.png) |
| Normal: 受付・待機（キュー一時停止の案内） | [before](before/normal-04-accepted.png) | [after](after/normal-04-accepted.png) |
| Normal: 完了・結果 | [before](before/normal-05-finished.png) | [after](after/normal-05-finished.png) |
| Normal: 完了・結果（full-page） | [before](before/normal-05-finished-full.png) | [after](after/normal-05-finished-full.png) |
| Normal: キューと最近のジョブを展開 | [before](before/normal-06-recent.png) | [after](after/normal-06-recent.png) |
| Normal: キューと最近のジョブを展開（full-page） | [before](before/normal-06-recent-full.png) | [after](after/normal-06-recent-full.png) |
| Normal: 640px幅（完了後） | [before](before/normal-07-narrow-640.png) | [after](after/normal-07-narrow-640.png) |
| Normal: 640px幅（完了後）（full-page） | [before](before/normal-07-narrow-640-full.png) | [after](after/normal-07-narrow-640-full.png) |
| Normal: 英語・dark 準備完了 | [before](before/normal-08-ready-en-dark.png) | [after](after/normal-08-ready-en-dark.png) |
| Expert: 標準幅 3ペイン（観察のみ、コード変更なし） | [before](before/expert-01-1280.png) | [after](after/expert-01-1280.png) |
| Expert: 640px幅（観察のみ） | [before](before/expert-02-640.png) | [after](after/expert-02-640.png) |
| 管理の集約先: Expert 設定 › プリセット（観察のみ） | [before](before/expert-settings-presets.png) | [after](after/expert-settings-presets.png) |
| Setup: 初回 ようこそ（観察のみ） | [before](before/setup-01-welcome.png) | [after](after/setup-01-welcome.png) |
| Setup: 実行環境とモデル（観察のみ、UX-007所管） | [before](before/setup-02-environment.png) | [after](after/setup-02-environment.png) |
| Setup: 使用する機能（観察のみ） | [before](before/setup-03-features.png) | [after](after/setup-03-features.png) |
| Setup: 使用する機能（観察のみ）（full-page） | [before](before/setup-03-features-full.png) | [after](after/setup-03-features-full.png) |
| Setup: 内容の確認（観察のみ） | [before](before/setup-04-review.png) | [after](after/setup-04-review.png) |
| Setup: 内容の確認（観察のみ）（full-page） | [before](before/setup-04-review-full.png) | [after](after/setup-04-review-full.png) |
