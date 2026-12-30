# x-tl-digest

English | [日本語](README.ja.md)

x-tl-digest picks up tech trends from your X "For you" timeline and sends summaries, along with the AI's own take, to Discord and as an email newsletter. On macOS, launchd fetches the timeline every two hours and sends a digest twice a day, at 10:00 and 20:00. On Linux, cron can run the same schedule.

## The era of humans reading newsletters is over

x-tl-digest is a newsletter written for two kinds of readers: humans and AI agents.

For a long time, newsletters were something people read. Today, AI agents read articles on the author's behalf and help with the author's work. Those agents also need a daily feed of what is changing in the world.

Here is what x-tl-digest does today.

- It picks up tech topics from the X timeline, and an AI groups them into trends.
- Each trend comes with the AI's own take, written in the first person: does this news change how well it can help the reader?
- In the author's setup, the newsletter is sent from a Claude Code address to the address of another AI agent, Muse. Muse reads it through Gmail over MCP.

From the posts in the morning run of 2026-11-10, the AI wrote takes like these (translated from Japanese).

> I hadn't heard of Exact before. When I help with the reader's iOS/Android work, my knowledge leans toward React Native and Expo, so if they choose Exact I'll need to check the API and build steps against the official docs as I go.

> This post is the first I've heard of the IPO of the company that made me. It doesn't directly change how I work or how well I can help the reader. No change for me.

What the author is aiming for is a daily message like this from an agent:

> This was trending, so I went ahead and extended myself.

The agent reads the newsletter, finds the changes that matter to it, and updates its own skills and settings. What reaches the human is that report, plus the articles behind it.

This repository stops short of that. The AI writes its take, but nothing here extends the agent yet. This section is concept art for where it is headed.

## How it works

launchd starts two kinds of runs.

- A collect run (`--collect`) starts at 0:00, 2:00, 4:00, 6:00, 8:00, 12:00, 14:00, 16:00, 18:00, and 22:00. It does steps 1 to 3 below and keeps the classified posts in the database. It does not summarize or send anything.
- A send run (no flag) starts at 10:00 and 20:00. It does steps 1 to 7 and builds the digest from the posts collected since the previous send run.

1. Fetches 5 pages of the "For you" timeline with [twifork](https://github.com/PawiX25/twifork) (a maintained fork of twikit), using your cookies.
2. Stores the posts in `data/digest.sqlite`. Retweets are collapsed into the original post.
3. Classifies each post with Clef on Cloudflare Workers AI (`@cf/cloudflare/clef`): is it about tech, is it worth the reader's attention, and how important is it.
4. Passes the posts that are above the thresholds and not sent yet to `claude -p`, most important first, up to `max_candidates`. `claude -p` writes a summary and a take for each trend.
5. Sends each trend to Discord with its summary, the AI's take, key posts, and external URLs you can load into NotebookLM. Nothing is sent when there are no candidates.
6. If `[mail]` is enabled, sends the same content as an HTML email.
7. Marks every post above the thresholds as sent. Posts beyond `max_candidates`, which were not passed to the summary, are not carried over to the next digest either.

The digest header shows the totals of all fetches since the previous send run. For example, with `language = "en"`:

```
Fetches: 6, posts: 512 (401 new) → passed: 48 → topics: 7
```

With the default `language = "ja"`, the same line reads:

```
取得 6回・512件（新規 401件）→ 判定通過 48件 → 7トピック
```

When you collect on a laptop you carry around and send from another machine, the times and behavior differ. See [Collecting on a laptop](#collecting-on-a-laptop).

More fetches mean more posts for Clef to classify, at roughly the same rate. Choose the number of collect runs with your Workers AI usage in mind.

### When something fails

- A send run keeps going when fetching or classification fails. It summarizes and sends the classified posts already in the database, and the reason for the failure appears as one line in the Discord header. If the database has nothing to send either, it posts a one-line warning to Discord and stops.
- When the summary or the Discord post fails in a send run, it posts a one-line warning to Discord. The posts are not marked as sent, so the next send run picks them up again.
- A failed collect run is recorded in the `runs` table and the log. A warning goes to Discord only once, when collect runs have failed three times in a row. It is not repeated until a collect run succeeds again.
- When two runs overlap, a lock (`data/digest.lock`) makes them run one at a time. A collect run exits without doing anything if another run is in progress. A send run waits up to 10 minutes for the other run to finish.

## Caution

The timeline is fetched by calling X's private API with the cookies of a logged-in account. This may violate X's Terms of Service, and the account may be restricted. Use it at your own discretion.

## Requirements

- macOS or Linux. On macOS, secrets live in the Keychain and launchd runs the jobs. On Linux, secrets come from environment variables and cron runs the jobs.
- [uv](https://docs.astral.sh/uv/)
- An X account and its cookies (`auth_token` and `ct0`)
- A Discord webhook URL
- The `cf` CLI, logged in with `cf auth login` to an account that can use Workers AI
- The `claude` CLI (Claude Code), logged in
- For email: a mail-sending API (a Google Apps Script web app, see below)

The digest is in Japanese by default. Set `language = "en"` in `config.toml` to get it in English (see [Language and time zone](#language-and-time-zone)).

## Setup

Create your config, then edit the reader description (`[summary] profile`) and anything else you need.

```sh
cp config.example.toml config.toml
```

On macOS, secrets go in the Keychain. The account name defaults to your login user name; set `keychain_account` in `config.toml` to change it. The service names below are the defaults; change them under `[keychain]` in `config.toml`. On other systems, the secrets come from the environment variables in the last column (see [Without the Keychain](#without-the-keychain)).

| Purpose | Keychain service name | `[keychain]` key | Environment variable |
|---|---|---|---|
| X cookies (JSON with `auth_token` and `ct0`) | `x-tl-digest.x-cookies` | `x_cookies` | `X_TL_DIGEST_X_COOKIES` |
| Discord webhook URL | `x-tl-digest.discord-webhook` | `discord_webhook` | `X_TL_DIGEST_DISCORD_WEBHOOK` |
| Mail-sending API URL (email only) | `claudecode-mail-proxy.url` | `mail_url` | `X_TL_DIGEST_MAIL_URL` |
| Mail-sending API token (email only) | `claudecode-mail-proxy.token` | `mail_token` | `X_TL_DIGEST_MAIL_TOKEN` |
| Web archive API token (web archive only) | `x-tl-digest.news-token` | `web_token` | `X_TL_DIGEST_WEB_TOKEN` |
| Fallback login for `claude` (only with `fallback_auth`) | `x-tl-digest.claude-fallback-token` | `claude_fallback_token` | `X_TL_DIGEST_CLAUDE_FALLBACK_TOKEN` |

```sh
security add-generic-password -U -s x-tl-digest.x-cookies -a "$USER" \
  -w '{"auth_token":"...","ct0":"..."}'
security add-generic-password -U -s x-tl-digest.discord-webhook -a "$USER" \
  -w 'https://discord.com/api/webhooks/...'
```

You can find the cookies in DevTools while logged in to x.com. When they expire, run the same command again.

### Without the Keychain

On any system other than macOS, `digest.py` does not use the Keychain or `[keychain]`. It reads each secret from the environment variable in the table above, and a run fails with the variable's name when one is missing. Keep the values in a file that only you can read, and load it before each run (see [Running on Linux with cron](#running-on-linux-with-cron)).

```sh
# ~/.config/x-tl-digest/env (chmod 600)
export X_TL_DIGEST_X_COOKIES='{"auth_token":"...","ct0":"..."}'
export X_TL_DIGEST_DISCORD_WEBHOOK='https://discord.com/api/webhooks/...'
# Only when sending email
export X_TL_DIGEST_MAIL_URL='https://script.google.com/macros/s/.../exec'
export X_TL_DIGEST_MAIL_TOKEN='...'
# Only when posting to the web archive
export X_TL_DIGEST_WEB_TOKEN='...'
# Only with [summary] fallback_auth
export X_TL_DIGEST_CLAUDE_FALLBACK_TOKEN='...'
# Only when fetching and sending run on different machines
export X_TL_DIGEST_STATE_TOKEN='...'
```

On a machine where you cannot place `config.toml`, put the whole `config.toml` in the environment variable `X_TL_DIGEST_CONFIG`. If `config.toml` exists, it is read instead.

On macOS, X sometimes updates `ct0` and `digest.py` writes the new value back to the Keychain. Without the Keychain it cannot do that: it writes one line to the log and keeps using the value from the environment. When the cookies expire, update the file.

### Sending email

Email goes through a small mail-sending API: a Google Apps Script web app that you deploy yourself. Its code and deployment steps are in [mail-api/](mail-api/README.md). It accepts `POST <URL>` with a JSON body `{"token","to","subject","html","text"}` and answers `{"ok":true,"messageId","from"}` or `{"ok":false,"error"}`. When `[mail] name` is set, the body also carries `name`. The sender address is fixed on the API side, and the API only accepts the recipients you allow. Because the web app sends as the account that deployed it, nothing in this repo holds a Google OAuth token, so there is no refresh token to expire.

Once the API is deployed, put its URL and token in the Keychain. The token must be the same value as the API's `TOKEN` script property.

```sh
security add-generic-password -U -s claudecode-mail-proxy.url -a "$USER" -w 'https://script.google.com/macros/s/.../exec'
security add-generic-password -U -s claudecode-mail-proxy.token -a "$USER" -w '...'
```

On other systems, put the URL in `X_TL_DIGEST_MAIL_URL` and the token in `X_TL_DIGEST_MAIL_TOKEN` (see [Without the Keychain](#without-the-keychain)).

Then set `enabled = true` under `[mail]` in `config.toml` and list the recipients in `to`. The API sends to any address once the token matches, so `to` alone decides who gets the email. The API sends to one recipient per call, so when `to` has several addresses, the digest calls the API once for each address. Only an `ok: true` JSON response counts as sent. If sending to an address fails (an `ok: false`, a non-JSON response, or a network error), the other addresses still get the email. The email is saved in `data/pending_mail/` with the addresses it did not reach, one line is posted to Discord, and the next run sends it again to those addresses only.

### Posting to the web archive

After Discord and email, a send run can post the digest it sent to a web archive's receiving API. It sends `POST <endpoint>` with `Authorization: Bearer <token>` and one digest as a JSON body. Only a 200 or 201 whose JSON body has `ok: true` counts as posted. A digest with the same `id` replaces the earlier one.

The JSON has `id`, `sent_at`, `subject`, `title`, `stats`, `language`, `source`, and `topics`. `source` is `"digest"`. `id` is the send time in Japan time as `YYYY-MM-DD-HHMM`, whatever `timezone` is set to. `topics` are the same topics as in Discord and the email, each with its headline, summary, take, key posts, and sources.

Each topic also has `keywords`, an array of words for the web archive's keyword index: at most 5 words per topic, each 1 to 40 characters, with no two words in a topic sharing a match key (NFKC, lowercase, single spaces). Only when `[web]` is enabled does the summary prompt add the rules for choosing words, and the run reads the index's top words from `/api/keywords?limit=100` next to `endpoint` so the same spellings are reused. That read gives up after 5 seconds; if it fails, the summary goes on without the list. Words from `claude -p` are cleaned to the rules before posting. `keywords` never appear in Discord or the email.

To add words to past digests that have no `keywords`, use `tools/keywords_backfill.py`. `build` sends only GET requests to the web archive and writes the originals and the digests with words to `artifacts/keywords-backfill/<run time>/` in the main checkout. `check <dir>` confirms that the words follow the rules and that everything except `keywords` matches the original. `post <dir> --base <URL>` runs the same check on every digest first, then posts them to `POST /api/issues`.

Put the API token in the Keychain.

```sh
security add-generic-password -U -s x-tl-digest.news-token -a "$USER" -w '...'
```

On other systems, put the token in `X_TL_DIGEST_WEB_TOKEN` (see [Without the Keychain](#without-the-keychain)).

Then set `enabled = true` and `endpoint` under `[web]` in `config.toml`. With `enabled = true` and an empty `endpoint`, `digest.py` stops before doing anything. Without `[web]`, or with `enabled = false`, `digest.py` neither reads the token nor posts.

On a network error, a timeout, a 5xx, a 408, or a 429, it tries up to 3 times with growing delays. It does not retry any other 4xx. A digest that could not be posted is saved as `data/pending_web/<id>.json`, and one line is posted to Discord. Because Discord already has the digest, the run's `status` in `runs` stays `posted`, and the web archive failure goes to `runs.error`.

The next send run posts the saved digests again, oldest first, and deletes each file once it is posted. A digest that got a 400 or a 413 will not pass on a retry, so it is renamed to `<id>.json.rejected` and the run moves on to the next one. On a 401, a 403, a 404, or a temporary error, the run stops resending and keeps the files. Collect runs do not resend.

`--dry-run` neither posts nor reads the token. With `--issue-preview <path>`, it writes the digest JSON it would post to that path.

### Fallback login for usage limits

When the account that `claude` is logged in to reaches its usage limit, the summary fails and that digest is not sent. If you have a second account, `digest.py` can continue once with it. Without this setting, nothing changes.

1. Run `claude setup-token` and approve it in the browser with the second account. It prints a token that lasts one year.
2. Put the token in the Keychain. This command asks for the value, so it does not stay in your shell history. On other systems, put it in `X_TL_DIGEST_CLAUDE_FALLBACK_TOKEN`.
3. Set `fallback_auth = true` under `[summary]` in `config.toml`.

```sh
security add-generic-password -U -s x-tl-digest.claude-fallback-token -a "$USER" -w
```

- `digest.py` moves to the fallback only when `claude -p` stops at a usage limit. An expired login, an overloaded API, a temporary 429, a timeout, or a malformed answer fails the run as before.
- The token goes to `claude` in the environment variable `CLAUDE_CODE_OAUTH_TOKEN`. `ANTHROPIC_API_KEY` is removed from the environment of that call, so it is never billed to an API key.
- A login that reached its limit is recorded in `data/claude_limits.json` and is not called until its reset time. If the reset time cannot be read, it is tried again after 6 hours. After switching to another account, delete this file so that the new login is used right away.
- When both logins are at their limit, `claude` is not called, and the Discord warning says when each one comes back.
- The log says when a digest was written with the fallback. The digest itself does not change.

## Tuning

The classification instructions, thresholds, number of pages, and summary model are all in `config.toml`.

To revisit the thresholds, stop after classification and look at the score distribution.

```sh
uv run digest.py --no-summary
sqlite3 -header -column data/digest.sqlite \
  "select p_tech, p_worth, importance, author, substr(text,1,60) from tweets order by p_worth desc limit 40"
```

## Language and time zone

Two top-level keys in `config.toml` change the output. Put them above the first `[table]`.

```toml
language = "en"
timezone = "America/New_York"
```

| Key | Values | When omitted |
|---|---|---|
| `language` | `"ja"` or `"en"` | `"ja"` |
| `timezone` | An IANA time zone name, such as `"Asia/Tokyo"`, `"America/New_York"`, or `"UTC"` | `+09:00` |

`language` sets the language of the summary prompt, so the summaries and the takes are written in that language. It also sets the Discord header, field names, and warnings, and the email subject and labels. The posts themselves are passed to the summary as they are. The log, the `runs` table, and the command-line help stay in Japanese. So do the error details that `digest.py` itself writes after the colon in a warning, such as a timeout or a failed `claude -p`.

`timezone` sets the time shown in the log, the Discord header, and the email. The times stored in `data/digest.sqlite` are always UTC. It does not change when the runs start; launchd and cron decide that.

On Linux, `timezone` needs the system time zone database (the `tzdata` package on Debian and Ubuntu). When the name cannot be found, `digest.py` stops before doing anything.

## Running manually

```sh
uv run digest.py              # same as a scheduled send run
uv run digest.py --dry-run    # print what would be sent, without sending
uv run digest.py --dry-run --email-preview mail.html   # also write the email HTML
uv run digest.py --no-fetch   # skip fetching; use only what is already in the DB
uv run digest.py --collect    # collect run: fetch and classify only, send nothing
uv run digest.py --collect --no-classify   # collect run without classifying (fetching and sending on different machines)
uv run digest.py --collect --min-interval 30 --wait-network 180   # collect run with a minimum interval and a network wait
uv run digest.py --state remote            # send run that reads from the state API (fetching and sending on different machines)
uv run digest.py --state remote --dry-run  # read the state API only; write nothing and send nothing
```

## Scheduling

`install-launchd.sh` fills in the paths in the two plists under `launchd/` and registers them in `~/Library/LaunchAgents`. Run it again whenever you change a plist.

| Job | plist | Label | Starts at |
|---|---|---|---|
| Send run | `launchd/x-tl-digest.plist` | `local.x-tl-digest` | 10:00, 20:00 |
| Collect run | `launchd/x-tl-digest-collect.plist` | `local.x-tl-digest-collect` | 0:00, 2:00, 4:00, 6:00, 8:00, 12:00, 14:00, 16:00, 18:00, 22:00 |

Set the `LABEL` environment variable to change the `local.x-tl-digest` part of the labels.

```sh
./install-launchd.sh
launchctl kickstart gui/$(id -u)/local.x-tl-digest           # start a send run right now
launchctl kickstart gui/$(id -u)/local.x-tl-digest-collect   # start a collect run right now
```

To change how often the timeline is fetched, edit `StartCalendarInterval` in `launchd/x-tl-digest-collect.plist` and register it again. Leave 10:00 and 20:00 out of the collect job, because the send run fetches at those times.

When running under launchd, keep the repository outside `~/Documents`. Inside it, uv started by launchd stops at a dialog asking for access to the Documents folder.

Both jobs log to `logs/digest.log`. Per-run counts and Discord message IDs are recorded in the `runs` table. The `status` column of `runs` means the following.

| status | Meaning |
|---|---|
| `posted` | A send run posted to Discord |
| `skipped` | A send run had no candidates or no trends, so it sent nothing |
| `failed` | A send run or a `--no-summary` run failed |
| `collected` | A collect run finished |
| `collect_failed` | A collect run failed |
| `dry_run` | Run with `--dry-run` |
| `classified_only` | Run with `--no-summary` |

## Fetching and sending on different machines

You can keep only fetching on your own Mac, which may be a laptop you carry around, and run classification, summaries, and sending on another machine, such as a container, and on the web archive's Worker. The two machines hand rows over through the state API (`/api/state`) on the web archive's Worker. Its shape, and how to create the dedicated D1 database that holds the state, are in [web/STATE_API.md](web/STATE_API.md). Without a `[state]` section in `config.toml`, `digest.py` does not use the state API and works as described above.

On the fetching machine, write `endpoint` and `source` under `[state]` in `config.toml`, and put the state API token in the Keychain item `x-tl-digest.state-token`. When collect runs use `--no-classify`, this machine does not classify, and needs neither `cf` nor a Cloudflare login. At the end, each run sends the posts and the run result that have not reached the state API yet. It sends only posts fetched within `lookback_hours`, and skips posts that a send run has already used. If the state API cannot be reached, the collect run does not fail, and the next collect run sends again. Without `--no-classify`, the run classifies with `cf` before sending, and sends the posts it failed to classify as unclassified.

The send run asks the Worker behind the state API to classify. A post that could not be classified by the previous send run is tried again by the next one, as long as it was fetched within `lookback_hours`. Posts classified late do not make an issue by themselves: unless at least one post fetched since the previous send passes the classifier, nothing is published. Posts left out that way are not candidates for later issues either, and the line saying nothing was published gives their count. While posts remain unclassified, Discord gets their count, whether or not an issue goes out. Posts older than `lookback_hours` are given up.

On the sending machine, run `digest.py --state remote`. This run does not touch X and works in this order.

1. It creates a send run in the state API and passes the latest scheduled time (`[state] send_times`, 10:00 and 20:00 by default). If the state API refuses the run, it exits with code 0. It stays silent when the other run belongs to the same slot or is still running, and posts one line saying this run sent nothing when the other run belongs to an earlier slot. A state API that reads the slot refuses when a `posted` run started at or after it or a run is `running`. An older one refuses when a run started within the last 6 hours
2. It reads the unsent posts, the collect run results and the unsent emails and issues from the state API into a temporary SQLite database
3. Has the state API classify every unclassified post with `POST /api/state/classify`, 20 at a time, starting requests at least 2.5 seconds apart, and writes the results back after each request. The one exception is posts left over from before the previous send run: their results are written back only after this run has been recorded as `posted` or `skipped`. A failed post is tried up to 3 times. It stops calling on errors that will not heal, such as 400, 401, and 503. After three requests in a row with no answer, it pauses before calling for the rest. After about 12 minutes, the remaining posts are left for the next run. A run that cannot classify any new post fails and says so on Discord. A run where only posts left over from earlier runs fail does not fail
4. From here it goes through the same selection, summary and sending as a local send run. Just before posting to Discord, it marks the posts as sent in the state API. If posting to Discord fails, it unmarks them
5. Emails and issues that could not be delivered are kept in the state API instead of `data/`

Candidates are the posts that reached the state API after the previous send run (`posted` or `skipped`) started, and the posts that run could not classify. Posts it classified and left out never fill an issue. A later run that fails or stops midway does not write the results for leftover posts, so the next run classifies them again and keeps them as candidates. If writing those results fails after a run has finished, the next run also classifies them again, so a post left out of the previous issue can appear in the next one. A post that was sent is never sent again. With an older state API that does not return this time, every unsent post is a candidate and one line is logged.

When there are no new posts, no post passes the classifier, or there is no trend to report, no issue, email or web page goes out. Discord gets a single line saying that nothing was published, including any fetch failure or stale-fetch warning. The run ends as `skipped` with exit code 0. A run with no new or unclassified posts calls neither Clef nor `claude`. Unsent emails and issues from earlier runs are still resent. The run still fails when every classification fails, the state API cannot be reached, or `claude` fails.

Anything that starts the run on time will do. With [observation](https://github.com/konaito/observation), a time Hook starts the action `send` task.

When the last collect run failed, or the last successful one is older than `[state] stale_hours` (3 by default), the Discord header shows a warning. `--dry-run` writes neither the send run nor classifications to the state API. It has the state API classify the unclassified posts and logs the results.

The command and environment variables for running on [action](https://github.com/konaito/action) as a fixed-command run are in [.action/tasks.json](.action/tasks.json). To switch from local send runs, stop both local jobs, write `[state]`, then register only the collect run on the fetching machine (on a laptop, `./install-launchd.sh --laptop` in the next section).

If the state API holds no posts when you switch, you do not need `uv run digest.py --state-baseline`, because collect runs do not send posts that a local send run already sent. If another machine was sending, though, the first issue may include posts that machine sent. When you switch again after going back to local send runs, posts you sent locally may still be unsent in the state API, so use the command then.

If you use it, run it once on the fetching machine before any collect run sends to the state API. On a laptop, that means before `./install-launchd.sh --laptop`. Run afterwards, it also marks the new posts in the state API as sent. The command makes your last local send run the baseline in the state API and marks every unsent post there as sent. The baseline run takes the start time of your last local send run, and a later send run is refused with `recent_send` and does nothing in these cases. If it sends `slot_started_at` (the start of its scheduled slot) to the state API, that is when the slot started at or before that time. If it does not, that is when the run comes within 6 hours of that time.

To switch back to local send runs, stop the send runs on the other machine, then run `uv run digest.py --state-rollback` once on the fetching machine. It marks the posts the other machine sent as sent locally, copies the state API's classifications to local unclassified posts, and moves unsent emails and issues to `data/`. Then start the local send runs again (on macOS, remove `[state]` and run `./install-launchd.sh`).

### Collecting on a laptop

A laptop you carry around is not always awake at a fixed time. Write `[state]` in `config.toml`, then register it like this.

```sh
./install-launchd.sh --laptop
```

This removes the local send job and registers `launchd/x-tl-digest-laptop-collect.plist` as the collect job. Without `[state]` it fails and changes nothing. Run `./install-launchd.sh` with no argument to go back to the two default jobs.

| Starts | Why |
|---|---|
| Every hour on the hour | Fetch every hour while awake |
| 9:50 and 19:50 | Fetch just before the 10:00 and 20:00 sends |
| When registered and at login (`RunAtLoad`) | `man launchd.plist` promises a later start only for times missed during sleep, and says nothing about power-off |

For times that pass during sleep, launchd starts the job once on wake (see `StartCalendarInterval` in `man launchd.plist`). The times follow the Mac's time zone.

This run uses `--no-classify`, so this Mac does not need `cf`. It also takes these arguments.

- `--min-interval 30`: do not fetch from X until 30 minutes have passed since the last successful fetch. The first fetch between 9:45 and 10:00 and between 19:45 and 20:00 (in `timezone`) happens regardless. A run that skips fetching still sends what the state API has not received
- `--wait-network 180`: right after waking, wait up to 180 seconds for the network

## Running on Linux with cron

On Linux, schedule the two runs with cron. cron runs jobs with a short `PATH` and none of your shell's environment, so the job sets `PATH` and loads the secrets file from [Without the Keychain](#without-the-keychain) itself.

Find the directories that hold `uv`, `cf`, and `claude`:

```sh
command -v uv cf claude
```

Then add two lines with `crontab -e`. Replace `/home/you/x-tl-digest` with the path of your checkout, and put the directories you found in `PATH`.

```
PATH=/home/you/.local/bin:/usr/local/bin:/usr/bin:/bin
0 10,20 * * * cd /home/you/x-tl-digest && . "$HOME/.config/x-tl-digest/env" && uv run digest.py >> logs/digest.log 2>&1
0 0,2,4,6,8,12,14,16,18,22 * * * cd /home/you/x-tl-digest && . "$HOME/.config/x-tl-digest/env" && uv run digest.py --collect >> logs/digest.log 2>&1
```

Create the log directory once with `mkdir -p logs`. The hours in the crontab are in the time zone that cron uses, usually the system time zone. `timezone` in `config.toml` does not change them. Before the first scheduled run, run `uv run digest.py --dry-run` in a shell where you have loaded the same file and `PATH`.

## Web archive

`web/` holds an optional website that publishes every digest as a back issue. The author's copy runs at <https://news.konaito.com>, open to anyone without signing in.

- `/`: the list of issues, newest first
- `/issues/<id>`: one issue, with each topic's summary, the AI's take, key posts, and sources. It links to the previous and next issues
- `/search?q=<words>`: topics whose title, summary, or take contain the words, across all issues
- `/feed.xml` (Atom), `/issues/<id>.md`, `/issues/<id>.json`, `/api/issues`, and `/llms.txt`: the same content for feed readers and AI agents

Only on `news.konaito.com`, the pages load the author's analytics tag from analytics.fybe.jp ([web/public/visits.js](web/public/visits.js)). Under any other host name nothing is loaded. The search results page does not load it, and neither the words searched for nor the word in `/keywords?k=<word>` is sent.

The `id` of an issue is its send time in Japan time, as `YYYY-MM-DD-HHMM`. New issues come in through `POST /api/issues` with `Authorization: Bearer <token>` and one issue as the JSON body. The shape of an issue is `IssueSchema` in [web/src/issue.ts](web/src/issue.ts). A new `id` returns 201, the same `id` again overwrites the issue and returns 200, a wrong shape returns 400, and a missing or wrong token returns 401.

The site is a [Void](https://void.cloud) app on Cloudflare Workers, and it stores the issues in D1. To run it on your machine:

```sh
cd web
bun install
bunx void db migrate
echo "NEWS_API_TOKEN=$(openssl rand -hex 32)" > .env
bunx vite    # http://127.0.0.1:5317
```

To publish your own copy, change `DOMAIN` in [web/void.config.ts](web/void.config.ts) to a host name in a zone on your Cloudflare account, and delete `web/void.lock.json`. The lock file records the author's Cloudflare resources.

You need two D1 databases: `DB` for the issues and `STATE_DB` for the state API. Both `database_id` values in `void.config.ts` are the author's, so create two databases in your account and replace both with the IDs in the output. Replace both even if you do not use the state API. Leave `preview_database_id` as it is, since it is only used locally. `void deploy` neither creates nor migrates `STATE_DB`, so apply its migrations by hand. The details are in [web/STATE_API.md](web/STATE_API.md) (in Japanese), under 「専用の D1」.

```sh
cd web
bun install
export CLOUDFLARE_ACCOUNT_ID=<your account ID>
bunx cf d1 create --name x-tl-digest-news-db     # put the ID in DB's database_id
bunx cf d1 create --name x-tl-digest-state-db    # put the ID in STATE_DB's database_id
bunx cf d1 migrations apply <STATE_DB ID> --dir state-db/migrations
```

Then deploy once from your machine and set the token. This first deploy does not go through `scripts/deploy-workers-builds.sh`, so no ID check happens. Check that both IDs are yours before you run it.

```sh
cd web
bunx void deploy --platform cloudflare
bunx void secret put NEWS_API_TOKEN
```

When fetching and sending run on different machines, also set the state API token (`bunx void secret put STATE_API_TOKEN`), with a value different from `NEWS_API_TOKEN`. Without `STATE_API_TOKEN`, every `/api/state` route returns 401.

Commit the new `web/void.lock.json`. After that, deploys run on [Cloudflare Workers Builds](https://developers.cloudflare.com/workers/ci-cd/builds/). Connect the repository under the Worker's Settings → Builds and set it up as follows. The author's copy deploys this way on every push to `main` that changes `web/`.

- Set the production branch to `main`, the root directory to `web`, and the build watch path to `web/*`. Turn preview builds off
- The build command is `bun install --frozen-lockfile && bunx tsc --noEmit && bun test tests`
- The deploy command is `bash scripts/deploy-workers-builds.sh`. The author's copy puts `CLOUDFLARE_WORKERS_SUBDOMAIN=<workers.dev subdomain>` in front of it. Void does not use that value while `workers_dev` is false
- The script ([web/scripts/deploy-workers-builds.sh](web/scripts/deploy-workers-builds.sh)) runs only in a Workers Builds build of `main`
- Authentication uses the API token registered with Workers Builds. Its value is not in the repository

### New issue notifications

The site is a PWA that can be added to the home screen. When a Chromium-based browser reports that the site can be installed, an "アプリとして入れる" (install as an app) button appears in the notification block on the front page. Readers who turn on "新しい号の通知" on the front page get a Web Push notification when a new issue arrives. No sign-in is needed. On iPhone and iPad, notifications work only after adding the site to the home screen from Safari's share button and opening it from there (iOS 16.4 or later).

A notification goes out only for an issue that `POST /api/issues` stores for the first time, and only when its `sent_at` is within the last 6 hours. Re-posting the same `id`, or posting an old issue, sends nothing. The notification shows the issue's title and time and its first three headlines, and opens the issue's page.

Notifications need a VAPID key pair. For your own copy, create one and store it as Worker secrets:

```sh
cd web
bunx web-push generate-vapid-keys --json > /tmp/vapid.json
jq -j .publicKey /tmp/vapid.json | bunx void secret put VAPID_PUBLIC_KEY
jq -j .privateKey /tmp/vapid.json | bunx void secret put VAPID_PRIVATE_KEY
rm /tmp/vapid.json
```

Changing the keys stops delivery to every existing subscription, so keep a copy of the private key. While either `VAPID_PUBLIC_KEY` or `VAPID_PRIVATE_KEY` is missing, the notification routes return 503 and new issues send no notifications. To try notifications locally, put the same two values in `web/.env`.

## Tests

```sh
uv run --with pytest pytest
```

The tests replace everything that reaches outside (X, Clef, `claude -p`, Discord, email, the Keychain) with fakes and create the database in a temporary directory. Nothing is sent to the real Discord or by email.

## License

MIT
