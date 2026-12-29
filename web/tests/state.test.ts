import { afterAll, beforeAll, beforeEach, describe, expect, test } from "bun:test";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { convertV4MiniflareOptions, Miniflare } from "miniflare";
import { createTestEnv, type TestEnv } from "void/testing";
import type { z } from "zod";
import {
  ClassifiedBody,
  CollectsBody,
  deletePending,
  normalizeTime,
  nowIso,
  parseLookbackHours,
  parsePendingParams,
  parseSendId,
  parseState,
  patchSend,
  PendingBody,
  putPending,
  readSendInput,
  receiveCollects,
  SendPatchBody,
  SendsBody,
  type StateResult,
  startSend,
  writeClassified,
} from "../src/state";
import { requireStateDb } from "../src/state-http";
import config from "../void.config";

const NOW = "2026-12-20T01:00:03+00:00";
const FIXTURES = join(import.meta.dir, "fixtures", "state");

const MIGRATIONS = join(import.meta.dir, "..", "state-db", "migrations");
const STATE_TABLES = ["state_tweets", "state_collects", "state_sends", "state_pending"];

let t: TestEnv;
let miniflare: Miniflare;
let stateDb: D1Database;
beforeAll(async () => {
  t = await createTestEnv();
  miniflare = new Miniflare(convertV4MiniflareOptions({ modules: true, script: "export default {}", d1Databases: ["STATE_DB"] }));
  stateDb = (await miniflare.getD1Database("STATE_DB")) as unknown as D1Database;
  for (const file of readdirSync(MIGRATIONS).sort()) {
    const statements = readFileSync(join(MIGRATIONS, file), "utf8").split("--> statement-breakpoint");
    await stateDb.batch(statements.map((statement) => stateDb.prepare(statement.trim())));
  }
});
beforeEach(async () => {
  await t.reset();
  await stateDb.batch([...STATE_TABLES, "sqlite_sequence"].map((table) => stateDb.prepare(`DELETE FROM ${table}`)));
});
afterAll(async () => {
  await t.dispose();
  await miniflare.dispose();
});

function database(): D1Database {
  return stateDb;
}

function fixture(name: string): any {
  return JSON.parse(readFileSync(join(FIXTURES, `${name}.json`), "utf8"));
}

function valid<S extends z.ZodType>(schema: S, input: unknown): z.infer<S> {
  const result = parseState(schema, input);
  if (!result.ok) throw new Error(JSON.stringify(result.problems));
  return result.value;
}

function shift(iso: string, seconds: number): string {
  return new Date(Date.parse(iso) + seconds * 1000).toISOString().replace(/\.\d{3}Z$/, "+00:00");
}

async function rows<T = Record<string, unknown>>(query: string, ...params: unknown[]): Promise<T[]> {
  const { results } = await database().prepare(query).bind(...params).all();
  return results as T[];
}

function tweet(id: string, fetchedAt: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    author: "a",
    author_name: "A",
    text: `本文 ${id}`,
    quoted_text: null,
    lang: "ja",
    created_at: fetchedAt,
    likes: 1,
    retweets: 0,
    views: null,
    urls: [],
    fetched_at: fetchedAt,
    p_tech: null,
    p_worth: null,
    importance: null,
    classified_at: null,
    ...extra,
  };
}

function collect(localRunId: number, startedAt: string, extra: Record<string, unknown> = {}) {
  return {
    source: "mac-mini",
    local_run_id: localRunId,
    started_at: startedAt,
    finished_at: shift(startedAt, 30),
    status: "collected",
    fetched: 10,
    inserted: 1,
    classified: 0,
    errors: [],
    ...extra,
  };
}

async function seedTweets(items: { id: string; fetched_at: string; send_id?: number | null; classified_at?: string | null }[]) {
  await database().prepare(
    `INSERT INTO state_tweets (id, urls, fetched_at, send_id, classified_at, received_at)
     SELECT json_extract(value, '$.id'), '[]', json_extract(value, '$.fetched_at'), json_extract(value, '$.send_id'), json_extract(value, '$.classified_at'), ?2
     FROM json_each(?1)`,
  )
    .bind(JSON.stringify(items), NOW)
    .run();
}

async function seedSend(status: string, startedAt: string): Promise<number> {
  const { results } = await database().prepare("INSERT INTO state_sends (status, started_at) VALUES (?1, ?2) RETURNING id")
    .bind(status, startedAt)
    .all<{ id: number }>();
  return results[0].id;
}

async function receive(body: unknown, now = NOW) {
  return receiveCollects(database(), valid(CollectsBody, body), now);
}

async function sendInput(lookback = 36, now = NOW) {
  return readSendInput(database(), lookback, now);
}

async function start(body: unknown, now = NOW) {
  return startSend(database(), valid(SendsBody, body), now);
}

async function patch(id: number, body: unknown) {
  return patchSend(database(), id, valid(SendPatchBody, body));
}

describe("要求の例（tests/fixtures/state）", () => {
  test("どれも zod の検査を通る", () => {
    for (const name of ["c1-collects", "c1-collect-failed"]) expect(parseState(CollectsBody, fixture(name)).ok).toBe(true);
    for (const name of ["c3-start", "c3-baseline"]) expect(parseState(SendsBody, fixture(name)).ok).toBe(true);
    for (const name of ["c4-consume", "c4-finish", "c4-error-only"]) expect(parseState(SendPatchBody, fixture(name)).ok).toBe(true);
    expect(parseState(PendingBody, fixture("c5-mail")).ok).toBe(true);
    expect(parseState(ClassifiedBody, fixture("c6-classified")).ok).toBe(true);
  });

  test("C1 の例を入れて C2 で読むと、例と同じ形で返る", async () => {
    const body = fixture("c1-collects");
    expect(await receive(body)).toEqual({ status: 200, body: { ok: true, tweets_inserted: 2, collect_inserted: true } });
    const result = await sendInput();
    expect(result.status).toBe(200);
    expect(result.body).toEqual({
      ok: true,
      now: NOW,
      tweets: body.tweets.map((row: Record<string, unknown>) => ({ ...row, received_at: NOW })),
      collects: [body.collect],
      last_collected_at: "2026-12-20T00:50:27+00:00",
      last_send: null,
      previous_send_started_at: null,
      pending: [],
    });
  });

  test("取得に失敗した回の例は collect だけが入り、last_collected_at に数えない", async () => {
    expect(await receive(fixture("c1-collect-failed"))).toEqual({
      status: 200,
      body: { ok: true, tweets_inserted: 0, collect_inserted: true },
    });
    const result = await sendInput();
    expect(result.body.collects).toEqual([fixture("c1-collect-failed").collect]);
    expect(result.body.last_collected_at).toBeNull();
  });

  test("C3、C4、C5、C6 の例を順に通す", async () => {
    await receive(fixture("c1-collects"));
    const started = await start(fixture("c3-start"));
    expect(started).toEqual({ status: 201, body: { ok: true, send_id: 1, abandoned: [] } });
    expect(await writeClassified(database(), valid(ClassifiedBody, fixture("c6-classified")))).toEqual({
      status: 200,
      body: { ok: true, updated: 1 },
    });
    expect(await patch(1, fixture("c4-consume"))).toEqual({ status: 200, body: { ok: true, consumed: 2 } });
    expect(await patch(1, fixture("c4-finish"))).toEqual({ status: 200, body: { ok: true } });
    expect(await patch(1, fixture("c4-error-only"))).toEqual({ status: 200, body: { ok: true } });
    expect(await putPending(database(), "mail", "20261220-100105", valid(PendingBody, fixture("c5-mail")), NOW)).toEqual({
      status: 200,
      body: { ok: true },
    });
    const result = await sendInput();
    expect(result.body.tweets).toEqual([]);
    expect(result.body.last_send).toEqual({
      id: 1,
      status: "posted",
      started_at: "2026-12-20T01:00:02+00:00",
      finished_at: "2026-12-20T01:01:15+00:00",
    });
    expect(result.body.pending).toEqual([{ kind: "mail", key: "20261220-100105", body: fixture("c5-mail").body }]);
    const [send] = await rows("SELECT * FROM state_sends WHERE id = 1");
    expect(send).toMatchObject({
      passed: 70,
      trends: 8,
      discord_message_ids: '["1450000000000000000"]',
      error: "メール送信: メール送信 API が HTTP 500: down",
    });
  });
});

describe("時刻", () => {
  test("UTC の秒までの +00:00 にそろえる", () => {
    expect(normalizeTime("2026-12-20T00:50:16.000Z")).toBe("2026-12-20T00:50:16+00:00");
    expect(normalizeTime("2026-12-20T09:50:16+09:00")).toBe("2026-12-20T00:50:16+00:00");
    expect(normalizeTime("2026-12-20T00:50:16.987654+00:00")).toBe("2026-12-20T00:50:16+00:00");
    expect(normalizeTime("2026-12-19T19:50:16-05:00")).toBe("2026-12-20T00:50:16+00:00");
    expect(normalizeTime("2026-12-20T00:50:16z")).toBeUndefined();
    expect(normalizeTime("2026-12-20T00:50:16")).toBeUndefined();
    expect(normalizeTime("2026-02-30T00:00:00+00:00")).toBeUndefined();
    expect(normalizeTime("2026-12-20 00:50:16+00:00")).toBeUndefined();
  });

  test("Worker の今の時刻も同じ形", () => {
    expect(nowIso(new Date("2026-12-20T01:00:03.999Z"))).toBe("2026-12-20T01:00:03+00:00");
  });

  test(".000Z や +09:00 で受けても +00:00 で保存し、返す", async () => {
    await receive({
      collect: collect(1, "2026-12-20T09:50:00+09:00", { finished_at: "2026-12-20T00:50:27.000Z" }),
      tweets: [tweet("1", "2026-12-20T09:50:16+09:00", { created_at: "2026-12-20T00:31:00.000Z", classified_at: "2026-12-20T00:50:20.5Z" })],
    });
    const [row] = await rows("SELECT created_at, fetched_at, classified_at FROM state_tweets");
    expect(row).toEqual({
      created_at: "2026-12-20T00:31:00+00:00",
      fetched_at: "2026-12-20T00:50:16+00:00",
      classified_at: "2026-12-20T00:50:20+00:00",
    });
    const [c] = await rows("SELECT started_at, finished_at FROM state_collects");
    expect(c).toEqual({ started_at: "2026-12-20T00:50:00+00:00", finished_at: "2026-12-20T00:50:27+00:00" });
    expect((await start({ started_at: "2026-12-20T10:00:02.000+09:00" })).status).toBe(201);
    expect(await patch(1, { status: "posted", finished_at: "2026-12-20T01:01:15.123Z" })).toEqual({ status: 200, body: { ok: true } });
    await writeClassified(database(), valid(ClassifiedBody, { classified: [] }));
    const result = await sendInput();
    expect(result.body.last_send).toEqual({
      id: 1,
      status: "posted",
      started_at: "2026-12-20T01:00:02+00:00",
      finished_at: "2026-12-20T01:01:15+00:00",
    });
  });

  test("オフセットの無い時刻は形の誤りにする", () => {
    const result = parseState(SendsBody, { started_at: "2026-12-20T01:00:02" });
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.problems.map((p) => p.path)).toEqual(["started_at"]);
  });
});

describe("C1 POST /api/state/collects", () => {
  test("同じ本文を2回送っても行は増えない", async () => {
    const body = fixture("c1-collects");
    await receive(body);
    expect(await receive(body)).toEqual({ status: 200, body: { ok: true, tweets_inserted: 0, collect_inserted: false } });
    expect(await rows("SELECT COUNT(*) AS n FROM state_tweets")).toEqual([{ n: 2 }]);
    expect(await rows("SELECT COUNT(*) AS n FROM state_collects")).toEqual([{ n: 1 }]);
  });

  test("collect を省くと collect_inserted は false", async () => {
    expect(await receive({ tweets: [tweet("1", NOW)] })).toEqual({
      status: 200,
      body: { ok: true, tweets_inserted: 1, collect_inserted: false },
    });
  });

  test("200行を1回で入れる。201行は形の誤り", async () => {
    const tweets = Array.from({ length: 200 }, (_, i) => tweet(String(1000 + i), NOW, { urls: [`https://example.com/${i}`] }));
    expect(await receive({ tweets })).toEqual({ status: 200, body: { ok: true, tweets_inserted: 200, collect_inserted: false } });
    const [row] = await rows<{ urls: string }>("SELECT urls FROM state_tweets WHERE id = '1199'");
    expect(JSON.parse(row.urls)).toEqual(["https://example.com/199"]);
    const over = parseState(CollectsBody, { tweets: [...tweets, tweet("9", NOW)] });
    expect(over.ok).toBe(false);
  });

  test("id は数字だけの30桁まで", () => {
    expect(parseState(CollectsBody, { tweets: [tweet("1".repeat(30), NOW)] }).ok).toBe(true);
    expect(parseState(CollectsBody, { tweets: [tweet("1".repeat(31), NOW)] }).ok).toBe(false);
    expect(parseState(CollectsBody, { tweets: [tweet("12a", NOW)] }).ok).toBe(false);
  });

  test("errors の stage は100字、reason は2,000字まで。字は Python の len と同じく符号位置で数える", () => {
    const withErrors = (stage: string, reason: string) => ({ collect: collect(1, NOW, { errors: [{ stage, reason }] }) });
    expect(parseState(CollectsBody, withErrors("", "😀".repeat(2000))).ok).toBe(true);
    expect(parseState(CollectsBody, withErrors("😀".repeat(100), "x")).ok).toBe(true);
    expect(parseState(CollectsBody, withErrors("", "😀".repeat(2001))).ok).toBe(false);
    expect(parseState(CollectsBody, withErrors("😀".repeat(101), "x")).ok).toBe(false);
  });

  test("fetched_at が30日より前の行を1回に500行まで消す", async () => {
    const old = Array.from({ length: 600 }, (_, i) => ({ id: String(i + 1), fetched_at: shift(NOW, -31 * 86400 - i) }));
    await seedTweets([...old, { id: "9001", fetched_at: shift(NOW, -29 * 86400) }]);
    await receive({});
    expect(await rows("SELECT COUNT(*) AS n FROM state_tweets")).toEqual([{ n: 101 }]);
    const left = await rows<{ id: string }>("SELECT id FROM state_tweets WHERE id != '9001' ORDER BY fetched_at");
    expect(left.map((r) => r.id)).toEqual(Array.from({ length: 100 }, (_, i) => String(i + 1)).reverse());
    await receive({});
    expect(await rows("SELECT id FROM state_tweets")).toEqual([{ id: "9001" }]);
  });
});

describe("C2 GET /api/state/send-input", () => {
  test("lookback_hours は1〜168の整数で、省くと36", () => {
    expect(parseLookbackHours(undefined)).toBe(36);
    expect(parseLookbackHours("1")).toBe(1);
    expect(parseLookbackHours("168")).toBe(168);
    for (const bad of ["0", "169", "1.5", "abc", "", "-1", "36abc"]) expect(parseLookbackHours(bad)).toBeUndefined();
  });

  test("send_id のある行と lookback より古い行を返さない", async () => {
    await seedTweets([
      { id: "1", fetched_at: shift(NOW, -3600) },
      { id: "2", fetched_at: shift(NOW, -7200), send_id: 5 },
      { id: "3", fetched_at: shift(NOW, -37 * 3600) },
      { id: "4", fetched_at: shift(NOW, -36 * 3600) },
      { id: "5", fetched_at: shift(NOW, -60) },
    ]);
    const ids = (r: Awaited<ReturnType<typeof sendInput>>) => (r.body.tweets as { id: string }[]).map((x) => x.id);
    expect(ids(await sendInput())).toEqual(["1", "5"]);
    expect(ids(await sendInput(48))).toEqual(["3", "4", "1", "5"]);
  });

  test("3,000行に届いたら、古い行は返らない", async () => {
    await seedTweets(Array.from({ length: 3005 }, (_, i) => ({ id: String(i + 1), fetched_at: shift(NOW, -3005 + i) })));
    const tweets = (await sendInput()).body.tweets as { id: string }[];
    expect(tweets).toHaveLength(3000);
    expect(tweets[0].id).toBe("6");
    expect(tweets[2999].id).toBe("3005");
  });

  test("collects は最後の posted か skipped の送信の回より後に始まった取得の回", async () => {
    await receive({ collect: collect(1, shift(NOW, -5 * 3600)) });
    await receive({ collect: collect(2, shift(NOW, -3 * 3600)) });
    await receive({ collect: collect(3, shift(NOW, -1 * 3600)) });
    const runIds = async () => ((await sendInput()).body.collects as { local_run_id: number }[]).map((c) => c.local_run_id);
    expect(await runIds()).toEqual([1, 2, 3]);
    await seedSend("posted", shift(NOW, -4 * 3600));
    expect(await runIds()).toEqual([2, 3]);
    await seedSend("failed", shift(NOW, -2 * 3600));
    await seedSend("abandoned", shift(NOW, -2 * 3600));
    await seedSend("running", shift(NOW, -2 * 3600));
    expect(await runIds()).toEqual([2, 3]);
    await seedSend("skipped", shift(NOW, -2 * 3600));
    expect(await runIds()).toEqual([3]);
  });

  test("collects は新しい方から50件を古い順で返す", async () => {
    for (let i = 1; i <= 55; i++) await seedCollect(i, shift(NOW, -60 * (60 - i)));
    const collects = (await sendInput()).body.collects as { local_run_id: number }[];
    expect(collects.map((c) => c.local_run_id)).toEqual(Array.from({ length: 50 }, (_, i) => i + 6));
  });

  test("last_collected_at は collected の回の最後の finished_at", async () => {
    await receive({ collect: collect(1, shift(NOW, -3 * 3600)) });
    await receive({ collect: collect(2, shift(NOW, -3600), { status: "collect_failed" }) });
    expect((await sendInput()).body.last_collected_at).toBe(shift(NOW, -3 * 3600 + 30));
  });

  test("last_send は id の最も大きい送信の回で、running も含む", async () => {
    await seedSend("posted", shift(NOW, -3600));
    const id = await seedSend("running", shift(NOW, -60));
    expect((await sendInput()).body.last_send).toEqual({ id, status: "running", started_at: shift(NOW, -60), finished_at: null });
  });

  test("pending は rejected の無い控えを kind、key の順に返す", async () => {
    const put = (kind: "mail" | "web", key: string, rejected: string | null) =>
      putPending(database(), kind, key, valid(PendingBody, { body: { key }, rejected }), NOW);
    await put("web", "2026-12-19-2000", null);
    await put("mail", "20261219-200105", null);
    await put("mail", "20261219-100105", null);
    await put("web", "2026-12-19-1000", "400: 形が違う");
    expect((await sendInput()).body.pending).toEqual([
      { kind: "mail", key: "20261219-100105", body: { key: "20261219-100105" } },
      { kind: "mail", key: "20261219-200105", body: { key: "20261219-200105" } },
      { kind: "web", key: "2026-12-19-2000", body: { key: "2026-12-19-2000" } },
    ]);
  });
});

async function seedCollect(localRunId: number, startedAt: string) {
  await database().prepare(
    "INSERT INTO state_collects (source, local_run_id, started_at, finished_at, status, errors, received_at) VALUES ('mac-mini', ?1, ?2, ?2, 'collected', '[]', ?2)",
  )
    .bind(localRunId, startedAt)
    .run();
}

describe("C3 POST /api/state/sends", () => {
  test("6時間以内に running があれば 409 recent_send", async () => {
    expect(await start({ started_at: NOW })).toEqual({ status: 201, body: { ok: true, send_id: 1, abandoned: [] } });
    expect(await start({ started_at: shift(NOW, 120) }, shift(NOW, 120))).toEqual({
      status: 409,
      body: { ok: false, error: "recent_send", send: { id: 1, status: "running", started_at: NOW } },
    });
  });

  test("6時間以内に posted があれば 409、6時間より前なら作れる", async () => {
    const id = await seedSend("posted", shift(NOW, -6 * 3600 + 1));
    expect(await start({ started_at: NOW })).toEqual({
      status: 409,
      body: { ok: false, error: "recent_send", send: { id, status: "posted", started_at: shift(NOW, -6 * 3600 + 1) } },
    });
    expect((await start({ started_at: shift(NOW, 2) }, shift(NOW, 2))).status).toBe(201);
  });

  test("skipped と failed は recent_send に数えない", async () => {
    await seedSend("skipped", shift(NOW, -3600));
    await seedSend("failed", shift(NOW, -1800));
    expect((await start({ started_at: NOW })).status).toBe(201);
  });

  test("60分を過ぎた running は abandoned になって応答に出る。abandoned は recent_send に数えない", async () => {
    const stale = await seedSend("running", shift(NOW, -61 * 60));
    await seedTweets([{ id: "1", fetched_at: shift(NOW, -3600), send_id: stale }]);
    expect(await start({ started_at: NOW })).toEqual({
      status: 201,
      body: { ok: true, send_id: stale + 1, abandoned: [{ id: stale, started_at: shift(NOW, -61 * 60) }] },
    });
    expect(await rows("SELECT status FROM state_sends WHERE id = ?1", stale)).toEqual([{ status: "abandoned" }]);
    expect(await rows("SELECT send_id FROM state_tweets WHERE id = '1'")).toEqual([{ send_id: stale }]);
  });

  test("60分を過ぎていない running は abandoned にせず 409", async () => {
    const fresh = await seedSend("running", shift(NOW, -59 * 60));
    expect(await start({ started_at: NOW })).toEqual({
      status: 409,
      body: { ok: false, error: "recent_send", send: { id: fresh, status: "running", started_at: shift(NOW, -59 * 60) } },
    });
  });

  test("同時に2本来ても 201 はちょうど1本", async () => {
    const results = await Promise.all([start({ started_at: NOW }), start({ started_at: NOW }), start({ started_at: NOW })]);
    expect(results.map((r) => r.status).sort()).toEqual([201, 409, 409]);
    expect(await rows("SELECT COUNT(*) AS n FROM state_sends")).toEqual([{ n: 1 }]);
  });

  test("baseline は6時間の決まりを外し、posted の回に send_id の無い投稿を全部入れる", async () => {
    const recent = await seedSend("posted", shift(NOW, -3600));
    await seedTweets([
      { id: "1", fetched_at: shift(NOW, -7200), send_id: recent },
      { id: "2", fetched_at: shift(NOW, -1800) },
      { id: "3", fetched_at: shift(NOW, -60 * 86400) },
    ]);
    const result = await start(fixture("c3-baseline"));
    expect(result).toEqual({ status: 201, body: { ok: true, send_id: recent + 1, abandoned: [] } });
    expect(await rows("SELECT id, status, started_at FROM state_sends WHERE id = ?1", recent + 1)).toEqual([
      { id: recent + 1, status: "posted", started_at: "2026-12-19T11:00:02+00:00" },
    ]);
    expect(await rows("SELECT id, send_id FROM state_tweets ORDER BY id")).toEqual([
      { id: "1", send_id: recent },
      { id: "2", send_id: recent + 1 },
      { id: "3", send_id: recent + 1 },
    ]);
  });
});

describe("C3 POST /api/state/sends（slot_started_at つき）", () => {
  const MORNING = "2026-12-20T01:00:00+00:00";
  const EVENING = "2026-12-20T11:00:00+00:00";

  function startIn(slot: string, at: string) {
    return start({ started_at: at, slot_started_at: slot }, at);
  }

  test("10:00 の枠の回が 19:30 に posted になっても、20:00 の枠の回は作れる。2本来ても1本", async () => {
    const late = await seedSend("posted", "2026-12-20T10:25:00+00:00");
    const at = shift(EVENING, 5);
    const results = await Promise.all([startIn(EVENING, at), startIn(EVENING, at)]);
    expect(results.map((r) => r.status).sort()).toEqual([201, 409]);
    expect(await rows("SELECT id, status FROM state_sends ORDER BY id")).toEqual([
      { id: late, status: "posted" },
      { id: late + 1, status: "running" },
    ]);
  });

  test("同じ枠に posted があれば、6時間より前でも 409", async () => {
    const id = await seedSend("posted", shift(MORNING, 60));
    expect(await startIn(MORNING, shift(MORNING, 6 * 3600 + 1800))).toEqual({
      status: 409,
      body: { ok: false, error: "recent_send", send: { id, status: "posted", started_at: shift(MORNING, 60) } },
    });
  });

  test("枠の始まりちょうどに始まった posted は同じ枠に数える", async () => {
    await seedSend("posted", EVENING);
    expect((await startIn(EVENING, shift(EVENING, 60))).status).toBe(409);
  });

  test("running は枠が違っても 409", async () => {
    const id = await seedSend("running", shift(EVENING, -30 * 60));
    expect(await startIn(EVENING, shift(EVENING, 5))).toEqual({
      status: 409,
      body: { ok: false, error: "recent_send", send: { id, status: "running", started_at: shift(EVENING, -30 * 60) } },
    });
  });

  test("60分を過ぎた running は abandoned になり、同じ枠でも作れる", async () => {
    const stale = await seedSend("running", shift(EVENING, 60));
    const result = await startIn(EVENING, shift(EVENING, 62 * 60));
    expect(result).toEqual({
      status: 201,
      body: { ok: true, send_id: stale + 1, abandoned: [{ id: stale, started_at: shift(EVENING, 60) }] },
    });
  });

  test("skipped と failed は同じ枠でも数えない", async () => {
    await seedSend("skipped", shift(EVENING, 60));
    await seedSend("failed", shift(EVENING, 120));
    expect((await startIn(EVENING, shift(EVENING, 180))).status).toBe(201);
  });

  test("遅れた 10:00 の回が 20:00 を越えて起き、20:00 の回も起きたとき、送るのは1回だけ", async () => {
    const lateAt = shift(EVENING, 10);
    const first = await startIn(EVENING, lateAt);
    expect(first.status).toBe(201);
    await patch(first.body.send_id as number, { status: "posted" });
    expect(await startIn(EVENING, shift(EVENING, 120))).toEqual({
      status: 409,
      body: { ok: false, error: "recent_send", send: { id: first.body.send_id, status: "posted", started_at: lateAt } },
    });
  });

  test("slot_started_at はオフセットつきでも UTC にそろえて比べる", async () => {
    await seedSend("posted", shift(EVENING, -60));
    expect((await startIn("2026-12-20T20:00:00+09:00", shift(EVENING, 60))).status).toBe(201);
  });

  test("時刻でない slot_started_at は通さない", () => {
    expect(parseState(SendsBody, { started_at: NOW, slot_started_at: "10:00" }).ok).toBe(false);
  });
});

describe("C4 PATCH /api/state/sends/{id}", () => {
  test("consume は send_id の無い行だけをこの回のものにする", async () => {
    const other = await seedSend("posted", shift(NOW, -7 * 3600));
    await seedTweets([
      { id: "1", fetched_at: NOW },
      { id: "2", fetched_at: NOW, send_id: other },
    ]);
    const id = (await start({ started_at: NOW })).body.send_id as number;
    expect(await patch(id, { consume: ["1", "1", "2", "3"] })).toEqual({ status: 200, body: { ok: true, consumed: 1 } });
    expect(await rows("SELECT id, send_id FROM state_tweets ORDER BY id")).toEqual([
      { id: "1", send_id: id },
      { id: "2", send_id: other },
    ]);
  });

  test("1,000件の consume を1回で行う。1,001件は形の誤り", async () => {
    const ids = Array.from({ length: 1000 }, (_, i) => String(i + 1));
    await seedTweets(ids.map((id) => ({ id, fetched_at: NOW })));
    const id = (await start({ started_at: NOW })).body.send_id as number;
    expect(await patch(id, { consume: ids })).toEqual({ status: 200, body: { ok: true, consumed: 1000 } });
    expect(parseState(SendPatchBody, { consume: [...ids, "1001"] }).ok).toBe(false);
  });

  test("failed にすると、この回のものにした行が戻る", async () => {
    await seedTweets([
      { id: "1", fetched_at: NOW },
      { id: "2", fetched_at: NOW },
    ]);
    const id = (await start({ started_at: NOW })).body.send_id as number;
    await patch(id, { consume: ["1"] });
    expect(await patch(id, { consume: ["2"], status: "failed", finished_at: NOW, error: "x" })).toEqual({
      status: 200,
      body: { ok: true, consumed: 1 },
    });
    expect(await rows("SELECT id, send_id FROM state_tweets ORDER BY id")).toEqual([
      { id: "1", send_id: null },
      { id: "2", send_id: null },
    ]);
    expect(await rows("SELECT status, finished_at, error FROM state_sends WHERE id = ?1", id)).toEqual([
      { status: "failed", finished_at: NOW, error: "x" },
    ]);
  });

  test("posted への2回目の PATCH は 200 で error だけが変わる", async () => {
    const id = (await start({ started_at: NOW })).body.send_id as number;
    await patch(id, fixture("c4-finish"));
    expect(await patch(id, fixture("c4-error-only"))).toEqual({ status: 200, body: { ok: true } });
    expect(await rows("SELECT status, finished_at, passed, error FROM state_sends WHERE id = ?1", id)).toEqual([
      {
        status: "posted",
        finished_at: "2026-12-20T01:01:15+00:00",
        passed: 70,
        error: "メール送信: メール送信 API が HTTP 500: down",
      },
    ]);
    expect(await patch(id, { status: "posted" })).toEqual({ status: 200, body: { ok: true } });
    expect(await rows("SELECT error FROM state_sends WHERE id = ?1", id)).toEqual([{ error: "メール送信: メール送信 API が HTTP 500: down" }]);
    expect(await patch(id, { error: null })).toEqual({ status: 200, body: { ok: true } });
    expect(await rows("SELECT error, passed FROM state_sends WHERE id = ?1", id)).toEqual([{ error: null, passed: 70 }]);
  });

  test("posted の回に failed や consume を送ると 409 で、行は変わらない", async () => {
    await seedTweets([
      { id: "1", fetched_at: NOW },
      { id: "2", fetched_at: NOW },
    ]);
    const id = (await start({ started_at: NOW })).body.send_id as number;
    await patch(id, { consume: ["1"], status: "posted" });
    const closed: StateResult = { status: 409, body: { ok: false, error: "send_closed", send: { id, status: "posted", started_at: NOW } } };
    expect(await patch(id, { status: "failed" })).toEqual(closed);
    expect(await patch(id, { consume: ["2"] })).toEqual(closed);
    expect(await patch(id, { status: "skipped", error: "y" })).toEqual(closed);
    expect(await rows("SELECT id, send_id FROM state_tweets ORDER BY id")).toEqual([
      { id: "1", send_id: id },
      { id: "2", send_id: null },
    ]);
    expect(await rows("SELECT status, error FROM state_sends WHERE id = ?1", id)).toEqual([{ status: "posted", error: null }]);
  });

  test("skipped、failed、abandoned の回への PATCH は 409", async () => {
    for (const status of ["skipped", "failed", "abandoned"]) {
      const id = await seedSend(status, shift(NOW, -7 * 3600));
      for (const body of [{ error: "x" }, { status: "posted" }, { consume: ["1"] }]) {
        expect(await patch(id, body)).toEqual({
          status: 409,
          body: { ok: false, error: "send_closed", send: { id, status, started_at: shift(NOW, -7 * 3600) } },
        });
      }
      expect(await rows("SELECT error FROM state_sends WHERE id = ?1", id)).toEqual([{ error: null }]);
    }
  });

  test("running の回に status の無い本文を送ると、本文にあるキーだけを書く", async () => {
    const id = (await start({ started_at: NOW })).body.send_id as number;
    expect(await patch(id, { passed: 3 })).toEqual({ status: 200, body: { ok: true } });
    expect(await patch(id, { error: "途中" })).toEqual({ status: 200, body: { ok: true } });
    expect(await rows("SELECT status, passed, error, finished_at FROM state_sends WHERE id = ?1", id)).toEqual([
      { status: "running", passed: 3, error: "途中", finished_at: null },
    ]);
  });

  test("無い id は 404", async () => {
    expect(await patch(99, { status: "posted" })).toEqual({ status: 404, body: { ok: false, error: "not_found" } });
    expect(await patch(99, { consume: ["1"] })).toEqual({ status: 404, body: { ok: false, error: "not_found" } });
  });

  test("id は正の整数だけ", () => {
    expect(parseSendId("12")).toBe(12);
    for (const bad of ["0", "abc", "1.5", "-1", "", "1e3", "9".repeat(20)]) expect(parseSendId(bad)).toBeUndefined();
  });

  test("空の本文は形の誤り", () => {
    expect(parseState(SendPatchBody, {}).ok).toBe(false);
    expect(parseState(SendPatchBody, { status: "running" }).ok).toBe(false);
  });
});

describe("C5 PUT・DELETE /api/state/pending/{kind}/{key}", () => {
  const put = (kind: "mail" | "web", key: string, body: unknown) => putPending(database(), kind, key, valid(PendingBody, body), NOW);
  const del = (kind: "mail" | "web", key: string) => deletePending(database(), kind, key);

  test("PUT は同じ kind と key を上書きし、body の中身は検査しない", async () => {
    await put("mail", "20261220-100105", fixture("c5-mail"));
    const shrunk = { ...fixture("c5-mail").body, to: [], nested: { a: [1, { b: null }] } };
    expect(await put("mail", "20261220-100105", { body: shrunk, rejected: null })).toEqual({ status: 200, body: { ok: true } });
    expect((await sendInput()).body.pending).toEqual([{ kind: "mail", key: "20261220-100105", body: shrunk }]);
  });

  test("rejected の控えは C2 に出ない", async () => {
    await put("web", "2026-12-20-1000", { body: { id: "2026-12-20-1000" }, rejected: null });
    await put("web", "2026-12-20-1000", { body: { id: "2026-12-20-1000" }, rejected: "413: 本文が大きすぎる" });
    expect((await sendInput()).body.pending).toEqual([]);
    expect(await rows("SELECT rejected FROM state_pending")).toEqual([{ rejected: "413: 本文が大きすぎる" }]);
  });

  test("DELETE は無くても 200", async () => {
    expect(await del("mail", "20261220-100105")).toEqual({ status: 200, body: { ok: true } });
    await put("mail", "20261220-100105", fixture("c5-mail"));
    expect(await del("mail", "20261220-100105")).toEqual({ status: 200, body: { ok: true } });
    expect(await rows("SELECT COUNT(*) AS n FROM state_pending")).toEqual([{ n: 0 }]);
  });

  test("kind と key の形", () => {
    expect(parsePendingParams("mail", "20261220-100105")).toEqual({ ok: true, kind: "mail", key: "20261220-100105" });
    expect(parsePendingParams("web", "2026-12-20-1000")).toEqual({ ok: true, kind: "web", key: "2026-12-20-1000" });
    expect(parsePendingParams("mail", "2026-12-20-1000").ok).toBe(false);
    expect(parsePendingParams("web", "20261220-100105").ok).toBe(false);
    expect(parsePendingParams("other", "20261220-100105").ok).toBe(false);
  });

  test("body はオブジェクトだけ", () => {
    expect(parseState(PendingBody, { body: [], rejected: null }).ok).toBe(false);
    expect(parseState(PendingBody, { body: "x", rejected: null }).ok).toBe(false);
    expect(parseState(PendingBody, { body: null, rejected: null }).ok).toBe(false);
  });
});

describe("C6 PATCH /api/state/tweets", () => {
  const classify = (body: unknown) => writeClassified(database(), valid(ClassifiedBody, body));
  const item = (id: string, importance = 0.5) => ({ id, p_tech: 0.9, p_worth: 0.6, importance, classified_at: "2026-12-20T10:00:40+09:00" });

  test("classified_at が null の行だけを書き換える", async () => {
    await seedTweets([
      { id: "1", fetched_at: NOW },
      { id: "2", fetched_at: NOW, classified_at: "2026-12-19T00:00:00+00:00" },
    ]);
    expect(await classify({ classified: [item("1"), item("2"), item("3")] })).toEqual({ status: 200, body: { ok: true, updated: 1 } });
    expect(await rows("SELECT id, p_tech, p_worth, importance, classified_at FROM state_tweets ORDER BY id")).toEqual([
      { id: "1", p_tech: 0.9, p_worth: 0.6, importance: 0.5, classified_at: "2026-12-20T01:00:40+00:00" },
      { id: "2", p_tech: null, p_worth: null, importance: null, classified_at: "2026-12-19T00:00:00+00:00" },
    ]);
  });

  test("200件を1回で書き換える。201件は形の誤り", async () => {
    const ids = Array.from({ length: 200 }, (_, i) => String(i + 1));
    await seedTweets(ids.map((id) => ({ id, fetched_at: NOW })));
    expect(await classify({ classified: ids.map((id) => item(id)) })).toEqual({ status: 200, body: { ok: true, updated: 200 } });
    expect(parseState(ClassifiedBody, { classified: [...ids, "201"].map((id) => item(id)) }).ok).toBe(false);
  });
});

describe("専用の D1", () => {
  const counts = async (database: D1Database) =>
    Promise.all(STATE_TABLES.map(async (table) => (await database.prepare(`SELECT COUNT(*) AS n FROM ${table}`).first<{ n: number }>())?.n));

  test("受け口の行は STATE_DB にだけ入り、DB の state_* は増えない", async () => {
    await receive(fixture("c1-collects"));
    await start(fixture("c3-start"));
    await putPending(database(), "mail", "20261220-100105", valid(PendingBody, fixture("c5-mail")), NOW);
    expect(await counts(database())).toEqual([2, 1, 1, 1]);
    expect(await counts(t.env.DB as D1Database)).toEqual([0, 0, 0, 0]);
  });

  test("STATE_DB の binding が無ければ、DB に戻らず失敗する", () => {
    expect(() => requireStateDb({})).toThrow("STATE_DB");
    expect(() => requireStateDb({ DB: t.env.DB } as { STATE_DB?: D1Database })).toThrow("STATE_DB");
  });

  test("void.config.ts と void.lock.json は、号の DB を ID ごと残して STATE_DB を足す", () => {
    const lock = JSON.parse(readFileSync(join(import.meta.dir, "..", "void.lock.json"), "utf8"));
    const issuesDb = {
      binding: "DB",
      database_name: "x-tl-digest-news-db",
      database_id: "973b2c64-14b3-410a-865e-5c33e34b740e",
      migrations_dir: "./db/migrations",
    };
    for (const databases of [config.cloudflare?.d1_databases, lock.resolved.d1_databases]) {
      expect(databases?.[0]).toEqual(issuesDb);
      expect(databases?.map((entry: { binding: string }) => entry.binding)).toEqual(["DB", "STATE_DB"]);
      expect(databases?.[1]).toMatchObject({ database_name: "x-tl-digest-state-db", migrations_dir: "./state-db/migrations" });
    }
  });
});

describe("images と、C2 の足した項目", () => {
  const images = ["https://pbs.twimg.com/media/a.jpg", "https://pbs.twimg.com/media/b.jpg"];

  test("images は C1 から C2 まで配列で往復し、省略と null は空の配列で返る", async () => {
    await receive({
      tweets: [
        tweet("1", "2026-12-20T00:00:00+00:00", { images }),
        tweet("2", "2026-12-20T00:00:01+00:00"),
        tweet("3", "2026-12-20T00:00:02+00:00", { images: null }),
        tweet("4", "2026-12-20T00:00:03+00:00", { images: [] }),
      ],
    });
    const result = await sendInput();
    expect((result.body.tweets as { images: string[] }[]).map((row) => row.images)).toEqual([images, [], [], []]);
    const [stored] = await rows("SELECT images FROM state_tweets WHERE id = '1'");
    expect(stored.images).toBe(JSON.stringify(images));
  });

  test("images は https の URL で4件まで", () => {
    const check = (value: unknown) => parseState(CollectsBody, { tweets: [tweet("1", NOW, { images: value })] }).ok;
    expect(check(Array(4).fill(images[0]))).toBe(true);
    expect(check(Array(5).fill(images[0]))).toBe(false);
    expect(check(["http://pbs.twimg.com/media/a.jpg"])).toBe(false);
    expect(check(["a.jpg"])).toBe(false);
    expect(check("https://pbs.twimg.com/media/a.jpg")).toBe(false);
  });

  test("received_at は行が入った時刻で、送り直しても変わらない", async () => {
    const row = tweet("1", "2026-12-20T00:00:00+00:00");
    await receive({ tweets: [row] }, "2026-12-20T00:10:00+00:00");
    await receive({ tweets: [row] }, "2026-12-20T00:20:00+00:00");
    const result = await sendInput();
    expect((result.body.tweets as { received_at: string }[])[0].received_at).toBe("2026-12-20T00:10:00+00:00");
  });

  test("previous_send_started_at は posted か skipped の回のいちばん新しい started_at", async () => {
    expect((await sendInput()).body.previous_send_started_at).toBeNull();
    await seedSend("running", "2026-12-20T00:59:00+00:00");
    await seedSend("failed", "2026-12-20T00:58:00+00:00");
    await seedSend("abandoned", "2026-12-20T00:57:00+00:00");
    expect((await sendInput()).body.previous_send_started_at).toBeNull();
    await seedSend("skipped", "2026-12-19T23:00:00+00:00");
    await seedSend("posted", "2026-12-19T11:00:00+00:00");
    expect((await sendInput()).body.previous_send_started_at).toBe("2026-12-19T23:00:00+00:00");
    await seedSend("posted", "2026-12-20T00:00:00+00:00");
    expect((await sendInput()).body.previous_send_started_at).toBe("2026-12-20T00:00:00+00:00");
  });
});
