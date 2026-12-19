# Web 版（news.konaito.com）

送った号を Web で読めるようにした Void のアプリである（`web/`、Cloudflare Workers と D1）。送信の側が `POST /api/issues` で号を1件ずつ送る。人はトップ、バックナンバー、号のページ、キーワード索引、検索で読み、AI エージェントは JSON、Markdown、Atom、llms.txt、キーワードの API で読む。

## Sub-features

- `web-front`: `GET /` のトップ（`body[data-page=front]`）。号が0件でも 200 で、そのときは `[data-role=empty]` が出る。上に当日の号、下に語の欄が並ぶ。当日の号は、最新の号と id の日付（日本時間）が同じ号の全部で、6号までである。`[data-role=front-issues][data-count]` の中に、当日の号の `section[data-role=front-issue][data-issue-id][data-topic-count]`（id 属性は号の id）が新しい順に1号ずつ出る。section には `a[data-role=issue-link]` と `a[data-role=go-deeper]`（どちらも `/issues/<id>`）があり、トピックは全部 `article[data-topic=N]` で出る。`a[data-role=topic-link]` は `/issues/<id>#tN` を指す。各号の最初のトピックに `data-lead` が付く。要約が空でないトピックには、要約の全文が `[data-role=summary]` で出る。要約が空のトピックには出ない。画像の無いトピックには空の画像の枠を出さない。当日の号の直後に通知の欄 `section[data-role=push]` が出る。語の欄には当日の号のトピックも入る。`[data-role=word-front][data-issue-count][data-issue-total][data-topic-count]` には、新しい120号の全トピックが `[data-role=word-topic][data-issue-id][data-topic]` で1回ずつ出る。トピックは、整えた語のうち先に書かれた上位30語（並びは `/keywords` と同じ）の欄 `section[data-role=word-section][data-keyword][data-count]` に入り、欄の中は新しい順である。どの上位の語も持たないトピックは `section[data-role=other-topics]` に入る。各欄の `a[data-role=keyword-page][data-count]` は `/keywords?k=<語>` を指し、data-count はその語の全件数である。右の列（幅959px以下では上に追従する目次）の `[data-role=top-keywords][data-count]` には、欄のある上位の語が `a[data-keyword][data-count]` で並び、href はその語の欄の `#id` である。トピックの画像は `[data-role=thumb]` の中の `img` で、どれも `https`、`loading=lazy`、`referrerpolicy=no-referrer` を持つ。サムネはソースの og:image を先に使い、無ければ投稿の最初の画像（`/media/` の URL に `?name=small` を付ける）を使う。読めなかった画像は `/thumbs.js` が枠ごと消す。トピックの数の上限（1000件）に当たったときは、途中で切れたかもしれない最後の号を丸ごと外す。data-issue-total は載っている号の全部の数で、120号より多いときは見出しの文に全体の号の数とバックナンバーへの案内が出る。語の印 `[data-role=word-mark]` は、アイコンがあれば `data-mark=icon`、無ければ先頭2文字の `data-mark=text` である。トップには `[data-role=posts]` と `[data-role=sources]` を出さない。`a[data-role=archive-link]`（`/archive`）と `a[data-role=keywords-link]`（`/keywords`）が出る。
- `web-archive`: `GET /archive` のバックナンバー（`body[data-page=index]`）。日ごとの `section.day[data-date]` に `a.issue-row[data-issue-id][data-topic-count]` が新しい順に並ぶ。1ページ40号で、41号目からは `a[data-nav=older-page]` の `/archive?before=<id>` で次のページへ進む。以前の `/?before=<id>` は 301 で `/archive?before=<id>` に移り、id の形でない before は 301 で `/archive` に移る。
- `web-keywords`: キーワード索引。`GET /keywords`（`body[data-page=keywords]`）は `[data-role=keyword-list][data-count]` に `a[data-keyword][data-count]`（`/keywords?k=<encodeURIComponent(語)>`）を件数の多い順に並べる。同数は照合キーのコードポイント順である。500語ずつのページ送りがあり、500語を超えると `a[data-nav=next-keywords]`（`/keywords?page=2`）が出る。`GET /keywords?k=<語>`（`body[data-page=keyword]`）は `[data-role=keyword-topics][data-key][data-count][data-total]` に `li[data-issue-id][data-topic]` を号の新しい順、同じ号の中はトピック番号の順で並べる。照合キーは NFKC、小文字、前後の空白を除き連続空白を1つにした形で、`Claude Code` と `claude code` は同じ語になる。表示する語は、その照合キーで最も多い表記である。同数なら新しい号の表記、その次は表記の文字順で決める。知らない語は 404 になる。`GET /api/keywords?limit=<n>` は `{"ok":true,"keywords":[{"keyword","count"}]}` を同じ順で返す。limit の既定は100で、1〜500に丸める。
- `web-issue`: `GET /issues/<id>` の号のページ。`[data-issue-id][data-topic-count][data-source]`、目次 `ol[data-role=toc]`、トピックごとの `article[data-topic=N]` が出る。`article` の中の `[data-role=take]`、`[data-role=posts]`、`[data-role=sources]`、`[data-role=keywords]` は中身が空なら出ない。posts と sources の中には、投稿とソースの URL への `a` が1件ずつある。keywords の中の `a[data-keyword]` は `/keywords?k=<語>` を指す。`[data-role=summary]` は空でも出る。前後の号へのリンクは `a[data-nav=older]` と `a[data-nav=newer]` である。無い id は 404 になり、`main` の中の戻り先は `/archive` である。
- ヘッダーの `[data-role=site-nav]` に `a[data-nav-item=front]`（`/`）、`a[data-nav-item=archive]`（`/archive`）、`a[data-nav-item=keywords]`（`/keywords`）があり、フッターのバックナンバーは `/archive` を指す。
- `web-search`: `GET /search?q=<語>`。トピックの見出し、要約、所感を、大文字と小文字を区別せずに探す。投稿の本文は探さない。`[data-role=search-results][data-count]` はヒットした号の数で、号ごとの `section[data-issue-id]` の中に `li[data-topic]` が出る。1文字と101文字以上は 400 で、`q` が無いときは 200 になる。
- `web-exports`: `/issues/<id>.json`（application/json。どのトピックにも `keywords` が付き、語が無ければ `[]`）、`/issues/<id>.md`（text/markdown）、`/feed.xml`（application/atom+xml、最新20号）、`/llms.txt`（text/plain。`/archive`、`/keywords`、`/api/keywords` の URL も出る）、`GET /api/issues`（JSON の一覧。`?before=<id>&limit=<1〜100>`、続きは `next`）。
- `web-pwa`: トップの head に `link[rel=manifest]`（`/manifest.webmanifest`）がある。manifest は `application/manifest+json` で、name は `x-tl-digest`、start_url は `/`、display は `standalone` である。icons には purpose any の 192x192 と 512x512、purpose maskable の512がある。`/apple-touch-icon-180x180.png`、`/favicon.ico`、`/sw.js` も出す。トップの `push.js` は `/sw.js` を scope `/` で登録する。sw.js は fetch のハンドラを持たず、ページを cache しない。
- `web-push`: トップの右の列に通知の欄 `section[data-role=push][data-push-state]` があり、中に `button[data-role=push-toggle]` がある。サーバーが返す HTML では `data-push-state=loading` で、ボタンは disabled である。push.js が動くと、状態は unsupported、ios-install、unavailable、off、on、denied、busy、error のどれかになる。通知の口は3つある。`GET /api/push/key` は `{"ok":true,"publicKey"}` を返し、鍵が無ければ 503 になる。`POST /api/push/subscriptions` は新しい購読で 201、同じ endpoint で 200 を返す。形の誤り（endpoint が https でない、ホストが push のサービスでない、p256dh が65バイトでない、auth が16バイトでない）は 400 になる。4096バイトを超えると 413、500件の上限か鍵が無いと 503 になる。`DELETE /api/push/subscriptions` は `{"ok":true,"deleted":true|false}` を返す。通知を送るのは、`POST /api/issues` で初めて載った号で、sent_at が今から6時間以内（10分先まで許す）のときだけである。中身は `{"title","body","url","tag"}` で、aes128gcm で暗号化し、TTL は21600である。404 と 410 を返した購読は送った後に消す。
- `web-ingest`: `POST /api/issues`。`Authorization: Bearer <token>` が要り、本文は Issue 1件（`web/src/issue.ts` の `IssueSchema`）。新しい号は 201、同じ id の上書きは 200、形の誤りは 400、token なしと違う token は 401 になる。id は `sent_at` を日本時間にした `YYYY-MM-DD-HHMM` でなければ 400 になる。`topics[].keywords` は任意で、配列でなければ 400 になる。配列の中の文字列でないもの、trim 後に0字か41字以上の語、照合キーが前の語と重なる語、6語目以降は捨てて受け取り、応答に `keywords_dropped`（捨てた数）が付く。上書きでは、その号の語が入れ替わる。`topics[].posts[].images` も任意で、`https` でホストが `pbs.twimg.com` の URL だけを、重複を除いて前から4枚まで残す。配列でない値、文字列でない要素、ほかのホストと `http` の URL は捨てて受け取り、号は断らない。残りが0枚なら、その投稿は `images` を持たない。

## How to get to it (user POV)

- 人は https://news.konaito.com を開き、トップで最新の号のカードを見て、その下の語の欄でよく出た語ごとにトピックをたどる。ヘッダーからバックナンバーとキーワード索引へ移り、ヘッダーの検索欄で探す。トピックの語を押すと、その語のトピックの一覧が開く。
- 人はトップの「新しい号の通知」のボタンで通知を受け取る。ブラウザが通知の許可を聞き、許可すると購読が `/api/push/subscriptions` に送られる。iPhone と iPad では、ホーム画面に追加したアイコンから開いたときだけ受け取れる。
- 送信の側は `POST https://news.konaito.com/api/issues` に号を送る。新しい号なら、Worker が購読ごとに通知を送る。
- 手元では `cd web && bunx void db migrate && bunx vite` で 5317 に立つ。この地図では、親の作業の邪魔をしないよう、5317 と `web/.void` は使わない。

## Driving it with verify.py

Preconditions:

- `verify.py doctor` が終了コード0で、`bunx`、`agent-browser`、`web/node_modules: present` が出る（`web-prod` は `web/node_modules` を使わない）。
- `web/node_modules` が無いときは `cd web && bun install` を先に走らせる。

手元（`web-local`）:

- **起動して作り物の号を送る。** `uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run web-local` を実行する。全部 PASS なら終了コード0になる。
- **空の D1 を見る。** `空のトップ /`、`空のバックナンバー /archive`、`語が無いときの /keywords`、`語が無いときの /api/keywords` の項目で、どれも 200 で、`[data-role=empty]` と `data-count=0` が出ることを見る。
- **受け取りの API を見る。** `summary.json` の `checks` の `POST /api/issues（…）` の項目で、token なしと違う token が 401 で号が作られないこと、JSON でない本文と `{}` と id の誤りが 400 になること、3号が 201、同じ id の上書きが 200 で `created: false` になることを見る。作り物の A、B、C の語は整えても変わらない語だけなので、応答に `keywords_dropped` が付かない。C は keywords のキーを持たない。`/api/state` の7口の項目で、`STATE_API_TOKEN` を置かない写しでは、token なしと `NEWS_API_TOKEN` の値がどちらも 401 になることを見る。
- **トップを見る。** `トップ /` の項目で、section が最新の号 C であること、`data-topic-count` と article の数、`data-lead` と summary の位置、posts と sources が無いこと、topic-link と go-deeper の href を見る。語の欄は、送った号から作った期待値（上位30語、先に書かれた語の欄、新しい順、そのほかの欄）と比べ、全トピックが1回ずつ出ること、keyword-page の href と件数、top-keywords の語と件数と `#id`、サムネの img の属性を見る。og:image の無い A の1つ目のトピックが、投稿の最初の画像の小さい版をサムネにすることも見る。ソースの取得は `SOURCE_FETCH_TEST_ORIGIN` で台本の作り物の受け口に向け、各トピックの先頭2件のソースを1回ずつ取りに行くこと、上書きで取り直さないこと、相対の og:image をページの URL で絶対にしたものが B と C の1つ目のトピックのサムネになること、`POST /api/source-images/backfill` が token なしで 401、取り終えた後は processed と remaining が0であることを見る。ブラウザでは、作り物の og:image（example.com/og/ は 404）が枠ごと消え、トピックが全部残ることを見る。data-issue-count と data-issue-total も見る。41号のときも語の欄と top-keywords を同じ期待値の作り方で見る。
- **バックナンバーと号のページを見る。** `バックナンバー /archive`、`号のページ /issues/<id>`、`検索 …` の項目で、data 属性、新しい順、前後リンクの向き、上書きで `data-topic-count` と検索の結果が変わったこと、語のあるトピックにだけ keywords が出ることを見る。`.json` は、送った号の各トピックに整えた `keywords`（無ければ `[]`）を足したものと比べる。
- **キーワードを見る。** `キーワード索引 /keywords` と `キーワード /keywords?k=…` の項目で、件数と順、`Node.js`、`CI/CD`、`C++`、`C#` の (号, トピック) を見る。`claude%20code`、`Claude%20Code`、前後と間に空白のある大文字の語が同じ結果になることも見る。上書きで0件になった `oldkw` と知らない語は 404 になる。`/api/keywords` の項目で、形と順、上書きで外した `Node.js` の count が2から1に減ること、`limit=1` を見る。
- **ページ送りを見る。** 41号にしたときの `/archive` の `older-page`（`/archive?before=<id>`）と2ページ目、feed が20件で切れることを見る。`/?before=<id>` と `/?before=bad` は、リダイレクトを追わずに 301 と Location を見る。ページ送り用の38号には1号5語の語が入っていて、196語になる。トップの top-keywords が20語で切れること、`/api/keywords` の既定と `limit=abc` が100語、`limit=0` が1語、`limit=1000` が196語全部になることを見る。
- **整えて受け取る語を見る。** いちばん古い id の号 D を送る。keywords が文字列と object の POST は 400 で、号が作られない。D は、文字列でない語、空の語、41字の語、照合キーの重なり、7語、前後の空白と40字の語を1トピックに1種類ずつ持つ。201 の応答の `keywords_dropped` が7で、`.json` の keywords が整えた後の配列であることを見る。D の投稿は、配列でない `images` と、落とす URL と6枚の正しい URL を混ぜた `images` を持つ。`.json` で前者が無しになり、後者が正しい URL の4枚になることを見る。A の投稿の2枚は、そのまま `.json` に残る。`/api/keywords?limit=500` に捨てた語が無く、残した語が1件ずつあることも見る。
- **スクショを見る。** `screenshots/` の `front`、`archive`、`keywords`、`keyword`（`/keywords?k=Node.js`）、`issue-latest` を、幅390と1280で開く（`front-390.png` のような名前）。
- **通知の口を見る。** 号を送る前に、`GET /api/push/key` が 200 で、publicKey が台本の作った鍵と同じことを見る。購読の 400（endpoint が http、ホストが違う、p256dh が64バイト、auth が15バイト、JSON でない）と 413 を見る。同じ購読の 201 と 200、解除の deleted の true と false、http の endpoint の解除の 400 も見る。そのあと、受け口に購読5件を登録する。返す状態コードは 201（すぐ返すものと3秒遅らせるもの）、410、404、500 である。
- **PWA を見る。** トップの head の manifest の link、通知の欄（loading と disabled）、manifest の name、start_url、display、icons、アイコンと `/sw.js` の状態コードと content-type を見る。headless のブラウザでトップを開き、`navigator.serviceWorker.getRegistration('/')` の scope、scriptURL、active.state（activated）と、`data-push-state` が loading から取り決めの値に変わることを見る。headless では通知の許可も本物の購読もできないので、ボタンは押さない。2026-12-20 の1回では `off` になった（Notification.permission は default）。
- **通知が届くことを見る。** いちばん最後に、sent_at が今の号を送る。それまでに送った古い sent_at の号（A、B、C、B の上書き、ページ送りの38号、D）では、受け口に何も届かないことを先に見る。今の号では、購読5件に1通ずつ届き、ほかの endpoint に届かないことを見る。復号した title、body（先頭3件の見出しを改行でつないだもの）、url、tag と、VAPID の署名、aud（endpoint の origin）、sub（Worker の origin）、exp、Content-Encoding、TTL を見る。応答の時間は `summary.json` の `push_fresh_post` に残り、3秒遅らせた購読より短いことを判定する。同じ号の載せ直しは 200 で、5秒待っても新しく届かないことを見る。最後に5件を DELETE し、410 と 404 の購読が消え（deleted が false）、201 と 500 の購読が残る（deleted が true）ことを見る。

本番（`web-prod`）:

- **読むだけで確かめる。** `uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run web-prod` を実行する。約15秒で終わる。
- **号のページを JSON と突き合わせる。** 最新の号と1つ前の号について、`.json` のトピックの数、source、トピックごとの take、posts、sources、keywords の有無と、HTML の要素が合うことを見る。
- **トップとバックナンバーを見る。** `/` の section が `/api/issues` の先頭の号で、`data-topic-count` と article が `.json` のトピックの数と合い、posts と sources が無いことを見る。新しい120号の `.json` と `/api/keywords?limit=30` から語の欄の期待値を作り、全トピックが1回ずつ出ることと、欄の並び、top-keywords を見る。記事のサムネと語のアイコンが1つ以上あることも見る。`/archive` に以前の `/` の一覧の判定を当て、`/?before=<最新の id>` が 301 で `/archive?before=<最新の id>` に移ることを見る。
- **キーワードを見る。** `/keywords` が 200 で `data-page=keywords` になり、語の並びと href の形が取り決めどおりであることを見る。`/api/keywords?limit=5` の形と、5語以下であることを見る。本番の語の数は決まらないので、件数の値は比べない。
- **スクショを見る。** `front`、`archive`、`keywords`、`issue-latest` を幅390と1280で撮る。
- **PWA と通知の口を見る。** manifest、アイコン、`/sw.js`、トップの head の manifest の link、通知の欄を手元と同じ判定で見る。headless のブラウザで service worker の登録も見る。`GET /api/push/key` は 200 か 503 を受け、状態コードを `summary.json` の `push_key_status` に残す。200 なら publicKey が65バイトの非圧縮の点であることを見る。`POST /api/push/subscriptions` には本文 `{}` だけを送る。key が 200 なら 400、それ以外なら 503 を期待する。正しい形の購読は送らない。登録の無い endpoint を `DELETE` し、200 と `deleted: false` を見る。形の検査を通った後に D1 の `push_subscriptions` を引くので、デプロイでマイグレーションが当たったかが分かる。行は作らない。
- **401 を見る。** token なしと違う token の `POST /api/issues` が 401 になることを見る。本文は `{}` なので、認証が誤って通っても 400 で終わり、号は作られない。`/api/state` の7口も、token なしと実行ごとの乱数で 401 になることを見る。本文は `{}` で、token の確認は D1 より前なので、本番の受け口の表には届かない。

## Gotchas

- `doctor` の Web 版の3行（`bunx`、`agent-browser`、`web/node_modules`）は表示だけである。`web/node_modules` が無いと `web-local` は始まる前に止まる。
- `web-local` は `web/` のうち git が知っているファイル（未コミットの変更を含み、ignore 済みを除く）だけを写す。`.void`、`.env`、`.void-wrangler.jsonc`、`dist/`、`.wrangler/`、`.cloudflare/` は写らない。
- `web-local` の `node_modules` は、元の `web/node_modules` の中身を1件ずつ symlink したものである。`.vite`、`.vite-temp`、`.cache`、`.mf` は写しの中に別に持つ。丸ごと symlink すると、5317 の dev サーバーと vite の deps のキャッシュを共有してしまう。
- `web-local` は vite を `verify.vite.config.ts`（`vite.config.ts` に `cacheDir` を足しただけの設定）で起動する。キャッシュの置き場を写しの中にするためである。
- token は実行ごとの乱数（64文字）である。`web/src/auth.ts` は32文字未満の token を全部 401 にする。
- `web-prod` は正しい token で POST しない。号を消す API が無く、作り物が公開ページに残るためである。そのため、本番で正しい token が通るかはこの台本では確かめない。
- 検索は投稿の本文を探さない。`postonlyword` の0件は仕様どおりである。
- 2026-12-19 に、timeout を付けずに本番の `/` へ送った curl が120秒を超えても返らなかったことが1回あった。直後の `-m 10` 付きの curl は 2.3 秒で 200 を返した。本番の側か手元の回線の側かは確かめていない。台本の要求には全部 timeout（30秒）を付け、GET だけは通信の失敗のときに1回再試行する。回数は `summary.json` の `responses` の `attempts` に残る。状態コードの不一致は再試行しない。
- 判定はクラス名と要素の並びに頼らず、data 属性で要素を探す。posts と sources は中の `a` の href を号の JSON の URL と比べるので、`<ul>` が `<details>` に変わっても判定は変わらない。目次は `[data-role=toc]` の中の `li` の数で見る。取り決めに data 属性の無いフッターのバックナンバーと 404 の戻り先だけは、`footer` と `main` の中の `a[href="/archive"]` で見る。
- 語ごとのページの `li` には、号へのリンク（`/issues/<id>`）とトピックへのリンク（`/issues/<id>#tN`）の2つの `a` がある。判定は、`#tN` を指す `a` があり、ほかの `a` も同じ号を指すことで見る。
- トピックの中の `a[data-keyword]` は、表示がトピックの表記か索引の表記かを決めていないので、href を戻した語と `data-keyword` を照合キーにして、号の JSON の語と比べる。`/keywords` と top-keywords の `data-keyword` は、表示する語そのものと比べる。
- 件数が同じ語の並びは、照合キーのコードポイント順である（表示する語の順ではない）。web-local の作り物では、上書き前の `Node.js` と `claude code` が2件ずつで、`claude code` が先に来る。`/api/keywords`、`/keywords`、トップの top-keywords のどれも、この順まで比べる。
- `/api/keywords` の 500 への丸めは、作り物の語が196語で500に届かないので、`limit=1000` が全部を返すことしか見ていない。
- `/?before=` の 301 は、リダイレクトを追わない opener で受けて、Location を base に足した path と query で比べる。本番の Location は相対（`/archive?before=<id>`）である。
- web-prod は、本番が新しい構造にデプロイされる前に流すと、トップ、`/archive`、キーワード、site-nav、フッター、404 の戻り先、llms.txt の新しい URL の項目が FAIL になる。期待値を曲げて通さない。
- 途中で例外が出た回は「台本が例外なく最後まで走った」が FAIL になり、traceback が `summary.json` の `failures` に残る。
- 通知の受け口（`scripts/push_receiver.ts`）は bun の1プロセスである。写しの `tests/webpush.ts` を import し、VAPID の鍵と購読の鍵を作り、届いた通知を復号する。Worker は `PUSH_TEST_RECEIVER` がある間、暗号化をもとの endpoint で行い、送り先だけを受け口に替え、`x-push-endpoint` にもとの endpoint を付ける。受け口はこのヘッダーで購読を見分け、endpoint ごとに決めた状態コードを返す。知らない endpoint は 400 を返して記録だけする。
- 購読の endpoint は、取り決めの push のホスト（fcm.googleapis.com、updates.push.services.mozilla.com、web.push.apple.com、*.notify.windows.com）に、`xtl-verify-<実行ごとの乱数>` を含む作り物のパスを付けたものである。Worker が `PUSH_TEST_RECEIVER` を読まずに本物のサービスへ送っても、その endpoint の購読は無い。
- 受け口は1通を、決めた遅れの後、応答を返す直前に `push-deliveries.jsonl` に書く。全通の行が出た時点で、Worker の送る処理はほぼ終わっている。購読を消す処理はその後に走るので、DELETE で確かめる前に数秒待つ。DELETE はその行を消すので、1回しか確かめられない。
- 手元の VAPID の sub は `http://127.0.0.1:<port>` になる。Worker が要求の origin を sub にするためである。本物の Apple の push は https か mailto の sub しか受けないが、手元の受け口は sub を比べるだけである。
- 鍵が無いときの 503（`/api/push/key` と購読）は手元では見ない。鍵を入れずに vite を立て直す必要があるためである。口の 503 そのものは、bun の試験（`web/tests/push.test.ts`）も見ていない。bun の試験が見るのは、鍵が無いと `pushConfig` が設定を返さないことと、通知を送らないことである。500件の上限、6時間と10分の境目も、台本では見ずに bun の試験が見る。本番の鍵を入れる前の `web-prod` は、`/api/push/key` の 503 を見る機会になる。
- `/api/push/key` の応答には公開鍵が入る。`responses/` に残す本文では、手元の鍵を `<VAPID_PUBLIC_KEY>` と `<VAPID_PRIVATE_KEY>` に置き換える。片付けの後、証拠のどのファイルにも token と2つの鍵が残っていないことを判定する。本番の公開鍵は誰でも読める値なので、置き換えない。
- 本番の `POST /api/push/subscriptions` は、鍵の有無を形より先に見る。鍵が無い間は本文 `{}` でも 503 になる。判定は `/api/push/key` の状態コードに合わせて 400 か 503 を期待する。
- 他の回が走っているかは、`pgrep -f 'verify\.py run (web|state)-local'` で pid を取り、`ps -o comm= -p <pid>` が python のものだけを見る。`pgrep -fl verify_web.py` は使わない。`verify_web.py` は import されるだけでコマンドラインに出ず、依頼文にこの語を含む claude のプロセスに当たる。
