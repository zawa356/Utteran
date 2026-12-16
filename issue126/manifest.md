# #126 multi-CUDA GPU choice: review screenshots

- before: base d28ddc7d4eb0d3839ad525bf8192dbb87a86c43e (0.1.77, Draft PR #124). The base synthetic world has no two-GPU trigger and no GPU choice, so it shows the single-GPU screens.
- after: code eb8fe3d50e5a598af9e90c1984c9dc8ca9cc92c2 (0.1.78), synthetic `two-gpus` trigger: two synthetic GPUs of the same name (8 GB / 16 GB).
- Spec: frontend/e2e/issue126-capture.v1.spec.ts (`ISSUE126_SHOTS=before|after`), headless Chromium 1280x820, ja, synthetic data only. Not a WebView2 or real-GPU acceptance.
- Note: the branch's first commit (2404f4d) carried the product tree by mistake; this commit keeps only the screenshots.

| file | content |
|---|---|
| 01-environment-detected | Setup environment step after detection (after: GPU choice, "required" note, Next disabled) |
| 02-environment-gpu-chosen | after only: the second GPU chosen |
| 03-review | Review step (after: the chosen GPU is named) |
| 04-library-policy | Default execution policy after setup (after: "使用する GPU") |
