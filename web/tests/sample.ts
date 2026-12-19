import type { Issue } from "../src/issue";

export function sampleIssue(overrides: Partial<Issue> = {}): Issue {
  return {
    id: "2026-12-19-1001",
    sent_at: "2026-12-19T10:01:28+09:00",
    subject: "XおすすめTLの技術トレンド 12/19 10:01（2トピック）",
    title: "XおすすめTLの技術トレンド",
    stats: "取得 7回・623件（新規 436件）→ 判定通過 110件 → 2トピック",
    language: "ja",
    source: "gmail",
    topics: [
      {
        title: "Node.js 26 の <JSON.parse> & 脆弱性",
        url: "https://x.com/example/status/1",
        summary: "要約の本文。100% の_テスト",
        take: "所感の本文",
        posts: [{ author: "example", url: "https://x.com/example/status/1", text: "1行の\n本文" }],
        sources: ["https://example.com/a?b=1&c=2"],
        keywords: [],
      },
      {
        title: "二つ目",
        url: "https://x.com/example/status/2",
        summary: "",
        take: "",
        posts: [],
        sources: [],
        keywords: [],
      },
    ],
    ...overrides,
  };
}
