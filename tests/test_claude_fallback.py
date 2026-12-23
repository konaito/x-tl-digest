"""要約が利用上限で落ちたとき、設定した予備の認証で1回だけ続けること（#49）。"""

import json
import subprocess
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import digest
from conftest import FAKE_WEBHOOK

REAL_SUMMARIZE = digest.summarize
JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 20, 10, 1, tzinfo=JST)
TOKEN = "fake-fallback-token"
FALLBACK_SERVICE = "x-tl-digest.claude-fallback-token"
WEEKLY = "You've hit your weekly limit · resets Dec 21 at 1pm (Asia/Tokyo)"


def error_json(result: str, status: int, **extra) -> tuple[int, str, str]:
    return 1, json.dumps({"is_error": True, "num_turns": 1, "api_error_status": status, "result": result, **extra}), ""


def limit(result: str = WEEKLY) -> tuple[int, str, str]:
    return error_json(result, 429, api_error_type="rate_limit_error", api_error="usage_limit_reached")


OK = (0, json.dumps({"is_error": False, "structured_output": {"trends": [
    {"title": "見出し", "summary": "要約", "take": "所感", "tweet_ids": ["1"], "source_urls": []}]}}), "")
EXPIRED = error_json("Failed to authenticate. API Error: 401 Invalid authentication credentials", 401,
                     api_error_type="authentication_error")
OTHER_FAILURES = {
    "auth": EXPIRED,
    "plain_429": error_json("API Error: 429 rate_limit_error", 429, api_error_type="rate_limit_error"),
    "overloaded": error_json("API Error: 529 Overloaded", 529, api_error_type="overloaded_error"),
    "stderr_429": (1, "", "API Error: 429 rate_limit_error"),
    "boom": (1, "", "boom"),
    "not_json": (0, "not json", ""),
    "no_output": (0, json.dumps({"is_error": False, "structured_output": None, "result": WEEKLY}), ""),
}


@pytest.fixture
def cli(env, monkeypatch):
    """claude -p だけをにせものにする。replies は、いつもの認証（None）と予備の token ごとの返事。"""
    state = SimpleNamespace(now=NOW, calls=[], envs=[], replies={None: OK, TOKEN: OK}, token=TOKEN)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return state.now.astimezone(tz) if tz else state.now.replace(tzinfo=None)

    def fake_run(cmd, input=None, env=None, **kwargs):
        assert cmd[:2] == ["claude", "-p"], f"想定していない外部コマンド: {cmd}"
        assert TOKEN not in " ".join(cmd) and TOKEN not in input
        token = (env or {}).get("CLAUDE_CODE_OAUTH_TOKEN")
        state.calls.append(token)
        state.envs.append(env)
        reply = state.replies[token]
        if isinstance(reply, Exception):
            raise reply
        return subprocess.CompletedProcess(cmd, *reply)

    def fake_keychain_get(service):
        if service == FALLBACK_SERVICE:
            if isinstance(state.token, Exception):
                raise state.token
            return state.token
        assert service == digest.WEBHOOK_SERVICE
        return FAKE_WEBHOOK

    monkeypatch.setattr(digest, "datetime", Clock)
    monkeypatch.setattr(digest, "summarize", REAL_SUMMARIZE)
    monkeypatch.setattr(digest.subprocess, "run", fake_run)
    monkeypatch.setattr(digest, "keychain_get", fake_keychain_get)
    env.cfg["summary"]["fallback_auth"] = True
    env.fetches = [[1]] * 9
    return state


def warning(env) -> str:
    (payload,) = env.discord
    return payload["content"]


@pytest.mark.parametrize("text, expected", [
    (WEEKLY, datetime(2026, 12, 21, 13, 0, tzinfo=JST)),
    ("You've hit your weekly limit · resets 1pm (Asia/Tokyo)", datetime(2026, 12, 20, 13, 0, tzinfo=JST)),
    ("You've hit your 5-hour limit · resets 9:30pm (Asia/Tokyo)", datetime(2026, 12, 20, 21, 30, tzinfo=JST)),
    ("You've hit your 5-hour limit · resets 2am (Asia/Tokyo)", datetime(2026, 12, 21, 2, 0, tzinfo=JST)),
    ("You've hit your 5-hour limit · resets 12am (Asia/Tokyo)", datetime(2026, 12, 21, 0, 0, tzinfo=JST)),
    ("You've hit your 5-hour limit · resets 12pm (Asia/Tokyo)", datetime(2026, 12, 20, 12, 0, tzinfo=JST)),
    ("You've hit your 5-hour limit · resets 10am (Asia/Tokyo)", datetime(2026, 12, 20, 10, 0, tzinfo=JST)),
    ("You've hit your weekly limit · resets Dec 20 at 10am (Asia/Tokyo)", datetime(2026, 12, 20, 10, 0, tzinfo=JST)),
    ("You've hit your 5-hour limit · resets 11pm (America/New_York)", datetime(2026, 12, 20, 13, 0, tzinfo=JST)),
    ("You've hit your weekly limit", None),
    ("You've hit your weekly limit · resets soon", None),
    ("You've hit your weekly limit · resets 1pm", None),
    ("You've hit your weekly limit · resets 1pm (Nowhere/City)", None),
    ("You've hit your weekly limit · resets 13pm (Asia/Tokyo)", None),
    ("You've hit your weekly limit · resets Feb 30 at 1pm (Asia/Tokyo)", None),
    ("You've hit your weekly limit · resets Mar 1 at 1pm (Asia/Tokyo)", None),
])
def test_reset_time(text, expected):
    assert digest.parse_reset_time(text, NOW) == expected


def test_reset_time_across_the_year():
    now = datetime(2026, 12, 30, 20, 0, tzinfo=JST)
    text = "You've hit your weekly limit · resets Jan 3 at 1pm (Asia/Tokyo)"
    assert digest.parse_reset_time(text, now) == datetime(2027, 1, 3, 13, 0, tzinfo=JST)


@pytest.mark.parametrize("reply", [
    limit(),
    limit("limit message in another form"),
    error_json(WEEKLY, 429),
    (1, "", WEEKLY),
], ids=["both", "code_only", "text_only", "stderr"])
def test_usage_limit_moves_to_the_fallback_once(env, cli, capsys, monkeypatch, reply):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "other-billing")
    cli.replies[None] = reply

    assert env.run() == 0

    assert cli.calls == [None, TOKEN]
    assert "ANTHROPIC_API_KEY" not in cli.envs[1] and cli.envs[1]["PATH"]
    assert env.last_run()["status"] == "posted"
    assert "予備" not in json.dumps(env.discord, ensure_ascii=False) + "".join(env.mails[0])
    out = capsys.readouterr()
    assert "予備の認証で要約した" in out.out
    assert TOKEN not in out.out + out.err + digest.claude_limits_path().read_text()


def test_output_is_the_same_as_with_the_usual_login(env, cli):
    env.fetches = [[1], [2]]
    cli.replies[None] = limit()
    assert env.run() == 0
    first, mail = env.discord[:], env.mails[:]
    env.discord.clear(), env.mails.clear()
    digest.claude_limits_path().unlink()
    env.execute("DELETE FROM runs")
    env.execute("DELETE FROM tweets")
    env.fetches = [[1]]
    cli.replies[None] = OK
    assert env.run() == 0
    assert cli.calls == [None, TOKEN, None]
    assert (env.discord, env.mails) == (first, mail)


def test_limited_login_is_not_called_until_the_reset(env, cli):
    env.fetches = [[1], [2], [3]]
    cli.replies[None] = limit()
    trend = json.loads(OK[1])
    trend["structured_output"]["trends"][0]["tweet_ids"] = ["1", "2", "3"]
    cli.replies[TOKEN] = (0, json.dumps(trend), "")

    assert env.run() == 0
    cli.now = datetime(2026, 12, 21, 12, 59, tzinfo=JST)
    assert env.run() == 0
    assert cli.calls == [None, TOKEN, TOKEN]

    cli.now = datetime(2026, 12, 21, 13, 0, tzinfo=JST)
    cli.replies[None] = cli.replies[TOKEN]
    assert env.run() == 0
    assert cli.calls == [None, TOKEN, TOKEN, None]


def test_unreadable_reset_time_is_tried_again_after_six_hours(env, cli):
    cli.replies = {None: limit("You've hit your weekly limit"), TOKEN: limit("You've hit your weekly limit")}

    assert env.run() == 1
    assert "リセット時刻は読めず、12/20 16:01 より後に試し直す" in warning(env)
    cli.now = NOW + timedelta(hours=5, minutes=59)
    assert env.run() == 1
    assert cli.calls == [None, TOKEN]
    cli.now = NOW + timedelta(hours=6)
    assert env.run() == 1
    assert cli.calls == [None, TOKEN, None, TOKEN]


@pytest.mark.parametrize("language, expected", [
    ("ja", "[x-tl-digest] claude -p 要約で失敗した: 利用上限に当たった。いつもの認証: 12/21 13:00 に戻る。"
           "予備の認証: 12/20 21:30 に戻る"),
    ("en", "[x-tl-digest] The claude -p summary failed: Usage limit reached. Usual login: back at 12/21 13:00. "
           "Fallback login: back at 12/20 21:30"),
])
def test_both_limited(env, cli, language, expected):
    env.cfg["language"] = language
    cli.replies = {None: limit(), TOKEN: limit("You've hit your 5-hour limit · resets 9:30pm (Asia/Tokyo)")}

    assert env.run() == 1
    assert cli.calls == [None, TOKEN]
    assert warning(env) == expected

    env.discord.clear()
    cli.now = NOW + timedelta(hours=2)
    assert env.run() == 1
    assert cli.calls == [None, TOKEN], "両方が上限の間は claude を呼ばない"
    assert warning(env) == expected
    assert env.unconsumed() == ["1"]


@pytest.mark.parametrize("name", OTHER_FAILURES)
def test_other_failures_do_not_move_to_the_fallback(env, cli, name):
    cli.replies[None] = OTHER_FAILURES[name]

    assert env.run() == 1
    assert cli.calls == [None]
    assert not digest.claude_limits_path().exists()


def test_timeout_does_not_move_to_the_fallback(env, cli):
    cli.replies[None] = subprocess.TimeoutExpired(["claude"], 900)

    assert env.run() == 1
    assert cli.calls == [None]


@pytest.mark.parametrize("name", OTHER_FAILURES)
def test_fallback_failure_says_both(env, cli, name):
    cli.replies = {None: limit(), TOKEN: OTHER_FAILURES[name]}

    assert env.run() == 1
    assert cli.calls == [None, TOKEN]
    assert "いつもの認証: 12/21 13:00 に戻る。予備の認証: 失敗した（" in warning(env)
    if name == "auth":
        assert "401" in warning(env)
    assert set(json.loads(digest.claude_limits_path().read_text())) == {"login"}


def test_missing_fallback_token(env, cli):
    cli.replies[None] = limit()
    cli.token = subprocess.CalledProcessError(44, ["security"])

    assert env.run() == 1
    assert cli.calls == [None]
    assert "いつもの認証: 12/21 13:00 に戻る。予備の認証: 失敗した（" in warning(env)


def test_empty_fallback_token_is_not_used(env, cli):
    cli.replies[None] = limit()
    cli.token = ""

    assert env.run() == 1
    assert cli.calls == [None], "空の token で呼ぶと、いつもの認証がもう一度使われる"


def test_without_the_setting_nothing_changes(env, cli):
    del env.cfg["summary"]["fallback_auth"]
    cli.replies[None] = limit()

    assert env.run() == 1
    assert env.run() == 1
    assert cli.calls == [None, None] and cli.envs == [None, None]
    assert not digest.claude_limits_path().exists()
    expected = f"claude -p が終了コード 1: {limit()[1][-400:]}"
    assert env.last_run()["error"] == f"claude -p 要約: {expected}"


@pytest.mark.parametrize("content", ["", "{", "[]", '{"login": 1}', '{"login": {"until": "x"}}',
                                     '{"login": {"until": "2026-12-21T13:00:00"}}'])
def test_unreadable_state_file_is_ignored(env, cli, content):
    path = digest.claude_limits_path()
    path.parent.mkdir(exist_ok=True)
    path.write_text(content)

    assert env.run() == 0
    assert cli.calls == [None]


def test_state_file_is_in_the_temporary_directory(env, tmp_path):
    assert tmp_path in digest.claude_limits_path().parents
