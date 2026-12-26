import { useState } from 'react';
import Shell from '../components/Shell.jsx';
import Status, { Icon } from '../components/Status.jsx';
import Sealed from '../components/Sealed.jsx';
import Diff from '../components/Diff.jsx';
import { duration, kb, ms, pct, usd } from '../lib/format.js';
import { CAP, DIRECTION, METRIC, PROVES } from '../lib/words.js';
import { graded, grading, lanes, total, tracks, verdict } from '../lib/timeline.js';
import site from '../../site.config.js';
import run from '../data/run.json';
import task from '../data/task.json';
import './Run.css';

const caps = run.caps ?? {};
const totals = run.totals ?? {};
const word = verdict.verdict ? String(verdict.verdict).toUpperCase() : 'NO VERDICT';
const seconds = (s) => (Number.isFinite(s) ? `${s.toFixed(1)} s` : '–');
const devChecked = run.events.some((e) => e.tool === 'dev_check');

// Director and researcher rows in one trace, in the order things happened.
const rows = [
  ...tracks.flatMap((t) => [
    { id: `start-${t.name}`, who: 'director', title: 'Director', detail: `Launched lane ${t.name}`, start: t.start, end: t.start },
    ...t.steps.map((s) => ({
      id: s.seq, who: 'researcher', type: s.kind, title: s.kind === 'model' ? 'model' : `tool · ${s.tool}`, failed: s.ok === false,
      detail: s.detail ?? '–', start: s.start, end: s.end, time: s.seconds, cost: s.kind === 'model' ? usd(s.cost_micro_usd, 4) : '',
    })),
    { id: `end-${t.name}`, who: 'director', title: 'Director', detail: `Lane ended: ${CAP[t.cap] ?? t.cap ?? 'no cap recorded'}, ${t.calls} of ${task.caps?.model_calls ?? '–'}. Patch ${kb(t.patch_bytes)}`, start: t.end, end: t.end },
  ]),
  graded && {
    id: 'graded', who: 'director', title: 'Director', start: grading.start, end: grading.start,
    detail: `Sent to grading: ${graded.name}${graded === lanes[0] ? (devChecked ? ' (first lane)' : ' (first lane; neither lane called the dev-check tool)') : ''}`,
  },
  { id: 'verdict', who: 'director', type: 'grade', title: 'Verifier', detail: `Verdict: ${word}`, start: grading.start, end: grading.end, time: grading.seconds, sealed: true },
].filter(Boolean);

const FILTERS = [['all', 'Everything'], ['director', 'Director log'], ['researcher', 'Researcher log']];

function TraceRow({ r }) {
  const [open, setOpen] = useState(false);
  const text = <span className="tr-detail">{r.detail}</span>;
  return (
    <li className={`tr-row tr-${r.who} ${r.type ? `tr-${r.type}` : ''} ${open ? 'is-open' : ''}`}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="tr-title">{r.title}{r.failed ? ' ✕ failed' : ''}</span>
        {r.sealed ? <Sealed as="span" className="tr-seal" note={null}>{text}</Sealed> : text}
        <span className="tr-field" aria-hidden="true"><i style={{ left: `${(r.start / total) * 100}%`, width: `${((r.end - r.start) / total) * 100}%` }} /></span>
        <span className="tr-time num">{r.time === undefined ? '' : seconds(r.time)}</span>
        <span className="tr-cost num">{r.cost}</span>
      </button>
    </li>
  );
}

function Trace() {
  const [filter, setFilter] = useState('all');
  const shown = filter === 'all' ? rows : rows.filter((r) => r.who === filter);
  const ticks = [0, 30, 60, 90, 120].filter((t) => t < total);
  return (
    <section id="trace" className="on-petrol on-deep tr">
      <div className="wrap">
        <div className="tr-head">
          <h2 className="title">Every step, in order.</h2>
          <div className="tr-filter" role="group" aria-label="Show">
            {FILTERS.map(([id, label]) => <button key={id} type="button" aria-pressed={filter === id} onClick={() => setFilter(id)}>{label}</button>)}
          </div>
        </div>
        <div className="tr-axis" aria-hidden="true">
          <span>Type</span><span>Detail</span><span className="tr-ticks">{ticks.map((t) => <i key={t} style={{ left: `${(t / total) * 100}%` }}>{t} s</i>)}</span><span>Time</span><span>Cost</span>
        </div>
        <ol className="tr-list">{shown.map((r) => <TraceRow key={r.id} r={r} />)}</ol>
        <div className="tr-notes mute">
          <p>The director called no model in this run.</p>
          <p>The agent can measure with its quick load script and tests. The verdict uses the hidden benchmark.</p>
          <p>The record keeps how long each step took. Its place on the clock is the sum of the steps before it.</p>
        </div>
      </div>
    </section>
  );
}

function Gauge({ label, value, max, used, cap }) {
  return (
    <li>
      <span className="rn-g-label">{label}</span>
      <p className="rn-g-num"><b>{used}</b> <span>/ {cap}</span></p>
      <div className="rn-g-bar" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={max} aria-valuenow={value} aria-valuetext={`${used} of ${cap}`}>
        <i style={{ width: `${Math.min(100, (value / max) * 100)}%` }} />
      </div>
    </li>
  );
}

function Commands() {
  const [copied, setCopied] = useState(false);
  const text = [
    `git clone ${site.repoUrl} agents-lab`,
    'cd agents-lab/examples/llm-chat-blocking && ./setup.sh',
    'cd repo && git apply ~/Downloads/request-path.patch',
  ].join('\n');
  const copy = async () => { try { await navigator.clipboard.writeText(text); setCopied(true); setTimeout(() => setCopied(false), 1800); } catch { /* the text can still be selected */ } };
  return (
    <div className="rn-cmd">
      <pre><code>{text}</code></pre>
      <button type="button" onClick={copy} aria-live="polite">{copied ? 'Copied' : 'Copy'}</button>
    </div>
  );
}

export default function Run() {
  const check = task.check ?? {};
  return (
    <Shell active="runs">
      <section className="rn-top on-petrol">
        <div className="wrap">
          <p className="rn-crumb"><a href="/runs/">Runs</a> <span className="mute">/ Recorded run</span></p>
          <div className="rn-title">
            <h1 className="title">{task.name}</h1>
            <p><span className="mute">{run.label ?? '–'} · {run.date ?? '–'}</span> <Sealed as="span" className="rn-status" note={null}><Status kind={verdict.verdict}>{word}</Status></Sealed></p>
          </div>
          <div className="rn-test">
            <div><h2 className="mute">Goal</h2><p className="lead">{task.goal}</p></div>
            <Sealed className="rn-sealed">
              <div className="rn-check"><h2 className="mute">Hidden check (never shown to the agents)</h2><p className="lead">{METRIC[check.metric] ?? check.metric}, {DIRECTION[check.direction] ?? check.direction}, must gain at least {pct(check.min_gain)}</p></div>
              <dl className="rn-result">
                <div><dt>Original code</dt><dd>{ms(verdict.baseline_ms)}</dd></div>
                <div><dt>Patched code</dt><dd>{ms(verdict.candidate_ms)}</dd></div>
                <div><dt>Gain</dt><dd>{pct(verdict.gain)}</dd></div>
              </dl>
              <p className="small mute">Original and patched code were run alternately, three times each, after the agents finished. <a href="/verdict/">Read the verdict</a></p>
            </Sealed>
          </div>
          <nav className="rn-jump" aria-label="On this page">
            <a href="#trace">Director and researcher log</a><a href="#infrastructure">Infrastructure &amp; cost</a><a href="#get-the-code">Get the code</a>
          </nav>
        </div>
      </section>

      <Trace />

      <section id="infrastructure" className="band on-glass">
        <div className="wrap rn-infra">
          <h2 className="title">Infrastructure &amp; cost</h2>
          <ul className="rn-gauges">
            <Gauge label="Model calls" value={totals.model_calls} max={caps.max_model_calls} used={totals.model_calls} cap={caps.max_model_calls} />
            <Gauge label="Counted cost" value={totals.spent_micro_usd} max={caps.max_micro_usd} used={usd(totals.spent_micro_usd, 3)} cap={usd(caps.max_micro_usd)} />
            <Gauge label="Lane launches" value={totals.launches} max={caps.max_launches} used={totals.launches} cap={caps.max_launches} />
            <Gauge label="Time" value={run.duration_s} max={(task.caps?.minutes ?? 0) * 60} used={duration(run.duration_s)} cap={`${task.caps?.minutes} min`} />
          </ul>
          <div className="rn-two">
            <div><h3 className="head">What ran</h3><p>Local: director, researchers and verifier in one process. Agent commands ran in a bwrap sandbox without network. Took {duration(run.duration_s)}. {totals.model_calls ?? '–'} model calls, {usd(totals.spent_micro_usd, 3)} counted at a nominal price; the model was free, so nothing was billed.</p></div>
            <div><h3 className="head">Cloud <Status kind="built" /></h3><p>This recorded run was local. The lab also runs as a Cloud Run job, one execution per run. What stays between runs: the job, a database, an image registry, one secret and one identity, set up with Terraform.</p></div>
          </div>
        </div>
      </section>

      <section id="get-the-code" className="band on-petrol">
        <div className="wrap rn-code">
          <div className="rn-code-text">
            <h2 className="title">Take the patch.</h2>
            <div className="actions">
              <a className="btn" href="/request-path.patch" download>Download patch ({kb(graded?.patch_bytes)})</a>
              <button type="button" className="btn" disabled>Open pull request</button><Status kind="planned" />
            </div>
            <p className="rn-warn"><Icon kind="limit" /><span>Read the diff before you run it. {PROVES}</span></p>
          </div>
          <Commands />
          <details className="rn-diff"><summary className="head">Show the diff</summary><Diff text={run.diff} /></details>
        </div>
      </section>
    </Shell>
  );
}
