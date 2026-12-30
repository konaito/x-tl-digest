# 状態の受け口（/api/state）

送信の回を別の台で動かすときに、取得の回と送信の回が状態を受け渡す口である。取得の回は手元の Mac の `digest.py --collect` で、送信の回は action の `digest.py --state remote` である。口の形は konaito/x-tl-digest#16 の「つなぎ目」の C で決めてある。この文書は、C が決めていない細かい点を決める。形を変えるときは、先に #16 を直す。

要求と応答の例は `tests/fixtures/state/` にある。`web/tests` と `tests/`（pytest）の両方がこの例を読む。

## 共通

- 根は `/api/state` である。
- `Authorization: Bearer <STATE_API_TOKEN>` を付ける。Worker の秘密の `STATE_API_TOKEN` が無いか32文字未満なら、全部の口が 401 を返す。`NEWS_API_TOKEN` では通らない。
- 応答には `Cache-Control: no-store` を付ける。
- 本文は 1,000,000 バイトまでで、超えたら 413 を返す。
- 失敗の応答は `{"ok": false, "error": "<種類>", "problems": [{"path": "...", "message": "..."}]}` である。`problems` は 400 の `invalid` のときだけ付く。

| 状態 | `error` | 場合 |
| --- | --- | --- |
| 400 | `invalid_json` | 本文が JSON でない |
| 400 | `invalid` | 形が違う |
| 401 | `unauthorized` | token が無い、違う、Worker の秘密が無い |
| 404 | `not_found` | 送信の回の `id` が無いか、数字でない |
| 409 | `recent_send` | C3 で、同じ定刻の回が送ったか、動いている回がある。`slot_started_at` が無いときは、6時間以内に始まった `posted` か `running` の回がある |
| 409 | `send_closed` | C4 で、送信の回が `running` でなく、書き換えが許されない |
| 413 | `too_large` | 本文が大きすぎる |
| 503 | `ai_unavailable` | C7 で、Worker に Workers AI の binding が無い |

### 時刻

受け口に入る時刻は、オフセットつきの ISO 8601 で受ける。保存するときと返すときは、UTC の秒までの `YYYY-MM-DDTHH:MM:SS+00:00` にそろえる。`digest.py` の `now_iso()` と同じ形である。秒より細かい値は切り捨てる。Worker が自分で作る今の時刻も、同じ形にする。受け口は時刻を文字列のまま比べるので、`toISOString()` の `.000Z` の形を表に入れない。

### D1 の上限

D1 は1つの文に結べる値が100個までである。行の並びを受ける口は、配列を JSON の文字列1つにして `json_each(?)` で読むか、1行1文を `batch` にまとめる。1行ずつ `await` する繰り返しは書かない。

## 表

| 表 | 中身 | 一意 |
| --- | --- | --- |
| `state_tweets` | C1 の `tweets` の列、`send_id`、`received_at` | `id` |
| `state_collects` | C1 の `collect` の列（`errors` は JSON の文字列）、`received_at` | `source` と `local_run_id` |
| `state_sends` | 送信の回。`status` は `running`、`posted`、`skipped`、`failed`、`abandoned` | `id`（自動の連番） |
| `state_pending` | 未送信のメールと号の控え | `kind` と `key` |

4つの表は、公開する号の D1（binding `DB`）ではなく、状態の受け口だけが使う D1（binding `STATE_DB`）に置く。公開のページはこの D1 を読まない。

`state_tweets` の `urls` と `images` は JSON の文字列で持ち、口では配列で受けて配列で返す。`images` は null 可の列である。

## C1 `POST /api/state/collects`

- `tweets` は200件まで、`collect` と `tweets` はどちらも省ける。
- 投稿の `id` は数字だけの30桁までの文字列である。`fetched_at` は必須で、ほかの時刻は null でもよい。判定の値（`p_tech`、`p_worth`、`importance`、`classified_at`）は null でも値でも受ける。`urls` は文字列の配列で、省けない。`images` は `https` の URL の配列で、4件までである。省くか null でもよい。条件に合わない URL が1件でもあれば、本文の全体が 400 になる。
- `collect` の `source` は1〜100字、`status` は `collected` か `collect_failed` である。`fetched`、`inserted`、`classified` は0以上の整数か null である。`errors` の `stage` は100字まで（空でもよい）、`reason` は2,000字までである。字数は符号位置で数え、Python の `len` と同じになる。
- 投稿は `id` で入れ、すでにあれば何もしない。`collect` は `source` と `local_run_id` で入れ、すでにあれば何もしない。
- 応答は `200 {"ok": true, "tweets_inserted": <入った行の数>, "collect_inserted": <collect が新しく入ったか>}` である。`collect` を省いたときは `collect_inserted` が `false` になる。
- 受けるたびに、入れる前に、`fetched_at` が30日より前の `state_tweets` を1回に500行まで消す。

## C2 `GET /api/state/send-input?lookback_hours=36`

- `lookback_hours` は1〜168の整数で、省くと36である。
- `tweets` は、`send_id` が無く、`fetched_at` が `now - lookback_hours` より後の行である。新しい順に3,000行までを読み、`fetched_at` の古い順に並べて返す。3,000行に届いたら、それより古い行は返らない。
- `tweets` の各行は、C1 の列に加えて `received_at` を持つ。行が受け口の DB に入った時刻で、同じ投稿を送り直しても変わらない。`images` は常に配列で返し、値の無い行は `[]` になる。
- `previous_send_started_at` は、`status` が `posted` か `skipped` の送信の回のうち、いちばん新しい `started_at` である。`running`、`failed`、`abandoned` の回は数えない。無ければ null である。切り替えの `baseline` の回は `posted` なので数える。
- `collects` は、`posted` か `skipped` の送信の回のうち最後に始まった回より後に始まった、取得の回の結果である。送信の回が無ければ全部が対象になる。新しい方から50件を、`started_at` の古い順に並べて返す。
- `last_collected_at` は、`status` が `collected` の取得の回の最後の `finished_at` で、無ければ null である。
- `last_send` は、`id` の最も大きい送信の回の `id`、`status`、`started_at`、`finished_at` である。`running` も含む。無ければ null である。
- `pending` は、`rejected` が null の控えを `kind`、`key` の順に100件まで返す。`key` は時刻の順に並ぶ形なので、同じ `kind` の中は古い順になる。

## C3 `POST /api/state/sends`

- 本文は `{"started_at": ..., "slot_started_at": ...}` か、切り替えのときだけ `{"baseline": true, "started_at": ...}` である。
- 先に、`running` のまま `started_at` から60分を過ぎた送信の回を `abandoned` にして、応答の `abandoned` に入れる。その回が送った扱いにした投稿は、そのままにする。
- `slot_started_at` は、この回が属する定刻の始まりである。`digest.py` が計算して送る。省ける。null は 400 の `invalid` になる。
- 次に、断る理由になる回が無ければ、`running` の送信の回を1件作る。あれば 409 の `recent_send` を返し、本文の `send` にその回の `id`、`status`、`started_at` を入れる。見る処理と作る処理は1つの文にする。同時に2つ来ても、作られるのは1件だけである。

| 本文 | 断る理由になる回 |
| --- | --- |
| `slot_started_at` がある | `running` の回と、`started_at` が `slot_started_at` 以後の `posted` の回 |
| `slot_started_at` が無い | `started_at` が今から6時間以内の `posted` か `running` の回 |

- 前の定刻の回が遅れて `posted` になっても、次の定刻の回は作れる。
- 定刻を越えて遅れた回は、起きた時点の定刻の回として数える。その定刻の回が後から来ると 409 になる。
- 該当する回が複数あるときは、`started_at` がいちばん新しい回を `send` に入れる。
- `baseline` のときはこの決まりを当てない。`posted` の送信の回を1件作り、`send_id` の無い投稿を全部その回のものにする。
- `baseline` の回と `abandoned` にした回の `finished_at` は null のままにする。
- 応答は `201 {"ok": true, "send_id": <id>, "abandoned": [{"id": ..., "started_at": ...}]}` である。

## C4 `PATCH /api/state/sends/{id}`

本文は `consume`（1,000件まで）、`status`、`finished_at`、`passed`、`trends`、`discord_message_ids`、`stats`、`error` のうち1つ以上を持つ。`passed` と `trends` は0以上の整数か null、`stats` と `error` は文字列か null である。`digest.py` は `skipped` と `failed` の回の `discord_message_ids` に `[]` を送る。`digest.py` は `consume` を200件ずつに分けて送る。

| いまの `status` | 本文 | 動き |
| --- | --- | --- |
| `running` | `consume` | `send_id` の無い行だけをこの回のものにする。`200 {"ok": true, "consumed": <数>}` |
| `running` | `status` が `posted` か `skipped` | 回の値を書く。`200 {"ok": true}` |
| `running` | `status` が `failed` | 回の値を書き、この回のものにした投稿の `send_id` を外す。同じ `batch` で行う |
| `running` | `consume` も `status` も無い | 本文にある値だけを書く。`200 {"ok": true}` |
| `posted` | `consume` が無く、`status` が無いか `posted` | `error` だけを書き換え、ほかの値は変えない。`error` が無ければ何も変えない。`200 {"ok": true}` |
| ほか | | 409 の `send_closed`。本文の `send` に回の `id`、`status`、`started_at` を入れる |

`consume` と `status` を両方持つ本文は、`consume` を先に行う。`running` かどうかは、書き換える文の中で確かめる。

## C5 `PUT`・`DELETE /api/state/pending/{kind}/{key}`

- `kind` は `mail` か `web` である。`key` は、`mail` が `YYYYMMDD-HHMMSS`、`web` が号の `id`（`YYYY-MM-DD-HHMM`）である。
- `PUT` の本文は `{"body": <JSON のオブジェクト>, "rejected": <文字列か null>}` である。`rejected` は省けない。`body` の中身は検査しない。メールの控えは `to`（まだ届いていない宛先）を持ち、宛先に届くたびに縮めて書き直すためである。同じ `kind` と `key` があれば上書きする。
- `DELETE` は、無くても `200 {"ok": true}` を返す。

## C6 `PATCH /api/state/tweets`

- `classified` は200件までである。`classified_at` が null の行だけを書き換える。
- 応答は `200 {"ok": true, "updated": <書き換えた行の数>}` である。

## C7 `POST /api/state/classify`

投稿を Workers AI の Clef で判定して答えを返す。D1 は読み書きしない。判定の値を残すには、呼び手が C6 で書き戻す。

```json
{"model": "@cf/cloudflare/clef", "questions": {}, "items": [{"id": "1", "state": {}}]}
```

- `model` は `@cf/cloudflare/clef` だけを受ける。
- `questions` は1〜64問で、値はオブジェクトである。呼び手が `config.toml` の `[clef.questions]` を載せる。Worker は質問としきい値を持たない。
- `items` は1〜20件で、`id` は1〜100字の文字列、`state` はオブジェクトである。
- Worker は1件ごとに `{"model": "clef", "state": <state>, "questions": <questions>}` を binding `AI` に渡す。同時に呼ぶのは6件までで、呼び直しはしない。
- 応答は `200 {"ok": true, "results": [...]}` で、`results` は `items` と同じ順に並ぶ。各要素は `{"id", "answers"}` か `{"id", "error"}` である。`answers` は Workers AI が返した `answers` のままで、中身は検査しない。
- 1件の失敗は、その要素の `error` になる。全件が失敗しても状態は200である。`error` は Workers AI のエラーの文の先頭300字である。
- 要求の開始から45秒で終わらない件と、まだ呼んでいない件は `error` にして返す。`digest.py` が応答を待つのは60秒だからである。
- 形の誤りは400で、形が正しく binding `AI` が無いときは503になる。
- 手元の dev は本物の AI を呼ばない。`.void/project.json` の無い写しには binding が無いので503になる。`platform` が `cloudflare` の checkout では binding だけがあり、200で各件が `error` になる。

### 呼ぶ速さ

Workers AI の Clef の上限は、アカウント全体で毎分500回である（2026-12-30 に [公式の文書](https://developers.cloudflare.com/workers-ai/platform/limits/) で確認）。Worker は速さを抑えない。呼び手は要求を1つずつ順に送り、20件の要求は開始の間隔を2.5秒以上あける。上限を超えた件は `error` になる。

### `digest.py` の使い方

- 呼ぶのは `--state remote` の送信の回だけである。取得の台は `--no-classify` で判定前の投稿を C1 に送る。
- 送信の回は、候補の投稿のうち判定前の行を全部頼んでから選び出す。前の送信の回より後に受け口に入った行を先に、それぞれ取得が新しい順で送る。
- 1回の要求は20件と900,000バイトまでで、開始の間隔を2.5秒以上あける。応答を受けるたびに C6 で書き戻す。ただし `received_at` が `previous_send_started_at` 以前の行の値は、C4 で `status` を `posted` か `skipped` と書けた後に、200件ずつ書き戻す。`--dry-run` は書き戻さない。
- 失敗した件は、20秒と40秒の間を置いて、合わせて3回まで試す。400、401、503 などの直らない状態は1回で呼ぶのをやめる。1件も答えの無い要求が3回続いたら、残りは間を置いた次の周に回す。
- 660秒を過ぎたら次の要求を始めない。残った投稿は次の送信の回が判定し直し、件数を Discord に出す。
- 次の回は、C2 の行のうち `received_at` が `previous_send_started_at` 以前の行を、判定前の行を除いて候補にしない。失敗した回や途中で止まった回はこれらの行の判定を書かないので、次の回に判定前のまま残る。回を終えた後の C6 に失敗した行も判定前のまま残り、次の回が判定し直して候補にする。送った行は `send_id` があるので C2 に出ない。

## 専用の D1（`STATE_DB`）

| 項目 | 値 |
| --- | --- |
| binding | `STATE_DB` |
| `database_name` | `x-tl-digest-state-db` |
| マイグレーション | `web/state-db/migrations/` の `.sql`。`db/migrations/` には置かない |
| ID を書く場所 | `void.config.ts` の `cloudflare.d1_databases` の `STATE_DB` の `database_id` |
| 手元の ID | 同じ項目の `preview_database_id`。手元だけで使う固定の値で、変えない |

`void deploy` が作るのも、マイグレーションを当てるのも、`DB` だけである。`STATE_DB` は作成も適用も手で行う。binding が無いときは受け口が 500 を返す。`DB` は代わりに使わない。`void.config.ts` に仮の値（`REPLACE_WITH_` で始まる `database_id`）がある間は、`scripts/deploy-workers-builds.sh` がデプロイの前に失敗する。

`cloudflare.d1_databases` を書くと、`void.lock.json` の記録は配列ごと置き換わる。`DB` の項目を消すと、号の D1 が別の物になる。`DB` の項目は ID まで書いたまま残す。

`db/schema.ts` の `state_*` の4表と、`DB` に作った同じ表は使わないが残す。`db/schema.ts` から外すと、`void db generate` が DROP のマイグレーションを作る。

### 本番の作り方と当て方

`web/` で、Cloudflare にログインした状態で行う。`<ACCOUNT_ID>` は `void.lock.json` の `account_id` である。3が済むまで `main` にマージしない。

作者の分は1から3まで済んでいる。`STATE_DB` の ID は `void.config.ts` にあり、`0001_state.sql` は適用済みである。1から3は、自分の分を立てるときに行う。

1. 同じ名前の D1 が無いことを `CLOUDFLARE_ACCOUNT_ID=<ACCOUNT_ID> bunx cf d1 list` で確かめてから作る。`CLOUDFLARE_ACCOUNT_ID=<ACCOUNT_ID> bunx cf d1 create --name x-tl-digest-state-db`。出力の ID を控える。同じ名前の D1 があれば作らず、その ID を使う
2. `void.config.ts` の `STATE_DB` の `database_id` を控えた ID に替え、`bun run build` を流す。`void.lock.json` の `resolved.d1_databases` で、`DB` の4項目が変わっておらず、`STATE_DB` の `database_id` が新しい ID であることを確かめる。`bun test tests` を流し、2つのファイルを同じコミットに入れる
3. 当てる。`CLOUDFLARE_ACCOUNT_ID=<ACCOUNT_ID> bunx cf d1 migrations apply <ID> --dir state-db/migrations`。同じ形の `migrations list` で未適用が無いことを確かめる。`CLOUDFLARE_ACCOUNT_ID=<ACCOUNT_ID> bunx cf d1 query <ID> --sql "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"` で4つの表があることを確かめる
4. `main` にマージする。Workers Builds のログでデプロイの成功を確かめる。`/` と `/api/issues?limit=1` が 200 を返し、token の無い `GET /api/state/send-input` が 401 を返すことを確かめる

401 の応答だけでは、`STATE_DB` を読めるかは分からない。token を持つ呼び手が `GET /api/state/send-input` で 200 と `previous_send_started_at` のキーを受ければ、読めている。

### 以後のスキーマの変更

`state-db/migrations/` に次の番号の `.sql` を足す。適用済みのファイルは書き換えない。文は `--> statement-breakpoint` で区切る。`main` にマージする前に、上の3のコマンドで本番に当てる。

手元の D1 には次のように当てる。`void db migrate` は `DB` にしか当てない。

```sh
bunx cf d1 migrations apply 00000000-0000-4000-8000-000000000016 --local --persist-to .void --dir state-db/migrations
```

### 戻し方

マージしたコミットを revert する PR を `main` に入れる。Workers Builds が前の形をデプロイし、受け口は `DB` の `state_*` を読み書きする。`void.config.ts` と `void.lock.json` は一緒に戻す。`STATE_DB` は消さない。`STATE_DB` に入った送信の回の記録は `DB` に移らない。受け口を使う回が本番で動いた後に戻すときは、先に送信の回の Hook を止める。戻した後の受け口は `previous_send_started_at` と `received_at` を返さない。`digest.py` は、`DB` の `state_tweets` の行のうち `send_id` が無く `lookback_hours` 以内のものを全部候補にするので、古い投稿が号に混ざり得る。送信の回を再開する前に、同じ投稿を送り直さないかを確かめる。
