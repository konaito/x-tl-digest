"""状態の受け口（web/ の /api/state）と digest.py の受け口を使う回を、手元の D1 と本物の digest.py で通しで確かめる。

web/ の使い捨ての写しを手元の D1 と vite で起動し、digest.py を使い捨てのディレクトリで次の順に動かす。
  1. 取得の回の送り出し（--collect --no-classify --no-fetch）。X は呼ばない
  2. 受け口から読む送信の回の dry-run（--state remote --dry-run --no-fetch）
  3. 受け口から読む送信の回（--state remote）。Discord、メール送信 API、Workers AI は 127.0.0.1 のにせもの、
     号は写しの /api/issues に送る
  4. 重ねて起きた送信の回（409 recent_send）
  5. 戻し（--state-rollback）
  6. 切り替えの基準の送信の回（--state-baseline）
秘密は Keychain を使わず環境変数で渡し、設定は config.toml を置かず X_TL_DIGEST_CONFIG で渡す（action と同じ形）。
claude と security と cf はにせもので、security と cf は呼ばれたら記録して失敗する。

使い方: uv run python .claude/skills/verify-x-tl-digest/scripts/verify.py run state-local
"""

import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import tomllib
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import verify_web as vw
from verify import POSTS, dump_toml, make_shims, split_stdout

SCENARIO = "state-local"
ACCOUNT = "verify-account"
WRAPPER = "import sys; sys.path.insert(0, '.'); import digest; digest.has_keychain = lambda: False; digest.main()"


class Stub:
    """Discord の webhook、メール送信 API、Workers AI の REST のにせもの。受けた要求を requests に残す。"""

    def __init__(self, cf_token: str, failing_mail: set[str]):
        self.requests: list[dict] = []
        self.cf_token = cf_token
        self.failing_mail = failing_mail
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"null")
                path = self.path.split("?")[0]
                stub.requests.append({"path": path, "body": body,
                                      "auth_ok": self.headers.get("authorization") == f"Bearer {stub.cf_token}"})
                if path == "/discord":
                    return self.reply(200, {"id": f"verify-{len(stub.discord())}"})
                if path == "/mail":
                    if body.get("to") in stub.failing_mail:
                        return self.reply(200, {"ok": False, "error": "verify rejects this address"})
                    return self.reply(200, {"ok": True, "messageId": "verify", "from": "verify@example.com"})
                if path == f"/client/v4/accounts/{ACCOUNT}/ai/run/@cf/cloudflare/clef":
                    if self.headers.get("authorization") != f"Bearer {stub.cf_token}":
                        return self.reply(401, {"success": False, "errors": [{"message": "bad token"}]})
                    p = 0.1 if "カレー" in body["state"]["text"] else 0.9
                    return self.reply(200, {"success": True, "errors": [], "messages": [], "result": {"answers": {
                        "is_tech": {"noul": p}, "worth": {"noul": p}, "importance": {"score": 2.5}}}})
                return self.reply(404, {"ok": False})

            def reply(self, status: int, data: dict):
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def of(self, path: str) -> list[dict]:
        return [r for r in self.requests if r["path"] == path]

    def discord(self) -> list[dict]:
        return self.of("/discord")

    def clef(self) -> list[dict]:
        return self.of(f"/client/v4/accounts/{ACCOUNT}/ai/run/@cf/cloudflare/clef")

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def seed_collect_db(path: Path, schema: str) -> None:
    """取得の台の DB。判定前の投稿4件と、まだ受け口に送っていない取得の回1件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds")
    earlier = (now - timedelta(minutes=10)).isoformat(timespec="seconds")
    db = sqlite3.connect(path)
    db.executescript(schema)
    for tid, author, text, urls in POSTS:
        db.execute(
            """INSERT INTO tweets (id, author, author_name, text, quoted_text, lang, created_at, likes, retweets, views,
               urls, fetched_at) VALUES (?, ?, ?, ?, NULL, 'ja', ?, 10, 1, 1000, ?, ?)""",
            (tid, author, author, text, stamp, json.dumps(urls), stamp),
        )
    db.execute("""INSERT INTO runs (started_at, finished_at, status, fetched, inserted, classified)
                  VALUES (?, ?, 'collected', 4, 4, 0)""", (earlier, earlier))
    db.commit()
    db.close()


def d1_state_rows(web_dir: Path) -> dict:
    """手元の D1 の sqlite を2つとも開き、state_* の行数を数える。issues の表がある方が公開の号の DB である。"""
    found = {}
    for path in (web_dir / ".void").rglob("*.sqlite"):
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "state_tweets" in tables:
            found["DB" if "issues" in tables else "STATE_DB"] = {
                t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("state_tweets", "state_collects", "state_sends", "state_pending")}
        db.close()
    return found


def digest_config(repo: Path, state_base: str, stub_base: str) -> dict:
    cfg = tomllib.loads((repo / "config.example.toml").read_text())
    for key in ("language", "timezone", "keychain", "web", "state"):
        cfg.pop(key, None)
    cfg["clef"]["account_id"] = ACCOUNT
    cfg["clef"]["api_base"] = f"{stub_base}/client/v4"
    cfg["mail"].update({"enabled": True, "to": ["agent@example.com", "reader@example.com"]})
    cfg["web"] = {"enabled": True, "endpoint": f"{state_base}/api/issues"}
    cfg["state"] = {"endpoint": f"{state_base}/api/state", "source": "verify"}
    return cfg


def run_digest(evid: Path, scratch: Path, env: dict, label: str, *flags: str) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-c", WRAPPER, *flags]
    proc = subprocess.run(cmd, cwd=scratch, env=env, capture_output=True, text=True, timeout=600)
    (evid / f"{label}.stdout.log").write_text(proc.stdout)
    (evid / f"{label}.stderr.log").write_text(proc.stderr)
    with (evid / "command.txt").open("a") as f:
        f.write(f"[{label}] cwd={scratch} exit={proc.returncode}\n  python -c <digest.py を has_keychain=False で呼ぶ> "
                f"{' '.join(flags)}\n")
    return proc


def drive(repo: Path, evid: Path, rec: vw.Recorder, summary: dict, tokens: dict, state: dict) -> None:
    rec.check("使い捨てのディレクトリが空で始まる（digest.py 用）", not any(state["digest_dir"].iterdir()))
    server = vw.start_local(repo, state["web_dir"], evid, rec, summary, tokens["news"],
                            extra_env={"STATE_API_TOKEN": tokens["state"]})
    state["server"] = server
    if server is None or not summary["server"]["ready"]:
        return
    base = rec.base
    stub = Stub(tokens["cf"], failing_mail={"reader@example.com"})
    state["stub"] = stub

    scratch = state["digest_dir"]
    shutil.copy2(repo / "digest.py", scratch / "digest.py")
    sys.path.insert(0, str(scratch))
    import digest  # noqa: E402

    seed_collect_db(scratch / "data" / "digest.sqlite", digest.SCHEMA)
    cfg = digest_config(repo, base, stub.base)
    (evid / "config.toml").write_text(dump_toml(cfg))
    shims = make_shims(scratch / "bin", evid, SCENARIO, fake_claude=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("X_TL_DIGEST_", "CLOUDFLARE_"))}
    env["PATH"] = f"{scratch / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}"
    env.update({
        "X_TL_DIGEST_CONFIG": dump_toml(cfg),
        "X_TL_DIGEST_STATE_TOKEN": tokens["state"],
        "X_TL_DIGEST_CF_AI_TOKEN": tokens["cf"],
        "X_TL_DIGEST_DISCORD_WEBHOOK": f"{stub.base}/discord",
        "X_TL_DIGEST_MAIL_URL": f"{stub.base}/mail",
        "X_TL_DIGEST_MAIL_TOKEN": tokens["mail"],
        "X_TL_DIGEST_WEB_TOKEN": tokens["news"],
    })
    for name, shim in shims.items():
        found = shutil.which(name, path=env["PATH"])
        if not rec.check(f"{name} のにせものが PATH の先頭にある", Path(found or "") == shim, found):
            return
    rec.check("digest.py の使い捨てのディレクトリに config.toml が無い（設定は X_TL_DIGEST_CONFIG）",
              not (scratch / "config.toml").exists())

    def send_input(label: str) -> dict:
        resp = rec.fetch(label, "/api/state/send-input?lookback_hours=36", auth=tokens["state"], auth_kind="state")
        rec.check(f"{label}: 200 と JSON", resp.status == 200 and resp.json().get("ok") is True, resp.status)
        return resp.json()

    for method, path in vw.STATE_ROUTES:
        resp = rec.fetch(f"no-token {method} {path}", path, method=method, body=b"{}" if method != "GET" else None)
        rec.check(f"token なしの {method} {path} が 401", resp.status == 401, resp.status)
    resp = rec.fetch("news-token send-input", "/api/state/send-input", auth=tokens["news"], auth_kind="news")
    rec.check("NEWS_API_TOKEN の値では受け口に入れない（401）", resp.status == 401, resp.status)

    classify_body = {"model": "@cf/cloudflare/clef", "questions": {"is_tech": {"type": "noul", "instructions": "x"}},
                     "items": [{"id": "1", "state": {"text": "x"}}]}
    resp = rec.fetch("classify no-binding", "/api/state/classify", method="POST", body=json.dumps(classify_body).encode(),
                     auth=tokens["state"], auth_kind="state")
    rec.check("classify: 手元の dev には AI の binding が無いので 503 ai_unavailable",
              resp.status == 503 and resp.json().get("error") == "ai_unavailable", resp.status)
    resp = rec.fetch("classify invalid", "/api/state/classify", method="POST", body=b"{}",
                     auth=tokens["state"], auth_kind="state")
    rec.check("classify: 形の誤りは 400 invalid", resp.status == 400 and resp.json().get("error") == "invalid", resp.status)

    local_db = scratch / "data" / "digest.sqlite"

    # 1. 取得の回の送り出し
    proc = run_digest(evid, scratch, env, "1-collect", "--collect", "--no-classify", "--no-fetch")
    rec.check("1 取得の回: 終了コード0", proc.returncode == 0, proc.stderr[-2000:])
    db = sqlite3.connect(local_db)
    pushed = db.execute("SELECT COUNT(*) FROM tweets WHERE pushed_at IS NOT NULL").fetchone()[0]
    runs_pushed = db.execute("SELECT COUNT(*) FROM runs WHERE pushed_at IS NOT NULL").fetchone()[0]
    unclassified_local = db.execute("SELECT COUNT(*) FROM tweets WHERE classified_at IS NULL").fetchone()[0]
    db.close()
    rec.check("1 取得の回: 手元の投稿4件に pushed_at が付いた", pushed == 4, pushed)
    rec.check("1 取得の回: 前の回とこの回の2件に pushed_at が付いた", runs_pushed == 2, runs_pushed)
    rec.check("1 取得の回: --no-classify で判定していない", unclassified_local == 4 and not stub.clef(),
              unclassified_local)
    data = send_input("after-collect")
    rec.check("1 受け口: 判定前の投稿4件が未送信で並ぶ",
              sorted(t["id"] for t in data.get("tweets", [])) == ["1", "2", "3", "4"]
              and all(t["classified_at"] is None for t in data.get("tweets", [])), data.get("tweets"))
    rec.check("1 受け口: urls が配列で戻る",
              next((t["urls"] for t in data.get("tweets", []) if t["id"] == "1"), None)
              == ["https://example.com/exampledb-2-0"])
    rec.check("1 受け口: 取得の回が2件、source が verify",
              [c["source"] for c in data.get("collects", [])] == ["verify", "verify"], data.get("collects"))
    rec.check("1 受け口: 時刻は +00:00 の秒まで",
              all(str(c["started_at"]).endswith("+00:00") and len(c["started_at"]) == 25
                  for c in data.get("collects", [])), data.get("collects"))
    rec.check("1 受け口: last_collected_at がある、送信の回はまだ無い",
              data.get("last_collected_at") is not None and data.get("last_send") is None)

    before = local_db.stat().st_mtime_ns

    # 2. dry-run
    proc = run_digest(evid, scratch, env, "2-dry-run", "--state", "remote", "--dry-run", "--no-fetch")
    payloads, logs = split_stdout(proc.stdout)
    (evid / "2-dry-run.discord.json").write_text(json.dumps(payloads, ensure_ascii=False, indent=2))
    rec.check("2 dry-run: 終了コード0", proc.returncode == 0, proc.stderr[-2000:])
    rec.check("2 dry-run: Discord の payload を出した", bool(payloads) and bool(payloads[0].get("embeds")))
    rec.check("2 dry-run: Workers AI の REST で4件を判定した（にせもの）", len(stub.clef()) == 4, len(stub.clef()))
    rec.check("2 dry-run: Discord とメールに送っていない", not stub.discord() and not stub.of("/mail"))
    data = send_input("after-dry-run")
    rec.check("2 dry-run: 受け口に送信の回を作らず、判定の値も書かない",
              data.get("last_send") is None and all(t["classified_at"] is None for t in data.get("tweets", [])))

    # 3. 送信の回
    proc = run_digest(evid, scratch, env, "3-send", "--state", "remote")
    rec.check("3 送信の回: 終了コード0", proc.returncode == 0, proc.stderr[-2000:])
    digests = [r["body"] for r in stub.discord() if r["body"].get("embeds")]
    warnings = [r["body"]["content"] for r in stub.discord() if not r["body"].get("embeds")]
    (evid / "3-send.discord.json").write_text(json.dumps(digests, ensure_ascii=False, indent=2))
    rec.check("3 送信の回: Discord に号を1回送った", len(digests) == 1, len(digests))
    header = digests[0].get("content", "") if digests else ""
    rec.check("3 送信の回: 見出しの件数が受け口の取得の回から出る", "取得 1回・4件（新規 4件）→ 判定通過 3件" in header, header)
    rec.check("3 送信の回: Workers AI の REST の token が合っている", all(r["auth_ok"] for r in stub.clef()))
    mails = [r["body"]["to"] for r in stub.of("/mail")]
    rec.check("3 送信の回: メールを宛先ごとに送り、届いた宛先には1回だけ送った",
              sorted(set(mails)) == ["agent@example.com", "reader@example.com"]
              and mails.count("agent@example.com") == 1, mails)
    rec.check("3 送信の回: 届かなかった宛先は警告の1行を出した",
              any("メール送信失敗" in w for w in warnings), warnings)
    data = send_input("after-send")
    remaining = data.get("tweets", [])
    rec.check("3 受け口: 判定を通らなかった1件だけが未送信で残り、判定の値が書き戻された",
              [t["id"] for t in remaining] == ["4"] and remaining[0]["p_tech"] == 0.1, remaining)
    rec.check("3 受け口: 送信の回が posted", (data.get("last_send") or {}).get("status") == "posted",
              data.get("last_send"))
    pending = data.get("pending", [])
    rec.check("3 受け口: 届かなかった宛先のメールが控えに入った（to は届かなかった宛先だけ）",
              len(pending) == 1 and pending[0]["kind"] == "mail" and pending[0]["body"].get("to") == [
                  "reader@example.com"], pending)
    issues = rec.fetch("issues-after-send", "/api/issues?limit=5")
    listed = [i for i in issues.json().get("issues", [])]
    rec.check("3 Web版: 写しの /api/issues に号が載った", issues.status == 200 and len(listed) == 1, listed)
    rec.check("3 手元の DB に触っていない（受け口を使う回は一時の sqlite）", local_db.stat().st_mtime_ns == before)

    # 4. 重ねて起きた回
    proc = run_digest(evid, scratch, env, "4-recent", "--state", "remote")
    rec.check("4 重ねて起きた回: 終了コード0で、何も送らない",
              proc.returncode == 0 and len([r for r in stub.discord() if r["body"].get("embeds")]) == 1,
              proc.stderr[-2000:])
    rec.check("4 重ねて起きた回: 受け口が断って止まったとログに出た", "受け口が送信の回を断った" in proc.stdout)

    # 5. 戻し
    proc = run_digest(evid, scratch, env, "5-rollback", "--state-rollback")
    rec.check("5 戻し: 終了コード0", proc.returncode == 0, proc.stderr[-2000:])
    db = sqlite3.connect(local_db)
    db.row_factory = sqlite3.Row
    marked = {r["id"]: r["digest_run"] for r in db.execute("SELECT id, digest_run FROM tweets")}
    four = db.execute("SELECT p_tech FROM tweets WHERE id = '4'").fetchone()["p_tech"]
    boundary = db.execute("SELECT status FROM runs ORDER BY id DESC LIMIT 1").fetchone()["status"]
    db.close()
    rec.check("5 戻し: 受け口の側が送った 1〜3 に手元で印が付き、4 は未送信のまま",
              all(marked[t] is not None for t in ("1", "2", "3")) and marked["4"] is None, marked)
    rec.check("5 戻し: 受け口の判定の値を手元の判定前の行に写した", four == 0.1, four)
    rec.check("5 戻し: 集計の境目の skipped の回を足した", boundary == "skipped", boundary)
    moved = sorted(p.name for p in (scratch / "data" / "pending_mail").glob("*.json"))
    rec.check("5 戻し: 未送信のメールを data/pending_mail に移した",
              moved == [f"{pending[0]['key']}.json"] if pending else False, moved)
    data = send_input("after-rollback")
    rec.check("5 戻し: 受け口から控えが消えた", data.get("pending") == [], data.get("pending"))

    # 6. 切り替えの基準の送信の回
    db = sqlite3.connect(local_db)
    db.execute("INSERT INTO runs (started_at, finished_at, status) VALUES (?, ?, 'posted')",
               (datetime.now(timezone.utc).isoformat(timespec="seconds"),) * 2)
    db.commit()
    db.close()
    proc = run_digest(evid, scratch, env, "6-baseline", "--state-baseline")
    rec.check("6 基準の送信の回: 終了コード0", proc.returncode == 0, proc.stderr[-2000:])
    data = send_input("after-baseline")
    rec.check("6 受け口: 基準の回で未送信の行が無くなる", data.get("tweets") == [], data)
    rec.check("6 受け口: 最後の送信の回が posted（基準の回）",
              (data.get("last_send") or {}).get("status") == "posted", data.get("last_send"))

    images = ["https://pbs.twimg.com/media/verify-a.jpg", "https://pbs.twimg.com/media/verify-b.jpg"]
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tweet = {"id": "9001", "author": "verify", "author_name": "verify", "text": "画像つきの投稿", "quoted_text": None,
             "lang": "ja", "created_at": stamp, "likes": 1, "retweets": 0, "views": 1, "urls": [], "images": images,
             "fetched_at": stamp, "p_tech": None, "p_worth": None, "importance": None, "classified_at": None}
    resp = rec.fetch("collects-images", "/api/state/collects", method="POST", auth=tokens["state"], auth_kind="state",
                     body=json.dumps({"tweets": [tweet]}).encode())
    rec.check("7 images: POST /collects が 200", resp.status == 200, resp.status)
    data = send_input("after-images")
    stored = next((t for t in data.get("tweets", []) if t["id"] == "9001"), {})
    rec.check("7 images: send-input が配列のまま返す", stored.get("images") == images, stored)
    rec.check("7 received_at がある", str(stored.get("received_at", "")).endswith("+00:00"), stored)
    rec.check("7 previous_send_started_at が基準の回の started_at",
              data.get("previous_send_started_at") == (data.get("last_send") or {}).get("started_at")
              and data.get("previous_send_started_at") is not None, data.get("previous_send_started_at"))

    def start_send(label: str, slot: datetime) -> vw.Resp:
        body = {"started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "slot_started_at": slot.isoformat(timespec="seconds")}
        return rec.fetch(label, "/api/state/sends", method="POST", auth=tokens["state"], auth_kind="state",
                         body=json.dumps(body).encode())

    last = data.get("last_send") or {}
    next_slot = datetime.now(timezone.utc) + timedelta(seconds=1)
    resp = start_send("slot-same", next_slot - timedelta(hours=1))
    rec.check("8 枠: 同じ枠に posted があれば 409 で、その回が返る",
              resp.status == 409 and resp.json().get("send", {}).get("id") == last.get("id"), resp.status)
    resp = start_send("slot-next", next_slot)
    rec.check("8 枠: 6時間以内の posted があっても、次の枠の回は 201", resp.status == 201, resp.status)
    running = resp.json().get("send_id")
    resp = start_send("slot-running", next_slot + timedelta(hours=1))
    rec.check("8 枠: running があれば、次の枠でも 409",
              resp.status == 409 and resp.json().get("send", {}).get("id") == running, resp.status)

    counts = d1_state_rows(state["web_dir"])
    summary["state_rows"] = counts
    rec.check("受け口の行は専用 D1 にだけ入る（DB の state_* は0行、STATE_DB には行がある）",
              sorted(counts) == ["DB", "STATE_DB"] and sum(counts["DB"].values()) == 0
              and all(counts["STATE_DB"][t] > 0 for t in ("state_tweets", "state_collects", "state_sends")), counts)

    forbidden = (evid / "forbidden-calls.log").read_text() if (evid / "forbidden-calls.log").exists() else ""
    rec.check("Keychain（security）と cf を一度も呼んでいない", forbidden == "", forbidden)
    summary["stub_requests"] = [{"path": r["path"], "to": r["body"].get("to") if isinstance(r["body"], dict) else None}
                                for r in stub.requests]


def run(repo: Path, evidence_root: Path) -> int:
    if not (repo / "web" / "node_modules").is_dir():
        raise SystemExit("web/node_modules が無い。cd web && bun install を先に走らせる")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    evid = evidence_root / f"{stamp}-{SCENARIO}"
    evid.mkdir(parents=True)
    summary: dict = {"scenario": SCENARIO, "evidence": str(evid), "source": vw.source_state(repo),
                     "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    rec = vw.Recorder(evid, "")
    tokens = {name: secrets.token_hex(32) for name in ("news", "state", "cf", "mail")}
    state: dict = {"server": None, "stub": None, "web_dir": Path(tempfile.mkdtemp(prefix="xtl-state-web-")),
                   "digest_dir": Path(tempfile.mkdtemp(prefix="xtl-state-digest-"))}
    try:
        vw.guarded(rec, lambda: drive(repo, evid, rec, summary, tokens, state))
    finally:
        if state["stub"] is not None:
            state["stub"].stop()
        server = state["server"]
        if server is not None:
            def stop():
                summary["server_stop"] = vw.stop_server(server)
                return not summary["server_stop"]["group_left"], summary["server_stop"]
            vw.attempt(rec, "止めた後、vite のプロセスグループが残っていない", stop)
            vw.attempt(rec, "止めた後、使い捨てのポートが空いている",
                       lambda: (vw.listening_pids(summary["server"]["port"]) == [], summary["server"]["port"]))
        for key in ("web_dir", "digest_dir"):
            shutil.rmtree(state[key], ignore_errors=True)
            rec.check(f"使い捨てのディレクトリが消えている（{key}）", not state[key].exists(), str(state[key]))
        vw.attempt(rec, "証拠のどのファイルにも手元の token が残っていない", lambda: (
            not (leaked := [str(f) for f in evid.rglob("*") if f.is_file()
                            and any(t.encode() in f.read_bytes() for t in tokens.values())]), leaked))
        vw.write_summary(evid, summary, rec)
    return vw.exit_code(rec)
