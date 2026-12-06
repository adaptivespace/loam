import { createHash } from 'node:crypto';
import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import type { Plugin } from 'vite';
import { defineConfig } from 'vitest/config';

// The npm packages the build bundles into the SPA, the fonts' CSS included, as the folders they're in: for the image's
// licence notices (scripts/notices.py), in bundled-packages.json next to this file, never in dist (loam would
// serve it). A module of a package installed inside another's folder counts as the inner one's. Vite's and Rolldown's own
// helpers have virtual ids (\0vite/preload-helper.js, \0rolldown/runtime.js): they count as those packages.
function bundledPackages(): Plugin {
  let root = '';
  return {
    name: 'bundled-packages',
    apply: 'build',
    configResolved(config) {
      root = config.root;
    },
    generateBundle(_options, bundle) {
      const folders = new Set<string>();
      for (const chunk of Object.values(bundle)) {
        if (chunk.type !== 'chunk') continue;
        for (const id of chunk.moduleIds) {
          const tool = /^\0(vite|rolldown)\//.exec(id)?.[1];
          const folder = tool ? join(root, 'node_modules', tool) : /^\0?(.*\/node_modules\/(?:@[^/]+\/)?[^/]+)\//.exec(id)?.[1];
          if (folder) folders.add(relative(root, folder));
        }
      }
      writeFileSync(join(root, 'bundled-packages.json'), `${JSON.stringify([...folders].sort(), null, 1)}\n`);
    },
  };
}

// The service worker's build (ADR 0053): public/sw.js, which Vite copies to dist as it is, gets this build's files
// and an id of their contents and its own. Every file in dist, so the lazily loaded chunks (the note editor, the Reader's
// pages) and the public ones (theme.js, the icons) are there; index.html as `/`, where the server answers it with its CSP
// and style nonce (loam.app). Not the fonts' .woff: every browser with service workers reads their .woff2. Any change
// to any of them, or to the worker's code, changes sw.js and its cache's name, which is what makes a browser install the
// new build.
function appShell(): Plugin {
  let outDir = '';
  return {
    name: 'app-shell',
    apply: 'build',
    configResolved(config) {
      outDir = resolve(config.root, config.build.outDir);
    },
    writeBundle() {
      const files = (readdirSync(outDir, { recursive: true }) as string[])
        .filter((f) => f !== 'sw.js' && !f.endsWith('.woff') && statSync(join(outDir, f)).isFile())
        .map((f) => f.split(sep).join('/'))
        .sort();
      const sw = join(outDir, 'sw.js');
      const template = readFileSync(sw, 'utf8');
      const id = createHash('sha256').update(template);
      for (const f of files) id.update(`\0${f}\0`).update(readFileSync(join(outDir, f)));
      const fill = (source: string, from: string, to: string) => {
        if (!source.includes(from)) throw new Error(`app-shell: public/sw.js has no "${from}" to fill in`);
        return source.replace(from, to);
      };
      const urls = files.map((f) => (f === 'index.html' ? '/' : `/${f}`));
      let source = fill(template, "const BUILD = 'dev';", `const BUILD = '${id.digest('hex').slice(0, 16)}';`);
      source = fill(source, 'const FILES = [];', `const FILES = ${JSON.stringify(urls)};`);
      writeFileSync(sw, source);
    },
  };
}

export default defineConfig({
  plugins: [svelte(), bundledPackages(), appShell()],
  server: { port: 5173, proxy: { '/ui/api': 'http://127.0.0.1:8484', '/health': 'http://127.0.0.1:8484' } },
  // The note editor (CodeMirror with live preview) is one chunk of its own, about 580 KB, fetched when a note opens.
  build: { target: 'es2022', assetsInlineLimit: 0, chunkSizeWarningLimit: 650 },
  test: { include: ['src/**/*.test.ts'], environment: 'node' },
});
