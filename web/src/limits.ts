export const PAGE_SIZE = 40;
export const FEED_SIZE = 20;
export const SEARCH_LIMIT = 30;
export const SEARCH_MIN_LENGTH = 2;
export const SEARCH_MAX_LENGTH = 100;
export const FRONT_DAY_ISSUES = 6;
export const FRONT_WORD_ISSUES = 120;
export const FRONT_WORD_TOPICS = 1000;
export const FRONT_KEYWORDS = 30;
export const KEYWORD_LIST_LIMIT = 500;
export const KEYWORD_TOPICS_LIMIT = 100;
export const API_KEYWORDS_DEFAULT = 100;
export const API_KEYWORDS_MAX = 500;

export function apiKeywordLimit(raw: string | undefined): number {
  const value = Number(raw);
  if (raw === undefined || raw.trim() === "" || !Number.isFinite(value)) return API_KEYWORDS_DEFAULT;
  return Math.min(Math.max(Math.trunc(value), 1), API_KEYWORDS_MAX);
}

export const KEYWORD_PAGE_MAX = 100;

export function keywordPage(raw: string | undefined): number {
  const value = Number(raw);
  if (raw === undefined || !Number.isInteger(value) || value < 1) return 1;
  return Math.min(value, KEYWORD_PAGE_MAX);
}

export const PUSH_SUBSCRIPTIONS_MAX = 500;
export const PUSH_BODY_MAX_BYTES = 4096;
export const PUSH_ENDPOINT_MAX_LENGTH = 2048;
export const PUSH_FRESH_HOURS = 6;
export const PUSH_FUTURE_MINUTES = 10;
export const PUSH_TTL_SECONDS = PUSH_FRESH_HOURS * 60 * 60;
export const PUSH_CONCURRENCY = 6;
export const PUSH_TIMEOUT_MS = 5000;
export const PUSH_HEADLINES = 3;
export const PUSH_HEADLINE_MAX_LENGTH = 60;
export const PUSH_TITLE_MAX_LENGTH = 80;
