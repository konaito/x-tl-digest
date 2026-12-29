"""持ち歩く Mac の取得の回。歯止め（--min-interval）、ネットの待ち、launchd の予定と登録のしかた。

launchctl はにせものに差し替え、HOME と置き場を一時ディレクトリにして install-launchd.sh を動かす。
"""

import os
import plistlib
import shutil
import subprocess
from datetime import datetime, timedelta

import pytest

import digest
from conftest import REPO
from test_state import state  # noqa: F401

INTERVAL = timedelta(minutes=30)
RUN = subprocess.run


def at(hhmm: str) -> datetime:
    return datetime.fromisoformat(f"2026-12-30T{hhmm}:00+09:00")


@pytest.mark.parametrize("last, now, due", [
    (None, "09:00", True),
    ("09:00", "09:50", True),
    ("09:25", "09:50", True),       # 30分たっていなくても、直前の枠の最初の取得は飛ばさない
    ("19:44", "19:50", True),
    ("09:50", "10:00", False),
    ("09:47", "09:50", False),      # 枠の中ですでに取った
    ("08:58", "09:00", False),      # 起きた直後の取得に続く定時
    ("12:00", "12:29", False),
    ("12:00", "12:30", True),
    ("02:00", "07:40", True),       # 寝て飛ばした分は、起きたときの1回
])
def test_fetch_is_due(last, now, due):
    assert digest.fetch_is_due(last and at(last), at(now), INTERVAL) is due


def age_last_fetch(env, minutes: int) -> None:
    value = (digest.datetime.now(digest.timezone.utc) - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    env.execute("UPDATE runs SET started_at = ?", value)


@pytest.fixture
def no_window(monkeypatch):
    monkeypatch.setattr(digest, "PRE_SEND_WINDOWS", ())


def test_a_collect_right_after_another_does_not_fetch(env, no_window):
    env.fetches = [[1], [2]]
    assert env.run("--collect", "--min-interval", "30") == 0

    assert env.run("--collect", "--min-interval", "30") == 0

    assert len(env.fetches) == 1
    assert len(env.sql("SELECT * FROM runs")) == 1, "飛ばした回は取得の回として残さない"
    age_last_fetch(env, 31)
    assert env.run("--collect", "--min-interval", "30") == 0
    assert env.fetches == []


def test_a_failed_fetch_does_not_hold_back_the_next_one(env, no_window):
    env.fetches = [RuntimeError("offline"), [1]]
    assert env.run("--collect", "--min-interval", "30") == 1

    assert env.run("--collect", "--min-interval", "30") == 0

    assert env.fetches == []


def test_a_skipped_collect_still_sends_what_the_state_has_not_received(env, state, no_window):  # noqa: F811
    env.fetches = [[1, 2], [3]]
    state.failures["POST /collects"] = [503, 503, 503]
    assert env.run("--collect", "--min-interval", "30") == 0
    assert state.tweets == {}

    assert env.run("--collect", "--min-interval", "30") == 0

    assert sorted(state.tweets) == ["1", "2"]
    assert [c["local_run_id"] for c in state.collects] == [1]
    assert len(env.fetches) == 1
    calls = len(state.calls)
    assert env.run("--collect", "--min-interval", "30") == 0
    assert len(state.calls) == calls, "送る分が無ければ受け口を呼ばない"


def test_the_collect_waits_for_the_network_before_fetching(env, monkeypatch):
    answers = [False, False, True]
    monkeypatch.setattr(digest, "network_reachable", lambda: answers.pop(0))
    monkeypatch.setattr(digest, "NETWORK_POLL_SEC", 0)
    env.fetches = [[1]]

    assert env.run("--collect", "--wait-network", "180") == 0

    assert answers == [] and env.fetches == []


def test_the_collect_tries_anyway_when_the_network_stays_down(env, monkeypatch):
    monkeypatch.setattr(digest, "network_reachable", lambda: False)
    env.fetches = [RuntimeError("offline")]

    assert env.run("--collect", "--wait-network", "0") == 1

    assert env.last_run()["status"] == "collect_failed"


@pytest.mark.parametrize("flags", [("--min-interval", "30"), ("--wait-network", "180")])
def test_the_brake_and_the_wait_are_for_collect_only(env, flags):
    assert env.run(*flags) == 2


def load_plist(name: str) -> dict:
    return plistlib.loads((REPO / "launchd" / f"{name}.plist").read_bytes())


def test_laptop_schedule():
    job = load_plist("x-tl-digest-laptop-collect")

    assert job["StartCalendarInterval"] == [{"Minute": 0}, {"Hour": 9, "Minute": 50}, {"Hour": 19, "Minute": 50}]
    assert job["RunAtLoad"] is True
    assert "--no-classify" not in job["ProgramArguments"], "判定は取得の Mac で行う"
    assert job["ProgramArguments"][-5:] == [
        "--collect", "--min-interval", "30", "--wait-network", "180"]


@pytest.fixture
def installer(tmp_path):
    root, home, bin_dir = tmp_path / "root", tmp_path / "home", tmp_path / "bin"
    shutil.copytree(REPO / "launchd", root / "launchd")
    shutil.copy(REPO / "install-launchd.sh", root)
    (home / "Library" / "LaunchAgents").mkdir(parents=True)
    bin_dir.mkdir()
    calls = tmp_path / "launchctl.log"
    for name, body in (("launchctl", f'echo "$@" >> "{calls}"\n[ "$1" != print ] || echo "state = waiting"'),
                       ("plutil", "exit 0")):
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_dir / name).chmod(0o755)
    path = f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin"
    for name in ("launchctl", "plutil"):
        assert shutil.which(name, path=path) == str(bin_dir / name), "にせものが PATH の先頭に無い"

    def install(*flags: str):
        calls.write_text("")
        proc = RUN(["/bin/sh", str(root / "install-launchd.sh"), *flags], env={"HOME": str(home), "PATH": path},
                   capture_output=True, text=True)
        agents = sorted(p.name for p in (home / "Library" / "LaunchAgents").iterdir())
        return proc, calls.read_text(), agents

    return root, home, install


def test_install_laptop_removes_the_local_send_job_and_the_default_brings_it_back(installer, monkeypatch):
    monkeypatch.setattr(digest.subprocess, "run", RUN)
    root, home, install = installer
    (root / "config.toml").write_text('[state]\nendpoint = "https://news.example.com/api/state"\n')
    both = ["local.x-tl-digest-collect.plist", "local.x-tl-digest.plist"]
    assert install()[2] == both

    proc, calls, agents = install("--laptop")

    assert proc.returncode == 0, proc.stderr
    assert agents == ["local.x-tl-digest-collect.plist"]
    assert "bootout" in calls and not [c for c in calls.splitlines() if c.startswith("bootstrap") and
                                       c.endswith("/local.x-tl-digest.plist")]
    installed = plistlib.loads((home / "Library" / "LaunchAgents" / agents[0]).read_bytes())
    assert installed["RunAtLoad"] is True and str(root) in installed["ProgramArguments"]
    assert install()[2] == both


@pytest.mark.parametrize("config", [None, "# [state]\n"])
def test_install_laptop_needs_the_state_section(installer, monkeypatch, config):
    monkeypatch.setattr(digest.subprocess, "run", RUN)
    root, _, install = installer
    if config is not None:
        (root / "config.toml").write_text(config)

    proc, calls, agents = install("--laptop")

    assert proc.returncode == 1 and calls == "" and agents == []
