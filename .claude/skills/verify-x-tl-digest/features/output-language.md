# 出力の言語と時刻帯

`config.toml` の `language` は、要約の指示と、Discord とメールに出す文字列の言語を決める。`timezone` は、ログ、Discord の見出し、メールに出す時刻の時刻帯を決める。どちらも省くと日本語、+09:00 になる。DB の時刻は設定にかかわらず UTC で残る。

## Sub-features

- `lang-default`: キーが無いと日本語で出る。
- `lang-en`: `language = "en"` で、要約と所感、見出し、フィールド名、メールが英語になる。投稿の本文は訳さない。
- `tz-display`: `timezone` で、ログ、見出し、メールの時刻が変わる。
- `tz-storage`: DB の `fetched_at`、`started_at` などは UTC のまま。
- `settings-invalid`: 知らない言語、時刻帯、`[keychain]` のキーでは、何もせずに止まる。

## How to get to it (user POV)

- `config.toml` の最初のテーブルより上に `language = "en"` と `timezone = "America/New_York"` を書き、`digest.py` を走らせる。
- 台本では `verify.py run en` が同じ設定の config を作る。

## Driving it with verify.py

Preconditions:

- `verify.py doctor` が終了コード0。
- `claude` がログイン済み（`--fake-claude` では言語の確かめにならない）。

- **英語で動かす。** `uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run en` を実行する。終了コード0で、12項目が全部 PASS になる（Web版の号の2項目を含む）。
- **見出しを見る。** `summary.json` の `header` が `**Tech trends on your X timeline** MM/DD HH:MM` で始まり、時刻が America/New_York の今になる。2行目は `Fetches: 0, posts: 0 (0 new) → passed: 4 → topics: N`。
- **要約の言語を見る。** `discord.json` の embed の題、要約、所感に、かなも漢字も入っていない。台本の投稿は日本語なので、英語で返れば設定が効いている。
- **指示を見る。** `prompt.txt` の `Posts:` より前が英語で、`4. Write in English.` を含む。
- **メールを見る。** `mail.html` の h1 が `Tech trends on your X timeline`、フッターが `Sent automatically by x-tl-digest.` になる。
- **既定を見る。** `run ja-old-config` の結果と比べ、キーを抜いた config では日本語と JST の時刻で出ることを確かめる。
- **保存の形を見る。** `runs.json` の `started_at` と `finished_at` が `+00:00` で終わる。
- **設定の誤り。** 台本では動かさない。`uv run --with pytest pytest tests/test_settings.py -k bad_settings` で確かめる。

## Gotchas

- 要約の言語の判定は、文字種（かなと漢字の有無）で見ている。英語の要約に日本語の固有名詞が混ざると FAIL になる。そのときは `discord.json` を読んで判断し、判定を緩めずに理由を報告に書く。
- ログ、`runs.error`、コマンドのヘルプは、`language` にかかわらず日本語のままである。警告のコロンの後ろに出る `digest.py` 自身のエラーの説明も日本語のまま。
- `timezone` は表示だけを変える。launchd と cron の起動時刻は変わらない。
