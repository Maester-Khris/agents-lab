import mount from '../mount.jsx';
import Layout from '../components/Layout.jsx';
import { Badge } from '../components/ui.jsx';
import './Decisions.css';

const DECISIONS = [
  {
    title: 'Spending is stopped in code, before each call.',
    text: 'Cloud spend caps and alerts act late, so they are only backstops.',
    badge: { tone: 'pass', label: 'Built' },
  },
  {
    title: 'bwrap first, Cloud Run sandbox later.',
    text: 'Shortest path to a verified verdict. Price then: candidate code shared the sandbox with the hidden check. A task that starts a service is now graded with the two apart; other tasks still share one.',
    badge: { tone: 'pass', label: 'Built' },
  },
  {
    title: 'Candidate code gets its own identity with no roles.',
    text: 'A probe showed an identity with no roles still receives a token, so that token must reach nothing.',
    badge: { tone: 'planned', label: 'Planned' },
  },
  {
    title: 'Never run candidate code in a Cloud Run sandbox without its own image.',
    text: 'Without one, a probe read a file planted in the job.',
    badge: { tone: 'budget', label: 'Rule' },
  },
];

const FIXES = [
  { before: 'A run passed by dropping the disk flush.', fix: 'Tests now require a flush before each reply.' },
  {
    before: 'A planted compiled file could replace a protected module. Found in review.',
    fix: 'Patches with compiled or shadowing files are rejected.',
  },
  { before: 'The first real run failed: the patch held only cache files.', fix: 'The workspace diff leaves them out.' },
];

const LIMITS = [
  'For a task that does not start a service, candidate code shares the sandbox with the hidden check.',
  'No memory or process limit.',
  'By default, the local run log is kept in memory.',
  'Lanes run one after another.',
];

export default function Decisions() {
  return (
    <Layout active="decisions">
      <div className="d-page">
        <h1>Decisions, failures and limits</h1>
        <p className="d-lead">What we chose, what broke, and what this still does not protect.</p>

        <h2 className="d-section">Decisions</h2>
        <ul className="d-list">
          {DECISIONS.map((d) => (
            <li className="d-item" key={d.title}>
              <div className="d-item-head">
                <h3>{d.title}</h3>
                <Badge tone={d.badge.tone}>{d.badge.label}</Badge>
              </div>
              <p>{d.text}</p>
            </li>
          ))}
        </ul>

        <h2 className="d-section">What broke, and the fix</h2>
        <ul className="d-list">
          {FIXES.map((f) => (
            <li key={f.before}>
              <div className="d-pair">
                <div className="d-side">
                  <span className="d-label d-label-before"><span aria-hidden="true">✕ </span>Before</span>
                  <p>{f.before}</p>
                </div>
                <div className="d-side">
                  <span className="d-label d-label-fix"><span aria-hidden="true">✓ </span>Fix</span>
                  <p>{f.fix}</p>
                </div>
              </div>
            </li>
          ))}
        </ul>

        <h2 className="d-section">Known limits</h2>
        <ul className="d-limits">
          {LIMITS.map((l) => (
            <li key={l}>
              <span className="d-warn" aria-hidden="true">△</span>
              <span>{l}</span>
            </li>
          ))}
        </ul>
      </div>
    </Layout>
  );
}

mount(Decisions);
