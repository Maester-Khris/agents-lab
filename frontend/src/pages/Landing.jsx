import { Fragment } from 'react';
import mount from '../mount.jsx';
import Layout from '../components/Layout.jsx';
import { Badge } from '../components/ui.jsx';
import { ms, usd, pct } from '../components/format.js';
import site from '../../site.config.js';
import run from '../data/run.json';
import './Landing.css';

const BUILT = ['Task packs', 'Director and researchers, locally or in a Cloud Run job', 'Caps', 'Event log, in memory or Firestore', 'Dev check', 'Final verdict', 'Grading apart from the hidden check, for tasks that start a service'];
const PLANNED = ['Sandbox image per task', 'Memory limits for patched code', 'Resuming a Cloud Run job', 'Tracing', 'Budget halt', 'CI'];

const whole = (n) => (n === null || n === undefined ? '–' : ms(Math.round(n), 0));
const show = (n) => (n === null || n === undefined ? '–' : n);

function Envelope() {
  return (
    <svg className="envelope-icon" viewBox="0 0 32 24" width="32" height="24" aria-hidden="true">
      <rect x="1" y="1" width="30" height="22" rx="3" fill="#fff" stroke="currentColor" strokeWidth="1.5" />
      <path d="M2 3l14 11L30 3" fill="none" stroke="currentColor" strokeWidth="1.5" />
      <circle cx="16" cy="14" r="3.5" fill="currentColor" />
    </svg>
  );
}

function Receipt() {
  const v = run.verdict;
  const verdict = v?.verdict;
  const tone = verdict === 'pass' ? 'pass' : verdict === 'fail' ? 'fail' : 'neutral';
  const word = verdict ? verdict.toUpperCase() : 'NO VERDICT';
  return (
    <a className="receipt" href="/verdict/">
      <div className="receipt-top">
        <div>
          <div className="eyebrow">Run receipt</div>
          <h2 className="receipt-title">Example task: chat service with a blocking problem</h2>
        </div>
        <Badge tone={tone}>{word}</Badge>
      </div>
      <dl className="facts">
        <div>
          <dt>p95 latency</dt>
          <dd className="big">{whole(v?.baseline_ms)} → {whole(v?.candidate_ms)}</dd>
        </div>
        <div>
          <dt>Gain</dt>
          <dd className="big gain">
            {pct(v?.gain)} <small>(required {pct(v?.min_gain)})</small>
          </dd>
        </div>
        <div>
          <dt>Verdict</dt>
          <dd><Badge tone={tone}>{word}</Badge></dd>
        </div>
      </dl>
      <ul className="receipt-meta">
        <li>{show(run.lanes?.length)} lanes</li>
        <li>{show(run.totals?.model_calls)} of {show(run.caps?.max_model_calls)} model calls</li>
        <li>counted cost {usd(run.totals?.spent_micro_usd)} of {usd(run.caps?.max_micro_usd)}</li>
      </ul>
      <p className="receipt-note">One run on an example task, free model, graded before the service and the hidden check were separated. A pass proves only what the checks test.</p>
    </a>
  );
}

function Flow() {
  return (
    <figure className="flow" aria-label="How a run flows from task pack to verdict">
      <div className="flow-row">
        <div className="node">Task pack</div>
        <span className="arrow" aria-hidden="true">→</span>
        <div className="node">Director</div>
      </div>
      <span className="arrow down" aria-hidden="true">↓</span>
      <div className="flow-mid">
        <div className="sandbox">
          <div className="sandbox-label">Sandbox, no network</div>
          <div className="lanes">
            {(run.lanes ?? []).map((lane, i) => (
              <Fragment key={lane.name}>
                {i > 0 ? <span className="arrow" aria-hidden="true">→</span> : null}
                <div className="node small">Lane {i + 1}</div>
              </Fragment>
            ))}
          </div>
          <div className="muted">One lane after another</div>
          <span className="phone-link">↓ result goes to the verifier</span>
        </div>
        <div className="seal">
          <span className="never">⊘ never shown to the agents</span>
          <div className="envelope">
            <Envelope />
            <div>
              <strong>Hidden check</strong>
              <div className="muted">Sealed envelope</div>
            </div>
          </div>
          <span className="phone-link">↓ used only at grading</span>
        </div>
      </div>
      <div className="flow-join" aria-hidden="true">
        <span className="arrow">↓</span>
        <span className="arrow seal-arrow">↓</span>
      </div>
      <div className="node verifier">Verifier</div>
      <div className="flow-row end">
        <span className="arrow" aria-hidden="true">↓</span>
        <Badge tone="pass">PASS</Badge>
        <span className="muted" aria-hidden="true">/</span>
        <Badge tone="fail">FAIL</Badge>
      </div>
      <figcaption className="flow-caption">
        For a task that starts a service, the patched service and the hidden check run in separate sandboxes. Other tasks still share one.
      </figcaption>
    </figure>
  );
}

export default function Landing() {
  return (
    <Layout active={null}>
      <section className="hero">
        <div className="hero-text">
          <span className="early">Early build · runs locally or on Cloud Run</span>
          <h1>The agents don&rsquo;t grade their own work.</h1>
          <p className="lead">
            Agent Lab runs research agents on your code under hard caps, then grades the result with a check they
            are never shown.
          </p>
          <div className="actions">
            <a className="btn primary" href="/run/">See an example run</a>
            <a className="btn" href={site.repoUrl}>View source on GitHub</a>
          </div>
        </div>
        <Flow />
      </section>

      <Receipt />

      <section className="lists">
        <div className="list-card">
          <h2><span className="ico pass" aria-hidden="true">✓</span> Built today</h2>
          <ul>
            {BUILT.map((t) => (
              <li key={t}><span className="ico pass" aria-hidden="true">✓</span>{t}</li>
            ))}
          </ul>
        </div>
        <div className="list-card">
          <h2><span className="ico" aria-hidden="true">○</span> Planned</h2>
          <ul>
            {PLANNED.map((t) => (
              <li key={t}><span className="ico" aria-hidden="true">○</span>{t}</li>
            ))}
          </ul>
        </div>
      </section>

      <p className="more"><a href="/decisions/">Why it is built this way: decisions →</a></p>
    </Layout>
  );
}

mount(Landing);
