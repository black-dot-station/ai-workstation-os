# aidiag — 削ったWindowsの不具合診断

止めたトラブルシューティングツールの代わりです。
「おかしくなったのは、どの変更のせいか」を、イベントログとサービスの状態から探します。

1. **ルール**（LLM不要・一瞬）：確実に分かることを先に検出します。
   - 無効にしたサービスに依存しているせいで起動できないサービス
   - サービスの起動失敗（イベントID 7000、7001、7023など）と、その原因になった無効化
   - ユーザーごとのサービス（`CDPUserSvc_3b2c1` など）は、無効にした元のテンプレートまでたどります
   - GPUドライバのタイムアウトによるリセット（TDR、`nvlddmkm`）と、`TdrDelay` の設定
   - ハードウェアエラー（WHEA）、予期しないシャットダウン、ディスクのエラー：設定の変更とは無関係だと切り分けます
   - アプリのクラッシュ（アプリ名と原因モジュールごとに集計）
   - Atlasの切り替えでオフになっている機能と、戻すためのランチャー
2. **ローカルLLM**（`ask` のときだけ）：ルールの結果、Windows既定から変えたサービスの一覧（`winServices.reg` と比較）、
   ルールで説明できないエラーをまとめてLLMに渡します。症状の説明から原因と対処を答えさせます。
   Ollamaは回答の30秒後にモデルを解放します（`keep_alive`）。

戻し方のコマンドは、Atlasがインストール前に保存したWindows既定値（`C:\Windows\AtlasModules\Other\winServices.reg`）を使います。
表示するだけで、自動では実行しません。

## セットアップ（Windows）

上のフォルダ（ai-suite）の `windows\setup.ps1` で4つまとめて入れます。手順は [../README.md](../README.md) を見てください。

モデルは、スイート共通の環境変数 `AISUITE_MODEL`（セットアップが設定）を使います。診断だけ変えるときは `--model` か `AIDIAG_MODEL` です。llama.cpp serverやLM Studioなど、OpenAI互換のサーバーを使うときは `--api openai --url http://127.0.0.1:8080` を付けます。

## 使い方

管理者のターミナルで実行すると、ハイパーバイザーの設定まで読めます。

```powershell
uv run aidiag check                 # ルールだけ。直近24時間
uv run aidiag check -v --hours 72   # 参考情報と、変更したサービスの一覧も表示
uv run aidiag ask 通知が来なくなった    # ルールに加えて、LLMに原因を聞く
uv run aidiag ask --show-prompt 画面が固まる   # LLMに渡す内容を確認するだけ
uv run aidiag collect -o snap.json  # 状態をJSONに保存（別のPCで --snapshot snap.json として調べられます）
```

`check` は、エラーが見つかると終了コード1を返します。タスクスケジューラで定期的に実行して監視するのにも使えます。
`--notify` を付けると、エラーがあったときにainotifyで画面右下に知らせます。

## 開発

`uv run pytest` でテストを実行できます。Windows以外では、保存したスナップショットを使ってテストします。
