import { integer, sqliteTable, text } from "void/schema-d1";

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
