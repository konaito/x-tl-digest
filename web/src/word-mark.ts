import { keywordKey } from "./issue";
import { ICONS, PREFIX_ICONS, WORD_ICONS, type WordIconData } from "./word-icons";

export function wordIcon(keyword: string): WordIconData | undefined {
  const key = keywordKey(keyword);
  const ref = WORD_ICONS[key] ?? PREFIX_ICONS[key.split(/[\s\-_/.]+/)[0]];
  return ref ? ICONS[ref] : undefined;
}

export function markText(keyword: string): string {
  return [...keyword.normalize("NFKC").replace(/[\s._\-/]+/g, "")].slice(0, 2).join("");
}
