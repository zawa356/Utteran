# utteran ポータブル版

`utteran-gui.exe` を起動してください。インストールは不要です。初回利用時には、選択した
プロファイルの仮想環境とモデルをインターネットから取得します。

生成される設定、ログ、ジョブ履歴、モデル、キャッシュ、ffmpeg、native build、`.venvs` は
すべて、このフォルダーの `data` 配下に置かれます。利用を終えるときは、必要な出力を別の場所へ
移したうえで展開フォルダー全体を削除してください。

## 事前に必要なもの

- Microsoft Visual C++ ランタイム（x64）。このZIPには同梱していません（再頒布の条件を確認できない
  ため）。Microsoft公式の Visual C++ 再頒布可能パッケージ（x64）
  （https://aka.ms/vs/17/release/vc_redist.x64.exe ）を先に導入してください。
- Microsoft Edge WebView2 ランタイム。Windows 11には標準搭載です。Windows 10で画面が表示されない
  場合は https://developer.microsoft.com/microsoft-edge/webview2/ から導入してください。
- `utteran-gui.exe` は署名していません。SmartScreenの警告が出る場合があります。Smart App Controlや
  WDAC（App Control for Business）で未署名アプリを禁止している環境では起動できない可能性があり、
  0.2.0では対応していません。
- 初回のセットアップでは、ffmpeg（gyan.devの固定版ビルド、GPLv3）、uv、実行環境、モデルを
  インターネットから取得します。いずれも同梱していません。ライセンスは `THIRD_PARTY_NOTICES.md`
  を参照してください。

## 制約

- Hugging Faceトークンは保存されません。GUIを起動するたびに入力してください。
- `.venvs` とモデルの取得後は数GBを使用します。
- 展開フォルダーを移動すると、絶対パスの変化によりプロファイルの再構築案内が出る場合があります。
- USBメモリ上では、環境構築、モデル読込、文字起こしが遅くなる可能性があります。
- インストーラー版と同じ `utteran-gui.exe` を使用するため、Smart App Controlの制限は回避しません。
