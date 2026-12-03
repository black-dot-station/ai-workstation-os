# ainotify — ローカルAIの通知

止めたプッシュ通知サービス（WpnService）の代わりです。
Windowsの通知の仕組みを使わず、自前の小さなウィンドウを画面右下に出します。
フォーカスは奪わないので、入力中の作業は止まりません。

通知する内容:

- **GPUの重い処理の終了**（自動）：1分以上GPUを使っていたプロセスが終わり、VRAMが2GiB以上空いたら知らせます。
  ブラウザなどの小さなGPUプロセスが出入りしても反応しません。
  Windowsではプロセスごとの使用量が「N/A」になりますが、全体の空き量で判断するので動きます。
- **コマンドの終了**：`ainotify wrap -- python train.py` のように包むと、終わったときに終了コードと所要時間を出します。
  失敗したときの通知は、クリックするまで消えません。
- **aisearch**：索引で何かが変わったとき、または読めないファイルがあったとき。
- **aidiag**：`aidiag check --notify` でエラーが見つかったとき。定期的な点検に使います。
- **任意のスクリプト**：`ainotify send タイトル 本文`。

通知をクリックすると、`--open` で指定したファイル、フォルダ、URLを開きます。
指定先がプログラムの場合は実行せず、それがあるフォルダを開きます。右クリックで閉じます。
履歴は `%APPDATA%\ainotify\history.jsonl` に残ります（`ainotify history` で表示）。

## セットアップ（Windows）

上のフォルダ（ai-suite）の `windows\setup.ps1` で4つまとめて入れます。手順は [../README.md](../README.md) を見てください。

自動起動はセットアップがタスクスケジューラに登録します（`\aisuite\notify`）。手で動かすなら `uv run ainotify run` です。

## 使い方

```powershell
uv run ainotify send 生成完了 "画像を40枚作りました" --level success --open D:\outputs
uv run ainotify wrap --name 学習 -- python train.py
uv run ainotify history -n 50
```

他のプログラムからは、`http://127.0.0.1:8766/notify` にJSONをPOSTします。

```json
{"title": "完了", "body": "本文", "level": "info|success|warning|error", "source": "名前", "open": "D:\\out", "timeout": 8}
```

ブラウザ上のWebページからは送れないようにしています。`Origin` ヘッダー付きのリクエストと、JSON以外の形式は拒否します。
ポートは `--port` と環境変数 `AINOTIFY_PORT`（aisearch、aidiag側）で変えられます。

## 開発

`uv run pytest` でテストを実行できます。通知ウィンドウ（tkinter）の部分はテストに含まれていません。
