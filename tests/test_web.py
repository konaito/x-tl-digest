"""[web] の設定で、送った号を Web 版の受け取り API に POST する動き。POST は post_issue をにせものに差し替える。"""

import io
import json
import urllib.error
from datetime import timedelta

import pytest

import digest
from conftest import FAKE_WEBHOOK
from test_golden_ja import (  # noqa: F401
    FROZEN, TRENDS, FrozenDatetime, check_golden, claude, collect_then_send, warning_scenarios,
)

ENDPOINT = "https://news.example.com/api/issues"
TOKEN = "web-token"


def warnings(env) -> list[str]:
    return [p["content"] for p in env.discord if not p.get("embeds")]


def digests(env) -> list[dict]:
    return [p for p in env.discord if p.get("embeds")]


@pytest.fixture
def web(env, monkeypatch):
    """[web] を有効にし、Keychain の token の読み出しと POST をにせものにする。

    responses に入れた status か例外を、POST のたびに先頭から使う。空なら 201 を返す。
    """
    state = type("Web", (), {"posts": [], "responses": [], "token_reads": 0})()
    env.cfg["web"] = {"enabled": True, "endpoint": ENDPOINT}

    def fake_keychain_get(service):
        if service == digest.WEB_TOKEN_SERVICE:
            state.token_reads += 1
            return TOKEN
        assert service == digest.WEBHOOK_SERVICE, f"想定していない Keychain の読み出し: {service}"
        return FAKE_WEBHOOK

    def fake_post_issue(endpoint, token, issue):
        assert (endpoint, token) == (ENDPOINT, TOKEN)
        state.posts.append(json.loads(json.dumps(issue)))
        result = state.responses.pop(0) if state.responses else 201
        if isinstance(result, Exception):
            raise result
        if result not in (200, 201):
            raise digest.WebError(f"Web版の API が HTTP {result}: no", result)
        return result

    monkeypatch.setattr(digest, "keychain_get", fake_keychain_get)
    monkeypatch.setattr(digest, "post_issue", fake_post_issue)
    monkeypatch.setattr(digest, "WEB_RETRY_BASE_SEC", 0)
    return state


def pending(name: str = "*.json") -> list[str]:
    return sorted(p.name for p in digest.PENDING_WEB_DIR.glob(name)) if digest.PENDING_WEB_DIR.exists() else []


def write_pending(issue_id: str, **extra) -> None:
    digest.PENDING_WEB_DIR.mkdir(parents=True, exist_ok=True)
    (digest.PENDING_WEB_DIR / f"{issue_id}.json").write_text(json.dumps({"id": issue_id, **extra}))


# --- 無効のとき ---


@pytest.mark.parametrize("web_cfg", [None, {"enabled": False, "endpoint": ""}])
def test_disabled_web_keeps_the_output_and_reads_no_token(env, claude, web_cfg):
    if web_cfg is not None:
        env.cfg["web"] = web_cfg

    assert collect_then_send(env) == 0

    check_golden("discord.json", json.dumps(env.discord, ensure_ascii=False, indent=2))
    (subject, body_text, body_html), = env.mails
    check_golden("mail-subject.txt", subject)
    check_golden("mail.html", body_html)
    assert env.last_run()["status"] == "posted"
    assert not digest.PENDING_WEB_DIR.exists()


def test_disabled_web_keeps_the_warnings(env, claude, monkeypatch):
    env.cfg["web"] = {"enabled": False, "endpoint": ""}

    out = warning_scenarios(env, claude, monkeypatch)

    check_golden("warnings.json", json.dumps(out, ensure_ascii=False, indent=2))


# --- 号の形 ---


def test_posted_issue_has_the_agreed_shape(env, claude, web):
    assert collect_then_send(env) == 0

    (issue,) = web.posts
    stats = "取得 1回・3件（新規 3件）→ 判定通過 3件（上位 2件を要約）→ 2トピック"
    assert {k: v for k, v in issue.items() if k != "topics"} == {
        "id": "2026-12-19-1000",
        "sent_at": "2026-12-19T10:00:00+09:00",
        "subject": "XおすすめTLの技術トレンド 12/19 10:00（2トピック）",
        "title": "XおすすめTLの技術トレンド",
        "stats": stats,
        "language": "ja",
        "source": "digest",
    }
    assert issue["topics"] == [
        {"title": "見出しA", "url": "https://x.com/user3/status/3", "summary": "要約A。", "take": "所感A。",
         "posts": [{"author": "user3", "url": "https://x.com/user3/status/3", "text": "post 3"},
                   {"author": "user2", "url": "https://x.com/user2/status/2", "text": "post 2"}],
         "sources": ["https://example.com/a"], "keywords": []},
        {"title": "見出しB", "url": "https://x.com/user2/status/2", "summary": "要約B。", "take": "所感B。",
         "posts": [{"author": "user2", "url": "https://x.com/user2/status/2", "text": "post 2"}],
         "sources": [], "keywords": []},
    ]
    assert len(issue["topics"]) == len(digests(env)[0]["embeds"])
    assert env.mails[0][0] == issue["subject"]
    run = env.last_run()
    assert run["status"] == "posted" and run["error"] == "TL取得: 401 Unauthorized"
    assert web.token_reads == 1 and pending() == []


def test_post_text_is_one_line_of_at_most_280_characters(env, claude, web):
    long_text = "長い本文\n" + "あ" * 400
    env.fetches = [[1]]
    assert env.run("--no-summary") == 0
    env.execute("UPDATE tweets SET text = ?", long_text)
    claude.trends = [{"title": "t", "summary": "s", "take": "k", "tweet_ids": ["1"], "source_urls": []}]

    assert env.run("--no-fetch") == 0

    (post,) = web.posts[0]["topics"][0]["posts"]
    assert post["text"] == digest.one_line(long_text, 280)
    assert len(post["text"]) == 280 and "\n" not in post["text"]


def test_id_is_jst_even_when_the_timezone_is_not(env, claude, web):
    env.cfg["timezone"] = "America/New_York"

    assert collect_then_send(env) == 0

    (issue,) = web.posts
    assert issue["id"] == "2026-12-19-1000"
    assert issue["sent_at"] == "2026-12-18T20:00:00-05:00"
    assert issue["subject"] == env.mails[0][0] == "XおすすめTLの技術トレンド 12/18 20:00（2トピック）"


def test_english_issue(env, claude, web):
    from test_settings import english

    english(env, claude)

    assert collect_then_send(env) == 0

    (issue,) = web.posts
    assert issue["language"] == "en" and issue["title"] == "Tech trends on your X timeline"
    assert issue["subject"] == env.mails[0][0] == "Tech trends on your X timeline 12/18 20:00 (topics: 2)"
    assert issue["stats"].startswith("Fetches: 1, posts: 3 (3 new)")


class TickingDatetime(FrozenDatetime):
    """now() を呼ぶたびに1分進む時計。号の時刻を2回取ると、メールと Web版で分がずれる。"""

    calls = 0

    @classmethod
    def now(cls, tz=None):
        cls.calls += 1
        moment = FROZEN + timedelta(minutes=cls.calls)
        return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)


def test_header_mail_and_issue_share_one_time(env, claude, web, monkeypatch):
    TickingDatetime.calls = 0
    monkeypatch.setattr(digest, "datetime", TickingDatetime)

    assert collect_then_send(env) == 0

    (issue,) = web.posts
    subject, _, body_html = env.mails[0]
    hhmm = issue["sent_at"][11:16]
    assert subject == issue["subject"] and f" {hhmm}（" in subject
    assert digests(env)[0]["content"].startswith(f"**XおすすめTLの技術トレンド** 12/19 {hhmm}\n")
    assert f"2026/12/19 {hhmm}" in body_html
    assert issue["id"] == f"2026-12-19-{hhmm.replace(':', '')}"


def test_issue_is_posted_without_mail(env, claude, web):
    env.cfg["mail"]["enabled"] = False

    assert collect_then_send(env) == 0

    assert env.mails == []
    (issue,) = web.posts
    assert issue["subject"] == "XおすすめTLの技術トレンド 12/19 10:00（2トピック）"


# --- 失敗したとき ---


def test_post_failure_keeps_the_run_posted_and_saves_the_issue(env, claude, web):
    web.responses = [503, 503, 503]

    assert collect_then_send(env) == 0

    run = env.last_run()
    assert run["status"] == "posted"
    assert run["error"] == "TL取得: 401 Unauthorized; Web版送信: Web版の API が HTTP 503: no"
    assert len(digests(env)) == 1 and len(env.mails) == 1
    assert env.unconsumed() == []
    assert pending() == ["2026-12-19-1000.json"]
    saved = json.loads((digest.PENDING_WEB_DIR / "2026-12-19-1000.json").read_text())
    assert saved == web.posts[-1]
    assert warnings(env) == [
        "[x-tl-digest] Web版への送信失敗: Web版の API が HTTP 503: no。pending に保存（2026-12-19-1000.json）"
    ]


def test_mail_and_web_failures_are_both_kept(env, web, monkeypatch):
    def broken_send_email(*args):
        raise RuntimeError("mail api down")

    monkeypatch.setattr(digest, "send_email", broken_send_email)
    web.responses = [401]
    env.fetches = [[1, 2]]

    assert env.run() == 0

    run = env.last_run()
    assert run["status"] == "posted"
    assert run["error"] == "メール送信: mail api down; Web版送信: Web版の API が HTTP 401: no"
    assert len(warnings(env)) == 2


def test_missing_token_keeps_the_run_posted(env, web, monkeypatch):
    def keychain_without_token(service):
        if service == digest.WEB_TOKEN_SERVICE:
            raise RuntimeError("security: item not found")
        return FAKE_WEBHOOK

    monkeypatch.setattr(digest, "keychain_get", keychain_without_token)
    env.fetches = [[1]]

    assert env.run() == 0

    assert env.last_run()["status"] == "posted" and "Web版送信: security: item not found" in env.last_run()["error"]
    assert web.posts == [] and len(pending()) == 1 and len(warnings(env)) == 1


@pytest.mark.parametrize("responses, tries", [([401], 1), ([500, 502, 503], 3)])
def test_401_is_tried_once_and_5xx_up_to_three_times(env, web, responses, tries):
    web.responses = list(responses)
    env.fetches = [[1]]

    assert env.run() == 0

    assert len(web.posts) == tries and len(pending()) == 1 and len(warnings(env)) == 1


def test_transient_errors_retry_with_growing_delays(monkeypatch):
    calls, sleeps = [], []

    def flaky(endpoint, token, issue):
        calls.append(issue["id"])
        if len(calls) < 3:
            raise digest.WebError("down", 503 if len(calls) == 1 else None)
        return 200

    monkeypatch.setattr(digest, "post_issue", flaky)
    monkeypatch.setattr(digest.time, "sleep", sleeps.append)

    assert digest.send_issue(ENDPOINT, TOKEN, {"id": "x"}) == 200

    assert len(calls) == 3 and sleeps == [digest.WEB_RETRY_BASE_SEC, digest.WEB_RETRY_BASE_SEC * 2]


# --- post_issue（urlopen の段） ---


OK_BODY = b'{"ok":true,"id":"x","created":true}'


class Response:
    def __init__(self, status, body=OK_BODY):
        self.status, self.body = status, body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


def fake_urlopen(sent, outcomes):
    """outcomes の先頭から、status（int）か (status, 本文) か例外を使う。"""

    def urlopen(req, timeout):
        sent.append(req)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        status, body = outcome if isinstance(outcome, tuple) else (outcome, OK_BODY)
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "err", {}, io.BytesIO(b'{"ok":false}'))
        return Response(status, body)

    return urlopen


def test_post_issue_sends_the_agreed_request(monkeypatch):
    sent = []
    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_urlopen(sent, [201]))

    assert digest.post_issue(ENDPOINT, TOKEN, {"id": "2026-12-19-1000", "subject": "件名"}) == 201

    (req,) = sent
    assert req.full_url == ENDPOINT and req.get_method() == "POST"
    assert req.get_header("Authorization") == f"Bearer {TOKEN}"
    assert req.get_header("Content-type") == "application/json"
    assert req.get_header("User-agent") == "x-tl-digest"
    assert json.loads(req.data) == {"id": "2026-12-19-1000", "subject": "件名"}


@pytest.mark.parametrize("outcomes, tries, status", [
    ([400], 1, 400),
    ([401], 1, 401),
    ([403], 1, 403),
    ([404], 1, 404),
    ([413], 1, 413),
    ([500, 502, 503], 3, 503),
    ([408, 429, 503], 3, 503),
    ([urllib.error.URLError("refused")] * 3, 3, None),
    ([TimeoutError("timed out")] * 3, 3, None),
    ([(200, b"<!DOCTYPE html><html>a page reached by a redirect</html>")], 1, 200),
    ([(200, b'{"ok":false,"error":"no"}')], 1, 200),
    ([(201, b"")], 1, 201),
])
def test_send_issue_retries_only_transient_errors(monkeypatch, outcomes, tries, status):
    sent = []
    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_urlopen(sent, list(outcomes)))
    monkeypatch.setattr(digest, "WEB_RETRY_BASE_SEC", 0)

    with pytest.raises(digest.WebError) as e:
        digest.send_issue(ENDPOINT, TOKEN, {"id": "x"})

    assert len(sent) == tries and e.value.status == status


def test_send_issue_succeeds_after_a_transient_error(monkeypatch):
    sent = []
    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_urlopen(sent, [503, 200]))
    monkeypatch.setattr(digest, "WEB_RETRY_BASE_SEC", 0)

    assert digest.send_issue(ENDPOINT, TOKEN, {"id": "x"}) == 200
    assert len(sent) == 2


# --- 再送 ---


def test_next_send_run_resends_and_deletes_the_pending_issue(env, web):
    web.responses = [503, 503, 503]
    env.fetches = [[1]]
    assert env.run() == 0
    (saved,) = pending()

    web.posts.clear()
    env.fetches = [[2]]
    assert env.run() == 0

    assert [p["id"] for p in web.posts][0] == saved.removesuffix(".json")
    assert len(web.posts) == 2, "再送のあとに今回の号を載せる"
    assert pending() == []


def test_pending_issues_are_resent_oldest_first(env, web):
    write_pending("2026-12-18-2000")
    write_pending("2026-12-18-1000")
    env.fetches = [[]]

    assert env.run() == 0

    assert [p["id"] for p in web.posts] == ["2026-12-18-1000", "2026-12-18-2000"]
    assert pending() == [] and env.last_run()["status"] == "skipped"


@pytest.mark.parametrize("status", [400, 413])
def test_rejected_issue_does_not_block_the_later_ones(env, web, status):
    write_pending("2026-12-18-1000")
    write_pending("2026-12-18-2000")
    web.responses = [status, 201]
    env.fetches = [[]]

    assert env.run() == 0

    assert [p["id"] for p in web.posts] == ["2026-12-18-1000", "2026-12-18-2000"]
    assert pending() == [] and pending("*.rejected") == ["2026-12-18-1000.json.rejected"]


def test_unreadable_pending_file_does_not_block_the_later_ones(env, web):
    digest.PENDING_WEB_DIR.mkdir(parents=True)
    (digest.PENDING_WEB_DIR / "2026-12-18-1000.json").write_text("{broken")
    write_pending("2026-12-18-2000")
    env.fetches = [[]]

    assert env.run() == 0

    assert [p["id"] for p in web.posts] == ["2026-12-18-2000"]
    assert pending() == [] and pending("*.rejected") == ["2026-12-18-1000.json.rejected"]


@pytest.mark.parametrize("response", [401, 403, 404, 503])
def test_resend_stops_and_keeps_on_auth_errors_and_outages(env, web, response):
    write_pending("2026-12-18-1000")
    write_pending("2026-12-18-2000")
    web.responses = [response] * 3
    env.fetches = [[]]

    assert env.run() == 0

    assert {p["id"] for p in web.posts} == {"2026-12-18-1000"}
    assert pending() == ["2026-12-18-1000.json", "2026-12-18-2000.json"] and pending("*.rejected") == []


def test_collect_does_not_resend_pending_issues(env, web):
    write_pending("2026-12-18-1000")
    env.fetches = [[1]]

    assert env.run("--collect") == 0

    assert web.posts == [] and web.token_reads == 0 and pending() == ["2026-12-18-1000.json"]


# --- dry-run ---


def test_dry_run_neither_posts_nor_reads_the_token(env, claude, capsys, tmp_path):
    env.fetches = [[1, 2, 3]]
    assert env.run("--no-summary") == 0
    capsys.readouterr()
    write_pending("2026-12-18-1000")

    assert env.run("--dry-run", "--no-fetch") == 0
    without_web = capsys.readouterr().out
    env.cfg["web"] = {"enabled": True, "endpoint": ENDPOINT}
    preview = tmp_path / "issue.json"
    assert env.run("--dry-run", "--no-fetch", "--issue-preview", str(preview)) == 0
    with_web = capsys.readouterr().out

    def payload(out: str) -> str:
        lines = out.splitlines()
        return "\n".join(lines[lines.index("["):lines.index("]") + 1])

    assert payload(with_web) == payload(without_web), "--dry-run の標準出力の payload は変えない"
    issue = json.loads(preview.read_text())
    assert issue["id"] == "2026-12-19-1000" and len(issue["topics"]) == 2
    (line,) = [line for line in with_web.splitlines() if "Web版に載せる号" in line]
    assert "2026-12-19-1000（2トピック）" in line and str(preview) in line
    assert "Web版" not in without_web
    assert pending() == ["2026-12-18-1000.json"], "dry-run は再送もしない"
    assert env.last_run()["status"] == "dry_run"


# --- 設定 ---


@pytest.mark.parametrize("web_cfg", [{"enabled": True, "endpoint": ""}, {"enabled": True}])
def test_enabled_web_without_endpoint_stops_before_anything_runs(env, web_cfg):
    env.cfg["web"] = web_cfg
    env.fetches = [[1]]

    assert env.run() == 1

    assert not digest.DB_PATH.exists() and env.discord == []


def test_web_token_service_name_comes_from_the_config(env, web, monkeypatch):
    services = []

    def fake_keychain_get(service):
        services.append(service)
        return TOKEN if service == "my.news-token" else FAKE_WEBHOOK

    monkeypatch.setattr(digest, "keychain_get", fake_keychain_get)
    env.cfg["keychain"] = {"web_token": "my.news-token"}
    env.fetches = [[1]]

    assert env.run() == 0

    assert services == [digest.WEBHOOK_SERVICE, "my.news-token"] and len(web.posts) == 1


# --- メールの末尾の Web 版へのリンク ---


@pytest.mark.parametrize("web_cfg, expected", [
    ({"enabled": True, "endpoint": "https://news.example.com/api/issues"}, "https://news.example.com"),
    ({"enabled": True, "endpoint": "http://127.0.0.1:9/api/issues"}, "http://127.0.0.1:9"),
    ({"enabled": False, "endpoint": "https://news.example.com/api/issues"}, None),
    ({"enabled": True, "endpoint": "news.example.com/api/issues"}, None),
    ({"enabled": True, "endpoint": "http://[bad/api/issues"}, None),
    ({}, None),
])
def test_site_url_is_the_origin_of_the_endpoint(web_cfg, expected):
    assert digest.web_site_url(web_cfg) == expected


@pytest.mark.parametrize("language, label", [("ja", "Web 版とバックナンバー"), ("en", "Web edition and back issues")])
def test_mail_ends_with_a_link_to_the_web_edition(env, claude, web, language, label):
    env.cfg["language"] = language

    assert collect_then_send(env) == 0

    _, body_text, body_html = env.mails[0]
    assert body_text.rstrip().splitlines()[-1] == f"{label}: https://news.example.com"
    link = body_html.rindex('href="https://news.example.com"')
    assert link > body_html.rindex("見出しB") and link > body_html.rindex("https://example.com/a")
    assert body_html.count("news.example.com/api") == 0


def test_mail_has_no_web_link_when_web_is_disabled(env, claude):
    env.cfg["web"] = {"enabled": False, "endpoint": ENDPOINT}

    assert collect_then_send(env) == 0

    _, body_text, body_html = env.mails[0]
    assert "news.example.com" not in body_text and "news.example.com" not in body_html


@pytest.mark.parametrize("url", ["http://[bad/x", "http://[abc]/x"])
def test_unreadable_source_url_is_shown_as_is(url):
    assert digest.source_label(url) == (url, "")


def test_mail_with_an_unreadable_source_url_is_still_built(env, claude, web):
    claude.trends = [dict(TRENDS[0], source_urls=["http://[bad/x"]), TRENDS[1]]
    env.fetches = [[1, 2, 3], [4]]
    assert env.run("--no-summary") == 0
    env.execute("UPDATE tweets SET importance = CAST(id AS REAL)")
    env.execute("UPDATE tweets SET urls = ? WHERE id = '3'", json.dumps(["http://[bad/x"]))

    assert env.run() == 0

    _, body_text, body_html = env.mails[0]
    assert "http://[bad/x" in body_text and 'href="http://[bad/x"' in body_html
