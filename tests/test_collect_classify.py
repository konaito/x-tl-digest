"""受け口を使う取得の台が判定まで行い、判定が済んだ投稿だけを送る（#16）。"""

from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest

import digest
from fake_state import iso
from test_state import digests, header, state, warnings  # noqa: F401


@pytest.fixture
def clef(env, monkeypatch):
    fake = SimpleNamespace(broken=set(), down=False, judged=[])

    def run_clef(clef_cfg, row):
        fake.judged.append(row["id"])
        if fake.down or row["id"] in fake.broken:
            raise RuntimeError("cf ai run が3回失敗: not logged in")
        p = 0.1 if row["id"] in env.reject else 0.9
        return {"is_tech": {"noul": p}, "worth": {"noul": p}, "importance": {"score": 2.0}}

    monkeypatch.setattr(digest, "run_clef", run_clef)
    return fake


def collect(env, *ids: int) -> int:
    env.fetches = [list(ids)]
    return env.run("--collect")


def send(env) -> int:
    return env.run("--state", "remote")


def test_a_post_that_failed_is_judged_again_and_reaches_the_next_issue(env, state, clef):  # noqa: F811
    clef.broken = {"2"}
    env.reject = {"1"}
    assert collect(env, 1, 2) == 0
    assert sorted(state.tweets) == ["1"], "判定前の投稿は受け口に送らない"

    assert send(env) == 0
    (line,) = warnings(env)
    assert "出さなかった" in line and "まだ送れていない投稿が1件" in line and "\n" not in line

    clef.broken = set()
    assert collect(env) == 0
    assert state.tweets["2"]["p_tech"] == 0.9

    state.sends.clear()
    assert send(env) == 0
    assert env.summaries == [["2"]] and state.unsent() == ["1"]


def test_the_issue_header_counts_the_posts_still_waiting(env, state, clef):  # noqa: F811
    clef.broken = {"2", "3"}
    assert collect(env, 1, 2, 3) == 0
    assert collect(env) == 0

    assert send(env) == 0

    assert len(digests(env)) == 1
    assert header(env).count("まだ送れていない投稿が2件") == 1, "取得の回をまたいで足し合わせない"
    assert "今回のClef判定に失敗" not in header(env)


def test_no_count_line_once_every_post_is_judged(env, state, clef):  # noqa: F811
    clef.broken = {"2"}
    assert collect(env, 1, 2) == 0
    clef.broken = set()
    assert collect(env) == 0

    assert send(env) == 0

    assert env.summaries == [["1", "2"]] or env.summaries == [["2", "1"]]
    assert "送れていない" not in header(env)


def test_one_broken_post_alone_does_not_fail_every_collect(env, state, clef):  # noqa: F811
    clef.broken = {"1"}
    env.fetches = [[1, 2]]
    assert env.run("--collect") == 0

    for _ in range(4):
        assert collect(env) == 0

    assert env.last_run()["status"] == "collected"
    assert env.discord == [] and sorted(state.tweets) == ["2"]


def test_a_logged_out_cf_warns_once_after_three_collects(env, state, clef):  # noqa: F811
    clef.down = True

    assert [collect(env, i) for i in (1, 2, 3, 4)] == [1, 1, 1, 1]

    (line,) = warnings(env)
    assert "3回続けて失敗" in line and "Clef判定で失敗" in line and "not logged in" in line
    assert "判定の残り" not in line
    assert state.tweets == {}

    clef.down = False
    assert collect(env) == 0
    assert sorted(state.tweets) == ["1", "2", "3", "4"]


def test_the_send_after_a_logged_out_cf_says_how_many_are_waiting(env, state, clef):  # noqa: F811
    clef.down = True
    assert collect(env, 1, 2) == 1

    assert send(env) == 0

    (line,) = warnings(env)
    assert "新しい投稿が無い" in line and "Clef判定で失敗" in line and "まだ送れていない投稿が2件" in line


def test_a_post_older_than_the_lookback_is_given_up(env, state, clef):  # noqa: F811
    clef.broken = {"1"}
    assert collect(env, 1, 2) == 0
    env.execute("UPDATE tweets SET fetched_at = ? WHERE id = '1'",
                iso(digest.datetime.now(timezone.utc) - timedelta(hours=37)))
    clef.judged.clear()

    assert collect(env) == 0

    assert clef.judged == [] and sorted(state.tweets) == ["2"]
    assert send(env) == 0
    assert "送れていない" not in header(env)


def test_a_collect_that_skips_the_fetch_does_not_push_unjudged_posts(env, state, clef):  # noqa: F811
    clef.broken = {"2"}
    assert collect(env, 1, 2) == 0

    assert env.run("--collect", "--min-interval", "30") == 0

    assert sorted(state.tweets) == ["1"]


def test_a_delayed_post_survives_a_send_that_fails(env, state, clef):  # noqa: F811
    clef.broken = {"2"}
    env.reject = {"1"}
    assert collect(env, 1, 2) == 0
    assert send(env) == 0
    clef.broken = set()
    assert collect(env) == 0
    state.sends[0]["started_at"] = iso(state.now() - timedelta(hours=10))
    state.tweets["1"]["received_at"] = iso(state.now() - timedelta(hours=11))

    env.summarize_error = True
    assert send(env) == 1
    env.summarize_error = False
    assert send(env) == 0

    assert env.summaries == [["2"], ["2"]] and state.unsent() == ["1"]
