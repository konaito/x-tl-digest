# Web 版（news.konaito.com）

送った号を Web で読めるようにした Void のアプリである（`web/`、Cloudflare Workers と D1）。送信の側が `POST /api/issues` で号を1件ずつ送り、人は一覧と号のページと検索で読み、AI エージェントは JSON、Markdown、Atom、llms.txt で読む。

## Sub-features

- `web-index`: `GET /` の一覧。日ごとの `section.day[data-date]` に `a.issue-row[data-issue-id][data-topic-count]` が新しい順に並ぶ。1ページ40号で、41号目からは `a[data-nav=older-page]` の `/?before=<id>` で次のページへ進む。
- `web-issue`: `GET /issues/<id>` の号のページ。`[data-issue-id][data-topic-count][data-source]`、目次 `ol[data-role=toc]`、トピックごとの `article[data-topic=N]` が出る。`article` の中の `[data-role=take]`、`[data-role=posts]`、`[data-role=sources]` は中身が空なら出ない。posts と sources の中には、投稿とソースの URL への `a` が1件ずつある。`[data-role=summary]` は空でも出る。前後の号へのリンクは `a[data-nav=older]` と `a[data-nav=newer]` である。無い id は 404 になる。
- `web-search`: `GET /search?q=<語>`。トピックの見出し、要約、所感を、大文字と小文字を区別せずに探す。投稿の本文は探さない。`[data-role=search-results][data-count]` はヒットした号の数で、号ごとの `section[data-issue-id]` の中に `li[data-topic]` が出る。1文字と101文字以上は 400 で、`q` が無いときは 200 になる。
- `web-exports`: `/issues/<id>.json`（application/json）、`/issues/<id>.md`（text/markdown）、`/feed.xml`（application/atom+xml、最新20号）、`/llms.txt`（text/plain）、`GET /api/issues`（JSON の一覧。`?before=<id>&limit=<1〜100>`、続きは `next`）。
- `web-ingest`: `POST /api/issues`。`Authorization: Bearer <token>` が要り、本文は Issue 1件（`web/src/issue.ts` の `IssueSchema`）。新しい号は 201、同じ id の上書きは 200、形の誤りは 400、token なしと違う token は 401 になる。id は `sent_at` を日本時間にした `YYYY-MM-DD-HHMM` でなければ 400 になる。

## How to get to it (user POV)

- 人は https://news.konaito.com を開き、一覧から号を選び、ヘッダーの検索欄で探す。
- 送信の側は `POST https://news.konaito.com/api/issues` に号を送る。
- 手元では `cd web && bunx void db migrate && bunx vite` で 5317 に立つ。この地図では、親の作業の邪魔をしないよう、5317 と `web/.void` は使わない。

## Driving it with verify.py

Preconditions:

- `verify.py doctor` が終了コード0で、`bunx`、`agent-browser`、`web/node_modules: present` が出る（`web-prod` は `web/node_modules` を使わない）。
- `web/node_modules` が無いときは `cd web && bun install` を先に走らせる。

手元（`web-local`）:

- **起動して作り物の号を送る。** `uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run web-local` を実行する。約15秒で終わり、全部 PASS なら終了コード0になる。
- **受け取りの API を見る。** `summary.json` の `checks` の `POST /api/issues（…）` の項目で、token なしと違う token が 401 で号が作られないこと、JSON でない本文と `{}` と id の誤りが 400 になること、3号が 201、同じ id の上書きが 200 で `created: false` になることを見る。`/api/state` の7口の項目で、`STATE_API_TOKEN` を置かない写しでは、token なしと `NEWS_API_TOKEN` の値がどちらも 401 になることを見る。
- **画面を見る。** `一覧 /`、`号のページ /issues/<id>`、`検索 …` の項目で、data 属性、新しい順、前後リンクの向き、上書きで `data-topic-count` と検索の結果が変わったことを見る。
- **ページ送りを見る。** 41号にしたときの `older-page` と2ページ目、feed が20件で切れることを見る。
- **スクショを見る。** `screenshots/` の `index-390.png`、`index-1280.png`、`issue-latest-390.png`、`issue-latest-1280.png` を開く。

本番（`web-prod`）:

- **読むだけで確かめる。** `uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run web-prod` を実行する。約15秒で終わる。
- **号のページを JSON と突き合わせる。** 最新の号と1つ前の号について、`.json` のトピックの数、source、トピックごとの take、posts、sources の有無と、HTML の要素が合うことを見る。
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
- 判定はクラス名と要素の並びに頼らず、data 属性で要素を探す。posts と sources は中の `a` の href を号の JSON の URL と比べるので、`<ul>` が `<details>` に変わっても判定は変わらない。目次は `[data-role=toc]` の中の `li` の数で見る。
- 途中で例外が出た回は「台本が例外なく最後まで走った」が FAIL になり、traceback が `summary.json` の `failures` に残る。
