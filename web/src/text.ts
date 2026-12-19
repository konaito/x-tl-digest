import { type Issue, isIssueId, issueTime } from "./issue";
import { FEED_SIZE } from "./limits";
import type { IssueSummary } from "./store";

export const SITE = {
  name: "x-tl-digest",
  description: "X のおすすめ TL から拾った技術トレンドを、1日2回まとめたダイジェストのバックナンバー。人間と AI エージェントの両方が読める。",
  repository: "https://github.com/konaito/x-tl-digest",
};

export const LABELS = {
  ja: { take: "AIの所感", posts: "主要ツイート", sources: "ソース", topics: "トピック", toc: "目次", keywords: "キーワード", goDeeper: "続きを読む", readIssue: "号のページで読む" },
  en: { take: "AI's take", posts: "Key posts", sources: "Sources", topics: "topics", toc: "Contents", keywords: "Keywords", goDeeper: "Go deeper", readIssue: "Read the issue" },
} as const;

export function issuePath(id: string, ext: "" | ".json" | ".md" = ""): string {
  return `/issues/${id}${ext}`;
}

function oneLine(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

export function issueMarkdown(issue: Issue, origin: string): string {
  const label = LABELS[issue.language];
  const lines = [
    `# ${issue.title} ${issueTime(issue.id).label}`,
    "",
    `- URL: ${origin}${issuePath(issue.id)}`,
    `- sent_at: ${issue.sent_at}`,
  ];
  if (issue.stats) lines.push(`- ${issue.stats}`);
  issue.topics.forEach((topic, i) => {
    lines.push("", `## ${i + 1}. ${oneLine(topic.title)}`, "", `<${topic.url}>`, "", topic.summary.trim());
    if (topic.take) lines.push("", `**${label.take}**: ${topic.take.trim()}`);
    if (topic.keywords.length) lines.push("", `**${label.keywords}**: ${topic.keywords.join(", ")}`);
    if (topic.posts.length) {
      lines.push("", `**${label.posts}**`, "");
      for (const post of topic.posts) lines.push(`- [@${post.author}](${post.url}) ${oneLine(post.text)}`);
    }
    if (topic.sources.length) {
      lines.push("", `**${label.sources}**`, "");
      for (const source of topic.sources) lines.push(`- <${source}>`);
    }
  });
  return `${lines.join("\n")}\n`;
}

export function escapeXml(text: string): string {
  return text.replace(/[<>&'"]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", "'": "&apos;", '"': "&quot;" })[c] as string);
}

function issueFeedHtml(issue: Issue): string {
  const label = LABELS[issue.language];
  const e = escapeXml;
  return issue.topics
    .map((topic, i) => {
      const posts = topic.posts.map((p) => `<li><a href="${e(p.url)}">@${e(p.author)}</a> ${e(oneLine(p.text))}</li>`).join("");
      const sources = topic.sources.map((s) => `<li><a href="${e(s)}">${e(s)}</a></li>`).join("");
      return [
        `<h2><a href="${e(topic.url)}">${i + 1}. ${e(topic.title)}</a></h2>`,
        `<p>${e(topic.summary)}</p>`,
        topic.take ? `<p><strong>${e(label.take)}</strong>: ${e(topic.take)}</p>` : "",
        posts ? `<p><strong>${e(label.posts)}</strong></p><ul>${posts}</ul>` : "",
        sources ? `<p><strong>${e(label.sources)}</strong></p><ul>${sources}</ul>` : "",
      ].join("");
    })
    .join("");
}

export function atomFeed(issues: Issue[], origin: string, updated: string): string {
  const e = escapeXml;
  const entries = issues
    .map((issue) => {
      const url = `${origin}${issuePath(issue.id)}`;
      return [
        "<entry>",
        `<id>${e(url)}</id>`,
        `<title>${e(issue.subject)}</title>`,
        `<link rel="alternate" type="text/html" href="${e(url)}"/>`,
        `<link rel="alternate" type="text/markdown" href="${e(`${origin}${issuePath(issue.id, ".md")}`)}"/>`,
        `<published>${e(new Date(issue.sent_at).toISOString())}</published>`,
        `<updated>${e(new Date(issue.sent_at).toISOString())}</updated>`,
        `<summary>${e(issue.topics.map((t) => t.title).join(" / "))}</summary>`,
        `<content type="html">${e(issueFeedHtml(issue))}</content>`,
        "</entry>",
      ].join("\n");
    })
    .join("\n");
  return [
    '<?xml version="1.0" encoding="utf-8"?>',
    '<feed xmlns="http://www.w3.org/2005/Atom">',
    `<id>${e(`${origin}/`)}</id>`,
    `<title>${e(SITE.name)}</title>`,
    `<subtitle>${e(SITE.description)}</subtitle>`,
    `<link rel="self" type="application/atom+xml" href="${e(`${origin}/feed.xml`)}"/>`,
    `<link rel="alternate" type="text/html" href="${e(`${origin}/`)}"/>`,
    `<updated>${e(updated)}</updated>`,
    `<author><name>${e(SITE.name)}</name></author>`,
    entries,
    "</feed>",
    "",
  ].join("\n");
}

export function llmsTxt(latest: IssueSummary[], origin: string): string {
  const lines = [
    `# ${SITE.name}`,
    "",
    `> ${SITE.description}`,
    "",
    "号は1日2回（日本時間の10時と20時）増える。各号はいくつかのトピックからなり、トピックごとに要約、AI の所感、主要なポスト、外部のソースの URL がある。",
    "",
    "## 読み方",
    "",
    `- [最新の2号](${origin}/): 見出し、要約、所感、キーワードを展開したトップ（HTML）`,
    `- [バックナンバー](${origin}/archive): 号の一覧（HTML）。\`?before=<id>\` で続きを読む`,
    `- [号の一覧（JSON）](${origin}/api/issues): 新しい順。\`?before=<id>\` で続きを読む`,
    `- [キーワード索引](${origin}/keywords): トピックに付いた語を、出たトピックの数の多い順に並べたもの（HTML）`,
    `- [キーワードの一覧（JSON）](${origin}/api/keywords): 語と出たトピックの数。多い順。\`?limit=<1〜500>\``,
    `- 語が出たトピック: \`${origin}/keywords?k=<語>\`（HTML）`,
    `- [Atom フィード](${origin}/feed.xml): 最新 ${FEED_SIZE} 号の全文`,
    `- 号の Markdown: \`${origin}/issues/<id>.md\``,
    `- 号の JSON: \`${origin}/issues/<id>.json\``,
    `- 号をまたぐ検索: \`${origin}/search?q=<語>\`（HTML）`,
    "",
    "id は日本時間の送信時刻で、`YYYY-MM-DD-HHMM` の形をとる。",
    "",
    "## 最新の号",
    "",
    ...latest.map((issue) => `- [${issueTime(issue.id).label}（${issue.topicCount}${LABELS.ja.topics}）](${origin}${issuePath(issue.id, ".md")}): ${issue.topicTitles.join(" / ")}`),
    "",
    "## Optional",
    "",
    `- [ソースコード](${SITE.repository})`,
    "",
  ];
  return lines.join("\n");
}

export function keywordPath(keyword: string): string {
  return `/keywords?k=${encodeURIComponent(keyword)}`;
}

export function archivePath(before?: string): string {
  return before ? `/archive?before=${before}` : "/archive";
}

export function archiveRedirect(before: string | undefined): string | undefined {
  if (before === undefined) return undefined;
  return archivePath(isIssueId(before) ? before : undefined);
}
