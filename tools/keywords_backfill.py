"""Web 版の過去の号に、トピックごとの keywords を付けた JSON を作る（#25）。

使い方:
    uv run python tools/keywords_backfill.py build [--base https://news.konaito.com] [--model sonnet]
    uv run python tools/keywords_backfill.py check <実行のディレクトリ>
    uv run python tools/keywords_backfill.py rename <実行のディレクトリ> <元の語>=<新しい語> ...
    uv run python tools/keywords_backfill.py post <実行のディレクトリ> --base <Web 版の URL>

build は Web 版に GET だけを送る。号の一覧と各号の JSON を取り、原本を original/ に残し、keywords が1語も無い号だけを選ぶ。
選んだ号の全トピックを1回の claude -p に見せて keywords を付け、表記ゆれをまとめる回をもう1回通し、with-keywords/ に書く。
置き場は本体の checkout の artifacts/keywords-backfill/<実行時刻>/ で、実行ごとに新しく作るので何度流してもよい。
rename は with-keywords/ の語を書き換え、記録を renames.json に足し、report を書き直す。
post は check と同じ確かめを全部の号で通してから、with-keywords/ の号を POST /api/issues に1件ずつ送る。
"""

import argparse
import difflib
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import digest  # noqa: E402

DEFAULT_BASE = "https://news.konaito.com"
DEFAULT_MODEL = "sonnet"
HTTP_TIMEOUT_SEC = 30
CLAUDE_TIMEOUT_SEC = 1800
KNOWN_LIMIT = 500
TOP_N = 30
LIMIT_MARKERS = ("hit your limit", "usage limit", "rate_limit", "rate limit", "429", "overloaded")

Getter = Callable[[str], tuple[int, bytes]]
Runner = Callable[[str, str, dict], dict]

ASSIGN_SCHEMA = {
    "type": "object",
    "properties": {
        "topics": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "keywords": {"type": "array", "items": {"type": "string"}, "maxItems": digest.KEYWORDS_MAX},
                },
                "required": ["i", "keywords"],
            },
        }
    },
    "required": ["topics"],
}

ALIAS_SCHEMA = {
    "type": "object",
    "properties": {
        "aliases": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"from": {"type": "string"}, "to": {"type": "string"}},
                "required": ["from", "to"],
            },
        }
    },
    "required": ["aliases"],
}

ASSIGN_PROMPT = """下の JSON は、技術トレンドのニュースレターの過去の号のトピック（{count}件）です。Web 版のキーワード索引を作るために、全トピックに keywords を付けてください。

決まり:
- keywords: このトピックを索引で引くための語を、重要な順に最大5語。{guide}
- 全トピックで表記をそろえる。同じものは、トピックが違っても必ず同じ表記にする。
{known_rule}
- 入力の i を、そのまま返す。入力の全トピックを1件ずつ、漏らさずに返す。

トピック:
{topics}
"""

KNOWN_RULE = "- 索引にすでにある語は次のとおり。同じものを指すときは、この表記をそのまま使う: {words}"

ALIAS_PROMPT = """下の JSON は、ニュースレターのキーワード索引の語と、その語が付いたトピックの数です。

同じものを指しているのに表記が違う語を探し、索引で1つにまとめる表を作ってください。

決まり:
- from は一覧にある語、to は同じものを指す一覧にある別の語にする。to には、件数が多いか、正式な表記の方を選ぶ。
- 表記の違い（大文字と小文字、空白、記号、略称と正式名、カタカナと英字）だけをまとめる。
- 別のものはまとめない。例: 「Claude」と「Claude Code」、「Gemini」と「Gemini CLI」、「GPT-5」と「GPT-5.1」は別のもの。
- まとめる語が無ければ aliases を空配列にする。

語:
{words}
"""


class BackfillError(RuntimeError):
    pass


class LimitError(BackfillError):
    pass


def log(msg: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {msg}", file=sys.stderr, flush=True)


# --- 取得（GET だけ） ---


def http_get(url: str) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": "x-tl-digest"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as res:
            return res.status, res.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def get_json(get: Getter, url: str) -> tuple[bytes, object]:
    status, body = get(url)
    if status != 200:
        raise BackfillError(f"GET {url} が HTTP {status}: {body[:200]!r}")
    if not body.strip():
        raise BackfillError(f"GET {url} の本文が空")
    try:
        return body, json.loads(body)
    except ValueError as e:
        raise BackfillError(f"GET {url} の本文が JSON ではない: {e}") from None


def fetch_index(get: Getter, base: str) -> list[dict]:
    url, items = f"{base}/api/issues?limit=100", []
    while url:
        _, data = get_json(get, url)
        if not isinstance(data, dict) or data.get("ok") is not True or not isinstance(data.get("issues"), list):
            raise BackfillError(f"号の一覧の形が想定と違う: {url}")
        items += data["issues"]
        url = data.get("next")
    ids = [i["id"] for i in items]
    if len(ids) != len(set(ids)):
        raise BackfillError("号の一覧に同じ id が2回出た")
    return items


def fetch_issues(get: Getter, base: str, index: list[dict]) -> list[tuple[bytes, dict]]:
    out = []
    for item in index:
        raw, issue = get_json(get, f"{base}/issues/{item['id']}.json")
        if not isinstance(issue, dict) or issue.get("id") != item["id"] or not isinstance(issue.get("topics"), list):
            raise BackfillError(f"号の JSON の形が想定と違う: {item['id']}")
        if len(issue["topics"]) != item["topic_count"]:
            raise BackfillError(
                f"{item['id']} のトピック数が一覧（{item['topic_count']}）と号の JSON（{len(issue['topics'])}）で違う")
        out.append((raw, issue))
    return out


def has_keywords(issue: dict) -> bool:
    return any(t.get("keywords") for t in issue["topics"])


def known_spellings(get: Getter, base: str, issues: list[dict]) -> list[str]:
    """索引にすでにある語を、件数の多い順に返す。/api/keywords が読めなければ、号の中の語だけを使う。"""
    counts: Counter[str] = Counter()
    status, body = get(f"{base}/api/keywords?limit={KNOWN_LIMIT}")
    try:
        data = json.loads(body) if status == 200 else None
    except ValueError:
        data = None
    if isinstance(data, dict) and data.get("ok") is True and isinstance(data.get("keywords"), list):
        for item in data["keywords"]:
            if isinstance(item, dict) and isinstance(item.get("keyword"), str) and isinstance(item.get("count"), int):
                counts[item["keyword"]] += item["count"]
    else:
        log(f"/api/keywords を読めなかった（HTTP {status}）。号の中の語だけを索引の語にする")
    for issue in issues:
        for topic in issue["topics"]:
            for word in topic.get("keywords") or []:
                counts[word] += 1
    return pick_spellings(counts)


def pick_spellings(counts: Counter[str]) -> list[str]:
    """照合キーごとに最も多い表記を1つ選び、件数の多い順に並べる。"""
    by_key: dict[str, Counter[str]] = {}
    for word, n in counts.items():
        if digest.keyword_key(word):
            by_key.setdefault(digest.keyword_key(word), Counter())[word] += n
    ranked = sorted(by_key.values(), key=lambda c: -sum(c.values()))
    return [c.most_common(1)[0][0] for c in ranked]


# --- claude -p ---


def claude_runner(model: str, timeout: float = CLAUDE_TIMEOUT_SEC) -> Runner:
    def run(name: str, prompt: str, schema: dict) -> dict:
        cmd = [
            "claude", "-p",
            "--setting-sources", "project",
            "--tools", "",
            "--strict-mcp-config",
            "--no-session-persistence",
            "--output-format", "json",
            "--json-schema", json.dumps(schema),
        ]
        if model:
            cmd += ["--model", model]
        started = time.monotonic()
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=ROOT)
        try:
            result = json.loads(proc.stdout)
        except ValueError:
            result = None
        if proc.returncode != 0 or not isinstance(result, dict) or result.get("is_error") or not result.get("structured_output"):
            message = str((result or {}).get("result") or proc.stderr or proc.stdout)[-600:]
            if any(m in message.lower() for m in LIMIT_MARKERS):
                raise LimitError(f"claude -p（{name}）が利用上限で止まった。再試行しない: {message}")
            raise BackfillError(f"claude -p（{name}）が失敗した（終了コード {proc.returncode}）: {message}")
        log(f"claude -p（{name}）: {time.monotonic() - started:.0f}秒、usage={json.dumps(result.get('usage', {}))}")
        return result
    return run


def numbered_topics(issues: list[dict]) -> list[dict]:
    return [
        {"i": n, "issue": issue["id"], "topic": j, "title": t["title"], "summary": t["summary"]}
        for n, (issue, j, t) in enumerate(
            ((issue, j, t) for issue in issues for j, t in enumerate(issue["topics"])), start=1)
    ]


def assign(runner: Runner, topics: list[dict], known: list[str], save: Callable[[str, dict], None]) -> dict[int, list]:
    words = json.dumps(known, ensure_ascii=False)
    prompt = ASSIGN_PROMPT.format(
        count=len(topics),
        guide=digest.KEYWORD_GUIDES["ja"].replace("投稿", "トピック"),
        known_rule=KNOWN_RULE.format(words=words) if known else "",
        topics=json.dumps([{k: t[k] for k in ("i", "title", "summary")} for t in topics], ensure_ascii=False, indent=1),
    )
    result = runner("assign", prompt, ASSIGN_SCHEMA)
    save("assign", {"prompt": prompt, "result": result})
    returned = [r for r in result["structured_output"]["topics"] if isinstance(r, dict)]
    got = [r.get("i") for r in returned]
    expected = [t["i"] for t in topics]
    if not all(isinstance(i, int) for i in got) or sorted(got) != expected:
        got = [i for i in got if isinstance(i, int)]
        missing = sorted(set(expected) - set(got))
        extra = sorted(set(got) - set(expected))
        dup = sorted(i for i, n in Counter(got).items() if n > 1)
        raise BackfillError(f"claude -p が返したトピックの番号が入力と違う。足りない {missing[:20]}、余計 {extra[:20]}、重複 {dup[:20]}")
    return {r["i"]: r["keywords"] for r in returned}


def find_aliases(runner: Runner, counts: Counter[str], save: Callable[[str, dict], None]) -> dict[str, str]:
    """表記ゆれの表を作り、照合キーから表記への表で返す。to が一覧に無い組と、自分自身への組は使わない。"""
    words = [{"keyword": w, "count": n} for w, n in counts.most_common()]
    prompt = ALIAS_PROMPT.format(words=json.dumps(words, ensure_ascii=False, indent=1))
    result = runner("aliases", prompt, ALIAS_SCHEMA)
    save("aliases", {"prompt": prompt, "result": result})
    known = {digest.keyword_key(w): w for w in counts}
    table: dict[str, str] = {}
    for pair in result["structured_output"]["aliases"]:
        src, dst = digest.keyword_key(str(pair.get("from", ""))), digest.keyword_key(str(pair.get("to", "")))
        if src in known and dst in known and src != dst:
            table[src] = dst
    resolved = {}
    for src in table:
        dst, seen = table[src], {src}
        while dst in table and dst not in seen:
            seen.add(dst)
            dst = table[dst]
        if dst != src:
            resolved[src] = known[dst]
    return resolved


# --- 組み立て ---


def squash(key: str) -> str:
    return re.sub(r"[\s\-_.]", "", key)


def apply_keywords(assigned: dict[int, list], aliases: dict[str, str],
                   known: list[str]) -> tuple[dict[int, list], int, list[dict]]:
    """別名を当て、表記を1つにそろえ、取り決めに合わせる。落とした語の数と、空白と記号でそろえた組も返す。

    照合キーが同じ語に加えて、空白、-、_、. を除くと同じになる語（Browser Use と browser_use）も1つの表記にする。
    """
    renamed = {
        i: [aliases.get(digest.keyword_key(w), w) if isinstance(w, str) else w for w in words]
        for i, words in assigned.items()
    }
    counts: Counter[str] = Counter(w for words in renamed.values() for w in words if isinstance(w, str))
    for word in known:
        counts[word] += 0
    spellings = {digest.keyword_key(w): w for w in reversed(known)}
    for word in pick_spellings(counts):
        spellings.setdefault(digest.keyword_key(word), word)
    known_keys = {digest.keyword_key(w) for w in known}
    totals: Counter[str] = Counter()
    for word, n in counts.items():
        totals[digest.keyword_key(word)] += n
    groups: dict[str, list[str]] = {}
    for key in spellings:
        groups.setdefault(squash(key), []).append(key)
    merges = []
    for keys in groups.values():
        if len(keys) < 2:
            continue
        winner = max(keys, key=lambda k: (k in known_keys, totals[k], -k.count("_")))
        for key in keys:
            if key != winner:
                merges.append({"from": spellings[key], "to": spellings[winner]})
                spellings[key] = spellings[winner]
    out, dropped = {}, 0
    for i, words in renamed.items():
        out[i] = digest.clean_keywords(words, spellings)
        dropped += len(words) - len(out[i])
    return out, dropped, merges


def keyword_problems(keywords: object) -> list[str]:
    if not isinstance(keywords, list):
        return ["keywords が配列ではない"]
    problems = []
    if len(keywords) > digest.KEYWORDS_MAX:
        problems.append(f"{len(keywords)}語（最大{digest.KEYWORDS_MAX}語）")
    keys = []
    for word in keywords:
        if not isinstance(word, str) or not (1 <= len(word.strip()) and len(word) <= digest.KEYWORD_MAX_CHARS):
            problems.append(f"1〜{digest.KEYWORD_MAX_CHARS}字の文字列ではない: {word!r}")
            continue
        keys.append(digest.keyword_key(word))
    if len(keys) != len(set(keys)):
        problems.append(f"照合キーが重なる: {keywords}")
    return problems


def without_keywords(issue: dict) -> dict:
    copy = json.loads(json.dumps(issue))
    for topic in copy.get("topics", []):
        topic.pop("keywords", None)
    return copy


def check_run(run_dir: Path) -> tuple[list[str], list[dict]]:
    """with-keywords/ の号を全部確かめ、問題の一覧と、送ってよい号を返す。"""
    problems, issues = [], []
    files = sorted((run_dir / "with-keywords").glob("*.json"))
    if not files:
        problems.append(f"{run_dir / 'with-keywords'} に号が無い")
    for path in files:
        raw = path.read_text()
        if not raw.strip():
            problems.append(f"{path.name}: 空")
            continue
        try:
            issue = json.loads(raw)
            original = json.loads((run_dir / "original" / path.name).read_text())
        except (OSError, ValueError) as e:
            problems.append(f"{path.name}: 読めない: {e}")
            continue
        if not isinstance(issue, dict) or not issue.get("topics") or issue.get("id") != path.stem:
            problems.append(f"{path.name}: 号の形ではない")
            continue
        if has_keywords(original):
            problems.append(f"{path.name}: 原本にすでに keywords がある")
        if without_keywords(issue) != without_keywords(original):
            problems.append(f"{path.name}: keywords 以外の項目が原本と違う")
        for j, topic in enumerate(issue["topics"]):
            problems += [f"{path.name} のトピック{j + 1}: {p}" for p in keyword_problems(topic.get("keywords"))]
        issues.append(issue)
    return problems, issues


def near_pairs(spellings: dict[str, str]) -> list[dict]:
    def loose(key: str) -> str:
        return re.sub(r"[\s\-_.・/]", "", key)

    def contains(longer: str, shorter: str) -> bool:
        return re.search(rf"(?<![a-z0-9]){re.escape(shorter)}(?![a-z0-9])", longer) is not None

    pairs = []
    for a, b in combinations(sorted(spellings), 2):
        if loose(a) == loose(b):
            reason = "空白と記号を除くと同じ"
        elif min(len(a), len(b)) >= 2 and (contains(a, b) or contains(b, a)):
            reason = "片方がもう片方を含む"
        elif min(len(a), len(b)) >= 5 and abs(len(a) - len(b)) <= 3 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.85:
            reason = "綴りが近い"
        else:
            continue
        pairs.append({"a": spellings[a], "b": spellings[b], "reason": reason})
    return pairs


def summarize_run(issues: list[dict], selected: list[dict], dropped: int, aliases: dict[str, str],
                  merges: list[dict] | None = None, renames: list[dict] | None = None) -> dict:
    topics = [t for issue in selected for t in issue["topics"]]
    counts: Counter[str] = Counter()
    spellings: dict[str, str] = {}
    for topic in topics:
        for word in topic["keywords"]:
            counts[digest.keyword_key(word)] += 1
            spellings[digest.keyword_key(word)] = word
    singletons = sum(1 for n in counts.values() if n == 1)
    return {
        "issues": len(issues),
        "selected_issues": len(selected),
        "skipped_issues": len(issues) - len(selected),
        "topics": len(topics),
        "topics_without_keywords": sum(1 for t in topics if not t["keywords"]),
        "keyword_uses": sum(counts.values()),
        "distinct_keywords": len(counts),
        "singletons": singletons,
        "singleton_ratio": round(singletons / len(counts), 3) if counts else 0,
        "dropped_by_rules": dropped,
        "aliases_applied": [{"from": k, "to": v} for k, v in sorted(aliases.items())],
        "spelling_merges": merges or [],
        "manual_renames": renames or [],
        "top": [{"keyword": spellings[k], "count": n} for k, n in counts.most_common(TOP_N)],
        "near_pairs": near_pairs(spellings),
        "all": [{"keyword": spellings[k], "count": n} for k, n in counts.most_common()],
    }


def report_markdown(stats: dict) -> str:
    lines = [
        "# keywords の埋め戻しの検算", "",
        f"- 号: {stats['issues']}（選んだ号 {stats['selected_issues']}、keywords があって飛ばした号 {stats['skipped_issues']}）",
        f"- トピック: {stats['topics']}（keywords が0語のトピック {stats['topics_without_keywords']}）",
        f"- 語の延べ数: {stats['keyword_uses']}、語の種類: {stats['distinct_keywords']}",
        f"- 1回しか出ない語: {stats['singletons']}（{stats['singleton_ratio']:.1%}）",
        f"- 取り決めに合わず落とした語: {stats['dropped_by_rules']}、まとめた表記ゆれ: {len(stats['aliases_applied'])}、"
        f"空白と記号でそろえた語: {len(stats['spelling_merges'])}",
        "", f"## 件数の上位{TOP_N}語", "",
    ]
    lines += [f"{n}. {w['keyword']}（{w['count']}）" for n, w in enumerate(stats["top"], 1)]
    lines += ["", "## まとめた表記ゆれ", ""] + [f"- {a['from']} → {a['to']}" for a in stats["aliases_applied"]]
    lines += ["", "## 空白と記号でそろえた語", ""] + [f"- {m['from']} → {m['to']}" for m in stats["spelling_merges"]]
    lines += ["", "## 手で書き換えた語（rename）", ""] + [
        f"- {r['from']} → {r['to']}" for r in stats.get("manual_renames", [])]
    lines += ["", "## 照合キーが近い語の組", ""] + [f"- {p['a']} / {p['b']}（{p['reason']}）" for p in stats["near_pairs"]]
    return "\n".join(lines) + "\n"


def default_out_root() -> Path:
    try:
        common = subprocess.check_output(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT, text=True).strip()
        return Path(common).parent / "artifacts" / "keywords-backfill"
    except (OSError, subprocess.CalledProcessError):
        return ROOT / "artifacts" / "keywords-backfill"


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def build(base: str, out_root: Path, runner: Runner, get: Getter = http_get, max_issues: int = 0,
          now: datetime | None = None) -> Path:
    run_dir = out_root / f"{(now or datetime.now()):%Y%m%d-%H%M%S}"
    run_dir.mkdir(parents=True)
    log(f"置き場: {run_dir}")
    index = fetch_index(get, base)
    fetched = fetch_issues(get, base, index)
    for raw, issue in fetched:
        (run_dir / "original").mkdir(exist_ok=True)
        (run_dir / "original" / f"{issue['id']}.json").write_bytes(raw)
    issues = [issue for _, issue in fetched]
    if sum(i["topic_count"] for i in index) != sum(len(i["topics"]) for i in issues):
        raise BackfillError("一覧のトピック数の合計と、号の JSON のトピック数の合計が違う")
    selected = [issue for issue in issues if not has_keywords(issue)]
    if max_issues:
        selected = selected[:max_issues]
    log(f"号 {len(issues)}（トピック {sum(len(i['topics']) for i in issues)}）、keywords の無い号 {len(selected)} を選んだ")
    if not selected:
        write_json(run_dir / "report.json", summarize_run(issues, [], 0, {}))
        log("keywords の無い号が無いので、何も作らない")
        return run_dir

    def save(name: str, value: dict) -> None:
        write_json(run_dir / "llm" / f"{name}.json", value)

    known = known_spellings(get, base, issues)
    topics = numbered_topics(selected)
    assigned = assign(runner, topics, known, save)
    counts: Counter[str] = Counter(w for words in assigned.values() for w in words if isinstance(w, str))
    aliases = find_aliases(runner, counts, save) if counts else {}
    final, dropped, merges = apply_keywords(assigned, aliases, known)

    out = {issue["id"]: json.loads(json.dumps(issue)) for issue in selected}
    for t in topics:
        out[t["issue"]]["topics"][t["topic"]]["keywords"] = final[t["i"]]
    for issue_id, issue in out.items():
        write_json(run_dir / "with-keywords" / f"{issue_id}.json", issue)

    stats = summarize_run(issues, list(out.values()), dropped, aliases, merges)
    write_json(run_dir / "report.json", stats)
    (run_dir / "report.md").write_text(report_markdown(stats))
    problems, _ = check_run(run_dir)
    if problems:
        raise BackfillError("書いた号が取り決めに合わない:\n" + "\n".join(problems[:50]))
    log(f"with-keywords: {len(out)}号、語の種類 {stats['distinct_keywords']}、1回しか出ない語 {stats['singleton_ratio']:.1%}")
    return run_dir


def rename(run_dir: Path, pairs: list[tuple[str, str]]) -> dict:
    """with-keywords/ の語を照合キーで書き換え、取り決めに合わせ直し、report を送る JSON から数え直す。"""
    table = {digest.keyword_key(src): dst for src, dst in pairs}
    previous = json.loads((run_dir / "report.json").read_text())
    renames = previous.get("manual_renames", []) + [{"from": src, "to": dst} for src, dst in pairs]
    issues = [json.loads(p.read_text()) for p in sorted((run_dir / "original").glob("*.json"))]
    selected = []
    for path in sorted((run_dir / "with-keywords").glob("*.json")):
        issue = json.loads(path.read_text())
        for topic in issue["topics"]:
            topic["keywords"] = digest.clean_keywords(
                [table.get(digest.keyword_key(w), w) for w in topic["keywords"]])
        write_json(path, issue)
        selected.append(issue)
    aliases = {a["from"]: a["to"] for a in previous.get("aliases_applied", [])}
    stats = summarize_run(issues, selected, previous.get("dropped_by_rules", 0), aliases,
                          previous.get("spelling_merges", []), renames)
    write_json(run_dir / "report.json", stats)
    (run_dir / "report.md").write_text(report_markdown(stats))
    problems, _ = check_run(run_dir)
    if problems:
        raise BackfillError("書き換えた号が取り決めに合わない:\n" + "\n".join(problems[:50]))
    return stats


def parse_pair(text: str) -> tuple[str, str]:
    src, sep, dst = text.partition("=")
    if not sep or not src.strip() or not dst.strip():
        raise argparse.ArgumentTypeError(f"<元の語>=<新しい語> の形にする: {text!r}")
    return src.strip(), dst.strip()


def post(run_dir: Path, base: str, send: Callable[[str, str, dict], int] | None = None) -> int:
    problems, issues = check_run(run_dir)
    if problems:
        raise BackfillError("送る前の確かめで止めた（何も送っていない）:\n" + "\n".join(problems[:50]))
    send = send or digest.send_issue
    token = digest.read_secret("web_token")
    endpoint = f"{base.rstrip('/')}/api/issues"
    for issue in issues:
        status = send(endpoint, token, issue)
        log(f"送った: {issue['id']}（HTTP {status}）")
    return len(issues)


def main() -> None:
    parser = argparse.ArgumentParser(description="Web 版の過去の号に keywords を付けた JSON を作り、確かめ、送る")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="本番を GET で読み、keywords を付けた号の JSON を artifacts/ に書く")
    b.add_argument("--base", default=DEFAULT_BASE, help="読む Web 版の URL")
    b.add_argument("--model", default=DEFAULT_MODEL, help="claude -p のモデル。空なら claude の既定")
    b.add_argument("--max-issues", type=int, default=0, help="試しに流すとき、選ぶ号の数を絞る")
    b.add_argument("--out-root", type=Path, default=None, help="置き場。既定は本体の checkout の artifacts/keywords-backfill")
    c = sub.add_parser("check", help="with-keywords/ の号を取り決めと原本に照らして確かめる")
    c.add_argument("run_dir", type=Path)
    r = sub.add_parser("rename", help="with-keywords/ の語を書き換え、report を数え直す")
    r.add_argument("run_dir", type=Path)
    r.add_argument("pairs", nargs="+", type=parse_pair, metavar="元の語=新しい語")
    p = sub.add_parser("post", help="確かめてから、with-keywords/ の号を POST /api/issues に送る")
    p.add_argument("run_dir", type=Path)
    p.add_argument("--base", required=True, help="送る先の Web 版の URL")
    args = parser.parse_args()
    try:
        if args.command == "build":
            run_dir = build(args.base.rstrip("/"), args.out_root or default_out_root(), claude_runner(args.model),
                            max_issues=args.max_issues)
            print(run_dir)
        elif args.command == "check":
            problems, issues = check_run(args.run_dir)
            if problems:
                sys.exit("\n".join(problems))
            print(f"{len(issues)}号、問題なし")
        elif args.command == "rename":
            stats = rename(args.run_dir, args.pairs)
            print(f"語の種類 {stats['distinct_keywords']}、1回しか出ない語 {stats['singleton_ratio']:.1%}")
        else:
            print(f"{post(args.run_dir, args.base)}号を送った")
    except BackfillError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
