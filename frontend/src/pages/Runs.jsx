import { useState } from 'react';
import Shell from '../components/Shell.jsx';
import Status, { Icon } from '../components/Status.jsx';
import Sealed from '../components/Sealed.jsx';
import { pct, usd } from '../lib/format.js';
import { shortDate } from '../lib/words.js';
import { useView } from '../lib/hooks.js';
import runs from '../data/runs.json';
import task from '../data/task.json';
import './Runs.css';

const KIND = { passed: 'pass', failed: 'fail' };
// Only the detailed run has a page.
const DETAILED = 'Smoke run 5';
const bar = task.check?.min_gain ?? 0;

function Use({ label, used, max, text }) {
  return (
    <div className="ru-use">
      <span className="mute">{label}</span><span className="num">{text}</span>
      <i style={{ '--u': max ? Math.min(1, used / max) : 0 }} aria-hidden="true" />
    </div>
  );
}

function Row({ run }) {
  const open = run.label === DETAILED;
  const has = run.gain !== null && run.gain !== undefined;
  return (
    <li className={`ru-row ru-${KIND[run.status]} ${open ? 'is-open' : ''}`}>
      <div className="ru-name">
        <h2 className="head">{open ? <a href="/run/">{run.label}</a> : run.label}</h2>
        <Sealed><p className="mute">{run.note}</p></Sealed>
        <p className="small mute">Started {shortDate(run.date)}</p>
        {open ? <p className="ru-open" aria-hidden="true">Open this run →</p> : null}
      </div>
      <Sealed className="ru-gain">
        <div className="ru-field">
          {has ? <i className="ru-bar" style={{ width: `${run.gain * 100}%` }} aria-hidden="true" /> : null}
          <div className="ru-value" style={{ left: `${(has ? run.gain : 0) * 100}%` }}>
            <strong>{has ? `+${pct(run.gain)}` : '–'}</strong>
            <Status kind={KIND[run.status]} />
          </div>
        </div>
      </Sealed>
      <div className="ru-uses">
        <Use label="Model calls" used={run.model_calls} max={run.max_model_calls} text={`${run.model_calls ?? '–'} / ${run.max_model_calls ?? '–'}`} />
        <Use label="Counted cost" used={run.spent_micro_usd} max={run.max_micro_usd} text={`${usd(run.spent_micro_usd)} / ${usd(run.max_micro_usd)}`} />
      </div>
    </li>
  );
}

export default function Runs() {
  const agent = useView() === 'agent';
  const [picked, setFilter] = useState('all');
  const filter = agent ? 'all' : picked; // pass or fail is a result, so agents cannot sort by it
  const count = (s) => runs.filter((r) => r.status === s).length;
  const shown = filter === 'all' ? runs : runs.filter((r) => r.status === filter);
  return (
    <Shell active="runs">
      <section className="ru on-glass">
        <div className="wrap page-top">
          <div className="ru-top">
            <h1 className="display">{runs.length} smoke runs.<br /><Sealed as="span">{count('passed')} passed.</Sealed></h1>
            <div className="ru-say">
              <p className="lead">The ones that failed stay on the list, with the reason. All of them ran the example task pack. The Cloud Run runs are not on this list.</p>
              <div className="actions"><button type="button" className="btn" disabled>+ New run</button><Status kind="planned" /></div>
            </div>
          </div>

          <div className="ru-tools">
            <div className="ru-filter" role="group" aria-label="Filter by status">
              {[['all', 'All'], ['passed', 'Pass'], ['failed', 'Fail']].map(([id, label]) => (
                <button key={id} type="button" disabled={agent && id !== 'all'} aria-pressed={filter === id} onClick={() => setFilter(id)}>{KIND[id] ? <Icon kind={KIND[id]} /> : null}{label}</button>
              ))}
            </div>
            <p className="mute" aria-live="polite">Showing {shown.length} of {runs.length} runs.</p>
          </div>

          <div className="ru-chart" style={{ '--bar': `${bar * 100}%` }}>
            <div className="ru-axis" aria-hidden="true"><span>Run</span><div><b>p95 gain</b>{agent ? null : <em>The bar: {pct(bar)}</em>}</div><span>Used, of its cap</span></div>
            <ul>{shown.map((r) => <Row key={r.label} run={r} />)}</ul>
          </div>
        </div>
      </section>
    </Shell>
  );
}
