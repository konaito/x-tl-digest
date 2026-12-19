export const PAGE_SIZE = 40;
export const FEED_SIZE = 20;
export const SEARCH_LIMIT = 30;
export const SEARCH_MIN_LENGTH = 2;
export const SEARCH_MAX_LENGTH = 100;
export const FRONT_ISSUES = 2;
export const FRONT_KEYWORDS = 20;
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
