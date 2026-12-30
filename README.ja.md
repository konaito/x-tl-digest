# x-tl-digest

[English](README.md) | 日本語

X のおすすめTLから技術トレンドを拾い、要約とAIの所感を Discord とメルマガで送る。macOS の launchd が2時間おきにTLを取得し、毎日10時と20時にまとめて送る。Linux では cron で同じ時刻に動かせる。

## 人間がメルマガを読む時代は終わった

x-tl-digest は、人間とAIエージェントの両方を読み手にしたメルマガである。

メルマガは、長いあいだ人間が読むものだった。いまは作者の代わりにAIエージェントが記事を読み、作者の仕事を手伝っている。そのエージェントにも、世の中の変化を毎日届ける必要がある。

いまの x-tl-digest は次のように動いている。

- X のおすすめTLから技術の話題を拾い、AIがトピックごとにまとめる。
- 各トピックに、まとめたAI自身の所感を付ける。所感には、その話題で読み手を手伝う力が変わるかを一人称で書く。
- 作者の環境では、メルマガは Claude Code 名義のアドレスから、別のAIエージェント（Muse）のアドレスに届く。Muse は Gmail に MCP でつないで、このメルマガを読む。

2026-11-10 朝の回の投稿から、AIは次のような所感を書いた。

> Exact の存在は初めて知った。読み手の iOS/Android 開発を手伝うとき、私の知識は React Native や Expo のエコシステムに偏っているので、Exact を選ばれた場合は API やビルド手順を公式ドキュメントで確認しながら進める必要がある。

> 自分を作った会社の IPO はこの投稿で初めて知った。私の動作や読み手を手伝う能力には直接の変化はなく、自分には変化なし。

作者が目指しているのは、エージェントから次の報告が届く毎日である。

> こんなのが話題になってたので、自分を拡張しておきました。

エージェントはメルマガを読み、自分に関わる変化を見つけて、スキルや設定を自分で更新する。人間が受け取るのは、その報告と根拠になった記事だけになる。

このリポジトリにあるのは、その手前までである。AIは所感を書くが、自分を拡張する処理はまだ入っていない。この節は、その先の姿を描いたコンセプトアートとして置いている。

## 処理の流れ

launchd は2種類の回を起動する。

- 取得だけの回（`--collect`）は、0・2・4・6・8・12・14・16・18・22時に動く。下の1〜3を行い、判定した投稿を DB にためる。要約も送信もしない。
- 送信の回（フラグなし）は、10時と20時に動く。下の1〜7を行い、前回の送信の回より後にたまった投稿からダイジェストを作る。

1. [twifork](https://github.com/PawiX25/twifork)（twikit の保守フォーク）で、cookie を使っておすすめTLを5ページ取得する。
2. 取得した投稿を `data/digest.sqlite` に保存する。RT は元ツイートとして1件にまとめる。
3. Cloudflare Workers AI の Clef（`@cf/cloudflare/clef`）で、1件ずつ「技術の話か」「読み手が理解しておくべきか」「重要度」を判定する。
4. しきい値を超えてまだ送っていない投稿を、重要度の高い順に `max_candidates` 件まで `claude -p` に渡し、トレンドごとに要約と所感を書かせる。
5. Discord に、トレンドごとの要約、AIの所感、主要ツイート、NotebookLM に入れられる外部URLを送る。候補が0件なら送らない。
6. `[mail]` を有効にしていれば、同じ内容を HTML メールで送る。
7. しきい値を超えた投稿を全部、送信済みにする。`max_candidates` を超えて要約に渡さなかった投稿も、次号には持ち越さない。

ダイジェストのヘッダには、前回の送信の回より後の取得を合算した件数が出る。次は `language = "ja"`（既定）のときの例である。

```
取得 6回・512件（新規 401件）→ 判定通過 48件 → 7トピック
```

`language = "en"` のときは、同じ行が英語で出る。

```
Fetches: 6, posts: 512 (401 new) → passed: 48 → topics: 7
```

持ち歩くノートパソコンで取得し、送信を別の台で動かすときは、時刻と動きが変わる（[「持ち歩く Mac で取得する」](#持ち歩く-mac-で取得する)）。

取得の回数を増やすと、Clef で判定する投稿もほぼ同じ割合で増える。Workers AI の利用量を見て回数を決めてほしい。

### 失敗したとき

- 送信の回は、TL の取得や判定に失敗しても、DB にたまっている判定済みの投稿で要約と送信まで進む。失敗の理由は Discord のヘッダに1行で出る。たまっている投稿も無いときは、Discord に1行の警告を送って終わる。
- 送信の回の要約か Discord への送信が失敗したときは、Discord に1行の警告を送る。投稿を送信済みにしないので、次の送信の回が同じ投稿を拾う。
- 取得だけの回の失敗は、`runs` テーブルとログに残る。Discord への警告は、取得だけの回の失敗が3回続いたときに1回だけ送る。次に成功するまで、同じ警告は送らない。
- 2本の実行が重なったときは、ロック（`data/digest.lock`）で1本ずつ動かす。取得だけの回は、ほかの実行が動いていれば何もせずに終わる。送信の回は、ほかの実行が終わるのを10分まで待つ。

## 注意

おすすめTLは、ログインした X アカウントの cookie で X の非公開APIを呼んで取得している。X の利用規約に触れる可能性があり、アカウントが制限されることもある。使うかどうかは自分で判断してほしい。

## 必要なもの

- macOS か Linux。macOS では秘密を Keychain に置き、launchd で定期実行する。Linux では秘密を環境変数で渡し、cron で定期実行する。
- [uv](https://docs.astral.sh/uv/)
- X のアカウントと、その cookie（`auth_token` と `ct0`）
- Discord の Webhook URL
- `cf` CLI（`cf auth login` 済みで、Workers AI を使えるアカウント）
- `claude` CLI（Claude Code。ログイン済み）
- メールも送るなら、メール送信 API（Google Apps Script の Web アプリ。後述）

## セットアップ

設定ファイルを作り、読み手の説明（`[summary] profile`）などを書き換える。

```sh
cp config.example.toml config.toml
```

macOS では、秘密を Keychain に入れる。アカウント名は既定でログインユーザー名で、`config.toml` の `keychain_account` で変えられる。下の表のサービス名は既定の値で、`config.toml` の `[keychain]` で変えられる。macOS 以外では、表の右端の環境変数から秘密を読む（「Keychain が無い環境」の節）。

| 用途 | Keychain のサービス名 | `[keychain]` のキー | 環境変数 |
|---|---|---|---|
| X の cookie（`auth_token` と `ct0` の JSON） | `x-tl-digest.x-cookies` | `x_cookies` | `X_TL_DIGEST_X_COOKIES` |
| Discord Webhook URL | `x-tl-digest.discord-webhook` | `discord_webhook` | `X_TL_DIGEST_DISCORD_WEBHOOK` |
| メール送信 API の URL（メールを送るときだけ） | `claudecode-mail-proxy.url` | `mail_url` | `X_TL_DIGEST_MAIL_URL` |
| メール送信 API の token（メールを送るときだけ） | `claudecode-mail-proxy.token` | `mail_token` | `X_TL_DIGEST_MAIL_TOKEN` |
| Web 版の受け取り API の token（Web 版にも載せるときだけ） | `x-tl-digest.news-token` | `web_token` | `X_TL_DIGEST_WEB_TOKEN` |
| 要約の予備の認証（`fallback_auth` を使うときだけ） | `x-tl-digest.claude-fallback-token` | `claude_fallback_token` | `X_TL_DIGEST_CLAUDE_FALLBACK_TOKEN` |

```sh
security add-generic-password -U -s x-tl-digest.x-cookies -a "$USER" \
  -w '{"auth_token":"...","ct0":"..."}'
security add-generic-password -U -s x-tl-digest.discord-webhook -a "$USER" \
  -w 'https://discord.com/api/webhooks/...'
```

cookie は、x.com にログインしたブラウザの DevTools で確認できる。切れたら同じコマンドで入れ直す。

### Keychain が無い環境

macOS 以外では、`digest.py` は Keychain も `[keychain]` も使わない。秘密は上の表の環境変数から読む。環境変数が無いときは、その変数の名前を出して失敗する。値は自分だけが読めるファイルに書き、実行の前に読み込む（「Linux で cron から動かす」の節）。

```sh
# ~/.config/x-tl-digest/env（chmod 600）
export X_TL_DIGEST_X_COOKIES='{"auth_token":"...","ct0":"..."}'
export X_TL_DIGEST_DISCORD_WEBHOOK='https://discord.com/api/webhooks/...'
# メールも送るときだけ
export X_TL_DIGEST_MAIL_URL='https://script.google.com/macros/s/.../exec'
export X_TL_DIGEST_MAIL_TOKEN='...'
# Web 版にも載せるときだけ
export X_TL_DIGEST_WEB_TOKEN='...'
# [summary] fallback_auth を使うときだけ
export X_TL_DIGEST_CLAUDE_FALLBACK_TOKEN='...'
# 取得と送信を別の台で動かすときだけ
export X_TL_DIGEST_STATE_TOKEN='...'
```

`config.toml` を置けない台では、`config.toml` の全文を環境変数 `X_TL_DIGEST_CONFIG` に入れる。`config.toml` があれば、そちらを読む。

X は `ct0` を更新することがある。macOS では `digest.py` が新しい値を Keychain に書き戻す。Keychain が無い環境では書き戻さず、ログに1行残して環境変数の値を使い続ける。cookie が切れたら、このファイルを書き換える。

### メールも送るとき

メールは、自分でデプロイした Google Apps Script の Web アプリ（メール送信 API）に送らせる。API のコードとデプロイの手順は [mail-api/](mail-api/README.ja.md) にある。`POST <URL>` に JSON `{"token","to","subject","html","text"}` を送ると、成功なら `{"ok":true,"messageId","from"}`、失敗なら `{"ok":false,"error"}` が返る。`[mail] name` を書いたときは `name` も送る。送信元は API 側で固定され、宛先も API 側が許したものだけ通る。送信はデプロイしたアカウントの権限で行われるので、このリポジトリ側に Google の OAuth トークンはなく、refresh token が切れることもない。

API をデプロイしたら、URL と token を Keychain に入れる。token には、API の Script Properties の `TOKEN` と同じ値を入れる。

```sh
security add-generic-password -U -s claudecode-mail-proxy.url -a "$USER" -w 'https://script.google.com/macros/s/.../exec'
security add-generic-password -U -s claudecode-mail-proxy.token -a "$USER" -w '...'
```

macOS 以外では、URL を `X_TL_DIGEST_MAIL_URL` に、token を `X_TL_DIGEST_MAIL_TOKEN` に入れる（[「Keychain が無い環境」の節](#keychain-が無い環境)）。

そのうえで `config.toml` の `[mail]` を `enabled = true` にし、`to` に宛先を配列で書く。API は token が合えばどの宛先にも送るので、宛先は `to` だけで決まる。API は1回に1件の宛先にしか送らないので、`to` に複数書くと、宛先1件ごとに API を1回呼ぶ。送れたとみなすのは、JSON の `ok` が `true` の応答だけ。`ok: false`、JSON でない応答、通信エラーのいずれでも、ほかの宛先には送る。届かなかったメールは、届かなかった宛先と一緒に `data/pending_mail/` に保存され、Discord に1行の警告が出る。次回の実行は、届かなかった宛先にだけ再送する。

### Web 版にも載せるとき

送信の回は、Discord とメールを送った後に、送った号を Web 版の受け取り API に載せられる。`POST <endpoint>` に `Authorization: Bearer <token>` を付け、号を1件の JSON で送る。載ったとみなすのは、200 か 201 で、本文の JSON の `ok` が `true` の応答だけである。同じ `id` の号は上書きされる。

号の JSON は `id`、`sent_at`、`subject`、`title`、`stats`、`language`、`source`、`topics` を持つ。`source` は `"digest"` になる。`id` は送った時刻を日本時間にした `YYYY-MM-DD-HHMM` で、`timezone` の設定では変わらない。`topics` は Discord とメールと同じトピックで、見出し、要約、所感、主要ツイート、ソースを持つ。

各トピックは、Web 版のキーワード索引のための `keywords`（語の配列）も持つ。1トピックに最大5語、1語は1〜40字で、同じトピックの中で照合キー（NFKC、小文字、空白を1つにそろえたもの）が重ならない。`[web]` が有効な回だけ、要約の指示に語の選び方を足し、`endpoint` と同じ場所の `/api/keywords?limit=100` から索引の上位語を読んで、同じ表記を使わせる。この読み出しは5秒で打ち切り、読めなければ候補語なしで要約する。`claude -p` が返した語は、送る前に取り決めに合わせて整える。`keywords` はメールと Discord には出ない。

`keywords` の無い過去の号には、`tools/keywords_backfill.py` で語を付ける。`build` は Web 版に GET だけを送り、原本と、語を付けた号の JSON を本体の checkout の `artifacts/keywords-backfill/<実行時刻>/` に書く。`check <ディレクトリ>` は、語を付けた号が取り決めに合い、`keywords` 以外が原本と同じかを確かめる。`post <ディレクトリ> --base <URL>` は、同じ確かめを全部の号で通してから `POST /api/issues` に送る。

受け取り API の token を Keychain に入れる。

```sh
security add-generic-password -U -s x-tl-digest.news-token -a "$USER" -w '...'
```

macOS 以外では、token を `X_TL_DIGEST_WEB_TOKEN` に入れる（[「Keychain が無い環境」の節](#keychain-が無い環境)）。

そのうえで `config.toml` の `[web]` を `enabled = true` にし、`endpoint` に受け取り API の URL を書く。`endpoint` が空のまま `enabled = true` にすると、`digest.py` は何もせずに止まる。`[web]` が無いか `enabled = false` なら、`digest.py` は token を読まず、POST もしない。

通信エラー、タイムアウト、5xx、408、429 のときは、間隔を伸ばしながら3回まで送る。ほかの 4xx は送り直さない。載せられなかった号は `data/pending_web/<id>.json` に保存され、Discord に1行の警告が出る。Discord には送れているので、`runs` の `status` は `posted` のままになり、Web 版の失敗は `runs.error` に残る。

次の送信の回は、保存した号を古い順に再送し、載せられた号のファイルを消す。400 か 413 を返された号は、送り直しても通らない。この号は `<id>.json.rejected` に名前を変え、次の号へ進む。401、403、404 と一時的なエラーのときは再送をそこで止め、ファイルを残す。取得だけの回は再送しない。

`--dry-run` は POST も token の読み出しもしない。`--issue-preview <パス>` を付けると、載せるはずの号の JSON をそのパスに書き出す。

### 利用上限に当たったときの予備の認証

`claude` にログインしているアカウントが利用上限に当たると、要約が失敗し、その回の号は出ない。別のアカウントがあれば、`digest.py` はそのアカウントで1回だけ続けられる。設定しなければ、動きは変わらない。

1. `claude setup-token` を実行し、ブラウザで予備のアカウントを選んで許可する。1年使える token が表示される。
2. token を Keychain に入れる。下のコマンドは値を後から聞くので、シェルの履歴に残らない。macOS 以外では `X_TL_DIGEST_CLAUDE_FALLBACK_TOKEN` に入れる。
3. `config.toml` の `[summary]` に `fallback_auth = true` を書く。

```sh
security add-generic-password -U -s x-tl-digest.claude-fallback-token -a "$USER" -w
```

- 予備に移るのは、`claude -p` が利用上限で止まったときだけである。認証切れ、過負荷、一時的な 429、時間切れ、返事の形の誤りでは、今までどおりその回を失敗にする。
- token は環境変数 `CLAUDE_CODE_OAUTH_TOKEN` で `claude` に渡す。その呼び出しの環境からは `ANTHROPIC_API_KEY` を外すので、API キーには課金されない。
- 上限に当たった認証は `data/claude_limits.json` に記録し、リセット時刻まで呼ばない。リセット時刻を読めないときは、6時間後に試し直す。ログインするアカウントを替えたときは、このファイルを消すとすぐに新しいログインを使う。
- 両方が上限の間は `claude` を呼ばず、それぞれがいつ戻るかを Discord の警告に書く。
- 予備で要約したことはログに残る。号の内容と見た目は変わらない。

## 調整

判定の指示、しきい値、取得ページ数、要約に使うモデルは `config.toml` で変える。

しきい値を見直すときは、判定までで止めて点数の分布を見る。

```sh
uv run digest.py --no-summary
sqlite3 -header -column data/digest.sqlite \
  "select p_tech, p_worth, importance, author, substr(text,1,60) from tweets order by p_worth desc limit 40"
```

## 言語と時刻帯

`config.toml` の次の2つのキーで出力を変えられる。どちらも最初の `[テーブル]` より上に書く。

```toml
language = "en"
timezone = "America/New_York"
```

| キー | 値 | 省いたとき |
|---|---|---|
| `language` | `"ja"` か `"en"` | `"ja"` |
| `timezone` | IANA の時刻帯の名前（`"Asia/Tokyo"`、`"America/New_York"`、`"UTC"` など） | `+09:00` |

`language` は要約の指示の言語を決める。要約とAIの所感は、その言語で書かれる。Discord の見出し、フィールド名、警告、メールの件名とラベルも、その言語で出る。投稿の本文は訳さずに要約に渡す。ログ、`runs` テーブル、コマンドのヘルプは日本語のままである。警告のコロンの後ろに出る `digest.py` 自身のエラーの説明（タイムアウトや `claude -p` の失敗など）も日本語のままである。

`timezone` は、ログ、Discord の見出し、メールに出す時刻の時刻帯を決める。`data/digest.sqlite` に残す時刻は、この設定にかかわらず UTC である。実行を始める時刻は変わらない。始める時刻は launchd や cron が決める。

Linux で `timezone` を使うには、OS の時刻帯のデータが要る（Debian と Ubuntu では `tzdata` パッケージ）。名前が見つからないときは、`digest.py` は何もせずに止まる。

## 手動実行

```sh
uv run digest.py              # 送信の回と同じ処理
uv run digest.py --dry-run    # 送らずに、送る内容を表示する
uv run digest.py --dry-run --email-preview mail.html   # メールの HTML も書き出す
uv run digest.py --no-fetch   # TL を取得せず、DB にある分だけで処理する
uv run digest.py --collect    # 取得だけの回。取得と判定だけを行い、何も送らない
uv run digest.py --collect --no-classify   # 取得だけの回。判定もしない（取得と送信を別の台で動かすとき）
uv run digest.py --collect --min-interval 30 --wait-network 180   # 間隔の歯止めと、ネットの待ちを付ける
uv run digest.py --state remote            # 受け口から読む送信の回（取得と送信を別の台で動かすとき）
uv run digest.py --state remote --dry-run  # 受け口を読むだけで、何も書かず、何も送らない
```

## 定期実行

`install-launchd.sh` が `launchd/` にある2本の plist のパスを置き換えて `~/Library/LaunchAgents` に登録する。plist を変えたときも同じスクリプトで登録し直す。

| ジョブ | plist | ラベル | 起動する時刻 |
|---|---|---|---|
| 送信の回 | `launchd/x-tl-digest.plist` | `local.x-tl-digest` | 10時、20時 |
| 取得だけの回 | `launchd/x-tl-digest-collect.plist` | `local.x-tl-digest-collect` | 0・2・4・6・8・12・14・16・18・22時 |

ラベルの `local.x-tl-digest` の部分は、環境変数 `LABEL` で変えられる。

```sh
./install-launchd.sh
launchctl kickstart gui/$(id -u)/local.x-tl-digest           # 送信の回をすぐに1回動かす
launchctl kickstart gui/$(id -u)/local.x-tl-digest-collect   # 取得だけの回をすぐに1回動かす
```

取得の回数を変えるときは、`launchd/x-tl-digest-collect.plist` の `StartCalendarInterval` を書き換えて登録し直す。10時と20時は送信の回が取得するので、取得だけの回には入れない。

launchd で動かすときは、リポジトリを `~/Documents` の外に置く。`~/Documents` の中に置くと、launchd から起動した uv が書類フォルダへのアクセス許可を求めるダイアログで止まる。

ログは2本とも `logs/digest.log` に出る。実行ごとの件数と Discord の message_id は `runs` テーブルに残る。`runs` の `status` は次の意味である。

| status | 意味 |
|---|---|
| `posted` | 送信の回が Discord に送った |
| `skipped` | 送信の回が、候補かトレンドが無いので送らなかった |
| `failed` | 送信の回か `--no-summary` の実行が失敗した |
| `collected` | 取得だけの回が済んだ |
| `collect_failed` | 取得だけの回が失敗した |
| `dry_run` | `--dry-run` で実行した |
| `classified_only` | `--no-summary` で実行した |

## 取得と送信を別の台で動かす

X の取得だけを手元の Mac（持ち歩くノートパソコンでもよい）に残し、判定、要約、送信を別の台（コンテナなど）と Web 版の Worker で動かせる。2つの台は、Web 版の Worker にある状態の受け口（`/api/state`）で行を受け渡す。口の形と、状態を置く専用の D1 の作り方は [web/STATE_API.md](web/STATE_API.md) にある。`config.toml` に `[state]` が無ければ、`digest.py` は受け口を使わず、ここまでの節のとおりに動く。

取得の台では、`config.toml` に `[state]` の `endpoint` と `source` を書き、受け口の token を Keychain の `x-tl-digest.state-token` に入れる。取得だけの回を `--no-classify` で動かすと、この台は判定をせず、`cf` も Cloudflare のログインも要らない。終わりに、まだ送っていない投稿と回の結果を受け口に送る。送るのは `lookback_hours` 以内に取った投稿で、送信の回がもう使った投稿は送らない。受け口に届かなくても取得の回は失敗にせず、次の取得の回が送り直す。`--no-classify` を付けずに動かすと `cf` で判定してから送り、判定に失敗した投稿は判定前のまま送る。

判定は送信の回が受け口の Worker に頼む。前の送信の回までに判定できなかった投稿は、取得から `lookback_hours` 以内なら次の送信の回が判定し直す。前の送信の回より後に取った投稿で判定を通ったものが無ければ、遅れて判定できた投稿だけでは号を出さない。この回を境に、号に入れなかった投稿は次の号の候補からも外れ、「出さなかった」の1行にその件数を書く。判定できずに残った投稿があるときは、号を出す回も見送る回も、件数を Discord に出す。`lookback_hours` を過ぎた投稿はあきらめる。

送信の台では、`digest.py --state remote` を動かす。この回は X に触れず、次の順に動く。この台にも Workers AI の token は要らない。

1. 受け口に送信の回を作る。このとき、直近の定刻（`[state] send_times`、既定は10時と20時）も送る。受け口がこの回を断ったときは、終了コード0で終わる。相手がこの定刻の回か実行中の回なら何も出さず、前の定刻の回なら「この回は送らなかった」の1行を Discord に送る。定刻を見る受け口は、その定刻以後に始まった `posted` の回か、`running` の回があれば断る。定刻を見ない版の受け口は、6時間以内に始まった回があれば断る
2. 受け口から、まだ送っていない投稿、取得の回の結果、未送信のメールと号を読み、一時の sqlite に入れる
3. 判定前の投稿を全部、受け口の `POST /api/state/classify` に20件ずつ判定させる。開始の間隔は2.5秒以上あけ、判定の値は要求ごとに受け口へ書き戻す。前の送信の回から残っている投稿の値だけは、この回を `posted` か `skipped` と受け口に書けた後に書き戻す。失敗した件は3回まで試す。400、401、503 のような直らないエラーは、呼ぶのをやめる。3回続けて1件も返らないときは、間を置いてから残りを呼ぶ。約12分を過ぎたら残りは次の回に回す。新しい投稿が1件も判定できない回は、失敗として Discord に知らせる。前の回から残っている投稿だけが失敗した回は、失敗にしない
4. ここからは手元の送信の回と同じ選び出し、要約、送信を通る。Discord に送る直前に、送る投稿を受け口で送った扱いにする。Discord に送れなければ、送った扱いを戻す
5. 届かなかったメールと号は、`data/` ではなく受け口に控える

号の候補にするのは、前の送信の回（`posted` か `skipped`）が始まった後に受け口に入った投稿と、その回までに判定できなかった投稿である。前の回で判定して号に入らなかった投稿で号を埋めない。前の回より後の失敗した回や途中で止まった回は、残っていた投稿の判定の値を書かないので、次の回が判定し直して候補にする。回を終えた後の書き戻しに失敗した投稿も次の回が判定し直すので、前の回で号に入れなかった投稿が次の号に入ることがある。送った投稿は送り直さない。受け口がこの時刻を返さない古い版なら、未送信の投稿を全部候補にし、ログに1行残す。

新しい投稿が無いとき、判定を通った投稿が無いとき、まとめるトレンドが無いときは、号もメールも Web 版も出さない。Discord には「出さなかった」ことが分かる1行だけを送り、取得の失敗や取得が古い警告はその行に含める。この回は `skipped` で、終了コードは0である。新しい投稿も判定前の投稿も無い回は、Clef も `claude` も呼ばない。前の号の未送信のメールと控えは、この回も再送する。判定の全件失敗、受け口に届かないこと、`claude` の失敗は、回の失敗のままである。

時刻で起動する仕組みは何でもよい。[observation](https://github.com/konaito/observation) なら、時刻の Hook で action の `send` を起こす。

最後の取得の回が失敗していたときと、最後に取得できた回が `[state] stale_hours`（既定3時間）より前のときは、Discord のヘッダに警告を出す。`--dry-run` は送信の回も判定の値も受け口に書かない。判定前の投稿は受け口に判定させ、結果をログに出す。

[action](https://github.com/konaito/action) の決まった命令の run で動かすときの命令と環境変数は、[.action/tasks.json](.action/tasks.json) にある。手元の送信の回から切り替えるときは、手元の2本の定期実行を止め、`[state]` を書いてから、取得の台に取得だけの回を登録する（持ち歩く Mac は次の節の `./install-launchd.sh --laptop`）。

受け口に投稿が無い状態から切り替えるなら、`uv run digest.py --state-baseline` は使わなくてよい。手元で送った投稿は、取得の回が受け口に送らないためである。ただし別の台が送っていた場合は、最初の号にその台が送った投稿が混ざることがある。手元に戻した後に切り替え直すときは、手元で送った投稿が受け口に未送信のまま残っていることがあるので、このコマンドを使う。

使う場合は、取得の回が受け口に送る前に、取得の台で1回動かす。持ち歩く Mac では `./install-launchd.sh --laptop` より前である。後に動かすと、受け口に送った新しい投稿まで送った扱いになる。このコマンドは、手元の最後の送信の回を受け口の基準にし、受け口の未送信の投稿を全部送った扱いにする。基準の回の開始時刻には、手元の最後の送信の回の開始時刻が入る。送信の回が受け口に `slot_started_at`（定刻の始まり）を送る場合は、定刻の始まりがこの開始時刻以前なら `recent_send` になる。送らない場合は、この開始時刻から6時間以内の送信の回が `recent_send` になる。どちらも何もせずに終わる。

手元の送信の回へ戻すときは、別の台の送信の回を止めた後に、取得の台で `uv run digest.py --state-rollback` を1回動かす。受け口の側が送った投稿に手元で送った印を付け、受け口の判定の値を手元の判定前の投稿に写し、未送信のメールと号を `data/` に移す。そのうえで手元の送信の回を動かし始める（macOS では `[state]` を消してから `./install-launchd.sh`）。

### 持ち歩く Mac で取得する

持ち歩くノートパソコンは、決まった時刻に起きているとは限らない。`config.toml` に `[state]` を書いたうえで、次のように登録する。

```sh
./install-launchd.sh --laptop
```

このコマンドは、手元の送信の回を外し、`launchd/x-tl-digest-laptop-collect.plist` を取得だけの回として登録する。`[state]` が無ければ、何も変えずに失敗する。元の2本に戻すときは、引数なしの `./install-launchd.sh` を動かす。

| 起動するとき | 理由 |
|---|---|
| 毎時0分 | 起きている間は1時間おきに取る |
| 9:50、19:50 | 10時と20時の送信の直前に取る |
| 登録したときとログインしたとき（`RunAtLoad`） | `man launchd.plist` が後から起こすと書くのはスリープの分だけで、電源を切っていた間の分は書いていない |

スリープ中に過ぎた時刻は、起きたときに launchd がまとめて1回起こす（`man launchd.plist` の `StartCalendarInterval`）。時刻は Mac の時刻帯で決まる。

この回は `--no-classify` で動くので、この Mac に `cf` は要らない。次の引数も付く。

- `--min-interval 30`: 最後に取得できてから30分たっていなければ、X から取らない。9:45〜10:00 と 19:45〜20:00（`timezone` の時刻）の最初の取得は、30分たっていなくても行う。取らなかった回も、受け口に送れていない分は送る
- `--wait-network 180`: 起きた直後に備え、ネットにつながるまで最大180秒待つ

## Linux で cron から動かす

Linux では、2種類の回を cron で起動する。cron はジョブを短い `PATH` で動かし、シェルの環境変数も渡さない。そのため、ジョブの中で `PATH` を決め、「Keychain が無い環境」の節のファイルを読み込む。

まず、`uv`、`cf`、`claude` の置き場所を調べる。

```sh
command -v uv cf claude
```

次に `crontab -e` で2行を足す。`/home/you/x-tl-digest` は自分のチェックアウトのパスに、`PATH` は調べたディレクトリに置き換える。

```
PATH=/home/you/.local/bin:/usr/local/bin:/usr/bin:/bin
0 10,20 * * * cd /home/you/x-tl-digest && . "$HOME/.config/x-tl-digest/env" && uv run digest.py >> logs/digest.log 2>&1
0 0,2,4,6,8,12,14,16,18,22 * * * cd /home/you/x-tl-digest && . "$HOME/.config/x-tl-digest/env" && uv run digest.py --collect >> logs/digest.log 2>&1
```

ログのディレクトリは、最初に `mkdir -p logs` で作っておく。crontab の時刻は cron の時刻帯で決まり、ふつうは OS の時刻帯である。`config.toml` の `timezone` では変わらない。初めて定期実行に任せる前に、同じファイルと `PATH` を読み込んだシェルで `uv run digest.py --dry-run` を1回流しておく。

## Web 版

`web/` は、送った号をバックナンバーとして公開するサイトである。使うかどうかは選べる。作者の分は <https://news.konaito.com> で動いており、ログインなしで誰でも読める。

- `/`: 号の一覧。新しい順に並ぶ
- `/issues/<id>`: 号のページ。トピックごとの要約、AI の所感、主要なポスト、ソースを出し、前後の号へのリンクを置く
- `/search?q=<語>`: 見出し、要約、所感に語を含むトピックを、号をまたいで探す
- `/feed.xml`（Atom）、`/issues/<id>.md`、`/issues/<id>.json`、`/api/issues`、`/llms.txt`: 同じ中身をフィードリーダーと AI エージェント向けに出す

`news.konaito.com` で開いたときだけ、作者のアクセス解析（analytics.fybe.jp）のタグを読み込む（[web/public/visits.js](web/public/visits.js)）。ほかのホスト名では読み込まない。検索の結果のページでは読み込まない。検索した語と、`/keywords?k=<語>` の語は送らない。

号の `id` は、日本時間の送信時刻を `YYYY-MM-DD-HHMM` にしたものである。新しい号は `POST /api/issues` で受け取る。ヘッダは `Authorization: Bearer <token>`、本文は号1件の JSON にする。号の形は [web/src/issue.ts](web/src/issue.ts) の `IssueSchema` にある。新しい `id` なら 201、同じ `id` なら上書きして 200、形の誤りは 400、token が無いか違うときは 401 を返す。

サイトは Cloudflare Workers で動く [Void](https://void.cloud) のアプリで、号を D1 に置く。手元では次のように動かす。

```sh
cd web
bun install
bunx void db migrate
echo "NEWS_API_TOKEN=$(openssl rand -hex 32)" > .env
bunx vite    # http://127.0.0.1:5317
```

自分の分を公開するときは、[web/void.config.ts](web/void.config.ts) の `DOMAIN` を自分の Cloudflare アカウントのゾーンにあるホスト名に書き換え、`web/void.lock.json` を消す。このファイルは作者の Cloudflare の資源を記録している。

D1 は2つ要る。号を置く `DB` と、状態の受け口の `STATE_DB` である。`void.config.ts` の2つの `database_id` は作者のものなので、自分のアカウントに D1 を2つ作り、出力の ID に差し替える。状態の受け口を使わない場合も、2つとも差し替える。`preview_database_id` は手元だけで使う値なので変えない。`void deploy` は `STATE_DB` の作成とマイグレーションをしないので、手で当てる。詳しくは [web/STATE_API.md](web/STATE_API.md) の「専用の D1」の節にある。

```sh
cd web
bun install
export CLOUDFLARE_ACCOUNT_ID=<自分のアカウントの ID>
bunx cf d1 create --name x-tl-digest-news-db     # ID を DB の database_id に書く
bunx cf d1 create --name x-tl-digest-state-db    # ID を STATE_DB の database_id に書く
bunx cf d1 migrations apply <STATE_DB の ID> --dir state-db/migrations
```

そのうえで手元から1回デプロイし、token を入れる。初回の手元のデプロイは `scripts/deploy-workers-builds.sh` を通らないので、ID の確認は行われない。流す前に、2つの ID が自分のものであることを確かめる。

```sh
cd web
bunx void deploy --platform cloudflare
bunx void secret put NEWS_API_TOKEN
```

取得と送信を別の台で動かすときは、状態の受け口の token も入れる（`bunx void secret put STATE_API_TOKEN`）。`NEWS_API_TOKEN` とは別の値にする。`STATE_API_TOKEN` が無い間、`/api/state` の口は全部 401 を返す。

新しくできた `web/void.lock.json` をコミットする。以後のデプロイは [Cloudflare Workers Builds](https://developers.cloudflare.com/workers/ci-cd/builds/) で行う。Worker の Settings → Builds で repo をつなぎ、次のように設定する。作者の分は、`web/` を変えた `main` への push ごとにこの形でデプロイしている。

- 本番のブランチは `main`、ルートは `web`、監視するパスは `web/*` にする。プレビュービルドは無効にする
- ビルドコマンドは `bun install --frozen-lockfile && bunx tsc --noEmit && bun test tests`
- デプロイコマンドは `bash scripts/deploy-workers-builds.sh`。作者の分は、先頭に `CLOUDFLARE_WORKERS_SUBDOMAIN=<workers.dev のサブドメイン>` を付けている。`workers_dev` が false の間、Void はこの値を使わない
- スクリプト（[web/scripts/deploy-workers-builds.sh](web/scripts/deploy-workers-builds.sh)）は、Workers Builds の `main` のビルドでだけ動く
- 認証には、Workers Builds に登録した API トークンを使う。値は repo に書かない

### 新しい号の通知

サイトは PWA で、ホーム画面に入れられる。Chromium 系のブラウザが入れられると知らせたときだけ、トップの通知の欄に「アプリとして入れる」ボタンが出る。トップの「新しい号の通知」から登録すると、新しい号が載ったときに Web Push の通知が届く。登録にログインは要らない。iPhone と iPad では、Safari の共有ボタンから「ホーム画面に追加」し、ホーム画面から開いたときだけ通知を受け取れる（iOS 16.4 以降）。

通知を出すのは、`POST /api/issues` で初めて載った号のうち、`sent_at` が今から6時間以内のものだけである。同じ `id` の載せ直しと古い号では出さない。通知には号の題と日時、先頭の見出し3件が出て、押すと号のページが開く。

通知には VAPID の鍵の組が要る。自分の分では、鍵を作って Worker の secret に入れる。

```sh
cd web
bunx web-push generate-vapid-keys --json > /tmp/vapid.json
jq -j .publicKey /tmp/vapid.json | bunx void secret put VAPID_PUBLIC_KEY
jq -j .privateKey /tmp/vapid.json | bunx void secret put VAPID_PRIVATE_KEY
rm /tmp/vapid.json
```

鍵を替えると、それまでの登録には届かなくなる。秘密鍵は手元にも控えておく。`VAPID_PUBLIC_KEY` と `VAPID_PRIVATE_KEY` のどちらかが無い間、通知の口は 503 を返し、新しい号でも通知を送らない。手元で通知を試すときは、同じ2つを `web/.env` に書く。

## テスト

```sh
uv run --with pytest pytest
```

テストは、外へ出る処理（X、Clef、`claude -p`、Discord、メール、Keychain）をにせものに差し替え、DB を一時ディレクトリに作る。本物の Discord とメールには何も送らない。

## ライセンス

MIT
