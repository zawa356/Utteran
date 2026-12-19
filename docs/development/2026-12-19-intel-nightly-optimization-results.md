# D3-B2〜B5 Intel実機夜間性能研究 — レビュー済み成果 (2026-12-19)

## 判定・範囲

- 研究成果：**CONDITIONAL PASS（限定条件で受入可）**。約3.8〜3.9時間、上限8時間以内、94ケース（失敗・記録のみも含む）。製品E2E・実会話品質・公開承認は未成立。
- 最良構成は whisper.cpp v1.9.2 Vulkan / large-v3-turbo f16 / DTW off・FA on と、CPU segmentation＋OpenVINO GPU f16 embedding（ResNet34のみ）を別processで同時開始。611秒は222.581→105.834秒、3634.06秒は1195.146→576.250秒。約2.10倍/2.07倍は複数最適化を併用した2段wallの比であり、並列化単独の効果でも製品E2Eでもない。
- XPU embedding限定BF16＋batch 8は最優先の低リスク候補。次にD1-B/D2並列化、OpenVINO embeddingの局所置換。native v1.9.6更新とGenAIの製品採用は保留。0.2.0の公開条件に加えない。追試でFAの経路依存品質リスクを確認したため、A2の既定採用は保留（下記追跡調査）。
- 前回の記録：[D3-B/H7](2026-12-18-intel-local-performance-results.md)。今回の[検証指示書](2026-12-18-intel-nightly-optimization.md)。前回はASR ggml-base・話者分離0.1.75系、今回はturboと0.1.81製品経路を含む。異なるモデル・計測境界を直接比較しない。
- 実機担当の匿名化報告をChatGPT側でレビュー・再集計。実機再実行や生ログ取得はしていない。研究コードは実機専用cloneの未コミット変更であり、本記録には含めない。

## 固定条件・証拠

| 項目 | 固定条件 |
|---|---|
| baseline / #132 | 0.1.81, `9cfd27d6bb589dae779e1d82948b137a03c91e15` |
| 指示書 | `a10e254cb29d37c8992c7da319a03e44ee56fa9b` |
| #119 XPU probe / #123 ASR probe | `9e44fcbd0ce5500bfa133235efcc140d97d5603b` / `0b97a505a0b456608e329d5cef156bc35e57c346` |
| #116 fixture | `3de47f88ee4ce1e6bd3b5d46020aaf68b9cca59c` |
| ハードウェア | Windows x64、Intel Core Ultra 7 255H、Arc 140T、RAM 64 GiB級（GPU共有メモリ、固定VRAMではない）、Intel AI Boost |
| runtime | Python 3.12.13、Torch 2.11.0+xpu、pyannote.audio 4.0.7、OpenVINO 2026.2.1、GenAI 2026.2.1.0 / 2026.5.1.0（分離venv） |
| ASRモデル | ggml-large-v3-turbo f16 / q5_0、small、base、公開rev `5359861c739e955e79d9a303bcbc70fb988958b1`。v1.9.2公開固定資産・v1.9.6研究build（上流 `96ec4d9823e9d0211944172da35f9f29134af990` ＋既存4 patch、配布なし） |
| 話者分離 | community-1、公開rev `3533c8cf8e369892e6b79ff1bf80f7b0286a54ee`、検証済みlocal資産、offline。OpenVINO embeddingはメモリ内変換、非配布 |
| GenAI | OpenVINO/whisper-large-v3-turbo-fp16-ov、公開rev `0250c28d68c7c10d6b5cb39707e876c0c66ab6f8` |
| fixture | 日本語25.8秒、TTS 99.07秒（3話者）、610.95秒・3634.06秒（反復あり、正解turn 86 / 520）。実会話なし |

ASRは各run別process、load込み。話者分離B2/E4はロード後のwarm推論、B3はimport/load/cold推論込み。短尺原則n=3、中尺n=2〜3、長尺n=1〜2（参考）。同入力を共有する並列試験は前後の音源digest一致を確認。実行device証拠はVulkanログ、Torch parameter/device・allocation、OpenVINO EXECUTION_DEVICES。GenAIは要求deviceとprocess GPUカウンタのみで物理device同定はunknown。DERは collar 0、overlap込み、UEMは参照/仮説の和集合近似。比較は同一条件で行い、正解DERと基準との出力完全一致を区別。

## B2 ASR（v1.9.2 Vulkan、ja、threads 4）

A1=DTW on / FA off、A0=DTW off / FA off、A2=DTW off / FA on。秒、ロード込み。10min n=2の中央値はレビュー側で再計算。

| モデル / 入力 | 条件 | n | median [min–max] s | CER | word数 |
|---|---|---:|---|---:|---:|
| base 25.8s | A1 | 3 | 4.189 [4.098–6.185] | 0.0328 | 122 |
| base 25.8s | A2 | 3 | 2.779 [2.613–2.895] | 0.0328 | 122 |
| turbo f16 99.1s | A1 | 3 | 21.613 [20.055–23.287] | 0.0974 | 475 |
| turbo f16 99.1s | A0 | 3 | 18.945 [18.663–21.868] | 0.0974 | 475 |
| turbo f16 99.1s | A2 | 3 | 15.675 [15.417–16.768] | 0.1014 | 473 |
| turbo f16 611s | A1 | 2 | 108.294 [108.027–108.561] | 0.0614 | 2969 |
| turbo f16 611s | A0 | 2 | 108.135 [105.324–110.946] | 0.0614 | 2969 |
| turbo f16 611s | A2 | 2 | 82.425 [81.258–83.592] | 0.0585 | 2962 |
| turbo q5_0 99.1s | A1 | 4 | 異常終了4/4 | — | — |
| turbo q5_0 99.1s | A0 / A2 | 3 | 18.254 / 14.307 | 0.1392 / 0.1292 | 485 / 487 |
| small 99.1s | A1 / A0 / A2 | 3 | 22.636 / 22.224 / 11.925 | 0.1213 / 0.1213 / 0.1113 | 472 / 472 / 474 |

- turbo A2は短尺1.38倍、10min 1.31倍。A0はA1と本文・全word時刻が同一（製品word変換のtoken offsets優先）、10minでは速度差なし。A2の10min word時刻差p95 0.54秒、最大1.62秒、正解発話開始誤差中央値0.033→0.032秒、境界跨ぎ0.0121→0.0091。alignment後の語単位話者割当は未検証。
- q5_0はf16同モード比CER悪化（A0 +4.18pp / A2 +2.78pp）、A2最大word長20.6秒。q8_0 NOT_RUN。threads 2/4/8の差はばらつき内。
- v1.9.2 DTWはturbo q5_0＋99.1秒TTSでassert異常終了4/4＋最小再現1/1。25.8秒やturbo f16短尺/中尺/長尺では発生せず、その条件依存の不具合候補。固定0.1.81の製品コードにword timestamp指定からDTWを有効にする経路あり。ただし製品ジョブ経路での再現はNOT_RUN。P2候補、通常サポート設定で再現する場合はP1再判定。生例外ログは転載しない。
- 研究v1.9.6は当該DTW異常が解消する一方、turbo A2 CER短尺0.1014→0.1392（+3.78pp）、10min 0.0585→0.0815（+2.30pp）、速度4〜15%低下との報告。追試でv1.9.2の別FA経路でも同様の失敗を確認。版固有の体系的劣化とは判断しない（下記追跡調査）。上流変更の特定・FA有効時の直接の数値差機構は未確定。#138の限定研究PASSは採用PASSではない。native pinは維持し、v1.9.2への最小修正も候補。

### 2026-12-19 追跡調査：FA実行経路とCER（実機報告の追加レビュー）

同じlarge-v3-turbo f16・日本語・threads 4で比較。GPUはArc 140T、既定ではKHR cooperative matrix経路と報告。これは初回94ケース後の追試であり、追加全ケース数・各条件の反復数は報告書に明記されていない。性能値は前回の測定を維持。

| 条件 | 99.1s v1.9.2 | 99.1s v1.9.6 | 611s v1.9.2 | 611s v1.9.6 |
|---|---:|---:|---:|---:|
| Vulkan FA on 既定 | 0.1014 | 0.1392 | 0.0585 | 0.0815 |
| Vulkan FA on / `GGML_VK_DISABLE_COOPMAT=1` | 0.1392 | 0.1074 | 0.0775 | 0.0759 |
| Vulkan FA off | 0.0974 | 0.0974 | 0.0614（前回A0） | 0.0614 |
| CPU FA on | 0.1014 | 0.1093 | NOT_RUN | NOT_RUN |

- 短尺のGPU FA offは両版の全文一致を確認したとの報告。611sは同じCER（置換111/挿入21/削除55）と該当区間正常の報告であり、この表だけでは全文・全token/word時刻一致までは証明できない。短尺CPU v1.9.2 FA onはGPU既定と本文一致との報告。
- 短尺GPU FA既定の置換/挿入/削除は27/1/23→30/15/25。末尾98.0〜98.1秒の14文字の余分なsegmentが挿入差の大半を占める。v1.9.2でもcoopmat無効で同じCER/失敗が出現。
- 611s GPU FA既定は105/20/53→116/30/102。116.2〜133.5秒でtimestampが飛び正解2発話（約8秒、41文字）が脱落。v1.9.2 coopmat無効も114/20/102で同区間に再現、v1.9.6 coopmat無効も112/20/99で同じskip。v1.9.6だけの体系的品質退行ではない。
- **強く支持される説明はFAに関連する数値経路差に対する復号の感度**。coopmatの切替のみで現象が反転し、FA offで差が消えるため、単純なモデル差・常時のデコード/設定/patch起因説は弱い。4 patchは診断出力・引数伝搬・scheduler reset位置の変更との実機担当確認。ただしFA有効時のpatch無寄与や「僅差のtimestamp token順位が反転した」という直接の機構までは、unpatched対照build・logit/token確率・上流差分の証拠がなく未確定。CPU短尺にも版差があり、Vulkan coopmatだけに限定した原因と断定しない。
- GPU別のCER 0.0585〜0.0815は**この611s合成fixtureの4つのFA条件での観測範囲**であり、全GPU/実音声での上限・発生確率ではない。非coopmat GPUでの同症状は可能性であって当該別GPUの実機再現ではない。FA offの安定性も今回の比較対象に限定。
- v1.9.6のpin更新保留は維持するが、理由を「v1.9.6固有CER退行」から「既測定速度4〜15%低下、経路別の欠落・幻聴発生頻度未評価」に変更。DTW assert修正は別の利点。FA有効化の既定変更は保留する。ASR＋話者分離2段wallの速度成果は不変だが、採用品質の一般性は主張しない。
- 次の品質比較は少数の非反復・正解付きfixtureを追加し、同モデル・設定でFA off/on、coopmat on/off、両版（CPU対照を含む）を比較。CERだけでなく発話丸ごとの欠落率、末尾余分segment、timestamp jump、alignment後の話者割当を記録。上流変更の特定、必要ならtoken/logit差の最小再現、VAD分割・再試行閾値・beam設定は次期研究候補。GPU経路別の無条件fallbackや既定値変更は行わない。

## B2 話者分離（0.1.81 offline製品adapter）

segmentation batch 32、embedding限定精度変更、FP32出力変換、load後warm。正解DERとregular/exclusive基準完全一致を確認した範囲。

| 入力 | 構成 | n | median [min–max] s | FP32比 | Torch peak allocated GiB | 正解DER regular/exclusive |
|---|---|---:|---|---:|---:|---|
| 99.1s | XPU FP32 emb32 | 3 | 16.564 [16.519–16.611] | 1.00 | 1.888 | 0.0960 / 0.0905 |
| 99.1s | XPU BF16 emb8 | 3 | 6.674 [6.590–6.683] | 2.48 | 0.374 | 同一 |
| 99.1s | XPU BF16 emb32 | 3 | 7.467 [7.317–7.729] | 2.22 | 0.973 | 同一 |
| 99.1s | XPU FP16 emb8 | 3 | 6.501 | — | 0.374 | 0.6234 / 0.6219 |
| 611s | XPU FP32 emb32 | 2 | 100.214 [98.798–101.630] | 1.00 | 1.888 | 0.0998 / 0.0987 |
| 611s | XPU BF16 emb8 | 2 | 43.327 [40.672–45.982] | 2.31 | 0.374 | 同一 |

10min基準/候補の3話者・179 regular/exclusive turnも同一。FP16は話者数2（exclusive 1）の退行で不採用。FP32/BF16の順序交差で再現。seg batch 64は約5%改善とpeak増で見送り。peak allocated約80%減はTorch指標でありGPU共有全体とは異なる。

#119のdtype観測持ち越し（前回研究P2）はローカルcloneでrun毎reset/snapshot・scope/解除確認・独立dtype記録に修正したとの報告。既存12＋新規7=19件PASS、順序交差・exclusive反復一致も確認。GitHubの#119自体は未修正、採用前に最小差分を別途再実装/レビュー。

## B3: 2段wall、逐次・並列、同一音源

起動・load・cold推論込み。短尺逐次45.271秒→同構成並列31.945秒（1.42倍）。staggerは優位なし。

| 611s | n | wall s (各run) | median s | 現行相当比 | 備考 |
|---|---:|---|---:|---:|---|
| A1＋XPU FP32 emb32 逐次 | 1 | 222.581 | 222.581 | 1.00 | 現行相当、製品E2Eではない |
| A2単独 | 3 | 87.636, 92.317, 89.460 | 89.460 | — | 参考 |
| XPU BF16単独 | 2 | 62.175, 63.357 | 62.766 | — | 参考 |
| A2＋XPU BF16 逐次 (P2) | 2 | 152.650, 160.443 | 156.547 | 1.42 | |
| A2＋XPU BF16 並列 (P3) | 3 | 126.510, 129.505, 124.420 | 126.510 | 1.76 | **同構成P2比1.24** |
| A2＋CPU seg / XPU BF16 emb 並列 | 2 | 118.047, 119.791 | 118.919 | 1.87 | |
| A2＋CPU seg / OV GPU f16 emb 並列 | 2 | 105.614, 106.053 | 105.834 | **2.10** | P2比1.48は構成変更も含む |

10min 最良構成のCER 0.0614→0.0585、DER 0.0998同一、単独/並列の同モード出力一致。最良並列でASR区間105.6/106.0秒、話者分離65.8/67.1秒、実重複65.8/67.1秒。ASR単独89.46秒からGPU競合で約18%増。P3 XPUでは約39〜45%増。

| 3634.06s | n | wall s | median RTF | CER | DER regular/exclusive |
|---|---:|---|---:|---:|---:|
| A1＋XPU FP32 逐次 | 1 | 1195.146 | 0.329 | 0.0655 | 0.1021 / 0.1003 |
| A2＋CPU seg / OV GPU f16 emb 同時 | 2 | 567.447, 585.053 | **0.159** | 0.0672 | 0.1021 / 0.1003 |
| A2単独 | 1 | 492.796 | 0.136 | 0.0672 | — |
| CPU seg / OV GPU f16 emb 単独 | 1 | 178.732 | 0.049 | — | 0.1021 / 0.1003 |

60min中央値576.250秒、2.074倍、51.8%短縮、実時間比6.31倍。正解DER・regular/exclusive出力・turn数1112は基準と一致し、CER差+0.17pp。A2のword最大長1.75→2.12秒、境界跨ぎ0.0106→0.0109、発話開始誤差0.031→0.032秒。ASRが並列時の律速、単独から+15〜19%。理論下限492.796秒は参考。変更後の同構成逐次60minは未実測であるため、2.07倍を純並列倍率としない。長尺baseline n=1、候補n=2、反復TTSの限定評価。

60min最良構成で最小空きRAM26.9 GiB、最小commit余裕21.6 GiB、process private ASR3.0/話者分離5.9 GiB。10min計測の最小空き25.2 GiB以上。容量の異なる機器には別admission budgetが必要。

## B4/B5 異種device・OpenVINO

| 構成 | 観測結果 | 判定 |
|---|---|---|
| CPU segmentation＋XPU BF16 emb | 99.1s warm 5.71〜5.83秒 vs XPU全体6.67秒。10min単発job 59.6〜61.1秒 vs 62〜65秒、並列約6%改善 | 補助候補 |
| OV CPU f32 embedding | 99.1s warm 23.742秒（torch CPU35.105秒） | 候補 |
| OV GPU f32 embedding | 99.1s warm 9.696秒 | 候補 |
| OV GPU f16 embedding | 99.1s warm 3.634 [3.62–3.68]秒、611s 25.967 [25.37–26.56]秒（n=3/2） | 有力 |
| whisper.cpp openvino_vulkan | 短尺37.542秒 vs Vulkan14.2〜14.8秒、encode 23365 vs 4896ms | 本条件で不採用 |
| GenAI 2026.2.1 | 日本語word 6語に融合、最大29.44秒 | 不採用 |
| GenAI 2026.5.1 GPU | 611s warm 39.39秒、cache load2.5秒、CER0.0624、2302語、発話開始誤差0.154秒 | 条件付き |
| NPU GenAI 2026.5.1 | 単独611s warm109.2秒、compile cache load3.5秒。同時133.2秒の成功1回とDEVICE_LOST1回 | 負荷試験停止 |

E4はcommunity-1のResNet34 embeddingのみGPU f16、fbank/segmentation/clusteringはCPU。Torch FP32との同入力cos最小0.999998（短尺48ベクトル）/0.999987（611s 320ベクトル）、最大誤差0.0017/0.0078。regular/exclusive出力完全一致・DER0.0960/0.0998（正解値、ゼロではない）。EXECUTION_DEVICES GPU.0で確認。10min warmはTorch XPU BF16 43.327秒比1.67倍、FP32 100.214秒比3.86倍だが、単発job（変換/compile込み）54.9〜56.5秒、XPU BF16単発62〜65秒との差は小さい。IR保存・compiled cacheは未実装、gated変換モデルの配布不可。Torch FP16 autocastの退行とOV f16の成功を別扱い。

GenAI新旧は同じIRで本文同等。ただし新版GPUでもwhisper.cpp比word開始中央値+0.48秒、正解発話開始誤差0.154秒 vs 0.033秒。whisper.cpp A2（load込み82.425秒）とGenAI warm 39.39秒は計測境界・エンジン・モデル形式が異なるため、2.1倍は参考比のみ。正式比較は同一cold/warm/キャッシュ条件で再測定。非スペース言語gateは解除しない。

NPUは負荷同時実行2回中1回でDEVICE_LOST、両stage停止・Job Object ActiveProcesses=0、試験中止後のdevice状態正常との報告。因果関係・再現性は未確定、無人再試行しない。E5 GPUフラグ探索、q8_0、実会話、実製品E2E、常駐化の効果はNOT_RUN。

## レビュー補正・採用順序

1. 10min A1/A0/A2のn=2中央値を108.294/108.135/82.425秒に補正（原報告は上側の計測値を中央値としていた）。60min中央値RTFを0.159に補正（原報告の0.156は速い単回相当）。結論は不変。
2. 2.07倍/2.10倍は複合最適化の比較。純並列化は短尺1.42倍、10min同構成1.24倍。GenAIはロード境界の違いを明記。
3. 第一候補：XPU BF16 emb8・#119計測器修正。同一正解付き自然音声/重複/多話者でDER悪化1pp以内、話者数退行なし、FP32出力変換・scope・実効dtype、明示device、XPU限定設定を維持。
4. DTW異常の製品再現を確認し、必要ならP1再判定。FA有効時の失敗頻度と性能を版/経路/fixture別に比較し、必要なら上流変更を特定し、v1.9.2への縮退ガード限定修正も検討。native公開承認は別工程。
5. D1-B/D2統合（#99/#112/#98）：現行single heavy slot/B3 gateとの整合、停止証明、失敗・取消片側/両側、memory admission、同一結果・alignment・export込み製品E2E。#142合成PoCとは別の実測であり、#135のLinux containment制約も解消してから製品gateを判断。
6. OV embedding adapter（#63/#139）：ローカル変換・非配布、権利条件確認、dynamic shape/weights・数値一致、変換/compileキャッシュ、明示実行device、fallback拒否。他のdriver/実モデル/実音声/長尺で回帰。ONNX #139合成PoCを今回実モデルで使用したわけではない。
7. ASR A2：FA on/off・coopmat on/offの複数経路と複数非反復fixtureで欠落・幻聴の発生頻度を比較し、単語時刻差p95約0.5秒の扱いとalignment後の語単位話者割当を評価。採用まで既定FA設定を変更しない。GenAIは語時刻偏り解消が採用前提。常駐化はimport約2.6秒＋通常load8〜9秒＋cold差の削減が期待されるが未実装・未測定。

## 安全・公開範囲

実機側はGitHub書き込み/commitゼロ、専用root内のみの変更、既存環境やsystem設定未変更、公開資産取得のみ、既存検証済みgated資産をoffline再利用、追加token使用なし、自身が起動したprocessはすべて終了（担当者報告）。温度unknownは安全の証拠としない。台帳、生ログ、入力音声、識別子、個別環境パス、ローカル差分、モデルファイルは公開しない。ChatGPT側で提出報告のパターン検査・目視と数値レビューを実施、明確な情報漏洩兆候なし。ゼロ検出は絶対安全の保証ではない。

この文書は研究記録のみ。製品コード、版、lock、native catalog/pin、既定設定、B3 gate、既存公開資産を変更せず、0.2.0 releaseやmerge/Ready化を承認しない。
