import type { Child } from "void/jsx";
import { type Issue, type Topic, issueTime } from "./issue";
import { sourceLabel } from "./source";
import type { IssueSummary, KeywordCount, KeywordTopics } from "./store";
import { LABELS, SITE, archivePath, issuePath, keywordPath } from "./text";

const WEEKDAYS = ["日", "月", "火", "水", "木", "金", "土"];
const HEADLINES_IN_ROW = 5;

export function dayLabel(date: string): string {
  const [y, m, d] = date.split("-").map(Number);
  const weekday = WEEKDAYS[new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
  return `${y}年${m}月${d}日（${weekday}）`;
}

type Page = "front" | "index" | "issue" | "search" | "keywords" | "keyword" | "not-found";

type LayoutProps = {
  title: string;
  description: string;
  page: Page;
  lang?: string;
  alternates?: { type: string; href: string }[];
  query?: string;
  width?: "narrow" | "front" | "issue";
  children: Child;
};

const NAV_ITEMS = [
  { item: "front", href: "/", label: "最新の号", pages: ["front"] },
  { item: "archive", href: "/archive", label: "バックナンバー", pages: ["index"] },
  { item: "keywords", href: "/keywords", label: "キーワード", pages: ["keywords", "keyword"] },
] as const;

export function Layout({ title, description, page, lang = "ja", alternates = [], query = "", width = "narrow", children }: LayoutProps) {
  const shell = width === "front" ? "shell shell-front" : "shell";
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
        <meta name="apple-mobile-web-app-title" content={SITE.name} />
        <link rel="manifest" href="/manifest.webmanifest" />
        <link rel="icon" href="/favicon.ico" sizes="48x48" />
        <link rel="icon" href="/favicon.svg" sizes="any" type="image/svg+xml" />
        <link rel="apple-touch-icon" href="/apple-touch-icon-180x180.png" />
        <link rel="stylesheet" href="/style.css" />
        <link rel="alternate" type="application/atom+xml" title={SITE.name} href="/feed.xml" />
        {alternates.map((a) => (
          <link rel="alternate" type={a.type} href={a.href} />
        ))}
      </head>
      <body data-page={page}>
        <header class="site-header">
          <div class={shell}>
            <a class="brand" href="/" data-role="brand">
              {SITE.name}
            </a>
            <nav class="site-nav" data-role="site-nav" aria-label="サイトの中の移動">
              {NAV_ITEMS.map(({ item, href, label, pages }) =>
                (pages as readonly Page[]).includes(page) ? (
                  <a href={href} data-nav-item={item} aria-current="page">
                    {label}
                  </a>
                ) : (
                  <a href={href} data-nav-item={item}>
                    {label}
                  </a>
                ),
              )}
            </nav>
            <form class="search" action="/search" method="get" role="search" data-role="search-form">
              <input type="search" name="q" value={query} placeholder="トピックを検索" aria-label="トピックを検索" minlength={2} maxlength={100} required />
              <button type="submit">検索</button>
            </form>
          </div>
        </header>
        <main class={width === "issue" ? "site-main" : `${shell} site-main`}>{children}</main>
        <footer class="site-footer">
          <div class={shell}>
            <a href="/archive">バックナンバー</a>
            <a href="/keywords">キーワード索引</a>
            <a href="/feed.xml">Atom フィード</a>
            <a href="/llms.txt">llms.txt</a>
            <a href={SITE.repository}>GitHub</a>
          </div>
        </footer>
      </body>
    </html>
  );
}

function KeywordLinks({ keywords, label }: { keywords: string[]; label: string }) {
  return (
    <ul class="keywords" data-role="keywords" aria-label={label}>
      {keywords.map((keyword) => (
        <li>
          <a class="keyword" href={keywordPath(keyword)} data-keyword={keyword}>
            {keyword}
          </a>
        </li>
      ))}
    </ul>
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

export function ArchivePage({ items, next, before }: { items: IssueSummary[]; next?: string; before?: string }) {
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
        {before ? <a href={archivePath()}>新しい号へ</a> : <span />}
        {next && (
          <a href={archivePath(next)} data-nav="older-page">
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
      {topic.keywords.length > 0 && <KeywordLinks keywords={topic.keywords} label={label.keywords} />}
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
      width="issue"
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
        <a href={archivePath()}>バックナンバーへ戻る</a>
      </p>
    </Layout>
  );
}

function goDeeperMeta(language: Issue["language"], topic: Topic): string {
  const parts =
    language === "ja"
      ? [topic.posts.length && `主要ツイート${topic.posts.length}件`, topic.sources.length && `ソース${topic.sources.length}件`]
      : [topic.posts.length && `${topic.posts.length} posts`, topic.sources.length && `${topic.sources.length} sources`];
  return parts.filter(Boolean).join(language === "ja" ? "・" : " · ");
}

function frontTopicId(issueId: string, number: number): string {
  return `${issueId}-t${number}`;
}

function FrontTopic({ issue, topic, number, lead }: { issue: Issue; topic: Topic; number: number; lead: boolean }) {
  const label = LABELS[issue.language];
  const href = `${issuePath(issue.id)}#t${number}`;
  const meta = goDeeperMeta(issue.language, topic);
  const article = (
    <>
      <p class="front-topic-meta">
        {issue.language === "ja" ? `トピック ${number}/${issue.topics.length}` : `Topic ${number}/${issue.topics.length}`}
      </p>
      <h3 class="front-topic-title">
        <a href={href} data-role="topic-link">
          {topic.title}
        </a>
      </h3>
      <p class="summary" data-role="summary">
        {topic.summary}
      </p>
      {topic.take && (
        <p class="take-inline" data-role="take">
          <strong class="take-lead">{label.take}</strong>
          {topic.take}
        </p>
      )}
      {topic.keywords.length > 0 && <KeywordLinks keywords={topic.keywords} label={label.keywords} />}
      <a class="go-deeper" href={href} data-role="go-deeper">
        {meta ? label.goDeeper : label.readIssue}
        {meta && <span class="go-deeper-meta">{meta}</span>}
      </a>
    </>
  );
  return lead ? (
    <article class="front-topic is-lead" id={frontTopicId(issue.id, number)} data-topic={number} data-lead="true" lang={issue.language}>
      {article}
    </article>
  ) : (
    <article class="front-topic" id={frontTopicId(issue.id, number)} data-topic={number} lang={issue.language}>
      {article}
    </article>
  );
}

function FrontIssue({ issue, latest }: { issue: Issue; latest: boolean }) {
  const time = issueTime(issue.id);
  const [first, ...rest] = issue.topics;
  return (
    <section class="front-issue" data-role="front-issue" data-issue-id={issue.id} data-topic-count={issue.topics.length}>
      <header class="front-issue-header">
        <p class="eyebrow">{latest ? "最新号" : "ひとつ前の号"}</p>
        <h2 class="front-issue-title">
          <a href={issuePath(issue.id)} data-role="issue-link">
            {dayLabel(time.date)} {time.time}
          </a>
        </h2>
        <p class="front-issue-meta">{issue.topics.length}トピック</p>
      </header>
      {latest && first ? (
        <>
          <FrontTopic issue={issue} topic={first} number={1} lead />
          {rest.length > 0 && (
            <nav class="catch-up" aria-label="この号のほかの見出し">
              <p class="label">この号のほかの見出し</p>
              <ol class="catch-up-list" start={2}>
                {rest.map((topic, i) => (
                  <li>
                    <a href={`#${frontTopicId(issue.id, i + 2)}`}>{topic.title}</a>
                  </li>
                ))}
              </ol>
            </nav>
          )}
          {rest.map((topic, i) => (
            <FrontTopic issue={issue} topic={topic} number={i + 2} lead={false} />
          ))}
        </>
      ) : (
        issue.topics.map((topic, i) => <FrontTopic issue={issue} topic={topic} number={i + 1} lead={false} />)
      )}
    </section>
  );
}

function KeywordCountLink({ item, class: className }: { item: KeywordCount; class: string }) {
  return (
    <a class={className} href={keywordPath(item.keyword)} data-keyword={item.keyword} data-count={item.count}>
      <span class="keyword-name">{item.keyword}</span>
      <span class="keyword-count">{item.count}</span>
    </a>
  );
}

export function FrontPage({ issues, keywords }: { issues: Issue[]; keywords: KeywordCount[] }) {
  return (
    <Layout title={`${SITE.name} | X の技術トレンドの最新号`} description={SITE.description} page="front" width="front">
      <div class="front">
        <div class="front-main" data-role="front-issues" data-count={issues.length}>
          <h1 class="visually-hidden">最新の2号</h1>
          {issues.length === 0 && (
            <p class="empty" data-role="empty">
              まだ号がありません。
            </p>
          )}
          {issues.map((issue, i) => (
            <FrontIssue issue={issue} latest={i === 0} />
          ))}
          <p class="front-more">
            <a href={archivePath()}>それより前の号はバックナンバーへ</a>
          </p>
        </div>
        <aside class="front-side">
          <nav class="side-block" aria-label="号と語の一覧">
            <a class="side-entry" href={archivePath()} data-role="archive-link">
              <span class="side-entry-title">バックナンバー</span>
              <span class="side-entry-note">過去の号を日ごとに並べた一覧</span>
            </a>
            <a class="side-entry" href="/keywords" data-role="keywords-link">
              <span class="side-entry-title">キーワード索引</span>
              <span class="side-entry-note">語を出た回数の多い順に並べた一覧</span>
            </a>
          </nav>
          <section class="side-block" data-role="top-keywords" data-count={keywords.length}>
            <h2 class="side-title">よく出たキーワード</h2>
            {keywords.length > 0 ? (
              <ol class="rank-list">
                {keywords.map((item) => (
                  <li>
                    <KeywordCountLink item={item} class="rank-row" />
                  </li>
                ))}
              </ol>
            ) : (
              <p class="side-text">まだ語がありません。</p>
            )}
          </section>
          <section class="side-block" data-role="push" data-push-state="loading">
            <h2 class="side-title">新しい号の通知</h2>
            <p class="side-text" data-role="push-note">
              新しい号が載ったときに、この端末へ通知を送ります。
            </p>
            <button class="push-toggle" type="button" data-role="push-toggle" disabled>
              通知を受け取る
            </button>
            <script type="module" src="/push.js"></script>
          </section>
        </aside>
      </div>
    </Layout>
  );
}

function keywordsPagePath(page: number): string {
  return page > 1 ? `/keywords?page=${page}` : "/keywords";
}

export function KeywordsPage({ keywords, total, page, pageSize }: { keywords: KeywordCount[]; total: number; page: number; pageSize: number }) {
  const first = (page - 1) * pageSize + 1;
  const last = first + keywords.length - 1;
  const hasNext = page * pageSize < total;
  return (
    <Layout
      title={page > 1 ? `キーワード索引（${page}ページ目） | ${SITE.name}` : `キーワード索引 | ${SITE.name}`}
      description="トピックに付いた語を、出たトピックの数の多い順に並べた索引。"
      page="keywords"
    >
      <h1 class="page-title">キーワード索引</h1>
      <p class="lead">
        トピックに付いた語を、出たトピックの数の多い順に並べた。全{total}語
        {total > keywords.length && keywords.length > 0 && `のうち${first}〜${last}語目`}。語を押すと、その語が出たトピックを号をまたいで読める。
      </p>
      {keywords.length === 0 && (
        <p class="empty" data-role="empty">
          まだ語がありません。
        </p>
      )}
      <ol class="keyword-grid" data-role="keyword-list" data-count={keywords.length} start={first}>
        {keywords.map((item) => (
          <li>
            <KeywordCountLink item={item} class="keyword-row" />
          </li>
        ))}
      </ol>
      {(page > 1 || hasNext) && (
        <nav class="pager" aria-label="ページ送り">
          {page > 1 ? (
            <a href={keywordsPagePath(page - 1)} data-nav="prev-keywords">
              件数の多い語へ
            </a>
          ) : (
            <span />
          )}
          {hasNext && (
            <a href={keywordsPagePath(page + 1)} data-nav="next-keywords">
              続きの語
            </a>
          )}
        </nav>
      )}
    </Layout>
  );
}

const KEYWORD_LABEL_LENGTH = 100;

function keywordTopicsPath(keyword: string, page: number): string {
  return page > 1 ? `${keywordPath(keyword)}&page=${page}` : keywordPath(keyword);
}

export function KeywordPage({ query, found, page, pageSize }: { query: string; found?: KeywordTopics; page: number; pageSize: number }) {
  const shown = found?.keyword ?? query.slice(0, KEYWORD_LABEL_LENGTH);
  const topics = found?.topics ?? [];
  const total = found?.total ?? 0;
  const first = (page - 1) * pageSize + 1;
  const range = total > topics.length && topics.length > 0 ? `（${first}〜${first + topics.length - 1}件目）` : "";
  const hasNext = page * pageSize < total;
  return (
    <Layout title={`「${shown}」が出たトピック | ${SITE.name}`} description={`「${shown}」が付いたトピックを号をまたいで並べた一覧。`} page="keyword">
      <p class="eyebrow">
        <a href="/keywords">キーワード索引</a>
      </p>
      <h1 class="page-title">{shown}</h1>
      <p class="lead">{found ? `${total}トピック。新しい号から並べた${range}。` : "この語が付いたトピックはありません。"}</p>
      <ol class="keyword-topics" data-role="keyword-topics" data-key={found?.key ?? ""} data-count={topics.length} data-total={total}>
        {topics.map((topic) => (
          <li data-issue-id={topic.issueId} data-topic={topic.topic}>
            <p class="keyword-topic-meta">
              <a href={issuePath(topic.issueId)}>{issueTime(topic.issueId).label}</a>
              <span>トピック{topic.topic}</span>
            </p>
            <a class="keyword-topic-title" href={`${issuePath(topic.issueId)}#t${topic.topic}`}>
              {topic.title}
            </a>
            <span class="result-summary">{topic.summary}</span>
          </li>
        ))}
      </ol>
      {found && (page > 1 || hasNext) && (
        <nav class="pager" aria-label="ページ送り">
          {page > 1 ? (
            <a href={keywordTopicsPath(found.keyword, page - 1)} data-nav="prev-topics">
              新しいトピックへ
            </a>
          ) : (
            <span />
          )}
          {hasNext && (
            <a href={keywordTopicsPath(found.keyword, page + 1)} data-nav="next-topics">
              もっと前のトピック
            </a>
          )}
        </nav>
      )}
      {!found && (
        <p class="empty" data-role="empty">
          <a href="/keywords">キーワード索引へ戻る</a>
        </p>
      )}
    </Layout>
  );
}
