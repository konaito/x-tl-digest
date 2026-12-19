"""x-tl-digest の送信の回を、使い捨てのディレクトリで --dry-run --no-fetch で動かし、証拠を残す。
Web 版（web/、news.konaito.com）は verify_web.py が確かめる。

使い方（リポジトリか worktree の根で）:
  uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py doctor
  uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run ja-old-config
  uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run en [--fake-claude]
  uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run web-local
  uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run web-prod

X、Clef、Keychain、Discord、メール、Web版の受け取り API には届かない。security と cf は、呼ばれたら記録して失敗するにせものに差し替える。
claude は既定で本物を呼ぶ（要約の言語を確かめるため）。--fake-claude で決まった答えを返すにせものにする。
"""

import argparse
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[4]
CJK = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
LOG_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (.*)$")

WEB_SCENARIOS = ("web-local", "web-prod", "web-preview")
STATE_SCENARIOS = ("state-local",)

SCENARIOS = {
    "ja-old-config": {"title": "XおすすめTLの技術トレンド", "tz": "+09:00", "cjk": True, "web": False},
    "en": {"title": "Tech trends on your X timeline", "tz": "America/New_York", "cjk": False, "web": True},
}
JST = timezone(timedelta(hours=9))
ISSUE_ID = re.compile(r"^\d{4}-\d{2}-\d{2}-\d{4}$")
# dry-run は POST しないが、退行して POST しても外へ出ないよう、閉じたポートを指す。
UNREACHABLE_ENDPOINT = "http://127.0.0.1:9/api/issues"

POSTS = [
    ("1", "devnews", "ExampleDB 2.0 が公開された。ベクトル検索が標準で入り、SQLite と同じファイル形式のまま使える。",
     ["https://example.com/exampledb-2-0"]),
    ("2", "builder", "ExampleDB 2.0 を手元のアプリで試した。移行は設定の1行だけで済み、ベクトル検索は 1.0 の3倍速かった。", []),
    ("3", "clinews", "SampleCLI 1.5 リリース。AIコーディングエージェント向けに、全コマンドへ JSON 出力モードを足した。",
     ["https://example.com/samplecli-1-5"]),
    ("4", "someone", "今日のお昼はカレーだった。", []),
]
POST_IMAGES = {"1": ["https://pbs.twimg.com/media/verify-exampledb-1.jpg",
                     "https://pbs.twimg.com/ext_tw_video_thumb/1/pu/img/verify-exampledb-2.jpg"]}

FAKE_TRENDS = {
    "ja-old-config": [{"title": "ExampleDB 2.0 公開", "summary": "要約。", "take": "所感。",
                       "tweet_ids": ["1", "2"], "source_urls": ["https://example.com/exampledb-2-0"]}],
    "en": [{"title": "ExampleDB 2.0 released", "summary": "Summary.", "take": "Take.",
            "tweet_ids": ["1", "2"], "source_urls": ["https://example.com/exampledb-2-0"]}],
    "state-local": [{"title": "ExampleDB 2.0 公開", "summary": "要約。", "take": "所感。",
                     "tweet_ids": ["1", "2"], "source_urls": ["https://example.com/exampledb-2-0"]}],
}


def main_checkout() -> Path:
    common = subprocess.check_output(
        ["git", "-C", str(REPO), "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True
    ).strip()
    return Path(common).parent


def evidence_root() -> Path:
    return main_checkout() / "artifacts" / "verify-x-tl-digest"


def toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    raise TypeError(f"TOML にできない値: {v!r}")


def dump_toml(cfg: dict, prefix: tuple[str, ...] = ()) -> str:
    lines = [f"{json.dumps(k)} = {toml_value(v)}" for k, v in cfg.items() if not isinstance(v, dict)]
    out = ""
    if prefix:
        out += "[" + ".".join(json.dumps(p) for p in prefix) + "]\n"
    out += "".join(line + "\n" for line in lines) + "\n"
    for k, v in cfg.items():
        if isinstance(v, dict):
            out += dump_toml(v, prefix + (k,))
    return out


def scenario_config(name: str) -> dict:
    cfg = tomllib.loads((REPO / "config.example.toml").read_text())
    for key in ("language", "timezone", "keychain", "web", "state"):
        cfg.pop(key, None)
    cfg["keychain_account"] = "x-tl-digest-verify-nobody"
    if name == "en":
        cfg["language"] = "en"
        cfg["timezone"] = "America/New_York"
        cfg["keychain"] = {k: f"x-tl-digest-verify.unused-{k}" for k in ("x_cookies", "discord_webhook",
                                                                        "mail_url", "mail_token", "web_token")}
        cfg["summary"]["profile"] = "An indie developer who builds web and mobile apps with AI coding agents."
    cfg["mail"]["enabled"] = True
    cfg["mail"]["to"] = ["agent@example.com"]
    if SCENARIOS[name]["web"]:
        cfg["web"] = {"enabled": True, "endpoint": UNREACHABLE_ENDPOINT}
    return cfg


def seed_db(path: Path, schema: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db = sqlite3.connect(path)
    db.executescript(schema)
    for i, (tid, author, text, urls) in enumerate(POSTS):
        db.execute(
            """INSERT INTO tweets (id, author, author_name, text, quoted_text, lang, created_at, likes, retweets, views,
               urls, images, fetched_at, p_tech, p_worth, importance, classified_at)
               VALUES (?, ?, ?, ?, NULL, 'ja', ?, 10, 1, 1000, ?, ?, ?, 0.9, 0.9, ?, ?)""",
            (tid, author, author, text, now, json.dumps(urls), json.dumps(POST_IMAGES.get(tid, [])), now,
             3.0 - i * 0.1, now),
        )
    db.commit()
    db.close()


def write_shim(bin_dir: Path, name: str, body: str) -> Path:
    path = bin_dir / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return path


def make_shims(bin_dir: Path, evid: Path, scenario: str, fake_claude: bool) -> dict:
    bin_dir.mkdir()
    calls = evid / "forbidden-calls.log"
    shims = {
        "security": write_shim(bin_dir, "security", f'echo "security $*" >> "{calls}"\nexit 1\n'),
        "cf": write_shim(bin_dir, "cf", f'echo "cf $*" >> "{calls}"\nexit 1\n'),
    }
    prompt = evid / "prompt.txt"
    if fake_claude:
        answer = evid / "fake-claude-answer.json"
        answer.write_text(json.dumps({"is_error": False, "structured_output": {"trends": FAKE_TRENDS[scenario]}},
                                     ensure_ascii=False))
        shims["claude"] = write_shim(bin_dir, "claude", f'cat > "{prompt}"\ncat "{answer}"\n')
    else:
        real = shutil.which("claude")
        if not real:
            sys.exit("本物の claude が PATH に無い。--fake-claude を付けるか、claude を入れる")
        # 本物の claude は自分の認証情報を security で Keychain から読む。security のにせものを見せないよう PATH を戻す。
        original_path = shlex.quote(os.environ.get("PATH", ""))
        shims["claude"] = write_shim(
            bin_dir, "claude", f'cat > "{prompt}"\nPATH={original_path} exec "{real}" "$@" < "{prompt}"\n'
        )
    return shims


def split_stdout(stdout: str) -> tuple[list[dict], list[tuple[str, str]]]:
    lines = stdout.splitlines()
    logs = [m.groups() for m in map(LOG_LINE.match, lines) if m]
    if "[" not in lines:
        return [], logs
    start = lines.index("[")
    end = lines.index("]", start)
    return json.loads("\n".join(lines[start:end + 1])), logs


def scenario_now(name: str) -> datetime:
    tz = SCENARIOS[name]["tz"]
    zone = timezone(timedelta(hours=9)) if tz == "+09:00" else ZoneInfo(tz)
    return datetime.now(zone).replace(tzinfo=None)


def keywords_ok(digest, keywords) -> bool:
    if not isinstance(keywords, list) or len(keywords) > digest.KEYWORDS_MAX:
        return False
    if not all(isinstance(w, str) and w.strip() and len(w) <= digest.KEYWORD_MAX_CHARS for w in keywords):
        return False
    keys = [digest.keyword_key(w) for w in keywords]
    return len(keys) == len(set(keys))


def run(scenario: str, fake_claude: bool) -> int:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    evid = evidence_root() / f"{stamp}-{scenario}{'-fake-claude' if fake_claude else ''}"
    evid.mkdir(parents=True)
    scratch = Path(tempfile.mkdtemp(prefix="xtl-verify-"))
    try:
        if any(scratch.iterdir()):
            sys.exit(f"使い捨てのディレクトリが空でない: {scratch}")
        shutil.copy2(REPO / "digest.py", scratch / "digest.py")
        cfg = scenario_config(scenario)
        (scratch / "config.toml").write_text(dump_toml(cfg))
        shutil.copy2(scratch / "config.toml", evid / "config.toml")

        sys.path.insert(0, str(scratch))
        import digest  # noqa: E402

        seed_db(scratch / "data" / "digest.sqlite", digest.SCHEMA)
        shims = make_shims(scratch / "bin", evid, scenario, fake_claude)
        env = {k: v for k, v in os.environ.items() if not k.startswith("X_TL_DIGEST_")}
        env["PATH"] = f"{scratch / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}"
        for name, shim in shims.items():
            found = shutil.which(name, path=env["PATH"])
            if Path(found or "") != shim:
                sys.exit(f"{name} のにせものが PATH の先頭にない（{found}）。止める")

        cmd = [sys.executable, str(scratch / "digest.py"), "--dry-run", "--no-fetch",
               "--email-preview", str(evid / "mail.html"), "--issue-preview", str(evid / "issue.json")]
        (evid / "command.txt").write_text(" ".join(cmd) + f"\ncwd={scratch}\nPATH={env['PATH']}\n")
        started = datetime.now()
        proc = subprocess.run(cmd, cwd=scratch, env=env, capture_output=True, text=True, timeout=1200)
        (evid / "stdout.log").write_text(proc.stdout)
        (evid / "stderr.log").write_text(proc.stderr)
        (evid / "exit_code.txt").write_text(f"{proc.returncode}\n")

        db = sqlite3.connect(scratch / "data" / "digest.sqlite")
        db.row_factory = sqlite3.Row
        runs = [dict(r) for r in db.execute("SELECT * FROM runs ORDER BY id")]
        consumed = db.execute("SELECT COUNT(*) FROM tweets WHERE digest_run IS NOT NULL").fetchone()[0]
        db.close()
        (evid / "runs.json").write_text(json.dumps(runs, ensure_ascii=False, indent=2))

        payloads, logs = split_stdout(proc.stdout)
        (evid / "discord.json").write_text(json.dumps(payloads, ensure_ascii=False, indent=2))
        forbidden = (evid / "forbidden-calls.log").read_text() if (evid / "forbidden-calls.log").exists() else ""
        expected = SCENARIOS[scenario]
        header = payloads[0].get("content", "") if payloads else ""
        descriptions = [e["description"] for p in payloads for e in p.get("embeds", [])]
        summaries = [d.split("\n\n**", 1)[0] for d in descriptions]
        takes = [d.rsplit("**\n", 1)[-1] for d in descriptions]
        titles = [e["title"] for p in payloads for e in p.get("embeds", [])]
        if expected["cjk"]:
            in_language = bool(summaries) and all(CJK.search(s) for s in summaries + takes)
        else:
            in_language = bool(summaries) and not any(CJK.search(s) for s in titles + summaries + takes)
        mail_html = (evid / "mail.html").read_text() if (evid / "mail.html").exists() else ""
        now = scenario_now(scenario)
        first_log = datetime.strptime(logs[0][0], "%Y-%m-%d %H:%M:%S") if logs else None
        header_time = re.match(r"\*\*.+\*\* (\d{2}/\d{2} \d{2}:\d{2})\n", header)
        header_at = datetime.strptime(f"{now.year}/{header_time.group(1)}", "%Y/%m/%d %H:%M") if header_time else None
        issue = json.loads((evid / "issue.json").read_text()) if (evid / "issue.json").exists() else None
        if expected["web"]:
            issue_id = issue.get("id", "") if issue else ""
            issue_at = datetime.strptime(issue_id, "%Y-%m-%d-%H%M") if ISSUE_ID.match(issue_id) else None
            jst_now = datetime.now(JST).replace(tzinfo=None)
            web_checks = {
                "Web版の号の id が日本時間の YYYY-MM-DD-HHMM": (
                    issue_at is not None and abs(issue_at - jst_now) < timedelta(minutes=30)),
                "Web版の号のトピック数が embed の数と同じ": issue is not None and len(issue["topics"]) == len(titles),
                "Web版の号の keywords が取り決め（最大5語、1〜40字、照合キーで重ならない）に合う": (
                    issue is not None and all(keywords_ok(digest, t.get("keywords")) for t in issue["topics"])),
                "Web版の号の posts の images が、画像のある投稿にだけ入っている": images_ok(issue),
            }
            if not fake_claude:
                web_checks["Web版の号の keywords に語が1つ以上ある"] = (
                    issue is not None and any(t.get("keywords") for t in issue["topics"]))
        else:
            web_checks = {"[web] が無いので Web版の号を書き出していない": issue is None}

        checks = {
            "終了コードが0": proc.returncode == 0,
            "runs の最後の status が dry_run": bool(runs) and runs[-1]["status"] == "dry_run",
            "投稿を1件も消費していない": consumed == 0,
            "Keychain（security）と Clef（cf）を呼んでいない": forbidden == "",
            "Discord の payload がある": bool(payloads) and bool(payloads[0].get("embeds")),
            "見出しの1行目が設定の言語の題": header.startswith(f"**{expected['title']}** "),
            "メールの HTML の h1 が設定の言語の題": f">{expected['title']}</h1>" in mail_html,
            "要約と所感が設定の言語で書かれている": in_language,
            "ログの時刻が設定の時刻帯": first_log is not None and abs(first_log - now) < timedelta(minutes=30),
            "見出しの時刻が設定の時刻帯": header_at is not None and abs(header_at - now) < timedelta(minutes=30),
            **web_checks,
        }
        summary = {
            "scenario": scenario, "fake_claude": fake_claude, "evidence": str(evid), "exit_code": proc.returncode,
            "header": header, "subject_log": next((m for _, m in logs if "メールの件名" in m), None),
            "issue_log": next((m for _, m in logs if "Web版に載せる号" in m), None),
            "forbidden_calls": forbidden.splitlines(), "checks": checks, "started_at": started.isoformat(),
        }
        (evid / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
        for name, ok in checks.items():
            print(f"{'PASS' if ok else 'FAIL'} {name}")
        print(f"header:\n{header}\nevidence: {evid}")
        return 0 if all(checks.values()) else 1
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def images_ok(issue: dict | None) -> bool:
    posts = [p for t in (issue or {}).get("topics", []) for p in t["posts"]]
    expected = {p["url"]: POST_IMAGES.get(p["url"].rsplit("/", 1)[-1]) for p in posts}
    return any(expected.values()) and all(p.get("images") == expected[p["url"]] for p in posts)


def doctor() -> int:
    ok = True
    print(f"repo: {REPO}")
    print("commit:", subprocess.check_output(["git", "-C", str(REPO), "log", "-1", "--format=%h %s"], text=True).strip())
    main = main_checkout()
    print(f"main checkout: {main}")
    ignored = subprocess.run(["git", "-C", str(main), "check-ignore", "-q", "artifacts/x"]).returncode == 0
    print(f"artifacts/ is gitignored in the main checkout: {ignored}")
    sys.path.insert(0, str(REPO))
    try:
        import digest  # noqa: F401
        print(f"import digest: ok ({sys.executable})")
    except Exception as e:
        print(f"import digest: FAIL {e!r}")
        ok = False
    for tool in ("claude", "security", "cf"):
        print(f"{tool}: {shutil.which(tool)}")
    if shutil.which("claude"):
        version = subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=60)
        print(f"claude --version: {version.stdout.strip() or version.stderr.strip()}")
    else:
        print("claude が無いので、run には --fake-claude を付ける")
    for tool in ("bunx", "agent-browser"):
        print(f"{tool}: {shutil.which(tool) or 'missing（web-local と web-prod は走らない）'}")
    if shutil.which("agent-browser"):
        version = subprocess.run(["agent-browser", "--version"], capture_output=True, text=True, timeout=60)
        print(f"agent-browser --version: {version.stdout.strip() or version.stderr.strip()}")
    modules = REPO / "web" / "node_modules"
    print(f"web/node_modules: {'present' if modules.is_dir() else 'missing（web-local の前に cd web && bun install）'}")
    print(f"evidence root: {evidence_root()}")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor")
    r = sub.add_parser("run")
    r.add_argument("scenario", choices=sorted(SCENARIOS) + list(WEB_SCENARIOS) + list(STATE_SCENARIOS))
    r.add_argument("--fake-claude", action="store_true")
    r.add_argument("--backfill", action="store_true")
    args = parser.parse_args()
    if args.cmd == "doctor":
        return doctor()
    if args.scenario in STATE_SCENARIOS:
        if args.fake_claude:
            parser.error("state-local は常に claude のにせものを使うので、--fake-claude は付けない")
        import verify_state

        return verify_state.run(REPO, evidence_root())
    if args.scenario in WEB_SCENARIOS:
        if args.fake_claude:
            parser.error("--fake-claude は web-local と web-prod には付けない")
        import verify_web

        return verify_web.run(args.scenario, REPO, evidence_root(), backfill=args.backfill)
    return run(args.scenario, args.fake_claude)


if __name__ == "__main__":
    sys.exit(main())
