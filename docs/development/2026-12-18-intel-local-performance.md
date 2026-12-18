# Intel Windows 実機限定：H7公開資産受入 + D3-B性能最適化検証（2026-12-18）

## 0. 目的と停止地点

Utteran 0.2.0候補の未完了H7 Intel受入を先に行い、その後、既存研究資産を使ってIntel Arc/XPUでASR・話者分離の律速を測り、品質を維持できる高速化候補を絞る。製品変更・採用・統合は別工程。今回の完了条件はローカルの匿名化Markdown報告書を作成し、ユーザーにその保存場所と要点を案内して停止すること。GitHubの状態は一切変更しない。

この端末は普段使いのWindows PCである。速度よりも端末・既存資産の安全、測定の正確性、情報漏洩防止が優先。AGENTS.md等に通常のcommit・PR作成ルールがあっても、この実機タスクに限って本指示の書き込み禁止を優先する。

## 1. 絶対条件：ローカル完結

- GitHubへのclone/fetch/readのみ可。commit、tag、push、PR、Issue、コメント、review、Actions dispatch、artifact upload、gist、Release、リモートブランチ操作を禁止。GitHub CLI/API/MCP等の経路を問わない。既存の作業ブランチ・ローカルrepoを変更しない。専用cloneは固定SHAへのdetached checkoutで使用し、必要な研究補助変更は未コミットのまま記録。サブエージェントにも同じ制約を適用する。
- 検証専用のローカルrootを用意し、checkout、venv、出力、cache、native資産、アプリDB、job、tempを普段使いの環境と分ける。root指定方法は各固定HEADの実装と既存手順を確認する。既存モデルは検証済み資産を読み取り専用で参照できる場合だけ使用。更新・変換・取得が必要な場合は専用rootに置く。普段使いのアプリ・モデル・DB・キャッシュ・認証情報・既存checkoutを削除/移動/上書きしない。
- 外部通信はコード・公式配布資産・必要な依存/modelの取得のみ。追加のgated model同意、認証操作、システムツールの導入、ドライバー変更、管理者権限が必要ならユーザー確認。既存の認証情報を探索・表示しない。推論は原則offline、telemetryや外部推論APIを利用しない。機密ファイルがツール入力・ログに出ないようにし、出力をClaudeへ渡す場合も事前に必要な数値と匿名化した固定コードだけを抽出する。端末の生ログをチャット、サブエージェント、外部サービスへ渡さない。
- 全ドライブ探索、全環境変数ダンプ、ユーザーディレクトリの列挙、認証トークン・資格情報の表示、私的な音声・会議音声の利用、スクリーンショットの外部転送を禁止。生ログ・認識本文・生JSON・音声・fixture生成物は専用root内でのみ扱う。研究PoCの自動出力を安全とみなさない。
- 原則CLI/PowerShellで実施。H7の通常GUI経路確認のみ、可能ならlocalhost限定CDPを使うPlaywrightで操作する。Computer Useは他の手段がなく必要な場合に限定し、私的画面を取得しない。CDPは外部公開せず終了後に閉じる。通常GUIでの未確認項目をCLI成功で代替PASSにしない。
- 既存アプリを終了・killしない。自分が起動したプロセスだけを終了する。Windows設定、電源設定、ドライバー、ページファイル、共有GPUメモリ割当、システムPATHを変更しない。負荷試験は原則1構成ずつ。熱・メモリ圧迫・UI応答悪化・driver reset・OOMがあればその構成を安全に止める。ユーザーから停止指示があれば直ちに安全に中断し、それまでの結果を保存。使用中の他アプリを勝手に終了しない。
- Superpowers等を利用可能なら、事前計画・原因切分け・検証に利用してよい。サブエージェントの利用は必要最小限、定型調査はSonnet/Haiku相当を優先。実機GPUの操作は並列担当に分散させない。実験中は安全上必要な場合以外、逐一承認を求めずに可能な範囲を進める。

## 2. 固定ソース／既存資産

|用途|固定HEAD|参照|
|---|---|---|
|H7および製品ベースライン|9cfd27d6bb589dae779e1d82948b137a03c91e15|PR #132 (0.1.81)|
|ASR研究|0b97a505a0b456608e329d5cef156bc35e57c346|PR #123, tools/research/intel_asr/README.md|
|XPU話者分離研究|9e44fcbd0ce5500bfa133235efcc140d97d5603b|PR #119, tools/research/README.md|
|非機密ベンチfixture|3de47f88ee4ce1e6bd3b5d46020aaf68b9cca59c|PR #116, tools/generate_benchmark_corpus_fixture.py|
|v1.9.6研究用ビルド補助（任意）|536dbcdc29d4fc914d926b49f1bca8ed28eb4cb6|PR #138（専用研究CIはキャンセル済み、採用済みと扱わない）|

それぞれ独立した固定checkoutを用意するか、検証専用cloneから該当研究ファイルだけをローカルに取り出す。研究ツールのREADMEと実コードの引数・依存・安全境界を確認して実行する。特に#119/#123/#116は0.1.75系列が基点で、0.1.81に対する統合済みコードではない。研究ツールを0.1.81と組み合わせる場合は互換性確認をし、実行したSHA/ツール由来/変更有無を報告。旧版との差を最適化効果として誤計上しない。製品のuv.lock、native catalog、配布pin、B3 gate、安全ゲートは変更しない。検証のために一時的に製品相当の経路を変えた場合は別研究経路として明示。#133〜#142の未レビュー成果をまとめて取り込まない。#141（品質評価基盤）はCI失敗中のため必須依存にしない。

関連: #8 H7 native配布、#22 Windows実機受入、#108 Intel性能研究、#14 GenAI日本語timestamp、#13 fixture、#98 並列推論、#112 次期バックエンド。

## 3. S0：事前確認

1. 専用root・固定SHA・既存環境と分離されていることを確認。必要な空き容量、Intel GPUの型番、driver、CPU、RAM、OS/ビルド、Python、Torch/XPU、OpenVINO、whisper.cppを必要項目だけ確認。実機のデバイスは推定せず列挙。GPU ordinalは検証機内で照合し、報告には型番/確認済み・不明の区別のみ出す。共有GPUメモリ上限（例32GB）は固定確保済みVRAMではない。利用可能RAM、実際の共有メモリ使用量と区別。
2. 非機密fixtureを準備。#123の日本語reference fixtureで短い成立試験、#116のWindows TTSでshort/10min/60min（必要なときだけ生成）。--list-voicesは必要なja-JP personaの成立確認に限定し、ユーザー固有の声名等を報告しない。実音声のCER/DER検証には実際の音声・対応する正解テキスト/turn timelineが必要。voice不足や生成失敗はBLOCKED。調和音のsynthetic generatorは性能配管・負荷試験でのみ利用し、CER/実会話品質の証明としない。長尺反復fixtureは反復ありと明記。すべての比較は同一入力・モデル・言語・正解を使用。モデルが異なる条件は別群。fixtureはpublic/non-confidentialだけ使用。
3. 予算は全体で数時間を想定（上限目安4時間、ユーザーが延長を明示した場合除く）。短尺から始め、遅い条件の総当たりはしない。途中終了も成果としてよい。各実行はタイムアウトを設定し、比較に使えない条件を繰り返しリトライしない。作業時間の見積は事前に示し、実測時間で再計画する。

## 4. S1：H7公開資産のIntel実機受入（0.2.0系）

固定 #132 の docs/native配布資産手順.md と src/utteran_contracts/native_catalog.py を参照。Release native-whisper-cpp-v1.9.2-r1 の固定資産を使う。開発artifactやローカルビルドで代替しない。
- 新UI（--next-ui-v1）で専用root/新規Setupを起動。Intelの普段想定するVulkan ASR + XPU話者分離経路を明示選択。正当なofflineモデル再利用が可能なら使用。上流取得が必要なら公式サーバーから専用rootへ取得する。
- 公開URLからの初回取得、固定catalogのZIP SHA256/size/manifest hash照合、導入結果、通常Setupの簡易試験、二回目の再利用をそれぞれ確認する。CLI側の検証は既存 native_dist.py verify --sha256 / --smoke（helpを確認）と native install の管理root契約に従う。カタログ照合やGPU安全ゲートを無効化しない。
- 同じ固定候補の製品経路で短尺実ジョブを実行。ASR・話者分離・alignment・成果物生成、GPU実行証拠、失敗/無断fallbackの有無を確認。音声本文、ファイル名、スクリーンショットを報告しない。
- アプリ再起動後に再利用されること、GUI正常終了、CDP/子プロセス終了を確認。OpenVINO variant等は既存実行環境が成立し時間が十分な場合の追加確認に限定。個別の未実施variantはNOT_RUN。
- H7判断は PASS / CONDITIONAL / BLOCKED / FAIL / NOT_RUN を工程単位で記録。公開URL取得を行わなければH7全体PASSにしない。P0/P1疑いは製品を修正せず、条件・匿名化した分類・再現性だけ報告。H7失敗があっても安全に独立研究可能なら次段へ。失敗を回避するための安全ゲート緩和は禁止。

## 5. S2：製品ベースライン
S1と同じ0.1.81の既定経路で短尺、余裕があれば10min fixtureを用い、VAD/ASR/Alignment/話者分離/出力と全体wall timeを計測する。既存benchmark/診断を優先し、分解できない段はunknown。GUI経由の実ジョブ・研究probe・単独CLIの数値は別系列として扱う。load/init、cold推論、warm推論、実行全体、モデル変換/取得を分ける。実行毎に同じ電源接続状態、モデル、音声、スレッド数、言語設定、beam、VAD、量子化、timestamp、話者数設定を維持し、変更点を明記。コールド1回（新プロセス、OSキャッシュは明記）・ウォームアップ1回・計測原則3回、余裕がない時は少ない回数を正直に記録。中央値・範囲、RTF=wall秒/音声秒、速度比=baseline median/candidate median。非同条件で速度比を出さない。

## 6. S3：ASR最適化（最優先）

#123の whisper_cpp_probe.py / timestamp_metrics.py を利用。v1.9.2はS1公開資産（別の読み取り専用コピー可）、v1.9.6は公式タグ＋Utteran既存4 patchを検証専用rootでビルドする研究資産。CPUの既存結果をGPU結果としない。v1.9.6の構築に新規SDK等が必要ならまず現行版比較を完了し、必要なものを報告して保留。#138の研究runner再利用可だが未完了CIの証拠は信頼しない。v1.9.6を公式配布/pinしない。

短い日本語音声、同一ggmlモデル・量子化・decode設定のVulkan実行で次の4条件を比較:
- A1 v1.9.2 + DTW有効 + FA無効（現行話者分離条件）
- A2 v1.9.2 + DTW無効 + FA有効
- A3 v1.9.6 + DTW有効 + FA無効
- A4 v1.9.6 + DTW無効 + FA有効
必要なら nofa（DTWなし/FAなし）を1条件追加して効果を分離。指定フラグと実効FA/DTWは別項目。stderrのbackend/device/timingをローカルで解析し、選択されたIntel Vulkan GPUか、実効FAが判明するかを記録。性能ログを有効にした実行と通常時間計測を分ける（ログのオーバーヘッド）。同じtoken offsets変換で出力word数/単調性、範囲内時刻、最大word長、完全一致または差の分布、CER、対応する話者境界を跨ぐword割合を比較。単純にDTWなしの出力が同一だと仮定しない。

OpenVINO GenAI追加検証（時間が残る場合）: 2026.2.1.0 と2026.5.1.0を別venvで同じIRモデル、同一音声で明示GPU指定して比較。依存版を各venvで確認。#123 genai_probe.py はdevice_executedを証明できずunknownを出すので、GPU使用率や利用可能device列挙だけで確定扱いしない。backendの明示的な実行証拠がなければrequested GPU / executed unknownに区別。日本語word融合・CER・境界を確認。NPUが存在して成立する場合は追加探索にとどめる。OpenVINO encoder + Vulkan decoderの現行variantも取得済み/変換済み条件が成立する場合だけ比較（区別して報告）。上流未マージpatch、SYCL導入、大規模新runtime開発は今回対象外。

## 7. S4：XPU話者分離最適化（最優先）

#119 xpu_diarization_probe.py を用いる。pyannote community-1実モデル・検証済みlocal assetsのみ、offline。--opt-in、明示CPU/XPU、fallbackなし。READMEのplan / run / compareを参照。
1. 短尺fixtureでCPUとXPU既定baseline。実行モデルのdevice照合、allocation観測、stage毎の壁時計（segmentation/embedding/clustering等）を記録。deviceが未証明ならGPU PASSとしない。
2. 最も支配的なstageから調査。FP32のままbatch既定値を基準としてembedding batch 1,8,32（重複設定は省く）を比較。segmentation側も時間支配的なら同様に限定比較。
3. 最良の安定batchでFP32/FP16/BF16（対応するもののみ）を比較。既存probeのautocast scope/実出力dtype・実効batch確認。量子化・モデルを差し替えない。複数要因を一度に変えた条件は最終確認以外避ける。全組合せ爆発を禁止し、短尺で最大12構成程度。OOM後は子プロセス終了とメモリ回復を確認し、一段小さいbatchまでに絞る。
4. DER（正解ありの場合）、baselineとの差（正解の代用ではない）、話者数、turn数、短発話保持、重複発話影響、反復安定性を確認。正解なしはDER ground-truth unknown。推論精度は品質指標の悪化を確認してから採用候補にする。GPU共有メモリ消費はTorch allocator値と同じ扱いにせず、取得可能ならWindows GPU Engine/Process Memory counter等で対象PIDの集約を匿名化し、使えない場合はunknown。GPU全体の表示値には他アプリも含まれ得る。RSS、commit、available RAMを混同しない。
5. embeddingが依然として支配的な場合、OpenVINOによるembedding代替は次回候補として要件・観測理由を記録する。時間に余裕があり既存の検証済みローカルPoCがある場合のみ限定比較。新たな製品アダプターやONNX変換の大規模実装はしない。

## 8. S5：勝ち筋の長尺確認

10min fixtureで製品相当baselineとASR上位1〜2条件、話者分離上位1〜2条件を比較。同一条件で測り、短尺だけ速い条件を排除。60minは安定かつ適切な時間予算がある場合にbaselineと最良候補（各stage又は全体、区別明記）をそれぞれ少なくとも1回。短尺から予想した処理時間が長すぎる場合は途中までで報告。長尺時のメモリ増大、速度低下、欠落/異常終了、後処理品質を確認。異なる実行ツール間の時間合算を実際のE2E高速化として扱わない。D2製品並列化は未実装なので、ASR+話者分離同時推論の採用・効果を主張しない。共有メモリ/帯域競合は観測から次工程仮説として記録。

品質合格の目安（今回の研究用暫定ゲート、製品採用基準ではない）: 原則baselineと同一word/timelineまたは差の理由を提示、CER/DER悪化が1 percentage pointを超える候補・話者数の明確な退行・時刻破綻・fallback・OOMは採用保留。10%以上の中央値改善を優先候補とするが、測定ばらつきが差を上回る場合は結論保留。正解や実GPU証拠がない場合は条件付きとする。

## 9. 成果物・サニタイズ

最終提出は UTF-8 の D3B_Intel_Local_Benchmark_Report_20261218.md **1ファイルのみ**。Git作業ツリー外の専用ローカル報告フォルダに作り、ユーザーがローカルで開いて本チャットへ添付する。外部に貼り付けない。実行ログ・中間JSON/CSV・認識結果は生データのまま添付しない。報告は許可項目から再構成し、ログからの丸ごと引用・単純な正規表現置換に依存しない。

許可: 公開repo URL、固定commit/公開モデル識別子、非機密fixtureラベル/尺、公開資産のdigest照合成否、CPU/GPU型番、OS/driver/runtime版、メモリ容量/観測値、計測値、匿名化エラー分類、repo相対の公開コード位置、数値化した品質指標、再現コマンド（<ROOT>, <MODEL>, <WAV> 等の抽象プレースホルダ）。
禁止: ローカル絶対パス（Windows/UNC/Linux/WSL、URI、エスケープ表現含む）、ユーザー名/ホスト名/端末識別名、IP/MAC、UUID/LUID/serial/PNP ID、token/鍵/環境変数の実値、非公開ファイル名、個人音声/本文/word文字列、音声の識別用hash（非公開入力）、PID一覧、スクリーンショット、生スタックトレース、個人に紐づく情報、認証情報入りURL。例外は公開された固定commit SHA・公開資産digestのみ。結果JSONのraw error文字列も転載しない。機密疑いのある値はunknownまたは省略。

最終Markdownをローカルでパス・UNC・メール・IP・MAC・GUID・資格情報らしい文字列・ホームディレクトリ名等のパターン検索と目視点検で確認。必要な場合は公開情報のみを明示allowlist（固定commit/URL等）にする。検出値そのものをチャットへ出力しない。漏洩が疑わしい時は報告書を修正して再検査し、解消不能なら提出を止めユーザーに知らせる。スキャン0件は絶対安全の証明ではないため、ユーザーが添付前に確認し、ChatGPT側でも再点検する。

### Markdown報告書の必須章

1. 結論：H7判定、D3-B実測結論、最速候補、品質退行の有無、次の判断。
2. 実験の範囲：実施した固定SHA、研究ツール版、実環境の許可項目、専用root分離状態（パスは記載しない）、モデル/fixtureの識別と音声秒。
3. H7受入表：新UI・公開取得・digest・通常Setup・smoke・再利用・実ジョブ・出力・終了の各結果、各variantと実行device、未実施項目。
4. 製品baseline：VAD/ASR/Alignment/diarization/出力/全体（分からない部分unknown）。
5. ASR比較表：ID、版/backend、モデル、requested/observed device、実効FA/DTW、input seconds、cold、warm n/median/range、RTF/速度比、CER、timestamp指標、peakメモリ、判定。
6. 話者分離比較表：batch実効値、dtype、device証拠、load、各stage、warm n/median/range、RTF/速度比、DER(baseline/ground truthを分ける)、話者数、メモリ、判定。
7. 10min/60min：計測した候補の長尺結果、メモリ/品質/安定性、条件不一致や未計測の明示。
8. BLOCKED/NOT_RUN/FAIL一覧：理由は固定分類と一般化した再現条件、次のアクション。
9. 採用提案：0.2.0影響（H7のみ）、次期版の変更候補と未決条件、必要な追加研究。実測/仮説区別。独立した測定とE2Eの区別。
10. 後片付け：自分が起動したプロセス・CDP終了、既存環境保全、専用root内にローカル資産保持、GitHub書き込みゼロ、commitゼロ、匿名化チェック結果。既存repo未変更の確認（実パスやstatusの生出力は書かない）。

## 10. 完了・停止

実機作業を終えたら報告書をユーザーにローカルで案内し、添付してもらう。チャット上の説明も匿名化した数値・要点だけ。指示書に記載されていない製品修正/依存lock更新/PR作成は実行しない。新P1が出てもGitHubに投稿しない。ユーザーが依頼しない限り作業終了後にローカル資産を削除しない。採用・0.2.0統合・Issue/PRへの安全な記録は本体担当ChatGPTが報告書を確認した後に判断する。
