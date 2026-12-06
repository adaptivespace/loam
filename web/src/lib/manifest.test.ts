import { existsSync, readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { SHARE_TARGET } from './readerfeeds';

// The installed app's icons. The SPA answers a missing file with index.html and a 200, so a wrong path in the
// manifest would fail silently: each icon must be in web/public, a PNG of the size the manifest says.
const publicDir = new URL('../../public/', import.meta.url);
const manifest = JSON.parse(readFileSync(new URL('manifest.webmanifest', publicDir), 'utf8')) as {
  name: string; scope: string; icons: { src: string; sizes: string; type: string; purpose: string }[];
  share_target: { action: string; method: string; params: Record<string, string> };
};

describe('web manifest', () => {
  it('names loam and has an any icon at 192 and 512 and a maskable one', () => {
    expect(manifest.name).toBe('loam');
    expect(manifest.icons.map((i) => `${i.purpose} ${i.sizes}`).sort()).toEqual(['any 192x192', 'any 512x512', 'maskable 512x512']);
  });

  it('offers loam in Android’s Share: a GET to the path the app opens Save a page from, with the names it reads', () => {
    expect(manifest.share_target).toEqual({ action: SHARE_TARGET, method: 'GET', params: { title: 'title', text: 'text', url: 'url' } });
    expect(SHARE_TARGET.startsWith(manifest.scope)).toBe(true);
  });

  it.each(manifest.icons.map((i) => [i.src, i] as const))('%s is a PNG in web/public of its size', (src, icon) => {
    const file = new URL(src.replace(/^\//, ''), publicDir);
    expect(existsSync(file)).toBe(true);
    const png = readFileSync(file);
    expect(png.subarray(1, 4).toString('latin1')).toBe('PNG');
    expect(icon.type).toBe('image/png');
    expect(`${png.readUInt32BE(16)}x${png.readUInt32BE(20)}`).toBe(icon.sizes); // IHDR: width, height
  });
});
