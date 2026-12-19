# メール送信API

[English](README.md) | 日本語

x-tl-digestがメルマガを送るときに呼ぶ、Google Apps ScriptのWebアプリである。自分のGoogleアカウントにデプロイすると、そのアカウントのGmailからメールを送る。Webアプリはデプロイした人の権限で動くので、x-tl-digestの側はURLとtokenだけを持てばよい。

## ファイル

| パス | 内容 |
|---|---|
| `src/Code.js` | Webアプリの本体 |
| `src/appsscript.json` | マニフェスト。Gmailの権限とWebアプリの公開範囲を決める |
| `test/code.test.mjs` | `doPost`の入力の検査と応答の形を、Apps Scriptの外で確かめるテスト |

## 設定する値

送信元、許可する宛先、tokenはコードに書かず、Script Propertiesに入れる。

| キー | 必須 | 内容 |
|---|---|---|
| `TOKEN` | 必須 | 呼び出しの照合に使うランダムな値。32文字以上にする |
| `ALLOWED_TO` | 必須 | 送ってよい宛先。複数ならカンマで区切る。空のときはどの宛先にも送らない |
| `FROM` | 任意 | 送信元のアドレス。Gmailの設定の「アカウントとインポート」で送信元に追加したアドレスを書く。省くと、デプロイしたアカウントのアドレスから送る。アカウント自身のアドレスから送るときは入れない |
| `SENDER_NAME` | 任意 | 送信者の表示名の既定。リクエストに`name`があればそちらを使う。どちらも無ければGmailのアカウントの名前になる |

tokenは`openssl rand -hex 32`で作る。同じ値を、Script Propertiesの`TOKEN`とx-tl-digestの側の両方に入れる。

## デプロイする

claspを使う方法と、エディタだけを使う方法がある。どちらの方法でも、Script Propertiesの設定と`authorize`の実行はエディタで行う。

### claspを使う

1. <https://script.google.com/home/usersettings>でGoogle Apps Script APIをオンにする。
2. claspを入れ、デプロイするアカウントでログインする。

   ```sh
   npm install -g @google/clasp
   clasp login
   ```

3. このディレクトリでスクリプトを作り、`src/`の2つのファイルを送る。

   ```sh
   cd mail-api
   clasp create --type standalone --title x-tl-digest-mail-api --rootDir src
   clasp push --force
   ```

   `clasp create`が作る`.clasp.json`にはスクリプトIDが入る。gitに入れないよう、`mail-api/.gitignore`で除外してある。`clasp create`が`src/appsscript.json`を書き換えたときは、`git checkout -- src/appsscript.json`で戻してからpushする。`--force`は、手元の`appsscript.json`でApps Scriptの側のマニフェストを上書きする。

4. `clasp open-script`でエディタを開き、下の「Script Propertiesを入れる」と「権限を許可する」を行う。
5. デプロイする。

   ```sh
   clasp deploy --description "x-tl-digest mail API"
   ```

   表示されたデプロイIDから、WebアプリのURLは`https://script.google.com/macros/s/<デプロイ ID>/exec`になる。

### エディタだけを使う

1. <https://script.google.com>で新しいプロジェクトを作る。
2. 左の「プロジェクトの設定」で、`appsscript.json`をエディタに表示するチェックボックスをオンにする。
3. エディタの`appsscript.json`の中身を`src/appsscript.json`で置き換える。最初からある`.gs`のファイルの中身を`src/Code.js`で置き換える。
4. 下の「Script Propertiesを入れる」と「権限を許可する」を行う。
5. 右上の「デプロイ」から新しいデプロイを作る。種類はウェブアプリにする。実行するユーザーは自分、アクセスできるユーザーは全員にする。デプロイ後に表示される、末尾が`/exec`のURLを控える。

### Script Propertiesを入れる

1. エディタの左の「プロジェクトの設定」を開く。
2. 「スクリプト プロパティ」に、上の表のキーと値を1つずつ追加して保存する。

### 権限を許可する

エディタで関数`authorize`を選んで実行する。初回はGmailの権限を求める画面が出るので、許可する。`authorize`は次の3つを確かめ、合わなければ実行ログに理由を出して止まる。

- `TOKEN`が32文字以上で入っている。
- `ALLOWED_TO`が空でない。
- `FROM`を入れたときは、それがこのアカウントの送信元のアドレスにある。

`appsscript.json`の`oauthScopes`を変えたときも、`authorize`を実行し直す。

## x-tl-digestにつなぐ

1. WebアプリのURLとtokenを、x-tl-digestの側に入れる。手順は[READMEの「メールも送るとき」](../README.ja.md#メールも送るとき)にある。
2. `config.toml`の`[mail]`の`to`に、`ALLOWED_TO`に入れたアドレスを書く。このAPIは1回に1件の宛先にしか送らないので、x-tl-digestは`to`の宛先1件ごとにAPIを1回呼ぶ。

## 呼び方

URLにJSONをPOSTする。Apps ScriptはPOSTに302で応えるので、curlではリダイレクトを追う`-L`を付ける。`-X POST`は付けない。付けるとリダイレクト先にもPOSTが送られ、405のHTMLが返る。

```sh
curl -sL "$URL" \
  -H 'Content-Type: application/json' \
  -d "$(jq -n --arg token "$TOKEN" '{token: $token, to: "agent@example.com", subject: "テスト", text: "本文"}')"
```

本文の項目は次のとおりである。

| 項目 | 必須 | 内容 |
|---|---|---|
| `token` | 必須 | Script Propertiesの`TOKEN`と同じ値 |
| `to` | 必須 | 宛先を1件。`ALLOWED_TO`にあるアドレスにだけ送れる |
| `subject` | 必須 | 件名。改行は入れられない。500文字まで |
| `html` | どちらか必須 | HTMLの本文 |
| `text` | どちらか必須 | テキストの本文 |
| `replyTo` | 任意 | 返信先のアドレス |
| `name` | 任意 | 送信者の表示名 |

x-tl-digestは`token`、`to`、`subject`、`html`、`text`を送る。`config.toml`に`[mail] name`があれば`name`も送る。

応答はいつもJSONである。Apps Scriptは失敗のときもHTTP 200を返すので、成否は`ok`で決める。

```json
{"ok": true, "messageId": "<Gmail のメッセージ ID>", "from": "<送信元>"}
{"ok": false, "error": "unauthorized"}
```

## 更新する

コードを変えたら、既存のデプロイを新しい版に差し替える。新しいデプロイを作るとURLが変わり、x-tl-digestに入れたURLも入れ直すことになる。

claspでは、デプロイIDを指定してデプロイする。

```sh
clasp push --force
clasp deploy --deploymentId <デプロイ ID> --description "<変更の内容>"
```

エディタでは、「デプロイ」の「デプロイを管理」で既存のデプロイを編集し、新しいバージョンを選んでデプロイする。

## 安全のための決まり

- Webアプリは誰でも呼べる。送信を止めるのは`TOKEN`と`ALLOWED_TO`の照合だけなので、`TOKEN`を外に出さない。漏れたら作り直し、Script Propertiesとx-tl-digestの側の両方を入れ替える。
- tokenをコードに書かない。コードに書いたままデプロイすると、その版の中身がApps Scriptの版の履歴に残る。
- 送信元は`FROM`かアカウントのアドレスに決まり、リクエストからは変えられない。
- `oauthScopes`は`https://mail.google.com/`だけである。`GmailApp`で送るにはこの権限が要る。この権限はGmailの読み書きをすべて含む。

## テスト

`GmailApp`などを偽物にして、Apps Scriptの外で`doPost`を確かめる。Node.jsの組み込みのテストランナーで動くので、何もインストールしなくてよい。リポジトリの直下で次を実行する。

```sh
node --test mail-api/test/code.test.mjs
```

テストは本物のGmailには何も送らない。実際にデプロイして送れるかは、このテストでは確かめられない。
