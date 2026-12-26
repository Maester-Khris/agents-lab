import { createServer, defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { createElement } from 'react';
import { renderToString } from 'react-dom/server';
import { resolve } from 'node:path';
import site from './site.config.js';

const PAGES = {
  '.': 'Home',
  'how-it-works': 'HowItWorks',
  runs: 'Runs',
  run: 'Run',
  verdict: 'Verdict',
  'task-pack': 'TaskPack',
  'threat-model': 'ThreatModel',
  decisions: 'Decisions',
};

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

// Build only: renders each page to HTML, so the text is there before (and without) JavaScript.
function prerender() {
  let server;
  return {
    name: 'prerender',
    apply: 'build',
    async buildStart() {
      server = await createServer({
        configFile: false, mode: 'production', plugins: [react()], appType: 'custom', logLevel: 'error',
        server: { middlewareMode: true, hmr: false, ws: false }, optimizeDeps: { noDiscovery: true },
      });
    },
    transformIndexHtml: {
      order: 'pre',
      async handler(html, { path }) {
        const page = PAGES[path.replace(/^\/|\/?index\.html$/g, '') || '.'];
        const { default: Page } = await server.ssrLoadModule(`/src/pages/${page}.jsx`);
        return html.replace('<div id="root"></div>', () => `<div id="root">${renderToString(createElement(Page))}</div>`);
      },
    },
    async buildEnd() { await server?.close(); },
  };
}

export default defineConfig({
  plugins: [react(), siteTokens(), prerender()],
  build: {
    rollupOptions: {
      input: Object.fromEntries(Object.entries(PAGES).map(([folder, name]) => [name, resolve(import.meta.dirname, folder, 'index.html')])),
    },
  },
});
