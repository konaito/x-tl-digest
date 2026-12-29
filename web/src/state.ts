import { z } from "zod";

export const MAX_TWEETS_PER_COLLECT = 200;
export const MAX_IMAGES_PER_TWEET = 4;
export const MAX_CONSUME = 1000;
export const MAX_CLASSIFIED = 200;
export const SEND_INPUT_TWEETS = 3000;
export const SEND_INPUT_COLLECTS = 50;
export const SEND_INPUT_PENDING = 100;
export const PRUNE_BATCH = 500;
export const PRUNE_AFTER_DAYS = 30;
export const ABANDON_AFTER_MINUTES = 60;
export const RECENT_SEND_HOURS = 6;
export const DEFAULT_LOOKBACK_HOURS = 36;
export const MAX_LOOKBACK_HOURS = 168;

export type Problem = { path: string; message: string };
export type StateResult = { status: 200 | 201 | 404 | 409; body: Record<string, unknown> };

export type StateDb = Pick<D1Database, "prepare" | "batch">;

const TIME_PATTERN = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:(Z)|([+-])(\d{2}):(\d{2}))$/;

function formatUtc(ms: number): string {
  return `${new Date(Math.floor(ms / 1000) * 1000).toISOString().slice(0, 19)}+00:00`;
}

export function normalizeTime(value: string): string | undefined {
  const match = TIME_PATTERN.exec(value);
  if (!match) return undefined;
  const [year, month, day, hour, minute, second] = match.slice(1, 7).map(Number);
  const local = new Date(Date.UTC(year, month - 1, day, hour, minute, second));
  const sameParts =
    local.getUTCFullYear() === year &&
    local.getUTCMonth() === month - 1 &&
    local.getUTCDate() === day &&
    local.getUTCHours() === hour &&
    local.getUTCMinutes() === minute &&
    local.getUTCSeconds() === second;
  if (!sameParts) return undefined;
  if (match[7]) return formatUtc(local.getTime());
  const offsetHours = Number(match[9]);
  const offsetMinutes = Number(match[10]);
  if (offsetHours > 23 || offsetMinutes > 59) return undefined;
  const offset = (match[8] === "-" ? -1 : 1) * (offsetHours * 60 + offsetMinutes);
  return formatUtc(local.getTime() - offset * 60_000);
}

export function nowIso(date: Date = new Date()): string {
  return formatUtc(date.getTime());
}

function shiftTime(iso: string, seconds: number): string {
  return formatUtc(Date.parse(iso) + seconds * 1000);
}

const time = z.string().transform((value, ctx) => {
  const normalized = normalizeTime(value);
  if (normalized === undefined) {
    ctx.addIssue({ code: "custom", message: "時刻はオフセットつきの ISO 8601（例 2026-12-20T01:00:02+00:00）にする" });
    return z.NEVER;
  }
  return normalized;
});
const tweetId = z.string().regex(/^\d{1,30}$/, "id は数字だけの30桁までの文字列にする");
const count = z.number().int().nonnegative();

const TweetSchema = z.object({
  id: tweetId,
  author: z.string().nullable(),
  author_name: z.string().nullable(),
  text: z.string().nullable(),
  quoted_text: z.string().nullable(),
  lang: z.string().nullable(),
  created_at: time.nullable(),
  likes: z.number().int().nullable(),
  retweets: z.number().int().nullable(),
  views: z.number().int().nullable(),
  urls: z.array(z.string()),
  images: z.array(z.url({ protocol: /^https$/, error: "images は https の URL にする" })).max(MAX_IMAGES_PER_TWEET).nullish(),
  fetched_at: time,
  p_tech: z.number().nullable(),
  p_worth: z.number().nullable(),
  importance: z.number().nullable(),
  classified_at: time.nullable(),
});

const CollectSchema = z.object({
  source: z.string().min(1).max(100),
  local_run_id: z.number().int(),
  started_at: time,
  finished_at: time.nullable(),
  status: z.enum(["collected", "collect_failed"]),
  fetched: count.nullable(),
  inserted: count.nullable(),
  classified: count.nullable(),
  errors: z.array(z.object({ stage: z.string().max(100), reason: z.string().max(2000) })),
});

export const CollectsBody = z.object({
  collect: CollectSchema.optional(),
  tweets: z.array(TweetSchema).max(MAX_TWEETS_PER_COLLECT).optional(),
});

export const SendsBody = z.object({
  baseline: z.literal(true).optional(),
  started_at: time,
  slot_started_at: time.optional(),
});

export const SendPatchBody = z
  .object({
    consume: z.array(tweetId).max(MAX_CONSUME).optional(),
    status: z.enum(["posted", "skipped", "failed"]).optional(),
    finished_at: time.nullable().optional(),
    passed: count.nullable().optional(),
    trends: count.nullable().optional(),
    discord_message_ids: z.array(z.string()).nullable().optional(),
    stats: z.string().nullable().optional(),
    error: z.string().nullable().optional(),
  })
  .refine((body) => Object.values(body).some((value) => value !== undefined), {
    message: "consume、status、finished_at、passed、trends、discord_message_ids、stats、error のどれかを入れる",
  });

export const PendingBody = z.object({
  body: z.record(z.string(), z.unknown()),
  rejected: z.string().nullable(),
});

export const ClassifiedBody = z.object({
  classified: z
    .array(
      z.object({
        id: tweetId,
        p_tech: z.number().nullable(),
        p_worth: z.number().nullable(),
        importance: z.number().nullable(),
        classified_at: time,
      }),
    )
    .max(MAX_CLASSIFIED),
});

export type CollectsInput = z.infer<typeof CollectsBody>;
export type SendsInput = z.infer<typeof SendsBody>;
export type SendPatchInput = z.infer<typeof SendPatchBody>;
export type PendingInput = z.infer<typeof PendingBody>;
export type ClassifiedInput = z.infer<typeof ClassifiedBody>;
export type PendingKind = "mail" | "web";

export function parseState<S extends z.ZodType>(
  schema: S,
  input: unknown,
): { ok: true; value: z.infer<S> } | { ok: false; problems: Problem[] } {
  const result = schema.safeParse(input);
  if (result.success) return { ok: true, value: result.data };
  return {
    ok: false,
    problems: result.error.issues.map((issue) => ({ path: issue.path.join("."), message: issue.message })),
  };
}

export function parseLookbackHours(value: string | undefined): number | undefined {
  if (value === undefined) return DEFAULT_LOOKBACK_HOURS;
  if (!/^\d{1,3}$/.test(value)) return undefined;
  const hours = Number(value);
  return hours >= 1 && hours <= MAX_LOOKBACK_HOURS ? hours : undefined;
}

const PENDING_KEY: Record<PendingKind, RegExp> = {
  mail: /^\d{8}-\d{6}$/,
  web: /^\d{4}-\d{2}-\d{2}-\d{4}$/,
};

export function parsePendingParams(kind: string, key: string): { ok: true; kind: PendingKind; key: string } | { ok: false; problems: Problem[] } {
  if (kind !== "mail" && kind !== "web") return { ok: false, problems: [{ path: "kind", message: "kind は mail か web にする" }] };
  if (!PENDING_KEY[kind].test(key)) {
    const shape = kind === "mail" ? "YYYYMMDD-HHMMSS" : "YYYY-MM-DD-HHMM";
    return { ok: false, problems: [{ path: "key", message: `${kind} の key は ${shape} にする` }] };
  }
  return { ok: true, kind, key };
}

export function parseSendId(value: string): number | undefined {
  return /^[1-9]\d{0,14}$/.test(value) ? Number(value) : undefined;
}

type TweetRow = {
  id: string;
  author: string | null;
  author_name: string | null;
  text: string | null;
  quoted_text: string | null;
  lang: string | null;
  created_at: string | null;
  likes: number | null;
  retweets: number | null;
  views: number | null;
  urls: string;
  images: string | null;
  received_at: string;
  fetched_at: string;
  p_tech: number | null;
  p_worth: number | null;
  importance: number | null;
  classified_at: string | null;
};

type CollectRow = {
  source: string;
  local_run_id: number;
  started_at: string;
  finished_at: string | null;
  status: string;
  fetched: number | null;
  inserted: number | null;
  classified: number | null;
  errors: string;
};

type SendRef = { id: number; status: string; started_at: string };

const TWEET_COLUMNS = [
  "id",
  "author",
  "author_name",
  "text",
  "quoted_text",
  "lang",
  "created_at",
  "likes",
  "retweets",
  "views",
  "urls",
  "images",
  "fetched_at",
  "p_tech",
  "p_worth",
  "importance",
  "classified_at",
] as const;

const SEND_INPUT_TWEET_COLUMNS = [...TWEET_COLUMNS, "received_at"] as const;

const COLLECT_COLUMNS = ["source", "local_run_id", "started_at", "finished_at", "status", "fetched", "inserted", "classified", "errors"] as const;

export async function receiveCollects(c: StateDb, input: CollectsInput, now: string): Promise<StateResult> {
  const statements: D1PreparedStatement[] = [
    c
      .prepare("DELETE FROM state_tweets WHERE id IN (SELECT id FROM state_tweets WHERE fetched_at < ?1 ORDER BY fetched_at LIMIT ?2)")
      .bind(shiftTime(now, -PRUNE_AFTER_DAYS * 86_400), PRUNE_BATCH),
  ];
  const tweets = input.tweets ?? [];
  const tweetIndex = tweets.length > 0 ? statements.length : -1;
  if (tweets.length > 0) {
    const rows = JSON.stringify(
      tweets.map((tweet) => ({ ...tweet, urls: JSON.stringify(tweet.urls), images: tweet.images ? JSON.stringify(tweet.images) : null })),
    );
    statements.push(
      c
        .prepare(
          `INSERT INTO state_tweets (${TWEET_COLUMNS.join(", ")}, received_at)
           SELECT ${TWEET_COLUMNS.map((column) => `json_extract(value, '$.${column}')`).join(", ")}, ?2
           FROM json_each(?1) WHERE true
           ON CONFLICT (id) DO NOTHING`,
        )
        .bind(rows, now),
    );
  }
  const collect = input.collect;
  const collectIndex = collect ? statements.length : -1;
  if (collect) {
    statements.push(
      c
        .prepare(
          `INSERT INTO state_collects (${COLLECT_COLUMNS.join(", ")}, received_at)
           VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)
           ON CONFLICT (source, local_run_id) DO NOTHING`,
        )
        .bind(
          collect.source,
          collect.local_run_id,
          collect.started_at,
          collect.finished_at,
          collect.status,
          collect.fetched,
          collect.inserted,
          collect.classified,
          JSON.stringify(collect.errors),
          now,
        ),
    );
  }
  const results = await c.batch(statements);
  return {
    status: 200,
    body: {
      ok: true,
      tweets_inserted: tweetIndex < 0 ? 0 : results[tweetIndex].meta.changes,
      collect_inserted: collectIndex >= 0 && results[collectIndex].meta.changes === 1,
    },
  };
}

export async function readSendInput(c: StateDb, lookbackHours: number, now: string): Promise<StateResult> {
  const [tweets, collects, lastCollected, lastSend, previousSend, pending] = await c.batch<Record<string, unknown>>([
    c
      .prepare(
        `SELECT ${SEND_INPUT_TWEET_COLUMNS.join(", ")} FROM (
           SELECT * FROM state_tweets WHERE send_id IS NULL AND fetched_at > ?1
           ORDER BY fetched_at DESC, id DESC LIMIT ?2
         ) ORDER BY fetched_at, id`,
      )
      .bind(shiftTime(now, -lookbackHours * 3600), SEND_INPUT_TWEETS),
    c
      .prepare(
        `SELECT ${COLLECT_COLUMNS.join(", ")} FROM (
           SELECT * FROM state_collects
           WHERE started_at > COALESCE((SELECT MAX(started_at) FROM state_sends WHERE status IN ('posted', 'skipped')), '')
           ORDER BY started_at DESC, source DESC, local_run_id DESC LIMIT ?1
         ) ORDER BY started_at, source, local_run_id`,
      )
      .bind(SEND_INPUT_COLLECTS),
    c.prepare("SELECT MAX(finished_at) AS at FROM state_collects WHERE status = 'collected'"),
    c.prepare("SELECT id, status, started_at, finished_at FROM state_sends ORDER BY id DESC LIMIT 1"),
    c.prepare("SELECT MAX(started_at) AS at FROM state_sends WHERE status IN ('posted', 'skipped')"),
    c.prepare(`SELECT kind, "key", body FROM state_pending WHERE rejected IS NULL ORDER BY kind, "key" LIMIT ?1`).bind(SEND_INPUT_PENDING),
  ]);
  return {
    status: 200,
    body: {
      ok: true,
      now,
      tweets: (tweets.results as TweetRow[]).map((row) => ({
        ...row,
        urls: JSON.parse(row.urls) as string[],
        images: row.images === null ? [] : (JSON.parse(row.images) as string[]),
      })),
      collects: (collects.results as CollectRow[]).map((row) => ({ ...row, errors: JSON.parse(row.errors) as unknown[] })),
      last_collected_at: (lastCollected.results[0]?.at as string | null | undefined) ?? null,
      last_send: lastSend.results[0] ?? null,
      previous_send_started_at: (previousSend.results[0]?.at as string | null | undefined) ?? null,
      pending: (pending.results as { kind: string; key: string; body: string }[]).map((row) => ({
        kind: row.kind,
        key: row.key,
        body: JSON.parse(row.body) as unknown,
      })),
    },
  };
}

export async function startSend(c: StateDb, input: SendsInput, now: string): Promise<StateResult> {
  const [blocks, since] =
    input.slot_started_at === undefined
      ? ["status IN ('posted', 'running') AND started_at >= ?", shiftTime(now, -RECENT_SEND_HOURS * 3600)]
      : ["status = 'running' OR (status = 'posted' AND started_at >= ?)", input.slot_started_at];
  const abandon = c
    .prepare("UPDATE state_sends SET status = 'abandoned' WHERE status = 'running' AND started_at < ?1 RETURNING id, started_at")
    .bind(shiftTime(now, -ABANDON_AFTER_MINUTES * 60));
  const statements = input.baseline
    ? [
        abandon,
        c.prepare("INSERT INTO state_sends (status, started_at) VALUES ('posted', ?1) RETURNING id").bind(input.started_at),
        c.prepare("UPDATE state_tweets SET send_id = (SELECT MAX(id) FROM state_sends) WHERE send_id IS NULL"),
      ]
    : [
        abandon,
        c
          .prepare(
            `INSERT INTO state_sends (status, started_at)
             SELECT 'running', ?
             WHERE NOT EXISTS (SELECT 1 FROM state_sends WHERE ${blocks})
             RETURNING id`,
          )
          .bind(input.started_at, since),
        c
          .prepare(`SELECT id, status, started_at FROM state_sends WHERE ${blocks} ORDER BY started_at DESC, id DESC LIMIT 1`)
          .bind(since),
      ];
  const [abandoned, created, recent] = await c.batch<Record<string, unknown>>(statements);
  const abandonedSends = (abandoned.results as { id: number; started_at: string }[])
    .map((row) => ({ id: row.id, started_at: row.started_at }))
    .sort((a, b) => a.id - b.id);
  const sendId = created.results[0]?.id as number | undefined;
  if (sendId !== undefined) return { status: 201, body: { ok: true, send_id: sendId, abandoned: abandonedSends } };
  const blocking = recent.results[0] as SendRef | undefined;
  if (!blocking) throw new Error("送信の回を作れなかったのに、断る理由の回が見つからない");
  return { status: 409, body: { ok: false, error: "recent_send", send: blocking } };
}

const SEND_COLUMNS = ["status", "finished_at", "passed", "trends", "discord_message_ids", "stats", "error"] as const;

function sendValues(input: SendPatchInput): [string, unknown][] {
  const values: [string, unknown][] = [];
  for (const column of SEND_COLUMNS) {
    const value = input[column];
    if (value === undefined) continue;
    values.push([column, column === "discord_message_ids" && value !== null ? JSON.stringify(value) : value]);
  }
  return values;
}

export async function patchSend(c: StateDb, id: number, input: SendPatchInput): Promise<StateResult> {
  const statements: D1PreparedStatement[] = [c.prepare("SELECT id, status, started_at FROM state_sends WHERE id = ?1").bind(id)];
  const consumeIndex = input.consume ? statements.length : -1;
  if (input.consume) {
    statements.push(
      c
        .prepare(
          `UPDATE state_tweets SET send_id = ?1
           WHERE rowid IN (
             SELECT t.rowid FROM json_each(?2) AS j CROSS JOIN state_tweets AS t ON t.id = j.value WHERE t.send_id IS NULL
           )
             AND EXISTS (SELECT 1 FROM state_sends WHERE id = ?1 AND status = 'running')`,
        )
        .bind(id, JSON.stringify(input.consume)),
    );
  }
  if (input.status === "failed") {
    statements.push(
      c
        .prepare(
          "UPDATE state_tweets SET send_id = NULL WHERE send_id = ?1 AND EXISTS (SELECT 1 FROM state_sends WHERE id = ?1 AND status = 'running')",
        )
        .bind(id),
    );
  }
  const allowedOnPosted = !input.consume && (input.status === undefined || input.status === "posted");
  if (allowedOnPosted && input.error !== undefined) {
    statements.push(c.prepare("UPDATE state_sends SET error = ?2 WHERE id = ?1 AND status = 'posted'").bind(id, input.error));
  }
  const values = sendValues(input);
  if (values.length > 0) {
    const assignments = values.map(([column], i) => `${column} = ?${i + 2}`).join(", ");
    statements.push(
      c.prepare(`UPDATE state_sends SET ${assignments} WHERE id = ?1 AND status = 'running'`).bind(id, ...values.map(([, value]) => value)),
    );
  }
  const results = await c.batch(statements);
  const send = results[0].results[0] as SendRef | undefined;
  if (!send) return { status: 404, body: { ok: false, error: "not_found" } };
  if (send.status === "running") {
    return { status: 200, body: consumeIndex < 0 ? { ok: true } : { ok: true, consumed: results[consumeIndex].meta.changes } };
  }
  if (send.status === "posted" && allowedOnPosted) return { status: 200, body: { ok: true } };
  return { status: 409, body: { ok: false, error: "send_closed", send } };
}

export async function putPending(c: StateDb, kind: PendingKind, key: string, input: PendingInput, now: string): Promise<StateResult> {
  await c
    .prepare(
      `INSERT INTO state_pending (kind, "key", body, rejected, updated_at) VALUES (?1, ?2, ?3, ?4, ?5)
       ON CONFLICT (kind, "key") DO UPDATE SET body = excluded.body, rejected = excluded.rejected, updated_at = excluded.updated_at`,
    )
    .bind(kind, key, JSON.stringify(input.body), input.rejected, now)
    .run();
  return { status: 200, body: { ok: true } };
}

export async function deletePending(c: StateDb, kind: PendingKind, key: string): Promise<StateResult> {
  await c.prepare(`DELETE FROM state_pending WHERE kind = ?1 AND "key" = ?2`).bind(kind, key).run();
  return { status: 200, body: { ok: true } };
}

export async function writeClassified(c: StateDb, input: ClassifiedInput): Promise<StateResult> {
  if (input.classified.length === 0) return { status: 200, body: { ok: true, updated: 0 } };
  const result = await c
    .prepare(
      `UPDATE state_tweets
       SET p_tech = j.p_tech, p_worth = j.p_worth, importance = j.importance, classified_at = j.classified_at
       FROM (
         SELECT json_extract(value, '$.id') AS id, json_extract(value, '$.p_tech') AS p_tech, json_extract(value, '$.p_worth') AS p_worth,
                json_extract(value, '$.importance') AS importance, json_extract(value, '$.classified_at') AS classified_at
         FROM json_each(?1)
       ) AS j
       WHERE state_tweets.id = j.id AND state_tweets.classified_at IS NULL`,
    )
    .bind(JSON.stringify(input.classified))
    .run();
  return { status: 200, body: { ok: true, updated: result.meta.changes } };
}
