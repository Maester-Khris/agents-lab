import mount from '../mount.jsx';
import Layout from '../components/Layout.jsx';
import { Badge } from '../components/ui.jsx';
import task from '../data/task.json';
import './Runs.css';
import './TaskPack.css';

const DIRECTION = { down: 'lower is better', up: 'higher is better' };
const METRIC = { p95_ms: 'p95 latency' };

function Field({ label, aside, children }) {
  return (
    <section className="tp-field">
      <div className="tp-label"><span>{label}</span>{aside ? <span className="tp-aside">{aside}</span> : null}</div>
      {children}
    </section>
  );
}

function FinalCheck({ check }) {
  const gain = typeof check?.min_gain === 'number' ? `${Math.round(check.min_gain * 100)}%` : '–';
  const metric = METRIC[check?.metric] ?? check?.metric ?? '–';
  const direction = DIRECTION[check?.direction] ?? check?.direction ?? '–';
  return (
    <div className="tp-sealed">
      <div className="tp-label"><strong>Hidden from agents</strong><span className="tp-aside">Sealed</span></div>
      <p className="tp-sealed-text">metric {metric} · {direction} · minimum gain {gain}</p>
    </div>
  );
}

export default function TaskPack() {
  const caps = task.caps ?? {};
  return (
    <Layout active="task-pack">
      <div className="page-head">
        <h1>Task pack: {task.name}</h1>
        <div className="planned-action">
          <button type="button" className="btn-disabled" disabled>Submit from web</button>
          <Badge tone="planned">Planned</Badge>
        </div>
      </div>
      <p className="muted">Read only.</p>

      <div className="tp-grid">
        <div className="tp-main">
          <Field label="Goal"><p className="tp-goal">{task.goal}</p></Field>
          <div className="tp-two">
            <Field label="Repository"><code className="tp-chip">{task.repo?.path}/</code></Field>
            <Field label="Protected paths">
              <div className="tp-chips">{(task.protected ?? []).map((p) => <code key={p} className="tp-chip">{p}</code>)}</div>
            </Field>
          </div>
          <Field label="Dev check" aside="visible to agents"><pre className="tp-code">{task.dev_command}</pre></Field>
          <Field label="Final check"><FinalCheck check={task.check} /></Field>
          <Field label="Lanes">
            <ol className="tp-lanes">
              {(task.lanes ?? []).map((l) => (
                <li key={l.name}><code>{l.name}:</code> {l.brief}</li>
              ))}
            </ol>
          </Field>
          <Field label="Caps">
            <div className="tp-caps">
              <div><span>Time</span><strong>{caps.minutes ?? '–'} minutes</strong></div>
              <div><span>Runner requests</span><strong>{caps.runner_requests ?? '–'}</strong></div>
              <div><span>Model calls / lane</span><strong>{caps.model_calls ?? '–'}</strong></div>
            </div>
          </Field>
        </div>

        <aside className="tp-json" aria-label="Task pack data">
          <div className="tp-json-head"><span>task.json</span><span>final check command omitted</span></div>
          <pre>{JSON.stringify(task, null, 2)}</pre>
        </aside>
      </div>
    </Layout>
  );
}

mount(TaskPack);
