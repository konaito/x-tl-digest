import { describe, expect, test } from "bun:test";
import { FrontPage, IssuePage } from "../src/ui";
import { sampleIssue } from "./sample";

const morning = sampleIssue();
const evening = sampleIssue({ id: "2026-12-19-2001", sent_at: "2026-12-19T11:01:00Z" });

describe("号の目次と日付", () => {
  test("同じ日の2号を区別し、目次はそれぞれ同じ号の本文に飛ぶ", async () => {
    const html = await FrontPage({ issues: [evening, morning], keywords: [] }).toString();
    const links = Array.from(html.matchAll(/href="#([^"]+-t\d+)"/g), (match) => match[1]);
    const ids = Array.from(html.matchAll(/<article [^>]*id="([^"]+)"/g), (match) => match[1]);
    expect(links).toEqual([evening, morning].flatMap((issue) => issue.topics.map((_, i) => `${issue.id}-t${i + 1}`)));
    expect(links).toEqual(ids);
    expect(html).toContain(`href="#${morning.id}"`);
    expect(html).toContain(`href="#${evening.id}"`);
  });

  test("号のページは従来の短いリンクを使い、朝刊と夕刊を日本時間で分ける", async () => {
    for (const [issue, label] of [[morning, "朝刊"], [evening, "夕刊"]] as const) {
      const html = await IssuePage({ issue }).toString();
      expect(html).toContain(label);
      expect(html).toContain('href="#t1"');
      expect(html).toContain('id="t1"');
      expect(html).toContain("&lt;JSON.parse&gt;");
      expect(html).not.toContain("<JSON.parse>");
    }
  });

  test("英語の見出しの下で投稿とソースの件数を単数形で表示する", async () => {
    const html = await FrontPage({ issues: [sampleIssue({ language: "en" })], keywords: [] }).toString();
    expect(html).toContain("1 post · 1 source");
  });

  test("最新号が1つなら他の号へのジャンプを出さない", async () => {
    const html = await FrontPage({ issues: [morning], keywords: [] }).toString();
    expect(html).not.toContain("前の号へ");
    expect(html).not.toContain("最新号へ");
  });
});
