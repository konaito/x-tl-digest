"""Web 版の索引のための keywords（#24 と #25 の取り決め）。[web] が有効な道だけで作り、メールと Discord には出さない。"""

import io
import json
import re
import subprocess
import urllib.error

import pytest

import digest
from test_golden_ja import FrozenDatetime, REAL_SUMMARIZE, TRENDS, check_golden, collect_then_send, old_config
from test_web import ENDPOINT, web  # noqa: F401

REAL_FETCH_KNOWN_KEYWORDS = digest.fetch_known_keywords
KEYWORDS_URL = "https://news.example.com/api/keywords?limit=100"
WEB_LINK_TEXT = "\nWeb 版とバックナンバー: https://news.example.com"
WEB_LINK_HTML = re.compile(r'<p style="[^"]*">Web 版とバックナンバー: <a href="https://news\.example\.com"[^>]*>[^<]*</a></p>')


@pytest.fixture
def claude(env, monkeypatch):
    """本物の summarize を通し、claude -p だけをにせものにする。渡された引数と指示文を残す。"""
    state = type("Claude", (), {"cmds": [], "prompts": [], "trends": TRENDS})()

    def fake_run(cmd, input=None, **kwargs):
        assert cmd[:2] == ["claude", "-p"], f"想定していない外部コマンド: {cmd}"
        state.cmds.append(cmd)
        state.prompts.append(input)
        out = {"is_error": False, "structured_output": {"trends": json.loads(json.dumps(state.trends))}}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(out), stderr="")

    monkeypatch.setattr(digest, "datetime", FrozenDatetime)
    monkeypatch.setattr(digest, "summarize", REAL_SUMMARIZE)
    monkeypatch.setattr(digest.subprocess, "run", fake_run)
    env.cfg = old_config()
    return state


def schema_of(cmd: list[str]) -> dict:
    return json.loads(cmd[cmd.index("--json-schema") + 1])


def with_keywords(*lists: list[str]) -> list[dict]:
    return [dict(t, keywords=k) for t, k in zip(TRENDS, lists)]


# --- 照合キーと整え方 ---


@pytest.mark.parametrize("word, key", [
    ("Claude Code", "claude code"),
    ("  Claude   Code ", "claude code"),
    ("Claude\u3000Code", "claude code"),
    ("ＣＩ／ＣＤ", "ci/cd"),
    ("Node.JS", "node.js"),
    ("ｸﾗｳﾄﾞ", "クラウド"),
])
def test_keyword_key_is_nfkc_lowercase_with_single_spaces(word, key):
    assert digest.keyword_key(word) == key


def test_clean_keywords_keeps_five_words_of_1_to_40_characters_without_duplicates():
    words = ["claude  code", "Claude Code", "ＣＩ／ＣＤ", "CI/CD", "AI", "発表", "公開", "", "   ", "x" * 41, 5, None,
             "x" * 40, "OIDC", "Node.js", "Bun", "Deno"]

    assert digest.clean_keywords(words) == ["claude code", "ＣＩ／ＣＤ", "x" * 40, "OIDC", "Node.js"]


def test_clean_keywords_uses_the_known_spelling():
    spellings = {"claude code": "Claude Code", "ci/cd": "CI/CD"}

    assert digest.clean_keywords([" claude code ", "ＣＩ／ＣＤ", "Bun"], spellings) == ["Claude Code", "CI/CD", "Bun"]


def test_clean_keywords_drops_words_that_become_the_same_after_respelling():
    spellings = {"browser_use": "Browser Use", "browser use": "Browser Use"}

    assert digest.clean_keywords(["browser_use", "Browser Use", "CDP"], spellings) == ["Browser Use", "CDP"]


@pytest.mark.parametrize("words", [None, "Claude Code", {"k": "v"}, []])
def test_clean_keywords_of_something_other_than_a_list_is_empty(words):
    assert digest.clean_keywords(words) == []


@pytest.mark.parametrize("endpoint", [ENDPOINT, ENDPOINT + "/"])
def test_keywords_url_sits_next_to_the_issues_endpoint(endpoint):
    assert digest.keywords_url(endpoint) == KEYWORDS_URL


# --- [web] が無い config では何も変えない ---


@pytest.mark.parametrize("web_cfg", [None, {"enabled": False, "endpoint": ""}])
def test_without_web_the_schema_has_no_keywords_and_the_index_is_not_read(env, claude, web_cfg):
    if web_cfg is not None:
        env.cfg["web"] = web_cfg

    assert collect_then_send(env) == 0

    (cmd,) = claude.cmds
    assert schema_of(cmd) == digest.SUMMARY_SCHEMA
    assert "keywords" not in claude.prompts[0]
    assert env.keyword_reads == []
    check_golden("prompt.txt", claude.prompts[0])


# --- [web] が有効な道 ---


def test_with_web_the_prompt_and_schema_ask_for_keywords(env, claude, web):
    env.known_keywords = ["Claude Code", "CI/CD"]

    assert collect_then_send(env) == 0

    assert env.keyword_reads == [{"enabled": True, "endpoint": ENDPOINT}]
    (cmd,) = claude.cmds
    item = schema_of(cmd)["properties"]["trends"]["items"]
    assert item["properties"]["keywords"] == {"type": "array", "items": {"type": "string"}}
    assert "keywords" in item["required"]
    (prompt,) = claude.prompts
    assert digest.KEYWORD_RULES["ja"] in prompt
    assert '["Claude Code", "CI/CD"]' in prompt
    assert prompt.index("   - keywords:") < prompt.index("4. 日本語の常体で書く。")


def test_with_web_and_no_known_words_the_prompt_has_the_rule_but_no_list(env, claude, web):
    assert collect_then_send(env) == 0

    (prompt,) = claude.prompts
    assert digest.KEYWORD_RULES["ja"] in prompt
    assert "索引にすでにある語" not in prompt


def test_english_prompt_has_the_english_rule(env, claude, web):
    env.cfg["language"] = "en"
    env.known_keywords = ["Claude Code"]

    assert collect_then_send(env) == 0

    (prompt,) = claude.prompts
    assert digest.KEYWORD_RULES["en"] in prompt
    assert "These words are already in the index." in prompt and '["Claude Code"]' in prompt


def test_keywords_are_cleaned_before_they_go_to_the_web(env, claude, web, capsys):
    env.known_keywords = ["Claude Code"]
    claude.trends = with_keywords(
        ["claude code", "OIDC", "oidc", "AI", "y" * 41, "Bun", "Deno", "Rust", "Go"],
        "not a list",
    )

    assert collect_then_send(env) == 0

    (issue,) = web.posts
    assert [t["keywords"] for t in issue["topics"]] == [["Claude Code", "OIDC", "Bun", "Deno", "Rust"], []]
    assert "キーワード: 5語（取り決めに合わず落とした語 4）" in capsys.readouterr().out


def test_keywords_do_not_reach_mail_or_discord(env, claude, web):
    claude.trends = with_keywords(["Claude Code", "OIDC"], ["CI/CD"])

    assert collect_then_send(env) == 0

    (issue,) = web.posts
    assert [t["keywords"] for t in issue["topics"]] == [["Claude Code", "OIDC"], ["CI/CD"]]
    check_golden("discord.json", json.dumps(env.discord, ensure_ascii=False, indent=2))
    (subject, body_text, body_html), = env.mails
    check_golden("mail-subject.txt", subject)
    assert WEB_LINK_TEXT in body_text and WEB_LINK_HTML.search(body_html)
    check_golden("mail.txt", body_text.replace(WEB_LINK_TEXT, ""))
    check_golden("mail.html", WEB_LINK_HTML.sub("", body_html))


def test_dry_run_issue_preview_has_the_keywords(env, claude, web, tmp_path):
    claude.trends = with_keywords(["Claude Code"], [])
    env.fetches = [[1, 2, 3]]
    preview = tmp_path / "issue.json"

    assert env.run("--dry-run", "--issue-preview", str(preview)) == 0

    issue = json.loads(preview.read_text())
    assert [t["keywords"] for t in issue["topics"]] == [["Claude Code"], []]
    assert web.posts == [] and web.token_reads == 0


# --- 索引の語の読み出し（GET /api/keywords） ---


def fake_urlopen(calls: list, outcome):
    def urlopen(req, timeout):
        calls.append({"url": req.full_url, "method": req.get_method(), "timeout": timeout,
                      "user_agent": req.get_header("User-agent")})
        if isinstance(outcome, Exception):
            raise outcome
        return io.BytesIO(outcome if isinstance(outcome, bytes) else json.dumps(outcome).encode())
    return urlopen


def test_fetch_known_keywords_reads_the_agreed_api(monkeypatch):
    calls = []
    body = {"ok": True, "keywords": [
        {"keyword": "Claude Code", "count": 12}, {"keyword": "CI/CD", "count": 3},
        {"keyword": " ", "count": 2}, {"count": 2}, "Bun", {"keyword": "Claude Code", "count": 1},
    ]}
    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_urlopen(calls, body))

    assert REAL_FETCH_KNOWN_KEYWORDS({"enabled": True, "endpoint": ENDPOINT}) == ["Claude Code", "CI/CD"]
    assert calls == [{"url": KEYWORDS_URL, "method": "GET", "timeout": 5, "user_agent": "x-tl-digest"}]


FAILURES = [
    TimeoutError("timed out"),
    urllib.error.HTTPError(KEYWORDS_URL, 404, "Not Found", {}, io.BytesIO(b"not found")),
    urllib.error.URLError("nodename nor servname provided"),
    b"<html>not json</html>",
    {"ok": False, "error": "boom"},
    {"ok": True, "keywords": "Claude Code"},
    ["Claude Code"],
]


@pytest.mark.parametrize("outcome", FAILURES)
def test_fetch_known_keywords_returns_nothing_when_the_index_cannot_be_read(monkeypatch, outcome):
    calls = []
    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_urlopen(calls, outcome))

    assert REAL_FETCH_KNOWN_KEYWORDS({"enabled": True, "endpoint": ENDPOINT}) == []
    assert len(calls) == 1


@pytest.mark.parametrize("outcome", FAILURES[:4])
def test_send_run_goes_on_without_known_words_when_the_index_cannot_be_read(env, claude, web, monkeypatch, outcome):
    calls = []
    monkeypatch.setattr(digest, "fetch_known_keywords", REAL_FETCH_KNOWN_KEYWORDS)
    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_urlopen(calls, outcome))
    claude.trends = with_keywords(["Claude Code"], ["OIDC"])

    assert collect_then_send(env) == 0

    assert [c["url"] for c in calls] == [KEYWORDS_URL]
    (prompt,) = claude.prompts
    assert digest.KEYWORD_RULES["ja"] in prompt and "索引にすでにある語" not in prompt
    (issue,) = web.posts
    assert [t["keywords"] for t in issue["topics"]] == [["Claude Code"], ["OIDC"]]
    assert len(env.mails) == 1 and env.last_run()["status"] == "posted"


# --- 受け取り API の応答の keywords_dropped ---


@pytest.mark.parametrize("body, logged", [
    (b'{"ok":true,"id":"2026-12-19-1000","created":true,"keywords_dropped":3}', True),
    (b'{"ok":true,"id":"2026-12-19-1000","created":true,"keywords_dropped":0}', False),
    (b'{"ok":true,"id":"2026-12-19-1000","created":true}', False),
    (b'{"ok":true,"id":"2026-12-19-1000","created":true,"keywords_dropped":"3"}', False),
])
def test_post_issue_logs_keywords_dropped_by_the_web(monkeypatch, capsys, body, logged):
    from test_web import TOKEN, fake_urlopen as fake_post_urlopen

    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_post_urlopen([], [(201, body)]))

    assert digest.post_issue(ENDPOINT, TOKEN, {"id": "2026-12-19-1000", "topics": []}) == 201

    out = capsys.readouterr().out
    assert ("Web版が取り決めに合わない keywords を 3語 捨てて載せた: 2026-12-19-1000" in out) is logged
    assert ("keywords" in out) is logged


@pytest.mark.parametrize("endpoint", ["news.example.com/api/issues", "ftp//broken"])
def test_send_run_goes_on_when_the_endpoint_is_not_a_url(env, claude, web, monkeypatch, endpoint):
    calls = []
    env.cfg["web"]["endpoint"] = endpoint
    monkeypatch.setattr(digest, "fetch_known_keywords", REAL_FETCH_KNOWN_KEYWORDS)
    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_urlopen(calls, {"ok": True, "keywords": []}))
    monkeypatch.setattr(digest, "post_issue", lambda *args: (_ for _ in ()).throw(digest.WebError("bad url", None)))

    assert collect_then_send(env) == 0

    assert calls == []
    assert len(claude.prompts) == 1 and len(env.mails) == 1
    assert env.last_run()["status"] == "posted"
