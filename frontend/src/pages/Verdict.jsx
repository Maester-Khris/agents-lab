import mount from '../mount.jsx';
import Layout from '../components/Layout.jsx';
import { Card } from '../components/ui.jsx';
import { ms, usd, pct, duration } from '../components/format.js';
import site from '../../site.config.js';
import run from '../data/run.json';
import task from '../data/task.json';
import './Verdict.css';

const SENTENCE = 'A pass proves only what the checks test.';

const ICON = { pass: '✓', fail: '✕' };

// The changed server line pair, taken from the recorded diff.
function serverPair(diff) {
  const lines = String(diff ?? '').split('\n');
  const removed = lines.filter((l) => l.startsWith('-') && !l.startsWith('---'));
  const added = lines.filter((l) => l.startsWith('+') && !l.startsWith('+++'));
  const isServer = (l) => /server\s*=/.test(l);
  const del = removed.find(isServer) ?? removed[0];
  const add = added.find(isServer) ?? added[0];
  return { del: del?.slice(1), add: add?.slice(1) };
}

function VerdictWord({ verdict }) {
  const tone = verdict === 'pass' || verdict === 'fail' ? verdict : 'none';
  const word = tone === 'none' ? 'NO VERDICT' : verdict.toUpperCase();
  return (
    <span className={`v-word v-word-${tone}`}>
      {ICON[tone] ? <span aria-hidden="true">{ICON[tone]}</span> : null}
      {word}
    </span>
  );
}

function Bar({ label, value, share, after }) {
  return (
    <div>
      <div className="v-bar-head">
        <span>{label}</span>
        <span>{ms(value, 0)}</span>
      </div>
      <div className="v-bar-track" aria-hidden="true">
        <div className={`v-bar-fill${after ? ' v-bar-fill-after' : ''}`} style={{ width: `${share}%` }} />
      </div>
    </div>
  );
}

function DiffLine({ kind, text }) {
  if (text === undefined) return null;
  return (
    <p className={`v-line v-line-${kind}`}>
      <span className="v-line-sign" aria-label={kind === 'del' ? 'removed' : 'added'}>
        {kind === 'del' ? '-' : '+'}
      </span>
      <span>{text}</span>
    </p>
  );
}

export default function Verdict() {
  const v = run.verdict ?? {};
  const hasResult = Number.isFinite(v.baseline_ms) && Number.isFinite(v.candidate_ms);
  const afterShare = hasResult && v.baseline_ms > 0 ? Math.max(2, (v.candidate_ms / v.baseline_ms) * 100) : 0;
  const { del, add } = serverPair(run.diff);
  const files = v.changed ?? [];
  const lanes = run.lanes ?? [];
  const metric = task.check?.metric;
  const gainTone = v.verdict === 'pass' || v.verdict === 'fail' ? v.verdict : 'none';

  return (
    <Layout active="runs" tag="Recorded run">
      <div className="v-stack">
        <Card className="v-hero">
          <div className="v-top">
            <VerdictWord verdict={v.verdict} />
            <span className="v-meta">
              {run.label ?? '–'} · {task.name ?? '–'}
              {metric ? ` · ${metric.replace(/_ms$/, '')} latency` : ''}
            </span>
          </div>
          <h1 className="v-headline">
            {hasResult ? `${ms(v.baseline_ms, 0)} → ${ms(v.candidate_ms, 0)}` : 'No result recorded'}
          </h1>
          <p className={`v-gain v-gain-${gainTone}`}>
            Gain {pct(v.gain)}, required at least {pct(v.min_gain)}
          </p>
          {hasResult ? (
            <div className="v-bars">
              <Bar label="Before" value={v.baseline_ms} share={100} />
              <Bar label="After" value={v.candidate_ms} share={afterShare} after />
            </div>
          ) : null}
        </Card>

        <Card>
          <dl className="v-facts">
            <div><dt>Lanes</dt><dd>{lanes.length} {lanes.length === 1 ? 'lane' : 'lanes'}</dd></div>
            <div><dt>Model calls</dt><dd>{run.totals?.model_calls ?? '–'} model calls</dd></div>
            <div><dt>Counted cost</dt><dd>{usd(run.totals?.spent_micro_usd)} counted</dd></div>
            <div><dt>Duration</dt><dd>{duration(run.duration_s)}</dd></div>
          </dl>
        </Card>

        <Card>
          <div className="v-changed-head">
            <h2>What changed</h2>
            {files.length ? <span className="v-file">{files.join(', ')}</span> : null}
          </div>
          {del !== undefined || add !== undefined ? (
            <div className="v-diff">
              <DiffLine kind="del" text={del} />
              <DiffLine kind="add" text={add} />
            </div>
          ) : (
            <p>No changed lines recorded.</p>
          )}
        </Card>

        <Card title="How it was graded">
          <p>
            The final check was never shown to the agents. It ran on the submitted patch: the original and patched code
            were each run three times, alternately, after the agents finished.
          </p>
        </Card>

        <Card title="What this does not prove" className="v-note">
          <ul>
            <li>One run on an example task.</li>
            <li>{SENTENCE}</li>
            <li>
              This run was graded with the patched code in one sandbox with the hidden check. Tasks that start a service
              are now graded with the two apart.
            </li>
          </ul>
        </Card>

        <div className="v-actions">
          <a className="v-btn v-btn-primary" href="/run/">Open run details</a>
          <a className="v-btn" href={site.repoUrl}>View source on GitHub</a>
        </div>
      </div>
    </Layout>
  );
}

mount(Verdict);
