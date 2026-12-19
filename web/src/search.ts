import type { Issue } from "./issue";

const SNIPPET_LENGTH = 120;

export function escapeLike(value: string): string {
  return value.replace(/[\\%_]/g, (c) => `\\${c}`);
}

export function snippet(text: string): string {
  return text.length > SNIPPET_LENGTH ? `${text.slice(0, SNIPPET_LENGTH)}…` : text;
}

export function matchTopics(issue: Issue, query: string): { index: number; title: string; summary: string }[] {
  const needle = query.toLowerCase();
  return issue.topics.flatMap((topic, index) =>
    [topic.title, topic.summary, topic.take].join("\n").toLowerCase().includes(needle)
      ? [{ index, title: topic.title, summary: snippet(topic.summary) }]
      : [],
  );
}
