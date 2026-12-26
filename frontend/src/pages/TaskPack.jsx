import { useEffect, useRef, useState } from 'react';
import Shell from '../components/Shell.jsx';
import Sealed from '../components/Sealed.jsx';
import Status from '../components/Status.jsx';
import { pct } from '../lib/format.js';
import { DIRECTION, METRIC } from '../lib/words.js';
import { reducedMotion, useView } from '../lib/hooks.js';
import task from '../data/task.json';
import './TaskPack.css';

const caps = task.caps ?? {};
const check = task.check ?? {};

// Each line of the file, tagged with the top-level key it belongs to.
let key = null;
const lines = JSON.stringify(task, null, 2).split('\n').map((text) => {
  const m = /^ {2}"(\w+)"/.exec(text);
  if (m) [, key] = m;
  return { text, key: /^[{}]$/.test(text) ? null : key };
});

const PARTS = [
  ['goal', 'Goal', <p className="lead">{task.goal}</p>],
  ['repo', 'Repository', <><p className="tp-big"><code>{task.repo?.path}/</code></p><p>A git repo in a folder inside the pack. A URL and a ref is not supported yet. Agents get a copy with no remote, so nothing can be pushed.</p></>],
  ['protected', 'Protected paths', <><ul className="tp-chips">{(task.protected ?? []).map((p) => <li key={p}><code>{p}</code></li>)}</ul><p>The agents may not change these.</p></>],
  ['dev_command', 'Dev check', <><pre className="tp-cmd"><code>{task.dev_command}</code></pre><p>Visible to agents. They may run it as they work.</p></>],
  ['check', 'Final check', null],
  ['lanes', 'Lanes', <ol className="tp-lanes">{(task.lanes ?? []).map((l) => <li key={l.name}><b>{l.name}</b><p>{l.brief}</p></li>)}</ol>],
  ['caps', 'Caps', <dl className="tp-caps"><div><dd>{caps.minutes ?? '–'}</dd><dt>minutes</dt></div><div><dd>{caps.runner_requests ?? '–'}</dd><dt>runner requests</dt></div><div><dd>{caps.model_calls ?? '–'}</dd><dt>model calls per lane</dt></div></dl>],
];

function FinalCheck({ agent, closed, setClosed }) {
  return (
    <div className="tp-final on-paper">
      <p><b>Hidden from agents.</b> Its command and the bar are withheld. In a minikube run the agents are told the metric and the direction.</p>
      <dl>
        {[['Metric', METRIC[check.metric] ?? check.metric ?? '–'], ['Direction', DIRECTION[check.direction] ?? check.direction ?? '–'], ['Minimum gain', pct(check.min_gain)]].map(([k, v]) => (
          <div key={k}><dt>{k}</dt><dd><Sealed closed={closed}>{v}</Sealed></dd></div>
        ))}
      </dl>
      <button type="button" className="btn" disabled={agent} aria-expanded={!closed && !agent} onClick={() => setClosed(!closed)}>{agent ? 'Agents cannot lift this' : closed ? 'Lift the glass' : 'Put the glass back'}</button>
    </div>
  );
}

export default function TaskPack() {
  const [on, setOn] = useState('goal');
  const list = useRef(null);
  const file = useRef(null);
  const agent = useView() === 'agent';
  // The page loads readable. The glass drops while the check is still far below, then lifts once, on arrival.
  const [closed, setClosed] = useState(false);
  const met = useRef(false);
  useEffect(() => { if (!reducedMotion() && window.scrollY < 400) setClosed(true); else met.current = true; }, []);
  useEffect(() => {
    if (on !== 'check' || met.current) return undefined;
    const t = setTimeout(() => { met.current = true; setClosed(false); }, 900);
    return () => clearTimeout(t);
  }, [on]);
  const hidden = agent || closed;
  useEffect(() => {
    const io = new IntersectionObserver((es) => es.forEach((e) => e.isIntersecting && setOn(e.target.dataset.key)), { rootMargin: '-42% 0px -52% 0px' });
    list.current.querySelectorAll('[data-key]').forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, []);
  // Keep the matching lines of the file in sight, without moving the page.
  useEffect(() => {
    const pane = file.current;
    const line = pane.querySelector('.is-on');
    if (line && pane.scrollHeight > pane.clientHeight) pane.scrollTo({ top: line.offsetTop - pane.clientHeight * 0.35, behavior: 'smooth' });
  }, [on]);
  return (
    <Shell active="task-pack">
      <section className="on-petrol">
        <div className="wrap page-top">
          <h1 className="display">One folder describes the job.</h1>
          <div className="tp-sub">
            <p className="lead">Task pack: <code>{task.name}</code>. The goal, what is off limits, how long and how many model calls, and a final check the agents never get to read.</p>
            <div className="actions"><button type="button" className="btn" disabled>Submit from web</button><Status kind="planned" /></div>
          </div>
        </div>
      </section>
      <section className="tp-body on-glass">
        <div className="wrap tp-grid">
          <div className="tp-file on-petrol on-deep" ref={file} aria-label="Task pack data">
            <p className="tp-file-head"><b>Simplified from task.json</b><span className="mute">Final check and service commands omitted.</span></p>
            <pre><code>{lines.map((l, i) => (
              // eslint-disable-next-line react/no-array-index-key
              <span key={i} className={`${l.key === on ? 'is-on' : ''} ${hidden && l.key === 'check' ? 'is-hid' : ''}`} aria-hidden={(hidden && l.key === 'check') || undefined}>{l.text}{'\n'}</span>
            ))}</code></pre>
          </div>
          <div className="tp-parts" ref={list}>
            {PARTS.map(([id, title, body]) => (
              <section key={id} data-key={id} className={on === id ? 'is-on' : ''}>
                <h2 className="title">{title}</h2>
                {id === 'check' ? <FinalCheck agent={agent} closed={closed} setClosed={setClosed} /> : body}
              </section>
            ))}
          </div>
        </div>
      </section>
    </Shell>
  );
}
