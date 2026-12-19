---
name: verify-x-tl-digest
description: x-tl-digest（X のおすすめTLから技術トレンドを要約して Discord とメールに送る CLI）の送信の回を、使い捨てのディレクトリで --dry-run --no-fetch で動かし、Discord の payload、メールの HTML、Web版に載せる号の JSON、DB の状態を証拠に残す。digest.py の出力（言語、時刻帯、見出し、メール、Web版の号）、config.toml の読み方、秘密の読み出しを変えたときに使う。本物の Discord、メール、Web版には送らず、X、Clef、Keychain にも届かない。
---

# verify-x-tl-digest

x-tl-digest の利用者が触るのは CLI の `digest.py` である。本物の実行は X から取得し、Clef で判定し、`claude -p` で要約し、Discord とメールに送る。この台本は送信の回を `--dry-run --no-fetch` で動かし、送る直前の中身を確かめる。

## してはいけないこと

- フラグなしの `uv run digest.py` と `launchctl kickstart` は実行しない。本物の Discord とメールに送る。
- 素の `uv run digest.py --dry-run` も実行しない。送信はしないが、本物の cookie で X を取得し、ct0 を Keychain に書き戻し、Clef を呼ぶ。
- 本体の checkout の `config.toml` と `data/digest.sqlite` を写したり読んだりしない。本番の写しで、公開の repo に入れてはいけない値を含む。
- 本番機に ssh で入らない。

## Launch

起動するサーバーは無い。`scripts/verify.py run` が1回ごとに次を行う。

1. `tempfile.mkdtemp` で空の使い捨てのディレクトリを作り、検証する checkout の `digest.py` だけを写す。`digest.py` は自分の置き場所を `ROOT` にするので、DB、ロック、未送信メールもこのディレクトリに閉じる。
2. `config.example.toml` から台本用の `config.toml` を作る。`[mail] enabled = true`、宛先は `agent@example.com` にする。
3. 判定済みの投稿4件（`POSTS`）を入れた `data/digest.sqlite` を作る。`--no-fetch` なので X は呼ばない。判定済みなので Clef も呼ばない。
4. `bin/` に `security` と `cf` のにせものを置く。呼ばれたら `forbidden-calls.log` に記録して終了コード1で終わる。`claude` は入力を `prompt.txt` に残してから本物を起動する。`shutil.which` で3つのにせものが PATH の先頭にあることを確かめ、違えば止める。
5. `digest.py --dry-run --no-fetch --email-preview <証拠>/mail.html --issue-preview <証拠>/issue.json` を走らせる。

準備が済んだ合図は、標準出力の `送信の回を始める（--dry-run）` の行である。本物の `claude -p` を呼ぶので、1回に30秒から2分かかる。

## Doctor

```sh
uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py doctor
```

検証する checkout、コミット、本体の checkout、証拠の置き場、`import digest` の可否、`claude` のパスと版を出す。`artifacts/ is gitignored in the main checkout: False` は、`.gitignore` に `artifacts/` を足した変更が本体の checkout の main にまだ入っていないことを示す。この場合も証拠は置けるが、本体の checkout の `git status` に出る。

## Drive

検証する checkout（worktree でもよい）の根で実行する。

```sh
uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run ja-old-config
uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run en
```

- `ja-old-config`: `language`、`timezone`、`[keychain]`、`[web]` を抜いた config（変更前のキーだけ）で動かす。日本語、+09:00 で出ることと、Web版の号を作らないことを見る。
- `en`: `language = "en"`、`timezone = "America/New_York"`、存在しない Keychain の名前で動かす。`[web]` を有効にし、`endpoint` は閉じたポート（`http://127.0.0.1:9/api/issues`）にする。英語と NY の時刻で出ることと、Web版の号の `id` が日本時間になることを見る。
- `--fake-claude` を付けると、`claude` も決まった答えを返すにせものになる。要約の言語の項目は意味を失うが、`claude` の利用枠を使わない。

終了コードは、判定（`ja-old-config` は11項目、`en` は12項目）が全部 PASS なら0、1つでも FAIL なら1である。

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

## Cleanup

`run` は終わると `finally` で使い捨てのディレクトリを消す。プロセスは残らない。証拠のディレクトリは消さない。証拠を片付けるときは、本体の checkout の `artifacts/verify-x-tl-digest/` から自分で消す。

## Helpers

- `scripts/verify.py doctor`
- `scripts/verify.py run {ja-old-config,en} [--fake-claude]`

どちらも `uv run python` で、検証する checkout の根から呼ぶ。`uv run` が checkout の `.venv`（twifork が入っている）を使う。

## 地図

機能ごとの手順は `features/README.md` から引く。
