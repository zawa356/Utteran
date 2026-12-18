# Intel夜間自律性能研究スプリント D3-B2〜B5（2026-12-18）

## 0. ミッション

Windows Intel実機を使い、前回D3-Bの約1.8倍ASR/約2倍話者分離の候補を再現・拡張し、**実用モデルでの最適な単独/並列/異種デバイス構成・GPUの律速**を明らかにする。夜間の無人実行を想定し、単一のClaude Codeタスクが調査・ローカルPoC修正・測定・次の試験選定・報告まで自律的に進める。各工程を盲目的に全消化しない。短い成立試験→計測→結果による絞込み→長尺実証を繰り返す。推論の性能試験は原則1ケースずつ、意図的な同時推論試験だけを例外とする。

製品への採用・統合・公開は別工程。0.2.0の必須条件にしない。H7 GUI固有受入は前回NOT_RUNのまま、今回対象外。今回も原則CLI/Python/PowerShellのみ。Computer Use/Playwright不要。

## 1. 最優先：時間・機材・情報の安全

- 全体の実時間上限は起動から8時間（ユーザーが明示的に指定した場合はその上限を優先）。単調時計と締切を記録し、7時間30分に新規長時間ケースを停止、残りを終了・集計・匿名化に使用。見込みが残り時間を超えるケースは開始しない。手元の使用枠で終了した場合も完了済み結果から再開できるよう、ケースごとに即時ローカルcheckpointを保存。停止指示を最優先。使用枠の自動迂回・複数アカウントの切替・操作の反復による無限再試行は行わない。
- 前回の専用検証root内の検証済みモデル・fixture・結果を必要な範囲で読み取り専用再利用してよいが、新しいnightly用subrootにcheckout、venv、cache、変換モデル、出力、log、tempを隔離。前回の原本や普段使いのUtteran、DB、cache、モデル、checkout、認証情報は変更しない。普段使いの機械を夜間無人で運用するため、システム設定・ドライバー・電源・ページファイル・システムPATH・保護機能・スケジュール・sleep設定・BIOSは変更しない。機器を強制的に起こす操作、再起動、管理者権限の要求はしない。
- 専用cloneの中では研究のために製品コード、probe、Python環境、実験用ランナーやテストを自由にローカル改変してよい。固定baselineのcheckoutと改変用checkoutを分け、変更前後を明確化。venvごとに依存・版を固定し、研究用依存の変更は専用venvだけ。実験のための小規模パッチ、テスト、実行時の調整、コピーは可。安全ゲート・認証・GPU照合・資産検証の無効化、無断CPU fallback、既存成果の上書き、製品の既定設定変更を正常な解決策にしない。
- **GitHub書き込み全面禁止**。commit、push、tag、PR、Issue、comment、review、Release、Actions dispatch、artifact upload、gist、リモートブランチ操作は禁止。GitHub CLI/API/MCP/ブラウザ等を問わない。Gitは読み取り（clone/fetch/固定SHAのdetached checkout/diff）だけ。ローカル変更は未コミットで保持し、専用root内に実験パッチを保存することは可。AGENTS.md等のcommit必須ルールと競合する場合は当タスクの禁止を優先。サブエージェントにも同じ制約を徹底し、GPU操作・測定の同時割当は禁止。
- ネットワークは公式のコード・依存・公開モデル取得など必要な読み取りのみ。既存の検証済みlocalモデルを優先。新規のgated同意・資格情報入力・システムツール導入を必要とするケースは夜間に処理せずBLOCKEDとして次へ。tokenを探索しない。推論はローカル、offlineを原則。明示的に許可されていない外部推論API、telemetry、私的データ送信は禁止。モデル変換は利用条件が確認できるローカル資産のみ（不明なら行わない）。gated資産の転送・配布・公開は不可。
- 実音声は明示提供された非機密fixtureしか使用しない。前回の公開fixture/Windows TTSを優先。普段使いのファイル、音声、会議記録を探索しない。スキャンで機密情報・識別子・原文を見つけても値をチャットへ出さない。実験ログは専用rootのローカルファイルに留め、必要な数値だけ抽出する。自律作業中にClaudeのツール出力へ生ログ・実パス・環境変数の値を貼らない。
- 単一ケースに明示timeout（短尺原則5分、10分音声原則15分、60分音声は予測に基づき最大45分、初回build/downloadは別で上限30分を目安。時間の残りに応じ短縮）。timeout/cancel時は自分が生成したprocess treeのみを安全に終了し、生存確認。正常な既存プロセスをkillしない。Windows Job Object等の監督は実装可能な範囲で利用し、kill成功や終了証明が不明なら次のGPU負荷ケースを開始しない。孤立したprocessを放置しない。システム異常、GPU driver reset、ハング、温度上昇に伴う明確なスロットリング・資源枯渇が見られた場合は負荷を止める。温度が読めなければunknownであり安全の証拠としない。
- RAM空き容量/commit余裕・GPU使用量・ディスク余裕を取得可能な範囲で継続監視。開始前に空きRAMが8GiB未満又は物理RAMの15%未満（厳しい方）なら重い実験を開始しない。実行中に下回った状態が継続、またはページング/異常レスポンス/ドライバー異常が起きたら負荷停止。ディスクは検証資産の見積＋10GiBの余裕を確保。OOMは同一構成を無限再試行せず、終了・メモリ回復後に一段軽い設定を1回だけ試す。未知の資源予算でfull model並列に突入しない。安全上の判断が必要な場合は保留し、別の安全な研究を行う。停止できない状態に至ったら終了確認の報告を優先して作業停止。

## 2. 正本・既存成果

- 前回指示: https://github.com/zawa356/Utteran/blob/c23a8f747c939dcf62cf1da27ae61870d9f90d90/docs/development/2026-12-18-intel-local-performance.md
- 前回レビュー済み公開記録: https://github.com/zawa356/Utteran/blob/00433921ed0760f24fb5545ac2e68758d66bc8a8/docs/development/2026-12-18-intel-local-performance-results.md
- 0.1.81固定基点 #132 `9cfd27d6bb589dae779e1d82948b137a03c91e15`
- XPU probe #119 `9e44fcbd0ce5500bfa133235efcc140d97d5603b`（0.1.75系）、ASR probe #123 `0b97a505a0b456608e329d5cef156bc35e57c346`
- fixture #116 `3de47f88ee4ce1e6bd3b5d46020aaf68b9cca59c`
- ONNX/EP研究 #139 `309bb60e8df5d25fe96655e5db75e30c7612baf3`（未採用、合成graph中心、実モデルは未実施）、D2合成stage比較 #142 `a49b791ce92d179b9d53983d0fac595a5fa58613`（未採用、実GPU証拠なし）。
- #138のv1.9.6研究は専用CIキャンセル、今回も前回のローカル検証済みビルドを参照可能、変更を新規配布しない。H7のpinを変更しない。

別系列のPRは盲目的にmergeしない。必要な研究ファイルを固定SHAから取り出し、各原典・テスト・互換性を読んでから使用、未レビューのコードは研究専用とする。製品安全契約やB3 gateの抜道は作らない。製品v1のE2EがCLIから直接行えない場合、legacy経路と研究ハーネスを区別して測る。GUI操作で回避しない。

前回の観測：611s ASR v1.9.2 Vulkan/ggml-base A1 DTW on/FA off 95.3s→A2 FA on/DTW off 53.0s；pyannote XPU FP32 emb32 106.5s→BF16 emb8 52.9s、peak allocated 1.89→0.37GiB。ASR word差+17、短尺時刻差最大0.16s、FP16は短尺DER大幅悪化。実E2E・60分・実会話、共有GPUメモリ、同時推論は未測。これらを今回の実測と混同しない。

## 3. 検証基盤と共通測定条件（最初に整備）

1. 前回のローカル資産が保全されているかを専用root内だけ確認し、固定SHA・hash・runtime版・deviceを確認。研究用変更とbaselineをそれぞれ独立に実行。公開報告には環境の必要な型番・runtime版・公開ソースSHAだけを出す。
2. CLI計測runner（必要なら新規Python/PowerShell）を作成。各ケースID、親ケース、変更因子、モデル識別子、fixture種別/尺、requested/effective device/precision/FA/DTW/batch、cold/load/warmup/timed、ステージ個別時間、wall/RTF、比較対象、温度/他アプリ負荷の影響、memory、quality、終了状態を記録。キャッシュ条件・乱数seed・threads・beam・VAD・言語・音源・正解を揃える。warmup1＋timed原則3回、長尺は最低1回で参考扱い。可能ならA/B/B/Aや交互実行、同等のprocess条件・ウォーム状態。比較に使える反復数、median/range、外れ値を消さず記録。load込み/除外の比較を混ぜない。時間の余裕がなければ反復数を減らしCONDITIONAL。段別推論時間と全体wallを区別し、RTF=wall/audio seconds。
3. Windows標準のプロセスRAM/commit/available RAM、GPU Engine/Process Memory（取得可能ならPIDの集約）、Torch allocated/reserved/peak、温度・消費電力（既存安全なAPIのみ）等を測る。GPU共有メモリ表示上限を利用可能VRAMやtorch peakと混同しない。カウンタからPID・固有識別子の生値を外部に出さない。測定負荷の影響を比較するため必要に応じ詳細profiling用runと通常timed runを分ける。不取得はunknown。GPU利用率だけでは実行deviceを証明しない。Vulkanログ、Torch parameter device/allocator、EP placement/profiling等の証拠を用い、unknownはunknown。
4. **#119のP2修正を研究cloneで先行**：run_matrix/_dtype_probeで前構成の観測値が残る可能性を修正し、run前の観測reset、各runのsegmentation/embedding実効dtype記録、autocast適用範囲・解除確認、異なるprecisionを順番に変える回帰テストを追加。FP32/BF16を別process又は順序交差でも再確認。regular/exclusive turnの両方で反復一致を検査。DERは同じ正解・UEM/collar/overlap条件。DER=0の差と完全一致を区別。変更前後の計測器の影響を確認。timeoutや試験失敗を成功扱いしない。
5. 非機密fixture: 前回短尺・10min TTS（反復あり）に加え、同一の正解付き公開fixtureが準備できる場合だけ自然音声・重複/多話者を試す。60min TTSは優先候補選定後のみ。公開配布元・ライセンス・正解が不明な実会議音声は使わない。音声と正解文/turnの一致を検証し、別fixtureの正解と比較禁止。無音・調和音合成graphの測定は機能試験のみで音声品質証拠にしない。
6. 品質ゲート（研究暫定）: 同条件のbaselineに対しCER/DERの悪化1 percentage point超、話者数退行、明確な短発話欠落/時刻破綻/NaN/OOM/無断fallbackは不採用。境界crossing・word count/時刻差分布・短発話・overlap・regular/exclusive、alignment後の話者割当を可能な範囲で比較。実音声正解がなければ品質を条件付きとする。10%以上の再現性ある中央値改善を優先するが、差がばらつきの範囲なら同等/未確定。品質同等の小幅差はmemory headroom等も参考。製品の正式ゲートを緩和しない。

## 4. D3-B2：現行推論の最適化（最優先 / 目安～2時間）

### ASR
- 前回baseでのA1/A2を短尺1回＋必要な反復で再確認し、同じ固定native v1.9.2 Vulkanで **large-v3-turboを最優先**、余力でsmallを試す。既存の検証済みモデル優先、公開元・revision/digest・利用条件が確認できるモデルだけ別rootへ取得。ダウンロード不能なら利用可能モデルで次に進む。
- 各モデル・量子化につき A1=DTW on/FA off、A2=DTW off/FA on、必要な場合A0=DTW off/FA off。DTW presetはモデル対応を実装/help確認、無理にbase presetを流用しない。実効FA/DTWとbackendを確認。word offsets/DTW/zero-length/overlap/最大word長、word数、時刻差の分布（中央値・p95・最大）を計測。正解speaker timelineを使用し、1.5秒等の仮想境界は別指標。#123のprobeが生JSONに本文を出すことを忘れず、ローカル外には数値集計だけ。
- 最良条件でCPU threads（例4/8/既定、実機に合わせる）、decode/VADの変更は別グループに分ける。quant差は異なるモデル表としてq5系/q8系/非量子化等から既存互換資産を最大2候補選ぶ。複数要因を一度に変更しない。速度のためにbeam/VAD/word品質を黙って落とさない。研究v1.9.6ビルドが既にあればlarge/turboでA2のみ再比較、ビルドに時間がかかる場合は保留。
- 上位1〜2条件を10minで再確認（ASR単独）。現行機でGPUが速くない場合はCPU/Intel Vulkan/OpenVINO encoderの明確な比を取る。製品版の既定値は変えない。

### XPU話者分離
- #119の修正済みprobeを0.1.81の専用profile環境に適応し、既存資産検証、offline、明示XPU/CPUを維持。差分・互換性をテスト。FP32 emb32 vs embedding BF16 emb8/32 を再確認。追加emb4/16/64は短尺で余裕のある場合のみ。FP16は品質NGだったため基本は不採用、確認目的で短尺1ケースまで。
- Embeddingにのみautocast、出力をFP32に変換、segmentation・clusteringの精度は維持する。segmentation batch 1/4/8/16/32のうち時間支配・memory改善の見込みがある2〜3条件を測り、最良組合せを再試験。ロード時間・peak/allocatedと実共有メモリを区別。model reuseが可能なら初回/2回目/複数音声の効果を短尺で確認し低速化・残留資源をチェック。
- 上位の構成を10minで再確認。品質・証拠が成立しなければbaselineへ戻す。前回の0.1.75値を0.1.81 E2Eと比較しない。

## 5. D3-B3：実推論の逐次 vs 並列（最優先 / 目安～2時間）

D1-Bの製品統合を待たず、専用rootの研究ハーネスでASR/Vulkanとpyannote/XPUを独立processとして起動し、同じ正規化済みWAVを読み取り専用で共有する。#142は合成stage監督の参考であり、製品の既定接続やB3 gateを解除しない。実engineとsynthetic runは分ける。親が各stageのversion/model/settings/audio identityを固定し、入力の一致をローカルで照合。出力・tmp・cacheの書込先は別々にする。共有readonly資産の安全確認後のみ共有。取消/片側失敗時は両方終了・停止証明、部分出力を成功として扱わない。先にsleep等の合成短尺でtimeout/child cleanupを確認してから実GPUを走らせる。

**比較行（同一条件の単独測定を同じ実験セッションで取り直す）**
- P0: ASR単独（A2最適候補）
- P1: 話者分離単独（BF16最適候補）
- P2: 逐次 ASR→diarization
- P3: 並列 同時開始（短尺、資源余裕を確認後10min）
- P4: stagger（ASRロード後に話者分離開始、または逆順。効果がありそうなら2条件まで）
- P5: 同時に異種デバイス（例ASR Vulkan＋CPU話者分離、または後段のsplit）必要な場合のみ。

記録：開始・終了相対時間、実際に重なった区間、各stage実行時間の増加率、2段終了wall（mergeがあれば別計測）、load/初期化/転送、重複時memory/commit/負荷、片側失敗、regular/exclusive turn・ASR word/text差の数値、単独出力との一致。speedup=同じセッションでの逐次wall/並列wall、理論下限=max(同条件単独時間、ただし起動/後処理の差は別)は参考。直列合計や推論だけの値を製品E2Eと言わない。帯域競合で個々の処理が遅くなっても全体が短くなる可能性を区別。5%以上程度の改善しかなくメモリ余裕を損なう場合は逐次推奨を候補にする。資源が未知、停止未確認、GPU proof不成立なら並列は保留。夜間の他通常processに強制干渉しない。

## 6. D3-B4：異種デバイス実行と局所最適化（目安～1.5時間）

前回短尺でsegmentation CPU 1.89s / XPU 2.80s、BF16最適化後にsegmentationの比率増大が観測された。ここからCPU segmentation + XPU embedding をローカルPoCで検証。Pyannote pipeline全体のdevice管理を理解し、モデル・入力/出力tensor・正規化・batch・dtype・clusteringの配置を明示する。単にモデル.to(CPU)を呼んで成功とみなさず、各stageの実デバイスとcopy方向・実装契約を検証。CPUscopeとXPU autocast scopeを限定、結果を既存stage契約に変換、GPU/CPU転送と初期化の壁時間・品質の変動を測る。

- H1 CPU全体 / H2 XPU全体最適 / H3 CPU segmentation + XPU BF16 embedding（同一モデルとdecode/cluster/正解）を比較し、余力があれば反対配置は対照のみ。
- H3が成立しない場合は例外分類・契約上の不足（model/device転送、hook等）を記録し、1回の最小PoC修正。30分を超える大規模改修は保留。無断fallbackやmodelの一部移動不整合を許さない。研究用のadapter/fixture・テストはローカル専用で追加可。
- 成立後、短尺→10minで同品質と転送込みwallを比較し、D3-B3の並列試験で最も有望なASR＋split caseを1つ測る。segmentation単体高速化が全体性能/並列競合改善につながるか確認。クラスタリング最適化はCPU側時間が明確に支配的な場合のみ。短時間でモデルロード/転送が大きいなら再利用の有効性を研究。

## 7. D3-B5：OpenVINO系と追加runtime（残り時間で探索）

既存の研究ツール・公式ドキュメント・検証済みmodelを優先。既定runtimeを無断変更しない。探索順は結果に依存し、各新規方式の成立試験は最大20〜30分で打ち切り、次候補へ。

- E1: whisper.cpp native openvino_vulkan / Vulkanを比較（同一ggmlモデルと対応encoder IR、同じword/decode条件、runtime版は固定pin準拠）。encoder/decoder別deviceと実測の証拠。native pinを改ざんしない。既存固定配布を専用rootへ導入して検証可。変換時間と推論時間を分ける。
- E2: OpenVINO GenAI 2026.2.1.0 vs 2026.5.1.0 を別venvで、同一IR・CPU/GPU明示指定、ja word timestamp粒度/融合/単調性/CER/境界を比較。old/newのruntime実効版、GPU execution evidence（指定文字列や利用可能deviceだけでは証明なし）。#123のprobeをローカル改変して取得可能な証拠を増やしてよい。適切なモデルがなければBLOCKED。GenAIの非スペース言語制限は解除しない。異なるモデル/量子化では参考比較と明記。
- E3: Intel NPUが利用可能な場合だけ明示デバイスでOpenVINOの成立試験。初回compile、cold/warm、compiled cache、device証拠、対応制約と品質を確認。GPUと独立に動くと仮定しない。長時間コンパイル・driver要件・管理者権限があるなら保留。成立した場合のみNPU ASR＋XPU diarizationの同時試験。NPU向けモデルや精度に差があれば別グループ。
- E4: PyannoteのEmbeddingのみOpenVINO/ONNX実行候補。#139のEP検証、公式モデル契約、入力shape/前処理/output normalization/matchingを参考。対象モデルの利用条件とlocal変換可否が明確な場合のみ変換。実データは非機密。オリジナルと同入力embeddingの数値比較（cosine/誤差等）、DER/turn、転送・変換込みwall、要求EP/実配置証拠。CPU fallbackを性能成功にしない。ONNX実モデル未成立の場合は合成graph proofのみと明記し、速度・品質を主張しない。gated変換物の無断取得・配布禁止。
- E5: 余力があればIntel向け既存runtimeの範囲でthreads、非公開環境変数ではなく仕様が確認できたGPU最適化フラグ、モデル常駐/読み込みのコストを探索。新規SYCL/oneAPI SDK、ドライバー、未マージ上流パッチ、独自kernel等の大規模実装は保留し次期案に記録。

## 8. 自律的な時間配分・分岐

経過時間目安：準備/計測器修正 0:00〜0:45、B2 ～2:30、B3 ～4:30、B4 ～6:00、B5 ～7:00、最終候補長尺＆集計 ～7:30、サニタイズ/終了 ～8:00。固定の時間割ではなく自動調整する。B2のlarge-v3-turboとB3単独/逐次/並列の証拠を最優先。B3が安全に成立しなければB4/B5の安全ケースへ。各工程が早ければ次工程に進む。残り時間が多ければ、有望な候補について10minを再計測、60minをbaselineと最良候補で試す（長尺の所要見積が合計時間内に収まる場合のみ）。未確認の手段を寝る前に全部始めない。既に効果が明確な短尺の総当たりより品質・実用モデル・長尺再現性を優先。試行失敗時は最小再現、原因分類、必要な変更１点の試験。無限リトライしない。

途中checkpointには実際の時刻と相対経過、case ledger/状態、最後の安全な終了状態、使用したbaselineと変更の一覧、次のケースID、残時間、未実施理由を保存。再開時は異常終了process・私的データの混入・重いケースの残存がないことを確認し、既存結果を上書きせず続行。ここで言う自律は検証の実行と順序判断だけで、GitHubへの書き込みやシステム変更権限を意味しない。

## 9. 成果物

報告ファイル名: `Intel_Nightly_Optimization_Report_20261219.md`（UTF-8、専用rootのGit管理外に保存。日付は夜間終了予定に合わせたラベル）。主提出は1つの匿名化MD。実験コード・差分・生ログ・生JSON・音声・生profiling・checkpointはローカルのみ。変更を他担当へ渡すため、ローカルpatchとテストを保持してもよいが、チャット添付・GitHub投稿は別承認。コード変更は報告書内に公開repo相対ファイル名と変更目的・再現手順・テスト数・採用時の差分境界として要約し、差分を丸ごと貼らない。前回の研究結果も区別して引用可。

必須項目:
1. 要約（速度/品質/資源/採用推奨、時間制約）。何を最適化したか、どの組合せが勝ったか、何が不採用か。
2. 固定ソース、model/fixture IDと尺、ソフトウェア版、デバイス型番、変更有無・研究patchの目的、baseline差分。
3. ケース台帳（試行済み/未試行/条件付き/失敗・中断）、成功ケースのmedian/range/n、RTF、速度比、memory、device証拠と品質。比較できない組合せを混ぜない。
4. B2 ASR/diarization、B3単独/逐次/並列、B4異種デバイス、B5 runtime/デバイス比較の表。実際に重なった区間、逐次/並列wall、各stageの競合時の遅延、最速構成の長尺実測（なければ未実施）。外挿は推定であり測定値から分離。
5. 調査で見つけたP1/P2等（製品不具合か研究計測不具合か区別）、修正したローカルコードや回帰テストの要約、未解決、次の具体的な実装候補と採用ゲート。0.2.0への影響は別述。
6. 保全・安全、停止確認、自分の子processが全終了したか、既存環境の非変更、GitHub書き込み/commitゼロ、サニタイズ結果。詳細生値は出さない。

### 匿名化・停止
報告書は許可リストの情報から再構成し、パターン置換だけを信用しない。ローカル絶対/UNC/URI/エスケープパス、PC・ユーザー名、IP/MAC、GUID/LUID/serial/PNP ID、認証情報/環境変数の実値、非公開ファイル名・文字起こし本文・word文字列・非公開音声hash、PIDやraw stack/error/profiling、画面画像・私的情報を除く。公開repo相対ファイル名、固定ソースSHA、公開モデル名や公開資産digest、一般的なハードウェア型番・OS/runtime版・測定数値のみ許可。再現コマンドは <ROOT> <WAV> <MODEL> 等のplaceholder。匿名化スキャンと目視再確認で検出値を出力せず、漏洩疑いがあれば報告生成を修正して再スキャン。スキャン0が絶対安全を証明しない旨を明記する。不明な個人情報は省略。ユーザーに報告書のローカル保存場所と匿名化済み結論だけを伝えて停止。ユーザーが翌朝このチャットに添付し、ChatGPT側が再レビュー・情報漏洩確認・GitHub記録・採用判断を行う。終了後もローカル成果は許可なしに削除しない。
