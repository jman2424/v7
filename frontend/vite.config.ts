import {readFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {sectionIndexPlugin} from './scripts/section-index.mjs';
import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig, type Plugin } from 'vite';

const backend = process.env.V7_BACKEND_ORIGIN ?? 'http://127.0.0.1:5055';
const base = (process.env.V7_CONSOLE_BASE_PATH || '') as '' | `/${string}`;

/**
 * While the console is English-only (consoleLanguageChoice === false in i18n.ts),
 * avoid bundling ~540 KB of unused locale JSON into the initial client chunk.
 * English keys are identity strings; flipping consoleLanguageChoice to true
 * automatically restores full multi-language bundling without touching this file.
 */
function pruneUnusedConsoleLocales(): Plugin {
  const i18nPath = fileURLToPath(new URL('./src/lib/i18n.ts', import.meta.url));
  const emptyDict = '{"en":{},"es":{},"fr":{},"ar":{}}';
  return {
    name: 'v7-prune-unused-console-locales',
    enforce: 'pre',
    load(id) {
      if (!id.replace(/\\/g, '/').includes('/dashboard/static/i18n/') || !id.endsWith('.json')) {
        return null;
      }
      const source = readFileSync(i18nPath, 'utf8');
      if (/consoleLanguageChoice(?:\s*:\s*boolean)?\s*=\s*false\b/.test(source)) {
        return emptyDict;
      }
      return null;
    }
  };
}

export default defineConfig({
  plugins: [
    pruneUnusedConsoleLocales(),
    tailwindcss(),
    sectionIndexPlugin(fileURLToPath(new URL('./src/lib',import.meta.url))),
    sveltekit({ adapter: adapter(), paths: { base } })
  ],
  server: {
    proxy: {
      '/api': {
        target: backend,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, '')
      }
    }
  }
});
