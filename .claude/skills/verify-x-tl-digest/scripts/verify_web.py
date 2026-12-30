"""Web 版（web/、news.konaito.com）を確かめる。verify.py run web-local / web-prod から呼ぶ。

web-local: web/ の git が知っているファイルだけを使い捨てのディレクトリへ写し、手元の D1 と vite を起動して、
           作り物の号を POST し、各画面と出口を確かめる。本番と、web/.void の手元の D1 と、5317 の dev サーバーには触らない。
           通知は push_receiver.ts の受け口に向け、本物の push のサービスには送らない。
web-prod:  https://news.konaito.com を読むだけ。POST は、本文 {} を /api/issues へ token なしと違う token で2回、
           /api/push/subscriptions へ POST の1回と、登録の無い endpoint の DELETE の1回を送る。どれも行を作らない。
           リダイレクトは追わずに 301 と Location を見る。
           Keychain の token は読まない。
"""

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import threading
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

PROD_BASE = "https://news.konaito.com"
DEV_PORT = 5317
ATOM = "{http://www.w3.org/2005/Atom}"
FEED_SIZE = 20
PAGE_SIZE = 40
TOP_KEYWORDS = 30
KEYWORDS_DEFAULT_LIMIT = 100
KEYWORDS_PER_TOPIC = 5
KEYWORD_MAX_CHARS = 40
KEYWORDS_PAGE_SIZE = 500
# encodeURIComponent が encode しない字
URI_COMPONENT_SAFE = "-_.!~*'()"
USER_AGENT = "x-tl-digest-verify"
VOID_ELEMENTS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
# node_modules の中のキャッシュは、親の 5317 の dev サーバーと共有させないため写しに持たせない
NODE_MODULES_PRIVATE = {".vite", ".vite-temp", ".cache", ".mf"}
VIEWPORTS = [(390, 844), (1280, 800)]
JST = timezone(timedelta(hours=9))
RECEIVER = Path(__file__).with_name("push_receiver.ts")
INSTALLABILITY = Path(__file__).with_name("installability.ts")
PUBLIC_DIR = Path(__file__).resolve().parents[4] / "web" / "public"
PUSH_TTL_SECONDS = 6 * 60 * 60
PUSH_HEADLINES = 3
PUSH_BODY_MAX_BYTES = 4096
PUSH_SLOW_MS = 3000
PUSH_STATES = {"unsupported", "ios-install", "unavailable", "off", "on", "denied", "busy", "error"}
MANIFEST_ICON_SIZES = {"192x192", "512x512"}
FIXED_ICONS = [("/apple-touch-icon-180x180.png", {"image/png"}), ("/favicon.ico", {"image/x-icon", "image/vnd.microsoft.icon"})]
EXTENSIONS = {"text/html": "html", "application/json": "json", "application/atom+xml": "xml", "text/markdown": "md",
              "text/plain": "txt", "application/manifest+json": "webmanifest", "text/javascript": "js",
              "application/javascript": "js", "image/png": "png", "image/x-icon": "ico", "image/vnd.microsoft.icon": "ico"}


class Node:
    def __init__(self, tag: str, attrs: list[tuple[str, str | None]], parent: "Node | None"):
        self.tag = tag
        self.attrs = {k: (v if v is not None else "") for k, v in attrs}
        self.parent = parent
        self.children: list[Node] = []
        self.content: list[Node | str] = []

    def text(self) -> str:
        return "".join(part if isinstance(part, str) else part.text() for part in self.content)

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

    def append(self, node: Node) -> None:
        self.current.children.append(node)
        self.current.content.append(node)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.current)
        self.append(node)
        if tag not in VOID_ELEMENTS:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.append(Node(tag, attrs, self.current))

    def handle_data(self, data):
        self.current.content.append(data)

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
    location: str | None = None

    def json(self):
        try:
            return json.loads(self.body)
        except ValueError:
            return {}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


NO_REDIRECT = urllib.request.build_opener(NoRedirect)


class Recorder:
    def __init__(self, evid: Path, base: str):
        self.evid = evid
        self.base = base
        self.responses: list[dict] = []
        self.checks: dict[str, bool] = {}
        self.details: dict[str, object] = {}
        self.redactions: dict[str, str] = {}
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
              auth: str | None = None, auth_kind: str = "none", timeout: float = 30, follow: bool = True) -> Resp:
        headers = {"User-Agent": USER_AGENT}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if auth is not None:
            headers["Authorization"] = f"Bearer {auth}"
        attempts = 2 if method == "GET" else 1
        open_url = urllib.request.urlopen if follow else NO_REDIRECT.open
        resp = Resp(0, "", b"", 0)
        for attempt in range(1, attempts + 1):
            request = urllib.request.Request(self.base + path, data=body, method=method, headers=headers)
            try:
                with open_url(request, timeout=timeout) as r:
                    resp = Resp(r.status, r.headers.get_content_type(), r.read(), attempt)
                break
            except urllib.error.HTTPError as e:
                resp = Resp(e.code, e.headers.get_content_type(), e.read(), attempt, location=e.headers.get("Location"))
                break
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                resp = Resp(0, "", b"", attempt, repr(e))
        ext = EXTENSIONS.get(resp.ctype, "bin")
        name = f"{len(self.responses) + 1:03d}-{re.sub(r'[^A-Za-z0-9.-]+', '_', label)}.{ext}"
        saved = resp.body
        for value, mark in self.redactions.items():
            saved = saved.replace(value.encode(), mark.encode())
        (self.evid / "responses" / name).write_bytes(saved)
        self.responses.append({"label": label, "method": method, "path": path, "auth": auth_kind,
                               "status": resp.status, "content_type": resp.ctype, "attempts": resp.attempts,
                               "error": resp.error, "location": resp.location, "file": f"responses/{name}"})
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
    navs = tree.find(attrs={"data-role": "site-nav"})
    items = {a.attrs.get("data-nav-item"): a.attrs.get("href")
             for a in (navs[0].find("a", {"data-nav-item": True}) if len(navs) == 1 else [])}
    want = {"front": "/", "archive": "/archive", "keywords": "/keywords"}
    rec.check(f"{label}: site-nav に front、archive、keywords への a がある",
              len(navs) == 1 and {k: items.get(k) for k in want} == want, {"navs": len(navs), "items": items})
    return tree


def inside(node: Node, container: Node) -> bool:
    while node is not None:
        if node is container:
            return True
        node = node.parent
    return False


def keyword_key(word: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", word).lower().split())


def keyword_href(word: str) -> str:
    return "/keywords?k=" + urllib.parse.quote(word, safe=URI_COMPONENT_SAFE)


def keyword_query(word: str) -> str:
    return "/keywords?k=" + urllib.parse.quote(word, safe="")


def tidy_keywords(raw) -> tuple[list[str], int]:
    kept, seen = [], set()
    for word in raw:
        if not isinstance(word, str):
            continue
        word = word.strip()
        if not 1 <= len(word) <= KEYWORD_MAX_CHARS or keyword_key(word) in seen:
            continue
        seen.add(keyword_key(word))
        kept.append(word)
    return kept[:KEYWORDS_PER_TOPIC], len(raw) - len(kept[:KEYWORDS_PER_TOPIC])


POST_IMAGE_HOST = "pbs.twimg.com"
POST_IMAGES_MAX = 4


def tidy_images(raw) -> list[str]:
    if not isinstance(raw, list):
        return []
    kept: list[str] = []
    for value in raw:
        if len(kept) == POST_IMAGES_MAX:
            break
        if not isinstance(value, str) or len(value) > 2000 or value in kept:
            continue
        parts = urllib.parse.urlsplit(value)
        if parts.scheme == "https" and parts.hostname == POST_IMAGE_HOST:
            kept.append(value)
    return kept


def stored_post(post: dict) -> dict:
    images = tidy_images(post.get("images"))
    rest = {k: v for k, v in post.items() if k != "images"}
    return {**rest, "images": images} if images else rest


def stored(issue: dict) -> dict:
    """/issues/<id>.json が返す形。どのトピックにも整えた keywords（無ければ []）が付き、posts の images は整えた形（空なら無し）になる。"""
    return {**issue, "topics": [{**t, "keywords": tidy_keywords(t.get("keywords", []))[0],
                                 "posts": [stored_post(post) for post in t["posts"]]} for t in issue["topics"]]}


def dropped_keywords(issue: dict) -> int:
    return sum(tidy_keywords(t.get("keywords", []))[1] for t in issue["topics"])


def topic_keywords(topic: dict) -> list[str]:
    return topic.get("keywords") or []


def keyword_index(issues: list[dict]) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for item in issues:
        for number, t in enumerate(item["topics"], 1):
            for word in tidy_keywords(t.get("keywords", []))[0]:
                entry = index.setdefault(keyword_key(word), {"hits": [], "forms": {}})
                entry["hits"].append((item["id"], number))
                form = entry["forms"].setdefault(word, {"count": 0, "newest": ""})
                form["count"] += 1
                form["newest"] = max(form["newest"], item["id"])
    for entry in index.values():
        entry["hits"] = sorted(sorted(entry["hits"], key=lambda h: h[1]), key=lambda h: h[0], reverse=True)
        forms = sorted(entry["forms"])
        forms = sorted(forms, key=lambda f: entry["forms"][f]["newest"], reverse=True)
        entry["word"] = sorted(forms, key=lambda f: entry["forms"][f]["count"], reverse=True)[0]
    return index


def keyword_list(issues: list[dict]) -> list[tuple[str, int]]:
    pairs = [(e["word"], len(e["hits"])) for e in keyword_index(issues).values()]
    return sorted(pairs, key=lambda p: (-p[1], keyword_key(p[0])))


def ranked(pairs: list[tuple[str, int]]) -> bool:
    return pairs == sorted(pairs, key=lambda p: (-p[1], keyword_key(p[0])))


def keyword_anchor_pairs(anchors: list[Node]) -> list[tuple[str, int]] | None:
    pairs = [(a.attrs.get("data-keyword", ""), a.attrs.get("data-count", "")) for a in anchors]
    if not all(c.isdigit() for _, c in pairs):
        return None
    return [(w, int(c)) for w, c in pairs]


def keyword_links(container: Node | None, words: list[str]) -> tuple[bool, dict]:
    anchors = container.find("a", {"data-keyword": True}) if container else []
    hrefs = [a.attrs.get("href", "") for a in anchors]
    decoded = [urllib.parse.unquote(h.removeprefix("/keywords?k=")) for h in hrefs]
    want = [keyword_key(w) for w in words]
    got = [keyword_key(d) for d in decoded]
    attr = [keyword_key(a.attrs["data-keyword"]) for a in anchors]
    formed = all(h.startswith("/keywords?k=") and h == keyword_href(d) for h, d in zip(hrefs, decoded))
    return got == want and attr == want and formed, {"hrefs": hrefs, "data-keyword": attr, "want": want}


def check_redirect(rec: Recorder, label: str, path: str, target: str) -> None:
    resp = rec.fetch(f"redirect {path}", path, follow=False)
    rec.check(f"{label}: 状態コードが 301", resp.status == 301, {"status": resp.status, "error": resp.error})
    got = urllib.parse.urlsplit(urllib.parse.urljoin(rec.base + "/", resp.location or ""))
    want = urllib.parse.urlsplit(rec.base + target)
    rec.check(f"{label}: Location が {target}",
              resp.location is not None and got[:4] == want[:4], resp.location)


FRONT_WORD_ISSUES = 120
FRONT_DAY_ISSUES = 6


def same_day(issues: list[dict]) -> list[dict]:
    newest = sorted(issues, key=lambda i: i["id"], reverse=True)
    return [i for i in newest if i["id"][:10] == newest[0]["id"][:10]][:FRONT_DAY_ISSUES] if newest else []


def word_front(issues: list[dict], top: list[tuple[str, int]]) -> tuple[list[tuple[str, int, list[tuple[str, str]]]], list[tuple[str, str]]]:
    """トップの語の欄の期待値。新しい120号のトピックを、整えた語のうち先に書かれた上位30語の欄に1回だけ入れる。"""
    homes: dict[str, list[tuple[str, str]]] = {keyword_key(w): [] for w, _ in top[:TOP_KEYWORDS]}
    others: list[tuple[str, str]] = []
    for item in sorted(issues, key=lambda i: i["id"], reverse=True)[:FRONT_WORD_ISSUES]:
        for number, t in enumerate(item["topics"], 1):
            home = next((keyword_key(w) for w in tidy_keywords(t.get("keywords", []))[0] if keyword_key(w) in homes), None)
            (homes[home] if home else others).append((item["id"], str(number)))
    return [(w, c, homes[keyword_key(w)]) for w, c in top[:TOP_KEYWORDS] if homes[keyword_key(w)]], others


def topic_refs(container: Node) -> list[tuple[str, str]]:
    return [(n.attrs.get("data-issue-id", ""), n.attrs.get("data-topic", "")) for n in container.find(attrs={"data-role": "word-topic"})]


def check_top_keywords(rec: Recorder, label: str, tree: Node,
                       sections: list[tuple[str, int, list[tuple[str, str]]]] | None = None) -> None:
    boxes = tree.find(attrs={"data-role": "top-keywords", "data-count": True})
    anchors = boxes[0].find("a", {"data-keyword": True, "data-count": True}) if len(boxes) == 1 else []
    pairs = keyword_anchor_pairs(anchors)
    rec.check(f"{label}: top-keywords が1つで、data-count が語の数で {TOP_KEYWORDS} 以下",
              len(boxes) == 1 and boxes[0].attrs["data-count"] == str(len(anchors)) and len(anchors) <= TOP_KEYWORDS,
              {"boxes": len(boxes), "data-count": boxes[0].attrs["data-count"] if boxes else None, "anchors": len(anchors)})
    section_ids = {n.attrs.get("data-keyword"): n.attrs.get("id") for n in tree.find("section", {"data-role": "word-section"})}
    rec.check(f"{label}: top-keywords の語が件数の多い順、同数は照合キーの文字順で、href がその語の欄の #id",
              pairs is not None and ranked(pairs)
              and all(section_ids.get(a.attrs["data-keyword"]) and a.attrs.get("href") == f"#{section_ids[a.attrs['data-keyword']]}"
                      for a in anchors),
              [(a.attrs.get("data-keyword"), a.attrs.get("data-count"), a.attrs.get("href")) for a in anchors])
    if sections is not None:
        want = [(w, c) for w, c, _ in sections]
        rec.check(f"{label}: top-keywords の語と件数が、欄のある上位の語と合う", pairs == want, {"got": pairs, "expected": want})


def check_word_front(rec: Recorder, label: str, tree: Node, issues: list[dict], top: list[tuple[str, int]]) -> None:
    sections, others = word_front(issues, top)
    boxes = tree.find(attrs={"data-role": "word-front"})
    box = boxes[0] if len(boxes) == 1 else None
    total = sum(len(i["topics"]) for i in sorted(issues, key=lambda i: i["id"], reverse=True)[:FRONT_WORD_ISSUES])
    rec.check(f"{label}: word-front が1つで、data-topic-count が新しい {FRONT_WORD_ISSUES} 号のトピックの数 {total}",
              box is not None and box.attrs.get("data-topic-count") == str(total),
              {"boxes": len(boxes), "data-topic-count": box.attrs.get("data-topic-count") if box else None})
    if box is None:
        return
    shown = min(len(issues), FRONT_WORD_ISSUES)
    told = int(box.attrs.get("data-issue-total") or -1)
    known_all = len(issues) < FRONT_WORD_ISSUES
    rec.check(f"{label}: word-front の data-issue-count が {shown}、data-issue-total が載っている号の数"
              f"（{'= ' if known_all else '>= '}{len(issues)}）",
              box.attrs.get("data-issue-count") == str(shown) and (told == len(issues) if known_all else told >= len(issues)),
              {k: box.attrs.get(k) for k in ("data-issue-count", "data-issue-total")})
    nodes = box.find("section", {"data-role": "word-section"})
    got = [(n.attrs.get("data-keyword"), n.attrs.get("data-count"), topic_refs(n)) for n in nodes]
    want = [(w, str(len(refs)), refs) for w, _, refs in sections]
    rec.check(f"{label}: 語の欄が上位の語の順に並び、各トピックは先に書かれた上位の語の欄に新しい順で入る", got == want,
              {"got": [(w, c, r[:3]) for w, c, r in got], "expected": [(w, c, r[:3]) for w, c, r in want]})
    pages = [(n.attrs.get("data-keyword"), [(a.attrs.get("href"), a.attrs.get("data-count"))
                                             for a in n.find("a", {"data-role": "keyword-page"})]) for n in nodes]
    counts = dict(top)
    rec.check(f"{label}: 各欄の keyword-page が /keywords?k=<語> を指し、data-count がその語の全件数",
              all(links == [(keyword_href(w), str(counts.get(w)))] for w, links in pages), pages[:5])
    other = box.find("section", {"data-role": "other-topics"})
    got_others = topic_refs(other[0]) if len(other) == 1 else []
    rec.check(f"{label}: どの上位の語も持たないトピック {len(others)} 件が other-topics に新しい順で出る",
              got_others == others and (len(other) == (1 if others else 0)), {"got": got_others[:5], "expected": others[:5]})
    shown = topic_refs(box)
    rec.check(f"{label}: 全部のトピックが語の欄かそのほかの欄に1回ずつ出る", sorted(shown) == sorted(
        (i["id"], str(n)) for i in sorted(issues, key=lambda i: i["id"], reverse=True)[:FRONT_WORD_ISSUES]
        for n in range(1, len(i["topics"]) + 1)), {"shown": len(shown), "unique": len(set(shown)), "topics": total})
    bad_links = []
    for n in box.find(attrs={"data-role": "word-topic"}):
        href = n.attrs.get("href") if n.tag == "a" else next((a.attrs.get("href") for a in n.find("a", {"data-role": "topic-link"})), None)
        if href != f"/issues/{n.attrs.get('data-issue-id')}#t{n.attrs.get('data-topic')}":
            bad_links.append((n.attrs.get("data-issue-id"), n.attrs.get("data-topic"), href))
    rec.check(f"{label}: 語の欄のトピックは /issues/<id>#tN を指す", not bad_links, bad_links[:5])
    check_thumbs(rec, label, tree)


def check_thumbs(rec: Recorder, label: str, tree: Node) -> list[Node]:
    imgs = [img for box in tree.find(attrs={"data-role": "thumb"}) for img in box.find("img")]
    bad = [img.attrs for img in imgs if img.attrs.get("loading") != "lazy" or img.attrs.get("referrerpolicy") != "no-referrer"
           or not img.attrs.get("src", "").startswith("https://")]
    rec.check(f"{label}: サムネの img {len(imgs)} 枚が全部 https で、loading=lazy と referrerpolicy=no-referrer を持つ", not bad, bad[:3])
    return imgs


def thumb_of(tree: Node, issue_id: str, number: int) -> list[str]:
    found = [n for n in tree.find(attrs={"data-role": "word-topic", "data-issue-id": issue_id, "data-topic": str(number)})]
    return [img.attrs.get("src", "") for n in found for box in n.find(attrs={"data-role": "thumb"})[:1] for img in box.find("img")]


def check_front_issue(rec: Recorder, label: str, section: Node, item: dict) -> None:
    topics = item["topics"]
    rec.check(f"{label}: data-topic-count が topic の数", section.attrs.get("data-topic-count") == str(len(topics)),
              section.attrs.get("data-topic-count"))
    rec.check(f"{label}: section の id が号の id", section.attrs.get("id") == item["id"], section.attrs.get("id"))
    links = [a.attrs.get("href") for a in section.find("a", {"data-role": "issue-link"})]
    rec.check(f"{label}: issue-link が /issues/<id> を指す", bool(links) and set(links) == {f"/issues/{item['id']}"}, links)
    deeper = [a.attrs.get("href") for a in section.find("a", {"data-role": "go-deeper"})]
    rec.check(f"{label}: go-deeper が1つで /issues/<id> を指す", deeper == [f"/issues/{item['id']}"], deeper)
    articles = section.find("article", {"data-topic": True})
    numbers = [a.attrs["data-topic"] for a in articles]
    rec.check(f"{label}: article[data-topic] が 1 から topic の数まで全部出る",
              numbers == [str(i) for i in range(1, len(topics) + 1)], numbers)
    mismatches = []
    for number, (article, t) in enumerate(zip(articles, topics), 1):
        anchor = f"/issues/{item['id']}#t{number}"
        topic_links = [a.attrs.get("href") for a in article.find("a", {"data-role": "topic-link"})]
        summaries = [n.text() for n in article.find(attrs={"data-role": "summary"})]
        want = [t["summary"]] if t.get("summary") else []
        if topic_links != [anchor] or summaries != want:
            mismatches.append({"topic": number, "topic-link": topic_links, "anchor": anchor,
                               "summary": [s[:40] + f"…（{len(s)}字）" for s in summaries],
                               "want": [s[:40] + f"…（{len(s)}字）" for s in want]})
    rec.check(f"{label}: 各トピックの topic-link が /issues/<id>#tN で、要約のあるトピックだけに要約の全文が summary で出る",
              not mismatches, mismatches)


def check_front_today(rec: Recorder, label: str, tree: Node, issues: list[dict]) -> list[dict]:
    today = same_day(issues)
    boxes = tree.find(attrs={"data-role": "front-issues", "data-count": True})
    sections = boxes[0].find("section", {"data-role": "front-issue", "data-issue-id": True}) if len(boxes) == 1 else []
    ids = [s.attrs["data-issue-id"] for s in sections]
    rec.check(f"{label}: front-issues が1つで、data-count が section の数",
              len(boxes) == 1 and boxes[0].attrs["data-count"] == str(len(sections)),
              {"boxes": len(boxes), "data-count": boxes[0].attrs["data-count"] if boxes else None, "sections": ids})
    rec.check(f"{label}: section が、最新の号と同じ日付の号を全部（{FRONT_DAY_ISSUES}号まで）新しい順に並べたもの",
              ids == [i["id"] for i in today], {"got": ids, "expected": [i["id"] for i in today]})
    leads = tree.find(attrs={"data-lead": True})
    firsts = [s.first("article", {"data-topic": True}) for s in sections]
    rec.check(f"{label}: data-lead が当日の各号の最初のトピックだけにある", leads == [n for n in firsts if n],
              [(n.tag, n.attrs.get("data-topic")) for n in leads])
    for section, item in zip(sections, today):
        check_front_issue(rec, f"{label} の {item['id']}", section, item)
    return today


def check_front(rec: Recorder, label: str, resp: Resp, issues: list[dict],
                expected_top: list[tuple[str, int]] | None = None) -> Node:
    tree = expect_page(rec, label, resp, "front")
    issues = sorted(issues, key=lambda i: i["id"], reverse=True)
    check_front_today(rec, label, tree, issues)
    empties = tree.find(attrs={"data-role": "empty"})
    rec.check(f"{label}: 号が無いときだけ data-role=empty が出る", bool(empties) == (not issues), len(empties))
    rec.check(f"{label}: posts と sources が出ない",
              not tree.find(attrs={"data-role": "posts"}) and not tree.find(attrs={"data-role": "sources"}),
              {"posts": len(tree.find(attrs={"data-role": "posts"})),
               "sources": len(tree.find(attrs={"data-role": "sources"}))})
    page_links = {role: [a.attrs.get("href") for a in tree.find("a", {"data-role": role})]
                  for role in ("archive-link", "keywords-link")}
    rec.check(f"{label}: archive-link が /archive、keywords-link が /keywords を指す",
              bool(page_links["archive-link"]) and set(page_links["archive-link"]) == {"/archive"}
              and bool(page_links["keywords-link"]) and set(page_links["keywords-link"]) == {"/keywords"}, page_links)
    footer = tree.first("footer")
    rec.check(f"{label}: footer に /archive への a がある", footer is not None and bool(footer.find("a", {"href": "/archive"})),
              [a.attrs.get("href") for a in footer.find("a")] if footer else None)
    if expected_top is not None:
        check_top_keywords(rec, label, tree, word_front(issues, expected_top)[0])
        check_word_front(rec, label, tree, issues, expected_top)
    else:
        check_top_keywords(rec, label, tree)
    return tree


def check_keyword_list(rec: Recorder, label: str, resp: Resp, expected: list[tuple[str, int]] | None) -> None:
    tree = expect_page(rec, label, resp, "keywords")
    boxes = tree.find(attrs={"data-role": "keyword-list", "data-count": True})
    anchors = boxes[0].find("a", {"data-keyword": True, "data-count": True}) if len(boxes) == 1 else []
    pairs = keyword_anchor_pairs(anchors)
    rec.check(f"{label}: keyword-list が1つで、data-count が語の数",
              len(boxes) == 1 and boxes[0].attrs["data-count"] == str(len(anchors)),
              {"boxes": len(boxes), "data-count": boxes[0].attrs["data-count"] if boxes else None, "anchors": len(anchors)})
    rec.check(f"{label}: 語が件数の多い順、同数は照合キーの文字順で、href が /keywords?k=<語>",
              pairs is not None and ranked(pairs)
              and all(a.attrs.get("href") == keyword_href(a.attrs["data-keyword"]) for a in anchors),
              [(a.attrs.get("data-keyword"), a.attrs.get("data-count"), a.attrs.get("href")) for a in anchors][:30])
    rec.check(f"{label}: 語が無いときだけ data-role=empty が出る",
              bool(tree.find(attrs={"data-role": "empty"})) == (not anchors), len(anchors))
    nav = {kind: [a.attrs.get("href") for a in tree.find("a", {"data-nav": kind})] for kind in ("next-keywords", "prev-keywords")}
    rec.check(f"{label}: 1ページ目で prev-keywords が無く、next-keywords は {KEYWORDS_PAGE_SIZE} 語のときだけ /keywords?page=2",
              len(anchors) <= KEYWORDS_PAGE_SIZE and nav["prev-keywords"] == []
              and nav["next-keywords"] in ([], ["/keywords?page=2"])
              and (len(anchors) == KEYWORDS_PAGE_SIZE or nav["next-keywords"] == []), {"anchors": len(anchors), **nav})
    if expected is not None:
        rec.check(f"{label}: 語と件数が送った語と合う", pairs == expected, {"got": pairs, "expected": expected})


def check_keyword_page(rec: Recorder, label: str, resp: Resp, key: str, expected: list[tuple[str, int]],
                       status: int = 200) -> list[tuple[str, str]]:
    tree = expect_page(rec, label, resp, "keyword", status)
    boxes = tree.find(attrs={"data-role": "keyword-topics", "data-count": True})
    items = boxes[0].find("li", {"data-issue-id": True, "data-topic": True}) if len(boxes) == 1 else []
    pairs = [(li.attrs["data-issue-id"], li.attrs["data-topic"]) for li in items]
    attrs = boxes[0].attrs if len(boxes) == 1 else {}
    if status == 200:
        rec.check(f"{label}: keyword-topics が1つで、data-key が {key}、data-count と data-total が li の数",
                  len(boxes) == 1 and attrs.get("data-key") == key and attrs.get("data-count") == str(len(items))
                  and attrs.get("data-total") == str(len(expected)), {"boxes": len(boxes), "attrs": attrs, "li": len(items)})
    else:
        rec.check(f"{label}: keyword-topics が1つで、data-count が 0", len(boxes) == 1 and attrs.get("data-count") == "0",
                  {"boxes": len(boxes), "attrs": attrs})
    rec.check(f"{label}: li の号とトピックが、号の新しい順、同じ号はトピック番号の順で送った号と合う",
              pairs == [(i, str(n)) for i, n in expected], {"got": pairs, "expected": expected})
    hrefs = [[a.attrs.get("href") for a in li.find("a")] for li in items]
    rec.check(f"{label}: 各 li に /issues/<id>#tN を指す a があり、ほかの a も同じ号を指す",
              all(f"/issues/{i}#t{n}" in links and set(links) <= {f"/issues/{i}#t{n}", f"/issues/{i}"}
                  for links, (i, n) in zip(hrefs, pairs)), hrefs)
    rec.check(f"{label}: 0件のときだけ data-role=empty が出る",
              bool(tree.find(attrs={"data-role": "empty"})) == (not expected), None)
    return pairs


def check_api_keywords(rec: Recorder, label: str, resp: Resp, expected: list[tuple[str, int]] | None = None,
                       length: int | None = None, at_most: int | None = None) -> list[tuple[str, int]]:
    expect(rec, label, resp, 200, "application/json")
    data = resp.json()
    items = data.get("keywords") if isinstance(data, dict) else None
    shaped = isinstance(data, dict) and data.get("ok") is True and isinstance(items, list) and all(
        isinstance(i, dict) and isinstance(i.get("keyword"), str) and type(i.get("count")) is int and i["count"] >= 1
        for i in items)
    pairs = [(i["keyword"], i["count"]) for i in items] if shaped else []
    rec.check(f"{label}: ok が true で、keywords が keyword（文字列）と count（1以上の整数）の配列", shaped,
              resp.body[:500].decode(errors="replace"))
    rec.check(f"{label}: 件数の多い順、同数は照合キーの文字順", ranked(pairs), pairs[:30])
    if length is not None:
        rec.check(f"{label}: {length} 件", len(pairs) == length, len(pairs))
    if at_most is not None:
        rec.check(f"{label}: {at_most} 件以下", len(pairs) <= at_most, len(pairs))
    if expected is not None:
        rec.check(f"{label}: 語と件数が送った語と合う", pairs == expected, {"got": pairs[:30], "expected": expected[:30]})
    return pairs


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
    keyword_mismatches = []
    for number, (article, t) in enumerate(zip(articles, topics), 1):
        boxes = article.find(attrs={"data-role": "keywords"})
        ok, words = keyword_links(boxes[0] if boxes else None, topic_keywords(t))
        if len(boxes) != (1 if topic_keywords(t) else 0) or not ok:
            keyword_mismatches.append({"topic": number, "boxes": len(boxes), **words})
    rec.check(f"{label}: 語のあるトピックにだけ keywords が出て、a[data-keyword] が /keywords?k=<語> を指す",
              not keyword_mismatches, keyword_mismatches)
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
    pages = [f"{base}/archive", f"{base}/keywords", f"{base}/api/keywords"]
    rec.check(f"{label}: /archive、/keywords、/api/keywords の URL がある", all(u in text for u in pages),
              [u for u in pages if u not in text])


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
    tree = expect_page(rec, f"無い号 /issues/{missing_id}", page, "not-found", status=404)
    main = tree.first("main")
    rec.check(f"無い号 /issues/{missing_id}: main に /archive への a がある",
              main is not None and bool(main.find("a", {"href": "/archive"})),
              [a.attrs.get("href") for a in main.find("a")] if main else None)
    as_json = rec.fetch("issue missing json", f"/issues/{missing_id}.json")
    expect(rec, f"無い号 /issues/{missing_id}.json", as_json, 404, "application/json")
    as_md = rec.fetch("issue missing md", f"/issues/{missing_id}.md")
    rec.check(f"無い号 /issues/{missing_id}.md: 状態コードが 404", as_md.status == 404, as_md.status)


STATE_ROUTES = [
    ("POST", "/api/state/collects"), ("GET", "/api/state/send-input"), ("POST", "/api/state/sends"),
    ("PATCH", "/api/state/sends/1"), ("PUT", "/api/state/pending/mail/20261219-100000"),
    ("DELETE", "/api/state/pending/mail/20261219-100000"), ("PATCH", "/api/state/tweets"),
    ("POST", "/api/state/classify"),
]


def check_state_unauthorized(rec: Recorder, other_token: str, note: str) -> None:
    """状態の受け口の8口が、token なしと受け口のものでない token で 401 を返す。本文は {} で、D1 には届かない。"""
    for method, path in STATE_ROUTES:
        for kind, token in (("none", None), ("wrong", other_token)):
            resp = rec.fetch(f"state {kind} {method} {path}", path, method=method,
                             body=None if method == "GET" else b"{}", auth=token, auth_kind=kind)
            expect(rec, f"{method} {path}（token {'なし' if kind == 'none' else note}）", resp, 401, "application/json")


def check_unauthorized(rec: Recorder, body: bytes, wrong_token: str, note: str) -> None:
    for kind, token in (("none", None), ("wrong", wrong_token)):
        resp = rec.fetch(f"post {kind} token", "/api/issues", method="POST", body=body, auth=token, auth_kind=kind)
        expect(rec, f"POST /api/issues（token {'なし' if kind == 'none' else '違い'}、{note}）", resp, 401, "application/json")


def agent_browser(evid: Path, session: str, *args: str, timeout: float = 90) -> subprocess.CompletedProcess:
    proc = subprocess.run(["agent-browser", "--session", session, *args], capture_output=True, text=True, timeout=timeout)
    with (evid / "agent-browser.log").open("a") as f:
        f.write(f"$ agent-browser --session {session} {' '.join(args)}\nexit={proc.returncode}\n{proc.stdout}{proc.stderr}\n")
    return proc


def eval_json(evid: Path, session: str, script: str) -> dict:
    proc = agent_browser(evid, session, "eval", script)
    try:
        seen = json.loads(proc.stdout.strip().splitlines()[-1])
        seen = json.loads(seen) if isinstance(seen, str) else seen
    except (ValueError, IndexError):
        seen = {"raw": proc.stdout, "stderr": proc.stderr}
    return seen if isinstance(seen, dict) else {"raw": seen}


# 幅を変えた直後に --full で撮ると、ページの頭が 800px ごとに繰り返す絵になった（2026-12-20、本番と手元で計4回）。
# 2秒待って撮り直すと崩れなかった
SETTLE_MS = 1500


def screenshots(rec: Recorder, session: str, pages: list[tuple[str, str]]) -> list[str]:
    shots_dir = rec.evid / "screenshots"
    shots_dir.mkdir(exist_ok=True)
    taken = []

    def ab(*args: str, timeout: float = 90) -> subprocess.CompletedProcess:
        return agent_browser(rec.evid, session, *args, timeout=timeout)

    for width, height in VIEWPORTS:
        for name, path in pages:
            label = f"ブラウザ {name} 幅{width}"
            opened = ab("open", rec.base + path)
            ab("set", "viewport", str(width), str(height))
            ab("wait", str(SETTLE_MS))
            shot = shots_dir / f"{name}-{width}.png"
            ab("screenshot", "--full", str(shot))
            seen = eval_json(rec.evid, session, "JSON.stringify({page: document.body.dataset.page, "
                             "overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth, "
                             "width: window.innerWidth})")
            rec.check(f"{label}: 開けてスクショが残った", opened.returncode == 0 and shot.exists() and shot.stat().st_size > 0,
                      {"exit": opened.returncode, "stderr": opened.stderr[-500:]})
            rec.check(f"{label}: 画面の幅が {width} で、横にはみ出さない",
                      seen.get("width") == width and seen.get("overflow") == 0, seen)
            if shot.exists():
                taken.append(str(shot))
    return taken


def close_browser(session: str, evid: Path) -> int:
    return agent_browser(evid, session, "close", timeout=60).returncode


def front_app() -> str:
    return subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()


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


def topic(slug: str, title: str, summary: str = "", take: str = "", posts: list[str] = (), sources: int = 0,
          keywords: list | None = None) -> dict:
    made = {
        "title": title,
        "url": f"https://example.com/{slug}",
        "summary": summary,
        "take": take,
        "posts": [{"author": f"author{i}", "url": f"https://example.com/{slug}/post/{i}", "text": text}
                  for i, text in enumerate(posts, 1)],
        "sources": [f"https://example.com/{slug}/source/{i}" for i in range(1, sources + 1)],
    }
    if keywords is not None:
        made["keywords"] = keywords
    return made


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
# A、B、B2、C の語は整えても変わらない語だけにする。201/200 の応答を完全一致で比べるので、keywords_dropped を付けないため。
FIXTURE_A = issue("2026-12-01T10:00:41+09:00", "ja", "gmail", [
    topic("a1", "ExampleDB 2.0 が公開", summary=f"ベクトル検索が標準で入った。{MARK} を含む要約。", take="所感。",
          posts=["ExampleDB 2.0 を試した。"], sources=2, keywords=["Node.js", "Claude Code", "C#"]),
    topic("a2", "空のトピック", keywords=[]),
])
FIXTURE_B = issue("2026-12-01T11:00:00Z", "ja", "digest", [
    topic("b1", "SampleCLI 1.5", summary="JSON 出力モードが入った。", take="便利。",
          posts=["SampleCLI を入れた。postonlyword を含む投稿。", "2件目の投稿。"], sources=1, keywords=["CI/CD", "C++"]),
    topic("b2", "所感だけのトピック", take=f"所感に {MARK} を含む。", keywords=["claude code"]),
    topic("b3", "古い版のトピック", summary="oldmark を含む要約。", take="上書きで消える所感。", sources=1,
          keywords=["Node.js", "oldkw"]),
])
FIXTURE_B2 = {**FIXTURE_B, "subject": "XおすすめTLの技術トレンド (4)", "topics": [
    *FIXTURE_B["topics"][:2],
    topic("b3", "新しい版のトピック", summary="書き換えた要約。", take="書き換えた所感。", sources=1),
    topic("b4", "足したトピック", summary=f"updatedmark と、大文字の {MARK.upper()} を含む要約。", posts=["足した投稿。"],
          keywords=["Claude Code", "Bun"]),
]}
FIXTURE_C = issue("2026-12-02T08:15:00+09:00", "en", "digest", [
    topic("c1", f"ExampleOS {MARK} release", summary="Summary in English.", take="Take in English.",
          posts=["An English post."], sources=1),
])
FIXTURE_C2 = issue("2026-12-02T20:00:00+09:00", "ja", "digest", [
    topic("c2a", "C と同じ日の号の1つ目", summary="トップで切らずに出す長い要約の文。" * 12 + "最後の文まで出る。"),
    topic("c2b", "要約の無いトピック", take="所感だけ。"),
    topic("c2c", "C と同じ日の号の3つ目", summary="短い要約。"),
])
# 捨てる規則は1トピックに1種類ずつ入れる。取り決めは絞る順を決めていないので、混ぜると残る語が決まらない。
# id をいちばん古くするのは、一覧、feed、前後リンク、41 号の期待値をずらさないため。
FORTY_CHARS = "forty" * 8
FIXTURE_D = issue("2026-10-01T09:00:00+09:00", "ja", "digest", [
    topic("d1", "文字列でない語、空の語、41字の語", summary="捨てる語のトピック。", keywords=["Rust", 123, "   ", "x" * 41]),
    topic("d2", "照合キーが重なる語", summary="重なりのトピック。", keywords=["Deno Deploy", "deno  deploy", "ＤＥＮＯ　ＤＥＰＬＯＹ"]),
    topic("d3", "7語のトピック", summary="6語目から捨てる。", keywords=["Go", "Hono", "Vite", "Astro", "Qwik", "Solid", "Lit"]),
    topic("d4", "前後に空白のある語と40字の語", summary="残る語のトピック。", keywords=["  Zig  ", FORTY_CHARS]),
])
D_DROPPED_WORDS = ["x" * 41, "Solid", "Lit"]
POST_IMAGES = [f"https://pbs.twimg.com/media/verify{i}.jpg" for i in range(6)]
FIXTURE_A["topics"][0]["posts"][0]["images"] = POST_IMAGES[:2]
FIXTURE_D["topics"][0]["posts"] = [{"author": "author1", "url": "https://example.com/d1/post/1", "text": "images が配列でない投稿。",
                                    "images": POST_IMAGES[0]}]
FIXTURE_D["topics"][3]["posts"] = [{"author": "author1", "url": "https://example.com/d4/post/1", "text": "画像を整える投稿。",
                                    "images": [POST_IMAGES[0], "http://pbs.twimg.com/media/http.jpg",
                                               "https://pbs.twimg.com.evil.example/media/host.jpg",
                                               "https://video.twimg.com/media/video.mp4", 42, None, POST_IMAGES[0],
                                               *POST_IMAGES[1:]]}]


def filler(minute: int) -> dict:
    return issue(f"2026-11-01T10:{minute:02d}:00+09:00", "ja", "digest",
                 [topic(f"f{minute}", f"ページ送り用の号 {minute}", keywords=[f"fk{minute:02d}{j}" for j in range(5)])])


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
                extra_env: dict[str, str] | None = None,
                prepare: Callable[[], dict[str, str] | None] | None = None) -> subprocess.Popen | None:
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
    lock = json.loads((scratch / "void.lock.json").read_text())
    state_id = next(d["preview_database_id"] for d in lock["resolved"]["d1_databases"] if d["binding"] == "STATE_DB")
    state_migrate = subprocess.run(["bunx", "cf", "d1", "migrations", "apply", state_id, "--local", "--persist-to", ".void",
                                    "--dir", "state-db/migrations"], cwd=scratch, env=env, capture_output=True,
                                   text=True, stdin=subprocess.DEVNULL, timeout=180)
    (evid / "state-migrate.log").write_text(f"exit={state_migrate.returncode}\n{state_migrate.stdout}{state_migrate.stderr}")
    if not rec.check("cf d1 migrations apply --local が専用 D1（STATE_DB）にマイグレーションを当てる",
                     state_migrate.returncode == 0, state_migrate.stderr[-2000:]):
        return None
    extra_env = dict(extra_env or {})
    if prepare is not None:
        prepared = prepare()
        if prepared is None:
            return None
        extra_env.update(prepared)
    (scratch / ".env").write_text(f"NEWS_API_TOKEN={token}\n" + "".join(f"{k}={v}\n" for k, v in extra_env.items()))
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
        ".env: NEWS_API_TOKEN=<実行ごとの乱数 64 文字。証拠には残さない>\n"
        + "".join(f".env: {k}=<値は証拠に残さない>\n" for k in extra_env))
    server = subprocess.Popen(cmd, cwd=scratch, env=env, stdout=(evid / "server.log").open("w"),
                              stderr=subprocess.STDOUT, start_new_session=True)
    rec.base = f"http://127.0.0.1:{port}"
    summary["server"] = {"pid": server.pid, "port": port, "command": cmd}
    summary["server"]["ready"] = wait_ready(server, rec.base)
    rec.check("vite が使い捨てのポートで立ち、/ が 200 を返す", summary["server"]["ready"], server.poll())
    return server


def post(rec: Recorder, label: str, data: dict, token: str) -> Resp:
    return rec.fetch(label, "/api/issues", method="POST", body=body_of(data), auth=token, auth_kind="right")


def check_keyword_pages(rec: Recorder, after: list[dict]) -> None:
    index = keyword_index(after)
    for word in ("Node.js", "CI/CD", "C++", "C#"):
        key = keyword_key(word)
        check_keyword_page(rec, f"キーワード {keyword_query(word)}", rec.fetch(f"keyword {word}", keyword_query(word)),
                           key, index[key]["hits"])
    claude = index["claude code"]["hits"]
    lower = check_keyword_page(rec, "キーワード /keywords?k=claude%20code",
                               rec.fetch("keyword claude code", keyword_query("claude code")), "claude code", claude)
    upper = check_keyword_page(rec, "キーワード /keywords?k=Claude%20Code",
                               rec.fetch("keyword Claude Code", keyword_query("Claude Code")), "claude code", claude)
    rec.check("キーワード: claude%20code と Claude%20Code が同じ (号, トピック) を返す", lower == upper, {"lower": lower, "upper": upper})
    spaced = " CLAUDE  CODE "
    check_keyword_page(rec, "キーワード（前後と間に空白のある大文字の語）", rec.fetch("keyword spaced", keyword_query(spaced)),
                       "claude code", claude)
    check_keyword_page(rec, "上書きで0件になった語 /keywords?k=oldkw", rec.fetch("keyword oldkw after", keyword_query("oldkw")),
                       "oldkw", [], status=404)
    check_keyword_page(rec, "知らない語 /keywords?k=nosuchkeyword", rec.fetch("keyword unknown", keyword_query("nosuchkeyword")),
                       "nosuchkeyword", [], status=404)

def check_pwa_page(rec: Recorder, label: str, tree: Node) -> None:
    head = tree.first("head")
    manifests = [link.attrs.get("href") for link in (head.find("link", {"rel": "manifest"}) if head else [])]
    rec.check(f"{label}: head に /manifest.webmanifest への link[rel=manifest] が1つある",
              manifests == ["/manifest.webmanifest"], manifests)
    sections = tree.find("section", {"data-role": "push"})
    toggles = sections[0].find("button", {"data-role": "push-toggle"}) if len(sections) == 1 else []
    shape = {"sections": len(sections), "toggles": len(toggles),
             "data-push-state": sections[0].attrs.get("data-push-state") if sections else None,
             "disabled": "disabled" in toggles[0].attrs if toggles else None}
    rec.check(f"{label}: section[data-role=push] が1つあり、中に button[data-role=push-toggle] が1つある",
              len(sections) == 1 and len(toggles) == 1, shape)
    rec.check(f"{label}: サーバーが返す通知の欄は data-push-state=loading で、ボタンが disabled",
              shape["data-push-state"] == "loading" and shape["disabled"] is True, shape)
    rows = sections[0].find("p", {"data-role": "install"}) if len(sections) == 1 else []
    install = {"rows": len(rows), "data-install-state": rows[0].attrs.get("data-install-state") if rows else None,
               "hidden": "hidden" in rows[0].attrs if rows else None,
               "buttons": len(rows[0].find("button", {"data-role": "install-button"})) if rows else 0}
    rec.check(f"{label}: 通知の欄に、data-install-state=loading で hidden の p[data-role=install] と入れるボタンが1つずつある",
              install == {"rows": 1, "data-install-state": "loading", "hidden": True, "buttons": 1}, install)


def check_pwa_assets(rec: Recorder) -> None:
    manifest = rec.fetch("manifest", "/manifest.webmanifest")
    expect(rec, "/manifest.webmanifest", manifest, 200, "application/manifest+json")
    data = manifest.json() if isinstance(manifest.json(), dict) else {}
    rec.check("/manifest.webmanifest: name が x-tl-digest、start_url が /、display が standalone",
              (data.get("name"), data.get("start_url"), data.get("display")) == ("x-tl-digest", "/", "standalone"),
              {k: data.get(k) for k in ("name", "start_url", "display")})
    icons = [i for i in data.get("icons", []) if isinstance(i, dict)] if isinstance(data.get("icons"), list) else []
    sizes = {i.get("sizes") for i in icons if "any" in str(i.get("purpose", "any")).split()}
    rec.check("/manifest.webmanifest: icons に purpose any の 192x192 と 512x512、purpose maskable の1件がある",
              MANIFEST_ICON_SIZES <= sizes and any("maskable" in str(i.get("purpose", "")).split() for i in icons),
              [(i.get("src"), i.get("sizes"), i.get("purpose")) for i in icons])
    for src in dict.fromkeys(i.get("src") for i in icons):
        if not isinstance(src, str) or not src.startswith("/"):
            rec.check(f"manifest の icon {src}: src が / から始まる", False, src)
            continue
        resp = rec.fetch(f"icon {src}", src)
        expect(rec, f"manifest の icon {src}", resp, 200, "image/png")
        check_same_as_checkout(rec, src, resp)
    for path, types in FIXED_ICONS:
        resp = rec.fetch(f"icon {path}", path)
        rec.check(f"{path}: 状態コードが 200", resp.status == 200, {"status": resp.status, "error": resp.error})
        rec.check(f"{path}: content-type が {' か '.join(sorted(types))}", resp.ctype in types, resp.ctype)
        check_same_as_checkout(rec, path, resp)
    worker = rec.fetch("service worker", "/sw.js")
    rec.check("/sw.js: 状態コードが 200", worker.status == 200, {"status": worker.status, "error": worker.error})
    rec.check("/sw.js: content-type が javascript", "javascript" in worker.ctype, worker.ctype)


def check_same_as_checkout(rec: Recorder, path: str, resp: Resp) -> None:
    local = PUBLIC_DIR / path.lstrip("/")
    want = hashlib.sha256(local.read_bytes()).hexdigest() if local.is_file() else None
    got = hashlib.sha256(resp.body).hexdigest() if resp.status == 200 else None
    rec.check(f"{path}: 中身が、検証する checkout の web/public{path}（mark.svg から作った印）と同じバイト列",
              want is not None and want == got, {"checkout": want, "served": got})


SW_PROBE = ("(async () => { const sw = navigator.serviceWorker; const r = sw ? await sw.getRegistration('/') : undefined; "
            "const s = document.querySelector('section[data-role=push]'); "
            "return JSON.stringify({serviceWorker: Boolean(sw), scope: r ? r.scope : null, "
            "active: r && r.active ? r.active.state : null, script: r && r.active ? r.active.scriptURL : null, "
            "pushState: s ? s.dataset.pushState : null, permission: typeof Notification === 'undefined' ? null "
            ": Notification.permission}); })()")


def check_service_worker(rec: Recorder, summary: dict, session: str, seconds: float = 20) -> None:
    label = "ブラウザ トップ（headless）"
    opened = agent_browser(rec.evid, session, "open", rec.base + "/")
    seen: dict = {}
    deadline = time.time() + seconds
    while time.time() < deadline:
        seen = eval_json(rec.evid, session, SW_PROBE)
        if seen.get("active") == "activated" and seen.get("pushState") not in (None, "loading", "busy"):
            break
        time.sleep(1)
    summary["service_worker"] = seen
    rec.check(f"{label}: 開けた", opened.returncode == 0, {"exit": opened.returncode, "stderr": opened.stderr[-500:]})
    rec.check(f"{label}: service worker が scope {rec.base}/ で /sw.js を登録し、active が activated になる",
              seen.get("scope") == rec.base + "/" and seen.get("script") == rec.base + "/sw.js"
              and seen.get("active") == "activated", seen)
    rec.check(f"{label}: data-push-state が loading から取り決めの値に変わる", seen.get("pushState") in PUSH_STATES, seen)


def check_installability(rec: Recorder, summary: dict, session: str) -> None:
    label = "ブラウザ トップ（headless）"
    lines = agent_browser(rec.evid, session, "get", "cdp-url").stdout.strip().splitlines()
    cdp = lines[-1] if lines else ""
    proc = subprocess.run(["bun", str(INSTALLABILITY), cdp, rec.base + "/"], capture_output=True, text=True, timeout=60)
    try:
        seen = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        seen = {"exit": proc.returncode, "stdout": proc.stdout[-500:], "stderr": proc.stderr[-500:]}
    summary["installability"] = seen
    rec.check(f"{label}: CDP の Page.getAppManifest が {rec.base}/manifest.webmanifest を読んでいる",
              seen.get("manifestUrl") == rec.base + "/manifest.webmanifest" and seen.get("manifestErrors") == [],
              {k: seen.get(k) for k in ("manifestUrl", "manifestErrors", "manifestError", "browser")})
    rec.check(f"{label}: CDP の Page.getInstallabilityErrors が空の配列（Chromium がアプリとして入れられると判定する）",
              seen.get("installabilityErrors") == [], {k: seen.get(k) for k in ("installabilityErrors", "installabilityError")})


INSTALL_PROBE = (
    "JSON.stringify((() => { const r = document.querySelector('[data-role=install]'); "
    "const s = document.querySelector('section[data-role=push]'); if (!r || !s) return {found: false}; "
    "const b = r.getBoundingClientRect(); const p = s.getBoundingClientRect(); "
    "return {found: true, state: r.dataset.installState, hidden: r.hidden, shown: r.offsetParent !== null && b.width > 0, "
    "inside: b.left >= p.left - 1 && b.right <= p.right + 1 && b.top >= p.top - 1 && b.bottom <= p.bottom + 1, "
    "overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth, "
    "prompted: window.__xtlPrompted ?? null, width: window.innerWidth}; })())")
FAKE_OFFER = ("(() => { window.__xtlPrompted = 0; const e = new Event('beforeinstallprompt'); "
              "e.prompt = () => { window.__xtlPrompted += 1; return Promise.resolve({outcome: 'dismissed'}); }; "
              "window.dispatchEvent(e); return 'dispatched'; })()")


def check_install_button(rec: Recorder, summary: dict, session: str) -> None:
    label = "ブラウザ トップ（headless）の入れるボタン"
    before: dict = {}
    deadline = time.time() + 10
    while time.time() < deadline:
        before = eval_json(rec.evid, session, INSTALL_PROBE)
        if before.get("state") not in (None, "loading"):
            break
        time.sleep(0.5)
    rec.check(f"{label}: install.js が動き、beforeinstallprompt を受けるまで隠れている（waiting は隠れ、"
              "Chromium が本物の event を送った後の offered だけが出ている）",
              (before.get("state"), before.get("hidden"), before.get("shown")) in (("waiting", True, False), ("offered", False, True)),
              before)
    agent_browser(rec.evid, session, "eval", FAKE_OFFER)
    shots = rec.evid / "screenshots"
    shots.mkdir(exist_ok=True)
    offered: dict = {}
    for width, height in VIEWPORTS:
        agent_browser(rec.evid, session, "set", "viewport", str(width), str(height))
        agent_browser(rec.evid, session, "scrollintoview", "section[data-role=push]")
        agent_browser(rec.evid, session, "wait", str(SETTLE_MS))
        shot = shots / f"install-{width}.png"
        agent_browser(rec.evid, session, "screenshot", str(shot))
        seen = offered[width] = eval_json(rec.evid, session, INSTALL_PROBE)
        rec.check(f"{label} 幅{width}: beforeinstallprompt の後に出て（offered）、通知の欄の中に収まり、横にはみ出さない",
                  seen.get("state") == "offered" and seen.get("shown") is True and seen.get("inside") is True
                  and seen.get("overflow") == 0 and seen.get("width") == width, seen)
        rec.check(f"{label} 幅{width}: ボタンの出た通知の欄のスクショが残った", shot.exists() and shot.stat().st_size > 0, str(shot))
    agent_browser(rec.evid, session, "click", "button[data-role=install-button]")
    after = eval_json(rec.evid, session, INSTALL_PROBE)
    summary["install_button"] = {"before": before, "real_offer_before_fake": before.get("state") == "offered",
                                 "offered": offered, "after_click": after}
    rec.check(f"{label}: 押すと受け取った event の prompt() を1回呼び、隠れる（prompted）",
              after.get("prompted") == 1 and after.get("state") == "prompted" and after.get("hidden") is True
              and after.get("shown") is False, after)


def check_pwa(rec: Recorder, summary: dict, session: str) -> None:
    check_pwa_page(rec, "トップ / の PWA", parse_html(rec.fetch("front pwa", "/").body))
    check_pwa_assets(rec)
    check_service_worker(rec, summary, session)
    check_installability(rec, summary, session)
    check_install_button(rec, summary, session)


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def b64url_bytes(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@dataclass
class PushReceiver:
    base: str
    log: Path
    public_key: str = ""
    private_key: str = ""

    def control(self, path: str, data: dict | None = None) -> dict:
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(self.base + path, data=body, method="GET" if data is None else "POST",
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=10) as r:
            return json.loads(r.read())

    def subscriber(self, endpoint: str, status: int = 201, delay_ms: int = 0) -> dict:
        return self.control("/control/subscribers", {"endpoint": endpoint, "status": status, "delay_ms": delay_ms})

    def deliveries(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines() if line.strip()]

    def wait_for(self, count: int, seconds: float = 30) -> list[dict]:
        deadline = time.time() + seconds
        while time.time() < deadline and len(self.deliveries()) < count:
            time.sleep(0.5)
        return self.deliveries()


def start_receiver(scratch: Path, evid: Path, rec: Recorder, summary: dict) -> tuple[subprocess.Popen | None, PushReceiver | None]:
    port = free_port()
    receiver = PushReceiver(f"http://127.0.0.1:{port}", evid / "push-deliveries.jsonl")
    cmd = ["bun", "run", str(RECEIVER), "--webpush", str(scratch / "tests" / "webpush.ts"), "--port", str(port),
           "--log", str(receiver.log)]
    proc = subprocess.Popen(cmd, cwd=scratch, stdout=(evid / "push-receiver.log").open("w"), stderr=subprocess.STDOUT,
                            start_new_session=True)
    summary["push_receiver"] = {"pid": proc.pid, "port": port, "command": cmd}
    ready = False
    deadline = time.time() + 30
    while time.time() < deadline and proc.poll() is None and not ready:
        try:
            ready = receiver.control("/control/health") == {"ok": True}
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(0.5)
    keys = receiver.control("/control/vapid") if ready else {}
    receiver.public_key, receiver.private_key = keys.get("publicKey", ""), keys.get("privateKey", "")
    ok = rec.check("通知の受け口が立ち、実行ごとの VAPID の鍵を返す",
                   ready and len(b64url_bytes(receiver.public_key)) == 65 and len(b64url_bytes(receiver.private_key)) == 32,
                   {"ready": ready, "exit": proc.poll()})
    if receiver.public_key:
        rec.redactions = {receiver.private_key: "<VAPID_PRIVATE_KEY>", receiver.public_key: "<VAPID_PUBLIC_KEY>"}
    return proc, receiver if ok else None


def subscription_body(sub: dict, **changes) -> bytes:
    keys = {**sub["keys"], **changes.pop("keys", {})}
    return json.dumps({"endpoint": sub["endpoint"], "expirationTime": None, "keys": keys, **changes}).encode()


def push_call(rec: Recorder, label: str, method: str, body: bytes) -> Resp:
    return rec.fetch(label, "/api/push/subscriptions", method=method, body=body)


def check_push_api(rec: Recorder, push: PushReceiver, tag: str) -> None:
    key = rec.fetch("push key", "/api/push/key")
    expect(rec, "GET /api/push/key", key, 200, "application/json")
    got = key.json()
    rec.check("GET /api/push/key: ok が true で、publicKey が台本の作った VAPID の公開鍵と同じ",
              got.get("ok") is True and got.get("publicKey") == push.public_key,
              {"ok": got.get("ok"), "same": got.get("publicKey") == push.public_key, "keys": sorted(got)})

    probe = push.subscriber(f"https://fcm.googleapis.com/fcm/send/xtl-verify-{tag}-api")
    p256dh, auth = b64url_bytes(probe["keys"]["p256dh"]), b64url_bytes(probe["keys"]["auth"])
    bad = [
        ("endpoint が http", subscription_body({**probe, "endpoint": probe["endpoint"].replace("https://", "http://", 1)})),
        ("endpoint のホストが push のサービスでない", subscription_body({**probe, "endpoint": f"https://example.com/push/xtl-verify-{tag}"})),
        ("p256dh が 64 バイト", subscription_body(probe, keys={"p256dh": b64url(p256dh[:64])})),
        ("auth が 15 バイト", subscription_body(probe, keys={"auth": b64url(auth[:15])})),
        ("本文が JSON でない", b"not json"),
    ]
    for name, body in bad:
        expect(rec, f"POST /api/push/subscriptions（{name}）", push_call(rec, f"push subscribe bad {name}", "POST", body),
               400, "application/json")
    big = subscription_body(probe, padding="x" * (PUSH_BODY_MAX_BYTES + 1))
    expect(rec, f"POST /api/push/subscriptions（本文が {PUSH_BODY_MAX_BYTES} バイトを超える）",
           push_call(rec, "push subscribe too large", "POST", big), 413, "application/json")
    for name, status, created in (("新しい購読", 201, True), ("同じ endpoint の購読", 200, False)):
        resp = push_call(rec, f"push subscribe {name}", "POST", subscription_body(probe))
        expect(rec, f"POST /api/push/subscriptions（{name}）", resp, status, "application/json")
        rec.check(f"POST /api/push/subscriptions（{name}）: created が {str(created).lower()}",
                  resp.json() == {"ok": True, "created": created}, resp.body[:300].decode(errors="replace"))
    target = json.dumps({"endpoint": probe["endpoint"]}).encode()
    for name, deleted in (("登録した endpoint の解除", True), ("解除済みの endpoint の解除", False)):
        resp = push_call(rec, f"push unsubscribe {name}", "DELETE", target)
        expect(rec, f"DELETE /api/push/subscriptions（{name}）", resp, 200, "application/json")
        rec.check(f"DELETE /api/push/subscriptions（{name}）: deleted が {str(deleted).lower()}",
                  resp.json() == {"ok": True, "deleted": deleted}, resp.body[:300].decode(errors="replace"))
    wrong = json.dumps({"endpoint": probe["endpoint"].replace("https://", "http://", 1)}).encode()
    expect(rec, "DELETE /api/push/subscriptions（endpoint が http）",
           push_call(rec, "push unsubscribe bad", "DELETE", wrong), 400, "application/json")


def push_subscribers(push: PushReceiver, tag: str) -> list[dict]:
    plans = [
        ("fcm", f"https://fcm.googleapis.com/fcm/send/xtl-verify-{tag}-ok", 201, 0, True),
        ("mozilla-slow", f"https://updates.push.services.mozilla.com/wpush/v2/xtl-verify-{tag}-slow", 201, PUSH_SLOW_MS, True),
        ("apple-410", f"https://web.push.apple.com/xtl-verify-{tag}-gone", 410, 0, False),
        ("windows-404", f"https://wns2-par02p.notify.windows.com/w/?token=xtl-verify-{tag}-missing", 404, 0, False),
        ("fcm-500", f"https://fcm.googleapis.com/fcm/send/xtl-verify-{tag}-error", 500, 0, True),
    ]
    return [{"name": name, "status": status, "delay_ms": delay, "kept": kept,
             **push.subscriber(endpoint, status=status, delay_ms=delay)}
            for name, endpoint, status, delay, kept in plans]


def register_push_subscribers(rec: Recorder, subs: list[dict]) -> None:
    got = {s["name"]: push_call(rec, f"push subscribe {s['name']}", "POST", subscription_body(s)).json() for s in subs}
    rec.check(f"送る確かめの購読 {len(subs)} 件（返す状態コード {sorted({s['status'] for s in subs})}）を登録すると、全部 created が true",
              all(v == {"ok": True, "created": True} for v in got.values()), got)


def fresh_issue() -> dict:
    sent_at = datetime.now(JST).replace(microsecond=0).isoformat()
    return issue(sent_at, "ja", "digest", [
        topic("e1", "通知の確かめ 1 本目", summary="今の号。"),
        topic("e2", "通知の確かめ 2 本目", take="所感。"),
        topic("e3", "通知の確かめ 3 本目", summary="3件目まで通知に載る。"),
        topic("e4", "通知に載らない 4 本目", summary="4件目は通知に載らない。"),
    ])


def notice_for(item: dict) -> dict:
    _, month, day = item["id"][:10].split("-")
    hm = item["id"][11:]
    return {"title": f"{item['title']} {int(month)}/{int(day)} {hm[:2]}:{hm[2:]}",
            "body": "\n".join(t["title"] for t in item["topics"][:PUSH_HEADLINES]),
            "url": f"/issues/{item['id']}", "tag": f"issue-{item['id']}"}


def origin_of(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def check_push_sending(rec: Recorder, summary: dict, push: PushReceiver, subs: list[dict], token: str) -> None:
    time.sleep(2)
    old = push.deliveries()
    rec.check("古い sent_at の号（A、B、C、B の上書き、ページ送りの38号、C2、D）の POST では受け口に何も届かない",
              old == [], [d.get("endpoint") for d in old])

    fresh = fresh_issue()
    started = time.monotonic()
    created = post(rec, "post fresh", fresh, token)
    elapsed_ms = round((time.monotonic() - started) * 1000)
    summary["push_fresh_post"] = {"id": fresh["id"], "sent_at": fresh["sent_at"], "elapsed_ms": elapsed_ms,
                                  "slow_subscriber_ms": PUSH_SLOW_MS}
    expect(rec, "POST /api/issues（sent_at が今の号）", created, 201, "application/json")
    rec.check("POST /api/issues（sent_at が今の号）: created が true",
              created.json() == {"ok": True, "id": fresh["id"], "created": True}, created.body[:300].decode(errors="replace"))
    rec.check(f"POST /api/issues（sent_at が今の号）: 応答が遅い購読（{PUSH_SLOW_MS}ms）を待たずに返る",
              elapsed_ms < PUSH_SLOW_MS, elapsed_ms)

    got = push.wait_for(len(subs))
    counts = Counter(d.get("endpoint") for d in got)
    rec.check(f"今の号の POST で、登録した購読 {len(subs)} 件に1通ずつ届き、ほかの endpoint には届かない",
              counts == Counter(s["endpoint"] for s in subs), dict(counts))
    expected = notice_for(fresh)
    rec.check("届いた通知が全部復号でき、title、body、url、tag が今の号から作った値と同じ",
              bool(got) and all(d.get("payload") == expected for d in got),
              {"expected": expected, "got": [(d.get("endpoint"), d.get("payload"), d.get("error")) for d in got]})
    now = time.time()
    rec.check("届いた通知の VAPID の署名が合い、aud が endpoint の origin、sub が Worker の origin、exp が24時間以内",
              bool(got) and all(d["vapid"].get("ok") and d["vapid"].get("aud") == origin_of(d["endpoint"])
                                and d["vapid"].get("sub") == rec.base and now < d["vapid"].get("exp", 0) <= now + 24 * 3600 + 60
                                for d in got),
              [(d.get("endpoint"), d.get("vapid")) for d in got])
    rec.check(f"届いた通知の Content-Encoding が aes128gcm で、TTL が {PUSH_TTL_SECONDS}",
              bool(got) and all(d["headers"].get("content-encoding") == "aes128gcm"
                                and d["headers"].get("ttl") == str(PUSH_TTL_SECONDS) for d in got),
              [(d.get("endpoint"), d.get("headers")) for d in got])

    time.sleep(2)
    again = post(rec, "post fresh again", fresh, token)
    expect(rec, "POST /api/issues（今の号の載せ直し）", again, 200, "application/json")
    rec.check("POST /api/issues（今の号の載せ直し）: created が false",
              again.json() == {"ok": True, "id": fresh["id"], "created": False}, again.body[:300].decode(errors="replace"))
    time.sleep(5)
    rec.check("今の号を載せ直しても、5秒待って新しく届かない", len(push.deliveries()) == len(got),
              {"before": len(got), "after": len(push.deliveries())})

    deleted = {s["name"]: push_call(rec, f"push unsubscribe {s['name']}", "DELETE",
                                    json.dumps({"endpoint": s["endpoint"]}).encode()).json().get("deleted")
               for s in subs}
    rec.check("410 と 404 を返した購読は消え、201 と 500 を返した購読は残る（DELETE の deleted で見る）",
              deleted == {s["name"]: s["kept"] for s in subs}, deleted)


class SourceOrigin:
    """SOURCE_FETCH_TEST_ORIGIN の受け口。Worker がソースのページを取りに行く要求を受け、/a1/ のソースは 404、ほかは相対の og:image を返す。"""

    def __init__(self):
        self.requests: list[dict] = []
        origin = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                url = (query.get("url") or [""])[0]
                origin.requests.append({"url": url, "x-source-url": self.headers.get("x-source-url")})
                parts = urllib.parse.urlsplit(url)
                slug = "-".join(p for p in parts.path.split("/") if p and p != "source")
                if "/a1/" in parts.path:
                    self.send_response(404)
                    self.end_headers()
                    return
                body = f'<!doctype html><html><head><meta property="og:image" content="/og/{slug}.png"></head><body></body></html>'.encode()
                self.send_response(200)
                self.send_header("content-type", "text/html; charset=utf-8")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def wait_for(self, count: int, seconds: float) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline and len(self.requests) < count:
            time.sleep(0.2)
        return len(self.requests) >= count

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def og_image_of(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    slug = "-".join(p for p in parts.path.split("/") if p and p != "source")
    return f"{parts.scheme}://{parts.netloc}/og/{slug}.png"


def check_source_images(rec: Recorder, origin: SourceOrigin, front: Node, token: str) -> None:
    rec.check("ソースの取得の要求が全部 x-source-url を持ち、元の URL と同じ",
              bool(origin.requests) and all(r["x-source-url"] == r["url"] for r in origin.requests), origin.requests[:5])
    fixtures = (FIXTURE_A, FIXTURE_B, FIXTURE_C)
    sources = sorted({u for item in fixtures for t in item["topics"] for u in t["sources"][:2]})
    rec.check(f"A、B、C、B の上書きを載せた後、各トピックの先頭2件のソース {len(sources)} 件を1回ずつ取りに行き、上書きで増えない",
              sorted(r["url"] for r in origin.requests) == sources, sorted(r["url"] for r in origin.requests))
    b1, c1 = FIXTURE_B["topics"][0]["sources"][0], FIXTURE_C["topics"][0]["sources"][0]
    got = {"B#1": thumb_of(front, FIXTURE_B["id"], 1), "C#1": thumb_of(front, FIXTURE_C["id"], 1)}
    rec.check("トップ /: og:image の取れたトピックは、相対の og:image をページの URL で絶対にした画像をサムネにする",
              got == {"B#1": [og_image_of(b1)], "C#1": [og_image_of(c1)]}, got)
    unauthorized = rec.fetch("backfill no token", "/api/source-images/backfill", method="POST", body=b"{}")
    expect(rec, "POST /api/source-images/backfill（token なし）", unauthorized, 401, "application/json")
    filled = rec.fetch("backfill", "/api/source-images/backfill", method="POST", body=b"{}", auth=token, auth_kind="right")
    expect(rec, "POST /api/source-images/backfill", filled, 200, "application/json")
    data = filled.json()
    rec.check("POST /api/source-images/backfill: 取りに行った後なので processed と remaining が 0",
              data.get("ok") is True and data.get("processed") == 0 and data.get("remaining") == 0, data)


BROKEN_THUMBS_PROBE = ("(async () => { for (const el of document.querySelectorAll('[data-role=word-topic], [data-role=topic-link]')) "
                       "{ el.scrollIntoView(); await new Promise(r => setTimeout(r, 150)); } "
                       "const og = () => [...document.querySelectorAll('[data-role=thumb] img')]"
                       ".filter(i => i.src.startsWith('https://example.com/og/')); "
                       "const deadline = Date.now() + 8000; while (og().length && Date.now() < deadline) "
                       "await new Promise(r => setTimeout(r, 200)); return JSON.stringify({left: og().length, "
                       "topics: document.querySelectorAll('[data-role=word-topic]').length}); })()")


def check_broken_thumbs(rec: Recorder, summary: dict, session: str, front: Node, topics: int) -> None:
    label = "ブラウザ トップ（headless）"
    served = [n.attrs.get("src") for n in front.find("img") if (n.attrs.get("src") or "").startswith("https://example.com/og/")]
    agent_browser(rec.evid, session, "open", rec.base + "/")
    seen = eval_json(rec.evid, session, BROKEN_THUMBS_PROBE)
    summary["broken_thumbs"] = {"served": len(served), **seen}
    rec.check(f"{label}: HTML にある読めない og:image {len(served)} 枚（example.com/og/ は 404）は、サムネの枠ごと消え、"
              f"トピックは {topics} 件とも残る",
              len(served) > 0 and seen.get("left") == 0 and seen.get("topics") == topics, summary["broken_thumbs"])


def drive_local(rec: Recorder, summary: dict, session: str, token: str, wrong: str, push: PushReceiver,
                origin: SourceOrigin) -> None:
    base = rec.base
    check_front(rec, "空のトップ /", rec.fetch("front empty", "/"), [], expected_top=[])
    empty = rec.fetch("archive empty", "/archive")
    check_index(rec, "空のバックナンバー /archive", empty, expected_ids=[])
    rec.check("空のバックナンバー /archive: data-role=empty が出る", bool(parse_html(empty.body).find(attrs={"data-role": "empty"})))
    check_keyword_list(rec, "語が無いときの /keywords", rec.fetch("keywords empty", "/keywords"), [])
    check_api_keywords(rec, "語が無いときの /api/keywords", rec.fetch("api keywords empty", "/api/keywords"), [])

    tag = secrets.token_hex(4)
    check_push_api(rec, push, tag)
    subs = push_subscribers(push, tag)
    register_push_subscribers(rec, subs)

    check_unauthorized(rec, body_of(FIXTURE_A), wrong, "正しい号")
    check_state_unauthorized(rec, token, "NEWS_API_TOKEN の値。STATE_API_TOKEN は置いていない")
    gone = rec.fetch("issue A after 401", f"/issues/{FIXTURE_A['id']}.json")
    rec.check("401 の POST では号ができていない", gone.status == 404, gone.status)
    not_json = rec.fetch("post not json", "/api/issues", method="POST", body=b"not json", auth=token, auth_kind="right")
    expect(rec, "POST /api/issues（本文が JSON でない）", not_json, 400, "application/json")
    shape = post(rec, "post id mismatch", {**FIXTURE_A, "id": "2026-12-01-1001"}, token)
    expect(rec, "POST /api/issues（id が sent_at と合わない）", shape, 400, "application/json")
    rec.check("POST /api/issues（id が sent_at と合わない）: problems に id がある",
              any(p.get("path") == "id" for p in shape.json().get("problems", [])), shape.body[:500].decode(errors="replace"))
    empty_obj = rec.fetch("post empty object", "/api/issues", method="POST", body=b"{}", auth=token, auth_kind="right")
    expect(rec, "POST /api/issues（{}）", empty_obj, 400, "application/json")

    for name, fixture in (("A", FIXTURE_A), ("B", FIXTURE_B), ("C", FIXTURE_C)):
        created = post(rec, f"post {name}", fixture, token)
        expect(rec, f"POST /api/issues（新しい号 {name}）", created, 201, "application/json")
        rec.check(f"POST /api/issues（新しい号 {name}）: created が true で id が返る",
                  created.json() == {"ok": True, "id": fixture["id"], "created": True},
                  created.body[:300].decode(errors="replace"))

    before = [FIXTURE_C, FIXTURE_B, FIXTURE_A]
    check_search(rec, "上書き前の検索 oldmark", rec.fetch("search oldmark before", "/search?q=oldmark"), {FIXTURE_B["id"]: [3]})
    counts_before = dict(check_api_keywords(rec, "上書き前の /api/keywords", rec.fetch("api keywords before", "/api/keywords"),
                                            keyword_list(before)))
    check_keyword_page(rec, "上書き前の /keywords?k=oldkw", rec.fetch("keyword oldkw before", keyword_query("oldkw")),
                       "oldkw", keyword_index(before)["oldkw"]["hits"])
    again = post(rec, "post B again", FIXTURE_B2, token)
    expect(rec, "POST /api/issues（同じ id の号 B を上書き）", again, 200, "application/json")
    rec.check("POST /api/issues（同じ id の号 B を上書き）: created が false",
              again.json() == {"ok": True, "id": FIXTURE_B["id"], "created": False}, again.body[:300].decode(errors="replace"))

    expected_sources = {u for item in (FIXTURE_A, FIXTURE_B, FIXTURE_C) for t in item["topics"] for u in t["sources"][:2]}
    origin.wait_for(len(expected_sources), 15)
    time.sleep(SOURCE_SETTLE_SECONDS)
    issues = [FIXTURE_C, FIXTURE_B2, FIXTURE_A]
    ids = [i["id"] for i in issues]
    words = keyword_list(issues)
    front = check_front(rec, "トップ /", rec.fetch("front", "/"), [stored(i) for i in issues], expected_top=words)
    check_source_images(rec, origin, front, token)
    check_broken_thumbs(rec, summary, session, front, sum(len(i["topics"]) for i in issues))
    rec.check("トップ /: og:image の無い A の1つ目のトピックは、投稿の最初の画像を小さい版でサムネにする",
              thumb_of(front, FIXTURE_A["id"], 1) == [POST_IMAGES[0] + "?name=small"], thumb_of(front, FIXTURE_A["id"], 1))
    check_index(rec, "バックナンバー /archive", rec.fetch("archive", "/archive"), expected_ids=ids,
                expected_topics={i["id"]: len(i["topics"]) for i in issues})
    for position, fixture in enumerate(issues):
        newer = ids[position - 1] if position > 0 else None
        older = ids[position + 1] if position + 1 < len(ids) else None
        path = f"/issues/{fixture['id']}"
        check_issue_page(rec, f"号のページ {path}", rec.fetch(f"issue {fixture['id']}", path), stored(fixture), older, newer)
        check_issue_json(rec, f"{path}.json", rec.fetch(f"issue {fixture['id']} json", f"{path}.json"), stored(fixture))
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

    check_keyword_list(rec, "キーワード索引 /keywords", rec.fetch("keywords", "/keywords"), words)
    check_keyword_list(rec, "k が空の /keywords?k=", rec.fetch("keywords blank", "/keywords?k="), words)
    check_keyword_pages(rec, issues)
    counts = dict(check_api_keywords(rec, "/api/keywords", rec.fetch("api keywords", "/api/keywords"), words))
    rec.check("上書きで Node.js を外すと、/api/keywords の Node.js の count が1減る",
              counts_before.get("Node.js") == 2 and counts.get("Node.js") == 1,
              {"before": counts_before.get("Node.js"), "after": counts.get("Node.js")})
    rec.check("上書きで0件になった oldkw が /api/keywords から消える", "oldkw" in counts_before and "oldkw" not in counts,
              {"before": counts_before.get("oldkw"), "after": counts.get("oldkw")})
    check_api_keywords(rec, "/api/keywords?limit=1", rec.fetch("api keywords limit=1", "/api/keywords?limit=1"), words[:1])

    summary["screenshots"] = screenshots(rec, session, [
        ("front", "/"), ("archive", "/archive"), ("keywords", "/keywords"), ("keyword", keyword_query("Node.js")),
        ("issue-latest", f"/issues/{ids[0]}")])
    check_pwa(rec, summary, session)

    fillers = [filler(m) for m in range(38)]
    statuses = [post(rec, f"post filler {f['id']}", f, token).status for f in fillers]
    rec.check("ページ送り用の号 38 件の POST が全部 201", statuses == [201] * len(fillers), statuses)
    all_ids = ids + sorted((f["id"] for f in fillers), reverse=True)
    _, older_href = check_index(rec, "41 号のときの /archive", rec.fetch("archive 41", "/archive"),
                                expected_ids=all_ids[:PAGE_SIZE])
    rec.check("41 号のときの /archive: a[data-nav=older-page] が 40 番目の号より前を指す",
              older_href == f"/archive?before={all_ids[PAGE_SIZE - 1]}", older_href)
    if older_href:
        _, after = check_index(rec, "2ページ目の /archive", rec.fetch("archive page 2", older_href),
                               expected_ids=all_ids[PAGE_SIZE:])
        rec.check("2ページ目の /archive: older-page が無い", after is None, after)
    check_feed(rec, "41 号のときの /feed.xml", rec.fetch("feed 41", "/feed.xml"), base, all_ids, all_ids[0])
    check_redirect(rec, f"/?before={all_ids[PAGE_SIZE - 1]}", f"/?before={all_ids[PAGE_SIZE - 1]}",
                   f"/archive?before={all_ids[PAGE_SIZE - 1]}")
    check_redirect(rec, "/?before=bad", "/?before=bad", "/archive")

    many = keyword_list(issues + fillers)
    front_many = expect_page(rec, "41 号のときのトップ /", rec.fetch("front 41", "/"), "front")
    check_top_keywords(rec, "41 号のときのトップ /", front_many, word_front(issues + fillers, many)[0])
    check_word_front(rec, "41 号のときのトップ /", front_many, [stored(i) for i in issues + fillers], many)
    check_api_keywords(rec, f"{len(many)} 語のときの /api/keywords", rec.fetch("api keywords many", "/api/keywords"),
                       many[:KEYWORDS_DEFAULT_LIMIT])
    check_api_keywords(rec, "/api/keywords?limit=abc", rec.fetch("api keywords limit=abc", "/api/keywords?limit=abc"),
                       many[:KEYWORDS_DEFAULT_LIMIT])
    check_api_keywords(rec, "/api/keywords?limit=0", rec.fetch("api keywords limit=0", "/api/keywords?limit=0"), many[:1])
    check_api_keywords(rec, "/api/keywords?limit=1000", rec.fetch("api keywords limit=1000", "/api/keywords?limit=1000"),
                       many[:500])

    created_c2 = post(rec, "post C2", FIXTURE_C2, token)
    expect(rec, "POST /api/issues（C と同じ日の号 C2）", created_c2, 201, "application/json")
    with_c2 = issues + fillers + [FIXTURE_C2]
    check_front(rec, "C と同じ日に C2 があるときのトップ /", rec.fetch("front same day", "/"), [stored(i) for i in with_c2],
                expected_top=keyword_list(with_c2))

    path_d = f"/issues/{FIXTURE_D['id']}"
    first, rest = FIXTURE_D["topics"][0], FIXTURE_D["topics"][1:]
    for name, bad in (("文字列", "Rust"), ("object", {"word": "Rust"})):
        resp = post(rec, f"post D keywords {name}", {**FIXTURE_D, "topics": [{**first, "keywords": bad}, *rest]}, token)
        expect(rec, f"POST /api/issues（keywords が配列でなく{name}）", resp, 400, "application/json")
    gone_d = rec.fetch("issue D after 400", f"{path_d}.json")
    rec.check("keywords が配列でない POST では号ができていない", gone_d.status == 404, gone_d.status)
    created_d = post(rec, "post D", FIXTURE_D, token)
    expect(rec, "POST /api/issues（整えて受け取る語の号 D）", created_d, 201, "application/json")
    rec.check(f"POST /api/issues（整えて受け取る語の号 D）: keywords_dropped が捨てた数 {dropped_keywords(FIXTURE_D)}",
              created_d.json() == {"ok": True, "id": FIXTURE_D["id"], "created": True,
                                   "keywords_dropped": dropped_keywords(FIXTURE_D)},
              created_d.body[:300].decode(errors="replace"))
    json_d = check_issue_json(rec, f"{path_d}.json", rec.fetch("issue D json", f"{path_d}.json"), stored(FIXTURE_D))
    images_d = [[p.get("images") for p in t["posts"]] for t in (json_d or {}).get("topics", [])]
    rec.check(f"号 D の posts の images: 配列でない値は無しになり、ほかは pbs.twimg.com の https だけを重複なしで{POST_IMAGES_MAX}枚まで残す",
              images_d == [[None], [], [], [POST_IMAGES[:POST_IMAGES_MAX]]], images_d)
    check_issue_page(rec, f"号のページ {path_d}", rec.fetch("issue D", path_d), stored(FIXTURE_D), None, all_ids[-1])
    with_d = keyword_list(issues + fillers + [FIXTURE_D])
    got_d = dict(check_api_keywords(rec, "号 D の後の /api/keywords?limit=500",
                                    rec.fetch("api keywords after D", "/api/keywords?limit=500"), with_d[:500]))
    kept_keys = {keyword_key(w): w for t in stored(FIXTURE_D)["topics"] for w in t["keywords"]}
    rec.check("号 D の捨てた語が /api/keywords に無く、残した語は1件ずつある",
              not any(keyword_key(w) in map(keyword_key, got_d) for w in D_DROPPED_WORDS)
              and all(got_d.get(w) == 1 for w in kept_keys.values()),
              {"kept": {w: got_d.get(w) for w in kept_keys.values()},
               "dropped": [w for w in got_d if keyword_key(w) in map(keyword_key, D_DROPPED_WORDS)]})

    check_push_sending(rec, summary, push, subs, token)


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
                     "port_5317_listeners_before": listening_pids(DEV_PORT), "front_app_before": front_app()}
    rec = Recorder(evid, "")
    scratch = Path(tempfile.mkdtemp(prefix="xtl-web-verify-"))
    session = f"xtl-verify-{evid.name.lower()}"
    token = secrets.token_hex(32)
    state: dict = {"server": None, "browser": False, "receiver": None, "push": None, "origin": None}

    def prepare() -> dict[str, str] | None:
        state["receiver"], state["push"] = start_receiver(scratch, evid, rec, summary)
        if state["push"] is None:
            return None
        state["origin"] = SourceOrigin()
        summary["source_origin"] = state["origin"].base
        return {"VAPID_PUBLIC_KEY": state["push"].public_key, "VAPID_PRIVATE_KEY": state["push"].private_key,
                "PUSH_TEST_RECEIVER": state["push"].base + "/push", "SOURCE_FETCH_TEST_ORIGIN": state["origin"].base}

    def drive() -> None:
        state["server"] = start_local(repo, scratch, evid, rec, summary, token, prepare=prepare)
        if state["server"] is not None and summary["server"]["ready"]:
            state["browser"] = True
            drive_local(rec, summary, session, token, secrets.token_hex(32), state["push"], state["origin"])

    def stopper(key: str, proc: subprocess.Popen):
        def stop():
            summary[key] = stop_server(proc)
            return not summary[key]["group_left"], summary[key]
        return stop

    try:
        guarded(rec, drive)
    finally:
        if state["origin"] is not None:
            summary["source_requests"] = state["origin"].requests
            state["origin"].stop()
        server = state["server"]
        if server is not None:
            attempt(rec, "止めた後、vite のプロセスグループが残っていない", stopper("server_stop", server))
            attempt(rec, "止めた後、使い捨てのポートが空いている",
                    lambda: (listening_pids(summary["server"]["port"]) == [], summary["server"]["port"]))
        if state["receiver"] is not None:
            attempt(rec, "止めた後、通知の受け口のプロセスグループが残っていない", stopper("push_receiver_stop", state["receiver"]))
            attempt(rec, "止めた後、通知の受け口のポートが空いている",
                    lambda: (listening_pids(summary["push_receiver"]["port"]) == [], summary["push_receiver"]["port"]))
        if state["browser"]:
            attempt(rec, "agent-browser のセッションを閉じた", lambda: (close_browser(session, evid) == 0, session))
        shutil.rmtree(scratch, ignore_errors=True)
        rec.check("使い捨てのディレクトリが消えている", not scratch.exists(), str(scratch))
        hidden = {"token": token} | {mark.strip("<>"): value for value, mark in rec.redactions.items()}
        attempt(rec, f"証拠のどのファイルにも、手元の {'、'.join(hidden)} が残っていない", lambda: (
            not (leaked := [(str(f), name) for f in evid.rglob("*") if f.is_file()
                            for name, value in hidden.items() if value and value.encode() in f.read_bytes()]), leaked))
        summary["front_app_after"] = front_app()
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
    every = published_issues(rec, rec, FRONT_WORD_ISSUES)
    top_resp = rec.fetch("api keywords top", f"/api/keywords?limit={TOP_KEYWORDS}")
    top = [(k["keyword"], k["count"]) for k in (top_resp.json() or {}).get("keywords", [])]
    rec.check(f"/api/keywords?limit={TOP_KEYWORDS} を読めた", top_resp.status == 200 and bool(top), top_resp.status)
    front = check_front(rec, "トップ /", rec.fetch("front", "/"), every, expected_top=top)
    thumbs = check_thumbs(rec, "トップ / の全体", front)
    marks = front.find(attrs={"data-mark": "icon"})
    summary["front_images"] = {"thumbs": len(thumbs), "icon_marks": len(marks)}
    rec.check("トップ /: 記事のサムネと語のアイコンが1つ以上ある", bool(thumbs) and bool(marks), summary["front_images"])
    index_ids, older_href = check_index(rec, "バックナンバー /archive", rec.fetch("archive", "/archive"))
    rec.check("バックナンバー /archive: 先頭の号が API の新しい順と同じ", index_ids[:len(ids)] == ids,
              {"archive": index_ids[:3], "api": ids})
    if len(index_ids) == PAGE_SIZE:
        rec.check("バックナンバー /archive: 40 号あるので older-page が最後の行より前を指す",
                  older_href == f"/archive?before={index_ids[-1]}", older_href)
        if older_href:
            check_index(rec, "2ページ目の /archive", rec.fetch("archive page 2", older_href))
    else:
        rec.check(f"バックナンバー /archive: {len(index_ids)} 号なので older-page が無い", older_href is None, older_href)
    check_redirect(rec, f"/?before={latest}", f"/?before={latest}", f"/archive?before={latest}")
    check_keyword_list(rec, "キーワード索引 /keywords", rec.fetch("keywords", "/keywords"), None)
    check_api_keywords(rec, "/api/keywords?limit=5", rec.fetch("api keywords limit=5", "/api/keywords?limit=5"), at_most=5)
    check_not_found(rec, "1999-01-01-0000")
    check_feed(rec, "/feed.xml", rec.fetch("feed", "/feed.xml"), PROD_BASE, None, latest)
    check_llms(rec, "/llms.txt", rec.fetch("llms", "/llms.txt"), PROD_BASE, [latest])
    check_api_paging(rec, "/api/issues のページ送り", PROD_BASE, ids)
    check_bad_search(rec, "1文字の検索", rec.fetch("search one char", "/search?q=z"))
    check_unauthorized(rec, b"{}", secrets.token_hex(32), "本文 {}")
    check_state_unauthorized(rec, secrets.token_hex(32), "実行ごとの乱数")
    check_prod_push(rec, summary)
    summary["screenshots"] = screenshots(rec, session, [
        ("front", "/"), ("archive", "/archive"), ("keywords", "/keywords"), ("issue-latest", f"/issues/{latest}")])
    check_pwa(rec, summary, session)


def check_prod_push(rec: Recorder, summary: dict) -> None:
    key = rec.fetch("push key", "/api/push/key")
    summary["push_key_status"] = key.status
    rec.check("GET /api/push/key: 状態コードが 200 か 503（本番の鍵をまだ入れていない）", key.status in (200, 503),
              {"status": key.status, "error": key.error})
    rec.check("GET /api/push/key: content-type が application/json", key.ctype == "application/json", key.ctype)
    if key.status == 200:
        public = key.json().get("publicKey", "")
        try:
            raw = b64url_bytes(public) if isinstance(public, str) else b""
        except ValueError:
            raw = b""
        rec.check("GET /api/push/key: publicKey が 65 バイトの非圧縮の点", len(raw) == 65 and raw[:1] == b"\x04", len(raw))
    want = 400 if key.status == 200 else 503
    resp = push_call(rec, "push subscribe {}", "POST", b"{}")
    expect(rec, f"POST /api/push/subscriptions（本文 {{}}。key が {key.status} なので {want}）", resp, want, "application/json")
    missing = json.dumps({"endpoint": f"https://fcm.googleapis.com/fcm/send/xtl-verify-missing-{secrets.token_hex(8)}"}).encode()
    resp = push_call(rec, "push unsubscribe missing", "DELETE", missing)
    expect(rec, "DELETE /api/push/subscriptions（登録の無い endpoint。D1 の push_subscriptions を引く）", resp, 200, "application/json")
    rec.check("DELETE /api/push/subscriptions（登録の無い endpoint）: deleted が false",
              resp.status == 200 and resp.json().get("deleted") is False, resp.body[:200].decode(errors="replace"))


def run_prod(repo: Path, evid: Path) -> int:
    summary: dict = {"scenario": "web-prod", "evidence": str(evid), "base": PROD_BASE, "source": source_state(repo),
                     "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "front_app_before": front_app()}
    session = f"xtl-verify-{evid.name.lower()}"
    rec = Recorder(evid, PROD_BASE)
    (evid / "command.txt").write_text(
        f"GET {PROD_BASE} の各ページと出口。POST /api/issues は token なしと実行ごとの乱数の token で、本文 {{}} の2回。"
        "POST /api/push/subscriptions は本文 {} の1回、DELETE は登録の無い endpoint の1回。Keychain の token は読まない\n")
    try:
        guarded(rec, lambda: drive_prod(rec, summary, session))
    finally:
        attempt(rec, "agent-browser のセッションを閉じた", lambda: (close_browser(session, evid) == 0, session))
        summary["front_app_after"] = front_app()
        write_summary(evid, summary, rec)
    return exit_code(rec)


PREVIEW_ISSUES_MAX = 200
PREVIEW_STAND_IN_IMAGES = ["https://pbs.twimg.com/media/DOhM30VVwAEpIHq.jpg", "https://pbs.twimg.com/media/DOhM30VVwAEpIHq?format=jpg"]
PREVIEW_STAND_IN_COUNTS = (2, 2, 1)
SOURCE_SETTLE_SECONDS = 2
PREVIEW_BACKFILL_CALLS = 40
PREVIEW_SHOTS = [("top", "/", False), ("full", "/", True), ("w1", "/#w1", False), ("w3", "/#w3", False), ("other", "/#w-other", False)]


def published_issues(rec: Recorder, src: Recorder, limit: int) -> list[dict]:
    listed = src.fetch("published list", "/api/issues?limit=100")
    data = listed.json() if listed.status == 200 else {}
    ids = [item["id"] for item in data.get("issues", [])]
    following = data.get("next")
    while following and len(ids) < limit:
        page = src.fetch("published list more", following.removeprefix(PROD_BASE))
        more = page.json() if page.status == 200 else {}
        ids += [item["id"] for item in more.get("issues", [])]
        following = more.get("next")
    issues = []
    for issue_id in ids[:limit]:
        resp = src.fetch(f"published {issue_id}", f"/issues/{issue_id}.json")
        if resp.status == 200:
            issues.append(resp.json())
    rec.check(f"本番の公開済みの号を新しい順に {len(ids[:limit])} 件見つけ、全部の .json を読めた",
              bool(ids) and len(issues) == len(ids[:limit]), {"ids": len(ids), "read": len(issues)})
    return issues


def preview_backfill(rec: Recorder, summary: dict, token: str) -> None:
    calls = []
    for _ in range(PREVIEW_BACKFILL_CALLS):
        resp = rec.fetch("backfill", "/api/source-images/backfill", method="POST", body=b"{}", auth=token,
                         auth_kind="right", timeout=120)
        data = resp.json() if resp.status == 200 else None
        calls.append({"status": resp.status, "body": data})
        if not isinstance(data, dict) or not data.get("remaining"):
            break
    summary["backfill"] = calls
    last = calls[-1] if calls else {}
    if calls and calls[0]["status"] == 404:
        rec.check("埋め戻しの口が無い版なので、サムネなしで撮る", True)
        return
    rec.check("埋め戻しの口が 200 を返し、remaining が 0 になった",
              last.get("status") == 200 and isinstance(last.get("body"), dict) and last["body"].get("remaining") == 0,
              calls[-3:])


def with_stand_in_images(issues: list[dict], summary: dict) -> list[dict]:
    """公開済みの号に投稿の画像が1枚も無いときだけ、最新の号の先頭3トピックの投稿に X の文書の例の画像を足す。"""
    if not issues or any(p.get("images") for item in issues for t in item["topics"] for p in t["posts"]):
        summary["stand_in_post_images"] = []
        return issues
    latest = max(issues, key=lambda i: i["id"])
    changed = json.loads(json.dumps(latest))
    placed = []
    for n, count in enumerate(PREVIEW_STAND_IN_COUNTS):
        if n < len(changed["topics"]) and changed["topics"][n]["posts"]:
            changed["topics"][n]["posts"][0]["images"] = PREVIEW_STAND_IN_IMAGES[:count]
            placed.append(f"{latest['id']}#{n + 1}")
    summary["stand_in_post_images"] = placed
    return [changed if item is latest else item for item in issues]


def source_image_counts(scratch: Path) -> dict:
    found = [f for f in (scratch / ".void").rglob("*.sqlite") if "/d1/" in str(f)]
    for path in found:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'source_images'").fetchone():
                rows = db.execute("SELECT status, COUNT(*) FROM source_images GROUP BY status").fetchall()
                return {status: count for status, count in rows}
    return {}


def drive_preview(rec: Recorder, summary: dict, session: str, token: str, backfill: bool, scratch: Path) -> None:
    issues = with_stand_in_images(published_issues(rec, Recorder(rec.evid / "published", PROD_BASE), PREVIEW_ISSUES_MAX), summary)
    posted = [post(rec, f"post {item['id']}", item, token) for item in sorted(issues, key=lambda i: i["id"])]
    rec.check("公開済みの号を全部、手元に POST できた（201）", posted and all(r.status == 201 for r in posted),
              [r.status for r in posted if r.status != 201][:5])
    if backfill:
        preview_backfill(rec, summary, token)
        summary["source_images"] = source_image_counts(scratch)
    topics = sum(len(item["topics"]) for item in issues)
    front = expect_page(rec, "トップ /（公開済みの号）", rec.fetch("front", "/"), "front")
    today = check_front_today(rec, "トップ /（公開済みの号）", front, issues)
    summary["front_today"] = [{"id": item["id"], "topics": len(item["topics"]),
                               "summary_chars": [len(t.get("summary") or "") for t in item["topics"]]} for item in today]
    refs = [(n.attrs.get("data-issue-id"), n.attrs.get("data-topic")) for n in front.find(attrs={"data-role": "word-topic"})]
    rec.check(f"トップ /: 全部のトピック {topics} 件が、語の欄かそのほかの欄に1回ずつ出る",
              sorted(refs) == sorted((item["id"], str(n)) for item in issues for n in range(1, len(item["topics"]) + 1)),
              {"shown": len(refs), "unique": len(set(refs)), "topics": topics})
    thumbs = front.find(attrs={"data-role": "thumb"})
    summary["front_counts"] = {"topics": topics, "sections": len(front.find(attrs={"data-role": "word-section"})),
                               "others": len(front.find(attrs={"data-role": "other-topics"})), "thumbs": len(thumbs),
                               "icon_marks": len(front.find(attrs={"data-mark": "icon"})),
                               "text_marks": len(front.find(attrs={"data-mark": "text"}))}
    shots = list(PREVIEW_SHOTS)
    with_posts = [n.attrs.get("id") for n in front.find("section", {"data-role": "word-section"})
                  if n.first(attrs={"data-role": "post-images"}) is not None]
    if with_posts:
        shots.append(("posts", f"/#{with_posts[0]}", False))
    shots_dir = rec.evid / "screenshots"
    shots_dir.mkdir(exist_ok=True)
    summary["screenshots"] = []
    for width, height in VIEWPORTS:
        for name, path, full in shots:
            agent_browser(rec.evid, session, "open", rec.base + path)
            agent_browser(rec.evid, session, "set", "viewport", str(width), str(height))
            agent_browser(rec.evid, session, "wait", str(SETTLE_MS * 2))
            shot = shots_dir / f"front-{name}-{width}.png"
            agent_browser(rec.evid, session, "screenshot", *(["--full"] if full else []), str(shot), timeout=180)
            seen = eval_json(rec.evid, session, "JSON.stringify({overflow: document.documentElement.scrollWidth - "
                             "document.documentElement.clientWidth, width: window.innerWidth, "
                             "broken: [...document.querySelectorAll('[data-role=thumb] img')].filter(i => i.complete && i.naturalWidth === 0).length, "
                             "loaded: [...document.querySelectorAll('[data-role=thumb] img')].filter(i => i.complete && i.naturalWidth > 0).length, "
                             "left: document.querySelectorAll('[data-role=thumb] img').length, "
                             "push: Math.round(document.querySelector('[data-role=push]')?.getBoundingClientRect().top + scrollY), "
                             "words: Math.round(document.querySelector('[data-role=word-front]')?.getBoundingClientRect().top + scrollY), "
                             "postImages: document.querySelectorAll('[data-role=post-images] img').length})")
            rec.check(f"ブラウザ front-{name} 幅{width}: スクショが残り、横にはみ出さない",
                      shot.exists() and seen.get("width") == width and seen.get("overflow") == 0, seen)
            summary.setdefault("thumb_states", {})[f"{name}-{width}"] = seen
            if name == "top":
                rec.check(f"ブラウザ幅{width}: 通知の欄が語の欄より上にある",
                          isinstance(seen.get("push"), int) and isinstance(seen.get("words"), int) and seen["push"] < seen["words"], seen)
            if shot.exists():
                summary["screenshots"].append(str(shot))
        shot_today(rec, summary, session, width, height, shots_dir)


def shot_today(rec: Recorder, summary: dict, session: str, width: int, height: int, shots_dir: Path) -> None:
    agent_browser(rec.evid, session, "open", rec.base + "/")
    agent_browser(rec.evid, session, "set", "viewport", str(width), str(height))
    agent_browser(rec.evid, session, "wait", str(SETTLE_MS * 2))
    seen = eval_json(rec.evid, session, "JSON.stringify({bottom: Math.ceil(document.querySelector('[data-role=push]')"
                     "?.getBoundingClientRect().bottom + scrollY)})")
    bottom = seen.get("bottom")
    shot = shots_dir / f"front-today-{width}.png"
    if isinstance(bottom, int) and bottom > 0:
        agent_browser(rec.evid, session, "set", "viewport", str(width), str(bottom))
        agent_browser(rec.evid, session, "wait", str(SETTLE_MS * 2))
        agent_browser(rec.evid, session, "screenshot", str(shot), timeout=180)
    rec.check(f"ブラウザ front-today 幅{width}: 先頭から通知の欄の下端（{bottom}px）までを1枚で撮った", shot.exists(), seen)
    if shot.exists():
        summary["screenshots"].append(str(shot))


def run_preview(repo: Path, evid: Path, backfill: bool) -> int:
    summary: dict = {"scenario": "web-preview", "evidence": str(evid), "source": source_state(repo),
                     "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "front_app_before": front_app()}
    rec = Recorder(evid, "")
    scratch = Path(tempfile.mkdtemp(prefix="xtl-web-preview-"))
    session = f"xtl-preview-{evid.name.lower()}"
    token = secrets.token_hex(32)
    state: dict = {"server": None, "browser": False}

    def drive() -> None:
        state["server"] = start_local(repo, scratch, evid, rec, summary, token)
        if state["server"] is not None and summary["server"]["ready"]:
            state["browser"] = True
            drive_preview(rec, summary, session, token, backfill, scratch)

    try:
        guarded(rec, drive)
    finally:
        if state["server"] is not None:
            summary["server_stop"] = stop_server(state["server"])
            rec.check("止めた後、vite のプロセスグループが残っていない", not summary["server_stop"]["group_left"], summary["server_stop"])
        if state["browser"]:
            attempt(rec, "agent-browser のセッションを閉じた", lambda: (close_browser(session, evid) == 0, session))
        shutil.rmtree(scratch, ignore_errors=True)
        attempt(rec, "証拠のどのファイルにも、手元の token が残っていない", lambda: (
            not (leaked := [str(f) for f in evid.rglob("*") if f.is_file() and token.encode() in f.read_bytes()]), leaked))
        summary["front_app_after"] = front_app()
        rec.check("前面のアプリが変わっていない", summary["front_app_before"] == summary["front_app_after"],
                  [summary["front_app_before"], summary["front_app_after"]])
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


def run(scenario: str, repo: Path, evidence_root: Path, backfill: bool = False) -> int:
    if scenario in ("web-local", "web-preview") and not (repo / "web" / "node_modules").is_dir():
        raise SystemExit("web/node_modules が無い。cd web && bun install を先に走らせる")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    evid = evidence_root / f"{stamp}-{scenario}"
    evid.mkdir(parents=True)
    if scenario == "web-preview":
        return run_preview(repo, evid, backfill)
    return run_local(repo, evid) if scenario == "web-local" else run_prod(repo, evid)
