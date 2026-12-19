CREATE TABLE `topic_keywords` (
	`issue_id` text NOT NULL,
	`topic` integer NOT NULL,
	`keyword` text NOT NULL,
	`key` text NOT NULL,
	PRIMARY KEY(`issue_id`, `topic`, `key`)
);
--> statement-breakpoint
CREATE INDEX `topic_keywords_key_issue_idx` ON `topic_keywords` (`key`,`issue_id`);