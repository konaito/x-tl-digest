import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { generateFavicon, generateMaskableAsset, generateTransparentAsset } from "@vite-pwa/assets-generator/api";
import sharp from "sharp";

const PUBLIC = join(import.meta.dir, "..", "public");
const MARK = join(PUBLIC, "mark.svg");
const MARK_VIEWBOX_WIDTH = 36;
const RENDER_WIDTH = 2048;
const PNG = { compressionLevel: 9 } as const;
const WHITE = { r: 255, g: 255, b: 255, alpha: 1 };
const CLEAR = { r: 255, g: 255, b: 255, alpha: 0 };

const ON_WHITE = [
  { name: "pwa-192x192.png", size: 192, padding: 0.26 },
  { name: "pwa-512x512.png", size: 512, padding: 0.26 },
  { name: "apple-touch-icon-180x180.png", size: 180, padding: 0.26 },
  { name: "maskable-icon-512x512.png", size: 512, padding: 0.42 },
];
const FAVICON = { name: "favicon.ico", size: 48, padding: 0.06 };

async function trimmedMark(): Promise<Buffer> {
  const density = (72 * RENDER_WIDTH) / MARK_VIEWBOX_WIDTH;
  return sharp(readFileSync(MARK), { density }).trim().png().toBuffer();
}

const mark = await trimmedMark();

for (const icon of ON_WHITE) {
  const image = await generateMaskableAsset("png", mark, icon.size, {
    padding: icon.padding,
    resizeOptions: { fit: "contain", background: WHITE },
    outputOptions: PNG,
  });
  writeFileSync(join(PUBLIC, icon.name), await image.toBuffer());
}

const faviconPng = await generateTransparentAsset("png", mark, FAVICON.size, {
  padding: FAVICON.padding,
  resizeOptions: { fit: "contain", background: CLEAR },
  outputOptions: PNG,
});
writeFileSync(join(PUBLIC, FAVICON.name), await generateFavicon("png", await faviconPng.toBuffer()));

console.log([...ON_WHITE, FAVICON].map((icon) => `public/${icon.name}`).join("\n"));
