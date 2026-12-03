# aisetup（AIセットアップ）

このビルドのAtlasOSが止める機能のうち、必要なものだけを会話で残す・戻すためのツールです。2つの場面で使います。

1. **Atlasの前（`aisetup plan`）**: `Start-Here.cmd` がAIを入れたあとに開きます。使い方を話すと、AIが残す機能を選びます。
   Windowsは何も変えず、結果を `%ProgramData%\AtlasAI\plan.json` に保存します。Atlasのパッケージはインストールの最後にこれを読み、選んだ機能を元に戻すので、再起動したら完成です。
2. **Atlasのあと（`aisetup`）**: 「Bluetoothのイヤホンを使いたい」「プリンターで印刷したい」のように話しかけると、ローカルのLLMが操作を選びます。
   選ばれた操作は、一つずつ確認してから実行します。

表示はWindowsの表示言語に合わせ、AIも同じ言語で答えます。

## Atlasの前の相談（aisetup plan）

```powershell
C:\aisuite\.venv\Scripts\aisetup.exe plan                       # AIと相談して決める
C:\aisuite\.venv\Scripts\aisetup.exe plan --list                # 選べる機能の一覧
C:\aisuite\.venv\Scripts\aisetup.exe plan --keep bluetooth,printing   # 相談せずに決める
```

相談の画面では `/list`（一覧）、`/keep <id>`、`/drop <id>`、`/done`（保存）が使えます。保存する前に、残すものを見せて確認します。
選べるのは、このビルドが止めるもの（Atlasの切り替え7個、サービス28個（RetailDemo以外）、Windowsの追加機能、Recall、ハイパーバイザー）だけです。
パッケージの側も、自分が止めるもの以外は読み飛ばすので、plan.jsonで別のものを止めたり入れたりはできません。
AIが応答しないときは保存せずに終わり（終了コード2）、Atlasは入りません。

## 何ができるか

AIが選べるのは、次の一覧にある操作だけです。コマンドはAIの文章からは作らず、一覧の決まった形で実行します。

- **Atlasの切り替え**: `%WINDIR%\AtlasDesktop` にあるAtlas自身のランチャー（約170個）を起動時に読み取ります。Bluetooth、印刷、ファイル共有、Windows Updateなどです。管理者権限はAtlasが必要なときに確認します。
- **この構成で止めたサービス**: 通知、クリップボード履歴、Xbox、スマートカードなど29個です。Windowsの既定の開始方法に戻します（Atlasのバックアップ `winServices.reg` の値を使います）。UACで確認し、再起動で有効になります。
- **ハイパーバイザー**: WSL2、Docker、Windowsサンドボックスを使うときに戻します。
- **AIスイートの設定**: 意味検索のフォルダ、索引作り、LLMの変更、再起動。
- **診断**: aidiagで直近24時間を調べ、結果をAIが読んで説明します。これだけは確認なしで実行します（何も変えません）。

セキュリティや起動に関わる操作（Defender、VBS、脆弱性対策、起動設定、セーフモード）には注意書きが出ます。

## Atlasのあと：開き方

スタートメニューかデスクトップの「AIセットアップ」で開けます。
Windowsのコンソール画面で動きます。

```powershell
uv run aisetup                 # ふつうに開く
uv run aisetup --dry-run       # 確認まで進むが、何も変えない
uv run aisetup --no-ai         # LLMなし。/list と /run だけで操作する
```

画面の中のコマンドです。

```
/list bluetooth       操作を探す
/run a128             AIを通さずに実行（確認あり）
/state                今の状態
/quit                 終わる
```

## 使うLLM

1. **Ollama**（既定）: スイート共通の環境変数 `AISUITE_MODEL`（setupの `-Model`）のモデルを使います。このツールだけ変えるときは `--model` か `AISETUP_MODEL` です。
   終わるときにモデルをGPUから外します。
2. **Strata**: Ollamaが見つからなければ、Strataの既定のアドレス（`http://127.0.0.1:8080`）を試します。
   別の場所なら `--api openai --url http://127.0.0.1:8080` を付けます。llama.cpp serverやLM Studioも同じ指定で使えます。
   OllamaではないのでaisetupからはモデルをGPUから外せません。Strataの側で止めてください。

操作の一覧をまるごと渡すので、プロンプトは約12,000文字です。Ollamaには `num_ctx` 16384で頼みます。

## 制限

- Windowsでの実際の動作は、まだ試していません。テストはLinuxで、偽のLLMと偽のAtlasフォルダ、またはAtlasのソースにあるランチャーを使っています。
- 7Bのモデルは、選ぶidを間違えることがあります。実行前の確認画面で、何をするかを必ず読んでください。
