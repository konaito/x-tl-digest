"""tools/keywords_backfill.py が、Web 版の過去の号に取り決めどおりの keywords を付け、確かめてからだけ送ること。"""

import json
import subprocess
import sys
import threading
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

import digest

TOOL = Path(__file__).resolve().parent.parent / "tools" / "keywords_backfill.py"
sys.path.insert(0, str(TOOL.parent))

import keywords_backfill as tool  # noqa: E402

BASE = "https://news.example.com"
REAL_URLOPEN = urllib.request.urlopen
NOW = datetime(2026, 12, 20, 3, 0, 0)


def make_issue(issue_id: str, topics: int, keywords: list[list[str]] | None = None) -> dict:
    return {
        "id": issue_id, "sent_at": f"{issue_id[:10]}T{issue_id[11:13]}:{issue_id[13:]}:00+09:00",
        "subject": f"件名 {issue_id}", "title": "題", "stats": "統計", "language": "ja", "source": "gmail",
        "topics": [
            {"title": f"{issue_id} の見出し{j}", "url": f"https://x.com/u/status/{j}", "summary": f"要約{j}",
             "take": "所感", "posts": [{"author": "u", "url": f"https://x.com/u/status/{j}", "text": "本文"}],
             "sources": [], **({"keywords": keywords[j]} if keywords else {})}
            for j in range(topics)
        ],
    }


class Site:
    """Web 版の GET の口だけを持つにせもの。号の一覧は1ページ目に page 件を載せ、残りを next で返す。"""

    def __init__(self, issues: list[dict], keywords: object = None, page: int = 2):
        self.issues, self.keywords, self.page, self.gets = issues, keywords, page, []
        self.bodies = {i["id"]: json.dumps(i, ensure_ascii=False, indent=2).encode() + b"\n" for i in issues}

    def item(self, issue: dict) -> dict:
        return {"id": issue["id"], "topic_count": len(issue["topics"]), "json": f"{BASE}/issues/{issue['id']}.json"}

    def get(self, url: str) -> tuple[int, bytes]:
        self.gets.append(url)
        if url == f"{BASE}/api/issues?limit=100":
            first = self.issues[: self.page]
            nxt = f"{BASE}/api/issues?before={first[-1]['id']}&limit=100" if len(self.issues) > self.page else None
            return 200, json.dumps({"ok": True, "issues": [self.item(i) for i in first], "next": nxt}).encode()
        if url.startswith(f"{BASE}/api/issues?before="):
            rest = self.issues[self.page:]
            return 200, json.dumps({"ok": True, "issues": [self.item(i) for i in rest], "next": None}).encode()
        if url.startswith(f"{BASE}/api/keywords"):
            return (404, b"not found") if self.keywords is None else (200, json.dumps(self.keywords).encode())
        issue_id = url.removeprefix(f"{BASE}/issues/").removesuffix(".json")
        if issue_id in self.bodies:
            return 200, self.bodies[issue_id]
        return 404, b"not found"


class FakeClaude:
    def __init__(self, assign=None, aliases=None):
        self.assign = assign or (lambda topics: [{"i": t["i"], "keywords": ["Bun"]} for t in topics])
        self.aliases = aliases or []
        self.calls = []

    def __call__(self, name: str, prompt: str, schema: dict) -> dict:
        self.calls.append({"name": name, "prompt": prompt, "schema": schema})
        if name == "assign":
            topics = json.loads(prompt.split("トピック:\n", 1)[1])
            return {"structured_output": {"topics": self.assign(topics)}}
        assert name == "aliases"
        return {"structured_output": {"aliases": self.aliases}}


def three_issues() -> list[dict]:
    return [
        make_issue("2026-12-19-2000", 2),
        make_issue("2026-12-19-1000", 2, keywords=[["Claude Code"], []]),
        make_issue("2026-12-18-2000", 1),
    ]


def alternate(topics: list[dict]) -> list[dict]:
    return [
        {"i": t["i"], "keywords": ["ClaudeCode", "ci/cd"] if t["i"] % 2 else ["claude code", "OIDC", "AI"]}
        for t in topics
    ]


def build(tmp_path, site: Site, claude: FakeClaude, **kwargs) -> Path:
    return tool.build(BASE, tmp_path / "out", claude, get=site.get, now=NOW, **kwargs)


def read(run_dir: Path, kind: str, issue_id: str) -> dict:
    return json.loads((run_dir / kind / f"{issue_id}.json").read_text())


# --- build ---


def test_build_fills_only_issues_without_keywords_and_keeps_the_originals(tmp_path):
    site = Site(three_issues(), keywords={"ok": True, "keywords": [{"keyword": "CI/CD", "count": 4}]})
    claude = FakeClaude(assign=alternate, aliases=[{"from": "ClaudeCode", "to": "claude code"}])

    run_dir = build(tmp_path, site, claude)

    assert run_dir == tmp_path / "out" / "20261220-030000"
    assert sorted(p.name for p in (run_dir / "original").iterdir()) == sorted(f"{i}.json" for i in site.bodies)
    for issue_id, body in site.bodies.items():
        assert (run_dir / "original" / f"{issue_id}.json").read_bytes() == body
    assert sorted(p.stem for p in (run_dir / "with-keywords").iterdir()) == ["2026-12-18-2000", "2026-12-19-2000"]
    assert [t["keywords"] for t in read(run_dir, "with-keywords", "2026-12-19-2000")["topics"]] == [
        ["Claude Code", "CI/CD"], ["Claude Code", "OIDC"]]
    assert [t["keywords"] for t in read(run_dir, "with-keywords", "2026-12-18-2000")["topics"]] == [
        ["Claude Code", "CI/CD"]]
    for issue_id in ("2026-12-19-2000", "2026-12-18-2000"):
        assert tool.without_keywords(read(run_dir, "with-keywords", issue_id)) == read(run_dir, "original", issue_id)
    assert all(url.startswith(BASE) for url in site.gets)

    assign_call, alias_call = claude.calls
    assert assign_call["name"] == "assign" and alias_call["name"] == "aliases"
    assert '["CI/CD", "Claude Code"]' in assign_call["prompt"]
    assert "2026-12-19-1000 の見出し" not in assign_call["prompt"]
    assert json.loads(assign_call["prompt"].split("トピック:\n", 1)[1]) == [
        {"i": 1, "title": "2026-12-19-2000 の見出し0", "summary": "要約0"},
        {"i": 2, "title": "2026-12-19-2000 の見出し1", "summary": "要約1"},
        {"i": 3, "title": "2026-12-18-2000 の見出し0", "summary": "要約0"},
    ]

    stats = json.loads((run_dir / "report.json").read_text())
    assert {k: stats[k] for k in ("issues", "selected_issues", "skipped_issues", "topics", "distinct_keywords",
                                   "singletons", "dropped_by_rules")} == {
        "issues": 3, "selected_issues": 2, "skipped_issues": 1, "topics": 3, "distinct_keywords": 3,
        "singletons": 1, "dropped_by_rules": 1}
    assert stats["top"][0] == {"keyword": "Claude Code", "count": 3}
    assert stats["aliases_applied"] == [{"from": "claudecode", "to": "claude code"}]
    assert "## 件数の上位30語" in (run_dir / "report.md").read_text()
    assert tool.check_run(run_dir)[0] == []


def test_build_keeps_the_rules_on_every_topic(tmp_path):
    words = ["Claude Code", "claude  code", "ＣＩ／ＣＤ", "x" * 41, "", 7, "AI", "OIDC", "Bun", "Deno", "Rust", "Go"]
    site = Site([make_issue("2026-12-19-2000", 3)])
    claude = FakeClaude(assign=lambda topics: [{"i": t["i"], "keywords": words} for t in topics])

    run_dir = build(tmp_path, site, claude)

    for topic in read(run_dir, "with-keywords", "2026-12-19-2000")["topics"]:
        assert topic["keywords"] == ["Claude Code", "ＣＩ／ＣＤ", "OIDC", "Bun", "Deno"]
        assert tool.keyword_problems(topic["keywords"]) == []


def test_build_merges_spellings_that_differ_only_in_spaces_and_symbols(tmp_path):
    words = {1: ["browser_use", "Node.js"], 2: ["Browser Use", "NodeJS"], 3: ["Browser Use", "browser_use", "/loop"],
             4: ["Loop"]}
    site = Site([make_issue("2026-12-19-2000", 4)], keywords={"ok": True, "keywords": [{"keyword": "NodeJS", "count": 1}]})
    claude = FakeClaude(assign=lambda topics: [{"i": t["i"], "keywords": words[t["i"]]} for t in topics])

    run_dir = build(tmp_path, site, claude)

    topics = read(run_dir, "with-keywords", "2026-12-19-2000")["topics"]
    assert [t["keywords"] for t in topics] == [
        ["Browser Use", "NodeJS"], ["Browser Use", "NodeJS"], ["Browser Use", "/loop"], ["Loop"]]
    stats = json.loads((run_dir / "report.json").read_text())
    assert sorted((m["from"], m["to"]) for m in stats["spelling_merges"]) == [
        ("Node.js", "NodeJS"), ("browser_use", "Browser Use")]
    assert "## 空白と記号でそろえた語" in (run_dir / "report.md").read_text()


def test_build_follows_the_next_link_of_the_index(tmp_path):
    site = Site(three_issues(), page=1)

    build(tmp_path, site, FakeClaude())

    assert f"{BASE}/api/issues?before=2026-12-19-2000&limit=100" in site.gets
    assert sum(url.endswith(".json") for url in site.gets) == 3


@pytest.mark.parametrize("assign", [
    lambda topics: [{"i": t["i"], "keywords": ["Bun"]} for t in topics[:-1]],
    lambda topics: [{"i": t["i"], "keywords": ["Bun"]} for t in topics] + [{"i": 1, "keywords": ["Deno"]}],
    lambda topics: [{"i": t["i"] + 1, "keywords": ["Bun"]} for t in topics],
    lambda topics: [{"i": str(t["i"]), "keywords": ["Bun"]} for t in topics],
])
def test_build_stops_without_writing_when_claude_returns_other_topics(tmp_path, assign):
    site = Site(three_issues())

    with pytest.raises(tool.BackfillError, match="トピックの番号が入力と違う"):
        build(tmp_path, site, FakeClaude(assign=assign))

    (run_dir,) = (tmp_path / "out").iterdir()
    assert not (run_dir / "with-keywords").exists()
    assert len(list((run_dir / "original").iterdir())) == 3


def test_build_stops_when_an_issue_has_other_topics_than_the_index(tmp_path):
    site = Site(three_issues())
    site.bodies["2026-12-18-2000"] = json.dumps(make_issue("2026-12-18-2000", 2)).encode()

    with pytest.raises(tool.BackfillError, match="トピック数が一覧"):
        build(tmp_path, site, FakeClaude())


@pytest.mark.parametrize("body", [b"", b"   ", b"<html>"])
def test_build_stops_when_an_issue_cannot_be_read(tmp_path, body):
    site = Site(three_issues())
    site.bodies["2026-12-18-2000"] = body

    with pytest.raises(tool.BackfillError, match="2026-12-18-2000"):
        build(tmp_path, site, FakeClaude())


def test_build_with_nothing_to_fill_does_not_call_claude(tmp_path):
    site = Site([make_issue("2026-12-19-1000", 2, keywords=[["Claude Code"], []])])
    claude = FakeClaude()

    run_dir = build(tmp_path, site, claude)

    assert claude.calls == []
    assert not (run_dir / "with-keywords").exists()
    assert json.loads((run_dir / "report.json").read_text())["selected_issues"] == 0


def test_build_goes_on_with_the_words_in_the_issues_when_the_keyword_api_is_missing(tmp_path):
    site = Site(three_issues(), keywords=None)
    claude = FakeClaude()

    build(tmp_path, site, claude)

    assert '["Claude Code"]' in claude.calls[0]["prompt"]


def test_max_issues_picks_the_newest_issues_without_keywords(tmp_path):
    site = Site(three_issues())

    run_dir = build(tmp_path, site, FakeClaude(), max_issues=1)

    assert [p.stem for p in (run_dir / "with-keywords").iterdir()] == ["2026-12-19-2000"]


def test_aliases_ignore_unknown_targets_and_follow_chains():
    counts = tool.Counter({"ClaudeCode": 1, "Claude-Code": 1, "Claude Code": 5, "GHA": 2})
    claude = FakeClaude(aliases=[
        {"from": "ClaudeCode", "to": "Claude-Code"}, {"from": "Claude-Code", "to": "Claude Code"},
        {"from": "GHA", "to": "GitHub Actions"}, {"from": "Claude Code", "to": "claude code"},
    ])

    table = tool.find_aliases(claude, counts, lambda name, value: None)

    assert table == {"claudecode": "Claude Code", "claude-code": "Claude Code"}


def test_near_pairs_lists_words_that_may_split_the_index():
    spellings = {digest.keyword_key(w): w for w in ["Claude Code", "ClaudeCode", "Node.js", "NodeJS", "Gemini",
                                                    "Gemini CLI", "Cloudflare", "Cloudflair", "Rust", "Go", "Google",
                                                    "GMO", "GMOインターネット"]}

    pairs = {(p["a"], p["b"]): p["reason"] for p in tool.near_pairs(spellings)}

    assert pairs[("Claude Code", "ClaudeCode")] == "空白と記号を除くと同じ"
    assert pairs[("Node.js", "NodeJS")] == "空白と記号を除くと同じ"
    assert pairs[("Gemini", "Gemini CLI")] == "片方がもう片方を含む"
    assert pairs[("Cloudflair", "Cloudflare")] == "綴りが近い"
    assert pairs[("GMO", "GMOインターネット")] == "片方がもう片方を含む"
    assert ("Go", "Google") not in pairs
    assert not any("Rust" in pair for pair in pairs)


# --- check ---


@pytest.fixture
def run_dir(tmp_path):
    return build(tmp_path, Site(three_issues()), FakeClaude(assign=alternate))


def rewrite(run_dir: Path, issue_id: str, change) -> None:
    path = run_dir / "with-keywords" / f"{issue_id}.json"
    issue = json.loads(path.read_text())
    change(issue)
    path.write_text(json.dumps(issue, ensure_ascii=False))


@pytest.mark.parametrize("change, problem", [
    (lambda i: i["topics"][0].update(title="書き換えた"), "keywords 以外の項目が原本と違う"),
    (lambda i: i.update(stats="書き換えた"), "keywords 以外の項目が原本と違う"),
    (lambda i: i["topics"].pop(), "keywords 以外の項目が原本と違う"),
    (lambda i: i["topics"][0].update(keywords=["a", "b", "c", "d", "e", "f"]), "6語（最大5語）"),
    (lambda i: i["topics"][0].update(keywords=["x" * 41]), "1〜40字の文字列ではない"),
    (lambda i: i["topics"][0].update(keywords=[" "]), "1〜40字の文字列ではない"),
    (lambda i: i["topics"][0].update(keywords=["Claude Code", "claude  code"]), "照合キーが重なる"),
    (lambda i: i["topics"][0].update(keywords="Claude Code"), "keywords が配列ではない"),
])
def test_check_finds_issues_that_break_the_rules_or_differ_from_the_original(run_dir, change, problem):
    rewrite(run_dir, "2026-12-19-2000", change)

    problems, _ = tool.check_run(run_dir)

    assert any(problem in p for p in problems), problems


def test_check_finds_an_empty_file(run_dir):
    (run_dir / "with-keywords" / "2026-12-19-2000.json").write_text("")

    problems, issues = tool.check_run(run_dir)

    assert problems == ["2026-12-19-2000.json: 空"] and [i["id"] for i in issues] == ["2026-12-18-2000"]


def test_check_finds_an_original_that_already_had_keywords(run_dir):
    (run_dir / "original" / "2026-12-18-2000.json").write_text(
        json.dumps(make_issue("2026-12-18-2000", 1, keywords=[["Bun"]])))

    problems, _ = tool.check_run(run_dir)

    assert any("原本にすでに keywords がある" in p for p in problems)


# --- rename ---


def test_rename_rewrites_words_and_recounts_the_report(run_dir):
    stats = tool.rename(run_dir, [("oidc", "OpenID Connect"), ("CI/CD", "Claude Code")])

    assert [t["keywords"] for t in read(run_dir, "with-keywords", "2026-12-19-2000")["topics"]] == [
        ["Claude Code"], ["Claude Code", "OpenID Connect"]]
    assert stats["manual_renames"] == [{"from": "oidc", "to": "OpenID Connect"}, {"from": "CI/CD", "to": "Claude Code"}]
    assert stats["top"][0] == {"keyword": "Claude Code", "count": 3}
    assert stats["distinct_keywords"] == 2
    assert json.loads((run_dir / "report.json").read_text()) == stats
    assert "- oidc → OpenID Connect" in (run_dir / "report.md").read_text()
    assert tool.check_run(run_dir)[0] == []

    again = tool.rename(run_dir, [("OpenID Connect", "OIDC")])

    assert [r["to"] for r in again["manual_renames"]] == ["OpenID Connect", "Claude Code", "OIDC"]


@pytest.mark.parametrize("text", ["OIDC", "=OIDC", "OIDC=", " = "])
def test_rename_pairs_need_both_words(text):
    with pytest.raises(tool.argparse.ArgumentTypeError):
        tool.parse_pair(text)


# --- post ---


@pytest.fixture
def stub_server(monkeypatch):
    """POST /api/issues を受けて記録する、127.0.0.1 のスタブ。"""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append({"path": self.path, "auth": self.headers["Authorization"], "body": json.loads(body)})
            data = json.dumps({"ok": True, "id": received[-1]["body"]["id"], "created": False}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(digest.urllib.request, "urlopen", REAL_URLOPEN)
    monkeypatch.setattr(digest, "has_keychain", lambda: False)
    monkeypatch.setenv(digest.SECRET_ENV["web_token"], "stub-token")
    yield f"http://127.0.0.1:{server.server_port}", received
    server.shutdown()
    server.server_close()


def test_post_sends_each_checked_issue_with_the_token(run_dir, stub_server):
    base, received = stub_server

    assert tool.post(run_dir, base) == 2

    assert [r["path"] for r in received] == ["/api/issues", "/api/issues"]
    assert {r["auth"] for r in received} == {"Bearer stub-token"}
    assert [r["body"] for r in received] == [
        read(run_dir, "with-keywords", "2026-12-18-2000"), read(run_dir, "with-keywords", "2026-12-19-2000")]


def test_post_sends_nothing_when_one_issue_fails_the_check(run_dir, stub_server):
    base, received = stub_server
    rewrite(run_dir, "2026-12-19-2000", lambda i: i.update(subject="書き換えた"))

    with pytest.raises(tool.BackfillError, match="何も送っていない"):
        tool.post(run_dir, base)

    assert received == []


def test_post_sends_nothing_without_any_issue(tmp_path, stub_server):
    base, received = stub_server
    (tmp_path / "empty" / "with-keywords").mkdir(parents=True)

    with pytest.raises(tool.BackfillError, match="号が無い"):
        tool.post(tmp_path / "empty", base)

    assert received == []


# --- claude -p ---


def fake_claude_process(monkeypatch, returncode: int, stdout: str, stderr: str = "") -> list:
    cmds = []

    def run(cmd, input=None, **kwargs):
        cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(tool.subprocess, "run", run)
    return cmds


def test_claude_runner_uses_the_same_flags_as_digest(monkeypatch):
    out = {"is_error": False, "structured_output": {"topics": []}, "usage": {"output_tokens": 3}}
    cmds = fake_claude_process(monkeypatch, 0, json.dumps(out))

    assert tool.claude_runner("sonnet")("assign", "指示", tool.ASSIGN_SCHEMA) == out

    (cmd,) = cmds
    assert cmd[:4] == ["claude", "-p", "--setting-sources", "project"]
    assert json.loads(cmd[cmd.index("--json-schema") + 1]) == tool.ASSIGN_SCHEMA
    item = tool.ASSIGN_SCHEMA["properties"]["topics"]["items"]["properties"]
    assert item["keywords"]["maxItems"] == digest.KEYWORDS_MAX
    assert cmd[-2:] == ["--model", "sonnet"]


@pytest.mark.parametrize("returncode, stdout, stderr", [
    (1, json.dumps({"is_error": True, "result": "You've hit your limit · resets 5am (Asia/Tokyo)"}), ""),
    (1, "", "API Error: 429 rate_limit_error"),
    (1, "", "API Error: 529 Overloaded"),
])
def test_claude_runner_stops_on_the_usage_limit(monkeypatch, returncode, stdout, stderr):
    fake_claude_process(monkeypatch, returncode, stdout, stderr)

    with pytest.raises(tool.LimitError, match="再試行しない"):
        tool.claude_runner("sonnet")("assign", "指示", tool.ASSIGN_SCHEMA)


@pytest.mark.parametrize("returncode, stdout", [
    (1, ""),
    (0, "not json"),
    (0, json.dumps({"is_error": False, "structured_output": None, "result": "no output"})),
])
def test_claude_runner_fails_on_other_errors(monkeypatch, returncode, stdout):
    fake_claude_process(monkeypatch, returncode, stdout, "boom")

    with pytest.raises(tool.BackfillError) as e:
        tool.claude_runner("")("assign", "指示", tool.ASSIGN_SCHEMA)

    assert not isinstance(e.value, tool.LimitError)
