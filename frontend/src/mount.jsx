import { StrictMode } from 'react';
import { createRoot, hydrateRoot } from 'react-dom/client';
import { restoreView } from './lib/hooks.js';
import './styles/base.css';

// The build writes each page's HTML into #root, so the browser only has to wake it up.
export default function mount(Page) {
  const root = document.getElementById('root');
  const app = <StrictMode><Page /></StrictMode>;
  if (root.firstElementChild) hydrateRoot(root, app);
  else createRoot(root).render(app);
  requestAnimationFrame(restoreView);
}
