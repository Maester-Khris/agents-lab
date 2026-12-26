import { Fragment } from 'react';
import mount from '../mount.jsx';
import Layout from '../components/Layout.jsx';
import { Badge, Card, Meter } from '../components/ui.jsx';
import { ms, usd, pct, kb, duration } from '../components/format.js';
import site from '../../site.config.js';
import run from '../data/run.json';
import task from '../data/task.json';
import './Run.css';

const CAP_WORDS = {
  max_model_calls: 'model-call cap',
  max_micro_usd: 'cost cap',
  max_launches: 'launch cap',
  max_calls: 'call cap',
};
const METRIC_WORDS = { p95_ms: 'p95 latency' };
const DIRECTION_WORDS = { down: 'lower is better', up: 'higher is better' };

const seconds = (s) => (s === null || s === undefined || Number.isNaN(Number(s)) ? '–' : `${Number(s).toFixed(1)} s`);
const lanes = run.lanes ?? [];
const events = run.events ?? [];
const verdict = run.verdict ?? null;
const verdictWord = verdict?.verdict ? String(verdict.verdict).toUpperCase() : null;

function statusTone(status) {
  if (status === 'passed') return 'pass';
  if (status === 'failed') return 'fail';
  return 'neutral';
}
const statusWord = (status) => (status === 'passed' ? 'PASS' : status === 'failed' ? 'FAIL' : 'NO VERDICT');

function modelCallsIn(lane) {
  return events.filter((e) => e.lane === lane && e.kind === 'model').length;
}

function Header() {
  return (
    <div className="run-head">
      <h1 className="run-title">{task.name}</h1>
      <div className="run-head-meta">
        <span className="muted">
          {run.label ?? '–'} · {run.date ?? '–'}
        </span>
        <Badge tone={statusTone(run.status)}>{statusWord(run.status)}</Badge>
      </div>
    </div>
  );
}

function TheTest() {
  const gainTone = verdict?.verdict === 'pass' ? 'good' : verdict?.verdict === 'fail' ? 'bad' : '';
  const check = task.check ?? {};
  return (
    <Card title="The test" className="run-test">
      <div className="test-grid">
        <div>
          <div className="label">Goal</div>
          <p>{task.goal}</p>
        </div>
        <div>
          <div className="label">Hidden check (never shown to the agents)</div>
          <p>
            {METRIC_WORDS[check.metric] ?? check.metric ?? '–'}, {DIRECTION_WORDS[check.direction] ?? check.direction ?? '–'},
            must gain at least {pct(check.min_gain)}
          </p>
        </div>
        <div>
          <div className="label">Result</div>
          <dl className="result">
            <div>
              <dt>Original code</dt>
              <dd className="big">{ms(verdict?.baseline_ms)}</dd>
            </div>
            <div>
              <dt>Patched code</dt>
              <dd className={`big ${gainTone}`}>{ms(verdict?.candidate_ms)}</dd>
            </div>
          </dl>
          <div className={`gain ${gainTone}`}>gain {pct(verdict?.gain)}</div>
          <p className="muted small">
            Original and patched code were run alternately, three times each, after the agents finished.
          </p>
        </div>
      </div>
    </Card>
  );
}

function Anchors() {
  const items = [
    ['director-log', 'Director log'],
    ['researcher-log', 'Researcher log'],
    ['infrastructure', 'Infrastructure & cost'],
    ['get-the-code', 'Get the code'],
  ];
  return (
    <nav className="anchors" aria-label="On this page">
      {items.map(([id, label]) => (
        <a key={id} href={`#${id}`}>
          {label}
        </a>
      ))}
    </nav>
  );
}

function DirectorRow({ icon, tone = '', children }) {
  return (
    <li className={`log-row ${tone}`.trim()}>
      <span className="log-icon" aria-hidden="true">
        {icon}
      </span>
      <span className="log-text">{children}</span>
    </li>
  );
}

function DirectorLog() {
  const graded = lanes.find((l) => l.graded) ?? lanes.find((l) => l.name === run.graded_lane);
  const firstLane = lanes[0]?.name;
  return (
    <section id="director-log" className="run-section">
      <h2>Director log</h2>
      <ul className="log-list">
        {lanes.map((l) => (
          <Fragment key={l.name}>
            <DirectorRow icon="▸">Launched lane {l.name}</DirectorRow>
            <DirectorRow icon="◔">
              Lane ended: {CAP_WORDS[l.cap] ?? l.cap ?? 'no cap recorded'}, {modelCallsIn(l.name)} of{' '}
              {task.caps?.model_calls ?? '–'}. Patch {kb(l.patch_bytes)}
            </DirectorRow>
          </Fragment>
        ))}
        {graded ? (
          <DirectorRow icon="▷">
            Sent to grading: {graded.name}
            {graded.name === firstLane
              ? run.events.some((e) => e.tool === 'dev_check')
                ? ' (first lane)'
                : ' (first lane; neither lane called the dev-check tool)'
              : ''}
          </DirectorRow>
        ) : null}
        <DirectorRow
          icon={verdict?.verdict === 'pass' ? '✓' : verdict?.verdict === 'fail' ? '✕' : '–'}
          tone={verdict?.verdict === 'pass' ? 'row-pass' : verdict?.verdict === 'fail' ? 'row-fail' : ''}
        >
          Verdict: {verdictWord ?? 'none recorded'}
        </DirectorRow>
      </ul>
      <p className="muted small">The director called no model in this run.</p>
    </section>
  );
}

function eventLabel(e) {
  return e.kind === 'tool' && e.tool ? `tool · ${e.tool}` : e.kind;
}

function LaneLog({ lane }) {
  const rows = events.filter((e) => e.actor === 'researcher' && e.lane === lane.name);
  return (
    <div className="lane-block">
      <h3>
        Lane <code>{lane.name}</code>
      </h3>
      <ul className="events">
        <li className="event event-head" aria-hidden="true">
          <span>Type</span>
          <span>Detail</span>
          <span>Time</span>
          <span>Cost</span>
        </li>
        {rows.map((e) => (
          <li key={e.seq} className={`event event-${e.kind}`}>
            <span className="event-kind">
              {eventLabel(e)}
              {e.kind === 'tool' && e.ok === false ? ' ✕ failed' : ''}
            </span>
            <span className="event-detail">{e.detail ?? '–'}</span>
            <span className="event-num">{seconds(e.seconds)}</span>
            <span className="event-num">{e.kind === 'model' ? usd(e.cost_micro_usd, 4) : ''}</span>
          </li>
        ))}
        {rows.length === 0 ? <li className="event">No events recorded for this lane.</li> : null}
      </ul>
    </div>
  );
}

function ResearcherLog() {
  return (
    <section id="researcher-log" className="run-section">
      <h2>Researcher log</h2>
      {lanes.map((l) => (
        <LaneLog key={l.name} lane={l} />
      ))}
      <p className="muted small">
        The agent can measure with its quick load script and tests. The verdict uses the hidden benchmark.
      </p>
    </section>
  );
}

function Infrastructure() {
  const t = run.totals ?? {};
  const c = run.caps ?? {};
  const ceiling = (task.caps?.minutes ?? NaN) * 60;
  return (
    <section id="infrastructure" className="run-section">
      <h2>Infrastructure &amp; cost</h2>
      <div className="two-col">
        <Card title="What ran">
          <p>
            Local: director, researchers and verifier in one process. Agent commands ran in a bwrap sandbox without
            network. Took {duration(run.duration_s)}. {t.model_calls ?? '–'} model calls, {usd(t.spent_micro_usd, 3)}{' '}
            counted at a nominal price; the model was free, so nothing was billed.
          </p>
          <Meter
            label="Model calls"
            value={t.model_calls}
            max={c.max_model_calls}
            display={`${t.model_calls ?? '–'} / ${c.max_model_calls ?? '–'}`}
          />
          <Meter
            label="Counted cost"
            value={t.spent_micro_usd}
            max={c.max_micro_usd}
            display={`${usd(t.spent_micro_usd, 3)} / ${usd(c.max_micro_usd, 2)}`}
          />
          <Meter
            label="Lane launches"
            value={t.launches}
            max={c.max_launches}
            display={`${t.launches ?? '–'} / ${c.max_launches ?? '–'}`}
          />
          <Meter
            label="Time"
            value={run.duration_s}
            max={ceiling}
            display={`${duration(run.duration_s)} / ${task.caps?.minutes ?? '–'} min`}
          />
        </Card>
        <Card className="cloud">
          <div className="card-head">
            <h2 className="card-title">Cloud</h2>
            <Badge tone="pass">Built</Badge>
          </div>
          <p>
            This recorded run was local. The lab also runs as a Cloud Run job, one execution per run. What stays between
            runs: the job, a database, an image registry, one secret and one identity, set up with Terraform.
          </p>
        </Card>
      </div>
    </section>
  );
}

function GetTheCode() {
  const patch = lanes.find((l) => l.graded) ?? lanes.find((l) => l.name === run.graded_lane);
  const commands = [
    `git clone ${site.repoUrl} agents-lab`,
    'cd agents-lab/examples/llm-chat-blocking && ./setup.sh',
    'cd repo && git apply ~/Downloads/request-path.patch',
  ].join('\n');
  return (
    <section id="get-the-code" className="run-section">
      <h2>Get the code</h2>
      <Card>
        <div className="actions">
          <a className="btn btn-primary" href="/request-path.patch" download>
            Download patch ({kb(patch?.patch_bytes)})
          </a>
          <button type="button" className="btn" disabled>
            Open pull request
          </button>
          <Badge tone="planned">Planned</Badge>
        </div>
        <pre className="commands">
          <code>{commands}</code>
        </pre>
        <p className="warn">
          <span aria-hidden="true">⚠ </span>Read the diff before you run it. A pass proves only what the checks test.
        </p>
        <details className="diff">
          <summary>Show the diff</summary>
          <pre className="diff-body">
            <code>{run.diff || 'No diff recorded.'}</code>
          </pre>
        </details>
      </Card>
    </section>
  );
}

export default function Run() {
  return (
    <Layout active="runs" tag="Recorded run">
      <Header />
      <TheTest />
      <Anchors />
      <DirectorLog />
      <ResearcherLog />
      <Infrastructure />
      <GetTheCode />
    </Layout>
  );
}

mount(Run);
