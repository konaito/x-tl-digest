# 秘密の読み出し

`digest.py` は、X の cookie、Discord の Webhook URL、メール送信 API の URL と token、Web版の受け取り API の token を、macOS では Keychain から、それ以外では環境変数から読む。Keychain の項目名は `config.toml` の `[keychain]` で変えられる。X が ct0 を更新したとき、macOS では Keychain に書き戻し、それ以外ではログに1行残す。

## Sub-features

- `secrets-keychain-default`: `[keychain]` が無ければ、今までの項目名を読む。
- `secrets-keychain-config`: `[keychain]` の値で項目名が変わる。
- `secrets-env`: macOS 以外では `X_TL_DIGEST_X_COOKIES`、`X_TL_DIGEST_DISCORD_WEBHOOK`、`X_TL_DIGEST_MAIL_URL`、`X_TL_DIGEST_MAIL_TOKEN`、`X_TL_DIGEST_WEB_TOKEN` を読む。
- `secrets-env-missing`: 環境変数が無いと、その名前を出して失敗する。
- `secrets-macos-ignores-env`: macOS では環境変数があっても Keychain を読む。
- `ct0-writeback`: macOS では書き戻し、それ以外ではログに1行残す。

## How to get to it (user POV)

- macOS では `security add-generic-password` で項目を入れ、`digest.py` を走らせる。
- Linux では環境変数を書いたファイルを読み込んでから `digest.py` を走らせる（README の「Linux で cron から動かす」）。

## Driving it with verify.py

Preconditions:

- 本物の秘密を読む経路は、この台本では動かさない。`security` のにせものが読み出しを止める。

- **Keychain に届かないことを見る。** `verify.py run ja-old-config` と `run en` の判定「Keychain（security）と Clef（cf）を呼んでいない」が PASS になる。
- **環境変数の側。** macOS では CLI から動かせないので、`uv run --with pytest pytest tests/test_settings.py -k "secret or environment or keychain or ct0"` を実行し、全部 passed になることを見る。

## Gotchas

- 読み分けは `sys.platform == "darwin"` で決まる。macOS で環境変数の側を CLI から通す方法は無い。Linux の機械か Linux のコンテナで動かした結果は、まだ取っていない。
- 素の `--dry-run` は本物の cookie を読み、ct0 を Keychain に書き戻すことがある。秘密を確かめる目的でも使わない。
