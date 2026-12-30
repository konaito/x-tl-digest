# 状態の受け口と、取得と送信を別の台で動かす回

取得の回と送信の回を別の台で動かすときの経路である。取得の回は、終わりに投稿と回の結果を Web 版の Worker の状態の受け口（`/api/state`）に送る。持ち歩く Mac の取得の回は判定をせず（`--no-classify`）、判定前の投稿を送る。送信の回（`--state remote`）は X に触れず、受け口から行を読み、判定前の行を受け口の `POST /api/state/classify` に判定させてから、要約と送信をする。口の形の正本は `web/STATE_API.md` で、設計は konaito/x-tl-digest#16 にある。

## Sub-features

- `state-db`: 受け口の表は専用の D1（binding `STATE_DB`）にある。公開する号の D1 の `state_*` には行が増えない。
- `state-images`: `tweets` の `images` は `POST /collects` から `GET /send-input` まで配列で往復する。`received_at` と `previous_send_started_at` も返る。
- `state-classify`: `POST /api/state/classify` は Workers AI の Clef で判定する。台本の写しには `.void/project.json` が無く binding `AI` が付かないので、token があって形が正しい要求は 503 `ai_unavailable`、形の誤りは 400 になる。`state-local` はこの2つと 401 を写しに直接送って見る。digest.py からの classify は、台本の中継がにせものの答えを返す。判定の中身は `cd web && bun test tests/classify.test.ts`（にせものの AI）で確かめる。本物の Workers AI は呼ばない。
- `state-auth`: `/api/state` の8口は `Authorization: Bearer <STATE_API_TOKEN>` が要る。token なし、違う token、`NEWS_API_TOKEN` の値は 401 になる。Worker に `STATE_API_TOKEN` が無いときも全部 401 になる。
- `state-collect-push`: `[state]` がある取得の回は、`lookback_hours` 以内に取り、まだ送っていない投稿と、まだ送っていない取得の回の結果を `POST /api/state/collects` に送る。手元の `tweets` と `runs` の `pushed_at` に印が付く。`--no-classify` では判定しない。判定前の投稿もそのまま送る。
- `state-send-remote`: `--state remote` は `POST /sends`、`GET /send-input`、判定前の行の `POST /classify`（20件ずつ、開始の間隔2.5秒以上、約12分まで）と要求ごとの `PATCH /tweets` での書き戻し（前の送信の回から残る行の値は、回を `posted` か `skipped` と書けた後にまとめて書く）、Discord の直前の `PATCH /sends/{id}` の consume、送信、`PATCH /sends/{id}` の posted の順に動く。手元の `data/digest.sqlite` には触らない。
- `state-send-remote-dry-run`: `--state remote --dry-run` は `GET /send-input` と `POST /classify` を呼び、受け口に何も書かない。判定の値は5件までログに `判定の結果` で出す。
- `state-send-remote-empty`: 前の送信の回より後に受け口に入った投稿が無いか、判定を通った投稿が無いか、通った投稿が全部前の送信の回より前に取ったものである送信の回は、Discord の1行だけを送り、`skipped`、終了コード0で終わる。`state-local` はこの分岐を動かさない（`uv run --with pytest pytest tests/test_state.py` で確かめる）。
- `state-collect-laptop`: `--collect --min-interval 30 --wait-network 180`（`launchd/x-tl-digest-laptop-collect.plist`）の歯止めとネットの待ちは、`uv run --with pytest pytest tests/test_laptop.py` で確かめる。
- `state-recent-send`: 送信の回は直近の定刻（`slot_started_at`）を受け口に送る。受け口が `recent_send` で断ったら何もせずに終了コード0で終わる。相手が前の定刻の回なら Discord に1行だけ出す。`slot_started_at` を見ない版の受け口は、6時間以内に始まった `posted` か `running` の回があれば断る。`uv run --with pytest pytest tests/test_send_slot.py` で確かめる。
- `state-send-slot`: `POST /sends` に `slot_started_at` があると、6時間の決まりの代わりに定刻の枠で断る。決まりは `web/STATE_API.md` の C3 にある。`state-local` は段8で受け口に直接送って確かめる。
- `state-send-classify`: 判定できずに残った投稿は、次の送信の回が判定し直す。残っている数は送信の回が Discord に出す。呼び直し、直らないエラー、時間の上限もここで決めている。`uv run --with pytest pytest tests/test_collect_classify.py` で確かめる。
- `state-pending`: 届かなかったメールと号は、受け口の `PUT /pending/{kind}/{key}` に控え、次の送信の回が再送して `DELETE` する。
- `state-rollback`: `--state-rollback` は、受け口の側が送った行に手元で印を付け、判定の値と控えを手元に写し、`skipped` の回を足す。
- `state-baseline`: `--state-baseline` は、手元の最後の送信の回を受け口の基準の送信の回にし、受け口の未送信の行を全部送った扱いにする。

## How to get to it (user POV)

- 取得の台は `config.toml` に `[state]` を書き、`uv run digest.py --collect --no-classify` を launchd で動かす。`cf` は要らない。
- 送信の台は action の決まった命令の run で `uv run --frozen digest.py --state remote` を動かす（`.action/tasks.json`）。
- この地図では本番の受け口を使わない。本番に試しの送信の回を作ると、`last_send` と集計の境目に残り、消す口が無い。

## Driving it with verify.py

Preconditions:

- `verify.py doctor` が終了コード0で、`bunx` と `web/node_modules: present` が出る。
- `claude` はいつもにせものを使うので、ログインは要らない。

- **通しで動かす。** `uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run state-local` を実行する。終了コード0で、全部の項目が PASS になる。`--fake-claude` は付けない（付けると引数の誤りで止まる）。
- **何をしているか。** `web/` の使い捨ての写しを手元の D1 と vite で立て（専用の D1 には `cf d1 migrations apply --local` で当てる）、`.env` に `NEWS_API_TOKEN` と `STATE_API_TOKEN` の乱数を書く。digest.py は別の使い捨てのディレクトリに写し、`config.toml` を置かずに `X_TL_DIGEST_CONFIG` で設定を渡し、`has_keychain` を偽にして秘密を環境変数で渡す。action と同じ形である。Discord とメール送信 API は、台本が 127.0.0.1 に立てるにせものに向ける。受け口の endpoint も同じにせものにし、`/api/state/classify` だけに答えて、ほかは写しに中継する。号は写しの `/api/issues` に本当に送る。
- **通る道。** 取得の回を `--no-classify` にし、送信の回が受け口に判定させる、本番と同じ形を動かす。
- **順番。** 1 取得の回（`--collect --no-classify --no-fetch`）、2 dry-run、3 送信の回、4 重ねて起きた回、5 戻し、6 基準の送信の回、7 `images` つきの投稿を受け口に直接送る、8 `slot_started_at` つきの `POST /api/state/sends` を直接送る（同じ枠は409、次の枠は201、`running` があれば409）。9 判定前の投稿を足して25件にした dry-run で、20件と5件の2回の要求、開始の間隔、書き戻しが無いことを見る。最後に手元の2つの D1 の `state_*` の行数を数える。digest.py が `images` を送って読む往復は、この台本では見ていない。各段の後に `GET /api/state/send-input` を読み、受け口の状態で判定する。
- **認証を見る。** 8口を token なしで叩いて全部 401、`NEWS_API_TOKEN` の値で `send-input` が 401 になる。続けて `classify` を正しい token で叩き、503 と 400 を見る。
- **送信の回を見る。** `3-send.discord.json` に号が1件あり、見出しの2行目が `取得 1回・4件（新規 4件）→ 判定通過 3件` で始まる。メールは宛先ごとに呼ばれる。にせものが断る宛先には、間隔を空けて3回まで送り直すので、この段は10秒ほどかかる。その後、警告の1行が出て、受け口の控えに `to` が届かなかった宛先だけのメールが入る。受け口には判定を通らなかった1件（カレー）だけが未送信で残り、その行の `p_tech` は書き戻された 0.1 になる。

## Evidence

`artifacts/verify-x-tl-digest/<UTC 時刻>-state-local/` に残る。

| ファイル | 中身 |
|---|---|
| `summary.json` | 判定の全項目、FAIL の中身、受け口と写しへの要求の一覧、にせものが受けた要求の一覧 |
| `responses/` | 受け口と写しから受け取った本文 |
| `<段>.stdout.log`、`<段>.stderr.log` | 各段の digest.py の出力 |
| `2-dry-run.discord.json`、`3-send.discord.json` | dry-run が出した payload と、にせものの Discord が受けた号 |
| `config.toml` | `X_TL_DIGEST_CONFIG` に入れた設定。秘密は入っていない |
| `command.txt` | 実行した命令。token は書かない |
| `migrate.log`、`server.log` | 写しの `void db migrate` と vite の出力 |

## Gotchas

- 台本の Workers AI はにせものである。本物の Worker が Clef を呼んだ結果と、判定にかかる時間は、この台本では確かめない。
- 受け口の時刻は `+00:00` の秒までにそろう。digest.py の `now_iso()` と同じ形でないと、受け口の文字列の比べがずれる。
- この台本では、受け口の控えの再送は動かない。控えを作った後の段4は recent_send で止まるためである。pytest で確かめる。
- 判定の細かい分岐（Discord が受け取った後は送った扱いを戻さない、書き戻しの失敗、200件ごとの分割など）は `uv run --with pytest pytest tests/test_state.py` で確かめる。D1 の側の決まり（同時の `POST /sends`、30日の掃除など）は `cd web && bun test tests` で確かめる。
