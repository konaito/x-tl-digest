# x-tl-digest の検証の地図

x-tl-digest の利用者から見える動きを確かめる手順の正本である。台本を流す前にこの一覧を読み、当たる機能のファイルを手順として使う。利用者から見える面は、CLI の `digest.py` と、Web 版（`web/`、https://news.konaito.com）の2つである。

## Baseline preconditions

- 検証する checkout の根で `uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py doctor` が終了コード0で終わる。
- 本物の `claude -p` を使う回では、`claude` がログイン済みである。
- 本体の checkout の `config.toml` と `data/` には触らない。台本は自分で作った使い捨てのディレクトリだけを使う。
- Web 版の回では、`doctor` に `bunx`、`agent-browser`、`web/node_modules: present` が出る。この3行は表示だけで、`doctor` の終了コードには入らない。

## Driving conventions

- 送信の回は `verify.py run <シナリオ>` だけで動かす。フラグなしの `digest.py` と、素の `--dry-run` は使わない。
- 取得だけの回（`--collect`）と判定（Clef）は、この台本では動かさない。本物の X と Workers AI を呼ぶため。これらは `uv run --with pytest pytest` のにせもので確かめる。
- 秘密の読み出しは macOS では Keychain に固定されていて、環境変数の側を CLI から動かす方法が無い。pytest で確かめる。
- Web 版は `verify.py run web-local`（使い捨ての写しと手元の D1）と `verify.py run web-prod`（本番を読むだけ）で動かす。
- 状態の受け口と `--state remote` は `verify.py run state-local` で動かす。本番の `/api/state` には書かない。`web/` で `bunx vite` を起動せず、5317 の dev サーバーと `web/.void` の手元の D1 には触らない。
- 本番の `POST /api/issues` は、token なしと違う token だけを送る。Keychain の `x-tl-digest.news-token` は読まない。
- 本番の `POST /api/push/subscriptions` には本文 `{}` だけを送る。正しい形の購読を送ると、本番の号が載るたびに、Worker がその endpoint へ通知を送る。
- 通知は本物の push のサービスに送らない。`web-local` は `PUSH_TEST_RECEIVER` で手元の受け口に向ける。

## Proof and skip reporting

- 証拠は本体の checkout の `artifacts/verify-x-tl-digest/` に残し、報告にはそのパスと `summary.json` の判定を書く。
- `--fake-claude` で流した回は、要約の言語を確かめたことにしない。
- pytest で確かめた項目を、台本で確かめたと書かない。
- `web-prod` は正しい token の POST をしないので、本番で受け取りが通ることは確かめたことにしない。
- 通知は手元の受け口で復号して確かめる。本物のブラウザが通知を出すこと、本物の push のサービスが受け付けること、通知の許可の流れは、この台本では確かめていない。

## Features

- [送信の回の dry-run](./send-dry-run.md): Discord の payload、メール、Web版の号、DB の状態。
- [出力の言語と時刻帯](./output-language.md): `language` と `timezone`。
- [秘密の読み出し](./secrets.md): Keychain、`[keychain]`、環境変数、ct0 の書き戻し。
- [Web 版](./web.md): news.konaito.com のトップ（最新2号）、バックナンバー（`/archive`）、号のページ、キーワード索引（`/keywords`）、検索、出口（JSON、Markdown、Atom、llms.txt、一覧の API、キーワードの API）、受け取りの API、PWA（manifest、アイコン、service worker、Chromium のインストールの判定、入れるボタン）、Web Push の通知と購読の口。
- [状態の受け口と、取得と送信を別の台で動かす回](./state.md): `/api/state` の7口、取得の回の送り出し、`--state remote`、戻しと基準の送信の回。
