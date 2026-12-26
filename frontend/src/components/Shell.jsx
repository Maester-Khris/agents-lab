import { useEffect, useState } from 'react';
import site from '../../site.config.js';
import { setView, useView } from '../lib/hooks.js';
import { PROVES } from '../lib/words.js';
import './Shell.css';

const LINKS = [
  ['how', '/how-it-works/', 'How it works'],
  ['runs', '/runs/', 'Runs'],
  ['task-pack', '/task-pack/', 'Task pack'],
  ['threat', '/threat-model/', 'Threat model'],
  ['decisions', '/decisions/', 'Decisions'],
];

export function Mark() {
  return (
    <svg className="mark" viewBox="0 0 32 32" aria-hidden="true">
      <path d="M4 16.6 8 12.6l5 5L24 6.6l4 4-15 15z" fill="var(--sodium)" />
      <path d="M17 2h2.2v28H17zM21.4 2h2.2v28h-2.2zM25.8 2H28v28h-2.2z" fill="currentColor" />
    </svg>
  );
}

// Bends whatever sits behind it into ribs, the way the wall on the home page does. Wide ribs are for very large type.
const rib = (w) => `data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='${w}' height='16'%3E%3ClinearGradient id='g'%3E%3Cstop stop-color='rgb(255,128,0)'/%3E%3Cstop offset='1' stop-color='rgb(0,128,0)'/%3E%3C/linearGradient%3E%3Crect width='${w}' height='16' fill='url(%23g)'/%3E%3C/svg%3E`;
function FluteFilters() {
  return (
    <svg width="0" height="0" style={{ position: 'absolute' }} aria-hidden="true">
      {[['flute', 16, 58], ['flute-wide', 64, 620]].map(([id, w, scale]) => (
        <filter key={id} id={id} x="0" y="0" width="100%" height="100%" colorInterpolationFilters="sRGB">
          <feImage href={rib(w)} x="0" y="0" width={w} height="16" result="rib" />
          <feTile in="rib" result="ribs" />
          <feDisplacementMap in="SourceGraphic" in2="ribs" scale={scale} xChannelSelector="R" yChannelSelector="G" />
        </filter>
      ))}
    </svg>
  );
}

function ViewSwitch() {
  const view = useView();
  return (
    <div className="view-switch" role="group" aria-label="View this site as">
      <span className="view-label">View as</span>
      {[['you', 'You'], ['agent', 'Agent']].map(([id, label]) => (
        <button key={id} type="button" aria-pressed={view === id} onClick={() => setView(id)}>{label}</button>
      ))}
    </div>
  );
}

function Nav({ active }) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    document.documentElement.classList.toggle('menu-open', open);
    const esc = (e) => e.key === 'Escape' && setOpen(false);
    window.addEventListener('keydown', esc);
    return () => window.removeEventListener('keydown', esc);
  }, [open]);
  return (
    <header className={`nav on-petrol ${open ? 'is-open' : ''}`}>
      <a className="brand" href="/"><Mark /><span>{site.name}</span></a>
      <nav aria-label="Main" id="menu">
        {LINKS.map(([id, href, label]) => (
          <a key={id} href={href} aria-current={active === id ? 'page' : undefined}>{label}</a>
        ))}
        <a href={site.repoUrl}>GitHub</a>
      </nav>
      <ViewSwitch />
      <button type="button" className="menu-btn" aria-expanded={open} aria-controls="menu" onClick={() => setOpen(!open)}>{open ? 'Close' : 'Menu'}</button>
    </header>
  );
}

function AgentBar() {
  const view = useView();
  return (
    <div className="agent-bar" role="status">
      {view === 'agent' ? <p>You are on the agents’ side. The final check and its results are behind glass. <button type="button" onClick={() => setView('you')}>Go back to your side</button></p> : null}
    </div>
  );
}

function Footer() {
  return (
    <footer className="foot on-petrol on-deep">
      <div className="wrap foot-top">
        <p className="head foot-line">{PROVES} Read the code, read the run, then decide.</p>
        <div className="actions">
          <a className="btn" href="/run/">Open the recorded run</a>
          <a className="btn btn-line" href={site.repoUrl}>View source on GitHub</a>
        </div>
        <ul className="foot-links">
          {LINKS.map(([id, href, label]) => <li key={id}><a href={href}>{label}</a></li>)}
          <li><a href="/run/">Recorded run</a></li>
          <li><a href="/verdict/">Verdict</a></li>
          <li><a href={site.repoUrl}>GitHub</a></li>
        </ul>
      </div>
      <div className="foot-word" aria-hidden="true"><span>{site.name}</span><i /></div>
    </footer>
  );
}

export default function Shell({ active = null, children }) {
  return (
    <>
      <a className="skip" href="#main">Skip to content</a>
      <FluteFilters />
      <Nav active={active} />
      <main id="main">{children}</main>
      <Footer />
      <AgentBar />
    </>
  );
}
