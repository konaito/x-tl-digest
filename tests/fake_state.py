"""状態の受け口（web/STATE_API.md）のにせもの。digest.state_request の代わりに置き、受けた要求を calls に残す。

本物の受け口は web/ の Worker で、決まりの正本は web/STATE_API.md にある。ここでは digest.py が頼る決まりだけを写す。
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import digest

FIXTURES = Path(__file__).resolve().parent.parent / "web" / "tests" / "fixtures" / "state"
ENDPOINT = "https://news.example.com/api/state"
TOKEN = "state-token-for-tests"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


class FakeState:
    def __init__(self):
        self.tweets: dict[str, dict] = {}
        self.collects: list[dict] = []
        self.sends: list[dict] = []
        self.pending: dict[tuple[str, str], dict] = {}
        self.calls: list[tuple[str, str, object]] = []
        # 口ごとに、次の要求で返す失敗の状態コードを先頭から使う。例: {"PATCH /sends": [503]}
        self.failures: dict[str, list[int]] = {}
        # 真なら、previous_send_started_at と received_at を返さない古い受け口になる。
        self.legacy = False
        # 真なら、slot_started_at を見ずに6時間の決まりで断る古い受け口になる。
        self.old_send_rule = False
        # POST /classify の1件を判定する関数。state を受けて answers を返し、例外ならその件の error になる。
        self.judge = None
        self.classify_requests: list[dict] = []

    def now(self) -> datetime:
        return digest.datetime.now(timezone.utc).replace(microsecond=0)

    # --- 試験の準備に使う ---

    def add_tweet(self, tid: str, fetched_at: str | None = None, classified: bool = True, **extra) -> dict:
        row = {
            "id": tid, "author": f"user{tid}", "author_name": f"User {tid}", "text": f"post {tid}",
            "quoted_text": None, "lang": "ja", "created_at": iso(self.now()), "likes": 1, "retweets": 0,
            "views": 10, "urls": [], "fetched_at": fetched_at or iso(self.now() - timedelta(minutes=30)),
            "p_tech": 0.9 if classified else None, "p_worth": 0.9 if classified else None,
            "importance": 2.0 if classified else None,
            "classified_at": iso(self.now() - timedelta(minutes=20)) if classified else None,
            "send_id": None, "received_at": iso(self.now() - timedelta(minutes=25)),
        }
        row.update(extra)
        self.tweets[tid] = row
        return row

    def add_collect(self, status: str = "collected", minutes_ago: int = 10, fetched: int = 0, inserted: int = 0,
                    errors: list | None = None) -> dict:
        started = self.now() - timedelta(minutes=minutes_ago)
        collect = {
            "source": "mac-mini", "local_run_id": len(self.collects) + 1, "started_at": iso(started),
            "finished_at": iso(started + timedelta(seconds=30)), "status": status, "fetched": fetched,
            "inserted": inserted, "classified": 0, "errors": errors or [],
        }
        self.collects.append(collect)
        return collect

    def add_send(self, status: str, minutes_ago: int) -> dict:
        started = self.now() - timedelta(minutes=minutes_ago)
        send = {"id": len(self.sends) + 1, "started_at": iso(started), "finished_at": None, "status": status,
                "passed": None, "trends": None, "discord_message_ids": None, "stats": None, "error": None,
                "baseline": False}
        self.sends.append(send)
        return send

    def unsent(self) -> list[str]:
        return sorted(t["id"] for t in self.tweets.values() if t["send_id"] is None)

    def paths(self) -> list[str]:
        return [f"{method} {path.split('?')[0]}" for method, path, _ in self.calls]

    # --- 受け口 ---

    def handle(self, endpoint: str, token: str, method: str, path: str, body: dict | None = None) -> dict:
        assert endpoint == ENDPOINT and token == TOKEN, (endpoint, token)
        self.calls.append((method, path, json.loads(json.dumps(body)) if body is not None else None))
        route = urlsplit(path).path
        key = f"{method} /{route.strip('/').split('/')[0]}"
        if self.failures.get(key):
            status = self.failures[key].pop(0)
            raise digest.StateError(f"状態の受け口が HTTP {status}", status, {"ok": False, "error": "fake"})
        parts = route.strip("/").split("/")
        if method == "POST" and parts == ["classify"]:
            return self.post_classify(body)
        if method == "POST" and parts == ["collects"]:
            return self.post_collects(body)
        if method == "GET" and parts == ["send-input"]:
            query = parse_qs(urlsplit(path).query)
            return self.send_input(int(query.get("lookback_hours", ["36"])[0]))
        if method == "POST" and parts == ["sends"]:
            return self.post_sends(body)
        if method == "PATCH" and parts[0] == "sends" and len(parts) == 2:
            return self.patch_send(int(parts[1]), body)
        if parts[0] == "pending" and len(parts) == 3:
            if method == "PUT":
                self.pending[(parts[1], parts[2])] = {"body": body["body"], "rejected": body["rejected"]}
            else:
                self.pending.pop((parts[1], parts[2]), None)
            return {"ok": True}
        if method == "PATCH" and parts == ["tweets"]:
            updated = 0
            for item in body["classified"]:
                row = self.tweets.get(item["id"])
                if row and row["classified_at"] is None:
                    row.update({k: item[k] for k in ("p_tech", "p_worth", "importance", "classified_at")})
                    updated += 1
            return {"ok": True, "updated": updated}
        raise AssertionError(f"知らない口: {method} {path}")

    def post_classify(self, body: dict) -> dict:
        """C7 の形の検査と、件ごとの answers か error。"""
        valid = (body["model"] == "@cf/cloudflare/clef" and 1 <= len(body["questions"]) <= 64
                 and 1 <= len(body["items"]) <= 20 and len(json.dumps(body, ensure_ascii=False).encode()) <= 1_000_000)
        if not valid:
            raise digest.StateError("状態の受け口が HTTP 400", 400, {"ok": False, "error": "invalid"})
        self.classify_requests.append(body)
        results = []
        for item in body["items"]:
            try:
                results.append({"id": item["id"], "answers": self.judge(item["state"])})
            except Exception as e:
                results.append({"id": item["id"], "error": str(e)})
        return {"ok": True, "results": results}

    def post_collects(self, body: dict) -> dict:
        assert len(body.get("tweets", [])) <= 200
        inserted = 0
        for t in body.get("tweets", []):
            if t["id"] not in self.tweets:
                self.tweets[t["id"]] = {**t, "send_id": None, "received_at": iso(self.now())}
                inserted += 1
        collect_inserted = False
        if "collect" in body:
            c = body["collect"]
            if not any((x["source"], x["local_run_id"]) == (c["source"], c["local_run_id"]) for x in self.collects):
                self.collects.append(dict(c))
                collect_inserted = True
        return {"ok": True, "tweets_inserted": inserted, "collect_inserted": collect_inserted}

    def send_input(self, lookback_hours: int) -> dict:
        since = self.now() - timedelta(hours=lookback_hours)
        tweets = sorted(
            (t for t in self.tweets.values() if t["send_id"] is None and parse(t["fetched_at"]) > since),
            key=lambda t: (t["fetched_at"], t["id"]),
        )
        bounds = [parse(s["started_at"]) for s in self.sends if s["status"] in ("posted", "skipped")]
        boundary = max(bounds) if bounds else None
        collects = sorted(
            (c for c in self.collects if boundary is None or parse(c["started_at"]) > boundary),
            key=lambda c: c["started_at"],
        )[-50:]
        collected = [c["finished_at"] for c in self.collects if c["status"] == "collected"]
        last = self.sends[-1] if self.sends else None
        hidden = {"send_id", "received_at"} if self.legacy else {"send_id"}
        previous = {} if self.legacy else {"previous_send_started_at": iso(boundary) if boundary else None}
        return {
            "ok": True,
            "now": iso(self.now()),
            **previous,
            "tweets": [{k: v for k, v in t.items() if k not in hidden} for t in tweets],
            "collects": collects,
            "last_collected_at": max(collected) if collected else None,
            "last_send": {k: last[k] for k in ("id", "status", "started_at", "finished_at")} if last else None,
            "pending": [{"kind": kind, "key": key, "body": p["body"]}
                        for (kind, key), p in sorted(self.pending.items()) if p["rejected"] is None],
        }

    def post_sends(self, body: dict) -> dict:
        now = self.now()
        abandoned = []
        for s in self.sends:
            if s["status"] == "running" and parse(s["started_at"]) < now - timedelta(minutes=60):
                s["status"] = "abandoned"
                abandoned.append({"id": s["id"], "started_at": s["started_at"]})
        if body.get("baseline"):
            send = self.add_send("posted", 0)
            send.update({"started_at": iso(parse(body["started_at"])), "baseline": True})
            for t in self.tweets.values():
                if t["send_id"] is None:
                    t["send_id"] = send["id"]
            return {"ok": True, "send_id": send["id"], "abandoned": abandoned}
        slot = None if self.old_send_rule else body.get("slot_started_at")
        for s in reversed(self.sends):
            if slot is None:
                blocked = s["status"] in ("posted", "running") and parse(s["started_at"]) > now - timedelta(hours=6)
            else:
                blocked = s["status"] == "running" or (
                    s["status"] == "posted" and parse(s["started_at"]) >= parse(slot))
            if blocked:
                raise digest.StateError("状態の受け口が HTTP 409", 409, {
                    "ok": False, "error": "recent_send",
                    "send": {"id": s["id"], "status": s["status"], "started_at": s["started_at"]},
                })
        send = self.add_send("running", 0)
        send["started_at"] = iso(parse(body["started_at"]))
        return {"ok": True, "send_id": send["id"], "abandoned": abandoned}

    def patch_send(self, send_id: int, body: dict) -> dict:
        send = next((s for s in self.sends if s["id"] == send_id), None)
        if send is None:
            raise digest.StateError("状態の受け口が HTTP 404", 404, {"ok": False, "error": "not_found"})
        closed = digest.StateError("状態の受け口が HTTP 409", 409, {"ok": False, "error": "send_closed"})
        if send["status"] == "posted" and "consume" not in body and body.get("status", "posted") == "posted":
            send["error"] = body.get("error")
            return {"ok": True}
        if send["status"] != "running":
            raise closed
        out = {"ok": True}
        if "consume" in body:
            assert len(body["consume"]) <= 1000
            consumed = 0
            for tid in body["consume"]:
                row = self.tweets.get(tid)
                if row and row["send_id"] is None:
                    row["send_id"] = send_id
                    consumed += 1
            out["consumed"] = consumed
        if "status" in body:
            for k in ("status", "finished_at", "passed", "trends", "discord_message_ids", "stats", "error"):
                if k in body:
                    send[k] = body[k]
            if body["status"] == "failed":
                for t in self.tweets.values():
                    if t["send_id"] == send_id:
                        t["send_id"] = None
        return out
