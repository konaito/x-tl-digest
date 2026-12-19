import { type Issue, issueTime, keywordKey } from "./issue";
import type { KeywordCount } from "./store";

export type FrontTopic = {
  issueId: string;
  topic: number;
  title: string;
  summary: string;
  keywords: string[];
  thumb?: string;
  postImages: string[];
};

export type WordSection = { keyword: string; count: number; anchor: string; topics: FrontTopic[] };
export type WordFront = { sections: WordSection[]; others: FrontTopic[] };

export function sameDayIssues(newestFirst: Issue[]): Issue[] {
  const day = newestFirst[0] && issueTime(newestFirst[0].id).date;
  return newestFirst.filter((issue) => issueTime(issue.id).date === day);
}

export function wholeIssues(rows: FrontTopic[], limit: number): FrontTopic[] {
  if (rows.length < limit) return rows;
  const cut = rows[rows.length - 1].issueId;
  return rows.filter((row) => row.issueId !== cut);
}

export function groupByWord(topics: FrontTopic[], ranked: KeywordCount[]): WordFront {
  const sections = ranked.map((item, i) => ({ keyword: item.keyword, count: item.count, anchor: `w${i + 1}`, topics: [] as FrontTopic[] }));
  const byKey = new Map(sections.map((section) => [keywordKey(section.keyword), section]));
  const others: FrontTopic[] = [];
  for (const topic of topics) {
    const home = topic.keywords.map((keyword) => byKey.get(keywordKey(keyword))).find(Boolean);
    if (home) home.topics.push(topic);
    else others.push(topic);
  }
  return { sections: sections.filter((section) => section.topics.length > 0), others };
}

const POST_IMAGE_PATH = "/media/";

export function smallPostImage(url: string): string {
  const parsed = new URL(url);
  if (!parsed.pathname.startsWith(POST_IMAGE_PATH) || parsed.search) return url;
  parsed.searchParams.set("name", "small");
  return parsed.toString();
}

export function thumbnailOf(topic: FrontTopic): string | undefined {
  if (topic.thumb) return topic.thumb;
  const first = topic.postImages[0];
  return first ? smallPostImage(first) : undefined;
}
