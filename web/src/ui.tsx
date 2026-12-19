import type { Child } from "void/jsx";
import { type Issue, issueTime } from "./issue";
import { sourceLabel } from "./source";
import type { IssueSummary } from "./store";
import { LABELS, SITE, issuePath } from "./text";

const WEEKDAYS = ["日", "月", "火", "水", "木", "金", "土"];
const HEADLINES_IN_ROW = 5;

export function dayLabel(date: string): string {
  const [y, m, d] = date.split("-").map(Number);
  const weekday = WEEKDAYS[new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
  return `${y}年${m}月${d}日（${weekday}）`;
}

type LayoutProps = {
  title: string;
  description: string;
  page: "index" | "issue" | "search" | "not-found";
  lang?: string;
  alternates?: { type: string; href: string }[];
  query?: string;
  wide?: boolean;
  children: Child;
};

export function Layout({ title, description, page, lang = "ja", alternates = [], query = "", wide = false, children }: LayoutProps) {
  return (
    <html lang={lang}>
      <head>
        <meta charset="utf-8" />
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <title>{title}</title>
        <meta name="description" content={description} />
        <meta property="og:title" content={title} />
        <meta property="og:description" content={description} />
        <meta property="og:type" content={page === "issue" ? "article" : "website"} />
        <meta name="theme-color" content="#ffffff" />
        <link rel="stylesheet" href="/style.css" />
        <link rel="alternate" type="application/atom+xml" title={SITE.name} href="/feed.xml" />
        {alternates.map((a) => (
          <link rel="alternate" type={a.type} href={a.href} />
        ))}
      </head>
      <body data-page={page}>
        <header class="site-header">
          <div class="shell">
            <a class="brand" href="/" data-role="brand">
              {SITE.name}
            </a>
            <form class="search" action="/search" method="get" role="search" data-role="search-form">
              <input type="search" name="q" value={query} placeholder="トピックを検索" aria-label="トピックを検索" minlength={2} maxlength={100} required />
              <button type="submit">検索</button>
            </form>
          </div>
        </header>
        <main class={wide ? "site-main" : "shell site-main"}>{children}</main>
        <footer class="site-footer">
          <div class="shell">
            <a href="/">バックナンバー</a>
            <a href="/feed.xml">Atom フィード</a>
            <a href="/llms.txt">llms.txt</a>
            <a href={SITE.repository}>GitHub</a>
          </div>
        </footer>
      </body>
    </html>
  );
}

function IssueRow({ issue }: { issue: IssueSummary }) {
  const shown = issue.topicTitles.slice(0, HEADLINES_IN_ROW);
  const rest = issue.topicCount - shown.length;
  return (
    <li>
      <a class="issue-row" href={issuePath(issue.id)} data-issue-id={issue.id} data-topic-count={issue.topicCount}>
        <span class="issue-meta">
          <span class="issue-time">{issueTime(issue.id).time}</span>
          <span class="issue-count">{issue.topicCount}トピック</span>
        </span>
        <span class="issue-headlines" data-role="headlines" data-shown={shown.length}>
          {shown.map((title, i) => (
            <>
              {i > 0 && <span class="separator"> / </span>}
              <span class="headline">{title}</span>
            </>
          ))}
          {rest > 0 && <span class="issue-more"> ほか{rest}件</span>}
        </span>
      </a>
    </li>
  );
}

export function IndexPage({ items, next, before }: { items: IssueSummary[]; next?: string; before?: string }) {
  const days: { date: string; issues: IssueSummary[] }[] = [];
  for (const issue of items) {
    const date = issueTime(issue.id).date;
    const last = days[days.length - 1];
    if (last && last.date === date) last.issues.push(issue);
    else days.push({ date, issues: [issue] });
  }
  return (
    <Layout title={before ? `バックナンバー（${before} より前） | ${SITE.name}` : `${SITE.name} バックナンバー`} description={SITE.description} page="index">
      <h1 class="page-title">バックナンバー</h1>
      <p class="lead">{SITE.description}</p>
      {items.length === 0 && (
        <p class="empty" data-role="empty">
          まだ号がありません。
        </p>
      )}
      <div data-role="issue-list" data-count={items.length}>
        {days.map((day) => (
          <section class="day" data-date={day.date}>
            <h2 class="day-title">{dayLabel(day.date)}</h2>
            <ul class="issue-list">
              {day.issues.map((issue) => (
                <IssueRow issue={issue} />
              ))}
            </ul>
          </section>
        ))}
      </div>
      <nav class="pager" aria-label="ページ送り">
        {before ? <a href="/">最新の号へ</a> : <span />}
        {next && (
          <a href={`/?before=${next}`} data-nav="older-page">
            もっと前の号
          </a>
        )}
      </nav>
    </Layout>
  );
}

function countLabel(language: Issue["language"], label: string, count: number): string {
  return language === "ja" ? `${label}（${count}件）` : `${label} (${count})`;
}

function TopicView({ topic, index, language }: { topic: Issue["topics"][number]; index: number; language: Issue["language"] }) {
  const label = LABELS[language];
  return (
    <article class="topic" id={`t${index + 1}`} data-topic={index + 1}>
      <h2 class="topic-title">
        <span class="topic-number">{index + 1}</span>{" "}
        <a href={topic.url} rel="noopener">
          {topic.title}
        </a>
      </h2>
      <p class="summary" data-role="summary">
        {topic.summary}
      </p>
      {topic.take && (
        <aside class="take" data-role="take" aria-label={label.take}>
          <p class="take-label">{label.take}</p>
          <p class="take-text">{topic.take}</p>
        </aside>
      )}
      {topic.posts.length > 0 && (
        <details class="section" data-role="posts">
          <summary class="label">{countLabel(language, label.posts, topic.posts.length)}</summary>
          <ul class="link-list post-list">
            {topic.posts.map((post) => (
              <li>
                <a class="post-author" href={post.url} rel="noopener">
                  @{post.author}
                </a>{" "}
                <span class="post-text">{post.text}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
      {topic.sources.length > 0 && (
        <details class="section" data-role="sources" open>
          <summary class="label">{countLabel(language, label.sources, topic.sources.length)}</summary>
          <ul class="link-list source-list">
            {topic.sources.map((source) => {
              const { host, path } = sourceLabel(source);
              return (
                <li>
                  <a class="source-link" href={source} rel="noopener" title={source}>
                    <span class="source-host">{host}</span>
                    {path && <span class="source-path">{path}</span>}
                  </a>
                </li>
              );
            })}
          </ul>
        </details>
      )}
    </article>
  );
}

export function IssuePage({ issue, older, newer }: { issue: Issue; older?: IssueSummary; newer?: IssueSummary }) {
  const time = issueTime(issue.id);
  const label = LABELS[issue.language];
  return (
    <Layout
      title={`${issue.title} ${time.label} | ${SITE.name}`}
      description={issue.topics.map((t) => t.title).join(" / ")}
      page="issue"
      lang={issue.language}
      wide
      alternates={[
        { type: "text/markdown", href: issuePath(issue.id, ".md") },
        { type: "application/json", href: issuePath(issue.id, ".json") },
      ]}
    >
      <div class="issue-layout" data-issue-id={issue.id} data-topic-count={issue.topics.length} data-source={issue.source}>
        <header class="issue-header">
          <p class="eyebrow">{issue.title}</p>
          <h1 class="page-title">
            <time datetime={issue.sent_at}>
              {dayLabel(time.date)} {time.time}
            </time>
          </h1>
          {issue.stats && <p class="lead">{issue.stats}</p>}
        </header>
        <aside class="issue-toc">
          <nav aria-label={label.toc}>
            <p class="label">{label.toc}</p>
            <ol class="toc" data-role="toc">
              {issue.topics.map((topic, i) => (
                <li>
                  <a href={`#t${i + 1}`}>{topic.title}</a>
                </li>
              ))}
            </ol>
          </nav>
        </aside>
        <div class="issue-topics">
          {issue.topics.map((topic, i) => (
            <TopicView topic={topic} index={i} language={issue.language} />
          ))}
          <nav class="issue-nav" aria-label="前後の号">
            {older ? (
              <a class="older" href={issuePath(older.id)} data-nav="older">
                <span class="nav-label">前の号</span>
                {issueTime(older.id).label}
              </a>
            ) : (
              <span />
            )}
            {newer ? (
              <a class="newer" href={issuePath(newer.id)} data-nav="newer">
                <span class="nav-label">次の号</span>
                {issueTime(newer.id).label}
              </a>
            ) : (
              <span />
            )}
          </nav>
          <p class="formats">
            <a href={issuePath(issue.id, ".md")}>Markdown</a>
            <a href={issuePath(issue.id, ".json")}>JSON</a>
          </p>
        </div>
      </div>
    </Layout>
  );
}

export type SearchHit = { issue: Issue; topics: { index: number; title: string; summary: string }[] };

export function SearchPage({ query, hits, problem }: { query: string; hits: SearchHit[]; problem?: string }) {
  return (
    <Layout title={query ? `「${query}」の検索結果 | ${SITE.name}` : `検索 | ${SITE.name}`} description={SITE.description} page="search" query={query}>
      <h1 class="page-title">検索</h1>
      {problem ? (
        <p class="lead" data-role="search-problem">
          {problem}
        </p>
      ) : (
        <p class="lead">
          「{query}」を見出し、要約、所感に含むトピック（{hits.length} 号）
        </p>
      )}
      <div data-role="search-results" data-count={hits.length}>
        {hits.map(({ issue, topics }) => (
          <section class="result" data-issue-id={issue.id}>
            <h2 class="result-title">
              <a href={issuePath(issue.id)}>{issueTime(issue.id).label}</a>
            </h2>
            <ul class="result-topics">
              {topics.map((topic) => (
                <li data-topic={topic.index + 1}>
                  <a href={`${issuePath(issue.id)}#t${topic.index + 1}`}>{topic.title}</a>
                  <span class="result-summary">{topic.summary}</span>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      {!problem && hits.length === 0 && (
        <p class="empty" data-role="empty">
          見つかりませんでした。
        </p>
      )}
    </Layout>
  );
}

export function NotFoundPage() {
  return (
    <Layout title={`見つかりません | ${SITE.name}`} description={SITE.description} page="not-found">
      <h1 class="page-title">見つかりません</h1>
      <p class="lead">
        <a href="/">バックナンバーへ戻る</a>
      </p>
    </Layout>
  );
}
