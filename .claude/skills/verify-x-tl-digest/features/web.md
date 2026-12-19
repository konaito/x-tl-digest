# Web 版（news.konaito.com）

送った号を Web で読めるようにした Void のアプリである（`web/`、Cloudflare Workers と D1）。送信の側が `POST /api/issues` で号を1件ずつ送る。人はトップ、バックナンバー、号のページ、キーワード索引、検索で読み、AI エージェントは JSON、Markdown、Atom、llms.txt、キーワードの API で読む。

## Sub-features

- `web-front`: `GET /` のトップ（`body[data-page=front]`）。号が0件でも 200 で、そのときは `[data-role=empty]` が出る。`[data-role=front-issues][data-count]` の中に、最新2号の `section[data-role=front-issue][data-issue-id][data-topic-count]` が新しい順に並ぶ。各 section に `a[data-role=issue-link]`（`/issues/<id>`）があり、トピックは全部 `article[data-topic=N]`（id 属性は `<号の id>-tN`）で出る。最初の section の最初の article だけに `data-lead` が付く。article の中は、`a[data-role=topic-link]` と `a[data-role=go-deeper]`（どちらも `/issues/<id>#tN`）、いつも出る `[data-role=summary]`、所感があるときだけの `[data-role=take]`、語があるときだけの `[data-role=keywords]` である。トップには `[data-role=posts]` と `[data-role=sources]` を出さない。`[data-role=top-keywords][data-count]` に件数の多い語が最大20語（並びは `/keywords` と同じ）、`a[data-role=archive-link]`（`/archive`）と `a[data-role=keywords-link]`（`/keywords`）が出る。
- `web-archive`: `GET /archive` のバックナンバー（`body[data-page=index]`）。日ごとの `section.day[data-date]` に `a.issue-row[data-issue-id][data-topic-count]` が新しい順に並ぶ。1ページ40号で、41号目からは `a[data-nav=older-page]` の `/archive?before=<id>` で次のページへ進む。以前の `/?before=<id>` は 301 で `/archive?before=<id>` に移り、id の形でない before は 301 で `/archive` に移る。
- `web-keywords`: キーワード索引。`GET /keywords`（`body[data-page=keywords]`）は `[data-role=keyword-list][data-count]` に `a[data-keyword][data-count]`（`/keywords?k=<encodeURIComponent(語)>`）を件数の多い順に並べる。同数は照合キーのコードポイント順である。500語ずつのページ送りがあり、500語を超えると `a[data-nav=next-keywords]`（`/keywords?page=2`）が出る。`GET /keywords?k=<語>`（`body[data-page=keyword]`）は `[data-role=keyword-topics][data-key][data-count][data-total]` に `li[data-issue-id][data-topic]` を号の新しい順、同じ号の中はトピック番号の順で並べる。照合キーは NFKC、小文字、前後の空白を除き連続空白を1つにした形で、`Claude Code` と `claude code` は同じ語になる。表示する語は、その照合キーで最も多い表記である。同数なら新しい号の表記、その次は表記の文字順で決める。知らない語は 404 になる。`GET /api/keywords?limit=<n>` は `{"ok":true,"keywords":[{"keyword","count"}]}` を同じ順で返す。limit の既定は100で、1〜500に丸める。
- `web-issue`: `GET /issues/<id>` の号のページ。`[data-issue-id][data-topic-count][data-source]`、目次 `ol[data-role=toc]`、トピックごとの `article[data-topic=N]` が出る。`article` の中の `[data-role=take]`、`[data-role=posts]`、`[data-role=sources]`、`[data-role=keywords]` は中身が空なら出ない。posts と sources の中には、投稿とソースの URL への `a` が1件ずつある。keywords の中の `a[data-keyword]` は `/keywords?k=<語>` を指す。`[data-role=summary]` は空でも出る。前後の号へのリンクは `a[data-nav=older]` と `a[data-nav=newer]` である。無い id は 404 になり、`main` の中の戻り先は `/archive` である。
- ヘッダーの `[data-role=site-nav]` に `a[data-nav-item=front]`（`/`）、`a[data-nav-item=archive]`（`/archive`）、`a[data-nav-item=keywords]`（`/keywords`）があり、フッターのバックナンバーは `/archive` を指す。
- `web-search`: `GET /search?q=<語>`。トピックの見出し、要約、所感を、大文字と小文字を区別せずに探す。投稿の本文は探さない。`[data-role=search-results][data-count]` はヒットした号の数で、号ごとの `section[data-issue-id]` の中に `li[data-topic]` が出る。1文字と101文字以上は 400 で、`q` が無いときは 200 になる。
- `web-exports`: `/issues/<id>.json`（application/json。どのトピックにも `keywords` が付き、語が無ければ `[]`）、`/issues/<id>.md`（text/markdown）、`/feed.xml`（application/atom+xml、最新20号）、`/llms.txt`（text/plain。`/archive`、`/keywords`、`/api/keywords` の URL も出る）、`GET /api/issues`（JSON の一覧。`?before=<id>&limit=<1〜100>`、続きは `next`）。
- `web-ingest`: `POST /api/issues`。`Authorization: Bearer <token>` が要り、本文は Issue 1件（`web/src/issue.ts` の `IssueSchema`）。新しい号は 201、同じ id の上書きは 200、形の誤りは 400、token なしと違う token は 401 になる。id は `sent_at` を日本時間にした `YYYY-MM-DD-HHMM` でなければ 400 になる。`topics[].keywords` は任意で、配列でなければ 400 になる。配列の中の文字列でないもの、trim 後に0字か41字以上の語、照合キーが前の語と重なる語、6語目以降は捨てて受け取り、応答に `keywords_dropped`（捨てた数）が付く。上書きでは、その号の語が入れ替わる。

## How to get to it (user POV)

- 人は https://news.konaito.com を開き、トップで最新2号を読む。ヘッダーからバックナンバーとキーワード索引へ移り、ヘッダーの検索欄で探す。トピックの語を押すと、その語のトピックの一覧が開く。
- 送信の側は `POST https://news.konaito.com/api/issues` に号を送る。
- 手元では `cd web && bunx void db migrate && bunx vite` で 5317 に立つ。この地図では、親の作業の邪魔をしないよう、5317 と `web/.void` は使わない。

## Driving it with verify.py

Preconditions:

- `verify.py doctor` が終了コード0で、`bunx`、`agent-browser`、`web/node_modules: present` が出る（`web-prod` は `web/node_modules` を使わない）。
- `web/node_modules` が無いときは `cd web && bun install` を先に走らせる。

手元（`web-local`）:

- **起動して作り物の号を送る。** `uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run web-local` を実行する。全部 PASS なら終了コード0になる。
- **空の D1 を見る。** `空のトップ /`、`空のバックナンバー /archive`、`語が無いときの /keywords`、`語が無いときの /api/keywords` の項目で、どれも 200 で、`[data-role=empty]` と `data-count=0` が出ることを見る。
- **受け取りの API を見る。** `summary.json` の `checks` の `POST /api/issues（…）` の項目で、token なしと違う token が 401 で号が作られないこと、JSON でない本文と `{}` と id の誤りが 400 になること、3号が 201、同じ id の上書きが 200 で `created: false` になることを見る。作り物の A、B、C の語は整えても変わらない語だけなので、応答に `keywords_dropped` が付かない。C は keywords のキーを持たない。`/api/state` の7口の項目で、`STATE_API_TOKEN` を置かない写しでは、token なしと `NEWS_API_TOKEN` の値がどちらも 401 になることを見る。
- **トップを見る。** `トップ /` の項目で、section が新しい2号（C と上書き後の B）であること、`data-topic-count` と article の数、`data-lead` の位置、posts と sources が無いこと、topic-link、keywords、go-deeper の href、top-keywords の語と件数が送った語と合うことを見る。
- **バックナンバーと号のページを見る。** `バックナンバー /archive`、`号のページ /issues/<id>`、`検索 …` の項目で、data 属性、新しい順、前後リンクの向き、上書きで `data-topic-count` と検索の結果が変わったこと、語のあるトピックにだけ keywords が出ることを見る。`.json` は、送った号の各トピックに整えた `keywords`（無ければ `[]`）を足したものと比べる。
- **キーワードを見る。** `キーワード索引 /keywords` と `キーワード /keywords?k=…` の項目で、件数と順、`Node.js`、`CI/CD`、`C++`、`C#` の (号, トピック) を見る。`claude%20code`、`Claude%20Code`、前後と間に空白のある大文字の語が同じ結果になることも見る。上書きで0件になった `oldkw` と知らない語は 404 になる。`/api/keywords` の項目で、形と順、上書きで外した `Node.js` の count が2から1に減ること、`limit=1` を見る。
- **ページ送りを見る。** 41号にしたときの `/archive` の `older-page`（`/archive?before=<id>`）と2ページ目、feed が20件で切れることを見る。`/?before=<id>` と `/?before=bad` は、リダイレクトを追わずに 301 と Location を見る。ページ送り用の38号には1号5語の語が入っていて、196語になる。トップの top-keywords が20語で切れること、`/api/keywords` の既定と `limit=abc` が100語、`limit=0` が1語、`limit=1000` が196語全部になることを見る。
- **整えて受け取る語を見る。** いちばん古い id の号 D を送る。keywords が文字列と object の POST は 400 で、号が作られない。D は、文字列でない語、空の語、41字の語、照合キーの重なり、7語、前後の空白と40字の語を1トピックに1種類ずつ持つ。201 の応答の `keywords_dropped` が7で、`.json` の keywords が整えた後の配列であることを見る。`/api/keywords?limit=500` に捨てた語が無く、残した語が1件ずつあることも見る。
- **スクショを見る。** `screenshots/` の `front`、`archive`、`keywords`、`keyword`（`/keywords?k=Node.js`）、`issue-latest` を、幅390と1280で開く（`front-390.png` のような名前）。

本番（`web-prod`）:

- **読むだけで確かめる。** `uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run web-prod` を実行する。約15秒で終わる。
- **号のページを JSON と突き合わせる。** 最新の号と1つ前の号について、`.json` のトピックの数、source、トピックごとの take、posts、sources、keywords の有無と、HTML の要素が合うことを見る。
- **トップとバックナンバーを見る。** `/` の section が `/api/issues` の先頭2号で、各 section の `data-topic-count` と article が `.json` のトピックの数と合い、posts と sources が無いことを見る。`/archive` に以前の `/` の一覧の判定を当て、`/?before=<最新の id>` が 301 で `/archive?before=<最新の id>` に移ることを見る。
- **キーワードを見る。** `/keywords` が 200 で `data-page=keywords` になり、語の並びと href の形が取り決めどおりであることを見る。`/api/keywords?limit=5` の形と、5語以下であることを見る。本番の語の数は決まらないので、件数の値は比べない。
- **スクショを見る。** `front`、`archive`、`keywords`、`issue-latest` を幅390と1280で撮る。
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
