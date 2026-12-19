import { issues } from "@schema";
import { asc, db, desc, eq, gt, lt, sql } from "void/db";
import type { FrontTopic } from "./front";
import { type Issue, cleanPostImages, issueFromBody, keywordKey, searchTextOf } from "./issue";
import { SEARCH_LIMIT } from "./limits";
import { snippet } from "./search";

export type IssueSummary = {
  id: string;
  sentAt: string;
  subject: string;
  title: string;
  topicCount: number;
  topicTitles: string[];
};

const summaryColumns = {
  id: issues.id,
  sentAt: issues.sentAt,
  subject: issues.subject,
  title: issues.title,
  topicCount: issues.topicCount,
  topicTitles: issues.topicTitles,
};

type SummaryRow = { [K in keyof typeof summaryColumns]: K extends "topicCount" ? number : string };

function toSummary(row: SummaryRow): IssueSummary {
  return { ...row, topicTitles: JSON.parse(row.topicTitles) as string[] };
}

type D1 = Pick<D1Database, "prepare" | "batch">;

export function d1(): D1 {
  return (db as unknown as { $client: D1 }).$client;
}

const ISSUE_COLUMNS = [
  "sent_at",
  "subject",
  "title",
  "stats",
  "language",
  "source",
  "topic_count",
  "topic_titles",
  "search_text",
  "body",
  "updated_at",
] as const;

export async function upsertIssue(issue: Issue): Promise<{ created: boolean }> {
  const now = new Date().toISOString();
  const values = [
    issue.sent_at,
    issue.subject,
    issue.title,
    issue.stats,
    issue.language,
    issue.source,
    issue.topics.length,
    JSON.stringify(issue.topics.map((t) => t.title)),
    searchTextOf(issue),
    JSON.stringify(issue),
    now,
  ];
  const keywordRows = issue.topics.flatMap((topic, i) => topic.keywords.map((keyword) => [i + 1, keyword, keywordKey(keyword)]));
  const placeholders = ISSUE_COLUMNS.map((_, i) => `?${i + 2}`).join(", ");
  const updates = ISSUE_COLUMNS.map((column) => `${column} = excluded.${column}`).join(", ");
  const c = d1();
  const [existed] = await c.batch<{ existed: number }>([
    c.prepare("SELECT EXISTS (SELECT 1 FROM issues WHERE id = ?1) AS existed").bind(issue.id),
    c
      .prepare(
        `INSERT INTO issues (id, ${ISSUE_COLUMNS.join(", ")}, created_at) VALUES (?1, ${placeholders}, ?${ISSUE_COLUMNS.length + 2})
         ON CONFLICT (id) DO UPDATE SET ${updates}`,
      )
      .bind(issue.id, ...values, now),
    c.prepare("DELETE FROM topic_keywords WHERE issue_id = ?1").bind(issue.id),
    c
      .prepare(
        `INSERT INTO topic_keywords (issue_id, topic, keyword, key)
         SELECT ?1, json_extract(value, '$[0]'), json_extract(value, '$[1]'), json_extract(value, '$[2]') FROM json_each(?2)`,
      )
      .bind(issue.id, JSON.stringify(keywordRows)),
  ]);
  return { created: Number(existed.results[0].existed) === 0 };
}

export async function listIssues(before: string | undefined, limit: number): Promise<{ items: IssueSummary[]; next?: string }> {
  const query = db.select(summaryColumns).from(issues);
  const rows = await (before ? query.where(lt(issues.id, before)) : query).orderBy(desc(issues.id)).limit(limit + 1);
  const items = rows.slice(0, limit).map(toSummary);
  return rows.length > limit ? { items, next: items[items.length - 1].id } : { items };
}

export async function getIssue(id: string): Promise<Issue | undefined> {
  const [row] = await db.select({ body: issues.body }).from(issues).where(eq(issues.id, id)).limit(1);
  return row ? issueFromBody(row.body) : undefined;
}

export async function neighbors(id: string): Promise<{ older?: IssueSummary; newer?: IssueSummary }> {
  const [olderRows, newerRows] = await Promise.all([
    db.select(summaryColumns).from(issues).where(lt(issues.id, id)).orderBy(desc(issues.id)).limit(1),
    db.select(summaryColumns).from(issues).where(gt(issues.id, id)).orderBy(asc(issues.id)).limit(1),
  ]);
  return {
    older: olderRows[0] && toSummary(olderRows[0]),
    newer: newerRows[0] && toSummary(newerRows[0]),
  };
}

export async function latestIssues(limit: number): Promise<Issue[]> {
  const rows = await db.select({ body: issues.body }).from(issues).orderBy(desc(issues.id)).limit(limit);
  return rows.map((row) => issueFromBody(row.body));
}

export const FRONT_TOPICS = `
  WITH recent AS MATERIALIZED (SELECT id, body FROM issues ORDER BY id DESC LIMIT ?1)
  SELECT r.id AS issueId, t.key + 1 AS topic,
         json_extract(t.value, '$.title') AS title,
         json_extract(t.value, '$.summary') AS summary,
         json_extract(t.value, '$.keywords') AS keywords,
         (SELECT s.image_url FROM json_each(t.value, '$.sources') src CROSS JOIN source_images s ON s.url = src.value
          WHERE +s.status = 'ok' AND s.image_url IS NOT NULL ORDER BY src.key LIMIT 1) AS thumb,
         (SELECT json_group_array(img.value) FROM json_each(t.value, '$.posts') p, json_each(p.value, '$.images') img) AS postImages
  FROM recent r, json_each(r.body, '$.topics') t
  ORDER BY r.id DESC, t.key ASC
  LIMIT ?2`;

type FrontTopicRow = { issueId: string; topic: number; title: string; summary: string | null; keywords: string | null; thumb: string | null; postImages: string };

function stringArray(json: string | null): string[] {
  const value: unknown = json ? JSON.parse(json) : [];
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

export async function issueTotal(): Promise<number> {
  const row = await d1().prepare("SELECT COUNT(*) AS n FROM issues").first<{ n: number }>();
  return row?.n ?? 0;
}

export async function frontTopics(issueLimit: number, topicLimit: number): Promise<FrontTopic[]> {
  const { results } = await d1().prepare(FRONT_TOPICS).bind(issueLimit, topicLimit).all<FrontTopicRow>();
  return results.map((row) => ({
    issueId: row.issueId,
    topic: Number(row.topic),
    title: row.title,
    summary: row.summary ?? "",
    keywords: stringArray(row.keywords),
    thumb: row.thumb ?? undefined,
    postImages: cleanPostImages(stringArray(row.postImages)),
  }));
}

export async function searchIssues(query: string): Promise<Issue[]> {
  // D1 の LIKE のパターン長を超える日本語も、保存時と同じ小文字で部分一致させる。
  const rows = await db
    .select({ body: issues.body })
    .from(issues)
    .where(sql`instr(${issues.searchText}, ${query.toLowerCase()}) > 0`)
    .orderBy(desc(issues.id))
    .limit(SEARCH_LIMIT);
  return rows.map((row) => issueFromBody(row.body));
}

export type KeywordCount = { keyword: string; count: number };

const RANKED_KEYWORDS = `
  WITH top AS MATERIALIZED (
    SELECT key, COUNT(*) AS total FROM topic_keywords GROUP BY key ORDER BY total DESC, key LIMIT ?1 OFFSET ?2
  ),
  forms AS MATERIALIZED (
    SELECT key, keyword, COUNT(*) AS uses, MAX(issue_id) AS latest
    FROM topic_keywords WHERE key IN (SELECT key FROM top) GROUP BY key, keyword
  )
  SELECT (SELECT f.keyword FROM forms f WHERE f.key = top.key ORDER BY f.uses DESC, f.latest DESC, f.keyword LIMIT 1) AS keyword,
         top.total AS count
  FROM top ORDER BY top.total DESC, top.key`;

export async function topKeywords(limit: number): Promise<KeywordCount[]> {
  const { results } = await d1().prepare(RANKED_KEYWORDS).bind(limit, 0).all<KeywordCount>();
  return results;
}

export async function keywordIndex(limit: number, offset = 0): Promise<{ keywords: KeywordCount[]; total: number }> {
  const c = d1();
  const [listed, counted] = await c.batch<Record<string, unknown>>([
    c.prepare(RANKED_KEYWORDS).bind(limit, offset),
    c.prepare("SELECT COUNT(DISTINCT key) AS total FROM topic_keywords"),
  ]);
  return { keywords: listed.results as KeywordCount[], total: Number(counted.results[0].total) };
}

export type KeywordTopic = { issueId: string; topic: number; title: string; summary: string };
export type KeywordTopics = { key: string; keyword: string; total: number; topics: KeywordTopic[] };

export async function keywordTopics(word: string, limit: number, offset = 0): Promise<KeywordTopics | undefined> {
  const key = keywordKey(word);
  if (!key) return undefined;
  const c = d1();
  const [forms, topics] = await c.batch<Record<string, unknown>>([
    c
      .prepare(
        `SELECT keyword, SUM(COUNT(*)) OVER () AS total FROM topic_keywords WHERE key = ?1
         GROUP BY keyword ORDER BY COUNT(*) DESC, MAX(issue_id) DESC, keyword LIMIT 1`,
      )
      .bind(key),
    c
      .prepare(
        `SELECT k.issue_id AS issueId, k.topic AS topic,
                json_extract(i.body, '$.topics[' || (k.topic - 1) || '].title') AS title,
                json_extract(i.body, '$.topics[' || (k.topic - 1) || '].summary') AS summary
         FROM topic_keywords k JOIN issues i ON i.id = k.issue_id
         WHERE k.key = ?1 ORDER BY k.issue_id DESC, k.topic ASC LIMIT ?2 OFFSET ?3`,
      )
      .bind(key, limit, offset),
  ]);
  const form = forms.results[0];
  if (!form) return undefined;
  return {
    key,
    keyword: String(form.keyword),
    total: Number(form.total),
    topics: (topics.results as KeywordTopic[]).map((t) => ({ ...t, summary: snippet(t.summary ?? "") })),
  };
}
