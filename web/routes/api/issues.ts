import { defineHandler } from "void";
import { env } from "void/env";
import { isAuthorized } from "../../src/auth";
import { isIssueId, parseIssue } from "../../src/issue";
import { queueSourceImages, sourceFetcher } from "../../src/og-image";
import { notifyIfNew, pushConfig } from "../../src/push";
import { listIssues, upsertIssue } from "../../src/store";

const MAX_BODY_BYTES = 1_000_000;
const MAX_LIST = 100;

export const GET = defineHandler(async (c) => {
  const before = c.req.query("before");
  if (before !== undefined && !isIssueId(before)) return c.json({ ok: false, error: "before は YYYY-MM-DD-HHMM にする" }, 400);
  const limit = Math.min(Math.max(Number(c.req.query("limit") ?? 50) || 50, 1), MAX_LIST);
  const page = await listIssues(before, limit);
  const origin = new URL(c.req.url).origin;
  c.header("Cache-Control", "public, max-age=60");
  return c.json({
    ok: true,
    issues: page.items.map((item) => ({
      id: item.id,
      sent_at: item.sentAt,
      subject: item.subject,
      title: item.title,
      topic_count: item.topicCount,
      topic_titles: item.topicTitles,
      url: `${origin}/issues/${item.id}`,
      json: `${origin}/issues/${item.id}.json`,
      markdown: `${origin}/issues/${item.id}.md`,
    })),
    next: page.next ? `${origin}/api/issues?before=${page.next}&limit=${limit}` : null,
  });
});

export const POST = defineHandler(async (c) => {
  if (!(await isAuthorized(c.req.header("authorization"), env.NEWS_API_TOKEN))) {
    return c.json({ ok: false, error: "unauthorized" }, 401);
  }
  const declared = Number(c.req.header("content-length") ?? 0);
  if (declared > MAX_BODY_BYTES) return c.json({ ok: false, error: `本文は ${MAX_BODY_BYTES} バイトまで` }, 413);
  const raw = await c.req.text();
  if (new TextEncoder().encode(raw).byteLength > MAX_BODY_BYTES) return c.json({ ok: false, error: `本文は ${MAX_BODY_BYTES} バイトまで` }, 413);
  let input: unknown;
  try {
    input = JSON.parse(raw);
  } catch {
    return c.json({ ok: false, error: "本文が JSON ではない" }, 400);
  }
  const parsed = parseIssue(input);
  if (!parsed.ok) return c.json({ ok: false, error: "Issue の形が取り決めと違う", problems: parsed.problems }, 400);
  const { created } = await upsertIssue(parsed.issue);
  notifyIfNew(parsed.issue, created, new Date(), pushConfig(env, new URL(c.req.url).origin));
  queueSourceImages(parsed.issue, sourceFetcher(env.SOURCE_FETCH_TEST_ORIGIN));
  const dropped = parsed.keywordsDropped > 0 ? { keywords_dropped: parsed.keywordsDropped } : {};
  return c.json({ ok: true, id: parsed.issue.id, created, ...dropped }, created ? 201 : 200);
});
