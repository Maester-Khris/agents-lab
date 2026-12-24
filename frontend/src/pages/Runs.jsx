import { useState } from 'react';
import mount from '../mount.jsx';
import Layout from '../components/Layout.jsx';
import { Badge } from '../components/ui.jsx';
import { usd, pct } from '../components/format.js';
import runs from '../data/runs.json';
import './Runs.css';

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const STATUS = {
  passed: { tone: 'pass', word: 'Pass', icon: '✓' },
  failed: { tone: 'fail', word: 'Fail', icon: '✕' },
};
// Only the detailed run has a page.
const DETAILED = 'Smoke run 5';

function shortDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? '');
  return m ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]}` : '–';
}

function gainText(run) {
  if (run.gain === null || run.gain === undefined) return '–';
  return `+${pct(run.gain)}`;
}

function StatusBadge({ status }) {
  const s = STATUS[status];
  return s ? <Badge tone={s.tone}>{s.word}</Badge> : <Badge>{status ?? '–'}</Badge>;
}

function RunName({ run }) {
  return run.label === DETAILED ? <a href="/run/">{run.label}</a> : <span>{run.label}</span>;
}

function Row({ run }) {
  return (
    <li className="run-row">
      <div className="run-cell run-name">
        <RunName run={run} />
        <span className="run-note">{run.note}</span>
      </div>
      <div className="run-cell" data-label="Status"><StatusBadge status={run.status} /></div>
      <div className="run-cell run-gain" data-label="p95 gain">{gainText(run)}</div>
      <div className="run-cell run-num" data-label="Model calls">{run.model_calls ?? '–'} / {run.max_model_calls ?? '–'}</div>
      <div className="run-cell run-num" data-label="Counted cost">{usd(run.spent_micro_usd)} / {usd(run.max_micro_usd)}</div>
      <div className="run-cell run-date" data-label="Started">{shortDate(run.date)}</div>
    </li>
  );
}

export default function Runs() {
  const [filter, setFilter] = useState('all');
  const present = Object.keys(STATUS).filter((k) => runs.some((r) => r.status === k));
  const shown = filter === 'all' ? runs : runs.filter((r) => r.status === filter);

  return (
    <Layout active="runs">
      <div className="page-head">
        <h1>Runs</h1>
        <div className="planned-action">
          <button type="button" className="btn-disabled" disabled>+ New run</button>
          <Badge tone="planned">Planned</Badge>
        </div>
      </div>

      <div className="chips" role="group" aria-label="Filter by status">
        <button type="button" className="chip" aria-pressed={filter === 'all'} onClick={() => setFilter('all')}>
          All
        </button>
        {present.map((k) => (
          <button key={k} type="button" className="chip" aria-pressed={filter === k} onClick={() => setFilter(k)}>
            <span aria-hidden="true">{STATUS[k].icon}</span> {STATUS[k].word}
          </button>
        ))}
      </div>

      <p className="muted" aria-live="polite">
        Showing {shown.length} of {runs.length} runs.
      </p>

      <div className="runs-table">
        <div className="run-head" aria-hidden="true">
          <span>Run</span><span>Status</span><span>p95 gain</span><span>Model calls</span><span>Counted cost</span><span>Started</span>
        </div>
        <ul className="run-list">
          {shown.map((r) => <Row key={r.label} run={r} />)}
        </ul>
      </div>
    </Layout>
  );
}

mount(Runs);
