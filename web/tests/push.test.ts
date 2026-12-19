import { afterAll, beforeAll, beforeEach, describe, expect, setSystemTime, test } from "bun:test";
import { createTestEnv, type TestEnv } from "void/testing";
import type { Issue } from "../src/issue";
import { PUSH_FRESH_HOURS, PUSH_SUBSCRIPTIONS_MAX, PUSH_TTL_SECONDS } from "../src/limits";
import {
  type PushConfig,
  type PushFetch,
  deleteSubscription,
  listSubscriptions,
  noticeFor,
  notifyIfNew,
  parseEndpoint,
  parseSubscription,
  pushConfig,
  saveSubscription,
  sendNotice,
  shouldNotify,
} from "../src/push";
import { upsertIssue } from "../src/store";
import { sampleIssue } from "./sample";
import { decryptPush, newSubscriber, newVapidKeys, type Subscriber, toBase64Url, verifyVapid } from "./webpush";

let t: TestEnv;
let config: PushConfig;
beforeAll(async () => {
  t = await createTestEnv();
  config = { ...(await newVapidKeys()), subject: "https://news.example" };
});
beforeEach(() => t.reset());
afterAll(() => t.dispose());

const HOUR = 60 * 60 * 1000;
const FCM = "https://fcm.googleapis.com/fcm/send/";

function jst(date: Date): string {
  const shifted = new Date(date.getTime() + 9 * HOUR);
  return `${shifted.toISOString().slice(0, 19)}+09:00`;
}

function idOf(sentAt: string): string {
  const [day, time] = sentAt.slice(0, 16).split("T");
  return `${day}-${time.replace(":", "")}`;
}

function issueAt(sentAt: string, overrides: Partial<Issue> = {}): Issue {
  return sampleIssue({ id: idOf(sentAt), sent_at: sentAt, ...overrides });
}

type Delivery = { url: string; headers: Headers; body: Uint8Array<ArrayBuffer> };

function recorder(statuses: Record<string, number | "throw"> = {}): { fetch: PushFetch; deliveries: Delivery[] } {
  const deliveries: Delivery[] = [];
  const fetch: PushFetch = async (url, init) => {
    const headers = new Headers(init.headers);
    const endpoint = headers.get("x-push-endpoint") ?? url;
    deliveries.push({ url, headers, body: new Uint8Array(init.body as Uint8Array<ArrayBuffer>) });
    const status = statuses[endpoint] ?? 201;
    if (status === "throw") throw new Error("network down");
    return new Response(null, { status });
  };
  return { fetch, deliveries };
}

async function subscribe(...subscribers: Subscriber[]) {
  for (const s of subscribers) {
    const parsed = parseSubscription({ endpoint: s.endpoint, expirationTime: null, keys: s.keys });
    if (!parsed.ok) throw new Error(parsed.problem);
    await t.run(() => saveSubscription(parsed.subscription));
  }
}

async function store(issue: Issue): Promise<boolean> {
  return (await t.run(() => upsertIssue(issue))).created;
}

async function receive(issue: Issue, now: Date, fetch: PushFetch, using: PushConfig | undefined = config): Promise<boolean> {
  const created = await store(issue);
  return t.run(() => notifyIfNew(issue, created, now, using, fetch));
}

async function endpoints(): Promise<string[]> {
  return (await t.run(() => listSubscriptions())).map((s) => s.endpoint).sort();
}

describe("通知を出すかの判定", () => {
  const now = new Date("2026-12-20T03:00:00Z");
  test("初めて載った号で、sent_at が6時間以内なら出す", () => {
    expect(shouldNotify(true, jst(now), now)).toBe(true);
    expect(shouldNotify(true, jst(new Date(now.getTime() - PUSH_FRESH_HOURS * HOUR + 60_000)), now)).toBe(true);
  });
  test("載せ直しでは出さない", () => {
    expect(shouldNotify(false, jst(now), now)).toBe(false);
  });
  test("sent_at が6時間より前なら出さない", () => {
    expect(shouldNotify(true, jst(new Date(now.getTime() - PUSH_FRESH_HOURS * HOUR - 60_000)), now)).toBe(false);
    expect(shouldNotify(true, "2026-10-01T10:00:00+09:00", now)).toBe(false);
  });
  test("sent_at が今より10分を超えて先なら出さない", () => {
    expect(shouldNotify(true, jst(new Date(now.getTime() + 11 * 60_000)), now)).toBe(false);
    expect(shouldNotify(true, jst(new Date(now.getTime() + 5 * 60_000)), now)).toBe(true);
  });
});

describe("通知の中身", () => {
  test("題は号の題と日時、本文は先頭の見出し3件、開く先は号のページ", () => {
    const base = sampleIssue();
    const topics = ["一つ目", "二つ目", "三つ目", "四つ目"].map((title) => ({ ...base.topics[1], title }));
    const notice = noticeFor({ ...base, topics });
    expect(notice).toEqual({
      title: "XおすすめTLの技術トレンド 12/19 10:01",
      body: "一つ目\n二つ目\n三つ目",
      url: "/issues/2026-12-19-1001",
      tag: "issue-2026-12-19-1001",
    });
  });
  test("長い見出しを切り、暗号化の前の大きさを 4KB の上限より十分小さくする", () => {
    const base = sampleIssue();
    const long = "長".repeat(500);
    const notice = noticeFor({ ...base, title: "題".repeat(200), topics: Array.from({ length: 50 }, () => ({ ...base.topics[1], title: long })) });
    expect(new TextEncoder().encode(JSON.stringify(notice)).byteLength).toBeLessThan(2000);
    expect(notice.body.split("\n")).toHaveLength(3);
    expect(notice.body.split("\n")[0].endsWith("…")).toBe(true);
  });
  test("見出しの改行と連続した空白は1つの空白にする", () => {
    const base = sampleIssue();
    const notice = noticeFor({ ...base, topics: [{ ...base.topics[1], title: "改行\nを含む   見出し" }] });
    expect(notice.body).toBe("改行 を含む 見出し");
  });
});

describe("購読の形の確認", () => {
  test("FCM、Apple、Mozilla、Windows の https の endpoint を受ける", async () => {
    const s = await newSubscriber(`${FCM}abc`);
    for (const endpoint of [
      `${FCM}abc`,
      "https://web.push.apple.com/QGuQyavXutnMH",
      "https://updates.push.services.mozilla.com/wpush/v2/gAAAA",
      "https://wns2-par02p.notify.windows.com/w/?token=BQYAAA",
    ]) {
      expect(parseSubscription({ endpoint, keys: s.keys }).ok).toBe(true);
    }
  });
  test("push のサービスでない endpoint、http、ポート付き、利用者の情報付きを断る", async () => {
    const s = await newSubscriber(`${FCM}abc`);
    for (const endpoint of [
      "https://example.com/push",
      "http://fcm.googleapis.com/fcm/send/abc",
      "https://fcm.googleapis.com:8443/fcm/send/abc",
      "https://user@fcm.googleapis.com/fcm/send/abc",
      "https://evil-push.apple.com.example/x",
      "https://notify.windows.com.evil/x",
      "not a url",
      `${FCM}${"a".repeat(2100)}`,
    ]) {
      expect(parseSubscription({ endpoint, keys: s.keys }).ok).toBe(false);
    }
  });
  test("p256dh は 65 バイトの非圧縮の点、auth は 16 バイト", async () => {
    const s = await newSubscriber(`${FCM}abc`);
    expect(parseSubscription({ endpoint: s.endpoint, keys: { ...s.keys, p256dh: toBase64Url(new Uint8Array(64)) } }).ok).toBe(false);
    expect(parseSubscription({ endpoint: s.endpoint, keys: { ...s.keys, p256dh: toBase64Url(new Uint8Array(65)) } }).ok).toBe(false);
    expect(parseSubscription({ endpoint: s.endpoint, keys: { ...s.keys, auth: toBase64Url(new Uint8Array(15)) } }).ok).toBe(false);
    expect(parseSubscription({ endpoint: s.endpoint, keys: { ...s.keys, auth: "!!!" } }).ok).toBe(false);
    expect(parseSubscription({ endpoint: s.endpoint }).ok).toBe(false);
    expect(parseSubscription(null).ok).toBe(false);
  });
  test("解除は endpoint だけを見る", () => {
    expect(parseEndpoint({ endpoint: `${FCM}abc` }).ok).toBe(true);
    expect(parseEndpoint({ endpoint: "https://example.com/x" }).ok).toBe(false);
  });
});

describe("鍵と受け口の設定", () => {
  test("鍵が無ければ通知を使わない", () => {
    expect(pushConfig({}, "https://news.example")).toBeUndefined();
    expect(pushConfig({ VAPID_PUBLIC_KEY: config.publicKey }, "https://news.example")).toBeUndefined();
  });
  test("subject はサイトの origin", () => {
    expect(pushConfig({ VAPID_PUBLIC_KEY: config.publicKey, VAPID_PRIVATE_KEY: config.privateKey }, "https://news.example")).toEqual({
      publicKey: config.publicKey,
      privateKey: config.privateKey,
      subject: "https://news.example",
    });
  });
  test("試験の受け口は loopback の http だけを受ける", () => {
    const keys = { VAPID_PUBLIC_KEY: config.publicKey, VAPID_PRIVATE_KEY: config.privateKey };
    expect(pushConfig({ ...keys, PUSH_TEST_RECEIVER: "http://127.0.0.1:9876/push" }, "http://127.0.0.1:5317")?.receiver).toBe(
      "http://127.0.0.1:9876/push",
    );
    expect(pushConfig({ ...keys, PUSH_TEST_RECEIVER: "http://localhost:9876/push" }, "x")?.receiver).toBe("http://localhost:9876/push");
    for (const receiver of ["https://example.com/push", "http://10.0.0.1/push", "http://127.0.0.1.example.com/x", "nope"]) {
      expect(pushConfig({ ...keys, PUSH_TEST_RECEIVER: receiver }, "x")?.receiver).toBeUndefined();
    }
  });
});

describe("購読の保存", () => {
  test("同じ endpoint は1行にし、鍵を新しい方にする", async () => {
    const a = await newSubscriber(`${FCM}a`);
    const b = await newSubscriber(`${FCM}a`);
    const first = parseSubscription({ endpoint: a.endpoint, keys: a.keys });
    const second = parseSubscription({ endpoint: b.endpoint, keys: b.keys });
    if (!first.ok || !second.ok) throw new Error("形が違う");
    expect(await t.run(() => saveSubscription(first.subscription))).toBe("created");
    expect(await t.run(() => saveSubscription(second.subscription))).toBe("updated");
    const rows = await t.run(() => listSubscriptions());
    expect(rows).toEqual([{ endpoint: a.endpoint, p256dh: b.keys.p256dh, auth: b.keys.auth }]);
  });
  test(`${PUSH_SUBSCRIPTIONS_MAX} 件を超える新しい購読を断り、上限でも既存の endpoint の更新は受ける`, async () => {
    const s = await newSubscriber(`${FCM}x`);
    const values = Array.from({ length: PUSH_SUBSCRIPTIONS_MAX }, (_, i) => [`${FCM}fill-${i}`, s.keys.p256dh, s.keys.auth]);
    await (t.env.DB as D1Database)
      .prepare(
        `INSERT INTO push_subscriptions (endpoint, p256dh, auth, created_at, updated_at)
         SELECT json_extract(value, '$[0]'), json_extract(value, '$[1]'), json_extract(value, '$[2]'), '2026-12-20T00:00:00Z', '2026-12-20T00:00:00Z'
         FROM json_each(?1)`,
      )
      .bind(JSON.stringify(values))
      .run();
    const fresh = parseSubscription({ endpoint: `${FCM}one-more`, keys: s.keys });
    const existing = parseSubscription({ endpoint: `${FCM}fill-0`, keys: s.keys });
    if (!fresh.ok || !existing.ok) throw new Error("形が違う");
    expect(await t.run(() => saveSubscription(fresh.subscription))).toBe("full");
    expect(await t.run(() => saveSubscription(existing.subscription))).toBe("updated");
    expect((await endpoints()).length).toBe(PUSH_SUBSCRIPTIONS_MAX);
  });
  test("解除で行を消し、無い endpoint の解除は false を返す", async () => {
    const a = await newSubscriber(`${FCM}a`);
    await subscribe(a);
    expect(await t.run(() => deleteSubscription(a.endpoint))).toBe(true);
    expect(await t.run(() => deleteSubscription(a.endpoint))).toBe(false);
    expect(await endpoints()).toEqual([]);
  });
});

describe("新しい号の通知を送る", () => {
  const now = new Date();

  test("初めて載った新しい号で、購読の全員に暗号化した通知を送る", async () => {
    const a = await newSubscriber(`${FCM}a`);
    const b = await newSubscriber("https://web.push.apple.com/b");
    await subscribe(a, b);
    const issue = issueAt(jst(now));
    const { fetch, deliveries } = recorder();
    expect(await receive(issue, now, fetch)).toBe(true);
    expect(deliveries.map((d) => d.url).sort()).toEqual([a.endpoint, b.endpoint].sort());
    for (const subscriber of [a, b]) {
      const delivery = deliveries.find((d) => d.url === subscriber.endpoint);
      if (!delivery) throw new Error("届いていない");
      expect(delivery.headers.get("content-encoding")).toBe("aes128gcm");
      expect(delivery.headers.get("ttl")).toBe(String(PUSH_TTL_SECONDS));
      expect(JSON.parse(await decryptPush(subscriber, delivery.body))).toEqual(noticeFor(issue));
      const claims = await verifyVapid(delivery.headers.get("authorization") ?? "", config.publicKey);
      expect(claims.aud).toBe(new URL(subscriber.endpoint).origin);
      expect(claims.sub).toBe(config.subject);
      expect(claims.exp * 1000 - Date.now()).toBeLessThanOrEqual(24 * HOUR);
    }
  });

  test("同じ id の載せ直しでは送らない", async () => {
    await subscribe(await newSubscriber(`${FCM}a`));
    const issue = issueAt(jst(now));
    const first = recorder();
    expect(await receive(issue, now, first.fetch)).toBe(true);
    expect(first.deliveries).toHaveLength(1);
    const again = recorder();
    expect(await receive({ ...issue, stats: "埋め戻しで送り直した" }, new Date(now.getTime() + 1000), again.fetch)).toBe(false);
    expect(await receive(issue, new Date(now.getTime() + 2000), again.fetch)).toBe(false);
    expect(again.deliveries).toHaveLength(0);
  });

  test("初めて載った号でも、sent_at が6時間より前なら送らない", async () => {
    await subscribe(await newSubscriber(`${FCM}a`));
    const { fetch, deliveries } = recorder();
    expect(await receive(issueAt(jst(new Date(now.getTime() - 7 * HOUR))), now, fetch)).toBe(false);
    expect(await receive(issueAt("2026-10-01T10:00:00+09:00"), now, fetch)).toBe(false);
    expect(deliveries).toHaveLength(0);
  });

  test("鍵が無ければ送らない", async () => {
    await subscribe(await newSubscriber(`${FCM}a`));
    const { fetch, deliveries } = recorder();
    const issue = issueAt(jst(now));
    const created = await store(issue);
    expect(created).toBe(true);
    expect(await t.run(() => notifyIfNew(issue, created, now, undefined, fetch))).toBe(false);
    expect(deliveries).toHaveLength(0);
  });

  test("404 と 410 の購読を消し、ほかの失敗では残す。1件の失敗で残りを止めない", async () => {
    const gone = await newSubscriber(`${FCM}gone`);
    const missing = await newSubscriber(`${FCM}missing`);
    const broken = await newSubscriber(`${FCM}broken`);
    const offline = await newSubscriber(`${FCM}offline`);
    const ok = await newSubscriber(`${FCM}ok`);
    await subscribe(gone, missing, broken, offline, ok);
    const { fetch, deliveries } = recorder({
      [gone.endpoint]: 410,
      [missing.endpoint]: 404,
      [broken.endpoint]: 500,
      [offline.endpoint]: "throw",
    });
    expect(await receive(issueAt(jst(now)), now, fetch)).toBe(true);
    expect(deliveries).toHaveLength(5);
    expect(await endpoints()).toEqual([broken.endpoint, offline.endpoint, ok.endpoint].sort());
  });

  test("送った結果を状態コードごとに数え、暗号化の失敗と通信の失敗を分ける", async () => {
    const ok = await newSubscriber(`${FCM}ok`);
    const gone = await newSubscriber(`${FCM}gone`);
    const forbidden = await newSubscriber("https://web.push.apple.com/forbidden");
    const offline = await newSubscriber(`${FCM}offline`);
    await subscribe(ok, gone, forbidden, offline);
    const { fetch } = recorder({ [gone.endpoint]: 410, [forbidden.endpoint]: 403, [offline.endpoint]: "throw" });
    const report = await t.run(() => sendNotice(noticeFor(issueAt(jst(now))), config, fetch));
    expect(report).toEqual({ attempted: 4, sent: 1, removed: 1, failed: 2, outcomes: { "201": 1, "410": 1, "403": 1, fetch_error: 1 } });
    const broken = await t.run(() => sendNotice(noticeFor(issueAt(jst(now))), { ...config, privateKey: "AAAA" }, fetch));
    expect(broken.outcomes).toEqual({ payload_error: 3 });
  });

  test("試験の受け口があれば、暗号化はもとの endpoint で行い、送り先だけを替える", async () => {
    const a = await newSubscriber(`${FCM}a`);
    await subscribe(a);
    const { fetch, deliveries } = recorder();
    const issue = issueAt(jst(now));
    expect(await receive(issue, now, fetch, { ...config, receiver: "http://127.0.0.1:9876/push" })).toBe(true);
    expect(deliveries).toHaveLength(1);
    expect(deliveries[0].url).toBe("http://127.0.0.1:9876/push");
    expect(deliveries[0].headers.get("x-push-endpoint")).toBe(a.endpoint);
    expect(JSON.parse(await decryptPush(a, deliveries[0].body))).toEqual(noticeFor(issue));
    expect((await verifyVapid(deliveries[0].headers.get("authorization") ?? "", config.publicKey)).aud).toBe("https://fcm.googleapis.com");
  });
});

describe("号の保存が初めてかの判定", () => {
  test("同じ id を続けて保存すると、2回目は created にならない", async () => {
    const issue = issueAt("2026-12-19T10:01:28+09:00");
    expect(await store(issue)).toBe(true);
    for (let i = 0; i < 5; i++) expect(await store(issue)).toBe(false);
  });
  test("同じ時刻に同じ id を2回保存しても、2回目は created にならない", async () => {
    setSystemTime(new Date("2026-12-20T00:00:00.000Z"));
    try {
      const issue = issueAt("2026-12-19T10:01:28+09:00");
      expect(await store(issue)).toBe(true);
      expect(await store(issue)).toBe(false);
    } finally {
      setSystemTime();
    }
  });
});
