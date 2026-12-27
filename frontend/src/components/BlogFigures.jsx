// The posts' diagrams. HTML, not pictures: they reflow on a phone and are read by a screen reader in order.
import Sealed from './Sealed.jsx';
import Status, { Icon } from './Status.jsx';
import runs from '../data/runs.json';
import { pct } from '../lib/format.js';
import './BlogFigures.css';

/* A patch could read its own answer key */

export function Cell() {
  return (
    <div className="bf cell">
      <p className="cell-name">Outer sandbox <span>its own network, which is only a loopback</span></p>
      <div className="cell-in">
        <div className="cell-box"><b>The patched service</b><p><Icon kind="built" />the repo, with the patch</p><p className="is-shut"><Icon kind="fail" />the check’s folder</p><p className="is-shut"><Icon kind="fail" />the check’s processes</p><em>What it prints is thrown away</em></div>
        <p className="cell-wire"><span>HTTP over loopback</span></p>
        <div className="cell-box cell-check"><b>The hidden check</b><p><Icon kind="built" /><span>the pack’s <code>hidden/</code> folder</span></p><p className="is-shut"><Icon kind="fail" />the repo</p><em>What it prints is the result</em></div>
      </div>
      <p className="cell-foot"><b>Supervisor</b> starts both, waits for the check, stops the service, reports once</p>
    </div>
  );
}

const SCORES = [
  ['Unchanged code', 1, 1],
  ['Patch that looks for the answers', 4, 1],
];
const Dots = ({ n }) => <span className="dots"><span aria-hidden="true">{[1, 2, 3, 4].map((i) => <i key={i} className={i <= n ? 'is-on' : ''} />)}</span><b>{n} of 4</b></span>;

export function Scores() {
  return (
    <table className="bf-table scores">
      <thead><tr><td /><th scope="col">One shared sandbox</th><th scope="col">Graded apart</th></tr></thead>
      <tbody>{SCORES.map(([who, shared, apart]) => <tr key={who}><th scope="row">{who}</th><td data-label="One shared sandbox"><Dots n={shared} /></td><td data-label="Graded apart"><Dots n={apart} /></td></tr>)}</tbody>
    </table>
  );
}

/* What nine runs of one task broke */

// What happened and what changed, by the label in runs.json. The two cloud runs are typed from docs/decisions.md.
const STORY = {
  'Smoke run': ['The patch held only Python’s cache files.', 'Compiled files stay out of a patch, and one that holds any fails.'],
  'Smoke run 2': ['The model wrote its tool calls as text. No patch.', 'One reminder to use the tools, before the reply counts as “finished”.'],
  'Smoke run 3': ['The patch dropped the flush to disk to go faster.', 'The repo’s tests ask for a flush before each reply, and counts that survive a restart.'],
  'Smoke run 4': ['Same task, flush kept.', null],
  'Smoke run 5': ['Two researchers, the settings shown on this site.', null],
  'Smoke run 6': ['The provider answered 404, then 429. No patch.', 'A 429 is waited out: 30 seconds, then 90.'],
  'Smoke run 7': ['A smaller model. The patch passed the dev check, and the server still took one request at a time.', null],
};
const LEDGER = [
  ...runs.toReversed().map((r, i) => ({ n: i + 1, where: 'local', calls: r.model_calls, status: r.status, gain: r.gain, story: STORY[r.label] })),
  { n: 8, where: 'Cloud Run', calls: 16, status: 'passed', gain: 0.84, story: ['One patch was empty, and the graded one carried scratch files.', 'Replies may be 16,000 tokens long, up from 4,000. New files named scratch… are left out.'] },
  { n: 9, where: 'Cloud Run', calls: 20, status: 'passed', gain: 0.84, story: ['Both researchers returned a patch. One was never graded.', 'The director’s model now picks which patch is graded. No paid run has used it yet.'] },
];

export function Ledger() {
  return (
    <table className="bf-table ledger">
      <thead><tr><th scope="col">Run</th><th scope="col">Model calls</th><th scope="col">Verdict</th><th scope="col">What happened</th><th scope="col">What changed</th></tr></thead>
      <tbody>{LEDGER.map((r) => (
        <tr key={r.n}>
          <th scope="row"><b>{r.n}</b> <span>{r.where}</span></th>
          <td data-label="Model calls" className="num">{r.calls}</td>
          <td data-label="Verdict"><Sealed as="span"><Status kind={r.status === 'passed' ? 'pass' : 'fail'}>{r.status === 'passed' ? 'Pass' : 'Fail'}</Status><small>{r.gain === null ? 'no gain measured' : `p95 down ${pct(r.gain)}`}</small></Sealed></td>
          <td data-label="What happened">{r.story[0]}</td>
          <td data-label="What changed">{r.story[1] ?? <span className="mute">Nothing</span>}</td>
        </tr>
      ))}</tbody>
    </table>
  );
}

/* Two doors our sandbox left open */

const DOORS = [
  ['The internet and the metadata server', 'A network of its own, with no way out', false],
  ['Files outside the repo', 'Only /usr, read-only, and the repo are mounted', false],
  ['The host’s variables, in /proc', 'bwrap itself is started with an empty environment', true],
  ['The kernel’s keyrings', 'Three system calls refused by a filter', true],
  ['The list of keys, /proc/keys', 'Covered with /dev/null', true],
];

export function Doors() {
  return (
    <table className="bf-table doors">
      <thead><tr><th scope="col">What a command might reach</th><th scope="col">At first</th><th scope="col">Now</th><th scope="col">What shuts it</th></tr></thead>
      <tbody>{DOORS.map(([what, how, wasOpen]) => (
        <tr key={what} className={wasOpen ? 'was-open' : ''}>
          <th scope="row">{what}</th>
          <td data-label="At first">{wasOpen ? <span className="open"><Icon kind="limit" />Open</span> : <Status kind="built">Shut</Status>}</td>
          <td data-label="Now"><Status kind="built">Shut</Status></td>
          <td data-label="What shuts it">{how}</td>
        </tr>
      ))}</tbody>
    </table>
  );
}

/* Stop the spending before the call */

const CHECKS = [
  ['Does this process still own the run?', 'No', 'refused as a stale writer'],
  ['Is this call already finished in the log?', 'Yes', 'the recorded answer, free of charge'],
  ['Is the run already over?', 'Yes', 'refused'],
  ['Would it pass a cap: time, calls, model calls, launches or money?', 'Yes', 'refused, and the cap is named'],
];

export function GateFlow() {
  return (
    <div className="bf gate">
      <div className="gate-box">
        <p className="gate-name">One transaction, before the call</p>
        <ol>{CHECKS.map(([ask, when, then]) => <li key={ask}><span>{ask}</span><span className="gate-exit"><b>{when}</b> {then}</span></li>)}</ol>
        <p className="gate-write">Write the call down as started, and count its worst case as spent.</p>
      </div>
      <p className="gate-call">The model is called</p>
      <div className="gate-box"><p className="gate-write">One more transaction: store the answer, and swap the worst case for the real cost.</p></div>
    </div>
  );
}

export function CapBar() {
  return (
    <div className="bf cap" role="img" aria-label="A cap of 1,000. Three calls reserve 300 each and are let in. A fourth 300 would make 1,200 and is refused.">
      <div className="cap-line"><span>cap 1,000</span></div>
      <div className="cap-row">{[1, 2, 3].map((n) => <i key={n}>300</i>)}<i className="is-out">300</i></div>
      <div className="cap-row cap-words"><span>three calls let in, 900 reserved</span><span>refused</span></div>
    </div>
  );
}

/* Killed halfway, resumed from the log */

const Step = ({ n, word, kind }) => <li className={`step-${kind}`}><b>{n}</b><span>{word}</span></li>;

export function Timeline() {
  return (
    <div className="bf time">
      <p><b>First process</b> writes under fence 1</p>
      <ol><Step n="1" word="finished" kind="done" /><Step n="2" word="finished" kind="done" /><Step n="3" word="finished" kind="done" /><Step n="4" word="killed in the middle" kind="cut" /></ol>
      <p className="time-gap">Nobody may take the run until the dead process’s lease ends, at most 60 seconds later</p>
      <p><b>Second process</b> writes under fence 2</p>
      <ol><Step n="1" word="read back" kind="back" /><Step n="2" word="read back" kind="back" /><Step n="3" word="read back" kind="back" /><Step n="4" word="made again" kind="again" /><Step n="5" word="goes on" kind="done" /></ol>
    </div>
  );
}

/* One Cloud Run job, two permissions */

export function JobMap() {
  return (
    <div className="bf job">
      <div className="job-box">
        <p className="job-name">The Cloud Run job</p>
        <p className="job-step"><b>Self-check</b> probes the sandboxes. A problem ends the job here.</p>
        <p className="job-step"><b>The run</b> director, researchers and verifier, in one process. Holds the model key.</p>
        <p className="job-sand"><b>bwrap sandboxes</b> agents’ commands and patched code. No network, no environment.</p>
      </div>
      <ul className="job-out">
        <li><b>Firestore, for run records</b><span>may read and write everything in it</span></li>
        <li><b>The model key secret</b><span>may read this one secret</span></li>
        <li className="job-net"><b>The model provider</b><span>over the internet, no Google permission involved</span></li>
      </ul>
      <p className="job-plan"><Status kind="planned">Not built</Status> An identity with no roles for candidate code. Today only bwrap keeps that code from the job’s two permissions and its key.</p>
    </div>
  );
}

/** Plain rows, for probes and measurements: [[first cell, …], …] under `head`. */
export function Rows({ head, rows }) {
  return (
    <table className="bf-table">
      <thead><tr>{head.map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
      <tbody>{rows.map((row, i) => <tr key={i}>{row.map((c, k) => (k ? <td key={k} data-label={head[k]}>{c}</td> : <th key={k} scope="row">{c}</th>))}</tr>)}</tbody>
    </table>
  );
}
