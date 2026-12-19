import { z } from "zod";

const ID_PATTERN = /^\d{4}-\d{2}-\d{2}-\d{4}$/;
const JST_OFFSET_MS = 9 * 60 * 60 * 1000;

const httpUrl = z
  .string()
  .max(2000)
  .refine((value) => {
    try {
      const url = new URL(value);
      return url.protocol === "https:" || url.protocol === "http:";
    } catch {
      return false;
    }
  }, "http か https の URL にする");

const PostSchema = z.object({
  author: z.string().min(1).max(100),
  url: httpUrl,
  text: z.string().max(2000),
  images: z.unknown().optional(),
});

const TopicSchema = z.object({
  title: z.string().min(1).max(500),
  url: httpUrl,
  summary: z.string().max(5000),
  take: z.string().max(5000),
  posts: z.array(PostSchema).max(50),
  sources: z.array(httpUrl).max(50),
  keywords: z.array(z.unknown()).optional(),
});

export const IssueSchema = z
  .object({
    id: z.string().regex(ID_PATTERN, "id は YYYY-MM-DD-HHMM にする"),
    sent_at: z.iso.datetime({ offset: true }),
    subject: z.string().min(1).max(500),
    title: z.string().min(1).max(200),
    stats: z.string().max(1000),
    language: z.enum(["ja", "en"]),
    source: z.enum(["gmail", "digest"]),
    topics: z.array(TopicSchema).max(50),
  })
  .superRefine((issue, ctx) => {
    const expected = issueIdFromSentAt(issue.sent_at);
    if (issue.id !== expected) {
      ctx.addIssue({ code: "custom", path: ["id"], message: `id は sent_at を日本時間にした ${expected} にする` });
    }
  });

type IssueInput = z.infer<typeof IssueSchema>;
type TopicInput = IssueInput["topics"][number];
export type Post = Omit<TopicInput["posts"][number], "images"> & { images?: string[] };
export type Topic = Omit<TopicInput, "keywords" | "posts"> & { keywords: string[]; posts: Post[] };
export type Issue = Omit<IssueInput, "topics"> & { topics: Topic[] };

export const POST_IMAGES_MAX = 4;
const POST_IMAGE_HOST = "pbs.twimg.com";
const POST_IMAGE_URL_MAX_LENGTH = 2000;

export function cleanPostImages(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const kept: string[] = [];
  for (const value of raw) {
    if (kept.length === POST_IMAGES_MAX) break;
    if (typeof value !== "string" || value.length > POST_IMAGE_URL_MAX_LENGTH || kept.includes(value)) continue;
    let url: URL;
    try {
      url = new URL(value);
    } catch {
      continue;
    }
    if (url.protocol === "https:" && url.hostname === POST_IMAGE_HOST) kept.push(value);
  }
  return kept;
}

function cleanPost(post: TopicInput["posts"][number]): Post {
  const { images: raw, ...rest } = post;
  const images = cleanPostImages(raw);
  return images.length ? { ...rest, images } : rest;
}

export const KEYWORDS_PER_TOPIC = 5;
export const KEYWORD_MAX_LENGTH = 40;

export function keywordKey(keyword: string): string {
  return keyword.normalize("NFKC").toLowerCase().trim().replace(/\s+/g, " ");
}

export function cleanKeywords(raw: unknown[] | undefined): { keywords: string[]; dropped: number } {
  const keywords: string[] = [];
  const seen = new Set<string>();
  for (const value of raw ?? []) {
    if (keywords.length === KEYWORDS_PER_TOPIC) break;
    if (typeof value !== "string") continue;
    const keyword = value.trim();
    const length = [...keyword].length;
    const key = keywordKey(keyword);
    if (length === 0 || length > KEYWORD_MAX_LENGTH || key === "" || seen.has(key)) continue;
    seen.add(key);
    keywords.push(keyword);
  }
  return { keywords, dropped: (raw?.length ?? 0) - keywords.length };
}

type StoredTopic = Omit<Topic, "keywords" | "posts"> & { keywords?: unknown; posts: (Omit<Post, "images"> & { images?: unknown })[] };

export function issueFromBody(body: string): Issue {
  const stored = JSON.parse(body) as Omit<Issue, "topics"> & { topics: StoredTopic[] };
  return {
    ...stored,
    topics: stored.topics.map((topic) => ({
      ...topic,
      posts: topic.posts.map(cleanPost),
      keywords: Array.isArray(topic.keywords) ? topic.keywords.filter((k): k is string => typeof k === "string") : [],
    })),
  };
}

export function isIssueId(value: string): boolean {
  return ID_PATTERN.test(value);
}

export function issueIdFromSentAt(sentAt: string): string {
  const jst = new Date(Date.parse(sentAt) + JST_OFFSET_MS);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${jst.getUTCFullYear()}-${pad(jst.getUTCMonth() + 1)}-${pad(jst.getUTCDate())}-${pad(jst.getUTCHours())}${pad(jst.getUTCMinutes())}`;
}

export type IssueTime = { date: string; time: string; label: string };

export function issueTime(id: string): IssueTime {
  const [y, m, d, hm] = id.split("-");
  const time = `${hm.slice(0, 2)}:${hm.slice(2)}`;
  return { date: `${y}-${m}-${d}`, time, label: `${y}-${m}-${d} ${time}` };
}

export function searchTextOf(issue: Issue): string {
  return issue.topics.map((t) => [t.title, t.summary, t.take].join("\n")).join("\n").toLowerCase();
}

export type ValidationProblem = { path: string; message: string };

export function parseIssue(
  input: unknown,
): { ok: true; issue: Issue; keywordsDropped: number } | { ok: false; problems: ValidationProblem[] } {
  const result = IssueSchema.safeParse(input);
  if (result.success) {
    let keywordsDropped = 0;
    const topics = result.data.topics.map((topic) => {
      const { keywords, dropped } = cleanKeywords(topic.keywords);
      keywordsDropped += dropped;
      return { ...topic, posts: topic.posts.map(cleanPost), keywords };
    });
    return { ok: true, issue: { ...result.data, topics }, keywordsDropped };
  }
  return {
    ok: false,
    problems: result.error.issues.map((problem) => ({ path: problem.path.join("."), message: problem.message })),
  };
}
