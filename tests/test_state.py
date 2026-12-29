"""[state] の受け口を使う動き。取得の回の送り出し（C1）と、受け口から読んで送る送信の回（--state remote、C2〜C6）。

受け口は fake_state.FakeState、Workers AI の REST はにせものに差し替える。決まりの正本は web/STATE_API.md。
"""

import json
import sqlite3
import tomllib
from datetime import timedelta, timezone
from pathlib import Path

import pytest

import digest
from conftest import FAKE_WEBHOOK, REPO
from fake_state import ENDPOINT, TOKEN, FakeState, fixture, iso
from test_golden_ja import TRENDS, check_golden, claude  # noqa: F401

REAL_LOAD_CONFIG = digest.load_config
CF_AI_TOKEN = "cf-ai-token-for-tests"


def digests(env) -> list[dict]:
    return [p for p in env.discord if p.get("embeds")]


def warnings(env) -> list[str]:
    return [p["content"] for p in env.discord if not p.get("embeds")]


def header(env) -> str:
    return next(p["content"] for p in reversed(env.discord) if p.get("embeds") and "content" in p)


def enable_state(env) -> None:
    # 定刻を試験の時刻の3時間前に置く。何分前の送信の回がこの定刻より前か後かを、流す時刻で変えないため。
    slot = digest.datetime.now(digest.JST) - timedelta(hours=3)
    env.cfg["state"] = {"endpoint": ENDPOINT, "source": "mac-mini", "send_times": [f"{slot:%H:%M}"]}
    env.cfg["clef"]["account_id"] = "test-account"


@pytest.fixture
def state(env, monkeypatch):
    fake = FakeState()
    fake.ai_calls = []
    enable_state(env)

    def fake_keychain_get(service):
        if service == digest.STATE_TOKEN_SERVICE:
            return TOKEN
        if service == digest.CF_AI_TOKEN_SERVICE:
            return CF_AI_TOKEN
        assert service == digest.WEBHOOK_SERVICE, f"想定していない Keychain の読み出し: {service}"
        return FAKE_WEBHOOK

    def fake_workers_ai(url, token, body):
        assert token == CF_AI_TOKEN
        assert url == "https://api.cloudflare.com/client/v4/accounts/test-account/ai/run/@cf/cloudflare/clef"
        fake.ai_calls.append(body)
        if env.clef_error:
            raise digest.ApiError("Workers AI が HTTP 500", 500)
        tid = body["state"]["author"].removeprefix("@user")
        p = 0.1 if tid in env.reject else 0.9
        return {"success": True, "errors": [], "result": {
            "answers": {"is_tech": {"noul": p}, "worth": {"noul": p}, "importance": {"score": 2.0}}}}

    def forbidden_cf(clef_cfg, row):
        raise AssertionError("受け口を使う送信の回が cf ai run を呼んだ")

    monkeypatch.setattr(digest, "keychain_get", fake_keychain_get)
    monkeypatch.setattr(digest, "state_request", fake.handle)
    monkeypatch.setattr(digest, "workers_ai_request", fake_workers_ai)
    monkeypatch.setattr(digest, "STATE_RETRY_BASE_SEC", 0)
    monkeypatch.setattr(digest, "CLEF_RETRY_BASE_SEC", 0)
    fake.forbid_cf = lambda: monkeypatch.setattr(digest, "run_clef", forbidden_cf)
    return fake


def local_columns(env, table: str) -> list[str]:
    return [r["name"] for r in env.sql(f"PRAGMA table_info({table})")]


# --- 設定が無いとき ---


def test_collect_without_state_section_sends_nothing_and_keeps_the_schema(env, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("[state] が無いのに受け口を呼んだ")

    monkeypatch.setattr(digest, "state_request", forbidden, raising=False)
    env.fetches = [[1, 2]]

    assert env.run("--collect") == 0
    assert env.run() == 0

    assert "pushed_at" not in local_columns(env, "tweets")
    assert "pushed_at" not in local_columns(env, "runs")


def exit_message(monkeypatch, *flags: str) -> str:
    monkeypatch.setattr(digest.sys, "argv", ["digest.py", *flags])
    with pytest.raises(SystemExit) as stopped:
        digest.main()
    return str(stopped.value.code)


def test_state_section_needs_an_endpoint(env, monkeypatch):
    env.cfg["state"] = {"source": "mac-mini"}

    assert "[state] に endpoint が無い" in exit_message(monkeypatch, "--collect")
    assert not digest.DB_PATH.exists()


@pytest.mark.parametrize("flags", [
    ("--no-classify",),
    ("--state", "remote", "--collect"),
    ("--state", "remote", "--no-summary"),
    ("--state-baseline", "--collect"),
])
def test_flags_that_do_not_go_together(env, flags):
    enable_state(env)

    assert env.run(*flags) == 2
    assert not digest.DB_PATH.exists()


def test_remote_send_needs_the_state_section(env, monkeypatch):
    assert "[state] が無い" in exit_message(monkeypatch, "--state", "remote")
    assert "[state] が無い" in exit_message(monkeypatch, "--state-baseline")


# --- 取得の回の送り出し（C1） ---


def test_collect_pushes_its_rows_and_its_result(env, state):
    env.fetches = [[1, 2, 3]]

    assert env.run("--collect") == 0

    run = env.last_run()
    assert state.paths() == ["POST /collects"]
    assert sorted(state.tweets) == ["1", "2", "3"]
    assert state.tweets["1"]["urls"] == [] and state.tweets["1"]["p_tech"] == 0.9
    (collect,) = state.collects
    assert collect == {
        "source": "mac-mini", "local_run_id": run["id"], "started_at": run["started_at"],
        "finished_at": run["finished_at"], "status": "collected", "fetched": 3, "inserted": 3, "classified": 3,
        "errors": [],
    }
    assert all(r["pushed_at"] for r in env.sql("SELECT pushed_at FROM tweets"))
    assert env.last_run()["pushed_at"]


def test_collect_no_classify_leaves_rows_unclassified(env, state, monkeypatch):
    def forbidden_clef(clef_cfg, row):
        raise AssertionError("--no-classify なのに判定した")

    monkeypatch.setattr(digest, "run_clef", forbidden_clef)
    env.fetches = [[1, 2]]

    assert env.run("--collect", "--no-classify") == 0

    run = env.last_run()
    assert run["status"] == "collected" and run["classified"] == 0
    assert env.sql("SELECT COUNT(*) n FROM tweets WHERE classified_at IS NULL")[0]["n"] == 2
    assert {state.tweets[t]["p_tech"] for t in ("1", "2")} == {None}
    assert state.collects[0]["classified"] == 0


def test_collect_failure_is_pushed_with_its_stage(env, state):
    env.fetches = [RuntimeError("401 Unauthorized")]

    assert env.run("--collect") == 1

    (collect,) = state.collects
    assert collect["status"] == "collect_failed"
    assert collect["errors"] == [{"stage": "TL取得", "reason": "401 Unauthorized"}]


def test_failed_push_keeps_the_exit_code_and_the_next_collect_catches_up(env, state):
    env.fetches = [[1, 2], [2, 3]]
    state.failures["POST /collects"] = [503, 503, 503]

    assert env.run("--collect") == 0

    assert state.collects == [] and state.tweets == {}
    assert env.sql("SELECT COUNT(*) n FROM tweets WHERE pushed_at IS NOT NULL")[0]["n"] == 0

    assert env.run("--collect") == 0

    first, second = [r["id"] for r in env.sql("SELECT id FROM runs ORDER BY id")]
    assert [c["local_run_id"] for c in state.collects] == [first, second]
    assert sorted(state.tweets) == ["1", "2", "3"]
    assert state.calls[-2][2] == {"collect": state.collects[0]}, "前の回の結果は1件ずつ送る"
    assert state.calls[-1][2]["collect"] == state.collects[1], "この回の結果は最後の束に付ける"


def test_an_earlier_run_the_api_rejects_does_not_block_later_pushes(env, state, capsys):
    env.fetches = [[1], [2]]
    state.failures["POST /collects"] = [503, 503, 503]
    assert env.run("--collect") == 0             # 1回目は送れない
    state.failures["POST /collects"] = [400]     # 2回目は、前の回の結果が形の誤りで断られる

    assert env.run("--collect") == 0

    first, second = [r["id"] for r in env.sql("SELECT id FROM runs ORDER BY id")]
    assert [c["local_run_id"] for c in state.collects] == [second], "断られた前の回を飛ばして、この回を送る"
    assert sorted(state.tweets) == ["1", "2"]
    assert env.sql("SELECT pushed_at FROM runs WHERE id = ?", first)[0]["pushed_at"] is not None, "次の回で送り直さない"
    assert f"受け口が取得の回 {first} を受け取らなかった" in capsys.readouterr().out


def test_push_skips_consumed_and_old_rows_and_splits_by_200(env, state):
    env.fetches = [[1], list(range(1000, 1450))]
    assert env.run() == 0                       # 送信の回が 1 を送った扱いにする
    old = iso(digest.datetime.now(timezone.utc) - timedelta(hours=40))
    env.execute("INSERT INTO tweets (id, author, text, urls, fetched_at) VALUES ('9', 'old', 'old', '[]', ?)", old)
    env.execute("INSERT INTO runs (started_at, finished_at, status, fetched) VALUES (?, ?, 'collected', 1)", old, old)

    assert env.run("--collect") == 0

    pushed = [c[2] for c in state.calls if c[1] == "/collects"]
    assert [len(p.get("tweets", [])) for p in pushed] == [200, 200, 50]
    assert "collect" in pushed[-1] and all("collect" not in p for p in pushed[:-1])
    assert "1" not in state.tweets, "送信の回が送った行は送らない"
    assert "9" not in state.tweets, "lookback_hours より前の行は送らない"
    assert len(state.collects) == 1, "lookback_hours より前の取得の回は送らない"


def test_push_splits_a_batch_that_is_too_large(env, state, monkeypatch):
    monkeypatch.setattr(digest, "STATE_PUSH_MAX_BYTES", 2000)
    env.fetches = [list(range(1, 21))]

    assert env.run("--collect") == 0

    pushed = [c[2] for c in state.calls if c[1] == "/collects"]
    assert len(pushed) > 1
    assert all(len(json.dumps(p, ensure_ascii=False).encode()) <= 2000 for p in pushed)
    assert sorted(state.tweets, key=int) == [str(i) for i in range(1, 21)]


def test_local_send_run_does_not_push(env, state):
    env.fetches = [[1, 2]]

    assert env.run() == 0

    assert state.calls == []


def test_existing_db_without_the_new_columns_still_sends_the_same(env, state):
    env.fetches = [[1, 2], [3]]
    del env.cfg["state"]
    assert env.run("--no-summary") == 0
    assert "pushed_at" not in local_columns(env, "tweets")
    enable_state(env)

    assert env.run("--collect") == 0

    assert "pushed_at" in local_columns(env, "tweets") and "pushed_at" in local_columns(env, "runs")
    assert sorted(state.tweets) == ["1", "2", "3"]
    assert len(state.collects) == 1, "[state] を足す前の回は取得の回でないので送らない"


# --- 受け口を使う送信の回（--state remote） ---


def seed(state: FakeState, ids=("1", "2", "3"), classified=True) -> None:
    state.add_collect(fetched=len(ids), inserted=len(ids), minutes_ago=50)
    for tid in ids:
        state.add_tweet(tid, classified=classified)


def test_remote_send_runs_from_the_state_rows(env, state):
    state.forbid_cf()
    seed(state, ids=("1", "2"))
    state.add_tweet("3", classified=False)
    state.add_tweet("4", classified=False)
    env.reject = {"4"}

    assert env.run("--state", "remote") == 0

    assert state.paths() == [
        "POST /sends", "GET /send-input", "PATCH /tweets", "PATCH /sends/1", "PATCH /sends/1",
    ]
    assert sorted(b["state"]["author"] for b in state.ai_calls) == ["@user3", "@user4"], "判定前の行だけを判定する"
    assert state.tweets["3"]["p_tech"] == 0.9 and state.tweets["4"]["p_tech"] == 0.1, "判定の値を書き戻す"
    (send,) = state.sends
    assert send["status"] == "posted" and send["passed"] == 3 and send["trends"] == 1
    assert send["discord_message_ids"] == ["msg1"]
    assert send["stats"] == "取得 1回・2件（新規 2件）→ 判定通過 3件 → 1トピック"
    assert state.unsent() == ["4"], "判定を通った行だけを送った扱いにする"
    assert len(digests(env)) == 1 and len(env.mails) == 1
    assert not digest.DB_PATH.exists(), "手元の DB を作らない"


def test_remote_send_matches_the_local_output(env, claude, state):
    enable_state(env)
    state.add_collect(fetched=3, inserted=3, minutes_ago=60)
    state.add_collect(status="collect_failed", minutes_ago=5,
                      errors=[{"stage": "TL取得", "reason": "401 Unauthorized"}])
    for i in (1, 2, 3):
        state.add_tweet(str(i), importance=float(i), created_at="2026-11-25T00:00:00+00:00",
                        urls=["https://example.com/a"] if i == 3 else [],
                        quoted_text="@q: 引用" if i == 2 else None)

    assert env.run("--state", "remote") == 0

    (prompt,) = claude.prompts
    check_golden("prompt.txt", prompt)
    check_golden("discord.json", json.dumps(env.discord, ensure_ascii=False, indent=2))
    (subject, body_text, body_html), = env.mails
    check_golden("mail-subject.txt", subject)
    check_golden("mail.txt", body_text)
    check_golden("mail.html", body_html)
    assert state.sends[0]["error"] == "TL取得: 401 Unauthorized"


def test_remote_send_stops_quietly_after_a_recent_send(env, state):
    seed(state)
    state.add_send("posted", minutes_ago=120)

    assert env.run("--state", "remote") == 0

    assert state.paths() == ["POST /sends"]
    assert env.discord == [] and env.summaries == []
    assert len(state.sends) == 1


def test_remote_send_warns_about_an_abandoned_send(env, state):
    seed(state)
    state.add_send("running", minutes_ago=120)

    assert env.run("--state", "remote") == 0

    assert state.sends[0]["status"] == "abandoned"
    assert "打ち切った" in header(env)
    assert state.sends[1]["status"] == "posted"


def test_remote_send_consumes_before_posting(env, state, monkeypatch):
    seed(state)
    order = []
    real_handle = state.handle

    def handle(endpoint, token, method, path, body=None):
        if body and "consume" in body:
            order.append("consume")
        return real_handle(endpoint, token, method, path, body)

    def post_discord(webhook, payload):
        order.append("discord")
        env.discord.append(payload)
        return "msg1"

    monkeypatch.setattr(digest, "state_request", handle)
    monkeypatch.setattr(digest, "post_discord", post_discord)

    assert env.run("--state", "remote") == 0

    assert order == ["consume", "discord"]


def test_remote_send_does_not_post_when_consume_fails(env, state):
    seed(state)
    state.failures["PATCH /sends"] = [503, 503, 503]

    assert env.run("--state", "remote") == 1

    assert digests(env) == []
    assert state.sends[0]["status"] == "failed"
    assert state.unsent() == ["1", "2", "3"]
    assert len(warnings(env)) == 1


def test_remote_send_releases_the_rows_when_discord_fails(env, state, monkeypatch):
    seed(state)

    def broken_post_discord(webhook, payload):
        raise RuntimeError("Discord 500: down")

    monkeypatch.setattr(digest, "post_discord", broken_post_discord)

    assert env.run("--state", "remote") == 1

    assert state.sends[0]["status"] == "failed" and "Discord送信" in state.sends[0]["error"]
    assert state.unsent() == ["1", "2", "3"], "送れなかった行は次の回に回す"


def test_remote_send_never_releases_rows_after_discord_accepted_them(env, state, monkeypatch):
    seed(state)
    real_handle = state.handle

    def handle(endpoint, token, method, path, body=None):
        if method == "PATCH" and body and body.get("status") == "posted":
            raise digest.StateError("状態の受け口が HTTP 503", 503, None)
        return real_handle(endpoint, token, method, path, body)

    monkeypatch.setattr(digest, "state_request", handle)

    assert env.run("--state", "remote") == 0

    assert len(digests(env)) == 1
    assert state.sends[0]["status"] == "running", "posted を書けなくても failed にしない"
    assert state.unsent() == []


def test_remote_send_keeps_the_rows_when_mail_saving_crashes_after_posting(env, state, monkeypatch):
    seed(state)

    def broken_send_email(*args):
        raise RuntimeError("mail api down")

    real_handle = state.handle

    def handle(endpoint, token, method, path, body=None):
        if method == "PUT":
            raise digest.StateError("状態の受け口が HTTP 400", 400, None)
        return real_handle(endpoint, token, method, path, body)

    monkeypatch.setattr(digest, "send_email", broken_send_email)
    monkeypatch.setattr(digest, "state_request", handle)

    env.run("--state", "remote")

    assert len(digests(env)) == 1
    assert state.sends[0]["status"] == "posted"
    assert state.unsent() == []


def test_remote_mail_failure_is_kept_in_the_state_and_resent(env, state, monkeypatch):
    env.cfg["mail"]["to"] = ["agent@example.com", "reader@example.com"]
    seed(state)

    def send_email(mail_cfg, to, subject, body_text, body_html):
        if to == "reader@example.com":
            raise RuntimeError("mail api down")
        env.mails.append((subject, body_text, body_html))
        return "messageId=fake"

    monkeypatch.setattr(digest, "send_email", send_email)

    assert env.run("--state", "remote") == 0

    ((kind, key),) = state.pending
    assert kind == "mail" and len(key) == len("20261219-100000")
    assert state.pending[(kind, key)]["body"]["to"] == ["reader@example.com"]
    assert state.sends[0]["status"] == "posted" and "mail api down" in state.sends[0]["error"]
    assert any("メール送信失敗" in w and key in w for w in warnings(env))

    monkeypatch.setattr(digest, "send_email", lambda mail_cfg, to, *email: env.mails.append(email) or "ok")
    state.sends[0]["started_at"] = iso(digest.datetime.now(timezone.utc) - timedelta(hours=10))
    sent_before = len(env.mails)

    assert env.run("--state", "remote") == 0

    assert state.pending == {}
    assert len(env.mails) == sent_before + 1, "届いていない宛先にだけ再送する"


def test_remote_web_failure_is_kept_in_the_state_and_resent(env, state, monkeypatch):
    env.cfg["web"] = {"enabled": True, "endpoint": "https://news.example.com/api/issues"}
    seed(state)
    posts, responses = [], [digest.WebError("Web版の API が HTTP 503: down", 503)] * 3

    def fake_post_issue(endpoint, token, issue):
        posts.append(issue["id"])
        if responses:
            raise responses.pop(0)
        return 201

    real_keychain_get = digest.keychain_get
    monkeypatch.setattr(digest, "keychain_get",
                        lambda s: "web-token" if s == digest.WEB_TOKEN_SERVICE else real_keychain_get(s))
    monkeypatch.setattr(digest, "post_issue", fake_post_issue)
    monkeypatch.setattr(digest, "WEB_RETRY_BASE_SEC", 0)

    assert env.run("--state", "remote") == 0

    ((kind, key),) = state.pending
    assert kind == "web" and state.pending[(kind, key)]["body"]["id"] == key
    assert any("Web版への送信失敗" in w for w in warnings(env))

    state.sends[0]["started_at"] = iso(digest.datetime.now(timezone.utc) - timedelta(hours=10))
    assert env.run("--state", "remote") == 0     # 送る分は無いが、未送信の号は先に再送する
    assert state.pending == {} and posts[-1] == key


def test_remote_rejected_issue_is_set_aside(env, state, monkeypatch):
    env.cfg["web"] = {"enabled": True, "endpoint": "https://news.example.com/api/issues"}
    state.pending[("web", "2026-12-18-2000")] = {"body": {"id": "2026-12-18-2000"}, "rejected": None}
    seed(state)

    def fake_post_issue(endpoint, token, issue):
        if issue["id"] == "2026-12-18-2000":
            raise digest.WebError("Web版の API が HTTP 400: bad", 400)
        return 201

    real_keychain_get = digest.keychain_get
    monkeypatch.setattr(digest, "keychain_get",
                        lambda s: "web-token" if s == digest.WEB_TOKEN_SERVICE else real_keychain_get(s))
    monkeypatch.setattr(digest, "post_issue", fake_post_issue)

    assert env.run("--state", "remote") == 0

    assert state.pending[("web", "2026-12-18-2000")]["rejected"].startswith("Web版の API が HTTP 400")


def assert_not_published(env, state, *parts: str) -> None:
    (only,) = env.discord
    assert not only.get("embeds")
    line = only["content"]
    assert "\n" not in line and "出さなかった" in line
    for part in parts:
        assert part in line
    assert env.mails == [] and env.summaries == []
    assert state.sends[-1]["status"] == "skipped"
    assert not [path for path in state.paths() if path.startswith("PUT ")]


def test_remote_send_with_nothing_new_and_a_failed_collect_says_so_in_one_line(env, state):
    state.add_collect(status="collect_failed", minutes_ago=5,
                      errors=[{"stage": "TL取得", "reason": "logged-out page shell"}])
    env.cfg["web"] = {"enabled": True, "endpoint": "https://news.example.com/api/issues"}

    assert env.run("--state", "remote") == 0

    assert_not_published(env, state, "新しい投稿が無い", "TL取得", "logged-out page shell")
    assert "logged-out page shell" in state.sends[0]["error"]
    assert state.ai_calls == []


def test_remote_send_without_passing_posts_is_skipped_with_one_line(env, state):
    state.add_collect(fetched=1, inserted=1, minutes_ago=30)
    state.add_tweet("1", p_tech=0.1, p_worth=0.1)

    assert env.run("--state", "remote") == 0

    assert_not_published(env, state, "判定を通った投稿が無い")


def test_remote_send_does_not_fill_an_issue_with_posts_from_before_the_previous_send(env, state):
    state.add_send("skipped", minutes_ago=600)
    before = iso(digest.datetime.now(timezone.utc) - timedelta(hours=11))
    state.add_tweet("1", received_at=before, fetched_at=before)
    state.add_tweet("2", received_at=before, fetched_at=before, classified=False)
    state.add_collect(fetched=2, inserted=0, minutes_ago=30)

    assert env.run("--state", "remote") == 0

    assert_not_published(env, state, "新しい投稿が無い")
    assert state.ai_calls == []


def test_remote_send_takes_only_the_posts_received_after_the_previous_send(env, state):
    state.add_send("posted", minutes_ago=600)
    state.add_tweet("1", received_at=iso(digest.datetime.now(timezone.utc) - timedelta(hours=11)))
    seed(state, ids=("2",))

    assert env.run("--state", "remote") == 0

    assert env.summaries == [["2"]]
    assert state.unsent() == ["1"]


def test_remote_send_with_a_stale_fetch_and_nothing_new_sends_one_line(env, state):
    state.add_collect(minutes_ago=300)

    assert env.run("--state", "remote") == 0

    assert_not_published(env, state, "最後に取得できたのは")


def test_remote_send_without_trends_sends_the_same_one_line(env, state):
    seed(state)
    env.no_trends = True

    assert env.run("--state", "remote") == 0

    (only,) = env.discord
    assert not only.get("embeds") and "出さなかった" in only["content"]
    assert env.mails == [] and state.sends[0]["status"] == "skipped"


def test_remote_send_still_fails_when_every_classification_fails(env, state):
    seed(state, classified=False)
    env.clef_error = True

    assert env.run("--state", "remote") == 1

    assert state.sends[0]["status"] == "failed"
    assert len(env.discord) == 1 and "Clef判定で失敗" in env.discord[0]["content"]


def test_remote_send_with_an_old_api_uses_every_unsent_row_and_logs_it(env, state, capsys):
    state.legacy = True
    state.add_send("posted", minutes_ago=600)
    state.add_tweet("1", received_at=iso(digest.datetime.now(timezone.utc) - timedelta(hours=11)))

    assert env.run("--state", "remote") == 0

    assert env.summaries == [["1"]]
    assert capsys.readouterr().out.count("previous_send_started_at を返さない") == 1


# --- 画像（#42） ---


IMAGE = "https://pbs.twimg.com/media/one.jpg"


def test_images_travel_from_the_collect_to_the_issue(env, state, monkeypatch):
    env.fetches = [[1, 2]]
    env.images = {"1": [IMAGE]}
    assert env.run("--collect", "--no-classify") == 0
    assert state.tweets["1"]["images"] == [IMAGE] and state.tweets["2"]["images"] == []

    env.cfg["web"] = {"enabled": True, "endpoint": "https://news.example.com/api/issues"}
    issues = []
    real_keychain_get = digest.keychain_get
    monkeypatch.setattr(digest, "keychain_get",
                        lambda s: "web-token" if s == digest.WEB_TOKEN_SERVICE else real_keychain_get(s))
    monkeypatch.setattr(digest, "post_issue", lambda endpoint, token, issue: issues.append(issue) or 201)
    state.tweets["2"].update({"p_tech": 0.1, "p_worth": 0.1, "classified_at": iso(state.now())})

    assert env.run("--state", "remote") == 0

    (issue,) = issues
    assert issue["topics"][0]["posts"][0]["images"] == [IMAGE]


def test_rows_without_images_from_an_old_api_still_load(env, state):
    seed(state, ids=("1",))
    assert "images" not in state.tweets["1"]

    assert env.run("--state", "remote") == 0

    assert state.sends[0]["status"] == "posted"


def test_remote_send_warns_when_the_last_fetch_is_stale(env, state):
    seed(state)
    state.collects[0]["finished_at"] = iso(digest.datetime.now(timezone.utc) - timedelta(hours=5))

    assert env.run("--state", "remote") == 0

    assert "最後に取得できたのは" in header(env)
    assert "最後に取得できたのは" in state.sends[0]["error"]


def test_remote_send_warns_when_no_fetch_ever_arrived(env, state):
    state.add_tweet("1")

    assert env.run("--state", "remote") == 0

    assert "TL取得" in header(env)


def test_remote_writeback_failure_does_not_stop_the_send(env, state):
    seed(state, classified=False)
    state.failures["PATCH /tweets"] = [503, 503, 503]

    assert env.run("--state", "remote") == 0

    assert state.sends[0]["status"] == "posted"
    assert {state.tweets[t]["classified_at"] for t in ("1", "2", "3")} == {None}


def test_remote_writeback_is_split_by_200(env, state):
    state.add_collect(fetched=450, inserted=450, minutes_ago=30)
    for i in range(1000, 1450):
        state.add_tweet(str(i), classified=False)
    env.reject = {str(i) for i in range(1003, 1450)}

    assert env.run("--state", "remote") == 0

    writes = [c[2] for c in state.calls if c[1] == "/tweets"]
    assert [len(w["classified"]) for w in writes] == [200, 200, 50]
    consumes = [c[2] for c in state.calls if c[2] and "consume" in c[2]]
    assert [len(c["consume"]) for c in consumes] == [3]


def test_remote_classify_failure_is_reported_like_the_local_one(env, state):
    seed(state, ids=("1", "2"))
    state.add_tweet("3", classified=False)
    env.clef_error = True

    assert env.run("--state", "remote") == 0

    assert "Clef判定に失敗" in header(env)
    assert state.unsent() == ["3"]


def test_remote_dry_run_only_reads(env, state, capsys):
    seed(state, ids=("1", "2", "3", "4"))

    assert env.run("--state", "remote", "--dry-run", "--no-fetch") == 0

    assert state.paths() == ["GET /send-input"]
    assert len(state.ai_calls) == 3, "判定済みの3件を判定し直して比べる"
    assert state.sends == [] and state.unsent() == ["1", "2", "3", "4"]
    assert env.discord == [] and env.mails == []
    out = capsys.readouterr().out
    assert "XおすすめTLの技術トレンド" in out and "Clef の比べ" in out


# --- Workers AI の REST ---


def test_rest_clef_reads_the_answers(monkeypatch):
    seen = []

    def fake_workers_ai(url, token, body):
        seen.append(body)
        return {"success": True, "result": {"answers": {"is_tech": {"noul": 0.8}}}}

    monkeypatch.setattr(digest, "workers_ai_request", fake_workers_ai)
    row = {"author": "a", "text": "t", "quoted_text": None, "urls": "[]"}
    clef_cfg = {"model": "@cf/cloudflare/clef", "account_id": "acc", "questions": {"q": {}}}

    answers = digest.rest_clef_runner(clef_cfg, "tok")(clef_cfg, row)

    assert answers == {"is_tech": {"noul": 0.8}}
    assert seen == [digest.clef_request(clef_cfg, row)], "本文は cf ai run と同じ"


def test_rest_clef_without_answers_fails_with_the_response(monkeypatch):
    monkeypatch.setattr(digest, "workers_ai_request", lambda url, token, body: {"success": True, "result": {"x": 1}})
    row = {"author": "a", "text": "t", "quoted_text": None, "urls": "[]"}
    clef_cfg = {"model": "@cf/cloudflare/clef", "account_id": "acc", "questions": {}}

    with pytest.raises(RuntimeError, match="answers"):
        digest.rest_clef_runner(clef_cfg, "tok")(clef_cfg, row)


def test_rest_clef_stops_every_row_after_an_auth_error(monkeypatch):
    calls = []

    def fake_workers_ai(url, token, body):
        calls.append(body)
        raise digest.ApiError("Workers AI が HTTP 401", 401)

    monkeypatch.setattr(digest, "workers_ai_request", fake_workers_ai)
    clef_cfg = {"model": "@cf/cloudflare/clef", "account_id": "acc", "questions": {}, "concurrency": 1}
    run = digest.rest_clef_runner(clef_cfg, "tok")
    row = {"author": "a", "text": "t", "quoted_text": None, "urls": "[]"}

    for _ in range(5):
        with pytest.raises(RuntimeError):
            run(clef_cfg, row)

    assert len(calls) == 1, "直らないエラーは1回で止め、残りの行は呼ばない"


def test_rest_clef_needs_the_account_id():
    with pytest.raises(RuntimeError, match="account_id"):
        digest.rest_clef_runner({"model": "@cf/cloudflare/clef", "account_id": ""}, "tok")


# --- 切り替えの基準の送信の回（C3 の baseline） ---


def test_state_baseline_marks_everything_sent_from_the_last_local_send(env, state):
    env.fetches = [[1, 2]]
    assert env.run() == 0
    last_send = env.last_run()
    state.add_tweet("7")

    assert env.run("--state-baseline") == 0

    (send,) = state.sends
    assert send["baseline"] and send["status"] == "posted" and send["started_at"] == last_send["started_at"]
    assert state.unsent() == []


def test_state_baseline_needs_a_local_send(env, state):
    assert env.run("--state-baseline") == 1
    assert state.sends == []


# --- 設定の置き場と秘密 ---


def test_config_comes_from_the_environment_when_there_is_no_file(tmp_path, monkeypatch):
    monkeypatch.setattr(digest, "ROOT", tmp_path)
    monkeypatch.setenv("X_TL_DIGEST_CONFIG", 'language = "en"\n[state]\nendpoint = "https://x.example/api/state"\n')

    assert REAL_LOAD_CONFIG()["state"]["endpoint"] == "https://x.example/api/state"

    (tmp_path / "config.toml").write_text('language = "ja"\n')
    assert REAL_LOAD_CONFIG() == {"language": "ja"}, "config.toml があればそちらを読む"


def test_missing_config_still_stops_with_the_same_message(tmp_path, monkeypatch):
    monkeypatch.setattr(digest, "ROOT", tmp_path)
    monkeypatch.delenv("X_TL_DIGEST_CONFIG", raising=False)

    with pytest.raises(SystemExit, match="config.toml がない"):
        REAL_LOAD_CONFIG()


def test_new_secrets_read_from_the_environment_without_keychain(monkeypatch):
    monkeypatch.setattr(digest, "has_keychain", lambda: False)
    monkeypatch.setenv("X_TL_DIGEST_STATE_TOKEN", "s")
    monkeypatch.setenv("X_TL_DIGEST_CF_AI_TOKEN", "c")

    assert digest.read_secret("state_token") == "s"
    assert digest.read_secret("cf_ai_token") == "c"


# --- .action/tasks.json（#16 のつなぎ目の A） ---


def test_action_tasks_match_the_agreed_shape():
    tasks = json.loads((REPO / ".action" / "tasks.json").read_text())

    assert set(tasks) == {"tasks"}
    assert set(tasks["tasks"]) == {"send", "send-dry-run"}
    send, dry = tasks["tasks"]["send"], tasks["tasks"]["send-dry-run"]
    assert send["command"] == ["uv", "run", "--frozen", "digest.py", "--state", "remote"]
    assert dry["command"] == send["command"] + ["--dry-run"]
    for task in (send, dry):
        assert set(task) == {"command", "cwd", "timeoutMinutes", "env", "claude"}
        assert task["cwd"] == "." and task["timeoutMinutes"] == 20 and task["claude"] is True
        assert set(task["env"]) <= set(digest.SECRET_ENV.values()) | {digest.CONFIG_ENV}
    assert set(send["env"]) == {
        "X_TL_DIGEST_CONFIG", "X_TL_DIGEST_DISCORD_WEBHOOK", "X_TL_DIGEST_MAIL_URL", "X_TL_DIGEST_MAIL_TOKEN",
        "X_TL_DIGEST_WEB_TOKEN", "X_TL_DIGEST_STATE_TOKEN", "X_TL_DIGEST_CF_AI_TOKEN",
    }
    assert dry["env"] == ["X_TL_DIGEST_CONFIG", "X_TL_DIGEST_STATE_TOKEN", "X_TL_DIGEST_CF_AI_TOKEN"]


def test_example_config_keeps_state_commented_out():
    cfg = tomllib.loads((REPO / "config.example.toml").read_text())
    assert "state" not in cfg, "写しただけの config.toml で受け口を使い始めない"
    assert "# [state]" in (REPO / "config.example.toml").read_text()


def test_fixtures_are_what_digest_sends():
    """web/tests/fixtures/state の C1 の例が、digest.py の作る行の形とキーが同じ。"""
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(digest.SCHEMA)
    db.execute("INSERT INTO tweets (id, author, author_name, text, quoted_text, lang, created_at, likes, retweets,"
               " views, urls, fetched_at) VALUES ('1', 'a', 'A', 't', NULL, 'ja', 'c', 1, 0, 1, '[]', 'f')")
    row = db.execute("SELECT * FROM tweets").fetchone()
    assert set(digest.state_tweet(row)) == set(fixture("c1-collects")["tweets"][0])
    db.execute("INSERT INTO runs (started_at, finished_at, status, fetched, inserted, classified) "
               "VALUES ('s', 'f', 'collected', 1, 1, 0)")
    run = db.execute("SELECT * FROM runs").fetchone()
    assert set(digest.state_collect(run, "mac-mini")) == set(fixture("c1-collects")["collect"])


# --- 戻し（#16 の論点9。受け口から手元の送信の回へ戻す） ---


def test_state_rollback_marks_what_the_remote_side_sent(env, state):
    env.fetches = [[1, 2, 3, 4], []]
    del env.cfg["state"]
    assert env.run("--collect") == 0             # 手元に4件。判定済み
    enable_state(env)
    env.execute("UPDATE tweets SET classified_at = NULL, p_tech = NULL, p_worth = NULL WHERE id IN ('3', '4')")
    assert env.run("--collect", "--no-classify") == 0   # 4件を受け口に送る（新しく取った分は無い）
    assert sorted(state.tweets) == ["1", "2", "3", "4"]
    state.tweets["1"]["send_id"] = state.tweets["2"]["send_id"] = 1   # 受け口の側が 1 と 2 を送った
    state.tweets["3"].update({"p_tech": 0.8, "p_worth": 0.7, "importance": 1.5, "classified_at": iso(state.now())})
    state.pending[("mail", "20261219-200000")] = {"body": {"subject": "s", "body_text": "t", "body_html": "h",
                                                           "to": ["agent@example.com"]}, "rejected": None}
    state.pending[("web", "2026-12-19-2000")] = {"body": {"id": "2026-12-19-2000"}, "rejected": None}

    assert env.run("--state-rollback") == 0

    marked = {r["id"]: r["digest_run"] for r in env.sql("SELECT id, digest_run FROM tweets")}
    boundary = env.last_run()
    assert boundary["status"] == "skipped"
    assert marked == {"1": boundary["id"], "2": boundary["id"], "3": None, "4": None}
    three = env.sql("SELECT p_tech, p_worth, importance FROM tweets WHERE id = '3'")[0]
    assert (three["p_tech"], three["p_worth"], three["importance"]) == (0.8, 0.7, 1.5), "受け口の判定の値を写す"
    assert env.sql("SELECT classified_at FROM tweets WHERE id = '4'")[0]["classified_at"] is None
    mail = json.loads((digest.PENDING_DIR / "20261219-200000.json").read_text())
    assert mail["to"] == ["agent@example.com"]
    assert json.loads((digest.PENDING_WEB_DIR / "2026-12-19-2000.json").read_text()) == {"id": "2026-12-19-2000"}
    assert state.pending == {}, "手元に移した控えは受け口から消す"

    env.fetches = [[]]
    env.reject = set()
    assert env.run() == 0                         # 戻した後の手元の送信の回
    assert sorted(env.summaries[-1]) == ["3", "4"], "受け口の側が送った 1 と 2 は送り直さない"


def test_state_rollback_needs_the_state_section(env, monkeypatch):
    assert "[state] が無い" in exit_message(monkeypatch, "--state-rollback")
