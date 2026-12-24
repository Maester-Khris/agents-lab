import site from '../../site.config.js';
import './Layout.css';

const LINKS = [
  { id: 'runs', href: '/runs/', label: 'Runs' },
  { id: 'task-pack', href: '/task-pack/', label: 'Task pack' },
  { id: 'decisions', href: '/decisions/', label: 'Decisions' },
];

export default function Layout({ active = null, tag, children }) {
  return (
    <div className="shell">
      <header className="topbar">
        <div className="topbar-inner">
          <a className="brand" href="/">
            <img src="/icon.svg" alt="" width="28" height="28" />
            <span>{site.name}</span>
          </a>
          <nav aria-label="Main" className="nav">
            {LINKS.map((l) => (
              <a key={l.id} href={l.href} aria-current={active === l.id ? 'page' : undefined}>
                {l.label}
              </a>
            ))}
            <a href={site.repoUrl}>GitHub</a>
          </nav>
          {tag ? <span className="page-tag">{tag}</span> : null}
        </div>
      </header>
      <main className="column">{children}</main>
      <footer className="footer">
        <div className="footer-inner">
          <span>{site.name}</span>
          <a href={site.repoUrl}>GitHub</a>
        </div>
      </footer>
    </div>
  );
}
