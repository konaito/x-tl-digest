import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { render } from "../scripts/word-icons";
import { type FrontTopic, groupByWord, sameDayIssues, smallPostImage, thumbnailOf, wholeIssues } from "../src/front";
import { FrontPage } from "../src/ui";
import { markText, wordIcon } from "../src/word-mark";
import { ICONS } from "../src/word-icons";
import { sampleIssue } from "./sample";

function row(issueId: string, topic: number, keywords: string[], extra: Partial<FrontTopic> = {}): FrontTopic {
  return { issueId, topic, title: `${issueId} の ${topic}`, summary: "要約。", keywords, postImages: [], ...extra };
}

const ranked = [
  { keyword: "Anthropic", count: 5 },
  { keyword: "Claude Code", count: 4 },
  { keyword: "Rust", count: 2 },
  { keyword: "Unused", count: 1 },
];

describe("groupByWord", () => {
  test("トピックを、持っている語のうち先に書かれた上位の語の欄に1回だけ入れる", () => {
    const topics = [
      row("2026-12-19-2001", 1, ["Claude Code", "Anthropic"]),
      row("2026-12-19-2001", 2, ["Lean", "anthropic"]),
      row("2026-12-19-1001", 1, ["Lean", "pstack"]),
      row("2026-12-19-1001", 2, []),
      row("2026-12-18-2001", 1, ["RUST"]),
    ];
    const front = groupByWord(topics, ranked);
    expect(front.sections.map((s) => [s.keyword, s.topics.map((t) => `${t.issueId}#${t.topic}`)])).toEqual([
      ["Anthropic", ["2026-12-19-2001#2"]],
      ["Claude Code", ["2026-12-19-2001#1"]],
      ["Rust", ["2026-12-18-2001#1"]],
    ]);
    expect(front.others.map((t) => `${t.issueId}#${t.topic}`)).toEqual(["2026-12-19-1001#1", "2026-12-19-1001#2"]);
    expect(front.sections.map((s) => s.anchor)).toEqual(["w1", "w2", "w3"]);
  });
});

describe("サムネの選び方", () => {
  test("og:image を先に使い、無ければ投稿の最初の画像を小さい版で使う", () => {
    const post = "https://pbs.twimg.com/media/ABC.jpg";
    expect(thumbnailOf(row("2026-12-19-2001", 1, [], { thumb: "https://example.com/og.png", postImages: [post] }))).toBe("https://example.com/og.png");
    expect(thumbnailOf(row("2026-12-19-2001", 1, [], { postImages: [post] }))).toBe(`${post}?name=small`);
    expect(thumbnailOf(row("2026-12-19-2001", 1, []))).toBeUndefined();
  });

  test("クエリ付きと /media/ 以外の投稿の画像はそのまま使う", () => {
    expect(smallPostImage("https://pbs.twimg.com/media/ABC?format=jpg&name=large")).toBe("https://pbs.twimg.com/media/ABC?format=jpg&name=large");
    expect(smallPostImage("https://pbs.twimg.com/ext_tw_video_thumb/1/pu/img/X.jpg")).toBe("https://pbs.twimg.com/ext_tw_video_thumb/1/pu/img/X.jpg");
  });
});

describe("語の印", () => {
  test("同じ照合キーの語と、決めた接頭の語にアイコンを当てる", () => {
    expect(wordIcon("Claude Opus")).toBe(ICONS["lobe/claude"]);
    expect(wordIcon("GPT Astra")).toBe(ICONS["lobe/openai"]);
    expect(wordIcon("Gemini CLI")).toBe(ICONS["lobe/geminicli"]);
    expect(wordIcon("Gemini Neon")).toBe(ICONS["lobe/gemini"]);
    expect(wordIcon("ＣＬＡＵＤＥ")).toBe(ICONS["lobe/claude"]);
    expect(wordIcon("Cloudflare Workers")).toBe(ICONS["si/cloudflareworkers"]);
    expect(wordIcon("Muse Glimmer")).toBe(ICONS["lobe/muse"]);
    expect(wordIcon("Muse")?.title).toBe("Muse");
  });

  test("個別のライセンスのあるアイコンと取り違えやすい語には当てない", () => {
    for (const word of ["Rust", "PHP", "Android", "webpack", "Hermes", "/loop", "Pi", "Lean"]) expect(wordIcon(word)).toBeUndefined();
  });

  test("アイコンの無い語は先頭の2文字を印にする", () => {
    expect(markText("T3 Code")).toBe("T3");
    expect(markText("AGENTS.md")).toBe("AG");
    expect(markText("生成AI")).toBe("生成");
  });

  test("src/word-icons.ts は scripts/word-icons.ts の出力と同じ", () => {
    expect(readFileSync(join(import.meta.dir, "..", "src", "word-icons.ts"), "utf8")).toBe(render());
  });
});

describe("wholeIssues", () => {
  const rows = [row("c", 1, []), row("c", 2, []), row("b", 1, []), row("a", 1, []), row("a", 2, [])];

  test("上限より少なければそのまま返す", () => {
    expect(wholeIssues(rows, 6)).toBe(rows);
  });

  test("上限に当たったら、途中で切れたかもしれない最後の号を丸ごと外す", () => {
    expect(wholeIssues(rows, 5).map((r) => `${r.issueId}#${r.topic}`)).toEqual(["c#1", "c#2", "b#1"]);
    expect(wholeIssues(rows.slice(0, 4), 4).map((r) => r.issueId)).toEqual(["c", "c", "b"]);
  });
});

describe("当日の号", () => {
  test("先頭の号と日本時間の日付が同じ号だけを、新しい順のまま残す", () => {
    const ids = ["2026-12-19-2001", "2026-12-19-1001", "2026-12-18-2001", "2026-12-18-1001"];
    expect(sameDayIssues(ids.map((id) => sampleIssue({ id }))).map((issue) => issue.id)).toEqual(ids.slice(0, 2));
    expect(sameDayIssues([sampleIssue({ id: ids[2] })]).map((issue) => issue.id)).toEqual([ids[2]]);
    expect(sameDayIssues([])).toEqual([]);
  });
});

function frontSummaries(page: string): [string, string | null][] {
  return Array.from(page.matchAll(/<section class="latest" id="([^"]+)"[\s\S]*?<\/section>/g), ([section, id]) =>
    Array.from(section.matchAll(/<article class="latest-topic" data-topic="(\d+)"[\s\S]*?<\/article>/g), ([article, n]): [string, string | null] => [
      `${id}#${n}`,
      article.match(/data-role="summary">([^<]*)<\/p>/)?.[1] ?? null,
    ]),
  ).flat();
}

describe("トップ", () => {
  const latest = sampleIssue({ id: "2026-12-19-2001", sent_at: "2026-12-19T11:01:00Z" });
  const morning = sampleIssue();
  const longSummary = `${"切らずに出す長い要約の文。".repeat(12)}最後の文まで出る。`;
  morning.topics[1].summary = longSummary;
  const topics = [
    row(latest.id, 1, ["Claude Code"], { thumb: "https://example.com/og.png" }),
    row(latest.id, 2, [], { postImages: ["https://pbs.twimg.com/media/A.jpg", "https://pbs.twimg.com/media/B.jpg"] }),
    row("2026-12-19-1001", 1, ["Anthropic", "Claude Code"]),
    row("2026-12-19-1001", 2, ["Lean"]),
  ];

  async function html() {
    return FrontPage({ today: [latest], keywords: ranked, topics }).toString();
  }

  test("当日の号を全部、新しい順に先頭の欄に出し、各号の1つ目のトピックを大きく出す", async () => {
    const page = await FrontPage({ today: [latest, morning], keywords: ranked, topics }).toString();
    const ids = Array.from(page.matchAll(/data-role="front-issue" data-issue-id="([^"]+)"/g), (m) => m[1]);
    expect(ids).toEqual([latest.id, morning.id]);
    expect(page).toContain('data-role="front-issues" data-count="2"');
    expect(Array.from(page.matchAll(/<article class="latest-topic" data-topic="(\d+)" data-lead="true"/g), (m) => m[1])).toEqual(["1", "1"]);
    expect(page.indexOf('data-role="push"')).toBeGreaterThan(page.indexOf(`data-issue-id="${morning.id}"`));
  });

  test("当日の号の全トピックで要約を切らずに出し、空の要約には段落を出さない", async () => {
    const page = await FrontPage({ today: [latest, morning], keywords: ranked, topics }).toString();
    expect(longSummary.length).toBeGreaterThan(150);
    expect(frontSummaries(page)).toEqual([
      [`${latest.id}#1`, latest.topics[0].summary],
      [`${latest.id}#2`, null],
      [`${morning.id}#1`, morning.topics[0].summary],
      [`${morning.id}#2`, longSummary],
    ]);
  });

  test("当日の号のトピックも、語の欄かそのほかの欄に1回ずつ出る", async () => {
    const page = await FrontPage({ today: [latest, morning], keywords: ranked, topics }).toString();
    const refs = Array.from(page.matchAll(/data-role="word-topic" data-issue-id="([^"]+)" data-topic="(\d+)"/g), (m) => `${m[1]}#${m[2]}`);
    expect(refs.sort()).toEqual(topics.map((t) => `${t.issueId}#${t.topic}`).sort());
  });

  test("全部のトピックが語の欄かそのほかの欄に1回ずつ出る", async () => {
    const page = await html();
    const refs = Array.from(page.matchAll(/data-role="word-topic" data-issue-id="([^"]+)" data-topic="(\d+)"/g), (m) => `${m[1]}#${m[2]}`);
    expect(refs.sort()).toEqual(topics.map((t) => `${t.issueId}#${t.topic}`).sort());
  });

  test("画像は遅延読み込みで、リファラーを送らない", async () => {
    const page = await html();
    const imgs = Array.from(page.matchAll(/<img [^>]*src="https:[^>]*>/g), (m) => m[0]);
    expect(imgs.length).toBeGreaterThan(0);
    for (const tag of imgs) {
      expect(tag).toContain('loading="lazy"');
      expect(tag).toContain('referrerpolicy="no-referrer"');
    }
    expect(page).toContain('src="https://example.com/og.png"');
    expect(page).toContain('src="https://pbs.twimg.com/media/A.jpg?name=small"');
  });

  test("目次の語のリンクは、ページの中にある欄に飛ぶ", async () => {
    const page = await html();
    const links = Array.from(page.matchAll(/class="keyword-row" href="#([^"]+)"/g), (m) => m[1]);
    expect(links).toEqual(["w1", "w2", "w-other"]);
    for (const id of links) expect(page).toContain(`id="${id}"`);
  });

  test("最新の号を先頭に置き、トピックは号のページの #tN に飛ぶ", async () => {
    const page = await html();
    expect(page.indexOf('data-role="front-issue"')).toBeLessThan(page.indexOf('data-role="word-front"'));
    expect(page).toContain(`href="/issues/${latest.id}#t1" data-role="topic-link"`);
    expect(page).toContain(`href="/issues/${latest.id}#t2" data-role="topic-link"`);
  });

  test("通知の欄は当日の号の直後に置き、語の欄の中に入れない", async () => {
    const page = await FrontPage({ today: [latest, morning], keywords: ranked, topics }).toString();
    const push = page.indexOf('data-role="push"');
    expect(push).toBeGreaterThan(page.lastIndexOf('data-role="go-deeper"'));
    expect(push).toBeLessThan(page.indexOf('data-role="word-front"'));
  });

  test("最新の号で画像の無いトピックには、空の画像の枠を出さない", async () => {
    const withWords = { ...latest, topics: latest.topics.map((topic, i) => ({ ...topic, keywords: [i === 0 ? "Claude Code" : "Rust"] })) };
    const page = await FrontPage({ today: [withWords], keywords: ranked, topics: [row(latest.id, 1, ["Claude Code"]), row(latest.id, 2, ["Rust"])] }).toString();
    const items = Array.from(page.matchAll(/<article class="latest-topic"[\s\S]*?<\/article>/g), (m) => m[0]);
    expect(items).toHaveLength(2);
    for (const item of items) {
      expect(item).toContain('data-role="topic-link"');
      expect(item).not.toContain('class="thumb');
    }
  });

  test("全部の号を並べたときは号の数だけを書き、上限で切ったときは全体の号の数とバックナンバーを書く", async () => {
    const all = await FrontPage({ today: [latest], keywords: ranked, topics, issueTotal: 2 }).toString();
    expect(all).toContain("2号の4トピックを");
    expect(all).toContain('data-issue-total="2"');
    expect(all).not.toContain("バックナンバーから読めます");
    const cut = await FrontPage({ today: [latest], keywords: ranked, topics, issueTotal: 130 }).toString();
    expect(cut).toContain("直近2号（全130号）の4トピックを");
    expect(cut).toContain("それより前の号はバックナンバーから読めます。");
  });

  test("号が無いときは空の印を出す", async () => {
    const page = await FrontPage({ today: [], keywords: [], topics: [] }).toString();
    expect(page).toContain('data-role="empty"');
    expect(page).not.toContain('data-role="word-section"');
  });
});
