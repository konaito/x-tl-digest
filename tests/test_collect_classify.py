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


def move_send_after_the_fetched_posts(state) -> None:  # noqa: F811
    """試験は取得と送信が同じ秒に起きるので、投稿の取得、前の送信の回、受け口に入る順の時刻に並べ直す。"""
    for row in state.tweets.values():
        row["fetched_at"] = iso(state.now() - timedelta(hours=11))
        row["received_at"] = iso(state.now() - timedelta(hours=11))
    state.sends[-1]["started_at"] = iso(state.now() - timedelta(hours=10))


def fail_then_judge_after_a_send(env, state, clef) -> None:  # noqa: F811
    """投稿1は判定を通らず、投稿2は判定に失敗したまま送信の回が過ぎ、その後の取得の回で通る。"""
    clef.broken = {"2"}
    env.reject = {"1"}
    assert collect(env, 1, 2) == 0
    assert sorted(state.tweets) == ["1"], "判定前の投稿は受け口に送らない"

    assert send(env) == 0
    (line,) = warnings(env)
    assert "出さなかった" in line and "まだ送れていない投稿が1件" in line and "\n" not in line
    move_send_after_the_fetched_posts(state)

    env.execute("UPDATE tweets SET fetched_at = ? WHERE id = '2'", iso(state.now() - timedelta(hours=11)))
    clef.broken = set()
    assert collect(env) == 0
    assert state.tweets["2"]["p_tech"] == 0.9
    env.discord.clear()


def test_posts_judged_late_do_not_make_an_issue_by_themselves(env, state, clef):  # noqa: F811
    fail_then_judge_after_a_send(env, state, clef)

    assert send(env) == 0

    assert env.summaries == [] and digests(env) == []
    (line,) = warnings(env)
    assert "出さなかった" in line and "号に入れなかった投稿が1件" in line and "\n" not in line
    assert state.sends[-1]["status"] == "skipped"


def test_posts_judged_late_join_the_issue_that_has_a_new_post(env, state, clef):  # noqa: F811
    fail_then_judge_after_a_send(env, state, clef)
    assert collect(env, 3) == 0

    assert send(env) == 0

    assert [sorted(ids) for ids in env.summaries] == [["2", "3"]] and state.unsent() == ["1"]
    assert "号に入れなかった" not in header(env)


def test_a_new_post_that_did_not_pass_does_not_bring_out_the_late_posts(env, state, clef):  # noqa: F811
    fail_then_judge_after_a_send(env, state, clef)
    env.reject = {"1", "3"}
    assert collect(env, 3) == 0

    assert send(env) == 0

    assert env.summaries == []
    (line,) = warnings(env)
    assert "号に入れなかった投稿が1件" in line


def test_the_line_that_holds_back_late_posts_still_counts_the_failures(env, state, clef):  # noqa: F811
    fail_then_judge_after_a_send(env, state, clef)
    clef.broken = {"4"}
    env.reject = {"1", "3"}
    assert collect(env, 3, 4) == 0

    assert send(env) == 0

    (line,) = warnings(env)
    assert "号に入れなかった投稿が1件" in line and "まだ送れていない投稿が1件" in line and "\n" not in line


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
    fail_then_judge_after_a_send(env, state, clef)
    assert collect(env, 3) == 0

    env.summarize_error = True
    assert send(env) == 1
    env.summarize_error = False
    assert send(env) == 0

    assert [sorted(ids) for ids in env.summaries] == [["2", "3"], ["2", "3"]] and state.unsent() == ["1"]


# --- Workers AI のトークンが無い台（action） ---


@pytest.fixture
def no_token(state, monkeypatch):  # noqa: F811
    with_token = digest.keychain_get

    def keychain_get(service):
        if service == digest.CF_AI_TOKEN_SERVICE:
            raise RuntimeError("項目が無い")
        return with_token(service)

    monkeypatch.setattr(digest, "keychain_get", keychain_get)
    return state


def test_the_send_without_the_token_runs_to_the_end_without_extra_lines(env, no_token, clef):
    assert collect(env, 1, 2) == 0

    assert send(env) == 0

    assert len(digests(env)) == 1 and warnings(env) == []
    assert "警告" not in header(env) and no_token.ai_calls == []


def test_the_send_without_the_token_says_how_many_unjudged_rows_it_left(env, no_token):
    no_token.add_collect(minutes_ago=1)
    no_token.add_tweet("1")
    no_token.add_tweet("2", classified=False)

    assert send(env) == 0

    assert env.summaries == [["1"]] and warnings(env) == [] and no_token.unsent() == ["2"]
    assert "判定前の投稿が1件届いた" in header(env)


def test_the_dry_run_without_the_token_says_nothing_about_clef(env, no_token, capsys):
    no_token.add_collect(minutes_ago=1)
    no_token.add_tweet("1")

    assert env.run("--state", "remote", "--dry-run") == 0

    out = capsys.readouterr().out
    assert "XおすすめTLの技術トレンド" in out
    assert "Clef の比べ" not in out and "Traceback" not in out


def test_a_send_that_judges_by_itself_counts_its_failures(env, state, monkeypatch):  # noqa: F811
    def workers_ai(url, token, body):
        if body["state"]["author"] == "@user2":
            raise digest.ApiError("Workers AI が HTTP 500", 500)
        return {"success": True, "result": {"answers": {
            "is_tech": {"noul": 0.9}, "worth": {"noul": 0.9}, "importance": {"score": 2.0}}}}

    monkeypatch.setattr(digest, "workers_ai_request", workers_ai)
    state.add_collect(minutes_ago=1)
    state.add_tweet("1", classified=False)
    state.add_tweet("2", classified=False)

    assert send(env) == 0

    assert "Clef の判定に1件失敗した" in header(env)
