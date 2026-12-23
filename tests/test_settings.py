"""config.toml の language、timezone、[keychain] と、Keychain が無い環境での秘密の読み出し。"""

import json
import re
import tomllib

import pytest

import digest
from conftest import FAKE_WEBHOOK, REPO
from test_golden_ja import OLD_CONFIG, TRENDS, claude, collect_then_send, warning_scenarios  # noqa: F401

CJK = re.compile(r"[\u3000-\u30ff\u4e00-\u9fff\uff00-\uffef]")

ENGLISH_TRENDS = [
    {**TRENDS[0], "title": "Headline A", "summary": "Summary A.", "take": "Take A."},
    {**TRENDS[1], "title": "Headline B", "summary": "Summary B.", "take": "Take B."},
]


def english(env, claude) -> None:
    env.cfg["language"] = "en"
    env.cfg["timezone"] = "America/New_York"
    env.cfg["summary"]["profile"] = "An indie developer."
    claude.trends = ENGLISH_TRENDS


def test_example_config_only_adds_keys_to_the_previous_example():
    new = tomllib.loads((REPO / "config.example.toml").read_text())
    for key in ("language", "timezone", "keychain", "web"):
        new.pop(key)
    assert new == tomllib.loads(OLD_CONFIG.read_text())


def test_every_language_has_every_text():
    assert set(digest.SUMMARY_PROMPTS) == set(digest.TEXT)
    for language in digest.TEXT:
        assert digest.TEXT[language].keys() == digest.TEXT["ja"].keys()
    for language, labels in digest.STAGE_LABELS.items():
        assert set(labels) == set(digest.Stage), f"{language} に訳の無い段がある"


def test_english_digest(env, claude):
    english(env, claude)

    assert collect_then_send(env) == 0

    payloads = env.discord
    assert payloads[0]["content"] == (
        "**Tech trends on your X timeline** 12/18 20:00\n"
        "Fetches: 1, posts: 3 (3 new) → passed: 3 (top 2 summarized) → topics: 2\n"
        "[Warning] Fetching the timeline failed this time, so this digest uses only the posts collected earlier: "
        "401 Unauthorized"
    )
    first = payloads[0]["embeds"][0]
    assert [f["name"] for f in first["fields"]] == ["Key posts", "Sources for NotebookLM"]
    assert first["description"] == "Summary A.\n\n**AI's take**\nTake A."

    (subject, body_text, body_html), = env.mails
    assert subject == "Tech trends on your X timeline 12/18 20:00 (topics: 2)"
    assert "[AI's take]\nTake A." in body_text and "[Key posts (2)]" in body_text and "[Sources (1)]" in body_text
    assert ">Tech trends on your X timeline</h1>" in body_html and "2026/12/18 20:00" in body_html
    assert "Sent automatically by x-tl-digest." in body_html

    (prompt,) = claude.prompts
    instructions, posts = prompt.split("Posts:\n")
    assert "4. Write in English." in instructions and "Reader: An indie developer." in instructions
    assert '"quoted_post": "@q: 引用"' in posts, "投稿の本文は訳さずに渡す"
    for text in (instructions, json.dumps(payloads, ensure_ascii=False), subject, body_text, body_html):
        assert not CJK.search(text), CJK.search(text)


def test_english_warnings(env, claude, monkeypatch):
    english(env, claude)

    out = warning_scenarios(env, claude, monkeypatch)

    assert out == {
        "summary_failed": ["[x-tl-digest] The claude -p summary failed: claude -p が終了コード 1: boom"],
        "collect_streak": [
            "[x-tl-digest] Collect runs failed 3 times in a row. This warning will not repeat until one succeeds. "
            "Fetching the timeline failed: 401 Unauthorized"
        ],
        "no_trends_with_fetch_error": ["[x-tl-digest] Fetching the timeline failed: 401 Unauthorized"],
        "mail_failed": ["[x-tl-digest] Sending the email failed: mail api down. Saved to pending (20261219-100000.json)"],
        "lock_timeout": ["[x-tl-digest] Another run did not finish within 0 seconds, so this run did nothing"],
    }


def test_english_keeps_the_stage_names_in_runs_error(env, claude):
    english(env, claude)

    assert collect_then_send(env) == 0

    assert env.last_run()["error"] == "TL取得: 401 Unauthorized", "runs.error は言語の設定にかかわらず同じ形で残す"


def test_timezone_changes_only_what_is_shown(env, claude, capsys):
    env.cfg["timezone"] = "UTC"

    assert collect_then_send(env) == 0

    assert env.discord[0]["content"].startswith("**XおすすめTLの技術トレンド** 12/19 01:00\n")
    assert env.mails[0][0] == "XおすすめTLの技術トレンド 12/19 01:00（2トピック）"
    assert "2026-12-19 01:00:00 " in capsys.readouterr().out
    stored = [r["fetched_at"] for r in env.sql("SELECT fetched_at FROM tweets")]
    stored += [r["started_at"] for r in env.sql("SELECT started_at FROM runs")]
    assert set(stored) == {"2026-12-19T01:00:00+00:00"}, "DB には今までどおり UTC で残す"


@pytest.mark.parametrize("key, value", [
    ("language", "fr"),
    ("timezone", "Mars/Olympus_Mons"),
    ("keychain", {"discord": "typo"}),
])
def test_bad_settings_stop_before_anything_runs(env, key, value, capsys):
    env.cfg[key] = value
    env.fetches = [[1]]

    assert env.run() == 1

    assert not digest.DB_PATH.exists() and env.discord == []


# --- 秘密 ---


@pytest.fixture
def no_keychain(monkeypatch):
    def forbidden(*args):
        raise AssertionError("Keychain が無い環境で Keychain を読み書きした")

    monkeypatch.setattr(digest, "has_keychain", lambda: False)
    monkeypatch.setattr(digest, "keychain_get", forbidden)
    monkeypatch.setattr(digest, "keychain_set", forbidden)
    for name in digest.SECRET_ENV.values():
        monkeypatch.delenv(name, raising=False)


def test_read_secret_uses_environment_variables_without_keychain(no_keychain, monkeypatch):
    names = {
        "x_cookies": "X_TL_DIGEST_X_COOKIES",
        "discord_webhook": "X_TL_DIGEST_DISCORD_WEBHOOK",
        "mail_url": "X_TL_DIGEST_MAIL_URL",
        "mail_token": "X_TL_DIGEST_MAIL_TOKEN",
        "web_token": "X_TL_DIGEST_WEB_TOKEN",
        "state_token": "X_TL_DIGEST_STATE_TOKEN",
        "cf_ai_token": "X_TL_DIGEST_CF_AI_TOKEN",
        "claude_fallback_token": "X_TL_DIGEST_CLAUDE_FALLBACK_TOKEN",
    }
    assert digest.SECRET_ENV == names, "README に書いた環境変数の名前と同じ"
    for secret, var in names.items():
        monkeypatch.setenv(var, f"value of {secret}")
    for secret in names:
        assert digest.read_secret(secret) == f"value of {secret}"


def test_send_run_posts_with_the_webhook_from_the_environment(env, no_keychain, monkeypatch):
    monkeypatch.setenv("X_TL_DIGEST_DISCORD_WEBHOOK", FAKE_WEBHOOK)
    env.fetches = [[1, 2]]

    assert env.run() == 0

    assert env.last_run()["status"] == "posted" and len(env.discord) == 1


def test_missing_environment_variable_fails_with_its_name(env, no_keychain):
    env.fetches = [[1, 2]]

    assert env.run() == 1

    run = env.last_run()
    assert run["status"] == "failed" and "X_TL_DIGEST_DISCORD_WEBHOOK" in run["error"]
    assert env.discord == [] and env.unconsumed() == ["1", "2"]


def test_mail_api_url_and_token_come_from_the_environment(no_keychain, monkeypatch):
    monkeypatch.setenv("X_TL_DIGEST_MAIL_URL", "https://mail.example/exec")
    monkeypatch.setenv("X_TL_DIGEST_MAIL_TOKEN", "token-from-env")
    sent = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"ok": true, "messageId": "m1", "from": "sender"}'

    def fake_urlopen(req, timeout):
        sent.append(req)
        return Response()

    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_urlopen)

    assert digest._send_email_once({}, "agent@example.com", "s", "t", "h") == "messageId=m1 from=sender"

    (req,) = sent
    assert req.full_url == "https://mail.example/exec"
    assert json.loads(req.data)["token"] == "token-from-env"
    assert json.loads(req.data)["to"] == "agent@example.com"


def test_macos_reads_the_keychain_even_when_the_environment_variable_is_set(env, monkeypatch):
    monkeypatch.setenv("X_TL_DIGEST_DISCORD_WEBHOOK", "http://127.0.0.1:9/not-this-one")
    env.fetches = [[1]]

    assert env.run() == 0

    assert len(env.discord) == 1, "conftest のにせの Keychain の値（FAKE_WEBHOOK）に送っている"


def test_keychain_service_names_come_from_the_config(env, monkeypatch):
    services = []

    def fake_keychain_get(service):
        services.append(service)
        return FAKE_WEBHOOK

    monkeypatch.setattr(digest, "keychain_get", fake_keychain_get)
    env.cfg["keychain"] = {"discord_webhook": "my.discord-webhook"}
    env.fetches = [[1]]

    assert env.run() == 0

    assert services == ["my.discord-webhook"]
    assert digest.KEYCHAIN_SERVICES == digest.DEFAULT_KEYCHAIN_SERVICES | {"discord_webhook": "my.discord-webhook"}


def test_default_keychain_service_names_are_unchanged():
    assert digest.DEFAULT_KEYCHAIN_SERVICES == {
        "x_cookies": "x-tl-digest.x-cookies",
        "discord_webhook": "x-tl-digest.discord-webhook",
        "mail_url": "claudecode-mail-proxy.url",
        "mail_token": "claudecode-mail-proxy.token",
        "web_token": "x-tl-digest.news-token",
        "state_token": "x-tl-digest.state-token",
        "cf_ai_token": "x-tl-digest.cf-ai-token",
        "claude_fallback_token": "x-tl-digest.claude-fallback-token",
    }


# --- ct0 の書き戻し ---

OLD = {"auth_token": "a", "ct0": "old"}
NEW = {"auth_token": "a", "ct0": "new"}


def test_updated_ct0_is_not_saved_without_keychain(no_keychain, capsys):
    digest.save_cookies(OLD, NEW)

    out = capsys.readouterr().out
    assert len(out.splitlines()) == 1
    assert "Keychain が無いので保存しない" in out and "X_TL_DIGEST_X_COOKIES" in out


def test_updated_ct0_is_saved_to_the_configured_keychain_item(monkeypatch):
    saved = []
    monkeypatch.setattr(digest, "has_keychain", lambda: True)
    monkeypatch.setattr(digest, "keychain_set", lambda service, value: saved.append((service, json.loads(value))))
    monkeypatch.setattr(digest, "KEYCHAIN_SERVICES", digest.DEFAULT_KEYCHAIN_SERVICES | {"x_cookies": "my.cookies"})

    digest.save_cookies(OLD, NEW)
    digest.save_cookies(NEW, NEW)

    assert saved == [("my.cookies", NEW)]
