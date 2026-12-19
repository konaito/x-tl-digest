"""送ったメルマガ（.eml か、メールの HTML の .html）から、号を Web 版の Issue の JSON に取り出す。

使い方:
    uv run python tools/email_to_issues.py mails/*.eml > issues.jsonl

1ファイルにつき1行の JSON を書く。形が想定と違うファイルがあれば、何も書かずに終了コード 1 で止まる。
読めるのは、メールの見た目を Web 版にそろえる前（#29 より前）の digest.py の build_email が作った HTML だけ。
それ以後の号は、送信の回が Web 版に直接載せる。日付行の時刻は --timezone の時刻帯で読む。
"""

import argparse
import email
import email.policy
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

JST = timezone(timedelta(hours=9))
LANGUAGES = {
    "XおすすめTLの技術トレンド": "ja",
    "Tech trends on your X timeline": "en",
}
SUBJECT_FORMATS = {
    "ja": "{title} {time}（{trends}トピック）",
    "en": "{title} {time} (topics: {trends})",
}
DATE_LINE = re.compile(r"^(\d{4}/\d{2}/\d{2} \d{2}:\d{2})(?: [・·] (.*))?$", re.S)
SUBJECT_TOPICS = re.compile(r"(?:（(\d+)トピック）|\(topics: (\d+)\))$")
STATS_TOPICS = re.compile(r"(?:→ (\d+)トピック|topics: (\d+))$")
VOID_TAGS = {"meta", "br", "hr", "img", "link", "input"}


class FormatError(ValueError):
    pass


@dataclass
class Node:
    tag: str
    attrs: dict
    children: list = field(default_factory=list)

    def elements(self) -> list["Node"]:
        return [c for c in self.children if isinstance(c, Node)]

    def text(self) -> str:
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)

    def find(self, tag: str) -> "Node | None":
        for c in self.elements():
            if c.tag == tag:
                return c
            hit = c.find(tag)
            if hit:
                return hit
        return None


class TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {})
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Node(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Node(tag, dict(attrs)))

    def handle_endtag(self, tag):
        if tag in VOID_TAGS:
            return
        if self.stack[-1].tag != tag:
            raise FormatError(f"閉じタグが合わない: </{tag}>（開いているのは <{self.stack[-1].tag}>）")
        self.stack.pop()

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def parse_tree(body_html: str) -> Node:
    builder = TreeBuilder()
    builder.feed(body_html)
    builder.close()
    return builder.root


def tags(nodes: list[Node]) -> list[str]:
    return [n.tag for n in nodes]


def parse_post(li: Node) -> dict:
    parts = li.elements()
    if tags(parts) != ["a", "span"]:
        raise FormatError(f"投稿の行の形が違う: {tags(parts)}")
    author = parts[0].text()
    if not author.startswith("@"):
        raise FormatError(f"投稿者が @ で始まらない: {author!r}")
    return {"author": author[1:], "url": parts[0].attrs.get("href", ""), "text": parts[1].text()}


def parse_sources(ul: Node) -> list[str]:
    urls = []
    for li in ul.elements():
        links = li.elements()
        if tags(links) != ["a"]:
            raise FormatError(f"ソースの行の形が違う: {tags(links)}")
        urls.append(links[0].attrs.get("href", ""))
    return urls


def parse_topic(block: Node, number: int) -> dict:
    parts = block.elements()
    shape = tags(parts)
    if shape not in (["h2", "p", "div", "p", "ul"], ["h2", "p", "div", "p", "ul", "p", "ul"]):
        raise FormatError(f"{number}番目のトピックの形が違う: {shape}")
    heading = parts[0].elements()
    if tags(heading) != ["a"]:
        raise FormatError(f"{number}番目の見出しにリンクが無い")
    prefix = f"{number}. "
    heading_text = heading[0].text()
    if not heading_text.startswith(prefix):
        raise FormatError(f"見出しの番号が {number} でない: {heading_text!r}")
    take_box = parts[2].elements()
    if tags(take_box) != ["p", "p"]:
        raise FormatError(f"{number}番目の所感の箱の形が違う: {tags(take_box)}")
    posts = [parse_post(li) for li in parts[4].elements()]
    if not posts:
        raise FormatError(f"{number}番目のトピックに投稿が無い")
    topic = {
        "title": heading_text[len(prefix):],
        "url": heading[0].attrs.get("href", ""),
        "summary": parts[1].text(),
        "take": take_box[1].text(),
        "posts": posts,
        "sources": parse_sources(parts[6]) if len(parts) == 7 else [],
    }
    if topic["url"] != posts[0]["url"]:
        raise FormatError(f"{number}番目の見出しのリンクが1件目の投稿と違う: {topic['url']}")
    return topic


def parse_issue(body_html: str, subject: str | None, tz) -> dict:
    root = parse_tree(body_html)
    body = root.find("body")
    wrapper = body.elements()[0] if body and body.elements() else None
    if wrapper is None or tags(wrapper.elements())[:2] != ["h1", "p"]:
        raise FormatError("本文の先頭が h1 と日付行でない")
    head, date_p, *rest = wrapper.elements()
    title = head.text()
    language = LANGUAGES.get(title)
    if language is None:
        raise FormatError(f"知らない題: {title!r}")
    m = DATE_LINE.match(date_p.text())
    if not m:
        raise FormatError(f"日付行の形が違う: {date_p.text()!r}")
    sent = datetime.strptime(m.group(1), "%Y/%m/%d %H:%M").replace(tzinfo=tz)
    stats = (m.group(2) or "").strip()
    blocks = [n for n in rest if n.tag == "div"]
    topics = [parse_topic(b, i) for i, b in enumerate(blocks, 1)]
    if not topics:
        raise FormatError("トピックが無い")
    if subject is None:
        subject = SUBJECT_FORMATS[language].format(title=title, time=f"{sent:%m/%d %H:%M}", trends=len(topics))
    counted = SUBJECT_TOPICS.search(subject)
    if not counted or int(counted.group(1) or counted.group(2)) != len(topics):
        raise FormatError(f"件名のトピック数と、取り出したトピック数 {len(topics)} が違う: {subject!r}")
    stats_n = STATS_TOPICS.search(stats)
    if stats and (not stats_n or int(stats_n.group(1) or stats_n.group(2)) != len(topics)):
        raise FormatError(f"統計の末尾のトピック数と、取り出したトピック数 {len(topics)} が違う: {stats!r}")
    return {
        "id": f"{sent.astimezone(JST):%Y-%m-%d-%H%M}",
        "sent_at": sent.isoformat(),
        "subject": subject,
        "title": title,
        "stats": stats,
        "language": language,
        "source": "gmail",
        "topics": topics,
    }


def read_mail(path: Path) -> tuple[str, str | None]:
    if path.suffix.lower() != ".eml":
        return path.read_text(), None
    message = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    part = message.get_body(("html",))
    if part is None:
        raise FormatError("HTML の部分が無い")
    return part.get_content(), str(message["subject"] or "") or None


def main() -> None:
    parser = argparse.ArgumentParser(description="送ったメルマガから、号を Web 版の Issue の JSON Lines に取り出す")
    parser.add_argument("files", nargs="+", type=Path, help=".eml か、メールの HTML のファイル")
    parser.add_argument("--timezone", default="Asia/Tokyo", help="日付行の時刻を読む時刻帯（IANA の名前）。既定は Asia/Tokyo")
    args = parser.parse_args()
    tz = ZoneInfo(args.timezone)
    issues, errors = [], []
    for path in args.files:
        try:
            body_html, subject = read_mail(path)
            issues.append(parse_issue(body_html, subject, tz))
        except (FormatError, OSError, ValueError) as e:
            errors.append(f"{path}: {e}")
    ids = [i["id"] for i in issues]
    errors += [f"同じ id の号が2つ以上ある: {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    if errors:
        sys.exit("取り出しを止めた。\n" + "\n".join(errors))
    for issue in sorted(issues, key=lambda i: i["id"]):
        print(json.dumps(issue, ensure_ascii=False))


if __name__ == "__main__":
    main()
