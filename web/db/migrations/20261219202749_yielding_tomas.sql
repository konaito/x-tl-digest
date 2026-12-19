CREATE TABLE `source_images` (
	`url` text PRIMARY KEY NOT NULL,
	`image_url` text,
	`status` text NOT NULL,
	`attempts` integer NOT NULL,
	`checked_at` text NOT NULL
);
--> statement-breakpoint
CREATE INDEX `source_images_status_checked_idx` ON `source_images` (`status`,`checked_at`);