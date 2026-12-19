export type SourceLabel = { host: string; path: string };

const TRACKING_PARAM = /^(utm_.+|fbclid|gclid)$/;

function decode(text: string): string {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

export function sourceLabel(value: string): SourceLabel {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return { host: value, path: "" };
  }
  const params = new URLSearchParams(url.search);
  for (const key of [...params.keys()]) if (TRACKING_PARAM.test(key)) params.delete(key);
  const query = params.toString();
  const pathname = decode(url.pathname);
  const path = query ? `${pathname}?${decode(query)}` : pathname.replace(/\/+$/, "");
  return { host: url.hostname.replace(/^www\./, ""), path };
}
