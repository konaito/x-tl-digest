CREATE TABLE `state_collects` (
	`source` text NOT NULL,
	`local_run_id` integer NOT NULL,
	`started_at` text NOT NULL,
	`finished_at` text,
	`status` text NOT NULL,
	`fetched` integer,
	`inserted` integer,
	`classified` integer,
	`errors` text NOT NULL,
	`received_at` text NOT NULL,
	PRIMARY KEY(`source`, `local_run_id`)
);
--> statement-breakpoint
CREATE INDEX `state_collects_started_idx` ON `state_collects` (`started_at`);--> statement-breakpoint
CREATE INDEX `state_collects_status_finished_idx` ON `state_collects` (`status`,`finished_at`);--> statement-breakpoint
CREATE TABLE `state_pending` (
	`kind` text NOT NULL,
	`key` text NOT NULL,
	`body` text NOT NULL,
	`rejected` text,
	`updated_at` text NOT NULL,
	PRIMARY KEY(`kind`, `key`)
);
--> statement-breakpoint
CREATE TABLE `state_sends` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`status` text NOT NULL,
	`started_at` text NOT NULL,
	`finished_at` text,
	`passed` integer,
	`trends` integer,
	`discord_message_ids` text,
	`stats` text,
	`error` text
);
--> statement-breakpoint
CREATE INDEX `state_sends_status_started_idx` ON `state_sends` (`status`,`started_at`);--> statement-breakpoint
CREATE TABLE `state_tweets` (
	`id` text PRIMARY KEY NOT NULL,
	`author` text,
	`author_name` text,
	`text` text,
	`quoted_text` text,
	`lang` text,
	`created_at` text,
	`likes` integer,
	`retweets` integer,
	`views` integer,
	`urls` text NOT NULL,
	`images` text,
	`fetched_at` text NOT NULL,
	`p_tech` real,
	`p_worth` real,
	`importance` real,
	`classified_at` text,
	`send_id` integer,
	`received_at` text NOT NULL
);
--> statement-breakpoint
CREATE INDEX `state_tweets_send_fetched_idx` ON `state_tweets` (`send_id`,`fetched_at`);--> statement-breakpoint
CREATE INDEX `state_tweets_fetched_idx` ON `state_tweets` (`fetched_at`);
