import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { resolve } from 'node:path';
import site from './site.config.js';

// Replaces %SITE_NAME% and %SITE_URL% in every HTML file, in dev and in build.
function siteTokens() {
  const url = site.url.replace(/\/+$/, '');
  return {
    name: 'site-tokens',
    transformIndexHtml: {
      order: 'pre',
      handler: (html) => html.replaceAll('%SITE_NAME%', site.name).replaceAll('%SITE_URL%', url),
    },
  };
}

const page = (folder) => resolve(import.meta.dirname, folder, 'index.html');

export default defineConfig({
  plugins: [react(), siteTokens()],
  build: {
    rollupOptions: {
      input: {
        home: page('.'),
        runs: page('runs'),
        run: page('run'),
        verdict: page('verdict'),
        taskPack: page('task-pack'),
        decisions: page('decisions'),
      },
    },
  },
});
