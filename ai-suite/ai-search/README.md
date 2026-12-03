# aisearch — GPUで動く意味検索

Windows Search（検索インデックス）を止めた代わりに、Ollamaで動かす埋め込みモデルで
ファイルを「意味」で探すツールです。キーワードが一致しなくても、
「去年のサーバー更新の見積もり」のような文章で探せます。

## メモリの使い方

- モデル（既定は `bge-m3`、約1.2GB）はOllamaが動かします。このツール自身はモデルもPyTorchも持ちません。
- 最後に使ってから `idle_unload_seconds`（既定300秒）経つと、Ollamaがモデルを解放し、サーバーもベクトルを解放します。
- 索引作成は、他のAIの処理がGPUを使っている間は待ちます。空きVRAMが `gpu_min_free_mib` 未満の間、
  または他のプロセスが `gpu_heavy_process_mib` 以上のVRAMを使っている間です。
  ブラウザなどの数百MiBはGPU使用中と数えません。
- ベクトルはfloat16で保存します。1万チャンクで約20MB（bge-m3の1024次元の場合）です。

## 対応ファイル

テキスト、Markdown、ソースコード、CSV、JSON、HTMLなどに対応します。
UTF-8に加えて、日本語Windowsで多いShift_JIS（cp932）も読めます。
PDFとWord（.docx）は `docs` を付けてインストールしたときに読めます。
`node_modules`、`.git`、`AppData` などは対象外です（`exclude_dirs` で変更できます）。

## Windowsでのセットアップ

上のフォルダ（ai-suite）の `windows\setup.ps1` で4つまとめて入れます。手順は [../README.md](../README.md) を見てください。

モデルはセットアップが `ollama pull bge-m3` で取得します。
索引を作るフォルダは `%APPDATA%\aisearch\config.toml` の `roots` で変えます。

## 使い方

```powershell
uv run aisearch serve                      # 検索サーバーを起動（http://127.0.0.1:8765/ に検索ページ）
uv run aisearch search 去年の見積もりの金額   # サーバーが動いていればそれを使い、無ければその場で検索
uv run aisearch index                      # 変わったファイルだけ索引を更新（サーバーがあればサーバー内で）
uv run aisearch status                     # 件数、モデルの読み込み状態
```

自動起動（ログオン時のサーバー、毎日3:00の索引更新）はセットアップがタスクスケジューラに登録します。

## モデルを替える

`config.toml` の `model` をOllamaのモデル名に書き換え、`ollama pull` で取得すると、次の `index` で索引を作り直します。

| モデル | 特徴 |
|---|---|
| `bge-m3`（既定） | 1.2GB。日本語の小さな比較で一番良かった |
| `qwen3-embedding:4b` | 2.5GB。多言語の総合評価（MTEB）は上。日本語は手元で試して決めてください |
| `embeddinggemma-2` | 0.3〜1.3GB。軽い |
| `hash` | ダウンロード不要の動作確認用。意味検索ではない |

Ollamaが別の場所なら `ollama_url` を変えます。

## 注意

- `host` を `0.0.0.0` にすると、LAN内の他の端末から検索ページを開けます。
  ただし、ファイルのパスと本文の一部がLANに見えるようになります。
- 開発用のテストは `uv run pytest` で実行できます。
