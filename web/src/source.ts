export type SourceLabel = { host: string; path: string };

function decodePath(path: string): string {
  try {
    return decodeURIComponent(path);
  } catch {
    return path;
  }
}

export function sourceLabel(value: string): SourceLabel {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return { host: value, path: "" };
  }
  const path = decodePath(url.pathname).replace(/\/+$/, "");
  return { host: url.hostname.replace(/^www\./, ""), path };
}
