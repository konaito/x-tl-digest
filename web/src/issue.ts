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
});

const TopicSchema = z.object({
  title: z.string().min(1).max(500),
  url: httpUrl,
  summary: z.string().max(5000),
  take: z.string().max(5000),
  posts: z.array(PostSchema).max(50),
  sources: z.array(httpUrl).max(50),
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

export type Issue = z.infer<typeof IssueSchema>;
export type Topic = Issue["topics"][number];
export type Post = Topic["posts"][number];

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

export function parseIssue(input: unknown): { ok: true; issue: Issue } | { ok: false; problems: ValidationProblem[] } {
  const result = IssueSchema.safeParse(input);
  if (result.success) return { ok: true, issue: result.data };
  return {
    ok: false,
    problems: result.error.issues.map((problem) => ({ path: problem.path.join("."), message: problem.message })),
  };
}
