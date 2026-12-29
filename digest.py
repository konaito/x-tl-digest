"""XのおすすめTLから技術トレンドを拾い、Clef で絞り、claude -p で要約して Discord とメールで送る。

launchd（Linux では cron）から2種類の回を起動する想定。設定は config.toml（config.example.toml を写して作る）。

- 取得だけの回（--collect）: TL を取得して Clef で判定し、DB にためる。要約も送信もしない。
- 送信の回（フラグなし）: 10:00 と 20:00。自分でも取得と判定を行い、前回の送信の回より後にたまった分を要約して送る。
- 受け口を使う送信の回（--state remote）: 取得をせず、受け口の行を要約して送る。判定は取得の台が済ませる。\n  新しい投稿が無ければ送らない。
"""

import argparse
import asyncio
import fcntl
import html
import http.client
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
import tomllib
import traceback
import unicodedata
import urllib.error
import urllib.parse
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
STATE_TOKEN_SERVICE = "x-tl-digest.state-token"
CF_AI_TOKEN_SERVICE = "x-tl-digest.cf-ai-token"
CLAUDE_FALLBACK_TOKEN_SERVICE = "x-tl-digest.claude-fallback-token"

DEFAULT_KEYCHAIN_SERVICES = {
    "x_cookies": COOKIE_SERVICE,
    "discord_webhook": WEBHOOK_SERVICE,
    "mail_url": MAIL_URL_SERVICE,
    "mail_token": MAIL_TOKEN_SERVICE,
    "web_token": WEB_TOKEN_SERVICE,
    "state_token": STATE_TOKEN_SERVICE,
    "cf_ai_token": CF_AI_TOKEN_SERVICE,
    "claude_fallback_token": CLAUDE_FALLBACK_TOKEN_SERVICE,
}
SECRET_ENV = {
    "x_cookies": "X_TL_DIGEST_X_COOKIES",
    "discord_webhook": "X_TL_DIGEST_DISCORD_WEBHOOK",
    "mail_url": "X_TL_DIGEST_MAIL_URL",
    "mail_token": "X_TL_DIGEST_MAIL_TOKEN",
    "web_token": "X_TL_DIGEST_WEB_TOKEN",
    "state_token": "X_TL_DIGEST_STATE_TOKEN",
    "cf_ai_token": "X_TL_DIGEST_CF_AI_TOKEN",
    "claude_fallback_token": "X_TL_DIGEST_CLAUDE_FALLBACK_TOKEN",
}
# config.toml が無い台（action の送信の回）は、config.toml の全文をこの環境変数で受ける。
CONFIG_ENV = "X_TL_DIGEST_CONFIG"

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
    STATE = "状態の受け口"
    # 失敗の段ではない。reason は判定できずに受け口へ送っていない投稿の数で、取得の回が送信の回へ渡す。
    UNJUDGED = "判定の残り"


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
        "toc": "目次",
        "count": "{label}（{n}件）",
        "mail_footer": "x-tl-digest が自動で送っています。",
        "web_link": "Web 版とバックナンバー",
        "stage_failed": "{stage}で失敗した: {reason}",
        "lock_timeout": "別の実行が {sec} 秒待っても終わらないので、この回は何もせずに終えた",
        "collect_streak": "取得だけの回が{streak}回続けて失敗した。次に成功するまで、この警告は出さない。{errors}",
        "mail_failed": "メール送信失敗: {reason}。pending に保存（{name}）",
        "web_failed": "Web版への送信失敗: {reason}。pending に保存（{name}）",
        "abandoned": "[警告] 前の送信の回（{time} に開始）が60分を過ぎても終わらなかったので打ち切った。その回が使った投稿は送り直さない",
        "last_fetch": "最後に取得できたのは{time}",
        "no_fetch": "取得できた回が受け口に無い",
        "not_published_no_new": "前の送信の回より後の新しい投稿が無いので、今回は出さなかった",
        "not_published_none_passed": "判定を通った投稿が無いので、今回は出さなかった",
        "not_published_no_trends": "まとめるトレンドが無いので、今回は出さなかった",
        "not_published_only_old": "前の送信の回より後に取った投稿で判定を通ったものが無いので、今回は出さなかった",
        "held_back": "判定を通ったのに号に入れなかった投稿が{count}件ある（前の送信の回より前に取った分で、次の号にも入れない）",
        "unjudged_received": "[警告] 判定前の投稿が{count}件届いた。この台では判定できないので号の候補にしない。取得の台の定期実行を入れ直す",
        "classify_failed": "[警告] Clef の判定に{count}件失敗した",
        "unjudged": "[警告] Clef の判定に失敗して、まだ送れていない投稿が{count}件ある",
        "not_sent_recent": "この回は送らなかった。前の送信の回（{time} に開始）から6時間たっていないと受け口が断った",
        "limit_reached": "利用上限に当たった。いつもの認証: {login}。予備の認証: {fallback}",
        "limit_until": "{time} に戻る",
        "limit_unknown": "リセット時刻は読めず、{time} より後に試し直す",
        "limit_other": "失敗した（{reason}）",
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
        "toc": "Contents",
        "count": "{label} ({n})",
        "mail_footer": "Sent automatically by x-tl-digest.",
        "web_link": "Web edition and back issues",
        "stage_failed": "{stage} failed: {reason}",
        "lock_timeout": "Another run did not finish within {sec} seconds, so this run did nothing",
        "collect_streak": "Collect runs failed {streak} times in a row. This warning will not repeat until one succeeds. {errors}",
        "mail_failed": "Sending the email failed: {reason}. Saved to pending ({name})",
        "web_failed": "Posting to the web archive failed: {reason}. Saved to pending ({name})",
        "abandoned": "[Warning] The previous send run (started {time}) did not finish within 60 minutes and was abandoned. Posts it used will not be sent again",
        "last_fetch": "The last successful fetch was at {time}",
        "no_fetch": "No successful fetch has reached the state API",
        "not_published_no_new": "Nothing was published: no new posts since the previous send",
        "not_published_none_passed": "Nothing was published: no post passed the classifier",
        "not_published_no_trends": "Nothing was published: no trend to report",
        "not_published_only_old": "Nothing was published: no post fetched since the previous send passed the classifier",
        "held_back": "Posts that passed but were left out: {count} (fetched before the previous send; later issues will not include them either)",
        "unjudged_received": "[Warning] Unclassified posts received: {count}. This machine cannot classify them, so they are left out. Reinstall the schedule on the fetching machine",
        "classify_failed": "[Warning] Posts Clef failed to classify: {count}",
        "unjudged": "[Warning] Posts not sent yet because Clef classification failed: {count}",
        "not_sent_recent": "This run sent nothing: the state API refused it because the previous send (started {time}) was less than 6 hours ago",
        "limit_reached": "Usage limit reached. Usual login: {login}. Fallback login: {fallback}",
        "limit_until": "back at {time}",
        "limit_unknown": "reset time unreadable, will try again after {time}",
        "limit_other": "failed ({reason})",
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
        Stage.STATE: "The state API",
        Stage.UNJUDGED: "Posts waiting for classification",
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
# 送信の回の直前の取得の枠（TZ の時刻）。この枠でまだ取っていなければ、--min-interval にかかわらず取る。
PRE_SEND_WINDOWS = ((9, 45), (10, 0)), ((19, 45), (20, 0))
NETWORK_PROBE = ("x.com", 443)
NETWORK_POLL_SEC = 10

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
  images TEXT,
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
   - source_urls: NotebookLM に入れて深掘りできる外部URL。入力の urls にあるものだけを使い、x.com と twitter.com のURLは除く。なければ空配列。{keyword_rule}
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
   - source_urls: external URLs that can be loaded into NotebookLM for a deeper look. Use only URLs from the input's urls, excluding x.com and twitter.com URLs. If there are none, use an empty array.{keyword_rule}
4. Write in English.

Posts:
{posts}
"""

SUMMARY_PROMPTS = {"ja": SUMMARY_PROMPT, "en": SUMMARY_PROMPT_EN}

KEYWORD_GUIDES = {
    "ja": (
        "固有名詞、製品名、サービス名、技術用語を、投稿に出てくる元の表記で書く（例: Claude Code、Node.js、OIDC、CI/CD）。"
        "版の番号は付けず、製品やモデルの系列の名前で書く（例: Bun v1.5 は Bun、Node.js 26系 は Node.js、Claude Opus 5.5 は Claude Opus）。"
        "名前の一部だけを書かない（例: Gemini Helium を Helium に、Google AI Ultra を Ultra にしない）。"
        "「発表」「公開」「AI」だけのような一般語と、数値、設定値、CVE 番号のようなその回にしか出ない細部は入れない。"
        "投稿にない固有名詞は足さない。1語は40字以内にし、同じ語を重ねない。当てはまる語がなければ空配列。"
    ),
    "en": (
        "Use proper nouns, product names, service names, and technical terms, spelled as they appear in the posts "
        "(e.g. Claude Code, Node.js, OIDC, CI/CD). Leave out version numbers and use the name of the product or model "
        "line (e.g. Bun for Bun v1.5, Node.js for Node.js 26, Claude Opus for Claude Opus 5.5). "
        "Do not write only part of a name (e.g. do not shorten Gemini Helium to Helium or Google AI Ultra to Ultra). "
        "Do not include a generic word alone, such as \"announcement\", \"release\", or \"AI\", or details that only "
        "matter in this one issue, such as numbers, setting values, or CVE ids. Do not add proper nouns that are not "
        "in the posts. Keep each word within 40 characters and do not repeat a word. If no word fits, use an empty array."
    ),
}
KEYWORD_RULES = {
    "ja": "\n   - keywords: このトピックを Web 版のキーワード索引で引くための語を、重要な順に最大5語。" + KEYWORD_GUIDES["ja"],
    "en": "\n   - keywords: up to 5 words, most important first, for looking up this topic in the web edition's keyword "
          "index. " + KEYWORD_GUIDES["en"],
}
KNOWN_KEYWORDS_HINTS = {
    "ja": "\n     索引にすでにある語は次のとおり。同じものを指すときは、この表記をそのまま使う: {words}",
    "en": "\n     These words are already in the index. When you mean the same thing, use the same spelling: {words}",
}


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
    if path.exists():
        return tomllib.loads(path.read_text())
    if os.environ.get(CONFIG_ENV):
        return tomllib.loads(os.environ[CONFIG_ENV])
    sys.exit("config.toml がない。config.example.toml を config.toml に写して書き換える。")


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
    if "state" in cfg and not cfg["state"].get("endpoint"):
        sys.exit("config.toml の [state] に endpoint が無い")
    send_times = cfg.get("state", {}).get("send_times", list(DEFAULT_SEND_TIMES))
    if not (isinstance(send_times, list) and send_times and all(
            isinstance(t, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t) for t in send_times)):
        sys.exit(f'config.toml の [state] send_times は ["10:00", "20:00"] の形にする: {send_times!r}')
    LANGUAGE, TZ = language, tz
    KEYCHAIN_ACCOUNT = cfg.get("keychain_account") or os.environ.get("USER", "")
    KEYCHAIN_SERVICES = DEFAULT_KEYCHAIN_SERVICES | services


def open_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    if "images" not in {r[1] for r in db.execute("PRAGMA table_info(tweets)")}:
        db.execute("ALTER TABLE tweets ADD COLUMN images TEXT")
        db.commit()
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

# Web 版と取り決めた投稿の画像（#38）。
POST_IMAGES_MAX = 4
POST_IMAGE_HOST = "pbs.twimg.com"


def post_images(urls: list) -> list[str]:
    kept = []
    for url in urls:
        if not isinstance(url, str) or url in kept:
            continue
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            continue
        if parts.scheme == "https" and parts.hostname == POST_IMAGE_HOST:
            kept.append(url)
    return kept[:POST_IMAGES_MAX]


def stored_images(value: str | None) -> list[str]:
    try:
        urls = json.loads(value) if value else []
    except ValueError:
        return []
    return post_images(urls) if isinstance(urls, list) else []


def media_urls(tweet) -> list[str]:
    try:
        return [m.media_url for m in tweet.media]
    except Exception as e:  # 画像を読めない投稿も、本文はメールと Discord に出す
        log(f"投稿 {tweet.id} の画像を読めなかったので、画像なしで残す: {e!r}")
        return []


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
        "images": json.dumps(post_images(media_urls(src))),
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
           (id, author, author_name, text, quoted_text, lang, created_at, likes, retweets, views, urls, images,
            fetched_at)
           VALUES (:id, :author, :author_name, :text, :quoted_text, :lang, :created_at, :likes, :retweets, :views,
                   :urls, :images, :fetched_at)""",
        rows,
    )
    db.commit()
    return db.total_changes - before


class ApiError(RuntimeError):
    def __init__(self, message: str, status: int | None, data: object = None):
        super().__init__(message)
        self.status = status
        self.data = data

    @property
    def transient(self) -> bool:
        return self.status is None or self.status >= 500 or self.status in (408, 429)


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


CF_API_BASE = "https://api.cloudflare.com/client/v4"
CLEF_ATTEMPTS = 3
CLEF_RETRY_BASE_SEC = 3.0


def workers_ai_request(url: str, token: str, body: dict) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body, ensure_ascii=False).encode(), method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": "x-tl-digest"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as res:
            raw = res.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body_text = e.read().decode("utf-8", "replace")
        raise ApiError(f"Workers AI が HTTP {e.code}: {one_line(body_text, 300)}", e.code) from None
    except OSError as e:
        raise ApiError(f"Workers AI に接続できない: {getattr(e, 'reason', e)}", None) from None
    try:
        return json.loads(raw)
    except ValueError:
        raise ApiError(f"Workers AI が JSON でない応答を返した: {one_line(raw, 300)}", None) from None


def clef_answers(data: dict) -> dict:
    """REST の応答は Cloudflare の API の共通の包み（success、errors、result）に入っている。"""
    if isinstance(data, dict) and data.get("success") is False:
        raise RuntimeError(f"Workers AI が失敗を返した: {one_line(json.dumps(data.get('errors'), ensure_ascii=False), 300)}")
    result = data.get("result") if isinstance(data, dict) else None
    answers = result.get("answers") if isinstance(result, dict) else None
    if not isinstance(answers, dict):
        raise RuntimeError(f"Workers AI の応答に answers が無い: {one_line(json.dumps(data, ensure_ascii=False), 300)}")
    return answers


def rest_clef_runner(clef_cfg: dict, token: str):
    """cf ai run の代わりに Workers AI の REST で判定する関数を返す。cf の無い台（action）で使う。

    認証や権限の誤りのような直らないエラーを1回受けたら、残りの行は呼ばずに失敗にする。
    """
    if not clef_cfg.get("account_id"):
        raise RuntimeError("config.toml の [clef] の account_id が空。Workers AI の REST で判定するときは要る")
    url = f"{clef_cfg.get('api_base') or CF_API_BASE}/accounts/{clef_cfg['account_id']}/ai/run/{clef_cfg['model']}"
    fatal: list[str] = []

    def run(cfg: dict, row) -> dict:
        if fatal:
            raise RuntimeError(f"Workers AI を呼ぶのをやめた: {fatal[0]}")
        body = clef_request(cfg, row)
        for attempt in range(CLEF_ATTEMPTS):
            try:
                return clef_answers(workers_ai_request(url, token, body))
            except ApiError as e:
                if not e.transient:
                    fatal.append(str(e))
                    raise RuntimeError(str(e)) from None
                if attempt == CLEF_ATTEMPTS - 1:
                    raise RuntimeError(f"Workers AI が{CLEF_ATTEMPTS}回失敗: {e}") from None
                time.sleep(CLEF_RETRY_BASE_SEC * (attempt + 1))
        raise AssertionError("unreachable")

    return run


def classify(
    db: sqlite3.Connection, clef_cfg: dict, runner=None, since: str | None = None,
    failed_before: frozenset[str] = frozenset(), retry_note: str = "次回に再判定する",
) -> tuple[int, int]:
    """判定前の投稿を判定し、（できた数, 失敗した数）を返す。1件もできなければ例外にする。

    since より前に取得した投稿は判定しない。失敗したのが failed_before の投稿だけなら例外にしない。
    前から失敗する1件が残っているだけの回を、毎回の失敗にしないためである。
    """
    runner = runner or run_clef
    query = "SELECT * FROM tweets WHERE classified_at IS NULL"
    rows = db.execute(f"{query} AND fetched_at >= ?", (since,)) if since else db.execute(query)
    rows = rows.fetchall()
    if not rows:
        return 0, 0
    done, failed_ids, errors = 0, set(), []
    with ThreadPoolExecutor(max_workers=clef_cfg["concurrency"]) as pool:
        futures = {pool.submit(runner, clef_cfg, row): row["id"] for row in rows}
        for fut in as_completed(futures):
            try:
                ans = fut.result()
            except Exception as e:  # 1件の失敗で全体を止めない
                failed_ids.add(futures[fut])
                errors.append(str(e))
                continue
            db.execute(
                "UPDATE tweets SET p_tech = ?, p_worth = ?, importance = ?, classified_at = ? WHERE id = ?",
                (ans["is_tech"]["noul"], ans["worth"]["noul"], ans["importance"]["score"], now_iso(), futures[fut]),
            )
            done += 1
    db.commit()
    failed = len(failed_ids)
    if done == 0 and not failed_ids <= failed_before:
        raise RuntimeError(f"Clef の判定が全件失敗した（{failed}件）: {errors[0]}")
    if failed:
        log(f"Clef の判定に {failed} 件失敗した。{retry_note}: {errors[0]}")
    return done, failed


def lookback_since(summary_cfg: dict) -> str:
    """これより前に取得した投稿は、送信の回の候補にしない。"""
    since = datetime.now(timezone.utc) - timedelta(hours=summary_cfg["lookback_hours"])
    return since.isoformat(timespec="seconds")


def select_passed(db: sqlite3.Connection, clef_cfg: dict, summary_cfg: dict) -> list[sqlite3.Row]:
    """しきい値を通り、まだどの送信の回にも使われていない投稿を、重要な順に全部返す。

    要約に渡すのは先頭の max_candidates 件。取得だけの回がためた分も、lookback_hours 以内ならここに入る。
    """
    since = lookback_since(summary_cfg)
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


# --- 取得の歯止め ---


def pre_send_window_start(now: datetime) -> datetime | None:
    for start, end in PRE_SEND_WINDOWS:
        if start <= (now.hour, now.minute) < end:
            return now.replace(hour=start[0], minute=start[1], second=0, microsecond=0)
    return None


def fetch_is_due(last: datetime | None, now: datetime, min_interval: timedelta) -> bool:
    if last is None or now - last >= min_interval:
        return True
    window = pre_send_window_start(now)
    return window is not None and last < window


def last_fetched_at(db: sqlite3.Connection) -> datetime | None:
    value = db.execute("SELECT MAX(started_at) FROM runs WHERE fetched > 0").fetchone()[0]
    return datetime.fromisoformat(value) if value else None


def network_reachable() -> bool:
    try:
        with socket.create_connection(NETWORK_PROBE, timeout=5):
            return True
    except OSError:
        return False


def wait_for_network(wait_sec: float) -> None:
    """スリープから起きた直後は、ネットがつながる前に launchd が起動することがある。"""
    deadline = time.monotonic() + wait_sec
    while not network_reachable():
        if time.monotonic() >= deadline:
            log(f"{wait_sec:g} 秒待ってもネットにつながらないので、そのまま取得を試す")
            return
        time.sleep(NETWORK_POLL_SEC)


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


# --- キーワード（Web 版の索引。取り決めは #24 と #25） ---

KEYWORDS_MAX = 5
KEYWORD_MAX_CHARS = 40
GENERIC_KEYWORDS = {"ai", "発表", "公開"}
KNOWN_KEYWORDS_LIMIT = 100
KNOWN_KEYWORDS_TIMEOUT_SEC = 5


def keyword_key(word: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", word).lower().split())


def clean_keywords(words: object, spellings: dict[str, str] | None = None) -> list[str]:
    """取り決め（最大5語、1〜40字、照合キーで重ならない、一般語なし）に合わせる。spellings は照合キーから表記への表。"""
    out: list[str] = []
    seen: set[str] = set()
    for word in words if isinstance(words, list) else []:
        if not isinstance(word, str):
            continue
        text = (spellings or {}).get(keyword_key(word)) or " ".join(word.split())
        key = keyword_key(text)
        if not key or key in seen or key in GENERIC_KEYWORDS or len(text) > KEYWORD_MAX_CHARS:
            continue
        seen.add(key)
        out.append(text)
        if len(out) == KEYWORDS_MAX:
            break
    return out


def keywords_url(endpoint: str, limit: int = KNOWN_KEYWORDS_LIMIT) -> str:
    return f"{endpoint.rstrip('/').rsplit('/', 1)[0]}/keywords?limit={limit}"


def fetch_known_keywords(web_cfg: dict) -> list[str]:
    """Web 版の索引の上位語を読む。読めなければ空にして、要約と送信を止めない。"""
    try:
        req = urllib.request.Request(keywords_url(web_cfg["endpoint"]), headers={"User-Agent": "x-tl-digest"})
        with urllib.request.urlopen(req, timeout=KNOWN_KEYWORDS_TIMEOUT_SEC) as res:
            data = json.loads(res.read().decode("utf-8", "replace"))
    except (OSError, ValueError, http.client.HTTPException) as e:
        log(f"索引の語を読めなかった（候補語なしで要約する）: {one_line(str(e) or type(e).__name__, 200)}")
        return []
    items = data.get("keywords") if isinstance(data, dict) and data.get("ok") is True else None
    if not isinstance(items, list):
        log(f"索引の語の形が取り決めと違う（候補語なしで要約する）: {one_line(json.dumps(data, ensure_ascii=False), 200)}")
        return []
    words = [i["keyword"] for i in items if isinstance(i, dict) and isinstance(i.get("keyword"), str) and i["keyword"].strip()]
    return list(dict.fromkeys(words))[:KNOWN_KEYWORDS_LIMIT]


def summary_schema(with_keywords: bool) -> dict:
    if not with_keywords:
        return SUMMARY_SCHEMA
    schema = json.loads(json.dumps(SUMMARY_SCHEMA))
    item = schema["properties"]["trends"]["items"]
    item["properties"]["keywords"] = {"type": "array", "items": {"type": "string"}}
    item["required"].append("keywords")
    return schema


# --- claude -p で要約 ---


def keyword_rule(known: list[str] | None) -> str:
    if known is None:
        return ""
    rule = KEYWORD_RULES[LANGUAGE]
    if known:
        rule += KNOWN_KEYWORDS_HINTS[LANGUAGE].format(words=json.dumps(known, ensure_ascii=False))
    return rule


def build_prompt(candidates: list[sqlite3.Row], summary_cfg: dict, known_keywords: list[str] | None = None) -> str:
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
        keyword_rule=keyword_rule(known_keywords),
    )


CLAUDE_LIMIT_TEXT = re.compile(r"You've hit your [^·\n]*limit")
CLAUDE_RESET_TEXT = re.compile(
    r"resets (?:(?P<month>[A-Z][a-z]{2}) (?P<day>\d{1,2}) at )?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?(?P<half>am|pm) \((?P<tz>[^)]+)\)"
)
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
CLAUDE_LIMIT_RETRY = timedelta(hours=6)
CLAUDE_LIMIT_MAX = timedelta(days=8)
# リセットの直後に出た上限の文を、翌日や翌年の時刻と読まないための幅。
CLAUDE_RESET_GRACE = timedelta(minutes=10)
# CLAUDE_CODE_OAUTH_TOKEN より先に使われる認証（https://code.claude.com/docs/en/authentication の Authentication precedence）。
CLAUDE_AUTH_ENV_BEFORE_TOKEN = {
    "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
    "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY",
}


class ClaudeUsageLimit(RuntimeError):
    """claude -p が、使った認証の利用上限で終わった。text は claude の出した上限の文。"""

    def __init__(self, message: str, text: str):
        super().__init__(message)
        self.text = text


def usage_limit_text(proc: subprocess.CompletedProcess) -> str | None:
    """利用上限で終わった claude -p なら、その文を返す。混雑による 429 や過負荷は利用上限に数えない。"""
    try:
        result = json.loads(proc.stdout)
    except ValueError:
        result = None
    if isinstance(result, dict):
        text = str(result.get("result") or "")
        limited = result.get("api_error") == "usage_limit_reached" or CLAUDE_LIMIT_TEXT.search(text)
        return text if limited and (proc.returncode != 0 or result.get("is_error")) else None
    text = f"{proc.stderr}\n{proc.stdout}"
    return text if proc.returncode != 0 and CLAUDE_LIMIT_TEXT.search(text) else None


def parse_reset_time(text: str, now: datetime) -> datetime | None:
    """上限の文のリセット時刻を返す。読めないときと、8日より先か過ぎた日付になるときは None を返す。"""
    m = CLAUDE_RESET_TEXT.search(text)
    if not m or not 1 <= int(m["hour"]) <= 12:
        return None
    try:
        local = now.astimezone(ZoneInfo(m["tz"]))
        at = local.replace(hour=int(m["hour"]) % 12 + (12 if m["half"] == "pm" else 0),
                           minute=int(m["minute"] or 0), second=0, microsecond=0)
        if m["month"]:
            at = at.replace(month=MONTHS.index(m["month"]) + 1, day=int(m["day"]))
            if at < now - CLAUDE_RESET_GRACE:
                at = at.replace(year=at.year + 1)
        elif at < now - CLAUDE_RESET_GRACE:
            at += timedelta(days=1)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return at if at <= now + CLAUDE_LIMIT_MAX else None


def claude_limits_path() -> Path:
    return DB_PATH.parent / "claude_limits.json"


def read_claude_limits() -> dict[str, dict]:
    """上限に当たった認証ごとの、呼ばずに待つ期限。読めない記録は無いものとして扱い、claude を呼ぶ。"""
    path = claude_limits_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
        limits = {name: {"until": datetime.fromisoformat(v["until"]), "known": bool(v.get("known"))}
                  for name, v in data.items()}
        if any(v["until"].tzinfo is None for v in limits.values()):
            raise ValueError("時刻帯が無い")
        return limits
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        log(f"{path.name} を読めないので、利用上限の記録なしで続ける: {one_line(str(e), 120)}")
        return {}


def write_claude_limits(limits: dict[str, dict]) -> None:
    path = claude_limits_path()
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: {**v, "until": v["until"].isoformat()} for k, v in limits.items()}))
    tmp.replace(path)


def run_claude(cmd: list[str], prompt: str, token: str | None = None) -> dict:
    """claude -p を1回呼ぶ。token があれば、ログイン中の認証の代わりにそれを使う。"""
    options = {}
    if token is not None:
        kept = {k: v for k, v in os.environ.items() if k not in CLAUDE_AUTH_ENV_BEFORE_TOKEN}
        options["env"] = kept | {"CLAUDE_CODE_OAUTH_TOKEN": token}
    proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=900, cwd=ROOT, **options)
    limit_text = usage_limit_text(proc)
    if proc.returncode != 0:
        message = f"claude -p が終了コード {proc.returncode}: {(proc.stderr or proc.stdout)[-400:]}"
        raise ClaudeUsageLimit(message, limit_text) if limit_text is not None else RuntimeError(message)
    result = json.loads(proc.stdout)
    if result.get("is_error") or not result.get("structured_output"):
        message = f"claude -p がエラーを返した: {str(result.get('result'))[:400]}"
        raise ClaudeUsageLimit(message, limit_text) if limit_text is not None else RuntimeError(message)
    return result


def read_fallback_token() -> str:
    token = read_secret("claude_fallback_token")
    if not token:
        raise RuntimeError("予備の認証が空")
    return token


def run_claude_with_fallback(cmd: list[str], prompt: str) -> dict:
    """いつもの認証が利用上限のときだけ、予備の認証で1回続ける。上限の間の認証は呼ばない。"""
    limits = read_claude_limits()

    def attempt(name: str, label: str, token: str | None) -> dict | None:
        try:
            return run_claude(cmd, prompt, token)
        except ClaudeUsageLimit as e:
            now = datetime.now(timezone.utc)
            until = parse_reset_time(e.text, now)
            limits[name] = {"until": until or now + CLAUDE_LIMIT_RETRY, "known": until is not None}
            write_claude_limits(limits)
            log(f"{label}が利用上限に当たった（{describe(name)}）: {one_line(e.text, 200)}")
            return None

    def limited(name: str) -> bool:
        return name in limits and datetime.now(timezone.utc) < limits[name]["until"]

    def describe(name: str) -> str:
        entry = limits[name]
        return tr("limit_until" if entry["known"] else "limit_unknown", time=show_time(entry["until"].isoformat()))

    if limited("login"):
        log(f"いつもの認証は利用上限の間なので呼ばない（{describe('login')}）")
    elif result := attempt("login", "いつもの認証", None):
        return result
    if limited("fallback"):
        log(f"予備の認証も利用上限の間なので呼ばない（{describe('fallback')}）")
    else:
        try:
            result = attempt("fallback", "予備の認証", read_fallback_token())
        except Exception as e:
            reason = tr("limit_other", reason=one_line(str(e), 100))
            raise RuntimeError(tr("limit_reached", login=describe("login"), fallback=reason)) from e
        if result:
            log("予備の認証で要約した")
            return result
    raise RuntimeError(tr("limit_reached", login=describe("login"), fallback=describe("fallback")))


def summarize(candidates: list[sqlite3.Row], summary_cfg: dict, known_keywords: list[str] | None = None) -> list[dict]:
    """known_keywords が None なら keywords を作らせない。[web] の無い config の指示文を変えないため（#6 の golden）。"""
    prompt = build_prompt(candidates, summary_cfg, known_keywords)
    # --setting-sources project でユーザー設定の hook（日記・通知など）を読み込ませない。
    cmd = [
        "claude", "-p",
        "--setting-sources", "project",
        "--tools", "",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--output-format", "json",
        "--json-schema", json.dumps(summary_schema(known_keywords is not None)),
    ]
    if summary_cfg["model"]:
        cmd += ["--model", summary_cfg["model"]]
    result = (run_claude_with_fallback if summary_cfg.get("fallback_auth") else run_claude)(cmd, prompt)

    # リンクと投稿者は必ず DB の値から作るので、入力にない id や URL はここで捨てる。
    ids = {r["id"] for r in candidates}
    known_urls = {u for r in candidates for u in json.loads(r["urls"])}
    spellings = {keyword_key(w): w for w in reversed(known_keywords or [])}
    dropped = 0
    trends = []
    for t in result["structured_output"]["trends"]:
        t["tweet_ids"] = [i for i in t["tweet_ids"] if i in ids][:3]
        t["source_urls"] = [
            u for u in t["source_urls"] if u in known_urls and "://x.com/" not in u and "://twitter.com/" not in u
        ]
        if known_keywords is not None:
            raw = t.get("keywords")
            t["keywords"] = clean_keywords(raw, spellings)
            dropped += len(raw) - len(t["keywords"]) if isinstance(raw, list) else 0
        if t["tweet_ids"]:
            trends.append(t)
    if known_keywords is not None:
        log(f"キーワード: {sum(len(t['keywords']) for t in trends)}語（取り決めに合わず落とした語 {dropped}）")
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


MAIL_COLORS = {
    "background": "#ffffff",
    "foreground": "#09090b",
    "muted": "#f4f4f5",
    "muted_foreground": "#71717b",
    "border": "#e4e4e7",
    "primary": "#18181b",
    "primary_foreground": "#fafafa",
    "link": "#1d4ed8",
    "take_rule": "#a1a1aa",
}
MAIL_FONT = ("-apple-system,BlinkMacSystemFont,'Hiragino Sans','Hiragino Kaku Gothic ProN',"
             "'Noto Sans JP','Segoe UI',sans-serif")
MAIL_POST_CHARS = 90
MAIL_SOURCE_PATH_CHARS = 60
TRACKING_PARAM = re.compile(r"^(utm_.+|fbclid|gclid)$")


def web_site_url(web_cfg: dict) -> str | None:
    """Web 版のトップの URL。受け取り API と同じ origin にある（web/routes/index.tsx と web/routes/api/issues.ts）。"""
    if not web_cfg.get("enabled"):
        return None
    try:
        parts = urllib.parse.urlsplit(web_cfg.get("endpoint") or "")
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def source_label(url: str) -> tuple[str, str]:
    """web/src/source.ts の sourceLabel と同じ見せ方にする。読めない URL はそのまま出す。"""
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
    except ValueError:
        return url, ""
    if not parts.netloc:
        return url, ""
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
             if not TRACKING_PARAM.match(k)]
    path = urllib.parse.unquote(parts.path)
    path = f"{path}?{urllib.parse.unquote(urllib.parse.urlencode(query))}" if query else path.rstrip("/")
    return host.removeprefix("www.") if host else parts.netloc, path


def build_email(
    trends: list[dict], rows: dict[str, sqlite3.Row], stats_line: str, now: datetime | None = None,
    site_url: str | None = None,
) -> tuple[str, str, str]:
    """件名・プレーンテキスト・HTML を返す。

    見た目は Web 版の号のページ（web/public/style.css）にそろえる。メールクライアントで崩れないよう、
    HTML は table の組みとインラインのスタイルだけで書き、CSS の変数、flex、grid、擬似要素を使わない。
    """
    now = now or datetime.now(TZ)
    text = TEXT[LANGUAGE]
    c = MAIL_COLORS
    subject = build_subject(trends, now)
    sent_at = f"{now:%Y/%m/%d %H:%M}"
    esc = html.escape
    topics = []
    for trend in trends:
        tweets = [(rows[tid], f"https://x.com/{rows[tid]['author']}/status/{tid}") for tid in trend["tweet_ids"]]
        topics.append({"trend": trend, "url": tweets[0][1], "tweets": tweets})

    def count(label: str, n: int) -> str:
        return tr("count", label=label, n=n)

    rule = "=" * 40
    text_parts = [f"{text['title']}\n{sent_at}\n{stats_line}\n", f"{text['toc']}\n"
                  + "".join(f"{i}. {t['trend']['title']}\n" for i, t in enumerate(topics, 1))]
    for i, topic in enumerate(topics, 1):
        trend = topic["trend"]
        part = (f"{rule}\n{i}. {trend['title']}\n{topic['url']}\n\n{trend['summary']}\n\n"
                f"[{text['take']}]\n{trend['take']}\n\n[{count(text['key_posts'], len(topic['tweets']))}]\n"
                + "\n".join(f"@{r['author']} {one_line(r['text'], 80)}\n  {u}" for r, u in topic["tweets"]) + "\n")
        if trend["source_urls"]:
            part += f"\n[{count(text['sources'], len(trend['source_urls']))}]\n" + "\n".join(trend["source_urls"]) + "\n"
        text_parts.append(part)
    footer_lines = [text["mail_footer"]] + ([f"{text['web_link']}: {site_url}"] if site_url else [])
    text_parts.append("-" * 40 + "\n" + "\n".join(footer_lines) + "\n")

    label_style = f"margin:0 0 8px;font-size:14px;line-height:1.5;font-weight:600;color:{c['muted_foreground']}"
    table = 'role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"'
    toc_rows = "".join(
        f'<tr><td width="24" valign="top" style="padding:0 8px 8px 0;font-size:14px;line-height:1.6;'
        f'color:{c["muted_foreground"]};text-align:right">{i}</td>'
        f'<td valign="top" style="padding:0 0 8px;font-size:16px;line-height:1.6;color:{c["foreground"]}">'
        f'{esc(t["trend"]["title"])}</td></tr>'
        for i, t in enumerate(topics, 1)
    )
    blocks = []
    for i, topic in enumerate(topics, 1):
        trend = topic["trend"]
        posts = "".join(
            f'<div style="margin:0 0 8px;padding:0 0 0 12px;border-left:2px solid {c["border"]};'
            f'font-size:14px;line-height:1.7">'
            f'<a href="{esc(u)}" style="color:{c["link"]};text-decoration:none;font-weight:600">@{esc(r["author"])}</a><br>'
            f'<span style="color:{c["muted_foreground"]}">{esc(one_line(r["text"], MAIL_POST_CHARS))}</span></div>'
            for r, u in topic["tweets"]
        )
        sources = ""
        if trend["source_urls"]:
            items = []
            for u in trend["source_urls"]:
                host, path = source_label(u)
                path_html = f' <span style="color:{c["muted_foreground"]};font-weight:400">{esc(one_line(path, MAIL_SOURCE_PATH_CHARS))}</span>' if path else ""
                items.append(
                    f'<div style="margin:0 0 4px;font-size:14px;line-height:1.7;word-break:break-all">'
                    f'<a href="{esc(u)}" style="color:{c["link"]};text-decoration:none;font-weight:600">{esc(host)}{path_html}</a></div>'
                )
            sources = (f'<p style="{label_style};margin-top:24px">{esc(count(text["sources"], len(trend["source_urls"])))}</p>'
                       f'<div data-role="sources">{"".join(items)}</div>')
        blocks.append(
            f'<tr><td data-topic="{i}" style="padding:40px 0;border-bottom:1px solid {c["border"]}">'
            f'<table {table}><tr>'
            f'<td width="28" valign="top" style="padding:0 12px 0 0">'
            f'<span style="display:inline-block;width:28px;border-radius:6px;'
            f'background:{c["primary"]};color:{c["primary_foreground"]};font-size:14px;line-height:28px;'
            f'font-weight:600;text-align:center">{i}</span></td>'
            f'<td valign="top"><h2 style="margin:0;font-size:20px;line-height:1.5;font-weight:600">'
            f'<a href="{esc(topic["url"])}" style="color:{c["foreground"]};text-decoration:none">{esc(trend["title"])}</a></h2></td>'
            f'</tr></table>'
            f'<p data-role="summary" style="margin:16px 0 0;font-size:16px;line-height:1.8;color:{c["foreground"]}">{esc(trend["summary"])}</p>'
            f'<table {table} style="margin:24px 0 0"><tr><td data-role="take" style="padding:16px 20px;background:{c["muted"]};'
            f'border-left:4px solid {c["take_rule"]};border-radius:0 6px 6px 0">'
            f'<p style="margin:0 0 4px;font-size:14px;line-height:1.5;font-weight:600;color:{c["foreground"]}">{esc(text["take"])}</p>'
            f'<p style="margin:0;font-size:16px;line-height:1.8;color:{c["foreground"]}">{esc(trend["take"])}</p></td></tr></table>'
            f'<p style="{label_style};margin-top:24px">{esc(count(text["key_posts"], len(topic["tweets"])))}</p>'
            f'<div data-role="posts">{posts}</div>'
            f"{sources}</td></tr>"
        )

    web_link = ""
    if site_url:
        shown = site_url.split("://", 1)[-1]
        web_link = (f'<p style="margin:4px 0 0">{esc(text["web_link"])}: '
                    f'<a href="{esc(site_url)}" style="color:{c["link"]};text-decoration:none">{esc(shown)}</a></p>')
    preheader = " / ".join(t["trend"]["title"] for t in topics)
    body_html = (
        f'<!DOCTYPE html><html lang="{LANGUAGE}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light">'
        f"<title>{esc(subject)}</title></head>"
        f'<body style="margin:0;padding:0;background:{c["background"]};-webkit-text-size-adjust:100%">'
        f'<div style="display:none;max-height:0;overflow:hidden">{esc(preheader)}</div>'
        f'<table {table} style="background:{c["background"]}"><tr><td align="center" style="padding:0 16px">'
        f'<table {table} data-role="issue" style="max-width:640px;font-family:{MAIL_FONT};color:{c["foreground"]}">'
        f'<tr><td style="padding:32px 0 24px;border-bottom:1px solid {c["border"]}">'
        f'<p data-role="sent-at" style="margin:0 0 4px;font-size:14px;line-height:1.5;color:{c["muted_foreground"]}">{sent_at}</p>'
        f'<h1 style="margin:0;font-size:24px;line-height:1.4;font-weight:600;color:{c["foreground"]}">{esc(text["title"])}</h1>'
        f'<p data-role="stats" style="margin:8px 0 0;font-size:14px;line-height:1.7;color:{c["muted_foreground"]}">{esc(stats_line)}</p>'
        f"</td></tr>"
        f'<tr><td data-role="toc" style="padding:24px 0 16px;border-bottom:1px solid {c["border"]}">'
        f'<p style="{label_style}">{esc(text["toc"])}</p><table {table}>{toc_rows}</table></td></tr>'
        + "".join(blocks)
        + f'<tr><td data-role="footer" style="padding:24px 0 32px;font-size:14px;line-height:1.7;color:{c["muted_foreground"]}">'
        f'<p style="margin:0">{esc(text["mail_footer"])}</p>{web_link}</td></tr>'
        "</table></td></tr></table></body></html>"
    )
    return subject, "\n".join(text_parts), body_html


NON_BMP_RE = re.compile("[\\U00010000-\\U0010FFFF]")


def non_bmp_to_refs(body_html: str) -> str:
    return NON_BMP_RE.sub(lambda m: f"&#x{ord(m[0]):X};", body_html)


def non_bmp_to_box(plain: str) -> str:
    return NON_BMP_RE.sub("\u25a1", plain)


def _send_email_once(mail_cfg: dict, to: str, subject: str, body_text: str, body_html: str) -> str:
    """メール送信 API に POST する。成功は {"ok": true, ...}。JSON でない応答や ok が真でない応答は失敗にする。

    API は to に1件のアドレスしか受け付けない（mail-api/src/Code.js の validateMail_）。
    API の先の GmailApp は BMP 外の文字を U+FFFD の並びにするので、ここで除いてから送る（issue #15）。
    https://developers.google.com/apps-script/samples/automations/mail-merge
    """
    payload = {"token": read_secret("mail_token"), "to": to, "subject": non_bmp_to_box(subject),
               "html": non_bmp_to_refs(body_html), "text": non_bmp_to_box(body_text)}
    if mail_cfg.get("name"):
        payload["name"] = non_bmp_to_box(mail_cfg["name"])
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


class FileMailPending:
    """未送信メールの控えを data/pending_mail/ のファイルに置く。名前はファイル名。"""

    def entries(self):
        for path in sorted(PENDING_DIR.glob("*.json")) if PENDING_DIR.exists() else []:
            yield path.name, (lambda path=path: json.loads(path.read_text()))

    def save(self, name: str, pending: dict) -> None:
        write_pending_email(PENDING_DIR / name, pending)

    def drop(self, name: str) -> None:
        (PENDING_DIR / name).unlink()


def resend_pending_emails(mail_cfg: dict, store=None) -> None:
    """届いた宛先を1件ごとに pending から外すのは、途中で止まったときに同じ宛先へ二重に送らないため。

    失敗した宛先をこの回の後ろのファイルで送らないのは、宛先ごとに古い順を守るため。
    """
    store = store or FileMailPending()
    failed: set[str] = set()
    for name, load in store.entries():
        try:
            pending = load()
            remaining = list(pending_recipients(pending, mail_cfg))
        except Exception as e:
            log(f"未送信メール再送に失敗（残す）: {name}: {one_line(str(e), 200)}")
            return
        for to in [to for to in remaining if to not in failed]:
            try:
                result = send_email(pending.get("mail_cfg") or mail_cfg, to,
                                    pending["subject"], pending["body_text"], pending["body_html"])
            except Exception as e:
                failed.add(to)
                log(f"未送信メール再送に失敗（残す）: {name} {to}: {one_line(str(e), 200)}")
                continue
            remaining.remove(to)
            if remaining:
                store.save(name, {**pending, "to": remaining})
            else:
                store.drop(name)
            log(f"未送信メール再送: {name} {to} {result}")


# --- Web 版 ---


def issue_post(tid: str, row: sqlite3.Row) -> dict:
    post = {"author": row["author"], "url": f"https://x.com/{row['author']}/status/{tid}",
            "text": one_line(row["text"], 280)}
    images = stored_images(row["images"])
    if images:
        post["images"] = images
    return post


def build_issue(trends: list[dict], rows: dict[str, sqlite3.Row], stats_line: str, now: datetime) -> dict:
    """Web 版の受け取り API に送る号。

    id は timezone の設定にかかわらず JST で作る。メールから取り出した過去の号と同じ id にそろえるため。
    """
    sent_at = now.replace(second=0, microsecond=0)
    topics = []
    for trend in trends:
        posts = [issue_post(tid, rows[tid]) for tid in trend["tweet_ids"]]
        topics.append({"title": trend["title"], "url": posts[0]["url"], "summary": trend["summary"],
                       "take": trend["take"], "posts": posts, "sources": trend["source_urls"],
                       "keywords": clean_keywords(trend.get("keywords", []))})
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


class WebError(ApiError):
    pass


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
    dropped = data.get("keywords_dropped")
    if isinstance(dropped, int) and not isinstance(dropped, bool) and dropped >= 1:
        log(f"Web版が取り決めに合わない keywords を {dropped}語 捨てて載せた: {issue.get('id')}")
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


class FileWebPending:
    """未送信の号の控えを data/pending_web/ のファイルに置く。名前はファイル名。"""

    def entries(self):
        for path in sorted(PENDING_WEB_DIR.glob("*.json")) if PENDING_WEB_DIR.exists() else []:
            yield path.name, (lambda path=path: json.loads(path.read_text()))

    def reject(self, name: str, reason: str) -> None:
        set_aside_pending_issue(PENDING_WEB_DIR / name, reason)

    def drop(self, name: str) -> None:
        (PENDING_WEB_DIR / name).unlink()


def resend_pending_issues(web_cfg: dict, store=None) -> None:
    """未送信の号を古い順に再送し、成功したら消す。

    号の中身のせいで通らないもの（400、413、読めないファイル）は退避して次へ進み、それ以外の失敗で止めて残す。
    """
    store = store or FileWebPending()
    entries = list(store.entries())
    if not entries:
        return
    token = read_secret("web_token")
    for name, load in entries:
        try:
            issue = load()
        except ValueError as e:
            store.reject(name, str(e))
            continue
        try:
            send_issue(web_cfg["endpoint"], token, issue)
        except WebError as e:
            if e.status in REJECTED_STATUSES:
                store.reject(name, str(e))
                continue
            log(f"未送信の号の再送に失敗（残す）: {name}: {one_line(str(e), 200)}")
            return
        store.drop(name)
        log(f"未送信の号を再送した: {name}")


# --- 状態の受け口（web/STATE_API.md、#16 のつなぎ目の C） ---


class StateError(ApiError):
    pass


STATE_ATTEMPTS = 3
STATE_RETRY_BASE_SEC = 5.0
# 1回の POST /collects に入れる投稿の数と本文の大きさ。受け口は200件と1,000,000バイトを超えると断る。
STATE_PUSH_MAX_ROWS = 200
STATE_PUSH_MAX_BYTES = 900_000
STATE_PUSH_MAX_RUNS = 50
STATE_WRITE_BATCH = 200
STATE_LOOKBACK_MAX_HOURS = 168
STATE_INPUT_MAX_TWEETS = 3000
STATE_REASON_MAX = 2000
DEFAULT_STATE_SOURCE = "collect"
DEFAULT_STALE_HOURS = 3
# 送信の回の定刻（timezone の時刻）。observation の Hook の時刻とそろえる。
DEFAULT_SEND_TIMES = ("10:00", "20:00")
STATE_TWEET_KEYS = (
    "id", "author", "author_name", "text", "quoted_text", "lang", "created_at", "likes", "retweets", "views",
    "urls", "images", "fetched_at", "p_tech", "p_worth", "importance", "classified_at",
)


def send_slot_start(now: datetime, send_times) -> datetime:
    """now 以前でいちばん近い定刻を返す。受け口はこの時刻より後の送信の回があれば、重ねて起きた回として断る。"""
    local = now.astimezone(TZ)
    slots = [
        local.replace(hour=int(value[:2]), minute=int(value[3:]), second=0, microsecond=0) - timedelta(days=days)
        for value in send_times
        for days in (0, 1)
    ]
    return max(slot for slot in slots if slot <= local)


def parse_json(raw: str):
    try:
        return json.loads(raw)
    except ValueError:
        return None


def state_request(endpoint: str, token: str, method: str, path: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "x-tl-digest", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(endpoint.rstrip("/") + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            status, raw = res.status, res.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        raise StateError(f"状態の受け口が HTTP {e.code}: {one_line(raw, 200)}", e.code, parse_json(raw)) from None
    except OSError as e:
        raise StateError(f"状態の受け口に接続できない: {getattr(e, 'reason', e)}", None) from None
    result = parse_json(raw)
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise StateError(f"状態の受け口が HTTP {status} で ok を返さなかった: {one_line(raw, 200)}", status, result)
    return result


class StateApi:
    def __init__(self, cfg: dict):
        state = cfg["state"]
        self.endpoint = state["endpoint"]
        self.source = state.get("source") or DEFAULT_STATE_SOURCE
        self.token = read_secret("state_token")

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        """一時的なエラーだけ、間隔を倍にしながら STATE_ATTEMPTS 回まで試す。"""
        for i in range(STATE_ATTEMPTS):
            try:
                return state_request(self.endpoint, self.token, method, path, body)
            except StateError as e:
                if not e.transient or i == STATE_ATTEMPTS - 1:
                    raise
                delay = STATE_RETRY_BASE_SEC * 2**i
                log(f"状態の受け口のリトライ {i + 1}/{STATE_ATTEMPTS - 1}（{delay:g} 秒後）: {one_line(str(e), 120)}")
                time.sleep(delay)
        raise AssertionError("unreachable")


def parse_errors(text: str | None) -> list[dict]:
    """runs.error（format_errors の形）を、受け口の errors の形に戻す。"""
    if not text:
        return []
    stages = "|".join(re.escape(stage.value) for stage in Stage)
    out = []
    for part in re.split(f"; (?=(?:{stages}): )", text):
        match = re.match(f"({stages}): (.*)", part, re.S)
        stage, reason = (match.group(1), match.group(2)) if match else ("", part)
        out.append({"stage": stage, "reason": reason[:STATE_REASON_MAX]})
    return out


def state_tweet(row) -> dict:
    out = {key: row[key] for key in STATE_TWEET_KEYS}
    out["urls"] = json.loads(row["urls"]) if row["urls"] else []
    out["images"] = stored_images(row["images"])
    return out


def state_collect(run, source: str) -> dict:
    return {
        "source": source, "local_run_id": run["id"], "started_at": run["started_at"],
        "finished_at": run["finished_at"], "status": run["status"], "fetched": run["fetched"] or 0,
        "inserted": run["inserted"] or 0, "classified": run["classified"] or 0, "errors": parse_errors(run["error"]),
    }


def ensure_push_columns(db: sqlite3.Connection) -> None:
    """送り出した印の列を、受け口を使い始めた DB にだけ足す。[state] の無い DB は今の形のまま残す。"""
    for table in ("tweets", "runs"):
        if "pushed_at" not in {r[1] for r in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN pushed_at TEXT")
    db.commit()


def json_size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode())


def push_batches(tweets: list[dict], collect: dict | None) -> list[dict]:
    """投稿を STATE_PUSH_MAX_ROWS 件と STATE_PUSH_MAX_BYTES バイトで束に分け、collect は最後の要求に付ける。"""
    batches, current, used = [], [], 16
    for tweet in tweets:
        size = json_size(tweet) + 2
        if current and (len(current) == STATE_PUSH_MAX_ROWS or used + size > STATE_PUSH_MAX_BYTES):
            batches.append({"tweets": current})
            current, used = [], 16
        current.append(tweet)
        used += size
    if collect is None:
        if current:
            batches.append({"tweets": current})
    elif current and used + json_size(collect) + 16 <= STATE_PUSH_MAX_BYTES:
        batches.append({"tweets": current, "collect": collect})
    else:
        if current:
            batches.append({"tweets": current})
        batches.append({"collect": collect})
    return batches


def push_to_state(db: sqlite3.Connection, cfg: dict, run_id: int | None, unjudged: bool) -> None:
    """取得の回の終わりに、まだ受け口に送っていない投稿と取得の回の結果を送る（C1）。

    run_id が None の回は取得をしていないので、残っている分だけを送る。
    判定前の投稿は、unjudged（--no-classify の回で、判定を送信の回に任せるとき）でなければ送らない。
    判定できた後の回が送るので、受け口に入る時刻はその時になり、次の送信の回の候補になる。
    送れなくても取得の回の終了コードは変えない。次の取得の回が送り直す。送る範囲は lookback_hours 以内に限る。
    それより古い行は送信の回の候補にならず、[state] を足した直後に過去の行を全部送らないため。
    """
    try:
        api = StateApi(cfg)
        ensure_push_columns(db)
        since = lookback_since(cfg["summary"])
        earlier = db.execute(
            """SELECT * FROM runs WHERE status IN ('collected', 'collect_failed') AND pushed_at IS NULL
               AND id < COALESCE(?, id + 1) AND started_at >= ? ORDER BY id LIMIT ?""",
            (run_id, since, STATE_PUSH_MAX_RUNS),
        ).fetchall()
        for run in earlier:
            try:
                api.call("POST", "/collects", {"collect": state_collect(run, api.source)})
            except StateError as e:
                if e.status not in (400, 413):
                    raise
                log(f"受け口が取得の回 {run['id']} を受け取らなかった。送り直さない: {one_line(str(e), 200)} "
                    f"{json.dumps((e.data or {}).get('problems'), ensure_ascii=False)[:500]}")
            db.execute("UPDATE runs SET pushed_at = ? WHERE id = ?", (now_iso(), run["id"]))
            db.commit()
        rows = db.execute(
            """SELECT * FROM tweets WHERE pushed_at IS NULL AND digest_run IS NULL AND fetched_at >= ?
                 AND (classified_at IS NOT NULL OR ?)
               ORDER BY fetched_at, id""",
            (since, unjudged),
        ).fetchall()
        collect = None
        if run_id is not None:
            collect = state_collect(db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone(), api.source)
        inserted = 0
        for batch in push_batches([state_tweet(r) for r in rows], collect):
            result = api.call("POST", "/collects", batch)
            pushed_at = now_iso()
            db.executemany("UPDATE tweets SET pushed_at = ? WHERE id = ?",
                           [(pushed_at, t["id"]) for t in batch.get("tweets", [])])
            if "collect" in batch:
                db.execute("UPDATE runs SET pushed_at = ? WHERE id = ?", (pushed_at, run_id))
            db.commit()
            inserted += result.get("tweets_inserted", 0)
        log(f"受け口に送った: 投稿 {len(rows)}件（新しく入ったのは {inserted}件）、取得の回 {len(earlier) + (collect is not None)}件")
    except Exception as e:
        traceback.print_exc()
        log(f"受け口に送れなかった。次の取得の回が送り直す: {one_line(str(e), 200)}")


def write_baseline(cfg: dict) -> None:
    """切り替えのとき、手元の最後の送信の回を受け口の基準の送信の回にする（C3 の baseline）。

    受け口にたまった未送信の行は全部その回で送った扱いになり、手元が送った分を受け口の側が送り直さない。
    """
    db = open_db()
    row = db.execute(
        "SELECT started_at FROM runs WHERE status IN ('posted', 'skipped') ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        sys.exit("手元の runs に送信の回が無いので、基準の送信の回を書けない")
    result = StateApi(cfg).call("POST", "/sends", {"baseline": True, "started_at": row["started_at"]})
    log(f"受け口に基準の送信の回を書いた: send_id={result['send_id']}（手元の {row['started_at']} に始まった回）")


def rollback_from_state(cfg: dict) -> None:
    """受け口を使う送信の回から、手元の送信の回へ戻す（#16 の論点9）。送信の回の Hook を止めた後に1回動かす。

    lookback_hours 以内に受け口へ送った行のうち、受け口でもう未送信でない行は、受け口の側が送った行である。
    その行に送った印を付け、受け口の判定の値と未送信の控えを手元に写し、集計の境目にする skipped の回を足す。
    """
    db = open_db()
    ensure_push_columns(db)
    api = StateApi(cfg)
    lookback = min(max(int(cfg["summary"]["lookback_hours"]), 1), STATE_LOOKBACK_MAX_HOURS)
    data = api.call("GET", f"/send-input?lookback_hours={lookback}")
    unsent = {t["id"]: t for t in data.get("tweets", [])}
    since = (datetime.now(timezone.utc) - timedelta(hours=lookback)).isoformat(timespec="seconds")
    stamp = now_iso()
    run_id = db.execute(
        "INSERT INTO runs (started_at, finished_at, status, error) VALUES (?, ?, 'skipped', ?)",
        (stamp, stamp, "受け口からの戻し"),
    ).lastrowid
    sent = [r["id"] for r in db.execute(
        "SELECT id FROM tweets WHERE pushed_at IS NOT NULL AND digest_run IS NULL AND fetched_at >= ?", (since,)
    ) if r["id"] not in unsent]
    db.executemany("UPDATE tweets SET digest_run = ? WHERE id = ?", [(run_id, tid) for tid in sent])
    copied = db.executemany(
        """UPDATE tweets SET p_tech = ?, p_worth = ?, importance = ?, classified_at = ?
           WHERE id = ? AND classified_at IS NULL""",
        [(t["p_tech"], t["p_worth"], t["importance"], t["classified_at"], t["id"])
         for t in unsent.values() if t.get("classified_at")],
    ).rowcount
    db.commit()
    for item in data.get("pending", []):
        if item["kind"] == "mail":
            PENDING_DIR.mkdir(parents=True, exist_ok=True)
            write_pending_email(PENDING_DIR / f"{item['key']}.json", item["body"])
        else:
            PENDING_WEB_DIR.mkdir(parents=True, exist_ok=True)
            (PENDING_WEB_DIR / f"{item['key']}.json").write_text(json.dumps(item["body"], ensure_ascii=False))
        api.call("DELETE", f"/pending/{item['kind']}/{item['key']}")
    log(f"受け口から戻した: 受け口の側が送った {len(sent)}件に印を付け、判定の値を {copied}件写し、"
        f"未送信の控えを {len(data.get('pending', []))}件 data/ に移した（境目の回 {run_id}）")


def show_time(value: str) -> str:
    return f"{datetime.fromisoformat(value).astimezone(TZ):%m/%d %H:%M}"


class RemoteState:
    """--state remote の送信の回。受け口から読んだ行を一時の sqlite に入れ、いまの選び出しと送信のコードを通す。

    送った扱い（C4）は Discord に送る直前に受け口へ書く。Discord が受け取った後は、受け口の行を未送信に戻さない。
    """

    def __init__(self, cfg: dict, dry_run: bool):
        self.cfg = cfg
        self.dry_run = dry_run
        self.api = StateApi(cfg)
        self.send_id: int | None = None
        self.posted = False
        self.notices: list[str] = []
        self.skipped_notice: str | None = None
        self.input: dict = {}

    def begin(self) -> bool:
        """送信の回を受け口に作り（C3）、入力を読む（C2）。受け口が recent_send で断った回なら False を返す。

        断った相手がこの定刻の送信の回なら、二重に起きただけである。前の定刻の回なら、この定刻の分は出ないので
        skipped_notice に知らせの文を入れる。
        """
        if not self.dry_run:
            started_at = now_iso()
            slot = send_slot_start(datetime.fromisoformat(started_at),
                                   self.cfg["state"].get("send_times", DEFAULT_SEND_TIMES))
            body = {"started_at": started_at,
                    "slot_started_at": slot.astimezone(timezone.utc).isoformat(timespec="seconds")}
            try:
                result = self.api.call("POST", "/sends", body)
            except StateError as e:
                if e.status == 409 and isinstance(e.data, dict) and e.data.get("error") == "recent_send":
                    send = e.data.get("send") or {}
                    log(f"受け口が送信の回を断った（前の回は id {send.get('id')}、{send.get('status')}、"
                        f"{send.get('started_at')} に開始）ので、この回は何もせずに終える")
                    other = send.get("started_at")
                    if send.get("status") != "running" and other and datetime.fromisoformat(other) < slot:
                        self.skipped_notice = tr("not_sent_recent", time=show_time(other))
                    return False
                raise
            self.send_id = result["send_id"]
            for send in result.get("abandoned", []):
                log(f"受け口が前の送信の回を打ち切った: id {send['id']}（{send['started_at']} に開始）")
                self.notices.append(tr("abandoned", time=show_time(send["started_at"])))
        lookback = min(max(int(self.cfg["summary"]["lookback_hours"]), 1), STATE_LOOKBACK_MAX_HOURS)
        self.input = self.api.call("GET", f"/send-input?lookback_hours={lookback}")
        return True

    def keep_new_tweets(self) -> None:
        """前の送信の回より後に受け口に入った行だけを残す。古い投稿で号を埋めないため。"""
        tweets = self.input.get("tweets", [])
        if "previous_send_started_at" not in self.input or any("received_at" not in t for t in tweets):
            log("受け口が previous_send_started_at を返さないので、未送信の投稿を全部候補にする（古い受け口）")
            return
        boundary = self.input["previous_send_started_at"]
        if boundary is None:
            return
        since = datetime.fromisoformat(boundary)
        self.input["tweets"] = [t for t in tweets if datetime.fromisoformat(t["received_at"]) > since]

    def has_only_old_posts(self, passed: list[sqlite3.Row]) -> bool:
        """判定を通った投稿が、全部前の送信の回より前に取ったものなら真。遅れて判定できた投稿だけでは号を作らないため。"""
        boundary = self.input.get("previous_send_started_at")
        if boundary is None or not passed:
            return False
        since = datetime.fromisoformat(boundary)
        return all(datetime.fromisoformat(r["fetched_at"]) <= since for r in passed)

    def load(self, db: sqlite3.Connection) -> None:
        received = len(self.input.get("tweets", []))
        self.keep_new_tweets()
        tweets = self.input.get("tweets", [])
        collects = self.input.get("collects", [])
        db.executemany(
            f"""INSERT OR IGNORE INTO tweets ({", ".join(STATE_TWEET_KEYS)})
                VALUES ({", ".join(":" + k for k in STATE_TWEET_KEYS)})""",
            [{**t, "urls": json.dumps(t.get("urls") or [], ensure_ascii=False),
              "images": json.dumps(t["images"]) if t.get("images") else None} for t in tweets],
        )
        for c in collects:
            error = format_errors([(e.get("stage", ""), e.get("reason", "")) for e in c.get("errors", [])])
            db.execute(
                """INSERT INTO runs (started_at, finished_at, status, fetched, inserted, classified, error)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (c["started_at"], c["finished_at"], c["status"], c["fetched"], c["inserted"], c["classified"],
                 error or None),
            )
        db.commit()
        log(f"受け口から読んだ: 投稿 {received}件（今回の候補にする範囲は {len(tweets)}件）、取得の回 {len(collects)}件、"
            f"未送信の控え {len(self.input.get('pending', []))}件")
        if received >= STATE_INPUT_MAX_TWEETS:
            log(f"受け口が返す投稿の上限（{STATE_INPUT_MAX_TWEETS}件）に届いた。これより古い行は今回の候補にならない")

    def collect_errors(self) -> list[tuple[str, str]]:
        """取得の回の結果から、Discord のヘッダに出す取得の失敗を作る（#16 の論点11）。

        最後の取得の回が判定できずに残した投稿があれば、その数を notices に足す。
        """
        errors: list[tuple[str, str]] = []
        collects = self.input.get("collects", [])
        latest = collects[-1].get("errors", []) if collects else []
        for e in latest:
            if e.get("stage") == Stage.UNJUDGED:
                self.notices.append(tr("unjudged", count=e.get("reason", "")))
        if collects and collects[-1]["status"] == "collect_failed":
            failed = [e for e in latest if e.get("stage") != Stage.UNJUDGED]
            for e in failed or [{"stage": Stage.FETCH, "reason": ""}]:
                try:
                    stage = Stage(e.get("stage"))
                except ValueError:
                    stage = e.get("stage") or Stage.FETCH
                errors.append((stage, e.get("reason", "")))
        last = self.input.get("last_collected_at")
        stale_hours = self.cfg["state"].get("stale_hours", DEFAULT_STALE_HOURS)
        if last is None:
            errors.append((Stage.FETCH, tr("no_fetch")))
        elif datetime.fromisoformat(last) < datetime.now(timezone.utc) - timedelta(hours=stale_hours):
            errors.append((Stage.FETCH, tr("last_fetch", time=show_time(last))))
        return errors

    def cf_ai_token(self) -> str | None:
        """判定は取得の台が行うので、送信の台に Workers AI のトークンは無くてよい。"""
        try:
            return read_secret("cf_ai_token")
        except Exception:
            return None

    def classify(self, db: sqlite3.Connection, clef_cfg: dict) -> tuple[int, int]:
        """トークンがあれば、判定前の行を REST で判定し、判定の値を選び出しの前に受け口へ書き戻す（C6）。

        判定前の行が受け口に入るのは、取得の回を --no-classify で動かしたときである。
        """
        before = [r["id"] for r in db.execute("SELECT id FROM tweets WHERE classified_at IS NULL")]
        if not before:
            return 0, 0
        token = self.cf_ai_token()
        if token is None:
            log(f"Workers AI のトークンが無いので、判定前の {len(before)} 件は判定しない。"
                "取得の回が --no-classify のままでないかを確かめる")
            self.notices.append(tr("unjudged_received", count=len(before)))
            return 0, 0
        try:
            done, failed = classify(db, clef_cfg, rest_clef_runner(clef_cfg, token),
                                    retry_note="この回が号を出すか正常に終わると、次の回の候補にならない")
            if failed:
                self.notices.append(tr("classify_failed", count=failed))
            return done, failed
        finally:
            if not self.dry_run:
                self.write_back(db, before)

    def write_back(self, db: sqlite3.Connection, ids: list[str]) -> None:
        wanted = set(ids)
        rows = [
            {k: r[k] for k in ("id", "p_tech", "p_worth", "importance", "classified_at")}
            for r in db.execute("SELECT * FROM tweets WHERE classified_at IS NOT NULL")
            if r["id"] in wanted
        ]
        try:
            updated = 0
            for i in range(0, len(rows), STATE_WRITE_BATCH):
                updated += self.api.call("PATCH", "/tweets", {"classified": rows[i:i + STATE_WRITE_BATCH]})["updated"]
            log(f"判定の値を受け口に書き戻した: {updated}件")
        except Exception as e:
            traceback.print_exc()
            log(f"判定の値を受け口に書き戻せなかった: {one_line(str(e), 200)}")

    def compare_clef(self, clef_cfg: dict) -> None:
        """--dry-run で、受け口の判定済みの3件を REST で判定し直し、値と時間を比べる（#16 の段1）。"""
        token = self.cf_ai_token()
        if token is None:
            return
        rows = [t for t in self.input.get("tweets", []) if t.get("classified_at")][:3]
        if not rows:
            log("Clef の比べ: 受け口に判定済みの行が無い")
            return
        try:
            runner = rest_clef_runner(clef_cfg, token)
        except Exception as e:
            log(f"Clef の比べ: 始められなかった: {one_line(str(e), 200)}")
            return
        for t in rows:
            started = time.monotonic()
            try:
                answers = runner(clef_cfg, {**t, "urls": json.dumps(t.get("urls") or [])})
            except Exception as e:
                log(f"Clef の比べ: {t['id']} は失敗した: {one_line(str(e), 200)}")
                continue
            new = (answers.get("is_tech", {}).get("noul"), answers.get("worth", {}).get("noul"),
                   answers.get("importance", {}).get("score"))
            log(f"Clef の比べ（受け口の値 → REST の値）: {t['id']} p_tech {t['p_tech']}→{new[0]} "
                f"p_worth {t['p_worth']}→{new[1]} importance {t['importance']}→{new[2]}"
                f"（{time.monotonic() - started:.1f} 秒）")

    def consume(self, passed: list) -> None:
        if self.send_id is None:
            return
        ids = [r["id"] for r in passed]
        for i in range(0, len(ids), STATE_WRITE_BATCH):
            self.api.call("PATCH", f"/sends/{self.send_id}", {"consume": ids[i:i + STATE_WRITE_BATCH]})

    def finish(self, status: str, stats: dict, error: str | None, message_ids: list[str] | None,
               stats_line: str | None) -> None:
        """送信の回の結果を受け口に書く（C4）。書けなくても回は止めない。60分後に受け口が打ち切る。"""
        if self.send_id is None or status == "dry_run":
            return
        if self.posted and status == "failed":
            status = "posted"
        body = {"status": status, "finished_at": now_iso(), "passed": stats["passed"], "trends": stats["trends"],
                "discord_message_ids": message_ids or [], "stats": stats_line, "error": error}
        try:
            self.api.call("PATCH", f"/sends/{self.send_id}", body)
        except Exception as e:
            traceback.print_exc()
            log(f"受け口に送信の回の結果を書けなかった（{status}）: {one_line(str(e), 200)}")

    def pending(self, kind: str) -> list[tuple[str, dict]]:
        return [(p["key"], p["body"]) for p in self.input.get("pending", []) if p["kind"] == kind]

    def put_pending(self, kind: str, key: str, body: dict, rejected: str | None = None) -> None:
        self.api.call("PUT", f"/pending/{kind}/{key}", {"body": body, "rejected": rejected})

    def delete_pending(self, kind: str, key: str) -> None:
        self.api.call("DELETE", f"/pending/{kind}/{key}")

    def save_pending_email(self, mail_cfg: dict, email: tuple[str, str, str], recipients: list[str]) -> str:
        key = f"{datetime.now(JST):%Y%m%d-%H%M%S}"
        self.put_pending("mail", key, {"subject": email[0], "body_text": email[1], "body_html": email[2],
                                       "mail_cfg": mail_cfg, "to": recipients})
        return key

    def save_pending_issue(self, issue: dict) -> str:
        self.put_pending("web", issue["id"], issue)
        return issue["id"]


class StateMailPending:
    def __init__(self, remote: RemoteState):
        self.remote = remote

    def entries(self):
        for key, body in self.remote.pending("mail"):
            yield key, (lambda body=body: body)

    def save(self, name: str, pending: dict) -> None:
        self.remote.put_pending("mail", name, pending)

    def drop(self, name: str) -> None:
        self.remote.delete_pending("mail", name)


class StateWebPending:
    def __init__(self, remote: RemoteState):
        self.remote = remote
        self.bodies = dict(remote.pending("web"))

    def entries(self):
        for key, body in self.bodies.items():
            yield key, (lambda body=body: body)

    def reject(self, name: str, reason: str) -> None:
        self.remote.put_pending("web", name, self.bodies[name], rejected=reason)
        log(f"Web版が受け付けない号を退避した（再送しない）: {name}: {one_line(reason, 200)}")

    def drop(self, name: str) -> None:
        self.remote.delete_pending("web", name)


def open_memory_db() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


# --- main ---


def fetch_and_classify(
    db: sqlite3.Connection, cfg: dict, args: argparse.Namespace, stats: dict, remote: "RemoteState | None" = None
) -> list[tuple[Stage, str]]:
    """TL を取得して Clef で判定する。失敗した段を（段の名前, 理由）の一覧で返す。

    取得に失敗しても判定は行う。前の回に判定できなかった投稿が残っていることがあるため。
    受け口を使う送信の回（remote）は取得をせず、受け口から読んだ判定前の行だけを判定する。
    """
    errors = []
    judges_for_state = args.collect and not args.no_classify and "state" in cfg
    if judges_for_state:
        ensure_push_columns(db)
        since = lookback_since(cfg["summary"])
        unjudged_query = """SELECT id FROM tweets WHERE classified_at IS NULL AND digest_run IS NULL
                            AND pushed_at IS NULL AND fetched_at >= ?"""
        failed_before = frozenset(r["id"] for r in db.execute(unjudged_query, (since,)))
    if not args.no_fetch and remote is None:
        try:
            pages = args.pages or cfg["fetch"]["pages"]
            rows = asyncio.run(fetch_timeline_within(cfg["fetch"], pages, FETCH_TIMEOUT_SEC))
            stats["fetched"] = len(rows)
            stats["inserted"] = insert_tweets(db, rows)
            log(f"TL取得: {stats['fetched']}件（新規 {stats['inserted']}件）")
        except Exception as e:
            traceback.print_exc()
            errors.append((Stage.FETCH, str(e) or type(e).__name__))
    if args.no_classify:
        return errors
    try:
        if remote:
            stats["classified"], _ = remote.classify(db, cfg["clef"])
        elif judges_for_state:
            note = f"次の取得の回で判定し直す（取得から{cfg['summary']['lookback_hours']}時間まで）"
            stats["classified"], _ = classify(
                db, cfg["clef"], since=since, failed_before=failed_before, retry_note=note)
        else:
            stats["classified"], _ = classify(db, cfg["clef"])
        log(f"Clef判定: {stats['classified']}件")
    except Exception as e:
        traceback.print_exc()
        errors.append((Stage.CLASSIFY, str(e) or type(e).__name__))
    if judges_for_state:
        stats["unjudged"] = len(db.execute(unjudged_query, (since,)).fetchall())
    return errors


def format_errors(errors: list[tuple[Stage, str]]) -> str:
    """runs.error に残す形。"""
    return "; ".join(f"{stage}: {reason}" for stage, reason in errors)


def describe_errors(errors: list[tuple[Stage, str]]) -> str:
    """Discord の1行の警告に書く形。"""
    return " / ".join(tr("stage_failed", stage=stage_label(stage), reason=one_line(reason, 200)) for stage, reason in errors)


def warning_line(errors: list[tuple[Stage, str]], notices: list[str]) -> str:
    return " / ".join(([describe_errors(errors)] if errors else []) + notices)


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
    parser.add_argument("--no-classify", action="store_true",
                        help="--collect で判定をしない。判定は Workers AI のトークンを持つ --state remote の回が行う")
    parser.add_argument("--min-interval", type=int, metavar="MIN",
                        help="--collect で、最後に取得できてから MIN 分たつまで取得しない。9:45〜10:00 と 19:45〜20:00 の"
                             "最初の取得は飛ばさない")
    parser.add_argument("--wait-network", type=int, metavar="SEC",
                        help="--collect で、取得の前にネットにつながるまで最大 SEC 秒待つ")
    parser.add_argument("--state", choices=("local", "remote"), default="local",
                        help="remote: 取得をせず、[state] の受け口から行を読んで要約と送信をする")
    parser.add_argument("--state-baseline", action="store_true",
                        help="切り替えのとき、手元の最後の送信の回を受け口の基準の送信の回として書く")
    parser.add_argument("--state-rollback", action="store_true",
                        help="戻すとき、受け口の側が送った行に手元で印を付け、判定の値と未送信の控えを手元に写す")
    args = parser.parse_args()
    if args.collect and (args.dry_run or args.no_summary or args.email_preview or args.issue_preview):
        parser.error("--collect は --dry-run、--no-summary、--email-preview、--issue-preview と一緒に使えない")
    if args.no_classify and not args.collect:
        parser.error("--no-classify は --collect と一緒に使う")
    if (args.min_interval is not None or args.wait_network is not None) and not args.collect:
        parser.error("--min-interval と --wait-network は --collect と一緒に使う")
    if args.state == "remote" and (args.collect or args.no_summary):
        parser.error("--state remote は --collect、--no-summary と一緒に使えない")
    one_shot = args.state_baseline or args.state_rollback
    if one_shot and (args.collect or args.dry_run or args.no_summary or args.state == "remote"
                     or (args.state_baseline and args.state_rollback)):
        parser.error("--state-baseline と --state-rollback はほかの回の引数と一緒に使えない")

    cfg = load_config()
    apply_settings(cfg)
    if (args.state == "remote" or one_shot) and "state" not in cfg:
        sys.exit("config.toml に [state] が無い。--state remote、--state-baseline、--state-rollback は状態の受け口を使う")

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
        if args.state_baseline:
            write_baseline(cfg)
            return
        if args.state_rollback:
            rollback_from_state(cfg)
            return
        kind = "取得だけの回" if args.collect else "判定までの回" if args.no_summary else "送信の回"
        if args.state == "remote":
            kind += "（受け口）"
        log(f"{kind}を始める" + ("（--dry-run）" if args.dry_run else ""))
        run(args, cfg, warn)


def begin_remote(args: argparse.Namespace, cfg: dict, warn) -> "RemoteState | None":
    """受け口に送信の回を作って入力を読む。重ねて起きた回なら None を返す。受け口に届かなければ失敗で終える。"""
    remote = None
    try:
        remote = RemoteState(cfg, args.dry_run)
        if remote.begin():
            return remote
        if remote.skipped_notice:
            warn(remote.skipped_notice)
        return None
    except Exception as e:
        traceback.print_exc()
        errors = [(Stage.STATE, str(e) or type(e).__name__)]
        if remote:
            remote.finish("failed", {"passed": 0, "trends": 0}, format_errors(errors), None, None)
        warn(describe_errors(errors))
        sys.exit(1)


def run(args: argparse.Namespace, cfg: dict, warn) -> None:
    remote = begin_remote(args, cfg, warn) if args.state == "remote" else None
    if args.state == "remote" and remote is None:
        return
    db = open_memory_db() if remote else open_db()
    notices = remote.notices if remote else []
    if remote:
        remote.load(db)
    # 未送信メールと未送信の号の再送は送信の回だけが行う。取得だけの回は何も送らない。
    if not args.collect and not args.dry_run and cfg.get("mail", {}).get("enabled"):
        try:
            resend_pending_emails(cfg["mail"], StateMailPending(remote) if remote else None)
        except Exception:
            traceback.print_exc()
    web_cfg = cfg.get("web", {})
    if not args.collect and not args.dry_run and web_cfg.get("enabled"):
        try:
            resend_pending_issues(web_cfg, StateWebPending(remote) if remote else None)
        except Exception:
            traceback.print_exc()
    if args.min_interval is not None and not args.no_fetch:
        last = last_fetched_at(db)
        if not fetch_is_due(last, datetime.now(TZ), timedelta(minutes=args.min_interval)):
            log(f"最後の取得（{show_time(last.isoformat())}）から {args.min_interval} 分たっていないので、取得しない")
            if "state" in cfg:
                push_to_state(db, cfg, None, args.no_classify)
            return
    if args.wait_network is not None and not args.no_fetch:
        wait_for_network(args.wait_network)
    run_id = db.execute("INSERT INTO runs (started_at, status) VALUES (?, 'running')", (now_iso(),)).lastrowid
    db.commit()
    stats = {"fetched": 0, "inserted": 0, "classified": 0, "passed": 0, "trends": 0}
    stats_line: str | None = None

    def finish(status: str, error: str | None = None, message_ids: list[str] | None = None) -> None:
        db.execute(
            """UPDATE runs SET finished_at = ?, status = ?, fetched = ?, inserted = ?, classified = ?, passed = ?,
               trends = ?, discord_message_ids = ?, error = ? WHERE id = ?""",
            (now_iso(), status, stats["fetched"], stats["inserted"], stats["classified"], stats["passed"],
             stats["trends"], json.dumps(message_ids) if message_ids else None, error, run_id),
        )
        db.commit()
        if remote:
            remote.finish(status, stats, error, message_ids, stats_line)

    def unjudged() -> list[tuple[Stage, str]]:
        return [(Stage.UNJUDGED, str(stats["unjudged"]))] if stats.get("unjudged") else []

    def fail(errors: list[tuple[Stage, str]]) -> None:
        """この回を失敗として記録し、終了コード 1 で終わる。

        送信の回は毎回 Discord に警告を出す。取得だけの回は、失敗が COLLECT_FAIL_WARN_AT 回続いた回にだけ出す。
        """
        if args.collect:
            finish("collect_failed", error=format_errors(errors + unjudged()))
            streak = collect_failure_streak(db)
            log(f"取得だけの回が失敗した（{streak}回連続）: {one_line(format_errors(errors), 300)}")
            if streak == COLLECT_FAIL_WARN_AT:
                warn(tr("collect_streak", streak=streak, errors=describe_errors(errors)))
            if "state" in cfg:
                push_to_state(db, cfg, run_id, args.no_classify)
        else:
            finish("failed", error=format_errors(errors))
            warn(warning_line(errors, notices))
        sys.exit(1)

    errors: list[tuple[Stage, str]] = remote.collect_errors() if remote else []

    def skip_remote(reason: str) -> None:
        """受け口を使う送信の回が号を出さずに終える。Discord には理由と警告を1行だけ送る。"""
        line = warning_line(errors, [*notices])
        line = tr(reason) + (f" / {line}" if line else "")
        log(line)
        finish("dry_run" if args.dry_run else "skipped", error=format_errors(errors) or None)
        warn(line)

    stage = Stage.FETCH_AND_CLASSIFY
    try:
        own_errors = fetch_and_classify(db, cfg, args, stats, remote)
        errors += own_errors
        if remote and args.dry_run:
            remote.compare_clef(cfg["clef"])

        stage = Stage.SELECT
        passed = select_passed(db, cfg["clef"], cfg["summary"])
        stats["passed"] = len(passed)
        log(f"判定通過: {stats['passed']}件（まだ送っていない分の合計）")
        if args.collect:
            if errors:
                fail(errors)
            finish("collected", error=format_errors(unjudged()) or None)
            log("取得だけの回を終えた（要約と送信はしない）")
            if "state" in cfg:
                push_to_state(db, cfg, run_id, args.no_classify)
            return
        if args.no_summary:
            if errors:
                fail(errors)
            finish("classified_only")
            return

        # ここから先は送信の回。取得や判定に失敗していても、DB にたまっている判定済みの分があれば要約と送信まで進む。
        # dry-run は posted と skipped を書かない。この2つは「前回の送信の回」の境目になるため。
        only_old = remote is not None and remote.has_only_old_posts(passed)
        candidates = [] if only_old else passed[: cfg["summary"]["max_candidates"]]
        if not candidates:
            if remote and not own_errors:
                if only_old:
                    notices.append(tr("held_back", count=len(passed)))
                    skip_remote("not_published_only_old")
                else:
                    skip_remote("not_published_none_passed" if remote.input.get("tweets") else "not_published_no_new")
                return
            if errors:
                fail(errors)
            log("候補がないので送らない")
            finish("dry_run" if args.dry_run else "skipped")
            if notices:
                warn(warning_line([], notices))
            return

        stage = Stage.SUMMARIZE
        known_keywords = fetch_known_keywords(web_cfg) if web_cfg.get("enabled") else None
        trends = summarize(candidates, cfg["summary"], known_keywords)
        stats["trends"] = len(trends)
        log(f"トレンド: {stats['trends']}件")
        if not trends:
            log("まとめるトレンドがないので送らない")
            if remote:
                if not args.dry_run:
                    remote.consume(passed)
                    consume(db, run_id, passed)
                skip_remote("not_published_no_trends")
                return
            if args.dry_run:
                finish("dry_run", error=format_errors(errors) or None)
                return
            consume(db, run_id, passed)
            finish("skipped", error=format_errors(errors) or None)
            if errors or notices:
                # ダイジェストを送らない回なので、取得や判定の失敗は1行の警告で知らせる。
                warn(warning_line(errors, notices))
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
        for notice in notices:
            header += "\n" + notice
        row_map = {r["id"]: r for r in candidates}
        messages = build_messages(header, trends, row_map)
        mail_cfg = cfg.get("mail", {})
        email = (build_email(trends, row_map, stats_line, sent_at, web_site_url(web_cfg))
                 if mail_cfg.get("enabled") else None)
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
        if remote:
            remote.consume(passed)
        message_ids = post_messages(webhook, messages)
        if remote:
            remote.posted = True
        consume(db, run_id, passed)
        finish("posted", error=format_errors(errors) or None, message_ids=message_ids)
        log(f"Discord送信: message_id={','.join(message_ids)}")

        # Discord は送れているので、メールと Web版の失敗は警告に留めて run を posted のままにする。
        if email:
            stage = Stage.MAIL
            failures = send_email_to_each(mail_cfg, email)
            if failures:
                recipients = [to for to, _ in failures]
                if remote:
                    saved_name = remote.save_pending_email(mail_cfg, email, recipients)
                else:
                    saved_name = save_pending_email(mail_cfg, email, recipients).name
                log(f"メールを保存した（次回再送）: {saved_name}")
                reason = "; ".join(dict.fromkeys(str(e) for _, e in failures))
                errors.append((stage, reason))
                finish("posted", error=format_errors(errors), message_ids=message_ids)
                warn(tr("mail_failed", reason=one_line(reason, 300), name=saved_name))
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
                    saved_name = remote.save_pending_issue(issue) if remote else save_pending_issue(issue).name
                    log(f"号を保存した（次回再送）: {saved_name}")
                except (OSError, StateError) as save_error:
                    traceback.print_exc()
                    saved_name = f"{issue['id']}.json: {save_error}"
                warn(tr("web_failed", reason=one_line(reason, 300), name=saved_name))
    except Exception as e:
        traceback.print_exc()
        fail(errors + [(stage, str(e) or type(e).__name__)])


if __name__ == "__main__":
    main()
