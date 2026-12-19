# 送信の回の dry-run

送信の回は、たまった判定済みの投稿を `claude -p` で要約し、Discord とメールに送る。`--dry-run` は送らずに、送るはずの Discord の payload を標準出力に出し、`--email-preview` でメールの HTML を書き出す。

## Sub-features

- `send-header`: 見出しの1行目に題と時刻、2行目に取得と判定の件数が出る。
- `send-embeds`: トピックごとの embed に、要約、AIの所感、主要ツイート、NotebookLM 用のソースが出る。
- `send-mail`: メールの件名、本文、HTML が作られる。
- `send-no-consume`: dry-run は投稿を送信済みにせず、`runs` に `dry_run` を残す。

## How to get to it (user POV)

- `uv run digest.py --dry-run --email-preview mail.html` を打つ（本物の取得と判定が走るので、この地図では使わない）。
- 台本では `verify.py run ja-old-config` で同じ経路を、取得と判定を除いて通す。

## Driving it with verify.py

Preconditions:

- `verify.py doctor` が終了コード0。
- `claude` がログイン済み。

- **送信の回を動かす。** `uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run ja-old-config` を実行する。終了コード0で、10項目が全部 PASS になる。
- **見出しを見る。** `summary.json` の `header` が `**XおすすめTLの技術トレンド** MM/DD HH:MM` で始まり、2行目が `取得 0回・0件（新規 0件）→ 判定通過 4件 → Nトピック` になる。
- **embed を見る。** `discord.json` の各 embed の `fields` の `name` が `主要ツイート`、ソースがあれば `NotebookLM用ソース` になる。`description` に `**AIの所感**` が入る。
- **メールを見る。** `mail.html` の h1 が `XおすすめTLの技術トレンド` で、`summary.json` の `subject_log` の件名が `XおすすめTLの技術トレンド MM/DD HH:MM（Nトピック）` になる。
- **消費していないことを見る。** `runs.json` の最後の行の `status` が `dry_run` で、判定の「投稿を1件も消費していない」が PASS になる。

## Gotchas

- 台本の投稿4件のうち1件は雑談（カレー）なので、トピックの数は `claude -p` の判断で1か2になる。件数を固定値で判定しない。
- 見出しの2行目の「取得 0回」は `--no-fetch` のためで、不具合ではない。
- `ja-old-config` は `[keychain]` を抜くので、既定の Keychain の名前を使う設定になる。`security` のにせものが読み出しを止めるので、本物の値には届かない。
- `security` のにせものは `claude` 自身の認証の読み出しも止める。台本は `claude` を起動するときだけ PATH を元に戻している。この戻しを消すと `Not logged in` で落ちる。
