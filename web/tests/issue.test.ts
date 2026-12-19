import { describe, expect, test } from "bun:test";
import { isAuthorized, MIN_TOKEN_LENGTH } from "../src/auth";
import { issueIdFromSentAt, issueTime, parseIssue, searchTextOf } from "../src/issue";
import { sampleIssue } from "./sample";

describe("parseIssue", () => {
  test("取り決めの形を通す", () => {
    const result = parseIssue(sampleIssue());
    expect(result.ok).toBe(true);
  });

  test("知らないキーを捨てる", () => {
    const result = parseIssue({ ...sampleIssue(), extra: 1 });
    expect(result.ok && "extra" in result.issue).toBe(false);
  });

  test("id が sent_at の日本時間と違えば断る", () => {
    const result = parseIssue(sampleIssue({ id: "2026-12-19-1002" }));
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.problems.map((p) => p.path)).toEqual(["id"]);
  });

  test("http と https 以外の URL を断る", () => {
    const issue = sampleIssue();
    issue.topics[0].url = "javascript:alert(1)";
    issue.topics[0].sources = ["data:text/html,x"];
    const result = parseIssue(issue);
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.problems.map((p) => p.path).sort()).toEqual(["topics.0.sources.0", "topics.0.url"]);
  });

  test("language と source は決まった値だけ", () => {
    expect(parseIssue(sampleIssue({ language: "fr" as "ja" })).ok).toBe(false);
    expect(parseIssue(sampleIssue({ source: "discord" as "gmail" })).ok).toBe(false);
  });

  test("offset の無い sent_at を断る", () => {
    expect(parseIssue(sampleIssue({ sent_at: "2026-12-19T10:01:00" })).ok).toBe(false);
  });
});

describe("issueIdFromSentAt", () => {
  test("UTC の時刻を日本時間の id にする", () => {
    expect(issueIdFromSentAt("2026-12-18T15:30:59Z")).toBe("2026-12-19-0030");
    expect(issueIdFromSentAt("2026-11-10T01:29:03-05:00")).toBe("2026-11-10-1529");
  });

  test("id から日付と時刻を読む", () => {
    expect(issueTime("2026-12-19-1001")).toEqual({ date: "2026-12-19", time: "10:01", label: "2026-12-19 10:01" });
  });
});

describe("searchTextOf", () => {
  test("見出し、要約、所感を小文字で並べ、ポストの本文は入れない", () => {
    const text = searchTextOf(sampleIssue());
    expect(text).toContain("node.js 26");
    expect(text).toContain("所感の本文");
    expect(text).not.toContain("1行の");
  });
});

describe("isAuthorized", () => {
  const token = "a".repeat(MIN_TOKEN_LENGTH);

  test("同じ token の Bearer だけ通す", async () => {
    expect(await isAuthorized(`Bearer ${token}`, token)).toBe(true);
    expect(await isAuthorized(`bearer ${token}`, token)).toBe(true);
    expect(await isAuthorized(`Bearer ${token}b`, token)).toBe(false);
    expect(await isAuthorized(token, token)).toBe(false);
    expect(await isAuthorized(undefined, token)).toBe(false);
  });

  test("secret が未設定か短いときは全部断る", async () => {
    expect(await isAuthorized("Bearer undefined", undefined)).toBe(false);
    expect(await isAuthorized("Bearer ", "")).toBe(false);
    expect(await isAuthorized("Bearer short", "short")).toBe(false);
  });
});
