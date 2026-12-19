# 送信の回の dry-run

送信の回は、たまった判定済みの投稿を `claude -p` で要約し、Discord とメールに送り、`[web]` が有効なら Web版の受け取り API に号を POST する。`--dry-run` は送らずに、送るはずの Discord の payload を標準出力に出し、`--email-preview` でメールの HTML を、`--issue-preview` で Web版の号の JSON を書き出す。

## Sub-features

- `send-header`: 見出しの1行目に題と時刻、2行目に取得と判定の件数が出る。
- `send-embeds`: トピックごとの embed に、要約、AIの所感、主要ツイート、NotebookLM 用のソースが出る。
- `send-mail`: メールの件名、本文、HTML が作られる。
- `send-web-issue`: `[web]` が有効なら Web版の号が作られる。`id` は `timezone` にかかわらず日本時間の `YYYY-MM-DD-HHMM`。dry-run は POST も token の読み出しもしない。
- `send-web-keywords`: `[web]` が有効なら、要約の指示に語の選び方が入り、号の各トピックに `keywords` が付く。`/api/keywords` に届かなければ、候補語なしで進む。`keywords` はメールと Discord には出ない。
- `send-web-images`: `[web]` が有効なら、号の主要ツイートのうち画像のある投稿に `images`（https、pbs.twimg.com、4枚まで）が付く。画像の無い投稿には付かない。`images` はメールと Discord には出ない（#38）。
- `send-no-consume`: dry-run は投稿を送信済みにせず、`runs` に `dry_run` を残す。

## How to get to it (user POV)

- `uv run digest.py --dry-run --email-preview mail.html` を打つ（本物の取得と判定が走るので、この地図では使わない）。
- 台本では `verify.py run ja-old-config` で同じ経路を、取得と判定を除いて通す。

## Driving it with verify.py

Preconditions:

- `verify.py doctor` が終了コード0。
- `claude` がログイン済み。

- **送信の回を動かす。** `uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run ja-old-config` を実行する。終了コード0で、11項目が全部 PASS になる。
- **見出しを見る。** `summary.json` の `header` が `**XおすすめTLの技術トレンド** MM/DD HH:MM` で始まり、2行目が `取得 0回・0件（新規 0件）→ 判定通過 4件 → Nトピック` になる。
- **embed を見る。** `discord.json` の各 embed の `fields` の `name` が `主要ツイート`、ソースがあれば `NotebookLM用ソース` になる。`description` に `**AIの所感**` が入る。
- **メールを見る。** `mail.html` の h1 が `XおすすめTLの技術トレンド` で、`summary.json` の `subject_log` の件名が `XおすすめTLの技術トレンド MM/DD HH:MM（Nトピック）` になる。
- **Web版の号を見る。** `run en` の `issue.json` の `id` が日本時間、`sent_at` が NY のオフセット、`topics` の数が `discord.json` の embed の数と同じになる。`summary.json` の `issue_log` に `Web版に載せる号: <id>（Nトピック）` が出る。`run ja-old-config` では `issue.json` ができない。
- **Web版の号の keywords を見る。** `run en` の `issue.json` の各トピックの `keywords` が、最大5語、1〜40字、照合キーで重ならない配列になる。本物の `claude` では語が1つ以上ある。`--fake-claude` は語を返さないので空配列になる。`en` の `endpoint` は閉じたポートなので、`stdout.log` に `索引の語を読めなかった（候補語なしで要約する）` が出る。`ja-old-config` の `prompt.txt` には `keywords` が出ない。
- **Web版の号の images を見る。** 台本は投稿1にだけ画像の URL を2件入れて DB を作る。`run en` の `issue.json` で、投稿1の `posts[]` の `images` がその2件と同じになり、ほかの投稿の `posts[]` には `images` が無い。投稿1が号に入らなかった回も FAIL になる。
- **Web版の失敗と再送。** POST の失敗、再試行、`data/pending_web/` への保存と再送は、この台本では動かさない。`uv run --with pytest pytest tests/test_web.py` で確かめる。
- **消費していないことを見る。** `runs.json` の最後の行の `status` が `dry_run` で、判定の「投稿を1件も消費していない」が PASS になる。

## Gotchas

- 台本の投稿4件のうち1件は雑談（カレー）なので、トピックの数は `claude -p` の判断で1か2になる。件数を固定値で判定しない。
- 見出しの2行目の「取得 0回」は `--no-fetch` のためで、不具合ではない。
- `ja-old-config` は `[keychain]` を抜くので、既定の Keychain の名前を使う設定になる。`security` のにせものが読み出しを止めるので、本物の値には届かない。
- `security` のにせものは `claude` 自身の認証の読み出しも止める。台本は `claude` を起動するときだけ PATH を元に戻している。この戻しを消すと `Not logged in` で落ちる。
