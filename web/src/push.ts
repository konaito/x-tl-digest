import { buildPushPayload } from "@block65/webcrypto-web-push";
import { waitUntil } from "void";
import { type Issue, issueTime } from "./issue";
import {
  PUSH_CONCURRENCY,
  PUSH_ENDPOINT_MAX_LENGTH,
  PUSH_FRESH_HOURS,
  PUSH_FUTURE_MINUTES,
  PUSH_HEADLINE_MAX_LENGTH,
  PUSH_HEADLINES,
  PUSH_SUBSCRIPTIONS_MAX,
  PUSH_TIMEOUT_MS,
  PUSH_TITLE_MAX_LENGTH,
  PUSH_TTL_SECONDS,
} from "./limits";
import { d1 } from "./store";

export type PushConfig = { publicKey: string; privateKey: string; subject: string; receiver?: string };
export type PushEnv = { VAPID_PUBLIC_KEY?: string; VAPID_PRIVATE_KEY?: string; PUSH_TEST_RECEIVER?: string };
export type Subscription = { endpoint: string; p256dh: string; auth: string };
export type Notice = { title: string; body: string; url: string; tag: string };
export type PushReport = { attempted: number; sent: number; removed: number; failed: number; outcomes: Record<string, number> };
type Outcome = number | "payload_error" | "fetch_error";
export type PushFetch = (url: string, init: RequestInit) => Promise<Response>;

const HOUR_MS = 60 * 60 * 1000;

// endpoint を発行する push のサービス。ほかの URL を受けると、Worker が登録された任意の URL へ POST することになる
const PUSH_HOSTS = ["fcm.googleapis.com", "updates.push.services.mozilla.com"];
const PUSH_HOST_SUFFIXES = [".push.apple.com", ".notify.windows.com"];
const LOOPBACK_HOSTS = ["127.0.0.1", "localhost", "[::1]"];

export function shouldNotify(created: boolean, sentAt: string, now: Date): boolean {
  if (!created) return false;
  const sent = Date.parse(sentAt);
  if (!Number.isFinite(sent)) return false;
  const age = now.getTime() - sent;
  return age <= PUSH_FRESH_HOURS * HOUR_MS && -age <= PUSH_FUTURE_MINUTES * 60 * 1000;
}

function clip(text: string, max: number): string {
  const line = text.replace(/\s+/g, " ").trim();
  const chars = [...line];
  return chars.length > max ? `${chars.slice(0, max - 1).join("")}…` : line;
}

export function noticeFor(issue: Issue): Notice {
  const [, month, day] = issueTime(issue.id).date.split("-").map(Number);
  const time = issueTime(issue.id).time;
  return {
    title: `${clip(issue.title, PUSH_TITLE_MAX_LENGTH)} ${month}/${day} ${time}`,
    body: issue.topics
      .slice(0, PUSH_HEADLINES)
      .map((topic) => clip(topic.title, PUSH_HEADLINE_MAX_LENGTH))
      .join("\n"),
    url: `/issues/${issue.id}`,
    tag: `issue-${issue.id}`,
  };
}

function testReceiver(raw: string | undefined): string | undefined {
  if (!raw) return undefined;
  try {
    const url = new URL(raw);
    return url.protocol === "http:" && LOOPBACK_HOSTS.includes(url.hostname) ? raw : undefined;
  } catch {
    return undefined;
  }
}

export function pushConfig(env: PushEnv, origin: string): PushConfig | undefined {
  if (!env.VAPID_PUBLIC_KEY || !env.VAPID_PRIVATE_KEY) return undefined;
  const receiver = testReceiver(env.PUSH_TEST_RECEIVER);
  return {
    publicKey: env.VAPID_PUBLIC_KEY,
    privateKey: env.VAPID_PRIVATE_KEY,
    subject: origin,
    ...(receiver ? { receiver } : {}),
  };
}

function decodedLength(value: unknown): number | undefined {
  if (typeof value !== "string" || !/^[A-Za-z0-9_-]+={0,2}$/.test(value)) return undefined;
  try {
    const bytes = atob(value.replace(/=+$/, "").replace(/-/g, "+").replace(/_/g, "/"));
    return bytes.length;
  } catch {
    return undefined;
  }
}

function isUncompressedPoint(value: string): boolean {
  const base64 = value.replace(/=+$/, "").replace(/-/g, "+").replace(/_/g, "/");
  return atob(base64).charCodeAt(0) === 4;
}

function isPushEndpoint(value: unknown): value is string {
  if (typeof value !== "string" || value.length > PUSH_ENDPOINT_MAX_LENGTH) return false;
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return false;
  }
  if (url.protocol !== "https:" || url.port !== "" || url.username !== "" || url.password !== "") return false;
  return PUSH_HOSTS.includes(url.hostname) || PUSH_HOST_SUFFIXES.some((suffix) => url.hostname.endsWith(suffix));
}

type Parsed<T> = { ok: true } & T | { ok: false; problem: string };

export function parseEndpoint(input: unknown): Parsed<{ endpoint: string }> {
  const endpoint = (input as { endpoint?: unknown } | null)?.endpoint;
  if (!isPushEndpoint(endpoint)) return { ok: false, problem: "endpoint が push のサービスの https の URL でない" };
  return { ok: true, endpoint };
}

export function parseSubscription(input: unknown): Parsed<{ subscription: Subscription }> {
  const parsed = parseEndpoint(input);
  if (!parsed.ok) return parsed;
  const keys = (input as { keys?: { p256dh?: unknown; auth?: unknown } }).keys;
  const p256dh = keys?.p256dh;
  const auth = keys?.auth;
  if (decodedLength(p256dh) !== 65 || !isUncompressedPoint(p256dh as string)) {
    return { ok: false, problem: "keys.p256dh が P-256 の非圧縮の点（65 バイト）でない" };
  }
  if (decodedLength(auth) !== 16) return { ok: false, problem: "keys.auth が 16 バイトでない" };
  return { ok: true, subscription: { endpoint: parsed.endpoint, p256dh: p256dh as string, auth: auth as string } };
}

export async function saveSubscription(subscription: Subscription): Promise<"created" | "updated" | "full"> {
  const now = new Date().toISOString();
  const c = d1();
  const [existed, saved] = await c.batch<Record<string, unknown>>([
    c.prepare("SELECT EXISTS (SELECT 1 FROM push_subscriptions WHERE endpoint = ?1) AS existed").bind(subscription.endpoint),
    c
      .prepare(
        `INSERT INTO push_subscriptions (endpoint, p256dh, auth, created_at, updated_at)
         SELECT ?1, ?2, ?3, ?4, ?4
         WHERE EXISTS (SELECT 1 FROM push_subscriptions WHERE endpoint = ?1)
            OR (SELECT COUNT(*) FROM push_subscriptions) < ?5
         ON CONFLICT (endpoint) DO UPDATE SET p256dh = excluded.p256dh, auth = excluded.auth, updated_at = excluded.updated_at
         RETURNING endpoint`,
      )
      .bind(subscription.endpoint, subscription.p256dh, subscription.auth, now, PUSH_SUBSCRIPTIONS_MAX),
  ]);
  if (saved.results.length === 0) return "full";
  return Number(existed.results[0].existed) === 1 ? "updated" : "created";
}

export async function deleteSubscription(endpoint: string): Promise<boolean> {
  const result = await d1().prepare("DELETE FROM push_subscriptions WHERE endpoint = ?1").bind(endpoint).run();
  return result.meta.changes > 0;
}

export async function listSubscriptions(): Promise<Subscription[]> {
  const { results } = await d1()
    .prepare("SELECT endpoint, p256dh, auth FROM push_subscriptions ORDER BY created_at, endpoint LIMIT ?1")
    .bind(PUSH_SUBSCRIPTIONS_MAX)
    .all<Subscription>();
  return results;
}

async function removeSubscriptions(endpoints: string[]): Promise<void> {
  await d1()
    .prepare("DELETE FROM push_subscriptions WHERE endpoint IN (SELECT value FROM json_each(?1))")
    .bind(JSON.stringify(endpoints))
    .run();
}

async function deliver(subscription: Subscription, notice: Notice, config: PushConfig, fetcher: PushFetch): Promise<Outcome> {
  let payload: Awaited<ReturnType<typeof buildPushPayload>>;
  try {
    payload = await buildPushPayload(
      { data: JSON.stringify(notice), options: { ttl: PUSH_TTL_SECONDS, urgency: "normal" } },
      { endpoint: subscription.endpoint, expirationTime: null, keys: { p256dh: subscription.p256dh, auth: subscription.auth } },
      { subject: config.subject, publicKey: config.publicKey, privateKey: config.privateKey },
    );
  } catch {
    return "payload_error";
  }
  const headers: Record<string, string> = { ...payload.headers };
  if (config.receiver) headers["x-push-endpoint"] = subscription.endpoint;
  try {
    const response = await fetcher(config.receiver ?? subscription.endpoint, {
      method: "POST",
      headers,
      body: payload.body,
      signal: AbortSignal.timeout(PUSH_TIMEOUT_MS),
    });
    return response.status;
  } catch {
    return "fetch_error";
  }
}

export async function sendNotice(notice: Notice, config: PushConfig, fetcher: PushFetch = fetch): Promise<PushReport> {
  const subscriptions = await listSubscriptions();
  const queue = [...subscriptions];
  const gone: string[] = [];
  const outcomes: Record<string, number> = {};
  let sent = 0;
  let failed = 0;
  const worker = async () => {
    for (let next = queue.shift(); next; next = queue.shift()) {
      const outcome = await deliver(next, notice, config, fetcher);
      outcomes[outcome] = (outcomes[outcome] ?? 0) + 1;
      if (typeof outcome === "number" && outcome >= 200 && outcome < 300) sent++;
      else if (outcome === 404 || outcome === 410) gone.push(next.endpoint);
      else failed++;
    }
  };
  await Promise.all(Array.from({ length: Math.min(PUSH_CONCURRENCY, subscriptions.length) }, worker));
  if (gone.length > 0) await removeSubscriptions(gone);
  const report = { attempted: subscriptions.length, sent, removed: gone.length, failed, outcomes };
  console.log(JSON.stringify({ push: { tag: notice.tag, ...report } }));
  return report;
}

export function notifyIfNew(issue: Issue, created: boolean, now: Date, config: PushConfig | undefined, fetcher: PushFetch = fetch): boolean {
  if (!config || !shouldNotify(created, issue.sent_at, now)) return false;
  waitUntil(
    sendNotice(noticeFor(issue), config, fetcher).catch((error: unknown) => {
      console.error(JSON.stringify({ push: { tag: `issue-${issue.id}`, error: String(error) } }));
    }),
  );
  return true;
}
