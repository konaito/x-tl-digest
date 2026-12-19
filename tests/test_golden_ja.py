"""新しいキーの無い config.toml で、外に出る文字列が変わっていないことを確かめる。

tests/golden/ja/ の期待値は、言語と時刻帯の設定を入れる前のコード（105562f）で RECORD_GOLDEN=1 を付けて記録した。
日本語の出力を意図して変えるときだけ記録し直す。mail.html と mail.txt は、メールの見た目を Web 版にそろえた #29 で記録し直した。config は 105562f の config.example.toml をそのまま使う。
"""

import fcntl
import json
import os
import subprocess
import tomllib
from datetime import datetime, timezone
from pathlib import Path

import pytest

import digest

TESTS = Path(__file__).resolve().parent
GOLDEN = TESTS / "golden" / "ja"
OLD_CONFIG = TESTS / "fixtures" / "config-105562f.toml"
REAL_SUMMARIZE = digest.summarize
FROZEN = datetime(2026, 12, 19, 1, 0, 0, tzinfo=timezone.utc)


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return FROZEN.astimezone(tz) if tz else FROZEN.replace(tzinfo=None)


def check_golden(name: str, actual: str) -> None:
    path = GOLDEN / name
    if os.environ.get("RECORD_GOLDEN"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(actual)
    assert actual == path.read_text(), f"{name} が変更前と違う"


def old_config() -> dict:
    cfg = tomllib.loads(OLD_CONFIG.read_text())
    cfg["mail"]["enabled"] = True
    cfg["summary"]["max_candidates"] = 2
    return cfg


TRENDS = [
    {"title": "見出しA", "summary": "要約A。", "take": "所感A。", "tweet_ids": ["3", "2"],
     "source_urls": ["https://example.com/a", "https://x.com/u/status/1"]},
    {"title": "見出しB", "summary": "要約B。", "take": "所感B。", "tweet_ids": ["2"], "source_urls": []},
]


@pytest.fixture
def claude(env, monkeypatch):
    """要約は本物の summarize を通し、claude -p だけをにせものにする。渡された指示文を prompts に残す。"""
    state = type("Claude", (), {"prompts": [], "trends": TRENDS, "fail": False})()

    def fake_run(cmd, input=None, **kwargs):
        assert cmd[:2] == ["claude", "-p"], f"想定していない外部コマンド: {cmd}"
        state.prompts.append(input)
        if state.fail:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")
        out = {"is_error": False, "structured_output": {"trends": json.loads(json.dumps(state.trends))}}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(out), stderr="")

    monkeypatch.setattr(digest, "datetime", FrozenDatetime)
    monkeypatch.setattr(digest, "summarize", REAL_SUMMARIZE)
    monkeypatch.setattr(digest.subprocess, "run", fake_run)
    env.cfg = old_config()
    return state


def collect_then_send(env) -> int:
    """3件をためてから、取得に失敗する送信の回を走らせる。見出しに警告の行と「上位 N件を要約」が出る形。"""
    env.fetches = [[1, 2, 3], RuntimeError("401 Unauthorized")]
    assert env.run("--no-summary") == 0
    env.execute("UPDATE tweets SET importance = CAST(id AS REAL)")
    env.execute("UPDATE tweets SET urls = ? WHERE id = '3'", json.dumps(["https://example.com/a"]))
    env.execute("UPDATE tweets SET quoted_text = '@q: 引用' WHERE id = '2'")
    return env.run()


def test_digest_matches_the_output_before_the_change(env, claude):
    assert collect_then_send(env) == 0

    (prompt,) = claude.prompts
    check_golden("prompt.txt", prompt)
    check_golden("discord.json", json.dumps(env.discord, ensure_ascii=False, indent=2))
    (subject, body_text, body_html), = env.mails
    check_golden("mail-subject.txt", subject)
    check_golden("mail.txt", body_text)
    check_golden("mail.html", body_html)
    assert env.discord[0]["content"].startswith("**XおすすめTLの技術トレンド** 12/19 10:00\n")
    assert subject == "XおすすめTLの技術トレンド 12/19 10:00（2トピック）"


def warnings(env) -> list[str]:
    return [p["content"] for p in env.discord if not p.get("embeds")]


def warning_scenarios(env, claude, monkeypatch) -> dict[str, list[str]]:
    """Discord に1行の警告が出る5つの場面を順に起こし、場面ごとの警告を返す。"""
    out = {}

    claude.fail = True
    env.fetches = [[1, 2]]
    assert env.run() == 1
    out["summary_failed"] = warnings(env)
    claude.fail = False

    env.discord.clear()
    env.fetches = [RuntimeError("401 Unauthorized")] * 3
    for _ in range(3):
        assert env.run("--collect") == 1
    out["collect_streak"] = warnings(env)

    env.discord.clear()
    claude.trends = []
    env.fetches = [RuntimeError("401 Unauthorized")]
    assert env.run() == 0
    out["no_trends_with_fetch_error"] = warnings(env)
    claude.trends = TRENDS

    env.discord.clear()
    env.execute("UPDATE tweets SET digest_run = NULL")

    def broken_send_email(*args):
        raise RuntimeError("mail api down")

    monkeypatch.setattr(digest, "send_email", broken_send_email)
    env.fetches = [[3]]
    assert env.run() == 0
    out["mail_failed"] = warnings(env)

    env.discord.clear()
    monkeypatch.setattr(digest, "SEND_LOCK_WAIT_SEC", 0)
    with open(digest.LOCK_PATH, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert env.run() == 1
    out["lock_timeout"] = warnings(env)

    assert all(out.values()), out
    return out


def test_warnings_match_the_output_before_the_change(env, claude, monkeypatch):
    out = warning_scenarios(env, claude, monkeypatch)
    check_golden("warnings.json", json.dumps(out, ensure_ascii=False, indent=2))
