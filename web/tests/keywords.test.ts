import { afterAll, beforeAll, beforeEach, describe, expect, test } from "bun:test";
import { createTestEnv, type TestEnv } from "void/testing";
import { cleanKeywords, type Issue, keywordKey, parseIssue } from "../src/issue";
import { API_KEYWORDS_DEFAULT, API_KEYWORDS_MAX, KEYWORD_PAGE_MAX, apiKeywordLimit, keywordPage } from "../src/limits";
import { getIssue, keywordIndex, keywordTopics, latestIssues, topKeywords, upsertIssue } from "../src/store";
import { archiveRedirect, keywordPath } from "../src/text";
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

function accepted(input: unknown): { issue: Issue; keywordsDropped: number } {
  const result = parseIssue(input);
  if (!result.ok) throw new Error(JSON.stringify(result.problems));
  return result;
}

function withTopicKeywords(id: string, sentAt: string, keywords: unknown[][]): unknown {
  const base = sampleIssue({ id, sent_at: sentAt });
  return { ...base, topics: base.topics.map((topic, i) => ({ ...topic, keywords: keywords[i] ?? [] })) };
}

async function store(input: unknown) {
  return t.run(() => upsertIssue(accepted(input).issue));
}

async function keywordRows(issueId: string) {
  const { results } = await database()
    .prepare("SELECT topic, keyword, key FROM topic_keywords WHERE issue_id = ?1 ORDER BY topic, key")
    .bind(issueId)
    .all();
  return results;
}

function withoutKeywords(): unknown {
  const input = sampleIssue() as unknown as { topics: Record<string, unknown>[] };
  for (const topic of input.topics) delete topic.keywords;
  return input;
}

function paramOf(path: string): string {
  return new URL(path, "https://news.example").searchParams.get("k") ?? "";
}

describe("keywords の受け取り", () => {
  test("keywords のキーが無い号を通し、どのトピックも [] になる", () => {
    const { issue, keywordsDropped } = accepted(withoutKeywords());
    expect(issue.topics.map((topic) => topic.keywords)).toEqual([[], []]);
    expect(keywordsDropped).toBe(0);
  });

  test("配列でない keywords は形の誤りとして断る", () => {
    for (const keywords of ["Node.js", { a: 1 }, 1]) {
      const input = sampleIssue() as unknown as { topics: Record<string, unknown>[] };
      input.topics[0].keywords = keywords;
      const result = parseIssue(input);
      expect(result.ok).toBe(false);
      if (!result.ok) expect(result.problems.map((p) => p.path)).toEqual(["topics.0.keywords"]);
    }
  });

  test("取り決めに合わない語を捨て、捨てた数を返す", () => {
    const long = "a".repeat(41);
    const input = withTopicKeywords("2026-12-19-1001", "2026-12-19T10:01:28+09:00", [
      ["  Node.js ", "node.js", 3, "", "   ", long, "a".repeat(40), "CI/CD", "C++", "C#", "Rust"],
    ]);
    const { issue, keywordsDropped } = accepted(input);
    expect(issue.topics[0].keywords).toEqual(["Node.js", "a".repeat(40), "CI/CD", "C++", "C#"]);
    expect(keywordsDropped).toBe(6);
  });

  test("照合キーは NFKC と小文字と空白で寄せる", () => {
    expect(keywordKey("  Ｃｌａｕｄｅ　 Code ")).toBe("claude code");
    expect(keywordKey("CI/CD")).toBe("ci/cd");
    expect(cleanKeywords(["Claude Code", "claude  code", "ＣＬＡＵＤＥ ＣＯＤＥ"])).toEqual({ keywords: ["Claude Code"], dropped: 2 });
  });
});

describe("語の表", () => {
  test("keywords の無い号も入り、語の表には行ができない", async () => {
    expect(await store(withoutKeywords())).toEqual({ created: true });
    expect(await keywordRows("2026-12-19-1001")).toEqual([]);
    expect(await t.run(() => topKeywords(10))).toEqual([]);
  });

  test("上書きでその号の語だけが入れ替わる", async () => {
    await store(withTopicKeywords("2026-12-19-1001", "2026-12-19T10:01:28+09:00", [["Node.js", "OIDC"], ["Rust"]]));
    await store(withTopicKeywords("2026-12-19-2001", "2026-12-19T20:01:00+09:00", [["Node.js"]]));
    expect(await store(withTopicKeywords("2026-12-19-1001", "2026-12-19T10:01:28+09:00", [["Node.js"], ["Go"]]))).toEqual({ created: false });
    expect(await keywordRows("2026-12-19-1001")).toEqual([
      { topic: 1, keyword: "Node.js", key: "node.js" },
      { topic: 2, keyword: "Go", key: "go" },
    ]);
    expect(await keywordRows("2026-12-19-2001")).toEqual([{ topic: 1, keyword: "Node.js", key: "node.js" }]);
    expect(await t.run(() => topKeywords(10))).toEqual([
      { keyword: "Node.js", count: 2 },
      { keyword: "Go", count: 1 },
    ]);
  });

  test("保存した号の JSON に整えた keywords が入る", async () => {
    await store(withTopicKeywords("2026-12-19-1001", "2026-12-19T10:01:28+09:00", [[" Node.js ", "node.js"]]));
    const issue = await t.run(() => getIssue("2026-12-19-1001"));
    expect(issue?.topics.map((topic) => topic.keywords)).toEqual([["Node.js"], []]);
  });

  test("keywords のキーが無い古い body も読める", async () => {
    const old = withoutKeywords();
    await database()
      .prepare(
        `INSERT INTO issues (id, sent_at, subject, title, stats, language, source, topic_count, topic_titles, search_text, body, created_at, updated_at)
         VALUES ('2026-12-19-1001', '2026-12-19T10:01:28+09:00', 's', 't', '', 'ja', 'gmail', 2, '[]', '', ?1, 'x', 'x')`,
      )
      .bind(JSON.stringify(old))
      .run();
    const issue = await t.run(() => getIssue("2026-12-19-1001"));
    expect(issue?.topics.map((topic) => topic.keywords)).toEqual([[], []]);
    const latest = await t.run(() => latestIssues(2));
    expect(latest[0].topics.map((topic) => topic.keywords)).toEqual([[], []]);
  });
});

describe("語ごとのトピック", () => {
  test("記号入りの語をリンクの k から引き戻せる", async () => {
    await store(withTopicKeywords("2026-12-19-1001", "2026-12-19T10:01:28+09:00", [["Node.js", "CI/CD", "C++"], ["C#", "CI/CD"]]));
    for (const keyword of ["Node.js", "CI/CD", "C++", "C#"]) {
      const found = await t.run(() => keywordTopics(paramOf(keywordPath(keyword)), 100));
      expect(found?.keyword).toBe(keyword);
    }
    const cicd = await t.run(() => keywordTopics(paramOf(keywordPath("CI/CD")), 100));
    expect(cicd?.topics.map((topic) => [topic.issueId, topic.topic, topic.title])).toEqual([
      ["2026-12-19-1001", 1, "Node.js 26 の <JSON.parse> & 脆弱性"],
      ["2026-12-19-1001", 2, "二つ目"],
    ]);
    expect(cicd?.total).toBe(2);
  });

  test("新しい号が先、表記が割れたら多い方、同数なら新しい号の表記", async () => {
    await store(withTopicKeywords("2026-12-18-1001", "2026-12-18T10:01:00+09:00", [["claude code"], ["claude code"]]));
    await store(withTopicKeywords("2026-12-19-1001", "2026-12-19T10:01:28+09:00", [["Claude Code"]]));
    await store(withTopicKeywords("2026-12-19-2001", "2026-12-19T20:01:00+09:00", [["Claude Code"]]));
    const found = await t.run(() => keywordTopics("CLAUDE CODE", 100));
    expect(found?.topics.map((topic) => `${topic.issueId}#t${topic.topic}`)).toEqual([
      "2026-12-19-2001#t1",
      "2026-12-19-1001#t1",
      "2026-12-18-1001#t1",
      "2026-12-18-1001#t2",
    ]);
    expect(found?.keyword).toBe("Claude Code");
    expect(found?.total).toBe(4);

    await store(withTopicKeywords("2026-12-17-1001", "2026-12-17T10:01:00+09:00", [["Go"], ["GO"]]));
    expect((await t.run(() => keywordTopics("go", 100)))?.keyword).toBe("GO");
  });

  test("知らない語と空の語は undefined", async () => {
    await store(withTopicKeywords("2026-12-19-1001", "2026-12-19T10:01:28+09:00", [["Node.js"]]));
    expect(await t.run(() => keywordTopics("Deno", 100))).toBeUndefined();
    expect(await t.run(() => keywordTopics("   ", 100))).toBeUndefined();
  });

  test("limit で切っても total は全部の数で、offset で続きを読める", async () => {
    await store(withTopicKeywords("2026-12-19-1001", "2026-12-19T10:01:28+09:00", [["Node.js"], ["Node.js"]]));
    const found = await t.run(() => keywordTopics("node.js", 1));
    expect(found?.topics.map((topic) => topic.topic)).toEqual([1]);
    expect(found?.total).toBe(2);
    const next = await t.run(() => keywordTopics("node.js", 1, 1));
    expect(next?.topics.map((topic) => topic.topic)).toEqual([2]);
  });
});

describe("語の一覧", () => {
  test("件数の多い順、同数は語の順で、limit で切る", async () => {
    await store(withTopicKeywords("2026-12-19-1001", "2026-12-19T10:01:28+09:00", [["Rust", "Go"], ["Rust", "Deno"]]));
    expect(await t.run(() => topKeywords(10))).toEqual([
      { keyword: "Rust", count: 2 },
      { keyword: "Deno", count: 1 },
      { keyword: "Go", count: 1 },
    ]);
    expect(await t.run(() => topKeywords(1))).toEqual([{ keyword: "Rust", count: 2 }]);
    expect(await t.run(() => keywordIndex(2))).toEqual({
      keywords: [
        { keyword: "Rust", count: 2 },
        { keyword: "Deno", count: 1 },
      ],
      total: 3,
    });
    expect(await t.run(() => keywordIndex(2, 2))).toEqual({ keywords: [{ keyword: "Go", count: 1 }], total: 3 });
  });

  test("同数の語は大文字と小文字を区別しない照合キーの順", async () => {
    await store(withTopicKeywords("2026-12-19-1001", "2026-12-19T10:01:28+09:00", [["Anthropic", "agent", "Zod", "bun"]]));
    expect((await t.run(() => topKeywords(10))).map((item) => item.keyword)).toEqual(["agent", "Anthropic", "bun", "Zod"]);
  });
});

describe("経路の決まり", () => {
  test("/?before= の行き先", () => {
    expect(archiveRedirect(undefined)).toBeUndefined();
    expect(archiveRedirect("2026-12-19-1001")).toBe("/archive?before=2026-12-19-1001");
    expect(archiveRedirect("bad")).toBe("/archive");
    expect(archiveRedirect("")).toBe("/archive");
  });

  test("/api/keywords の limit を 1〜500 に丸める", () => {
    expect(apiKeywordLimit(undefined)).toBe(API_KEYWORDS_DEFAULT);
    expect(apiKeywordLimit("abc")).toBe(API_KEYWORDS_DEFAULT);
    expect(apiKeywordLimit("")).toBe(API_KEYWORDS_DEFAULT);
    expect(apiKeywordLimit("0")).toBe(1);
    expect(apiKeywordLimit("-3")).toBe(1);
    expect(apiKeywordLimit("7")).toBe(7);
    expect(apiKeywordLimit("1000")).toBe(API_KEYWORDS_MAX);
  });

  test("/keywords の page は 1 から上限まで", () => {
    expect(keywordPage(undefined)).toBe(1);
    expect(keywordPage("0")).toBe(1);
    expect(keywordPage("2.5")).toBe(1);
    expect(keywordPage("x")).toBe(1);
    expect(keywordPage("3")).toBe(3);
    expect(keywordPage("100000")).toBe(KEYWORD_PAGE_MAX);
  });

  test("語のリンクは + と # と / を壊さない", () => {
    expect(keywordPath("C++")).toBe("/keywords?k=C%2B%2B");
    expect(keywordPath("C#")).toBe("/keywords?k=C%23");
    expect(keywordPath("CI/CD")).toBe("/keywords?k=CI%2FCD");
    expect(paramOf(keywordPath("Claude Code"))).toBe("Claude Code");
  });
});
