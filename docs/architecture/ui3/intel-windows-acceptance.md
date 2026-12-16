# Intel Windows 実機受入（2026-11-26〜28、0.1.72）

正本: [#22 Intel 実機指示](https://github.com/zawa356/Utteran/issues/22#issuecomment-7184794627)。
対象は Draft #95、`codex/windows-integration-acceptance`、開始 HEAD
`4d07f075b4983c1cbf114a40dd6c73368cd4e287`。独立 clone で実施する。
**総合判定は CONDITIONAL。主要 6 構成の実推論は合格、残る GUI / native 安全受入は未完了。**
CI と実機推論を区別し、Windows native 再出力は無効のまま Draft でオーナーレビューを待つ。
先行 VM の実績は [統合受入](windows-integration-acceptance.md) を参照し、全面再試験しない。

## 環境・境界

| 項目 | 実測 |
|---|---|
| OS | Windows 11 Pro 26H2、26300.9911 |
| CPU / RAM | Core Ultra 7 255H / 68,161,626,112 bytes |
| 物理 GPU | Intel Arc 140T GPU (32GB)、PCI vendor 8086 / device 7D51 |
| driver | 32.0.101.8626 |
| その他の表示 adapter | ROOT Virtual Display 0.4.0.0（PCI 推論 GPU ではない） |
| Vulkan | loader 1.4.350、driver API 1.4.340。同一 UUID の列挙が 2 件 |
| VC++ / WebView2 | x64 14.51.36247 / 158.0.4370.33 |
| build 前提 | VS 2022 Community、MSVC 19.44.35228 / linker 14.44.35228、Windows SDK、Vulkan SDK 1.4.350.0 |
| Python | 専用 venv、CPython 3.12.13 |
| frontend | Node 26.4.0 / npm 11.17.0（宣言の Node 22 範囲外。対応版での検証は CI と区別） |
| DPI | 100%。125/150/200% はオーナーの指示で変更しない |

空の専用 root を製品の G-09 で marker 化。専用モデル・HF/uv cache・出力を用意した。
既存モデルのうち、オーナーが探索・再利用を指定した community-1 の config と 4 部品だけを
別 root にコピーし、固定 Git blob / SHA-256 / size を照合した。元資産は変更しない。
保存資格情報は探索・流用せず、GUI は session token 方式、明示 token なしで起動した。
OS・driver・保護機構・ACL・全ネットワーク・DPI の設定変更、管理者昇格、VHD 作成は行わない。
合成音声のみを使用し、生ログ・絶対パス・音声・本文・個人情報を公開しない。

## 発見・修正

1. cold 診断で CPU から Intel 推奨へ移る際、モデルが `large-v3-turbo` のまま残った。
   推奨に追従する未編集の標準選択は、その profile の主モデル・取得モデルへ同時に切り替える。
   合成回帰で修正前の失敗を確認し、実 WebView2 の新規 root でも Intel / base の自動選択を確認。
2. CIM が仮想表示と単一 PCI GPU の配列を返すと、native hardware identity が不明になった。
   PNP 情報を検査して PCI adapter を抽出し、ちょうど 1 件の場合だけ採用する。
   0 件・複数 PCI・不完全な列挙は拒否する。実機で修正前は identity 不明、修正後は Arc 140T。
   runtime の厳密なデバイス照合・実経路・メモリ・smoke の gate は維持する。
3. session token 方式でも子 CLI が `.env` / OS keyring へ進み、Hub の `token=None` も
   SDK の保存資格情報取得を許していた。session 方式だけ環境から明示提供された token に限定し、
   token がなければ Hub に `False` を渡す。実資格情報を使わず、読取を禁止した合成試験で
   両方を再現して修正。従来方式の資格情報優先順位は維持する。
4. Intel 診断の CUDA 固有案内・未分類理由と、話者分離を常に無効とする旧バナーを修正。
5. MSVC FileTracker が Vulkan shader compiler の深い ExternalProject パスで FTK1011 を返した。
   managed build root 内の短い `sg` prefix に変更し、OS のパス設定を変えず実ビルドに成功。
   build failure log には終了コードも残す。
6. 完了済み Setup の表示が追加計画の review を隠していた。新計画の作成成功で前回表示を閉じる。
   修正前の失敗と修正後の成功を回帰試験で確認。話者分離の旧未対応案内も現行動作へ更新。
7. B4 / worker の隔離環境で PyTorch が既定キャッシュ用のユーザー名を取得できず、
   Windows にない `pwd` import で pyannote の読込が失敗した。資格情報・ユーザー名の
   許可リストを広げず、専用 root 内の TorchInductor cache を指定する。
   同じ隔離環境と実 XPU で製品同梱音声の 10 turns / exclusive 10 turns を確認。
8. 明示 B4 launcher の recipe 引数が旧 faster-whisper 2 構成だけだった。
   実装済み native recipe の契約宣言を共有し、3 構成の起動口を回帰試験で確認。
9. OpenVINO の `FULL_DEVICE_NAME` は OS 名に `(iGPU)` を加えるため、厳密な名前比較で拒否された。
   単一 PCI adapter の OS 名・vendor / device / subsystem / revision を DXGI と照合し、
   OpenVINO の `DEVICE_LUID` が該当する非 software 論理 instance の一つと完全一致する場合だけ、
   その SDK 名と LUID を native 子へ渡す。native 子も GPU 1 台・実行先 GPU.0・SDK 名・実 LUID を再照合する。
   Vulkan decoder は引き続き OS 名の完全一致を要求。名前の部分一致、ゼロ / 重複 / 不一致 LUID は拒否。
   実機は同一 PCI identity の DXGI 論理 instance が 2 件で、OpenVINO の LUID は一方と一致した。
   [DXGI adapter identity](https://learn.microsoft.com/en-us/windows/win32/api/dxgi/ns-dxgi-dxgi_adapter_desc1)、
   [OpenVINO LUID](https://docs.openvino.ai/2026/api/c_cpp_api/structov_1_1device_1_1_l_u_i_d.html) を参照。
   runtime patch を v3 とし、v2 バイナリは worker で拒否。実 NativeBuilder で 3 variant を再ビルドした。
10. 専用 root の profile 一覧を CLI が repository 配下で探索し、実 GUI が構築済み環境を未構築と表示した。
    既定探索だけを managed root に揃え、明示 config / `UTTERAN_VENV_DIR` の優先順位は保持。
    修正前の失敗、実 CLI の cpu / intel / vulkan 存在確認、root / GUI 回帰 73 件を確認した。
    desktop lock 解除後、実 GUI の再検出で 3 profile が構築済み、CUDA だけ未構築と確認した。

## 実行記録

| ID | 結果 | 根拠 |
|---|---|---|
| I-ENV | PASS | OS / PCI / driver / Vulkan 列挙、VC++ / WebView2 / toolchain の読取 |
| I-ASSETS | PASS | community-1 固定 config と全 4 部品の照合、専用コピー |
| I-GUI-COLD | PASS | 実 WebView2 の cold 診断、修正後の Intel / base 自動選択 |
| I-REFRESH | PASS | profile 準備後の実 GUI 強制再検出 3 回すべて Vulkan / XPU / OpenVINO GPU 利用可、Intel 推奨。完了観測の上限 26.21 / 20.93 / 45.91 秒（実測処理時間そのものではない） |
| I-GUI-BASE | PASS | Normal / Expert、native picker の選択・取消、日英切替と日本語への復元、最大化 |
| I-GUI-IME | PASS | 実キー入力で「あ」の合成→漢字「亜」への変換・確定→履歴検索反映、欄を空にして英数状態へ復元 |
| I-GUI-DD / RESIZE | BLOCKED | 専用 Explorer の合成 WAV 2 件を選択したが、ツールが別 window への drag 終点を拒否。任意 resize は確証できず、最大化 / 復元と区別 |
| I-GUI-FINAL | PASS | 再起動で作業セット 1 / 入力 3 件 / 選択 2 件 / XPU Preset revision 1 を復元。desktop lock 解除後、cpu / intel / vulkan 構築済み表示、Intel / base の新計画 review、成功した長尺 job の Windows 再出力拒否を実画面で確認 |
| I-GUI-DPI | NOT_RUN | 125/150/200% はオーナーが変更を見送った |
| I-SETUP | PASS（ASR 単独） | 実画面の計画・承認・進捗・完了、初回 Preset / Policy 作成、停止中キューの明示再開 |
| I-VK | PASS（短尺） | B4 encoder / decoder とも Vulkan ordinal 0。GUI B7 / worker が 68.01 秒を約 17.97 秒で完了、結果画面で SRT / JSON / MD の hash 一致。入力 hash 不変 |
| I-XPU | PASS | 修正後 GUI B4 / B7 実ジョブ。68.01 秒を 66.20 秒、Vulkan＋xpu:0、2 話者、281 単語、5 形式の完了 hash を GUI で照合 |
| I-OVERLAP | PASS（代表 fixture） | 重複発話 30.005 秒を 40.43 秒で完了。Vulkan＋xpu:0、2 話者、142 単語、5 形式。regular turns の重なり 0.878 秒、exclusive turns は非重複。一般的な精度保証ではない |
| I-OV-VK | PASS（ASR 単独） | v3 正式 B4 は OpenVINO GPU encoder ordinal 0 / Vulkan decoder ordinal 0。新規 B3 は 68.01 秒を 36.61 秒、281 単語、5 形式 |
| I-OV | PASS（ASR 単独） | v3 正式 B4 は OpenVINO GPU encoder ordinal 0 / CPU decoder。新規 B3 は 68.01 秒を 11.69 秒、281 単語、5 形式。CPU decoder は指定どおり |
| I-VK-CPU | PASS | 専用 vulkan profile、Vulkan ASR＋CPU 話者分離。v3 B4 / 新規 B3、68.01 秒を 60.13 秒、2 話者・281 単語・5 形式 |
| I-CPU-CPU | PASS | 専用 cpu profile、faster-whisper large-v3-turbo / CPU int8＋CPU 話者分離。B4 / B3、68.01 秒を 84.81 秒、2 話者・232 単語・5 形式 |
| I-OFFLINE | PASS（Python 通信拒否の範囲） | 対象 B3 プロセスの socket connect / 名前解決 / sendto を audit hook で拒否し、接続・DNS の拒否自己試験 2 件後に実推論。Vulkan＋XPU は 52.97 秒で 5 形式、拒否された通信試行 0。OV 各構成も 5 形式、通信試行 1 件を拒否して完了。native 子の OS packet level 遮断は NOT_RUN |
| I-LONG | PASS（6 分） | running 取消後、GUI から同じ論理履歴の再試行。360 秒を 138.84 秒で完了、Vulkan＋xpu:0、2 話者、1,495 単語、5 形式、入力 hash 不変。audio 完了時刻を保持し、準備済みステージを再利用 |
| I-CANCEL | PASS | 実行開始・launch confirmed 後に GUI から協調取消。cancelled / exit_reconciled、attempt released を確認。queued 取消とは区別 |
| I-EVIDENCE | PASS | 実取得資産で original は memory_unknown 警告付き ready、専用 model copy / 設定変更 / 期限切れでは smoke_missing となり不採用。異なる variant / runtime・既知不足・cap・route 拒否は合成回帰でも確認 |
| I-OOM | PASS（対象 process のみ） | XPU allocator 上限を 3.44 MiB に制限した専用子で実 OOM。backend の VramExhaustedError と worker の out_of_memory 分類を確認し子を終了。GPU 全体の枯渇や driver / OS 変更は行わない |
| I-NATIVE-GATE | PASS | Windows API が missing / broken / capable の 3 条件で unsupported / no writes |

fixture は製品同梱 WAV と、Windows Haruka / Ichiro から作成した合成音声。
専用の複数話者 68.01 秒、重複発話 30.005 秒、長尺 360 秒を用意した。
68 秒の JSON は 2 つの合成話者ラベルへ mapping され、281 単語の時刻が入力範囲内で順序を満たす。
元成果物・入力 hash を保持し、取り消した job の出力先も別 job が上書きしない。
GUI の成功 4 job / 18 成果物は最後にも完了時 hash と照合し、入力を含め不変。
再起動・再検証後も初回 Preset / Policy と追加 XPU Preset の各 revision / 内容 hash は不変。
長尺・重複発話は 11/27 の v2 実績、11/28 の v3 では新規短尺 Vulkan＋XPU（53.23 秒）と
OV 2 構成 / Vulkan＋CPU を再試験した。全 GPU 実行は要求どおりで、意図しない CPU fallback はない。

公開モデルは `ggerganov/whisper.cpp` の base GGML 147,951,465 bytes、
`ggml-org/whisper-vad` の Silero v6.2.0 885,098 bytes。
OV 変換は OpenAI Whisper base checkpoint 145,262,807 bytes から、XML 204,406 / BIN 82,362,572 bytes を生成。
whisper.cpp v1.9.2 の固定 commit `306c88f4d1286aec1bf96e544632897886af5501`、
最終 runtime patch `utteran-token-json-original-timeline-private-cli-v3`（native の実 LUID 照合）。
PyTorch 2.11.0+xpu / pyannote.audio 4.0.7 / OpenVINO 2026.2.1。生ログは非公開の専用領域のみ。
CPU / Vulkan profile は専用 CPU torch、公開 `mobiuslabsgmbh/faster-whisper-large-v3-turbo`
（取得時は dropbox-dash へ redirect）を約 1,621,668,947 bytes 取得した。
recipe / settings / runtime・model・native fingerprint と各 smoke scope は構成別の専用証拠に保持する。

## 品質・残件

frontend は lint / typecheck / build、Vitest **684 passed**。lock / 8 schema / BOM は PASS。
最終差分の privacy worktree は 970 files / blocking 0。commit delta は #95 に記録する。
Ruff は lock の 0.16.1、mypy は 1.20.2。mypy 151 files の通常 / Windows 検査に合格。
v3 関連 pytest は **500 passed / 4 skipped**（symlink 権限 2、POSIX 専用 2）、
profile root / GUI の追加回帰は **73 passed**。独立 reviewer は未利用、自己レビューを実施。
最終 HEAD と Full / Native / Light CI の run URL / 結果は #95 に記録する。
ローカル npm production audit は通常接続で再確認し low / moderate / high / critical すべて 0、PASS。
先行の制約付き接続では report を取得できなかった。例外登録・gate 削減なし。

tiny の locked faster-whisper 1.2.1 は、ローカル preprocessor config がなければ
`FeatureExtractor` の既定値を使う実装であることを [SDK source](https://github.com/SYSTRAN/faster-whisper/blob/v1.2.1/faster_whisper/transcribe.py) で確認。
この実機での offline smoke は未実施のため、worker 必須ファイル条件は削除しない。
GUI は引き続き小型モデルを「取得のみ」と示し、主モデルに選ばない。

Windows native の必須特殊 FS / race 受入、installer / portable、署名 #7、配布 #8、資料刷新 #94、
CUDA 実機 #89、残る異常系 #55 は別に追跡する。Ready / merge / tag / Release / 既定 GUI 切替は行わない。
