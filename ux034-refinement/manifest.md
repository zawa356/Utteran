# UX-034 refinement screenshots (review only — not product code)

Owner instruction: https://github.com/zawa356/Utteran/pull/111#issuecomment-7759693427

- before: the previous #111 "after" images (`ux034/after/`, code `6b52011`, product code identical to the start point `f7db25677c7c409bb8969cf0e8f931581c48eec3`), copied here unchanged.
- layout-a: candidate A (single centred column, file → settings → run), captured on `1028f4a` with only the Normal grid changed to one 760 px column for the capture. Not kept in the product.
- after: adopted layout B, code SHA `1028f4a67cce86e83dc6a192c23b9779d98f305d` (branch `claude/project-thread-kfzg50`, 0.1.75).
- How: `cd frontend && npm run build && UX034_SHOTS=<folder> npx playwright test e2e/ux034-capture.v1.spec.ts --project v1`.
- Real product bundle served by `tools/ui2/serve_next_ui.py --v1` with the synthetic store, inputs, runner and setup backend.
  Headless Chromium 1280×820 (640 px where named), ja/light unless named. NOT WebView2; real-hardware checks stay in H6.
- Synthetic data only (temp paths `/tmp/utteran-s5b-e2e-*`, preset "Synthetic review", policy "Synthetic CPU"). Server-made ids are masked in magenta. PNGs carry no text/EXIF chunks.

## Layout comparison (A vs B)

| State | A: one column | B: file on top, settings │ run below (adopted) |
|---|---|---|
| Ready, 1280×820 | [A](layout-a/normal-02-ready.png) · [full](layout-a/normal-02-ready-full.png) | [B](after/normal-02-ready.png) · [full](after/normal-02-ready-full.png) |
| Finished, 1280×820 | [A](layout-a/normal-05-finished.png) · [full](layout-a/normal-05-finished-full.png) | [B](after/normal-05-finished.png) · [full](after/normal-05-finished-full.png) |
| 640 px, finished | [A](layout-a/normal-07-narrow-640-full.png) | [B](after/normal-07-narrow-640-full.png) |

Why B: at 1280×820 A puts the start button at the bottom edge and the progress/result below the fold, so a beginner has to
scroll after pressing start. B keeps start, state and result in view next to the settings. Below 880 px B becomes the same
single column as A (file → settings → run), so narrow windows lose nothing. Both use the existing three cards; B needs only CSS.

## Before / after

| Screen | Before | After |
|---|---|---|
| Normal: Preset/Policy未保存 | [before](before/normal-01-missing-settings.png) | [after](after/normal-01-missing-settings.png) |
| Normal: 準備完了 | [before](before/normal-02-ready.png) | [after](after/normal-02-ready.png) |
| Normal: 準備完了（full-page） | [before](before/normal-02-ready-full.png) | [after](after/normal-02-ready-full.png) |
| Normal: 詳細設定を展開 | [before](before/normal-03-details.png) | [after](after/normal-03-details.png) |
| Normal: 受付・待機 | [before](before/normal-04-accepted.png) | [after](after/normal-04-accepted.png) |
| Normal: 完了・結果 | [before](before/normal-05-finished.png) | [after](after/normal-05-finished.png) |
| Normal: キュー・履歴を展開（full-page） | [before](before/normal-06-recent-full.png) | [after](after/normal-06-recent-full.png) |
| Normal: 640px幅（完了後, full-page） | [before](before/normal-07-narrow-640-full.png) | [after](after/normal-07-narrow-640-full.png) |
| Normal: 英語・dark 準備完了 | [before](before/normal-08-ready-en-dark.png) | [after](after/normal-08-ready-en-dark.png) |
| Normal: パスを指定（相対パスのエラー） | — (always shown before) | [after](after/normal-09-path-entry.png) |
| Expert 1280 / 640（文言のみ） | [ux034/after](../ux034/after/expert-01-1280.png) | [after](after/expert-01-1280.png) · [640](after/expert-02-640.png) |
| Setup（文言のみ） | [ux034/after](../ux034/after/setup-03-features.png) | [welcome](after/setup-01-welcome.png) · [features](after/setup-03-features.png) · [review](after/setup-04-review.png) |
