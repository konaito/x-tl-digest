import { index, integer, primaryKey, real, sqliteTable, text } from "void/schema-d1";

// 号1件を1行に置く。body は受け取った Issue の JSON。一覧と検索に使う列は body から作って並べて持つ
export const issues = sqliteTable("issues", {
  id: text("id").primaryKey(),
  sentAt: text("sent_at").notNull(),
  subject: text("subject").notNull(),
  title: text("title").notNull(),
  stats: text("stats").notNull(),
  language: text("language").notNull(),
  source: text("source").notNull(),
  topicCount: integer("topic_count").notNull(),
  topicTitles: text("topic_titles").notNull(),
  searchText: text("search_text").notNull(),
  body: text("body").notNull(),
  createdAt: text("created_at").notNull(),
  updatedAt: text("updated_at").notNull(),
});

// 号のトピックごとの語。号の upsert と同じ batch で、その号の行を消してから入れ直す。topic は号のページの #tN の N
export const topicKeywords = sqliteTable(
  "topic_keywords",
  {
    issueId: text("issue_id").notNull(),
    topic: integer("topic").notNull(),
    keyword: text("keyword").notNull(),
    key: text("key").notNull(),
  },
  (t) => [primaryKey({ columns: [t.issueId, t.topic, t.key] }), index("topic_keywords_key_issue_idx").on(t.key, t.issueId)],
);

export const stateTweets = sqliteTable(
  "state_tweets",
  {
    id: text("id").primaryKey(),
    author: text("author"),
    authorName: text("author_name"),
    text: text("text"),
    quotedText: text("quoted_text"),
    lang: text("lang"),
    createdAt: text("created_at"),
    likes: integer("likes"),
    retweets: integer("retweets"),
    views: integer("views"),
    urls: text("urls").notNull(),
    fetchedAt: text("fetched_at").notNull(),
    pTech: real("p_tech"),
    pWorth: real("p_worth"),
    importance: real("importance"),
    classifiedAt: text("classified_at"),
    sendId: integer("send_id"),
    receivedAt: text("received_at").notNull(),
  },
  (t) => [index("state_tweets_send_fetched_idx").on(t.sendId, t.fetchedAt), index("state_tweets_fetched_idx").on(t.fetchedAt)],
);

export const stateCollects = sqliteTable(
  "state_collects",
  {
    source: text("source").notNull(),
    localRunId: integer("local_run_id").notNull(),
    startedAt: text("started_at").notNull(),
    finishedAt: text("finished_at"),
    status: text("status").notNull(),
    fetched: integer("fetched"),
    inserted: integer("inserted"),
    classified: integer("classified"),
    errors: text("errors").notNull(),
    receivedAt: text("received_at").notNull(),
  },
  (t) => [
    primaryKey({ columns: [t.source, t.localRunId] }),
    index("state_collects_started_idx").on(t.startedAt),
    index("state_collects_status_finished_idx").on(t.status, t.finishedAt),
  ],
);

export const stateSends = sqliteTable(
  "state_sends",
  {
    id: integer("id").primaryKey({ autoIncrement: true }),
    status: text("status").notNull(),
    startedAt: text("started_at").notNull(),
    finishedAt: text("finished_at"),
    passed: integer("passed"),
    trends: integer("trends"),
    discordMessageIds: text("discord_message_ids"),
    stats: text("stats"),
    error: text("error"),
  },
  (t) => [index("state_sends_status_started_idx").on(t.status, t.startedAt)],
);

export const statePending = sqliteTable(
  "state_pending",
  {
    kind: text("kind").notNull(),
    key: text("key").notNull(),
    body: text("body").notNull(),
    rejected: text("rejected"),
    updatedAt: text("updated_at").notNull(),
  },
  (t) => [primaryKey({ columns: [t.kind, t.key] })],
);

// Web Push の購読。endpoint は購読ごとに push のサービスが発行する URL で、これで1行を見分ける
export const pushSubscriptions = sqliteTable("push_subscriptions", {
  endpoint: text("endpoint").primaryKey(),
  p256dh: text("p256dh").notNull(),
  auth: text("auth").notNull(),
  createdAt: text("created_at").notNull(),
  updatedAt: text("updated_at").notNull(),
});

// トピックのソースのページから取った og:image の URL。画像そのものは置かない。image_url が null の行は、取りに行って画像が無かったか断られた印で、取り直しを止める
export const sourceImages = sqliteTable(
  "source_images",
  {
    url: text("url").primaryKey(),
    imageUrl: text("image_url"),
    status: text("status").notNull(),
    attempts: integer("attempts").notNull(),
    checkedAt: text("checked_at").notNull(),
  },
  (t) => [index("source_images_status_checked_idx").on(t.status, t.checkedAt)],
);
