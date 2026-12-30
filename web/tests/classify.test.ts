import { describe, expect, test } from "bun:test";
import { type ClassifyAi, type ClassifyInput, classifyItems, handleClassify } from "../src/classify";

const questions = {
  is_tech: { type: "noul", instructions: "Is this about technology?" },
  importance: { type: "score", instructions: "How important?", criteria: ["no", "yes"] },
};
const answers = { is_tech: { type: "noul", noul: 0.9 }, importance: { type: "score", score: 0.5 } };
const items = (n: number) => Array.from({ length: n }, (_, i) => ({ id: String(i + 1), state: { text: `post ${i + 1}` } }));
const body = (patch: Record<string, unknown> = {}) => ({ model: "@cf/cloudflare/clef", questions, items: items(2), ...patch });
const request = (value: unknown) =>
  new Request("http://localhost/api/state/classify", {
    method: "POST",
    body: typeof value === "string" ? value : JSON.stringify(value),
  });

function fakeAi(run: (text: string) => Promise<unknown> = async () => ({ model: "clef", answers })) {
  const calls: [string, Record<string, unknown>][] = [];
  let running = 0;
  let peak = 0;
  const ai: ClassifyAi = {
    async run(model, input) {
      calls.push([model, input]);
      peak = Math.max(peak, ++running);
      try {
        return await run((input.state as { text: string }).text);
      } finally {
        running--;
      }
    },
  };
  return { ai, calls, peak: () => peak };
}

describe("POST /api/state/classify", () => {
  test("Clef に model、state、questions を渡し、入力の順に answers を返す", async () => {
    const fake = fakeAi();
    const result = await handleClassify(request(body()), fake.ai);
    expect(result).toEqual({ status: 200, body: { ok: true, results: [{ id: "1", answers }, { id: "2", answers }] } });
    expect(fake.calls[0]).toEqual(["@cf/cloudflare/clef", { model: "clef", state: { text: "post 1" }, questions }]);
  });

  test("1件の失敗と answers の無い応答は、その件だけが error になる", async () => {
    const fake = fakeAi(async (text) => {
      if (text === "post 1") throw new Error("3040: out of capacity");
      if (text === "post 2") return { model: "clef" };
      return { answers };
    });
    const result = await handleClassify(request(body({ items: items(3) })), fake.ai);
    expect(result.body).toEqual({
      ok: true,
      results: [
        { id: "1", error: "3040: out of capacity" },
        { id: "2", error: "Workers AI の応答に answers が無い" },
        { id: "3", answers },
      ],
    });
  });

  test("同時に呼ぶのは6件まで", async () => {
    const fake = fakeAi(async () => {
      await Bun.sleep(5);
      return { answers };
    });
    await handleClassify(request(body({ items: items(20) })), fake.ai);
    expect(fake.calls).toHaveLength(20);
    expect(fake.peak()).toBe(6);
  });

  test("期限を過ぎたら、終わらない件と残りの件を error にして返し、残りは呼ばない", async () => {
    const fake = fakeAi((text) => (text === "post 1" ? Promise.resolve({ answers }) : new Promise(() => {})));
    const input = body({ items: items(5) }) as ClassifyInput;
    const results = await classifyItems(fake.ai, input, { concurrency: 2, deadlineMs: 30 });
    expect(results.map((r) => "error" in r)).toEqual([false, true, true, true, true]);
    expect(fake.calls).toHaveLength(3);
  });

  test.each([
    ["JSON でない", "{", "invalid_json"],
    ["ほかのモデル", body({ model: "@cf/cloudflare/clef-flash" }), "invalid"],
    ["items が空", body({ items: [] }), "invalid"],
    ["items が21件", body({ items: items(21) }), "invalid"],
    ["state が文字列", body({ items: [{ id: "1", state: "text" }] }), "invalid"],
    ["questions が空", body({ questions: {} }), "invalid"],
    ["questions が無い", body({ questions: undefined }), "invalid"],
  ])("形の誤り（%s）は 400 で、AI を呼ばない", async (_, value, error) => {
    const fake = fakeAi();
    const result = await handleClassify(request(value), fake.ai);
    expect(result.status).toBe(400);
    expect(result.body).toMatchObject({ ok: false, error });
    expect(fake.calls).toHaveLength(0);
  });

  test("本文が 1,000,000 バイトを超えたら 413", async () => {
    const big = body({ items: [{ id: "1", state: { text: "x".repeat(1_000_000) } }] });
    expect((await handleClassify(request(big), fakeAi().ai)).status).toBe(413);
  });

  test("AI の binding が無いときは 503", async () => {
    expect(await handleClassify(request(body()), undefined)).toEqual({
      status: 503,
      body: { ok: false, error: "ai_unavailable" },
    });
  });
});
