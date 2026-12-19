import { afterAll, beforeAll, beforeEach, describe, expect, test } from "bun:test";
import { createTestEnv, type TestEnv } from "void/testing";
import type { Issue, Topic } from "../src/issue";
import {
  OG_BACKFILL_SOURCES,
  OG_ERROR_ATTEMPTS,
  OG_ERROR_RETRY_AFTER_MS,
  OG_CONCURRENCY,
  OG_IMAGE_URL_MAX_LENGTH,
  OG_MAX_BYTES,
  OG_MAX_REDIRECTS,
  OG_SOURCES_PER_ISSUE,
  type SourceFetch,
  backfillSourceImages,
  fetchOgImage,
  saveSourceImages,
  sourceFetcher,
} from "../src/og-image";
import { upsertIssue } from "../src/store";
import { sampleIssue } from "./sample";

let t: TestEnv;
beforeAll(async () => {
  t = await createTestEnv();
});
beforeEach(() => t.reset());
afterAll(() => t.dispose());

type Page = Response | "hang" | (() => Response);
type Call = { url: string; init: RequestInit };

function site(pages: Record<string, Page>): { fetch: SourceFetch; calls: Call[]; inFlight: () => number; maxInFlight: () => number } {
  const calls: Call[] = [];
  let current = 0;
  let peak = 0;
  const fetch: SourceFetch = async (url, init) => {
    calls.push({ url, init });
    current++;
    peak = Math.max(peak, current);
    try {
      await new Promise((resolve) => setTimeout(resolve, 5));
      const page = pages[url];
      if (page === "hang") {
        return await new Promise<Response>((_, reject) => {
          init.signal?.addEventListener("abort", () => reject(init.signal?.reason));
        });
      }
      if (page === undefined) return new Response("not found", { status: 404, headers: { "content-type": "text/html" } });
      return typeof page === "function" ? page() : page.clone();
    } finally {
      current--;
    }
  };
  return { fetch, calls, inFlight: () => current, maxInFlight: () => peak };
}

function html(head: string, init: ResponseInit = {}): Response {
  return new Response(`<!doctype html><html><head>${head}</head><body><p>本文</p></body></html>`, {
    ...init,
    headers: { "content-type": "text/html; charset=utf-8", ...(init.headers as Record<string, string> | undefined) },
  });
}

function og(image: string): Response {
  return html(`<title>t</title><meta property="og:image" content="${image}">`);
}

function redirect(location: string, status = 301): Response {
  return new Response(null, { status, headers: { location } });
}

const IMG = "https://img.example/a.png";

describe("ソースのページから og:image を読む", () => {
  test("og:image の URL を返し、リダイレクトを自分で数え、html を求める", async () => {
    const { fetch, calls } = site({ "https://site.example/post": og(IMG) });
    expect(await fetchOgImage("https://site.example/post", fetch)).toEqual({ status: "ok", imageUrl: IMG });
    expect(calls).toHaveLength(1);
    expect(calls[0].init.redirect).toBe("manual");
    expect(calls[0].init.signal).toBeInstanceOf(AbortSignal);
    const headers = new Headers(calls[0].init.headers);
    expect(headers.get("accept")).toContain("text/html");
    expect(headers.get("user-agent")).toBeTruthy();
  });

  test("相対 URL は最後に着いたページの URL を基準にして絶対 URL にする", async () => {
    const { fetch } = site({
      "https://site.example/a": redirect("/blog/post"),
      "https://site.example/blog/post": og("../img/cover.png"),
      "https://other.example/x": og("//cdn.example/c.png"),
    });
    expect(await fetchOgImage("https://site.example/a", fetch)).toEqual({ status: "ok", imageUrl: "https://site.example/img/cover.png" });
    expect(await fetchOgImage("https://other.example/x", fetch)).toEqual({ status: "ok", imageUrl: "https://cdn.example/c.png" });
  });

  test("属性値の文字参照を戻す", async () => {
    const { fetch } = site({ "https://site.example/p": og("https://img.example/a.png?w=1200&amp;h=630&#x26;fit=crop") });
    expect(await fetchOgImage("https://site.example/p", fetch)).toEqual({
      status: "ok",
      imageUrl: "https://img.example/a.png?w=1200&h=630&fit=crop",
    });
  });

  test("og:image が無ければ og:image:secure_url、次に twitter:image を使う", async () => {
    const { fetch } = site({
      "https://site.example/secure": html(`<meta property="og:image:secure_url" content="https://img.example/s.png">`),
      "https://site.example/twitter": html(`<meta name="twitter:image" content="https://img.example/t.png">`),
      "https://site.example/both": html(
        `<meta name="twitter:image" content="https://img.example/t.png"><meta property="og:image" content="https://img.example/o.png">`,
      ),
    });
    expect(await fetchOgImage("https://site.example/secure", fetch)).toEqual({ status: "ok", imageUrl: "https://img.example/s.png" });
    expect(await fetchOgImage("https://site.example/twitter", fetch)).toEqual({ status: "ok", imageUrl: "https://img.example/t.png" });
    expect(await fetchOgImage("https://site.example/both", fetch)).toEqual({ status: "ok", imageUrl: "https://img.example/o.png" });
  });

  test("http の画像は捨て、https の候補があればそちらに落ちる", async () => {
    const { fetch } = site({
      "https://site.example/http": og("http://img.example/a.png"),
      "https://site.example/fallback": html(
        `<meta property="og:image" content="http://img.example/a.png"><meta property="og:image:secure_url" content="https://img.example/a.png">`,
      ),
      "https://site.example/data": og("data:image/png;base64,AAAA"),
    });
    expect(await fetchOgImage("https://site.example/http", fetch)).toEqual({ status: "none" });
    expect(await fetchOgImage("https://site.example/fallback", fetch)).toEqual({ status: "ok", imageUrl: "https://img.example/a.png" });
    expect(await fetchOgImage("https://site.example/data", fetch)).toEqual({ status: "none" });
  });

  test(`${OG_IMAGE_URL_MAX_LENGTH} 字を超える画像の URL は捨てる`, async () => {
    const long = `https://img.example/${"a".repeat(OG_IMAGE_URL_MAX_LENGTH)}.png`;
    const { fetch } = site({ "https://site.example/long": og(long) });
    expect(await fetchOgImage("https://site.example/long", fetch)).toEqual({ status: "none" });
  });

  test("og:image の無いページと、html でないページは none", async () => {
    const pdf = new Response("%PDF-1.7", { headers: { "content-type": "application/pdf" } });
    const { fetch } = site({
      "https://site.example/plain": html("<title>画像なし</title>"),
      "https://site.example/doc.pdf": pdf,
      "https://site.example/json": new Response("{}", { headers: { "content-type": "application/json" } }),
    });
    expect(await fetchOgImage("https://site.example/plain", fetch)).toEqual({ status: "none" });
    expect(await fetchOgImage("https://site.example/doc.pdf", fetch)).toEqual({ status: "none" });
    expect(await fetchOgImage("https://site.example/json", fetch)).toEqual({ status: "none" });
  });

  test("2xx でない応答は error", async () => {
    const { fetch } = site({
      "https://site.example/forbidden": html("", { status: 403 }),
      "https://site.example/broken": html("", { status: 500 }),
    });
    expect((await fetchOgImage("https://site.example/forbidden", fetch)).status).toBe("error");
    expect((await fetchOgImage("https://site.example/broken", fetch)).status).toBe("error");
    expect((await fetchOgImage("https://site.example/missing", fetch)).status).toBe("error");
  });

  test("応答が来なければ時間切れで error にする", async () => {
    const { fetch } = site({ "https://site.example/slow": "hang" });
    const started = Date.now();
    expect(await fetchOgImage("https://site.example/slow", fetch, 50)).toEqual({ status: "error", reason: "timeout" });
    expect(Date.now() - started).toBeLessThan(1000);
  });

  test("本文が終わらなければ時間切れで error にする", async () => {
    const encoder = new TextEncoder();
    const trickle = () =>
      new Response(
        new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(encoder.encode("<html><head><title>"));
          },
        }),
        { headers: { "content-type": "text/html" } },
      );
    const { fetch } = site({ "https://site.example/trickle": trickle });
    const started = Date.now();
    expect(await fetchOgImage("https://site.example/trickle", fetch, 50)).toEqual({ status: "error", reason: "timeout" });
    expect(Date.now() - started).toBeLessThan(1000);
  });

  test(`大きすぎるページは ${OG_MAX_BYTES} バイトで読むのをやめる`, async () => {
    const encoder = new TextEncoder();
    const chunk = encoder.encode(`<meta name="filler" content="${"x".repeat(16 * 1024)}">`);
    let pulled = 0;
    const endless = (head: string) => () => {
      pulled = 0;
      return new Response(
        new ReadableStream<Uint8Array>({
          pull(controller) {
            const bytes = pulled === 0 ? encoder.encode(`<html><head>${head}`) : chunk;
            pulled += bytes.byteLength;
            controller.enqueue(bytes);
          },
        }),
        { headers: { "content-type": "text/html" } },
      );
    };
    const { fetch } = site({
      "https://site.example/early": endless(`<meta property="og:image" content="${IMG}">`),
      "https://site.example/late": endless(""),
    });
    expect(await fetchOgImage("https://site.example/early", fetch)).toEqual({ status: "ok", imageUrl: IMG });
    expect(pulled).toBeLessThanOrEqual(OG_MAX_BYTES + 2 * chunk.byteLength);
    expect(await fetchOgImage("https://site.example/late", fetch)).toEqual({ status: "none" });
    expect(pulled).toBeGreaterThanOrEqual(OG_MAX_BYTES);
    expect(pulled).toBeLessThanOrEqual(OG_MAX_BYTES + 2 * chunk.byteLength);
  });

  test("head を読み終えたら本文を読まない", async () => {
    const encoder = new TextEncoder();
    let pulled = 0;
    const page = () => {
      pulled = 0;
      return new Response(
        new ReadableStream<Uint8Array>({
          pull(controller) {
            const text = pulled === 0 ? `<html><head><meta property="og:image" content="${IMG}"></head><body>` : `<p>${"本文".repeat(4096)}</p>`;
            const bytes = encoder.encode(text);
            pulled += bytes.byteLength;
            controller.enqueue(bytes);
          },
        }),
        { headers: { "content-type": "text/html" } },
      );
    };
    const { fetch } = site({ "https://site.example/head": page });
    expect(await fetchOgImage("https://site.example/head", fetch)).toEqual({ status: "ok", imageUrl: IMG });
    expect(pulled).toBeLessThan(64 * 1024);
  });

  test(`リダイレクトは ${OG_MAX_REDIRECTS} 回までたどる`, async () => {
    const chain = (n: number) =>
      Object.fromEntries([
        ...Array.from({ length: n }, (_, i) => [`https://site.example/${n}/${i}`, redirect(`/${n}/${i + 1}`, i % 2 ? 302 : 308)]),
        [`https://site.example/${n}/${n}`, og(IMG)],
      ]);
    const ok = site(chain(OG_MAX_REDIRECTS));
    expect(await fetchOgImage(`https://site.example/${OG_MAX_REDIRECTS}/0`, ok.fetch)).toEqual({ status: "ok", imageUrl: IMG });
    expect(ok.calls).toHaveLength(OG_MAX_REDIRECTS + 1);
    const over = site(chain(OG_MAX_REDIRECTS + 1));
    expect((await fetchOgImage(`https://site.example/${OG_MAX_REDIRECTS + 1}/0`, over.fetch)).status).toBe("error");
    expect(over.calls).toHaveLength(OG_MAX_REDIRECTS + 1);
  });

  test("断る URL には取りに行かない。リダイレクトの先も同じに見る", async () => {
    const { fetch, calls } = site({
      "https://site.example/to-local": redirect("http://127.0.0.1/admin"),
      "https://site.example/to-ftp": redirect("ftp://site.example/file"),
    });
    for (const url of [
      "ftp://site.example/file",
      "file:///etc/passwd",
      "http://127.0.0.1/",
      "http://2130706433/",
      "http://0x7f.0.0.1/",
      "http://10.0.0.1/",
      "http://[::1]/",
      "https://[2001:db8::1]/",
      "http://localhost:3000/",
      "http://app.localhost/",
      "http://printer.local/",
      "http://metadata.internal/",
      "http://intranet/",
      "https://user:pass@site.example/",
      "not a url",
    ]) {
      expect((await fetchOgImage(url, fetch)).status).toBe("error");
    }
    expect(calls).toHaveLength(0);
    expect((await fetchOgImage("https://site.example/to-local", fetch)).status).toBe("error");
    expect((await fetchOgImage("https://site.example/to-ftp", fetch)).status).toBe("error");
    expect(calls.map((c) => c.url)).toEqual(["https://site.example/to-local", "https://site.example/to-ftp"]);
  });

  test("画像の URL が IP の直書きや localhost なら捨てる", async () => {
    const { fetch } = site({
      "https://site.example/ip": og("https://192.168.0.1/a.png"),
      "https://site.example/local": og("https://localhost/a.png"),
    });
    expect(await fetchOgImage("https://site.example/ip", fetch)).toEqual({ status: "none" });
    expect(await fetchOgImage("https://site.example/local", fetch)).toEqual({ status: "none" });
  });
});

describe("手元の検証で取りに行く先を差し替える", () => {
  test("loopback の http の URL なら、全部そこへ送り、元の URL をクエリと header で渡す", async () => {
    const calls: Call[] = [];
    const inner: SourceFetch = async (url, init) => {
      calls.push({ url, init });
      return og(IMG);
    };
    for (const origin of ["http://127.0.0.1:8787", "http://localhost:8787/", "http://[::1]:8787"]) {
      calls.length = 0;
      const fetcher = sourceFetcher(origin, inner);
      expect(await fetchOgImage("https://site.example/a?b=1", fetcher)).toEqual({ status: "ok", imageUrl: IMG });
      const target = new URL(calls[0].url);
      expect(target.origin).toBe(new URL(origin).origin);
      expect(target.searchParams.get("url")).toBe("https://site.example/a?b=1");
      expect(new Headers(calls[0].init.headers).get("x-source-url")).toBe("https://site.example/a?b=1");
    }
  });

  test("ほかの値は無視して、そのまま取りに行く", async () => {
    const calls: string[] = [];
    const inner: SourceFetch = async (url) => {
      calls.push(url);
      return og(IMG);
    };
    for (const origin of [undefined, "", "https://example.com", "http://10.0.0.1:8787", "http://127.0.0.1.example.com/", "nope"]) {
      calls.length = 0;
      await fetchOgImage("https://site.example/a", sourceFetcher(origin, inner));
      expect(calls).toEqual(["https://site.example/a"]);
    }
  });
});

function topic(sources: string[], title = "トピック"): Topic {
  return { ...sampleIssue().topics[0], title, sources };
}

function issueWith(topics: Topic[], id = "2026-12-19-1001"): Issue {
  const [day, hhmm] = [id.slice(0, 10), id.slice(11)];
  const sentAt = `${day}T${hhmm.slice(0, 2)}:${hhmm.slice(2)}:00+09:00`;
  return sampleIssue({ id, sent_at: sentAt, topics });
}

async function rows(): Promise<{ url: string; image_url: string | null; status: string; attempts: number }[]> {
  const { results } = await (t.env.DB as D1Database)
    .prepare("SELECT url, image_url, status, attempts FROM source_images ORDER BY url")
    .all<{ url: string; image_url: string | null; status: string; attempts: number }>();
  return results;
}

describe("号のソースの画像を取って置く", () => {
  test("トピックごとに前から試し、画像が取れたら次のトピックへ進む。1トピックで試すのは2件まで", async () => {
    const s = (path: string) => `https://site.example/${path}`;
    const { fetch, calls } = site({
      [s("a")]: og("https://img.example/a.png"),
      [s("b")]: og("https://img.example/b.png"),
      [s("c")]: html("<title>なし</title>"),
      [s("d")]: og("https://img.example/d.png"),
      [s("e")]: html("", { status: 403 }),
      [s("f")]: html("", { status: 500 }),
      [s("g")]: og("https://img.example/g.png"),
    });
    const issue = issueWith([topic([s("a"), s("b")]), topic([s("c"), s("d")]), topic([s("e"), s("f"), s("g")]), topic([])]);
    const report = await t.run(() => saveSourceImages(issue, fetch));
    expect(report).toEqual({ processed: 5, ok_count: 2, none_count: 1, error_count: 2, error_reasons: { http_403: 1, http_500: 1 } });
    expect(calls.map((c) => c.url).sort()).toEqual([s("a"), s("c"), s("d"), s("e"), s("f")]);
    expect(await rows()).toEqual([
      { url: s("a"), image_url: "https://img.example/a.png", status: "ok", attempts: 1 },
      { url: s("c"), image_url: null, status: "none", attempts: 1 },
      { url: s("d"), image_url: "https://img.example/d.png", status: "ok", attempts: 1 },
      { url: s("e"), image_url: null, status: "error", attempts: 1 },
      { url: s("f"), image_url: null, status: "error", attempts: 1 },
    ]);
  });

  test("source_images に行のあるソースは取り直さない", async () => {
    const s = (path: string) => `https://site.example/${path}`;
    const pages = { [s("a")]: html("<title>なし</title>"), [s("b")]: og(IMG), [s("c")]: html("", { status: 500 }) };
    const first = site(pages);
    const issue = issueWith([topic([s("a"), s("b")]), topic([s("c")])]);
    await t.run(() => saveSourceImages(issue, first.fetch));
    expect(first.calls).toHaveLength(3);
    const again = site(pages);
    expect(await t.run(() => saveSourceImages(issue, again.fetch))).toEqual({ processed: 0, ok_count: 0, none_count: 0, error_count: 0, error_reasons: {} });
    const later = issueWith([topic([s("c"), s("b")]), topic([s("b"), s("new")])], "2026-12-19-2001");
    expect(await t.run(() => saveSourceImages(later, again.fetch))).toEqual({ processed: 0, ok_count: 0, none_count: 0, error_count: 0, error_reasons: {} });
    expect(again.calls).toHaveLength(0);
    expect((await rows()).map((r) => r.attempts)).toEqual([1, 1, 1]);
  });

  test("同じ URL が2つのトピックにあっても1回だけ取りに行く", async () => {
    const { fetch, calls } = site({ "https://site.example/shared": og(IMG) });
    const issue = issueWith([topic(["https://site.example/shared"]), topic(["https://site.example/shared"])]);
    expect(await t.run(() => saveSourceImages(issue, fetch))).toEqual({ processed: 1, ok_count: 1, none_count: 0, error_count: 0, error_reasons: {} });
    expect(calls).toHaveLength(1);
  });

  test(`1つの号で試すのは ${OG_SOURCES_PER_ISSUE} 件まで、同時には ${OG_CONCURRENCY} 件まで`, async () => {
    const urls = Array.from({ length: 30 }, (_, i) => `https://site${i}.example/p`);
    const { fetch, calls, maxInFlight } = site(Object.fromEntries(urls.map((url) => [url, html("<title>なし</title>")])));
    const issue = issueWith(urls.map((url) => topic([url])));
    const report = await t.run(() => saveSourceImages(issue, fetch));
    expect(report.processed).toBe(OG_SOURCES_PER_ISSUE);
    expect(calls.map((c) => c.url)).toEqual(urls.slice(0, OG_SOURCES_PER_ISSUE));
    expect(maxInFlight()).toBeLessThanOrEqual(OG_CONCURRENCY);
    expect(maxInFlight()).toBeGreaterThan(1);
    expect(await rows()).toHaveLength(OG_SOURCES_PER_ISSUE);
  });

  test("断る URL は取りに行かずに error として置く", async () => {
    const { fetch, calls } = site({ "https://site.example/b": og(IMG) });
    const issue = issueWith([topic(["http://127.0.0.1/a", "https://site.example/b"])]);
    expect(await t.run(() => saveSourceImages(issue, fetch))).toEqual({ processed: 2, ok_count: 1, none_count: 0, error_count: 1, error_reasons: { blocked_url: 1 } });
    expect(calls.map((c) => c.url)).toEqual(["https://site.example/b"]);
  });
});

describe("埋め戻し", () => {
  test("行の無いソースを新しい号から順に決まった件数だけ取り、残りの件数を返す", async () => {
    const pages: Record<string, Page> = {};
    const issues = ["2026-12-17-1001", "2026-12-18-1001", "2026-12-19-1001"].map((id, n) => {
      const topics = Array.from({ length: 10 }, (_, i) => {
        const first = `https://n${n}.example/t${i}/first`;
        const second = `https://n${n}.example/t${i}/second`;
        pages[first] = i % 2 ? og(`https://img.example/${n}-${i}.png`) : html("<title>なし</title>");
        pages[second] = og(`https://img.example/${n}-${i}-2.png`);
        return topic([first, second, `https://n${n}.example/t${i}/third`]);
      });
      return issueWith(topics, id);
    });
    for (const issue of issues) await t.run(() => upsertIssue(issue));
    const { fetch, calls } = site(pages);

    const first = await t.run(() => backfillSourceImages(fetch, 6));
    expect(first.processed).toBe(6);
    expect(calls.every((c) => c.url.startsWith("https://n2.example/"))).toBe(true);
    expect(first.remaining).toBeGreaterThan(0);

    let last = first;
    for (let i = 0; i < 20 && last.remaining > 0; i++) last = await t.run(() => backfillSourceImages(fetch, 6));
    expect(last.remaining).toBe(0);
    const fetched = calls.map((c) => c.url);
    expect(new Set(fetched).size).toBe(fetched.length);
    expect(fetched.filter((url) => url.endsWith("/third"))).toEqual([]);
    expect(fetched.filter((url) => url.endsWith("/second"))).toHaveLength(15);
    expect(fetched).toHaveLength(45);

    const done = await t.run(() => backfillSourceImages(fetch));
    expect(done).toEqual({ processed: 0, ok_count: 0, none_count: 0, error_count: 0, error_reasons: {}, remaining: 0 });
    expect(calls).toHaveLength(45);
  });

  test(`error の行は、前の取得から1時間たっていれば、合わせて ${OG_ERROR_ATTEMPTS} 回まで取り直す`, async () => {
    const s = (path: string) => `https://retry.example/${path}`;
    await t.run(() => upsertIssue(issueWith([topic([s("old")]), topic([s("spent")]), topic([s("fresh")]), topic([s("none")])])));
    const start = new Date("2026-12-20T00:00:00Z");
    const at = (ms: number) => new Date(start.getTime() + ms).toISOString();
    const rows = [
      [s("old"), "error", 1, at(-OG_ERROR_RETRY_AFTER_MS - 1)],
      [s("spent"), "error", OG_ERROR_ATTEMPTS, at(-OG_ERROR_RETRY_AFTER_MS - 1)],
      [s("fresh"), "error", 1, at(-60_000)],
      [s("none"), "none", 1, at(-OG_ERROR_RETRY_AFTER_MS - 1)],
    ];
    await (t.env.DB as D1Database)
      .prepare(
        `INSERT INTO source_images (url, image_url, status, attempts, checked_at)
         SELECT json_extract(value, '$[0]'), NULL, json_extract(value, '$[1]'), json_extract(value, '$[2]'), json_extract(value, '$[3]') FROM json_each(?1)`,
      )
      .bind(JSON.stringify(rows))
      .run();
    const { fetch, calls } = site({ [s("old")]: html("", { status: 429 }) });

    const first = await t.run(() => backfillSourceImages(fetch, OG_BACKFILL_SOURCES, start));
    expect(calls.map((c) => c.url)).toEqual([s("old")]);
    expect(first).toMatchObject({ processed: 1, error_count: 1, remaining: 0 });
    expect(await t.run(() => backfillSourceImages(fetch, OG_BACKFILL_SOURCES, new Date(start.getTime() + 60_000)))).toMatchObject({ processed: 0 });

    const later = new Date(start.getTime() + OG_ERROR_RETRY_AFTER_MS + 1);
    const second = await t.run(() => backfillSourceImages(fetch, OG_BACKFILL_SOURCES, later));
    expect(second.processed).toBe(2);
    expect(calls.map((c) => c.url).sort()).toEqual([s("fresh"), s("old"), s("old")]);

    const after = new Date(later.getTime() + OG_ERROR_RETRY_AFTER_MS + 1);
    const third = await t.run(() => backfillSourceImages(fetch, OG_BACKFILL_SOURCES, after));
    expect(third).toMatchObject({ processed: 1, remaining: 0 });
    expect(calls.map((c) => c.url).filter((url) => url === s("old"))).toHaveLength(OG_ERROR_ATTEMPTS - 1);
    const { results } = await (t.env.DB as D1Database)
      .prepare("SELECT url, attempts FROM source_images ORDER BY url")
      .all<{ url: string; attempts: number }>();
    expect(Object.fromEntries(results.map((r) => [r.url, r.attempts]))).toEqual({
      [s("fresh")]: 3,
      [s("none")]: 1,
      [s("old")]: OG_ERROR_ATTEMPTS,
      [s("spent")]: OG_ERROR_ATTEMPTS,
    });
  });

  test(`1回の呼び出しで取るのは既定で ${OG_BACKFILL_SOURCES} 件まで`, async () => {
    const urls = Array.from({ length: 30 }, (_, i) => `https://site${i}.example/p`);
    await t.run(() => upsertIssue(issueWith(urls.map((url) => topic([url])))));
    const { fetch, calls } = site(Object.fromEntries(urls.map((url) => [url, og(IMG)])));
    const report = await t.run(() => backfillSourceImages(fetch));
    expect(report).toEqual({
      processed: OG_BACKFILL_SOURCES,
      ok_count: OG_BACKFILL_SOURCES,
      none_count: 0,
      error_count: 0,
      error_reasons: {},
      remaining: 30 - OG_BACKFILL_SOURCES,
    });
    expect(calls).toHaveLength(OG_BACKFILL_SOURCES);
  });
});
