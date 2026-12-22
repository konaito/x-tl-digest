import type { Child } from "void/jsx";
import { type FrontTopic, type WordFront, type WordSection, groupByWord, smallPostImage, thumbnailOf } from "./front";
import { type Issue, type Topic, issueTime } from "./issue";
import { snippet } from "./search";
import { sourceLabel } from "./source";
import type { IssueSummary, KeywordCount, KeywordTopics } from "./store";
import { LABELS, SITE, archivePath, issuePath, keywordPath } from "./text";
import { markText, wordIcon } from "./word-mark";

const WEEKDAYS = ["日", "月", "火", "水", "木", "金", "土"];
const HEADLINES_IN_ROW = 5;

export function dayLabel(date: string): string {
  const [y, m, d] = date.split("-").map(Number);
  const weekday = WEEKDAYS[new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
  return `${y}年${m}月${d}日（${weekday}）`;
}

const ICONS = {
  search: "M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0Zm-2 4.7 5.5 5.5",
  feed: "M4 5c8.3 0 15 6.7 15 15M4 11c5 0 9 4 9 9m-7-1a1 1 0 1 1-2 0 1 1 0 0 1 2 0Z",
  contents: "M4 6h1m4 0h11M4 12h1m4 0h11M4 18h1m4 0h11",
  down: "m6 9 6 6 6-6",
  arrow: "M3 12h17m-6-6 6 6-6 6",
  external: "M5 19 19 5M6 5h13v13",
  take: "M6 5h12l3 3v10H9l-4 3v-3H3V8zM9 10v3m6-3v3M12 5V2",
  chart: "M4 19v-5m7 5V5m7 14v-9",
  morning: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4M17.6 17.6 19 19M5 19l1.4-1.4M17.6 6.4 19 5",
  evening: "M20 15A9 9 0 0 1 9 4a8.7 8.7 0 1 0 11 11ZM17 3v5m-2.5-2.5h5",
  bell: "M6 16V11a6 6 0 1 1 12 0v5l2 2H4zm4 4h4",
  install: "M12 4v11m-5-5 5 5 5-5M5 20h14",
};

function Icon({ name }: { name: keyof typeof ICONS }) {
  return (
    <svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
      <path d={ICONS[name]} />
    </svg>
  );
}

type Page = "front" | "index" | "issue" | "search" | "keywords" | "keyword" | "not-found";

type LayoutProps = {
  title: string;
  description: string;
  page: Page;
  lang?: string;
  alternates?: { type: string; href: string }[];
  query?: string;
  children: Child;
};

const VISIT_PAGES: readonly Page[] = ["front", "index", "issue", "keywords", "keyword"];

const NAV_ITEMS = [
  { item: "front", href: "/", label: "最新号", pages: ["front"] },
  { item: "archive", href: "/archive", label: "バックナンバー", pages: ["index"] },
  { item: "keywords", href: "/keywords", label: "キーワード", pages: ["keywords", "keyword"] },
] as const;

export function Layout({ title, description, page, lang = "ja", alternates = [], query = "", children }: LayoutProps) {
  const edition = page === "front" || page === "issue";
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
        <link rel="icon" href="/mark.svg" sizes="any" type="image/svg+xml" />
        <link rel="apple-touch-icon" href="/apple-touch-icon-180x180.png" />
        <link rel="stylesheet" href="/style.css" />
        {VISIT_PAGES.includes(page) && <script src="/visits.js" defer></script>}
        {edition && <script src="/contents.js" defer></script>}
        <link rel="alternate" type="application/atom+xml" title={SITE.name} href="/feed.xml" />
        {alternates.map((a) => (
          <link rel="alternate" type={a.type} href={a.href} />
        ))}
      </head>
      <body data-page={page}>
        <header class="site-header">
          <div class="shell">
            <a class="brand" href="/" data-role="brand">
              <img src="/mark.svg" width="36" height="32" alt="" />{SITE.name}
            </a>
            <nav class="site-nav" data-role="site-nav" aria-label="メインメニュー">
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
              <button type="submit" aria-label="検索"><Icon name="search" /></button>
            </form>
            <a href="/feed.xml" class="feed" aria-label="Atom フィード" title="Atom フィード"><Icon name="feed" /></a>
          </div>
        </header>
        <main class="shell site-main">{children}</main>
        <footer class="site-footer">
          <div class="shell">
            <span class="colophon">{SITE.name}　Xで話題の技術ニュースを朝と夜に。</span>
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
          {shown.map((title) => <span class="headline">{title}</span>)}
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
      <p class="lead">Xで話題の技術ニュースを、朝と夜に。</p>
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

function EditionHeader({ issue, front }: { issue: Issue; front: boolean }) {
  const time = issueTime(issue.id);
  const morning = time.time < "12:00";
  const date = (
    <time datetime={issue.sent_at}>
      {dayLabel(time.date)}
      <span class="visually-hidden"> {time.time}</span>
    </time>
  );
  return (
    <header class="edition-header">
      <div class="dateline">
        {front ? (
          <h2><a href={issuePath(issue.id)} data-role="issue-link">{date}</a></h2>
        ) : (
          <h1>{date}</h1>
        )}
        <p class="edition-meta">
          <strong><Icon name={morning ? "morning" : "evening"} />{morning ? "朝刊" : "夕刊"}</strong>
          <span>{time.time} 配信</span>
          <span>{issue.topics.length}トピック</span>
        </p>
      </div>
      <img class="skyline" src={morning ? "/tokyo.svg#morning" : "/tokyo.svg"} width="680" height="140" alt="" />
    </header>
  );
}

function topicId(issue: Issue, number: number, front: boolean) {
  return front ? `${issue.id}-t${number}` : `t${number}`;
}

function Contents({ issue, front = false }: { issue: Issue; front?: boolean }) {
  const label = issue.language === "ja" ? "この号の目次" : LABELS.en.toc;
  return (
    <details class="contents" open hidden={!issue.topics.length}>
      <summary><Icon name="contents" />{label}<Icon name="down" /></summary>
      <nav aria-label={label}>
        <ol class="toc" data-role="toc">
          {issue.topics.map((topic, i) => (
            <li><a href={`#${topicId(issue, i + 1, front)}`}>{topic.title}</a></li>
          ))}
        </ol>
      </nav>
    </details>
  );
}

function TopicText({ topic, language }: { topic: Topic; language: Issue["language"] }) {
  const label = LABELS[language];
  return (
    <>
      <p class="summary" data-role="summary">{topic.summary}</p>
      {topic.take && (
        <aside class="take" data-role="take" aria-label={label.take}>
          <p class="take-label"><Icon name="take" />{label.take}</p>
          <p>{topic.take}</p>
        </aside>
      )}
      {topic.keywords.length > 0 && <KeywordLinks keywords={topic.keywords} label={label.keywords} />}
    </>
  );
}

function TopicView({ topic, index, language }: { topic: Topic; index: number; language: Issue["language"] }) {
  const label = LABELS[language];
  return (
    <article class="topic" id={`t${index + 1}`} data-topic={index + 1}>
      <h2 class="topic-title">
        <span class="topic-number">{String(index + 1).padStart(2, "0")}</span>
        <a href={topic.url} rel="noopener">{topic.title} <Icon name="external" /></a>
      </h2>
      <TopicText topic={topic} language={language} />
      {topic.posts.length > 0 && (
        <details class="section" data-role="posts">
          <summary>{countLabel(language, label.posts, topic.posts.length)}</summary>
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
          <summary>{countLabel(language, label.sources, topic.sources.length)}</summary>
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
  return (
    <Layout
      title={`${issue.title} ${time.label} | ${SITE.name}`}
      description={issue.topics.map((t) => t.title).join(" / ")}
      page="issue"
      lang={issue.language}
      alternates={[
        { type: "text/markdown", href: issuePath(issue.id, ".md") },
        { type: "application/json", href: issuePath(issue.id, ".json") },
      ]}
    >
      <div class="issue-layout" data-issue-id={issue.id} data-topic-count={issue.topics.length} data-source={issue.source}>
        <EditionHeader issue={issue} front={false} />
        <aside class="issue-rail">
          <Contents issue={issue} />
          <div class="issue-info">
            <strong>{issue.title}</strong>
            {issue.stats && <p>{issue.stats}</p>}
          </div>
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
      <h1 class="page-title">{query && !problem ? `「${query}」の検索結果` : "トピックを検索"}</h1>
      {problem ? (
        <p class="lead" data-role="search-problem">
          {problem}
        </p>
      ) : (
        <p class="lead">
          見出し・要約・AIの所感から検索　{hits.length}号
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

function KeywordCountLink({ item, max }: { item: KeywordCount; max?: number }) {
  return (
    <a class="keyword-row" href={keywordPath(item.keyword)} data-keyword={item.keyword} data-count={item.count}>
      <span class="keyword-name">{item.keyword}</span>
      {max && <meter min={0} max={max} value={item.count} aria-hidden="true" />}
      <span class="keyword-count">{item.count}</span>
    </a>
  );
}

function PushBlock() {
  return (
    <section class="push-block" data-role="push" data-push-state="loading">
      <h2 class="side-title"><Icon name="bell" />新しい号の通知</h2>
      <p class="push-note" data-role="push-note">
        新しい号が載ったときに、この端末へ通知を送ります。
      </p>
      <button class="push-toggle" type="button" data-role="push-toggle" disabled>
        通知を受け取る
      </button>
      <p class="install-row" data-role="install" data-install-state="loading" hidden>
        <button class="install-button" type="button" data-role="install-button">
          <Icon name="install" />アプリとして入れる
        </button>
      </p>
      <script type="module" src="/push.js"></script>
      <script type="module" src="/install.js"></script>
    </section>
  );
}

function shortDate(issueId: string): string {
  const { date, time } = issueTime(issueId);
  const [, month, day] = date.split("-").map(Number);
  return `${month}/${day} ${time}`;
}

function topicHref(topic: FrontTopic): string {
  return `${issuePath(topic.issueId)}#t${topic.topic}`;
}

function Thumb({ src, wide = false }: { src?: string; wide?: boolean }) {
  if (!src) return null;
  return (
    <span class={wide ? "thumb thumb-wide" : "thumb"} data-role="thumb">
      <img src={src} alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" />
    </span>
  );
}

function PostImages({ images }: { images: string[] }) {
  if (!images.length) return null;
  return (
    <ul class="post-images" data-role="post-images" data-count={images.length}>
      {images.map((src) => (
        <li class="thumb" data-role="thumb">
          <img src={smallPostImage(src)} alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" />
        </li>
      ))}
    </ul>
  );
}

function WordMark({ keyword }: { keyword: string }) {
  const icon = wordIcon(keyword);
  if (!icon) {
    return (
      <span class="word-mark word-mark-text" data-role="word-mark" data-mark="text" aria-hidden="true">
        {markText(keyword)}
      </span>
    );
  }
  return (
    <span class="word-mark" data-role="word-mark" data-mark="icon" data-icon-source={icon.source} aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="currentColor" fill-rule={icon.fillRule}>
        {icon.paths.map((path) => (
          <path d={path.d} fill-opacity={path.opacity} />
        ))}
      </svg>
    </span>
  );
}

function LatestIssue({ issue, topics }: { issue: Issue; topics: FrontTopic[] }) {
  const rows = new Map(topics.filter((t) => t.issueId === issue.id).map((t) => [t.topic, t]));
  return (
    <section class="latest" id={issue.id} data-role="front-issue" data-issue-id={issue.id} data-topic-count={issue.topics.length}>
      <EditionHeader issue={issue} front />
      <ol class="latest-topics">
        {issue.topics.map((topic, i) => {
          const row = rows.get(i + 1);
          const thumb = row && thumbnailOf(row);
          return (
            <li>
              <article class="latest-topic" data-topic={i + 1} data-lead={i === 0 ? "true" : undefined} lang={issue.language}>
                <a href={`${issuePath(issue.id)}#t${i + 1}`} data-role="topic-link">
                  {thumb && <Thumb src={thumb} wide />}
                  <span class="latest-title">
                    <span class="topic-number">{String(i + 1).padStart(2, "0")}</span>
                    {topic.title}
                  </span>
                </a>
                {topic.summary && <p class="latest-summary" data-role="summary">{topic.summary}</p>}
              </article>
            </li>
          );
        })}
      </ol>
      <a class="go-deeper latest-more" href={issuePath(issue.id)} data-role="go-deeper">
        <span>この号を全文で読む<Icon name="arrow" /></span>
      </a>
    </section>
  );
}

function WordLead({ topic }: { topic: FrontTopic }) {
  const thumb = thumbnailOf(topic);
  const extra = topic.thumb ? topic.postImages : topic.postImages.slice(1);
  return (
    <article class="word-lead" data-role="word-topic" data-issue-id={topic.issueId} data-topic={topic.topic}>
      <Thumb src={thumb} wide />
      <div class="word-lead-text">
        <time class="topic-date">{shortDate(topic.issueId)}</time>
        <h4 class="word-lead-title">
          <a href={topicHref(topic)} data-role="topic-link">{topic.title}</a>
        </h4>
        {topic.summary && <p class="word-lead-summary">{snippet(topic.summary)}</p>}
        <PostImages images={extra} />
      </div>
    </article>
  );
}

function WordRow({ topic, keyword }: { topic: FrontTopic; keyword?: string }) {
  return (
    <a class="word-row" href={topicHref(topic)} data-role="word-topic" data-issue-id={topic.issueId} data-topic={topic.topic}>
      <span class="word-row-text">
        <time class="topic-date">{shortDate(topic.issueId)}</time>
        {keyword && <span class="row-keyword">{keyword}</span>}
        <span class="word-row-title">{topic.title}</span>
      </span>
      <Thumb src={thumbnailOf(topic)} />
    </a>
  );
}

function WordSectionView({ section }: { section: WordSection }) {
  const [lead, ...rest] = section.topics;
  return (
    <section class="word-section" id={section.anchor} data-role="word-section" data-keyword={section.keyword} data-count={section.topics.length}>
      <header class="word-head">
        <WordMark keyword={section.keyword} />
        <div class="word-heading">
          <h3 class="word-name">{section.keyword}</h3>
          <p class="word-meta">
            <span>{section.topics.length}件</span>
            <span>最新 {shortDate(lead.issueId)}</span>
          </p>
        </div>
        <a class="word-all" href={keywordPath(section.keyword)} data-role="keyword-page" data-count={section.count}>
          この語の{section.count}件<Icon name="arrow" />
        </a>
      </header>
      <WordLead topic={lead} />
      {rest.length > 0 && (
        <ol class="word-topics">
          {rest.map((topic) => (
            <li><WordRow topic={topic} /></li>
          ))}
        </ol>
      )}
    </section>
  );
}

function OtherTopics({ topics }: { topics: FrontTopic[] }) {
  return (
    <section class="word-section word-others" id="w-other" data-role="other-topics" data-count={topics.length}>
      <header class="word-head">
        <span class="word-mark word-mark-text" aria-hidden="true">他</span>
        <div class="word-heading">
          <h3 class="word-name">そのほかの話題</h3>
          <p class="word-meta"><span>{topics.length}件</span><span>上の語のどれも持たないトピック</span></p>
        </div>
      </header>
      <ol class="word-topics">
        {topics.map((topic) => (
          <li><WordRow topic={topic} keyword={topic.keywords[0]} /></li>
        ))}
      </ol>
    </section>
  );
}

function WordContents({ keywords, front }: { keywords: KeywordCount[]; front: WordFront }) {
  const anchors = new Map(front.sections.map((section) => [section.keyword, section.anchor]));
  const listed = keywords.filter((item) => anchors.has(item.keyword));
  const max = listed[0]?.count;
  return (
    <details class="contents word-contents" open>
      <summary><Icon name="chart" />頻出キーワード<Icon name="down" /></summary>
      <nav aria-label="頻出キーワード">
        <ol class="rank-list" data-role="top-keywords" data-count={listed.length}>
          {listed.map((item) => (
            <li>
              <a class="keyword-row" href={`#${anchors.get(item.keyword)}`} data-keyword={item.keyword} data-count={item.count}>
                <WordMark keyword={item.keyword} />
                <span class="keyword-name">{item.keyword}</span>
                {max && <meter min={0} max={max} value={item.count} aria-hidden="true" />}
                <span class="keyword-count">{item.count}</span>
              </a>
            </li>
          ))}
          {front.others.length > 0 && (
            <li>
              <a class="keyword-row" href="#w-other" data-role="other-link" data-count={front.others.length}>
                <span class="word-mark word-mark-text" aria-hidden="true">他</span>
                <span class="keyword-name">そのほかの話題</span>
                <span class="keyword-count">{front.others.length}</span>
              </a>
            </li>
          )}
        </ol>
      </nav>
    </details>
  );
}

export function FrontPage({
  today,
  keywords,
  topics,
  issueTotal,
}: {
  today: Issue[];
  keywords: KeywordCount[];
  topics: FrontTopic[];
  issueTotal?: number;
}) {
  const front = groupByWord(topics, keywords);
  const issueCount = new Set(topics.map((t) => t.issueId)).size;
  const total = Math.max(issueTotal ?? issueCount, issueCount);
  return (
    <Layout title={`${SITE.name} | X の技術トレンドを語ごとに`} description={SITE.description} page="front">
      <script src="/thumbs.js" defer></script>
      <h1 class="visually-hidden">Xで話題の技術ニュース</h1>
      <div data-role="front-issues" data-count={today.length}>
        {today.length ? (
          today.map((issue) => <LatestIssue issue={issue} topics={topics} />)
        ) : (
          <p class="empty" data-role="empty">まだ号がありません。</p>
        )}
      </div>
      <PushBlock />
      <div
        class="issue-layout words-layout"
        data-role="word-front"
        data-issue-count={issueCount}
        data-issue-total={total}
        data-topic-count={topics.length}
      >
        <header class="words-head">
          <h2 class="words-title">語でたどる</h2>
          <p class="words-lead">
            {total > issueCount ? `直近${issueCount}号（全${total}号）` : `${issueCount}号`}の{topics.length}
            トピックを、よく出た語ごとに並べています。1つのトピックは、持っている語のうち先に書かれた語の欄に1回だけ出ます。
            {total > issueCount && "それより前の号はバックナンバーから読めます。"}
          </p>
        </header>
        <aside class="issue-rail">
          <WordContents keywords={keywords} front={front} />
          <a class="side-more" href="/keywords" data-role="keywords-link">キーワード一覧<Icon name="arrow" /></a>
        </aside>
        <div class="issue-topics word-sections">
          {front.sections.map((section) => (
            <WordSectionView section={section} />
          ))}
          {front.others.length > 0 && <OtherTopics topics={front.others} />}
        </div>
      </div>
      <a class="front-more" href={archivePath()} data-role="archive-link">
        バックナンバーを見る<Icon name="arrow" />
      </a>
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
        全{total}語{total > keywords.length && keywords.length > 0 && `のうち${first}〜${last}語`}　関連トピックの多い順
      </p>
      {keywords.length === 0 && (
        <p class="empty" data-role="empty">
          まだキーワードがありません。
        </p>
      )}
      <ol class="keyword-grid" data-role="keyword-list" data-count={keywords.length} start={first}>
        {keywords.map((item) => (
          <li>
            <KeywordCountLink item={item} />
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
      <p class="lead">{found ? `${total}トピック${range}　新しい順` : "この語が付いたトピックはありません。"}</p>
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
