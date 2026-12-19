# F：ONNX Runtime 話者分離 adapter と Execution Provider 切替（研究PoC）

- 指示書: [06-onnx-diarization-poc.md @58e04bf](https://github.com/zawa356/Utteran/blob/58e04bf80af34b5990bc64510c6179a644fa4307/docs/development/2026-12-18-nightly-extra/06-onnx-diarization-poc.md)（#63 / 親Epic #112）
- 固定基点: #132 HEAD `9cfd27d6bb589dae779e1d82948b137a03c91e15`（0.1.81、版据置）。#120 研究土台は固定ref `4c105fdca831ab34cb5e39e7dcb24087ec123665` から `tools/research/` をバイト一致で復元（別コミット）
- 確認日: 2026-12-18（JST）。オーナーレビュー P1（2026-12-19）の修正を §4.1 に追記
- 範囲外（変更なし）: 製品registry/GUI/Setup/metadata、`pyproject.toml`/`uv.lock`/版/変更履歴、#120の既存ファイル（README・sherpa adapter・metrics・結果）、他タスクの所有ファイル
- **結論の位置づけ**: 本研究の成功は実AMD/Intel/NVIDIA対応、D1-B、0.2.0の合格を意味しない。実GPU・実会話・community-1比較はすべて NOT_RUN

## 1. 結論

1. **EP切替の安全な形は実証できた（CPU と OpenVINO EP の CPU device で実測）。** 要求したEPだけをセッションに渡し、GPU系EPでは `session.disable_cpu_ep_fallback=1` を必ず付け、Python ラッパーの CPU 再試行も作成時と実行時の両方で止め、**実データを流した同じセッションの profile** で「probe と全データ実行の全カーネルが要求EPに帰属」したことを確かめた場合だけ結果を返す（§4.1）。これで「EPが一覧にある」「`get_providers()` に出る」だけを証拠にしない運用が組める。
2. **実測で分かった重要点**: OpenVINO EP では、未対応ノード（contrib op）が **黙って CPU EP に割り当てられる**（fallback無効化なしの対照で `OpenVINO:1, CPU:2`）。無効化するとセッション作成が失敗する（拒否できる）。また **fallback無効化中でも `get_providers()` は `['OpenVINOExecutionProvider', 'CPUExecutionProvider']` を返す**ため、provider一覧は配置の証拠にならない。
3. **パイプライン（load→segmentation→embedding→clustering→regular/exclusive→unload）は既存の中立 `DiarizationResult`・#120 の metrics・既存 aligner に接続できた。** ただし今回動かしたのは自生成の合成graphで、品質指標は配線確認の値でしかない。
4. **実モデルでの次段には未解決が2点ある**: (a) gated な pyannote segmentation-3.0 派生ONNXを使わない前提では、非gatedで overlap を出せる segmentation モデルの当てがない、(b) 公開 speaker embedding（ERes2Net / WeSpeaker 系）は fbank 入力で、本PoCの embedding 契約（波形入力）に合わない。採否判断はこの2点の扱いをオーナーが決めてから。

## 2. 追加したファイル

| ファイル | 内容 |
|---|---|
| `onnx_providers.py` | EP選択（cpu/cuda/directml/openvino の4つだけ）、未提供EPの事前拒否、GPU系EPで CPU fallback 無効化、Python ラッパーの CPU 再試行の無効化、DirectML の mem pattern/並列実行の無効化、`GuardedSession`（同一セッションで probe とデータ実行を profile し、run ごとに帰属を検証）、証拠（`ProviderEvidence`）の記録 |
| `onnx_backend.py` | `OnnxDiarizationBackend`（load/diarize/unload）、ロード前のモデル検証、段ごとの関数（窓分割、powerset 復号、embedding、凝集型クラスタリング、集約、exclusive） |
| `onnx_synthetic.py` | 自生成の決定的な小型ONNX（エネルギー閾値の segmentation、スペクトル包絡の embedding、contrib op 入り、壊れたgraph）。重み取得なし・第三者ライセンスなし |
| `onnx_run_poc.py` | `pipeline`（#120 合成fixtureで全段を実行）と `probe`（EPごとの要求結果と fallback の対照）。出力は一時ディレクトリのみ |
| `tests/test_onnx_diarization.py` | 41件（同ディレクトリの #120 既存10件と合わせて51件）。mock は `test_mock_*` と名前で区別 |

## 3. 入出力契約の棚卸し

| 項目 | 本PoCの契約（合成graph） | 参考: pyannote seg-3.0 ONNX（sherpa配布、#120で使用） | 参考: sherpa embedding（#120） |
|---|---|---|---|
| sample rate | 16 kHz mono float32（Utteran 正規化WAV＝PCM16を読み込み） | 16 kHz | 16 kHz |
| 入力 | `waveform` [1,1,32000]（2 s 窓、0.5 s hop） | [1,1,160000]（10 s 窓） | **fbank [1,T,80]**（ERes2Net） |
| 出力 | `powerset` [1,100,7]（20 ms frame） | [1,F,7] powerset、F≈589（frame step≈270 samples は pyannote 実装の参考値、本PoCで未検証） | [1,D] |
| powerset | 3 local speakers、同時2まで（{},{0},{1},{2},{0,1},{0,2},{1,2}）→ argmax で硬判定 | 同じ | — |
| dtype/shape | float32 のみ。静的次元は契約と一致必須、動的次元は実行時に検査 | fp32 版は標準op、int8 版は `com.microsoft:DynamicQuantizeLSTM`（#120記録） | 標準op |
| clustering | 平均連結の凝集型（cosine距離、閾値）＋ num/min/max | sherpa は FastClustering（num のみ） | — |
| overlap | 窓内2話者まで。集約は「覆う窓のうち activity_threshold 以上が active」 | 同左（モデルが overlap を出せる） | — |
| model pin | ローカルpath＋sha256必須（URL・外部データ・カスタムopライブラリは受け取らない） | sha256 は #120 README に記録済み | 同左 |

未対応オプションは無視しない: `num_speakers` とmin/max の同時指定、min>max、0以下は `option_conflict`/`option_invalid` で拒否。満たせない話者数（embedding数より多い num/min）は `speaker_count_unsatisfiable`。クラスタ数を指定しても集約後に消えるクラスタはあり得るので、`clusters` と `speakers_in_turns` を分けて記録する。

ロード前に拒否するもの: ローカルでないpath、ファイルなし、512 MiB超、sha256不一致、外部データ参照、`ai.onnx` 以外のop（contrib/custom）、GPU系EPでの量子化op（`DynamicQuantizeLinear`/`MatMulInteger`/`QLinear*` 等）、入出力名・dtype・rank・静的shapeの不一致、入力が1つでないgraph。実行時に拒否するもの: 空音声、非有限値の入力・出力、sample rate 不一致、出力shape不一致、ノルム0の embedding、キャンセル。

## 4. Execution Provider（2026-12-18 確認）

ORT の CPU fallback 無効化（一次資料）: `onnxruntime_session_options_config_keys.h`（v1.32.0）の `session.disable_cpu_ep_fallback`。「"1" のとき CPU EP 以外のEPが全ノードを扱えなければセッション作成が失敗する」「CPU EP を明示的に追加しつつ設定すると失敗する」と記載。
https://github.com/microsoft/onnxruntime/blob/v1.32.0/include/onnxruntime/core/session/onnxruntime_session_options_config_keys.h

| EP（短縮名） | パッケージ（PyPI、2026-12-18確認） | この環境 | 本PoCでの扱い |
|---|---|---|---|
| CPU（`cpu`） | `onnxruntime` 1.32.0 | **実行**（全ノード CPU に帰属） | fallback 設定なし |
| OpenVINO（`openvino`） | `onnxruntime-openvino` 1.24.1（Linux x86_64 / Win amd64、cp311〜313） | **実行（device_type=CPU のみ）** | fallback 無効化。segmentation/embedding とも `OpenVINOExecutionProvider:1`（graph全体を1サブグラフで実行）。GPU/NPU device は NOT_RUN |
| CUDA（`cuda`） | `onnxruntime-gpu` 1.32.0 | 提供なし → `provider_not_available` | NOT_RUN（mockで拒否論理のみ試験） |
| DirectML（`directml`） | `onnxruntime-directml` 1.24.4（Win amd64のみ） | 提供なし → `provider_not_available` | NOT_RUN。mem pattern 無効・逐次実行を設定 |
| WinML | `onnxruntime-windowsml` 1.30.1.202610302006（Win） | — | **独立runtime**。DirectML EP を指定しただけでは WinML 実行としない。採用しない |

公式資料（WebFetch が返したのは保存コピー。取得時刻を併記）:
- DirectML EP: 「DirectML is in sustained engineering」、新規のWindows展開は WinML へ。mem pattern と並列実行は非対応。https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html （保存コピー 2026-12-17 09:19 UTC）
- Windows ML の EP: 同梱は CPU と DirectML（legacy）。オンデマンド配布は MIGraphX（AMD、RDNA 3 以降）、NvTensorRtRtx（NVIDIA RTX 30 以降）、OpenVINO（Intel）、QNN、VitisAI（AMD NPU）、WebGPU（実験的）。Windows 11 24H2（build 26100）以上。https://learn.microsoft.com/en-us/windows/ai/new-windows-ml/supported-execution-providers （ページ最終更新 2026-10-07、保存コピー 2026-11-05 取得）
- #120 README の WinML 行（AMD は「AMDGPU EP、MIGraphX は deprecated」）と上記ページの記載（AMD は MIGraphX と VitisAI）が食い違う。#120 のファイルは変更せず、ここに差分として残す。WinML 採否時に当日の一次資料で再確認が必要。

### probe 結果（`onnx_run_poc probe`）

| 要求 | stock ORT 1.32.0 | ORT-OpenVINO 1.24.1 |
|---|---|---|
| 提供一覧 | Azure, CPU | OpenVINO, CPU |
| cpu / segmentation | OK（CPU:9） | OK（CPU:9） |
| cpu / contrib op graph | OK（CPU:3） | OK（CPU:3） |
| openvino / segmentation（device_type=CPU） | REFUSED `provider_not_available` | OK（OpenVINO:1） |
| openvino / contrib op graph | REFUSED `provider_not_available` | **REFUSED `provider_init_failed`**（fallback 無効化でセッション作成失敗） |
| 対照: openvino / contrib op、fallback 無効化なし | — | 作成成功、**OpenVINO:1, CPU:2**（黙って CPU に退避）。`get_providers()` は OpenVINO, CPU |
| cuda / directml | REFUSED `provider_not_available` | REFUSED `provider_not_available` |
| ORT 1.32.0 で CPU EP 明示＋fallback 無効化 | `InvalidArgument`（ヘッダーの記載どおり衝突として拒否） | — |

profiling のノード帰属は EP 単位の配置証拠であり、物理デバイスの同定ではない。非CPU EP の `device_identity` は常に `unverified`。GPU では「全ノードが要求EPに帰属」を満たさない限り拒否（`placement_mismatch`）、帰属できるノードがなければ `placement_unknown` で停止する。

### 4.1 レビュー P1 の修正（2026-12-19）：実行側の証拠と CPU 再試行

指摘: 旧実装は profiling 付き probe セッションと、返却する別の profiling なしセッションを作っていた。返却セッションには実行時の配置証拠がなく、Python ラッパーの CPU 再試行も明示的には止めていなかった。また provider 欠落のカーネルイベントを無視していた。

確認した一次資料（ORT 1.32.0 の `onnxruntime/capi/onnxruntime_inference_collection.py`）:

- `InferenceSession.__init__` はセッション作成が `ValueError`/`RuntimeError` で失敗すると、`enable_fallback` が既定の 1 のとき **CPU で作り直して成功扱い**にする。
- `run()` は `EPFail` を受けると、`_enable_fallback` が真のとき `set_providers(CPU)` して **CPU で再実行**する。
- `session.disable_cpu_ep_fallback` は graph 分割時の設定で、上の2つの Python 側再試行は止めない。旧実装では作成時の作り直しは `get_providers()` 先頭の検査で拒否できていたが、実行時の再試行は塞いでいなかった。

修正内容:

| 点 | 修正 |
|---|---|
| CPU 再試行 | `InferenceSession(..., enable_fallback=0)` で作成し、作成直後に `disable_fallback()` を呼ぶ。`disable_fallback` がない、または内部フラグが偽にならないランタイムは `fallback_control_unavailable` で拒否。実行時の例外は `run_failed`（probe は `probe_run_failed`）として拒否し、再試行しない。各 run 後に登録 provider が変わっていれば `provider_changed` |
| 実行側の証拠 | 返却するのは profiling を有効にした **1つの** `GuardedSession`。probe もデータ実行も同じセッションで行い、`finish()` でそのセッションの profile を読む。`model_run` イベントでカーネルを run ごとに分け、1本目を probe、残りをデータ実行として **別々に** `probe_placement` / `execution_placement` に記録。run 数が「probe 1 + データ実行数」と一致しない、どの run にも入らないカーネルがある、provider のないカーネルがある、のいずれかで `placement_incomplete`。要求EP以外が1つでもあれば `placement_mismatch` |
| backend | `load()` は probe だけの preflight（早期拒否用、`execution_placement` は空）。`diarize()` は呼び出しごとに新しい `GuardedSession` を作り、segmentation と embedding の両セッションの `finish()` が通った場合だけ結果を返す。`backend.evidence` はその呼び出しのセッションの証拠 |

実測（同じ合成graph・fixture、ORT-OpenVINO 1.24.1）: 全9ケースで結果は修正前と同一（DER 0.336 など）。segmentation 57 run・embedding 55 run のデータ実行がすべて要求EPに帰属（CPU では segmentation 513 カーネル・embedding 660 カーネル、OpenVINO EP では segmentation 57 カーネル＝57 run × 1 サブグラフ）。probe でも OpenVINO/segmentation は `OpenVINOExecutionProvider:1`、contrib op は従来どおり `provider_init_failed`。

mock 試験（`test_mock_*`、GPU が動く証拠ではない）で確認した拒否: 実行時 EPFail で CPU 再試行しない（再試行する偽ラッパーの対照つき）、`disable_fallback` のないランタイム、run 後の provider 変化、probe は要求EPでもデータ実行に CPU が混ざる場合、provider 欠落カーネル、run 外のカーネル。実 ORT では返却セッションの内部フラグが偽であることを確認。

残る限界: profile は ORT が記録したカーネル単位の帰属で、物理デバイスの同定ではない（`device_identity` は非CPU EP で `unverified` のまま）。profiling を常時有効にするため、長い音声では profile ファイルと時間の負担が増える（研究用。製品化するなら負担の計測が要る）。GPU 実機と実モデル相当の品質は NOT_RUN のまま。

## 5. CPU 実測（合成graph、#120 合成fixture）

環境: クラウド container、Intel Xeon 2.10GHz 4 vCPU、Linux x86_64、Python 3.12.3、numpy 2.4.6、onnx 1.23.2。GPU なし。
モデル（自生成、`onnx_synthetic.py` から再生成可能、commit しない）: segmentation `281fad861683added1b4fd6dedf0d99ad931550c031e8d64cd3c45893ab173bb`、embedding `743c1dc954d2c02ba9a62530c1f6beae092df64d7a8586cc34f569cfac5eeca7`。
fixture: #120 `make_fixture.py` の30秒3話者混合（同一TTS音声のピッチ変換、1.5 s の重複あり）。一時ディレクトリに生成。
設定: `cluster_threshold=0.07`（**この fixture の merge 距離を見て決めた値で、汎化の根拠はない**）、`min_duration_on=0.1`、`min_duration_off=0.3`。

| ケース（ORT 1.32.0 CPU、4 threads） | 検出話者 | overlap-aware DER | overlap recall | Utteran評価器DER（exclusive） | aligner語話者一致 | UNKNOWN語 | turns（仮説/正解） |
|---|---|---|---|---|---|---|---|
| auto | 2（クラスタ4、集約後2） | 0.336 | 0.00 | 0.359 | 0.750 | 0 | 9 / 12 |
| num_speakers=3 | 2（クラスタ3、集約後2） | 0.336 | 0.00 | 0.359 | 0.750 | 0 | 9 / 12 |
| min=2, max=4 | 2（クラスタ4、集約後2） | 0.336 | 0.00 | 0.359 | 0.750 | 0 | 9 / 12 |

- 全ケースで `DiarizationResult.to_dict/from_dict` 往復一致、exclusive が regular に含まれ互いに重ならない（`timeline_regular_vs_exclusive_ok`）、既存 Viterbi aligner が UNKNOWN なしで処理。
- 段の分離: segmentation 1 thread / embedding 4 threads の別セッション（`cpu_split_threads`）と、**segmentation を OpenVINO EP（CPU device）、embedding を CPU EP**（`openvino_seg_cpu_emb`、ORT-OpenVINO 1.24.1）の両方で、CPU/CPU と turns が完全一致。
- 時間: 30 s 音声で 57 窓・55 embedding（短すぎて1件スキップ）。推論＋クラスタリング＋集約の合計 RTF 0.0004〜0.001、load 0.01〜0.07 s（preflight セッション込み）、peak RSS 約100〜160 MiB（プロセス累積、OpenVINO EP 時 約137 MiB）。`pipeline` コマンド全体（fixture 生成込み）の wall 約1.4 s。graph が極小なので実モデルの速度の目安にはならない。
- overlap recall 0 は想定どおり（合成 segmentation は「無音 / local speaker 0」しか出さない）。overlap 検出 0.22 s はすべて誤検出で、窓ごとにクラスタ割当が食い違った箇所が二重に active になったもの。実モデルでは cannot-link 制約や pyannote 型の話者数推定が要る。
- 誤りの大半は REF_A/REF_B（同一声の+32%ピッチ変換）の混同。

### sherpa CPU 参照との比較（別表、条件が異なる）

#120 の sherpa-onnx CPU 参照（seg-3.0 ONNX＋ERes2Net、同じ合成fixture）は auto で overlap-aware DER 0.424 / overlap recall 1.00、num=3 で 0.365 / 0.71（#120 README 4章）。モデルが全く異なるため上表と並べて優劣は付けない。本タスクでは seg-3.0 派生ONNXを使っていないので、同一条件での再計測は NOT_RUN（6章）。

## 6. モデル取得の判断

- pyannote segmentation-3.0 は MIT だが Hugging Face で gated（利用条件への同意が要る）。sherpa-onnx の ONNX 版はその変換・再配布物にあたるため、指示書の「gated 重みや変換元の条件不明な第三者転載を使わない」に従い**取得・使用していない**。#120 での使用はオーナー承認の上での一時利用で、本タスクの承認範囲ではない。
- 3D-Speaker ERes2Net（Apache-2.0、非gated）は取得可能だが、fbank 入力で本PoCの embedding 契約に合わず、segmentation 側の実モデルもないため、今回は使っていない。
- よって実モデルの実行はすべて NOT_RUN。自生成graphで契約・境界・EP配置のみ試験した（指示書 F-1.1 の代替手段）。

## 7. 採用条件（製品化の前に決めること）

| 論点 | 現状と必要事項 |
|---|---|
| ONNX export/変換と再利用 | segmentation は非gatedで overlap を出せるモデルが未確保。community-1 の seg/embedding を自前で ONNX 化する場合、gated 資産の再配布条件の確認とオーナー判断が要る |
| embedding の前処理 | 公開 embedding の多くは Kaldi 互換 fbank 入力。numpy 実装か fbank を graph に含める変換が必要。数値一致の試験も |
| native/provider 依存 | EP ごとに別パッケージ（`onnxruntime` / `-gpu` / `-directml` / `-openvino` / `-windowsml`）で同じ `onnxruntime` モジュール名を取り合う。**1つの venv に1つ**が前提（D1-B の独立 profile venv） |
| fallback と配置の証拠 | 本PoCの `GuardedSession` 相当（要求EPのみ、graph と Python 両方の fallback 無効化、実データを流したセッション自身の profile による run ごとの帰属）を製品でも必須にする。帰属が取れないEPは使わない |
| 量子化 | int8 seg（`DynamicQuantizeLSTM`）は contrib op。GPU 経路は fp32 のみ |
| offline | ローカルpath＋sha256 pin のみで動く。取得は Setup 側の別工程 |
| XPU / Intel / AMD / NVIDIA | 実機で device identity（ドライバ・デバイス名・メモリ）を別手段で取り、RTF・メモリ・結果一致を測るまで未対応扱い |
| cancel / OOM | 窓・embedding 単位で cancel を確認する形は実装済み。OOM は未試験。クラスタリングは O(n²) メモリ・O(n³) 時間のため上限 1000 embedding で拒否（長尺には要改良） |
| D1-B factory | private context として必要なのは、モデルpinと契約、EP 要求（短縮名＋options）、スレッド数、cancel、進捗。証拠（`ProviderEvidence`）は診断用に値を含まない形で返す |
| 製品 engine 登録 | 行っていない（別承認） |

## 8. 次段 PoC の手順

CPU（クラウドで可能）:
1. 非gated segmentation の候補調査（ライセンス・出典・revision・hash を確認できるもののみ）。見つからなければ community-1 の ONNX 化をオーナー判断に回す。
2. fbank 前処理を実装し、ERes2Net（Apache-2.0）を本契約に乗せる。sherpa の embedding 出力と数値一致を確認。
3. #13 fixture（PR #116 生成物）で、本 adapter と sherpa CPU 参照を同じ条件で比較。
4. cannot-link 制約と話者数推定を加え、overlap 誤検出を減らす。

実機（ユーザー環境、別承認）:
1. Intel: `onnxruntime-openvino` で device_type=GPU/NPU、fallback 無効化でセッション作成できるか、帰属が OpenVINO のみか。
2. NVIDIA: `onnxruntime-gpu` の CUDA EP で同じ確認。CUDA EP は shape 系ノードを CPU に置くことがあり、fallback 無効化で作成失敗する可能性がある（その場合の扱いを決める）。
3. AMD / Windows 横断: WinML（MIGraphX / VitisAI / DirectML legacy）を独立 runtime として別途評価。
4. 各機で RTF・ピークメモリ・CPU結果との一致・cancel を記録。

## 9. NOT_RUN / 未確認

- 全GPU経路（CUDA、DirectML、WinML 各EP、OpenVINO GPU/NPU、MIGraphX、VitisAI）: この環境に GPU なし。mock は拒否論理の試験であって証拠ではない
- 実モデル（pyannote seg-3.0 ONNX、community-1、ERes2Net 等）による実行と品質: 6章の理由で未実施
- 実話者・日本語会話、長尺（1時間級）、OOM
- sherpa CPU 参照との同一条件比較
- macOS / Windows での実行（Linux x86_64 のみ）

## 10. 再現手順

```bash
# 研究テスト（通常の testpaths 外。依存は --with の一時環境だけ）
uv run --frozen --extra dev --with onnxruntime==1.32.0 --with onnx==1.23.2 \
  python -m pytest tools/research/crossvendor_diarization/tests
uv run --frozen --extra dev --with onnxruntime-openvino==1.24.1 --with onnx==1.23.2 \
  python -m pytest tools/research/crossvendor_diarization/tests

# パイプライン（ffmpeg 必要。出力は一時ディレクトリ、commit しない）
uv run --frozen --with onnxruntime==1.32.0 --with onnx==1.23.2 python -m \
  tools.research.crossvendor_diarization.onnx_run_poc pipeline --out <tmp> --threads 4
uv run --frozen --with onnxruntime-openvino==1.24.1 --with onnx==1.23.2 python -m \
  tools.research.crossvendor_diarization.onnx_run_poc pipeline --out <tmp> \
  --cases cpu,openvino_seg_cpu_emb

# EP probe
uv run --frozen --with onnxruntime-openvino==1.24.1 --with onnx==1.23.2 python -m \
  tools.research.crossvendor_diarization.onnx_run_poc probe --out <tmp>
```

報告JSONは時刻・ラベル・指標・EP帰属のみ（文字起こし本文・音声・モデルは含まない）。
