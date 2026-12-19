import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { createTestEnv, type TestEnv } from "void/testing";
import { SEARCH_MAX_LENGTH } from "../src/limits";
import { searchIssues, upsertIssue } from "../src/store";
import { sampleIssue } from "./sample";

describe("号をまたぐ文字列検索", () => {
  let env: TestEnv;
  const issue = sampleIssue();
  const long = "語".repeat(SEARCH_MAX_LENGTH);
  issue.topics[1].summary = long;

  beforeAll(async () => {
    env = await createTestEnv();
    await env.run(() => upsertIssue(issue));
  });
  afterAll(() => env.dispose());

  test("上限まで日本語を入れても検索できる", async () => {
    expect(await env.run(() => searchIssues(long))).toEqual([issue]);
    expect(await env.run(() => searchIssues("a".repeat(SEARCH_MAX_LENGTH)))).toEqual([]);
  });

  test("大文字小文字を区別せず、% と _ はそのまま探す", async () => {
    expect(await env.run(() => searchIssues("NODE"))).toEqual([issue]);
    expect(await env.run(() => searchIssues("100% の_"))).toEqual([issue]);
    expect(await env.run(() => searchIssues("N_de"))).toEqual([]);
    expect(await env.run(() => searchIssues("N%e"))).toEqual([]);
  });
});
