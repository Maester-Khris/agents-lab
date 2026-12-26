import Shell from '../components/Shell.jsx';
import Sealed from '../components/Sealed.jsx';
import Status from '../components/Status.jsx';
import LatencyRig from '../components/LatencyRig.jsx';
import { duration, ms, pct, usd } from '../lib/format.js';
import { METRIC, PROVES } from '../lib/words.js';
import { lanes, verdict } from '../lib/timeline.js';
import site from '../../site.config.js';
import run from '../data/run.json';
import task from '../data/task.json';
import './Verdict.css';

// The changed server line pair, taken from the recorded diff.
function serverPair(diff) {
  const lines = String(diff ?? '').split('\n');
  const isServer = (l) => /server\s*=/.test(l);
  const removed = lines.filter((l) => l.startsWith('-') && !l.startsWith('---'));
  const added = lines.filter((l) => l.startsWith('+') && !l.startsWith('+++'));
  return [(removed.find(isServer) ?? removed[0])?.slice(1).trim(), (added.find(isServer) ?? added[0])?.slice(1).trim()];
}

export default function Verdict() {
  const word = verdict.verdict ? String(verdict.verdict).toUpperCase() : 'NO VERDICT';
  const [del, add] = serverPair(run.diff);
  return (
    <Shell active="runs">
      <section className="on-petrol on-deep vd-hero">
        <div className="wrap vd-hero-in">
          <div className="vd-say">
            <p className="vd-meta mute"><span>Recorded run</span><span>{run.label ?? '–'}</span><span>{task.name}</span></p>
            <h1 className="vd-word"><span className="vh">Verdict: </span><Sealed as="span">{verdict.verdict ? <Status kind={verdict.verdict}>{word}</Status> : word}</Sealed></h1>
            <p className="lead">The hidden check’s answer on the submitted patch.</p>
          </div>
          <dl className="vd-sheet">
            <div><dt>Measured</dt><dd><Sealed>{METRIC[task.check?.metric]}</Sealed></dd></div>
            <div><dt>Original code</dt><dd><Sealed>{ms(verdict.baseline_ms, 0)}</Sealed></dd></div>
            <div><dt>Patched code</dt><dd><Sealed>{ms(verdict.candidate_ms, 0)}</Sealed></dd></div>
            <div><dt>Gain</dt><dd><Sealed>{pct(verdict.gain)}</Sealed></dd></div>
            <div><dt>Required</dt><dd><Sealed>at least {pct(verdict.min_gain)}</Sealed></dd></div>
          </dl>
        </div>
      </section>

      <section className="band on-glass">
        <div className="wrap split">
          <h2 className="title">Before and after, at true speed.</h2>
          <LatencyRig />
        </div>
      </section>

      <section className="band on-petrol">
        <div className="wrap vd-change">
          <div className="split vd-change-head">
            <h2 className="title">What changed</h2>
            <p className="lead">{(verdict.changed ?? []).map((f) => <code key={f}>{f}</code>)} The service handled one request at a time. Now each request gets its own thread. The full patch also counts turns in memory. <a href="/run/#get-the-code">See all of it</a></p>
          </div>
          <div className="vd-diff">
            <p className="vd-del"><span aria-label="removed">−</span><code>{del}</code></p>
            <p className="vd-add"><span aria-label="added">+</span><code>{add}</code></p>
          </div>
          <dl className="vd-facts">
            <div><dt>Lanes</dt><dd>{lanes.length}</dd></div>
            <div><dt>Model calls</dt><dd>{run.totals?.model_calls ?? '–'}</dd></div>
            <div><dt>Counted cost</dt><dd>{usd(run.totals?.spent_micro_usd)}</dd></div>
            <div><dt>Duration</dt><dd>{duration(run.duration_s)}</dd></div>
          </dl>
        </div>
      </section>

      <section className="band on-glass">
        <div className="wrap vd-proof">
          <div>
            <h2 className="title">How it was graded</h2>
            <p className="lead">The final check was never shown to the agents. It ran on the submitted patch: the original and patched code were each run three times, alternately, after the agents finished.</p>
            <ol className="vd-order" aria-label="Order of the graded runs">
              {[0, 1, 2, 3, 4, 5].map((i) => <li key={i} className={i % 2 ? 'is-after' : ''}>{i % 2 ? 'Patched' : 'Original'}</li>)}
            </ol>
          </div>
          <div>
            <h2 className="title">What this does not prove</h2>
            <ul className="rows">
              <li>One run on an example task.</li>
              <li>{PROVES}</li>
              <li>This run was graded with the patched code in one sandbox with the hidden check. Tasks that start a service are now graded with the two apart.</li>
            </ul>
          </div>
          <div className="actions">
            <a className="btn" href="/run/">Open run details</a>
            <a className="btn btn-line" href={site.repoUrl}>View source on GitHub</a>
          </div>
        </div>
      </section>
    </Shell>
  );
}
