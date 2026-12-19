CREATE TABLE `issues` (
	`id` text PRIMARY KEY NOT NULL,
	`sent_at` text NOT NULL,
	`subject` text NOT NULL,
	`title` text NOT NULL,
	`stats` text NOT NULL,
	`language` text NOT NULL,
	`source` text NOT NULL,
	`topic_count` integer NOT NULL,
	`topic_titles` text NOT NULL,
	`search_text` text NOT NULL,
	`body` text NOT NULL,
	`created_at` text NOT NULL,
	`updated_at` text NOT NULL
);
