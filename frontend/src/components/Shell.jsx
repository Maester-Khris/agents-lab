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
  ['blog', '/blog/', 'Blog'],
];

export function Mark() {
  return (
    <svg className="mark" viewBox="0 0 32 32" aria-hidden="true">
      <path d="M4 16.6 8 12.6l5 5L24 6.6l4 4-15 15z" fill="var(--sodium)" />
      <path d="M17 2h2.2v28H17zM21.4 2h2.2v28h-2.2zM25.8 2H28v28h-2.2z" fill="currentColor" />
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

function Header({ active }) {
  const view = useView();
  const [open, setOpen] = useState(false);
  useEffect(() => {
    document.documentElement.classList.toggle('menu-open', open);
    const esc = (e) => e.key === 'Escape' && setOpen(false);
    window.addEventListener('keydown', esc);
    return () => window.removeEventListener('keydown', esc);
  }, [open]);
  return (
    <header className={`top on-petrol on-deep ${open ? 'is-open' : ''}`}>
      <div className="nav wrap">
        <a className="brand" href="/"><Mark /><span>{site.name}</span></a>
        <nav aria-label="Main" id="menu">
          {LINKS.map(([id, href, label]) => (
            <a key={id} href={href} aria-current={active === id ? 'page' : undefined}>{label}</a>
          ))}
          <a href={site.repoUrl}>GitHub</a>
        </nav>
        <ViewSwitch />
        <button type="button" className="menu-btn" aria-expanded={open} aria-controls="menu" onClick={() => setOpen(!open)}>{open ? 'Close' : 'Menu'}</button>
      </div>
      <div role="status">
        {view === 'agent' ? (
          <div className="agent-line"><p className="wrap"><b>Agent view.</b> <span className="agent-long">You are on the agents’ side. </span>The final check and its results are sealed. <button type="button" onClick={() => setView('you')}>Exit</button></p></div>
        ) : null}
      </div>
    </header>
  );
}

function Footer() {
  return (
    <footer className="foot on-petrol on-deep">
      <div className="wrap foot-in">
        <p className="title foot-line">{PROVES} Read the code, read the run, then decide.</p>
        <div className="actions">
          <a className="btn" href="/run/">Open the recorded run</a>
          <a className="btn btn-line" href={site.repoUrl}>View source on GitHub</a>
        </div>
        <ul className="foot-links">
          <li><a className="brand" href="/"><Mark /><span>{site.name}</span></a></li>
          {LINKS.map(([id, href, label]) => <li key={id}><a href={href}>{label}</a></li>)}
          <li><a href="/run/">Recorded run</a></li>
          <li><a href="/verdict/">Verdict</a></li>
          <li><a href={site.repoUrl}>GitHub</a></li>
        </ul>
      </div>
    </footer>
  );
}

export default function Shell({ active = null, children }) {
  return (
    <>
      <a className="skip" href="#main">Skip to content</a>
      <Header active={active} />
      <main id="main">{children}</main>
      <Footer />
    </>
  );
}
