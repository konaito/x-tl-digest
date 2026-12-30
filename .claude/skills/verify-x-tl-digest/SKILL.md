---
name: verify-x-tl-digest
description: x-tl-digest（X のおすすめTLから技術トレンドを要約して Discord とメールに送る CLI と、送った号を載せる Web 版 news.konaito.com、取得と送信を別の台で動かすための状態の受け口）を確かめる。CLI は送信の回を使い捨てのディレクトリで --dry-run --no-fetch で動かし、Discord の payload、メールの HTML、Web版に載せる号の JSON、DB の状態を証拠に残す。Web 版は web/ の使い捨ての写しを手元の D1 と vite で起動して作り物の号を POST し、本番は読むだけで、各画面と出口の状態コード、content-type、data 属性、スクショを証拠に残す。PWA（manifest、アイコン、service worker）と Web Push の通知も見る。通知は手元の受け口で受けて復号する。digest.py の出力（言語、時刻帯、見出し、メール、Web版の号）、config.toml の読み方、秘密の読み出し、web/ の画面、出口、受け取りの API、PWA と通知を変えたときに使う。本物の Discord、メール、push のサービスには送らず、本番の Web 版には書き込まず、X、Clef、Keychain にも届かない。
---

# verify-x-tl-digest

x-tl-digest の利用者が触るのは、CLI の `digest.py` と、送った号を読む Web 版（`web/`、https://news.konaito.com）である。CLI の本物の実行は X から取得し、Clef で判定し、`claude -p` で要約し、Discord とメールに送る。この台本は送信の回を `--dry-run --no-fetch` で動かし、送る直前の中身を確かめる。Web 版は、手元の写し（`web-local`）と本番（`web-prod`）の2つのシナリオで確かめる。

## してはいけないこと

- フラグなしの `uv run digest.py` と `launchctl kickstart` は実行しない。本物の Discord とメールに送る。
- 素の `uv run digest.py --dry-run` も実行しない。送信はしないが、本物の cookie で X を取得し、ct0 を Keychain に書き戻し、Clef を呼ぶ。
- 本体の checkout の `config.toml` と `data/digest.sqlite` を写したり読んだりしない。本番の写しで、公開の repo に入れてはいけない値を含む。
- 本番機に ssh で入らない。
- 本番の Web 版に正しい token で `POST /api/issues` を送らない。号を消す API が無く、作り物が公開ページに残る。Keychain の `x-tl-digest.news-token` も読まない。
- 本番の `POST /api/push/subscriptions` に正しい形の購読を送らない。本番の号が載るたびに、その endpoint へ通知を送ることになる。送ってよいのは本文 `{}` だけである。`DELETE /api/push/subscriptions` は、台本が毎回作る登録の無い endpoint だけに送る。
- 本番の `/api/state` に正しい token で書き込まない。送信の回と投稿と取得の回には消す口が無く、`last_send` と集計の境目に残る。Keychain の `x-tl-digest.state-token` も読まない。
- `web/` の中で `bunx vite` や `bunx void db migrate` を走らせない。5317 の dev サーバーと `web/.void` の手元の D1 は、`web/` を直している人のものである。`void db migrate --remote` と `void deploy` も使わない。
- `agent-browser close --all` と `--cdp 9333` は使わない。台本は実行ごとの新しいセッション名で開き、そのセッションだけを閉じる。

## Launch

### CLI（`ja-old-config`、`en`）

起動するサーバーは無い。`scripts/verify.py run` が1回ごとに次を行う。

1. `tempfile.mkdtemp` で空の使い捨てのディレクトリを作り、検証する checkout の `digest.py` だけを写す。`digest.py` は自分の置き場所を `ROOT` にするので、DB、ロック、未送信メールもこのディレクトリに閉じる。
2. `config.example.toml` から台本用の `config.toml` を作る。`[mail] enabled = true`、宛先は `agent@example.com` にする。
3. 判定済みの投稿4件（`POSTS`）を入れた `data/digest.sqlite` を作る。`--no-fetch` なので X は呼ばない。判定済みなので Clef も呼ばない。
4. `bin/` に `security` と `cf` のにせものを置く。呼ばれたら `forbidden-calls.log` に記録して終了コード1で終わる。`claude` は入力を `prompt.txt` に残してから本物を起動する。`shutil.which` で3つのにせものが PATH の先頭にあることを確かめ、違えば止める。
5. `digest.py --dry-run --no-fetch --email-preview <証拠>/mail.html --issue-preview <証拠>/issue.json` を走らせる。

準備が済んだ合図は、標準出力の `送信の回を始める（--dry-run）` の行である。本物の `claude -p` を呼ぶので、1回に30秒から2分かかる。

### Web 版の手元（`web-local`）

`scripts/verify.py run web-local` は `scripts/verify_web.py` を呼び、1回ごとに次を行う。

1. `tempfile.mkdtemp` で空の使い捨てのディレクトリを作り、`git ls-files -co --exclude-standard -- web` に出るファイルだけを写す。未コミットの変更は入り、`.void`、`.env`、`.void-wrangler.jsonc`、`dist/` などの ignore 済みは入らない。
2. `node_modules` は実ディレクトリにし、元の `web/node_modules` の中身を1件ずつ symlink する。`.vite`、`.vite-temp`、`.cache`、`.mf` は写しの中に別に持つ。
3. 写しの中で `bunx void db migrate` を走らせ、写しの `.void/v3/d1/` に手元の D1 ができたことを確かめる。できなければ FAIL で止める。`CLOUDFLARE_` と `NEWS_` で始まる環境変数は子に渡さない。
4. 通知の受け口 `scripts/push_receiver.ts` を、空いているポートで新しいプロセスグループとして起動する。受け口は写しの `tests/webpush.ts` を import し、実行ごとの VAPID の鍵を作る。`GET /control/health` が返らなければ FAIL で止める。
5. 乱数の token（64文字）、受け口が作った VAPID の鍵、`PUSH_TEST_RECEIVER=http://127.0.0.1:<受け口のポート>/push` を写しの `.env` に書く。空いているポートで `bunx vite --config verify.vite.config.ts --port <p> --strictPort` を新しいプロセスグループで起動する。`verify.vite.config.ts` は `vite.config.ts` に `cacheDir: ".vite-cache"` を足しただけの設定である。
6. 準備が済んだ合図は、`GET /` が 200 を返すことである。90秒待っても返らなければ FAIL で止める。

1回に約15秒かかる（2026-12-19 に1回測った）。通知と PWA の項目を足した後は、`summary.json` の started_at から finished_at まで24秒だった。足す前の同じ checkout では11秒だった（どちらも 2026-12-20 に1回測った）。増えた分の大半は、通知を待つ固定の待ち（合わせて約9秒）と遅い購読の3秒である。

### 状態の受け口（`state-local`）

`scripts/verify.py run state-local` は `scripts/verify_state.py` を呼ぶ。`web-local` と同じ手順で `web/` の写しを手元の D1 と vite で立て、`.env` に `NEWS_API_TOKEN` と `STATE_API_TOKEN` の乱数を書く。digest.py は別の使い捨てのディレクトリに写し、`config.toml` を置かずに `X_TL_DIGEST_CONFIG` で設定を、環境変数で秘密を渡す（`has_keychain` を偽にする）。Discord とメール送信 API は、台本が 127.0.0.1 に立てるにせものに向ける。受け口の endpoint も同じにせものにし、`/api/state/classify` だけに答えて、ほかは写しに中継する。`claude` はいつもにせものである。準備が済んだ合図は `web-local` と同じく `GET /` の 200 である。

`web-local` と `state-local` は同時に流さない。どちらも vite を立て、vite-plugin-cloudflare が inspector に同じ番のポート（9229 から）を取るので、後から立てた方が `EADDRINUSE` で立たない（`server.log` に出る）。CLI の `ja-old-config` と `en` は、どれと同時に流してもよい。

### Web 版の本番（`web-prod`）

起動するものは無い。https://news.konaito.com に GET を送る。ほかに送るのは、token なしと違う token の `POST /api/issues` と、`POST /api/push/subscriptions` である。どれも本文は `{}` にする。`DELETE /api/push/subscriptions` は、登録の無い endpoint で1回送る。1回に約15秒かかる（2026-12-19 に1回測った）。通知の版が本番に出る前は、service worker の登録を20秒待って諦めるので、2026-12-20 の1回は35秒だった。

## Doctor

```sh
uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py doctor
```

検証する checkout、コミット、本体の checkout、証拠の置き場、`import digest` の可否、`claude` のパスと版を出す。Web 版のために、`bunx` と `agent-browser` のパス、`agent-browser` の版、`web/node_modules` の有無も出す。Web 版の行は表示だけで、終了コードには入らない。`web/node_modules` が無いときは、`web-local` が始まる前に止まる。`artifacts/ is gitignored in the main checkout: False` は、`.gitignore` に `artifacts/` を足した変更が本体の checkout の main にまだ入っていないことを示す。この場合も証拠は置けるが、本体の checkout の `git status` に出る。

## Drive

検証する checkout（worktree でもよい）の根で実行する。

```sh
uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run ja-old-config
uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run en
```

- `ja-old-config`: `language`、`timezone`、`[keychain]`、`[web]` を抜いた config（変更前のキーだけ）で動かす。日本語、+09:00 で出ることと、Web版の号を作らないことを見る。
- `en`: `language = "en"`、`timezone = "America/New_York"`、存在しない Keychain の名前で動かす。`[web]` を有効にし、`endpoint` は閉じたポート（`http://127.0.0.1:9/api/issues`）にする。英語と NY の時刻で出ることと、Web版の号の `id` が日本時間になることを見る。
- `--fake-claude` を付けると、`claude` も決まった答えを返すにせものになる。要約の言語の項目は意味を失うが、`claude` の利用枠を使わない。

終了コードは、判定（`ja-old-config` は11項目、`en` は15項目、`en --fake-claude` は14項目）が全部 PASS なら0、1つでも FAIL なら1である。

```sh
uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run web-local
uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run web-prod
```

- `web-local`: 空の D1 でトップ、`/archive`、`/keywords`、`/api/keywords` を見る。作り物の号3件（日本語2件、英語1件。同じ日に2件、別の日に1件。トピックの語つき）を POST し、401、400、201、200（上書き）を見る。そのあとトップ（当日の号と語の欄）、`/archive`、号のページ、出口、前後リンクの向き、検索のヒット、feed の XML、llms.txt、一覧の API、キーワード索引、語ごとのページ、`/api/keywords` を見て、幅390と1280でスクショを撮る。38件を足して41号にし、`/archive` のページ送り、feed の20件、`/?before=` の 301、語の欄と top-keywords、`/api/keywords` の limit を見る。続けて、最新の号と同じ日の号を1件送り、トップの先頭に同じ日の2号が新しい順に出て、全トピックの要約が全文で出ることを見る。最後に、捨てる語と落とす投稿の画像を含む号を送り、整えて受け取ることを見る。通知と PWA の項目は次のとおりである。号を送る前に、通知の口（`/api/push/key` と `/api/push/subscriptions`）の 200、201、400、413 を見て、受け口に購読5件を登録する。トップの head と通知の欄、manifest、アイコン、`/sw.js` を見て、headless のブラウザで service worker の登録、CDP の `Page.getInstallabilityErrors`、「アプリとして入れる」ボタンを見る。いちばん最後に `sent_at` が今の号を送り、受け口に届いた通知を復号して数える。約590項目ある（2026-12-20 に591項目だった。うち通知と PWA は69項目。投稿の画像の項目を足して592項目になった。当日の号の項目を足して658項目になった。インストールの判定、入れるボタン、アイコンの中身の項目を足して672項目になった。どれも 2026-12-20 に1回流した数）。
- `web-prod`: 最新の号と1つ前の号について、号のページを `.json` と突き合わせ、トップの当日の号と、その要約の全文と、語の欄（新しい120号の `.json` と突き合わせる）、`/archive` とページ送り、`/?before=` の 301、`/keywords`、`/api/keywords?limit=5`、各画面と出口の状態コードと content-type、data 属性、検索、404、token なしと違う token の 401 を見る。幅390と1280でスクショを撮る。2026-12-20 のデプロイ前の本番では173項目だった。トップに section が無かったため、号ごとの項目が出ていない。キーワードの版のデプロイ後は192項目だった（2026-12-20 に1回測った）。本番の号の数でも項目の数が少し変わる。本番が新しい構造にデプロイされる前は、新しい項目が FAIL になる。PWA と通知の項目（manifest、アイコン、`/sw.js`、head の manifest の link、通知の欄、service worker の登録、`/api/push/key` の 200 か 503、`{}` の購読の 400 か 503、登録の無い endpoint の解除の 200 と `deleted: false`）も、通知の版が本番に出る前は FAIL になる。通知の版が本番に出る前の 2026-12-20 の本番では212項目だった。既存の192項目は全部 PASS し、足した20項目のうち19項目が FAIL した。PASS したのは、ブラウザでトップを開けた1項目だけである。インストールの判定、入れるボタン、アイコンの中身の項目（14項目）を足した後、アイコンを作り直す前の 2026-12-20 の本番では250項目のうち10項目が FAIL した。FAIL したのは、入れるボタンの5項目と、アイコンの中身が checkout と違う5項目である。`Page.getInstallabilityErrors` が空の項目は PASS した。
- `web-local` と `web-prod` には `--fake-claude` を付けない。付けると引数の誤りで止まる。

```sh
uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run web-preview
uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run web-preview --backfill
```

- `web-preview`: トップの見た目を、本番の公開済みの号で確かめる。`web-local` と同じ手順で `web/` の写しを手元の D1 と vite で立て、本番の `/api/issues` と各号の `.json` を GET して（最大200号）、写しに古い順で POST する。本番には GET だけを送る。トップの先頭に当日の号が全部出て、要約が全文で出ることと、全トピックが語の欄に1回ずつ出ることを見る。幅390と1280で、先頭、全体（`--full`）、語の欄の `#w1` と `#w3`、そのほかの欄を撮る。先頭から通知の欄の下端までも、窓の高さをそこまで伸ばして1枚で撮る（`front-today-<幅>.png`）。当日の号の id、トピックの数、要約の字数を `summary.json` の `front_today` に残す。X の投稿の画像の帯がある語の欄があれば、それも撮る。サムネの img の読めた数と読めなかった数、通知の欄と語の欄の縦の位置を `summary.json` の `thumb_states` に残し、両幅で通知の欄が語の欄より上にあることを見る。最後に前面のアプリが変わっていないことを見る。
- 公開済みの号に投稿の画像が1枚も無いときだけ、最新の号の先頭3トピックの投稿に、X の開発者向け文書の例の画像（`pbs.twimg.com/media/DOhM30VVwAEpIHq`）を足してから POST する。足したトピックは `summary.json` の `stand_in_post_images` に残る。撮った画像に写る X の画像は、その投稿の画像ではない。
- `--backfill` を付けると、POST の後に写しの `POST /api/source-images/backfill` を remaining が0になるまで（最大40回）呼び、手元からソースのページの og:image を本物のサイトに取りに行く。サムネつきで撮るときに使う。取れる率は Cloudflare から取る本番と違う。埋め戻しの後の source_images の status ごとの行数を `summary.json` の `source_images` に残す。
- 2026-12-20 に1回流したとき、61号と386トピックで27項目が PASS し、`--full` の画像は高さが約39000px になった。

```sh
uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run state-local
```

- `state-local`: 取得の回の送り出し、受け口から読む送信の回の dry-run と本番の形、重ねて起きた回、戻し、基準の送信の回を順に動かし、各段の後に受け口の `send-input` で状態を見る。8口の token なしの 401 と、`classify` の 503（手元には AI の binding が無い）と 400 も見る。手順は `features/state.md` にある。`--fake-claude` は付けない。

Web 版の終了コードも、全部 PASS なら0、1つでも FAIL なら1である。途中で例外が出た回は「台本が例外なく最後まで走った」が FAIL になる。手順の詳細は `features/web.md` にある。

## Evidence

証拠は、本体の checkout の `artifacts/verify-x-tl-digest/<UTC 時刻>-<シナリオ>/` に残る。worktree の中には置かない。

| ファイル | 中身 |
|---|---|
| `summary.json` | 判定の各項目、見出し、メールの件名と Web版の号のログ、にせものが呼ばれた記録 |
| `discord.json` | `--dry-run` が送るはずだった Discord の payload |
| `mail.html` | メールの HTML |
| `issue.json` | Web版に載せるはずだった号の JSON（`[web]` を有効にした `en` だけ） |
| `prompt.txt` | `claude -p` に渡した要約の指示の全文 |
| `runs.json` | 実行後の `runs` テーブル |
| `stdout.log`、`stderr.log`、`exit_code.txt`、`command.txt` | 実行した命令と出力 |
| `config.toml` | 台本用の config。秘密は入っていない |

判定は文言の一致ではなく、次の状態で見る。終了コード、`runs` の最後の `status` が `dry_run`、消費された投稿が0件、`security` と `cf` が一度も呼ばれていない、payload の最初の embed、見出しと h1 の題、要約と所感の文字種、ログと見出しの時刻が設定の時刻帯の今から30分以内。Web版の号は、`id` が `YYYY-MM-DD-HHMM` の形で日本時間の今から30分以内、トピックの数が embed の数と同じこと。`[web]` の無い `ja-old-config` では `issue.json` が無いこと。

Web 版の証拠は `<UTC 時刻>-web-local/` と `<UTC 時刻>-web-prod/` に残る。

| ファイル | 中身 |
|---|---|
| `summary.json` | 判定の全項目（`checks`）、FAIL の中身（`failures`）、送った要求の一覧（`responses`。状態コード、content-type、試行の回数、301 の Location、保存先）、写した時点のコミットと `git status --short web/`、スクショのパス。`web-local` は起動と停止の記録、5317 の listener の前後、`web/.void/v3/d1/` と `web/node_modules/.vite/deps*` の中で実行中に変わったファイル（記録だけで判定にしない）も残す |
| `responses/` | 受け取った本文を1要求1ファイルで残したもの |
| `screenshots/` | `<名前>-390.png` と `<名前>-1280.png`。名前は `front`、`archive`、`keywords`、`issue-latest` で、`web-local` は `keyword`（`/keywords?k=Node.js`）も撮る。全ページを撮る |
| `agent-browser.log` | agent-browser に渡した命令と出力 |
| `command.txt` | 実行した命令。token は書かない |
| `migrate.log`、`server.log` | `web-local` の `void db migrate` と vite の出力。`server.log` には Worker が送った回の `{"push":{"attempted","sent","removed","failed"}}` も出る |
| `push-deliveries.jsonl` | `web-local` の受け口に届いた通知を1通1行で残したもの。endpoint、返した状態コード、Content-Encoding と TTL、VAPID の検証の結果（aud、sub、exp）、復号した中身。VAPID の鍵の値と Authorization の生の値は書かない |
| `push-receiver.log` | 受け口の標準出力とエラー |

Web 版の判定は、状態コード、301 の Location、content-type、`body[data-page]`、h1 の数、data 属性、要素の数、前後リンクとトピックの中のリンクとキーワードのリンクの href、Atom の XML の構造、JSON の値で見る。画面の文言、クラス名、要素の並びでは判定しない。通知は、受け口に届いた数と、復号した JSON の値と、VAPID の claims で見る。`responses/` に残す本文の中の VAPID の鍵は `<VAPID_PUBLIC_KEY>` と `<VAPID_PRIVATE_KEY>` に置き換える。`summary.json` の `front_app_before` と `front_app_after` は、実行の前後の `lsappinfo front` である。記録だけで判定にしない。

## Cleanup

`run` は終わると `finally` で使い捨てのディレクトリを消す。プロセスは残らない。証拠のディレクトリは消さない。証拠を片付けるときは、本体の checkout の `artifacts/verify-x-tl-digest/` から自分で消す。

`web-local` は `finally` で、自分が起動した vite のプロセスグループ（pid と同じ pgid）に SIGTERM を送り、15秒で止まらなければ SIGKILL を送る。通知の受け口のプロセスグループも同じ手順で止める。続けて agent-browser の自分のセッションを閉じ、使い捨てのディレクトリを消す。片付けの各段は1つ失敗しても次へ進む。どちらのプロセスグループも残っていないこと、ポートが空いたこと、セッションを閉じたこと、ディレクトリが消えたことも判定の項目に入る。証拠に token と VAPID の鍵（公開鍵と秘密鍵）が残っていないことも判定の項目に入る。`web-prod` は agent-browser のセッションを閉じるだけである。

## Helpers

- `scripts/verify.py doctor`
- `scripts/verify.py run {ja-old-config,en} [--fake-claude]`
- `scripts/verify.py run {web-local,web-prod}`（中身は `scripts/verify_web.py`）
- `scripts/push_receiver.ts --webpush <写しの tests/webpush.ts> --port <n> --log <jsonl>`（`web-local` が `bun run` で起動する通知の受け口。手で起動することはない。`GET /control/health`、`GET /control/vapid`、`POST /control/subscribers`（`endpoint`、返す `status`、遅らせる `delay_ms`）、`POST /push` の4口を持つ）
- `scripts/verify.py run state-local`（中身は `scripts/verify_state.py`）

`verify.py` は `uv run python` で、検証する checkout の根から呼ぶ。`uv run` が checkout の `.venv`（twifork が入っている）を使う。

## 地図

機能ごとの手順は `features/README.md` から引く。
