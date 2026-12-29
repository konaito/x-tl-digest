"""受け口を使う送信の回が、定刻より遅れて動いたときと重なったとき（#16）。"""

from datetime import datetime, timedelta

import pytest

import digest
from fake_state import iso
from test_state import digests, state, warnings  # noqa: F401


def set_clock(monkeypatch, value: str) -> None:
    current = datetime.fromisoformat(value)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return current.astimezone(tz) if tz else current.replace(tzinfo=None)

    monkeypatch.setattr(digest, "datetime", Clock)


def jst(clock: str, day: int = 30) -> str:
    return f"2026-12-{day:02d}T{clock}:00+09:00"


@pytest.fixture
def slots(env, state):  # noqa: F811
    del env.cfg["state"]["send_times"]
    return state


def send_at(env, state, monkeypatch, clock: str, *new_posts: str) -> int:
    set_clock(monkeypatch, jst(clock))
    state.add_collect(minutes_ago=1)
    for tid in new_posts:
        state.add_tweet(tid, fetched_at=iso(state.now() - timedelta(minutes=26)))
    return env.run("--state", "remote")


@pytest.mark.parametrize("now, slot", [
    (jst("10:00"), jst("10:00")),
    (jst("19:30"), jst("10:00")),
    (jst("20:00"), jst("20:00")),
    (jst("09:59"), jst("20:00", day=29)),
    (jst("00:10"), jst("20:00", day=29)),
])
def test_the_send_carries_the_start_of_its_slot(env, slots, monkeypatch, now, slot):
    set_clock(monkeypatch, now)

    assert env.run("--state", "remote") == 0

    (body,) = [b for method, path, b in slots.calls if (method, path) == ("POST", "/sends")]
    assert body == {"started_at": iso(datetime.fromisoformat(now)),
                    "slot_started_at": iso(datetime.fromisoformat(slot))}


def test_the_slots_follow_the_config(env, slots, monkeypatch):
    env.cfg["state"]["send_times"] = ["07:30"]
    set_clock(monkeypatch, jst("07:00"))

    assert env.run("--state", "remote") == 0

    assert slots.calls[0][2]["slot_started_at"] == iso(datetime.fromisoformat(jst("07:30", day=29)))


@pytest.mark.parametrize("value", [[], ["25:00"], ["10"], "10:00", [1000]])
def test_broken_send_times_stop_before_anything(env, slots, value):
    env.cfg["state"]["send_times"] = value

    assert env.run("--state", "remote") == 1
    assert slots.calls == []


def test_a_late_morning_run_does_not_swallow_the_evening_run(env, slots, monkeypatch):
    assert send_at(env, slots, monkeypatch, "19:30", "1") == 0
    assert send_at(env, slots, monkeypatch, "20:00", "2") == 0

    assert env.summaries == [["1"], ["2"]]
    assert len(digests(env)) == 2 and warnings(env) == []


def test_the_old_api_refuses_the_evening_run_and_it_says_so(env, slots, monkeypatch):
    slots.old_send_rule = True

    assert send_at(env, slots, monkeypatch, "19:30", "1") == 0
    assert send_at(env, slots, monkeypatch, "20:00", "2") == 0

    assert env.summaries == [["1"]]
    (line,) = warnings(env)
    assert "この回は送らなかった" in line and "12/30 19:30" in line and "\n" not in line


@pytest.mark.parametrize("old_rule", [False, True])
def test_two_queued_runs_minutes_apart_send_once(env, slots, monkeypatch, old_rule):
    slots.old_send_rule = old_rule

    assert send_at(env, slots, monkeypatch, "20:05", "1") == 0
    assert send_at(env, slots, monkeypatch, "20:08", "2") == 0

    assert env.summaries == [["1"]] and warnings(env) == []


@pytest.mark.parametrize("old_rule", [False, True])
def test_a_run_started_while_another_is_running_stays_quiet(env, slots, monkeypatch, old_rule):
    slots.old_send_rule = old_rule
    set_clock(monkeypatch, jst("20:00"))
    slots.add_send("running", minutes_ago=0)

    assert env.run("--state", "remote") == 0

    assert env.summaries == [] and env.discord == []


def test_a_morning_run_delayed_past_the_evening_slot_counts_as_the_evening_run(env, slots, monkeypatch):
    assert send_at(env, slots, monkeypatch, "20:05", "1") == 0
    assert send_at(env, slots, monkeypatch, "20:06", "2") == 0

    assert slots.calls[0][2]["slot_started_at"] == iso(datetime.fromisoformat(jst("20:00")))
    assert env.summaries == [["1"]] and warnings(env) == []
