import { describe, expect, test } from "bun:test";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import sharp from "sharp";

const PUBLIC = join(import.meta.dir, "..", "public");
const MARK_RGB = [0xef, 0x49, 0x23];
const OLD_BLUE_RGB = [0x1d, 0x4e, 0xd8];
const MASKABLE_SAFE_RADIUS = 0.4;

type Pixels = { width: number; height: number; data: Buffer };
type Manifest = { icons: { src: string; sizes: string; type: string; purpose: string }[] };

async function pixels(image: Buffer): Promise<Pixels> {
  const { data, info } = await sharp(image).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  return { width: info.width, height: info.height, data };
}

function pngInsideIco(ico: Buffer): Buffer {
  const entry = 6;
  const size = ico.readUInt32LE(entry + 8);
  const offset = ico.readUInt32LE(entry + 12);
  return ico.subarray(offset, offset + size);
}

function near(p: Pixels, i: number, rgb: number[], tolerance = 20): boolean {
  return p.data[i + 3] > 200 && rgb.every((c, k) => Math.abs(p.data[i + k] - c) <= tolerance);
}

function rgbaAt(p: Pixels, x: number, y: number): number[] {
  const i = (y * p.width + x) * 4;
  return [...p.data.subarray(i, i + 4)];
}

function survey(p: Pixels) {
  let mark = 0;
  let blue = 0;
  let minX = p.width;
  let minY = p.height;
  let maxX = -1;
  let maxY = -1;
  let farthest = 0;
  const cx = (p.width - 1) / 2;
  const cy = (p.height - 1) / 2;
  for (let y = 0; y < p.height; y++) {
    for (let x = 0; x < p.width; x++) {
      const i = (y * p.width + x) * 4;
      if (near(p, i, OLD_BLUE_RGB)) blue++;
      const ink = p.data[i + 3] > 16 && (p.data[i] < 245 || p.data[i + 1] < 245 || p.data[i + 2] < 245);
      if (ink) farthest = Math.max(farthest, Math.hypot(x - cx, y - cy) / p.width);
      if (!near(p, i, MARK_RGB)) continue;
      mark++;
      minX = Math.min(minX, x);
      maxX = Math.max(maxX, x);
      minY = Math.min(minY, y);
      maxY = Math.max(maxY, y);
    }
  }
  return {
    markShare: mark / (p.width * p.height),
    blue,
    offsetX: ((minX + maxX) / 2 - cx) / p.width,
    offsetY: ((minY + maxY) / 2 - cy) / p.height,
    farthest,
  };
}

const manifest = JSON.parse(readFileSync(join(PUBLIC, "manifest.webmanifest"), "utf8")) as Manifest;

describe("PWA のアイコンは mark.svg の印", () => {
  const squares = [
    ...manifest.icons.map((icon) => ({ src: icon.src, size: Number(icon.sizes.split("x")[0]), purpose: icon.purpose })),
    { src: "/apple-touch-icon-180x180.png", size: 180, purpose: "apple" },
  ];

  for (const icon of squares) {
    test(`${icon.src}（${icon.purpose}）は白地の正方形の真ん中に朱色の印があり、古い青が無い`, async () => {
      const p = await pixels(readFileSync(join(PUBLIC, icon.src)));
      const seen = survey(p);
      expect([p.width, p.height]).toEqual([icon.size, icon.size]);
      expect(rgbaAt(p, 0, 0)).toEqual([255, 255, 255, 255]);
      expect(rgbaAt(p, p.width - 1, p.height - 1)).toEqual([255, 255, 255, 255]);
      expect(seen.blue).toBe(0);
      expect(seen.markShare).toBeGreaterThan(0.05);
      expect(Math.abs(seen.offsetX)).toBeLessThan(0.02);
      expect(Math.abs(seen.offsetY)).toBeLessThan(0.02);
    });
  }

  test("maskable の印は、中心から幅の 40% の円（安全域）の内側に収まる", async () => {
    const maskable = manifest.icons.find((icon) => icon.purpose === "maskable");
    expect(maskable).toBeDefined();
    const seen = survey(await pixels(readFileSync(join(PUBLIC, maskable!.src))));
    expect(seen.farthest).toBeLessThan(MASKABLE_SAFE_RADIUS);
  });

  test("favicon.ico は 48px の透明地に朱色の印がある（タブに出る mark.svg と同じ透明地）", async () => {
    const p = await pixels(pngInsideIco(readFileSync(join(PUBLIC, "favicon.ico"))));
    const seen = survey(p);
    expect([p.width, p.height]).toEqual([48, 48]);
    expect(rgbaAt(p, 0, 0)[3]).toBe(0);
    expect(seen.blue).toBe(0);
    expect(seen.markShare).toBeGreaterThan(0.05);
  });

  test("古い印のファイル（favicon.svg、pwa-64x64.png）を残さない", () => {
    expect(existsSync(join(PUBLIC, "favicon.svg"))).toBe(false);
    expect(existsSync(join(PUBLIC, "pwa-64x64.png"))).toBe(false);
  });
});
