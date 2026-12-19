import { waitUntil } from "void";
import type { Issue } from "./issue";
import { d1 } from "./store";

export const OG_TIMEOUT_MS = 4000;
export const OG_MAX_BYTES = 1024 * 1024;
export const OG_MAX_REDIRECTS = 3;
export const OG_IMAGE_URL_MAX_LENGTH = 2000;
export const OG_SOURCES_PER_TOPIC = 2;
export const OG_SOURCES_PER_ISSUE = 12;
export const OG_CONCURRENCY = 4;
export const OG_BACKFILL_SOURCES = 20;
export const OG_BACKFILL_ISSUES = 200;
export const OG_LOOKUP_MAX = 1000;
export const OG_LOOKUP_CHUNK = 100;

export type SourceFetch = (url: string, init: RequestInit) => Promise<Response>;
export type OgStatus = "ok" | "none" | "error";
export type OgResult = { status: "ok"; imageUrl: string } | { status: "none" } | { status: "error"; reason: string };
export type SourceImageReport = {
  processed: number;
  ok_count: number;
  none_count: number;
  error_count: number;
  error_reasons: Record<string, number>;
};
export type BackfillReport = SourceImageReport & { remaining: number };

const IMAGE_KEYS = ["og:image", "og:image:url", "og:image:secure_url", "twitter:image", "twitter:image:src"];
const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);
const HTML_TYPES = ["text/html", "application/xhtml+xml"];
const BLOCKED_HOST_SUFFIXES = [".localhost", ".local", ".internal"];
const IPV4 = /^\d{1,3}(\.\d{1,3}){3}$/;
const HEAD_END = /<\/head\s*>/i;
const LOOPBACK_HOSTS = ["127.0.0.1", "localhost", "[::1]"];
const REQUEST_HEADERS = {
  accept: "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
  "user-agent": "Mozilla/5.0 (compatible; og-image-fetcher/1.0)",
};
const ENTITIES: Record<string, string> = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" };

function publicHost(url: URL): boolean {
  const host = url.hostname.toLowerCase().replace(/\.$/, "");
  if (!host.includes(".") || host.startsWith("[") || IPV4.test(host)) return false;
  return !BLOCKED_HOST_SUFFIXES.some((suffix) => host.endsWith(suffix));
}

function fetchableUrl(raw: string, base?: URL): URL | undefined {
  let url: URL;
  try {
    url = new URL(raw, base);
  } catch {
    return undefined;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return undefined;
  if (url.username !== "" || url.password !== "") return undefined;
  return publicHost(url) ? url : undefined;
}

function decodeEntities(text: string): string {
  return text.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (match, name: string) => {
    if (name[0] === "#") {
      const code = name[1] === "x" || name[1] === "X" ? Number.parseInt(name.slice(2), 16) : Number(name.slice(1));
      return Number.isInteger(code) && code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : match;
    }
    return ENTITIES[name.toLowerCase()] ?? match;
  });
}

function imageUrl(raw: string, base: URL): string | undefined {
  const value = decodeEntities(raw).trim();
  if (value === "") return undefined;
  let url: URL;
  try {
    url = new URL(value, base);
  } catch {
    return undefined;
  }
  if (url.protocol !== "https:" || !publicHost(url)) return undefined;
  return url.href.length <= OG_IMAGE_URL_MAX_LENGTH ? url.href : undefined;
}

function isHtml(contentType: string | null): boolean {
  const type = contentType?.split(";")[0].trim().toLowerCase();
  return type !== undefined && HTML_TYPES.includes(type);
}

async function discard(response: Response): Promise<void> {
  await response.body?.cancel().catch(() => undefined);
}

function abortedBy(signal: AbortSignal): { promise: Promise<never>; release: () => void } {
  let release = () => {};
  const promise = new Promise<never>((_, reject) => {
    if (signal.aborted) return reject(signal.reason);
    const onAbort = () => reject(signal.reason);
    signal.addEventListener("abort", onAbort, { once: true });
    release = () => signal.removeEventListener("abort", onAbort);
  });
  promise.catch(() => undefined);
  return { promise, release };
}

async function readHead(response: Response, signal: AbortSignal): Promise<Uint8Array<ArrayBuffer>> {
  const reader = response.body?.getReader();
  if (!reader) return new Uint8Array();
  const chunks: Uint8Array[] = [];
  const decoder = new TextDecoder();
  const aborted = abortedBy(signal);
  let size = 0;
  let tail = "";
  try {
    while (size < OG_MAX_BYTES) {
      const { done, value } = await Promise.race([reader.read(), aborted.promise]);
      if (done) break;
      const chunk = value.subarray(0, OG_MAX_BYTES - size);
      chunks.push(chunk);
      size += chunk.byteLength;
      const text = tail + decoder.decode(chunk, { stream: true });
      if (HEAD_END.test(text)) break;
      tail = text.slice(-16);
    }
  } finally {
    aborted.release();
    reader.cancel().catch(() => undefined);
  }
  const head = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    head.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return head;
}

async function findImage(head: Uint8Array<ArrayBuffer>, base: URL): Promise<string | undefined> {
  const found: { key: string; content: string }[] = [];
  const rewriter = new HTMLRewriter().on("meta", {
    element(element) {
      const content = element.getAttribute("content");
      if (!content) return;
      for (const attribute of ["property", "name"]) {
        const key = element.getAttribute(attribute)?.trim().toLowerCase();
        if (key && IMAGE_KEYS.includes(key)) {
          found.push({ key, content });
          return;
        }
      }
    },
  });
  await rewriter.transform(new Response(head)).arrayBuffer();
  for (const key of IMAGE_KEYS) {
    for (const candidate of found) {
      if (candidate.key !== key) continue;
      const url = imageUrl(candidate.content, base);
      if (url) return url;
    }
  }
  return undefined;
}

function failed(reason: string): OgResult {
  return { status: "error", reason };
}

export async function fetchOgImage(url: string, fetcher: SourceFetch = fetch, timeoutMs = OG_TIMEOUT_MS): Promise<OgResult> {
  const first = fetchableUrl(url);
  if (!first) return failed("blocked_url");
  let target: URL = first;
  const signal = AbortSignal.timeout(timeoutMs);
  try {
    for (let hop = 0; hop <= OG_MAX_REDIRECTS; hop++) {
      const response = await fetcher(target.href, { method: "GET", redirect: "manual", signal, headers: REQUEST_HEADERS });
      if (REDIRECT_STATUSES.has(response.status)) {
        await discard(response);
        const location = response.headers.get("location");
        const next: URL | undefined = location === null ? undefined : fetchableUrl(location, target);
        if (!next) return failed(location === null ? "redirect_without_location" : "blocked_redirect");
        target = next;
        continue;
      }
      if (!response.ok) {
        await discard(response);
        return failed(`http_${response.status}`);
      }
      if (!isHtml(response.headers.get("content-type"))) {
        await discard(response);
        return { status: "none" };
      }
      const image = await findImage(await readHead(response, signal), target);
      return image ? { status: "ok", imageUrl: image } : { status: "none" };
    }
    return failed("too_many_redirects");
  } catch {
    return failed(signal.aborted ? "timeout" : "fetch_error");
  }
}

function loopbackOrigin(raw: string | undefined): string | undefined {
  if (!raw) return undefined;
  try {
    const url = new URL(raw);
    return url.protocol === "http:" && LOOPBACK_HOSTS.includes(url.hostname) ? url.origin : undefined;
  } catch {
    return undefined;
  }
}

export function sourceFetcher(testOrigin: string | undefined, fetcher: SourceFetch = fetch): SourceFetch {
  const origin = loopbackOrigin(testOrigin);
  if (!origin) return fetcher;
  return (url, init) => {
    const target = new URL("/", origin);
    target.searchParams.set("url", url);
    const headers = new Headers(init.headers);
    headers.set("x-source-url", url);
    return fetcher(target.href, { ...init, headers });
  };
}

type TopicSources = string[];

async function runTopics(topics: TopicSources[], known: Map<string, OgStatus>, limit: number, fetcher: SourceFetch): Promise<Map<string, OgResult>> {
  const pending = new Map<string, Promise<OgResult>>();
  const queue = topics.filter((sources) => !sources.some((url) => known.get(url) === "ok"));
  const worker = async () => {
    for (let sources = queue.shift(); sources; sources = queue.shift()) {
      for (const url of sources) {
        if (known.has(url)) continue;
        let result = pending.get(url);
        if (!result) {
          if (pending.size >= limit) return;
          result = fetchOgImage(url, fetcher);
          pending.set(url, result);
        }
        if ((await result).status === "ok") break;
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(OG_CONCURRENCY, queue.length) }, worker));
  const settled = await Promise.all([...pending].map(async ([url, result]) => [url, await result] as const));
  return new Map(settled);
}

function upsertStatement(results: Map<string, OgResult>, now: string): D1PreparedStatement {
  const values = [...results].map(([url, result]) => [url, result.status === "ok" ? result.imageUrl : null, result.status]);
  return d1()
    .prepare(
      `INSERT INTO source_images (url, image_url, status, attempts, checked_at)
       SELECT json_extract(value, '$[0]'), json_extract(value, '$[1]'), json_extract(value, '$[2]'), 1, ?2 FROM json_each(?1) WHERE true
       ON CONFLICT (url) DO UPDATE SET image_url = excluded.image_url, status = excluded.status,
         attempts = source_images.attempts + 1, checked_at = excluded.checked_at`,
    )
    .bind(JSON.stringify(values), now);
}

function reportOf(results: Map<string, OgResult>): SourceImageReport {
  const values = [...results.values()];
  const errorReasons: Record<string, number> = {};
  for (const result of values) if (result.status === "error") errorReasons[result.reason] = (errorReasons[result.reason] ?? 0) + 1;
  return {
    processed: values.length,
    ok_count: values.filter((result) => result.status === "ok").length,
    none_count: values.filter((result) => result.status === "none").length,
    error_count: values.filter((result) => result.status === "error").length,
    error_reasons: errorReasons,
  };
}

export async function saveSourceImages(issue: Issue, fetcher: SourceFetch = fetch): Promise<SourceImageReport> {
  const topics = issue.topics.map((topic) => topic.sources.slice(0, OG_SOURCES_PER_TOPIC)).filter((sources) => sources.length > 0);
  const urls = [...new Set(topics.flat())];
  if (urls.length === 0) return reportOf(new Map());
  const { results: rows } = await d1()
    .prepare("SELECT url, status FROM source_images WHERE url IN (SELECT value FROM json_each(?1)) LIMIT ?2")
    .bind(JSON.stringify(urls), urls.length)
    .all<{ url: string; status: OgStatus }>();
  const known = new Map(rows.map((row) => [row.url, row.status]));
  const results = await runTopics(topics, known, OG_SOURCES_PER_ISSUE, fetcher);
  if (results.size > 0) await upsertStatement(results, new Date().toISOString()).run();
  return reportOf(results);
}

export function queueSourceImages(issue: Issue, fetcher: SourceFetch): boolean {
  if (!issue.topics.some((topic) => topic.sources.length > 0)) return false;
  waitUntil(
    saveSourceImages(issue, fetcher).then(
      (report) => console.log(JSON.stringify({ sourceImages: { issue: issue.id, ...report } })),
      (error: unknown) => console.error(JSON.stringify({ sourceImages: { issue: issue.id, error: String(error) } })),
    ),
  );
  return true;
}

const OPEN_SOURCES = `
  WITH recent AS MATERIALIZED (SELECT id, body FROM issues ORDER BY id DESC LIMIT ?1),
  listed AS MATERIALIZED (
    SELECT r.id AS issue_id, t.key AS topic, s.key AS pos, s.value AS url, si.status AS status
    FROM recent r, json_each(r.body, '$.topics') t, json_each(t.value, '$.sources') s
    LEFT JOIN source_images si ON si.url = s.value
    WHERE s.key < ?2
  ),
  open AS MATERIALIZED (
    SELECT issue_id, topic FROM listed GROUP BY issue_id, topic
    HAVING SUM(CASE WHEN status = 'ok' THEN 1 ELSE 0 END) = 0 AND SUM(CASE WHEN status IS NULL THEN 1 ELSE 0 END) > 0
  )`;

type OpenRow = { issue_id: string; topic: number; pos: number; url: string; status: OgStatus | null };

export async function backfillSourceImages(fetcher: SourceFetch = fetch, limit = OG_BACKFILL_SOURCES): Promise<BackfillReport> {
  const c = d1();
  const { results: rows } = await c
    .prepare(
      `${OPEN_SOURCES}
       SELECT l.issue_id, l.topic, l.pos, l.url, l.status FROM listed l JOIN open o ON o.issue_id = l.issue_id AND o.topic = l.topic
       ORDER BY l.issue_id DESC, l.topic, l.pos LIMIT ?3`,
    )
    .bind(OG_BACKFILL_ISSUES, OG_SOURCES_PER_TOPIC, limit * OG_SOURCES_PER_TOPIC)
    .all<OpenRow>();
  const topics = new Map<string, TopicSources>();
  const known = new Map<string, OgStatus>();
  for (const row of rows) {
    const key = `${row.issue_id}#${row.topic}`;
    topics.set(key, [...(topics.get(key) ?? []), row.url]);
    if (row.status !== null) known.set(row.url, row.status);
  }
  const results = await runTopics([...topics.values()], known, limit, fetcher);
  const [, counted] = await c.batch<{ remaining: number }>([
    upsertStatement(results, new Date().toISOString()),
    c
      .prepare(
        `${OPEN_SOURCES}
         SELECT COUNT(DISTINCT l.url) AS remaining FROM listed l JOIN open o ON o.issue_id = l.issue_id AND o.topic = l.topic
         WHERE l.status IS NULL`,
      )
      .bind(OG_BACKFILL_ISSUES, OG_SOURCES_PER_TOPIC),
  ]);
  return { ...reportOf(results), remaining: Number(counted.results[0]?.remaining ?? 0) };
}

export async function imagesForSources(urls: string[]): Promise<Map<string, string>> {
  const unique = [...new Set(urls)].slice(0, OG_LOOKUP_MAX);
  if (unique.length === 0) return new Map();
  const c = d1();
  const chunks: string[][] = [];
  for (let i = 0; i < unique.length; i += OG_LOOKUP_CHUNK) chunks.push(unique.slice(i, i + OG_LOOKUP_CHUNK));
  const results = await c.batch<{ url: string; image_url: string | null; status: OgStatus }>(
    chunks.map((chunk) =>
      c
        .prepare("SELECT url, image_url, status FROM source_images WHERE url IN (SELECT value FROM json_each(?1)) LIMIT ?2")
        .bind(JSON.stringify(chunk), chunk.length),
    ),
  );
  const rows = results.flatMap((result) => result.results);
  return new Map(rows.flatMap((row) => (row.status === "ok" && row.image_url ? [[row.url, row.image_url] as const] : [])));
}
