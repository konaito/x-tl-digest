# x-tl-digest の検証の地図

x-tl-digest の利用者から見える動きを確かめる手順の正本である。台本を流す前にこの一覧を読み、当たる機能のファイルを手順として使う。

## Baseline preconditions

- 検証する checkout の根で `uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py doctor` が終了コード0で終わる。
- 本物の `claude -p` を使う回では、`claude` がログイン済みである。
- 本体の checkout の `config.toml` と `data/` には触らない。台本は自分で作った使い捨てのディレクトリだけを使う。

## Driving conventions

- 送信の回は `verify.py run <シナリオ>` だけで動かす。フラグなしの `digest.py` と、素の `--dry-run` は使わない。
- 取得だけの回（`--collect`）と判定（Clef）は、この台本では動かさない。本物の X と Workers AI を呼ぶため。これらは `uv run --with pytest pytest` のにせもので確かめる。
- 秘密の読み出しは macOS では Keychain に固定されていて、環境変数の側を CLI から動かす方法が無い。pytest で確かめる。

## Proof and skip reporting

- 証拠は本体の checkout の `artifacts/verify-x-tl-digest/` に残し、報告にはそのパスと `summary.json` の判定を書く。
- `--fake-claude` で流した回は、要約の言語を確かめたことにしない。
- pytest で確かめた項目を、台本で確かめたと書かない。

## Features

- [送信の回の dry-run](./send-dry-run.md): Discord の payload、メール、Web版の号、DB の状態。
- [出力の言語と時刻帯](./output-language.md): `language` と `timezone`。
- [秘密の読み出し](./secrets.md): Keychain、`[keychain]`、環境変数、ct0 の書き戻し。
