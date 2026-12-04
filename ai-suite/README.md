# ai-suite

AtlasOSで止めたWindowsの機能を、手元のNVIDIA GPUで動かすAIで補う4つのツールと、止めた機能を会話で戻すセットアップアシスタントです。
どれもPC内だけで動き、使っていないときはGPUのメモリを解放します。

| ツール | 補うもの | 止めたもの |
|---|---|---|
| [aisearch](ai-search/README.md) 意味検索 | ファイルの検索 | Windows Search（索引作成） |
| [aidiag](ai-diag/README.md) 診断 | 不具合の原因調べ | 診断ポリシーサービス（DPS、WDI） |
| [aitext](ai-text/README.md) ホットキーのAI | 校正・翻訳、AIチャット（画面・自分のファイルにも質問）、画面の文字の読み取り、クリップボード履歴 | スペルチェック、Copilot、Windows OCR、クリップボード履歴（cbdhsvc） |
| [ainotify](ai-notify/README.md) 通知 | 終了やエラーの知らせ | プッシュ通知サービス（WpnService） |
| [aisetup](ai-setup/README.md) AIセットアップ | Atlasのあとで、止めた機能を会話で戻す | （インストール後の設定） |

## 入れる順番（Atlasより先にAI）

AIは必須です。このビルドのAtlasは、AIで補った機能（検索の索引、通知、クリップボード履歴、トラブルシューティング、Windows自身のAI、文字認識）を止めるので、AIの準備ができていないと入りません。
止めるのは、AIで補った機能だけです。Bluetooth、印刷、共有フォルダ、WSL2などは、Atlasの標準のままです。止める機能を選ぶ画面はありません。

1. Windowsを入れ、NVIDIAのドライバを入れます。`nvidia-smi` が動けば準備完了です。
2. 配布フォルダの `Start-Here.cmd` を、使う人のアカウントで、エクスプローラーからダブルクリックします（「管理者として実行」はしません）。
   ダウンロードしたzipから展開した場合は「発行元を確認できませんでした」と警告が出るので、「実行」を押します。
   ClaudeなどのアプリのMSIX版の中（そのアプリのシェルも）から動かすと、Windowsがファイルをそのアプリ用の場所に分けてしまうので、止まって案内します。
   全部で10〜30分ほどかかります。何も表示されない時間が数分続く手順では、20秒ごとに「まだ作業中です」と出します。画面は閉じずに待ちます。
   `windows\start.ps1` が次を順に進めます。Atlas Managerが動くまで、Windowsは何も変えません。

   - A. このフォルダを `C:\aisuite` にコピーし、`setup.ps1 -Unattended` でAIを入れます（uv、Python、Ollama、モデル2つ）。どこかで失敗したらそこで止まります。もう一度実行すると、済んだところは飛ばします。
     Ollamaは、アプリの窓を閉じ、サインイン時の自動起動（と裏での自動更新）を止めて、サーバーだけを窓なしで動かします（タスク `\aisuite\ollama`。アプリが起動したサーバーも止めて、このタスクで起動し直します）。Ollamaのアプリはスタートメニューから開けます。
   - B. Ollamaとモデルが応答するか確かめ、`%ProgramData%\AtlasAI\ready.json` を書きます。
   - C. Atlas Manager 0.6.2 を、横にある `.atlaspkg` を指定して開きます。`AtlasManager.exe` が横になければGitHubから取得し、SHA-256を確かめます。
     うまくいくと、この黒い画面は自分で閉じます（開いたままだと、Atlas Managerの「準備」でWindows Terminalの更新が失敗するため）。失敗したときは開いたまま止まります。
3. Atlas Managerでインストールします。パッケージは `ready.json` を確かめ、AIが応答しなければ入りません。
   再起動したら完成で、AIのツールはサインイン時に起動します。
   新しいWindowsでは、Atlas Managerの画面は次のように進みます（VMで確認済み）。
   - 準備: Windowsの更新を自分で入れ、必要なら再起動します。再起動のあとAtlas Managerは自分で開き直し、管理者の確認がもう一度出ます。
   - 設定の選択: 「追加オプション」の休止状態のオフ、Edgeの削除、ブラウザーのインストールは、公式のAtlas Managerでは最初は選ばれていません。必要なら自分でチェックします。
   - Windows セキュリティ: Defenderのスイッチ4つ（リアルタイム保護、クラウド提供の保護、サンプルの自動送信、改ざん防止）を一時的にオフにします。
   - インストール: 終わると再起動します。そのあとAtlas Managerが「保護をオンに戻してください」と出すので、Windows セキュリティでオンに戻します。
   - AtlasはTeamsなどのアプリを消します（AtlasOSの標準の動き）。使うものは、あとで入れ直してください。
   - 同じPCにほかのWindowsがあると、Atlasはディスクの掃除を飛ばします（ほかのWindowsのファイルに触らないため）。

`start.ps1` のオプション:
- `-Unattended`: 何も聞きません。
- `-NoAtlas`: 準備だけして、Atlas Managerは開きません。
- `-InstallDir <フォルダ>`: 既定は `C:\aisuite`（空白を含まない場所）。

`setup.ps1` だけを手で実行することもできます（`powershell -ExecutionPolicy Bypass -File windows\setup.ps1`）。
1. GPUとドライバを確認します（`AISUITE_LLM_URL` で別のPCのOllamaを使うときは不要）。
2. uvがなければ入れます。
3. Python 3.12とパッケージを入れます（小さいものだけで、PyTorchは使いません）。
4. Ollamaがなければwinget（だめならollama.comのインストーラー）で入れ、文章のAI（既定 `bonsai-2:27b`、8.3GB）と検索のモデル（`bge-m3`、1.2GB）を取得します。AIのモデルはすべてOllamaで動きます。
5. 検索の設定を作り、表示の言語に訳がなければローカルAIで訳します（下の「言語」）。
6. タスクスケジューラの `\aisuite\` に自動起動を登録し、常駐するもの（Ollamaのサーバーと3つのツール）を起動します。最初の検索の索引も、裏ですぐに作ります。
7. スタートメニューとデスクトップに「AIセットアップ」を作ります（Atlasのあとで機能を変えるとき用）。

オプション: `-Model <名前>`（文章のAI。ユーザー環境変数 `AISUITE_MODEL`）、`-EmbedModel <名前>`、`-Unattended`、`-NoTasks`、`-NoStart`。

## 言語

表示はWindowsの表示言語に合わせます。ソースは英語で、日本語の訳は同梱しています。
ほかの言語は、セットアップのときにローカルAIが一度だけ訳し、`C:\aisuite\lang\` に保存します（`ailang generate`）。訳のないものは英語で出ます。
AIへの指示は英語で書き、返事は表示言語で返すように頼みます。

```powershell
C:\aisuite\.venv\Scripts\python.exe -m ailang show                # 使う言語と探す訳
C:\aisuite\.venv\Scripts\python.exe -m ailang generate --lang fr   # 訳を作る
```

ユーザー環境変数 `AISUITE_LANG`（例: `en`、`fr`、`pt-BR`）で言語を変えられます。

## デスクトップのアイコン

AIが何をするのか分からないと、場所をとるだけのものに見えて消されてしまいます。
そこでセットアップは、AIの機能をアイコンにして、デスクトップとスタートメニューの「AI Workstation」に置きます。
次のサインインのとき（Atlasの再起動のあと）に、「AIでできること」が1回だけ開きます。

| アイコン | 開くもの |
|---|---|
| AIでできること | 機能の一覧と使い方。校正と翻訳は、その場で例文をためせます |
| AIチャット | AIチャット（Ctrl+Alt+C と同じ） |
| 画面の文字 | 5秒数えてから画面を撮り、文字のところを囲みます（Ctrl+Alt+S と同じ） |
| コピー履歴 | 前にコピーしたもの。アイコンから開いたときは、選ぶとコピーします（Ctrl+Alt+V は貼り付け） |
| AIエクスプローラー | フォルダを見ながら、ファイルを意味で探す、要約する、質問する、似たファイルを探す |
| AIエディタ | やりたいことを書くと、AIがPowerShell・バッチ・Pythonのコードを書く。説明、直す、実行、エラーからもう一度直す |
| PCの調子 | `aidiag check --hours 24` |
| AIセットアップ | 止めた機能を、AIと話して戻す |

右クリックのメニューにも入ります: ファイルやフォルダに「AIで要約・質問」（AIエクスプローラーで開いて要約）、
スクリプトやテキスト（.ps1 .bat .cmd .py .txt .md .json など）に「AIエディタで開く」。

コマンドプロンプトとPowerShellでは `ai` が使えます（`C:\aisuite\bin\ai.cmd`。セットアップがユーザーのPATHに足します）。

```
ai このフォルダで大きいファイルを5つ見せて      # AIがコマンドを作り、y と答えると実行
ipconfig | ai このPCのIPアドレスは？            # 出力をAIが読んで答える
```

チャット、画面の文字、コピー履歴は、動いている `\aisuite\text`（ホットキー）の中で開きます。
キーをほかのアプリに取られていても、アイコンからは開けます。
`\aisuite\text` が止まっていたら、アイコンが起動してから開きます。

## 登録されるもの

| タスク | いつ | 何をする |
|---|---|---|
| `\aisuite\ollama` | ログオン時 | Ollamaのサーバー（窓なし、http://127.0.0.1:11434）。別のPCのOllamaを使うときは登録しません |
| `\aisuite\notify` | ログオン時 | 通知サーバー（127.0.0.1:8766）と、GPUの処理終了の見張り |
| `\aisuite\search` | ログオン時 | 検索サーバー（http://127.0.0.1:8765/） |
| `\aisuite\text` | ログオン時 | ホットキー: 校正 Ctrl+Alt+P、翻訳 Ctrl+Alt+T、AIチャット Ctrl+Alt+C、画面の文字 Ctrl+Alt+S、クリップボード履歴 Ctrl+Alt+V（ほかのアプリが使っているキーは飛ばして通知します。変え方は [ai-text](ai-text/README.md)） |
| `\aisuite\index` | 毎日3:00 | 変わったファイルだけ索引を更新 |
| `\aisuite\diag` | 1時間ごと | 直近1時間を診断し、問題があれば通知 |

コンソール画面を出さずに `pythonw` で動きます。出力は `%LOCALAPPDATA%\aisuite\logs\<タスク名>.log` に残ります。

## 管理

```powershell
powershell -File windows\aisuite.ps1 status          # タスク、プロセスとメモリ、接続、読み込み中のモデル
powershell -File windows\aisuite.ps1 restart
powershell -File windows\aisuite.ps1 stop
powershell -File windows\aisuite.ps1 logs -Log search
```

設定を変えたあとは `restart` を実行してください。

## アンインストール

```powershell
powershell -ExecutionPolicy Bypass -File windows\uninstall.ps1               # 止めて、タスクを削除
powershell -ExecutionPolicy Bypass -File windows\uninstall.ps1 -RemoveData   # 索引、履歴、ログ、訳、.venvも削除（確認あり）
```

デスクトップとスタートメニューのアイコン、右クリックのメニュー、PATHの `bin` も削除します。uv、Ollama、モデルは残ります。
Ollamaをまたサインイン時に動かしたいときは、スタートメニューからOllamaのアプリを開きます（アプリが自分でスタートアップに戻ります）。

## メモリ

- **AIのモデルはすべてOllama** が読み込み、使い終わると解放します。PyTorchは入れません。
- **検索のモデル（bge-m3）** は、5分使わないと解放します。
- **索引作り** は、ゲームなどがGPUを使っている間は待ちます。空きVRAMが少ないか、大きくGPUを使うプロセスがあるときです。
- **LLM** はOllamaが読み込みます。使ったあと、診断は30秒、校正・翻訳は2分で解放します（`keep_alive`）。AIセットアップは終わるときにすぐ解放します。
- **常駐する3つ** はモデルを持ちません。Windowsでの実際のメモリ量は `aisuite.ps1 status` で確認できます。
- **実機での測定**（2026-12-04、RTX 5080 16GB、RAM 64GB、Atlasのあと）:
  - `bonsai-2:27b` は全部GPUに載ります（7.5GB）。出力は毎秒約77〜86トークン、プロンプトは毎秒約410〜440トークン。
  - 使い終わるとGPUから外れ、GPUの使用は約0.7〜0.9GBに戻ります。
  - 落ち着いたときのRAMは約6.2GB、プロセスは116（Claudeのアプリ約2.5GBとEdgeが動いている状態。Atlasの前は8.2GB、196）。
  - 常駐のメモリ: ainotify 約41MB、aisearch 約40MB、aitext 約61MB、ollama 約54MB（それぞれ起動用の小さなプロセス 約8MB つき）。

## 開発

```bash
uv sync --all-packages --extra docs
uv run pytest
```

テストはWindows以外でも動きます。モデルの代わりに偽物を使います。表示は日本語（`AISUITE_LANG=ja`、`conftest.py`）で比べます。
各パッケージの `locales/ja.json` は、そのパッケージの全メッセージを持つ必要があります（ほかの言語に訳す元になるため。テストで確かめます）。
WindowsのAPI（ホットキー、クリップボード、tkinterの画面、PowerShellの収集）はテストに含まれていません。
