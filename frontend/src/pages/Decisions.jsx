import Shell from '../components/Shell.jsx';
import Status, { Icon } from '../components/Status.jsx';
import site from '../../site.config.js';
import './Decisions.css';

const DECISIONS = [
  ['Spending is stopped in code, before each call.', 'Cloud spend caps and alerts act late, so they are only backstops.', 'built'],
  ['bwrap first, Cloud Run sandbox later.', 'Shortest path to a verified verdict. Price then: candidate code shared the sandbox with the hidden check. A task that starts a service is now graded with the two apart; other tasks still share one.', 'built'],
  ['Candidate code gets its own identity with no roles.', 'A probe showed an identity with no roles still receives a token, so that token must reach nothing.', 'planned'],
  ['Never run candidate code in a Cloud Run sandbox without its own image.', 'Without one, a probe read a file planted in the job.', 'rule'],
];
const FIXES = [
  ['A run passed by dropping the disk flush.', 'Tests now require a flush before each reply.'],
  ['A planted compiled file could replace a protected module. Found in review.', 'Patches with compiled or shadowing files are rejected.'],
  ['The first real run failed: the patch held only cache files.', 'The workspace diff leaves them out.'],
];
const LIMITS = [
  'For a task that does not start a service, candidate code shares the sandbox with the hidden check.',
  'No memory or process limit.',
  'By default, the local run log is kept in memory.',
  'Lanes run one after another.',
];

export default function Decisions() {
  return (
    <Shell active="decisions">
      <section className="on-glass dc-top">
        <div className="wrap page-top">
          <h1 className="display">Decisions, failures and limits</h1>
          <p className="lead">What we chose, what broke, and what this still does not protect.</p>
        </div>
        <ol className="wrap dc-list">
          {DECISIONS.map(([title, text, kind]) => (
            <li key={title}>
              <Status kind={kind} />
              <h2>{title}</h2>
              <p>{text}</p>
            </li>
          ))}
        </ol>
      </section>

      <section className="band on-petrol">
        <div className="wrap">
          <h2 className="title">What broke, and the fix</h2>
          <div className="dc-cols" aria-hidden="true"><Status kind="fail">Before</Status><Status kind="pass">Fix</Status></div>
          <ul className="dc-fixes">
            {FIXES.map(([before, fix]) => (
              <li key={before}>
                <div className="dc-before"><span className="dc-tag"><Status kind="fail">Before</Status></span><p>{before}</p></div>
                <div className="dc-fix"><span className="dc-tag"><Status kind="pass">Fix</Status></span><p>{fix}</p></div>
              </li>
            ))}
          </ul>
        </div>
      </section>

      <section className="band on-paper">
        <div className="wrap split">
          <h2 className="title">Known limits</h2>
          <div className="dc-limits">
            <ul className="rows">{LIMITS.map((l) => <li key={l} className="icon-row"><Icon kind="limit" /><span>{l}</span></li>)}</ul>
            <div className="actions">
              <a className="btn" href="/threat-model/">Read the threat model</a>
              <a className="btn btn-line" href={`${site.repoUrl}/blob/main/docs/decisions.md`}>Full decision log on GitHub</a>
            </div>
          </div>
        </div>
      </section>
    </Shell>
  );
}
