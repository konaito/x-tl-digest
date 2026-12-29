"""[mail] to に複数の宛先を書いたときの送信と再送を、メール送信 API の手前まで本物で動かして確かめる。"""

import html
import json
import re
import urllib.error
from types import SimpleNamespace

import pytest

import digest
from conftest import FAKE_WEBHOOK

REAL_SEND_EMAIL = digest.send_email
GMAIL_ERROR = "Service invoked too many times for one day: email."
ALICE = "alice@example.com"
BOB = "bob@example.com"


class Response:
    def __init__(self, body: dict):
        self.body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


@pytest.fixture
def api(env, monkeypatch):
    """mail-api/src/Code.js の validateMail_ と同じく、to が1件のアドレスのときだけ受け付ける。refused の宛先には Gmail の送信の失敗を返す。"""
    state = SimpleNamespace(refused=set(), unreachable=set(), requests=[])

    def fake_urlopen(req, timeout):
        body = json.loads(req.data)
        state.requests.append(body)
        to = body["to"]
        if to in state.unreachable:
            raise urllib.error.URLError("timed out")
        if not re.fullmatch(r"[^\s@,]+@[^\s@,]+", to):
            return Response({"ok": False, "error": "to must be a single email address"})
        if to in state.refused:
            return Response({"ok": False, "error": GMAIL_ERROR})
        return Response({"ok": True, "messageId": f"m{len(state.requests)}", "from": "sender"})

    secrets = {digest.WEBHOOK_SERVICE: FAKE_WEBHOOK, digest.KEYCHAIN_SERVICES["mail_url"]: "https://mail.example/exec",
               digest.KEYCHAIN_SERVICES["mail_token"]: "token"}
    monkeypatch.setattr(digest, "keychain_get", lambda service: secrets[service])
    monkeypatch.setattr(digest, "send_email", REAL_SEND_EMAIL)
    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(digest.time, "sleep", lambda sec: None)
    env.cfg["mail"]["to"] = [ALICE, BOB]
    state.sent = lambda: [(r["to"], r["subject"]) for r in state.requests]
    return state


def warnings(env) -> list[str]:
    return [p["content"] for p in env.discord if not p.get("embeds")]


def pending_files() -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(digest.PENDING_DIR.glob("*.json"))]


def write_pending(name: str, **fields) -> None:
    digest.PENDING_DIR.mkdir(parents=True, exist_ok=True)
    (digest.PENDING_DIR / name).write_text(json.dumps(
        {"subject": f"subject {name}", "body_text": "t", "body_html": "h", **fields}, ensure_ascii=False,
    ))


def test_each_recipient_gets_its_own_api_call(env, api):
    env.fetches = [[1, 2]]

    assert env.run() == 0

    subject = api.requests[0]["subject"]
    assert api.sent() == [(ALICE, subject), (BOB, subject)]
    assert pending_files() == [] and warnings(env) == []
    assert env.last_run()["status"] == "posted" and env.last_run()["error"] is None


def test_one_failing_recipient_does_not_stop_the_others(env, api):
    api.refused = {ALICE}
    env.fetches = [[1, 2]]

    assert env.run() == 0

    subject = api.requests[0]["subject"]
    assert [to for to, _ in api.sent()].count(BOB) == 1 and (BOB, subject) in api.sent()
    (saved,) = pending_files()
    assert saved["to"] == [ALICE] and saved["subject"] == subject
    assert env.last_run()["status"] == "posted"
    assert env.last_run()["error"] == f"メール送信: メール送信 API が失敗を返した: {GMAIL_ERROR}"
    assert len(warnings(env)) == 1 and "メール送信失敗" in warnings(env)[0]


def test_next_send_run_resends_only_to_the_failed_recipient(env, api):
    api.refused = {ALICE}
    env.fetches = [[1, 2]]
    assert env.run() == 0
    first_text = api.requests[-1]["text"]
    api.refused = set()
    api.requests.clear()
    env.fetches = [[3]]

    assert env.run() == 0

    assert [r["to"] for r in api.requests] == [ALICE, ALICE, BOB]
    assert api.requests[0]["text"] == first_text and api.requests[1]["text"] != first_text
    assert pending_files() == []


def test_pending_written_before_multiple_recipients_is_sent_to_each_of_them(api):
    write_pending("20261219-100000.json", mail_cfg={"enabled": True, "to": [ALICE, BOB]})

    digest.resend_pending_emails({"enabled": True, "to": [ALICE]})

    assert api.sent() == [(ALICE, "subject 20261219-100000.json"), (BOB, "subject 20261219-100000.json")]
    assert pending_files() == []


def test_pending_without_recipients_goes_to_the_configured_ones(api):
    write_pending("20261125-100000.json")

    digest.resend_pending_emails({"enabled": True, "to": [ALICE, BOB]})

    assert [to for to, _ in api.sent()] == [ALICE, BOB] and pending_files() == []


def test_a_failing_recipient_is_skipped_in_later_pending_files(api):
    api.unreachable = {BOB}
    write_pending("20261218-100000.json", mail_cfg={"to": [ALICE, BOB]})
    write_pending("20261218-200000.json", mail_cfg={"to": [ALICE, BOB]})

    digest.resend_pending_emails({"to": [ALICE, BOB]})

    retries = 3
    assert api.sent() == (
        [(ALICE, "subject 20261218-100000.json")] + [(BOB, "subject 20261218-100000.json")] * retries
        + [(ALICE, "subject 20261218-200000.json")]
    )
    assert [p["to"] for p in pending_files()] == [[BOB], [BOB]]


def test_pending_keeps_only_the_unsent_recipients_if_the_resend_is_interrupted(api, monkeypatch):
    class Interrupted(BaseException):
        pass

    real_urlopen = digest.urllib.request.urlopen

    def urlopen(req, timeout):
        if json.loads(req.data)["to"] == BOB:
            raise Interrupted
        return real_urlopen(req, timeout)

    monkeypatch.setattr(digest.urllib.request, "urlopen", urlopen)
    write_pending("20261219-100000.json", mail_cfg={"to": [ALICE, BOB]})

    with pytest.raises(Interrupted):
        digest.resend_pending_emails({"to": [ALICE, BOB]})

    assert [p["to"] for p in pending_files()] == [[BOB]]


EMOJI_SUBJECT = "朝の号 \U0001F6A8"
EMOJI_TEXT = "速報 \U0001F6A8 \U00020BB7野家 ✅"
EMOJI_HTML = '<p title="\U0001F680">速報 \U0001F6A8 \U00020BB7野家 ✅ &amp;</p>'


def assert_sent_without_non_bmp(request: dict) -> None:
    for key in ("subject", "text", "html", "name"):
        assert max(request[key]) <= "\uffff", key
    assert request["subject"] == "朝の号 □"
    assert request["text"] == "速報 □ □野家 ✅"
    assert request["html"] == '<p title="&#x1F680;">速報 &#x1F6A8; &#x20BB7;野家 ✅ &amp;</p>'
    assert html.unescape(request["html"]) == html.unescape(EMOJI_HTML)


def test_characters_outside_bmp_do_not_reach_the_mail_api(env, api):
    digest.send_email({"name": "digest \U0001F4F0"}, ALICE, EMOJI_SUBJECT, EMOJI_TEXT, EMOJI_HTML)

    request, = api.requests
    assert_sent_without_non_bmp(request)
    assert request["name"] == "digest □"


def test_resending_a_saved_mail_converts_it_too(env, api):
    write_pending("20261114-171500.json", subject=EMOJI_SUBJECT, body_text=EMOJI_TEXT, body_html=EMOJI_HTML,
                  to=[ALICE], mail_cfg={"name": "digest \U0001F4F0", "to": [ALICE]})

    digest.resend_pending_emails(env.cfg["mail"])

    request, = api.requests
    assert_sent_without_non_bmp(request)
    assert pending_files() == []
