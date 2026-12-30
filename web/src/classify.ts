import { z } from "zod";
import { readStateBody, type StateFailure } from "./state-http";

export const CLASSIFY_MODEL = "@cf/cloudflare/clef";
export const MAX_CLASSIFY_ITEMS = 20;
export const MAX_QUESTIONS = 64;
export const CLASSIFY_CONCURRENCY = 6;
// 呼び手の digest.py は、受け口の応答を60秒で諦める
export const CLASSIFY_DEADLINE_MS = 45_000;
const MAX_ERROR_CHARS = 300;

const jsonObject = z.record(z.string(), z.unknown());

export const ClassifyBody = z.object({
  model: z.literal(CLASSIFY_MODEL, { error: `model は ${CLASSIFY_MODEL} にする` }),
  questions: z
    .record(z.string(), jsonObject)
    .refine((q) => Object.keys(q).length >= 1 && Object.keys(q).length <= MAX_QUESTIONS, {
      error: `questions は1〜${MAX_QUESTIONS}問にする`,
    }),
  items: z
    .array(z.object({ id: z.string().min(1).max(100), state: jsonObject }))
    .min(1)
    .max(MAX_CLASSIFY_ITEMS),
});

export type ClassifyInput = z.infer<typeof ClassifyBody>;
export type ClassifyResult = { id: string; answers: Record<string, unknown> } | { id: string; error: string };
export type ClassifyAi = { run(model: typeof CLASSIFY_MODEL, input: Record<string, unknown>): Promise<unknown> };

type Limits = { concurrency?: number; deadlineMs?: number };

function answersOf(response: unknown): Record<string, unknown> {
  const answers = (response as { answers?: unknown } | null | undefined)?.answers;
  if (!answers || typeof answers !== "object" || Array.isArray(answers)) throw new Error("Workers AI の応答に answers が無い");
  return answers as Record<string, unknown>;
}

export async function classifyItems(
  ai: ClassifyAi,
  { questions, items }: ClassifyInput,
  { concurrency = CLASSIFY_CONCURRENCY, deadlineMs = CLASSIFY_DEADLINE_MS }: Limits = {},
): Promise<ClassifyResult[]> {
  const results = new Array<ClassifyResult>(items.length);
  const expired = new Error(`${deadlineMs / 1000}秒以内に判定が終わらなかった`);
  let isExpired = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      isExpired = true;
      reject(expired);
    }, deadlineMs);
  });
  deadline.catch(() => {});
  let next = 0;
  const lane = async () => {
    while (next < items.length) {
      const index = next++;
      const { id, state } = items[index]!;
      try {
        if (isExpired) throw expired;
        const call = ai.run(CLASSIFY_MODEL, { model: "clef", state, questions });
        results[index] = { id, answers: answersOf(await Promise.race([call, deadline])) };
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        results[index] = { id, error: message.slice(0, MAX_ERROR_CHARS) };
      }
    }
  };
  try {
    await Promise.all(Array.from({ length: Math.min(concurrency, items.length) }, lane));
  } finally {
    clearTimeout(timer);
  }
  return results;
}

export async function handleClassify(
  request: Request,
  ai: ClassifyAi | undefined,
): Promise<
  | StateFailure
  | { status: 200; body: { ok: true; results: ClassifyResult[] } }
  | { status: 503; body: { ok: false; error: "ai_unavailable" } }
> {
  const parsed = await readStateBody(request, ClassifyBody);
  if (!parsed.ok) return { status: parsed.status, body: parsed.body };
  if (!ai) return { status: 503, body: { ok: false, error: "ai_unavailable" } };
  return { status: 200, body: { ok: true, results: await classifyItems(ai, parsed.value) } };
}
