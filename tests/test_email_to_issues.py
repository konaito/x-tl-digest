"""tools/email_to_issues.py が、build_email の作ったメールから号を取り出せることを確かめる。"""

import json
import sys
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import digest

TESTS = Path(__file__).resolve().parent
TOOL = TESTS.parent / "tools" / "email_to_issues.py"
sys.path.insert(0, str(TOOL.parent))

import email_to_issues as tool  # noqa: E402

TOKYO = ZoneInfo("Asia/Tokyo")
TRENDS = [
    {"title": "見出し <A> & B", "summary": "要約A。\"引用\"", "take": "所感A。", "tweet_ids": ["3", "2"],
     "source_urls": ["https://example.com/a?x=1&y=2"]},
    {"title": "見出しB", "summary": "要約B。", "take": "所感B。", "tweet_ids": ["2"], "source_urls": []},
]
ROWS = {
    "3": {"id": "3", "author": "user_3", "text": "post <3> & more"},
    "2": {"id": "2", "author": "user2", "text": "post 2"},
}


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 19, 1, 1, 0, tzinfo=timezone.utc).astimezone(tz)


def build(monkeypatch, language: str, tz) -> tuple[str, str, str]:
    monkeypatch.setattr(digest, "datetime", FrozenDatetime)
    monkeypatch.setattr(digest, "LANGUAGE", language)
    monkeypatch.setattr(digest, "TZ", tz)
    return digest.build_email(TRENDS, ROWS, digest.tr("stats", runs=1, fetched=3, inserted=3,
                                                       passed=digest.tr("passed", passed=3), trends=2))


def test_golden_mail_becomes_an_issue():
    issue = tool.parse_issue((TESTS / "golden" / "ja" / "mail.html").read_text(),
                             (TESTS / "golden" / "ja" / "mail-subject.txt").read_text().strip(), TOKYO)
    assert issue["id"] == "2026-12-19-1000"
    assert issue["sent_at"] == "2026-12-19T10:00:00+09:00"
    assert issue["stats"] == "取得 1回・3件（新規 3件）→ 判定通過 3件（上位 2件を要約）→ 2トピック"
    assert (issue["language"], issue["source"]) == ("ja", "gmail")
    assert [t["title"] for t in issue["topics"]] == ["見出しA", "見出しB"]
    assert issue["topics"][0]["posts"] == [
        {"author": "user3", "url": "https://x.com/user3/status/3", "text": "post 3"},
        {"author": "user2", "url": "https://x.com/user2/status/2", "text": "post 2"},
    ]
    assert issue["topics"][0]["sources"] == ["https://example.com/a"]
    assert issue["topics"][1]["sources"] == []


@pytest.mark.parametrize("language", ["ja", "en"])
def test_build_email_round_trips(monkeypatch, language):
    subject, _, body_html = build(monkeypatch, language, TOKYO)
    issue = tool.parse_issue(body_html, subject, TOKYO)
    assert issue["id"] == "2026-12-19-1001"
    assert issue["subject"] == subject
    assert issue["title"] == digest.TEXT[language]["title"]
    assert issue["language"] == language
    for topic, trend in zip(issue["topics"], TRENDS, strict=True):
        assert (topic["title"], topic["summary"], topic["take"]) == (trend["title"], trend["summary"], trend["take"])
        assert topic["sources"] == trend["source_urls"]
        assert [p["author"] for p in topic["posts"]] == [ROWS[i]["author"] for i in trend["tweet_ids"]]
        assert [p["text"] for p in topic["posts"]] == [ROWS[i]["text"] for i in trend["tweet_ids"]]
    assert issue["topics"][0]["url"] == "https://x.com/user_3/status/3"


def test_id_is_in_japan_time_even_when_the_mail_used_another_timezone(monkeypatch):
    new_york = ZoneInfo("America/New_York")
    subject, _, body_html = build(monkeypatch, "en", new_york)
    issue = tool.parse_issue(body_html, subject, new_york)
    assert issue["sent_at"] == "2026-12-18T20:01:00-05:00"
    assert issue["id"] == "2026-12-19-1001"


def test_subject_is_rebuilt_for_html_files(monkeypatch):
    subject, _, body_html = build(monkeypatch, "ja", TOKYO)
    assert tool.parse_issue(body_html, None, TOKYO)["subject"] == subject


def test_topic_count_mismatch_stops(monkeypatch):
    subject, _, body_html = build(monkeypatch, "ja", TOKYO)
    with pytest.raises(tool.FormatError, match="件名のトピック数"):
        tool.parse_issue(body_html, subject.replace("（2トピック）", "（3トピック）"), TOKYO)


def eml(path: Path, subject: str, body_html: str, body_text: str) -> Path:
    message = EmailMessage()
    message["Subject"] = subject
    message.set_content(body_text.replace("\n", "\r\n"))
    message.add_alternative(body_html, subtype="html")
    path.write_bytes(bytes(message))
    return path


def run_tool(monkeypatch, capsys, *paths: Path) -> tuple[int, str, str]:
    monkeypatch.setattr(sys, "argv", ["email_to_issues.py", *map(str, paths)])
    code = 0
    try:
        tool.main()
    except SystemExit as e:
        code = 1 if e.code else 0
        print(e.code, file=sys.stderr)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_cli_reads_eml_files_in_time_order(monkeypatch, capsys, tmp_path):
    subject, body_text, body_html = build(monkeypatch, "ja", TOKYO)
    later = eml(tmp_path / "b.eml", subject, body_html, body_text)
    earlier = tmp_path / "a.html"
    earlier.write_text(body_html.replace("2026/12/19 10:01", "2026/12/18 20:00"))
    code, out, err = run_tool(monkeypatch, capsys, later, earlier)
    assert code == 0, err
    issues = [json.loads(line) for line in out.splitlines()]
    assert [i["id"] for i in issues] == ["2026-12-18-2000", "2026-12-19-1001"]
    assert issues[1]["subject"] == subject


def test_cli_writes_nothing_when_one_file_is_unexpected(monkeypatch, capsys, tmp_path):
    subject, body_text, body_html = build(monkeypatch, "ja", TOKYO)
    good = eml(tmp_path / "good.eml", subject, body_html, body_text)
    bad = tmp_path / "bad.html"
    bad.write_text(body_html.replace("<h1", "<h3").replace("</h1>", "</h3>"))
    code, out, err = run_tool(monkeypatch, capsys, good, bad)
    assert code == 1
    assert out == ""
    assert "bad.html" in err


def test_cli_stops_on_duplicate_ids(monkeypatch, capsys, tmp_path):
    subject, body_text, body_html = build(monkeypatch, "ja", TOKYO)
    code, out, err = run_tool(monkeypatch, capsys, eml(tmp_path / "a.eml", subject, body_html, body_text),
                              eml(tmp_path / "b.eml", subject, body_html, body_text))
    assert code == 1
    assert out == ""
    assert "2026-12-19-1001" in err
