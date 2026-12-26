import { useState } from 'react';
import Status from './Status.jsx';
import { usd } from '../lib/format.js';
import run from '../data/run.json';
import task from '../data/task.json';
import './Contract.css';

const caps = task.caps ?? {};

function Pack() {
  return (
    <>
      <pre className="ct-file"><code>
        <b>goal</b>{`\n${task.goal}\n\n`}
        <b>repo</b>{`\n${task.repo?.path}/\n\n`}
        <b>protected</b>{`\n${(task.protected ?? []).join('  ')}\n\n`}
        <b>dev_command</b>{`\n${task.dev_command}`}
      </code></pre>
      <p>A task pack is one folder with a <code>task.json</code>. Agents may not change the protected paths. Simplified here: final check and service commands omitted.</p>
      <a className="arrow-link" href="/task-pack/">Open this task pack <span aria-hidden="true">→</span></a>
    </>
  );
}
function Caps() {
  const rows = [[caps.minutes, 'minutes'], [caps.model_calls, 'model calls per lane'], [caps.runner_requests, 'runner requests'], [usd(run.caps?.max_micro_usd), 'cost cap in the recorded run']];
  return (
    <>
      <ul className="ct-caps">{rows.map(([n, l]) => <li key={l}><b>{n}</b><span>{l}</span></li>)}</ul>
      <p>Spending is stopped in code, before each call. Cloud spend caps and alerts act late, so they are only backstops.</p>
    </>
  );
}
function Sandbox() {
  return (
    <>
      <div className="ct-box">
        <p>Sandbox, no network</p>
        <ol>{(task.lanes ?? []).map((l, i) => <li key={l.name}><b>Lane {i + 1}</b><span>{l.name}</span></li>)}</ol>
      </div>
      <p>A director launches the lanes, one after another. Each has its own brief and its own caps, and hands back a patch. (Local and Cloud Run runs; in minikube the agents’ pod has some network.)</p>
      <a className="arrow-link" href="/how-it-works/">Follow a run step by step <span aria-hidden="true">→</span></a>
    </>
  );
}
function Verdict() {
  return (
    <>
      <div className="ct-verdict"><Status kind="pass">PASS</Status><span className="mute">or</span><Status kind="fail">FAIL</Status></div>
      <p>The verifier takes one saved patch and runs the hidden check on the original code and on the patched code. The gain has to clear the bar the pack sets. If grading itself goes wrong, the run ends in an error instead.</p>
      <a className="arrow-link" href="/verdict/">Read a verdict <span aria-hidden="true">→</span></a>
    </>
  );
}

const PARTS = [
  ['Give it ', 'a repo and a goal', '. ', Pack],
  ['Set ', 'hard caps', '. ', Caps],
  ['Agents work in ', 'a sandbox with no network', '. ', Sandbox],
  ['You get ', 'one verdict', '.', Verdict],
];

// One sentence is the whole contract. Each underlined phrase opens what it means.
export default function Contract() {
  const [on, setOn] = useState(0);
  return (
    <div className="ct">
      <h2 className="ct-line">
        {PARTS.map(([before, phrase, after], i) => (
          <span key={phrase}>{before}<a role="button" href={`#ct-${i}`} aria-expanded={on === i} aria-controls={`ct-${i}`} onClick={(e) => { e.preventDefault(); setOn(i); }} onPointerEnter={(e) => e.pointerType === 'mouse' && setOn(i)}>{phrase}</a>{after}</span>
        ))}
      </h2>
      <div className="ct-panels">
        {PARTS.map(([, phrase, , Panel], i) => <section key={phrase} id={`ct-${i}`} aria-label={phrase} className={on === i ? 'is-on' : ''} inert={on !== i}><Panel /></section>)}
      </div>
    </div>
  );
}
