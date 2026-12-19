import { describe, expect, test } from "bun:test";
import { escapeLike, matchTopics } from "../src/search";
import { atomFeed, issueMarkdown, llmsTxt } from "../src/text";
import { sampleIssue } from "./sample";

const origin = "https://news.example.com";

describe("issueMarkdown", () => {
  test("トピックごとに見出し、所感、ポスト、ソースを出し、空の欄は出さない", () => {
    const md = issueMarkdown(sampleIssue(), origin);
    expect(md.startsWith("# XおすすめTLの技術トレンド 2026-12-19 10:01\n")).toBe(true);
    expect(md).toContain(`- URL: ${origin}/issues/2026-12-19-1001`);
    expect(md).toContain("## 1. Node.js 26 の <JSON.parse> & 脆弱性");
    expect(md).toContain("**AIの所感**: 所感の本文");
    expect(md).toContain("- [@example](https://x.com/example/status/1) 1行の 本文");
    expect(md).toContain("- <https://example.com/a?b=1&c=2>");
    const second = md.slice(md.indexOf("## 2. 二つ目"));
    expect(second).not.toContain("AIの所感");
    expect(second).not.toContain("主要ツイート");
  });

  test("英語の号は英語の見出しにする", () => {
    expect(issueMarkdown(sampleIssue({ language: "en" }), origin)).toContain("**AI's take**: ");
  });
});

describe("atomFeed", () => {
  test("XML の特殊文字を逃がし、号ごとに entry を出す", () => {
    const xml = atomFeed([sampleIssue()], origin, "2026-12-19T01:01:28.000Z");
    expect(xml).toContain("<entry>");
    expect(xml).toContain(`<id>${origin}/issues/2026-12-19-1001</id>`);
    expect(xml).toContain("<published>2026-12-19T01:01:28.000Z</published>");
    expect(xml).not.toContain("<JSON.parse>");
    expect(xml).toContain("&lt;JSON.parse&gt; &amp; 脆弱性");
    expect(xml).toContain("b=1&amp;amp;c=2");
  });
});

describe("llmsTxt", () => {
  test("号の Markdown への行を新しい順に出す", () => {
    const txt = llmsTxt(
      [
        { id: "2026-12-19-1001", sentAt: "", subject: "", title: "", topicCount: 2, topicTitles: ["a", "b"] },
        { id: "2026-12-18-2001", sentAt: "", subject: "", title: "", topicCount: 1, topicTitles: ["c"] },
      ],
      origin,
    );
    expect(txt.startsWith("# x-tl-digest\n")).toBe(true);
    const first = txt.indexOf(`${origin}/issues/2026-12-19-1001.md`);
    const second = txt.indexOf(`${origin}/issues/2026-12-18-2001.md`);
    expect(first).toBeGreaterThan(0);
    expect(second).toBeGreaterThan(first);
  });
});

describe("search", () => {
  test("LIKE の特殊文字を逃がす", () => {
    expect(escapeLike("100%_\\")).toBe("100\\%\\_\\\\");
  });

  test("見出し、要約、所感に語を含むトピックだけ返す", () => {
    expect(matchTopics(sampleIssue(), "NODE").map((t) => t.index)).toEqual([0]);
    expect(matchTopics(sampleIssue(), "所感の").map((t) => t.index)).toEqual([0]);
    expect(matchTopics(sampleIssue(), "1行の")).toEqual([]);
  });
});
