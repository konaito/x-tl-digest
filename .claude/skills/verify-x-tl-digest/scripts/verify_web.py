"""Web 版（web/、news.konaito.com）を確かめる。verify.py run web-local / web-prod から呼ぶ。

web-local: web/ の git が知っているファイルだけを使い捨てのディレクトリへ写し、手元の D1 と vite を起動して、
           作り物の号を POST し、各画面と出口を確かめる。本番と、web/.void の手元の D1 と、5317 の dev サーバーには触らない。
web-prod:  https://news.konaito.com を読むだけ。POST は token なしと違う token の2回だけで、本文は {} にする。
           Keychain の token は読まない。
"""

import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

PROD_BASE = "https://news.konaito.com"
DEV_PORT = 5317
ATOM = "{http://www.w3.org/2005/Atom}"
FEED_SIZE = 20
PAGE_SIZE = 40
USER_AGENT = "x-tl-digest-verify"
VOID_ELEMENTS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
# node_modules の中のキャッシュは、親の 5317 の dev サーバーと共有させないため写しに持たせない
NODE_MODULES_PRIVATE = {".vite", ".vite-temp", ".cache", ".mf"}
VIEWPORTS = [(390, 844), (1280, 800)]


class Node:
    def __init__(self, tag: str, attrs: list[tuple[str, str | None]], parent: "Node | None"):
        self.tag = tag
        self.attrs = {k: (v if v is not None else "") for k, v in attrs}
        self.parent = parent
        self.children: list[Node] = []

    def walk(self):
        for child in self.children:
            yield child
            yield from child.walk()

    def find(self, tag: str | None = None, attrs: dict | None = None, cls: str | None = None) -> list["Node"]:
        found = []
        for node in self.walk():
            if tag and node.tag != tag:
                continue
            if cls and cls not in node.attrs.get("class", "").split():
                continue
            if attrs and not all((k in node.attrs) if v is True else node.attrs.get(k) == v for k, v in attrs.items()):
                continue
            found.append(node)
        return found

    def first(self, tag: str | None = None, attrs: dict | None = None, cls: str | None = None) -> "Node | None":
        found = self.find(tag, attrs, cls)
        return found[0] if found else None


class TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", [], None)
        self.current = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.current)
        self.current.children.append(node)
        if tag not in VOID_ELEMENTS:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.current.children.append(Node(tag, attrs, self.current))

    def handle_endtag(self, tag):
        node = self.current
        while node is not self.root and node.tag != tag:
            node = node.parent
        if node is not self.root:
            self.current = node.parent


def parse_html(body: bytes) -> Node:
    builder = TreeBuilder()
    builder.feed(body.decode("utf-8", errors="replace"))
    builder.close()
    return builder.root


@dataclass
class Resp:
    status: int
    ctype: str
    body: bytes
    attempts: int
    error: str | None = None

    def json(self):
        try:
            return json.loads(self.body)
        except ValueError:
            return {}


class Recorder:
    def __init__(self, evid: Path, base: str):
        self.evid = evid
        self.base = base
        self.responses: list[dict] = []
        self.checks: dict[str, bool] = {}
        self.details: dict[str, object] = {}
        (evid / "responses").mkdir(parents=True, exist_ok=True)

    def check(self, name: str, ok: bool, detail: object = None) -> bool:
        if name in self.checks:
            raise ValueError(f"判定の名前が重なっている: {name}")
        self.checks[name] = bool(ok)
        if not ok:
            self.details[name] = detail
        print(f"{'PASS' if ok else 'FAIL'} {name}", flush=True)
        return bool(ok)

    def fetch(self, label: str, path: str, method: str = "GET", body: bytes | None = None,
              auth: str | None = None, auth_kind: str = "none", timeout: float = 30) -> Resp:
        headers = {"User-Agent": USER_AGENT}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if auth is not None:
            headers["Authorization"] = f"Bearer {auth}"
        attempts = 2 if method == "GET" else 1
        resp = Resp(0, "", b"", 0)
        for attempt in range(1, attempts + 1):
            request = urllib.request.Request(self.base + path, data=body, method=method, headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=timeout) as r:
                    resp = Resp(r.status, r.headers.get_content_type(), r.read(), attempt)
                break
            except urllib.error.HTTPError as e:
                resp = Resp(e.code, e.headers.get_content_type(), e.read(), attempt)
                break
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                resp = Resp(0, "", b"", attempt, repr(e))
        ext = {"text/html": "html", "application/json": "json", "application/atom+xml": "xml",
               "text/markdown": "md", "text/plain": "txt"}.get(resp.ctype, "bin")
        name = f"{len(self.responses) + 1:03d}-{re.sub(r'[^A-Za-z0-9.-]+', '_', label)}.{ext}"
        (self.evid / "responses" / name).write_bytes(resp.body)
        self.responses.append({"label": label, "method": method, "path": path, "auth": auth_kind,
                               "status": resp.status, "content_type": resp.ctype, "attempts": resp.attempts,
                               "error": resp.error, "file": f"responses/{name}"})
        return resp


def expect(rec: Recorder, label: str, resp: Resp, status: int, ctype: str) -> bool:
    ok = rec.check(f"{label}: 状態コードが {status}", resp.status == status, {"status": resp.status, "error": resp.error})
    return rec.check(f"{label}: content-type が {ctype}", resp.ctype == ctype, resp.ctype) and ok


def expect_page(rec: Recorder, label: str, resp: Resp, page: str, status: int = 200) -> Node:
    expect(rec, label, resp, status, "text/html")
    tree = parse_html(resp.body)
    body = tree.first("body")
    rec.check(f"{label}: body[data-page={page}]", body is not None and body.attrs.get("data-page") == page,
              body.attrs.get("data-page") if body else None)
    rec.check(f"{label}: h1 が1つある", len(tree.find("h1")) == 1, len(tree.find("h1")))
    return tree


def check_index(rec: Recorder, label: str, resp: Resp, expected_ids: list[str] | None = None,
                expected_topics: dict[str, int] | None = None) -> tuple[list[str], str | None]:
    tree = expect_page(rec, label, resp, "index")
    lists = tree.find(attrs={"data-role": "issue-list", "data-count": True})
    rows = tree.find(attrs={"data-issue-id": True, "data-topic-count": True})
    ids = [r.attrs["data-issue-id"] for r in rows]
    count = lists[0].attrs["data-count"] if lists else None
    rec.check(f"{label}: issue-list の data-count が行の数", len(lists) == 1 and count == str(len(rows)),
              {"data-count": count, "rows": len(rows)})
    rec.check(f"{label}: 号が新しい順に重なりなく並ぶ", ids == sorted(set(ids), reverse=True), ids)
    days = tree.find(attrs={"data-date": True})
    dates = [d.attrs["data-date"] for d in days]
    per_day = [[a.attrs["data-issue-id"] for a in d.find(attrs={"data-issue-id": True})] for d in days]
    rec.check(f"{label}: section.day が新しい日から並び、各行がその日の号",
              dates == sorted(set(dates), reverse=True) and sum(map(len, per_day)) == len(rows)
              and all(i.startswith(d) for d, day_ids in zip(dates, per_day) for i in day_ids),
              {"dates": dates, "per_day": per_day})
    topic_counts = {r.attrs["data-issue-id"]: r.attrs["data-topic-count"] for r in rows}
    rec.check(f"{label}: 各行の data-topic-count が整数", all(v.isdigit() for v in topic_counts.values()), topic_counts)
    if expected_ids is not None:
        rec.check(f"{label}: 並ぶ号が POST した号と同じ", ids == expected_ids, {"got": ids, "expected": expected_ids})
    if expected_topics is not None:
        got = {k: int(v) for k, v in topic_counts.items() if k in expected_topics and v.isdigit()}
        rec.check(f"{label}: 行の data-topic-count が号の topic の数", got == expected_topics,
                  {"got": got, "expected": expected_topics})
    older = tree.find(attrs={"data-nav": "older-page"})
    return ids, (older[0].attrs.get("href") if older else None)


def check_issue_page(rec: Recorder, label: str, resp: Resp, issue: dict, older: str | None, newer: str | None) -> None:
    tree = expect_page(rec, label, resp, "issue")
    topics = issue["topics"]
    html = tree.first("html")
    rec.check(f"{label}: html の lang が号の language", html is not None and html.attrs.get("lang") == issue["language"],
              html.attrs.get("lang") if html else None)
    box = tree.find(attrs={"data-issue-id": issue["id"], "data-topic-count": True, "data-source": True})
    rec.check(f"{label}: data-topic-count と data-source が号の JSON と同じ",
              len(box) == 1 and box[0].attrs["data-topic-count"] == str(len(topics))
              and box[0].attrs["data-source"] == issue["source"],
              [b.attrs for b in box])
    times = [t.attrs["datetime"] for t in tree.find("time", {"datetime": True})]
    rec.check(f"{label}: time[datetime] に sent_at がある", issue["sent_at"] in times, times)
    toc = tree.find(attrs={"data-role": "toc"})
    rec.check(f"{label}: 目次 [data-role=toc] の li が topic の数", len(toc) == 1 and len(toc[0].find("li")) == len(topics),
              len(toc[0].find("li")) if toc else None)
    articles = tree.find(attrs={"data-topic": True})
    numbers = [a.attrs["data-topic"] for a in articles]
    rec.check(f"{label}: article[data-topic] が 1 から topic の数まで", numbers == [str(i) for i in range(1, len(topics) + 1)],
              numbers)
    mismatches = []
    for number, (article, topic) in enumerate(zip(articles, topics), 1):
        roles = {role: article.find(attrs={"data-role": role}) for role in ("summary", "take", "posts", "sources")}
        want = {"summary": True, "take": bool(topic["take"]), "posts": bool(topic["posts"]), "sources": bool(topic["sources"])}
        got = {role: len(nodes) == 1 for role, nodes in roles.items()}
        links = {role: [a.attrs.get("href") for a in roles[role][0].find("a")] if roles[role] else []
                 for role in ("posts", "sources")}
        want_links = {"posts": [post["url"] for post in topic["posts"]], "sources": list(topic["sources"])}
        heading = any(node.tag in ("h2", "h3") for node in article.walk())
        if got != want or links != want_links or not heading:
            mismatches.append({"topic": number, "want": want, "got": got, "links": links, "want_links": want_links,
                               "heading": heading})
    rec.check(f"{label}: 各トピックの見出し、summary、take、posts と sources の a の href が号の JSON と合う",
              not mismatches, mismatches)
    older_links = [a.attrs.get("href") for a in tree.find(attrs={"data-nav": "older"})]
    newer_links = [a.attrs.get("href") for a in tree.find(attrs={"data-nav": "newer"})]
    rec.check(f"{label}: 前の号のリンクが {older or 'ない'}", older_links == ([f"/issues/{older}"] if older else []), older_links)
    rec.check(f"{label}: 次の号のリンクが {newer or 'ない'}", newer_links == ([f"/issues/{newer}"] if newer else []), newer_links)


def check_issue_json(rec: Recorder, label: str, resp: Resp, expected: dict | None = None) -> dict | None:
    expect(rec, label, resp, 200, "application/json")
    try:
        data = resp.json()
    except ValueError:
        data = None
    rec.check(f"{label}: 本文が号の JSON", isinstance(data, dict) and isinstance(data.get("topics"), list),
              type(data).__name__)
    if expected is not None:
        rec.check(f"{label}: POST した号と同じ", data == expected, {"got": data, "expected": expected})
    return data if isinstance(data, dict) else None


def check_markdown(rec: Recorder, label: str, resp: Resp, issue: dict) -> None:
    expect(rec, label, resp, 200, "text/markdown")
    lines = resp.body.decode("utf-8", errors="replace").splitlines()
    h2 = [line for line in lines if line.startswith("## ")]
    rec.check(f"{label}: # の見出しが1行目、## の見出しが topic の数",
              bool(lines) and lines[0].startswith("# ") and len(h2) == len(issue["topics"]),
              {"first": lines[:1], "h2": len(h2), "topics": len(issue["topics"])})


def check_feed(rec: Recorder, label: str, resp: Resp, base: str, expected_ids: list[str] | None,
               latest: str | None) -> None:
    expect(rec, label, resp, 200, "application/atom+xml")
    try:
        root = ET.fromstring(resp.body)
    except ET.ParseError as e:
        rec.check(f"{label}: XML として読める Atom の feed", False, repr(e))
        return
    rec.check(f"{label}: XML として読める Atom の feed", root.tag == f"{ATOM}feed", root.tag)
    entries = root.findall(f"{ATOM}entry")
    ids = [e.findtext(f"{ATOM}id") for e in entries]
    links_ok = all(
        any(link.get("rel") == "alternate" and link.get("type") == "text/html" and link.get("href") == e.findtext(f"{ATOM}id")
            for link in e.findall(f"{ATOM}link"))
        and e.findtext(f"{ATOM}title") and e.findtext(f"{ATOM}updated")
        for e in entries
    )
    issue_ids = [i.removeprefix(f"{base}/issues/") for i in ids if i and i.startswith(f"{base}/issues/")]
    rec.check(f"{label}: entry の id が {base}/issues/<id> で新しい順、title と updated と html の link がある",
              len(issue_ids) == len(ids) and issue_ids == sorted(issue_ids, reverse=True) and links_ok, ids)
    if expected_ids is not None:
        rec.check(f"{label}: entry が最新 {FEED_SIZE} 号まで", issue_ids == expected_ids[:FEED_SIZE],
                  {"got": issue_ids, "expected": expected_ids[:FEED_SIZE]})
    else:
        rec.check(f"{label}: entry が1件以上 {FEED_SIZE} 件以下", 1 <= len(entries) <= FEED_SIZE, len(entries))
    if latest:
        rec.check(f"{label}: 最初の entry が最新の号", bool(issue_ids) and issue_ids[0] == latest, issue_ids[:1])


def check_llms(rec: Recorder, label: str, resp: Resp, base: str, ids: list[str]) -> None:
    expect(rec, label, resp, 200, "text/plain")
    text = resp.body.decode("utf-8", errors="replace")
    missing = [i for i in ids if f"{base}/issues/{i}.md" not in text]
    rec.check(f"{label}: # の見出しで始まり、一覧の API と号の .md の URL がある",
              text.startswith("# ") and f"{base}/api/issues" in text and not missing, {"missing": missing})


def check_api_list(rec: Recorder, label: str, resp: Resp, base: str, expected_ids: list[str] | None) -> list[str]:
    expect(rec, label, resp, 200, "application/json")
    try:
        data = resp.json()
    except ValueError:
        data = {}
    issues = data.get("issues") if isinstance(data, dict) else None
    ids = [i.get("id") for i in issues] if isinstance(issues, list) else []
    rec.check(f"{label}: ok が true で、号が新しい順、url が {base}/issues/<id>",
              data.get("ok") is True and bool(ids) and ids == sorted(ids, reverse=True)
              and all(i.get("url") == f"{base}/issues/{i.get('id')}" for i in issues),
              {"ok": data.get("ok") if isinstance(data, dict) else None, "ids": ids})
    if expected_ids is not None:
        rec.check(f"{label}: 号が POST した号と同じ", ids == expected_ids, {"got": ids, "expected": expected_ids})
    return ids


def check_api_paging(rec: Recorder, label: str, base: str, ids: list[str]) -> None:
    data = rec.fetch(f"{label} limit=1", "/api/issues?limit=1").json()
    nxt = data.get("next")
    rec.check(f"{label}: limit=1 で1件と next が返る",
              len(data.get("issues", [])) == 1 and data["issues"][0]["id"] == ids[0]
              and nxt == f"{base}/api/issues?before={ids[0]}&limit=1",
              {"issues": [i.get("id") for i in data.get("issues", [])], "next": nxt})
    if nxt and nxt.startswith(base):
        data2 = rec.fetch(f"{label} next", nxt.removeprefix(base)).json()
        rec.check(f"{label}: next をたどると2番目の号", [i.get("id") for i in data2.get("issues", [])] == ids[1:2],
                  [i.get("id") for i in data2.get("issues", [])])
    bad = rec.fetch(f"{label} before=bad", "/api/issues?before=bad")
    expect(rec, f"{label}: before の形の誤り", bad, 400, "application/json")


def check_search(rec: Recorder, label: str, resp: Resp, expected: dict[str, list[int]] | None,
                 must_include: tuple[str, int] | None = None) -> None:
    tree = expect_page(rec, label, resp, "search")
    results = tree.find(attrs={"data-role": "search-results", "data-count": True})
    sections = results[0].find(attrs={"data-issue-id": True}) if results else []
    found = {s.attrs["data-issue-id"]: [int(li.attrs["data-topic"]) for li in s.find(attrs={"data-topic": True})]
             for s in sections}
    order = [s.attrs["data-issue-id"] for s in sections]
    count = results[0].attrs["data-count"] if results else None
    rec.check(f"{label}: data-count が号の数で、号が新しい順", len(results) == 1 and count == str(len(sections))
              and order == sorted(order, reverse=True), {"data-count": count, "order": order})
    if expected is not None:
        rec.check(f"{label}: ヒットした号とトピックが仕込んだとおり", found == expected and order == list(expected),
                  {"got": found, "expected": expected})
        rec.check(f"{label}: 0件のときだけ data-role=empty が出る",
                  bool(tree.find(attrs={"data-role": "empty"})) == (not expected), None)
    if must_include is not None:
        issue_id, topic = must_include
        rec.check(f"{label}: {issue_id} のトピック {topic} がヒットする", topic in found.get(issue_id, []), found)


def check_bad_search(rec: Recorder, label: str, resp: Resp) -> None:
    tree = expect_page(rec, label, resp, "search", status=400)
    rec.check(f"{label}: data-role=search-problem が出て、結果が0", bool(tree.find(attrs={"data-role": "search-problem"}))
              and bool(tree.find(attrs={"data-role": "search-results", "data-count": "0"})), None)


def check_not_found(rec: Recorder, missing_id: str) -> None:
    page = rec.fetch("issue missing html", f"/issues/{missing_id}")
    expect_page(rec, f"無い号 /issues/{missing_id}", page, "not-found", status=404)
    as_json = rec.fetch("issue missing json", f"/issues/{missing_id}.json")
    expect(rec, f"無い号 /issues/{missing_id}.json", as_json, 404, "application/json")
    as_md = rec.fetch("issue missing md", f"/issues/{missing_id}.md")
    rec.check(f"無い号 /issues/{missing_id}.md: 状態コードが 404", as_md.status == 404, as_md.status)


STATE_ROUTES = [
    ("POST", "/api/state/collects"), ("GET", "/api/state/send-input"), ("POST", "/api/state/sends"),
    ("PATCH", "/api/state/sends/1"), ("PUT", "/api/state/pending/mail/20261219-100000"),
    ("DELETE", "/api/state/pending/mail/20261219-100000"), ("PATCH", "/api/state/tweets"),
]


def check_state_unauthorized(rec: Recorder, other_token: str, note: str) -> None:
    """状態の受け口の7口が、token なしと受け口のものでない token で 401 を返す。本文は {} で、D1 には届かない。"""
    for method, path in STATE_ROUTES:
        for kind, token in (("none", None), ("wrong", other_token)):
            resp = rec.fetch(f"state {kind} {method} {path}", path, method=method,
                             body=None if method == "GET" else b"{}", auth=token, auth_kind=kind)
            expect(rec, f"{method} {path}（token {'なし' if kind == 'none' else note}）", resp, 401, "application/json")


def check_unauthorized(rec: Recorder, body: bytes, wrong_token: str, note: str) -> None:
    for kind, token in (("none", None), ("wrong", wrong_token)):
        resp = rec.fetch(f"post {kind} token", "/api/issues", method="POST", body=body, auth=token, auth_kind=kind)
        expect(rec, f"POST /api/issues（token {'なし' if kind == 'none' else '違い'}、{note}）", resp, 401, "application/json")


def screenshots(rec: Recorder, session: str, pages: list[tuple[str, str]]) -> list[str]:
    shots_dir = rec.evid / "screenshots"
    shots_dir.mkdir(exist_ok=True)
    log = rec.evid / "agent-browser.log"
    taken = []

    def ab(*args: str, timeout: float = 90) -> subprocess.CompletedProcess:
        proc = subprocess.run(["agent-browser", "--session", session, *args], capture_output=True, text=True,
                              timeout=timeout)
        with log.open("a") as f:
            f.write(f"$ agent-browser --session {session} {' '.join(args)}\nexit={proc.returncode}\n{proc.stdout}{proc.stderr}\n")
        return proc

    for width, height in VIEWPORTS:
        for name, path in pages:
            label = f"ブラウザ {name} 幅{width}"
            opened = ab("open", rec.base + path)
            ab("set", "viewport", str(width), str(height))
            shot = shots_dir / f"{name}-{width}.png"
            ab("screenshot", "--full", str(shot))
            state = ab("eval", "JSON.stringify({page: document.body.dataset.page, "
                               "overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth, "
                               "width: window.innerWidth})")
            try:
                seen = json.loads(state.stdout.strip().splitlines()[-1])
                seen = json.loads(seen) if isinstance(seen, str) else seen
            except (ValueError, IndexError):
                seen = {"raw": state.stdout, "stderr": state.stderr}
            if not isinstance(seen, dict):
                seen = {"raw": seen}
            rec.check(f"{label}: 開けてスクショが残った", opened.returncode == 0 and shot.exists() and shot.stat().st_size > 0,
                      {"exit": opened.returncode, "stderr": opened.stderr[-500:]})
            rec.check(f"{label}: 画面の幅が {width} で、横にはみ出さない",
                      seen.get("width") == width and seen.get("overflow") == 0, seen)
            if shot.exists():
                taken.append(str(shot))
    return taken


def close_browser(session: str, evid: Path) -> int:
    proc = subprocess.run(["agent-browser", "--session", session, "close"], capture_output=True, text=True, timeout=60)
    with (evid / "agent-browser.log").open("a") as f:
        f.write(f"$ agent-browser --session {session} close\nexit={proc.returncode}\n{proc.stdout}{proc.stderr}\n")
    return proc.returncode


def listening_pids(port: int) -> list[int]:
    out = subprocess.run(["lsof", "-nP", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"], capture_output=True, text=True).stdout
    return sorted(int(p) for p in out.split())


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def source_state(repo: Path) -> dict:
    git = ["git", "--no-optional-locks", "-C", str(repo)]
    return {
        "commit": subprocess.check_output([*git, "log", "-1", "--format=%h %s"], text=True).strip(),
        "web_status": subprocess.check_output([*git, "status", "--short", "--", "web"], text=True).splitlines(),
    }


def sent_at_id(sent_at: str) -> str:
    jst = datetime.fromisoformat(sent_at).astimezone(timezone.utc).timestamp() + 9 * 3600
    return datetime.fromtimestamp(jst, timezone.utc).strftime("%Y-%m-%d-%H%M")


def topic(slug: str, title: str, summary: str = "", take: str = "", posts: list[str] = (), sources: int = 0) -> dict:
    return {
        "title": title,
        "url": f"https://example.com/{slug}",
        "summary": summary,
        "take": take,
        "posts": [{"author": f"author{i}", "url": f"https://example.com/{slug}/post/{i}", "text": text}
                  for i, text in enumerate(posts, 1)],
        "sources": [f"https://example.com/{slug}/source/{i}" for i in range(1, sources + 1)],
    }


def issue(sent_at: str, language: str, source: str, topics: list[dict]) -> dict:
    title = "XおすすめTLの技術トレンド" if language == "ja" else "Tech trends on your X timeline"
    return {
        "id": sent_at_id(sent_at),
        "sent_at": sent_at,
        "subject": f"{title} ({len(topics)})",
        "title": title,
        "stats": f"verify fixture, {len(topics)} topics",
        "language": language,
        "source": source,
        "topics": topics,
    }


MARK = "zqxmark"
FIXTURE_A = issue("2026-12-01T10:00:41+09:00", "ja", "gmail", [
    topic("a1", "ExampleDB 2.0 が公開", summary=f"ベクトル検索が標準で入った。{MARK} を含む要約。", take="所感。",
          posts=["ExampleDB 2.0 を試した。"], sources=2),
    topic("a2", "空のトピック"),
])
FIXTURE_B = issue("2026-12-01T11:00:00Z", "ja", "digest", [
    topic("b1", "SampleCLI 1.5", summary="JSON 出力モードが入った。", take="便利。",
          posts=["SampleCLI を入れた。postonlyword を含む投稿。", "2件目の投稿。"], sources=1),
    topic("b2", "所感だけのトピック", take=f"所感に {MARK} を含む。"),
    topic("b3", "古い版のトピック", summary="oldmark を含む要約。", take="上書きで消える所感。", sources=1),
])
FIXTURE_B2 = {**FIXTURE_B, "subject": "XおすすめTLの技術トレンド (4)", "topics": [
    *FIXTURE_B["topics"][:2],
    topic("b3", "新しい版のトピック", summary="書き換えた要約。", take="書き換えた所感。", sources=1),
    topic("b4", "足したトピック", summary=f"updatedmark と、大文字の {MARK.upper()} を含む要約。", posts=["足した投稿。"]),
]}
FIXTURE_C = issue("2026-12-02T08:15:00+09:00", "en", "digest", [
    topic("c1", f"ExampleOS {MARK} release", summary="Summary in English.", take="Take in English.",
          posts=["An English post."], sources=1),
])


def filler(minute: int) -> dict:
    return issue(f"2026-11-01T10:{minute:02d}:00+09:00", "ja", "digest",
                 [topic(f"f{minute}", f"ページ送り用の号 {minute}")])


def body_of(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode()


def copy_web(repo: Path, scratch: Path) -> list[str]:
    listed = subprocess.check_output(["git", "--no-optional-locks", "-C", str(repo), "ls-files", "-co", "--exclude-standard",
                                      "-z", "--", "web"])
    copied = []
    for rel in filter(None, listed.decode().split("\0")):
        src = repo / rel
        if not src.is_file():
            continue
        dst = scratch / rel.removeprefix("web/")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append(rel)
    modules = scratch / "node_modules"
    modules.mkdir()
    for entry in (repo / "web" / "node_modules").iterdir():
        if entry.name not in NODE_MODULES_PRIVATE:
            (modules / entry.name).symlink_to(entry)
    return copied


def stop_server(proc: subprocess.Popen) -> dict:
    result = {"pid": proc.pid}
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        result["signal"] = "SIGTERM"
    except ProcessLookupError:
        result["signal"] = "already exited"
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=15)
        result["signal"] = "SIGKILL"
    deadline = time.time() + 15
    while time.time() < deadline:
        alive = subprocess.run(["pgrep", "-g", str(proc.pid)], capture_output=True, text=True).stdout.split()
        if not alive:
            break
        time.sleep(0.5)
    result["group_left"] = subprocess.run(["pgrep", "-g", str(proc.pid)], capture_output=True, text=True).stdout.split()
    return result


def wait_ready(server: subprocess.Popen, base: str, seconds: float = 90) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline and server.poll() is None:
        try:
            with urllib.request.urlopen(base + "/", timeout=5) as r:
                if r.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(1)
    return False


def start_local(repo: Path, scratch: Path, evid: Path, rec: Recorder, summary: dict, token: str,
                extra_env: dict[str, str] | None = None) -> subprocess.Popen | None:
    if not rec.check("使い捨てのディレクトリが空で始まる", not any(scratch.iterdir()), str(scratch)):
        return None
    summary["copied"] = copy_web(repo, scratch)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLOUDFLARE_", "NEWS_"))}
    migrate = subprocess.run(["bunx", "void", "db", "migrate"], cwd=scratch, env=env, capture_output=True,
                             text=True, timeout=180)
    (evid / "migrate.log").write_text(f"exit={migrate.returncode}\n{migrate.stdout}{migrate.stderr}")
    d1_files = sorted(str(p.relative_to(scratch)) for p in (scratch / ".void").rglob("*.sqlite")) \
        if (scratch / ".void").exists() else []
    summary["migrate"] = {"exit": migrate.returncode, "d1_files": d1_files}
    if not rec.check("void db migrate が使い捨てのディレクトリの .void に手元の D1 を作る",
                     migrate.returncode == 0 and any("/d1/" in f for f in d1_files), summary["migrate"]):
        return None
    (scratch / ".env").write_text(f"NEWS_API_TOKEN={token}\n" + "".join(f"{k}={v}\n" for k, v in (extra_env or {}).items()))
    (scratch / ".env").chmod(0o600)
    (scratch / "verify.vite.config.ts").write_text(
        'import { mergeConfig } from "vite";\nimport base from "./vite.config.ts";\n\n'
        'export default mergeConfig(base, { cacheDir: ".vite-cache" });\n')
    port = free_port()
    if not rec.check("使い捨てのポートが 5317 でない", port != DEV_PORT, port):
        return None
    cmd = ["bunx", "vite", "--config", "verify.vite.config.ts", "--port", str(port), "--strictPort"]
    (evid / "command.txt").write_text(
        f"cwd={scratch}\nbunx void db migrate\n{' '.join(cmd)}\n"
        ".env: NEWS_API_TOKEN=<実行ごとの乱数 64 文字。証拠には残さない>\n")
    server = subprocess.Popen(cmd, cwd=scratch, env=env, stdout=(evid / "server.log").open("w"),
                              stderr=subprocess.STDOUT, start_new_session=True)
    rec.base = f"http://127.0.0.1:{port}"
    summary["server"] = {"pid": server.pid, "port": port, "command": cmd}
    summary["server"]["ready"] = wait_ready(server, rec.base)
    rec.check("vite が使い捨てのポートで立ち、/ が 200 を返す", summary["server"]["ready"], server.poll())
    return server


def drive_local(rec: Recorder, summary: dict, session: str, token: str, wrong: str) -> None:
    base = rec.base
    empty = rec.fetch("index empty", "/")
    check_index(rec, "空の一覧 /", empty, expected_ids=[])
    rec.check("空の一覧 /: data-role=empty が出る", bool(parse_html(empty.body).find(attrs={"data-role": "empty"})))

    check_unauthorized(rec, body_of(FIXTURE_A), wrong, "正しい号")
    check_state_unauthorized(rec, token, "NEWS_API_TOKEN の値。STATE_API_TOKEN は置いていない")
    gone = rec.fetch("issue A after 401", f"/issues/{FIXTURE_A['id']}.json")
    rec.check("401 の POST では号ができていない", gone.status == 404, gone.status)
    not_json = rec.fetch("post not json", "/api/issues", method="POST", body=b"not json", auth=token, auth_kind="right")
    expect(rec, "POST /api/issues（本文が JSON でない）", not_json, 400, "application/json")
    shape = rec.fetch("post id mismatch", "/api/issues", method="POST", body=body_of({**FIXTURE_A, "id": "2026-12-01-1001"}),
                      auth=token, auth_kind="right")
    expect(rec, "POST /api/issues（id が sent_at と合わない）", shape, 400, "application/json")
    rec.check("POST /api/issues（id が sent_at と合わない）: problems に id がある",
              any(p.get("path") == "id" for p in shape.json().get("problems", [])), shape.body[:500].decode(errors="replace"))
    empty_obj = rec.fetch("post empty object", "/api/issues", method="POST", body=b"{}", auth=token, auth_kind="right")
    expect(rec, "POST /api/issues（{}）", empty_obj, 400, "application/json")

    for name, fixture in (("A", FIXTURE_A), ("B", FIXTURE_B), ("C", FIXTURE_C)):
        created = rec.fetch(f"post {name}", "/api/issues", method="POST", body=body_of(fixture), auth=token,
                            auth_kind="right")
        expect(rec, f"POST /api/issues（新しい号 {name}）", created, 201, "application/json")
        rec.check(f"POST /api/issues（新しい号 {name}）: created が true で id が返る",
                  created.json() == {"ok": True, "id": fixture["id"], "created": True},
                  created.body[:300].decode(errors="replace"))

    check_search(rec, "上書き前の検索 oldmark", rec.fetch("search oldmark before", "/search?q=oldmark"), {FIXTURE_B["id"]: [3]})
    again = rec.fetch("post B again", "/api/issues", method="POST", body=body_of(FIXTURE_B2), auth=token, auth_kind="right")
    expect(rec, "POST /api/issues（同じ id の号 B を上書き）", again, 200, "application/json")
    rec.check("POST /api/issues（同じ id の号 B を上書き）: created が false",
              again.json() == {"ok": True, "id": FIXTURE_B["id"], "created": False}, again.body[:300].decode(errors="replace"))

    issues = [FIXTURE_C, FIXTURE_B2, FIXTURE_A]
    ids = [i["id"] for i in issues]
    check_index(rec, "一覧 /", rec.fetch("index", "/"), expected_ids=ids,
                expected_topics={i["id"]: len(i["topics"]) for i in issues})
    for position, fixture in enumerate(issues):
        newer = ids[position - 1] if position > 0 else None
        older = ids[position + 1] if position + 1 < len(ids) else None
        path = f"/issues/{fixture['id']}"
        check_issue_page(rec, f"号のページ {path}", rec.fetch(f"issue {fixture['id']}", path), fixture, older, newer)
        check_issue_json(rec, f"{path}.json", rec.fetch(f"issue {fixture['id']} json", f"{path}.json"), fixture)
        check_markdown(rec, f"{path}.md", rec.fetch(f"issue {fixture['id']} md", f"{path}.md"), fixture)
    check_not_found(rec, "2026-01-01-0000")
    check_feed(rec, "/feed.xml", rec.fetch("feed", "/feed.xml"), base, ids, ids[0])
    check_llms(rec, "/llms.txt", rec.fetch("llms", "/llms.txt"), base, ids)
    check_api_list(rec, "/api/issues", rec.fetch("api list", "/api/issues"), base, ids)
    check_api_paging(rec, "/api/issues のページ送り", base, ids)
    check_search(rec, f"検索 {MARK}", rec.fetch("search mark", f"/search?q={MARK}"),
                 {FIXTURE_C["id"]: [1], FIXTURE_B["id"]: [2, 4], FIXTURE_A["id"]: [1]})
    check_search(rec, "上書き後の検索 oldmark", rec.fetch("search oldmark after", "/search?q=oldmark"), {})
    check_search(rec, "上書き後の検索 updatedmark", rec.fetch("search updatedmark", "/search?q=updatedmark"),
                 {FIXTURE_B["id"]: [4]})
    check_search(rec, "投稿の本文だけにある語 postonlyword", rec.fetch("search postonly", "/search?q=postonlyword"), {})
    check_bad_search(rec, "1文字の検索", rec.fetch("search one char", "/search?q=z"))
    expect_page(rec, "q なしの検索", rec.fetch("search blank", "/search"), "search")

    summary["screenshots"] = screenshots(rec, session, [("index", "/"), ("issue-latest", f"/issues/{ids[0]}")])

    fillers = [filler(m) for m in range(38)]
    statuses = [rec.fetch(f"post filler {f['id']}", "/api/issues", method="POST", body=body_of(f), auth=token,
                          auth_kind="right").status for f in fillers]
    rec.check("ページ送り用の号 38 件の POST が全部 201", statuses == [201] * len(fillers), statuses)
    all_ids = ids + sorted((f["id"] for f in fillers), reverse=True)
    _, older_href = check_index(rec, "41 号のときの一覧 /", rec.fetch("index 41", "/"), expected_ids=all_ids[:PAGE_SIZE])
    rec.check("41 号のときの一覧 /: a[data-nav=older-page] が 40 番目の号より前を指す",
              older_href == f"/?before={all_ids[PAGE_SIZE - 1]}", older_href)
    if older_href:
        _, after = check_index(rec, "2ページ目の一覧", rec.fetch("index page 2", older_href), expected_ids=all_ids[PAGE_SIZE:])
        rec.check("2ページ目の一覧: older-page が無い", after is None, after)
    check_feed(rec, "41 号のときの /feed.xml", rec.fetch("feed 41", "/feed.xml"), base, all_ids, all_ids[0])


def attempt(rec: Recorder, name: str, step) -> None:
    try:
        ok, detail = step()
    except Exception:
        ok, detail = False, traceback.format_exc()
    rec.check(name, ok, detail)


def guarded(rec: Recorder, drive) -> None:
    try:
        drive()
    except BaseException as error:
        rec.check("台本が例外なく最後まで走った", False, traceback.format_exc())
        if not isinstance(error, Exception):
            raise
    else:
        rec.check("台本が例外なく最後まで走った", True)


def file_states(roots: list[Path]) -> dict[str, list]:
    return {str(f): [f.stat().st_mtime, f.stat().st_size]
            for root in roots if root.exists() for f in sorted(root.rglob("*")) if f.is_file()}


def run_local(repo: Path, evid: Path) -> int:
    watched = [repo / "web" / ".void" / "v3" / "d1", *(repo / "web" / "node_modules" / ".vite").glob("deps*")]
    files_before = file_states(watched)
    summary: dict = {"scenario": "web-local", "evidence": str(evid), "source": source_state(repo),
                     "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "port_5317_listeners_before": listening_pids(DEV_PORT)}
    rec = Recorder(evid, "")
    scratch = Path(tempfile.mkdtemp(prefix="xtl-web-verify-"))
    session = f"xtl-verify-{evid.name.lower()}"
    token = secrets.token_hex(32)
    state: dict = {"server": None, "browser": False}

    def drive() -> None:
        state["server"] = start_local(repo, scratch, evid, rec, summary, token)
        if state["server"] is not None and summary["server"]["ready"]:
            state["browser"] = True
            drive_local(rec, summary, session, token, secrets.token_hex(32))

    try:
        guarded(rec, drive)
    finally:
        server = state["server"]
        if server is not None:
            def stop():
                summary["server_stop"] = stop_server(server)
                return not summary["server_stop"]["group_left"], summary["server_stop"]
            attempt(rec, "止めた後、vite のプロセスグループが残っていない", stop)
            attempt(rec, "止めた後、使い捨てのポートが空いている",
                    lambda: (listening_pids(summary["server"]["port"]) == [], summary["server"]["port"]))
        if state["browser"]:
            attempt(rec, "agent-browser のセッションを閉じた", lambda: (close_browser(session, evid) == 0, session))
        shutil.rmtree(scratch, ignore_errors=True)
        rec.check("使い捨てのディレクトリが消えている", not scratch.exists(), str(scratch))
        attempt(rec, "証拠のどのファイルにも手元の token が残っていない", lambda: (
            not (leaked := [str(f) for f in evid.rglob("*") if f.is_file() and token.encode() in f.read_bytes()]), leaked))
        files_after = file_states(watched)
        summary["port_5317_listeners_after"] = listening_pids(DEV_PORT)
        summary["web_files_changed_during_run"] = sorted(
            f for f in set(files_before) | set(files_after) if files_before.get(f) != files_after.get(f))
        summary["web_files_watched"] = len(files_before)
        write_summary(evid, summary, rec)
    return exit_code(rec)


def drive_prod(rec: Recorder, summary: dict, session: str) -> None:
    ids = check_api_list(rec, "/api/issues?limit=3", rec.fetch("api list", "/api/issues?limit=3"), PROD_BASE, None)
    if not rec.check("本番に号が2件以上ある", len(ids) >= 2, ids):
        return
    latest = ids[0]
    summary["latest"] = latest
    index_ids, older_href = check_index(rec, "一覧 /", rec.fetch("index", "/"))
    rec.check("一覧 /: 先頭の号が API の新しい順と同じ", index_ids[:len(ids)] == ids, {"index": index_ids[:3], "api": ids})
    if len(index_ids) == PAGE_SIZE:
        rec.check("一覧 /: 40 号あるので older-page が最後の行より前を指す", older_href == f"/?before={index_ids[-1]}",
                  older_href)
        if older_href:
            check_index(rec, "2ページ目の一覧", rec.fetch("index page 2", older_href))
    else:
        rec.check(f"一覧 /: {len(index_ids)} 号なので older-page が無い", older_href is None, older_href)
    for position, issue_id in enumerate(ids[:2]):
        path = f"/issues/{issue_id}"
        data = check_issue_json(rec, f"{path}.json", rec.fetch(f"issue {issue_id} json", f"{path}.json"))
        if data is None:
            continue
        newer = ids[position - 1] if position > 0 else None
        older = ids[position + 1] if position + 1 < len(ids) else None
        check_issue_page(rec, f"号のページ {path}", rec.fetch(f"issue {issue_id}", path), data, older, newer)
        check_markdown(rec, f"{path}.md", rec.fetch(f"issue {issue_id} md", f"{path}.md"), data)
        if position == 0 and data.get("topics"):
            title = data["topics"][0]["title"]
            term = next((w for w in re.split(r"[\s、。，,（）()「」]+", title) if 2 <= len(w) <= 100), None)
            summary["search_term"] = term
            if rec.check("検索語を最新の号の1つ目の見出しから取れた", term is not None, title):
                check_search(rec, "検索（最新の号の見出しの語）",
                             rec.fetch("search term", "/search?q=" + urllib.parse.quote(term)), None,
                             must_include=(latest, 1))
    check_not_found(rec, "1999-01-01-0000")
    check_feed(rec, "/feed.xml", rec.fetch("feed", "/feed.xml"), PROD_BASE, None, latest)
    check_llms(rec, "/llms.txt", rec.fetch("llms", "/llms.txt"), PROD_BASE, [latest])
    check_api_paging(rec, "/api/issues のページ送り", PROD_BASE, ids)
    check_bad_search(rec, "1文字の検索", rec.fetch("search one char", "/search?q=z"))
    check_unauthorized(rec, b"{}", secrets.token_hex(32), "本文 {}")
    check_state_unauthorized(rec, secrets.token_hex(32), "実行ごとの乱数")
    summary["screenshots"] = screenshots(rec, session, [("index", "/"), ("issue-latest", f"/issues/{latest}")])


def run_prod(repo: Path, evid: Path) -> int:
    summary: dict = {"scenario": "web-prod", "evidence": str(evid), "base": PROD_BASE, "source": source_state(repo),
                     "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    session = f"xtl-verify-{evid.name.lower()}"
    rec = Recorder(evid, PROD_BASE)
    (evid / "command.txt").write_text(
        f"GET {PROD_BASE} の各ページと出口。POST /api/issues は token なしと実行ごとの乱数の token で、本文 {{}} の2回。"
        "Keychain の token は読まない\n")
    try:
        guarded(rec, lambda: drive_prod(rec, summary, session))
    finally:
        attempt(rec, "agent-browser のセッションを閉じた", lambda: (close_browser(session, evid) == 0, session))
        write_summary(evid, summary, rec)
    return exit_code(rec)


def exit_code(rec: Recorder) -> int:
    return 0 if rec.checks and all(rec.checks.values()) else 1


def write_summary(evid: Path, summary: dict, rec: Recorder) -> None:
    summary["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    summary["result"] = "PASS" if exit_code(rec) == 0 else "FAIL"
    summary["passed"] = sum(rec.checks.values())
    summary["failed"] = sum(not v for v in rec.checks.values())
    summary["checks"] = rec.checks
    summary["failures"] = rec.details
    summary["responses"] = rec.responses
    (evid / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    print(f"{summary['result']} {summary['passed']} passed, {summary['failed']} failed\nevidence: {evid}")


def run(scenario: str, repo: Path, evidence_root: Path) -> int:
    if scenario == "web-local" and not (repo / "web" / "node_modules").is_dir():
        raise SystemExit("web/node_modules が無い。cd web && bun install を先に走らせる")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    evid = evidence_root / f"{stamp}-{scenario}"
    evid.mkdir(parents=True)
    return run_local(repo, evid) if scenario == "web-local" else run_prod(repo, evid)
