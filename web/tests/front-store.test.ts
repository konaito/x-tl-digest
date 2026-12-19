import { afterAll, beforeAll, beforeEach, describe, expect, test } from "bun:test";
import { createTestEnv, type TestEnv } from "void/testing";
import { parseIssue } from "../src/issue";
import { FRONT_TOPICS, frontTopics, issueTotal, upsertIssue } from "../src/store";
import { sampleIssue } from "./sample";

let t: TestEnv;
beforeAll(async () => {
  t = await createTestEnv();
});
beforeEach(() => t.reset());
afterAll(() => t.dispose());

function database(): D1Database {
  return t.env.DB as D1Database;
}

async function store(input: unknown) {
  const result = parseIssue(input);
  if (!result.ok) throw new Error(JSON.stringify(result.problems));
  const issue = result.issue;
  await t.run(() => upsertIssue(issue));
}

async function image(url: string, imageUrl: string | null, status: string) {
  await database()
    .prepare("INSERT INTO source_images (url, image_url, status, attempts, checked_at) VALUES (?1, ?2, ?3, 1, '2026-12-20T00:00:00Z')")
    .bind(url, imageUrl, status)
    .run();
}

describe("frontTopics", () => {
  test("新しい号から順にトピックを読み、ok の行のうち先に書かれたソースの画像と投稿の画像を付ける", async () => {
    const older = sampleIssue();
    older.topics[0].sources = ["https://a.example/1", "https://a.example/2"];
    older.topics[0].keywords = ["Rust"];
    const newer = sampleIssue({ id: "2026-12-19-2001", sent_at: "2026-12-19T11:01:00Z" });
    newer.topics[0].posts[0].images = ["https://pbs.twimg.com/media/A.jpg", "https://example.com/not.jpg"];
    await store(older);
    await store(newer);
    await image("https://a.example/1", null, "none");
    await image("https://a.example/2", "https://img.example/2.png", "ok");
    const rows = await t.run(() => frontTopics(10, 100));
    expect(rows.map((r) => [r.issueId, r.topic])).toEqual([
      ["2026-12-19-2001", 1],
      ["2026-12-19-2001", 2],
      ["2026-12-19-1001", 1],
      ["2026-12-19-1001", 2],
    ]);
    expect(rows[0].postImages).toEqual(["https://pbs.twimg.com/media/A.jpg"]);
    expect(rows[0].thumb).toBeUndefined();
    expect(rows[2]).toMatchObject({ thumb: "https://img.example/2.png", keywords: ["Rust"], title: older.topics[0].title });
  });

  test("issueTotal は載っている号の数を返す", async () => {
    expect(await t.run(() => issueTotal())).toBe(0);
    await store(sampleIssue());
    await store(sampleIssue({ id: "2026-12-19-2001", sent_at: "2026-12-19T11:01:00Z" }));
    expect(await t.run(() => issueTotal())).toBe(2);
  });

  test("号の数とトピックの数の上限で切る", async () => {
    await store(sampleIssue());
    await store(sampleIssue({ id: "2026-12-19-2001", sent_at: "2026-12-19T11:01:00Z" }));
    expect((await t.run(() => frontTopics(1, 100))).map((r) => r.issueId)).toEqual(["2026-12-19-2001", "2026-12-19-2001"]);
    expect(await t.run(() => frontTopics(10, 3))).toHaveLength(3);
  });

  test("サムネは source_images を url の主キーで引き、status の索引で ok の行をなめない", async () => {
    const { results } = await database().prepare(`EXPLAIN QUERY PLAN ${FRONT_TOPICS}`).bind(120, 1000).all<{ detail: string }>();
    const plan = results.map((r) => r.detail);
    expect(plan).toContain("SEARCH s USING INDEX sqlite_autoindex_source_images_1 (url=?)");
    expect(plan.some((d) => d.includes("source_images_status_checked_idx"))).toBe(false);
  });
});
