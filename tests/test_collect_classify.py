"""取得の Mac は投稿を上げるだけで、判定は送信の回がまとめて受け口（POST /api/state/classify）に頼む（#16）。"""

from datetime import timedelta
from types import SimpleNamespace

import pytest

import digest
from fake_state import iso
from test_state import digests, header, state, warnings  # noqa: F401


@pytest.fixture
def judge(env, state):  # noqa: F811
    fake = SimpleNamespace(broken=set(), flaky={}, judged=[])

    def answers(post):
        tid = post["author"].removeprefix("@user")
        fake.judged.append(tid)
        if fake.flaky.get(tid):
            fake.flaky[tid] -= 1
            raise RuntimeError("3040: Capacity temporarily exceeded")
        if tid in fake.broken:
            raise RuntimeError("Workers AI の応答に answers が無い")
        p = 0.1 if tid in env.reject else 0.9
        return {"is_tech": {"noul": p}, "worth": {"noul": p}, "importance": {"score": 2.0}}

    state.judge = answers
    return fake


@pytest.fixture
def clock(monkeypatch, state):  # noqa: F811
    """digest.py の待ちと時間の上限を、実時間を待たずに確かめる時計。"""
    fake = SimpleNamespace(now=1000.0, sleeps=[])

    def sleep(seconds):
        fake.sleeps.append(seconds)
        fake.now += seconds

    fake.monotonic, fake.sleep = lambda: fake.now, sleep
    monkeypatch.setattr(digest, "time", fake)
    monkeypatch.setattr(digest, "CLASSIFY_INTERVAL_SEC", 2.5)
    monkeypatch.setattr(digest, "CLASSIFY_RETRY_WAIT_SEC", 20)
    return fake


def send(env) -> int:
    return env.run("--state", "remote")


def mac_collect(env, *ids: int) -> int:
    env.fetches = [list(ids)]
    return env.run("--collect", "--no-classify")


def hours_ago(state, hours: float) -> str:  # noqa: F811
    return iso(state.now() - timedelta(hours=hours))


def previous_send(state, **rows):  # noqa: F811
    """10時間前に始まった posted の回。その前に受け口に入った行を t<id> で足す。"""
    state.add_send("posted", minutes_ago=600)
    for name, extra in rows.items():
        state.add_tweet(name.removeprefix("t"), received_at=hours_ago(state, 11), fetched_at=hours_ago(state, 11),
                        **extra)
    state.add_collect(fetched=1, inserted=1, minutes_ago=30)


def new_posts(state, *ids: int) -> None:  # noqa: F811
    for i in ids:
        state.add_tweet(str(i), classified=False)


def classify_calls(state) -> int:  # noqa: F811
    return state.paths().count("POST /classify")


def left_over(count: int) -> str:
    return f"まだ判定できていない投稿が{count}件"


# --- どの投稿が号に入るか ---


def test_posts_taken_just_before_the_send_are_judged_and_join_that_issue(env, state, judge, monkeypatch):  # noqa: F811
    def forbidden_cf(clef_cfg, row):
        raise AssertionError("取得の Mac が cf を呼んだ")

    monkeypatch.setattr(digest, "run_clef", forbidden_cf)
    assert mac_collect(env, 1, 2) == 0
    assert [state.tweets[t]["classified_at"] for t in ("1", "2")] == [None, None], "判定前のまま上げる"

    assert send(env) == 0

    assert [sorted(ids) for ids in env.summaries] == [["1", "2"]]
    assert state.tweets["1"]["p_tech"] == 0.9 and "警告" not in header(env)


def test_a_post_that_failed_before_the_previous_send_joins_the_issue_with_a_new_post(env, state, judge):  # noqa: F811
    previous_send(state, t1={"classified": False})
    new_posts(state, 2)

    assert send(env) == 0

    assert [sorted(ids) for ids in env.summaries] == [["1", "2"]]


def test_a_post_judged_before_the_previous_send_and_left_out_stays_out(env, state, judge):  # noqa: F811
    previous_send(state, t1={"classified_at": hours_ago(state, 9.9)})
    new_posts(state, 2)

    assert send(env) == 0

    assert env.summaries == [["2"]] and state.unsent() == ["1"] and judge.judged == ["2"]


def test_a_carried_post_survives_a_send_that_fails_after_judging_it(env, state, judge):  # noqa: F811
    previous_send(state, t1={"classified": False})
    new_posts(state, 2)
    env.summarize_error = True
    assert send(env) == 1
    env.summarize_error = False
    assert state.tweets["1"]["classified_at"] is None, "失敗した回は持ち越しの判定を書かない"

    assert send(env) == 0

    assert [sorted(ids) for ids in env.summaries] == [["1", "2"], ["1", "2"]]
    assert judge.judged == ["2", "1", "1"], "新しい行の書き戻した値は判定し直さず、持ち越しは判定し直す"
    assert state.tweets["1"]["classified_at"] is not None


def test_posts_judged_late_do_not_make_an_issue_by_themselves(env, state, judge):  # noqa: F811
    previous_send(state, t1={"classified": False})

    assert send(env) == 0

    assert env.summaries == [] and digests(env) == []
    (line,) = warnings(env)
    assert "出さなかった" in line and "号に入れなかった投稿が1件" in line and "\n" not in line
    assert state.sends[-1]["status"] == "skipped"


def test_a_new_post_that_did_not_pass_does_not_bring_out_the_late_posts(env, state, judge):  # noqa: F811
    previous_send(state, t1={"classified": False})
    new_posts(state, 3)
    env.reject = {"3"}

    assert send(env) == 0

    assert env.summaries == []
    (line,) = warnings(env)
    assert "号に入れなかった投稿が1件" in line


# --- 残った件数と失敗の知らせ ---


def test_the_issue_header_counts_the_posts_still_waiting(env, state, judge):  # noqa: F811
    judge.broken = {"2", "3"}
    assert mac_collect(env, 1, 2, 3) == 0

    assert send(env) == 0

    assert len(digests(env)) == 1 and header(env).count(left_over(2)) == 1
    assert "Clef判定に失敗" not in header(env)


def test_one_broken_post_from_before_does_not_fail_the_send(env, state, judge):  # noqa: F811
    previous_send(state, t1={"classified": False})
    judge.broken = {"1"}

    assert send(env) == 0

    (line,) = warnings(env)
    assert "新しい投稿が無い" in line and left_over(1) in line and "Clef判定" not in line
    assert state.sends[-1]["status"] == "skipped" and judge.judged == ["1"] * 3


def test_a_send_that_cannot_judge_any_new_post_fails_and_says_so(env, state, judge):  # noqa: F811
    previous_send(state)
    new_posts(state, 1, 2)
    judge.broken = {"1", "2"}

    assert send(env) == 1

    (line,) = warnings(env)
    assert "Clef判定で失敗" in line and left_over(2) in line
    assert state.sends[-1]["status"] == "failed" and state.unsent() == ["1", "2"]


@pytest.mark.parametrize("status", [400, 401, 503])
def test_an_error_that_will_not_heal_stops_after_one_request(env, state, judge, status):  # noqa: F811
    previous_send(state)
    new_posts(state, *range(1, 51))
    state.failures["POST /classify"] = [status] * 9

    assert send(env) == 1

    assert classify_calls(state) == 1
    (line,) = warnings(env)
    assert "Clef判定で失敗" in line and str(status) in line and left_over(50) in line


def test_an_error_that_will_not_heal_is_reported_on_the_issue_that_still_goes_out(env, state, judge):  # noqa: F811
    previous_send(state)
    state.add_tweet("1")
    new_posts(state, 2)
    state.failures["POST /classify"] = [503] * 9

    assert send(env) == 0

    assert env.summaries == [["1"]] and classify_calls(state) == 1
    assert "今回のClef判定に失敗" in header(env) and left_over(1) in header(env)


# --- 呼び直し、間隔、時間の上限 ---


def test_a_post_over_the_rate_limit_is_tried_again_after_a_pause(env, state, judge, clock):  # noqa: F811
    previous_send(state)
    new_posts(state, 1, 2)
    judge.flaky = {"2": 2}

    assert send(env) == 0

    assert classify_calls(state) == 3
    assert [s for s in clock.sleeps if s >= 20] == [20, 40]
    assert [sorted(ids) for ids in env.summaries] == [["1", "2"]] and "警告" not in header(env)


def test_a_failed_request_is_tried_again(env, state, judge, clock):  # noqa: F811
    previous_send(state)
    new_posts(state, 1)
    state.failures["POST /classify"] = [500]

    assert send(env) == 0

    assert classify_calls(state) == 2 and env.summaries == [["1"]]


def test_three_requests_without_an_answer_end_the_round_and_the_rest_waits(env, state, judge, clock):  # noqa: F811
    previous_send(state)
    new_posts(state, *range(100, 180))
    judge.flaky = {str(i): 1 for i in range(100, 180)}

    assert send(env) == 0

    assert [s for s in clock.sleeps if s >= 20] == [20, 40], "上限超えは間を置いて呼び直す"
    assert all(t["classified_at"] for t in state.tweets.values())
    assert len(digests(env)) == 1 and "警告" not in header(env)


def test_requests_that_keep_failing_stop_after_three_rounds_of_three(env, state, judge, clock):  # noqa: F811
    previous_send(state)
    new_posts(state, *range(1, 101))
    state.failures["POST /classify"] = [500] * 99

    assert send(env) == 1

    assert classify_calls(state) == 9
    assert left_over(100) in warnings(env)[0]


def test_requests_start_at_least_2_5_seconds_apart_and_are_written_back_one_by_one(env, state, judge, clock):  # noqa: F811
    previous_send(state)
    new_posts(state, *range(1, 46))

    assert send(env) == 0

    assert [len(r["items"]) for r in state.classify_requests] == [20, 20, 5]
    assert clock.sleeps[:3] == [0.0, 2.5, 2.5]
    steps = [p for p in state.paths() if p in ("POST /classify", "PATCH /tweets")]
    assert steps == ["POST /classify", "PATCH /tweets"] * 3, "回が途中で止まっても、書き戻した分は残る"


def test_judging_stops_at_the_time_limit_and_says_how_many_are_left(env, state, judge, clock, monkeypatch):  # noqa: F811
    previous_send(state)
    new_posts(state, *range(100, 500))
    real_handle = state.handle

    def slow(endpoint, token, method, path, body=None):
        if path == "/classify":
            clock.now += 100
        return real_handle(endpoint, token, method, path, body)

    monkeypatch.setattr(digest, "state_request", slow)

    assert send(env) == 0

    assert classify_calls(state) == 7, "660秒を過ぎたら次の要求を始めない"
    assert len(digests(env)) == 1 and left_over(260) in header(env)
    assert sum(1 for t in state.tweets.values() if t["classified_at"]) == 140


def test_requests_are_split_by_size(env, state, judge, monkeypatch):  # noqa: F811
    monkeypatch.setattr(digest, "CLASSIFY_MAX_BYTES", 2000)
    previous_send(state)
    for i in range(1, 9):
        state.add_tweet(str(i), classified=False, text="長" * 200)

    assert send(env) == 0

    assert len(state.classify_requests) > 1
    assert sorted(i["id"] for r in state.classify_requests for i in r["items"]) == [str(i) for i in range(1, 9)]


def test_the_request_is_what_the_worker_takes(env, state, judge):  # noqa: F811
    previous_send(state)
    state.add_tweet("1", classified=False, quoted_text="@q: 引用", urls=["https://example.com/a"])

    assert send(env) == 0

    assert state.classify_requests == [{
        "model": "@cf/cloudflare/clef", "questions": env.cfg["clef"]["questions"],
        "items": [{"id": "1", "state": {"author": "@user1", "text": "post 1", "quoted_post": "@q: 引用",
                                        "links": ["https://example.com/a"]}}],
    }]


# --- dry-run、設定、取得の回 ---


def test_the_dry_run_judges_and_shows_the_result_without_writing(env, state, judge, capsys):  # noqa: F811
    previous_send(state)
    new_posts(state, 1)

    assert env.run("--state", "remote", "--dry-run") == 0

    assert state.paths() == ["GET /send-input", "POST /classify"]
    assert state.tweets["1"]["classified_at"] is None and len(state.sends) == 1 and env.discord == []
    out = capsys.readouterr().out
    assert "判定の結果: 1 p_tech 0.9" in out and "XおすすめTLの技術トレンド" in out


def test_a_copied_config_that_still_names_the_retired_token_is_accepted(env, state, judge):  # noqa: F811
    env.cfg["keychain"] = {"cf_ai_token": "x-tl-digest.cf-ai-token"}
    previous_send(state)
    new_posts(state, 1)

    assert send(env) == 0

    assert len(digests(env)) == 1


def test_a_collect_that_judges_with_cf_still_hands_the_failures_to_the_send(env, state, judge, monkeypatch):  # noqa: F811
    def logged_out(clef_cfg, row):
        raise RuntimeError("cf ai run が3回失敗: not logged in")

    monkeypatch.setattr(digest, "run_clef", logged_out)
    for i in (1, 2, 3):
        env.fetches = [[i]]
        assert env.run("--collect") == 1

    (line,) = warnings(env)
    assert "3回続けて失敗" in line and "not logged in" in line
    assert sorted(state.tweets) == ["1", "2", "3"]

    assert send(env) == 0

    assert sorted(env.summaries[0]) == ["1", "2", "3"]


def test_an_unjudged_post_older_than_the_lookback_is_given_up(env, state, judge):  # noqa: F811
    previous_send(state)
    state.add_tweet("1", classified=False, fetched_at=hours_ago(state, 37), received_at=hours_ago(state, 36.5))
    new_posts(state, 2)

    assert send(env) == 0

    assert judge.judged == ["2"] and env.summaries == [["2"]] and "判定できていない" not in header(env)


def test_the_line_that_holds_back_late_posts_still_counts_the_failures(env, state, judge):  # noqa: F811
    previous_send(state, t1={"classified": False})
    new_posts(state, 3, 4)
    env.reject = {"3"}
    judge.broken = {"4"}

    assert send(env) == 0

    (line,) = warnings(env)
    assert "号に入れなかった投稿が1件" in line and left_over(1) in line and "\n" not in line


def test_a_carried_post_survives_a_failed_send_within_an_hour_of_the_previous_one(env, state, judge):  # noqa: F811
    state.add_send("skipped", minutes_ago=50)
    env.cfg["state"]["send_times"] = [f"{digest.datetime.now(digest.JST) - timedelta(minutes=10):%H:%M}"]
    state.add_tweet("1", classified=False, received_at=hours_ago(state, 1), fetched_at=hours_ago(state, 1))
    new_posts(state, 2)
    env.summarize_error = True
    assert send(env) == 1
    env.summarize_error = False

    assert send(env) == 0

    assert sorted(env.summaries[-1]) == ["1", "2"]


# --- 持ち越しの判定を書き戻す時点 ---


def writes(state) -> list[list[str]]:  # noqa: F811
    return [sorted(r["id"] for r in body["classified"]) for _, path, body in state.calls if path == "/tweets"]


def test_a_carried_post_held_back_by_a_skipped_send_stays_out(env, state, judge):  # noqa: F811
    previous_send(state, t1={"classified": False})
    assert send(env) == 0
    assert state.sends[-1]["status"] == "skipped" and state.tweets["1"]["classified_at"] is not None
    state.sends[-1]["started_at"] = hours_ago(state, 4)
    new_posts(state, 2)

    assert send(env) == 0

    assert env.summaries == [["2"]] and judge.judged == ["1", "2"]


def test_a_carried_judgement_is_written_only_after_the_send_is_closed(env, state, judge):  # noqa: F811
    previous_send(state, t1={"classified": False})
    new_posts(state, 2)
    env.reject = {"1"}

    assert send(env) == 0

    assert writes(state) == [["2"], ["1"]]
    closed = next(i for i, (_, _, body) in enumerate(state.calls) if body and body.get("status") == "posted")
    assert [i for i, (_, path, _) in enumerate(state.calls) if path == "/tweets"][-1] > closed
    assert state.tweets["1"]["classified_at"] is not None and state.unsent() == ["1"]


def test_a_carried_post_stays_unjudged_when_discord_fails(env, state, judge, monkeypatch):  # noqa: F811
    previous_send(state, t1={"classified": False})
    new_posts(state, 2)
    delivered = digest.post_discord

    def down(webhook, payload):
        if payload.get("embeds"):
            raise RuntimeError("discord down")
        return delivered(webhook, payload)

    monkeypatch.setattr(digest, "post_discord", down)
    assert send(env) == 1
    assert state.tweets["1"]["classified_at"] is None
    monkeypatch.setattr(digest, "post_discord", delivered)

    assert send(env) == 0

    assert sorted(env.summaries[-1]) == ["1", "2"] and state.unsent() == []


def test_a_carried_post_stays_unjudged_when_the_send_cannot_be_closed(env, state, judge, monkeypatch):  # noqa: F811
    previous_send(state, t1={"classified": False})
    new_posts(state, 2)
    env.reject = {"1"}
    handle = digest.state_request

    def cannot_close(endpoint, token, method, path, body=None):
        if body and "status" in body:
            raise digest.StateError("状態の受け口が HTTP 503", 503)
        return handle(endpoint, token, method, path, body)

    monkeypatch.setattr(digest, "state_request", cannot_close)

    assert send(env) == 0

    assert writes(state) == [["2"]] and state.tweets["1"]["classified_at"] is None


def test_a_failed_write_of_carried_judgements_never_sends_a_post_twice(env, state, judge):  # noqa: F811
    previous_send(state, t1={"classified": False}, t2={"classified": False})
    new_posts(state, 3)
    env.reject = {"2"}
    state.failures["PATCH /tweets"] = [503] * 6

    assert send(env) == 0

    assert state.sends[-1]["status"] == "posted" and state.unsent() == ["2"]
    assert state.tweets["2"]["classified_at"] is None
    state.sends[-1]["started_at"] = hours_ago(state, 4)
    new_posts(state, 4)

    assert send(env) == 0

    assert [sorted(ids) for ids in env.summaries] == [["1", "3"], ["4"]]


def test_carried_judgements_are_written_in_batches_the_api_accepts(env, state, judge):  # noqa: F811
    previous_send(state, **{f"t{i}": {"classified": False} for i in range(1000, 1201)})
    new_posts(state, 2)

    assert send(env) == 0

    assert [len(w) for w in writes(state)] == [1, 200, 1]


def test_a_dry_run_writes_no_carried_judgement(env, state, judge):  # noqa: F811
    previous_send(state, t1={"classified": False})
    new_posts(state, 2)

    assert env.run("--state", "remote", "--dry-run", "--no-fetch") == 0

    assert writes(state) == []
