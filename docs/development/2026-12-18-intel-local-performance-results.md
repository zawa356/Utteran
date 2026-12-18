# D3-B Intel実機性能検証・H7公開資産受入（2026-12-18）

## 判定

- D3-B：研究検証 PASS（限定した入力・モデル・実機条件での比較）。製品採用は CONDITIONAL、別承認。
- H7：CONDITIONAL。公開済みVulkan資産のCLI受入はPASS。新UI/通常Setup・製品ジョブ経路はNOT_RUN。
- 0.2.0候補の版、依存、native pin、製品コードは未変更。性能最適化は次期版の候補とし、0.2.0公開条件に追加しない。
- 実機担当の匿名化済み報告に基づき、オーナーレビューで数値・証拠範囲・研究probeの実装を確認。レビュー側で実機再実行はしていない。生ログ・音声・認識本文・ローカルパス・端末固有識別子・認証情報は転載しない。

## 条件

| 対象 | 固定ソース |
|---|---|
| 0.1.81/H7 | #132 `9cfd27d6bb589dae779e1d82948b137a03c91e15` |
| ASR研究probe | #123 `0b97a505a0b456608e329d5cef156bc35e57c346` |
| XPU研究probe（0.1.75系） | #119 `9e44fcbd0ce5500bfa133235efcc140d97d5603b` |
| 非機密benchmark fixture | #116 `3de47f88ee4ce1e6bd3b5d46020aaf68b9cca59c` |

Windows x64 / Intel Arc 140T。ASRはVulkan、ggml-base、ja、同一入力・設定を使用。話者分離はpyannote.audio 4.0.7、community-1、Torch 2.11.0+xpu、オフライン、明示device。ASR probeは0.1.81 venvで実行、word変換ファイルは#123と同一と報告。話者分離probeは0.1.75系のため0.1.81統合経路の性能を示さない。v1.9.6は公式タグに既存4 patchを適用したローカル研究ビルドで、配布・pinなし。短尺25.8秒（ASR）/99.1秒（話者分離）、中尺611秒（3話者・Windows TTS反復fixture）。実会話ないし60分の品質・E2Eは未検証。

## H7 CLI受入 (#8, #22, #132)

| 工程 | 判定・証拠 |
|---|---|
| 公開Release native-whisper-cpp-v1.9.2-r1 / Vulkan資産の取得 | PASS、4.1秒、16,851,308 bytes |
| 固定カタログ size・ZIP SHA-256 | PASS、実機側の独立計算と一致 |
| manifest hash / fail-closed導入 | PASS（install内部検査、独立manifest再計算なし。異常系の全数実機試験ではない） |
| verify --smoke | PASS（PE依存・clean PATH --help。モデル指定推論smokeは未実施） |
| 同じ資産の再利用 | PASS、1.7秒 |
| Arc Vulkan実推論 | PASS（導入済みwhisper-cli＋研究probe、backend/deviceのログ証拠、終了コード0、fallback痕跡なし） |
| 新UI・通常Setup・製品v1ジョブ・アプリ再起動・GUI終了 | NOT_RUN（CLI/Pythonのみの指示） |
| CPU / OpenVINO / OpenVINO+Vulkan variant | NOT_RUN |

P0/P1疑いの報告なし。製品本体のH7全体PASS・公開承認を意味しない。既存受入証拠は保持し、当該候補の未実施経路は別途判断。

## ASR：FA/DTW（実測）

| ID | 版・実効設定 | 25.8s median [min–max] (n=5) | CER |
|---|---|---:|---:|
| A1 | v1.9.2 DTW on / FA off | 4.935 [4.460–5.070] s | 0.0328 |
| A2 | v1.9.2 DTW off / FA on | 3.093 [2.778–3.140] s | 0.0328 |
| A3 | v1.9.6 DTW on / FA off | 4.827 [4.748–7.271] s | 0.0328 |
| A4 | v1.9.6 DTW off / FA on | 3.205 [3.125–10.483] s | 0.0328 |

DTW off/FA off の参考中央値は v1.9.2 4.521s、v1.9.6 3.893s。各runに約0.27sのモデルloadを含む。OS cacheは暖気、独立cold計測なし。v1.9.6には外れ値あり（原因未調査）。v1.9.6の採用を支持する速度優位はこの条件では立証されない（別モデルでは未評価）。短尺ではword数122、単調性、最大word長1.31s、テキスト同一。A2-A1 word時刻差は最大0.16s、平均0.006s。

| v1.9.2 / 611s (n=3) | median [min–max] | RTF | A1比 | CER | word数 |
|---|---:|---:|---:|---:|---:|
| A1 DTW on / FA off | 95.3 [94.5–96.4] s | 0.156 | 1.00 | 0.1222 | 2940 |
| A2 DTW off / FA on | 53.0 [52.9–55.6] s | 0.087 | 1.80 | 0.1183 | 2957 |

A2は44.4%処理時間削減。CER悪化なし、単調性あり。最大word長1.86sは同じ。word数差+17と時刻差分布は未解析。報告の境界跨ぎ割合は0.0289→0.0291だが正解turn使用か等間隔仮想境界かを追加確認するまで実話者境界の品質保証に使わない。製品Alignment・exclusive turn後の話者割当の比較はNOT_RUN。ASR peak memoryはunknown。FA/DTWを同時指定したprobeではDTWが無効になった警告を確認（この実測条件）。採用時に実効設定を検証し、DTW/FAの扱いを製品全体で無断変更しない。

## 話者分離：XPU embedding autocast・batch（実測）

短尺99.07s、timed n=3、segmentation batch=32。モデルparameterのdevice照合とaccelerator allocation観測あり。DERは正解turnに対する値（probeのUEM近似に依拠）。FP32/BF16はregular DER vs baseline=0、正解DER=0.0960、3話者/25 turn/短turn1。FP16は全batchでDER=0.6234、2話者/25 turn/短turn2、baselineとの差DER=0.570。

| 構成 | median s | segmentation / embedding s | XPU基準比 | peak allocated GiB | 判定 |
|---|---:|---:|---:|---:|---|
| CPU FP32 emb32 | 37.29 | 1.89 / 35.32 | 0.45 | n/a | 参考 |
| XPU FP32 emb32 | 16.68 | 2.80 / 13.80 | 1.00 | 1.89 | 基準 |
| XPU FP32 emb1 | 19.12 | 3.82 / 15.21 | 0.87 | 0.37 | 遅い |
| XPU FP32 emb8（dtype証拠異常） | 16.09 | 3.36 / 12.75 | 1.04 | 0.42 | 保留 |
| XPU BF16 emb1 | 13.82 | 4.13 / 9.60 | 1.21 | 0.37 | 候補 |
| XPU BF16 emb8 | 8.57 [7.54–8.99] | 3.35 / 4.45 | 1.95 | 0.37 | 優先候補 |
| XPU BF16 emb32 | 9.23 [8.84–9.51] | 3.41 / 5.74 | 1.81 | 0.97 | 候補 |
| XPU FP16 emb1 / 8 / 32 | 14.29 / 7.53 / 9.09 | — | — | — | 品質退行、不採用 |

CPU比でXPU既定は2.24倍。BF16 emb8とemb32の時間範囲は重複するが、emb8のpeak allocatedが小さい。segmentationやclusteringはBF16化していない。

| 611s | timed seconds | median s | RTF (median/611) | seg / emb s | 正解DER | 話者数/turn/短turn | peak allocated GiB |
|---|---|---:|---:|---|---:|---|---:|
| FP32 emb32（別process 2本、4run） | 107.0, 110.3, 106.0, 105.4 | 106.5 | 0.174 | 15.5 / 92.6 | 0.0998 | 3/179/16 | 1.89 |
| BF16 emb8（2run） | 49.3, 56.5 | 52.9 | 0.087 | 18.4 / 33.7 | 0.0998 | 3/179/16 | 0.37 |

約2.01倍（50.3%短縮）、Torch peak allocated約80.4%削減。共有GPUメモリ全体・RAM使用量ではない。基準と候補の反復数/process条件は異なり、厳密なpaired benchmarkは追加する。セグメント処理割合は候補で約35%まで上昇。CPUのsegmentation単独が速い可能性は短尺測定由来で、転送・混在を含む有利性は未検証。ASRと話者分離は別ツールによる独立実測で、合算によるE2E、同時実行、1時間音声の性能を主張しない。

## オーナーレビュー・残件（研究P2、0.2.0非ブロッカー）

1. #119 の dtype測定：構成のfirst outputでのみsnapshot/resetし、その後の反復でautocast観測値が蓄積する。次構成への古い観測値の持ち越しが可能（[run_matrix](https://github.com/zawa356/Utteran/blob/9e44fcbd0ce5500bfa133235efcc140d97d5603b/tools/research/xpu_diarization_probe.py#L481-L519)、[dtype snapshot](https://github.com/zawa356/Utteran/blob/9e44fcbd0ce5500bfa133235efcc140d97d5603b/tools/research/xpu_diarization_probe.py#L589-L610)）。emb8 fp32にbf16観測の矛盾あり、原因確定は実機未確認。各runの初期化・各runの実効dtype、scope別記録、混在順序の回帰試験を追加し、FP32/BF16を独立processもしくは順序交差・同条件で再確認する。regular repeat一致だけでexclusive repeat一致を主張しない。
2. ASR FA優先候補：small/large-v3-turbo等、非機密で正解付きの実音声、話者境界・word数差・時刻差分布、製品Alignment/話者割当品質を追加比較。DTWをすべてのdevice/modelで一律無効化しない。
3. BF16優先候補：0.1.81以降の固定統合経路で、embedding限定のautocastとFP32への出力変換を維持し、正解DER/regular・exclusive turn、重複・多話者、反復、実効dtype・XPU device/メモリを検証。FP16は今回条件で不採用。BF16を他デバイスへ無条件適用しない。
4. 次回性能測定：同一条件の順序交差、10分/60分、製品E2E、GPU共有メモリ、CPU/XPU segmentation振り分け、ASRとの帯域競合。OpenVINO GenAI GPU/NPU再評価はNOT_RUN。v1.9.6採用は保留。D1-B/B3安全ゲート、製品採用・既定値変更は別承認。

暫定研究基準: 既定と比較した明確な速度改善、CER/DER悪化が1pp超や時刻破綻・話者数退行・fallbackがあれば採用保留。実機の今回のデータは限定条件の候補選定に利用する。製品の正式品質ゲートを変更しない。

## 公開範囲・記録

実機側のGitHub書き込みはゼロとの報告。匿名化済み報告書から公開可能な数値・固定ソース・レビュー所見のみを再構成。実機の生ログを取得・転載していない。添付報告書のパス・識別子・資格情報様パターンの再検査結果は検出なし（公開SHA類を除く）。本記録も情報を最小化し、実機環境の個別識別に不要な項目は省略。報告のみで、製品採用、PR merge/Ready、Issue close、native配布更新、追加CI起動を承認するものではない。
