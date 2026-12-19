"""XのおすすめTLから技術トレンドを拾い、Clef で絞り、claude -p で要約して Discord とメールで送る。

launchd（Linux では cron）から2種類の回を起動する想定。設定は config.toml（config.example.toml を写して作る）。

- 取得だけの回（--collect）: 2時間おき。TL を取得して Clef で判定し、DB にためる。要約も送信もしない。
- 送信の回（フラグなし）: 10:00 と 20:00。自分でも取得と判定を行い、前回の送信の回より後にたまった分を要約して送る。
"""

import argparse
import asyncio
import fcntl
import html
import json
import os
import sqlite3
import subprocess
import sys
import time
import tomllib
import traceback
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone, tzinfo
from enum import StrEnum
from pathlib import Path
from typing import TextIO
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from twikit import Client

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "data" / "digest.sqlite"
JST = timezone(timedelta(hours=9))
COOKIE_SERVICE = "x-tl-digest.x-cookies"
WEBHOOK_SERVICE = "x-tl-digest.discord-webhook"
# メール送信 API（Google Apps Script の Web アプリ）の URL と token。リポジトリは公開なので値は Keychain か環境変数にだけ置く。
MAIL_URL_SERVICE = "claudecode-mail-proxy.url"
MAIL_TOKEN_SERVICE = "claudecode-mail-proxy.token"
WEB_TOKEN_SERVICE = "x-tl-digest.news-token"

DEFAULT_KEYCHAIN_SERVICES = {
    "x_cookies": COOKIE_SERVICE,
    "discord_webhook": WEBHOOK_SERVICE,
    "mail_url": MAIL_URL_SERVICE,
    "mail_token": MAIL_TOKEN_SERVICE,
    "web_token": WEB_TOKEN_SERVICE,
}
SECRET_ENV = {
    "x_cookies": "X_TL_DIGEST_X_COOKIES",
    "discord_webhook": "X_TL_DIGEST_DISCORD_WEBHOOK",
    "mail_url": "X_TL_DIGEST_MAIL_URL",
    "mail_token": "X_TL_DIGEST_MAIL_TOKEN",
    "web_token": "X_TL_DIGEST_WEB_TOKEN",
}

LANGUAGE = "ja"
# 表示に使う時刻帯。DB に入れる時刻は now_iso() の UTC のままにする。select_passed が文字列のまま比べているため。
TZ: tzinfo = JST
KEYCHAIN_SERVICES = dict(DEFAULT_KEYCHAIN_SERVICES)


class Stage(StrEnum):
    """runs.error に残す段の名前。DB には言語の設定にかかわらずこの値で残し、Discord に出すときだけ訳す。"""

    FETCH = "TL取得"
    CLASSIFY = "Clef判定"
    FETCH_AND_CLASSIFY = "TL取得とClef判定"
    SELECT = "候補の選択"
    SUMMARIZE = "claude -p 要約"
    DISCORD = "Discord送信"
    MAIL = "メール送信"
    WEB = "Web版送信"


TEXT = {
    "ja": {
        "title": "XおすすめTLの技術トレンド",
        "header": "**{title}** {time}\n{stats}",
        "stats": "取得 {runs}回・{fetched}件（新規 {inserted}件）→ {passed}→ {trends}トピック",
        "passed": "判定通過 {passed}件 ",
        "passed_top": "判定通過 {passed}件（上位 {candidates}件を要約）",
        "header_warning": "[警告] 今回の{stage}に失敗したので、たまっていた分だけで作った: {reason}",
        "take": "AIの所感",
        "key_posts": "主要ツイート",
        "notebooklm_sources": "NotebookLM用ソース",
        "sources": "ソース",
        "subject": "{title} {time}（{trends}トピック）",
        "mail_date": "{time} ・ {stats}",
        "mail_footer": "x-tl-digest が自動で送っています。",
        "stage_failed": "{stage}で失敗した: {reason}",
        "lock_timeout": "別の実行が {sec} 秒待っても終わらないので、この回は何もせずに終えた",
        "collect_streak": "取得だけの回が{streak}回続けて失敗した。次に成功するまで、この警告は出さない。{errors}",
        "mail_failed": "メール送信失敗: {reason}。pending に保存（{name}）",
        "web_failed": "Web版への送信失敗: {reason}。pending に保存（{name}）",
    },
    "en": {
        "title": "Tech trends on your X timeline",
        "header": "**{title}** {time}\n{stats}",
        "stats": "Fetches: {runs}, posts: {fetched} ({inserted} new) → {passed}→ topics: {trends}",
        "passed": "passed: {passed} ",
        "passed_top": "passed: {passed} (top {candidates} summarized) ",
        "header_warning": "[Warning] {stage} failed this time, so this digest uses only the posts collected earlier: {reason}",
        "take": "AI's take",
        "key_posts": "Key posts",
        "notebooklm_sources": "Sources for NotebookLM",
        "sources": "Sources",
        "subject": "{title} {time} (topics: {trends})",
        "mail_date": "{time} · {stats}",
        "mail_footer": "Sent automatically by x-tl-digest.",
        "stage_failed": "{stage} failed: {reason}",
        "lock_timeout": "Another run did not finish within {sec} seconds, so this run did nothing",
        "collect_streak": "Collect runs failed {streak} times in a row. This warning will not repeat until one succeeds. {errors}",
        "mail_failed": "Sending the email failed: {reason}. Saved to pending ({name})",
        "web_failed": "Posting to the web archive failed: {reason}. Saved to pending ({name})",
    },
}

STAGE_LABELS = {
    "en": {
        Stage.FETCH: "Fetching the timeline",
        Stage.CLASSIFY: "Clef classification",
        Stage.FETCH_AND_CLASSIFY: "Fetching and classifying",
        Stage.SELECT: "Selecting candidates",
        Stage.SUMMARIZE: "The claude -p summary",
        Stage.DISCORD: "Posting to Discord",
        Stage.MAIL: "Sending the email",
        Stage.WEB: "Posting to the web archive",
    },
}


def tr(key: str, **kwargs) -> str:
    return TEXT[LANGUAGE][key].format(**kwargs)


def stage_label(stage: str) -> str:
    return STAGE_LABELS.get(LANGUAGE, {}).get(stage, stage)

# 同時実行を防ぐロックのファイル。launchd の2本のジョブや手動の実行が重なっても、動くのは1本だけにする。
LOCK_PATH = ROOT / "data" / "digest.lock"
# 送信の回は、先に走っている実行が終わるのをこの秒数まで待つ。取得だけの回は待たずに終わる。
SEND_LOCK_WAIT_SEC = 600
LOCK_POLL_SEC = 5
# 取得だけの回の失敗がこの回数続いたら、その回に1回だけ Discord に警告を出す。
COLLECT_FAIL_WARN_AT = 3
# TL の取得がこの秒数で終わらなければ失敗にする。止まった取得がロックを持ち続けると、送信の回が動けなくなるため。
FETCH_TIMEOUT_SEC = 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS tweets (
  id TEXT PRIMARY KEY,
  author TEXT,
  author_name TEXT,
  text TEXT,
  quoted_text TEXT,
  lang TEXT,
  created_at TEXT,
  likes INTEGER,
  retweets INTEGER,
  views INTEGER,
  urls TEXT,
  fetched_at TEXT,
  p_tech REAL,
  p_worth REAL,
  importance REAL,
  classified_at TEXT,
  digest_run INTEGER
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at TEXT,
  finished_at TEXT,
  status TEXT,
  fetched INTEGER,
  inserted INTEGER,
  classified INTEGER,
  passed INTEGER,
  trends INTEGER,
  discord_message_ids TEXT,
  error TEXT
);
"""

SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "trends": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                    "take": {"type": "string"},
                    "tweet_ids": {"type": "array", "items": {"type": "string"}},
                    "source_urls": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "summary", "take", "tweet_ids", "source_urls"],
            },
        }
    },
    "required": ["trends"],
}

SUMMARY_PROMPT = """XのおすすめTLに流れてきた投稿から、読み手が理解しておくべき技術トレンドを整理してください。

読み手: {profile}

下のJSONは、今回TLに流れてきた投稿のうち、判定モデルが「技術トレンドとして知っておく価値がある」と判定したものです。

やること:
1. 同じ話題の投稿をまとめ、読み手が理解しておくべきトレンドを最大{max_trends}件、重要な順に並べる。
2. 宣伝だけの投稿、感想だけの投稿、トレンドと言えない単発の小ネタは捨てる。該当がなければ trends を空配列にする。
3. 各トレンドに次を書く。
   - title: 30字以内の見出し
   - summary: 何が起きたか、何が新しいかを2〜4文で。投稿に書かれている事実だけを使い、投稿にない数値や固有名詞を足さない。
   - take: このダイジェストを書いているあなた（AI）自身の所感を、一人称で1〜3文。読み手の開発を日々手伝う立場として、この話題であなたが読み手を手伝える力が変わるかを率直に書く。すでに知っていたことか初めて知ったことか、読み手の作業を手伝うときに具体的に何を変えるか、または何も変わらないかを書く。変わらないなら「自分には変化なし」と書いてよい。読み手がなぜ知るべきかの説明や、読み手への勧めは書かない。
   - tweet_ids: 根拠になる主要ツイートの id を重要な順に最大3件。入力にある id だけを使う。
   - source_urls: NotebookLM に入れて深掘りできる外部URL。入力の urls にあるものだけを使い、x.com と twitter.com のURLは除く。なければ空配列。
4. 日本語の常体で書く。

投稿:
{posts}
"""

SUMMARY_PROMPT_EN = """From the posts that appeared in the X "For you" timeline, organize the tech trends the reader should understand.

Reader: {profile}

The JSON below holds the posts from this timeline that a classifier judged worth knowing as a tech trend.

What to do:
1. Group posts on the same topic, and list up to {max_trends} trends the reader should understand, most important first.
2. Drop posts that are only ads, only impressions, or one-off trivia that is not a trend. If nothing qualifies, return an empty trends array.
3. For each trend, write the following.
   - title: a headline of at most 60 characters
   - summary: what happened and what is new, in 2 to 4 sentences. Use only facts stated in the posts. Do not add numbers or proper nouns that are not in the posts.
   - take: your own take as the AI writing this digest, in the first person, 1 to 3 sentences. As someone who helps the reader with development every day, say frankly whether this topic changes how well you can help the reader. Say whether you already knew it or are learning it now, and what you will concretely do differently when helping with the reader's work, or that nothing changes. If nothing changes, you may write "No change for me." Do not explain why the reader should know this, and do not give the reader advice.
   - tweet_ids: the ids of up to 3 main supporting tweets, most important first. Use only ids from the input.
   - source_urls: external URLs that can be loaded into NotebookLM for a deeper look. Use only URLs from the input's urls, excluding x.com and twitter.com URLs. If there are none, use an empty array.
4. Write in English.

Posts:
{posts}
"""

SUMMARY_PROMPTS = {"ja": SUMMARY_PROMPT, "en": SUMMARY_PROMPT_EN}


def log(msg: str) -> None:
    print(f"{datetime.now(TZ):%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Keychain の項目のアカウント名。config.toml の keychain_account で変えられ、省くとログインユーザー名を使う。
KEYCHAIN_ACCOUNT = os.environ.get("USER", "")


def retry(fn, attempts: int = 3, delay: float = 5.0):
    """fn を最大 attempts 回試す。失敗の間は delay 秒空ける。最後の失敗はそのまま投げる。"""
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:
            if i == attempts - 1:
                raise
            log(f"リトライ {i + 1}/{attempts - 1}: {one_line(str(e), 120)}")
            time.sleep(delay)


def keychain_get(service: str) -> str:
    return retry(lambda: subprocess.check_output(
        ["security", "find-generic-password", "-s", service, "-a", KEYCHAIN_ACCOUNT, "-w"], text=True
    ).strip())


def keychain_set(service: str, value: str) -> None:
    subprocess.run(
        ["security", "add-generic-password", "-U", "-s", service, "-a", KEYCHAIN_ACCOUNT, "-w", value], check=True
    )


def has_keychain() -> bool:
    return sys.platform == "darwin"


def read_secret(name: str) -> str:
    """macOS では Keychain から、それ以外では環境変数から読む。

    macOS で keyring などに置き換えないのは、launchd から読むときの Keychain の許可が変わるため。
    """
    if has_keychain():
        return keychain_get(KEYCHAIN_SERVICES[name])
    value = os.environ.get(SECRET_ENV[name], "")
    if not value:
        raise RuntimeError(f"環境変数 {SECRET_ENV[name]} が無い（Keychain が無い環境では秘密を環境変数から読む）")
    return value


def save_cookies(cookies: dict, updated: dict) -> None:
    """X が ct0 を更新していたら Keychain に書き戻す。Keychain が無い環境では書き戻さず、ログに残す。"""
    if not (updated.get("auth_token") and updated.get("ct0")) or updated["ct0"] == cookies["ct0"]:
        return
    if not has_keychain():
        log(f"ct0 が更新されたが、Keychain が無いので保存しない。cookie が切れたら {SECRET_ENV['x_cookies']} を入れ直す")
        return
    keychain_set(KEYCHAIN_SERVICES["x_cookies"], json.dumps({"auth_token": updated["auth_token"], "ct0": updated["ct0"]}))
    log("ct0 が更新されたので Keychain に保存した")


def load_config() -> dict:
    path = ROOT / "config.toml"
    if not path.exists():
        sys.exit("config.toml がない。config.example.toml を config.toml に写して書き換える。")
    return tomllib.loads(path.read_text())


def apply_settings(cfg: dict) -> None:
    """config.toml の言語、時刻帯、Keychain の名前を反映する。キーが無ければ日本語、+09:00、今の Keychain の名前になる。"""
    global LANGUAGE, TZ, KEYCHAIN_ACCOUNT, KEYCHAIN_SERVICES
    language = cfg.get("language", "ja")
    if language not in TEXT:
        sys.exit(f"config.toml の language は {' か '.join(TEXT)} にする: {language!r}")
    tz_name = cfg.get("timezone")
    try:
        tz = ZoneInfo(tz_name) if tz_name else JST
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        sys.exit(f"config.toml の timezone が見つからない: {tz_name!r}（Linux では tzdata パッケージが要る）")
    services = cfg.get("keychain", {})
    unknown = set(services) - set(DEFAULT_KEYCHAIN_SERVICES)
    if unknown:
        sys.exit(f"config.toml の [keychain] に知らないキーがある: {', '.join(sorted(unknown))}")
    web = cfg.get("web", {})
    if web.get("enabled") and not web.get("endpoint"):
        sys.exit("config.toml の [web] が enabled = true なのに endpoint が空")
    LANGUAGE, TZ = language, tz
    KEYCHAIN_ACCOUNT = cfg.get("keychain_account") or os.environ.get("USER", "")
    KEYCHAIN_SERVICES = DEFAULT_KEYCHAIN_SERVICES | services


def open_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def acquire_lock(wait_sec: float) -> TextIO | None:
    """同時実行を防ぐロックを取る。取れたらファイルを返し、wait_sec 秒待っても取れなければ None を返す。

    ロックは LOCK_PATH への flock で、返したファイルを閉じるかプロセスが終わると外れる。
    """
    LOCK_PATH.parent.mkdir(exist_ok=True)
    f = open(LOCK_PATH, "w")
    deadline = time.monotonic() + wait_sec
    waiting = False
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except BlockingIOError:
            if time.monotonic() >= deadline:
                f.close()
                return None
            if not waiting:
                log(f"別の実行が終わるのを待つ（最大 {wait_sec:.0f} 秒）")
                waiting = True
            time.sleep(LOCK_POLL_SEC)


# --- 取得 ---


def to_row(tweet, fetched_at: str) -> dict:
    # RT は元ツイートの id と本文で持つ。同じ投稿が RT 経由で何度流れてきても1件にまとまる。
    src = tweet.retweeted_tweet or tweet
    quote = src.quote
    urls = []
    for t in (src, quote):
        for u in (t.urls or []) if t else []:
            url = u.get("expanded_url") if isinstance(u, dict) else u
            if url and url not in urls:
                urls.append(url)
    views = src.view_count
    return {
        "id": src.id,
        "author": src.user.screen_name,
        "author_name": src.user.name,
        "text": src.full_text,
        "quoted_text": f"@{quote.user.screen_name}: {quote.full_text}" if quote else None,
        "lang": src.lang,
        "created_at": datetime.strptime(src.created_at, "%a %b %d %H:%M:%S %z %Y").isoformat(),
        "likes": src.favorite_count,
        "retweets": src.retweet_count,
        "views": int(views) if views else None,
        "urls": json.dumps(urls, ensure_ascii=False),
        "fetched_at": fetched_at,
    }


async def fetch_timeline(fetch_cfg: dict, pages: int) -> list[dict]:
    cookies = json.loads(read_secret("x_cookies"))
    client = Client("ja-JP", impersonate=fetch_cfg["impersonate"] or None)
    client.set_cookies(cookies)

    page = await client.get_timeline(count=fetch_cfg["count"])
    tweets = list(page)
    for _ in range(pages - 1):
        if not page.next_cursor or len(page) == 0:
            break
        await asyncio.sleep(fetch_cfg["page_interval_sec"])
        page = await page.next()
        tweets.extend(page)

    save_cookies(cookies, client.get_cookies())

    fetched_at = now_iso()
    rows = []
    for t in tweets:
        try:
            rows.append(to_row(t, fetched_at))
        except Exception as e:  # 削除済みや非公開の投稿が混ざっても、残りは処理する
            log(f"投稿 {getattr(t, 'id', '?')} を読めなかったので飛ばした: {e!r}")
    return rows


async def fetch_timeline_within(fetch_cfg: dict, pages: int, timeout_sec: float) -> list[dict]:
    try:
        return await asyncio.wait_for(fetch_timeline(fetch_cfg, pages), timeout_sec)
    except TimeoutError:
        raise RuntimeError(f"{timeout_sec:g} 秒待っても終わらなかった") from None


def insert_tweets(db: sqlite3.Connection, rows: list[dict]) -> int:
    before = db.total_changes
    db.executemany(
        """INSERT OR IGNORE INTO tweets
           (id, author, author_name, text, quoted_text, lang, created_at, likes, retweets, views, urls, fetched_at)
           VALUES (:id, :author, :author_name, :text, :quoted_text, :lang, :created_at, :likes, :retweets, :views,
                   :urls, :fetched_at)""",
        rows,
    )
    db.commit()
    return db.total_changes - before


# --- Clef で判定 ---


def clef_request(clef_cfg: dict, row: sqlite3.Row) -> dict:
    state = {"author": f"@{row['author']}", "text": row["text"]}
    if row["quoted_text"]:
        state["quoted_post"] = row["quoted_text"]
    links = json.loads(row["urls"])
    if links:
        state["links"] = links
    return {
        "model": clef_cfg["model"].rsplit("/", 1)[1],
        "state": state,
        "questions": clef_cfg["questions"],
    }


def run_clef(clef_cfg: dict, row: sqlite3.Row) -> dict:
    body = json.dumps(clef_request(clef_cfg, row), ensure_ascii=False)
    env = dict(os.environ)
    if clef_cfg.get("account_id"):
        env["CLOUDFLARE_ACCOUNT_ID"] = clef_cfg["account_id"]
    last_error = ""
    for attempt in range(3):
        proc = subprocess.run(
            ["cf", "ai", "run", clef_cfg["model"], "--body", body],
            capture_output=True, text=True, timeout=120, env=env,
        )
        if proc.returncode == 0:
            return json.loads(proc.stdout)["answers"]
        last_error = (proc.stderr or proc.stdout)[-400:]
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"cf ai run が3回失敗: {last_error}")


def classify(db: sqlite3.Connection, clef_cfg: dict) -> tuple[int, int]:
    rows = db.execute("SELECT * FROM tweets WHERE classified_at IS NULL").fetchall()
    if not rows:
        return 0, 0
    done, failed, errors = 0, 0, []
    with ThreadPoolExecutor(max_workers=clef_cfg["concurrency"]) as pool:
        futures = {pool.submit(run_clef, clef_cfg, row): row["id"] for row in rows}
        for fut in as_completed(futures):
            try:
                ans = fut.result()
            except Exception as e:  # 1件の失敗で全体を止めず、次回に再判定する
                failed += 1
                errors.append(str(e))
                continue
            db.execute(
                "UPDATE tweets SET p_tech = ?, p_worth = ?, importance = ?, classified_at = ? WHERE id = ?",
                (ans["is_tech"]["noul"], ans["worth"]["noul"], ans["importance"]["score"], now_iso(), futures[fut]),
            )
            done += 1
    db.commit()
    if done == 0:
        raise RuntimeError(f"Clef の判定が全件失敗した（{failed}件）: {errors[0]}")
    if failed:
        log(f"Clef の判定に {failed} 件失敗した。次回に再判定する: {errors[0]}")
    return done, failed


def select_passed(db: sqlite3.Connection, clef_cfg: dict, summary_cfg: dict) -> list[sqlite3.Row]:
    """しきい値を通り、まだどの送信の回にも使われていない投稿を、重要な順に全部返す。

    要約に渡すのは先頭の max_candidates 件。取得だけの回がためた分も、lookback_hours 以内ならここに入る。
    """
    since = (datetime.now(timezone.utc) - timedelta(hours=summary_cfg["lookback_hours"])).isoformat(timespec="seconds")
    return db.execute(
        """SELECT * FROM tweets
           WHERE digest_run IS NULL AND classified_at IS NOT NULL AND fetched_at >= ?
             AND p_tech >= ? AND p_worth >= ?
           ORDER BY importance DESC, p_worth DESC""",
        (since, clef_cfg["threshold_tech"], clef_cfg["threshold_worth"]),
    ).fetchall()


def consume(db: sqlite3.Connection, run_id: int, passed: list[sqlite3.Row]) -> None:
    """送信の回が済んだら、しきい値を通った投稿を全部その回のものにする。

    max_candidates で切られて要約に渡らなかった分も含める。次号に持ち越さない。
    """
    db.executemany("UPDATE tweets SET digest_run = ? WHERE id = ?", [(run_id, r["id"]) for r in passed])


# --- runs テーブルの集計 ---


def collection_totals(db: sqlite3.Connection, run_id: int, stats: dict) -> tuple[int, int, int]:
    """前回の送信の回より後の、取得の回数・取得件数・新規件数を返す。この回の分（stats）も含める。

    前回の送信の回は、この回より前で status が posted か skipped の最後の回。dry_run、classified_only、失敗した回は
    境目にしないが、その回に取得した分は数える。取得しなかった回（--no-fetch、取得の失敗、途中で落ちた回）は数えない。
    """
    last_sent = db.execute(
        "SELECT COALESCE(MAX(id), 0) FROM runs WHERE id < ? AND status IN ('posted', 'skipped')", (run_id,)
    ).fetchone()[0]
    runs, fetched, inserted = db.execute(
        """SELECT COUNT(*), COALESCE(SUM(fetched), 0), COALESCE(SUM(inserted), 0) FROM runs
           WHERE id > ? AND id < ? AND fetched > 0""",
        (last_sent, run_id),
    ).fetchone()
    if stats["fetched"]:
        runs += 1
    return runs, fetched + stats["fetched"], inserted + stats["inserted"]


def collect_failure_streak(db: sqlite3.Connection) -> int:
    """取得だけの回が、いま何回続けて失敗しているかを返す。最後に成功した取得だけの回より後の失敗を数える。"""
    return db.execute(
        """SELECT COUNT(*) FROM runs WHERE status = 'collect_failed'
           AND id > COALESCE((SELECT MAX(id) FROM runs WHERE status = 'collected'), 0)"""
    ).fetchone()[0]


# --- claude -p で要約 ---


def build_prompt(candidates: list[sqlite3.Row], summary_cfg: dict) -> str:
    posts = [
        {
            "id": r["id"],
            "author": f"@{r['author']}",
            "text": r["text"][:1500],
            "quoted_post": r["quoted_text"][:800] if r["quoted_text"] else None,
            "urls": json.loads(r["urls"]),
            "likes": r["likes"],
            "views": r["views"],
        }
        for r in candidates
    ]
    return SUMMARY_PROMPTS[LANGUAGE].format(
        profile=summary_cfg["profile"],
        max_trends=summary_cfg["max_trends"],
        posts=json.dumps(posts, ensure_ascii=False, indent=1),
    )


def summarize(candidates: list[sqlite3.Row], summary_cfg: dict) -> list[dict]:
    prompt = build_prompt(candidates, summary_cfg)
    # --setting-sources project でユーザー設定の hook（日記・通知など）を読み込ませない。
    cmd = [
        "claude", "-p",
        "--setting-sources", "project",
        "--tools", "",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--output-format", "json",
        "--json-schema", json.dumps(SUMMARY_SCHEMA),
    ]
    if summary_cfg["model"]:
        cmd += ["--model", summary_cfg["model"]]
    proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=900, cwd=ROOT)
    if proc.returncode != 0:
        raise RuntimeError(f"claude -p が終了コード {proc.returncode}: {(proc.stderr or proc.stdout)[-400:]}")
    result = json.loads(proc.stdout)
    if result.get("is_error") or not result.get("structured_output"):
        raise RuntimeError(f"claude -p がエラーを返した: {str(result.get('result'))[:400]}")

    # リンクと投稿者は必ず DB の値から作るので、入力にない id や URL はここで捨てる。
    ids = {r["id"] for r in candidates}
    known_urls = {u for r in candidates for u in json.loads(r["urls"])}
    trends = []
    for t in result["structured_output"]["trends"]:
        t["tweet_ids"] = [i for i in t["tweet_ids"] if i in ids][:3]
        t["source_urls"] = [
            u for u in t["source_urls"] if u in known_urls and "://x.com/" not in u and "://twitter.com/" not in u
        ]
        if t["tweet_ids"]:
            trends.append(t)
    return trends


# --- Discord ---


def clip_lines(lines: list[str], limit: int) -> str:
    out, size = [], 0
    for line in lines:
        if size + len(line) + 1 > limit:
            break
        out.append(line)
        size += len(line) + 1
    return "\n".join(out)


def one_line(text: str, n: int) -> str:
    s = " ".join(text.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def build_messages(header: str, trends: list[dict], rows: dict[str, sqlite3.Row]) -> list[dict]:
    embeds = []
    for i, t in enumerate(trends, 1):
        tweet_lines = []
        for tid in t["tweet_ids"]:
            r = rows[tid]
            tweet_lines.append(f"[@{r['author']}](https://x.com/{r['author']}/status/{tid}) {one_line(r['text'], 70)}")
        fields = [{"name": TEXT[LANGUAGE]["key_posts"], "value": clip_lines(tweet_lines, 1024)}]
        if t["source_urls"]:
            fields.append({"name": TEXT[LANGUAGE]["notebooklm_sources"], "value": clip_lines(t["source_urls"], 1024)})
        first = rows[t["tweet_ids"][0]]
        description = f"{t['summary']}\n\n**{TEXT[LANGUAGE]['take']}**\n{t['take']}"
        embeds.append({
            "title": one_line(f"{i}. {t['title']}", 256),
            "url": f"https://x.com/{first['author']}/status/{first['id']}",
            "description": description[:4096],
            "fields": fields,
            "color": 0x1D9BF0,
        })

    # 1メッセージは embed 10個・合計6000字まで。2026-10-23 以降、日本語8件・5386字（UTF-8 で 10374 バイト）が
    # 413 になり、5996 バイトの分は通った。字数でなくバイト数で数えている可能性があるので、バイト数で余裕を持って切る。
    messages, current, size = [], [], 0
    for e in embeds:
        parts = [e["title"], e["description"]] + [s for f in e["fields"] for s in (f["name"], f["value"])]
        e_size = sum(len(s.encode()) for s in parts)
        if current and (len(current) == 10 or size + e_size > 5000):
            messages.append(current)
            current, size = [], 0
        current.append(e)
        size += e_size
    if current:
        messages.append(current)
    payloads = [{"embeds": m, "allowed_mentions": {"parse": []}} for m in messages]
    payloads[0]["content"] = header
    return payloads


def post_discord(webhook: str, payload: dict) -> str:
    req = urllib.request.Request(
        webhook + "?wait=true",
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "x-tl-digest"},
    )
    for _ in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                return json.loads(res.read())["id"]
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            if e.code == 429:
                time.sleep(float(json.loads(body).get("retry_after", 2)))
                continue
            raise RuntimeError(f"Discord {e.code}: {body[:300]}")
    raise RuntimeError("Discord のレート制限が解けなかった")


def post_messages(webhook: str, payloads: list[dict]) -> list[str]:
    ids = []
    for p in payloads:
        try:
            ids.append(post_discord(webhook, p))
        except RuntimeError as e:
            # サイズ超過（413）なら embed を半分に分けて送り直す。
            embeds = p.get("embeds", [])
            if "Discord 413" not in str(e) or len(embeds) < 2:
                raise
            half = len(embeds) // 2
            first = {**p, "embeds": embeds[:half]}
            rest = {k: v for k, v in p.items() if k != "content"} | {"embeds": embeds[half:]}
            ids += post_messages(webhook, [first, rest])
    return ids


# --- メール ---


def build_subject(trends: list[dict], now: datetime) -> str:
    return tr("subject", title=TEXT[LANGUAGE]["title"], time=f"{now:%m/%d %H:%M}", trends=len(trends))


def build_email(
    trends: list[dict], rows: dict[str, sqlite3.Row], stats_line: str, now: datetime | None = None
) -> tuple[str, str, str]:
    """件名・プレーンテキスト・HTML を返す。メールクライアントで崩れないよう、HTML はインラインCSSだけで書く。"""
    now = now or datetime.now(TZ)
    text = TEXT[LANGUAGE]
    subject = build_subject(trends, now)
    esc = html.escape
    text_parts = [f"{subject}\n{stats_line}\n"]
    blocks = []
    for i, trend in enumerate(trends, 1):
        first = rows[trend["tweet_ids"][0]]
        first_url = f"https://x.com/{first['author']}/status/{first['id']}"
        tweets = [(rows[tid], f"https://x.com/{rows[tid]['author']}/status/{tid}") for tid in trend["tweet_ids"]]

        text_parts.append(
            f"{'=' * 40}\n{i}. {trend['title']}\n{first_url}\n\n{trend['summary']}\n\n[{text['take']}]\n{trend['take']}\n\n[{text['key_posts']}]\n"
            + "\n".join(f"@{r['author']} {one_line(r['text'], 80)}\n  {u}" for r, u in tweets)
            + (f"\n\n[{text['sources']}]\n" + "\n".join(trend["source_urls"]) if trend["source_urls"] else "")
            + "\n"
        )

        tweet_items = "".join(
            f'<li style="margin:0 0 6px"><a href="{esc(u)}" style="color:#1d4ed8;text-decoration:none">@{esc(r["author"])}</a> '
            f'<span style="color:#475569">{esc(one_line(r["text"], 90))}</span></li>'
            for r, u in tweets
        )
        source_html = ""
        if trend["source_urls"]:
            source_items = "".join(
                f'<li style="margin:0 0 4px;word-break:break-all"><a href="{esc(u)}" style="color:#1d4ed8">{esc(u)}</a></li>'
                for u in trend["source_urls"]
            )
            source_html = (
                f'<p style="margin:14px 0 4px;font-size:12px;color:#64748b;font-weight:bold">{esc(text["sources"])}</p>'
                f'<ul style="margin:0;padding-left:18px;font-size:13px">{source_items}</ul>'
            )
        blocks.append(
            '<div style="padding:20px 0;border-top:1px solid #e2e8f0">'
            f'<h2 style="margin:0 0 10px;font-size:18px;line-height:1.4">'
            f'<a href="{esc(first_url)}" style="color:#0f172a;text-decoration:none">{i}. {esc(trend["title"])}</a></h2>'
            f'<p style="margin:0 0 12px;font-size:15px;line-height:1.75;color:#1e293b">{esc(trend["summary"])}</p>'
            '<div style="margin:0 0 12px;padding:10px 14px;background:#f8fafc;border-left:3px solid #94a3b8">'
            f'<p style="margin:0 0 4px;font-size:12px;color:#64748b;font-weight:bold">{esc(text["take"])}</p>'
            f'<p style="margin:0;font-size:14px;line-height:1.7;color:#334155">{esc(trend["take"])}</p></div>'
            f'<p style="margin:0 0 4px;font-size:12px;color:#64748b;font-weight:bold">{esc(text["key_posts"])}</p>'
            f'<ul style="margin:0;padding-left:18px;font-size:13px;line-height:1.6">{tweet_items}</ul>'
            f"{source_html}</div>"
        )

    body_html = (
        '<!DOCTYPE html><html><head><meta charset="utf-8"></head>'
        '<body style="margin:0;padding:0;background:#ffffff">'
        '<div style="max-width:640px;margin:0 auto;padding:24px 16px;'
        'font-family:-apple-system,BlinkMacSystemFont,\'Hiragino Sans\',\'Noto Sans JP\',sans-serif">'
        f'<h1 style="margin:0 0 4px;font-size:20px;color:#0f172a">{esc(text["title"])}</h1>'
        f'<p style="margin:0 0 8px;font-size:13px;color:#64748b">{tr("mail_date", time=f"{now:%Y/%m/%d %H:%M}", stats=esc(stats_line))}</p>'
        + "".join(blocks)
        + '<p style="margin:16px 0 0;padding-top:12px;border-top:1px solid #e2e8f0;font-size:11px;color:#94a3b8">'
        f"{esc(text['mail_footer'])}</p>"
        "</div></body></html>"
    )
    return subject, "\n".join(text_parts), body_html


def _send_email_once(mail_cfg: dict, to: str, subject: str, body_text: str, body_html: str) -> str:
    """メール送信 API に POST する。成功は {"ok": true, ...}。JSON でない応答や ok が真でない応答は失敗にする。

    API は to に1件のアドレスしか受け付けない（mail-api/src/Code.js の validateMail_）。
    """
    payload = {"token": read_secret("mail_token"), "to": to,
               "subject": subject, "html": body_html, "text": body_text}
    if mail_cfg.get("name"):
        payload["name"] = mail_cfg["name"]
    req = urllib.request.Request(
        read_secret("mail_url"), data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    # GAS は 302 を挟んで最後に 200 を返す。urllib は 302 を追い、2回目は GET になる（GAS の結果の取得はそれでよい）。
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"メール送信 API が HTTP {e.code}: {one_line(e.read().decode('utf-8', 'replace'), 200)}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"メール送信 API に接続できない: {e.reason}") from None
    try:
        data = json.loads(raw)
    except ValueError:
        raise RuntimeError(f"メール送信 API が JSON でない応答を返した: {one_line(raw, 200)}") from None
    if not isinstance(data, dict) or data.get("ok") is not True:
        err = data.get("error") if isinstance(data, dict) else data
        raise RuntimeError(f"メール送信 API が失敗を返した: {one_line(str(err), 200)}")
    return f"messageId={data.get('messageId')} from={data.get('from')}"


def send_email(mail_cfg: dict, to: str, subject: str, body_text: str, body_html: str) -> str:
    return retry(lambda: _send_email_once(mail_cfg, to, subject, body_text, body_html))


def send_email_to_each(mail_cfg: dict, email: tuple[str, str, str]) -> list[tuple[str, Exception]]:
    failures = []
    for to in mail_cfg["to"]:
        try:
            result = send_email(mail_cfg, to, *email)
            log(f"メール送信: {to} {result}")
        except Exception as e:
            traceback.print_exc()
            failures.append((to, e))
    return failures


PENDING_DIR = ROOT / "data" / "pending_mail"


def write_pending_email(path: Path, pending: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(pending, ensure_ascii=False))
    tmp.replace(path)


def save_pending_email(mail_cfg: dict, email: tuple[str, str, str], recipients: list[str]) -> Path:
    """送れなかったメールを保存する。次回実行時に resend_pending_emails が再送する。"""
    PENDING_DIR.mkdir(parents=True, exist_ok=True)
    # 名前は resend_pending_emails が古い順に並べる鍵なので、timezone の設定で変えない。
    path = PENDING_DIR / f"{datetime.now(JST):%Y%m%d-%H%M%S}.json"
    write_pending_email(path, {"subject": email[0], "body_text": email[1], "body_html": email[2],
                               "mail_cfg": mail_cfg, "to": recipients})
    return path


def pending_recipients(pending: dict, mail_cfg: dict) -> list[str]:
    """to を持たない pending は宛先ごとに送る前の形で、保存したときの宛先全部（古いものは mail_cfg も無い）に届いていない。"""
    if "to" in pending:
        return pending["to"]
    return (pending.get("mail_cfg") or mail_cfg)["to"]


def resend_pending_emails(mail_cfg: dict) -> None:
    """届いた宛先を1件ごとに pending から外すのは、途中で止まったときに同じ宛先へ二重に送らないため。

    失敗した宛先をこの回の後ろのファイルで送らないのは、宛先ごとに古い順を守るため。
    """
    failed: set[str] = set()
    for path in sorted(PENDING_DIR.glob("*.json")) if PENDING_DIR.exists() else []:
        try:
            pending = json.loads(path.read_text())
            remaining = list(pending_recipients(pending, mail_cfg))
        except Exception as e:
            log(f"未送信メール再送に失敗（残す）: {path.name}: {one_line(str(e), 200)}")
            return
        for to in [to for to in remaining if to not in failed]:
            try:
                result = send_email(pending.get("mail_cfg") or mail_cfg, to,
                                    pending["subject"], pending["body_text"], pending["body_html"])
            except Exception as e:
                failed.add(to)
                log(f"未送信メール再送に失敗（残す）: {path.name} {to}: {one_line(str(e), 200)}")
                continue
            remaining.remove(to)
            if remaining:
                write_pending_email(path, {**pending, "to": remaining})
            else:
                path.unlink()
            log(f"未送信メール再送: {path.name} {to} {result}")


# --- Web 版 ---


def build_issue(trends: list[dict], rows: dict[str, sqlite3.Row], stats_line: str, now: datetime) -> dict:
    """Web 版の受け取り API に送る号。

    id は timezone の設定にかかわらず JST で作る。メールから取り出した過去の号と同じ id にそろえるため。
    """
    sent_at = now.replace(second=0, microsecond=0)
    topics = []
    for trend in trends:
        posts = [
            {"author": rows[tid]["author"], "url": f"https://x.com/{rows[tid]['author']}/status/{tid}",
             "text": one_line(rows[tid]["text"], 280)}
            for tid in trend["tweet_ids"]
        ]
        topics.append({"title": trend["title"], "url": posts[0]["url"], "summary": trend["summary"],
                       "take": trend["take"], "posts": posts, "sources": trend["source_urls"]})
    return {
        "id": f"{sent_at.astimezone(JST):%Y-%m-%d-%H%M}",
        "sent_at": sent_at.isoformat(),
        "subject": build_subject(trends, now),
        "title": TEXT[LANGUAGE]["title"],
        "stats": stats_line,
        "language": LANGUAGE,
        "source": "digest",
        "topics": topics,
    }


class WebError(RuntimeError):
    def __init__(self, message: str, status: int | None):
        super().__init__(message)
        self.status = status

    @property
    def transient(self) -> bool:
        return self.status is None or self.status >= 500 or self.status in (408, 429)


def post_issue(endpoint: str, token: str, issue: dict) -> int:
    # Cloudflare は Python-urllib の既定の User-Agent を 403 で返すことがある。
    req = urllib.request.Request(
        endpoint, data=json.dumps(issue, ensure_ascii=False).encode(), method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": "x-tl-digest"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            status, raw = res.status, res.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        raise WebError(f"Web版の API が HTTP {e.code}: {one_line(body, 200)}", e.code) from None
    except OSError as e:
        raise WebError(f"Web版の API に接続できない: {getattr(e, 'reason', e)}", None) from None
    # urllib は 301〜303 を受けた POST を GET で追い直すので、status だけでは載ったと言えない。
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if status not in (200, 201) or not isinstance(data, dict) or data.get("ok") is not True:
        raise WebError(f"Web版の API が HTTP {status} で載せたと返さなかった: {one_line(raw, 200)}", status)
    return status


WEB_ATTEMPTS = 3
# 受け取り API は形の誤りに 400、1MB を超える本文に 413 を返す。同じ号を送り直しても通らない。
REJECTED_STATUSES = (400, 413)
WEB_RETRY_BASE_SEC = 5.0


def send_issue(endpoint: str, token: str, issue: dict) -> int:
    """一時的なエラーだけ、間隔を倍にしながら WEB_ATTEMPTS 回まで試す。"""
    for i in range(WEB_ATTEMPTS - 1):
        try:
            return post_issue(endpoint, token, issue)
        except WebError as e:
            if not e.transient:
                raise
            delay = WEB_RETRY_BASE_SEC * 2**i
            log(f"Web版のリトライ {i + 1}/{WEB_ATTEMPTS - 1}（{delay:g} 秒後）: {one_line(str(e), 120)}")
            time.sleep(delay)
    return post_issue(endpoint, token, issue)


def publish_issue(web_cfg: dict, issue: dict) -> None:
    status = send_issue(web_cfg["endpoint"], read_secret("web_token"), issue)
    log(f"Web版に載せた: {issue['id']}（HTTP {status}）")


PENDING_WEB_DIR = ROOT / "data" / "pending_web"


def save_pending_issue(issue: dict) -> Path:
    """載せられなかった号を保存する。名前は id なので、古い順に並び、同じ号は上書きになる。"""
    PENDING_WEB_DIR.mkdir(parents=True, exist_ok=True)
    path = PENDING_WEB_DIR / f"{issue['id']}.json"
    path.write_text(json.dumps(issue, ensure_ascii=False))
    return path


def set_aside_pending_issue(path: Path, reason: str) -> None:
    """再送しても通らない号を、glob("*.json") に掛からない名前に移す。後ろの号の再送を止めないため。"""
    rejected = path.with_name(path.name + ".rejected")
    path.replace(rejected)
    log(f"Web版が受け付けない号を退避した（再送しない）: {rejected.name}: {one_line(reason, 200)}")


def resend_pending_issues(web_cfg: dict) -> None:
    """未送信の号を古い順に再送し、成功したら消す。

    号の中身のせいで通らないもの（400、413、読めないファイル）は退避して次へ進み、それ以外の失敗で止めて残す。
    """
    paths = sorted(PENDING_WEB_DIR.glob("*.json")) if PENDING_WEB_DIR.exists() else []
    if not paths:
        return
    token = read_secret("web_token")
    for path in paths:
        try:
            issue = json.loads(path.read_text())
        except ValueError as e:
            set_aside_pending_issue(path, str(e))
            continue
        try:
            send_issue(web_cfg["endpoint"], token, issue)
        except WebError as e:
            if e.status in REJECTED_STATUSES:
                set_aside_pending_issue(path, str(e))
                continue
            log(f"未送信の号の再送に失敗（残す）: {path.name}: {one_line(str(e), 200)}")
            return
        path.unlink()
        log(f"未送信の号を再送した: {path.name}")


# --- main ---


def fetch_and_classify(
    db: sqlite3.Connection, cfg: dict, args: argparse.Namespace, stats: dict
) -> list[tuple[Stage, str]]:
    """TL を取得して Clef で判定する。失敗した段を（段の名前, 理由）の一覧で返す。

    取得に失敗しても判定は行う。前の回に判定できなかった投稿が残っていることがあるため。
    """
    errors = []
    if not args.no_fetch:
        try:
            pages = args.pages or cfg["fetch"]["pages"]
            rows = asyncio.run(fetch_timeline_within(cfg["fetch"], pages, FETCH_TIMEOUT_SEC))
            stats["fetched"] = len(rows)
            stats["inserted"] = insert_tweets(db, rows)
            log(f"TL取得: {stats['fetched']}件（新規 {stats['inserted']}件）")
        except Exception as e:
            traceback.print_exc()
            errors.append((Stage.FETCH, str(e) or type(e).__name__))
    try:
        stats["classified"], _ = classify(db, cfg["clef"])
        log(f"Clef判定: {stats['classified']}件")
    except Exception as e:
        traceback.print_exc()
        errors.append((Stage.CLASSIFY, str(e) or type(e).__name__))
    return errors


def format_errors(errors: list[tuple[Stage, str]]) -> str:
    """runs.error に残す形。"""
    return "; ".join(f"{stage}: {reason}" for stage, reason in errors)


def describe_errors(errors: list[tuple[Stage, str]]) -> str:
    """Discord の1行の警告に書く形。"""
    return " / ".join(tr("stage_failed", stage=stage_label(stage), reason=one_line(reason, 200)) for stage, reason in errors)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--collect", action="store_true",
                        help="取得だけの回。TL の取得と判定だけを行い、要約も送信もしない")
    parser.add_argument("--dry-run", action="store_true", help="Discord に送らず、送る内容を表示する")
    parser.add_argument("--no-fetch", action="store_true", help="TL を取得せず、DB にある分だけで処理する")
    parser.add_argument("--no-summary", action="store_true", help="判定までで止める（しきい値の調整用）")
    parser.add_argument("--pages", type=int, help="config.toml の fetch.pages を上書きする")
    parser.add_argument("--email-preview", type=Path, help="--dry-run のとき、メールの HTML をこのパスに書き出す")
    parser.add_argument("--issue-preview", type=Path,
                        help="--dry-run で [web] が有効なとき、Web版に送る号の JSON をこのパスに書き出す")
    args = parser.parse_args()
    if args.collect and (args.dry_run or args.no_summary or args.email_preview or args.issue_preview):
        parser.error("--collect は --dry-run、--no-summary、--email-preview、--issue-preview と一緒に使えない")

    cfg = load_config()
    apply_settings(cfg)

    def warn(text: str) -> None:
        """Discord に1行の警告を送る。--dry-run では送らない。警告を送れなくても処理は止めない。"""
        if args.dry_run:
            return
        try:
            post_discord(read_secret("discord_webhook"), {
                "content": f"[x-tl-digest] {text}",
                "allowed_mentions": {"parse": []},
            })
        except Exception:
            traceback.print_exc()

    # ロックは runs に行を作る前に取る。取れずに終わる回は runs に何も残さない。
    lock = acquire_lock(0 if args.collect else SEND_LOCK_WAIT_SEC)
    if lock is None:
        if args.collect:
            log("別の実行が進行中なので、取得だけの回は何もせずに終わる")
            return
        log(f"別の実行が {SEND_LOCK_WAIT_SEC} 秒待っても終わらないので、この回は何もせずに終わる")
        warn(tr("lock_timeout", sec=SEND_LOCK_WAIT_SEC))
        sys.exit(1)
    with lock:
        kind = "取得だけの回" if args.collect else "判定までの回" if args.no_summary else "送信の回"
        log(f"{kind}を始める" + ("（--dry-run）" if args.dry_run else ""))
        run(args, cfg, warn)


def run(args: argparse.Namespace, cfg: dict, warn) -> None:
    db = open_db()
    # 未送信メールと未送信の号の再送は送信の回だけが行う。取得だけの回は何も送らない。
    if not args.collect and not args.dry_run and cfg.get("mail", {}).get("enabled"):
        try:
            resend_pending_emails(cfg["mail"])
        except Exception:
            traceback.print_exc()
    web_cfg = cfg.get("web", {})
    if not args.collect and not args.dry_run and web_cfg.get("enabled"):
        try:
            resend_pending_issues(web_cfg)
        except Exception:
            traceback.print_exc()
    run_id = db.execute("INSERT INTO runs (started_at, status) VALUES (?, 'running')", (now_iso(),)).lastrowid
    db.commit()
    stats = {"fetched": 0, "inserted": 0, "classified": 0, "passed": 0, "trends": 0}

    def finish(status: str, error: str | None = None, message_ids: list[str] | None = None) -> None:
        db.execute(
            """UPDATE runs SET finished_at = ?, status = ?, fetched = ?, inserted = ?, classified = ?, passed = ?,
               trends = ?, discord_message_ids = ?, error = ? WHERE id = ?""",
            (now_iso(), status, stats["fetched"], stats["inserted"], stats["classified"], stats["passed"],
             stats["trends"], json.dumps(message_ids) if message_ids else None, error, run_id),
        )
        db.commit()

    def fail(errors: list[tuple[Stage, str]]) -> None:
        """この回を失敗として記録し、終了コード 1 で終わる。

        送信の回は毎回 Discord に警告を出す。取得だけの回は、失敗が COLLECT_FAIL_WARN_AT 回続いた回にだけ出す。
        """
        if args.collect:
            finish("collect_failed", error=format_errors(errors))
            streak = collect_failure_streak(db)
            log(f"取得だけの回が失敗した（{streak}回連続）: {one_line(format_errors(errors), 300)}")
            if streak == COLLECT_FAIL_WARN_AT:
                warn(tr("collect_streak", streak=streak, errors=describe_errors(errors)))
        else:
            finish("failed", error=format_errors(errors))
            warn(describe_errors(errors))
        sys.exit(1)

    errors: list[tuple[Stage, str]] = []
    stage = Stage.FETCH_AND_CLASSIFY
    try:
        errors += fetch_and_classify(db, cfg, args, stats)

        stage = Stage.SELECT
        passed = select_passed(db, cfg["clef"], cfg["summary"])
        stats["passed"] = len(passed)
        log(f"判定通過: {stats['passed']}件（まだ送っていない分の合計）")
        if args.collect:
            if errors:
                fail(errors)
            finish("collected")
            log("取得だけの回を終えた（要約と送信はしない）")
            return
        if args.no_summary:
            if errors:
                fail(errors)
            finish("classified_only")
            return

        # ここから先は送信の回。取得や判定に失敗していても、DB にたまっている判定済みの分があれば要約と送信まで進む。
        # dry-run は posted と skipped を書かない。この2つは「前回の送信の回」の境目になるため。
        candidates = passed[: cfg["summary"]["max_candidates"]]
        if not candidates:
            if errors:
                fail(errors)
            log("候補がないので送らない")
            finish("dry_run" if args.dry_run else "skipped")
            return

        stage = Stage.SUMMARIZE
        trends = summarize(candidates, cfg["summary"])
        stats["trends"] = len(trends)
        log(f"トレンド: {stats['trends']}件")
        if not trends:
            log("まとめるトレンドがないので送らない")
            if args.dry_run:
                finish("dry_run", error=format_errors(errors) or None)
                return
            consume(db, run_id, passed)
            finish("skipped", error=format_errors(errors) or None)
            if errors:
                # ダイジェストを送らない回なので、取得や判定の失敗は1行の警告で知らせる。
                warn(describe_errors(errors))
            return

        stage = Stage.DISCORD
        runs, fetched, inserted = collection_totals(db, run_id, stats)
        passed_text = tr("passed", passed=len(passed))
        if len(passed) > len(candidates):
            passed_text = tr("passed_top", passed=len(passed), candidates=len(candidates))
        stats_line = tr("stats", runs=runs, fetched=fetched, inserted=inserted, passed=passed_text, trends=stats["trends"])
        # 号の時刻はここで1回だけ取る。見出し、メール、Web版で分が食い違わないように。
        sent_at = datetime.now(TZ)
        header = tr("header", title=TEXT[LANGUAGE]["title"], time=f"{sent_at:%m/%d %H:%M}", stats=stats_line)
        # 取得や判定の失敗は Discord のヘッダにだけ書く。メールには入れない。
        for failed_stage, reason in errors:
            header += "\n" + tr("header_warning", stage=stage_label(failed_stage), reason=one_line(reason, 200))
        row_map = {r["id"]: r for r in candidates}
        messages = build_messages(header, trends, row_map)
        mail_cfg = cfg.get("mail", {})
        email = build_email(trends, row_map, stats_line, sent_at) if mail_cfg.get("enabled") else None
        issue = build_issue(trends, row_map, stats_line, sent_at) if web_cfg.get("enabled") else None
        if args.dry_run:
            print(json.dumps(messages, ensure_ascii=False, indent=2))
            if email and args.email_preview:
                args.email_preview.write_text(email[2])
                log(f"メールの件名: {email[0]} / HTML: {args.email_preview}")
            if issue:
                if args.issue_preview:
                    args.issue_preview.write_text(json.dumps(issue, ensure_ascii=False, indent=2))
                log(f"Web版に載せる号: {issue['id']}（{len(issue['topics'])}トピック）"
                    + (f" / JSON: {args.issue_preview}" if args.issue_preview else ""))
            finish("dry_run", error=format_errors(errors) or None)
            return
        webhook = read_secret("discord_webhook")
        message_ids = post_messages(webhook, messages)
        consume(db, run_id, passed)
        finish("posted", error=format_errors(errors) or None, message_ids=message_ids)
        log(f"Discord送信: message_id={','.join(message_ids)}")

        # Discord は送れているので、メールと Web版の失敗は警告に留めて run を posted のままにする。
        if email:
            stage = Stage.MAIL
            failures = send_email_to_each(mail_cfg, email)
            if failures:
                saved = save_pending_email(mail_cfg, email, [to for to, _ in failures])
                log(f"メールを保存した（次回再送）: {saved.name}")
                reason = "; ".join(dict.fromkeys(str(e) for _, e in failures))
                errors.append((stage, reason))
                finish("posted", error=format_errors(errors), message_ids=message_ids)
                warn(tr("mail_failed", reason=one_line(reason, 300), name=saved.name))
        if issue:
            stage = Stage.WEB
            try:
                publish_issue(web_cfg, issue)
            except Exception as e:
                traceback.print_exc()
                reason = str(e) or type(e).__name__
                errors.append((stage, reason))
                finish("posted", error=format_errors(errors), message_ids=message_ids)
                try:
                    saved_name = save_pending_issue(issue).name
                    log(f"号を保存した（次回再送）: {saved_name}")
                except OSError as save_error:
                    traceback.print_exc()
                    saved_name = f"{issue['id']}.json: {save_error}"
                warn(tr("web_failed", reason=one_line(reason, 300), name=saved_name))
    except Exception as e:
        traceback.print_exc()
        fail(errors + [(stage, str(e) or type(e).__name__)])


if __name__ == "__main__":
    main()
