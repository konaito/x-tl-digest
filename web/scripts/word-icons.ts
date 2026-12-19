import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { keywordKey } from "../src/issue";

type Source = "lobe" | "si";
type IconRef = `${Source}/${string}`;

const ROOT = join(import.meta.dir, "..");
const OUTPUT = join(ROOT, "src", "word-icons.ts");
const LOBE_DIR = join(ROOT, "node_modules", "@lobehub", "icons-static-svg", "icons");
const SI_DIR = join(ROOT, "node_modules", "simple-icons");

const WORDS: Record<string, IconRef> = {
  Anthropic: "lobe/anthropic",
  "Claude Code": "lobe/claudecode",
  Codex: "lobe/codex",
  OpenAI: "lobe/openai",
  Claude: "lobe/claude",
  MCP: "lobe/mcp",
  Muse: "lobe/muse",
  Cloudflare: "lobe/cloudflare",
  Google: "lobe/google",
  Antigravity: "lobe/antigravity",
  Gemini: "lobe/gemini",
  "Cloudflare Workers": "si/cloudflareworkers",
  Cursor: "lobe/cursor",
  "Grok Bot": "lobe/grokbot",
  GitHub: "lobe/github",
  "Google AI Studio": "lobe/aistudio",
  Meta: "lobe/meta",
  Qwen: "lobe/qwen",
  Vercel: "lobe/vercel",
  OpenCode: "lobe/opencode",
  ChatGPT: "lobe/openai",
  "AI SDK": "si/aisdk",
  Chrome: "si/googlechrome",
  "Google Chrome": "si/googlechrome",
  DeepSeek: "lobe/deepseek",
  "Hermes Agent": "lobe/hermesagent",
  "Nano Banana": "lobe/nanobanana",
  "Node.js": "si/nodedotjs",
  Python: "si/python",
  "1Password": "si/1password",
  Colab: "lobe/colab",
  Electron: "si/electron",
  Linux: "si/linux",
  OpenRouter: "lobe/openrouter",
  "App Store": "si/appstore",
  Apple: "lobe/apple",
  Devin: "lobe/devin",
  Go: "si/go",
  Kimi: "lobe/kimi",
  "Next.js": "si/nextdotjs",
  "Nous Research": "lobe/nousresearch",
  Shopify: "si/shopify",
  Tailscale: "si/tailscale",
  Alibaba: "lobe/alibaba",
  AWS: "lobe/aws",
  Cohere: "lobe/cohere",
  Copilot: "lobe/copilot",
  Discord: "si/discord",
  Expo: "si/expo",
  Firecrawl: "lobe/firecrawl",
  Fujitsu: "si/fujitsu",
  "Gemini CLI": "lobe/geminicli",
  Gemma: "lobe/gemma",
  "GitHub Actions": "si/githubactions",
  "Google Cloud": "lobe/googlecloud",
  "Google DeepMind": "si/deepmind",
  "Google Play": "si/googleplay",
  Hono: "si/hono",
  iOS: "si/ios",
  Linear: "si/linear",
  macOS: "si/macos",
  NotebookLM: "lobe/notebooklm",
  NVIDIA: "lobe/nvidia",
  Obsidian: "lobe/obsidian",
  Puppeteer: "si/puppeteer",
  React: "si/react",
  Reddit: "si/reddit",
  Resend: "si/resend",
  Stripe: "si/stripe",
  Supabase: "si/supabase",
  "three.js": "si/threedotjs",
  Turbopack: "si/turbopack",
  TypeScript: "si/typescript",
  "Uber Eats": "si/ubereats",
  Visa: "si/visa",
  WebAssembly: "si/webassembly",
  "Y Combinator": "si/ycombinator",
  Asana: "si/asana",
  Axios: "si/axios",
  Azure: "lobe/azure",
  Bitcoin: "si/bitcoin",
  Blender: "si/blender",
  Bun: "si/bun",
  "Cloudflare Pages": "si/cloudflarepages",
  Cisco: "si/cisco",
  Coinbase: "si/coinbase",
  curl: "si/curl",
  ElevenLabs: "lobe/elevenlabs",
  ESLint: "si/eslint",
  fal: "lobe/fal",
  Firebase: "si/firebase",
  "Fish Audio": "lobe/fishaudio",
  Fortnite: "si/fortnite",
  "Google Maps": "si/googlemaps",
  "Google Pay": "si/googlepay",
  Grok: "lobe/grok",
  "Hugging Face": "lobe/huggingface",
  iMessage: "si/imessage",
  Instagram: "si/instagram",
  LINE: "si/line",
  Lovable: "lobe/lovable",
  Manus: "lobe/manus",
  Markdown: "si/markdown",
  Mistral: "lobe/mistral",
  MySQL: "si/mysql",
  Notion: "lobe/notion",
  OpenStreetMap: "si/openstreetmap",
  Palantir: "si/palantir",
  Proxmox: "si/proxmox",
  "Raspberry Pi": "si/raspberrypi",
};

const PREFIXES: Record<string, IconRef> = {
  anthropic: "lobe/anthropic",
  apple: "lobe/apple",
  aws: "lobe/aws",
  chatgpt: "lobe/openai",
  claude: "lobe/claude",
  cloudflare: "lobe/cloudflare",
  codex: "lobe/codex",
  cursor: "lobe/cursor",
  deepseek: "lobe/deepseek",
  gemini: "lobe/gemini",
  github: "lobe/github",
  google: "lobe/google",
  gpt: "lobe/openai",
  grok: "lobe/grok",
  meta: "lobe/meta",
  muse: "lobe/muse",
  nvidia: "lobe/nvidia",
  openai: "lobe/openai",
  qwen: "lobe/qwen",
  vercel: "lobe/vercel",
};

type GeneratedPath = { d: string; opacity?: number };
export type GeneratedIcon = { title: string; source: "Lobe Icons" | "Simple Icons"; fillRule: "evenodd" | "nonzero"; paths: GeneratedPath[] };

function attributes(tag: string): Map<string, string> {
  const found = new Map<string, string>();
  for (const [, name, value] of tag.matchAll(/\s([a-zA-Z:-]+)="([^"]*)"/g)) found.set(name, value);
  return found;
}

function elements(svg: string): string[] {
  return [...svg.matchAll(/<([a-zA-Z]+)[\s>]/g)].map((m) => m[1]);
}

function lobeIcon(slug: string): GeneratedIcon {
  const svg = readFileSync(join(LOBE_DIR, `${slug}.svg`), "utf8");
  const unexpected = elements(svg).filter((name) => !["svg", "title", "path"].includes(name));
  if (unexpected.length) throw new Error(`lobe/${slug}: path 以外の要素 ${unexpected.join(", ")} がある`);
  const root = attributes(svg.match(/<svg[^>]*>/)?.[0] ?? "");
  if (root.get("fill") !== "currentColor") throw new Error(`lobe/${slug}: 単色の版ではない`);
  const paths = [...svg.matchAll(/<path[^>]*>/g)].map(([tag]) => {
    const attrs = attributes(tag);
    const extra = [...attrs.keys()].filter((name) => !["d", "clip-rule", "fill-rule", "fill-opacity", "opacity"].includes(name));
    if (extra.length) throw new Error(`lobe/${slug}: path に ${extra.join(", ")} がある`);
    if (attrs.has("fill-rule") && attrs.get("fill-rule") !== root.get("fill-rule")) throw new Error(`lobe/${slug}: path ごとに fill-rule が違う`);
    const given = attrs.get("fill-opacity") ?? attrs.get("opacity");
    const opacity = given === undefined ? undefined : Number(given);
    if (opacity !== undefined && !(opacity >= 0 && opacity <= 1)) throw new Error(`lobe/${slug}: fill-opacity が 0〜1 でない`);
    return opacity === undefined ? { d: attrs.get("d") ?? "" } : { d: attrs.get("d") ?? "", opacity };
  });
  if (!paths.length || paths.some((path) => !path.d)) throw new Error(`lobe/${slug}: path が無い`);
  const title = svg.match(/<title>([^<]*)<\/title>/)?.[1] ?? slug;
  return { title, source: "Lobe Icons", fillRule: root.get("fill-rule") === "evenodd" ? "evenodd" : "nonzero", paths };
}

type SimpleIconData = { title: string; slug?: string; license?: { type: string } };

function simpleIcon(slug: string, data: SimpleIconData[]): GeneratedIcon {
  const entry = data.find((icon) => icon.slug === slug) ?? data.find((icon) => !icon.slug && icon.title.toLowerCase() === slug);
  if (!entry) throw new Error(`si/${slug}: simple-icons.json に無い`);
  if (entry.license && entry.license.type !== "CC0-1.0") throw new Error(`si/${slug}: 個別のライセンス ${JSON.stringify(entry.license)} があるので使わない`);
  const svg = readFileSync(join(SI_DIR, "icons", `${slug}.svg`), "utf8");
  const unexpected = elements(svg).filter((name) => !["svg", "title", "path"].includes(name));
  if (unexpected.length) throw new Error(`si/${slug}: path 以外の要素 ${unexpected.join(", ")} がある`);
  const paths = [...svg.matchAll(/<path[^>]*>/g)].map(([tag]) => ({ d: attributes(tag).get("d") ?? "" }));
  if (paths.length !== 1 || !paths[0].d) throw new Error(`si/${slug}: path が1本ではない`);
  return { title: entry.title, source: "Simple Icons", fillRule: "nonzero", paths };
}

export function render(): string {
  const raw = JSON.parse(readFileSync(join(SI_DIR, "data", "simple-icons.json"), "utf8")) as SimpleIconData[] | { icons: SimpleIconData[] };
  const data = Array.isArray(raw) ? raw : raw.icons;
  const refs = [...new Set([...Object.values(WORDS), ...Object.values(PREFIXES)])].sort();
  const icons: Record<string, GeneratedIcon> = {};
  for (const ref of refs) {
    const [source, slug] = ref.split("/") as [Source, string];
    icons[ref] = source === "lobe" ? lobeIcon(slug) : simpleIcon(slug, data);
  }
  const words: Record<string, IconRef> = {};
  for (const [word, ref] of Object.entries(WORDS)) {
    const key = keywordKey(word);
    if (words[key]) throw new Error(`${word}: 照合キー ${key} が重なる`);
    words[key] = ref;
  }
  const sortedWords = Object.fromEntries(Object.entries(words).sort(([a], [b]) => a.localeCompare(b)));
  const versions = ["@lobehub/icons-static-svg", "simple-icons"].map((name) => {
    const pkg = JSON.parse(readFileSync(join(ROOT, "node_modules", ...name.split("/"), "package.json"), "utf8")) as { version: string; license: string };
    return `${name}@${pkg.version}（${pkg.license}）`;
  });
  return [
    `// scripts/word-icons.ts で ${versions.join("、")}から作った。手で直さず、bun scripts/word-icons.ts で作り直す。`,
    `// 2つのアイコン集の著作権表示と許諾文は public/third-party-notices.txt にある。`,
    `export type WordIconData = { title: string; source: "Lobe Icons" | "Simple Icons"; fillRule: "evenodd" | "nonzero"; paths: { d: string; opacity?: number }[] };`,
    "",
    `export const ICONS: Record<string, WordIconData> = ${JSON.stringify(icons, null, 2)};`,
    "",
    `export const WORD_ICONS: Record<string, string> = ${JSON.stringify(sortedWords, null, 2)};`,
    "",
    `export const PREFIX_ICONS: Record<string, string> = ${JSON.stringify(PREFIXES, null, 2)};`,
    "",
  ].join("\n");
}

if (import.meta.main) {
  writeFileSync(OUTPUT, render());
  console.log(`wrote ${OUTPUT}`);
}
