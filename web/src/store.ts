import { issues } from "@schema";
import { asc, db, desc, eq, gt, lt, sql } from "void/db";
import { type Issue, searchTextOf } from "./issue";

export type IssueSummary = {
  id: string;
  sentAt: string;
  subject: string;
  title: string;
  topicCount: number;
  topicTitles: string[];
};

export const PAGE_SIZE = 40;
export const FEED_SIZE = 20;
export const SEARCH_LIMIT = 30;
export const SEARCH_MIN_LENGTH = 2;
export const SEARCH_MAX_LENGTH = 100;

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

export async function upsertIssue(issue: Issue): Promise<{ created: boolean }> {
  const now = new Date().toISOString();
  const columns = {
    sentAt: issue.sent_at,
    subject: issue.subject,
    title: issue.title,
    stats: issue.stats,
    language: issue.language,
    source: issue.source,
    topicCount: issue.topics.length,
    topicTitles: JSON.stringify(issue.topics.map((t) => t.title)),
    searchText: searchTextOf(issue),
    body: JSON.stringify(issue),
    updatedAt: now,
  };
  const [row] = await db
    .insert(issues)
    .values({ id: issue.id, ...columns, createdAt: now })
    .onConflictDoUpdate({ target: issues.id, set: columns })
    .returning({ createdAt: issues.createdAt });
  return { created: row.createdAt === now };
}

export async function listIssues(before: string | undefined, limit: number): Promise<{ items: IssueSummary[]; next?: string }> {
  const query = db.select(summaryColumns).from(issues);
  const rows = await (before ? query.where(lt(issues.id, before)) : query).orderBy(desc(issues.id)).limit(limit + 1);
  const items = rows.slice(0, limit).map(toSummary);
  return rows.length > limit ? { items, next: items[items.length - 1].id } : { items };
}

export async function getIssue(id: string): Promise<Issue | undefined> {
  const [row] = await db.select({ body: issues.body }).from(issues).where(eq(issues.id, id)).limit(1);
  return row ? (JSON.parse(row.body) as Issue) : undefined;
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
  return rows.map((row) => JSON.parse(row.body) as Issue);
}

export function escapeLike(value: string): string {
  return value.replace(/[\\%_]/g, (c) => `\\${c}`);
}

export async function searchIssues(query: string): Promise<Issue[]> {
  const pattern = `%${escapeLike(query.toLowerCase())}%`;
  const rows = await db
    .select({ body: issues.body })
    .from(issues)
    .where(sql`${issues.searchText} LIKE ${pattern} ESCAPE '\\'`)
    .orderBy(desc(issues.id))
    .limit(SEARCH_LIMIT);
  return rows.map((row) => JSON.parse(row.body) as Issue);
}
